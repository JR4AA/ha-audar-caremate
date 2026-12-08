"""Constants for the Audar CareMate integration."""

from __future__ import annotations

from datetime import timedelta
from typing import Final

DOMAIN: Final = "audar_caremate"

MANUFACTURER: Final = "Audar Health"
DEFAULT_MODEL: Final = "CareMate Health Watch"

# Config entry keys
CONF_BASE_URL: Final = "base_url"
CONF_SCAN_INTERVAL_MINUTES: Final = "scan_interval_minutes"
CONF_WEAR_TIMEOUT_MINUTES: Final = "wear_timeout_minutes"
CONF_FAILURE_THRESHOLD: Final = "failure_threshold"

# Watches seen on a previous successful poll, cached in the config entry so
# that a restart during an outage still produces the alerting entities.
CONF_KNOWN_DEVICES: Final = "known_devices"

# Defaults.
#
# The watch measures at most every half hour and uploads over NB-IoT/LTE-M, so
# there is nothing to gain from polling the API aggressively -- and plenty to
# lose if the vendor rate-limits us.
#
# Note the API host is not the dashboard host: the web app is served from
# caremate.audarhealth.com but talks to www.audartechnology.cn.
CONF_REGION: Final = "region"
DEFAULT_REGION: Final = "aws"
DEFAULT_BASE_URL: Final = "https://www.audartechnology.cn"
DEFAULT_SCAN_INTERVAL_MINUTES: Final = 30
# Half an hour matches the watch's fastest measurement interval, so polling
# faster can only re-read the same reading. Six hours is as slow as is useful
# before a flat battery could go unnoticed for most of a day.
MIN_SCAN_INTERVAL_MINUTES: Final = 30
MAX_SCAN_INTERVAL_MINUTES: Final = 360

# How long after the last upload we stop claiming the watch is worn, when no
# measurement carried an explicit wear flag. The watch only measures on a
# wrist, so "it measured recently" is a decent proxy for "it is being worn".
# Measurements come at most every half hour, so this allows three to be missed
# before the watch is called unworn.
DEFAULT_WEAR_TIMEOUT_MINUTES: Final = 90

# Adaptive polling. Readings arrive on a regular cadence, so a poll timed to
# land shortly after the next expected one gets fresher data for exactly the
# same number of requests as a free-running timer. The lag covers the gap
# between a reading's timestamp and it appearing in the API.
UPLOAD_LAG_MINUTES: Final = 5
MIN_POLL_DELAY_MINUTES: Final = 5

# Consecutive failed polls before the "update problem" binary sensor turns on.
DEFAULT_FAILURE_THRESHOLD: Final = 3

REQUEST_TIMEOUT: Final = timedelta(seconds=30)
