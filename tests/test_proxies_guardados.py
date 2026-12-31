"""Los proxies guardados y las cookies pegadas: cada uno ve los suyos, y la clave no sale."""
from __future__ import annotations

import json
import time

import pytest

from app.almacen import Almacen, AlmacenNoDisponible
from app.fetchers.session_store import BrowserSessionStore
from app.proxies_guardados import Lleno, ProxiesGuardados
from app.security import auth
from app.security.cookies import cookies_a_estado

CLAVE = "una-clave-de-servidor-larga-0123456789"
PX = "http://ana:s3creto@8.8.8.8:8000"
ANA = {"rol": "angel", "sub": "u-ana"}
BETO = {"rol": "angel", "sub": "u-beto"}


@pytest.fixture
def proxies(tmp_path):
    return ProxiesGuardados(Almacen(str(tmp_path)), CLAVE, maximo=3)


# --- la clase --------------------------------------------------------------------------------
def test_guardar_listar_usar_y_borrar(proxies, tmp_path):
    p = proxies.guardar("p:ana", "  Residencial   AR ", PX)
    assert (p["nombre"], p["servidor"], p["tipo"], p["con_usuario"], p["legible"]) == \
        ("Residencial AR", "8.8.8.8:8000", "http", True, True)
    assert "s3creto" not in str(proxies.listar("p:ana")) and "ana:" not in str(p)
    assert proxies.resolver("p:ana", "guardado:residencial ar") == PX
    assert proxies.resolver("p:ana", "http://9.9.9.9:1") == "http://9.9.9.9:1"
    for archivo in tmp_path.glob("fisherboy.db*"):
        crudo = archivo.read_bytes()
        assert b"s3creto" not in crudo and b"8.8.8.8" not in crudo and b"p:ana" not in crudo
    assert proxies.borrar("p:ana", p["id"]) and proxies.listar("p:ana") == []


def test_lo_de_otro_no_se_ve_ni_se_usa_ni_se_borra(proxies):
    p = proxies.guardar("p:ana", "casa", PX)
    assert proxies.listar("p:beto") == [] and proxies.borrar("p:beto", p["id"]) is False
    for dueno in ("p:beto", None, ""):
        with pytest.raises(ValueError, match="casa"):
            proxies.resolver(dueno, "guardado:casa")


def test_una_fila_copiada_a_otro_dueno_no_sirve(proxies):
    from app.almacen import resumen_dueno
    proxies.guardar("p:ana", "casa", PX)
    with proxies._almacen.conexion() as con:
        con.execute("UPDATE proxies SET dueno = ?", (resumen_dueno("p:beto"),))
    with pytest.raises(ValueError):
        proxies.resolver("p:beto", "guardado:casa")


def test_el_mismo_nombre_lo_cambia_y_el_tope_se_respeta(proxies):
    a = proxies.guardar("p:ana", "casa", PX)
    b = proxies.guardar("p:ana", "CASA", "socks5://8.8.4.4:1080")
    assert a["id"] == b["id"] and [x["servidor"] for x in proxies.listar("p:ana")] == ["8.8.4.4:1080"]
    proxies.guardar("p:ana", "dos", PX)
    proxies.guardar("p:ana", "tres", PX)
    with pytest.raises(Lleno):
        proxies.guardar("p:ana", "cuatro", PX)
    proxies.guardar("p:ana", "tres", PX)                    # cambiar uno no cuenta como nuevo
    proxies.guardar("p:beto", "cuatro", PX)                 # el tope es de cada uno


def test_con_otra_secret_key_se_lista_para_borrarlo_y_nada_mas(proxies):
    proxies.guardar("p:ana", "casa", PX)
    otro = ProxiesGuardados(proxies._almacen, "otra-clave-0123456789012345678901")
    fila = otro.listar("p:ana")[0]
    assert fila["legible"] is False and "servidor" not in fila
    with pytest.raises(ValueError):
        otro.resolver("p:ana", "guardado:casa")
    assert otro.borrar("p:ana", fila["id"])


@pytest.mark.parametrize("carpeta,clave", [("no-existe", CLAVE), ("", "")])
def test_sin_volumen_o_sin_clave_no_guarda(tmp_path, carpeta, clave):
    p = ProxiesGuardados(Almacen(str(tmp_path / carpeta)), clave)
    assert p.disponible() is False and p.listar("p:ana") == []
    with pytest.raises(AlmacenNoDisponible):
        p.guardar("p:ana", "casa", PX)


# --- las rutas -------------------------------------------------------------------------------
@pytest.fixture
def cliente(client_factory, tmp_path, monkeypatch):
    monkeypatch.setattr(auth, "_PASSWORDS", {"dios": "zeus", "angel": "gabriel", "humano": "eva"})
    monkeypatch.setattr(auth, "API_TOKEN", None)
    monkeypatch.delenv("FISHERBOY_OPEN_GOD", raising=False)
    monkeypatch.delenv("HUMAN_OPEN", raising=False)
    c = client_factory(COOKIE_SECURE="0", DATA_DIR=str(tmp_path), SECRET_KEY=CLAVE)

    def como(rol=None, sub=None):
        c.cookies.clear()
        if rol:
            c.cookies.set(auth.COOKIE_NAME, auth.make_token(rol, sub=sub))
        return c
    return como


def test_un_proxy_guardado_se_usa_por_su_nombre_sin_que_la_clave_vuelva(cliente, fake_queue):
    c = cliente(**ANA)
    r = c.post("/api/proxies", json={"nombre": "casa", "proxy": PX})
    assert r.status_code == 201 and "s3creto" not in r.text
    lista = c.get("/api/proxies")
    assert lista.json()["disponible"] is True and "s3creto" not in lista.text
    r = c.post("/api/jobs", json={"url": "https://1.1.1.1/", "proxy": "guardado:casa"})
    assert r.status_code == 202, r.text
    sobre = fake_queue.get(r.json()["job_id"])
    assert sobre.meta["proxy"] == PX                                    # lo que ve el worker
    assert "s3creto" not in c.get(f"/api/jobs/{sobre.job_id}").text     # y nadie más
    r = c.post("/api/lotes", json={"urls": ["https://1.1.1.1/", "https://8.8.8.8/"],
                                   "proxy": "guardado:casa"})
    assert r.status_code == 202, r.text


def test_las_rutas_de_otro_o_sin_permiso(cliente):
    pid = cliente(**ANA).post("/api/proxies", json={"nombre": "casa", "proxy": PX}).json()["id"]
    c = cliente(**BETO)
    assert c.get("/api/proxies").json()["proxies"] == []
    assert c.delete(f"/api/proxies/{pid}").status_code == 404
    r = c.post("/api/jobs", json={"url": "https://1.1.1.1/", "proxy": "guardado:casa"})
    assert r.status_code == 400 and "guardado" in r.json()["detail"]
    for metodo, ruta in (("get", "/api/proxies"), ("post", "/api/proxies"),
                         ("delete", f"/api/proxies/{pid}")):
        k = {"json": {"nombre": "x", "proxy": PX}} if metodo == "post" else {}
        assert getattr(cliente("humano", "u-eva"), metodo)(ruta, **k).status_code == 403
        assert getattr(cliente(), metodo)(ruta, **k).status_code == 401
    assert cliente(**ANA).delete(f"/api/proxies/{pid}").status_code == 204


@pytest.mark.parametrize("cuerpo", [
    {"nombre": "", "proxy": PX}, {"nombre": "x" * 61, "proxy": PX}, {"nombre": "x", "proxy": ""},
    {"nombre": "x", "proxy": "http://127.0.0.1:6379"}, {"nombre": "x", "proxy": "ftp://8.8.8.8:1"},
    {"nombre": "x", "proxy": "guardado:otro"}, {"nombre": 7, "proxy": PX},
])
def test_uno_mal_armado_o_interno_no_se_guarda(cliente, cuerpo):
    c = cliente(**ANA)
    assert c.post("/api/proxies", json=cuerpo).status_code == 400
    assert c.get("/api/proxies").json()["proxies"] == []


# --- las cookies pegadas ---------------------------------------------------------------------
DESPUES = int(time.time()) + 9999
NETSCAPE = (f"# Netscape HTTP Cookie File\n#HttpOnly_.ej.com\tTRUE\t/\tTRUE\t{DESPUES}\tsid\tabc\n"
            "www.ej.com\tFALSE\t/a\tFALSE\t0\tvista\t1\n"
            f".banco.com\tTRUE\t/\tTRUE\t{DESPUES}\tajena\tzzz\n"
            ".ej.com\tTRUE\t/\tTRUE\t1000\tvieja\tx\n")


def test_un_cookies_txt_guarda_solo_las_vigentes_de_ese_sitio():
    cs = cookies_a_estado(NETSCAPE, "https://www.ej.com/nota")["cookies"]
    assert [c["name"] for c in cs] == ["sid", "vista"]
    assert cs[0] == {"name": "sid", "value": "abc", "domain": ".ej.com", "path": "/",
                     "expires": DESPUES, "httpOnly": True, "secure": True, "sameSite": "Lax"}
    assert cs[1]["expires"] == -1 and cs[1]["path"] == "/a" and cs[1]["secure"] is False


@pytest.mark.parametrize("url,dominio", [
    ("https://www.ej.com/x", ".ej.com"), ("https://app.ej.com/", ".app.ej.com"),
    ("http://93.184.216.34/", "93.184.216.34"),
])
def test_nombre_igual_valor_es_del_sitio_que_se_pidio(url, dominio):
    cs = cookies_a_estado("a=1; __Host-b=2=2", url)["cookies"]
    assert [(c["name"], c["value"]) for c in cs] == [("a", "1"), ("__Host-b", "2=2")]
    assert cs[0]["domain"] == dominio and cs[0]["secure"] is url.startswith("https")
    assert not cs[1]["domain"].startswith(".") and cs[1]["secure"] is True


def test_el_json_de_una_extension_y_uno_de_nombre_valor():
    cs = cookies_a_estado(json.dumps([
        {"name": "a", "value": "1", "domain": ".ej.com", "secure": True,
         "sameSite": "no_restriction", "expirationDate": DESPUES + 0.5},
        {"name": "b", "value": "2", "domain": "ej.com", "secure": False,
         "sameSite": "no_restriction", "session": True}]), "https://ej.com")
    assert [(c["sameSite"], c["expires"]) for c in cs["cookies"]] == [("None", DESPUES + 0.5), ("Lax", -1)]
    assert cookies_a_estado('{"a": "1"}', "https://ej.com")["cookies"][0]["name"] == "a"


@pytest.mark.parametrize("texto,url,pista", [
    ("", "https://ej.com", "ninguna cookie"), ("hola", "https://ej.com", "ninguna cookie"),
    ("a=1", "", "dirección"), ("a=1", "ej.com", "dirección"),
    (NETSCAPE, "https://otro.org", "banco.com"),
    (".ej.com\tTRUE\t/\tTRUE\t1000\tvieja\tx", "https://ej.com", "vencieron"),
])
def test_lo_que_no_sirve_se_explica(texto, url, pista):
    with pytest.raises(ValueError, match=pista):
        cookies_a_estado(texto, url)


def test_las_cookies_pegadas_quedan_como_una_sesion_del_dueno(cliente, fake_queue):
    c = cliente(**ANA)
    r = c.post("/api/sesiones", json={"nombre": "Mi Diario", "url": "https://www.ej.com/", "cookies": NETSCAPE})
    assert r.status_code == 201 and "abc" not in r.text
    assert r.json()["nombre"] == "mi-diario" and r.json()["cookies"] == 2
    assert [(s["nombre"], s["sitio"]) for s in c.get("/api/sesiones").json()["sesiones"]] == \
        [("mi-diario", "ej.com")]
    estado = BrowserSessionStore(fake_queue._r).load("p:u-ana", "mi-diario")
    assert estado["cookies"][0]["value"] == "abc"                       # donde la busca el worker
    assert cliente(**BETO).get("/api/sesiones").json()["sesiones"] == []
    assert cliente("humano", "u-eva").post("/api/sesiones", json={}).status_code == 403
    assert cliente(**ANA).post("/api/sesiones", json={"nombre": "x", "cookies": "a=1"}).status_code == 400


@pytest.mark.browser
def test_chromium_acepta_la_sesion_armada():
    """Con un Chromium propio, que se cierra: el compartido (`chromium`) deja abierto el bucle de
    eventos en el hilo principal, y las pruebas del MCP que vienen después usan `asyncio.run`."""
    from playwright.sync_api import sync_playwright

    estado = cookies_a_estado(NETSCAPE.replace("ej.com", "ejemplo.com"), "https://www.ejemplo.com/")
    estado["cookies"] += cookies_a_estado("a=1; __Host-b=2; __Secure-c=3", "https://www.ejemplo.com/")["cookies"]
    with sync_playwright() as pw:
        try:
            navegador = pw.chromium.launch()
        except Exception:  # noqa: BLE001  # pragma: no cover
            pytest.skip("Chromium de Playwright no disponible")
        ctx = navegador.new_context(storage_state=estado)
        nombres = {c["name"] for c in ctx.cookies("https://www.ejemplo.com/a")}
        navegador.close()
    assert nombres == {"sid", "vista", "a", "__Host-b", "__Secure-c"}
