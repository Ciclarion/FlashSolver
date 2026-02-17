from __future__ import annotations

import asyncio
import json
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from ..config import ProviderConfig
from .base import LLMClient, LLMGeneration


def _normalize_ollama_base_url(base_url: str) -> str:
    normalized = base_url.rstrip("/")
    if normalized.endswith("/api"):
        normalized = normalized[:-4]
    return normalized


def _post_json(url: str, payload: dict[str, Any], headers: dict[str, str], timeout: int) -> dict[str, Any]:
    body = json.dumps(payload).encode("utf-8")
    request = Request(url, data=body, headers=headers, method="POST")
    with urlopen(request, timeout=timeout) as response:
        content = response.read().decode("utf-8")
    return json.loads(content)


def _get_json(url: str, timeout: int) -> dict[str, Any]:
    request = Request(url, headers={"Accept": "application/json"}, method="GET")
    with urlopen(request, timeout=timeout) as response:
        content = response.read().decode("utf-8")
    return json.loads(content)


def _extract_http_error(exc: HTTPError) -> str:
    body_text = ""
    try:
        body_text = exc.read().decode("utf-8", errors="replace")
    except Exception:
        body_text = ""
    if body_text:
        try:
            payload = json.loads(body_text)
            if isinstance(payload, dict) and payload.get("error"):
                return str(payload["error"])
        except Exception:
            return body_text.strip()
    return str(exc)


def _choose_compatible_model(requested_model: str, available_models: list[str]) -> str | None:
    if not available_models:
        return None
    normalized = requested_model.strip().lower()
    if not normalized:
        return None
    available = [name.strip() for name in available_models if isinstance(name, str) and name.strip()]
    available_lower = {name.lower(): name for name in available}
    if normalized in available_lower:
        return available_lower[normalized]

    base = normalized.split("-q", 1)[0]
    candidates = [name for name in available if name.lower().startswith(base + "-")]
    if not candidates:
        candidates = [name for name in available if name.lower().startswith(base)]
    if not candidates:
        return None

    def sort_key(name: str) -> tuple[int, int, str]:
        lower = name.lower()
        score_quant = 0 if "-q" in lower else 1
        score_len = len(name)
        return (score_quant, score_len, lower)

    return sorted(candidates, key=sort_key)[0]


async def _post_json_with_retry(
    *,
    url: str,
    payload: dict[str, Any],
    headers: dict[str, str],
    timeout: int,
    max_retries: int,
    backoff_seconds: float,
) -> dict[str, Any]:
    last_error: Exception | None = None
    retries = max(0, max_retries)
    for attempt in range(retries + 1):
        try:
            return await asyncio.to_thread(_post_json, url, payload, headers, timeout)
        except HTTPError as exc:
            if 400 <= exc.code < 500 and exc.code != 429:
                raise
            last_error = exc
            if attempt >= retries:
                break
            sleep_for = backoff_seconds * (2**attempt) + 0.05 * (attempt + 1)
            await asyncio.sleep(sleep_for)
        except Exception as exc:
            last_error = exc
            if attempt >= retries:
                break
            sleep_for = backoff_seconds * (2**attempt) + 0.05 * (attempt + 1)
            await asyncio.sleep(sleep_for)
    if last_error is None:
        raise RuntimeError("Unknown LLM HTTP failure")
    raise last_error


class OllamaClient(LLMClient):
    def __init__(self, config: ProviderConfig):
        self.config = config
        self._resolved_model: str | None = None
        self._model_resolution_checked = False
        self._last_model_auto_selected = False

    async def _resolve_model_name(self) -> str:
        if self._model_resolution_checked and self._resolved_model:
            return self._resolved_model

        requested = self.config.model
        base_url = _normalize_ollama_base_url(self.config.ollama_base_url)
        tags_url = f"{base_url}/api/tags"
        self._model_resolution_checked = True
        self._last_model_auto_selected = False
        self._resolved_model = requested
        try:
            data = await asyncio.to_thread(_get_json, tags_url, self.config.request_timeout_seconds)
            models = data.get("models", [])
            names = [str(item.get("name", "")).strip() for item in models if isinstance(item, dict)]
            names = [name for name in names if name]
            chosen = _choose_compatible_model(requested, names)
            if chosen:
                self._resolved_model = chosen
                self._last_model_auto_selected = chosen != requested
        except Exception:
            # Keep requested model when model list is unavailable.
            self._resolved_model = requested
            self._last_model_auto_selected = False
        return self._resolved_model

    async def generate(self, system_prompt: str, user_prompt: str) -> LLMGeneration:
        base_url = _normalize_ollama_base_url(self.config.ollama_base_url)
        model = await self._resolve_model_name()
        url = f"{base_url}/api/generate"
        payload = {
            "model": model,
            "system": system_prompt,
            "prompt": user_prompt,
            "stream": False,
            "format": "json",
            "options": {
                "temperature": self.config.temperature,
                "top_p": self.config.top_p,
                "num_predict": self.config.max_tokens,
            },
        }
        headers = {"Content-Type": "application/json"}
        try:
            data = await _post_json_with_retry(
                url=url,
                payload=payload,
                headers=headers,
                timeout=self.config.request_timeout_seconds,
                max_retries=self.config.max_retries,
                backoff_seconds=self.config.retry_backoff_seconds,
            )
        except HTTPError as exc:
            message = _extract_http_error(exc)
            if exc.code == 404 and "model" in message.lower() and "not found" in message.lower():
                raise RuntimeError(
                    f"Ollama model '{payload['model']}' not found. "
                    f"Try `ollama pull {self.config.model}` or use `--model <installed_model>`."
                ) from exc
            raise RuntimeError(f"Ollama HTTP error {exc.code}: {message}") from exc

        text = str(data.get("response", "")).strip()
        usage = {
            "prompt_eval_count": data.get("prompt_eval_count"),
            "eval_count": data.get("eval_count"),
            "total_duration": data.get("total_duration"),
        }
        if self._last_model_auto_selected and model != self.config.model:
            usage["resolved_model"] = model
        if usage["prompt_eval_count"] is None:
            usage["approx_prompt_tokens"] = max(1, len(user_prompt) // 4)
            usage["approx_completion_tokens"] = max(1, len(text) // 4)
        return LLMGeneration(raw_text=text, usage=usage, model=model, provider="ollama")


class OpenAIClient(LLMClient):
    def __init__(self, config: ProviderConfig):
        if not config.openai_api_key:
            raise ValueError("OPENAI_API_KEY is required for OpenAI provider")
        self.config = config

    async def generate(self, system_prompt: str, user_prompt: str) -> LLMGeneration:
        url = f"{self.config.openai_base_url.rstrip('/')}/chat/completions"
        payload = {
            "model": self.config.model,
            "temperature": self.config.temperature,
            "top_p": self.config.top_p,
            "max_tokens": self.config.max_tokens,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.config.openai_api_key}",
        }
        data = await _post_json_with_retry(
            url=url,
            payload=payload,
            headers=headers,
            timeout=self.config.request_timeout_seconds,
            max_retries=self.config.max_retries,
            backoff_seconds=self.config.retry_backoff_seconds,
        )
        choices = data.get("choices", [])
        if not choices:
            raise RuntimeError("OpenAI returned no choices")
        text = str(choices[0]["message"]["content"]).strip()
        usage = data.get("usage", {})
        return LLMGeneration(raw_text=text, usage=usage, model=self.config.model, provider="openai")
