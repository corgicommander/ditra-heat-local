from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest

from custom_components.ditra_heat_local import protocol as p

from .fake import (
    STATE_HOLD,
    TELEMETRY_HEATING,
    TELEMETRY_IDLE,
    WALL_INFO,
    WALL_STATE,
    make_schedule,
    slot,
)

H = 3600


def test_real_state_and_telemetry() -> None:
    state = p.read_state(STATE_HOLD)
    assert (state.mode, state.permanent, state.temporary) == (3, 14.44, 13.33)
    assert state.setpoint == 14.44  # 58 F
    wall = p.read_state(p.Message(WALL_STATE).content(9))
    assert wall.mode == 2 and wall.setpoint == 21.66
    assert wall.temporary_until == datetime(2026, 10, 11, 6, tzinfo=UTC)
    assert p.read_target(p.Message(WALL_INFO).sub(7)) == 21.66
    assert p.read_telemetry(p.Message(TELEMETRY_IDLE).sub(15)) == (20.33, False)
    assert p.read_telemetry(p.Message(TELEMETRY_HEATING)) == (20.30, True)


def test_change_writes_only_its_own_hold() -> None:
    old, new = p.Message(STATE_HOLD), p.Message(p.changed_state(STATE_HOLD, 3, 22.5))
    assert new.sub(5).integer(1) == 4500  # 1/200 degC
    assert new.integer(2) == 3
    assert new.integer(1) > old.integer(1)
    for number in (3, 4, 6):
        assert [f.raw for f in new.fields if f.number == number] == [
            f.raw for f in old.fields if f.number == number
        ]


def test_setpoints_are_always_even() -> None:
    """The real thermostat confirms an odd number, and then stores 5 degC."""
    for fahrenheit in range(41, 105):
        for celsius in ((fahrenheit - 32) / 1.8, round((fahrenheit - 32) / 1.8, 2)):
            wire = p.Message(p.changed_state(STATE_HOLD, 3, celsius)).sub(5).integer(1)
            assert wire % 2 == 0
            assert round(wire / 200 * 1.8 + 32) == fahrenheit


def test_same_values_give_the_same_bytes() -> None:
    moment = datetime.fromtimestamp(p.Message(STATE_HOLD).integer(1) + p.EPOCH.timestamp(), UTC)
    assert p.changed_state(STATE_HOLD, 3, 14.44, moment) == STATE_HOLD
    assert p.Message(p.changed_state(STATE_HOLD, 1, None, moment)).content(5) == p.Message(STATE_HOLD).content(5)


def test_schedule_reads_and_changes() -> None:
    data = make_schedule()
    week = p.read_schedule(data)
    assert p.active_events(week[0]) == [(6 * H, 24), (9 * H, 18), (17 * H, 23), (22 * H, 17)]
    changed = p.changed_schedule(data, {5, 6}, [(7 * H + 900, 25.5), (22 * H, 16)])
    new = p.read_schedule(changed)
    assert p.active_events(new[5]) == p.active_events(new[6]) == [(7 * H + 900, 25.5), (22 * H, 16)]
    for day in range(5):
        assert new[day] == week[day]
    # 22:00 kept its place; unknown fields and untouched days survive.
    assert new[5][5].active and new[5][5].seconds == 22 * H
    assert p.Message(changed).integer(8) == 3
    days = lambda d: p.Message(p.Message(d).content(2)).contents(1)  # noqa: E731
    assert days(changed)[:5] == days(data)[:5]
    assert all(p.Message(e).integer(9) == 7 for e in p.Message(days(changed)[5]).contents(2))


@pytest.mark.parametrize(
    "events",
    [[], [(H * i, 20) for i in range(7)], [(H + 60, 20)], [(H, 20), (H, 21)], [(2 * H, 20), (H, 20)], [(24 * H, 20)], [(H, 4)], [(H, 41)]],
)
def test_bad_events(events) -> None:
    with pytest.raises(ValueError):
        p.check_events(events, 5, 40)


def test_current_event() -> None:
    week = p.read_schedule(make_schedule())
    zone = ZoneInfo("Europe/London")
    start, temp = p.scheduled(week, datetime(2026, 12, 28, 10, tzinfo=zone))
    assert (start.hour, temp) == (9, 18)
    # Before the first event, last night's still counts.
    start, temp = p.scheduled(week, datetime(2026, 12, 28, 3, tzinfo=zone))
    assert (start.day, start.hour, temp) == (27, 22, 17)


@pytest.mark.parametrize("data", [b"\x08", b"\x0a\x05ab", b"\x0b", b"\xff" * 12, b"\x02\x00", b"\x0d\x01"])
def test_garbage(data) -> None:
    with pytest.raises(p.ProtocolError):
        p.Message(data)


def test_odd_schedules() -> None:
    for data in (b"", p.encode(2, b""), p.encode(2, p.encode(1, p.encode(1, 1) + p.encode(2, slot(25, 1))))):
        with pytest.raises(p.ProtocolError):
            p.read_schedule(data)


def test_canned_answers_are_well_formed() -> None:
    for data, number in ((p.SUPPORT_FRAME, 18), (p.CONFIGURATION_FRAME, 10)):
        assert data[0] == 8 and data[1] == len(data) - 2
        assert number in p.Message(data[2:])


def test_login_is_never_described() -> None:
    assert p.describe(p.Message(p.encode(1, 1) + p.encode(6, p.encode(1, b"me@example.com")))) == "login"
