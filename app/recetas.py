"""La biblioteca de recetas del agente: las de cada dueño, en el almacén.

Una receta es lo que `POST /api/agent/start` recibe en `receta` (ver docs/AGENT.md), más un
nombre y la dirección donde arranca. Se valida con el mismo validador que al arrancar una
sesión, así lo que se guarda después corre.

No lleva secretos: un paso de clave nombra el secreto (`{{secret:clave}}`) y el valor se carga
al correrla. Un texto secreto escrito a mano no se guarda.
"""
from __future__ import annotations

import json
import re
import sqlite3
import time
import uuid
from urllib.parse import urlsplit

from .almacen import Almacen, AlmacenNoDisponible, resumen_dueno
from .net import recipe

RECETAS_MAX = 200               # por dueño, salvo que el entorno diga otra cosa
RECETA_MAX_BYTES = 64 * 1024    # la receta entera, en JSON
_NOMBRE_MAX = 80
_URL_MAX = 2000
_DOMINIOS_MAX = 20

_ID_RE = re.compile(r"^[0-9a-f]{32}$")
_DOMINIO_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)*$")
_SOLO_UN_SECRETO = re.compile(r"\{\{secret:[A-Za-z0-9_]+\}\}")
_ERRORES = (AlmacenNoDisponible, sqlite3.Error)
_NS = 1_000_000_000             # las fechas se guardan en nanosegundos y salen en segundos
_COLUMNAS = "id, nombre, sitio, url, dominios, pasos, creada_en, cambiada_en"


class Llena(ValueError):
    """El dueño ya tiene tantas recetas como el tope."""


def _nombre(valor) -> str:
    if not isinstance(valor, str) or not valor.strip() or len(valor.strip()) > _NOMBRE_MAX:
        raise ValueError(f"El nombre es obligatorio (hasta {_NOMBRE_MAX} caracteres).")
    return valor.strip()


def _url(valor) -> tuple[str, str]:
    """(dirección, sitio)."""
    url = valor.strip() if isinstance(valor, str) else ""
    partes = urlsplit(url) if url else None
    if (partes is None or partes.scheme not in ("http", "https") or not partes.hostname
            or len(url) > _URL_MAX):
        raise ValueError("La dirección donde arranca tiene que ser http:// o https://.")
    return url, partes.hostname.lower()


def _dominios(valor) -> list[str]:
    if valor is None:
        return []
    if not isinstance(valor, list) or len(valor) > _DOMINIOS_MAX:
        raise ValueError(f"Los dominios van en una lista (hasta {_DOMINIOS_MAX}).")
    out: list[str] = []
    for d in valor:
        d = str(d).strip().lower() if isinstance(d, str) else ""
        if not _DOMINIO_RE.fullmatch(d):
            raise ValueError("Los dominios son nombres como ejemplo.com (sin * ni direcciones).")
        if d not in out:
            out.append(d)
    return out


def _pasos(valor) -> list[dict]:
    if valor is None:
        raise ValueError("La receta tiene que ser una lista de pasos.")
    pasos = recipe.validar_receta(valor)
    for i, paso in enumerate(pasos):
        if paso.get("secret") and "text" in paso and not _SOLO_UN_SECRETO.fullmatch(str(paso["text"])):
            raise ValueError(f"Paso #{i + 1}: un texto secreto no se guarda en la receta. Poné "
                             "{{secret:nombre}} y cargá el valor al correrla.")
    if len(json.dumps(pasos, ensure_ascii=False).encode("utf-8")) > RECETA_MAX_BYTES:
        raise ValueError(f"La receta pasa de {RECETA_MAX_BYTES // 1024} KB.")
    return pasos


def _limpiar(datos: dict, *, completo: bool) -> dict:
    """Lo que vino, revisado. ValueError con un texto para la persona."""
    if not isinstance(datos, dict):
        raise ValueError("Se esperaba un objeto con nombre, url y pasos.")
    out: dict = {}
    if completo or "nombre" in datos:
        out["nombre"] = _nombre(datos.get("nombre"))
    if completo or "url" in datos:
        out["url"], out["sitio"] = _url(datos.get("url"))
    if completo or "dominios" in datos:
        out["dominios"] = _dominios(datos.get("dominios"))
    if completo or "pasos" in datos:
        out["pasos"] = _pasos(datos.get("pasos"))
    return out


class Recetas:
    def __init__(self, almacen: Almacen, *, maximo: int = RECETAS_MAX) -> None:
        self._almacen = almacen
        self.maximo = max(1, int(maximo))

    def disponible(self) -> bool:
        return self._almacen.disponible()

    @staticmethod
    def _vista(f, *, con_pasos: bool = True) -> dict:
        pasos = json.loads(f["pasos"])
        d = {"id": f["id"], "nombre": f["nombre"], "sitio": f["sitio"], "url": f["url"],
             "dominios": json.loads(f["dominios"]), "n_pasos": len(pasos),
             "creada_en": f["creada_en"] // _NS, "cambiada_en": f["cambiada_en"] // _NS}
        if con_pasos:
            d["pasos"] = pasos
        return d

    @staticmethod
    def _una(con, dueno_h: str, receta_id: str):
        if not _ID_RE.match(receta_id or ""):
            return None
        return con.execute(f"SELECT {_COLUMNAS} FROM recetas WHERE id = ? AND dueno = ?",
                           (receta_id, dueno_h)).fetchone()

    # --- leer --------------------------------------------------------------------------
    def listar(self, dueno: str) -> list[dict]:
        """Las del dueño, la cambiada más hace poco primero. Sin los pasos."""
        try:
            with self._almacen.conexion() as con:
                filas = con.execute(f"SELECT {_COLUMNAS} FROM recetas WHERE dueno = ? "
                                    "ORDER BY cambiada_en DESC, rowid DESC",
                                    (resumen_dueno(dueno),)).fetchall()
        except _ERRORES:
            return []
        return [self._vista(f, con_pasos=False) for f in filas]

    def leer(self, dueno: str, receta_id: str) -> dict | None:
        try:
            with self._almacen.conexion() as con:
                f = self._una(con, resumen_dueno(dueno), receta_id)
        except _ERRORES:
            return None
        return None if f is None else self._vista(f)

    # --- escribir ----------------------------------------------------------------------
    def crear(self, dueno: str, datos: dict) -> dict:
        """Guarda una receta nueva. ValueError si algo no va (o llegó al tope);
        `AlmacenNoDisponible` si no hay dónde."""
        limpio = _limpiar(datos, completo=True)
        dueno_h, receta_id = resumen_dueno(dueno), uuid.uuid4().hex
        ahora = time.time_ns()      # en nanosegundos: ordena aunque se creen dos en el mismo segundo
        with self._almacen.conexion() as con:
            con.execute("BEGIN IMMEDIATE")      # contar y agregar, sin que otro se cuele
            hay = con.execute("SELECT COUNT(*) FROM recetas WHERE dueno = ?", (dueno_h,)).fetchone()[0]
            if hay >= self.maximo:
                raise Llena(f"Ya tenés {hay} recetas: el tope es {self.maximo}. Borrá alguna.")
            con.execute(f"INSERT INTO recetas ({_COLUMNAS}, dueno) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (receta_id, limpio["nombre"], limpio["sitio"], limpio["url"],
                         json.dumps(limpio["dominios"]), json.dumps(limpio["pasos"], ensure_ascii=False),
                         ahora, ahora, dueno_h))
            return self._vista(self._una(con, dueno_h, receta_id))

    def cambiar(self, dueno: str, receta_id: str, datos: dict) -> dict | None:
        """Cambia lo que vino. None si no es suya o no está."""
        limpio = _limpiar(datos, completo=False)
        dueno_h = resumen_dueno(dueno)
        with self._almacen.conexion() as con:
            if self._una(con, dueno_h, receta_id) is None:
                return None
            cambios = {k: (json.dumps(v, ensure_ascii=False) if k in ("dominios", "pasos") else v)
                       for k, v in limpio.items()}
            cambios["cambiada_en"] = time.time_ns()
            sets = ", ".join(f"{k} = ?" for k in cambios)
            con.execute(f"UPDATE recetas SET {sets} WHERE id = ? AND dueno = ?",
                        (*cambios.values(), receta_id, dueno_h))
            return self._vista(self._una(con, dueno_h, receta_id))

    def borrar(self, dueno: str, receta_id: str) -> bool:
        if not _ID_RE.match(receta_id or ""):
            return False
        with self._almacen.conexion() as con:
            return con.execute("DELETE FROM recetas WHERE id = ? AND dueno = ?",
                               (receta_id, resumen_dueno(dueno))).rowcount > 0
