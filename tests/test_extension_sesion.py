"""«Prestar la sesión» desde la extensión: las cookies de un sitio pasan a ser una sesión
guardada del dueño del vínculo, como si hubiera entrado con el login en pantalla.

Lo que se cuida: sólo cookies de ese sitio (ninguna de otro dominio se cuela), nada se
devuelve, los topes, y que haga falta el mismo permiso que para abrir un navegador.
"""
from __future__ import annotations

import pytest

from app.cookies_extension import de_chrome
from app.security import auth

CLAVE = "clave-de-prueba-para-firmar-" + "x" * 16


def _cookie(nombre="sid", dominio=".ejemplo.com", **extra) -> dict:
    return {"name": nombre, "value": f"valor-secreto-{nombre}", "domain": dominio, "path": "/",
            "httpOnly": True, "secure": True, "sameSite": "lax", "hostOnly": False,
            "session": False, "expirationDate": 1_900_000_000.5, **extra}


@pytest.fixture
def cerrado(monkeypatch):
    monkeypatch.setattr(auth, "_PASSWORDS", {"dios": "zeus", "angel": "gabriel", "humano": "eva"})
    monkeypatch.setattr(auth, "API_TOKEN", None)
    monkeypatch.delenv("FISHERBOY_OPEN_GOD", raising=False)
    monkeypatch.delenv("HUMAN_OPEN", raising=False)


@pytest.fixture
def extension(client_factory, tmp_path, cerrado):
    """(cliente con la cookie de la pantalla, token del vínculo)."""
    def _ext(rol="angel"):
        c = client_factory(SECRET_KEY=CLAVE, DATA_DIR=str(tmp_path), COOKIE_SECURE="0")
        c.cookies.set(auth.COOKIE_NAME, auth.make_token(rol, sub=f"u-{rol}"))
        token = c.post("/api/extension/vincular", json={"nombre": "Chrome"}).json()["token"]
        return c, token
    return _ext


def _prestar(c, token, cookies, dominio="www.ejemplo.com", nombre="Mi Ejemplo"):
    return c.post("/api/extension/sesion", json={"dominio": dominio, "nombre": nombre,
                                                 "cookies": cookies},
                  headers={"Authorization": f"Bearer {token}"})


# --------------------------------------------------------------------------- la API
def test_queda_guardada_como_cualquier_sesion_del_dueno(extension):
    c, token = extension()
    r = _prestar(c, token, [_cookie(), _cookie("pref", "www.ejemplo.com", hostOnly=True)])
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["ok"] is True and d["session"] == "mi-ejemplo" and d["vence"] > 0
    assert "valor-secreto" not in r.text
    lista = c.get("/api/sesiones").json()["sesiones"]
    assert [(s["nombre"], s["sitio"]) for s in lista] == [("mi-ejemplo", "ejemplo.com")]


def test_una_cookie_de_otro_sitio_no_deja_guardar_nada(extension):
    c, token = extension()
    r = _prestar(c, token, [_cookie(), _cookie("ajena", ".otro-sitio.com")])
    assert r.status_code == 400 and "otro-sitio.com" in r.json()["detail"]
    assert c.get("/api/sesiones").json()["sesiones"] == []


def test_humano_no_presta_sesiones(extension):
    c, token = extension("humano")
    assert _prestar(c, token, [_cookie()]).status_code == 403


def test_la_cookie_sola_no_presta_sesiones(extension):
    c, _ = extension()
    r = c.post("/api/extension/sesion", json={"dominio": "www.ejemplo.com", "nombre": "x",
                                              "cookies": [_cookie()]})
    assert r.status_code == 401


def test_mas_de_300_cookies_no_se_guardan(extension):
    c, token = extension()
    r = _prestar(c, token, [_cookie(f"c{i}") for i in range(301)])
    assert r.status_code == 413
    assert c.get("/api/sesiones").json()["sesiones"] == []


def test_un_estado_demasiado_grande_no_se_guarda(extension):
    c, token = extension()
    grandes = [_cookie(f"c{i}", value="v" * 4000) for i in range(150)]   # ~600 KB
    assert _prestar(c, token, grandes).status_code == 413


@pytest.mark.parametrize("cuerpo", [
    {"dominio": "https://www.ejemplo.com/", "nombre": "x", "cookies": [_cookie()]},
    {"dominio": "www.ejemplo.com", "nombre": "  ", "cookies": [_cookie()]},
    {"dominio": "www.ejemplo.com", "nombre": "x", "cookies": []},
    {"dominio": "www.ejemplo.com", "nombre": "x", "cookies": "sid=1"},
])
def test_un_pedido_mal_armado_es_400(extension, cuerpo):
    c, token = extension()
    r = c.post("/api/extension/sesion", json=cuerpo, headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 400


# --------------------------------------------------------------------------- la traducción
def test_padre_y_subdominio_se_aceptan():
    out = de_chrome([_cookie("a", ".ejemplo.com"), _cookie("b", "www.ejemplo.com"),
                     _cookie("c", "api.www.ejemplo.com")], "www.ejemplo.com")
    assert [c["name"] for c in out] == ["a", "b", "c"]


@pytest.mark.parametrize("dominio", [".com", "ejemplo.com.ar", "otroejemplo.com", "", None])
def test_lo_que_no_es_del_sitio_se_rechaza(dominio):
    with pytest.raises(ValueError):
        de_chrome([_cookie("a", dominio)], "www.ejemplo.com")


@pytest.mark.parametrize("chrome,playwright", [
    ("no_restriction", "None"), ("lax", "Lax"), ("strict", "Strict"), ("unspecified", "Lax"),
    (None, "Lax"),
])
def test_same_site_se_traduce(chrome, playwright):
    assert de_chrome([_cookie(sameSite=chrome)], "ejemplo.com")[0]["sameSite"] == playwright


def test_vencimiento_y_campos():
    c = de_chrome([_cookie()], "ejemplo.com")[0]
    assert c == {"name": "sid", "value": "valor-secreto-sid", "domain": ".ejemplo.com",
                 "path": "/", "expires": 1_900_000_000.5, "httpOnly": True, "secure": True,
                 "sameSite": "Lax"}
    de_sesion = de_chrome([_cookie(session=True, expirationDate=None)], "ejemplo.com")[0]
    assert de_sesion["expires"] == -1
