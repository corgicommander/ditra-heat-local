"""DITRA-HEAT Local: a Schluter floor thermostat without any cloud."""

from __future__ import annotations

import shutil
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from homeassistant.components.network import async_get_source_ip
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_HOMEASSISTANT_STOP, Platform
from homeassistant.core import CALLBACK_TYPE, Event, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.typing import ConfigType

from .cert import ensure_certificate
from .const import CONF_SERIAL, DOMAIN, GATEWAY_HOST, GATEWAY_PORT, OFFLINE_NOTICE
from .gateway import Gateway, server_context
from .services import async_setup_services

PLATFORMS = [Platform.BINARY_SENSOR, Platform.CLIMATE]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
ISSUE_OFFLINE = "thermostat_offline"


class Thermostat:
    """The gateway, and who wants to know about it."""

    def __init__(self, hass: HomeAssistant, serial: str) -> None:
        self.hass = hass
        self.serial = serial
        self.gateway = Gateway(serial, self._updated)
        self._listeners: list[Callable[[], None]] = []
        self._cancel_notice: CALLBACK_TYPE | None = None
        self._stopped = False

    async def start(self) -> None:
        """Start listening for the thermostat."""

        def prepare():  # type: ignore[no-untyped-def]
            return server_context(*ensure_certificate(certificate_folder(self.hass)))

        context = await self.hass.async_add_executor_job(prepare)
        await self.gateway.start(context, GATEWAY_PORT)
        self._watch()

    async def stop(self) -> None:
        """Stop listening."""
        self._stopped = True
        await self.gateway.stop()
        if self._cancel_notice is not None:
            self._cancel_notice()
            self._cancel_notice = None
        ir.async_delete_issue(self.hass, DOMAIN, ISSUE_OFFLINE)

    @callback
    def listen(self, listener: Callable[[], None]) -> CALLBACK_TYPE:
        """Call a function on every change, until the result is called."""
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener)

    @callback
    def _updated(self) -> None:
        self._watch()
        for listener in list(self._listeners):
            listener()

    @callback
    def _watch(self) -> None:
        """Report a thermostat that stays away under Repairs."""
        if self._stopped:  # hanging up is reported a moment after stopping
            return
        if self.gateway.status.connected:
            if self._cancel_notice is not None:
                self._cancel_notice()
                self._cancel_notice = None
            ir.async_delete_issue(self.hass, DOMAIN, ISSUE_OFFLINE)
        elif self._cancel_notice is None:
            self._cancel_notice = async_call_later(
                self.hass, OFFLINE_NOTICE, self._notice
            )

    async def _notice(self, _now: datetime) -> None:
        address = await async_get_source_ip(self.hass)
        if self._stopped or self.gateway.status.connected:
            return
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            ISSUE_OFFLINE,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=ISSUE_OFFLINE,
            translation_placeholders={
                "host": GATEWAY_HOST,
                "address": address,
                "port": str(GATEWAY_PORT),
                "serial": self.serial,
                "other": self.gateway.other_serial or "none",
            },
        )


type DitraHeatConfigEntry = ConfigEntry[Thermostat]


def certificate_folder(hass: HomeAssistant) -> Path:
    """Where the certificate is kept."""
    return Path(hass.config.path(".storage", DOMAIN))


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the schedule actions."""
    async_setup_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: DitraHeatConfigEntry) -> bool:
    """Start the gateway."""
    thermostat = Thermostat(hass, entry.data[CONF_SERIAL])
    try:
        await thermostat.start()
    except OSError as err:
        raise ConfigEntryNotReady(
            f"Can't listen on port {GATEWAY_PORT}: {err}"
        ) from err
    entry.runtime_data = thermostat
    try:
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    except BaseException:
        await thermostat.stop()
        raise
    entry.async_on_unload(entry.add_update_listener(_reload))

    async def hang_up(_event: Event) -> None:
        await thermostat.stop()

    entry.async_on_unload(
        hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, hang_up)
    )
    return True


async def async_unload_entry(hass: HomeAssistant, entry: DitraHeatConfigEntry) -> bool:
    """Stop the gateway."""
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False
    await entry.runtime_data.stop()
    return True


async def async_remove_entry(hass: HomeAssistant, entry: DitraHeatConfigEntry) -> None:
    """Delete the certificate."""
    await hass.async_add_executor_job(shutil.rmtree, certificate_folder(hass), True)


async def _reload(hass: HomeAssistant, entry: DitraHeatConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)
