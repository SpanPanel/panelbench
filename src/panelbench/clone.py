"""eBus-to-YAML translation — converts a discovered panel into a simulator config.

Pure data transformation: takes a panel's tree of discovered Homie devices — scraped
from a live panel, or read back from a published capture — and produces a complete
YAML config dict matching the ``SimulationConfig`` TypedDict shape.

Design principles:
  - Each circuit gets its own template (``clone_{first position}``, with a suffix for
    each further circuit sharing that position) for per-circuit
    fidelity.  Users can consolidate via the dashboard later.
  - Energy profile mode is inferred from the circuit's ``connection`` capability,
    which names the DER it feeds.
  - No unit conversion is needed — all eBus power values are in watts.
  - The clone serial is ``{original_serial}-clone``.
"""

from __future__ import annotations

import json
import logging
import math
import re
from collections.abc import Callable, Collection, Mapping
from datetime import UTC, datetime
from types import MappingProxyType
from typing import TYPE_CHECKING, Final

import yaml
from ebus_panel_sim import EmitterError, PanelDefinition, Variant
from ebus_panel_sim.capture import CaptureError, Device, Tree, definition_from_tree
from ebus_sdk import DiscoveredDevice

from panelbench.breakers import breaker_misfit
from panelbench.device_numbers import hex_of, number_of
from panelbench.emitter_adapter import commissioning
from panelbench.emitter_adapter.instance_ids import published_serial
from panelbench.hardware import publishes_shared_breakers, relay_locks_priority, variant_for
from panelbench.panel_models import model_positions, panel_spaces, reported_model
from panelbench.validation import validate_yaml_config

# Homie node type strings used by the scraping path to identify entity classes from
# a discovered panel's MQTT topology. Inlined here (rather than imported from a
# central module) because the scraping path is the only consumer post-emitter cutover.
TYPE_PANEL = "energy.ebus.device.distribution-enclosure"
TYPE_CIRCUIT = "energy.ebus.device.circuit"
TYPE_BESS = "energy.ebus.device.bess"
TYPE_PV = "energy.ebus.device.pv"
TYPE_EVSE = "energy.ebus.device.evse"
TYPE_MID = "energy.ebus.device.mid"
TYPE_LUGS = "energy.ebus.device.lugs"

COMMISSIONED_SYSTEM_FEEDS: Final[Mapping[str, str]] = MappingProxyType(
    {TYPE_PV: "pv", TYPE_BESS: "backup"}
)
"""The system a commissioned circuit belongs to, by the type of device it feeds."""

COMMISSIONED_SYSTEM_NAMES: Final[Mapping[str, str]] = MappingProxyType(
    {"Commissioned PV System": "pv", "Commissioned Backup System": "backup"}
)
"""The names a SPAN panel gives the circuits it adds for a commissioned system.

Read only when a circuit publishes no ``connection`` to say what it feeds: the name
is the user's to change, and a renamed circuit is commissioned all the same.
"""

# A main breaker rating for a panel that publishes none, reported when used: the
# config has no way yet to say a panel has none.
_DEFAULT_MAIN_BREAKER_A: Final = 200
# What sizes the simulated power range of a circuit that publishes no rating. Only
# that: the clone records the rating as absent, and publishes none of its own.
_MODELLING_BREAKER_A: Final = 20

# What sizes the simulated battery of a panel that declares its capacity and publishes
# none. Only that: the capacity stays unvalued on the wire.
_MODELLING_BESS_KWH: Final = 13.5

# A battery that publishes no `info/nominal-power` is given 5 kW per 13.5 kWh, a
# Powerwall 2's continuous rating: the most common battery behind these panels, and
# one that scales exactly for a stack of them (six, 81 kWh, are 30 kW).
_BESS_W_PER_KWH_UNPUBLISHED: Final = 5000.0 / 13.5

# What a panel publishing no size is rounded up to from its highest occupied space.
_STANDARD_PANEL_SIZES: Final = (16, 24, 32, 40, 48)

if TYPE_CHECKING:
    from pathlib import Path

    from panelbench.scraper import ScrapedPanel

_LOGGER = logging.getLogger(__name__)

# The `info` properties a clone carries for each kind of DER, and the config key each
# is written to. Each set is exactly what `spec_generator` publishes from that key, so
# a clone republishes what it read: a PV circuit's and an EVSE circuit's keys, and the
# top-level `bess` section's.
_PV_IDENTITY: Final = (
    ("serial-number", "serial_number"),
    ("model", "model"),
    ("vendor-name", "vendor"),
    ("firmware-version", "firmware_version"),
)
_EVSE_IDENTITY: Final = (
    ("serial-number", "serial_number"),
    ("firmware-version", "firmware_version"),
)
# A battery's MID publishes its own identity, which the clone keeps on the battery's
# section under the keys `spec_generator` builds the MID from.
_MID_IDENTITY: Final = (
    ("vendor-name", "mid_vendor"),
    ("serial-number", "mid_serial_number"),
    ("model", "mid_product_name"),
    ("firmware-version", "mid_firmware_version"),
    ("hardware-version", "mid_hardware_version"),
)
_BESS_IDENTITY: Final = (
    ("vendor-name", "vendor"),
    ("model", "model"),
    ("part-number", "part_number"),
    ("serial-number", "serial_number"),
    ("firmware-version", "firmware_version"),
)


def make_clone_serial(original_serial: str) -> str:
    """Derive the clone serial from an original panel serial.

    The serial it publishes under (``published_serial``), with ``-clone`` appended.
    """
    return f"{published_serial(original_serial)}-clone"


_NIGHT_CHARGING_HOURS: dict[int, float] = {
    0: 1.0,
    1: 1.0,
    2: 1.0,
    3: 1.0,
    4: 1.0,
    5: 1.0,
    6: 0.0,
    7: 0.0,
    8: 0.0,
    9: 0.0,
    10: 0.0,
    11: 0.0,
    12: 0.0,
    13: 0.0,
    14: 0.0,
    15: 0.0,
    16: 0.0,
    17: 0.0,
    18: 0.0,
    19: 0.0,
    20: 0.0,
    21: 0.0,
    22: 0.0,
    23: 0.0,
}


# ------------------------------------------------------------------
# Public API
# ------------------------------------------------------------------


def translate_scraped_panel(
    scraped: ScrapedPanel,
    *,
    host: str | None = None,
) -> dict[str, object]:
    """Translate a scraped panel into a simulator config dict.

    Args:
        scraped: The scraped panel data.
        host: Source panel IP/hostname (stored in panel_source for refresh).

    Returns a dict matching the ``SimulationConfig`` TypedDict shape,
    ready for YAML serialisation and ``validate_yaml_config()``.
    """
    return translate_panel_tree(scraped.serial_number, scraped.devices, host=host)


def translate_panel_tree(
    panel_device_id: str,
    devices: Mapping[str, DiscoveredDevice],
    *,
    host: str | None = None,
    variant: Variant | None = None,
) -> dict[str, object]:
    """Translate a panel's device tree into a simulator config dict.

    Args:
        panel_device_id: The panel's Homie device id, which roots the tree. On a
            live SPAN panel it is the serial number.
        devices: Every discovered device; only *panel_device_id*'s tree is read.
        host: Source panel IP/hostname (stored in panel_source for refresh). What it
            takes to reach the panel there is kept in the ``PanelSecretsStore``,
            never in the config.
        variant: The variant the panel publishes, where its source says, as a
            definition does. It outranks the one the panel's hardware version
            selects, and is recorded where the two differ. A live panel says none.

    Returns a dict matching the ``SimulationConfig`` TypedDict shape,
    ready for YAML serialisation and ``validate_yaml_config()``.

    Raises:
        ValueError: The panel publishes circuits sharing a breaker, which the variant
            it publishes cannot (``publishes_shared_breakers``), or names as one
            breaker circuits that cannot be one (``breakers``); or it publishes
            several batteries that a clone cannot (``_refuse_unclonable_batteries``).
            Either way the clone would not publish what the panel does, so there is
            none.
    """
    circuit_nodes = _devices_of_type(devices, panel_device_id, TYPE_CIRCUIT)
    bess_nodes = _devices_of_type(devices, panel_device_id, TYPE_BESS)
    pv_nodes = _devices_of_type(devices, panel_device_id, TYPE_PV)
    evse_nodes = _devices_of_type(devices, panel_device_id, TYPE_EVSE)
    reading = _emitter_reading(devices, panel_device_id)
    unvalued = _unvalued_by_device(reading)
    hardware = _get_prop(devices, panel_device_id, "info", "hardware-version") or ""
    inferred = variant_for(hardware)
    published = inferred if variant is None else variant

    # Build feed cross-reference: circuit_uuid → device_type
    feed_map = _build_feed_map(devices, circuit_nodes)

    # Extract panel-level values. A panel declaring no main breaker has none; one
    # declaring it unvalued still has one, which the modelling needs a size for.
    main_breaker = _int_prop(devices, panel_device_id, "breaker", "rating") or None
    if main_breaker is None and _declares(devices, panel_device_id, "breaker", "rating"):
        _LOGGER.warning(
            "Panel %s publishes no breaker/rating; cloning it with a %d A main breaker",
            panel_device_id,
            _DEFAULT_MAIN_BREAKER_A,
        )
        main_breaker = _DEFAULT_MAIN_BREAKER_A

    total_tabs = _derive_total_tabs(devices, panel_device_id, circuit_nodes)

    clone_serial = make_clone_serial(panel_device_id)

    panel_config: dict[str, object] = {
        "serial_number": clone_serial,
        "total_tabs": total_tabs,
        "main_size": main_breaker,
        "latitude": 37.7,
        "longitude": -122.4,
        **commissioning.config_values(
            commissioning.SITE_LOCATION, _published_by(devices, panel_device_id)
        ),
    }
    panel_device = devices.get(panel_device_id)
    panel_description = panel_device.description if panel_device is not None else None
    if isinstance(panel_description, dict) and isinstance(panel_description.get("name"), str):
        panel_config["display_name"] = panel_description["name"]
    vendor = _get_prop(devices, panel_device_id, "info", "vendor-name")
    if vendor:
        panel_config["vendor_name"] = vendor
    model = _get_prop(devices, panel_device_id, "info", "model")
    if model:
        panel_config["model"] = model
    _copy_envelope(devices, panel_device_id, panel_config)
    _copy_site_values(devices, panel_device_id, panel_config)
    _copy_commissioning(devices, panel_device_id, panel_config, unvalued)
    shed_threshold = _soc_shed_threshold(devices, panel_device_id)
    if shed_threshold is not None:
        panel_config["soc_shed_threshold"] = shed_threshold

    # Build per-circuit templates and definitions
    templates: dict[str, dict[str, object]] = {}
    circuits: list[dict[str, object]] = []
    outside_meters: list[dict[str, object]] = []
    used_tabs: set[int] = set()
    keys = _circuit_keys(devices, circuit_nodes)
    siblings = _breaker_siblings(devices, keys)
    if siblings and not publishes_shared_breakers(published):
        raise ValueError(
            _unpublishable_breakers(panel_device_id, hardware, published, keys, siblings)
        )

    for node_uuid in sorted(circuit_nodes):
        if _meters_outside_the_panel(devices, node_uuid):
            outside_meters.append(
                _outside_meter(
                    len(outside_meters) + 1, unvalued.get(node_uuid, []), number_of(node_uuid)
                )
            )
            continue
        result = _translate_circuit(
            devices,
            node_uuid,
            feed_map,
            unvalued.get(node_uuid, []),
            published,
            keys,
            siblings,
        )
        if result is None:
            continue

        template_name, template, circuit_def, tabs = result
        templates[template_name] = template
        circuits.append(circuit_def)
        used_tabs.update(tabs)

    # Enrich PV circuit template; an inverter no circuit feeds is the `pv` section's
    unfed_pv: list[str] = []
    for pv_id in pv_nodes:
        if _circuit_feeding(devices, circuit_nodes, pv_id) is None:
            unfed_pv.append(pv_id)
        else:
            _enrich_pv_template(devices, circuit_nodes, pv_id, templates, circuits, keys)
    fed_pv = len(pv_nodes) - len(unfed_pv)

    # Enrich EVSE circuit templates
    for evse_id in evse_nodes:
        _enrich_evse_template(devices, circuit_nodes, evse_id, templates, circuits, unvalued, keys)

    # Unmapped tabs: the spaces of the model the clone reports that no circuit is on, so
    # a MAIN 16 or MAIN 40, whose spaces start at 9, lists none below 9.
    spaces = panel_spaces(panel_config)
    unmapped = [space for space in spaces if space not in used_tabs]
    outside = sorted(space for space in used_tabs if space not in spaces)
    if outside:
        # The positions are the integration's client's, and only the MAIN 16's and MAIN
        # 40's rest on a capture, so a real panel disagreeing with them is worth saying.
        _LOGGER.warning(
            "Panel %s reports model %s, whose spaces are %d to %d, but has circuits on %s",
            panel_device_id,
            reported_model(panel_config),
            spaces.start,
            spaces.stop - 1,
            ", ".join(str(space) for space in outside),
        )

    config: dict[str, object] = {
        "panel_config": panel_config,
        "circuit_templates": templates,
        "circuits": circuits,
        "unmapped_tabs": unmapped,
        "simulation_params": {
            "update_interval": 5,
            "time_acceleration": 1.0,
            "noise_factor": 0.02,
            "enable_realistic_behaviors": True,
        },
    }
    if outside_meters:
        config["outside_meters"] = outside_meters
    if unfed_pv:
        config["pv"] = _pv_section(devices, unfed_pv, fed=fed_pv)
    lugs = _lugs_config(devices, panel_device_id, unvalued)
    if lugs:
        config["lugs"] = lugs
    # A panel publishing its upstream lugs alone has no feedthrough, as release 202645
    # publishes a hardware 3.0 panel without one; earlier releases publish both.
    if _lugs_directions(devices, panel_device_id) == {"upstream"}:
        panel_config["feedthrough"] = False
    # The segment a hardware 3.0 panel's numbered devices publish under from release
    # 202645, where its ids carry one.
    if (segment := hex_of(panel_device_id, devices)) is not None:
        panel_config["device_id_hex"] = segment

    # The panel's firmware decides which side of SPAN release 202639 the clone
    # publishes (the BESS meter's sign, the EVSE limit), so a clone of a panel on an
    # earlier release must keep it rather than inherit the simulator's own string.
    firmware = _get_prop(devices, panel_device_id, "info", "firmware-version")
    if firmware:
        config["firmware_version"] = firmware

    # Published as info/hardware-version and, from SPAN release 202639, reported by
    # the status endpoint, so a clone reports the source panel's value on both.
    if hardware:
        config["hardware_version"] = hardware
    if published != inferred:
        config["variant"] = published

    # Build top-level BESS config (only when a battery is actually connected): one
    # battery's mapping, as every config has always written it, or a list of several.
    mid_nodes = _devices_of_type(devices, panel_device_id, TYPE_MID)
    batteries: dict[str, dict[str, object]] = {}
    for bess_id in bess_nodes:
        bess_cfg = _build_bess_config(
            devices, panel_device_id, bess_id, mid_nodes, circuit_nodes, unvalued, keys
        )
        if bess_cfg is not None:
            if bess_id in _hybrid_batteries(reading):
                bess_cfg["inverter_type"] = "hybrid"
            batteries[bess_id] = bess_cfg
    if len(batteries) > 1:
        _refuse_unclonable_batteries(devices, panel_device_id, batteries, mid_nodes)
    if len(batteries) == 1:
        config["bess"] = next(iter(batteries.values()))
    elif batteries:
        config["bess"] = list(batteries.values())

    if host is not None:
        panel_source: dict[str, object] = {
            "origin_serial": panel_device_id,
            "host": host,
            "last_synced": datetime.now(UTC).isoformat(),
        }
        # Snapshot the original BESS config so the modeling Before pass
        # can reconstruct the clone-time energy system accurately.
        if "bess" in config:
            import copy

            panel_source["original_bess"] = copy.deepcopy(config["bess"])
        config["panel_source"] = panel_source

    _LOGGER.info(
        "Translated panel %s: %d circuits, %d templates, bess=%s, pv=%s, evse=%s",
        clone_serial,
        len(circuits),
        len(templates),
        bool(bess_nodes),
        bool(pv_nodes),
        bool(evse_nodes),
    )

    return config


def update_config_from_scrape(
    config: dict[str, object],
    scraped: ScrapedPanel,
) -> bool:
    """Update an existing config dict with fresh values from a scrape.

    Patches energy seeds and ``panel_source.last_synced`` in-place.
    Used by the startup refresh path.

    Note: typical_power is intentionally *not* updated here.  The eBus
    ``active-power`` property is an instantaneous snapshot, not a
    representative average.  The HA integration derives a more meaningful
    typical_power from historical observation and pushes it via
    ``apply_usage_profiles``.

    Returns True if any values were changed.
    """
    templates = config.get("circuit_templates")
    if not isinstance(templates, dict):
        return False

    circuit_nodes = _devices_of_type(scraped.devices, scraped.serial_number, TYPE_CIRCUIT)
    keys = _circuit_keys(scraped.devices, circuit_nodes)
    shared = _shared_with_by_circuit(config)
    template_of = _template_by_circuit(config)

    changed = False

    for node_uuid in circuit_nodes:
        if node_uuid not in keys:
            continue

        # Update energy seeds. Enclosure frame: `exported-energy` is the
        # enclosure exporting to the circuit (consumption), `imported-energy` is
        # the circuit backfeeding the enclosure (production). See the seeding
        # comment in `_translate_circuit`. A breaker the config records takes its one
        # register on each of its circuits, a circuit the scrape left out included.
        mates = shared.get(_circuit_id(keys[node_uuid]), [])
        breaker = _breaker_nodes(node_uuid, keys, mates)
        exported = _breaker_register(scraped.devices, breaker, "exported-energy")
        imported = _breaker_register(scraped.devices, breaker, "imported-energy")
        own = _template_name(keys[node_uuid])
        for template_name in dict.fromkeys(
            [own, *(template_of[m] for m in mates if m in template_of)]
        ):
            template = templates.get(template_name)
            ep = template.get("energy_profile") if isinstance(template, dict) else None
            if not isinstance(ep, dict):
                continue
            changed = _seed(ep, "initial_consumed_energy_wh", exported) or changed
            changed = _seed(ep, "initial_produced_energy_wh", imported) or changed

    # Update last_synced timestamp
    panel_source = config.get("panel_source")
    if isinstance(panel_source, dict):
        panel_source["last_synced"] = datetime.now(UTC).isoformat()
        changed = True

    return changed


def clone_config_path(config_dir: Path, original_serial: str) -> Path:
    """Return the default clone config path for a given serial."""
    return config_dir / f"{original_serial}-clone.yaml"


def write_clone_config(
    config: dict[str, object],
    config_dir: Path,
    original_serial: str,
    *,
    filename: str | None = None,
) -> Path:
    """Validate and write a cloned config to the config directory.

    Args:
        config: The config dict to write.
        config_dir: Directory to write into.
        original_serial: Original panel serial (used for default filename).
        filename: Optional custom filename override (must end with .yaml).

    Returns the path to the written file.

    Raises:
        ValueError: If the config fails validation.
    """
    validate_yaml_config(config)

    if filename is None:
        filename = f"{original_serial}-clone.yaml"
    output_path = config_dir / filename
    output_path.write_text(
        yaml.dump(config, default_flow_style=False, sort_keys=False),
        encoding="utf-8",
    )

    _LOGGER.info("Wrote clone config to %s", output_path)
    return output_path


def update_config_location(config_path: Path, latitude: float, longitude: float) -> str:
    """Update latitude, longitude, and timezone in a YAML config file.

    Reads the existing config, sets the new coordinates and derived
    IANA timezone, then writes the file back.

    Args:
        config_path: Path to the YAML config file.
        latitude: Degrees north.
        longitude: Degrees east.

    Returns:
        The resolved IANA timezone string.

    Raises:
        ValueError: If the file does not contain a valid config dict.
    """
    raw = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        msg = f"Invalid config format in {config_path}"
        raise ValueError(msg)

    panel_cfg = raw.get("panel_config", {})
    panel_cfg["latitude"] = latitude
    panel_cfg["longitude"] = longitude

    from timezonefinder import TimezoneFinder

    tz_result = TimezoneFinder().timezone_at(lat=latitude, lng=longitude)
    tz_name: str = str(tz_result) if tz_result is not None else "America/Los_Angeles"
    panel_cfg["time_zone"] = tz_name

    raw["panel_config"] = panel_cfg

    config_path.write_text(
        yaml.dump(raw, default_flow_style=False, sort_keys=False),
        encoding="utf-8",
    )

    _LOGGER.info(
        "Updated location in %s: %.4f, %.4f → %s",
        config_path.name,
        latitude,
        longitude,
        tz_name,
    )
    return tz_name


# ------------------------------------------------------------------
# Internal helpers
# ------------------------------------------------------------------


# --- property access ------------------------------------------------------------
#
# These read the discovered tree rather than a topic map. Under parent/child every
# entity is its own Homie device with its own namespace, so a property is addressed
# by (device id, capability, property) instead of by string-building
# `<panel>/<node>/<prop>`. The SDK already resolved the topics during discovery;
# rebuilding them here would be a second implementation of the same rule, which is
# exactly the drift the emitting side avoids by asking the graph for its topics.


def _get_prop(
    devices: Mapping[str, DiscoveredDevice],
    device_id: str,
    capability: str,
    prop: str,
) -> str | None:
    """A single property value from the discovered tree, or None if absent."""
    device = devices.get(device_id)
    if device is None:
        return None
    value = device.get_property(capability, prop)
    return None if value is None else str(value)


def _float_prop(
    devices: Mapping[str, DiscoveredDevice],
    device_id: str,
    capability: str,
    prop: str,
) -> float | None:
    """A float property, or None if absent or unparseable."""
    raw = _get_prop(devices, device_id, capability, prop)
    if raw is None:
        return None
    try:
        value = float(raw)
    except ValueError:
        return None
    # `inf` and `nan` parse, and mean nothing a config can carry: read them as unpublished.
    return value if math.isfinite(value) else None


def _int_prop(
    devices: Mapping[str, DiscoveredDevice],
    device_id: str,
    capability: str,
    prop: str,
) -> int | None:
    """An integer property, tolerating a float-formatted payload."""
    value = _float_prop(devices, device_id, capability, prop)
    return None if value is None else int(value)


def _bool_prop(
    devices: Mapping[str, DiscoveredDevice],
    device_id: str,
    capability: str,
    prop: str,
) -> bool | None:
    """A boolean property (Homie convention: the strings ``true`` / ``false``)."""
    raw = _get_prop(devices, device_id, capability, prop)
    if raw is None:
        return None
    return raw.lower() == "true"


def _declares(
    devices: Mapping[str, DiscoveredDevice],
    device_id: str,
    capability: str,
    prop: str,
) -> bool:
    """Whether the device's ``$description`` declares the property, valued or not."""
    device = devices.get(device_id)
    if device is None or not isinstance(device.description, dict):
        return False
    return prop in device.get_node_properties(capability)


def _is_settable(
    devices: Mapping[str, DiscoveredDevice],
    device_id: str,
    capability: str,
    prop: str,
) -> bool:
    """Whether the panel declared this property settable, from its ``$description``.

    A declaration question, not a value one — the other helpers here read published
    values, and settability is never published as one. Homie 5 defaults ``$settable``
    to false, so an absent attribute and an explicit ``false`` are the same claim, and
    firmware publishes the absence.

    A device with no description at all reads as settable, so a capture that lost the
    declarations does not silently commission every circuit's lock.
    """
    device = devices.get(device_id)
    if device is None or not device.description:
        return True
    declaration = device.get_node_properties(capability).get(prop)
    if not isinstance(declaration, dict):
        return True
    return declaration.get("settable") is True


def _spaces_prop(
    devices: Mapping[str, DiscoveredDevice],
    device_id: str,
) -> list[int]:
    """The breaker positions a circuit occupies, from ``info/spaces``.

    Replaces the flat schema's ``space`` (a single integer) plus ``dipole`` (a bool
    whose True meant "also occupies space + 2"). v1.0 publishes the positions
    directly as a comma-separated string, so the +2 split-phase convention is no
    longer inferred here — the panel states it.
    """
    raw = _get_prop(devices, device_id, "info", "spaces")
    if not raw:
        return []
    out: list[int] = []
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        try:
            out.append(int(part))
        except ValueError:
            _LOGGER.warning("Circuit %s has unparseable spaces %r", device_id, raw)
            return []
    return out


def _devices_of_type(
    devices: Mapping[str, DiscoveredDevice],
    root: str,
    device_type: str,
) -> list[str]:
    """Device ids of a given Homie ``$type`` belonging to ``root``'s tree.

    Flat read the panel's own ``nodes`` map, which listed every entity. Under
    parent/child each device declares its own type and its own ``root``, so the
    filter is on membership rather than on containment — a broker serving two panels
    hands back both trees in the same namespace.
    """
    out: list[str] = []
    for device_id, device in devices.items():
        if device.root_id != root:
            continue
        description = device.description
        if isinstance(description, dict) and description.get("type") == device_type:
            out.append(device_id)
    return sorted(out)


def _circuit_feeding(
    devices: Mapping[str, DiscoveredDevice],
    circuit_nodes: list[str],
    target_device_id: str,
) -> str | None:
    """The circuit of this panel that feeds ``target_device_id``, or None.

    The reverse of the flat schema's lookup. A DER used to name its circuit through
    ``feed``; now the circuit names the DER through ``connection/feeds-device-id``,
    so finding a DER's circuit means searching the circuits rather than reading one
    property off the DER. Only *circuit_nodes*, this panel's circuits: a broker
    serving two panels hands back both trees, and another device publishing
    ``connection`` is not a circuit of this one.
    """
    for device_id in circuit_nodes:
        if _get_prop(devices, device_id, "connection", "feeds-device-id") == target_device_id:
            return device_id
    return None


def _build_feed_map(
    devices: Mapping[str, DiscoveredDevice],
    circuit_nodes: list[str],
) -> dict[str, str]:
    """Build a mapping from circuit UUID to device type based on feed properties.

    The relationship reversed direction in v1.0. Flat had each DER carry a ``feed``
    naming its circuit; the parent/child model gives the CIRCUIT a ``connection``
    capability naming what it feeds. That is the better direction — the circuit is
    the thing that always exists, so the edge no longer disappears when a DER is
    absent — but it means reading the circuits, not the DERs.

    BESS is deliberately not mapped: its config goes to the top-level ``bess``
    section rather than onto a circuit template.
    """
    kind_by_type = {TYPE_PV: "pv", TYPE_EVSE: "evse"}
    feed_map: dict[str, str] = {}

    for circuit_uuid in circuit_nodes:
        # An inverter published as no device of its own: the circuit says it feeds solar.
        # eBus connection/feeds-role SOLAR
        if _get_prop(devices, circuit_uuid, "connection", "feeds-role") == "SOLAR":
            feed_map[circuit_uuid] = "pv"
            continue
        target = _get_prop(devices, circuit_uuid, "connection", "feeds-device-id")
        if not target:
            continue
        target_type = _get_prop(devices, circuit_uuid, "connection", "feeds-device-type")
        kind = kind_by_type.get(target_type or "")
        if kind is not None:
            feed_map[circuit_uuid] = kind

    return feed_map


def _derive_total_tabs(
    devices: Mapping[str, DiscoveredDevice],
    panel_device_id: str,
    circuit_nodes: list[str],
) -> int:
    """The panel's size, the highest space a clone may place a circuit on: the one its
    ``info/model`` names (``_published_panel_size``), else its highest occupied space.

    Only without a model that names one does the highest breaker position decide,
    rounded up to a standard size, and that undercounts any panel whose top spaces are
    empty.

    A published size the circuits do not fit in is reported and set aside, since the
    clone would place a circuit on a space the panel does not have.
    """
    max_space = 0
    for node_id in circuit_nodes:
        for space in _spaces_prop(devices, node_id):
            max_space = max(max_space, space)

    published = _published_panel_size(devices, panel_device_id)
    if published is not None:
        if published >= max_space:
            return published
        _LOGGER.warning(
            "Panel %s publishes a size of %d (model %s) but has a circuit on space %d; "
            "sizing the clone from its circuits",
            panel_device_id,
            published,
            _get_prop(devices, panel_device_id, "info", "model"),
            max_space,
        )

    for standard_size in _STANDARD_PANEL_SIZES:
        if max_space <= standard_size:
            return standard_size

    return max_space


def _published_panel_size(
    devices: Mapping[str, DiscoveredDevice],
    panel_device_id: str,
) -> int | None:
    """The size the panel's ``info/model`` names: its last position, for a model whose
    positions PanelBench holds (``panel_models.PANEL_POSITIONS``), else its numeric
    suffix (``MAIN_32``).

    A panel publishes no size of its own: upstream's capture derives one from the
    suffix. But a MAIN 16 or MAIN 40 numbers its spaces from 9, to 24 or 48, and a size
    is the highest space a clone may place a circuit on, so the suffix would be short.
    """
    model = _get_prop(devices, panel_device_id, "info", "model") or ""
    positions = model_positions(model)
    if positions is not None:
        return positions[1]
    suffix = re.search(r"(\d+)$", model)
    return int(suffix.group(1)) if suffix else None


def _soc_shed_threshold(
    devices: Mapping[str, DiscoveredDevice],
    panel_device_id: str,
) -> float | None:
    """The off-grid SOC shed threshold from the panel's published ``shed/policy``."""
    raw = _get_prop(devices, panel_device_id, "shed", "policy")
    if raw is None:
        return None
    try:
        threshold = json.loads(raw)["parameters"]["soc-threshold-shed"]
        return float(threshold)
    except (ValueError, KeyError, TypeError):
        _LOGGER.warning(
            "Panel %s publishes a shed/policy with no soc-threshold-shed", panel_device_id
        )
        return None


# The panel envelope's network configuration: the links the panel says it has, and
# the panel_config key each is kept under for the emitter's envelope to publish. Not
# its door or cloud state: those are live state, which the emulator simulates, like
# power, and a copy would freeze them at the moment of the clone.
_ENVELOPE_FLAGS: Final = (("wifi", "wifi_link"), ("ethernet", "ethernet_link"))


def _copy_envelope(
    devices: Mapping[str, DiscoveredDevice],
    panel_device_id: str,
    panel_config: dict[str, object],
) -> None:
    """The panel's network configuration, absences included.

    A panel on Ethernet publishes Wi-Fi down and no SSID; its clone records both, so
    it publishes neither a Wi-Fi link nor PanelBench's default network. The SSID is
    written as null only for a panel that states its links and names no network.
    """
    for prop, key in _ENVELOPE_FLAGS:
        flag = _bool_prop(devices, panel_device_id, "status", prop)
        if flag is not None:
            panel_config[key] = flag
    ssid = _get_prop(devices, panel_device_id, "status", "wifi-ssid")
    if ssid:
        panel_config["wifi_ssid"] = ssid
    elif "wifi_link" in panel_config:
        panel_config["wifi_ssid"] = None


def _copy_site_values(
    devices: Mapping[str, DiscoveredDevice],
    panel_device_id: str,
    panel_config: dict[str, object],
) -> None:
    """The panel's time zone and line voltages, where it publishes them.

    A simulated panel publishes one per-leg voltage on both legs, so the clone takes
    the mean of the legs the source publishes, and their sum (or twice the one) as
    the service voltage. A value the panel does not publish is left unwritten, so
    the config's default applies. The postal code is deliberately not copied.
    """
    time_zone = _get_prop(devices, panel_device_id, "status", "time-zone")
    if time_zone:
        panel_config["time_zone"] = time_zone

    legs = [
        voltage
        for leg in ("voltage-a", "voltage-b")
        if (voltage := _float_prop(devices, panel_device_id, "meter", leg)) is not None
        and voltage > 0
    ]
    if legs:
        line = sum(legs) / len(legs)
        panel_config["line_voltage_v"] = round(line, 2)
        panel_config["service_voltage_v"] = round(2 * line, 2)


def _translate_circuit(
    devices: Mapping[str, DiscoveredDevice],
    node_uuid: str,
    feed_map: dict[str, str],
    unvalued: list[str],
    variant: Variant,
    keys: Mapping[str, str],
    siblings: Mapping[str, list[str]],
) -> tuple[str, dict[str, object], dict[str, object], list[int]] | None:
    """Translate a single circuit node into a template and definition.

    *unvalued* is what the circuit declares and leaves unvalued, *variant* the panel's,
    *keys* every circuit's key (``_circuit_keys``), and *siblings* each circuit's on its
    tandem or quad (``_breaker_siblings``). Returns (template_name, template_dict,
    circuit_def, tabs) or None if the circuit cannot be translated (missing space).
    """
    tabs = _spaces_prop(devices, node_uuid)
    if not tabs:
        _LOGGER.warning("Circuit %s has no info/spaces property, skipping", node_uuid)
        return None
    space = tabs[0]

    name = _get_prop(devices, node_uuid, "info", "name") or f"Circuit {space}"
    # Faithful to what the panel publishes: a rating it does not publish stays absent
    # in the clone. The simulated power range still needs a size, so a modelling one
    # stands in for that alone.
    breaker_rating = _int_prop(devices, node_uuid, "breaker", "rating") or None
    modelling_rating = breaker_rating or _MODELLING_BREAKER_A
    active_power = _float_prop(devices, node_uuid, "meter", "active-power")
    priority = _get_prop(devices, node_uuid, "load-shed", "priority") or "NEVER"
    if priority == "UNKNOWN":
        # Each priority carried over from the REST era publishes as UNKNOWN, so it
        # reads back as one of them, as the emitter's own capture reads it; no config
        # can name UNKNOWN itself.
        priority = "NICE_TO_HAVE"
    # v1.0 publishes controllability directly as `switch/relay-controllable`, where
    # flat inferred it from `always-on`. Not a rename: `pcs/managed` is the opposite
    # sense (PCS manages this circuit), so mapping always-on onto it inverts the
    # meaning and makes every circuit read as non-controllable.
    relay_controllable = _bool_prop(devices, node_uuid, "switch", "relay-controllable")
    if relay_controllable is None:
        relay_controllable = True

    # The second commissioning lock, and the mirror of the relay one above. `never-backup`
    # has no published value of its own: the eBus schema migration guide maps it onto
    # exactly one thing, `load-shed/priority`'s Homie `$settable`, "published with
    # `$settable = !never-backup`", and describes the result as "locked-priority circuits
    # (commissioned permanently `OFF_GRID`) appear as `priority = OFF_GRID, $settable =
    # false`". So the absence of the attribute IS the lock, and a clone that read only the
    # value would reproduce a circuit any consumer could re-prioritise.
    #
    # Deliberately not derived from `priority == "NEVER"`. `NEVER` is an ordinary settable
    # value meaning "never shed"; a production capture publishes two `NEVER` circuits with
    # `$settable = true`, which no value-derived flag can produce.
    priority_locked = not _is_settable(devices, node_uuid, "load-shed", "priority")
    # Under a variant whose locked relay locks the priority with it, that is the whole
    # of the lock, and nothing more is recorded for it.
    locked_with_the_relay = relay_locks_priority(variant) and not relay_controllable
    # A circuit SPAN adds for a commissioned PV or battery system is the third lock:
    # priority locked at NEVER on a locked relay.
    commissioned_system = (
        _commissioned_system(devices, node_uuid, name)
        if priority_locked
        and not relay_controllable
        and priority == "NEVER"
        and not locked_with_the_relay
        else None
    )
    never_backup = priority_locked and commissioned_system is None and not locked_with_the_relay
    if never_backup and priority != "OFF_GRID":
        # The panel contradicted itself: a circuit commissioned never-backup *is*
        # permanently OFF_GRID, and the emitter rejects the pair at construction rather
        # than silently rewriting either half. Keep the published priority, drop the lock,
        # and say so — a clone that cannot start is a worse answer than a clone missing
        # one lock from a panel that was already inconsistent.
        _LOGGER.warning(
            "Circuit %s declares load-shed/priority read-only but publishes priority=%s, "
            "not OFF_GRID; cloning without never_backup",
            node_uuid,
            priority,
        )
        never_backup = False

    # Multi-position means split-phase, which is how 240 V presents on this panel.
    voltage = 240.0 if len(tabs) > 1 else 120.0

    # Energy profile mode from feed cross-reference
    device_role = feed_map.get(node_uuid)
    mode = _device_role_to_mode(device_role)

    # Relay behavior
    relay_behavior = "controllable" if relay_controllable else "non-controllable"

    # Power range and typical power
    max_power = modelling_rating * voltage
    typical = abs(active_power) if active_power is not None else max_power * 0.3
    # Clamp typical to max
    typical = min(typical, max_power)

    if mode == "producer":
        power_range = [-max_power, 0.0]
        typical_power = -typical if typical > 0 else -max_power * 0.6
    elif mode == "bidirectional":
        power_range = [-max_power, max_power]
        typical_power = typical
    else:
        power_range = [0.0, max_power]
        typical_power = typical

    # Seed energy accumulators from scraped values.
    #
    # The wire is enclosure-framed: a circuit's `exported-energy` is energy the
    # enclosure exported TO the circuit (normal load consumption), and
    # `imported-energy` is energy the enclosure imported FROM the circuit
    # (backfeed). The simulator's own accumulators are device-framed, so
    # consumption seeds from `exported-energy` and production from
    # `imported-energy`. Requires ebus-emitter >= 0.2.1, which publishes the
    # enclosure frame on both power and energy. A tandem's or quad's circuits each
    # take the breaker's one register (`_breaker_register`).
    breaker = _breaker_nodes(node_uuid, keys, siblings.get(node_uuid, ()))
    imported_energy = _breaker_register(devices, breaker, "imported-energy")
    exported_energy = _breaker_register(devices, breaker, "exported-energy")

    # Build template
    energy_profile: dict[str, object] = {
        "mode": mode,
        "power_range": power_range,
        "typical_power": typical_power,
        "power_variation": 0.1,
    }

    if exported_energy is not None and exported_energy > 0:
        energy_profile["initial_consumed_energy_wh"] = exported_energy
    if imported_energy is not None and imported_energy > 0:
        energy_profile["initial_produced_energy_wh"] = imported_energy

    template: dict[str, object] = {
        "energy_profile": energy_profile,
        "relay_behavior": relay_behavior,
        "priority": priority,
        "breaker_rating": breaker_rating,
    }

    # Written only when set. It is a commissioning lock a producer opts into, and
    # `manifest_physics.never_backup` reads an absent key as unlocked, so a `false` here
    # would add a line to every cloned template to say nothing.
    if never_backup:
        template["never_backup"] = True

    # A commissioned-system circuit, as capture's rule recognises it. Written with
    # the locks it implies already present above (relay non-controllable, priority
    # NEVER), so the cloned template validates.
    if commissioned_system is not None:
        template["commissioned_system"] = commissioned_system

    if device_role == "evse":
        template["device_type"] = "evse"
    elif device_role == "pv":
        template["device_type"] = "pv"

    # Circuit definition
    circuit_id = _circuit_id(keys[node_uuid])
    template_name = _template_name(keys[node_uuid])

    circuit_def: dict[str, object] = {
        "id": circuit_id,
        "name": name,
        "template": template_name,
        "tabs": tabs,
        # The panel's own value, or none where it publishes none, as a commissioned
        # PV circuit does: never the position-derived one PanelBench's configs get.
        "pcs_priority": _int_prop(devices, node_uuid, "pcs", "priority"),
        **commissioning.config_values(commissioning.CIRCUIT, _published_by(devices, node_uuid)),
    }
    # SPAN's number for the circuit, which its id carries on hardware 3.0 and which it
    # keeps across releases: the clone publishes its ids as the panel does.
    if (number := number_of(node_uuid)) is not None:
        circuit_def["circuit_number"] = number
    shared = siblings.get(node_uuid)
    if shared:
        circuit_def["shared_with"] = shared
    # A rating or priority the panel publishes none of is recorded as null above.
    recorded = {
        path
        for path, value in (
            ("breaker/rating", breaker_rating),
            ("pcs/priority", circuit_def["pcs_priority"]),
        )
        if value is None
    }
    if listed := [path for path in unvalued if path not in recorded]:
        circuit_def["unvalued"] = listed

    return template_name, template, circuit_def, tabs


def _meters_outside_the_panel(devices: Mapping[str, DiscoveredDevice], node_uuid: str) -> bool:
    """Whether a circuit device is a meter outside the panel: it declares no space.

    Read from the declaration, not the value, so a branch circuit whose spaces are
    not yet published is not taken for one.
    """
    device = devices.get(node_uuid)
    if device is None or not isinstance(device.description, dict):
        return False
    return "spaces" not in device.get_node_properties("info")


def _outside_meter(ordinal: int, unvalued: list[str], number: int | None) -> dict[str, object]:
    """A meter outside the panel, as ``outside_meters`` holds it.

    Its id is its place among the panel's such meters, as a circuit's is its first
    space: the panel publishes nothing else to tell them apart. *number* is SPAN's
    for it as a remote CT, where its id carries one.
    """
    meter: dict[str, object] = {"id": f"outside_meter_{ordinal}"}
    if number is not None:
        meter["circuit_number"] = number
    if unvalued:
        meter["unvalued"] = unvalued
    return meter


def _lugs_directions(devices: Mapping[str, DiscoveredDevice], panel_device_id: str) -> set[str]:
    """The directions of the lugs the panel publishes, ``upstream`` and ``downstream``."""
    return {
        (_get_prop(devices, lugs_id, "info", "direction") or "").lower()
        for lugs_id in _devices_of_type(devices, panel_device_id, TYPE_LUGS)
    }


def _lugs_config(
    devices: Mapping[str, DiscoveredDevice],
    panel_device_id: str,
    unvalued: Mapping[str, list[str]],
) -> dict[str, object]:
    """Each set of lugs' commissioning, by direction, where the panel records any."""
    section: dict[str, object] = {}
    for lugs_id in _devices_of_type(devices, panel_device_id, TYPE_LUGS):
        direction = (_get_prop(devices, lugs_id, "info", "direction") or "").lower()
        if direction not in ("upstream", "downstream"):
            continue
        lugs = commissioning.config_values(commissioning.LUGS, _published_by(devices, lugs_id))
        if unvalued.get(lugs_id):
            lugs["unvalued"] = unvalued[lugs_id]
        if lugs:
            section[direction] = lugs
    return section


def _copy_commissioning(
    devices: Mapping[str, DiscoveredDevice],
    panel_device_id: str,
    panel_config: dict[str, object],
    unvalued: Mapping[str, list[str]],
) -> None:
    """The panel's site and commissioned import limits, and what it leaves unvalued."""
    published = _published_by(devices, panel_device_id)
    site = commissioning.config_values(commissioning.SITE, published)
    if site:
        panel_config["site"] = site
    panel_config.update(commissioning.config_values(commissioning.IMPORT_LIMITS, published))
    if unvalued.get(panel_device_id):
        panel_config["unvalued"] = unvalued[panel_device_id]


def _published_by(
    devices: Mapping[str, DiscoveredDevice], device_id: str
) -> Callable[[str], str | None]:
    """A device's published value for a ``node/property`` path, or None."""

    def published(path: str) -> str | None:
        node, _, prop = path.partition("/")
        return _get_prop(devices, device_id, node, prop)

    return published


def _emitter_reading(
    devices: Mapping[str, DiscoveredDevice], panel_device_id: str
) -> PanelDefinition | None:
    """The panel as the emitter's own capture reads it, unmasked, or None.

    Read for what only the emitter can say: which declared properties the panel
    leaves unvalued that a republish would otherwise value. A tree the emitter cannot
    read is cloned without them, and said so.
    """
    try:
        definition, _notes = definition_from_tree(
            _as_tree(devices), mask=False, root=panel_device_id
        )
    except (CaptureError, EmitterError, ValueError, ArithmeticError) as exc:
        # A value the emitter cannot parse, such as an infinite priority, is as
        # unreadable to it as a malformed tree.
        _LOGGER.warning(
            "The emitter cannot read panel %s as a definition (%s); cloning it without "
            "the properties it leaves unvalued, and its battery as ac-coupled",
            panel_device_id,
            exc,
        )
        return None
    return definition


def _as_tree(devices: Mapping[str, DiscoveredDevice]) -> Tree:
    """Discovered devices as the emitter's capture reads a tree."""
    tree: Tree = {}
    for device_id, device in devices.items():
        description = device.description
        if not isinstance(description, dict):
            continue
        tree[device_id] = Device(
            description=description,
            properties={
                f"{node}/{prop}": str(value)
                for node, values in device.properties.items()
                for prop, value in values.items()
                if value is not None
            },
        )
    return tree


def _hybrid_batteries(reading: PanelDefinition | None) -> set[str]:
    """The batteries the emitter's capture writes hybrid, by device id on the panel.

    A panel does not publish its battery's coupling. The emitter's capture reads it
    from the tree's topology: a panel publishing ``power-flows/pv`` with one battery
    and nothing else that could bring it solar takes that solar through the battery.
    The clone takes the emitter's reading rather than keeping a second rule.
    """
    if reading is None:
        return set()
    return {
        instance.instance_id
        for instance in reading.manifest.of_class("bess")
        if instance.metadata.get("inverter-type") == "hybrid"
    }


def _unvalued_by_device(reading: PanelDefinition | None) -> dict[str, list[str]]:
    """Each device's declared and unvalued properties, by its device id on the panel."""
    if reading is None:
        return {}
    found: dict[str, list[str]] = {}
    for instance in reading.manifest.instances:
        listed = instance.metadata.get("unvalued", "")
        paths = sorted(path for path in listed.split(",") if path)
        if paths:
            found[instance.instance_id] = paths
    return found


def _commissioned_system(
    devices: Mapping[str, DiscoveredDevice],
    node_uuid: str,
    name: str,
) -> str | None:
    """The commissioned system a doubly locked circuit belongs to, if any.

    What the circuit feeds decides it: an inverter makes it the PV system, a battery
    the backup system, anything else neither. Only a circuit that publishes no
    ``connection`` falls back to the name SPAN gives such a circuit, which the user
    may since have changed.
    """
    feeds = _get_prop(devices, node_uuid, "connection", "feeds-device-type")
    if feeds:
        return COMMISSIONED_SYSTEM_FEEDS.get(feeds)
    return COMMISSIONED_SYSTEM_NAMES.get(name)


def _device_role_to_mode(device_role: str | None) -> str:
    """Map a device role from the feed map to an energy profile mode."""
    if device_role == "pv":
        return "producer"
    if device_role == "evse":
        return "bidirectional"
    return "consumer"


def _build_bess_config(
    devices: Mapping[str, DiscoveredDevice],
    panel_device_id: str,
    bess_node_id: str,
    mid_nodes: list[str],
    circuit_nodes: list[str],
    unvalued: Mapping[str, list[str]],
    keys: Mapping[str, str],
) -> dict[str, object] | None:
    """Build one battery's config, a ``bess`` section or an entry of it, from scraped
    BESS node properties.

    Returns ``None`` when the BESS node is an empty slot (no battery
    connected) — indicated by a zero nameplate capacity. A battery that publishes no
    capacity is still a battery: what it leaves unvalued is listed in ``unvalued``,
    and its MID's in ``mid_unvalued``.
    """
    nameplate = _float_prop(devices, bess_node_id, "info", "nameplate-capacity")
    if nameplate == 0:
        return None
    if nameplate is None:
        # Declared and unpublished: the battery is there, and its unvalued capacity
        # is listed with the rest; the modelling still needs a size.
        nameplate = _MODELLING_BESS_KWH
    # `info/nominal-power` is the battery's "nameplate maximum rated power output"
    # (eBus devices/bess.md, `info`); a battery that publishes none is scaled from its
    # capacity by `_BESS_W_PER_KWH_UNPUBLISHED`. Either way, charge as discharge.
    rated_power = _float_prop(devices, bess_node_id, "info", "nominal-power")
    if rated_power is None or rated_power <= 0:
        rated_power = nameplate * _BESS_W_PER_KWH_UNPUBLISHED

    bess: dict[str, object] = {
        "enabled": True,
        "charge_mode": "custom",
        "nameplate_capacity_kwh": nameplate,
        "backup_reserve_pct": 20.0,
        "charge_efficiency": 0.95,
        "discharge_efficiency": 0.95,
        "max_charge_w": rated_power,
        "max_discharge_w": rated_power,
        "charge_hours": [0, 1, 2, 3, 4, 5],
        "discharge_hours": [16, 17, 18, 19, 20, 21],
    }
    # The battery's identity, so a clone republishes the battery it read. Its serial
    # also names its device id, `<panel>-<serial>`, under the clone's own panel id.
    _copy_info(devices, bess_node_id, bess, _BESS_IDENTITY)
    mid = _battery_mid(devices, bess_node_id, mid_nodes)
    if mid is not None:
        _copy_info(devices, mid, bess, _MID_IDENTITY)
        if unvalued.get(mid):
            bess["mid_unvalued"] = unvalued[mid]
    else:
        # A MID under a battery is what says it forms a premises-wiring island
        # (`devices/bess.md`), and a commissioned battery's config defaults to one, so
        # a battery the panel publishes no MID under says it forms none.
        bess["grid_forming"] = False
    if unvalued.get(bess_node_id):
        bess["unvalued"] = unvalued[bess_node_id]
    bess.update(_bess_place(devices, panel_device_id, bess_node_id, circuit_nodes, keys))
    return bess


def _battery_mid(
    devices: Mapping[str, DiscoveredDevice], bess_node_id: str, mid_nodes: list[str]
) -> str | None:
    """The MID the panel publishes under the battery *bess_node_id*, if any."""
    return next(
        (
            mid_id
            for mid_id in mid_nodes
            if (description := devices[mid_id].description) is not None
            and description.get("parent") == bess_node_id
        ),
        None,
    )


def _refuse_unclonable_batteries(
    devices: Mapping[str, DiscoveredDevice],
    panel_device_id: str,
    batteries: Mapping[str, dict[str, object]],
    mid_nodes: list[str],
) -> None:
    """Refuse several batteries a clone could not publish as the panel does.

    *batteries* are the configs built for the panel's batteries, by device id. The
    emitter publishes a MID only beside a single battery, so a MID under any of several
    would be dropped, or refused when the clone is written
    (``validation.validate_mid_beside_one_battery``). And each of several batteries
    needs its own serial (``validation.validate_battery_ids``), which a clone reads from
    what the battery publishes: one publishing none would be named by no id of its own.
    No id is invented for it, so the round trip a clone stands for holds.

    Raises:
        ValueError: Either, naming the panel and, for a serial, the battery.
    """
    if any(_battery_mid(devices, bess_id, mid_nodes) is not None for bess_id in batteries):
        raise ValueError(
            f"Panel {panel_device_id} publishes a MID beside {len(batteries)} batteries, and "
            "the emitter publishes a MID only beside a single battery, so the panel cannot "
            "be cloned"
        )
    for bess_id, bess in batteries.items():
        if "serial_number" not in bess:
            raise ValueError(
                f"Panel {panel_device_id}'s battery {bess_id} publishes no serial number, "
                "which each of several batteries needs, so the panel cannot be cloned"
            )


def _bess_place(
    devices: Mapping[str, DiscoveredDevice],
    panel_device_id: str,
    bess_node_id: str,
    circuit_nodes: list[str],
    keys: Mapping[str, str],
) -> dict[str, object]:
    """Where the panel says its battery hangs, as the ``bess`` section records it.

    A circuit feeding it puts it in the panel, fed by that circuit; lugs fed by it put
    it upstream. A battery neither names is in the panel with no feed, which is how
    the emitter publishes no connection for it at all.
    """
    feeding = _circuit_feeding(devices, circuit_nodes, bess_node_id)
    if feeding is not None and feeding in keys:
        return {"relative_position": "IN_PANEL", "feed": _circuit_id(keys[feeding])}
    lugs = _devices_of_type(devices, panel_device_id, TYPE_LUGS)
    fed_by = {_get_prop(devices, lugs_id, "connection", "fed-by-device-id") for lugs_id in lugs}
    if bess_node_id in fed_by:
        return {"relative_position": "UPSTREAM"}
    return {"relative_position": "IN_PANEL"}


# An unfed inverter's `info` properties and the `pv` section keys it is written to.
_PV_SECTION_IDENTITY: Final = (
    ("vendor-name", "vendor"),
    ("model", "product_name"),
    ("serial-number", "serial_number"),
    ("firmware-version", "firmware_version"),
)


def _pv_section(
    devices: Mapping[str, DiscoveredDevice], unfed: list[str], *, fed: int
) -> dict[str, object]:
    """The top-level ``pv`` section for the inverters no circuit feeds, in the panel.

    The section itself describes the one such inverter of a panel with no PV circuit,
    as a panel before release 202639 publishes its one aggregate inverter. Otherwise,
    several of them, or one beside *fed* inverters PV circuits feed, each is an entry
    of its ``inverters``, as release 202639 publishes each its own device
    (``pv_section.unfed_inverters``).
    """
    if len(unfed) == 1 and not fed:
        return {"enabled": True, **_unfed_inverter(devices, unfed[0])}
    return {"enabled": True, "inverters": [_unfed_inverter(devices, pv_id) for pv_id in unfed]}


def _unfed_inverter(devices: Mapping[str, DiscoveredDevice], pv_id: str) -> dict[str, object]:
    """An inverter no circuit feeds, in the panel: its published identity and rating."""
    inverter: dict[str, object] = {"relative_position": "IN_PANEL"}
    _copy_info(devices, pv_id, inverter, _PV_SECTION_IDENTITY)
    rating = _float_prop(devices, pv_id, "info", "nominal-power")
    if rating is not None and rating > 0:
        inverter["nameplate_capacity_w"] = rating
    return inverter


def _circuit_keys(
    devices: Mapping[str, DiscoveredDevice], circuit_nodes: list[str]
) -> dict[str, str]:
    """Each branch circuit's key in the clone, by its device id on the panel.

    Its first space, which names it in every clone. Circuits that share a space, as
    a meter shared by two circuits does, take that key in device id order, each after
    the first with a suffix, so each keeps its own and keeps it on a later clone.
    """
    by_space: dict[int, list[str]] = {}
    for node_uuid in sorted(circuit_nodes):
        spaces = _spaces_prop(devices, node_uuid)
        if spaces:
            by_space.setdefault(spaces[0], []).append(node_uuid)
    return {
        node_uuid: str(space) if n == 1 else f"{space}_{n}"
        for space, sharing in by_space.items()
        for n, node_uuid in enumerate(sharing, start=1)
    }


def _circuit_id(key: str) -> str:
    """The clone's id for the circuit whose key (``_circuit_keys``) is *key*."""
    return f"circuit_{key}"


def _template_name(key: str) -> str:
    """The clone's template for the circuit whose key is *key*."""
    return f"clone_{key}"


def _unpublishable_breakers(
    panel_device_id: str,
    hardware: str,
    variant: Variant,
    keys: Mapping[str, str],
    siblings: Mapping[str, list[str]],
) -> str:
    """Why a panel publishing circuits that share a breaker is not cloned under *variant*.

    PanelBench publishes a breaker's circuits separately only under the variant hardware
    3.0 selects. A panel on another string, or none, may still publish them, and the
    clone neither guesses its variant nor drops the lists it published.
    """
    breakers = sorted(
        {tuple(sorted({_circuit_id(keys[node]), *peers})) for node, peers in siblings.items()}
    )
    named = "; ".join(" and ".join(breaker) for breaker in breakers)
    source = (
        f"Its hardware version {hardware!r} selects"
        if hardware
        else "It publishes no hardware version, so PanelBench reads it as"
    )
    return (
        f"Panel {panel_device_id!r} publishes circuits sharing a breaker ({named}). {source} "
        f"the {variant!r} variant, which publishes no shared-with lists. PanelBench publishes "
        "a breaker's circuits separately only for hardware version '3.0', so it will not "
        "translate this panel's tree rather than guess its variant or drop the lists"
    )


_SHARED_WITH_NODES: Final = ("meter", "switch")


def _describe_device(devices: Mapping[str, DiscoveredDevice], device_id: str) -> str:
    """*device_id*, with its published name where the tree holds the device."""
    name = _get_prop(devices, device_id, "info", "name") if device_id in devices else None
    return f"{device_id} ({name!r})" if name else device_id


def _breaker_siblings(
    devices: Mapping[str, DiscoveredDevice], keys: Mapping[str, str]
) -> dict[str, list[str]]:
    """Each branch circuit's siblings on its tandem or quad, by their ids in the clone.

    A panel names the circuits sharing one breaker's meter and relay in ``meter/`` and
    ``switch/shared-with-device-ids``, and every circuit on a breaker names all the
    others (SPAN-API-Client-Docs#21). So a circuit either list names, or that names
    one in its own, is on that breaker. Each breaker's circuits are therefore gathered
    across both lists in both directions, and each is written naming all the others,
    as validation requires. A clone of a panel that published a list one way, or left
    a sibling out of one, still loads. Each circuit names first the siblings it
    published, in its order, then any it left out, in id order. Only circuits the clone
    keeps (*keys*) are named: a sibling a list names that the clone has no circuit for,
    as a partial tree or scrape may leave out, is warned of, naming both.

    Raises:
        ValueError: Circuits the lists gather into one breaker are no shape a breaker
            takes (``breakers.breaker_misfit``). That would merge what may be two
            breakers into one, so the clone says which instead.
    """
    published: dict[str, list[str]] = {}
    linked: dict[str, set[str]] = {node: set() for node in keys}
    for node in keys:
        named: list[str] = []
        absent: list[str] = []
        for capability in _SHARED_WITH_NODES:
            raw = _get_prop(devices, node, capability, "shared-with-device-ids") or ""
            for peer in (p.strip() for p in raw.split(",")):
                if not peer or peer == node:
                    continue
                if peer in keys:
                    if peer not in named:
                        named.append(peer)
                elif peer not in absent:
                    absent.append(peer)
        published[node] = named
        for peer in absent:
            _LOGGER.warning(
                "Circuit %s (%r) names %s as sharing its breaker, but the panel's tree holds "
                "no circuit the clone can keep for it, so %s's shared_with leaves it out",
                _circuit_id(keys[node]),
                _get_prop(devices, node, "info", "name"),
                _describe_device(devices, peer),
                _circuit_id(keys[node]),
            )
        for peer in named:
            linked[node].add(peer)
            linked[peer].add(node)

    breaker_of: dict[str, frozenset[str]] = {}
    for start in keys:
        if start in breaker_of:
            continue
        breaker: set[str] = set()
        pending = [start]
        while pending:
            node = pending.pop()
            if node not in breaker:
                breaker.add(node)
                pending.extend(linked[node] - breaker)
        for node in breaker:
            breaker_of[node] = frozenset(breaker)

    for members in sorted(set(breaker_of.values()), key=lambda m: sorted(keys[n] for n in m)):
        if len(members) < 2:
            continue
        misfit = breaker_misfit(
            {_circuit_id(keys[n]): frozenset(_spaces_prop(devices, n)) for n in members}
        )
        if misfit is not None:
            named_circuits = ", ".join(
                f"{_circuit_id(keys[n])} ({_get_prop(devices, n, 'info', 'name')!r})"
                for n in sorted(members, key=lambda n: keys[n])
            )
            raise ValueError(
                f"Circuits {named_circuits} name each other as one breaker, but {misfit}. "
                "PanelBench will not merge what may be two breakers into one"
            )

    siblings: dict[str, list[str]] = {}
    for node, members in breaker_of.items():
        left_out = sorted(members - {node} - set(published[node]), key=lambda p: keys[p])
        ordered = [*published[node], *left_out]
        if ordered:
            siblings[node] = [_circuit_id(keys[peer]) for peer in ordered]
    return siblings


def _breaker_nodes(
    node_uuid: str, keys: Mapping[str, str], shared_with: Collection[str]
) -> list[str]:
    """The device ids of *node_uuid*'s breaker: the circuit, then the circuits
    *shared_with* names by their ids in the clone (``_circuit_id``)."""
    named = set(shared_with)
    return [node_uuid, *(node for node, key in keys.items() if _circuit_id(key) in named)]


def _breaker_register(
    devices: Mapping[str, DiscoveredDevice], breaker: Collection[str], register: str
) -> float | None:
    """The energy *register* (``meter/`` property) the circuits of one *breaker*, by
    their device ids, publish.

    A tandem's or quad's circuits publish its one meter's register, each read a moment
    apart, so the breaker's is the largest any of them publishes, as the emitter's own
    capture takes it; and the emitter refuses circuits on one breaker whose seeds
    differ. A circuit on a breaker of its own publishes its own.
    """
    values = [
        value
        for node in breaker
        if (value := _float_prop(devices, node, "meter", register)) is not None
    ]
    return max(values) if values else None


def _seed(energy_profile: dict[str, object], key: str, register: float | None) -> bool:
    """Seed *key* with a register read above 0, and say whether that changed it."""
    if register is None or register <= 0 or energy_profile.get(key) == register:
        return False
    energy_profile[key] = register
    return True


def _template_by_circuit(config: Mapping[str, object]) -> dict[str, str]:
    """Each of *config*'s circuits' template, by the circuit's id."""
    circuits = config.get("circuits")
    return {
        str(circuit["id"]): str(circuit["template"])
        for circuit in (circuits if isinstance(circuits, list) else [])
        if isinstance(circuit, dict) and "id" in circuit and "template" in circuit
    }


def _shared_with_by_circuit(config: Mapping[str, object]) -> dict[str, list[str]]:
    """Each of *config*'s circuits' ``shared_with``, by the circuit's id."""
    circuits = config.get("circuits")
    return {
        str(circuit["id"]): [str(peer) for peer in circuit.get("shared_with") or ()]
        for circuit in (circuits if isinstance(circuits, list) else [])
        if isinstance(circuit, dict) and "id" in circuit
    }


def _enrich_pv_template(
    devices: Mapping[str, DiscoveredDevice],
    circuit_nodes: list[str],
    pv_node_id: str,
    templates: dict[str, dict[str, object]],
    circuits: list[dict[str, object]],
    keys: Mapping[str, str],
) -> None:
    """Enrich the PV circuit template with nameplate capacity and solar profile, and
    write the inverter's identity onto the circuit that feeds it."""
    circuit_uuid = _circuit_feeding(devices, circuit_nodes, pv_node_id)
    template = _find_template_for_feed(circuit_uuid, templates, keys)
    if template is None:
        return

    # PV publishes `info/nominal-power`; `nameplate-capacity` is the BESS property.
    nameplate = _float_prop(devices, pv_node_id, "info", "nominal-power")
    if nameplate is not None and nameplate > 0:
        ep = template.get("energy_profile")
        if isinstance(ep, dict):
            ep["nameplate_capacity_w"] = nameplate
            ep["power_range"] = [-nameplate, 0.0]
            ep["typical_power"] = -nameplate * 0.6

    # The inverter's identity and firmware belong to the circuit that feeds it, so a
    # clone of a panel with several inverters republishes each as it was.
    circuit = _circuit_using(template, templates, circuits)
    if circuit is not None:
        _copy_info(devices, pv_node_id, circuit, _PV_IDENTITY)


def _enrich_evse_template(
    devices: Mapping[str, DiscoveredDevice],
    circuit_nodes: list[str],
    evse_node_id: str,
    templates: dict[str, dict[str, object]],
    circuits: list[dict[str, object]],
    unvalued: Mapping[str, list[str]],
    keys: Mapping[str, str],
) -> None:
    """Enrich the EVSE circuit template with time-of-day charging profile, and write
    the drive's identity, its commissioned charge limits and what it leaves unvalued
    onto the circuit that feeds it."""
    circuit_uuid = _circuit_feeding(devices, circuit_nodes, evse_node_id)
    template = _find_template_for_feed(circuit_uuid, templates, keys)
    if template is None:
        return

    template["time_of_day_profile"] = {
        "enabled": True,
        "hour_factors": dict(_NIGHT_CHARGING_HOURS),
    }

    # On the circuit, as for an inverter: the clone orders circuits by source device
    # id, so a serial derived from position could move a drive's serial onto another
    # drive. Verbatim, because the drive's device id is already scoped by the clone's
    # own panel id and cannot collide with the source's on one broker.
    circuit = _circuit_using(template, templates, circuits)
    if circuit is not None:
        _copy_info(devices, evse_node_id, circuit, _EVSE_IDENTITY)
        circuit.update(
            commissioning.config_values(commissioning.EVSE, _published_by(devices, evse_node_id))
        )
        if unvalued.get(evse_node_id):
            circuit["device_unvalued"] = unvalued[evse_node_id]


def _circuit_using(
    template: dict[str, object],
    templates: dict[str, dict[str, object]],
    circuits: list[dict[str, object]],
) -> dict[str, object] | None:
    """The circuit definition built on *template*, which a clone gives one circuit."""
    template_name = next((name for name, value in templates.items() if value is template), None)
    return next((c for c in circuits if c.get("template") == template_name), None)


def _copy_info(
    devices: Mapping[str, DiscoveredDevice],
    device_id: str,
    target: dict[str, object],
    keys: tuple[tuple[str, str], ...],
) -> None:
    """Write each of *device_id*'s published ``info`` values onto *target*.

    *keys* pairs an ``info`` property with the config key it is written to. A
    property the device does not value is left unwritten, so the config's default
    applies to it.
    """
    for prop, key in keys:
        value = _get_prop(devices, device_id, "info", prop)
        if value:
            target[key] = value


def _find_template_for_feed(
    circuit_uuid: str | None,
    templates: dict[str, dict[str, object]],
    keys: Mapping[str, str],
) -> dict[str, object] | None:
    """The template of the circuit with device id *circuit_uuid*, by its key
    (``_circuit_keys``): the name ``_translate_circuit`` built it under."""
    if circuit_uuid is None or circuit_uuid not in keys:
        return None
    return templates.get(_template_name(keys[circuit_uuid]))
