"""Point d'entrée principal pour bacnet2mqtt (Add-on HA & autonome)."""

from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path

import uvicorn
import yaml
from fastapi import FastAPI

from bacnet2mqtt import __version__
from bacnet2mqtt.bacnet_ip import BacnetIpTransport
from bacnet2mqtt.config import BridgeConfig, MqttConfig
from bacnet2mqtt.engine import BridgeEngine
from bacnet2mqtt.mqtt_client import AiomqttPublisher, HaMqttMapper
from bacnet2mqtt.web import create_web_router

logger = logging.getLogger("bacnet2mqtt")

app = FastAPI(title="bacnet2mqtt", version=__version__)
_engine_ref: BridgeEngine | None = None
_config_ref: BridgeConfig | None = None


@app.get("/health")
async def health() -> dict[str, str]:
    """Point de contrôle de santé pour l'Add-on et Docker."""
    return {"status": "ok", "version": __version__}


def load_config_from_env() -> BridgeConfig:
    """Charge la configuration depuis B2M_CONFIG_FILE (YAML) ou les variables d'env."""
    config_file = os.getenv("B2M_CONFIG_FILE", "")
    if config_file and Path(config_file).is_file():
        data = yaml.safe_load(Path(config_file).read_text(encoding="utf-8")) or {}
        return BridgeConfig.model_validate(data)

    return BridgeConfig(
        log_level=os.getenv("B2M_LOG_LEVEL", "info").lower(),  # type: ignore[arg-type]
        bacnet_ip=os.getenv("B2M_BACNET_IP", "0.0.0.0/24"),
        bacnet_port=int(os.getenv("B2M_BACNET_PORT", "47808")),
        device_id=int(os.getenv("B2M_DEVICE_ID", "99001")),
        bbmd_address=os.getenv("B2M_BBMD_ADDRESS") or None,
        fdr_ttl_s=int(os.getenv("B2M_FDR_TTL_S", "60")),
        ingress_port=int(os.getenv("B2M_INGRESS_PORT", "8099")),
        mqtt=MqttConfig(
            host=os.getenv("B2M_MQTT_HOST", "localhost"),
            port=int(os.getenv("B2M_MQTT_PORT", "1883")),
            username=os.getenv("B2M_MQTT_USERNAME", ""),
            password=os.getenv("B2M_MQTT_PASSWORD", ""),
            discovery_prefix=os.getenv("B2M_DISCOVERY_PREFIX", "homeassistant"),
        ),
    )


app.include_router(
    create_web_router(
        get_engine=lambda: _engine_ref,
        get_config=lambda: _config_ref or load_config_from_env(),
    )
)


async def run() -> None:
    """Démarre la pile BACnet/IP, le client MQTT, le moteur et FastAPI Ingress."""
    global _engine_ref, _config_ref
    cfg = load_config_from_env()
    _config_ref = cfg
    logging.basicConfig(level=getattr(logging, cfg.log_level.upper(), logging.INFO))
    logger.info("Démarrage bacnet2mqtt v%s sur le port Ingress %s", __version__, cfg.ingress_port)

    transport = BacnetIpTransport(
        address=cfg.bacnet_ip,
        port=cfg.bacnet_port,
        device_id=cfg.device_id,
        bbmd_address=cfg.bbmd_address,
        fdr_ttl_s=cfg.fdr_ttl_s,
    )
    await transport.start()

    server = uvicorn.Server(
        uvicorn.Config(app, host="0.0.0.0", port=cfg.ingress_port, log_level=cfg.log_level)
    )

    try:
        async with AiomqttPublisher(cfg.mqtt) as publisher:
            mapper = HaMqttMapper(cfg.mqtt, publisher)
            engine = BridgeEngine(cfg, transport, mapper)
            _engine_ref = engine

            async def _mqtt_cmd_loop() -> None:
                async for topic, payload in publisher.iter_messages():
                    await engine.handle_mqtt_command(topic, payload)

            engine_task = asyncio.create_task(engine.run_forever())
            cmd_task = asyncio.create_task(_mqtt_cmd_loop())
            try:
                await server.serve()
            finally:
                engine.stop()
                cmd_task.cancel()
                await asyncio.gather(engine_task, cmd_task, return_exceptions=True)
    finally:
        _engine_ref = None
        await transport.stop()


if __name__ == "__main__":
    asyncio.run(run())
