from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Literal


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass(slots=True)
class Candidate:
    """Interactive element candidate extracted from the page."""
    id: int
    tag: str
    text: str = ""
    role: str = ""
    attrs: dict[str, str] = field(default_factory=dict)
    bbox: dict[str, float] = field(default_factory=dict)
    visible: bool = True
    offscreen: bool = False
    style_flags: dict[str, bool] = field(default_factory=dict)
    z_index: int = 0
    in_iframe: bool = False
    logic_tags: list[str] = field(default_factory=list)
    handler_code: str = ""
    interaction_capabilities: dict[str, Any] = field(default_factory=dict)
    selector: str = ""

    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "tag": self.tag,
            "text": self.text,
            "role": self.role,
            "attrs": dict(self.attrs),
            "bbox": dict(self.bbox),
            "visible": self.visible,
            "offscreen": self.offscreen,
            "style_flags": dict(self.style_flags),
            "z_index": self.z_index,
            "in_iframe": self.in_iframe,
            "logic_tags": list(self.logic_tags),
            "handler_code": self.handler_code,
            "interaction_capabilities": dict(self.interaction_capabilities),
            "selector": self.selector,
            "metadata": dict(self.metadata),
        }


@dataclass(slots=True)
class VisualHint:
    """Salient visual hint detected on the page."""
    content: str
    x: float
    y: float
    
    def to_dict(self) -> dict[str, Any]:
        return {"content": self.content, "x": self.x, "y": self.y}


@dataclass(slots=True)
class Obstruction:
    """Overlay or obstruction that can block interactions."""
    id: int
    type: str
    content: str
    z_index: int
    bbox: dict[str, float] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "type": self.type,
            "content": self.content,
            "z_index": self.z_index,
            "bbox": None if self.bbox is None else dict(self.bbox),
        }


@dataclass(slots=True)
class Cluster:
    """Clustered repetitive elements used for noise reduction."""
    id: int
    count: int
    desc: str
    tag: str
    ids: list[int]
    ignored: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "count": self.count,
            "desc": self.desc,
            "tag": self.tag,
            "ids": list(self.ids),
            "ignored": self.ignored,
        }


@dataclass(slots=True)
class Observation:
    """Complete runtime observation passed to the strategy layer."""
    meta: dict[str, Any]
    visual_hints: list[VisualHint]
    obstructions: list[Obstruction]
    clusters: list[Cluster]
    interactive_targets: list[Candidate]

    def to_dict(self) -> dict[str, Any]:
        return {
            "meta": self.meta,
            "visual_hints": [h.to_dict() for h in self.visual_hints],
            "obstructions": [o.to_dict() for o in self.obstructions],
            "clusters": [c.to_dict() for c in self.clusters],
            "interactive_targets": [t.to_dict() for t in self.interactive_targets],
        }
@dataclass(slots=True)
class StrategyResponse:
    """Normalized strategy response returned by the LLM."""
    reasoning: str
    action: str
    target_id: int | None = None
    value: str | None = None
    repeat_count: int | None = 1
    keyboard_sequence: list[str] | None = None
    canvas_params: dict[str, Any] | None = None
    next_action: str | None = None
    next_target_id: int | None = None
    next_value: str | None = None
    action_sequence: list[dict[str, Any]] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "reasoning": self.reasoning,
            "action": self.action,
            "target_id": self.target_id,
            "value": self.value,
            "repeat_count": self.repeat_count,
            "keyboard_sequence": None if self.keyboard_sequence is None else list(self.keyboard_sequence),
            "canvas_params": None if self.canvas_params is None else dict(self.canvas_params),
            "next_action": self.next_action,
            "next_target_id": self.next_target_id,
            "next_value": self.next_value,
            "action_sequence": None if self.action_sequence is None else [dict(step) for step in self.action_sequence],
        }

@dataclass(slots=True)
class SkillResult:
    """Result of action execution."""
    status: Literal["success", "failure", "error"]
    observations: str
    effects: dict[str, Any]
    action_description: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "observations": self.observations,
            "effects": dict(self.effects),
            "action_description": self.action_description,
        }


@dataclass(slots=True)
class ActionHistoryItem:
    """History item persisted between decision steps."""
    timestamp: str
    action: str
    target_id: int | None
    status: str
    result_summary: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "timestamp": self.timestamp,
            "action": self.action,
            "target_id": self.target_id,
            "status": self.status,
            "result_summary": self.result_summary,
        }

    @staticmethod
    def build(action: str, target_id: int | None, status: str, result_summary: str) -> "ActionHistoryItem":
        return ActionHistoryItem(
            timestamp=utc_now_iso(),
            action=action,
            target_id=target_id,
            status=status,
            result_summary=result_summary,
        )
