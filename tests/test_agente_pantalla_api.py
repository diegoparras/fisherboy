"""Lo que el agente necesita para tener pantalla (etapa 5 de la 2.0): la lista de sesiones
abiertas del dueño, si está encendido, y la fila que deja en el historial al terminar.

Lo que se cuida: que la lista sea sólo del dueño, y que la fila del historial no lleve
secretos, variables ni la traza.
"""
from __future__ import annotations

import json
import time

import pytest

from app.almacen import Almacen
from app.historial import Historial
from app.net import browser_agent as ba

DOMINIO = "portal.example.com"
URL = f"https://{DOMINIO}/inicio"


@pytest.fixture(autouse=True)
def _registro_limpio():
    ba._SESIONES.clear()
    yield
    ba._SESIONES.clear()


class _Falsa:
    """Una sesión de agente sin navegador."""

    def __init__(self, dueno="dios", estado="corriendo", *, hace_s=0.0, ia=False):
        self.dueno, self.estado, self.ia = dueno, estado, ia
        self.url, self.url_actual = URL, URL + "?paso=3"
        self.dominios = [DOMINIO]
        self.creada = time.monotonic() - hace_s
        self.error, self.resumen_texto, self.session = "", "", ""
        self.log = [{"do": "click", "sel": "#entrar", "ok": True},
                    {"do": "type", "sel": "#clave", "text": "{{secret:clave}}", "ok": True}]
        self.archivos = [{"n": 0, "nombre": "comprobantes.csv", "tipo": "text/csv", "bytes": 7},
                         {"n": 1, "nombre": "traza.zip", "tipo": "application/zip", "bytes": 4},
                         {"n": 2, "nombre": "../pagina rara.html", "tipo": "text/html", "bytes": 15}]
        self._blobs = [b"a;b\n1;2", b"PK..", b"<script>x</script>"]
        self.variables = {"cuit": "20111111112"}

    def vencida(self):
        return False

    def blob(self, i):
        return self._blobs[i]

    def cerrar(self):
        self.estado = "cerrado"


# --------------------------------------------------------------------------- la lista
def test_la_lista_trae_solo_las_del_dueno_lo_mas_nuevo_primero():
    ba._SESIONES.update({"vieja": _Falsa(hace_s=60), "nueva": _Falsa(ia=True, estado="humano"),
                         "ajena": _Falsa(dueno="p:otro")})
    lista = ba.listar("dios")
    assert [s["token"] for s in lista] == ["nueva", "vieja"]
    # `url` es donde está ahora; `inicio` y `dominios`, con qué arrancó (para guardar la receta
    # sugerida de una sesión retomada después de recargar).
    assert lista[0] == {"token": "nueva", "estado": "humano", "url": URL + "?paso=3", "ia": True,
                        "hace_s": 0, "inicio": URL, "dominios": [DOMINIO]}
    assert lista[1]["hace_s"] >= 59
    assert ba.listar("p:otro")[0]["token"] == "ajena" and ba.listar("p:nadie") == []


def test_la_lista_saca_las_vencidas():
    vencida = _Falsa()
    vencida.vencida = lambda: True
    ba._SESIONES.update({"v": vencida, "ok": _Falsa()})
    assert [s["token"] for s in ba.listar("dios")] == ["ok"]
    assert "v" not in ba._SESIONES


def test_la_ruta_de_la_lista(client_factory):
    ba._SESIONES.update({"mia": _Falsa(), "ajena": _Falsa(dueno="p:otro")})
    d = client_factory(AGENT_ALLOWED_DOMAINS=DOMINIO).get("/api/agent").json()
    assert d["encendido"] is True and d["max"] == ba.MAX_SESIONES
    assert [s["token"] for s in d["sesiones"]] == ["mia"]


def test_con_el_agente_apagado_la_lista_lo_dice(client_factory):
    ba._SESIONES["de-antes"] = _Falsa()        # de cuando estaba prendido
    d = client_factory(AGENT_ALLOWED_DOMAINS="").get("/api/agent").json()
    assert d == {"encendido": False, "max": ba.MAX_SESIONES, "sesiones": []}


@pytest.mark.parametrize("dominios,encendido,abierto", [
    ("", False, False), (DOMINIO, True, False), ("*", True, True)])
def test_me_dice_si_el_agente_esta_encendido(client_factory, dominios, encendido, abierto):
    me = client_factory(AGENT_ALLOWED_DOMAINS=dominios).get("/api/me").json()
    assert me["agente"] is encendido and me["agente_abierto"] is abierto


# --------------------------------------------------------------------------- el historial
@pytest.fixture
def historial(tmp_path):
    return Historial(Almacen(str(tmp_path)), str(tmp_path), dias=30, maximo=100, max_mb=20)


def test_una_sesion_terminada_deja_su_fila(historial):
    ses = _Falsa(estado="terminado")
    ses.resumen_texto = "Bajé los comprobantes de noviembre."
    assert historial.guardar_agente(ses, dueno="dios", rol="dios") is True
    (fila,) = historial.listar("dios")
    assert fila["vista"] == "agente" and fila["origen"] == "agente" and fila["estado"] == "ok"
    assert fila["url"] == URL and fila["pedido"]["url"] == URL and fila["secretos"] == []
    guardado = historial.leer("dios", fila["id"])
    assert "Bajé los comprobantes" in guardado["content_md"] and "#entrar" in guardado["content_md"]
    assert historial.archivo("dios", fila["id"], "comprobantes.csv") == b"a;b\n1;2"


def test_la_fila_no_lleva_la_traza_ni_variables_ni_nombres_peligrosos(historial):
    ses = _Falsa(estado="terminado")
    historial.guardar_agente(ses, dueno="dios", rol="dios")
    (fila,) = historial.listar("dios")
    assert "traza.zip" not in fila["archivos"]
    assert all("/" not in n and " " not in n and not n.startswith(".") for n in fila["archivos"])
    todo = json.dumps(historial.leer("dios", fila["id"])) + json.dumps(fila)
    assert "20111111112" not in todo and "traza.zip" not in todo


def test_una_sesion_con_error_deja_su_fila_con_el_motivo(historial):
    ses = _Falsa(estado="error")
    ses.error = "el paso #3 no encontró #buscar"
    historial.guardar_agente(ses, dueno="dios", rol="angel")
    (fila,) = historial.listar("dios")
    assert fila["estado"] == "error" and fila["rol"] == "angel"
    assert "#buscar" in historial.leer("dios", fila["id"])["content_md"]


@pytest.mark.parametrize("estado", ["cerrado", "corriendo", "humano"])
def test_lo_que_no_termino_no_deja_fila(historial, estado):
    assert historial.guardar_agente(_Falsa(estado=estado), dueno="dios", rol="dios") is False
    assert historial.listar("dios") == []


def test_sin_dueno_no_deja_fila(historial):
    assert historial.guardar_agente(_Falsa(estado="terminado"), dueno="", rol="dios") is False


def test_al_arrancar_se_engancha_el_historial(client_factory, tmp_path, monkeypatch):
    """La sesión avisa al terminar; la API deja la fila a nombre de quien la abrió."""
    capturado = {}

    def falso(url, **kw):
        capturado.update(kw)
        ses = _Falsa(dueno=kw["dueno"])
        ba._SESIONES["tok"] = ses
        return "tok", ses

    monkeypatch.setattr(ba, "abrir", falso)
    c = client_factory(AGENT_ALLOWED_DOMAINS=DOMINIO, DATA_DIR=str(tmp_path))
    assert c.post("/api/agent/start", json={"url": URL, "receta": [{"do": "wait", "s": 0}]}).status_code == 200
    terminada = _Falsa(estado="terminado")
    capturado["al_terminar"](terminada)
    filas = c.get("/api/historial").json()["filas"]
    assert [f["vista"] for f in filas] == ["agente"]
    archivo = c.get(f"/api/jobs/{filas[0]['id']}/artifacts/comprobantes.csv")
    assert archivo.status_code == 200 and archivo.content == b"a;b\n1;2"


def test_la_fila_lleva_el_rol_de_quien_la_abrio(client_factory, tmp_path, monkeypatch):
    from app.security import auth
    monkeypatch.setattr(auth, "_PASSWORDS", {"dios": "zeus", "angel": "gabriel", "humano": "eva"})
    monkeypatch.setattr(auth, "API_TOKEN", None)
    monkeypatch.delenv("FISHERBOY_OPEN_GOD", raising=False)
    capturado = {}

    def falso(url, **kw):
        capturado.update(kw)
        ba._SESIONES["tok"] = _Falsa(dueno=kw["dueno"])
        return "tok", ba._SESIONES["tok"]

    monkeypatch.setattr(ba, "abrir", falso)
    c = client_factory(AGENT_ALLOWED_DOMAINS=DOMINIO, DATA_DIR=str(tmp_path), COOKIE_SECURE="0")
    c.cookies.set(auth.COOKIE_NAME, auth.make_token("angel", sub="u-ana"))
    assert c.post("/api/agent/start", json={"url": URL, "receta": [{"do": "wait", "s": 0}]}).status_code == 200
    capturado["al_terminar"](_Falsa(estado="terminado"))
    (fila,) = c.get("/api/historial").json()["filas"]
    assert fila["rol"] == "angel"


def test_un_archivo_que_no_es_imagen_ni_pdf_se_baja_no_se_abre(client_factory, tmp_path):
    """Un .html bajado por el agente, servido «para ver» desde el mismo sitio, correría su
    código con la sesión de quien lo abre."""
    c = client_factory(DATA_DIR=str(tmp_path))
    ses = _Falsa(estado="terminado")
    c.app.state.ctx.historial.guardar_agente(ses, dueno="dios", rol="dios")
    fila = c.get("/api/historial").json()["filas"][0]
    (html,) = [n for n in fila["archivos"] if n.endswith(".html")]
    r = c.get(f"/api/jobs/{fila['id']}/artifacts/{html}")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/octet-stream")
    assert r.headers["content-disposition"].startswith("attachment")
    assert r.headers.get("x-content-type-options") == "nosniff"


def test_un_archivo_con_letras_de_otro_alfabeto_se_puede_bajar(client_factory, tmp_path):
    """Los nombres los pone el sitio: uno con letras que no son latinas no puede tirar un 500
    al bajarlo (el encabezado de la respuesta va en latin-1)."""
    c = client_factory(DATA_DIR=str(tmp_path))
    ses = _Falsa(estado="terminado")
    ses.archivos = [{"n": 0, "nombre": "Factura 日本 ñandú.csv", "tipo": "text/csv", "bytes": 7}]
    ses._blobs = [b"a;b\n1;2"]
    c.app.state.ctx.historial.guardar_agente(ses, dueno="dios", rol="dios")
    (nombre,) = c.get("/api/historial").json()["filas"][0]["archivos"]
    assert nombre.endswith(".csv") and nombre.isascii()
    r = c.get(f"/api/jobs/{c.get('/api/historial').json()['filas'][0]['id']}/artifacts/{nombre}")
    assert r.status_code == 200 and r.content == b"a;b\n1;2"
