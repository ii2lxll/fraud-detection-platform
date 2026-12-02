# Model card: transaction fraud score (champion)

> Northbridge Bank is fictional and all data is synthetic. This card follows the structure banks use for model documentation: what the model is for, how it was built and validated, where it is weak, and how it is watched.

| | |
|---|---|
| **Model** | Transaction fraud score, version 1 |
| **Type** | Logistic regression with Firth's correction (penalised maximum likelihood) |
| **Platform** | SAS (`sas/05_logistic_model.sas`, PROC LOGISTIC / FIRTH); independent Python reference (`python/model_reference.py`) |
| **Status** | Champion, approved in [ADR 0005](adr/0005-champion-model-and-alert-volume.md) on 2026-12-02 |
| **Challenger** | XGBoost (`python/xgboost_benchmark.py`), scored alongside, not used for decisions |
| **Owner** | Abdullah Khaled Hasan Barabaa |

## 1. Intended use
- **What it does:** gives every successful outgoing transfer and card purchase a fraud score from 0 to 1000.
- **How the score is used:** each morning the 11 highest-scoring transactions of the previous day go to the investigation team, each with its top three reasons (`python/daily_alert_queue.py`).
- **It supports people, it does not decide:** the model never blocks a payment or contacts a customer. An investigator reviews every alert.

**Out of scope:** real-time blocking, credit or account decisions, other transaction types (deposits, ATM withdrawals), and any real customer data.

## 2. Data
- **Source:** the project's own simulator, delivered through the full pipeline (raw → staging → mart) and exported to SAS ([ADR 0004](adr/0004-export-csv-to-sas.md)).
- **Population:** successful `TRANSFER_OUT` and `CARD_PURCHASE` transactions.
- **Labels:** confirmed fraud as known to the bank from customer claims and investigations ([ADR 0003](adr/0003-fraud-labels-from-bank-reports.md)). Every label is correct, but only about 58% of successful fraud payments are ever labelled, so some "genuine" transactions are unreported fraud.
- **Samples (time-based, never random):**

| Sample | Period | Transactions | Confirmed fraud | Use |
|---|---|---|---|---|
| Burn-in | days 1–7 | | | left out: customer history is still empty |
| Train | days 8–40 | 116,459 | 133 | fit the model |
| Validation | the next 20 days | 72,715 | 108 | judge the model (out of time, mature labels) |
| Recent | the last 30 days | | | scored only: labels not mature yet |

## 3. Inputs and coefficients
All inputs use only information available at the moment of the transaction (point-in-time), and were built and verified identically in SAS and Python.

| Input | Meaning | Coefficient |
|---|---|---|
| `f_unknown_device` | device never seen on the customer's account | +11.05 |
| `f_high_risk_merchant` | merchant in the high-risk tier | +5.71 |
| `f_new_merchant` | first card payment to this merchant | +3.34 |
| `f_foreign_high_risk` | foreign merchant in the high-risk tier | +2.14 |
| `f_txns_1h` | other transactions in the previous hour (capped at 10) | +2.04 |
| `f_log_amount_to_avg` | log of amount ÷ customer's average debit (capped at 50×) | +1.94 |
| `f_drain` | share of the balance the payment takes (capped at 1) | +1.09 |
| `f_senior` | customer aged 65 or over | +0.46 |
| `f_new_payee` | first transfer to this payee | +0.15 |
| `f_night` | made at night | +0.04 |
| `is_card` | card purchase (rather than a transfer) | −5.53 |
| Intercept | | −11.18 |

**Why Firth's correction:** in training, every transaction from an unknown device is fraud (46 of 46). Ordinary maximum likelihood would push that coefficient towards infinity; Firth's penalty keeps it finite and stable.

## 4. Performance (validation period, out of time)

| Measure | Result | Business target |
|---|---|---|
| AUC | 0.986 | |
| Fraud caught at 11 alerts/day (recall) | 83 of 108 (76.9%) | ≥ 70% ✓ |
| Fraud value caught | 93.5% | ≥ 80% ✓ |
| Alert precision | 37.7% | ≥ 10% ✓ |
| False alerts per fraud caught | 1.7 | ≤ 10 ✓ |
| Alerts per day | 11 | ≤ 50 ✓ |

**Compared with the alternatives (validation, frauds caught):**

| Approach | At the rules' own volume | At 25 alerts/day | AUC |
|---|---|---|---|
| Current rules (6 rules) | 77 | | |
| **This model** | **87** | **87** | **0.986** |
| Decision tree (rejected: overfits, only 13 distinct scores) | | 78 | 0.942 |
| XGBoost (challenger) | | 91 | 0.995 |

A bootstrap over the validation days could not confirm XGBoost's lead (95% interval 0 to +11 frauds), and both models earn the same net benefit. **Why 11 alerts per day:** at $25 per review, net benefit (fraud value caught minus review cost) peaks at 11 ([ADR 0005](adr/0005-champion-model-and-alert-volume.md)).

## 5. Explainability
Every alert carries its three largest reasons, computed as exact SHAP values (coefficient × (value − training average)). The script checks that they add up to the score for every transaction (`python/explain.py`). Only actionable inputs are given as reasons: `is_card` counts in the score but is never shown.

## 6. Validation performed
- **Parallel run:** SAS and Python agree on all 18 features, all 6 rules, all 12 coefficients, the AUC and every fraud count.
- **Out-of-time evaluation** on 20 later days, with labels at least 30 days old.
- **158 automated tests**, run by GitHub Actions on every push.
- **Champion check:** the daily queue refuses to run if the SAS coefficients no longer match a refit on the current data.

## 7. Known limitations and risks
- **False alerts concentrate on high-risk merchants:** they are the main reason for 64% of false alerts on validation. This is the first place to improve, for example with merchant-category history.
- **Scams on the customer's own device** (authorised push payment fraud) are hard to detect: no device or login signal is unusual.
- **Small numbers:** 133 training and 108 validation frauds. Results carry real uncertainty.
- **Under-labelled fraud:** unreported fraud is treated as genuine, so measured recall is an estimate on known fraud only.
- **Quiet days:** a fixed 11 alerts per day can include alerts whose expected loss is below the review cost. A score floor is on the roadmap.
- **Score saturation:** the clearest account takeovers all score 1000, so they cannot be ranked against each other.
- **Fairness:** `f_senior` uses the customer's age. Its weight is small, and older customers are a known scam target, but age is a protected characteristic in many places. Before real use, the model should be tested with and without it, and the decision documented.
- **Synthetic data:** real fraud is more varied and changes over time.

## 8. Monitoring and review
- **Daily:** champion check before scoring; the queue is produced only if it passes.
- **Monthly, once labels mature:** recall, precision and value caught at 11 alerts per day, against the targets above.
- **Drift:** population stability index (PSI) on each input and on the score (Phase 7, planned).
- **Retrain or review when:** recall falls below 70%, PSI on the score exceeds 0.25, the fraud mix changes, or the review cost changes (which moves the best alert volume).
- **Challenger:** XGBoost keeps being scored; it is reconsidered when more labelled fraud confirms its lead.
