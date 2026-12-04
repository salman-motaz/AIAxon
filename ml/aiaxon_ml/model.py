"""Step 7: the demand model, HistGradientBoostingRegressor with a Poisson loss.

Why this model:
- Gradient-boosted trees learn non-linear rules ("in late November, a product whose last 28
  days were high sells even more") without us writing them.
- loss="poisson" models COUNTS: predictions are never negative and the model works on the
  log scale, which suits data where most days are 0-2 units and a few are thousands.
- It handles missing values natively (NaN lags at the start of a product's life).

Wholesale spikes (TRAINING_PLAN, known limitations): one 4,000-unit order teaches the model
little about normal demand but pulls its fit hard. Option `cap_quantile` caps each product's
TRAINING target at that product's own quantile in train. The target being scored is never
capped: accuracy is always measured on what really sold.

Early stopping is OFF on purpose: scikit-learn's built-in early stopping holds out a RANDOM
part of train, which mixes future and past. The number of trees is chosen on the time-based
validation window instead (run_model.py --select).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor

from aiaxon_ml.features import FEATURES


@dataclass(frozen=True)
class ModelConfig:
    learning_rate: float = 0.05
    max_iter: int = 300
    max_leaf_nodes: int = 31
    min_samples_leaf: int = 100
    l2_regularization: float = 0.0
    cap_quantile: float | None = None  # e.g. 0.99; None = train on raw units

    def as_dict(self) -> dict[str, object]:
        return asdict(self)


def training_target(train: pd.DataFrame, cap_quantile: float | None) -> pd.Series:
    """Units to learn from; optionally capped per product at its own training quantile."""
    y = train["units"].astype(float)
    if cap_quantile is None:
        return y
    cap = train.groupby("stock_code")["units"].transform(lambda s: s.quantile(cap_quantile))
    return y.clip(upper=cap)


def fit(train: pd.DataFrame, config: ModelConfig, seed: int = 0) -> HistGradientBoostingRegressor:
    model = HistGradientBoostingRegressor(
        loss="poisson",
        learning_rate=config.learning_rate,
        max_iter=config.max_iter,
        max_leaf_nodes=config.max_leaf_nodes,
        min_samples_leaf=config.min_samples_leaf,
        l2_regularization=config.l2_regularization,
        early_stopping=False,
        random_state=seed,
    )
    model.fit(train[FEATURES], training_target(train, config.cap_quantile))
    return model


def predict(model: HistGradientBoostingRegressor, df: pd.DataFrame) -> np.ndarray:
    """Forecast units per row (>= 0 by construction of the Poisson loss)."""
    return model.predict(df[FEATURES])


def predict_by_stage(model: HistGradientBoostingRegressor, df: pd.DataFrame) -> list[np.ndarray]:
    """Forecasts after every boosting iteration, to pick the number of trees on validation."""
    return list(model.staged_predict(df[FEATURES]))
