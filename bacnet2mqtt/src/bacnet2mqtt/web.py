"""Routeur FastAPI et interface Web compatible Home Assistant Ingress."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from bacnet2mqtt import __version__
from bacnet2mqtt.config import BridgeConfig
from bacnet2mqtt.write_guard import WriteRejectedError

if TYPE_CHECKING:
    from bacnet2mqtt.engine import BridgeEngine

STATIC_DIR = Path(__file__).resolve().parent / "static"


class ExposeRequest(BaseModel):
    exposed: bool


class WriteRequest(BaseModel):
    payload: str


def create_web_router(
    get_engine: Callable[[], BridgeEngine | None],
    get_config: Callable[[], BridgeConfig],
) -> APIRouter:
    """Construit les routes REST et la page d'accueil Ingress."""
    router = APIRouter()

    @router.get("/", response_class=HTMLResponse)
    async def index() -> str:
        return (STATIC_DIR / "index.html").read_text(encoding="utf-8")

    @router.get("/api/status")
    async def api_status() -> dict[str, object]:
        cfg = get_config()
        engine = get_engine()
        runtimes = engine.runtimes if engine else {}
        return {
            "version": __version__,
            "bbmd_address": cfg.bbmd_address,
            "devices_count": len(runtimes),
            "points_count": sum(len(rt.points) for rt in runtimes.values()),
        }

    @router.get("/api/devices")
    async def api_devices() -> list[dict[str, object]]:
        engine = get_engine()
        if engine is None:
            return []
        return [
            {
                "slug": slug,
                "device_id": rt.config.device_id,
                "address": rt.address,
                "profile": rt.config.profile,
                "cov_active": rt.cov_active,
                "last_poll_ok": rt.last_poll_ok,
                "points_count": len(rt.points),
                "exposed_count": sum(1 for p in rt.points if p.exposed),
            }
            for slug, rt in engine.runtimes.items()
        ]

    @router.get("/api/devices/{slug}/points")
    async def api_device_points(
        slug: str,
        q: str = Query(default="", description="Filtre texte sur nom ou object_id"),
    ) -> list[dict[str, object]]:
        engine = get_engine()
        if engine is None or slug not in engine.runtimes:
            raise HTTPException(status_code=404, detail=f"Appareil '{slug}' introuvable")
        rt = engine.runtimes[slug]
        needle = q.strip().lower()
        return [
            {
                "object_id": p.object_id,
                "point_slug": p.metadata.point_slug,
                "name": p.metadata.name,
                "ha_component": p.metadata.ha_component,
                "unit": p.metadata.unit,
                "writable": p.metadata.writable,
                "exposed": p.exposed,
                "last_value": p.last_value,
                "last_source": p.last_source,
                "last_updated": p.last_updated,
            }
            for p in rt.points
            if not needle or needle in p.metadata.name.lower() or needle in p.object_id.lower()
        ]

    @router.post("/api/devices/{slug}/points/{point_slug}/expose")
    async def api_toggle_expose(
        slug: str, point_slug: str, body: ExposeRequest
    ) -> dict[str, object]:
        engine = get_engine()
        if engine is None:
            raise HTTPException(status_code=503, detail="Moteur non démarré")
        try:
            pt = engine.set_point_exposed(slug, point_slug, body.exposed)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {"point_slug": pt.metadata.point_slug, "exposed": pt.exposed}

    @router.post("/api/devices/{slug}/points/{point_slug}/write")
    async def api_write_point(
        slug: str, point_slug: str, body: WriteRequest
    ) -> dict[str, object]:
        engine = get_engine()
        if engine is None:
            raise HTTPException(status_code=503, detail="Moteur non démarré")
        try:
            val = await engine.write_point_from_ui(slug, point_slug, body.payload)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except WriteRejectedError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"point_slug": point_slug, "value": val}

    @router.post("/api/devices/{slug}/rescan")
    async def api_rescan(slug: str) -> dict[str, object]:
        engine = get_engine()
        if engine is None:
            raise HTTPException(status_code=503, detail="Moteur non démarré")
        try:
            rt = await engine.rescan_device(slug)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {"slug": slug, "points_count": len(rt.points)}

    return router
