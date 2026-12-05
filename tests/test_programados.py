"""Programados: un trabajo guardado que se repite solo (etapa 4 de la 2.0).

Acá, lo que se guarda: cuándo le toca, que no lleve secretos, que nadie vea ni toque el de
otro y que el webhook no quede en claro en el archivo.
"""
from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime

import pytest

from app import almacen as almacen_mod
from app import programados as mod
from app.almacen import Almacen, AlmacenNoDisponible
from app.models import Sobre
from app.programados import Invalido, Lleno, Programados, SinClave, proxima, validar_cada
from app.security import auth
from tests.conftest import make_settings


def _ts(*a) -> int:
    """Una fecha y hora del servidor, en segundos."""
    return int(datetime(*a).timestamp())


VIERNES_7 = _ts(2026, 12, 4, 7, 0)      # el 4 de diciembre de 2026 es viernes


# --------------------------------------------------------------------------- cuándo le toca
def test_cada_tantas_horas_le_toca_esas_horas_despues():
    assert proxima({"tipo": "horas", "n": 6}, VIERNES_7) == VIERNES_7 + 6 * 3600


@pytest.mark.parametrize("desde,esperado", [
    (_ts(2026, 12, 4, 7, 0), _ts(2026, 12, 4, 8, 30)),      # hoy todavía no llegó la hora
    (_ts(2026, 12, 4, 8, 30), _ts(2026, 12, 5, 8, 30)),     # justo ahora: ya corrió, mañana
    (_ts(2026, 12, 4, 23, 0), _ts(2026, 12, 5, 8, 30)),
    (_ts(2026, 12, 31, 9, 0), _ts(2027, 1, 1, 8, 30)),      # cambio de año
])
def test_todos_los_dias_a_una_hora(desde, esperado):
    assert proxima({"tipo": "diario", "hora": "08:30"}, desde) == esperado


@pytest.mark.parametrize("dia,desde,esperado", [
    (4, _ts(2026, 12, 4, 7, 0), _ts(2026, 12, 4, 8, 30)),   # viernes, antes de la hora
    (4, _ts(2026, 12, 4, 9, 0), _ts(2026, 12, 11, 8, 30)),  # viernes, ya pasó: el que viene
    (0, _ts(2026, 12, 4, 7, 0), _ts(2026, 12, 7, 8, 30)),   # lunes
    (3, _ts(2026, 12, 4, 7, 0), _ts(2026, 12, 10, 8, 30)),  # jueves: fue ayer
])
def test_un_dia_de_la_semana_a_una_hora(dia, desde, esperado):
    assert proxima({"tipo": "semanal", "dia": dia, "hora": "08:30"}, desde) == esperado


@pytest.mark.parametrize("cada,limpio", [
    ({"tipo": "horas", "n": 6, "sobra": 1}, {"tipo": "horas", "n": 6}),
    ({"tipo": "diario", "hora": "08:30"}, {"tipo": "diario", "hora": "08:30"}),
    ({"tipo": "semanal", "dia": 0, "hora": "23:59", "n": 4}, {"tipo": "semanal", "dia": 0, "hora": "23:59"}),
])
def test_validar_devuelve_solo_lo_que_hace_falta(cada, limpio):
    assert validar_cada(cada, 60) == limpio


@pytest.mark.parametrize("cada", [
    None, "cada hora", {}, {"tipo": "mensual"}, {"tipo": "horas"}, {"tipo": "horas", "n": 0},
    {"tipo": "horas", "n": -3}, {"tipo": "horas", "n": 2.5}, {"tipo": "horas", "n": True},
    {"tipo": "horas", "n": "6"}, {"tipo": "horas", "n": 9000}, {"tipo": "diario"},
    {"tipo": "diario", "hora": "25:00"}, {"tipo": "diario", "hora": "8:30"},
    {"tipo": "diario", "hora": "08:60"}, {"tipo": "diario", "hora": 830},
    {"tipo": "diario", "hora": "08:30\n"},
    {"tipo": "semanal", "hora": "08:30"}, {"tipo": "semanal", "dia": 7, "hora": "08:30"},
    {"tipo": "semanal", "dia": -1, "hora": "08:30"}, {"tipo": "semanal", "dia": "lunes", "hora": "08:30"},
    {"tipo": "semanal", "dia": True, "hora": "08:30"},
])
def test_un_cada_cuanto_mal_armado_no_pasa(cada):
    with pytest.raises(Invalido):
        validar_cada(cada, 60)


def test_hay_un_minimo_entre_corridas():
    assert validar_cada({"tipo": "horas", "n": 2}, 120) == {"tipo": "horas", "n": 2}
    with pytest.raises(Invalido, match="2 horas"):
        validar_cada({"tipo": "horas", "n": 1}, 120)
    with pytest.raises(Invalido):
        validar_cada({"tipo": "diario", "hora": "08:30"}, 2000)     # más de un día de mínimo
    assert validar_cada({"tipo": "semanal", "dia": 1, "hora": "08:30"}, 2000)["tipo"] == "semanal"


# --------------------------------------------------------------------------- guardar
@pytest.fixture
def reloj(monkeypatch):
    ahora = {"t": VIERNES_7}
    monkeypatch.setattr(mod, "_ahora", lambda: ahora["t"])
    return ahora


def _prog(tmp_path, secreto="clave-de-prueba", **k) -> Programados:
    return Programados(Almacen(str(tmp_path)), secreto, **{"min_minutos": 60, **k})


def _sobre(url="https://ejemplo.com/precios", **meta) -> Sobre:
    s = Sobre(job_id=uuid.uuid4().hex, source_url=url, privacy_mode="opaco", rol="angel")
    s.meta.update({"dueno": "angel", "origen": "pantalla", "crawl_depth": 0, "max_pages": 1, **meta})
    return s


DATOS = {"nombre": "Precios", "cada": {"tipo": "horas", "n": 6}}


def _crear(p, dueno="angel", sobre=None, tope=10, **datos) -> dict:
    return p.crear(dueno, "angel", {**DATOS, **datos}, sobre or _sobre(), tope=tope)


def _fila(tmp_path, prog_id: str) -> dict:
    with Almacen(str(tmp_path)).conexion() as con:
        return dict(con.execute("SELECT * FROM programados WHERE id = ?", (prog_id,)).fetchone())


def test_crear_devuelve_lo_que_quedo_guardado(tmp_path, reloj):
    p = _prog(tmp_path)
    nuevo = _crear(p)
    assert len(nuevo["id"]) == 32 and int(nuevo["id"], 16) >= 0
    assert nuevo == {
        "id": nuevo["id"], "nombre": "Precios", "url": "https://ejemplo.com/precios",
        "pedido": {"url": "https://ejemplo.com/precios", "privacy_mode": "opaco",
                   "output_format": "markdown"},
        "cada": {"tipo": "horas", "n": 6}, "avisar": "cambio", "webhook": False, "ignorar": [],
        "activo": True, "estado": "activo", "creado_en": VIERNES_7,
        "proxima": VIERNES_7 + 6 * 3600, "en_curso": False, "fallas": 0, "ultima_en": None,
        "ultimo_estado": None, "ultimo_cambio_en": None, "sin_ver": 0}
    assert p.leer("angel", nuevo["id"]) == nuevo


def test_listar_trae_los_del_dueno_lo_mas_nuevo_primero(tmp_path, reloj):
    p = _prog(tmp_path)
    viejo = _crear(p, nombre="Uno")
    reloj["t"] += 60
    nuevo = _crear(p, nombre="Dos")
    _crear(p, dueno="beto", nombre="De otro")
    assert [x["id"] for x in p.listar("angel")] == [nuevo["id"], viejo["id"]]
    assert p.listar("nadie") == []


def test_el_pedido_conserva_las_opciones_y_ningun_dato_de_la_corrida(tmp_path, reloj):
    p = _prog(tmp_path)
    sobre = _sobre(session="mi-sitio", capture_api=True, tier_hint=0, max_tier=2,
                   extract_schema={"type": "object"}, owner_jti="jti-1",
                   actions=[{"do": "click", "sel": "#mas"}])
    pedido = _crear(p, sobre=sobre)["pedido"]
    assert pedido == {"url": "https://ejemplo.com/precios", "privacy_mode": "opaco",
                      "output_format": "markdown", "session": "mi-sitio", "capture_api": True,
                      "tier_hint": 0, "extract_schema": {"type": "object"},
                      "actions": [{"do": "click", "sel": "#mas"}]}


@pytest.mark.parametrize("meta,nombre", [
    ({"proxy": "http://u:clave@8.8.8.8:1"}, "proxy"),
    ({"cookies": "sid=abc"}, "cookies"),
    ({"cookies_browser": "chrome"}, "cookies_browser"),
    ({"login": {"user": "ana", "password": "x"}}, "login"),
    ({"captcha_api_url": "https://resolvedor.test", "captcha_api_key": "k"}, "captcha"),
    ({"callback_url": "https://ejemplo.com/aviso"}, "callback_url"),
    ({"actions": [{"do": "type", "sel": "#clave", "text": "x", "secret": True}]}, "actions"),
    ({"actions": [{"do": "eval", "js": "1"}]}, "actions"),
])
def test_un_pedido_con_un_secreto_no_se_programa_y_dice_cual(tmp_path, reloj, meta, nombre):
    p = _prog(tmp_path)
    with pytest.raises(Invalido) as e:
        _crear(p, sobre=_sobre(**meta))
    assert e.value.secretos == [nombre] and nombre in str(e.value)
    assert p.listar("angel") == []


@pytest.mark.parametrize("datos", [
    {"nombre": ""}, {"nombre": "   "}, {"nombre": "x" * 81}, {"nombre": 7}, {"nombre": None},
    {"avisar": "a veces"}, {"avisar": None}, {"ignorar": "la hora"}, {"ignorar": [7]},
    {"ignorar": ["x"] * 21}, {"ignorar": ["x" * 201]}, {"cada": {"tipo": "horas", "n": 0}},
    {"webhook": 7}, {"webhook": "https://ejemplo.com/" + "a" * 2100}, {"activo": "si"},
])
def test_lo_que_esta_mal_cargado_no_se_guarda(tmp_path, reloj, datos):
    p = _prog(tmp_path)
    with pytest.raises(Invalido):
        _crear(p, **datos)
    assert p.listar("angel") == []


def test_los_textos_se_guardan_prolijos(tmp_path, reloj):
    p = _prog(tmp_path)
    nuevo = _crear(p, nombre="  Precios del día  ", ignorar=["  Actualizado: ", "", "   ", "visitas"],
                   avisar="siempre", activo=False)
    assert nuevo["nombre"] == "Precios del día" and nuevo["ignorar"] == ["Actualizado:", "visitas"]
    assert nuevo["avisar"] == "siempre" and nuevo["activo"] is False and nuevo["estado"] == "pausado"


def test_el_tope_es_por_dueno(tmp_path, reloj):
    p = _prog(tmp_path)
    _crear(p, tope=2)
    _crear(p, tope=2)
    with pytest.raises(Lleno):
        _crear(p, tope=2)
    assert len(p.listar("angel")) == 2
    _crear(p, dueno="beto", tope=2)                         # lo de otro no cuenta
    with pytest.raises(Lleno):
        _crear(p, dueno="carla", tope=0)                    # un rol sin programados


def test_el_de_otro_no_existe(tmp_path, reloj):
    p = _prog(tmp_path)
    suyo = _crear(p)["id"]
    assert p.leer("beto", suyo) is None and p.corridas("beto", suyo) is None
    assert p.cambiar("beto", suyo, {"nombre": "Mío"}) is None
    assert p.borrar("beto", suyo) is False and p.marcar_visto("beto", suyo) is False
    assert p.leer("angel", suyo)["nombre"] == "Precios"
    for raro in ("", "no-es-un-id", "a" * 31, "A" * 32, "../../x"):
        assert p.leer("angel", raro) is None and p.borrar("angel", raro) is False


def test_el_dueno_no_queda_en_claro_en_el_archivo(tmp_path, reloj):
    p = _prog(tmp_path)
    fila = _fila(tmp_path, _crear(p, dueno="ana@ejemplo.com")["id"])
    assert fila["dueno"] != "ana@ejemplo.com" and "ana@" not in json.dumps(fila)


# --------------------------------------------------------------------------- el webhook
WEBHOOK = "https://avisos.ejemplo.com/gancho?token=muy-secreto"


def test_el_webhook_se_guarda_cifrado_y_no_vuelve_en_las_respuestas(tmp_path, reloj):
    p = _prog(tmp_path)
    nuevo = _crear(p, webhook=WEBHOOK)
    assert nuevo["webhook"] is True and "muy-secreto" not in json.dumps(p.listar("angel"))
    fila = _fila(tmp_path, nuevo["id"])
    assert "muy-secreto" not in json.dumps(fila) and "avisos.ejemplo" not in json.dumps(fila)
    assert p.webhook_de("angel", nuevo["id"]) == WEBHOOK
    assert p.webhook_de("beto", nuevo["id"]) is None


def test_con_otra_clave_el_webhook_no_se_puede_leer(tmp_path, reloj):
    nuevo = _crear(_prog(tmp_path), webhook=WEBHOOK)
    otra = _prog(tmp_path, secreto="otra-clave")
    assert otra.webhook_de("angel", nuevo["id"]) is None
    assert otra.leer("angel", nuevo["id"])["webhook"] is False


def test_el_webhook_de_un_programado_no_sirve_copiado_a_otro(tmp_path, reloj):
    p = _prog(tmp_path)
    con_gancho, sin_gancho = _crear(p, webhook=WEBHOOK), _crear(p)
    cifrado = _fila(tmp_path, con_gancho["id"])["webhook"]
    with Almacen(str(tmp_path)).conexion() as con:
        con.execute("UPDATE programados SET webhook = ? WHERE id = ?", (cifrado, sin_gancho["id"]))
    assert p.webhook_de("angel", sin_gancho["id"]) is None


def test_sin_clave_no_hay_programados(tmp_path, reloj):
    """Sin SECRET_KEY no se puede guardar de quién es, ni un webhook, ni comparar corridas."""
    p = _prog(tmp_path, secreto="")
    assert p.disponible() is False and _prog(tmp_path).disponible() is True
    with pytest.raises(SinClave):
        _crear(p)
    assert p.listar("angel") == [] and _prog(tmp_path).listar("angel") == []


def test_de_quien_es_queda_cifrado_y_atado_a_ese_programado(tmp_path, reloj):
    """El almacén guarda al dueño resumido; para correr solo hace falta saber quién es."""
    p = _prog(tmp_path)
    uno, otro = _crear(p, dueno="p:persona-123"), _crear(p, dueno="p:otra-456")
    fila = _fila(tmp_path, uno["id"])
    assert "persona-123" not in json.dumps(fila) and fila["de_quien"]
    assert p.para_correr("p:persona-123", uno["id"])["dueno"] == "p:persona-123"
    assert p.para_correr("p:otra-456", uno["id"]) is None            # no es suyo
    # Copiado a la fila de otro no sirve; y con otra clave no se puede leer.
    with Almacen(str(tmp_path)).conexion() as con:
        con.execute("UPDATE programados SET de_quien = ? WHERE id = ?", (fila["de_quien"], otro["id"]))
    assert p.para_correr("p:otra-456", otro["id"])["dueno"] is None
    assert _prog(tmp_path, secreto="otra-clave").para_correr("p:persona-123", uno["id"])["dueno"] is None


# --------------------------------------------------------------------------- cambiar y borrar
def test_cambiar_toca_solo_lo_que_se_manda(tmp_path, reloj):
    p = _prog(tmp_path)
    antes = _crear(p, webhook=WEBHOOK, ignorar=["visitas"])
    despues = p.cambiar("angel", antes["id"], {"nombre": "Otro nombre"})
    assert despues == {**antes, "nombre": "Otro nombre"}
    assert p.webhook_de("angel", antes["id"]) == WEBHOOK


def test_cambiar_lo_que_se_compara_empieza_la_comparacion_de_nuevo(tmp_path, reloj):
    """Con otro pedido u otros textos a ignorar la referencia vieja ya no sirve: compararla
    con la corrida siguiente daría un cambio que no hubo. La próxima corrida es la referencia."""
    p = _prog(tmp_path)
    prog_id = _crear(p, ignorar=["visitas"])["id"]
    casos = (
        ({"nombre": "Otro", "avisar": "siempre", "ignorar": ["visitas"], "activo": False}, None, True),
        ({"cada": {"tipo": "diario", "hora": "08:30"}, "webhook": WEBHOOK}, None, True),
        ({}, _sobre(), True),                                           # el mismo pedido
        ({"ignorar": ["visitas", "fecha"]}, None, False),
        ({"ignorar": []}, None, False),
        ({}, _sobre("https://ejemplo.com/otra"), False),
    )
    for datos, sobre, queda in casos:
        with Almacen(str(tmp_path)).conexion() as con:
            con.execute("UPDATE programados SET huella = ? WHERE id = ?", ('{"v": 1}', prog_id))
        assert p.cambiar("angel", prog_id, datos, sobre) is not None
        assert bool(_fila(tmp_path, prog_id)["huella"]) is queda, datos


def test_si_el_almacen_esta_ocupado_cambiar_y_borrar_no_dicen_que_no_existe(tmp_path, reloj, monkeypatch):
    """«No existe» es mentira si lo que pasó es que no se pudo escribir: mejor que se sepa."""
    p = _prog(tmp_path)
    prog_id = _crear(p)["id"]

    def _ocupado(*a, **k):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(Almacen, "conexion", _ocupado)
    with pytest.raises(sqlite3.OperationalError):
        p.cambiar("angel", prog_id, {"nombre": "Otro"})
    with pytest.raises(sqlite3.OperationalError):
        p.borrar("angel", prog_id)


def test_pausar_todo_lo_de_un_dueno(tmp_path, reloj):
    """Para cuando a alguien le sacan el permiso: lo suyo deja de correr, y sigue ahí."""
    p = _prog(tmp_path)
    uno, otro, ajeno = _crear(p)["id"], _crear(p)["id"], _crear(p, dueno="beto")["id"]
    p.cambiar("angel", otro, {"activo": False})
    assert p.pausar_los_de("angel") == 1                    # el que estaba activo
    assert [x["activo"] for x in p.listar("angel")] == [False, False]
    assert p.leer("beto", ajeno)["activo"] is True
    assert p.pausar_los_de("angel") == 0 and p.pausar_los_de("nadie") == 0
    assert p.leer("angel", uno)["estado"] == "pausado"


def test_cambiar_cada_cuanto_recalcula_cuando_le_toca(tmp_path, reloj):
    p = _prog(tmp_path)
    prog_id = _crear(p)["id"]
    reloj["t"] += 3600
    despues = p.cambiar("angel", prog_id, {"cada": {"tipo": "diario", "hora": "08:30"}})
    assert despues["cada"] == {"tipo": "diario", "hora": "08:30"}
    assert despues["proxima"] == _ts(2026, 12, 4, 8, 30)
    # Cambiar otra cosa no le mueve la hora.
    assert p.cambiar("angel", prog_id, {"nombre": "X"})["proxima"] == _ts(2026, 12, 4, 8, 30)


def test_guardar_la_misma_frecuencia_no_le_patea_la_proxima_corrida(tmp_path, reloj):
    """El formulario manda siempre cada cuánto. Si no cambió, corregir el nombre de uno que
    corre cada 24 horas no puede hacerlo esperar otras 24."""
    p = _prog(tmp_path)
    nuevo = _crear(p, cada={"tipo": "horas", "n": 24})
    reloj["t"] += 23 * 3600
    igual = p.cambiar("angel", nuevo["id"], {"nombre": "Otro", "cada": {"tipo": "horas", "n": 24}})
    assert igual["proxima"] == nuevo["proxima"]
    distinta = p.cambiar("angel", nuevo["id"], {"cada": {"tipo": "horas", "n": 12}})
    assert distinta["proxima"] == reloj["t"] + 12 * 3600


def test_pausar_y_reanudar(tmp_path, reloj):
    p = _prog(tmp_path)
    prog_id = _crear(p)["id"]
    with Almacen(str(tmp_path)).conexion() as con:
        con.execute("UPDATE programados SET fallas = 3, activo = 0 WHERE id = ?", (prog_id,))
    assert p.leer("angel", prog_id)["estado"] == "con_fallas"
    reloj["t"] += 100_000
    reanudado = p.cambiar("angel", prog_id, {"activo": True})
    assert (reanudado["estado"], reanudado["fallas"]) == ("activo", 0)
    assert reanudado["proxima"] == reloj["t"] + 6 * 3600, "no corre todo lo que se perdió: arranca de ahora"
    reloj["t"] += 500
    pausado = p.cambiar("angel", prog_id, {"activo": False})
    assert pausado["estado"] == "pausado" and pausado["proxima"] == reanudado["proxima"]
    # Volver a decir «activo» a uno que ya lo está no le mueve la hora ni le borra las fallas.
    p.cambiar("angel", prog_id, {"activo": True})
    with Almacen(str(tmp_path)).conexion() as con:
        con.execute("UPDATE programados SET fallas = 2 WHERE id = ?", (prog_id,))
    reloj["t"] += 500
    igual = p.cambiar("angel", prog_id, {"activo": True})
    assert igual["fallas"] == 2 and igual["proxima"] == reloj["t"] - 500 + 6 * 3600


def test_el_webhook_se_puede_cambiar_y_sacar(tmp_path, reloj):
    p = _prog(tmp_path)
    prog_id = _crear(p, webhook=WEBHOOK)["id"]
    assert p.cambiar("angel", prog_id, {"webhook": "https://otro.ejemplo.com/x"})["webhook"] is True
    assert p.webhook_de("angel", prog_id) == "https://otro.ejemplo.com/x"
    assert p.cambiar("angel", prog_id, {"webhook": ""})["webhook"] is False
    assert p.webhook_de("angel", prog_id) is None


def test_cambiar_el_pedido_pasa_por_el_mismo_control(tmp_path, reloj):
    p = _prog(tmp_path)
    antes = _crear(p)
    despues = p.cambiar("angel", antes["id"], {}, _sobre(url="https://ejemplo.com/otra", capture_api=True))
    assert despues["url"] == "https://ejemplo.com/otra" and despues["pedido"]["capture_api"] is True
    with pytest.raises(Invalido):
        p.cambiar("angel", antes["id"], {}, _sobre(cookies="sid=abc"))
    with pytest.raises(Invalido):
        p.cambiar("angel", antes["id"], {"nombre": ""})
    assert p.leer("angel", antes["id"]) == despues


def test_borrar_se_lleva_tambien_sus_corridas(tmp_path, reloj):
    p = _prog(tmp_path)
    prog_id, otro = _crear(p)["id"], _crear(p)["id"]
    with Almacen(str(tmp_path)).conexion() as con:
        for programado, job in ((prog_id, "j1"), (prog_id, "j2"), (otro, "j3")):
            con.execute("INSERT INTO corridas (job_id, programado, cuando, estado, cambio, resumen) "
                        "VALUES (?, ?, 1, 'ok', 0, '{}')", (job, programado))
    assert p.borrar("angel", prog_id) is True and p.borrar("angel", prog_id) is False
    assert [x["id"] for x in p.listar("angel")] == [otro]
    with Almacen(str(tmp_path)).conexion() as con:
        assert [f["job_id"] for f in con.execute("SELECT job_id FROM corridas")] == ["j3"]


# --------------------------------------------------------------------------- corridas y cambios sin ver
def test_las_corridas_salen_lo_mas_nuevo_primero(tmp_path, reloj):
    p = _prog(tmp_path)
    prog_id = _crear(p)["id"]
    assert p.corridas("angel", prog_id) == []
    with Almacen(str(tmp_path)).conexion() as con:
        con.execute("INSERT INTO corridas (job_id, programado, cuando, estado, cambio, resumen) "
                    "VALUES ('j1', ?, 100, 'ok', 0, '{\"primera\": true}')", (prog_id,))
        con.execute("INSERT INTO corridas (job_id, programado, cuando, estado, cambio, resumen) "
                    "VALUES ('j2', ?, 200, 'ok', 1, '{\"nuevos\": 3}')", (prog_id,))
    assert p.corridas("angel", prog_id) == [
        {"job_id": "j2", "cuando": 200, "estado": "ok", "cambio": True, "resumen": {"nuevos": 3}},
        {"job_id": "j1", "cuando": 100, "estado": "ok", "cambio": False, "resumen": {"primera": True}}]


def test_los_cambios_sin_ver_se_cuentan_por_dueno_y_se_marcan_vistos(tmp_path, reloj):
    p = _prog(tmp_path)
    uno, dos, ajeno = _crear(p)["id"], _crear(p)["id"], _crear(p, dueno="beto")["id"]
    with Almacen(str(tmp_path)).conexion() as con:
        for prog_id, n in ((uno, 2), (dos, 1), (ajeno, 5)):
            con.execute("UPDATE programados SET sin_ver = ? WHERE id = ?", (n, prog_id))
    assert p.sin_ver("angel") == 3 and p.sin_ver("beto") == 5 and p.sin_ver("nadie") == 0
    assert p.marcar_visto("angel", uno) is True
    assert p.sin_ver("angel") == 1 and p.leer("angel", uno)["sin_ver"] == 0


# --------------------------------------------------------------------------- sin dónde guardar
def test_sin_almacen_no_hay_programados_y_nada_se_rompe(tmp_path):
    p = Programados(Almacen(str(tmp_path / "no-existe")), "clave", min_minutos=60)
    assert p.disponible() is False
    assert p.listar("angel") == [] and p.leer("angel", "a" * 32) is None
    assert p.sin_ver("angel") == 0 and p.pausar_los_de("angel") == 0
    assert p.corridas("angel", "a" * 32) is None and p.marcar_visto("angel", "a" * 32) is False
    # Lo que escribe no dice «no existe»: dice que no hay dónde.
    with pytest.raises(AlmacenNoDisponible):
        p.borrar("angel", "a" * 32)
    with pytest.raises(AlmacenNoDisponible):
        p.cambiar("angel", "a" * 32, {"nombre": "x"})
    with pytest.raises(AlmacenNoDisponible):
        _crear(p)


def test_la_tabla_nueva_no_toca_lo_que_ya_habia(tmp_path, monkeypatch, reloj):
    todas = almacen_mod.MIGRACIONES
    monkeypatch.setattr(almacen_mod, "MIGRACIONES", todas[:2])      # un archivo de la 1.21
    with Almacen(str(tmp_path)).conexion() as con:
        con.execute("INSERT INTO sesiones (dueno, nombre, cifrada, huella, actualizada, vence) "
                    "VALUES ('d', 'mi-sitio', 'x', 'h', 1, 2)")
    monkeypatch.setattr(almacen_mod, "MIGRACIONES", todas)
    assert _crear(_prog(tmp_path))["nombre"] == "Precios"
    with Almacen(str(tmp_path)).conexion() as con:
        assert con.execute("SELECT nombre FROM sesiones").fetchone()["nombre"] == "mi-sitio"


# --------------------------------------------------------------------------- permisos y opciones
@pytest.mark.parametrize("rol,tope", [("humano", 0), ("angel", 10), ("dios", 50)])
def test_cada_rol_tiene_su_tope_de_programados(rol, tope):
    assert auth.caps_for(rol)["programar"] == tope


def test_las_opciones_tienen_sus_valores_por_defecto():
    s = make_settings()
    assert (s.programado_min_minutos, s.programado_cada_s, s.programado_corte_s) == (60, 30, 7200)
    s = make_settings(PROGRAMADO_MIN_MINUTOS=5, PROGRAMADO_CADA_S=2, PROGRAMADO_CORTE_S=600)
    assert (s.programado_min_minutos, s.programado_cada_s, s.programado_corte_s) == (5, 2, 600)
    s = make_settings(PROGRAMADO_MIN_MINUTOS=0, PROGRAMADO_CADA_S=0, PROGRAMADO_CORTE_S=0)
    assert (s.programado_min_minutos, s.programado_cada_s, s.programado_corte_s) == (1, 1, 60)
