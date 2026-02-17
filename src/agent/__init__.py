"""Computer-use AI agent for adversarial web challenges."""

from .config import AgentConfig

__all__ = ["AgentConfig", "AgentEngine"]


def __getattr__(name: str):
    if name == "AgentEngine":
        from .engine import AgentEngine

        return AgentEngine
    raise AttributeError(name)
