"""
Reference implementation of the fraud model: the same logistic regression as sas/05_logistic_model.sas, in Python.

The model
  Population  in-scope (transfers out, card purchases) SUCCESSFUL transactions
  Samples     TRAIN       days 8-40 of the data (the first 7 days are a BURN-IN: history-based features
                          such as "new payee" are meaningless while customers' history is still empty)
              VALIDATION  the next 20 days, at least 30 days before the end (out of time, labels mature)
              RECENT      the last 30 days: scored, but not used to judge the model (labels not mature)
  Method      logistic regression with FIRTH's correction (penalised maximum likelihood). Fraud is rare and
              some features separate it perfectly in training (no genuine payment comes from an unknown
              device), and ordinary maximum likelihood then sends coefficients to infinity. Firth keeps them
              finite. SAS: PROC LOGISTIC ... / FIRTH.

Parallel run: coefficients and validation results must match SAS.

Usage:
    python3 python/model_reference.py
    python3 python/model_reference.py --compare reports/model_coefficients_sas.csv reports/model_results_sas.csv
"""
import argparse
import logging
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from rules_reference import apply_rules, feature_table

logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")
logger = logging.getLogger(__name__)

BURN_IN_DAYS = 7
VALIDATION_FROM, MATURITY_DAYS = 50, 30          # VALIDATION: days_to_data_end from 30 up to (not incl.) 50
BUDGETS = [10, 25, 50]                           # alerts per day to evaluate
OPERATING_POINT = 25                             # the alert volume the bank would run the model at
REPORTS = Path("reports")

FEATURES = ["is_card", "f_new_payee", "f_new_merchant", "f_unknown_device", "f_high_risk_merchant",
            "f_foreign_high_risk", "f_night", "f_log_amount_to_avg", "f_drain", "f_txns_1h", "f_senior"]


# ---------------------------------------------------------------- data
def prepare(table: pd.DataFrame) -> pd.DataFrame:
    """Model inputs. Flags are 0/1 with missing = 0; skewed values are capped and logged (as in SAS)."""
    f = pd.DataFrame(index=table.index)
    f["is_card"] = table["txn_type"].eq("CARD_PURCHASE")
    f["f_new_payee"] = table["new_payee"].eq(1)
    f["f_new_merchant"] = table["new_merchant"].eq(1)
    f["f_unknown_device"] = table["device_known"].eq(0)
    f["f_high_risk_merchant"] = table["merchant_risk_tier"].eq("HIGH")
    f["f_foreign_high_risk"] = table["merchant_risk_tier"].eq("HIGH") & table["merchant_is_foreign"].eq(1)
    f["f_night"] = table["is_night"].eq(1)
    f["f_log_amount_to_avg"] = np.log1p(np.minimum(table["amount_to_avg"].fillna(1), 50))
    f["f_drain"] = np.minimum(table["drain_ratio"].fillna(0), 1)
    f["f_txns_1h"] = np.minimum(table["txns_prev_1h"], 10)
    f["f_senior"] = table["age"].ge(65)
    return f[FEATURES].astype(float)


def assign_sample(table: pd.DataFrame) -> pd.Series:
    d = table["days_to_data_end"]
    sample = np.select([d < MATURITY_DAYS, d < VALIDATION_FROM, table["day_number"] <= BURN_IN_DAYS],
                       ["RECENT", "VALIDATION", "BURN_IN"], default="TRAIN")
    return pd.Series(sample, index=table.index)


def model_population(table: pd.DataFrame) -> pd.DataFrame:
    population = table[table["in_scope"].eq(1) & table["status"].eq("SUCCESS")].copy()
    population["sample"] = assign_sample(population)
    return population


# ---------------------------------------------------------------- Firth logistic regression
def firth_logistic(X: np.ndarray, y: np.ndarray, max_iter: int = 200, tol: float = 1e-10,
                   max_step: float = 5.0, start: np.ndarray | None = None) -> np.ndarray:
    """Maximise  log-likelihood + 0.5 * log|information matrix|  by Newton-Raphson with step halving.
    X must include a column of ones for the intercept. Returns the coefficients.

    max_step limits how far any coefficient moves in one iteration (as R's logistf does). Without it,
    a feature that separates fraud perfectly can make the first step so large that the search lands
    where the information matrix is numerically singular.

    start: starting coefficients (default: the overall fraud rate for the intercept, 0 for the rest)."""
    def weights(eta):
        """p(1-p), computed without rounding to 0 when p is extremely close to 0 or 1."""
        return np.exp(-np.logaddexp(0, eta) - np.logaddexp(0, -eta))

    def penalised_loglik(b):
        eta = X @ b
        w = weights(eta)
        sign, logdet = np.linalg.slogdet(X.T @ (X * w[:, None]))
        return -np.inf if sign <= 0 else float(np.sum(y * eta - np.logaddexp(0, eta)) + 0.5 * logdet)

    if start is None:
        b = np.zeros(X.shape[1])
        b[0] = np.log(y.mean() / (1 - y.mean()))                        # start at the overall fraud rate
    else:
        b = np.asarray(start, dtype=float).copy()
    for _ in range(max_iter):
        eta = X @ b
        p = np.exp(-np.logaddexp(0, -eta))                             # 1 / (1 + exp(-eta)), safely
        w = weights(eta)
        inverse = np.linalg.inv(X.T @ (X * w[:, None]))
        leverage = np.einsum("ij,jk,ik->i", X, inverse, X) * w        # diagonal of the hat matrix
        step = inverse @ (X.T @ (y - p + leverage * (0.5 - p)))       # Firth-modified score
        step *= min(1.0, max_step / np.max(np.abs(step)))
        current, t = penalised_loglik(b), 1.0
        while penalised_loglik(b + t * step) < current:
            t /= 2
            if t < 1e-10:
                raise RuntimeError("Firth logistic regression: line search failed")
        b = b + t * step
        if np.max(np.abs(t * step)) < tol:
            return b
    raise RuntimeError("Firth logistic regression did not converge")


SEPARATING_FEATURE = "f_unknown_device"        # in training, every transaction from an unknown device is fraud


def log_odds_ratio(flag: pd.Series, y: pd.Series) -> float:
    """Firth's estimate for one binary feature on its own: the log odds ratio with 0.5 added to each cell."""
    flag, y = flag.astype(bool), y.astype(bool)
    return float(np.log(((flag & y).sum() + 0.5) / ((flag & ~y).sum() + 0.5))
                 - np.log(((~flag & y).sum() + 0.5) / ((~flag & ~y).sum() + 0.5)))


def starting_values(features: pd.DataFrame, y: pd.Series) -> np.ndarray:
    """Where the search starts: the overall fraud rate for the intercept, 0 for every coefficient except the
    separating feature, which starts at its own Firth estimate. From the usual all-zero start, Newton's first
    step moves that coefficient by hundreds, and PROC LOGISTIC then finds the information matrix singular and
    sets the coefficient to 0. SAS gets the same starting values through INEST=, so both follow the same path."""
    start = pd.Series(0.0, index=["Intercept"] + FEATURES)
    start["Intercept"] = np.log(y.mean() / (1 - y.mean()))
    start[SEPARATING_FEATURE] = log_odds_ratio(features[SEPARATING_FEATURE], y)
    return start.to_numpy()


def fit(population: pd.DataFrame) -> pd.Series:
    train = population[population["sample"].eq("TRAIN")]
    features, y = prepare(train), train["fraud_label"]
    X = np.column_stack([np.ones(len(train)), features.to_numpy()])
    b = firth_logistic(X, y.to_numpy(float), start=starting_values(features, y))
    return pd.Series(b, index=["Intercept"] + FEATURES)


def score(population: pd.DataFrame, coefficients: pd.Series) -> pd.Series:
    eta = coefficients["Intercept"] + prepare(population).to_numpy() @ coefficients[FEATURES].to_numpy()
    return pd.Series(1 / (1 + np.exp(-eta)), index=population.index)


# ---------------------------------------------------------------- evaluation
def auc(y: np.ndarray, p: np.ndarray) -> float:
    """Area under the ROC curve from ranks (ties get their average rank), exactly as with PROC RANK in SAS."""
    ranks = pd.Series(p).rank(method="average").to_numpy()
    positives = y.sum()
    negatives = len(y) - positives
    return float((ranks[y == 1].sum() - positives * (positives + 1) / 2) / (positives * negatives))


def metrics(name: str, alerted: pd.Series, validation: pd.DataFrame) -> dict:
    fraud = validation["fraud_label"].eq(1)
    days = validation["date_key"].nunique()
    alerts, caught = int(alerted.sum()), int((alerted & fraud).sum())
    return {"approach": name, "alerts": alerts, "alerts_per_day": alerts / days, "fraud_caught": caught,
            "precision": caught / alerts, "recall": caught / fraud.sum(),
            "value_detection": validation.loc[alerted & fraud, "amount"].sum() / validation.loc[fraud, "amount"].sum()}


def top_k(validation: pd.DataFrame, k: int) -> pd.Series:
    """The k highest scores become alerts (ties broken by txn_id, as in SAS)."""
    order = validation.sort_values(["p_fraud", "txn_id"], ascending=[False, True]).index
    return pd.Series(validation.index.isin(order[:k]), index=validation.index)


def evaluate(population: pd.DataFrame) -> pd.DataFrame:
    validation = population[population["sample"].eq("VALIDATION")]
    days = validation["date_key"].nunique()
    rules = apply_rules(validation)["any_rule"]
    rows = [metrics("rules (any_rule)", rules, validation),
            metrics("model at rules volume", top_k(validation, int(rules.sum())), validation)]
    rows += [metrics(f"model at {n} alerts/day", top_k(validation, n * days), validation) for n in BUDGETS]
    return pd.DataFrame(rows)


def run(table: pd.DataFrame):
    population = model_population(table)
    coefficients = fit(population)
    population["p_fraud"] = score(population, coefficients)
    validation = population[population["sample"].eq("VALIDATION")]
    results = evaluate(population)
    validation_auc = auc(validation["fraud_label"].to_numpy(), validation["p_fraud"].to_numpy())
    return population, coefficients, results, validation_auc


# ---------------------------------------------------------------- parallel run
def compare(coefficients: pd.Series, results: pd.DataFrame, validation_auc: float,
            sas_coefficients: pd.DataFrame, sas_results: pd.DataFrame) -> pd.DataFrame:
    sas_coefficients = sas_coefficients.rename(columns=str.lower)
    sas_results = sas_results.rename(columns=str.lower)
    sas_b = sas_coefficients.set_index("variable")["estimate"]
    sas_b.index = sas_b.index.map(lambda v: "Intercept" if v.lower() == "intercept" else v.lower())
    rows = [{"item": f"coefficient {name}", "python": value, "sas": sas_b.get(name, np.nan),
             "result": "MATCH" if np.isclose(value, sas_b.get(name, np.nan), rtol=1e-3, atol=1e-3) else "DIFFERENT"}
            for name, value in coefficients.items()]
    sas_auc = float(sas_results.loc[sas_results["approach"].eq("validation AUC"), "value"].iloc[0])
    rows.append({"item": "validation AUC", "python": validation_auc, "sas": sas_auc,
                 "result": "MATCH" if abs(validation_auc - sas_auc) < 1e-4 else "DIFFERENT"})
    sas_caught = sas_results.set_index("approach")["fraud_caught"]
    for r in results.itertuples(index=False):
        sas_value = sas_caught.get(r.approach, np.nan)
        result = "MATCH" if r.fraud_caught == sas_value else "CLOSE" if abs(r.fraud_caught - sas_value) <= 1 else "DIFFERENT"
        rows.append({"item": f"fraud caught: {r.approach}", "python": r.fraud_caught, "sas": sas_value, "result": result})
    return pd.DataFrame(rows)


def main():
    parser = argparse.ArgumentParser(description="Fraud model (Python reference)")
    parser.add_argument("--compare", nargs=2, type=Path, metavar=("COEFFICIENTS_CSV", "RESULTS_CSV"),
                        help="the two CSV files exported by sas/05_logistic_model.sas")
    args = parser.parse_args()

    population, coefficients, results, validation_auc = run(feature_table())
    pd.set_option("display.width", 200)

    if args.compare:
        comparison = compare(coefficients, results, validation_auc, pd.read_csv(args.compare[0]),
                             pd.read_csv(args.compare[1]))
        print(comparison.to_string(index=False))
        different = int(comparison["result"].eq("DIFFERENT").sum())
        if different:
            logger.error("%s of %s items DIFFER between SAS and Python", different, len(comparison))
            sys.exit(1)
        logger.info("Parallel run passed: coefficients, AUC and results match between SAS and Python")
        return

    counts = population.groupby("sample").agg(transactions=("txn_id", "size"), fraud=("fraud_label", "sum"))
    print(counts.to_string(), "\n")
    print(coefficients.round(4).to_string(), "\n")
    print(f"Validation AUC: {validation_auc:.4f}\n")
    print(results.round(3).to_string(index=False))


if __name__ == "__main__":
    main()
