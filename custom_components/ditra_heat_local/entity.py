"""What the entities share."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity

from . import DitraHeatConfigEntry
from .const import DOMAIN
from .gateway import Status


class DitraHeatEntity(Entity):
    """An entity that is told when the thermostat reports something."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, entry: DitraHeatConfigEntry, key: str) -> None:
        self.thermostat = entry.runtime_data
        self._attr_unique_id = f"{self.thermostat.serial}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self.thermostat.serial)},
            manufacturer="Schluter",
            model="DITRA-HEAT-E-WiFi",
            name=entry.title,
            serial_number=self.thermostat.serial,
        )

    @property
    def status(self) -> Status:
        """What the thermostat last told."""
        return self.thermostat.gateway.status

    @property
    def available(self) -> bool:
        """Whether the thermostat is connected right now."""
        return self.status.connected

    async def async_added_to_hass(self) -> None:
        """Start listening."""
        self.async_on_remove(self.thermostat.listen(self.async_write_ha_state))
