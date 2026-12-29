"""Which LLM the app uses, chosen by the setting `llm_provider` (env LLM_PROVIDER).

"draft"              app/llm/fake.py: FAKE, fixed sentences, no network (the default).
"openai_compatible"  a real free cloud model (app/llm/openai_compatible.py), only when
                     LLM_API_KEY is set too; without a key the draft one is used.

Business code calls get_llm() and explain() and knows nothing about vendors (ADR-0003).
"""

import logging

from app.config import Settings
from app.llm.base import LLMProvider
from app.llm.fake import DraftLLM
from app.llm.openai_compatible import OpenAICompatibleLLM

log = logging.getLogger("aiaxon.llm")

# Claude's call: Groq has a free tier and speaks this API. Change with LLM_BASE_URL and
# LLM_MODEL; providers rename their models from time to time.
DEFAULT_BASE_URL = "https://api.groq.com/openai/v1"
DEFAULT_MODEL = "llama-3.3-70b-versatile"


def get_llm(settings: Settings) -> LLMProvider:
    if settings.llm_provider == "draft":
        return DraftLLM()
    if settings.llm_provider == "openai_compatible":
        if not settings.llm_api_key:
            log.warning("LLM_API_KEY is not set: using the draft (fake) LLM")
            return DraftLLM()
        return OpenAICompatibleLLM(
            settings.llm_base_url or DEFAULT_BASE_URL,
            settings.llm_api_key,
            settings.llm_model or DEFAULT_MODEL,
        )
    # Fail loudly: a typo must not silently mean "no explanations".
    raise ValueError(f"unknown llm_provider: {settings.llm_provider!r}")
