"""A panel with several batteries: the ``bess`` section as a list of them.

A mapping is one battery, as every config has always written it; a list is each of
its entries. Every reader takes the section through ``batteries``, so a mapping and a
list of that one mapping are the same panel.
"""

from __future__ import annotations

import copy
from typing import TYPE_CHECKING, Any, Final, cast

import pytest
import yaml
from aiohttp.test_utils import TestClient, TestServer
from ebus_sdk import DiscoveredDevice

from panelbench.batteries import (
    battery_sections,
    enabled_batteries,
    first_enabled_battery,
    is_battery_list,
)
from panelbench.clone import TYPE_BESS, TYPE_MID, translate_panel_tree
from panelbench.dashboard import DashboardContext, create_dashboard_app
from panelbench.emitter_adapter import runtime as emitter_runtime
from panelbench.emitter_adapter.definition import build_definition
from panelbench.emitter_adapter.instance_ids import (
    bess_device_id,
    circuit_device_id,
    mid_device_id,
)
from panelbench.emitter_adapter.spec_generator import build_manifest
from panelbench.emitter_adapter.wire_capture import (
    capture_retained,
    discovered_devices,
    recorded_panel,
)
from panelbench.engine import DynamicSimulationEngine
from panelbench.panel import PanelInstance
from panelbench.validation import validate_yaml_config
from tests._helpers import (
    EVERY_TEMPLATE,
    lay_every_template,
    panel_config,
    published,
    recorder_history,
    write_config,
)

if TYPE_CHECKING:
    from pathlib import Path

    from panelbench.config_types import BESSConfigYAML, SimulationConfig

# The second battery's own serial: synthetic, as the first's in the shipped config is.
_SECOND_SERIAL: Final = "SIM-BESS-32T-TANDEMS-002"
# The circuit in the panel feeding the second battery.
_SECOND_FEED: Final = "heat_pump_backup"


def _first(config: SimulationConfig) -> BESSConfigYAML:
    bess = config.get("bess")
    assert isinstance(bess, dict)
    return bess


def _second(first: BESSConfigYAML, **settings: Any) -> BESSConfigYAML:
    """A second battery beside *first*, with its own serial, in the panel and fed by
    its own circuit.

    It takes no grid-forming setting from *first*: whether it forms an island is
    stated in *settings* or left to the default.
    """
    second = copy.deepcopy(first)
    second.pop("grid_forming", None)
    second["serial_number"] = _SECOND_SERIAL
    second["relative_position"] = "IN_PANEL"
    second["feed"] = _SECOND_FEED
    return cast("BESSConfigYAML", {**second, **settings})


def _two_batteries(**second: Any) -> SimulationConfig:
    """The shipped panel with its battery upstream and a second one in the panel.

    Each states it forms no island, unless *second* says otherwise: the pinned emitter
    parents a MID under the one battery a manifest has, so a panel publishing several
    publishes no MID.
    """
    config = panel_config()
    first = _first(config)
    first["grid_forming"] = False
    config["bess"] = [first, _second(first, **{"grid_forming": False, **second})]
    return config


def _bess_ids(config: SimulationConfig) -> list[str]:
    return [i.instance_id for i in build_manifest(config).instances if i.entity_class == "bess"]


def _serial(config: SimulationConfig) -> str:
    return config["panel_config"]["serial_number"]


def test_a_mapping_is_one_battery_and_a_list_is_each() -> None:
    one: dict[str, object] = {"enabled": True}
    off: dict[str, object] = {"enabled": False}
    two: dict[str, object] = {"enabled": True, "serial_number": "b"}

    assert battery_sections({"bess": one}) == (one,)
    assert battery_sections({"bess": [off, two]}) == (off, two)
    assert battery_sections({"bess": None}) == ()
    assert battery_sections({}) == ()
    assert enabled_batteries({"bess": [off, two]}) == (two,)
    assert enabled_batteries({"bess": off}) == ()
    assert first_enabled_battery({"bess": [off, two, one]}) == two
    assert first_enabled_battery({"bess": [off]}) is None
    assert first_enabled_battery({}) is None
    assert is_battery_list({"bess": [one]})
    assert not is_battery_list({"bess": one})
    assert not is_battery_list({})


def test_a_list_builds_one_native_battery_each_in_order() -> None:
    config = _two_batteries()
    first, second = battery_sections(config)

    assert [b.instance_id for b in build_definition(config).bess_configs] == [
        bess_device_id(_serial(config), first),
        bess_device_id(_serial(config), second),
    ]


@pytest.mark.asyncio
async def test_a_list_publishes_one_battery_device_each_with_its_own_id_serial_and_feed(
    tmp_path: Path,
) -> None:
    config = _two_batteries()
    validate_yaml_config(config)
    first, second = battery_sections(config)
    first_id = bess_device_id(_serial(config), first)
    second_id = bess_device_id(_serial(config), second)
    [feed] = [c for c in config["circuits"] if c["id"] == _SECOND_FEED]

    devices = discovered_devices(
        await capture_retained(write_config(tmp_path / "two.yaml", config))
    )

    assert first_id != second_id
    assert devices[first_id].get_property("info", "serial-number") == first["serial_number"]
    assert devices[second_id].get_property("info", "serial-number") == _SECOND_SERIAL
    assert (
        devices[f"{_serial(config)}-lugs-up"].get_property("connection", "fed-by-device-id")
        == first_id
    )
    assert (
        devices[circuit_device_id(config, feed)].get_property("connection", "feeds-device-id")
        == second_id
    )


def test_a_list_of_one_battery_builds_its_mapping_s_definition(tmp_path: Path) -> None:
    """A mapping and a list of that one mapping are the same panel, in every template.

    (That the mapping's manifest is the one PanelBench built before lists existed is
    checked byte for byte against the previous release when the change is made.)
    """
    lay_every_template(tmp_path)
    compared = 0
    for name in EVERY_TEMPLATE:
        config: SimulationConfig = yaml.safe_load((tmp_path / name).read_text(encoding="utf-8"))
        bess = config.get("bess")
        if not isinstance(bess, dict):
            continue
        listed = copy.deepcopy(config)
        listed["bess"] = [copy.deepcopy(bess)]
        assert build_definition(listed) == build_definition(config), name
        compared += 1
    assert compared


def test_two_batteries_with_the_same_serial_are_refused() -> None:
    config = _two_batteries()
    for battery in battery_sections(config):
        battery["serial_number"] = "SIM-BESS-32T-TANDEMS-001"

    with pytest.raises(
        ValueError, match=r"bess\[0\] and bess\[1\] would both publish the device id"
    ):
        validate_yaml_config(config)


@pytest.mark.parametrize(
    ("unnamed", "instance_ids"),
    [
        pytest.param((0, 1), (), id="neither names itself"),
        pytest.param((1,), (), id="only the second has none"),
        pytest.param((0, 1), ("first", "second"), id="each names only an instance id"),
    ],
)
def test_a_battery_with_no_serial_beside_another_is_refused(
    unnamed: tuple[int, ...], instance_ids: tuple[str, ...]
) -> None:
    """With more than one enabled battery, each needs its own serial: it names the
    battery's device id, an import pairs the battery by it, and a clone reads it back.
    The first battery without one is named."""
    config = _two_batteries()
    batteries = battery_sections(config)
    for index in unnamed:
        del batteries[index]["serial_number"]
    for battery, instance_id in zip(batteries, instance_ids, strict=False):
        battery["instance_id"] = instance_id

    with pytest.raises(
        ValueError,
        match=(
            rf"^bess\[{unnamed[0]}\] has no serial_number: with more than one enabled "
            r"battery, each needs its own, which names its device id$"
        ),
    ):
        validate_yaml_config(config)


def test_one_enabled_battery_needs_no_serial() -> None:
    """A battery alone keeps its ``instance_id`` fallback, as before lists, beside a
    battery the panel does not publish."""
    config = _two_batteries(enabled=False)
    del battery_sections(config)[0]["serial_number"]

    validate_yaml_config(config)


@pytest.mark.parametrize(
    ("second", "connection"),
    [
        pytest.param({"relative_position": "UPSTREAM"}, "the upstream lugs", id="both upstream"),
        pytest.param(
            {"relative_position": "UPSTREAM", "feed": _SECOND_FEED},
            "the upstream lugs",
            id="both upstream, one fed",
        ),
    ],
)
def test_two_batteries_on_one_lugs_are_refused(second: dict[str, str], connection: str) -> None:
    config = _two_batteries(**second)

    with pytest.raises(ValueError, match=rf"bess\[0\] and bess\[1\] .*{connection}"):
        validate_yaml_config(config)


def _downstream_unfed(battery: BESSConfigYAML) -> None:
    battery["relative_position"] = "DOWNSTREAM"
    battery.pop("feed", None)


def test_two_unfed_batteries_on_the_downstream_lugs_are_refused() -> None:
    """Review Focus 2: a lugs connection stands for one battery. The emitter names
    neither from the downstream lugs, but both hang from them."""
    config = _two_batteries()
    for battery in battery_sections(config):
        _downstream_unfed(battery)

    with pytest.raises(
        ValueError,
        match=r"bess\[0\] and bess\[1\] are both on the downstream lugs: a connection stands "
        r"for one battery",
    ):
        validate_yaml_config(config)


@pytest.mark.asyncio
async def test_one_unfed_battery_on_the_downstream_lugs_is_accepted(tmp_path: Path) -> None:
    """Beside a battery fed by a circuit of its own, as alone."""
    config = _two_batteries()
    first, _ = battery_sections(config)
    _downstream_unfed(first)
    validate_yaml_config(config)
    alone = panel_config()
    _downstream_unfed(_first(alone))
    validate_yaml_config(alone)

    devices = discovered_devices(
        await capture_retained(write_config(tmp_path / "two.yaml", config))
    )

    assert {i for i, d in devices.items() if _type(d) == TYPE_BESS} == {
        bess_device_id(_serial(config), battery) for battery in battery_sections(config)
    }


def test_two_batteries_on_one_feed_circuit_are_refused() -> None:
    config = _two_batteries()
    first, _ = battery_sections(config)
    first["relative_position"] = "IN_PANEL"
    first["feed"] = _SECOND_FEED

    with pytest.raises(ValueError, match=rf"bess\[0\] and bess\[1\] .*circuit '{_SECOND_FEED}'"):
        validate_yaml_config(config)


def test_two_batteries_each_count_their_own_units() -> None:
    """Ruling P1: each battery's ``unit_count`` lands on the connection naming it."""
    config = _two_batteries()
    first, second = battery_sections(config)
    first["unit_count"] = 2
    second["unit_count"] = 3
    [feed] = [c for c in config["circuits"] if c["id"] == _SECOND_FEED]
    validate_yaml_config(config)

    counts = {
        i.instance_id: i.metadata["count"]
        for i in build_manifest(config).instances
        if "count" in i.metadata
    }

    assert counts == {f"{_serial(config)}-lugs-up": "2", circuit_device_id(config, feed): "3"}


def test_a_battery_setting_is_checked_on_every_entry_naming_its_index() -> None:
    config = _two_batteries(max_charge_w="fast")

    with pytest.raises(ValueError, match=r"bess\[1\]\.max_charge_w must be a finite number"):
        validate_yaml_config(config)


def test_a_disabled_battery_in_a_list_is_not_published() -> None:
    config = panel_config()
    first = _first(config)
    off = _second(first, enabled=False)
    config["bess"] = [off, first]
    validate_yaml_config(config)

    assert _bess_ids(config) == [bess_device_id(_serial(config), first)]
    assert [b.instance_id for b in build_definition(config).bess_configs] == _bess_ids(config)


@pytest.mark.asyncio
async def test_a_clone_of_two_batteries_writes_a_list(tmp_path: Path) -> None:
    config = _two_batteries()
    validate_yaml_config(config)
    retained = await capture_retained(write_config(tmp_path / "two.yaml", config))

    clone = translate_panel_tree(_serial(config), discovered_devices(retained))

    bess = clone["bess"]
    assert isinstance(bess, list)
    assert [b["serial_number"] for b in bess] == [
        battery["serial_number"] for battery in battery_sections(config)
    ]
    validate_yaml_config(clone)


@pytest.mark.asyncio
async def test_a_clone_of_several_batteries_beside_a_mid_is_refused(tmp_path: Path) -> None:
    """The emitter publishes a MID only beside a single battery, so a panel publishing
    one beside several cannot be cloned: the clone would drop it, or be refused when it
    is written. The MID is the one-battery panel's, under the same first battery."""
    one = panel_config()
    two = _two_batteries()
    devices = discovered_devices(await capture_retained(write_config(tmp_path / "two.yaml", two)))
    with_mid = discovered_devices(await capture_retained(write_config(tmp_path / "one.yaml", one)))
    [mid] = [device_id for device_id, device in with_mid.items() if _type(device) == TYPE_MID]
    devices[mid] = with_mid[mid]

    with pytest.raises(
        ValueError,
        match=(
            rf"^Panel {_serial(two)} publishes a MID beside 2 batteries, and the emitter "
            r"publishes a MID only beside a single battery, so the panel cannot be cloned$"
        ),
    ):
        translate_panel_tree(_serial(two), devices)


@pytest.mark.asyncio
async def test_a_clone_of_several_batteries_one_without_a_serial_is_refused(
    tmp_path: Path,
) -> None:
    """Each of several batteries needs a serial, which a clone reads from what the
    battery publishes. One that leaves it unvalued is named, by its device id."""
    config = _two_batteries()
    second = battery_sections(config)[1]
    second["unvalued"] = ["info/serial-number"]
    devices = discovered_devices(
        await capture_retained(write_config(tmp_path / "two.yaml", config))
    )
    unserialled = bess_device_id(_serial(config), second)

    with pytest.raises(
        ValueError,
        match=(
            rf"^Panel {_serial(config)}'s battery {unserialled} publishes no serial number, "
            r"which each of several batteries needs, so the panel cannot be cloned$"
        ),
    ):
        translate_panel_tree(_serial(config), devices)


@pytest.mark.asyncio
async def test_a_clone_of_one_battery_writes_a_mapping(tmp_path: Path) -> None:
    config = panel_config()
    retained = await capture_retained(write_config(tmp_path / "one.yaml", config))

    clone = translate_panel_tree(_serial(config), discovered_devices(retained))

    assert isinstance(clone["bess"], dict)


@pytest.mark.asyncio
@pytest.mark.parametrize("where", ["now", "at the clone"])
async def test_the_modeling_pass_is_not_offered_for_several_batteries(
    tmp_path: Path, where: str
) -> None:
    """Not now, and not where the clone the Before pass models had several."""
    entity = "sensor.synthetic_circuit_power"
    config = _two_batteries()
    if where == "at the clone":
        listed = config["bess"]
        config = panel_config()
        config["panel_source"] = {
            "origin_serial": "synthetic-origin",
            "host": "192.0.2.1",
            "original_bess": listed,
        }
    config["circuits"][0]["recorder_entity"] = entity
    engine = DynamicSimulationEngine(
        config_data=config, recorder=await recorder_history(tmp_path, entity)
    )
    await engine.initialize_async()

    data = await engine.compute_modeling_data(24)

    assert data == {
        "error": "The Before/After model is not offered for a panel with several batteries"
    }


@pytest.mark.asyncio
async def test_any_enabled_battery_is_a_battery() -> None:
    config = panel_config()
    first = _first(config)
    config["bess"] = [_second(first, enabled=False), first]
    engine = DynamicSimulationEngine(config_data=config)
    await engine.initialize_async()

    assert engine.has_battery


def _listed(count: int) -> SimulationConfig:
    """The two-battery panel with its first *count* batteries listed."""
    config = _two_batteries()
    config["bess"] = list(battery_sections(config)[:count])
    return config


@pytest.mark.asyncio
@pytest.mark.parametrize("count", [2, 1, 0])
async def test_the_dashboard_shows_listed_batteries_and_leaves_them_on_disk(
    tmp_path: Path, count: int
) -> None:
    """Review Focus 3: a battery edit through the dashboard on a list is refused with
    the reason, and the file keeps its list. A list is a list whatever it holds: one of
    one battery, or of none, is shown and refused as such, with no Add Battery."""
    path = write_config(tmp_path / "listed.yaml", _listed(count))
    on_disk = path.read_bytes()
    app = create_dashboard_app(
        DashboardContext(
            config_dir=tmp_path,
            config_filter=path.name,
            get_panel_configs=lambda: {},
            get_panel_ports=lambda: {},
            request_reload=lambda: None,
        )
    )
    async with TestClient(TestServer(app)) as client:
        card = await (await client.get("/bess")).text()
        refused = await client.put("/bess", data={"max_charge_power": "5000"})
        reason = await refused.text()

    listed = f"This config lists its batteries in YAML ({count})"
    assert listed in card
    assert "the dashboard edits a single <code>bess</code> mapping" in card
    assert "+ Add Battery" not in card
    assert refused.status == 422
    assert (
        f"{listed}; the dashboard edits a single bess mapping, so edit them in the "
        "config file" in reason
    )
    assert path.read_bytes() == on_disk


@pytest.mark.asyncio
async def test_each_battery_reports_the_panel_s_link(tmp_path: Path) -> None:
    config = _two_batteries()
    runtime, recorder = await recorded_panel(write_config(tmp_path / "two.yaml", config))

    runtime.engine.set_bess_link("LOST")
    await emitter_runtime.publish_tick(runtime)

    for battery in battery_sections(config):
        device_id = bess_device_id(_serial(config), battery)
        assert published(recorder, device_id, "status/communication-state") == "LOST"


@pytest.mark.asyncio
async def test_each_hybrid_battery_takes_its_own_array(tmp_path: Path) -> None:
    """The engine reads each battery's array; the emitter takes PV for one it started
    hybrid, here the second only."""
    config = _two_batteries(inverter_type="hybrid", pv_array={"nameplate_capacity_w": 4000.0})
    first, second = battery_sections(config)
    first_id = bess_device_id(_serial(config), first)
    second_id = bess_device_id(_serial(config), second)
    runtime, _ = await recorded_panel(write_config(tmp_path / "two.yaml", config))

    arrays = (await runtime.engine.get_tick_inputs()).bess_pv

    assert set(arrays) == {first_id, second_id}
    assert arrays[first_id] == 0.0
    assert set(emitter_runtime._bess_pv(runtime, arrays)) == {second_id}


@pytest.mark.asyncio
async def test_a_live_battery_edit_is_not_applied_to_listed_batteries(tmp_path: Path) -> None:
    """The dashboard's one battery would replace the list, so the panel is restarted on
    the saved config instead."""
    config = _two_batteries()
    runtime, _ = await recorded_panel(write_config(tmp_path / "two.yaml", config))
    first, _ = battery_sections(config)
    listed = copy.deepcopy(runtime.engine.config["bess"])

    assert (
        emitter_runtime.update_bess_config_live(runtime, {**first, "max_charge_w": 1.0}) is False
    )
    assert runtime.engine.config["bess"] == listed


@pytest.mark.asyncio
async def test_the_mid_is_a_child_of_the_first_enabled_battery(tmp_path: Path) -> None:
    """Review Focus 5: a list of a disabled battery and an enabled one publishes the
    enabled one, and its MID under it, named from it."""
    config = panel_config()
    first = _first(config)
    config["bess"] = [_second(first, enabled=False), first]
    validate_yaml_config(config)
    battery_id = bess_device_id(_serial(config), first)
    mid_id = mid_device_id(_serial(config), first)

    devices = discovered_devices(await capture_retained(write_config(tmp_path / "p.yaml", config)))

    [mid] = [i for i in build_manifest(config).instances if i.entity_class == "mid"]
    assert mid.instance_id == mid_id
    assert mid.metadata["serial-number"] == f"{first['serial_number']}-mid"
    description = devices[mid_id].description
    assert description is not None
    assert description.get("parent") == battery_id


@pytest.mark.parametrize("grid_forming", [None, True], ids=["by default", "stated"])
@pytest.mark.parametrize("island", [0, 1], ids=["bess[0]", "bess[1]"])
def test_several_batteries_beside_a_mid_are_refused(
    island: int, grid_forming: bool | None
) -> None:
    """The pinned emitter places a MID under a panel's one battery only, so a panel
    publishing several publishes none. Whichever battery forms the island, the panel is
    refused, naming that battery and saying what to change."""
    config = _two_batteries()
    battery = battery_sections(config)[island]
    del battery["grid_forming"]
    if grid_forming is not None:
        battery["grid_forming"] = grid_forming

    with pytest.raises(
        ValueError,
        match=(
            rf"^bess\[{island}\] forms an island, which needs a MID, and the emitter "
            r"publishes a MID only beside a single battery\. Set grid_forming: false on "
            r"each battery\.$"
        ),
    ):
        validate_yaml_config(config)


@pytest.mark.asyncio
@pytest.mark.parametrize("no_island", ["grid_forming", "islandable"])
async def test_several_batteries_with_no_mid_are_accepted_and_published(
    tmp_path: Path, no_island: str
) -> None:
    """Either way of saying the batteries form no island publishes both, and no MID."""
    config = _two_batteries()
    if no_island == "islandable":
        for battery in battery_sections(config):
            battery.pop("grid_forming", None)
        config["panel_config"]["islandable"] = False
    validate_yaml_config(config)

    devices = discovered_devices(
        await capture_retained(write_config(tmp_path / "two.yaml", config))
    )

    assert {i for i, d in devices.items() if _type(d) == TYPE_BESS} == {
        bess_device_id(_serial(config), battery) for battery in battery_sections(config)
    }
    assert not [i for i, d in devices.items() if _type(d) == TYPE_MID]


def _type(device: DiscoveredDevice) -> object:
    """The Homie ``$type`` *device* declares."""
    return (device.description or {}).get("type")


@pytest.mark.asyncio
async def test_a_clone_of_a_battery_with_no_mid_forms_no_island(tmp_path: Path) -> None:
    """A MID's presence is what says a battery forms an island (`devices/bess.md`), so
    a clone of a battery the panel publishes no MID under publishes none either."""
    config = panel_config()
    _first(config)["grid_forming"] = False
    retained = await capture_retained(write_config(tmp_path / "no_mid.yaml", config))

    clone = translate_panel_tree(_serial(config), discovered_devices(retained))

    bess = clone["bess"]
    assert isinstance(bess, dict)
    assert bess["grid_forming"] is False
    assert not [
        i
        for i in build_manifest(cast("SimulationConfig", clone)).instances
        if i.entity_class == "mid"
    ]


@pytest.mark.asyncio
async def test_the_dashboard_summary_is_the_panel_s_batteries_together(
    tmp_path: Path, amqtt_broker: tuple[str, int]
) -> None:
    """The battery power is every battery's, and the charge is theirs together, each
    weighted by its capacity: not the first battery's alone."""
    host, port = amqtt_broker
    config = _two_batteries(nameplate_capacity_kwh=27.0, initial_soe_kwh=24.3)
    first, _ = battery_sections(config)
    first["initial_soe_kwh"] = 2.7
    config["broker"] = {"host": host, "port": port}
    panel = PanelInstance(write_config(tmp_path / "two.yaml", config), tick_interval=3600)
    await panel.start()
    try:
        assert panel.runtime is not None
        snapshot = await emitter_runtime.publish_tick(panel.runtime)
        summary = panel.get_power_summary()
    finally:
        await panel.stop()

    batteries = list(snapshot.battery.values())
    assert len(batteries) == 2
    assert summary is not None
    assert summary["battery_w"] == round(-sum(b.active_power_w for b in batteries), 1)
    assert summary["soc_pct"] == pytest.approx(
        round((2.7 + 24.3) / (13.5 + 27.0) * 100, 1), abs=0.2
    )
    assert summary["soc_pct"] != pytest.approx(batteries[0].soe_percentage, abs=1.0)
