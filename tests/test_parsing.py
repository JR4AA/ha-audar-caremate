"""Tests for the CareMate API client's parsing.

These cover the parts that do not need Home Assistant: turning the dashboard
API's responses into normalised values. The response shapes used here were
taken from the dashboard's own JavaScript bundle.
"""

from __future__ import annotations

import importlib.util
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

# Load api.py directly: importing it as a package member would drag in the
# package __init__, and with it Home Assistant, which these tests do not need.
_API_PATH = (
    Path(__file__).resolve().parents[1]
    / "custom_components"
    / "audar_caremate"
    / "api.py"
)
_spec = importlib.util.spec_from_file_location("audar_api", _API_PATH)
api = importlib.util.module_from_spec(_spec)
# dataclass() resolves annotations via sys.modules, so register first.
sys.modules["audar_api"] = api
_spec.loader.exec_module(api)


# --------------------------------------------------------------------------- #
# Status handling
#
# The API answers HTTP 200 for everything, so the body's status field is the
# only signal of success. It is inconsistently a string or a number.
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ({"status": "1"}, "1"),
        ({"status": 1}, "1"),
        ({"status": "-1"}, "-1"),
        ({"status": 403}, "403"),
        ({}, "None"),
    ],
)
def test_status_of(body, expected):
    assert api._status_of(body) == expected


def test_status_constants_match_the_api():
    assert api.STATUS_OK == "1"
    assert api.STATUS_EMPTY == "-1"
    assert api.STATUS_TOKEN_EXPIRED == "403"


# --------------------------------------------------------------------------- #
# Battery
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("87", 87),  # the API sends battery_number as a string
        (64, 64),
        ("42%", 42),
        ("0", 0),
        ("100", 100),
        (150, 100),  # clamped
        (-5, 0),
        (None, None),
        ("", None),
        ("  ", None),
        ("unknown", None),
        (True, None),  # a bool is a flag, not a level
    ],
)
def test_parse_battery(value, expected):
    assert api._parse_battery(value) == expected


# --------------------------------------------------------------------------- #
# Names
# --------------------------------------------------------------------------- #


def test_name_prefers_the_wearer():
    profile = {"wearname": "Mum", "devicename": "E2_1234"}
    assert api._pick_name(profile, "860123456789012") == "Mum"


def test_name_falls_back_to_device_then_imei():
    assert api._pick_name({"devicename": "E2_1234"}, "860123456789012") == "E2_1234"
    assert api._pick_name({}, "860123456789012") == "CareMate 789012"
    assert api._pick_name({"wearname": ""}, "860123456789012") == "CareMate 789012"


# --------------------------------------------------------------------------- #
# Timestamps
#
# The API's own format is "YYYY-MM-DD HH:MM:SS" with no offset, so it must
# come back naive for the coordinator to localise.
# --------------------------------------------------------------------------- #


def test_parse_time_api_format_is_naive():
    parsed = api._parse_time("2026-12-08 09:30:00")
    assert parsed == datetime(2026, 12, 8, 9, 30)
    assert parsed.tzinfo is None


def test_parse_time_iso_keeps_its_offset():
    parsed = api._parse_time("2026-12-08T09:30:00Z")
    assert parsed == datetime(2026, 12, 8, 9, 30, tzinfo=UTC)


def test_parse_time_epoch_seconds():
    assert api._parse_time(1765000000) == datetime(2025, 12, 6, 5, 46, 40, tzinfo=UTC)


def test_parse_time_epoch_milliseconds():
    assert api._parse_time(1765000000000) == datetime(
        2025, 12, 6, 5, 46, 40, tzinfo=UTC
    )


@pytest.mark.parametrize("value", ["yesterday", "", "   ", None, [], {}])
def test_parse_time_rejects_junk(value):
    assert api._parse_time(value) is None


# --------------------------------------------------------------------------- #
# Latest measurement
# --------------------------------------------------------------------------- #


def test_latest_record_picks_the_newest_regardless_of_order():
    records = [
        {"time": "2026-12-08 07:00:00", "heartrate": "70", "is_wear": "1"},
        {"time": "2026-12-08 09:00:00", "heartrate": "72", "is_wear": "1"},
        {"time": "2026-12-08 08:00:00", "heartrate": "68", "is_wear": "0"},
    ]
    assert api._latest_record(records)["heartrate"] == "72"
    assert api._latest_record(list(reversed(records)))["heartrate"] == "72"


def test_latest_record_skips_unusable_rows():
    records = [
        "nonsense",
        {"heartrate": "70"},  # no timestamp
        {"time": "bad", "heartrate": "71"},  # unparseable timestamp
        {"time": "2026-12-08 09:00:00", "heartrate": "72"},
    ]
    assert api._latest_record(records)["heartrate"] == "72"


def test_latest_record_of_nothing_usable():
    assert api._latest_record([]) is None
    assert api._latest_record([{"heartrate": "70"}]) is None


# --------------------------------------------------------------------------- #
# Wear flag
#
# The dashboard plots readings with is_wear == "0" as a separate "not worn"
# series, so that value -- and only that value -- means not worn.
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("is_wear", "expected"),
    [("0", False), ("1", True), (0, False), (1, True)],
)
def test_wear_flag_interpretation(is_wear, expected):
    assert (str(is_wear) != "0") is expected


# --------------------------------------------------------------------------- #
# Account identification
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("account", "is_email"),
    [
        ("someone@example.com", True),
        ("some.one+tag@example.co.uk", True),
        ("07700900000", False),
        ("notanemail", False),
        ("@example.com", False),
    ],
)
def test_email_detection_matches_the_dashboard(account, is_email):
    """Login puts the account in either the email or the phone field."""
    assert bool(api._EMAIL_RE.match(account)) is is_email


# --------------------------------------------------------------------------- #
# Captured readings vs contact rows
#
# A watch on charge keeps uploading rows marked is_wear "0". Those prove it is
# still communicating, but they are not measurements of anything -- which is
# the distinction that made last_measurement read later than the dashboard.
# --------------------------------------------------------------------------- #

READINGS = [
    {"time": "2026-12-08 16:00:00", "heartrate": "68", "is_wear": "1"},
    {"time": "2026-12-08 17:00:00", "heartrate": "0", "is_wear": "0"},
    {"time": "2026-12-08 18:00:00", "heartrate": "0", "is_wear": "0"},
]


def test_latest_record_returns_the_newest_row_of_any_kind():
    assert api._latest_record(READINGS)["time"] == "2026-12-08 18:00:00"


def test_latest_captured_skips_rows_marked_not_worn():
    captured = api._latest_record(READINGS, captured_only=True)
    assert captured["time"] == "2026-12-08 16:00:00"
    assert captured["heartrate"] == "68"


def test_latest_captured_is_none_when_nothing_was_captured():
    assert api._latest_record(READINGS[1:], captured_only=True) is None


def test_captured_filter_keeps_numeric_wear_flags():
    rows = [{"time": "2026-12-08 16:00:00", "is_wear": 1}]
    assert api._latest_record(rows, captured_only=True) is not None
    rows = [{"time": "2026-12-08 16:00:00", "is_wear": 0}]
    assert api._latest_record(rows, captured_only=True) is None


def test_captured_filter_treats_a_missing_flag_as_captured():
    """Absent is not zero: a row with no flag is a real reading."""
    rows = [{"time": "2026-12-08 16:00:00", "heartrate": "70"}]
    assert api._latest_record(rows, captured_only=True) is not None


# --------------------------------------------------------------------------- #
# The watch's own measurement schedule
# --------------------------------------------------------------------------- #


def test_interval_from_the_per_metric_list():
    assert api._parse_interval({"measurement_interval": ["60", "60", "60", "60"]}) == 60


def test_interval_takes_the_slowest_contributor():
    """Polling faster than the slowest metric only re-reads known values."""
    cfg = {"measurement_interval": ["30", "60", "30", "120"]}
    assert api._parse_interval(cfg) == 120


def test_interval_accepts_a_comma_separated_string():
    assert api._parse_interval({"measurement_interval": "30,30,60,30"}) == 60


def test_interval_considers_the_upload_interval_too():
    cfg = {"measurement_interval": ["30", "30"], "health_upload_interval": "60"}
    assert api._parse_interval(cfg) == 60


def test_interval_ignores_junk_and_out_of_range_values():
    assert (
        api._parse_interval({"measurement_interval": ["", "abc", "0", "99999"]}) is None
    )
    assert api._parse_interval({"measurement_interval": ["abc", "45"]}) == 45


def test_interval_absent_is_none():
    assert api._parse_interval({}) is None
    assert api._parse_interval({"health_upload_interval": ""}) is None
