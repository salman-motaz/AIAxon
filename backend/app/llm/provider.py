"""Which LLM the app uses, chosen by the setting `llm_provider` (env LLM_PROVIDER).

Only "draft" exists for now (app/llm/fake.py: no network, no keys). The free cloud
model (intent §15) becomes one more name here; business code keeps calling
get_llm() and explain(), nothing else changes (ADR-0003).
"""

from app.config import Settings
from app.llm.base import LLMProvider
from app.llm.fake import DraftLLM


def get_llm(settings: Settings) -> LLMProvider:
    if settings.llm_provider == "draft":
        return DraftLLM()
    # Fail loudly: a typo must not silently mean "no explanations".
    raise ValueError(f"unknown llm_provider: {settings.llm_provider!r}")
