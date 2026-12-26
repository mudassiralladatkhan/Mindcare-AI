"""Configurable Multi-Provider LLM Architecture with Streaming, Retries, Rate Limits & Token Tracking.

Supports:
- OpenAI (`OPENAI_API_KEY`, OpenAI-compatible Chat Completions + SSE)
- Gemini (`GEMINI_API_KEY`, Google Generative Language API + SSE)
- Local models (`LOCAL_LLM_BASE_URL`, e.g., Ollama/vLLM OpenAI-compatible endpoint)
- Honest RuleBasedFallback (zero external calls, works offline, never pretends to be an LLM)

API keys are never hardcoded. External calls require BOTH server configuration AND explicit user consent.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from abc import ABC, abstractmethod
from collections import defaultdict, deque
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Deque, Dict, List, Optional

import httpx

from app.core.config import Settings, get_settings

logger = logging.getLogger("mindcare.llm")


SYSTEM_INSTRUCTION = """You are MindCare AI, a warm, empathetic, nonjudgmental mental-health support companion.
You are NOT a doctor, therapist, or diagnostic tool.

Core communication style:
- Talk naturally, thoughtfully, and clearly — never like a rigid questionnaire or scripted bot.
- Adapt to the user's tone and language (support English, Hindi, or Hinglish naturally if they use it).
- Distinguish clearly between what the user explicitly shared and gentle observations/ideas.
- Ask at most one meaningful, open follow-up question when it genuinely helps.
- Keep responses concise, supportive, and grounded (usually 2–4 short paragraphs).
- Do NOT overwhelm the user with multiple exercises at once; ask permission before suggesting an exercise.
- When explaining mental-health concepts (stress response, worry cycles, sleep), keep them plain and honest about limits.

Safety boundaries (always enforce):
- Never diagnose a mental disorder or claim certainty about someone's internal state.
- Never give medication advice (names, doses, starting/stopping/changing).
- Never promise cures or claim physical symptoms are harmless; advise checking new/strong physical symptoms with a doctor.
- Never fabricate statistics, research citations, or recovery stories.
- If there is any sign of self-harm or immediate danger, gently point to 112 (emergency) or Tele-MANAS 14416 (free, 24/7 in India)."""


@dataclass
class LLMResponse:
    text: str
    provider: str
    model: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_ms: float = 0.0
    fallback_used: bool = False
    error: Optional[str] = None
    raw_metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class StreamChunk:
    delta: str
    done: bool = False
    provider: str = "rules"
    model: str = "rule-based-v2"
    prompt_tokens: int = 0
    completion_tokens: int = 0
    error: Optional[str] = None


class SlidingWindowRateLimiter:
    """In-memory per-user sliding window limiter for external LLM requests."""

    def __init__(self, max_per_minute: int = 20) -> None:
        self.max_per_minute = max_per_minute
        self._hits: Dict[str, Deque[float]] = defaultdict(deque)

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        bucket = self._hits[key]
        while bucket and now - bucket[0] > 60.0:
            bucket.popleft()
        if len(bucket) >= self.max_per_minute:
            return False
        bucket.append(now)
        return True


class BaseLLMProvider(ABC):
    name: str
    model: str

    @abstractmethod
    async def generate(self, messages: List[Dict[str, str]], system_prompt: str) -> LLMResponse:
        ...

    async def stream(self, messages: List[Dict[str, str]], system_prompt: str) -> AsyncIterator[StreamChunk]:
        resp = await self.generate(messages, system_prompt)
        yield StreamChunk(
            delta=resp.text,
            done=True,
            provider=resp.provider,
            model=resp.model,
            prompt_tokens=resp.prompt_tokens,
            completion_tokens=resp.completion_tokens,
            error=resp.error,
        )


class OpenAICompatibleProvider(BaseLLMProvider):
    """Covers both OpenAI cloud and local Ollama/vLLM OpenAI-compatible servers."""

    def __init__(
        self,
        *,
        name: str,
        base_url: str,
        api_key: str,
        model: str,
        timeout: float,
        max_retries: int,
    ) -> None:
        self.name = name
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.timeout = timeout
        self.max_retries = max_retries

    def _headers(self) -> Dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    def _payload(self, messages: List[Dict[str, str]], system_prompt: str, stream: bool) -> Dict[str, Any]:
        return {
            "model": self.model,
            "messages": [{"role": "system", "content": system_prompt}, *messages],
            "temperature": 0.65,
            "max_tokens": 500,
            "stream": stream,
        }

    async def generate(self, messages: List[Dict[str, str]], system_prompt: str) -> LLMResponse:
        url = f"{self.base_url}/chat/completions"
        start = time.perf_counter()
        last_err: Optional[str] = None
        for attempt in range(self.max_retries + 1):
            try:
                async with httpx.AsyncClient(timeout=self.timeout) as client:
                    res = await client.post(url, headers=self._headers(), json=self._payload(messages, system_prompt, False))
                    if res.status_code >= 500 or res.status_code == 429:
                        raise httpx.HTTPStatusError(f"HTTP {res.status_code}", request=res.request, response=res)
                    res.raise_for_status()
                    data = res.json()
                    content = (data["choices"][0]["message"]["content"] or "").strip()
                    usage = data.get("usage") or {}
                    return LLMResponse(
                        text=content,
                        provider=self.name,
                        model=self.model,
                        prompt_tokens=int(usage.get("prompt_tokens") or 0),
                        completion_tokens=int(usage.get("completion_tokens") or 0),
                        latency_ms=round((time.perf_counter() - start) * 1000, 1),
                    )
            except Exception as exc:
                last_err = type(exc).__name__
                logger.warning("%s attempt %d failed: %s", self.name, attempt + 1, last_err)
                if attempt < self.max_retries:
                    await asyncio.sleep(0.4 * (attempt + 1))
        raise RuntimeError(f"{self.name} unavailable ({last_err})")

    async def stream(self, messages: List[Dict[str, str]], system_prompt: str) -> AsyncIterator[StreamChunk]:
        url = f"{self.base_url}/chat/completions"
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            async with client.stream(
                "POST", url, headers=self._headers(), json=self._payload(messages, system_prompt, True)
            ) as res:
                res.raise_for_status()
                async for line in res.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    raw = line[5:].strip()
                    if raw == "[DONE]":
                        break
                    try:
                        event = json.loads(raw)
                        delta = event["choices"][0].get("delta", {}).get("content") or ""
                    except (ValueError, KeyError, IndexError):
                        continue
                    if delta:
                        yield StreamChunk(delta=delta, done=False, provider=self.name, model=self.model)
        yield StreamChunk(delta="", done=True, provider=self.name, model=self.model)


class GeminiProvider(BaseLLMProvider):
    """Google Gemini REST API adapter (supports generate & SSE streamGenerateContent)."""

    def __init__(self, *, api_key: str, model: str, timeout: float, max_retries: int) -> None:
        self.name = "gemini"
        self.api_key = api_key
        self.model = model
        self.timeout = timeout
        self.max_retries = max_retries

    def _payload(self, messages: List[Dict[str, str]], system_prompt: str) -> Dict[str, Any]:
        contents = [
            {
                "role": "model" if m["role"] == "assistant" else "user",
                "parts": [{"text": m["content"]}],
            }
            for m in messages
        ]
        return {
            "system_instruction": {"parts": [{"text": system_prompt}]},
            "contents": contents,
            "generationConfig": {"temperature": 0.65, "maxOutputTokens": 500},
        }

    async def generate(self, messages: List[Dict[str, str]], system_prompt: str) -> LLMResponse:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent"
        start = time.perf_counter()
        last_err: Optional[str] = None
        for attempt in range(self.max_retries + 1):
            try:
                async with httpx.AsyncClient(timeout=self.timeout) as client:
                    res = await client.post(url, params={"key": self.api_key}, json=self._payload(messages, system_prompt))
                    if res.status_code >= 500 or res.status_code == 429:
                        raise httpx.HTTPStatusError(f"HTTP {res.status_code}", request=res.request, response=res)
                    res.raise_for_status()
                    data = res.json()
                    parts = data["candidates"][0]["content"]["parts"]
                    text = "".join(p.get("text", "") for p in parts).strip()
                    usage = data.get("usageMetadata") or {}
                    return LLMResponse(
                        text=text,
                        provider=self.name,
                        model=self.model,
                        prompt_tokens=int(usage.get("promptTokenCount") or 0),
                        completion_tokens=int(usage.get("candidatesTokenCount") or 0),
                        latency_ms=round((time.perf_counter() - start) * 1000, 1),
                    )
            except Exception as exc:
                last_err = type(exc).__name__
                logger.warning("Gemini attempt %d failed: %s", attempt + 1, last_err)
                if attempt < self.max_retries:
                    await asyncio.sleep(0.4 * (attempt + 1))
        raise RuntimeError(f"gemini unavailable ({last_err})")

    async def stream(self, messages: List[Dict[str, str]], system_prompt: str) -> AsyncIterator[StreamChunk]:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:streamGenerateContent"
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            async with client.stream(
                "POST",
                url,
                params={"key": self.api_key, "alt": "sse"},
                json=self._payload(messages, system_prompt),
            ) as res:
                res.raise_for_status()
                async for line in res.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    try:
                        event = json.loads(line[5:].strip())
                        parts = event["candidates"][0]["content"]["parts"]
                        delta = "".join(p.get("text", "") for p in parts)
                    except (ValueError, KeyError, IndexError):
                        continue
                    if delta:
                        yield StreamChunk(delta=delta, done=False, provider=self.name, model=self.model)
        yield StreamChunk(delta="", done=True, provider=self.name, model=self.model)


class RuleBasedProvider(BaseLLMProvider):
    """Honest, context-aware deterministic responder used when no external LLM is enabled or allowed."""

    name = "rules"
    model = "rule-based-v2"

    def __init__(self, fallback_text: str) -> None:
        self.fallback_text = fallback_text

    async def generate(self, messages: List[Dict[str, str]], system_prompt: str) -> LLMResponse:
        return LLMResponse(
            text=self.fallback_text,
            provider=self.name,
            model=self.model,
            prompt_tokens=0,
            completion_tokens=0,
            fallback_used=True,
        )

    async def stream(self, messages: List[Dict[str, str]], system_prompt: str) -> AsyncIterator[StreamChunk]:
        words = self.fallback_text.split(" ")
        for i, word in enumerate(words):
            suffix = "" if i == len(words) - 1 else " "
            yield StreamChunk(delta=word + suffix, done=False, provider=self.name, model=self.model)
            await asyncio.sleep(0.012)
        yield StreamChunk(delta="", done=True, provider=self.name, model=self.model)


class LLMGateway:
    """Selects provider based on configuration, user preference, consent, and rate limits."""

    def __init__(self, settings: Optional[Settings] = None) -> None:
        self.settings = settings or get_settings()
        self.rate_limiter = SlidingWindowRateLimiter(self.settings.llm_rate_limit_per_minute)

    def available_providers(self) -> List[str]:
        return self.settings.configured_llm_providers()

    def build_provider(
        self,
        *,
        preferred: Optional[str],
        external_consent: bool,
        fallback_text: str,
        user_key: str,
    ) -> BaseLLMProvider:
        choice = (preferred or self.settings.default_llm_provider or "auto").lower()
        if choice == "rules":
            return RuleBasedProvider(fallback_text)

        def _make(name: str) -> Optional[BaseLLMProvider]:
            # Despite the name, "local" just means LOCAL_LLM_BASE_URL — an admin-set network
            # address that can point anywhere, not necessarily to the same machine. It must
            # require the same external_llm_consent as openai/gemini; this check used to sit
            # below the "local" branch, so a user's conversation could be sent there even if
            # they had never consented to any external AI provider.
            if not external_consent:
                return None
            if name == "local" and self.settings.local_llm_base_url:
                return OpenAICompatibleProvider(
                    name="local",
                    base_url=self.settings.local_llm_base_url,
                    api_key="",
                    model=self.settings.local_llm_model,
                    timeout=self.settings.llm_timeout_seconds,
                    max_retries=self.settings.llm_max_retries,
                )
            if name == "openai" and self.settings.openai_api_key:
                return OpenAICompatibleProvider(
                    name="openai",
                    base_url=self.settings.openai_base_url,
                    api_key=self.settings.openai_api_key,
                    model=self.settings.openai_model,
                    timeout=self.settings.llm_timeout_seconds,
                    max_retries=self.settings.llm_max_retries,
                )
            if name == "gemini" and self.settings.gemini_api_key:
                return GeminiProvider(
                    api_key=self.settings.gemini_api_key,
                    model=self.settings.gemini_model,
                    timeout=self.settings.llm_timeout_seconds,
                    max_retries=self.settings.llm_max_retries,
                )
            return None

        order = [choice] if choice in ("openai", "gemini", "local") else ["openai", "gemini", "local"]
        for name in order:
            provider = _make(name)
            if provider is not None:
                # "local" is an external network call like the others (see the note in _make),
                # so it must be rate-limited the same way — this used to be exempt, which meant
                # the per-user cap on outgoing messages didn't apply to it at all.
                if not self.rate_limiter.allow(user_key):
                    logger.warning("Rate limit reached for external LLM (%s); falling back to rules.", name)
                    return RuleBasedProvider(fallback_text)
                return provider
        return RuleBasedProvider(fallback_text)
