"""GET /config (final review I-6 b): what the website must know to label fakes, and
nothing secret. explanations_by says who writes the explanations: 'draft' (the fixed
template writer, FAKE, no AI model) or 'llm' (a real model)."""

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.config import get_settings
from app.main import app

client = TestClient(app)


def answer(**overrides):
    changed = get_settings().model_copy(update=overrides)
    app.dependency_overrides[get_settings] = lambda: changed
    try:
        response = client.get("/config")
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 200
    return response.json()


def test_the_draft_writer_is_said():
    assert answer(llm_provider="draft") == {"explanations_by": "draft"}


def test_a_real_model_is_said_and_no_secret_is_in_the_answer():
    body = answer(
        llm_provider="openai_compatible",
        llm_api_key=SecretStr("sk-secret-key-123"),
        llm_base_url="https://llm.example.com/v1",
        llm_model="some-model",
    )
    assert body == {"explanations_by": "llm"}
    assert "secret" not in str(body) and "example.com" not in str(body)


@pytest.mark.parametrize("key", [None, SecretStr("")])
def test_a_real_provider_without_a_key_falls_back_to_the_draft(key):
    # get_llm() then uses the DraftLLM: the label must follow what is really used.
    assert answer(llm_provider="openai_compatible", llm_api_key=key) == {"explanations_by": "draft"}
