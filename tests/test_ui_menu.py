"""El armazón de la interfaz: barra superior, menú lateral, una vista por función."""
from __future__ import annotations

import re
from pathlib import Path

import pytest

UI = Path(__file__).resolve().parent.parent / "app" / "ui"
JS = UI / "static" / "js"
IDIOMAS = ["es", "en", "fr", "pt", "it", "zh", "ja"]

# En el orden en que aparecen en el menú.
VISTAS = ["una-pagina", "rastrear", "redes", "video-y-audio", "lote", "programados", "historial", "en-vivo", "recetas", "sesiones",
          "modelo-de-ia", "navegador-en-la-nube", "novedades"]
SOLO_DIOS = {"modelo-de-ia", "navegador-en-la-nube"}
# Las que dependen del rol o del servidor salen ocultas y el script las muestra con /api/me.
CON_PERMISO = SOLO_DIOS | {"rastrear", "video-y-audio", "lote", "programados", "historial", "en-vivo", "recetas", "sesiones"}
DEL_FORMULARIO = ["una-pagina", "rastrear", "redes", "video-y-audio", "lote"]
# Las que no están en el menú lateral: se llega desde el menú de usuario (o un enlace).
DEL_MENU_USUARIO = ["extension", "vincular"]


@pytest.fixture(scope="module")
def html():
    return (UI / "index.html").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def nav_js():
    return (JS / "navegacion.js").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def scripts():
    return "\n".join(p.read_text(encoding="utf-8") for p in sorted(JS.glob("*.js")))


@pytest.fixture(scope="module")
def textos():
    """{idioma: {clave: texto}} de i18n.js."""
    fuente = (UI / "i18n.js").read_text(encoding="utf-8")
    cortes = [(m.group(1), m.start()) for m in re.finditer(r"^    ([a-z]{2}): \{$", fuente, re.M)]
    assert [c[0] for c in cortes] == IDIOMAS
    out = {}
    for i, (idioma, desde) in enumerate(cortes):
        hasta = cortes[i + 1][1] if i + 1 < len(cortes) else len(fuente)
        out[idioma] = dict(re.findall(r'^\s*"([\w.]+)":\s*"((?:[^"\\]|\\.)*)",?\s*$',
                                      fuente[desde:hasta], re.M))
    return out


def _items(html):
    """[(clases, vista)] de cada ítem del menú lateral, en orden."""
    out = []
    for m in re.finditer(r'<a class="(nav-it[^"]*)"([^>]*)>', html):
        href = re.search(r'href="#/([\w-]+)"', m.group(2))
        vista = re.search(r'data-vista="([\w-]+)"', m.group(2))
        assert href and vista and href.group(1) == vista.group(1), m.group(0)
        out.append((m.group(1).split(), vista.group(1)))
    return out


# --- el armazón ---------------------------------------------------------------------------
def test_la_pagina_servida_trae_el_armazon(client_factory):
    servido = client_factory(APP_MODE="standalone").get("/").text
    for trozo in ('<header class="esc-topbar"', 'id="navBtn"', 'id="crumb"', '<div class="esc-shell">',
                  '<aside class="sidenav" id="sidenav"', 'class="scrim"', '<main id="main"'):
        assert trozo in servido, trozo
    assert servido.index('<aside class="sidenav"') < servido.index('<main id="main"')


def test_el_css_de_la_suite_trae_el_menu_y_el_paginador(client_factory):
    css = client_factory(APP_MODE="standalone").get("/escriba-ui.css").text
    for regla in (".esc-shell", ".sidenav", ".nav-it.active", ':root[data-nav="min"]', ".paginador"):
        assert regla in css, regla


def test_el_menu_plegado_se_aplica_antes_de_pintar(html):
    cabeza = html[:html.index("</head>")]
    arranque = re.search(r"<script>(.*?)</script>", cabeza, re.S).group(1)
    assert "fb-nav" in arranque and "data-nav" in arranque


def test_hay_un_item_por_vista_en_orden(html):
    assert [v for _, v in _items(html)] == VISTAS


def test_los_items_con_permiso_arrancan_ocultos(html):
    for clases, vista in _items(html):
        assert ("hidden" in clases) == (vista in CON_PERMISO), vista


def test_cada_item_tiene_icono_y_nombre(html):
    for m in re.finditer(r'<a class="nav-it[^"]*"[^>]*>(.*?)</a>', html, re.S):
        dentro = m.group(1)
        assert "<svg" in dentro and 'aria-hidden="true"' in dentro, dentro[:80]
        assert re.search(r'<span data-i18n="nav\.[\w.]+">[^<]+</span>', dentro), dentro[:80]


def test_cada_vista_tiene_una_sola_seccion(html):
    secciones = re.findall(r'<section class="vista[^"]*"[^>]*data-vistas="([\w -]+)"', html)
    cubiertas = [v for s in secciones for v in s.split()]
    assert sorted(cubiertas) == sorted(VISTAS + DEL_MENU_USUARIO)
    assert DEL_FORMULARIO in [s.split() for s in secciones], "las de Scrapear comparten una sección"


def test_la_navegacion_declara_las_mismas_vistas(nav_js):
    bloque = re.search(r"const VISTAS = \{(.*?)\n\};", nav_js, re.S).group(1)
    declaradas = re.findall(r'^  "([\w-]+)": \{', bloque, re.M)
    assert declaradas == VISTAS + DEL_MENU_USUARIO
    for vista in VISTAS:
        linea = re.search(rf'^  "{vista}": \{{(.*)\}},?$', bloque, re.M).group(1)
        assert ('solo: "dios"' in linea) == (vista in SOLO_DIOS), vista
        assert ("puede:" in linea or "solo:" in linea) == (vista in CON_PERMISO), vista
        assert 'menu: "usuario"' not in linea, vista
    for vista in DEL_MENU_USUARIO:
        linea = re.search(rf'^  "{vista}": \{{(.*)\}},?$', bloque, re.M).group(1)
        assert 'menu: "usuario"' in linea and "puede: (s) => !!s.caps.extension" in linea, vista


def test_la_vista_por_defecto_es_una_pagina(nav_js):
    assert 'const VISTA_INICIAL = "una-pagina";' in nav_js


def test_el_menu_de_usuario_ya_no_trae_lo_que_paso_al_lateral(html):
    menu = html[html.index('id="headerMenu"'):html.index("</header>")]
    assert 'id="settingsBtn"' not in html
    for queda in ('id="themeBtn"', 'id="langsel"', 'id="extBtn"', 'id="aboutBtn"', 'id="logoutBtn"',
                  'id="roleBadge"'):
        assert queda in menu, queda
    assert "nav-it" not in menu


# --- el formulario, uno solo para las cinco vistas de Scrapear - ---------------------------
def test_el_formulario_es_uno_solo(html):
    assert html.count('<form id="job-form"') == 1
    assert html.count('id="url"') == 1


def _bloque(html, vista):
    m = re.search(rf'<div class="vista-bloque[^"]*" data-solo-vista="{vista}">(.*?)\n      </div><!-- /{vista} -->',
                  html, re.S)
    assert m, f"falta el bloque propio de {vista}"
    return m.group(1)


def test_rastrear_trae_lo_del_recorrido_a_la_vista(html):
    bloque = _bloque(html, "rastrear")
    for campo in ('id="spider"', 'id="max_pages"', 'id="crawl_scope"', 'id="paginate"', 'id="tarantula"'):
        assert campo in bloque, campo
        assert html.count(campo) == 1, campo


def test_redes_trae_el_tope_y_el_lugar_de_la_sesion(html):
    bloque = _bloque(html, "redes")
    assert 'id="max_posts"' in bloque and 'id="sesion-en-redes"' in bloque
    assert 'id="social"' not in html, "en Redes el modo va implícito: no hay interruptor"


def test_el_bloque_de_cloudflare_salio_del_formulario(html):
    form = html[html.index('<form id="job-form"'):html.index("</form>")]
    assert 'id="cf-block"' not in form and 'id="cf-block"' in html


def test_el_envio_arma_el_trabajo_segun_la_vista():
    envio = (JS / "envio.js").read_text(encoding="utf-8")
    assert "function armarTrabajo(vista)" in envio
    assert 'vista === "rastrear"' in envio and 'vista === "redes"' in envio
    assert "armarTrabajo(vistaActual())" in envio


# --- los textos ---------------------------------------------------------------------------
PREFIJOS = r"(?:nav\.g|nav\.v|vista|tabla|media\.v|enviar)"


def test_los_textos_nuevos_estan_en_los_siete_idiomas(html, scripts, textos):
    usadas = set(re.findall(rf'data-i18n(?:-ph|-aria|-title|-html)?="({PREFIJOS}\.[\w.]+)"', html))
    usadas |= set(re.findall(rf'"({PREFIJOS}\.[\w.]*\w)"', scripts))
    assert len(usadas) >= 20
    for idioma in IDIOMAS:
        faltan = sorted(usadas - set(textos[idioma]))
        assert not faltan, f"{idioma}: faltan {faltan}"
    nuevas = {k for k in textos["es"] if re.match(PREFIJOS + r"\.", k)}
    for idioma in IDIOMAS:
        propias = {k for k in textos[idioma] if re.match(PREFIJOS + r"\.", k)}
        assert propias == nuevas, f"{idioma}: {sorted(propias ^ nuevas)}"
        assert all(textos[idioma][k].strip() for k in nuevas), idioma


def test_cada_vista_tiene_nombre_titulo_y_bajada(textos, nav_js):
    for vista in VISTAS + DEL_MENU_USUARIO:
        clave = re.search(rf'^  "{vista}": \{{.*?clave: "(\w+)"', nav_js, re.M).group(1)
        for k in (f"nav.v.{clave}", f"vista.{clave}.sub"):
            assert k in textos["es"], k


@pytest.mark.parametrize("clave,marca", [("tabla.rango", "{desde}"), ("tabla.rango", "{hasta}"),
                                         ("tabla.rango", "{total}"), ("tabla.filtrados", "{total}")])
def test_los_textos_con_hueco_lo_conservan(textos, clave, marca):
    for idioma in IDIOMAS:
        assert marca in textos[idioma][clave], f"{idioma}: {clave}"


# --- las opciones avanzadas, en un panel a la derecha -------------------------------------
def test_las_avanzadas_son_un_panel_dentro_del_formulario(html):
    form = html[html.index('<form id="job-form"'):html.index("</form>")]
    # Dentro del formulario: sus campos siguen viajando con el trabajo.
    assert '<aside class="adv-panel" id="adv-panel"' in form
    panel = form[form.index('id="adv-panel"'):]
    for campo in ('id="adv-cerrar"', 'id="tier"', 'id="proxy"', 'id="cookies"', 'id="actions"',
                  'id="session"', 'id="capture_api"'):
        assert campo in panel, campo
    assert 'id="adv-scrim"' in form


def test_las_avanzadas_se_abren_desde_el_menu_lateral(html):
    menu = html[html.index('<nav id="nav"'):html.index("</nav>")]
    boton = re.search(r'<button[^>]*id="adv-toggle"[^>]*>', menu).group(0)
    assert 'type="button"' in boton and 'aria-controls="adv-panel"' in boton and 'aria-expanded="false"' in boton
    assert 'id="adv-cuenta"' in menu
    # Va en el grupo de scrapear, que es a lo que se aplican.
    assert menu.index('data-vista="historial"') < menu.index('id="adv-toggle"') < menu.index('data-i18n="nav.g.agente"')


def test_el_formulario_tiene_un_solo_boton_que_lanza(html):
    form = html[html.index('<form id="job-form"'):html.index("</form>")]
    assert re.findall(r'<button[^>]*type="submit"[^>]*id="([\w-]+)"', form) == ["url-buscar"]


def test_el_panel_abierto_se_aplica_antes_de_pintar(html):
    cabeza = html[:html.index("</head>")]
    arranque = re.search(r"<script>(.*?)</script>", cabeza, re.S).group(1)
    assert "fb-avanzadas" in arranque and "data-avanzadas" in arranque


def test_el_menu_de_usuario_tiene_lugar_para_el_nombre(html):
    """Con el hub federado se muestra quién entró; arranca oculto y lo llena el script."""
    assert re.search(r'<span class="menu-nombre hidden" id="userName"></span>', html)
