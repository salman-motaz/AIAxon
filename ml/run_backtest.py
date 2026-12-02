"""Steps 9 and 10: rolling-origin backtest, and choosing the model on it.

  python run_backtest.py [--dataset jewelry] [--folds 8]
      Step 9. Scores the two step-7 configs and the baselines on every fold (details below).

  python run_backtest.py --select [--dataset jewelry]
      Step 10. Tries every candidate (6 configs x 8 tree counts, aiaxon_ml/model.py) on every fold
      and picks ONE: the lowest 28-day-total WAPE pooled over the folds, among candidates whose
      pooled |bias| <= 5 %. Writes backtest_selection.json. Run as often as you like.

  python run_backtest.py --confirm [--dataset jewelry]
      Step 10, once. Fits the chosen config on the step-5 train and scores it on the VALIDATION
      window next to the baselines and the step-7 configs. Writes backtest_confirm.json.

Why the 28-day total: reorder quantity and stock-out date use the sum over the horizon, where
day-to-day timing errors cancel. Daily WAPE rewards forecasting low on intermittent data
(step 9: the daily-WAPE pick was 13-36 % low on both stores), and a low forecast means stock-outs.
The bias limit stops the 28-day WAPE from being bought the same way.

Step 9, per fold (see aiaxon_ml/backtest.py): rebuild features with that fold's train end, run the
leakage test, compute the two baselines, refit the two step-7 model configs (read from
model_selection.json, NOT re-tuned), and score all four on the fold's 28 trading days.

Writes data/processed[/<dataset>]/backtest.json and backtest_forecasts.csv.gz, and
reports/figures[/<dataset>]/backtest_wape.png. Never touches the validation or test window.

From now on this is the judge for model changes: a change is kept only if it improves the
POOLED backtest scores (and wins on most folds), not because of one window.
"""
import json
import sys
import time
from pathlib import Path

import pandas as pd

from aiaxon_ml.backtest import (
    DEFAULT_FOLDS, check_pooled_metrics, fold_tables, head_to_head, make_folds, pooled_scores,
)
from aiaxon_ml.baselines import BASELINES, add_baselines
from aiaxon_ml.evaluate import movers, score
from aiaxon_ml.model import CANDIDATES, ITER_GRID, MAX_ABS_BIAS, ModelConfig, fit, predict, predict_at_stages
from aiaxon_ml.split import load_features, time_split

ROOT = Path(__file__).parent
DATASET = sys.argv[sys.argv.index("--dataset") + 1] if "--dataset" in sys.argv else "online_retail"
N_FOLDS = int(sys.argv[sys.argv.index("--folds") + 1]) if "--folds" in sys.argv else DEFAULT_FOLDS
SUBDIR = "" if DATASET == "online_retail" else DATASET
OUT = ROOT / "data/processed" / SUBDIR
FIGURES = ROOT / "reports/figures" / SUBDIR
MODELS = ("model", "model_unbiased")
METHODS = [*BASELINES, *MODELS]
LABELS = {
    "seasonal_naive": "seasonal naive", "mean_28": "mean 28",
    "model": "HGB best WAPE", "model_unbiased": "HGB unbiased",
}


def main() -> None:
    check_pooled_metrics()
    t0 = time.time()
    picks = {n: ModelConfig(**c) for n, c in json.loads((OUT / "model_selection.json").read_text())["chosen"].items()}
    daily = pd.read_csv(OUT / "daily.csv.gz", dtype={"stock_code": str}, parse_dates=["date"])
    calendar = pd.DatetimeIndex(sorted(daily["date"].unique()))
    folds = make_folds(calendar, N_FOLDS)

    fold_info, rows, frames = [], [], []
    for fold in folds:
        train, window, info = fold_tables(daily, fold)
        mover = movers(train)
        window, fallback = add_baselines(window)
        for name, config in picks.items():
            window[name] = predict(fit(train, config), window)
        assert window[METHODS].notna().all().all(), "a row has no forecast"
        info["baseline_fallback_share"] = fallback
        info["scores"] = {m: score(window, m, mover) for m in METHODS}
        fold_info.append(info)
        for m in METHODS:
            rows.append({"fold": fold.number, "method": m, **info["scores"][m]["all"]})
        frames.append(window[["stock_code", "date", "units", *METHODS]].assign(fold=fold.number))
        s = info["scores"]
        print(
            f"fold {fold.number} {info['first_day']}→{info['last_day']}: daily WAPE "
            + ", ".join(f"{m} {s[m]['all']['wape']:.3f}" for m in METHODS)
            + f"  ({time.time()-t0:.0f}s)",
            flush=True,
        )

    all_rows = pd.concat(frames, ignore_index=True)
    per_fold = pd.DataFrame(rows)
    summary = {
        m: {
            k: {"mean": round(float(per_fold.loc[per_fold.method == m, k].mean()), 4),
                "min": round(float(per_fold.loc[per_fold.method == m, k].min()), 4),
                "max": round(float(per_fold.loc[per_fold.method == m, k].max()), 4)}
            for k in ("wape", "wape_28d_sum", "bias")
        }
        for m in METHODS
    }
    duels = {
        f"{a}_vs_{b}": {metric: head_to_head(per_fold, a, b, metric) for metric in ("wape", "wape_28d_sum")}
        for a in MODELS for b in BASELINES
    }
    report = {
        "dataset": DATASET,
        "folds": N_FOLDS,
        "fold_trading_days": int(folds[0].end_t - folds[0].start_t + 1),
        "first_day": str(folds[0].first_day.date()),
        "last_day": str(folds[-1].last_day.date()),
        "configs_from": "model_selection.json (step 7, chosen on validation; not re-tuned)",
        "pooled": pooled_scores(all_rows, METHODS),
        "across_folds": summary,
        "head_to_head": duels,
        "per_fold": fold_info,
    }
    (OUT / "backtest.json").write_text(json.dumps(report, indent=2))
    all_rows.to_csv(OUT / "backtest_forecasts.csv.gz", index=False, compression="gzip")
    plot(per_fold, folds)
    print(json.dumps({k: report[k] for k in ("pooled", "head_to_head")}, indent=2))
    print(f"done in {time.time()-t0:.0f}s")


def plot(per_fold: pd.DataFrame, folds) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    FIGURES.mkdir(parents=True, exist_ok=True)
    ticks = [f"{f.number}\n{f.first_day:%Y-%m-%d}" for f in folds]
    fig, axes = plt.subplots(1, 2, figsize=(13, 4.5), sharex=True)
    for ax, metric, title in zip(axes, ("wape", "wape_28d_sum"), ("daily", "28-day total")):
        for m in METHODS:
            d = per_fold[per_fold.method == m].sort_values("fold")
            ax.plot(d["fold"], d[metric] * 100, marker="o", label=LABELS[m],
                    ls="-" if m in MODELS else "--")
        ax.set_title(f"WAPE {title} per fold (lower is better)")
        ax.set_ylabel("WAPE (%)")
        ax.set_xticks([f.number for f in folds], ticks, fontsize=7)
    axes[0].legend(fontsize=8)
    fig.suptitle(f"{DATASET} — rolling-origin backtest, {len(folds)} windows of 28 trading days")
    fig.tight_layout()
    fig.savefig(FIGURES / "backtest_wape.png", dpi=130)


def _key(i: int, n: int) -> str:
    return f"c{i}_n{n}"


def select() -> None:
    """Step 10: choose one config on the backtest folds by pooled 28-day WAPE with |bias| <= 5 %."""
    check_pooled_metrics()
    t0 = time.time()
    daily = pd.read_csv(OUT / "daily.csv.gz", dtype={"stock_code": str}, parse_dates=["date"])
    folds = make_folds(pd.DatetimeIndex(sorted(daily["date"].unique())), N_FOLDS)
    frames = []
    for fold in folds:
        train, window, _ = fold_tables(daily, fold)
        window, _ = add_baselines(window)
        cols = {}
        for i, config in enumerate(CANDIDATES):
            for n, f in predict_at_stages(fit(train, config), window, ITER_GRID).items():
                cols[_key(i, n)] = f
        frames.append(pd.concat([window[["stock_code", "units", *BASELINES]], pd.DataFrame(cols)], axis=1)
                      .assign(fold=fold.number))
        print(f"fold {fold.number} done ({time.time()-t0:.0f}s)", flush=True)
    rows = pd.concat(frames, ignore_index=True)

    keys = [_key(i, n) for i in range(len(CANDIDATES)) for n in ITER_GRID]
    pooled = pooled_scores(rows, keys)
    table = pd.DataFrame([
        {"candidate": i, **{k: v for k, v in CANDIDATES[i].as_dict().items() if k != "max_iter"},
         "max_iter": n, **pooled[_key(i, n)]}
        for i in range(len(CANDIDATES)) for n in ITER_GRID
    ]).sort_values(["wape_28d_sum", "wape"]).reset_index(drop=True)
    ok = table[table["bias"].abs() <= MAX_ABS_BIAS]
    best = ok.iloc[0] if len(ok) else table.loc[table["bias"].abs().idxmin()]
    chosen_key = _key(int(best["candidate"]), int(best["max_iter"]))
    chosen = ModelConfig(**{**CANDIDATES[int(best["candidate"])].as_dict(), "max_iter": int(best["max_iter"])})

    # The chosen pick next to the baselines, per fold and pooled.
    rows["chosen"] = rows[chosen_key]
    per_fold = pd.DataFrame([
        {"fold": f, "method": m, "wape_28d_sum": s["wape_28d_sum"], "wape": s["wape"], "bias": s["bias"]}
        for f, g in rows.groupby("fold") for m, s in pooled_scores(g, [*BASELINES, "chosen"]).items()
    ])
    report = {
        "dataset": DATASET,
        "rule": f"lowest pooled 28-day-total WAPE with |pooled bias| <= {MAX_ABS_BIAS}",
        "bias_rule_met": bool(len(ok)),
        "folds": N_FOLDS,
        "first_day": str(folds[0].first_day.date()),
        "last_day": str(folds[-1].last_day.date()),
        "chosen": chosen.as_dict(),
        "pooled": pooled_scores(rows, [*BASELINES, "chosen"]),
        "per_fold": per_fold.to_dict(orient="records"),
        "head_to_head": {
            f"chosen_vs_{b}": {m: head_to_head(per_fold, "chosen", b, m) for m in ("wape_28d_sum", "wape")}
            for b in BASELINES
        },
        "candidates_tried": len(table),
        "candidates_within_bias": int(len(ok)),
        "top_candidates": table.head(10).to_dict(orient="records"),
        "best_by_daily_wape_for_reference": table.sort_values("wape").iloc[0].to_dict(),
    }
    (OUT / "backtest_selection.json").write_text(json.dumps(report, indent=2, default=str))
    print(json.dumps({k: report[k] for k in ("chosen", "pooled", "head_to_head")}, indent=2))
    print(f"done in {time.time()-t0:.0f}s")


def confirm() -> None:
    """Step 10, run once: the chosen config on the validation window, never used to choose it."""
    chosen = ModelConfig(**json.loads((OUT / "backtest_selection.json").read_text())["chosen"])
    step7 = {f"step7_{n}": ModelConfig(**c)
             for n, c in json.loads((OUT / "model_selection.json").read_text())["chosen"].items()}
    parts = time_split(load_features(OUT / "features.csv.gz"))
    train, valid = parts["train"], parts["valid"]
    valid, fallback = add_baselines(valid)
    for name, config in {"chosen": chosen, **step7}.items():
        valid[name] = predict(fit(train, config), valid)
    methods = [*BASELINES, "chosen", *step7]
    mover = movers(train)
    report = {
        "dataset": DATASET,
        "window": "validation",
        "first_day": str(valid["date"].min().date()),
        "last_day": str(valid["date"].max().date()),
        "note": "step-7 configs were CHOSEN on this window, so their numbers here are optimistic; "
                "the step-10 config was not.",
        "chosen": chosen.as_dict(),
        "baseline_fallback_share": fallback,
        "scores": {m: score(valid, m, mover) for m in methods},
    }
    (OUT / "backtest_confirm.json").write_text(json.dumps(report, indent=2))
    print(json.dumps({m: report["scores"][m]["all"] for m in methods}, indent=2))


if __name__ == "__main__":
    if "--select" in sys.argv:
        select()
    elif "--confirm" in sys.argv:
        confirm()
    else:
        main()
