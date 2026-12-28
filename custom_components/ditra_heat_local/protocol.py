"""Messages between a DITRA-HEAT-E-WiFi (OJ WG4) thermostat and its gateway.

Pure functions, no I/O. There is no published specification. What is known was
worked out by peskyAdmin/schluter-local and robbinjanssen/
python-ojmicroline-thermostat (both MIT, see NOTICE.md).

A frame is the byte 0x08, the length as a varint, and a protobuf message.
Field 1 is a sequence number; an acknowledgement repeats it with field 3 = 1.

Scales differ by place: hold setpoints are 1/200 degC, while the floor
temperature and the schedule are 1/100 degC. Everything leaves this module in
degrees Celsius. Times on the wire are seconds since 2000-01-01 UTC.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from itertools import combinations

FRAME_START = 0x08
MAX_FRAME = 64 * 1024  # real ones are under 1 KB

SEQUENCE, KIND, ACKNOWLEDGED, LOGIN = 1, 2, 3, 6
INFO, SCHEDULE, STATE, TELEMETRY = 7, 8, 9, 15
KIND_FULL_UPLOAD, KIND_SETTINGS_UPLOAD = 4, 6

MODE_SCHEDULE, MODE_TEMPORARY, MODE_PERMANENT, MODE_VACATION = 1, 2, 3, 4
MODE_NAMES = {
    MODE_SCHEDULE: "schedule",
    MODE_TEMPORARY: "temporary_hold",
    MODE_PERMANENT: "permanent_hold",
    MODE_VACATION: "vacation",
}
# Each hold keeps its setpoint in a field of its own. Written to the other one,
# the thermostat changes mode but keeps its old setpoint.
_HOLD_FIELD = {MODE_TEMPORARY: 4, MODE_PERMANENT: 5}

SETPOINT_SCALE = 200
CENTI = 100
EPOCH = datetime(2000, 1, 1, tzinfo=UTC)

SLOTS = 6
DAY_SECONDS = 86400
SLOT_STEP = 900

# What the maker's server answers to the two uploads that follow a login, for
# Schluter thermostats: a support phone card and the preset limits. The
# thermostat wants an answer; these hold nothing about an account or device.
SUPPORT_FRAME = bytes.fromhex(
    "08540800280192014d437573746f6d657220536572766963650a5553413a20312d"
    "3830302d3437322d343538380a43616e6164613a20312d3830302d3636372d3837"
    "34360a696e666f407363686c757465722e636f6d"
)
CONFIGURATION_FRAME = bytes.fromhex(
    "08360801280152300a0a0802108c1f18e820200a0a0a080310bc1418cc3a20010a"
    "0a0804108014188c47200a0a0a080110941918a43f200a"
)


class ProtocolError(ValueError):
    """A message that can't be understood."""


# --- protobuf -----------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class Field:
    """One field as it was on the wire."""

    number: int
    value: int | bytes
    raw: bytes


def varint(value: int) -> bytes:
    """Encode a non-negative integer."""
    if value < 0:
        raise ValueError("negative varint")
    out = bytearray()
    while value > 0x7F:
        out.append(value & 0x7F | 0x80)
        value >>= 7
    out.append(value)
    return bytes(out)


def _read_varint(data: bytes, at: int) -> tuple[int, int]:
    value = 0
    for shift in range(0, 70, 7):
        if at >= len(data):
            raise ProtocolError("truncated varint")
        byte = data[at]
        at += 1
        value |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return value, at
    raise ProtocolError("varint too long")


def encode(number: int, value: int | bytes) -> bytes:
    """Encode one field."""
    if isinstance(value, int):
        return varint(number << 3) + varint(value)
    return varint(number << 3 | 2) + varint(len(value)) + value


class Message:
    """A parsed message that gives back every byte it doesn't change."""

    def __init__(self, data: bytes) -> None:
        self.data = data
        self.fields: list[Field] = []
        at = 0
        while at < len(data):
            start = at
            tag, at = _read_varint(data, at)
            value: int | bytes
            match tag & 7:
                case 0:
                    value, at = _read_varint(data, at)
                case 1 | 2 | 5 as wire:
                    if wire == 2:
                        size, at = _read_varint(data, at)
                    else:
                        size = 8 if wire == 1 else 4
                    value = data[at : at + size]
                    at += size
                    if at > len(data):
                        raise ProtocolError("truncated field")
                case wire:
                    raise ProtocolError(f"wire type {wire}")
            if not tag >> 3:
                raise ProtocolError("field 0")
            self.fields.append(Field(tag >> 3, value, data[start:at]))

    def __contains__(self, number: int) -> bool:
        return any(field.number == number for field in self.fields)

    @property
    def numbers(self) -> set[int]:
        """The numbers of the fields that are there."""
        return {field.number for field in self.fields}

    def integer(self, number: int) -> int | None:
        """The last varint with this number, as protobuf has it."""
        for field in reversed(self.fields):
            if field.number == number and isinstance(field.value, int):
                return field.value
        return None

    def content(self, number: int) -> bytes | None:
        """The last length-delimited value with this number."""
        for field in reversed(self.fields):
            if field.number == number and isinstance(field.value, bytes):
                return field.value
        return None

    def contents(self, number: int) -> list[bytes]:
        """Every length-delimited value with this number."""
        return [
            field.value
            for field in self.fields
            if field.number == number and isinstance(field.value, bytes)
        ]

    def sub(self, number: int) -> Message | None:
        """The message inside a field."""
        content = self.content(number)
        return None if content is None else Message(content)

    def replacing(self, number: int, *values: int | bytes) -> bytes:
        """This message with the occurrences of a field replaced, in place.

        All other bytes stay exactly as they were.
        """
        out, pending = b"", list(values)
        for field in self.fields:
            if field.number != number:
                out += field.raw
            elif pending:
                out += encode(number, pending.pop(0))
        return out + b"".join(encode(number, value) for value in pending)


def frame(body: bytes) -> bytes:
    """Wrap a message for the wire."""
    return bytes([FRAME_START]) + varint(len(body)) + body


# --- time ---------------------------------------------------------------------
def device_time(moment: datetime | None = None) -> int:
    """A moment as the thermostat counts time."""
    return int(((moment or datetime.now(UTC)) - EPOCH).total_seconds())


# --- what the thermostat tells ------------------------------------------------
@dataclass(frozen=True, slots=True)
class State:
    """Mode and stored holds, from field 9."""

    mode: int
    temporary: float | None
    temporary_until: datetime | None
    permanent: float | None

    @property
    def setpoint(self) -> float | None:
        """The setpoint of the hold that is on; None in the other modes."""
        return {
            MODE_TEMPORARY: self.temporary,
            MODE_PERMANENT: self.permanent,
        }.get(self.mode)


def login_serial(message: Message) -> str | None:
    """The serial number in a login; None when the message isn't one."""
    login = message.sub(LOGIN)
    serial = None if login is None else login.content(2)
    return serial.decode("ascii", "replace") if serial else None


def read_state(data: bytes) -> State:
    """Read field 9."""
    message = Message(data)
    mode = message.integer(2)
    if mode is None:
        raise ProtocolError("state without a mode")
    setpoints: dict[int, float | None] = {}
    until = None
    for hold_mode, number in _HOLD_FIELD.items():
        hold = message.sub(number)
        value = None if hold is None else hold.integer(1)
        setpoints[hold_mode] = None if value is None else value / SETPOINT_SCALE
        if hold is not None and hold_mode == MODE_TEMPORARY and (end := hold.integer(2)):
            try:
                until = EPOCH + timedelta(seconds=end)
            except OverflowError:
                until = None
    return State(mode, setpoints[MODE_TEMPORARY], until, setpoints[MODE_PERMANENT])


def read_target(info: Message) -> float | None:
    """The setpoint the thermostat aims for right now, from field 7."""
    value = info.integer(9)
    return None if value is None else value / SETPOINT_SCALE


def read_telemetry(telemetry: Message) -> tuple[float | None, bool | None]:
    """Floor temperature and whether the floor is heating, from field 15."""
    floor, heating = telemetry.integer(1), telemetry.integer(2)
    if floor is not None and floor >= 1 << 63:  # a negative number
        floor -= 1 << 64
    if floor is not None and not -40 * CENTI <= floor <= 100 * CENTI:
        floor = None  # a broken sensor, not a floor
    return (
        None if floor is None else floor / CENTI,
        None if heating is None else bool(heating),
    )


# --- what we tell the thermostat ----------------------------------------------
def acknowledgement(sequence: int) -> bytes:
    """Confirm a message."""
    return encode(SEQUENCE, sequence) + encode(ACKNOWLEDGED, 1)


def login_answer(sequence: int, moment: datetime | None = None) -> bytes:
    """Confirm a login, which also sets the thermostat's clock."""
    return (
        acknowledgement(sequence)
        + encode(4, 1)
        + encode(12, encode(1, device_time(moment)))
    )


def setpoint_to_wire(celsius: float) -> int:
    """A setpoint in 1/200 degC, but always a whole 1/100, so an even number.

    Seen on a real thermostat (2026-12-27): it confirms an odd number like any
    other, and then stores 5 degC instead.
    """
    return round(celsius * CENTI) * 2


def changed_state(
    data: bytes,
    mode: int,
    setpoint: float | None = None,
    moment: datetime | None = None,
) -> bytes:
    """The thermostat's own state with a new mode, setpoint and time."""
    data = Message(data).replacing(1, device_time(moment))
    data = Message(data).replacing(2, mode)
    if setpoint is not None and (number := _HOLD_FIELD.get(mode)):
        message = Message(data)
        hold = message.sub(number) or Message(b"")
        data = message.replacing(
            number, hold.replacing(1, setpoint_to_wire(setpoint))
        )
    return data


def command(sequence: int, state: bytes, schedule: bytes | None) -> bytes:
    """Tell the thermostat to take over a state and schedule."""
    message = encode(SEQUENCE, sequence) + encode(5, 1)
    if schedule is not None:
        message += encode(SCHEDULE, schedule)
    return message + encode(STATE, state)


# --- schedule -----------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class Slot:
    """One of the six places in a day."""

    seconds: int  # since midnight
    temperature: float
    active: bool


type Week = dict[int, list[Slot]]  # 0 is Monday
type Event = tuple[int, float]  # seconds since midnight, temperature


def _read_slot(data: bytes) -> Slot:
    event = Message(data)
    clock = event.sub(1)
    if clock is None:
        raise ProtocolError("schedule event without a time")
    hour, minute, second = (clock.integer(number) or 0 for number in (1, 2, 3))
    active = event.integer(3) or 0
    if hour > 23 or minute > 59 or second > 59 or active > 1:
        raise ProtocolError("schedule event out of range")
    return Slot(
        hour * 3600 + minute * 60 + second,
        (event.integer(2) or 0) / CENTI,
        bool(active),
    )


def read_schedule(data: bytes) -> Week:
    """Read field 8. Anything but seven days of six events is refused."""
    week = Message(data).sub(2)
    if week is None:
        raise ProtocolError("schedule without a week")
    days: Week = {}
    for content in week.contents(1):
        day = Message(content)
        number = day.integer(1)
        slots = [_read_slot(event) for event in day.contents(2)]
        if number is None or not 1 <= number <= 7 or number - 1 in days:
            raise ProtocolError("schedule with an odd day")
        if len(slots) != SLOTS:
            raise ProtocolError("schedule of an unknown shape")
        days[number - 1] = slots
    if len(days) != 7:
        raise ProtocolError("schedule without seven days")
    return dict(sorted(days.items()))


def active_events(slots: Iterable[Slot]) -> list[Event]:
    """The events of a day that count, in order."""
    return sorted((slot.seconds, slot.temperature) for slot in slots if slot.active)


def check_events(events: Sequence[Event], low: float, high: float) -> None:
    """Refuse events the thermostat can't store."""
    if not 1 <= len(events) <= SLOTS:
        raise ValueError(f"A day needs 1 to {SLOTS} events.")
    previous = -1
    for seconds, temperature in events:
        clock = f"{seconds // 3600:02d}:{seconds % 3600 // 60:02d}"
        if not 0 <= seconds < DAY_SECONDS or seconds % SLOT_STEP:
            raise ValueError(f"{clock}: times must be on a quarter of an hour.")
        if seconds <= previous:
            raise ValueError(f"{clock}: events must be in order, each at its own time.")
        if not low - 0.005 <= temperature <= high + 0.005:
            raise ValueError(f"{clock}: the temperature is outside the limits.")
        previous = seconds


def _changed_event(data: bytes, event: Event | None) -> bytes:
    if event is None:  # switched off; keeps its time and temperature
        return Message(data).replacing(3, 0)
    seconds, temperature = event
    clock = Message(data).content(1) or b""
    for number, value in (
        (1, seconds // 3600),
        (2, seconds % 3600 // 60),
        (3, seconds % 60),
    ):
        clock = Message(clock).replacing(number, value)
    data = Message(data).replacing(1, clock)
    data = Message(data).replacing(2, round(temperature * CENTI))
    return Message(data).replacing(3, 1)


def _places(slots: Sequence[Slot], events: Sequence[Event]) -> tuple[int, ...]:
    """Which places to use: the first always, then those that change least."""

    def score(places: tuple[int, ...]) -> int:
        return sum(
            2 * (slots[place].seconds == event[0]) + slots[place].active
            for place, event in zip(places, events, strict=True)
        )

    choices = combinations(range(1, SLOTS), len(events) - 1)
    return max(((0, *rest) for rest in choices), key=score)


def changed_schedule(
    data: bytes,
    days: Iterable[int],
    events: Sequence[Event],
    moment: datetime | None = None,
) -> bytes:
    """The thermostat's own schedule with the events of some days replaced."""
    current = read_schedule(data)
    chosen = set(days)

    def change(content: bytes) -> bytes:
        day = Message(content)
        number = (day.integer(1) or 0) - 1
        if number not in chosen:
            return content
        placed = dict(zip(_places(current[number], events), events, strict=True))
        return day.replacing(
            2,
            *(
                _changed_event(event, placed.get(place))
                for place, event in enumerate(day.contents(2))
            ),
        )

    schedule = Message(data)
    week = Message(schedule.content(2) or b"")
    data = schedule.replacing(2, week.replacing(1, *map(change, week.contents(1))))
    return Message(data).replacing(1, device_time(moment))


def scheduled(week: Week, now: datetime) -> tuple[datetime, float] | None:
    """When the current event of a schedule began, and its temperature."""
    for back in range(8):
        date = now.date() - timedelta(days=back)
        for seconds, temperature in reversed(active_events(week[date.weekday()])):
            start = datetime(date.year, date.month, date.day, tzinfo=now.tzinfo)
            start = start.replace(hour=seconds // 3600, minute=seconds % 3600 // 60)
            if start <= now:
                return start, temperature
    return None


# --- for logs and diagnostics --------------------------------------------------
def describe(message: Message) -> str:
    """One line about a message. Never shows a login, which holds an email."""
    if LOGIN in message:
        return "login"
    parts = [f"seq={message.integer(SEQUENCE)}"]
    parts.append("fields=" + ",".join(map(str, sorted(message.numbers))))
    if (kind := message.integer(KIND)) is not None:
        parts.append(f"kind={kind}")
    if (answer := message.integer(ACKNOWLEDGED)) is not None:
        parts.append(f"answer={answer}")

    def show(number: int, decode: Callable[[Message], str]) -> None:
        try:
            if (sub := message.sub(number)) is not None:
                parts.append(decode(sub))
        except ValueError:
            parts.append(f"{number}=undecodable")

    def fields(sub: Message, *, text: bool = True) -> str:
        def value(content: int | bytes) -> str:
            if isinstance(content, int):
                return str(content)
            return content.hex() if text else f"<{len(content)} bytes>"

        return " ".join(f"{f.number}:{value(f.value)}" for f in sub.fields)

    # The device info holds the room's name, and a text that looks like a
    # postal code. People attach this to public bug reports.
    show(INFO, lambda sub: f"info[{fields(sub, text=False)}]")
    show(STATE, lambda sub: f"state[{fields(sub)}]")
    show(TELEMETRY, lambda sub: f"telemetry[{fields(sub)}]")
    return " ".join(parts)
