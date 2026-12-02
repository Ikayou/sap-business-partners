"""Reine Hilfsfunktionen (ohne Datenbank)."""
from datetime import date, datetime, timezone

from main import _csv_text, _odata_date
from sync import _months, _timestamp


def test_odata_date():
    assert _odata_date("/Date(1796083200000)/") == "2026-12-01"


def test_timestamp_mit_offset():
    assert _timestamp("/Date(1796162979781+0000)/") == datetime(2026, 12, 1, 22, 9, 39, 781000, tzinfo=timezone.utc)


def test_csv_injection_wird_entschaerft():
    assert _csv_text("=SUMME(A1:A9)") == "'=SUMME(A1:A9)"
    assert _csv_text("-5") == "'-5"
    assert _csv_text("Bikes GmbH") == "Bikes GmbH"


def test_months_aufsteigend_und_lueckenlos():
    months = _months(3)
    assert len(months) == 3
    assert months == sorted(months)
    assert all(m.day == 1 for m in months)
    assert months[-1] == date.today().replace(day=1)
