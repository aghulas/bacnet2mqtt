"""Test d'intégration réel BACnet/IP contre les simulateurs rich et raw."""

import importlib.util
import json
from pathlib import Path

import pytest

from bacnet2mqtt.bacnet_ip import BacnetIpTransport
from bacnet2mqtt.config import BridgeConfig, DeviceConfig, DeviceProfile, MqttConfig, PointRule
from bacnet2mqtt.engine import BridgeEngine
from bacnet2mqtt.mqtt_client import HaMqttMapper

SIM_PATH = Path(__file__).resolve().parents[2] / "dev" / "simulator" / "sim.py"


def _load_sim():
    spec = importlib.util.spec_from_file_location("bacnet2mqtt_sim_int", SIM_PATH)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class MemoryPublisher:
    def __init__(self) -> None:
        self.by_topic: dict[str, dict] = {}

    async def publish(self, topic: str, payload: str, retain: bool = False) -> None:
        self.by_topic[topic] = json.loads(payload)


@pytest.mark.asyncio
async def test_engine_polls_rich_and_raw_simulators() -> None:
    sim = _load_sim()
    sim_rich = sim.create_simulator_app("rich", 10207, "Sim-Rich", "127.0.0.1:47908")
    sim_raw = sim.create_simulator_app("raw", 20001, "Sim-Raw", "127.0.0.1:47909")

    transport = BacnetIpTransport(address="127.0.0.1", port=47910, device_id=99001)
    await transport.start()

    try:
        cfg = BridgeConfig(
            mqtt=MqttConfig(),
            profiles={
                "rich-ahu": DeviceProfile(
                    name="rich-ahu",
                    supports_cov=True,
                    supports_priority_array=False,
                    rules=[
                        PointRule(
                            match="analog-value,30589",
                            writable=True,
                            min_value=10.0,
                            max_value=30.0,
                        ),
                        PointRule(match="multi-state-value,1", writable=True),
                    ],
                ),
                "raw-vent": DeviceProfile(
                    name="raw-vent",
                    exclude_name_patterns=[r"^Reserved_for_future_using"],
                    supports_cov=False,
                    supports_segmentation=False,
                    supports_priority_array=False,
                    rpm_batch_size=4,
                    rules=[
                        PointRule(
                            match=r"^Temp",
                            scale=0.1,
                            ignore_values=[65097],
                            unit="°C",
                            device_class="temperature",
                            state_class="measurement",
                        )
                    ],
                ),
            },
            devices=[
                DeviceConfig(slug="ahu_rich", device_id=10207, ip="127.0.0.1:47908", profile="rich-ahu"),
                DeviceConfig(slug="vmc_raw", device_id=20001, ip="127.0.0.1:47909", profile="raw-vent"),
            ],
        )

        pub = MemoryPublisher()
        mapper = HaMqttMapper(cfg.mqtt, pub)
        engine = BridgeEngine(cfg, transport, mapper)

        rt_rich = await engine.initialize_device(cfg.devices[0])
        rt_raw = await engine.initialize_device(cfg.devices[1])

        # Les 20 objets réservés du simulateur raw doivent être filtrés
        assert len(rt_rich.points) == 5
        assert len(rt_raw.points) == 6
        assert rt_rich.cov_active is True
        assert rt_raw.cov_active is False

        await engine.poll_device_once(rt_rich)
        await engine.poll_device_once(rt_raw)

        # Vérification valeurs publiées
        assert pub.by_topic["bacnet2mqtt/ahu_rich/analog_input_1"]["value"] == pytest.approx(20.4, abs=1e-4)
        assert pub.by_topic["bacnet2mqtt/ahu_rich/multi_state_value_1"]["value"] == "Low"
        assert pub.by_topic["bacnet2mqtt/vmc_raw/analog_input_6"]["value"] == 9.8
        assert pub.by_topic["bacnet2mqtt/vmc_raw/analog_input_14"]["value"] is None
        assert "homeassistant/sensor/vmc_raw/analog_input_6/config" in pub.by_topic

        # Écriture sécurisée via MQTT /set + relecture immédiate
        ok_sp = await engine.handle_mqtt_command("bacnet2mqtt/ahu_rich/analog_value_30589/set", "22.5")
        assert ok_sp is True
        assert pub.by_topic["bacnet2mqtt/ahu_rich/analog_value_30589"]["value"] == pytest.approx(22.5, abs=1e-4)

        ok_mode = await engine.handle_mqtt_command("bacnet2mqtt/ahu_rich/multi_state_value_1/set", "Boost")
        assert ok_mode is True
        assert pub.by_topic["bacnet2mqtt/ahu_rich/multi_state_value_1"]["value"] == "Boost"

        # Point en lecture seule refusé
        rejected = await engine.handle_mqtt_command("bacnet2mqtt/ahu_rich/analog_input_1/set", "19.0")
        assert rejected is False
    finally:
        await transport.stop()
        sim_rich.close()
        sim_raw.close()
