"""LLM clients. Anything with `complete(prompt) -> Completion` works; the default speaks the OpenAI-compatible
chat API, which covers llama.cpp, Ollama, vLLM and most hosted providers (Gemini included)."""
from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass, field
from typing import Protocol
from urllib.parse import urlparse


@dataclass
class Completion:
    text: str
    usage: dict[str, int] = field(default_factory=dict)
    seconds: float = 0.0


class LLM(Protocol):
    def complete(self, prompt: str) -> Completion: ...


_LOCAL_HOSTS = {"localhost", "127.0.0.1", "0.0.0.0", "::1", "[::1]", "host.docker.internal"}


def is_local_endpoint(base_url: str) -> bool:
    """True for a server on this machine (llama.cpp, Ollama, vLLM, LM Studio), where non-standard fields are welcome."""
    host = urlparse(base_url).hostname or ""
    return host in _LOCAL_HOSTS or host.endswith(".localhost") or host.endswith(".local")


def adapt_body(body: dict, error_text: str) -> bool:
    """Change `body` in place so a provider that rejected one of our optional fields accepts it. True if changed.

    Hosted APIs are stricter than local servers: OpenAI and Gemini's OpenAI-compatible endpoint reject unknown fields
    such as `chat_template_kwargs`, newer OpenAI models want `max_completion_tokens` instead of `max_tokens`, and some
    reasoning models only accept the default temperature."""
    err = error_text.lower()
    if "chat_template_kwargs" in body and ("chat_template_kwargs" in err or "unrecognized" in err or "unknown name" in err):
        del body["chat_template_kwargs"]
        return True
    if "reasoning_effort" in body and ("reasoning_effort" in err or "unrecognized" in err or "unknown name" in err):
        del body["reasoning_effort"]
        return True
    if "max_tokens" in body and "max_tokens" in err:
        body["max_completion_tokens"] = body.pop("max_tokens")
        return True
    if "temperature" in body and "temperature" in err:
        del body["temperature"]
        return True
    return False


_HOST_KEY_VARS = {
    "api.openai.com": "OPENAI_API_KEY",
    "generativelanguage.googleapis.com": "GEMINI_API_KEY",
    "openrouter.ai": "OPENROUTER_API_KEY",
    "api.perplexity.ai": "PERPLEXITY_API_KEY",  # chat/completions lives under /orchestrator/v1
}


class OpenAICompatLLM:
    """Any OpenAI-compatible chat endpoint: a local server (llama.cpp, Ollama, vLLM) or a hosted API (OpenAI, Gemini,
    OpenRouter, Perplexity, ...). Config falls back to RELATELENS_BASE_URL, RELATELENS_MODEL, RELATELENS_API_KEY, and
    RELATELENS_REASONING_EFFORT; OPENAI_API_KEY, GEMINI_API_KEY, OPENROUTER_API_KEY and PERPLEXITY_API_KEY are used
    only when the endpoint host matches."""

    def __init__(self, base_url: str | None = None, model: str | None = None, api_key: str | None = None,
                 thinking: bool = False, temperature: float = 0.0, max_tokens: int = 4096, timeout: float = 1800,
                 reasoning_effort: str | None = None, extra_body: dict | None = None) -> None:
        self.base_url = (base_url or os.environ.get("RELATELENS_BASE_URL") or "http://localhost:8080/v1").rstrip("/")
        self.model = model or os.environ.get("RELATELENS_MODEL") or "local"
        self.api_key = api_key or os.environ.get("RELATELENS_API_KEY")
        if not self.api_key:
            env_var = _HOST_KEY_VARS.get(urlparse(self.base_url).hostname or "")
            if env_var:
                self.api_key = os.environ.get(env_var)
        self.thinking = thinking
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.timeout = timeout
        self.reasoning_effort = reasoning_effort if reasoning_effort is not None else (
            os.environ.get("RELATELENS_REASONING_EFFORT") or None
        )
        self.extra_body = dict(extra_body or {})  # extra sampler fields, e.g. llama.cpp's DRY anti-repetition
        self._body_fixes: list[str] = []  # adaptations a provider required, reused for later calls

    def _body(self, prompt: str) -> dict:
        body: dict = {"model": self.model, "messages": [{"role": "user", "content": prompt}],
                      "temperature": self.temperature, "max_tokens": self.max_tokens}
        if is_local_endpoint(self.base_url):
            # llama.cpp / vLLM chat templates (Qwen3 etc.): switch thinking off unless asked for
            body["chat_template_kwargs"] = {"enable_thinking": self.thinking}
        if self.reasoning_effort:
            body["reasoning_effort"] = self.reasoning_effort
        body.update(self.extra_body)
        for err in self._body_fixes:
            adapt_body(body, err)
        return body

    def complete(self, prompt: str) -> Completion:
        import httpx

        body = self._body(prompt)
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        adaptations = 0
        attempt = 0
        while attempt < 4:
            t0 = time.perf_counter()
            try:
                r = httpx.post(f"{self.base_url}/chat/completions", json=body, headers=headers, timeout=self.timeout)
                if r.status_code == 400 and adaptations < 3 and adapt_body(body, r.text):
                    self._body_fixes.append(r.text)
                    adaptations += 1
                    continue
                if r.status_code in (429, 500, 502, 503, 504) and attempt < 3:
                    time.sleep(5 * 2 ** attempt)
                    attempt += 1
                    continue
                if r.status_code >= 400:
                    raise RuntimeError(f"LLM endpoint {self.base_url} returned {r.status_code}: {r.text[:300]}")
                d = r.json()
                u = d.get("usage") or {}
                return Completion(d["choices"][0]["message"].get("content") or "",
                                  {"in": u.get("prompt_tokens", 0), "out": u.get("completion_tokens", 0)},
                                  time.perf_counter() - t0)
            except httpx.TransportError:
                if attempt == 3:
                    raise
                time.sleep(5 * 2 ** attempt)
                attempt += 1
        raise RuntimeError("LLM request failed after retries")


def extract_cypher(text: str) -> str:
    """Take the query out of a model reply (code fence or bare text), dropping any thinking block."""
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
    m = re.search(r"```[\w-]*[ \t]*\n?(.*?)```", text, re.S)
    if m:
        body = m.group(1)
    else:  # an unpaired fence: small models often open one and never close it, or close one they never opened
        body = re.sub(r"^\s*```[\w-]*[ \t]*\n?", "", text).split("```", 1)[0]
    return body.strip().rstrip(";").strip()
