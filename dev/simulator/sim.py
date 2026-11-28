"""Simulateur BACnet/IP double profil pour le banc de test bacnet2mqtt.

Profils disponibles via SIM_PROFILE :
- "rich" : automate complet (unités, descriptions, stateText, COV).
- "raw"  : automate contraint (valeurs brutes x10 sans unité, sentinelles, objets réservés).
"""

from __future__ import annotations

import asyncio
import logging
import os

from bacpypes3.ipv4.app import NormalApplication
from bacpypes3.local.analog import AnalogInputObject, AnalogValueObject
from bacpypes3.local.binary import BinaryInputObject, BinaryValueObject
from bacpypes3.local.device import DeviceObject
from bacpypes3.local.multistate import MultiStateValueObject
from bacpypes3.pdu import Address

logger = logging.getLogger("bacnet2mqtt.sim")


def build_rich_objects() -> list[object]:
    """Construit les objets d'un automate CVC riche (type CTA avec unités et états)."""
    return [
        AnalogValueObject(
            objectIdentifier=("analogValue", 30589),
            objectName="SupplyTempSetpoint",
            presentValue=21.0,
            covIncrement=0.1,
            units="degreesCelsius",
            description="Consigne de température de soufflage",
        ),
        AnalogInputObject(
            objectIdentifier=("analogInput", 1),
            objectName="SupplyAirTemp",
            presentValue=20.4,
            covIncrement=0.1,
            units="degreesCelsius",
            description="Température air soufflé",
        ),
        AnalogInputObject(
            objectIdentifier=("analogInput", 2),
            objectName="ExtractAirTemp",
            presentValue=21.8,
            covIncrement=0.1,
            units="degreesCelsius",
            description="Température air repris",
        ),
        BinaryValueObject(
            objectIdentifier=("binaryValue", 1),
            objectName="FanRunCommand",
            presentValue="active",
            description="Marche ventilateur",
        ),
        MultiStateValueObject(
            objectIdentifier=("multiStateValue", 1),
            objectName="OperatingMode",
            presentValue=2,
            numberOfStates=4,
            stateText=["Off", "Low", "Normal", "Boost"],
            description="Mode de fonctionnement",
        ),
    ]


def build_raw_objects(reserved_count: int = 20) -> list[object]:
    """Construit les objets d'un automate contraint (valeurs brutes x10, sentinelles, réservés)."""
    objects: list[object] = [
        AnalogInputObject(
            objectIdentifier=("analogInput", 6),
            objectName="TempEXT1",
            presentValue=98.0,  # 9.8 °C (échelle 0.1)
            units="noUnits",
        ),
        AnalogInputObject(
            objectIdentifier=("analogInput", 8),
            objectName="TempSUP1",
            presentValue=205.0,  # 20.5 °C (échelle 0.1)
            units="noUnits",
        ),
        AnalogInputObject(
            objectIdentifier=("analogInput", 14),
            objectName="TempWAT2",
            presentValue=65097.0,  # Sentinelle sonde absente
            units="noUnits",
        ),
        BinaryInputObject(
            objectIdentifier=("binaryInput", 0),
            objectName="Status_ON_OFF",
            presentValue="active",
        ),
        MultiStateValueObject(
            objectIdentifier=("multiStateValue", 301),
            objectName="SwitchON",
            presentValue=1,
            numberOfStates=2,
            stateText=["OFF", "ON"],
        ),
        MultiStateValueObject(
            objectIdentifier=("multiStateValue", 303),
            objectName="Temperature",
            presentValue=20,  # Consigne entière °C
            numberOfStates=31,
        ),
    ]

    for idx in range(100, 100 + reserved_count):
        objects.append(
            AnalogValueObject(
                objectIdentifier=("analogValue", idx),
                objectName=f"Reserved_for_future_using_{idx}",
                presentValue=0.0,
                units="noUnits",
            )
        )
    return objects


def create_simulator_app(
    profile: str,
    device_id: int,
    device_name: str,
    address: str,
) -> NormalApplication:
    """Instancie l'application BACnet/IP avec le profil demandé."""
    device = DeviceObject(
        objectIdentifier=("device", device_id),
        objectName=device_name,
        vendorIdentifier=999,
        maxApduLengthAccepted=480 if profile == "raw" else 1476,
        segmentationSupported="noSegmentation" if profile == "raw" else "segmentedBoth",
    )
    app = NormalApplication(device, Address(address))
    objects = build_raw_objects() if profile == "raw" else build_rich_objects()
    for obj in objects:
        app.add_object(obj)
    return app


async def main() -> None:
    logging.basicConfig(level=logging.INFO)
    profile = os.getenv("SIM_PROFILE", "rich")
    device_id = int(os.getenv("SIM_DEVICE_ID", "10207"))
    device_name = os.getenv("SIM_DEVICE_NAME", f"Sim-{profile}")
    address = os.getenv("SIM_ADDRESS", "0.0.0.0/24:47808")

    app = create_simulator_app(profile, device_id, device_name, address)
    logger.info(
        "Simulateur BACnet '%s' démarré (device=%s, addr=%s, objets=%d)",
        profile,
        device_id,
        address,
        len(app.objectIdentifier),
    )
    try:
        await asyncio.Event().wait()
    finally:
        app.close()


if __name__ == "__main__":
    asyncio.run(main())
