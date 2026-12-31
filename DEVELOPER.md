# Developer Guide

## Prerequisites

- Python 3.14+ (`pyproject.toml` sets `requires-python = ">=3.14"`)
- [uv](https://docs.astral.sh/uv/) (`brew install uv` on macOS)

## Setup

```bash
# Clone and enter the repo
git clone https://github.com/SpanPanel/panelbench.git
cd panelbench

# Create venv and install all dependencies (runtime + dev)
# uv reads pyproject.toml and uv.lock, creates .venv/ automatically
uv sync --group dev

# Install pre-commit hooks
uv run pre-commit install
```

That's it. The `.venv/` directory is created in the project root and `uv.lock` pins exact versions for reproducible installs.

## Common Commands

```bash
# Run the simulator
uv run panelbench

# Run tests
uv run pytest

# Lint + format
uv run ruff check --fix src/ tests/
uv run ruff format src/ tests/

# Type check
uv run mypy --strict src/panelbench/

# Add a new dependency
uv add <package>          # runtime
uv add --group dev <pkg>  # dev only
```

## Pre-commit Hooks

Every commit is validated by:

| Hook                        | What it checks                                              |
| --------------------------- | ----------------------------------------------------------- |
| **ruff**                    | Lint rules (E, F, W, I, UP, B, SIM, TCH, RUF) with auto-fix |
| **ruff-format**             | Consistent formatting                                       |
| **mypy --strict**           | Full strict type checking across all source files           |
| **trailing-whitespace**     | No trailing whitespace                                      |
| **end-of-file-fixer**       | Files end with a newline                                    |
| **check-yaml**              | Valid YAML syntax                                           |
| **check-added-large-files** | Prevents accidental large file commits                      |

## Spec Conformance

### What this simulator is, and why conformance is the whole point

This simulator pretends to be a SPAN panel on an MQTT broker. It publishes a device tree in the Homie 5 format, following the eBus specification — an open,
vendor-neutral vocabulary for electrical devices maintained at [`electrification-bus/specification`](https://github.com/electrification-bus/specification).

People build software against this simulator instead of against real hardware. If we publish something subtly wrong, that error does not stay ours: a consumer
is written to cope with our mistake, and then breaks against a real panel that does it correctly. **A simulator that is wrong in a way nobody notices is worse
than no simulator.** So being provably faithful is not a nicety here — it is the product.

### Where the vocabulary comes from — and what we vendor

The specification defines **capabilities** (`meter`, `soc`, `breaker`, …), each with a **catalog**: a JSON file listing the properties that capability may
publish and, for each, its datatype, unit and format.

**We vendor that vocabulary — we do not depend on a package for it.** There is no published package to depend on: the specification is a git repository of
versioned documents and JSON, and it is not on PyPI. Copying is not a workaround here, it is the model upstream designed for. `conventions/spec-provenance.md`
calls the lockfile below "the eBus analogue of a dependency lockfile (`package-lock.json`, `Cargo.lock`)" and expects downstreams to copy specific artifacts at
specific versions rather than depend on "the spec" as a whole.

What is vendored, and from where:

| In the repo                                   | Vendored from                       | Pinned?                            | Provenance recorded in     |
| --------------------------------------------- | ----------------------------------- | ---------------------------------- | -------------------------- |
| `wire/catalogs/*.json` (15 files)             | the specification repo              | yes, byte-compared in CI           | `.ebus-spec.json`          |
| `wire/profiles/*.json`, `wire/mapping/*.yaml` | panel-sim, not the spec directly    | no, they are not spec artifacts    | `.ebus-spec.json` notes    |
| `ebus_emitter/` itself                        | the upstream `ebus-emitter` package | at a commit, but no longer tracked | `ebus_emitter/__init__.py` |

Each of those carries its own provenance note; read it before changing anything under that directory, because the rules differ (the catalogs are byte-compared
and must not be edited, while the emitter is a permanent fork where you fix bugs in place rather than porting from upstream).

The one thing we do **not** vendor is `ebus-sdk`, which is a normal pinned PyPI dependency (`pyproject.toml`). It supplies the Homie mechanics — `Device`,
`Node`, `Property` — while the vendored catalogs supply the vocabulary. Code from PyPI, data vendored.

`.ebus-spec.json` at the repo root is the lockfile: it records the specification commit the catalogs were copied from and the version of each artifact we
implement. `scripts/check-spec-provenance.py` verifies the copies are byte-identical at that commit and separately reports how far behind current the pins have
fallen.

**Never hand-edit a file under `catalogs/`.** They are byte-compared against the specification in CI, and an edit fails the build. That check is what makes the
copies trustworthy, so keeping them pristine matters more than the convenience of a local tweak. Any SPAN-specific difference belongs in the
`wire/profiles/span/` overlay, where it is visible as a deliberate divergence rather than hidden inside a mirror.

#### The part of the vocabulary that does not travel

Vendoring copies files, and some of what a publisher must know is not _in_ the files. One rule matters enough to name here, because it is the reason the
conformance checker exists.

The specification requires a publisher to substitute a real unit wherever a catalog carries an abstract token like `"unit": "energy"`. That requirement lives in
the specification's prose and in a constant inside the specification repo's own tooling — neither of which a downstream copies. The catalogs we vendor contain
the token but carry no machine-readable marker saying it is special: `"unit": "energy"` and `"unit": "V"` are the same shape.

So we hand-carry it, in exactly one place: `ABSTRACT_UNITS` in `src/panelbench/conformance/catalogs.py`. It is a single constant with a comment citing the
upstream source, both mechanisms that enforce the rule read from it, and a test fails on a re-vendor that introduces a unit it does not account for. If upstream
ever ships this as data, that constant should be deleted in favour of it.

Worth knowing when reading the code: this is deliberate, minimal duplication of upstream knowledge, not an oversight. It is the cost of vendoring, and it is
bounded to one line and one test rather than spread through the emitter.

### The two checks, and why one is not enough

| Check                              | Proves                                       |
| ---------------------------------- | -------------------------------------------- |
| `scripts/check-spec-provenance.py` | specification bytes → our vendored catalogs  |
| `scripts/check-conformance.py`     | vendored catalogs → what we actually publish |

Provenance proves we copied the right bytes. It cannot prove we _understood_ them, and that gap is real rather than theoretical.

A worked example, which is why this tooling exists at all. Four catalog properties carry `"unit": "energy"`. That is not a unit — it is a placeholder naming a
_dimension_, because a battery reports energy in kWh while a water heater reports it in Wh, and the catalog cannot pick one. The specification requires each
publisher to substitute a real unit. Our catalog copies of those four properties were byte-perfect and our lockfile was truthful, yet the code reading them
would have published the property **with no unit at all** — because the SDK's unit type cannot represent the placeholder, and our conversion quietly drops
anything it cannot represent. No exception, no warning, just an energy reading a consumer cannot interpret.

No amount of copy-checking finds that. Only looking at what actually went out on the wire does.

### How the conformance checker works

Every device publishes one retained MQTT message called `$description` — a JSON document listing its nodes and properties with their datatype, unit, format and
settability. That document is the device's own statement of what it publishes, so it is all the checker needs.

```text
$description documents  →  parse into a typed tree  →  compare against catalogs  →  report
```

The comparison is deliberately **not** a strict match, because the specification is deliberately permissive. A publisher may omit any property it does not
support, publish properties the spec has never heard of, and widen a datatype. The specification states one standing obligation: _be self-describing_ — declare
accurately what you publish. A checker that failed on every difference from the catalog would fail correct publishers and quickly stop being run.

So every published property is sorted into one of five buckets:

| Bucket         | Meaning                                                            | Fails the build? |
| -------------- | ------------------------------------------------------------------ | ---------------- |
| **match**      | in the catalog, and shaped the way the catalog describes           | no               |
| **divergence** | in the catalog, but we publish it differently — legal              | no               |
| **extension**  | not in any catalog; ours alone — legal                             | no               |
| **omission**   | in the catalog, we do not publish it — legal, publishing is opt-in | no               |
| **violation**  | breaks Homie 5, or one of eBus's few hard requirements             | **yes**          |

Only four things count as violations: an `enum` or `color` property with no format (Homie requires it), a unit placeholder reaching the wire, a placeholder-unit
property published with no unit, and a device named as a child that never published a description.

The other four buckets are the actually useful output. Together they are a **conformance profile** — a precise statement of what this simulator emits, which
parts are shared eBus vocabulary and which are SPAN's own. That is the contract someone writing a consumer codes against, and because it is derived from the
wire it cannot drift the way hand-written integration notes always do.

Current profile: 452 match, 4 divergence, 69 extension, 1327 omission, 0 violations. All four divergences are deliberate SPAN choices, such as `shed/policy`
being read-only because a real SPAN panel does not accept policy writes.

### Running it

```bash
# Verify the vendored catalogs against the specification at synced_commit,
# and report drift against the current spec (informational)
uv run scripts/check-spec-provenance.py

# Check a captured tree. Exit 0 means no violations.
uv run scripts/check-conformance.py --capture tests/conformance/fixtures/golden_tree.json

# Add --verbose to list omissions, or --json for the machine-readable profile
```

`tests/conformance/` runs both a captured tree and hand-built cases on every `pytest` run, so you do not need a broker to get the check. Recapture only when the
published surface changes on purpose:

```bash
# Start the simulator first, then:
mosquitto_sub -h localhost -p 18883 --cafile .local/certs/ca.crt \
  -u span -P sim-password -t 'ebus/5/+/$description' -v -W 5 \
  | uv run scripts/check-conformance.py --from-stdin \
  > tests/conformance/fixtures/golden_tree.json
uv run scripts/check-conformance.py \
  --capture tests/conformance/fixtures/golden_tree.json --json \
  > tests/conformance/fixtures/golden_report.json
```

`test_golden_report_is_unchanged` compares the full profile, so it fails on _any_ change to what we publish — including a perfectly legal one. That is intended:
a change to our published surface should always be a reviewed edit to the expected profile, never something that slips through because no rule happened to cover
it.

### The wire capture, and why it is a second fixture

`golden_tree.json` holds `$description` documents, because conformance is a question about what a device _declares_. That is not enough to exercise a
**consumer**: a parser fed only descriptions can be asked whether it understands the shape of a panel, never whether it builds the right snapshot from one —
which is the part that reaches a user. `golden_wire.json` holds the whole retained surface instead: descriptions, `$state`, and every property value, keyed the
way a consumer receives them.

```bash
# Recapture. No broker needed — the emitter is assembled with the MQTT client substituted.
uv run scripts/capture-wire.py
```

It goes through `start_clone`, the same assembly a real panel uses, with `publisher=` supplying a recorder in place of the aiomqtt client. Reassembling the
emitter inside the script would make it a second copy of that wiring, free to drift, and a capture taken through different wiring than a panel uses proves less
than it appears to.

**Its values are not reproducible and nothing asserts them.** The config carries `noise_factor` and the clock advances, so power and current differ every run.
`test_wire_capture.py` compares _shape_ — which devices, which topics — so a property added, removed or renamed fails it while a different wattage does not.
That is the opposite policy to `golden_report.json`, deliberately: a conformance profile must not drift silently, and a fixture full of noisy floats cannot be
held to byte equality without producing failures nobody can act on.

`span-panel-api-schema-1` vendors this capture and drives its parser end to end from it, which is the point of publishing it as an artifact rather than keeping
it internal.

### If you are changing the emitter

Read [`docs/spec-conformance-design.md`](docs/spec-conformance-design.md) before adding a capability to a profile or changing how properties reach the wire. Two
things will stop you early if you get the unit wrong: `profile_loader` refuses to load a profile that inherits a unit placeholder without substituting a real
unit, and the conformance checker rejects one that reaches the wire.

The `conformance` package deliberately imports nothing from the rest of this simulator and nothing MQTT-related — a test enforces it. That keeps it a general
eBus publisher checker rather than a SPAN-specific one, and it is why the rules describe _any_ publisher's output rather than just ours.

### Fidelity: the same panel through the reference emitter

Conformance asks whether what PanelBench publishes is legal, and the specification permits omission, so it cannot ask whether PanelBench publishes what a panel
does. `tests/fidelity/` asks that. Each cell hands one panel to the pinned `ebus-panel-sim` release, the reference, and to PanelBench, and compares what the two
publish:

| Cell         | Reference (`ebus-panel-sim`)                                   | PanelBench                                    |
| ------------ | -------------------------------------------------------------- | --------------------------------------------- |
| `example`    | the release's example definition and ticks                     | its import of that definition, run as a clone |
| `panelbench` | the release's capture reading PanelBench's published tree      | `configs/ref_MAIN_32_TANDEMS.yaml`            |
| `captured`   | the release's reading of a real panel's capture on SPAN 202639 | its import of that definition, run as a clone |

Every cell is at full structural parity and asserts it directly, and both producers must agree on what is settable. Identity values, device ids and the
properties both producers declare but neither values are held to baselines in `tests/fidelity/fixtures/`, so any movement fails. Devices are aligned by where
they hang rather than by name, because real firmware names a battery, MID or inverter after its own device id: a PV inverter, an in-panel battery or a SPAN
Drive by the circuit that feeds it, an upstream battery by the lugs it feeds, and a MID by its battery. The module docstring of
`tests/fidelity/test_upstream_parity.py` describes each cell and what it cannot see.

The reference data is the release's own. Its captures ship in its wheel and are read through `load_reference_capture`; its example, which does not, is
vendored byte-identical under `tests/fidelity/fixtures/upstream/` (see its `PROVENANCE.md`). No upstream code is copied: reading a definition or a capture
is the pinned package's public API. `test_vendored_example_matches_the_pinned_release` compares the vendored bytes with the release's tag in a local
checkout of the upstream repository, and skips without one:

```bash
EBUS_EMITTER_CHECKOUT=/path/to/distribution-enclosure-simulator uv run pytest tests/fidelity
```

When the pin moves, re-copy every vendored file from the new tag and re-review every fidelity baseline.

## Running Locally

There are three ways to run the simulator locally, depending on what you're testing:

### 1. Native (recommended for development)

Runs directly on the host with full mDNS visibility. Best for iterating on simulator code and testing integration discovery.

```bash
./scripts/run-local.sh
```

To connect to a Home Assistant instance for entity discovery and recorder statistics (needed for profile import, cost modeling, and the data acquisition layer),
pass your HA credentials:

```bash
./scripts/run-local.sh --ha-url http://192.168.1.10:8123 --ha-token YOUR_LONG_LIVED_TOKEN
```

Or via environment variables:

```bash
export HA_URL=http://192.168.1.10:8123
export HA_TOKEN=YOUR_LONG_LIVED_TOKEN
./scripts/run-local.sh
```

When running as an HA add-on, the Supervisor injects `SUPERVISOR_TOKEN` automatically and these are not needed. See `ha_api/client.py` for the dual-mode
detection logic.

### 2. Docker container

Builds and runs the same image that CI pushes to GHCR. `.dockerignore` keeps everything in `configs/` but the presets and the two tracked templates out of the
build, so a working checkout's generated `ref_` templates, clones, history databases, `configs/.secrets/` and `configs/rates/` stay out of the image, as they do
from CI's checkout, and it leaves local state and caches out of the context (`tests/test_dockerignore.py`). Useful for verifying the container works before pushing. mDNS auto-discovery won't work on macOS (VM
networking), but the integration can connect by manual configuration. On Linux, Docker with host networking works.

```bash
# Build (use aarch64 base on Apple Silicon, amd64 on Intel/Linux)
docker build -f panelbench/Dockerfile \
  --build-arg BUILD_FROM=ghcr.io/home-assistant/aarch64-base-python:3.14-alpine3.23 \
  -t panelbench:local .

# Run
mkdir -p .local/addon-test
cat > .local/addon-test/options.json <<'EOF'
{
  "tick_interval": 1.0,
  "log_level": "INFO",
  "dashboard_enabled": true,
  "base_http_port": 8081
}
EOF

# configs/ stands in for the app's own config folder. Where detection would name
# the container's address, give the host's: -e ADVERTISE_ADDRESS=192.168.1.50
docker run --rm \
  -p 18883:18883 -p 8081:8081 -p 9081:9081 -p 18080:18080 \
  -v $(pwd)/configs:/config \
  -v $(pwd)/.local/addon-test:/data \
  panelbench:local
```

### 3. HA add-on

Requires a Home Assistant instance running HA OS or a supervised install. Add the repo URL as a custom repository and install from the Add-on Store. This is the
only way to test the full add-on lifecycle.

## Multi-Panel Limitations

The simulator can load multiple configs. Each panel has its own ports, kept across restarts, but they all share the host IP, where a real SPAN panel has its
own. The `span-panel` integration's zeroconf discovery tells panels at one address apart by serial from v2.3.0; an earlier version discovers only the first.

For true multi-panel simulation, assign separate IPs to the host:

```bash
# macOS — add an alias IP
sudo ifconfig en0 alias 192.168.7.27 255.255.255.0

# Run one simulator per IP
ADVERTISE_ADDRESS=192.168.7.26 CONFIG_DIR=./configs/panel1 ./scripts/run-local.sh
ADVERTISE_ADDRESS=192.168.7.27 CONFIG_DIR=./configs/panel2 ./scripts/run-local.sh
```

---

## Full Config Schema

```yaml
panel_config:
  serial_number: str # Unique panel serial (e.g., "sim-example-001"), and its device id: published in lowercase, with sim- in front
  total_tabs: int # Highest breaker space (8, 16, 24, 32, 40, 48); a MAIN 16 clone has 24, a MAIN 40 clone 48
  main_size: int # Main breaker amps (100, 150, 200)
  latitude: float # Degrees north (default: 37.7)
  longitude: float # Degrees east (default: -122.4)
  time_zone: str # IANA timezone (default: resolved from lat/lon)
  soc_shed_threshold: float # SOC % for SOC_THRESHOLD shedding (default: 20)
  vendor_name: str # Published as info/vendor-name (default: Span); a clone keeps its panel's
  model: str # Published as info/model (default: the model total_tabs names); a clone keeps its panel's
  # The panel's network configuration, as a clone keeps it from its panel (default: links up). Its door
  # and cloud state are live state, always published as door CLOSED and cloud CONNECTED.
  wifi_link: bool # status/wifi
  ethernet_link: bool # status/ethernet
  wifi_ssid: str | null # status/wifi-ssid (default: sim-wifi while Wi-Fi is up); null publishes none
  unvalued: [str] # node/property paths the panel declares and leaves unvalued, as a clone reads them
  # Whether the panel has a feedthrough module (default: true). false publishes no downstream lugs under hardware 3.0
  # from release 202645 (hardware.publishes_downstream_lugs); a clone of a panel publishing its upstream lugs alone writes it
  feedthrough: bool
  # The 16 hex digits a hardware 3.0 panel's numbered devices publish under from release 202645, {serial}-{hex16}-1-16-<n>
  # (instance_ids); absent, one is derived from the serial
  device_id_hex: str
  registration_limit: # Absent, every registration succeeds
    per_minute: int # Registrations each client may make in a minute; past it, registration answers 429
    retry_after: bool # Whether the refusal carries Retry-After (default: true)

circuit_templates: # Reusable template definitions
  template_name:
    energy_profile:
      mode: str # "consumer" | "producer" | "bidirectional"
      power_range: [min, max] # Watts (negative = production)
      typical_power: float # Base power in watts
      power_variation: float # Fraction (0.1 = +/-10%)
      efficiency: float # 0.0-1.0 (optional, PV/battery)
      nameplate_capacity_w:
        float # The circuit's rating in watts, and its one source. A rating at the template's top level, in a
        # circuit's overrides or in the pv section is moved here. Where this one is stated and another disagrees,
        # a top-level or override copy is dropped with a warning (released templates left them stale beside a
        # dashboard edit), and a pv section rating is refused.
      initial_consumed_energy_wh: float # Seed consumed energy (from clone)
      initial_produced_energy_wh: float # Seed produced energy (from clone)
    relay_behavior: str # "controllable" | "non-controllable" | "always-on" (underscore spellings are read the same)
    priority: str # "NEVER" | "SOC_THRESHOLD" | "OFF_GRID"
    never_backup:
      bool # Commissioning lock: no backup power, so permanently OFF_GRID
      # and load-shed/priority publishes without $settable. Requires
      # priority: OFF_GRID; the emitter rejects any other pairing.
      # Independent of relay_behavior, and NOT priority == "NEVER",
      # which is an ordinary settable value meaning "never shed".
    commissioned_system:
      str # "pv" | "backup": the circuit a SPAN panel adds for a commissioned
      # system. Locked relay and priority permanently NEVER, neither settable, so it
      # requires priority: NEVER and relay_behavior: non-controllable, and a
      # firmware_version naming release 202639 or later, or none. A clone sets it.
    device_type: str # "circuit" | "evse" | "pv" (default: "circuit")
    breaker_rating:
      int | null # Amps (default: 20). null records a panel that publishes no rating, as a clone writes
      # it. The pinned emitter still requires one and publishes 20 for it until it accepts the absence.

    # Optional behavioral modules
    cycling_pattern: # On for the first part of each cycle of simulated time, counted from the epoch
      on_duration: int # Seconds on (explicit mode)
      off_duration: int # Seconds off (explicit mode)
      duty_cycle: float # 0.0-1.0 — fraction of cycle spent on (from HA stats)
      period: int # Total cycle length in seconds (default: 2700)
    hvac_type: str # "central_ac" | "heat_pump" | "heat_pump_aux"
    monthly_factors: # Month (1-12) -> multiplier (1.0 = peak month)
      1: 0.6 # Takes precedence over hvac_type seasonal model
      7: 1.0

    time_of_day_profile:
      enabled: bool
      peak_hours: [int] # Hours 0-23
      hour_factors: # Per-hour multiplier (0.0-1.0)
        0: 1.0
        6: 0.0
        18: 1.0
      hourly_multipliers: # Alternate per-hour override
        6: 0.1
        12: 1.0

    smart_behavior:
      responds_to_grid: bool
      max_power_reduction: float # 0.0-1.0

    battery_behavior:
      enabled: bool
      charge_mode: str # "custom" | "solar-gen" | "solar-excess"
      nameplate_capacity_kwh: float # Total battery capacity (default: 13.5)
      backup_reserve_pct: float # Normal discharge floor % (default: 20)
      charge_efficiency: float # 0.0-1.0 (default: 0.95)
      discharge_efficiency: float # 0.0-1.0 (default: 0.95)
      charge_power: float
      discharge_power: float
      idle_power: float
      max_charge_power: float # Used by solar-gen/solar-excess modes
      max_discharge_power: float
      charge_hours: [int]
      discharge_hours: [int]
      idle_hours: [int]

circuits:
  - id: str # Unique identifier
    name: str # Human-readable name
    template: str # References a circuit_templates key
    tabs: [int] # Tab positions ([1] = 120V, [1, 3] = 240V)
    # SPAN's number for the circuit on hardware 3.0, kept across releases: published as circuit-<n>, then
    # {serial}-{hex16}-1-16-<n> from release 202645; absent, the circuit keeps its hashed id
    circuit_number: int
    count: int # connection/count, the units behind the circuit: a whole number, 0 or more; else a battery's unit_count, else unvalued
    breaker_rating: int # Per-circuit override (optional)
    pcs_priority:
      int | null # Published as pcs/priority (default: the circuit's position). null records a panel that
      # publishes none, as on a commissioned PV circuit; a clone keeps its panel's.
    vendor: str # PV circuit: its inverter's vendor (the pv section's inverter: else pv.vendor)
    model: str # PV circuit: its inverter's model (the pv section's inverter: else pv.product_name)
    serial_number: str # PV circuit: its inverter's serial (the pv section's inverter: else pv.serial_number)
    # EVSE circuit: its drive's serial (else evse.serial_number or the panel serial, by position)
    firmware_version: str # PV circuit: its inverter's firmware (every inverter: else pv.firmware_version)
    # EVSE circuit: its drive's firmware (every drive: else evse.firmware_version)
    tags: [str] # Published as info/tags, as commissioned; a clone keeps its panel's
    locations: [str] # Published as info/locations, as commissioned
    shared_with:
      [str] # The other circuits on its tandem or quad, sharing its meter and relay, each naming all the others.
      # Only where the hardware publishes one circuit per protected circuit (hardware_version 3.0): there two
      # circuits may list one space only if they name each other, and no more than two may, while a MAIN
      # 32-style panel refuses the key.
    unvalued: [str] # node/property paths the circuit declares and leaves unvalued
    overrides: # Override any template field but its rating, which the loader moves into the template
      typical_power: 500.0

unmapped_tabs: [int] # Tab numbers with no circuit assigned

outside_meters: # A meter the panel reads that sits outside it, on no breaker space; one at most
  - id: str # Scopes its device id, as a circuit's id does
    unvalued: [str]
    circuit_number: int # SPAN's number for it as a remote CT: remote-ct-<n>, then {serial}-{hex16}-1-42-<n>

lugs: # Each set of lugs as commissioned, published in its connection node
  upstream: # downstream takes the same keys, and is refused for lugs the panel does not publish (panel_config.feedthrough)
    feeds_role: str # What the lugs feed where it is not a device of its own
    service_rating_a: int # The utility service rating at a service entrance
    overcurrent_protection_a: int
    count: int # connection/count, the units behind the lugs: a whole number, 0 or more; else a battery's unit_count, else unvalued
    unvalued: [str]

bess: # One battery's mapping, or a list of them for a panel with several (batteries.py); the dashboard edits a mapping only
  enabled: bool
  serial_number: str # Names its device id, <panel serial>-<serial>; with several batteries each needs its own
  instance_id: str # The id's identifier where no serial_number is set (default: bess)
  vendor: str # Default: Span
  product_name: str # Published as info/model (model: takes precedence)
  part_number: str
  firmware_version: str
  relative_position: str # "UPSTREAM" (default) | "IN_PANEL" | "DOWNSTREAM"
  feed: str # The id, under circuits, of the circuit feeding the battery; an UPSTREAM battery is named by the upstream lugs instead
  # The units behind the battery, published as the connection/count of the connection naming it
  # (spec_generator.battery_connection): the upstream lugs for UPSTREAM, else its feed circuit. Refused on a
  # battery no connection names, or where that connection states another count.
  unit_count: int
  # Whether it forms a premises-wiring island, which publishes a MID under it (default: panel_config.islandable,
  # else true). With more than one enabled battery none may: the emitter publishes a MID only beside a single battery.
  grid_forming: bool
  mid_product_name: str # The MID's identity; also mid_firmware_version, mid_hardware_version, mid_serial_number, mid_vendor
  inverter_type: str # "ac-coupled" (default) | "hybrid", whose inverter also takes pv_array
  pv_array:
    nameplate_capacity_w: float
  # Dispatch: nameplate_capacity_kwh (13.5), max_charge_w and max_discharge_w (3500), charge_efficiency and
  # discharge_efficiency (0.95), backup_reserve_pct (20), charge_mode ("self-consumption" | "custom" | "backup-only"),
  # charge_hours, discharge_hours, initial_soe_kwh, rate_label, active_days
  unvalued: [str] # also mid_unvalued, for its MID

pv: # One inverter's identity, and every inverter's default firmware
  enabled: bool # Publishes a PV device with no PV circuit, one upstream of the panel
  instance_id: str # The single PV device's id when no serial_number is set
  vendor: str # Default: Enphase
  product_name: str # Published as info/model
  serial_number: str
  firmware_version: str # Every inverter's default, as a firmware version is not identity
  inverter_type: str # "hybrid" | "ac-coupled"; else the PV circuit template's inverter_type
  relative_position: str # "IN_PANEL" (default with a PV circuit) | "UPSTREAM" (default without) | "DOWNSTREAM"
  nameplate_capacity_w:
    float # The rating of an inverter with no PV circuit. With one, the rating belongs to that circuit's
    # template, energy_profile.nameplate_capacity_w: the loader moves this value there, and refuses the
    # config if the two disagree.
  feed:
    str # The id, under circuits, of the PV circuit feeding the inverter this section describes.
    # Optional with one PV circuit; without it, several PV circuits each name their own inverter,
    # and a firmware_version before release 202639 is refused. A value naming no PV circuit is refused.
  inverters: [map] # One entry for each inverter no circuit feeds; see the README, "Inverters no circuit feeds"

simulation_params:
  update_interval: int # Seconds between snapshots (default: 5)
  time_acceleration: float # 1.0 = real-time, 2.0 = double speed
  noise_factor: float # Random noise fraction (0.02 = +/-2%)
  enable_realistic_behaviors: bool

firmware_version:
  str # Reported over MQTT, HTTP and mDNS (default: sim/v<package version>).
  # A SPAN string naming a release before 202639 keeps that release's BESS sign and EVSE limit.
  # The shipped configs name spanos3/r202639/03; to emulate r202633, name a 202633 string
  # and remove commissioned_system, which an earlier release refuses.

hardware_version:
  str # Published as info/hardware-version (default: 1.2). From release 202639
  # the status endpoint reports it as hardwareVersion if it is 1.2, 2.0 or the string the
  # reference panels publish, else UNKNOWN. It selects the emitter variant: 3.0 the one
  # publishing each of a tandem's or quad's circuits separately, any other string a MAIN 32's.

variant:
  str # span | span-alpha-test-b2: the variant, where it is not the one hardware_version selects.
  # It outranks hardware_version. A definition import records the one its definition declares
  # there; any other variant, such as the emitter's reference one, is refused.

# Clone provenance (written by the clone pipeline)
panel_source:
  origin_serial: str # Real panel's serial (immutable)
  host: str # IP or hostname of source panel
  last_synced: str # ISO 8601 timestamp
```

A panel with two or more PV circuits publishes one PV device per inverter, as SPAN firmware does from release 202639. Every PV device is named after its own
device id, as SPAN firmware names an inverter, so no name follows circuit order. A PV circuit's `vendor`, `model` and `serial_number` name its inverter. The
top-level `pv` section names one inverter where its circuit does not: the one whose circuit `pv.feed` names, else the only PV circuit's. It never follows list
order, because a real panel publishes the inverter its feeding circuit names, wherever that circuit sits; with several PV circuits and no `pv.feed` it names
none of them. A PV circuit's `firmware_version` is its inverter's firmware, and `pv.firmware_version` is every inverter's default, because a firmware version is
not identity. A panel whose `firmware_version` names an earlier release publishes a single PV device fed by the circuit `pv.feed` names, as that firmware did,
so such a config with several PV circuits and no `pv.feed` is refused. A panel with one PV circuit keeps the single PV device and id it has always published.

An EVSE circuit's `serial_number` and `firmware_version` are its SPAN Drive's, in the same way: the serial wins over one derived by position from
`evse.serial_number` or the panel serial, and `evse.firmware_version` is every drive's default firmware.

### Shed Priority

Circuit shed priority controls backup behavior when the grid disconnects, matching the Homie v2 schema (`shed-priority` property):

| Priority        | Behavior                                                |
| --------------- | ------------------------------------------------------- |
| `NEVER`         | Never shed — stays on as long as battery has power      |
| `OFF_GRID`      | Shed immediately when dominant power source leaves GRID |
| `SOC_THRESHOLD` | Shed when battery SOC drops below `soc_shed_threshold`  |

The `soc_shed_threshold` in `panel_config` (default 20%) sets the SOC percentage that triggers shedding for `SOC_THRESHOLD` circuits.

User relay overrides (from dashboard or MQTT) take precedence over shedding — if a user closes a shed relay, shedding will not reopen it.

---

## HTTP API

### Bootstrap Endpoints (eBus v2)

These endpoints match the real SPAN panel's API exactly.

| Method | Path                     | Description                                                                               |
| ------ | ------------------------ | ----------------------------------------------------------------------------------------- |
| `GET`  | `/api/v2/status`         | Panel identity (`serialNumber`, `firmwareVersion`; `hardwareVersion` from release 202639) |
| `POST` | `/api/v2/auth/register`  | Returns MQTT credentials and broker details; answers 429 past a `registration_limit`      |
| `GET`  | `/api/v2/certificate/ca` | Self-signed CA certificate (PEM)                                                          |
| `GET`  | `/api/v2/homie/schema`   | Homie v5 property schema                                                                  |

Query `/api/v2/status?serial=XXX` to target a specific panel when multiple are loaded.

### Admin Endpoints

| Method | Path            | Description                                   |
| ------ | --------------- | --------------------------------------------- |
| `POST` | `/admin/reload` | Hot-reload configs (add/remove/update panels) |
| `GET`  | `/admin/panels` | List all running panels                       |

```bash
# Reload after editing configs
curl -X POST http://192.168.7.26:8081/admin/reload

# List panels
curl http://192.168.7.26:8081/admin/panels
```

---

## MQTT Topics

The simulator publishes Homie v5 messages on the eBus topic namespace:

```text
ebus/5/{serial}/{node}/{property}
```

### Nodes

| Node              | Description                                                            |
| ----------------- | ---------------------------------------------------------------------- |
| `core`            | Panel state: door, relay, voltages, grid status, dominant power source |
| `upstream-lugs`   | Grid-facing: power, currents, energy                                   |
| `downstream-lugs` | Load-facing: feedthrough power, currents                               |
| `{circuit-uuid}`  | Per-circuit: relay, power, energy, shed-priority                       |
| `bess-0`          | Battery: SOC, grid-state, capacity                                     |
| `pv-0`            | Solar inverter: nameplate capacity                                     |
| `evse-0`          | EV charger: status, lock state, advertised current                     |
| `power-flows`     | Aggregated: PV, battery, grid, site power                              |

`{circuit-uuid}` is a UUID v5 over `{panel-serial}/{circuit-id}`. It is scoped to the panel because the shipped configs reuse circuit ids such as
`solar_inverter` across panel sizes, and two panels in one add-on publish to one broker. A hardware 3.0 panel whose config numbers its circuits
(`circuit_number`) names them instead as such a panel does: `circuit-<n>` before release 202645 and `{panel-serial}-{hex16}-1-16-<n>` from it (see the
README's Device ids). Before 202645 nothing scopes those ids to the panel, as a real panel's own broker needs nothing to, so PanelBench refuses to start a
panel whose device ids another running panel already publishes.

### Settable Properties

Control circuits by publishing to `/set` topics:

```bash
# Open a circuit relay
mosquitto_pub -t "ebus/5/SPAN-TEST-001/{uuid}/relay/set" -m "OPEN"

# Change shed priority
mosquitto_pub -t "ebus/5/SPAN-TEST-001/{uuid}/shed-priority/set" -m "OFF_GRID"

# Change dominant power source (triggers load shedding)
mosquitto_pub -t "ebus/5/SPAN-TEST-001/core/dominant-power-source/set" -m "BATTERY"
```

Relay and priority changes made via MQTT are reflected in the dashboard in real time.

---

## Panel Cloning

The simulator can clone a real SPAN panel's configuration over its eBus. Cloning is initiated from the dashboard's Clone panel form. The simulator authenticates
with the target panel, scrapes its MQTT topics, translates the eBus description into a simulator YAML config, and hot-reloads.

### What gets cloned

- Panel identity (`sim-{serial}-clone`), vendor name, main breaker rating, and the panel size its model names
- The panel's time zone, line voltages, off-grid SOC shed threshold, model, and its network links and SSID (or its absence),
  but not its door or cloud state, which are live state the clone simulates as it does power
- The panel's firmware version, so the clone publishes as that SPAN release does
- The panel's hardware version
- All circuits: name, tab position, breaker rating (or its absence), relay behavior, priority, PCS priority
- Each circuit's and set of lugs' `connection/count`, where the panel values it, as `count`
- Commissioned PV and battery system circuits, recognised by both locks and the inverter or battery they feed, as `commissioned_system`
- Energy profile mode inferred from device feeds (PV -> producer, BESS -> bidirectional, EVSE -> bidirectional)
- Energy accumulators seeded from the panel's imported/exported energy values, which the clone's registers carry on from
- Each battery, as one mapping or, for several, a list: behavior with sensible schedule defaults; its vendor, model, part number, serial and firmware
  version; its charge and discharge limits from its `info/nominal-power`, else 5 kW per 13.5 kWh; and its MID's own identity, or `grid_forming: false` where
  the panel publishes no MID under it. A panel publishing several batteries is refused where it also publishes a MID, or a battery with no serial number
- PV nameplate capacity and production profile, and each inverter's vendor, model, serial and firmware version on the circuit that feeds it
- EVSE night-charging time-of-day profile, and each SPAN Drive's serial and firmware version on the circuit that feeds it
- The source panel's host in `panel_source`, for on-demand refresh

PanelBench registers with a source panel once, as `panelbench-clone-<serial>`, and reuses the broker credentials that returns for every later clone, sync and
restore, registering again only if the panel's broker refuses them. Broker credentials you already hold can be given in the clone form instead, and nothing is
registered. The passphrase and broker credentials are kept outside every config, keyed by the panel's serial, in `<config dir>/.secrets/panel_sources.json` (or
`SECRETS_DIR`; the add-on uses `/data/secrets`), readable only by its owner. A config written before this that carries a `panel_source.passphrase` gives it up
to that store on the next scan of the config directory, and is never written with it again.

### Usage profile import

When connected to Home Assistant, the simulator can derive per-circuit usage profiles from the HA recorder's long-term statistics. This replaces the clone's
point-in-time power readings with patterns grounded in actual household behavior:

- **typical_power** -- mean of hourly means over 30 days
- **power_variation** -- coefficient of variation (stddev/mean)
- **hour_factors** -- 24-hour shape normalized to peak = 1.0
- **duty_cycle** -- mean/max ratio (skipped if >= 0.8)
- **monthly_factors** -- 12-month seasonality (requires 3+ months of data)

The cloned config is a faithful starting point. Behavioral tuning (profiles, cycling patterns, smart behavior) can be adjusted via the dashboard after cloning.

---

## Simulation Engine Internals

### Power Calculation (per tick)

1. Apply relay and priority overrides (immediate effect)
2. Check relay state (open = 0W)
3. Apply base power from `typical_power` with `power_variation` randomness
4. Producers: geographic sine-curve solar model with weather degradation
5. Consumers: modulate by time-of-day profile / hour factors (if configured)
6. HVAC seasonal modulation (latitude-aware temperature model scales power by season)
7. Apply cycling pattern on/off state (if configured)
8. Apply battery charge/discharge schedule or solar charge mode (if configured)
9. Apply smart grid response (if configured)
10. Add noise (`noise_factor`)
11. Apply load shedding overlays (if grid offline with battery)

### Site Power vs Grid Power

The engine separates two distinct power measurements:

- **Site power** = net demand at the panel lugs (loads - solar), independent of any upstream BESS. This is what the SPAN panel's feedthrough CTs measure.
- **Grid power** = what the utility meter sees (loads - solar +/- battery). When a BESS is present upstream, battery discharge offsets grid import and battery
  charge increases it.

See [SPAN API Client Docs](https://github.com/spanio/SPAN-API-Client-Docs) for the panel's physical topology.

### Solar

PV circuits use a geographic sine-based model:

- Sunrise/sunset computed from latitude, longitude, and date
- Solar elevation angle determines instantaneous production factor
- Daily weather degradation from Open-Meteo historical cloud cover data
- Falls back to deterministic seed-based weather when no API data available

An inverter no circuit feeds has no circuit whose power carries its production. The engine produces it with the same model
(`RealisticBehaviorEngine.solar_output_w`), by the rating its device publishes (`spec_generator.unfed_inverter_ratings`), and the runtime hands it to the
emitter in `TickInputs.pv`, keyed by the inverter's device id. The emitter adds it to `power-flows/pv`, its dispatch's solar and the grid, and leaves the
lugs, the circuits and `site` as they are. An inverter a circuit feeds is never named there, since its circuit's power is its production. The Model view
books it the same way in both passes, as it does a hybrid battery's array.

### HVAC Seasonal Modulation

Circuits with `hvac_type` set automatically adjust power draw by season using a latitude-aware sinusoidal temperature model:

| HVAC Type       | Summer                  | Winter                            | Why                          |
| --------------- | ----------------------- | --------------------------------- | ---------------------------- |
| `central_ac`    | Full compressor (~100%) | Blower fan only (~15%)            | Gas furnace handles heating  |
| `heat_pump`     | Full compressor (~100%) | COP reduces draw (~45%)           | Heat pump efficiency in cold |
| `heat_pump_aux` | Full compressor (~100%) | Aux strips exceed cooling (~140%) | Resistive backup below ~35F  |

### Battery (BSEE)

The Battery Storage Energy Equipment tracks real state-of-energy by integrating power over time:

- **Charging**: `SOE += power * dt * charge_efficiency`
- **Discharging**: `SOE -= power * dt / discharge_efficiency`
- **Backup reserve**: Normal discharge stops at `backup_reserve_pct` (default 20%); only grid-disconnect emergencies drain to the 5% hard floor
- **Charge modes**: Custom (hour-based schedule), Solar Generation (tracks PV curve), Solar Excess (surplus after loads)
- **A hybrid battery's own array**: `bess.inverter_type: hybrid` (default `ac-coupled`), with `bess.pv_array.nameplate_capacity_w`, gives the battery's
  inverter an array, each battery its own. The engine produces it with the PV circuits' solar model (`RealisticBehaviorEngine.solar_output_w`), and the
  runtime hands it to the emitter in `TickInputs.bess_pv`, keyed by the battery's device id, which the emitter adds to `power-flows/pv`, its dispatch's
  solar and the grid. The Model view books it the same way. A clone takes the coupling from the emitter's own reading of the tree
  (`clone._hybrid_batteries`); an import keeps its definition's.

### Energy Accumulation

Energy integrates over time in watt-hours:

```text
delta_energy = power_watts * delta_seconds / 3600
```

Consumed and produced energy are tracked separately per circuit.

### Diffing

Only changed property values are republished each tick. Unchanged values are not retransmitted.

---

## Home Assistant Add-on (App)

### Directory naming matters

The `panelbench/` directory **must** match the `slug` field in `config.yaml`. The HA Supervisor uses the directory name to identify the add-on — renaming it
will break discovery. If you need to change the slug, update both the directory name and the `slug` field together.

### Build pipeline

The GitHub Actions workflow (`.github/workflows/build-addon.yaml`) builds the Docker image from the **repo root** as the build context (not from the add-on
subdirectory). This is necessary because the Dockerfile needs access to `pyproject.toml`, `src/`, and `mosquitto/` which live at the repo root.

The HA Supervisor would normally build from the add-on subdirectory, which can't reach parent files — that's why we use the `image:` field to pull pre-built
images instead.

The workflow:

- Triggers on pushes to `main` that touch source, config, or workflow files
- Builds per-architecture images (amd64, aarch64) using the appropriate HA base image
- Pushes to `ghcr.io/SpanPanel/panelbench/{arch}:{version}`

## TLS Certificates

Certificates are generated automatically on first run and cached in the cert directory. The server certificate SAN includes:

- `panelbench` (hostname)
- `localhost`
- `127.0.0.1`
- The `ADVERTISE_ADDRESS` IP (if set)

If the host IP changes, certificates are automatically regenerated on the next startup. Delete `.local/certs/` to force regeneration.

## Directory Layout

```text
simulator/
  repository.yaml            # HA app repository metadata (current YAML format)
  repository.json            # Legacy HA add-on repository metadata (JSON compatibility file)
  configs/                   # Panel YAML configurations
  panelbench/      # HA add-on (dir name must match slug)
    config.yaml              # Add-on metadata, image ref, options schema
    build.yaml               # Per-architecture base images
    Dockerfile               # Used by CI (build context is repo root)
    run.sh                   # Container entry point
    DOCS.md                  # User-facing add-on documentation
    translations/en.yaml     # Option labels for HA UI
  .github/workflows/
    build-addon.yaml         # CI: build and push images to GHCR
  docs/images/               # Screenshots
  scripts/
    run-local.sh            # macOS native (recommended)
    entrypoint.sh           # Docker entrypoint (Linux)
  src/panelbench/
    __main__.py             # CLI and entry point
    app.py                  # Multi-panel orchestrator
    panel.py                # Single panel lifecycle
    engine.py               # Power/energy simulation
    circuit.py              # Per-circuit state and snapshot
    clock.py                # Simulation clock with acceleration
    bsee.py                 # Battery storage equipment (BESS/GFE)
    hvac.py                 # Seasonal HVAC power modulation
    solar.py                # Geographic sine-curve solar model
    weather.py              # Open-Meteo historical weather
    publisher.py            # Homie MQTT publisher (with diffing)
    bootstrap.py            # HTTP API server
    panel_ports.py          # Each panel's ports, kept across restarts
    discovery.py            # mDNS advertisement
    certs.py                # TLS certificate generation
    models.py               # Snapshot dataclasses
    config_types.py         # YAML schema TypedDicts
    recorder.py             # HA recorder data source and replay
    ha_api/                 # Home Assistant API client (dual-mode)
      client.py             # REST API client (Supervisor or local)
      entity_discovery.py   # SPAN device -> circuit entity mapping
      profile_builder.py    # Recorder stats -> usage profiles
    dashboard/              # Web dashboard (port 18080)
      routes.py             # HTMX route handlers
      config_store.py       # In-memory config state
      presets.py             # Profile and schedule presets
      defaults.py           # Entity type defaults
      solar.py              # Solar curve computation
      templates/            # Jinja2 templates
      static/               # CSS, JS (htmx, Chart.js, noUiSlider)
  .local/                   # Runtime state (gitignored)
    certs/                  # Generated TLS certificates
    mosquitto/              # Mosquitto config and passwd
    pids/                   # Process ID files
```
