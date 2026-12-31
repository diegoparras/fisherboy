"""Servidor MCP de Fisherboy. Disponible en los dos modos (ADR-001).

Expone el mismo pipeline que el REST como herramientas MCP, para que n8n, Claude
Code o Escriba encolen y consulten jobs sin hablar HTTP a mano. Comparte cola y
política con el gateway: la validación de rol×modo y SSRF es idéntica.

Correr: `python -m app.mcp_server` (requiere fastmcp instalado).
"""
from __future__ import annotations

import os
import uuid

from .config import get_settings
from .logging import get_logger, setup_logging
from .models import JobRequest, JobStatus, Sobre
from .privacy_policy import PolicyDenied, get_policy
from .queue import get_queue
from .security import auth
from .security.ssrf import SSRFError, validate_callback_url
from .vpn import cliente as vpn

log = get_logger("fisherboy.mcp")


def _mcp_role() -> str:
    """Rol fijo del servidor MCP. NO se confía en el `rol` del caller (la auditoría
    2026-06 mostró que aceptarlo era escalada de privilegios). El operador fija el
    techo con MCP_ROLE (default 'humano'); el caller solo puede pedir un rol IGUAL o
    MENOR. El MCP corre típicamente por stdio/red interna, sin sesión por-usuario."""
    role = (os.getenv("MCP_ROLE", "humano") or "humano").strip().lower()
    return role if role in auth.ROLE_CAPS else "humano"


_RANK = {"humano": 0, "angel": 1, "dios": 2}


def build_server(*, queue=None, policy=None):
    """Arma el servidor MCP. `queue` y `policy` se pueden inyectar: el gateway le pasa los
    MISMOS que usa el REST cuando lo monta sobre HTTP, para que las dos puertas compartan
    cola y política en vez de abrir conexiones paralelas (y para poder testearlo)."""
    try:
        from fastmcp import FastMCP
    except ImportError as e:  # pragma: no cover
        raise SystemExit(
            "fastmcp no está instalado. Instalá con: pip install fastmcp"
        ) from e

    settings = get_settings()
    setup_logging(settings.log_level)
    policy = policy or get_policy(settings.privacy_matrix_path)
    queue = queue if queue is not None else get_queue(settings)

    mcp = FastMCP("fisherboy")

    @mcp.tool()
    def submit_job(
        url: str,
        rol: str | None = None,
        privacy_mode: str | None = None,
        output_format: str = "markdown",
        callback_url: str | None = None,
        tier_hint: int | None = None,
        sin_js: bool = False,
        crawl_depth: int = 0,
        max_pages: int = 1,
        paginate: bool = False,
        crawl_scope: str = "domain",
        capture_api: bool = False,
        tarantula: bool = False,
        extract_schema: dict | None = None,
        proxy: str | None = None,
        captcha_api_url: str | None = None,
        captcha_api_key: str | None = None,
        cookies: str | None = None,
        cookies_browser: str | None = None,
        archivada: bool = False,
    ) -> dict:
        """Encola un job de scraping. Devuelve job_id y status.

        Valida rol×modo y callback_url igual que el REST. Lanza ValueError si el
        rol no habilita el modo o el callback apunta a un destino prohibido.
        `tier_hint` (0-3) fuerza el tier de fetch mínimo. `sin_js=true` lee la página sin
        ejecutar JavaScript, tampoco en el navegador. `crawl_depth`/`max_pages`
        habilitan el crawl multipágina. `extract_schema` (con output_format='json')
        dispara la extracción estructurada por LLM. `archivada=true` lee la última copia
        de la página en Internet Archive, para cuando el original no está o no se puede leer.

        `rol` es OPCIONAL: sin él se usa el techo del servidor (MCP_ROLE). Pasarlo solo
        sirve para PEDIR MENOS; un rol mayor al techo se ignora.
        """
        # El rol se resuelve ANTES de armar el pedido: el techo (MCP_ROLE) es el default y el
        # caller solo puede bajarlo. Antes `rol` venía con default "humano", así que el techo
        # no se aplicaba nunca salvo que el caller lo pidiera — MCP_ROLE no servía de nada.
        ceiling = _mcp_role()
        pedido = (rol or "").strip().lower() or None
        effective = pedido if (pedido and _RANK.get(pedido, 9) <= _RANK[ceiling]) else ceiling
        req = JobRequest(
            url=url,
            rol=effective,
            privacy_mode=privacy_mode,
            output_format=output_format,
            callback_url=callback_url,
            tier_hint=tier_hint,
            sin_js=sin_js,
            crawl_depth=crawl_depth,
            max_pages=max_pages,
            paginate=paginate,
            crawl_scope=crawl_scope,
            capture_api=capture_api,
            tarantula=tarantula,
            extract_schema=extract_schema,
            proxy=proxy,
            captcha_api_url=captcha_api_url,
            captcha_api_key=captcha_api_key,
            cookies=cookies,
            cookies_browser=cookies_browser,
            archivada=archivada,
        )
        from .security import ratelimit
        if not ratelimit.allow(queue._r, "jobs:mcp", limit=settings.max_jobs_per_min):
            raise ValueError("Demasiados jobs; probá en un minuto.")
        try:
            from .models import Rol
            rol_enum = Rol(effective)
            mode = policy.resolve_mode(rol_enum, req.privacy_mode)
        except PolicyDenied as e:
            raise ValueError(str(e))
        # MISMO gating de capacidades que el REST (incluye veto de tarántula/cookies en sidekick).
        try:
            auth.enforce_job_caps(effective, req, is_sidekick=settings.is_sidekick)
        except auth.CapDenied as e:
            raise ValueError(str(e))
        from .api.admision import copia_no_admite, sin_js_no_admite
        motivo = (copia_no_admite(req) if req.archivada else None) or sin_js_no_admite(req)
        if motivo:
            raise ValueError(motivo)
        caps = auth.caps_for(effective)
        if req.callback_url is not None:
            try:
                validate_callback_url(
                    str(req.callback_url),
                    allowlist=settings.callback_allowlist,
                    allow_private=settings.allow_private_targets,
                )
            except SSRFError as e:
                raise ValueError(f"callback_url inválido: {e}")
        salida = None
        if req.proxy:
            try:
                salida = vpn.proxy_revisado(settings, req.proxy)
            except ValueError as e:         # SSRFError también lo es
                raise ValueError(f"proxy inválido: {e}")

        job_id = uuid.uuid4().hex
        sobre = Sobre(
            job_id=job_id,
            source_url=req.url,
            privacy_mode=mode,
            rol=rol_enum,
            output_format=req.output_format,
        )
        sobre.meta["max_tier"] = caps["max_tier"]   # cap del escalado automático por rol
        sobre.meta["dueno"] = ceiling               # lo que entra por MCP es del rol del servidor
        sobre.meta["origen"] = "mcp"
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
        if req.tarantula:
            sobre.meta["tarantula"] = True
        if req.extract_schema is not None:
            sobre.meta["extract_schema"] = req.extract_schema
        if salida:
            sobre.meta["proxy"] = salida
            if vpn.es_vpn(req.proxy):
                sobre.meta["proton"] = vpn.elegida(req.proxy)
        if req.captcha_api_url and req.captcha_api_key:
            sobre.meta["captcha_api_url"] = req.captcha_api_url
            sobre.meta["captcha_api_key"] = req.captcha_api_key
        if req.cookies:
            sobre.meta["cookies"] = req.cookies
        if req.cookies_browser:
            sobre.meta["cookies_browser"] = req.cookies_browser
        queue.enqueue(sobre)
        return {"job_id": job_id, "status": JobStatus.PENDIENTE.value}

    @mcp.tool()
    def get_job(job_id: str) -> dict:
        """Devuelve el sobre de un job (estado y resultado), o un error si no existe.
        Sin los secretos por-job (proxy/captcha/cookies): ver public_dump."""
        sobre = queue.get(job_id)
        # Lo que entra por MCP es del rol del servidor: ve lo de ese rol, igual que el REST
        # con el mismo token. Un trabajo de otro dueño no existe para quien llama.
        techo = _mcp_role()
        dueno = sobre.meta.get("dueno") if sobre is not None else None
        if sobre is None or (dueno and techo != "dios" and dueno != techo):
            return {"error": "job no encontrado", "job_id": job_id}
        return sobre.public_dump(mode="json")

    @mcp.tool()
    def revert(content: str, mapping_ref: str) -> dict:
        """Rehidrata contenido pseudonimizado (modo reversible). Un solo uso.

        El rol es el techo del servidor (MCP_ROLE), NO un parámetro del caller: aceptar
        un rol arbitrario permitía revertir mapeos de cualquiera (auditoría 2026-06)."""
        from .models import Rol
        from .privacy.reversible import build_reversible_anonymizer

        try:
            rev = build_reversible_anonymizer(settings, _anon_for_revert(), policy=policy, redis_client=queue._r)
            return {"content": rev.revert(content, mapping_ref, Rol(_mcp_role()))}
        except Exception as e:  # noqa: BLE001
            return {"error": str(e)}

    return mcp


def _anon_for_revert():
    from .config import get_settings
    from .privacy.anonimal_client import AnonimalClient

    s = get_settings()
    return AnonimalClient(s.anonimal_url, service_token=s.anonimal_token)


def build_http_app(*, queue=None, policy=None, path: str = "/"):
    """El mismo servidor, pero como app ASGI montable (transporte HTTP streamable).

    Es lo que permite publicarlo en https://<dominio>/mcp en vez de solo por stdio. OJO: la
    app que devuelve trae su PROPIO lifespan y sin engancharlo el gestor de sesiones de
    FastMCP nunca arranca y el endpoint queda colgado — el gateway lo conecta al suyo."""
    import inspect

    srv = build_server(queue=queue, policy=policy)
    extra = {}
    if "host_origin_protection" in inspect.signature(srv.http_app).parameters:
        # fastmcp >= 3.4 puede validar las cabeceras Host/Origin: es una defensa anti
        # DNS-rebinding pensada para servidores MCP que escuchan en localhost y podría
        # alcanzar un navegador. Acá el MCP vive detrás de tu proxy inverso con tu propio
        # dominio y de un token, así que activarla solo rompe el acceso legítimo (el Host
        # que llega es el del dominio, no loopback). Se fija EXPLÍCITO y no se deja en el
        # default de la librería para que un rebuild con otra versión no tumbe /mcp.
        extra["host_origin_protection"] = False
    return srv.http_app(path=path, **extra)


def run() -> None:
    build_server().run()


if __name__ == "__main__":
    run()
