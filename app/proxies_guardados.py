"""Los proxies que guarda cada dueño, cifrados en el almacén.

La dirección de un proxy lleva usuario y clave, así que va como las sesiones guardadas: Fernet
con una clave derivada de `SECRET_KEY`, y adentro de lo cifrado de quién es y cómo se llama
(copiar una fila a otro dueño en el archivo no sirve). A la vista quedan el nombre que le puso
la persona y el dueño resumido.

Una vez guardado, el proxy no vuelve a salir entero: la lista muestra servidor y puerto, y
para usarlo se manda `guardado:<nombre>` en lugar de la dirección (`resolver`). Así sirve en
cualquier lado que acepte un proxy, sin que la clave viaje de nuevo al navegador.
"""
from __future__ import annotations

import base64
import json
import sqlite3
import time
import uuid
from urllib.parse import urlsplit

from .almacen import Almacen, AlmacenNoDisponible, resumen_dueno
from .sesiones_guardadas import hay_donde_guardar

PREFIJO = "guardado:"
PROXIES_MAX = 50                # por dueño
_NOMBRE_MAX = 60
_URL_MAX = 2000
_INFO_HKDF = b"fisherboy/proxies-guardados/v1"
_ERRORES = (AlmacenNoDisponible, sqlite3.Error)


class Lleno(ValueError):
    """El dueño ya tiene tantos proxies como el tope."""


def _nombre(valor) -> str:
    nombre = " ".join(valor.split()) if isinstance(valor, str) else ""
    if not nombre or len(nombre) > _NOMBRE_MAX:
        raise ValueError(f"Poné un nombre para el proxy (hasta {_NOMBRE_MAX} caracteres).")
    return nombre


def a_la_vista(url: str) -> dict:
    """Lo que se puede mostrar de un proxy: el tipo, el servidor y si lleva usuario."""
    partes = urlsplit(url)
    host = partes.hostname or ""
    if ":" in host:
        host = f"[{host}]"
    return {"tipo": partes.scheme, "servidor": f"{host}:{partes.port}" if partes.port else host,
            "con_usuario": bool(partes.username)}


class ProxiesGuardados:
    def __init__(self, almacen: Almacen, secreto: str, *, maximo: int = PROXIES_MAX) -> None:
        self._almacen = almacen
        self._secreto = secreto or ""
        self.maximo = maximo
        self._fernet = None

    def disponible(self) -> bool:
        """Hace falta dónde guardar (`DATA_DIR`) y con qué cifrar (`SECRET_KEY`)."""
        return hay_donde_guardar(self._almacen, self._secreto)

    # --- cifrado -----------------------------------------------------------------------
    def _f(self):
        if self._fernet is None:
            from cryptography.fernet import Fernet
            from cryptography.hazmat.primitives import hashes
            from cryptography.hazmat.primitives.kdf.hkdf import HKDF
            derivada = HKDF(algorithm=hashes.SHA256(), length=32, salt=None,
                            info=_INFO_HKDF).derive(self._secreto.encode("utf-8"))
            self._fernet = Fernet(base64.urlsafe_b64encode(derivada))
        return self._fernet

    def _cifrar(self, dueno_h: str, nombre: str, url: str) -> str:
        sobre = json.dumps({"d": dueno_h, "n": nombre, "u": url})
        return self._f().encrypt(sobre.encode("utf-8")).decode("ascii")

    def _descifrar(self, fila, dueno_h: str) -> str | None:
        try:
            sobre = json.loads(self._f().decrypt(fila["cifrada"].encode("ascii")).decode("utf-8"))
        except Exception:  # noqa: BLE001 — otra SECRET_KEY o texto roto: no se puede leer
            return None
        if sobre.get("d") != dueno_h or sobre.get("n") != fila["nombre"]:
            return None
        return sobre.get("u") if isinstance(sobre.get("u"), str) else None

    def _vista(self, fila, dueno_h: str) -> dict:
        url = self._descifrar(fila, dueno_h)
        d = {"id": fila["id"], "nombre": fila["nombre"], "guardado_en": fila["guardado_en"],
             "legible": url is not None}
        return {**d, **a_la_vista(url)} if url is not None else d

    # --- uso ---------------------------------------------------------------------------
    def listar(self, dueno: str) -> list[dict]:
        """Los del dueño, por nombre. Uno guardado con otra `SECRET_KEY` sale con
        `legible: False`, para poder borrarlo."""
        if not self.disponible():
            return []
        dueno_h = resumen_dueno(dueno)
        try:
            with self._almacen.conexion() as con:
                filas = con.execute("SELECT * FROM proxies WHERE dueno = ? "
                                    "ORDER BY nombre COLLATE NOCASE", (dueno_h,)).fetchall()
        except _ERRORES:
            return []
        return [self._vista(f, dueno_h) for f in filas]

    def guardar(self, dueno: str, nombre, url: str) -> dict:
        """Guarda uno, o cambia el que ya tenía ese nombre. La dirección llega revisada por la
        ruta. ValueError si el nombre no va; `AlmacenNoDisponible` si no hay dónde."""
        nombre = _nombre(nombre)
        if not url or len(url) > _URL_MAX:
            raise ValueError("Falta la dirección del proxy, o es demasiado larga.")
        if not self.disponible():
            raise AlmacenNoDisponible(self._almacen.ruta)
        dueno_h = resumen_dueno(dueno)
        with self._almacen.conexion() as con:
            con.execute("BEGIN IMMEDIATE")          # contar y agregar, sin que otro se cuele
            hay = con.execute("SELECT id, nombre FROM proxies WHERE dueno = ? AND nombre = ? "
                              "COLLATE NOCASE", (dueno_h, nombre)).fetchone()
            if hay is None:
                n = con.execute("SELECT COUNT(*) FROM proxies WHERE dueno = ?",
                                (dueno_h,)).fetchone()[0]
                if n >= self.maximo:
                    raise Lleno(f"Ya tenés {n} proxies guardados: el tope es {self.maximo}. "
                                "Borrá alguno.")
            con.execute("INSERT OR REPLACE INTO proxies (id, dueno, nombre, cifrada, guardado_en) "
                        "VALUES (?, ?, ?, ?, ?)",
                        (hay["id"] if hay else uuid.uuid4().hex, dueno_h, nombre,
                         self._cifrar(dueno_h, nombre, url), int(time.time())))
            fila = con.execute("SELECT * FROM proxies WHERE dueno = ? AND nombre = ?",
                               (dueno_h, nombre)).fetchone()
            return self._vista(fila, dueno_h)

    def borrar(self, dueno: str, proxy_id: str) -> bool:
        with self._almacen.conexion() as con:
            return con.execute("DELETE FROM proxies WHERE id = ? AND dueno = ?",
                               (str(proxy_id), resumen_dueno(dueno))).rowcount > 0

    def resolver(self, dueno: str | None, valor: str) -> str:
        """La dirección real de `guardado:<nombre>`; cualquier otro valor vuelve igual.
        ValueError si ese dueño no tiene uno con ese nombre."""
        if not valor.lower().startswith(PREFIJO):
            return valor
        nombre = " ".join(valor[len(PREFIJO):].split())
        fila = None
        dueno_h = resumen_dueno(dueno or "")
        if dueno and self.disponible():
            try:
                with self._almacen.conexion() as con:
                    fila = con.execute("SELECT * FROM proxies WHERE dueno = ? AND nombre = ? "
                                       "COLLATE NOCASE", (dueno_h, nombre)).fetchone()
            except _ERRORES:
                fila = None
        url = self._descifrar(fila, dueno_h) if fila is not None else None
        if url is None:
            raise ValueError(f"no tenés un proxy guardado con el nombre «{nombre[:_NOMBRE_MAX]}»")
        return url
