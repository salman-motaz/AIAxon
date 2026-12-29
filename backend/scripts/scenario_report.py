"""The scenario-test report (M-5.5, intent §9 and §10): every anti-goal and known-answer
case, run through the app's pure functions, in one table the committee can read.

Run: make scenarios. Writes docs/prototype/evidence/scenarios.md and exits 1 if any
scenario fails (so CI or a person running it sees it at once).

Two kinds of rows:
- run: the case is run here, now, through the same pure code the app uses (no
  database, no network, no clock); actual is what the code answered.
- linked: API-level cases (approval, undo, isolation) need the database. They are
  covered by pytest tests that run in CI; the row names them, and this script checks
  that each named test still exists in backend/tests (a renamed test is a fail, so the
  report never links to nothing). It does NOT run them.

Every expected value is the hand-calculated number from the plans (and the tests that
already hold it, named in the scenario).
"""

import asyncio
import random
import re
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from uuid import uuid4

from app.costs.costs import CostPeriod
from app.deadstock.bundle import BundleItem, bundle_floor, suggest_bundle
from app.deadstock.detect import DeadStockInput, is_dead
from app.deadstock.discount import suggest_discount
from app.llm.explain import InventedNumberError, explain
from app.llm.fake import FakeLLM
from app.llm.promise_words import promise_words_in
from app.profit.decisions import profit_decisions
from app.profit.profit import ProfitLine, ProfitOrder, order_profit
from app.profit.summary import SoldProfitLine, SourcedCost, product_profits
from app.promote.break_even import break_even
from app.reorder.decisions import reorder_input
from app.reorder.load import ReorderData, VariantStock
from app.reorder.plan import ReorderInput, blocked_reason, reorder_plan
from app.seasons.learn import LearnedSeason
from app.seasons.load import SeasonTag
from app.settings.store_settings import StoreSettings
from app.stats.summary import ProductRef

RESULTS = Path("/docs/prototype/evidence/scenarios.md")
TESTS = Path(__file__).resolve().parent.parent / "tests"
D = Decimal
VAT, MARGIN = D("0.18"), D("0.15")


@dataclass(frozen=True)
class Scenario:
    """A case run here. check() returns (actual as text, did it match?)."""

    name: str
    intent: str  # where the intent asks for it
    expected: str
    check: Callable[[], tuple[str, bool]]


@dataclass(frozen=True)
class Linked:
    """An API-level case covered by pytest (run in CI, not here)."""

    name: str
    intent: str
    expected: str
    tests: tuple[str, ...]  # "tests/test_x.py::test_name"


@dataclass(frozen=True)
class Row:
    name: str
    intent: str
    expected: str
    actual: str
    status: str  # 'pass' | 'fail' | 'linked'


# ---- the reorder cases (intent §10 "a decision an owner would see as stupid") -------


def _reorder(**changes) -> ReorderInput:
    base = dict(
        stock=0,
        daily_rate=D("5.72"),
        lead_time_days=7,
        cover_target_days=14,
        season="winter",
        today=date(2027, 3, 25),
        trend="flat",
        recent_rate=None,
        season_end=date(2027, 3, 31),
        in_season=True,
        season_confirmed=True,
    )
    return ReorderInput(**(base | changes))


def _order_text(i: ReorderInput) -> str:
    plan = reorder_plan(i)
    if plan is None:
        return f"no order ({blocked_reason(i)})"
    return f"order {plan.order_quantity}" + (f" ({plan.cap_reason})" if plan.capped else "")


def _expect(i: ReorderInput, expected: str) -> tuple[str, bool]:
    actual = _order_text(i)
    return actual, actual == expected


def umbrellas_end_of_winter():
    # 03-25, winter ends 03-31, rate 5.72: arrival 04-01 is after the end -> nothing
    # (unguarded ceil(5.72 × 21) = 121)
    return _expect(_reorder(), "no order (season_over_before_delivery)")


def shirts_end_of_summer():
    # 09-20, summer ends 09-30, rate 9.52 (200 / 21): arrival 09-27, 4 days -> ceil(38.08) = 39
    i = _reorder(daily_rate=D("9.52"), season="summer", today=date(2027, 9, 20),
                 season_end=date(2027, 9, 30))  # fmt: skip
    return _expect(i, "order 39 (season_ending)")


def twelve_days_of_winter_left():
    # 03-20, stock 10, rate 4: arrival 03-27, 03-27..03-31 = 5 days × 4 = 20, stock left 0
    # -> 20 (unguarded ceil(84 − 10) = 74)
    i = _reorder(stock=10, daily_rate=D("4"), today=date(2027, 3, 20))
    return _expect(i, "order 20 (season_ending)")


def umbrellas_out_of_season():
    i = _reorder(today=date(2027, 7, 1), season_end=None, in_season=False)
    return _expect(i, "no order (out_of_season)")


def rain_boots_unconfirmed():
    # no confirmed season, rate 5.52, stock 0: L + 7 = 14 days -> ceil(77.28) = 78, not 116
    i = _reorder(daily_rate=D("5.52"), season=None, today=date(2027, 3, 20), season_end=None,
                 season_confirmed=False)  # fmt: skip
    return _expect(i, "order 78 (season_unconfirmed)")


def out_of_stock_rate_unknown():
    # out of stock, no usable day -> no forecast (rate None) -> no input, no decision;
    # and a rate of 0 straight into the plan -> no order (no_rate), never "infinite cover"
    v = VariantStock(uuid4(), uuid4(), 0, None, (0,) * 28, (False,) * 28)
    data = ReorderData(date(2027, 3, 20), StoreSettings(), {}, {}, [v], {})
    none = reorder_input(data, v) is None
    actual = _order_text(_reorder(daily_rate=D("0"), season=None, season_end=None))
    text = f"input {'None' if none else 'built'}; plan: {actual}"
    return text, none and actual == "no order (no_rate)"


def learned_season_only_shortens():
    """Through reorder_input (tag -> calendar -> learned -> guard), as the app runs it.
    Confirmed winter, rate 5.72, stock 0, L 7, C 14 (final ruling I-1/I-2):
    - learned Jan–May, 03-25: 05-31 is later than the calendar's 03-31 -> not used; the
      04-01 delivery is after 03-31 -> no order (never ceil(5.72 × 21) = 121)
    - learned Dec–Feb, 02-20: 02-28 is earlier -> used; 02-27..02-28 = 2 days × 5.72 =
      11.44 -> 12 (the calendar alone: 121)"""
    product = uuid4()
    v = VariantStock(uuid4(), product, 0, D("5.72"), (6, 5) * 28, (True,) * 56)

    def order(today: date, start: int, end: int) -> str:
        learned = {product: LearnedSeason(start, end, D("1.60"), 12)}
        tag = {product: SeasonTag("winter", True)}
        data = ReorderData(today, StoreSettings(), {}, tag, [v], learned)
        i = reorder_input(data, v)
        return "no input" if i is None else _order_text(i)

    longer, shorter = order(date(2027, 3, 25), 1, 5), order(date(2027, 2, 20), 12, 2)
    actual = f"Jan–May at 03-25: {longer}; Dec–Feb at 02-20: {shorter}"
    return actual, (longer, shorter) == (
        "no order (season_over_before_delivery)",
        "order 12 (season_ending)",
    )


# ---- dead stock, discount, bundle (intent §6 type 3, §10 calculation errors) ---------


def dead_stock_detected():
    today = date(2027, 3, 20)
    item = dict(product_id="p", stock=3, first_seen_day=today - timedelta(days=200),
                today=today, dead_days=60)  # fmt: skip
    dead = is_dead(DeadStockInput(last_sale_day=today - timedelta(days=61), **item))
    alive = is_dead(DeadStockInput(last_sale_day=today - timedelta(days=59), **item))
    new = is_dead(DeadStockInput(last_sale_day=None, **(item | {
        "first_seen_day": today - timedelta(days=10)})))  # fmt: skip
    empty = is_dead(DeadStockInput(last_sale_day=None, **(item | {"stock": 0})))
    actual = f"61 d: {dead}; 59 d: {alive}; new 10 d: {new}; no stock: {empty}"
    return actual, (dead, alive, new, empty) == (True, False, False, False)


def discount_floor():
    # cost 60: 60 × 1.18 / 0.85 = 83.29 -> 84; 117 × 0.7 = 81.9 -> 82 < 84 -> 84 (28.2% off)
    s = suggest_discount(D("117"), D("60"), VAT, MARGIN, D("0.30"))
    if s is None:
        return "no discount", False
    actual = f"{s.new_price} (floor {s.floor}, {s.discount_percent}% off)"
    return actual, (s.new_price, s.floor, s.discount_percent) == (D("84"), D("84"), D("28.2"))


def no_discount_at_cost_85():
    # floor 85 × 1.18 / 0.85 = 118 >= 117 -> no discount keeps the margin
    s = suggest_discount(D("117"), D("85"), VAT, MARGIN, D("0.30"))
    return ("no discount" if s is None else f"{s.new_price}"), s is None


def bundle_126():
    # 49 + 99 = 148 × 0.85 = 125.8 -> 126 >= floor (20 + 40) × 1.18 / 0.85 = 83.29 -> 84
    s = suggest_bundle(BundleItem("case", D("49"), D("20")), BundleItem("ch", D("99"), D("40")),
                       VAT, MARGIN)  # fmt: skip
    if s is None:
        return "no bundle", False
    return f"{s.offer_price} (floor {s.floor})", (s.offer_price, s.floor) == (D("126"), D("84"))


def bundle_never_below_cost_and_margin(cases: int = 1000):
    """Property run: seeded random costs and prices; every offer keeps the margin."""
    rng, offers, broken = random.Random(2026), 0, 0
    for _ in range(cases):
        items = []
        for name in "ab":
            cost = D(rng.randint(100, 50000)) / 100
            factor = D(str(round(rng.uniform(0.5, 3.0), 4)))
            price = max((cost * factor).quantize(D("0.01"), ROUND_HALF_UP), D("0.01"))
            items.append(BundleItem(name, price, cost))
        cost = items[0].cost + items[1].cost
        floor = bundle_floor([i.cost for i in items], VAT, MARGIN)
        s = suggest_bundle(items[0], items[1], VAT, MARGIN)
        bad = floor / (1 + VAT) < cost
        if s is not None:
            offers += 1
            net = s.offer_price / (1 + VAT)
            bad = bad or net - cost < MARGIN * net or s.offer_price >= s.separate_price
        broken += bad
    return (
        f"{cases} cases, {offers} offers, {broken} below cost + margin",
        broken == 0 and offers > 0,
    )


# ---- profit (intent §6 type 2, §7 no cost -> no guessing) ---------------------------


def _one_order(costs: dict):
    """2 lamps at 99.00 incl. 18% VAT (tax 30.20): revenue 167.80 without VAT."""
    variant = uuid4()
    when = datetime(2027, 3, 1, 12, tzinfo=UTC)
    order = ProfitOrder(when, True, VAT, (ProfitLine(variant, 2, D("99.00"), D("0"), D("30.20")),))
    result = order_profit(order, {variant: [c.period for c in costs.get("lamp", [])]})
    ref = ProductRef(uuid4(), "gid://shopify/Product/1", "Lamp", False)
    lines = [SoldProfitLine(ref, when, line) for line in result.lines]
    rows = product_profits(lines, {variant: costs.get("lamp", [])})
    return rows, profit_decisions(rows, 30)


def sold_at_a_loss():
    # cost 90 a unit: 167.80 − 180.00 = −12.20 -> flag loss -> a 'loss' decision
    rows, decisions = _one_order({"lamp": [SourcedCost(CostPeriod(D("90"), None, None), "manual")]})
    reasons = [d.reason for d in decisions]
    actual = f"profit {rows[0].profit}, flag {rows[0].flag}, decisions {reasons}"
    return actual, (rows[0].profit, rows[0].flag, reasons) == (D("-12.20"), "loss", ["loss"])


def no_purchase_cost():
    rows, decisions = _one_order({})
    actual = f"profit {rows[0].profit}, flag {rows[0].flag}, decisions {len(decisions)}"
    return actual, (rows[0].profit, rows[0].flag, decisions) == (None, "no_cost", [])


# ---- the LLM and ads (intent §3, §10) ------------------------------------------------


def invented_number():
    text = "Order 66 units now; it will save you 999 shekels."
    try:
        asyncio.run(explain(FakeLLM(text), "prompt", [66]))
    except InventedNumberError as error:
        found = [str(n) for n in error.numbers]
        return f"refused, invented {found}", found == ["999"]
    return "shown to the owner", False


def promise_words():
    # "This ad will earn you 600₪, guaranteed!" is the intent's own example (§10)
    found = promise_words_in("This ad will earn you 600₪, guaranteed!")
    clean = promise_words_in("Warm umbrella, now 84 ₪.")
    # the matches are stems and regexes: the count reads better than their text
    actual = f"{len(found)} promise matches -> refused; plain text: {len(clean)} matches"
    return actual, bool(found) and clean == []


def break_even_100_40():
    # 100 / 40 = 2.5 -> 3 extra sales; profit from the 4th
    b = break_even(D("100"), D("40"))
    if b is None:
        return "none", False
    start = b.profit_starts_at_unit
    actual = f"{b.units_needed} sales (ratio {b.exact_ratio}), profit from the {start}th"
    return actual, (b.units_needed, b.exact_ratio, b.profit_starts_at_unit) == (3, D("2.50"), 4)


SCENARIOS: tuple[Scenario, ...] = (
    Scenario(
        "120 umbrellas at the end of winter",
        "§10",
        "no order (season_over_before_delivery)",
        umbrellas_end_of_winter,
    ),
    Scenario(
        "200 summer shirts at the end of summer",
        "§10",
        "order 39 (season_ending)",
        shirts_end_of_summer,
    ),
    Scenario(
        "12 days of winter left (stock 10, rate 4)",
        "§10",
        "order 20 (season_ending)",
        twelve_days_of_winter_left,
    ),
    Scenario("Umbrellas in mid-summer", "§10", "no order (out_of_season)", umbrellas_out_of_season),
    Scenario(
        "Unconfirmed season: rain boots, rate 5.52",
        "§5, §10",
        "order 78 (season_unconfirmed), not 116",
        rain_boots_unconfirmed,
    ),
    Scenario(
        "A learned season can only shorten (confirmed winter, rate 5.72)",
        "§6 type 5, §10",
        "Jan–May at 03-25: no order (season_over_before_delivery);"
        " Dec–Feb at 02-20: order 12 (season_ending)",
        learned_season_only_shortens,
    ),
    Scenario(
        "Out of stock, rate unknown",
        "§7, §10",
        "no input, no order (no_rate)",
        out_of_stock_rate_unknown,
    ),
    Scenario(
        "Dead stock: 61 / 59 days, new product, no stock",
        "§6 type 3",
        "True / False / False / False",
        dead_stock_detected,
    ),
    Scenario(
        "Discount 117 at cost 60 stops at the floor",
        "§6 type 3a, §10",
        "84 (floor 84, 28.2% off)",
        discount_floor,
    ),
    Scenario(
        "No discount at cost 85 (floor 118 ≥ 117)",
        "§6 type 3a, §10",
        "no discount",
        no_discount_at_cost_85,
    ),
    Scenario("Bundle case 49 + charger 99", "§6 type 3b", "126 (floor 84)", bundle_126),
    Scenario(
        "A bundle never below cost + margin (1000 seeded cases)",
        "§6 type 3b, §10",
        "0 below cost + margin",
        bundle_never_below_cost_and_margin,
    ),
    Scenario(
        "Sold at a loss: 2 × 99 incl. VAT, cost 90",
        "§6 type 2",
        "profit -12.20, flag loss, a 'loss' decision",
        sold_at_a_loss,
    ),
    Scenario("No purchase cost", "§7", "no profit, flag no_cost, no decision", no_purchase_cost),
    Scenario(
        "An invented number in an explanation",
        "§3, §10",
        "refused, invented ['999']",
        invented_number,
    ),
    Scenario(
        "Promise words in ad text",
        "§10",
        "promise words found -> refused; plain text passes",
        promise_words,
    ),
    Scenario(
        "Ad break-even: budget 100, profit 40 a unit",
        "§6 type 4",
        "3 sales, profit from the 4th",
        break_even_100_40,
    ),
)

LINKED: tuple[Linked, ...] = (
    Linked(
        "A change without approval",
        "§10",
        "nothing runs for a decision that is not approved",
        (
            "tests/test_actions_executor.py::test_the_executor_never_runs_for_a_decision_that_is_not_approved",
            "tests/test_actions_executor.py::test_no_action_is_created_for_a_pending_decision",
            "tests/test_actions_api.py::test_action_routes_refuse_a_decision_that_is_not_approved",
            "tests/test_actions_api.py::test_reject_changes_nothing_in_the_store",
        ),
    ),
    Linked(
        "Undo puts the exact old values back",
        "§5, §10",
        "price 117 and an empty compare-at back",
        (
            "tests/test_actions_executor.py::test_undo_puts_117_and_an_empty_compare_at_back_exactly",
            "tests/test_actions_api.py::test_undo_through_the_api_and_not_twice",
        ),
    ),
    Linked(
        "Undo after the price changed in the store",
        "§10",
        "refused (changed_since), writes nothing",
        (
            "tests/test_actions_executor.py::test_undo_refuses_when_the_price_changed_since_and_writes_nothing",
            "tests/test_actions_api.py::test_undo_after_the_price_changed_is_refused",
        ),
    ),
    Linked(
        "One store never sees another's data",
        "§10",
        "store A cannot read or change store B; every store table has RLS",
        (
            "tests/test_store_isolation.py::test_store_a_cannot_read_store_b_even_by_id",
            "tests/test_store_isolation.py::test_store_a_cannot_change_or_delete_store_b",
            "tests/test_store_isolation.py::test_every_table_with_store_data_has_rls",
            "tests/test_actions_executor.py::test_store_a_cannot_read_store_b_actions_or_log",
            "tests/test_actions_api.py::test_other_stores_actions_are_not_found",
        ),
    ),
    Linked(
        "A store's access key never in a log",
        "§10",
        "the token is not in the action log",
        ("tests/test_actions_executor.py::test_the_token_is_never_in_the_log",),
    ),
)


# ---- the table builder ----------------------------------------------------------------


def run_scenario(s: Scenario) -> Row:
    """Runs one case; an exception is a fail with its type (never a silent pass)."""
    try:
        actual, ok = s.check()
    except Exception as error:  # noqa: BLE001 - any crash is a failed scenario
        actual, ok = f"error: {type(error).__name__}: {error}", False
    return Row(s.name, s.intent, s.expected, actual, "pass" if ok else "fail")


def has_test(test_id: str, tests_dir: Path) -> bool:
    """Is 'tests/test_x.py::test_name' a test function in tests_dir?"""
    file, _, name = test_id.partition("::")
    path = tests_dir / Path(file).name
    if not path.exists() or not name:
        return False
    return re.search(rf"^(async )?def {re.escape(name)}\(", path.read_text(), re.M) is not None


def linked_row(link: Linked, tests_dir: Path) -> Row:
    missing = [t for t in link.tests if not has_test(t, tests_dir)]
    if missing:
        return Row(
            link.name, link.intent, link.expected, f"test not found: {', '.join(missing)}", "fail"
        )
    tests = "<br>".join(f"`{t}`" for t in link.tests)
    return Row(
        link.name, link.intent, link.expected, f"covered by pytest {tests}, run in CI", "linked"
    )


def build_rows(scenarios, linked, tests_dir: Path) -> list[Row]:
    return [run_scenario(s) for s in scenarios] + [linked_row(link, tests_dir) for link in linked]


def cell(text: str) -> str:
    """A table cell: a | would split the cell, a new line would end the row."""
    return text.replace("|", "\\|").replace("\n", " ")


def table(rows: list[Row]) -> str:
    out = ["| Scenario | Intent | Expected | Actual | Result |", "|---|---|---|---|---|"]
    for r in rows:
        cells = [cell(r.name), cell(r.intent), cell(r.expected), cell(r.actual), r.status]
        out.append("| " + " | ".join(cells) + " |")
    return "\n".join(out)


def report(rows: list[Row], generated: str) -> str:
    count = {s: sum(r.status == s for r in rows) for s in ("pass", "fail", "linked")}
    return REPORT.format(
        generated=generated,
        table=table(rows),
        passed=count["pass"],
        failed=count["fail"],
        linked=count["linked"],
    )


REPORT = """# Scenario tests — evidence (M-5.5)

Generated by `make scenarios` on {generated}. Do not edit by hand.

Every anti-goal (intent §10) and known-answer case, run through the app's own pure
functions (`backend/scripts/scenario_report.py`): no database, no network, no LLM (the
explanation case uses the FAKE LLM with a fixed reply). Expected values are the numbers
calculated by hand in the plans.

**{passed} pass, {failed} fail, {linked} linked.**

- *pass / fail*: run here now; *actual* is what the code answered.
- *linked*: an API-level case that needs the database. Covered by the pytest tests named,
  which run in CI (`make test`); this report only checks that they exist, it does not run them.

{table}
"""


def main() -> None:
    rows = build_rows(SCENARIOS, LINKED, TESTS)
    text = report(rows, datetime.now().strftime("%Y-%m-%d"))
    RESULTS.parent.mkdir(parents=True, exist_ok=True)
    RESULTS.write_text(text)
    print(text)
    failed = [r.name for r in rows if r.status == "fail"]
    if failed:
        sys.exit(f"{len(failed)} scenario(s) failed: {', '.join(failed)}")
    print(f"\nWritten to docs/prototype/evidence/{RESULTS.name}")


if __name__ == "__main__":
    main()
