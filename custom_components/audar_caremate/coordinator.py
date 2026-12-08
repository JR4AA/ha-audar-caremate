"""Polling coordinator for the Audar CareMate integration."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import AudarAuthError, AudarCareMateClient, AudarError, WatchData
from .const import (
    CONF_FAILURE_THRESHOLD,
    CONF_KNOWN_DEVICES,
    CONF_SCAN_INTERVAL_MINUTES,
    CONF_WEAR_TIMEOUT_MINUTES,
    DEFAULT_FAILURE_THRESHOLD,
    DEFAULT_SCAN_INTERVAL_MINUTES,
    DEFAULT_WEAR_TIMEOUT_MINUTES,
    DOMAIN,
)

_LOGGER = logging.getLogger(__name__)

type AudarConfigEntry = ConfigEntry[AudarCareMateCoordinator]


class AudarCareMateCoordinator(DataUpdateCoordinator[dict[str, WatchData]]):
    """Poll the CareMate dashboard and keep a tally of failed polls.

    The failure tally is the point of this integration as much as the watch
    data is: a watch that has stopped uploading looks exactly like a watch
    sitting on a bedside table, so the carer needs to be told that the data
    went stale rather than being left to notice a frozen battery reading.
    """

    config_entry: AudarConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: AudarConfigEntry,
        client: AudarCareMateClient,
    ) -> None:
        """Initialise the coordinator."""
        self.client = client
        self._entry = entry

        # Failure bookkeeping, read by the diagnostic entities.
        self.consecutive_failures: int = 0
        self.total_failures: int = 0
        self.last_success: datetime | None = None
        self.last_failure: datetime | None = None
        self.last_error: str | None = None

        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            update_interval=timedelta(minutes=self.scan_interval_minutes),
            config_entry=entry,
        )

    # ----------------------------------------------------------------- #
    # Options, re-read on every access so the options flow takes effect
    # without a reload.
    # ----------------------------------------------------------------- #

    def _option(self, key: str, default: int) -> int:
        return int(self._entry.options.get(key, self._entry.data.get(key, default)))

    @property
    def scan_interval_minutes(self) -> int:
        """Minutes between polls of the dashboard."""
        return self._option(CONF_SCAN_INTERVAL_MINUTES, DEFAULT_SCAN_INTERVAL_MINUTES)

    @property
    def wear_timeout(self) -> timedelta:
        """How stale an upload may be before the watch counts as not worn."""
        return timedelta(
            minutes=self._option(
                CONF_WEAR_TIMEOUT_MINUTES, DEFAULT_WEAR_TIMEOUT_MINUTES
            )
        )

    @property
    def failure_threshold(self) -> int:
        """Consecutive failures before the update-problem sensor turns on."""
        return self._option(CONF_FAILURE_THRESHOLD, DEFAULT_FAILURE_THRESHOLD)

    # ----------------------------------------------------------------- #
    # Polling
    # ----------------------------------------------------------------- #

    async def _async_update_data(self) -> dict[str, WatchData]:
        """Fetch watch state, recording the outcome either way."""
        try:
            watches = await self.client.async_get_watches()
        except AudarAuthError as err:
            self._record_failure(str(err))
            raise ConfigEntryAuthFailed(str(err)) from err
        except AudarError as err:
            self._record_failure(str(err))
            raise UpdateFailed(str(err)) from err
        except Exception as err:  # noqa: BLE001 - a crash here must still count
            self._record_failure(f"Unexpected error: {err}")
            raise UpdateFailed(f"Unexpected error: {err}") from err

        self.consecutive_failures = 0
        self.last_success = dt_util.utcnow()
        self.last_error = None
        self._localise_timestamps(watches)
        self._persist_known_devices(watches)
        return watches

    @staticmethod
    def _localise_timestamps(watches: dict[str, WatchData]) -> None:
        """Attach a timezone to the API's naive timestamps.

        CareMate reports wall-clock time with no offset. Home Assistant's own
        timezone is the best available reading of what that wall clock means,
        and it is what the user sees elsewhere in the UI.
        """
        for watch in watches.values():
            stamp = watch.last_measurement
            if stamp is not None and stamp.tzinfo is None:
                watch.last_measurement = dt_util.as_utc(stamp)

    def _persist_known_devices(self, watches: dict[str, WatchData]) -> None:
        """Cache the fleet in the config entry.

        Without this, a Home Assistant restart while the dashboard is down
        would set the entry up with no entities at all -- so the very alert
        this integration exists to raise could not fire.
        """
        seen = {device_id: watch.name for device_id, watch in watches.items()}
        if seen == self._entry.data.get(CONF_KNOWN_DEVICES):
            return
        self.hass.config_entries.async_update_entry(
            self._entry, data={**self._entry.data, CONF_KNOWN_DEVICES: seen}
        )

    @property
    def known_devices(self) -> dict[str, str]:
        """Return device id -> name for every watch we know of.

        Live data wins; the cache fills in watches we cannot currently reach.
        """
        devices: dict[str, str] = dict(self._entry.data.get(CONF_KNOWN_DEVICES, {}))
        for device_id, watch in (self.data or {}).items():
            devices[device_id] = watch.name
        return devices

    def apply_options(self) -> None:
        """Pick up changed options without reloading the entry.

        A reload would drop the failure counters, which is precisely the state
        a carer may be looking at when they go to adjust the threshold.
        """
        self.update_interval = timedelta(minutes=self.scan_interval_minutes)
        self.async_update_listeners()

    def _record_failure(self, message: str) -> None:
        """Note one failed poll."""
        self.consecutive_failures += 1
        self.total_failures += 1
        self.last_failure = dt_util.utcnow()
        self.last_error = message
        _LOGGER.debug(
            "CareMate poll failed (%s consecutive, %s total): %s",
            self.consecutive_failures,
            self.total_failures,
            message,
        )

    # ----------------------------------------------------------------- #
    # Derived state
    # ----------------------------------------------------------------- #

    @property
    def update_problem(self) -> bool:
        """True once enough consecutive polls have failed to be worth reporting."""
        return self.consecutive_failures >= self.failure_threshold

    def reset_counters(self) -> None:
        """Clear the failure tallies after a carer has acknowledged them."""
        self.consecutive_failures = 0
        self.total_failures = 0
        self.last_error = None
        self.last_failure = None
        self.async_update_listeners()

    def is_worn(self, device_id: str) -> bool | None:
        """Return whether the watch is on a wrist.

        Prefers an explicit wear flag from the dashboard. Failing that, falls
        back on upload recency: the watch only takes measurements while it is
        being worn, so a watch that has uploaded within the wear timeout is
        almost certainly on someone.
        """
        watch = (self.data or {}).get(device_id)
        if watch is None:
            return None
        if watch.worn is not None:
            return watch.worn
        if watch.last_measurement is None:
            return None
        return (dt_util.utcnow() - watch.last_measurement) <= self.wear_timeout

    def wear_is_inferred(self, device_id: str) -> bool:
        """True when the wear state is a guess from upload recency, not a flag."""
        watch = (self.data or {}).get(device_id)
        return watch is not None and watch.worn is None
