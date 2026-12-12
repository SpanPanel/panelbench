"""Tests for the app's one-time move of configs into its own config folder.

As in ``test_run_sh_seed_configs.py``, the function under test is extracted from
the shipped ``run.sh`` and executed rather than restated here.

Earlier releases kept configs in Home Assistant's config folder, at
``/config/panelbench``, which the app now sees read-only at
``/homeassistant/panelbench``. Its own folder, ``/config``, starts empty, so the
first start copies the user's files across: never a ``ref_*`` template, which the
release lays down itself, never over a file already there, never deleting the
original, and at most once.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import yaml

_RUN_SH = Path(__file__).parent.parent / "panelbench" / "run.sh"
_CONFIG_YAML = _RUN_SH.with_name("config.yaml")
_MARKER = ".config_migration_done"

_CLONE = "panel_config:\n  serial_number: sim-clone-1\n"
_TEMPLATE = "panel_config:\n  serial_number: sim-ref-1\n"


def _migrate(old_dir: Path, new_dir: Path) -> str:
    """Run run.sh's ``migrate_configs`` from *old_dir* into *new_dir* and return its log."""
    source = _RUN_SH.read_text()
    match = re.search(r"^migrate_configs\(\) \{.*?^\}", source, re.MULTILINE | re.DOTALL)
    assert match, "run.sh no longer defines migrate_configs()"

    # Mirrors run.sh: the same `set` flags, then the function and its call.
    script = f'set -euo pipefail\n{match.group(0)}\nmigrate_configs "$1" "$2"\n'
    result = subprocess.run(
        ["bash", "-c", script, "run.sh", str(old_dir), str(new_dir)],
        capture_output=True,
        text=True,
        env={"PATH": "/usr/bin:/bin"},
        check=True,
    )
    return result.stdout


def _dirs(tmp_path: Path) -> tuple[Path, Path]:
    old_dir = tmp_path / "homeassistant-panelbench"
    new_dir = tmp_path / "app-config"
    old_dir.mkdir()
    new_dir.mkdir()
    return old_dir, new_dir


def test_the_users_files_are_copied_and_each_is_logged(tmp_path: Path) -> None:
    """Clones, the history databases beside them, the resume marker and the
    dashboard's rate cache all move; the release's ``ref_*`` templates do not."""
    old_dir, new_dir = _dirs(tmp_path)
    (old_dir / "MAIN_32_TANDEMS.yaml").write_text(_CLONE)
    (old_dir / "MAIN_32_TANDEMS_history.db").write_bytes(b"SQLite format 3\x00")
    (old_dir / ".last_config").write_text("MAIN_32_TANDEMS.yaml")
    (old_dir / "rates").mkdir()
    (old_dir / "rates" / "rates_cache.yaml").write_text("rates: {}\n")
    (old_dir / "ref_MAIN_40.yaml").write_text(_TEMPLATE)

    log = _migrate(old_dir, new_dir)

    assert (new_dir / "MAIN_32_TANDEMS.yaml").read_text() == _CLONE
    assert (new_dir / "MAIN_32_TANDEMS_history.db").read_bytes() == b"SQLite format 3\x00"
    assert (new_dir / ".last_config").read_text() == "MAIN_32_TANDEMS.yaml"
    assert (new_dir / "rates" / "rates_cache.yaml").read_text() == "rates: {}\n"
    assert not (new_dir / "ref_MAIN_40.yaml").exists()
    for name in ("MAIN_32_TANDEMS.yaml", "MAIN_32_TANDEMS_history.db", ".last_config", "rates"):
        assert f"Config migration: copied {name} from {old_dir}" in log
    assert "ref_MAIN_40.yaml" not in log


def test_the_old_folder_is_left_as_it_was(tmp_path: Path) -> None:
    old_dir, new_dir = _dirs(tmp_path)
    (old_dir / "MAIN_32_TANDEMS.yaml").write_text(_CLONE)
    (old_dir / "ref_MAIN_40.yaml").write_text(_TEMPLATE)
    before = sorted(p.name for p in old_dir.iterdir())

    log = _migrate(old_dir, new_dir)

    assert sorted(p.name for p in old_dir.iterdir()) == before
    assert (old_dir / "MAIN_32_TANDEMS.yaml").read_text() == _CLONE
    assert f"{old_dir} is left as it was" in log


def test_shipped_templates_alone_do_not_count_as_the_users_configs(tmp_path: Path) -> None:
    """The release lays its templates into the folder at every start, so a folder
    holding only ``ref_*`` is one the user has not used yet."""
    old_dir, new_dir = _dirs(tmp_path)
    (old_dir / "MAIN_32_TANDEMS.yaml").write_text(_CLONE)
    (new_dir / "ref_MAIN_40.yaml").write_text(_TEMPLATE)

    _migrate(old_dir, new_dir)

    assert (new_dir / "MAIN_32_TANDEMS.yaml").read_text() == _CLONE


def test_a_folder_already_holding_the_users_configs_is_not_mixed_with_the_old_one(
    tmp_path: Path,
) -> None:
    old_dir, new_dir = _dirs(tmp_path)
    (old_dir / "OLD_CLONE.yaml").write_text(_CLONE)
    (new_dir / "NEW_CLONE.yml").write_text(_CLONE)

    log = _migrate(old_dir, new_dir)

    assert not (new_dir / "OLD_CLONE.yaml").exists()
    assert "already holds configs" in log
    assert (new_dir / _MARKER).exists()


def test_a_file_already_in_the_new_folder_is_never_overwritten(tmp_path: Path) -> None:
    old_dir, new_dir = _dirs(tmp_path)
    (old_dir / "MAIN_32_TANDEMS.yaml").write_text(_CLONE)
    (old_dir / ".last_config").write_text("MAIN_32_TANDEMS.yaml")
    (new_dir / ".last_config").write_text("ref_MAIN_40.yaml")

    log = _migrate(old_dir, new_dir)

    assert (new_dir / ".last_config").read_text() == "ref_MAIN_40.yaml"
    assert (new_dir / "MAIN_32_TANDEMS.yaml").read_text() == _CLONE
    assert "kept the existing .last_config" in log


def test_a_file_that_cannot_be_copied_is_reported_and_the_rest_still_move(
    tmp_path: Path,
) -> None:
    """The original is still there to copy by hand, so one bad file must not stop
    the app from starting, under ``set -e``, or the others from moving."""
    old_dir, new_dir = _dirs(tmp_path)
    unreadable = old_dir / "A_UNREADABLE.yaml"
    unreadable.write_text(_CLONE)
    unreadable.chmod(0)
    (old_dir / "MAIN_32_TANDEMS.yaml").write_text(_CLONE)

    log = _migrate(old_dir, new_dir)

    assert "WARNING: Config migration: could not copy A_UNREADABLE.yaml" in log
    assert (new_dir / "MAIN_32_TANDEMS.yaml").read_text() == _CLONE
    assert (new_dir / _MARKER).exists()


def test_it_runs_at_most_once(tmp_path: Path) -> None:
    """A config the user deletes after the copy must not come back on the next start."""
    old_dir, new_dir = _dirs(tmp_path)
    (old_dir / "MAIN_32_TANDEMS.yaml").write_text(_CLONE)

    _migrate(old_dir, new_dir)
    assert (new_dir / _MARKER).exists()
    (new_dir / "MAIN_32_TANDEMS.yaml").unlink()

    log = _migrate(old_dir, new_dir)

    assert not (new_dir / "MAIN_32_TANDEMS.yaml").exists()
    assert log == ""


def test_with_no_old_folder_nothing_is_copied_and_it_is_not_tried_again(
    tmp_path: Path,
) -> None:
    """A fresh install: nothing to move, nothing logged, and the check is not repeated."""
    new_dir = tmp_path / "app-config"
    new_dir.mkdir()
    old_dir = tmp_path / "absent"

    log = _migrate(old_dir, new_dir)

    assert log == ""
    assert (new_dir / _MARKER).exists()
    assert sorted(p.name for p in new_dir.iterdir()) == [_MARKER]


def test_the_app_mounts_the_folders_run_sh_reads() -> None:
    """``run.sh`` names container paths; only ``config.yaml``'s ``map`` puts anything
    there. The app's own folder is mounted at ``/config`` writable, and Home
    Assistant's at ``/homeassistant`` read-only, which the copy needs no more than."""
    manifest = yaml.safe_load(_CONFIG_YAML.read_text(encoding="utf-8"))
    mounts = {entry["type"]: entry.get("read_only", True) for entry in manifest["map"]}
    assert mounts == {"app_config": False, "homeassistant_config": True}

    source = _RUN_SH.read_text()
    assert re.search(r'^CONFIG_DIR="/config"$', source, re.MULTILINE)
    assert re.search(r'^PREVIOUS_CONFIG_DIR="/homeassistant/panelbench"$', source, re.MULTILINE)
    assert re.search(r'^LEGACY_CONFIG_DIR="/homeassistant/span_simulator"$', source, re.MULTILINE)
    assert re.search(
        r'^migrate_configs "\$\{PREVIOUS_CONFIG_DIR\}" "\$\{CONFIG_DIR\}"$', source, re.MULTILINE
    )
