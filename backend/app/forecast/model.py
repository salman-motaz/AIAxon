"""The demand forecast model (S-2.3, intent §9.1).

One gradient boosting model per store, trained on all of that store's products
together. It learns from past forecasts: "standing at day T with this history,
how much sold on each of the next 28 days?" We replay that question at 13 past
origins (every 28 days, about one year) and learn from the answers.

Only days before the origin are ever used as features, so the model cannot
peek at the future. Only usable days (store open, product buyable) become
training rows: a zero on a closed day is not low demand.

Pure code: no database, no clock.
"""

from collections.abc import Collection, Iterable, Mapping, Sequence
from datetime import date, timedelta

import numpy as np
from sklearn.ensemble import HistGradientBoostingRegressor

from app.forecast.simple import HORIZON_DAYS, SEASON_DAYS, History

TRAIN_ORIGINS = 13  # training forecasts made every 28 days back from the origin (~1 year)
CLOSED_WEEKS = 8  # closed weekdays are judged on the last 8 weeks
CLOSED_MIN = 6  # closed on at least 6 of those 8 -> the store does not open that weekday
FEATURES = [
    "mean_7",
    "mean_28",
    "mean_91",  # mean units on usable days of the last 7/28/91 days (NaN if none usable)
    "usable_share_28",  # usable days / days available, over the last 28 days
    "age_days",  # len(history)
    "ly_same",  # mean usable units of the same 28 days a year ago; NaN if none
    "ly_before",  # mean usable units of the 28 days before those; NaN if none
    "store_mean_28",  # the store's daily total, averaged over the last 28 days
    "store_ly_ratio",  # store sales a year ago / the 28 days before them: is the store growing?
    "weekday",  # of the target day, 0 = Monday (categorical)
    "week_of_year",  # ISO week of the target day
    "horizon_day",  # 0..27: days after the origin
]
ORIGIN_FEATURES = len(FEATURES) - 3  # the first 9 do not depend on the target day
WEEKDAY_COLUMN = FEATURES.index("weekday")
PERIOD_DAYS = 28  # length of the "same days a year ago" windows
YEAR_BEFORE_DAYS = SEASON_DAYS + PERIOD_DAYS  # 392: where the window before them starts


def closed_weekdays(closed_days: Collection[date], last_day: date) -> set[int]:
    """Weekdays (0=Mon) closed on >= CLOSED_MIN of the last CLOSED_WEEKS such days."""
    closed = set(closed_days)
    result = set()
    for weekday in range(7):
        # the most recent day up to last_day that falls on this weekday
        newest = last_day - timedelta(days=(last_day.weekday() - weekday) % 7)
        days = [newest - timedelta(weeks=n) for n in range(CLOSED_WEEKS)]
        if sum(day in closed for day in days) >= CLOSED_MIN:
            result.add(weekday)
    return result


def store_daily(histories: Iterable[History]) -> list[int]:
    """Daily total units of the store, aligned on the LAST day.

    All histories end the same day. Length = the longest history.
    """
    total = np.zeros(0, dtype=np.int64)
    for history in histories:
        units = np.asarray(history.units, dtype=np.int64)
        if len(units) > len(total):  # grow at the front: the oldest days come first
            total = np.concatenate([np.zeros(len(units) - len(total), dtype=np.int64), total])
        total[len(total) - len(units) :] += units
    return total.tolist()


def _usable_mean(units: np.ndarray, usable: np.ndarray) -> float:
    """Mean of the units on usable days; NaN if there is none."""
    count = usable.sum()
    return float(units[usable].sum() / count) if count else float("nan")


def _origin_features(units: np.ndarray, usable: np.ndarray, store: np.ndarray) -> list[float]:
    """origin_features on numpy arrays (training calls it a lot, so arrays are built once)."""
    n = len(units)
    last_28 = usable[-28:]
    share = float(last_28.sum() / len(last_28)) if n else float("nan")

    ly_same = ly_before = float("nan")
    if n >= SEASON_DAYS:
        start = n - SEASON_DAYS
        ly_same = _usable_mean(
            units[start : start + PERIOD_DAYS], usable[start : start + PERIOD_DAYS]
        )
    if n >= YEAR_BEFORE_DAYS:
        start = n - YEAR_BEFORE_DAYS
        ly_before = _usable_mean(
            units[start : start + PERIOD_DAYS], usable[start : start + PERIOD_DAYS]
        )

    store_ratio = float("nan")
    m = len(store)
    if m >= YEAR_BEFORE_DAYS:
        before = store[m - YEAR_BEFORE_DAYS : m - SEASON_DAYS].sum()
        if before:
            store_ratio = float(
                store[m - SEASON_DAYS : m - SEASON_DAYS + PERIOD_DAYS].sum() / before
            )

    return [
        _usable_mean(units[-7:], usable[-7:]),
        _usable_mean(units[-28:], usable[-28:]),
        _usable_mean(units[-91:], usable[-91:]),
        share,
        float(n),
        ly_same,
        ly_before,
        float(store[-28:].sum() / 28),
        store_ratio,
    ]


def origin_features(history: History, store: Sequence[int]) -> list[float]:
    """The 9 features that don't depend on the target day (FEATURES[:9]), as known at the origin."""
    units = np.asarray(history.units, dtype=np.int64)
    usable = np.asarray(history.usable, dtype=bool)
    return _origin_features(units, usable, np.asarray(store, dtype=np.int64))


def _feature_table(origin_rows: np.ndarray, origin: date, horizon: int) -> np.ndarray:
    """One row per (product, target day): the 9 origin features, repeated, plus 3 day columns."""
    products = len(origin_rows)
    days = [origin + timedelta(days=n) for n in range(horizon)]
    day_columns = np.array(
        [[d.weekday(), d.isocalendar().week, n] for n, d in enumerate(days)], dtype=float
    )
    table = np.empty((products * horizon, len(FEATURES)))
    table[:, :ORIGIN_FEATURES] = np.repeat(origin_rows, horizon, axis=0)
    table[:, ORIGIN_FEATURES:] = np.tile(day_columns, (products, 1))
    return table


def training_rows(histories: Mapping[str, History], origin: date) -> tuple[np.ndarray, np.ndarray]:
    """X (rows x len(FEATURES)) and y (units) for TRAIN_ORIGINS past forecasts.
    For k = 1..TRAIN_ORIGINS: past origin o = origin - 28*k; each history is cut to the days
    before o (drop the last 28*k days); products with an empty cut are skipped; the store series
    is cut the same way. Targets are the 28 days from o; only usable target days become rows."""
    units = [np.asarray(h.units, dtype=np.int64) for h in histories.values()]
    usable = [np.asarray(h.usable, dtype=bool) for h in histories.values()]
    store = np.asarray(store_daily(histories.values()), dtype=np.int64)

    tables, targets = [], []
    for k in range(1, TRAIN_ORIGINS + 1):
        drop = HORIZON_DAYS * k
        store_cut = store[: len(store) - drop]
        rows, target_units, target_usable = [], [], []
        for u, ok in zip(units, usable, strict=True):
            cut = len(u) - drop
            if cut <= 0:
                continue
            rows.append(_origin_features(u[:cut], ok[:cut], store_cut))
            target_units.append(u[cut : cut + HORIZON_DAYS])
            target_usable.append(ok[cut : cut + HORIZON_DAYS])
        if not rows:
            continue
        table = _feature_table(np.array(rows), origin - timedelta(days=drop), HORIZON_DAYS)
        keep = np.concatenate(target_usable)
        tables.append(table[keep])
        targets.append(np.concatenate(target_units)[keep])

    if not tables:
        return np.empty((0, len(FEATURES))), np.empty(0)
    return np.vstack(tables), np.concatenate(targets).astype(float)


class DemandModel:
    """A fitted model for one store and one origin (the first day to forecast)."""

    def __init__(
        self,
        regressor: HistGradientBoostingRegressor,
        store: Sequence[int],
        origin: date,
        closed: set[int],
        training_rows: int = 0,
    ):
        self.regressor = regressor
        self.store = np.asarray(store, dtype=np.int64)
        self.origin = origin
        self.closed = closed  # weekdays the store does not open
        self.training_rows = training_rows  # how many rows the regressor learned from

    def forecast(self, history: History, horizon: int = HORIZON_DAYS) -> list[float]:
        """Matches backtest.Method, so the backtest scores it like the simple methods."""
        return self.forecast_many({"product": history}, horizon)["product"]

    def forecast_many(
        self, histories: Mapping[str, History], horizon: int = HORIZON_DAYS
    ) -> dict[str, list[float]]:
        """One predict call for all products (fast path for the job and the backtest)."""
        if not histories:
            return {}
        rows = [origin_features(h, self.store) for h in histories.values()]
        table = _feature_table(np.array(rows), self.origin, horizon)
        predicted = np.clip(self.regressor.predict(table), 0, None).reshape(len(rows), horizon)
        # a closed weekday is zero for sure: the model must not guess there
        closed_days = np.isin(table[:horizon, WEEKDAY_COLUMN], list(self.closed))
        predicted[:, closed_days] = 0.0
        return {key: [float(v) for v in row] for key, row in zip(histories, predicted, strict=True)}


def train(
    histories: Mapping[str, History], origin: date, closed_days: Collection[date]
) -> DemandModel:
    """Fit one model for a store. origin = first day to forecast; every history ends the day before.

    Raises ValueError("not enough history to train") when there is no training row or no sale.
    """
    x, y = training_rows(histories, origin)
    if len(y) == 0 or y.sum() == 0:
        raise ValueError("not enough history to train")
    # Fixed settings, not tuned on the scored windows: tuning there would leak the test.
    regressor = HistGradientBoostingRegressor(
        loss="poisson",
        learning_rate=0.05,
        max_iter=300,
        max_leaf_nodes=31,
        min_samples_leaf=100,
        l2_regularization=1.0,
        categorical_features=[WEEKDAY_COLUMN],
        early_stopping=False,
        random_state=0,
    )
    regressor.fit(x, y)
    closed = closed_weekdays(closed_days, origin - timedelta(days=1))
    return DemandModel(regressor, store_daily(histories.values()), origin, closed, len(y))
