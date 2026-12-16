"""The LLM interface. Business code talks only to this, never to a vendor
directly, so the free cloud model (chosen later, intent §15) can be swapped
without touching it."""

from typing import Protocol


class LLMError(Exception):
    """The LLM provider failed (network, quota, bad answer)."""


class LLMProvider(Protocol):
    async def complete(self, prompt: str) -> str:
        """The model's text for `prompt`. Raise LLMError if the provider fails."""
