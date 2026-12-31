"""Copias públicas de una página: las que guardaron los archivos de la web.

Sirven cuando el original ya no está, cambió, no carga o pide suscripción. Hay dos:

- Internet Archive (Wayback Machine): se le puede preguntar si tiene una y de cuándo, y la
  copia se lee como cualquier página (`archivada` en el pedido).
- archive.today: no tiene cómo preguntarle y suele pedir un CAPTCHA, así que sólo se da el
  enlace para abrirlo en el navegador.

Al buscar, el archivo se entera de qué dirección se busca: se hace sólo cuando la persona lo
pide. La dirección va sin usuario, clave ni fragmento; nunca se le mandan cookies ni sesiones.
"""
from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from urllib.parse import quote, urlsplit, urlunsplit

from ..fetchers.base import FetchError, FetchResult

_CONSULTA = "https://archive.org/wayback/available?url="
_WAYBACK = "https://web.archive.org/web/"
_ARCHIVE_TODAY = "https://archive.ph/"
_SELLO = re.compile(r"^\d{14}$")
_DE_COPIA = re.compile(r"^https?://web\.archive\.org/web/(\d{4,14})(?:[a-z]{2}_)?/(.+)$", re.I | re.S)
_MURO = re.compile(r'"isAccessibleForFree"\s*:\s*"?false\b', re.I)


class SinCopia(FetchError):
    """El archivo no tiene ninguna copia de esa página."""


@dataclass(frozen=True)
class Copia:
    sello: str              # AAAAMMDDhhmmss, en UTC: así las nombra el archivo
    original: str

    @property
    def cuando(self) -> str | None:
        try:
            return datetime.strptime(self.sello, "%Y%m%d%H%M%S").replace(tzinfo=UTC).isoformat()
        except ValueError:
            return None

    @property
    def para_ver(self) -> str:
        return f"{_WAYBACK}{self.sello}/{self.original}"


def limpia(url: str) -> str:
    """La dirección como se le pasa a un archivo: sin usuario, clave ni fragmento."""
    p = urlsplit(url)
    return urlunsplit((p.scheme, p.netloc.rpartition("@")[2], p.path or "/", p.query, ""))


def enlaces(url: str) -> dict:
    """Dónde mirar en cada archivo, para abrir en el navegador."""
    u = limpia(url)
    return {"wayback": f"{_WAYBACK}*/{u}", "archive_today": f"{_ARCHIVE_TODAY}newest/{u}",
            "archive_today_vieja": f"{_ARCHIVE_TODAY}oldest/{u}"}


def ultima(url: str, traer: Callable[[str], FetchResult]) -> Copia | None:
    """La copia más nueva de Internet Archive, o None si no tiene. `FetchError` si no contestó
    (no saber no es lo mismo que no tener). `traer(url)` hace el pedido."""
    u = limpia(url)
    r = traer(_CONSULTA + quote(u, safe=""))
    try:
        d = json.loads(r.text)
        # Cuando está cargado contesta 200, sin copias y con un `error` adentro.
        if r.status_code != 200 or not isinstance(d, dict) or d.get("error"):
            raise ValueError
        c = (d.get("archived_snapshots") or {}).get("closest") or {}
    except (ValueError, AttributeError):
        raise FetchError("Internet Archive no contestó. Probá de nuevo en un rato.") from None
    sello = str(c.get("timestamp") or "")
    if not c.get("available") or not _SELLO.match(sello):
        return None
    return Copia(sello, u)


def leer(url: str, traer: Callable[[str], FetchResult]) -> tuple[FetchResult, Copia]:
    """La página como quedó en su última copia, tal cual la mandó el sitio ese día. El
    resultado lleva la dirección original, para que sus enlaces relativos sigan valiendo."""
    try:
        copia = ultima(url, traer)
    except FetchError:
        copia = None                # con «2» el archivo lleva solo a la más nueva
    u = limpia(url)
    # `id_`: la página original, sin la barra del archivo ni los enlaces cambiados.
    r = traer(f"{_WAYBACK}{copia.sello if copia else '2'}id_/{u}")
    if r.status_code == 404:
        raise SinCopia("Internet Archive no tiene una copia de esta página.")
    if r.status_code != 200:
        raise FetchError(f"Internet Archive no pudo dar la copia (HTTP {r.status_code}). "
                         "Probá de nuevo en un rato.")
    m = _DE_COPIA.match(r.url)
    if m is None:
        raise FetchError("Internet Archive respondió algo que no es una copia.")
    # Puede dar una de otro momento que la anunciada: vale la que dio.
    # (`replace` y no cambiarlo: el resultado puede estar en la caché del router)
    return replace(r, url=url), Copia(m.group(1), u)


def muro_de_pago(html: str) -> bool:
    """¿El sitio marca la página como sólo para suscriptores? Lo declaran ellos mismos, en los
    datos que publican para los buscadores (`isAccessibleForFree`)."""
    html = html or ""
    bajo, desde = html.lower(), 0
    while (i := bajo.find("application/ld+json", desde)) >= 0:
        fin = bajo.find("</script", i)
        if fin < 0:
            break
        if _MURO.search(html, i, fin):
            return True
        desde = fin
    return False
