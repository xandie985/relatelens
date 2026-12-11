"""The LLM client must work with strict hosted APIs (judges bring their own keys), not only local llama.cpp."""
import httpx
import pytest

from relatelens import llm as L


class FakeResponse:
    def __init__(self, status: int, payload: dict | None = None, text: str = ""):
        self.status_code = status
        self._payload = payload or {}
        self.text = text

    def json(self):
        return self._payload


OK = {"choices": [{"message": {"content": "MATCH (n) RETURN n"}}], "usage": {"prompt_tokens": 3, "completion_tokens": 4}}


def strict_api(reject: set[str], calls: list[dict]):
    """A fake hosted endpoint that answers 400 for any body field in `reject`, as OpenAI does."""
    def post(url, json, headers, timeout):
        calls.append({"body": dict(json), "headers": headers})
        bad = [k for k in json if k in reject]
        if bad:
            return FakeResponse(400, text=f'{{"error": {{"message": "Unrecognized request argument supplied: {bad[0]}"}}}}')
        return FakeResponse(200, OK)
    return post


def test_local_endpoint_gets_chat_template_kwargs(monkeypatch):
    calls: list[dict] = []
    monkeypatch.setattr(httpx, "post", strict_api(set(), calls))
    out = L.OpenAICompatLLM(base_url="http://localhost:8080/v1", model="qwen").complete("q")
    assert out.text == "MATCH (n) RETURN n"
    assert calls[0]["body"]["chat_template_kwargs"] == {"enable_thinking": False}


def test_hosted_endpoint_never_gets_chat_template_kwargs(monkeypatch):
    calls: list[dict] = []
    monkeypatch.setattr(httpx, "post", strict_api({"chat_template_kwargs"}, calls))
    out = L.OpenAICompatLLM(base_url="https://api.openai.com/v1", model="gpt", api_key="k").complete("q")
    assert out.text and len(calls) == 1 and "chat_template_kwargs" not in calls[0]["body"]


def test_strict_provider_rejections_are_adapted_and_remembered(monkeypatch):
    calls: list[dict] = []
    monkeypatch.setattr(httpx, "post", strict_api({"chat_template_kwargs", "max_tokens", "temperature"}, calls))
    client = L.OpenAICompatLLM(base_url="http://localhost:1234/v1", model="m")
    assert client.complete("q").text
    final = calls[-1]["body"]
    assert "chat_template_kwargs" not in final and "temperature" not in final
    assert final["max_completion_tokens"] == 4096 and "max_tokens" not in final
    n = len(calls)
    client.complete("again")  # later calls reuse the adaptations: one request, no 400s
    assert len(calls) == n + 1


def test_other_errors_are_reported_not_adapted(monkeypatch):
    monkeypatch.setattr(httpx, "post", lambda *a, **k: FakeResponse(401, text='{"error": "invalid api key"}'))
    with pytest.raises(RuntimeError, match="401"):
        L.OpenAICompatLLM(base_url="https://api.openai.com/v1", model="m", api_key="bad").complete("q")


def test_openai_key_fallback_only_for_openai(monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.delenv("RELATELENS_API_KEY", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    assert L.OpenAICompatLLM(base_url="https://api.openai.com/v1").api_key == "sk-test"
    assert L.OpenAICompatLLM(base_url="https://openrouter.ai/api/v1").api_key is None
    assert L.OpenAICompatLLM(base_url="http://localhost:8080/v1").api_key is None
    monkeypatch.setenv("OPENROUTER_API_KEY", "or-test")
    assert L.OpenAICompatLLM(base_url="https://openrouter.ai/api/v1").api_key == "or-test"
    assert L.OpenAICompatLLM(base_url="http://localhost:8080/v1").api_key is None


def test_perplexity_key_fallback(monkeypatch):
    monkeypatch.delenv("RELATELENS_API_KEY", raising=False)
    monkeypatch.delenv("PERPLEXITY_API_KEY", raising=False)
    url = "https://api.perplexity.ai/orchestrator/v1"
    assert L.OpenAICompatLLM(base_url=url).api_key is None
    monkeypatch.setenv("PERPLEXITY_API_KEY", "pplx-test")
    assert L.OpenAICompatLLM(base_url=url).api_key == "pplx-test"
    assert L.OpenAICompatLLM(base_url="https://openrouter.ai/api/v1").api_key != "pplx-test"
    monkeypatch.setenv("RELATELENS_API_KEY", "explicit")
    assert L.OpenAICompatLLM(base_url=url).api_key == "explicit"


def test_is_local_endpoint():
    assert L.is_local_endpoint("http://localhost:8080/v1")
    assert L.is_local_endpoint("http://127.0.0.1:11434/v1")
    assert not L.is_local_endpoint("https://generativelanguage.googleapis.com/v1beta/openai")


def test_gemini_key_fallback_and_reasoning_effort(monkeypatch):
    monkeypatch.delenv("RELATELENS_API_KEY", raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "gem-test")
    gem_url = "https://generativelanguage.googleapis.com/v1beta/openai"
    assert L.OpenAICompatLLM(base_url=gem_url).api_key == "gem-test"
    assert L.OpenAICompatLLM(base_url="https://api.openai.com/v1").api_key is None

    calls: list[dict] = []
    monkeypatch.setattr(httpx, "post", strict_api({"reasoning_effort"}, calls))
    client = L.OpenAICompatLLM(base_url=gem_url, model="gemini-4-hydrogen", reasoning_effort="medium")
    assert client.complete("q").text == "MATCH (n) RETURN n"
    assert calls[0]["body"]["reasoning_effort"] == "medium"
    assert "reasoning_effort" not in calls[1]["body"]
    assert calls[0]["headers"]["Authorization"] == "Bearer gem-test"


def test_extra_body_sampler_fields_are_sent_and_can_override(monkeypatch):
    calls: list[dict] = []
    monkeypatch.setattr(httpx, "post", strict_api(set(), calls))
    extra = {"temperature": 0.6, "repeat_penalty": 1.1}
    L.OpenAICompatLLM(base_url="http://localhost:8080/v1", model="m", extra_body=extra).complete("q")
    assert calls[0]["body"]["temperature"] == 0.6 and calls[0]["body"]["repeat_penalty"] == 1.1
