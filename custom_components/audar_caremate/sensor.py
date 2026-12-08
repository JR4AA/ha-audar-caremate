"""Sensors for the Audar CareMate integration."""

from __future__ import annotations

from datetime import datetime

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .coordinator import AudarCareMateCoordinator, AudarConfigEntry
from .entity import AudarAccountEntity, AudarWatchEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AudarConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the CareMate sensors."""
    coordinator = entry.runtime_data

    entities: list[SensorEntity] = [
        ConsecutiveFailuresSensor(coordinator),
        TotalFailuresSensor(coordinator),
        LastSuccessfulUpdateSensor(coordinator),
        LastErrorSensor(coordinator),
    ]
    for device_id in coordinator.known_devices:
        entities.append(WatchBatterySensor(coordinator, device_id))
        entities.append(WatchLastMeasurementSensor(coordinator, device_id))

    async_add_entities(entities)


# --------------------------------------------------------------------------- #
# Watch sensors
# --------------------------------------------------------------------------- #


class WatchBatterySensor(AudarWatchEntity, SensorEntity):
    """Battery level reported by the watch at its last upload."""

    _attr_translation_key = "battery"
    _attr_device_class = SensorDeviceClass.BATTERY
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator: AudarCareMateCoordinator, device_id: str) -> None:
        """Initialise the sensor."""
        super().__init__(coordinator, device_id, "battery")

    @property
    def native_value(self) -> int | None:
        """Return the battery percentage."""
        watch = self.watch
        return watch.battery_level if watch else None

    @property
    def extra_state_attributes(self) -> dict[str, str] | None:
        """Flag how old the reading is, since uploads are infrequent."""
        watch = self.watch
        if watch is None or watch.last_measurement is None:
            return None
        return {"reported_at": watch.last_measurement.isoformat()}


class WatchLastMeasurementSensor(AudarWatchEntity, SensorEntity):
    """When the watch last uploaded a measurement."""

    _attr_translation_key = "last_measurement"
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: AudarCareMateCoordinator, device_id: str) -> None:
        """Initialise the sensor."""
        super().__init__(coordinator, device_id, "last_measurement")

    @property
    def native_value(self) -> datetime | None:
        """Return the timestamp of the most recent upload."""
        watch = self.watch
        return watch.last_measurement if watch else None


# --------------------------------------------------------------------------- #
# Account / update-health sensors
#
# These never go unavailable, so an automation can always act on them.
# --------------------------------------------------------------------------- #


class ConsecutiveFailuresSensor(AudarAccountEntity, SensorEntity):
    """Number of consecutive failed polls, reset by the next success."""

    _attr_translation_key = "consecutive_failed_updates"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_icon = "mdi:cloud-alert"

    def __init__(self, coordinator: AudarCareMateCoordinator) -> None:
        """Initialise the sensor."""
        super().__init__(coordinator, "consecutive_failed_updates")

    @property
    def native_value(self) -> int:
        """Return the consecutive failure count."""
        return self.coordinator.consecutive_failures

    @property
    def extra_state_attributes(self) -> dict[str, object]:
        """Expose the context an alert message would want to quote."""
        coordinator = self.coordinator
        return {
            "last_error": coordinator.last_error,
            "failure_threshold": coordinator.failure_threshold,
            "scan_interval_minutes": coordinator.scan_interval_minutes,
            "last_failure": (
                coordinator.last_failure.isoformat()
                if coordinator.last_failure
                else None
            ),
        }


class TotalFailuresSensor(AudarAccountEntity, SensorEntity):
    """Running total of failed polls since Home Assistant started.

    Deliberately not restored across restarts: the consecutive counter and the
    update-problem sensor are what drive alerting, and this total is only here
    for a sense of how flaky the dashboard has been lately.
    """

    _attr_translation_key = "total_failed_updates"
    _attr_state_class = SensorStateClass.TOTAL_INCREASING
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_icon = "mdi:counter"

    def __init__(self, coordinator: AudarCareMateCoordinator) -> None:
        """Initialise the sensor."""
        super().__init__(coordinator, "total_failed_updates")

    @property
    def native_value(self) -> int:
        """Return the total failure count."""
        return self.coordinator.total_failures


class LastSuccessfulUpdateSensor(AudarAccountEntity, SensorEntity):
    """When the dashboard was last polled successfully."""

    _attr_translation_key = "last_successful_update"
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: AudarCareMateCoordinator) -> None:
        """Initialise the sensor."""
        super().__init__(coordinator, "last_successful_update")

    @property
    def native_value(self) -> datetime | None:
        """Return the last success timestamp."""
        return self.coordinator.last_success

    @property
    def extra_state_attributes(self) -> dict[str, object]:
        """Expose when the next poll is due, and whether it is phase-aligned."""
        coordinator = self.coordinator
        return {
            "next_poll_at": (
                coordinator.next_poll_at.isoformat()
                if coordinator.next_poll_at
                else None
            ),
            "poll_aligned_to_readings": coordinator.poll_is_aligned,
            "configured_interval_minutes": coordinator.scan_interval_minutes,
            "watch_reported_interval_minutes": coordinator.watch_interval_minutes,
        }


class LastErrorSensor(AudarAccountEntity, SensorEntity):
    """The most recent polling error, for putting in a notification."""

    _attr_translation_key = "last_error"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_icon = "mdi:alert-circle-outline"

    def __init__(self, coordinator: AudarCareMateCoordinator) -> None:
        """Initialise the sensor."""
        super().__init__(coordinator, "last_error")

    @property
    def native_value(self) -> str:
        """Return a short description of the last failure."""
        error = self.coordinator.last_error
        if not error:
            return "none"
        # State strings are capped at 255 characters.
        return error[:255]
