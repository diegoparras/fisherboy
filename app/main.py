"""Capa 0 — superficie REST de Fisherboy. Ver FISHERBOY-build §10.

Tres endpoints en v1: encolar job, consultar job, health. El router de UI se monta
solo si APP_MODE=standalone (ADR-001). El REST queda disponible en los dos modos.

Orden de validación en POST /api/jobs (no negociable, ADR-004):
  1. schema (Pydantic valida JobRequest)
  2. rol × modo (privacy_policy; 403 si el rol no habilita el modo)
  3. callback_url contra bloques SSRF (400 si apunta a destino prohibido)
  4. recién entonces se encola
"""
from __future__ import annotations

import html
import time
import uuid

from fastapi import FastAPI, HTTPException, Request, Response, WebSocket
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse
from pydantic import BaseModel

from . import __version__, ajustes_api, ajustes_ia, novedades
from .config import Settings, get_settings
from .logging import get_logger, setup_logging
from .models import JobRequest, JobStatus, RevertRequest, Rol, Sobre
from .privacy_policy import PolicyDenied, PrivacyPolicy, get_policy
from .queue import JobQueue, get_queue
from .security import auth, ratelimit
from .security.ssrf import SSRFError, validate_callback_url, validate_proxy_url

log = get_logger("fisherboy.api")

_RANK = {"humano": 0, "angel": 1, "dios": 2}

# Cookie de transacción OIDC (verifier/state/nonce) en modo federado.
_OIDC_COOKIE = "fb_oidc"
# Mapeo del rol que asigna Lockatus → rol interno de Fisherboy. Si el hub ya declara el
# catálogo real (dios/angel/humano) se usa tal cual; si declara los genéricos se traduce;
# cualquier otra cosa cae a 'humano' (menor privilegio, fail-safe).
_LK_ROLE_MAP = {"admin": "dios", "editor": "angel", "lector": "humano"}


def _fb_role_from_lockatus(lk_role: str | None) -> str:
    if lk_role in auth.ROLE_CAPS:
        return lk_role
    return _LK_ROLE_MAP.get(lk_role or "", "humano")


class LoginRequest(BaseModel):
    key: str


class ProxyTestRequest(BaseModel):
    proxy: str


# Tope de la espera larga de /api/agent/{t}/frame. Un cliente no puede hacer que el servidor
# le retenga un pedido indefinidamente (ni ocupar un hilo del pool para siempre).
MAX_FRAME_ESPERA_MS = 5000


class DownloadZipRequest(BaseModel):
    urls: list[str]
    name: str | None = None


class _ColaDiferida:
    """Fachada que resuelve la cola recién cuando se la usa.

    El servidor MCP captura la cola al construirse, pero acá hay que construirlo ANTES de
    que exista `app` (su lifespan tiene que entrar en el constructor de FastAPI) y antes de
    que la cola esté resuelta. Esto deja la conexión a Redis para el primer uso real, igual
    que el REST: así montar el MCP no fuerza un Redis en los tests."""

    def __init__(self, resolver, antes_de_encolar=None):
        self._resolver = resolver
        self._antes_de_encolar = antes_de_encolar

    def __getattr__(self, nombre):
        return getattr(self._resolver(), nombre)

    def enqueue(self, sobre):
        # Lo mismo que hace el REST antes de encolar (hoy: alinear la copia del modelo de IA
        # para el worker). Así un trabajo que entra por MCP no encuentra al worker a ciegas.
        if self._antes_de_encolar is not None:
            self._antes_de_encolar()
        return self._resolver().enqueue(sobre)


class _McpSinBarra:
    """Hace que /mcp sea lo MISMO que /mcp/, sin el 307 de Starlette.

    Starlette monta en "/mcp" con regex "^/mcp/(?P<path>.*)$", así que "/mcp" pelado cae en
    un redirect. El SDK oficial lo sigue, pero no todo cliente sigue redirects en un POST con
    cuerpo, y la URL que la gente escribe y pega es siempre la de sin barra. Se reescribe el
    path antes del router y listo."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") in ("http", "websocket") and scope.get("path") == "/mcp":
            scope = dict(scope, path="/mcp/", raw_path=b"/mcp/")
        await self.app(scope, receive, send)


class _PuertaMcp:
    """Puerta del MCP publicado por HTTP: exige el mismo API_TOKEN que el REST.

    FAIL-CLOSED a propósito: `_api_role` devuelve None cuando no hay API_TOKEN configurado,
    así que un deploy sin token deja el MCP inaccesible en vez de abierto. Es un wrapper ASGI
    y no middleware de FastAPI porque la app del MCP va montada, no enrutada: el middleware
    de FastAPI no corre sobre lo montado.

    El rol NO sale del pedido: lo fija el operador con MCP_ROLE (ver mcp_server._mcp_role).
    Tener el token no permite elegirse un rol."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":       # el ciclo de vida no se autentica
            await self.app(scope, receive, send)
            return
        from starlette.datastructures import Headers
        if auth._api_role(Headers(scope=scope)) is None:
            await JSONResponse(
                {"detail": "MCP: falta o no coincide el API_TOKEN "
                           "(mandalo en Authorization: Bearer <token> o X-API-Key)."},
                status_code=401,
                headers={"WWW-Authenticate": "Bearer"},
            )(scope, receive, send)
            return
        await self.app(scope, receive, send)


def _app_mcp(resolver_cola, policy, antes_de_encolar=None):
    """App ASGI del servidor MCP para montar en /mcp, o None si no se monta.

    Se apaga con MCP_HTTP=0. Si falta `fastmcp` (es una dependencia opcional) se avisa y se
    sigue sin MCP: ni el REST ni la UI dependen de él."""
    import os as _os
    if (_os.getenv("MCP_HTTP", "1") or "1").strip().lower() in ("0", "false", "no", "off"):
        return None
    try:
        from .mcp_server import build_http_app
        return build_http_app(queue=_ColaDiferida(resolver_cola, antes_de_encolar),
                              policy=policy, path="/")
    except Exception as e:  # noqa: BLE001 — el MCP es accesorio; que no tumbe el arranque
        log.warning("MCP por HTTP no montado (%s: %s)", type(e).__name__, e)
        return None


def create_app(
    settings: Settings | None = None,
    *,
    queue: JobQueue | None = None,
    policy: PrivacyPolicy | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    setup_logging(settings.log_level)

    # Avisos de arranque ruidosos (fail-closed igual protege con 401, pero que se vea).
    _warns = [auth.insecure_open_warning(), auth.secret_key_warning()]
    if settings.allow_private_targets:
        _warns.append("ALLOW_PRIVATE_TARGETS activo: la defensa SSRF está DESACTIVADA "
                      "(fetch y callback pueden alcanzar la red interna/metadata). Solo dev/test.")
    for _w in _warns:
        if _w:
            log.warning("SEGURIDAD: %s", _w)

    # Celda y no app.state: el servidor MCP necesita una referencia a la cola antes de que
    # exista `app` (su lifespan va en el constructor de FastAPI).
    _cola: list[JobQueue | None] = [queue]

    def _queue() -> JobQueue:
        if _cola[0] is None:  # construcción perezosa: el worker/redis no hace falta en tests
            _cola[0] = get_queue(settings)
        return _cola[0]

    def _ajustes_ia() -> ajustes_ia.AjustesIA:
        """El modelo de IA configurable. Sin Redis a mano sirve igual: sólo no publica la
        copia para el worker."""
        try:
            r = _queue()._r
        except Exception:  # noqa: BLE001
            r = None
        return ajustes_ia.AjustesIA(settings, redis=r)

    _policy = policy or get_policy(settings.privacy_matrix_path)

    # El MCP se arma ANTES de la app porque trae su propio lifespan (el gestor de sesiones
    # de streamable-http): sin engancharlo al de FastAPI el endpoint queda colgado.
    _mcp = _app_mcp(_queue, _policy, lambda: _ajustes_ia().asegurar_copia())

    # La telemetría nativa de FastAPI (OpenTelemetry) va apagada: Fisherboy no exporta trazas
    # (las métricas salen por /metrics, con prometheus-client). Prendida, se activa sola según
    # qué versión de `opentelemetry-api` haya instalada, y una incompatible tumba cada pedido.
    # Un FastAPI anterior, que no la tiene, ignora el argumento.
    app = FastAPI(title="Fisherboy", version=__version__,
                  lifespan=_mcp.lifespan if _mcp is not None else None,
                  telemetry={"tracing": False, "metrics": False, "logs": False})
    app.state.settings = settings
    app.state.queue = queue
    app.state.policy = _policy
    app.state.mcp_http = _mcp is not None
    if _mcp is not None:
        app.mount("/mcp", _PuertaMcp(_mcp))
        # /mcp y /mcp/ sirven lo mismo: la gente escribe la URL de las dos formas.
        app.add_middleware(_McpSinBarra)

    # Cliente OIDC hacia Lockatus (solo modo federado; construcción perezosa).
    app.state.lk = None

    def _lk():
        if app.state.lk is None:
            from .security.lockatus_client import Lockatus
            app.state.lk = Lockatus(settings.lockatus_issuer, settings.lockatus_client_id,
                                    settings.lockatus_redirect_uri, auth.SECRET_KEY)
        return app.state.lk

    app.state.reversible = None
    app.state.reversible_built = False

    def _reversible():
        if not app.state.reversible_built:
            app.state.reversible_built = True
            try:
                from .privacy.anonimal_client import AnonimalClient
                from .privacy.reversible import build_reversible_anonymizer
                client = AnonimalClient(settings.anonimal_url, service_token=settings.anonimal_token)
                redis_client = None
                try:
                    from .queue import build_redis
                    redis_client = build_redis(settings.redis_url)
                except Exception:  # noqa: BLE001
                    redis_client = None
                app.state.reversible = build_reversible_anonymizer(
                    settings, client, policy=app.state.policy, redis_client=redis_client
                )
            except Exception as exc:  # noqa: BLE001 — sin cripto, reversible queda None
                log.warning("reversible no disponible", extra={"error": type(exc).__name__})
                app.state.reversible = None
        return app.state.reversible

    @app.get("/healthz")
    async def healthz():
        return {"status": "ok", "app_mode": settings.app_mode.value, "version": __version__,
                "download_mode": settings.file_download_mode}

    # --- Auth (espejo de Escriba): login por rol, cookie + Bearer ---------------
    @app.post("/api/login")
    async def login(body: LoginRequest, request: Request):
        # Anti fuerza-bruta: rate-limit por IP sobre los intentos de login (falla
        # abierto si no hay Redis, igual que el resto). Cuenta TODOS los intentos,
        # válidos o no, para que un atacante no pueda sondear claves sin freno.
        client_ip = request.client.host if request.client else "?"
        if not ratelimit.allow(_queue()._r, f"login:{client_ip}",
                               limit=settings.max_logins_per_min):
            raise HTTPException(status_code=429, detail="Demasiados intentos; probá en un minuto.")
        role = auth.role_for_password(body.key)
        if role is None:
            raise HTTPException(status_code=401, detail="Clave inválida.")
        resp = JSONResponse({"role": role, "caps": auth.caps_for(role)})
        resp.set_cookie(auth.COOKIE_NAME, auth.make_token(role), httponly=True,
                        secure=settings.cookie_secure, samesite="lax",
                        max_age=auth.SESSION_TTL, path="/")
        return resp

    @app.post("/api/logout")
    async def logout():
        resp = JSONResponse({"ok": True})
        resp.delete_cookie(auth.COOKIE_NAME, path="/", samesite="lax",
                           secure=settings.cookie_secure)
        return resp

    # --- SSO federado con Lockatus (solo si AUTH_MODE=federado) ------------------
    # /auth/login delega el login en el hub; /auth/callback canjea el código, verifica
    # los tokens RS256 contra el JWKS (offline), mapea el rol y siembra la MISMA cookie
    # fb_session → el resto del gate por rol no cambia. En modo local, ambas redirigen a /.
    @app.get("/auth/login", include_in_schema=False)
    def auth_login():
        if settings.auth_mode != "federado":
            return RedirectResponse("/", status_code=302)
        lk = _lk()
        verifier, challenge = lk.pkce()
        state, nonce = lk.random_id(), lk.random_id()
        tx = lk.sign({"verifier": verifier, "state": state, "nonce": nonce, "exp": (time.time() + 600) * 1000})
        resp = RedirectResponse(lk.authorize_url(state, nonce, challenge), status_code=302)
        resp.set_cookie(_OIDC_COOKIE, tx, httponly=True, secure=settings.cookie_secure,
                        samesite="lax", max_age=600, path="/")
        return resp

    @app.get("/auth/callback", include_in_schema=False)
    def auth_callback(request: Request):
        if settings.auth_mode != "federado":
            return RedirectResponse("/", status_code=302)
        if request.query_params.get("error"):
            return HTMLResponse(
                f"Acceso denegado por Lockatus: {html.escape(request.query_params['error'])}",
                status_code=403)
        lk = _lk()
        tx = lk.unsign(request.cookies.get(_OIDC_COOKIE, ""))
        code, state = request.query_params.get("code"), request.query_params.get("state")
        if not tx or not code or state != tx["state"]:
            return RedirectResponse("/auth/login", status_code=302)
        try:
            tok = lk.exchange(code, tx["verifier"])
            lk.verify_jwt(tok["id_token"], audience=settings.lockatus_client_id, nonce=tx["nonce"])
            claims = lk.verify_jwt(tok["access_token"], audience=settings.lockatus_client_id)
        except Exception:  # noqa: BLE001 — token inválido = sin sesión
            return RedirectResponse("/?login=error", status_code=302)
        role = _fb_role_from_lockatus(claims.get("role"))
        resp = RedirectResponse("/", status_code=302)
        resp.delete_cookie(_OIDC_COOKIE, path="/")
        resp.set_cookie(auth.COOKIE_NAME, auth.make_token(role), httponly=True,
                        secure=settings.cookie_secure, samesite="lax",
                        max_age=auth.SESSION_TTL, path="/")
        return resp

    # Qué cambió desde la última versión que vio este navegador (sale del CHANGELOG.md).
    # ?desde=X.Y.Z -> las posteriores hasta la actual; sin desde -> solo la actual;
    # ?todas=1 -> el historial hasta la que corre. Misma auth que el resto de la API.
    def _redis_o_nada():
        try:
            return _queue()._r
        except Exception:  # noqa: BLE001
            return None

    ajustes_api.registrar(app, settings, _ajustes_ia, _redis_o_nada)

    @app.get("/api/novedades")
    async def get_novedades(request: Request, desde: str | None = None, todas: str | None = None):
        if auth.role_from_request(request) is None:
            raise HTTPException(status_code=401, detail="Necesitás iniciar sesión.")
        versiones = novedades.todas()
        if todas == "1":
            elegidas = novedades.hasta(versiones, __version__)
        else:
            vista = desde if novedades.es_version(desde) else None
            elegidas = novedades.desde(versiones, vista, __version__)
        return {"version": __version__, "versiones": [v.a_dict() for v in elegidas]}

    @app.get("/api/me")
    async def me(request: Request):
        role = auth.role_from_request(request)
        if role is None:
            raise HTTPException(status_code=401, detail="Necesitás iniciar sesión.")
        from .net import gallery, instagram, media
        proxy_modes = settings.file_download_mode in ("both", "proxy")
        can_capture = bool(auth.caps_for(role).get("capture"))
        video_ok = proxy_modes and media.ytdlp_available() and can_capture
        gallery_ok = proxy_modes and gallery.gallerydl_available() and can_capture
        ig_ok = (proxy_modes and role == "dios" and instagram.instaloader_available()
                 and bool(settings.ig_sessionid))
        allowed_modes = sorted(m.value for m in app.state.policy.allowed_modes(Rol(role)))
        return {"role": role, "caps": auth.caps_for(role), "auth_enabled": auth.auth_enabled(),
                "download_mode": settings.file_download_mode,
                "video_download": video_ok, "ffmpeg": media.ffmpeg_available(),
                "pot": media.pot_available(),   # PO Token provider: sin él YouTube esconde el audio
                "gallery_download": gallery_ok, "instagram_data": ig_ok,
                "comments_download": proxy_modes and can_capture,
                "ia": _ajustes_ia().vigente() is not None,      # hay un modelo de IA configurado
                "allowed_modes": allowed_modes, "default_mode": app.state.policy._default.value}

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

    @app.post("/api/jobs", status_code=202)
    async def create_job(req: JobRequest, request: Request):
        # 1. autenticación + rol efectivo (de la sesión, no escalable) + identidad
        session_role, owner_jti = auth.identity_from_request(request)
        role = _effective_role(request, req.rol, session_role)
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
        if owner_jti:
            sobre.meta["owner_jti"] = owner_jti      # dueño de la sesión (ownership en lectura)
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
            from .net.social import social_platform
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
            from .fetchers.actions import from_login, validate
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
            sobre.meta["session"] = str(req.session)[:64]
        # El worker tiene que ver lo mismo que la pantalla: si Redis se vació o quedó con
        # una copia vieja, acá se corrige antes de que el trabajo entre a la cola.
        _ajustes_ia().asegurar_copia()
        _queue().enqueue(sobre)

        log.info("job encolado", extra={"job_id": job_id, "mode": mode.value, "rol": role})
        return {"job_id": job_id, "status": JobStatus.PENDIENTE.value}

    @app.get("/api/jobs/{job_id}")
    async def get_job(job_id: str, request: Request):
        role, jti = auth.identity_from_request(request)
        if role is None:
            raise HTTPException(status_code=401, detail="Necesitás iniciar sesión.")
        sobre = _queue().get(job_id)
        if sobre is None:
            raise HTTPException(status_code=404, detail="job no encontrado")
        # Ownership: si el job tiene dueño y no sos vos (ni dios), 404 (no filtra existencia).
        owner = sobre.meta.get("owner_jti")
        if owner and role != "dios" and owner != jti:
            raise HTTPException(status_code=404, detail="job no encontrado")
        # Nunca devolver los secretos por-job (proxy/captcha/cookies). Ver public_dump.
        return JSONResponse(sobre.public_dump(mode="json"))

    @app.get("/api/jobs/{job_id}/artifacts/{name}")
    async def get_job_artifact(job_id: str, name: str, request: Request):
        """Sirve un screenshot/PDF que produjeron las acciones de browser (ADR-011).

        Los artefactos son bytes: no viajan en el Sobre, viven en Redis con el mismo TTL.
        Mismo control de dueño que GET /api/jobs/{id}: si el job no es tuyo, 404 (no se filtra
        ni siquiera que existe). El nombre se restringe a los que el propio job registró, así
        que no hay forma de recorrer las claves de Redis desde acá."""
        role, jti = auth.identity_from_request(request)
        if role is None:
            raise HTTPException(status_code=401, detail="Necesitás iniciar sesión.")
        sobre = _queue().get(job_id)
        if sobre is None:
            raise HTTPException(status_code=404, detail="job no encontrado")
        owner = sobre.meta.get("owner_jti")
        if owner and role != "dios" and owner != jti:
            raise HTTPException(status_code=404, detail="job no encontrado")
        if name not in (sobre.meta.get("artifact_names") or []):
            raise HTTPException(status_code=404, detail="ese archivo no es de este job")
        blob = _queue()._r.get(f"fisherboy:artifact:{job_id}:{name}")
        if not blob:
            raise HTTPException(status_code=404, detail="el archivo expiró o no está disponible")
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

    @app.post("/api/proxy/test")
    async def proxy_test(req: ProxyTestRequest, request: Request):
        """Prueba un proxy: rutea una request por él y devuelve la IP de salida + latencia.

        Da feedback inmediato en la UI antes de correr un job. Gateado al rol que habilita
        proxy (ángel/dios), rate-limited, y el proxy se valida contra la denylist SSRF.
        El destino de prueba es FIJO (echo de IP), no controlado por el usuario.
        """
        role, _ = auth.identity_from_request(request)
        if role is None:
            raise HTTPException(status_code=401, detail="Necesitás iniciar sesión.")
        if not auth.caps_for(role).get("proxy"):
            raise HTTPException(status_code=403, detail=f"Tu rol '{role}' no habilita usar proxy.")
        client_ip = request.client.host if request.client else "?"
        if not ratelimit.allow(_queue()._r, f"proxytest:{client_ip}", limit=settings.max_jobs_per_min):
            raise HTTPException(status_code=429, detail="Demasiadas pruebas; probá en un minuto.")
        try:
            validate_proxy_url(req.proxy, allow_private=settings.allow_private_targets)
        except SSRFError as e:
            raise HTTPException(status_code=400, detail=f"proxy inválido: {e}")

        import time as _time

        import httpx

        def _egress_ip() -> str:
            """IP de salida REAL (sin proxy), para sugerirle al usuario qué autorizar."""
            try:
                rr = httpx.get("http://ip-api.com/json/?fields=query", timeout=6.0)
                return (rr.json() or {}).get("query", "")
            except Exception:  # noqa: BLE001
                return ""

        # Echo de IP a través del proxy (destino fijo y seguro). ip-api da IP + país.
        t0 = _time.monotonic()
        try:
            with httpx.Client(proxy=req.proxy, timeout=12.0, follow_redirects=False) as c:
                r = c.get("http://ip-api.com/json/?fields=status,country,countryCode,query")
                ms = int((_time.monotonic() - t0) * 1000)
                data = {}
                try:
                    data = r.json()
                except Exception:  # noqa: BLE001
                    data = {}
                ip = data.get("query") or ""
                if not ip:  # fallback: solo IP, por HTTPS
                    rr = c.get("https://api.ipify.org?format=json")
                    try:
                        ip = (rr.json() or {}).get("ip", "")
                    except Exception:  # noqa: BLE001
                        ip = ""
                if not ip:
                    return {"ok": False, "error": "el proxy respondió pero no se pudo leer la IP de salida"}
                return {"ok": True, "ip": ip, "country": data.get("country", ""),
                        "country_code": data.get("countryCode", ""), "ms": ms}
        except httpx.ProxyError:
            return {"ok": False, "kind": "auth",
                    "error": "el proxy rechazó la autenticación — revisá usuario y clave."}
        except (httpx.ConnectError, httpx.ConnectTimeout):
            # El proxy no contesta a nivel TCP: caído, puerto mal, o (lo más común) tu IP
            # no está autorizada. Muchos proveedores (InstantProxies, etc.) usan whitelist de IP.
            return {"ok": False, "kind": "noconnect", "your_ip": _egress_ip(),
                    "error": "no conecta con el proxy (timeout). Si tu proveedor autoriza por IP, "
                             "habilitá tu IP de salida:"}
        except httpx.HTTPError as e:
            return {"ok": False, "error": f"falló por el proxy ({type(e).__name__})"}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": f"falló la prueba ({type(e).__name__})"}

    # --- Descarga de archivos vía Fisherboy (proxy stream) ----------------------
    def _download_enabled() -> None:
        if settings.file_download_mode in ("off", "direct"):
            raise HTTPException(status_code=403,
                                detail="La descarga vía Fisherboy está deshabilitada (FILE_DOWNLOAD_MODE).")

    @app.get("/api/download")
    async def download(request: Request, url: str):
        """Baja un archivo remoto a través de Fisherboy (stream SSRF-seguro, tope de tamaño).

        Útil para hotlink-protection o para usar el egress del server. Gateado a sesión
        y rate-limited. La URL se valida contra la denylist SSRF en cada salto."""
        role, _ = auth.identity_from_request(request)
        if role is None:
            raise HTTPException(status_code=401, detail="Necesitás iniciar sesión.")
        _download_enabled()
        client_ip = request.client.host if request.client else "?"
        if not ratelimit.allow(_queue()._r, f"dl:{client_ip}", limit=settings.max_jobs_per_min):
            raise HTTPException(status_code=429, detail="Demasiadas descargas; probá en un minuto.")

        from .fetchers.base import FetchError
        from .net.download import open_stream, safe_filename
        from .security.ssrf import SSRFError
        try:
            dl_client, resp = open_stream(url, allow_private=settings.allow_private_targets,
                                          timeout_s=settings.fetch_timeout_s)
        except SSRFError as e:
            raise HTTPException(status_code=400, detail=f"URL no permitida: {e}")
        except FetchError as e:
            raise HTTPException(status_code=502, detail=str(e))

        ctype = resp.headers.get("content-type", "application/octet-stream")
        clen = resp.headers.get("content-length")
        if clen and clen.isdigit() and int(clen) > settings.download_max_bytes:
            resp.close()
            dl_client.close()
            raise HTTPException(status_code=413,
                                detail=f"El archivo supera el límite de {settings.download_max_bytes} bytes.")
        fname = safe_filename(url, resp.headers.get("content-disposition", ""), ctype)
        cap = settings.download_max_bytes

        def _gen():
            total = 0
            try:
                for chunk in resp.iter_bytes():
                    total += len(chunk)
                    if total > cap:
                        break   # corta el stream si excede el tope (sin content-length previo)
                    yield chunk
            finally:
                resp.close()
                dl_client.close()

        from urllib.parse import quote
        disp = f"attachment; filename*=UTF-8''{quote(fname)}"
        return StreamingResponse(_gen(), media_type=ctype, headers={"Content-Disposition": disp})

    @app.post("/api/download/zip")
    async def download_zip(req: DownloadZipRequest, request: Request):
        """Empaqueta varios archivos remotos en un ZIP (a memoria, con tope total)."""
        role, _ = auth.identity_from_request(request)
        if role is None:
            raise HTTPException(status_code=401, detail="Necesitás iniciar sesión.")
        _download_enabled()
        client_ip = request.client.host if request.client else "?"
        if not ratelimit.allow(_queue()._r, f"dlzip:{client_ip}", limit=settings.max_jobs_per_min):
            raise HTTPException(status_code=429, detail="Demasiadas descargas; probá en un minuto.")
        urls = [u for u in (req.urls or []) if isinstance(u, str) and u.strip()][:100]
        if not urls:
            raise HTTPException(status_code=400, detail="No hay URLs para empaquetar.")

        import io
        import zipfile

        from .fetchers.base import FetchError
        from .net.download import fetch_bytes
        from .security.ssrf import SSRFError

        buf = io.BytesIO()
        budget = settings.download_max_bytes
        used = 0
        added = 0
        seen_names: set[str] = set()
        errors: list[str] = []
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            for u in urls:
                remaining = budget - used
                if remaining <= 0:
                    errors.append("tope total alcanzado")
                    break
                try:
                    data, name, _ct = fetch_bytes(
                        u, max_bytes=remaining,
                        allow_private=settings.allow_private_targets,
                        timeout_s=settings.fetch_timeout_s)
                except (SSRFError, FetchError) as e:
                    errors.append(f"{u}: {e}")
                    continue
                used += len(data)
                base = name or "archivo"
                final = base
                i = 1
                while final in seen_names:   # evita colisiones de nombre en el zip
                    stem, dot, ext = base.rpartition(".")
                    final = f"{stem}_{i}.{ext}" if dot else f"{base}_{i}"
                    i += 1
                seen_names.add(final)
                zf.writestr(final, data)
                added += 1
            if added == 0:
                raise HTTPException(status_code=502,
                                    detail="No se pudo bajar ningún archivo. " + (errors[0] if errors else ""))
        buf.seek(0)
        headers = {"Content-Disposition": "attachment; filename=fisherboy-archivos.zip"}
        return StreamingResponse(iter([buf.getvalue()]), media_type="application/zip", headers=headers)

    # --- Login interactivo (ADR-013): el navegador del server, en tu pantalla ---------
    def _login_store():
        """El mismo store de sesiones que usan los jobs, para que lo guardado sirva allá."""
        from .fetchers.session_store import BrowserSessionStore
        return BrowserSessionStore(_queue()._r, ttl_s=settings.browser_session_ttl_s)

    def _login_ident(request: Request) -> str:
        """Dueño de la sesión de login. Namespacea igual que en los jobs."""
        role, jti = auth.identity_from_request(request)
        if role is None:
            raise HTTPException(status_code=401, detail="Necesitás iniciar sesión.")
        if not auth.caps_for(role).get("capture"):
            raise HTTPException(status_code=403,
                                detail=f"Tu rol '{role}' no habilita abrir un navegador.")
        return str(jti or role)

    @app.post("/api/browser-login/start")
    async def browser_login_start(request: Request):
        """Abre un navegador en el server, apuntando a `url`, para que el usuario se loguee.

        Es la única vía que aguanta 2FA y captchas: los resuelve la persona. Lo que se guarda
        al final es el storage_state bajo `session`, que es lo que después consumen los jobs."""
        from .net import browser_login
        dueno = _login_ident(request)
        try:
            body = await request.json()
        except Exception:  # noqa: BLE001
            body = {}
        url = (body.get("url") or "").strip()
        nombre = (body.get("session") or "").strip()[:64]
        if not url or not nombre:
            raise HTTPException(status_code=400, detail="Faltan `url` y `session` (el nombre).")
        try:
            validate_proxy_url(body.get("proxy") or "") if body.get("proxy") else None
        except SSRFError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        try:
            token, ses = browser_login.abrir(
                url, nombre=nombre, dueno=dueno, store=_login_store(),
                proxy=(body.get("proxy") or "").strip() or settings.yt_proxy,
                allow_private=settings.allow_private_targets,
                locale=settings.browser_locale, user_agent=settings.browser_user_agent,
            )
        except browser_login.LoginError as e:
            raise HTTPException(status_code=429, detail=str(e)) from e
        log.info("login interactivo abierto", extra={"session": nombre})
        return {"token": token, "estado": ses.estado,
                "ancho": browser_login.ANCHO, "alto": browser_login.ALTO}

    @app.get("/api/browser-login/{token}/frame")
    async def browser_login_frame(token: str, request: Request, desde: int = 0):
        """La última foto del navegador remoto. La UI la pide en bucle.

        `desde` es el número del último cuadro que ya tiene el cliente: si la pantalla no
        cambió desde entonces, se devuelve 204 sin cuerpo. En una pantalla quieta (que es la
        mayor parte del tiempo mientras leés un formulario) el tráfico baja a cero."""
        from .net import browser_login
        dueno = _login_ident(request)
        ses = browser_login.obtener(token, dueno)
        if ses is None:
            raise HTTPException(status_code=404, detail="Esa ventana de login no existe.")
        cab = {"Cache-Control": "no-store", "X-Login-Estado": ses.estado,
               "X-Login-Seq": str(ses.seq), "X-Login-Url": ses.url_actual[:400]}
        if ses.seq and desde >= ses.seq:
            return Response(status_code=204, headers=cab)   # nada nuevo que mandar
        img = ses.frame
        if not img:
            # Todavía no hay primer frame (el navegador está arrancando).
            raise HTTPException(status_code=202, detail=ses.error or "arrancando")
        return Response(content=img, media_type="image/jpeg", headers=cab)

    @app.post("/api/browser-login/{token}/event")
    async def browser_login_event(token: str, request: Request):
        """Reinyecta un click/tecla/scroll en el navegador remoto."""
        from .net import browser_login
        dueno = _login_ident(request)
        ses = browser_login.obtener(token, dueno)
        if ses is None:
            raise HTTPException(status_code=404, detail="Esa ventana de login no existe.")
        try:
            cmd = await request.json()
        except Exception:  # noqa: BLE001
            cmd = {}
        if cmd.get("tipo") == "guardar":     # guardar tiene su propio endpoint
            raise HTTPException(status_code=400, detail="Usá /save para guardar.")
        try:
            ses.enviar(cmd)
        except browser_login.LoginError as e:
            raise HTTPException(status_code=409, detail=str(e)) from e
        return {"ok": True, "estado": ses.estado}

    @app.post("/api/browser-login/{token}/save")
    async def browser_login_save(token: str, request: Request):
        """Guarda la sesión ya logueada y cierra el navegador."""
        from .net import browser_login
        dueno = _login_ident(request)
        ses = browser_login.obtener(token, dueno)
        if ses is None:
            raise HTTPException(status_code=404, detail="Esa ventana de login no existe.")
        import anyio
        ok = await anyio.to_thread.run_sync(ses.guardar)   # bloquea hasta ~6s: al threadpool
        browser_login.cerrar(token, dueno)
        if not ok:
            raise HTTPException(status_code=500,
                                detail=ses.error or "No se pudo guardar la sesión.")
        return {"ok": True, "session": ses.nombre}

    @app.delete("/api/browser-login/{token}")
    async def browser_login_close(token: str, request: Request):
        from .net import browser_login
        dueno = _login_ident(request)
        return {"ok": browser_login.cerrar(token, dueno)}

    # --- Sesión de agente: receta + IA + humano (docs/AGENT.md) -------------------
    def _agente(token: str, request: Request):
        from .net import browser_agent
        ses = browser_agent.obtener(token, _login_ident(request))
        if ses is None:
            raise HTTPException(status_code=404, detail="Esa sesión de agente no existe.")
        return ses

    @app.post("/api/agent/start")
    async def agent_start(request: Request):
        """Abre una sesión de agente. `secretos` se usa adentro y no vuelve en ninguna respuesta."""
        from .net import browser_agent, recipe
        dueno = _login_ident(request)
        try:
            body = await request.json()
        except Exception:  # noqa: BLE001
            body = {}
        url = str(body.get("url") or "").strip()
        permitidos = settings.agent_allowed_domains
        if not permitidos:
            raise HTTPException(status_code=403, detail="La sesión de agente está apagada "
                                                        "(AGENT_ALLOWED_DOMAINS vacío).")
        pedidos = [str(d).strip().lower() for d in (body.get("dominios") or []) if str(d).strip()]
        if permitidos == ["*"]:
            # Abierto: cada sesión dice sus dominios (una lista vacía sería «sin límite»).
            if not pedidos or any(d == "*" for d in pedidos):
                raise HTTPException(status_code=400, detail="Con AGENT_ALLOWED_DOMAINS=* cada sesión "
                                                            "tiene que traer sus `dominios`.")
            dominios = pedidos
        else:
            dominios = [d for d in pedidos if any(d == p or d.endswith("." + p) for p in permitidos)]
            if not dominios:
                dominios = list(permitidos)
        if not url or not recipe.dominio_permitido(url, dominios):
            raise HTTPException(status_code=400, detail="`url` falta o está fuera de los dominios "
                                                        "permitidos para la sesión de agente.")
        # El login guardado con ese nombre (se carga al arrancar y se guarda al terminar).
        session = str(body.get("session") or "").strip()[:80]
        llm = None
        if body.get("ia"):
            # El modelo vigente: lo guardado desde la pantalla o, si no hay, el entorno.
            cfg_ia = _ajustes_ia().vigente()
            if cfg_ia is not None:
                llm = ajustes_ia.cliente_para(cfg_ia)
        try:
            token, ses = browser_agent.abrir(
                url, dueno=dueno, receta=body.get("receta") or [],
                variables=body.get("variables") or {}, secretos=body.get("secretos") or {},
                dominios=dominios, ia=bool(llm), objetivo=str(body.get("objetivo") or ""),
                llm_complete=llm, allow_private=settings.allow_private_targets,
                locale=settings.browser_locale, session=session, mantener=bool(body.get("mantener")),
                store=_login_store() if session else None, traza=bool(body.get("traza")))
        except browser_agent.AgentError as e:
            raise HTTPException(status_code=429 if "sesiones" in str(e) else 400,
                                detail=str(e)) from e
        log.info("sesión de agente abierta", extra={"ia": bool(llm), "pasos": len(body.get("receta") or [])})
        return {"token": token, "estado": ses.estado, "ia": bool(llm),
                "ancho": browser_agent.ANCHO, "alto": browser_agent.ALTO}

    @app.get("/api/agent/{token}")
    async def agent_status(token: str, request: Request):
        return _agente(token, request).resumen()

    @app.get("/api/agent/{token}/frame")
    async def agent_frame(token: str, request: Request, desde: int = 0, esperar_ms: int = 0):
        """La última foto de la sesión. `desde` es el número que ya tiene el cliente.

        `esperar_ms` (0–5000) pide ESPERA LARGA: si no hay nada más nuevo que `desde`, el pedido
        se queda esperando y vuelve en el instante en que la foto cambia, o con 204 al
        cumplirse el tiempo. Sin el parámetro, contesta lo que hay y listo (el cliente vuelve a
        preguntar en unos milisegundos, que es lo que agrega el medio segundo de demora cuando
        una persona está manejando el navegador).

        La espera corre en un hilo aparte: es una espera de `threading`, y dejarla en el bucle
        de eventos colgaría toda la API, no solo este pedido.
        """
        import anyio

        ses = _agente(token, request)
        espera_s = min(max(int(esperar_ms), 0), MAX_FRAME_ESPERA_MS) / 1000
        if espera_s and desde >= ses.seq:
            await anyio.to_thread.run_sync(ses.esperar_frame, desde, espera_s)
        # Las cabeceras se arman DESPUÉS de esperar: tienen que decir el seq que hay ahora.
        cab = {"Cache-Control": "no-store", "X-Agent-Estado": ses.estado,
               "X-Agent-Seq": str(ses.seq), "X-Agent-Url": ses.url_actual[:400]}
        if ses.seq and desde >= ses.seq:
            return Response(status_code=204, headers=cab)
        img = ses.frame
        if not img:
            return Response(status_code=202, headers=cab)
        return Response(content=img, media_type="image/jpeg", headers=cab)

    @app.post("/api/agent/{token}/event")
    async def agent_event(token: str, request: Request):
        from .net import browser_agent
        ses = _agente(token, request)
        try:
            cmd = await request.json()
        except Exception:  # noqa: BLE001
            cmd = {}
        try:
            ses.enviar(cmd if isinstance(cmd, dict) else {})
        except browser_agent.AgentError as e:
            raise HTTPException(status_code=409, detail=str(e)) from e
        return {"ok": True, "estado": ses.estado}

    @app.post("/api/agent/{token}/takeover")
    async def agent_takeover(token: str, request: Request):
        from .net import browser_agent
        ses = _agente(token, request)
        try:
            ses.tomar_control()
        except browser_agent.AgentError as e:
            raise HTTPException(status_code=409, detail=str(e)) from e
        return {"ok": True, "estado": ses.estado}

    @app.post("/api/agent/{token}/ok")
    async def agent_ok(token: str, request: Request):
        """La persona da el OK para lo que no se deshace (el freno lo puso el código)."""
        from .net import browser_agent
        ses = _agente(token, request)
        try:
            ses.ok()
        except browser_agent.AgentError as e:
            raise HTTPException(status_code=409, detail=str(e)) from e
        return {"ok": True}

    @app.post("/api/agent/{token}/no")
    async def agent_no(token: str, request: Request):
        from .net import browser_agent
        ses = _agente(token, request)
        try:
            ses.no()
        except browser_agent.AgentError as e:
            raise HTTPException(status_code=409, detail=str(e)) from e
        return {"ok": True}

    @app.get("/api/agent/{token}/punto")
    async def agent_punto(token: str, request: Request, x: float = 0, y: float = 0, activo: int = 0):
        """Qué elemento hay en ese punto (o el que tiene el foco). Sólo lee la página."""
        import asyncio

        from .net import browser_agent
        ses = _agente(token, request)
        try:
            return await asyncio.to_thread(ses.punto, x, y, bool(activo))
        except browser_agent.AgentError as e:
            raise HTTPException(status_code=409, detail=str(e)) from e

    @app.post("/api/agent/{token}/resume")
    async def agent_resume(token: str, request: Request):
        ses = _agente(token, request)
        ses.devolver()
        return {"ok": True, "estado": ses.estado}

    @app.get("/api/agent/{token}/captures")
    async def agent_captures(token: str, request: Request):
        """Respuestas JSON capturadas (paso `capture`). Aparte del resumen: pueden pesar."""
        return {"capturas": list(_agente(token, request).capturas)}

    @app.get("/api/agent/{token}/receta-sugerida")
    async def agent_receta_sugerida(token: str, request: Request):
        """La receta de `fetch` que baja lo mismo que vio la sesión, sin manejar la pantalla.

        Es una propuesta para revisar: las variables van como `{{var:...}}`, los ids que salen
        de una respuesta como `{{res:...}}`, y los POST quedan en `omitidos`."""
        return _agente(token, request).receta_sugerida()

    @app.get("/api/agent/{token}/files/{n}")
    async def agent_file(token: str, n: int, request: Request):
        ses = _agente(token, request)
        meta = next((a for a in ses.archivos if a.get("n") == n), None)
        if meta is None:
            raise HTTPException(status_code=404, detail="Ese archivo no es de esta sesión.")
        nombre = str(meta.get("nombre") or f"archivo-{n}").replace('"', "")
        return Response(content=ses.blob(n), media_type=meta.get("tipo") or "application/octet-stream",
                        headers={"Content-Disposition": f'attachment; filename="{nombre}"'})

    @app.delete("/api/agent/{token}")
    async def agent_close(token: str, request: Request):
        from .net import browser_agent
        return {"ok": browser_agent.cerrar(token, _login_ident(request))}

    # --- Modo VNC: el escritorio del server (popups, pestañas) --------------------
    # Archivos del cliente noVNC (los trae el paquete `novnc` de Debian). Se montan solo si
    # estan: sin ellos el modo VNC no se ofrece y el liviano anda igual.
    for _novnc_dir in ("/usr/share/novnc", "/usr/share/webapps/novnc"):
        import os as _os
        if _os.path.isdir(_novnc_dir):
            from fastapi.staticfiles import StaticFiles
            app.mount("/novnc", StaticFiles(directory=_novnc_dir, html=True), name="novnc")
            break

    @app.get("/api/browser-login/vnc/available")
    async def vnc_available(request: Request):
        """¿La imagen trae Xvfb/x11vnc? La UI lo usa para ofrecer o no el modo pesado."""
        _login_ident(request)
        from .net import browser_vnc
        ok, motivo = browser_vnc.disponible()
        return {"ok": ok, "motivo": motivo}

    @app.post("/api/browser-login/vnc/start")
    async def vnc_start(request: Request):
        """Levanta pantalla virtual + VNC + Chromium con ventana, y devuelve por dónde verlo."""
        from .net import browser_vnc
        dueno = _login_ident(request)
        try:
            body = await request.json()
        except Exception:  # noqa: BLE001
            body = {}
        url = (body.get("url") or "").strip()
        nombre = (body.get("session") or "").strip()[:64]
        if not url or not nombre:
            raise HTTPException(status_code=400, detail="Faltan `url` y `session` (el nombre).")
        try:
            token, ses = browser_vnc.abrir(
                url, nombre=nombre, dueno=dueno, store=_login_store(),
                proxy=(body.get("proxy") or "").strip() or settings.yt_proxy,
                allow_private=settings.allow_private_targets, locale=settings.browser_locale,
            )
        except browser_vnc.VncError as e:
            raise HTTPException(status_code=429, detail=str(e)) from e
        return {"token": token, "estado": ses.estado,
                "ancho": browser_vnc.ANCHO, "alto": browser_vnc.ALTO}

    @app.get("/api/browser-login/vnc/{token}/status")
    async def vnc_status(token: str, request: Request):
        from .net import browser_vnc
        dueno = _login_ident(request)
        ses = browser_vnc.obtener(token, dueno)
        if ses is None:
            raise HTTPException(status_code=404, detail="Esa ventana VNC no existe.")
        return {"estado": ses.estado, "error": ses.error}

    @app.post("/api/browser-login/vnc/{token}/save")
    async def vnc_save(token: str, request: Request):
        from .net import browser_vnc
        dueno = _login_ident(request)
        ses = browser_vnc.obtener(token, dueno)
        if ses is None:
            raise HTTPException(status_code=404, detail="Esa ventana VNC no existe.")
        import anyio
        ok = await anyio.to_thread.run_sync(ses.guardar)
        browser_vnc.cerrar(token, dueno)
        if not ok:
            raise HTTPException(status_code=500, detail=ses.error or "No se pudo guardar.")
        return {"ok": True, "session": ses.nombre}

    @app.delete("/api/browser-login/vnc/{token}")
    async def vnc_close(token: str, request: Request):
        from .net import browser_vnc
        dueno = _login_ident(request)
        return {"ok": browser_vnc.cerrar(token, dueno)}

    @app.websocket("/api/browser-login/vnc/{token}/ws")
    async def vnc_ws(websocket: WebSocket, token: str):
        """Puente WebSocket ↔ el x11vnc local. Es lo que hace websockify, pero acá adentro.

        Así el VNC no necesita un puerto propio expuesto (ni tocar el deploy de EasyPanel):
        viaja por el mismo dominio y la misma cookie de sesión que el resto de la API. El
        x11vnc escucha solo en 127.0.0.1, así que este puente es la ÚNICA puerta, y exige
        sesión + rol antes de tender el túnel."""
        import anyio

        from .net import browser_vnc

        # Auth: el WebSocket no pasa por las dependencias HTTP, hay que validarlo a mano.
        role, jti = auth.identity_from_request(websocket)
        if role is None or not auth.caps_for(role).get("capture"):
            await websocket.close(code=1008)
            return
        if browser_vnc.obtener(token, str(jti or role)) is None:
            await websocket.close(code=1008)
            return

        # Subprotocolo: SOLO se devuelve si el cliente pidio uno. noVNC moderno abre el
        # WebSocket con la lista VACIA; si el server igual contesta "binary", el navegador ve
        # un subprotocolo que nunca pidio y CORTA la conexion ("connection is closed").
        _pedidos = [x.strip() for x in
                    (websocket.headers.get("sec-websocket-protocol") or "").split(",") if x.strip()]
        await websocket.accept(subprotocol=(_pedidos[0] if _pedidos else None))
        try:
            stream = await anyio.connect_tcp("127.0.0.1", browser_vnc.VNC_PORT)
        except OSError:
            await websocket.close(code=1011)
            return

        async def del_vnc_al_navegador():
            try:
                async for chunk in stream:
                    await websocket.send_bytes(chunk)
            except Exception:  # noqa: BLE001 — se cortó una punta: cerramos las dos
                pass

        async def del_navegador_al_vnc():
            try:
                while True:
                    # receive() y no receive_bytes(): si un cliente manda un marco de TEXTO,
                    # receive_bytes lanza y se cortaria la sesion entera por nada.
                    msg = await websocket.receive()
                    if msg.get("type") == "websocket.disconnect":
                        break
                    dato = msg.get("bytes")
                    if dato is None and msg.get("text") is not None:
                        dato = msg["text"].encode("latin-1", errors="ignore")
                    if dato:
                        await stream.send(dato)
            except Exception:  # noqa: BLE001
                pass

        try:
            async with anyio.create_task_group() as tg:
                tg.start_soon(del_vnc_al_navegador)
                tg.start_soon(del_navegador_al_vnc)
        finally:
            await stream.aclose()

    @app.get("/api/download/pot/health")
    async def download_pot_health(request: Request):
        """¿El proveedor de PO tokens (bgutil) está vivo y habla el mismo idioma que la imagen?

        Sin PO token YouTube no entrega formatos, así que este es el primer lugar donde mirar
        cuando una descarga falla. Devuelve {ok, server, plugin, mismatch, error}: `mismatch`
        avisa que el sidecar y el plugin quedaron en majors distintas (se despliegan por
        separado) — se arregla redeployando, no fijando versiones."""
        role, _ = auth.identity_from_request(request)
        if role is None:
            raise HTTPException(status_code=401, detail="Necesitás iniciar sesión.")
        if not auth.caps_for(role).get("capture"):
            raise HTTPException(status_code=403, detail="Sin permiso.")
        import anyio

        from .net import media
        # pot_probe hace una llamada HTTP bloqueante: al threadpool, para no frenar el loop.
        return await anyio.to_thread.run_sync(media.pot_probe, settings.yt_pot_url)

    @app.post("/api/download/video")
    async def download_video(request: Request):
        """Baja un video (mp4) o solo el audio (mp3) de YouTube/Vimeo/etc. con yt-dlp.

        Body JSON {url, quality?, audio?, cookies?, proxy?}. Las cookies y el proxy que el
        usuario cargó en la UI (este job) GANAN sobre YT_COOKIES/YT_PROXY del server: las
        cookies se escriben a un cookiefile temporal Netscape (secreto efímero, se borra al
        terminar). `quality`: 'best' o altura ('1080','720','480','360'), capada a
        VIDEO_MAX_HEIGHT. `audio=true`: solo audio (mp3 si hay ffmpeg, si no nativo).
        Gateado a rol con capacidad (ángel/dios), rate-limited, y la URL se restringe a
        plataformas conocidas (no es un proxy genérico). Tope de tamaño por formato.
        Si YouTube/la plataforma exige sesión (IP bloqueada) devuelve 422 needs_cookies en
        vez de un 502 (que el gateway se come y deja el error ilegible)."""
        role, _jti = auth.identity_from_request(request)
        if role is None:
            raise HTTPException(status_code=401, detail="Necesitás iniciar sesión.")
        if not auth.caps_for(role).get("capture"):   # ángel/dios (operación cara)
            raise HTTPException(status_code=403, detail=f"Tu rol '{role}' no habilita descargar video.")
        _download_enabled()
        try:
            body = await request.json()
        except Exception:  # noqa: BLE001
            body = {}
        url = (body.get("url") or "").strip()
        quality = body.get("quality") or "best"
        audio = bool(body.get("audio"))
        raw_cookies = body.get("cookies") or ""
        req_proxy = (body.get("proxy") or "").strip()
        from .net import media
        if not url:
            raise HTTPException(status_code=400, detail="Falta la URL.")
        if not media.ytdlp_available():
            raise HTTPException(status_code=503, detail="yt-dlp no está instalado en el servidor.")
        if not media.host_allowed(url):
            raise HTTPException(status_code=400,
                                detail="Solo se pueden bajar videos de plataformas conocidas (YouTube, Vimeo, etc.).")
        client_ip = request.client.host if request.client else "?"
        if not ratelimit.allow(_queue()._r, f"dlvid:{client_ip}", limit=settings.max_jobs_per_min):
            raise HTTPException(status_code=429, detail="Demasiadas descargas; probá en un minuto.")

        import json
        import mimetypes
        import os
        import shutil
        import tempfile
        import threading
        from urllib.parse import urlsplit

        from .security import cookies as cookmod

        quality = quality if quality in media.QUALITIES else "best"

        # Cookies de la UI (este job) > YT_COOKIES del server. Cookiefile temporal Netscape,
        # se borra al terminar. El proxy de la UI gana sobre YT_PROXY del server.
        host = (urlsplit(url).hostname or "").lower()
        dom = ("." + (host[4:] if host.startswith("www.") else host)) if host else ".youtube.com"
        netscape = cookmod.to_netscape(raw_cookies, dom) if raw_cookies else ""
        # Puente con el login interactivo (ADR-013): si el job nombra una sesion de browser, sus
        # cookies valen tambien para bajar video. Es lo que cierra el circulo de YouTube: te
        # logueas UNA vez en pantalla y las descargas andan, sin exportar cookies a mano.
        # Las pegadas a mano ganan (son mas explicitas); la sesion es el fallback comodo.
        if not netscape:
            _sess = (body.get("session") or "").strip()[:64]
            if _sess:
                from .fetchers.session_store import BrowserSessionStore
                _role_dueno = str(_jti or role)
                _estado = BrowserSessionStore(
                    _queue()._r, ttl_s=settings.browser_session_ttl_s).load(_role_dueno, _sess)
                netscape = cookmod.storage_state_to_netscape(_estado)
        tmp_cookiefile = ""
        if netscape:
            fd, tmp_cookiefile = tempfile.mkstemp(prefix="fb-vid-", suffix=".txt")
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(netscape)
        cookiefile = tmp_cookiefile or settings.yt_cookies
        had_cookies = bool(tmp_cookiefile or settings.yt_cookies)
        proxy = req_proxy or settings.yt_proxy

        # La descarga corre en background; el progreso vive en Redis bajo un token efímero.
        token = uuid.uuid4().hex
        prog_key = f"fbdl:{token}"
        r = _queue()._r

        def _set(d):
            try:
                r.set(prog_key, json.dumps(d), ex=900)   # best-effort; 15 min de TTL
            except Exception:  # noqa: BLE001
                pass

        _set({"status": "downloading", "percent": 0})

        def _hook(d):   # yt-dlp lo llama por fragmento/archivo (corre en el threadpool)
            st = d.get("status")
            if st == "downloading":
                total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                done = d.get("downloaded_bytes") or 0
                if total:
                    pct = int(done * 100 / total)
                elif d.get("fragment_count"):
                    pct = int((d.get("fragment_index") or 0) * 100 / d["fragment_count"])
                else:
                    pct = 0
                _set({"status": "downloading", "percent": min(99, max(1, pct)), "downloaded": done, "total": total})
            elif st == "finished":
                _set({"status": "procesando", "percent": 99})   # muxeo/conversión sin hook

        tmpdir = tempfile.mkdtemp(prefix="fbvid_")

        # Corre en un thread daemon (independiente del event loop): la descarga es bloqueante
        # y larga; el cliente sigue el avance por /progress y baja el archivo por /file.
        def _run_sync():
            try:
                path, name = media.download_video(
                    url, tmpdir=tmpdir,
                    max_bytes=settings.download_max_bytes, max_height=settings.video_max_height,
                    quality=quality, audio_only=audio,
                    proxy=proxy, cookiefile=cookiefile, pot_url=settings.yt_pot_url,
                    timeout_s=int(settings.fetch_timeout_s), progress_hook=_hook,
                )
                ctype = mimetypes.guess_type(name)[0] or ("audio/mpeg" if audio else "video/mp4")
                _set({"status": "done", "percent": 100, "name": name, "path": path, "ctype": ctype})
            except Exception as e:  # noqa: BLE001 — yt-dlp lanza tipos varios
                shutil.rmtree(tmpdir, ignore_errors=True)
                reason = str(e).splitlines()[0][:400] if str(e) else type(e).__name__
                # Anti-bot / pide sesión → el front muestra el modal de cookies (distinto si ya
                # había cookies cargadas → entonces están vencidas/inválidas).
                if media.is_auth_required(reason):
                    _set({"status": "error", "needs_cookies": True, "had_cookies": had_cookies, "error": reason})
                else:
                    _set({"status": "error", "error": f"No se pudo bajar: {reason}"})
            finally:
                if tmp_cookiefile:
                    try:
                        os.unlink(tmp_cookiefile)
                    except OSError:
                        pass

        threading.Thread(target=_run_sync, daemon=True).start()
        return {"token": token}

    @app.get("/api/download/video/progress/{token}")
    async def download_video_progress(token: str, request: Request):
        """Avance de una descarga: {status, percent, …}. status: downloading|procesando|done|error."""
        import json
        role, _ = auth.identity_from_request(request)
        if role is None:
            raise HTTPException(status_code=401, detail="Necesitás iniciar sesión.")
        raw = _queue()._r.get(f"fbdl:{token}")
        if not raw:
            raise HTTPException(status_code=404, detail="Descarga no encontrada o expirada.")
        try:
            data = json.loads(raw)
        except Exception:  # noqa: BLE001
            data = {"status": "error", "error": "estado ilegible"}
        data.pop("path", None)   # el path del server no se expone al cliente
        return data

    @app.get("/api/download/video/file/{token}")
    async def download_video_file(token: str, request: Request):
        """Sirve el archivo ya bajado (descarga nativa del navegador) y limpia al terminar."""
        import json
        import os
        import shutil
        from urllib.parse import quote
        role, _ = auth.identity_from_request(request)
        if role is None:
            raise HTTPException(status_code=401, detail="Necesitás iniciar sesión.")
        if not auth.caps_for(role).get("capture"):
            raise HTTPException(status_code=403, detail="Sin permiso.")
        prog_key = f"fbdl:{token}"
        r = _queue()._r
        raw = r.get(prog_key)
        if not raw:
            raise HTTPException(status_code=404, detail="Descarga no encontrada o expirada.")
        data = json.loads(raw)
        if data.get("status") != "done":
            raise HTTPException(status_code=409, detail="La descarga todavía no terminó.")
        path = data.get("path")
        name = data.get("name") or "video.mp4"
        ctype = data.get("ctype") or "application/octet-stream"
        if not path or not os.path.isfile(path):
            raise HTTPException(status_code=404, detail="El archivo ya no está disponible.")
        tmpdir = os.path.dirname(path)

        def _gen():
            try:
                with open(path, "rb") as fh:
                    while True:
                        chunk = fh.read(65536)
                        if not chunk:
                            break
                        yield chunk
            finally:
                shutil.rmtree(tmpdir, ignore_errors=True)
                try:
                    r.delete(prog_key)
                except Exception:  # noqa: BLE001
                    pass

        disp = f"attachment; filename*=UTF-8''{quote(name)}"
        return StreamingResponse(_gen(), media_type=ctype, headers={"Content-Disposition": disp})

    @app.get("/api/download/gallery")
    async def download_gallery(request: Request, url: str):
        """Baja las imágenes/galería de Instagram/X/Reddit/etc. con gallery-dl → ZIP.

        Gemelo del de video. Gateado a rol con capacidad (ángel/dios), rate-limited, y la
        URL se restringe a plataformas conocidas. Tope de cantidad y de bytes total."""
        role, _ = auth.identity_from_request(request)
        if role is None:
            raise HTTPException(status_code=401, detail="Necesitás iniciar sesión.")
        if not auth.caps_for(role).get("capture"):   # ángel/dios
            raise HTTPException(status_code=403, detail=f"Tu rol '{role}' no habilita descargar galerías.")
        _download_enabled()
        from .net import gallery
        if not gallery.gallerydl_available():
            raise HTTPException(status_code=503, detail="gallery-dl no está instalado en el servidor.")
        if not gallery.gallery_host_allowed(url):
            raise HTTPException(status_code=400,
                                detail="Solo se pueden bajar galerías de plataformas conocidas (Instagram, X, Reddit, etc.).")
        client_ip = request.client.host if request.client else "?"
        if not ratelimit.allow(_queue()._r, f"dlgal:{client_ip}", limit=settings.max_jobs_per_min):
            raise HTTPException(status_code=429, detail="Demasiadas descargas; probá en un minuto.")

        import io
        import os
        import shutil
        import tempfile
        import zipfile

        from starlette.concurrency import run_in_threadpool

        tmpdir = tempfile.mkdtemp(prefix="fbgal_")
        try:
            files = await run_in_threadpool(
                gallery.download_gallery, url, tmpdir=tmpdir, max_files=50,
                proxy=settings.yt_proxy, cookiefile=settings.yt_cookies,
                timeout_s=max(60, int(settings.fetch_timeout_s) * 6),
            )
            buf = io.BytesIO()
            budget = settings.download_max_bytes
            used = 0
            seen: set[str] = set()
            with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
                for fp in files:
                    size = os.path.getsize(fp)
                    if used + size > budget:
                        break
                    used += size
                    base = os.path.basename(fp)
                    final, i = base, 1
                    while final in seen:
                        stem, dot, ext = base.rpartition(".")
                        final = f"{stem}_{i}.{ext}" if dot else f"{base}_{i}"
                        i += 1
                    seen.add(final)
                    zf.write(fp, final)
            payload = buf.getvalue()
        except RuntimeError as e:
            raise HTTPException(status_code=502, detail=f"No se pudo bajar la galería: {e}")
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)

        return StreamingResponse(iter([payload]), media_type="application/zip",
                                 headers={"Content-Disposition": "attachment; filename=fisherboy-galeria.zip"})

    # --- Datos de Instagram (instaloader): comentarios + seguidores/seguidos -----
    async def _ig_data(request: Request, url: str, fetch_fn, expect_kind: str, **fn_kw):
        role, _ = auth.identity_from_request(request)
        if role is None:
            raise HTTPException(status_code=401, detail="Necesitás iniciar sesión.")
        if role != "dios":   # usa la sesión personal de IG → solo dios
            raise HTTPException(status_code=403, detail="Los datos de Instagram son solo para el rol dios.")
        _download_enabled()
        from .net import instagram
        if not instagram.instaloader_available():
            raise HTTPException(status_code=503, detail="instaloader no está instalado en el servidor.")
        if not settings.ig_sessionid:
            raise HTTPException(status_code=503,
                                detail="Falta IG_SESSIONID (el cookie de sesión de Instagram) en la config.")
        if instagram.url_kind(url) != expect_kind:
            raise HTTPException(status_code=400,
                                detail=f"La URL no es un {'post' if expect_kind == 'post' else 'perfil'} de Instagram.")
        client_ip = request.client.host if request.client else "?"
        if not ratelimit.allow(_queue()._r, f"ig:{client_ip}", limit=settings.max_jobs_per_min):
            raise HTTPException(status_code=429, detail="Demasiados pedidos; probá en un minuto.")

        from starlette.concurrency import run_in_threadpool
        try:
            items = await run_in_threadpool(fetch_fn, url, settings.ig_sessionid,
                                            max_items=settings.ig_max_items, **fn_kw)
        except RuntimeError as e:
            raise HTTPException(status_code=502, detail=str(e))
        except Exception as e:  # noqa: BLE001 — instaloader lanza tipos varios
            raise HTTPException(status_code=502,
                                detail=f"Instagram falló: {str(e).splitlines()[0][:160] if str(e) else type(e).__name__}")
        return JSONResponse({"count": len(items), "items": items})

    @app.get("/api/instagram/comments")
    async def ig_comments(request: Request, url: str):
        from .net import instagram
        return await _ig_data(request, url, instagram.get_comments, "post")

    @app.get("/api/instagram/follows")
    async def ig_follows(request: Request, url: str, which: str = "followers"):
        from .net import instagram
        which = "followees" if which == "followees" else "followers"
        return await _ig_data(request, url, instagram.get_follows, "profile", which=which)

    @app.post("/api/comments")
    async def comments_ep(request: Request):
        """Comentarios de Reddit/YouTube (confiable) o X/TikTok (experimental, puede fallar).

        Body JSON {url, cookies?}. Las cookies que el usuario cargó en la UI ganan sobre el
        YT_COOKIES del servidor: se escriben a un cookiefile temporal Netscape (secreto efímero,
        se borra al terminar). Si la plataforma pide sesión y no alcanzan, devuelve needs_cookies.
        """
        role, _ = auth.identity_from_request(request)
        if role is None:
            raise HTTPException(status_code=401, detail="Necesitás iniciar sesión.")
        if not auth.caps_for(role).get("capture"):
            raise HTTPException(status_code=403, detail=f"Tu rol '{role}' no habilita traer comentarios.")
        _download_enabled()
        try:
            body = await request.json()
        except Exception:  # noqa: BLE001
            body = {}
        url = (body.get("url") or "").strip()
        raw_cookies = body.get("cookies") or ""
        req_proxy = (body.get("proxy") or "").strip()   # proxy de la UI (este job) > YT_PROXY del server
        if not url:
            raise HTTPException(status_code=400, detail="Falta la URL.")
        from .net import comments as cmod
        from .net import media
        from .security import cookies as cookmod
        plat = cmod.comment_platform(url)
        if not plat:
            raise HTTPException(status_code=400, detail="Plataforma sin soporte de comentarios.")
        if plat != "reddit" and not media.ytdlp_available():
            raise HTTPException(status_code=503, detail="yt-dlp no está instalado en el servidor.")
        client_ip = request.client.host if request.client else "?"
        if not ratelimit.allow(_queue()._r, f"cmt:{client_ip}", limit=settings.max_jobs_per_min):
            raise HTTPException(status_code=429, detail="Demasiados pedidos; probá en un minuto.")

        # Cookies de la UI (este job) > YT_COOKIES del server. Cookiefile temporal, se borra abajo.
        import os
        import tempfile
        from urllib.parse import urlsplit
        host = (urlsplit(url).hostname or "").lower()
        dom = ("." + (host[4:] if host.startswith("www.") else host)) if host else ".youtube.com"
        netscape = cookmod.to_netscape(raw_cookies, dom) if raw_cookies else ""
        tmp_cookiefile = ""
        if netscape:
            fd, tmp_cookiefile = tempfile.mkstemp(prefix="fb-cmt-", suffix=".txt")
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(netscape)
        cookiefile = tmp_cookiefile or settings.yt_cookies
        had_cookies = bool(tmp_cookiefile or settings.yt_cookies)
        proxy = req_proxy or settings.yt_proxy   # mismo criterio que la descarga de video

        from starlette.concurrency import run_in_threadpool
        try:
            items = await run_in_threadpool(
                cmod.get_comments, url, max_items=settings.ig_max_items,
                timeout_s=int(settings.fetch_timeout_s),
                proxy=proxy, cookiefile=cookiefile)
        except cmod.CommentsAuthRequired as e:
            # La plataforma pide sesión: el front muestra el modal de cookies (distinto si ya
            # había cookies cargadas → entonces están vencidas/inválidas).
            return JSONResponse(status_code=422, content={
                "needs_cookies": True, "had_cookies": had_cookies,
                "platform": plat, "detail": str(e)})
        except Exception as e:  # noqa: BLE001
            reason = str(e).splitlines()[0][:160] if str(e) else type(e).__name__
            raise HTTPException(status_code=502, detail=f"No se pudieron traer los comentarios: {reason}")
        finally:
            if tmp_cookiefile:
                try:
                    os.unlink(tmp_cookiefile)
                except OSError:
                    pass
        return JSONResponse({"count": len(items), "items": items, "platform": plat,
                             "experimental": plat in cmod.EXPERIMENTAL})

    @app.post("/api/cookies/from-browser")
    async def cookies_from_browser(request: Request):
        """Lee las cookies del navegador LOCAL (Chrome/Firefox/Edge/Brave) para un dominio y las
        devuelve en formato header (`k=v; k2=v2`) para cargarlas en la cajita de cookies.

        OJO: lee el navegador de la MÁQUINA DONDE CORRE el server. Solo sirve en standalone en
        tu propia máquina; en un server remoto no tiene tu navegador. Gateado a rol dios."""
        role, _ = auth.identity_from_request(request)
        if role != "dios":
            raise HTTPException(status_code=403, detail="Leer cookies del navegador es solo para el rol dios.")
        if settings.app_mode.value != "standalone":
            raise HTTPException(status_code=400,
                                detail="Solo en modo standalone (Fisherboy en tu máquina). En el server remoto, exportá un cookies.txt e importalo.")
        try:
            body = await request.json()
        except Exception:  # noqa: BLE001
            body = {}
        browser = (body.get("browser") or "chrome").strip().lower()
        domain = (body.get("domain") or "youtube.com").strip().lower()
        from .security import browser_cookies as bc
        if not bc.available():
            return {"ok": False, "reason": "El lector de cookies del navegador no está instalado en este server."}
        from starlette.concurrency import run_in_threadpool
        jar = await run_in_threadpool(bc.read_cookies, domain, browser)
        if not jar:
            return {"ok": False, "reason": f"No pude leer cookies de {browser} para {domain}. "
                    "Probá cerrar el navegador (el store puede estar bloqueado) o exportá un cookies.txt e importalo."}
        header = "; ".join(f"{k}={v}" for k, v in jar.items())
        return {"ok": True, "count": len(jar), "domain": domain, "browser": browser, "cookies": header}

    @app.get("/api/cloudflare/config")
    async def cloudflare_config_get(request: Request):
        """Estado del tier de browser en la nube (Cloudflare). No expone el token."""
        role, _ = auth.identity_from_request(request)
        if role != "dios":
            raise HTTPException(status_code=403, detail="Solo el rol dios configura el browser en la nube.")
        import json

        from .fetchers.cloudflare import REDIS_KEY
        cfg = {}
        try:
            raw = _queue()._r.get(REDIS_KEY)
            if raw:
                cfg = json.loads(raw)
        except Exception:  # noqa: BLE001
            cfg = {}
        return {"enabled": bool(cfg.get("enabled")), "account_id": cfg.get("account_id", ""),
                "has_token": bool(cfg.get("api_token")),
                "env_fallback": bool(settings.cf_account_id and settings.cf_api_token)}

    @app.post("/api/cloudflare/config")
    async def cloudflare_config_set(request: Request):
        """Guarda la config (account_id + token + enabled) en Redis. El token es write-only:
        si llega vacío, se conserva el ya guardado (para togglear sin reescribirlo)."""
        role, _ = auth.identity_from_request(request)
        if role != "dios":
            raise HTTPException(status_code=403, detail="Solo el rol dios configura el browser en la nube.")
        import json

        from .fetchers.cloudflare import REDIS_KEY
        try:
            body = await request.json()
        except Exception:  # noqa: BLE001
            body = {}
        r = _queue()._r
        prev = {}
        try:
            raw = r.get(REDIS_KEY)
            if raw:
                prev = json.loads(raw)
        except Exception:  # noqa: BLE001
            prev = {}
        token = (body.get("api_token") or "").strip() or prev.get("api_token", "")
        cfg = {"enabled": bool(body.get("enabled")),
               "account_id": (body.get("account_id") or "").strip(), "api_token": token}
        try:
            r.set(REDIS_KEY, json.dumps(cfg))
        except Exception as e:  # noqa: BLE001
            raise HTTPException(status_code=503, detail=f"No se pudo guardar (Redis): {e}")
        return {"ok": True, "enabled": cfg["enabled"], "account_id": cfg["account_id"], "has_token": bool(token)}

    @app.post("/api/cloudflare/test")
    async def cloudflare_test(request: Request):
        """Renderiza una URL FIJA con el browser de Cloudflare → {ok, ms, status, title}. Usa las
        creds del body si vienen, si no las guardadas/entorno. Destino fijo (no es SSRF)."""
        role, _ = auth.identity_from_request(request)
        if role != "dios":
            raise HTTPException(status_code=403, detail="Solo el rol dios prueba el browser en la nube.")
        client_ip = request.client.host if request.client else "?"
        if not ratelimit.allow(_queue()._r, f"cftest:{client_ip}", limit=settings.max_jobs_per_min):
            raise HTTPException(status_code=429, detail="Demasiadas pruebas; probá en un minuto.")
        import json
        import time as _time

        from starlette.concurrency import run_in_threadpool

        from .fetchers.base import FetchContext
        from .fetchers.cloudflare import REDIS_KEY, CloudflareBrowserFetcher
        try:
            body = await request.json()
        except Exception:  # noqa: BLE001
            body = {}
        acct = (body.get("account_id") or "").strip()
        tok = (body.get("api_token") or "").strip()
        if not (acct and tok):   # sin creds en el body → las guardadas o el entorno
            cfg = {}
            try:
                raw = _queue()._r.get(REDIS_KEY)
                if raw:
                    cfg = json.loads(raw)
            except Exception:  # noqa: BLE001
                cfg = {}
            acct = acct or cfg.get("account_id") or settings.cf_account_id
            tok = tok or cfg.get("api_token") or settings.cf_api_token
        if not (acct and tok):
            return {"ok": False, "error": "Falta el Account ID o el API Token."}
        fetcher = CloudflareBrowserFetcher(acct, tok)
        t0 = _time.monotonic()
        try:
            res = await run_in_threadpool(fetcher.fetch, "https://example.com/", FetchContext(timeout_s=20.0))
            return {"ok": True, "ms": int((_time.monotonic() - t0) * 1000),
                    "status": res.status_code, "title": res.meta.get("cf_title", ""), "bytes": len(res.content)}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "ms": int((_time.monotonic() - t0) * 1000),
                    "error": str(e).splitlines()[0][:200]}

    @app.get("/metrics", include_in_schema=False)
    async def metrics(request: Request):
        # Si hay auth configurada, /metrics también la exige (no exponer telemetría abierta).
        if auth.auth_enabled() and auth.role_from_request(request) is None:
            raise HTTPException(status_code=401, detail="Necesitás iniciar sesión.")
        from .obs.metrics import get_metrics

        body, ctype = get_metrics().render()
        return Response(content=body, media_type=ctype)

    # UI solo en standalone (ADR-001): el núcleo REST/MCP queda en los dos modos.
    if settings.is_standalone:
        from .ui.router import build_ui_router

        app.include_router(build_ui_router(settings.escriba_web_url, auth_mode=settings.auth_mode))

    return app


# Cartel de arranque (versión + qué cambia): lo PRIMERO que escribe el proceso de la API en los
# registros del contenedor (EasyPanel), antes de los avisos y logs de create_app. Nunca tira.
novedades.imprimir_cartel("api")
app = create_app()
