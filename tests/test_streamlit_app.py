"""
Smoke tests for the investigator app (app/streamlit_app.py): it must start and work without errors,
using only the CSV files in reports/. Skipped if Streamlit is not installed.
"""
from pathlib import Path

import pytest

testing = pytest.importorskip("streamlit.testing.v1")

APP = str(Path(__file__).resolve().parent.parent / "app" / "streamlit_app.py")
QUEUES = Path(__file__).resolve().parent.parent / "reports" / "alert_queue"
pytestmark = pytest.mark.skipif(not any(QUEUES.glob("alert_queue_*.csv")),
                                reason="no alert queues yet: run python/daily_alert_queue.py")


def test_app_starts_without_errors():
    app = testing.AppTest.from_file(APP).run(timeout=60)
    assert not app.exception
    assert app.metric[0].value == "11"                      # 11 alerts in the queue


def test_saving_a_decision_marks_the_alert_as_reviewed():
    app = testing.AppTest.from_file(APP).run(timeout=60)
    app.radio[0].set_value("Fraud").run()
    app.button[0].click().run()
    assert not app.exception
    assert app.metric[3].value.startswith("1 of")           # "Reviewed: 1 of 11"
