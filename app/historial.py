"""El historial: lo que Fisherboy scrapeó, guardado para volver a verlo.

Un trabajo vive 24 horas en Redis. Acá queda una fila por trabajo terminado en el almacén
(`app/almacen.py`), con lo que hace falta para volver a ver el resultado, bajarlo, relanzarlo
y borrarlo. Lo escribe sólo la API: ver `app/recolector.py` para cómo llega desde el worker.

Qué se guarda y qué no:
- El resultado es `Sobre.public_dump()`: lo mismo que ya recibió la persona (ya pasó por la
  anonimización y no trae los secretos del pedido). Va comprimido.
- El pedido, para «volver a lanzar», se arma con una lista de LO QUE SÍ se guarda. De los
  secretos (proxy, cookies, claves) sólo queda el nombre, para pedirlos de nuevo.
- Las acciones de navegador se guardan pasadas por el redactor de siempre: los clics y las
  esperas quedan, lo marcado como secreto no.
- El dueño va resumido (hash), y cada consulta filtra por él: lo de otro no existe.
- Una sesión de agente también deja su fila (`guardar_agente`): la dirección, el resumen, los
  pasos y los archivos que bajó. Sin la traza, ni las variables, ni los secretos.

Sin almacén todo contesta vacío y nada se rompe.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import time
import uuid
import zlib
from datetime import UTC, datetime, timedelta

from .almacen import Almacen, AlmacenNoDisponible, resumen_dueno
from .fetchers.actions import redact
from .logging import get_logger
from .models import JobStatus, OutputFormat, PrivacyMode, Rol, Sobre

log = get_logger("fisherboy.historial")

CARPETA = "historial"                   # dentro de DATA_DIR: las capturas y PDF de cada trabajo
_ERRORES = (AlmacenNoDisponible, sqlite3.Error, OSError)
_ID_RE = re.compile(r"^[0-9a-zA-Z_-]{1,64}$")
_ARCHIVO_RE = re.compile(r"^[\w][\w.-]{0,119}$", re.ASCII)

# Del pedido se guarda esto y nada más (lo demás de `meta` es resultado o es secreto).
_OPCIONES = ("tier_hint", "sin_js", "crawl_depth", "max_pages", "paginate", "crawl_scope",
             "capture_api", "social", "max_posts", "tarantula", "extract_schema", "session", "archivada")
# Valores que equivalen a no haberlo pedido: no hace falta guardarlos.
_POR_DEFECTO = {"crawl_depth": 0, "max_pages": 1, "crawl_scope": "domain"}
# Secretos: sólo queda el nombre. (nombre que ve la persona, claves de meta que lo delatan)
_SECRETOS = (("proxy", ("proxy",)), ("captcha", ("captcha_api_url", "captcha_api_key")),
             ("cookies", ("cookies",)), ("cookies_browser", ("cookies_browser",)),
             ("login", ("login",)), ("callback_url", ("callback_url",)))

_COLUMNAS = ("id, rol, url, pedido_en, terminado_en, estado, tier, modo, formato, origen, vista, "
             "pedido, secretos, archivos, bytes, sin_contenido")


def pedido_de(sobre: Sobre) -> tuple[dict, list[str]]:
    """El pedido que se puede relanzar y los nombres de los secretos que llevaba."""
    meta = sobre.meta or {}
    pedido: dict = {"url": str(sobre.source_url), "privacy_mode": sobre.privacy_mode.value,
                    "output_format": sobre.output_format.value}
    for clave in _OPCIONES:
        valor = meta.get(clave)
        # Ojo con el cero: `tier_hint=0` (forzar el tier estático) es un valor pedido.
        if valor is None or valor is False or valor == "" or valor == _POR_DEFECTO.get(clave):
            continue
        pedido[clave] = valor
    # En un rastreo, «una página» es una elección y no el valor de fábrica: se guarda.
    if _vista(pedido) == "rastrear" and meta.get("max_pages"):
        pedido["max_pages"] = meta["max_pages"]
    secretos = [nombre for nombre, claves in _SECRETOS if any(meta.get(c) for c in claves)]
    if meta.get("proton"):          # salió por la VPN del servidor: no es un secreto de nadie
        pedido["proxy"] = meta["proton"]
        secretos = [s for s in secretos if s != "proxy"]
    acciones = meta.get("actions")
    if isinstance(acciones, list) and acciones:
        pedido["actions"] = redact(acciones)
        # Lo que el redactor tapó (un texto secreto, un script) hay que cargarlo de nuevo.
        if any(isinstance(a, dict) and (a.get("secret") or a.get("do") == "eval") for a in acciones):
            secretos.append("actions")
    return pedido, secretos


def _vista(pedido: dict) -> str:
    """De qué pantalla salió (y a cuál vuelve al relanzarlo)."""
    if pedido.get("social"):
        return "redes"
    if pedido.get("crawl_depth") or pedido.get("paginate") or pedido.get("tarantula"):
        return "rastrear"
    return "una-pagina"


_PASOS_MAX = 300      # del registro de una sesión de agente, los que entran en la fila
_NO_ARCHIVO = re.compile(r"[^\w.-]+", re.ASCII)   # el nombre viaja en un encabezado (latin-1)


def _nombre_archivo(nombre, n: int, usados: set) -> str:
    """Un nombre que sirve en el disco y en una URL: sin carpetas, espacios ni rarezas."""
    limpio = _NO_ARCHIVO.sub("-", str(nombre or "")).lstrip(".-")[:120] or f"archivo-{n}"
    if not _ARCHIVO_RE.match(limpio):
        limpio = f"archivo-{n}"
    base, punto, ext = limpio.rpartition(".")
    candidato, i = limpio, 2
    while candidato in usados:
        candidato = f"{base}-{i}.{ext}" if punto and base else f"{limpio}-{i}"
        i += 1
    usados.add(candidato)
    return candidato


def _texto_agente(ses) -> str:
    """Lo que se ve al abrir la fila: el resumen, el error si lo hubo, y los pasos."""
    partes = []
    if getattr(ses, "resumen_texto", ""):
        partes.append(str(ses.resumen_texto))
    if getattr(ses, "error", ""):
        partes.append(f"**Error:** {ses.error}")
    pasos = []
    for entrada in list(getattr(ses, "log", []) or [])[:_PASOS_MAX]:
        if not isinstance(entrada, dict):
            continue
        detalle = ", ".join(f"{k}: {v}" for k, v in entrada.items()
                            if k != "do" and isinstance(v, str | int | float | bool))
        pasos.append(f"1. `{entrada.get('do', '?')}`" + (f" — {detalle}" if detalle else ""))
    if pasos:
        partes.append("## Pasos\n\n" + "\n".join(pasos))
    return "\n\n".join(partes) or "(sin resumen)"


def _segundos(cuando) -> int | None:
    try:
        return int(cuando.timestamp())
    except Exception:  # noqa: BLE001
        return None


class Historial:
    def __init__(self, almacen: Almacen, data_dir: str, *, dias: int, maximo: int,
                 max_mb: float) -> None:
        self._almacen = almacen
        self._carpeta = os.path.join(data_dir, CARPETA)
        self.dias = int(dias)
        self.maximo = int(maximo)
        self._max_bytes = int(float(max_mb) * 1024 * 1024)

    @property
    def apagado(self) -> bool:
        """Quien despliega lo apagó (`HISTORIAL_DIAS=0` o `HISTORIAL_MAX=0`): no se guarda ni
        se muestra nada."""
        return self.dias <= 0 or self.maximo <= 0

    def disponible(self) -> bool:
        return not self.apagado and self._almacen.disponible()

    # --- archivos (capturas y PDF) ---------------------------------------------------
    def _dir(self, job_id: str) -> str:
        return os.path.join(self._carpeta, job_id)

    def _quitar_archivos(self, job_id: str) -> None:
        if _ID_RE.match(job_id or ""):
            shutil.rmtree(self._dir(job_id), ignore_errors=True)

    def _copiar_archivos(self, sobre: Sobre, archivos: dict | None, libre: int) -> tuple[list, int]:
        """Escribe los que el trabajo registró y entran en el tope. → (nombres, bytes)."""
        registrados = sobre.meta.get("artifact_names") or []
        nombres, total = [], 0
        for nombre, blob in (archivos or {}).items():
            if (nombre not in registrados or not _ARCHIVO_RE.match(str(nombre))
                    or not isinstance(blob, bytes | bytearray) or total + len(blob) > libre):
                continue
            os.makedirs(self._dir(sobre.job_id), exist_ok=True)
            with open(os.path.join(self._dir(sobre.job_id), nombre), "wb") as fh:
                fh.write(blob)
            nombres.append(nombre)
            total += len(blob)
        return nombres, total

    # --- guardar ---------------------------------------------------------------------
    def guardar(self, sobre: Sobre, archivos: dict | None = None) -> bool:
        """Deja el trabajo terminado en el historial de su dueño. Guardar dos veces el mismo
        no duplica. False si no hay dónde, no tiene dueño o no terminó."""
        dueno = sobre.meta.get("dueno")
        if (not dueno or sobre.status not in (JobStatus.OK, JobStatus.ERROR)
                or not _ID_RE.match(sobre.job_id or "") or not self.disponible()):
            return False
        publico = sobre.public_dump(mode="json")
        crudo = json.dumps(publico, ensure_ascii=False).encode("utf-8")
        sin_contenido = len(crudo) > self._max_bytes
        if sin_contenido:       # demasiado grande: queda la fila, no el contenido
            publico = {**publico, "content_md": None, "content_json": None,
                       "meta": {"sin_contenido": True}}
            crudo = json.dumps(publico, ensure_ascii=False).encode("utf-8")
        pedido, secretos = pedido_de(sobre)
        ahora = int(time.time())
        # Cuándo se scrapeó, no cuándo llegó acá (la API pudo estar caída un rato). Una hora
        # del futuro —el reloj del worker adelantado— no se cree: estiraría el plazo.
        cuando = min(_segundos(sobre.fetched_at) or ahora, ahora)
        try:
            self._quitar_archivos(sobre.job_id)         # si ya estaba, se rehace entero
            nombres, peso = ([], 0) if sin_contenido else self._copiar_archivos(
                sobre, archivos, self._max_bytes - len(zlib.compress(crudo, 6)))
            if not sin_contenido and publico.get("meta", {}).get("artifact_names"):
                # El resultado nombra sólo las capturas que de verdad quedaron guardadas.
                publico = {**publico, "meta": {**publico["meta"], "artifact_names": nombres}}
                crudo = json.dumps(publico, ensure_ascii=False).encode("utf-8")
            resultado = zlib.compress(crudo, 6)
            with self._almacen.conexion() as con:
                con.execute(
                    "INSERT OR REPLACE INTO historial (id, dueno, rol, url, pedido_en, "
                    "terminado_en, estado, tier, modo, formato, origen, vista, pedido, secretos, "
                    "resultado, archivos, bytes, sin_contenido) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (sobre.job_id, resumen_dueno(dueno), sobre.rol.value, pedido["url"],
                     _segundos(sobre.created_at) or ahora, cuando, sobre.status.value,
                     None if sobre.tier_usado is None else int(sobre.tier_usado),
                     sobre.privacy_mode.value, sobre.output_format.value,
                     str(sobre.meta.get("origen") or "")[:20],
                     "agente" if sobre.meta.get("origen") == "agente" else _vista(pedido),
                     json.dumps(pedido, ensure_ascii=False), json.dumps(secretos),
                     resultado, json.dumps(nombres), len(resultado) + peso, int(sin_contenido)))
        except _ERRORES as e:
            self._quitar_archivos(sobre.job_id)         # sin fila, nadie podría borrarlos
            log.warning("un trabajo no se pudo guardar en el historial (%s)", type(e).__name__)
            return False
        return True

    def guardar_agente(self, ses, *, dueno: str, rol: str) -> bool:
        """Deja en el historial una sesión de agente que terminó sola (bien o con error).
        `ses` es la sesión (`app/net/browser_agent.py`). False si no corresponde o no hay dónde."""
        if not dueno or getattr(ses, "estado", "") not in ("terminado", "error"):
            return False
        archivos: dict[str, bytes] = {}
        usados: set = set()
        for meta in list(getattr(ses, "archivos", []) or []):
            if not isinstance(meta, dict) or meta.get("nombre") == "traza.zip":
                continue            # la traza es para diagnosticar, no para guardar
            try:
                blob = ses.blob(int(meta["n"]))
            except (KeyError, IndexError, TypeError, ValueError):
                continue
            archivos[_nombre_archivo(meta.get("nombre"), int(meta["n"]), usados)] = blob
        ahora = datetime.now(UTC)
        try:
            empezo = ahora - timedelta(seconds=max(0.0, time.monotonic() - float(ses.creada)))
            sobre = Sobre(
                job_id="agente-" + uuid.uuid4().hex, source_url=ses.url, rol=Rol(rol),
                privacy_mode=PrivacyMode.DIRECTO, output_format=OutputFormat.MARKDOWN,
                status=JobStatus.OK if ses.estado == "terminado" else JobStatus.ERROR,
                content_md=_texto_agente(ses), error=(ses.error or None),
                created_at=empezo, fetched_at=ahora,
                meta={"dueno": dueno, "origen": "agente", "artifact_names": list(archivos),
                      **({"session": ses.session} if getattr(ses, "session", "") else {})})
        except (ValueError, TypeError, AttributeError) as e:
            log.warning("una sesión de agente no se pudo guardar en el historial (%s)",
                        type(e).__name__)
            return False
        return self.guardar(sobre, archivos)

    # --- leer ------------------------------------------------------------------------
    @staticmethod
    def _fila(f) -> dict:
        d = dict(f)
        for clave, vacio in (("pedido", {}), ("secretos", []), ("archivos", [])):
            try:
                d[clave] = json.loads(d[clave])
            except (TypeError, ValueError):
                d[clave] = vacio
        d["sin_contenido"] = bool(d["sin_contenido"])
        return d

    def listar(self, dueno: str) -> list[dict]:
        """Las filas del dueño, lo más nuevo primero, sin el contenido."""
        if not dueno or not self.disponible():
            return []
        try:
            with self._almacen.conexion() as con:
                filas = con.execute(
                    f"SELECT {_COLUMNAS} FROM historial WHERE dueno = ? "
                    "ORDER BY terminado_en DESC, rowid DESC", (resumen_dueno(dueno),)).fetchall()
        except _ERRORES:
            return []
        return [self._fila(f) for f in filas]

    def _una(self, dueno: str, job_id: str, columnas: str):
        if not dueno or not _ID_RE.match(job_id or "") or not self.disponible():
            return None
        try:
            with self._almacen.conexion() as con:
                return con.execute(f"SELECT {columnas} FROM historial WHERE id = ? AND dueno = ?",
                                   (job_id, resumen_dueno(dueno))).fetchone()
        except _ERRORES:
            return None

    def leer(self, dueno: str, job_id: str) -> dict | None:
        """El resultado, con la forma de `GET /api/jobs/{id}`. None si no es suyo o no está."""
        fila = self._una(dueno, job_id, "resultado")
        if fila is None:
            return None
        try:
            return json.loads(zlib.decompress(fila["resultado"]).decode("utf-8"))
        except (zlib.error, ValueError, TypeError):
            return None

    def archivo(self, dueno: str, job_id: str, nombre: str) -> bytes | None:
        fila = self._una(dueno, job_id, "archivos")
        if fila is None:
            return None
        try:
            if nombre not in json.loads(fila["archivos"]):
                return None
            with open(os.path.join(self._dir(job_id), nombre), "rb") as fh:
                return fh.read()
        except (OSError, ValueError, TypeError):
            return None

    def ocupa(self, dueno: str) -> int:
        """Cuántos bytes ocupa lo guardado de este dueño."""
        if not dueno or not self.disponible():
            return 0
        try:
            with self._almacen.conexion() as con:
                return int(con.execute("SELECT COALESCE(SUM(bytes), 0) AS n FROM historial "
                                       "WHERE dueno = ?", (resumen_dueno(dueno),)).fetchone()["n"])
        except _ERRORES:
            return 0

    # --- borrar ----------------------------------------------------------------------
    def _borrar_ids(self, con, ids: list[str]) -> int:
        for job_id in ids:
            con.execute("DELETE FROM historial WHERE id = ?", (job_id,))
            self._quitar_archivos(job_id)
        return len(ids)

    def borrar(self, dueno: str, job_id: str) -> bool:
        if self._una(dueno, job_id, "id") is None:
            return False
        try:
            with self._almacen.conexion() as con:
                return self._borrar_ids(con, [job_id]) == 1
        except _ERRORES:
            return False

    def borrar_todo(self, dueno: str) -> int:
        if not dueno or not self.disponible():
            return 0
        try:
            with self._almacen.conexion() as con:
                ids = [f["id"] for f in con.execute("SELECT id FROM historial WHERE dueno = ?",
                                                    (resumen_dueno(dueno),))]
                return self._borrar_ids(con, ids)
        except _ERRORES:
            return 0

    def purgar(self) -> int:
        """Borra lo más viejo que el plazo y lo que pasa del máximo por dueño. → cuántos.
        Apagado también corre: con el plazo en cero, todo lo guardado ya venció."""
        if not self._almacen.disponible():
            return 0
        limite = int(time.time()) - self.dias * 24 * 3600
        try:
            with self._almacen.conexion() as con:
                ids = [f["id"] for f in con.execute(
                    "SELECT id FROM historial WHERE terminado_en < ?", (limite,))]
                ids += [f["id"] for f in con.execute(
                    "SELECT id FROM (SELECT id, terminado_en, ROW_NUMBER() OVER ("
                    "PARTITION BY dueno ORDER BY terminado_en DESC, rowid DESC) AS puesto "
                    "FROM historial WHERE terminado_en >= ?) WHERE puesto > ?",
                    (limite, self.maximo))]
                return self._borrar_ids(con, ids)
        except _ERRORES:
            return 0
