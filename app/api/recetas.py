"""La biblioteca de recetas del agente (ver app/recetas.py).

- `GET    /api/recetas`        las del dueño, sin los pasos
- `POST   /api/recetas`        una nueva
- `GET    /api/recetas/{id}`   una, con los pasos (es también la exportación)
- `PUT    /api/recetas/{id}`   cambiar lo que venga
- `DELETE /api/recetas/{id}`   borrarla

Piden lo mismo que el agente: una sesión con un rol que pueda abrir un navegador (`capture`).
Cada uno ve sólo las suyas, también `dios`.
"""
from __future__ import annotations

import json
import sqlite3

from fastapi import FastAPI, HTTPException, Request, Response

from ..almacen import AlmacenNoDisponible
from ..recetas import RECETA_MAX_BYTES, Llena
from .contexto import Contexto

# Lo que se lee del cuerpo como mucho: la receta (64 KB) y un margen para el resto.
_CUERPO_MAX = RECETA_MAX_BYTES + 4 * 1024


def registrar(app: FastAPI, ctx: Contexto) -> None:
    recetas = ctx.recetas

    def _sin_donde() -> HTTPException:
        return HTTPException(status_code=503,
                             detail="Las recetas necesitan un volumen de datos (DATA_DIR).")

    def _ocupado() -> HTTPException:
        return HTTPException(status_code=503, detail="No se pudo guardar. Probá de nuevo en un momento.")

    def _no_esta() -> HTTPException:
        return HTTPException(status_code=404, detail="Esa receta no existe.")

    async def _cuerpo(request: Request):
        crudo = await request.body()
        if len(crudo) > _CUERPO_MAX:
            raise HTTPException(status_code=413,
                                detail=f"La receta pasa de {RECETA_MAX_BYTES // 1024} KB.")
        try:
            datos = json.loads(crudo or b"{}")
        except ValueError as e:
            raise HTTPException(status_code=400, detail="El cuerpo no es JSON.") from e
        return datos            # que sea un objeto lo revisa app/recetas.py (400)

    @app.get("/api/recetas")
    async def recetas_lista(request: Request):
        dueno = ctx.login_ident(request)
        return {"recetas": recetas.listar(dueno), "tope": recetas.maximo,
                "disponible": recetas.disponible()}

    @app.post("/api/recetas", status_code=201)
    async def recetas_crear(request: Request):
        dueno = ctx.login_ident(request)
        datos = await _cuerpo(request)
        try:
            return recetas.crear(dueno, datos)
        except Llena as e:
            raise HTTPException(status_code=409, detail=str(e)) from e
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        except AlmacenNoDisponible as e:
            raise _sin_donde() from e
        except sqlite3.Error as e:
            raise _ocupado() from e

    @app.get("/api/recetas/{receta_id}")
    async def recetas_una(receta_id: str, request: Request):
        receta = recetas.leer(ctx.login_ident(request), receta_id)
        if receta is None:
            raise _no_esta()
        return receta

    @app.put("/api/recetas/{receta_id}")
    async def recetas_cambiar(receta_id: str, request: Request):
        dueno = ctx.login_ident(request)
        datos = await _cuerpo(request)
        try:
            receta = recetas.cambiar(dueno, receta_id, datos)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        except AlmacenNoDisponible as e:
            raise _sin_donde() from e
        except sqlite3.Error as e:
            raise _ocupado() from e
        if receta is None:
            raise _no_esta()
        return receta

    @app.delete("/api/recetas/{receta_id}", status_code=204)
    async def recetas_borrar(receta_id: str, request: Request):
        dueno = ctx.login_ident(request)
        try:
            borrada = recetas.borrar(dueno, receta_id)
        except AlmacenNoDisponible as e:
            raise _sin_donde() from e
        except sqlite3.Error as e:
            raise _ocupado() from e
        if not borrada:
            raise _no_esta()
        return Response(status_code=204)
