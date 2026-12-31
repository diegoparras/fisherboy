"""El Sobre y los enums. Contrato compartido: todo el sistema lo importa.

Es la única estructura que viaja entre capas (REST → cola → worker → callback) y
entre servicios. Si algo cambia acá, cambia en todos lados; por eso vive solo y
sin dependencias de las demás capas. Ver FISHERBOY-build.md §3 y ADR-001.
"""
from __future__ import annotations

from datetime import UTC, datetime
from enum import Enum, IntEnum

from pydantic import BaseModel, Field, HttpUrl


def _now() -> datetime:
    return datetime.now(UTC)


class PrivacyMode(str, Enum):
    """Modo de privacidad a nivel de job. Acotado por el rol. Ver ADR-002."""

    REVERSIBLE = "reversible"
    OPACO = "opaco"
    DIRECTO = "directo"


class Rol(str, Enum):
    """Rol del solicitante. Decide qué modos de privacidad habilita. Ver privacy_matrix.yaml."""

    DIOS = "dios"
    ANGEL = "angel"
    HUMANO = "humano"


class FetchTier(IntEnum):
    """Escalón de fetch por costo. v1 solo usa ESTATICO; el resto entra por fases."""

    ESTATICO = 0
    TLS = 1
    STEALTH = 2
    BROWSER = 3


class OutputFormat(str, Enum):
    MARKDOWN = "markdown"
    JSON = "json"
    LLMS_TXT = "llms_txt"


class JobStatus(str, Enum):
    PENDIENTE = "pendiente"
    EN_PROCESO = "en_proceso"
    OK = "ok"
    ERROR = "error"


class JobRequest(BaseModel):
    """Lo que entra por POST /api/jobs. Se valida antes de encolar."""

    url: HttpUrl
    rol: Rol | None = None  # en REST lo fija la sesión; opcional para bajar de rol (nunca subir)
    privacy_mode: PrivacyMode | None = None  # None → default de la matriz, validado contra el rol
    output_format: OutputFormat = OutputFormat.MARKDOWN
    extract_schema: dict | None = None
    crawl_depth: int = Field(default=0, ge=0, le=5)
    max_pages: int = Field(default=1, ge=1, le=200)   # tope duro adicional en config (crawl_max_pages)
    paginate: bool = False                # barrer el paginado de la URL (postback/links/?page=)
    archivada: bool = False               # leer la última copia de Internet Archive en vez del original
    crawl_scope: str = "domain"           # "domain" (todo el sitio) | "path" (solo la sección de la semilla)
    capture_api: bool = False             # capturar el JSON/XHR oculto en vez del HTML (ADR-010)
    social: bool = False                  # redes sociales: posts como registros (ADR-012)
    max_posts: int = Field(default=100, ge=1, le=2000)   # tope de publicaciones a extraer
    social_debug: bool = False            # guardar una muestra de lo que devolvio la red (depurar)
    tarantula: bool = False               # araña profunda: captura el API de CADA nodo (árbol de datos)
    tier_hint: FetchTier | None = None    # desde qué tier empezar; manda sobre lo recordado del sitio
    sin_js: bool = False                  # leer sin ejecutar JavaScript, tampoco en el navegador
    callback_url: HttpUrl | None = None
    # Overrides por job (panel Avanzado de la UI): para cuando nada más sirve.
    proxy: str | None = None              # el de este job: URL, guardado:<nombre> o proton:<país>
    captcha_api_url: str | None = None    # servicio resolvedor de CAPTCHA (estilo 2captcha)
    captcha_api_key: str | None = None
    cookies: str | None = None            # cookies de sesión "k=v; k2=v2" (gate por login/ubicación)
    cookies_browser: str | None = None    # leer cookies del navegador local (chrome/firefox/edge/brave) — sin extensión
    # Acciones de browser (ADR-011): operar la página antes de extraerla. Fuerzan tier 2+.
    actions: list[dict] | None = None     # [{"do":"click","sel":"#x"}, …] — ver fetchers/actions.py
    login: dict | None = None             # azúcar: {user_sel,user,pass_sel,password,submit_sel?}
    session: str | None = None            # nombre de sesión de browser a reusar/guardar (login persistente)


class LoteRequest(BaseModel):
    """Lo que entra por POST /api/lotes: una lista de direcciones y las opciones de un trabajo
    de una sola página, que valen para todas. Lo que sirve para rastrear o para redes está
    sólo para poder rechazarlo con un motivo claro."""

    urls: list[str]
    rol: Rol | None = None
    privacy_mode: PrivacyMode | None = None
    output_format: OutputFormat = OutputFormat.MARKDOWN
    extract_schema: dict | None = None
    capture_api: bool = False
    tier_hint: FetchTier | None = None
    sin_js: bool = False
    callback_url: HttpUrl | None = None
    proxy: str | None = None
    captcha_api_url: str | None = None
    captcha_api_key: str | None = None
    cookies: str | None = None
    cookies_browser: str | None = None
    actions: list[dict] | None = None
    login: dict | None = None
    session: str | None = None
    # No admitidos en un lote (400 si vienen prendidos):
    crawl_depth: int = 0
    paginate: bool = False
    social: bool = False
    tarantula: bool = False


class RevertRequest(BaseModel):
    """Pedido de rehidratación de contenido pseudonimizado. Ver ADR-005."""

    content: str
    mapping_ref: str
    rol: Rol | None = None  # lo fija la sesión en el gateway


class Sobre(BaseModel):
    """El job en vuelo y su resultado. Se serializa a Redis y al callback.

    `mapping_ref` queda reservado para el modo reversible (v2): es la referencia
    opaca a la tabla de mapeo cifrada que vive en Anonimal, nunca el mapeo en sí.
    """

    job_id: str
    source_url: HttpUrl
    privacy_mode: PrivacyMode
    rol: Rol
    output_format: OutputFormat = OutputFormat.MARKDOWN
    status: JobStatus = JobStatus.PENDIENTE
    tier_usado: FetchTier | None = None
    content_md: str | None = None
    content_json: dict | None = None
    mapping_ref: str | None = None
    anonimizado: bool = False
    error: str | None = None
    created_at: datetime = Field(default_factory=_now)
    fetched_at: datetime | None = None
    meta: dict = Field(default_factory=dict)

    def public_dump(self, mode: str = "json") -> dict:
        """model_dump sin los secretos por-job ni metadata interna de control.

        El sobre se persiste, se devuelve por GET /api/jobs y se POSTea al callback;
        los secretos del panel Avanzado (proxy con credenciales, API key de CAPTCHA,
        cookies de sesión) NUNCA deben salir por esos canales. Ver auditoría 2026-06.
        """
        data = self.model_dump(mode=mode)
        meta = data.get("meta")
        if isinstance(meta, dict):
            for k in _SENSITIVE_META:
                meta.pop(k, None)
        return data


# Claves de meta que jamás se serializan hacia afuera (secretos por-job + control interno).
# `actions`/`login` entran acá porque pueden llevar la contraseña de un login: sin esto,
# saldrían por GET /api/jobs y por el callback. El log de lo que pasó SÍ sale, pero por
# `actions_log`, que el motor genera ya redactado (ver fetchers/actions.py::redact).
_SENSITIVE_META = frozenset({
    "proxy", "captcha_api_url", "captcha_api_key", "cookies", "cookies_browser",
    "callback_url", "owner_jti", "dueno", "actions", "login", "artifacts",
    # De un programado: la huella de esta corrida y la de la anterior. No dicen nada del
    # contenido, pero son control interno y pesan: no salen por la API ni por el webhook.
    "programado", "huella",
})
