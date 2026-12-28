"""Whether the floor is heating, and whether the thermostat is connected."""

from __future__ import annotations

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import DitraHeatConfigEntry
from .entity import DitraHeatEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: DitraHeatConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the sensors."""
    async_add_entities([Heating(entry), Connected(entry)])


class Heating(DitraHeatEntity, BinarySensorEntity):
    """On while the floor draws power."""

    _attr_translation_key = "heating"
    _attr_device_class = BinarySensorDeviceClass.HEAT

    def __init__(self, entry: DitraHeatConfigEntry) -> None:
        super().__init__(entry, "heating")

    @property
    def is_on(self) -> bool | None:
        """Whether the floor is heating."""
        return self.status.heating


class Connected(DitraHeatEntity, BinarySensorEntity):
    """On while the thermostat is connected to Home Assistant."""

    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, entry: DitraHeatConfigEntry) -> None:
        super().__init__(entry, "connected")

    @property
    def available(self) -> bool:
        """Always known."""
        return True

    @property
    def is_on(self) -> bool:
        """Whether it is connected."""
        return self.status.connected
