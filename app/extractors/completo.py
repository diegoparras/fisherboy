"""El texto de una nota, tomado de la versión más completa que haya mandado el sitio.

Hay tres lugares donde buscarlo: la página como quedó, la página en su mejor instante (ver
`fetchers/instantes.py`) y el cuerpo que muchos diarios publican aparte, en los datos para
buscadores (`articleBody`). Se cambia sólo por uno bastante más largo.
"""
from __future__ import annotations

import html as _html
import json
import re
from collections.abc import Callable

from .text_main import ExtractError

_LD = re.compile(r"<script[^>]*application/ld\+json[^>]*>(.*?)</script>", re.I | re.S)
_ETIQUETA = re.compile(r"<[^>]+>")
_PARRAFO = re.compile(r"</p>|<br\s*/?>|\n+", re.I)


def _notas(dato):
    """Los objetos con `articleBody`, estén sueltos, en una lista o en un `@graph`."""
    if isinstance(dato, list):
        for x in dato:
            yield from _notas(x)
    elif isinstance(dato, dict):
        if isinstance(dato.get("articleBody"), str):
            yield dato
        yield from _notas(dato.get("@graph"))


def cuerpo_declarado(html: str) -> str:
    """La nota según los datos para buscadores, en markdown; "" si no está o si hay más de una
    (una portada: ninguna es la página)."""
    notas = []
    for bloque in _LD.findall(html or ""):
        try:
            notas += _notas(json.loads(bloque, strict=False))
        except (ValueError, RecursionError):
            continue
    if len({n["articleBody"] for n in notas}) != 1:
        return ""
    texto = _html.unescape(notas[0]["articleBody"])
    parrafos = [" ".join(_ETIQUETA.sub("", p).split()) for p in _PARRAFO.split(texto)]
    titulo = notas[0].get("headline")
    cabeza = [f"# {' '.join(_html.unescape(titulo).split())}"] if isinstance(titulo, str) and titulo else []
    return "\n\n".join(cabeza + [p for p in parrafos if p])


def _palabras(texto: str) -> int:
    return len(texto.split())


def texto_completo(html: str, url: str, extraer: Callable[[str, str], str],
                   mejor_instante: str | None = None) -> tuple[str, bool]:
    """(markdown, si se usó una versión más completa que la que quedó). ExtractError si no hay
    nada en ninguna."""
    error: ExtractError | None = None
    try:
        elegido = extraer(html, url)
    except ExtractError as e:
        elegido, error = "", e
    mejoro = False
    if mejor_instante:
        try:
            otro = extraer(mejor_instante, url)
        except ExtractError:
            otro = ""
        if _palabras(otro) > _palabras(elegido) * 1.2 + 60:
            elegido, mejoro = otro, True
    declarado = cuerpo_declarado(html) or cuerpo_declarado(mejor_instante or "")
    if _palabras(declarado) > _palabras(elegido) * 1.3 + 80:
        elegido, mejoro = declarado, True
    if not elegido and error is not None:
        raise error
    return elegido, mejoro
