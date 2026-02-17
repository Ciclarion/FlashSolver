from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from time import monotonic
from typing import Any

from .config import AgentConfig
from .executor import ActionExecutor
from .metrics import RunLogger
from .models import ActionHistoryItem, SkillResult
from .observation import ObservationBuilder
from .runtime import BrowserRuntime
from .strategy import StrategyEngine

_SUBMIT_HINT_RE = re.compile(
    r"(submit|continue|next|proceed|verify|unlock|finish|complete|check|enter)",
    re.IGNORECASE,
)
_CODE_HINT_RE = re.compile(
    r"(code|token|pass|password|flag|otp|pin|unlock)",
    re.IGNORECASE,
)
_CODE_VALUE_RE = re.compile(r"^(?=.*[A-Z])(?=.*\d)[A-Z0-9\-_]{4,40}$")
_LLM_CALLS_WITHOUT_NAV_LIMIT = 10


@dataclass(slots=True)
class RunOutcome:
    success: bool
    elapsed_seconds: float
    reason: str
    success_evidence: list[str]


class AgentEngine:
    def __init__(self, config: AgentConfig):
        self.config = config
        self.runtime = BrowserRuntime(config)
        self.observation_builder = ObservationBuilder(config)
        self.strategy = StrategyEngine(config)
        self.executor = ActionExecutor()
        self.history: list[ActionHistoryItem] = []
        self.actions_total = 0
        self.peek_cluster_ids: set[int] = set()
        self._pending_code_submit: dict[str, Any] | None = None

    @staticmethod
    def _coerce_int(value: Any) -> int | None:
        if isinstance(value, bool):
            return None
        if isinstance(value, int):
            return value
        if isinstance(value, float) and value.is_integer():
            return int(value)
        if isinstance(value, str):
            raw = value.strip()
            if not raw:
                return None
            try:
                return int(raw)
            except ValueError:
                return None
        return None

    @staticmethod
    def _preview_value(value: Any, *, max_len: int = 20) -> str:
        text = re.sub(r"\s+", " ", str(value or "")).strip()
        if not text:
            return ""
        if len(text) > max_len and max_len > 3:
            return text[: max_len - 3] + "..."
        return text

    @staticmethod
    def _candidate_blob(candidate: Any) -> str:
        if candidate is None:
            return ""
        parts: list[str] = []
        for attr in ("text", "tag", "selector"):
            raw = getattr(candidate, attr, "")
            if raw:
                parts.append(str(raw))
        attrs = getattr(candidate, "attrs", {})
        if isinstance(attrs, dict):
            for key in ("name", "placeholder", "aria-label", "type", "id", "class"):
                raw = attrs.get(key)
                if raw:
                    parts.append(str(raw))
        return " ".join(parts)

    @staticmethod
    def _is_submit_like_candidate(candidate: Any) -> bool:
        if candidate is None:
            return False
        tags = [str(t).upper() for t in (getattr(candidate, "logic_tags", []) or [])]
        if "[SUBMIT]" in tags:
            return True
        attrs = getattr(candidate, "attrs", {})
        if isinstance(attrs, dict):
            input_type = str(attrs.get("type", "")).lower().strip()
            if input_type in {"submit", "image"}:
                return True
        blob = AgentEngine._candidate_blob(candidate)
        return bool(_SUBMIT_HINT_RE.search(blob))

    @staticmethod
    def _is_code_related_candidate(candidate: Any) -> bool:
        if candidate is None:
            return False
        blob = AgentEngine._candidate_blob(candidate)
        return bool(_CODE_HINT_RE.search(blob))

    @staticmethod
    def _looks_like_code_value(value: Any) -> bool:
        text = re.sub(r"\s+", "", str(value or ""))
        if not text:
            return False
        return bool(_CODE_VALUE_RE.fullmatch(text))

    @staticmethod
    def _sequence_label(sequence: list[dict[str, Any]]) -> str:
        actions: list[str] = []
        for step in sequence:
            if not isinstance(step, dict):
                continue
            action = str(step.get("action", "")).upper().strip()
            if not action:
                continue
            actions.append(action)
            if len(actions) >= 3:
                break
        if not actions:
            return "SEQUENCE"
        suffix = f"+{len(sequence) - len(actions)}" if len(sequence) > len(actions) else ""
        return f"SEQUENCE[{'->'.join(actions)}{suffix}]"

    def _summarize_sequence_for_history(
        self,
        sequence: list[dict[str, Any]],
        result: SkillResult,
        candidates: list[Any],
    ) -> tuple[str, dict[str, Any] | None]:
        candidate_by_id = {
            c.id: c
            for c in candidates
            if isinstance(getattr(c, "id", None), int)
        }
        raw_results = result.effects.get("results") if isinstance(result.effects, dict) else None
        step_results = raw_results if isinstance(raw_results, list) else []

        rendered_steps: list[str] = []
        for idx, step in enumerate(sequence):
            if not isinstance(step, dict):
                continue
            action = str(step.get("action", "")).upper().strip() or "UNKNOWN"
            target_id = self._coerce_int(step.get("target_id"))
            resolved_target_id: int | None = None
            if idx < len(step_results) and isinstance(step_results[idx], dict):
                resolved_target_id = self._coerce_int(step_results[idx].get("resolved_target_id"))

            if target_id is None and resolved_target_id is None:
                target_str = "?"
            elif resolved_target_id is None or resolved_target_id == target_id:
                target_str = str(target_id if target_id is not None else resolved_target_id)
            else:
                target_str = f"{target_id}->{resolved_target_id}"
            token = f"{action}#{target_str}"
            if action == "FILL":
                preview = self._preview_value(step.get("value"), max_len=18)
                if preview:
                    token += f"='{preview}'"
            step_status = ""
            if idx < len(step_results) and isinstance(step_results[idx], dict):
                status = str(step_results[idx].get("status", "")).strip().lower()
                if status:
                    step_status = status
            if step_status:
                token += f":{step_status}"
            rendered_steps.append(token)
            if len(rendered_steps) >= 4 and len(sequence) > 4:
                rendered_steps.append(f"...(+{len(sequence) - 4})")
                break

        code_attempt: dict[str, Any] | None = None
        fill_candidates: list[tuple[int, int | None, str, Any]] = []
        for idx, step in enumerate(sequence):
            if not isinstance(step, dict):
                continue
            action = str(step.get("action", "")).upper().strip()
            if action != "FILL":
                continue
            value_raw = str(step.get("value", "") or "").strip()
            if not value_raw:
                continue
            target_id = self._coerce_int(step.get("target_id"))
            candidate = candidate_by_id.get(target_id) if isinstance(target_id, int) else None
            fill_candidates.append((idx, target_id, value_raw, candidate))

        for fill_idx, fill_target, fill_value, fill_candidate in fill_candidates:
            for click_idx in range(fill_idx + 1, len(sequence)):
                click_step = sequence[click_idx]
                if not isinstance(click_step, dict):
                    continue
                click_action = str(click_step.get("action", "")).upper().strip()
                if click_action not in {"CLICK", "SUBMIT"}:
                    continue
                click_target = self._coerce_int(click_step.get("target_id"))
                click_candidate = candidate_by_id.get(click_target) if isinstance(click_target, int) else None
                is_submit_click = self._is_submit_like_candidate(click_candidate)
                if not is_submit_click:
                    continue
                is_code_related = (
                    self._is_code_related_candidate(fill_candidate)
                    or self._is_code_related_candidate(click_candidate)
                    or self._looks_like_code_value(fill_value)
                )
                if not is_code_related:
                    continue
                clean_code = re.sub(r"\s+", "", fill_value)
                code_attempt = {
                    "code": clean_code[:64],
                    "fill_target_id": fill_target,
                    "submit_target_id": click_target,
                }
                break
            if code_attempt is not None:
                break

        summary = "; ".join(rendered_steps) if rendered_steps else result.action_description
        if code_attempt is not None:
            code = str(code_attempt.get("code", ""))
            fill_target = code_attempt.get("fill_target_id")
            submit_target = code_attempt.get("submit_target_id")
            summary += (
                f" | SubmitAttempt(code={code}, input={fill_target}, submit={submit_target})"
            )
        return summary, code_attempt

    def _resolve_pending_code_submit(self, current_url: str) -> None:
        pending = self._pending_code_submit
        if not pending:
            return
        pending_url = str(pending.get("url", ""))
        if current_url != pending_url:
            self._pending_code_submit = None
            return

        history_index = pending.get("history_index")
        if not isinstance(history_index, int) or not (0 <= history_index < len(self.history)):
            self._pending_code_submit = None
            return

        code = str(pending.get("code", "")).strip()
        note = (
            f"SubmitAttempt(code={code}) failed: URL unchanged on next step (likely decoy/trap)."
            if code
            else "SubmitAttempt failed: URL unchanged on next step."
        )
        history_item = self.history[history_index]
        history_item.status = "failure"
        if note not in history_item.result_summary:
            if history_item.result_summary:
                history_item.result_summary = f"{history_item.result_summary} | {note}"
            else:
                history_item.result_summary = note
        self._pending_code_submit = None

    @staticmethod
    def _write_json_artifact(path: str | Path, payload: Any) -> None:
        p = Path(path)
        with p.open("w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, separators=(",", ":"))

    @staticmethod
    def _safe_path_fragment(raw: str, *, fallback: str = "page", max_len: int = 30) -> str:
        text = str(raw or "").strip()
        if text:
            text = text[-max_len:]
        else:
            text = fallback
        safe = re.sub(r"[^\w\-_]", "_", text).strip("_")
        return safe or fallback

    async def _dump_html_snapshot(self, dump_dir: str, current_url: str, *, prefix: str) -> None:
        try:
            timestamp = int(monotonic())
            safe_url = self._safe_path_fragment(current_url, max_len=20)
            dump_path = f"{dump_dir}/{prefix}_{timestamp}_{safe_url}.html"
            content = await self.runtime.page.content()
            with open(dump_path, "w", encoding="utf-8") as f:
                f.write(content)
            print(f"   -> 📸 Saved HTML dump to {dump_path}")
        except Exception as exc:
            print(f"   -> Failed to save dump: {exc}")

    async def run(self) -> RunOutcome:
        logger = RunLogger(
            stats_path=self.config.logging.stats_path,
            log_level=self.config.logging.log_level,
        )
        start = monotonic()
        logger.event("run_start", {"url": self.config.start_url})

        success = False
        reason = "timeout"
        success_evidence: list[str] = []

        try:
            await self.runtime.start()
            previous_url = self.config.start_url
            llm_calls_without_navigation = 0
            debug_artifacts = logger.debug_enabled
            current_debug_dir = ""
            if debug_artifacts:
                os.makedirs("run_debug", exist_ok=True)

            print(f"\n\U0001F680 Agent started on {self.config.start_url}")
            print(f"\U0001F527 Provider: {self.config.provider.provider.value} | Model: {self.config.provider.model}")

            while True:
                elapsed = monotonic() - start
                step = self.actions_total + 1

                print(f"\n{'=' * 50}")
                print(f"\U0001F4CD STEP {step} - Time: {int(elapsed)}s / {self.config.budgets.max_run_seconds}s")
                print(f"{'=' * 50}")

                if elapsed >= self.config.budgets.max_run_seconds:
                    reason = "time_budget_exhausted"
                    print("\U0001F6D1 Time budget exhausted")
                    break
                if self.actions_total >= self.config.budgets.max_actions_total:
                    reason = "action_budget_exhausted"
                    print("\U0001F6D1 Action budget exhausted")
                    break

                print("\U0001F440 1. OBSERVING...")
                built = await self.observation_builder.build(
                    self.runtime,
                    self.history,
                    peek_cluster_ids=list(self.peek_cluster_ids),
                )
                obs_dict = built.observation.to_dict()
                logger.count_step()

                n_candidates = len(built.observation.interactive_targets)
                n_hints = len(built.observation.visual_hints)
                print(f"   -> Found {n_candidates} candidates, {n_hints} visual hints")

                logger.event(
                    "observation_built",
                    {
                        "meta": obs_dict.get("meta", {}),
                        "candidate_count": len(built.observation.interactive_targets),
                    },
                )

                current_url = str(
                    built.observation.meta.get("url", "") or previous_url or self.config.start_url
                )
                logger.track_url(current_url, elapsed)
                self._resolve_pending_code_submit(current_url)

                if current_url != previous_url:
                    self.peek_cluster_ids.clear()
                    self.history.clear()
                    previous_url = current_url
                    llm_calls_without_navigation = 0
                    print(f"   -> URL changed to: {current_url}")
                    print("   -> History cleared (new page)")

                    if debug_artifacts:
                        safe_url = self._safe_path_fragment(current_url)
                        current_debug_dir = f"run_debug/{step:03d}_{safe_url}"
                        os.makedirs(current_debug_dir, exist_ok=True)
                elif debug_artifacts and not current_debug_dir:
                    safe_url = self._safe_path_fragment(current_url)
                    current_debug_dir = f"run_debug/{step:03d}_{safe_url}"
                    os.makedirs(current_debug_dir, exist_ok=True)

                time_remaining = max(0, int(self.config.budgets.max_run_seconds - elapsed))
                history_dicts = [h.to_dict() for h in self.history]

                if debug_artifacts:
                    self._write_json_artifact(
                        f"{current_debug_dir}/step_{step}_01_raw_observation.json",
                        obs_dict,
                    )

                print("\U0001F9E0 2. THINKING...")
                think = await self.strategy.think(
                    observation=obs_dict,
                    time_remaining_seconds=time_remaining,
                    action_history=history_dicts,
                )
                logger.count_llm_usage(
                    usage=think.generation.usage,
                    user_prompt=think.user_prompt,
                    completion=think.generation.raw_text,
                )
                llm_calls_without_navigation += 1
                if llm_calls_without_navigation >= _LLM_CALLS_WITHOUT_NAV_LIMIT:
                    print(
                        f"\u26A0\ufe0f STUCK DETECTED: {llm_calls_without_navigation} consecutive LLM calls without URL change."
                    )
                    if debug_artifacts:
                        dump_dir = current_debug_dir or "run_debug"
                        os.makedirs(dump_dir, exist_ok=True)
                        await self._dump_html_snapshot(dump_dir, current_url, prefix="stuck")
                    reason = "llm_calls_without_navigation_limit_reached"
                    break

                strategy_dict = think.strategy.to_dict()
                if debug_artifacts:
                    with open(
                        f"{current_debug_dir}/step_{step}_04_llm_prompt.txt",
                        "w",
                        encoding="utf-8",
                    ) as f:
                        f.write(f"SYSTEM PROMPT:\n{think.system_prompt}\n\nUSER PROMPT:\n{think.user_prompt}")
                    self._write_json_artifact(
                        f"{current_debug_dir}/step_{step}_05_llm_response.json",
                        strategy_dict,
                    )

                print(f"   -> Reasoning: {think.strategy.reasoning}")
                print(
                    f"   -> Action: {think.strategy.action} {think.strategy.target_id} (Val: {think.strategy.value})"
                )

                logger.event("llm_response", strategy_dict)

                print("\u26A1 3. EXECUTING...")

                executed_sequence: list[dict[str, Any]] | None = None
                if think.strategy.action_sequence:
                    seq = list(think.strategy.action_sequence)
                    if seq:
                        first = seq[0]
                        top_act = (think.strategy.action or "").upper()
                        top_tid = str(think.strategy.target_id) if think.strategy.target_id is not None else ""

                        seq_act = str(first.get("action", "")).upper()
                        seq_tid = str(first.get("target_id", ""))

                        is_same = (top_act == seq_act) and (top_tid == seq_tid)
                        target_required_actions = {
                            "CLICK",
                            "FILL",
                            "SCROLL_TO",
                            "HOVER",
                            "PEEK_CLUSTER",
                            "DRAG_AND_DROP",
                            "CANVAS_DRAW",
                            "DOUBLE_CLICK",
                            "RIGHT_CLICK",
                            "CHECK",
                            "UNCHECK",
                            "SELECT_OPTION",
                            "UPLOAD_FILE",
                            "FOCUS",
                            "BLUR",
                            "CLEAR",
                            "SUBMIT",
                            "POINTER_MOVE",
                            "POINTER_DOWN",
                            "POINTER_UP",
                            "DRAW_PATH",
                        }
                        has_required_target = (
                            True
                            if top_act not in target_required_actions
                            else think.strategy.target_id is not None
                        )
                        has_payload = (
                            think.strategy.target_id is not None
                            or think.strategy.value is not None
                            or bool(think.strategy.keyboard_sequence)
                            or bool(think.strategy.canvas_params)
                        )
                        has_executable_payload = has_payload and has_required_target

                        if (
                            has_executable_payload
                            and not is_same
                            and top_act not in ["WAIT", "FAST_FORWARD", "", "NONE"]
                        ):
                            print(f"\U0001F517 Merging Top-Level '{top_act} {top_tid}' into Sequence Start.")
                            step1 = {
                                "action": think.strategy.action,
                                "target_id": think.strategy.target_id,
                                "value": think.strategy.value,
                                "repeat_count": think.strategy.repeat_count or 1,
                                "keyboard_sequence": think.strategy.keyboard_sequence,
                                "canvas_params": think.strategy.canvas_params,
                            }
                            seq.insert(0, step1)

                    executed_sequence = seq
                    print(f"\U0001F517 Action Sequence Detected: {len(seq)} steps. Executing in Batch.")
                    result = await self.executor.execute_sequence(
                        runtime=self.runtime,
                        sequence=seq,
                        candidates=built.observation.interactive_targets,
                    )
                else:
                    result = await self.executor.execute(
                        runtime=self.runtime,
                        action=think.strategy.action,
                        target_id=think.strategy.target_id,
                        value=think.strategy.value,
                        candidates=built.observation.interactive_targets,
                        keyboard_sequence=think.strategy.keyboard_sequence,
                        canvas_params=think.strategy.canvas_params,
                        repeat_count=think.strategy.repeat_count or 1,
                    )

                print(f"   -> Result: {result.status} | {result.action_description}")

                result_dict = result.to_dict()
                if debug_artifacts:
                    self._write_json_artifact(
                        f"{current_debug_dir}/step_{step}_06_action_result.json",
                        result_dict,
                    )

                self.actions_total += 1
                history_action = think.strategy.action
                history_target_id = think.strategy.target_id
                history_status = result.status
                history_summary = result.action_description
                code_attempt: dict[str, Any] | None = None

                if executed_sequence:
                    history_action = self._sequence_label(executed_sequence)
                    first_target = self._coerce_int(executed_sequence[0].get("target_id"))
                    history_target_id = first_target if first_target is not None else think.strategy.target_id
                    history_summary, code_attempt = self._summarize_sequence_for_history(
                        executed_sequence,
                        result,
                        built.observation.interactive_targets,
                    )

                history_item = ActionHistoryItem.build(
                    action=history_action,
                    target_id=history_target_id,
                    status=history_status,
                    result_summary=history_summary,
                )
                self.history.append(history_item)
                if code_attempt and history_status == "success":
                    self._pending_code_submit = {
                        "url": current_url,
                        "history_index": len(self.history) - 1,
                        "code": str(code_attempt.get("code", "")),
                    }

                if executed_sequence:
                    for sequence_step in executed_sequence:
                        if not isinstance(sequence_step, dict):
                            continue
                        action_name = str(sequence_step.get("action", "")).upper().strip()
                        if not action_name:
                            continue
                        logger.count_action(skill=action_name, realism_mode="strict")
                else:
                    action_name = str(think.strategy.action or "UNKNOWN").upper().strip() or "UNKNOWN"
                    realism_mode = "forced" if result.effects.get("force_clicked") else "strict"
                    logger.count_action(skill=action_name, realism_mode=realism_mode)
                logger.event("action_executed", result_dict)

                if think.strategy.action_sequence:
                    continue

                if think.strategy.next_action and result.status == "success":
                    print(f"\U0001F517 Chained Action Detected: {think.strategy.next_action}")
                    next_action = think.strategy.next_action
                    next_target = think.strategy.next_target_id
                    next_value = think.strategy.next_value

                    next_result = await self.executor.execute(
                        runtime=self.runtime,
                        action=next_action,
                        target_id=next_target,
                        value=next_value,
                        candidates=built.observation.interactive_targets,
                        keyboard_sequence=None,
                    )

                    print(f"   -> Chained Result: {next_result.status} | {next_result.action_description}")

                    self.actions_total += 1

                    next_history = ActionHistoryItem.build(
                        action=next_action,
                        target_id=next_target,
                        status=next_result.status,
                        result_summary=next_result.action_description,
                    )
                    self.history.append(next_history)

                    next_realism = "forced" if next_result.effects.get("force_clicked") else "strict"
                    logger.count_action(skill=next_action, realism_mode=next_realism)
                    logger.event("action_executed", next_result.to_dict())

        except Exception as exc:
            reason = f"error: {exc}"
            logger.event("error", {"message": str(exc)})
        finally:
            await self.runtime.stop()
            logger.close(monotonic() - start)

        return RunOutcome(
            success=success,
            elapsed_seconds=monotonic() - start,
            reason=reason,
            success_evidence=success_evidence,
        )


