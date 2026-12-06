"""Los vínculos de la extensión de Chrome: el permiso que cada navegador recibe al vincularse.

Un vínculo es una fila en el almacén (de quién es, con qué rol, cómo se llama) y un token que
se queda la extensión: `fbx_<cuerpo>.<firma>`. El cuerpo dice el vínculo, el dueño, el rol y
cuándo vence; la firma es un HMAC con una clave derivada de `SECRET_KEY` (sólo para esto).

El token sirve sólo en las rutas de la extensión (`/api/extension/...`): la identidad de
siempre (`auth.identity_from_request`) no lo reconoce. Y para valer, además de la firma y la
fecha, la fila tiene que seguir ahí con el mismo dueño y el mismo rol: revocar es borrarla.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import re
import sqlite3
import time
import uuid
from dataclasses import dataclass

from .almacen import Almacen, AlmacenNoDisponible, resumen_dueno

PREFIJO = "fbx_"
NOMBRE_MAX = 60
# Navegadores vinculados a la vez por dueño (los vencidos no cuentan).
VINCULOS_MAX = 20
_QUIEN_MAX = 80
_TOKEN_MAX = 4096
_INFO_HKDF = b"fisherboy/extension/v1"
_ORDEN = {"humano": 0, "angel": 1, "dios": 2}
_ID_RE = re.compile(r"^[0-9a-f]{32}$")
_ERRORES = (AlmacenNoDisponible, sqlite3.Error)
_DIA = 86_400


@dataclass(frozen=True)
class Vinculo:
    id: str
    dueno: str      # el de verdad (p:<sub>, o el rol): con él se encolan los trabajos
    rol: str
    nombre: str
    vence: int      # segundos


def _b64e(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode("ascii")


def _b64d(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def nombre_valido(valor) -> str:
    if not isinstance(valor, str) or not valor.strip() or len(valor.strip()) > NOMBRE_MAX:
        raise ValueError(f"Poné un nombre para este navegador (hasta {NOMBRE_MAX} caracteres).")
    return valor.strip()


class TopeVinculos(Exception):
    """El dueño ya tiene VINCULOS_MAX vínculos vigentes."""


class Vinculos:
    def __init__(self, almacen: Almacen, secreto: str, *, dias: int, reloj=time.time) -> None:
        self._almacen = almacen
        self._secreto = secreto or ""
        self._dias = max(1, int(dias))
        self._reloj = reloj
        self._clave_cache: bytes | None = None

    # --- la firma ----------------------------------------------------------------------
    def _clave(self) -> bytes:
        if self._clave_cache is None:
            from cryptography.hazmat.primitives import hashes
            from cryptography.hazmat.primitives.kdf.hkdf import HKDF
            self._clave_cache = HKDF(algorithm=hashes.SHA256(), length=32, salt=None,
                                     info=_INFO_HKDF).derive(self._secreto.encode("utf-8"))
        return self._clave_cache

    def _firma(self, cuerpo: str) -> str:
        return _b64e(hmac.new(self._clave(), cuerpo.encode("ascii"), hashlib.sha256).digest())

    def _ahora(self) -> int:
        return int(self._reloj())

    # --- consultas ---------------------------------------------------------------------
    def disponible(self) -> bool:
        """¿Hay dónde guardar los vínculos y con qué firmarlos? Nunca lanza."""
        return bool(self._secreto) and self._almacen.disponible()

    def crear(self, dueno: str, rol: str, nombre: str, quien: str) -> tuple[str, dict]:
        """(token, fila). El token se devuelve una sola vez: no se guarda."""
        nombre = nombre_valido(nombre)
        ahora = self._ahora()
        fila = {"id": uuid.uuid4().hex, "nombre": nombre, "creado": ahora,
                "vence": ahora + self._dias * _DIA}
        with self._almacen.conexion() as con:
            con.execute("DELETE FROM vinculos WHERE vence_en <= ?", (ahora,))
            (n,) = con.execute("SELECT COUNT(*) FROM vinculos WHERE dueno = ?",
                               (resumen_dueno(dueno),)).fetchone()
            if n >= VINCULOS_MAX:
                raise TopeVinculos
            con.execute("INSERT INTO vinculos (id, dueno, rol, nombre, quien, creado_en, vence_en)"
                        " VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (fila["id"], resumen_dueno(dueno), rol, nombre, (quien or "")[:_QUIEN_MAX],
                         ahora, fila["vence"]))
        datos = {"v": fila["id"], "d": dueno, "r": rol, "e": fila["vence"]}
        cuerpo = PREFIJO + _b64e(json.dumps(datos, separators=(",", ":")).encode("utf-8"))
        return f"{cuerpo}.{self._firma(cuerpo)}", fila

    def verificar(self, token) -> Vinculo | None:
        """El vínculo del token, o None si no vale (roto, firmado con otra clave, vencido,
        revocado, o con otro dueño o rol que la fila). Nunca lanza."""
        # Sólo ASCII: una cabecera llega como latin-1, y con otras letras la firma ni se calcula.
        if (not isinstance(token, str) or not token.isascii() or not token.startswith(PREFIJO)
                or len(token) > _TOKEN_MAX or token.count(".") != 1 or not self._secreto):
            return None
        cuerpo, firma = token.split(".")
        if not hmac.compare_digest(firma, self._firma(cuerpo)):
            return None
        try:
            datos = json.loads(_b64d(cuerpo[len(PREFIJO):]))
            id_, dueno, rol, vence = datos["v"], datos["d"], datos["r"], datos["e"]
        except (ValueError, KeyError, TypeError, binascii.Error):
            return None
        if (not isinstance(id_, str) or not _ID_RE.fullmatch(id_) or not isinstance(dueno, str)
                or rol not in _ORDEN or not isinstance(vence, int) or vence <= self._ahora()):
            return None
        try:
            with self._almacen.conexion() as con:
                fila = con.execute("SELECT nombre FROM vinculos WHERE id = ? AND dueno = ? AND "
                                   "rol = ? AND vence_en > ?",
                                   (id_, resumen_dueno(dueno), rol, self._ahora())).fetchone()
        except _ERRORES:
            return None
        if fila is None:
            return None
        return Vinculo(id=id_, dueno=dueno, rol=rol, nombre=fila["nombre"], vence=vence)

    def listar(self, dueno: str, *, todos: bool = False) -> list[dict]:
        """Los vínculos vigentes del dueño (o de todos, con quién los hizo), más nuevos primero."""
        sql = "SELECT id, nombre, quien, creado_en, vence_en FROM vinculos WHERE vence_en > ?"
        args: tuple = (self._ahora(),)
        if not todos:
            sql += " AND dueno = ?"
            args += (resumen_dueno(dueno),)
        with self._almacen.conexion() as con:
            filas = con.execute(sql + " ORDER BY creado_en DESC, id", args).fetchall()
        out = []
        for f in filas:
            d = {"id": f["id"], "nombre": f["nombre"], "creado": f["creado_en"],
                 "vence": f["vence_en"]}
            if todos:
                d["quien"] = f["quien"]
            out.append(d)
        return out

    def revocar(self, dueno: str, id_: str, *, es_dios: bool = False) -> bool:
        """Borra el vínculo. Uno ajeno sólo lo borra `dios`; si no, es como si no existiera."""
        if not isinstance(id_, str) or not _ID_RE.fullmatch(id_):
            return False
        with self._almacen.conexion() as con:
            if es_dios:
                cur = con.execute("DELETE FROM vinculos WHERE id = ?", (id_,))
            else:
                cur = con.execute("DELETE FROM vinculos WHERE id = ? AND dueno = ?",
                                  (id_, resumen_dueno(dueno)))
            return cur.rowcount > 0

    def bajar_rol(self, dueno: str, rol: str) -> int:
        """Si el dueño entra ahora con un rol más bajo, borra los vínculos que hizo con uno
        más alto: la extensión no puede seguir con permisos que la persona ya no tiene."""
        if rol not in _ORDEN:
            return 0
        altos = [r for r, n in _ORDEN.items() if n > _ORDEN[rol]]
        if not altos:
            return 0
        marcas = ",".join("?" * len(altos))
        with self._almacen.conexion() as con:
            cur = con.execute(f"DELETE FROM vinculos WHERE dueno = ? AND rol IN ({marcas})",
                              (resumen_dueno(dueno), *altos))
            return cur.rowcount
