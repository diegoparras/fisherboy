"""Las rutas de la extensión de Chrome. Ver docs/EXTENSION.md.

Dos puertas distintas:
  - con la sesión de Fisherboy (la cookie), en la pantalla: vincular un navegador, ver los
    vinculados y revocarlos;
  - con el token del vínculo (`Authorization: Bearer fbx_...`), desde la extensión: todo lo
    demás. La cookie no abre estas, y el token no abre ninguna otra ruta.

- `POST   /api/extension/vincular`        {nombre} → {token, id, vence}
- `GET    /api/extension/vinculos`        los míos (`?todos=1`, sólo dios: los de todos)
- `DELETE /api/extension/vinculos/{id}`   revoca (uno ajeno, sólo dios)
- `GET    /api/extension/estado`          (token) versión, vencimiento y qué puede
"""
from __future__ import annotations

from fastapi import FastAPI, HTTPException, Request, Response

from .. import __version__
from ..logging import get_logger
from ..security import auth
from ..vinculos import nombre_valido
from .contexto import SIN_VINCULOS, Contexto

log = get_logger("fisherboy.api")


def _quien(request: Request) -> tuple[str, str]:
    """(rol, dueño) de quien está en la pantalla. Vincular pide alguien que vuelva a ser el
    mismo al entrar de nuevo: un visitante o una sesión sin persona no tienen dónde volver."""
    rol = auth.role_from_request(request)
    if rol is None:
        raise HTTPException(status_code=401, detail="Necesitás iniciar sesión.")
    if not auth.caps_for(rol).get("extension"):
        raise HTTPException(status_code=403, detail=f"Tu rol '{rol}' no usa la extensión.")
    dueno = auth.dueno_de(request)
    if not dueno or dueno.startswith("s:"):
        raise HTTPException(status_code=403,
                            detail="Para vincular la extensión hace falta entrar con tu usuario.")
    return rol, dueno


def registrar(app: FastAPI, ctx: Contexto) -> None:
    settings = ctx.settings

    def _vinculos():
        if ctx.vinculos is None or not ctx.vinculos.disponible():
            raise HTTPException(status_code=503, detail=SIN_VINCULOS)
        return ctx.vinculos

    @app.post("/api/extension/vincular")
    async def vincular(request: Request, cuerpo: dict):
        rol, dueno = _quien(request)
        try:
            nombre = nombre_valido(cuerpo.get("nombre"))
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        vs = _vinculos()
        quien = auth.nombre_de(request) or dueno
        token, fila = vs.crear(dueno, rol, nombre, quien)
        log.info("extensión vinculada", extra={"rol": rol})
        return {"token": token, "id": fila["id"], "vence": fila["vence"]}

    @app.get("/api/extension/vinculos")
    async def listar(request: Request, todos: int = 0):
        rol, dueno = _quien(request)
        if ctx.vinculos is None or not ctx.vinculos.disponible():
            return {"vinculos": [], "disponible": False}
        return {"vinculos": ctx.vinculos.listar(dueno, todos=bool(todos) and rol == "dios"),
                "disponible": True}

    @app.delete("/api/extension/vinculos/{id_}", status_code=204)
    async def revocar(request: Request, id_: str):
        rol, dueno = _quien(request)
        if not _vinculos().revocar(dueno, id_, es_dios=rol == "dios"):
            raise HTTPException(status_code=404, detail="No hay un vínculo con ese id.")
        return Response(status_code=204)

    @app.get("/api/extension/estado")
    async def estado(request: Request):
        v = ctx.vinculo(request)
        return {"version": __version__, "vence": v.vence, "nombre": v.nombre,
                "capture": bool(auth.caps_for(v.rol).get("capture")),
                "sesion_dias": max(1, settings.browser_session_ttl_s // 86_400)}
