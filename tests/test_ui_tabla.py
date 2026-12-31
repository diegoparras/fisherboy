"""La tabla común (filtro, orden y paginador), en un Chromium de verdad."""
from __future__ import annotations

import json

import pytest

pytestmark = pytest.mark.browser

COLS = """[{clave: "nombre", titulo: "tabla.col.nombre", orden: "texto"},
           {clave: "precio", titulo: "tabla.col.precio", orden: "numero"},
           {clave: "nota", titulo: "tabla.col.origen", orden: false}]"""


@pytest.fixture
def p(abrir_ui):
    return abrir_ui()


def _js(p, expr, arg=None):
    return p.evaluate(f"(a) => ({expr})", arg)


# --- las funciones puras -------------------------------------------------------------------
def test_filtrar_ignora_mayusculas_y_tildes_y_pide_todas_las_palabras(p):
    filas = [{"a": "Camión rojo", "b": "Córdoba"}, {"a": "camion azul", "b": "Salta"}, {"a": "Auto", "b": ""}]
    cols = [{"clave": "a"}, {"clave": "b"}]
    f = lambda texto: [x["a"] for x in _js(p, "tablaFiltrar(a.filas, a.texto, a.cols)",  # noqa: E731
                                           {"filas": filas, "texto": texto, "cols": cols})]
    assert f("CAMION") == ["Camión rojo", "camion azul"]
    assert f("camión cordoba") == ["Camión rojo"]
    assert f("   ") == ["Camión rojo", "camion azul", "Auto"]
    assert f("no-esta") == []
    # Las palabras no se arman pegando el final de una columna con el principio de otra.
    assert f("rojocórdoba") == []


def test_filtrar_saltea_las_columnas_sin_filtro(p):
    filas = [{"a": "uno", "b": "secreto"}]
    cols = [{"clave": "a"}, {"clave": "b", "filtro": False}]
    assert _js(p, "tablaFiltrar(a.filas, 'secreto', a.cols).length", {"filas": filas, "cols": cols}) == 0


@pytest.mark.parametrize("texto,numero", [
    ("1.234,56", 1234.56), ("$ 1,234.56", 1234.56), ("12,5", 12.5), ("1,234", 1234), ("1.234.567", 1234567),
    ("1.000", 1000), ("$ 12.500", 12500), ("0.125", 0.125), ("0,125", 0.125), ("1.5", 1.5), ("1,234,567", 1234567),
    ("12.5", 12.5), ("-3", -3), ("USD 40", 40), (7, 7), ("", None), ("gratis", None), (None, None),
])
def test_numero_entiende_los_dos_formatos(p, texto, numero):
    assert _js(p, "tablaNumero(a)", texto) == numero


def test_ordenar_por_numero_deja_lo_vacio_al_final(p):
    filas = [{"n": "$ 10"}, {"n": ""}, {"n": "$ 9"}, {"n": "1.000"}, {"n": "s/d"}]
    orden = lambda s: [x["n"] for x in _js(p, "tablaOrdenar(a.filas, {clave: 'n', orden: 'numero'}, a.s)",  # noqa: E731
                                           {"filas": filas, "s": s})]
    assert orden(1) == ["$ 9", "$ 10", "1.000", "", "s/d"]
    assert orden(-1) == ["1.000", "$ 10", "$ 9", "", "s/d"]


def test_ordenar_por_version_no_es_alfabetico(p):
    filas = [{"v": "1.9.1"}, {"v": "1.16.0"}, {"v": "1.10.0"}]
    r = _js(p, "tablaOrdenar(a, {clave: 'v', orden: 'version'}, 1).map(x => x.v)", filas)
    assert r == ["1.9.1", "1.10.0", "1.16.0"]


def test_ordenar_es_estable_y_no_toca_el_original(p):
    filas = [{"t": "b", "i": 1}, {"t": "a", "i": 2}, {"t": "B", "i": 3}, {"t": "a", "i": 4}]
    r = _js(p, "(() => { const o = tablaOrdenar(a, {clave: 't', orden: 'texto'}, 1);"
               " return [o.map(x => x.i), a.map(x => x.i)]; })()", filas)
    assert r == [[2, 4, 1, 3], [1, 2, 3, 4]]


@pytest.mark.parametrize("valor,tam", [("7", 7), ("0", 1), ("-3", 1), ("1000", 1000), ("5000", 1000),
                                       (" 12 ", 12), ("", None), ("abc", None), ("2.5", None), ("1e3", None)])
def test_el_tamano_personalizado_se_acota_de_1_a_1000(p, valor, tam):
    assert _js(p, "tablaTamValido(a)", valor) == tam


def test_pagina_calcula_el_tramo(p):
    pag = lambda *a: _js(p, "tablaPagina(a[0], a[1], a[2])", list(a))  # noqa: E731
    assert pag(690, 25, 2) == {"pagina": 2, "paginas": 28, "desde": 26, "hasta": 50}
    assert pag(690, 25, 99) == {"pagina": 28, "paginas": 28, "desde": 676, "hasta": 690}
    assert pag(690, 25, 0) == {"pagina": 1, "paginas": 28, "desde": 1, "hasta": 25}
    assert pag(13, "todas", 5) == {"pagina": 1, "paginas": 1, "desde": 1, "hasta": 13}
    assert pag(0, 25, 1) == {"pagina": 1, "paginas": 1, "desde": 0, "hasta": 0}


def test_botones_muestran_extremos_y_vecinas(p):
    assert _js(p, "tablaBotones(1, 1)") == [1]
    assert _js(p, "tablaBotones(2, 3)") == [1, 2, 3]
    assert _js(p, "tablaBotones(14, 28)") == [1, "…", 13, 14, 15, "…", 28]
    assert _js(p, "tablaBotones(1, 28)") == [1, 2, "…", 28]


# --- el componente -------------------------------------------------------------------------
def _montar(p, n=60, ident="prueba"):
    p.evaluate("""(a) => {
        let caja = document.getElementById("caja-prueba");
        if (caja) caja.remove();
        caja = document.createElement("div"); caja.id = "caja-prueba";
        document.getElementById("main").prepend(caja);
        const filas = [];
        for (let i = 1; i <= a.n; i++) filas.push({ nombre: "Fila " + String(i).padStart(3, "0"), precio: "$ " + (a.n - i + 1), nota: i % 2 ? "impar" : "par" });
        montarTabla(caja, { id: a.ident, columnas: COLS, filas });
    }""".replace("COLS", COLS), {"n": n, "ident": ident})


def _filas(p):
    return p.evaluate("[...document.querySelectorAll('#caja-prueba tbody tr')].map(tr => tr.cells[0].textContent)")


def _info(p):
    return p.inner_text("#caja-prueba .pag-info")


def test_arranca_en_25_por_pagina_con_el_rango(p):
    _montar(p)
    assert len(_filas(p)) == 25 and _filas(p)[0] == "Fila 001"
    assert _info(p) == "1–25 de 60"
    assert p.input_value("#caja-prueba .pag-sel") == "25"
    opciones = p.evaluate("[...document.querySelectorAll('#caja-prueba .pag-sel option')].map(o => o.textContent)")
    assert opciones == ["10", "25", "50", "Todas", "Personalizado"]
    assert p.inner_text("#caja-prueba .pag-tam-lbl") == "Filas por página"


def test_los_botones_cambian_de_pagina(p):
    _montar(p)
    anterior = "#caja-prueba .pag-nav button[aria-label='Página anterior']"
    siguiente = "#caja-prueba .pag-nav button[aria-label='Página siguiente']"
    assert p.is_disabled(anterior)
    p.click(siguiente)
    assert _info(p) == "26–50 de 60" and _filas(p)[0] == "Fila 026"
    p.click("#caja-prueba .pag-nav button[data-pag='3']:not([aria-label])")
    assert _info(p) == "51–60 de 60" and len(_filas(p)) == 10
    assert p.is_disabled(siguiente)
    assert p.get_attribute("#caja-prueba .pag-nav [aria-current=page]", "data-pag") == "3"


def test_filtrar_vuelve_a_la_pagina_1_y_dice_de_cuantas(p):
    _montar(p)
    p.click("#caja-prueba .pag-nav button[aria-label='Página siguiente']")
    p.fill("#caja-prueba .tabla-filtro", "fila 05")
    assert _filas(p) == ["Fila 005"] + [f"Fila 05{i}" for i in range(10)]
    assert _info(p) == "1–11 de 11 · filtradas de 60"
    p.fill("#caja-prueba .tabla-filtro", "IMPAR 05")
    assert _filas(p) == ["Fila 005", "Fila 051", "Fila 053", "Fila 055", "Fila 057", "Fila 059"]


def test_un_filtro_sin_resultados_lo_dice(p):
    _montar(p)
    p.fill("#caja-prueba .tabla-filtro", "nada de nada")
    assert p.inner_text("#caja-prueba tbody").strip() == "Sin resultados"
    assert _info(p) == "0 de 60"
    assert p.evaluate("document.querySelectorAll('#caja-prueba .pag-nav button:not([disabled])').length") == 1
    p.fill("#caja-prueba .tabla-filtro", "")
    assert _info(p) == "1–25 de 60"


def test_ordenar_alterna_y_vuelve_a_la_pagina_1(p):
    _montar(p)
    p.click("#caja-prueba .pag-nav button[aria-label='Página siguiente']")
    precio = "#caja-prueba .tabla-orden[data-col='1']"
    sentido = lambda: p.get_attribute("#caja-prueba th:nth-child(2)", "aria-sort")  # noqa: E731
    assert sentido() == "none"
    p.click(precio)             # ascendente: el más barato es la última fila
    assert sentido() == "ascending" and _filas(p)[0] == "Fila 060" and _info(p) == "1–25 de 60"
    p.click(precio)             # descendente
    assert sentido() == "descending" and _filas(p)[0] == "Fila 001"
    p.click("#caja-prueba .tabla-orden[data-col='0']")
    assert sentido() == "none" and p.get_attribute("#caja-prueba th:nth-child(1)", "aria-sort") == "ascending"
    p.click("#caja-prueba .tabla-orden[data-col='0']")
    p.click("#caja-prueba .tabla-orden[data-col='0']")      # tercer clic: sin orden, como vino
    assert p.get_attribute("#caja-prueba th:nth-child(1)", "aria-sort") == "none" and _filas(p)[0] == "Fila 001"
    # La columna marcada sin orden no tiene botón.
    assert p.evaluate("document.querySelectorAll('#caja-prueba th:nth-child(3) button').length") == 0


def test_el_tamano_elegido_se_recuerda_por_tabla(p):
    _montar(p)
    p.click("#caja-prueba .pag-nav button[aria-label='Página siguiente']")
    p.select_option("#caja-prueba .pag-sel", "10")
    assert len(_filas(p)) == 10 and _info(p) == "1–10 de 60", "cambiar el tamaño vuelve a la página 1"
    _montar(p)                                  # la misma tabla, de nuevo
    assert p.input_value("#caja-prueba .pag-sel") == "10" and len(_filas(p)) == 10
    _montar(p, ident="otra")                    # otra tabla no hereda la elección
    assert p.input_value("#caja-prueba .pag-sel") == "25"
    p.reload()
    p.wait_for_function("typeof montarTabla === 'function'")
    _montar(p)
    assert p.input_value("#caja-prueba .pag-sel") == "10", "sigue después de recargar"


def test_todas_muestra_todo_en_una_pagina(p):
    _montar(p)
    p.select_option("#caja-prueba .pag-sel", "todas")
    assert len(_filas(p)) == 60 and _info(p) == "1–60 de 60"
    assert p.evaluate("document.querySelectorAll('#caja-prueba .pag-nav button:not([disabled])').length") == 1


def test_personalizado_acepta_de_1_a_1000(p):
    _montar(p)
    num = "#caja-prueba .pag-num"
    assert not p.is_visible(num)
    p.select_option("#caja-prueba .pag-sel", "personal")
    assert p.is_visible(num) and p.input_value(num) == "25"
    p.fill(num, "7")
    p.press(num, "Enter")
    assert len(_filas(p)) == 7 and _info(p) == "1–7 de 60"
    p.fill(num, "5000")
    p.press(num, "Enter")
    assert p.input_value(num) == "1000" and len(_filas(p)) == 60
    p.fill(num, "0")
    p.press(num, "Enter")
    assert p.input_value(num) == "1" and len(_filas(p)) == 1
    p.fill(num, "")                             # vacío: vuelve al último valor bueno
    p.press(num, "Enter")
    assert p.input_value(num) == "1" and len(_filas(p)) == 1
    p.fill(num, "12")
    p.press(num, "Tab")
    _montar(p)                                  # el personalizado también se recuerda
    assert p.input_value("#caja-prueba .pag-sel") == "personal" and p.input_value(num) == "12"
    assert json.loads(p.evaluate("localStorage.getItem('fb-tabla-prueba')")) == {"tam": 12, "personal": True}


def test_una_preferencia_guardada_rota_no_rompe_la_tabla(p):
    for basura in ("no es json", '{"tam": 0}', '{"tam": "muchas"}', '{"tam": 99999}', "null", "[]"):
        p.evaluate("v => localStorage.setItem('fb-tabla-prueba', v)", basura)
        _montar(p)
        assert 1 <= len(_filas(p)) <= 60, basura
    assert p.errores == []


def test_los_valores_se_muestran_como_texto(p):
    p.evaluate("""() => {
        const caja = document.createElement("div"); caja.id = "caja-prueba";
        document.getElementById("main").prepend(caja);
        montarTabla(caja, { id: "x", columnas: [{clave: "t", titulo: "tabla.col.titulo", orden: "texto"}],
                            filas: [{ t: '<img src=x onerror="window.pinchado=1"><b>negrita</b>' }] });
    }""")
    assert p.evaluate("document.querySelector('#caja-prueba tbody td').textContent").startswith("<img src=x")
    assert p.evaluate("document.querySelectorAll('#caja-prueba tbody img, #caja-prueba tbody b').length") == 0
    assert p.evaluate("window.pinchado") is None


def test_el_filtro_no_envia_el_formulario_que_lo_contiene(p):
    p.evaluate("""() => {
        const f = document.createElement("form"); f.id = "form-prueba";
        f.addEventListener("submit", (e) => { e.preventDefault(); window.enviado = true; });
        const caja = document.createElement("div"); caja.id = "caja-prueba"; f.appendChild(caja);
        document.getElementById("main").prepend(f);
        montarTabla(caja, { id: "x", columnas: [{clave: "t", titulo: "tabla.col.titulo"}], filas: [{ t: "a" }] });
    }""")
    p.fill("#caja-prueba .tabla-filtro", "a")
    p.press("#caja-prueba .tabla-filtro", "Enter")
    assert p.evaluate("window.enviado") is None


def test_la_tabla_cambia_de_idioma(p):
    _montar(p)
    p.evaluate("""() => { const s = document.getElementById('langsel'); s.value = 'en';
                          s.dispatchEvent(new Event('change', { bubbles: true })); }""")
    p.wait_for_function("document.querySelector('#caja-prueba .pag-tam-lbl').textContent === 'Rows per page'")
    assert _info(p) == "1–25 of 60"
    assert p.inner_text("#caja-prueba th:nth-child(2)").strip().lower() == "price"


# --- las tablas de la interfaz -------------------------------------------------------------
def test_novedades_es_una_tabla_con_filtro_orden_y_paginador(abrir_ui):
    p = abrir_ui("#/novedades")
    p.wait_for_selector("#nov-tabla .paginador")
    total = p.evaluate("document.querySelectorAll('#nov-tabla tbody tr').length")
    assert total >= 5
    assert p.evaluate("document.querySelectorAll('#nov-tabla .tabla-orden').length") >= 2
    versiones = "[...document.querySelectorAll('#nov-tabla tbody tr')].map(tr => tr.cells[0].textContent.trim())"
    primera = p.evaluate(versiones)[0]
    p.click("#nov-tabla .tabla-orden[data-col='0']")        # ascendente: la más vieja primero
    if p.locator("#nov-tabla .pag-nav button[data-pag]:not([disabled])").count():   # no entran en una página
        p.evaluate("""() => { const b = [...document.querySelectorAll('#nov-tabla .pag-nav button[data-pag]')];
                              b.reduce((x, y) => (+y.dataset.pag > +x.dataset.pag ? y : x)).click(); }""")
    assert p.evaluate(versiones)[-1] == primera
    p.fill("#nov-tabla .tabla-filtro", primera.lstrip("v"))
    assert p.evaluate(versiones) == [primera]
    assert p.errores == []


SOBRE_CON_REGISTROS = {
    "status": "ok", "content_md": "# Listado", "tier_usado": 1, "anonimizado": False,
    "meta": {"records": [{"title": f"Producto {i:03d}", "price": f"$ {i}", "url": f"https://ejemplo.com/p/{i}"}
                         for i in range(1, 41)]},
}


def test_los_registros_de_un_resultado_salen_paginados(abrir_ui):
    p = abrir_ui(sobre=SOBRE_CON_REGISTROS)
    p.fill("#url", "https://ejemplo.com/listado")
    p.click("#job-form button[type=submit]")
    p.wait_for_selector("#result-wrap .paginador")
    assert p.inner_text("#result-wrap .pag-info") == "1–25 de 40"
    assert p.evaluate("document.querySelectorAll('#result-wrap .tabla tbody tr').length") == 25
    p.fill("#result-wrap .tabla-filtro", "producto 040")
    assert p.evaluate("document.querySelectorAll('#result-wrap .tabla tbody tr').length") == 1
    assert p.errores == []
