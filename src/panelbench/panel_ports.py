"""Each panel's ports, kept across restarts.

A real SPAN panel answers on the same ports every time it starts, and Home
Assistant's entry for it holds those ports. A simulated panel's HTTP port used to
be the lowest free one from the base, in start order, so with several panels a
restart, or panels started in another order, could hand one panel another's
ports. The integration's discovery then has to move the entry, which it does only
for an announcement it can verify, and an entry that does not move cannot reach
its panel.

So each panel's HTTP port is recorded by serial, in a file beside the configs, and
the panel is given it again whenever it is free. A new port is found and recorded
only for a panel never seen, or when something else holds its port. The TLS port
is always ``https_port_for`` the HTTP one, so it is stable with it.
"""

from __future__ import annotations

import errno
import json
import logging
import os
import tempfile
from typing import TYPE_CHECKING, Protocol

from panelbench.const import https_port_for

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

_LOGGER = logging.getLogger(__name__)

PORTS_FILENAME = ".panel_ports.json"
_HTTP_PORTS = "http_ports"
_MAX_BIND_ATTEMPTS = 20


class PanelServer(Protocol):
    """What a panel's port pair is bound by: a server that listens once started."""

    async def start(self) -> None: ...


class PanelPorts:
    """Gives each panel its HTTP port, by serial, and keeps it across restarts.

    The file is read once, when this is made, and rewritten whenever a panel is
    given a port it did not have. The app alone writes it.
    """

    def __init__(self, path: Path, base_http_port: int) -> None:
        self.path = path
        self._base_http_port = base_http_port
        self._assigned = _read(path)
        self._in_use: set[int] = set()

    @classmethod
    def in_config_dir(cls, config_dir: Path, base_http_port: int) -> PanelPorts:
        """The ports beside a config directory, where no config scan reads them."""
        return cls(config_dir / PORTS_FILENAME, base_http_port)

    def assigned(self, serial: str) -> int | None:
        """The HTTP port *serial* was last given, or None for a panel never seen."""
        return self._assigned.get(serial)

    async def bind[S: PanelServer](self, serial: str, build: Callable[[int], S]) -> tuple[int, S]:
        """Start the server *build* makes for *serial*'s port, and answer the port.

        The panel's recorded port is tried first, unless a running panel already
        holds it. When that port, or the TLS port beside it, is in use, or the panel
        has none, the lowest port from the base that no running panel holds and no
        other panel is recorded on is tried next, and so on. A port the panel did
        not have before is recorded, and logged, since Home Assistant has to learn
        it.

        Raises:
            OSError: the server could not start for a reason other than its port
                being in use, or no free port was found in ``_MAX_BIND_ATTEMPTS``.
        """
        previous = self._assigned.get(serial)
        refused: set[int] = set()
        if previous is not None and previous not in self._in_use:
            port = previous
        else:
            port = self._next_free(serial, refused)

        for _attempt in range(_MAX_BIND_ATTEMPTS):
            server = build(port)
            try:
                await server.start()
            except OSError as exc:
                if exc.errno != errno.EADDRINUSE:
                    raise
                # Either half of the pair may be the one in use; both move together,
                # so the next port tried is a clean pair.
                _LOGGER.warning(
                    "Port %d or %d is in use, so panel %s cannot have it; trying another",
                    port,
                    https_port_for(port),
                    serial,
                )
                refused.add(port)
                port = self._next_free(serial, refused)
                continue
            self._in_use.add(port)
            if port != previous:
                self._record(serial, port, previous)
            return port, server

        msg = (
            f"Could not find an available port for panel {serial} "
            f"after {_MAX_BIND_ATTEMPTS} attempts"
        )
        raise OSError(msg)

    def release(self, port: int) -> None:
        """A stopped panel's port is free for it again; its record is kept."""
        self._in_use.discard(port)

    def _next_free(self, serial: str, refused: set[int]) -> int:
        """The lowest port from the base free of running panels and other panels' records."""
        others = {port for other, port in self._assigned.items() if other != serial}
        taken = self._in_use | others | refused
        port = self._base_http_port
        while port in taken:
            port += 1
        return port

    def _record(self, serial: str, port: int, previous: int | None) -> None:
        if previous is None:
            _LOGGER.info(
                "Panel %s is given HTTP port %d and TLS port %d, which it keeps across restarts",
                serial,
                port,
                https_port_for(port),
            )
        else:
            _LOGGER.warning(
                "Panel %s moved from HTTP port %d and TLS port %d to %d and %d, because "
                "something else holds its ports. Home Assistant's entry for this panel "
                "must be told: it follows the panel when the panel's announcement "
                "reaches it; otherwise reconfigure the entry with the new ports",
                serial,
                previous,
                https_port_for(previous),
                port,
                https_port_for(port),
            )
        self._assigned[serial] = port
        self._write()

    def _write(self) -> None:
        """Replace the file in one step. A failure is logged: the panel still runs."""
        payload = json.dumps({_HTTP_PORTS: dict(sorted(self._assigned.items()))}, indent=2)
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            descriptor, temporary = tempfile.mkstemp(
                dir=self.path.parent, prefix=f"{PORTS_FILENAME}."
            )
            try:
                with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                    handle.write(payload + "\n")
                os.replace(temporary, self.path)
            except BaseException:
                os.unlink(temporary)
                raise
        except OSError:
            _LOGGER.warning(
                "Could not record panel ports in %s; a restart may move them",
                self.path,
                exc_info=True,
            )


def _read(path: Path) -> dict[str, int]:
    """Every recorded port by serial; none for a file not yet written.

    A file that cannot be read is reported and read as empty rather than stopping
    the panels: the ports it held are found again, and logged, as each panel
    starts.
    """
    try:
        raw: object = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        _LOGGER.warning("Panel ports in %s cannot be read, so none are reused: %s", path, exc)
        return {}
    ports = raw.get(_HTTP_PORTS) if isinstance(raw, dict) else None
    if not isinstance(ports, dict):
        _LOGGER.warning("Panel ports in %s are not a mapping of serials, so none are reused", path)
        return {}
    assigned: dict[str, int] = {}
    for serial, port in ports.items():
        if isinstance(serial, str) and type(port) is int and 0 < port < 65536:
            assigned[serial] = port
        else:
            _LOGGER.warning("Panel ports in %s: ignoring the entry for %r", path, serial)
    return assigned
