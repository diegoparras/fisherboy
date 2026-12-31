"""La puerta de admisión: valida un pedido y arma su sobre, sin encolarlo.

La usan `POST /api/jobs` (un trabajo suelto), `POST /api/lotes` (una vez por dirección) y los
programados (cada vez que corren, con `armar_guardado`), así lo que se admite y lo que se
rechaza es lo mismo en todos los caminos.

Orden de validación (no negociable, ADR-004); el esquema ya lo validó Pydantic:
  2. rol × modo (la matriz de privacidad; 403 si el rol no habilita el modo)
  2b. capacidades del rol (403)
  3. `callback_url` y `proxy` contra destinos prohibidos (400)
  4. acciones de navegador bien escritas (400) y sesión guardada sólo con dueño (403)

Acá no se toca el almacén de trabajos ni la red: armar es validar y nada más.
"""
from __future__ import annotations

import uuid

from ..models import JobRequest, Rol, Sobre
from ..privacy_policy import PolicyDenied
from ..security import auth
from ..security.ssrf import SSRFError, validate_callback_url
from ..vpn import cliente as vpn


class Rechazo(Exception):
    """El pedido no se admite. `status` es el código HTTP y `detalle` lo que se le dice."""

    def __init__(self, status: int, detalle: str) -> None:
        super().__init__(detalle)
        self.status = status
        self.detalle = detalle


def copia_no_admite(req: JobRequest) -> str | None:
    """Por qué este pedido no se puede hacer sobre una copia archivada, o None si se puede."""
    if (req.crawl_depth or req.max_pages > 1 or req.paginate or req.social or req.tarantula
            or req.capture_api):
        return ("La copia archivada es de una sola página: no admite rastreo, paginado, redes "
                "ni captura de API.")
    if req.actions or req.login or req.session or req.cookies or req.cookies_browser:
        return ("La copia archivada se lee de Internet Archive: no lleva cookies, sesión ni "
                "acciones.")
    return None


def sin_js_no_admite(req: JobRequest) -> str | None:
    """Por qué este pedido no se puede leer sin JavaScript, o None si se puede."""
    if req.sin_js and (req.capture_api or req.social or req.tarantula or req.actions or req.login):
        return ("Sin JavaScript no hay captura de API, redes, tarántula, acciones ni login: "
                "necesitan que la página lo ejecute.")
    return None


def armar_sobre(settings, policy, req: JobRequest, *, role: str, dueno: str | None,
                owner_jti: str | None, origen: str) -> Sobre:
    """El sobre listo para encolar, o `Rechazo`. `role` es el rol efectivo (ya resuelto)."""
    rol_enum = Rol(role)
    caps = auth.caps_for(role)

    # 2. rol × modo de privacidad (matriz)
    try:
        mode = policy.resolve_mode(rol_enum, req.privacy_mode)
    except PolicyDenied as e:
        raise Rechazo(403, str(e)) from e

    # 2b. gating de capacidades (mismo helper que el MCP; incluye veto por sidekick)
    try:
        auth.enforce_job_caps(role, req, is_sidekick=settings.is_sidekick)
    except auth.CapDenied as e:
        raise Rechazo(403, str(e)) from e

    # 2c. la copia de un archivo es una página suelta y pública: no lleva sesión ni acciones
    if req.archivada:
        motivo = copia_no_admite(req)
        if motivo:
            raise Rechazo(400, motivo)

    motivo = sin_js_no_admite(req)
    if motivo:
        raise Rechazo(400, motivo)

    # 3. callback_url + proxy contra bloques SSRF
    if req.callback_url is not None:
        try:
            validate_callback_url(
                str(req.callback_url),
                allowlist=settings.callback_allowlist,
                allow_private=settings.allow_private_targets,
            )
        except SSRFError as e:
            raise Rechazo(400, f"callback_url inválido: {e}") from e
    proxy = None
    if req.proxy:
        try:
            proxy = vpn.proxy_revisado(settings, req.proxy)
        except ValueError as e:         # SSRFError también lo es
            raise Rechazo(400, f"proxy inválido: {e}") from e

    # 4. el sobre
    sobre = Sobre(
        job_id=uuid.uuid4().hex,
        source_url=req.url,
        privacy_mode=mode,
        rol=rol_enum,
        output_format=req.output_format,
    )
    sobre.meta["max_tier"] = caps["max_tier"]   # cap del escalado automático por rol
    sobre.meta["origen"] = origen
    if dueno:
        sobre.meta["dueno"] = dueno              # ownership en lectura (ver trabajos._es_suyo)
    if owner_jti:
        sobre.meta["owner_jti"] = owner_jti      # el login; lo que mira un worker anterior
    if req.callback_url is not None:
        sobre.meta["callback_url"] = str(req.callback_url)
    if req.tier_hint is not None:
        sobre.meta["tier_hint"] = int(req.tier_hint)
    if req.sin_js:
        sobre.meta["sin_js"] = True
    sobre.meta["crawl_depth"] = int(req.crawl_depth)
    sobre.meta["max_pages"] = min(int(req.max_pages), settings.crawl_max_pages)  # tope duro
    if req.paginate:
        sobre.meta["paginate"] = True
    if req.archivada:
        sobre.meta["archivada"] = True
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
    if proxy:
        sobre.meta["proxy"] = proxy
        if vpn.es_vpn(req.proxy):       # lo elegido no es secreto: se ve y se puede relanzar
            sobre.meta["proton"] = vpn.elegida(req.proxy)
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
            raise Rechazo(400, str(e)) from e
        if acts:
            sobre.meta["actions"] = acts
        if req.login:
            sobre.meta["login"] = req.login
    if req.session:
        if not dueno:      # visitante anónimo: sin dueño no hay «mis sesiones»
            raise Rechazo(403, "Para usar una sesión guardada necesitás iniciar sesión.")
        sobre.meta["session"] = str(req.session)[:64]
    return sobre


def armar_guardado(settings, policy, pedido: dict, *, role: str, dueno: str, webhook: str | None,
                   origen: str = "programado") -> Sobre:
    """El sobre de un pedido guardado (un programado), por la misma puerta que uno nuevo: lo
    que hoy no se admitiría tampoco corre, aunque se haya guardado cuando sí. `role` es el
    rol con el que se guardó; el webhook entra como `callback_url`, así se revisa cada vez.

    Lanza `Rechazo`, o `ValueError` si lo guardado ya no es un pedido válido."""
    datos = {k: v for k, v in pedido.items() if k not in ("rol", "callback_url")}
    req = JobRequest(**datos, callback_url=webhook or None)
    return armar_sobre(settings, policy, req, role=role, dueno=dueno, owner_jti=None, origen=origen)
