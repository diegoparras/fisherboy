"""Rutas de sistema: salud, novedades y métricas.

- `GET /healthz`        vivo, modo y versión (no pide sesión)
- `GET /api/novedades`  qué cambió entre versiones (sale del CHANGELOG.md)
- `GET /metrics`        telemetría; pide sesión si hay auth configurada

Son tres funciones y no una porque `create_app` las registra en tres momentos distintos, para
no mover el orden de las rutas (ver el comentario de allá).
"""
from __future__ import annotations

from fastapi import FastAPI, HTTPException, Request, Response

from .. import __version__, novedades
from ..config import Settings
from ..security import auth


def registrar_salud(app: FastAPI, settings: Settings) -> None:
    @app.get("/healthz")
    async def healthz():
        return {"status": "ok", "app_mode": settings.app_mode.value, "version": __version__,
                "download_mode": settings.file_download_mode}


def registrar_novedades(app: FastAPI) -> None:
    # Qué cambió desde la última versión que vio este navegador (sale del CHANGELOG.md).
    # ?desde=X.Y.Z -> las posteriores hasta la actual; sin desde -> solo la actual;
    # ?todas=1 -> el historial hasta la que corre. Misma auth que el resto de la API.
    @app.get("/api/novedades")
    async def get_novedades(request: Request, desde: str | None = None, todas: str | None = None):
        if auth.role_from_request(request) is None:
            raise HTTPException(status_code=401, detail="Necesitás iniciar sesión.")
        versiones = novedades.todas()
        if todas == "1":
            elegidas = novedades.hasta(versiones, __version__)
        else:
            vista = desde if novedades.es_version(desde) else None
            elegidas = novedades.desde(versiones, vista, __version__)
        return {"version": __version__, "versiones": [v.a_dict() for v in elegidas]}


def registrar_metricas(app: FastAPI) -> None:
    @app.get("/metrics", include_in_schema=False)
    async def metrics(request: Request):
        # Si hay auth configurada, /metrics también la exige (no exponer telemetría abierta).
        if auth.auth_enabled() and auth.role_from_request(request) is None:
            raise HTTPException(status_code=401, detail="Necesitás iniciar sesión.")
        from ..obs.metrics import get_metrics

        body, ctype = get_metrics().render()
        return Response(content=body, media_type=ctype)
