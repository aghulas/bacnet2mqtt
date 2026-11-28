"""Client MQTT et générateur de payloads Home Assistant MQTT Discovery."""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any, Protocol, Self

import aiomqtt

from bacnet2mqtt.config import ClimatePairingConfig, MqttConfig
from bacnet2mqtt.profiles import HaPointMetadata, slugify

logger = logging.getLogger("bacnet2mqtt.mqtt")


class MqttPublisherProtocol(Protocol):
    """Interface minimale de publication MQTT (facilite les tests unitaires)."""

    async def publish(self, topic: str, payload: str, retain: bool = False) -> None:
        """Publie un message sur un topic MQTT."""


def build_discovery_payload(
    base_topic: str,
    device_slug: str,
    device_name: str,
    device_id: int,
    point: HaPointMetadata,
) -> tuple[str, dict[str, Any]]:
    """Construit le topic d'état et le payload JSON de Home Assistant MQTT Discovery."""
    state_topic = f"{base_topic}/{device_slug}/{point.point_slug}"
    availability_topic = f"{base_topic}/bridge/state"
    unique_id = f"b2m_{device_slug}_{point.point_slug}"

    payload: dict[str, Any] = {
        "name": point.name,
        "unique_id": unique_id,
        "state_topic": state_topic,
        "value_template": "{{ value_json.value }}",
        "availability_topic": availability_topic,
        "payload_available": "online",
        "payload_not_available": "offline",
        "device": {
            "identifiers": [f"bacnet2mqtt_{device_slug}_{device_id}"],
            "name": device_name,
            "manufacturer": "BACnet/IP",
            "via_device": "bacnet2mqtt_bridge",
        },
    }

    if point.ha_component in ("binary_sensor", "switch"):
        payload["payload_on"] = "active"
        payload["payload_off"] = "inactive"
    else:
        if point.unit:
            payload["unit_of_measurement"] = point.unit
        if point.device_class:
            payload["device_class"] = point.device_class
        if point.state_class and point.ha_component == "sensor":
            payload["state_class"] = point.state_class

    if point.writable and point.ha_component in ("switch", "number", "select"):
        payload["command_topic"] = f"{state_topic}/set"
        if point.ha_component == "number":
            if point.min_value is not None:
                payload["min"] = point.min_value
            if point.max_value is not None:
                payload["max"] = point.max_value
        elif point.ha_component == "select" and point.options:
            payload["options"] = point.options

    return state_topic, payload


def build_climate_discovery_payload(
    base_topic: str,
    device_slug: str,
    device_name: str,
    device_id: int,
    climate: ClimatePairingConfig,
) -> dict[str, Any]:
    """Construit le payload HA MQTT Discovery pour une entité climate appariée."""
    curr_slug = slugify(climate.current_temp_object.replace(",", "_"))
    target_slug = slugify(climate.target_temp_object.replace(",", "_"))
    availability_topic = f"{base_topic}/bridge/state"

    payload: dict[str, Any] = {
        "name": climate.name,
        "unique_id": f"b2m_{device_slug}_climate_{climate.slug}",
        "current_temperature_topic": f"{base_topic}/{device_slug}/{curr_slug}",
        "current_temperature_template": "{{ value_json.value }}",
        "temperature_state_topic": f"{base_topic}/{device_slug}/{target_slug}",
        "temperature_state_template": "{{ value_json.value }}",
        "temperature_command_topic": f"{base_topic}/{device_slug}/{target_slug}/set",
        "min_temp": climate.min_temp,
        "max_temp": climate.max_temp,
        "temp_step": climate.temp_step,
        "modes": climate.modes,
        "availability_topic": availability_topic,
        "payload_available": "online",
        "payload_not_available": "offline",
        "device": {
            "identifiers": [f"bacnet2mqtt_{device_slug}_{device_id}"],
            "name": device_name,
            "manufacturer": "BACnet/IP",
            "via_device": "bacnet2mqtt_bridge",
        },
    }

    if climate.mode_object:
        mode_slug = slugify(climate.mode_object.replace(",", "_"))
        payload["mode_state_topic"] = f"{base_topic}/{device_slug}/{mode_slug}"
        payload["mode_state_template"] = "{{ value_json.value }}"
        payload["mode_command_topic"] = f"{base_topic}/{device_slug}/{mode_slug}/set"

    return payload


class AiomqttPublisher:
    """Implémentation réelle basée sur aiomqtt avec LWT et abonnement aux commandes /set."""

    def __init__(self, cfg: MqttConfig) -> None:
        self._cfg = cfg
        self._client: aiomqtt.Client | None = None

    async def __aenter__(self) -> Self:
        will = aiomqtt.Will(
            topic=f"{self._cfg.base_topic}/bridge/state",
            payload="offline",
            qos=1,
            retain=True,
        )
        self._client = aiomqtt.Client(
            hostname=self._cfg.host,
            port=self._cfg.port,
            username=self._cfg.username or None,
            password=self._cfg.password or None,
            will=will,
        )
        await self._client.__aenter__()
        await self.publish(f"{self._cfg.base_topic}/bridge/state", "online", retain=True)
        await self._client.subscribe(f"{self._cfg.base_topic}/+/+/set")
        return self

    async def __aexit__(self, exc_type: object, exc: object, tb: object) -> None:
        if self._client is not None:
            try:
                await self.publish(f"{self._cfg.base_topic}/bridge/state", "offline", retain=True)
            finally:
                await self._client.__aexit__(exc_type, exc, tb)
                self._client = None

    async def publish(self, topic: str, payload: str, retain: bool = False) -> None:
        if self._client is None:
            raise RuntimeError("AiomqttPublisher non connecté")
        await self._client.publish(topic, payload=payload, retain=retain)

    async def iter_messages(self) -> AsyncIterator[tuple[str, str]]:
        """Itère sur les messages MQTT reçus sur les topics /set."""
        if self._client is None:
            raise RuntimeError("AiomqttPublisher non connecté")
        async for message in self._client.messages:
            yield str(message.topic), message.payload.decode("utf-8", errors="replace")


class HaMqttMapper:
    """Orchestre la publication Discovery (points + climates) et des états."""

    def __init__(self, cfg: MqttConfig, publisher: MqttPublisherProtocol) -> None:
        self._cfg = cfg
        self._publisher = publisher
        self._announced: set[str] = set()

    async def publish_climate(
        self,
        device_slug: str,
        device_name: str,
        device_id: int,
        climate: ClimatePairingConfig,
    ) -> None:
        """Annonce une entité climate appariée dans HA MQTT Discovery."""
        key = f"climate:{device_slug}:{climate.slug}"
        if key in self._announced:
            return
        payload = build_climate_discovery_payload(
            base_topic=self._cfg.base_topic,
            device_slug=device_slug,
            device_name=device_name,
            device_id=device_id,
            climate=climate,
        )
        disc_topic = f"{self._cfg.discovery_prefix}/climate/{device_slug}/{climate.slug}/config"
        await self._publisher.publish(disc_topic, json.dumps(payload), retain=True)
        self._announced.add(key)

    async def publish_point(
        self,
        device_slug: str,
        device_name: str,
        device_id: int,
        point: HaPointMetadata,
        value: Any,
        raw_value: Any,
        source: str = "poll",
    ) -> None:
        """Annonce la config Discovery si nouvelle, puis publie la valeur courante."""
        unique_key = f"{device_slug}:{point.point_slug}"
        state_topic, discovery = build_discovery_payload(
            base_topic=self._cfg.base_topic,
            device_slug=device_slug,
            device_name=device_name,
            device_id=device_id,
            point=point,
        )

        if unique_key not in self._announced:
            disc_topic = (
                f"{self._cfg.discovery_prefix}/{point.ha_component}"
                f"/{device_slug}/{point.point_slug}/config"
            )
            await self._publisher.publish(disc_topic, json.dumps(discovery), retain=True)
            self._announced.add(unique_key)

        state_payload = {
            "value": value,
            "raw_value": raw_value,
            "unit": point.unit,
            "source": source,
            "updated_at": datetime.now(UTC).isoformat(),
        }
        await self._publisher.publish(state_topic, json.dumps(state_payload), retain=True)
