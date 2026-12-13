"""Tests for ConfigStore dirty-state tracking."""

from __future__ import annotations

from textwrap import dedent
from typing import TYPE_CHECKING, Final

import pytest
import yaml

from panelbench.dashboard.config_store import ConfigStore, EditRefused
from tests._helpers import PANEL_CONFIG, write_config

if TYPE_CHECKING:
    from pathlib import Path

MINIMAL_YAML = dedent("""\
    panel_config:
      serial_number: "TEST-001"
      total_tabs: 16
      main_size: 200
      latitude: 37.7
      longitude: -122.4
    circuit_templates:
      lighting:
        energy_profile:
          mode: consumer
          power_range: [0.0, 500.0]
          typical_power: 80.0
          power_variation: 0.1
        relay_behavior: controllable
        priority: NEVER
    circuits:
      - id: light_1
        name: Light 1
        template: lighting
        tabs: [1]
    simulation_params:
      update_interval: 5
      time_acceleration: 1.0
      noise_factor: 0.02
      enable_realistic_behaviors: true
""")


_SECOND_CIRCUIT = """    tabs: [1]
  - id: light_2
    name: Light 2
    template: lighting
    tabs: [2]
"""


class TestDirtyFlag:
    def test_starts_clean(self) -> None:
        store = ConfigStore()
        assert store.dirty is False

    def test_load_from_yaml_clears_dirty(self) -> None:
        store = ConfigStore()
        store.load_from_yaml(MINIMAL_YAML)
        assert store.dirty is False

    def test_load_from_file_clears_dirty(self, tmp_path: Path) -> None:
        f = tmp_path / "test.yaml"
        f.write_text(MINIMAL_YAML)
        store = ConfigStore()
        store.load_from_file(f)
        assert store.dirty is False

    def test_update_panel_config_sets_dirty(self) -> None:
        store = ConfigStore()
        store.load_from_yaml(MINIMAL_YAML)
        store.update_panel_config({"serial_number": "CHANGED"})
        assert store.dirty is True

    def test_an_empty_main_breaker_size_is_a_panel_without_one(self) -> None:
        store = ConfigStore()
        store.load_from_yaml(MINIMAL_YAML)
        store.update_panel_config({"main_size": ""})
        assert store.get_panel_config()["main_size"] is None

    def test_update_simulation_params_sets_dirty(self) -> None:
        store = ConfigStore()
        store.load_from_yaml(MINIMAL_YAML)
        store.update_simulation_params({"update_interval": 10})
        assert store.dirty is True

    def test_add_entity_sets_dirty(self) -> None:
        store = ConfigStore()
        store.load_from_yaml(MINIMAL_YAML)
        store.add_entity("circuit")
        assert store.dirty is True

    def test_delete_entity_sets_dirty(self) -> None:
        """Of two circuits, since the panel refuses a config with none."""
        store = ConfigStore()
        store.load_from_yaml(MINIMAL_YAML.replace("    tabs: [1]\n", _SECOND_CIRCUIT))
        store.delete_entity("light_1")
        assert store.dirty is True

    def test_update_entity_sets_dirty(self) -> None:
        store = ConfigStore()
        store.load_from_yaml(MINIMAL_YAML)
        store.update_entity("light_1", {"name": "New Name"})
        assert store.dirty is True

    def test_update_entity_profile_sets_dirty(self) -> None:
        store = ConfigStore()
        store.load_from_yaml(MINIMAL_YAML)
        store.update_entity_profile("light_1", {h: 0.5 for h in range(24)})
        assert store.dirty is True

    def test_save_to_file_clears_dirty(self, tmp_path: Path) -> None:
        store = ConfigStore()
        store.load_from_yaml(MINIMAL_YAML)
        store.update_panel_config({"serial_number": "CHANGED"})
        assert store.dirty is True
        out = tmp_path / "out.yaml"
        store.save_to_file(out)
        assert store.dirty is False
        assert out.exists()

    def test_load_after_dirty_clears_flag(self) -> None:
        store = ConfigStore()
        store.load_from_yaml(MINIMAL_YAML)
        store.update_panel_config({"serial_number": "CHANGED"})
        assert store.dirty is True
        store.load_from_yaml(MINIMAL_YAML)
        assert store.dirty is False


class TestDirtyStateAfterMutation:
    """Tests for dirty flag transitions across mutations and loads."""

    def test_clean_store_reports_not_dirty(self) -> None:
        store = ConfigStore()
        store.load_from_yaml(MINIMAL_YAML)
        assert store.dirty is False

    def test_mutated_store_reports_dirty(self) -> None:
        store = ConfigStore()
        store.load_from_yaml(MINIMAL_YAML)
        store.update_panel_config({"serial_number": "X"})
        assert store.dirty is True


class TestSaveToFile:
    """Tests for save_to_file round-trip."""

    def test_saved_file_is_valid_yaml(self, tmp_path: Path) -> None:
        store = ConfigStore()
        store.load_from_yaml(MINIMAL_YAML)
        store.update_panel_config({"serial_number": "SAVED"})
        out = tmp_path / "saved.yaml"
        store.save_to_file(out)

        # Reload and verify
        store2 = ConfigStore()
        store2.load_from_file(out)
        assert store2.get_panel_config()["serial_number"] == "SAVED"
        assert store2.dirty is False


@pytest.mark.parametrize(
    ("section", "fed"), [("pv", "solar_inverter"), ("bess", "garage_outlets")], ids=["pv", "bess"]
)
def test_deleting_the_circuit_a_feed_names_drops_the_feed(
    tmp_path: Path, section: str, fed: str
) -> None:
    """A feed naming a deleted circuit would name nothing, which the panel refuses."""
    config: dict[str, object] = yaml.safe_load(PANEL_CONFIG.read_text(encoding="utf-8"))
    fed_section = config[section]
    assert isinstance(fed_section, dict)
    fed_section["feed"] = fed
    store = ConfigStore()
    store.load_from_file(write_config(tmp_path / "panel.yaml", config))

    store.delete_entity(fed)

    exported = yaml.safe_load(store.export_yaml())
    assert "feed" not in exported[section]


_BATTERY_EDITS: Final = {
    "add_bess": lambda store: store.add_bess(),
    "update_bess_config": lambda store: store.update_bess_config({"max_charge_power": "5000"}),
    "remove_bess": lambda store: store.remove_bess(),
    "update_bess_active_days": lambda store: store.update_bess_active_days([0, 1]),
    "update_battery_charge_mode": lambda store: store.update_battery_charge_mode("backup-only"),
    "update_battery_profile": lambda store: store.update_battery_profile({8: "charge"}),
    "apply_battery_preset": lambda store: store.apply_battery_preset("post_solar_discharge"),
}


@pytest.mark.parametrize("edit", list(_BATTERY_EDITS))
def test_a_dashboard_battery_edit_refuses_a_list_and_leaves_it(tmp_path: Path, edit: str) -> None:
    """The dashboard edits one battery; several are configured in YAML, and an edit
    there would overwrite them, so it is refused and nothing changes, on disk either."""
    config: dict[str, object] = yaml.safe_load(PANEL_CONFIG.read_text(encoding="utf-8"))
    first = config["bess"]
    assert isinstance(first, dict)
    first["grid_forming"] = False
    second = {
        **first,
        "serial_number": "SIM-BESS-32T-TANDEMS-002",
        "relative_position": "IN_PANEL",
        "feed": "heat_pump_backup",
    }
    config["bess"] = [first, second]
    path = write_config(tmp_path / "panel.yaml", config)
    on_disk = path.read_bytes()
    store = ConfigStore()
    store.load_from_file(path)
    held = store.export_yaml()

    with pytest.raises(
        EditRefused,
        match=(
            r"^This config lists its batteries in YAML \(2\); the dashboard edits a single "
            r"bess mapping, so edit them in the config file$"
        ),
    ):
        _BATTERY_EDITS[edit](store)

    assert store.export_yaml() == held
    assert store.dirty is False
    assert path.read_bytes() == on_disk


def test_deleting_the_circuit_a_listed_battery_s_feed_names_is_refused(tmp_path: Path) -> None:
    """A listed battery is YAML's to edit, so its feed is not dropped: the circuit stays."""
    config: dict[str, object] = yaml.safe_load(PANEL_CONFIG.read_text(encoding="utf-8"))
    first = config["bess"]
    assert isinstance(first, dict)
    first["grid_forming"] = False
    second = {
        **first,
        "serial_number": "SIM-BESS-32T-TANDEMS-002",
        "relative_position": "IN_PANEL",
        "feed": "heat_pump_backup",
    }
    config["bess"] = [first, second]
    store = ConfigStore()
    store.load_from_file(write_config(tmp_path / "panel.yaml", config))
    held = store.export_yaml()

    with pytest.raises(EditRefused, match=r"bess\[1\]\.feed 'heat_pump_backup' names no circuit"):
        store.delete_entity("heat_pump_backup")

    assert store.export_yaml() == held


def test_the_energy_projection_counts_every_listed_battery(tmp_path: Path) -> None:
    config: dict[str, object] = yaml.safe_load(PANEL_CONFIG.read_text(encoding="utf-8"))
    first = config["bess"]
    assert isinstance(first, dict)
    first["grid_forming"] = False
    one = ConfigStore()
    one.load_from_file(write_config(tmp_path / "one.yaml", config))
    config["bess"] = [
        first,
        {
            **first,
            "serial_number": "SIM-BESS-32T-TANDEMS-002",
            "relative_position": "IN_PANEL",
            "feed": "heat_pump_backup",
        },
    ]
    two = ConfigStore()
    two.load_from_file(write_config(tmp_path / "two.yaml", config))

    [one_day] = one.compute_energy_projection("week")[:1]
    [two_days] = two.compute_energy_projection("week")[:1]

    assert one_day["battery_kwh"] != 0
    assert two_days["battery_kwh"] == 2 * float(one_day["battery_kwh"])
