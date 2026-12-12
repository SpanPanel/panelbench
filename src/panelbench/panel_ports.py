"""Each panel's ports, kept across restarts.

A real SPAN panel answers on the same ports every time it starts, and Home
Assistant's entry for it holds those ports. A simulated panel's HTTP port used to
be the lowest free one from the base, in start order, so with several panels a
restart, or panels started in another order, could hand one panel another's
ports. The integration's discovery then has to move the entry, which it does only
for an announcement it can verify, and an entry that does not move cannot reach
its panel.

So each panel's HTTP port is recorded by serial, in a file beside the configs,
with the base port it was found from, and the panel is given it again whenever it
is free. A new port is found and recorded only for a panel never seen, when
something else holds its port, or when the base port is no longer the one its
port was found from: the base is the user's say in where panels live, so a
changed one moves them. The TLS port is always ``https_port_for`` the HTTP one, so
it is stable with it.

Several instances may share one config folder (``scripts/run-local.sh`` runs
configs side by side, each with its own base), so the file is the record, not any
one instance's copy of it. Every change is made under an exclusive lock on a
sibling file, from a fresh read, and touches only the panel it concerns.
"""

from __future__ import annotations

import asyncio
import contextlib
import errno
import fcntl
import json
import logging
import os
import tempfile
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol, TypeGuard

from panelbench.const import https_port_for

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable, Collection, Iterator
    from pathlib import Path

_LOGGER = logging.getLogger(__name__)

PORTS_FILENAME = ".panel_ports.json"
LOCK_FILENAME = ".panel_ports.lock"
_HTTP_PORTS = "http_ports"
_BASE = "base"
_PORT = "port"
_MAX_BIND_ATTEMPTS = 20


class PanelServer(Protocol):
    """What a panel's port pair is bound by: a server that listens once started."""

    async def start(self) -> None: ...


@dataclass(frozen=True, slots=True)
class PortRecord:
    """A panel's HTTP port, and the base port it was found from."""

    base: int
    port: int


class PanelPorts:
    """Gives each panel its HTTP port, by serial, and keeps it across restarts."""

    def __init__(self, path: Path, base_http_port: int) -> None:
        self.path = path
        self._lock_path = path.with_name(LOCK_FILENAME)
        self._base_http_port = base_http_port
        self._in_use: set[int] = set()
        # Set once a read finds the file unreadable: every panel given a port after
        # that may have had another one, so each is reported as a possible move.
        self._records_lost = False

    @classmethod
    def in_config_dir(cls, config_dir: Path, base_http_port: int) -> PanelPorts:
        """The ports beside a config directory, where no config scan reads them."""
        return cls(config_dir / PORTS_FILENAME, base_http_port)

    def assigned(self, serial: str) -> PortRecord | None:
        """What *serial* was last given, or None for a panel never seen."""
        with self._locked():
            return self._read().get(serial)

    def forget_all_but(self, serials: Collection[str]) -> None:
        """Drop the records of panels no config names any more, so their ports are free.

        Called at start-up, with the serial of every config in the folder.
        """
        with self._locked():
            records = self._read()
            gone = sorted(serial for serial in records if serial not in serials)
            if not gone:
                return
            for serial in gone:
                record = records.pop(serial)
                _LOGGER.info(
                    "Panel %s's ports, HTTP %d and TLS %d, are free again: no config names it",
                    serial,
                    record.port,
                    https_port_for(record.port),
                )
            self._write(records)

    async def bind[S: PanelServer](self, serial: str, build: Callable[[int], S]) -> tuple[int, S]:
        """Start the server *build* makes for *serial*'s port, and answer the port.

        The panel's recorded port is tried first, if it was found from the current
        base and no running panel holds it. When that port, or the TLS port beside
        it, is in use, or the panel has none, the lowest port from the base that no
        running panel holds and no other panel is recorded on is tried next, and so
        on. A port the panel did not have before is recorded, and logged, since Home
        Assistant has to learn it.

        The lock is held from the read to the write, so an instance sharing the
        folder neither picks the same new port nor writes over this record.

        Raises:
            OSError: the server could not start for a reason other than its port
                being in use, or no free port was found in ``_MAX_BIND_ATTEMPTS``.
        """
        async with self._locked_async():
            records = self._read()
            previous = records.get(serial)
            refused: set[int] = set()
            if (
                previous is not None
                and previous.base == self._base_http_port
                and previous.port not in self._in_use
            ):
                port = previous.port
            else:
                port = self._next_free(serial, records, refused)

            for _attempt in range(_MAX_BIND_ATTEMPTS):
                server = build(port)
                try:
                    await server.start()
                except OSError as exc:
                    if exc.errno != errno.EADDRINUSE:
                        raise
                    # Either half of the pair may be the one in use; both move
                    # together, so the next port tried is a clean pair.
                    _LOGGER.warning(
                        "Port %d or %d is in use, so panel %s cannot have it; trying another",
                        port,
                        https_port_for(port),
                        serial,
                    )
                    refused.add(port)
                    port = self._next_free(serial, records, refused)
                    continue
                self._in_use.add(port)
                record = PortRecord(self._base_http_port, port)
                if record != previous:
                    self._report(serial, previous, port)
                    records[serial] = record
                    self._write(records)
                return port, server

        msg = (
            f"Could not find an available port for panel {serial} "
            f"after {_MAX_BIND_ATTEMPTS} attempts"
        )
        raise OSError(msg)

    def release(self, port: int) -> None:
        """A stopped panel's port is free for it again; its record is kept."""
        self._in_use.discard(port)

    def _next_free(self, serial: str, records: dict[str, PortRecord], refused: set[int]) -> int:
        """The lowest port from the base free of running panels and other panels' records."""
        others = {record.port for other, record in records.items() if other != serial}
        taken = self._in_use | others | refused
        port = self._base_http_port
        while port in taken:
            port += 1
        return port

    def _report(self, serial: str, previous: PortRecord | None, port: int) -> None:
        """Log a panel's new port: a move is a WARNING, since Home Assistant must be told."""
        tls = https_port_for(port)
        if previous is None:
            if self._records_lost:
                _LOGGER.warning(
                    "Panel %s is given HTTP port %d and TLS port %d. The record of its "
                    "earlier ports was unreadable, so if it had others, Home Assistant's "
                    "entry for it must be told the new ones",
                    serial,
                    port,
                    tls,
                )
            else:
                _LOGGER.info(
                    "Panel %s is given HTTP port %d and TLS port %d, "
                    "which it keeps across restarts",
                    serial,
                    port,
                    tls,
                )
            return
        if previous.port == port:
            _LOGGER.info(
                "Panel %s keeps HTTP port %d under base port %d", serial, port, previous.base
            )
            return
        if previous.base != self._base_http_port:
            reason = f"the base port changed from {previous.base} to {self._base_http_port}"
        else:
            reason = "something else holds its ports"
        _LOGGER.warning(
            "Panel %s moved from HTTP port %d and TLS port %d to %d and %d, because %s. "
            "Home Assistant's entry for this panel must be told: it follows the panel "
            "when the panel's announcement reaches it; otherwise reconfigure the entry "
            "with the new ports",
            serial,
            previous.port,
            https_port_for(previous.port),
            port,
            tls,
            reason,
        )

    # -- the file -----------------------------------------------------------------

    @contextlib.contextmanager
    def _locked(self) -> Iterator[None]:
        """Hold the exclusive lock every reader and writer of the file takes."""
        descriptor = os.open(self._lock_path, os.O_RDWR | os.O_CREAT, 0o644)
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX)
            yield
        finally:
            # Closing the descriptor releases the lock.
            os.close(descriptor)

    @contextlib.asynccontextmanager
    async def _locked_async(self) -> AsyncIterator[None]:
        """``_locked``, waited for off the event loop."""
        descriptor = os.open(self._lock_path, os.O_RDWR | os.O_CREAT, 0o644)
        try:
            await asyncio.to_thread(fcntl.flock, descriptor, fcntl.LOCK_EX)
            yield
        finally:
            os.close(descriptor)

    def _read(self) -> dict[str, PortRecord]:
        """Every record by serial; none for a file not yet written.

        A file that cannot be read is reported and read as empty rather than
        stopping the panels: each is given a port again as it starts, reported as a
        possible move, and the file is written afresh.
        """
        try:
            text = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return {}
        except (OSError, UnicodeDecodeError) as exc:
            return self._unreadable(f"cannot be read: {exc}")
        try:
            raw: object = json.loads(text)
        except json.JSONDecodeError as exc:
            return self._unreadable(f"is not JSON: {exc}")
        top = _mapping(raw)
        entries = _mapping(top.get(_HTTP_PORTS)) if top is not None else None
        if entries is None:
            return self._unreadable(f"holds no {_HTTP_PORTS!r} mapping")
        records: dict[str, PortRecord] = {}
        for serial, entry in entries.items():
            record = _record(entry)
            if record is None:
                _LOGGER.warning("Panel ports in %s: ignoring the entry for %r", self.path, serial)
                continue
            records[serial] = record
        return records

    def _unreadable(self, why: str) -> dict[str, PortRecord]:
        if not self._records_lost:
            _LOGGER.warning("Panel ports in %s %s, so none are reused", self.path, why)
        self._records_lost = True
        return {}

    def _write(self, records: dict[str, PortRecord]) -> None:
        """Replace the file in one durable step. A failure is logged: the panel still runs."""
        payload = json.dumps(
            {
                _HTTP_PORTS: {
                    serial: {_BASE: record.base, _PORT: record.port}
                    for serial, record in sorted(records.items())
                }
            },
            indent=2,
        )
        try:
            descriptor, temporary = tempfile.mkstemp(
                dir=self.path.parent, prefix=f"{PORTS_FILENAME}."
            )
            try:
                with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                    handle.write(payload + "\n")
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(temporary, self.path)
            except BaseException:
                with contextlib.suppress(FileNotFoundError):
                    os.unlink(temporary)
                raise
            directory = os.open(self.path.parent, os.O_RDONLY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        except OSError:
            _LOGGER.warning(
                "Could not record panel ports in %s; a restart may move them",
                self.path,
                exc_info=True,
            )


def _mapping(value: object) -> dict[str, object] | None:
    """*value* as a mapping keyed by strings, or None if it is not one."""
    if not isinstance(value, dict):
        return None
    mapping: dict[str, object] = {}
    for key, item in value.items():
        if not isinstance(key, str):
            return None
        mapping[key] = item
    return mapping


def _record(entry: object) -> PortRecord | None:
    fields = _mapping(entry)
    if fields is None:
        return None
    base = fields.get(_BASE)
    port = fields.get(_PORT)
    if _is_port(base) and _is_port(port):
        return PortRecord(base, port)
    return None


def _is_port(value: object) -> TypeGuard[int]:
    """A TCP port number; a JSON ``true`` is not one, though Python counts it an int."""
    return type(value) is int and 0 < value < 65536
