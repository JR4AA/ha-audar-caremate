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
    coordinator = entry.runtime_data
    async_add_entities(
        [UpdateNowButton(coordinator), ResetFailureCountersButton(coordinator)]
    )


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


class UpdateNowButton(AudarAccountEntity, ButtonEntity):
    """Poll the API immediately, rather than waiting for the next interval.

    Deliberately not a diagnostic entity: this is the one control worth having
    to hand, both for testing a fresh setup and for checking on a watch without
    dropping the poll interval for good.
    """

    _attr_translation_key = "update_now"
    _attr_icon = "mdi:refresh"

    def __init__(self, coordinator: AudarCareMateCoordinator) -> None:
        """Initialise the button."""
        super().__init__(coordinator, "update_now")

    async def async_press(self) -> None:
        """Refresh now.

        Uses async_refresh rather than async_request_refresh so the press polls
        at once instead of being swallowed by the debouncer -- and so a failed
        poll still lands on the failure counters, which is half the point of
        pressing it during testing.
        """
        await self.coordinator.async_refresh()
