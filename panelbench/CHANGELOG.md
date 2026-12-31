# Changelog

## 2.11.0 — device IDs that Homie 5 allows

### Changed

- **Device IDs use only lowercase letters, digits and hyphens**, as Homie 5 requires: a panel, battery, MID, inverter or charger whose configured serial or
  `instance_id` holds capitals, underscores or other characters publishes a new device ID, and Home Assistant adds it as a new device.
- **The `ref_MAIN_32`, `ref_MAIN_32_CASCADE` and `ref_MAIN_32_UPSTREAM_PV` templates have new panel serials**, with a hyphen where the underscore was, such as
  `sim-main32-r202639`, so Home Assistant adds each as a new panel.
- **A panel's serial is published in the form its device ID takes**, so `SPAN-SIM-001` is published as `sim-span-sim-001`, while a battery's, inverter's or
  charger's serial number is published as it is written.

## 2.10.2 — 2026-12-19

**No change to how PanelBench works: this release rebuilds the app with pinned build tools.**

## 2.10.1 — inverters no circuit feeds produce

### Fixed

- **An inverter no circuit feeds now produces** by its rating, location and weather, into the panel's `power-flows/pv` and its grid flow, so the
  `ref_MAIN_32_UPSTREAM_PV` and `ref_MAIN_32_CASCADE` templates publish their solar.
- **The Model view counts the production of inverters no circuit feeds.**

## 2.10.0 — 2026-12-13

Runs on `ebus-panel-sim` 0.12.0, publishes `connection/count` from the config, and emulates a panel with several batteries, configured in YAML.

### Added

- **`count` on a circuit or lugs** publishes how many units stand behind it, as `connection/count`.
- **`unit_count` on a battery** publishes its units on the upstream lugs for a battery placed `UPSTREAM`, and otherwise on its feed circuit.
- **A `count` or `unit_count`** must be a whole number, 0 or more.
- **The generated templates** publish the counts their panels do.
- **The `bess` section can list several batteries** in the config's YAML, each with its own `serial_number`.
- **Several batteries work only where none forms an island**, since PanelBench publishes a MID only beside a single battery: set `grid_forming: false`
  on each battery.
- **A clone of a panel with several batteries** writes them as a list.
- **A clone of a panel with several batteries is refused** where the panel also publishes a MID, or a battery with no serial number.
- **The dashboard shows a list of batteries** without editing it.
- **The Before/After model** is not offered for a panel with several batteries.

### Changed

- **Runs on `ebus-panel-sim` 0.12.0.**
- **Every circuit and set of lugs declares `connection/count`**, valued only where the config sets a count.

### Fixed

- **A clone of a panel that publishes no MID under its battery** publishes none either, where it used to publish one.

## 2.9.1 — 2026-12-12

### Changed

- **Configs now live in the app's own config folder, `app_configs/<repository id>_panelbench`, which is part of the app's backup.** Uninstalling the app
  removes it only if you choose to delete the app's data too. On its first start the app copies your configs, clones and their history from `panelbench/`
  in Home Assistant's config folder, all but the shipped `ref_` templates, logs each file, and finishes the copy on the next start if it is cut off; the old
  folder is left as it was for you to remove. The Supervisor no longer warns that the app uses the deprecated `config` map. The app now needs Supervisor
  2026.07.1 or later; an older one cannot read it, so it drops out of the store and an installed copy is offered no update.
- **Each panel keeps its ports across restarts**, whatever order the panels start in, where a restart could give one panel another's ports. A panel moves
  only when something else holds its ports or `base_http_port` changes, and the log names each move. A deleted config's ports are free again at the next
  start.

### Removed

- **Supervisor discovery.** Home Assistant finds each panel over mDNS, as it finds a real panel. With several panels running, the SpanPanel/span
  integration discovers every one from v2.3.0; an earlier version discovers only the first, and the rest are added by hand with the ports the dashboard
  shows. A discovery entry an earlier release left with the Supervisor can stay until the Supervisor drops it, when the app is uninstalled; it is
  harmless, since the integration only ever applies the ports of the panel that answers on them.

## 2.9.0 — 2026-11-20

Runs on `ebus-panel-sim` 0.11.0: the generated templates are each panel's latest capture, on SPAN release 202645 where there is one, and hardware 3.0
panels publish the device ids real ones do. The shipped templates are now all `ref_` templates, and the three `default_MAIN_` templates are removed.

### Added

- **Hardware 3.0 panels publish the device ids a real panel does**, by SPAN's number for each circuit, changing shape at release 202645 as the panel's do.
  Configs that record no numbers publish as before. The circuits of `ref_UNKNOWN_16`, `ref_MAIN_16`, `ref_MAIN_40`, `ref_MLO_24` and `ref_MLO_48` come back
  to Home Assistant as new devices, since they now publish their panels' own ids; the SpanPanel/span integration carries a panel's entities across the
  change of ids at release 202645 from v2.3.3 (in pre-release as v2.3.3b1). A panel whose device ids another running panel publishes is refused at start.
- **`ref_MAIN_32_CASCADE`, `ref_MAIN_16_BESS` and `ref_MLO_48_HYBRID`**: a MAIN 32 fed by another panel, a MAIN 16 with a hybrid battery and an EVSE, and an
  MLO 48 whose battery's inverter takes its solar.
- **A battery can take its own solar**: set `bess.inverter_type: hybrid` and rate its array with `bess.pv_array.nameplate_capacity_w`, and it produces into the
  panel's solar, live and in the Model view. A clone of a panel with such a battery writes it hybrid. Changing a running battery's coupling restarts its
  panel.
- **`panel_config.feedthrough: false`** for a panel without a feedthrough module: on SPAN release 202645 a hardware 3.0 one publishes no downstream lugs. A
  clone writes it.

### Changed

- **The tandem templates are now `ref_MAIN_32_TANDEMS` and `ref_MLO_48_TANDEMS`.**
- **`ref_MAIN_32_TANDEMS` is named `SPAN Panel eBus Adapter`.**
- **The dashboard opens `ref_MAIN_32` first.**
- **A `default_*` file left in your config directory is no longer a template**: you can edit it, and a restart neither refreshes nor deletes it.
- **Saving with no config open is refused, saying no config is open.**
- **Upgrading leaves your `default_*` files as they were**: if `.last_config` names `default_MAIN_16.yaml` or `default_MAIN_40.yaml`, it resumes that file and the
  integration's positions warning continues. A leftover `default_MAIN_32_TANDEMS.yaml` or `default_MLO_48_TANDEMS.yaml` keeps its `ref_` twin's serial
  (`sim-32t-tandems-001`, `sim-48t-tandems-001`), so running both starts one and the other shows an `error` badge naming the serial. Delete the leftover
  `default_*` files, or clone the `ref_` equivalent.
- **Runs on `ebus-panel-sim` 0.11.0**: the lugs' per-leg currents net each leg by the panel's rows; on hardware 3.0 a tandem's or quad's circuits each
  publish the breaker's one reading and share its relay over MQTT, and a battery's nameplate capacity has one decimal place.
- **The dashboard switches and edits a tandem or quad as one breaker**: a relay toggle, or a priority or relay-behaviour change, on one of its circuits
  applies to all of them. A config 0.11.0 refuses, such as a PV rating of 0, is refused with its reason when edited or loaded, and a clone gives a tandem's
  circuits its one energy register.
- **`ref_MAIN_32`, `ref_UNKNOWN_16`, `ref_MAIN_40` and `ref_MLO_48` are their panels' later captures, on release 202645.** `ref_MAIN_40` now has 38
  circuits and no battery, and `ref_UNKNOWN_16` an EVSE. Each keeps its serial, so Home Assistant keeps the panel.
- **A `pv` section listing `inverters` must set `enabled`, to `true` or `false`**: without it they published nothing, and a quoted `"false"` published them;
  now the config is refused, saying so.

### Fixed

- **A clone of a MAIN 16 or MAIN 40 offers only its model's spaces**, 9 to 24 or 9 to 48, where a circuit added to it could land on space 1 and the integration
  warned about its breaker positions.
- **A cycling load, such as a pool pump or a dryer, reads the same at a given simulated time on every run**, where it could read on in one run and off in the
  next.
- **A PV inverter or SPAN Drive added in the dashboard no longer stops the panel starting**: it is modelled in the Model view and not published.
- **A breaker rating edited in the dashboard is published**, where the panel went on publishing the template's.
- **A config the panel cannot start on is refused when loaded, edited or saved, saying why**, where it was saved and the panel then failed to start.

### Removed

- **`default_MAIN_16`, `default_MAIN_32` and `default_MAIN_40`**; use `ref_MAIN_16`, `ref_MAIN_32` and `ref_MAIN_40`. The first and last numbered their spaces
  from 1, where the SpanPanel integration's client places those models at 9 to 24 and 9 to 48, as their reference captures show, so the integration warned
  about their breaker positions.


## 2.8.0 — 2026-11-15

Two new templates model panels with tandem and quad breakers, circuits may share a breaker space only as one such breaker's, and several panels on one broker
now reach Home Assistant intact.

### Added

- **`default_MAIN_32_TANDEMS`, a MAIN 32 with a 20-20 tandem, a 15-20 tandem and a 20-30 package across two spaces**, each published as one circuit at the first
  of its ratings, as a MAIN 32 publishes them.
- **`default_MLO_48_TANDEMS`, a main-lug-only MLO 48 with four tandems, a quad and a tandem-quad whose circuits name each other**; read it with SPAN
  integration 2.2.0 or later, and 2.3.0 or later for its tandem-quad.
- **A config may declare `variant`**, which outranks the one its hardware version selects.

### Changed

- **Circuits may share a breaker space only as one tandem's or quad's circuits naming each other**, two to a space at most, so a config that loaded before may
  now refuse to load, saying which circuits and how to fix it.
- **A clone of a panel writes each tandem's or quad's circuits naming all the others**, and warns of a sibling its tree leaves out.

### Fixed

- **Several panels on one broker now reach Home Assistant intact**, where the broker dropped part of their state and left a panel unable to finish setup.

## 2.7.0 — 2026-11-10

PanelBench now ships a read-only template for each reference capture of a real SPAN panel, and a clone or an import of each one publishes what that panel
published. The captures cover panels other than MAIN 32, a meter outside the panel, circuits that share a meter and relay, and inverters and a battery
upstream of the panel. Use it with SPAN integration 2.2.0 or later, which supports those panels.

### Added

- **A read-only `ref_` template for each reference capture of a real SPAN panel**, such as `ref_MAIN_32` and `ref_MLO_48`, written at every start and run or
  cloned like the shipped `default_` templates.
- **A clone keeps what a panel records at commissioning**: its site and import limits, its lugs' service rating and role, and each circuit's tags, locations
  and protections.
- **A clone leaves unvalued what its panel leaves unvalued**, so it publishes no breaker rating or PCS priority its panel does not.
- **A meter outside the panel is modelled and kept by a clone.**
- **Circuits that share a meter and relay each name the circuits they share with.**
- **Solar is published as a circuit with the `SOLAR` feeds role where the hardware publishes no inverter device.**
- **Inverters no circuit feeds are each published as their own device** and listed on a dashboard card of their own. Their production is not yet published.
- **A config can rate-limit registration**, answering 429 past the limit, with `Retry-After` or without it.

### Changed

- **Numbers are published in the panel's literal form**, and the off-grid import limit only where it is commissioned.
- **From release 202639, each circuit's device is named after its id and the circuit's own name stays in `info/name`**, as on a SPAN panel.
- **The status endpoint reports the hardware version string the reference panels publish as it is**, and `proximityProven: false` for hardware that offers no
  proof of proximity.
- **A battery a circuit feeds is cloned in the panel, fed by that circuit**, where a clone put every battery upstream.

### Fixed

- **A clone of a panel with a circuit that publishes an `UNKNOWN` shed priority now starts.**
- **A clone keeps a battery that publishes no capacity, an inverter no circuit feeds, and a SPAN Drive's charge limits.**
- **A clone of a panel with no main breaker has none**, where it was given a 200 A breaker.
- **Registration names the broker port the simulator was started with.**

## 2.6.0 — 2026-10-08

The shipped templates now publish SPAN firmware release 202639's conventions, and a config naming a 202633 release keeps that release's. The add-on
refreshes its shipped templates on every start, so an upgraded install's templates publish release 202639's. Use it with SPAN integration 2.1.2 or later,
since against release 202639 integration 2.1.1 shows the battery's Meter Power with its sign flipped. A config or clone that names no SPAN release, including
a clone of the earlier MAIN 40 template, publishes release 202639's too; to keep the earlier conventions, set its `firmware_version` to a 202633 release such
as `spanos3/r202633/02`, or, for a clone of a panel, to the source panel's firmware, and remove `commissioned_system` from a template clone's solar template.

### Added

- **The dashboard can set the health of the panel's link to its battery**, which a SPAN panel requires before it honours Home Assistant's dominant power source
  control.
- **Commissioned PV and battery system circuits are modelled and kept by a clone**, locked as release 202639 locks them and recognised by what they feed
  whatever they are named, and a config naming an earlier release is refused if it asks for one.
- **A clone of a panel keeps the panel's time zone and line voltages.**
- **The log warns when a clone gives the main breaker a default rating** because the panel publishes none.
- **Clone accepts broker credentials you already hold for a panel in place of its passphrase**, and then registers nothing with the panel.
- **From release 202639, the log warns about a solar circuit on a breaker whose template lacks `commissioned_system: pv`**, since that release locks it.
- **The log warns about a solar circuit on a single tab**, since a grid-tied inverter is 240 V on a two-pole breaker.
- **From release 202639, a panel's status endpoint reports its hardware version**: `1.2` or `2.0` from the config's `hardware_version`, and `UNKNOWN` otherwise.
- **The dashboard's Import accepts a panel definition file**, such as one `panel-sim-capture` wrote from a live panel, and turns it into a PanelBench config.
- **The dashboard can export a saved config as a panel definition file**, the makeup other eBus tools read.

### Changed

- **Home Assistant's dominant power source control is ignored while the panel's link to its battery is healthy**, as a SPAN panel ignores it.
- **From release 202639, the battery's own power reading is positive while discharging**, as SPAN firmware publishes it.
- **From release 202639, a SPAN Drive's user charge limit is not published until a user sets one**, as on SPAN firmware.
- **The shipped templates report firmware `spanos3/r202639/03` and publish release 202639's conventions**, and a config naming a 202633 release keeps that
  release's.
- **The shipped templates' solar circuit is now named "Commissioned PV System", as SPAN firmware r202639 names it**, and locked as that release locks it,
  where it was named "Solar Inverter".
- **The shipped configs, and any config that sets no `hardware_version`, now report hardware version `1.2`**, as a SPAN panel publishes it, where they reported
  `rev2`; a config copied from an earlier template keeps its `rev2`, which the status endpoint reports as `UNKNOWN` from release 202639.
- **A panel without a battery no longer publishes load-shed state**, as the eBus specification requires.
- **From release 202639, a config with two or more solar circuits publishes each inverter as its own solar device**, under new device ids, and a clone keeps
  every inverter.
- **Every solar device, battery, battery MID and set of lugs is named after its own device id**, as SPAN firmware release 202639 names them, where they were
  named "Solar", "Battery" and so on.
- **The `pv` section describes the inverter whose circuit `pv.feed` names by its `id`, or the only solar circuit's**, where it followed whichever was listed
  first, and a config whose `pv.feed` names no solar circuit, or with several solar circuits and no `pv.feed` before release 202639, is refused.
- **A solar rating set in the dashboard replaces the stale copy a clone of the shipped MAIN 40 or MAIN 32 template kept**, and the log warns about it until the
  config is saved in the dashboard.
- **A `pv.nameplate_capacity_w`, or a circuit override on a shared template, that disagrees with the template's rating is refused**, naming both values.
- **A new clone of a panel whose battery publishes a serial number identifies that battery by its serial**, which gives the battery and its MID new device ids
  when such a panel is cloned again.

### Fixed

- **Commands from Home Assistant take effect**, such as a circuit's relay or shed priority, where PanelBench never read them.
- **PanelBench reconnects after its MQTT broker restarts or stops answering, and publishes its panels again**, where it stayed disconnected until the add-on
  was restarted.
- **A config naming the serial of a panel already running is refused**, where both started, the second silently taking over the first's broker connection.
- **A panel that fails as it starts no longer leaves its broker connection open**, where it stayed open until the panel started again.
- **Cloning or syncing a panel connects to its broker at the address you gave**, where it dialled the panel's `.local` name, which does not resolve across
  subnets.
- **A panel's solar output no longer changes when the add-on restarts**, where each start gave the same panel different weather.
- **The add-on registers with a panel once and reuses its credentials for every clone, sync and restore**, registering again only if the panel's broker
  refuses them, where each one left another client on the panel.
- **A panel's passphrase is no longer written into its clone's config or an export of it**, but kept in the add-on's private storage, where an existing clone's
  passphrase moves the next time the add-on reads it.
- **A clone takes its size from the panel's model**, where a panel whose highest spaces were empty was cloned as a smaller one.
- **A clone's energy readings carry on from its panel's**, where they started at zero.
- **A clone keeps its panel's PCS priorities, vendor name, model, off-grid shed threshold and battery MID identity.**
- **A clone keeps its panel's network links and Wi-Fi network or its absence**, where a panel on Ethernet cloned as one on Wi-Fi.
- **A clone's battery charges and discharges at the battery's rated power**, where every battery was held to 3.5 kW.
- **A clone records a breaker rating its panel does not publish as absent**, where it wrote 20 A into the config.
- **Restoring a circuit from a panel that cannot be reached says why**, where it left the circuit unchanged without a word.
- **An upgraded add-on refreshes its shipped `default_*` templates on every start**, where it kept the copies an earlier release laid down.
- **The panel's HTTP status, Homie schema endpoint and mDNS advertisement report the same firmware version it publishes over MQTT.**
- **A cloned panel keeps the source panel's name, firmware version and hardware version.**
- **A cloned panel keeps each solar inverter's identity, its battery's model, and each SPAN Drive's serial number and firmware version.**
- **The dashboard refuses an edit the panel would not load, says why and keeps the config as it was**, where such an edit was saved and the panel then failed to
  restart.
- **The dashboard starts when the active config is one the panel refuses**, showing why, where the add-on had no dashboard to fix it from.
- **A solar nameplate edited in the dashboard survives a restart and is the rating the panel both publishes and produces at.**
- **The dashboard's relay control shows a locked relay however its config spells it**, where saving the form could unlock it.
- **The dashboard's Add Entity places a new circuit on the first free space**, where it made a circuit with no space, which the panel refused.
- **The dashboard shows a panel as islandable when any of its solar inverters is hybrid**, where only the first solar circuit listed decided it.
- **An imported config counts as unsaved until it is saved**, so switching panels asks before discarding it.
- **The dashboard fetches a read-only template's weather**, where a script error stopped it.

## 2.5.3 — 2026-08-28

**A simulated panel already added to Home Assistant has to be removed and re-added**, because its circuits get new device ids.

### Fixed

- **Two simulated panels running in one add-on no longer overwrite each other's circuit readings.**

## 2.5.2 — 2026-08-28

### Fixed

- **Discovery gives Home Assistant the panel's address rather than an internal add-on hostname**, so a panel added by IP keeps verifying its certificate.

## 2.5.1 — 2026-08-28

### Fixed

- **The certificate and the mDNS advertisement carry this host's own address**, so Home Assistant can reach the panel and verify it, and an existing install
  corrects itself on the next start.
- **Discovery entries are removed when the add-on stops**, where stale ones accumulated across restarts.
- **The add-on image builds again.**

## 2.5.0 — 2026-08-28

**The certificate authority now ships with the app and matches the SPAN Panel Simulator's**, so swapping the simulator for PanelBench on one panel rehearses a
firmware upgrade rather than a panel replacement; upgrade the simulator to 1.1.0 first, and the swap raises no certificate repair in Home Assistant.

### Fixed

- **A changed address or hostname re-signs only the server certificate**, where it rotated the certificate authority too.
- **An expired, corrupt or superseded server certificate is replaced at startup**, where it failed handshakes or put the add-on into a restart loop.
- **Certificate files are written atomically, and the authority's private key is no longer written to the certificate directory.**

## 2.4.0 — 2026-08-26

### Changed

- **Locked circuits no longer offer a relay command**, as a real panel publishes them, and the dashboard refuses a relay toggle on one.
- **The dashboard refuses a shed-priority change on a never-backup circuit**, which would have saved a config the panel could not start from.

### Added

- **Cloning a panel reproduces its never-backup circuits.**

## 2.3.0 — 2026-08-26

### Added

- **Every panel serves its API over TLS as well as plaintext**, on a port 1000 above its bootstrap port, which Home Assistant's setup needs.
- **Discovery publishes both ports, and the dashboard shows the pair beside each running panel** for adding one to Home Assistant by hand.

## 2.2.0 — 2026-08-23

### Fixed

- **A panel with a battery now always shows a Microgrid Interconnect Device.** Previously the MID appeared only where the config explicitly declared the battery
  grid-forming, or happened to carry an older islandable flag. Most configs declare neither — including the 16 and 32 tab defaults shipped with this app — so a
  battery commonly showed up with no islanding state and nothing to explain the gap. A battery that genuinely does not back the premises up can still say so
  with `grid_forming: false` under `bess:`. A panel with no battery still shows no MID.

### Changed

- **Configs now live in `/config/panelbench/`, not `/config/span_simulator/`.** That directory was shared with the flat SPAN Panel Simulator app, and whichever
  app created a file first decided what the other one loaded — which is how an upgraded install ended up running flat-era configs that publish no MID.

  **Your existing panels are not moved.** They remain in `/config/span_simulator/` and this app no longer reads them. Copy any you want to keep into
  `/config/panelbench/`, and check the copy declares `grid_forming` under `bess:` — configs written by the flat simulator predate that key. The app log lists
  the old path on every start while files remain there. Nothing is migrated automatically because a file at the old path may have been written by either app,
  and copying the wrong one back is what this change exists to stop.

## 2.1.1 — 2026-08-23

### Fixed

- The sidebar entry now reads **SPAN PanelBench** instead of "SPAN Simulator".
- This listing named the wrong integration version. It said v2.0.4 or later, which is a flat-schema release that cannot read anything this app publishes. The
  real floor is SpanPanel/span **v2.1.0**; every earlier release reads the flat schema only. The firmware this emulates, `r202633+`, is stated too.

## 2.1.0 — 2026-08-23

The first 2.x version the Supervisor offers. The `2.0.0` image has been on the registry since the repository split, but the add-on's version string never moved,
so no installed add-on was told there was anything to update to. If you are coming from `1.0.12`, everything in `2.0.0` arrives with this one.

**This is a breaking change to what the add-on publishes.** `2.x` emits the parent/child eBus tree (v1.0 schema), which is incompatible with the flat schema
every `1.x` version published. A consumer built against `1.x` topics will not read it. The flat simulator keeps its own name, repository and slug, so an install
of _that_ add-on is untouched.

### Added

- The panel publishes a Microgrid Interconnect Device whenever the battery forms a premises-wiring island. It used to be gated on the PV inverter's type, so the
  common case — a grid-forming battery with no solar — published no MID at all, leaving nothing to read islanding state from.
- Device cards fill in. The MID, PV, the panel's Wi-Fi SSID and every shipped circuit template now carry the identity values they had only been declaring, so
  they resolve instead of sitting on "unknown".

### Fixed

- The add-on image starts. `ebus-panel-sim` was declared in the dev dependency group while the app imports it at module scope, and the image builds with
  `pip install .`, which installs no groups — so the container came up and immediately failed on the import.
- Power flow figures add up. Three of the four `power-flows` terms were published in the wrong reference frame, so anything summing them saw twice the site
  value instead of zero.
- EV chargers keep their identity across a change. Charger ids were positional, so adding or removing one re-keyed every other charger.

Full detail, including the wire-level differences a consumer will see between `2.0.0` and `2.1.0`, is in the repository's `CHANGELOG.md`.

## 1.0.12 — 2026-07-30

### Emitter & Homie Schema

- MQTT publishing and per-tick property emission now run through the external `ebus-emitter` package. The simulator builds a device manifest per panel and
  drives the emitter each tick, replacing the built-in publisher
- Published topics follow the emitter's live SPAN panel Homie 5 schema — flat node layout with topology and properties matching real hardware, so downstream
  consumers (span-panel-api, span-card) see the same structure a physical panel emits
- Lugs node IDs renamed to `lugs-upstream` and `lugs-downstream` to match the emitter convention
- Multiple EVSE devices per panel are now published: every circuit whose template is tagged `device_type: evse` gets its own EVSE device (`evse`, `evse-2`, …)
  driven by that circuit's power, instead of a single hardcoded EVSE
- BESS and PV device feeds and metadata are derived from circuit templates via stable circuit UUIDs rather than being configured independently
- Each panel now owns its own MQTT connection and subscribes to its own `/set` topics, replacing the single shared connection and the central topic router
- Stopping a panel clears its retained topics, so a shut-down clone no longer leaves stale state on the broker

### Fixes

- Panel startup no longer fails with `AttributeError: 'NoneType' object has no attribute 'get'`. The developer bootstrap script re-resolved the emitter's
  dependencies against PyPI instead of its lock file and pulled an `ebus-sdk` release incompatible with the `Device` API the emitter targets; setup now installs
  the emitter's locked dependency set
- Add-on image builds again. Two separate problems blocked it: a redundant `force-include` in `pyproject.toml` re-added the dashboard templates and static
  assets the package already shipped, writing each into the wheel twice (newer hatchling rejects the duplicate outright); and the add-on base image was still
  Python 3.13 while the project now requires 3.14, so the wheel could not install even once it built. The base image moves to `base-python:3.14-alpine3.23`
- Stopping the simulator now clears each panel's retained MQTT topics on every stop path, not just Ctrl-C. `scripts/run-local.sh --stop`, Docker, and the Home
  Assistant supervisor all stop the process with SIGTERM, which was unhandled — the process died outright and its shutdown never ran, stranding a full retained
  topic tree on the broker with `$state` flipped to lost by the Last Will. A panel that was renamed or removed left those topics orphaned for good
- Panel startup no longer floods the console with the Homie device schema. The ebus-sdk `homie` logger pins itself to INFO and dumps every node's full property
  table, so the dump appeared at any `--log-level`. It and `aiohttp.access` are now held to warnings unless you ask for `--log-level DEBUG`
  (`scripts/run-local.sh --debug`), which still shows everything

## 1.0.11 — 2026-04-19

### Fixes

- Homie schema served over `GET /api/v2/homie/schema` now declares the correct panel size per panel. Previously the `space` property's `format` field was
  hardcoded to `"1:32:1"` regardless of the panel's configured `total_tabs`, causing span-panel-api (and downstream span-card) to render 40-tab panels as 32-tab
- `typesSchemaHash` is now content-derived (same algorithm span-panel-api uses) and changes with panel size, replacing a hardcoded value that did not reflect
  schema contents
- `DynamicSimulationEngine.total_tabs` raises instead of silently returning 32 when accessed before `initialize_async()`
- Panels configured with `total_tabs` outside the supported model set (16, 24, 32, 40, 48) now fail loudly at panel-add time instead of being silently labeled
  `MAIN_32`; validation runs before panel registration so unsupported configs no longer leave an orphan tick task
- `PanelInstance.total_tabs` property added, mirroring the existing `serial_number` lifecycle guard
- Config-directory reload no longer aborts when a single panel fails to start — each config is processed independently, errors are recorded per filename, and
  successful panels continue to start, stop, or reload as expected
- Failed configs' file hashes are withheld so the next reload automatically retries after the user fixes the config
- Dashboard panel list surfaces per-panel start errors as a badge next to the failing filename, with the full error message available on hover

## 1.0.10 — 2026-04-02

### Features

- Dedicated BESS card in dashboard replaces entity-based battery editing — add, configure, and remove battery storage from a single panel-level view
- Consolidated BESS settings and schedule into a single edit view with immediate schedule display on add
- Rate-aware TOU dispatch: BESS charge/discharge schedule derived automatically from the active URDB electricity rate plan
- Default post-solar discharge schedule applied when switching to TOU mode with an empty schedule
- Modeling Before pass now built from original clone-time config snapshot for accurate baseline comparison
- 32-tab EV charger template renamed to SPAN Drive for consistency with 40-tab panel naming

### Fixes

- Savings display shows absolute value without sign prefix; negative savings labeled "more expensive"
- Savings sign convention corrected in modeling cost comparison
- Empty BESS slots skipped during clone instead of creating phantom battery entries
- Modeling chart refreshes automatically when BESS card settings change
- Duplicate HTML IDs eliminated across dashboard views

## 1.0.9 — 2026-03-30

### Features

- Rate plan selection UI in modeling view with URDB utility and plan discovery
- Cost comparison columns in modeling summary cards (Before vs After estimated cost)
- Opower billing integration: actual billed cost from utility account used for Before baseline when available
- Opower account discovery and selection with utility-filtered URDB rate list
- URDB rate plans filtered to latest version per plan name

### Fixes

- Cost engine units corrected (power arrays are Watts, not kW)

## 1.0.8 — 2026-03-30

### Features

- Time-of-Use rate engine: hourly power-to-cost calculation using URDB schedule matrix lookup
- Per-chart energy summary tables in modeling view

### Fixes

- Modeling energy difference uses imported energy instead of net
- Only BESS circuit excluded from load power calculation (was incorrectly excluding all bidirectional circuits)
- Sanitize address input in TLS cert generation to prevent syntax errors

## 1.0.7 — 2026-03-28

### Features

- BESS charge modes: Self-Consumption (default), Time-of-Use, and Backup Only replace the old solar-gen/solar-excess/custom modes
- Self-Consumption mode: battery automatically discharges to offset grid import and charges from surplus solar — no schedule needed
- Backup Only mode: battery holds at full SOC and only discharges during grid outages
- BESS operates at full inverter rate like a real system — GFE throttle limits discharge to actual load deficit
- Hybrid inverter support: PV stays online during islanding when co-located with BESS
- PV curtailment during islanding: hybrid inverter reduces output to match load + BESS charge capacity when grid is disconnected, matching real MPPT setpoint
  behavior

### Improvements

- Battery editor shows only installation-relevant fields (nameplate, reserve, inverter rates, charge mode)
- Modeling Before/After labels always show imported/exported breakdown
- Schedule controls hidden when charge mode doesn't use them
- Clone dialog pre-fills a safe filename with auto-suffix when the target already exists; overwrite requires explicit confirmation via modal

### Fixes

- Page-level busy cursor during slow operations (start/stop/restart panel, clone, modeling setup) prevents unintended clicks
- Clone from panel prompts before overwriting an existing config file
- PV curtailment during islanding now reflected in circuit snapshots so dashboard power readings stay consistent
- BESS discharge no longer pushes grid power negative (GFE constraint)
- Modeling Before graph no longer shows user-added circuits that didn't exist in the baseline
- Grid-offline mode respects charge mode instead of forcing unconditional discharge

### Refactor

- Component-based energy system replaces scattered inline energy balance calculations

## 1.0.6 — 2026-03-26

### Features

- Synthetic history: cloned panels generate a companion SQLite database so modeling works without Home Assistant
- Standalone CLI for synthetic history generation

### Fixes

- Row buttons in dashboard now auto-switch the active config so the entity list stays in sync
- Delete companion history database when a cloned config is removed
- Battery schedule (BSEE) always enforces discharge/idle hours in the After modeling pass
- SYN→REC toggle now works for template-cloned configs
- After modeling pass skips BSEE when battery is unchanged; fix SOE sign handling
- Before/After chart battery sign conventions are now consistent
- Before chart only includes BESS when battery was present in the original recorder baseline
- Fall through to SQLite when HA returns no recorder data
- Derive recorder entity mappings for configs without HA; generate history on simple clone
- Synthetic history now produces identical results across runs for the same config (deterministic seed)

## 1.0.5 — 2026-03-23

### Features

- Dashboard Getting started card with Clone, Model, Purge; template vs editable workflow
- Purge feedback: entity count, none found, no HA, or error in flash

### Improvements

- Only cloned configs appear in HA; default templates excluded from discovery
- README Workflow and Panel Management sections aligned with dashboard
- Clarify purge: removes recorder history written by simulator when panel added to HA

### Fixes

- Fix Hone → Home Assistant typo

## 1.0.4 — 2026-03-22

### Features

- Purge button to clear HA recorder history for stopped profiles
- Recorder data automatically purged when deleting a simulator profile
- Per-entity restore to original recorder state
- Editable PV inverter type, efficiency, battery charge/discharge parameters
- Loading indicators and disabled controls during all dashboard operations

### Fixes

- Fix modeling baseline comparison and per-panel config resolution
- Resume explicitly-started panels on reboot, including defaults
- Clear last config when user explicitly stops a panel
- Require passphrase for clone-from-panel
- Refresh panels list immediately after start/stop/restart/delete
- Fix unsaved-changes tracking across entity and PV editors
- Fix PV chart overflow and clipping in entity editor
- Keep recorder association when editing PV/battery entities
- Remove duplicate Open-Meteo source label in weather status

## 1.0.3 — 2026-03-21

### Features

- Clickable panel rows with hover styling in panel selector
- Unsaved-changes guard when switching panels or loading defaults

## 1.0.2 — 2026-03-21

### Features

- Per-panel HTTP servers with automatic port allocation
- Configurable base HTTP port for add-on and CLI
- Per-panel HTTP port shown in dashboard panel list
- Automatic Supervisor Discovery registration for add-on panels

### Fixes

- Fix panel discovery when running as HA add-on
- Restore battery circuit entries removed when tabs were stripped
- Auto-rename duplicate serials when cloned configs run concurrently
- Fix 16-tab default config missing unmapped tabs

## 1.0.1 — 2026-03-20

### Translations

- Add add-on config translations for German, French, Spanish, Dutch, and Brazilian Portuguese

## 1.0.0 — 2026-03-20

Initial public release.

### Simulation Engine

- Multi-panel support with on-demand reload and per-panel network discovery
- Schema-driven architecture with breaker rating support and circuit templates
- Realistic appliance templates with time-of-day cycling and seasonal HVAC modulation
- Timezone-aware simulation from panel latitude/longitude
- Configurable tick interval and time acceleration

### Solar, Battery & DER

- Solar production model with grid interaction and load shedding
- Battery SOE tracking with charge modes, backup reserve, and depletion bounds
- Battery entities decoupled from breaker tabs (panel-lug connection model)
- EVSE scheduling with Level 2 charger profiles

### Panel Cloning

- Clone a live SPAN panel via eBus scrape-translate-write pipeline
- mDNS panel discovery for standalone and HA environments
- HA entity discovery and usage profile import

### Recorder Replay & Modeling

- Replay Home Assistant recorder history through the simulator
- Before/after modeling view with dual charts and range slider
- Configurable lookback horizon for modeling comparisons
- Per-circuit overlays with toggleable PV/Battery legend
- Import/export kWh breakdown with net savings display

### Dashboard

- Full configuration dashboard with dark mode
- Engine lifecycle controls (start, stop, reload)
- Entity and circuit editors with preset system (YAML-backed registry)
- Day-of-week selectors, date slider, and time controls
- Default template protection (read-only, clone-to-edit workflow)
- Idle startup mode when no config is selected

### Home Assistant Add-on

- Ingress-based dashboard access within HA UI
- Automatic config seeding from bundled templates
- Supervisor token integration for recorder access
- Host networking with mDNS advertisement
