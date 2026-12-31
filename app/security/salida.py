"""La salida a internet de los browsers, vigilada. Ver ADR-004.

Un browser resuelve DNS y sigue redirects por su cuenta: validar la URL que se le pide no
alcanza, porque un 302 a `http://169.254.169.254/` o a un servicio de la red interna conecta
sin pasar por ningún chequeo. Interceptar los pedidos con `page.route` tampoco cierra el tema:
Playwright no llama al manejador en los saltos de una redirección.

Por eso el browser sale por un proxy local (127.0.0.1, un puerto al azar, vive lo que dura el
render) que valida el destino de CADA conexión con el mismo criterio que el resto y conecta a
la IP ya validada. Con HTTPS sólo ve el nombre del host (es un túnel CONNECT): la huella TLS
del browser llega intacta al sitio.

Con un proxy propio del trabajo no hace falta: el tráfico sale por ahí, y ese proxy ya se
validó (`validate_proxy_url`).
"""
from __future__ import annotations

import select
import socket
import socketserver
import threading
from contextlib import contextmanager
from urllib.parse import unquote, urlsplit

from .ssrf import DestinoBloqueado, SSRFError, resolve_and_validate

_CABEZA_MAX = 64 * 1024
_CONECTAR_S = 15.0
_QUIETO_S = 120.0          # un túnel sin tráfico en este tiempo se corta
_TROZO = 64 * 1024
_DE_PROXY = ("proxy-", "connection:", "keep-alive:")


def leer_cabeza(s: socket.socket) -> tuple[bytes, bytes]:
    """(cabecera, lo que vino pegado del cuerpo). Lanza ValueError si no termina nunca."""
    datos = b""
    while b"\r\n\r\n" not in datos:
        trozo = s.recv(_TROZO)
        if not trozo:
            raise ValueError("conexión cortada")
        datos += trozo
        if len(datos) > _CABEZA_MAX:
            raise ValueError("cabecera demasiado larga")
    cabeza, _, resto = datos.partition(b"\r\n\r\n")
    return cabeza, resto


def rearmar(lineas: list[str]) -> bytes:
    """La cabecera sin lo que es sólo del tramo con el proxy, y cerrando al terminar: la
    conexión no se reusa para otro host, que no estaría validado."""
    propias = [ln for ln in lineas[1:] if not ln.lower().startswith(_DE_PROXY)]
    return "\r\n".join([lineas[0], *propias, "Connection: close"]).encode("latin-1") + b"\r\n\r\n"


def puente(a: socket.socket, b: socket.socket) -> None:
    """Pasa bytes en los dos sentidos hasta que los dos lados terminan."""
    abiertos = {a: b, b: a}
    while abiertos:
        listos, _, _ = select.select(list(abiertos), [], [], _QUIETO_S)
        if not listos:
            return
        for origen in listos:
            destino = b if origen is a else a
            trozo = origen.recv(_TROZO)
            if trozo:
                destino.sendall(trozo)
                continue
            abiertos.pop(origen, None)
            try:
                destino.shutdown(socket.SHUT_WR)
            except OSError:
                pass


def pasar_http(cliente: socket.socket, sitio: socket.socket, lineas: list[str], resto: bytes) -> None:
    """Un pedido HTTP sin cifrar, ida y vuelta. El cuerpo puede llegar después de la cabecera:
    se sigue pasando mientras se espera la respuesta (si no, un POST quedaba colgado)."""
    sitio.sendall(rearmar(lineas) + resto)
    datos, mirar = b"", [cliente, sitio]
    while b"\r\n\r\n" not in datos:
        listos, _, _ = select.select(mirar, [], [], _QUIETO_S)
        if not listos:
            raise OSError("el sitio no contestó")
        if cliente in listos:
            trozo = cliente.recv(_TROZO)
            if trozo:
                sitio.sendall(trozo)
            else:
                mirar.remove(cliente)
        if sitio in listos:
            trozo = sitio.recv(_TROZO)
            if not trozo or len(datos) > _CABEZA_MAX:
                raise OSError("el sitio cortó sin contestar")
            datos += trozo
    cabeza, _, resto = datos.partition(b"\r\n\r\n")
    cliente.sendall(rearmar(cabeza.decode("latin-1").split("\r\n")) + resto)
    puente(cliente, sitio)


class _Pedido(socketserver.BaseRequestHandler):
    server: _Servidor

    def handle(self) -> None:
        try:
            self._atender()
        except (OSError, ValueError):       # el browser cortó, o el sitio no contestó
            pass

    def _responder(self, estado: str) -> None:
        self.request.sendall(
            f"HTTP/1.1 {estado}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n".encode())

    def _conectar(self, url: str) -> socket.socket | None:
        partes = urlsplit(url)
        try:
            ips = resolve_and_validate(url, allow_private=self.server.allow_private)
        except DestinoBloqueado:
            self.server.bloqueados.add((partes.hostname or "").lower())
            self._responder("403 Forbidden")
            return None
        except SSRFError:                   # no resuelve, o la dirección no se entiende
            self._responder("502 Bad Gateway")
            return None
        puerto = partes.port or 80
        # IPv4 primero: en un contenedor sin salida IPv6 la otra sólo agrega espera.
        for ip in sorted(ips, key=lambda x: ":" in x):
            try:
                return socket.create_connection((ip, puerto), timeout=_CONECTAR_S)
            except OSError:
                continue
        self._responder("502 Bad Gateway")
        return None

    def _atender(self) -> None:
        cliente = self.request
        cliente.settimeout(_QUIETO_S)
        cabeza, resto = leer_cabeza(cliente)
        lineas = cabeza.decode("latin-1").split("\r\n")
        metodo, destino, version = lineas[0].split(" ", 2)
        if metodo.upper() == "CONNECT":
            sitio = self._conectar(f"https://{destino}/")
            if sitio is None:
                return
            with sitio:
                sitio.settimeout(_QUIETO_S)
                cliente.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n")
                if resto:
                    sitio.sendall(resto)
                puente(cliente, sitio)
            return
        if not destino.lower().startswith("http://"):
            self._responder("400 Bad Request")
            return
        sitio = self._conectar(destino)
        if sitio is None:
            return
        with sitio:
            sitio.settimeout(_QUIETO_S)
            partes = urlsplit(destino)
            ruta = (partes.path or "/") + (f"?{partes.query}" if partes.query else "")
            lineas[0] = f"{metodo} {ruta} {version}"
            pasar_http(cliente, sitio, lineas, resto)


class _Servidor(socketserver.ThreadingTCPServer):
    daemon_threads = True
    block_on_close = False
    allow_reuse_address = True

    def __init__(self, *, allow_private: bool = False) -> None:
        super().__init__(("127.0.0.1", 0), _Pedido)
        self.allow_private = allow_private
        self.bloqueados: set[str] = set()

    def handle_error(self, request, client_address) -> None:
        """Un pedido que falla no ensucia el log del worker con su traza."""


def proxy_para_browser(url: str) -> dict:
    """Un proxy en la forma que pide Playwright. El usuario y la clave van aparte: metidos en
    `server` los descarta sin avisar, y el proxy contesta 407."""
    p = urlsplit(url)
    host = f"[{p.hostname}]" if ":" in (p.hostname or "") else (p.hostname or "")
    out = {"server": f"{p.scheme}://{host}" + (f":{p.port}" if p.port else "")}
    if p.username:
        out["username"] = unquote(p.username)
        out["password"] = unquote(p.password or "")
    return out


class Salida:
    """Por dónde sale un browser: `proxy` va en su `launch` (None: directo)."""

    def __init__(self, proxy: dict | None, servidor: _Servidor | None = None) -> None:
        self.proxy = proxy
        self._servidor = servidor

    @property
    def bloqueados(self) -> set[str]:
        return self._servidor.bloqueados if self._servidor is not None else set()

    def revisar(self, final: str = "") -> None:
        """Lanza DestinoBloqueado si la página terminó en un destino prohibido. Sin `final`
        (el browser no llegó a cargar nada), alcanza con que se haya frenado alguno."""
        if not self.bloqueados:
            return
        host = (urlsplit(final).hostname or "").lower() if final else ""
        if not host or host in self.bloqueados:
            raise DestinoBloqueado(
                f"La página lleva a un destino bloqueado ({host or sorted(self.bloqueados)[0]}).")


@contextmanager
def salida_vigilada(*, proxy: str | None = None, allow_private: bool = False):
    """La salida para un browser. Con proxy del trabajo, o en desarrollo con destinos privados
    permitidos, no hay nada que vigilar."""
    if proxy or allow_private:
        yield Salida(proxy_para_browser(proxy) if proxy else None)
        return
    servidor = _Servidor()
    hilo = threading.Thread(target=servidor.serve_forever, kwargs={"poll_interval": 0.1},
                            name="fisherboy-salida", daemon=True)
    hilo.start()
    try:
        yield Salida({"server": f"http://127.0.0.1:{servidor.server_address[1]}"}, servidor)
    finally:
        servidor.shutdown()
        servidor.server_close()
