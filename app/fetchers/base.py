"""Contrato común de fetch. Todos los tiers implementan `Fetcher`. Ver ADR-006.

El router escalona por costo: arranca en el tier más barato y sube solo cuando el
sitio bloquea. Para que el router sea ciego al tier, todos hablan el mismo idioma:
reciben una URL + `FetchContext` (proxy, timeouts, solver) y devuelven un
`FetchResult`, o levantan `BlockedError`/`CaptchaError` para pedir escalado.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable
from urllib.parse import urlsplit


class FetchError(Exception):
    """No se pudo traer la URL (red, status, tamaño, redirects). No escala por sí solo."""


class TierError(FetchError):
    """Este tier no pudo, pero otro puede: el sitio cortó la conexión (hay anti-bots que no
    contestan 403, directamente cortan), o el browser no levantó. Escalá."""


class SinTexto(TierError):
    """La página abrió, pero sin nada para leer."""


class BlockedError(FetchError):
    """El destino bloqueó este tier (403/429 anti-bot, WAF, contenido vacío). Escalá."""

    def __init__(self, message: str, *, signal: str = "") -> None:
        super().__init__(message)
        self.signal = signal


class CaptchaError(BlockedError):
    """Se detectó un desafío CAPTCHA. Escalá a un tier que pueda resolverlo/prevenirlo."""

    def __init__(self, message: str, *, vendor: str = "") -> None:
        super().__init__(message, signal=f"captcha:{vendor}")
        self.vendor = vendor


# Qué pasó, dicho para una persona. Se mira en orden: el proxy antes que la conexión, porque
# un proxy caído también es «no se pudo conectar».
_MOTIVOS = tuple((re.compile(patron, re.IGNORECASE), texto) for patron, texto in (
    (r"ERR_(PROXY|TUNNEL|SOCKS)|ProxyError|resolve proxy", "no se pudo salir por el proxy"),
    (r"ERR_NAME_|DNSError|name or service not known|resolve host|getaddrinfo",
     "la dirección no existe o no se pudo encontrar"),
    (r"ERR_CERT_|CERTIFICATE_VERIFY|CertificateVerify", "el certificado del sitio no es válido"),
    (r"Executable doesn.t exist", "el navegador no está instalado en el servidor"),
    (r"TargetClosed|browser has been closed|crashed|BrowserType\.launch",
     "el navegador del servidor se cerró solo: puede faltarle memoria"),
    (r"ERR_(TIMED_OUT|CONNECTION_TIMED_OUT)|Timeout", "el sitio no contestó a tiempo"),
    (r"refused|ERR_ADDRESS_UNREACHABLE", "el sitio no acepta conexiones"),
    (r"ERR_(HTTP2|QUIC|CONNECTION_(RESET|CLOSED|ABORTED)|EMPTY_RESPONSE|SSL)|RemoteProtocolError|ReadError|"
     r"HTTPError|HTTP/?2|SSLError|reset by peer|not closed cleanly|empty reply",
     "el sitio cortó la conexión; muchos lo hacen con los accesos automáticos"),
))


def motivo(e: BaseException) -> str:
    """Por qué falló un pedido. El nombre de la excepción solo no alcanza: el de Playwright es
    «Error» para todo. El texto original no se muestra (trae la dirección, y a veces el proxy):
    se saca de ahí el código, o se lo reconoce."""
    nombre = type(e).__name__
    codigo = re.search(r"net::(ERR_\w+)", str(e))
    texto = codigo.group(1) if codigo else re.sub(r"\w+://\S+", "", f"{nombre} {e}")
    for patron, dicho in _MOTIVOS:
        if patron.search(texto):
            return f"{dicho} ({codigo.group(1) if codigo else nombre})"
    return codigo.group(1) if codigo else nombre


def mismo_sitio(url: str, origen: str) -> bool:
    """¿`url` es del sitio de `origen`? El mismo dominio, con o sin `www.`, o uno adentro del otro."""
    a = (urlsplit(url).hostname or "").lower()
    b = (urlsplit(origen).hostname or "").lower()
    b = b.removeprefix("www.")
    a = a.removeprefix("www.")
    return bool(a and b) and (
        a == b or a.endswith("." + b) or (b.count(".") > 1 and b.endswith("." + a)))


def cookies_para(url: str, origen: str, cookies: dict | None) -> dict:
    """Las cookies del trabajo, sólo si `url` es del mismo sitio que se pidió: una redirección a
    otro dominio no se lleva la sesión."""
    return dict(cookies) if cookies and mismo_sitio(url, origen) else {}


@dataclass
class FetchContext:
    """Todo lo que un fetcher necesita por intento, inyectado por el router."""

    timeout_s: float = 20.0
    max_bytes: int = 10 * 1024 * 1024
    max_redirects: int = 5
    allow_private: bool = False
    # Vacío = cada tier se presenta como lo que es (ver app/net/identidad.py).
    user_agent: str = (
        "Mozilla/5.0 (compatible; Fisherboy/1.0; +https://github.com/diegoparras/fisherboy)"
    )
    proxy: str | None = None          # URL del proxy para este intento (lo elige el pool)
    method: str = "GET"               # GET | POST (POST para postback ASP.NET / forms)
    data: dict | None = None          # cuerpo del POST (form-urlencoded)
    headers: dict = field(default_factory=dict)
    solver: object | None = None      # CaptchaSolver, inyectado en tiers con browser
    cookies: dict = field(default_factory=dict)  # sesión por dominio (SessionStore)
    # Stealth de los browser tiers (2/3).
    headless: bool = True
    settle_s: float = 3.5             # espera tras cargar (deja asentar el JS anti-bot)
    scroll: bool = True               # scrollea para disparar contenido lazy
    locale: str = "es-AR"
    extra: dict = field(default_factory=dict)
    # Acciones de browser (ADR-011): operar la página antes de extraerla — click, login,
    # scroll infinito, screenshot. Solo las corren los tiers con browser (2/3); los tiers
    # baratos las ignoran, y el router sube de tier solo si hay acciones que ejecutar.
    actions: list = field(default_factory=list)
    session_name: str = ""            # nombre de la sesión de browser a reusar/guardar
    session_owner: str = ""           # dueño (namespacea la sesión; lo pone el server)
    session_store: object | None = None  # BrowserSessionStore, inyectado por el router
    sin_js: bool = False              # el navegador abre la página con JavaScript apagado


@dataclass
class FetchResult:
    url: str            # URL final tras redirects
    status_code: int
    content: bytes
    text: str
    content_type: str
    tier: int | None = None           # tier que efectivamente trajo el contenido
    proxy_used: str | None = None
    headers: dict = field(default_factory=dict)
    meta: dict = field(default_factory=dict)


@runtime_checkable
class Fetcher(Protocol):
    """Un escalón de fetch. `tier` es su costo; `available()` dice si sus deps están."""

    tier: int
    name: str

    def available(self) -> bool:
        """True si las dependencias del tier están instaladas y se puede usar."""
        ...

    def fetch(self, url: str, ctx: FetchContext) -> FetchResult:
        """Trae la URL o levanta FetchError/BlockedError/CaptchaError."""
        ...
