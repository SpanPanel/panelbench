"""Every device id PanelBench publishes is a Homie 5 topic id: ``a``-``z``, ``0``-``9``, ``-``.

A serial may hold other characters, as a battery's often holds capitals. The device id is
made from it and drops them; ``info/serial-number`` keeps the serial as it is written.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Final, cast

import pytest
import yaml

from panelbench.app import _config_serials
from panelbench.clone import make_clone_serial
from panelbench.dashboard import DashboardContext
from panelbench.dashboard.routes import _purge_recorder_for_config
from panelbench.emitter_adapter.spec_generator import build_manifest
from panelbench.engine import DynamicSimulationEngine
from panelbench.ha_api.client import HAClient
from panelbench.validation import validate_yaml_config
from tests._helpers import CONFIGS, EVERY_TEMPLATE, lay_every_template, write_config

if TYPE_CHECKING:
    from pathlib import Path

    from panelbench.config_types import SimulationConfig

_LEGAL: Final = re.compile(r"[a-z0-9-]+")
_TANDEMS: Final = CONFIGS / "ref_MAIN_32_TANDEMS.yaml"


def _raw(path: Path) -> dict[str, object]:
    loaded: dict[str, object] = yaml.safe_load(path.read_text(encoding="utf-8"))
    return loaded


def _section(config: dict[str, object], name: str) -> dict[str, object]:
    section = config[name]
    assert isinstance(section, dict)
    return section


def _published(config: dict[str, object]) -> dict[str, list[tuple[str, str | None]]]:
    """Each device's id and serial number, by its class."""
    found: dict[str, list[tuple[str, str | None]]] = {}
    for device in build_manifest(cast("SimulationConfig", config)).instances:
        found.setdefault(device.entity_class, []).append(
            (device.instance_id, device.metadata.get("serial-number"))
        )
    return found


@pytest.mark.parametrize("name", EVERY_TEMPLATE)
def test_every_template_publishes_legal_ids(name: str, tmp_path: Path) -> None:
    lay_every_template(tmp_path)

    published = _published(_raw(tmp_path / name))

    ids = [device_id for devices in published.values() for device_id, _ in devices]
    assert [i for i in ids if not _LEGAL.fullmatch(i)] == []


def test_a_battery_s_id_is_legal_and_its_serial_unchanged() -> None:
    config = _raw(_TANDEMS)
    _section(config, "bess")["serial_number"] = "TG_0001.A"

    published = _published(config)

    panel = _section(config, "panel_config")["serial_number"]
    assert published["bess"] == [(f"{panel}-tg-0001-a", "TG_0001.A")]
    assert published["mid"] == [(f"{panel}-tg-0001-a-mid", "TG_0001.A-mid")]


def test_a_charger_s_id_is_legal_and_its_serial_unchanged() -> None:
    config = _raw(_TANDEMS)
    config["evse"] = {"serial_number": "EV_0001"}

    panel = _section(config, "panel_config")["serial_number"]
    assert _published(config)["evse"] == [(f"{panel}-ev-0001", "EV_0001")]


def test_a_panel_s_id_is_its_serial_number() -> None:
    """A consumer addresses the panel by its serial, so the two never differ."""
    config = _raw(_TANDEMS)
    _section(config, "panel_config")["serial_number"] = "sim-MAIN_32"

    assert _published(config)["panel"] == [("sim-main-32", "sim-main-32")]


@pytest.mark.parametrize(
    ("written", "published"),
    [
        ("SPAN-SIM-001", "sim-span-sim-001"),
        ("sim-main32_r202639", "sim-main32-r202639"),
        ("SIM_A", "sim-a"),
        ("sim-r202645-c", "sim-r202645-c"),
    ],
)
async def test_a_config_s_serial_is_published_as_a_legal_id(
    written: str, published: str, tmp_path: Path
) -> None:
    config = _raw(_TANDEMS)
    _section(config, "panel_config")["serial_number"] = written
    path = write_config(tmp_path / "panel.yaml", config)
    engine = DynamicSimulationEngine(config_path=path)

    await engine.initialize_async()

    assert engine.serial_number == published
    # What keeps a panel's ports is the serial it runs under, not the one written.
    assert _config_serials(path.parent) == {published}


def test_a_clone_s_serial_is_a_legal_id() -> None:
    assert make_clone_serial("nt-2025-ABC_1") == "sim-nt-2025-abc-1-clone"


def test_a_serial_with_no_legal_character_is_refused() -> None:
    config = _raw(_TANDEMS)
    _section(config, "panel_config")["serial_number"] = "___"

    with pytest.raises(ValueError, match=r"panel_config\.serial_number"):
        validate_yaml_config(config)


def test_two_inverters_whose_serials_make_one_id_are_refused(tmp_path: Path) -> None:
    lay_every_template(tmp_path)
    config = _raw(tmp_path / "ref_MAIN_32_UPSTREAM_PV.yaml")
    inverters = _section(config, "pv")["inverters"]
    assert isinstance(inverters, list)
    inverters[0]["serial_number"] = "INV_1"
    inverters[1]["serial_number"] = "inv-1"

    with pytest.raises(ValueError, match=r"pv\.inverters\[1\] has the identifier"):
        validate_yaml_config(config)


async def test_a_purge_looks_up_the_serial_the_panel_runs_under(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _raw(_TANDEMS)
    _section(config, "panel_config")["serial_number"] = "SPAN-SIM-001"
    path = write_config(tmp_path / "panel.yaml", config)
    asked: list[str] = []

    async def purge(_client: HAClient, serial: str) -> int:
        asked.append(serial)
        return 1

    monkeypatch.setattr(HAClient, "async_purge_panel_recorder_data", purge)
    ctx = DashboardContext(
        config_dir=tmp_path,
        config_filter=None,
        get_panel_configs=dict,
        get_panel_ports=dict,
        request_reload=lambda: None,
        ha_client=HAClient.__new__(HAClient),
    )

    result = await _purge_recorder_for_config(ctx, path)

    assert (result.status, asked) == ("purged", ["sim-span-sim-001"])
