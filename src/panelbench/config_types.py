"""Configuration TypedDicts for the simulation engine.

These types define the shape of YAML configuration files used to configure
simulated panels: circuit templates, energy profiles, battery behavior,
tab synchronization, and global simulation parameters.
"""

from __future__ import annotations

from typing import Any, Literal, NotRequired, TypedDict

Enablement = Literal["UNSPECIFIED", "UNCONFIGURED", "DISABLED", "ENABLED"]
"""Whether a commissioned import limit is in force, as the ``pcs`` catalog spells it."""

BackedUp = Literal["BACKED_UP", "NOT_BACKED_UP", "UNKNOWN"]
"""Whether a path is on the backup side of a microgrid interconnect, as the
``connection`` catalog spells it."""


class PanelSource(TypedDict, total=False):
    """Source panel provenance for clone configs.

    What it takes to reach the panel, its passphrase and broker credentials, is kept
    in the ``PanelSecretsStore`` under ``origin_serial``, never here.
    """

    origin_serial: str  # real panel's serial (immutable provenance)
    host: str  # IP or hostname of the source panel
    last_synced: str  # ISO 8601 timestamp of last sync


class SiteConfigYAML(TypedDict, total=False):
    """The site as recorded when the panel was commissioned.

    Published in the panel's ``info`` where its variant declares the property, beside
    ``panel_config``'s ``latitude`` and ``longitude``. A clone keeps its panel's.
    """

    name: str
    address_lines: str
    locality: str
    region: str
    country_code: str
    utility_meter_serial_number: str


class RegistrationLimitYAML(TypedDict):
    """How often each client may register with the panel: ``registration_limit``."""

    per_minute: int
    retry_after: NotRequired[bool]  # whether a refusal says when to retry; default true


class PanelConfig(TypedDict):
    """Panel configuration."""

    serial_number: str
    total_tabs: int
    # Main breaker size in Amps; null for a panel with no main breaker, which then
    # publishes no `breaker` node.
    main_size: int | None
    latitude: NotRequired[float]  # degrees north, default 37.7
    longitude: NotRequired[float]  # degrees east, default -122.4
    soc_shed_threshold: NotRequired[float]  # SOC % below which SOC_THRESHOLD circuits are shed
    postal_code: NotRequired[str]  # ZIP / postal code, default "94103"
    time_zone: NotRequired[str]  # IANA timezone, default "America/Los_Angeles"
    history_db: NotRequired[str]  # path to companion SQLite history file (overrides convention)
    display_name: NotRequired[str]  # Panel display name (defaults to "Span Panel")
    service_voltage_v: NotRequired[float]  # service voltage (default 240.0)
    line_voltage_v: NotRequired[float]  # per-leg voltage (default 120.0)
    islandable: NotRequired[bool]  # Explicit override for whether the panel can island.
    # Whether the panel has a feedthrough module (default true). From SPAN release 202645 a
    # hardware 3.0 panel without one publishes no downstream lugs
    # (`hardware.publishes_downstream_lugs`); a clone of such a panel writes false.
    feedthrough: NotRequired[bool]
    # The 16 hex digits a hardware 3.0 panel's numbered devices are published under
    # from release 202645, `{serial}-{hex16}-1-16-<n>` (`device_numbers`).
    device_id_hex: NotRequired[str]
    vendor_name: NotRequired[str]  # info/vendor-name (default "Span"); a clone keeps its panel's
    model: NotRequired[str]  # info/model (default: from total_tabs); a clone keeps its panel's
    # The panel's network configuration, as a clone reads it from its panel. Defaults:
    # both links up, and DEFAULT_WIFI_SSID while Wi-Fi is up. A null wifi_ssid is a
    # panel that publishes none, as one on Ethernet does.
    wifi_link: NotRequired[bool]
    ethernet_link: NotRequired[bool]
    wifi_ssid: NotRequired[str | None]
    site: NotRequired[SiteConfigYAML]
    # Commissioned import limits, published as the panel's `pcs` state. Absent, an
    # enablement is unpublished; the off-grid limit's value is required while ENABLED.
    off_grid_import_limit_enablement: NotRequired[Enablement]
    off_grid_import_limit_a: NotRequired[float]
    operator_import_limit_enablement: NotRequired[Enablement]
    # `node/property` paths the panel declares and leaves unvalued, as a clone reads
    # them from its panel. Every device section takes the same list.
    unvalued: NotRequired[list[str]]
    # Absent, every registration succeeds.
    registration_limit: NotRequired[RegistrationLimitYAML]


class CyclingPattern(TypedDict, total=False):
    """Cycling behavior configuration.

    Supports two modes:
      - Explicit: ``on_duration`` / ``off_duration`` (seconds)
      - Statistical: ``duty_cycle`` (0.0-1.0, mean/max ratio from HA stats)

    When ``duty_cycle`` is set it takes precedence; the engine derives
    on/off durations from it and an optional ``period`` (default 2700 s).
    """

    on_duration: int  # Seconds
    off_duration: int  # Seconds
    duty_cycle: float  # 0.0-1.0 — fraction of cycle spent on (from HA mean/max)
    period: int  # Total cycle length in seconds (default 2700 = 45 min)


class TimeOfDayProfile(TypedDict, total=False):
    """Time-based behavior configuration."""

    enabled: bool
    peak_hours: list[int]  # Hours of day for peak activity
    hour_factors: dict[int, float]  # Hour-specific production factors
    hourly_multipliers: dict[int, float]  # Per-hour multipliers (profile editor)
    production_hours: list[int]  # Hours when solar should produce
    night_hours: list[int]  # Hours when solar should not produce
    peak_factor: float  # Peak production factor
    active_days: list[int]  # Days of week active (0=Mon..6=Sun); empty = all


class SmartBehavior(TypedDict, total=False):
    """Smart load behavior configuration."""

    responds_to_grid: bool
    max_power_reduction: float  # 0.0 to 1.0


class EnergyProfile(TypedDict):
    """Energy profile defining production/consumption behavior."""

    mode: str  # "consumer", "producer", "bidirectional"
    power_range: list[float]  # [min, max] in Watts (negative for production)
    typical_power: float  # Watts (negative for production)
    power_variation: float  # 0.0 to 1.0 (percentage)


class EnergyProfileExtended(EnergyProfile, total=False):
    """Extended energy profile with optional features."""

    efficiency: float  # Energy conversion efficiency (0.0 to 1.0)
    nameplate_capacity_w: float  # PV nameplate rating in watts (positive)
    # The wire is enclosure-framed, these fields are device-framed, so the two
    # cross over: a circuit's consumption is what the enclosure exported to it.
    initial_consumed_energy_wh: float  # seed from real panel's exported-energy
    initial_produced_energy_wh: float  # seed from real panel's imported-energy


class CircuitTemplate(TypedDict):
    """Circuit template configuration."""

    energy_profile: EnergyProfileExtended
    relay_behavior: str  # "controllable", "non-controllable", "always-on"
    priority: str  # "MUST_HAVE", "NON_ESSENTIAL"


class PVArrayYAML(TypedDict):
    """The PV array a hybrid battery's own inverter takes, on its DC side."""

    nameplate_capacity_w: float  # the array's rating; it produces by the panel's sun


class BESSConfigYAML(TypedDict, total=False):
    """One battery in the simulator YAML: the ``bess`` section, or an entry of it where
    it lists a panel's several batteries (``batteries``)."""

    enabled: bool
    vendor: str
    instance_id: str
    product_name: str
    model: str
    part_number: str  # The SKU, published as ``info/part-number``.
    # Whether this battery forms a premises-wiring island. The spec makes the MID
    # child mandatory for one that does, and its absence the signal for one that does
    # not, so this is what decides whether a MID is published.
    grid_forming: bool
    # Identity for the MID this BESS brings with it, when known. Distinct from the
    # battery's own values: they are separate devices in v1.0, each with its own
    # row in a consumer's device registry.
    mid_product_name: str
    mid_firmware_version: str
    mid_hardware_version: str
    mid_serial_number: str  # the MID's own serial, as a clone reads it; else `<serial>-mid`
    mid_vendor: str  # the MID's own vendor, as a clone reads it; else the battery's
    serial_number: str
    firmware_version: str
    relative_position: Literal["UPSTREAM", "DOWNSTREAM", "IN_PANEL"]
    feed: str  # the `id` of the circuit feeding a battery in the panel
    # How many physical units stand behind the battery, published as the
    # `connection/count` of the connection that names it (`battery_connection`).
    unit_count: int
    # Whether the battery's own inverter also takes PV (default ac-coupled); a hybrid's
    # array, if rated, produces into power-flows/pv as the emitter's `bess_pv`.
    inverter_type: Literal["ac-coupled", "hybrid"]
    pv_array: PVArrayYAML
    nameplate_capacity_kwh: float
    max_charge_w: float
    max_discharge_w: float
    charge_efficiency: float
    discharge_efficiency: float
    backup_reserve_pct: float
    charge_mode: Literal["self-consumption", "custom", "backup-only"]
    charge_hours: list[int]
    discharge_hours: list[int]
    initial_soe_kwh: float
    rate_label: str  # When charge_mode=="custom": pinned utility-rate label.
    active_days: list[int]  # Days of week active (0=Mon..6=Sun); empty = all.
    unvalued: list[str]  # what the battery declares and leaves unvalued
    mid_unvalued: list[str]  # what its MID declares and leaves unvalued


class PVInverterYAML(TypedDict, total=False):
    """One inverter's identity and rating, as the ``pv`` section and its ``inverters`` give it."""

    vendor: str
    instance_id: str
    product_name: str
    serial_number: str
    nameplate_capacity_w: float
    inverter_type: Literal["hybrid", "ac_coupled", "ac-coupled"]
    firmware_version: str
    relative_position: Literal["UPSTREAM", "DOWNSTREAM", "IN_PANEL"]


class PVConfigYAML(PVInverterYAML, total=False):
    """Top-level PV configuration in the simulator YAML.

    The simulator's PV physics live in the per-circuit producer templates;
    this section carries device-identity metadata used to publish the PV
    DeviceInstance and to decide whether the panel can island.

    The section's own keys describe one inverter: the one a PV circuit feeds
    (``pv_section.bound_pv_circuit_id``), or, on a panel with no PV circuit, the
    one inverter no circuit feeds. ``inverters`` lists the inverters no circuit
    feeds instead, each its own device; given, it lists every one of them
    (``pv_section.unfed_inverters``).
    """

    enabled: bool
    # The `id` of the PV circuit feeding the inverter this section describes: see
    # `spec_generator.pv_section_circuit`.
    feed: str
    inverters: list[PVInverterYAML]


class EVSEConfigYAML(TypedDict, total=False):
    """Top-level EVSE (EV-charger) configuration in the simulator YAML."""

    enabled: bool
    instance_id: str
    vendor: str
    product: str
    part_number: str
    serial_number: str
    firmware_version: str
    max_current_a: float
    feed: str


class LugsConfigYAML(TypedDict, total=False):
    """One set of lugs as commissioned, published in its ``connection`` node."""

    feeds_role: str  # what the lugs feed where it is not a device of its own
    backed_up: BackedUp
    service_rating_a: int  # the utility service rating at a service entrance
    overcurrent_protection_a: int
    count: int  # connection/count: the units behind the lugs, such as a battery's
    unvalued: list[str]


class LugsSectionYAML(TypedDict, total=False):
    """The panel's two sets of lugs, by direction."""

    upstream: LugsConfigYAML
    downstream: LugsConfigYAML


class OutsideMeterYAML(TypedDict):
    """A meter the panel reads that sits outside it, on no breaker space.

    It meters the service conductor, as the emitter models such a meter, and
    publishes as a circuit device with a meter alone, named after its device id as
    the panel names it. ``id`` scopes that device id as a circuit's ``id`` does.
    """

    id: str
    unvalued: NotRequired[list[str]]
    # SPAN's number for the meter, as a remote CT: `remote-ct-<n>`, or `…-1-42-<n>`
    # from release 202645 (`device_numbers`).
    circuit_number: NotRequired[int]


class BrokerConfigYAML(TypedDict, total=False):
    """Optional ``broker:`` section in the simulator YAML.

    When present, these values take precedence over CLI/env-supplied
    broker connection parameters; this lets a clone configure its own
    target broker independently of the simulator-app defaults.
    """

    host: str
    port: int
    username: str | None
    password: str | None
    ca_cert_path: str | None


class CircuitTemplateExtended(CircuitTemplate, total=False):
    """Extended circuit template with optional behaviors."""

    cycling_pattern: CyclingPattern
    time_of_day_profile: TimeOfDayProfile
    smart_behavior: SmartBehavior
    device_type: str  # Explicit override: "circuit", "evse", "pv"
    # Grid-forming or grid-following. Its own key: `priority` is a shedding answer,
    # and the two used to share one field.
    inverter_type: str
    hvac_type: str  # "central_ac", "heat_pump", "heat_pump_aux"
    monthly_factors: dict[int, float]  # month (1-12) -> multiplier (1.0 = peak month)
    # Breaker rating in Amps. None records a panel that publishes none, as a clone
    # writes it; absent, 20.
    breaker_rating: int | None
    breaker_rating_a: float  # Legacy alias for breaker_rating, used by older clones.
    recorder_entity: str  # HA entity ID for recorder replay (e.g. "sensor.span_panel_..._power")
    user_modified: bool  # True when user has edited profile → use synthetic instead of replay
    # Installer commissioning lock: this circuit receives no backup power, so it is
    # permanently `OFF_GRID` and `load-shed/priority` publishes without `$settable`.
    # Independent of `relay_behavior`'s lock and of `priority`'s value — `NEVER` is an
    # ordinary settable value meaning "never shed", not this. The emitter rejects the
    # pair when `priority` is anything but `OFF_GRID`.
    never_backup: bool
    # The circuit a SPAN panel adds for a commissioned PV or battery system:
    # its relay is locked and `load-shed/priority` is permanently NEVER, neither
    # settable. A different lock from `never_backup`, which is permanently OFF_GRID on
    # an otherwise controllable relay; validation refuses a template claiming both.
    commissioned_system: Literal["pv", "backup"]


class CircuitDefinition(TypedDict):
    """Individual circuit definition."""

    id: str
    name: str
    template: str
    tabs: list[int]


class CircuitDefinitionExtended(CircuitDefinition, total=False):
    """Extended circuit definition with overrides."""

    overrides: dict[str, Any]
    breaker_rating: int  # Per-circuit breaker rating in Amps (overrides template)
    recorder_entity: str  # HA entity for recorder replay (also merged onto resolved template)
    # SPAN's number for the circuit, kept across releases while the id around it
    # changes: `circuit-<n>`, then `{serial}-{hex16}-1-16-<n>` (`device_numbers`).
    circuit_number: int
    # The identity of the device this circuit feeds: a DER's identity belongs to the
    # circuit, not to its position in a list (see `instance_ids.evse_circuit_serial`).
    # Read for a PV circuit's inverter, where the top-level `pv` section is the
    # default; `serial_number` is also read for an EVSE circuit's drive.
    serial_number: str
    model: str
    vendor: str
    # Not identity, so the `pv` or `evse` section's is every inverter's or drive's
    # default, not only the first's.
    firmware_version: str
    # pcs/priority. Absent, the circuit's position; None, a panel that publishes none
    # for it, as a clone writes it.
    pcs_priority: int | None
    # The circuit as commissioned, published where the variant declares the property.
    tags: list[str]  # info/tags: the loads it serves
    locations: list[str]  # info/locations: where in the home
    dedicated: bool  # info/dedicated: commissioned as serving a single load
    nominal_voltage: float  # info/nominal-voltage
    protection_functions: str  # breaker/protection-functions
    feeds_role: str  # connection/feeds-role: what it feeds where that is no device
    backed_up: BackedUp  # connection/backed-up
    count: int  # connection/count: the units behind it, such as a battery's
    # The `id`s of the circuits sharing its meter and relay, as circuits sharing one
    # breaker space do.
    shared_with: list[str]
    unvalued: list[str]
    # The SPAN Drive it feeds, as commissioned: its maximum charge current, the
    # user's limit where one is set, and what the drive leaves unvalued.
    max_current_a: float
    user_max_charge_current_a: int
    device_unvalued: list[str]


class TabSynchronization(TypedDict):
    """Tab synchronization configuration."""

    tabs: list[int]
    behavior: str  # e.g., "240v_split_phase", "generator_paralleled"
    power_split: str  # "equal", "primary_secondary", "custom_ratio"
    energy_sync: bool
    template: str  # Template name to apply to synchronized group


class SimulationParams(TypedDict, total=False):
    """Global simulation parameters."""

    update_interval: int  # Seconds
    time_acceleration: float  # Multiplier for time progression
    noise_factor: float  # Random noise percentage
    enable_realistic_behaviors: bool
    simulation_start_time: str  # ISO format datetime string (e.g., "2024-06-15T12:00:00")
    use_simulation_time: bool  # Whether to use simulation time vs system time


class SimulationConfig(TypedDict):
    """Complete simulation configuration."""

    panel_config: PanelConfig
    circuit_templates: dict[str, CircuitTemplateExtended]
    circuits: list[CircuitDefinitionExtended]
    unmapped_tabs: list[int]
    simulation_params: SimulationParams
    unmapped_tab_templates: NotRequired[dict[str, CircuitTemplateExtended]]
    tab_synchronizations: NotRequired[list[TabSynchronization]]
    panel_source: NotRequired[PanelSource]
    # One battery's mapping, or a list of them; read through `batteries`.
    bess: NotRequired[BESSConfigYAML | list[BESSConfigYAML] | None]
    pv: NotRequired[PVConfigYAML | None]
    evse: NotRequired[EVSEConfigYAML | None]
    broker: NotRequired[BrokerConfigYAML | None]
    lugs: NotRequired[LugsSectionYAML]
    outside_meters: NotRequired[list[OutsideMeterYAML]]
    # Identity metadata that surfaces in the panel DeviceInstance.
    firmware_version: NotRequired[str]
    hardware_version: NotRequired[str]
    # The emitter variant the panel publishes, where it is not the one hardware_version
    # selects: a definition import records the one its definition declares.
    variant: NotRequired[str]
