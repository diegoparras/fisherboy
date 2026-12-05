"""Sesiones de navegador que sobreviven a un reinicio.

`fetchers/session_store.py` guarda el `storage_state` en Redis, que es donde lo busca el
worker. Redis acá es memoria de trabajo: si se reinicia sin persistencia, el login hecho a
mano se pierde. Esto le pone un original en el almacén (`app/almacen.py`), cifrado.

    almacén (disco, cifrado)  = el original; sobrevive a los reinicios
    Redis                     = la copia de trabajo; la única que ve el worker

Las dos se ponen de acuerdo en `conciliar`, que la API llama cada vez que toca una sesión:
- si Redis tiene una copia, es la más nueva (el worker sólo escribe ahí) y pasa al almacén;
- salvo que su fecha sea anterior a la del original: es un Redis que se cayó y volvió con un
  snapshot atrasado, y ahí manda el almacén;
- si Redis la perdió, se repone desde el almacén con el tiempo que le quedaba, sin pisar lo
  que hubiera (una lectura que falla no quiere decir que la perdió).

Misma interfaz que `BrowserSessionStore` (`load/save/delete`), así el login en pantalla, el
VNC y el agente la usan sin enterarse. Sin almacén o sin `SECRET_KEY` se comporta exactamente
como aquel: sólo Redis.

Seguridad:
- El estado son cookies de sesión vivas. En el disco va cifrado (Fernet, con una clave
  derivada de `SECRET_KEY`); con otra `SECRET_KEY` no se puede leer y es como si no estuviera.
- Lo cifrado lleva adentro de quién es y cómo se llama, y se comprueba al abrir: copiar una
  fila a otro dueño dentro del archivo no sirve.
- El dueño se guarda resumido (hash), igual que en la clave de Redis.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import sqlite3
import time
from collections import Counter
from urllib.parse import urlsplit

from .almacen import Almacen, AlmacenNoDisponible, resumen_dueno
from .fetchers.session_store import MAX_STATE_BYTES, BrowserSessionStore, _slug
from .logging import get_logger

log = get_logger("fisherboy.sesiones")

_INFO_HKDF = b"fisherboy/sesiones-guardadas/v1"
_RENOVAR_SI_FALTA_S = 24 * 3600     # no reescribir el vencimiento por diferencias de segundos
_ERRORES = (AlmacenNoDisponible, sqlite3.Error)


_dueno_h = resumen_dueno
_SITIO_MAX = 200


def sitio_de(state) -> str:
    """De qué sitio es una sesión: el dominio que más se repite en sus cookies (o, si no hay
    cookies, el del primer origen con datos guardados). "" si no se sabe."""
    if not isinstance(state, dict):
        return ""
    cuenta: Counter = Counter()
    cookies = state.get("cookies")
    for c in cookies if isinstance(cookies, list) else []:
        dominio = c.get("domain") if isinstance(c, dict) else None
        if isinstance(dominio, str) and dominio.strip().lstrip("."):
            cuenta[dominio.strip().lstrip(".").lower()] += 1
    if cuenta:
        return cuenta.most_common(1)[0][0][:_SITIO_MAX]
    origenes = state.get("origins")
    for o in origenes if isinstance(origenes, list) else []:
        origen = o.get("origin") if isinstance(o, dict) else None
        if isinstance(origen, str):
            try:
                host = urlsplit(origen).hostname
            except ValueError:
                host = None
            if host:
                return host.lower()[:_SITIO_MAX]
    return ""


def hay_donde_guardar(almacen: Almacen | None, secreto: str) -> bool:
    """¿Se puede dejar un original en el disco? Hace falta el almacén, una `SECRET_KEY` para
    cifrar y la biblioteca de cifrado. No toca Redis."""
    if almacen is None or not secreto:
        return False
    try:
        import cryptography.fernet  # noqa: F401 — sin ella no se escribe a disco
    except Exception:  # noqa: BLE001
        return False
    return almacen.disponible()


class SesionesGuardadas:
    def __init__(self, redis_store: BrowserSessionStore, almacen: Almacen | None,
                 secreto: str, ttl_s: int) -> None:
        self._redis = redis_store
        self._almacen = almacen
        self._secreto = secreto or ""
        self._ttl = int(ttl_s)
        self._fernet = None

    # --- cifrado ---------------------------------------------------------------------
    def _f(self):
        if self._fernet is None:
            from cryptography.fernet import Fernet
            from cryptography.hazmat.primitives import hashes
            from cryptography.hazmat.primitives.kdf.hkdf import HKDF
            derivada = HKDF(algorithm=hashes.SHA256(), length=32, salt=None,
                            info=_INFO_HKDF).derive(self._secreto.encode("utf-8"))
            self._fernet = Fernet(base64.urlsafe_b64encode(derivada))
        return self._fernet

    def _huella(self, state: dict) -> str:
        """Resumen del estado, para saber si cambió sin tener que descifrar lo guardado."""
        canon = json.dumps(state, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return hmac.new(self._secreto.encode("utf-8"), canon, hashlib.sha256).hexdigest()

    def _cifrar(self, dueno: str, nombre: str, state: dict) -> str:
        sobre = json.dumps({"d": dueno, "n": nombre, "s": state})
        return self._f().encrypt(sobre.encode("utf-8")).decode("ascii")

    def _descifrar(self, cifrada: str, dueno: str, nombre: str) -> dict | None:
        try:
            sobre = json.loads(self._f().decrypt(cifrada.encode("ascii")).decode("utf-8"))
        except Exception:  # noqa: BLE001 — otra SECRET_KEY, texto roto: como si no estuviera
            return None
        if sobre.get("d") != dueno or sobre.get("n") != nombre:
            return None                 # la fila no es de quien dice ser
        state = sobre.get("s")
        return state if isinstance(state, dict) else None

    def _cifrar_sitio(self, dueno: str, nombre: str, sitio: str) -> str:
        """El sitio también va cifrado: el archivo no dice en qué sitios tiene sesión nadie."""
        if not sitio:
            return ""
        sobre = json.dumps({"d": dueno, "n": nombre, "sitio": sitio})
        return self._f().encrypt(sobre.encode("utf-8")).decode("ascii")

    def _descifrar_sitio(self, cifrado: str, dueno: str, nombre: str) -> str:
        if not cifrado:
            return ""
        try:
            sobre = json.loads(self._f().decrypt(cifrado.encode("ascii")).decode("utf-8"))
        except Exception:  # noqa: BLE001 — otra SECRET_KEY, texto roto: no se sabe
            return ""
        if sobre.get("d") != dueno or sobre.get("n") != nombre or not isinstance(sobre.get("sitio"), str):
            return ""
        return sobre["sitio"]

    # --- el almacén ------------------------------------------------------------------
    def persistentes(self) -> bool:
        """¿Lo guardado sobrevive a un reinicio de Redis?"""
        return hay_donde_guardar(self._almacen, self._secreto)

    def _fila(self, dueno: str, nombre: str):
        with self._almacen.conexion() as con:
            return con.execute("SELECT cifrada, huella, actualizada, vence FROM sesiones "
                               "WHERE dueno = ? AND nombre = ?", (dueno, nombre)).fetchone()

    def _escribir(self, dueno: str, nombre: str, state: dict, cuando: int | None = None) -> bool:
        """`cuando`: de qué momento es el estado (la fecha con la que está en Redis)."""
        ahora = int(time.time())
        with self._almacen.conexion() as con:
            con.execute(
                "INSERT INTO sesiones (dueno, nombre, cifrada, huella, actualizada, vence, sitio) "
                "VALUES (?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT (dueno, nombre) DO UPDATE SET cifrada = excluded.cifrada, "
                "huella = excluded.huella, actualizada = excluded.actualizada, "
                "vence = excluded.vence, sitio = excluded.sitio",
                (dueno, nombre, self._cifrar(dueno, nombre, state), self._huella(state),
                 ahora if cuando is None else int(cuando), ahora + self._ttl,
                 self._cifrar_sitio(dueno, nombre, sitio_de(state))))
        return True

    def _reponer(self, owner: str, name: str, fila, ahora: int, *, pisar: bool) -> bool:
        """Lleva a Redis el original del almacén, con su fecha y el tiempo que le queda."""
        if fila["vence"] <= ahora:
            return False
        state = self._descifrar(fila["cifrada"], _dueno_h(owner), _slug(name))
        if state is None:
            return False
        return self._redis.save(owner, name, state, ttl_s=fila["vence"] - ahora,
                                solo_si_falta=not pisar, fecha=fila["actualizada"])

    def _borrar_fila(self, dueno: str, nombre: str) -> bool:
        with self._almacen.conexion() as con:
            return con.execute("DELETE FROM sesiones WHERE dueno = ? AND nombre = ?",
                               (dueno, nombre)).rowcount > 0

    # --- lo que usan las rutas -------------------------------------------------------
    def conciliar(self, owner: str, name: str) -> None:
        """Deja el almacén y Redis de acuerdo sobre esta sesión. Nunca lanza."""
        nombre = _slug(name)
        if not nombre or not self.persistentes():
            return
        dueno = _dueno_h(owner)
        try:
            en_redis, fecha = self._redis.load_con_fecha(owner, name)
            fila = self._fila(dueno, nombre)
            ahora = int(time.time())
            if en_redis is not None:
                if fila is None or fila["huella"] != self._huella(en_redis):
                    if (fila is not None and fecha is not None and fecha < fila["actualizada"]
                            and self._reponer(owner, name, fila, ahora, pisar=True)):
                        return                  # Redis volvió con una copia vieja: manda el almacén
                    self._escribir(dueno, nombre, en_redis, cuando=fecha)   # la de Redis es la nueva
                elif ahora + self._ttl - fila["vence"] > min(_RENOVAR_SI_FALTA_S, self._ttl // 4):
                    with self._almacen.conexion() as con:      # se usó: vive un tiempo más
                        con.execute("UPDATE sesiones SET vence = ? WHERE dueno = ? AND nombre = ?",
                                    (ahora + self._ttl, dueno, nombre))
                return
            if fila is None:
                return
            if fila["vence"] <= ahora:
                self._borrar_fila(dueno, nombre)
                return
            # Redis la perdió… o no contestó: se repone sin pisar lo que hubiera.
            self._reponer(owner, name, fila, ahora, pisar=False)
        except _ERRORES as e:
            log.warning("no se pudo conciliar una sesión guardada (%s)", type(e).__name__)

    def load(self, owner: str, name: str) -> dict | None:
        self.conciliar(owner, name)
        state = self._redis.load(owner, name)
        if state is not None or not self.persistentes():
            return state
        # Redis no contesta o no la tiene: del lado de la API alcanza con el original.
        nombre, dueno = _slug(name), _dueno_h(owner)
        if not nombre:
            return None
        try:
            fila = self._fila(dueno, nombre)
        except _ERRORES:
            return None
        if fila is None or fila["vence"] <= int(time.time()):
            return None
        return self._descifrar(fila["cifrada"], dueno, nombre)

    def save(self, owner: str, name: str, state: dict) -> bool:
        nombre = _slug(name)
        if not nombre or not isinstance(state, dict):
            return False
        try:
            if len(json.dumps(state)) > MAX_STATE_BYTES:
                return False
        except (TypeError, ValueError):
            return False
        ahora = int(time.time())
        en_redis = self._redis.save(owner, name, state, fecha=ahora)
        en_disco = False
        if self.persistentes():
            try:
                en_disco = self._escribir(_dueno_h(owner), nombre, state, cuando=ahora)
                self.purgar()       # de paso: las vencidas que nadie volvió a pedir
            except _ERRORES as e:
                log.warning("la sesión no se pudo guardar en el almacén (%s)", type(e).__name__)
        return en_redis or en_disco

    def delete(self, owner: str, name: str) -> bool:
        en_redis = self._redis.delete(owner, name)
        en_disco = False
        if _slug(name) and self.persistentes():
            try:
                en_disco = self._borrar_fila(_dueno_h(owner), _slug(name))
            except _ERRORES:
                pass
        return en_redis or en_disco

    def listar(self, owner: str) -> list[dict]:
        """Las sesiones del dueño: nombre, sitio, cuándo se guardó y cuándo vence. Nunca el
        estado. Las del almacén y, además, las que un trabajo dejó sólo en Redis (el worker no
        escribe en el disco). Lo más nuevo primero. No cambia nada."""
        ahora = int(time.time())
        filas: dict[str, dict] = {}
        if self.persistentes():
            dueno = _dueno_h(owner)
            try:
                with self._almacen.conexion() as con:
                    for f in con.execute("SELECT nombre, sitio, actualizada, vence FROM sesiones "
                                         "WHERE dueno = ? AND vence > ?", (dueno, ahora)):
                        sitio = self._descifrar_sitio(f["sitio"], dueno, f["nombre"])
                        filas[f["nombre"]] = {"nombre": f["nombre"], "sitio": sitio,
                                              "actualizada": f["actualizada"], "vence": f["vence"]}
            except _ERRORES as e:
                log.warning("no se pudieron listar las sesiones guardadas (%s)", type(e).__name__)
        for nombre in self._redis.nombres(owner):
            if nombre in filas:
                continue
            state, fecha = self._redis.load_con_fecha(owner, nombre)
            if state is None:
                continue
            queda = self._redis.queda(owner, nombre)
            filas[nombre] = {"nombre": nombre, "sitio": sitio_de(state), "actualizada": fecha,
                             "vence": None if queda is None else ahora + queda}
        return sorted(filas.values(), key=lambda f: (f["actualizada"] or 0, f["nombre"]), reverse=True)

    def purgar(self) -> int:
        """Borra del almacén las sesiones vencidas. Devuelve cuántas."""
        if not self.persistentes():
            return 0
        try:
            with self._almacen.conexion() as con:
                return con.execute("DELETE FROM sesiones WHERE vence <= ?",
                                   (int(time.time()),)).rowcount
        except _ERRORES:
            return 0
