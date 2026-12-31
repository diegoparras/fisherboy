"""Rutas del modelo de IA configurable. Sólo el rol `dios`; la clave no sale nunca.

- `GET    /api/ajustes/ia`         qué se está usando y de dónde sale (sin la clave)
- `PUT    /api/ajustes/ia`         guardar proveedor, modelo y, si se escribe, la clave
- `DELETE /api/ajustes/ia`         borrar lo guardado: se vuelve a las variables del servidor
- `POST   /api/ajustes/ia/probar`  un pedido mínimo al modelo, sin guardar nada
"""
from __future__ import annotations

import time
from collections.abc import Callable

from fastapi import FastAPI, HTTPException, Request
from starlette.concurrency import run_in_threadpool

from . import ajustes_ia
from .logging import get_logger
from .security import auth, ratelimit
from .security.ip import ip_del_cliente

log = get_logger("fisherboy.ajustes_api")

_PROBAR_POR_MINUTO = 6
_CAMPOS = ("proveedor", "base_url", "modelo", "clave")


def _solo_dios(request: Request) -> str:
    rol, _ = auth.identity_from_request(request)
    if rol != "dios":
        raise HTTPException(status_code=403, detail="Solo el rol dios configura el modelo de IA.")
    return rol


async def _cuerpo(request: Request) -> dict:
    """El JSON del pedido: un objeto con campos de texto. Cualquier otra cosa, 400."""
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001 — JSON inválido o cuerpo vacío
        raise HTTPException(status_code=400, detail="El cuerpo tiene que ser JSON.") from None
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="El cuerpo tiene que ser un objeto JSON.")
    limpio = {}
    for campo in _CAMPOS:
        valor = body.get(campo, "")
        if valor is None:
            valor = ""
        if not isinstance(valor, str):
            raise HTTPException(status_code=400, detail=f"`{campo}` tiene que ser texto.")
        limpio[campo] = valor
    return limpio


def _sin_clave(texto: str, clave: str) -> str:
    """Un detalle de error para mostrar: una línea, corto y sin la clave adentro."""
    linea = (texto or "").splitlines()[0][:200] if texto else ""
    return linea.replace(clave, "«clave»") if clave else linea


def registrar(app: FastAPI, settings, ajustes: Callable[[], ajustes_ia.AjustesIA],
              redis: Callable[[], object]) -> None:
    @app.get("/api/ajustes/ia")
    async def ajustes_ia_get(request: Request):
        _solo_dios(request)
        return ajustes().estado()

    @app.put("/api/ajustes/ia")
    async def ajustes_ia_put(request: Request):
        rol = _solo_dios(request)
        body = await _cuerpo(request)
        a = ajustes()
        try:
            cfg = a.guardar(quien=rol, **body)
        except ajustes_ia.AjusteInvalido as e:
            raise HTTPException(status_code=400, detail=str(e)) from None
        except ajustes_ia.NoSePudoGuardar as e:
            raise HTTPException(status_code=503, detail=str(e)) from None
        log.info("modelo de IA cambiado desde la pantalla",
                 extra={"rol": rol, "proveedor": cfg.proveedor, "modelo": cfg.modelo,
                        "clave_de": cfg.origen_clave})
        return a.estado()

    @app.delete("/api/ajustes/ia")
    async def ajustes_ia_delete(request: Request):
        rol = _solo_dios(request)
        a = ajustes()
        try:
            a.borrar()
        except ajustes_ia.NoSePudoGuardar as e:
            raise HTTPException(status_code=503, detail=str(e)) from None
        log.info("modelo de IA: se volvió a las variables del servidor", extra={"rol": rol})
        return a.estado()

    @app.post("/api/ajustes/ia/probar")
    async def ajustes_ia_probar(request: Request):
        _solo_dios(request)
        ip = ip_del_cliente(request)
        if not ratelimit.allow(redis(), f"ia-probar:{ip}", limit=_PROBAR_POR_MINUTO):
            raise HTTPException(status_code=429, detail="Demasiadas pruebas; esperá un minuto.")
        body = await _cuerpo(request)
        a = ajustes()
        if any(body.values()):
            try:
                cfg, _ = a.candidata(**body)
            except ajustes_ia.AjusteInvalido as e:
                raise HTTPException(status_code=400, detail=str(e)) from None
        else:
            cfg = a.vigente()
            if cfg is None:
                return {"ok": False, "ms": 0, "detalle": "No hay ningún modelo de IA configurado."}

        completar = ajustes_ia.cliente_para(cfg, prueba=True)
        inicio = time.monotonic()
        try:
            await run_in_threadpool(
                completar, "Respondé únicamente con el objeto JSON que se te pide.",
                'Devolvé exactamente este JSON: {"ok": true}')
            ok, detalle = True, f"{cfg.modelo} respondió."
        except Exception as e:  # noqa: BLE001 — cualquier falla es un «no anduvo», no un 500
            from .extractors.llm_extract import LLMError
            ok = False
            detalle = (_sin_clave(str(e), cfg.clave) if isinstance(e, LLMError)
                       else f"Falló la prueba ({type(e).__name__}).")
        ms = int((time.monotonic() - inicio) * 1000)
        log.info("prueba del modelo de IA", extra={"ok": ok, "proveedor": cfg.proveedor,
                                                   "modelo": cfg.modelo, "ms": ms})
        return {"ok": ok, "ms": ms, "detalle": detalle}
