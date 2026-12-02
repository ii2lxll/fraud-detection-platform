"""
Tests for the reference fraud model (python/model_reference.py).

Firth logistic regression is checked against results that are known exactly, so we can trust it
as the reference for the SAS parallel run. The SAS program is checked to use the same inputs and settings.
"""
import re

import numpy as np
import pandas as pd
import pytest

import model_reference as m


def ordinary_logistic(X, y, iterations=50):
    """Plain maximum likelihood, for comparison: Newton-Raphson without Firth's penalty."""
    b = np.zeros(X.shape[1])
    for _ in range(iterations):
        p = 1 / (1 + np.exp(-(X @ b)))
        b = b + np.linalg.solve(X.T @ (X * (p * (1 - p))[:, None]), X.T @ (y - p))
    return b


# ---------------------------------------------------------------- Firth's method itself
def test_firth_on_a_2x2_table_equals_adding_half_to_every_cell():
    """A known exact result: with one binary predictor, Firth's estimates are the log odds
    after adding 0.5 to each of the four cells of the table."""
    a, b, c, d = 7, 3, 2, 8            # x=1: 7 fraud, 3 not; x=0: 2 fraud, 8 not
    x = np.array([1] * (a + b) + [0] * (c + d))
    y = np.array([1] * a + [0] * b + [1] * c + [0] * d, dtype=float)
    coef = m.firth_logistic(np.column_stack([np.ones(len(x)), x]), y)
    intercept = np.log((c + 0.5) / (d + 0.5))
    slope = np.log((a + 0.5) / (b + 0.5)) - intercept
    assert coef == pytest.approx([intercept, slope], abs=1e-8)


def test_firth_stays_finite_when_a_feature_separates_perfectly():
    x = np.array([1] * 5 + [0] * 45)
    y = np.array([1] * 5 + [1] * 3 + [0] * 42, dtype=float)      # x=1 is ALWAYS fraud
    coef = m.firth_logistic(np.column_stack([np.ones(len(x)), x]), y)
    expected = np.log(5.5 / 0.5) - np.log(3.5 / 42.5)             # the 2x2 result still holds
    assert np.isfinite(coef).all() and coef[1] == pytest.approx(expected, abs=1e-6)


def test_firth_is_close_to_ordinary_logistic_with_plenty_of_data():
    rng = np.random.default_rng(3)
    X = np.column_stack([np.ones(20_000), rng.normal(size=(20_000, 3))])
    y = (rng.random(20_000) < 1 / (1 + np.exp(-(X @ [-1.0, 0.8, -0.5, 0.3])))).astype(float)
    assert m.firth_logistic(X, y) == pytest.approx(ordinary_logistic(X, y), abs=0.01)


def test_starting_values_do_not_change_the_answer():
    """The start only changes the path, not where the search ends."""
    x = np.array([1] * 5 + [0] * 45)
    y = np.array([1] * 5 + [1] * 3 + [0] * 42, dtype=float)
    X = np.column_stack([np.ones(len(x)), x])
    start = [np.log(3.5 / 42.5), m.log_odds_ratio(pd.Series(x), pd.Series(y))]
    assert m.firth_logistic(X, y, start=start) == pytest.approx(m.firth_logistic(X, y), abs=1e-8)


def test_log_odds_ratio_adds_half_to_every_cell():
    flag = pd.Series([1] * 10 + [0] * 10)
    y = pd.Series([1] * 7 + [0] * 3 + [1] * 2 + [0] * 8)
    assert m.log_odds_ratio(flag, y) == pytest.approx(np.log(7.5 / 3.5) - np.log(2.5 / 8.5))


# ---------------------------------------------------------------- data preparation and samples
def table(**columns):
    base = {"txn_type": ["TRANSFER_OUT"], "new_payee": [1.0], "new_merchant": [np.nan], "device_known": [np.nan],
            "merchant_risk_tier": ["NONE"], "merchant_is_foreign": [0], "is_night": [0], "amount_to_avg": [np.nan],
            "drain_ratio": [np.nan], "txns_prev_1h": [30], "age": [np.nan]}
    base.update({k: [v] for k, v in columns.items()})
    return pd.DataFrame(base)


def test_missing_values_become_neutral_and_extremes_are_capped():
    f = m.prepare(table()).iloc[0]
    assert f["f_unknown_device"] == 0 and f["f_senior"] == 0           # missing is not "unknown" or "65+"
    assert f["f_log_amount_to_avg"] == pytest.approx(np.log(2))       # missing average -> ratio 1
    assert f["f_drain"] == 0 and f["f_txns_1h"] == 10                 # 30 transactions capped at 10
    assert m.prepare(table(amount_to_avg=1000.0)).iloc[0]["f_log_amount_to_avg"] == pytest.approx(np.log(51))


def test_samples_follow_time_and_burn_in():
    t = pd.DataFrame({"days_to_data_end": [89, 82, 50, 49, 30, 29, 0], "day_number": [1, 8, 40, 41, 60, 61, 90]})
    assert list(m.assign_sample(t)) == ["BURN_IN", "TRAIN", "TRAIN", "VALIDATION", "VALIDATION", "RECENT", "RECENT"]


# ---------------------------------------------------------------- evaluation
def test_auc_matches_the_definition():
    rng = np.random.default_rng(5)
    y = (rng.random(300) < 0.2).astype(int)
    p = np.round(rng.random(300), 1)                                   # rounding creates ties
    pairs = [(pi > pj) + 0.5 * (pi == pj) for pi, yi in zip(p, y) if yi for pj, yj in zip(p, y) if not yj]
    assert m.auc(y, p) == pytest.approx(np.mean(pairs))


def test_top_k_breaks_ties_by_txn_id():
    v = pd.DataFrame({"txn_id": ["T3", "T1", "T2"], "p_fraud": [0.5, 0.5, 0.9]})
    assert list(v.loc[m.top_k(v, 2), "txn_id"]) == ["T1", "T2"]


# ---------------------------------------------------------------- SAS uses the same model
def sas_text():
    return re.sub(r"/\*.*?\*/", " ", open("sas/05_logistic_model.sas", encoding="utf-8").read(), flags=re.DOTALL)


def test_sas_uses_the_same_predictors_in_the_same_order():
    predictors = re.search(r"%let\s+predictors\s*=(.*?);", sas_text(), flags=re.DOTALL).group(1).split()
    assert predictors == m.FEATURES


def test_sas_uses_the_same_settings_and_firth():
    text = sas_text()
    for name, value in [("burn_in_days", m.BURN_IN_DAYS), ("validation_from", m.VALIDATION_FROM),
                        ("maturity_days", m.MATURITY_DAYS), ("operating_point", m.OPERATING_POINT)]:
        assert re.search(rf"%let\s+{name}\s*=\s*{value}\s*;", text), f"SAS {name} differs from Python"
    assert re.search(r"/\s*firth\b", text, flags=re.IGNORECASE)
    assert re.search(r"inest\s*=\s*work\.start_values", text, flags=re.IGNORECASE)
    assert re.search(rf"^\s*{m.SEPARATING_FEATURE}\s*=\s*&start_unknown_device", text, flags=re.MULTILINE)


def test_sas_creates_every_predictor():
    for name in m.FEATURES:
        assert re.search(rf"^\s*{name}\s*=", sas_text(), flags=re.MULTILINE), f"SAS never creates {name}"


def test_sas_reports_the_same_approaches():
    names = re.findall(r"%evaluate\(([^,]+),", sas_text())
    expected = ["rules (any_rule)", "model at rules volume"] + [f"model at {n} alerts/day" for n in m.BUDGETS]
    assert [n.strip() for n in names if n.strip() != "approach"] == expected


def test_sas_macro_arguments_contain_no_equals_sign():
    """SAS reads "name = value" in a macro call as a keyword parameter, which broke the first SAS run."""
    for line in re.findall(r"%evaluate\((.*)\)\s*$", sas_text(), flags=re.MULTILINE):
        assert "=" not in line, line


def test_compare_accepts_tiny_differences_and_flags_real_ones():
    coefficients = pd.Series({"Intercept": -5.0, "is_card": 1.2345})
    results = pd.DataFrame({"approach": ["rules (any_rule)", "model at 25 alerts/day"], "fraud_caught": [77, 87]})
    sas_coef = pd.DataFrame({"Variable": ["Intercept", "is_card"], "Estimate": [-5.00001, 1.2345]})
    sas_results = pd.DataFrame({"approach": ["rules (any_rule)", "model at 25 alerts/day", "validation AUC"],
                                "fraud_caught": [77, 86, np.nan], "value": [np.nan, np.nan, 0.98]})
    result = m.compare(coefficients, results, 0.98, sas_coef, sas_results).set_index("item")["result"]
    assert result["coefficient Intercept"] == "MATCH" and result["validation AUC"] == "MATCH"
    assert result["fraud caught: model at 25 alerts/day"] == "CLOSE"
    sas_coef.loc[1, "Estimate"] = 1.5
    assert m.compare(coefficients, results, 0.98, sas_coef, sas_results).set_index("item").loc[
        "coefficient is_card", "result"] == "DIFFERENT"
