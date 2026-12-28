"""A pretend thermostat that connects over real TLS, as the real one does.

STATE_*, TELEMETRY_* and WALL_* are bytes captured from real thermostats, as
published in the tests of peskyAdmin/schluter-local.
"""

import asyncio
import ssl

from custom_components.ditra_heat_local import protocol as p
from custom_components.ditra_heat_local.gateway import read_frame

SERIAL = "1234567"
# Permanent hold at 58 F, with 13.33 C stored as the temporary one.
STATE_HOLD = bytes.fromhex("08c5e4f4920310031a020800220908ea1410809cf692032a0308c8163000")
TELEMETRY_IDLE = bytes.fromhex("08930328017a0e08f10f1000200028003000388c04")
TELEMETRY_HEATING = bytes.fromhex("08ee0f1001200028003000389904")
# Someone sets a temporary hold of 71 F at the wall, and its follow-up.
WALL_STATE = bytes.fromhex(
    "08960328014a1e08cedbf6920310021a020800220908ec2110e0c4f792032a0308c8163000"
)
WALL_INFO = bytes.fromhex("08970328013a1708d0dbf6920330e80738c03e48ec215001581968017064")
HOURS = (6, 9, 12, 13, 17, 22)


def slot(hour: int, temperature: int, active: int = 1, minute: int = 0) -> bytes:
    clock = p.encode(1, hour) + p.encode(2, minute) + p.encode(3, 0)
    # Field 9 is made up: unknown fields have to survive a change.
    return p.encode(1, clock) + p.encode(2, temperature) + p.encode(3, active) + p.encode(9, 7)


def make_schedule() -> bytes:
    """06:00 24 C, 09:00 18 C, 17:00 23 C, 22:00 17 C; the two at noon are off."""
    temps = (2400, 1800, 2000, 1900, 2300, 1700)
    day = b"".join(
        p.encode(2, slot(h, t, int(h not in (12, 13)))) for h, t in zip(HOURS, temps, strict=True)
    )
    week = b"".join(p.encode(1, p.encode(1, n) + day) for n in range(1, 8))
    return p.encode(1, 5000) + p.encode(2, week) + p.encode(8, 3)


def client_context() -> ssl.SSLContext:
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    context.maximum_version = ssl.TLSVersion.TLSv1_2
    context.set_ciphers("AES256-SHA256")
    return context


class FakeThermostat:
    """Keeps state and schedule like the real one, and obeys commands."""

    def __init__(self, port: int, serial: str = SERIAL) -> None:
        self.port, self.serial = port, serial
        self.state, self.schedule = STATE_HOLD, make_schedule()
        self.sequence = 5800
        self.received: list[p.Message] = []
        self.commands: list[p.Message] = []
        self.answer: int | None = 1  # None: stay silent
        self.delay = 0.0
        self.refusals = 0  # how many commands to refuse first
        self.keeps_schedule = False  # pretends to accept a schedule
        self.closed = asyncio.Event()
        self._task: asyncio.Task | None = None

    async def connect(self, login: bool = True) -> None:
        self.reader, self.writer = await asyncio.open_connection(
            "127.0.0.1", self.port, ssl=client_context()
        )
        self.cipher = self.writer.get_extra_info("cipher")
        self.closed = asyncio.Event()
        self._task = asyncio.create_task(self._listen())
        if login:
            await self.login()

    async def login(self) -> None:
        account = p.encode(1, b"user@example.com") + p.encode(2, self.serial.encode())
        self.send(p.encode(5, 1) + p.encode(6, account + p.encode(3, 10207)))
        await self.until(lambda: self.received or self.closed.is_set())

    async def upload(self, target: int = 2888) -> None:
        self.send(p.encode(2, 6) + p.encode(5, 1))
        info = p.encode(2, b"Kitchen Floor") + p.encode(3, b"99999") + p.encode(9, target)
        self.send(
            p.encode(2, 4) + p.encode(5, 1) + p.encode(7, info)
            + p.encode(8, self.schedule) + p.encode(9, self.state)
        )
        self.writer.write(p.frame(TELEMETRY_IDLE))

    def send(self, fields: bytes) -> int:
        self.sequence += 1
        self.writer.write(p.frame(p.encode(1, self.sequence) + fields))
        return self.sequence

    async def _listen(self) -> None:
        try:
            while True:
                message = p.Message(await read_frame(self.reader))
                self.received.append(message)
                if p.STATE in message:
                    self.commands.append(message)
                    asyncio.create_task(self._obey(message))
        except (asyncio.IncompleteReadError, OSError):
            self.closed.set()

    async def _obey(self, message: p.Message) -> None:
        await asyncio.sleep(self.delay)
        if self.answer is None:
            return
        if self.answer == 1:
            self.state = message.content(p.STATE)
            state = p.Message(self.state)
            if (hold := state.sub(5)) and hold.integer(1) % 2:  # as the real one does
                self.state = state.replacing(5, p.encode(1, 1000))
            if not self.keeps_schedule:
                self.schedule = message.content(p.SCHEDULE)
        self.writer.write(
            p.frame(p.encode(1, message.integer(1)) + p.encode(3, self.answer))
        )
        if self.answer == 1 and p.read_state(self.state).mode == 3:
            target = p.Message(self.state).sub(5).integer(1)
            self.send(p.encode(5, 1) + p.encode(7, p.encode(9, target)))
        if self.refusals:
            self.refusals -= 1
            self.answer = 0 if self.refusals else 1

    async def until(self, condition, timeout: float = 5) -> None:
        async with asyncio.timeout(timeout):
            while not condition():
                await asyncio.sleep(0.005)

    async def disconnect(self) -> None:
        self.writer.transport.abort()
        if self._task:
            self._task.cancel()
