"""El historial: lo que se scrapeó queda guardado en el almacén (etapa 2 de la 2.0)."""
from __future__ import annotations

import json
import uuid

import pytest

from app import almacen as almacen_mod
from app import historial as mod
from app.almacen import Almacen
from app.fetchers.actions import REDACTED
from app.historial import Historial, pedido_de
from app.models import _SENSITIVE_META, JobStatus, Sobre

DIA = 24 * 3600


@pytest.fixture
def reloj(monkeypatch):
    ahora = {"t": 1_800_000_000}
    monkeypatch.setattr(mod.time, "time", lambda: ahora["t"])
    return ahora


def _armar(tmp_path, **k):
    k = {"dias": 30, "maximo": 2000, "max_mb": 20, **k}
    return Historial(Almacen(str(tmp_path)), str(tmp_path), **k)


def _sobre(dueno="angel", status=JobStatus.OK, url="https://ejemplo.com/pagina", md="# Hola",
           **meta) -> Sobre:
    s = Sobre(job_id=uuid.uuid4().hex, source_url=url, privacy_mode="opaco", rol="angel",
              status=status, content_md=md, tier_usado=1)
    if dueno:
        s.meta["dueno"] = dueno
    s.meta.update(meta)
    return s


def _crudo(tmp_path) -> bytes:
    return b"".join(p.read_bytes() for p in tmp_path.rglob("*") if p.is_file())


# --------------------------------------------------------------------------- guardar y leer
def test_un_trabajo_terminado_queda_en_la_lista(tmp_path, reloj):
    h = _armar(tmp_path)
    s = _sobre(origen="pantalla")
    assert h.guardar(s) is True
    (fila,) = h.listar("angel")
    assert fila["id"] == s.job_id and fila["url"] == "https://ejemplo.com/pagina"
    assert fila["estado"] == "ok" and fila["tier"] == 1 and fila["modo"] == "opaco"
    assert fila["formato"] == "markdown" and fila["origen"] == "pantalla"
    assert fila["vista"] == "una-pagina" and fila["terminado_en"] == reloj["t"]
    assert fila["bytes"] > 0 and fila["sin_contenido"] is False
    assert "resultado" not in fila                     # la lista no trae el contenido


def test_se_lee_lo_mismo_que_recibio_la_persona(tmp_path):
    h = _armar(tmp_path)
    s = _sobre(records=[{"a": 1}], proxy="http://u:clave@1.2.3.4:8080")
    h.guardar(s)
    assert h.leer("angel", s.job_id) == s.public_dump(mode="json")


def test_un_trabajo_con_error_tambien_se_guarda(tmp_path):
    h = _armar(tmp_path)
    s = _sobre(status=JobStatus.ERROR, md=None)
    s.error = "el sitio no respondió"
    assert h.guardar(s) is True
    assert h.listar("angel")[0]["estado"] == "error"
    assert h.leer("angel", s.job_id)["error"] == "el sitio no respondió"


@pytest.mark.parametrize("status", [JobStatus.PENDIENTE, JobStatus.EN_PROCESO])
def test_un_trabajo_sin_terminar_no_se_guarda(tmp_path, status):
    h = _armar(tmp_path)
    assert h.guardar(_sobre(status=status)) is False
    assert h.listar("angel") == []


def test_un_trabajo_sin_dueno_no_se_guarda(tmp_path):
    h = _armar(tmp_path)
    assert h.guardar(_sobre(dueno=None)) is False


def test_guardar_dos_veces_el_mismo_no_duplica(tmp_path):
    h = _armar(tmp_path)
    s = _sobre()
    assert h.guardar(s) and h.guardar(s)
    assert len(h.listar("angel")) == 1


def test_lo_mas_nuevo_va_primero(tmp_path, reloj):
    h = _armar(tmp_path)
    viejo, nuevo = _sobre(url="https://ejemplo.com/viejo"), _sobre(url="https://ejemplo.com/nuevo")
    h.guardar(viejo)
    reloj["t"] += 60
    h.guardar(nuevo)
    assert [f["url"] for f in h.listar("angel")] == ["https://ejemplo.com/nuevo",
                                                    "https://ejemplo.com/viejo"]


# --------------------------------------------------------------------------- secretos
_MARCA = "SECRETO-9f3a-{}"


def _valor_secreto(clave: str):
    marca = _MARCA.format(clave)
    if clave == "actions":
        return [{"do": "type", "sel": "#clave", "text": marca, "secret": True}]
    if clave == "login":
        return {"user_sel": "#u", "user": "ana", "pass_sel": "#p", "password": marca}
    if clave == "artifacts":
        return {"foto.png": marca}
    if clave == "proxy":
        return f"http://usuario:{marca}@1.2.3.4:8080"
    return marca


@pytest.mark.parametrize("clave", sorted(_SENSITIVE_META))
def test_ningun_secreto_llega_a_la_base(tmp_path, clave):
    """Con cada clave que el sobre considera sensible: ni en el pedido, ni en el resultado,
    ni en los bytes del archivo."""
    h = _armar(tmp_path)
    marca = _MARCA.format(clave)
    if clave == "dueno":
        s = _sobre(dueno=f"p:{marca}")
        dueno = f"p:{marca}"
    else:
        s = _sobre(**{clave: _valor_secreto(clave)})
        dueno = "angel"
    assert h.guardar(s) is True
    (fila,) = h.listar(dueno)
    assert marca not in json.dumps(fila)
    assert marca not in json.dumps(h.leer(dueno, s.job_id))
    assert marca.encode() not in _crudo(tmp_path)


def test_de_los_secretos_queda_solo_el_nombre(tmp_path):
    h = _armar(tmp_path)
    s = _sobre(proxy="http://u:p@1.2.3.4:8080", cookies="sid=abc", captcha_api_url="https://c",
               captcha_api_key="k", login={"password": "x"}, callback_url="https://cb/?t=1",
               cookies_browser="chrome")
    h.guardar(s)
    assert h.listar("angel")[0]["secretos"] == ["proxy", "captcha", "cookies",
                                               "cookies_browser", "login", "callback_url"]


def test_las_acciones_se_guardan_sin_lo_que_iba_tapado(tmp_path):
    """«Volver a lanzar» no pierde los clics y las esperas; lo secreto se pide de nuevo."""
    acciones = [{"do": "click", "sel": "#entrar"},
                {"do": "type", "sel": "#clave", "text": "mi-clave", "secret": True}]
    pedido, secretos = pedido_de(_sobre(actions=acciones))
    assert pedido["actions"] == [{"do": "click", "sel": "#entrar"},
                                 {"do": "type", "sel": "#clave", "text": REDACTED, "secret": True}]
    assert secretos == ["actions"]


def test_acciones_sin_nada_tapado_no_piden_nada():
    pedido, secretos = pedido_de(_sobre(actions=[{"do": "click", "sel": "#x"}]))
    assert pedido["actions"] == [{"do": "click", "sel": "#x"}] and secretos == []


# --------------------------------------------------------------------------- el pedido
def test_el_pedido_guarda_lo_que_hace_falta_para_relanzar():
    s = _sobre(crawl_depth=2, max_pages=40, crawl_scope="path", capture_api=True, tier_hint=2,
               session="mi-sitio", paginate=False, social=False, max_tier=3, records=[1, 2])
    pedido, _ = pedido_de(s)
    assert pedido == {"url": "https://ejemplo.com/pagina", "privacy_mode": "opaco",
                      "output_format": "markdown", "crawl_depth": 2, "max_pages": 40,
                      "crawl_scope": "path", "capture_api": True, "tier_hint": 2,
                      "session": "mi-sitio"}


def test_forzar_el_tier_cero_no_se_pierde_al_relanzar():
    """Cero es un valor pedido (el tier estático), no «nada»: sin él, relanzar escalaría solo."""
    pedido, _ = pedido_de(_sobre(tier_hint=0))
    assert pedido["tier_hint"] == 0


@pytest.mark.parametrize("meta", [{"crawl_depth": 2}, {"paginate": True}, {"tarantula": True}])
def test_un_rastreo_de_una_sola_pagina_lo_recuerda(meta):
    """En un rastreo, una página máxima es una elección: si no se guarda, relanzar trae más."""
    pedido, _ = pedido_de(_sobre(max_pages=1, **meta))
    assert pedido["max_pages"] == 1


def test_fuera_de_un_rastreo_las_paginas_maximas_no_se_guardan():
    pedido, _ = pedido_de(_sobre(max_pages=1, crawl_depth=0))
    assert "max_pages" not in pedido and "crawl_depth" not in pedido


@pytest.mark.parametrize("meta,vista", [
    ({}, "una-pagina"),
    ({"crawl_depth": 0, "max_pages": 1}, "una-pagina"),
    ({"crawl_depth": 1}, "rastrear"),
    ({"paginate": True}, "rastrear"),
    ({"tarantula": True}, "rastrear"),
    ({"social": True, "max_posts": 50}, "redes"),
])
def test_de_que_pantalla_salio(tmp_path, meta, vista):
    h = _armar(tmp_path)
    h.guardar(_sobre(**meta))
    assert h.listar("angel")[0]["vista"] == vista


# --------------------------------------------------------------------------- de quién es
def test_cada_dueno_ve_solo_lo_suyo(tmp_path):
    h = _armar(tmp_path)
    de_ana = _sobre(dueno="p:u-ana", artifact_names=["foto.png"])
    h.guardar(de_ana, {"foto.png": b"png-de-ana"})
    h.guardar(_sobre(dueno="p:u-beto"))
    assert [f["id"] for f in h.listar("p:u-ana")] == [de_ana.job_id]
    assert h.leer("p:u-beto", de_ana.job_id) is None
    assert h.archivo("p:u-beto", de_ana.job_id, "foto.png") is None
    assert h.borrar("p:u-beto", de_ana.job_id) is False
    assert h.borrar_todo("dios") == 0
    assert h.leer("p:u-ana", de_ana.job_id) is not None        # sigue ahí


def test_el_dueno_no_queda_en_claro(tmp_path):
    h = _armar(tmp_path)
    h.guardar(_sobre(dueno="p:u-ana-123"))
    assert b"u-ana-123" not in _crudo(tmp_path)


# --------------------------------------------------------------------------- archivos
def test_las_capturas_se_copian_y_se_pueden_pedir(tmp_path):
    h = _armar(tmp_path)
    s = _sobre(artifact_names=["foto.png", "pagina.pdf"])
    h.guardar(s, {"foto.png": b"\x89PNG-1", "pagina.pdf": b"%PDF-1"})
    (fila,) = h.listar("angel")
    assert fila["archivos"] == ["foto.png", "pagina.pdf"]
    assert h.archivo("angel", s.job_id, "foto.png") == b"\x89PNG-1"
    assert h.archivo("angel", s.job_id, "otra.png") is None
    assert fila["bytes"] >= len(b"\x89PNG-1") + len(b"%PDF-1")


@pytest.mark.parametrize("nombre", ["../afuera.png", "sub/foto.png", "..", ".oculto", "C:\\x.png", ""])
def test_un_archivo_que_el_trabajo_no_registro_no_se_escribe(tmp_path, nombre):
    h = _armar(tmp_path)
    s = _sobre(artifact_names=["foto.png", nombre])       # aunque dijera que es suyo
    h.guardar(s, {nombre: b"x", "no-registrado.png": b"y"})
    assert h.listar("angel")[0]["archivos"] == []
    assert h.archivo("angel", s.job_id, nombre) is None
    assert not (tmp_path.parent / "afuera.png").exists()


def test_la_captura_que_no_se_guardo_no_queda_nombrada_en_el_resultado(tmp_path):
    """Si no, pasado el día en Redis, «ver» mostraría una imagen rota."""
    h = _armar(tmp_path)
    s = _sobre(artifact_names=["foto.png", "mi captura.png"])
    h.guardar(s, {"foto.png": b"uno", "mi captura.png": b"dos"})
    assert h.listar("angel")[0]["archivos"] == ["foto.png"]
    assert h.leer("angel", s.job_id)["meta"]["artifact_names"] == ["foto.png"]


def test_la_captura_que_no_entra_en_el_tope_tampoco_queda_nombrada(tmp_path):
    h = _armar(tmp_path, max_mb=0.01)                       # unos 10 KB
    s = _sobre(artifact_names=["chica.png", "enorme.png"])
    h.guardar(s, {"chica.png": b"x" * 100, "enorme.png": b"x" * 50_000})
    assert h.leer("angel", s.job_id)["meta"]["artifact_names"] == ["chica.png"]


def test_si_la_fila_no_se_pudo_escribir_no_quedan_capturas_sueltas(tmp_path, monkeypatch):
    """Una captura sin fila no la alcanza ningún borrado: quedaría en el disco para siempre."""
    import sqlite3
    from contextlib import contextmanager

    h = _armar(tmp_path)
    assert h.disponible()

    @contextmanager
    def _trabada():
        raise sqlite3.OperationalError("database is locked")
        yield

    monkeypatch.setattr(h._almacen, "conexion", _trabada)
    s = _sobre(artifact_names=["foto.png"])
    assert h.guardar(s, {"foto.png": b"uno"}) is False
    assert not (tmp_path / mod.CARPETA / s.job_id).exists()


# --------------------------------------------------------------------------- cuándo
def test_la_fecha_es_la_del_scrapeo_no_la_de_cuando_se_guardo(tmp_path, reloj):
    """Si la API estuvo caída y guardó más tarde, la fecha (y el plazo) no se corren."""
    from datetime import UTC, datetime

    h = _armar(tmp_path)
    s = _sobre()
    s.fetched_at = datetime.fromtimestamp(reloj["t"] - 3 * 3600, UTC)
    h.guardar(s)
    assert h.listar("angel")[0]["terminado_en"] == reloj["t"] - 3 * 3600


def test_una_fecha_de_scrapeo_en_el_futuro_no_se_cree(tmp_path, reloj):
    """El reloj del worker adelantado no puede estirar el plazo de guardado."""
    from datetime import UTC, datetime

    h = _armar(tmp_path)
    s = _sobre()
    s.fetched_at = datetime.fromtimestamp(reloj["t"] + 9 * 3600, UTC)
    h.guardar(s)
    assert h.listar("angel")[0]["terminado_en"] == reloj["t"]


# --------------------------------------------------------------------------- borrar
def test_borrar_se_lleva_la_fila_el_contenido_y_los_archivos(tmp_path):
    h = _armar(tmp_path)
    s = _sobre(artifact_names=["foto.png"])
    h.guardar(s, {"foto.png": b"png"})
    assert h.borrar("angel", s.job_id) is True
    assert h.listar("angel") == [] and h.leer("angel", s.job_id) is None
    assert h.archivo("angel", s.job_id, "foto.png") is None
    assert not list((tmp_path / "historial").glob("*"))
    assert h.borrar("angel", s.job_id) is False


def test_borrar_todo_es_solo_lo_del_dueno(tmp_path):
    h = _armar(tmp_path)
    for _ in range(3):
        h.guardar(_sobre(dueno="p:u-ana"))
    h.guardar(_sobre(dueno="p:u-beto"))
    assert h.borrar_todo("p:u-ana") == 3
    assert h.listar("p:u-ana") == [] and len(h.listar("p:u-beto")) == 1


# --------------------------------------------------------------------------- topes
def test_un_resultado_enorme_guarda_la_fila_sin_el_contenido(tmp_path):
    h = _armar(tmp_path, max_mb=0.01)                        # 10 KB
    s = _sobre(md="x" * 200_000, records=[{"n": i} for i in range(1000)])
    assert h.guardar(s) is True
    (fila,) = h.listar("angel")
    assert fila["sin_contenido"] is True and fila["bytes"] < 10_000
    leido = h.leer("angel", s.job_id)
    assert leido["content_md"] is None and leido["meta"] == {"sin_contenido": True}
    assert leido["status"] == "ok" and leido["job_id"] == s.job_id


def test_lo_que_ocupa_un_dueno(tmp_path):
    h = _armar(tmp_path)
    h.guardar(_sobre(md="a" * 5000))
    h.guardar(_sobre(md="b" * 5000))
    h.guardar(_sobre(dueno="p:u-beto", md="c" * 5000))
    assert h.ocupa("angel") == sum(f["bytes"] for f in h.listar("angel")) > 0


def test_purgar_borra_lo_mas_viejo_que_el_plazo(tmp_path, reloj):
    h = _armar(tmp_path, dias=30)
    viejo = _sobre(artifact_names=["foto.png"])
    h.guardar(viejo, {"foto.png": b"png"})
    reloj["t"] += 20 * DIA
    nuevo = _sobre()
    h.guardar(nuevo)
    reloj["t"] += 15 * DIA
    assert h.purgar() == 1
    assert [f["id"] for f in h.listar("angel")] == [nuevo.job_id]
    assert not (tmp_path / "historial" / viejo.job_id).exists()


def test_purgar_deja_solo_los_ultimos_de_cada_dueno(tmp_path, reloj):
    h = _armar(tmp_path, maximo=2)
    ids = []
    for dueno in ("p:u-ana", "p:u-ana", "p:u-ana", "p:u-beto"):
        s = _sobre(dueno=dueno)
        h.guardar(s)
        ids.append(s.job_id)
        reloj["t"] += 60
    assert h.purgar() == 1
    assert [f["id"] for f in h.listar("p:u-ana")] == [ids[2], ids[1]]
    assert len(h.listar("p:u-beto")) == 1


# --------------------------------------------------------------------------- sin almacén
def test_sin_donde_guardar_no_rompe_nada(tmp_path):
    h = Historial(Almacen(str(tmp_path / "no-existe")), str(tmp_path / "no-existe"),
                  dias=30, maximo=2000, max_mb=20)
    s = _sobre()
    assert h.disponible() is False
    assert h.guardar(s) is False and h.listar("angel") == [] and h.leer("angel", s.job_id) is None
    assert h.borrar("angel", s.job_id) is False and h.borrar_todo("angel") == 0
    assert h.ocupa("angel") == 0 and h.purgar() == 0
    assert h.archivo("angel", s.job_id, "foto.png") is None


# --------------------------------------------------------------------------- migración
def test_un_almacen_de_la_version_anterior_gana_la_tabla_sin_perder_nada(tmp_path, monkeypatch):
    todas = list(almacen_mod.MIGRACIONES)
    monkeypatch.setattr(almacen_mod, "MIGRACIONES", todas[:1])       # como en la 1.19
    with Almacen(str(tmp_path)).conexion() as con:
        con.execute("INSERT INTO sesiones (dueno, nombre, cifrada, huella, actualizada, vence) "
                    "VALUES ('d', 'mi-sitio', 'x', 'h', 1, 2)")
    monkeypatch.setattr(almacen_mod, "MIGRACIONES", todas)
    h = _armar(tmp_path)
    assert h.guardar(_sobre()) is True
    with Almacen(str(tmp_path)).conexion() as con:
        assert con.execute("SELECT nombre FROM sesiones").fetchone()["nombre"] == "mi-sitio"


def test_las_opciones_tienen_sus_valores_por_defecto():
    from tests.conftest import make_settings
    s = make_settings()
    assert (s.historial_dias, s.historial_max, s.historial_max_mb) == (30, 2000, 20)
    s = make_settings(HISTORIAL_DIAS=7, HISTORIAL_MAX=50, HISTORIAL_MAX_MB=5)
    assert (s.historial_dias, s.historial_max, s.historial_max_mb) == (7, 50, 5)


# --------------------------------------------------------------------------- apagado
@pytest.mark.parametrize("topes", [{"dias": 0}, {"maximo": 0}, {"dias": -3}])
def test_con_un_tope_en_cero_esta_apagado(tmp_path, topes):
    h = _armar(tmp_path, **topes)
    assert h.apagado is True and h.disponible() is False
    assert h.guardar(_sobre()) is False
    assert h.listar("angel") == [] and h.ocupa("angel") == 0
    assert _armar(tmp_path).apagado is False


def test_apagarlo_vacia_lo_que_estaba_guardado(tmp_path, reloj):
    """`HISTORIAL_DIAS=0` no deja lo viejo escondido en el disco: se borra, capturas incluidas."""
    prendido = _armar(tmp_path)
    s = _sobre(artifact_names=["foto.png"])
    assert prendido.guardar(s, {"foto.png": b"\x89PNG"}) and prendido.guardar(_sobre(dueno="otro"))
    reloj["t"] += 5
    assert _armar(tmp_path, dias=0).purgar() == 2
    assert prendido.listar("angel") == [] and prendido.listar("otro") == []
    assert not (tmp_path / "historial" / s.job_id).exists()
