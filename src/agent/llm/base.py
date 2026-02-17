from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any


@dataclass(slots=True)
class LLMGeneration:
    raw_text: str
    usage: dict[str, Any]
    model: str
    provider: str


class LLMClient(ABC):
    @abstractmethod
    async def generate(self, system_prompt: str, user_prompt: str) -> LLMGeneration:
        raise NotImplementedError
