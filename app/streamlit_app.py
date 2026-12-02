"""
Northbridge Bank: fraud investigator app.

Tab 1, Alert queue: the champion model's daily queue (python/daily_alert_queue.py), 11 alerts per day,
       each with its reasons. Investigators pick an alert and record a decision.
Tab 2, Model performance: what was proven on the validation period (out of time, labels mature).

The app reads only the CSV files in reports/, so it runs anywhere without the database or the raw data.
All data is synthetic.

Run:
    streamlit run app/streamlit_app.py
"""
from pathlib import Path

import pandas as pd
import streamlit as st

REPORTS = Path(__file__).resolve().parent.parent / "reports"
QUEUE_DIR = REPORTS / "alert_queue"
GITHUB = "https://github.com/ii2lxll/fraud-detection-platform"
COST_PER_ALERT = 25
OPERATING_POINT = 11
STRONG_SCORE = 500           # fraud probability of at least 50%

st.set_page_config(page_title="Fraud investigator | Northbridge Bank", page_icon="🔎", layout="wide")


# ---------------------------------------------------------------- data
SIGNALS = [  # (text found in a reason, short name of the signal)
    ("Device never seen", "Unknown device"),
    ("in the hour before", "Velocity"),
    ("the customer's average", "Unusual amount"),
    ("of the account balance", "Balance drain"),
    ("Foreign high-risk", "Foreign high-risk merchant"),
    ("high-risk tier", "High-risk merchant"),
    ("First payment to this merchant", "New merchant"),
    ("First transfer to this payee", "New payee"),
    ("Made at night", "Night"),
    ("65 or over", "Senior customer"),
]


def signal(reason: str) -> str:
    """The short name of the signal behind a reason text."""
    for text, name in SIGNALS:
        if isinstance(reason, str) and text in reason:
            return name
    return "Other"


@st.cache_data
def queue_days() -> list[str]:
    return sorted((p.stem.removeprefix("alert_queue_") for p in QUEUE_DIR.glob("alert_queue_*.csv")), reverse=True)


@st.cache_data
def load_queue(day: str) -> pd.DataFrame:
    queue = pd.read_csv(QUEUE_DIR / f"alert_queue_{day}.csv", parse_dates=["txn_timestamp"])
    queue["main_signal"] = queue["reason_1"].map(signal)
    return queue


@st.cache_data
def load_report(name: str) -> pd.DataFrame | None:
    path = REPORTS / name
    return pd.read_csv(path) if path.exists() else None


# ---------------------------------------------------------------- header
st.title("🔎 Fraud alert queue")
st.caption("Northbridge Bank (fictional) · champion model: logistic regression estimated in SAS · "
           f"{OPERATING_POINT} alerts per day · all data is synthetic · [source code]({GITHUB})")

queue_tab, performance_tab = st.tabs(["Alert queue", "Model performance"])


# ---------------------------------------------------------------- tab 1: the queue
with queue_tab:
    days = queue_days()
    if not days:
        st.warning("No alert queues found. Run `python3 python/daily_alert_queue.py --last-days 7` first.")
        st.stop()

    day = st.selectbox("Day", days, format_func=lambda d: pd.Timestamp(d).strftime("%A %d %B %Y"))
    queue = load_queue(day)
    decisions = st.session_state.setdefault("decisions", {})

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Alerts", len(queue))
    c2.metric("Strong alerts (score ≥ 500)", int((queue["fraud_score"] >= STRONG_SCORE).sum()))
    c3.metric("Amount at risk", f"${queue['amount'].sum():,.0f}")
    c4.metric("Reviewed", f"{sum(t in decisions for t in queue['txn_id'])} of {len(queue)}")

    st.write("Highest risk first. Select a row to open the alert.")
    table = queue.assign(time=queue["txn_timestamp"].dt.strftime("%H:%M"),
                         decision=queue["txn_id"].map(lambda txn: decisions.get(txn, "—")))
    event = st.dataframe(
        table[["alert_rank", "time", "txn_type", "amount", "fraud_score", "main_signal", "decision"]],
        hide_index=True, on_select="rerun", selection_mode="single-row",
        column_config={
            "alert_rank": st.column_config.NumberColumn("#", width="small"),
            "time": "Time",
            "txn_type": "Type",
            "amount": st.column_config.NumberColumn("Amount", format="dollar"),
            "fraud_score": st.column_config.ProgressColumn("Fraud score", min_value=0, max_value=1000, format="%d"),
            "main_signal": "Main signal",
            "decision": "Decision",
        })
    selected = event.selection.rows[0] if event.selection.rows else 0
    alert = queue.iloc[selected]

    st.divider()
    left, right = st.columns([3, 2])
    with left:
        st.subheader(f"Alert #{int(alert['alert_rank'])} · {alert['txn_id']}")
        st.write(f"**{alert['txn_type'].replace('_', ' ').title()}** of **${alert['amount']:,.2f}** at "
                 f"{alert['txn_timestamp']:%H:%M} · customer {int(alert['customer_key'])}, "
                 f"account {int(alert['account_key'])}")
        st.write("**Why it was flagged** (largest contribution first):")
        for reason in [alert["reason_1"], alert["reason_2"], alert["reason_3"]]:
            if isinstance(reason, str) and reason:
                st.write(f"- {reason}")
        expected_loss = alert["fraud_score"] / 1000 * alert["amount"]
        if expected_loss < COST_PER_ALERT:
            st.info(f"Expected loss ${expected_loss:,.2f} (probability × amount) is below the ${COST_PER_ALERT} "
                    "review cost. A score floor would skip this alert (see the roadmap).")
    with right:
        st.metric("Fraud score", f"{int(alert['fraud_score'])} / 1000")
        st.progress(int(alert["fraud_score"]) / 1000)
        choice = st.radio("Decision", ["Fraud", "False alert", "Escalate"], horizontal=True,
                          index=None, key=f"choice_{alert['txn_id']}")
        if st.button("Save decision", disabled=choice is None, type="primary"):
            decisions[alert["txn_id"]] = choice
            st.rerun()
        st.caption("Decisions are kept for this session only (demo).")


# ---------------------------------------------------------------- tab 2: performance
with performance_tab:
    st.write("Measured on the **validation period**: 20 days the models never saw in training, "
             "with mature fraud labels (108 confirmed frauds, 72,715 transactions).")

    xgb_vs_log = load_report("xgboost_vs_logistic_python.csv")
    tree = load_report("tree_vs_logistic_sas.csv")
    if xgb_vs_log is not None and tree is not None:
        xgb_vs_log["alerts_per_day"] = xgb_vs_log["approach"].str.extract(r"(\d+)").astype(int)
        models = pd.concat([xgb_vs_log, tree[tree["model"].eq("Decision tree")]], ignore_index=True)
        comparison = models.pivot_table(index="model", columns="alerts_per_day", values="fraud_caught")
        comparison.columns = [f"Fraud caught at {c}/day" for c in comparison.columns]
        comparison["AUC"] = models.groupby("model")["auc"].first().round(3)
        comparison["Role"] = comparison.index.map({"Logistic": "Champion", "XGBoost": "Challenger",
                                                   "Decision tree": "Rejected"})
        st.subheader("Champion and challengers")
        st.dataframe(comparison.sort_values("AUC", ascending=False))
        st.caption("XGBoost catches a few more frauds, but a bootstrap over the validation days could not confirm "
                   "the lead, and both earn the same net benefit. The explainable logistic model stays champion "
                   "(ADR 0005).")

    reasons = load_report("alert_reasons_validation.csv")
    if reasons is not None:
        reasons["main_signal"] = reasons["reason_1"].map(signal)
        outcome = (reasons.assign(outcome=reasons["fraud_label"].map({1: "Confirmed fraud", 0: "False alert"}))
                   .pivot_table(index="main_signal", columns="outcome", values="txn_id", aggfunc="count", fill_value=0))
        caught = int(reasons["fraud_label"].sum())
        st.subheader(f"Which signals lead to real fraud? ({caught} of {len(reasons)} alerts were fraud)")
        st.bar_chart(outcome, horizontal=True, stack=True)
        st.caption("An unknown device is always fraud. High-risk merchants cause most false alerts: "
                   "the first place to improve the model.")

    curve = load_report("cost_curve_python.csv")
    if curve is not None:
        st.subheader(f"Why {OPERATING_POINT} alerts per day?")
        chart = curve.pivot_table(index="alerts_per_day", columns="model", values="net_benefit_per_day")
        st.line_chart(chart, x_label="Alerts per day", y_label="Net benefit per day ($)")
        best = curve.loc[curve.groupby("model")["net_benefit"].idxmax(), ["model", "alerts_per_day", "net_benefit_per_day"]]
        st.caption(f"Net benefit = fraud value caught − ${COST_PER_ALERT} per alert reviewed. It peaks at "
                   + ", ".join(f"{r.alerts_per_day}/day for {r.model} (${r.net_benefit_per_day:,.0f} per day)"
                               for r in best.itertuples())
                   + ". Beyond that, each extra alert costs more to review than the fraud it typically catches.")
