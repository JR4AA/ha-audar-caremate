"""HTTP client for the Audar CareMate dashboard.

Audar publish no developer API. The E2 watch has no Bluetooth and no local
interface: it uploads over its embedded SIM straight to the CareMate dashboard
at https://caremate.audarhealth.com, and the dashboard is the only place the
data can be read from.

Everything vendor-specific is therefore confined to this module, and within it
to the ENDPOINTS table and the three ``_parse_*`` helpers below. The rest of
the integration does not care what shape the dashboard's JSON is.

    >>> ### ADAPT HERE ###
    >>> Capture a HAR from a logged-in dashboard session (see README), then fix
    >>> up ENDPOINTS and, if needed, the key lists at the bottom of this file.

The parsers deliberately search the response recursively for plausible keys
rather than assuming a fixed schema, so in many cases correcting the endpoint
paths alone is enough.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import aiohttp
from aiohttp import ClientError, ClientResponseError

_LOGGER = logging.getLogger(__name__)

# --------------------------------------------------------------------------- #
# ### ADAPT HERE ### Vendor endpoints.
#
# Paths are relative to the configured base URL. Each value is (method, path).
# --------------------------------------------------------------------------- #
ENDPOINTS: dict[str, tuple[str, str]] = {
    "login": ("POST", "/api/login"),
    "devices": ("GET", "/api/device/list"),
    # ``{device_id}`` is substituted with the device identifier from "devices".
    "device_detail": ("GET", "/api/device/{device_id}/latest"),
}

# Some dashboards return the whole fleet (including battery/wear) from the list
# call, making the per-device call redundant. Set this False in that case to
# halve the request count.
FETCH_DEVICE_DETAIL = True


class AudarError(Exception):
    """A request to the CareMate dashboard failed."""


class AudarAuthError(AudarError):
    """Credentials were rejected, or the session expired and could not renew."""


@dataclass(slots=True)
class WatchData:
    """Normalised state of a single watch."""

    device_id: str
    name: str
    battery_level: int | None = None
    worn: bool | None = None
    last_measurement: datetime | None = None
    raw: dict[str, Any] = field(default_factory=dict)


class AudarCareMateClient:
    """Minimal async client for the CareMate dashboard."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        username: str,
        password: str,
        base_url: str,
        timeout: float = 30.0,
    ) -> None:
        """Initialise the client."""
        self._session = session
        self._username = username
        self._password = password
        self._base_url = base_url.rstrip("/")
        self._timeout = aiohttp.ClientTimeout(total=timeout)
        self._token: str | None = None

    @property
    def base_url(self) -> str:
        """Return the dashboard base URL."""
        return self._base_url

    # ----------------------------------------------------------------- #
    # Transport
    # ----------------------------------------------------------------- #

    async def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        authenticated: bool = True,
    ) -> Any:
        """Perform one request and return the decoded JSON body."""
        if authenticated and self._token is None:
            await self.async_login()

        headers: dict[str, str] = {"Accept": "application/json"}
        if authenticated and self._token:
            # ### ADAPT HERE ### Some dashboards use a bare token or a cookie
            # rather than a Bearer header.
            headers["Authorization"] = f"Bearer {self._token}"

        url = f"{self._base_url}{path}"
        try:
            async with self._session.request(
                method,
                url,
                json=json_body,
                headers=headers,
                timeout=self._timeout,
            ) as response:
                if response.status in (401, 403) and authenticated:
                    # Session expired: log in once more and retry exactly once.
                    _LOGGER.debug(
                        "Session rejected (%s); re-authenticating", response.status
                    )
                    self._token = None
                    await self.async_login()
                    return await self._retry(method, path, json_body)

                response.raise_for_status()
                return await response.json(content_type=None)
        except ClientResponseError as err:
            if err.status in (401, 403):
                raise AudarAuthError(f"Rejected by dashboard: {err.status}") from err
            raise AudarError(f"HTTP {err.status} from {path}") from err
        except (ClientError, TimeoutError) as err:
            raise AudarError(f"Cannot reach CareMate dashboard: {err}") from err
        except ValueError as err:
            raise AudarError(f"Dashboard returned a non-JSON body for {path}") from err

    async def _retry(
        self, method: str, path: str, json_body: dict[str, Any] | None
    ) -> Any:
        """Replay a request after a token refresh, without further retries."""
        headers = {"Accept": "application/json"}
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        try:
            async with self._session.request(
                method,
                f"{self._base_url}{path}",
                json=json_body,
                headers=headers,
                timeout=self._timeout,
            ) as response:
                if response.status in (401, 403):
                    raise AudarAuthError("Credentials rejected after re-login")
                response.raise_for_status()
                return await response.json(content_type=None)
        except ClientResponseError as err:
            raise AudarError(f"HTTP {err.status} from {path}") from err
        except (ClientError, TimeoutError) as err:
            raise AudarError(f"Cannot reach CareMate dashboard: {err}") from err

    # ----------------------------------------------------------------- #
    # Public API
    # ----------------------------------------------------------------- #

    async def async_login(self) -> None:
        """Authenticate and cache a session token."""
        method, path = ENDPOINTS["login"]
        # ### ADAPT HERE ### Field names for the login payload.
        payload = {"username": self._username, "password": self._password}
        try:
            async with self._session.request(
                method,
                f"{self._base_url}{path}",
                json=payload,
                headers={"Accept": "application/json"},
                timeout=self._timeout,
            ) as response:
                if response.status in (400, 401, 403):
                    raise AudarAuthError("CareMate rejected the username or password")
                response.raise_for_status()
                body = await response.json(content_type=None)
        except ClientResponseError as err:
            raise AudarError(f"Login failed: HTTP {err.status}") from err
        except (ClientError, TimeoutError) as err:
            raise AudarError(f"Cannot reach CareMate dashboard: {err}") from err
        except ValueError as err:
            raise AudarError("Login returned a non-JSON body") from err

        token = _find_first(body, _TOKEN_KEYS)
        if token is None:
            # A cookie-based dashboard sets the session on the ClientSession
            # jar, so an absent token in the body is not necessarily fatal.
            if not self._session.cookie_jar:
                raise AudarAuthError("No session token in the login response")
            _LOGGER.debug("No bearer token in login body; relying on session cookies")
            self._token = None
        else:
            self._token = str(token)

    async def async_get_watches(self) -> dict[str, WatchData]:
        """Return the current state of every watch on the account."""
        method, path = ENDPOINTS["devices"]
        body = await self._request(method, path)

        entries = _extract_device_entries(body)
        if not entries:
            raise AudarError("No watches found on the CareMate account")

        watches: dict[str, WatchData] = {}
        for entry in entries:
            device_id = _parse_device_id(entry)
            if device_id is None:
                _LOGGER.debug("Skipping device entry with no identifier: %s", entry)
                continue

            merged: dict[str, Any] = dict(entry)
            if FETCH_DEVICE_DETAIL and "device_detail" in ENDPOINTS:
                d_method, d_path = ENDPOINTS["device_detail"]
                try:
                    detail = await self._request(
                        d_method, d_path.format(device_id=device_id)
                    )
                except AudarAuthError:
                    raise
                except AudarError as err:
                    # One watch failing to report should not blank the others.
                    _LOGGER.debug("Detail fetch failed for %s: %s", device_id, err)
                else:
                    if isinstance(detail, dict):
                        merged.update(detail)

            watches[device_id] = WatchData(
                device_id=device_id,
                name=_parse_name(merged) or f"CareMate {device_id[-6:]}",
                battery_level=_parse_battery(merged),
                worn=_parse_worn(merged),
                last_measurement=_parse_timestamp(merged),
                raw=merged,
            )

        if not watches:
            raise AudarError("Could not identify any watch in the dashboard response")
        return watches


# --------------------------------------------------------------------------- #
# ### ADAPT HERE ### Response parsing.
#
# Key names are guesses, ordered most to least likely. Add the real ones from
# your HAR capture to the front of each tuple; leaving the rest in place costs
# nothing.
# --------------------------------------------------------------------------- #

_TOKEN_KEYS = (
    "token",
    "access_token",
    "accessToken",
    "jwt",
    "sessionToken",
    "id_token",
)
_ID_KEYS = ("imei", "deviceId", "device_id", "deviceImei", "sn", "serialNumber", "id")
_NAME_KEYS = ("nickname", "deviceName", "device_name", "userName", "name", "alias")
_BATTERY_KEYS = (
    "battery",
    "batteryLevel",
    "battery_level",
    "batteryPercent",
    "batteryCapacity",
    "power",
    "electricity",
    "elec",
)
_WORN_KEYS = (
    "worn",
    "isWorn",
    "wearStatus",
    "wear_status",
    "wearing",
    "isWearing",
    "onWrist",
    "wristStatus",
    "wearState",
)
_TIME_KEYS = (
    "lastMeasureTime",
    "lastMeasurement",
    "measureTime",
    "lastUploadTime",
    "lastUpload",
    "uploadTime",
    "lastSeen",
    "updateTime",
    "createTime",
    "timestamp",
    "time",
)


def _walk(data: Any):
    """Yield every (key, value) pair in a nested JSON structure."""
    if isinstance(data, dict):
        for key, value in data.items():
            yield key, value
            yield from _walk(value)
    elif isinstance(data, list):
        for item in data:
            yield from _walk(item)


def _find_first(data: Any, keys: tuple[str, ...]) -> Any:
    """Return the value of the first matching key, searched case-insensitively.

    Keys are tried in the order given, so an exact vendor key listed first wins
    over a generic fallback found earlier in the document.
    """
    pairs = list(_walk(data))
    for wanted in keys:
        wanted_lower = wanted.lower()
        for key, value in pairs:
            if key.lower() == wanted_lower and value not in (None, "", []):
                return value
    return None


def _extract_device_entries(body: Any) -> list[dict[str, Any]]:
    """Pull the list of device objects out of a device-list response."""
    if isinstance(body, list):
        return [item for item in body if isinstance(item, dict)]
    if isinstance(body, dict):
        # Typical wrappers: {"data": [...]}, {"result": {"list": [...]}}, ...
        for _, value in _walk(body):
            if (
                isinstance(value, list)
                and value
                and all(isinstance(item, dict) for item in value)
                and any(_parse_device_id(item) for item in value)
            ):
                return value
        if _parse_device_id(body):
            return [body]
    return []


def _parse_device_id(entry: dict[str, Any]) -> str | None:
    """Return a stable unique identifier for a watch."""
    for key in _ID_KEYS:
        for candidate, value in entry.items():
            if candidate.lower() == key.lower() and value not in (None, ""):
                return str(value)
    return None


def _parse_name(entry: dict[str, Any]) -> str | None:
    """Return the display name the dashboard uses for this watch."""
    value = _find_first(entry, _NAME_KEYS)
    return str(value) if value is not None else None


def _parse_battery(entry: dict[str, Any]) -> int | None:
    """Return the battery level as a percentage, or None if unreported."""
    value = _find_first(entry, _BATTERY_KEYS)
    if value is None:
        return None
    if isinstance(value, bool):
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
    # Some firmware reports 0-4 bars rather than a percentage.
    if 0 < level <= 5 and float(level).is_integer():
        level = level * 20.0
    return int(max(0.0, min(100.0, level)))


def _parse_worn(entry: dict[str, Any]) -> bool | None:
    """Return the explicit wear flag, or None if the dashboard omits one."""
    value = _find_first(entry, _WORN_KEYS)
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value).strip().lower()
    if text in ("1", "true", "yes", "y", "on", "worn", "wearing", "wear", "normal"):
        return True
    if text in (
        "0",
        "false",
        "no",
        "n",
        "off",
        "unworn",
        "not worn",
        "removed",
        "idle",
    ):
        return False
    _LOGGER.debug("Unparseable wear value: %r", value)
    return None


def _parse_timestamp(entry: dict[str, Any]) -> datetime | None:
    """Return the time of the most recent upload, in UTC."""
    value = _find_first(entry, _TIME_KEYS)
    if value is None:
        return None
    if isinstance(value, (int, float)) or (isinstance(value, str) and value.isdigit()):
        number = float(value)
        # Epoch seconds vs milliseconds.
        if number > 1e11:
            number /= 1000.0
        try:
            return datetime.fromtimestamp(number, tz=UTC)
        except (OverflowError, OSError, ValueError):
            return None
    if isinstance(value, str):
        text = value.strip().replace("Z", "+00:00")
        for candidate in (text, text.replace(" ", "T")):
            try:
                parsed = datetime.fromisoformat(candidate)
            except ValueError:
                continue
            # The dashboard renders naive local timestamps; assume UTC rather
            # than silently shifting them.
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=UTC)
            return parsed
    _LOGGER.debug("Unparseable timestamp value: %r", value)
    return None
