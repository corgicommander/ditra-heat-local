import asyncio
import contextlib

import pytest

from custom_components.ditra_heat_local import gateway as g
from custom_components.ditra_heat_local import protocol as p

from .fake import SERIAL, TELEMETRY_IDLE, WALL_INFO, WALL_STATE, FakeThermostat

pytestmark = pytest.mark.usefixtures("socket_enabled")
H = 3600


@pytest.fixture
async def gateway(certificate):
    gw = g.Gateway(SERIAL, lambda: None)
    gw.port = await gw.start(g.server_context(*certificate), 0)
    yield gw
    await gw.stop()


@pytest.fixture
async def device(gateway):
    fake = FakeThermostat(gateway.port)
    await fake.connect()
    await fake.upload()
    await fake.until(lambda: gateway.status.floor is not None)
    yield fake
    await fake.disconnect()


async def test_login_and_uploads(gateway, device) -> None:
    assert device.cipher[0] == "AES256-SHA256"
    login = device.received[0]
    assert login.integer(3) == 1 and login.integer(4) == 1
    assert abs(login.sub(12).integer(1) - p.device_time()) < 5
    await device.until(lambda: len(device.received) == 6)
    kinds = [sorted(m.numbers) for m in device.received]
    assert 18 in kinds[2] and 10 in kinds[4]
    assert [device.received[i].integer(1) for i in (0, 1, 3)] == [5801, 5802, 5803]
    status = gateway.status
    assert status.connected and status.target == 14.44 and status.floor == 20.33


async def test_command(gateway, device) -> None:
    await gateway.set_mode(p.MODE_PERMANENT, 22.5)
    command = device.commands[0]
    assert command.numbers == {1, 5, 8, 9}
    assert p.read_state(device.state).permanent == 22.5
    assert gateway.status.target == 22.5
    await gateway.set_mode(p.MODE_SCHEDULE)
    assert gateway.status.state.mode == 1
    assert p.read_state(device.state).permanent == 22.5


async def test_wall_change_shows(gateway, device) -> None:
    device.writer.write(p.frame(WALL_STATE) + p.frame(WALL_INFO))
    await device.until(lambda: gateway.status.target == 21.66)
    assert gateway.status.state.mode == 2


async def test_late_confirmation_still_counts(gateway, device, monkeypatch) -> None:
    monkeypatch.setattr(g, "CONFIRM_TIMEOUT", 0.05)
    device.delay = 0.2
    with pytest.raises(g.NotConfirmed):
        await gateway.set_mode(p.MODE_PERMANENT, 25)
    assert gateway.status.target == 14.44
    await device.until(lambda: gateway.status.target == 25)


async def test_refused(gateway, device) -> None:
    device.answer = 0
    with pytest.raises(g.Refused):
        await gateway.set_mode(p.MODE_PERMANENT, 25)
    assert gateway.status.target == 14.44


async def test_disconnect_during_command(gateway, device) -> None:
    device.answer = None
    task = asyncio.create_task(gateway.set_mode(p.MODE_PERMANENT, 25))
    await device.until(lambda: device.commands)
    await device.disconnect()
    with pytest.raises(g.NotConfirmed):
        await task
    assert not gateway.status.connected
    with pytest.raises(g.NotConnected):
        await gateway.set_mode(p.MODE_PERMANENT, 25)


async def test_reconnect_replaces_a_dead_link(gateway, device) -> None:
    second = FakeThermostat(gateway.port)
    await second.connect()
    await device.until(device.closed.is_set)
    await second.upload()
    await second.until(lambda: gateway.status.connected)
    await gateway.set_mode(p.MODE_PERMANENT, 21)
    assert second.commands and not device.commands
    await second.disconnect()


async def test_schedule_is_checked_after_reconnect(gateway, device) -> None:
    async def come_back():
        await device.until(device.closed.is_set)
        await device.connect()
        await device.upload()

    back = asyncio.create_task(come_back())
    await gateway.set_schedule({0}, [(6 * H, 25), (21 * H, 16)])
    await back
    assert p.active_events(p.read_schedule(device.schedule)[0]) == [(6 * H, 25), (21 * H, 16)]
    assert p.read_state(device.state).permanent == 14.44


async def test_schedule_that_was_not_stored(gateway, device) -> None:
    device.keeps_schedule = True

    async def come_back():
        await device.until(device.closed.is_set)
        await device.connect()
        await device.upload()

    back = asyncio.create_task(come_back())
    with pytest.raises(g.Refused):
        await gateway.set_schedule({0}, [(6 * H, 25)])
    await back
    assert gateway.status.schedule[0][0].temperature == 24


async def test_other_thermostat_is_turned_away(gateway) -> None:
    other = FakeThermostat(gateway.port, "999")
    await other.connect()
    await other.until(other.closed.is_set)
    assert not other.received and gateway.other_serial == "999"


async def test_nothing_before_login(gateway) -> None:
    fake = FakeThermostat(gateway.port)
    await fake.connect(login=False)
    fake.writer.write(p.frame(TELEMETRY_IDLE))
    await fake.until(fake.closed.is_set)
    assert gateway.status.floor is None


@pytest.mark.parametrize("junk", [b"GET / HTTP/1.1\r\n\r\n", b"\x08\xff\xff\xff\xff\xff", b"\x08\x02\x0b\x00"])
async def test_junk_after_login(gateway, device, junk) -> None:
    device.writer.write(junk)
    await device.until(device.closed.is_set)
    await device.until(lambda: not gateway.status.connected)


async def test_silence_means_offline(certificate, monkeypatch) -> None:
    monkeypatch.setattr(g, "IDLE_TIMEOUT", 0.1)
    gw = g.Gateway(SERIAL, lambda: None)
    port = await gw.start(g.server_context(*certificate), 0)
    fake = FakeThermostat(port)
    await fake.connect()
    await fake.upload()
    await fake.until(lambda: gw.status.connected)
    await fake.until(lambda: not gw.status.connected)
    await gw.stop()


async def test_many_connections_do_not_pile_up(gateway, device) -> None:
    links = []
    for _ in range(12):
        with contextlib.suppress(OSError):
            fake = FakeThermostat(gateway.port)
            await fake.connect(login=False)
            links.append(fake)
    assert gateway._connections <= g.MAX_CONNECTIONS
    await gateway.set_mode(p.MODE_PERMANENT, 20)  # the real one still works
    for link in links:
        await link.disconnect()


async def test_log_has_no_private_data(gateway, device) -> None:
    text = str(gateway.events)
    assert "example.com" not in text and "Kitchen" not in text
    assert SERIAL not in text and "Kitchen".encode().hex() not in text
    assert "99999" not in text and b"99999".hex() not in text


async def test_odd_state_keeps_the_link(gateway, device) -> None:
    device.send(p.encode(9, p.encode(1, 5)))  # no mode
    device.send(p.encode(9, b"\xff"))
    device.send(p.encode(15, p.encode(1, (1 << 64) - 150) + p.encode(2, 1)))
    await device.until(lambda: gateway.status.floor == -1.5)
    assert gateway.status.connected and gateway.status.state.permanent == 14.44
    device.send(p.encode(15, p.encode(1, 65535)))  # a broken sensor
    await device.until(lambda: gateway.status.floor is None)


async def test_hundreds_of_reconnects(gateway) -> None:
    fakes = []
    for _ in range(200):
        fake = FakeThermostat(gateway.port)
        fakes.append(fake)
        await fake.connect()
        await fake.upload()
    await fake.until(lambda: gateway._connections == 1)
    await fake.until(lambda: gateway.status.connected)
    await gateway.set_mode(p.MODE_PERMANENT, 21)
    assert p.read_state(fake.state).permanent == 21
    for fake in fakes:
        await fake.disconnect()


async def test_stop_during_a_command(gateway, device) -> None:
    device.answer = None
    task = asyncio.create_task(gateway.set_mode(p.MODE_PERMANENT, 25))
    await device.until(lambda: device.commands)
    await gateway.stop()
    with pytest.raises(g.GatewayError):
        await task


async def test_wall_change_after_a_command_wins(gateway, device) -> None:
    await gateway.set_mode(p.MODE_PERMANENT, 25)
    device.writer.write(p.frame(WALL_STATE) + p.frame(WALL_INFO))
    await device.until(lambda: gateway.status.target == 21.66)
    # And the next command keeps what was set at the wall.
    await gateway.set_mode(p.MODE_SCHEDULE)
    assert p.read_state(device.state).temporary == 21.66


async def test_shows_what_the_thermostat_really_holds(gateway, device, monkeypatch, caplog) -> None:
    monkeypatch.setattr(p, "setpoint_to_wire", lambda celsius: 3111)
    await gateway.set_mode(p.MODE_PERMANENT, 15.555)
    await device.until(lambda: gateway.status.target == 5)
    assert gateway.status.state.permanent == 5 and "not the" in caplog.text


async def test_one_refusal_is_tried_again(gateway, device) -> None:
    device.answer, device.refusals = 0, 1
    await gateway.set_mode(p.MODE_PERMANENT, 25)
    assert len(device.commands) == 2 and p.read_state(device.state).permanent == 25
