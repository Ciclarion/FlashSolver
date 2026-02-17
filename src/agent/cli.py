from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path

from .config import AgentConfig, LLMProvider
from .engine import AgentEngine

try:
    from dotenv import load_dotenv
except ImportError:
    load_dotenv = None

if load_dotenv is not None:
    env_path = Path(__file__).parent.parent.parent / ".env"
    load_dotenv(dotenv_path=env_path)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Computer-use AI agent for adversarial web challenges")
    parser.add_argument("url", help="Start URL")
    parser.add_argument("--provider", choices=[LLMProvider.OLLAMA.value, LLMProvider.OPENAI.value], default=None)
    parser.add_argument("--model", default=None)
    parser.add_argument("--headless", action="store_true", default=False)
    parser.add_argument("--max-run-seconds", type=int, default=None)
    parser.add_argument("--max-actions", type=int, default=None)
    parser.add_argument("--stats", default=None, help="stats HTML report path")
    parser.add_argument("--log-level", choices=["info", "debug"], default=None)
    return parser


async def _run_async(args: argparse.Namespace) -> int:
    config = AgentConfig.from_env(args.url)
    if args.provider:
        config.provider.provider = LLMProvider(args.provider)
    if args.model:
        config.provider.model = args.model
    if args.headless:
        config.headless = True
    if args.max_run_seconds:
        config.budgets.max_run_seconds = args.max_run_seconds
    if args.max_actions:
        config.budgets.max_actions_total = args.max_actions
    if args.stats:
        config.logging.stats_path = args.stats
    if args.log_level:
        config.logging.log_level = args.log_level

    engine = AgentEngine(config)
    outcome = await engine.run()
    print(
        json.dumps(
            {
                "success": outcome.success,
                "elapsed_seconds": round(outcome.elapsed_seconds, 3),
                "reason": outcome.reason,
                "success_evidence": outcome.success_evidence,
                "logs": {
                    "stats_path": config.logging.stats_path,
                },
            },
            ensure_ascii=True,
        )
    )
    return 0 if outcome.success else 1


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    code = asyncio.run(_run_async(args))
    raise SystemExit(code)


if __name__ == "__main__":
    main()
