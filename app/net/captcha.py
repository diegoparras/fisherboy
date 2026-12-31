"""Detección de bloqueo y CAPTCHA, y hook de solver. "Prevención primero". Ver ADR-006.

La estrategia del build doc es prevenir antes que resolver: un tier stealth bien
hecho (TLS realista, browser indetectable) hace que el CAPTCHA nunca aparezca. Por
eso esto vive en dos partes:

1. DETECCIÓN — barata, corre en cada respuesta de cualquier tier. Si huele a desafío
   anti-bot, el fetcher levanta BlockedError/CaptchaError y el router ESCALA. Subir de
   tier suele bastar; el solver es el último recurso.
2. SOLVER — interfaz pluggable. `none` (default) no resuelve, solo escala. `external`
   delega a un servicio de resolución por API (2captcha-style) si se configura.

Que una página NOMBRE a un proveedor no quiere decir que esté bloqueada: medio internet
lleva un reCAPTCHA en el formulario de contacto, y Cloudflare le inyecta su script
(`challenge-platform`) a las páginas que entrega bien. Por eso hay dos clases de señal:

- FUERTES: sólo existen en la pantalla del desafío. Alcanzan solas.
- DÉBILES: el widget o el script del proveedor. Cuentan si además la respuesta es un
  bloqueo (403/429/503) o si la página no trae contenido propio (es sólo el desafío).
"""
from __future__ import annotations

import re

# Sólo aparecen en la pantalla del desafío, nunca en una página entregada.
_FUERTES: list[tuple[str, re.Pattern]] = [
    ("cloudflare", re.compile(
        r"<title>\s*(?:just a moment|un momento|attention required! \| cloudflare)"
        r"|window\._cf_chl_opt|cf-chl-(?:widget|bypass|opt)|id=[\"']challenge-(?:form|running|error-text)"
        r"|/cdn-cgi/challenge-platform/[^\"' ]*/orchestrate/", re.I)),
    ("datadome", re.compile(r"(?:geo|interstitial)\.captcha-delivery\.com", re.I)),
    ("perimeterx", re.compile(r"id=[\"']px-captcha|/captcha/captcha\.js\?a=c", re.I)),
]

# El widget o el script del proveedor: también están en páginas que se entregaron bien.
_DEBILES: list[tuple[str, re.Pattern]] = [
    ("cloudflare", re.compile(r"cf-chl|challenge-platform|/cdn-cgi/challenge|just a moment\.\.\.", re.I)),
    ("recaptcha", re.compile(r"g-recaptcha|recaptcha/api\.js|grecaptcha", re.I)),
    ("hcaptcha", re.compile(r"\bh-captcha\b|hcaptcha\.com/captcha|js\.hcaptcha\.com", re.I)),
    ("datadome", re.compile(r"captcha-delivery\.com|datadome", re.I)),
    ("perimeterx", re.compile(r"px-captcha|_pxhd|human/challenge|perimeterx", re.I)),
    ("arkose", re.compile(r"funcaptcha|arkoselabs", re.I)),
]

# Headers que delatan un WAF/anti-bot aunque el body venga ofuscado. `cf-mitigated` sólo lo
# manda Cloudflare cuando frenó el pedido; los de DataDome y PerimeterX vienen también en las
# respuestas buenas, así que sólo le ponen nombre a un bloqueo que ya dice el status.
_HEADERS_DE_BLOQUEO = {"cf-mitigated": "cloudflare"}
_HEADERS_DE_PROVEEDOR = {"x-datadome": "datadome", "x-datadome-cid": "datadome",
                         "x-px-": "perimeterx"}

# Status que, salvo prueba en contrario, significan bloqueo anti-bot.
_BLOCK_STATUS = {403, 429}
_CHALLENGE_STATUS = {503}  # Cloudflare usa 503 para el "Just a moment".

_ESCANEO = 200_000      # topea el escaneo en páginas enormes
# Con menos texto visible que esto, una página que carga un widget es sólo el desafío
# («Verificá que sos humano», y nada más). Un artículo o un formulario de verdad lo pasan.
_TEXTO_PROPIO = 300

# Lo que hay adentro de estas no se lee en la página.
_MUDAS = frozenset({"script", "style", "noscript", "template", "svg", "title"})
# `[^<>]*` y no `[^>]*`: con miles de `<` sin cerrar, lo segundo tarda el cuadrado.
_ETIQUETA = re.compile(r"<!--|<(/?)([a-zA-Z][a-zA-Z0-9-]*)[^<>]*>")
_CAMPO = re.compile(r"<textarea\b|<input\b[^<>]*\btype=[\"']?(?:text|email|password|search|tel)\b", re.I)


def largo_visible(html: str, tope: int) -> int:
    """Cuántos caracteres de texto se leen en la página, contando hasta `tope` (corta ahí: en
    una página con contenido alcanza con mirar el principio). Aproximado y barato: es para
    decidir si HAY contenido, no para extraerlo."""
    html = html or ""
    largo = pos = 0
    muda = ""
    while largo < tope:
        m = _ETIQUETA.search(html, pos)
        if not muda:
            largo += len(" ".join(html[pos:m.start() if m else len(html)].split()))
        if m is None:
            break
        if m.group(2) is None:                      # comentario
            fin = html.find("-->", m.end())
            if fin < 0:                             # sin cerrar: el navegador ignora el resto
                break
            pos = fin + 3
            continue
        nombre, cierra = m.group(2).lower(), bool(m.group(1))
        if muda:
            if cierra and nombre == muda:
                muda = ""
        elif not cierra and nombre in _MUDAS and not m.group(0).endswith("/>"):
            muda = nombre
        pos = m.end()
    return min(largo, tope)


def _sin_contenido(html: str) -> bool:
    """¿La página no trae nada propio? Un formulario (el login de un sitio con reCAPTCHA) es
    contenido aunque tenga poco texto: un desafío no pide que escribas nada."""
    return largo_visible(html, _TEXTO_PROPIO) < _TEXTO_PROPIO and not _CAMPO.search(html or "")


def sin_texto(html: str) -> bool:
    """¿No hay nada para leer? Ni una palabra a la vista, ni un campo para escribir."""
    return largo_visible(html, 1) == 0 and not _CAMPO.search(html or "")


def _proveedor(patrones: list[tuple[str, re.Pattern]], hay: str) -> str | None:
    for vendor, pat in patrones:
        if pat.search(hay):
            return vendor
    return None


def detect_captcha(text: str, headers: dict | None = None, *, status_code: int = 200) -> str | None:
    """Devuelve el proveedor del CAPTCHA si el contenido ES un desafío, o None."""
    hay = (text or "")[:_ESCANEO]
    fuerte = _proveedor(_FUERTES, hay)
    if fuerte:
        # El título o el formulario del desafío, citados en una página larga, son contenido
        # (una nota sobre Cloudflare, por ejemplo): sólo manda si no hay mucho más que leer.
        tope = 4 * _TEXTO_PROPIO
        if status_code >= 400 or largo_visible(text, tope) < tope:
            return fuerte
        return None
    debil = _proveedor(_DEBILES, hay)
    if debil is None:
        return None
    if status_code in _BLOCK_STATUS or status_code in _CHALLENGE_STATUS:
        return debil
    if _sin_contenido(text) and not _es_cascara(text):
        return debil
    return None


def _header_block_signal(headers: dict | None, *, bloqueado: bool = False) -> str | None:
    if not headers:
        return None
    low = {str(k).lower(): str(v).lower() for k, v in headers.items()}
    for key, vendor in _HEADERS_DE_BLOQUEO.items():
        if low.get(key):
            return vendor
    if bloqueado:
        for key, vendor in _HEADERS_DE_PROVEEDOR.items():
            if any(h.startswith(key) for h in low):
                return vendor
    return None


# ---------------------------------------------------------------------------
# Páginas que sin JavaScript no traen nada
# ---------------------------------------------------------------------------
# Con más texto que esto la página ya trae contenido aunque arme el resto con JS.
_TEXTO_DE_CASCARA = 200
_PIDE_JS = re.compile(
    r"(?:enable|activate|turn on|requires?|need)\b[^.<]{0,40}\bjava\s?script"
    r"|java\s?script\b[^.<]{0,40}\b(?:is (?:disabled|required)|to run this app|enabled)"
    r"|(?:habilit|activ|necesit)\w*\b[^.<]{0,40}\bjava\s?script"
    r"|java\s?script\b[^.<]{0,40}\b(?:desactivado|deshabilitado|habilitado|activado)", re.I)
# El contenedor donde el framework monta la página.
_RAIZ = re.compile(
    r"<(?:div|main|section)\b[^<>]*\bid=[\"']?(?:root|app|__next|__nuxt|app-root|react-root|"
    r"___gatsby|svelte|main-app)[\"'\s>]|<app-root\b", re.I)
_SCRIPT = re.compile(r"<script\b", re.I)


def _es_cascara(text: str) -> bool:
    """¿Tiene la forma de una página que se arma entera con JS?"""
    if not _SCRIPT.search(text or ""):
        return False
    return bool(_RAIZ.search(text) or _PIDE_JS.search(text))


def necesita_js(text: str, content_type: str = "") -> bool:
    """¿Vino la cáscara y no el contenido? Pasa con las páginas que se arman en el navegador:
    un 200 con un `<div id="root">` vacío, o «necesitás JavaScript». Es conservador: pide que
    casi no haya texto Y una señal de que el contenido lo pone el JS."""
    if content_type and "html" not in content_type.lower():
        return False
    if "<" not in (text or ""):
        return False
    if largo_visible(text, _TEXTO_DE_CASCARA) >= _TEXTO_DE_CASCARA:
        return False
    return _es_cascara(text)


def classify(
    status_code: int,
    headers: dict | None,
    text: str,
    *,
    min_content_len: int = 0,
) -> tuple[str, str]:
    """Clasifica una respuesta. Devuelve (clase, señal).

    clase ∈ {"ok", "captcha", "blocked"}:
      - "captcha"  → desafío detectado; señal = proveedor.
      - "blocked"  → bloqueo anti-bot sin captcha explícito; señal = motivo.
      - "ok"       → seguir normal.
    """
    vendor = detect_captcha(text, headers, status_code=status_code)
    if vendor:
        return "captcha", vendor

    bloqueado = status_code in _BLOCK_STATUS or status_code in _CHALLENGE_STATUS
    hdr = _header_block_signal(headers, bloqueado=bloqueado)
    if hdr:
        return "blocked", f"waf:{hdr}"

    if bloqueado:
        return "blocked", f"status:{status_code}"

    # Soft block: 200 pero cuerpo sospechosamente vacío para una página real.
    if status_code == 200 and min_content_len and len(text.strip()) < min_content_len:
        return "blocked", "empty_body"

    return "ok", ""


# ---------------------------------------------------------------------------
# Solver pluggable. Prevención primero: el default no resuelve, solo deja escalar.
# ---------------------------------------------------------------------------
class CaptchaSolver:
    """Interfaz de solver. Un tier con browser le pasa el desafío detectado."""

    name = "base"

    def can_solve(self, vendor: str) -> bool:
        return False

    def solve(self, *, vendor: str, url: str, sitekey: str | None = None) -> str | None:
        """Devuelve el token de la solución, o None si no puede. No levanta."""
        return None


class NoopSolver(CaptchaSolver):
    """No resuelve nada. La defensa es escalar de tier (prevención)."""

    name = "none"


class ExternalSolver(CaptchaSolver):
    """Delega a un servicio externo de resolución por API (estilo 2captcha).

    Hook: se activa con CAPTCHA_SOLVER=external + URL/API key. La integración fina
    (formato del request por proveedor) se completa al sumar un tier con browser que
    extraiga el sitekey; acá queda el cableado y el fail-safe.
    """

    name = "external"
    _SUPPORTED = frozenset({"recaptcha", "hcaptcha", "arkose"})

    def __init__(self, api_url: str, api_key: str, *, timeout_s: float = 120.0) -> None:
        self.api_url = api_url.rstrip("/")
        self.api_key = api_key
        self.timeout_s = timeout_s

    def can_solve(self, vendor: str) -> bool:
        return bool(self.api_url and self.api_key) and vendor in self._SUPPORTED

    def solve(self, *, vendor: str, url: str, sitekey: str | None = None) -> str | None:
        if not self.can_solve(vendor) or not sitekey:
            return None
        import httpx

        try:
            resp = httpx.post(
                f"{self.api_url}/solve",
                json={"vendor": vendor, "url": url, "sitekey": sitekey, "key": self.api_key},
                timeout=self.timeout_s,
            )
            if resp.is_success:
                return (resp.json() or {}).get("token")
        except httpx.HTTPError:
            return None
        return None


def build_solver(kind: str, *, api_url: str = "", api_key: str = "") -> CaptchaSolver:
    if (kind or "none").lower() == "external":
        return ExternalSolver(api_url, api_key)
    return NoopSolver()
