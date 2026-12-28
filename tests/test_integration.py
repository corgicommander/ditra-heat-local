import asyncio
from datetime import timedelta
from unittest.mock import patch

import pytest
from homeassistant.config_entries import SOURCE_USER, ConfigEntryState
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr, entity_registry as er, issue_registry as ir
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_system import US_CUSTOMARY_SYSTEM
from pytest_homeassistant.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

import custom_components.ditra_heat_local as integration
from custom_components.ditra_heat_local import climate, protocol as p
from custom_components.ditra_heat_local.const import DOMAIN
from custom_components.ditra_heat_local.diagnostics import (
    async_get_config_entry_diagnostics,
)

from .fake import SERIAL, TELEMETRY_HEATING, FakeThermostat

pytestmark = pytest.mark.usefixtures("socket_enabled")
CLIMATE = "climate.bathroom"


@pytest.fixture
async def entry(hass, certificate, monkeypatch):
    hass.config.units = US_CUSTOMARY_SYSTEM
    monkeypatch.setattr(integration, "GATEWAY_PORT", 0)
    monkeypatch.setattr(integration, "ensure_certificate", lambda folder: certificate)
    entry = MockConfigEntry(domain=DOMAIN, title="Bathroom", data={"serial": SERIAL}, unique_id=SERIAL)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    yield entry
    if entry.state is ConfigEntryState.LOADED:
        await hass.config_entries.async_unload(entry.entry_id)


@pytest.fixture
async def device(hass, entry):
    gateway = entry.runtime_data.gateway
    fake = FakeThermostat(gateway._server.sockets[0].getsockname()[1])
    await fake.connect()
    await fake.upload()
    await fake.until(lambda: gateway.status.floor is not None)
    await hass.async_block_till_done()
    yield fake
    await fake.disconnect()


async def act(hass, service, domain="climate", **data):
    return await hass.services.async_call(domain, service, {"entity_id": CLIMATE, **data}, blocking=True)


async def test_shows_and_controls(hass, entry, device, caplog) -> None:
    state = hass.states.get(CLIMATE)
    assert state.state == "heat"
    assert state.attributes["temperature"] == 58
    assert state.attributes["current_temperature"] == 69
    assert state.attributes["hvac_action"] == "idle"
    assert (state.attributes["min_temp"], state.attributes["max_temp"]) == (41, 104)
    assert state.attributes["regulation_mode"] == "permanent_hold"

    for fahrenheit in range(41, 105):  # what you ask for is what you get
        await act(hass, "set_temperature", temperature=fahrenheit)
        assert hass.states.get(CLIMATE).attributes["temperature"] == fahrenheit
    await act(hass, "set_temperature", temperature=72)
    assert p.read_state(device.state).permanent == pytest.approx(22.22, abs=0.01)

    await act(hass, "turn_off")
    assert hass.states.get(CLIMATE).state == "off"
    assert p.read_state(device.state).permanent == 5
    await act(hass, "set_hvac_mode", hvac_mode="heat")
    assert hass.states.get(CLIMATE).attributes["temperature"] == 72
    await act(hass, "turn_on")
    assert hass.states.get(CLIMATE).state == "auto"
    assert "deprecated" not in caplog.text

    device.send(p.encode(5, 1) + p.encode(15, TELEMETRY_HEATING))
    await device.until(lambda: entry.runtime_data.gateway.status.heating)
    await hass.async_block_till_done()
    assert hass.states.get("binary_sensor.bathroom_heating").state == "on"
    assert hass.states.get(CLIMATE).attributes["hvac_action"] == "heating"


async def test_target_follows_the_schedule(hass, entry, device, monkeypatch) -> None:
    await hass.config.async_set_time_zone("Europe/London")
    await act(hass, "set_hvac_mode", hvac_mode="auto")
    clock = lambda text: monkeypatch.setattr(  # noqa: E731
        climate.dt_util, "now", lambda: dt_util.parse_datetime(text).astimezone(dt_util.get_default_time_zone())
    )
    clock("2026-12-28 10:00:00+00:00")  # 10:00: 18 C since 09:00
    entry.runtime_data.gateway._on_update()
    assert hass.states.get(CLIMATE).attributes["temperature"] == 64
    clock("2026-12-28 17:30:00+00:00")  # 17:30: 23 C
    entry.runtime_data.gateway._on_update()
    assert hass.states.get(CLIMATE).attributes["temperature"] == 73


async def test_limits(hass, entry, device) -> None:
    for bad in (40, 105):
        with pytest.raises(ServiceValidationError):
            await act(hass, "set_temperature", temperature=bad)
    with pytest.raises(ServiceValidationError):
        await act(hass, "set_temperature", temperature=70, hvac_mode="auto")
    assert not device.commands


async def test_schedule_actions(hass, entry, device) -> None:
    async def get():
        found = await hass.services.async_call(
            DOMAIN, "get_schedule", {"entity_id": CLIMATE}, blocking=True, return_response=True
        )
        return found[CLIMATE]

    assert (await get())["mon"][0] == {"time": "06:00", "temperature": 75.2}

    async def come_back():
        await device.until(device.closed.is_set)
        await device.connect()
        await device.upload()

    back = asyncio.create_task(come_back())
    events = [{"time": "05:30", "temperature": 78}, {"time": "20:00", "temperature": 60}]
    await act(hass, "set_schedule", DOMAIN, days=["sat", "sun"], events=events)
    await back
    week = await get()
    assert week["sat"] == week["sun"] == events
    assert week["mon"][0]["temperature"] == 75.2
    with pytest.raises(ServiceValidationError):
        await act(hass, "set_schedule", DOMAIN, days=["sat"], events=[{"time": "05:31", "temperature": 78}])


async def test_offline(hass, entry, device) -> None:
    await device.disconnect()
    await device.until(lambda: not entry.runtime_data.gateway.status.connected)
    await hass.async_block_till_done()
    assert hass.states.get(CLIMATE).state == "unavailable"
    assert hass.states.get("binary_sensor.bathroom_connectivity").state == "off"
    assert not ir.async_get(hass).issues
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=601))
    await hass.async_block_till_done()
    assert (DOMAIN, "thermostat_offline") in ir.async_get(hass).issues
    await device.connect()
    await device.upload()
    await device.until(lambda: entry.runtime_data.gateway.status.connected)
    await hass.async_block_till_done()
    assert not ir.async_get(hass).issues
    assert hass.states.get(CLIMATE).state == "heat"


async def test_error_reaches_the_user(hass, entry, device) -> None:
    device.answer = 0
    with pytest.raises(HomeAssistantError, match="refused"):
        await act(hass, "set_temperature", temperature=70)


async def test_reload_and_unload(hass, entry, device) -> None:
    assert await hass.config_entries.async_reload(entry.entry_id)
    await device.until(device.closed.is_set)
    gateway = entry.runtime_data.gateway
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert gateway._server is None


async def test_port_in_use(hass, entry, monkeypatch) -> None:
    await hass.config_entries.async_unload(entry.entry_id)
    with patch.object(integration.Gateway, "start", side_effect=OSError("in use")):
        await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_RETRY


async def test_diagnostics(hass, entry, device) -> None:
    text = str(await async_get_config_entry_diagnostics(hass, entry))
    assert "telemetry" in text
    assert SERIAL not in text and "example.com" not in text and "Kitchen" not in text


async def test_config_and_options_flow(hass, monkeypatch, certificate) -> None:
    hass.config.units = US_CUSTOMARY_SYSTEM
    flow = hass.config_entries.flow
    result = await flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await flow.async_configure(result["flow_id"], {"name": "Bath", "serial": "12a"})
    assert result["errors"] == {"serial": "invalid_serial"}
    monkeypatch.setattr(integration, "GATEWAY_PORT", 0)
    monkeypatch.setattr(integration, "ensure_certificate", lambda folder: certificate)
    result = await flow.async_configure(result["flow_id"], {"name": "Bath", "serial": " 1234567 "})
    assert result["type"] == "create_entry" and result["data"] == {"serial": "1234567"}
    await hass.async_block_till_done()
    entry = result["result"]
    options = hass.config_entries.options
    result = await options.async_init(entry.entry_id)
    result = await options.async_configure(result["flow_id"], {"max_temp": 85})
    await hass.async_block_till_done()
    assert entry.options["max_temp"] == pytest.approx(29.44)
    await hass.config_entries.async_unload(entry.entry_id)


async def test_home_assistant_stopping_hangs_up(hass, entry, device) -> None:
    hass.bus.async_fire("homeassistant_stop")
    await device.until(device.closed.is_set)
    await hass.async_block_till_done()
    assert entry.runtime_data.gateway._server is None


async def test_nothing_connects_out(hass, entry, device) -> None:
    """Watch every socket call of the process while everything is used."""
    import sys

    seen, watching = [], True

    def hook(event, args):
        if watching and event in ("socket.connect", "socket.getaddrinfo", "socket.gethostbyname", "socket.sendto"):
            seen.append((event, args[1:] if event == "socket.connect" else args))

    sys.addaudithook(hook)
    await act(hass, "set_temperature", temperature=70)
    await act(hass, "set_hvac_mode", hvac_mode="auto")
    await act(hass, "turn_off")
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    watching = False
    assert not seen


@pytest.fixture
def no_port(monkeypatch, certificate):
    monkeypatch.setattr(integration, "GATEWAY_PORT", 0)
    monkeypatch.setattr(integration, "ensure_certificate", lambda folder: certificate)


def suggested(result) -> dict:
    return {
        str(key): (key.description or {}).get("suggested_value")
        for key in result["data_schema"].schema
    }


async def finish(hass, result, answers):
    result = await hass.config_entries.flow.async_configure(result["flow_id"], answers)
    if result["type"] == "create_entry":
        await hass.async_block_till_done()
        await hass.config_entries.async_unload(result["result"].entry_id)
    return result


async def test_takes_the_serial_from_the_builtin_integration(hass, no_port) -> None:
    old = er.async_get(hass).async_get_or_create(
        "climate", "schluter", "7654321", original_name="Bathroom"
    )
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["step_id"] == "migrate"
    assert suggested(result) == {"serial": "7654321", "name": "Bathroom"}
    result = await finish(hass, result, {"serial": "7654321", "name": "Bathroom"})
    assert (result["title"], result["data"]) == ("Bathroom", {"serial": "7654321"})
    # The old one is left alone.
    assert er.async_get(hass).async_get(old.entity_id) == old


async def test_choose_between_cloud_thermostats(hass, no_port) -> None:
    other = MockConfigEntry(domain="schluter_ditra_heat")
    other.add_to_hass(hass)
    entities = er.async_get(hass)
    for serial, name in (("111", "Bath"), ("222", "Kitchen")):
        device = dr.async_get(hass).async_get_or_create(
            config_entry_id=other.entry_id, identifiers={("schluter_ditra_heat", serial)}, name=name
        )
        entities.async_get_or_create(
            "climate", "schluter_ditra_heat", serial, config_entry=other, device_id=device.id
        )
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert suggested(result) == {"serial": None, "name": None}
    options = result["data_schema"].schema["serial"].config["options"]
    assert [o["label"] for o in options] == ["Bath (111)", "Kitchen (222)"]
    result = await finish(hass, result, {"serial": "not a number"})
    assert result["errors"] == {"serial": "invalid_serial"} and result["step_id"] == "migrate"
    result = await finish(hass, result, {"serial": "222"})  # no name: keeps the one it has
    assert (result["title"], result["data"]) == ("Kitchen", {"serial": "222"})


async def test_other_entities_are_not_offered(hass) -> None:
    entities = er.async_get(hass)
    entities.async_get_or_create("climate", "ecobee", "123456")
    entities.async_get_or_create("binary_sensor", "schluter_ditra_heat", "123456")
    entities.async_get_or_create("climate", "schluter", "not-a-serial")
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["step_id"] == "user"
