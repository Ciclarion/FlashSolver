from __future__ import annotations

import json
from typing import Any


def extract_json_object(raw: str) -> str | None:
    raw = raw.strip()
    if raw.startswith("{") and raw.endswith("}"):
        return raw
    first = raw.find("{")
    last = raw.rfind("}")
    if first == -1 or last == -1 or last <= first:
        return None
    return raw[first : last + 1]


def parse_json_strict(raw: str) -> dict[str, Any]:
    payload = extract_json_object(raw)
    if payload is None:
        raise ValueError("No JSON object found in LLM response")
    data = json.loads(payload)
    if not isinstance(data, dict):
        raise ValueError("LLM response root must be a JSON object")
    return data
