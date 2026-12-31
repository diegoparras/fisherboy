"""Con qué nombre se presenta Fisherboy en cada tier (el User-Agent).

Un User-Agent escrito a mano envejece y, peor, contradice al resto del pedido: decir «Chrome
124» con el TLS y las cabeceras `sec-ch-ua` de otra versión es una señal de bot más fuerte que
no decir nada. Por eso, salvo que el operador fije `BROWSER_USER_AGENT`, cada tier dice lo que
es: curl_cffi manda el suyo, y un browser el de su versión real (sin la palabra «Headless»).
"""
from __future__ import annotations

import re
import sys
from functools import lru_cache

_FORMATO = ("Mozilla/5.0 ({sistema}) AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/{version}.0.0.0 Safari/537.36")
_WINDOWS = "Windows NT 10.0; Win64; x64"
_SISTEMAS = {"win32": _WINDOWS, "darwin": "Macintosh; Intel Mac OS X 10_15_7"}
_VERSION_DE_RESPALDO = "146"      # si curl_cffi no está para decir cuál es la de ahora


@lru_cache(maxsize=1)
def _version_actual() -> str:
    """La versión de Chrome que imita curl_cffi: se actualiza sola con la dependencia."""
    try:
        from curl_cffi.requests.impersonate import DEFAULT_CHROME
    except Exception:  # noqa: BLE001 — no está instalado, o cambió de lugar
        return _VERSION_DE_RESPALDO
    m = re.search(r"\d+", str(DEFAULT_CHROME))
    return m.group(0) if m else _VERSION_DE_RESPALDO


def ua_http() -> str:
    """Para los pedidos sin browser (tier 0, descargas)."""
    return _FORMATO.format(sistema=_WINDOWS, version=_version_actual())


def ua_del_browser(browser, configurado: str = "") -> str | None:
    """El User-Agent para un contexto de Playwright/patchright: el que fijó el operador o el de
    la versión real del browser. None si no se pudo saber: que use el suyo."""
    if configurado:
        return configurado
    mayor = str(getattr(browser, "version", "") or "").split(".")[0]
    if not mayor.isdigit():
        return None
    return _FORMATO.format(sistema=_SISTEMAS.get(sys.platform, "X11; Linux x86_64"), version=mayor)
