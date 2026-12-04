"""Run step 7 in two separate phases, so the test window is used exactly once.

  python run_model.py --select [--dataset jewelry]
      Train on TRAIN, score every candidate on VALIDATION and fix two picks: the best by
      daily WAPE, and the best by daily WAPE with |bias| <= 5 %. Writes
      data/processed/model_selection.json.
      Run this as often as you like.

  python run_model.py --test [--dataset jewelry]
      Reads the chosen config, refits it on TRAIN + VALIDATION, scores the model AND the
      baselines on TEST, writes data/processed/model_test.json and figures in ml/reports/.
      Run this ONCE, after selection is final. Re-running it after changing the model
      because of the test score turns the test set into a second validation set.

  --dataset jewelry  works on data/processed/jewelry/ and reports/figures/jewelry/ (step 8);
                     the default is Online Retail II in data/processed/ and reports/figures/.
"""
import json
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

from aiaxon_ml.baselines import BASELINES, add_baselines
from aiaxon_ml.evaluate import movers, score, wape
from aiaxon_ml.features import FEATURES
from aiaxon_ml.model import ModelConfig, fit, predict, predict_by_stage
from aiaxon_ml.split import load_features, time_split

ROOT = Path(__file__).parent
DATASET = sys.argv[sys.argv.index("--dataset") + 1] if "--dataset" in sys.argv else "online_retail"
SUBDIR = "" if DATASET == "online_retail" else DATASET
OUT = ROOT / "data/processed" / SUBDIR
FIGURES = ROOT / "reports/figures" / SUBDIR
SELECTION = OUT / "model_selection.json"

CANDIDATES = [
    ModelConfig(learning_rate=0.05, max_iter=600, max_leaf_nodes=31, min_samples_leaf=100),
    ModelConfig(learning_rate=0.05, max_iter=600, max_leaf_nodes=63, min_samples_leaf=200),
    ModelConfig(learning_rate=0.05, max_iter=600, max_leaf_nodes=15, min_samples_leaf=50),
    ModelConfig(learning_rate=0.05, max_iter=600, max_leaf_nodes=31, min_samples_leaf=100, cap_quantile=0.99),
    ModelConfig(learning_rate=0.05, max_iter=600, max_leaf_nodes=31, min_samples_leaf=100, cap_quantile=0.95),
    ModelConfig(learning_rate=0.05, max_iter=600, max_leaf_nodes=31, min_samples_leaf=100, l2_regularization=1.0),
]
ITER_GRID = (50, 100, 150, 200, 300, 400, 500, 600)
MAX_ABS_BIAS = 0.05
MODELS = ("model", "model_unbiased")


def _config_from_row(row: pd.Series) -> ModelConfig:
    cap = row["cap_quantile"]
    return ModelConfig(
        learning_rate=float(row["learning_rate"]),
        max_iter=int(row["max_iter"]),
        max_leaf_nodes=int(row["max_leaf_nodes"]),
        min_samples_leaf=int(row["min_samples_leaf"]),
        l2_regularization=float(row["l2_regularization"]),
        cap_quantile=None if pd.isna(cap) else float(cap),
    )


def _unbiased_pick(table: pd.DataFrame) -> pd.Series:
    """Best daily WAPE with |bias| <= MAX_ABS_BIAS; if none qualifies, the smallest |bias|."""
    ok = table[table["bias"].abs() <= MAX_ABS_BIAS]
    return ok.iloc[0] if len(ok) else table.loc[table["bias"].abs().idxmin()]


def select() -> None:
    parts = time_split(load_features(OUT / "features.csv.gz"))
    train, valid = parts["train"], parts["valid"]
    mover = movers(train)
    valid_b, _ = add_baselines(valid)
    results = []
    for i, config in enumerate(CANDIDATES):
        t = time.time()
        model = fit(train, config)
        stages = predict_by_stage(model, valid)
        for n in ITER_GRID:
            f = stages[n - 1]
            totals = valid.assign(f=f).groupby("stock_code")[["units", "f"]].sum()
            results.append({
                "candidate": i, "max_iter": n, **{k: v for k, v in config.as_dict().items() if k != "max_iter"},
                "wape": round(wape(valid["units"], f), 4),
                "wape_28d_sum": round(wape(totals["units"], totals["f"]), 4),
                "bias": round(float(f.sum() / valid["units"].sum() - 1), 4),
            })
        print(f"candidate {i} done in {time.time()-t:.0f}s", flush=True)
    table = pd.DataFrame(results).sort_values(["wape", "wape_28d_sum"]).reset_index(drop=True)
    # Two picks, both fixed BEFORE the test window is touched:
    # - "model": lowest daily WAPE.
    # - "model_unbiased": lowest daily WAPE among configs with |bias| <= MAX_ABS_BIAS. On
    #   intermittent data WAPE rewards forecasting low (capping spikes lowers the mean), and a
    #   forecast that is 20 % low means stock-outs, so we keep an honest alternative.
    picks = {
        "model": _config_from_row(table.iloc[0]),
        "model_unbiased": _config_from_row(_unbiased_pick(table)),
    }

    # Full scores of the picks on validation, next to the baselines.
    models = {name: fit(train, config) for name, config in picks.items()}
    for name, m in models.items():
        valid_b[name] = predict(m, valid)
    scores = {name: score(valid_b, name, mover) for name in [*BASELINES, *picks]}
    model = models["model"]

    # Which features matter: permutation importance on validation (drop in daily WAPE when a
    # feature's values are shuffled). Computed on validation, never on test.
    rng = np.random.default_rng(0)
    base = wape(valid["units"], valid_b["model"])
    importance = {}
    for col in FEATURES:
        drops = []
        for _ in range(3):
            shuffled = valid.copy()
            shuffled[col] = rng.permutation(shuffled[col].to_numpy())
            drops.append(wape(valid["units"], predict(model, shuffled)) - base)
        importance[col] = round(float(np.mean(drops)), 4)
    importance = dict(sorted(importance.items(), key=lambda kv: -kv[1]))

    report = {
        "dataset": DATASET,
        "chosen": {name: c.as_dict() for name, c in picks.items()},
        "max_abs_bias_for_unbiased": MAX_ABS_BIAS,
        "valid_scores": scores,
        "permutation_importance_valid_wape": importance,
        "top_candidates": table.head(10).to_dict(orient="records"),
        "candidates_tried": len(table),
    }
    SELECTION.write_text(json.dumps(report, indent=2, default=str))
    print(json.dumps({k: report[k] for k in ("chosen", "valid_scores")}, indent=2))
    print(json.dumps(importance, indent=2))


def final_test() -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    picks = {name: ModelConfig(**c) for name, c in json.loads(SELECTION.read_text())["chosen"].items()}
    parts = time_split(load_features(OUT / "features.csv.gz"))
    train_valid = pd.concat([parts["train"], parts["valid"]], ignore_index=True)
    test = parts["test"]
    mover = movers(parts["train"])  # same fast/slow labels as in selection
    test_b, fallback = add_baselines(test)
    for name, config in picks.items():
        test_b[name] = predict(fit(train_valid, config), test)
    scores = {name: score(test_b, name, mover) for name in [*BASELINES, *MODELS]}
    report = {
        "chosen": {name: c.as_dict() for name, c in picks.items()},
        "dataset": DATASET,
        "refit_on": "train + valid",
        "test_first_day": str(test["date"].min().date()),
        "test_last_day": str(test["date"].max().date()),
        "baseline_fallback_share": fallback,
        "test_scores": scores,
    }
    (OUT / "model_test.json").write_text(json.dumps(report, indent=2))
    test_b[["stock_code", "date", "units", *BASELINES, *MODELS]].to_csv(
        OUT / "test_forecasts.csv.gz", index=False, compression="gzip"
    )

    # Figures for the report: the 4 best-selling products in test, actual vs forecasts.
    FIGURES.mkdir(parents=True, exist_ok=True)
    top = test.groupby("stock_code")["units"].sum().nlargest(4).index
    fig, axes = plt.subplots(2, 2, figsize=(12, 7), sharex=True)
    for ax, code in zip(axes.flat, top):
        d = test_b[test_b["stock_code"] == code]
        ax.plot(d["date"], d["units"], color="black", lw=1.5, label="actual")
        ax.plot(d["date"], d["model"], lw=1.5, label="HGB (best WAPE)")
        ax.plot(d["date"], d["model_unbiased"], lw=1.5, label="HGB (unbiased)")
        ax.plot(d["date"], d["mean_28"], lw=1, ls="--", label="mean 28")
        ax.plot(d["date"], d["seasonal_naive"], lw=1, ls=":", label="seasonal naive")
        ax.set_title(f"product {code}")
        ax.set_ylabel("units / day")
    axes.flat[0].legend(fontsize=8)
    fig.autofmt_xdate()
    fig.suptitle(f"{DATASET} — test window (last 28 trading days): actual vs forecast")
    fig.tight_layout()
    fig.savefig(FIGURES / "test_top4_products.png", dpi=130)

    labels = ["seasonal naive", "mean 28", "HGB best WAPE", "HGB unbiased"]
    keys = ["seasonal_naive", "mean_28", *MODELS]
    fig, ax = plt.subplots(figsize=(8, 4))
    x = np.arange(len(labels))
    ax.bar(x - 0.2, [scores[k]["all"]["wape"] * 100 for k in keys], 0.4, label="daily")
    ax.bar(x + 0.2, [scores[k]["all"]["wape_28d_sum"] * 100 for k in keys], 0.4, label="28-day total")
    ax.set_xticks(x, labels)
    ax.set_ylabel("WAPE (%) — lower is better")
    ax.set_title(f"{DATASET} — test window: WAPE by method")
    ax.legend()
    fig.tight_layout()
    fig.savefig(FIGURES / "test_wape.png", dpi=130)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    if "--select" in sys.argv:
        select()
    elif "--test" in sys.argv:
        final_test()
    else:
        sys.exit(__doc__)
