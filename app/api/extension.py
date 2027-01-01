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
- `POST   /api/extension/pagina`          (token) {url, titulo, html, seleccion, privacy_mode,
                                          output_format, job_id} → {job_id}. Con `job_id`, la
                                          página es la de ese trabajo, que el sitio le había
                                          frenado al servidor: el resultado queda en él
- `DELETE /api/extension/pendientes/{id}` (token) saca una nota frenada de las pendientes
- `GET    /api/extension.zip`             (sesión) la extensión, con la dirección de este servidor
- `POST   /api/extension/sesion`          (token) {dominio, nombre, cookies} → {ok, session,
                                          vence}: las cookies de un sitio, como sesión guardada
"""
from __future__ import annotations

import io
import json
import re
import time
import zipfile
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import ValidationError

from .. import __version__
from ..cookies_extension import COOKIES_MAX, de_chrome
from ..fetchers.base import mismo_sitio
from ..fetchers.session_store import MAX_STATE_BYTES, _slug
from ..logging import get_logger
from ..models import JobRequest, JobStatus, Rol, Sobre
from ..security import auth, ratelimit
from ..security.ip import ip_del_cliente
from ..vinculos import VINCULOS_MAX, TopeVinculos, nombre_valido
from .admision import Rechazo, armar_sobre
from .contexto import SIN_VINCULOS, Contexto

_TITULO_MAX = 200
_MB = 1024 * 1024
CARPETA = Path(__file__).resolve().parent.parent / "extension"
_TEXTOS = {".json", ".js", ".html", ".css"}
_HOST_RE = re.compile(r"^(?:[A-Za-z0-9.-]+|\[[0-9A-Fa-f:.]+\])(?::\d{1,5})?$")


def origen_publico(settings, request: Request) -> str:
    """De dónde se ve este Fisherboy desde el navegador: `https://host[:puerto]`, sin barra.
    `PUBLIC_URL` manda; si no, el del pedido, respetando lo que dice el proxy que termina el
    TLS. Va escrito dentro de código: un host con algo raro no se acepta."""
    if settings.public_url:
        esquema, _, resto = settings.public_url.partition("://")
        host = resto.split("/", 1)[0]
    else:
        esquema = (request.headers.get("x-forwarded-proto") or request.url.scheme or "http")
        esquema = esquema.split(",")[0].strip().lower()
        host = (request.headers.get("x-forwarded-host") or request.headers.get("host") or "")
        host = host.split(",")[0].strip()
    if esquema not in ("http", "https") or not _HOST_RE.fullmatch(host):
        raise HTTPException(status_code=400, detail="No se pudo saber la dirección pública de "
                                                    "Fisherboy: configurá PUBLIC_URL.")
    return f"{esquema}://{host.lower()}"


def armar_zip(origen: str) -> bytes:
    """La extensión con este servidor y esta versión escritos adentro."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for ruta in sorted(CARPETA.rglob("*")):
            if not ruta.is_file() or ruta.suffix not in _TEXTOS:
                continue
            texto = (ruta.read_text(encoding="utf-8").replace("__SERVIDOR__", origen)
                     .replace("__VERSION__", __version__))
            zf.writestr(ruta.relative_to(CARPETA).as_posix(), texto)
    return buf.getvalue()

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
        try:
            token, fila = vs.crear(dueno, rol, nombre, quien)
        except TopeVinculos as e:
            raise HTTPException(status_code=409, detail=f"Ya tenés {VINCULOS_MAX} navegadores "
                                "vinculados: revocá alguno para vincular otro.") from e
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
        politica = app.state.policy
        permitidos = {m.value for m in politica.allowed_modes(Rol(v.rol))}
        try:
            modo = politica.resolve_mode(Rol(v.rol), None).value
        except Exception:  # noqa: BLE001 — un rol sin ningún modo: la extensión no ofrece
            modo = None
        return {"version": __version__, "vence": v.vence, "nombre": v.nombre,
                "capture": bool(auth.caps_for(v.rol).get("capture")),
                "max_mb": settings.extension_max_mb,
                "sesion_dias": max(1, settings.browser_session_ttl_s // 86_400),
                # Del más privado al menos, como en la pantalla.
                "modos": [m for m in ("opaco", "reversible", "directo") if m in permitidos],
                "modo": modo,
                # Lo que un sitio le frenó al servidor y esta persona puede abrir en su Chrome.
                "pendientes": [{"job_id": s.job_id, "url": str(s.source_url), "cuando": cuando}
                               for s, cuando in ctx.queue().frenadas(v.dueno)]}

    def _frenada(v, job_id) -> Sobre:
        """El trabajo de esa persona que espera a que lo abra en su Chrome, o 404."""
        sobre = ctx.queue().get(job_id) if isinstance(job_id, str) else None
        if sobre is None or sobre.meta.get("dueno") != v.dueno or not sobre.meta.get("en_tu_chrome"):
            raise HTTPException(status_code=404, detail="Esa nota ya no está pendiente.")
        return sobre

    @app.delete("/api/extension/pendientes/{job_id}", status_code=204)
    async def descartar(request: Request, job_id: str):
        sobre = _frenada(ctx.vinculo(request), job_id)
        ctx.queue().quitar_frenada(sobre)
        sobre.meta.pop("en_tu_chrome", None)
        ctx.queue().save(sobre)
        ctx.queue().avisar_terminado(job_id)        # que el historial tampoco diga que espera
        return Response(status_code=204)

    @app.get("/api/extension.zip")
    async def bajar_zip(request: Request):
        rol = auth.role_from_request(request)
        if rol is None:
            raise HTTPException(status_code=401, detail="Necesitás iniciar sesión.")
        if not auth.caps_for(rol).get("extension"):
            raise HTTPException(status_code=403, detail=f"Tu rol '{rol}' no usa la extensión.")
        datos = armar_zip(origen_publico(settings, request))
        nombre = f"fisherboy-extension-{__version__}.zip"
        return StreamingResponse(iter([datos]), media_type="application/zip",
                                 headers={"Content-Disposition": f'attachment; filename="{nombre}"'})

    @app.post("/api/extension/pagina", status_code=202)
    async def pagina(request: Request):
        """La página que el navegador ya tiene abierta (con lo que sólo se ve con su sesión).
        Pasa por la misma admisión que un trabajo de la pantalla, con el rol del vínculo."""
        v = ctx.vinculo(request)
        tope = settings.extension_max_mb * _MB
        # Antes de leer el cuerpo: el JSON puede inflar el HTML (comillas, acentos), pero no
        # tanto. Lo justo se mide después, sobre el HTML.
        try:
            largo = int(request.headers.get("content-length") or 0)
        except ValueError:
            largo = 0
        if largo > 6 * tope + _MB:
            raise HTTPException(status_code=413, detail=_muy_grande(settings.extension_max_mb))
        client_ip = ip_del_cliente(request)
        if not ratelimit.allow(ctx.queue()._r, f"jobs:{client_ip}", limit=settings.max_jobs_per_min):
            raise HTTPException(status_code=429, detail="Demasiados jobs; probá en un minuto.")
        try:
            cuerpo = json.loads(await request.body())
        except ValueError as e:
            raise HTTPException(status_code=400, detail="El pedido no es JSON.") from e
        if not isinstance(cuerpo, dict):
            raise HTTPException(status_code=400, detail="El pedido no es un objeto JSON.")
        html = cuerpo.get("html")
        if not isinstance(html, str) or not html.strip():
            raise HTTPException(status_code=400, detail="La página llegó vacía.")
        crudo = html.encode("utf-8", errors="replace")
        if len(crudo) > tope:
            raise HTTPException(status_code=413, detail=_muy_grande(settings.extension_max_mb))
        # La misma página como llegó del sitio, sin lo que le hicieron sus scripts. Es una ayuda:
        # si no sirve, el trabajo sigue con la que se veía.
        original = cuerpo.get("original")
        original = (original.encode("utf-8", errors="replace")
                    if isinstance(original, str) and cuerpo.get("seleccion") is not True else b"")
        if len(original) > tope:
            original = b""
        titulo = cuerpo.get("titulo")
        titulo = titulo.strip()[:_TITULO_MAX] if isinstance(titulo, str) else ""
        cola = ctx.queue()
        if cuerpo.get("job_id") is not None:
            # La nota de un trabajo que el sitio le frenó al servidor: sigue el mismo trabajo, con
            # la privacidad y la salida que se pidieron entonces.
            sobre = _frenada(v, cuerpo["job_id"])
            url = cuerpo.get("url")
            if not isinstance(url, str) or not mismo_sitio(url, str(sobre.source_url)):
                raise HTTPException(status_code=400, detail="Esa página es de otro sitio.")
            if not cola.quitar_frenada(sobre):
                raise HTTPException(status_code=404, detail="Esa nota ya no está pendiente.")
            for k in ("en_tu_chrome", "frenado", "avisos", "progress", "intentos"):
                sobre.meta.pop(k, None)
            sobre.meta.update({"html_provisto": True, "de_tu_chrome": True, "seleccion": False,
                               "titulo": titulo})
            sobre.status, sobre.error = JobStatus.PENDIENTE, None
            return _encolar(cola, sobre, crudo, original, v)
        pedido = {k: cuerpo[k] for k in ("url", "privacy_mode", "output_format")
                  if cuerpo.get(k) is not None}
        try:
            req = JobRequest(**pedido)
        except ValidationError as e:
            raise HTTPException(status_code=400,
                                detail="La dirección de la página tiene que ser http o https.") from e
        try:
            sobre = armar_sobre(settings, app.state.policy, req, role=v.rol, dueno=v.dueno,
                                owner_jti=None, origen="extension")
        except Rechazo as e:
            raise HTTPException(status_code=e.status, detail=e.detalle) from e
        sobre.meta.update({"html_provisto": True, "seleccion": cuerpo.get("seleccion") is True,
                           "titulo": titulo})
        return _encolar(cola, sobre, crudo, original, v)

    def _encolar(cola, sobre: Sobre, crudo: bytes, original: bytes, v) -> dict:
        cola.guardar_provisto(sobre.job_id, crudo, original)    # antes de encolar: el worker lo busca
        ctx.ajustes_ia().asegurar_copia()
        cola.enqueue(sobre)
        log.info("página de la extensión encolada",
                 extra={"job_id": sobre.job_id, "mode": sobre.privacy_mode.value, "rol": v.rol})
        return {"job_id": sobre.job_id, "status": JobStatus.PENDIENTE.value}

    @app.post("/api/extension/sesion")
    async def sesion(request: Request, cuerpo: dict):
        """Las cookies de un sitio pasan a ser una sesión guardada del dueño del vínculo. Pide
        lo mismo que abrir un navegador (`capture`). Nunca devuelve las cookies."""
        v = ctx.vinculo(request)
        if not auth.caps_for(v.rol).get("capture"):
            raise HTTPException(status_code=403,
                                detail=f"Tu rol '{v.rol}' no habilita guardar sesiones.")
        nombre = _slug(cuerpo.get("nombre") if isinstance(cuerpo.get("nombre"), str) else "")
        if not nombre.strip("-"):
            raise HTTPException(status_code=400, detail="Poné un nombre para la sesión.")
        cookies = cuerpo.get("cookies")
        if not isinstance(cookies, list) or not cookies:
            raise HTTPException(status_code=400, detail="No llegó ninguna cookie de ese sitio.")
        if len(cookies) > COOKIES_MAX:
            raise HTTPException(status_code=413,
                                detail=f"Son más de {COOKIES_MAX} cookies: no se guardó nada.")
        try:
            estado = {"cookies": de_chrome(cookies, cuerpo.get("dominio")), "origins": []}
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        if len(json.dumps(estado)) > MAX_STATE_BYTES:
            raise HTTPException(status_code=413, detail="La sesión pesa demasiado: no se guardó.")
        if not ctx.login_store().save(v.dueno, nombre, estado):
            raise HTTPException(status_code=503, detail="No se pudo guardar la sesión; probá de nuevo.")
        log.info("sesión prestada por la extensión", extra={"rol": v.rol})
        return {"ok": True, "session": nombre,
                "vence": int(time.time()) + settings.browser_session_ttl_s}


def _muy_grande(mb: int) -> str:
    return f"La página pesa más de {mb} MB: probá mandando sólo lo seleccionado."
