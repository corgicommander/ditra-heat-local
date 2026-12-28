"""The thermostat."""

from __future__ import annotations

from collections.abc import Awaitable
from datetime import time
from typing import Any

from homeassistant.components.climate import (
    ATTR_HVAC_MODE,
    ClimateEntity,
    ClimateEntityFeature,
    HVACAction,
    HVACMode,
)
from homeassistant.const import ATTR_TEMPERATURE, UnitOfTemperature
from homeassistant.core import HomeAssistant, ServiceResponse
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_conversion import TemperatureConverter

from . import DitraHeatConfigEntry
from . import protocol as p
from .const import CONF_MAX_TEMP, MAX_TEMP, MIN_TEMP
from .entity import DitraHeatEntity
from .gateway import GatewayError

PARALLEL_UPDATES = 1
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
FALLBACK_TEMP = 20.0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: DitraHeatConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the thermostat."""
    async_add_entities([FloorThermostat(entry)])


async def _carry_out(change: Awaitable[None]) -> None:
    try:
        await change
    except GatewayError as err:
        raise HomeAssistantError(str(err)) from err


class FloorThermostat(DitraHeatEntity, ClimateEntity):
    """Auto follows the thermostat's schedule, heat holds a temperature.

    Off holds 5 degC, the thermostat's frost protection: it can't be switched
    off over the network.
    """

    _attr_name = None
    _attr_translation_key = "floor"
    _attr_native_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_hvac_modes = [HVACMode.AUTO, HVACMode.HEAT, HVACMode.OFF]
    _attr_supported_features = (
        ClimateEntityFeature.TARGET_TEMPERATURE
        | ClimateEntityFeature.TURN_ON
        | ClimateEntityFeature.TURN_OFF
    )
    _attr_min_temp = MIN_TEMP

    def __init__(self, entry: DitraHeatConfigEntry) -> None:
        super().__init__(entry, "climate")
        self._attr_max_temp = entry.options.get(CONF_MAX_TEMP, MAX_TEMP)
        self._last_heat: float | None = None

    @property
    def target_temperature_step(self) -> float:
        """The step of the controls, in the unit that is shown."""
        unit = self.hass.config.units.temperature_unit
        return 1.0 if unit == UnitOfTemperature.FAHRENHEIT else 0.5

    @property
    def native_current_temperature(self) -> float | None:
        """The floor temperature."""
        return self.status.floor

    @property
    def native_target_temperature(self) -> float | None:
        """The setpoint the thermostat aims for."""
        status = self.status
        if status.state is None or status.state.mode != p.MODE_SCHEDULE:
            return status.target
        # The thermostat tells its target at a login; whether it always tells
        # when the schedule moves on isn't known. So its own word counts until
        # the next event of the schedule begins.
        event = status.schedule and p.scheduled(status.schedule, dt_util.now())
        if not event:
            return status.target
        if status.target_at is not None and status.target_at >= event[0]:
            return status.target
        return event[1]

    @property
    def hvac_mode(self) -> HVACMode | None:
        """Auto, heat or off."""
        state = self.status.state
        if state is None:
            return None
        if state.mode == p.MODE_SCHEDULE:
            return HVACMode.AUTO
        if state.mode == p.MODE_PERMANENT and (state.permanent or 0) <= MIN_TEMP:
            return HVACMode.OFF
        return HVACMode.HEAT

    @property
    def hvac_action(self) -> HVACAction | None:
        """Whether the floor is heating."""
        if self.status.heating:
            return HVACAction.HEATING
        if self.hvac_mode == HVACMode.OFF:
            return HVACAction.OFF
        return None if self.status.heating is None else HVACAction.IDLE

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """The thermostat's own name for its mode, and when a hold ends."""
        state = self.status.state
        if state is None:
            return {}
        temporary = state.mode == p.MODE_TEMPORARY
        return {
            "regulation_mode": p.MODE_NAMES.get(state.mode, f"unknown_{state.mode}"),
            "hold_until": state.temporary_until if temporary else None,
        }

    async def async_set_temperature(self, **kwargs: Any) -> None:
        """Hold a temperature until something else is chosen."""
        mode = kwargs.get(ATTR_HVAC_MODE)
        if mode in (HVACMode.AUTO, HVACMode.OFF):
            raise ServiceValidationError(
                "A temperature can only be held in heat mode; auto and off have "
                "their own"
            )
        await self._hold(kwargs[ATTR_TEMPERATURE])

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        """Follow the schedule, hold the current target, or go to 5 degC."""
        if hvac_mode == self.hvac_mode and (
            self.status.state is None
            or self.status.state.mode in (p.MODE_SCHEDULE, p.MODE_PERMANENT)
        ):
            return
        if hvac_mode == HVACMode.AUTO:
            await _carry_out(self.thermostat.gateway.set_mode(p.MODE_SCHEDULE))
        elif hvac_mode == HVACMode.OFF:
            if self.hvac_mode == HVACMode.HEAT:
                self._last_heat = self.native_target_temperature
            await self._hold(MIN_TEMP)
        else:
            target = self.native_target_temperature
            if self.hvac_mode == HVACMode.OFF or target is None:
                state = self.status.state
                target = self._last_heat or (state and state.temporary) or FALLBACK_TEMP
            await self._hold(target)

    async def async_turn_on(self) -> None:
        """Back to the schedule."""
        await self.async_set_hvac_mode(HVACMode.AUTO)

    async def async_turn_off(self) -> None:
        """Frost protection."""
        await self.async_set_hvac_mode(HVACMode.OFF)

    async def _hold(self, temperature: float) -> None:
        temperature = max(self.min_temp, min(self.max_temp, temperature))
        await _carry_out(
            self.thermostat.gateway.set_mode(p.MODE_PERMANENT, temperature)
        )

    # --- the schedule actions ---------------------------------------------------
    async def async_get_schedule(self) -> ServiceResponse:
        """The active events of every day, in the unit of this Home Assistant."""
        week = self.status.schedule
        if week is None:
            raise HomeAssistantError("The thermostat's schedule isn't known")
        unit = self.hass.config.units.temperature_unit
        convert = TemperatureConverter.converter_factory(UnitOfTemperature.CELSIUS, unit)
        return {
            DAYS[day]: [
                {
                    "time": f"{at // 3600:02d}:{at % 3600 // 60:02d}",
                    "temperature": round(convert(temperature), 1),
                }
                for at, temperature in p.active_events(slots)
            ]
            for day, slots in week.items()
        }

    async def async_set_schedule(self, days: list[str], events: list[dict]) -> None:
        """Replace the events of some days."""
        unit = self.hass.config.units.temperature_unit
        convert = TemperatureConverter.converter_factory(unit, UnitOfTemperature.CELSIUS)
        wanted: list[p.Event] = []
        for event in events:
            at: time = event["time"]
            seconds = at.hour * 3600 + at.minute * 60 + at.second
            wanted.append((seconds, round(convert(event["temperature"]), 2)))
        try:
            p.check_events(wanted, self.min_temp, self.max_temp)
        except ValueError as err:
            raise ServiceValidationError(str(err)) from err
        await _carry_out(
            self.thermostat.gateway.set_schedule({DAYS.index(d) for d in days}, wanted)
        )
