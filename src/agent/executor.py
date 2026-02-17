from __future__ import annotations

import asyncio
from contextlib import suppress
import json
import math
from pathlib import Path
import re
import unicodedata
from typing import Any, Literal

from playwright.async_api import Page, Locator

from .models import SkillResult, Candidate
from .runtime import BrowserRuntime


class ActionExecutor:
    # Hard performance budgets: actions must complete fast. Predator handles most cases;
    # Playwright fallbacks must not stall the step loop.
    _ACTION_TIMEOUT_MS = 250
    _BATCH_RECOVERY_TIMEOUT_S = 0.6
    _DEFAULT_HOVER_HOLD_S = 0.0
    _MAX_HOVER_HOLD_S = 0.2
    _MAX_WAIT_S = 0.2

    def __init__(self):
        pass

    # Keep fast JS batch for simple/high-frequency actions.
    _PREDATOR_BATCH_ACTIONS = {
        "CLICK",
        "HOVER",
        "FILL",
        "KEYBOARD",
        "SCROLL_TO",
        "SCROLL_TOP",
        "SCROLL_BOTTOM",
        "DRAG_AND_DROP",
        "WAIT",
        "FAST_FORWARD",
    }

    async def _get_predator_trace(self, page: Page) -> list[dict[str, Any]]:
        try:
            trace = await page.evaluate(
                "window.__PREDATOR__ && window.__PREDATOR__.getLastActionTrace ? "
                "window.__PREDATOR__.getLastActionTrace() : (window.__PREDATOR_LAST_ACTION_TRACE__ || [])"
            )
            if isinstance(trace, list):
                return trace
            return []
        except Exception:
            return []

    async def _prepare_instant_interaction(self, page: Page, target_id: int | None = None) -> None:
        """Best-effort instant mode: disable transitions/animations and relax common blockers on target."""
        try:
            await page.evaluate(
                """(tid) => {
                    if (!document.getElementById("__agent_instant_style__")) {
                        const style = document.createElement("style");
                        style.id = "__agent_instant_style__";
                        style.textContent = `
                            *, *::before, *::after {
                                transition: none !important;
                                animation: none !important;
                                scroll-behavior: auto !important;
                            }
                        `;
                        const mount = document.head || document.documentElement;
                        mount.appendChild(style);
                    }

                    try {
                        if (typeof window.__PREDATOR_ACCELERATE_MEDIA__ === "function") {
                            window.__PREDATOR_ACCELERATE_MEDIA__();
                        }
                    } catch (e) { }

                    if (tid == null) return;
                    const el = document.querySelector(`[data-agent-id='${tid}']`);
                    if (!el) return;
                    try { el.removeAttribute("disabled"); } catch (e) { }
                    try { el.disabled = false; } catch (e) { }
                    try { el.removeAttribute("aria-disabled"); } catch (e) { }
                    try { el.readOnly = false; el.removeAttribute("readonly"); } catch (e) { }
                    try { el.inert = false; el.removeAttribute("inert"); } catch (e) { }
                    try { el.style.pointerEvents = "auto"; } catch (e) { }
                }""",
                target_id,
            )
        except Exception:
            pass


    async def execute_sequence(
        self,
        runtime: BrowserRuntime,
        sequence: list[dict[str, Any]],
        candidates: list[Candidate] | None = None,
    ) -> SkillResult:
        """Executes a batch of actions in a single JS call using Predator's runSequence"""
        page = await runtime.ensure_page()
        candidate_pool = candidates or []
        try:
            await self._prepare_instant_interaction(page)
            if self._sequence_requires_python_execution(sequence):
                return await self._execute_sequence_python(runtime, sequence, candidates=candidate_pool)

            # Add lightweight fallback hints so Predator can recover when a rerender remaps data-agent-id
            # between two steps of the same action_sequence.
            enriched_sequence = self._enrich_sequence_with_candidate_fallbacks(sequence, candidate_pool)
            payload = json.dumps(enriched_sequence)
            results = await page.evaluate(f"window.__PREDATOR__.runSequence({payload})")
             
            # results is a list of {action, status, result/error}
            failures = [r for r in results if r['status'] != 'success']
            traces = sum(1 for r in results if isinstance(r, dict) and r.get("trace"))
            desc = f"Executed {len(sequence)} actions in batch."
            if traces:
                desc += f" Captured traces on {traces} actions."
            if failures:
                if self._all_batch_failures_not_found(results):
                    desc += f" {len(failures)} failed (target drift: refresh observation)."
                    return SkillResult(
                        "failure",
                        "batch_target_drift",
                        {"results": results, "batch_recovered": False},
                        desc,
                    )

                # Hybrid recovery: fix the first failing step via normal executor (Predator-first),
                # then re-run the remaining steps in batch JS. This keeps later steps fast and
                # gives them a chance to succeed after the repaired state/target.
                if self._is_recoverable_batch_failure(results):
                    try:
                        first_fail_idx = next(
                            (i for i, r in enumerate(results) if isinstance(r, dict) and r.get("status") != "success"),
                            None,
                        )
                    except Exception:
                        first_fail_idx = None

                    if isinstance(first_fail_idx, int) and 0 <= first_fail_idx < len(sequence):
                        step = sequence[first_fail_idx] if isinstance(sequence[first_fail_idx], dict) else None
                        if step:
                            step_action = str(step.get("action", "")).upper().strip()
                            step_target_id = self._coerce_int(step.get("target_id"))
                            step_value_raw = step.get("value")
                            step_value = None if step_value_raw is None else str(step_value_raw)
                            step_repeat = self._coerce_int(step.get("repeat_count")) or 1
                            step_repeat = max(1, min(10, step_repeat))
                            step_keyboard = step.get("keyboard_sequence") if isinstance(step.get("keyboard_sequence"), list) else None
                            step_canvas = step.get("canvas_params") if isinstance(step.get("canvas_params"), dict) else None

                            fixed = await self.execute(
                                runtime=runtime,
                                action=step_action,
                                target_id=step_target_id,
                                value=step_value,
                                candidates=candidate_pool,
                                keyboard_sequence=step_keyboard,
                                canvas_params=step_canvas,
                                repeat_count=step_repeat,
                            )

                            if fixed.status == "success":
                                remaining = sequence[first_fail_idx + 1 :]
                                if remaining:
                                    try:
                                        await self._prepare_instant_interaction(page)
                                        enriched_remaining = self._enrich_sequence_with_candidate_fallbacks(remaining, candidate_pool)
                                        rem_payload = json.dumps(enriched_remaining)
                                        rem_results = await page.evaluate(f"window.__PREDATOR__.runSequence({rem_payload})")
                                        rem_failures = [r for r in rem_results if isinstance(r, dict) and r.get("status") != "success"]
                                        if not rem_failures:
                                            merged = {
                                                "batch_initial_results": results,
                                                "batch_hybrid_fixed_step": {"index": first_fail_idx, "action": step_action, "target_id": step_target_id},
                                                "batch_hybrid_fixed_result": fixed.to_dict(),
                                                "batch_hybrid_remaining_results": rem_results,
                                                "batch_recovered": True,
                                            }
                                            return SkillResult(
                                                "success",
                                                "batch_recovered_hybrid",
                                                merged,
                                                f"Executed batch with hybrid recovery (fixed step {first_fail_idx + 1}/{len(sequence)})",
                                            )
                                        # If remaining steps still fail, fall through to python recovery below.
                                    except Exception:
                                        pass
                                else:
                                    merged = {
                                        "batch_initial_results": results,
                                        "batch_hybrid_fixed_step": {"index": first_fail_idx, "action": step_action, "target_id": step_target_id},
                                        "batch_hybrid_fixed_result": fixed.to_dict(),
                                        "batch_recovered": True,
                                    }
                                    return SkillResult(
                                        "success",
                                        "batch_recovered_hybrid",
                                        merged,
                                        f"Executed batch with hybrid recovery (fixed final step {first_fail_idx + 1}/{len(sequence)})",
                                    )

                if self._is_recoverable_batch_failure(results):
                    recovery_task: asyncio.Task[SkillResult] | None = None
                    try:
                        # Strict cap: never let batch recovery stall the agent.
                        recovery_timeout_s = max(self._BATCH_RECOVERY_TIMEOUT_S, 0.2 * max(1, len(sequence)))
                        recovery_timeout_s = min(self._MAX_WAIT_S + 0.55, recovery_timeout_s)  # <= ~0.75s
                        recovery_task = asyncio.create_task(
                            self._execute_sequence_python(runtime, sequence, candidates=candidate_pool)
                        )
                        python_result = await asyncio.wait_for(
                            recovery_task,
                            timeout=recovery_timeout_s,
                        )
                        if python_result.status == "success":
                            merged_effects = dict(python_result.effects or {})
                            merged_effects["batch_initial_results"] = results
                            merged_effects["batch_recovered"] = True
                            return SkillResult(
                                "success",
                                "batch_recovered_python",
                                merged_effects,
                                f"{python_result.action_description} (Recovered from batch target drift)"
                            )
                    except asyncio.TimeoutError:
                        if recovery_task and not recovery_task.done():
                            recovery_task.cancel()
                        if recovery_task:
                            with suppress(asyncio.CancelledError, Exception):
                                await recovery_task
                desc += f" {len(failures)} failed."
                return SkillResult("failure", "batch_partial_failure", {"results": results}, desc)
             
            return SkillResult("success", "batch_success", {"results": results}, desc)
        except Exception as e:
             return SkillResult("failure", f"batch_error: {str(e)}", {}, "Batch execution failed")

    def _is_recoverable_batch_failure(self, results: list[dict[str, Any]]) -> bool:
        saw_failure = False
        for item in results:
            if not isinstance(item, dict):
                continue
            if item.get("status") == "success":
                continue
            saw_failure = True
            msg = str(item.get("result") or item.get("error") or "").lower()
            if not any(token in msg for token in ("not found", "disabled", "no id", "missing")):
                return False
        return saw_failure

    def _all_batch_failures_not_found(self, results: list[dict[str, Any]]) -> bool:
        saw_failure = False
        for item in results:
            if not isinstance(item, dict):
                continue
            if item.get("status") == "success":
                continue
            saw_failure = True
            msg = str(item.get("result") or item.get("error") or "").lower()
            if not any(token in msg for token in ("not found", "no id", "missing")):
                return False
        return saw_failure

    def _enrich_sequence_with_candidate_fallbacks(
        self,
        sequence: list[dict[str, Any]],
        candidates: list[Candidate],
    ) -> list[dict[str, Any]]:
        if not sequence:
            return sequence

        by_id: dict[int, Candidate] = {c.id: c for c in candidates if isinstance(c.id, int)}
        enriched: list[dict[str, Any]] = []

        for step in sequence:
            if not isinstance(step, dict):
                continue

            current = dict(step)
            target_id = self._coerce_int(current.get("target_id"))
            if target_id is None:
                enriched.append(current)
                continue

            candidate = by_id.get(target_id)
            if not candidate:
                enriched.append(current)
                continue

            fallback: dict[str, Any] = {}
            if candidate.tag:
                fallback["tag"] = str(candidate.tag).lower()

            if candidate.selector:
                selector = str(candidate.selector).strip()
                if selector:
                    fallback["selector"] = selector[:180]

            label_text = re.sub(r"\s+", " ", str(candidate.text or "")).strip()
            if label_text:
                fallback["text"] = label_text[:120]

            bbox = candidate.bbox if isinstance(candidate.bbox, dict) else {}
            try:
                x = float(bbox.get("x", 0.0))
                y = float(bbox.get("y", 0.0))
                width = float(bbox.get("width", 0.0))
                height = float(bbox.get("height", 0.0))
                if width > 0 and height > 0:
                    fallback["bbox"] = {
                        "x": round(x, 2),
                        "y": round(y, 2),
                        "width": round(width, 2),
                        "height": round(height, 2),
                        "cx": round(x + width / 2.0, 2),
                        "cy": round(y + height / 2.0, 2),
                    }
            except Exception:
                pass

            attrs = candidate.attrs if isinstance(candidate.attrs, dict) else {}
            for key in ("type", "name", "placeholder", "aria-label", "role"):
                raw = attrs.get(key)
                if raw is None:
                    continue
                value = str(raw).strip()
                if value:
                    fallback[key] = value[:120]

            if fallback:
                current["_predator_fallback"] = fallback

            enriched.append(current)

        return enriched

    def _sequence_requires_python_execution(self, sequence: list[dict[str, Any]]) -> bool:
        for step in sequence:
            if not isinstance(step, dict):
                continue
            action = str(step.get("action", "")).upper().strip()
            if not action:
                continue
            if action == "CANVAS_DRAW" and not isinstance(step.get("canvas_params"), dict):
                return True
            if action not in self._PREDATOR_BATCH_ACTIONS:
                return True
        return False

    async def _execute_sequence_python(
        self,
        runtime: BrowserRuntime,
        sequence: list[dict[str, Any]],
        candidates: list[Candidate] | dict[int, Candidate] | None = None,
    ) -> SkillResult:
        """Fallback sequence executor for actions that need richer per-step semantics than predator.runSequence."""
        candidate_pool = self._candidate_index(candidates or [])
        results: list[dict[str, Any]] = []
        for step in sequence:
            if not isinstance(step, dict):
                continue

            action = str(step.get("action", "")).upper().strip()
            if not action:
                continue

            target_id = self._coerce_int(step.get("target_id"))
            value_raw = step.get("value")
            value = None if value_raw is None else str(value_raw)
            repeat_count = self._coerce_int(step.get("repeat_count")) or 1
            repeat_count = max(1, min(10, repeat_count))
            keyboard_sequence = step.get("keyboard_sequence") if isinstance(step.get("keyboard_sequence"), list) else None
            canvas_params = step.get("canvas_params") if isinstance(step.get("canvas_params"), dict) else None

            result = await self.execute(
                runtime=runtime,
                action=action,
                target_id=target_id,
                value=value,
                candidates=candidate_pool,
                keyboard_sequence=keyboard_sequence,
                canvas_params=canvas_params,
                repeat_count=repeat_count,
            )

            step_result: dict[str, Any] = {"action": action, "status": result.status}
            if result.status == "success":
                step_result["result"] = result.action_description
            else:
                step_result["error"] = result.observations
                step_result["result"] = result.action_description

            trace = result.effects.get("executed_handlers") if isinstance(result.effects, dict) else None
            if isinstance(trace, list):
                step_result["trace"] = trace
            results.append(step_result)

        failures = [r for r in results if r.get("status") != "success"]
        traces = sum(1 for r in results if isinstance(r, dict) and r.get("trace"))
        desc = f"Executed {len(results)} actions in batch."
        if traces:
            desc += f" Captured traces on {traces} actions."
        if failures:
            desc += f" {len(failures)} failed."
            return SkillResult("failure", "batch_partial_failure", {"results": results}, desc)
        return SkillResult("success", "batch_success", {"results": results}, desc)

    def _coerce_int(self, raw: Any) -> int | None:
        if raw is None or isinstance(raw, bool):
            return None
        if isinstance(raw, int):
            return raw
        text = str(raw).strip()
        if not text:
            return None
        if text.startswith("-") and text[1:].isdigit():
            return int(text)
        if text.isdigit():
            return int(text)
        return None

    def _candidate_index(
        self,
        candidates: list[Candidate] | dict[int, Candidate] | None,
    ) -> dict[int, Candidate]:
        if isinstance(candidates, dict):
            return candidates
        if not candidates:
            return {}
        return {candidate.id: candidate for candidate in candidates}

    def _candidate_for_id(
        self,
        target_id: int | None,
        candidates: list[Candidate] | dict[int, Candidate] | None,
    ) -> Candidate | None:
        if target_id is None:
            return None
        return self._candidate_index(candidates).get(target_id)

    async def execute(
        self,
        runtime: BrowserRuntime,
        action: str,
        target_id: int | None,
        value: str | None,
        candidates: list[Candidate] | dict[int, Candidate],
        keyboard_sequence: list[str] | None = None,
        canvas_params: dict[str, Any] | None = None,
        repeat_count: int = 1,
    ) -> SkillResult:
        page = await runtime.ensure_page()
        action = action.upper().strip()
        candidate_pool = self._candidate_index(candidates)

        last_result = None
        
        for i in range(max(1, repeat_count)):
            try:
                await self._prepare_instant_interaction(page, target_id)
                # TIER 1: PREDATOR INSTINCTS (God Mode)
                if action == "FAST_FORWARD":
                    last_result = await self._fast_forward(page)
                
                elif action == "CLICK":
                    last_result = await self._click(page, target_id, candidate_pool)
                elif action == "FILL":
                    last_result = await self._fill(page, target_id, value, candidate_pool)
                elif action == "SCROLL_TOP":
                    last_result = await self._scroll_top(page)
                elif action == "SCROLL_BOTTOM":
                    last_result = await self._scroll_bottom(page)
                elif action == "SCROLL_TO":
                    last_result = await self._scroll_to_element(page, target_id, value)
                elif action == "HOVER":
                    last_result = await self._hover(page, target_id, value, candidate_pool)
                elif action == "PEEK_CLUSTER":
                    last_result = await self._peek_cluster(page, target_id) 
                elif action == "DRAG_AND_DROP":
                    # For Generic Action, value often holds destination ID if not explicitly parsed otherwise
                    dest_id = int(value) if value and value.isdigit() else None
                    last_result = await self._drag_and_drop(page, target_id, dest_id)
                elif action == "KEYBOARD":
                    last_result = await self._keyboard(page, keyboard_sequence, value)
                elif action == "WAIT":
                    last_result = await self._wait(value)
                elif action == "CANVAS_DRAW":
                    last_result = await self._canvas_draw(page, target_id, canvas_params)
                elif action == "DOUBLE_CLICK":
                    last_result = await self._double_click(page, target_id, candidate_pool)
                elif action == "RIGHT_CLICK":
                    last_result = await self._right_click(page, target_id, candidate_pool)
                elif action == "CHECK":
                    last_result = await self._set_checked(page, target_id, True, candidate_pool)
                elif action == "UNCHECK":
                    last_result = await self._set_checked(page, target_id, False, candidate_pool)
                elif action == "SELECT_OPTION":
                    last_result = await self._select_option(page, target_id, value, candidate_pool)
                elif action == "UPLOAD_FILE":
                    last_result = await self._upload_file(page, target_id, value, candidate_pool)
                elif action == "FOCUS":
                    last_result = await self._focus(page, target_id, candidate_pool)
                elif action == "BLUR":
                    last_result = await self._blur(page, target_id, candidate_pool)
                elif action == "CLEAR":
                    last_result = await self._clear_input(page, target_id, candidate_pool)
                elif action == "SUBMIT":
                    last_result = await self._submit(page, target_id, candidate_pool)
                elif action == "POINTER_MOVE":
                    last_result = await self._pointer_move(page, target_id, value)
                elif action == "POINTER_DOWN":
                    last_result = await self._pointer_down(page, target_id, value)
                elif action == "POINTER_UP":
                    last_result = await self._pointer_up(page, target_id, value)
                elif action == "DRAW_PATH":
                    last_result = await self._draw_path(page, target_id, value)
                else:
                    return SkillResult(status="failure", observations="unknown_action", effects={}, action_description=f"Unknown action {action}")

                if last_result.status != "success":
                    return last_result # Stop if any iteration fails
                
            except Exception as e:
                return SkillResult(
                    status="error", 
                    observations=str(e), 
                    effects={}, 
                    action_description=f"Error executing {action}: {e}"
                )
        
        if last_result and repeat_count > 1:
            last_result.action_description += f" (Repeated {repeat_count} times)"
            
        return last_result

    async def _resolve_selector(self, target_id: int, candidate: Candidate | None) -> str:
        """Resolve selector: try data-agent-id, then fallback to robust selector"""
        primary = f"[data-agent-id='{target_id}']"
        if candidate and candidate.selector:
            # We return primary, but logic inside actions will use both
            return primary
        return primary

    async def _fast_forward(self, page: Page) -> SkillResult:
        """Executes all pending timers instantly via Predator"""
        try:
            result = await page.evaluate("window.__PREDATOR__.fastForward()")
            return SkillResult(status="success", observations=str(result), effects={"fast_forward": True}, action_description="Fast Forwarded Timers")
        except Exception as e:
             return SkillResult(status="failure", observations=str(e), effects={}, action_description="Fast Forward Failed")

    async def _click(self, page: Page, target_id: int | None, candidates: list[Candidate] | dict[int, Candidate]) -> SkillResult:
        if not target_id: return SkillResult("failure", "no_id", {}, "Click failed: No ID")
        
        # Resolve Candidate
        candidate = self._candidate_for_id(target_id, candidates)
        desc = f"Clicking {target_id}" + (f" ({candidate.tag})" if candidate else "")

        # TIER 1: Predator JS (Instant, Untrusted)
        try:
            res = await page.evaluate(f"window.__PREDATOR__.actions.triggerClick({target_id})")
            if res == "Success":
                trace = await self._get_predator_trace(page)                
                # We assume success if no error. 
                # Ideally we check for visual change, but for speed we trust logic.
                return SkillResult("success", "predator_click", {"clicked": True, "executed_handlers": trace}, f"{desc} (Predator)")
        except Exception:
            pass # Fallback

        # TIER 2: Playwright (Trusted, Slower)
        selectors = [f"[data-agent-id='{target_id}']"]
        if candidate and candidate.selector: selectors.append(candidate.selector)
        
        for sel in selectors:
            try:
                await page.click(sel, timeout=self._ACTION_TIMEOUT_MS)
                return SkillResult("success", "pw_click", {"clicked": True}, f"{desc} (Playwright)")
            except Exception:
                continue

        # TIER 3: Force JS (Brute Force)
        for sel in selectors:
            try:
                await page.evaluate(f"document.querySelector('{sel}').click()")
                return SkillResult("success", "force_click", {"clicked": True}, f"{desc} (Force)")
            except Exception:
                continue

        return SkillResult("failure", "click_failed", {}, f"Failed to click {target_id}")

    async def _fill(self, page: Page, target_id: int | None, value: str | None, candidates: list[Candidate] | dict[int, Candidate]) -> SkillResult:
        if not target_id or value is None: return SkillResult("failure", "missing_args", {}, "Fill failed")
        
        candidate = self._candidate_for_id(target_id, candidates)
        desc = f"Filling {target_id}='{value}'"

        # TIER 1: Predator JS
        try:
            safe_value = json.dumps(value)
            res = await page.evaluate(f"window.__PREDATOR__.actions.setValue({target_id}, {safe_value})")
            if res == "Success":
                 trace = await self._get_predator_trace(page)
                 return SkillResult("success", "predator_fill", {"filled": True, "executed_handlers": trace}, f"{desc} (Predator)")
        except Exception:
            pass

        # TIER 2: Playwright
        selectors = [f"[data-agent-id='{target_id}']"]
        if candidate and candidate.selector: selectors.append(candidate.selector)
        
        for sel in selectors:
            try:
                await page.fill(sel, value, timeout=self._ACTION_TIMEOUT_MS)
                return SkillResult("success", "pw_fill", {"filled": True}, f"{desc} (Playwright)")
            except Exception:
                continue

        return SkillResult("failure", "fill_failed", {}, f"Failed to fill {target_id}")

    async def _scroll_top(self, page: Page) -> SkillResult:
        await page.evaluate("window.__PREDATOR__.runSequence([{action: 'SCROLL_TOP'}])")
        return SkillResult(status="success", observations="scrolled_top", effects={}, action_description="Scrolled to top")

    async def _scroll_bottom(self, page: Page) -> SkillResult:
        await page.evaluate("window.__PREDATOR__.runSequence([{action: 'SCROLL_BOTTOM'}])")
        return SkillResult(status="success", observations="scrolled_bottom", effects={}, action_description="Scrolled to bottom")

    async def _scroll_to_element(self, page: Page, target_id: int | None, value: str | None = None) -> SkillResult:
        if not target_id:
            return SkillResult(status="failure", observations="no_target_id", effects={}, action_description="Scroll failed: No ID")

        # 1) Prefer internal scroll when the target is a scroll container.
        inner = await self._scroll_in_element(page, target_id, value)
        if inner.status == "success":
            return inner

        # 2) Fallback to standard "bring into view".
        try:
            res = await page.evaluate(f"window.__PREDATOR__.actions.scroll({target_id})")
            if res == "Success":
                return SkillResult(status="success", observations="scrolled_to_element", effects={}, action_description=f"Scrolled to {target_id}")
        except Exception:
             pass

        selector = self._selector(target_id)
        try:
            await page.locator(selector).scroll_into_view_if_needed(timeout=self._ACTION_TIMEOUT_MS)
            return SkillResult(status="success", observations="scrolled_to_element", effects={}, action_description=f"Scrolled to {target_id}")
        except Exception:
            pass

        return SkillResult(status="failure", observations="scroll_failed", effects={}, action_description=f"Failed to scroll to {target_id}")

    def _parse_scroll_value(self, value: str | None) -> tuple[int, int, bool, str]:
        # Returns: delta_px, repeat_count, to_end, axis
        if not value:
            return 220, 1, True, "y"

        raw = value.strip().lower()
        axis = "x" if ("horizontal" in raw or "left" in raw or "right" in raw or "x" == raw) else "y"
        to_end = any(k in raw for k in ["end", "bottom", "max", "full"])
        numbers = re.findall(r"-?\d+", raw)
        delta = 220
        repeat = 1

        if numbers:
            first = int(numbers[0])
            if abs(first) > 20:
                delta = abs(first)
            else:
                repeat = max(1, min(10, abs(first)))
        if len(numbers) > 1:
            repeat = max(1, min(10, abs(int(numbers[1]))))
        if any(k in raw for k in ["up", "top"]):
            delta = -abs(delta)
            to_end = False
        return delta, repeat, to_end, axis

    async def _scroll_in_element(self, page: Page, target_id: int | None, value: str | None) -> SkillResult:
        if not target_id:
            return SkillResult("failure", "no_target_id", {}, "Element scroll failed: No target ID")

        delta, repeat, to_end, axis = self._parse_scroll_value(value)
        try:
            payload = {
                "target_id": target_id,
                "delta": delta,
                "repeat": repeat,
                "to_end": to_end,
                "axis": axis,
            }
            result = await page.evaluate(
                """(params) => {
                    const isScrollable = (el) => {
                        if (!el) return false;
                        return (
                            (el.scrollHeight - el.clientHeight) > 1 ||
                            (el.scrollWidth - el.clientWidth) > 1
                        );
                    };

                    const root = document.querySelector(`[data-agent-id='${params.target_id}']`);
                    if (!root) return { ok: false, reason: "element_not_found" };

                    let node = root;
                    if (!isScrollable(node)) {
                        const walker = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT);
                        while (walker.nextNode()) {
                            const candidate = walker.currentNode;
                            if (isScrollable(candidate)) {
                                node = candidate;
                                break;
                            }
                        }
                    }
                    if (!isScrollable(node)) return { ok: false, reason: "not_scrollable" };

                    const beforeTop = node.scrollTop;
                    const beforeLeft = node.scrollLeft;
                    const sign = params.delta >= 0 ? 1 : -1;
                    const amount = Math.max(16, Math.abs(params.delta));
                    const repeats = Math.max(1, Math.min(10, Number(params.repeat) || 1));

                    const emit = () => {
                        try { node.dispatchEvent(new Event("scroll", { bubbles: true })); } catch (e) { }
                        try {
                            node.dispatchEvent(new WheelEvent("wheel", {
                                bubbles: true,
                                cancelable: true,
                                deltaY: params.axis === "y" ? sign * amount : 0,
                                deltaX: params.axis === "x" ? sign * amount : 0
                            }));
                        } catch (e) { }
                    };

                    if (params.axis === "x") {
                        if (params.to_end && sign >= 0) {
                            node.scrollLeft = node.scrollWidth;
                            emit();
                        } else if (params.to_end && sign < 0) {
                            node.scrollLeft = 0;
                            emit();
                        } else {
                            for (let i = 0; i < repeats; i++) {
                                node.scrollLeft += sign * amount;
                                emit();
                            }
                        }
                    } else {
                        if (params.to_end && sign >= 0) {
                            node.scrollTop = node.scrollHeight;
                            emit();
                        } else if (params.to_end && sign < 0) {
                            node.scrollTop = 0;
                            emit();
                        } else {
                            for (let i = 0; i < repeats; i++) {
                                node.scrollTop += sign * amount;
                                emit();
                            }
                        }
                    }

                    const changed = node.scrollTop !== beforeTop || node.scrollLeft !== beforeLeft;
                    return {
                        ok: true,
                        changed: changed,
                        target_agent_id: node.getAttribute("data-agent-id") || "",
                        before_top: beforeTop,
                        after_top: node.scrollTop,
                        before_left: beforeLeft,
                        after_left: node.scrollLeft
                    };
                }""",
                payload,
            )

            if isinstance(result, dict) and result.get("ok"):
                changed = bool(result.get("changed"))
                return SkillResult(
                    "success",
                    "scrolled_inside_element" if changed else "scroll_event_dispatched",
                    {"scroll": result},
                    f"Scrolled inside element {target_id}" if changed else f"Dispatched scroll event inside {target_id}",
                )
            reason = (result or {}).get("reason") if isinstance(result, dict) else "scroll_failed"
            return SkillResult("failure", str(reason), {}, f"Failed to scroll inside {target_id}")
        except Exception as e:
            return SkillResult("failure", str(e), {}, f"Failed to scroll inside {target_id}")

    async def _hover(self, page: Page, target_id: int | None, value: str | None, candidates: list[Candidate] | dict[int, Candidate]) -> SkillResult:
        if not target_id: return SkillResult("failure", "no_id", {}, "Hover failed")
        
        candidate = self._candidate_for_id(target_id, candidates)
        hold_s = self._parse_hover_hold_seconds(value)
        hold_ms = int(hold_s * 1000)
        
        # TIER 1: Predator
        try:
             res = await page.evaluate(f"window.__PREDATOR__.actions.hover({target_id}, {hold_ms})")
             if res == "Success":
                 trace = await self._get_predator_trace(page)
                 return SkillResult("success", "predator_hover", {"executed_handlers": trace}, f"Hovered {target_id}")
        except: pass

        # TIER 2: Playwright
        selectors = [f"[data-agent-id='{target_id}']"]
        if candidate and candidate.selector: selectors.append(candidate.selector)

        for sel in selectors:
            try:
                # Avoid force=True here: it can report success even when another layer
                # intercepts pointer events, which creates false-positive hover actions.
                await page.hover(sel, timeout=self._ACTION_TIMEOUT_MS)
                if hold_s > 0:
                    await asyncio.sleep(hold_s)
                return SkillResult("success", "pw_hover", {}, f"Hovered {target_id}")
            except:
                continue

        # TIER 3: JS event dispatch fallback (more tolerant to rerenders/overlays).
        for sel in selectors:
            try:
                res = await page.evaluate(
                    """(selector) => {
                        const el = document.querySelector(selector);
                        if (!el) return "missing";
                        const rect = el.getBoundingClientRect();
                        const eventInit = {
                            bubbles: true,
                            cancelable: true,
                            view: window,
                            clientX: rect.left + rect.width / 2,
                            clientY: rect.top + rect.height / 2,
                        };
                        try { el.dispatchEvent(new MouseEvent("mouseenter", eventInit)); } catch (e) { }
                        try { el.dispatchEvent(new MouseEvent("mouseover", eventInit)); } catch (e) { }
                        try { el.dispatchEvent(new MouseEvent("mousemove", eventInit)); } catch (e) { }
                        try { el.dispatchEvent(new PointerEvent("pointerenter", eventInit)); } catch (e) { }
                        try { el.dispatchEvent(new PointerEvent("pointerover", eventInit)); } catch (e) { }
                        try { el.dispatchEvent(new PointerEvent("pointermove", eventInit)); } catch (e) { }
                        return "ok";
                    }""",
                    sel,
                )
                if res == "ok":
                    if hold_s > 0:
                        await asyncio.sleep(hold_s)
                    return SkillResult("success", "js_hover", {}, f"Hovered {target_id}")
            except Exception:
                continue
            
        return SkillResult("failure", "hover_failed", {}, f"Failed to hover {target_id}")

    def _selectors_for_target(self, target_id: int, candidates: list[Candidate] | dict[int, Candidate]) -> list[str]:
        selectors = [self._selector(target_id)]
        candidate = self._candidate_for_id(target_id, candidates)
        if candidate and candidate.selector and candidate.selector not in selectors:
            selectors.append(candidate.selector)
        return selectors

    async def _double_click(self, page: Page, target_id: int | None, candidates: list[Candidate] | dict[int, Candidate]) -> SkillResult:
        if not target_id:
            return SkillResult("failure", "no_id", {}, "Double click failed: No ID")
        for sel in self._selectors_for_target(target_id, candidates):
            try:
                await page.dblclick(sel, timeout=self._ACTION_TIMEOUT_MS)
                return SkillResult("success", "double_clicked", {}, f"Double-clicked {target_id}")
            except Exception:
                continue
        return SkillResult("failure", "double_click_failed", {}, f"Failed to double-click {target_id}")

    async def _right_click(self, page: Page, target_id: int | None, candidates: list[Candidate] | dict[int, Candidate]) -> SkillResult:
        if not target_id:
            return SkillResult("failure", "no_id", {}, "Right click failed: No ID")
        for sel in self._selectors_for_target(target_id, candidates):
            try:
                await page.click(sel, button="right", timeout=self._ACTION_TIMEOUT_MS)
                return SkillResult("success", "right_clicked", {}, f"Right-clicked {target_id}")
            except Exception:
                continue
        return SkillResult("failure", "right_click_failed", {}, f"Failed to right-click {target_id}")

    async def _set_checked(self, page: Page, target_id: int | None, checked: bool, candidates: list[Candidate] | dict[int, Candidate]) -> SkillResult:
        if not target_id:
            return SkillResult("failure", "no_id", {}, "Check action failed: No ID")
        for sel in self._selectors_for_target(target_id, candidates):
            try:
                loc = page.locator(sel).first
                if checked:
                    await loc.check(timeout=self._ACTION_TIMEOUT_MS)
                else:
                    await loc.uncheck(timeout=self._ACTION_TIMEOUT_MS)
                return SkillResult("success", "checked_state_changed", {"checked": checked}, f"{'Checked' if checked else 'Unchecked'} {target_id}")
            except Exception:
                continue
        return SkillResult("failure", "check_failed", {"checked": checked}, f"Failed to set checked={checked} on {target_id}")

    async def _select_option(self, page: Page, target_id: int | None, value: str | None, candidates: list[Candidate] | dict[int, Candidate]) -> SkillResult:
        if not target_id:
            return SkillResult("failure", "no_id", {}, "Select option failed: No ID")
        if value is None:
            return SkillResult("failure", "no_value", {}, "Select option failed: No option value")

        requested = value.strip()
        if not requested:
            return SkillResult("failure", "empty_value", {}, "Select option failed: Empty option value")

        for sel in self._selectors_for_target(target_id, candidates):
            try:
                # Try by option value first.
                await page.select_option(sel, value=requested, timeout=self._ACTION_TIMEOUT_MS)
                return SkillResult("success", "option_selected", {"value": requested}, f"Selected option '{requested}' on {target_id}")
            except Exception:
                try:
                    # Fallback by label text.
                    await page.select_option(sel, label=requested, timeout=self._ACTION_TIMEOUT_MS)
                    return SkillResult("success", "option_selected", {"label": requested}, f"Selected option '{requested}' on {target_id}")
                except Exception:
                    continue
        return SkillResult("failure", "select_failed", {}, f"Failed to select '{requested}' on {target_id}")

    async def _upload_file(self, page: Page, target_id: int | None, value: str | None, candidates: list[Candidate] | dict[int, Candidate]) -> SkillResult:
        if not target_id:
            return SkillResult("failure", "no_id", {}, "Upload failed: No ID")
        if not value:
            return SkillResult("failure", "no_file_path", {}, "Upload failed: No file path")

        file_path = Path(value.strip())
        if not file_path.exists():
            return SkillResult("failure", "file_not_found", {"path": str(file_path)}, f"Upload failed: file not found ({file_path})")

        for sel in self._selectors_for_target(target_id, candidates):
            try:
                await page.set_input_files(sel, str(file_path))
                return SkillResult("success", "file_uploaded", {"path": str(file_path)}, f"Uploaded file to {target_id}")
            except Exception:
                continue
        return SkillResult("failure", "upload_failed", {"path": str(file_path)}, f"Failed to upload file to {target_id}")

    async def _focus(self, page: Page, target_id: int | None, candidates: list[Candidate] | dict[int, Candidate]) -> SkillResult:
        if not target_id:
            return SkillResult("failure", "no_id", {}, "Focus failed: No ID")
        for sel in self._selectors_for_target(target_id, candidates):
            try:
                await page.locator(sel).first.focus(timeout=self._ACTION_TIMEOUT_MS)
                return SkillResult("success", "focused", {}, f"Focused {target_id}")
            except Exception:
                continue
        return SkillResult("failure", "focus_failed", {}, f"Failed to focus {target_id}")

    async def _blur(self, page: Page, target_id: int | None, candidates: list[Candidate] | dict[int, Candidate]) -> SkillResult:
        if not target_id:
            return SkillResult("failure", "no_id", {}, "Blur failed: No ID")
        try:
            ok = await page.evaluate(
                """(id) => {
                    const el = document.querySelector(`[data-agent-id='${id}']`);
                    if (!el || typeof el.blur !== "function") return false;
                    el.blur();
                    return true;
                }""",
                target_id,
            )
            if ok:
                return SkillResult("success", "blurred", {}, f"Blurred {target_id}")
        except Exception:
            pass
        return SkillResult("failure", "blur_failed", {}, f"Failed to blur {target_id}")

    async def _clear_input(self, page: Page, target_id: int | None, candidates: list[Candidate] | dict[int, Candidate]) -> SkillResult:
        return await self._fill(page, target_id, "", candidates)

    async def _submit(self, page: Page, target_id: int | None, candidates: list[Candidate] | dict[int, Candidate]) -> SkillResult:
        if target_id:
            for sel in self._selectors_for_target(target_id, candidates):
                try:
                    ok = await page.evaluate(
                        """(selector) => {
                            const el = document.querySelector(selector);
                            if (!el) return false;
                            const tag = (el.tagName || "").toLowerCase();
                            if (tag === "form") {
                                if (typeof el.requestSubmit === "function") el.requestSubmit();
                                else el.submit();
                                return true;
                            }
                            if (typeof el.click === "function") {
                                el.click();
                                return true;
                            }
                            return false;
                        }""",
                        sel,
                    )
                    if ok:
                        return SkillResult("success", "submitted", {}, f"Submitted {target_id}")
                except Exception:
                    continue
            return SkillResult("failure", "submit_failed", {}, f"Failed to submit target {target_id}")

        # Fallback: submit active form if any.
        try:
            ok = await page.evaluate(
                """() => {
                    const active = document.activeElement;
                    if (active) {
                        const form = active.closest ? active.closest("form") : null;
                        if (form) {
                            if (typeof form.requestSubmit === "function") form.requestSubmit();
                            else form.submit();
                            return true;
                        }
                    }
                    const firstForm = document.querySelector("form");
                    if (!firstForm) return false;
                    if (typeof firstForm.requestSubmit === "function") firstForm.requestSubmit();
                    else firstForm.submit();
                    return true;
                }"""
            )
            if ok:
                return SkillResult("success", "submitted", {}, "Submitted form")
        except Exception:
            pass
        return SkillResult("failure", "submit_failed", {}, "Failed to submit form")

    async def _peek_cluster(self, page: Page, cluster_id: int | None) -> SkillResult:
        # Placeholder for cluster interaction
        return SkillResult("success", "peeked", {}, f"Peeked cluster {cluster_id}")

    async def _drag_and_drop(self, page: Page, source_id: int | None, dest_id: int | None) -> SkillResult:
        """PRD_V2 §6.2: Drag and Drop"""
        if not source_id or not dest_id:
            return SkillResult("failure", "missing_source_or_dest", {}, "Drag&Drop requires both source and destination")
        
        # TIER 1: Predator
        try:
             res = await page.evaluate(f"window.__PREDATOR__.actions.dragDrop({source_id}, {dest_id})")
             if res == "Success":
                 trace = await self._get_predator_trace(page)
                 return SkillResult("success", "predator_drag", {"dragged": True, "executed_handlers": trace}, f"Predator dragged {source_id} to {dest_id}")
        except: pass
        
        source_sel = self._selector(source_id)
        dest_sel = self._selector(dest_id)
        
        try:
            # Playwright drag and drop
            await page.drag_and_drop(source_sel, dest_sel, timeout=self._ACTION_TIMEOUT_MS)
            return SkillResult("success", "dragged", {"dragged": True}, f"Dragged {source_id} to {dest_id}")
        except Exception as e:
            return SkillResult("failure", str(e), {}, f"Failed to drag {source_id} to {dest_id}")
            
    def _selector(self, id: int) -> str:
        return f"[data-agent-id='{id}']"

    async def _target_bbox(self, page: Page, target_id: int | None) -> dict[str, float] | None:
        if not target_id:
            return None
        try:
            bbox = await page.evaluate(
                """(id) => {
                    const el = document.querySelector(`[data-agent-id='${id}']`);
                    if (!el) return null;
                    const r = el.getBoundingClientRect();
                    return { x: r.x, y: r.y, width: r.width, height: r.height };
                }""",
                target_id,
            )
            if isinstance(bbox, dict):
                return bbox
        except Exception:
            return None
        return None

    def _parse_point_value(self, value: str | None) -> tuple[float, float] | None:
        if not value:
            return None
        raw = value.strip()
        if not raw:
            return None

        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict) and "x" in parsed and "y" in parsed:
                return float(parsed["x"]), float(parsed["y"])
            if isinstance(parsed, list) and len(parsed) >= 2:
                return float(parsed[0]), float(parsed[1])
        except Exception:
            pass

        nums = re.findall(r"-?\d+(?:\.\d+)?", raw)
        if len(nums) >= 2:
            return float(nums[0]), float(nums[1])
        return None

    def _parse_path_value(self, value: str | None) -> list[tuple[float, float]] | None:
        if not value:
            return None
        raw = value.strip()
        if not raw:
            return None

        try:
            parsed = json.loads(raw)
            if isinstance(parsed, list):
                points: list[tuple[float, float]] = []
                for item in parsed:
                    if isinstance(item, dict) and "x" in item and "y" in item:
                        points.append((float(item["x"]), float(item["y"])))
                    elif isinstance(item, list) and len(item) >= 2:
                        points.append((float(item[0]), float(item[1])))
                if len(points) >= 2:
                    return points
        except Exception:
            pass

        # Example: "10,20; 100,80; 140,120"
        chunks = [chunk.strip() for chunk in raw.split(";") if chunk.strip()]
        points: list[tuple[float, float]] = []
        for chunk in chunks:
            nums = re.findall(r"-?\d+(?:\.\d+)?", chunk)
            if len(nums) >= 2:
                points.append((float(nums[0]), float(nums[1])))
        if len(points) >= 2:
            return points
        return None

    def _resolve_point(self, bbox: dict[str, float] | None, raw_point: tuple[float, float] | None) -> tuple[float, float]:
        if not bbox:
            return (200.0, 200.0) if raw_point is None else raw_point
        x0 = float(bbox["x"])
        y0 = float(bbox["y"])
        w = float(bbox["width"])
        h = float(bbox["height"])
        if raw_point is None:
            return x0 + w / 2.0, y0 + h / 2.0
        x, y = raw_point
        # Relative [0..1] coords
        if 0.0 <= x <= 1.0 and 0.0 <= y <= 1.0:
            return x0 + x * w, y0 + y * h
        # Absolute offsets from top-left of target
        return x0 + x, y0 + y

    async def _pointer_move(self, page: Page, target_id: int | None, value: str | None) -> SkillResult:
        bbox = await self._target_bbox(page, target_id)
        point = self._resolve_point(bbox, self._parse_point_value(value))
        try:
            await page.mouse.move(point[0], point[1], steps=5)
            return SkillResult("success", "pointer_move", {"point": {"x": point[0], "y": point[1]}}, "Pointer moved")
        except Exception as e:
            return SkillResult("failure", str(e), {}, f"Pointer move failed: {e}")

    async def _pointer_down(self, page: Page, target_id: int | None, value: str | None) -> SkillResult:
        bbox = await self._target_bbox(page, target_id)
        point = self._resolve_point(bbox, self._parse_point_value(value))
        button = "left"
        if value and "right" in value.lower():
            button = "right"
        elif value and "middle" in value.lower():
            button = "middle"
        try:
            await page.mouse.move(point[0], point[1], steps=3)
            await page.mouse.down(button=button)
            return SkillResult("success", "pointer_down", {"point": {"x": point[0], "y": point[1]}, "button": button}, "Pointer down")
        except Exception as e:
            return SkillResult("failure", str(e), {}, f"Pointer down failed: {e}")

    async def _pointer_up(self, page: Page, target_id: int | None, value: str | None) -> SkillResult:
        bbox = await self._target_bbox(page, target_id)
        point = self._resolve_point(bbox, self._parse_point_value(value))
        button = "left"
        if value and "right" in value.lower():
            button = "right"
        elif value and "middle" in value.lower():
            button = "middle"
        try:
            await page.mouse.move(point[0], point[1], steps=3)
            await page.mouse.up(button=button)
            return SkillResult("success", "pointer_up", {"point": {"x": point[0], "y": point[1]}, "button": button}, "Pointer up")
        except Exception as e:
            return SkillResult("failure", str(e), {}, f"Pointer up failed: {e}")

    async def _draw_path(self, page: Page, target_id: int | None, value: str | None) -> SkillResult:
        bbox = await self._target_bbox(page, target_id)
        raw_path = self._parse_path_value(value)
        if raw_path:
            path = [self._resolve_point(bbox, p) for p in raw_path]
        else:
            # Default path relative to target center.
            p1 = self._resolve_point(bbox, (0.2, 0.25))
            p2 = self._resolve_point(bbox, (0.8, 0.5))
            p3 = self._resolve_point(bbox, (0.25, 0.8))
            path = [p1, p2, p3]

        if len(path) < 2:
            return SkillResult("failure", "invalid_path", {}, "Draw path failed: invalid path")

        try:
            x0, y0 = path[0]
            await page.mouse.move(x0, y0)
            await page.mouse.down()
            for x, y in path[1:]:
                await page.mouse.move(x, y, steps=4)
                await asyncio.sleep(0.01)
            await page.mouse.up()
            return SkillResult("success", "draw_path", {"points": [{"x": x, "y": y} for x, y in path]}, "Drew pointer path")
        except Exception as e:
            return SkillResult("failure", str(e), {}, f"Draw path failed: {e}")

    async def _keyboard(self, page: Page, params: list[str] | None, value: str | None = None) -> SkillResult:
        """Executes keys."""
        raw_keys = list(params or [])
        if value:
            raw_keys.append(value)
        if not raw_keys:
            return SkillResult("failure", "no_keys", {}, "No keys to press")
        parsed_keys = self._parse_keyboard_sequence(raw_keys)
        if not parsed_keys:
            return SkillResult("failure", "no_keys", {}, "No keys to press")

        # TIER 1: Predator (Best for Shortcuts)
        try:
            for key, modifiers in parsed_keys:
                safe_key = json.dumps(key)
                safe_modifiers = json.dumps(modifiers)
                cmd = f"window.__PREDATOR__.actions.pressKey({safe_key}, {safe_modifiers})"
                await page.evaluate(cmd)
            trace = await self._get_predator_trace(page)
            return SkillResult("success", "predator_keys", {"keys": raw_keys, "executed_handlers": trace}, f"Pressed sequence {raw_keys}")

        except Exception:
            pass
        
        # TIER 2: Playwright
        try:
            for key, modifiers in parsed_keys:
                chord = "+".join([*modifiers, key]) if modifiers else key
                await page.keyboard.press(chord)
            return SkillResult("success", "pw_keys", {"keys": raw_keys}, f"PW Pressed {raw_keys}")
        except Exception as e:
            return SkillResult("failure", str(e), {}, "Keyboard failed")

    async def _wait(self, value: str | None) -> SkillResult:
        # WAIT is only for short UI settling; timers should be handled via FAST_FORWARD.
        duration = self._parse_duration_seconds(value, default_s=0.05, min_s=0.0, max_s=self._MAX_WAIT_S)
        
        await asyncio.sleep(duration)
        return SkillResult("success", "waited", {"duration": duration}, f"Waited for {duration} seconds")

    def _parse_duration_seconds(self, value: str | None, *, default_s: float, min_s: float, max_s: float) -> float:
        if not value:
            return max(min_s, min(max_s, default_s))
        raw = value.strip().lower()
        if not raw:
            return max(min_s, min(max_s, default_s))
        try:
            if raw.endswith("ms"):
                sec = float(raw[:-2].strip()) / 1000.0
            elif raw.endswith("s"):
                sec = float(raw[:-1].strip())
            else:
                sec = float(raw)
        except ValueError:
            return max(min_s, min(max_s, default_s))
        return max(min_s, min(max_s, sec))

    def _parse_hover_hold_seconds(self, value: str | None) -> float:
        return self._parse_duration_seconds(
            value,
            default_s=self._DEFAULT_HOVER_HOLD_S,
            min_s=0.0,
            max_s=self._MAX_HOVER_HOLD_S,
        )

    def _parse_keyboard_sequence(self, entries: list[str]) -> list[tuple[str, list[str]]]:
        parsed: list[tuple[str, list[str]]] = []
        for entry in entries:
            if entry is None:
                continue
            text = str(entry).strip()
            if not text:
                continue
            tokens = [part.strip() for part in text.split("+") if part.strip()]
            if not tokens:
                continue
            modifiers: list[str] = []
            key = ""
            for idx, token in enumerate(tokens):
                normalized = self._normalize_modifier(token)
                is_last = idx == len(tokens) - 1
                if normalized and not is_last:
                    modifiers.append(normalized)
                    continue
                if normalized and is_last and len(tokens) == 1:
                    key = normalized
                    continue
                key = token
            if not key:
                continue
            parsed.append((key, modifiers))
        return parsed

    def _normalize_modifier(self, token: str) -> str | None:
        lowered = token.strip().lower()
        if lowered in {"ctrl", "control"}:
            return "Ctrl"
        if lowered in {"alt", "option"}:
            return "Alt"
        if lowered == "shift":
            return "Shift"
        if lowered in {"meta", "cmd", "command", "win", "super"}:
            return "Meta"
        return None


    async def _canvas_instruction_context(self, page: Page, target_id: int | None) -> str:
        """Collect nearby canvas instructions from the DOM to infer what to draw."""
        try:
            text = await page.evaluate(
                """(targetId) => {
                    let el = null;
                    if (targetId != null) {
                        const requested = document.querySelector(`[data-agent-id='${targetId}']`);
                        if (requested && requested.tagName && requested.tagName.toLowerCase() === "canvas") {
                            el = requested;
                        }
                    }
                    if (!el) {
                        const canvases = Array.from(document.querySelectorAll("canvas"));
                        const scored = canvases
                            .map((node) => {
                                if (!node) return null;
                                const rect = node.getBoundingClientRect();
                                const style = window.getComputedStyle(node);
                                if (!rect || rect.width <= 2 || rect.height <= 2) return null;
                                if (style.display === "none" || style.visibility === "hidden" || style.pointerEvents === "none") return null;
                                const area = rect.width * rect.height;
                                const dist = Math.abs(rect.left + rect.width / 2 - window.innerWidth / 2) + Math.abs(rect.top + rect.height / 2 - window.innerHeight / 2);
                                return { node, score: area - dist * 0.25 };
                            })
                            .filter(Boolean)
                            .sort((a, b) => b.score - a.score);
                        el = scored.length ? scored[0].node : null;
                    }
                    if (!el) return "";
                    const chunks = [];
                    const add = (v) => {
                        if (!v || typeof v !== "string") return;
                        const s = v.replace(/\\s+/g, " ").trim();
                        if (!s) return;
                        chunks.push(s);
                    };

                    add(el.getAttribute("aria-label") || "");
                    add(el.getAttribute("title") || "");

                    let node = el;
                    for (let i = 0; i < 4 && node; i++) {
                        add(node.innerText || "");
                        node = node.parentElement;
                    }

                    let prev = el.previousElementSibling;
                    for (let i = 0; i < 3 && prev; i++) {
                        add(prev.innerText || "");
                        prev = prev.previousElementSibling;
                    }

                    let next = el.nextElementSibling;
                    for (let i = 0; i < 3 && next; i++) {
                        add(next.innerText || "");
                        next = next.nextElementSibling;
                    }

                    return chunks.join(" ");
                }""",
                target_id,
            )
            if isinstance(text, str):
                return text[:4000]
            return ""
        except Exception:
            return ""

    def _normalize_instruction_text(self, text: str) -> str:
        normalized = unicodedata.normalize("NFKD", text or "")
        ascii_only = normalized.encode("ascii", "ignore").decode("ascii")
        return re.sub(r"\s+", " ", ascii_only).strip().lower()

    def _extract_numeric_count(self, text: str, keywords: list[str]) -> int | None:
        words_to_num = {
            "one": 1,
            "two": 2,
            "three": 3,
            "four": 4,
            "five": 5,
            "six": 6,
            "seven": 7,
            "eight": 8,
            "nine": 9,
            "ten": 10,
            "un": 1,
            "deux": 2,
            "trois": 3,
            "quatre": 4,
            "cinq": 5,
            "six": 6,
            "sept": 7,
            "huit": 8,
            "neuf": 9,
            "dix": 10,
        }
        token_pattern = "|".join(re.escape(k) for k in keywords)
        number_pattern = r"(\d+|one|two|three|four|five|six|seven|eight|nine|ten|un|deux|trois|quatre|cinq|sept|huit|neuf|dix)"
        patterns = [
            rf"(?:draw|dessine|dessiner|trace|tracer)?\s*(?:at\s+least|au\s+moins|minimum)?\s*{number_pattern}\s*(?:x|times?|fois)?\s*(?:{token_pattern})",
            rf"(?:{token_pattern})\s*(?:x|times?|fois)?\s*{number_pattern}",
        ]
        for pattern in patterns:
            match = re.search(pattern, text)
            if not match:
                continue
            for group in match.groups():
                if not group:
                    continue
                token = group.lower()
                if token.isdigit():
                    value = int(token)
                else:
                    value = words_to_num.get(token)
                if value is not None:
                    return max(1, min(12, value))
        return None

    def _circle_path(self, cx: float, cy: float, r: float, points: int = 20) -> list[list[float]]:
        pts: list[list[float]] = []
        for i in range(points + 1):
            t = (2 * 3.141592653589793 * i) / points
            pts.append([cx + r * math.cos(t), cy + r * math.sin(t)])
        return pts

    def _rect_path(self, x: float, y: float, w: float, h: float) -> list[list[float]]:
        return [
            [x, y],
            [x + w, y],
            [x + w, y + h],
            [x, y + h],
            [x, y],
        ]

    def _line_path(self, x1: float, y1: float, x2: float, y2: float) -> list[list[float]]:
        return [[x1, y1], [x2, y2]]

    def _paths_from_canvas_params(self, shape: str, coords: list[Any]) -> list[list[list[float]]]:
        """Build stroke paths from explicit canvas_params while preserving caller coordinate space."""
        nums: list[float] = []
        for v in coords or []:
            try:
                nums.append(float(v))
            except Exception:
                continue

        s = (shape or "").strip().lower()
        if s in ["line", "stroke"] and len(nums) >= 4:
            return [[[nums[0], nums[1]], [nums[2], nums[3]]]]
        if s in ["rect", "rectangle"] and len(nums) >= 4:
            x, y, w, h = nums[0], nums[1], nums[2], nums[3]
            return [[[x, y], [x + w, y], [x + w, y + h], [x, y + h], [x, y]]]
        if s == "circle" and len(nums) >= 3:
            cx, cy, r = nums[0], nums[1], nums[2]
            pts: list[list[float]] = []
            segments = 20
            for i in range(segments + 1):
                t = (2 * math.pi * i) / segments
                pts.append([cx + r * math.cos(t), cy + r * math.sin(t)])
            return [pts]

        # Safe fallback compatible with previous behavior.
        if len(nums) >= 4:
            return [[[nums[0], nums[1]], [nums[2], nums[3]]]]
        return [[[0.15, 0.20], [0.85, 0.80]]]

    def _context_has_explicit_canvas_coords(self, normalized_text: str) -> bool:
        text = normalized_text or ""
        patterns = [
            r"\(\s*\d{1,4}\s*,\s*\d{1,4}\s*\)",
            r"\b(?:x|y|left|top|right|bottom|width|height)\s*[:=]\s*\d{1,4}\b",
            r"\b\d{1,4}\s*,\s*\d{1,4}\s*(?:to|->|-)\s*\d{1,4}\s*,\s*\d{1,4}\b",
        ]
        return any(re.search(p, text) for p in patterns)

    def _context_mentions_canvas_shape(self, normalized_text: str) -> bool:
        text = normalized_text or ""
        keywords = [
            "square", "squares", "carre", "carres",
            "rectangle", "rectangles", "rect",
            "circle", "circles", "cercle", "cercles",
            "line", "lines", "stroke", "strokes", "trait", "traits",
            "house", "houses", "maison", "maisons",
        ]
        return any(k in text for k in keywords)

    def _infer_canvas_paths_from_text(self, normalized_text: str) -> list[list[list[float]]]:
        """Build normalized [0..1] stroke paths from generic natural-language instructions."""
        text = normalized_text
        paths: list[list[list[float]]] = []

        stroke_count = self._extract_numeric_count(text, ["stroke", "strokes", "trait", "traits", "line", "lines"])
        circle_count = self._extract_numeric_count(text, ["circle", "circles", "cercle", "cercles"])
        rect_count = self._extract_numeric_count(text, ["rectangle", "rectangles", "rect"])
        square_count = self._extract_numeric_count(text, ["square", "squares", "carre", "carres"])
        house_count = self._extract_numeric_count(text, ["house", "houses", "maison", "maisons"])

        has_circle = any(k in text for k in ["circle", "circles", "cercle", "cercles"])
        has_rect = any(k in text for k in ["rectangle", "rectangles", "rect"])
        has_square = any(k in text for k in ["square", "squares", "carre", "carres"])
        has_house = any(k in text for k in ["house", "houses", "maison", "maisons"])

        square_in_rect = (
            (("square" in text) or ("carre" in text))
            and ("rectangle" in text)
            and bool(re.search(r"(square|carre)\s+(inside|within|in|dans)\s+(a\s+)?rectangle", text))
        )

        if has_house:
            count = house_count or 1
            for i in range(count):
                base_x = 0.18 + (i % 2) * 0.32
                base_y = 0.42
                paths.append(self._rect_path(base_x, base_y, 0.25, 0.28))  # body
                paths.append([[base_x - 0.03, base_y], [base_x + 0.125, 0.20], [base_x + 0.28, base_y]])  # roof
                paths.append(self._rect_path(base_x + 0.09, base_y + 0.14, 0.07, 0.14))  # door

        if square_in_rect:
            paths.append(self._rect_path(0.18, 0.22, 0.64, 0.56))
            paths.append(self._rect_path(0.36, 0.34, 0.28, 0.28))

        if has_circle and not has_house:
            count = circle_count or 1
            for i in range(count):
                cx = 0.22 + (i % 4) * 0.18
                cy = 0.30 + (i // 4) * 0.24
                paths.append(self._circle_path(cx, cy, 0.10))

        if has_rect and not square_in_rect and not has_house:
            count = rect_count or 1
            for i in range(count):
                x = 0.12 + (i % 3) * 0.22
                y = 0.18 + (i // 3) * 0.22
                paths.append(self._rect_path(x, y, 0.18, 0.14))

        if has_square and not square_in_rect and not has_house:
            count = square_count or 1
            for i in range(count):
                x = 0.14 + (i % 3) * 0.22
                y = 0.22 + (i // 3) * 0.22
                paths.append(self._rect_path(x, y, 0.16, 0.16))

        if stroke_count and not paths:
            for i in range(stroke_count):
                y = 0.20 + (i % 5) * 0.13
                paths.append(self._line_path(0.12, y, 0.88, min(0.92, y + 0.08)))

        if not paths:
            # Safe default: one visible stroke.
            paths.append(self._line_path(0.15, 0.20, 0.85, 0.80))

        return paths[:20]

    async def _ensure_canvas_target_id(self, page: Page, target_id: int | None) -> int | None:
        """Resolve a usable canvas data-agent-id. Falls back to the best visible canvas on page."""
        try:
            resolved = await page.evaluate(
                """(requestedId) => {
                    const toInt = (v) => {
                        const n = Number(v);
                        return Number.isFinite(n) ? Math.trunc(n) : null;
                    };
                    const asCanvas = (node) => {
                        if (!node || !node.tagName) return null;
                        return node.tagName.toLowerCase() === "canvas" ? node : null;
                    };
                    const parseAgentId = (node) => {
                        if (!node || !node.getAttribute) return null;
                        const raw = node.getAttribute("data-agent-id");
                        if (raw == null || raw === "") return null;
                        const parsed = toInt(raw);
                        return parsed;
                    };

                    let target = null;
                    if (requestedId != null) {
                        const exact = document.querySelector(`[data-agent-id='${requestedId}']`);
                        target = asCanvas(exact);
                    }

                    if (!target) {
                        const canvases = Array.from(document.querySelectorAll("canvas"));
                        const ranked = canvases
                            .map((canvas) => {
                                if (!canvas) return null;
                                const rect = canvas.getBoundingClientRect();
                                const style = window.getComputedStyle(canvas);
                                if (!rect || rect.width <= 2 || rect.height <= 2) return null;
                                if (style.display === "none" || style.visibility === "hidden") return null;
                                const area = rect.width * rect.height;
                                const viewportPenalty =
                                    Math.abs(rect.left + rect.width / 2 - window.innerWidth / 2) +
                                    Math.abs(rect.top + rect.height / 2 - window.innerHeight / 2);
                                const visibleBoost = style.opacity === "0" ? -500 : 0;
                                return { canvas, score: area - viewportPenalty * 0.25 + visibleBoost };
                            })
                            .filter(Boolean)
                            .sort((a, b) => b.score - a.score);
                        target = ranked.length ? ranked[0].canvas : null;
                    }

                    if (!target) return null;

                    let id = parseAgentId(target);
                    if (id != null) return id;

                    // Keep temporary IDs in a negative range to avoid collisions.
                    if (typeof window.__PREDATOR_TMP_CANVAS_ID__ !== "number" || !Number.isFinite(window.__PREDATOR_TMP_CANVAS_ID__)) {
                        window.__PREDATOR_TMP_CANVAS_ID__ = -900000;
                    }
                    window.__PREDATOR_TMP_CANVAS_ID__ -= 1;
                    id = Math.trunc(window.__PREDATOR_TMP_CANVAS_ID__);
                    target.setAttribute("data-agent-id", String(id));
                    return id;
                }""",
                target_id,
            )
            if isinstance(resolved, int):
                return resolved
            if isinstance(resolved, float) and resolved.is_integer():
                return int(resolved)
            return None
        except Exception:
            return None

    async def _draw_canvas_paths_with_mouse(
        self,
        page: Page,
        target_id: int,
        normalized_paths: list[list[list[float]]],
    ) -> tuple[bool, str]:
        selector = f"[data-agent-id='{target_id}']"
        locator = page.locator(selector)
        try:
            await locator.scroll_into_view_if_needed(timeout=self._ACTION_TIMEOUT_MS)
        except Exception:
            pass
        try:
            box = await locator.bounding_box(timeout=self._ACTION_TIMEOUT_MS)
        except Exception:
            return False, "canvas_not_found"
        if not box or box.get("width", 0) <= 2 or box.get("height", 0) <= 2:
            return False, "canvas_not_visible"

        width = float(box["width"])
        height = float(box["height"])
        left = float(box["x"])
        top = float(box["y"])

        def to_abs(point: list[float]) -> tuple[float, float]:
            x = float(point[0])
            y = float(point[1])
            # Accept either normalized [0..1] or local pixel coordinates.
            if 0.0 <= x <= 1.0 and 0.0 <= y <= 1.0:
                px = x * width
                py = y * height
            else:
                px = x
                py = y
            px = max(1.0, min(width - 1.0, px))
            py = max(1.0, min(height - 1.0, py))
            return left + px, top + py

        drawn = 0
        for path in normalized_paths:
            if not isinstance(path, list) or len(path) < 2:
                continue
            abs_points = [to_abs(p) for p in path if isinstance(p, list) and len(p) == 2]
            if len(abs_points) < 2:
                continue
            x0, y0 = abs_points[0]
            await page.mouse.move(x0, y0)
            await page.mouse.down()
            for x, y in abs_points[1:]:
                await page.mouse.move(x, y, steps=1)
            await page.mouse.up()
            drawn += 1

        if drawn == 0:
            return False, "no_paths_drawn"
        return True, f"drawn_paths={drawn}"

    async def _draw_canvas_paths_by_dispatch(
        self,
        page: Page,
        target_id: int,
        normalized_paths: list[list[list[float]]],
    ) -> tuple[bool, str]:
        """Dispatch pointer+mouse events directly to canvas (overlay-safe and React-friendly)."""
        try:
            payload = {"target_id": target_id, "paths": normalized_paths}
            result = await page.evaluate(
                """(params) => {
                    const byId = () => document.querySelector(`[data-agent-id='${params.target_id}']`);
                    let canvas = byId();
                    if (!canvas || !canvas.tagName || canvas.tagName.toLowerCase() !== "canvas") {
                        const all = Array.from(document.querySelectorAll("canvas"));
                        canvas = all.length ? all[0] : null;
                    }
                    if (!canvas) return { ok: false, reason: "canvas_not_found" };
                    if (!Array.isArray(params.paths) || params.paths.length === 0) return { ok: false, reason: "no_paths" };

                    if (window.__PREDATOR__ && typeof window.__PREDATOR__._clearActionTrace === "function") {
                        try { window.__PREDATOR__._clearActionTrace(); } catch (e) { }
                    }

                    try { canvas.focus(); } catch (e) { }
                    try { canvas.scrollIntoView({ block: "center", inline: "center", behavior: "auto" }); } catch (e) { }

                    const rect = canvas.getBoundingClientRect();
                    if (!rect || rect.width <= 2 || rect.height <= 2) return { ok: false, reason: "canvas_not_visible" };

                    const disabledOverlays = [];
                    const maybeDisableOverlay = (node) => {
                        if (!node || node === canvas || canvas.contains(node) || node.contains(canvas)) return;
                        if (!(node instanceof Element)) return;
                        if (disabledOverlays.some((entry) => entry[0] === node)) return;
                        const style = window.getComputedStyle(node);
                        if (style.display === "none" || style.visibility === "hidden") return;
                        const pos = style.position || "";
                        if (pos !== "fixed" && pos !== "absolute" && pos !== "sticky") return;
                        const z = Number(style.zIndex);
                        if (Number.isFinite(z) && z < 10) return;
                        try {
                            disabledOverlays.push([node, node.style.pointerEvents]);
                            node.style.pointerEvents = "none";
                        } catch (e) { }
                    };

                    const probePoints = [
                        [rect.left + rect.width / 2, rect.top + rect.height / 2],
                        [rect.left + 2, rect.top + 2],
                        [rect.right - 2, rect.top + 2],
                        [rect.left + 2, rect.bottom - 2],
                        [rect.right - 2, rect.bottom - 2],
                    ];
                    for (const [x, y] of probePoints) {
                        const stack = document.elementsFromPoint(x, y) || [];
                        for (const node of stack) {
                            if (node === canvas || canvas.contains(node)) break;
                            maybeDisableOverlay(node);
                        }
                    }

                    const emitPointer = (type, pt, isDown) => {
                        if (typeof PointerEvent !== "function") return;
                        const evt = new PointerEvent(type, {
                            bubbles: true,
                            cancelable: true,
                            composed: true,
                            pointerId: 1,
                            pointerType: "mouse",
                            isPrimary: true,
                            button: 0,
                            buttons: isDown ? 1 : 0,
                            pressure: isDown ? 0.5 : 0,
                            clientX: pt.x,
                            clientY: pt.y,
                            view: window,
                        });
                        canvas.dispatchEvent(evt);
                    };

                    const emitMouse = (type, pt, isDown) => {
                        const evt = new MouseEvent(type, {
                            bubbles: true,
                            cancelable: true,
                            composed: true,
                            button: 0,
                            buttons: isDown ? 1 : 0,
                            clientX: pt.x,
                            clientY: pt.y,
                            view: window,
                        });
                        canvas.dispatchEvent(evt);
                    };

                    const clamp = (v, min, max) => Math.max(min, Math.min(max, v));
                    const toAbsPoints = (path) => {
                        const pts = [];
                        const parsed = [];
                        for (const p of path) {
                            if (!Array.isArray(p) || p.length < 2) continue;
                            const x = Number(p[0]);
                            const y = Number(p[1]);
                            if (!Number.isFinite(x) || !Number.isFinite(y)) continue;
                            parsed.push([x, y]);
                        }
                        if (parsed.length < 2) return pts;

                        const allNormalized = parsed.every(([x, y]) => x >= 0 && x <= 1 && y >= 0 && y <= 1);
                        let scale = 1;
                        if (!allNormalized) {
                            let maxX = 0;
                            let maxY = 0;
                            for (const [x, y] of parsed) {
                                maxX = Math.max(maxX, x);
                                maxY = Math.max(maxY, y);
                            }
                            if (maxX > rect.width - 2 || maxY > rect.height - 2) {
                                const sx = (rect.width - 2) / Math.max(1, maxX);
                                const sy = (rect.height - 2) / Math.max(1, maxY);
                                scale = Math.max(0.05, Math.min(1, sx, sy));
                            }
                        }

                        for (const [x, y] of parsed) {
                            const px = allNormalized ? x * rect.width : x * scale;
                            const py = allNormalized ? y * rect.height : y * scale;
                            pts.push({
                                x: rect.left + clamp(px, 1, rect.width - 1),
                                y: rect.top + clamp(py, 1, rect.height - 1),
                            });
                        }
                        return pts;
                    };

                    let strokes = 0;
                    try {
                        for (const path of params.paths) {
                            if (!Array.isArray(path) || path.length < 2) continue;
                            const points = toAbsPoints(path);
                            if (points.length < 2) continue;

                            const first = points[0];
                            emitPointer("pointerenter", first, false);
                            emitMouse("mouseenter", first, false);
                            emitPointer("pointerover", first, false);
                            emitMouse("mouseover", first, false);
                            emitPointer("pointermove", first, false);
                            emitMouse("mousemove", first, false);
                            emitPointer("pointerdown", first, true);
                            emitMouse("mousedown", first, true);

                            for (let i = 1; i < points.length; i++) {
                                const pt = points[i];
                                emitPointer("pointermove", pt, true);
                                emitMouse("mousemove", pt, true);
                            }

                            const last = points[points.length - 1];
                            emitPointer("pointerup", last, false);
                            emitMouse("mouseup", last, false);
                            emitMouse("click", last, false);
                            strokes += 1;
                        }
                    } finally {
                        for (const entry of disabledOverlays) {
                            try { entry[0].style.pointerEvents = entry[1] || ""; } catch (e) { }
                        }
                    }

                    if (window.__PREDATOR__ && typeof window.__PREDATOR__._captureActionTrace === "function") {
                        try { window.__PREDATOR__._captureActionTrace(); } catch (e) { }
                    }

                    let traceLen = 0;
                    try {
                        if (typeof window.__PREDATOR_GET_EVENT_TRACE__ === "function") {
                            const t = window.__PREDATOR_GET_EVENT_TRACE__(120) || [];
                            traceLen = Array.isArray(t) ? t.length : 0;
                        }
                    } catch (e) { }

                    return { ok: strokes > 0, strokes, traceLen };
                }""",
                payload,
            )
            if isinstance(result, dict) and result.get("ok"):
                strokes = int(result.get("strokes", 0))
                trace_len = int(result.get("traceLen", 0))
                return True, f"dispatched_strokes={strokes};trace={trace_len}"
            reason = (result or {}).get("reason") if isinstance(result, dict) else "dispatch_failed"
            return False, str(reason)
        except Exception as e:
            return False, f"dispatch_error:{e}"

    async def _canvas_draw(self, page: Page, target_id: int | None, canvas_params: dict[str, Any] | None) -> SkillResult:
        """Draw on a canvas quickly while still triggering framework listeners."""
        resolved_target_id = await self._ensure_canvas_target_id(page, target_id)
        if resolved_target_id is None:
            return SkillResult("failure", "no_target_id", {}, "Canvas draw failed: No canvas ID")

        context_text = await self._canvas_instruction_context(page, resolved_target_id)
        normalized = self._normalize_instruction_text(context_text)
        inferred_paths = self._infer_canvas_paths_from_text(normalized)

        prefer_inferred = self._context_mentions_canvas_shape(normalized) and not self._context_has_explicit_canvas_coords(normalized)

        shape = ""
        coords: list[Any] = []
        if isinstance(canvas_params, dict):
            shape = str(canvas_params.get("shape", "")).lower()
            raw_coords = canvas_params.get("coords", [])
            if isinstance(raw_coords, list):
                coords = raw_coords

        explicit_paths = self._paths_from_canvas_params(shape, coords)
        use_explicit = bool(canvas_params) and not prefer_inferred
        paths = explicit_paths if use_explicit else inferred_paths

        ok, detail = await self._draw_canvas_paths_by_dispatch(page, resolved_target_id, paths)
        if not ok:
            ok, detail = await self._draw_canvas_paths_with_mouse(page, resolved_target_id, paths)

        if ok:
            trace = await self._get_predator_trace(page)
            label = shape or ("inferred" if not use_explicit else "path")
            return SkillResult(
                "success",
                "canvas_draw_events",
                {
                    "shape": label,
                    "coords": coords,
                    "target_id_requested": target_id,
                    "target_id_resolved": resolved_target_id,
                    "inferred_from_context": bool(context_text),
                    "context_excerpt": context_text[:220],
                    "draw_detail": detail,
                    "executed_handlers": trace,
                },
                f"Drew {label} on {resolved_target_id} ({detail})",
            )
        return SkillResult("failure", detail, {}, f"Failed to draw on canvas {resolved_target_id}: {detail}")
