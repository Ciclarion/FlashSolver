from __future__ import annotations

from dataclasses import dataclass
import json
import re
import unicodedata
from typing import Any

from .config import AgentConfig, LLMProvider
from .llm import LLMClient, LLMGeneration, OllamaClient, OpenAIClient
from .models import StrategyResponse
from .prompts import system_prompt, user_prompt
from .utils import parse_json_strict

_STROKE_WORDS = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "un": 1,
    "deux": 2,
    "trois": 3,
    "quatre": 4,
    "cinq": 5,
}
_STROKE_COUNT_RE = re.compile(
    r"(?:draw|dessine|trace)?\s*(?:at\s+least|au\s+moins)?\s*(\d+|one|two|three|four|five|un|deux|trois|quatre|cinq)\s*(?:strokes?|traits?|lines?)"
)


@dataclass(slots=True)
class ThinkResult:
    strategy: StrategyResponse
    generation: LLMGeneration
    user_prompt: str
    system_prompt: str


class StrategyEngine:
    def __init__(self, config: AgentConfig):
        self.config = config
        self.client = self._build_client()
        self.system = system_prompt()

    def _build_client(self) -> LLMClient:
        provider = self.config.provider.provider
        if provider == LLMProvider.OLLAMA:
            return OllamaClient(self.config.provider)
        if provider == LLMProvider.OPENAI:
            return OpenAIClient(self.config.provider)
        raise ValueError(f"Unsupported provider: {provider}")

    async def think(
        self,
        observation: dict[str, Any],
        time_remaining_seconds: int,
        action_history: list[dict[str, Any]],
        prepared_user_prompt: str | None = None,
    ) -> ThinkResult:
        user = prepared_user_prompt or self.build_user_prompt(
            observation=observation,
            time_remaining_seconds=time_remaining_seconds,
            action_history=action_history,
        )

        # Fast-path reflex for a single safe interactive target.
        targets = observation.get("interactive_targets", [])
        if len(targets) == 1:
            t = targets[0]
            tags = t.get("logic_tags", [])
            tag_name = t.get("tag", "").lower()
            attrs = t.get("attrs", {})
            input_type = attrs.get("type", "").lower()
            caps = t.get("interaction_capabilities", {}) or {}
            cap_actions = set(caps.get("actions", []) or [])
            is_clickable = ("CLICK" in cap_actions) or tag_name in {"button", "a"}
            is_trap = "[TRAP]" in tags
            
            is_text_input = tag_name == "input" and input_type not in ["submit", "button", "checkbox", "radio", "image", "reset"]
            is_textarea = tag_name == "textarea"
            is_select = tag_name == "select"

            last_action_same = False
            if action_history:
                last_h = action_history[-1]
                if last_h.get('action') == 'CLICK' and last_h.get('target_id') == t['id'] and last_h.get('status') == 'success':
                    last_action_same = True

            if not is_trap and not is_text_input and not is_textarea and not is_select and not last_action_same and is_clickable:
                print(f"⚡ REFLEX EXECUTION: Single safe target {t['id']} detected.")
                reflex_strategy = StrategyResponse(
                    reasoning="REFLEX: Single interactive element found. Executing immediately.",
                    action="CLICK",
                    target_id=t["id"]
                )
                return ThinkResult(
                    strategy=reflex_strategy,
                    generation=LLMGeneration(
                        raw_text="REFLEX",
                        usage={"prompt_tokens": 0, "completion_tokens": 0},
                        model="reflex-engine",
                        provider="local"
                    ),
                    user_prompt=user,
                    system_prompt=self.system
                )
        try:
            generation = await self.client.generate(self.system, user)
            strategy = self._parse(generation.raw_text)
            strategy = self._post_process_strategy(strategy, observation)
        except Exception as exc:
            strategy = self._fallback_data(reason=f"llm_error:{str(exc)[:100]}")
            generation = LLMGeneration(
                raw_text=json.dumps(strategy.to_dict(), ensure_ascii=True),
                usage={"error": str(exc)[:220]},
                model=self.config.provider.model,
                provider=self.config.provider.provider.value,
            )
        return ThinkResult(strategy=strategy, generation=generation, user_prompt=user, system_prompt=self.system)

    def build_user_prompt(
        self,
        observation: dict[str, Any],
        time_remaining_seconds: int,
        action_history: list[dict[str, Any]],
    ) -> str:
        return user_prompt(
            observation=observation,
            time_remaining_seconds=time_remaining_seconds,
            action_history=action_history,
        )

    def _parse(self, raw: str) -> StrategyResponse:
        try:
            data = parse_json_strict(raw)
            action = str(data.get("action") or "").upper()
            repeat_count = max(1, min(20, data.get("repeat_count", 1)))
            canvas_params = data.get("canvas_params")

            if action == "CANVAS_DRAW":
                inferred_repeat = self._extract_stroke_count_from_text(data.get("reasoning", ""))
                if inferred_repeat is not None:
                    repeat_count = max(repeat_count, inferred_repeat)
                if not isinstance(canvas_params, dict) or not canvas_params.get("shape") or not canvas_params.get("coords"):
                    canvas_params = self._default_canvas_params_from_text(data.get("reasoning", ""))

            sequence = data.get("action_sequence")
            if isinstance(sequence, list):
                for step in sequence:
                    if not isinstance(step, dict):
                        continue
                    if str(step.get("action") or "").upper() != "CANVAS_DRAW":
                        continue
                    if not isinstance(step.get("canvas_params"), dict) or not step.get("canvas_params", {}).get("shape") or not step.get("canvas_params", {}).get("coords"):
                        step["canvas_params"] = self._default_canvas_params_from_text(str(step.get("reasoning") or data.get("reasoning") or ""))
                    if step.get("repeat_count") in (None, "", 0):
                        step_repeat = self._extract_stroke_count_from_text(str(step.get("reasoning") or data.get("reasoning") or ""))
                        if step_repeat:
                            step["repeat_count"] = step_repeat

            return StrategyResponse(
                reasoning=data.get("reasoning", ""),
                action=action,
                target_id=data.get("target_id"),
                value=data.get("value"),
                repeat_count=repeat_count,
                keyboard_sequence=data.get("keyboard_sequence"),
                canvas_params=canvas_params,
                next_action=data.get("next_action"),
                next_target_id=data.get("next_target_id"),
                next_value=data.get("next_value"),
                action_sequence=sequence,
            )
        except Exception:
            return self._fallback_data(reason="parse_failed")

    def _normalize_text(self, text: str) -> str:
        normalized = unicodedata.normalize("NFKD", text or "")
        return normalized.encode("ascii", "ignore").decode("ascii").lower()

    def _extract_stroke_count_from_text(self, text: str) -> int | None:
        t = self._normalize_text(text)
        m = _STROKE_COUNT_RE.search(t)
        if not m:
            return None
        token = m.group(1)
        if token.isdigit():
            return max(1, min(20, int(token)))
        return _STROKE_WORDS.get(token)

    def _default_canvas_params_from_text(self, text: str) -> dict[str, Any]:
        t = self._normalize_text(text)
        if "circle" in t or "cercle" in t:
            return {"shape": "circle", "coords": [120, 80, 40]}
        if "square" in t or "carre" in t:
            return {"shape": "rect", "coords": [60, 40, 80, 80]}
        if "rect" in t:
            return {"shape": "rect", "coords": [50, 35, 120, 70]}
        return {"shape": "line", "coords": [20, 20, 180, 80]}

    def _is_valid_canvas_params(self, canvas_params: Any) -> bool:
        if not isinstance(canvas_params, dict):
            return False
        shape = str(canvas_params.get("shape") or "").strip().lower()
        coords = canvas_params.get("coords")
        if shape not in {"line", "stroke", "rect", "rectangle", "circle"}:
            return False
        if not isinstance(coords, list):
            return False
        if shape == "circle":
            return len(coords) >= 3
        return len(coords) >= 4

    def _canvas_instruction_text(self, observation: dict[str, Any], reasoning: str) -> str:
        chunks: list[str] = []
        if isinstance(reasoning, str) and reasoning.strip():
            chunks.append(reasoning)

        meta = observation.get("meta", {}) or {}
        meta_text = meta.get("text")
        if isinstance(meta_text, str) and meta_text.strip():
            chunks.append(meta_text[:1800])

        visual_hints = observation.get("visual_hints", []) or []
        for hint in visual_hints[:40]:
            if not isinstance(hint, dict):
                continue
            content = hint.get("content")
            if isinstance(content, str) and content.strip():
                chunks.append(content)

        return self._normalize_text(" ".join(chunks))

    def _pick_canvas_target_id(self, observation: dict[str, Any]) -> int | None:
        targets = observation.get("interactive_targets", []) or []
        best_id: int | None = None
        best_score = float("-inf")

        for target in targets:
            if not isinstance(target, dict):
                continue
            raw_id = target.get("id")
            if not isinstance(raw_id, int):
                continue

            tag = str(target.get("tag") or "").lower()
            caps = target.get("interaction_capabilities") or {}
            actions = set(caps.get("actions") or [])
            is_canvas = tag == "canvas" or "CANVAS_DRAW" in actions
            if not is_canvas:
                continue

            score = 0.0
            if tag == "canvas":
                score += 8
            if "CANVAS_DRAW" in actions:
                score += 8
            if target.get("visible") is True:
                score += 4
            if target.get("offscreen") is False:
                score += 3

            bbox = target.get("bbox") or {}
            if isinstance(bbox, dict):
                try:
                    area = float(bbox.get("width", 0)) * float(bbox.get("height", 0))
                    score += min(6.0, max(0.0, area / 10000.0))
                except Exception:
                    pass

            if score > best_score:
                best_score = score
                best_id = raw_id

        return best_id

    def _repair_canvas_step(self, step: dict[str, Any], *, fallback_target_id: int | None, instruction_text: str) -> None:
        if not isinstance(step, dict):
            return

        if step.get("target_id") is None and fallback_target_id is not None:
            step["target_id"] = fallback_target_id

        if not self._is_valid_canvas_params(step.get("canvas_params")):
            step["canvas_params"] = self._default_canvas_params_from_text(instruction_text)

        if step.get("repeat_count") in (None, "", 0):
            inferred_repeat = self._extract_stroke_count_from_text(instruction_text)
            if inferred_repeat:
                step["repeat_count"] = inferred_repeat

    def _extract_required_progress(self, observation: dict[str, Any], thresholds: set[int]) -> tuple[int, int] | None:
        meta = observation.get("meta") or {}
        dom_tree = meta.get("dom_tree") or {}
        dom_text = str(dom_tree.get("text") or "")
        best: tuple[int, int] | None = None
        for match in re.finditer(r"\b(\d+)\s*/\s*(\d+)\b", dom_text):
            current = int(match.group(1))
            total = int(match.group(2))
            if total <= 1:
                continue
            if thresholds and total not in thresholds:
                continue
            if current > total:
                continue
            candidate = (max(0, current), total)
            if best is None:
                best = candidate
                continue
            # Prefer the tightest remaining gap to track active gate progress.
            best_gap = best[1] - best[0]
            cand_gap = candidate[1] - candidate[0]
            if cand_gap < best_gap:
                best = candidate
        return best

    def _has_click_capability(self, target: dict[str, Any]) -> bool:
        caps = target.get("interaction_capabilities") or {}
        actions = caps.get("actions") or []
        for action in actions:
            if str(action).upper() == "CLICK":
                return True
        tag = str(target.get("tag") or "").lower()
        return tag in {"button", "a"}

    def _looks_guarded_finalizer(self, handler_code: str) -> bool:
        code = str(handler_code or "")
        if not code:
            return False
        return bool(re.search(r"if\s*\([^)]*<\s*\d+[^)]*\)\s*return\b", code, flags=re.IGNORECASE))

    def _extract_guard_threshold(self, handler_code: str) -> int | None:
        code = str(handler_code or "")
        if not code:
            return None
        match = re.search(r"<\s*(\d+)", code)
        if not match:
            return None
        value = int(match.group(1))
        if value <= 1:
            return None
        return value

    def _pick_progress_candidate(self, observation: dict[str, Any], *, excluded_id: int | None) -> int | None:
        targets = observation.get("interactive_targets", []) or []
        best_id: int | None = None
        best_score = float("-inf")

        for raw_target in targets:
            if not isinstance(raw_target, dict):
                continue
            target_id = raw_target.get("id")
            if not isinstance(target_id, int):
                continue
            if excluded_id is not None and target_id == excluded_id:
                continue
            if "[TRAP]" in (raw_target.get("logic_tags") or []):
                continue
            if not self._has_click_capability(raw_target):
                continue

            handler_code = str(raw_target.get("handler_code") or "")
            if self._looks_guarded_finalizer(handler_code):
                continue

            score = 0.0
            if handler_code:
                score += 1.5
            if re.search(r"[+\-]\s*\d+", handler_code):
                score += 3.0
            if re.search(r"\w+\([^)]*[+\-][^)]*\)", handler_code):
                score += 1.5

            tag = str(raw_target.get("tag") or "").lower()
            if tag == "button":
                score += 0.5
            if raw_target.get("visible", True) is True:
                score += 0.5

            if excluded_id is not None:
                score += max(0.0, 2.0 - min(2.0, abs(target_id - excluded_id) / 10.0))

            if score > best_score:
                best_score = score
                best_id = target_id

        return best_id

    def _apply_guarded_progress_heuristic(self, strategy: StrategyResponse, observation: dict[str, Any]) -> None:
        targets = observation.get("interactive_targets", []) or []
        by_id: dict[int, dict[str, Any]] = {}
        has_guarded_finalizer = False
        guard_thresholds: set[int] = set()
        for raw_target in targets:
            if not isinstance(raw_target, dict):
                continue
            target_id = raw_target.get("id")
            if not isinstance(target_id, int):
                continue
            by_id[target_id] = raw_target
            handler_code = str(raw_target.get("handler_code") or "")
            if self._looks_guarded_finalizer(handler_code):
                has_guarded_finalizer = True
                threshold = self._extract_guard_threshold(handler_code)
                if threshold is not None:
                    guard_thresholds.add(threshold)

        if not has_guarded_finalizer:
            return

        progress = self._extract_required_progress(observation, guard_thresholds)
        if not progress:
            return
        current, total = progress
        if current >= total:
            return

        sequence = strategy.action_sequence if isinstance(strategy.action_sequence, list) else None
        if sequence:
            for step in sequence:
                if not isinstance(step, dict):
                    continue
                step_action = str(step.get("action") or "").upper()
                if step_action == "WAIT":
                    alt_target = self._pick_progress_candidate(observation, excluded_id=None)
                    if alt_target is not None:
                        step["action"] = "CLICK"
                        step["target_id"] = alt_target
                        step["value"] = None
                        step["repeat_count"] = 1
                    continue
                if step_action != "CLICK":
                    continue
                step_target = step.get("target_id")
                if isinstance(step_target, bool):
                    continue
                if not isinstance(step_target, int):
                    continue
                target = by_id.get(step_target)
                if not target:
                    continue
                handler_code = str(target.get("handler_code") or "")
                if not self._looks_guarded_finalizer(handler_code):
                    continue
                alt_target = self._pick_progress_candidate(observation, excluded_id=step_target)
                if alt_target is not None:
                    step["target_id"] = alt_target
            return

        if strategy.action == "WAIT" and has_guarded_finalizer:
            alt_target = self._pick_progress_candidate(observation, excluded_id=None)
            if alt_target is not None:
                strategy.action = "CLICK"
                strategy.target_id = alt_target
                strategy.value = None
                strategy.repeat_count = 1
                strategy.action_sequence = None
            return

        if strategy.action != "CLICK" or strategy.target_id is None:
            return
        target = by_id.get(strategy.target_id)
        if not target:
            return
        handler_code = str(target.get("handler_code") or "")
        if not self._looks_guarded_finalizer(handler_code):
            return

        alt_target = self._pick_progress_candidate(observation, excluded_id=strategy.target_id)
        if alt_target is None:
            return
        strategy.target_id = alt_target

    def _post_process_strategy(self, strategy: StrategyResponse, observation: dict[str, Any]) -> StrategyResponse:
        instruction_text = self._canvas_instruction_text(observation, strategy.reasoning)
        fallback_canvas_id = self._pick_canvas_target_id(observation)

        if strategy.action == "CANVAS_DRAW":
            if strategy.target_id is None and fallback_canvas_id is not None:
                strategy.target_id = fallback_canvas_id
            if not self._is_valid_canvas_params(strategy.canvas_params):
                strategy.canvas_params = self._default_canvas_params_from_text(instruction_text)
            inferred_repeat = self._extract_stroke_count_from_text(instruction_text)
            if inferred_repeat:
                strategy.repeat_count = max(strategy.repeat_count or 1, inferred_repeat)

        sequence = strategy.action_sequence if isinstance(strategy.action_sequence, list) else None
        if sequence is not None:
            has_canvas_step = False
            for step in sequence:
                if not isinstance(step, dict):
                    continue
                action = str(step.get("action") or "").upper()
                if action != "CANVAS_DRAW":
                    continue
                has_canvas_step = True
                self._repair_canvas_step(step, fallback_target_id=fallback_canvas_id, instruction_text=instruction_text)

            if strategy.action == "CANVAS_DRAW" and not has_canvas_step:
                synthetic_step = {
                    "action": "CANVAS_DRAW",
                    "target_id": strategy.target_id if strategy.target_id is not None else fallback_canvas_id,
                    "canvas_params": strategy.canvas_params if self._is_valid_canvas_params(strategy.canvas_params) else self._default_canvas_params_from_text(instruction_text),
                    "repeat_count": strategy.repeat_count or 1,
                }
                if synthetic_step["target_id"] is not None:
                    sequence.insert(0, synthetic_step)

        self._apply_guarded_progress_heuristic(strategy, observation)
        return strategy

    def _fallback_data(self, reason: str) -> StrategyResponse:
        return StrategyResponse(
            reasoning=f"Fallback due to {reason}. Attempting cautious scroll.",
            action="SCROLL_TO",
            target_id=None,
            value="bottom"
        )
