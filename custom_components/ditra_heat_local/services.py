"""Actions to see and change the thermostat's own weekly schedule."""

from __future__ import annotations

import probatio as vol
from homeassistant.components.climate import DOMAIN as CLIMATE_DOMAIN
from homeassistant.const import WEEKDAYS
from homeassistant.core import HomeAssistant, SupportsResponse, callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.service import async_register_platform_entity_service

from .const import DOMAIN

EVENT = vol.Schema(
    {vol.Required("time"): cv.time, vol.Required("temperature"): vol.Coerce(float)}
)


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register the actions."""
    async_register_platform_entity_service(
        hass,
        DOMAIN,
        "get_schedule",
        entity_domain=CLIMATE_DOMAIN,
        schema=None,
        func="async_get_schedule",
        supports_response=SupportsResponse.ONLY,
    )
    async_register_platform_entity_service(
        hass,
        DOMAIN,
        "set_schedule",
        entity_domain=CLIMATE_DOMAIN,
        schema={
            vol.Required("days"): vol.All(
                cv.ensure_list, vol.Length(min=1), [vol.In(WEEKDAYS)]
            ),
            vol.Required("events"): vol.All(cv.ensure_list, [EVENT]),
        },
        func="async_set_schedule",
    )
