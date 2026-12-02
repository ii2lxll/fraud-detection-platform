# SAS programs

The analytics and modelling layer of the project, written for **SAS OnDemand for Academics** (free, runs in the browser).

SAS OnDemand cannot connect to the project's PostgreSQL database, so the mart is exported to CSV files and uploaded (see [ADR 0004](../docs/adr/0004-export-csv-to-sas.md)).

## One-time setup

1. Run the pipeline locally: `python3 python/run_pipeline.py`. This creates the CSV files in `data/exports/`.
2. Log in to SAS OnDemand and open **SAS Studio**.
3. Under **Server Files and Folders → Files (Home)**, create the folder `fraud_platform`, and inside it a folder `exports`.
4. Upload the 7 CSV files **and** `export_manifest.json` from `data/exports/` into `fraud_platform/exports`.
5. Upload the `.sas` programs from this folder into `fraud_platform` (or open them from your computer).

## Run order

| Program | What it does |
|---|---|
| `00_setup.sas` | Paths and the `FRAUD` library. Run it first in every session. |
| `01_import_mart.sas` | Imports the 7 tables with explicit column definitions, then checks each one against the export manifest |
| `02_eda.sas` | Exploratory analysis: device signal, merchant risk, timing, amounts, scam targeting, reporting delay, label maturity. Saves `reports/eda_report.pdf`. |
| `03_features.sas` | Feature engineering: 18 point-in-time fraud features per transaction in `FRAUD.TXN_FEATURES`. Saves `reports/feature_report.pdf` and `reports/feature_totals_sas.csv`. |
| `04_rules_baseline.sas` | Rules baseline: 6 fraud rules measured on transactions at least 30 days old (label maturity), against the business targets. Saves `reports/rules_baseline_report.pdf` and `reports/rules_results_sas.csv`, and keeps every rule flag in `FRAUD.RULE_FLAGS`. |
| `05_logistic_model.sas` | Logistic regression with Firth's correction, trained on older data and judged out of time on the next 20 days, against the rules at the same alert volume and at 10 / 25 / 50 alerts per day. Saves `FRAUD.MODEL_DATA` (the samples, reused by 06), `FRAUD.MODEL_SCORES` (probability and a 0–1000 score), `reports/model_report.pdf`, `reports/model_coefficients_sas.csv` and `reports/model_results_sas.csv`. |
| `06_tree_model.sas` | Challenger: decision tree (PROC HPSPLIT) on the same samples and inputs, judged against the logistic model at 10 / 25 / 50 alerts per day. Saves `reports/tree_vs_logistic_sas.csv`. Result: the logistic model stays the champion. |

## Validating the features: the parallel run

The same 18 feature definitions are implemented independently in Python ([`python/feature_reference.py`](../python/feature_reference.py)), which is itself tested against a slow brute-force version. To confirm the SAS results:

1. Run `03_features.sas`, then download `reports/feature_totals_sas.csv` from SAS Studio into the project's `reports/` folder
2. Run `python3 python/feature_reference.py --compare reports/feature_totals_sas.csv`
3. Every feature must show `MATCH`. Any `DIFFERENT` means the two implementations disagree, and the definition needs checking.

The rules baseline works the same way: download `reports/rules_results_sas.csv`, then run
`python3 python/rules_reference.py --compare reports/rules_results_sas.csv`. Without `--compare`, the script also shows how the rules perform against the simulator's answer key, which reveals how much "false" alerting is really unreported fraud.

The model has a parallel run too: download `reports/model_coefficients_sas.csv` and `reports/model_results_sas.csv`, then run
`python3 python/model_reference.py --compare reports/model_coefficients_sas.csv reports/model_results_sas.csv`.
Coefficients must agree to 3 decimal places, the AUC to 4, and the frauds caught exactly (`CLOSE` allows a difference of 1, which a tie in the scores can cause).

## Reading the SAS log

After every run, check the log:
- `NOTE:` lines are information, and normal.
- `WARNING:` lines mean something unexpected happened: read them.
- `ERROR:` lines mean a step failed. Fix the first error first; later ones are often caused by it.

`01_import_mart.sas` ends with either `NOTE: Import check passed` or an `ERROR:` line naming the table that doesn't match.
