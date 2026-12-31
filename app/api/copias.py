"""Copias públicas de una página (ver app/net/copias.py).

- `GET /api/copias?url=...`   la última de Internet Archive y dónde mirar en cada archivo

Para leer la copia, un trabajo con `archivada: true`.
"""
from __future__ import annotations

from fastapi import FastAPI, HTTPException, Request
from pydantic import HttpUrl, TypeAdapter, ValidationError
from starlette.concurrency import run_in_threadpool

from ..fetchers.base import FetchError
from ..net import copias
from ..security import auth, ratelimit
from ..security.ip import ip_del_cliente
from .contexto import Contexto

_POR_MINUTO = 20
_URL = TypeAdapter(HttpUrl)


def _traer(url: str):
    from ..fetchers.static import fetch_static
    return fetch_static(url, timeout_s=12, max_bytes=256 * 1024)


def registrar(app: FastAPI, ctx: Contexto) -> None:
    @app.get("/api/copias")
    async def copias_de(request: Request, url: str):
        if auth.role_from_request(request) is None:
            raise HTTPException(status_code=401, detail="Necesitás iniciar sesión.")
        try:
            url = str(_URL.validate_python(url.strip()))
        except ValidationError as e:
            raise HTTPException(status_code=400, detail="La dirección tiene que ser http:// o https://.") from e
        if not ratelimit.allow(ctx.queue()._r, f"copias:{ip_del_cliente(request)}", limit=_POR_MINUTO):
            raise HTTPException(status_code=429, detail="Demasiadas búsquedas; probá en un minuto.")
        ultima, contesto = None, True
        try:
            ultima = await run_in_threadpool(copias.ultima, url, _traer)
        except FetchError:
            contesto = False
        return {"url": url, "contesto": contesto, "enlaces": copias.enlaces(url),
                "ultima": None if ultima is None else {"cuando": ultima.cuando, "url": ultima.para_ver}}
