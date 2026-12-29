"""The OpenAI-compatible adapter (S-3.1). No network: httpx2.MockTransport only."""

import json

import httpx2
import pytest
from app.llm.openai_compatible import OpenAICompatibleLLM
from pydantic import SecretStr

from app.config import Settings, get_settings
from app.llm.base import LLMError
from app.llm.fake import DraftLLM
from app.llm.provider import get_llm

KEY = "sk-test-not-a-real-key-123456"


def llm(handler, key=KEY):
    return OpenAICompatibleLLM(
        "https://llm.example/v1/", SecretStr(key), "some-model", httpx2.MockTransport(handler)
    )


def answer(content):
    return httpx2.Response(200, json={"choices": [{"message": {"content": content}}]})


@pytest.mark.anyio
async def test_the_request_and_the_answer():
    seen = []

    def handler(request):
        seen.append(request)
        return answer("winter")

    assert await llm(handler).complete("Which season?") == "winter"
    (request,) = seen
    assert request.method == "POST"
    assert str(request.url) == "https://llm.example/v1/chat/completions"
    assert request.headers["Authorization"] == f"Bearer {KEY}"
    assert json.loads(request.content) == {
        "model": "some-model",
        "messages": [{"role": "user", "content": "Which season?"}],
        "temperature": 0,
    }


@pytest.mark.parametrize(
    "response",
    [
        httpx2.Response(429, json={"error": f"rate limit for {KEY}"}),
        httpx2.Response(401, text=KEY),
        httpx2.Response(200, text="not json"),
        httpx2.Response(200, json={"choices": []}),
        httpx2.Response(200, json={"choices": [{"message": {"content": None}}]}),
        httpx2.Response(200, json={"choices": [{"message": {"content": "  "}}]}),
        httpx2.Response(200, json=[1]),
    ],
)
@pytest.mark.anyio
async def test_a_bad_answer_is_an_llm_error_without_the_key(response):
    with pytest.raises(LLMError) as error:
        await llm(lambda request: response).complete("hi")
    assert KEY not in str(error.value)


@pytest.mark.parametrize("problem", [httpx2.ConnectError, httpx2.ReadTimeout, RuntimeError])
@pytest.mark.anyio
async def test_a_network_error_is_an_llm_error_without_the_key(problem):
    def handler(request):
        raise problem(f"failed with Bearer {KEY}")

    with pytest.raises(LLMError) as error:
        await llm(handler).complete("hi")
    assert KEY not in str(error.value)
    assert error.value.__cause__ is None and error.value.__suppress_context__


def settings(**changes) -> Settings:
    return get_settings().model_copy(update=changes)


def test_without_a_key_the_draft_llm_is_used():
    chosen = get_llm(settings(llm_provider="openai_compatible", llm_api_key=None))
    assert isinstance(chosen, DraftLLM)


def test_with_a_key_the_adapter_is_used_and_the_key_stays_secret():
    configured = settings(llm_provider="openai_compatible", llm_api_key=SecretStr(KEY))
    chosen = get_llm(configured)
    assert isinstance(chosen, OpenAICompatibleLLM)
    assert KEY not in repr(configured)
    assert KEY not in repr(chosen.__dict__)


def test_a_key_alone_does_not_switch_the_adapter_on():
    assert isinstance(get_llm(settings(llm_provider="draft", llm_api_key=SecretStr(KEY))), DraftLLM)


def test_empty_env_values_mean_not_set(monkeypatch):
    for name in ("LLM_API_KEY", "LLM_BASE_URL", "LLM_MODEL"):
        monkeypatch.setenv(name, "")
    fresh = Settings()
    assert (fresh.llm_api_key, fresh.llm_base_url, fresh.llm_model) == (None, None, None)
