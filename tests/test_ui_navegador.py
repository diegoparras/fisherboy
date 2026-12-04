"""El menú lateral y las vistas, en un Chromium de verdad contra la app servida."""
from __future__ import annotations

import pytest

pytestmark = pytest.mark.browser

VISTAS = {
    "una-pagina": "Una página", "rastrear": "Rastrear un sitio", "redes": "Redes sociales",
    "video-y-audio": "Video y audio", "modelo-de-ia": "Modelo de IA",
    "navegador-en-la-nube": "Navegador en la nube", "novedades": "Novedades",
}
SOLO_CON_PERMISO = ["rastrear", "video-y-audio", "modelo-de-ia", "navegador-en-la-nube"]


def _vista(p):
    return p.evaluate("vistaActual()")


def _ir(p, vista):
    p.evaluate("v => { location.hash = '#/' + v; }", vista)
    p.wait_for_function("v => vistaActual() === v", arg=vista)


def _clic_menu(p, vista):
    p.click(f'#nav a[data-vista="{vista}"]')
    p.wait_for_function("v => vistaActual() === v", arg=vista)


def _visibles(p):
    """Las vistas cuyo ítem del menú se ve."""
    return p.evaluate("[...document.querySelectorAll('#nav .nav-it')]"
                      ".filter(a => !a.classList.contains('hidden')).map(a => a.dataset.vista)")


def _enviar(p, url="https://ejemplo.com/a"):
    antes = len(p.trabajos)
    p.fill("#url", url)
    p.click("#job-form button[type=submit]")
    p.wait_for_function("n => true", arg=antes)      # cede el turno a la página
    p.wait_for_timeout(250)
    return p.trabajos[antes:]


# --- las vistas ----------------------------------------------------------------------------
def test_cada_vista_abre_por_su_ruta_sin_errores(abrir_ui):
    p = abrir_ui()
    assert _vista(p) == "una-pagina" and p.evaluate("location.hash") == "#/una-pagina"
    for vista, nombre in VISTAS.items():
        _ir(p, vista)
        assert p.inner_text("#vista-tit") == nombre
        assert p.inner_text("#crumb").endswith("/ " + nombre)
        assert p.evaluate("document.querySelectorAll('section.vista:not(.hidden)').length") == 1
        actual = p.evaluate("[...document.querySelectorAll('#nav [aria-current=page]')].map(a => a.dataset.vista)")
        assert actual == [vista]
        assert p.inner_text("#vista-sub").strip()
    assert p.errores == []


def test_una_ruta_directa_abre_esa_vista(abrir_ui):
    p = abrir_ui("#/novedades")
    assert _vista(p) == "novedades"
    p.wait_for_selector("#nov-tabla .paginador")
    assert p.evaluate("location.hash") == "#/novedades"
    assert p.errores == []


@pytest.mark.parametrize("ruta", ["#/no-existe", "#/", "#cualquier-cosa", "#/una-pagina/de-mas"])
def test_una_ruta_desconocida_lleva_a_una_pagina(abrir_ui, ruta):
    p = abrir_ui(ruta)
    assert _vista(p) == "una-pagina"
    assert p.evaluate("location.hash") == "#/una-pagina"
    assert p.errores == []


def test_el_boton_atras_vuelve_a_la_vista_anterior(abrir_ui):
    p = abrir_ui()
    _clic_menu(p, "redes")
    _clic_menu(p, "novedades")
    p.go_back()
    p.wait_for_function("vistaActual() === 'redes'")
    assert p.inner_text("#vista-tit") == "Redes sociales"


# --- quién ve qué --------------------------------------------------------------------------
def test_dios_ve_todo_el_menu(abrir_ui):
    assert _visibles(abrir_ui()) == list(VISTAS)


def test_humano_no_ve_lo_que_no_le_toca(abrir_ui):
    p = abrir_ui(rol="humano")
    assert _visibles(p) == ["una-pagina", "redes", "novedades"]
    # El grupo «Sistema» sigue a la vista: le queda Novedades.
    assert p.evaluate("[...document.querySelectorAll('#nav .nav-g')].every(g => !g.classList.contains('hidden'))")


@pytest.mark.parametrize("vista", SOLO_CON_PERMISO)
def test_humano_no_abre_una_vista_vedada_ni_por_la_ruta(abrir_ui, vista):
    p = abrir_ui("#/" + vista, rol="humano")
    assert _vista(p) == "una-pagina"
    assert p.evaluate("location.hash") == "#/una-pagina"
    seccion = p.evaluate("v => document.querySelector(`section.vista[data-vistas~='${v}']`).classList.contains('hidden')"
                         " || document.querySelector(`section.vista[data-vistas~='${v}']`).dataset.vistas.includes('una-pagina')",
                         vista)
    assert seccion
    assert p.errores == []


def test_al_salir_de_la_sesion_se_va_de_una_vista_vedada(abrir_ui):
    p = abrir_ui("#/modelo-de-ia")
    assert _vista(p) == "modelo-de-ia"
    p.evaluate("permitirVistas(null)")
    assert _vista(p) == "una-pagina"
    assert _visibles(p) == ["una-pagina", "redes", "novedades"]


# --- el trabajo que sale de cada vista -----------------------------------------------------
def test_una_pagina_manda_solo_lo_basico(abrir_ui):
    p = abrir_ui()
    (trabajo,) = _enviar(p)
    assert trabajo["url"] == "https://ejemplo.com/a"
    for clave in ("crawl_depth", "max_pages", "crawl_scope", "paginate", "tarantula", "social", "max_posts"):
        assert clave not in trabajo, clave
    assert p.inner_text("#btn-label") == "Pescar"


def test_rastrear_manda_el_recorrido(abrir_ui):
    p = abrir_ui("#/rastrear")
    assert p.input_value("#spider") == "1", "la primera vez arranca en 1 nivel"
    p.select_option("#spider", "2")
    p.fill("#max_pages", "30")
    p.select_option("#crawl_scope", "path")
    (trabajo,) = _enviar(p)
    assert trabajo["crawl_depth"] == 2 and trabajo["max_pages"] == 30 and trabajo["crawl_scope"] == "path"
    assert "social" not in trabajo


def test_rastrear_todo_el_dominio_no_manda_alcance(abrir_ui):
    p = abrir_ui("#/rastrear")
    (trabajo,) = _enviar(p)
    assert trabajo["crawl_depth"] == 1 and "crawl_scope" not in trabajo


def test_lo_marcado_en_rastrear_no_viaja_desde_otra_vista(abrir_ui):
    p = abrir_ui("#/rastrear")
    p.select_option("#spider", "3")
    p.evaluate("form.paginate.checked = true")
    _ir(p, "una-pagina")
    (trabajo,) = _enviar(p)
    for clave in ("crawl_depth", "max_pages", "crawl_scope", "paginate", "tarantula"):
        assert clave not in trabajo, clave
    _ir(p, "redes")
    (trabajo,) = _enviar(p, "https://x.com/alguien")
    assert trabajo["social"] is True and trabajo["max_posts"] == 100
    assert "crawl_depth" not in trabajo and "paginate" not in trabajo
    # Y al volver, lo elegido sigue ahí.
    _ir(p, "rastrear")
    assert p.input_value("#spider") == "3"


def test_redes_no_viaja_desde_una_pagina(abrir_ui):
    p = abrir_ui("#/redes")
    p.fill("#max_posts", "40")
    _ir(p, "una-pagina")
    (trabajo,) = _enviar(p)
    assert "social" not in trabajo and "max_posts" not in trabajo


def test_el_campo_de_sesion_se_muda_a_redes_y_vuelve(abrir_ui):
    p = abrir_ui()
    padre = "document.getElementById('bloque-sesion').parentElement.id"
    assert p.evaluate(padre) == "sesion-casa"
    _ir(p, "redes")
    assert p.evaluate(padre) == "sesion-en-redes"
    assert p.is_visible("#session")
    p.fill("#session", "mi-cuenta")
    _ir(p, "una-pagina")
    assert p.evaluate(padre) == "sesion-casa"
    assert p.input_value("#session") == "mi-cuenta"
    assert p.evaluate("document.querySelectorAll('#session').length") == 1


def test_el_boton_de_enviar_dice_lo_de_cada_vista(abrir_ui):
    p = abrir_ui()
    textos = {}
    for vista in ("una-pagina", "rastrear", "redes", "video-y-audio"):
        _ir(p, vista)
        textos[vista] = p.inner_text("#btn-label")
    assert textos == {"una-pagina": "Pescar", "rastrear": "Rastrear", "redes": "Traer publicaciones",
                      "video-y-audio": "Buscar video o audio"}


def test_cambiar_de_vista_con_un_trabajo_andando_no_lo_corta(abrir_ui):
    p = abrir_ui("#/rastrear", sobre={"status": "pendiente"})
    _enviar(p)
    assert p.is_disabled("#job-form button[type=submit]")
    andando = p.inner_text("#btn-label")
    _ir(p, "novedades")
    _ir(p, "redes")
    # Sigue andando: el botón no se rehabilita ni cambia de texto por pasear por el menú.
    assert p.is_disabled("#job-form button[type=submit]")
    assert p.inner_text("#btn-label") == andando
    assert p.is_visible("#result-wrap")
    p.sobre = {"status": "error", "error": "prueba"}
    p.wait_for_function("!document.querySelector('#job-form button[type=submit]').disabled")
    assert p.inner_text("#btn-label") == "Traer publicaciones", "al terminar, el texto es el de la vista actual"
    assert len(p.trabajos) == 1
    assert p.errores == []


def test_video_y_audio_no_scrapea_una_direccion_cualquiera(abrir_ui):
    p = abrir_ui("#/video-y-audio")
    assert _enviar(p, "https://ejemplo.com/una-nota") == []
    assert p.is_visible("#media-aviso")
    assert "Una página" in p.inner_text("#media-aviso")
    p.fill("#url", "https://ejemplo.com/otra")
    assert not p.is_visible("#media-aviso"), "al cambiar la dirección el aviso se va"


# --- el panel ------------------------------------------------------------------------------
def test_plegar_el_menu_se_recuerda(abrir_ui, servidor_ui):
    p = abrir_ui()
    ancho = "document.getElementById('sidenav').getBoundingClientRect().width"
    abierto = p.evaluate(ancho)
    p.click("#navBtn")
    assert p.evaluate("document.documentElement.getAttribute('data-nav')") == "min"
    assert p.get_attribute("#navBtn", "aria-expanded") == "false"
    p.wait_for_function(f"{ancho} < {abierto} / 2")
    # Plegado quedan los iconos, y el nombre de cada ítem como ayuda al pasar el mouse.
    assert p.get_attribute('#nav a[data-vista="redes"]', "title") == "Redes sociales"
    p.reload()
    assert p.evaluate("document.documentElement.getAttribute('data-nav')") == "min"
    p.click("#navBtn")
    assert p.evaluate("document.documentElement.getAttribute('data-nav')") is None
    assert p.get_attribute("#navBtn", "aria-expanded") == "true"


def test_en_pantalla_angosta_el_menu_es_un_cajon(abrir_ui):
    p = abrir_ui(ancho=390)
    cajon = "document.documentElement.getAttribute('data-nav-movil')"
    dentro = "document.getElementById('sidenav').getBoundingClientRect().right > 0"
    assert p.evaluate(cajon) is None
    p.click("#navBtn")
    assert p.evaluate(cajon) == "abierto"
    p.wait_for_function(dentro)
    _clic_menu(p, "novedades")
    assert p.evaluate(cajon) is None, "elegir una vista cierra el cajón"
    p.click("#navBtn")
    p.keyboard.press("Escape")
    assert p.evaluate(cajon) is None
    # Nada se sale de la pantalla a lo ancho.
    assert p.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    assert p.errores == []


def test_el_menu_cambia_de_idioma(abrir_ui):
    p = abrir_ui("#/rastrear")
    p.evaluate("""() => { const s = document.getElementById('langsel'); s.value = 'en';
                          s.dispatchEvent(new Event('change', { bubbles: true })); }""")
    p.wait_for_function("document.getElementById('vista-tit').textContent === 'Crawl a site'")
    assert p.inner_text("#crumb") == "Scrape / Crawl a site"
    assert p.inner_text('#nav a[data-vista="redes"]').strip() == "Social media"
    assert p.inner_text("#btn-label") == "Crawl"
    assert p.errores == []
