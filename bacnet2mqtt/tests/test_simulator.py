"""Tests unitaires des constructeurs d'objets du simulateur BACnet."""

import importlib.util
from pathlib import Path

SIM_PATH = Path(__file__).resolve().parents[2] / "dev" / "simulator" / "sim.py"


def _load_sim():
    spec = importlib.util.spec_from_file_location("bacnet2mqtt_sim", SIM_PATH)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


async def test_build_rich_objects() -> None:
    sim = _load_sim()
    objs = sim.build_rich_objects()
    names = {obj.objectName for obj in objs}
    assert "SupplyTempSetpoint" in names
    assert "OperatingMode" in names


async def test_build_raw_objects_includes_reserved_and_sentinels() -> None:
    sim = _load_sim()
    objs = sim.build_raw_objects(reserved_count=5)
    names = [obj.objectName for obj in objs]
    assert "TempEXT1" in names
    assert sum(1 for n in names if n.startswith("Reserved_for_future_using")) == 5
