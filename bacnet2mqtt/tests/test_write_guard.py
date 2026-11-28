"""Tests unitaires pour WriteGuard et les entités HA Discovery Phase 2."""

import pytest

from bacnet2mqtt.config import ClimatePairingConfig, DeviceProfile, PointRule
from bacnet2mqtt.mqtt_client import build_climate_discovery_payload, build_discovery_payload
from bacnet2mqtt.profiles import resolve_ha_metadata
from bacnet2mqtt.write_guard import WriteRejectedError, validate_write


def test_write_guard_blocks_readonly() -> None:
    with pytest.raises(WriteRejectedError, match="lecture seule"):
        validate_write("analog-input,1", "22.0", rule=None, profile=None)


def test_write_guard_bounds_and_scale_inverse() -> None:
    rule = PointRule(match="analog-value,1", writable=True, scale=0.1, min_value=15.0, max_value=30.0)
    cmd = validate_write("analog-value,1", "21.5", rule=rule, profile=None)
    assert cmd.raw_value == pytest.approx(215.0)
    assert cmd.priority == 16

    with pytest.raises(WriteRejectedError, match="min_value"):
        validate_write("analog-value,1", "10.0", rule=rule, profile=None)


def test_write_guard_priority_and_relinquish() -> None:
    rule = PointRule(match="analog-value,1", writable=True)
    with pytest.raises(WriteRejectedError, match="plage réservée"):
        validate_write(
            "analog-value,1", '{"value": 21.0, "priority": 5}', rule=rule, profile=None
        )

    cmd_rel = validate_write("analog-value,1", "RELINQUISH", rule=rule, profile=None)
    assert cmd_rel.is_relinquish is True
    assert cmd_rel.raw_value is None
    assert cmd_rel.priority == 16

    prof_no_pa = DeviceProfile(name="no-pa", supports_priority_array=False)
    with pytest.raises(WriteRejectedError, match="Priority_Array"):
        validate_write("analog-value,1", "RELINQUISH", rule=rule, profile=prof_no_pa)


def test_write_guard_multistate_reverse_mapping() -> None:
    rule = PointRule(match="multi-state-value,1", writable=True)
    cmd = validate_write(
        "multi-state-value,1",
        "Boost",
        rule=rule,
        profile=None,
        state_text=["Off", "Low", "Normal", "Boost"],
    )
    assert cmd.raw_value == 4


def test_discovery_writable_components_and_climate() -> None:
    rule_num = PointRule(match="analog-value,1", writable=True, min_value=12.0, max_value=28.0)
    meta_num = resolve_ha_metadata("analog-value,1", "Setpoint", raw_unit="degrees-celsius", rule=rule_num)
    assert meta_num.ha_component == "number"
    _, disc_num = build_discovery_payload("bacnet2mqtt", "ahu", "AHU", 10207, meta_num)
    assert disc_num["command_topic"] == "bacnet2mqtt/ahu/analog_value_1/set"
    assert disc_num["min"] == 12.0

    rule_sel = PointRule(match="multi-state-value,1", writable=True)
    meta_sel = resolve_ha_metadata(
        "multi-state-value,1", "Mode", rule=rule_sel, state_text=["Off", "Normal"]
    )
    assert meta_sel.ha_component == "select"
    _, disc_sel = build_discovery_payload("bacnet2mqtt", "ahu", "AHU", 10207, meta_sel)
    assert disc_sel["options"] == ["Off", "Normal"]

    climate = ClimatePairingConfig(
        slug="main",
        name="VMC Principale",
        current_temp_object="analog-input,1",
        target_temp_object="analog-value,30589",
        mode_object="multi-state-value,1",
    )
    disc_clim = build_climate_discovery_payload("bacnet2mqtt", "ahu", "AHU", 10207, climate)
    assert disc_clim["temperature_command_topic"] == "bacnet2mqtt/ahu/analog_value_30589/set"
    assert disc_clim["mode_command_topic"] == "bacnet2mqtt/ahu/multi_state_value_1/set"
