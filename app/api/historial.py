"""El historial por la API: lo que quedó guardado de lo scrapeado.

- `GET    /api/historial`        las filas de quien pregunta, cuánto ocupan y los topes
- `GET    /api/historial/{id}`   el resultado guardado (la forma de `GET /api/jobs/{id}`)
- `DELETE /api/historial/{id}`   borra uno
- `DELETE /api/historial`        borra todo lo suyo

Cada uno ve lo suyo y nada más: tampoco `dios` ve el historial de otro (lo de otro es 404).
Un visitante anónimo no es dueño de nada, así que no tiene historial. Sin almacén las rutas
contestan vacío con `"disponible": false`.
"""
from __future__ import annotations

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

from ..logging import get_logger
from ..security import auth
from .contexto import Contexto

log = get_logger("fisherboy.api")


def registrar(app: FastAPI, ctx: Contexto) -> None:
    historial = ctx.historial

    def _dueno(request: Request) -> str:
        rol = auth.role_from_request(request)
        if rol is None:
            raise HTTPException(status_code=401, detail="Necesitás iniciar sesión.")
        if not auth.caps_for(rol).get("historial"):
            raise HTTPException(status_code=403,
                                detail=f"Tu rol '{rol}' no habilita el historial.")
        dueno = auth.dueno_de(request)
        if dueno is None:
            raise HTTPException(status_code=403,
                                detail="Para tener historial necesitás iniciar sesión.")
        return dueno

    def _olvidar_en_redis(dueno: str, ids: list[str]) -> None:
        """Lo borrado tampoco queda en Redis: si no, se seguiría viendo por su id hasta que
        venza, y un aviso repetido lo traería de vuelta. Si Redis no contesta, vence solo."""
        try:
            cola = ctx.queue()
            for job_id in ids:
                sobre = cola.get(job_id)
                if sobre is not None and sobre.meta.get("dueno") == dueno:
                    cola.olvidar(sobre)
        except Exception as e:  # noqa: BLE001
            log.warning("lo borrado del historial sigue en Redis hasta que venza (%s)",
                        type(e).__name__)

    @app.get("/api/historial")
    async def listar(request: Request):
        dueno = _dueno(request)
        ctx.recolector.pasada()         # lo que terminó recién también tiene que estar
        return {"disponible": historial.disponible(), "filas": historial.listar(dueno),
                "ocupa": historial.ocupa(dueno),
                "topes": {"dias": historial.dias, "maximo": historial.maximo}}

    @app.get("/api/historial/{job_id}")
    async def ver(job_id: str, request: Request):
        guardado = historial.leer(_dueno(request), job_id)
        if guardado is None:
            raise HTTPException(status_code=404, detail="eso no está en tu historial")
        return JSONResponse(guardado)

    @app.delete("/api/historial/{job_id}")
    async def borrar(job_id: str, request: Request):
        dueno = _dueno(request)
        if not historial.borrar(dueno, job_id):
            raise HTTPException(status_code=404, detail="eso no está en tu historial")
        _olvidar_en_redis(dueno, [job_id])
        return {"borrado": True}

    @app.delete("/api/historial")
    async def borrar_todo(request: Request):
        dueno = _dueno(request)
        ctx.recolector.pasada()         # «todo» incluye lo que terminó recién
        ids = [f["id"] for f in historial.listar(dueno)]
        borrados = historial.borrar_todo(dueno)
        _olvidar_en_redis(dueno, ids)
        return {"borrados": borrados}
