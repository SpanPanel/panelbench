"""Device-ID derivation for emitter manifest entries — the only place it happens.

Circuit UUIDs were lifted from publisher.py so the simulator's derivation matches
what the legacy publisher produced: UUID v5 with a fixed namespace, so the same
circuit always yields the same UUID across restarts. The name hashed is
``<panel-serial>/<circuit-id>`` rather than the circuit id alone — see
`stable_circuit_uuid`.

The rest of the device ids live here for a different reason. They follow the
migration guide's Device ID Stability table, because **a Home Assistant entity's
`unique_id` derives from the device id**, and entity survival across the firmware
upgrade is the acceptance criterion this whole simulator exists to make measurable.
A consumer validated against ids no panel publishes has not been validated on the
axis that decides whether a user's history survives.

    Panel         <panel-serial>
    Lugs          <panel-serial>-lugs-{up,dn}
    Circuit       <circuit-uuid>   (uuid5 of <panel-serial>/<circuit-id>)
    BESS/PV/EVSE  <proxier-id>-<identifier>   (proxied; proxier is the panel)
    PV, several   <panel>-<slug of serial or model>-<feed circuit uuid>
    MID           <bess-id>-mid

except on a hardware 3.0 panel whose config numbers its circuits
(``circuit_number``), which names them as such a panel does: by SPAN's number
for each, ``<n>``, under the shape its release gives it (``circuit_device_id``).

    Circuit       circuit-<n>, then <panel-serial>-<hex16>-1-16-<n> from 202645
    Remote CT     remote-ct-<n>, then <panel-serial>-<hex16>-1-42-<n>
    Lugs          <panel-serial>-<hex16>-1-21-2 upstream from 202645

`devices/distribution-enclosure.md` Example 1 shows the proxied form concretely:
`xy-0001-aaaaa-lugs-up`, `xy-0001-aaaaa-TG000000000001` (panel + the BESS's own
serial), `xy-0001-aaaaa-pv-1`, `xy-0001-aaaaa-TG000000000001-mid`.

**Single source of truth, deliberately.** `spec_generator` builds the manifest and
`runtime` builds the per-tick inputs and the BESS config, and both need the same
ids — the emitter looks physics up by instance id, so a disagreement is not a
cosmetic drift but a `KeyError`. They previously derived ids independently from the
same config keys, which is the shape of bug that hides until the two defaults
diverge. Both now call these functions.
"""

from __future__ import annotations

import hashlib
import re
import uuid
from typing import TYPE_CHECKING, Final

from ebus_sdk import sanitize_homie_id

from panelbench.firmware import SPAN_RELEASE_202645, panel_firmware_version, predates
from panelbench.hardware import panel_variant

if TYPE_CHECKING:
    from collections.abc import Mapping

_CIRCUIT_NAMESPACE = uuid.UUID("a1b2c3d4-e5f6-7890-abcd-ef1234567890")


def stable_circuit_uuid(panel_id: str, circuit_id: str) -> str:
    """Deterministic dashless UUID for a circuit, scoped to the panel that owns it.

    Every other id here is already panel-scoped, because every other device is named
    relative to its proxier. A circuit's was not: it hashed the YAML `id` alone, and
    those ids are shared vocabulary across the shipped configs — `MAIN_32.yaml` and
    `MAIN_40.yaml` both have a `solar_inverter` and an `oven`. One panel per broker
    makes that harmless, which is why it survived; two panels in one add-on publish
    to one broker, and the two `solar_inverter`s then claim the same device id and
    the same `ebus/5/<uuid>/...` topics. Both panels write every tick, so each
    circuit's readings alternate between two unrelated loads and a consumer sees
    energy counters that fall as often as they rise.

    Hashing `<panel-serial>/<circuit-id>` scopes the id to its owner the way the
    `<proxier>-<identifier>` forms do. The separator is `/` and not `-` because a
    panel serial may itself contain `-`, and any separator the serial can contain
    admits two different (panel, circuit) pairs hashing the same name.

    Real firmware cannot hit the collision — a panel has its own broker — so this is
    an emulator-only defect. The derivation is nonetheless shared byte-for-byte with
    the flat simulator, which publishes the same circuit ids for the same config: the
    firmware-upgrade rehearsal stops one and starts the other on one panel, and a
    circuit whose id changed at the swap strands its Home Assistant history.
    """
    return str(uuid.uuid5(_CIRCUIT_NAMESPACE, f"{panel_id}/{circuit_id}")).replace("-", "")


# The SPAN traits a hardware 3.0 panel numbers its devices by from release 202645,
# `{serial}-{hex16}-1-<trait>-<n>`, as every r202645 capture publishes them.
_CIRCUIT_TRAIT: Final = 16
_REMOTE_CT_TRAIT: Final = 42
_LUGS_TRAIT: Final = 21
# Before release 202645 a numbered device is `<kind>-<n>`, under no root.
_BEFORE_202645: Final = {_CIRCUIT_TRAIT: "circuit", _REMOTE_CT_TRAIT: "remote-ct"}
# The variant whose panels number their devices: hardware 3.0's.
_NUMBERING_VARIANT: Final = "span-alpha-test-b2"


def circuit_device_id(config: Mapping[str, object], circuit: Mapping[str, object]) -> str:
    """The device id the panel *config* describes publishes *circuit* under.

    A hardware 3.0 panel names a circuit by SPAN's number for it, ``<n>``, which it
    keeps while the id around it changes at release 202645: ``circuit-<n>``
    before it, ``{serial}-{hex16}-1-16-<n>`` from it, as its captures show. A
    firmware naming no release is current. Anything else keeps the hashed id
    (``stable_circuit_uuid``): a MAIN 32, whose ids no release changes, and a
    circuit, or a whole panel, a config records no number for, so a config written
    before numbers publishes as it did.
    """
    number = _number(circuit)
    if number is None or not _names_by_number(config):
        return stable_circuit_uuid(panel_device_id(config), str(circuit["id"]))
    return _numbered_id(config, _CIRCUIT_TRAIT, number)


def outside_meter_device_id(config: Mapping[str, object], meter: Mapping[str, object]) -> str:
    """The device id a meter outside the panel publishes under: a remote CT's,
    ``remote-ct-<n>`` and then ``{serial}-{hex16}-1-42-<n>``, as
    ``circuit_device_id`` names a circuit, and hashed from its ``id`` otherwise."""
    number = _number(meter)
    if number is None or not _names_by_number(config):
        return stable_circuit_uuid(panel_device_id(config), str(meter["id"]))
    return _numbered_id(config, _REMOTE_CT_TRAIT, number)


def lugs_device_ids(config: Mapping[str, object]) -> tuple[str, str]:
    """Upstream and downstream lugs device ids, in that order.

    ``{serial}-lugs-up`` and ``-dn``, except on a numbered hardware 3.0 panel from
    release 202645, whose lugs are numbered devices too: its upstream lugs are
    ``{serial}-{hex16}-1-21-2`` in every r202645 capture. No capture shows such a
    panel's downstream lugs, every one of them having no feedthrough, so
    ``-1-21-1`` is a guess.
    """
    serial = panel_device_id(config)
    if _names_by_number(config) and not predates(
        panel_firmware_version(config), SPAN_RELEASE_202645
    ):
        segment = device_id_hex(config)
        return (
            f"{serial}-{segment}-1-{_LUGS_TRAIT}-2",
            f"{serial}-{segment}-1-{_LUGS_TRAIT}-1",  # a guess: see above
        )
    return f"{serial}-lugs-up", f"{serial}-lugs-dn"


def device_id_hex(config: Mapping[str, object]) -> str:
    """The 16-hex segment the panel's numbered devices publish under from release
    202645: the one ``panel_config.device_id_hex`` records, or else one of the
    panel's own, derived from its serial so it holds from one start to the next."""
    panel = config.get("panel_config")
    recorded = panel.get("device_id_hex") if isinstance(panel, dict) else None
    if isinstance(recorded, str):
        return recorded
    return hashlib.sha256(panel_device_id(config).encode()).hexdigest()[:16]


def _names_by_number(config: Mapping[str, object]) -> bool:
    """Whether *config*'s panel names its devices by number: hardware 3.0's variant,
    with a number recorded for any of its circuits or meters outside it."""
    if panel_variant(config) != _NUMBERING_VARIANT:
        return False
    return any(
        isinstance(entry, dict) and _number(entry) is not None
        for section in ("circuits", "outside_meters")
        for entry in _entries(config.get(section))
    )


def _numbered_id(config: Mapping[str, object], trait: int, number: int) -> str:
    if predates(panel_firmware_version(config), SPAN_RELEASE_202645):
        return f"{_BEFORE_202645[trait]}-{number}"
    return f"{panel_device_id(config)}-{device_id_hex(config)}-1-{trait}-{number}"


def _number(entry: Mapping[str, object]) -> int | None:
    """An entry's ``circuit_number``, which validation has made a whole number."""
    number = entry.get("circuit_number")
    if isinstance(number, bool) or not isinstance(number, (int, float)):
        return None
    return int(number)


def _entries(value: object) -> list[object]:
    return value if isinstance(value, list) else []


def published_serial(serial: str) -> str:
    """The serial a panel whose config names *serial* runs under and publishes.

    A panel's serial is its root device id, so it is a Homie topic id itself. The
    ``sim-`` prefix lets the integration tell a simulated panel from a real one.
    """
    published = sanitize_homie_id(serial)
    return published if published.startswith("sim-") else f"sim-{published}"


def panel_device_id(config: Mapping[str, object]) -> str:
    """The panel's root device id, which is also the serial it publishes."""
    panel = config.get("panel_config")
    if not isinstance(panel, dict):
        raise ValueError("a panel's devices are named under its panel_config.serial_number")
    return sanitize_homie_id(str(panel["serial_number"]))


def bess_device_id(panel_id: str, bess: Mapping[str, object] | None) -> str:
    """`<panel>-<identifier>` for a BESS proxied by this panel."""
    return f"{panel_id}-{_der_identifier(bess, 'bess')}"


def mid_device_id(panel_id: str, bess: Mapping[str, object] | None) -> str:
    """`<bess-id>-mid`, the form used when the MID ships as part of the BESS.

    The enclosure model gives an *enclosure-integrated* MID the id
    `<enclosure-id>-mid` and makes it a direct child of the panel instead. That
    case is not reachable from here: the emitter's `mapping/mid.yaml` pins
    `parent_entity_class: bess`, so only the BESS-child form can be published.
    Correct for the hardware modelled today — an external upstream BESS — and the
    thing to revisit when panels with an incorporated BESS arrive.
    """
    return f"{bess_device_id(panel_id, bess)}-mid"


def pv_device_id(panel_id: str, pv: Mapping[str, object] | None, number: int = 1) -> str:
    """`<panel>-<identifier>` for PV proxied by this panel.

    The identifier defaults to `pv-<number>`: the first, or the *number*-th of a
    panel's inverters no circuit feeds, which have no circuit to tell them apart.
    """
    return f"{panel_id}-{_der_identifier(pv, f'pv-{number}')}"


_NOT_ID_CHARS = re.compile(r"[^a-z0-9]+")


def pv_inverter_device_id(panel_id: str, identifier: str | None, feed_circuit_id: str) -> str:
    """One inverter's device id on a panel publishing more than one.

    `<panel>-<serial or model>-<feeding circuit id>`, the form ``ebus-panel-sim``'s
    example gives a SPAN panel's inverters. Only the serial or model is slugged,
    lowercased with every run of other characters as one hyphen; the panel and
    circuit ids are device ids already. The circuit discriminates, because two
    inverters may share a model and neither may publish a serial. A panel with one
    inverter keeps `pv_device_id`.
    """
    slug = _NOT_ID_CHARS.sub("-", (identifier or "pv").lower()).strip("-") or "pv"
    return f"{panel_id}-{slug}-{feed_circuit_id}"


def evse_device_id(panel_id: str, evse: Mapping[str, object] | None, idx: int) -> str:
    """`<panel>-<identifier>` for the `idx`-th EVSE (1-based)."""
    explicit = sanitize_homie_id(_config_str(evse, "instance_id"))
    if explicit:
        return f"{panel_id}-{explicit}" if idx == 1 else f"{panel_id}-{explicit}-{idx}"
    serial = sanitize_homie_id(evse_serial_number(evse, panel_id, idx))
    return f"{panel_id}-{serial or f'evse-{idx}'}"


def evse_serial_number(evse: Mapping[str, object] | None, panel_id: str, idx: int) -> str:
    """The EVSE's own serial — and it must match what the flat simulator publishes.

    `<panel>-SIM-EVSE-<panel>` reads redundantly once ids take the
    `<proxier>-<identifier>` form, and a real Drive's serial would not embed the
    panel it is attached to. Both true, and both outranked by this: the frozen flat
    simulator publishes `evse/serial-number = SIM-EVSE-<panel-serial>`, and
    `info/serial-number` is the **only** identifier a consumer can use to recognise
    the same physical Drive on both sides of the firmware upgrade — the proxy model
    says so explicitly, because a proxied device id is not stable across the
    proxy-to-native transition.

    So the two simulators must agree on it or the migration harness is comparing two
    different chargers. Briefly changed to `SIM-EVSE-<idx>` for tidiness, which broke
    exactly that; this side is the one that conforms.

    **Lower-case since flat 1.0.16.** That release made the drive serial the flat
    simulator's Homie *node id*, which makes it a topic level rather than only a
    property value — and Homie 5 allows only `a`-`z`, `0`-`9` and `-` there. The
    previous `SIM-EVSE-…` was legal as a value and illegal as an id, so flat could not
    move to meet this side; this side moves. Nothing in the wire format changed here,
    only the case of a simulated serial.

    A *circuit* may carry its own `serial_number`, and that is the form to prefer: the
    positional fallback below derives `-<idx>` from circuit walk order, so reordering
    two drives in a config silently re-keys both of them. See `_evse_circuit_serial`.
    """
    configured = _config_str(evse, "serial_number")
    if configured is not None:
        return configured if idx == 1 else f"{configured}-{idx}"
    return f"sim-evse-{panel_id}" if idx == 1 else f"sim-evse-{panel_id}-{idx}"


def evse_circuit_serial(circuit: Mapping[str, object] | None) -> str | None:
    """A drive's own serial, read from the circuit it feeds.

    Identity belongs to the drive, not to its position in a list. The fallback in
    `evse_serial_number` appends `-<idx>` taken from the order circuits are walked, so
    swapping two `device_type: evse` circuits in a config re-keys both drives: Home
    Assistant builds new devices, the old ones strand with their history, and nothing
    errors. `schema-1`'s own keying function names inventing an ordinal as the thing
    to avoid, and that fallback invents one on the producer side.

    Setting this per circuit removes the ordinal from the answer entirely. It is not
    yet set in the shipped configs, because the flat simulator has no per-circuit
    serial and the two must still agree while the upgrade rehearsal exists. When flat
    retires, the shipped configs should adopt this and the positional fallback should
    go with it.
    """
    return _config_str(circuit, "serial_number")


def _der_identifier(cfg: Mapping[str, object] | None, default: str) -> str:
    """The DER's own identifier: its serial when known, else an explicit pin, as an id.

    Homie 5 allows only ``a``-``z``, ``0``-``9`` and ``-`` in an id, and a serial may
    hold others, so the id takes the SDK's form of it. The device's
    ``info/serial-number`` keeps the serial as it is written.

    Serial first, because that is what the spec's own example uses and what real
    firmware has to hand. `instance_id` remains honoured for a config that
    deliberately pins one, and is the *identifier*, not the whole device id — a
    config cannot opt out of the `<proxier>-<identifier>` shape, which is the
    shape being made faithful.
    """
    for key in ("serial_number", "instance_id"):
        value = sanitize_homie_id(_config_str(cfg, key))
        if value:
            return value
    return default


def _config_str(cfg: Mapping[str, object] | None, key: str) -> str | None:
    if not cfg:
        return None
    value = cfg.get(key)
    if value is None or value == "":
        return None
    return str(value)
