"""The gateway the thermostat connects to.

It only listens. There is no code here, or anywhere in this integration, that
opens a connection to anything.

Timing that was seen on real thermostats, and that this relies on
(python-ojmicroline-thermostat, docs/device-protocol.md):

- a login must be answered at once; after about 3 seconds it's too late;
- the floor temperature comes once a minute, and has to be confirmed;
- a command is usually confirmed within 3 seconds, but it can take over 30,
  because the Wi-Fi module sleeps. A late confirmation still counts;
- a changed schedule is confirmed but only shown in the upload after the next
  login, about a minute after the connection is closed.
"""

from __future__ import annotations

import asyncio
import logging
import ssl
from collections import deque
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from enum import Enum

from . import protocol as p

_LOGGER = logging.getLogger(__name__)

LOGIN_TIMEOUT = 30
IDLE_TIMEOUT = 100  # a once-a-minute report that is 40 seconds late
WRITE_TIMEOUT = 20
CONFIRM_TIMEOUT = 40
UPLOAD_TIMEOUT = 180
MAX_CONNECTIONS = 8
# The two canned answers use 0 and 1; stay well clear of those.
FIRST_SEQUENCE = 101


class GatewayError(Exception):
    """A change that didn't happen, or can't be shown to have happened."""


class NotConnected(GatewayError):
    """The thermostat isn't there."""


class NotConfirmed(GatewayError):
    """The thermostat didn't confirm in time."""


class Refused(GatewayError):
    """The thermostat said no, or holds something else than it was sent."""


class _Outcome(Enum):
    ACCEPTED = "accepted"
    REFUSED = "refused"
    LOST = "lost"


@dataclass(slots=True)
class _Pending:
    state: bytes
    schedule: bytes | None
    done: asyncio.Future[_Outcome]


@dataclass(slots=True)
class Status:
    """What the thermostat last told us."""

    connected: bool = False
    state: p.State | None = None
    target: float | None = None
    target_at: datetime | None = None
    floor: float | None = None
    heating: bool | None = None
    schedule: p.Week | None = None


class _Session:
    """One logged-in connection."""

    def __init__(self, writer: asyncio.StreamWriter) -> None:
        self.writer = writer
        self.state: bytes | None = None
        self.schedule: bytes | None = None
        self.pending: dict[int, _Pending] = {}

    async def send(self, body: bytes) -> None:
        self.writer.write(p.frame(body))
        await self.flush()

    async def flush(self) -> None:
        async with asyncio.timeout(WRITE_TIMEOUT):
            await self.writer.drain()

    def end(self) -> None:
        for pending in self.pending.values():
            if not pending.done.done():
                pending.done.set_result(_Outcome.LOST)
        self.pending.clear()


async def read_frame(reader: asyncio.StreamReader) -> bytes:
    """Read one message."""
    if (await reader.readexactly(1))[0] != p.FRAME_START:
        raise p.ProtocolError("not a frame")
    size = 0
    for shift in range(0, 28, 7):
        byte = (await reader.readexactly(1))[0]
        size |= (byte & 0x7F) << shift
        if not byte & 0x80:
            break
    else:
        raise p.ProtocolError("frame length too long")
    if size > p.MAX_FRAME:
        raise p.ProtocolError("frame too large")
    return await reader.readexactly(size)


def server_context(certificate: str, key: str) -> ssl.SSLContext:
    """TLS as the thermostat speaks it: 1.2, usually with AES256-SHA256."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.set_ciphers("AES256-SHA256:AES128-SHA256:AES256-SHA:AES128-SHA:DEFAULT")
    context.load_cert_chain(certificate, key)
    return context


class Gateway:
    """Serves one thermostat."""

    def __init__(self, serial: str, on_update: Callable[[], None]) -> None:
        self.serial = serial
        self.status = Status()
        self.other_serial: str | None = None
        self.events: deque[tuple[str, str]] = deque(maxlen=300)
        self._on_update = on_update
        self._server: asyncio.Server | None = None
        self._session: _Session | None = None
        self._connections = 0
        self._sequence = FIRST_SEQUENCE - 1
        self._lock = asyncio.Lock()
        self._upload: asyncio.Future[p.Week | None] | None = None

    # --- lifecycle ------------------------------------------------------------
    async def start(self, context: ssl.SSLContext, port: int) -> int:
        """Listen, and return the port."""
        self._server = await asyncio.start_server(
            self._handle,
            "0.0.0.0",
            port,
            ssl=context,
            ssl_handshake_timeout=15,
            ssl_shutdown_timeout=3,
        )
        bound: int = self._server.sockets[0].getsockname()[1]
        return bound

    async def stop(self) -> None:
        """Hang up and stop listening."""
        server, self._server = self._server, None
        if server is None:
            return
        server.close()
        server.abort_clients()
        try:
            async with asyncio.timeout(5):
                await server.wait_closed()
        except TimeoutError:
            _LOGGER.debug("The gateway took too long to close")

    def _note(self, what: str) -> None:
        self.events.append((datetime.now(UTC).isoformat(timespec="milliseconds"), what))
        _LOGGER.debug("%s", what)

    # --- the thermostat's side --------------------------------------------------
    async def _handle(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        if self._connections >= MAX_CONNECTIONS:
            writer.transport.abort()
            return
        self._connections += 1
        session: _Session | None = None
        try:
            session = await self._login(reader, writer)
            if session is not None:
                while True:
                    async with asyncio.timeout(IDLE_TIMEOUT):
                        body = await read_frame(reader)
                    await self._receive(session, p.Message(body))
        except (asyncio.IncompleteReadError, OSError) as err:
            # TimeoutError is an OSError too.
            self._note(f"connection ended: {type(err).__name__}")
        except p.ProtocolError as err:
            self._note(f"connection dropped: {err}")
        except Exception:
            _LOGGER.exception("Unexpected error while serving the thermostat")
        finally:
            self._connections -= 1
            writer.transport.abort()
            if session is not None:
                session.end()
                if self._session is session:
                    self._session = None
                    self._offline()

    async def _login(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> _Session | None:
        async with asyncio.timeout(LOGIN_TIMEOUT):
            message = p.Message(await read_frame(reader))
        serial = p.login_serial(message)
        sequence = message.integer(p.SEQUENCE)
        if serial is None or sequence is None:
            raise p.ProtocolError("the first message was not a login")
        if serial != self.serial:
            if serial != self.other_serial and serial.isdigit() and len(serial) < 20:
                self.other_serial = serial
                _LOGGER.warning(
                    "A thermostat with serial number %s connected, but this is set "
                    "up for another one; it was turned away",
                    serial,
                )
            raise p.ProtocolError("login of another thermostat")
        session = _Session(writer)
        await session.send(p.login_answer(sequence))
        if self._session is not None:
            # The thermostat has one connection, so the old one is dead.
            self._session.end()
            self._session.writer.transport.abort()
        self._session = session
        if self.status.connected:  # until it has told its state again
            self._offline()
        self._note("thermostat logged in")
        return session

    async def _receive(self, session: _Session, message: p.Message) -> None:
        self._note(f"from thermostat: {p.describe(message)}")
        if p.LOGIN in message:
            raise p.ProtocolError("second login")
        sequence = message.integer(p.SEQUENCE)
        if message.numbers <= {p.SEQUENCE, p.ACKNOWLEDGED, 5}:
            if p.ACKNOWLEDGED in message and sequence is not None:
                self._confirmed(session, sequence, message.integer(p.ACKNOWLEDGED))
                return
        # Confirm before anything else: an unconfirmed report is sent again
        # and again, and then the thermostat hangs up.
        if sequence is not None:
            session.writer.write(p.frame(p.acknowledgement(sequence)))
        kind = message.integer(p.KIND)
        if kind == p.KIND_SETTINGS_UPLOAD:
            session.writer.write(p.SUPPORT_FRAME)
        elif kind == p.KIND_FULL_UPLOAD:
            session.writer.write(p.CONFIGURATION_FRAME)
        await session.flush()
        if self._session is session:
            try:
                self._learn(session, message)
            except p.ProtocolError as err:
                # Hanging up would only make it log in and say the same again.
                self._note(f"not understood: {err}")

    def _offline(self) -> None:
        self.status.connected = False
        self.status.heating = None
        self._on_update()

    def _learn(self, session: _Session, message: p.Message) -> None:
        status = self.status
        if (state := message.content(p.STATE)) is not None:
            status.state = p.read_state(state)
            session.state = state
            self._hold_target()
        if (schedule := message.content(p.SCHEDULE)) is not None:
            session.schedule = schedule
            self._read_schedule(schedule)
        if (info := message.sub(p.INFO)) is not None:
            if (target := p.read_target(info)) is not None:
                status.target, status.target_at = target, datetime.now(UTC)
                held = status.state
                if held and held.mode == p.MODE_PERMANENT and held.permanent != target:
                    # It confirmed one setpoint and uses another. Its word counts.
                    _LOGGER.warning(
                        "The thermostat holds %.2f degC, not the %s degC it confirmed",
                        target,
                        held.permanent,
                    )
                    status.state = replace(held, permanent=target)
        if (telemetry := message.sub(p.TELEMETRY)) is not None:
            floor, heating = p.read_telemetry(telemetry)
            status.floor = floor  # None when the sensor gives nonsense
            status.heating = status.heating if heating is None else heating
        # Only "there" once it can be shown and controlled.
        if session.state is not None:
            status.connected = True
        if (
            message.integer(p.KIND) == p.KIND_FULL_UPLOAD
            and self._upload is not None
            and not self._upload.done()
        ):
            self._upload.set_result(status.schedule)
        self._on_update()

    def _hold_target(self) -> None:
        """A hold's setpoint is the target; a schedule's isn't in the state."""
        status = self.status
        status.target = None if status.state is None else status.state.setpoint
        status.target_at = None if status.target is None else datetime.now(UTC)

    def _read_schedule(self, data: bytes) -> None:
        try:
            self.status.schedule = p.read_schedule(data)
        except p.ProtocolError as err:
            # Still passed back as it came; it just can't be shown or edited.
            self.status.schedule = None
            self._note(f"schedule not understood: {err}")

    def _confirmed(self, session: _Session, sequence: int, answer: int | None) -> None:
        pending = session.pending.pop(sequence, None)
        if pending is None:
            return
        if answer == 1:
            session.state = pending.state
            self.status.state = p.read_state(pending.state)
            self._hold_target()
            if pending.schedule is not None:
                session.schedule = pending.schedule
                self._read_schedule(pending.schedule)
            self._on_update()
        if not pending.done.done():
            pending.done.set_result(
                _Outcome.ACCEPTED if answer == 1 else _Outcome.REFUSED
            )

    # --- our side ---------------------------------------------------------------
    async def set_mode(self, mode: int, setpoint: float | None = None) -> None:
        """Change mode, and the setpoint of a hold; returns once confirmed."""
        async with self._lock:
            await self._twice(lambda: self._set_mode(mode, setpoint))

    async def _set_mode(self, mode: int, setpoint: float | None) -> None:
        session, state, schedule = self._base()
        await self._command(session, p.changed_state(state, mode, setpoint), schedule)

    async def _twice(self, change: Callable[[], Awaitable[None]]) -> None:
        """Try again once after a refusal.

        Seen on a real thermostat: a command that its sleeping Wi-Fi delivered
        34 seconds late was refused, probably because its time was that old.
        """
        try:
            await change()
        except Refused:
            self._note("refused; trying once more")
            await change()

    async def set_schedule(self, days: set[int], events: Sequence[p.Event]) -> None:
        """Replace the events of some days, and check that they were stored."""
        async with self._lock:
            if self.status.schedule is None:
                raise Refused("The thermostat's schedule isn't understood")

            async def send() -> None:
                session, state, schedule = self._base()
                if schedule is None:
                    raise NotConnected("The thermostat hasn't told its schedule")
                changed = p.changed_schedule(schedule, days, events)
                stamped = p.Message(state).replacing(1, p.device_time())
                await self._command(session, stamped, changed)

            await self._twice(send)
            session, _, _ = self._base()
            # It shows a new schedule only after its next login.
            self._upload = asyncio.get_running_loop().create_future()
            try:
                session.writer.close()
                async with asyncio.timeout(UPLOAD_TIMEOUT):
                    week = await self._upload
            except TimeoutError as err:
                raise NotConfirmed(
                    "The thermostat took the schedule but didn't come back to show it"
                ) from err
            finally:
                self._upload = None
            wanted = [(at, round(temp * p.CENTI)) for at, temp in events]
            for day in days:
                stored = [] if week is None else p.active_events(week[day])
                if [(at, round(temp * p.CENTI)) for at, temp in stored] != wanted:
                    raise Refused("The thermostat kept a different schedule")

    def _base(self) -> tuple[_Session, bytes, bytes | None]:
        """What the thermostat holds once it has handled what's on its way."""
        session = self._session
        if session is None or session.state is None:
            raise NotConnected("The thermostat isn't connected")
        state, schedule = session.state, session.schedule
        if session.pending:
            last = next(reversed(session.pending.values()))
            state, schedule = last.state, last.schedule
        return session, state, schedule

    async def _command(
        self, session: _Session, state: bytes, schedule: bytes | None
    ) -> None:
        self._sequence += 1
        sequence = self._sequence
        body = p.command(sequence, state, schedule)
        pending = _Pending(state, schedule, asyncio.get_running_loop().create_future())
        session.pending[sequence] = pending
        self._note(f"to thermostat: {p.describe(p.Message(body))}")
        try:
            async with asyncio.timeout(CONFIRM_TIMEOUT):
                await session.send(body)
                # Shielded, so that a confirmation after the timeout still counts.
                outcome = await asyncio.shield(pending.done)
        except TimeoutError as err:
            raise NotConfirmed("The thermostat didn't confirm the change") from err
        except OSError as err:
            raise NotConnected("The connection broke during the change") from err
        if outcome is _Outcome.LOST:
            raise NotConfirmed("The thermostat disconnected before confirming")
        if outcome is _Outcome.REFUSED:
            raise Refused("The thermostat refused the change")
