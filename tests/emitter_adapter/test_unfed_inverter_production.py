"""What an inverter no circuit feeds produces, and where the panel publishes it.

No circuit's power carries such an inverter's production, so the engine produces it
by the inverter's own rating and the time of day, as a PV circuit's is produced,
and hands it to the emitter as ``TickInputs.pv``. The emitter takes it to join the
site upstream of the main lugs.

Release 202639's masked capture of such a panel, ``main32_r202639-upstream-pv``,
shows where it appears: in ``power-flows/pv``, negative while producing, and in
``grid`` and ``site``, while the upstream lugs carry only the panel's own circuits
(lugs 1789.5 W against circuits drawing 2098.5 W less 315.8 W at the downstream lugs,
with ``pv`` -1560 W). The inverters themselves publish only their ``info``. The
``power-flows`` frame is the specification's, at the pinned ``synced_commit`` 7ee7ca93:
``capabilities/power-flows.md:26``, ``pv`` negative while producing;
``capabilities/power-flows.md:24``, ``grid`` positive while exporting;
``capabilities/power-flows.md:39-42``, the four flows sum to zero; and
``capabilities/power-flows.md:63``, with a DER upstream of the lugs they measure the
panel's side of it while ``grid`` measures the utility's.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from panelbench.emitter_adapter import runtime as emitter_runtime
from panelbench.emitter_adapter.wire_capture import recorded_panel
from panelbench.engine import RealisticBehaviorEngine
from tests._helpers import panel_config, published, write_config
from tests.test_hybrid_battery import _modeling

from .test_unfed_inverters import _inverter, _section, _two_unfed, _unfed_panel

if TYPE_CHECKING:
    from pathlib import Path

    from ebus_panel_sim import DeviceManifest

    from panelbench.config_types import SimulationConfig
    from panelbench.emitter_adapter.runtime import CloneRuntime
    from panelbench.emitter_adapter.wire_capture import RecordingTransport

_NOON = "2026-06-15T12:00:00"
_NIGHT = "2026-06-15T23:00:00"


async def _panel_at(
    tmp_path: Path, config: SimulationConfig, start: str
) -> tuple[CloneRuntime, RecordingTransport]:
    """The panel *config* describes, its clock at *start* in the panel's time zone."""
    config["simulation_params"]["use_simulation_time"] = True
    config["simulation_params"]["simulation_start_time"] = start
    return await recorded_panel(write_config(tmp_path / "panel.yaml", config))


def _unfed_ids(manifest: DeviceManifest) -> list[str]:
    """The PV devices the panel publishes fed by no circuit, in manifest order."""
    return [pv.instance_id for pv in manifest.of_class("pv") if "feed" not in pv.metadata]


@pytest.mark.asyncio
async def test_each_unfed_inverter_produces_by_its_rating_in_daylight(tmp_path: Path) -> None:
    runtime, _ = await _panel_at(tmp_path, _two_unfed(), _NOON)

    tick = await runtime.engine.get_tick_inputs()

    first, second = _unfed_ids(runtime.manifest)
    assert set(tick.pv) == {first, second}
    assert tick.pv[first] > 0, "noon in June, so the inverter is producing"
    # Both follow one sun, so each produces in proportion to its own rating.
    assert tick.pv[first] / tick.pv[second] == pytest.approx(11680.0 / 7600.0)


@pytest.mark.asyncio
async def test_an_unfed_inverter_produces_nothing_at_night(tmp_path: Path) -> None:
    runtime, _ = await _panel_at(tmp_path, _two_unfed(), _NIGHT)

    tick = await runtime.engine.get_tick_inputs()

    assert tick.pv == dict.fromkeys(_unfed_ids(runtime.manifest), 0.0)


@pytest.mark.asyncio
async def test_the_one_inverter_the_section_describes_produces_too(tmp_path: Path) -> None:
    """A panel with no PV circuit whose ``pv`` section's own keys describe its one
    inverter, as a clone of the cascaded MAIN 32 writes it, publishes that inverter
    fed by no circuit, so it produces by the section's rating."""
    config = _unfed_panel()
    config["pv"] = {"enabled": True, **_inverter("Enphase Energy", "IQ7PLUS-72-x-US-&", 6000.0)}
    runtime, _ = await _panel_at(tmp_path, config, _NOON)

    tick = await runtime.engine.get_tick_inputs()

    [inverter] = _unfed_ids(runtime.manifest)
    assert list(tick.pv) == [inverter]
    assert tick.pv[inverter] > 0


@pytest.mark.asyncio
async def test_an_inverter_a_circuit_feeds_produces_only_through_its_circuit(
    tmp_path: Path,
) -> None:
    """Its circuit's power is its production, so naming it as well would count it twice."""
    runtime, _ = await _panel_at(tmp_path, panel_config(), _NOON)

    tick = await runtime.engine.get_tick_inputs()

    assert _unfed_ids(runtime.manifest) == []
    assert tick.pv == {}


@pytest.mark.asyncio
async def test_unfed_production_is_the_sites_solar_and_not_the_lugs(tmp_path: Path) -> None:
    """``power-flows/pv`` carries it, negative while producing, and ``grid`` takes it so
    the four flows balance; the upstream lugs read the panel's own load, as ``site``
    does, since no PV circuit is left on the panel."""
    runtime, recorder = await _panel_at(tmp_path, _two_unfed(), _NOON)

    await emitter_runtime.publish_tick(runtime)

    serial = runtime.engine.serial_number
    flows = {
        flow: float(published(recorder, serial, f"power-flows/{flow}"))
        for flow in ("grid", "battery", "pv", "site")
    }
    lugs = float(published(recorder, f"{serial}-lugs-up", "meter/active-power"))
    assert flows["pv"] < 0, "noon in June, so the inverters are producing"
    produced = sum((await runtime.engine.get_tick_inputs()).pv.values())
    assert flows["pv"] == pytest.approx(-produced, abs=1.0)
    assert sum(flows.values()) == pytest.approx(0.0, abs=2.0)
    assert lugs == pytest.approx(flows["site"], abs=1.0)
    assert flows["grid"] == pytest.approx(-(lugs + flows["battery"] + flows["pv"]), abs=2.0)


@pytest.mark.asyncio
async def test_the_model_view_books_unfed_production_as_the_emitter_does(tmp_path: Path) -> None:
    """In both passes: the inverters' production joins the solar, the battery's dispatch
    sees it, and the grid, battery and solar still add up to the panel's load."""
    off = _two_unfed()
    _section(off)["enabled"] = False
    plain = await _modeling(off, tmp_path / "plain")
    unfed = await _modeling(_two_unfed(), tmp_path / "unfed")
    sun = RealisticBehaviorEngine(_two_unfed())
    produced = [
        round(sun.solar_output_w(11680.0, ts) + sun.solar_output_w(7600.0, ts), 1)
        for ts in unfed["timestamps"]
    ]
    assert any(produced) and not all(produced)

    for pv in ("pv_power_before", "pv_power_after"):
        added = [round(u - p, 1) for u, p in zip(unfed[pv], plain[pv], strict=True)]
        assert added == pytest.approx(produced, abs=0.2), pv
    for grid, battery, pv in (
        ("site_power", "battery_power_before", "pv_power_before"),
        ("grid_power", "battery_power", "pv_power_after"),
    ):
        loads = [
            [g + b + s for g, b, s in zip(run[grid], run[battery], run[pv], strict=True)]
            for run in (plain, unfed)
        ]
        assert loads[1] == pytest.approx(loads[0], abs=0.5), grid
