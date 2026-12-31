"""Otras versiones de una página que ella misma anuncia: la de imprimir y la AMP.

Suelen traer el texto entero, sin nada que lo arme ni lo tape. Se miran sólo las del mismo sitio:
lo que se pide ahí lleva las cookies y la salida del trabajo.
"""
from __future__ import annotations

import html as _html
import re
from urllib.parse import urldefrag, urljoin, urlsplit

from ..fetchers.base import mismo_sitio

_LINK = re.compile(r"<link\b[^<>]*>", re.I)
_ATRIBUTO = re.compile(r"([a-zA-Z-]+)\s*=\s*(?:\"([^\"]*)\"|'([^']*)'|([^\s\"'<>]+))")


def anunciadas(html: str, url: str) -> list[str]:
    """Las direcciones que la página declara en `<link>`: primero la de imprimir."""
    imprimir, amp = [], []
    for etiqueta in _LINK.findall(html or ""):
        at = {k.lower(): _html.unescape(a or b or c) for k, a, b, c in _ATRIBUTO.findall(etiqueta)}
        rel = at.get("rel", "").lower().split()
        if "alternate" in rel and re.fullmatch(r"\s*(only\s+)?print\s*", at.get("media", ""), re.I):
            destino = imprimir
        elif "amphtml" in rel:
            destino = amp
        else:
            continue
        try:
            otra = urldefrag(urljoin(url, at.get("href", "").strip())).url
            esquema = urlsplit(otra).scheme
        except ValueError:
            continue
        # De https no se baja a http: las cookies viajarían a la vista.
        if esquema not in ("https", urlsplit(url).scheme) or not mismo_sitio(otra, url):
            continue
        if otra != urldefrag(url).url and otra not in destino:
            destino.append(otra)
    return imprimir[:1] + [u for u in amp[:1] if u not in imprimir[:1]]
