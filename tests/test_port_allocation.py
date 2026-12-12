"""Tests for each panel's ports, kept by serial across restarts.

A panel's HTTP port, and the TLS port ``https_port_for`` puts beside it, used to be
the lowest free one from the base in start order, so a restart could hand one panel
another's ports. ``PanelPorts`` records each panel's port by serial, with the base it
was found from, and gives it the same one whenever it is free.

The servers here are fakes that refuse the ports a test names as held by something
else, as a real bind refuses with ``EADDRINUSE``. A restart is a new ``PanelPorts`` on
the same file, as the app makes one at each start; so is a second instance sharing
the folder.
"""

from __future__ import annotations

import asyncio
import errno
import json
import logging
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from panelbench.app import SimulatorApp, _config_serials
from panelbench.const import https_port_for
from panelbench.panel_ports import PORTS_FILENAME, PanelPorts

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


def _ports(config_dir: Path, base: int = _BASE) -> PanelPorts:
    return PanelPorts.in_config_dir(config_dir, base)


def _recorded(config_dir: Path) -> dict[str, tuple[int, int]]:
    """The file's records as serial -> (base, port)."""
    raw = json.loads((config_dir / PORTS_FILENAME).read_text(encoding="utf-8"))
    return {serial: (entry["base"], entry["port"]) for serial, entry in raw["http_ports"].items()}


def _write(config_dir: Path, payload: object) -> None:
    (config_dir / PORTS_FILENAME).write_text(json.dumps(payload), encoding="utf-8")


async def _start_all(ports: PanelPorts, host: _Host, serials: list[str]) -> dict[str, int]:
    started: dict[str, int] = {}
    for serial in serials:
        port, server = await ports.bind(serial, host.build)
        assert server.started
        assert server.port == port
        started[serial] = port
    return started


def _warnings(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]


async def test_a_panel_never_seen_gets_the_lowest_free_port_and_it_is_recorded(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    host = _Host()
    ports = _ports(tmp_path)

    with caplog.at_level(logging.INFO, logger="panelbench.panel_ports"):
        started = await _start_all(ports, host, ["sim-a", "sim-b"])

    assert started == {"sim-a": _BASE, "sim-b": _BASE + 1}
    assert _recorded(tmp_path) == {"sim-a": (_BASE, _BASE), "sim-b": (_BASE, _BASE + 1)}
    assert f"Panel sim-b is given HTTP port {_BASE + 1} and TLS port" in caplog.text
    assert _warnings(caplog) == []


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

    started = await _start_all(_ports(tmp_path), host, ["sim-b", "sim-new", "sim-a"])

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
    assert _recorded(tmp_path) == {"sim-a": (_BASE, _BASE + 2)}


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
    assert _recorded(tmp_path) == {"sim-a": (_BASE, _BASE + 2), "sim-b": (_BASE, _BASE + 1)}
    moved = [m for m in _warnings(caplog) if "moved" in m]
    assert len(moved) == 1
    assert (
        f"Panel sim-a moved from HTTP port {_BASE} and TLS port {https_port_for(_BASE)} "
        f"to {_BASE + 2} and {https_port_for(_BASE + 2)}, because something else holds its ports"
    ) in moved[0]
    assert "Home Assistant's entry for this panel must be told" in moved[0]


async def test_a_changed_base_port_moves_every_panel_and_names_each_move(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """The base is the user's say in where panels live: ``base_http_port`` in the app,
    ``HTTP_PORT`` in run-local.sh. Changing it moves the panels, each with a WARNING."""
    host = _Host()
    await _start_all(_ports(tmp_path), host, ["sim-a", "sim-b"])

    with caplog.at_level(logging.INFO, logger="panelbench.panel_ports"):
        started = await _start_all(_ports(tmp_path, base=9300), host, ["sim-a", "sim-b"])

    assert started == {"sim-a": 9300, "sim-b": 9301}
    assert _recorded(tmp_path) == {"sim-a": (9300, 9300), "sim-b": (9300, 9301)}
    warnings = _warnings(caplog)
    assert len(warnings) == 2
    for serial, old, new in (("sim-a", _BASE, 9300), ("sim-b", _BASE + 1, 9301)):
        assert any(
            f"Panel {serial} moved from HTTP port {old} and TLS port {https_port_for(old)} "
            f"to {new} and {https_port_for(new)}, because the base port changed "
            f"from {_BASE} to 9300" in w
            for w in warnings
        )

    # And from then on they stay.
    caplog.clear()
    with caplog.at_level(logging.INFO, logger="panelbench.panel_ports"):
        again = await _start_all(_ports(tmp_path, base=9300), host, ["sim-b", "sim-a"])
    assert again == started
    assert caplog.text == ""


async def test_instances_with_their_own_base_keep_their_own_ports(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """run-local.sh runs configs side by side in one folder, each with its own
    HTTP_PORT. Each panel stays on its own base, and neither instance moves the
    other's panels."""
    host = _Host()
    await _start_all(_ports(tmp_path, base=9000), host, ["sim-a"])
    await _start_all(_ports(tmp_path, base=9100), host, ["sim-b"])

    with caplog.at_level(logging.INFO, logger="panelbench.panel_ports"):
        a = await _start_all(_ports(tmp_path, base=9000), host, ["sim-a"])
        b = await _start_all(_ports(tmp_path, base=9100), host, ["sim-b"])

    assert (a, b) == ({"sim-a": 9000}, {"sim-b": 9100})
    assert _recorded(tmp_path) == {"sim-a": (9000, 9000), "sim-b": (9100, 9100)}
    assert caplog.text == ""


async def test_interleaved_writers_keep_each_others_records(tmp_path: Path) -> None:
    """Two instances on one folder, each recording panels after the other has. Each
    write starts from the file, not from what its instance read at start-up, so no
    record is erased, and a new port never lands on the other's."""
    host = _Host()
    first, second = _ports(tmp_path), _ports(tmp_path)

    a = await _start_all(first, host, ["sim-a"])
    b = await _start_all(second, host, ["sim-b"])
    c = await _start_all(first, host, ["sim-c"])
    d = await _start_all(second, host, ["sim-d"])

    assert {**a, **b, **c, **d} == {
        "sim-a": _BASE,
        "sim-b": _BASE + 1,
        "sim-c": _BASE + 2,
        "sim-d": _BASE + 3,
    }
    assert _recorded(tmp_path) == {s: (_BASE, p) for s, p in {**a, **b, **c, **d}.items()}


_WRITER = textwrap.dedent(
    """
    import asyncio, sys
    from pathlib import Path
    from panelbench.panel_ports import PanelPorts

    class Server:
        async def start(self) -> None:
            # Long enough that the other process reaches its own bind meanwhile.
            await asyncio.sleep(0.005)

    async def main() -> None:
        ports = PanelPorts.in_config_dir(Path(sys.argv[1]), 9000)
        for n in range(int(sys.argv[3])):
            await ports.bind(f"{sys.argv[2]}-{n}", lambda port: Server())

    asyncio.run(main())
    """
)


def test_two_processes_writing_at_once_lose_nothing(tmp_path: Path) -> None:
    """Real processes, so the lock is what keeps them apart: every record survives,
    and no two panels are recorded on one port."""
    per_process = 15
    writers = [
        subprocess.Popen(
            [sys.executable, "-c", _WRITER, str(tmp_path), name, str(per_process)],
        )
        for name in ("one", "two")
    ]
    for writer in writers:
        assert writer.wait(timeout=60) == 0

    recorded = _recorded(tmp_path)
    assert len(recorded) == 2 * per_process
    ports = [port for _base, port in recorded.values()]
    assert len(set(ports)) == len(ports)


async def test_two_panels_recorded_on_one_port_are_parted(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """A file edited by hand can record one port for two serials. The second to
    start cannot have it while the first runs, so it moves, and says so."""
    _write(
        tmp_path,
        {
            "http_ports": {
                "sim-a": {"base": _BASE, "port": _BASE},
                "sim-b": {"base": _BASE, "port": _BASE},
            }
        },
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


async def test_an_unreadable_file_is_reported_and_each_new_port_is_a_possible_move(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Ports are not worth stopping a panel over: the panels start and the file is
    written afresh. But each panel may have had other ports, so each port given is a
    WARNING, not the INFO a panel never seen gets."""
    (tmp_path / PORTS_FILENAME).write_text("", encoding="utf-8")
    host = _Host()

    with caplog.at_level(logging.INFO, logger="panelbench.panel_ports"):
        started = await _start_all(_ports(tmp_path), host, ["sim-a", "sim-b"])

    assert started == {"sim-a": _BASE, "sim-b": _BASE + 1}
    assert _recorded(tmp_path) == {"sim-a": (_BASE, _BASE), "sim-b": (_BASE, _BASE + 1)}
    warnings = _warnings(caplog)
    assert any("is not JSON" in w for w in warnings)
    for serial in ("sim-a", "sim-b"):
        assert any(
            f"Panel {serial} is given HTTP port" in w
            and "The record of its earlier ports was unreadable" in w
            for w in warnings
        )


async def test_an_entry_that_is_not_a_port_is_ignored(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    _write(
        tmp_path,
        {
            "http_ports": {
                "sim-a": {"base": _BASE, "port": _BASE + 5},
                "sim-b": {"base": _BASE, "port": "9001"},
                "sim-c": {"base": _BASE, "port": True},
                "sim-d": _BASE + 6,
            }
        },
    )

    with caplog.at_level(logging.INFO, logger="panelbench.panel_ports"):
        started = await _start_all(_ports(tmp_path), _Host(), ["sim-a", "sim-b", "sim-c", "sim-d"])

    # sim-a keeps its port; the others are panels never seen, given the lowest free.
    assert started == {"sim-a": _BASE + 5, "sim-b": _BASE, "sim-c": _BASE + 1, "sim-d": _BASE + 2}
    assert "ignoring the entry for 'sim-b'" in caplog.text
    for serial in ("sim-b", "sim-c", "sim-d"):
        assert f"Panel {serial} is given HTTP port" in caplog.text
    assert "Panel sim-a" not in caplog.text


async def test_a_record_no_config_names_gives_its_port_back(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Deleting a clone must not hold its port forever: at start-up the record goes,
    and a new panel can have the port."""
    host = _Host()
    await _start_all(_ports(tmp_path), host, ["sim-a", "sim-gone"])

    restarted = _ports(tmp_path)
    with caplog.at_level(logging.INFO, logger="panelbench.panel_ports"):
        restarted.forget_all_but({"sim-a", "sim-new"})
    started = await _start_all(restarted, host, ["sim-new", "sim-a"])

    assert started == {"sim-new": _BASE + 1, "sim-a": _BASE}
    assert _recorded(tmp_path) == {"sim-a": (_BASE, _BASE), "sim-new": (_BASE, _BASE + 1)}
    assert "Panel sim-gone's ports, HTTP 9001 and TLS" in caplog.text
    assert "no config names it" in caplog.text


def _config(path: Path, serial: str) -> None:
    path.write_text(f"panel_config:\n  serial_number: {serial}\n", encoding="utf-8")


def test_every_config_in_the_folder_names_its_serial(tmp_path: Path) -> None:
    _config(tmp_path / "a.yaml", "sim-a")
    _config(tmp_path / "b.yml", "sim-b")

    assert _config_serials(tmp_path) == {"sim-a", "sim-b"}


@pytest.mark.parametrize(
    "broken",
    ["panel_config: [unclosed\n", "panel_config:\n  total_tabs: 32\n", "- not a mapping\n"],
    ids=["not yaml", "no serial", "not a mapping"],
)
def test_one_unreadable_config_keeps_every_record(tmp_path: Path, broken: str) -> None:
    """A config that fails to parse for a while must not cost its panel its port."""
    _config(tmp_path / "a.yaml", "sim-a")
    (tmp_path / "broken.yaml").write_text(broken, encoding="utf-8")

    assert _config_serials(tmp_path) is None


async def test_the_app_keeps_ports_beside_its_configs(tmp_path: Path) -> None:
    """Where the configs live, so the app's backup carries them with the panels:
    ``/config`` in the Home Assistant App, ``configs/`` when run locally."""
    _write(tmp_path, {"http_ports": {"sim-a": {"base": _BASE, "port": 9123}}})

    app = SimulatorApp(config_dir=tmp_path, base_http_port=_BASE)
    port, _server = await app._ports.bind("sim-a", _Host().build)

    assert app._ports.path == tmp_path / PORTS_FILENAME
    assert port == 9123


async def test_a_port_that_is_still_free_under_a_new_base_is_kept_and_says_so(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """The base moved but the panel's port is the lowest free one from the new base
    too: nothing moved, so an INFO naming the new base, and the record takes it."""
    _write(tmp_path, {"http_ports": {"sim-a": {"base": _BASE, "port": 9300}}})

    with caplog.at_level(logging.INFO, logger="panelbench.panel_ports"):
        started = await _start_all(_ports(tmp_path, base=9300), _Host(), ["sim-a"])

    assert started == {"sim-a": 9300}
    assert _recorded(tmp_path) == {"sim-a": (9300, 9300)}
    assert "Panel sim-a keeps HTTP port 9300 under the new base port 9300" in caplog.text
    assert _warnings(caplog) == []


def test_the_lock_file_sits_beside_the_ports(tmp_path: Path) -> None:
    """Never inside the file it guards, which is replaced on every write."""
    asyncio.run(_ports(tmp_path).bind("sim-a", _Host().build))

    assert sorted(os.listdir(tmp_path)) == [".panel_ports.json", ".panel_ports.lock"]
