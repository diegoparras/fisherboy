"""Rutas de sesión: login por clave, SSO federado y quién soy.

- `POST /api/login`     clave → rol; deja la cookie de sesión
- `POST /api/logout`    borra la cookie
- `GET  /auth/login`    (AUTH_MODE=federado) manda a loguearse al hub
- `GET  /auth/callback` (AUTH_MODE=federado) canjea el código y siembra la misma cookie
- `GET  /api/me`        rol, capacidades y qué ofrece este servidor
"""
from __future__ import annotations

import html
import time
from collections.abc import Callable

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel

from ..logging import get_logger
from ..models import Rol
from ..security import auth, ratelimit
from ..security.ip import ip_del_cliente
from .contexto import Contexto
from .programados import puede_programar

log = get_logger("fisherboy.api")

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


def registrar_login(app: FastAPI, ctx: Contexto, lk: Callable[[], object]) -> None:
    """`lk` devuelve el cliente OIDC hacia Lockatus; lo arma `create_app`, perezoso."""
    settings = ctx.settings
    _queue = ctx.queue
    _lk = lk

    # --- Auth (espejo de Escriba): login por rol, cookie + Bearer ---------------
    @app.post("/api/login")
    async def login(body: LoginRequest, request: Request):
        # Anti fuerza-bruta: rate-limit por IP sobre los intentos de login (falla
        # abierto si no hay Redis, igual que el resto). Cuenta TODOS los intentos,
        # válidos o no, para que un atacante no pueda sondear claves sin freno.
        client_ip = ip_del_cliente(request)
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
        # La persona viaja en la sesión: es la dueña de lo que guarde (auth.dueno_de), y así
        # lo sigue siendo cuando vuelva a entrar.
        sesion = auth.make_token(role, sub=claims.get("sub"),
                                 nombre=(claims.get("name") or claims.get("preferred_username")
                                         or claims.get("email")))
        resp = RedirectResponse("/", status_code=302)
        resp.delete_cookie(_OIDC_COOKIE, path="/")
        resp.set_cookie(auth.COOKIE_NAME, sesion, httponly=True,
                        secure=settings.cookie_secure, samesite="lax",
                        max_age=auth.SESSION_TTL, path="/")
        return resp


def registrar_me(app: FastAPI, ctx: Contexto) -> None:
    settings = ctx.settings
    _ajustes_ia = ctx.ajustes_ia

    def _programar(request: Request, role: str) -> int:
        """Cuántos programados admite quien pregunta. Si es alguien con nombre y su rol ya no
        programa, lo que tenía se pausa: corre con el rol con el que se guardó, y ya no
        podría entrar a frenarlo."""
        dueno = auth.dueno_de(request)
        if not puede_programar(dueno):
            return 0
        tope = int(auth.caps_for(role).get("programar") or 0)
        if tope <= 0 and ctx.programados.disponible() and ctx.programados.pausar_los_de(dueno):
            log.warning("programados pausados: el rol ya no programa", extra={"rol": role})
        return tope

    def _bajar_vinculos(request: Request, role: str) -> None:
        """Si la persona entra ahora con un rol más bajo, los navegadores que vinculó con uno
        más alto dejan de valer: la extensión no conserva permisos que ella ya no tiene."""
        dueno = auth.dueno_de(request)
        vs = ctx.vinculos
        if not dueno or dueno.startswith("s:") or vs is None or not vs.disponible():
            return
        try:
            if vs.bajar_rol(dueno, role):
                log.warning("vínculos de la extensión borrados: el rol bajó", extra={"rol": role})
        except Exception as e:  # noqa: BLE001 — que /api/me nunca se caiga por esto
            log.warning("no se pudieron revisar los vínculos", extra={"error": type(e).__name__})

    @app.get("/api/me")
    async def me(request: Request):
        role = auth.role_from_request(request)
        if role is None:
            raise HTTPException(status_code=401, detail="Necesitás iniciar sesión.")
        _bajar_vinculos(request, role)
        from ..net import gallery, instagram, media
        proxy_modes = settings.file_download_mode in ("both", "proxy")
        can_capture = bool(auth.caps_for(role).get("capture"))
        video_ok = proxy_modes and media.ytdlp_available() and can_capture
        gallery_ok = proxy_modes and gallery.gallerydl_available() and can_capture
        ig_ok = (proxy_modes and role == "dios" and instagram.instaloader_available()
                 and bool(settings.ig_sessionid))
        allowed_modes = sorted(m.value for m in app.state.policy.allowed_modes(Rol(role)))
        nombre = auth.nombre_de(request)      # sólo con el hub federado
        return {**({"nombre": nombre} if nombre else {}),
                "role": role, "caps": auth.caps_for(role), "auth_enabled": auth.auth_enabled(),
                "download_mode": settings.file_download_mode,
                "video_download": video_ok, "ffmpeg": media.ffmpeg_available(),
                "pot": media.pot_available(),   # PO Token provider: sin él YouTube esconde el audio
                "gallery_download": gallery_ok, "instagram_data": ig_ok,
                "comments_download": proxy_modes and can_capture,
                "ia": _ajustes_ia().vigente() is not None,      # hay un modelo de IA configurado
                # Lo que se guarda en disco: si falta, las sesiones viven sólo en Redis.
                "almacen": ctx.almacen.disponible(),
                # Tiene historial quien es dueño de algo (un visitante anónimo no). Que haya
                # dónde guardarlo se ve en `almacen`.
                "historial": (bool(auth.caps_for(role).get("historial"))
                              and not ctx.historial.apagado
                              and auth.dueno_de(request) is not None),
                # Cuántas direcciones admite un lote para este rol; 0 = no tiene lotes (un
                # visitante anónimo no es dueño de nada).
                "lotes": (int(auth.caps_for(role).get("lotes") or 0)
                          if auth.dueno_de(request) is not None else 0),
                # Cuántos programados admite este rol; 0 = no programa (tampoco quien no
                # puede volver a verlos: un visitante anónimo, una sesión sin persona).
                "programar": _programar(request, role),
                # Qué le falta al servidor para que haya programados: "clave" (SECRET_KEY),
                # "almacen" (un volumen de datos) o null.
                "programar_falta": ctx.programados.falta(),
                "sesiones_persistentes": ctx.sesiones_persistentes(),
                # El agente: si está prendido (AGENT_ALLOWED_DOMAINS) y si es «abierto» (`*`:
                # cada sesión tiene que decir sus dominios).
                "agente": bool(settings.agent_allowed_domains),
                "agente_abierto": settings.agent_allowed_domains == ["*"],
                "allowed_modes": allowed_modes, "default_mode": app.state.policy._default.value}
