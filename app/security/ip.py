"""De qué dirección viene un pedido, para los límites de intentos.

Detrás de un proxy (EasyPanel, Traefik, nginx, Caddy) la conexión siempre viene del proxy: si
se cuenta por esa dirección, todas las personas comparten el mismo cupo, y uno que se pasa deja
afuera a los demás. El proxy anota quién pidió en `X-Forwarded-For`, pero ese encabezado lo
puede escribir cualquiera: creerle sin más le regala a quien prueba claves un cupo nuevo por
intento. Por eso se le cree sólo a las direcciones de `TRUSTED_PROXIES`.
"""
from __future__ import annotations

import ipaddress

from ..logging import get_logger

log = get_logger("fisherboy.ip")

# `TRUSTED_PROXIES=private`: las redes internas, que es donde vive el proxy de un contenedor.
_PRIVADAS = ("127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "::1/128", "fc00::/7")
_avisado = False


def redes_de_confianza(texto: str) -> tuple:
    """`TRUSTED_PROXIES` → las redes. Direcciones, redes (CIDR) o `private`, separadas por
    coma. Una mal escrita frena el arranque: ignorarla en silencio deja el límite mal puesto."""
    redes = []
    for parte in (p.strip() for p in (texto or "").split(",")):
        if parte.lower() == "private":
            redes += [ipaddress.ip_network(r) for r in _PRIVADAS]
        elif parte:
            try:
                redes.append(ipaddress.ip_network(parte, strict=False))
            except ValueError:
                raise ValueError(f"TRUSTED_PROXIES: «{parte}» no es una dirección ni una red "
                                 "(ejemplos: private, 10.0.0.5, 172.18.0.0/16).") from None
    return tuple(redes)


def _ip(texto: str):
    """La dirección de una entrada de `X-Forwarded-For` (puede traer puerto). None si no es una."""
    texto = texto.strip().strip('"')
    if texto.startswith("["):                       # [::1]:443
        texto = texto[1:].split("]", 1)[0]
    elif texto.count(":") == 1:                     # 1.2.3.4:443
        texto = texto.split(":", 1)[0]
    try:
        ip = ipaddress.ip_address(texto)
    except ValueError:
        return None
    return getattr(ip, "ipv4_mapped", None) or ip


def _es_de_confianza(ip, redes) -> bool:
    return any(ip.version == r.version and ip in r for r in redes)


def _clave(ip) -> str:
    """IPv6 se cuenta por /64: es lo que recibe una sola casa, y rotar adentro es gratis."""
    if ip.version == 6:
        return str(ipaddress.ip_network((ip, 64), strict=False).network_address)
    return str(ip)


def ip_del_cliente(request) -> str:
    """La dirección de quien pide. `X-Forwarded-For` se lee de atrás para adelante, y vale la
    primera que no sea de un proxy de confianza: lo que esté más adelante lo pudo inventar el
    cliente."""
    global _avisado
    directa = request.client.host if request.client else ""
    ip = _ip(directa)
    if ip is None:
        return directa or "?"
    redes = request.app.state.settings.trusted_proxies
    cadena = ",".join(request.headers.getlist("x-forwarded-for"))
    if not _es_de_confianza(ip, redes):
        if cadena and not redes and ip.is_private and not _avisado:
            _avisado = True
            log.warning("los pedidos llegan por un proxy y los límites de intentos cuentan a "
                        "todos juntos: definí TRUSTED_PROXIES=private si la app sólo se alcanza "
                        "por ese proxy")
        return _clave(ip)
    for parte in reversed(cadena.split(",")):
        anterior = _ip(parte)
        if anterior is None:
            break                                   # basura: se queda con la última segura
        ip = anterior
        if not _es_de_confianza(ip, redes):
            break
    return _clave(ip)
