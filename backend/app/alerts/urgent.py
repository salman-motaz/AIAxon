"""Which reorder decisions are urgent, and the email about one (S-3.5).

Pure code: no database, network or clock.

Urgent = the stock covers fewer days than the supplier needs to deliver, so it
runs out before an order placed today arrives. Both numbers are the decision's
own (days_of_cover, supplier_lead_time); nothing is calculated again here.

The text is a fixed Hebrew template, not the LLM's. It still goes through the
same number check (ADR-0003): a number that is neither one of the decision's nor
part of the product's or variant's title means a bug, and the email is refused.
And the promise-word check (app/llm/promise_words.py, final review I-3) on the template's own
words: the product's title is left out of that check, because it is the owner's own text and an
urgent alert must never be lost because a title says "Guaranteed" (controller's call). A promise
in the template itself would be a bug, and the email is refused then (PromiseWordsError).
"""

from collections.abc import Mapping
from decimal import Decimal

from app.llm.explain import InventedNumberError
from app.llm.number_check import invented_numbers, numbers_in
from app.llm.promise_words import PromiseWordsError, promise_words_in

SUBJECT = "התראה: {name} {state}"
ABOUT_TO_RUN_OUT = "עומד להיגמר"
RAN_OUT = "אזל מהמלאי"
BODY = """שלום,

{name} {state}.
במלאי: {units_in_stock} יחידות.
המלאי מספיק לימים: {days_of_cover}. זמן האספקה מהספק בימים: {supplier_lead_time}.
ההצעה: להזמין {order_quantity} יחידות. ההחלטה בידיים שלך."""
LINK = "\n\nלצפייה בהחלטה:\n{link}\n"


def is_urgent(numbers: Mapping[str, str]) -> bool:
    """numbers = {name: decimal string} of a reorder decision."""
    cover, lead = numbers.get("days_of_cover"), numbers.get("supplier_lead_time")
    return cover is not None and lead is not None and Decimal(cover) < Decimal(lead)


def one_line(title: str) -> str:
    """Titles come from the store: no line breaks, so a title cannot add mail headers."""
    return " ".join(title.split())


def display_name(product_title: str, variant_title: str | None) -> str:
    name = one_line(product_title)
    # "Default Title" is Shopify's name for the only variant of a product without variants.
    if variant_title and variant_title != "Default Title":
        name = f"{name} ({one_line(variant_title)})"
    return name


def compose_email(
    product_title: str, variant_title: str | None, numbers: Mapping[str, str], link: str
) -> tuple[str, str]:
    """(subject, body). Raises InventedNumberError if the template wrote a number
    that is not in the decision or in the titles, PromiseWordsError for a promise."""
    name = display_name(product_title, variant_title)
    state = RAN_OUT if Decimal(numbers["units_in_stock"]) <= 0 else ABOUT_TO_RUN_OUT
    subject = SUBJECT.format(name=name, state=state)
    body = BODY.format_map({**numbers, "name": name, "state": state})
    allowed = [Decimal(value) for value in numbers.values()] + numbers_in(name)
    invented = invented_numbers(f"{subject}\n{body}", allowed)
    if invented:
        raise InventedNumberError(invented)
    # The title is the owner's text, not ours: check only the template's words.
    words = promise_words_in(f"{subject}\n{body}".replace(name, ""))
    if words:
        raise PromiseWordsError(words)
    # The link is added after the check: it holds our own address and ids, not facts.
    return subject, body + LINK.format(link=link)
