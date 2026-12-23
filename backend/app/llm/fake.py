"""LLMs that need no network and no keys.

FakeLLM: for tests, it returns a fixed reply.
DraftLLM: the provider used until the free cloud model is chosen (intent §15). It
writes a fixed Hebrew sentence from the facts in the prompt. It names no product
("המוצר"): the decision card shows the product's title above the text. It never calculates:
it only copies the values it was given. Its text still goes through explain()'s
number check, like any LLM's.
"""

import json

from app.llm.base import LLMError


class FakeLLM:
    def __init__(self, reply: str) -> None:
        self.reply = reply
        self.prompts: list[str] = []  # every prompt it was asked, so tests can check them

    async def complete(self, prompt: str) -> str:
        self.prompts.append(prompt)
        return self.reply


def facts_in(prompt: str) -> dict:
    """The JSON facts block of a prompt (```json ... ```), as app.profit.decisions writes it."""
    try:
        block = prompt.split("```json\n", 1)[1].split("\n```", 1)[0]
        return json.loads(block)
    except (IndexError, ValueError) as error:  # no block, or not JSON
        raise LLMError("draft LLM: the prompt has no JSON facts block") from error


def magnitude(value: str) -> str:
    """ "-12.20" -> "12.20": the sentence says "a loss of", so the minus sign goes.
    Text only, no arithmetic (the number check ignores signs, too)."""
    return value.removeprefix("-")


class DraftLLM:
    async def complete(self, prompt: str) -> str:
        facts = facts_in(prompt)
        values = {n["name"]: n["value"] for n in facts["numbers"]}
        reason = facts["reason"]
        sold = (
            f"בתקופה של {values['period_days']} ימים נמכרו {values['units_sold']} יחידות של המוצר"
        )
        check = "כדאי לבדוק את המחיר או את עלות הרכישה. ההחלטה שלך."

        if reason == "loss":
            margin = f" (רווחיות {values['margin']}%)" if "margin" in values else ""
            loss = magnitude(values["profit"])
            return f"{sold} בהפסד של {loss} ₪{margin}. {check}"
        if reason == "thin_margin":
            margin = (
                f" (רווחיות {values['margin']}%, מתחת ל-{values['thin_margin']}%)"
                if "margin" in values
                else ""
            )
            profit = values["profit"]
            return f"{sold}, ואחרי העלות נשאר רווח של {profit} ₪ בלבד{margin}. {check}"
        raise LLMError(f"draft LLM: no sentence for reason {reason!r}")
