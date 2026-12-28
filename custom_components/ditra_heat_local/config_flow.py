"""Setup: a name and a serial number. No account."""

from __future__ import annotations

from typing import Any

import probatio as vol
from homeassistant.components.network import async_get_source_ip
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_NAME, UnitOfTemperature
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
)
from homeassistant.util.unit_conversion import TemperatureConverter

from .const import (
    CONF_MAX_TEMP,
    CONF_SERIAL,
    DOMAIN,
    GATEWAY_HOST,
    GATEWAY_PORT,
    MAX_TEMP,
)

CELSIUS = UnitOfTemperature.CELSIUS


class DitraHeatConfigFlow(ConfigFlow, domain=DOMAIN):
    """Add the thermostat."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the serial number."""
        errors = {}
        if user_input is not None:
            serial = user_input[CONF_SERIAL].strip()
            name = user_input[CONF_NAME].strip()
            if not (serial.isascii() and serial.isdigit() and len(serial) < 20):
                errors[CONF_SERIAL] = "invalid_serial"
            elif not name:
                errors[CONF_NAME] = "invalid_name"
            else:
                await self.async_set_unique_id(serial)
                self._abort_if_unique_id_configured()
                return self.async_create_entry(title=name, data={CONF_SERIAL: serial})
        schema = vol.Schema(
            {vol.Required(CONF_NAME): str, vol.Required(CONF_SERIAL): str}
        )
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(
                schema, user_input or {CONF_NAME: "Floor heat"}
            ),
            errors=errors,
            description_placeholders={
                "host": GATEWAY_HOST,
                "port": str(GATEWAY_PORT),
                "address": await async_get_source_ip(self.hass),
            },
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Offer the temperature limit."""
        return DitraHeatOptionsFlow()


class DitraHeatOptionsFlow(OptionsFlow):
    """Change the highest temperature Home Assistant may set."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the limit, in the unit of this Home Assistant."""
        unit = self.hass.config.units.temperature_unit
        if user_input is not None:
            limit = TemperatureConverter.convert(
                user_input[CONF_MAX_TEMP], unit, CELSIUS
            )
            return self.async_create_entry(
                data={CONF_MAX_TEMP: min(round(limit, 2), MAX_TEMP)}
            )

        def shown(celsius: float) -> int:
            return round(TemperatureConverter.convert(celsius, CELSIUS, unit))

        current = self.config_entry.options.get(CONF_MAX_TEMP, MAX_TEMP)
        selector = NumberSelector(
            NumberSelectorConfig(
                min=shown(15),
                max=shown(MAX_TEMP),
                step=1,
                unit_of_measurement=unit,
                mode=NumberSelectorMode.BOX,
            )
        )
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {vol.Required(CONF_MAX_TEMP, default=shown(current)): selector}
            ),
        )
