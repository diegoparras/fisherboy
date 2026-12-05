"""La pantalla «Sesiones»: los logins guardados, para verlos, borrarlos y guardar uno nuevo.

Las pruebas en Chromium atajan `/api/sesiones` y el login en pantalla (`/api/browser-login`)
con un servidor de mentira. Las rutas de verdad se prueban en `test_sesiones_lista.py`.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path
from urllib.parse import unquote, urlsplit

import pytest

UI = Path(__file__).resolve().parent.parent / "app" / "ui"
JS = UI / "static" / "js"
IDIOMAS = ["es", "en", "fr", "pt", "it", "zh", "ja"]
T0 = 1_796_400_000
ENCABEZADOS = ["Nombre", "Sitio", "Guardada", "Vence", "Acciones"]


# --------------------------------------------------------------------------- lo que se sirve
@pytest.fixture(scope="module")
def html():
    return (UI / "index.html").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def scripts():
    return "\n".join(p.read_text(encoding="utf-8") for p in sorted(JS.glob("*.js")))


@pytest.fixture(scope="module")
def textos():
    fuente = (UI / "i18n.js").read_text(encoding="utf-8")
    cortes = [(m.group(1), m.start()) for m in re.finditer(r"^    ([a-z]{2}): \{$", fuente, re.M)]
    assert [c[0] for c in cortes] == IDIOMAS
    out = {}
    for i, (idioma, desde) in enumerate(cortes):
        hasta = cortes[i + 1][1] if i + 1 < len(cortes) else len(fuente)
        out[idioma] = dict(re.findall(r'^\s*"([\w.]+)":\s*"((?:[^"\\]|\\.)*)",?\s*$',
                                      fuente[desde:hasta], re.M))
    return out


def _seccion(html: str) -> str:
    desde = html.index('data-vistas="sesiones"')
    return html[desde:html.index("</section>", desde)]


def test_la_vista_trae_la_tabla_y_el_formulario_de_una_nueva(html):
    seccion = _seccion(html)
    for id_ in ("ses-tabla", "ses-resumen", "ses-nueva", "ses-cuerpo", "ses-n-abrir"):
        assert f'id="{id_}"' in seccion, id_
    for campo in ("nombre", "url"):
        assert re.search(rf'<label for="ses-n-{campo}" data-i18n="ses\.[\w.]+">', seccion), campo
    assert re.search(r'<form class="[^"]*\bhidden\b[^"]*" id="ses-n-form"', seccion), "arranca plegado"
    for id_ in ("ses-memoria", "ses-aviso"):
        assert re.search(rf'<p class="[^"]*\bhidden\b[^"]*" id="{id_}" role="status"', seccion), id_
    assert re.search(r'<p class="[^"]*\bhidden\b[^"]*" id="ses-n-error" role="alert"', seccion)


def test_el_item_del_menu_va_despues_de_recetas(html):
    nav = html[html.index('<nav id="nav"'):html.index("</nav>")]
    assert nav.index('data-vista="recetas"') < nav.index('data-vista="sesiones"') \
        < nav.index('data-i18n="nav.g.sistema"')


def test_la_tabla_es_la_comun():
    ses = (JS / "sesiones.js").read_text(encoding="utf-8")
    assert ses.count("montarTabla(") == 1 and 'id: "sesiones"' in ses
    assert "<table" not in ses


def test_los_textos_estan_en_los_siete_idiomas(html, scripts, textos):
    usadas = set(re.findall(r'data-i18n(?:-ph|-aria|-title|-html)?="(ses\.[\w.]+)"', html))
    usadas |= set(re.findall(r'"(ses\.[\w.]*\w)"', scripts))
    assert len(usadas) >= 12
    propias_es = {k for k in textos["es"] if k.startswith("ses.")}
    assert usadas <= propias_es, sorted(usadas - propias_es)
    assert propias_es <= usadas, f"textos que nadie usa: {sorted(propias_es - usadas)}"
    for idioma in IDIOMAS:
        propias = {k for k in textos[idioma] if k.startswith("ses.")}
        assert propias == propias_es, f"{idioma}: {sorted(propias ^ propias_es)}"
        assert all(textos[idioma][k].strip() for k in propias), idioma
    for clave in sorted(propias_es | {"nav.v.sesiones", "vista.sesiones.sub", "tabla.col.guardada",
                                      "tabla.col.vence"}):
        distintos = {textos[i][clave] for i in IDIOMAS}
        assert len(distintos) >= 5, f"{clave}: hay idiomas sin traducir"


@pytest.mark.parametrize("clave,marcas", [("ses.resumen", ["{n}"]), ("ses.borrar.cuerpo", ["{nombre}"]),
                                          ("ses.guardada", ["{nombre}"])])
def test_los_textos_con_hueco_lo_conservan(textos, clave, marcas):
    for idioma in IDIOMAS:
        for marca in marcas:
            assert marca in textos[idioma][clave], f"{idioma}: {clave} sin {marca}"


def test_el_aviso_de_memoria_dice_que_configurar(textos):
    for idioma in IDIOMAS:
        assert "DATA_DIR" in textos[idioma]["ses.memoria"] and "SECRET_KEY" in textos[idioma]["ses.memoria"], idioma


# --------------------------------------------------------------------------- el servidor de mentira
def _ses(i: int = 1, **extra) -> dict:
    base = {"nombre": f"portal-{i}", "sitio": f"portal{i}.example.com", "actualizada": T0 + i * 60,
            "vence": T0 + 30 * 86_400 + i}
    return {**base, **extra}


class Falso:
    """Lo que contestan `/api/sesiones` y el login en pantalla, y qué les pidieron."""

    def __init__(self, sesiones=(), *, persistentes=True, roto=False):
        self.sesiones = [dict(s) for s in sesiones]
        self.persistentes, self.roto = persistentes, roto
        self.llamadas: list[tuple] = []

    def __call__(self, pagina):
        pagina.route(re.compile(r"/api/sesiones(?:[/?]|$)"), self._sesiones)
        pagina.route(re.compile(r"/api/browser-login/"), self._login)

    def pedidos(self, metodo: str, ruta: str | None = None) -> list[tuple]:
        return [ll for ll in self.llamadas if ll[0] == metodo and (ruta is None or ll[1] == ruta)]

    def _sesiones(self, ruta):
        pedido = ruta.request
        resto = unquote(urlsplit(pedido.url).path.split("/api/sesiones", 1)[1].strip("/"))
        self.llamadas.append((pedido.method, "sesiones/" + resto, None))
        if self.roto:
            return ruta.fulfill(status=500, json={"detail": "roto"})
        if resto == "":
            return ruta.fulfill(json={"sesiones": self.sesiones, "persistentes": self.persistentes})
        antes = len(self.sesiones)
        self.sesiones = [s for s in self.sesiones if s["nombre"] != resto]
        if len(self.sesiones) == antes:
            return ruta.fulfill(status=404, json={"detail": "Esa sesión no está guardada."})
        return ruta.fulfill(status=204, body="")

    def _login(self, ruta):
        pedido = ruta.request
        resto = urlsplit(pedido.url).path.split("/api/browser-login/", 1)[1]
        cuerpo = json.loads(pedido.post_data) if pedido.post_data else None
        if not resto.endswith("/frame"):
            self.llamadas.append((pedido.method, "login/" + resto, cuerpo))
        if resto == "start":
            self.nombre = cuerpo["session"]
            return ruta.fulfill(json={"token": "l" * 32, "ancho": 1280, "alto": 800})
        if resto.endswith("/save"):
            self.sesiones.insert(0, _ses(9, nombre=self.nombre, actualizada=T0 + 9999))
            return ruta.fulfill(json={"ok": True, "session": self.nombre})
        if resto.endswith("/frame"):
            return ruta.fulfill(status=202, body="")
        return ruta.fulfill(json={"ok": True})


def _abrir(abrir_ui, falso: Falso, **kw):
    p = abrir_ui("#/sesiones", antes=falso, **kw)
    p.wait_for_selector("#ses-tabla .paginador, #ses-aviso:not(.hidden)")
    return p


def _celdas(p, columna: int) -> list[str]:
    return p.locator(f"#ses-tabla tbody tr td:nth-child({columna})").all_inner_texts()


def _esperar(p, condicion, que: str = "", segundos: float = 5.0) -> None:
    limite = time.time() + segundos
    while time.time() < limite:
        if condicion():
            return
        p.wait_for_timeout(50)
    raise AssertionError(f"no pasó a tiempo: {que}")


# --------------------------------------------------------------------------- en el navegador
@pytest.mark.browser
def test_la_tabla_muestra_las_sesiones_y_nunca_pide_su_estado(abrir_ui):
    falso = Falso([_ses(2), _ses(1, vence=None)])
    p = _abrir(abrir_ui, falso)
    encabezados = [t.strip() for t in p.locator("#ses-tabla thead th").all_text_contents()]
    assert encabezados == ENCABEZADOS
    assert _celdas(p, 1) == ["portal-2", "portal-1"]
    assert _celdas(p, 2)[0] == "portal2.example.com"
    assert _celdas(p, 3)[0] == p.evaluate(f"tablaFecha({T0 + 120})")
    assert _celdas(p, 4)[1] == "—"
    assert p.text_content("#ses-resumen") == p.evaluate("T('ses.resumen', { n: 2 })")
    assert p.is_hidden("#ses-memoria")
    # Lo único que se pidió es la lista: ni una ruta que traiga cookies. (Al cargar, la página
    # pregunta si el servidor tiene el login por escritorio: eso no es de una sesión.)
    pedidas = {ll[1] for ll in falso.llamadas} - {"login/vnc/available"}
    assert pedidas == {"sesiones/"}
    assert p.errores == []


@pytest.mark.browser
def test_si_no_son_persistentes_lo_avisa(abrir_ui):
    p = _abrir(abrir_ui, Falso([_ses(1)], persistentes=False))
    assert p.is_visible("#ses-memoria")


@pytest.mark.browser
def test_si_el_servidor_falla_lo_dice(abrir_ui):
    p = _abrir(abrir_ui, Falso(roto=True))
    assert p.text_content("#ses-aviso") == p.evaluate("T('ses.error')")


@pytest.mark.browser
def test_borrar_pide_confirmacion(abrir_ui):
    falso = Falso([_ses(2), _ses(1)])
    p = _abrir(abrir_ui, falso)
    p.locator("#ses-tabla tbody tr >> nth=0").locator('[data-ses="borrar"]').click()
    assert "portal-2" in p.text_content("#warn-body")
    p.click("#warn-cancel")
    assert falso.pedidos("DELETE") == []
    p.locator("#ses-tabla tbody tr >> nth=0").locator('[data-ses="borrar"]').click()
    p.click("#warn-ok")
    _esperar(p, lambda: _celdas(p, 1) == ["portal-1"], "se fue de la tabla")
    assert falso.pedidos("DELETE", "sesiones/portal-2")


@pytest.mark.browser
def test_nueva_abre_el_login_en_pantalla_y_al_guardar_aparece(abrir_ui):
    falso = Falso([_ses(1)])
    p = _abrir(abrir_ui, falso)
    p.click("#ses-nueva")
    p.wait_for_selector("#ses-n-form:not(.hidden)")
    # Sin nombre no abre nada.
    p.click("#ses-n-abrir")
    p.wait_for_selector("#ses-n-error:not(.hidden)")
    assert p.text_content("#ses-n-error") == p.evaluate("T('ses.faltaNombre')")
    p.fill("#ses-n-nombre", "mi-banco")
    p.fill("#ses-n-url", "banco.example.com/entrar")
    p.click("#ses-n-abrir")
    p.wait_for_selector("#rbmodal:not(.hidden)")
    (_, _, cuerpo), = falso.pedidos("POST", "login/start")
    assert cuerpo["session"] == "mi-banco" and cuerpo["url"] == "https://banco.example.com/entrar"
    p.click("#rb-save")
    p.wait_for_selector("#rbmodal", state="hidden")
    _esperar(p, lambda: "mi-banco" in _celdas(p, 1), "la nueva en la tabla")
    assert p.text_content("#ses-aviso") == p.evaluate("T('ses.guardada', { nombre: 'mi-banco' })")
    # El formulario de scrapear no se entera: su campo «Sesión» queda como estaba.
    assert p.input_value("#session") == ""


@pytest.mark.browser
def test_humano_no_ve_sesiones(abrir_ui):
    p = abrir_ui("#/sesiones", rol="humano")
    assert p.evaluate("vistaActual()") == "una-pagina"
    assert p.is_hidden(".nav-it[data-vista='sesiones']")


@pytest.mark.browser
def test_lo_que_llega_despues_de_cerrar_sesion_no_se_pinta(abrir_ui):
    falso = Falso([_ses(1)])
    p = _abrir(abrir_ui, falso)
    p.evaluate("irA('una-pagina')")
    # La lista tarda en llegar; mientras, se cierra la sesión: lo que llegue tarde no se pinta.
    p.evaluate("""() => { const f = window.fetch;
      window.fetch = (...a) => new Promise((r) => setTimeout(() => r(f(...a)), 800)); }""")
    p.evaluate("irA('sesiones')")
    p.evaluate("window.sesionesOlvidar()")
    p.wait_for_timeout(1500)
    assert "portal-1" not in _celdas(p, 1)
