"""Los lotes por la API: muchas direcciones con las mismas opciones.

- `POST   /api/lotes/revisar`   limpia una lista y dice qué queda y qué se descarta (no lanza)
- `POST   /api/lotes`           lanza un lote
- `GET    /api/lotes`           los lotes de quien pregunta, con su avance
- `GET    /api/lotes/{id}`      un lote con sus filas
- `DELETE /api/lotes/{id}`      cancela lo que no empezó y borra el lote
- `GET    /api/lotes/{id}/descarga?formato=zip|csv`   todo junto (ver `app/lotes_descarga.py`)

Al admitir vale lo mismo que para un trabajo suelto, con el mismo código
(`admision.armar_sobre`). Lo que está mal en las opciones rechaza el lote entero; una
dirección mal escrita se descarta sola y no frena al resto.

Un lote es de su dueño: lo de otro es 404, también para `dios`. Un visitante anónimo no es
dueño de nada, así que no tiene lotes.
"""
from __future__ import annotations

import tempfile
import uuid

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from ..historial import pedido_de
from ..logging import get_logger
from ..lotes import limpiar_direcciones
from ..lotes_descarga import armar_csv, escribir_zip
from ..models import JobRequest, LoteRequest, Sobre
from ..security import auth, ratelimit
from ..security.ip import ip_del_cliente
from .admision import Rechazo, armar_sobre
from .contexto import Contexto
from .trabajos import _effective_role

log = get_logger("fisherboy.api")

CRUDAS_MAX = 2000       # líneas que se aceptan mirar, antes de limpiar (el tope real es el del rol)


class _Lista(BaseModel):
    urls: list[str] = []


def registrar(app: FastAPI, ctx: Contexto) -> None:
    settings = ctx.settings
    lotes = ctx.lotes

    def _dueno(request: Request) -> tuple[str, str]:
        """(rol de la sesión, dueño). 401 sin sesión; 403 si no es dueño de nada."""
        rol = auth.role_from_request(request)
        if rol is None:
            raise HTTPException(status_code=401, detail="Necesitás iniciar sesión.")
        dueno = auth.dueno_de(request)
        if dueno is None:
            raise HTTPException(status_code=403,
                                detail="Para lanzar lotes necesitás iniciar sesión.")
        return rol, dueno

    def _limpiar(urls: list[str]) -> tuple[list[str], list[dict]]:
        if len(urls) > CRUDAS_MAX:
            raise HTTPException(status_code=413,
                                detail=f"La lista es demasiado larga (máximo {CRUDAS_MAX} líneas).")
        return limpiar_direcciones(urls)

    @app.post("/api/lotes/revisar")
    async def revisar(req: _Lista, request: Request):
        rol, _ = _dueno(request)
        urls, descartadas = _limpiar(req.urls)
        tope = int(auth.caps_for(rol)["lotes"])
        return {"urls": urls, "descartadas": descartadas, "tope": tope,
                "sobran": max(0, len(urls) - tope)}

    @app.post("/api/lotes", status_code=202)
    async def lanzar(req: LoteRequest, request: Request):
        # 1. quién es (el rol efectivo no se puede subir) y de quién va a ser el lote
        session_role, owner_jti = auth.identity_from_request(request)
        _, dueno = _dueno(request)
        role = _effective_role(request, req.rol, session_role)
        # 1b. el límite por minuto de siempre: un lote cuenta como un pedido
        r = ctx.queue()._r
        client_ip = ip_del_cliente(request)
        if not ratelimit.allow(r, f"jobs:{client_ip}", limit=settings.max_jobs_per_min):
            raise HTTPException(status_code=429, detail="Demasiados jobs; probá en un minuto.")
        # 2. un lote es una página por dirección
        if req.crawl_depth or req.paginate or req.social or req.tarantula:
            raise HTTPException(
                status_code=400,
                detail="Un lote scrapea una página por dirección: no admite rastreo, paginado "
                       "ni redes sociales.")
        # 3. la lista, limpia, contra el tope del rol
        urls, descartadas = _limpiar(req.urls)
        if not urls:
            raise HTTPException(status_code=400, detail="No quedó ninguna dirección válida.")
        tope = int(auth.caps_for(role)["lotes"])
        if len(urls) > tope:
            raise HTTPException(
                status_code=403,
                detail=f"Tu rol '{role}' admite hasta {tope} direcciones por lote "
                       f"(quedaron {len(urls)}).")
        # 4. la misma puerta que un trabajo suelto. Las opciones son las mismas para todas,
        #    así que se validan una vez; las demás direcciones copian ese sobre.
        req.proxy = ctx.proxy_real(dueno, req.proxy) or None    # `guardado:casa` → el de verdad
        opciones = req.model_dump(exclude={"urls", "crawl_depth", "paginate", "social", "tarantula"})
        try:
            primero = armar_sobre(settings, app.state.policy, JobRequest(url=urls[0], **opciones),
                                  role=role, dueno=dueno, owner_jti=owner_jti, origen="lote")
        except Rechazo as e:
            raise HTTPException(status_code=e.status, detail=e.detalle) from e
        molde = primero.model_dump(mode="json")
        sobres = [primero] + [
            Sobre.model_validate({**molde, "job_id": uuid.uuid4().hex, "source_url": url})
            for url in urls[1:]]
        # 5. el tope de lotes por hora: recién acá, para que uno rechazado no lo gaste
        if not ratelimit.allow(r, f"lotes:{client_ip}", limit=settings.max_lotes_per_hour,
                               window_s=3600):
            raise HTTPException(status_code=429,
                                detail="Demasiados lotes en una hora; probá más tarde.")
        if primero.meta.get("session"):
            ctx.login_store().conciliar(dueno, primero.meta["session"])
        ctx.ajustes_ia().asegurar_copia()
        publicas = {k: v for k, v in pedido_de(primero)[0].items() if k not in ("url", "actions")}
        # Guardar cientos de sobres tarda: en un hilo aparte, para no frenar a los demás pedidos.
        lote = await run_in_threadpool(lotes.crear, dueno, role, publicas, sobres, descartadas)
        log.info("lote encolado", extra={"lote": lote["id"], "total": lote["total"], "rol": role})
        return {"lote_id": lote["id"], "total": lote["total"], "descartadas": descartadas}

    @app.get("/api/lotes")
    async def listar(request: Request):
        rol, dueno = _dueno(request)
        lotes.alimentar()               # que la lista salga al día, sin esperar al hilo
        return {"lotes": lotes.listar(dueno), "tope": int(auth.caps_for(rol)["lotes"])}

    @app.get("/api/lotes/{lote_id}")
    async def ver(lote_id: str, request: Request):
        _, dueno = _dueno(request)
        lotes.alimentar()
        lote = lotes.leer(dueno, lote_id)
        if lote is None:
            raise HTTPException(status_code=404, detail="ese lote no es tuyo o ya no está")
        return lote

    # Sin `async`: armar el ZIP o el CSV de un lote grande tarda, y así corre en un hilo aparte
    # en vez de frenar a los demás pedidos.
    @app.get("/api/lotes/{lote_id}/descarga")
    def descarga(lote_id: str, request: Request, formato: str = "zip"):
        _, dueno = _dueno(request)
        if formato not in ("zip", "csv"):
            raise HTTPException(status_code=400, detail="formato: zip o csv")
        lotes.alimentar()
        lote = lotes.leer(dueno, lote_id)
        if lote is None:
            raise HTTPException(status_code=404, detail="ese lote no es tuyo o ya no está")
        cola = ctx.queue()

        def traer(job_id: str) -> dict | None:
            """Lo que la persona ya puede ver de ese trabajo: de Redis, o del historial si
            ya venció."""
            sobre = cola.get(job_id)
            if sobre is not None:
                return sobre.public_dump(mode="json")
            return ctx.historial.leer(dueno, job_id)

        nombre = f"fisherboy-lote-{lote_id[:12]}"
        if formato == "csv":
            crudo = armar_csv(lote, traer)
            if crudo is None:
                raise HTTPException(status_code=404,
                                    detail="Ningún trabajo de este lote trajo registros.")
            return Response(content=crudo, media_type="text/csv; charset=utf-8",
                            headers={"Content-Disposition": f'attachment; filename="{nombre}.csv"'})
        # El ZIP puede ser grande: pasado un tamaño va a un archivo temporal, no a memoria.
        temporal = tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024)  # noqa: SIM115
        try:
            escribir_zip(temporal, lote, traer)
            temporal.seek(0)
        except Exception:
            temporal.close()
            raise

        def _trozos():
            try:
                while trozo := temporal.read(64 * 1024):
                    yield trozo
            finally:
                temporal.close()

        return StreamingResponse(
            _trozos(), media_type="application/zip",
            headers={"Content-Disposition": f'attachment; filename="{nombre}.zip"'})

    # Sin `async`: borrar espera a que termine la pasada del hilo que alimenta.
    @app.delete("/api/lotes/{lote_id}")
    def borrar(lote_id: str, request: Request):
        _, dueno = _dueno(request)
        if not lotes.borrar(dueno, lote_id):
            raise HTTPException(status_code=404, detail="ese lote no es tuyo o ya no está")
        return {"borrado": True}
