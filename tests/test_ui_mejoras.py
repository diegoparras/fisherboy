"""Lo nuevo del formulario, en un Chromium de verdad: buscar y borrar la dirección, cancelar un
trabajo, los avisos del resultado, las copias archivadas, y los proxies y cookies guardados.

La API se ataja con respuestas a medida; las rutas de verdad se prueban en `test_copias.py`,
`test_proxies_guardados.py` y `test_trabajos_perdidos.py`.
"""
from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest

from tests.conftest import ME_HUMANO

pytestmark = pytest.mark.browser

NOTA = "https://diario.example/nota"
ID = "trabajo-de-prueba-0001"
COPIA = {
    "url": NOTA, "contesto": True,
    "enlaces": {"wayback": f"https://web.archive.org/web/2/{NOTA}",
                "archive_today": f"https://archive.ph/newest/{NOTA}",
                "archive_today_vieja": f"https://archive.ph/oldest/{NOTA}"},
    "ultima": {"cuando": "2026-09-14T12:00:00+00:00", "url": f"https://web.archive.org/web/20260914120000/{NOTA}"},
}


def _copias(respuesta, status=200):
    pedidas = []

    def antes(p):
        def atender(r):
            pedidas.append(r.request.url)
            r.fulfill(status=status, json=respuesta)
        p.route("**/api/copias?*", atender)
    antes.pedidas = pedidas
    return antes


# --- buscar y borrar -------------------------------------------------------------------------
@pytest.mark.parametrize("ancho", [1280, 390])
def test_buscar_al_lado_del_campo_manda_el_trabajo(abrir_ui, ancho):
    p = abrir_ui(ancho=ancho)
    campo, boton = p.locator(".url-row .cmd").bounding_box(), p.locator("#url-buscar").bounding_box()
    assert boton["x"] >= campo["x"] + campo["width"], "va a la derecha del campo"
    assert abs((boton["y"] + boton["height"] / 2) - (campo["y"] + campo["height"] / 2)) < 2
    assert boton["x"] + boton["width"] <= ancho
    p.fill("#url", NOTA)
    p.click("#url-buscar")
    p.wait_for_selector("#result-body .err-box")
    assert [t["url"] for t in p.trabajos] == [NOTA]
    assert p.errores == []


def test_borrar_aparece_con_texto_y_vacia_el_campo(abrir_ui):
    p = abrir_ui()
    assert not p.locator("#url-borrar").is_visible()
    p.fill("#url", NOTA)
    p.click("#url-borrar")
    assert p.input_value("#url") == ""
    assert p.evaluate("document.activeElement.id") == "url", "queda listo para escribir otra"
    assert not p.locator("#url-borrar").is_visible()
    assert p.trabajos == [], "borrar no manda nada"


def test_enter_en_el_campo_sigue_mandando(abrir_ui):
    p = abrir_ui()
    p.fill("#url", NOTA)
    p.press("#url", "Enter")
    p.wait_for_selector("#result-body .err-box")
    assert len(p.trabajos) == 1


# --- cancelar --------------------------------------------------------------------------------
def test_cancelar_un_trabajo_que_corre(abrir_ui):
    p = abrir_ui(sobre={"status": "en_proceso", "meta": {"progress": ["Abriendo la página"]}})
    cancelados = []

    def cancelar(r):
        cancelados.append(r.request.url)
        p.sobre = {"status": "error", "error": "Cancelado.", "meta": {"cancelado": True}}
        r.fulfill(json={"job_id": ID, "estado": "cancelado"})
    p.route("**/api/jobs/*/cancelar", cancelar)
    assert p.locator("#cancelar-btn").is_hidden()
    p.fill("#url", NOTA)
    p.click("#url-buscar")
    p.wait_for_selector("#cancelar-btn", state="visible")
    assert p.is_disabled("#url-buscar")
    p.click("#cancelar-btn")
    p.wait_for_selector("text=Cancelaste este trabajo.")
    assert len(cancelados) == 1 and cancelados[0].endswith(f"/api/jobs/{ID}/cancelar"), "con el id entero"
    assert p.locator("#cancelar-btn").is_hidden()
    assert p.is_enabled("#url-buscar")
    assert p.errores == []


# --- avisos ----------------------------------------------------------------------------------
def test_los_avisos_dicen_que_le_falta_al_resultado(abrir_ui):
    p = abrir_ui(sobre={"status": "ok", "source_url": NOTA, "content_md": "Hola", "meta": {"avisos": [
        {"codigo": "necesita_js"}, {"codigo": "tope_bytes", "mb": 50},
        {"codigo": "ia_recorte", "sin_leer": 250, "total": 1000}]}})
    p.fill("#url", NOTA)
    p.click("#url-buscar")
    p.wait_for_selector("#result-body .vista-aviso")
    avisos = p.locator("#result-body .vista-aviso").all_inner_texts()
    assert len(avisos) == 3
    assert "JavaScript" in avisos[0] and "50 MB" in avisos[1] and "25%" in avisos[2]


def test_de_una_nota_para_suscriptores_se_llega_a_las_copias(abrir_ui):
    api = _copias(COPIA)
    p = abrir_ui(antes=api, sobre={"status": "ok", "source_url": NOTA, "content_md": "Hola",
                                   "meta": {"avisos": [{"codigo": "suscriptores"}]}})
    p.fill("#url", NOTA)
    p.click("#url-buscar")
    p.click("[data-buscar-copias]")
    p.wait_for_selector("#copias .copias-acc")
    assert len(api.pedidas) == 1


# --- copias archivadas -----------------------------------------------------------------------
def test_leer_la_copia_aca_manda_un_trabajo_sin_secretos(abrir_ui):
    p = abrir_ui(antes=_copias(COPIA), sobre={
        "status": "ok", "source_url": NOTA, "content_md": "El texto",
        "meta": {"copia": {"fuente": "wayback", "cuando": COPIA["ultima"]["cuando"], "url": COPIA["ultima"]["url"]}}})
    p.fill("#url", "diario.example/nota")
    p.evaluate("document.getElementById('cookies').value = 'sid=secreto'")
    p.click("#copias-btn")
    p.wait_for_selector("#copias .copias-acc")
    assert p.input_value("#url") == NOTA, "completa el https://"
    assert "14 de septiembre de 2026" in p.inner_text("#copias")
    enlaces = p.eval_on_selector_all("#copias a", "as => as.map(a => [a.href, a.rel])")
    assert [e[0] for e in enlaces] == [COPIA["ultima"]["url"], COPIA["enlaces"]["archive_today"],
                                       COPIA["enlaces"]["archive_today_vieja"]]
    assert all("noreferrer" in e[1] for e in enlaces)
    p.click("#copias [data-copia=leer]")
    p.wait_for_selector("#result-body .vista-aviso")
    trabajo = p.trabajos[0]
    assert trabajo["archivada"] is True and trabajo["url"] == NOTA
    assert not {"cookies", "session", "actions"} & set(trabajo)
    assert "14 de septiembre de 2026" in p.inner_text("#result-body .vista-aviso")
    assert p.errores == []


def test_sin_copia_no_ofrece_leerla_y_si_no_contesto_si(abrir_ui):
    p = abrir_ui(antes=_copias({**COPIA, "ultima": None}))
    p.fill("#url", NOTA)
    p.click("#copias-btn")
    p.wait_for_selector("#copias .copias-acc")
    assert p.locator("[data-copia=leer]").count() == 0 and p.locator("#copias a").count() == 3
    q = abrir_ui(antes=_copias({**COPIA, "ultima": None, "contesto": False}))
    q.fill("#url", NOTA)
    q.click("#copias-btn")
    q.wait_for_selector("#copias .copias-acc")
    assert "no contestó" in q.inner_text("#copias") and q.locator("[data-copia=leer]").count() == 1


def test_cambiar_la_direccion_cierra_las_copias_de_la_anterior(abrir_ui):
    p = abrir_ui(antes=_copias(COPIA))
    p.click("#copias-btn")
    assert "Poné la dirección" in p.inner_text("#copias")
    p.fill("#url", NOTA)
    p.click("#copias-btn")
    p.wait_for_selector("#copias .copias-acc")
    p.click("#url-borrar")
    assert p.locator("#copias").is_hidden()


# --- proxies guardados -----------------------------------------------------------------------
class _Proxies:
    def __init__(self, disponible=True):
        self.disponible, self.lista, self.altas, self.bajas = disponible, [], [], []

    def __call__(self, p):
        p.route("**/api/proxies", self.atender)
        p.route("**/api/proxies/*", self.borrar)

    def _alta(self, nombre):
        return {"id": f"id-{nombre}", "nombre": nombre, "guardado_en": 1, "legible": True,
                "tipo": "http", "servidor": "gw.example:8000", "con_usuario": True}

    def atender(self, r):
        if r.request.method == "GET":
            return r.fulfill(json={"proxies": self.lista, "disponible": self.disponible, "tope": 50})
        d = json.loads(r.request.post_data)
        self.altas.append(d)
        self.lista.append(self._alta(d["nombre"]))
        return r.fulfill(status=201, json=self.lista[-1])

    def borrar(self, r):
        self.bajas.append(r.request.url.rsplit("/", 1)[1])
        self.lista = [x for x in self.lista if x["id"] != self.bajas[-1]]
        r.fulfill(status=204, body="")


def _abrir_avanzadas(p):
    if not p.locator("#proxy").is_visible():
        if p.evaluate("navMovil()"):         # en el celular el menú lateral es un cajón
            p.click("#navBtn")
            p.wait_for_function("document.getElementById('sidenav').getAnimations().length === 0")
        p.click("#adv-toggle")
    p.wait_for_selector("#proxy", state="visible")


VPN = {"disponible": True, "paises": [
    {"codigo": "AR", "nombre": "Argentina", "servidores": [
        {"id": "AR-1", "ciudad": "Buenos Aires"}, {"id": "AR-53", "ciudad": "Buenos Aires"}]},
    {"codigo": "DE", "nombre": "Germany", "servidores": [{"id": "DE-7", "ciudad": "Frankfurt"}]}]}


def _con_vpn(p):
    p.pruebas = []

    def probar(r):
        p.pruebas.append(json.loads(r.request.post_data)["proxy"])
        r.fulfill(json={"ok": True, "ip": "203.0.113.7", "country_code": "AR", "ms": 900})
    p.route("**/api/vpn", lambda r: r.fulfill(json=VPN))
    p.route("**/api/proxy/test", probar)


@pytest.mark.parametrize("ancho", [1280, 390])
def test_elegir_pais_y_servidor_de_proton(abrir_ui, ancho):
    p = abrir_ui(antes=_con_vpn, ancho=ancho)
    p.fill("#url", NOTA)
    _abrir_avanzadas(p)
    assert p.locator("#vpn-pais option").all_text_contents() == ["Sin Proton VPN", "Alemania", "Argentina"]
    assert p.locator("#vpn-servidor").is_disabled() and p.locator("#vpn-otra").is_disabled()
    p.select_option("#vpn-pais", "AR")
    assert p.input_value("#proxy") == "proton:AR"
    assert "Argentina · servidor automático" in p.text_content("#proxy-chips")
    p.select_option("#vpn-servidor", "AR-53")
    assert p.input_value("#proxy") == "proton:AR-53" and "AR#53" in p.text_content("#proxy-chips")
    p.click("#vpn-otra")                                    # el único otro que hay
    p.wait_for_selector("#proxy-chips >> text=203.0.113.7")
    assert p.input_value("#vpn-servidor") == "AR-1" and p.pruebas == ["proton:AR-1"]
    fila, panel = p.locator("#vpn-fila").bounding_box(), p.locator("#adv-panel").bounding_box()
    assert fila["x"] >= panel["x"] and fila["x"] + fila["width"] <= panel["x"] + panel["width"]
    p.evaluate("document.getElementById('job-form').requestSubmit()")
    p.wait_for_selector("#result-body .err-box", state="attached")
    assert p.trabajos[0]["proxy"] == "proton:AR-1"
    p.select_option("#vpn-pais", "")
    assert p.input_value("#proxy") == "" and p.locator("#vpn-otra").is_disabled()
    assert p.errores == []


def test_la_lista_sigue_a_lo_que_se_escribe_y_al_idioma(abrir_ui):
    p = abrir_ui(antes=_con_vpn)
    _abrir_avanzadas(p)
    p.fill("#proxy", "proton:de")
    assert p.input_value("#vpn-pais") == "DE" and p.locator("#vpn-otra").is_disabled()
    p.fill("#proxy", "proton:ZZ")
    assert p.input_value("#vpn-pais") == "" and p.locator("#proxy-chips .px-chip.bad").count() == 1
    p.fill("#proxy", "http://gw.example:8000")
    assert p.input_value("#vpn-pais") == ""
    p.evaluate("() => { I18N.setLang('en'); reapplyI18n(); }")
    assert "Germany" in p.locator("#vpn-pais option").all_text_contents()
    assert p.errores == []


def test_sin_la_salida_por_proton_no_se_ofrece(abrir_ui):
    p = abrir_ui()
    _abrir_avanzadas(p)
    assert not p.locator("#vpn-fila").is_visible() and p.errores == []


def test_volver_a_lanzar_repone_proton(abrir_ui):
    p = abrir_ui(antes=_con_vpn)
    _abrir_avanzadas(p)
    p.evaluate("cargarPedido({ url: 'https://a.example/', proxy: 'proton:AR-53' })")
    assert p.input_value("#proxy") == "proton:AR-53" and p.input_value("#vpn-servidor") == "AR-53"
    p.evaluate("cargarPedido({ url: 'https://a.example/' })")
    assert p.input_value("#proxy") == "" and p.input_value("#vpn-pais") == ""


def test_guardar_un_proxy_lo_deja_en_el_servidor_y_el_trabajo_usa_su_nombre(abrir_ui):
    api = _Proxies()
    p = abrir_ui(antes=api)
    _abrir_avanzadas(p)
    p.on("dialog", lambda d: d.accept("Casa"))
    p.fill("#proxy", "http://yo:clave@gw.example:8000")
    p.click("#proxy-save")
    p.wait_for_selector("#proxy-saved .px-saved")
    assert api.altas == [{"nombre": "Casa", "proxy": "http://yo:clave@gw.example:8000"}]
    assert p.input_value("#proxy") == "guardado:Casa", "la clave no queda en el formulario"
    assert p.evaluate("localStorage.getItem('fb-proxies')") is None
    p.fill("#url", NOTA)
    p.click("#url-buscar")
    p.wait_for_selector("#result-body .err-box")
    assert p.trabajos[0]["proxy"] == "guardado:Casa"
    p.click("#proxy-saved .px-del")
    p.click("#warn-ok")
    p.wait_for_selector("#proxy-saved .px-saved", state="detached")
    assert api.bajas == ["id-Casa"] and p.input_value("#proxy") == ""
    assert p.errores == []


def test_los_del_navegador_pasan_al_servidor_solo_si_se_pide(abrir_ui):
    api = _Proxies()

    def antes(p):
        api(p)
        p.add_init_script("localStorage.setItem('fb-proxies', JSON.stringify([{name:'Viejo', url:'http://a:b@h.example:1'}]))")
    p = abrir_ui(antes=antes)
    _abrir_avanzadas(p)
    p.wait_for_selector("[data-pasar]")
    assert api.altas == []
    p.click("#proxy-saved .px-usar")
    assert p.input_value("#proxy") == "http://a:b@h.example:1"
    p.click("[data-pasar]")
    p.wait_for_selector("[data-pasar]", state="detached")
    assert api.altas == [{"nombre": "Viejo", "proxy": "http://a:b@h.example:1"}]
    assert p.evaluate("localStorage.getItem('fb-proxies')") == "[]"


def test_sin_donde_guardar_quedan_en_el_navegador(abrir_ui):
    api = _Proxies(disponible=False)
    p = abrir_ui(antes=api)
    _abrir_avanzadas(p)
    p.on("dialog", lambda d: d.accept("Casa"))
    p.fill("#proxy", "http://gw.example:8000")
    p.click("#proxy-save")
    p.wait_for_selector("#proxy-saved .px-saved")
    assert api.altas == [] and "gw.example:8000" in p.evaluate("localStorage.getItem('fb-proxies')")


# --- cookies guardadas -----------------------------------------------------------------------
def test_guardar_las_cookies_pegadas_y_usarlas_por_su_nombre(abrir_ui):
    guardadas, altas = [], []

    def antes(p):
        def atender(r):
            if r.request.method == "GET":
                return r.fulfill(json={"sesiones": guardadas, "persistente": True})
            altas.append(json.loads(r.request.post_data))
            guardadas.append({"nombre": "diario", "sitio": "diario.example", "guardada_en": 1})
            return r.fulfill(status=201, json={"nombre": "diario", "cookies": 2, "vence": None, "persistente": True})
        p.route("**/api/sesiones", atender)
    p = abrir_ui(antes=antes)
    _abrir_avanzadas(p)
    p.on("dialog", lambda d: d.accept("diario"))
    assert p.locator("#cookies-guardar").is_hidden(), "no hay nada para guardar"
    p.fill("#cookies", "sid=1; tema=2")
    p.click("#cookies-guardar")
    assert "dirección del sitio" in p.inner_text("#cookies-msg"), "falta saber de qué sitio son"
    p.fill("#url", NOTA)
    p.click("#cookies-guardar")
    p.wait_for_selector("#cookies-guardadas [aria-pressed=true]")
    assert altas == [{"nombre": "diario", "url": NOTA, "cookies": "sid=1; tema=2"}]
    assert p.input_value("#cookies") == "" and p.input_value("#session") == "diario"
    p.click("#url-buscar")
    p.wait_for_selector("#result-body .err-box")
    assert p.trabajos[0]["session"] == "diario" and "cookies" not in p.trabajos[0]
    p.click("#cookies-guardadas [data-sesion]")
    assert p.input_value("#session") == "", "tocar la elegida la suelta"
    assert p.errores == []


# --- se lee con el mouse encima --------------------------------------------------------------
def test_los_botones_chicos_se_leen_con_el_mouse_encima(abrir_ui):
    """La hoja común pinta de acento el fondo de todo botón al pasar por encima."""
    p = abrir_ui(antes=_copias({**COPIA, "ultima": None}))
    p.fill("#url", NOTA)
    p.click("#copias-btn")
    p.wait_for_selector("#copias .copias-acc")
    _abrir_avanzadas(p)
    for sel in ("#copias-btn", "#proxy-fields-toggle", "#proxy-save"):
        p.hover(sel)
        p.wait_for_timeout(250)
        fondo = p.eval_on_selector(sel, "e => getComputedStyle(e).backgroundColor")
        assert fondo == "rgba(0, 0, 0, 0)", (sel, fondo)


def test_si_la_pagina_fallo_se_ofrece_una_copia(abrir_ui):
    api = _copias(COPIA)
    p = abrir_ui(antes=api, sobre={"status": "error", "source_url": NOTA, "error": "El sitio cortó la conexión."})
    p.fill("#url", NOTA)
    p.click("#url-buscar")
    p.click("#result-body [data-buscar-copias]")
    p.wait_for_selector("#copias .copias-acc")
    assert len(api.pedidas) == 1


def test_si_frenaron_al_servidor_se_ofrece_la_extension(abrir_ui):
    malo = {"status": "error", "source_url": NOTA, "error": "El sitio frenó la visita.", "meta": {"frenado": True}}
    p = abrir_ui(sobre=malo, me={**ME_HUMANO, "caps": {**ME_HUMANO["caps"], "extension": True}})
    p.fill("#url", NOTA)
    p.click("#url-buscar")
    p.wait_for_selector("#result-body .err-box")
    assert "Chrome" in p.inner_text("#result-body .help") and p.is_visible("#result-body [data-buscar-copias]")
    p.click("#result-body a[href='#/extension']")
    p.wait_for_selector("#ext-bajar")
    assert p.errores == []


@pytest.mark.parametrize("hace_h, espera", [(1, True), (30, False)])
def test_la_nota_que_espera_en_la_extension_lo_dice_mientras_este_ahi(abrir_ui, hace_h, espera):
    creado = (datetime.now(UTC) - timedelta(hours=hace_h)).isoformat()
    malo = {"status": "error", "source_url": NOTA, "error": "El sitio frenó la visita.", "created_at": creado,
            "meta": {"frenado": True, "en_tu_chrome": True}}
    p = abrir_ui(sobre=malo, me={**ME_HUMANO, "caps": {**ME_HUMANO["caps"], "extension": True}})
    p.fill("#url", NOTA)
    p.click("#url-buscar")
    p.wait_for_selector("#result-body .err-box")
    assert ("Abrir y leer" in p.inner_text("#result-body .help")) is espera
    # Mientras espera se sigue mirando, pero la pantalla ya deja lanzar otra cosa.
    assert p.evaluate("polling !== null") is espera and p.is_enabled("#url-buscar")
    assert p.errores == []


def test_sin_permiso_para_la_extension_no_se_ofrece(abrir_ui):
    malo = {"status": "error", "source_url": NOTA, "error": "El sitio frenó la visita.", "meta": {"frenado": True}}
    p = abrir_ui(sobre=malo, me=ME_HUMANO)
    p.fill("#url", NOTA)
    p.click("#url-buscar")
    p.wait_for_selector("#result-body [data-buscar-copias]")
    assert not p.locator("#result-body a[href='#/extension']").count()
