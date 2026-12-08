"""HTTP client for the Audar CareMate dashboard.

Audar publish no developer API. The E2 watch has no Bluetooth and no local
interface: it uploads over its embedded SIM to Audar's servers, and the
CareMate dashboard at https://caremate.audarhealth.com is the only way to read
the data back.

The endpoints below were recovered from the dashboard's own JavaScript bundle,
so this client speaks exactly the protocol the web app does:

* Base URL is NOT the dashboard host. The single-page app is served from
  caremate.audarhealth.com but calls https://www.audartechnology.cn (the AWS
  region, default for UK accounts) or https://www.audarhealthcare.cn (Aliyun).
* Every call is a POST with an ``application/x-www-form-urlencoded`` body.
* Authentication is a bare ``Token`` header -- not ``Authorization: Bearer``.
* The server answers HTTP 200 for everything, including failures. The real
  outcome is the ``status`` field of the JSON body: "1" is success, "403" is
  an expired token, "-1" means no rows.

Endpoints used:

===========================================  ==============================
``/caremate/login/loginAct``                 token
``/caremate/user/getUserImeiinfo``           fleet, names, battery
``/caremate/Healthdata/getWatchBattery``     battery, power state
``/caremate/Healthdata/getHeartrate``        measurements carrying ``is_wear``
===========================================  ==============================
"""

from __future__ import annotations

import logging
import re
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import aiohttp
from aiohttp import ClientError

_LOGGER = logging.getLogger(__name__)

# The dashboard offers a region picker at login; these are the two API hosts
# it maps onto. UK and EU accounts use the AWS one.
BASE_URL_AWS = "https://www.audartechnology.cn"
BASE_URL_ALIYUN = "https://www.audarhealthcare.cn"
BASE_URLS = {"aws": BASE_URL_AWS, "aliyun": BASE_URL_ALIYUN}

ENDPOINT_LOGIN = "/caremate/login/loginAct"
ENDPOINT_DEVICES = "/caremate/user/getUserImeiinfo"
ENDPOINT_BATTERY = "/caremate/Healthdata/getWatchBattery"
ENDPOINT_HEALTH = "/caremate/Healthdata/{metric}"
ENDPOINT_WATCH_CONFIG = "/caremate/Deviceconfig/getWatchConfig"

# Heart rate is the densest measurement the watch uploads, which makes it the
# most reliable carrier of the per-reading ``is_wear`` flag.
WEAR_METRIC = "getHeartrate"

# How far back to ask for measurements when working out wear state.
WEAR_LOOKBACK = timedelta(days=2)

TIME_FORMAT = "%Y-%m-%d %H:%M:%S"

STATUS_OK = "1"
STATUS_EMPTY = "-1"
STATUS_TOKEN_EXPIRED = "403"

_EMAIL_RE = re.compile(r"^\w[-\w.+]*@([A-Za-z0-9][-A-Za-z0-9]+\.)+[A-Za-z]{2,14}")


class AudarError(Exception):
    """A request to the CareMate dashboard failed."""


class AudarAuthError(AudarError):
    """Credentials were rejected, or the session expired and could not renew."""


@dataclass(slots=True)
class WatchData:
    """Normalised state of a single watch."""

    imei: str
    name: str
    battery_level: int | None = None
    worn: bool | None = None
    # Naive: the dashboard reports wall-clock time with no offset. The
    # coordinator attaches Home Assistant's timezone.
    #
    # last_measurement is the newest *captured* reading. last_contact is the
    # newest row of any kind -- the watch keeps uploading rows marked
    # is_wear "0" while it sits on charge, which proves it is still
    # communicating but is not a measurement of anything.
    last_measurement: datetime | None = None
    last_contact: datetime | None = None
    powered_off: bool | None = None
    # How often the watch itself is set to measure/upload, in minutes, as
    # configured on the watch rather than guessed by us.
    measurement_interval_minutes: int | None = None
    model: str | None = None
    firmware: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)


class AudarCareMateClient:
    """Async client speaking the CareMate dashboard's own protocol."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        username: str,
        password: str,
        base_url: str = BASE_URL_AWS,
        timeout: float = 30.0,
    ) -> None:
        """Initialise the client."""
        self._session = session
        self._username = username
        self._password = password
        self._base_url = base_url.rstrip("/")
        self._timeout = aiohttp.ClientTimeout(total=timeout)
        self._token: str | None = None
        self._user_id: str | None = None

    @property
    def base_url(self) -> str:
        """Return the API base URL."""
        return self._base_url

    # ----------------------------------------------------------------- #
    # Transport
    # ----------------------------------------------------------------- #

    async def _post(
        self, path: str, data: dict[str, Any], *, retry_on_expiry: bool = True
    ) -> dict[str, Any]:
        """POST a form-encoded body and return the decoded JSON body.

        Raises AudarAuthError if the session has expired and cannot be renewed.
        """
        if self._token is None:
            await self.async_login()

        body = await self._raw_post(path, data, token=self._token)
        status = _status_of(body)

        if status == STATUS_TOKEN_EXPIRED and retry_on_expiry:
            _LOGGER.debug("CareMate token expired; logging in again")
            self._token = None
            await self.async_login()
            return await self._post(path, data, retry_on_expiry=False)

        if status == STATUS_TOKEN_EXPIRED:
            raise AudarAuthError("CareMate session expired and could not be renewed")

        return body

    async def _raw_post(
        self, path: str, data: dict[str, Any], *, token: str | None
    ) -> dict[str, Any]:
        """Perform one request with no session handling."""
        headers = {"Accept": "application/json"}
        if token:
            headers["Token"] = token

        # aiohttp form-encodes a plain dict, which is what the API expects.
        # None values would be rejected, so drop them.
        payload = {k: v for k, v in data.items() if v is not None}

        try:
            async with self._session.post(
                f"{self._base_url}{path}",
                data=payload,
                headers=headers,
                timeout=self._timeout,
            ) as response:
                if response.status >= 500:
                    raise AudarError(f"CareMate server error {response.status}")
                body = await response.json(content_type=None)
        except (ClientError, TimeoutError) as err:
            raise AudarError(f"Cannot reach the CareMate API: {err}") from err
        except ValueError as err:
            raise AudarError(f"CareMate returned a non-JSON body for {path}") from err

        if not isinstance(body, dict):
            raise AudarError(f"Unexpected response shape from {path}")
        return body

    # ----------------------------------------------------------------- #
    # Public API
    # ----------------------------------------------------------------- #

    async def async_login(self) -> None:
        """Authenticate and cache a session token."""
        account = self._username.strip()
        is_email = bool(_EMAIL_RE.match(account))
        payload = {
            "phone": "" if is_email else account,
            "email": account if is_email else "",
            "password": self._password,
            "type": "2",
        }

        body = await self._raw_post(ENDPOINT_LOGIN, payload, token=None)
        status = _status_of(body)
        if status != STATUS_OK:
            message = str(body.get("msg") or f"login status {status}")
            raise AudarAuthError(f"CareMate rejected the sign-in: {message}")

        token = body.get("token")
        if not token:
            raise AudarAuthError("CareMate login succeeded but returned no token")
        self._token = str(token)
        self._user_id = str(body.get("id")) if body.get("id") is not None else None

    async def async_get_watches(self) -> dict[str, WatchData]:
        """Return the current state of every watch on the account."""
        body = await self._post(ENDPOINT_DEVICES, {})
        status = _status_of(body)
        if status == STATUS_EMPTY:
            raise AudarError("No watches are bound to this CareMate account")
        if status != STATUS_OK:
            raise AudarError(
                f"Could not list watches: {body.get('msg') or f'status {status}'}"
            )

        entries = body.get("user_info") or []
        if not isinstance(entries, list):
            raise AudarError("Unexpected shape for the CareMate device list")

        watches: dict[str, WatchData] = {}
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            imei = str(entry.get("imei") or "").strip()
            if not imei:
                continue

            profile = entry.get("profile") or {}
            devices = entry.get("devices") or {}
            if not isinstance(profile, dict):
                profile = {}
            if not isinstance(devices, dict):
                devices = {}

            watch = WatchData(
                imei=imei,
                name=_pick_name(profile, imei),
                battery_level=_parse_battery(profile.get("battery_number")),
                model=entry.get("mac_type") or None,
                firmware=devices.get("version") or None,
                raw={"profile": profile, "devices": devices},
            )

            # Per-watch extras. A failure on one watch must not blank the rest,
            # so these are best-effort -- except for auth errors, which mean
            # the whole poll is doomed and should surface as such.
            await self._augment_battery(watch)
            await self._augment_config(watch)
            await self._augment_wear(watch)

            watches[imei] = watch

        if not watches:
            raise AudarError("CareMate returned a device list with no usable watches")
        return watches

    async def _augment_battery(self, watch: WatchData) -> None:
        """Add power state, and a fresher battery reading, for one watch."""
        try:
            body = await self._post(ENDPOINT_BATTERY, {"imei": watch.imei})
        except AudarAuthError:
            raise
        except AudarError as err:
            _LOGGER.debug("Battery lookup failed for %s: %s", watch.imei, err)
            return

        if _status_of(body) != STATUS_OK:
            return
        info = body.get("info")
        if not isinstance(info, dict):
            return

        level = _parse_battery(info.get("battery_number"))
        if level is not None:
            watch.battery_level = level
        # "0" means the watch is powered on; anything else means shut down.
        shutdown = info.get("shutdown_status")
        if shutdown not in (None, ""):
            watch.powered_off = str(shutdown) != "0"
        watch.raw["battery"] = info

    async def _augment_config(self, watch: WatchData) -> None:
        """Read the watch's own measurement schedule.

        Far better than assuming a cadence: the watch knows how often it is
        set to measure and upload, and the dashboard exposes it. Polling can
        then follow the device rather than a number we picked.
        """
        try:
            body = await self._post(ENDPOINT_WATCH_CONFIG, {"imei": watch.imei})
        except AudarAuthError:
            raise
        except AudarError as err:
            _LOGGER.debug("Watch config lookup failed for %s: %s", watch.imei, err)
            return

        if _status_of(body) != STATUS_OK:
            return
        info = body.get("info")
        if not isinstance(info, dict):
            return

        watch.measurement_interval_minutes = _parse_interval(info)
        watch.raw["config"] = info

    async def _augment_wear(self, watch: WatchData) -> None:
        """Add wear state and last upload time from recent measurements."""
        now = datetime.now()
        payload = {
            "imei": watch.imei,
            "start_time": (now - WEAR_LOOKBACK).strftime(TIME_FORMAT),
            # A day ahead, so a watch clock running fast is still included.
            "end_time": (now + timedelta(days=1)).strftime(TIME_FORMAT),
        }
        try:
            body = await self._post(ENDPOINT_HEALTH.format(metric=WEAR_METRIC), payload)
        except AudarAuthError:
            raise
        except AudarError as err:
            _LOGGER.debug("Wear lookup failed for %s: %s", watch.imei, err)
            return

        if _status_of(body) != STATUS_OK:
            return
        info = body.get("info")
        if not isinstance(info, list) or not info:
            return

        latest = _latest_record(info)
        if latest is None:
            return

        watch.last_contact = _parse_time(latest.get("time"))
        # The dashboard plots readings with is_wear == "0" as a separate
        # "not worn" series, so anything else means the watch was on a wrist.
        is_wear = latest.get("is_wear")
        if is_wear not in (None, ""):
            watch.worn = str(is_wear) != "0"
        watch.raw["last_reading"] = latest

        captured = _latest_record(info, captured_only=True)
        watch.last_measurement = _parse_time(captured.get("time")) if captured else None


# --------------------------------------------------------------------------- #
# Parsing helpers
# --------------------------------------------------------------------------- #


def _status_of(body: dict[str, Any]) -> str:
    """Return the body's status field as a string.

    The API is inconsistent about whether this is a string or a number, and
    every call returns HTTP 200 regardless, so this is the only outcome signal.
    """
    return str(body.get("status"))


def _pick_name(profile: dict[str, Any], imei: str) -> str:
    """Return the best display name for a watch."""
    for key in ("wearname", "devicename"):
        value = profile.get(key)
        if value not in (None, ""):
            return str(value)
    return f"CareMate {imei[-6:]}"


def _parse_battery(value: Any) -> int | None:
    """Return a battery percentage, or None if unreported."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, str):
        value = value.strip().rstrip("%").strip()
        if not value:
            return None
    try:
        level = float(value)
    except (TypeError, ValueError):
        _LOGGER.debug("Unparseable battery value: %r", value)
        return None
    return int(max(0.0, min(100.0, level)))


def _parse_interval(config: dict[str, Any]) -> int | None:
    """Return how often the watch measures, in minutes.

    measurement_interval is per-metric (a list, or a comma-separated string)
    and health_upload_interval is how often those are sent. The slowest of
    them is what governs when new data can actually appear, so take the
    maximum rather than the minimum -- polling faster than the slowest
    contributor just re-reads what we already have.
    """
    candidates: list[float] = []

    raw = config.get("measurement_interval")
    if isinstance(raw, str):
        raw = raw.split(",")
    if isinstance(raw, list):
        for item in raw:
            try:
                candidates.append(float(str(item).strip()))
            except (TypeError, ValueError):
                continue

    upload = config.get("health_upload_interval")
    if upload not in (None, ""):
        with suppress(TypeError, ValueError):
            candidates.append(float(str(upload).strip()))

    usable = [c for c in candidates if 1 <= c <= 1440]
    if not usable:
        return None
    return int(max(usable))


def _parse_time(value: Any) -> datetime | None:
    """Parse a dashboard timestamp.

    Returns a naive datetime for the usual "YYYY-MM-DD HH:MM:SS" form, since
    the API states no offset; the caller decides which timezone that means.
    """
    if value is None:
        return None
    if isinstance(value, (int, float)):
        number = float(value)
        if number > 1e11:
            number /= 1000.0
        try:
            return datetime.fromtimestamp(number, tz=UTC)
        except (OverflowError, OSError, ValueError):
            return None
    if not isinstance(value, str):
        return None

    text = value.strip()
    if not text:
        return None
    try:
        return datetime.strptime(text, TIME_FORMAT)
    except ValueError:
        pass
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        _LOGGER.debug("Unparseable timestamp: %r", value)
        return None


def _latest_record(
    records: list[Any], *, captured_only: bool = False
) -> dict[str, Any] | None:
    """Return the most recent measurement.

    The API's ordering is not documented, so sort rather than trusting it.
    With captured_only, rows marked is_wear "0" are skipped: the watch emits
    those while it is off the wrist, and they carry no real reading.
    """
    best: dict[str, Any] | None = None
    best_time: datetime | None = None
    for record in records:
        if not isinstance(record, dict):
            continue
        if captured_only and str(record.get("is_wear")) == "0":
            continue
        stamp = _parse_time(record.get("time"))
        if stamp is None:
            continue
        if best_time is None or stamp > best_time:
            best, best_time = record, stamp
    return best
