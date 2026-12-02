"""
Step 5 of Phase 5: is XGBoost's lead real, and how many alerts per day should the bank review?

1. Bootstrap test (resampling whole DAYS)
   The validation period has only about 108 frauds, so a lead of a few frauds could be luck. We draw the
   validation days with replacement N_BOOT times, rerun each alert budget on every resample, and record
   XGBoost minus logistic. Whole days are resampled, not single transactions, because transactions on the
   same day are related (one account takeover can produce several fraud transfers in an hour).
   If the 95% interval of the difference stays above 0, the lead is unlikely to be luck.

2. Cost-based alert volume
   Each alert costs COST_PER_ALERT to investigate (assumption in docs/business_case.md, section 8) and each
   fraud caught is assumed to save its full amount. For every volume from 1 to CAPACITY alerts per day:
       net benefit = fraud value caught - alerts x COST_PER_ALERT
   The best volume is the one with the highest net benefit, within the team's capacity.

Both models are fitted exactly as in model_reference.py and xgboost_benchmark.py, and judged with the same
ranking (highest score first, ties broken by txn_id).

Usage:
    python3 python/model_selection.py
"""
import logging

import numpy as np
import pandas as pd
import xgboost as xgb

from model_reference import BUDGETS, OPERATING_POINT, REPORTS, fit, model_population, prepare, score
from rules_reference import feature_table
from xgboost_benchmark import fit_xgboost

logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")
logger = logging.getLogger(__name__)

COST_PER_ALERT = 25.0        # USD per alert investigated (business case, section 8)
CAPACITY = 50                # alerts per day the investigation team can review
N_BOOT = 1000
SEED = 2026
MODELS = {"Logistic": "p_logistic", "XGBoost": "p_xgboost"}


# ---------------------------------------------------------------- data
def scored_validation() -> pd.DataFrame:
    population = model_population(feature_table())
    population["p_logistic"] = score(population, fit(population))
    population["p_xgboost"] = fit_xgboost(population).predict(xgb.DMatrix(prepare(population)))
    return population[population["sample"].eq("VALIDATION")].copy()


def ranked(scores: np.ndarray, txn_ids: np.ndarray) -> np.ndarray:
    """Positions from highest score to lowest; ties broken by txn_id (as everywhere else in the project)."""
    return np.lexsort((txn_ids, -scores))


# ---------------------------------------------------------------- 1. bootstrap
def bootstrap(validation: pd.DataFrame) -> pd.DataFrame:
    days = np.sort(validation["date_key"].unique())
    by_day = {day: group for day, group in validation.groupby("date_key")}
    columns = ["txn_id", "fraud_label"] + list(MODELS.values())
    arrays = {day: {c: group[c].to_numpy() for c in columns} for day, group in by_day.items()}

    rng = np.random.default_rng(SEED)
    differences = {n: [] for n in BUDGETS}
    for _ in range(N_BOOT):
        chosen = rng.choice(days, size=len(days), replace=True)
        sample = {c: np.concatenate([arrays[day][c] for day in chosen]) for c in columns}
        caught = {}
        for name, column in MODELS.items():
            cumulative = np.cumsum(sample["fraud_label"][ranked(sample[column], sample["txn_id"])])
            caught[name] = {n: int(cumulative[n * len(days) - 1]) for n in BUDGETS}
        for n in BUDGETS:
            differences[n].append(caught["XGBoost"][n] - caught["Logistic"][n])

    rows = []
    for n in BUDGETS:
        d = np.array(differences[n])
        rows.append({"alerts_per_day": n,
                     "mean_difference": d.mean(),
                     "ci_low_95": np.percentile(d, 2.5),
                     "ci_high_95": np.percentile(d, 97.5),
                     "share_xgboost_more": (d > 0).mean(),
                     "share_equal": (d == 0).mean(),
                     "share_logistic_more": (d < 0).mean()})
    return pd.DataFrame(rows)


# ---------------------------------------------------------------- 2. cost-based alert volume
def cost_curve(validation: pd.DataFrame) -> pd.DataFrame:
    days = validation["date_key"].nunique()
    rows = []
    for name, column in MODELS.items():
        order = ranked(validation[column].to_numpy(), validation["txn_id"].to_numpy())
        fraud = validation["fraud_label"].to_numpy()[order]
        value = (validation["fraud_label"] * validation["amount"]).to_numpy()[order]
        caught, value_caught = np.cumsum(fraud), np.cumsum(value)
        for n in range(1, CAPACITY + 1):
            k = n * days
            cost = k * COST_PER_ALERT
            rows.append({"model": name, "alerts_per_day": n, "fraud_caught": int(caught[k - 1]),
                         "fraud_value_caught": value_caught[k - 1], "investigation_cost": cost,
                         "net_benefit": value_caught[k - 1] - cost,
                         "net_benefit_per_day": (value_caught[k - 1] - cost) / days})
    return pd.DataFrame(rows)


def main():
    validation = scored_validation()
    days, frauds = validation["date_key"].nunique(), int(validation["fraud_label"].sum())
    logger.info("Validation: %s days, %s frauds, %s transactions", days, frauds, len(validation))
    pd.set_option("display.width", 200)

    # 1. is the lead real?
    boot = bootstrap(validation)
    print(f"\n1. Bootstrap ({N_BOOT} resamples of the {days} validation days): XGBoost minus logistic, frauds caught")
    print(boot.round(3).to_string(index=False))

    # 2. how many alerts per day?
    curve = cost_curve(validation)
    best = curve.loc[curve.groupby("model")["net_benefit"].idxmax()]
    at_operating_point = curve[curve["alerts_per_day"].eq(OPERATING_POINT)]
    print(f"\n2. Net benefit at ${COST_PER_ALERT:.0f} per alert (fraud value caught minus investigation cost)")
    print("   Best volume for each model (within the capacity of", CAPACITY, "alerts per day):")
    print(best.round(0).to_string(index=False))
    print(f"\n   At the current operating point ({OPERATING_POINT} alerts per day):")
    print(at_operating_point.round(0).to_string(index=False))

    boot.to_csv(REPORTS / "bootstrap_xgboost_vs_logistic.csv", index=False)
    curve.to_csv(REPORTS / "cost_curve_python.csv", index=False)
    logger.info("Saved reports/bootstrap_xgboost_vs_logistic.csv and reports/cost_curve_python.csv")


if __name__ == "__main__":
    main()
