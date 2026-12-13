# SPAN PanelBench

A SPAN panel on an MQTT broker: a conformance-checked publisher of the **eBus v1.0 parent/child device tree**, for building and verifying consumers against.

PanelBench is the current SPAN emulator, and it is built on the eBus emitter package
([`ebus-panel-sim`](https://github.com/electrification-bus/distribution-enclosure-simulator)). The emitter supplies the wire profiles, device manifests and
publishing runtime; this repository supplies the SPAN overlay, the simulation engine, and the HTTP, TLS and mDNS surfaces a panel answers on.

People write software against this instead of against hardware. Being provably faithful is the product, not a nicety, and two checks enforce it: the vendored
eBus capability catalogs are byte-compared against the specification, and everything published on the wire is checked against those catalogs. See
[DEVELOPER.md](DEVELOPER.md#spec-conformance).

Includes a web dashboard for real-time configuration, grid simulation, Home Assistant history replay, and energy "what-if" modeling.

## Which emulator you want

|                                                                 | Schema                                                | Firmware emulated   |
| --------------------------------------------------------------- | ----------------------------------------------------- | ------------------- |
| **this repo, SpanPanel/panelbench**                             | parent/child device tree (`data-model-version` `1.x`) | `r202633` and later |
| [`SpanPanel/simulator`](https://github.com/SpanPanel/simulator) | flat single-device                                    | `r202603`–`r202627` |

Both ship the same certificate authority, so stopping one and starting the other rehearses a firmware upgrade on a single panel instead of reading as a panel
substitution. Cloning follows the same schema line: PanelBench reads a panel running `r202633` or later and does not clone earlier firmware, because the two
schemas are not convertible.

## Workflow

Click a simulator configuration to view it. Templates are read-only. A running simulator appears as a discovered panel in the SpanPanel integration.

1. **Examine templates** — Load and run a [template](#templates) to see how circuits, PV, battery, and EVSE are modeled: the
   [`_TANDEMS` ones](#tandem-and-quad-breakers) have modelled loads and show tandem and quad breakers, and the [reference panels](#templates) are each a real
   SPAN panel as it published itself. Pick one as a starting point for your own configuration.
2. **Clone** — The **Clone** button creates an editable copy from a template, or from a panel running `r202633+` firmware; cloning a panel preserves recorder
   history per circuit.
3. **Model** — The **Model** button on a running panel opens the what-if view; add battery, PV, or circuits and compare before/after. Edits mark equipment as
   **SYN (synthetic)**; click the badge to revert to **REC (recorded)**.
4. **Purge** — The **Purge** button removes recorder history written by the simulated panel's sensors if you added the simulated panel to Home Assistant's
   integration.

![Dashboard overview — grid offline with load shedding, live power chart, entity list with relay status](docs/images/dashboard1.png)

![PV editor — solar production curve with geographic modeling and historical weather degradation](docs/images/dashboard2.png)

![Battery editor — BESS charge and discharge profile](docs/images/dashboard_battery.png)

![Modeling view — Before/After energy comparison with BESS, dual charts with range zoom and circuit overlays](docs/images/modeling.png)

## Home Assistant App

PanelBench installs as a Home Assistant app from this repository. Images are published for `amd64` and `aarch64`, and the app is not distributed through HACS.
It requires the `span-panel` integration **v2.1.2 or later**, which reads the SPAN firmware release 202639 the two tracked templates publish. The
[reference panels](#templates), and `ref_MLO_48_TANDEMS.yaml`, which is built from one, need **v2.2.0 or later**; its tandem-quad is drawn and judged correctly
from **v2.3.0**. It needs Supervisor **2026.07.1 or later**, the first to know an app's own config folder. An older Supervisor cannot read the app,
so it drops out of the store, and an installed copy keeps running its earlier release but is offered no update until the Supervisor updates.

1. Go to **Settings > Apps** > **App Store** > three-dot menu > **Repositories**
2. Add `https://github.com/SpanPanel/panelbench`
3. Install **SPAN PanelBench** from the store
4. Start the App — the shipped templates are included
5. The `span-panel` integration discovers running panels automatically over mDNS, as it finds a real panel (see [Several panels at one address](#several-panels-at-one-address))
6. Open the web dashboard via **Open Web UI** to configure panels

The App runs the simulator in a container with its own Mosquitto broker. No real SPAN hardware is needed. Its configs, clones included, live in the app's own
config folder (`app_configs/<repository id>_panelbench` on the host, `/config` in the app), which is part of the app's backup. Uninstalling the app removes
it only if you choose to delete the app's data too. Each panel runs on its own pair of ports: a bootstrap
HTTP port (starting from `base_http_port`, default 8081) and a TLS port 1000 above it (9081), serving the same API. A panel keeps its ports across restarts,
recorded by serial in `.panel_ports.json` in the config folder, and moves only when something else holds them or `base_http_port` changes, which the log
reports. The dashboard shows both next to each running panel's serial number, and each panel's mDNS announcement publishes both, so a panel added from a
discovery notification needs neither.

The pair mirrors hardware, and the integration needs both: it fetches the panel's CA over the plaintext port — it has nothing to trust yet at that point — and
then refuses to pin it unless it validates the certificate served on the TLS port.

## Quick Start (macOS standalone)

```bash
# Prerequisites
brew install mosquitto uv

# Run
./scripts/run-local.sh

# Run with debug logging
./scripts/run-local.sh --debug

# Stop / Restart / Status
./scripts/run-local.sh --stop
./scripts/run-local.sh --restart
./scripts/run-local.sh --status
```

The script automatically creates a Python virtual environment, generates TLS certificates, starts Mosquitto (MQTTS on port 18883), and launches the simulator
with mDNS advertising on your LAN IP. No `sudo` required.

Open the dashboard at **[http://localhost:18080](http://localhost:18080)**.

### Several panels at one address

Home Assistant discovers a running panel over zeroconf with nothing to type in, provided HA and PanelBench sit on a network segment where mDNS reaches between
them. This holds for the Home Assistant App and for standalone mode alike. Each panel advertises itself separately, publishing its own serial number, HTTP port
and TLS port. Where mDNS does not reach — HA in a bridge-networked container, or a different subnet or VLAN — nothing is discovered and every panel is added by
hand with the steps below.

All the panels PanelBench runs share its address. The `span-panel` integration tells them apart by serial number from **v2.3.0**, so each one is discovered.
An earlier version's zeroconf handler stops as soon as the host address belongs to a config entry, so only the first panel at that address is discovered; add
the rest by hand using the port shown in the dashboard panel list:

1. In HA, go to **Settings > Devices & Services > Add Integration**
2. Search for **Span Panel** and enter the host IP and bootstrap HTTP port (e.g. `192.168.1.50` port `8082`)
3. Because the port is not 80, the integration asks which port the panel serves TLS on — that is the second number in the dashboard's port pair (`9082` for the
   panel above)

Each panel has a unique serial number, so there is no conflict between the auto-discovered panel and manually added ones.

## Rehearsing a SPAN firmware upgrade

A SPAN panel reads its firmware once, when it starts, and an over-the-air upgrade takes it offline and brings it back reporting the new release. PanelBench
rehearses an upgrade the same way: two configs for one panel, run one after the other. The upgrade rehearsed here is to SPAN release 202639. The tracked
templates name `spanos3/r202639/03` (see [Firmware Version](#firmware-version)) and so are panels after it, which is why the first config names an earlier
release.

A panel with a commissioned PV system has a circuit named "Commissioned PV System" before the upgrade. On a release before 202639 it is unlocked: its relay is
switchable and not always-on, and its priority is `OFF_GRID` and can be changed, so it sheds like any other circuit. The upgrade to release 202639 locks it.

1. **Before.** Clone your panel from the dashboard while it still runs a release before 202639, or clone one of the shipped templates. A clone keeps its
   source's `firmware_version`, so it publishes what that release publishes, and a panel clone's **Update eBus Energy** button, which refreshes its energy
   readings from the panel, never changes it. A clone of your panel already holds the "Commissioned PV System" circuit as the panel publishes it. A clone of a
   template holds it locked, as release 202639 publishes it, so take the clone back to the earlier release: set its `firmware_version` to a 202633 release, for
   example `spanos3/r202633/02`, and in the circuit's template remove `commissioned_system: pv` and set `relay_behavior: controllable` and `priority: OFF_GRID`.
2. **After.** Copy the first config's YAML to a second file in the same config directory, under a name that does not start with `ref_` (that prefix marks a
   read-only template), and change two things in the copy:
   - Set `firmware_version` to a 202639 release, for example `spanos3/r202639/03`.
   - Lock the "Commissioned PV System" circuit as release 202639 does: give its template `commissioned_system: pv`, `priority: NEVER` and
     `relay_behavior: non-controllable`. A circuit named "Commissioned Backup System" is locked the same way, with `commissioned_system: backup`. PanelBench
     refuses `commissioned_system` on a config naming an earlier release, so these keys belong only in this file.

   That is all for a panel with one inverter; [A second inverter](#a-second-inverter) adds to it. The serial number, circuits and tabs are what make the two
   configs one panel.

3. Start the first instance with `CONFIG_NAME=<before>.yaml ./scripts/run-local.sh` and add the panel to Home Assistant.
4. Stop the first instance and start the second: `./scripts/run-local.sh --stop` from another terminal (or Ctrl+C in the first), then
   `CONFIG_NAME=<after>.yaml ./scripts/run-local.sh`. `CONFIG_NAME=<after>.yaml ./scripts/run-local.sh --restart` does both at once. Home Assistant sees the
   same panel come back on the new release.

Run both from the same checkout with the same `HTTP_PORT`, `DASHBOARD_PORT` and `BROKER_PORT`; the defaults are fine. The second instance must answer where the
first did. The two must never run at once: both would claim the same ports and advertise the same serial number.

From release 202639 the second instance does what SPAN's public [CHANGELOG](https://github.com/spanio/SPAN-API-Client-Docs) lists for that release. It publishes
the battery's own power reading as positive while discharging, and leaves a SPAN Drive's user charge limit unpublished until one is set. It publishes the
"Commissioned PV System" circuit locked, with no relay command and a priority fixed at `NEVER`. `GET /api/v2/status` reports `hardwareVersion`: `1.2` or `2.0`
from the config's `hardware_version`, `1.2` when it sets none, and `UNKNOWN` for any other value. It publishes one solar device per inverter when the panel has
more than one, and a panel with one keeps its device id.

### A second inverter

Before release 202639 a panel publishes one solar device, so a clone holds one PV circuit and models any other inverter's circuit as a load. To rehearse the
upgrade of a panel with a second inverter, also make that circuit a commissioned inverter's, locked, in the second config.

The second inverter's circuit is a 240 V two-pole circuit, two tabs on opposite legs, as the "Commissioned PV System" circuit is: a grid-tied inverter in a US
panel, whether a string inverter or a set of microinverters, sits on a two-pole breaker. A clone of your panel already holds it, as a two-pole circuit modelled
as a load, so pick that circuit. A clone of a template has no second inverter, so add its circuit to both configs on two free spaces on opposite legs, one above
the other, with the same `id` and `tabs` in both, a two-pole `breaker_rating` such as `20`, and a load's template in the first config, such as `outlets`; take
the two spaces out of `unmapped_tabs`. Where a template has no two such spaces free, remove a two-pole circuit from both configs and use its spaces:
`ref_MAIN_32_TANDEMS` has only `17` free, so remove its `heat_pump_backup`, on `24` and `26`. PanelBench warns when a solar circuit sits on one tab. Then, in
the second config:

- Name the circuit as its inverter's, for example `Solar Inverter 2`, rather than leaving a load's name.
- Give it a commissioned PV template: copy the "Commissioned PV System" circuit's template as this config has it, locked, under a new name. Release 202639
  publishes each commissioned inverter fed by its own circuit and locks that circuit as it locks the "Commissioned PV System" one, so the copy keeps
  `commissioned_system: pv`, `priority: NEVER` and `relay_behavior: non-controllable`; the template, not the name, is what locks it. PanelBench warns when a
  solar circuit on a config naming release 202639 or later has no `commissioned_system: pv`. Set the copy's `energy_profile.nameplate_capacity_w` to the
  inverter's rating, its producer `power_range` to match, such as `[-7600.0, 0.0]`, and its `typical_power` to about 60% of the rating, negative, such as
  `-4560.0`, and point the circuit's `template` at the copy. Production follows the rating and the time of day, but `typical_power` seeds the energy total the
  inverter's circuit starts from, so a copy that keeps the original's would start with a total sized for the original inverter. The dashboard's nameplate field
  sets all three for you.
- Remove the circuit's own `overrides`. They were the load's: a `power_range` there would cap the inverter's production, and a `typical_power` would replace the
  template's.
- Give the circuit, under `circuits`, its own inverter's `vendor`, `model` and `serial_number`. It takes `pv.firmware_version` unless it sets its own
  `firmware_version`, which a config with no `pv` section needs.
- Where the config has a top-level `pv` section, as a clone of a template does, set `pv.feed` to the `id` of the original inverter's circuit. The section
  describes one inverter, the one whose circuit `pv.feed` names; with two PV circuits and no `pv.feed` it describes neither, and the original inverter would
  lose the identity the first config gave it. A clone of your panel names each inverter on its own circuit instead, and needs no `pv.feed`.

### Inverters no circuit feeds

An inverter can sit where no circuit of the panel feeds it, ahead of the panel beside a battery. From release 202639 the panel publishes each such inverter as
its own device, fed by no circuit. List them under the `pv` section's `inverters`, each with its own `vendor`, `product_name` and `nameplate_capacity_w`, and
optionally `serial_number`, `firmware_version`, `inverter_type` and `relative_position` (`UPSTREAM` unless it says otherwise):

```yaml
pv:
  enabled: true
  inverters:
    - vendor: SolarEdge
      product_name: SE7600H-US
      nameplate_capacity_w: 7600.0
    - vendor: SolarEdge
      product_name: SE7600H-US
      nameplate_capacity_w: 7600.0
```

They publish only while `enabled` is `true`, so `inverters` with no `enabled` beside it is refused rather than left silent, `enabled: false` keeps them off,
and an `enabled` that is not `true` or `false`, such as an empty one or a quoted `"false"`, is refused. The same holds for the one inverter the section's own
keys describe on a panel with no PV circuit, except that `enabled` may be left out there, and the keys then describe nothing, as they do once the panel's
only PV circuit is removed.
With `inverters` given, the section's own keys describe only an inverter a PV circuit feeds, so on a panel with none they are refused; `firmware_version` stays
every inverter's default. A panel with one such inverter and no PV circuit may still describe it in the section's own keys, as a clone of a panel before release
202639 does, and a config naming such a release takes one solar device at most. A clone writes whichever of the two describes the panel. The dashboard shows
them in a card of their own.

Each such inverter produces by its own rating, the panel's location and weather, as a PV circuit does. Its production joins `power-flows/pv` and the solar
the battery's dispatch sees, live and in the Model view, and leaves through `power-flows/grid`, but the upstream lugs never carry it: the inverter sits
ahead of them, so they read the panel's own circuits, as on the panel the `ref_MAIN_32_UPSTREAM_PV` template was captured from. The inverter itself
publishes only its identity and rating. Off grid its production is not yet curtailed to what the panel's load and the battery can take, as a hybrid
battery's array is not.

## Running with Docker (Linux only)

```bash
docker compose up --build
```

Container-based approaches on macOS do not work for mDNS advertisement. All macOS container runtimes use VM networking that prevents containers from obtaining
real LAN IPs. Use `run-local.sh` on macOS instead.

## Dashboard

The dashboard runs on port 18080 and provides full control over the simulated panel.

### Panel Management

- **Multi-panel** — load multiple YAML configs; click a row to select, start/stop/restart individual panels. Running panels appear as discovered devices in the
  SpanPanel integration.
- **Clone** — create an editable copy from a template, or from a panel running `r202633+` firmware (IP and passphrase, or broker credentials you already hold).
  PanelBench registers with a panel once, keeps the passphrase and credentials outside the config, and reuses them for every sync.
- **Model** — open the energy what-if view for a running panel.
- **Purge** — remove recorder history written by the simulated panel's sensors when the simulated panel was added to HA's integration.
- **File operations** — import/export YAML, save & reload
- **Config persistence** — the simulator remembers the last running config across restarts

Import also accepts a panel definition file (`panel-sim-definition/1`, as `panel-sim-capture` writes one). PanelBench builds a config from the panel's makeup
and gives every circuit a default behaviour, which you then tune as for a clone. **Export definition** writes a saved config the other way, as a panel
definition file holding the panel's makeup without PanelBench's behaviour settings. A definition's own `variant` outranks the one its panel's `hardware_version`
selects, so the config records it where the two differ, and a definition in a variant PanelBench does not publish is refused.

### Simulation Controls

- **Time-of-day slider** — scrub through the day to see solar curves, time-of-day profiles, and battery schedules respond
- **Speed acceleration** — 1x to 360x time acceleration
- **Grid online/offline** — toggle to test backup behavior and load shedding
- **Islandable toggle** — controls whether PV operates during grid outage
- **Battery link** — sets the health of the panel's link to its battery; Home Assistant's dominant power source control is honoured only while it is not OK
- **Live power chart** — real-time grid, solar, and battery power flows

### Recorder Replay

When connected to Home Assistant, the simulator replays recorded power data from the HA recorder for circuits with mapped entities. This grounds the simulation
in actual household usage patterns rather than synthetic profiles.

```bash
./scripts/run-local.sh --ha-url http://192.168.1.10:8123 --ha-token YOUR_TOKEN
```

Circuits with recorder data show a **REC** badge in the entity list. Clicking the badge toggles to **SYN** (synthetic) mode, where the simulator uses the
configured power profile instead of recorded data. Click again to switch back to recorder replay. This lets you compare how well a synthetic profile matches
your real usage, or override a specific circuit while keeping the rest on recorded data.

### Energy Modeling

The modeling view lets you answer "what if" questions about adding solar or battery storage to your panel. Start from a template or a clone of your own panel,
then add or modify PV and Battery entities to see the projected impact on your grid consumption over historical data. The model is offered for a panel with no
battery or one; for a panel with several, the modeling view says it is not offered.

**Typical workflow:**

1. Start from a template config, or clone your own panel, from the dashboard
2. Connect to HA so circuits replay actual recorded power data
3. Click **Model** on the running panel to enter the modeling view
4. The **Before** chart shows your site power as-is (loads minus any existing solar)
5. Add a Battery entity (or modify an existing one) — adjust capacity, charge/discharge schedule, and backup reserve
6. The **After** chart immediately updates to show grid power with the BESS applied, along with kWh savings
7. Add or resize a PV entity to see how additional solar offsets your consumption in the Before chart
8. Experiment with different battery sizes, charge modes, and PV nameplate ratings — charts auto-refresh on every save

**Modeling controls:**

- **Horizon selector** — last month, 3 months, 6 months, or 1 year
- **Range zoom** — drag the slider to zoom into any time window
- **Circuit overlays** — check individual circuits in the entity list to overlay their power traces on both charts
- **Toggleable legend** — show/hide Solar and Battery traces
- **Energy summary** — net kWh with import/export breakdown and savings percentage

### Entity Management

Add, edit, and delete circuits with specialized editors per type:

- **PV** — nameplate capacity, geographic sine-curve solar model, monthly weather degradation from Open-Meteo historical data
- **Battery** — nameplate capacity (kWh), backup reserve %, charge mode (Custom / Solar Generation / Solar Excess), discharge presets, 24-hour
  charge/discharge/idle schedule
- **EVSE** — charging schedule with presets (Peak Solar, Evening, Night) or custom start/duration, 24-hour visual timeline
- **Circuits** — typical power, 24-hour usage profile with presets, HVAC type selector with seasonal power modulation

The dashboard adds one PV circuit per panel and edits one battery. A panel with more than one inverter gives each inverter its own PV circuit in the config's
YAML, as [Rehearsing a SPAN firmware upgrade](#rehearsing-a-span-firmware-upgrade) shows, and a panel with several batteries lists them there, as
[Several batteries](#several-batteries) shows; the dashboard then shows how many the YAML lists and edits none of them. Recorder-sourced entities preserve
their original panel settings (priority, relay behavior) as read-only.

A PV inverter or SPAN Drive the dashboard adds sits on no breaker space: it is a what-if device, which the Model view models and the panel does not publish,
since a panel publishes only the circuits on its spaces. Give it spaces in the config's YAML to publish it.

### Relay Control and Load Shedding

- Click status dots to toggle circuit relays
- Changes from the dashboard or HA integration (via MQTT) are reflected in both directions
- Grid offline triggers load shedding by priority: `OFF_GRID` circuits shed immediately, `SOC_THRESHOLD` circuits shed when battery SOC drops below threshold,
  `NEVER` circuits stay on

### Theme

System, light, or dark theme via the header selector, with localStorage persistence.

## Panel Configuration

Each YAML file in the config directory defines one simulated panel.

### Minimal Example

```yaml
panel_config:
  serial_number: "SPAN-TEST-001"
  total_tabs: 8
  main_size: 100

circuit_templates:
  kitchen:
    energy_profile:
      mode: "consumer"
      power_range: [0.0, 1800.0]
      typical_power: 150.0
      power_variation: 0.3
    relay_behavior: "controllable"
    priority: "NEVER"
  pool_pump:
    energy_profile:
      mode: "consumer"
      power_range: [0.0, 1500.0]
      typical_power: 1200.0
      power_variation: 0.1
    relay_behavior: "controllable"
    priority: "OFF_GRID"
    # Commissioned to receive no backup power, so the shed priority is locked:
    # `load-shed/priority` publishes with no `$settable` and the panel accepts no
    # `/set` for it. A locked circuit *is* permanently `OFF_GRID`, so `priority` must
    # say so — any other value is rejected when the panel starts rather than silently
    # rewritten. Independent of `relay_behavior`, and not the same thing as
    # `priority: "NEVER"`, which is an ordinary settable value meaning "never shed".
    never_backup: true

circuits:
  - id: "kitchen_outlets"
    name: "Kitchen Outlets"
    template: "kitchen"
    tabs: [1, 3]
  - id: "pool_pump"
    name: "Pool Pump"
    template: "pool_pump"
    tabs: [5]

unmapped_tabs: [2, 4, 6, 7, 8]

simulation_params:
  update_interval: 5
```

`total_tabs` is the panel's highest space. A config that names its `model`, as a clone and a generated template do, has that model's spaces up to `total_tabs`, as the
SpanPanel integration expects them: a MAIN 16 numbers its spaces 9 to 24 and a MAIN 40 9 to 48, and an MLO 24, MAIN 32 or MLO 48 starts at 1. The dashboard
offers a new circuit only those spaces, a clone lists only them in `unmapped_tabs`, and a clone of a MAIN 16 or MAIN 40 takes 24 or 48 as its `total_tabs`. A
config with no `model`, such as the one above, or with a model PanelBench has no positions for, has spaces 1 to `total_tabs`.

### Config Selection

To start a specific config:

```bash
CONFIG_NAME=ref_MAIN_32.yaml ./scripts/run-local.sh
```

Without `CONFIG_NAME`, the simulator resumes the config it last ran, or starts with no panel running until you pick one in the dashboard.

### Templates

The shipped templates are read-only: the dashboard refuses to save or delete a file whose name starts with `ref_`, and a template runs or clones like
any other config. Clone one to get a copy you can edit.

Two are tracked in `configs/` and hand-written, with modelled loads. The rest are written at every start from the reference captures of real SPAN panels that
the emitter, `ebus-panel-sim`, ships, and every load in them is 0 W. An add-on install's copies of the tracked two are refreshed at every start. A `default_*.yaml`
an earlier release left in an install's config directory is no longer a template: it is editable, and is neither refreshed nor deleted.

An install that upgrades keeps those files. If its `.last_config` names `default_MAIN_16.yaml` or `default_MAIN_40.yaml`, it resumes that file, and the
integration's positions warning continues. A leftover `default_MAIN_32_TANDEMS.yaml` or `default_MLO_48_TANDEMS.yaml` keeps the serial its `ref_` twin has
(`sim-32t-tandems-001`, `sim-48t-tandems-001`), so running both starts one, and the other is refused with an `error` badge naming the serial. Delete the
leftover `default_*` files, or clone the `ref_` equivalent.

| File                           | Spaces | Source    | Description                                                                      |
| ------------------------------ | ------ | --------- | -------------------------------------------------------------------------------- |
| `ref_MAIN_32_TANDEMS.yaml`     | 1-32   | tracked   | MAIN 32 with solar, battery, 1 EVSE, 20-20 and 15-20 tandems and a 20-30 package |
| `ref_MLO_48_TANDEMS.yaml`      | 1-48   | tracked   | Main-lug-only on hardware 3.0, 1 EVSE, four tandems, a quad and a tandem-quad    |
| `ref_MAIN_32.yaml`             | 1-32   | generated | MAIN 32 with a battery                                                           |
| `ref_MAIN_32_CASCADE.yaml`     | 1-32   | generated | MAIN 32 fed by another panel, with a battery                                     |
| `ref_MAIN_32_UPSTREAM_PV.yaml` | 1-32   | generated | MAIN 32 with two inverters and a battery upstream of the panel                   |
| `ref_MAIN_16.yaml`             | 9-24   | generated | MAIN 16 with a meter outside the panel                                           |
| `ref_MAIN_16_BESS.yaml`        | 9-24   | generated | MAIN 16 with a hybrid battery and 1 EVSE                                         |
| `ref_MAIN_40.yaml`             | 9-48   | generated | MAIN 40 with 38 circuits and no battery                                          |
| `ref_MLO_24.yaml`              | 1-24   | generated | MLO 24, with no main breaker and a battery fed by a circuit                      |
| `ref_MLO_48.yaml`              | 1-48   | generated | MLO 48, with no main breaker and circuits sharing a meter and relay              |
| `ref_MLO_48_HYBRID.yaml`       | 1-48   | generated | MLO 48, with no main breaker, 1 EVSE and a hybrid battery                        |
| `ref_UNKNOWN_16.yaml`          | 1-16   | generated | 16-space panel that publishes no model, with 1 EVSE and a meter outside it       |

Each generated template is that panel as it published itself, with serials, ids and site details masked, on the firmware it reports as `firmware_version`:
`spanos3/r202645/02` for `ref_MAIN_32`, `ref_MAIN_32_CASCADE`, `ref_MAIN_16_BESS`, `ref_MAIN_40` and `ref_UNKNOWN_16`, `spanos3/r202645/01` for `ref_MLO_48`,
`spanos3/r202639/04` for `ref_MLO_48_HYBRID`, and `spanos3/r202639/03` for the rest. Where a panel was captured on both releases, the template is its later
capture. Read them with the `span-panel` integration v2.2.0 or later.

#### Tandem and quad breakers

SPAN publishes a multi-load breaker in one of two ways, by model ([SPAN-API-Client-Docs#21](https://github.com/spanio/SPAN-API-Client-Docs/issues/21)), and the
two `_TANDEMS` templates show one each:

- **MAIN 32** publishes each breaker space as one circuit with one rating, the first of the package's, so a 20-20 tandem and a 20-30 package both publish `20`,
  and a 15-20 tandem `15`. The space's one sensor reads both breakers together, and a two-pole circuit's `meter/current` is the average of its two legs. In
  `ref_MAIN_32_TANDEMS.yaml`, "Tandem 20-20" on space 31 and "Washer & Dryer 20-30" on spaces 18 and 20 are loaded past the 20 A they publish, and "Tandem
  15-20" on space 32 past its 15 A to 24 A, well under the 35 A its two breakers carry.
- **MAIN 16, MLO 24, MAIN 40 and MLO 48** publish one circuit per protected circuit, each with its own rating, and name each other in `meter/` and
  `switch/shared-with-device-ids`, which a circuit's `shared_with` sets. A single-pole circuit lists its own space and a two-pole circuit lists both.
  The circuits of one breaker share its one reading and relay: each publishes the breaker's reading, and a relay or priority set on one over MQTT reaches them
  all. In the dashboard a relay toggle, or an edit of the priority or relay behaviour, on one applies to every circuit on the breaker, and a config whose
  circuits on one breaker differ in priority, relay lock, never-backup or energy seed is refused, as the emitter refuses it. A clone gives each circuit the
  breaker's one energy register, the largest any of them publishes, since they read one meter a moment apart.
  `ref_MLO_48_TANDEMS.yaml` is the reference MLO 48 with synthetic names and loads. It keeps that panel's three tandems and adds a 15-20 tandem on space 37, a
  quad on 27 and 29, and a tandem-quad on 31 and 33.

The breaker shape follows `hardware_version`, unless the config declares a `variant`, which outranks it as an imported definition's does: at `3.0`, as
`ref_MLO_48_TANDEMS.yaml` has it, each protected circuit publishes separately, and at `1.2`, as `ref_MAIN_32_TANDEMS.yaml` has it, the panel publishes as a MAIN
32 does.

PanelBench accepts circuits sharing a space only as one breaker's circuits named to each other, on hardware that publishes them so. Two circuits listing one
space are otherwise refused, as are more than two on one space, and `shared_with` on a MAIN 32-style panel, which publishes no shared-with lists. A clone of a
panel writes each breaker's circuits naming all the others, even where the panel listed a sibling on one side only. A live panel declares no variant, so a clone
of one publishing those lists on hardware other than `3.0` would publish as a MAIN 32: the clone refuses it rather than guess, and warns of a sibling its tree
leaves out. Each circuit still publishes its own reading, where a panel publishes the breaker's one combined reading on every circuit sharing it.

### Firmware Version

`firmware_version` is the firmware string a panel reports over MQTT, its HTTP status endpoint and mDNS. It also decides which side of SPAN release 202639 the
panel emulates: the battery's power sign, whether a SPAN Drive's user charge limit is published before a user sets one, one solar device per inverter, the
status endpoint's hardware version, and commissioned-system circuits. From release 202645 a hardware 3.0 panel also publishes each circuit's
`connection/connection-point`, and one without a feedthrough publishes no downstream lugs ([A panel without a feedthrough](#a-panel-without-a-feedthrough)).

The two tracked templates name `spanos3/r202639/03`, as a SPAN panel on that release publishes it, and so are panels after the upgrade to release 202639;
each template of a real panel names the release it was captured on ([Templates](#templates)).
`ref_MAIN_32_TANDEMS.yaml`'s solar circuit is the locked "Commissioned PV System" circuit, and it reports hardware version `1.2`. Read it with the `span-panel`
integration v2.1.2 or later; v2.1.1 shows the battery's Meter Power with its sign flipped. `ref_MLO_48_TANDEMS.yaml` reports hardware version `3.0`, as the
reference MLO 48 does, and has no solar circuit; read it with v2.2.0 or later, and with v2.3.0 or later for its tandem-quad to be drawn and judged correctly.

To emulate the firmware before that upgrade, clone a template, since templates are read-only, and in the clone's YAML under `configs/` name a 202633 release and
remove `commissioned_system` from its solar template, which PanelBench refuses on an earlier release:

```yaml
firmware_version: spanos3/r202633/02
```

A config naming no firmware reports `sim/v<package version>`, which names no SPAN release, and publishes the conventions of the latest release, 202645. A
clone keeps its source panel's firmware.

### A panel without a feedthrough

`panel_config.feedthrough` says whether the panel has a feedthrough module (default `true`). From SPAN release 202645 a hardware 3.0 panel without one
publishes its upstream lugs alone, so with `feedthrough: false` such a panel, on that release or on a firmware naming none, publishes no downstream lugs. On
release 202639 it publishes both, as panels on that release do, and a MAIN 32 publishes both whatever its feedthrough, since no capture shows one leaving them
out. A clone of a panel that publishes its upstream lugs alone writes `feedthrough: false`, and a `lugs.downstream` section for lugs the panel does not
publish is refused.

```yaml
panel_config:
  feedthrough: false
```

### Device ids

A hardware 3.0 panel names each circuit by SPAN's number for it, `<n>`, which it keeps across releases while the id around it changes at release 202645, and
PanelBench publishes the same ids:

| Device | before release 202645 | from release 202645 |
|---|---|---|
| circuit | `circuit-<n>` | `{serial}-{hex16}-1-16-<n>` |
| remote CT (`outside_meters`) | `remote-ct-<n>` | `{serial}-{hex16}-1-42-<n>` |
| lugs | `{serial}-lugs-up`, `{serial}-lugs-dn` | `{serial}-{hex16}-1-21-2` upstream |

A circuit records its number as `circuit_number`, a remote CT its own, and the panel its 16-hex segment as `panel_config.device_id_hex`; the ids follow
`firmware_version`, a firmware naming no release taking the later shape. A template of a hardware 3.0 capture that keeps its panel's ids, and a clone of
such a panel, record them as the panel publishes them, and a circuit added in the dashboard takes the lowest number its panel's circuits leave. A MAIN 32
keeps its ids on every release, and a config that records no numbers publishes the ids it always has. No capture shows a hardware 3.0 panel's downstream lugs
from release 202645, so `{serial}-{hex16}-1-21-1` is a guess. Before release 202645 nothing scopes these ids to the panel, as a real panel's own broker needs
nothing to, so PanelBench refuses to start a panel whose device ids another panel it runs already publishes. The `span-panel` integration carries a panel's
entities across the change of ids from **v2.3.3**.

```yaml
panel_config:
  device_id_hex: d3c25547dc2d6690
circuits:
  - id: circuit_1
    circuit_number: 1
```

### A battery that takes its own solar

A hybrid battery's own inverter also takes PV, on its DC side, as a Powerwall 3's does. Set `bess.inverter_type: hybrid` and rate its array with
`bess.pv_array.nameplate_capacity_w`. The array produces by the panel's location and weather, as a PV circuit does, and its production joins
`power-flows/pv` and the solar the battery's dispatch sees, live and in the Model view; the emitter still dispatches the battery. Without a rating the
array produces nothing, as a clone writes it, since a panel does not publish one. Each of [several batteries](#several-batteries) takes its own
`inverter_type` and `pv_array`. A clone writes `inverter_type: hybrid` where the emitter's capture reads the panel's battery as hybrid: the panel publishes
`power-flows/pv`, and it has one battery and nothing else that could bring it solar. An imported definition keeps each battery's coupling. This `hybrid` is
the battery's; a PV template's `inverter_type: hybrid` is a grid-forming inverter, which keeps producing off-grid. Off grid the array is not yet curtailed
to what the panel's load and the battery can take, as PanelBench's PV circuits are not: only the emitter knows which circuits it sheds and how much the
battery can still charge, so its dispatch is where that belongs. A change to the battery that the running panel cannot take, making it hybrid or
ac-coupled, or enabling, disabling or replacing it, restarts the panel, since the emitter builds its battery at start.

```yaml
bess:
  enabled: true
  inverter_type: hybrid
  pv_array:
    nameplate_capacity_w: 7600
```

### Units behind a connection

A connection that stands for several physical units, such as a battery of several packs behind one set of lugs, publishes how many as its
`connection/count`. Set `count` on a circuit or on a set of lugs (`lugs.upstream`, `lugs.downstream`), or `unit_count` on a battery. A battery's
`unit_count` is published by the connection that publishes the battery: the upstream lugs for a battery placed `UPSTREAM`, the default, even one with a
`feed`, and otherwise the circuit its `feed` names. A `unit_count` on a battery no connection publishes, one placed `IN_PANEL` or `DOWNSTREAM` with no
`feed`, is refused, and so is one that differs from a `count` its connection states. Both are whole numbers, 0 or more. A circuit or set of lugs with neither
declares `connection/count` and leaves it unvalued, as real panels do where nothing was commissioned. A clone and an imported definition keep the counts the
panel publishes.

```yaml
lugs:
  upstream:
    count: 2
```

### Several batteries

`bess` may list several batteries, each with the keys a single battery's mapping takes. They are configured in the config's YAML: the dashboard edits one
battery, and on a list it shows how many there are and leaves them as they are. A clone of a panel publishing several batteries writes a list, and is
refused where the panel also publishes a MID, or a battery with no serial number.

- **Each battery needs its own `serial_number`**, which names its device id. Two batteries that would publish one id are refused, and an imported
  definition pairs each battery with its settings by serial.
- **Each battery needs a place of its own.** Two enabled batteries on one connection are refused: two placed `UPSTREAM`, even with a `feed`, two placed
  `DOWNSTREAM` with no `feed`, or two fed by one circuit.
- **No battery may form an island.** `ebus-panel-sim` 0.12.0 publishes a MID only beside a single battery, so with more than one enabled battery a config
  in which any battery forms an island is refused. Set `grid_forming: false` on each battery. A clone writes `grid_forming: false` for each battery its
  panel publishes no MID under.
- **The Before/After model is not offered** for a panel with several batteries.

A list holding one enabled battery publishes as that battery's mapping would, MID included. This panel has one battery upstream of it, of two packs, and
another in the panel, fed by a circuit:

```yaml
bess:
  - enabled: true
    serial_number: SIM-BESS-UP-001
    relative_position: UPSTREAM
    grid_forming: false
    unit_count: 2
  - enabled: true
    serial_number: SIM-BESS-IN-002
    relative_position: IN_PANEL
    feed: battery_circuit # the id of the circuit feeding it
    grid_forming: false
    nameplate_capacity_kwh: 10.0
```

## Environment Variables

All variables can also be passed as CLI arguments (`--help` for full list).

| Variable            | Default         | Description                               |
| ------------------- | --------------- | ----------------------------------------- |
| `CONFIG_DIR`        | `./configs`     | Directory containing panel YAML configs   |
| `CONFIG_NAME`       | last config run | Specific config file to load              |
| `TICK_INTERVAL`     | `1.0`           | Seconds between simulation ticks          |
| `LOG_LEVEL`         | `INFO`          | `DEBUG`, `INFO`, `WARNING`, `ERROR`       |
| `HTTP_PORT`         | `8081`          | Bootstrap HTTP server port (TLS on +1000) |
| `DASHBOARD_PORT`    | `18080`         | Dashboard web UI port                     |
| `BROKER_HOST`       | `localhost`     | MQTT broker hostname                      |
| `BROKER_PORT`       | `18883`         | MQTTS broker port, one broker per port    |
| `ADVERTISE_ADDRESS` | auto-detected   | IP to advertise via mDNS                  |

## Development

See [DEVELOPER.md](DEVELOPER.md) for setup, testing, pre-commit hooks, full config schema, HTTP/MQTT API reference, and simulation engine internals.
