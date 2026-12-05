"""Las sesiones guardadas se pueden listar y borrar (etapa 5 de la 2.0, pantalla «Sesiones»).

Lo que se cuida: que la lista no traiga nunca el estado (son cookies vivas), que cada uno vea
sólo las suyas, y que aparezcan todas: las del almacén, y las que un trabajo dejó sólo en
Redis (el worker no escribe en el disco).
"""
from __future__ import annotations

import json

import pytest

from app import sesiones_guardadas as mod
from app.almacen import Almacen
from app.fetchers.session_store import BrowserSessionStore
from app.security import auth
from app.sesiones_guardadas import SesionesGuardadas, sitio_de

SECRETO = "una-secret-key-de-prueba-bien-larga"
DIA = 24 * 3600
ESTADO = {"cookies": [{"name": "SID", "value": "galleta-secreta-123", "domain": ".ejemplo.com"},
                      {"name": "pref", "value": "x", "domain": "cdn.otro.com"},
                      {"name": "csrf", "value": "y", "domain": "ejemplo.com"}]}
DEL_TRABAJO = {"cookies": [{"name": "s", "value": "galleta-del-worker", "domain": "portal.gob.test"}]}


@pytest.fixture
def reloj(monkeypatch):
    ahora = {"t": 1_800_000_000}
    monkeypatch.setattr(mod.time, "time", lambda: ahora["t"])
    return ahora


def _armar(tmp_path, fake_redis, *, almacen=True, ttl=30 * DIA):
    return SesionesGuardadas(BrowserSessionStore(fake_redis, ttl_s=ttl),
                             Almacen(str(tmp_path)) if almacen else None, SECRETO, ttl)


# --------------------------------------------------------------------------- el sitio
@pytest.mark.parametrize("estado,sitio", [
    (ESTADO, "ejemplo.com"),
    ({"cookies": [], "origins": [{"origin": "https://app.ejemplo.com", "localStorage": []}]}, "app.ejemplo.com"),
    ({"cookies": [{"name": "a", "value": "b"}]}, ""),
    ({}, ""),
    ({"cookies": "roto", "origins": [None, 3]}, ""),
])
def test_el_sitio_sale_de_las_cookies(estado, sitio):
    assert sitio_de(estado) == sitio


# --------------------------------------------------------------------------- Redis
def test_redis_da_los_nombres_del_dueno_y_nada_mas(fake_redis):
    r = BrowserSessionStore(fake_redis)
    r.save("p:ana", "mi-sitio", ESTADO)         # deja también la clave de la fecha (…:t)
    r.save("p:ana", "otra", ESTADO)
    r.save("p:beto", "de-beto", ESTADO)
    assert r.nombres("p:ana") == ["mi-sitio", "otra"]
    assert r.nombres("p:beto") == ["de-beto"]
    assert r.queda("p:ana", "mi-sitio") > 0 and r.queda("p:ana", "no-esta") is None


# --------------------------------------------------------------------------- la lista
def test_lista_lo_guardado_con_su_sitio_y_sus_fechas(tmp_path, fake_redis, reloj):
    s = _armar(tmp_path, fake_redis)
    s.save("p:ana", "Mi Sitio", ESTADO)
    assert s.listar("p:ana") == [{"nombre": "mi-sitio", "sitio": "ejemplo.com",
                                  "actualizada": reloj["t"], "vence": reloj["t"] + 30 * DIA}]


def test_la_lista_nunca_trae_el_estado(tmp_path, fake_redis, reloj):
    s = _armar(tmp_path, fake_redis)
    s.save("p:ana", "mi-sitio", ESTADO)
    BrowserSessionStore(fake_redis).save("p:ana", "del-trabajo", DEL_TRABAJO)
    crudo = json.dumps(s.listar("p:ana"))
    assert "galleta" not in crudo and "cookies" not in crudo


def test_la_de_otro_no_aparece(tmp_path, fake_redis, reloj):
    s = _armar(tmp_path, fake_redis)
    s.save("p:ana", "mi-sitio", ESTADO)
    BrowserSessionStore(fake_redis).save("p:ana", "del-trabajo", DEL_TRABAJO)
    assert s.listar("p:beto") == []


def test_lo_que_un_trabajo_dejo_solo_en_redis_tambien_aparece(tmp_path, fake_redis, reloj):
    s = _armar(tmp_path, fake_redis)
    BrowserSessionStore(fake_redis, ttl_s=30 * DIA).save("p:ana", "del-trabajo", DEL_TRABAJO)
    (fila,) = s.listar("p:ana")
    assert fila["nombre"] == "del-trabajo" and fila["sitio"] == "portal.gob.test"
    assert fila["vence"] > reloj["t"]


def test_sin_almacen_lista_lo_que_hay_en_redis(tmp_path, fake_redis, reloj):
    s = _armar(tmp_path, fake_redis, almacen=False)
    assert s.persistentes() is False
    s.save("p:ana", "mi-sitio", ESTADO)
    (fila,) = s.listar("p:ana")
    assert fila["nombre"] == "mi-sitio" and fila["sitio"] == "ejemplo.com"
    assert fila["actualizada"] == reloj["t"]


def test_si_redis_se_reinicio_la_lista_sale_del_almacen(tmp_path, fake_redis, reloj):
    s = _armar(tmp_path, fake_redis)
    s.save("p:ana", "mi-sitio", ESTADO)
    fake_redis.flushall()
    assert [f["nombre"] for f in s.listar("p:ana")] == ["mi-sitio"]


def test_cada_una_aparece_una_sola_vez_y_lo_mas_nuevo_primero(tmp_path, fake_redis, reloj):
    s = _armar(tmp_path, fake_redis)
    s.save("p:ana", "vieja", ESTADO)
    reloj["t"] += 60
    s.save("p:ana", "nueva", ESTADO)
    assert [f["nombre"] for f in s.listar("p:ana")] == ["nueva", "vieja"]


def test_las_vencidas_no_aparecen(tmp_path, fake_redis, reloj):
    s = _armar(tmp_path, fake_redis)
    s.save("p:ana", "mi-sitio", ESTADO)
    fake_redis.flushall()                   # sólo queda el almacén…
    reloj["t"] += 31 * DIA                  # …y ya venció
    assert s.listar("p:ana") == []


def test_si_redis_no_contesta_la_lista_igual_sale_del_almacen(tmp_path, fake_redis, reloj, monkeypatch):
    s = _armar(tmp_path, fake_redis)
    s.save("p:ana", "mi-sitio", ESTADO)

    def caido(*a, **k):
        raise ConnectionError("redis caído")

    monkeypatch.setattr(fake_redis, "scan_iter", caido)
    assert [f["nombre"] for f in s.listar("p:ana")] == ["mi-sitio"]


def test_el_sitio_queda_en_el_almacen_pero_cifrado(tmp_path, fake_redis, reloj):
    _armar(tmp_path, fake_redis).save("p:ana", "mi-sitio", ESTADO)
    with Almacen(str(tmp_path)).conexion() as con:
        cifrado = con.execute("SELECT sitio FROM sesiones").fetchone()[0]
    assert cifrado and "ejemplo" not in cifrado
    fake_redis.flushall()                   # que la lista no lo saque de Redis
    assert _armar(tmp_path, fake_redis).listar("p:ana")[0]["sitio"] == "ejemplo.com"


def test_un_sitio_copiado_de_otra_fila_no_se_cree(tmp_path, fake_redis, reloj):
    s = _armar(tmp_path, fake_redis)
    s.save("p:ana", "uno", ESTADO)
    s.save("p:ana", "dos", DEL_TRABAJO)
    with Almacen(str(tmp_path)).conexion() as con:
        con.execute("UPDATE sesiones SET sitio = (SELECT sitio FROM sesiones WHERE nombre = 'uno') "
                    "WHERE nombre = 'dos'")
    fake_redis.flushall()
    assert {f["nombre"]: f["sitio"] for f in s.listar("p:ana")} == {"uno": "ejemplo.com", "dos": ""}


# --------------------------------------------------------------------------- las rutas
ANA = {"rol": "angel", "sub": "u-ana"}
BETO = {"rol": "angel", "sub": "u-beto"}
EVA = {"rol": "humano", "sub": "u-eva"}


@pytest.fixture
def cerrado(monkeypatch):
    monkeypatch.setattr(auth, "_PASSWORDS", {"dios": "zeus", "angel": "gabriel", "humano": "eva"})
    monkeypatch.setattr(auth, "API_TOKEN", None)
    monkeypatch.delenv("FISHERBOY_OPEN_GOD", raising=False)
    monkeypatch.delenv("HUMAN_OPEN", raising=False)
    monkeypatch.delenv("AUTH_MODE", raising=False)


@pytest.fixture
def c(client_factory, cerrado, tmp_path):
    return client_factory(DATA_DIR=str(tmp_path), SECRET_KEY=SECRETO, COOKIE_SECURE="0")


def _como(cliente, quien):
    cliente.cookies.clear()
    if quien:
        cliente.cookies.set(auth.COOKIE_NAME, auth.make_token(quien["rol"], sub=quien.get("sub")))
    return cliente


def _guardar(cliente, quien, nombre="mi-sitio"):
    cliente.app.state.ctx.login_store().save(f"p:{quien['sub']}", nombre, ESTADO)


@pytest.mark.parametrize("metodo,ruta", [("get", "/api/sesiones"), ("delete", "/api/sesiones/mi-sitio")])
def test_sin_sesion_o_sin_navegador_no_se_entra(c, metodo, ruta):
    assert getattr(_como(c, None), metodo)(ruta).status_code == 401
    assert getattr(_como(c, EVA), metodo)(ruta).status_code == 403


def test_la_lista_por_la_api(c):
    _guardar(c, ANA)
    d = _como(c, ANA).get("/api/sesiones").json()
    assert [f["nombre"] for f in d["sesiones"]] == ["mi-sitio"] and d["sesiones"][0]["sitio"] == "ejemplo.com"
    assert "persistentes" in d
    assert "galleta" not in json.dumps(d)


def test_borrar_por_la_api(c, fake_queue):
    _guardar(c, ANA)
    _como(c, ANA)
    assert c.delete("/api/sesiones/mi-sitio").status_code == 204
    assert c.get("/api/sesiones").json()["sesiones"] == []
    assert BrowserSessionStore(fake_queue._r).load("p:u-ana", "mi-sitio") is None
    assert c.delete("/api/sesiones/mi-sitio").status_code == 404


def test_la_de_otro_ni_se_ve_ni_se_borra(c):
    _guardar(c, ANA)
    _como(c, BETO)
    assert c.get("/api/sesiones").json()["sesiones"] == []
    assert c.delete("/api/sesiones/mi-sitio").status_code == 404
    assert [f["nombre"] for f in _como(c, ANA).get("/api/sesiones").json()["sesiones"]] == ["mi-sitio"]
