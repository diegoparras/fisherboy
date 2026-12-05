"""Las sesiones de navegador guardadas, para la pantalla «Sesiones».

- `GET    /api/sesiones`            las del dueño: nombre, sitio, cuándo se guardó y cuándo vence
- `DELETE /api/sesiones/{nombre}`   borrar una

Nunca devuelven el estado (son cookies vivas). Se crean como siempre: con el login en pantalla,
el VNC, el agente o un trabajo con `session`. Piden lo mismo que abrir un navegador (`capture`).
"""
from __future__ import annotations

from fastapi import FastAPI, HTTPException, Request, Response

from .contexto import Contexto


def registrar(app: FastAPI, ctx: Contexto) -> None:
    @app.get("/api/sesiones")
    async def sesiones_lista(request: Request):
        dueno = ctx.login_ident(request)
        return {"sesiones": ctx.login_store().listar(dueno),
                "persistentes": ctx.sesiones_persistentes()}

    @app.delete("/api/sesiones/{nombre}", status_code=204)
    async def sesiones_borrar(nombre: str, request: Request):
        dueno = ctx.login_ident(request)
        if not ctx.login_store().delete(dueno, nombre):
            raise HTTPException(status_code=404, detail="Esa sesión no está guardada.")
        return Response(status_code=204)
