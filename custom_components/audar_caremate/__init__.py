"""The Audar CareMate integration."""

from __future__ import annotations

import logging

from homeassistant.const import CONF_PASSWORD, CONF_USERNAME, Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers.aiohttp_client import async_create_clientsession

from .api import AudarCareMateClient
from .const import CONF_BASE_URL, CONF_KNOWN_DEVICES, DEFAULT_BASE_URL
from .coordinator import AudarCareMateCoordinator, AudarConfigEntry

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.SENSOR,
]


async def async_setup_entry(hass: HomeAssistant, entry: AudarConfigEntry) -> bool:
    """Set up Audar CareMate from a config entry."""
    # A dedicated session with its own cookie jar: the dashboard may well
    # authenticate by cookie, and that must not leak into other integrations.
    session = async_create_clientsession(hass)

    client = AudarCareMateClient(
        session=session,
        username=entry.data[CONF_USERNAME],
        password=entry.data[CONF_PASSWORD],
        base_url=entry.data.get(CONF_BASE_URL, DEFAULT_BASE_URL),
    )

    coordinator = AudarCareMateCoordinator(hass, entry, client)
    try:
        await coordinator.async_config_entry_first_refresh()
    except ConfigEntryNotReady:
        # Set up anyway if we already know the fleet from a previous run. The
        # watch data will read unavailable, but the failure counters and the
        # update-problem sensor will exist and can raise the alert -- which is
        # the whole point of the integration. A bad password still aborts:
        # ConfigEntryAuthFailed is not caught here, so reauth is triggered.
        if not entry.data.get(CONF_KNOWN_DEVICES):
            raise
        _LOGGER.warning(
            "CareMate dashboard unreachable at startup; setting up with the "
            "previously known watches so update alerts keep working"
        )

    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: AudarConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def _async_options_updated(hass: HomeAssistant, entry: AudarConfigEntry) -> None:
    """Apply changed options in place.

    Deliberately not a reload: reloading would reset the failure counters, and
    this listener also fires when the coordinator caches the device list.
    """
    entry.runtime_data.apply_options()
