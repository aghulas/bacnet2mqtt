"""Tests unitaires de configuration et du point de santé FastAPI."""

from fastapi.testclient import TestClient

from bacnet2mqtt.config import BridgeConfig, DeviceProfile, PointRule
from bacnet2mqtt.main import app, load_config_from_env


def test_default_bridge_config() -> None:
    cfg = BridgeConfig()
    assert cfg.bacnet_port == 47808
    assert cfg.ingress_port == 8099
    assert cfg.mqtt.discovery_prefix == "homeassistant"


def test_profile_with_raw_rules() -> None:
    profile = DeviceProfile(
        name="raw-ventilation",
        exclude_name_patterns=[r"^Reserved_for_future_using"],
        supports_cov=False,
        supports_segmentation=False,
        supports_priority_array=False,
        rules=[
            PointRule(
                match="analog-input,6",
                scale=0.1,
                ignore_values=[65097],
                unit="°C",
                device_class="temperature",
            )
        ],
    )
    assert profile.supports_cov is False
    assert profile.rules[0].scale == 0.1
    assert 65097 in profile.rules[0].ignore_values


def test_env_config_override(monkeypatch) -> None:
    monkeypatch.setenv("B2M_DEVICE_ID", "42001")
    monkeypatch.setenv("B2M_LOG_LEVEL", "debug")
    cfg = load_config_from_env()
    assert cfg.device_id == 42001
    assert cfg.log_level == "debug"


def test_health_endpoint() -> None:
    client = TestClient(app)
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"
