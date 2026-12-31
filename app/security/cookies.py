"""Parser de cookies de sesión multi-formato.

El usuario pega/importa sus cookies para entrar a páginas tras login o ubicación
(igual que el flujo de YouTube en Escriba). Acepta los tres formatos que escupen las
herramientas comunes, así reusás la extensión que ya tenés ("Get cookies.txt LOCALLY"):

1. Netscape `cookies.txt`  — líneas TAB-separadas de 7 campos (export de la extensión).
2. JSON                    — array `[{"name","value",...}]` o dict `{name: value}`.
3. Header                  — `nombre=valor; otra=valor` (copiar del header Cookie).

Devuelve siempre un dict {name: value}. Nunca lanza.
"""
from __future__ import annotations

import ipaddress
import json
import re
import time
from urllib.parse import urlsplit


def parse_cookies(raw: str | None) -> dict[str, str]:
    if not raw:
        return {}
    raw = raw.strip()
    if not raw:
        return {}

    # 1) JSON (array de objetos o dict plano)
    if raw[0] in "[{":
        try:
            data = json.loads(raw)
        except ValueError:
            data = None
        if isinstance(data, list):
            jar = {}
            for c in data:
                if isinstance(c, dict) and c.get("name"):
                    jar[str(c["name"])] = str(c.get("value", ""))
            if jar:
                return jar
        elif isinstance(data, dict):
            if "cookies" in data and isinstance(data["cookies"], list):
                return parse_cookies(json.dumps(data["cookies"]))
            return {str(k): str(v) for k, v in data.items() if isinstance(v, (str, int, float))}

    # 2) Netscape cookies.txt (tabs / multilínea)
    if "\t" in raw or "\n" in raw:
        jar = {}
        for line in raw.splitlines():
            s = line.rstrip("\r")
            if not s.strip():
                continue
            if s.startswith("#HttpOnly_"):
                s = s[len("#HttpOnly_"):]
            elif s.startswith("#"):
                continue
            parts = s.split("\t")
            if len(parts) >= 7 and parts[5]:
                jar[parts[5]] = parts[6]
        if jar:
            return jar

    # 3) Header "k=v; k2=v2"
    jar = {}
    for part in raw.split(";"):
        if "=" in part:
            k, _, v = part.strip().partition("=")
            if k:
                jar[k] = v
    return jar


def to_netscape(raw: str | None, default_domain: str = ".youtube.com") -> str:
    """Convierte cookies (cualquiera de los 3 formatos) a texto Netscape cookies.txt, que es
    lo que come yt-dlp vía `cookiefile`. Si YA vienen en Netscape se respetan tal cual (así se
    conservan los dominios reales). Si vienen como header/JSON, se les asigna `default_domain`.
    Devuelve "" si no hay cookies. Nunca lanza.
    """
    if not raw or not raw.strip():
        return ""
    s = raw.strip()
    # ¿Ya es Netscape? (alguna línea no comentada con ≥7 campos TAB). Verbatim: conserva dominios.
    if "\t" in s and any(
        len(ln.split("\t")) >= 7 for ln in s.splitlines() if ln.strip() and not ln.startswith("#")
    ):
        head = "" if s.lstrip().startswith("#") else "# Netscape HTTP Cookie File\n"
        return head + s + ("" if s.endswith("\n") else "\n")
    jar = parse_cookies(s)
    if not jar:
        return ""
    dom = default_domain if default_domain.startswith(".") else "." + default_domain
    # incl_subdomains=TRUE, path=/, secure=TRUE, expira lejos (2038). 7 campos TAB.
    lines = ["# Netscape HTTP Cookie File"]
    lines += ["\t".join([dom, "TRUE", "/", "TRUE", "2147483647", name, value])
              for name, value in jar.items()]
    return "\n".join(lines) + "\n"


def storage_state_to_netscape(state: dict | None) -> str:
    """Convierte el `storage_state` de una sesión de browser al cookies.txt que come yt-dlp.

    Es el puente entre las dos mitades del sistema (ADR-013): te logueás UNA vez en el navegador
    del server y esa misma sesión sirve para bajar videos, sin exportar cookies a mano nunca más.

    A diferencia de `to_netscape`, acá cada cookie ya trae su dominio, path, expiración y flag
    secure reales — no hay que inventarles un dominio por defecto, así que el archivo resultante
    es fiel a lo que tiene el navegador. Nunca lanza: sin cookies devuelve "".
    """
    galletas = (state or {}).get("cookies") or []
    if not isinstance(galletas, list):
        return ""
    lineas = ["# Netscape HTTP Cookie File"]
    for c in galletas:
        if not isinstance(c, dict):
            continue
        nombre, valor = str(c.get("name") or ""), str(c.get("value") or "")
        dominio = str(c.get("domain") or "")
        if not nombre or not dominio:
            continue
        # Netscape: el primer campo TRUE/FALSE indica "vale para subdominios", que es
        # justamente lo que significa un dominio que arranca con punto.
        subdominios = "TRUE" if dominio.startswith(".") else "FALSE"
        path = str(c.get("path") or "/")
        seguro = "TRUE" if c.get("secure") else "FALSE"
        try:    # -1 (cookie de sesión) → 0, que en este formato significa "no expira sola"
            expira = int(float(c.get("expires", 0) or 0))
        except (TypeError, ValueError):
            expira = 0
        if expira < 0:
            expira = 0
        lineas.append("\t".join([dominio, subdominios, path, seguro, str(expira), nombre, valor]))
    return "\n".join(lineas) + "\n" if len(lineas) > 1 else ""


# --- cookies pegadas → una sesión guardada -----------------------------------------------------
COOKIES_MAX = 300
_RARO = re.compile(r"[\x00-\x1f\x7f;]")
_SAME_SITE = {"no_restriction": "None", "none": "None", "lax": "Lax", "strict": "Strict"}


def _es_del_sitio(dominio: str, host: str) -> bool:
    """¿Un pedido a `host` puede llevar una cookie de `dominio`, o es de un subdominio suyo?"""
    d, sitio = dominio.lstrip("."), host.removeprefix("www.")
    if d == host or d == sitio or d.endswith("." + sitio):
        return True
    return "." in d and host.endswith("." + d)


def _crudas(raw: str) -> list[dict]:
    """Las cookies del texto con todo lo que diga cada una. Mismos formatos que `parse_cookies`."""
    if raw[0] in "[{":
        try:
            data = json.loads(raw)
        except ValueError:
            data = None
        if isinstance(data, dict) and isinstance(data.get("cookies"), list):
            data = data["cookies"]
        if isinstance(data, list):
            return [c for c in data if isinstance(c, dict) and c.get("name")]
    filas = []
    for linea in raw.splitlines():
        solo_http = linea.startswith("#HttpOnly_")
        partes = linea.removeprefix("#HttpOnly_").rstrip("\r").split("\t")
        if len(partes) < 7 or not partes[5] or (partes[0].startswith("#") and not solo_http):
            continue
        filas.append({"domain": partes[0], "path": partes[2], "secure": partes[3].upper() == "TRUE",
                      "expires": partes[4], "name": partes[5], "value": partes[6],
                      "httpOnly": solo_http})
    return filas or [{"name": k, "value": v} for k, v in parse_cookies(raw).items()]


def _vence(c: dict) -> float:
    """Segundos, o -1 si dura lo que la sesión (0 y negativos, o si no lo dice)."""
    if c.get("session") is True:
        return -1
    for clave in ("expirationDate", "expires", "expiry"):
        try:
            v = float(c.get(clave))
        except (TypeError, ValueError):
            continue
        return v if v > 0 else -1
    return -1


def cookies_a_estado(raw: str | None, url: str) -> dict:
    """Las cookies que pegó una persona, como `storage_state` de Playwright, para guardarlas
    como sesión del sitio de `url`. ValueError, con un texto para la persona, si no hay nada
    que sirva.

    Un cookies.txt puede traer las de todo el navegador: se guardan sólo las de ese sitio. Las
    que no dicen de dónde son (`nombre=valor`) se toman como de ahí."""
    try:
        partes = urlsplit((url or "").strip())
        host = (partes.hostname or "").lower()
    except ValueError:
        partes, host = None, ""
    if not host or partes.scheme not in ("http", "https"):
        raise ValueError("Poné la dirección del sitio de esas cookies.")
    try:
        ipaddress.ip_address(host)
        propio = host
    except ValueError:
        propio = "." + host.removeprefix("www.") if "." in host else host
    crudas = _crudas(raw.strip()) if raw and raw.strip() else []
    if not crudas:
        raise ValueError("No hay ninguna cookie en ese texto. Sirven nombre=valor, un "
                         "cookies.txt o el JSON de una extensión.")
    out: list[dict] = []
    ajenas: set[str] = set()
    vencidas = 0
    for c in crudas:
        nombre, valor = str(c["name"]).strip(), str(c.get("value") or "")
        if not nombre or "=" in nombre or _RARO.search(nombre) or _RARO.search(valor):
            continue                    # el navegador la rechaza, y con ella la sesión entera
        dominio = str(c.get("domain") or "").strip().lower()
        if dominio.lstrip(".") and not _es_del_sitio(dominio, host):
            ajenas.add(dominio.lstrip("."))
            continue
        vence = _vence(c)
        if 0 < vence < time.time():
            vencidas += 1
            continue
        seguro = (c.get("secure") is True or nombre.startswith(("__Secure-", "__Host-"))
                  or ("secure" not in c and partes.scheme == "https"))
        same = _SAME_SITE.get(str(c.get("sameSite") or "").lower(), "Lax")
        sin_dominio = not dominio.lstrip(".")
        camino = c.get("path")
        out.append({
            "name": nombre, "value": valor,
            # `__Host-` no admite dominio: vale para ese servidor y nada más.
            "domain": host if sin_dominio and nombre.startswith("__Host-") else dominio or propio,
            "path": camino if isinstance(camino, str) and camino.startswith("/") else "/",
            "expires": vence, "httpOnly": c.get("httpOnly") is True, "secure": seguro,
            "sameSite": "Lax" if same == "None" and not seguro else same})
    if not out:
        if vencidas:
            raise ValueError("Esas cookies ya vencieron: exportalas de nuevo.")
        if ajenas:
            raise ValueError(f"Esas cookies son de {', '.join(sorted(ajenas)[:3])}, no de {host}.")
        raise ValueError("Ninguna de esas cookies se puede usar.")
    if len(out) > COOKIES_MAX:
        raise ValueError(f"Son más de {COOKIES_MAX} cookies de ese sitio: no se guardó nada.")
    return {"cookies": out, "origins": []}
