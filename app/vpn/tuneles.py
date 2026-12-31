"""Los túneles WireGuard a Proton: uno por servidor en uso, abiertos a pedido.

Cada túnel es un proceso `wireproxy`, que habla WireGuard sin permisos especiales ni tocar la red
del contenedor, y deja un SOCKS5 en 127.0.0.1. La misma clave sirve para todos los servidores, pero
con varios abiertos a la vez Proton corta alguno de a ratos (medido: 5 fallas en 49 pedidos con
tres, ninguna con uno).

- Se abre con el primer pedido y se cierra tras un rato sin uso; enseguida si hay otro abierto,
  para que no le moleste. Hay un tope de abiertos: para abrir uno más se cierra el que hace más
  que no se usa.
- Quien pide un país recibe siempre el mismo servidor, así un trabajo no cambia de IP por la
  mitad. Si ese servidor no contesta se pasa a otro del país, y al caído no se vuelve por un rato.
- La clave sólo toca el disco lo que tarda el túnel en arrancar: archivo 0600 que se borra.
"""
from __future__ import annotations

import base64
import binascii
import http.client
import logging
import os
import random
import re
import shutil
import socket
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from .catalogo import Servidor, catalogo, normalizar

log = logging.getLogger("fisherboy.vpn")

PUERTO_WG = 51820
_CONFIG = """[Interface]
PrivateKey = {clave}
Address = 10.2.0.2/32
DNS = 10.2.0.1

[Peer]
PublicKey = {publica}
Endpoint = {ip}:{puerto_wg}
AllowedIPs = 0.0.0.0/0
PersistentKeepalive = 25

[Socks5]
BindAddress = 127.0.0.1:{puerto}
"""
_SALUDO = re.compile(r"^last_handshake_time_sec=(\d+)", re.M)
_CAIDO_S = 300.0            # lo que se evita un servidor que no contestó
_MUDO_S = 200.0             # WireGuard renueva cada 2 minutos: más que esto, el túnel murió
_INTENTOS = 3               # servidores de un país que se prueban antes de rendirse


class SinTunel(RuntimeError):
    """No se pudo abrir el túnel. El texto se le puede mostrar a quien pidió."""


def clave_valida(clave: str) -> bool:
    try:
        return len(base64.b64decode(clave, validate=True)) == 32
    except (binascii.Error, ValueError):
        return False


def _puerto_libre() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@dataclass
class _Tunel:
    servidor: Servidor
    proceso: subprocess.Popen
    puerto: int
    puerto_info: int
    en_uso: int = 0
    ultimo_uso: float = 0.0

    def vivo(self) -> bool:
        return self.proceso.poll() is None

    def saludo(self) -> int:
        """Cuándo contestó el servidor por última vez (epoch); 0 si nunca."""
        con = http.client.HTTPConnection("127.0.0.1", self.puerto_info, timeout=2)
        try:
            con.request("GET", "/metrics")
            m = _SALUDO.search(con.getresponse().read().decode("utf-8", "replace"))
            return int(m.group(1)) if m else 0
        except (OSError, http.client.HTTPException):
            return 0
        finally:
            con.close()

    def cerrar(self) -> None:
        self.proceso.terminate()
        try:
            self.proceso.wait(timeout=3)
        except subprocess.TimeoutExpired:
            self.proceso.kill()
            self.proceso.wait()


class Tuneles:
    def __init__(self, clave: str, *, maximo: int = 6, quieto_s: float = 600.0,
                 acompanado_s: float = 10.0, esperar_s: float = 5.0,
                 binario: str = "wireproxy",
                 puerto_wg: Callable[[Servidor], int] = lambda s: PUERTO_WG) -> None:
        self._clave = clave
        self.maximo = max(1, maximo)
        self._quieto_s = quieto_s
        self._acompanado_s = min(acompanado_s, quieto_s)    # lo mismo, si hay otro abierto
        self._esperar_s = esperar_s
        self._binario = binario
        self._puerto_wg = puerto_wg
        self._abiertos: dict[str, _Tunel] = {}
        self._del_pais: dict[str, str] = {}         # el servidor que le tocó a cada país
        self._caidos: dict[str, float] = {}         # servidor → hasta cuándo evitarlo
        self._lock = threading.Lock()
        self._abriendo: dict[str, threading.Lock] = {}
        self._fin = threading.Event()

    # --- uso ---------------------------------------------------------------------------
    @contextmanager
    def usar(self, eleccion: str) -> Iterator[tuple[str, int]]:
        """(servidor, puerto SOCKS5 local) para un país o servidor; mientras dura, el túnel no
        se cierra. ValueError si la elección no existe; SinTunel si no hay forma."""
        tunel = self._conseguir(normalizar(eleccion))
        try:
            yield tunel.servidor.id, tunel.puerto
        finally:
            with self._lock:
                tunel.en_uso -= 1
                tunel.ultimo_uso = time.monotonic()

    def fallo(self, servidor: str) -> None:
        """Un pedido no salió por ese servidor: si el túnel dejó de contestar se cierra, y el
        próximo pedido abre otro. Si contesta, el problema era del sitio."""
        with self._lock:
            tunel = self._abiertos.get(servidor)
        if tunel is None or time.time() - tunel.saludo() < _MUDO_S:
            return
        self._descartar(tunel)

    def estado(self) -> list[dict]:
        with self._lock:
            return [{"servidor": t.servidor.id, "pais": t.servidor.pais, "en_uso": t.en_uso}
                    for t in self._abiertos.values()]

    def cerrar_quietos(self) -> None:
        """Cierra los que hace rato no usa nadie, y los que se murieron solos. Si hay más de uno,
        sólo el último que se usó puede quedar abierto sin uso."""
        ahora = time.monotonic()
        with self._lock:
            ultimo = max((t for t in self._abiertos.values() if t.vivo()),
                         key=lambda t: (t.en_uso > 0, t.ultimo_uso), default=None)
            sobran = [t for t in self._abiertos.values() if not t.vivo() or (
                not t.en_uso and ahora - t.ultimo_uso > (
                    self._quieto_s if t is ultimo else self._acompanado_s))]
            for t in sobran:
                del self._abiertos[t.servidor.id]
        for t in sobran:
            t.cerrar()
            log.info("túnel cerrado", extra={"servidor": t.servidor.id})

    def cuidar(self) -> None:
        """El hilo que cierra los túneles sin uso."""
        while not self._fin.wait(5):
            self.cerrar_quietos()

    def cerrar(self) -> None:
        self._fin.set()
        with self._lock:
            abiertos, self._abiertos = list(self._abiertos.values()), {}
        for t in abiertos:
            t.cerrar()

    # --- elegir y abrir ----------------------------------------------------------------
    def _candidatos(self, eleccion: str) -> list[Servidor]:
        cat = catalogo()
        if eleccion in cat.servidores:
            return [cat.servidores[eleccion]]
        ahora = time.monotonic()
        del_pais = list(cat.por_pais[eleccion])
        random.shuffle(del_pais)
        with self._lock:
            preferido = self._del_pais.get(eleccion)
            # Primero el que ya le tocó; los que no contestaron hace poco, al final.
            del_pais.sort(key=lambda s: (self._caidos.get(s.id, 0) > ahora, s.id != preferido))
        return del_pais[:_INTENTOS]

    def _conseguir(self, eleccion: str) -> _Tunel:
        candidatos = self._candidatos(eleccion)
        for servidor in candidatos:
            with self._lock:
                candado = self._abriendo.setdefault(servidor.id, threading.Lock())
            with candado:                       # dos pedidos juntos no abren dos veces el mismo
                tunel = self._tomar(servidor.id) or self._abrir(servidor)
            if tunel is not None:
                if eleccion != servidor.id:
                    with self._lock:
                        self._del_pais[eleccion] = servidor.id
                return tunel
        raise SinTunel("Proton no contesta en " + ", ".join(s.id for s in candidatos))

    def _tomar(self, servidor: str) -> _Tunel | None:
        """El que ya está abierto, contando un uso más."""
        with self._lock:
            tunel = self._abiertos.get(servidor)
            if tunel is None:
                return None
            if tunel.vivo():
                tunel.en_uso += 1
                return tunel
            del self._abiertos[servidor]
        return None

    def _hacer_lugar(self) -> None:
        with self._lock:
            if len(self._abiertos) < self.maximo:
                return
            libres = [t for t in self._abiertos.values() if not t.en_uso]
            if not libres:
                raise SinTunel(f"Hay {self.maximo} servidores de Proton en uso, que es el tope")
            viejo = min(libres, key=lambda t: t.ultimo_uso)
            del self._abiertos[viejo.servidor.id]
        viejo.cerrar()

    def _descartar(self, tunel: _Tunel) -> None:
        with self._lock:
            if self._abiertos.get(tunel.servidor.id) is tunel:
                del self._abiertos[tunel.servidor.id]
            self._caidos[tunel.servidor.id] = time.monotonic() + _CAIDO_S
        tunel.cerrar()
        log.warning("Proton no contesta", extra={"servidor": tunel.servidor.id})

    def _abrir(self, servidor: Servidor) -> _Tunel | None:
        """Arranca el túnel y espera a que Proton conteste. None si no contestó."""
        self._hacer_lugar()
        puerto, puerto_info = _puerto_libre(), _puerto_libre()
        carpeta = tempfile.mkdtemp(prefix="fb-vpn-")
        try:
            ruta = os.path.join(carpeta, "tunel.conf")
            with os.fdopen(os.open(ruta, os.O_WRONLY | os.O_CREAT, 0o600), "w") as f:
                f.write(_CONFIG.format(clave=self._clave, publica=servidor.clave_publica,
                                       ip=servidor.ip, puerto_wg=self._puerto_wg(servidor),
                                       puerto=puerto))
            try:
                proceso = subprocess.Popen(
                    [self._binario, "--silent", "--config", ruta, "--info",
                     f"127.0.0.1:{puerto_info}"],
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except OSError as e:
                raise SinTunel("Falta el programa wireproxy en este servicio") from e
            tunel = _Tunel(servidor, proceso, puerto, puerto_info, en_uso=1,
                           ultimo_uso=time.monotonic())
            limite = time.monotonic() + self._esperar_s
            while tunel.vivo() and time.monotonic() < limite:
                if tunel.saludo():
                    with self._lock:
                        self._abiertos[servidor.id] = tunel
                    log.info("túnel abierto", extra={"servidor": servidor.id})
                    self.cerrar_quietos()
                    return tunel
                time.sleep(0.15)
        finally:
            shutil.rmtree(carpeta, ignore_errors=True)
        self._descartar(tunel)
        return None
