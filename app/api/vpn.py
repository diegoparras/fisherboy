"""La salida por Proton VPN (ver app/vpn/).

- `GET /api/vpn`   si está configurada, y los países y servidores que se pueden elegir

Para usarla, en cualquier ruta que acepte un proxy se manda `proton:AR` o `proton:AR-53`.
"""
from __future__ import annotations

from fastapi import FastAPI, HTTPException, Request

from ..security import auth
from ..vpn import cliente
from ..vpn.catalogo import catalogo
from .contexto import Contexto


def registrar(app: FastAPI, ctx: Contexto) -> None:
    @app.get("/api/vpn")
    async def vpn(request: Request):
        rol = auth.role_from_request(request)
        if rol is None:
            raise HTTPException(status_code=401, detail="Necesitás iniciar sesión.")
        if not auth.caps_for(rol).get("proxy"):
            raise HTTPException(status_code=403, detail=f"Tu rol '{rol}' no habilita usar proxy.")
        if not cliente.disponible(ctx.settings):
            return {"disponible": False, "paises": []}
        cat = catalogo()
        return {"disponible": True, "actualizado": cat.actualizado, "paises": [
            {"codigo": codigo, "nombre": nombre,
             "servidores": [{"id": s.id, "ciudad": s.ciudad} for s in cat.por_pais[codigo]]}
            for codigo, nombre in cat.paises.items()]}
