"""El proxy HTTP de la salida por Proton VPN. Se levanta con `python -m app.vpn`.

El usuario del proxy es la elección (`AR`, `AR-53`) y la clave es `VPN_TOKEN`:

    http://AR:<VPN_TOKEN>@fisherboy-vpn:8888

Así un solo servicio sirve todos los países, y cada trabajo sale por el suyo. Es HTTP y no SOCKS5
porque Chromium no sabe mandarle usuario y clave a un SOCKS5.

`GET /salud` contesta sin clave, para el chequeo de la plataforma.
"""
from __future__ import annotations

import base64
import binascii
import hmac
import ipaddress
import json
import logging
import socket
import socketserver
import struct
from urllib.parse import unquote, urlsplit

from ..security.salida import leer_cabeza, pasar_http, puente
from .tuneles import SinTunel, Tuneles

log = logging.getLogger("fisherboy.vpn")

_QUIETO_S = 120.0
_CONECTAR_S = 25.0
_SOCKS = {1: "el servidor de Proton falló", 3: "red inalcanzable", 4: "el sitio no contesta",
          5: "el sitio rechazó la conexión"}


class NoSale(Exception):
    """El túnel anda, pero no se llegó al sitio."""


def _recibir(s: socket.socket, n: int) -> bytes:
    datos = b""
    while len(datos) < n:
        trozo = s.recv(n - len(datos))
        if not trozo:
            raise NoSale("el túnel cortó la conexión")
        datos += trozo
    return datos


def conectar_por(puerto_socks: int, host: str, puerto: int) -> socket.socket:
    """Una conexión a `host` por el SOCKS5 local del túnel. El nombre viaja sin resolver: el DNS
    también sale por Proton."""
    s = socket.create_connection(("127.0.0.1", puerto_socks), timeout=_CONECTAR_S)
    try:
        nombre = host.encode("idna") if not host.isascii() else host.encode("ascii")
        if not 0 < len(nombre) < 256:
            raise NoSale("la dirección no se entiende")
        s.sendall(b"\x05\x01\x00")
        if _recibir(s, 2) != b"\x05\x00":
            raise NoSale("el túnel no aceptó la conexión")
        s.sendall(b"\x05\x01\x00\x03" + bytes([len(nombre)]) + nombre + struct.pack(">H", puerto))
        _, codigo, _, tipo = _recibir(s, 4)
        if codigo:
            raise NoSale(_SOCKS.get(codigo, f"no se pudo conectar ({codigo})"))
        largo = {1: 4, 4: 16}.get(tipo) or _recibir(s, 1)[0]
        _recibir(s, largo + 2)
        s.settimeout(_QUIETO_S)
        return s
    except (OSError, UnicodeError) as e:
        s.close()
        raise NoSale("el sitio no contesta") from e
    except NoSale:
        s.close()
        raise


def _es_interno(host: str) -> bool:
    if host.lower().rstrip(".") == "localhost":
        return True
    try:
        return not ipaddress.ip_address(host).is_global
    except ValueError:
        return False


class _Pedido(socketserver.BaseRequestHandler):
    server: Servicio

    def handle(self) -> None:
        try:
            self._atender()
        except (OSError, ValueError):       # quien pidió cortó, o el pedido no se entiende
            pass

    def _responder(self, codigo: int, motivo: str, cuerpo: str = "", extra: str = "") -> None:
        """El motivo va en la primera línea: es lo que ve quien usa el proxy."""
        # Sin tildes: la primera línea de una respuesta HTTP es ASCII.
        dicho = motivo.translate(str.maketrans("áéíóúüñÁÉÍÓÚÑ", "aeiouunAEIOUN"))
        datos = cuerpo.encode("utf-8")
        self.request.sendall(
            (f"HTTP/1.1 {codigo} {dicho.encode('ascii', 'ignore').decode()}\r\n{extra}"
             f"Content-Type: application/json\r\nContent-Length: {len(datos)}\r\n"
             "Connection: close\r\n\r\n").encode("ascii") + datos)

    def _quien(self, lineas: list[str]) -> str | None:
        """La elección que vino de usuario, si la clave es la del servicio."""
        for ln in lineas[1:]:
            nombre, _, valor = ln.partition(":")
            if nombre.strip().lower() != "proxy-authorization":
                continue
            tipo, _, dato = valor.strip().partition(" ")
            if tipo.lower() != "basic":
                return None
            try:
                usuario, _, clave = base64.b64decode(dato.strip()).decode("utf-8").partition(":")
            except (binascii.Error, UnicodeDecodeError):
                return None
            if hmac.compare_digest(clave.encode(), self.server.token.encode()):
                return unquote(usuario)
            return None
        return None

    def _atender(self) -> None:
        cliente = self.request
        cliente.settimeout(_QUIETO_S)
        cabeza, resto = leer_cabeza(cliente)
        lineas = cabeza.decode("latin-1").split("\r\n")
        metodo, destino, version = lineas[0].split(" ", 2)
        if destino.startswith("/"):         # no es un pedido de proxy
            if metodo == "GET" and destino == "/salud":
                self._responder(200, "OK", json.dumps({"ok": True}))
            else:
                self._responder(404, "Not Found")
            return
        eleccion = self._quien(lineas)
        if eleccion is None:
            self._responder(407, "Proxy Authentication Required",
                            extra='Proxy-Authenticate: Basic realm="fisherboy-vpn"\r\n')
            return
        tunel = metodo.upper() == "CONNECT"
        partes = urlsplit(f"//{destino}" if tunel else destino)
        host, puerto = partes.hostname, partes.port or (443 if tunel else 80)
        if not host or (not tunel and partes.scheme.lower() != "http"):
            self._responder(400, "Bad Request")
            return
        if _es_interno(host):
            self._responder(403, "Destino interno")
            return
        try:
            with self.server.tuneles.usar(eleccion) as (servidor, socks):
                try:
                    sitio = conectar_por(socks, host, puerto)
                except NoSale as e:
                    self.server.tuneles.fallo(servidor)
                    self._responder(502, f"{servidor}: {e}")
                    return
                with sitio:
                    self._pasar(sitio, tunel, partes, lineas, metodo, version, resto)
        except ValueError:
            self._responder(400, "Pais o servidor desconocido")
        except SinTunel as e:
            self._responder(503, str(e))

    def _pasar(self, sitio, tunel, partes, lineas, metodo, version, resto) -> None:
        if not tunel:
            ruta = (partes.path or "/") + (f"?{partes.query}" if partes.query else "")
            pasar_http(self.request, sitio, [f"{metodo} {ruta} {version}", *lineas[1:]], resto)
            return
        self.request.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n")
        if resto:
            sitio.sendall(resto)
        puente(self.request, sitio)


class Servicio(socketserver.ThreadingTCPServer):
    daemon_threads = True
    block_on_close = False
    allow_reuse_address = True
    request_queue_size = 64

    def __init__(self, donde: tuple[str, int], tuneles: Tuneles, token: str) -> None:
        super().__init__(donde, _Pedido)
        self.tuneles = tuneles
        self.token = token

    def handle_error(self, request, client_address) -> None:
        """Un pedido que falla no ensucia el log con su traza."""
