"""Garde-fou d'écriture BACnet (liste blanche, bornes, Priority Array et Relinquish)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from bacnet2mqtt.config import DeviceProfile, PointRule


class WriteRejectedError(ValueError):
    """Levée lorsqu'une commande MQTT /set est refusée par le WriteGuard."""


@dataclass(frozen=True)
class ValidatedWrite:
    """Commande validée prête à être envoyée sur le transport BACnet."""

    object_id: str
    raw_value: Any  # None signifie Relinquish (Null)
    priority: int | None
    is_relinquish: bool = False


def parse_command_payload(payload: str) -> tuple[Any, int | None, bool]:
    """Parse un payload MQTT brut ou JSON ({value, priority} / {action: relinquish})."""
    text = payload.strip()
    if text.startswith("{"):
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise WriteRejectedError(f"JSON invalide: {exc}") from exc
        if not isinstance(data, dict):
            raise WriteRejectedError("Le payload JSON doit être un objet")
        action = str(data.get("action", "")).lower()
        priority = data.get("priority")
        if priority is not None:
            priority = int(priority)
        if action == "relinquish":
            return None, priority, True
        if "value" not in data:
            raise WriteRejectedError("Clé 'value' manquante dans le JSON")
        return data["value"], priority, False

    if text.upper() == "RELINQUISH":
        return None, None, True

    # Conversion scalaire simple
    if text.lower() in ("true", "on", "active"):
        return "active", None, False
    if text.lower() in ("false", "off", "inactive"):
        return "inactive", None, False
    try:
        if "." in text:
            return float(text), None, False
        return int(text), None, False
    except ValueError:
        return text, None, False


def validate_write(
    object_id: str,
    payload: str,
    rule: PointRule | None,
    profile: DeviceProfile | None,
    state_text: list[str] | None = None,
) -> ValidatedWrite:
    """Valide une commande /set selon la politique du point et du profil."""
    if rule is None or not rule.writable:
        raise WriteRejectedError(f"L'objet {object_id} est en lecture seule")

    value, req_priority, is_relinquish = parse_command_payload(payload)
    supports_pa = profile.supports_priority_array if profile else True

    priority: int | None
    if not supports_pa:
        if is_relinquish:
            raise WriteRejectedError(
                f"Relinquish impossible sur {object_id}: l'automate ne gère pas Priority_Array"
            )
        priority = None
    else:
        priority = 16 if req_priority is None else req_priority
        if not (1 <= priority <= 16):
            raise WriteRejectedError(f"Priorité BACnet invalide: {priority} (attendu 1..16)")
        if priority <= 8:
            raise WriteRejectedError(
                f"Priorité {priority} bloquée par sécurité (plage réservée 1..8)"
            )

    if is_relinquish:
        return ValidatedWrite(object_id=object_id, raw_value=None, priority=priority, is_relinquish=True)

    # Mapping inverse multi-état (libellé -> index 1-based)
    if state_text and isinstance(value, str):
        if value in state_text:
            value = state_text.index(value) + 1
        else:
            raise WriteRejectedError(f"État '{value}' inconnu (attendu: {state_text})")

    if rule.allowed_values and value not in rule.allowed_values:
        raise WriteRejectedError(
            f"Valeur '{value}' non autorisée pour {object_id} (autorisées: {rule.allowed_values})"
        )

    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if rule.min_value is not None and value < rule.min_value:
            raise WriteRejectedError(f"Valeur {value} < min_value ({rule.min_value})")
        if rule.max_value is not None and value > rule.max_value:
            raise WriteRejectedError(f"Valeur {value} > max_value ({rule.max_value})")
        # Transformation inverse vers la valeur brute BACnet
        raw_val: Any = (value - rule.offset) / rule.scale
        if rule.scale == 1.0 and rule.offset == 0.0 and isinstance(value, int):
            raw_val = int(raw_val)
        return ValidatedWrite(object_id=object_id, raw_value=raw_val, priority=priority)

    return ValidatedWrite(object_id=object_id, raw_value=value, priority=priority)
