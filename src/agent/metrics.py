from __future__ import annotations

from dataclasses import dataclass, field
from html import escape
import json
from pathlib import Path
from typing import Any


def _to_non_negative_int(value: Any, default: int = 0) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default
    return parsed if parsed >= 0 else default


def _extract_llm_token_usage(
    usage: dict[str, Any],
    user_prompt: str,
    completion: str,
) -> tuple[int, int]:
    prompt_tokens = usage.get("prompt_tokens")
    completion_tokens = usage.get("completion_tokens")
    if prompt_tokens is None:
        prompt_tokens = usage.get("prompt_eval_count")
    if completion_tokens is None:
        completion_tokens = usage.get("eval_count")
    if prompt_tokens is None:
        prompt_tokens = usage.get("approx_prompt_tokens")
    if completion_tokens is None:
        completion_tokens = usage.get("approx_completion_tokens")
    if prompt_tokens is None:
        prompt_tokens = max(1, len(user_prompt) // 4) if user_prompt else 0
    if completion_tokens is None:
        completion_tokens = max(1, len(completion) // 4) if completion else 0
    return _to_non_negative_int(prompt_tokens), _to_non_negative_int(completion_tokens)


def _render_stats_report_html(stats: dict[str, Any]) -> str:
    step_rows: list[str] = []
    for step in stats.get("challenge_steps", []):
        if not isinstance(step, dict):
            continue
        step_rows.append(
            "<tr>"
            f"<td>{escape(str(step.get('index', '')))}</td>"
            f"<td>{escape(str(step.get('url', '')))}</td>"
            f"<td>{escape(str(step.get('duration_seconds', '')))}</td>"
            f"<td>{escape(str(step.get('llm_calls', '')))}</td>"
            f"<td>{escape(str(step.get('llm_prompt_tokens', '')))}</td>"
            f"<td>{escape(str(step.get('llm_completion_tokens', '')))}</td>"
            f"<td>{escape(str(step.get('llm_total_tokens', '')))}</td>"
            "</tr>"
        )
    if not step_rows:
        step_rows.append('<tr><td colspan="7">No challenge step data</td></tr>')

    def card(title: str, value: Any) -> str:
        return (
            '<div class="card">'
            f'<div class="title">{escape(title)}</div>'
            f'<div class="value">{escape(str(value))}</div>'
            "</div>"
        )

    cards = "".join(
        [
            card("Total Duration (s)", stats.get("duration_total_seconds", 0)),
            card("Total Steps", stats.get("step_count", 0)),
            card("Total Actions", stats.get("action_count", 0)),
            card("Total LLM Calls", stats.get("llm_calls", 0)),
            card("Input Tokens", stats.get("llm_prompt_tokens", 0)),
            card("Output Tokens", stats.get("llm_completion_tokens", 0)),
            card("Total Tokens", stats.get("llm_total_tokens", 0)),
        ]
    )

    return (
        "<!doctype html>"
        '<html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        "<title>Agent Run Report</title>"
        "<style>"
        ":root{--bg:#f6f8fb;--panel:#fff;--text:#1c2430;--muted:#6c7a89;--line:#dbe3ec;--accent:#2f80ed}"
        "*{box-sizing:border-box}body{margin:0;padding:24px;background:var(--bg);color:var(--text);font-family:Segoe UI,Arial,sans-serif}"
        "h1{margin:0 0 14px 0;font-size:26px}h2{margin:26px 0 12px 0;font-size:18px}"
        ".cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:12px}"
        ".card{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:12px 14px}"
        ".title{font-size:12px;color:var(--muted);margin-bottom:6px}.value{font-size:24px;font-weight:700;color:var(--accent)}"
        ".panel{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:12px 14px}"
        "table{width:100%;border-collapse:collapse;font-size:14px}th,td{border-bottom:1px solid var(--line);padding:9px 8px;text-align:left;vertical-align:top}"
        "th{background:#f0f4f9;font-weight:600}tr:last-child td{border-bottom:none}"
        ".mono{font-family:Consolas,Monaco,monospace;font-size:12px;word-break:break-all}"
        "</style></head><body>"
        "<h1>Agent Run Report</h1>"
        f'<div class="cards">{cards}</div>'
        '<h2>Challenge Steps (by URL change)</h2>'
        '<div class="panel"><table><thead><tr>'
        "<th>#</th><th>URL</th><th>Duration (s)</th><th>LLM Calls</th>"
        "<th>Input Tokens</th><th>Output Tokens</th><th>Total Tokens</th>"
        "</tr></thead><tbody>"
        f"{''.join(step_rows)}"
        "</tbody></table></div>"
        "</body></html>"
    )


@dataclass(slots=True)
class ChallengeStepStats:
    index: int
    url: str
    started_at_seconds: float
    ended_at_seconds: float = 0.0
    llm_calls: int = 0
    llm_prompt_tokens: int = 0
    llm_completion_tokens: int = 0

    def close(self, ended_at_seconds: float) -> None:
        self.ended_at_seconds = max(self.started_at_seconds, ended_at_seconds)

    def to_dict(self) -> dict[str, Any]:
        duration_seconds = max(0.0, self.ended_at_seconds - self.started_at_seconds)
        total_tokens = self.llm_prompt_tokens + self.llm_completion_tokens
        return {
            "index": self.index,
            "url": self.url,
            "duration_seconds": round(duration_seconds, 3),
            "llm_calls": self.llm_calls,
            "llm_prompt_tokens": self.llm_prompt_tokens,
            "llm_completion_tokens": self.llm_completion_tokens,
            "llm_total_tokens": total_tokens,
            "llm_tokens": {
                "input": self.llm_prompt_tokens,
                "output": self.llm_completion_tokens,
                "total": total_tokens,
            },
        }


@dataclass(slots=True)
class RunStats:
    run_seconds: float = 0.0
    action_count: int = 0
    step_count: int = 0
    llm_calls: int = 0
    llm_prompt_tokens: int = 0
    llm_completion_tokens: int = 0
    skill_usage: dict[str, int] = field(default_factory=dict)
    realism_mode_counts: dict[str, int] = field(default_factory=dict)
    challenge_steps: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        llm_total_tokens = self.llm_prompt_tokens + self.llm_completion_tokens
        return {
            "run_seconds": round(self.run_seconds, 3),
            "duration_total_seconds": round(self.run_seconds, 3),
            "action_count": self.action_count,
            "step_count": self.step_count,
            "llm_calls": self.llm_calls,
            "llm_prompt_tokens": self.llm_prompt_tokens,
            "llm_completion_tokens": self.llm_completion_tokens,
            "llm_total_tokens": llm_total_tokens,
            "llm_tokens": {
                "input": self.llm_prompt_tokens,
                "output": self.llm_completion_tokens,
                "total": llm_total_tokens,
            },
            "challenge_steps": list(self.challenge_steps),
            "skill_usage": self.skill_usage,
            "realism_mode_counts": self.realism_mode_counts,
        }


class RunLogger:
    def __init__(self, stats_path: str, log_level: str = "info"):
        self.stats_path = Path(stats_path)
        self.log_level = (log_level or "info").strip().lower()
        self.debug_enabled = self.log_level == "debug"
        self.stats = RunStats()
        self._closed = False
        self.stats_path.parent.mkdir(parents=True, exist_ok=True)
        self._active_challenge_step: ChallengeStepStats | None = None
        self._completed_challenge_steps: list[ChallengeStepStats] = []

    def track_url(self, url: str, elapsed_seconds: float) -> None:
        normalized_url = str(url or "").strip()
        now = max(0.0, float(elapsed_seconds))
        if self._active_challenge_step is None:
            self._active_challenge_step = ChallengeStepStats(
                index=1,
                url=normalized_url,
                started_at_seconds=now,
            )
            return
        if normalized_url == self._active_challenge_step.url:
            return
        self._active_challenge_step.close(now)
        self._completed_challenge_steps.append(self._active_challenge_step)
        self._active_challenge_step = ChallengeStepStats(
            index=len(self._completed_challenge_steps) + 1,
            url=normalized_url,
            started_at_seconds=now,
        )

    def event(self, event_type: str, payload: dict[str, Any], level: str = "info") -> None:
        _ = (event_type, payload, level)
        return

    def debug(self, event_type: str, payload: dict[str, Any]) -> None:
        self.event(event_type, payload, level="debug")

    def count_step(self) -> None:
        self.stats.step_count += 1

    def count_action(self, skill: str, realism_mode: str) -> None:
        self.stats.action_count += 1
        self.stats.skill_usage[skill] = self.stats.skill_usage.get(skill, 0) + 1
        self.stats.realism_mode_counts[realism_mode] = self.stats.realism_mode_counts.get(realism_mode, 0) + 1

    def count_llm_usage(self, usage: dict[str, Any], user_prompt: str, completion: str) -> None:
        if not isinstance(usage, dict):
            usage = {}
        prompt_tokens, completion_tokens = _extract_llm_token_usage(usage, user_prompt, completion)
        self.stats.llm_calls += 1
        self.stats.llm_prompt_tokens += prompt_tokens
        self.stats.llm_completion_tokens += completion_tokens
        if self._active_challenge_step is not None:
            self._active_challenge_step.llm_calls += 1
            self._active_challenge_step.llm_prompt_tokens += prompt_tokens
            self._active_challenge_step.llm_completion_tokens += completion_tokens

    def close(self, run_seconds: float) -> None:
        if self._closed:
            return
        ended_at = max(0.0, float(run_seconds))
        self.stats.run_seconds = ended_at
        if self._active_challenge_step is not None:
            self._active_challenge_step.close(ended_at)
            self._completed_challenge_steps.append(self._active_challenge_step)
            self._active_challenge_step = None
        self.stats.challenge_steps = [step.to_dict() for step in self._completed_challenge_steps]

        stats_payload = self.stats.to_dict()
        self.stats_path.write_text(_render_stats_report_html(stats_payload), encoding="utf-8")
        self._closed = True
