"""Rutas de trabajos: encolar, consultar, bajar lo que produjo, y revertir.

- `POST /api/jobs`                          encola un trabajo
- `GET  /api/jobs/{job_id}`                 estado y resultado
- `GET  /api/jobs/{job_id}/artifacts/{name}` screenshot o PDF que dejaron las acciones
- `POST /api/revert`                        rehidrata contenido pseudonimizado (modo reversible)

Orden de validación en POST /api/jobs (no negociable, ADR-004):
  1. schema (Pydantic valida JobRequest)
  2. rol × modo (privacy_policy; 403 si el rol no habilita el modo)
  3. callback_url contra bloques SSRF (400 si apunta a destino prohibido)
  4. recién entonces se encola
"""
from __future__ import annotations

import uuid
from collections.abc import Callable

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse

from ..logging import get_logger
from ..models import JobRequest, JobStatus, RevertRequest, Rol, Sobre
from ..privacy_policy import PolicyDenied
from ..security import auth, ratelimit
from ..security.ssrf import SSRFError, validate_callback_url, validate_proxy_url
from .contexto import Contexto

# El mismo nombre de siempre: todo lo que registra la API sale como `fisherboy.api`.
log = get_logger("fisherboy.api")

_RANK = {"humano": 0, "angel": 1, "dios": 2}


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
        client_ip = request.client.host if request.client else "?"
        if not ratelimit.allow(_queue()._r, f"jobs:{client_ip}", limit=settings.max_jobs_per_min):
            raise HTTPException(status_code=429, detail="Demasiados jobs; probá en un minuto.")
        rol_enum = Rol(role)
        caps = auth.caps_for(role)

        # 2. rol × modo de privacidad (matriz)
        try:
            mode = app.state.policy.resolve_mode(rol_enum, req.privacy_mode)
        except PolicyDenied as e:
            raise HTTPException(status_code=403, detail=str(e))

        # 2b. gating de capacidades (mismo helper que el MCP; incluye veto por sidekick)
        try:
            auth.enforce_job_caps(role, req, is_sidekick=settings.is_sidekick)
        except auth.CapDenied as e:
            raise HTTPException(status_code=403, detail=str(e))

        # 3. callback_url + proxy contra bloques SSRF
        if req.callback_url is not None:
            try:
                validate_callback_url(
                    str(req.callback_url),
                    allowlist=settings.callback_allowlist,
                    allow_private=settings.allow_private_targets,
                )
            except SSRFError as e:
                raise HTTPException(status_code=400, detail=f"callback_url inválido: {e}")
        if req.proxy:
            try:
                validate_proxy_url(req.proxy, allow_private=settings.allow_private_targets)
            except SSRFError as e:
                raise HTTPException(status_code=400, detail=f"proxy inválido: {e}")

        # 4. encolar
        job_id = uuid.uuid4().hex
        sobre = Sobre(
            job_id=job_id,
            source_url=req.url,
            privacy_mode=mode,
            rol=rol_enum,
            output_format=req.output_format,
        )
        sobre.meta["max_tier"] = caps["max_tier"]   # cap del escalado automático por rol
        sobre.meta["origen"] = "api" if auth.entra_con_token(request) else "pantalla"
        if dueno:
            sobre.meta["dueno"] = dueno              # ownership en lectura (ver _es_suyo)
        if owner_jti:
            sobre.meta["owner_jti"] = owner_jti      # el login; lo que mira un worker anterior
        if req.callback_url is not None:
            sobre.meta["callback_url"] = str(req.callback_url)
        if req.tier_hint is not None:
            sobre.meta["tier_hint"] = int(req.tier_hint)
        sobre.meta["crawl_depth"] = int(req.crawl_depth)
        sobre.meta["max_pages"] = min(int(req.max_pages), settings.crawl_max_pages)  # tope duro
        if req.paginate:
            sobre.meta["paginate"] = True
        if req.crawl_scope == "path":
            sobre.meta["crawl_scope"] = "path"
        if req.capture_api:
            sobre.meta["capture_api"] = True
        # Redes sociales (ADR-012). Se autodetecta por dominio: si pediste x.com/usuario con
        # social=true no hace falta que digas cuál es. Necesita browser, así que el tier lo
        # sube el propio branch al capturar.
        if req.social:
            from ..net.social import social_platform
            sobre.meta["social"] = True
            sobre.meta["max_posts"] = int(req.max_posts)
            plat = social_platform(str(req.url))
            if plat:
                sobre.meta["social_platform"] = plat
            if req.social_debug:
                sobre.meta["social_debug"] = True
        if req.tarantula:
            sobre.meta["tarantula"] = True
        if req.extract_schema is not None:
            sobre.meta["extract_schema"] = req.extract_schema
        if req.proxy:
            sobre.meta["proxy"] = req.proxy
        if req.captcha_api_url and req.captcha_api_key:
            sobre.meta["captcha_api_url"] = req.captcha_api_url
            sobre.meta["captcha_api_key"] = req.captcha_api_key
        if req.cookies:
            sobre.meta["cookies"] = req.cookies
        if req.cookies_browser:
            sobre.meta["cookies_browser"] = req.cookies_browser
        # Acciones de browser (ADR-011). Se validan ACÁ, no en el worker: un selector mal
        # escrito tiene que ser un 400 inmediato con el motivo, no un job que falla 30s después.
        # `eval` (JS arbitrario) exige las dos llaves: la config del server y el rol dios.
        if req.actions or req.login:
            from ..fetchers.actions import from_login, validate
            allow_eval = bool(settings.browser_allow_eval) and role == "dios"
            try:
                acts = validate(req.actions, allow_eval=allow_eval)
                from_login(req.login)      # valida el azúcar; se expande en el worker
            except ValueError as e:
                raise HTTPException(status_code=400, detail=str(e)) from e
            if acts:
                sobre.meta["actions"] = acts
            if req.login:
                sobre.meta["login"] = req.login
        if req.session:
            if not dueno:      # visitante anónimo: sin dueño no hay «mis sesiones»
                raise HTTPException(
                    status_code=403,
                    detail="Para usar una sesión guardada necesitás iniciar sesión.")
            sobre.meta["session"] = str(req.session)[:64]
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
        ctype = "application/pdf" if name.endswith(".pdf") else "image/png"
        return Response(content=blob, media_type=ctype,
                        headers={"Content-Disposition": f'inline; filename="{name}"'})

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
