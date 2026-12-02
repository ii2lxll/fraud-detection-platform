# Project Roadmap: Fraud Detection & Risk Analytics Platform

End-to-end platform following the real data lifecycle: source systems → ingestion → data quality → warehouse → analytics → AI → operations → delivery.

Status key: ☐ not started · ◐ in progress · ☑ done

---

## Phase 1: Foundations
- ☑ Repository, folder structure, virtual environment, `.gitignore`
- ☑ Central configuration file (`config/config.yaml`)
- ☑ Structured logging (no `print` in pipeline code)
- ☑ Automated tests with `pytest`
- ☐ Code formatting and linting with Ruff + pre-commit hooks
- ☑ CI with GitHub Actions (all tests, including the database tests, run on every push)
- ☐ GitHub Projects board with issues per task

## Phase 2: Synthetic Source Systems (Faker)
- ☑ Customers (core banking snapshot)
- ☑ Accounts and cards
- ☑ Merchants
- ☑ Devices and login events (JSON Lines)
- ☑ Daily transactions with realistic behaviour
- ☑ Fraud patterns: account takeover, scams (APP), card-not-present, money mules
- ☑ Fraud reports with realistic delay, unreported fraud and false claims
- ☑ Deliberately injected data quality issues, schema drift, late and incomplete files
- ☑ Daily delivery manifests (row counts + checksums)
- ☑ Ground-truth answer key (kept separate, never used for training)

## Phase 3: Ingestion & Data Quality
- ☑ PostgreSQL in Docker
- ☑ Ingestion pipeline with manifest validation and load log
- ◐ Data contracts: validation rules built in SQL (types, formats, keys, ranges); formal Pandera contracts later
- ☑ Data quality findings (removed / repaired / flagged / rejected) and automated report: 100% recall, 0 false positives, all repairs verified
- ☐ **AI data quality monitoring:** anomaly detection on daily delivery metrics

## Phase 4: Data Warehouse
- ☑ Layers: `raw` → `staging` → `mart`, each rebuilt in one transaction
- ☑ Star schema: 3 facts (transactions, logins, fraud claims) + 4 dimensions; fraud labels from the bank's own claims; no PII
- ☑ Data dictionary generated from the database (test fails if any column is undocumented)
- ☑ Architecture Decision Records (5 so far)
- ☑ SAS-ready CSV export with manifest

## Phase 5: Analytics & Modelling (SAS core) ☑
- ☑ SAS import (explicit DATA steps + manifest check) and exploratory data analysis
- ☑ Feature engineering in SAS: 18 point-in-time features (velocity, behaviour deviation, device/payee novelty, balance drain, login signals), validated by a parallel run against Python (all 18 match)
- ☑ Rules-based baseline: 6 rules measured on mature labels, SAS and Python identical
- ☑ SAS models: logistic regression with Firth's correction ☑ (out-of-time AUC 0.986; catches 80.6% of fraud at 25 alerts/day vs 71.3% for the rules at the same volume; SAS = Python); decision tree challenger ☑ (AUC 0.942, 78 vs 87 frauds at 25 alerts/day: rejected)
- ☑ Python benchmark: XGBoost (validation AUC 0.995 vs 0.986; 91 vs 87 frauds at 25 alerts/day, and 87 frauds at only 10 alerts/day; train-to-validation AUC drop only 0.004)
- ☑ Time-based validation (no leakage) and model selection: bootstrap over validation days (XGBoost catches more in 95.6% of resamples, 95% interval 0 to +11 frauds: consistent but not confirmed) and cost-based alert volume ($25 per alert: net benefit peaks at 11 alerts/day, $214/day more than at 25)
- ☑ Decision ([ADR 0005](adr/0005-champion-model-and-alert-volume.md)): logistic model stays champion, XGBoost is the challenger, the alert queue runs at 11 alerts per day

## Phase 6: Advanced AI
- ☑ **Explainable AI (SHAP):** per-transaction reason codes for the champion (exact linear SHAP) and the challenger (XGBoost TreeSHAP), checked to add up to every score; top 3 actionable reasons per alert in plain English. Finding: unknown device is 46 of 46 fraud, while high-risk merchants cause 64% of false alerts
- ☐ **Graph analytics (NetworkX):** mule network detection
- ☐ **Unsupervised anomaly detection (Isolation Forest):** unknown fraud patterns
- ☐ **LLM alert summaries (local model via Ollama):** plain-English case notes for investigators; the LLM explains, it never decides

## Phase 7: Operations
- ◐ Orchestration: one-command simulation runner done; Prefect for the daily pipeline later
- ☑ Batch scoring and daily prioritised alert queue: the approved SAS champion scores each day (after a check that it still matches the data), top 11 alerts per day with reasons, one CSV per day; no fraud label in the queue
- ☐ Score floor for quiet days: skip alerts whose expected loss (probability x amount) is below the $25 review cost
- ☐ Monitoring: performance tracking and PSI drift
- ☐ Automated weekly monitoring report
- ☐ Champion / challenger model comparison

## Phase 8: Delivery
- ☑ Streamlit investigator app (alert queue + explanations), [live on Streamlit Community Cloud](https://fraud-detection-platform-nwsc3phnsff8cnfdmrzxdt.streamlit.app/)
- ☐ Tableau Public dashboard (executive + analyst views)
- ☐ Business impact report ($ fraud prevented, analyst hours saved)
- ☑ [Model card](model_card.md)
- ☑ README with architecture diagram, key results and screenshots
