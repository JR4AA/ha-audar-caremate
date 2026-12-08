"""Buttons for the Audar CareMate integration."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .coordinator import AudarCareMateCoordinator, AudarConfigEntry
from .entity import AudarAccountEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AudarConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the CareMate buttons."""
    async_add_entities([ResetFailureCountersButton(entry.runtime_data)])


class ResetFailureCountersButton(AudarAccountEntity, ButtonEntity):
    """Clear the failure tallies once a carer has acknowledged the problem."""

    _attr_translation_key = "reset_failure_counters"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:counter"

    def __init__(self, coordinator: AudarCareMateCoordinator) -> None:
        """Initialise the button."""
        super().__init__(coordinator, "reset_failure_counters")

    async def async_press(self) -> None:
        """Reset the counters and poll again straight away."""
        self.coordinator.reset_counters()
        await self.coordinator.async_request_refresh()
