"""Moteur de filtrage, profils de décodage et mapping Home Assistant."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from bacnet2mqtt.config import DeviceProfile, PointRule


@dataclass(frozen=True)
class HaPointMetadata:
    """Métadonnées résolues pour publier un point vers MQTT / Home Assistant."""

    object_id: str
    point_slug: str
    name: str
    ha_component: str
    unit: str | None = None
    device_class: str | None = None
    state_class: str | None = None
    writable: bool = False
    min_value: float | None = None
    max_value: float | None = None
    options: list[str] | None = None


_UNIT_MAP: dict[str, tuple[str, str | None, str | None]] = {
    "degreesCelsius": ("°C", "temperature", "measurement"),
    "degrees-celsius": ("°C", "temperature", "measurement"),
    "degreesFahrenheit": ("°F", "temperature", "measurement"),
    "degrees-fahrenheit": ("°F", "temperature", "measurement"),
    "percent": ("%", None, "measurement"),
    "percentRelativeHumidity": ("%", "humidity", "measurement"),
    "percent-relative-humidity": ("%", "humidity", "measurement"),
    "pascals": ("Pa", "pressure", "measurement"),
    "kilowattHours": ("kWh", "energy", "total_increasing"),
    "kilowatt-hours": ("kWh", "energy", "total_increasing"),
    "watts": ("W", "power", "measurement"),
    "kilowatts": ("kW", "power", "measurement"),
    "cubicMetersPerHour": ("m³/h", None, "measurement"),
    "cubic-meters-per-hour": ("m³/h", None, "measurement"),
    "partsPerMillion": ("ppm", "carbon_dioxide", "measurement"),
    "parts-per-million": ("ppm", "carbon_dioxide", "measurement"),
}


def slugify(text: str) -> str:
    """Convertit un nom ou identifiant en slug sûr pour les topics MQTT."""
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "_", text.strip().lower()).strip("_")
    return cleaned or "point"


def should_exclude_object(object_name: str, profile: DeviceProfile | None) -> bool:
    """Retourne True si l'objet doit être ignoré d'après les motifs du profil."""
    if profile is None:
        return False
    return any(re.search(pattern, object_name) for pattern in profile.exclude_name_patterns)


def match_rule(object_id: str, object_name: str, profile: DeviceProfile | None) -> PointRule | None:
    """Trouve la règle correspondante (identifiant exact d'abord, puis regex sur le nom)."""
    if profile is None:
        return None
    for rule in profile.rules:
        if rule.match == object_id:
            return rule
    for rule in profile.rules:
        if re.search(rule.match, object_name):
            return rule
    return None


def transform_value(raw_value: Any, rule: PointRule | None, state_text: list[str] | None = None) -> Any:
    """Applique filtrage de sentinelles, échelle, offset ou libellé multi-état."""
    if raw_value is None:
        return None

    if rule is not None and isinstance(raw_value, (int, float)) and raw_value in rule.ignore_values:
        return None

    if state_text and isinstance(raw_value, int) and 1 <= raw_value <= len(state_text):
        return state_text[raw_value - 1]

    if isinstance(raw_value, (int, float)) and not isinstance(raw_value, bool) and rule is not None:
        val = raw_value * rule.scale + rule.offset
        return round(val, 4)

    return raw_value


def resolve_ha_metadata(
    object_id: str,
    object_name: str,
    raw_unit: str | None = None,
    rule: PointRule | None = None,
    state_text: list[str] | None = None,
) -> HaPointMetadata:
    """Détermine le composant HA et ses attributs (unité, device_class, state_class)."""
    obj_type = object_id.split(",", 1)[0]
    writable = bool(rule and rule.writable)

    if rule and rule.ha_component:
        ha_component = rule.ha_component
    elif writable:
        if obj_type.startswith("binary"):
            ha_component = "switch"
        elif obj_type.startswith(("multiState", "multi-state")) and state_text:
            ha_component = "select"
        else:
            ha_component = "number"
    else:
        ha_component = "binary_sensor" if obj_type.startswith("binary") else "sensor"

    mapped_unit, mapped_dc, mapped_sc = _UNIT_MAP.get(raw_unit or "", (None, None, None))
    unit = rule.unit if (rule and rule.unit is not None) else mapped_unit
    device_class = rule.device_class if (rule and rule.device_class is not None) else mapped_dc
    state_class = rule.state_class if (rule and rule.state_class is not None) else mapped_sc

    if ha_component in ("binary_sensor", "switch", "select"):
        unit = None
        state_class = None

    return HaPointMetadata(
        object_id=object_id,
        point_slug=slugify(object_id.replace(",", "_")),
        name=object_name or object_id,
        ha_component=ha_component,
        unit=unit,
        device_class=device_class,
        state_class=state_class,
        writable=writable,
        min_value=rule.min_value if rule else None,
        max_value=rule.max_value if rule else None,
        options=state_text if ha_component == "select" else None,
    )
