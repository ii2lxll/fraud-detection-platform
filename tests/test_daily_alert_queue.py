"""
Tests for the daily alert queue (python/daily_alert_queue.py).

The queue is what investigators act on, so: the right number of alerts, highest risk first,
reasons attached, no fraud label, and the approved model loaded exactly as SAS wrote it.
"""
import numpy as np
import pandas as pd
import pytest

import daily_alert_queue as q
from model_reference import FEATURES


def transactions(n=40, seed=3):
    """A day of in-scope transactions with every raw column the model needs."""
    rng = np.random.default_rng(seed)
    return pd.DataFrame({
        "txn_id": [f"TXN{i:09d}" for i in range(n)],
        "txn_timestamp": pd.Timestamp("2026-08-15") + pd.to_timedelta(rng.integers(0, 86400, n), unit="s"),
        "customer_key": rng.integers(1, 50, n), "account_key": rng.integers(1, 80, n),
        "txn_type": rng.choice(["TRANSFER_OUT", "CARD_PURCHASE"], n), "amount": rng.gamma(2, 300, n).round(2),
        "new_payee": rng.integers(0, 2, n), "new_merchant": rng.integers(0, 2, n),
        "device_known": rng.choice([0, 1], n, p=[0.1, 0.9]),
        "merchant_risk_tier": rng.choice(["LOW", "MEDIUM", "HIGH"], n), "merchant_is_foreign": rng.integers(0, 2, n),
        "is_night": rng.integers(0, 2, n), "amount_to_avg": rng.gamma(2, 1, n), "drain_ratio": rng.random(n),
        "txns_prev_1h": rng.integers(0, 4, n), "age": rng.integers(20, 85, n),
        "fraud_label": rng.integers(0, 2, n),
    })


def coefficients():
    values = {"Intercept": -8.0, "is_card": -2.0, "f_new_payee": 0.5, "f_new_merchant": 1.0, "f_unknown_device": 6.0,
              "f_high_risk_merchant": 2.5, "f_foreign_high_risk": 1.0, "f_night": 0.2, "f_log_amount_to_avg": 1.5,
              "f_drain": 1.0, "f_txns_1h": 1.2, "f_senior": 0.4}
    return pd.Series(values)[["Intercept"] + FEATURES]


def test_queue_has_the_requested_number_of_alerts_highest_score_first():
    day = transactions()
    queue = q.build_queue(day, coefficients(), pd.Series(0.0, index=FEATURES), alerts_per_day=11)
    assert len(queue) == 11
    assert queue["alert_rank"].tolist() == list(range(1, 12))
    assert queue["fraud_score"].is_monotonic_decreasing


def test_every_alert_has_a_reason_and_no_fraud_label():
    queue = q.build_queue(transactions(), coefficients(), pd.Series(0.0, index=FEATURES), alerts_per_day=11)
    assert (queue["reason_1"] != "").all()
    assert "fraud_label" not in queue.columns          # the bank does not know the answer yet


def test_ties_are_broken_by_txn_id():
    day = transactions(n=5)
    for column in ["new_payee", "new_merchant", "device_known", "merchant_is_foreign", "is_night", "txns_prev_1h"]:
        day[column] = 0
    day["txn_type"], day["merchant_risk_tier"], day["amount_to_avg"], day["drain_ratio"], day["age"] = \
        "TRANSFER_OUT", "LOW", 1.0, 0.1, 40                                   # all five score exactly the same
    day = day.iloc[::-1]                                                    # and arrive in reverse order
    queue = q.build_queue(day, coefficients(), pd.Series(0.0, index=FEATURES), alerts_per_day=3)
    assert queue["txn_id"].tolist() == ["TXN000000000", "TXN000000001", "TXN000000002"]


def test_champion_is_loaded_exactly_as_sas_wrote_it(tmp_path):
    path = tmp_path / "model_coefficients_sas.csv"
    expected = coefficients()
    pd.DataFrame({"Variable": ["Intercept"] + FEATURES, "Estimate": expected.to_numpy()}).to_csv(path, index=False)
    assert q.load_champion(path).to_numpy() == pytest.approx(expected.to_numpy())


def test_a_champion_file_with_a_missing_input_is_refused(tmp_path):
    path = tmp_path / "model_coefficients_sas.csv"
    pd.DataFrame({"Variable": ["Intercept", "is_card"], "Estimate": [-8.0, -2.0]}).to_csv(path, index=False)
    with pytest.raises(ValueError, match="no coefficient"):
        q.load_champion(path)


def test_a_stale_champion_stops_the_queue():
    champion = coefficients()
    with pytest.raises(SystemExit):
        q.check_champion_is_current(champion, champion + 0.5)
