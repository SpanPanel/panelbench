"""Per-clone wiring between simulator engine and emitter wire layer.

``start_clone`` builds the panel's ``PanelDefinition`` from the engine's config
(manifest, optional native BESS, load-shedding policy), instantiates an
``Emitter`` from it, opens the per-clone MQTT client, runs the cold-start
lifecycle, and returns a ``CloneRuntime`` the simulator's panel instance holds
across ticks.

``publish_tick`` collects the engine's per-circuit signed power into a
``TickInputs`` and hands it to ``Emitter.publish_tick``. The emitter does the
rest: BESS dispatch, load shedding, energy integration, panel meter aggregation,
diff publication. /set commands are handled by the emitter's internal default
handlers (no producer-side setter wiring needed); the broker link routes each
command to the handler the SDK subscribed with."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

import aiomqtt

# Not re-exported from the package root, unlike every other name above.
from ebus_panel_sim import (
    BESSCommunication,
    BESSConfig,
    DeviceManifest,
    EbusPanelSnapshot,
    Emitter,
    MqttDeviceTransport,
    PanelEnvelopeTick,
    SetterRegistry,
    TickInputs,
)

from panelbench.batteries import is_battery_list
from panelbench.const import DEFAULT_WIFI_SSID
from panelbench.emitter_adapter.broker_link import BrokerLink
from panelbench.emitter_adapter.definition import (
    bess_config,
    bess_configs,
    build_definition,
    construct_emitter,
)
from panelbench.emitter_adapter.instance_ids import (
    circuit_device_id,
    evse_device_id,
    panel_device_id,
)
from panelbench.emitter_adapter.spec_generator import circuits_for_device_type
from panelbench.emitter_adapter.transport import LoopBoundTransport

if TYPE_CHECKING:
    from panelbench.config_types import (
        BESSConfigYAML,
        BrokerConfigYAML,
        SimulationConfig,
    )
    from panelbench.engine import DynamicSimulationEngine


@dataclass(frozen=True, slots=True)
class BrokerConnection:
    """Broker connection parameters threaded through clone start-up.

    A frozen dataclass so the same connection profile can be safely
    reused across panels (and across future second-emitter scenarios
    such as a separate BESS or PV emitter on the same broker)."""

    host: str
    port: int
    username: str | None = None
    password: str | None = None
    ca_cert_path: str | None = None


@dataclass(slots=True)
class CloneRuntime:
    engine: DynamicSimulationEngine
    manifest: DeviceManifest
    setters: SetterRegistry
    transport: MqttDeviceTransport
    emitter: Emitter
    uuid_to_circuit_id: dict[str, str]
    mqtt: BrokerLink | None = None
    """The broker link, when this runtime opened one.

    ``None`` when a transport was injected: whoever supplied it owns its
    lifecycle, which is the same rule the SDK follows for an injected client."""


def published_device_ids(engine: DynamicSimulationEngine) -> frozenset[str]:
    """Every device id the panel *engine* runs would publish, its own serial first
    among them: what another panel on the same broker must not publish too."""
    return frozenset(d.instance_id for d in build_definition(engine.config).manifest.instances)


def bess_configs_from_engine(engine: DynamicSimulationEngine) -> tuple[BESSConfig, ...]:
    """The emitter-side BESSConfig of each battery the engine's loaded config enables
    now, in config order; none when it enables none."""
    return bess_configs(engine.config)


def update_bess_config_live(runtime: CloneRuntime, bess_yaml: BESSConfigYAML) -> bool:
    """Apply a fresh BESS config to a running emitter without restart, or say it
    cannot be.

    Mutates the engine's loaded config so subsequent reads see the new
    values, rebuilds the emitter-side ``BESSConfig`` from the YAML, and
    swaps it on the emitter (SOC/SOE state is preserved across the swap).

    Returns False, changing nothing, unless the change keeps the battery the emitter
    was started with, coupled as it was. The emitter builds its batteries at start and
    takes PV only for one it started hybrid, so a battery the change enables,
    disables or renames, or makes hybrid or ac-coupled, needs the panel restarted on
    the saved config instead. So does any change to a panel running several
    batteries, which its YAML lists: *bess_yaml* is the one battery the dashboard
    edits, and would replace them all.
    """
    if is_battery_list(runtime.engine.config):
        return False
    battery = bess_config(runtime.engine.serial_number, bess_yaml)
    hybrid = bess_yaml.get("inverter_type") == "hybrid"
    started = _started_batteries(runtime.manifest)
    if battery is None or started.get(battery.instance_id) is not hybrid:
        return False
    runtime.engine.config["bess"] = bess_yaml
    runtime.emitter.update_bess_config(battery)
    return True


def _started_batteries(manifest: DeviceManifest) -> dict[str, bool]:
    """The batteries the emitter was started with, each mapped to whether it is
    hybrid, which the emitter takes PV for."""
    return {
        battery.instance_id: battery.metadata.get("inverter-type") == "hybrid"
        for battery in manifest.of_class("bess")
    }


def _resolve_broker(
    config_broker: BrokerConfigYAML,
    fallback: BrokerConnection | None,
) -> BrokerConnection:
    """Combine YAML ``broker:`` overrides with the app-supplied fallback.

    The YAML section takes precedence (a clone can pin its own broker);
    fields it omits fall through to *fallback*; missing fallback values
    use sensible defaults (127.0.0.1:1883 anonymous, no TLS).
    """
    fb_host = fallback.host if fallback is not None else "127.0.0.1"
    fb_port = fallback.port if fallback is not None else None
    fb_user = fallback.username if fallback is not None else None
    fb_pass = fallback.password if fallback is not None else None
    fb_ca = fallback.ca_cert_path if fallback is not None else None

    host = config_broker.get("host") or fb_host
    raw_port = config_broker.get("port") if config_broker.get("port") is not None else fb_port
    port = int(raw_port) if raw_port is not None else 1883
    username = config_broker.get("username") or fb_user
    password = config_broker.get("password") or fb_pass
    ca_cert_path = config_broker.get("ca_cert_path") or fb_ca
    return BrokerConnection(
        host=host,
        port=port,
        username=username,
        password=password,
        ca_cert_path=ca_cert_path,
    )


async def start_clone(
    engine: DynamicSimulationEngine,
    *,
    broker: BrokerConnection | None = None,
    transport: MqttDeviceTransport | None = None,
) -> CloneRuntime:
    """Assemble the emitter for ``engine``: build its definition, open MQTT,
    run lifecycle. Returns a runtime the panel holds across ticks.

    Broker connection precedence (highest first):
        1. ``broker:`` section in the YAML config (config explicitness wins).
        2. The supplied ``broker`` fallback (typically constructed once by
           ``SimulatorApp`` from CLI/env).
        3. Default 127.0.0.1:1883 anonymous (no TLS).

    ``transport`` substitutes the MQTT client, and when given no broker is
    resolved or connected. It exists so a capture can be taken through this
    function rather than beside it: a script that reassembled the emitter itself
    would be a second, quietly diverging copy of the wiring below, and a capture
    is only worth anything if it went through the same assembly a real panel
    does. Its lifecycle stays with whoever supplied it — the same rule the SDK
    applies to an injected client, and the reason ``MqttDeviceTransport`` has no
    ``start`` or ``stop``."""
    definition = build_definition(engine.config)
    manifest = definition.manifest

    uuid_to_circuit_id = {
        circuit_device_id(engine.config, c): c["id"] for c in engine.config["circuits"]
    }

    setters = SetterRegistry()

    # The will rides the CONNECT packet, so it has to be registered on the client
    # before it connects — earlier than there is an Emitter to ask, which is why
    # `lwt_settings` is a staticmethod over the manifest. The qos and retain
    # defaults match what the SDK's own client applies to the same descriptor.
    lwt = Emitter.lwt_settings(manifest)

    link: BrokerLink | None = None
    if transport is None:
        broker_cfg: BrokerConfigYAML = engine.config.get("broker") or {}
        resolved = _resolve_broker(broker_cfg, broker)
        link = BrokerLink(
            host=resolved.host,
            port=resolved.port,
            client_id=f"span-sim-{engine.serial_number}",
            username=resolved.username,
            password=resolved.password,
            will=aiomqtt.Will(
                topic=lwt["topic"],
                payload=lwt["payload"],
                qos=0,
                retain=True,
            ),
            ca_cert_path=resolved.ca_cert_path,
        )
        await link.connect()
        loop_bound = LoopBoundTransport(
            publish=link.publish,
            subscribe=link.subscribe,
            unsubscribe=link.unsubscribe,
            connected=link.is_connected,
        )
        loop_bound.start()
        transport = loop_bound

    try:
        emitter = construct_emitter(definition, setters, transport)
        # Synchronous, and returns immediately for an injected client rather than
        # polling is_connected for the connect timeout: the SDK never starts a client
        # it did not build, so nothing would change during the wait.
        emitter.start()
    except BaseException:
        # The link supervises itself, so one left open here would keep reconnecting
        # for a panel that never started. What construction had already queued is
        # drained first, so a panel that fails here can leave part of its tree
        # retained; the emitter has no ungraceful stop to withdraw it with.
        if link is not None:
            if isinstance(transport, LoopBoundTransport):
                await transport.aclose()
            await link.disconnect()
        raise
    if link is not None:
        # Built after the link because constructing it publishes the tree. The SDK
        # wires this itself only for a client it builds, and leaves it to whoever
        # injects one (`Emitter.republish_tree`): without it, a broker that comes
        # back empty gets a few topics a tick and never a `$description`.
        link.on_reconnect(emitter.republish_tree)

    runtime = CloneRuntime(
        engine=engine,
        manifest=manifest,
        setters=setters,
        transport=transport,
        emitter=emitter,
        uuid_to_circuit_id=uuid_to_circuit_id,
        mqtt=link,
    )

    return runtime


async def publish_tick(runtime: CloneRuntime) -> EbusPanelSnapshot:
    """Collect the engine's current per-tick driving signal into ``TickInputs``
    and hand it to the emitter for publication."""
    raw = await runtime.engine.get_tick_inputs()
    tick = TickInputs(
        current_time=raw.current_time,
        grid_online=raw.grid_online,
        circuits=raw.circuits,
        evse=_evse_tick_inputs(runtime.engine.config, raw.circuits),
        envelope=_panel_envelope(runtime.engine.config),
        bess_communication=_bess_communication(runtime.engine, raw.bess_link),
        bess_pv=_bess_pv(runtime, raw.bess_pv),
        pv=raw.pv,
    )
    return runtime.emitter.publish_tick(tick)


def _bess_communication(
    engine: DynamicSimulationEngine, link: BESSCommunication
) -> dict[str, BESSCommunication]:
    """The link keyed by each battery the engine's config enables now: the panel's
    one requested link health, which each of its batteries reports.

    Empty without one, because the emitter refuses a tick that names a battery it
    was not configured with, and a battery left out of the tick reads as ``OK``.
    Keyed from the live config rather than the emitter, so a battery disabled
    mid-run stops receiving the link on the next tick.
    """
    return {battery.instance_id: link for battery in bess_configs_from_engine(engine)}


def _bess_pv(runtime: CloneRuntime, arrays: dict[str, float]) -> dict[str, float]:
    """Each hybrid battery's own array production, from the engine's *arrays* keyed by
    each battery its config enables now, where the emitter started that battery
    hybrid. Empty for any other, which the emitter refuses to give PV, and with none.
    The engine produces nothing for a battery its config does not make hybrid."""
    started = _started_batteries(runtime.manifest)
    return {battery: watts for battery, watts in arrays.items() if started.get(battery)}


async def stop_clone(runtime: CloneRuntime, *, graceful: bool = True) -> None:
    """Tear down, letting the loop turn before the client goes away.

    ``stop`` queues the root's final ``$state`` through the transport and cannot
    flush it: the SDK's publish path is synchronous and this transport is backed
    by an async client. Closing the client in the same breath drops that state and
    leaves consumers looking at a retained tree that still says ``ready``. So the
    transport is drained first, and only then is the connection closed.
    """
    try:
        runtime.emitter.stop(graceful=graceful, clear_retained=True)
    finally:
        if isinstance(runtime.transport, LoopBoundTransport):
            await runtime.transport.aclose()
        if runtime.mqtt is not None:
            await runtime.mqtt.disconnect()


def _panel_envelope(config: SimulationConfig) -> PanelEnvelopeTick:
    """Panel-envelope facts the emitter cannot derive from circuit physics.

    The links come from the config, which a clone fills from its panel;
    ``PanelEnvelopeTick``'s defaults (links up) stand for a config that names none.
    The door and cloud state are always the envelope's own (door closed, cloud
    connected): live state the emulator simulates, not configuration.

    The SSID is here rather than in the manifest because the emitter resolves
    ``status/wifi-ssid`` from ``snapshot.status.wifi_ssid``, which it fills from
    this envelope — ``status`` is per-tick state, not identity. It has to be
    supplied: the enclosure profile declares the property, ``status/wifi``
    reports the interface up, and the envelope's own default is ``None``, so
    leaving it unset publishes a declaration a consumer waits on forever. Unless
    Wi-Fi is down, or the config names no network, as a clone of a panel on
    Ethernet does: then there is no SSID to publish, as on that panel.
    """
    panel = config["panel_config"]
    wifi = panel.get("wifi_link", True)
    ssid = panel.get("wifi_ssid", DEFAULT_WIFI_SSID if wifi else None)
    defaults = PanelEnvelopeTick()
    return PanelEnvelopeTick(
        wlan_link=wifi,
        eth0_link=panel.get("ethernet_link", defaults.eth0_link),
        wifi_ssid=None if ssid is None else str(ssid),
    )


def _evse_tick_inputs(
    config: SimulationConfig,
    circuit_powers: dict[str, float],
) -> dict[str, float]:
    """Mirror EVSE feed-circuit power into TickInputs.evse.

    The emitter uses circuit powers for panel aggregation and EVSE powers for
    EVSE device status/energy. Real panels link the EVSE node to its feed
    circuit via the ``feed`` property, so the simulator derives the same link
    from every circuit template tagged ``device_type: evse`` unless explicitly
    configured to one feed.
    """
    evse_cfg = config.get("evse")
    explicit_feed: str | None = None
    if evse_cfg is not None:
        raw_feed = evse_cfg.get("feed")
        explicit_feed = str(raw_feed) if raw_feed else None

    panel_id = panel_device_id(config)
    feeds = [explicit_feed] if explicit_feed else _feeds_for_device_type(config, "evse")
    return {
        evse_device_id(panel_id, evse_cfg, idx): circuit_powers.get(feed, 0.0)
        for idx, feed in enumerate(feeds, start=1)
        if feed is not None
    }


def _first_feed_for_device_type(config: SimulationConfig, device_type: str) -> str | None:
    feeds = _feeds_for_device_type(config, device_type)
    return feeds[0] if feeds else None


def _feeds_for_device_type(config: SimulationConfig, device_type: str) -> list[str]:
    """The device ids of the circuits feeding *device_type* devices, from the one list
    the manifest builds them from (``spec_generator.circuits_for_device_type``)."""
    # Read from the config being walked, not from a serial handed in beside it: a
    # feed id must be the id the *owner* of these circuits publishes, and taking
    # both from one mapping is what makes that true by construction.
    return [
        circuit_device_id(config, circuit)
        for circuit in circuits_for_device_type(config, device_type)
    ]
