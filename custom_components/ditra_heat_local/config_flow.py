"""Setup: a name and a serial number. No account."""

from __future__ import annotations

from typing import Any

import probatio as vol
from homeassistant.components.climate import DOMAIN as CLIMATE_DOMAIN
from homeassistant.components.network import async_get_source_ip
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_NAME, UnitOfTemperature
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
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
DEFAULT_NAME = "Floor heat"


# Cloud integrations that use the serial number as the entity's unique ID: the
# one built into Home Assistant, and peskyAdmin/schluter-local.
CLOUD_INTEGRATIONS = ("schluter", "schluter_ditra_heat")


def _is_serial(text: str) -> bool:
    return text.isascii() and text.isdigit() and len(text) < 20


@callback
def cloud_thermostats(hass: HomeAssistant) -> dict[str, str]:
    """Serial numbers and names of the thermostats a cloud integration added.

    Read from Home Assistant's own entity registry. Nothing is asked of the
    other integration or its account.
    """
    devices = dr.async_get(hass)
    found: dict[str, str] = {}
    for entity in er.async_get(hass).entities.values():
        serial = str(entity.unique_id)
        if (
            entity.domain != CLIMATE_DOMAIN
            or entity.platform not in CLOUD_INTEGRATIONS
            or not _is_serial(serial)
        ):
            continue
        device = devices.async_get(entity.device_id) if entity.device_id else None
        found[serial] = (
            entity.name
            or entity.original_name
            or (device and (device.name_by_user or device.name))
            or DEFAULT_NAME
        )
    return found


class DitraHeatConfigFlow(ConfigFlow, domain=DOMAIN):
    """Add the thermostat."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the serial number, unless a cloud integration has it."""
        if user_input is None and cloud_thermostats(self.hass):
            return await self.async_step_migrate()
        errors: dict[str, str] = {}
        if user_input is not None and (
            result := await self._create(
                user_input[CONF_SERIAL], user_input[CONF_NAME], errors
            )
        ):
            return result
        schema = vol.Schema(
            {vol.Required(CONF_NAME): str, vol.Required(CONF_SERIAL): str}
        )
        return await self._form(
            "user", schema, user_input or {CONF_NAME: DEFAULT_NAME}, errors
        )

    async def async_step_migrate(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Take over a thermostat from a cloud integration."""
        found = cloud_thermostats(self.hass)
        errors: dict[str, str] = {}
        if user_input is not None:
            serial = user_input[CONF_SERIAL].strip()
            name = user_input.get(CONF_NAME, "").strip() or found.get(serial, "")
            if result := await self._create(serial, name or DEFAULT_NAME, errors):
                return result
        suggested = user_input
        if suggested is None and len(found) == 1:
            [(serial, name)] = found.items()
            suggested = {CONF_SERIAL: serial, CONF_NAME: name}
        options = [
            SelectOptionDict(value=serial, label=f"{name} ({serial})")
            for serial, name in found.items()
        ]
        schema = vol.Schema(
            {
                vol.Required(CONF_SERIAL): SelectSelector(
                    SelectSelectorConfig(
                        options=options,
                        custom_value=True,
                        mode=SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Optional(CONF_NAME): str,
            }
        )
        return await self._form("migrate", schema, suggested or {}, errors)

    async def _create(
        self, serial: str, name: str, errors: dict[str, str]
    ) -> ConfigFlowResult | None:
        """Create the entry, or say in errors why not."""
        serial, name = serial.strip(), name.strip()
        if not _is_serial(serial):
            errors[CONF_SERIAL] = "invalid_serial"
        elif not name:
            errors[CONF_NAME] = "invalid_name"
        if errors:
            return None
        await self.async_set_unique_id(serial)
        self._abort_if_unique_id_configured()
        return self.async_create_entry(title=name, data={CONF_SERIAL: serial})

    async def _form(
        self,
        step: str,
        schema: vol.Schema,
        suggested: dict[str, Any],
        errors: dict[str, str],
    ) -> ConfigFlowResult:
        return self.async_show_form(
            step_id=step,
            data_schema=self.add_suggested_values_to_schema(schema, suggested),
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
