"""Build a ``DeviceManifest`` from a loaded clone-profile dict.

The manifest carries identity + physics keys per the v0.3.0 emitter contract.
The emitter parses physics fields via ``ManifestPhysicsView`` at construction
and uses them for relay-state ownership, energy integration, panel-meter
aggregation, and per-leg current calculation.

``build_manifest`` is a thin orchestrator: it asks each ``_xxx_instance(s)``
helper to build its slice of the manifest and concatenates the results.
Adding a new device class is a single ``append`` on the orchestrator and a
new helper — no need to touch the rest."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, Literal

from ebus_panel_sim import DeviceInstance, DeviceManifest

from panelbench.batteries import enabled_batteries, first_enabled_battery
from panelbench.circuit import effective_template
from panelbench.emitter_adapter import commissioning
from panelbench.emitter_adapter.instance_ids import (
    bess_device_id,
    circuit_device_id,
    evse_circuit_serial,
    evse_device_id,
    evse_serial_number,
    lugs_device_ids,
    mid_device_id,
    outside_meter_device_id,
    pv_device_id,
    pv_inverter_device_id,
)
from panelbench.firmware import SPAN_RELEASE_202639, panel_firmware_version, predates
from panelbench.hardware import (
    panel_hardware_version,
    panel_variant,
    publishes_downstream_lugs,
    publishes_pv_devices,
)
from panelbench.inverter import (
    normalise_inverter_type,
    template_inverter_type,
)
from panelbench.panel_models import DEFAULT_PANEL_SIZE, panel_model
from panelbench.pv_section import UNFED_INVERTER_POSITION, bound_pv_circuit_id, unfed_inverters
from panelbench.virtual_devices import on_the_panel

if TYPE_CHECKING:
    from collections.abc import Mapping

    from panelbench.config_types import (
        BESSConfigYAML,
        CircuitDefinitionExtended,
        CircuitTemplateExtended,
        EVSEConfigYAML,
        PanelConfig,
        PVConfigYAML,
        PVInverterYAML,
        SimulationConfig,
    )

# Allowed Homie-convention values for circuit relay-behavior — dash-form on the
# wire.  YAML clones written before the dash convention may still use underscore
# form, so we normalise once before validating.  Inverter type follows the same
# rule but lives in ``inverter``, because the engine and the dashboard have to
# agree with this module on it.
_VALID_RELAY_BEHAVIORS = frozenset({"controllable", "non-controllable", "always-on"})

# What the emitter is given for a circuit whose template records that its panel
# publishes no breaker rating (`breaker_rating: null`, which a clone writes). The
# emitter requires one (ebus-panel-sim 0.12.0, `manifest_physics` reads
# `breaker-rating-a` with `_req_float`), and the circuit lists `breaker/rating` as
# unvalued, so it is never published.
_UNPUBLISHED_BREAKER_RATING_A = 20.0

# Where a battery whose section names no `relative_position` sits, as the emitter
# also places one whose manifest names none (ebus-panel-sim 0.12.0, `manifest_physics`).
_DEFAULT_BATTERY_POSITION: Final = "UPSTREAM"


@dataclass(frozen=True)
class Connection:
    """One of the panel's connection points: a set of lugs by its direction, or a
    circuit by its config ``id``."""

    kind: Literal["lugs", "circuit"]
    name: str


def battery_connection(battery: Mapping[str, object]) -> Connection | None:
    """The connection that names *battery* on the wire, or None where none does.

    The emitter names a battery from the panel's side (ebus-panel-sim 0.12.0,
    ``Emitter._build_snapshot_from_tick``). The upstream lugs' ``fed-by-device-id``
    names one placed ``UPSTREAM``, whatever its ``feed``. Any other is named by the
    ``feeds-device-id`` of the circuit its ``feed`` names, so nothing names one placed
    ``IN_PANEL`` or ``DOWNSTREAM`` with no feed. ``clone`` reads a battery's placement
    back from the same names.

    That connection publishes the battery's ``unit_count`` as its ``connection/count``.
    """
    if battery.get("relative_position", _DEFAULT_BATTERY_POSITION) == "UPSTREAM":
        return Connection("lugs", "upstream")
    feed = battery.get("feed")
    return None if feed is None else Connection("circuit", str(feed))


def _battery_counts(profile: SimulationConfig) -> dict[Connection, str]:
    """The ``count`` each connection naming a published battery takes from its
    ``unit_count``. Validation has made sure the connection states no other, and that
    no two batteries share one."""
    counts: dict[Connection, str] = {}
    for bess in enabled_batteries(profile):
        unit_count = bess.get("unit_count")
        connection = battery_connection(bess)
        if unit_count is not None and connection is not None:
            counts[connection] = commissioning.wire_value(unit_count)
    return counts


def _counted(counts: Mapping[Connection, str], connection: Connection) -> dict[str, str]:
    """*connection*'s ``count`` metadata from a battery it names, where it names one."""
    count = counts.get(connection)
    return {} if count is None else {"count": count}


def normalise_relay_behavior(raw: str) -> str:
    """Coerce ``controllable`` / ``non_controllable`` / ``always_on`` (any
    underscore-vs-dash form) to the dashed Homie convention; default to
    ``controllable`` when unrecognised."""
    candidate = raw.lower().replace("_", "-")
    return candidate if candidate in _VALID_RELAY_BEHAVIORS else "controllable"


def relay_locked(relay_behavior: str) -> bool:
    """Whether a circuit declaring this ``relay_behavior`` has a locked relay.

    The producer-side mirror of ``ebus_panel_sim.manifest_physics.relay_locked``,
    which is what actually decides the published tree: both non-controllable
    spellings are one commissioning flag on the hardware this models, and SPAN
    publishes ``relay-controllable = !always-on``. A locked relay carries no
    ``$settable`` on ``switch/relay``, accepts no ``/set``, is never load-shed,
    and reports ``relay-requester = CONFIGURATION`` at rest
    (``capabilities/switch.md:28-29``).

    Here so that anything offering the user a relay command asks the same
    question the emitter asks before publishing the offer. Takes the config's
    own ``relay_behavior`` spelling rather than manifest metadata, because the
    callers that need it hold a config, not a built manifest.
    """
    return normalise_relay_behavior(relay_behavior) != "controllable"


def build_manifest(profile: SimulationConfig) -> DeviceManifest:
    """Walk the loaded SimulationConfig dict; emit a DeviceManifest the emitter
    consumes. Identity + physics — no behaviour, no schedule, no modelling."""
    instances: list[DeviceInstance] = [
        _panel_instance(profile),
        *_lugs_instances(profile),
        *_circuit_instances(profile),
        *_outside_meter_instances(profile),
    ]
    instances.extend(_bess_instance(profile, bess) for bess in enabled_batteries(profile))
    instances.extend(_published_pv_instances(profile))
    instances.extend(_evse_instances(profile))
    mid = _mid_instance(profile)
    if mid is not None:
        instances.append(mid)
    return DeviceManifest(instances=tuple(instances))


def _panel_instance(profile: SimulationConfig) -> DeviceInstance:
    panel_cfg = profile["panel_config"]
    panel_id = panel_cfg["serial_number"]
    panel_size = int(panel_cfg.get("total_tabs", DEFAULT_PANEL_SIZE))
    return DeviceInstance(
        entity_class="panel",
        instance_id=panel_id,
        display_name=panel_cfg.get("display_name", "Span Panel"),
        metadata={
            "vendor-name": str(panel_cfg.get("vendor_name", "Span")),
            "serial-number": panel_id,
            "firmware-version": panel_firmware_version(profile),
            "hardware-version": panel_hardware_version(profile),
            "panel-size": str(panel_size),
            **_main_breaker(panel_cfg.get("main_size", 200)),
            "panel-model": panel_model(profile),
            "postal-code": str(panel_cfg.get("postal_code", "94103")),
            "time-zone": str(panel_cfg.get("time_zone", "America/Los_Angeles")),
            "service-voltage-v": str(panel_cfg.get("service_voltage_v", 240.0)),
            "line-voltage-v": str(panel_cfg.get("line_voltage_v", 120.0)),
            "islandable": "true" if _islandable(profile) else "false",
            **commissioning.metadata(commissioning.SITE, panel_cfg.get("site") or {}),
            **commissioning.metadata(commissioning.SITE_LOCATION, panel_cfg),
            **commissioning.metadata(commissioning.IMPORT_LIMITS, panel_cfg),
            **commissioning.unvalued_metadata(panel_cfg.get("unvalued")),
        },
    )


def _main_breaker(main_size: int | None) -> dict[str, str]:
    """The main breaker's metadata, or none for a panel without one, which then
    publishes no ``breaker`` node."""
    return {} if main_size is None else {"main-breaker-rating-a": str(int(main_size))}


def _lugs_instances(profile: SimulationConfig) -> list[DeviceInstance]:
    upstream_id, downstream_id = lugs_device_ids(profile)
    lugs = profile.get("lugs") or {}
    counts = _battery_counts(profile)
    # Named after their ids, as SPAN release 202639 names every device it proxies or
    # synthesizes: the captured MAIN 32 publishes its lugs, battery and MID that way.
    # A name on the wire is a $description name only for these, so nothing a person
    # reads is lost; a circuit's name is also its info/name (see _circuit_instances).
    return [
        DeviceInstance(
            entity_class="lugs",
            instance_id=device_id,
            display_name=device_id,
            metadata={
                "direction": direction,
                **_counted(counts, Connection("lugs", direction)),
                **commissioning.metadata(commissioning.LUGS, section),
                **commissioning.unvalued_metadata(section.get("unvalued")),
            },
        )
        for device_id, direction, section in (
            (upstream_id, "upstream", lugs.get("upstream") or {}),
            (downstream_id, "downstream", lugs.get("downstream") or {}),
        )
        if direction == "upstream" or publishes_downstream_lugs(profile)
    ]


def _outside_meter_instances(profile: SimulationConfig) -> list[DeviceInstance]:
    """Each meter outside the panel, a circuit device with a meter alone.

    Named after its device id, which scopes its config ``id`` to the panel as a
    circuit's is scoped, because the panel publishes no other name for it.
    """
    instances: list[DeviceInstance] = []
    for meter in profile.get("outside_meters") or []:
        instance_id = outside_meter_device_id(profile, meter)
        instances.append(
            DeviceInstance(
                entity_class="remote-ct",
                instance_id=instance_id,
                display_name=instance_id,
                metadata=commissioning.unvalued_metadata(meter.get("unvalued")),
            )
        )
    return instances


def _circuit_instances(profile: SimulationConfig) -> list[DeviceInstance]:
    named_by_id = not predates(panel_firmware_version(profile), SPAN_RELEASE_202639)
    counts = _battery_counts(profile)
    instances: list[DeviceInstance] = []
    published = [c for c in profile.get("circuits") or [] if on_the_panel(c)]
    for idx, c in enumerate(published, start=1):
        tabs = c["tabs"]
        template = _template_of(profile, c)
        commissioned_system: str | None
        # What the circuit records as unpublished by a null rather than in `unvalued`.
        unpublished: list[str] = []
        if c.get("pcs_priority", 0) is None:
            unpublished.append("pcs/priority")
        if template is None:
            relay_behavior_raw = "controllable"
            priority = "NICE_TO_HAVE"
            breaker_rating = 20.0
            never_backup = False
            commissioned_system = None
        else:
            relay_behavior_raw = str(template.get("relay_behavior", "controllable"))
            priority = str(template.get("priority", "NICE_TO_HAVE")).upper()
            never_backup = bool(template.get("never_backup", False))
            commissioned_system = template.get("commissioned_system")
            # ``breaker_rating_a`` is the producer-side legacy key; the typed
            # ``breaker_rating`` (no units suffix) is the canonical YAML field.
            # Read both so manifests built from older clones still work. A rating
            # recorded as absent is not 20 A: see `_UNPUBLISHED_BREAKER_RATING_A`.
            rating = template.get("breaker_rating_a") or template.get("breaker_rating", 20)
            breaker_rating = float(rating) if rating is not None else _UNPUBLISHED_BREAKER_RATING_A
            if rating is None:
                unpublished.append("breaker/rating")
        relay_behavior = normalise_relay_behavior(relay_behavior_raw)
        instance_id = circuit_device_id(profile, c)
        instances.append(
            DeviceInstance(
                entity_class="circuit",
                instance_id=instance_id,
                # The circuit's own name, published as its info/name. From SPAN release
                # 202639 the panel names the device itself after its id, so that is its
                # $description name; before, the device carries the circuit's name too.
                display_name=c.get("name", c["id"]),
                description_name=instance_id if named_by_id else None,
                metadata={
                    "tab-numbers": ",".join(str(int(t)) for t in tabs),
                    "breaker-rating-a": str(breaker_rating),
                    "default-priority": priority,
                    "relay-behavior": relay_behavior,
                    # A main panel's circuits sit on its busbar, so `upstream-of-lugs`
                    # is the only placement any config here models. `downstream-of-lugs`
                    # means the load is past the feedthrough, which the spec puts in a
                    # *sub-enclosure* — its own device with its own circuits — not in
                    # this panel's circuit list (distribution-enclosure.md 0.12, and
                    # electrification-bus/distribution-enclosure-simulator#30).
                    #
                    # The old default was `downstream-of-lugs`, inherited from upstream's
                    # example. It put every circuit past the feedthrough, which makes the
                    # feedthrough sum equal the whole panel and the two lugs devices
                    # publish byte-identical meters — indistinguishable, so a mapping that
                    # swapped them read the same. `test_lugs_are_distinguishable.py` is the
                    # guard; this default is only what keeps configs terse.
                    "placement": str(c.get("placement", "upstream-of-lugs")),
                    "always-on": "true" if relay_behavior == "always-on" else "false",
                    # A config that names none gets its position. A clone writes the
                    # panel's own, or null where the panel publishes none, as it does
                    # on a commissioned PV circuit; then none is given.
                    **_pcs_priority(c, idx),
                    # The energy a clone read from its panel, so the clone's registers
                    # carry on from the panel's rather than starting at zero.
                    **_energy_seeds(template),
                    # The second commissioning lock, independent of the relay one:
                    # `load-shed/priority` publishes with `$settable = !never-backup`, so
                    # a locked circuit offers a consumer no way to re-prioritise it. Set
                    # only when true — `manifest_physics.never_backup` reads an absent key
                    # as unlocked, and the emitter rejects the key on any circuit whose
                    # `default-priority` is not `OFF_GRID`, so writing a blanket "false"
                    # would add a key to every manifest that changes nothing. Contrast
                    # `always-on` above, which the relay predicate ORs and so must always
                    # be written.
                    **({"never-backup": "true"} if never_backup else {}),
                    # The emitter locks the relay and fixes the priority at NEVER from
                    # this key alone; validation has already required the config to say
                    # both, so the published tree and the config cannot disagree.
                    **(
                        {"commissioned-system": commissioned_system} if commissioned_system else {}
                    ),
                    **_solar_role(profile, template),
                    **_counted(counts, Connection("circuit", str(c["id"]))),
                    **commissioning.metadata(commissioning.CIRCUIT, c),
                    **_shared_with(profile, c),
                    **commissioning.unvalued_metadata(c.get("unvalued"), unpublished),
                },
            ),
        )
    return instances


def _solar_role(
    profile: SimulationConfig, template: CircuitTemplateExtended | None
) -> dict[str, str]:
    """A PV circuit's feeds role, under a variant that publishes no PV device.

    The inverter is then no device of its own: the circuit feeding it says what it
    feeds instead, and the emitter books its power as solar. A role the circuit states
    itself, in ``feeds_role``, is written after this and wins.
    """
    if template is None or template.get("device_type") != "pv":
        return {}
    if publishes_pv_devices(panel_variant(profile)):
        return {}
    return {"feeds-role": "SOLAR"}  # eBus connection/feeds-role SOLAR


def _shared_with(profile: SimulationConfig, circuit: CircuitDefinitionExtended) -> dict[str, str]:
    """The circuits sharing *circuit*'s meter and relay, by device id, where it names any."""
    peers = circuit.get("shared_with") or []
    if not peers:
        return {}
    return {"shared-with-device-ids": ",".join(_named_device_id(profile, p) for p in peers)}


def _named_device_id(profile: SimulationConfig, circuit_id: str) -> str:
    """The device id of the circuit whose config ``id`` is *circuit_id*, as a tandem's
    lists and a battery's feed name it; validation has made sure there is one."""
    circuit = next(c for c in profile.get("circuits") or [] if str(c["id"]) == circuit_id)
    return circuit_device_id(profile, circuit)


def _energy_seeds(template: CircuitTemplateExtended | None) -> dict[str, str]:
    profile = template.get("energy_profile") if template is not None else None
    if not profile:
        return {}
    seeds = {
        "initial-consumed-wh": profile.get("initial_consumed_energy_wh"),
        "initial-produced-wh": profile.get("initial_produced_energy_wh"),
    }
    return {key: str(float(value)) for key, value in seeds.items() if value}


def _pcs_priority(circuit: CircuitDefinitionExtended, position: int) -> dict[str, str]:
    if "pcs_priority" not in circuit:
        return {"pcs-priority": str(position)}
    priority = circuit["pcs_priority"]
    return {} if priority is None else {"pcs-priority": str(priority)}


def _bess_instance(profile: SimulationConfig, bess_cfg: BESSConfigYAML) -> DeviceInstance:
    """The device one battery the panel publishes is, under its own id, serial and feed."""
    bess_meta: dict[str, str] = {
        "vendor-name": str(bess_cfg.get("vendor", "Span")),
        "nameplate-capacity-kwh": str(bess_cfg.get("nameplate_capacity_kwh", 13.5)),
        "relative-position": str(bess_cfg.get("relative_position", _DEFAULT_BATTERY_POSITION)),
    }
    if "inverter_type" in bess_cfg:
        bess_meta["inverter-type"] = str(bess_cfg["inverter_type"])
    model = bess_cfg.get("model") or bess_cfg.get("product_name")
    if model is not None:
        bess_meta["model"] = str(model)
    if "part_number" in bess_cfg:
        bess_meta["part-number"] = str(bess_cfg["part_number"])
    if "serial_number" in bess_cfg:
        bess_meta["serial-number"] = str(bess_cfg["serial_number"])
    if "firmware_version" in bess_cfg:
        bess_meta["firmware-version"] = str(bess_cfg["firmware_version"])
    if "feed" in bess_cfg:
        bess_meta["feed"] = _named_device_id(profile, str(bess_cfg["feed"]))
    if "initial_soe_kwh" in bess_cfg:
        bess_meta["initial-soe-kwh"] = str(bess_cfg["initial_soe_kwh"])
    bess_meta.update(commissioning.unvalued_metadata(bess_cfg.get("unvalued")))
    instance_id = bess_device_id(profile["panel_config"]["serial_number"], bess_cfg)
    return DeviceInstance(
        entity_class="bess",
        instance_id=instance_id,
        display_name=instance_id,  # as SPAN names it; see _lugs_instances
        metadata=bess_meta,
    )


def _mid_instance(profile: SimulationConfig) -> DeviceInstance | None:
    """The Microgrid Interconnect Device a commissioned BESS brings with it.

    v1.0 introduced this: *every* BESS child publishes a MID carrying the grid and
    islanding state, and where the hardware presents no separable MID the panel
    synthesizes one. It is the islanding authority, and it is where
    ``grid-forming-entity`` and ``islanding-state`` live — the successors to the
    flat schema's ``dominant-power-source``.

    Gated on a BESS that forms a premises-wiring island, because a MID that cannot
    island has nothing to be the authority over. See ``_bess_is_grid_forming`` for
    why the battery decides that and not the PV inverter.

    Placement is not set here. ``wire/mapping/mid.yaml`` declares it
    ``child-of-parent`` with ``parent_entity_class: bess``, so the graph builder
    parents it under the battery and the panel sees it as a grandchild — which is
    what real r202633 firmware publishes, verified live by eBus. The device id
    follows ``<bess-id>-mid`` from the migration guide's stability table; on real
    firmware the BESS id is itself ``<proxier>-<serial>``, which is why the same
    rule yields ``<panel>-<bess>-mid`` there and a shorter id here.

    Every metadata key is optional to the emitter, so this publishes only what the
    config actually knows rather than inventing identity for a synthesized device.

    A panel has one MID, the first battery's it publishes (``first_enabled_battery``),
    whose identity keys it reads.
    """
    bess_cfg = first_enabled_battery(profile)
    if bess_cfg is None or not publishes_mid(profile):
        return None

    metadata = {"vendor-name": str(bess_cfg.get("mid_vendor") or bess_cfg.get("vendor", "Span"))}
    serial = bess_cfg.get("serial_number")
    mid_serial = bess_cfg.get("mid_serial_number")
    if mid_serial is not None:
        # The MID's own, as a clone reads it from the MID its panel publishes.
        metadata["serial-number"] = str(mid_serial)
    elif serial is not None:
        # Derived from the battery's serial, not invented: the MID is part of that
        # unit, so a consumer resolving one to the other should be able to.
        metadata["serial-number"] = f"{serial}-mid"
    mid_model = bess_cfg.get("mid_product_name")
    if mid_model is not None:
        metadata["model"] = str(mid_model)
    # Firmware and hardware revision are the MID's own, not the battery's, so they
    # get their own keys rather than reusing the BESS values. r202633 documents all
    # three of model/firmware-version/hardware-version on the MID's info node, and
    # they are what a consumer shows on the device card.
    mid_firmware = bess_cfg.get("mid_firmware_version")
    if mid_firmware is not None:
        metadata["firmware-version"] = str(mid_firmware)
    mid_hardware = bess_cfg.get("mid_hardware_version")
    if mid_hardware is not None:
        metadata["hardware-version"] = str(mid_hardware)
    metadata.update(commissioning.unvalued_metadata(bess_cfg.get("mid_unvalued")))
    instance_id = mid_device_id(profile["panel_config"]["serial_number"], bess_cfg)
    return DeviceInstance(
        entity_class="mid",
        instance_id=instance_id,
        display_name=instance_id,  # as SPAN names it; see _lugs_instances
        metadata=metadata,
    )


def pv_section_circuit(profile: SimulationConfig) -> CircuitDefinitionExtended | None:
    """The PV circuit feeding the inverter the top-level ``pv`` section describes.

    ``pv_section.bound_pv_circuit_id`` states the rule, and the loader folds the
    section's rating by it, so the circuit named here is the one the loader rated.

    Raises:
        ValueError: as ``bound_pv_circuit_id``.
    """
    circuit_id = bound_pv_circuit_id(profile)
    if circuit_id is None:
        return None
    return next(
        circuit for circuit in profile.get("circuits") or [] if str(circuit["id"]) == circuit_id
    )


def _pv_instance(profile: SimulationConfig) -> DeviceInstance | None:
    """The single PV device this panel has always published, fed by ``pv_section_circuit``.

    With no PV circuit, the inverter no circuit feeds that the section's own keys
    describe, where they describe one (``pv_section.unfed_inverters``).
    """
    pv_cfg = profile.get("pv") or {}
    circuit = pv_section_circuit(profile)
    if circuit is None and unfed_inverters(profile) != "section":
        return None
    relative_position = pv_cfg.get("relative_position")
    if relative_position is None:
        relative_position = "IN_PANEL" if circuit is not None else UNFED_INVERTER_POSITION
    # With no PV circuit -- an inverter upstream of the panel, or a config written
    # before templates carried `device_type` -- the first producer's template is the
    # only one there is to read the inverter's type from.
    inverter_template = (
        _template_of(profile, circuit)
        if circuit is not None
        else _first_producer_template(profile)
    )
    instance_id = pv_device_id(profile["panel_config"]["serial_number"], pv_cfg)
    return DeviceInstance(
        entity_class="pv",
        instance_id=instance_id,
        display_name=instance_id,
        metadata=_pv_metadata(
            profile,
            circuit,
            pv_cfg,
            feed=_circuit_device_id(profile, circuit),
            inverter_template=inverter_template or {},
            relative_position=str(relative_position),
            firmware=_circuit_firmware(circuit, pv_cfg),
        ),
    )


def _inverter_identity(
    circuit: CircuitDefinitionExtended | None, defaults: PVInverterYAML
) -> dict[str, str]:
    """The ``info`` metadata naming the inverter *circuit* feeds.

    The circuit's own values first, because a DER's identity belongs to the circuit
    that feeds it; then *defaults*, the top-level ``pv`` section, which describes the
    inverter ``pv_section_circuit`` binds it to, as it did before circuits could
    carry one.
    """
    own_vendor = circuit.get("vendor") if circuit is not None else None
    own_model = circuit.get("model") if circuit is not None else None
    own_serial = circuit.get("serial_number") if circuit is not None else None
    # `str()` as `_pv_instance` always applied it: YAML may hand a number for a
    # model or serial written without quotes.
    identity = {"vendor-name": str(own_vendor or defaults.get("vendor", "Enphase"))}
    model = own_model or defaults.get("product_name")
    if model:
        identity["model"] = str(model)
    serial = own_serial or defaults.get("serial_number")
    if serial:
        identity["serial-number"] = str(serial)
    return identity


def _pv_metadata(
    profile: SimulationConfig,
    circuit: CircuitDefinitionExtended | None,
    defaults: PVInverterYAML,
    *,
    feed: str | None,
    inverter_template: Mapping[str, object],
    relative_position: str,
    firmware: str | None,
) -> dict[str, str]:
    """One inverter's manifest metadata, for the single device and for each of several.

    *defaults* is the top-level ``pv`` section for the inverter ``pv_section_circuit``
    binds it to, the inverter itself for one no circuit feeds listed in the
    section's ``inverters``, and empty for the others. Its declared inverter type
    wins over *inverter_template*'s. Its nameplate is read only where there is no
    circuit: the circuit template's is the one source, and the loader has folded the
    section's into it. *firmware* is the caller's: see ``_circuit_firmware``.
    """
    declared_inverter = defaults.get("inverter_type")
    inverter_type = (
        normalise_inverter_type(str(declared_inverter))
        if declared_inverter is not None
        else template_inverter_type(inverter_template)
    )
    # The circuit's template is the rating's one source; the loader has folded the
    # `pv` section's into it (`pv_rating`). Only an inverter with no PV circuit, one
    # upstream of the panel, is rated by the section itself.
    nameplate = (
        _circuit_nameplate_w(profile, circuit, 5000.0)
        if circuit is not None
        else defaults.get("nameplate_capacity_w") or 5000.0
    )
    metadata = {
        **_inverter_identity(circuit, defaults),
        "nominal-power-w": str(nameplate),
        "inverter-type": inverter_type,
        "relative-position": relative_position,
    }
    if firmware is not None:
        metadata["firmware-version"] = firmware
    if feed is not None:
        metadata["feed"] = feed
    return metadata


def _circuit_firmware(
    circuit: CircuitDefinitionExtended | None, section: Mapping[str, object]
) -> str | None:
    """The firmware version of the device *circuit* feeds, an inverter or a drive.

    The circuit's own first, then *section*'s, the top-level ``pv`` or ``evse``
    section, for every such device, not only the first: a firmware version is not
    identity, and a device that declares ``info/firmware-version`` without a value
    leaves a consumer's entity waiting forever.
    """
    own = circuit.get("firmware_version") if circuit is not None else None
    if own:
        return str(own)
    return str(section["firmware_version"]) if "firmware_version" in section else None


def unfed_inverter_ratings(profile: SimulationConfig) -> dict[str, float]:
    """The rating of each PV device the panel publishes fed by no circuit, by device id.

    Those are the devices whose production the emitter takes as ``TickInputs.pv``; a
    fed one's is its circuit's power already. Each is rated as its device publishes
    ``nominal-power-w``, so an inverter never publishes one rating and produces at
    another (``pv_rating``).
    """
    return {
        pv.instance_id: float(pv.metadata["nominal-power-w"])
        for pv in _published_pv_instances(profile)
        if "feed" not in pv.metadata
    }


def _published_pv_instances(profile: SimulationConfig) -> list[DeviceInstance]:
    """``_pv_instances`` where the panel's variant publishes PV devices, else none."""
    return _pv_instances(profile) if publishes_pv_devices(panel_variant(profile)) else []


def _pv_instances(profile: SimulationConfig) -> list[DeviceInstance]:
    """One PV device per inverter, or the single device this panel has always published.

    Several devices for a panel with two or more PV circuits from SPAN release
    202639, or naming no release. Otherwise ``_pv_instance``'s one device: a panel
    with one inverter keeps its id under every firmware, and a panel before 202639
    published one aggregate device fed by one PV circuit, ``pv_section_circuit``
    (SPAN-API-Client-Docs CHANGELOG, Release 202639).

    Every PV device is named after its own device id, as SPAN firmware names an
    inverter (both public MAIN 32 captures, r202633 and r202639), so no name
    follows a circuit's place in the list.

    The inverters no circuit feeds that the section's ``inverters`` lists follow,
    each its own device (``_unfed_pv_instances``).
    """
    circuits = circuits_for_device_type(profile, "pv")
    if len(circuits) < 2 or predates(panel_firmware_version(profile), SPAN_RELEASE_202639):
        single = _pv_instance(profile)
        fed = [] if single is None else [single]
    else:
        fed = _fed_pv_instances(profile, circuits)
    return [*fed, *_unfed_pv_instances(profile, numbered_after=len(fed))]


def _fed_pv_instances(
    profile: SimulationConfig, circuits: list[CircuitDefinitionExtended]
) -> list[DeviceInstance]:
    """One PV device per PV circuit, each fed by its own circuit."""
    panel_id = profile["panel_config"]["serial_number"]
    pv_cfg = profile.get("pv") or {}
    section_circuit = pv_section_circuit(profile)
    instances: list[DeviceInstance] = []
    for circuit in circuits:
        # The `pv` section describes one inverter, as it did when a panel had one.
        defaults: PVConfigYAML = pv_cfg if circuit is section_circuit else {}
        circuit_id = circuit_device_id(profile, circuit)
        metadata = _pv_metadata(
            profile,
            circuit,
            defaults,
            feed=circuit_id,
            inverter_template=_template_of(profile, circuit) or {},
            relative_position=str(defaults.get("relative_position", "IN_PANEL")),
            firmware=_circuit_firmware(circuit, pv_cfg),
        )
        identifier = metadata.get("serial-number") or metadata.get("model")
        instance_id = pv_inverter_device_id(panel_id, identifier, circuit_id)
        instances.append(
            DeviceInstance(
                entity_class="pv",
                instance_id=instance_id,
                display_name=instance_id,
                metadata=metadata,
            )
        )
    return instances


def _unfed_pv_instances(profile: SimulationConfig, *, numbered_after: int) -> list[DeviceInstance]:
    """One PV device per inverter the ``pv`` section's ``inverters`` lists, fed by no circuit.

    As release 202639 publishes each inverter of a panel whose inverters no circuit
    feeds. Each is identified and rated by its own entry, its firmware version
    defaulting to the section's as every inverter's does (``_circuit_firmware``), and
    placed upstream of the panel unless it says otherwise, as the section's own
    inverter is with no circuit. Numbered after the inverters PV circuits feed, so an
    id defaulted by number never repeats one of theirs.
    """
    if unfed_inverters(profile) != "inverters":
        return []
    pv_cfg = profile.get("pv") or {}
    panel_id = profile["panel_config"]["serial_number"]
    inverter_template: Mapping[str, object] = _first_producer_template(profile) or {}
    instances: list[DeviceInstance] = []
    for number, inverter in enumerate(pv_cfg.get("inverters") or [], start=numbered_after + 1):
        own_firmware = inverter.get("firmware_version")
        instance_id = pv_device_id(panel_id, inverter, number)
        instances.append(
            DeviceInstance(
                entity_class="pv",
                instance_id=instance_id,
                display_name=instance_id,
                metadata=_pv_metadata(
                    profile,
                    None,
                    inverter,
                    feed=None,
                    inverter_template=inverter_template,
                    relative_position=str(
                        inverter.get("relative_position", UNFED_INVERTER_POSITION)
                    ),
                    firmware=(
                        str(own_firmware) if own_firmware else _circuit_firmware(None, pv_cfg)
                    ),
                ),
            )
        )
    return instances


def _evse_instances(profile: SimulationConfig) -> list[DeviceInstance]:
    evse_cfg = profile.get("evse") or {}
    panel_id = profile["panel_config"]["serial_number"]
    feed_circuits = circuits_for_device_type(profile, "evse")
    explicit_feed = str(evse_cfg["feed"]) if "feed" in evse_cfg else None
    if explicit_feed:
        feeds = [explicit_feed]
    else:
        feeds = [circuit_device_id(profile, circuit) for circuit in feed_circuits]
    if not feeds and evse_cfg.get("enabled"):
        feeds = [""]
    if not feeds:
        return []

    instances: list[DeviceInstance] = []
    for idx, feed in enumerate(feeds, start=1):
        # `feed_circuits` is the same list `feeds` was built from, in the same order,
        # so index `idx-1` is this instance's circuit -- except on the explicit-feed
        # path, which pins a single feed by id and has no circuit to read.
        circuit = (
            feed_circuits[idx - 1] if not explicit_feed and idx <= len(feed_circuits) else None
        )
        instances.append(
            DeviceInstance(
                entity_class="evse",
                instance_id=evse_device_id(panel_id, evse_cfg, idx),
                display_name=_evse_display_name(feed_circuits, idx),
                metadata=_evse_metadata(panel_id, circuit, evse_cfg, idx=idx, feed=feed),
            ),
        )
    return instances


def _evse_metadata(
    panel_id: str,
    circuit: CircuitDefinitionExtended | None,
    evse_cfg: EVSEConfigYAML,
    *,
    idx: int,
    feed: str,
) -> dict[str, str]:
    """One drive's manifest metadata: the ``evse`` section's, then its circuit's own.

    The circuit's serial wins over the panel-and-position derivation, so a config
    that pins identity is immune to circuit reordering. Its firmware version wins
    over the ``evse`` section's, which is every drive's default: see
    ``_circuit_firmware``.
    """
    metadata = {
        "vendor-name": str(evse_cfg.get("vendor", "SPAN")),
        "model": str(evse_cfg.get("product", "SPAN Drive")),
        "part-number": str(evse_cfg.get("part_number", "SPN-DRV-001")),
        "firmware-version": _circuit_firmware(circuit, evse_cfg) or "sim/v0.1.0",
        "max-current-a": str(evse_cfg.get("max_current_a", 32.0)),
        "serial-number": evse_circuit_serial(circuit)
        or evse_serial_number(evse_cfg, panel_id, idx),
    }
    if circuit is not None:
        metadata.update(commissioning.metadata(commissioning.EVSE, circuit))
        metadata.update(commissioning.unvalued_metadata(circuit.get("device_unvalued")))
    if feed:
        metadata["feed"] = feed
    return metadata


def publishes_mid(profile: SimulationConfig) -> bool:
    """Whether the panel publishes a MID: the first battery it publishes forms a
    premises-wiring island (``_bess_is_grid_forming``)."""
    return _bess_is_grid_forming(profile)


def battery_forms_island(bess: BESSConfigYAML, panel: PanelConfig) -> bool:
    """Whether the battery *bess*, in the panel *panel*, forms a premises-wiring island.

    Steps 1 to 3 of ``_bess_is_grid_forming``'s resolution order: its own
    ``grid_forming`` if it states one, else the panel's ``islandable`` if that is
    stated, else it does.
    """
    if "grid_forming" in bess:
        return bool(bess["grid_forming"])

    if "islandable" in panel:
        return bool(panel["islandable"])

    return True


def _bess_is_grid_forming(profile: SimulationConfig) -> bool:
    """Whether the battery forms a premises-wiring island — which is what a MID means.

    The battery is the first the panel publishes (``first_enabled_battery``), the one
    the MID belongs to.

    `devices/bess.md` classifies on the capability set rather than on any declared
    type: "a MID `grid` child means premises-segment backup ... neither means no
    backup", and "a premises-wiring grid-forming BESS publisher MUST include a MID
    child device". So the MID follows the *battery*, and this is the property that
    decides whether one exists.

    It used to be decided by the PV inverter. Those agree for a hybrid-inverter site,
    which is why the MID appeared at all, and they diverge for the cases that matter
    most: a grid-forming BESS with AC-coupled PV, and a grid-forming BESS with no PV
    whatsoever -- the canonical residential backup product, which published a battery
    and no MID at all.

    A commissioned battery now DEFAULTS to grid-forming. The previous default claimed
    less with nothing declared, which reads as the careful choice and was not: the
    configs that declare nothing are the overwhelming majority -- everything the flat
    simulator wrote, every clone taken before the key existed, and two of this
    repository's own shipped defaults -- so the cautious default silently withheld the
    MID from almost every real config, and a consumer had no islanding state and no
    error explaining why. Claiming less is only honest when the claim is uncertain;
    a commissioned BESS in a SPAN enclosure forms a premises island.

    Resolution order:

    0. No commissioned battery, no island. Nothing else is consulted, because there is
       no grid-forming source for the other answers to be about -- a panel that
       inherited ``islandable: true`` and has no BESS is claiming a capability it
       cannot have. This also keeps the widened default from reaching the *panel*
       metadata key, which unlike the MID gate has no battery check of its own.
    1. ``bess.grid_forming`` — says the thing directly, in both directions. A
       grid-following battery still says so and still publishes no MID.
    2. ``panel_config.islandable`` — the flat schema's panel-level boolean, which v1.0
       retires in favour of MID presence. Honoured so an existing clone that set it
       false keeps meaning what it said, and not written by anything new.
    3. Otherwise the battery forms an island.

    The hybrid-PV inference this used to end on is gone. It could only ever answer
    "yes", which the default now covers, and answering "no" for a non-hybrid inverter
    is exactly the reading that made a battery beside AC-coupled solar lose its MID.
    """
    bess_cfg = first_enabled_battery(profile)
    if bess_cfg is None:
        return False

    return battery_forms_island(bess_cfg, profile["panel_config"])


def _islandable(profile: SimulationConfig) -> bool:
    """Whether this enclosure participates in a premises-wiring island.

    Identical to the battery being grid-forming, because that battery is what forms
    the island. Kept as a separate name because the *panel* metadata key is about the
    enclosure and the MID gate is about the BESS; they coincide today and would not if
    a standalone MID ever appeared (see `bess.md`, "an architecturally valid
    alternative ... is not yet present in commercial products").
    """
    return _bess_is_grid_forming(profile)


def _first_producer_template(profile: SimulationConfig) -> CircuitTemplateExtended | None:
    """The template of the first producer circuit on the panel, read for a PV device with
    no PV circuit."""
    for circuit in profile.get("circuits") or []:
        if not on_the_panel(circuit):
            continue
        template = _template_of(profile, circuit)
        if template is None:
            continue
        energy_profile = template.get("energy_profile")
        if energy_profile is None:
            continue
        if str(energy_profile.get("mode", "")) == "producer":
            return template
    return None


def _circuit_device_id(
    profile: SimulationConfig, circuit: CircuitDefinitionExtended | None
) -> str | None:
    """The device id *circuit* publishes, which a DER it feeds names as its ``feed``."""
    if circuit is None:
        return None
    return circuit_device_id(profile, circuit)


def circuits_for_device_type(
    profile: SimulationConfig,
    device_type: str,
) -> list[CircuitDefinitionExtended]:
    """The circuits on the panel whose template, as each has it, feeds a *device_type*
    device, in list order: the one list the manifest and each tick's readings take."""
    circuits: list[CircuitDefinitionExtended] = []
    for circuit in profile.get("circuits") or []:
        template = _template_of(profile, circuit)
        if (
            template is not None
            and template.get("device_type") == device_type
            and on_the_panel(circuit)
        ):
            circuits.append(circuit)
    return circuits


def _evse_display_name(feed_circuits: list[CircuitDefinitionExtended], idx: int) -> str:
    if 0 <= idx - 1 < len(feed_circuits):
        return str(feed_circuits[idx - 1].get("name", "EV Charger"))
    return "EV Charger"


def _template_of(
    profile: SimulationConfig, circuit: CircuitDefinitionExtended
) -> CircuitTemplateExtended | None:
    """*circuit*'s template as the panel models it (``circuit.effective_template``),
    or None where it names none."""
    template = (profile.get("circuit_templates") or {}).get(circuit.get("template", ""))
    return None if template is None else effective_template(template, circuit)


def _circuit_nameplate_w(
    profile: SimulationConfig, circuit: CircuitDefinitionExtended | None, default: float
) -> float:
    """The nameplate rating of the device *circuit* feeds, from its template."""
    if circuit is None:
        return default
    template = _template_of(profile, circuit)
    if template is None:
        return default
    energy_profile = template.get("energy_profile", {})
    return float(energy_profile.get("nameplate_capacity_w", default))
