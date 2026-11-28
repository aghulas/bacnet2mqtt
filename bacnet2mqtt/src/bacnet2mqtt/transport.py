"""Abstraction de la couche transport BACnet (IP en V1, MS/TP prévu ultérieurement)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Protocol


@dataclass(frozen=True)
class BacnetPointValue:
    """Valeur lue depuis un objet BACnet."""

    object_id: str
    value: Any
    unit: str | None = None
    source: str = "poll"


CovCallback = Callable[[BacnetPointValue], Awaitable[None]]


class TransportBackend(Protocol):
    """Contrat d'interface pour un transport BACnet (BACnet/IP ou futur MS/TP)."""

    async def start(self) -> None:
        """Démarre la pile BACnet."""

    async def stop(self) -> None:
        """Arrête proprement la pile BACnet."""

    async def discover(self, target_ip: str | None = None) -> list[dict[str, Any]]:
        """Découvre les automates joignables (Who-Is ou interrogation directe)."""

    async def read_property(self, address: str, object_id: str, property_id: str = "presentValue") -> Any:
        """Lit une propriété unique d'un objet BACnet."""

    async def write_property(
        self,
        address: str,
        object_id: str,
        value: Any,
        priority: int | None = 16,
    ) -> None:
        """Écrit une valeur (ou Null pour relinquish) sur un objet BACnet."""

    async def subscribe_cov(
        self,
        address: str,
        object_id: str,
        lifetime_s: int,
        callback: CovCallback,
    ) -> None:
        """Souscrit aux notifications Change-of-Value pour un objet."""
