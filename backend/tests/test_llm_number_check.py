"""The LLM never invents a number (intent §3): every number in an explanation must
be one the code gave it. Pure tests: no database, no network, no real LLM."""

from decimal import Decimal

import pytest

from app.config import get_settings
from app.llm.base import LLMError
from app.llm.explain import InventedNumberError, PromiseWordsError, explain
from app.llm.fake import DraftLLM, FakeLLM
from app.llm.number_check import invented_numbers, numbers_in
from app.llm.provider import get_llm

INTENT_EXAMPLE = "The charger will run out in 4 days. Order 66 today."


# ---- numbers_in ----


def test_plain_numbers():
    assert numbers_in(INTENT_EXAMPLE) == [Decimal("4"), Decimal("66")]


def test_decimal_number():
    assert numbers_in("costs 99.15 now") == [Decimal("99.15")]


def test_thousands_separator():
    assert numbers_in("revenue 1,234.50 this month") == [Decimal("1234.50")]


def test_percent_and_shekel_sign():
    assert numbers_in("VAT 18% on ₪117") == [Decimal("18"), Decimal("117")]


def test_arabic_indic_digits():
    assert numbers_in("اطلب ٦٦ اليوم") == [Decimal("66")]


def test_persian_digits():
    assert numbers_in("اطلب ۶۶ اليوم") == [Decimal("66")]


def test_hebrew_text_around_numbers():
    assert numbers_in("המטען ייגמר בעוד 4 ימים. הזמן 66 היום") == [Decimal("4"), Decimal("66")]


def test_trailing_sentence_period():
    assert numbers_in("Order 66.") == [Decimal("66")]


def test_no_numbers():
    assert numbers_in("Nothing to order today") == []


# ---- invented_numbers ----


def test_intent_example_passes():
    assert invented_numbers(INTENT_EXAMPLE, [4, 66]) == []


def test_invented_number_is_found():
    assert invented_numbers("Run out in 4 days. Order 70 today.", [4, 66]) == [Decimal("70")]


def test_same_value_written_differently_matches():
    assert invented_numbers("Order 66 today", [Decimal("66.00")]) == []


def test_allowed_as_string():
    assert invented_numbers("Order 66 today", ["66"]) == []


def test_float_allowed_is_refused():
    with pytest.raises(TypeError):
        invented_numbers("Order 66 today", [66.0])


def test_invented_number_reported_once():
    assert invented_numbers("Order 70, yes 70.", [4]) == [Decimal("70")]


def test_negative_allowed_matches_negative_in_text():
    # The sign is ignored on both sides, so a computed -5 can be shown as "-5".
    assert invented_numbers("Sales changed by -5 this week", [Decimal("-5")]) == []


def test_arabic_decimal_and_thousands_separators():
    # ٫ is the Arabic decimal point, ٬ the Arabic thousands separator.
    assert numbers_in("اطلب ٦٦٫٥") == [Decimal("66.5")]
    assert numbers_in("الربح ١٬٢٣٤") == [Decimal("1234")]
    # An invented 66.5 must not pass just because 66 and 5 are allowed.
    assert invented_numbers("اطلب ٦٦٫٥", [66, 5]) == [Decimal("66.5")]


def test_leading_dot_and_exponent_are_one_number():
    assert numbers_in("margin .5 and 1e5 units") == [Decimal("0.5"), Decimal("100000")]
    assert invented_numbers("1e5 units", [1, 5]) == [Decimal("100000")]


def test_bad_allowed_value_is_a_clear_error():
    with pytest.raises(TypeError):
        invented_numbers("Order 1 today", [True])  # bool is an int in Python
    with pytest.raises(ValueError):
        invented_numbers("Order 18 today", ["18%"])
    with pytest.raises(ValueError):
        invented_numbers("Order 18 today", [Decimal("NaN")])


# ---- explain() with the fake LLM ----


@pytest.mark.anyio
async def test_explain_returns_text_with_only_given_numbers():
    llm = FakeLLM(INTENT_EXAMPLE)
    assert await explain(llm, "explain the charger", [4, 66]) == INTENT_EXAMPLE


@pytest.mark.anyio
async def test_explain_refuses_text_with_invented_number():
    llm = FakeLLM("The charger will run out in 4 days. Order 70 today.")
    with pytest.raises(InventedNumberError) as error:
        await explain(llm, "explain the charger", [4, 66])
    assert error.value.numbers == [Decimal("70")]


@pytest.mark.anyio
async def test_fake_llm_keeps_the_prompts():
    llm = FakeLLM(INTENT_EXAMPLE)
    await explain(llm, "explain the charger", [4, 66])
    assert llm.prompts == ["explain the charger"]


# ---- the draft LLM and the provider setting ----


@pytest.mark.anyio
async def test_draft_llm_without_facts_is_a_provider_error():
    # explain() callers treat LLMError like any provider failure: no explanation.
    with pytest.raises(LLMError):
        await DraftLLM().complete("explain the charger")


def test_the_default_provider_is_the_draft_llm():
    assert isinstance(get_llm(get_settings()), DraftLLM)


def test_an_unknown_provider_is_refused():
    settings = get_settings().model_copy(update={"llm_provider": "gpt-maybe"})
    with pytest.raises(ValueError, match="unknown llm_provider"):
        get_llm(settings)


# ---- promise words (final review I-3: every LLM text, intent §10) ----


@pytest.mark.anyio
async def test_a_promise_is_refused_even_when_every_number_is_allowed():
    # the review's example: 84 is an allowed number, "מובטח" (guaranteed) is a promise
    llm = FakeLLM("עם ההנחה הזו המלאי ייגמר תוך 84 ימים, מובטח")
    with pytest.raises(PromiseWordsError) as refused:
        await explain(llm, "prompt", [84])
    assert refused.value.words == ["מובטח"]
    assert "ייגמר" not in str(refused.value)  # the matched word only, never the text


@pytest.mark.anyio
async def test_a_plain_explanation_passes_both_checks():
    assert await explain(FakeLLM("Order 66 today."), "prompt", [66]) == "Order 66 today."
