"""Moteur principal Phase 2 : COV + polling borné, WriteGuard /set et HA Discovery."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from bacnet2mqtt.bacnet_ip import BacnetIpTransport
from bacnet2mqtt.config import BridgeConfig, DeviceConfig, DeviceProfile
from bacnet2mqtt.mqtt_client import HaMqttMapper
from bacnet2mqtt.profiles import (
    HaPointMetadata,
    match_rule,
    resolve_ha_metadata,
    should_exclude_object,
    transform_value,
)
from bacnet2mqtt.transport import BacnetPointValue
from bacnet2mqtt.write_guard import WriteRejectedError, validate_write

logger = logging.getLogger("bacnet2mqtt.engine")


@dataclass
class DiscoveredPoint:
    """Point BACnet retenu après filtrage par le profil."""

    object_id: str
    object_name: str
    raw_unit: str | None
    state_text: list[str] | None
    metadata: HaPointMetadata
    rule: Any = None
    exposed: bool = True
    last_value: Any = None
    last_raw_value: Any = None
    last_source: str | None = None
    last_updated: str | None = None


@dataclass
class DeviceRuntime:
    """État d'exécution d'un automate BACnet suivi par le bridge."""

    config: DeviceConfig
    address: str
    profile: DeviceProfile | None
    points: list[DiscoveredPoint] = field(default_factory=list)
    points_by_slug: dict[str, DiscoveredPoint] = field(default_factory=dict)
    cov_active: bool = False
    last_poll_ok: bool = False


class BridgeEngine:
    """Coordonne le transport BACnet/IP, COV, WriteGuard et la publication vers MQTT."""

    def __init__(
        self,
        cfg: BridgeConfig,
        transport: BacnetIpTransport,
        mapper: HaMqttMapper,
    ) -> None:
        self._cfg = cfg
        self._transport = transport
        self._mapper = mapper
        self._runtimes: dict[str, DeviceRuntime] = {}
        self._stop_event = asyncio.Event()

    @property
    def runtimes(self) -> dict[str, DeviceRuntime]:
        return self._runtimes

    async def initialize_device(self, dev_cfg: DeviceConfig) -> DeviceRuntime:
        """Résout l'adresse, lit l'inventaire, applique le profil et tente COV."""
        profile = self._cfg.profiles.get(dev_cfg.profile)
        address = dev_cfg.ip
        if not address:
            discovered = await self._transport.discover()
            match = next((d for d in discovered if d["device_id"] == dev_cfg.device_id), None)
            if not match:
                raise RuntimeError(f"Appareil BACnet {dev_cfg.device_id} introuvable par Who-Is")
            address = match["address"]

        object_ids = await self._transport.read_object_list(address, dev_cfg.device_id)
        supports_rpm = profile.supports_rpm if profile else True
        batch_size = profile.rpm_batch_size if profile else 20

        points: list[DiscoveredPoint] = []
        points_by_slug: dict[str, DiscoveredPoint] = {}
        for obj_id in object_ids:
            obj_name = str(await self._transport.read_property(address, obj_id, "objectName") or obj_id)
            if should_exclude_object(obj_name, profile):
                continue

            raw_unit: str | None = None
            state_text: list[str] | None = None
            obj_type = obj_id.split(",", 1)[0]
            if obj_type.startswith("analog"):
                try:
                    raw_unit = await self._transport.read_property(address, obj_id, "units")
                except Exception:  # noqa: BLE001 - certains automates n'exposent pas units
                    raw_unit = None
            elif obj_type.startswith(("multiState", "multi-state")):
                try:
                    st = await self._transport.read_property(address, obj_id, "stateText")
                    if isinstance(st, list):
                        state_text = [str(x) for x in st]
                except Exception:  # noqa: BLE001 - stateText optionnel selon l'automate
                    state_text = None

            rule = match_rule(obj_id, obj_name, profile)
            meta = resolve_ha_metadata(
                obj_id,
                obj_name,
                raw_unit=raw_unit,
                rule=rule,
                state_text=state_text,
            )
            pt = DiscoveredPoint(
                object_id=obj_id,
                object_name=obj_name,
                raw_unit=raw_unit,
                state_text=state_text,
                metadata=meta,
                rule=rule,
            )
            points.append(pt)
            points_by_slug[meta.point_slug] = pt

        runtime = DeviceRuntime(
            config=dev_cfg,
            address=address,
            profile=profile,
            points=points,
            points_by_slug=points_by_slug,
        )
        self._runtimes[dev_cfg.slug] = runtime

        for climate in dev_cfg.climates:
            await self._mapper.publish_climate(
                device_slug=dev_cfg.slug,
                device_name=dev_cfg.slug,
                device_id=dev_cfg.device_id,
                climate=climate,
            )

        if profile is None or profile.supports_cov:
            await self._setup_cov(runtime)

        logger.info(
            "Appareil '%s' (%s) initialisé : %d/%d objets retenus (COV=%s, RPM=%s, batch=%d)",
            dev_cfg.slug,
            address,
            len(points),
            len(object_ids),
            runtime.cov_active,
            supports_rpm,
            batch_size,
        )
        return runtime

    async def _record_and_publish(
        self,
        runtime: DeviceRuntime,
        pt: DiscoveredPoint,
        raw_val: Any,
        source: str,
    ) -> Any:
        """Transforme, mémorise l'état live et publie sur MQTT si le point est exposé."""
        val = transform_value(raw_val, pt.rule, state_text=pt.state_text)
        pt.last_value = val
        pt.last_raw_value = raw_val
        pt.last_source = source
        pt.last_updated = datetime.now(UTC).isoformat()
        if pt.exposed:
            await self._mapper.publish_point(
                device_slug=runtime.config.slug,
                device_name=runtime.config.slug,
                device_id=runtime.config.device_id,
                point=pt.metadata,
                value=val,
                raw_value=raw_val,
                source=source,
            )
        return val

    def set_point_exposed(self, device_slug: str, point_slug: str, exposed: bool) -> DiscoveredPoint:
        """Active ou désactive l'exposition d'un point vers MQTT / HA."""
        runtime = self._runtimes.get(device_slug)
        if runtime is None:
            raise KeyError(f"Appareil '{device_slug}' inconnu")
        pt = runtime.points_by_slug.get(point_slug)
        if pt is None:
            raise KeyError(f"Point '{point_slug}' inconnu")
        pt.exposed = exposed
        return pt

    async def write_point_from_ui(self, device_slug: str, point_slug: str, payload: str) -> Any:
        """Écrit une commande depuis l'UI Web via WriteGuard et retourne la valeur relue."""
        runtime = self._runtimes.get(device_slug)
        if runtime is None:
            raise KeyError(f"Appareil '{device_slug}' inconnu")
        pt = runtime.points_by_slug.get(point_slug)
        if pt is None:
            raise KeyError(f"Point '{point_slug}' inconnu")

        cmd = validate_write(
            object_id=pt.object_id,
            payload=payload,
            rule=pt.rule,
            profile=runtime.profile,
            state_text=pt.state_text,
        )
        await self._transport.write_property(
            runtime.address,
            cmd.object_id,
            cmd.raw_value,
            priority=cmd.priority,
        )
        fresh_raw = await self._transport.read_property(runtime.address, pt.object_id, "presentValue")
        return await self._record_and_publish(runtime, pt, fresh_raw, source="write")

    async def rescan_device(self, device_slug: str) -> DeviceRuntime:
        """Relance la découverte d'objets pour un appareil configuré."""
        runtime = self._runtimes.get(device_slug)
        if runtime is None:
            raise KeyError(f"Appareil '{device_slug}' inconnu")
        return await self.initialize_device(runtime.config)

    async def _setup_cov(self, runtime: DeviceRuntime) -> None:
        """Tente l'abonnement COV par point (analog/binary) ; les autres restent en polling."""
        subscribed = 0
        for pt in runtime.points:
            if not pt.object_id.startswith(("analog", "binary")):
                continue

            async def _on_cov(pv: BacnetPointValue, point: DiscoveredPoint = pt) -> None:
                await self._record_and_publish(runtime, point, pv.value, source="cov")

            try:
                await self._transport.subscribe_cov(
                    runtime.address,
                    pt.object_id,
                    runtime.config.cov_lifetime_s,
                    _on_cov,
                )
                subscribed += 1
            except Exception as exc:  # noqa: BLE001 - repli polling si COV non supporté sur ce point
                logger.debug(
                    "COV indisponible sur '%s/%s' (%s) : conservé en polling",
                    runtime.config.slug,
                    pt.object_id,
                    exc,
                )

        runtime.cov_active = subscribed > 0

    async def handle_mqtt_command(self, topic: str, payload: str) -> bool:
        """Traite un message MQTT <base>/<device_slug>/<point_slug>/set via WriteGuard."""
        parts = topic.split("/")
        if len(parts) != 4 or parts[0] != self._cfg.mqtt.base_topic or parts[3] != "set":
            return False

        device_slug, point_slug = parts[1], parts[2]
        runtime = self._runtimes.get(device_slug)
        if runtime is None:
            logger.warning("Commande /set ignorée : appareil '%s' inconnu", device_slug)
            return False

        pt = runtime.points_by_slug.get(point_slug)
        if pt is None:
            logger.warning("Commande /set ignorée : point '%s/%s' inconnu", device_slug, point_slug)
            return False

        try:
            cmd = validate_write(
                object_id=pt.object_id,
                payload=payload,
                rule=pt.rule,
                profile=runtime.profile,
                state_text=pt.state_text,
            )
        except WriteRejectedError as exc:
            logger.warning("Écriture refusée sur %s/%s : %s", device_slug, point_slug, exc)
            return False

        await self._transport.write_property(
            runtime.address,
            cmd.object_id,
            cmd.raw_value,
            priority=cmd.priority,
        )

        # Relecture immédiate pour confirmer l'état dans MQTT / HA
        fresh_raw = await self._transport.read_property(runtime.address, pt.object_id, "presentValue")
        fresh_val = transform_value(fresh_raw, pt.rule, state_text=pt.state_text)
        await self._mapper.publish_point(
            device_slug=runtime.config.slug,
            device_name=runtime.config.slug,
            device_id=runtime.config.device_id,
            point=pt.metadata,
            value=fresh_val,
            raw_value=fresh_raw,
            source="write",
        )
        return True

    async def poll_device_once(self, runtime: DeviceRuntime) -> int:
        """Lit tous les points retenus d'un appareil et publie sur MQTT."""
        if not runtime.points:
            return 0
        supports_rpm = runtime.profile.supports_rpm if runtime.profile else True
        batch_size = runtime.profile.rpm_batch_size if runtime.profile else 20

        raw_values = await self._transport.read_points_batch(
            runtime.address,
            [p.object_id for p in runtime.points],
            supports_rpm=supports_rpm,
            batch_size=batch_size,
        )
        by_id = {rv.object_id: rv.value for rv in raw_values}
        published = 0
        for pt in runtime.points:
            if not pt.exposed or pt.object_id not in by_id:
                continue
            await self._record_and_publish(runtime, pt, by_id[pt.object_id], source="poll")
            published += 1
        runtime.last_poll_ok = True
        return published

    async def run_forever(self) -> None:
        """Initialise les appareils configurés et exécute la boucle de polling."""
        for dev_cfg in self._cfg.devices:
            try:
                await self.initialize_device(dev_cfg)
            except Exception as exc:  # noqa: BLE001 - ne pas bloquer les autres appareils
                logger.error("Impossible d'initialiser '%s': %s", dev_cfg.slug, exc)

        while not self._stop_event.is_set():
            for runtime in list(self._runtimes.values()):
                try:
                    await self.poll_device_once(runtime)
                except Exception as exc:  # noqa: BLE001 - résilience de la boucle de polling
                    runtime.last_poll_ok = False
                    logger.warning("Erreur de polling sur '%s': %s", runtime.config.slug, exc)
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=10.0)
            except TimeoutError:
                pass

    def stop(self) -> None:
        """Demande l'arrêt de la boucle de polling."""
        self._stop_event.set()
