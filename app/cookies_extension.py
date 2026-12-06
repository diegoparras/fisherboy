"""Las cookies que manda la extensión (formato de `chrome.cookies`) pasadas al de Playwright,
que es como se guardan las sesiones de navegador.

Sólo pasan las del sitio que se presta: el mismo nombre, un dominio padre (`.ejemplo.com` para
`www.ejemplo.com`) o un subdominio. Una sola de otro lado y no pasa ninguna: puede ser una
extensión vieja, un error o alguien armando el pedido a mano, y en ninguno de los tres casos
se guarda a medias.
"""
from __future__ import annotations

import re

COOKIES_MAX = 300
_DOMINIO_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)*$")
_SAME_SITE = {"no_restriction": "None", "lax": "Lax", "strict": "Strict", "unspecified": "Lax"}


def dominio_valido(valor) -> str:
    """Un nombre de host (sin esquema, puerto ni barra), en minúsculas; si no, ValueError."""
    d = valor.strip().lower().rstrip(".") if isinstance(valor, str) else ""
    if not d or len(d) > 253 or not _DOMINIO_RE.fullmatch(d):
        raise ValueError("El dominio tiene que ser un nombre como www.ejemplo.com.")
    return d


def _es_del_sitio(dominio_cookie: str, sitio: str) -> bool:
    d = dominio_cookie.lstrip(".")
    if d == sitio or d.endswith("." + sitio):
        return True
    # Un dominio padre, pero no uno de una sola parte («.com»).
    return "." in d and sitio.endswith("." + d)


def de_chrome(cookies: list[dict], dominio: str) -> list[dict]:
    """Las cookies en el formato de Playwright. ValueError si alguna está mal o no es del sitio."""
    sitio = dominio_valido(dominio)
    out: list[dict] = []
    for c in cookies:
        if not isinstance(c, dict) or not isinstance(c.get("name"), str) or not c["name"]:
            raise ValueError("Una de las cookies está mal armada.")
        dom = c.get("domain")
        dom = dom.strip().lower() if isinstance(dom, str) else ""
        if not dom.lstrip(".") or not _es_del_sitio(dom, sitio):
            raise ValueError(f"La cookie «{c['name'][:40]}» es de {dom[:80] or 'ningún sitio'}, "
                             f"no de {sitio}: no se guardó nada.")
        vence = c.get("expirationDate")
        if c.get("session") or not isinstance(vence, int | float) or isinstance(vence, bool):
            vence = -1
        out.append({"name": c["name"], "value": str(c.get("value") or ""), "domain": dom,
                    "path": c.get("path") if isinstance(c.get("path"), str) else "/",
                    "expires": vence, "httpOnly": c.get("httpOnly") is True,
                    "secure": c.get("secure") is True,
                    "sameSite": _SAME_SITE.get(c.get("sameSite"), "Lax")})
    return out
