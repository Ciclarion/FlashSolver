from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import os


class StrEnum(str, Enum):
    """Python <3.11 fallback for enum.StrEnum."""


class LLMProvider(StrEnum):
    OLLAMA = "ollama"
    OPENAI = "openai"


@dataclass(slots=True)
class BudgetConfig:
    max_run_seconds: int = 300
    max_actions_total: int = 150


@dataclass(slots=True)
class LoggingConfig:
    stats_path: str = "stats.html"
    log_level: str = "info"


@dataclass(slots=True)
class ProviderConfig:
    provider: LLMProvider = LLMProvider.OLLAMA
    model: str = "qwen3:14b-q8_0"
    temperature: float = 0.2
    top_p: float = 0.9
    max_tokens: int = 700
    ollama_base_url: str = "http://127.0.0.1:11434"
    openai_base_url: str = "https://api.openai.com/v1"
    openai_api_key: str | None = None
    request_timeout_seconds: int = 45
    max_retries: int = 2
    retry_backoff_seconds: float = 0.75


@dataclass(slots=True)
class AgentConfig:
    start_url: str
    headless: bool = False
    user_agent: str = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/123.0.0.0 Safari/537.36"
    viewport_width: int = 1440
    viewport_height: int = 900
    budgets: BudgetConfig = field(default_factory=BudgetConfig)
    logging: LoggingConfig = field(default_factory=LoggingConfig)
    provider: ProviderConfig = field(default_factory=ProviderConfig)

    @staticmethod
    def from_env(start_url: str) -> "AgentConfig":
        provider = LLMProvider(os.getenv("AGENT_PROVIDER", LLMProvider.OLLAMA.value))
        model = os.getenv("AGENT_MODEL", "qwen3:14b-q8_0")
        openai_key = os.getenv("OPENAI_API_KEY")
        run_seconds = int(os.getenv("AGENT_MAX_RUN_SECONDS", "300"))
        return AgentConfig(
            start_url=start_url,
            headless=os.getenv("AGENT_HEADLESS", "0") == "1",
            provider=ProviderConfig(
                provider=provider,
                model=model,
                openai_api_key=openai_key,
                ollama_base_url=os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434"),
                openai_base_url=os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1"),
                max_retries=max(0, int(os.getenv("AGENT_LLM_MAX_RETRIES", "2"))),
                retry_backoff_seconds=max(0.1, float(os.getenv("AGENT_LLM_RETRY_BACKOFF", "0.75"))),
            ),
            budgets=BudgetConfig(max_run_seconds=run_seconds),
            logging=LoggingConfig(log_level=os.getenv("AGENT_LOG_LEVEL", "info")),
        )
