# 0005: The logistic model stays champion, XGBoost is the challenger, and the queue runs at 11 alerts per day

**Status:** Accepted · **Date:** 2026-12-02

## Context
Phase 5 produced three candidate models, all trained on the same samples and inputs and judged out of time on the same 20 validation days (108 confirmed frauds, 72,715 transactions):

| Model | Validation AUC | Frauds caught at 25 alerts/day |
|---|---|---|
| Logistic regression with Firth's correction (SAS, verified against Python) | 0.986 | 87 |
| Decision tree (SAS, `06_tree_model.sas`) | 0.942 | 78 |
| XGBoost (Python, `xgboost_benchmark.py`) | 0.995 | 91 |

The decision tree overfits (training AUC 0.992) and gives only 13 distinct scores, so it cannot rank alerts: rejected.

Two questions remained, answered by `python/model_selection.py`:

1. **Is XGBoost's lead real?** A bootstrap over the validation days (1,000 resamples of whole days) gives XGBoost minus logistic at 25 alerts/day: mean +4.7 frauds, 95% interval 0 to +11. XGBoost catches more in 95.6% of resamples, logistic in 1.7%. At 10 and 50 alerts/day the interval includes negative values. The lead is consistent but small, and 108 frauds are too few to confirm it firmly.
2. **How many alerts per day?** Assuming $25 per alert investigated and the full amount saved for each fraud caught (business case, section 8), net benefit (fraud value caught minus investigation cost) peaks at 11 alerts per day for the logistic model ($12,743 per day) and 10 for XGBoost ($12,800 per day). At the previous operating point of 25 alerts per day it is lower for both ($12,529 and $12,521). In money the two models differ by 0.4%: XGBoost's extra catches are low-value frauds.

## Decision
- **Champion: the logistic model.** It earns the same net benefit, every coefficient can be shown to model risk and auditors, and it runs in SAS with an exact Python parallel run.
- **Challenger: XGBoost.** It is scored alongside the champion and reconsidered when (a) it has per-alert reason codes (SHAP, Phase 6) and (b) more labelled fraud confirms its lead.
- **Operating point: 11 alerts per day** instead of 25. At 11 alerts per day the logistic model passes every business target on validation: 83 of 108 frauds caught (76.9% recall), 37.7% precision, 93.5% of fraud value, 1.7 false alerts per fraud caught.

## Consequences
- The investigation team needs 14 fewer reviews per day for $214 more net benefit per day, and has spare capacity (about 39 alerts per day) for cases models find hardest, such as scams on the customer's own device.
- The best volume depends on the cost assumption: a cheaper review moves it up, a dearer one down. It must be recalculated if the cost per alert or the fraud mix changes.
- The evaluation tables keep 10, 25 and 50 alerts per day as fixed reference budgets, so results stay comparable across models. The daily alert queue (Phase 7) uses 11.
- Choosing the simpler model gives up a small, unconfirmed gain in frauds caught in exchange for explainability. This is revisited, not final.
