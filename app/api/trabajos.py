"""Rutas de trabajos: encolar, consultar, bajar lo que produjo, y revertir.

- `POST /api/jobs`                          encola un trabajo
- `GET  /api/jobs/{job_id}`                 estado y resultado
- `POST /api/jobs/{job_id}/cancelar`       lo frena (en la cola, o en el próximo paso)
- `GET  /api/jobs/{job_id}/artifacts/{name}` screenshot o PDF que dejaron las acciones
- `POST /api/revert`                        rehidrata contenido pseudonimizado (modo reversible)

Orden de validación en POST /api/jobs (no negociable, ADR-004):
  1. schema (Pydantic valida JobRequest)
  2. rol × modo (privacy_policy; 403 si el rol no habilita el modo)
  3. callback_url contra bloques SSRF (400 si apunta a destino prohibido)
  4. recién entonces se encola
Los pasos 2 a 4 viven en `admision.armar_sobre`, que también usa cada dirección de un lote.
"""
from __future__ import annotations

from collections.abc import Callable

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse

from ..logging import get_logger
from ..models import JobRequest, JobStatus, RevertRequest, Rol, Sobre
from ..security import auth, ratelimit
from ..security.ip import ip_del_cliente
from .admision import Rechazo, armar_sobre
from .contexto import Contexto

# El mismo nombre de siempre: todo lo que registra la API sale como `fisherboy.api`.
log = get_logger("fisherboy.api")

_RANK = {"humano": 0, "angel": 1, "dios": 2}
# Lo único que un artefacto puede mostrar en el navegador (lo demás se baja).
_PARA_VER = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "pdf": "application/pdf"}


def _effective_role(request: Request, body_rol, session: str | None = None) -> str:
    """Rol de sesión; si el body pide un rol IGUAL o MENOR, se respeta (downgrade).
    Nunca se puede escalar por encima del rol de sesión (anti-escalada)."""
    if session is None:
        session = auth.role_from_request(request)
    if session is None:
        raise HTTPException(status_code=401, detail="Necesitás iniciar sesión.")
    if body_rol is not None and _RANK.get(body_rol.value, 9) <= _RANK[session]:
        return body_rol.value
    return session


def _es_suyo(sobre: Sobre, request: Request) -> bool:
    """¿Quien hace el pedido puede ver este trabajo? `dios` ve cualquiera por su id.

    El trabajo es de su dueño (`auth.dueno_de`), que no cambia al volver a entrar. Un sobre
    encolado antes de que existiera el dueño sólo trae el jti del login: para ese vale la
    regla de entonces, hasta que venza. Uno sin dueño ni jti (visitante anónimo) se pide
    por su id, que es al azar."""
    role, jti = auth.identity_from_request(request)
    if role == "dios":
        return True
    dueno = sobre.meta.get("dueno")
    if dueno:
        return dueno == auth.dueno_de(request)
    owner = sobre.meta.get("owner_jti")
    return not owner or owner == jti


def registrar(app: FastAPI, ctx: Contexto, reversible: Callable[[], object]) -> None:
    """`reversible` devuelve el anonimizador reversible (o None si falta cripto); lo arma
    `create_app`, perezoso."""
    settings = ctx.settings
    _queue = ctx.queue
    _ajustes_ia = ctx.ajustes_ia
    _reversible = reversible

    @app.post("/api/jobs", status_code=202)
    async def create_job(req: JobRequest, request: Request):
        # 1. autenticación + rol efectivo (de la sesión, no escalable) + identidad
        session_role, owner_jti = auth.identity_from_request(request)
        role = _effective_role(request, req.rol, session_role)
        dueno = auth.dueno_de(request)      # de quién es: la persona o el rol, no el login
        # 1b. rate-limit de admisión por IP (anti-flood; falla abierto si no hay Redis)
        client_ip = ip_del_cliente(request)
        if not ratelimit.allow(_queue()._r, f"jobs:{client_ip}", limit=settings.max_jobs_per_min):
            raise HTTPException(status_code=429, detail="Demasiados jobs; probá en un minuto.")
        # 1c. un proxy guardado se nombra (`guardado:casa`): acá se pone el de verdad
        req.proxy = ctx.proxy_real(dueno, req.proxy) or None
        # 2 a 4. la puerta de admisión (la misma que usa cada dirección de un lote)
        try:
            sobre = armar_sobre(
                settings, app.state.policy, req, role=role, dueno=dueno, owner_jti=owner_jti,
                origen="api" if auth.entra_con_token(request) else "pantalla")
        except Rechazo as e:
            raise HTTPException(status_code=e.status, detail=e.detalle) from e
        job_id, mode = sobre.job_id, sobre.privacy_mode
        if sobre.meta.get("session"):
            # Si Redis la perdió (un reinicio), se repone desde el almacén; y si el worker la
            # renovó, eso pasa al almacén. El worker sólo mira Redis.
            ctx.login_store().conciliar(dueno, sobre.meta["session"])
        # El worker tiene que ver lo mismo que la pantalla: si Redis se vació o quedó con
        # una copia vieja, acá se corrige antes de que el trabajo entre a la cola.
        _ajustes_ia().asegurar_copia()
        _queue().enqueue(sobre)

        log.info("job encolado", extra={"job_id": job_id, "mode": mode.value, "rol": role})
        return {"job_id": job_id, "status": JobStatus.PENDIENTE.value}

    @app.get("/api/jobs/{job_id}")
    async def get_job(job_id: str, request: Request):
        role = auth.role_from_request(request)
        if role is None:
            raise HTTPException(status_code=401, detail="Necesitás iniciar sesión.")
        sobre = _queue().get(job_id)
        if sobre is None:
            # Ya venció en Redis: si quedó en el historial de quien pregunta, sale de ahí.
            dueno = auth.dueno_de(request)
            guardado = ctx.historial.leer(dueno, job_id) if dueno else None
            if guardado is None:
                raise HTTPException(status_code=404, detail="job no encontrado")
            return JSONResponse(guardado)
        # Ownership: si el job tiene dueño y no sos vos (ni dios), 404 (no filtra existencia).
        if not _es_suyo(sobre, request):
            raise HTTPException(status_code=404, detail="job no encontrado")
        # El worker pudo dejar la sesión renovada en Redis: al ver el trabajo terminado se
        # pasa al almacén (es de quien encoló el trabajo, lo mire quien lo mire).
        if (sobre.status in (JobStatus.OK, JobStatus.ERROR) and sobre.meta.get("session")
                and sobre.meta.get("dueno")):
            ctx.login_store().conciliar(sobre.meta["dueno"], sobre.meta["session"])
        # Nunca devolver los secretos por-job (proxy/captcha/cookies). Ver public_dump.
        return JSONResponse(sobre.public_dump(mode="json"))

    @app.post("/api/jobs/{job_id}/cancelar")
    async def cancelar_job(job_id: str, request: Request):
        """Frena un trabajo propio. `estado`: "cancelado" (no había empezado), "cancelando" (el
        worker lo corta al terminar el paso en que está) o "terminado" (llegó tarde)."""
        if auth.role_from_request(request) is None:
            raise HTTPException(status_code=401, detail="Necesitás iniciar sesión.")
        sobre = _queue().get(job_id)
        if sobre is None or not _es_suyo(sobre, request):
            raise HTTPException(status_code=404, detail="job no encontrado")
        estado = _queue().cancelar(sobre)
        log.info("job cancelado", extra={"job_id": job_id, "estado": estado})
        return {"job_id": job_id, "estado": estado}

    @app.get("/api/jobs/{job_id}/artifacts/{name}")
    async def get_job_artifact(job_id: str, name: str, request: Request):
        """Sirve un screenshot/PDF que produjeron las acciones de browser (ADR-011).

        Los artefactos son bytes: no viajan en el Sobre, viven en Redis con el mismo TTL.
        Mismo control de dueño que GET /api/jobs/{id}: si el job no es tuyo, 404 (no se filtra
        ni siquiera que existe). El nombre se restringe a los que el propio job registró, así
        que no hay forma de recorrer las claves de Redis desde acá."""
        role = auth.role_from_request(request)
        if role is None:
            raise HTTPException(status_code=401, detail="Necesitás iniciar sesión.")
        sobre = _queue().get(job_id)
        if sobre is None:
            # Ya venció en Redis: la copia que quedó en el historial de quien pregunta.
            dueno = auth.dueno_de(request)
            blob = ctx.historial.archivo(dueno, job_id, name) if dueno else None
            if blob is None:
                raise HTTPException(status_code=404, detail="job no encontrado")
        else:
            if not _es_suyo(sobre, request):
                raise HTTPException(status_code=404, detail="job no encontrado")
            if name not in (sobre.meta.get("artifact_names") or []):
                raise HTTPException(status_code=404, detail="ese archivo no es de este job")
            blob = _queue().artefacto(job_id, name)
            if not blob:
                raise HTTPException(status_code=404,
                                    detail="el archivo expiró o no está disponible")
        # Se abren en el navegador sólo una imagen o un PDF. Cualquier otra cosa (un .html que
        # bajó el agente, por ejemplo) se baja: abierta desde este mismo sitio, correría su
        # código con la sesión de quien la mira.
        ctype = _PARA_VER.get(name.rsplit(".", 1)[-1].lower() if "." in name else "")
        disposicion = "inline" if ctype else "attachment"
        return Response(content=blob, media_type=ctype or "application/octet-stream",
                        headers={"Content-Disposition": f'{disposicion}; filename="{name}"',
                                 "X-Content-Type-Options": "nosniff"})

    @app.post("/api/revert")
    async def revert(req: RevertRequest, request: Request):
        """Rehidrata contenido pseudonimizado con un mapping_ref (modo reversible).

        El rol sale de la SESIÓN (no del body, sin downgrade): valida contra el dueño del
        mapeo y la matriz. Un solo uso: el mapeo se borra tras revertir. Ver ADR-005.
        """
        role = auth.role_from_request(request)   # NO _effective_role: el downgrade del body
        if role is None:                          # permitiría a un rol alto hacerse pasar por el owner
            raise HTTPException(status_code=401, detail="Necesitás iniciar sesión.")
        rev = _reversible()
        if rev is None:
            raise HTTPException(status_code=503, detail="Modo reversible no disponible (falta cripto).")
        try:
            content = rev.revert(req.content, req.mapping_ref, Rol(role))
        except Exception as e:  # ReversibleError u otra falla controlada
            raise HTTPException(status_code=403, detail=str(e))
        return {"content": content}
