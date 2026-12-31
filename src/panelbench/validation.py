"""Standalone configuration validation functions.

Extracted from DynamicSimulationEngine so that both the engine and the
dashboard can validate configs without circular imports.
"""

from __future__ import annotations

import contextvars
import copy
import logging
import math
import re
from collections.abc import Hashable
from typing import TYPE_CHECKING, Any, Final, cast

from ebus_panel_sim import EmitterError, SetterRegistry
from ebus_sdk import sanitize_homie_id

from panelbench.batteries import named_batteries
from panelbench.breakers import breaker_misfit, crowded_spaces, crowding
from panelbench.circuit import effective_settings
from panelbench.config_defaults import normalize_config
from panelbench.config_types import PVInverterYAML
from panelbench.const import SHED_PRIORITIES
from panelbench.emitter_adapter.instance_ids import bess_device_id, panel_device_id
from panelbench.emitter_adapter.spec_generator import (
    Connection,
    battery_connection,
    battery_forms_island,
    relay_locked,
)
from panelbench.firmware import SPAN_RELEASE_202639, panel_firmware_version, predates
from panelbench.hardware import (
    declares_variant,
    panel_variant,
    publishes_downstream_lugs,
    publishes_outside_meters,
    publishes_pv_devices,
    publishes_shared_breakers,
    relay_locks_priority,
    variant_selection,
)
from panelbench.panel_models import PANEL_SIZE_TO_MODEL
from panelbench.pv_rating import rating_conflicts
from panelbench.pv_section import bound_pv_circuit_id, pv_circuit_ids
from panelbench.registration_limit import registration_limit
from panelbench.virtual_devices import on_the_panel

if TYPE_CHECKING:
    from collections.abc import Mapping

    from ebus_panel_sim import Variant

    from panelbench.config_types import SimulationConfig

_LOGGER = logging.getLogger(__name__)


def validate_yaml_config(config_data: Any) -> None:
    """Validate YAML configuration structure and required fields."""
    if not isinstance(config_data, dict):
        raise ValueError("YAML configuration must be a dictionary")

    required_sections = ["panel_config", "circuit_templates", "circuits"]
    for section in required_sections:
        if section not in config_data:
            raise ValueError(f"Missing required section: {section}")

    validate_panel_config(config_data["panel_config"])
    validate_section_shapes(config_data)
    validate_battery_settings(config_data)
    # A declared variant must be one PanelBench publishes; panel_variant says which.
    panel_variant(config_data)
    validate_circuit_templates(config_data["circuit_templates"])
    _validate_commissioned_firmware(
        panel_firmware_version(config_data), config_data["circuit_templates"]
    )
    _validate_commissioned_variant(config_data, config_data["circuit_templates"])
    validate_circuits(config_data["circuits"], config_data["circuit_templates"])
    _warn_uncommissioned_pv_circuits(
        panel_firmware_version(config_data),
        panel_variant(config_data),
        config_data["circuits"],
        config_data["circuit_templates"],
    )
    validate_pv_section(config_data)
    validate_unfed_inverters(config_data)
    validate_ratings(config_data)
    validate_outside_meters(config_data)
    validate_device_numbers(config_data)
    validate_shared_circuits(config_data)
    validate_unvalued_lists(config_data)
    validate_downstream_lugs(config_data)
    validate_battery_coupling(config_data)
    validate_battery_ids(config_data)
    validate_mid_beside_one_battery(config_data)
    validate_connection_counts(config_data)
    # Every check above has established the shape a SimulationConfig has: each
    # section the definition reads is the mapping, list or number its type says.
    validate_emitter_accepts(cast("SimulationConfig", config_data))

    if "panel_source" in config_data:
        validate_panel_source(config_data["panel_source"])


def validate_panel_config(panel_config: Any) -> None:
    """Validate panel configuration section."""
    if not isinstance(panel_config, dict):
        raise ValueError("panel_config must be a dictionary")

    required_panel_fields = ["serial_number", "total_tabs", "main_size"]
    for field in required_panel_fields:
        if field not in panel_config:
            raise ValueError(f"Missing required panel_config field: {field}")
    serial = panel_config["serial_number"]
    if not isinstance(serial, str) or not serial:
        raise ValueError(
            f"panel_config.serial_number must be the panel's serial, a string, not {serial!r}"
        )
    if not sanitize_homie_id(serial):
        raise ValueError(
            f"panel_config.serial_number is {serial!r}; it needs a letter or digit, since it "
            "names the panel's device"
        )
    # The time-zone lookup refuses a place off the globe, as a swapped pair often is.
    for key, bound in (("latitude", 90), ("longitude", 180)):
        if key in panel_config:
            degrees = panel_config[key]
            if not _is_real(degrees) or not -bound <= degrees <= bound:
                raise ValueError(
                    f"panel_config.{key} must be degrees from -{bound} to {bound}, not {degrees!r}"
                )
    if "soc_shed_threshold" in panel_config and (
        _as_number(panel_config["soc_shed_threshold"]) is None
    ):
        raise ValueError(
            "panel_config.soc_shed_threshold must be a percentage, not "
            f"{panel_config['soc_shed_threshold']!r}"
        )
    if _as_whole_number(panel_config["total_tabs"]) not in PANEL_SIZE_TO_MODEL:
        sizes = ", ".join(str(size) for size in PANEL_SIZE_TO_MODEL)
        raise ValueError(
            f"panel_config.total_tabs must be the spaces of a SPAN panel, one of {sizes}, "
            f"not {panel_config['total_tabs']!r}"
        )
    main_size = panel_config["main_size"]
    if main_size is not None and _as_whole_number(main_size) is None:
        raise ValueError(
            f"panel_config.main_size must be the main breaker's amps, or null for none, "
            f"not {main_size!r}"
        )
    site = panel_config.get("site")
    if site is not None and not isinstance(site, dict):
        raise ValueError(f"panel_config.site must be a mapping of its settings, not {site!r}")
    if "feedthrough" in panel_config and not isinstance(panel_config["feedthrough"], bool):
        raise ValueError(
            f"panel_config.feedthrough must be true or false, not {panel_config['feedthrough']!r}"
        )
    registration_limit(panel_config)


def validate_circuit_templates(circuit_templates: Any) -> None:
    """Validate circuit templates section."""
    if not isinstance(circuit_templates, dict):
        raise ValueError("circuit_templates must be a dictionary")

    if not circuit_templates:
        raise ValueError("At least one circuit template must be defined")

    for template_name, template in circuit_templates.items():
        validate_single_template(template_name, template)


def validate_single_template(template_name: str, template: Any) -> None:
    """Validate a single circuit template."""
    if not isinstance(template, dict):
        raise ValueError(f"Circuit template '{template_name}' must be a dictionary")

    required_template_fields = [
        "energy_profile",
        "relay_behavior",
        "priority",
    ]
    for field in required_template_fields:
        if field not in template:
            raise ValueError(
                f"Missing required field '{field}' in circuit template '{template_name}'"
            )
    energy_profile = template["energy_profile"]
    if not isinstance(energy_profile, dict):
        raise ValueError(
            f"Circuit template '{template_name}' energy_profile must be a mapping of its "
            f"settings, not {energy_profile!r}"
        )
    priority = str(template["priority"]).upper()
    if priority not in SHED_PRIORITIES:
        raise ValueError(
            f"Circuit template '{template_name}' has priority {template['priority']!r}; "
            f"it must be one of {', '.join(SHED_PRIORITIES)}"
        )
    _validate_commissioned_system(template_name, template)


def _validate_as_modelled(
    index: int, circuit: Mapping[str, object], template_name: str, template: Mapping[str, object]
) -> None:
    """Refuse a circuit whose template, as it is read for this circuit, cannot be.

    The engine models it, and the definition publishes it, by its template with the
    circuit's ``overrides`` and own ``breaker_rating`` over it
    (``circuit.effective_template``), so that is what is checked. A template no
    circuit uses is read by nothing, so it is checked for its shape alone.
    """
    overrides = circuit.get("overrides", {})
    if not isinstance(overrides, dict):
        raise ValueError(f"Circuit {index} overrides must be a mapping, not {overrides!r}")
    if not isinstance(template.get("energy_profile"), dict):
        return
    where = f"Circuit template '{template_name}'"
    if overrides or "breaker_rating" in circuit:
        where = f"{where}, as circuit {index} has it,"
    effective = effective_settings(template, circuit)
    profile = effective["energy_profile"]
    if not isinstance(profile, dict):
        # An override named energy_profile replaces the template's whole profile.
        raise ValueError(
            f"{where} energy_profile must be a mapping of its settings, not {profile!r}"
        )
    _validate_behaviour(where, effective, profile)
    _validate_profile_numbers(where, effective, profile)


def _validate_behaviour(
    where: str, template: Mapping[str, object], energy_profile: Mapping[str, object]
) -> None:
    """Refuse a template whose behaviour the engine cannot model: each setting the
    engine reads, taken as it reads it, so a value it converts may be quoted.

    It indexes the profile's ``mode``, ``power_range`` and ``typical_power``, and does
    arithmetic on those numbers, the variation and a cycling load's durations; it
    converts a duty cycle and the time-of-day and monthly factors with ``float()``.
    """
    for key in ("mode", "power_range", "typical_power"):
        if key not in energy_profile:
            raise ValueError(f"{where} energy_profile has no {key}")
    power_range = energy_profile["power_range"]
    if not (
        isinstance(power_range, list)
        and len(power_range) == 2
        and all(_is_real(bound) for bound in power_range)
    ):
        raise ValueError(
            f"{where} energy_profile.power_range must be [minimum, maximum] in watts, not "
            f"{power_range!r}"
        )
    for key in ("typical_power", "power_variation"):
        if key in energy_profile and not _is_real(energy_profile[key]):
            raise ValueError(
                f"{where} energy_profile.{key} must be a number, not {energy_profile[key]!r}"
            )
    if "cycling_pattern" in template:
        cycling = template["cycling_pattern"]
        if not isinstance(cycling, dict):
            raise ValueError(f"{where} cycling_pattern must be a mapping, not {cycling!r}")
        for key in ("on_duration", "off_duration"):
            if key in cycling and not _is_real(cycling[key]):
                raise ValueError(
                    f"{where} cycling_pattern.{key} must be a number of seconds, not "
                    f"{cycling[key]!r}"
                )
        duty = cycling.get("duty_cycle")
        if duty is not None and _as_number(duty) is None:
            raise ValueError(
                f"{where} cycling_pattern.duty_cycle must be a fraction, not {duty!r}"
            )
    smart = template.get("smart_behavior", {})
    if not isinstance(smart, dict):
        raise ValueError(f"{where} smart_behavior must be a mapping, not {smart!r}")
    if "max_power_reduction" in smart and not _is_real(smart["max_power_reduction"]):
        raise ValueError(
            f"{where} smart_behavior.max_power_reduction must be a fraction, not "
            f"{smart['max_power_reduction']!r}"
        )
    profile = template.get("time_of_day_profile", {})
    if not isinstance(profile, dict):
        raise ValueError(f"{where} time_of_day_profile must be a mapping, not {profile!r}")
    for key in ("hourly_multipliers", "hour_factors"):
        factors = profile.get(key)
        if factors and not _maps_to_factors(factors):
            raise ValueError(
                f"{where} time_of_day_profile.{key} must map each hour to a factor, not "
                f"{factors!r}"
            )
    days = profile.get("active_days")
    if days and (not isinstance(days, list) or not all(_is_whole(day) for day in days)):
        raise ValueError(
            f"{where} time_of_day_profile.active_days must list the days it runs, 0 for "
            f"Monday, not {days!r}"
        )
    monthly = template.get("monthly_factors")
    if monthly and not _maps_to_factors(monthly):
        raise ValueError(
            f"{where} monthly_factors must map each month to a factor, not {monthly!r}"
        )
    hvac = template.get("hvac_type")
    if hvac and not isinstance(hvac, Hashable):
        raise ValueError(f"{where} hvac_type must name an HVAC type, not {hvac!r}")


def _maps_to_factors(factors: object) -> bool:
    """A mapping whose every factor ``float()`` reads."""
    return isinstance(factors, dict) and all(_as_number(f) is not None for f in factors.values())


def _validate_profile_numbers(
    where: str, template: Mapping[str, object], energy_profile: Mapping[str, object]
) -> None:
    """Refuse a rating or energy seed the definition or the engine cannot read.

    The definition converts each with ``float()``, so it may be quoted, but the engine
    takes ``abs()`` of a producer's nameplate. Left empty, a nameplate states none,
    which only a PV circuit's template cannot do without: its inverter's device
    publishes the rating.
    """
    nameplate = energy_profile.get("nameplate_capacity_w")
    producer = energy_profile.get("mode") == "producer"
    if nameplate is None:
        unrated_pv = (
            "nameplate_capacity_w" in energy_profile and template.get("device_type") == "pv"
        )
    else:
        unrated_pv = not (_is_real(nameplate) if producer else _as_number(nameplate) is not None)
    if unrated_pv:
        raise ValueError(
            f"{where} energy_profile.nameplate_capacity_w must be a number of watts, not "
            f"{nameplate!r}"
        )
    for key in ("initial_consumed_energy_wh", "initial_produced_energy_wh"):
        seed = energy_profile.get(key)
        if seed and _as_number(seed) is None:
            raise ValueError(
                f"{where} energy_profile.{key} must be a number of watt-hours, not {seed!r}"
            )
    for key in ("breaker_rating_a", "breaker_rating"):
        rating = template.get(key)
        amps = _as_number(rating)
        if rating is not None and (amps is None or amps <= 0):
            raise ValueError(
                f"{where} {key} must be the breaker's amps, above 0, or null where the panel "
                f"publishes none, not {rating!r}"
            )


_COMMISSIONED_SYSTEMS = ("pv", "backup")


def _validate_commissioned_system(template_name: str, template: Mapping[str, object]) -> None:
    """Every fact the emitter enforces for a commissioned-system circuit, stated in the config.

    The emitter rejects the circuit at construction otherwise, which surfaces as a
    panel that will not start. Refusing it here names the template instead.
    """
    system = template.get("commissioned_system")
    if system is None:
        return
    prefix = f"Circuit template '{template_name}' is a commissioned-system circuit"
    if system not in _COMMISSIONED_SYSTEMS:
        raise ValueError(f"{prefix}: commissioned_system must be 'pv' or 'backup', got {system!r}")
    if str(template["priority"]).upper() != "NEVER":
        raise ValueError(f"{prefix}, which is permanently NEVER: set priority: NEVER")
    if not relay_locked(str(template["relay_behavior"])):
        raise ValueError(
            f"{prefix}, which has a locked relay: set relay_behavior: non-controllable"
        )
    if template.get("never_backup"):
        raise ValueError(
            f"{prefix}, which is a different lock from never_backup (permanently OFF_GRID): "
            "remove never_backup"
        )


def _validate_commissioned_firmware(
    firmware: str, circuit_templates: Mapping[str, Mapping[str, object]]
) -> None:
    """Commissioned-system circuits are locked only from SPAN release 202639.

    Before it, SPAN published the "Commissioned PV System" and "Commissioned Backup
    System" circuits switchable and re-prioritisable (SPAN-API-Client-Docs, Release
    202639). The emitter does not key the lock on the firmware, so a config naming an
    earlier release must not ask for one: refused here, naming the template, rather
    than published as a lock that release never had.

    *circuit_templates* has already passed `validate_circuit_templates`, so every
    template is a mapping.
    """
    if not predates(firmware, SPAN_RELEASE_202639):
        return
    for template_name, template in circuit_templates.items():
        if template.get("commissioned_system") is not None:
            raise ValueError(
                f"Circuit template '{template_name}' is a commissioned-system circuit, which is "
                f"locked only from SPAN release 202639, but firmware_version is {firmware!r}: "
                "remove commissioned_system, or name release 202639 or later"
            )


def _validate_commissioned_variant(
    config_data: Mapping[str, object], circuit_templates: Mapping[str, Mapping[str, object]]
) -> None:
    """A variant whose locked relay locks the priority has no commissioned-system circuits.

    A PV or battery breaker there is an ordinary circuit with a locked relay at
    priority NEVER, and the emitter refuses the key, so it is refused here naming the
    template. *circuit_templates* has already passed `validate_circuit_templates`.
    """
    variant = panel_variant(config_data)
    if not relay_locks_priority(variant):
        return
    for template_name, template in circuit_templates.items():
        if template.get("commissioned_system") is not None:
            raise ValueError(
                f"Circuit template '{template_name}' is a commissioned-system circuit, which "
                f"the {variant!r} variant does not have: remove commissioned_system, and a "
                "non-controllable relay at priority NEVER locks it as that variant does"
            )


def _warn_uncommissioned_pv_circuits(
    firmware: str,
    variant: Variant,
    circuits: list[Mapping[str, object]],
    circuit_templates: Mapping[str, Mapping[str, object]],
) -> None:
    """From SPAN release 202639 a circuit feeding an inverter is a locked one.

    That release publishes every commissioned inverter as its own PV device, named by
    the circuit feeding it, and locks the circuits the panel adds for a commissioned
    PV system (SPAN-API-Client-Docs, Release 202639). A circuit names a device it
    feeds only when that device is commissioned, so on that release a PV circuit
    without ``commissioned_system: pv`` publishes a switchable, re-prioritisable
    circuit the release never does.

    Not under a variant whose locked relay locks the priority, which has no
    commissioned-system circuits.

    Warned, not refused: a config that loaded before must keep loading, such as a
    template shipped before the key existed, and a panel clone recognises a
    commissioned circuit only by the name SPAN gives it, so it can produce one. A PV
    circuit with no tabs, a what-if one, is fed by no breaker.

    *circuits* and *circuit_templates* have already passed validation, so every
    circuit names a template that exists.
    """
    if predates(firmware, SPAN_RELEASE_202639) or relay_locks_priority(variant):
        return
    for circuit in circuits:
        template_name = str(circuit["template"])
        template = circuit_templates[template_name]
        if (
            template.get("device_type") == "pv"
            and template.get("commissioned_system") != "pv"
            and circuit.get("tabs")
        ):
            _LOGGER.warning(
                "Circuit %r feeds a solar inverter, which SPAN release 202639 and later "
                "lock as a commissioned PV system, but firmware_version is %r and its "
                "template %r has no commissioned_system: pv, so its relay and priority "
                "stay settable; give the template commissioned_system: pv, priority: NEVER "
                "and relay_behavior: non-controllable",
                circuit["id"],
                firmware,
                template_name,
            )


def validate_circuits(circuits: Any, circuit_templates: dict[str, Any]) -> None:
    """Validate circuits section."""
    if not isinstance(circuits, list):
        raise ValueError("circuits must be a list")

    if not circuits:
        raise ValueError("At least one circuit must be defined")

    for i, circuit in enumerate(circuits):
        validate_single_circuit(i, circuit, circuit_templates)


def validate_single_circuit(index: int, circuit: Any, circuit_templates: dict[str, Any]) -> None:
    """Validate a single circuit definition."""
    if not isinstance(circuit, dict):
        raise ValueError(f"Circuit {index} must be a dictionary")

    required_circuit_fields = ["id", "name", "template"]
    for field in required_circuit_fields:
        if field not in circuit:
            raise ValueError(f"Missing required field '{field}' in circuit {index}")
    circuit_id = circuit["id"]
    if isinstance(circuit_id, bool) or not isinstance(circuit_id, (str, int, float)):
        raise ValueError(f"Circuit {index} id must be a name or a number, not {circuit_id!r}")

    template_name = circuit["template"]
    if not isinstance(template_name, str) or template_name not in circuit_templates:
        raise ValueError(f"Circuit {index} references unknown template '{template_name}'")

    template = circuit_templates.get(template_name, {})
    _validate_as_modelled(index, circuit, template_name, template)

    tabs = circuit.get("tabs", [])
    if not isinstance(tabs, list) or not all(_is_whole(tab) for tab in tabs):
        raise ValueError(f"Circuit {index} ('tabs') must be a list of space numbers, not {tabs!r}")

    # Infrastructure entities (PV, EVSE) may have empty tabs
    # when added as virtual devices for "what-if" modeling.
    is_infrastructure = template.get("device_type") in ("pv", "evse")
    if not tabs and not is_infrastructure:
        raise ValueError(f"Circuit {index} ('tabs') must be a non-empty list")

    if len(tabs) == 2:
        validate_double_pole_tabs(index, circuit.get("name", f"circuit {index}"), tabs)
    if len(tabs) == 1 and (
        template.get("device_type") == "pv" or template.get("commissioned_system") == "pv"
    ):
        # Warned, not refused: a 120 V PV circuit is unusual rather than impossible,
        # and a config that loaded before must keep loading.
        _LOGGER.warning(
            "Circuit %r feeds a solar inverter from one tab (%s); a grid-tied inverter in "
            "a US panel is 240 V on a two-pole breaker, two tabs on opposite legs",
            circuit["id"],
            tabs[0],
        )


def validate_pv_section(config_data: Mapping[str, object]) -> None:
    """Validate which inverter the ``pv`` section describes.

    Refused here, naming the circuits, rather than when the panel builds its
    manifest; ``pv_section.bound_pv_circuit_id`` states the rule. *config_data*'s
    templates and circuits have already passed validation.

    ``enabled``, where given, must be a boolean: ``pv_section.unfed_inverters`` reads its
    truth, so YAML's null (``enabled:``) would publish nothing and a quoted ``"false"``
    would publish what it means to keep off.
    """
    pv_cfg = config_data.get("pv")
    if isinstance(pv_cfg, dict) and not isinstance(pv_cfg.get("enabled", False), bool):
        raise ValueError(f"pv.enabled must be true or false, not {pv_cfg['enabled']!r}")
    bound_pv_circuit_id(config_data)


_INVERTER_KEYS: Final = PVInverterYAML.__optional_keys__
_RELATIVE_POSITIONS: Final = ("UPSTREAM", "DOWNSTREAM", "IN_PANEL")
_INVERTER_TYPES: Final = ("hybrid", "ac_coupled", "ac-coupled")
# What describes one inverter in the section's own keys. A firmware version is every
# inverter's default, so it is not among them.
_SECTION_INVERTER_KEYS: Final = _INVERTER_KEYS - {"firmware_version"}


def validate_unfed_inverters(config_data: Mapping[str, object]) -> None:
    """Validate the ``pv`` section's ``inverters``, the inverters no circuit feeds.

    Each a mapping of an inverter's own keys, placed and typed as the section's own
    inverter is, rated above zero, with an identifier no other inverter publishes.
    The section's own keys then describe only an inverter a PV circuit feeds, so on a
    panel with none they describe nothing and are refused rather than dropped. A
    release before 202639 publishes one solar device, and a variant that publishes no
    inverter device cannot publish one no circuit feeds. *config_data*'s templates
    and circuits have already passed validation.
    """
    pv_cfg = config_data.get("pv")
    if not isinstance(pv_cfg, dict) or "inverters" not in pv_cfg:
        return
    inverters = pv_cfg["inverters"]
    if not isinstance(inverters, list) or not inverters:
        raise ValueError("pv.inverters must be a list of the inverters no circuit feeds")
    identifiers: dict[str, int] = {}
    for index, inverter in enumerate(inverters):
        _validate_unfed_inverter(index, inverter, identifiers)
    pv_circuits = pv_circuit_ids(config_data)
    if not pv_circuits:
        described = sorted(_SECTION_INVERTER_KEYS & pv_cfg.keys())
        if described:
            raise ValueError(
                f"pv has {', '.join(described)} beside pv.inverters, on a panel with no PV "
                "circuit for them to describe: move them into the pv.inverters entry they "
                "belong to"
            )
    else:
        for key in ("serial_number", "instance_id"):
            own = pv_cfg.get(key)
            if own is None:
                continue
            device_name = sanitize_homie_id(str(own))
            if device_name in identifiers:
                raise ValueError(
                    f"pv.inverters[{identifiers[device_name]}] has the identifier {str(own)!r}, "
                    "which the inverter a PV circuit feeds already has"
                )
    firmware = panel_firmware_version(config_data)
    if predates(firmware, SPAN_RELEASE_202639) and len(inverters) + bool(pv_circuits) > 1:
        raise ValueError(
            f"firmware_version {firmware!r} names a release before 202639, which publishes "
            "one solar device, but pv.inverters makes this panel publish several"
        )
    variant = panel_variant(config_data)
    if not publishes_pv_devices(variant):
        raise ValueError(
            f"pv.inverters are not published here: {variant_selection(config_data)}, which "
            "publishes no inverter device, only the circuit feeding one"
        )
    # They publish only while the section is enabled (`pv_section.unfed_inverters`), so a
    # list with no `enabled` beside it would publish nothing and say nothing.
    if "enabled" not in pv_cfg:
        raise ValueError(
            "pv.inverters lists inverters no circuit feeds, which publish only while "
            "pv.enabled is true, and pv.enabled is not set: set it to true to publish "
            "them, or to false to keep them off"
        )


def _validate_unfed_inverter(index: int, inverter: object, identifiers: dict[str, int]) -> None:
    """One ``pv.inverters`` entry; *identifiers* collects each entry's by its index."""
    prefix = f"pv.inverters[{index}]"
    if not isinstance(inverter, dict):
        raise ValueError(f"{prefix} must be a mapping")
    unknown = sorted(str(key) for key in inverter.keys() - _INVERTER_KEYS)
    if unknown:
        raise ValueError(
            f"{prefix} has {', '.join(unknown)}; an inverter takes "
            f"{', '.join(sorted(_INVERTER_KEYS))}"
        )
    position = inverter.get("relative_position")
    if position is not None and position not in _RELATIVE_POSITIONS:
        raise ValueError(
            f"{prefix}.relative_position is {position!r}; it must be one of "
            f"{', '.join(_RELATIVE_POSITIONS)}"
        )
    inverter_type = inverter.get("inverter_type")
    if inverter_type is not None and inverter_type not in _INVERTER_TYPES:
        raise ValueError(
            f"{prefix}.inverter_type is {inverter_type!r}; it must be one of "
            f"{', '.join(_INVERTER_TYPES)}"
        )
    rating = inverter.get("nameplate_capacity_w")
    if rating is not None and (
        isinstance(rating, bool) or not isinstance(rating, int | float) or rating <= 0
    ):
        raise ValueError(f"{prefix}.nameplate_capacity_w is {rating!r}; it must be above zero")
    for key in ("serial_number", "instance_id"):
        identifier = inverter.get(key)
        if identifier is None:
            continue
        device_name = sanitize_homie_id(str(identifier))
        if device_name in identifiers:
            raise ValueError(
                f"{prefix} has the identifier {str(identifier)!r}, which "
                f"pv.inverters[{identifiers[device_name]}] already has"
            )
        identifiers[device_name] = index


def validate_ratings(config_data: Mapping[str, object]) -> None:
    """Refuse a circuit rated in two places with different values.

    ``pv_rating`` states the rule. The loader folds every legacy rating it can into
    the profile, so what is left here is a disagreement, and picking either value
    would be a guess.
    """
    conflicts = rating_conflicts(config_data)
    if conflicts:
        raise ValueError("; ".join(conflicts))


def validate_outside_meters(config_data: Mapping[str, object]) -> None:
    """Meters outside the panel: at most one, a mapping with an id no circuit shares, on
    a panel whose variant publishes them.

    A meter's device id is scoped from its ``id`` as a circuit's is, so a shared id
    would publish two devices on one topic, and the emitter models one such meter, on
    the service conductor. *config_data*'s circuits have already passed validation.
    """
    meters = config_data.get("outside_meters")
    if meters is None:
        return
    if not isinstance(meters, list):
        raise ValueError("outside_meters must be a list")
    if len(meters) > 1:
        raise ValueError(f"outside_meters names {len(meters)} meters; a panel has at most one")
    circuits = config_data.get("circuits")
    taken = (
        {str(c["id"]) for c in circuits if isinstance(c, dict)}
        if isinstance(circuits, list)
        else set()
    )
    for index, meter in enumerate(meters):
        if not isinstance(meter, dict) or "id" not in meter:
            raise ValueError(f"outside_meters[{index}] must be a mapping with an id")
        meter_id = str(meter["id"])
        if meter_id in taken:
            raise ValueError(
                f"outside_meters[{index}] has id {meter_id!r}, which is already taken"
            )
        taken.add(meter_id)
    if meters and not publishes_outside_meters(config_data):
        raise ValueError(
            f"outside_meters are not published here: {variant_selection(config_data)}, which "
            "publishes no meter outside the panel"
        )


def validate_device_numbers(config_data: Mapping[str, object]) -> None:
    """SPAN's number for each circuit and meter outside the panel, and the panel's id
    segment, as ``device_numbers`` reads them: a whole number above 0, used once among
    the panel's circuits and once among its remote CTs, which SPAN numbers apart, and
    16 lowercase hex digits."""
    for kind, section in (("circuit", "circuits"), ("outside meter", "outside_meters")):
        taken: dict[int, str] = {}
        for entry in _listed(config_data.get(section)):
            if not isinstance(entry, dict) or "circuit_number" not in entry:
                continue
            where = f"{kind} {entry.get('id')!r}"
            number = _positive_whole(entry["circuit_number"])
            if number is None:
                raise ValueError(
                    f"{where} circuit_number must be SPAN's number for the circuit, a whole "
                    f"number above 0, not {entry['circuit_number']!r}"
                )
            if number in taken:
                raise ValueError(
                    f"{where} circuit_number {number} is taken by {taken[number]}: SPAN "
                    f"numbers each {kind} of a panel once"
                )
            taken[number] = where
    panel = config_data.get("panel_config")
    segment = panel.get("device_id_hex") if isinstance(panel, dict) else None
    if segment is not None and not (
        isinstance(segment, str) and re.fullmatch(r"[0-9a-f]{16}", segment)
    ):
        raise ValueError(
            f"panel_config.device_id_hex must be 16 lowercase hex digits, not {segment!r}"
        )


def _positive_whole(value: object) -> int | None:
    """*value* as a whole YAML number above 0, never a bool; None where it is not one."""
    if _is_whole(value) and isinstance(value, (int, float)) and value > 0:
        return int(value)
    return None


def validate_shared_circuits(config_data: Mapping[str, object]) -> None:
    """Circuits list one breaker space only as the circuits of one multi-load breaker.

    SPAN publishes a tandem or quad in two ways (SPAN-API-Client-Docs#21). Under a
    variant that publishes one circuit per protected circuit
    (``publishes_shared_breakers``), each circuit on a breaker names all the others in
    ``meter/`` and ``switch/shared-with-device-ids``, which ``shared_with`` publishes. A
    single-pole circuit lists its own space and a two-pole one lists both. Under the
    ``span`` variant, a MAIN 32's, each space is one circuit and none names another. So:

    - each circuit ``shared_with`` names is another circuit of the panel;
    - ``shared_with`` is refused under a variant that publishes no shared-with lists;
    - each circuit on a breaker names all the others, so the names agree both ways;
    - a space holds two circuits at most;
    - a breaker's circuits sit on one space, or on one two-pole pair that one of them
      spans, as a tandem, a quad and a tandem-quad do (``breakers``);
    - circuits that list a common space are one breaker's circuits.

    Anything else is a genuine overlap: two circuits published on one space with
    nothing to say they share a breaker. Each refusal names the circuits and the rule,
    and on a variant that publishes no shared-with lists, what selected it and the two
    ways to fix the config, neither of which leads into the other refusal there.
    *config_data*'s circuits have already passed validation.
    """
    circuits: list[Mapping[str, object]] = [
        c for c in _listed(config_data.get("circuits")) if isinstance(c, dict)
    ]
    shared = publishes_shared_breakers(panel_variant(config_data))
    ids = {str(circuit["id"]) for circuit in circuits}
    breakers: dict[str, frozenset[str]] = {}
    for circuit in circuits:
        own = str(circuit["id"])
        peers = circuit.get("shared_with") or []
        if not isinstance(peers, list):
            raise ValueError(f"Circuit {own!r} shared_with must be a list")
        for peer in peers:
            if str(peer) not in ids or str(peer) == own:
                raise ValueError(
                    f"Circuit {own!r} shares its meter with {peer!r}, "
                    "which is no other circuit of this panel"
                )
        if peers and not shared:
            raise ValueError(
                f"Circuit {own!r} has shared_with, but {variant_selection(config_data)}, "
                "which publishes no shared-with lists and each breaker space as one circuit, "
                f"as a MAIN 32 does: {_one_circuit_per_space_fix(config_data)}"
            )
        breakers[own] = frozenset({own, *(str(peer) for peer in peers)})

    for own, breaker in breakers.items():
        for peer in sorted(breaker - {own}):
            if breakers[peer] != breaker:
                raise ValueError(
                    f"Circuit {own!r} shares a breaker with {sorted(breaker - {own})}, but "
                    f"{peer!r} names {sorted(breakers[peer] - {peer})}: every circuit on one "
                    "breaker names all the others in shared_with"
                )

    spaces = {
        str(c["id"]): frozenset(t for t in _listed(c.get("tabs")) if isinstance(t, int))
        for c in circuits
    }
    if shared:
        for space, listed in crowded_spaces(spaces):
            raise ValueError(f"Circuits {crowding(space, listed)}")
    for breaker in sorted(set(breakers.values()), key=sorted):
        if len(breaker) < 2:
            continue
        misfit = breaker_misfit({circuit: spaces[circuit] for circuit in breaker})
        if misfit is not None:
            raise ValueError(f"Circuits {sorted(breaker)} share one breaker, but {misfit}")

    listing: dict[int, list[str]] = {}
    for circuit_id, tabs in spaces.items():
        for space in tabs:
            listing.setdefault(space, []).append(circuit_id)
    for space, listed in sorted(listing.items()):
        for index, first in enumerate(listed):
            for second in listed[index + 1 :]:
                if second in breakers[first]:
                    continue
                if shared:
                    raise ValueError(
                        f"Circuits {first!r} and {second!r} both list space {space}, which "
                        "only the circuits of one breaker do: name each other in shared_with, "
                        "or give each its own space"
                    )
                raise ValueError(
                    f"Circuits {first!r} and {second!r} both list space {space}, but "
                    f"{variant_selection(config_data)}, which publishes each breaker space as "
                    f"one circuit, as a MAIN 32 does: {_one_circuit_per_space_fix(config_data)}"
                )


def _one_circuit_per_space_fix(config_data: Mapping[str, object]) -> str:
    """The two fixes both refusals give on a variant that publishes each breaker space as
    one circuit. Each loads, so following one never leads into the other refusal."""
    to_gen3 = (
        "remove variant and set hardware_version: '3.0'"
        if declares_variant(config_data)
        else "set hardware_version: '3.0'"
    )
    return (
        "to publish each of a tandem's or quad's circuits separately, as newer SPAN hardware "
        f"does, {to_gen3} and name them to each other in shared_with, or start from a ref_ "
        "template or ref_MLO_48_TANDEMS; to publish the breaker as a MAIN 32 does, make it "
        "one circuit on its space, or one two-pole circuit across its two spaces, with no "
        "shared_with"
    )


def validate_unvalued_lists(config_data: Mapping[str, object]) -> None:
    """Every ``unvalued``, ``mid_unvalued`` and ``device_unvalued`` is a list of
    ``node/property`` paths.

    Anything else, such as a bare string, would otherwise publish as nothing being
    unvalued, without a word. Whether each path is one the device declares is the
    emitter's check, made when the panel starts. *config_data*'s sections have
    already passed validation.
    """
    places: list[tuple[str, object]] = []

    def section(where: str, value: object, *keys: str) -> None:
        if isinstance(value, dict):
            places.extend((f"{where}.{key}", value.get(key)) for key in keys)

    section("panel_config", config_data.get("panel_config"), "unvalued")
    for index, circuit in enumerate(_listed(config_data.get("circuits"))):
        section(f"circuits[{index}]", circuit, "unvalued", "device_unvalued")
    for where, battery in named_batteries(config_data):
        section(where, battery, "unvalued", "mid_unvalued")
    lugs = config_data.get("lugs")
    if isinstance(lugs, dict):
        for direction in ("upstream", "downstream"):
            section(f"lugs.{direction}", lugs.get(direction), "unvalued")
    for index, meter in enumerate(_listed(config_data.get("outside_meters"))):
        section(f"outside_meters[{index}]", meter, "unvalued")
    for where, paths in places:
        if paths is None:
            continue
        if not isinstance(paths, list) or not all(
            isinstance(path, str) and "/" in path for path in paths
        ):
            raise ValueError(f"{where} must be a list of node/property paths, got {paths!r}")


def validate_downstream_lugs(config_data: dict[str, object]) -> None:
    """Refuse what hangs from downstream lugs the panel does not publish.

    A hardware 3.0 panel with ``feedthrough: false`` publishes none from release
    202645, so a ``lugs.downstream`` section would describe nothing, and a battery
    placed ``DOWNSTREAM`` would hang from no lugs; on an earlier release both still
    describe the downstream lugs that release publishes.
    """
    if publishes_downstream_lugs(config_data):
        return
    for where, bess in named_batteries(config_data):
        if bess.get("relative_position") == "DOWNSTREAM":
            raise ValueError(
                f"{where}.relative_position DOWNSTREAM places the battery past downstream "
                "lugs this panel does not publish: from SPAN release 202645 a hardware 3.0 "
                "panel with panel_config.feedthrough false has none. Place it UPSTREAM or "
                "IN_PANEL, or set feedthrough to true."
            )
    lugs = config_data.get("lugs")
    if isinstance(lugs, dict) and "downstream" in lugs:
        raise ValueError(
            "lugs.downstream commissions downstream lugs this panel does not publish: "
            "from SPAN release 202645 a hardware 3.0 panel with panel_config.feedthrough "
            "false publishes none. Remove lugs.downstream, or set feedthrough to true."
        )


_BATTERY_INVERTER_TYPES: Final = ("ac-coupled", "hybrid")


def validate_battery_coupling(config_data: dict[str, object]) -> None:
    """Each battery's inverter type, and the array only a hybrid battery's inverter takes."""
    for where, bess in named_batteries(config_data):
        _validate_one_battery_coupling(where, bess)


def _validate_one_battery_coupling(where: str, bess: Mapping[str, object]) -> None:
    inverter_type = bess.get("inverter_type", "ac-coupled")
    if inverter_type not in _BATTERY_INVERTER_TYPES:
        raise ValueError(
            f"{where}.inverter_type must be one of {', '.join(_BATTERY_INVERTER_TYPES)}, "
            f"not {inverter_type!r}"
        )
    if "pv_array" not in bess:
        return
    array = bess["pv_array"]
    if inverter_type != "hybrid":
        raise ValueError(
            f"{where}.pv_array is the array a hybrid battery's own inverter takes; set "
            f"{where}.inverter_type to hybrid, or remove it"
        )
    if not isinstance(array, dict):
        raise ValueError(
            f"{where}.pv_array must be a section naming nameplate_capacity_w, not {array!r}"
        )
    nameplate = array.get("nameplate_capacity_w")
    if (
        isinstance(nameplate, bool)
        or not isinstance(nameplate, int | float)
        or not math.isfinite(nameplate)
        or nameplate < 0
    ):
        raise ValueError(
            f"{where}.pv_array.nameplate_capacity_w must be a finite number of watts, 0 or "
            f"more, not {nameplate!r}"
        )


def validate_battery_ids(config_data: Mapping[str, object]) -> None:
    """Refuse a published battery without a serial beside another, and two published
    batteries under one device id.

    Each battery's id is the panel's serial and its own identifier, its serial or else
    its ``instance_id`` (``bess_device_id``), so two that name the same would publish
    two devices on one topic. With more than one enabled battery each needs a serial:
    an import pairs a battery with its settings by it, and a clone reads it back from
    what the battery publishes, so a battery named only by ``instance_id`` would publish
    and not round-trip. A battery alone keeps the ``instance_id`` fallback, and a
    battery the panel does not publish takes no id. *config_data*'s panel_config has
    already passed validation.
    """
    serial = panel_device_id(config_data)
    batteries = [
        (where, bess) for where, bess in named_batteries(config_data) if bess.get("enabled")
    ]
    if len(batteries) > 1:
        unserialled = next(
            (where for where, bess in batteries if not bess.get("serial_number")), None
        )
        if unserialled is not None:
            raise ValueError(
                f"{unserialled} has no serial_number: with more than one enabled battery, "
                "each needs its own, which names its device id"
            )
    taken: dict[str, str] = {}
    for where, bess in batteries:
        device_id = bess_device_id(serial, bess)
        if device_id in taken:
            raise ValueError(
                f"{taken[device_id]} and {where} would both publish the device id "
                f"{device_id!r}: give each battery its own serial_number"
            )
        taken[device_id] = where


def validate_mid_beside_one_battery(config_data: Mapping[str, object]) -> None:
    """Refuse a panel with several batteries any of which forms an island.

    A battery that forms a premises-wiring island needs a MID as its child
    (``battery_forms_island``). The pinned emitter places a child under the one device
    of its parent's class a manifest has, and refuses a MID beside several batteries
    (ebus-panel-sim 0.12.0, ``wire/graph_builder.py``, ``build_graph``), so a panel
    publishing several publishes no MID: none of its batteries may form an island,
    whichever it is. The first that does is named, and the remedy offered is
    ``grid_forming: false``; ``panel_config.islandable`` is the retired flat-schema
    key, honoured but not to be written (``_bess_is_grid_forming``).
    *config_data*'s panel_config and batteries have already passed validation.
    """
    batteries = [
        (where, bess) for where, bess in named_batteries(config_data) if bess.get("enabled")
    ]
    if len(batteries) < 2:
        return
    panel = cast("SimulationConfig", config_data)["panel_config"]
    island = next((where for where, bess in batteries if battery_forms_island(bess, panel)), None)
    if island is not None:
        raise ValueError(
            f"{island} forms an island, which needs a MID, and the emitter publishes a MID "
            "only beside a single battery. Set grid_forming: false on each battery."
        )


def validate_connection_counts(config_data: Mapping[str, object]) -> None:
    """Refuse a count that is no whole number of units, and a battery's the wire cannot
    carry as it says.

    ``connection/count`` is an integer counting units (``capabilities/connection.json``
    in the pinned specification), which the emitter publishes as the config writes it,
    so a ``count`` on lugs or a circuit, and a battery's ``unit_count``, is a whole YAML
    number, 0 or more. A battery's ``unit_count`` is the ``count`` of the connection naming it
    (``battery_connection``), so it is refused where none names the battery, and where
    that connection states a different count of its own: it publishes one. A battery
    the panel does not publish is named by none, so its ``unit_count`` is not checked
    against one.

    A connection stands for one battery, so two published batteries on the same one are
    refused first (``_refuse_shared_connections``): the panel would name only the last,
    and their counts would land on one connection. *config_data*'s circuits and lugs
    have already passed validation.
    """
    _refuse_shared_connections(config_data)
    stated: dict[Connection, tuple[str, int]] = {}
    lugs = config_data.get("lugs")
    if isinstance(lugs, dict):
        for direction in ("upstream", "downstream"):
            section = lugs.get(direction)
            if isinstance(section, dict) and "count" in section:
                where = f"lugs.{direction}.count"
                stated[Connection("lugs", direction)] = (where, _count(where, section["count"]))
    for circuit in _listed(config_data.get("circuits")):
        if isinstance(circuit, dict) and "count" in circuit:
            where = f"circuit {circuit['id']!r} count"
            stated[Connection("circuit", str(circuit["id"]))] = (
                where,
                _count(where, circuit["count"]),
            )
    for where, bess in named_batteries(config_data):
        if "unit_count" in bess:
            _validate_unit_count(where, bess, stated)


def _refuse_shared_connections(config_data: Mapping[str, object]) -> None:
    """Refuse two published batteries on one connection, naming both and it.

    A battery is on the connection naming it (``battery_connection``), and one placed
    ``DOWNSTREAM`` with no feed is on the downstream lugs, though the emitter names it
    from none: a lugs connection stands for one battery either way.
    """
    placed: dict[Connection, str] = {}
    for where, bess in named_batteries(config_data):
        connection = _battery_place(bess) if bess.get("enabled") else None
        if connection is None:
            continue
        if connection in placed:
            raise ValueError(
                f"{placed[connection]} and {where} are both on "
                f"{_connection_name(connection)}: a connection stands for one battery, so "
                "place one elsewhere, or feed it from a circuit of its own"
            )
        placed[connection] = where


def _battery_place(bess: Mapping[str, object]) -> Connection | None:
    """The connection *bess* is on: the one naming it, else the downstream lugs for one
    placed there with no feed; None for one in the panel with no feed."""
    connection = battery_connection(bess)
    if connection is None and bess.get("relative_position") == "DOWNSTREAM":
        return Connection("lugs", "downstream")
    return connection


def _connection_name(connection: Connection) -> str:
    if connection.kind == "lugs":
        return f"the {connection.name} lugs"
    return f"circuit {connection.name!r}"


def _validate_unit_count(
    where: str, bess: Mapping[str, object], stated: Mapping[Connection, tuple[str, int]]
) -> None:
    """One battery's ``unit_count``: a count, on the connection naming it, agreeing with
    any count that connection states."""
    unit_count = _count(f"{where}.unit_count", bess["unit_count"])
    if not bess.get("enabled"):
        return
    connection = battery_connection(bess)
    if connection is None:
        raise ValueError(
            f"{where}.unit_count is published as the connection/count of the connection "
            "naming the battery, and none names a battery placed "
            f"{bess.get('relative_position')} with no feed: set its feed to the circuit "
            "feeding it, or remove unit_count"
        )
    if connection in stated and stated[connection][1] != unit_count:
        stated_where, count = stated[connection]
        raise ValueError(
            f"{where}.unit_count {unit_count} disagrees with {stated_where} {count}: both "
            "count the units behind the one connection naming the battery, which "
            "publishes one connection/count. Remove one, or set both alike."
        )


def _count(where: str, value: object) -> int:
    """*value* as a count of units, a whole YAML number 0 or more: never a bool, a
    string or ``2.0``, which would publish as written."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{where} must be a whole number of units, 0 or more, not {value!r}")
    return value


# Sections a config may leave out or set null, each otherwise a mapping of settings.
# `bess` may also list several batteries (`batteries`), so it is checked on its own.
_MAPPING_SECTIONS: Final = ("pv", "evse", "lugs", "broker")


def validate_section_shapes(config_data: Mapping[str, object]) -> None:
    """Refuse a section that is not the mapping of settings it must be.

    Each is read setting by setting when the panel's definition is built, so a scalar
    or a list there would otherwise fail there, with an error naming nothing.
    """
    for section in _MAPPING_SECTIONS:
        value = config_data.get(section)
        if value is not None and not isinstance(value, dict):
            raise ValueError(f"{section} must be a mapping of its settings, not {value!r}")
    bess = config_data.get("bess")
    if bess is not None and not (
        isinstance(bess, dict)
        or (isinstance(bess, list) and all(isinstance(entry, dict) for entry in bess))
    ):
        raise ValueError(f"bess must be a mapping or a list of mappings, not {bess!r}")
    # Read as a mapping wherever the key is present, so null is no way to leave it out.
    params = config_data.get("simulation_params", {})
    if not isinstance(params, dict):
        raise ValueError(f"simulation_params must be a mapping of its settings, not {params!r}")
    for key in ("noise_factor", "time_acceleration"):
        if key in params and not _is_real(params[key]):
            raise ValueError(f"simulation_params.{key} must be a number, not {params[key]!r}")
    syncs = config_data.get("tab_synchronizations", [])
    if not isinstance(syncs, list) or not all(
        isinstance(sync, dict)
        and "behavior" in sync
        and isinstance(sync.get("tabs"), list)
        and all(isinstance(tab, (str, int, float)) for tab in sync["tabs"])
        for sync in syncs
    ):
        raise ValueError(
            "tab_synchronizations must list groups, each a mapping with its behavior and "
            f"the tabs it syncs, not {syncs!r}"
        )
    lugs = config_data.get("lugs")
    if isinstance(lugs, dict):
        for direction in ("upstream", "downstream"):
            value = lugs.get(direction)
            if value is not None and not isinstance(value, dict):
                raise ValueError(
                    f"lugs.{direction} must be a mapping of its commissioning, not {value!r}"
                )


_BATTERY_NUMBERS: Final = (
    "nameplate_capacity_kwh",
    "max_charge_w",
    "max_discharge_w",
    "charge_efficiency",
    "discharge_efficiency",
    "backup_reserve_pct",
    "initial_soe_kwh",
)
_BATTERY_HOURS: Final = ("charge_hours", "discharge_hours")


def validate_battery_settings(config_data: Mapping[str, object]) -> None:
    """Refuse a battery setting that is not the number, or list of hours, it must be,
    on every battery, naming it as ``bess`` or ``bess[<index>]``."""
    for where, bess in named_batteries(config_data):
        _validate_one_battery_settings(where, bess, config_data.get("circuits"))


def _validate_one_battery_settings(
    where: str, bess: Mapping[str, object], circuits: object
) -> None:
    for key in _BATTERY_NUMBERS:
        if key in bess and _as_number(bess[key]) is None:
            raise ValueError(f"{where}.{key} must be a finite number, not {bess[key]!r}")
    capacity = _as_number(bess.get("nameplate_capacity_kwh", 13.5))
    if capacity is not None and capacity <= 0:
        raise ValueError(
            f"{where}.nameplate_capacity_kwh must be above 0, not "
            f"{bess['nameplate_capacity_kwh']!r}: a battery's charge is its energy over it"
        )
    discharge = _as_number(bess.get("discharge_efficiency", 0.95))
    if discharge is not None and discharge <= 0:
        raise ValueError(
            f"{where}.discharge_efficiency must be above 0, not "
            f"{bess['discharge_efficiency']!r}: a battery's discharge is divided by it"
        )
    for key in _BATTERY_HOURS:
        hours = bess.get(key, [])
        if not isinstance(hours, list) or not all(_is_whole(hour) for hour in hours):
            raise ValueError(f"{where}.{key} must be a list of hours of the day, not {hours!r}")
    if "feed" in bess:
        _validate_battery_feed(where, str(bess["feed"]), circuits)


def _validate_battery_feed(where: str, feed: str, circuits: object) -> None:
    """Refuse a battery's ``feed`` naming no circuit the panel publishes.

    The emitter takes a feed naming nothing as it is, and a circuit on no breaker space
    is a what-if device the panel does not publish, so no battery can hang from it.
    """
    named = [
        circuit
        for circuit in (circuits if isinstance(circuits, list) else [])
        if isinstance(circuit, dict) and str(circuit.get("id")) == feed
    ]
    if not named:
        raise ValueError(
            f"{where}.feed {feed!r} names no circuit: set it to the id of the circuit "
            "feeding the battery, or remove it for a battery no circuit feeds"
        )
    if not on_the_panel(named[0]):
        raise ValueError(
            f"{where}.feed names circuit {feed!r}, which sits on no breaker space: a "
            "what-if device, which the panel does not publish, so no battery hangs from it"
        )


# These take a setting as the code reading it does, so a config that ran before keeps
# running: a number may be quoted where its reader converts it.


def _as_number(value: object) -> float | None:
    """*value* as ``float()`` reads a number: a YAML number, or a string of one. None
    where it reads none, or none that is finite."""
    if not isinstance(value, (int, float, str)):
        return None
    try:
        number = float(value)
    except ValueError:
        return None
    return number if math.isfinite(number) else None


def _as_whole_number(value: object) -> int | None:
    """*value* as ``int()`` reads a whole number: a YAML number, or a string of a whole
    one. None where it reads none."""
    if not isinstance(value, (int, float, str)):
        return None
    try:
        return int(value)
    except (ValueError, OverflowError):
        return None


def _is_real(value: object) -> bool:
    """A finite YAML number, for a reader that does arithmetic on it rather than
    converting it: never a string, nor a bool."""
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _is_whole(value: object) -> bool:
    """A space or hour as its readers compare it: a whole YAML number, ``1`` or ``1.0``,
    never a bool or a string, which equals no space or hour."""
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
        and float(value).is_integer()
    )


# Set while validation builds an emitter it then discards.
_VALIDATING: Final = contextvars.ContextVar("panelbench_validating", default=False)


class _QuietWhileValidating(logging.Filter):
    """Drops the SDK's records below WARNING while validation builds its emitter.

    They describe a device tree no one will see, about 19,000 records on 48 circuits
    at DEBUG, for every edit. A context variable marks the build, so a running
    panel's own records, in its own task or thread, still pass; a warning always does.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        return record.levelno >= logging.WARNING or not _VALIDATING.get()


logging.getLogger("homie").addFilter(_QuietWhileValidating())


def validate_emitter_accepts(config_data: SimulationConfig) -> None:
    """Refuse a config the emitter refuses to start a panel on, with its reason.

    PanelBench's own rules say why in its terms. This asks the emitter by building
    it, as a panel's start does (``construct_emitter``), on a transport that records
    what it would publish and is then dropped: every rule the emitter applies to a
    definition then
    applies here, such as a breaker's circuits agreeing in priority, relay lock,
    never-backup, placement and energy seed, and a PV rating above 0. So a config
    PanelBench accepts is one the panel starts on, and the dashboard refuses an edit
    the emitter would. The definition is built from a normalised copy, as the engine
    builds it, and the reason names each circuit by its config ``id``.
    """
    from panelbench.emitter_adapter.definition import build_definition, construct_emitter
    from panelbench.emitter_adapter.instance_ids import (
        circuit_device_id,
        outside_meter_device_id,
    )
    from panelbench.emitter_adapter.wire_capture import RecordingTransport

    config: SimulationConfig = copy.deepcopy(config_data)
    normalize_config(config, source="validation")
    definition = build_definition(config)
    validating = _VALIDATING.set(True)
    try:
        construct_emitter(definition, SetterRegistry(), RecordingTransport())
    except EmitterError as exc:
        reason = str(exc)
        published = [
            *((circuit_device_id(config, c), c["id"]) for c in config.get("circuits") or []),
            *(
                (outside_meter_device_id(config, m), m["id"])
                for m in config.get("outside_meters") or []
            ),
        ]
        # One pass over whole ids, longest first: `circuit-1` begins `circuit-12`, as
        # `…-1-16-1` begins `…-1-16-12`, so replacing one id at a time would misname.
        names = {device_id: str(config_id) for device_id, config_id in published}
        if names:
            ids = "|".join(re.escape(i) for i in sorted(names, key=len, reverse=True))
            whole = re.compile(rf"(?<![\w-])(?:{ids})(?![\w-])")
            reason = whole.sub(lambda match: names[match.group(0)], reason)
        raise ValueError(f"The emitter refuses this panel: {reason}") from exc
    finally:
        _VALIDATING.reset(validating)


def _listed(value: object) -> list[object]:
    return value if isinstance(value, list) else []


def validate_panel_source(panel_source: Any) -> None:
    """Validate panel_source block for clone provenance."""
    if not isinstance(panel_source, dict):
        raise ValueError("panel_source must be a dictionary")

    required_fields = ["origin_serial", "host"]
    for field in required_fields:
        if field not in panel_source:
            raise ValueError(f"Missing required panel_source field: {field}")

    if not isinstance(panel_source["origin_serial"], str):
        raise ValueError("panel_source.origin_serial must be a string")

    if not isinstance(panel_source["host"], str):
        raise ValueError("panel_source.host must be a string")


def validate_double_pole_tabs(index: int, name: str, tabs: list[int]) -> None:
    """Validate that a double-pole (240V) circuit uses a valid tab pair.

    A valid pair must be:
    - Same parity (both odd or both even)
    - Exactly 2 apart
    """
    a, b = sorted(tabs)

    if a % 2 != b % 2:
        raise ValueError(
            f"Circuit {index} ('{name}') has double-pole tabs {tabs} with mixed parity. "
            f"Both tabs must be odd or both even."
        )

    if b - a != 2:
        raise ValueError(
            f"Circuit {index} ('{name}') has double-pole tabs {tabs} that are "
            f"{b - a} apart. Double-pole tabs must be exactly 2 apart."
        )
