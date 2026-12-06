"""Las pantallas de la extensión en Fisherboy: «Extensión de Chrome» (bajarla, los pasos y los
navegadores vinculados) y «vincular» (a donde lleva la extensión para recibir su token).

Las pruebas en Chromium atajan `/api/extension/*` con un servidor de mentira; las rutas de
verdad se prueban en `test_vinculos.py`.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from tests.conftest import ME_HUMANO

UI = Path(__file__).resolve().parent.parent / "app" / "ui"
JS = UI / "static" / "js"
IDIOMAS = ["es", "en", "fr", "pt", "it", "zh", "ja"]
T0 = 1_796_400_000
EXT = "abcdefghijklmnopabcdefghijklmnop"
CODIGO = "0123456789abcdef0123456789abcdef"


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


def _seccion(html: str, vista: str) -> str:
    desde = html.index(f'data-vistas="{vista}"')
    return html[desde:html.index("</section>", desde)]


def test_la_vista_trae_el_boton_los_pasos_y_la_tabla(html):
    s = _seccion(html, "extension")
    assert re.search(r'<a [^>]*id="ext-bajar"[^>]*href="/api/extension\.zip"', s)
    assert len(re.findall(r'data-i18n="ext\.paso\d"', s)) == 3
    for id_ in ("ext-tabla", "ext-resumen", "ext-todos"):
        assert f'id="{id_}"' in s, id_
    for id_ in ("ext-falta", "ext-aviso"):
        assert re.search(rf'<p class="[^"]*\bhidden\b[^"]*" id="{id_}" role="status"', s), id_


def test_la_vista_vincular_trae_el_formulario(html):
    s = _seccion(html, "vincular")
    for id_ in ("vin-form", "vin-nombre", "vin-ok", "vin-no", "vin-rol", "vin-aviso", "vin-listo"):
        assert f'id="{id_}"' in s, id_
    assert re.search(r'<input id="vin-nombre"[^>]*value="Chrome"', s)


def test_el_menu_de_usuario_la_ofrece_antes_de_acerca_de(html):
    menu = html[html.index('id="headerMenu"'):html.index("</header>")]
    assert 'id="extBtn"' in menu
    assert menu.index('id="extBtn"') < menu.index('id="aboutBtn"')
    assert re.search(r'<button class="menu-item hidden" id="extBtn"', menu), "arranca oculto"


def test_la_tabla_es_la_comun():
    ext = (JS / "extension.js").read_text(encoding="utf-8")
    assert 'id: "vinculos"' in ext and "montarTabla(" in ext
    assert "<table" not in ext


def test_los_textos_estan_en_los_siete_idiomas(html, scripts, textos):
    usadas = set(re.findall(r'data-i18n(?:-ph|-aria|-title|-html)?="(ext\.[\w.]+)"', html))
    usadas |= set(re.findall(r'"(ext\.[\w.]*\w)"', scripts))
    assert len(usadas) >= 15
    propias_es = {k for k in textos["es"] if k.startswith("ext.")}
    assert usadas <= propias_es, sorted(usadas - propias_es)
    assert propias_es <= usadas, f"textos que nadie usa: {sorted(propias_es - usadas)}"
    for idioma in IDIOMAS:
        propias = {k for k in textos[idioma] if k.startswith("ext.")}
        assert propias == propias_es, f"{idioma}: {sorted(propias ^ propias_es)}"
        assert all(textos[idioma][k].strip() for k in propias), idioma
    for clave in sorted(propias_es | {"nav.v.extension", "vista.extension.sub", "nav.v.vincular",
                                      "vista.vincular.sub", "tabla.col.creado", "tabla.col.quien"}):
        distintos = {textos[i][clave] for i in IDIOMAS}
        assert len(distintos) >= 5, f"{clave}: hay idiomas sin traducir"


@pytest.mark.parametrize("clave,marcas", [("ext.resumen", ["{n}"]), ("ext.revocar.cuerpo", ["{nombre}"]),
                                          ("ext.vin.rol", ["{rol}"]), ("ext.vin.error", ["{detalle}"])])
def test_los_textos_con_hueco_lo_conservan(textos, clave, marcas):
    for idioma in IDIOMAS:
        for marca in marcas:
            assert marca in textos[idioma][clave], f"{idioma}: {clave} sin {marca}"


def test_el_aviso_dice_que_configurar(textos):
    for idioma in IDIOMAS:
        assert "DATA_DIR" in textos[idioma]["ext.falta"] and "SECRET_KEY" in textos[idioma]["ext.falta"]


# --------------------------------------------------------------------------- el servidor de mentira
def _vin(i: int = 1, **extra) -> dict:
    return {"id": f"{i:032x}", "nombre": f"Chrome {i}", "creado": T0 + i * 60,
            "vence": T0 + 90 * 86_400 + i, **extra}


class Falso:
    def __init__(self, vinculos=(), *, disponible=True):
        self.vinculos = [dict(v) for v in vinculos]
        self.disponible = disponible
        self.llamadas: list[tuple] = []

    def __call__(self, pagina):
        pagina.route(re.compile(r"/api/extension/"), self._extension)

    def pedidos(self, metodo: str, ruta: str | None = None) -> list[tuple]:
        return [ll for ll in self.llamadas if ll[0] == metodo and (ruta is None or ll[1] == ruta)]

    def _extension(self, ruta):
        pedido = ruta.request
        partes = urlsplit(pedido.url)
        resto = partes.path.split("/api/extension/", 1)[1]
        cuerpo = json.loads(pedido.post_data) if pedido.post_data else None
        self.llamadas.append((pedido.method, resto, cuerpo, parse_qs(partes.query)))
        if resto == "vinculos" and pedido.method == "GET":
            todos = parse_qs(partes.query).get("todos") == ["1"]
            filas = [{**v, "quien": "p:u-ana"} if todos else v for v in self.vinculos]
            return ruta.fulfill(json={"vinculos": filas if self.disponible else [],
                                      "disponible": self.disponible})
        if resto.startswith("vinculos/") and pedido.method == "DELETE":
            id_ = resto.split("/", 1)[1]
            antes = len(self.vinculos)
            self.vinculos = [v for v in self.vinculos if v["id"] != id_]
            if len(self.vinculos) == antes:
                return ruta.fulfill(status=404, json={"detail": "No hay un vínculo con ese id."})
            return ruta.fulfill(status=204, body="")
        if resto == "vincular" and pedido.method == "POST":
            nuevo = _vin(77, nombre=cuerpo["nombre"])
            self.vinculos.insert(0, nuevo)
            return ruta.fulfill(json={"token": "fbx_token-de-prueba.firma", "id": nuevo["id"],
                                      "vence": nuevo["vence"]})
        return ruta.fulfill(status=404, json={"detail": "no"})


def _esperar(p, condicion, que: str = "", segundos: float = 5.0) -> None:
    limite = time.time() + segundos
    while time.time() < limite:
        if condicion():
            return
        p.wait_for_timeout(50)
    raise AssertionError(f"no pasó a tiempo: {que}")


def _abrir(abrir_ui, falso: Falso, ruta="#/extension", **kw):
    p = abrir_ui(ruta, antes=falso, **kw)
    if ruta == "#/extension":
        p.wait_for_selector("#ext-tabla .paginador, #ext-aviso:not(.hidden), #ext-falta:not(.hidden)")
    return p


def _celdas(p, columna: int) -> list[str]:
    return p.locator(f"#ext-tabla tbody tr td:nth-child({columna})").all_inner_texts()


ME_HUMANO_EXT = {**ME_HUMANO, "caps": {**ME_HUMANO["caps"], "extension": True}}


# --------------------------------------------------------------------------- en el navegador
@pytest.mark.browser
def test_el_item_del_menu_de_usuario_abre_la_vista(abrir_ui):
    falso = Falso([_vin(1)])
    p = abrir_ui("", antes=falso)
    p.click("#menuBtn")
    assert p.is_visible("#extBtn")
    p.click("#extBtn")
    p.wait_for_selector("section[data-vistas='extension']:not(.hidden)")
    assert p.evaluate("location.hash") == "#/extension"
    p.wait_for_selector("#ext-tabla .paginador")
    assert _celdas(p, 1) == ["Chrome 1"]
    assert p.get_attribute("#ext-bajar", "href") == "/api/extension.zip"
    assert p.errores == []


@pytest.mark.browser
def test_la_tabla_filtra_ordena_y_pagina(abrir_ui):
    p = _abrir(abrir_ui, Falso([_vin(i) for i in range(1, 31)]))
    assert len(_celdas(p, 1)) == 25
    assert "30" in p.text_content("#ext-tabla .pag-info")
    p.fill("#ext-tabla .tabla-filtro", "Chrome 7")
    _esperar(p, lambda: sorted(_celdas(p, 1)) == ["Chrome 17", "Chrome 27", "Chrome 7"], "filtrar")
    p.fill("#ext-tabla .tabla-filtro", "")
    p.click("#ext-tabla thead button[data-col='0']")
    _esperar(p, lambda: _celdas(p, 1)[0] == "Chrome 1", "ordenar")
    assert p.text_content("#ext-resumen") == p.evaluate("T('ext.resumen', { n: 30 })")


@pytest.mark.browser
def test_revocar_pide_confirmacion_y_manda_el_delete(abrir_ui):
    falso = Falso([_vin(1), _vin(2)])
    p = _abrir(abrir_ui, falso)
    p.locator("#ext-tabla button[data-ext='revocar']").first.click()
    p.wait_for_selector("#warnmodal:not(.hidden)")
    assert "Chrome 1" in p.text_content("#warn-body")
    p.click("#warn-cancel")
    assert falso.pedidos("DELETE") == []
    p.locator("#ext-tabla button[data-ext='revocar']").first.click()
    p.click("#warn-ok")
    _esperar(p, lambda: falso.pedidos("DELETE"), "el DELETE")
    assert falso.pedidos("DELETE")[0][1] == "vinculos/" + _vin(1)["id"]
    _esperar(p, lambda: _celdas(p, 1) == ["Chrome 2"], "la tabla sin el revocado")


@pytest.mark.browser
def test_ver_los_de_todos_es_solo_de_dios(abrir_ui):
    falso = Falso([_vin(1)])
    p = _abrir(abrir_ui, falso)
    assert p.is_visible("#ext-todos")
    p.check("#ext-todos-check")
    _esperar(p, lambda: any(ll[3].get("todos") == ["1"] for ll in falso.pedidos("GET")), "pedir todos")
    _esperar(p, lambda: "p:u-ana" in p.text_content("#ext-tabla"), "la columna de quién")
    encabezados = [t.strip() for t in p.locator("#ext-tabla thead th").all_text_contents()]
    assert "De quién" in encabezados

    h = _abrir(abrir_ui, Falso([_vin(1)]), me=ME_HUMANO_EXT)
    assert h.is_hidden("#ext-todos")
    assert h.errores == []


@pytest.mark.browser
def test_humano_ve_la_vista(abrir_ui):
    p = abrir_ui("", antes=Falso(), me=ME_HUMANO_EXT)
    p.click("#menuBtn")
    assert p.is_visible("#extBtn")


@pytest.mark.browser
def test_sin_almacen_lo_avisa(abrir_ui):
    p = _abrir(abrir_ui, Falso(disponible=False))
    assert p.is_visible("#ext-falta")


# --------------------------------------------------------------------------- vincular
def _vincular(abrir_ui, falso, ext=EXT, codigo=CODIGO, runtime=None):
    def antes(pagina):
        falso(pagina)
        if runtime:
            pagina.add_init_script(runtime)
    p = abrir_ui(f"#/vincular?ext={ext}&codigo={codigo}", antes=antes)
    p.wait_for_selector("section[data-vistas='vincular']:not(.hidden)")
    return p


@pytest.mark.browser
def test_con_un_ext_invalido_no_deja_confirmar(abrir_ui):
    p = _vincular(abrir_ui, Falso(), ext="no-es-una-extension")
    assert p.is_hidden("#vin-form")
    assert p.text_content("#vin-aviso") == p.evaluate("T('ext.vin.invalido')")


@pytest.mark.browser
def test_sin_la_extension_revoca_lo_creado_y_lo_dice(abrir_ui):
    falso = Falso()
    p = _vincular(abrir_ui, falso, runtime="delete window.chrome;")
    assert p.is_visible("#vin-form") and p.input_value("#vin-nombre") == "Chrome"
    assert "dios" in p.text_content("#vin-rol")
    p.click("#vin-ok")
    _esperar(p, lambda: falso.pedidos("DELETE"), "revocar lo creado")
    assert falso.pedidos("POST", "vincular")[0][2] == {"nombre": "Chrome"}
    assert falso.pedidos("DELETE")[0][1] == "vinculos/" + _vin(77)["id"]
    _esperar(p, lambda: p.text_content("#vin-aviso") == p.evaluate("T('ext.vin.sinExtension')"), "el aviso")


@pytest.mark.browser
def test_con_la_extension_le_pasa_el_token(abrir_ui):
    falso = Falso()
    runtime = ("window.chrome = window.chrome || {}; window.__mensajes = [];"
               "window.chrome.runtime = { sendMessage(id, m, cb) { window.__mensajes.push([id, m]);"
               " setTimeout(() => cb({ ok: true }), 10); } };")
    p = _vincular(abrir_ui, falso, runtime=runtime)
    p.fill("#vin-nombre", "Chrome de la notebook")
    p.click("#vin-ok")
    p.wait_for_selector("#vin-listo:not(.hidden)")
    [[destino, mensaje]] = p.evaluate("window.__mensajes")
    assert destino == EXT
    assert mensaje == {"tipo": "vinculo", "codigo": CODIGO, "token": "fbx_token-de-prueba.firma",
                       "vence": _vin(77)["vence"]}
    assert falso.pedidos("DELETE") == []
    assert falso.pedidos("POST", "vincular")[0][2] == {"nombre": "Chrome de la notebook"}


@pytest.mark.browser
def test_cancelar_no_vincula_nada(abrir_ui):
    falso = Falso()
    p = _vincular(abrir_ui, falso)
    p.click("#vin-no")
    _esperar(p, lambda: p.evaluate("location.hash") == "#/una-pagina", "volver al inicio")
    assert falso.pedidos("POST") == []


# --------------------------------------------------------------------------- «Una página» con ?url=
@pytest.mark.browser
def test_una_pagina_con_url_la_precarga(abrir_ui):
    p = abrir_ui("#/una-pagina?url=" + "https%3A%2F%2Fejemplo.com%2Fcatalogo%3Fp%3D2")
    _esperar(p, lambda: p.input_value("#url") == "https://ejemplo.com/catalogo?p=2", "precargar")
    assert p.evaluate("location.hash") == "#/una-pagina"
    assert p.errores == []


@pytest.mark.browser
def test_una_pagina_no_precarga_lo_que_no_es_web(abrir_ui):
    p = abrir_ui("#/una-pagina?url=javascript%3Aalert(1)")
    p.wait_for_timeout(200)
    assert p.input_value("#url") == ""
