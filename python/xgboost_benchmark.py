"""
XGBoost benchmark: the strongest challenger to the logistic model (sas/05_logistic_model.sas).

Fair comparison
  Same population, samples (TRAIN / VALIDATION), 11 inputs and evaluation (alert budgets, ties broken
  by txn_id) as python/model_reference.py. The logistic model is refitted here with the same code, and
  its result at 25 alerts/day must equal the SAS result in reports/model_results_sas.csv: that proves
  this script judges both models exactly as before.

Honest evaluation
  The hyperparameters are FIXED in advance and never tuned on VALIDATION. Tuning on the data that judges
  the model would make it look better than it really is.

Why min_child_weight is so low
  XGBoost limits a leaf by the sum of p(1-p) of its transactions, not by their number. With fraud at
  about 0.1%, p(1-p) is about 0.001 per transaction, so the default of 1 needs roughly 1,000 transactions
  per leaf, and the 46 unknown-device frauds in TRAIN could never get a leaf of their own.
  Same lesson as minleafsize in sas/06_tree_model.sas.

Usage:
    python3 python/xgboost_benchmark.py
"""
import logging
import sys
from pathlib import Path

import pandas as pd
import xgboost as xgb

from model_reference import BUDGETS, auc, fit, metrics, model_population, prepare, score, top_k
from rules_reference import feature_table

logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")
logger = logging.getLogger(__name__)

REPORTS = Path("reports")
SAS_RESULTS = REPORTS / "model_results_sas.csv"
OUTPUT = REPORTS / "xgboost_vs_logistic_python.csv"

PARAMS = {
    "objective": "binary:logistic",
    "max_depth": 3,               # small trees: each one learns a simple pattern
    "eta": 0.05,                  # learning rate: each tree corrects only a little of the previous error
    "subsample": 0.8,             # each tree sees 80% of the transactions...
    "colsample_bytree": 0.8,      # ...and 80% of the inputs, which reduces overfitting
    "min_child_weight": 0.01,     # see the docstring: the default of 1 blocks leaves for rare fraud
    "tree_method": "hist",
    "seed": 2026,
    "nthread": 1,                 # one thread: identical results on every run
}
N_TREES = 300


def fit_xgboost(population: pd.DataFrame) -> xgb.Booster:
    train = population[population["sample"].eq("TRAIN")]
    dtrain = xgb.DMatrix(prepare(train), label=train["fraud_label"])
    return xgb.train(PARAMS, dtrain, num_boost_round=N_TREES)


def judge(name: str, sample: pd.DataFrame, score_column: str) -> list[dict]:
    """Fraud caught at each alert budget, with the AUC: the same measures as model_reference.py."""
    ranked = sample.assign(p_fraud=sample[score_column])
    days = ranked["date_key"].nunique()
    model_auc = auc(ranked["fraud_label"].to_numpy(), ranked["p_fraud"].to_numpy())
    rows = []
    for n in BUDGETS:
        row = metrics(f"{n} alerts/day", top_k(ranked, n * days), ranked)
        rows.append({"model": name, **row, "auc": model_auc})
    return rows


def main():
    population = model_population(feature_table())

    # 1. the champion (same code as the verified parallel run) and the challenger
    population["p_logistic"] = score(population, fit(population))
    booster = fit_xgboost(population)
    population["p_xgboost"] = booster.predict(xgb.DMatrix(prepare(population)))

    train = population[population["sample"].eq("TRAIN")]
    validation = population[population["sample"].eq("VALIDATION")]

    # 2. judge both on VALIDATION (out of time)
    results = pd.DataFrame(judge("Logistic", validation, "p_logistic") + judge("XGBoost", validation, "p_xgboost"))
    results = results[["model", "approach", "alerts", "fraud_caught", "precision", "recall", "value_detection", "auc"]]

    # 3. check: the logistic rows must reproduce SAS, otherwise the comparison cannot be trusted
    sas = pd.read_csv(SAS_RESULTS).rename(columns=str.lower).set_index("approach")["fraud_caught"]
    ours = results.query("model == 'Logistic' and approach == '25 alerts/day'")["fraud_caught"].iloc[0]
    theirs = sas["model at 25 alerts/day"]
    if ours != theirs:
        logger.error("Logistic at 25 alerts/day: %s here but %s in SAS. Fix the evaluation first.", ours, theirs)
        sys.exit(1)
    logger.info("Check passed: logistic at 25 alerts/day = %s, as in SAS", ours)

    pd.set_option("display.width", 200)
    print("\nValidation (out of time, never seen in training)")
    print(results.round(4).to_string(index=False))

    # 4. overfitting check: how much does each model lose from TRAIN to VALIDATION?
    print("\nAUC on TRAIN vs VALIDATION (a big drop means overfitting)")
    for name, column in [("Logistic", "p_logistic"), ("XGBoost", "p_xgboost")]:
        train_auc = auc(train["fraud_label"].to_numpy(), train[column].to_numpy())
        valid_auc = auc(validation["fraud_label"].to_numpy(), validation[column].to_numpy())
        print(f"  {name:<9} train {train_auc:.4f}  validation {valid_auc:.4f}  drop {train_auc - valid_auc:.4f}")

    # 5. ranking detail and what XGBoost relies on
    print(f"\nDistinct scores on VALIDATION: logistic {validation['p_logistic'].nunique():,}, "
          f"XGBoost {validation['p_xgboost'].nunique():,}")
    gain = pd.Series(booster.get_score(importance_type="gain")).sort_values(ascending=False)
    print("\nXGBoost importance (average gain per split)")
    print((gain / gain.max()).round(3).to_string())

    results.to_csv(OUTPUT, index=False)
    logger.info("Saved %s", OUTPUT)


if __name__ == "__main__":
    main()
