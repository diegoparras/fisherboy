"""La biblioteca de recetas del agente (etapa 5 de la 2.0).

Lo que se cuida: que cada uno vea y toque sólo las suyas (también `dios`), que una receta
inválida no se guarde (el mismo validador que al arrancar una sesión), que no se guarde un
texto secreto escrito a mano, y que la biblioteca no crezca sin fin.
"""
from __future__ import annotations

import json
import sqlite3

import pytest

from app import almacen as mod_almacen
from app.almacen import Almacen, AlmacenNoDisponible
from app.recetas import Recetas
from app.security import auth

ID = "b" * 32
PASOS = [{"do": "click", "sel": "#entrar"}, {"do": "wait", "ms": 500}]
NUEVA = {"nombre": "Catálogo", "url": "https://ejemplo.com/catalogo", "pasos": PASOS}
RUTAS = [("get", "/api/recetas"), ("post", "/api/recetas"), ("get", f"/api/recetas/{ID}"),
         ("put", f"/api/recetas/{ID}"), ("delete", f"/api/recetas/{ID}")]

ANA = {"rol": "angel", "sub": "u-ana"}
BETO = {"rol": "angel", "sub": "u-beto"}
ZEUS = {"rol": "dios", "sub": "u-zeus"}
EVA = {"rol": "humano", "sub": "u-eva"}


# --------------------------------------------------------------------------- la clase
@pytest.fixture
def recetas(tmp_path):
    return Recetas(Almacen(str(tmp_path)), maximo=5)


def test_crear_listar_leer_cambiar_y_borrar(recetas):
    r = recetas.crear("p:ana", NUEVA)
    assert r["nombre"] == "Catálogo" and r["sitio"] == "ejemplo.com" and r["n_pasos"] == 2
    assert r["pasos"] == PASOS and r["dominios"] == [] and len(r["id"]) == 32
    lista = recetas.listar("p:ana")
    assert [x["id"] for x in lista] == [r["id"]] and "pasos" not in lista[0]
    assert recetas.leer("p:ana", r["id"])["pasos"] == PASOS
    cambiada = recetas.cambiar("p:ana", r["id"], {"nombre": "Otro nombre", "pasos": PASOS[:1]})
    assert cambiada["nombre"] == "Otro nombre" and cambiada["n_pasos"] == 1
    assert cambiada["url"] == NUEVA["url"] and cambiada["cambiada_en"] >= r["cambiada_en"]
    assert recetas.borrar("p:ana", r["id"]) is True
    assert recetas.listar("p:ana") == [] and recetas.leer("p:ana", r["id"]) is None


def test_lo_mas_nuevo_primero(recetas):
    a = recetas.crear("p:ana", {**NUEVA, "nombre": "A"})
    b = recetas.crear("p:ana", {**NUEVA, "nombre": "B"})
    assert [x["id"] for x in recetas.listar("p:ana")] == [b["id"], a["id"]]
    recetas.cambiar("p:ana", a["id"], {"nombre": "A2"})
    assert [x["id"] for x in recetas.listar("p:ana")] == [a["id"], b["id"]]


def test_lo_de_otro_no_se_ve_ni_se_toca(recetas):
    r = recetas.crear("p:ana", NUEVA)
    assert recetas.listar("p:beto") == []
    assert recetas.leer("p:beto", r["id"]) is None
    assert recetas.cambiar("p:beto", r["id"], {"nombre": "mía"}) is None
    assert recetas.borrar("p:beto", r["id"]) is False
    assert recetas.leer("p:ana", r["id"])["nombre"] == "Catálogo"


def test_el_dueno_va_resumido_en_el_archivo(recetas, tmp_path):
    recetas.crear("p:persona-identificable", NUEVA)
    crudo = (tmp_path / "fisherboy.db").read_bytes()
    assert b"persona-identificable" not in crudo


@pytest.mark.parametrize("cambio,texto", [
    ({"nombre": ""}, "nombre"),
    ({"nombre": "x" * 81}, "nombre"),
    ({"url": "ftp://ejemplo.com"}, "dirección"),
    ({"url": ""}, "dirección"),
    ({"pasos": "no es una lista"}, "lista de pasos"),
    ({"pasos": [{"do": "click", "sel": "#a"}, {"do": "volar"}]}, "Paso #2"),
    ({"pasos": [{"do": "click"}]}, "falta `sel`"),
    ({"dominios": "ejemplo.com"}, "dominios"),
    ({"dominios": ["*"]}, "dominios"),
])
def test_lo_invalido_no_se_guarda(recetas, cambio, texto):
    with pytest.raises(ValueError, match=texto):
        recetas.crear("p:ana", {**NUEVA, **cambio})
    assert recetas.listar("p:ana") == []


def test_una_receta_sin_pasos_no_se_guarda(recetas):
    with pytest.raises(ValueError, match="lista de pasos"):
        recetas.crear("p:ana", {"nombre": "Vacía", "url": "https://ejemplo.com"})
    with pytest.raises(ValueError, match="lista de pasos"):
        recetas.crear("p:ana", {**NUEVA, "pasos": None})


def test_un_cambio_invalido_no_toca_lo_guardado(recetas):
    r = recetas.crear("p:ana", NUEVA)
    with pytest.raises(ValueError, match="Paso #1"):
        recetas.cambiar("p:ana", r["id"], {"pasos": [{"do": "volar"}]})
    assert recetas.leer("p:ana", r["id"])["pasos"] == PASOS


@pytest.mark.parametrize("paso", [
    {"do": "type", "sel": "#clave", "text": "mi-clave-de-verdad", "secret": True},
    {"do": "fill", "sel": "#clave", "text": "antes {{secret:clave}}", "secret": True},
])
def test_un_texto_secreto_escrito_a_mano_no_se_guarda(recetas, paso):
    with pytest.raises(ValueError, match=r"\{\{secret:"):
        recetas.crear("p:ana", {**NUEVA, "pasos": [paso]})


def test_un_secreto_por_nombre_si_se_guarda(recetas):
    paso = {"do": "type", "sel": "#clave", "text": "{{secret:clave}}", "secret": True}
    r = recetas.crear("p:ana", {**NUEVA, "pasos": [paso, {"do": "type", "sel": "#u",
                                                           "text": "{{var:usuario}}"}]})
    assert r["pasos"][0]["text"] == "{{secret:clave}}"


def test_los_dominios_se_guardan_en_minuscula_y_sin_repetir(recetas):
    r = recetas.crear("p:ana", {**NUEVA, "dominios": ["Ejemplo.com", "ejemplo.com", " cdn.ejemplo.com "]})
    assert r["dominios"] == ["ejemplo.com", "cdn.ejemplo.com"]


def test_hay_un_tope_por_dueno(recetas):
    for i in range(5):
        recetas.crear("p:ana", {**NUEVA, "nombre": f"R{i}"})
    with pytest.raises(ValueError, match="tope"):
        recetas.crear("p:ana", NUEVA)
    recetas.crear("p:beto", NUEVA)            # el tope es de cada uno


def test_una_receta_muy_grande_no_entra(recetas):
    pasos = [{"do": "type", "sel": "#a", "text": "x" * 2000} for _ in range(40)]
    with pytest.raises(ValueError, match="KB"):
        recetas.crear("p:ana", {**NUEVA, "pasos": pasos})


def test_sin_almacen_no_hay_biblioteca_y_lo_dice(tmp_path):
    sin = Recetas(Almacen(str(tmp_path / "no-existe")), maximo=5)
    assert sin.disponible() is False
    assert sin.listar("p:ana") == [] and sin.leer("p:ana", ID) is None
    with pytest.raises(AlmacenNoDisponible):
        sin.crear("p:ana", NUEVA)


def test_la_migracion_conserva_lo_que_habia(tmp_path, monkeypatch):
    """Un archivo de la 1.22 (tres migraciones) pasa a la cuarta sin perder nada."""
    monkeypatch.setattr(mod_almacen, "MIGRACIONES", mod_almacen.MIGRACIONES[:3])
    viejo = Almacen(str(tmp_path))
    with viejo.conexion() as con:
        con.execute("INSERT INTO sesiones VALUES ('d', 'n', 'c', 'h', 1, 2)")
    monkeypatch.undo()
    nuevo = Recetas(Almacen(str(tmp_path)), maximo=5)
    nuevo.crear("p:ana", NUEVA)
    con = sqlite3.connect(tmp_path / "fisherboy.db")
    assert con.execute("SELECT nombre, sitio FROM sesiones").fetchall() == [("n", "")]
    assert con.execute("PRAGMA user_version").fetchone()[0] == len(mod_almacen.MIGRACIONES)


# --------------------------------------------------------------------------- las rutas
@pytest.fixture
def cerrado(monkeypatch):
    monkeypatch.setattr(auth, "_PASSWORDS", {"dios": "zeus", "angel": "gabriel", "humano": "eva"})
    monkeypatch.setattr(auth, "API_TOKEN", None)
    monkeypatch.delenv("FISHERBOY_OPEN_GOD", raising=False)
    monkeypatch.delenv("HUMAN_OPEN", raising=False)
    monkeypatch.delenv("AUTH_MODE", raising=False)


@pytest.fixture
def c(client_factory, cerrado, tmp_path):
    return client_factory(DATA_DIR=str(tmp_path), COOKIE_SECURE="0")


def _como(cliente, quien):
    cliente.cookies.clear()
    if quien:
        cliente.cookies.set(auth.COOKIE_NAME, auth.make_token(quien["rol"], sub=quien.get("sub")))
    return cliente


def _pedir(cliente, metodo, ruta):
    return getattr(cliente, metodo)(ruta, **({"json": NUEVA} if metodo in ("post", "put") else {}))


@pytest.mark.parametrize("metodo,ruta", RUTAS)
def test_sin_sesion_no_se_entra(c, metodo, ruta):
    assert _pedir(_como(c, None), metodo, ruta).status_code == 401


@pytest.mark.parametrize("metodo,ruta", RUTAS)
def test_un_rol_sin_navegador_no_entra(c, metodo, ruta):
    assert _pedir(_como(c, EVA), metodo, ruta).status_code == 403


def test_el_recorrido_por_la_api(c):
    _como(c, ANA)
    r = c.post("/api/recetas", json=NUEVA)
    assert r.status_code == 201, r.text
    rid = r.json()["id"]
    lista = c.get("/api/recetas").json()
    assert lista["disponible"] is True and lista["tope"] == 200
    assert [x["id"] for x in lista["recetas"]] == [rid] and "pasos" not in lista["recetas"][0]
    assert c.get(f"/api/recetas/{rid}").json()["pasos"] == PASOS
    r = c.put(f"/api/recetas/{rid}", json={"nombre": "Nuevo"})
    assert r.status_code == 200 and r.json()["nombre"] == "Nuevo"
    assert c.delete(f"/api/recetas/{rid}").status_code == 204
    assert c.get(f"/api/recetas/{rid}").status_code == 404


def test_ni_dios_ve_las_de_otro(c):
    rid = _como(c, ANA).post("/api/recetas", json=NUEVA).json()["id"]
    for quien in (BETO, ZEUS):
        _como(c, quien)
        assert c.get("/api/recetas").json()["recetas"] == []
        assert c.get(f"/api/recetas/{rid}").status_code == 404
        assert c.put(f"/api/recetas/{rid}", json={"nombre": "x"}).status_code == 404
        assert c.delete(f"/api/recetas/{rid}").status_code == 404
    assert _como(c, ANA).get(f"/api/recetas/{rid}").json()["nombre"] == "Catálogo"


def test_un_id_raro_es_404(c):
    _como(c, ANA)
    assert c.get("/api/recetas/..%2F..%2Fetc").status_code == 404
    assert c.get("/api/recetas/' OR 1=1 --").status_code == 404


def test_lo_invalido_vuelve_con_el_paso_que_falla(c):
    r = _como(c, ANA).post("/api/recetas", json={**NUEVA, "pasos": [{"do": "click", "sel": "#a"},
                                                                     {"do": "volar"}]})
    assert r.status_code == 400 and "Paso #2" in r.json()["detail"]


def test_un_cuerpo_que_no_es_un_objeto_es_400(c):
    _como(c, ANA)
    assert c.post("/api/recetas", content=b"[1, 2]", headers={"content-type": "application/json"}).status_code == 400
    assert c.post("/api/recetas", content=b"no es json", headers={"content-type": "application/json"}).status_code == 400


def test_una_receta_enorme_se_corta_antes_de_leerla(c):
    enorme = json.dumps({**NUEVA, "pasos": [{"do": "wait", "ms": 1, "relleno": "x" * 70_000}]})
    r = _como(c, ANA).post("/api/recetas", content=enorme.encode(), headers={"content-type": "application/json"})
    assert r.status_code == 413


def test_el_tope_se_dice(client_factory, cerrado, tmp_path):
    c = client_factory(DATA_DIR=str(tmp_path), COOKIE_SECURE="0", RECETAS_MAX="1")
    _como(c, ANA)
    assert c.post("/api/recetas", json=NUEVA).status_code == 201
    r = c.post("/api/recetas", json=NUEVA)
    assert r.status_code == 409 and "1" in r.json()["detail"]
    assert c.get("/api/recetas").json()["tope"] == 1


def test_sin_volumen_la_lista_lo_dice_y_guardar_da_503(client_factory, cerrado, tmp_path):
    c = _como(client_factory(DATA_DIR=str(tmp_path / "no-existe"), COOKIE_SECURE="0"), ANA)
    assert c.get("/api/recetas").json() == {"recetas": [], "tope": 200, "disponible": False}
    r = c.post("/api/recetas", json=NUEVA)
    assert r.status_code == 503 and "DATA_DIR" in r.json()["detail"]


def test_un_paso_de_mas_es_400_y_no_se_confunde_con_el_tope(c):
    """El validador también dice «el tope es 60»: eso es una receta inválida, no la biblioteca llena."""
    r = _como(c, ANA).post("/api/recetas", json={**NUEVA, "pasos": [{"do": "wait", "ms": 1}] * 61})
    assert r.status_code == 400 and "tope" in r.json()["detail"]
