"""Tests for the CareMate response parsing.

These cover the only part of the integration that does not need Home Assistant
to run: turning whatever shape the dashboard returns into normalised values.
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

_extract_device_entries = api._extract_device_entries
_parse_battery = api._parse_battery
_parse_device_id = api._parse_device_id
_parse_name = api._parse_name
_parse_timestamp = api._parse_timestamp
_parse_worn = api._parse_worn


# --------------------------------------------------------------------------- #
# Battery
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        ({"battery": 87}, 87),
        ({"batteryLevel": "64"}, 64),
        ({"battery_level": "42%"}, 42),
        ({"power": 100.0}, 100),
        ({"electricity": "0"}, 0),
        ({"nested": {"deep": {"batteryPercent": 55}}}, 55),
        ({"battery": 4}, 80),  # 0-4 bar firmware
        ({"battery": 5}, 100),
        ({"battery": 150}, 100),  # clamped
        ({"battery": -5}, 0),
        ({"battery": None}, None),
        ({"battery": ""}, None),
        ({"nothing": 1}, None),
        ({"battery": "unknown"}, None),
        ({"battery": True}, None),  # a bool is a flag, not a level
    ],
)
def test_parse_battery(payload, expected):
    assert _parse_battery(payload) == expected


def test_battery_prefers_the_most_specific_key():
    """An exact vendor key wins over a generic one found elsewhere."""
    payload = {"power": 10, "batteryLevel": 90}
    assert _parse_battery(payload) == 90


# --------------------------------------------------------------------------- #
# Wear state
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        ({"worn": True}, True),
        ({"worn": False}, False),
        ({"isWorn": 1}, True),
        ({"wearStatus": "0"}, False),
        ({"wearing": "yes"}, True),
        ({"onWrist": "not worn"}, False),
        ({"wristStatus": "WORN"}, True),
        ({"wear_status": "removed"}, False),
        ({"data": {"wearState": "on"}}, True),
        ({"unrelated": "x"}, None),
        ({"worn": "sideways"}, None),
    ],
)
def test_parse_worn(payload, expected):
    assert _parse_worn(payload) == expected


def test_worn_false_is_not_mistaken_for_missing():
    """False must survive: the deep search skips empty values, not falsy ones."""
    assert _parse_worn({"worn": False}) is False
    assert _parse_worn({"isWorn": 0}) is False


# --------------------------------------------------------------------------- #
# Timestamps
# --------------------------------------------------------------------------- #


def test_parse_timestamp_epoch_seconds():
    assert _parse_timestamp({"timestamp": 1765000000}) == datetime(
        2025, 12, 6, 5, 46, 40, tzinfo=UTC
    )


def test_parse_timestamp_epoch_milliseconds():
    assert _parse_timestamp({"updateTime": 1765000000000}) == datetime(
        2025, 12, 6, 5, 46, 40, tzinfo=UTC
    )


def test_parse_timestamp_iso_with_zulu():
    assert _parse_timestamp({"lastMeasureTime": "2026-12-08T09:30:00Z"}) == datetime(
        2026, 12, 8, 9, 30, tzinfo=UTC
    )


def test_parse_timestamp_sql_style_is_assumed_utc():
    assert _parse_timestamp({"measureTime": "2026-12-08 09:30:00"}) == datetime(
        2026, 12, 8, 9, 30, tzinfo=UTC
    )


def test_parse_timestamp_always_tz_aware():
    """A naive datetime would blow up the comparison in is_worn()."""
    parsed = _parse_timestamp({"lastSeen": "2026-12-08 09:30:00"})
    assert parsed is not None and parsed.tzinfo is not None


@pytest.mark.parametrize("payload", [{"time": "yesterday"}, {"nope": 1}, {"time": ""}])
def test_parse_timestamp_rejects_junk(payload):
    assert _parse_timestamp(payload) is None


# --------------------------------------------------------------------------- #
# Device extraction
# --------------------------------------------------------------------------- #


def test_extract_bare_list():
    body = [{"imei": "860123456789012", "battery": 50}]
    assert _extract_device_entries(body) == body


def test_extract_wrapped_list():
    body = {"code": 0, "data": {"list": [{"imei": "860123456789012"}]}}
    assert _extract_device_entries(body) == [{"imei": "860123456789012"}]


def test_extract_single_object():
    body = {"deviceId": "ABC123", "battery": 70}
    assert _extract_device_entries(body) == [body]


def test_extract_ignores_unrelated_lists():
    """A list of non-devices must not be mistaken for the device list."""
    body = {
        "messages": [{"text": "hello"}, {"text": "world"}],
        "devices": [{"imei": "860123456789012"}],
    }
    assert _extract_device_entries(body) == [{"imei": "860123456789012"}]


def test_extract_empty():
    assert _extract_device_entries({"code": 1, "msg": "no data"}) == []


def test_device_id_and_name():
    entry = {"imei": "860123456789012", "nickname": "Mum's watch"}
    assert _parse_device_id(entry) == "860123456789012"
    assert _parse_name(entry) == "Mum's watch"


def test_device_id_prefers_imei_over_internal_id():
    """The IMEI is stable across dashboard-side record churn; a row id is not."""
    assert _parse_device_id({"id": 7, "imei": "860123456789012"}) == "860123456789012"
