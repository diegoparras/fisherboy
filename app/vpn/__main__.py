"""`python -m app.vpn`: el servicio de salida por Proton VPN (ver `servicio.py`).

Variables: `PROTON_CLAVE` (la PrivateKey de cualquier configuración WireGuard de tu cuenta) y
`VPN_TOKEN` (la misma que en la API). Opcionales: `VPN_PUERTO` (8888), `VPN_MAX_TUNELES` (6).
"""
from __future__ import annotations

import os
import re
import signal
import sys
import threading

from .. import novedades
from ..logging import get_logger, setup_logging
from .catalogo import catalogo
from .servicio import Servicio
from .tuneles import Tuneles, clave_valida

log = get_logger("fisherboy.vpn")
_PRIVADA = re.compile(r"PrivateKey\s*=\s*(\S+)")


def clave_de(valor: str) -> str:
    """La clave sola, o sacada de la configuración entera si se pegó el archivo."""
    m = _PRIVADA.search(valor)
    return m.group(1) if m else valor.strip()


def main() -> int:
    novedades.imprimir_cartel("vpn")
    setup_logging((os.getenv("LOG_LEVEL", "") or "INFO").upper())
    clave = clave_de(os.getenv("PROTON_CLAVE", ""))
    token = os.getenv("VPN_TOKEN", "").strip()
    if not clave_valida(clave):
        log.error("PROTON_CLAVE falta o no es una clave de WireGuard. Es la línea PrivateKey de "
                  "una configuración: account.protonvpn.com → Downloads → WireGuard configuration")
        return 1
    if len(token) < 16:
        log.error("VPN_TOKEN falta o es corto (mínimo 16): sin él, cualquiera en la red usaría tu "
                  "VPN. Tiene que ser el mismo que en la API.")
        return 1
    tuneles = Tuneles(clave, maximo=int(os.getenv("VPN_MAX_TUNELES", "") or 6))
    puerto = int(os.getenv("VPN_PUERTO", "") or 8888)
    servicio = Servicio(("0.0.0.0", puerto), tuneles, token)
    threading.Thread(target=tuneles.cuidar, name="fisherboy-vpn-cuidar", daemon=True).start()
    for s in (signal.SIGTERM, signal.SIGINT):
        # `shutdown` espera a que termine `serve_forever`, que corre en este mismo hilo.
        signal.signal(s, lambda *_: threading.Thread(target=servicio.shutdown).start())
    cat = catalogo()
    log.info("salida por Proton lista", extra={
        "puerto": puerto, "paises": len(cat.paises), "servidores": len(cat.servidores),
        "lista": cat.actualizado})
    try:
        servicio.serve_forever(poll_interval=0.5)
    finally:
        servicio.server_close()
        tuneles.cerrar()
    return 0


if __name__ == "__main__":
    sys.exit(main())
