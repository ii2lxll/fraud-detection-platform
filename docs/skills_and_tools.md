# Skills, tools and terminology used in this project

A summary of what this project uses and demonstrates, with a pointer to where each part can be seen. All data is synthetic.

## Software and tools

### Analytics and modelling
| Tool | Used for | Where |
|---|---|---|
| **SAS OnDemand for Academics** | DATA step, PROC SQL, PROC LOGISTIC (FIRTH), PROC HPSPLIT, PROC FREQ, PROC RANK, PROC EXPORT, macros | [`sas/`](../sas) |
| **Python** (pandas, NumPy) | Reference versions of every SAS step, model evaluation | [`python/`](../python) |
| **Faker** | Simulated bank: customers, accounts, transactions, logins, fraud | [`python/`](../python) |
| **XGBoost** | Challenger model, TreeSHAP values | [`python/xgboost_benchmark.py`](../python/xgboost_benchmark.py) |
| **SHAP** (explainable AI) | Reason codes for every alert | [`python/explain.py`](../python/explain.py) |

### Data engineering
| Tool | Used for | Where |
|---|---|---|
| **PostgreSQL 16** | Raw, staging and mart layers | [`sql/`](../sql) |
| **SQL** | Cleaning, validation and the star schema | [`sql/staging/`](../sql/staging), [`sql/mart/`](../sql/mart) |
| **SQLAlchemy + psycopg** | Connecting Python to the database | [`python/db.py`](../python/db.py) |
| **Docker / Docker Compose** | Running PostgreSQL locally | [`docker-compose.yml`](../docker-compose.yml) |

### App and delivery
| Tool | Used for | Where |
|---|---|---|
| **Streamlit** | Investigator app: alert queue and model results | [`app/streamlit_app.py`](../app/streamlit_app.py) |
| **Streamlit Community Cloud** | Hosting the [live app](https://fraud-detection-platform-nwsc3phnsff8cnfdmrzxdt.streamlit.app/) | |

### Engineering and DevOps
| Tool | Used for |
|---|---|
| **Git and GitHub** | Version control and publishing |
| **GitHub Actions** | Continuous integration: 158 tests on every push, with a throwaway PostgreSQL |
| **pytest** | Automated tests, including database integration tests |
| **Mermaid** | Architecture diagram in the README |
| **YAML** | One configuration file for all settings |
| **Markdown** | All documentation |

## Skills

### Data engineering
- Building an end-to-end data pipeline: source systems → landing zone → raw → staging → mart
- File validation with manifests and SHA-256 checksums
- Idempotent and atomic data loading
- Automatic detection of schema drift
- Data quality: detecting, repairing, flagging and rejecting bad records (14,185 of 14,185 planted problems found, 0 false positives)
- Star schema design: fact and dimension tables
- Synthetic data generation and fraud simulation

### Analytics and modelling
- Feature engineering with point-in-time features (no future information)
- A rules-based fraud baseline
- Logistic regression, decision trees and gradient boosting (XGBoost)
- Out-of-time validation, avoiding data leakage
- Parallel run: SAS and Python results verified identical
- Champion/challenger model comparison
- Bootstrap significance testing
- Cost-based threshold selection (net benefit)

### Explainability and business
- Reason codes and explainable AI
- Turning model results into business decisions ([ADR 0005](adr/0005-champion-model-and-alert-volume.md))
- Building a daily investigator alert queue and app

### Engineering practice
- Automated testing and continuous integration
- Configuration management, with secrets kept out of the code
- Structured logging
- Reproducibility (fixed random seed)
- Documentation: [business case](business_case.md), [model card](model_card.md), [data dictionary](data_dictionary.md), [architecture decision records](adr/README.md)

## Terminology

### Fraud domain
| Term | Meaning in this project |
|---|---|
| Account takeover (ATO) | A criminal uses the customer's account from a device the bank has never seen |
| Authorised push payment (APP) scam | The customer is tricked into sending money from their own device |
| Card-not-present (CNP) fraud | Stolen card details used online, often after a small test charge |
| Money mule | An account used to receive and quickly move stolen money |
| Fraud label | A transaction the bank has confirmed as fraud |
| Label delay | Fraud is confirmed days or weeks after it happens |
| Alert queue | The daily list of transactions sent to investigators |
| False alert | An alert that turns out to be a genuine transaction |

### Data
| Term | Meaning in this project |
|---|---|
| Raw / staging / mart | Data as delivered → cleaned and typed → modelled for analysis |
| Lineage | Every row records which file and load it came from |
| Audit trail | A log of every file loaded and every schema change |
| Manifest | A file listing each delivery's files, row counts and checksums |
| Checksum (SHA-256) | A fingerprint that proves a file arrived complete and unchanged |
| Schema drift | A source system renames or adds columns without warning |
| Idempotent | Running the same load twice never duplicates data |
| Atomic | A load either completes fully or leaves nothing behind |
| Ground truth / answer key | The true answers, kept apart and used only to measure results |
| Data dictionary | A description of every table and column |

### Modelling
| Term | Meaning in this project |
|---|---|
| Champion / challenger | The model in use, and the models competing to replace it |
| Firth's correction | A penalty that keeps a logistic model stable under perfect separation |
| AUC | How well a model ranks fraud above genuine transactions (1.0 is perfect) |
| Recall / precision | Share of fraud caught / share of alerts that are fraud |
| Fraud value caught | Share of fraud money in the alerts |
| Operating point | The number of alerts per day the bank reviews (11) |
| Out-of-time validation | Judging a model on later days it never saw |
| Burn-in period | The first days, left out because customer history is still empty |
| Overfitting | Learning patterns that exist only in the training data |
| Bootstrap / 95% confidence interval | Resampling to test whether a difference is real or luck |
| Net benefit | Fraud value caught minus the cost of reviewing alerts |
| SHAP values / TreeSHAP | Each input's exact contribution to a score |

### Governance
| Term | Meaning in this project |
|---|---|
| Model card | A model's purpose, data, performance, limitations and monitoring |
| Architecture decision record (ADR) | A short record of a key decision and why it was made |
| Model risk | The risk of losses or harm from a wrong or misused model |
| Fairness | Checking that a model treats protected groups fairly (e.g. age) |
| Monitoring / PSI | Tracking performance and data drift (population stability index) |
| Parallel run | Two independent implementations must give identical results |

### DevOps
| Term | Meaning in this project |
|---|---|
| Continuous integration (CI) | Tests run automatically on every push |
| Test suite | All 158 automated tests |
| Badge | The status icons at the top of the README |
| Repository, commit, push | Git's project folder, saved change and upload |
