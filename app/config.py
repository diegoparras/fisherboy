"""Configuración: lee APP_MODE y el resto del entorno una sola vez.

El modo se resuelve en tiempo de arranque (ADR-001). El núcleo es idéntico en
los dos modos; `APP_MODE` solo decide si se monta el router de UI y a quién se
delega la conversión documental.
"""
from __future__ import annotations

import os
from enum import Enum
from functools import lru_cache
from pathlib import Path

from .security.ip import redes_de_confianza

# privacy_matrix.yaml vive en la raíz del repo, al lado del paquete `app/`. Esta
# ruta resuelve igual en local (repo) y en Docker (WORKDIR /app, paquete /app/app).
_DEFAULT_MATRIX = str(Path(__file__).resolve().parent.parent / "privacy_matrix.yaml")


class AppMode(str, Enum):
    SIDEKICK = "sidekick"
    STANDALONE = "standalone"


class Settings:
    """Snapshot del entorno. Inmutable de hecho: se lee una vez vía get_settings()."""

    def __init__(self, env: dict[str, str] | None = None) -> None:
        e = env if env is not None else os.environ

        raw_mode = (e.get("APP_MODE") or "sidekick").strip().lower()
        try:
            self.app_mode = AppMode(raw_mode)
        except ValueError:
            raise ValueError(
                f"APP_MODE inválido: {raw_mode!r}. Usá 'sidekick' o 'standalone'."
            )

        self.redis_url = e.get("REDIS_URL", "redis://fisherboy-redis:6379/0")
        self.anonimal_url = (e.get("ANONIMAL_URL", "") or "").rstrip("/")
        self.escriba_url = (e.get("ESCRIBA_URL", "") or "").rstrip("/")
        # Sitio PÚBLICO de Escriba (para el botón "Enviar a Escriba" de la UI). Distinto del
        # ESCRIBA_URL de arriba, que es la API interna que usa el backend para convertir docs.
        self.escriba_web_url = (e.get("ESCRIBA_WEB_URL", "") or "").strip()
        self.anonimal_token = e.get("ANONIMAL_TOKEN", "")  # ADR-003 (v2): auth de servicio
        self.escriba_token = e.get("ESCRIBA_TOKEN", "")    # auth de servicio hacia Escriba (pendiente)

        self.llm_api_base_url = e.get("LLM_API_BASE_URL", "")
        self.llm_api_key = e.get("LLM_API_KEY", "")
        self.llm_model = e.get("LLM_MODEL", "gpt-4o-mini")
        # `anthropic` usa la API de Anthropic (no hace falta LLM_API_BASE_URL). Vacío = el
        # formato de OpenAI contra LLM_API_BASE_URL, como siempre.
        self.llm_provider = (e.get("LLM_PROVIDER", "") or "").strip().lower()
        # Carpeta de datos que sobreviven a un redespliegue (montar un volumen ahí). Hoy guarda
        # el modelo de IA que se configura desde la pantalla. Sólo la escribe la API.
        self.data_dir = (e.get("DATA_DIR", "") or "").strip() or "/data"
        # Con ella se cifra la clave de IA guardada desde la pantalla. La API y el worker
        # tienen que tener la misma. Vacía = no se puede guardar una clave desde la pantalla.
        self.secret_key = e.get("SECRET_KEY", "") or ""
        self.database_url = e.get("DATABASE_URL", "")  # Postgres + pgvector (Capa 7)

        # Modo reversible (Capa 6): clave Fernet para cifrar la tabla de mapeo y TTL.
        self.reversible_key = e.get("REVERSIBLE_KEY", "")
        self.reversible_ttl_s = int(e.get("REVERSIBLE_TTL_S", str(24 * 3600)))

        # Crawling: respetar robots.txt al recorrer multipágina.
        self.respect_robots = (
            (e.get("RESPECT_ROBOTS", "1") or "1").strip().lower() in ("1", "true", "yes", "on")
        )

        # Embeddings / vector store (Capa 7, opcional). Necesita Postgres+pgvector + LLM.
        self.embeddings_enabled = (
            (e.get("EMBEDDINGS_ENABLED", "") or "").strip().lower() in ("1", "true", "yes", "on")
        )
        self.embedding_model = e.get("EMBEDDING_MODEL", "text-embedding-3-small")

        self.privacy_matrix_path = e.get("PRIVACY_MATRIX_PATH", _DEFAULT_MATRIX)

        # Límites de fetch (SSRF / costos). Ver ADR-004.
        self.fetch_timeout_s = float(e.get("FETCH_TIMEOUT_S", "20"))
        self.fetch_max_bytes = int(e.get("FETCH_MAX_BYTES", str(10 * 1024 * 1024)))
        self.fetch_max_redirects = int(e.get("FETCH_MAX_REDIRECTS", "5"))

        # Cliente HTTP hacia Anonimal/Escriba.
        self.anonimal_timeout_s = float(e.get("ANONIMAL_TIMEOUT_S", "180"))
        self.callback_timeout_s = float(e.get("CALLBACK_TIMEOUT_S", "15"))

        # --- Fetch escalonado: tiers, proxies, anti-captcha (Capa 3, ADR-006) ---
        # Tope de escalado: 0 estático, 1 TLS, 2 stealth, 3 browser. Aunque las libs
        # de tiers altos estén instaladas, no se sube más allá de este número.
        self.max_fetch_tier = int(e.get("MAX_FETCH_TIER", "3"))
        # Cache del tier ganador por dominio.
        self.tier_cache_ttl_s = int(e.get("TIER_CACHE_TTL_S", str(7 * 24 * 3600)))

        # Proxies: lista coma/salto-separada de URLs (scheme://user:pass@host:port).
        self.proxies_raw = e.get("PROXIES", "") or ""
        self.proxy_rotation = (e.get("PROXY_ROTATION", "round_robin") or "round_robin").strip().lower()
        self.proxy_cooldown_s = float(e.get("PROXY_COOLDOWN_S", "120"))
        self.proxy_attempts = int(e.get("PROXY_ATTEMPTS", "2"))

        # Salida por Proton VPN (app/vpn): dónde está el servicio y la clave que comparten. Con
        # las dos, un trabajo puede pedir `proton:AR`. Sólo las lee la API.
        self.vpn_url = (e.get("VPN_URL", "") or "").strip().rstrip("/")
        self.vpn_token = (e.get("VPN_TOKEN", "") or "").strip()

        # Anti-CAPTCHA: 'none' (solo escalar, prevención) | 'external' (solver por API).
        self.captcha_solver = (e.get("CAPTCHA_SOLVER", "none") or "none").strip().lower()
        self.captcha_solver_url = e.get("CAPTCHA_SOLVER_URL", "")
        self.captcha_solver_key = e.get("CAPTCHA_SOLVER_KEY", "")

        # Browser tiers (2/3): stealth. headless=False es menos detectable pero necesita
        # display (en server usar xvfb o dejar True). settle = espera tras cargar; scroll
        # dispara contenido lazy.
        self.browser_headless = (
            (e.get("BROWSER_HEADLESS", "1") or "1").strip().lower() in ("1", "true", "yes", "on")
        )
        self.browser_settle_s = float(e.get("BROWSER_SETTLE_S", "3.5"))
        self.browser_scroll = (
            (e.get("BROWSER_SCROLL", "1") or "1").strip().lower() in ("1", "true", "yes", "on")
        )
        # Vacío: cada tier se presenta con el suyo, que coincide con su TLS y su versión real
        # (ver app/net/identidad.py). Fijarlo sólo sirve si un sitio pide uno en particular.
        self.browser_user_agent = (e.get("BROWSER_USER_AGENT", "") or "").strip()
        self.browser_locale = e.get("BROWSER_LOCALE", "es-AR")
        # Sesión de agente (docs/AGENT.md): los únicos dominios a los que puede navegar. El
        # request puede ACOTAR esta lista, nunca ampliarla. Vacía = la sesión de agente se apaga.
        self.agent_allowed_domains = [
            d.strip().lower() for d in
            (e.get("AGENT_ALLOWED_DOMAINS", "") or "").split(",")
            if d.strip()
        ]
        # Acciones de browser (ADR-011): operar la página antes de extraerla.
        # TTL de las sesiones guardadas (cookies+localStorage de un login, en Redis).
        self.browser_session_ttl_s = int(e.get("BROWSER_SESSION_TTL_S", str(30 * 24 * 3600)))
        # Historial (app/historial.py): cuánto se guarda de lo scrapeado. Días que dura una
        # fila, filas por dueño, y el tamaño a partir del cual un resultado se anota sin su
        # contenido.
        self.historial_dias = int(e.get("HISTORIAL_DIAS", "30"))
        self.historial_max = int(e.get("HISTORIAL_MAX", "2000"))
        self.historial_max_mb = float(e.get("HISTORIAL_MAX_MB", "20"))
        # Lotes: cuántos trabajos de un mismo lote puede haber a la vez en la cola o
        # corriendo (así no tapa a quien pide una sola página), y cuántos lotes por hora
        # admite la API desde una misma dirección (0 = sin límite).
        self.lote_tanda = max(1, int(e.get("LOTE_TANDA", "3")))
        self.max_lotes_per_hour = int(e.get("MAX_LOTES_PER_HOUR", "20"))
        # Si el worker se cae con un trabajo de un lote en la mano, a los cuántos segundos de
        # haber salido de la cola se lo da por perdido para que entre el siguiente (0 = nunca).
        self.lote_corte_s = max(0, int(e.get("LOTE_CORTE_S", "1800")))
        # Programados: el mínimo entre dos corridas de uno, cada cuánto se mira cuáles
        # vencieron, y a los cuántos segundos se da por perdida una corrida que no vuelve.
        self.programado_min_minutos = max(1, int(e.get("PROGRAMADO_MIN_MINUTOS", "60")))
        self.programado_cada_s = max(1, int(e.get("PROGRAMADO_CADA_S", "30")))
        self.programado_corte_s = max(60, int(e.get("PROGRAMADO_CORTE_S", "7200")))
        # Recetas del agente: cuántas puede guardar cada dueño en su biblioteca.
        self.recetas_max = max(1, int(e.get("RECETAS_MAX", "200")))
        # Cuántos días vale el token de la extensión de Chrome (después hay que vincularla de
        # nuevo). Ver docs/EXTENSION.md.
        self.extension_token_dias = max(1, int(e.get("EXTENSION_TOKEN_DIAS", "90")))
        # Lo más que pesa una página que manda la extensión (el HTML, en MB).
        self.extension_max_mb = max(1, int(e.get("EXTENSION_MAX_MB", "8")))
        # La dirección pública de Fisherboy (https://fisherboy.ejemplo.com), la que se escribe en
        # el zip de la extensión. Vacía: la del pedido (respetando X-Forwarded-Proto/Host).
        self.public_url = (e.get("PUBLIC_URL", "") or "").strip().rstrip("/")
        # La acción `eval` corre JS ARBITRARIO en la página. Apagada por defecto a propósito:
        # un script puede pedirle cosas a la red interna desde el browser del server (un SSRF
        # que esquiva el chequeo de la URL). Encenderla es una decisión consciente, y aun
        # encendida queda solo para el rol dios.
        self.browser_allow_eval = (
            (e.get("BROWSER_ALLOW_EVAL", "0") or "0").strip().lower() in ("1", "true", "yes", "on")
        )

        # Allowlist de destinos de callback en producción. Vacío = solo bloqueo SSRF.
        # Coma-separada de hosts. Ver ADR-004 punto 3.
        raw_allow = (e.get("CALLBACK_ALLOWLIST", "") or "").strip()
        self.callback_allowlist = (
            [h.strip().lower() for h in raw_allow.split(",") if h.strip()] if raw_allow else []
        )

        # Permitir destinos privados (SOLO para tests/dev local). Nunca en prod.
        self.allow_private_targets = (
            (e.get("ALLOW_PRIVATE_TARGETS", "") or "").strip().lower() in ("1", "true", "yes", "on")
        )

        # Cookie de sesión: Secure por defecto (solo viaja por HTTPS). Para dev local
        # sobre http://127.0.0.1 poné COOKIE_SECURE=0 o el navegador no la mandará.
        self.cookie_secure = (
            (e.get("COOKIE_SECURE", "1") or "1").strip().lower() in ("1", "true", "yes", "on")
        )

        # --- Federación opcional con Lockatus (el hub de identidad de la suite) ---
        # Default 'local' = login propio por rol, sin cambios. En 'federado', /auth/login
        # delega en Lockatus (OIDC) y /auth/callback siembra la MISMA cookie fb_session
        # con el rol mapeado → el resto del gate por rol no cambia.
        self.auth_mode = (e.get("AUTH_MODE", "local") or "local").strip().lower()
        if self.auth_mode not in ("local", "federado"):
            self.auth_mode = "local"
        self.lockatus_issuer = (e.get("LOCKATUS_ISSUER", "") or "").rstrip("/")
        self.lockatus_client_id = e.get("LOCKATUS_CLIENT_ID", "fisherboy") or "fisherboy"
        self.lockatus_redirect_uri = (e.get("LOCKATUS_REDIRECT_URI", "") or "").strip()
        if self.auth_mode == "federado" and not (self.lockatus_issuer and self.lockatus_redirect_uri):
            raise ValueError(
                "AUTH_MODE=federado requiere LOCKATUS_ISSUER y LOCKATUS_REDIRECT_URI "
                "(y SECRET_KEY persistente para firmar la transacción OIDC)."
            )

        # Archivos y media (manifiesto de descargables). 'both' = ofrecer link directo
        # Y descarga vía Fisherboy (proxy); 'direct' = solo link directo; 'proxy' = solo
        # vía Fisherboy; 'off' = no harvestear archivos. La detección siempre corre salvo
        # 'off'; el modo solo cambia qué botones muestra la UI.
        self.file_download_mode = (
            (e.get("FILE_DOWNLOAD_MODE", "both") or "both").strip().lower()
        )
        if self.file_download_mode not in ("both", "direct", "proxy", "off"):
            self.file_download_mode = "both"
        # Tope de tamaño para la descarga vía Fisherboy (proxy stream). Protege RAM/ancho
        # de banda del worker. La descarga directa no pasa por acá (la hace el navegador).
        self.download_max_bytes = int(e.get("DOWNLOAD_MAX_BYTES", str(200 * 1024 * 1024)))
        # Descarga de video (yt-dlp): mp4 de YouTube/Vimeo/etc. Para sitios que bloquean
        # por IP, YT_PROXY enruta los pedidos y YT_COOKIES (ruta a un cookies.txt Netscape)
        # da una sesión logueada. Mismos nombres que Escriba para reusar config.
        self.yt_proxy = e.get("YT_PROXY", "") or ""
        self.yt_cookies = e.get("YT_COOKIES", "") or ""   # ruta a cookies.txt
        # PO Token provider (bgutil). YouTube exige un proof-of-origin token (SABR): sin él
        # devuelve la lista de formatos vacía y yt-dlp corta con "Requested format is not
        # available" — sobre todo para el audio (los DASH adaptativos son los primeros que
        # esconde). El provider es un sidecar HTTP que corre la VM de BotGuard y fabrica el
        # token; el plugin de yt-dlp lo consume solo. Vacío = sin provider (modo degradado).
        self.yt_pot_url = (e.get("YT_POT_URL", "http://fisherboy-bgutil:4416") or "").strip()
        # Tier de browser EN LA NUBE (Cloudflare Browser Rendering): opt-in. Si CF_ACCOUNT_ID y
        # CF_API_TOKEN están seteados, el router usa el browser de Cloudflare ANTES del Chromium
        # local (mismo tier 3, con fallback al local). Permite imágenes sin Chromium (~1 GB menos).
        self.cf_account_id = (e.get("CF_ACCOUNT_ID", "") or "").strip()
        self.cf_api_token = (e.get("CF_API_TOKEN", "") or "").strip()
        # Altura máxima del video (calidad). En Docker con ffmpeg sube hasta acá muxeando;
        # sin ffmpeg cae al mejor progresivo (un solo archivo), típicamente ≤360p.
        self.video_max_height = int(e.get("VIDEO_MAX_HEIGHT", "1080"))
        # Datos de Instagram (instaloader): comentarios de un post + seguidores/seguidos.
        # IG_SESSIONID = cookie de sesión de una cuenta logueada (sin él no hay datos).
        # IG_MAX_ITEMS = tope de items por pedido (protege la cuenta del rate-limit de IG).
        self.ig_sessionid = e.get("IG_SESSIONID", "") or ""
        self.ig_max_items = int(e.get("IG_MAX_ITEMS", "500"))

        # Límites anti-DoS (auditoría 2026-06).
        # Rate-limit de admisión de jobs (ventana fija por minuto, por IP). 0 = sin límite.
        self.max_jobs_per_min = int(e.get("MAX_JOBS_PER_MIN", "60"))
        # Rate-limit de intentos de login por IP (anti fuerza-bruta de claves de rol). 0 = sin límite.
        self.max_logins_per_min = int(e.get("MAX_LOGINS_PER_MIN", "10"))
        # Los proxies a los que se les cree `X-Forwarded-For` (para contar por persona y no por
        # proxy). Vacío = a ninguno. Ver security/ip.py.
        self.trusted_proxies = redes_de_confianza(e.get("TRUSTED_PROXIES", ""))
        # Tope DURO de páginas por job (crawl/paginado). Acota RAM/tiempo del worker.
        self.crawl_max_pages = int(e.get("CRAWL_MAX_PAGES", "100"))
        # Tope de bytes ACUMULADOS por job (además del cap por página). 0 = sin tope.
        self.job_max_total_bytes = int(e.get("JOB_MAX_TOTAL_BYTES", str(80 * 1024 * 1024)))
        # Salida JSON de una página larga: en cuántas partes (de 60.000 caracteres) la lee la IA
        # como mucho. Cada parte es una llamada al modelo.
        self.llm_max_partes = max(1, int(e.get("LLM_MAX_PARTES", "8")))

        self.log_level = (e.get("LOG_LEVEL", "INFO") or "INFO").upper()

    @property
    def is_standalone(self) -> bool:
        return self.app_mode is AppMode.STANDALONE

    @property
    def is_sidekick(self) -> bool:
        return self.app_mode is AppMode.SIDEKICK


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
