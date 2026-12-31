"""The currency check's launchd launcher: outcome and email rendering."""
import importlib.util
import os
from datetime import datetime

_P = os.path.join(os.path.dirname(__file__), "..", "scheduled-tasks", "daily-check", "launchd_run.py")
_spec = importlib.util.spec_from_file_location("currency_launchd_run", _P)
lr = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(lr)

REPORT = """# Currency screener check — 2026-12-28

**Result: OK** — today's build is live

## Top 5 by composite
1. IDR 68.9
2. INR 67.0

## Archive
- pushed 93a3e463 to data/snapshots
"""


def test_outcome_uses_status_for_today():
    assert lr.outcome("2026-12-28", {"date": "2026-12-28", "result": "OK"}, REPORT, "") == ("OK", REPORT)


def test_outcome_stale_or_missing_status_is_died():
    res, text = lr.outcome("2026-12-28", {"date": "2026-12-24", "result": "LATE"}, REPORT, "line1\nboom")
    assert res == "DIED"
    assert "dated 2026-12-24" in text and "    boom" in text
    assert lr.outcome("2026-12-28", None, "", "")[0] == "DIED"


def test_check_day_is_yesterday_in_the_morning():
    assert lr.check_day(datetime(2026, 12, 30, 6, 0)) == "2026-12-29"
    assert lr.check_day(datetime(2027, 1, 1, 6, 0)) == "2026-12-31"
    assert lr.check_day(datetime(2026, 12, 29, 17, 0)) == "2026-12-29"


def test_render_html_lists_headings_bold_and_escaping():
    page = lr.render_html("OK", REPORT + "- a <b> & c\n")
    assert "<h2>Currency screener check — 2026-12-28</h2>" in page
    assert "<li>1. IDR 68.9</li>" in page
    assert "<b>Result: OK</b>" in page
    assert "a &lt;b&gt; &amp; c" in page
    assert "prefers-color-scheme: dark" in page
    assert lr.COLORS["OK"] in page


def test_render_html_unknown_result_is_red_and_pre_block():
    page = lr.render_html("DIED", "## Log tail\n    Traceback\n")
    assert lr.RED in page and "<pre>\nTraceback\n</pre>" in page


def test_load_env_keeps_existing(tmp_path, monkeypatch):
    f = tmp_path / ".env"
    f.write_text("# c\nFOO_X=1\nexport BAR_X='2'\n")
    monkeypatch.setenv("FOO_X", "keep")
    monkeypatch.delenv("BAR_X", raising=False)
    lr.load_env(str(f))
    assert os.environ["FOO_X"] == "keep" and os.environ["BAR_X"] == "2"


def test_crash_still_sends_a_died_email(monkeypatch):
    sent = []
    monkeypatch.setattr(lr, "_main", lambda: 1 / 0)
    monkeypatch.setattr(lr, "send", lambda subj, body, dry: sent.append((subj, body)) or 0)
    assert lr.main() == 1
    assert sent[0][0].endswith(": DIED") and "ZeroDivisionError" in sent[0][1]
