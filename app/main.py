"""Capa 0 — superficie REST de Fisherboy. Ver FISHERBOY-build §10.

Acá se arma la app: estado, servidor MCP, middlewares y el registro de las rutas. Las rutas
viven en `app/api/`, un módulo por área. El router de UI se monta solo si APP_MODE=standalone
(ADR-001). El REST queda disponible en los dos modos.
"""
from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import JSONResponse

from . import __version__, ajustes_api, ajustes_ia, novedades
from .almacen import Almacen
from .api import (
    agente,
    cloudflare,
    copias,
    descargas,
    extension,
    guardadas,
    historial,
    login_pantalla,
    lotes,
    programados,
    proxies,
    recetas,
    redes,
    sesion,
    sistema,
    trabajos,
    vpn,
)
from .api.admision import armar_guardado
from .api.contexto import Contexto
from .config import Settings, get_settings
from .disparador import Disparador
from .historial import Historial
from .logging import get_logger, setup_logging
from .lotes import Lotes
from .privacy_policy import PrivacyPolicy, get_policy
from .programados import Programados
from .proxies_guardados import ProxiesGuardados
from .queue import JobQueue, get_queue
from .recetas import Recetas
from .recolector import Recolector
from .security import auth
from .vinculos import Vinculos

log = get_logger("fisherboy.api")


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

    # Lo que sobrevive a un reinicio. El recolector también va antes de la app: su hilo
    # arranca y para con ella (sin almacén no arranca y no pasa nada).
    _almacen = Almacen(settings.data_dir)
    _historial = Historial(_almacen, settings.data_dir, dias=settings.historial_dias,
                           maximo=settings.historial_max, max_mb=settings.historial_max_mb)
    # Los programados viven en el almacén; el disparador pone en la cola los que vencieron,
    # por la misma puerta de admisión que un pedido nuevo, y el recolector anota cada corrida.
    _programados = Programados(_almacen, settings.secret_key,
                               min_minutos=settings.programado_min_minutos)
    _recolector = Recolector(_queue, _historial, _programados)
    # Los lotes viven en Redis; el hilo los va metiendo en la cola de a tandas.
    _lotes = Lotes(_queue, tanda=settings.lote_tanda, corte_s=settings.lote_corte_s)

    def _armar_programado(pedido: dict, rol: str, dueno: str, webhook: str | None):
        return armar_guardado(settings, _policy, pedido, role=rol, dueno=dueno, webhook=webhook)

    def _preparar_programado(sobre, dueno: str) -> None:
        # Lo mismo que hace POST /api/jobs antes de encolar: el worker sólo mira Redis.
        if sobre.meta.get("session"):
            ctx.login_store().conciliar(dueno, sobre.meta["session"])
        _ajustes_ia().asegurar_copia()

    _disparador = Disparador(_programados, _queue, _armar_programado, preparar=_preparar_programado,
                             cada_s=settings.programado_cada_s, corte_s=settings.programado_corte_s)

    @asynccontextmanager
    async def _vida(app_):
        if not _recolector.arrancar():
            # Sin hilo que purgue (historial apagado o sin almacén): una pasada al arrancar,
            # así apagarlo no deja lo ya guardado escondido en el disco.
            _historial.purgar()
        _lotes.arrancar()
        _disparador.arrancar()
        try:
            if _mcp is not None:
                async with _mcp.lifespan(app_):
                    yield
            else:
                yield
        finally:
            _recolector.detener()
            _lotes.detener()
            _disparador.detener()

    # La telemetría nativa de FastAPI (OpenTelemetry) va apagada: Fisherboy no exporta trazas
    # (las métricas salen por /metrics, con prometheus-client). Prendida, se activa sola según
    # qué versión de `opentelemetry-api` haya instalada, y una incompatible tumba cada pedido.
    # Un FastAPI anterior, que no la tiene, ignora el argumento.
    app = FastAPI(title="Fisherboy", version=__version__,
                  lifespan=_vida,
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

    def _redis_o_nada():
        try:
            return _queue()._r
        except Exception:  # noqa: BLE001
            return None

    ctx = Contexto(settings=settings, queue=_queue, ajustes_ia=_ajustes_ia,
                   almacen=_almacen, historial=_historial, recolector=_recolector,
                   lotes=_lotes, programados=_programados, disparador=_disparador,
                   recetas=Recetas(_almacen, maximo=settings.recetas_max),
                   proxies=ProxiesGuardados(_almacen, settings.secret_key),
                   vinculos=Vinculos(_almacen, settings.secret_key,
                                     dias=settings.extension_token_dias))
    app.state.ctx = ctx

    # El orden de registro es el de siempre y no se toca: es el orden en que se prueban las rutas
    # (define cuál gana si dos coinciden) y el orden en que salen en /docs y en el OpenAPI. Por
    # eso hay áreas que se registran en más de un tramo.
    sistema.registrar_salud(app, settings)
    sesion.registrar_login(app, ctx, _lk)
    ajustes_api.registrar(app, settings, _ajustes_ia, _redis_o_nada)
    sistema.registrar_novedades(app)
    sesion.registrar_me(app, ctx)
    trabajos.registrar(app, ctx, _reversible)
    historial.registrar(app, ctx)
    lotes.registrar(app, ctx)
    programados.registrar(app, ctx)
    descargas.registrar_archivos(app, ctx)
    login_pantalla.registrar(app, ctx)
    agente.registrar(app, ctx)
    recetas.registrar(app, ctx)
    proxies.registrar(app, ctx)
    vpn.registrar(app, ctx)
    copias.registrar(app, ctx)
    guardadas.registrar(app, ctx)
    login_pantalla.registrar_vnc(app, ctx)
    descargas.registrar_medios(app, ctx)
    redes.registrar(app, ctx)
    descargas.registrar_cookies(app, ctx)
    cloudflare.registrar(app, ctx)
    extension.registrar(app, ctx)
    sistema.registrar_metricas(app)

    # UI solo en standalone (ADR-001): el núcleo REST/MCP queda en los dos modos.
    if settings.is_standalone:
        from .ui.router import build_ui_router

        app.include_router(build_ui_router(settings.escriba_web_url, auth_mode=settings.auth_mode))

    return app


# Cartel de arranque (versión + qué cambia): lo PRIMERO que escribe el proceso de la API en los
# registros del contenedor (EasyPanel), antes de los avisos y logs de create_app. Nunca tira.
novedades.imprimir_cartel("api")
app = create_app()
