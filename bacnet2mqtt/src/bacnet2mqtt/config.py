"""Modèles de configuration et de profils pour bacnet2mqtt."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class MqttConfig(BaseModel):
    """Paramètres de connexion au broker MQTT."""

    host: str = "localhost"
    port: int = Field(default=1883, ge=1, le=65535)
    username: str = ""
    password: str = ""
    base_topic: str = "bacnet2mqtt"
    discovery_prefix: str = "homeassistant"


class PointRule(BaseModel):
    """Règle de décodage et d'exposition pour un point ou un motif d'objets."""

    match: str = Field(description="Identifiant exact (ex. 'analog-input,6') ou regex sur le nom")
    scale: float = 1.0
    offset: float = 0.0
    ignore_values: list[float | int] = Field(default_factory=list)
    unit: str | None = None
    device_class: str | None = None
    state_class: str | None = None
    ha_component: Literal["sensor", "binary_sensor", "switch", "number", "select"] | None = None
    writable: bool = False
    min_value: float | None = None
    max_value: float | None = None
    allowed_values: list[int | float | str] = Field(default_factory=list)


class DeviceProfile(BaseModel):
    """Profil d'adaptation pour une famille d'automates BACnet."""

    name: str
    exclude_name_patterns: list[str] = Field(default_factory=list)
    supports_cov: bool = True
    supports_rpm: bool = True
    supports_segmentation: bool = True
    supports_priority_array: bool = True
    rpm_batch_size: int = Field(default=20, ge=1, le=100)
    rules: list[PointRule] = Field(default_factory=list)


class ClimatePairingConfig(BaseModel):
    """Appariement de points BACnet en une entité climate Home Assistant."""

    slug: str
    name: str
    current_temp_object: str
    target_temp_object: str
    mode_object: str | None = None
    min_temp: float = 10.0
    max_temp: float = 30.0
    temp_step: float = 0.5
    modes: list[str] = Field(default_factory=lambda: ["off", "auto"])


class DeviceConfig(BaseModel):
    """Configuration d'un automate BACnet/IP cible."""

    slug: str
    device_id: int = Field(ge=0, le=4194302)
    ip: str | None = None
    profile: str = "auto"
    poll_interval_s: int = Field(default=30, ge=5)
    cov_lifetime_s: int = Field(default=300, ge=30)
    climates: list[ClimatePairingConfig] = Field(default_factory=list)


class BridgeConfig(BaseModel):
    """Configuration racine du service bacnet2mqtt."""

    log_level: Literal["debug", "info", "warning", "error"] = "info"
    bacnet_ip: str = "0.0.0.0/24"
    bacnet_port: int = Field(default=47808, ge=1, le=65535)
    device_id: int = Field(default=99001, ge=1, le=4194302)
    bbmd_address: str | None = None
    fdr_ttl_s: int = Field(default=60, ge=10, le=3600)
    ingress_port: int = Field(default=8099, ge=1, le=65535)
    mqtt: MqttConfig = Field(default_factory=MqttConfig)
    profiles: dict[str, DeviceProfile] = Field(default_factory=dict)
    devices: list[DeviceConfig] = Field(default_factory=list)
