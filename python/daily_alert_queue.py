"""
Phase 7: the daily alert queue. What the investigation team opens every morning.

The bank's routine
  1. Load the APPROVED champion: the logistic model estimated in SAS (reports/model_coefficients_sas.csv,
     ADR 0005). The SAS model is the production model; Python only runs it.
  2. Safety check: refit the model in Python on the current data. If the SAS coefficients no longer match,
     the data changed after the model was estimated, and the queue is NOT produced (rerun 05 in SAS first).
  3. Score every in-scope transaction of the chosen day, take that day's 11 highest scores (ADR 0005),
     and give each alert its reasons (python/explain.py).
  4. Write reports/alert_queue/alert_queue_YYYY-MM-DD.csv.

The queue never contains the fraud label: on the morning after, the bank does not know the answer yet.

Usage:
    python3 python/daily_alert_queue.py                     # the most recent day in the data
    python3 python/daily_alert_queue.py --date 2026-08-15   # a chosen day
    python3 python/daily_alert_queue.py --last-days 7       # one queue for each of the last 7 days
"""
import argparse
import logging
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from explain import ALERTS_PER_DAY, logistic_contributions, reason_codes
from model_reference import FEATURES, REPORTS, fit, model_population, prepare
from rules_reference import feature_table

logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")
logger = logging.getLogger(__name__)

CHAMPION = REPORTS / "model_coefficients_sas.csv"
QUEUE_DIR = REPORTS / "alert_queue"
QUEUE_COLUMNS = ["alert_rank", "txn_id", "txn_timestamp", "customer_key", "account_key", "txn_type", "amount",
                 "fraud_score", "reason_1", "reason_2", "reason_3"]


def load_champion(path: Path = CHAMPION) -> pd.Series:
    """The approved coefficients, in the same order and naming as the Python model."""
    table = pd.read_csv(path).rename(columns=str.lower)
    names = table["variable"].map(lambda v: "Intercept" if v.lower() == "intercept" else v.lower())
    coefficients = pd.Series(table["estimate"].to_numpy(float), index=names)
    missing = set(["Intercept"] + FEATURES) - set(coefficients.index)
    if missing:
        raise ValueError(f"{path} has no coefficient for: {sorted(missing)}")
    return coefficients[["Intercept"] + FEATURES]


def check_champion_is_current(champion: pd.Series, refitted: pd.Series, tolerance: float = 1e-3) -> None:
    gap = (champion - refitted[champion.index]).abs()
    if (gap > tolerance).any():
        logger.error("The approved model no longer matches the data (largest gap %.4f on %s). "
                     "Rerun sas/05_logistic_model.sas and download its CSV files first.", gap.max(), gap.idxmax())
        sys.exit(1)
    logger.info("Champion check passed: the SAS coefficients match a refit on the current data")


def build_queue(day: pd.DataFrame, coefficients: pd.Series, baseline: pd.Series,
                alerts_per_day: int = ALERTS_PER_DAY) -> pd.DataFrame:
    """Score one day's transactions and return its top alerts with their reasons.
    Highest score first; ties broken by txn_id, as everywhere else in the project."""
    features = prepare(day).astype(float)
    log_odds = coefficients["Intercept"] + features[FEATURES].to_numpy() @ coefficients[FEATURES].to_numpy()
    order = np.lexsort((day["txn_id"].to_numpy(), -log_odds))[:alerts_per_day]
    alerts = day.iloc[order].copy()
    alerts["alert_rank"] = np.arange(1, len(alerts) + 1)
    alerts["fraud_score"] = np.round(1000 / (1 + np.exp(-log_odds[order]))).astype(int)
    contributions = logistic_contributions(features.iloc[order], coefficients, baseline)
    alerts = alerts.join(reason_codes(contributions, alerts))
    return alerts[[c for c in QUEUE_COLUMNS if c in alerts.columns]]


def main():
    parser = argparse.ArgumentParser(description="Daily fraud alert queue")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--date", type=pd.Timestamp, help="the day to score (YYYY-MM-DD); default: the most recent")
    group.add_argument("--last-days", type=int, default=1, help="produce a queue for each of the last N days")
    args = parser.parse_args()

    population = model_population(feature_table())
    population["txn_day"] = population["txn_timestamp"].dt.normalize()

    champion = load_champion()
    check_champion_is_current(champion, fit(population))
    baseline = prepare(population[population["sample"].eq("TRAIN")]).astype(float).mean()

    available = np.sort(population["txn_day"].unique())
    if args.date is not None:
        if args.date not in set(available):
            logger.error("No in-scope transactions on %s. Data covers %s to %s.", args.date.date(),
                         pd.Timestamp(available[0]).date(), pd.Timestamp(available[-1]).date())
            sys.exit(1)
        days = [args.date]
    else:
        days = [pd.Timestamp(d) for d in available[-args.last_days:]]

    QUEUE_DIR.mkdir(parents=True, exist_ok=True)
    pd.set_option("display.width", 220, "display.max_colwidth", 50)
    for day in days:
        transactions = population[population["txn_day"].eq(day)]
        queue = build_queue(transactions, champion, baseline)
        path = QUEUE_DIR / f"alert_queue_{day.date()}.csv"
        queue.to_csv(path, index=False)
        logger.info("%s: %s transactions scored, %s alerts -> %s", day.date(), len(transactions), len(queue), path)

    if len(days) == 1:
        print(f"\nAlert queue for {days[0].date()}:")
        print(queue.drop(columns=["customer_key", "account_key"], errors="ignore").to_string(index=False))


if __name__ == "__main__":
    main()
