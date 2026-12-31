"""El almacén: lo que Fisherboy guarda para que sobreviva a un reinicio.

Un archivo SQLite (`fisherboy.db`, modo WAL) en `DATA_DIR`. Lo toca SÓLO la API: el worker no
tiene ese volumen y habla con la API por Redis (el mismo reparto que el modelo de IA).

Es opcional a propósito. Sin carpeta donde escribir, o con un archivo que no se puede abrir,
`disponible()` da False, se avisa una vez en el registro y todo lo demás sigue andando como
antes de que existiera.

Para sumar una tabla: agregar una entrada al final de `MIGRACIONES`. Nunca editar una ya
publicada: los archivos que existen ya la corrieron.
"""
from __future__ import annotations

import hashlib
import os
import sqlite3
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager

from .logging import get_logger

log = get_logger("fisherboy.almacen")

ARCHIVO = "fisherboy.db"
_ESPERA_S = 5.0            # cuánto espera una conexión si otra está escribiendo
_REINTENTO_S = 60.0        # cada cuánto se vuelve a probar un almacén que no abrió
_INTENTOS = 5              # al preparar el archivo, si otra réplica lo está preparando a la vez

# La número N deja el archivo en la versión N (PRAGMA user_version).
MIGRACIONES: list[str] = [
    # 1 — sesiones de navegador guardadas. `dueno` va resumido (hash) y `cifrada` es el
    #     storage_state cifrado: ver app/sesiones_guardadas.py.
    """
    CREATE TABLE sesiones (
        dueno       TEXT NOT NULL,
        nombre      TEXT NOT NULL,
        cifrada     TEXT NOT NULL,
        huella      TEXT NOT NULL,
        actualizada INTEGER NOT NULL,
        vence       INTEGER NOT NULL,
        PRIMARY KEY (dueno, nombre)
    );
    CREATE INDEX sesiones_vence ON sesiones (vence);
    """,
    # 2 — historial: una fila por trabajo terminado. `resultado` es el sobre público
    #     comprimido; `pedido` no lleva secretos. Ver app/historial.py.
    """
    CREATE TABLE historial (
        id            TEXT PRIMARY KEY,
        dueno         TEXT NOT NULL,
        rol           TEXT NOT NULL,
        url           TEXT NOT NULL,
        pedido_en     INTEGER NOT NULL,
        terminado_en  INTEGER NOT NULL,
        estado        TEXT NOT NULL,
        tier          INTEGER,
        modo          TEXT NOT NULL,
        formato       TEXT NOT NULL,
        origen        TEXT NOT NULL DEFAULT '',
        vista         TEXT NOT NULL,
        pedido        TEXT NOT NULL,
        secretos      TEXT NOT NULL,
        resultado     BLOB NOT NULL,
        archivos      TEXT NOT NULL,
        bytes         INTEGER NOT NULL,
        sin_contenido INTEGER NOT NULL DEFAULT 0
    );
    CREATE INDEX historial_dueno ON historial (dueno, terminado_en);
    """,
    # 3 — programados: un pedido sin secretos que se repite solo, y sus corridas. `webhook`
    #     va cifrado y `huella` son resúmenes, nunca contenido. Ver app/programados.py.
    """
    CREATE TABLE programados (
        id               TEXT PRIMARY KEY,
        dueno            TEXT NOT NULL,
        de_quien         TEXT NOT NULL DEFAULT '',
        rol              TEXT NOT NULL,
        nombre           TEXT NOT NULL,
        pedido           TEXT NOT NULL,
        cada             TEXT NOT NULL,
        avisar           TEXT NOT NULL DEFAULT 'cambio',
        webhook          TEXT NOT NULL DEFAULT '',
        ignorar          TEXT NOT NULL DEFAULT '[]',
        activo           INTEGER NOT NULL DEFAULT 1,
        creado_en        INTEGER NOT NULL,
        proxima          INTEGER NOT NULL,
        en_curso         TEXT NOT NULL DEFAULT '',
        en_curso_desde   INTEGER NOT NULL DEFAULT 0,
        fallas           INTEGER NOT NULL DEFAULT 0,
        huella           TEXT NOT NULL DEFAULT '',
        ultima_en        INTEGER,
        ultimo_estado    TEXT,
        ultimo_cambio_en INTEGER,
        sin_ver          INTEGER NOT NULL DEFAULT 0
    );
    CREATE INDEX programados_dueno ON programados (dueno, creado_en);
    CREATE INDEX programados_proxima ON programados (activo, proxima);
    CREATE TABLE corridas (
        job_id     TEXT PRIMARY KEY,
        programado TEXT NOT NULL,
        cuando     INTEGER NOT NULL,
        estado     TEXT NOT NULL,
        cambio     INTEGER NOT NULL DEFAULT 0,
        resumen    TEXT NOT NULL DEFAULT '{}'
    );
    CREATE INDEX corridas_programado ON corridas (programado, cuando);
    """,
    # 4 — recetas del agente (la biblioteca de cada dueño; sin secretos: los `{{secret:...}}`
    #     son nombres) y el sitio de cada sesión guardada, para poder listarlas (cifrado,
    #     como el resto de la fila). Ver app/recetas.py y app/sesiones_guardadas.py.
    """
    CREATE TABLE recetas (
        id          TEXT PRIMARY KEY,
        dueno       TEXT NOT NULL,
        nombre      TEXT NOT NULL,
        sitio       TEXT NOT NULL,
        url         TEXT NOT NULL,
        dominios    TEXT NOT NULL DEFAULT '[]',
        pasos       TEXT NOT NULL,
        creada_en   INTEGER NOT NULL,
        cambiada_en INTEGER NOT NULL
    );
    CREATE INDEX recetas_dueno ON recetas (dueno, cambiada_en);
    ALTER TABLE sesiones ADD COLUMN sitio TEXT NOT NULL DEFAULT '';
    """,
    # 5 — los vínculos de la extensión de Chrome: uno por navegador vinculado. El token no se
    #     guarda (lo tiene la extensión); revocar es borrar la fila. Ver app/vinculos.py.
    """
    CREATE TABLE vinculos (
        id        TEXT PRIMARY KEY,
        dueno     TEXT NOT NULL,
        rol       TEXT NOT NULL,
        nombre    TEXT NOT NULL,
        quien     TEXT NOT NULL DEFAULT '',
        creado_en INTEGER NOT NULL,
        vence_en  INTEGER NOT NULL
    );
    CREATE INDEX vinculos_dueno ON vinculos (dueno, creado_en);
    """,
    # 6 — los proxies guardados. `cifrada` lleva la dirección, con su usuario y su clave: ver
    #     app/proxies_guardados.py.
    """
    CREATE TABLE proxies (
        id          TEXT PRIMARY KEY,
        dueno       TEXT NOT NULL,
        nombre      TEXT NOT NULL COLLATE NOCASE,
        cifrada     TEXT NOT NULL,
        guardado_en INTEGER NOT NULL,
        UNIQUE (dueno, nombre)
    );
    """,
]


def resumen_dueno(dueno: str) -> str:
    """El dueño como se guarda en el almacén: resumido, para que el identificador de una
    persona no quede a la vista en el archivo. No es un secreto, es discreción."""
    return hashlib.sha256((dueno or "anon").encode("utf-8")).hexdigest()


class AlmacenNoDisponible(Exception):
    """No hay dónde guardar (sin carpeta, sin permiso o archivo ilegible)."""


class Almacen:
    def __init__(self, data_dir: str) -> None:
        self.ruta = os.path.join(data_dir, ARCHIVO)
        self._candado = threading.Lock()
        self._listo = False
        self._fallo_en = 0.0

    # --- apertura --------------------------------------------------------------------
    def _conectar(self) -> sqlite3.Connection:
        con = sqlite3.connect(self.ruta, timeout=_ESPERA_S)
        con.row_factory = sqlite3.Row
        return con

    def _preparar(self) -> None:
        """Crea el archivo si falta y corre las migraciones pendientes, cada una entera o nada."""
        carpeta = os.path.dirname(self.ruta)
        if not os.path.isdir(carpeta):      # no se inventa: es quien despliega el que la monta
            raise FileNotFoundError(carpeta)
        con = self._conectar()
        try:
            fallos = 0
            while True:
                try:
                    con.execute("PRAGMA journal_mode=WAL")
                    version = con.execute("PRAGMA user_version").fetchone()[0]
                    if version >= len(MIGRACIONES):
                        break
                    con.executescript(f"BEGIN IMMEDIATE;\n{MIGRACIONES[version]}\n;"
                                      f"PRAGMA user_version = {version + 1};\nCOMMIT;")
                except sqlite3.Error:
                    # Puede ser otra réplica de la API preparando el mismo archivo en este
                    # instante (está ocupado, o la tabla ya la creó ella): se espera un
                    # momento y se vuelve a mirar por dónde va.
                    con.rollback()
                    fallos += 1
                    if fallos >= _INTENTOS:
                        raise
                    time.sleep(0.05 * fallos)
        finally:
            con.close()
        try:
            os.chmod(self.ruta, 0o600)      # adentro hay sesiones (cifradas, pero igual)
        except OSError:
            pass

    def disponible(self) -> bool:
        """¿Se puede guardar? Prepara el archivo la primera vez. Nunca lanza."""
        if self._listo:
            return True
        with self._candado:
            if self._listo:
                return True
            if self._fallo_en and time.monotonic() - self._fallo_en < _REINTENTO_S:
                return False
            try:
                self._preparar()
            except (OSError, sqlite3.Error) as e:
                if not self._fallo_en:      # una vez: no llenar el registro en cada pedido
                    log.warning("almacén no disponible: no se pudo abrir %s (%s). Lo que "
                                "depende de él no se guarda.", self.ruta, type(e).__name__)
                self._fallo_en = time.monotonic()
                return False
            self._listo = True
            return True

    # --- uso -------------------------------------------------------------------------
    @contextmanager
    def conexion(self) -> Iterator[sqlite3.Connection]:
        """Una conexión para una operación: guarda al salir bien, deshace si algo falló."""
        if not self.disponible():
            raise AlmacenNoDisponible(self.ruta)
        con = self._conectar()
        try:
            yield con
            con.commit()
        except BaseException:
            con.rollback()
            raise
        finally:
            con.close()
