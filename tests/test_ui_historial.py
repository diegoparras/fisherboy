"""La pantalla del historial: lo guardado en una tabla, con ver, bajar, volver a lanzar y borrar.

Las pruebas en Chromium atajan `/api/historial` con un servidor de mentira (`Falso`): el de
prueba no tiene volumen de datos. Las rutas de verdad se prueban en `test_historial_api.py`.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

import pytest

from app.historial import _SECRETOS

UI = Path(__file__).resolve().parent.parent / "app" / "ui"
JS = UI / "static" / "js"
IDIOMAS = ["es", "en", "fr", "pt", "it", "zh", "ja"]
T0 = 1_796_400_000
SECRETOS = [nombre for nombre, _ in _SECRETOS] + ["actions"]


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


def test_la_vista_trae_la_tabla_el_aviso_y_borrar_todo(html):
    desde = html.index('data-vistas="historial"')
    seccion = html[desde:html.index("</section>", desde)]
    assert 'id="hist-tabla"' in seccion and 'id="hist-resumen"' in seccion
    assert re.search(r'<p class="[^"]*\bhidden\b[^"]*" id="hist-sin-almacen"[^>]*data-i18n="hist\.sinAlmacen"',
                     seccion), "el aviso de «sin almacén» arranca oculto"
    assert re.search(r'<button type="button"[^>]*id="hist-borrar-todo"', seccion)


def test_el_item_del_menu_va_en_scrapear(html):
    nav = html[html.index('<nav id="nav"'):html.index("</nav>")]
    assert nav.index('data-vista="video-y-audio"') < nav.index('data-vista="historial"') \
        < nav.index('data-i18n="nav.g.sistema"')


def test_la_tabla_es_la_comun(scripts):
    hist = (JS / "historial.js").read_text(encoding="utf-8")
    assert "montarTabla(" in hist and 'id: "historial"' in hist
    assert "<table" not in hist, "nada de tablas armadas a mano"


def test_los_textos_estan_en_los_siete_idiomas(html, scripts, textos):
    usadas = set(re.findall(r'data-i18n(?:-ph|-aria|-title|-html)?="(hist\.[\w.]+)"', html))
    usadas |= set(re.findall(r'"(hist\.[\w.]*\w)"', scripts))
    usadas |= {f"hist.secreto.{s}" for s in SECRETOS}       # se arman con el nombre del secreto
    assert len(usadas) >= 20
    propias_es = {k for k in textos["es"] if k.startswith("hist.")}
    assert usadas <= propias_es, sorted(usadas - propias_es)
    assert propias_es <= usadas, f"textos que nadie usa: {sorted(propias_es - usadas)}"
    for idioma in IDIOMAS:
        propias = {k for k in textos[idioma] if k.startswith("hist.")}
        assert propias == propias_es, f"{idioma}: {sorted(propias ^ propias_es)}"
        assert all(textos[idioma][k].strip() for k in propias), idioma
    for clave in sorted(propias_es):
        distintos = {textos[i][clave] for i in IDIOMAS}
        assert len(distintos) >= 5, f"{clave}: hay idiomas sin traducir"


@pytest.mark.parametrize("clave,marcas", [
    ("hist.resumen", ["{n}", "{tam}", "{dias}", "{maximo}"]),
    ("hist.relanzado.secretos", ["{lista}"]),
    ("hist.borrarUno.cuerpo", ["{url}"]),
    ("hist.borrarTodo.cuerpo", ["{n}"]),
])
def test_los_textos_con_hueco_lo_conservan(textos, clave, marcas):
    for idioma in IDIOMAS:
        for marca in marcas:
            assert marca in textos[idioma][clave], f"{idioma}: {clave} sin {marca}"


def test_el_aviso_de_sin_almacen_dice_que_configurar(textos):
    for idioma in IDIOMAS:
        assert "DATA_DIR" in textos[idioma]["hist.sinAlmacen"], idioma


# --------------------------------------------------------------------------- el servidor de mentira
def _id(i: int) -> str:
    return f"trabajo{i:04d}" + "a" * 21


def _fila(i: int = 1, **extra) -> dict:
    url = f"https://ejemplo.com/nota-{i}"
    base = {"id": _id(i), "rol": "dios", "url": url, "pedido_en": T0 + i * 60 - 5,
            "terminado_en": T0 + i * 60, "estado": "ok", "tier": 1, "modo": "directo",
            "formato": "markdown", "origen": "pantalla", "vista": "una-pagina",
            "pedido": {"url": url, "privacy_mode": "directo", "output_format": "markdown"},
            "secretos": [], "archivos": [], "bytes": 1000 * i, "sin_contenido": False}
    return {**base, **extra}


def _sobre(i: int = 1, **extra) -> dict:
    return {"job_id": _id(i), "source_url": f"https://ejemplo.com/nota-{i}", "status": "ok",
            "privacy_mode": "directo", "output_format": "markdown", "rol": "dios",
            "content_md": f"# Lo guardado {i}", "content_json": None, "tier_usado": 1,
            "anonimizado": False, "error": None, "meta": {}, **extra}


class Falso:
    """Lo que contesta `/api/historial` en estas pruebas, y qué le pidieron."""

    def __init__(self, filas=(), *, disponible=True, sobres=(), roto=False):
        self.filas, self.disponible, self.roto = list(filas), disponible, roto
        self.sobres = {s["job_id"]: s for s in sobres}
        self.llamadas: list[tuple[str, str]] = []

    def __call__(self, pagina):
        pagina.route("**/api/historial", self._lista)
        pagina.route("**/api/historial/*", self._uno)

    def _lista(self, ruta):
        metodo = ruta.request.method
        self.llamadas.append((metodo, ""))
        if self.roto:
            return ruta.fulfill(status=500, json={"detail": "roto"})
        if metodo == "DELETE":
            n = len(self.filas)
            self.filas.clear()
            return ruta.fulfill(json={"borrados": n})
        return ruta.fulfill(json={"disponible": self.disponible, "filas": self.filas,
                                  "ocupa": sum(f["bytes"] for f in self.filas),
                                  "topes": {"dias": 30, "maximo": 2000}})

    def _uno(self, ruta):
        metodo, job = ruta.request.method, ruta.request.url.rsplit("/", 1)[1]
        self.llamadas.append((metodo, job))
        if metodo == "DELETE":
            if self.roto:
                return ruta.fulfill(status=500, json={"detail": "roto"})
            self.filas[:] = [f for f in self.filas if f["id"] != job]
            return ruta.fulfill(json={"borrado": True})
        if job not in self.sobres:
            return ruta.fulfill(status=404, json={"detail": "eso no está en tu historial"})
        return ruta.fulfill(json=self.sobres[job])


def _abrir(abrir_ui, falso, **kw):
    p = abrir_ui("#/historial", antes=falso, **kw)
    p.wait_for_selector("#hist-tabla .paginador, #hist-sin-almacen:not(.hidden), "
                        "#hist-aviso:not(.hidden)")
    return p


def _celdas(p, columna: int) -> list[str]:
    return p.locator(f"#hist-tabla tbody tr td:nth-child({columna})").all_inner_texts()


def _encabezados(p) -> list[str]:
    """Como están escritos (el estilo los muestra en mayúsculas)."""
    return [t.strip() for t in p.locator("#hist-tabla thead th").all_text_contents()]


def _accion(p, cual: str, fila: int = 0):
    return p.locator(f'#hist-tabla tbody tr >> nth={fila}').locator(f'[data-hist="{cual}"]')


def _oculto(p, sel: str) -> bool:
    return p.evaluate("(s) => document.querySelector(s).classList.contains('hidden')", sel)


def _cuando(seg: int) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(seg))


# --------------------------------------------------------------------------- el menú
@pytest.mark.browser
def test_quien_tiene_historial_lo_ve_en_el_menu(abrir_ui):
    p = abrir_ui(antes=Falso())
    item = p.locator('#nav [data-vista="historial"]')
    assert item.is_visible() and item.inner_text().strip() == "Historial"
    item.click()
    p.wait_for_function("vistaActual() === 'historial'")
    assert p.evaluate("location.hash") == "#/historial"
    assert p.locator("#vista-tit").inner_text() == "Historial"
    assert p.locator("#crumb").inner_text() == "Scrapear / Historial"
    assert p.locator('section[data-vistas="historial"]').is_visible()
    assert not p.locator("#job-form").is_visible()
    assert p.errores == []


@pytest.mark.browser
def test_quien_no_tiene_historial_no_lo_ve_ni_entra_por_la_ruta(abrir_ui):
    from tests.conftest import ME_HUMANO
    p = abrir_ui("#/historial", me={**ME_HUMANO, "historial": False}, antes=Falso())
    assert not p.locator('#nav [data-vista="historial"]').is_visible()
    assert p.evaluate("location.hash") == "#/una-pagina"
    p = abrir_ui(me={**ME_HUMANO, "historial": True}, antes=Falso())      # un humano con dueño
    assert p.locator('#nav [data-vista="historial"]').is_visible()


# --------------------------------------------------------------------------- la tabla
@pytest.mark.browser
def test_la_tabla_lista_lo_guardado(abrir_ui):
    falso = Falso([_fila(3, vista="rastrear", bytes=1536), _fila(2, estado="error", bytes=300),
                   _fila(1, vista="redes", sin_contenido=True, bytes=2 * 1024 * 1024)])
    p = _abrir(abrir_ui, falso)
    assert _encabezados(p) == ["Cuándo", "Dirección", "Tipo", "Estado", "Tamaño", "Acciones"]
    assert _celdas(p, 1) == [_cuando(T0 + 180), _cuando(T0 + 120), _cuando(T0 + 60)]
    assert _celdas(p, 2) == ["https://ejemplo.com/nota-3", "https://ejemplo.com/nota-2",
                             "https://ejemplo.com/nota-1"]
    assert _celdas(p, 3) == ["Rastrear un sitio", "Una página", "Redes sociales"]
    estados = _celdas(p, 4)
    assert estados[0] == "listo" and estados[1] == "error"
    assert "listo" in estados[2] and "sin contenido" in estados[2]
    assert _celdas(p, 5) == ["1,5 KB", "300 B", "2 MB"]
    resumen = p.locator("#hist-resumen").inner_text()
    assert resumen.startswith("3 guardados") and "30 días" in resumen and "2000" in resumen
    assert p.locator("#hist-tabla tbody tr >> nth=0").locator("[data-hist]").count() == 4
    assert _oculto(p, "#hist-sin-almacen") and p.locator("#hist-borrar-todo").is_visible()
    assert p.errores == []


@pytest.mark.browser
def test_lo_que_vino_de_un_lote_lo_dice_en_el_tipo(abrir_ui):
    p = _abrir(abrir_ui, Falso([_fila(2, origen="lote"), _fila(1, origen="api")]))
    assert _celdas(p, 3) == ["Lote", "Una página"]
    p.locator("#hist-tabla .tabla-filtro").fill("lote")
    assert _celdas(p, 2) == ["https://ejemplo.com/nota-2"]


@pytest.mark.browser
def test_cada_accion_tiene_nombre_para_quien_no_ve_el_icono(abrir_ui):
    p = _abrir(abrir_ui, Falso([_fila(1)]))
    nombres = p.locator("#hist-tabla tbody tr [data-hist]").evaluate_all(
        "els => els.map(e => [e.dataset.hist, e.getAttribute('aria-label'), e.title, e.type])")
    assert [n[0] for n in nombres] == ["ver", "bajar", "relanzar", "borrar"]
    for _, aria, titulo, tipo in nombres:
        assert aria and aria == titulo and tipo == "button"
    assert p.locator("#hist-tabla tbody svg[aria-hidden='true']").count() == 4


@pytest.mark.browser
def test_filtro_orden_y_paginador(abrir_ui):
    filas = [_fila(i) for i in range(30, 0, -1)]
    filas[4]["url"] = "https://otro-sitio.org/unica"
    p = _abrir(abrir_ui, Falso(filas))
    assert p.locator("#hist-tabla .pag-info").inner_text() == "1–25 de 30"
    assert p.locator("#hist-tabla .pag-sel").input_value() == "25"
    p.locator('#hist-tabla .pag-nav button[data-pag="2"]:not([aria-label])').click()
    assert p.locator("#hist-tabla .pag-info").inner_text() == "26–30 de 30"
    p.locator("#hist-tabla .tabla-filtro").fill("otro-sitio")
    assert _celdas(p, 2) == ["https://otro-sitio.org/unica"]
    assert p.locator("#hist-tabla .pag-info").inner_text().startswith("1–1 de 1")
    p.locator("#hist-tabla .tabla-filtro").fill("")
    p.locator("#hist-tabla .tabla-orden >> nth=4").click()         # Tamaño, de menor a mayor
    assert _celdas(p, 5)[:3] == ["1000 B", "2 KB", "2,9 KB"]
    p.locator("#hist-tabla .tabla-orden >> nth=0").click()          # Cuándo, lo más viejo primero
    assert _celdas(p, 1)[0] == _cuando(T0 + 60)
    assert p.locator("#hist-tabla thead th >> nth=5").locator(".tabla-orden").count() == 0
    assert p.errores == []


@pytest.mark.browser
def test_el_filtro_busca_por_tipo_y_estado(abrir_ui):
    p = _abrir(abrir_ui, Falso([_fila(3, vista="rastrear"), _fila(2, estado="error"), _fila(1)]))
    p.locator("#hist-tabla .tabla-filtro").fill("rastrear")
    assert _celdas(p, 2) == ["https://ejemplo.com/nota-3"]
    p.locator("#hist-tabla .tabla-filtro").fill("error")
    assert _celdas(p, 2) == ["https://ejemplo.com/nota-2"]


@pytest.mark.browser
def test_sin_nada_guardado_la_tabla_lo_dice(abrir_ui):
    p = _abrir(abrir_ui, Falso([]))
    assert p.locator("#hist-tabla .tabla-vacio").is_visible()
    assert p.locator("#hist-resumen").inner_text().startswith("0 guardados")
    assert not p.locator("#hist-borrar-todo").is_visible()


@pytest.mark.browser
def test_sin_almacen_se_avisa_en_lugar_de_la_tabla(abrir_ui):
    p = _abrir(abrir_ui, Falso([], disponible=False))
    assert "DATA_DIR" in p.locator("#hist-sin-almacen").inner_text()
    assert _oculto(p, "#hist-cuerpo") and not p.locator("#hist-tabla").is_visible()
    assert not p.locator("#hist-borrar-todo").is_visible()
    assert p.errores == []


@pytest.mark.browser
def test_si_no_se_puede_cargar_se_dice(abrir_ui):
    p = _abrir(abrir_ui, Falso([_fila(1)], roto=True))
    assert "No se pudo cargar" in p.locator("#hist-aviso").inner_text()
    assert not p.locator("#hist-tabla").is_visible()


@pytest.mark.browser
def test_al_volver_a_entrar_se_actualiza(abrir_ui):
    falso = Falso([_fila(1)])
    p = _abrir(abrir_ui, falso)
    falso.filas.insert(0, _fila(2))
    p.evaluate("irA('novedades')")
    p.evaluate("irA('historial')")
    p.wait_for_function("document.querySelectorAll('#hist-tabla tbody tr').length === 2")
    assert p.locator("#hist-resumen").inner_text().startswith("2 guardados")


@pytest.mark.browser
def test_la_direccion_no_puede_meter_html(abrir_ui):
    mala = 'https://ejemplo.com/"><img src=x onerror="window.pinchado=1">'
    p = _abrir(abrir_ui, Falso([_fila(1, url=mala, origen="<b>x</b>")]))
    assert _celdas(p, 2) == [mala]
    assert p.locator("#hist-tabla tbody img").count() == 0
    assert p.evaluate("window.pinchado") is None


@pytest.mark.browser
def test_una_direccion_que_no_es_web_no_queda_como_enlace(abrir_ui):
    p = _abrir(abrir_ui, Falso([_fila(1, url="javascript:alert(1)")]))
    assert _celdas(p, 2) == ["javascript:alert(1)"]
    assert p.locator("#hist-tabla tbody td:nth-child(2) a").count() == 0


@pytest.mark.browser
def test_en_una_pantalla_angosta_la_pagina_no_se_desborda(abrir_ui):
    p = _abrir(abrir_ui, Falso([_fila(i) for i in range(1, 6)]), ancho=380)
    assert p.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    assert p.locator("#hist-tabla .tabla-scroll").is_visible()


@pytest.mark.browser
def test_en_una_pantalla_comun_las_acciones_entran_sin_correr_la_tabla(abrir_ui):
    """Con direcciones largas el borrar quedaba fuera de la vista y el tipo se partía en renglones."""
    larga = "https://ejemplo.com/blog/" + "una-direccion-bien-larga-" * 6
    filas = [_fila(i, url=larga + str(i), vista="rastrear") for i in range(1, 4)]
    p = _abrir(abrir_ui, Falso(filas), ancho=1280)
    assert p.evaluate("""(() => { const s = document.querySelector('#hist-tabla .tabla-scroll');
                         return s.scrollWidth <= s.clientWidth; })()""")
    assert _accion(p, "borrar").is_visible()
    # El tipo va en un solo renglón (un texto partido en dos tiene dos cajas).
    renglones = p.evaluate(
        "document.querySelector('#hist-tabla tbody td:nth-child(3) span').getClientRects().length")
    assert renglones == 1


@pytest.mark.browser
def test_cambiar_de_idioma_traduce_la_tabla_y_el_resumen(abrir_ui):
    p = _abrir(abrir_ui, Falso([_fila(1, vista="rastrear")]))
    p.locator("#hist-tabla .tabla-filtro").fill("nota")
    p.evaluate("() => { I18N.setLang('en'); reapplyI18n(); }")
    assert _encabezados(p)[:3] == ["When", "URL", "Type"]
    assert _celdas(p, 3) == ["Crawl a site"] and _celdas(p, 4) == ["done"]
    assert p.locator("#hist-resumen").inner_text().startswith("1 saved")
    assert _accion(p, "borrar").get_attribute("aria-label") == "Delete"
    assert p.locator("#hist-tabla .tabla-filtro").input_value() == "nota"   # no se rearma
    p.locator("#hist-tabla .tabla-filtro").fill("crawl")                     # y se filtra en inglés
    assert len(_celdas(p, 2)) == 1


# --------------------------------------------------------------------------- ver y bajar
@pytest.mark.browser
def test_ver_abre_el_resultado_con_el_visor_de_siempre(abrir_ui):
    falso = Falso([_fila(1)], sobres=[_sobre(1)])
    p = _abrir(abrir_ui, falso)
    _accion(p, "ver").click()
    p.wait_for_selector("#result-wrap:not(.hidden)")
    assert p.evaluate("location.hash") == "#/una-pagina"
    assert "Lo guardado 1" in p.locator("#result-body").inner_text()
    assert p.locator("#job-chip").inner_text().startswith("trabajo0001")
    assert p.locator("#dlcard").is_visible()
    assert ("GET", _id(1)) in falso.llamadas
    assert p.locator("#submit-btn").is_enabled()
    assert p.errores == []


@pytest.mark.browser
def test_ver_uno_que_quedo_sin_contenido_lo_dice(abrir_ui):
    falso = Falso([_fila(1, sin_contenido=True)],
                  sobres=[_sobre(1, content_md=None, meta={"sin_contenido": True})])
    p = _abrir(abrir_ui, falso)
    _accion(p, "ver").click()
    p.wait_for_selector("#result-wrap:not(.hidden)")
    assert "demasiado grande" in p.locator("#result-body").inner_text()


@pytest.mark.browser
def test_ver_uno_que_ya_no_esta_avisa_y_se_queda_en_el_historial(abrir_ui):
    p = _abrir(abrir_ui, Falso([_fila(1)]))                 # el servidor ya no lo tiene: 404
    _accion(p, "ver").click()
    p.wait_for_selector("#hist-aviso:not(.hidden)")
    assert "ya no está" in p.locator("#hist-aviso").inner_text()
    assert p.evaluate("location.hash") == "#/historial"


@pytest.mark.browser
def test_bajar_descarga_el_sobre_completo(abrir_ui):
    falso = Falso([_fila(1)], sobres=[_sobre(1)])
    p = _abrir(abrir_ui, falso)
    with p.expect_download() as bajada:
        _accion(p, "bajar").click()
    assert bajada.value.suggested_filename == "fisherboy-trabajo0001a-completo.json"
    assert json.loads(Path(bajada.value.path()).read_text(encoding="utf-8")) == _sobre(1)
    assert p.evaluate("location.hash") == "#/historial"     # bajar no cambia de pantalla


# --------------------------------------------------------------------------- volver a lanzar
PEDIDOS = [
    ("una-pagina", {"output_format": "json", "tier_hint": 2, "session": "mi-sitio",
                    "capture_api": True,
                    "actions": [{"do": "click", "sel": "#aceptar"}, {"do": "wait_for", "sel": ".x"}]}),
    ("rastrear", {"crawl_depth": 2, "max_pages": 30, "crawl_scope": "path"}),
    ("rastrear", {"paginate": True, "max_pages": 15}),
    ("rastrear", {"tarantula": True, "crawl_depth": 3, "max_pages": 12, "paginate": True}),
    ("redes", {"social": True, "max_posts": 250, "session": "mi-x"}),
    ("una-pagina", {"tier_hint": 0}),
    ("rastrear", {"crawl_depth": 1, "max_pages": 1}),
    ("una-pagina", {}),
]


@pytest.mark.browser
@pytest.mark.parametrize("vista,opciones", PEDIDOS)
def test_volver_a_lanzar_reproduce_el_pedido(abrir_ui, vista, opciones):
    """Ida y vuelta: lo que se guardó, cargado en el formulario, sale igual por POST /api/jobs."""
    pedido = {"url": "https://ejemplo.com/a-relanzar", "privacy_mode": "directo",
              "output_format": "markdown", **opciones}
    p = _abrir(abrir_ui, Falso([_fila(1, vista=vista, pedido=pedido)]))
    # El formulario venía con otra cosa cargada: no tiene que colarse en el pedido relanzado.
    p.evaluate("""() => {
      form.url.value = "https://otra.com"; form.tier.value = "1"; form.session.value = "vieja";
      form.capture_api.checked = true; form.paginate.checked = true; form.tarantula.checked = true;
      form.spider.value = "1"; form.max_pages.value = "99"; form.crawl_scope.value = "path";
      form.max_posts.value = "7"; form.output_format.value = "llms_txt";
      document.getElementById("actions").value = '[{"do": "scroll_until"}]';
      // Y los secretos de otro sitio: relanzar un trabajo no puede mandarlos a su dirección.
      document.getElementById("proxy").value = "9.9.9.9:8080";
      document.getElementById("px-host").value = "otro.proxy"; document.getElementById("px-pass").value = "x";
      document.getElementById("proxy-fields").classList.remove("hidden");
      form.cookies.value = "sid=de-otro-sitio"; cookiesBrowser = "chrome";
      document.querySelector('.mini-btn.bc[data-b="chrome"]').classList.add("on");
      form.captcha_api_url.value = "https://solver.ejemplo"; form.captcha_api_key.value = "clave";
    }""")
    _accion(p, "relanzar").click()
    assert p.evaluate("location.hash") == "#/" + vista
    assert p.locator("#url").input_value() == pedido["url"]
    assert not _oculto(p, "#relanzar-aviso")
    assert p.trabajos == [], "cargar no lanza: la persona revisa y aprieta el botón"
    p.locator("#submit-btn").click()
    p.wait_for_function("() => document.getElementById('relanzar-aviso').classList.contains('hidden')")
    assert p.trabajos == [pedido]
    assert p.errores == []


@pytest.mark.browser
def test_volver_a_lanzar_avisa_que_secretos_cargar_de_nuevo(abrir_ui):
    p = _abrir(abrir_ui, Falso([_fila(1, secretos=["proxy", "cookies", "actions"])]))
    _accion(p, "relanzar").click()
    aviso = p.locator("#relanzar-aviso").inner_text()
    assert "el proxy" in aviso and "las cookies" in aviso and "acciones" in aviso
    assert "hist.secreto" not in aviso
    assert p.locator("#cookies").input_value() == ""


@pytest.mark.browser
def test_volver_a_lanzar_vacia_los_secretos_que_habian_quedado_cargados(abrir_ui):
    """Las cookies de un sitio no viajan al relanzar un trabajo de otro: se cargan de nuevo."""
    p = _abrir(abrir_ui, Falso([_fila(1)]))
    p.evaluate("""() => {
      form.cookies.value = "sid=de-otro-sitio"; cookiesBrowser = "firefox";
      document.querySelector('.mini-btn.bc[data-b="firefox"]').classList.add("on");
      document.getElementById("bc-sel").textContent = "12 cookies cargadas";
      document.getElementById("proxy").value = "9.9.9.9:8080"; updateProxyChip();
    }""")
    _accion(p, "relanzar").click()
    assert p.locator("#cookies").input_value() == "" and p.locator("#proxy").input_value() == ""
    assert p.evaluate("cookiesBrowser") is None
    assert p.locator(".mini-btn.bc.on").count() == 0
    assert p.locator("#bc-sel").inner_text() == "" and p.locator("#proxy-chips").inner_text() == ""
    assert p.evaluate("contarAvanzadas()") == 0


@pytest.mark.browser
def test_volver_a_lanzar_sin_secretos_no_los_nombra(abrir_ui):
    p = _abrir(abrir_ui, Falso([_fila(1)]))
    _accion(p, "relanzar").click()
    aviso = p.locator("#relanzar-aviso").inner_text()
    assert "historial" in aviso and "seguridad" not in aviso


@pytest.mark.browser
def test_el_aviso_de_relanzar_se_va_al_volver_al_historial(abrir_ui):
    p = _abrir(abrir_ui, Falso([_fila(1)]))
    _accion(p, "relanzar").click()
    assert not _oculto(p, "#relanzar-aviso")
    p.evaluate("irA('historial')")
    p.evaluate("irA('una-pagina')")
    assert _oculto(p, "#relanzar-aviso")


@pytest.mark.browser
def test_relanzar_algo_de_una_vista_que_este_rol_no_tiene_cae_en_una_pagina(abrir_ui):
    from tests.conftest import ME_HUMANO
    pedido = {"url": "https://ejemplo.com/x", "privacy_mode": "directo",
              "output_format": "markdown", "crawl_depth": 2, "max_pages": 30}
    p = _abrir(abrir_ui, Falso([_fila(1, vista="rastrear", pedido=pedido)]),
               me={**ME_HUMANO, "historial": True})
    _accion(p, "relanzar").click()
    assert p.evaluate("location.hash") == "#/una-pagina"
    assert p.locator("#url").input_value() == "https://ejemplo.com/x"


@pytest.mark.browser
def test_relanzar_una_fila_con_una_vista_rara_cae_en_una_pagina(abrir_ui):
    """La vista viene del servidor: sólo se va a una del formulario."""
    p = _abrir(abrir_ui, Falso([_fila(1, vista="novedades")]))
    _accion(p, "relanzar").click()
    assert p.evaluate("location.hash") == "#/una-pagina"
    assert p.locator("#url").input_value() == "https://ejemplo.com/nota-1"


# --------------------------------------------------------------------------- borrar
@pytest.mark.browser
def test_borrar_uno_pide_confirmacion(abrir_ui):
    falso = Falso([_fila(3), _fila(2), _fila(1)])
    p = _abrir(abrir_ui, falso)
    p.locator("#hist-tabla .tabla-filtro").fill("nota")
    _accion(p, "borrar", 1).click()
    assert p.locator("#warnmodal").is_visible()
    assert "https://ejemplo.com/nota-2" in p.locator("#warn-body").inner_text()
    assert p.locator("#warn-ok").inner_text() == "Borrar"
    p.locator("#warn-cancel").click()
    assert not p.locator("#warnmodal").is_visible()
    assert len(_celdas(p, 2)) == 3 and not [c for c in falso.llamadas if c[0] == "DELETE"]

    _accion(p, "borrar", 1).click()
    p.locator("#warn-ok").click()
    p.wait_for_function("document.querySelectorAll('#hist-tabla tbody tr').length === 2")
    assert ("DELETE", _id(2)) in falso.llamadas
    assert _celdas(p, 2) == ["https://ejemplo.com/nota-3", "https://ejemplo.com/nota-1"]
    assert p.locator("#hist-resumen").inner_text().startswith("2 guardados · 3,9 KB")
    assert p.locator("#hist-tabla .tabla-filtro").input_value() == "nota"   # no se rearmó la tabla
    assert p.errores == []


@pytest.mark.browser
def test_el_cartel_de_confirmar_vuelve_a_su_texto_de_siempre(abrir_ui):
    """El cartel es compartido: después de un «Borrar», otro aviso no puede decir «Borrar»."""
    p = _abrir(abrir_ui, Falso([_fila(1)]))
    _accion(p, "borrar").click()
    p.locator("#warn-cancel").click()
    p.evaluate("warnModal('Otro aviso', 'cuerpo', () => {})")
    assert p.locator("#warn-ok").inner_text() == "Continuar igual"


@pytest.mark.browser
def test_si_borrar_falla_la_fila_queda_y_se_avisa(abrir_ui):
    falso = Falso([_fila(1)])
    p = _abrir(abrir_ui, falso)
    falso.roto = True
    _accion(p, "borrar").click()
    p.locator("#warn-ok").click()
    p.wait_for_selector("#hist-aviso:not(.hidden)")
    assert "No se pudo borrar" in p.locator("#hist-aviso").inner_text()
    assert len(_celdas(p, 2)) == 1


@pytest.mark.browser
def test_borrar_todo_pide_confirmacion_y_vacia(abrir_ui):
    falso = Falso([_fila(2), _fila(1)])
    p = _abrir(abrir_ui, falso)
    p.locator("#hist-borrar-todo").click()
    assert p.locator("#warnmodal").is_visible()
    assert "2" in p.locator("#warn-body").inner_text()
    p.locator("#warn-cancel").click()
    assert len(_celdas(p, 2)) == 2 and ("DELETE", "") not in falso.llamadas

    p.locator("#hist-borrar-todo").click()
    p.locator("#warn-ok").click()
    p.wait_for_selector("#hist-tabla .tabla-vacio")
    assert ("DELETE", "") in falso.llamadas
    assert p.locator("#hist-resumen").inner_text().startswith("0 guardados")
    assert not p.locator("#hist-borrar-todo").is_visible()
    assert p.errores == []


# --------------------------------------------------------------------------- sesiones de agente
def _con_programar(falso):
    """El historial de mentira, con un servidor que además deja programar."""
    def antes(pagina):
        falso(pagina)
        pagina.route("**/api/me", lambda r: r.fulfill(json={**r.fetch().json(), "programar": 10,
                                                                   "programar_falta": None}))
    return antes


@pytest.mark.browser
def test_una_sesion_de_agente_se_ve_como_tal_y_no_se_programa(abrir_ui):
    agente = _fila(2, vista="agente", origen="agente", pedido={"url": "https://portal.example.com/"})
    p = abrir_ui("#/historial", antes=_con_programar(Falso([agente, _fila(1)])))
    p.wait_for_selector("#hist-tabla .paginador")
    assert _celdas(p, 3)[0] == p.evaluate("T('nav.g.agente')")
    nombres = [b.get_attribute("data-hist") for b in _accion(p, "ver", 0).locator("xpath=..").locator("button").all()]
    assert "programar" not in nombres and "relanzar" in nombres
    otra = [b.get_attribute("data-hist") for b in _accion(p, "ver", 1).locator("xpath=..").locator("button").all()]
    assert "programar" in otra


@pytest.mark.browser
def test_volver_a_pedir_una_sesion_de_agente_abre_en_vivo(abrir_ui):
    agente = _fila(2, vista="agente", origen="agente", url="https://portal.example.com/inicio",
                   pedido={"url": "https://portal.example.com/inicio"})
    p = _abrir(abrir_ui, Falso([agente]))
    _accion(p, "relanzar").click()
    assert p.evaluate("location.hash") == "#/en-vivo"
    assert p.locator("#ag-url").input_value() == "https://portal.example.com/inicio"


@pytest.mark.browser
def test_sin_el_agente_volver_a_pedir_una_sesion_cae_en_una_pagina(abrir_ui):
    from tests.conftest import ME_HUMANO
    agente = _fila(2, vista="agente", origen="agente", pedido={"url": "https://portal.example.com/"})
    p = _abrir(abrir_ui, Falso([agente]), me={**ME_HUMANO, "historial": True})
    _accion(p, "relanzar").click()
    assert p.evaluate("location.hash") == "#/una-pagina"
    assert p.locator("#url").input_value() == "https://portal.example.com/"


@pytest.mark.browser
def test_ver_una_sesion_de_agente_que_fallo_muestra_el_error_los_pasos_y_los_archivos(abrir_ui):
    agente = _fila(2, vista="agente", origen="agente", estado="error")
    sobre = _sobre(2, status="error", error="El portal no contestó.",
                   content_md="## Pasos\n\n1. click #entrar", meta={"origen": "agente",
                                                                     "artifact_names": ["comprobantes.csv"]})
    p = _abrir(abrir_ui, Falso([agente], sobres=[sobre]))
    _accion(p, "ver").click()
    p.wait_for_selector("#result-wrap:not(.hidden)")
    cuerpo = p.locator("#result-body")
    texto = cuerpo.inner_text()
    assert "El portal no contestó." in texto and "click #entrar" in texto
    assert "comprobantes.csv" in texto


@pytest.mark.browser
def test_un_archivo_que_no_es_imagen_no_se_pinta_como_imagen(abrir_ui):
    agente = _fila(2, vista="agente", origen="agente")
    sobre = _sobre(2, meta={"origen": "agente", "artifact_names": ["comprobantes.csv", "foto.png"]})
    p = _abrir(abrir_ui, Falso([agente], sobres=[sobre]))
    _accion(p, "ver").click()
    p.wait_for_selector("#result-wrap:not(.hidden)")
    srcs = p.eval_on_selector_all("#result-body .shots img", "es => es.map(e => e.getAttribute('src'))")
    assert len(srcs) == 1 and srcs[0].endswith("/foto.png")
    assert p.locator("#result-body .shots a").count() == 2
    assert p.locator("#result-body .flabel").first.text_content() == p.evaluate("T('res.archivos', { n: 2 })")
