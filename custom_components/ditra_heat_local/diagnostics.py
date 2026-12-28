"""Diagnostics: the last messages, without the serial number or room name."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from homeassistant.core import HomeAssistant

from . import DitraHeatConfigEntry


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: DitraHeatConfigEntry
) -> dict[str, Any]:
    """Return what helps to find a problem."""
    gateway = entry.runtime_data.gateway
    return {
        "options": dict(entry.options),
        "status": asdict(gateway.status),
        "another_thermostat_tried": gateway.other_serial is not None,
        "events": [f"{at} {what}" for at, what in gateway.events],
    }
