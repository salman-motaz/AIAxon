"""scripts/learn_seasons_dataset.py, the pure parts: the shop's days, the best sellers,
and the report (which must say it is a public dataset, not a real store)."""

from datetime import date, timedelta
from decimal import Decimal
from uuid import uuid4

from app.sales.daily import SaleLine, VariantInfo
from scripts.learn_seasons_dataset import learn_top, product_days, report
from scripts.online_retail import CleanData

FIRST, TODAY = date(2010, 1, 1), date(2011, 1, 5)


def shop():
    """Two products sold every day of 2010: a Nov–Dec one (5 a day then, 1 otherwise)
    and a flat one (1 a day, so it sells less: 365). The first: Nov 150, Dec 155,
    Jan–Oct 304 in all -> overall (150 + 155 + 304) / 12 = 50.75; Nov 2.96, Dec 3.05,
    the rest about 0.6 -> Nov–Dec."""
    xmas, flat = uuid4(), uuid4()
    data = CleanData()
    data.variants = [VariantInfo(xmas, xmas, FIRST), VariantInfo(flat, flat, FIRST)]
    day = FIRST
    while day < date(2011, 1, 1):
        data.sales.append(SaleLine(xmas, day, "o", 5 if day.month >= 11 else 1, Decimal(1)))
        data.sales.append(SaleLine(flat, day, "o", 1, Decimal(1)))
        day += timedelta(days=1)
    return data, xmas, flat


def test_the_best_seller_first_and_only_the_seasonal_one_learns_a_season():
    data, xmas, flat = shop()
    units, open_days = product_days(data, FIRST, TODAY.replace(day=1))
    assert len(open_days) == 365
    names = {xmas: ("11111", "PAPER CHAIN KIT"), flat: ("22222", "MUG")}
    first, second = learn_top(units, open_days, TODAY, names)
    assert (first.code, first.units) == ("11111", 61 * 5 + 304)  # 61 days of Nov–Dec
    assert first.season is not None
    assert (first.season.start_month, first.season.end_month) == (11, 12)
    assert (second.code, second.season) == ("22222", None)


def test_learn_top_keeps_only_the_top_n():
    data, _, _ = shop()
    units, open_days = product_days(data, FIRST, TODAY.replace(day=1))
    assert len(learn_top(units, open_days, TODAY, {}, top=1)) == 1


def test_the_report_says_public_data_not_a_real_store():
    data, xmas, flat = shop()
    units, open_days = product_days(data, FIRST, TODAY.replace(day=1))
    results = learn_top(units, open_days, TODAY, {xmas: ("11111", "KIT"), flat: ("22222", "MUG")})
    text = report(results, FIRST, TODAY - timedelta(days=1), TODAY, 0.1)
    assert "Public dataset (Online Retail II" in text and "Not a real store" in text
    assert "**1 of 2 products (50%) have a learned season**" in text
    assert "| 11111 | KIT | 609 | Nov–Dec |" in text
    assert "**1 of them pass `usable_for_guard`**" in text  # Nov–Dec: 2 months
