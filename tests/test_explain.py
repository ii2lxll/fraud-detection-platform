"""
Tests for the reason codes (python/explain.py).

A reason code is only trustworthy if (1) the contributions really add up to the model's score and
(2) only inputs that RAISED the score are ever given as reasons for an alert.
"""
import numpy as np
import pandas as pd
import pytest

import explain as e
from model_reference import FEATURES


def synthetic(n=200, seed=1):
    rng = np.random.default_rng(seed)
    features = pd.DataFrame(rng.random((n, len(FEATURES))), columns=FEATURES)
    coefficients = pd.Series(rng.normal(0, 2, len(FEATURES) + 1), index=["Intercept"] + FEATURES)
    return features, coefficients


def test_logistic_contributions_add_up_to_the_log_odds():
    features, coefficients = synthetic()
    baseline = features.mean()
    contributions = e.logistic_contributions(features, coefficients, baseline)
    base = coefficients["Intercept"] + float((coefficients[FEATURES] * baseline[FEATURES]).sum())
    log_odds = coefficients["Intercept"] + features.to_numpy() @ coefficients[FEATURES].to_numpy()
    assert (base + contributions.sum(axis=1)).to_numpy() == pytest.approx(log_odds, abs=1e-10)


def test_an_input_at_its_average_contributes_nothing():
    features, coefficients = synthetic()
    baseline = features.mean()
    at_average = pd.DataFrame([baseline], columns=FEATURES)
    assert e.logistic_contributions(at_average, coefficients, baseline).abs().max().max() == pytest.approx(0)


def test_only_positive_contributions_become_reasons_largest_first():
    contributions = pd.DataFrame([{f: 0.0 for f in FEATURES}])
    contributions.loc[0, ["f_unknown_device", "f_night", "is_card"]] = [3.0, 0.5, -4.0]
    raw = pd.DataFrame([{"txns_prev_1h": 0, "amount_to_avg": 1.0, "drain_ratio": 0.0}])
    codes = e.reason_codes(contributions, raw).iloc[0]
    assert codes["reason_1"] == "Device never seen on this customer's account"
    assert codes["reason_2"] == "Made at night"
    assert codes["reason_3"] == ""                       # is_card LOWERED the score: never a reason
    assert codes["top_feature"] == "f_unknown_device"


def test_inputs_that_are_not_actionable_are_never_reasons():
    """is_card counts in the score, but 'it was a transfer' is not a reason an investigator can use."""
    contributions = pd.DataFrame([{f: 0.0 for f in FEATURES}])
    contributions.loc[0, ["is_card", "f_night"]] = [5.0, 0.5]        # is_card is the LARGEST contribution
    raw = pd.DataFrame([{"txns_prev_1h": 0, "amount_to_avg": 1.0, "drain_ratio": 0.0}])
    codes = e.reason_codes(contributions, raw).iloc[0]
    assert codes["reason_1"] == "Made at night"
    assert codes["top_feature"] == "f_night"


def test_reasons_use_the_transactions_own_values():
    contributions = pd.DataFrame([{f: 0.0 for f in FEATURES}])
    contributions.loc[0, ["f_txns_1h", "f_log_amount_to_avg", "f_drain"]] = [2.0, 1.5, 1.0]
    raw = pd.DataFrame([{"txns_prev_1h": 4, "amount_to_avg": 7.25, "drain_ratio": 0.9}])
    codes = e.reason_codes(contributions, raw).iloc[0]
    assert codes["reason_1"] == "4 other transactions in the hour before"
    assert codes["reason_2"] == "Amount is 7.2x the customer's average"
    assert codes["reason_3"] == "Takes 90% of the account balance"


def test_one_transaction_is_singular():
    raw = pd.Series({"txns_prev_1h": 1, "amount_to_avg": 1.0, "drain_ratio": 0.0})
    assert e.reason_text("f_txns_1h", raw) == "1 other transaction in the hour before"


def test_every_actionable_input_has_a_reason_text():
    raw = pd.Series({"txns_prev_1h": 1, "amount_to_avg": 2.0, "drain_ratio": 0.5})
    for feature in set(FEATURES) - e.NOT_A_REASON:
        assert e.reason_text(feature, raw)
