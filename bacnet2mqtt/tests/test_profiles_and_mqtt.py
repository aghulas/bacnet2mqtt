"""Tests unitaires pour le moteur de profils et le mapper MQTT Discovery."""

import json

import pytest

from bacnet2mqtt.config import DeviceProfile, MqttConfig, PointRule
from bacnet2mqtt.mqtt_client import HaMqttMapper, build_discovery_payload
from bacnet2mqtt.profiles import (
    match_rule,
    resolve_ha_metadata,
    should_exclude_object,
    transform_value,
)


class FakePublisher:
    def __init__(self) -> None:
        self.messages: list[tuple[str, dict, bool]] = []

    async def publish(self, topic: str, payload: str, retain: bool = False) -> None:
        self.messages.append((topic, json.loads(payload), retain))


def test_exclusion_and_rule_matching() -> None:
    profile = DeviceProfile(
        name="raw-vmc",
        exclude_name_patterns=[r"^Reserved_for_future_using"],
        rules=[
            PointRule(match="analog-input,6", scale=0.1, ignore_values=[65097], unit="°C"),
            PointRule(match=r"^Temp", scale=0.1, ignore_values=[65097], unit="°C"),
        ],
    )
    assert should_exclude_object("Reserved_for_future_using_101", profile) is True
    assert should_exclude_object("TempEXT1", profile) is False

    r_exact = match_rule("analog-input,6", "TempEXT1", profile)
    assert r_exact is not None and r_exact.match == "analog-input,6"

    r_regex = match_rule("analog-input,8", "TempSUP1", profile)
    assert r_regex is not None and r_regex.match == r"^Temp"


def test_transform_value_scale_sentinel_and_multistate() -> None:
    rule = PointRule(match=r"^Temp", scale=0.1, ignore_values=[65097])
    assert transform_value(98.0, rule) == 9.8
    assert transform_value(65097.0, rule) is None
    assert transform_value(2, None, state_text=["Off", "Low", "Normal"]) == "Low"


def test_resolve_ha_metadata_units_and_binary() -> None:
    meta_temp = resolve_ha_metadata("analog-input,1", "SupplyAirTemp", raw_unit="degreesCelsius")
    assert meta_temp.ha_component == "sensor"
    assert meta_temp.unit == "°C"
    assert meta_temp.device_class == "temperature"
    assert meta_temp.state_class == "measurement"

    meta_bin = resolve_ha_metadata("binary-input,0", "Status_ON_OFF")
    assert meta_bin.ha_component == "binary_sensor"
    assert meta_bin.unit is None


@pytest.mark.asyncio
async def test_ha_mqtt_mapper_publishes_discovery_once_and_states() -> None:
    cfg = MqttConfig(base_topic="bacnet2mqtt", discovery_prefix="homeassistant")
    pub = FakePublisher()
    mapper = HaMqttMapper(cfg, pub)

    meta = resolve_ha_metadata("analog-input,6", "TempEXT1", raw_unit="degreesCelsius")
    await mapper.publish_point("vmc_test", "VMC Test", 20001, meta, 9.8, 98.0, source="poll")
    await mapper.publish_point("vmc_test", "VMC Test", 20001, meta, 10.1, 101.0, source="poll")

    # 1 discovery + 2 states = 3 messages
    assert len(pub.messages) == 3
    disc_topic, disc_payload, disc_retain = pub.messages[0]
    assert disc_topic == "homeassistant/sensor/vmc_test/analog_input_6/config"
    assert disc_retain is True
    assert disc_payload["unit_of_measurement"] == "°C"

    state_topic, state_payload, _ = pub.messages[2]
    assert state_topic == "bacnet2mqtt/vmc_test/analog_input_6"
    assert state_payload["value"] == 10.1
    assert state_payload["raw_value"] == 101.0


def test_build_discovery_binary_payload() -> None:
    meta = resolve_ha_metadata("binary-input,0", "FanStatus")
    topic, payload = build_discovery_payload("bacnet2mqtt", "ahu1", "AHU 1", 10207, meta)
    assert topic == "bacnet2mqtt/ahu1/binary_input_0"
    assert payload["payload_on"] == "active"
    assert payload["payload_off"] == "inactive"
