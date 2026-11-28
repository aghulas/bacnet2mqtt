"""Transport BACnet/IP basé sur bacpypes3 (avec COV et écriture)."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from bacpypes3.apdu import ErrorRejectAbortNack, SimpleAckPDU, SubscribeCOVRequest
from bacpypes3.ipv4.app import ForeignApplication, NormalApplication
from bacpypes3.local.device import DeviceObject
from bacpypes3.pdu import Address
from bacpypes3.primitivedata import Null, ObjectIdentifier

from bacnet2mqtt.transport import BacnetPointValue, CovCallback

logger = logging.getLogger("bacnet2mqtt.bacnet_ip")


class BacnetError(RuntimeError):
    """Erreur protocolaire BACnet normalisée en Exception standard."""


def _normalize_value(value: Any) -> Any:
    """Convertit les types bacpypes3 en types Python sérialisables."""
    if value is None or isinstance(value, Null):
        return None
    if isinstance(value, (int, float, bool, str)):
        return value
    if hasattr(value, "value") and isinstance(value.value, (int, float, bool, str)):
        return value.value
    if isinstance(value, (list, tuple)) or (
        hasattr(value, "__iter__") and not isinstance(value, (bytes, bytearray, dict))
    ):
        return [_normalize_value(v) for v in value]
    return str(value)


class _BridgeCovMixin:
    """Mixin partagé pour dispatcher les notifications COV (Normal et Foreign)."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._cov_callbacks: dict[int, CovCallback] = {}

    def register_cov_callback(self, process_id: int, callback: CovCallback) -> None:
        self._cov_callbacks[process_id] = callback

    async def _dispatch_cov(self, apdu: Any) -> None:
        proc_id = int(apdu.subscriberProcessIdentifier)
        callback = self._cov_callbacks.get(proc_id)
        if callback is None:
            return
        obj_id = f"{apdu.monitoredObjectIdentifier[0]},{apdu.monitoredObjectIdentifier[1]}"
        present_val = None
        for prop_val in apdu.listOfValues:
            if str(prop_val.propertyIdentifier) in ("present-value", "presentValue"):
                any_val = prop_val.propertyValue
                if getattr(any_val, "tagList", None):
                    try:
                        present_val = _normalize_value(any_val.tagList[0].app_to_object())
                    except ValueError:
                        present_val = None
                break
        await callback(BacnetPointValue(object_id=obj_id, value=present_val, source="cov"))

    async def do_UnconfirmedCOVNotificationRequest(self, apdu: Any) -> None:
        await self._dispatch_cov(apdu)

    async def do_ConfirmedCOVNotificationRequest(self, apdu: Any) -> None:
        await self._dispatch_cov(apdu)
        await self.response(SimpleAckPDU(context=apdu))  # type: ignore[attr-defined]


class _BridgeApplication(_BridgeCovMixin, NormalApplication):
    """Application bacpypes3 standard avec support COV."""


class _BridgeForeignApplication(_BridgeCovMixin, ForeignApplication):
    """Application bacpypes3 en mode Foreign Device (traversée BBMD/VLAN)."""


class BacnetIpTransport:
    """Implémentation BACnet/IP du protocole TransportBackend."""

    def __init__(
        self,
        address: str = "0.0.0.0/24",
        port: int = 47808,
        device_id: int = 99001,
        bbmd_address: str | None = None,
        fdr_ttl_s: int = 60,
    ) -> None:
        self._address = address if ":" in address else f"{address}:{port}"
        self._device_id = device_id
        self._bbmd_address = bbmd_address
        self._fdr_ttl_s = fdr_ttl_s
        self._app: _BridgeApplication | _BridgeForeignApplication | None = None
        self._next_proc_id = 1

    async def start(self) -> None:
        """Démarre la pile BACnet/IP bacpypes3 (Normal ou Foreign Device)."""
        if self._app is not None:
            return
        device = DeviceObject(
            objectIdentifier=("device", self._device_id),
            objectName="bacnet2mqtt-bridge",
            vendorIdentifier=999,
        )
        if self._bbmd_address:
            app = _BridgeForeignApplication(device, Address(self._address))
            app.register(Address(self._bbmd_address), self._fdr_ttl_s)
            self._app = app
            logger.info(
                "Pile BACnet/IP démarrée en Foreign Device sur %s (BBMD=%s, TTL=%ss)",
                self._address,
                self._bbmd_address,
                self._fdr_ttl_s,
            )
        else:
            self._app = _BridgeApplication(device, Address(self._address))
            logger.info("Pile BACnet/IP démarrée sur %s (device=%s)", self._address, self._device_id)

    async def stop(self) -> None:
        """Arrête proprement la pile BACnet/IP."""
        if self._app is not None:
            self._app.close()
            self._app = None
            logger.info("Pile BACnet/IP arrêtée")

    @property
    def app(self) -> _BridgeApplication | _BridgeForeignApplication:
        if self._app is None:
            raise RuntimeError("BacnetIpTransport n'est pas démarré")
        return self._app

    async def discover(self, target_ip: str | None = None) -> list[dict[str, Any]]:
        """Envoie un Who-Is (broadcast ou ciblé) et retourne les appareils découverts."""
        addr = Address(target_ip) if target_ip else None
        i_ams = await self.app.who_is(address=addr)
        devices: list[dict[str, Any]] = []
        for i_am in i_ams:
            dev_id = i_am.iAmDeviceIdentifier[1]
            devices.append(
                {
                    "device_id": int(dev_id),
                    "address": str(i_am.pduSource),
                    "max_apdu": int(i_am.maxAPDULengthAccepted),
                    "segmentation": str(i_am.segmentationSupported),
                }
            )
        return devices

    async def read_object_list(self, address: str, device_id: int) -> list[str]:
        """Lit la liste des objets d'un automate BACnet."""
        try:
            obj_list = await self.app.read_object_list(
                Address(address), ObjectIdentifier(("device", device_id))
            )
        except ErrorRejectAbortNack as exc:
            raise BacnetError(str(exc)) from exc
        return [
            f"{obj_id[0]},{obj_id[1]}"
            for obj_id in obj_list
            if str(obj_id[0]) not in ("device", "networkPort", "network-port")
        ]

    async def read_property(
        self, address: str, object_id: str, property_id: str = "presentValue"
    ) -> Any:
        """Lit une propriété unique sur un objet BACnet."""
        try:
            raw = await self.app.read_property(Address(address), object_id, property_id)
        except ErrorRejectAbortNack as exc:
            raise BacnetError(str(exc)) from exc
        return _normalize_value(raw)

    async def read_points_batch(
        self,
        address: str,
        object_ids: list[str],
        supports_rpm: bool = True,
        batch_size: int = 20,
        properties: tuple[str, ...] = ("presentValue",),
    ) -> list[BacnetPointValue]:
        """Lit un lot d'objets via RPM avec repli automatique sur ReadProperty."""
        results: list[BacnetPointValue] = []
        addr = Address(address)

        for i in range(0, len(object_ids), batch_size):
            chunk = object_ids[i : i + batch_size]
            if supports_rpm:
                try:
                    param_list = [(obj_id, list(properties)) for obj_id in chunk]
                    rpm_res = await self.app.read_property_multiple(addr, param_list)
                    by_obj: dict[str, dict[str, Any]] = {}
                    for obj_id, prop_id, _idx, val in rpm_res:
                        key = f"{obj_id[0]},{obj_id[1]}"
                        prop_name = str(prop_id)
                        if prop_name == "present-value":
                            prop_name = "presentValue"
                        by_obj.setdefault(key, {})[prop_name] = _normalize_value(val)
                    for obj_id in chunk:
                        props = by_obj.get(obj_id, {})
                        results.append(
                            BacnetPointValue(
                                object_id=obj_id,
                                value=props.get("presentValue"),
                                unit=props.get("units"),
                                source="poll",
                            )
                        )
                    continue
                except (Exception, ErrorRejectAbortNack) as exc:  # noqa: BLE001 - repli sur ReadProperty
                    logger.debug("RPM échoué sur %s (%s), repli ReadProperty", address, exc)

            for obj_id in chunk:
                try:
                    val = await self.read_property(address, obj_id, "presentValue")
                    results.append(BacnetPointValue(object_id=obj_id, value=val, source="poll"))
                except Exception as exc:  # noqa: BLE001 - tolérance par objet lors du polling
                    logger.warning("Lecture échouée pour %s sur %s: %s", obj_id, address, exc)

        return results

    async def write_property(
        self,
        address: str,
        object_id: str,
        value: Any,
        priority: int | None = 16,
    ) -> None:
        """Écrit une valeur (ou Null pour relinquish) sur un objet BACnet."""
        payload = Null(()) if value is None else value
        try:
            await self.app.write_property(
                Address(address),
                object_id,
                "presentValue",
                payload,
                priority=priority,
            )
        except ErrorRejectAbortNack as exc:
            raise BacnetError(str(exc)) from exc

    async def subscribe_cov(
        self,
        address: str,
        object_id: str,
        lifetime_s: int,
        callback: CovCallback,
    ) -> None:
        """Souscrit aux notifications COV sur un objet BACnet."""
        proc_id = self._next_proc_id
        self._next_proc_id += 1
        self.app.register_cov_callback(proc_id, callback)

        vendor_info = await self.app.get_vendor_info(device_address=Address(address))
        parsed_obj = await self.app.parse_object_identifier(object_id, vendor_info=vendor_info)
        req = SubscribeCOVRequest(
            subscriberProcessIdentifier=proc_id,
            monitoredObjectIdentifier=parsed_obj,
            issueConfirmedNotifications=False,
            lifetime=lifetime_s,
            destination=Address(address),
        )
        try:
            await asyncio.wait_for(self.app.request(req), timeout=5.0)
        except ErrorRejectAbortNack as exc:
            raise BacnetError(str(exc)) from exc
