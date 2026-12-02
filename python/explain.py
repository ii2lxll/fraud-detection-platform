"""
Phase 6, step 1: reason codes. Why was each transaction flagged?

For every alert, the contribution of each input to the fraud score is computed, and the three largest
positive contributions become plain-English reasons for the investigator, for example:
    "Device never seen on this customer's account" + "4 other transactions in the hour before"

How the contributions are computed (both are exact SHAP values, no approximation)
  Logistic (champion)  contribution = coefficient x (value - its average in TRAIN), in log-odds.
                       For a linear model with the average as the baseline, these ARE the SHAP values.
  XGBoost (challenger) XGBoost computes TreeSHAP itself: Booster.predict(..., pred_contribs=True).

Both add up exactly: baseline + sum of contributions = the model's log-odds for that transaction.
The script checks this for every transaction and stops if it ever fails.

The alert queue is the champion's top 11 alerts per day (ADR 0005), on the validation period.

Usage:
    python3 python/explain.py
"""
import logging
import sys

import numpy as np
import pandas as pd
import xgboost as xgb

from model_reference import FEATURES, REPORTS, fit, model_population, prepare
from rules_reference import feature_table
from xgboost_benchmark import fit_xgboost

logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")
logger = logging.getLogger(__name__)

ALERTS_PER_DAY = 11          # operating point (ADR 0005)
TOP_REASONS = 3
NOT_A_REASON = {"is_card"}   # counts in the score, but "it was a transfer" tells an investigator nothing
OUTPUT = REPORTS / "alert_reasons_validation.csv"


# ---------------------------------------------------------------- contributions
def logistic_contributions(features: pd.DataFrame, coefficients: pd.Series, baseline: pd.Series) -> pd.DataFrame:
    """coefficient x (value - baseline) for every input, in log-odds (exact SHAP for a linear model)."""
    return (features[FEATURES].astype(float) - baseline[FEATURES]) * coefficients[FEATURES]


def check_additivity(name: str, base: float, contributions: pd.DataFrame, log_odds: np.ndarray):
    """Baseline + contributions must rebuild each transaction's log-odds exactly."""
    rebuilt = base + contributions.sum(axis=1).to_numpy()
    worst = float(np.max(np.abs(rebuilt - log_odds)))
    if worst > 1e-4:
        logger.error("%s: contributions do not add up to the score (largest gap %.6f)", name, worst)
        sys.exit(1)
    logger.info("%s: contributions add up to the score for every transaction (largest gap %.1e)", name, worst)


# ---------------------------------------------------------------- reason codes
def reason_text(feature: str, row: pd.Series) -> str:
    """Plain English for one input, using the transaction's own values where it helps."""
    if feature == "f_txns_1h":
        n = int(row["txns_prev_1h"])
        return f"{n} other transaction{'' if n == 1 else 's'} in the hour before"
    if feature == "f_log_amount_to_avg":
        return f"Amount is {row['amount_to_avg']:.1f}x the customer's average"
    if feature == "f_drain":
        return f"Takes {row['drain_ratio']:.0%} of the account balance"
    return {
        "f_unknown_device": "Device never seen on this customer's account",
        "f_high_risk_merchant": "Merchant in the high-risk tier",
        "f_foreign_high_risk": "Foreign high-risk merchant",
        "f_new_merchant": "First payment to this merchant",
        "f_new_payee": "First transfer to this payee",
        "f_night": "Made at night",
        "f_senior": "Customer aged 65 or over (a group often targeted by scams)",
    }[feature]


def reason_codes(contributions: pd.DataFrame, raw: pd.DataFrame, top: int = TOP_REASONS) -> pd.DataFrame:
    """The `top` largest POSITIVE contributions per transaction, as text. Inputs that lowered the
    score are never given as reasons for an alert, and neither are inputs in NOT_A_REASON: a reason
    must be actionable, something an investigator can check or explain to the customer."""
    rows = []
    for idx, contrib in contributions.drop(columns=list(NOT_A_REASON), errors="ignore").iterrows():
        positive = contrib[contrib > 0].sort_values(ascending=False).head(top)
        texts = [reason_text(feature, raw.loc[idx]) for feature in positive.index]
        texts += [""] * (top - len(texts))
        rows.append({**{f"reason_{i + 1}": t for i, t in enumerate(texts)},
                     "top_feature": positive.index[0] if len(positive) else "(no actionable reason)"})
    return pd.DataFrame(rows, index=contributions.index)


# ---------------------------------------------------------------- main
def main():
    population = model_population(feature_table())
    train = population[population["sample"].eq("TRAIN")]
    validation = population[population["sample"].eq("VALIDATION")].copy()
    features = prepare(validation).astype(float)

    # champion: logistic
    coefficients = fit(population)
    baseline = prepare(train).astype(float).mean()
    log_contrib = logistic_contributions(features, coefficients, baseline)
    log_base = coefficients["Intercept"] + float((coefficients[FEATURES] * baseline[FEATURES]).sum())
    log_odds = coefficients["Intercept"] + features[FEATURES].to_numpy() @ coefficients[FEATURES].to_numpy()
    check_additivity("Logistic", log_base, log_contrib, log_odds)
    validation["p_logistic"] = 1 / (1 + np.exp(-log_odds))

    # challenger: XGBoost (TreeSHAP computed by XGBoost itself)
    booster = fit_xgboost(population)
    dvalid = xgb.DMatrix(prepare(validation))
    shap_values = booster.predict(dvalid, pred_contribs=True)
    xgb_contrib = pd.DataFrame(shap_values[:, :-1], columns=FEATURES, index=validation.index)
    check_additivity("XGBoost", float(shap_values[0, -1]), xgb_contrib, booster.predict(dvalid, output_margin=True))

    # the champion's alert queue: top 11 per day (ties broken by txn_id, as everywhere else)
    days = validation["date_key"].nunique()
    order = np.lexsort((validation["txn_id"].to_numpy(), -validation["p_logistic"].to_numpy()))
    alerts = validation.iloc[order[:ALERTS_PER_DAY * days]].copy()
    alerts["alert_rank"] = np.arange(1, len(alerts) + 1)
    alerts["fraud_score"] = (1000 * alerts["p_logistic"]).round().astype(int)

    champion = reason_codes(log_contrib.loc[alerts.index], alerts)
    challenger = reason_codes(xgb_contrib.loc[alerts.index], alerts, top=1)
    alerts = alerts.join(champion).join(challenger.rename(columns={"reason_1": "xgboost_reason_1",
                                                                   "top_feature": "xgboost_top_feature"}))

    output = alerts[["alert_rank", "txn_id", "date_key", "amount", "fraud_score", "fraud_label",
                     "reason_1", "reason_2", "reason_3", "xgboost_reason_1"]]
    output.to_csv(OUTPUT, index=False)

    # summary
    pd.set_option("display.width", 220, "display.max_colwidth", 60)
    caught = int(alerts["fraud_label"].sum())
    print(f"\nAlert queue: {len(alerts)} alerts ({ALERTS_PER_DAY} per day x {days} days), {caught} confirmed fraud")
    print("\nFirst 10 alerts with their reasons:")
    print(output.head(10).drop(columns=["date_key"]).to_string(index=False))

    print("\nMain reason (champion), confirmed fraud vs false alerts:")
    summary = pd.crosstab(alerts["top_feature"], alerts["fraud_label"].map({1: "fraud", 0: "false_alert"}))
    print(summary.sort_values(summary.columns[-1], ascending=False).to_string())

    agree = (alerts["top_feature"] == alerts["xgboost_top_feature"]).mean()
    print(f"\nChampion and challenger give the same main reason for {agree:.0%} of alerts")
    logger.info("Saved %s", OUTPUT)


if __name__ == "__main__":
    main()
