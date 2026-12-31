"""Lo que el resto de Fisherboy sabe de la salida por Proton VPN.

En cualquier lugar que acepte un proxy se puede mandar `proton:AR` (un país) o `proton:AR-53`
(un servidor). Acá eso pasa a ser la dirección del servicio de VPN, que es interna: por eso no
va por `validate_proxy_url`, que rechaza las internas. Un pedido no puede escribir esa dirección
a mano: sólo elegir de la lista.
"""
from __future__ import annotations

from urllib.parse import quote, urlsplit

from ..security.ssrf import validate_proxy_url
from .catalogo import normalizar

PREFIJO = "proton:"


def es_vpn(valor) -> bool:
    return isinstance(valor, str) and valor.strip().lower().startswith(PREFIJO)


def disponible(settings) -> bool:
    return bool(settings.vpn_url and settings.vpn_token)


def elegida(valor: str) -> str:
    """`proton:argentina` → `proton:AR`: como se guarda y se muestra. ValueError si no existe."""
    return PREFIJO + normalizar(valor.strip()[len(PREFIJO):])


def direccion(settings, valor: str) -> str:
    """La dirección del proxy para `proton:<país o servidor>`: lo elegido va de usuario."""
    if not disponible(settings):
        raise ValueError("la salida por Proton VPN no está configurada en este servidor "
                         "(VPN_URL y VPN_TOKEN)")
    eleccion = elegida(valor)[len(PREFIJO):]
    p = urlsplit(settings.vpn_url)
    return f"{p.scheme}://{eleccion}:{quote(settings.vpn_token, safe='')}@{p.netloc}"


def proxy_revisado(settings, proxy: str) -> str:
    """El proxy de un pedido, listo para usar: el de Proton armado, y cualquier otro revisado.
    ValueError (o SSRFError, que también lo es) si no va."""
    if es_vpn(proxy):
        return direccion(settings, proxy)
    validate_proxy_url(proxy, allow_private=settings.allow_private_targets)
    return proxy
