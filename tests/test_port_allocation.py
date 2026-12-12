"""Tests for each panel's ports, kept by serial across restarts.

A panel's HTTP port, and the TLS port ``https_port_for`` puts beside it, used to be
the lowest free one from the base in start order, so a restart could hand one panel
another's ports. ``PanelPorts`` records each panel's port by serial and gives it the
same one whenever it is free.

The servers here are fakes that refuse the ports a test names as held by something
else, as a real bind refuses with ``EADDRINUSE``. A restart is a new ``PanelPorts`` on
the same file, as the app makes one at each start.
"""

from __future__ import annotations

import errno
import json
import logging
from typing import TYPE_CHECKING

import pytest

from panelbench.app import SimulatorApp
from panelbench.const import https_port_for
from panelbench.panel_ports import PORTS_FILENAME, PanelPorts

if TYPE_CHECKING:
    from pathlib import Path

_BASE = 9000


class _Server:
    """A panel server whose start fails, as a bind would, on a port held elsewhere."""

    def __init__(self, port: int, held: set[int], failure: int = errno.EADDRINUSE) -> None:
        self.port = port
        self._held = held
        self._failure = failure
        self.started = False

    async def start(self) -> None:
        if self.port in self._held or https_port_for(self.port) in self._held:
            raise OSError(self._failure, "in use")
        self.started = True


class _Host:
    """The ports something other than PanelBench holds on the machine."""

    def __init__(self) -> None:
        self.held: set[int] = set()

    def build(self, port: int) -> _Server:
        return _Server(port, self.held)


def _ports(config_dir: Path) -> PanelPorts:
    return PanelPorts.in_config_dir(config_dir, _BASE)


async def _start_all(ports: PanelPorts, host: _Host, serials: list[str]) -> dict[str, int]:
    started: dict[str, int] = {}
    for serial in serials:
        port, server = await ports.bind(serial, host.build)
        assert server.started
        assert server.port == port
        started[serial] = port
    return started


async def test_a_panel_never_seen_gets_the_lowest_free_port_and_it_is_recorded(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    host = _Host()
    ports = _ports(tmp_path)

    with caplog.at_level(logging.INFO, logger="panelbench.panel_ports"):
        started = await _start_all(ports, host, ["sim-a", "sim-b"])

    assert started == {"sim-a": _BASE, "sim-b": _BASE + 1}
    recorded = json.loads((tmp_path / PORTS_FILENAME).read_text(encoding="utf-8"))
    assert recorded == {"http_ports": {"sim-a": _BASE, "sim-b": _BASE + 1}}
    assert f"Panel sim-b is given HTTP port {_BASE + 1} and TLS port" in caplog.text


@pytest.mark.parametrize(
    "restart_order",
    [["sim-a", "sim-b", "sim-c"], ["sim-c", "sim-b", "sim-a"], ["sim-b", "sim-c", "sim-a"]],
)
async def test_each_panel_keeps_its_port_across_a_restart_whatever_the_start_order(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, restart_order: list[str]
) -> None:
    """The defect: with the lowest free port in start order, a restart that started
    sim-c first gave it sim-a's port, and Home Assistant's entry for sim-a then
    reached sim-c."""
    host = _Host()
    first = await _start_all(_ports(tmp_path), host, ["sim-a", "sim-b", "sim-c"])
    written = (tmp_path / PORTS_FILENAME).read_text(encoding="utf-8")

    with caplog.at_level(logging.INFO, logger="panelbench.panel_ports"):
        again = await _start_all(_ports(tmp_path), host, restart_order)

    assert again == first
    assert (tmp_path / PORTS_FILENAME).read_text(encoding="utf-8") == written
    assert caplog.text == ""


async def test_a_panel_absent_from_a_restart_keeps_its_port_from_new_panels(
    tmp_path: Path,
) -> None:
    """A stopped panel's port is not the next new panel's: it comes back to it."""
    host = _Host()
    await _start_all(_ports(tmp_path), host, ["sim-a", "sim-b"])

    ports = _ports(tmp_path)
    started = await _start_all(ports, host, ["sim-b", "sim-new", "sim-a"])

    assert started == {"sim-b": _BASE + 1, "sim-new": _BASE + 2, "sim-a": _BASE}


async def test_a_stopped_panel_gets_its_port_back_when_it_starts_again(tmp_path: Path) -> None:
    host = _Host()
    ports = _ports(tmp_path)
    started = await _start_all(ports, host, ["sim-a", "sim-b"])

    ports.release(started["sim-a"])
    port, _server = await ports.bind("sim-a", host.build)

    assert port == started["sim-a"]


async def test_a_new_panel_skips_ports_something_else_holds(tmp_path: Path) -> None:
    """Either half of the pair being held moves the panel to a clean pair."""
    host = _Host()
    host.held = {_BASE, https_port_for(_BASE + 1)}

    started = await _start_all(_ports(tmp_path), host, ["sim-a"])

    assert started == {"sim-a": _BASE + 2}
    recorded = json.loads((tmp_path / PORTS_FILENAME).read_text(encoding="utf-8"))
    assert recorded == {"http_ports": {"sim-a": _BASE + 2}}


async def test_a_panel_whose_port_something_else_took_moves_and_says_so(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    host = _Host()
    await _start_all(_ports(tmp_path), host, ["sim-a", "sim-b"])
    host.held = {https_port_for(_BASE)}

    with caplog.at_level(logging.INFO, logger="panelbench.panel_ports"):
        started = await _start_all(_ports(tmp_path), host, ["sim-a", "sim-b"])

    # Not sim-b's port, which is recorded as sim-b's.
    assert started == {"sim-a": _BASE + 2, "sim-b": _BASE + 1}
    recorded = json.loads((tmp_path / PORTS_FILENAME).read_text(encoding="utf-8"))
    assert recorded == {"http_ports": {"sim-a": _BASE + 2, "sim-b": _BASE + 1}}
    moved = [r for r in caplog.records if r.levelno == logging.WARNING and "moved" in r.message]
    assert len(moved) == 1
    assert f"Panel sim-a moved from HTTP port {_BASE} and TLS port" in moved[0].message
    assert "Home Assistant's entry for this panel must be told" in moved[0].message


async def test_two_panels_recorded_on_one_port_are_parted(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """A file edited by hand can record one port for two serials. The second to
    start cannot have it while the first runs, so it moves, and says so."""
    (tmp_path / PORTS_FILENAME).write_text(
        json.dumps({"http_ports": {"sim-a": _BASE, "sim-b": _BASE}}), encoding="utf-8"
    )
    host = _Host()

    with caplog.at_level(logging.WARNING, logger="panelbench.panel_ports"):
        started = await _start_all(_ports(tmp_path), host, ["sim-a", "sim-b"])

    assert started["sim-a"] == _BASE
    assert started["sim-b"] not in {_BASE, started["sim-a"]}
    assert "Panel sim-b moved from HTTP port" in caplog.text


async def test_a_failure_other_than_a_port_in_use_is_raised(tmp_path: Path) -> None:
    ports = _ports(tmp_path)

    def build(port: int) -> _Server:
        return _Server(port, {port}, failure=errno.EACCES)

    with pytest.raises(OSError) as raised:
        await ports.bind("sim-a", build)

    assert raised.value.errno == errno.EACCES
    assert not (tmp_path / PORTS_FILENAME).exists()


async def test_no_free_port_in_reach_is_an_error(tmp_path: Path) -> None:
    host = _Host()
    host.held = set(range(_BASE, _BASE + 100))

    with pytest.raises(OSError, match="Could not find an available port for panel sim-a"):
        await _ports(tmp_path).bind("sim-a", host.build)


async def test_an_unreadable_file_is_reported_and_its_ports_found_again(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Ports are not worth stopping a panel over: the panels start, and the file is
    written afresh."""
    (tmp_path / PORTS_FILENAME).write_text("{not json", encoding="utf-8")
    host = _Host()

    with caplog.at_level(logging.WARNING, logger="panelbench.panel_ports"):
        ports = _ports(tmp_path)
    started = await _start_all(ports, host, ["sim-a"])

    assert "cannot be read" in caplog.text
    assert started == {"sim-a": _BASE}
    recorded = json.loads((tmp_path / PORTS_FILENAME).read_text(encoding="utf-8"))
    assert recorded == {"http_ports": {"sim-a": _BASE}}


async def test_an_entry_that_is_not_a_port_is_ignored(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    (tmp_path / PORTS_FILENAME).write_text(
        json.dumps({"http_ports": {"sim-a": _BASE + 5, "sim-b": "9001", "sim-c": True}}),
        encoding="utf-8",
    )

    with caplog.at_level(logging.WARNING, logger="panelbench.panel_ports"):
        ports = _ports(tmp_path)

    assert ports.assigned("sim-a") == _BASE + 5
    assert ports.assigned("sim-b") is None
    assert ports.assigned("sim-c") is None
    assert "ignoring the entry for 'sim-b'" in caplog.text


def test_the_app_keeps_ports_beside_its_configs(tmp_path: Path) -> None:
    """Where the configs live, so the app's backup carries them with the panels:
    ``/config`` in the Home Assistant App, ``configs/`` when run locally."""
    (tmp_path / PORTS_FILENAME).write_text(
        json.dumps({"http_ports": {"sim-a": 9123}}), encoding="utf-8"
    )

    app = SimulatorApp(config_dir=tmp_path, base_http_port=_BASE)

    assert app._ports.path == tmp_path / PORTS_FILENAME
    assert app._ports.assigned("sim-a") == 9123
