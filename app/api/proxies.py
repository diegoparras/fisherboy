"""Los proxies guardados de cada dueño (ver app/proxies_guardados.py).

- `GET    /api/proxies`        los del dueño: nombre y servidor, nunca el usuario ni la clave
- `POST   /api/proxies`        guardar uno (`{nombre, proxy}`); con un nombre repetido lo cambia
- `DELETE /api/proxies/{id}`   borrarlo

Piden un rol que pueda usar proxy. Para usar uno guardado, en cualquier ruta que acepte un
proxy se manda `guardado:<nombre>`.
"""
from __future__ import annotations

import sqlite3

from fastapi import FastAPI, HTTPException, Request, Response

from ..almacen import AlmacenNoDisponible
from ..proxies_guardados import PREFIJO, Lleno
from ..security import auth
from ..vpn.cliente import es_vpn
from .contexto import Contexto

SIN_DONDE = "Guardar proxies necesita DATA_DIR (un volumen) y SECRET_KEY en el servidor."


def registrar(app: FastAPI, ctx: Contexto) -> None:
    proxies = ctx.proxies

    def _dueno(request: Request) -> str:
        rol = auth.role_from_request(request)
        dueno = auth.dueno_de(request) if rol else None
        if rol is None or not dueno:
            raise HTTPException(status_code=401, detail="Necesitás iniciar sesión.")
        if not auth.caps_for(rol).get("proxy"):
            raise HTTPException(status_code=403, detail=f"Tu rol '{rol}' no habilita usar proxy.")
        return dueno

    @app.get("/api/proxies")
    async def proxies_lista(request: Request):
        dueno = _dueno(request)
        return {"proxies": proxies.listar(dueno), "disponible": proxies.disponible(),
                "tope": proxies.maximo}

    @app.post("/api/proxies", status_code=201)
    async def proxies_guardar(request: Request, cuerpo: dict):
        dueno = _dueno(request)
        proxy = str(cuerpo.get("proxy") or "").strip()
        if proxy.lower().startswith(PREFIJO):
            raise HTTPException(status_code=400, detail="Ese proxy ya está guardado.")
        if es_vpn(proxy):
            raise HTTPException(status_code=400, detail="La salida por Proton no hace falta "
                                                        "guardarla: se elige por país.")
        proxy = ctx.proxy_valido(proxy)
        try:
            return proxies.guardar(dueno, cuerpo.get("nombre"), proxy)
        except Lleno as e:
            raise HTTPException(status_code=409, detail=str(e)) from e
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        except AlmacenNoDisponible as e:
            raise HTTPException(status_code=503, detail=SIN_DONDE) from e
        except sqlite3.Error as e:
            raise HTTPException(status_code=503,
                                detail="No se pudo guardar. Probá de nuevo en un momento.") from e

    @app.delete("/api/proxies/{proxy_id}", status_code=204)
    async def proxies_borrar(proxy_id: str, request: Request):
        dueno = _dueno(request)
        try:
            borrado = proxies.borrar(dueno, proxy_id)
        except AlmacenNoDisponible as e:
            raise HTTPException(status_code=503, detail=SIN_DONDE) from e
        except sqlite3.Error as e:
            raise HTTPException(status_code=503,
                                detail="No se pudo borrar. Probá de nuevo en un momento.") from e
        if not borrado:
            raise HTTPException(status_code=404, detail="Ese proxy no está guardado.")
        return Response(status_code=204)
