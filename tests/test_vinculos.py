"""Los vínculos de la extensión de Chrome (etapa 6 de la 2.0): el token propio de la extensión.

Lo que se cuida: que el token abra sólo las rutas de la extensión, que la cookie de sesión no
las abra (un sitio cualquiera no puede mandar páginas en nombre de alguien), que revocar corte
en el momento, y que cada uno vea y revoque sólo lo suyo (salvo `dios`).
"""
from __future__ import annotations

import sqlite3

import pytest

from app import almacen as mod_almacen
from app.almacen import Almacen
from app.security import auth
from app.vinculos import VINCULOS_MAX, TopeVinculos, Vinculos

CLAVE = "clave-de-prueba-para-firmar-" + "x" * 16


@pytest.fixture
def cerrado(monkeypatch):
    monkeypatch.setattr(auth, "_PASSWORDS", {"dios": "zeus", "angel": "gabriel", "humano": "eva"})
    monkeypatch.setattr(auth, "API_TOKEN", None)
    monkeypatch.delenv("FISHERBOY_OPEN_GOD", raising=False)
    monkeypatch.delenv("HUMAN_OPEN", raising=False)


@pytest.fixture
def cliente(client_factory, tmp_path, cerrado):
    def _cliente(rol: str | None = "angel", sub: str | None = None, **ajustes):
        c = client_factory(SECRET_KEY=CLAVE, DATA_DIR=str(tmp_path), COOKIE_SECURE="0", **ajustes)
        if rol:
            c.cookies.set(auth.COOKIE_NAME, auth.make_token(rol, sub=sub))
        return c
    return _cliente


def _bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _vincular(c, nombre="Chrome de la notebook") -> dict:
    r = c.post("/api/extension/vincular", json={"nombre": nombre})
    assert r.status_code == 200, r.text
    return r.json()


# --------------------------------------------------------------------------- el token
def test_vincular_da_un_token_que_abre_el_estado(cliente):
    c = cliente("angel")
    v = _vincular(c)
    assert v["token"].startswith("fbx_") and v["id"] and v["vence"]
    c.cookies.clear()
    r = c.get("/api/extension/estado", headers=_bearer(v["token"]))
    assert r.status_code == 200
    d = r.json()
    assert d["version"] and d["vence"] == v["vence"] and d["capture"] is True
    assert d["sesion_dias"] == 30


def test_el_token_no_abre_otras_rutas(cliente):
    c = cliente("angel")
    token = _vincular(c)["token"]
    c.cookies.clear()
    for ruta in ("/api/historial", "/api/sesiones", "/api/recetas", "/api/me"):
        assert c.get(ruta, headers=_bearer(token)).status_code == 401, ruta
    r = c.post("/api/jobs", json={"url": "https://1.1.1.1/"}, headers=_bearer(token))
    assert r.status_code == 401


class _Pedido:
    def __init__(self, token: str):
        self.cookies = {}
        self.headers = {"authorization": f"Bearer {token}"}


def test_la_identidad_comun_no_acepta_un_token_de_extension(cliente):
    """La misma puerta que usan el REST y el MCP: un `fbx_` no es nadie."""
    c = cliente("dios")
    token = _vincular(c)["token"]
    assert auth.identity_from_request(_Pedido(token)) == (None, None)
    assert auth.dueno_de(_Pedido(token)) is None


def test_la_cookie_sola_no_abre_las_rutas_de_la_extension(cliente):
    c = cliente("dios")
    _vincular(c)
    assert c.get("/api/extension/estado").status_code == 401


def test_con_cookie_de_dios_y_token_de_humano_manda_el_token(cliente, client_factory, tmp_path):
    humano = cliente("humano")
    token = _vincular(humano)["token"]
    c = cliente("dios")
    d = c.get("/api/extension/estado", headers=_bearer(token)).json()
    assert d["capture"] is False                 # el rol del vínculo, no el de la cookie


def test_revocado_deja_de_servir_en_el_momento(cliente):
    c = cliente("angel")
    v = _vincular(c)
    assert c.delete(f"/api/extension/vinculos/{v['id']}").status_code == 204
    r = c.get("/api/extension/estado", headers=_bearer(v["token"]))
    assert r.status_code == 401 and "de nuevo" in r.json()["detail"]


def test_vencido_deja_de_servir(tmp_path):
    ahora = [1_000_000.0]
    vs = Vinculos(Almacen(str(tmp_path)), CLAVE, dias=90, reloj=lambda: ahora[0])
    token, _ = vs.crear("angel", "angel", "Chrome", "angel")
    assert vs.verificar(token) is not None
    ahora[0] += 90 * 86_400 + 1
    assert vs.verificar(token) is None


def test_con_otra_clave_no_sirve_y_no_rompe(tmp_path):
    token, _ = Vinculos(Almacen(str(tmp_path)), CLAVE, dias=90).crear("angel", "angel", "Chrome", "angel")
    assert Vinculos(Almacen(str(tmp_path)), "otra-" + CLAVE, dias=90).verificar(token) is None


@pytest.mark.parametrize("basura", ["", "fbx_", "fbx_abc", "fbx_a.b", "fbx_%%%.###",
                                    "Bearer fbx_x.y", "x" * 5000, "fbx_é.abc", "fbx_abc.é"])
def test_un_token_roto_no_es_nadie(tmp_path, basura):
    assert Vinculos(Almacen(str(tmp_path)), CLAVE, dias=90).verificar(basura) is None


def test_hay_un_tope_de_vinculos_por_dueno(tmp_path):
    vs = Vinculos(Almacen(str(tmp_path)), CLAVE, dias=90)
    for i in range(VINCULOS_MAX):
        vs.crear("angel", "angel", f"Chrome {i}", "angel")
    with pytest.raises(TopeVinculos):
        vs.crear("angel", "angel", "Uno más", "angel")
    # El tope es por dueño: otro sigue pudiendo.
    vs.crear("dios", "dios", "Chrome", "dios")
    # Revocar uno deja lugar.
    vs.revocar("angel", vs.listar("angel")[0]["id"])
    vs.crear("angel", "angel", "Ahora sí", "angel")


def test_los_vencidos_no_cuentan_para_el_tope(tmp_path):
    ahora = [1_000_000.0]
    vs = Vinculos(Almacen(str(tmp_path)), CLAVE, dias=1, reloj=lambda: ahora[0])
    for i in range(VINCULOS_MAX):
        vs.crear("angel", "angel", f"Chrome {i}", "angel")
    ahora[0] += 86_400 + 1
    vs.crear("angel", "angel", "Nuevo", "angel")


def test_pasado_el_tope_vincular_responde_409(cliente):
    c = cliente("angel")
    for i in range(VINCULOS_MAX):
        assert c.post("/api/extension/vincular", json={"nombre": f"C{i}"}).status_code == 200
    r = c.post("/api/extension/vincular", json={"nombre": "Otro"})
    assert r.status_code == 409 and "revocá" in r.json()["detail"]


def test_un_token_de_sesion_disfrazado_no_sirve(cliente):
    c = cliente("angel")
    falso = "fbx_" + auth.make_token("dios")
    assert c.get("/api/extension/estado", headers=_bearer(falso)).status_code == 401


# --------------------------------------------------------------------------- la lista
def test_la_lista_es_del_dueno(cliente):
    ana = cliente("angel", sub="u-ana")
    _vincular(ana, "Chrome de Ana")
    beto = cliente("angel", sub="u-beto")
    _vincular(beto, "Chrome de Beto")
    d = beto.get("/api/extension/vinculos").json()
    assert d["disponible"] is True
    assert [v["nombre"] for v in d["vinculos"]] == ["Chrome de Beto"]
    assert set(d["vinculos"][0]) == {"id", "nombre", "creado", "vence"}
    # Ver los de todos es sólo de dios.
    assert beto.get("/api/extension/vinculos?todos=1").json()["vinculos"] == d["vinculos"]


def test_dios_ve_los_de_todos_y_revoca_cualquiera(cliente):
    ana = cliente("angel", sub="u-ana")
    v = _vincular(ana, "Chrome de Ana")
    beto = cliente("angel", sub="u-beto")
    assert beto.delete(f"/api/extension/vinculos/{v['id']}").status_code == 404
    jefa = cliente("dios", sub="u-jefa")
    todos = jefa.get("/api/extension/vinculos?todos=1").json()["vinculos"]
    assert [x["nombre"] for x in todos] == ["Chrome de Ana"] and "quien" in todos[0]
    assert jefa.delete(f"/api/extension/vinculos/{v['id']}").status_code == 204
    assert ana.get("/api/extension/vinculos").json()["vinculos"] == []


def test_el_nombre_es_obligatorio_y_corto(cliente):
    c = cliente("angel")
    assert c.post("/api/extension/vincular", json={"nombre": "  "}).status_code == 400
    assert c.post("/api/extension/vincular", json={"nombre": "x" * 61}).status_code == 400


# --------------------------------------------------------------------------- quién puede
def test_sin_sesion_no_se_vincula(cliente):
    c = cliente(None)
    assert c.post("/api/extension/vincular", json={"nombre": "Chrome"}).status_code == 401


def test_una_sesion_sin_persona_no_se_vincula(cliente, monkeypatch):
    c = cliente("angel")
    monkeypatch.setattr(auth, "dueno_de", lambda request: "s:jti-suelto")
    assert c.post("/api/extension/vincular", json={"nombre": "Chrome"}).status_code == 403


def test_humano_puede_vincular():
    assert auth.caps_for("humano")["extension"] is True
    assert all(auth.caps_for(r)["extension"] for r in ("angel", "dios"))


@pytest.mark.parametrize("ajustes", [{"SECRET_KEY": ""}, {"DATA_DIR": "/no/existe/fisherboy"}])
def test_sin_clave_o_sin_almacen_lo_dice(client_factory, cerrado, tmp_path, ajustes):
    c = client_factory(**{"SECRET_KEY": CLAVE, "DATA_DIR": str(tmp_path), "COOKIE_SECURE": "0",
                          **ajustes})
    c.cookies.set(auth.COOKIE_NAME, auth.make_token("angel"))
    r = c.post("/api/extension/vincular", json={"nombre": "Chrome"})
    assert r.status_code == 503 and "SECRET_KEY" in r.json()["detail"]
    assert c.get("/api/extension/vinculos").json()["disponible"] is False


# --------------------------------------------------------------------------- rol más bajo
def test_entrar_con_un_rol_mas_bajo_borra_los_vinculos_de_mas(cliente):
    como_dios = cliente("dios", sub="u-ana")
    alto = _vincular(como_dios, "Chrome como dios")
    como_angel = cliente("angel", sub="u-ana")
    bajo = _vincular(como_angel, "Chrome como ángel")
    assert como_angel.get("/api/me").status_code == 200        # entra de nuevo, ahora ángel
    nombres = [v["nombre"] for v in como_angel.get("/api/extension/vinculos").json()["vinculos"]]
    assert nombres == ["Chrome como ángel"]
    assert como_angel.get("/api/extension/estado", headers=_bearer(alto["token"])).status_code == 401
    assert como_angel.get("/api/extension/estado", headers=_bearer(bajo["token"])).status_code == 200


# --------------------------------------------------------------------------- migración
def test_la_migracion_5_corre_desde_la_4_sin_tocar_lo_que_habia(tmp_path, monkeypatch):
    with monkeypatch.context() as m:
        m.setattr(mod_almacen, "MIGRACIONES", mod_almacen.MIGRACIONES[:4])
        a = Almacen(str(tmp_path))
        with a.conexion() as con:
            con.execute("INSERT INTO recetas (id, dueno, nombre, sitio, url, pasos, creada_en, "
                        "cambiada_en) VALUES ('r1', 'd', 'n', 's', 'https://x/', '[]', 1, 1)")
    a = Almacen(str(tmp_path))
    assert a.disponible() is True
    con = sqlite3.connect(a.ruta)
    try:
        assert con.execute("PRAGMA user_version").fetchone()[0] == len(mod_almacen.MIGRACIONES) >= 5
        assert con.execute("SELECT COUNT(*) FROM recetas").fetchone()[0] == 1
        assert con.execute("SELECT COUNT(*) FROM vinculos").fetchone()[0] == 0
    finally:
        con.close()
