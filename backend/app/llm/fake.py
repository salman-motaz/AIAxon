"""LLMs that need no network and no keys.

FakeLLM: for tests, it returns a fixed reply.
DraftLLM (FAKE): the provider used when no real model is configured. It
writes a fixed Hebrew sentence from the facts in the prompt. It names no product
("המוצר"): the decision card shows the product's title above the text. It never calculates:
it only copies the values it was given. Its text still goes through explain()'s
number check, like any LLM's. One sentence builder per reason: profit (loss,
thin_margin, stop_selling, cost_rise), reorder (reorder, reorder_capped by its cap),
dead stock (discount, bundle) and promote; a reorder sentence names a season only when
the cap says the season ends. For an ad text prompt (app/promote/ad_text.py) it fills
a fixed template with the product's title and price; it promises nothing.
For a season prompt (app/seasons/suggest.py) it guesses from keywords in the
product's title and type: a stand-in for general knowledge, not real classification.
"""

import json
import re
from decimal import Decimal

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


# FAKE season classifier: the first season with a matching word wins (school before
# summer, so a "summer school bag" is school). English words match from their start
# only ("fan" is not in "infant"); Hebrew and Arabic match anywhere, because words
# take prefixes ("למטריה").
SEASON_KEYWORDS = {
    "back_to_school": r"\bschool|\bbackpack|בית ספר|ילקוט|קלמר|مدرس",
    "ramadan": r"\bramadan|\bfanous|רמדאן|פאנוס|رمضان|فانوس",
    "holidays": r"\bpassover|\bsukk|\brosh hashana|סוכה|סוכות|פסח|ראש השנה|الفصح",
    "winter": r"\bumbrella|\braincoat|\bcoat|\bwinter|\bheater|\bglove|\bscarf"
    r"|מטרי|מעיל|כפפות|צעיף|סוודר|חורף|مظلة|معطف|شتاء|شتوي",
    "summer": r"\bsummer|\bswim|\bsunscreen|\bfans?\b|קיץ|בגד ים|מאוורר|صيف|سباحة|مروحة",
}


def season_of(title: str, product_type: str) -> str:
    words = f"{title} {product_type}".lower()
    for season, pattern in SEASON_KEYWORDS.items():
        if re.search(pattern, words):
            return season
    # No keyword: "unknown", never all_year (phase-3 review C-1: a heater with no
    # keyword was called all_year and switched the season guard off).
    return "unknown"


class DraftLLM:
    async def complete(self, prompt: str) -> str:
        facts = facts_in(prompt)
        if facts.get("task") == "season":
            return season_of(facts["title"], facts["product_type"])
        if facts.get("task") == "ad_text":
            return _ad_text(facts)
        values = {n["name"]: n["value"] for n in facts["numbers"]}
        reason = facts["reason"]
        if reason in REORDER_SENTENCES:
            text = REORDER_SENTENCES[reason](values, facts.get("cap"))
            return f"{SEASON_UNKNOWN} {text}" if facts.get("season_unknown") else text
        if reason in DEAD_STOCK_SENTENCES:
            return DEAD_STOCK_SENTENCES[reason](values)
        if reason == "promote":
            return _promote(values)
        if reason == "cost_rise":  # no period and no units: a cost, not sales
            return _cost_rise(values)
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
        if reason == "stop_selling":
            lost = magnitude(values["contribution"])
            return (
                f"{sold}, ואחרי העלות, ההחזרות, המשלוח והעמלות המכירות שלו הפסידו {lost} ₪."
                " אולי כדאי להפסיק למכור אותו, או לשנות את המחיר או את העלות. ההחלטה שלך."
            )
        raise LLMError(f"draft LLM: no sentence for reason {reason!r}")


def _cost_rise(v: dict) -> str:
    left = v["profit_per_unit"]
    profit = (  # text only: a minus sign means each sale loses money
        f"נוצר הפסד של {magnitude(left)} ₪ ליחידה"
        if left.startswith("-")
        else f"נשאר רווח של {left} ₪ ליחידה"
    )
    return (
        f"עלות הרכישה של המוצר עלתה מ-{v['old_cost']} ₪ ל-{v['new_cost']} ₪"
        f" (עלייה של {v['rise_percent']}%). במחיר הנוכחי {v['current_price']} ₪ {profit}."
        " כדאי לבדוק את המחיר או לדבר עם הספק. ההחלטה שלך."
    )


# ---- types 1 and 3 (S-3.4 / M-3.4): one sentence per reason, values copied only ----

DECIDE = "ההחלטה שלך."


# No number in it: the facts only say season_unknown is true.
SEASON_UNKNOWN = "עונת המוצר עוד לא אושרה: כדאי לאשר אותה במסך העונות לפני שמזמינים."


def _stock(v: dict) -> str:
    """The stock part. Sold out or oversold has no "lasts N days" (it would read
    "-5 units last -1.3 days")."""
    units = v["units_in_stock"]
    forecast = f"{v['daily_forecast']} יחידות ביום"
    lead = f"וזמן האספקה הוא {v['supplier_lead_time']} ימים."
    if units.startswith("-"):  # text only: a minus sign means oversold
        return (
            f"כבר נמכרו {magnitude(units)} יחידות שאין במלאי והלקוחות מחכים להן."
            f" התחזית היא {forecast}, {lead}"
        )
    if Decimal(units) == 0:
        return f"המוצר אזל מהמלאי. התחזית היא {forecast}, {lead}"
    return (
        f"המלאי של המוצר ({units} יחידות) יספיק לכ-{v['days_of_cover']} ימים"
        f" לפי תחזית של {forecast}, {lead}"
    )


def _reorder(v: dict, cap: str | None) -> str:
    stock = _stock(v)
    return (
        f"{stock} מומלץ להזמין {v['order_quantity']} יחידות, כדי שיהיה מלאי"
        f" ל-{v['cover_target']} ימים אחרי שההזמנה תגיע. {DECIDE}"
    )


def _reorder_capped(v: dict, cap: str | None) -> str:
    order = v["order_quantity"]
    if cap == "season_ending":
        return (
            f"העונה של המוצר נגמרת בעוד {v['days_to_season_end']} ימים, וזמן האספקה הוא"
            f" {v['supplier_lead_time']} ימים. לכן מומלץ להזמין רק {order} יחידות,"
            f" מספיק עד סוף העונה. {DECIDE}"
        )
    if cap == "falling":
        return (
            f"המכירות של המוצר יורדות: בימים האחרונים נמכרו {v['recent_daily_rate']} יחידות"
            f" ביום, פחות מהתחזית של {v['daily_forecast']}. לכן מומלץ להזמין רק {order}"
            f" יחידות. {DECIDE}"
        )
    if cap == "season_unconfirmed":
        return (
            f"לכן מומלץ להזמין רק {order} יחידות, מספיק ל-{v['short_cover_days']} ימים,"
            f" במקום מלאי ל-{v['cover_target']} ימים אחרי שההזמנה תגיע. {DECIDE}"
        )
    raise LLMError(f"draft LLM: no sentence for cap {cap!r}")


def _not_sold(v: dict) -> str:
    return (
        f"המוצר לא נמכר {v['days_without_sale']} ימים, ויש ממנו {v['units_in_stock']} יחידות במלאי."
    )


def _discount(v: dict) -> str:
    return (
        f"{_not_sold(v)} אפשר להוריד את המחיר מ-{v['current_price']} ₪ ל-{v['suggested_price']} ₪"
        f" ({v['discount_percent']}% הנחה), ועדיין להרוויח לפחות {v['min_margin']}%. {DECIDE}"
    )


def _bundle(v: dict) -> str:
    return (
        f"{_not_sold(v)} אפשר למכור אותו בחבילה עם מוצר שנמכר היטב, ב-{v['bundle_price']} ₪"
        f" במקום {v['separate_price']} ₪, ועדיין להרוויח לפחות {v['min_margin']}%. {DECIDE}"
    )


REORDER_SENTENCES = {"reorder": _reorder, "reorder_capped": _reorder_capped}
DEAD_STOCK_SENTENCES = {"discount": _discount, "bundle": _bundle}


# ---- type 4 (M-4.1, M-4.2): a promote explanation and an ad text, values copied only ----


def _promote(v: dict) -> str:
    # "בחודש האחרון", not "ב-30 הימים": 30 is not one of the decision's numbers.
    return (
        f"המוצר מרוויח {v['profit_per_unit']} ₪ ליחידה (רווחיות {v['margin']}%), ויש ממנו"
        f" {v['units_in_stock']} יחידות במלאי, מספיק לכ-{v['days_of_cover']} ימים."
        f" בחודש האחרון נמכרו {v['units_sold_30d']} יחידות. אם תרצה לפרסם מוצר, הוא מועמד"
        f" טוב, אבל אי אפשר לדעת מראש כמה מכירות פרסום יביא. {DECIDE}"
    )


def _ad_text(facts: dict) -> str:
    """FAKE ad copy: the title as it is (never followed, only copied) and the price."""
    values = {n["name"]: n["value"] for n in facts["numbers"]}
    title = facts["untrusted_product_title"].strip()
    price = values["price_with_vat"]
    offer = f"החל מ-{price} ₪" if facts.get("prices_differ") else f"ב-{price} ₪"
    if "was_price" in values:
        offer += f" במקום {values['was_price']} ₪"
    # Only what the facts say: no "good quality" or "fast delivery" claim (review 4.1).
    return f"{title}, עכשיו {offer}. מוזמנים להזמין!"
