"""Programados: un trabajo guardado que se repite solo.

Un programado es un pedido **sin secretos** más: cómo se llama, cada cuánto corre, si avisa
y adónde, qué líneas ignorar al comparar y si está activo. Vive en el almacén
(`app/almacen.py`), así que lo toca sólo la API.

- Lo que no se puede guardar (proxy, cookies, login, resolvedor de CAPTCHA, acciones con
  textos secretos) se rechaza diciendo cuál y qué usar en su lugar.
- El dueño va resumido, como en el resto del almacén. Lo de otro no existe.
- El webhook suele llevar un token en la dirección: se guarda cifrado con `SECRET_KEY`
  (sin ella no se puede poner uno) y nunca vuelve en una respuesta.

Cada cuánto (`cada`): `{"tipo": "horas", "n": 6}`, `{"tipo": "diario", "hora": "08:30"}` o
`{"tipo": "semanal", "dia": 0..6, "hora": "08:30"}` (0 = lunes). La hora es la de la zona del
servidor (`TZ`).
"""
from __future__ import annotations

import base64
import json
import re
import sqlite3
import time
import uuid
from datetime import datetime, timedelta

from .almacen import Almacen, AlmacenNoDisponible, resumen_dueno
from .historial import pedido_de
from .logging import get_logger
from .models import Sobre

log = get_logger("fisherboy.programados")

AVISAR = ("cambio", "siempre", "nunca")
FALLAS_MAX = 3                  # seguidas: a la tercera se pausa solo
_NOMBRE_MAX = 80
_IGNORAR_MAX, _IGNORAR_LARGO = 20, 200
_WEBHOOK_MAX = 2048
_HORAS_MAX = 24 * 365
_ID_RE = re.compile(r"^[0-9a-f]{32}$")
_HORA_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
_INFO_HKDF = b"fisherboy/programados/v1"
_ERRORES = (AlmacenNoDisponible, sqlite3.Error)
_MINUTOS = {"diario": 24 * 60, "semanal": 7 * 24 * 60}
# Lo que un programado no guarda, y qué usar en su lugar.
_EN_SU_LUGAR = {
    "proxy": "usá el proxy del servidor",
    "cookies": "usá una sesión guardada",
    "cookies_browser": "usá una sesión guardada",
    "login": "usá una sesión guardada",
    "captcha": "el resolvedor de CAPTCHA no se puede programar",
    "callback_url": "usá el webhook del programado",
    "actions": "las acciones no pueden llevar textos secretos ni scripts",
}
_COLUMNAS = ("id, nombre, pedido, cada, avisar, webhook, ignorar, activo, creado_en, proxima, "
             "en_curso, fallas, ultima_en, ultimo_estado, ultimo_cambio_en, sin_ver")


class Invalido(ValueError):
    """Lo que se quiso guardar está mal. El mensaje se le puede mostrar a la persona.
    `secretos`: los nombres de lo que el pedido traía y un programado no guarda."""

    def __init__(self, mensaje: str, secretos: list[str] | None = None) -> None:
        super().__init__(mensaje)
        self.secretos = secretos or []


class Lleno(Exception):
    """El dueño ya tiene todos los programados que su rol admite."""


def _ahora() -> int:
    return int(time.time())


# --------------------------------------------------------------------------- cada cuánto
def _minimo(minutos: int) -> str:
    if minutos % 60:
        return f"{minutos} minutos"
    return "1 hora" if minutos == 60 else f"{minutos // 60} horas"


def _entero(valor) -> bool:
    return isinstance(valor, int) and not isinstance(valor, bool)


def validar_cada(cada, min_minutos: int) -> dict:
    """`cada` con sólo lo que hace falta, o `Invalido` con el motivo."""
    if not isinstance(cada, dict):
        raise Invalido("Falta cada cuánto corre.")
    tipo = cada.get("tipo")
    if tipo == "horas":
        n = cada.get("n")
        if not _entero(n) or not 1 <= n <= _HORAS_MAX:
            raise Invalido("Cada cuántas horas: un número entero, de 1 en adelante.")
        limpio, minutos = {"tipo": "horas", "n": n}, n * 60
    elif tipo in _MINUTOS:
        hora = cada.get("hora")
        if not isinstance(hora, str) or not _HORA_RE.match(hora):
            raise Invalido("La hora va como HH:MM, de 00:00 a 23:59.")
        limpio, minutos = {"tipo": tipo, "hora": hora}, _MINUTOS[tipo]
        if tipo == "semanal":
            dia = cada.get("dia")
            if not _entero(dia) or not 0 <= dia <= 6:
                raise Invalido("El día de la semana va de 0 (lunes) a 6 (domingo).")
            limpio = {"tipo": tipo, "dia": dia, "hora": hora}
    else:
        raise Invalido("Cada cuánto: cada tantas horas, todos los días o un día de la semana.")
    if minutos < min_minutos:
        raise Invalido(f"El mínimo entre corridas es de {_minimo(min_minutos)}.")
    return limpio


def proxima(cada: dict, desde: int) -> int:
    """Cuándo le toca después de `desde` (segundos). `cada` ya validado."""
    if cada["tipo"] == "horas":
        return int(desde) + cada["n"] * 3600
    hora, minuto = (int(x) for x in cada["hora"].split(":"))
    ahora = datetime.fromtimestamp(int(desde))              # la hora del servidor
    toca = ahora.replace(hour=hora, minute=minuto, second=0, microsecond=0)
    paso = 1
    if cada["tipo"] == "semanal":
        toca += timedelta(days=(cada["dia"] - toca.weekday()) % 7)
        paso = 7
    if toca <= ahora:
        toca += timedelta(days=paso)
    return int(toca.timestamp())


# --------------------------------------------------------------------------- lo que se carga
def _pedido_sin_secretos(sobre: Sobre) -> dict:
    pedido, secretos = pedido_de(sobre)
    if secretos:
        detalle = "; ".join(f"{s} ({_EN_SU_LUGAR.get(s, 'no se puede programar')})" for s in secretos)
        raise Invalido(f"Un programado no guarda secretos. Sacá: {detalle}.", secretos)
    return pedido


def _limpiar(datos: dict, min_minutos: int, *, completo: bool) -> dict:
    """Los campos que vienen, validados. Con `completo`, los que faltan toman su valor de
    fábrica (y `nombre` y `cada` son obligatorios)."""
    out: dict = {}
    if completo or "nombre" in datos:
        nombre = datos.get("nombre")
        if not isinstance(nombre, str) or not nombre.strip() or len(nombre.strip()) > _NOMBRE_MAX:
            raise Invalido(f"El nombre es obligatorio (hasta {_NOMBRE_MAX} caracteres).")
        out["nombre"] = nombre.strip()
    if completo or "cada" in datos:
        out["cada"] = validar_cada(datos.get("cada"), min_minutos)
    if completo or "avisar" in datos:
        avisar = datos.get("avisar", "cambio") if completo else datos["avisar"]
        if avisar not in AVISAR:
            raise Invalido("Avisar: cuando cambia, siempre o nunca.")
        out["avisar"] = avisar
    if completo or "ignorar" in datos:
        ignorar = datos.get("ignorar", []) if completo else datos["ignorar"]
        if (not isinstance(ignorar, list) or len(ignorar) > _IGNORAR_MAX
                or any(not isinstance(t, str) or len(t) > _IGNORAR_LARGO for t in ignorar)):
            raise Invalido(f"Ignorar: hasta {_IGNORAR_MAX} textos de {_IGNORAR_LARGO} caracteres.")
        out["ignorar"] = [t.strip() for t in ignorar if t.strip()]
    if completo or "activo" in datos:
        activo = datos.get("activo", True) if completo else datos["activo"]
        if not isinstance(activo, bool):
            raise Invalido("Activo: sí o no.")
        out["activo"] = activo
    if datos.get("webhook") is not None:                    # None: no se toca
        webhook = datos["webhook"]
        if not isinstance(webhook, str) or len(webhook) > _WEBHOOK_MAX:
            raise Invalido("El webhook es una dirección web.")
        out["webhook"] = webhook.strip()
    return out


class Programados:
    def __init__(self, almacen: Almacen, secreto: str, *, min_minutos: int = 60) -> None:
        self._almacen = almacen
        self._secreto = secreto or ""
        self._min = int(min_minutos)
        self._fernet = None

    def disponible(self) -> bool:
        return self._almacen.disponible()

    # --- el webhook, cifrado -----------------------------------------------------------
    def _f(self):
        if self._fernet is None:
            from cryptography.fernet import Fernet
            from cryptography.hazmat.primitives import hashes
            from cryptography.hazmat.primitives.kdf.hkdf import HKDF
            derivada = HKDF(algorithm=hashes.SHA256(), length=32, salt=None,
                            info=_INFO_HKDF).derive(self._secreto.encode("utf-8"))
            self._fernet = Fernet(base64.urlsafe_b64encode(derivada))
        return self._fernet

    def _cifrar(self, dueno_h: str, prog_id: str, webhook: str) -> str:
        if not webhook:
            return ""
        if not self._secreto:
            raise Invalido("Para guardar un webhook el servidor necesita SECRET_KEY.")
        sobre = json.dumps({"d": dueno_h, "i": prog_id, "w": webhook})
        return self._f().encrypt(sobre.encode("utf-8")).decode("ascii")

    def _descifrar(self, cifrado: str, dueno_h: str, prog_id: str) -> str | None:
        if not cifrado or not self._secreto:
            return None
        try:
            sobre = json.loads(self._f().decrypt(cifrado.encode("ascii")).decode("utf-8"))
        except Exception:  # noqa: BLE001 — otra SECRET_KEY, texto roto: como si no estuviera
            return None
        if sobre.get("d") != dueno_h or sobre.get("i") != prog_id:
            return None                 # la fila no es de quien dice ser
        webhook = sobre.get("w")
        return webhook if isinstance(webhook, str) and webhook else None

    # --- leer --------------------------------------------------------------------------
    def _vista(self, f, dueno_h: str) -> dict:
        pedido = json.loads(f["pedido"])
        activo = bool(f["activo"])
        return {
            "id": f["id"], "nombre": f["nombre"], "url": pedido.get("url", ""), "pedido": pedido,
            "cada": json.loads(f["cada"]), "avisar": f["avisar"],
            # Sólo si hay o no: la dirección no sale nunca.
            "webhook": self._descifrar(f["webhook"], dueno_h, f["id"]) is not None,
            "ignorar": json.loads(f["ignorar"]), "activo": activo,
            "estado": "activo" if activo else "con_fallas" if f["fallas"] >= FALLAS_MAX else "pausado",
            "creado_en": f["creado_en"], "proxima": f["proxima"], "en_curso": bool(f["en_curso"]),
            "fallas": f["fallas"], "ultima_en": f["ultima_en"], "ultimo_estado": f["ultimo_estado"],
            "ultimo_cambio_en": f["ultimo_cambio_en"], "sin_ver": f["sin_ver"]}

    def _una(self, con, dueno_h: str, prog_id: str, columnas: str = _COLUMNAS):
        if not _ID_RE.match(prog_id or ""):
            return None
        return con.execute(f"SELECT {columnas} FROM programados WHERE id = ? AND dueno = ?",
                           (prog_id, dueno_h)).fetchone()

    def listar(self, dueno: str) -> list[dict]:
        """Los programados del dueño, lo más nuevo primero."""
        dueno_h = resumen_dueno(dueno)
        try:
            with self._almacen.conexion() as con:
                filas = con.execute(f"SELECT {_COLUMNAS} FROM programados WHERE dueno = ? "
                                    "ORDER BY creado_en DESC, rowid DESC", (dueno_h,)).fetchall()
        except _ERRORES:
            return []
        return [self._vista(f, dueno_h) for f in filas]

    def leer(self, dueno: str, prog_id: str) -> dict | None:
        dueno_h = resumen_dueno(dueno)
        try:
            with self._almacen.conexion() as con:
                f = self._una(con, dueno_h, prog_id)
        except _ERRORES:
            return None
        return None if f is None else self._vista(f, dueno_h)

    def webhook_de(self, dueno: str, prog_id: str) -> str | None:
        """La dirección del webhook, para avisar. No va a ninguna respuesta."""
        dueno_h = resumen_dueno(dueno)
        try:
            with self._almacen.conexion() as con:
                f = self._una(con, dueno_h, prog_id, "webhook")
        except _ERRORES:
            return None
        return None if f is None else self._descifrar(f["webhook"], dueno_h, prog_id)

    def corridas(self, dueno: str, prog_id: str, limite: int = 200) -> list[dict] | None:
        """Las últimas corridas, lo más nuevo primero. None si no es suyo o no está."""
        try:
            with self._almacen.conexion() as con:
                if self._una(con, resumen_dueno(dueno), prog_id, "id") is None:
                    return None
                filas = con.execute(
                    "SELECT job_id, cuando, estado, cambio, resumen FROM corridas "
                    "WHERE programado = ? ORDER BY cuando DESC, rowid DESC LIMIT ?",
                    (prog_id, int(limite))).fetchall()
        except _ERRORES:
            return None
        return [{"job_id": f["job_id"], "cuando": f["cuando"], "estado": f["estado"],
                 "cambio": bool(f["cambio"]), "resumen": json.loads(f["resumen"] or "{}")}
                for f in filas]

    def sin_ver(self, dueno: str) -> int:
        """Cuántos cambios hubo que el dueño todavía no miró (el número del menú)."""
        try:
            with self._almacen.conexion() as con:
                return int(con.execute("SELECT COALESCE(SUM(sin_ver), 0) FROM programados "
                                       "WHERE dueno = ?", (resumen_dueno(dueno),)).fetchone()[0])
        except _ERRORES:
            return 0

    def marcar_visto(self, dueno: str, prog_id: str) -> bool:
        if not _ID_RE.match(prog_id or ""):
            return False
        try:
            with self._almacen.conexion() as con:
                return con.execute("UPDATE programados SET sin_ver = 0 WHERE id = ? AND dueno = ?",
                                   (prog_id, resumen_dueno(dueno))).rowcount > 0
        except _ERRORES:
            return False

    # --- escribir ----------------------------------------------------------------------
    def crear(self, dueno: str, rol: str, datos: dict, sobre: Sobre, *, tope: int) -> dict:
        """Guarda un programado nuevo. `sobre` es el pedido ya pasado por la puerta de
        admisión; `tope`, cuántos admite el rol. Lanza `Invalido`, `Lleno` o
        `AlmacenNoDisponible`."""
        limpio = _limpiar(datos, self._min, completo=True)
        pedido = _pedido_sin_secretos(sobre)
        dueno_h, prog_id, ahora = resumen_dueno(dueno), uuid.uuid4().hex, _ahora()
        webhook = self._cifrar(dueno_h, prog_id, limpio.get("webhook", ""))
        with self._almacen.conexion() as con:
            con.execute("BEGIN IMMEDIATE")      # contar y agregar, sin que otro se cuele en el medio
            cuantos = con.execute("SELECT COUNT(*) FROM programados WHERE dueno = ?",
                                  (dueno_h,)).fetchone()[0]
            if cuantos >= int(tope):
                raise Lleno()
            con.execute(
                "INSERT INTO programados (id, dueno, rol, nombre, pedido, cada, avisar, webhook, "
                "ignorar, activo, creado_en, proxima) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (prog_id, dueno_h, rol, limpio["nombre"], json.dumps(pedido, ensure_ascii=False),
                 json.dumps(limpio["cada"]), limpio["avisar"], webhook,
                 json.dumps(limpio["ignorar"], ensure_ascii=False), int(limpio["activo"]), ahora,
                 proxima(limpio["cada"], ahora)))
            return self._vista(self._una(con, dueno_h, prog_id), dueno_h)

    def cambiar(self, dueno: str, prog_id: str, datos: dict, sobre: Sobre | None = None) -> dict | None:
        """Cambia lo que venga en `datos` (y el pedido, si viene `sobre`). None si no es suyo
        o no está. Lanza `Invalido`."""
        limpio = _limpiar(datos, self._min, completo=False)
        pedido = None if sobre is None else _pedido_sin_secretos(sobre)
        dueno_h, ahora = resumen_dueno(dueno), _ahora()
        try:
            with self._almacen.conexion() as con:
                f = self._una(con, dueno_h, prog_id)
                if f is None:
                    return None
                cambios: dict = {}
                if "nombre" in limpio:
                    cambios["nombre"] = limpio["nombre"]
                if "avisar" in limpio:
                    cambios["avisar"] = limpio["avisar"]
                if "ignorar" in limpio:
                    cambios["ignorar"] = json.dumps(limpio["ignorar"], ensure_ascii=False)
                if "webhook" in limpio:
                    cambios["webhook"] = self._cifrar(dueno_h, prog_id, limpio["webhook"])
                if pedido is not None:
                    cambios["pedido"] = json.dumps(pedido, ensure_ascii=False)
                cada = limpio.get("cada", json.loads(f["cada"]))
                reanuda = limpio.get("activo") is True and not f["activo"]
                if "cada" in limpio:
                    cambios["cada"] = json.dumps(cada)
                if "activo" in limpio:
                    cambios["activo"] = int(limpio["activo"])
                if reanuda:
                    cambios["fallas"] = 0       # arranca de cero, y de ahora: no corre lo perdido
                if "cada" in limpio or reanuda:
                    cambios["proxima"] = proxima(cada, ahora)
                if cambios:
                    con.execute(f"UPDATE programados SET {', '.join(c + ' = ?' for c in cambios)} "
                                "WHERE id = ? AND dueno = ?", (*cambios.values(), prog_id, dueno_h))
                return self._vista(self._una(con, dueno_h, prog_id), dueno_h)
        except _ERRORES:
            return None

    def borrar(self, dueno: str, prog_id: str) -> bool:
        """Borra el programado y sus corridas (los resultados quedan en el historial)."""
        if not _ID_RE.match(prog_id or ""):
            return False
        try:
            with self._almacen.conexion() as con:
                hecho = con.execute("DELETE FROM programados WHERE id = ? AND dueno = ?",
                                    (prog_id, resumen_dueno(dueno))).rowcount > 0
                if hecho:
                    con.execute("DELETE FROM corridas WHERE programado = ?", (prog_id,))
                return hecho
        except _ERRORES:
            return False
