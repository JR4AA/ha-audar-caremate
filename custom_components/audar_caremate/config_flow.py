"""Config flow for the Audar CareMate integration."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import (
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)

from .api import BASE_URLS, AudarAuthError, AudarCareMateClient, AudarError
from .const import (
    CONF_BASE_URL,
    CONF_FAILURE_THRESHOLD,
    CONF_REGION,
    CONF_SCAN_INTERVAL_MINUTES,
    CONF_WEAR_TIMEOUT_MINUTES,
    DEFAULT_BASE_URL,
    DEFAULT_FAILURE_THRESHOLD,
    DEFAULT_REGION,
    DEFAULT_SCAN_INTERVAL_MINUTES,
    DEFAULT_WEAR_TIMEOUT_MINUTES,
    DOMAIN,
    MAX_SCAN_INTERVAL_MINUTES,
    MIN_SCAN_INTERVAL_MINUTES,
)
from .coordinator import AudarConfigEntry

_LOGGER = logging.getLogger(__name__)

STEP_USER_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_USERNAME): str,
        vol.Required(CONF_PASSWORD): str,
        vol.Required(CONF_REGION, default=DEFAULT_REGION): SelectSelector(
            SelectSelectorConfig(
                options=list(BASE_URLS),
                translation_key="region",
                mode=SelectSelectorMode.DROPDOWN,
            )
        ),
    }
)


def _base_url_for(data: Mapping[str, Any]) -> str:
    """Resolve the configured region to an API base URL."""
    if explicit := data.get(CONF_BASE_URL):
        return str(explicit)
    return BASE_URLS.get(data.get(CONF_REGION, DEFAULT_REGION), DEFAULT_BASE_URL)


def _number(minimum: int, maximum: int) -> NumberSelector:
    """Return a whole-number selector."""
    return NumberSelector(
        NumberSelectorConfig(
            min=minimum, max=maximum, step=1, mode=NumberSelectorMode.BOX
        )
    )


class AudarCareMateConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle the CareMate config flow."""

    VERSION = 1

    async def _async_validate(self, data: Mapping[str, Any]) -> str | None:
        """Try to log in. Return an error key, or None on success."""
        client = AudarCareMateClient(
            session=async_create_clientsession(self.hass),
            username=data[CONF_USERNAME],
            password=data[CONF_PASSWORD],
            base_url=_base_url_for(data),
        )
        try:
            await client.async_login()
        except AudarAuthError:
            return "invalid_auth"
        except AudarError as err:
            _LOGGER.debug("CareMate connection test failed: %s", err)
            return "cannot_connect"
        except Exception:  # noqa: BLE001
            _LOGGER.exception("Unexpected error validating CareMate credentials")
            return "unknown"
        return None

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle the initial step."""
        errors: dict[str, str] = {}
        if user_input is not None:
            await self.async_set_unique_id(user_input[CONF_USERNAME].lower())
            self._abort_if_unique_id_configured()

            error = await self._async_validate(user_input)
            if error is None:
                return self.async_create_entry(
                    title=f"CareMate ({user_input[CONF_USERNAME]})",
                    data={**user_input, CONF_BASE_URL: _base_url_for(user_input)},
                )
            errors["base"] = error

        return self.async_show_form(
            step_id="user", data_schema=STEP_USER_SCHEMA, errors=errors
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Handle an expired or changed password."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the password again."""
        errors: dict[str, str] = {}
        entry = self._get_reauth_entry()

        if user_input is not None:
            candidate = {**entry.data, **user_input}
            error = await self._async_validate(candidate)
            if error is None:
                return self.async_update_reload_and_abort(entry, data=candidate)
            errors["base"] = error

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_PASSWORD): str}),
            description_placeholders={"username": entry.data[CONF_USERNAME]},
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(entry: AudarConfigEntry) -> AudarOptionsFlow:
        """Return the options flow."""
        return AudarOptionsFlow()


class AudarOptionsFlow(OptionsFlow):
    """Handle CareMate options."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Manage the options."""
        if user_input is not None:
            return self.async_create_entry(
                data={key: int(value) for key, value in user_input.items()}
            )

        options = self.config_entry.options
        schema = vol.Schema(
            {
                vol.Required(
                    CONF_SCAN_INTERVAL_MINUTES,
                    default=options.get(
                        CONF_SCAN_INTERVAL_MINUTES, DEFAULT_SCAN_INTERVAL_MINUTES
                    ),
                ): _number(MIN_SCAN_INTERVAL_MINUTES, MAX_SCAN_INTERVAL_MINUTES),
                vol.Required(
                    CONF_WEAR_TIMEOUT_MINUTES,
                    default=options.get(
                        CONF_WEAR_TIMEOUT_MINUTES, DEFAULT_WEAR_TIMEOUT_MINUTES
                    ),
                ): _number(15, 1440),
                vol.Required(
                    CONF_FAILURE_THRESHOLD,
                    default=options.get(
                        CONF_FAILURE_THRESHOLD, DEFAULT_FAILURE_THRESHOLD
                    ),
                ): _number(1, 50),
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)
