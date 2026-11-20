"""LLM clients. Anything with `complete(prompt) -> Completion` works; the default speaks the OpenAI-compatible
chat API, which covers llama.cpp, Ollama, vLLM and most hosted providers (Gemini included)."""
from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass, field
from typing import Protocol


@dataclass
class Completion:
    text: str
    usage: dict[str, int] = field(default_factory=dict)
    seconds: float = 0.0


class LLM(Protocol):
    def complete(self, prompt: str) -> Completion: ...


class OpenAICompatLLM:
    """Config falls back to RELATELENS_BASE_URL, RELATELENS_MODEL and RELATELENS_API_KEY."""

    def __init__(self, base_url: str | None = None, model: str | None = None, api_key: str | None = None,
                 thinking: bool = False, temperature: float = 0.0, max_tokens: int = 4096, timeout: float = 1800) -> None:
        self.base_url = (base_url or os.environ.get("RELATELENS_BASE_URL") or "http://localhost:8080/v1").rstrip("/")
        self.model = model or os.environ.get("RELATELENS_MODEL") or "local"
        self.api_key = api_key or os.environ.get("RELATELENS_API_KEY")
        self.thinking = thinking
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.timeout = timeout

    def complete(self, prompt: str) -> Completion:
        import httpx

        body = {"model": self.model, "messages": [{"role": "user", "content": prompt}],
                "temperature": self.temperature, "max_tokens": self.max_tokens,
                # llama.cpp / vLLM chat templates (Qwen3 etc.); ignored by servers that don't know it
                "chat_template_kwargs": {"enable_thinking": self.thinking}}
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        for attempt in range(4):
            t0 = time.perf_counter()
            try:
                r = httpx.post(f"{self.base_url}/chat/completions", json=body, headers=headers, timeout=self.timeout)
                if r.status_code in (429, 500, 502, 503, 504) and attempt < 3:
                    time.sleep(5 * 2 ** attempt)
                    continue
                r.raise_for_status()
                d = r.json()
                u = d.get("usage") or {}
                return Completion(d["choices"][0]["message"].get("content") or "",
                                  {"in": u.get("prompt_tokens", 0), "out": u.get("completion_tokens", 0)},
                                  time.perf_counter() - t0)
            except httpx.TransportError:
                if attempt == 3:
                    raise
                time.sleep(5 * 2 ** attempt)
        raise RuntimeError("LLM request failed after retries")


def extract_cypher(text: str) -> str:
    """Take the query out of a model reply (code fence or bare text), dropping any thinking block."""
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
    m = re.search(r"```(?:cypher|sql)?\s*(.*?)```", text, re.S | re.I)
    return (m.group(1) if m else text).strip().rstrip(";").strip()
