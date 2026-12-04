"""El almacén: un SQLite en DATA_DIR que sólo toca la API (etapa 1c de la 2.0)."""
from __future__ import annotations

import sqlite3

import pytest

from app import almacen as mod
from app.almacen import Almacen, AlmacenNoDisponible


def _version(ruta) -> int:
    con = sqlite3.connect(ruta)
    try:
        return con.execute("PRAGMA user_version").fetchone()[0]
    finally:
        con.close()


def _tablas(ruta) -> set[str]:
    con = sqlite3.connect(ruta)
    try:
        return {f[0] for f in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    finally:
        con.close()


def test_crea_el_archivo_con_sus_tablas(tmp_path):
    a = Almacen(str(tmp_path))
    assert a.ruta == str(tmp_path / "fisherboy.db")
    assert a.disponible() is True
    assert "sesiones" in _tablas(a.ruta)
    assert _version(a.ruta) == len(mod.MIGRACIONES)


def test_no_inventa_la_carpeta_de_datos(tmp_path):
    """Si DATA_DIR no existe es que nadie montó dónde guardar: no se crea una por las suyas
    (en desarrollo, el `/data` por defecto terminaría en la raíz del disco)."""
    carpeta = tmp_path / "datos"
    assert Almacen(str(carpeta)).disponible() is False
    assert not carpeta.exists()


def test_reabrir_no_repite_las_migraciones(tmp_path):
    a = Almacen(str(tmp_path))
    with a.conexion() as con:
        con.execute("INSERT INTO sesiones (dueno, nombre, cifrada, huella, actualizada, vence) "
                    "VALUES ('d', 'n', 'x', 'h', 1, 2)")
    otro = Almacen(str(tmp_path))          # como después de reiniciar
    assert otro.disponible() is True
    with otro.conexion() as con:
        assert con.execute("SELECT COUNT(*) AS n FROM sesiones").fetchone()["n"] == 1


def test_una_migracion_nueva_se_aplica_sobre_lo_que_habia(tmp_path, monkeypatch):
    Almacen(str(tmp_path)).disponible()
    monkeypatch.setattr(mod, "MIGRACIONES", [*mod.MIGRACIONES, "CREATE TABLE nueva (x INTEGER)"])
    a = Almacen(str(tmp_path))
    assert a.disponible() is True
    assert "nueva" in _tablas(a.ruta) and _version(a.ruta) == len(mod.MIGRACIONES)


def test_una_migracion_que_falla_no_queda_a_medias(tmp_path, monkeypatch):
    Almacen(str(tmp_path)).disponible()
    antes = len(mod.MIGRACIONES)
    monkeypatch.setattr(mod, "MIGRACIONES", [
        *mod.MIGRACIONES, "CREATE TABLE a_medias (x INTEGER); ESTO NO ES SQL;"])
    a = Almacen(str(tmp_path))
    assert a.disponible() is False
    assert "a_medias" not in _tablas(a.ruta) and _version(a.ruta) == antes


def test_una_carpeta_imposible_no_tumba_nada(tmp_path):
    ocupado = tmp_path / "es-un-archivo"
    ocupado.write_text("x")
    a = Almacen(str(ocupado / "adentro"))
    assert a.disponible() is False
    with pytest.raises(AlmacenNoDisponible):
        with a.conexion():
            pass


def test_un_archivo_que_no_es_una_base_no_tumba_nada(tmp_path):
    (tmp_path / "fisherboy.db").write_bytes(b"esto no es sqlite, es basura " * 50)
    assert Almacen(str(tmp_path)).disponible() is False


def test_la_conexion_guarda_al_salir_bien_y_deshace_si_falla(tmp_path):
    a = Almacen(str(tmp_path))
    fila = ("INSERT INTO sesiones (dueno, nombre, cifrada, huella, actualizada, vence) "
            "VALUES (?, 'n', 'x', 'h', 1, 2)")
    with a.conexion() as con:
        con.execute(fila, ("queda",))
    with pytest.raises(RuntimeError):
        with a.conexion() as con:
            con.execute(fila, ("no-queda",))
            raise RuntimeError("algo salió mal")
    with a.conexion() as con:
        assert [f["dueno"] for f in con.execute("SELECT dueno FROM sesiones")] == ["queda"]


def test_el_archivo_no_lo_lee_cualquiera(tmp_path):
    import os
    import stat
    a = Almacen(str(tmp_path))
    a.disponible()
    if os.name == "posix":
        assert stat.S_IMODE(os.stat(a.ruta).st_mode) == 0o600


def test_varios_procesos_que_arrancan_juntos_no_se_traban(tmp_path):
    """Varias réplicas de la API con el mismo volumen, todas en su primer pedido a la vez:
    una crea el archivo y las demás esperan, ninguna se queda sin almacén."""
    import threading
    for vuelta in range(8):
        carpeta = tmp_path / f"v{vuelta}"
        carpeta.mkdir()
        salida, juntos = [], threading.Barrier(4)

        def _arrancar(carpeta=carpeta, salida=salida, juntos=juntos):
            a = Almacen(str(carpeta))
            juntos.wait()
            salida.append(a.disponible())

        hilos = [threading.Thread(target=_arrancar) for _ in range(4)]
        for h in hilos:
            h.start()
        for h in hilos:
            h.join()
        assert salida == [True] * 4, f"vuelta {vuelta}: {salida}"
