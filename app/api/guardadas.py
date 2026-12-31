"""Las sesiones de navegador guardadas, para la pantalla «Sesiones».

- `GET    /api/sesiones`            las del dueño: nombre, sitio, cuándo se guardó y cuándo vence
- `POST   /api/sesiones`            guardar una con cookies pegadas (`{nombre, url, cookies}`)
- `DELETE /api/sesiones/{nombre}`   borrar una

Nunca devuelven el estado (son cookies vivas). También las crean el login en pantalla, el VNC,
el agente, la extensión y un trabajo con `session`. Piden lo mismo que abrir un navegador
(`capture`).
"""
from __future__ import annotations

import json
import time

from fastapi import FastAPI, HTTPException, Request, Response

from ..fetchers.session_store import MAX_STATE_BYTES, _slug
from ..security.cookies import cookies_a_estado
from .contexto import Contexto

_TEXTO_MAX = 2 * 1024 * 1024        # un cookies.txt de todo el navegador, holgado


def registrar(app: FastAPI, ctx: Contexto) -> None:
    @app.get("/api/sesiones")
    async def sesiones_lista(request: Request):
        dueno = ctx.login_ident(request)
        return {"sesiones": ctx.login_store().listar(dueno),
                "persistentes": ctx.sesiones_persistentes()}

    @app.post("/api/sesiones", status_code=201)
    async def sesiones_guardar(request: Request, cuerpo: dict):
        """Las cookies que pegó la persona pasan a ser una sesión con nombre. No las devuelve."""
        dueno = ctx.login_ident(request)
        crudo = cuerpo.get("nombre")
        nombre = _slug(crudo if isinstance(crudo, str) else "")
        if not nombre.strip("-"):
            raise HTTPException(status_code=400, detail="Poné un nombre para la sesión.")
        texto = cuerpo.get("cookies")
        if isinstance(texto, str) and len(texto) > _TEXTO_MAX:
            raise HTTPException(status_code=413, detail="El archivo de cookies es demasiado grande.")
        try:
            estado = cookies_a_estado(texto if isinstance(texto, str) else "",
                                      str(cuerpo.get("url") or ""))
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        if len(json.dumps(estado)) > MAX_STATE_BYTES:
            raise HTTPException(status_code=413, detail="La sesión pesa demasiado: no se guardó.")
        if not ctx.login_store().save(dueno, nombre, estado):
            raise HTTPException(status_code=503, detail="No se pudo guardar la sesión; probá de nuevo.")
        return {"nombre": nombre, "cookies": len(estado["cookies"]),
                "vence": int(time.time()) + ctx.settings.browser_session_ttl_s,
                "persistente": ctx.sesiones_persistentes()}

    @app.delete("/api/sesiones/{nombre}", status_code=204)
    async def sesiones_borrar(nombre: str, request: Request):
        dueno = ctx.login_ident(request)
        if not ctx.login_store().delete(dueno, nombre):
            raise HTTPException(status_code=404, detail="Esa sesión no está guardada.")
        return Response(status_code=204)
