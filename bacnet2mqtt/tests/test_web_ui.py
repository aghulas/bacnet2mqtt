"""Tests de l'API REST et de l'interface Web Ingress (Phase 3)."""

from fastapi import FastAPI
from fastapi.testclient import TestClient

from bacnet2mqtt.config import BridgeConfig, DeviceConfig, DeviceProfile, PointRule
from bacnet2mqtt.engine import BridgeEngine, DeviceRuntime, DiscoveredPoint
from bacnet2mqtt.mqtt_client import HaMqttMapper
from bacnet2mqtt.profiles import resolve_ha_metadata
from bacnet2mqtt.web import create_web_router


class _DummyPublisher:
    async def publish(self, topic: str, payload: str, retain: bool = False) -> None:
        pass


class _DummyTransport:
    def __init__(self) -> None:
        self.written: list[tuple[str, str, object, int | None]] = []

    async def write_property(
        self, address: str, object_id: str, value: object, priority: int | None = 16
    ) -> None:
        self.written.append((address, object_id, value, priority))

    async def read_property(
        self, address: str, object_id: str, property_id: str = "presentValue"
    ) -> object:
        return 22.5


def _make_test_client() -> tuple[TestClient, BridgeEngine, _DummyTransport]:
    cfg = BridgeConfig(
        bbmd_address="10.0.0.1:47808",
        profiles={
            "ahu": DeviceProfile(
                name="ahu",
                rules=[
                    PointRule(match="analog-value,1", writable=True, min_value=15.0, max_value=28.0)
                ],
            )
        },
        devices=[DeviceConfig(slug="ahu1", device_id=10207, ip="127.0.0.1:47808", profile="ahu")],
    )
    transport = _DummyTransport()
    mapper = HaMqttMapper(cfg.mqtt, _DummyPublisher())
    engine = BridgeEngine(cfg, transport, mapper)  # type: ignore[arg-type]

    rule_rw = cfg.profiles["ahu"].rules[0]
    pt_rw = DiscoveredPoint(
        object_id="analog-value,1",
        object_name="Setpoint",
        raw_unit="degrees-celsius",
        state_text=None,
        metadata=resolve_ha_metadata("analog-value,1", "Setpoint", "degrees-celsius", rule=rule_rw),
        rule=rule_rw,
        last_value=21.0,
        last_source="poll",
    )
    pt_ro = DiscoveredPoint(
        object_id="analog-input,1",
        object_name="SupplyTemp",
        raw_unit="degrees-celsius",
        state_text=None,
        metadata=resolve_ha_metadata("analog-input,1", "SupplyTemp", "degrees-celsius"),
        rule=None,
        last_value=20.4,
        last_source="cov",
    )
    engine.runtimes["ahu1"] = DeviceRuntime(
        config=cfg.devices[0],
        address="127.0.0.1:47808",
        profile=cfg.profiles["ahu"],
        points=[pt_rw, pt_ro],
        points_by_slug={"analog_value_1": pt_rw, "analog_input_1": pt_ro},
        cov_active=True,
        last_poll_ok=True,
    )

    test_app = FastAPI()
    test_app.include_router(create_web_router(lambda: engine, lambda: cfg))
    return TestClient(test_app), engine, transport


def test_web_ui_html_and_status() -> None:
    client, _, _ = _make_test_client()
    r_html = client.get("/")
    assert r_html.status_code == 200
    assert "bacnet2mqtt" in r_html.text
    # Ingress exige des chemins relatifs
    assert "fetch('./'" in r_html.text

    r_status = client.get("/api/status")
    assert r_status.status_code == 200
    assert r_status.json()["bbmd_address"] == "10.0.0.1:47808"
    assert r_status.json()["devices_count"] == 1
    assert r_status.json()["points_count"] == 2


def test_web_points_filter_expose_and_write() -> None:
    client, engine, transport = _make_test_client()

    r_pts = client.get("/api/devices/ahu1/points?q=Setpoint")
    assert r_pts.status_code == 200
    assert len(r_pts.json()) == 1
    assert r_pts.json()[0]["point_slug"] == "analog_value_1"

    r_exp = client.post("/api/devices/ahu1/points/analog_input_1/expose", json={"exposed": False})
    assert r_exp.status_code == 200
    assert engine.runtimes["ahu1"].points_by_slug["analog_input_1"].exposed is False

    r_wr = client.post("/api/devices/ahu1/points/analog_value_1/write", json={"payload": "22.5"})
    assert r_wr.status_code == 200
    assert r_wr.json()["value"] == 22.5
    assert len(transport.written) == 1

    r_ro = client.post("/api/devices/ahu1/points/analog_input_1/write", json={"payload": "19.0"})
    assert r_ro.status_code == 400
