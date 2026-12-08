"""Base entities for the Audar CareMate integration."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DEFAULT_MODEL, DOMAIN, MANUFACTURER
from .coordinator import AudarCareMateCoordinator


class AudarAccountEntity(CoordinatorEntity[AudarCareMateCoordinator]):
    """An entity describing the CareMate account connection itself.

    These entities stay available even while the dashboard is unreachable.
    A failure counter that goes unavailable the moment things break would be
    useless for the notification this integration exists to raise.
    """

    _attr_has_entity_name = True

    def __init__(self, coordinator: AudarCareMateCoordinator, key: str) -> None:
        """Initialise the entity."""
        super().__init__(coordinator)
        entry_id = coordinator.config_entry.entry_id
        self._attr_unique_id = f"{entry_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry_id)},
            manufacturer=MANUFACTURER,
            name="CareMate account",
            model="CareMate dashboard",
            configuration_url=coordinator.client.base_url,
        )

    @property
    def available(self) -> bool:
        """Account-level entities are always available. That is the point."""
        return True


class AudarWatchEntity(CoordinatorEntity[AudarCareMateCoordinator]):
    """An entity belonging to one physical watch."""

    _attr_has_entity_name = True

    def __init__(
        self, coordinator: AudarCareMateCoordinator, device_id: str, key: str
    ) -> None:
        """Initialise the entity."""
        super().__init__(coordinator)
        self._device_id = device_id
        self._attr_unique_id = f"{device_id}_{key}"

        name = coordinator.known_devices.get(device_id) or f"CareMate {device_id[-6:]}"
        watch = (coordinator.data or {}).get(device_id)
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, device_id)},
            manufacturer=MANUFACTURER,
            model=(watch.model if watch and watch.model else None) or DEFAULT_MODEL,
            sw_version=watch.firmware if watch else None,
            name=name,
            serial_number=device_id,
            via_device=(DOMAIN, coordinator.config_entry.entry_id),
        )

    @property
    def watch(self):
        """Return the current data for this watch, if any."""
        return (self.coordinator.data or {}).get(self._device_id)

    @property
    def available(self) -> bool:
        """Available while the last poll succeeded and this watch was present."""
        return self.coordinator.last_update_success and self.watch is not None
