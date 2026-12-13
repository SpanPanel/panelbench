# SPAN PanelBench

Simulates a SPAN electrical panel within Home Assistant for development,
testing, and energy modeling. The simulator publishes Homie v5 MQTT
topics, serves an eBus bootstrap API, and advertises via mDNS — exactly
like real hardware. No real SPAN panel is needed.

The simulator automatically connects to this HA instance for recorder
data and entity discovery — no manual URL or token configuration needed.

## Getting started

This app needs Supervisor 2026.07.1 or later, which knows the app's
own config folder. An older Supervisor cannot read this release: the
app drops out of the store, and an installed copy keeps running its
earlier release but is offered no update until the Supervisor updates.

1. Add `https://github.com/SpanPanel/panelbench` as a third-party app repository in Home Assistant if you have not already
2. Install and start this app
3. The `span-panel` integration discovers simulated panels
   automatically over mDNS, as it finds a real panel — each running
   panel appears as a separate discoverable device in HA. Every panel
   is discovered from integration v2.3.0; an earlier version discovers
   only the first, and the rest are added by hand with the ports the
   dashboard shows. Each panel keeps its ports across restarts.
4. Open the web dashboard via the **Open Web UI** button to configure
   panels, manage entities, clone a real panel, and run energy
   modeling

The shipped templates are read-only `ref_` configurations: two
hand-written ones with modelled loads, and one for each of several real
SPAN panels as they published themselves. You can also clone your real
SPAN panel's configuration directly from the dashboard.

## Dashboard

### Panel management

- **Multi-panel** — load multiple YAML configs, start/stop/restart
  individual panels
- **File operations** — import/export YAML, clone configs, save & reload
- **Panel cloning** — clone a real SPAN panel's configuration from
  the dashboard (enter the panel IP and passphrase, or broker
  credentials you already hold); the passphrase and credentials are
  kept in the add-on's private storage, never in the config
- **Config persistence** — the simulator remembers the last running
  config across restarts

### Simulation controls

- **Time-of-day slider** — scrub through the day to see solar curves,
  time-of-day profiles, and battery schedules respond
- **Speed acceleration** — 1x to 360x time acceleration
- **Grid online/offline** — toggle to test backup behavior and load
  shedding
- **Islandable toggle** — controls whether PV operates during grid
  outage
- **Live power chart** — real-time grid, solar, and battery power flows

### Recorder replay

The simulator automatically replays recorded power data from this HA
instance's recorder for circuits with mapped entities. This grounds the
simulation in actual household usage patterns rather than synthetic
profiles.

Circuits with recorder data show a **REC** badge in the entity list.
Clicking the badge toggles to **SYN** (synthetic) mode, where the
simulator uses the configured power profile instead of recorded data.
Click again to switch back to recorder replay. This lets you compare
how well a synthetic profile matches your real usage, or override a
specific circuit while keeping the rest on recorded data.

### Energy modeling

The modeling view lets you answer "what if" questions about adding solar
or battery storage to your panel. Clone your real panel, then add or
modify PV and Battery entities to see the projected impact on your grid
consumption over historical data. The model is offered for a panel with
no battery or one, and not for a panel with several.

**Typical workflow:**

1. Clone your real SPAN panel from the dashboard
2. Circuits automatically replay actual recorded power data
3. Click **Model** on the running panel to enter the modeling view
4. The **Before** chart shows your site power as-is (loads minus any
   existing solar)
5. Add a Battery entity (or modify an existing one) — adjust capacity,
   charge/discharge schedule, and backup reserve
6. The **After** chart immediately updates to show grid power with the
   BESS applied, along with kWh savings
7. Add or resize a PV entity to see how additional solar offsets your
   consumption in the Before chart
8. Experiment with different battery sizes, charge modes, and PV
   nameplate ratings — charts auto-refresh on every save

**Modeling controls:**

- **Horizon selector** — last month, 3 months, 6 months, or 1 year
- **Range zoom** — drag the slider to zoom into any time window
- **Circuit overlays** — check individual circuits in the entity list
  to overlay their power traces on both charts
- **Toggleable legend** — show/hide Solar and Battery traces
- **Energy summary** — net kWh with import/export breakdown and savings
  percentage

### Entity management

Add, edit, and delete circuits with specialized editors per type:

- **PV** — nameplate capacity, geographic sine-curve solar model,
  monthly weather degradation from Open-Meteo historical data
- **Battery** — nameplate capacity (kWh), backup reserve %, charge mode
  (Custom / Solar Generation / Solar Excess), discharge presets,
  24-hour charge/discharge/idle schedule
- **EVSE** — charging schedule with presets (Peak Solar, Evening, Night)
  or custom start/duration, 24-hour visual timeline
- **Circuits** — typical power, 24-hour usage profile with presets,
  HVAC type selector with seasonal power modulation

The dashboard adds one PV circuit per panel and edits one battery. A
panel with several inverters or several batteries lists them in its
config's YAML; for several batteries the dashboard shows how many and
edits none of them. Recorder-sourced entities preserve their original
panel settings (priority, relay behavior) as read-only.

### Relay control and load shedding

- Click status dots to toggle circuit relays
- Changes from the dashboard or HA integration (via MQTT) are reflected
  in both directions
- Grid offline triggers load shedding by priority:
  `OFF_GRID` circuits shed immediately, `SOC_THRESHOLD` circuits shed
  when battery SOC drops below threshold, `NEVER` circuits stay on

### Theme

System, light, or dark theme via the header selector.

## Configuration options

| Option | Default | Description |
| ------ | ------- | ----------- |
| `tick_interval` | `1.0` | Seconds between simulation updates |
| `log_level` | `INFO` | Logging verbosity |
| `dashboard_enabled` | `true` | Enable the web dashboard |
| `base_http_port` | `8081` | Base port for per-panel HTTP servers. A panel gets the lowest free port from here, and keeps it across restarts. Changing this moves every panel to a port from the new base as it next starts, and the log names each move. Each panel also serves the same API over TLS 1000 ports above its HTTP one |

## Firmware version

The two tracked templates report `spanos3/r202639/03`. Each template
from a real panel reports the firmware it was captured on: release
202645 for `ref_MAIN_32`, `ref_MAIN_32_CASCADE`, `ref_MAIN_16_BESS`,
`ref_MAIN_40`, `ref_MLO_48` and `ref_UNKNOWN_16`, and 202639 for the
rest. On `ref_MAIN_32_TANDEMS` the battery's
power reading is positive while discharging, the solar circuit is the
locked "Commissioned PV System" circuit, and the status endpoint
reports hardware version `1.2`. Read it with the SpanPanel/span
integration **v2.1.2 or later**. `ref_MLO_48_TANDEMS` reports hardware version `3.0`,
as the reference MLO 48 it is built from does; read it, and the `ref_`
templates, with **v2.2.0 or later**. Its tandem-quad is drawn and
judged correctly from **v2.3.0**. A hardware 3.0 panel publishes the
device ids a real one does, which change at SPAN release 202645; the
integration carries its entities across that change from **v2.3.3**.

To emulate a panel before the upgrade to release 202639, clone a
config from the dashboard, then in the clone's YAML name a 202633
release and remove `commissioned_system: pv` from its solar template,
which PanelBench refuses on an earlier release:

```yaml
firmware_version: spanos3/r202633/02
```

## Custom configs

Configs live in this app's own config folder. Home Assistant keeps it
in its app configs folder as `app_configs/<repository id>_panelbench`,
which apps such as Samba share and SSH can reach, and mounts it at
`/config` inside the app. Place simulation config YAML files there and
they appear in the dashboard. The config controls panel size, circuit
names, solar/battery presence, and load profiles. Or simply clone your
real panel from the dashboard — no manual config needed.

The folder is part of this app's backup. Uninstalling the app removes
it only if you choose to delete the app's data as well; back the app
up first if you want its configs kept either way.

Earlier releases kept configs in Home Assistant's config folder, in
`panelbench/`. On its first start, while its own folder holds no
configs of yours, the app copies that folder's files across, except
the shipped `ref_` templates, and logs each one. It does this once,
and leaves the old folder as it was for you to remove.

A panel without a feedthrough module sets `panel_config.feedthrough:
false`, and on SPAN release 202645 a hardware 3.0 one then publishes no
downstream lugs. A battery whose own inverter takes solar, as a
Powerwall 3's does, sets `bess.inverter_type: hybrid` and rates its
array with `bess.pv_array.nameplate_capacity_w`.

A circuit or set of lugs that stands for several units, such as a
battery of several packs, publishes how many as its `connection/count`:
set `count` on the circuit or lugs, or `unit_count` on the battery,
which the upstream lugs publish for a battery placed `UPSTREAM`, even
one with a `feed`, and otherwise its feed circuit. A `unit_count` with
no such connection is refused. Both are whole numbers, 0 or more.

`bess` may list several batteries, configured in YAML. Each needs its
own `serial_number`, and two on one set of lugs or one feed circuit are
refused. PanelBench publishes a MID only beside a single battery, so
with more than one enabled battery a config in which any battery forms
an island is refused: set `grid_forming: false` on each battery.
Several batteries work where none forms an island. A clone of a panel
publishing several batteries writes a list, and is refused where the
panel also publishes a MID, or a battery with no serial number.

The README has each of these, with examples.

## Full documentation

Dashboard features, configuration reference, MQTT topics, and
simulation engine internals:

**<https://github.com/SpanPanel/panelbench#readme>**
