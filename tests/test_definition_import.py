"""A panel definition, imported as a PanelBench config."""

from __future__ import annotations

import dataclasses
import tempfile
from pathlib import Path

import pytest
from aiohttp import FormData, web
from aiohttp.test_utils import TestClient, TestServer
from ebus_panel_sim import (
    DeviceManifest,
    LoadSheddingConfig,
    ManifestPhysicsView,
    PanelDefinition,
    dump_definition,
    load_reference_capture,
)
from ebus_panel_sim.capture import definition_from_tree, tree_from_retained

from panelbench.dashboard import DashboardContext, create_dashboard_app
from panelbench.dashboard.keys import APP_KEY_STORE
from panelbench.definition_export import definition_for_config_file, definition_text
from panelbench.definition_import import config_from_definition, config_from_definition_text
from panelbench.emitter_adapter.definition import (
    bess_config,
    bess_dispatch_yaml,
    build_definition,
    load_shedding_config,
    load_shedding_yaml,
)
from panelbench.emitter_adapter.wire_capture import capture_retained
from panelbench.validation import validate_yaml_config
from tests._helpers import EARLIER_FIRMWARE, PANEL_CONFIG, panel_config, write_config


def _definition() -> PanelDefinition:
    return build_definition(panel_config())


async def _runs(config: dict[str, object], tmp_path: Path) -> None:
    """The imported config loads and publishes like any other."""
    assert await capture_retained(write_config(tmp_path / "imported.yaml", config))


@pytest.mark.asyncio
async def test_an_imported_definition_is_a_config_that_runs(tmp_path: Path) -> None:
    imported = config_from_definition(_definition())

    validate_yaml_config(imported)
    await _runs(imported, tmp_path)


def test_battery_dispatch_comes_from_the_definition() -> None:
    definition = _definition()
    battery = dataclasses.replace(definition.bess_configs[0], max_charge_w=1234.0)

    imported = config_from_definition(dataclasses.replace(definition, bess_configs=(battery,)))

    bess = imported["bess"]
    assert isinstance(bess, dict)
    assert bess["max_charge_w"] == 1234.0


def test_the_starting_charge_is_the_manifests() -> None:
    """The emitter seeds the battery from the manifest's `initial-soe-kwh`, not from
    `BESSConfig.initial_soc_pct`, so the import must keep the manifest's value."""
    config = panel_config()
    source = config.get("bess")
    assert source is not None
    # The template seeds no charge, so its copy states one, half full, for the manifest.
    source["initial_soe_kwh"] = source["nameplate_capacity_kwh"] / 2
    definition = build_definition(config)
    seeded = ManifestPhysicsView(definition.manifest).bess(definition.bess_configs[0].instance_id)
    assert seeded.initial_soe_kwh is not None
    battery = dataclasses.replace(definition.bess_configs[0], initial_soc_pct=90.0)

    imported = config_from_definition(dataclasses.replace(definition, bess_configs=(battery,)))

    bess = imported["bess"]
    assert isinstance(bess, dict)
    assert bess["initial_soe_kwh"] == seeded.initial_soe_kwh
    assert bess["initial_soe_kwh"] != round(battery.nameplate_capacity_kwh * 0.9, 3)


def test_without_a_manifest_charge_the_percentage_is_used() -> None:
    definition = _definition()
    unseeded = DeviceManifest(
        instances=tuple(
            dataclasses.replace(
                i, metadata={k: v for k, v in i.metadata.items() if k != "initial-soe-kwh"}
            )
            if i.entity_class == "bess"
            else i
            for i in definition.manifest.instances
        )
    )
    battery = dataclasses.replace(definition.bess_configs[0], initial_soc_pct=40.0)

    yaml_bess = bess_dispatch_yaml(battery, unseeded)

    assert yaml_bess["initial_soe_kwh"] == round(battery.nameplate_capacity_kwh * 0.4, 3)


def test_the_shed_threshold_comes_from_the_definition() -> None:
    definition = dataclasses.replace(
        _definition(), load_shedding=LoadSheddingConfig(soc_threshold_pct=37.0)
    )

    panel = config_from_definition(definition)["panel_config"]

    assert isinstance(panel, dict)
    assert panel["soc_shed_threshold"] == 37.0


def _two_battery_definition() -> PanelDefinition:
    """The shipped panel's, with a second battery in the panel fed by its own circuit.

    The first forms no island, as a panel publishing several batteries publishes no MID.
    """
    config = panel_config()
    first = config.get("bess")
    assert isinstance(first, dict)
    first["grid_forming"] = False
    second = {
        **first,
        "serial_number": "SIM-BESS-32T-TANDEMS-002",
        "relative_position": "IN_PANEL",
        "feed": "heat_pump_backup",
    }
    config["bess"] = [first, second]
    return build_definition(config)


def test_a_definition_of_two_batteries_imports_a_list_each_with_its_own_dispatch() -> None:
    definition = _two_battery_definition()
    first, second = definition.bess_configs
    batteries = (
        dataclasses.replace(first, max_charge_w=1111.0),
        dataclasses.replace(second, max_charge_w=2222.0),
    )

    imported = config_from_definition(dataclasses.replace(definition, bess_configs=batteries))

    bess = imported["bess"]
    assert isinstance(bess, list)
    assert [(b["serial_number"], b["max_charge_w"]) for b in bess] == [
        ("SIM-BESS-32T-TANDEMS-001", 1111.0),
        ("SIM-BESS-32T-TANDEMS-002", 2222.0),
    ]
    validate_yaml_config(imported)


def test_two_batteries_in_reverse_order_take_each_its_own_dispatch() -> None:
    """A battery config is paired with the battery its id names, not its place."""
    definition = _two_battery_definition()
    first, second = definition.bess_configs
    batteries = (
        dataclasses.replace(second, max_charge_w=2222.0),
        dataclasses.replace(first, max_charge_w=1111.0),
    )

    imported = config_from_definition(dataclasses.replace(definition, bess_configs=batteries))

    bess = imported["bess"]
    assert isinstance(bess, list)
    assert {b["serial_number"]: b["max_charge_w"] for b in bess} == {
        "SIM-BESS-32T-TANDEMS-001": 1111.0,
        "SIM-BESS-32T-TANDEMS-002": 2222.0,
    }


def test_a_battery_config_naming_no_battery_device_is_refused() -> None:
    """Upstream builds the battery from the config alone, so a config whose id names
    no `bess` device renders; its dispatch settings would then belong to nothing."""
    definition = _definition()
    stray = dataclasses.replace(definition.bess_configs[0], instance_id="not-a-device")

    with pytest.raises(ValueError, match="'not-a-device'"):
        config_from_definition(dataclasses.replace(definition, bess_configs=(stray,)))


def test_dispatch_yaml_inverts_bess_config() -> None:
    battery = _definition().bess_configs[0]
    serial = panel_config()["panel_config"]["serial_number"]

    rebuilt = bess_config(
        serial, {"enabled": True, **bess_dispatch_yaml(battery, _definition().manifest)}
    )

    assert rebuilt is not None
    # The starting charge travels as kWh rounded to the watt-hour, so it returns to
    # within a hundredth of a percentage point; every other field returns exactly.
    assert rebuilt.initial_soc_pct == pytest.approx(battery.initial_soc_pct, abs=0.01)
    assert (
        dataclasses.replace(
            rebuilt, instance_id=battery.instance_id, initial_soc_pct=battery.initial_soc_pct
        )
        == battery
    )


def test_shed_yaml_inverts_load_shedding_config() -> None:
    panel = panel_config()["panel_config"]
    shed = LoadSheddingConfig(soc_threshold_pct=37.0)

    panel["soc_shed_threshold"] = load_shedding_yaml(shed)["soc_shed_threshold"]

    assert load_shedding_config(panel) == shed


@pytest.mark.asyncio
async def test_a_masked_capture_imports(tmp_path: Path) -> None:
    """Upstream's capture masks by default, so the panel's id is not its serial."""
    retained = await capture_retained(PANEL_CONFIG)
    definition, _notes = definition_from_tree(
        tree_from_retained({t: p.decode() for t, p in retained.items()}), variant="span"
    )
    assert definition.manifest.of_class("panel")[0].instance_id == "masked-panel"

    imported = config_from_definition(definition)

    validate_yaml_config(imported)
    await _runs(imported, tmp_path)


@pytest.fixture
def dashboard_app(tmp_path: Path) -> web.Application:
    cfg_dir = tmp_path / "cfg"
    cfg_dir.mkdir()
    write_config(cfg_dir / "panel.yaml", panel_config())
    ctx = DashboardContext(
        config_dir=cfg_dir,
        config_filter="panel.yaml",
        get_panel_configs=lambda: {},
        get_panel_ports=lambda: {},
        request_reload=lambda: None,
    )
    return create_dashboard_app(ctx)


async def _upload(app: web.Application, text: str) -> tuple[int, str]:
    form = FormData()
    form.add_field("file", text.encode(), filename="upload.yaml")
    async with TestClient(TestServer(app)) as client:
        resp = await client.post("/import", data=form)
        return resp.status, await resp.text()


@pytest.mark.asyncio
async def test_the_import_endpoint_takes_a_definition(
    dashboard_app: web.Application, tmp_path: Path
) -> None:
    path = tmp_path / "upload.definition.yaml"
    dump_definition(_definition(), path)

    status, _body = await _upload(dashboard_app, path.read_text(encoding="utf-8"))

    assert status == 200
    store = dashboard_app[APP_KEY_STORE]
    assert store.get_panel_config()["serial_number"].endswith("-clone")


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["config", "definition"])
async def test_an_import_is_unsaved_until_saved(
    dashboard_app: web.Application, tmp_path: Path, kind: str
) -> None:
    """The imported config exists nowhere on disk, so leaving it must prompt."""
    if kind == "config":
        text = PANEL_CONFIG.read_text(encoding="utf-8")
    else:
        path = tmp_path / "upload.definition.yaml"
        dump_definition(_definition(), path)
        text = path.read_text(encoding="utf-8")

    status, _body = await _upload(dashboard_app, text)

    assert status == 200
    assert dashboard_app[APP_KEY_STORE].dirty is True


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("text", "names"),
    [
        ("schema: panel-sim-definition/1\nvariant: span\ndevices: []\n", "devices"),
        ("schema: panel-sim-definition/9\ndevices: []\n", "schema"),
    ],
)
async def test_a_bad_definition_is_a_400(
    dashboard_app: web.Application, text: str, names: str
) -> None:
    status, body = await _upload(dashboard_app, text)

    assert status == 400
    assert names in body
    # Upstream's loader reads a file, so the import hands it a scratch copy; the
    # message must name the upload, not where that copy lived on the server.
    assert tempfile.gettempdir() not in body


@pytest.mark.asyncio
async def test_a_pre_202639_definition_with_a_commissioned_circuit_is_a_400(
    dashboard_app: web.Application, tmp_path: Path
) -> None:
    """Deliberate, not a gap: SPAN locks these circuits only from release 202639.

    The definition renders and the clone reads the lock off the wire, so the
    imported config pairs `commissioned_system` with an earlier `firmware_version`.
    Validation refuses that pair, and the endpoint says why, rather than
    import a lock the definition's own release never published.
    """
    config = panel_config()
    solar = config["circuit_templates"]["solar_production"]
    solar["priority"] = "NEVER"
    solar["relay_behavior"] = "non_controllable"
    solar["commissioned_system"] = "pv"
    for circuit in config["circuits"]:
        if circuit["id"] == "solar_inverter":
            circuit["name"] = "Commissioned PV System"
    definition = build_definition(config)
    [panel] = definition.manifest.of_class("panel")
    earlier = dataclasses.replace(
        panel, metadata={**panel.metadata, "firmware-version": EARLIER_FIRMWARE}
    )
    manifest = DeviceManifest(
        instances=tuple(earlier if i is panel else i for i in definition.manifest.instances)
    )
    path = tmp_path / "earlier.definition.yaml"
    dump_definition(dataclasses.replace(definition, manifest=manifest), path)

    status, body = await _upload(dashboard_app, path.read_text(encoding="utf-8"))

    assert status == 400
    assert "locked only from SPAN release 202639" in body


_MLO_48_CAPTURE = "r202639-e"
_GEN3_STRING = "hardware-version: '3.0'"


def _mlo_48_text(*, hardware: str | None = None, variant: str | None = None) -> str:
    """The reference MLO 48's definition as upstream writes it, its panel's hardware
    version and declared variant changed where given."""
    text = definition_text(load_reference_capture(_MLO_48_CAPTURE).definition)
    if hardware is not None:
        assert text.count(_GEN3_STRING) == 1
        text = text.replace(_GEN3_STRING, f"hardware-version: '{hardware}'")
    if variant is not None:
        assert text.count("variant: span-alpha-test-b2") == 1
        text = text.replace("variant: span-alpha-test-b2", f"variant: {variant}")
    return text


class TestADeclaredVariant:
    """A definition states its variant, and that outranks the one its panel's hardware
    version string would select, which PanelBench knows only for '3.0'."""

    def test_one_the_hardware_version_selects_too_is_not_recorded(self) -> None:
        """So every reference panel's template is as it was."""
        config = config_from_definition_text(_mlo_48_text())

        assert "variant" not in config
        assert config["hardware_version"] == "3.0"

    @pytest.mark.asyncio
    async def test_one_the_hardware_version_does_not_select_is_recorded_and_published(
        self, tmp_path: Path
    ) -> None:
        """The MLO 48 on a hardware string PanelBench has no variant for: its tandems
        still import, and publish their shared-with lists."""
        config = config_from_definition_text(_mlo_48_text(hardware="3.1"))

        assert config["hardware_version"] == "3.1"
        assert config["variant"] == "span-alpha-test-b2"
        validate_yaml_config(config)
        retained = await capture_retained(write_config(tmp_path / "imported.yaml", config))
        assert any(topic.endswith("/meter/shared-with-device-ids") for topic in retained)

    def test_it_outranks_hardware_3_0_the_other_way(self) -> None:
        """A panel on hardware 3.0 whose definition declares the MAIN 32 variant
        publishes as a MAIN 32 does, with no shared-with lists to import."""
        captured = definition_text(load_reference_capture("main32_r202639").definition)
        text = captured.replace("hardware-version: '1.2'", "hardware-version: '3.0'")
        assert text != captured

        config = config_from_definition_text(text)

        assert config["variant"] == "span"
        validate_yaml_config(config)

    @pytest.mark.asyncio
    async def test_an_exported_config_imports_with_its_variant(self, tmp_path: Path) -> None:
        config = config_from_definition_text(_mlo_48_text(hardware="3.1"))
        path = write_config(tmp_path / "imported.yaml", config)

        exported = definition_text(await definition_for_config_file(path))

        assert config_from_definition_text(exported)["variant"] == "span-alpha-test-b2"

    def test_one_panelbench_does_not_publish_is_refused(self) -> None:
        with pytest.raises(ValueError, match=r"variant 'reference'.*'span', 'span-alpha-test-b2'"):
            config_from_definition_text(_mlo_48_text(variant="reference"))
