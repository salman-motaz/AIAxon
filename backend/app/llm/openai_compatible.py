"""An LLM behind any OpenAI-compatible chat endpoint (S-3.1): Groq, Gemini's OpenAI
endpoint, OpenRouter's free models. Switched on only by LLM_PROVIDER=openai_compatible
and LLM_API_KEY (app/llm/provider.py).

The key is a SecretStr, read only when the request header is built. Errors carry the
HTTP status or the exception's class name, never its message, the response body or the
request: any of them could contain the key.
"""

import httpx2
from pydantic import SecretStr

from app.llm.base import LLMError

TIMEOUT_SECONDS = 30


class OpenAICompatibleLLM:
    def __init__(
        self,
        base_url: str,
        api_key: SecretStr,
        model: str,
        transport: httpx2.AsyncBaseTransport | None = None,  # tests pass a fake one
    ) -> None:
        self._url = f"{base_url.rstrip('/')}/chat/completions"
        self._api_key = api_key
        self._model = model
        self._transport = transport

    async def complete(self, prompt: str) -> str:
        try:
            async with httpx2.AsyncClient(
                transport=self._transport, timeout=TIMEOUT_SECONDS
            ) as client:
                response = await client.post(
                    self._url,
                    headers={"Authorization": f"Bearer {self._api_key.get_secret_value()}"},
                    json={
                        "model": self._model,
                        "messages": [{"role": "user", "content": prompt}],
                        "temperature": 0,  # the same facts give the same sentence
                    },
                )
        except Exception as error:
            # "from None": a traceback must not print the original message.
            raise LLMError(f"LLM request failed ({type(error).__name__})") from None
        if response.status_code != 200:
            raise LLMError(f"LLM answered HTTP {response.status_code}")
        try:
            content = response.json()["choices"][0]["message"]["content"]
        except (ValueError, LookupError, TypeError):
            raise LLMError("LLM answer has an unexpected shape") from None
        if not isinstance(content, str) or not content.strip():
            raise LLMError("LLM answer is empty")
        return content.strip()
