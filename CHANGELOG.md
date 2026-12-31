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

## 2.10.0 — several batteries, and the units behind a connection

**PanelBench runs on `ebus-panel-sim` 0.12.0, publishes `connection/count` from its config, and emulates a panel with several batteries.**

### Added

- **`count` on a circuit or a set of lugs** publishes how many physical units stand behind that connection, as its `connection/count`.
- **`unit_count` on a battery** publishes its units on the connection that publishes the battery: the upstream lugs for a battery placed `UPSTREAM`, even
  one with a `feed`, and otherwise the circuit its `feed` names.
- **A `count` or `unit_count`** must be a whole number, 0 or more.
- **A battery's `unit_count` is refused** when no connection publishes the battery, or when it differs from a `count` that connection states.
- **A clone or an imported definition** keeps the counts its panel publishes.
- **The generated templates** publish the counts their panels' captures do.
- **The `bess` section can list several batteries**, configured in the config's YAML, each taking the keys a single battery does.
- **A `bess` mapping** publishes as before, and a list of one battery publishes as that mapping would.
- **With several batteries, each needs its own `serial_number`**, which names its device.
- **Two batteries that would publish one device id are refused.**
- **Two batteries on one connection are refused**: two placed `UPSTREAM`, two placed `DOWNSTREAM` with no `feed`, or two fed by one circuit.
- **Several batteries work only where none forms an island**, since `ebus-panel-sim` 0.12.0 publishes a MID only beside a single battery: set
  `grid_forming: false` on each battery.
- **The dashboard shows how many batteries a list holds** and refuses to edit them, rather than overwrite the list.
- **The dashboard's power summary** adds every battery together.
- **The Before/After model** is offered for a panel with no battery or one, and not for one with several.
- **An imported definition with several batteries** matches each battery to its settings by serial number.
- **A clone of a panel with several batteries** writes them as a list.
- **A clone of a panel with several batteries is refused** where the panel also publishes a MID, or a battery with no serial number.

### Changed

- **PanelBench runs on `ebus-panel-sim` 0.12.0.**
- **Every circuit and set of lugs now declares `connection/count`**, and leaves it unvalued unless a count is set, as SPAN firmware does.

### Fixed

- **A clone of a panel that publishes no MID under its battery** now publishes none either, where it used to publish one.

## 2.9.1 — configs live with the app, and each panel keeps its ports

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

## 2.9.0 — SPAN release 202645, and the device ids real panels publish

**PanelBench runs on `ebus-panel-sim` 0.11.0. Its generated templates are each panel's latest capture, on SPAN release 202645 where the emitter has one,
and a hardware 3.0 panel publishes the device ids a real one does.** The shipped templates are all `ref_` templates: the two tandem templates are renamed,
and the three `default_MAIN_` templates are removed. The `span-panel` integration carries a hardware 3.0 panel's entities across the change of ids at
release 202645 from v2.3.3 (in pre-release as v2.3.3b1).

### Added

- **PanelBench publishes the device ids a real panel does.** A hardware 3.0 panel names its circuits, its remote CT and its lugs by SPAN's numbers for them,
  which it keeps while the ids around them change at release 202645: `circuit-<n>` and `remote-ct-<n>` before it, `{serial}-{hex16}-1-16-<n>`,
  `-1-42-<n>` and `-1-21-2` from it. A circuit records its number as `circuit_number`, and the panel its segment as `panel_config.device_id_hex`, so the ids
  follow `firmware_version` across the release. A template of a hardware 3.0 capture that keeps its panel's ids and a clone of such a panel record them as
  the panel publishes them, and a circuit added in the dashboard takes the lowest number its panel's circuits leave. A MAIN 32, whose ids no release
  changes, and a config that records no numbers publish as before. Since nothing scopes those ids to the panel before release 202645, a panel whose
  device ids another running panel already publishes is refused at start, as one with a running serial is. The `span-panel` integration carries a panel's
  entities across the change from v2.3.3 (in pre-release as v2.3.3b1).
- **Three templates of real panels**, generated from the emitter's reference captures: `ref_MAIN_32_CASCADE`, a MAIN 32 fed by another panel, with a battery;
  `ref_MAIN_16_BESS`, a MAIN 16 with a hybrid battery and an EVSE; and `ref_MLO_48_HYBRID`, an MLO 48 whose battery's inverter takes its solar.
- **A battery can take its own solar.** `bess.inverter_type: hybrid` (default `ac-coupled`) says the battery's own inverter also takes PV, on its DC side, and
  `bess.pv_array.nameplate_capacity_w` rates the array; it produces by the panel's location and weather and joins `power-flows/pv` and the solar the battery's
  dispatch sees, live and in the Model view. A clone writes a battery hybrid where the emitter's capture reads it so: the panel publishes `power-flows/pv`
  and nothing but its one battery could bring it solar. An imported definition keeps its battery's coupling. A battery change the running panel cannot
  take, a coupling changed or the battery enabled, disabled or replaced, restarts the panel, since the emitter builds its battery at start. Off grid the
  array is not yet curtailed to what the load and battery can take, as the PV circuits are not.
- **`panel_config.feedthrough`** (default `true`). With `false`, a hardware 3.0 panel on SPAN release 202645, or on a firmware naming none, publishes no
  downstream lugs, as such a panel without a feedthrough module does; release 202639 and a MAIN 32 publish both. A clone of a panel publishing its upstream
  lugs alone writes `false`. A `lugs.downstream` section for lugs the panel does not publish is refused, and so is a battery placed `DOWNSTREAM` of them.

### Changed

- **The tandem templates are now `ref_MAIN_32_TANDEMS.yaml` and `ref_MLO_48_TANDEMS.yaml`**, formerly `default_MAIN_32_TANDEMS.yaml` and
  `default_MLO_48_TANDEMS.yaml`. They are the two tracked templates; the others are generated at every start from the emitter's reference captures.
- **`ref_MAIN_32_TANDEMS` names its panel `SPAN Panel eBus Adapter`** with `display_name`, and every working-panel test now runs on it.
- **The dashboard opens `ref_MAIN_32.yaml` first**, else the first `ref_*.yaml`.
- **Only a `ref_` file is a template.** A `default_*.yaml` left in a config directory by an earlier release is editable, and `run.sh` neither refreshes nor
  deletes it; `run.sh` refreshes the shipped `ref_` files.
- **Saving with no config open is refused, saying no config is open**, where it said a default template could not be saved; a template's refusal reads
  "template".
- **Upgrading leaves your `default_*` files as they were.** An install whose `.last_config` names `default_MAIN_16.yaml` or `default_MAIN_40.yaml` still has
  that file and resumes it, and the integration's positions warning continues. A leftover `default_MAIN_32_TANDEMS.yaml` or `default_MLO_48_TANDEMS.yaml`
  keeps the serial its `ref_` twin has (`sim-32t-tandems-001`, `sim-48t-tandems-001`), so running both starts one and the other is refused with an `error`
  badge naming the serial. Delete the leftover `default_*` files, or clone the `ref_` equivalent.
- **The README lists every template in one table**, and the conformance profile in `DEVELOPER.md` is the regenerated one: 452 match, 4 divergence, 69 extension
  and 1327 omission.
- **PanelBench runs on `ebus-panel-sim` 0.11.0**, which publishes some things differently, as its CHANGELOG records. The lugs' `meter/current-a` and
  `meter/current-b` take each space's leg from its row and net each leg's current. On hardware 3.0 the circuits of one tandem or quad each publish the
  breaker's one reading, and a relay or priority set on one over MQTT reaches them all. A battery's `info/nameplate-capacity` has one decimal place there (`27.0`).
  A hardware 3.0 panel on release 202645, or on a firmware naming none, publishes each circuit's `connection/connection-point`.
- **0.11.0 refuses the circuits of one tandem or quad differing in priority, relay lock, never-backup or energy seed, and a PV rating that is not above 0**,
  both of which 0.10.0 started on, and PanelBench refuses them when it loads, edits or saves a config, as it does all the emitter refuses (see Fixed). The
  dashboard applies a relay toggle, or a priority or relay-behaviour edit, on one circuit of a tandem or quad to every circuit on it, since the breaker has
  one relay; only a circuit whose own value changes leaves recorder replay. A clone, and a refresh of its energy from the source panel, writes a tandem's or
  quad's one register to each of its circuits: the largest any of them publishes, as the emitter's capture takes it, since they read one meter a moment
  apart.
- **Four generated templates are their panels' later captures, on release 202645**: `ref_MAIN_32`, `ref_UNKNOWN_16`, `ref_MAIN_40` and `ref_MLO_48`, where
  they were the release 202639 captures of the same panels. `ref_MAIN_40` is that panel recommissioned, with 38 circuits and no battery, where it had 5 and
  a battery fed by a circuit, and `ref_UNKNOWN_16` adds an EVSE. Each keeps its serial (`sim-main32_r202639`, `sim-r202639-a`, `sim-r202639-c` and
  `sim-r202639-e`), as a panel keeps its serial through a firmware upgrade, so Home Assistant keeps a panel run from one of them across the upgrade of
  PanelBench. `ref_MAIN_32` keeps its devices' ids too. The hardware 3.0 templates (`ref_UNKNOWN_16`, `ref_MAIN_16`, `ref_MAIN_40`, `ref_MLO_24` and
  `ref_MLO_48`) now publish their panels' own ids for their circuits and remote CT, and on release 202645 for their lugs, where they published hashed and
  serial-scoped ones, so Home Assistant sees those devices as new.
- **A `pv` section listing `inverters` must set `enabled`, and `pv.enabled` must be `true` or `false`.** The inverters no circuit feeds publish only while
  `pv.enabled` is `true`, and a config listing them without it loaded and published none of them; it is now refused, saying to set `enabled` to `true` to
  publish them or `false` to keep them off. An `enabled` that is empty or quoted, such as `"false"`, which published the opposite of what it says, is refused
  too.

### Fixed

- **A clone of a MAIN 16 or MAIN 40 offers only its model's spaces**, 9 to 24 or 9 to 48, as the SpanPanel integration expects. The dashboard offered spaces
  from 1, so the first circuit added to a clone of `ref_MAIN_40`, or to one of `ref_MAIN_16` once a circuit was removed, landed on space 1 and drew the
  integration's positions warning. A clone or imported definition lists only those spaces as unmapped, and a clone of a MAIN 16 or MAIN 40 takes the model's
  last space, 24 or 48, as its `total_tabs`, where it took 16 or 40 and resized itself from its circuits, with a warning, when one sat higher. A clone whose
  circuits sit outside its model's spaces says so in the log. The spaces follow a config's `model` wherever it names one, so a clone an earlier release sized
  40 starts at 9 too; a config with no `model`, such as one sized 16 or 40 by its count of spaces, keeps spaces 1 to `total_tabs`, as before.
- **A local image build leaves the untracked configs out.** The add-on image copies `configs/` whole, so one built from a working checkout carried the
  generated `ref_` templates, clones, history databases, and `configs/.secrets/` and `configs/rates/`, which hold credentials and API keys. `.dockerignore` now
  keeps all but the presets and the two tracked templates out, as a build from git has it, and leaves local state and caches out of the build context; images
  built by CI were not affected.
- **A PV inverter or SPAN Drive added in the dashboard no longer stops its panel starting.** It sits on no breaker space, and the emitter refuses a circuit
  with none, so a panel with one would not start; it is now a what-if device, which the Model view models and the panel does not publish, nor anything it
  would feed. A `pv.feed` or `bess.feed` naming one is refused.
- **A breaker rating edited in the dashboard is published.** The edit writes the circuit's own rating, which the dashboard showed while the panel went on
  publishing its template's. The engine, the panel's definition, validation and the dashboard's view of a circuit now all read it by its template with
  the circuit's overrides and own rating over it, so what is checked is what is modelled, published and shown. A hand-written override outside the
  energy profile, such as `relay_behavior`, which only the engine applied, is published too, and a rating must be above 0.
- **A config the panel cannot start on is refused when PanelBench loads, edits or saves it, saying why**, where it loaded and saved and the panel then
  failed to start. PanelBench builds the emitter as a panel's start does, so whatever the emitter refuses, such as an `unvalued` path the device's profile
  declares none of, is refused with its reason, each circuit and meter named by its `id`. A section or setting of the wrong shape, such as `lugs: x`,
  `bess.charge_hours: 5` or a template's `power_range: {min: 50, max: 150}`, is refused by name, a circuit's `overrides` as they leave its template, where
  the panel failed to start or tick with an error naming nothing; a number may still be quoted where it is read as one.
  A `total_tabs` that is no SPAN panel's size, or a latitude or longitude off the globe, which the dashboard's form allowed, and a battery of 0 kWh or a
  discharge efficiency of 0, which failed on its first tick, are refused. A template no circuit uses is read by nothing, so it is checked for its shape
  alone. A `bess.feed` naming no circuit, which published a battery fed by nothing, is refused, and deleting the circuit it names in the dashboard drops
  it, as it drops a `pv.feed`.
- **A cycling load reads the same at a given simulated time on every run.** Its on and off phases follow the panel's clock, counted from the epoch, where they
  ran from the moment the panel started on the real clock. A panel set to a simulated time could read a cycling load on in one run and off in the next, and
  a panel no longer starts every cycling load at the start of its on phase.

### Removed

- **`default_MAIN_16.yaml`, `default_MAIN_32.yaml` and `default_MAIN_40.yaml`**, which `ref_MAIN_16`, `ref_MAIN_32` and `ref_MAIN_40` cover. The SpanPanel
  integration's client, span-panel-api, places MAIN 16 at spaces 9 to 24 and MAIN 40 at 9 to 48, and `default_MAIN_16` and `default_MAIN_40` numbered their
  spaces from 1, so the integration logged "Panel model ... has breaker positions ..., but its circuits occupy spaces ..." for both. Each range is the one a
  reference capture of that model shows: a MAIN 16's circuits on spaces 9 to 24, and a MAIN 40's on 9 to 48.


## 2.8.0 — Tandem and quad breakers, and several panels on one broker

**Two new templates model panels with tandem and quad breakers, circuits may share a breaker space only as one such breaker's, and several panels on one broker
now reach Home Assistant intact.**

### Added

- **Added `default_MAIN_32_TANDEMS.yaml`**, a MAIN 32 with a 20-20 tandem on space 31, a 15-20 tandem on space 32 and a washer-and-dryer 20-30 package on spaces
  18 and 20, each published as one circuit at the first of its ratings, 20 A, 15 A and 20 A, as a MAIN 32 publishes them, and loaded past it to 31.7 A, 24.0 A
  and 22.5 A.
- **Added `default_MLO_48_TANDEMS.yaml`**, a main-lug-only MLO 48 on hardware 3.0 built from the reference MLO 48 with synthetic names and loads, with four
  tandems, a quad and a tandem-quad whose circuits name each other in `meter/` and `switch/shared-with-device-ids`; read it with span-panel v2.2.0 or later, and
  v2.3.0 or later for its tandem-quad.
- **A config may declare `variant`**, which outranks the one its `hardware_version` selects, and a definition import records the variant its definition
  declares, so a panel on hardware other than 3.0 imports as its definition says.

### Changed

- **Circuits may now share a breaker space only as one tandem's or quad's circuits naming each other in `shared_with`**, two to a space at most, so a config
  that loaded before but puts two unlinked circuits on one space, more than two on one, or `shared_with` on hardware 1.2 now refuses to load, saying which
  circuits and how to fix it.
- **A clone of a panel writes each tandem's or quad's circuits naming all the others**, warns of a sibling its tree leaves out, and refuses a panel publishing
  those lists on hardware other than 3.0 rather than guess its variant.

### Fixed

- **Several panels on one broker now reach Home Assistant intact**, where the broker dropped part of their combined state when the integration subscribed over
  a network and left a panel unable to finish setup.

## 2.7.0 — Reference panels on SPAN firmware release 202639

**PanelBench now ships a read-only template for each reference capture of a real SPAN panel, and a clone or an import of each one publishes what that panel
published.** The captures cover panels other than MAIN 32, a meter outside the panel, circuits that share a meter and relay, and inverters and a battery
upstream of the panel. Use this release with SPAN integration 2.2.0 or later, which supports those panels. The emitter is `ebus-panel-sim` 0.10.0.

### Added

- **A read-only `ref_` template for each reference capture the emitter ships**: `ref_MAIN_32`, `ref_MAIN_32_UPSTREAM_PV`, `ref_UNKNOWN_16`, `ref_MAIN_16`,
  `ref_MAIN_40`, `ref_MLO_24` and `ref_MLO_48`. They are written into the config directory at every start, run and cloned like the shipped `default_`
  templates, and kept read-only by the dashboard.
- **A config states what a panel records at commissioning**: its site and import limits, each set of lugs' service rating and role, and each circuit's tags,
  locations and protections. A clone keeps them.
- **A config lists what each device declares and leaves unvalued**, in `unvalued`, `mid_unvalued` and `device_unvalued`, and a clone fills them in from its
  panel, so it publishes no breaker rating or PCS priority its panel does not.
- **A meter outside the panel, on no breaker space, is modelled under `outside_meters` and kept by a clone**, where a clone skipped it.
- **Circuits that share a meter and relay each name the circuits they share with**, and a clone gives circuits on one space distinct ids that stay the same
  from one clone to the next.
- **Solar is published as a circuit with the `SOLAR` feeds role where the hardware publishes no inverter device**, and a clone reads such a circuit back as the
  solar one.
- **The `pv` section takes `inverters`, one entry for each inverter no circuit feeds.** Each is published as its own device and listed on a dashboard card of
  its own. Their production is not yet published.
- **A config can rate-limit registration** with `panel_config.registration_limit`: past `per_minute` registrations by one client in a minute, registration
  answers 429, with `Retry-After` unless `retry_after` is `false`.
- **`scripts/run-local.sh` runs several panels side by side**, each `CONFIG_NAME` with its own ports and its own mosquitto, and `scripts/rigs.sh` starts and
  stops the panels `scripts/rigs.conf` lists.

### Changed

- **Numbers are published in the panel's literal form**, `info/spaces` is described as SPAN firmware describes it, and the off-grid import limit is published
  only where it is commissioned.
- **From release 202639, each circuit's device is named after its id and the circuit's own name stays in `info/name`**, as on a SPAN panel.
- **The status endpoint reports the hardware version string the reference captures' panels publish as it is**, where it reported `UNKNOWN`, and reports
  `proximityProven: false` for that hardware, which offers no proof of proximity.
- **A battery a circuit feeds is cloned in the panel, fed by that circuit, and a battery nothing names is cloned with no connection**, where a clone put every
  battery upstream.

### Fixed

- **A clone of a panel with a circuit that publishes an `UNKNOWN` shed priority now starts.**
- **A clone keeps a battery that publishes no capacity, and its MID**, where it dropped both.
- **A clone of a panel with no main breaker has none**, where it was given a 200 A breaker.
- **A clone keeps an inverter no circuit feeds**, where it dropped it.
- **A clone keeps a SPAN Drive's commissioned charge current and the user's limit.**
- **Registration names the broker port the simulator was started with**, where it named the default port.
- **Validation now refuses** a second meter outside the panel, an `unvalued`, `mid_unvalued` or `device_unvalued` that is not a list of paths, a shed
  priority the emitter does not take, a commissioned-system circuit where the hardware forbids one, a malformed `inverters` entry, and a circuit that names a
  shared circuit the panel does not have.

## 2.6.0 — SPAN firmware release 202639

**The shipped templates now publish SPAN firmware release 202639's conventions, and a config naming a 202633 release keeps that release's.** The add-on
refreshes its shipped templates on every start, so an upgraded install's templates publish release 202639's. Use this release with SPAN integration 2.1.2 or
later, since against release 202639 integration 2.1.1 shows the battery's Meter Power with its sign flipped. A config or clone whose `firmware_version` names
no SPAN release publishes release 202639's conventions too, so it changes on upgrade, and that includes a clone of the earlier MAIN 40 template, which named
`sim/v0.1.0`. To keep the earlier conventions, set its `firmware_version` to a 202633 release such as `spanos3/r202633/02`, or, for a clone of a panel, to the
source panel's firmware; a clone of one of these templates also needs `commissioned_system` removed from its solar template, which an earlier release refuses.

### Added

- **The dashboard can set the health of the panel's link to its battery**, which is what a SPAN panel requires before it honours Home Assistant's dominant power
  source control.
- **Commissioned PV and battery system circuits**, locked as SPAN firmware release 202639 locks them, are modelled and kept by a clone, which recognises one by
  its locks and the inverter or battery it feeds whatever it is named, and a config naming an earlier release is refused if it asks for one.
- **A clone of a panel keeps the panel's time zone and line voltages**, and its time zone wins over one derived from Home Assistant's home location.
- **The log warns when a clone gives the main breaker a default rating** because the panel publishes none.
- **The dashboard's Clone accepts broker credentials you already hold for a panel in place of its passphrase**, and then registers nothing with the panel.
- **The log warns about a solar circuit on a breaker whose template lacks `commissioned_system: pv` when the config's `firmware_version` names SPAN release
  202639 or later, or no SPAN release**, since that release locks such a circuit, though the config still loads.
- **The log warns about a solar circuit on a single tab**, since a grid-tied inverter is 240 V on a two-pole breaker with two tabs on opposite legs, though the
  config still loads.
- **From SPAN firmware release 202639, a panel's status endpoint reports its hardware version**, as SPAN's does: `1.2` or `2.0` from the config's
  `hardware_version`, and `UNKNOWN` for any other value.
- **The dashboard's Import accepts a panel definition file**, such as one `panel-sim-capture` wrote from a live panel, and turns it into a PanelBench config.
- **The dashboard can export a saved config as a panel definition file**, the makeup other eBus tools read, without PanelBench's behaviour settings.

### Changed

- **Home Assistant's dominant power source control is now ignored while the panel's link to its battery is healthy**, as a SPAN panel ignores it.
- **The battery's own power reading is now positive while discharging**, as SPAN firmware r202639 publishes it, unless the panel's firmware version names an
  earlier release.
- **A SPAN Drive's user charge limit is no longer published until a user sets one**, as on SPAN firmware r202639, unless the panel's firmware version names an
  earlier release.
- **The shipped templates now report firmware `spanos3/r202639/03` and publish SPAN release 202639's conventions**, as a SPAN panel after that upgrade
  does, and a config naming a 202633 release, such as a clone of a template set to `spanos3/r202633/02`, keeps that release's conventions.
- **The shipped templates' solar circuit is now named "Commissioned PV System", as SPAN firmware r202639 names it**, and locked as that release locks it, with
  its relay not switchable and its priority fixed at `NEVER`, where it was named "Solar Inverter".
- **A panel without a battery no longer publishes load-shed state**, as the eBus specification requires.
- **A config with two or more solar circuits now publishes each inverter as its own solar device, under new device ids**, unless its `firmware_version` names a
  SPAN release before 202639, as SPAN firmware does from that release, and a clone keeps every inverter.
- **The top-level `pv` section now describes the inverter whose circuit `pv.feed` names by its `id`, or the only solar circuit's, where it followed whichever
  solar circuit was listed first**; a `pv.feed` that names no solar circuit's `id` is now refused, as is a config with several solar circuits and no `pv.feed`
  whose `firmware_version` names a release before 202639.
- **A solar rating set in the dashboard now replaces the stale copy a clone of the shipped MAIN 40 or MAIN 32 template kept**, at the template's top level or in
  the solar circuit's `overrides`, and the log warns with both values and the file until the config is saved in the dashboard.
- **A `pv.nameplate_capacity_w`, or a circuit's `overrides` rating on a template other circuits share, that disagrees with the template's `energy_profile`
  rating is now refused, naming both**, where the two could each win somewhere different; an equal or lone legacy rating moves into the template's
  `energy_profile`.
- **Every solar device, battery, battery MID and set of lugs is now named after its own device id**, as SPAN firmware release 202639 names them, where they
  were named "Solar", "Battery", "Microgrid Interconnect Device" and "Upstream lugs"; a circuit keeps its own name.
- **The shipped configs, and any config that sets no `hardware_version`, now report hardware version `1.2`**, as a SPAN panel publishes it, where they reported
  `rev2`; a config copied from an earlier template keeps its `rev2`, which the status endpoint reports as `UNKNOWN` from release 202639.
- **A new clone of a panel whose battery publishes a serial number identifies that battery by its serial, as the source panel does**, so re-cloning such a panel
  gives its battery, and the MID whose id follows it as `<bess-id>-mid`, a new device id, while existing clone configs are unchanged.

### Fixed

- **Commands from Home Assistant now take effect**, such as a circuit's relay or shed priority, where PanelBench subscribed to them and then never read them.
- **PanelBench reconnects after its MQTT broker restarts or stops answering, and publishes its panels again**, where it stayed disconnected, or on a broker
  that had stopped answering, until it was restarted itself, and logged an error for every topic it could not publish.
- **A config naming the serial of a panel already running is refused, naming the config that runs it**, where both started, the second silently taking over
  the first's broker connection and topics.
- **A panel that fails as it starts no longer leaves its broker connection open**, where it stayed open under the panel's identity until the panel started
  again.
- **Cloning or syncing a panel connects to its broker at the address you gave**, where it dialled the panel's `.local` name, which does not resolve across
  subnets, and reported a panel with no circuits.
- **A panel's solar output no longer changes when PanelBench restarts**, where each start gave the same panel different weather.
- **PanelBench registers with a panel once and reuses the credentials it is given for every later clone, sync and restore**, registering again only if the
  panel's broker refuses them, where each one left another client on the panel for its owner to remove.
- **A panel's passphrase is no longer written into its clone's config, an export of it, or a text field**, but kept with the panel's broker credentials in a
  file only PanelBench reads, and a clone that still carries one gives it up the next time PanelBench reads it.
- **A clone takes its size from the panel's model**, where a panel whose highest spaces were empty was cloned as a smaller one.
- **A clone's energy readings carry on from its panel's**, where they started at zero.
- **A clone keeps its panel's PCS priorities, vendor name, model, off-grid shed threshold and battery MID identity**, where it gave PanelBench's own.
- **A clone keeps its panel's network links and Wi-Fi network or the absence of one**, where a panel on Ethernet cloned as one on Wi-Fi with PanelBench's own
  network.
- **A clone's battery charges and discharges at the battery's rated power**, or 5 kW per 13.5 kWh where the battery publishes none, where every battery was
  held to 3.5 kW.
- **A clone records a breaker rating its panel does not publish as absent**, where it wrote 20 A into the config.
- **Restoring a circuit from a panel that cannot be reached says why**, where it left the circuit as it was without a word.
- **An upgraded add-on now refreshes its shipped `default_*` templates on every start**, where it kept the copies an earlier release laid down and published
  whatever firmware they named.
- **The dashboard shows a panel as islandable when any of its solar inverters is hybrid**, where only the first solar circuit listed decided it.
- **A panel's HTTP status, Homie schema endpoint and mDNS advertisement now report the same firmware version it publishes over MQTT.**
- **A cloned panel keeps the source panel's firmware version**, so a clone of a panel on a SPAN release before 202639 keeps that release's battery power sign
  and SPAN Drive charge limit.
- **A cloned panel keeps each solar inverter's vendor, model, serial number and firmware version.**
- **A cloned panel keeps its battery's model and each SPAN Drive's serial number and firmware version.**
- **A cloned panel keeps the source panel's hardware version.**
- **A cloned panel keeps the source panel's name** instead of the generic "Span Panel".
- **An imported config counts as unsaved until it is saved**, so switching panels asks before discarding it.
- **The dashboard now fetches a read-only template's weather**, where a script error on its missing location search stopped it.
- **The dashboard refuses an edit the panel would not load, says why and keeps the config as it was, and starts when the active config is one the panel
  refuses**, where such an edit was saved and the panel then failed to restart, and an add-on restart with it active left no dashboard to fix it from.
- **The dashboard's Add Entity places a new circuit on the first free space**, where it made a circuit with no space, which the panel refused.
- **The dashboard's relay control shows a locked relay however its config spells it**, where a circuit written `non-controllable`, as the shipped configs write
  it, showed `controllable` and saving its form unlocked it.
- **A solar inverter's nameplate edited in the dashboard now survives a restart and is the rating the panel both publishes and produces at**, including in a
  clone of the shipped MAIN 40 or MAIN 32 template, where the template's stale copy of the rating replaced the edit when the panel started.

## 2.5.3 — two simulated panels no longer publish over each other

**A simulated panel already added to Home Assistant has to be removed and re-added**, because its circuits get new device ids and so its circuit entities get
new unique ids.

### Fixed

- **Two simulated panels running in one add-on no longer collide on their circuits' topics**, where circuit device ids were derived from the circuit id alone
  and the shipped configs reuse ids such as `solar_inverter` across panel sizes, so each panel's readings overwrote the other's every tick.

## 2.5.2 — discovery hands over an address, not an internal alias

### Fixed

- **Discovery now gives Home Assistant the panel's address rather than an internal add-on hostname**, which Home Assistant writes over the address on a panel
  you already added and which no certificate names, so a panel added by IP stopped verifying.

## 2.5.1 — the address a client can actually verify us by

An existing install corrects itself on the next start: a stored certificate that names the wrong address is already treated as unfit and re-signed, so nothing
needs clearing by hand.

### Fixed

- **The certificate SAN and the mDNS advertisement now carry this host's own address rather than its upstream router's**, which under `host_network: true` left
  no address a client could reach the panel at and verify the certificate against.
- **Supervisor discovery entries are now removed when the add-on stops**, where the registration's identifier was silently discarded and stale entries
  accumulated across restarts.
- **The add-on image builds again**, where a dependency bump had pinned a version of the eBus SDK that the emitter's own requirements exclude, leaving the two
  unsatisfiable together.

## 2.5.0 — a fixed certificate authority, so a firmware upgrade looks like one

**The certificate authority is now shipped with the package rather than generated at startup**, and is identical to the one the simulator ships. The simulator
emulates SPAN firmware before r202633 and PanelBench emulates r202633 and later, so stopping one and starting the other rehearses a firmware upgrade on a single
panel — the hand-carried config brings the serial across, and the panel keeps its address and ports. Every install used to mint its own authority, so the swap
presented a new trust anchor and read as a panel substitution to anything pinned to the old one. A firmware upgrade does not rotate a panel's certificate
authority, and now neither does the swap.

Its SHA-256, the value Home Assistant pins and displays, is `3cf8c14a78900b8736870c95adcc931cdcb3a51bc3029c96efafd0a4cb790d97`.

**Coming from the simulator: upgrade the simulator to 1.1.0 first, then swap.** Replacing a generated authority with the shipped one raises one "SPAN Panel
certificate authority changed" repair, and doing it at the simulator's own upgrade means the swap itself raises none — which is the point of the exercise.
Swapping straight from an older simulator instead raises that one repair at the swap; it is expected, and the fingerprint it displays is the value above.

The authority's private key is committed deliberately and is not a leaked secret. It signs nothing that chains to a real panel, which mints its own authority in
firmware and is pinned per config entry, and a real panel ever reporting the fingerprint above would be conclusive evidence of tampering.

### Fixed

- **A changed advertised address or container hostname now re-signs only the server certificate**, where it used to regenerate the certificate authority along
  with it and present a pinned consumer with a trust anchor that had rotated for no reason.
- **A server certificate signed by a superseded authority is detected by signature rather than by issuer name**, which is the only way to tell two of these
  authorities apart: every authority PanelBench ever generated carries the same subject and none carries a key identifier.
- **An expired or nearly expired server certificate is re-signed at startup** instead of being served until a handshake fails against an anchor that never
  changed — a failure a pinned consumer correctly reports as retryable and then retries forever.
- **A corrupt or unreadable server certificate is replaced rather than raised out of startup**, where it previously put the add-on into a restart loop.
- **An advertised address that is not an IP address is ignored with a warning** instead of aborting certificate generation.
- **Certificate files are written atomically**, so a container killed mid-write cannot leave a truncated certificate behind.
- **The authority's private key is no longer written into the certificate directory**, and one left there by an earlier build is removed; nothing reads it, and
  it was world-readable in a directory that survives upgrades.

## 2.4.0 — the two commissioning locks a real panel publishes

`ebus-panel-sim` 0.8.0 finishes what 0.7.0 started: a SPAN panel commissions circuits with two independent locks, and both are published only as the _absence_
of a Homie `$settable` attribute. A relay-locked circuit offers no relay command; a never-backup circuit offers no shed-priority change. Neither has a value of
its own on the wire, so anything that read values alone reproduced neither — which is exactly how a clone of a real panel ended up offering controls the panel
it was cloned from does not.

### Changed

- **Locked circuits no longer advertise a relay command**: the three the shipped 40-space default commissions `non-controllable` now publish `switch/relay`
  without `$settable`, report `switch/relay-requester: CONFIGURATION` at rest instead of `NONE`, and accept no `/set`, which is what real firmware has always
  published.
- **The dashboard refuses a relay toggle on a locked circuit** and no longer offers a clickable status dot for one, where it used to answer `{"ok": true}` and
  zero the circuit's power behind a published tree saying the relay is closed and not commandable.
- **The dashboard refuses a shed-priority change on a never-backup circuit** and disables the control in the edit form, because such a circuit is commissioned
  permanently `OFF_GRID` and saving another value produced a config the panel could not start from.
- **The conformance report no longer flags a locked relay as a divergence**, since the specification makes `switch/relay` settable "when `relay-controllable`"
  and every faithful clone of a real panel was publishing a row per locked circuit for behaviour the specification requires.
- **A property the catalog marks settable unconditionally still diverges** when it is published read-only, so the narrowing is scoped to the one condition the
  specification states.

### Added

- **Cloning a panel reproduces its never-backup circuits**: a captured circuit whose `load-shed/priority` carries no `$settable` clones to `never_backup: true`
  and the clone publishes the same absence, mirroring the relay lock clones already carried.
- **A source panel that locks the priority at anything but `OFF_GRID` is contradicting itself**, so the clone keeps the published priority, drops the lock, and
  logs why rather than writing a config that cannot start.

### Fixed

- **The conformance report describes what the simulator actually publishes again**: it had credited every circuit and both lugs devices with a
  `connection/count` property the emitter stopped declaring in 0.6.0, which went unnoticed for two releases because the property never carried a value and so
  was invisible to the topic-set comparison that guards the capture.

## 2.3.0 — panels serve TLS, and say where

A simulated panel published a CA it never used. `/api/v2/certificate/ca` handed out a certificate authority, the bootstrap server listened in plaintext and
nothing else listened at all, so the anchor pointed at a door that did not exist.

That was invisible until the integration started pinning before it registers. Its flow fetches the CA over the plaintext port, then refuses to trust it unless
it validates the certificate the panel actually serves — a check with no way past, because the next thing it sends is the panel passphrase. Against a simulator
with no TLS listener the check could only fail, so setup dead-ended on `ca_leaf_mismatch` no matter what the user typed. Hardware serves both; the simulator now
does too.

### Added

- **Every panel serves its REST API over TLS as well as plaintext**, on a port 1000 above its bootstrap one (8081 -> 9081), using the same certificate bundle
  whose CA `/api/v2/certificate/ca` publishes. Both listeners share one application, so the two ports cannot answer differently. A bind failure on either now
  stops the server rather than leaving the half that bound holding its port — the caller's response to `EADDRINUSE` is to retry on the next pair, which a
  surviving listener would defeat.
- **Discovery publishes both ports.** Supervisor records carry `https_port` beside `port`, and mDNS carries an `httpsPort` TXT record beside `httpPort`. The
  ports are allocated per panel and reallocated across restarts, so this process is the only party that knows the answer; publishing it is what keeps the
  integration from asking a user to go read a number out of an add-on log. Neither is emitted for a panel on the standard ports, which is what hardware in that
  position advertises.
- **The dashboard shows the pair** (`:8081/9081`) next to each running panel, for adding a panel to Home Assistant by hand — that path has no discovery record
  to read and is asked for both numbers.

## 2.2.0 — a battery implies a MID, and PanelBench owns its config directory

Two defects with one symptom: a panel with a battery and no MID, and so nothing publishing islanding state. Reported against the add-on, where both were
reachable at once.

### Changed

- **A commissioned battery now defaults to grid-forming.** The gate used to claim less when nothing was declared, on the reasoning that not every battery backs
  the premises up. That reads as the careful choice and was not: the configs that declare nothing are the overwhelming majority — everything the flat simulator
  ever wrote, every clone taken before `grid_forming` existed, and two of this repository's own shipped defaults — so the cautious default withheld the MID from
  almost every real config and left a consumer with no islanding state and no error explaining why. A site whose battery is grid-following still says so with
  `grid_forming: false`, which is a statement someone makes knowingly rather than one thousands of existing configs make by omission.
- **The hybrid-PV inference is gone.** It could only ever answer "yes", which the default now covers, and its "no" for a non-hybrid inverter is what took the
  MID away from a grid-forming battery beside AC-coupled solar — an ordinary installation.
- **No battery, no island.** Islandability now requires an enabled BESS before anything else is consulted, so a panel that inherited `islandable: true` with no
  BESS stops claiming a capability it cannot have. This also keeps the widened default away from the _panel_ `islandable` metadata key, which unlike the MID
  gate has no battery check of its own.

### Fixed

- **`default_MAIN_16` and `default_MAIN_32` published no MID.** Both enable a battery, and a fresh install of either — nothing stale, nothing upgraded — showed
  a battery with no islanding state. Every unit test around the gate passed while this was true, because each one builds its own profile; the invariant is now
  asserted against the configs actually on disk. Both also gain the `mid_*` identity keys, so the device-registry row a consumer builds is not a blank model
  with no firmware.
- **PanelBench no longer shares a config directory with the flat simulator.** Both add-ons used `/config/span_simulator`: the slug changed in the rename and the
  path did not. Because seeding only ever creates a file that is missing, whichever add-on ran first decided what the other one loaded, permanently — a host
  that had run the flat simulator handed PanelBench a flat-era `default_MAIN_40.yaml` with no `grid_forming` and no `islandable`, and the battery published no
  MID. The directory is now `/config/panelbench`.

  Nothing is migrated. A file at the old path may have been written by either add-on and nothing distinguishes them, so copying would reintroduce the defect
  this removes. Start-up says where the old configs are and what to check before copying one back, rather than leaving them to be discovered.

## 2.1.1 — the store listing and the sidebar say what this is

No wire change. Both fixes are text a user reads before anything else, and both were left over from the flat line.

### Fixed

- **The sidebar entry reads `SPAN PanelBench`, not `SPAN Simulator`.** `panel_title` is add-on metadata the Supervisor applies from the _installed_ version, so
  unlike the store README this could not reach an existing install without a version bump — which is the whole reason this is a release rather than a text edit.
- **The App Store listing named a compatibility floor that cannot read `2.x`.** It claimed "SpanPanel/span integration version v2.0.4 or later", which shipped
  in April against the flat schema. The real floor is integration `v2.1.0`. Every earlier release reads the flat schema only and cannot read anything this
  publishes, so the old line pointed users at a version guaranteed not to work. Stated as the integration version a user actually installs and nothing else: the
  listing names one number to compare against, because collapsing two packages into one figure is how the old line went wrong in the first place. It also states
  the firmware this emulates, `r202633+`, which it had never mentioned despite that being the premise.

## 2.1.0 — the MID follows the battery, and the two generation signals agree

The first release the Supervisor will actually offer. `build-addon.yaml` has pushed an image for every `main` commit since the split, so `2.0.0` and `latest`
have been live on `ghcr.io/spanpanel/panelbench/{arch}` the whole time — but the Supervisor decides "update available" by comparing `config.yaml`'s `version`
against the installed one, and that string sat at `2.0.0` for fifty commits. Anyone already on `2.0.0` was never offered any of them. Bumping the version is
what publishes them.

The minor bump also marks a change in what this produces on the wire. A consumer that captured a `2.0.0` tree and compares it against a `2.1.0` one will see
differences, none of them a bug fix to the consumer's side.

### Fixed

- **`dataModelVersion` is published on the REST schema endpoint.** It was absent, so a consumer dispatching on the REST signal — which is what the migration
  guide's "Schema-generation detection" says to do, because the parser must exist before the first SUBSCRIBE — selected the _flat_ parser for a parent/child
  tree. It did not fail: it read every value against the wrong vocabulary and reported a clean connection. The MQTT half of the same signal was already
  published, so the two transports disagreed and nothing looked.
- **The MID follows the grid-forming BESS, not the PV inverter.** `devices/bess.md` makes MID presence the classifier for premises-segment backup and requires a
  grid-forming BESS publisher to include a MID child. The gate read the PV inverter's type instead. The two agree for a hybrid-inverter site, which is why a MID
  appeared at all, and diverge for the cases the spec cares most about: a grid-forming battery with AC-coupled PV, and a grid-forming battery with no PV — the
  canonical residential backup product, which published no MID at all. `bess.grid_forming` states it outright now; `panel_config.islandable` and a hybrid PV
  inverter still work as legacy signals, so configs written before the key keep their MID.
- **EVSE identity is the Drive's serial, not its position.** Charger node ids were positional slots, so a consumer keyed on them would re-key every charger when
  one was added or removed. Serials are lowercased to satisfy the Homie topic-id rule.
- **The four `power-flows` terms sum to zero.** The emitter published three of them in the meter's reference frame rather than the enclosure's, so a consumer
  adding them up got a residual of twice `site` instead of nothing. `site` is the fourth flow under one reference direction, not a total of the other three.
  This repository's captures are the evidence base the consumer library derives its sign convention from, so a producer that contradicted it was the more
  expensive of the two things to leave wrong. Fixed upstream and carried by the `ebus-panel-sim` pin below; `tests/conformance/test_power_flow_balance.py`
  asserts the identity on every device that publishes the node, so it cannot regress silently.
- **Declared identity is valued rather than left empty.** Eleven properties were declared and never given a value, which reaches a user as an entity stuck on
  "unknown" rather than as an entity they notice is missing. The MID went from a device-registry row with a blank model and no firmware to 8 of 8 documented
  properties, PV to 4 of 5, and every shipped circuit template now carries the device identity `r202633` documents. `status/wifi-ssid` is valued too, with a
  fallback for a config that names no SSID. Six gaps remain and none are ours to invent: the four lugs `connection/*` and circuit `connection/count` are the
  upstream issue filed as DES #30, and the PV serial is deliberately still unvalued because setting it would move the PV device id and stop `simupgrade`
  rehearsing an upgrade.
- **`connection/count` is no longer declared at all**, so it can no longer be declared-but-unvalued.

### Changed

- **Circuits default to `upstream-of-lugs`.** The old default put every circuit past the feedthrough, which made the feedthrough sum equal the whole panel and
  the two lugs devices publish byte-identical meters — indistinguishable, so a mapping that swapped them read the same either way.
- **Spec catalogs re-vendored, and the pins moved with them.** `spec/catalogs` re-synced byte-for-byte from the specification, framework `0.7` -> `0.9` and
  `power-flows` `0.2` -> `0.3`. The `power-flows` correction qualifies its own negation table — the `grid` row holds only where the service lugs are the utility
  connection point, which an upstream DER or an enclosure chain breaks — and this repository publishes nothing that moves under it, so the catalog's byte diff
  is the version string. The golden report gains 68 omissions, all `meter/shared-with-device-ids` and `switch/shared-with-device-ids`, with zero change to
  divergences, extensions, matches or violations: newer catalogs describing more surface, not the emitter regressing against any of it.
- **Dependencies are plain pins on published wheels again.** `ebus-panel-sim` `0.5.1` -> `0.6.1` and `ebus-sdk` `0.20.1` -> `0.22.0`, and the
  `[tool.uv.sources]` fork override that carried the sign fixes while they were unmerged is gone. That override had a hole worth recording: the add-on
  `Dockerfile` runs `pip install .`, and `[tool.uv.sources]` is a uv table `pip` does not read, so local runs and CI got the fork while the shipped image got
  the unfixed PyPI wheel. `0.22.0` is the newest SDK `ebus-panel-sim` 0.6.1 allows, its declared range being `>=0.20.1,<0.23`; nothing here reaches what
  `0.23.x` adds, which is a producer-side `DeviceTreeBuilder` API the emitter has not adopted.

## 2.0.0 — parent/child eBus schema, in its own repository

Published as an image but never as a version: `build-addon.yaml` pushed `2.0.0` and `latest` from the first `main` commit onward, and the version string then
stayed put, so the Supervisor had nothing to compare against and offered no update. See `2.1.0`. The version is `2.0.0` because the wire format this produces is
incompatible with everything the `1.x` line published, not because a release was imminent — no SPAN firmware publishes the v1.0 tree yet.

### Changed

- **Split from `SpanPanel/simulator` into `SpanPanel/panelbench`.** The two publish incompatible schemas and a publisher cannot hot-load a wire format the way
  `span-panel-api` hot-loads a parser, so the parent/child work could never merge back — a branch that can never merge is a fork wearing a branch's clothes. The
  flat simulator keeps its name, its repository URL and its add-on slug, so no installed add-on is disturbed. History was carried across intact rather than
  squashed.
- **Renamed throughout to `panelbench`**: the Python package, the CLI entry point, the add-on directory and slug, the container image path, and the TLS and
  discovery hostname. The add-on directory has to match the slug, and the Supervisor derives a container's Docker DNS name from it, so those move together or
  not at all.

- **The emitter publishes the parent/child (v1.0) Homie data model** instead of the flat schema. Every circuit, BESS, PV, EVSE, lugs and MID is now its own
  Homie device with its own `$description` and `$state`, rather than a namespaced node hanging off the panel. Topics move from `ebus/5/<panel>/<circuit>/<prop>`
  to `ebus/5/<circuit>/<capability>/<prop>`.
- **The package is `ebus_emitter`**, renamed from `flat_emitter` — the old name described the schema rather than the component, so it would have needed renaming
  again at the next schema change.
- **`dominant-power-source` is split**, following the upstream migration. Its identity half is the MID's read-only `grid/grid-forming-entity`; its settable half
  is the panel's `shed/asserted-islanding-state` (`NONE` / `ON_GRID` / `OFF_GRID`). The assertion now drives load-shed treatment — auto-shed runs when the
  effective islanding state is not `ON_GRID` — where previously the override reached only a published value and influenced no decision. It overrides shed
  treatment only, never physics.
- **`<circuit>/info/name` is read-only.** There is no circuit rename over eBus in v1.0, so the settable-name handler is gone. The complete settable set is four
  topics: circuit `switch/relay`, circuit `load-shed/priority`, panel `shed/asserted-islanding-state`, and EVSE `config/user-max-charge-current`.
- **`ebus-sdk` moves to 0.17.0**, which carries two fixes this depends on: a transport-free root that accepts children, and a missing client logged at `debug`
  rather than `warning` when the tree is transport-free by design.

### Added

- **`.ebus-spec.json`**, the eBus specification provenance lockfile, declaring the spec commit this repository was reconciled against and the artifacts it
  implements. CI verifies every vendored capability catalog is byte-identical to the specification at that commit, so the base copies are read-only by
  enforcement rather than convention, and reports drift against the current spec.
- **The panel publishes `info/data-model-version`**, overridable from manifest metadata so a fixture can advertise a stale or future version and exercise a
  consumer's drift detection — something real firmware cannot be asked to do on demand.

### Fixed

- **Voltage properties published with no unit.** `_to_sdk_unit` resolved through a hand-written table that mapped `"V"` to a non-existent SDK enum member; it
  now resolves by enum value.
- **`set_property_value` assigned to `Property.coerced_value`**, which is a zero-arg getter — the assignment would have replaced the method rather than setting
  a value. Unreachable in practice, since the SDK has always exposed `set_value`.

## 1.0.14 — 2026-07-31 — vendor the flat emitter

### Fixed

- **The HA add-on image could never start.** `ebus_emitter` is a hard, unconditional import (`app.py` → `emitter_adapter/runtime.py`), but the Dockerfile
  installs only `pip install --no-cache-dir .`, and the package was not a declared dependency — it is not on PyPI and was installed editable from
  `EBUS_EMITTER_PATH` by `scripts/dev-setup.sh`. The image therefore built successfully and failed at container start with
  `ModuleNotFoundError: No module named 'ebus_emitter'`. The same applied to anyone who cloned this repo and ran `uv sync` without `dev-setup.sh`. Vendoring
  removes the external dependency entirely, so both paths now work.

### Changed

- **The flat emitter is vendored at `src/panelbench/flat_emitter`**, copied from `ebus-emitter` 0.2.1 (commit `5b84de8`) — MIT, same copyright holders. The
  upstream repo has permanently diverged onto the parent/child (v1.0) Homie data model while this simulator continues to publish the flat schema, so the
  dependency delivered no upstream changes while costing path configuration, stale editable metadata, and an unsolvable distribution problem for the add-on. See
  the package docstring for full provenance.

  It also closes a correctness hazard: `clone.py` seeds energy accumulators against what this code publishes, and while the two lived in separate repos each
  side could look locally correct while jointly inverting circuit energy — which is exactly what happened. Both ends now sit in one repo under one test run.

- **The emitter's test suite came with it** (`tests/ebus_emitter/`, 154 tests), including the circuit energy reference-frame regression tests. Total suite is
  now 395 tests.

- **`scripts/dev-setup.sh` is now a thin `uv sync` wrapper** and `.env.example` no longer defines `EBUS_EMITTER_PATH`; every dependency resolves from PyPI.

- **`ebus-sdk` is pinned to `==0.1.5`** rather than the range upstream declared, so that vendoring is behaviour-neutral: 0.1.5 is what the emitter's lockfile
  resolved and what this code was tested against. Letting it float within `<0.2` resolves 0.1.10, which drops the module-level `setLevel(INFO)` on the `homie`
  logger that `tests/test_main_logging.py` guards. Raising it is a deliberate follow-up, not a side effect of moving code.

- **`[tool.ruff.lint]` now declares `ignore = ["TC001", "TC002", "TC003"]`.** The existing comment already described this ignore, but the key was never present
  — none of the simulator's own modules happened to trigger the rules, so the omission was invisible. The vendored code was authored under an identical select
  list plus this ignore.

- **`ChargeMode` is exported from the vendored package** and used to annotate the `charge_mode` derivation in `engine.py` and `emitter_adapter/runtime.py`. Both
  sites already produced only valid values; mypy could not see it while `ebus_emitter` was an `ignore_missing_imports` module and `BESSConfig` was therefore
  `Any`.

> **Version note.** This work merged as 1.0.13, the same version the circuit-energy fix below had already published. The add-on image tag is derived from
> `config.yaml`, so the second merge overwrote the first's image without changing the version — leaving anyone who had already pulled 1.0.13 on the earlier
> build with no update signal. Re-cut as 1.0.14 so Supervisor sees a change.

## 1.0.13 — 2026-07-31 — circuit energy reference frame

### Fixed

- **Clone energy seeds were read in the wrong reference frame.** `clone.py` seeded `initial_consumed_energy_wh` from a scraped panel's `imported-energy` and
  `initial_produced_energy_wh` from its `exported-energy`. The wire is enclosure-framed: `exported-energy` is energy the enclosure exported _to_ a circuit
  (normal load consumption) and `imported-energy` is energy it imported _from_ a circuit (backfeed). The two are now read the correct way round, in both the
  initial-translation path (`_translate_circuit`) and the refresh path (`update_config_from_scrape`).

  This mirrors the fix in `ebus-emitter` 0.2.1, which corrected the same inversion on the publish side. The two were previously wrong in a mutually cancelling
  way — clone read `imported-energy` into "consumed" and the emitter published "consumed" back out as `imported-energy` — so a cloned panel round-tripped its
  wire values faithfully while every value carried the wrong meaning. Correcting only one side would have broken the round-trip, so they move together.

- **Test fixtures encoded the same inversion.** `test_clone.py` gave a load circuit a rising `imported-energy` and a backfeeding solar circuit a rising
  `exported-energy`, which is the reverse of what a real panel publishes, and one fixture comment described positive `active-power` as "export" when on the wire
  it means the enclosure is importing from the circuit. Fixtures and the two energy-seeding test names now describe the enclosure frame.

### Requires

- **ebus-emitter >= 0.2.1**, which carries the matching publish-side fix. Pairing this release with an older emitter reinstates the inversion.

## 1.0.12 — 2026-07-30 — emitter live-schema alignment and abstraction

### Changed

- **Emitter schema alignment**: Adapter updated to work with emitter's live SPAN panel Homie 5 schema (flat node layout, accurate topology and properties).
- **Lugs IDs**: Updated to match emitter convention (`lugs-upstream`, `lugs-downstream`).
- **BESS/PV feeds**: Updated spec_generator to derive device feeds and metadata from circuit templates (stable circuit UUID linkage).
- **Simulator adapter**: Updated `spec_generator.py` and `runtime.py` to pass EVSE powers to emitter, set `clear_retained=True` on clone stop for graceful
  shutdown.

### Fixed

- **Dev bootstrap dependency drift**: `scripts/dev-setup.sh` installed `ebus-emitter` with a bare `uv pip install --editable`, which re-resolves the emitter's
  dependency constraints against PyPI and ignores its `uv.lock`. A fresh bootstrap pulled `ebus-sdk` 0.12.0 — whose `Device` constructor is incompatible with
  the 0.1.x API the emitter targets — and panel startup died with `AttributeError: 'NoneType' object has no attribute 'get'` in `connect_broker()`. The script
  now installs the emitter's locked runtime dependencies first, then the emitter itself with `--no-deps`, so the venv matches what the emitter pins.
- **Type safety**: Fixed mypy error in simulator runtime (`_first_feed_for_device_type`) where template_name could be None.
