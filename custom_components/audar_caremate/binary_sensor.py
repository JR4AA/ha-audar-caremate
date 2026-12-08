"""Binary sensors for the Audar CareMate integration."""

from __future__ import annotations

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from .coordinator import AudarCareMateCoordinator, AudarConfigEntry
from .entity import AudarAccountEntity, AudarWatchEntity

# A watch that has not uploaded for this many wear-timeout periods is treated
# as not reporting at all, rather than merely taken off for a while.
STALE_MULTIPLIER = 3


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AudarConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the CareMate binary sensors."""
    coordinator = entry.runtime_data

    entities: list[BinarySensorEntity] = [UpdateProblemBinarySensor(coordinator)]
    for device_id in coordinator.known_devices:
        entities.append(WatchWornBinarySensor(coordinator, device_id))
        entities.append(WatchNotReportingBinarySensor(coordinator, device_id))

    async_add_entities(entities)


class WatchWornBinarySensor(AudarWatchEntity, BinarySensorEntity):
    """Whether the watch is currently on a wrist."""

    _attr_translation_key = "worn"
    _attr_icon = "mdi:watch"

    def __init__(self, coordinator: AudarCareMateCoordinator, device_id: str) -> None:
        """Initialise the binary sensor."""
        super().__init__(coordinator, device_id, "worn")

    @property
    def is_on(self) -> bool | None:
        """Return True when the watch is being worn, None when unknowable."""
        return self.coordinator.is_worn(self._device_id)

    @property
    def extra_state_attributes(self) -> dict[str, object]:
        """Say whether this is a reported fact or an inference.

        The raw API values are exposed too. The API states no timezone, so
        comparing api_time_raw against what the CareMate dashboard shows is
        the only way to tell whether our localisation of it is right.
        """
        watch = self.watch
        reading = (watch.raw.get("last_reading") or {}) if watch else {}
        return {
            "api_time_raw": reading.get("time"),
            "api_is_wear": reading.get("is_wear"),
            "api_heartrate": reading.get("heartrate"),
            "source": (
                "inferred_from_last_upload"
                if self.coordinator.wear_is_inferred(self._device_id)
                else "reported_by_dashboard"
            ),
            "wear_timeout_minutes": int(
                self.coordinator.wear_timeout.total_seconds() // 60
            ),
            "last_measurement": (
                watch.last_measurement.isoformat()
                if watch and watch.last_measurement
                else None
            ),
            "last_contact": (
                watch.last_contact.isoformat() if watch and watch.last_contact else None
            ),
        }


class WatchNotReportingBinarySensor(AudarWatchEntity, BinarySensorEntity):
    """Whether the watch has gone quiet for far longer than usual.

    Distinct from a failed poll: the dashboard can answer us perfectly well
    while the watch itself is flat, out of coverage, or switched off.
    """

    _attr_translation_key = "not_reporting"
    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: AudarCareMateCoordinator, device_id: str) -> None:
        """Initialise the binary sensor."""
        super().__init__(coordinator, device_id, "not_reporting")

    @property
    def is_on(self) -> bool | None:
        """Return True when the watch has stopped talking to Audar at all.

        Keyed on last contact rather than the last captured reading: a watch
        sitting on charge still uploads rows, and that is not a fault.
        """
        watch = self.watch
        if watch is None or watch.last_contact is None:
            return None
        age = dt_util.utcnow() - watch.last_contact
        return age > self.coordinator.wear_timeout * STALE_MULTIPLIER


class UpdateProblemBinarySensor(AudarAccountEntity, BinarySensorEntity):
    """On once consecutive polls have failed past the configured threshold.

    This is the entity to hang a notification automation off. It stays
    available while the dashboard is down, which is exactly when it matters.
    """

    _attr_translation_key = "update_problem"
    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: AudarCareMateCoordinator) -> None:
        """Initialise the binary sensor."""
        super().__init__(coordinator, "update_problem")

    @property
    def is_on(self) -> bool:
        """Return True when updates are failing persistently."""
        return self.coordinator.update_problem

    @property
    def extra_state_attributes(self) -> dict[str, object]:
        """Expose the detail a notification message would quote."""
        coordinator = self.coordinator
        return {
            "consecutive_failures": coordinator.consecutive_failures,
            "total_failures": coordinator.total_failures,
            "last_error": coordinator.last_error,
            "last_successful_update": (
                coordinator.last_success.isoformat()
                if coordinator.last_success
                else None
            ),
        }
