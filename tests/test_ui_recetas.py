"""La pantalla «Recetas»: la biblioteca del agente, con su tabla, su formulario y sus acciones.

Las pruebas en Chromium atajan `/api/recetas` con un servidor de mentira (`Falso`): el de
prueba no tiene volumen de datos. Las rutas de verdad se prueban en `test_recetas.py`.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path
from urllib.parse import urlsplit

import pytest

UI = Path(__file__).resolve().parent.parent / "app" / "ui"
JS = UI / "static" / "js"
IDIOMAS = ["es", "en", "fr", "pt", "it", "zh", "ja"]
T0 = 1_796_400_000
ENCABEZADOS = ["Nombre", "Sitio", "Pasos", "Cambiada", "Acciones"]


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
    desde = html.index('data-vistas="recetas"')
    return html[desde:html.index("</section>", desde)]


def test_la_vista_trae_la_tabla_y_sus_botones(html):
    seccion = _seccion(html)
    for id_ in ("rec-tabla", "rec-resumen", "rec-nueva", "rec-importar", "rec-cuerpo"):
        assert f'id="{id_}"' in seccion, id_
    assert re.search(r'<input type="file" class="hidden" id="rec-archivo" accept="[^"]*application/json', seccion)
    for id_ in ("rec-sin-almacen", "rec-aviso"):
        assert re.search(rf'<p class="[^"]*\bhidden\b[^"]*" id="{id_}" role="status"', seccion), id_


def test_el_item_del_menu_va_despues_de_en_vivo(html):
    nav = html[html.index('<nav id="nav"'):html.index("</nav>")]
    assert nav.index('data-vista="en-vivo"') < nav.index('data-vista="recetas"') \
        < nav.index('data-i18n="nav.g.sistema"')


def test_la_tabla_es_la_comun(scripts):
    rec = (JS / "recetas.js").read_text(encoding="utf-8")
    assert rec.count("montarTabla(") == 1 and 'id: "recetas"' in rec
    assert "<table" not in rec


def test_el_formulario_tiene_cada_campo_con_su_etiqueta(html):
    desde = html.index('id="recModal"')
    modal = html[desde:html.index("</form>", desde)]
    assert 'role="dialog"' in modal and 'aria-labelledby="rec-form-tit"' in modal
    for campo in ("nombre", "url", "dominios", "pasos"):
        assert re.search(rf'<label for="rec-f-{campo}" data-i18n="rec\.form\.[\w.]+">', modal), campo
        assert re.search(rf'<(?:input|textarea) id="rec-f-{campo}"', modal), campo
    assert re.search(r'<button type="submit" id="rec-f-guardar"', modal)
    assert re.search(r'<p class="[^"]*\bhidden\b[^"]*" id="rec-f-error" role="alert"', modal)


def test_los_textos_estan_en_los_siete_idiomas(html, scripts, textos):
    usadas = set(re.findall(r'data-i18n(?:-ph|-aria|-title|-html)?="(rec\.[\w.]+)"', html))
    usadas |= set(re.findall(r'"(rec\.[\w.]*\w)"', scripts))
    assert len(usadas) >= 20
    propias_es = {k for k in textos["es"] if k.startswith("rec.")}
    assert usadas <= propias_es, sorted(usadas - propias_es)
    assert propias_es <= usadas, f"textos que nadie usa: {sorted(propias_es - usadas)}"
    for idioma in IDIOMAS:
        propias = {k for k in textos[idioma] if k.startswith("rec.")}
        assert propias == propias_es, f"{idioma}: {sorted(propias ^ propias_es)}"
        assert all(textos[idioma][k].strip() for k in propias), idioma
    for clave in sorted(propias_es | {"nav.v.recetas", "vista.recetas.sub", "tabla.col.sitio",
                                      "tabla.col.pasos", "tabla.col.cambiada"}):
        distintos = {textos[i][clave] for i in IDIOMAS}
        assert len(distintos) >= 5, f"{clave}: hay idiomas sin traducir"


@pytest.mark.parametrize("clave,marcas", [
    ("rec.resumen", ["{n}", "{tope}"]),
    ("rec.copia", ["{nombre}"]),
    ("rec.borrar.cuerpo", ["{nombre}"]),
    ("rec.importada", ["{nombre}"]),
])
def test_los_textos_con_hueco_lo_conservan(textos, clave, marcas):
    for idioma in IDIOMAS:
        for marca in marcas:
            assert marca in textos[idioma][clave], f"{idioma}: {clave} sin {marca}"


def test_el_aviso_sin_almacen_dice_que_configurar(textos):
    for idioma in IDIOMAS:
        assert "DATA_DIR" in textos[idioma]["rec.sinAlmacen"], idioma


# --------------------------------------------------------------------------- el servidor de mentira
def _rid(i: int) -> str:
    return f"{i:032x}"


def _receta(i: int = 1, **extra) -> dict:
    base = {"id": _rid(i), "nombre": f"Receta {i}", "sitio": f"portal{i}.example.com",
            "url": f"https://portal{i}.example.com/entrar", "dominios": [f"portal{i}.example.com"],
            "pasos": [{"do": "click", "sel": f"#b{j}"} for j in range(i)],
            "creada_en": T0 + i, "cambiada_en": T0 + i * 60}
    return {**base, **extra}


class Falso:
    """Lo que contesta `/api/recetas` en estas pruebas, y qué le pidieron."""

    def __init__(self, recetas=(), *, disponible=True, tope=200, rechaza=None, roto=False):
        self.recetas = [dict(r) for r in recetas]
        self.disponible, self.tope, self.rechaza, self.roto = disponible, tope, rechaza, roto
        self.llamadas: list[tuple] = []
        self.creadas = 0

    def __call__(self, pagina):
        pagina.route(re.compile(r"/api/recetas(?:[/?]|$)"), self._atender)

    def pedidos(self, metodo: str, ruta: str | None = None) -> list[tuple]:
        return [ll for ll in self.llamadas if ll[0] == metodo and (ruta is None or ll[1] == ruta)]

    def _atender(self, ruta):
        pedido = ruta.request
        resto = urlsplit(pedido.url).path.split("/api/recetas", 1)[1].strip("/")
        cuerpo = json.loads(pedido.post_data) if pedido.post_data else None
        self.llamadas.append((pedido.method, resto, cuerpo))
        if self.roto:
            return ruta.fulfill(status=500, json={"detail": "roto"})
        if resto == "":
            if pedido.method == "POST":
                if self.rechaza:
                    return ruta.fulfill(status=self.rechaza[0], json={"detail": self.rechaza[1]})
                self.creadas += 1
                nueva = {"id": _rid(900 + self.creadas), "sitio": urlsplit(cuerpo["url"]).hostname,
                         "dominios": [], "creada_en": T0 + 9000, "cambiada_en": T0 + 9000, **cuerpo}
                self.recetas.insert(0, nueva)
                return ruta.fulfill(status=201, json=nueva)
            lista = [{k: v for k, v in r.items() if k != "pasos"} | {"n_pasos": len(r["pasos"])}
                     for r in self.recetas]
            return ruta.fulfill(json={"recetas": lista if self.disponible else [], "tope": self.tope,
                                      "disponible": self.disponible})
        receta = next((r for r in self.recetas if r["id"] == resto), None)
        if receta is None:
            return ruta.fulfill(status=404, json={"detail": "Esa receta no existe."})
        if pedido.method == "DELETE":
            self.recetas.remove(receta)
            return ruta.fulfill(status=204, body="")
        if pedido.method == "PUT":
            if self.rechaza:
                return ruta.fulfill(status=self.rechaza[0], json={"detail": self.rechaza[1]})
            receta.update(cuerpo, cambiada_en=T0 + 9999)
        return ruta.fulfill(json=receta)


def _abrir(abrir_ui, falso: Falso, **kw):
    p = abrir_ui("#/recetas", antes=falso, **kw)
    p.wait_for_selector("#rec-tabla .paginador, #rec-sin-almacen:not(.hidden), #rec-aviso:not(.hidden)")
    return p


def _celdas(p, columna: int) -> list[str]:
    return p.locator(f"#rec-tabla tbody tr td:nth-child({columna})").all_inner_texts()


def _accion(p, cual: str, fila: int = 0):
    return p.locator(f"#rec-tabla tbody tr >> nth={fila}").locator(f'[data-rec="{cual}"]')


def _esperar(p, condicion, que: str = "", segundos: float = 5.0) -> None:
    limite = time.time() + segundos
    while time.time() < limite:
        if condicion():
            return
        p.wait_for_timeout(50)
    raise AssertionError(f"no pasó a tiempo: {que}")


# --------------------------------------------------------------------------- en el navegador
@pytest.mark.browser
def test_la_tabla_muestra_las_recetas_con_su_orden_y_su_paginador(abrir_ui):
    p = _abrir(abrir_ui, Falso([_receta(i) for i in (3, 2, 1)]))
    encabezados = [t.strip() for t in p.locator("#rec-tabla thead th").all_text_contents()]
    assert encabezados == ENCABEZADOS
    assert _celdas(p, 1) == ["Receta 3", "Receta 2", "Receta 1"]
    assert _celdas(p, 2)[0] == "portal3.example.com"
    assert _celdas(p, 3) == ["3", "2", "1"]
    assert p.text_content("#rec-resumen") == p.evaluate("T('rec.resumen', { n: 3, tope: 200 })")
    nombres = [b.get_attribute("data-rec") for b in _accion(p, "editar").locator("xpath=..").locator("button").all()]
    assert nombres == ["correr", "editar", "duplicar", "exportar", "borrar"]
    p.fill("#rec-tabla .tabla-filtro", "portal2")
    _esperar(p, lambda: _celdas(p, 1) == ["Receta 2"], "el filtro")
    assert p.errores == []


@pytest.mark.browser
def test_sin_almacen_muestra_el_cartel(abrir_ui):
    p = _abrir(abrir_ui, Falso(disponible=False))
    assert p.is_visible("#rec-sin-almacen") and p.is_hidden("#rec-cuerpo")


@pytest.mark.browser
def test_si_el_servidor_falla_lo_dice(abrir_ui):
    p = _abrir(abrir_ui, Falso(roto=True))
    assert p.text_content("#rec-aviso") == p.evaluate("T('rec.error')")


@pytest.mark.browser
def test_nueva_receta_se_guarda_con_lo_cargado(abrir_ui):
    falso = Falso()
    p = _abrir(abrir_ui, falso)
    p.click("#rec-nueva")
    p.wait_for_selector("#recModal:not(.hidden)")
    p.fill("#rec-f-nombre", "Comprobantes")
    p.fill("#rec-f-url", "https://portal.example.com/entrar")
    p.fill("#rec-f-dominios", "portal.example.com, Pagos.Example.com")
    p.fill("#rec-f-pasos", '[{"do": "click", "sel": "#entrar"}]')
    p.click("#rec-f-guardar")
    p.wait_for_selector("#recModal", state="hidden")
    (_, _, cuerpo), = falso.pedidos("POST", "")
    assert cuerpo == {"nombre": "Comprobantes", "url": "https://portal.example.com/entrar",
                      "dominios": ["portal.example.com", "pagos.example.com"],
                      "pasos": [{"do": "click", "sel": "#entrar"}]}
    _esperar(p, lambda: _celdas(p, 1) == ["Comprobantes"], "la nueva en la tabla")
    assert p.text_content("#rec-aviso") == p.evaluate("T('rec.creada')")


@pytest.mark.browser
def test_los_pasos_que_no_son_json_no_viajan(abrir_ui):
    falso = Falso()
    p = _abrir(abrir_ui, falso)
    p.click("#rec-nueva")
    p.fill("#rec-f-nombre", "Mal")
    p.fill("#rec-f-url", "https://portal.example.com/")
    p.fill("#rec-f-pasos", "[{ roto")
    p.click("#rec-f-guardar")
    p.wait_for_selector("#rec-f-error:not(.hidden)")
    assert p.text_content("#rec-f-error") == p.evaluate("T('rec.form.malJson')")
    assert falso.pedidos("POST") == []


@pytest.mark.browser
@pytest.mark.parametrize("codigo,detalle", [
    (400, "Paso #2: falta `sel`."),
    (409, "Llegaste al tope de 200 recetas."),
])
def test_lo_que_rechaza_el_servidor_se_ve_en_el_formulario(abrir_ui, codigo, detalle):
    falso = Falso(rechaza=(codigo, detalle))
    p = _abrir(abrir_ui, falso)
    p.click("#rec-nueva")
    p.fill("#rec-f-nombre", "X")
    p.fill("#rec-f-url", "https://portal.example.com/")
    p.fill("#rec-f-pasos", "[]")
    p.click("#rec-f-guardar")
    p.wait_for_selector("#rec-f-error:not(.hidden)")
    assert p.text_content("#rec-f-error") == detalle
    assert p.is_visible("#recModal")


@pytest.mark.browser
def test_editar_carga_la_receta_y_la_cambia(abrir_ui):
    falso = Falso([_receta(2)])
    p = _abrir(abrir_ui, falso)
    _accion(p, "editar").click()
    p.wait_for_selector("#recModal:not(.hidden)")
    assert p.input_value("#rec-f-nombre") == "Receta 2"
    assert p.input_value("#rec-f-dominios") == "portal2.example.com"
    assert json.loads(p.input_value("#rec-f-pasos")) == _receta(2)["pasos"]
    p.fill("#rec-f-nombre", "Receta cambiada")
    p.click("#rec-f-guardar")
    p.wait_for_selector("#recModal", state="hidden")
    (_, ruta, cuerpo), = falso.pedidos("PUT")
    assert ruta == _rid(2) and cuerpo["nombre"] == "Receta cambiada"
    _esperar(p, lambda: _celdas(p, 1) == ["Receta cambiada"], "el nombre nuevo")


@pytest.mark.browser
def test_duplicar_crea_una_copia(abrir_ui):
    falso = Falso([_receta(2)])
    p = _abrir(abrir_ui, falso)
    _accion(p, "duplicar").click()
    _esperar(p, lambda: falso.pedidos("POST"), "la copia")
    (_, _, cuerpo), = falso.pedidos("POST")
    original = _receta(2)
    assert cuerpo == {"nombre": p.evaluate("T('rec.copia', { nombre: 'Receta 2' })"),
                      "url": original["url"], "dominios": original["dominios"], "pasos": original["pasos"]}
    _esperar(p, lambda: len(_celdas(p, 1)) == 2, "la copia en la tabla")


@pytest.mark.browser
def test_borrar_pide_confirmacion(abrir_ui):
    falso = Falso([_receta(2), _receta(1)])
    p = _abrir(abrir_ui, falso)
    _accion(p, "borrar").click()
    assert "Receta 2" in p.text_content("#warn-body")
    p.click("#warn-cancel")
    assert falso.pedidos("DELETE") == []
    _accion(p, "borrar").click()
    p.click("#warn-ok")
    _esperar(p, lambda: _celdas(p, 1) == ["Receta 1"], "se fue de la tabla")
    assert falso.pedidos("DELETE", _rid(2))


@pytest.mark.browser
def test_exportar_baja_el_json_que_despues_se_importa(abrir_ui):
    falso = Falso([_receta(2)])
    p = _abrir(abrir_ui, falso)
    with p.expect_download() as bajada:
        _accion(p, "exportar").click()
    archivo = bajada.value
    assert archivo.suggested_filename.endswith(".json")
    exportada = json.loads(Path(archivo.path()).read_text(encoding="utf-8"))
    original = _receta(2)
    assert exportada == {"nombre": original["nombre"], "url": original["url"],
                         "dominios": original["dominios"], "pasos": original["pasos"]}
    # Lo que se exportó se vuelve a subir tal cual.
    p.set_input_files("#rec-archivo", files=[{"name": "receta.json", "mimeType": "application/json",
                                              "buffer": json.dumps(exportada).encode()}])
    _esperar(p, lambda: falso.pedidos("POST"), "la importación")
    (_, _, cuerpo), = falso.pedidos("POST")
    assert cuerpo == exportada
    p.wait_for_selector("#rec-aviso:not(.hidden)")
    assert p.text_content("#rec-aviso") == p.evaluate("T('rec.importada', { nombre: 'Receta 2' })")


@pytest.mark.browser
def test_importar_algo_que_no_es_una_receta_lo_dice(abrir_ui):
    falso = Falso()
    p = _abrir(abrir_ui, falso)
    p.set_input_files("#rec-archivo", files=[{"name": "x.json", "mimeType": "application/json",
                                              "buffer": b"no es json"}])
    p.wait_for_selector("#rec-aviso:not(.hidden)")
    assert p.text_content("#rec-aviso") == p.evaluate("T('rec.noImporto')")
    assert falso.pedidos("POST") == []


@pytest.mark.browser
def test_correr_abre_en_vivo_con_la_receta_cargada(abrir_ui):
    falso = Falso([_receta(2)])
    p = _abrir(abrir_ui, falso)
    _accion(p, "correr").click()
    p.wait_for_function("location.hash === '#/en-vivo'")
    _esperar(p, lambda: p.input_value("#ag-url") == _receta(2)["url"], "la dirección")
    assert p.input_value("#ag-dominios") == "portal2.example.com"
    assert json.loads(p.input_value("#ag-receta")) == _receta(2)["pasos"]


@pytest.mark.browser
def test_humano_no_ve_recetas(abrir_ui):
    p = abrir_ui("#/recetas", rol="humano")
    assert p.evaluate("vistaActual()") == "una-pagina"
    assert p.is_hidden(".nav-it[data-vista='recetas']")


@pytest.mark.browser
def test_lo_que_llega_despues_de_cerrar_sesion_no_se_pinta(abrir_ui):
    p = _abrir(abrir_ui, Falso([_receta(1)]))
    p.evaluate("irA('una-pagina')")
    # La lista tarda en llegar; mientras, se cierra la sesión: lo que llegue tarde no se pinta.
    p.evaluate("""() => { const f = window.fetch;
      window.fetch = (...a) => new Promise((r) => setTimeout(() => r(f(...a)), 800)); }""")
    p.evaluate("irA('recetas')")
    p.evaluate("window.recetasOlvidar()")
    p.wait_for_timeout(1500)
    assert "Receta 1" not in _celdas(p, 1)
