"""What a panel records at commissioning reaches the wire, and a clone reads it back.

A config states each fact once (``emitter_adapter.commissioning``); the emitter
publishes it verbatim where the config's variant declares the property; and a clone
of that panel writes the same fact into its own config. So a config, published and
cloned, keeps every fact it stated.
"""

from __future__ import annotations

import copy
from typing import TYPE_CHECKING, Literal

import pytest

from panelbench.clone import translate_panel_tree
from panelbench.emitter_adapter.instance_ids import (
    bess_device_id,
    circuit_device_id,
    lugs_device_ids,
    stable_circuit_uuid,
)
from panelbench.emitter_adapter.spec_generator import build_manifest
from panelbench.emitter_adapter.wire_capture import capture_retained, discovered_devices
from panelbench.validation import validate_yaml_config
from tests._helpers import panel_config, write_config

if TYPE_CHECKING:
    from pathlib import Path

    from ebus_sdk import DiscoveredDevice

    from panelbench.config_types import LugsSectionYAML, SimulationConfig, SiteConfigYAML

_HARDWARE = "3.0"
"""A hardware version string that selects the variant declaring every fact here."""
_SITE: SiteConfigYAML = {
    "name": "Example Site",
    "address_lines": "1 Example Street",
    "locality": "Example City",
    "region": "Example Region",
    "country_code": "US",
    "utility_meter_serial_number": "EXAMPLE-METER",
}
_LUGS: LugsSectionYAML = {
    "upstream": {
        "service_rating_a": 200,
        "overcurrent_protection_a": 200,
        "feeds_role": "LOADS",
        "count": 2,
    },
    "downstream": {
        "feeds_role": "UNUSED",
        "backed_up": "NOT_BACKED_UP",
        "unvalued": ["meter/active-power", "meter/exported-energy", "meter/imported-energy"],
    },
}
_TAGS = ["FRIDGE", "FREEZER"]
_LOCATIONS = ["KITCHEN"]
_PROTECTION = "OVERCURRENT"
_COUNT = 3


def _commissioned() -> SimulationConfig:
    """The shipped template on hardware whose variant declares every fact stated here.

    The variant publishes no PV device and has no commissioned-system circuits, so the
    template's solar circuits and their locks come off.
    """
    config = panel_config()
    config["hardware_version"] = _HARDWARE
    config.pop("pv", None)
    templates = config["circuit_templates"]
    solar = {name for name, t in templates.items() if t.get("device_type") == "pv"}
    config["circuits"] = [c for c in config["circuits"] if c["template"] not in solar]
    for template in templates.values():
        template.pop("commissioned_system", None)
    panel = config["panel_config"]
    panel["site"] = _SITE
    panel["off_grid_import_limit_enablement"] = "ENABLED"
    panel["off_grid_import_limit_a"] = 47.9
    panel["operator_import_limit_enablement"] = "DISABLED"
    config["lugs"] = _LUGS
    config["outside_meters"] = [{"id": "service"}]
    circuit = config["circuits"][0]
    circuit["tags"] = _TAGS
    circuit["locations"] = _LOCATIONS
    circuit["dedicated"] = True
    circuit["nominal_voltage"] = 120.0
    circuit["protection_functions"] = _PROTECTION
    circuit["count"] = _COUNT
    return config


@pytest.mark.asyncio
async def test_a_published_and_cloned_config_keeps_every_fact(tmp_path: Path) -> None:
    config = _commissioned()
    serial = config["panel_config"]["serial_number"]
    retained = await capture_retained(write_config(tmp_path / "panel.yaml", config))

    clone = translate_panel_tree(serial, discovered_devices(retained))

    assert clone["hardware_version"] == _HARDWARE
    panel = clone["panel_config"]
    assert isinstance(panel, dict)
    assert panel["site"] == _SITE
    assert panel["off_grid_import_limit_enablement"] == "ENABLED"
    assert panel["off_grid_import_limit_a"] == 47.9
    assert panel["operator_import_limit_enablement"] == "DISABLED"
    assert clone["lugs"] == _LUGS
    assert clone["outside_meters"] == [{"id": "outside_meter_1"}]
    circuits = clone["circuits"]
    assert isinstance(circuits, list)
    first = config["circuits"][0]
    [cloned] = [c for c in circuits if c["tabs"] == first["tabs"]]
    assert cloned["tags"] == _TAGS
    assert cloned["locations"] == _LOCATIONS
    assert cloned["dedicated"] is True
    assert cloned["nominal_voltage"] == 120.0
    assert cloned["protection_functions"] == _PROTECTION
    assert cloned["count"] == _COUNT


@pytest.mark.asyncio
async def test_a_meter_outside_the_panel_is_a_circuit_device_with_a_meter_alone(
    tmp_path: Path,
) -> None:
    config = _commissioned()
    serial = config["panel_config"]["serial_number"]
    retained = await capture_retained(write_config(tmp_path / "panel.yaml", config))

    meter = discovered_devices(retained)[stable_circuit_uuid(serial, "service")]

    assert (meter.description or {}).get("type") == "energy.ebus.device.circuit"
    assert set((meter.description or {}).get("nodes") or {}) == {"meter"}
    assert meter.get_property("meter", "active-power") is not None


def test_a_fact_the_config_leaves_out_is_not_published() -> None:
    config = panel_config()

    [panel] = [i for i in build_manifest(config).instances if i.entity_class == "panel"]

    assert "site-name" not in panel.metadata
    assert "off-grid-import-limit-enablement" not in panel.metadata


def _counts(config: SimulationConfig) -> dict[str, str]:
    """Each device's manifest ``count``, by device id, where it has one."""
    return {
        i.instance_id: i.metadata["count"]
        for i in build_manifest(config).instances
        if "count" in i.metadata
    }


def _uncounted() -> SimulationConfig:
    """The commissioned config with no count anywhere, its battery enabled."""
    config = _commissioned()
    del config["lugs"]
    config["circuits"][0].pop("count")
    bess = config.get("bess")
    assert bess is not None
    assert bess.get("enabled")
    assert "unit_count" not in bess
    return config


async def _published_count(
    tmp_path: Path, config: SimulationConfig, device_id: str
) -> tuple[str | None, str | None]:
    """The ``connection/count`` *device_id* publishes, and the device its connection names."""
    retained = await capture_retained(write_config(tmp_path / "panel.yaml", config))
    device = discovered_devices(retained)[device_id]
    named = device.get_property("connection", "fed-by-device-id") or device.get_property(
        "connection", "feeds-device-id"
    )
    count = device.get_property("connection", "count")
    return (None if count is None else str(count)), (None if named is None else str(named))


def test_a_count_the_config_leaves_out_is_not_published() -> None:
    assert _counts(panel_config()) == {}
    assert _counts(_uncounted()) == {}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("position", "fed"),
    [(None, False), ("UPSTREAM", False), ("UPSTREAM", True)],
    ids=["placed by default", "placed upstream", "placed upstream with a feed"],
)
async def test_a_battery_unit_count_lands_on_the_lugs_it_feeds(
    position: Literal["UPSTREAM"] | None, fed: bool, tmp_path: Path
) -> None:
    """The emitter names a battery upstream of the panel from the upstream lugs, a feed
    or none, so its units are counted there."""
    config = _uncounted()
    bess = config.get("bess")
    assert bess is not None
    if position is not None:
        bess["relative_position"] = position
    if fed:
        bess["feed"] = config["circuits"][0]["id"]
    bess["unit_count"] = 2
    upstream, _downstream = lugs_device_ids(config)
    serial = config["panel_config"]["serial_number"]

    assert _counts(config) == {upstream: "2"}
    assert await _published_count(tmp_path, config, upstream) == (
        "2",
        bess_device_id(serial, bess),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("position", ["IN_PANEL", "DOWNSTREAM"])
async def test_a_battery_unit_count_lands_on_its_feed_circuit(
    position: Literal["IN_PANEL", "DOWNSTREAM"], tmp_path: Path
) -> None:
    config = _uncounted()
    bess = config.get("bess")
    assert bess is not None
    circuit = config["circuits"][0]
    bess["relative_position"] = position
    bess["feed"] = circuit["id"]
    bess["unit_count"] = 2
    serial = config["panel_config"]["serial_number"]
    device_id = circuit_device_id(config, circuit)

    assert _counts(config) == {device_id: "2"}
    assert await _published_count(tmp_path, config, device_id) == (
        "2",
        bess_device_id(serial, bess),
    )


def test_a_disabled_battery_counts_no_units() -> None:
    """A battery the panel does not publish is named by no connection."""
    config = _uncounted()
    bess = config.get("bess")
    assert bess is not None
    bess["enabled"] = False
    bess["unit_count"] = 2

    assert _counts(config) == {}


@pytest.mark.asyncio
async def test_a_zero_count_is_published(tmp_path: Path) -> None:
    """A count of none is a value the config states, not one it leaves out."""
    config = _uncounted()
    circuit = config["circuits"][0]
    circuit["count"] = 0
    config["lugs"] = {"upstream": {"count": 0}}
    bess = config.get("bess")
    assert bess is not None
    bess["unit_count"] = 0
    upstream, _downstream = lugs_device_ids(config)
    device_id = circuit_device_id(config, circuit)

    assert _counts(config) == {upstream: "0", device_id: "0"}
    published, _named = await _published_count(tmp_path, config, device_id)
    assert published == "0"


def test_a_rating_or_priority_recorded_as_absent_is_left_unvalued() -> None:
    """A null rating or pcs priority says the panel publishes none, so none is published,
    whether or not the circuit also lists it."""
    config = panel_config()
    circuit = config["circuits"][0]
    circuit["pcs_priority"] = None
    config["circuit_templates"][circuit["template"]]["breaker_rating"] = None
    uuid = stable_circuit_uuid(config["panel_config"]["serial_number"], circuit["id"])

    [instance] = [i for i in build_manifest(config).instances if i.instance_id == uuid]

    assert instance.metadata["unvalued"] == "breaker/rating,pcs/priority"


def test_an_outside_meter_sharing_a_circuits_id_is_refused() -> None:
    """Its device id is scoped from its id as a circuit's is, so the two would collide."""
    config = _commissioned()
    config["outside_meters"] = [{"id": config["circuits"][0]["id"]}]

    with pytest.raises(ValueError, match="already taken"):
        validate_yaml_config(config)


def test_a_second_outside_meter_is_refused() -> None:
    config = _commissioned()
    config["outside_meters"] = [{"id": "service"}, {"id": "second"}]

    with pytest.raises(ValueError, match="at most one"):
        validate_yaml_config(config)


def test_an_outside_meter_on_hardware_whose_variant_has_none_is_refused() -> None:
    config = _commissioned()
    config["hardware_version"] = "1.2"

    with pytest.raises(ValueError, match="outside_meters are not published"):
        validate_yaml_config(config)


async def _published_and_cloned(
    tmp_path: Path, config: SimulationConfig
) -> tuple[dict[str, DiscoveredDevice], dict[str, object]]:
    """What *config* publishes, and a clone of it."""
    retained = await capture_retained(write_config(tmp_path / "panel.yaml", config))
    devices = discovered_devices(retained)
    return devices, translate_panel_tree(config["panel_config"]["serial_number"], devices)


@pytest.mark.asyncio
async def test_a_panel_without_a_main_breaker_publishes_none_and_its_clone_has_none(
    tmp_path: Path,
) -> None:
    config = _commissioned()
    config["panel_config"]["main_size"] = None
    serial = config["panel_config"]["serial_number"]

    devices, clone = await _published_and_cloned(tmp_path, config)

    assert "breaker" not in ((devices[serial].description or {}).get("nodes") or {})
    panel = clone["panel_config"]
    assert isinstance(panel, dict)
    assert panel["main_size"] is None


@pytest.mark.asyncio
async def test_a_battery_that_publishes_no_capacity_is_cloned_with_it_unvalued(
    tmp_path: Path,
) -> None:
    """Declared is present: the battery stays, and its capacity stays unpublished."""
    config = _commissioned()
    bess = config.get("bess")
    assert bess is not None
    bess["unvalued"] = ["info/nameplate-capacity"]

    _devices, clone = await _published_and_cloned(tmp_path, config)

    cloned = clone["bess"]
    assert isinstance(cloned, dict)
    assert "info/nameplate-capacity" in cloned["unvalued"]


@pytest.mark.asyncio
async def test_a_drives_commissioned_charge_limits_are_cloned(tmp_path: Path) -> None:
    config = _commissioned()
    [drive] = [c for c in config["circuits"] if c["id"] == "span_drive_garage"]
    drive["max_current_a"] = 48.0
    drive["user_max_charge_current_a"] = 40
    drive["device_unvalued"] = ["info/model"]

    _devices, clone = await _published_and_cloned(tmp_path, config)

    circuits = clone["circuits"]
    assert isinstance(circuits, list)
    [cloned] = [c for c in circuits if c["tabs"] == drive["tabs"]]
    assert cloned["max_current_a"] == 48.0
    assert cloned["user_max_charge_current_a"] == 40
    assert cloned["device_unvalued"] == ["info/model"]


_PLACES: dict[str, tuple[tuple[str | int, ...], str]] = {
    "panel": (("panel_config",), "unvalued"),
    "circuit": (("circuits", 0), "unvalued"),
    "drive": (("circuits", 0), "device_unvalued"),
    "battery": (("bess",), "unvalued"),
    "mid": (("bess",), "mid_unvalued"),
    "lugs": (("lugs", "upstream"), "unvalued"),
    "outside meter": (("outside_meters", 0), "unvalued"),
}
"""Where each ``unvalued`` list lives: the section's path, and the key."""


def _section(config: dict[str, object], path: tuple[str | int, ...]) -> dict[str, object]:
    """The mapping at *path* in *config*, as written YAML holds it."""
    node: object = config
    for step in path:
        if isinstance(step, int):
            assert isinstance(node, list)
        else:
            assert isinstance(node, dict)
        node = node[step]
    assert isinstance(node, dict)
    return node


@pytest.mark.parametrize("where", sorted(_PLACES))
def test_an_unvalued_list_that_is_no_list_of_paths_is_refused(where: str) -> None:
    """A bare string where a list belongs would otherwise be dropped without a word."""
    config: dict[str, object] = copy.deepcopy(dict(_commissioned()))
    path, key = _PLACES[where]
    _section(config, path)[key] = "breaker/rating"

    with pytest.raises(ValueError, match="must be a list of node/property paths"):
        validate_yaml_config(config)
