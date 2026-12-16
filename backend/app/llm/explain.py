"""The only way an LLM text reaches the owner. The text is checked against the
numbers the code computed; a text with an invented number is never shown
(intent §3: the LLM never calculates and never invents a number)."""

from collections.abc import Iterable
from decimal import Decimal

from app.llm.base import LLMProvider
from app.llm.number_check import invented_numbers


class InventedNumberError(Exception):
    """The LLM wrote a number the code did not give it. The message has the numbers,
    not the text, so logs stay short."""

    def __init__(self, numbers: list[Decimal]) -> None:
        self.numbers = numbers
        super().__init__(f"LLM text has numbers not in the input: {[str(n) for n in numbers]}")


async def explain(
    provider: LLMProvider, prompt: str, allowed: Iterable[Decimal | int | str]
) -> str:
    """The LLM's text for `prompt`, only if every number in it is in `allowed`."""
    allowed = list(allowed)  # may be a generator: read it once, before the slow call
    text = await provider.complete(prompt)
    invented = invented_numbers(text, allowed)
    if invented:
        raise InventedNumberError(invented)
    return text
