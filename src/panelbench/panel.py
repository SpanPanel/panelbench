"""PanelInstance — wraps a single ``DynamicSimulationEngine`` plus its emitter
runtime. The tick loop calls ``emitter_runtime.publish_tick`` which collects the
engine's per-circuit signed power into ``TickInputs``; the emitter resolves BESS
dispatch, relay state, energy integration, panel meter aggregation, and
publishes the resulting snapshot."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from typing import TYPE_CHECKING

from panelbench.emitter_adapter import runtime as emitter_runtime
from panelbench.engine import DynamicSimulationEngine
from panelbench.firmware import panel_firmware_version
from panelbench.hardware import proves_proximity, status_hardware_version
from panelbench.panel_models import panel_model
from panelbench.registration_limit import RegistrationLimit, registration_limit

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path
    from typing import Any

    from ebus_panel_sim import EbusBatterySnapshot

    from panelbench.config_types import BESSConfigYAML
    from panelbench.emitter_adapter.runtime import BrokerConnection, CloneRuntime
    from panelbench.recorder import RecorderDataSource

_LOGGER = logging.getLogger(__name__)


class DuplicateSerialError(ValueError):
    """A panel's serial is already running from another config.

    The two would publish over each other's topics and take each other's broker
    client id, each takeover publishing the other's will, for as long as both ran.
    """


class SharedDeviceError(ValueError):
    """A panel's devices are already published by another running panel.

    A real panel has a broker of its own, so nothing scopes a hardware 3.0 panel's
    circuits before release 202645 to it: they are ``circuit-<n>``. Two such panels
    on PanelBench's one broker would claim each other's circuits' topics.
    """


class PanelInstance:
    """A single simulated panel: engine + emitter, with its own tick loop."""

    def __init__(
        self,
        config_path: Path,
        *,
        tick_interval: float = 1.0,
        recorder: RecorderDataSource | None = None,
        broker: BrokerConnection | None = None,
    ) -> None:
        self._config_path = config_path
        self._tick_interval = tick_interval
        self._recorder = recorder
        # App-level broker connection. Used when the YAML config doesn't carry
        # its own broker section (the typical case — clones share the simulator
        # process's MQTT broker).
        self._broker = broker

        self._engine: DynamicSimulationEngine | None = None
        self._runtime: CloneRuntime | None = None
        self._tick_task: asyncio.Task[None] | None = None
        self._running = False

    @property
    def config_path(self) -> Path:
        return self._config_path

    @property
    def serial_number(self) -> str:
        if self._engine is None:
            msg = "Panel not initialised — call start() first"
            raise RuntimeError(msg)
        return self._engine.serial_number

    @property
    def total_tabs(self) -> int:
        if self._engine is None:
            msg = "Panel not initialised — call start() first"
            raise RuntimeError(msg)
        return self._engine.total_tabs

    @property
    def firmware_version(self) -> str:
        if self._engine is None:
            msg = "Panel not initialised — call start() first"
            raise RuntimeError(msg)
        return panel_firmware_version(self._engine.config)

    @property
    def model(self) -> str:
        """The model this panel reports, over MQTT and mDNS alike."""
        if self._engine is None:
            msg = "Panel not initialised — call start() first"
            raise RuntimeError(msg)
        return panel_model(self._engine.config)

    @property
    def registration_limit(self) -> RegistrationLimit | None:
        """How often a client may register with this panel, or None for no limit."""
        if self._engine is None:
            msg = "Panel not initialised — call start() first"
            raise RuntimeError(msg)
        return registration_limit(self._engine.config["panel_config"])

    @property
    def proves_proximity(self) -> bool:
        """Whether this panel's status endpoint reports proximity proven."""
        if self._engine is None:
            msg = "Panel not initialised — call start() first"
            raise RuntimeError(msg)
        return proves_proximity(self._engine.config)

    @property
    def status_hardware_version(self) -> str | None:
        """``hardwareVersion`` for this panel's status endpoint; None before release 202639."""
        if self._engine is None:
            msg = "Panel not initialised — call start() first"
            raise RuntimeError(msg)
        return status_hardware_version(self._engine.config)

    @property
    def is_running(self) -> bool:
        return self._running

    @property
    def engine(self) -> DynamicSimulationEngine | None:
        return self._engine

    @property
    def runtime(self) -> CloneRuntime | None:
        return self._runtime

    @property
    def device_ids(self) -> frozenset[str]:
        """Every device id the running panel publishes, its serial among them; none
        before it starts."""
        if self._runtime is None:
            return frozenset()
        return frozenset(d.instance_id for d in self._runtime.manifest.instances)

    # ------------------------------------------------------------------
    # Battery state accessors — read-through to the emitter's last snapshot.
    # The simulator no longer models BESS state; the emitter's BESSDevice owns
    # SOC/SOE and active power, and writes them into snapshot.battery on every
    # publish. These helpers give the dashboard / HA-API a stable read path.
    # ------------------------------------------------------------------

    @property
    def has_battery(self) -> bool:
        if self._engine is None:
            return False
        return self._engine.has_battery

    @property
    def soc_percentage(self) -> float | None:
        """The panel's batteries' charge together (``_combined_soc_pct``)."""
        return _combined_soc_pct(self._last_batteries())

    @property
    def battery_active_power_w(self) -> float:
        """Every battery's active power together. Positive = discharging, negative =
        charging."""
        return sum(battery.active_power_w for battery in self._last_batteries())

    def _last_batteries(self) -> list[EbusBatterySnapshot]:
        """Each battery in the emitter's last snapshot, keyed there by ``instance_id``;
        none before the first."""
        if self._runtime is None:
            return []
        last = self._runtime.emitter.last_snapshot
        if last is None:
            return []
        return list(last.battery.values())

    def get_power_summary(self) -> dict[str, Any] | None:
        """Power summary in the legacy shape dashboard / HA-API consumers expect.

        Live values (grid, pv, battery, consumption, SOC, battery link) are
        sourced from the emitter's last snapshot — the authoritative
        post-redesign location for panel state. The engine still owns the
        static envelope (grid_online flag, configured battery presence,
        shed/override sets, recorder bounds, clock acceleration, timezone, soc
        threshold)."""
        if self._engine is None:
            return None
        summary = self._engine.get_power_summary()
        snap = self._runtime.emitter.last_snapshot if self._runtime is not None else None
        if snap is not None:
            summary["grid_w"] = round(snap.meter.instant_grid_power_w, 1)
            summary["pv_w"] = round(snap.power_flows.pv or 0.0, 1)

            # Battery is a dict keyed by instance_id, one entry per battery the panel
            # publishes; the summary shows them together.
            batteries = list(snap.battery.values())
            if batteries:
                # Sign flip from emitter → SPAN dashboard convention:
                # emitter ``active_power_w`` is positive = discharging, negative = charging.
                # SPAN dashboards / HA-API consumers expect positive = charging
                # (panel→battery), negative = discharging (battery→panel). See SPAN
                # hardware sign convention reference in SpanPanel/span#184.
                summary["battery_w"] = round(-sum(b.active_power_w for b in batteries), 1)
                soc = _combined_soc_pct(batteries)
                summary["soc_pct"] = round(soc, 1) if soc is not None else None
                # What the wire published, which is what a consumer sees; the
                # engine's own value is only what was asked for. Each battery
                # carries the panel's one requested link, so any not OK is it.
                summary["bess_link"] = next(
                    (b.communication for b in batteries if b.communication not in (None, "OK")),
                    "OK",
                )
            else:
                summary["battery_w"] = 0.0
                summary["soc_pct"] = None

            summary["consumption_w"] = round(snap.power_flows.site or 0.0, 1)
        return summary

    def update_bess_config(self, bess_yaml: BESSConfigYAML) -> bool:
        """Apply a fresh BESS configuration mid-run (e.g. dashboard edit). The
        emitter's BESSDevice swaps configs; SOC/SOE state persists across the
        swap, the change takes effect on the next published tick. False when the
        change needs a restart instead (``update_bess_config_live``)."""
        if self._runtime is None:
            msg = "Panel not initialised — call start() first"
            raise RuntimeError(msg)
        return emitter_runtime.update_bess_config_live(self._runtime, bess_yaml)

    async def start(self, *, running: Mapping[str, Path] | None = None) -> str:
        """Load the config, connect, publish the first tick and start ticking.

        *running* maps each device id the panels already running publish, their
        serials among them, to its panel's config; a config publishing one of them is
        refused before anything connects.

        Raises:
            DuplicateSerialError: the config's serial is already running.
            SharedDeviceError: another of its devices' ids is already published.
        """
        engine = DynamicSimulationEngine(
            config_path=self._config_path,
            recorder=self._recorder,
        )
        await engine.initialize_async()
        running = running or {}
        other = running.get(engine.serial_number)
        if other is not None:
            msg = (
                f"{self._config_path.name} was not started: serial {engine.serial_number} "
                f"is already running from {other.name}; give it its own "
                "panel_config.serial_number, or stop that panel first"
            )
            raise DuplicateSerialError(msg)
        shared = sorted(emitter_runtime.published_device_ids(engine) & running.keys())
        if shared:
            owners = ", ".join(sorted({running[device_id].name for device_id in shared}))
            named = ", ".join(shared[:4]) + (", …" if len(shared) > 4 else "")
            msg = (
                f"{self._config_path.name} was not started: {owners} already publishes "
                f"its devices {named} on this broker, as hardware 3.0 panels before "
                "release 202645 name their circuits under no serial; stop that panel first"
            )
            raise SharedDeviceError(msg)
        self._engine = engine

        self._runtime = await emitter_runtime.start_clone(
            engine,
            broker=self._broker,
        )
        try:
            await emitter_runtime.publish_tick(self._runtime)
        except BaseException:
            # The runtime's broker link reconnects by itself, so one nobody stops
            # would hold this panel's client id for the life of the process.
            runtime, self._runtime = self._runtime, None
            await emitter_runtime.stop_clone(runtime, graceful=True)
            raise

        self._running = True
        self._tick_task = asyncio.create_task(
            self._tick_loop(),
            name=f"tick-{engine.serial_number}",
        )

        _LOGGER.info(
            "Panel %s started (config=%s)",
            engine.serial_number,
            self._config_path.name,
        )
        return engine.serial_number

    async def stop(self, *, graceful: bool = True) -> None:
        self._running = False

        if self._tick_task is not None:
            self._tick_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._tick_task
            self._tick_task = None

        if self._runtime is not None:
            try:
                await emitter_runtime.stop_clone(self._runtime, graceful=graceful)
            except Exception:
                _LOGGER.exception("Error stopping emitter runtime")
            self._runtime = None

        serial = self._engine.serial_number if self._engine else "unknown"
        self._engine = None
        _LOGGER.info("Panel %s stopped", serial)

    async def reload(self) -> str:
        _LOGGER.info("Reloading panel from %s", self._config_path.name)
        await self.stop()
        return await self.start()

    async def _tick_loop(self) -> None:
        assert self._engine is not None
        assert self._runtime is not None

        while self._running:
            await asyncio.sleep(self._tick_interval)
            try:
                await emitter_runtime.publish_tick(self._runtime)
            except Exception:
                _LOGGER.exception("Tick publish failed for %s", self._engine.serial_number)


def _combined_soc_pct(batteries: list[EbusBatterySnapshot]) -> float | None:
    """The charge of *batteries* together, as a percentage: one battery's own, and
    several's each weighted by its capacity, or None unless every one reports both."""
    if len(batteries) == 1:
        return batteries[0].soe_percentage
    weighted = [
        (battery.soe_percentage, battery.nameplate_capacity_kwh)
        for battery in batteries
        if battery.soe_percentage is not None and battery.nameplate_capacity_kwh
    ]
    if not batteries or len(weighted) != len(batteries):
        return None
    capacity = sum(kwh for _, kwh in weighted)
    return sum(pct * kwh for pct, kwh in weighted) / capacity
