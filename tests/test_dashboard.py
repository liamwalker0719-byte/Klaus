"""The Rainmeter dashboard: today's classes, Canvas due dates, cancelled-class alerts."""
import os
import urllib.request
from datetime import date, datetime

import pytest

import config
import dashboard
import klaus_ui
from skills import calendar_events as cal
from skills import canvas

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NOW = datetime(2026, 12, 7, 10, 0)   # a Monday morning


class Prop:
    def __init__(self, dt):
        self.dt = dt


def _ev(start, end, title, status="", where=""):
    return {"DTSTART": Prop(start), "DTEND": Prop(end), "SUMMARY": title, "STATUS": status, "LOCATION": where}


EVENTS = [
    _ev(datetime(2026, 12, 7, 8, 10), datetime(2026, 12, 7, 9, 30), "Digital Systems", where="UA1350"),
    _ev(datetime(2026, 12, 7, 11, 10), datetime(2026, 12, 7, 12, 30), "Thermodynamics"),
    _ev(datetime(2026, 12, 7, 14, 10), datetime(2026, 12, 7, 15, 30), "EE Math", status="CANCELLED"),
    _ev(date(2026, 12, 7), date(2026, 12, 8), "Problem set 4 due"),
    _ev(datetime(2026, 12, 8, 9, 40), datetime(2026, 12, 8, 11, 0), "Cancelled - OOP lecture"),
]


@pytest.fixture(autouse=True)
def calendar(monkeypatch):
    class Recurring:
        @staticmethod
        def of(c):
            class Between:
                @staticmethod
                def between(start, end):
                    return [e for e in EVENTS if start <= cal._local(e["DTSTART"].dt) < end]
            return Between
    monkeypatch.setattr(config, "CALENDAR_ICS_URLS", ["https://calendar.example/basic.ics"])
    monkeypatch.setattr(cal, "icalendar", object())
    monkeypatch.setattr(cal, "recurring_ical_events", Recurring)
    monkeypatch.setattr(cal, "_sources", lambda start, end: [("", "cal")])
    monkeypatch.setattr(canvas, "feed_url", lambda: "https://school.instructure.com/feeds/x.ics")
    monkeypatch.setattr(canvas, "due_list", lambda days=7: [
        (datetime(2026, 12, 7, 23, 59), "Problem Set 4", "MECE 2320U Thermodynamics (Fall 2026)"),
        (datetime(2026, 12, 8, 17, 0), "Lab 3 report", "ELEE 2110U Digital Systems"),
        (datetime(2026, 12, 11, 23, 59), "Quiz 5", "MATH 2860U")])
    dashboard.refresh()
    yield
    dashboard.refresh()


def test_today_lists_classes_marks_done_and_cancelled():
    rows = dashboard.today(NOW)
    assert [(r["time"], r["title"], r["done"], r["cancelled"]) for r in rows] == [
        ("8:10 AM", "Digital Systems", True, False),
        ("11:10 AM", "Thermodynamics", False, False),
        ("2:10 PM", "EE Math", False, True)]     # the all-day deadline is in "due", not here


def test_due_uses_short_course_codes():
    rows = dashboard.due(NOW)
    assert rows == [{"when": "Today 11:59 PM", "title": "Problem Set 4", "course": "MECE 2320U"},
                    {"when": "Tmrw 5 PM", "title": "Lab 3 report", "course": "ELEE 2110U"},
                    {"when": "Fri Dec 11", "title": "Quiz 5", "course": "MATH 2860U"}]


def test_cancelled_alerts_today_and_tomorrow():
    assert dashboard.alerts(NOW) == ["EE Math today 2:10 PM is cancelled",
                                     "OOP lecture tomorrow 9:40 AM is cancelled"]


def test_text_for_rainmeter():
    assert dashboard.today_text(NOW).splitlines() == [
        "8:10 AM  - Digital Systems", "11:10 AM Thermodynamics", "2:10 PM  x EE Math"]
    assert dashboard.due_text(NOW).splitlines() == [
        "Today 11:59 PM  Problem Set 4  MECE 2320U", "Tmrw 5 PM       Lab 3 report  ELEE 2110U",
        "Fri Dec 11      Quiz 5  MATH 2860U"]
    assert dashboard.alert_text(NOW) == ("EE Math today 2:10 PM is cancelled  |  "
                                         "OOP lecture tomorrow 9:40 AM is cancelled")


def test_nothing_connected_shows_a_hint_not_an_error(monkeypatch):
    monkeypatch.setattr(config, "CALENDAR_ICS_URLS", [])
    monkeypatch.setattr(cal, "_icloud_signed_in", lambda: False)
    monkeypatch.setattr(canvas, "feed_url", lambda: "")
    monkeypatch.setattr(canvas, "base_url", lambda: "")
    dashboard.refresh()
    assert dashboard.today_text(NOW) == "Calendar not connected"
    assert dashboard.due_text(NOW) == "Canvas not connected"
    assert dashboard.alert_text(NOW) == ""


def test_served_for_rainmeter(monkeypatch):
    monkeypatch.setattr(dashboard, "today_text", lambda: "8:10 AM  Digital Systems")
    monkeypatch.setattr(dashboard, "due_text", lambda: "Nothing due this week")
    monkeypatch.setattr(dashboard, "alert_text", lambda: "")
    srv = klaus_ui.start(port=0, open_window=False)
    try:
        base = "http://127.0.0.1:{}".format(srv.server_address[1])
        assert urllib.request.urlopen(base + "/dashboard/today", timeout=5).read() == b"8:10 AM  Digital Systems"
        assert urllib.request.urlopen(base + "/dashboard/due", timeout=5).read() == b"Nothing due this week"
        assert urllib.request.urlopen(base + "/dashboard/alert", timeout=5).read() == b""
    finally:
        klaus_ui.stop()


def test_skin_points_at_the_dashboard():
    with open(os.path.join(ROOT, "rainmeter", "Klaus", "Dashboard", "Dashboard.ini"), encoding="utf-8") as f:
        skin = f.read()
    for part in ("/dashboard/today", "/dashboard/due", "/dashboard/alert"):
        assert "URL=#Klaus#" + part in skin
    assert "Klaus=http://localhost:{}".format(getattr(config, "KLAUS_UI_PORT", 47400)) in skin
