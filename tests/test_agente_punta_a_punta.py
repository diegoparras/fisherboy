"""El agente de punta a punta, desde la pantalla y sin nada de mentira: la app de verdad (con el
agente prendido y un almacén en disco), un Chromium que maneja la interfaz y otro, el del
agente, que recorre la maqueta del portal.

Arranca la sesión desde «En vivo», ve la imagen, la deja terminar, guarda la receta sugerida y
la encuentra en «Recetas», y la fila de la sesión en el historial.
"""
from __future__ import annotations

import json
import socket
import threading
import time

import fakeredis
import pytest

from app import __version__
from app.main import create_app
from app.net import browser_agent as ba
from app.queue import JobQueue
from tests.conftest import make_settings

pytestmark = pytest.mark.browser

CLAVE = "clave-de-prueba"
RECETA = [
    {"do": "type", "sel": "[id='F1:username']", "text": "{{var:cuit_login}}"},
    {"do": "click", "sel": "[id='F1:btnSiguiente']"},
    {"do": "human_if", "sel": "#captcha", "motivo": "el portal pide resolver un captcha"},
    {"do": "type", "sel": "[id='F1:password']", "text": "{{secret:clave_portal}}"},
    {"do": "click", "sel": "[id='F1:btnIngresar']"},
    {"do": "wait_url", "contains": "portal", "timeout_s": 4},
    {"do": "click", "sel": "#servicio-mcmp"},
    {"do": "switch_tab"},
    {"do": "click", "sel": ".btn-representado[data-cuit='{{var:cuit}}']"},
    {"do": "click", "sel": "#btnEmitidos"},
    {"do": "capture", "pattern": "listaResultados"},
    {"do": "type", "sel": "#fechaEmision", "text": "{{var:rango}}"},
    {"do": "click", "sel": "#buscarComprobantes"},
    {"do": "wait_for", "sel": "#tablaDataTables"},
    {"do": "download", "sel": ".buttons-csv"},
]
VARIABLES = "cuit_login=20111111112\ncuit=20111111112\nrango=01/11/2026 - 18/11/2026"


@pytest.fixture
def chromium_propio():
    """Un Chromium sólo para esta prueba, que se cierra al terminar. El de toda la corrida
    (`chromium`) deja abierto el bucle de eventos de Playwright en el hilo principal, y como
    este archivo corre antes que los de MCP, sus `asyncio.run()` fallarían."""
    try:
        from playwright.sync_api import sync_playwright
        pw = sync_playwright().start()
        navegador = pw.chromium.launch()
    except Exception:  # noqa: BLE001  # pragma: no cover
        pytest.skip("Chromium de Playwright no disponible")
    yield navegador
    navegador.close()
    pw.stop()


@pytest.fixture
def servidor_agente(tmp_path):
    """La app en modo standalone con el agente prendido para 127.0.0.1 (donde vive la maqueta)
    y un almacén en disco, para las recetas y el historial."""
    import uvicorn

    ajustes = make_settings(AGENT_ALLOWED_DOMAINS="127.0.0.1", ALLOW_PRIVATE_TARGETS="1",
                            DATA_DIR=str(tmp_path))
    app = create_app(ajustes, queue=JobQueue(fakeredis.FakeStrictRedis()))
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        puerto = s.getsockname()[1]
    servidor = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=puerto, log_level="error"))
    hilo = threading.Thread(target=servidor.run, daemon=True)
    hilo.start()
    limite = time.time() + 15
    while not servidor.started and time.time() < limite:
        time.sleep(0.05)
    assert servidor.started, "la app no arrancó"
    yield f"http://127.0.0.1:{puerto}"
    for ses in list(ba._SESIONES.values()):
        ses.cerrar()
    ba._SESIONES.clear()
    servidor.should_exit = True
    hilo.join(timeout=5)


def test_de_la_pantalla_a_la_receta_guardada_y_al_historial(chromium_propio, servidor_agente,
                                                             portal_maqueta):
    ctx = chromium_propio.new_context(viewport={"width": 1280, "height": 900}, locale="es-AR")
    ctx.add_init_script(f"try {{ localStorage.setItem('fb-version-vista', '{__version__}'); }} catch (e) {{}}")
    pagina = ctx.new_page()
    errores = []
    pagina.on("pageerror", lambda e: errores.append(str(e)))
    try:
        pagina.goto(servidor_agente + "/#/en-vivo")
        pagina.wait_for_selector("#ag-form-caja:not(.hidden)")

        # 1) El formulario: dirección, receta, variables y la clave que pide la receta.
        pagina.fill("#ag-url", portal_maqueta.base + "login.html")
        pagina.fill("#ag-receta", json.dumps(RECETA))
        pagina.fill("#ag-variables", VARIABLES)
        pagina.wait_for_function(
            "[...document.querySelectorAll('.ag-sec-nombre')].some(c => c.value === 'clave_portal')")
        i = pagina.evaluate("[...document.querySelectorAll('.ag-sec-fila')]"
                            ".findIndex(f => f.querySelector('.ag-sec-nombre').value === 'clave_portal')")
        pagina.locator(".ag-sec-fila").nth(i).locator(".ag-sec-valor").fill(CLAVE)
        pagina.click("#ag-arrancar")

        # 2) Se ve la pantalla del navegador del servidor.
        pagina.wait_for_selector("#ag-vivo:not(.hidden)", timeout=15_000)
        pagina.wait_for_function("document.getElementById('ag-frame').naturalWidth > 0",
                                 timeout=20_000)
        assert pagina.input_value(".ag-sec-valor") == ""          # la clave no queda en el campo

        # 3) Termina sola, con el CSV entre los archivos.
        pagina.wait_for_selector("#ag-fin:not(.hidden)", timeout=60_000)
        assert not pagina.is_visible("#ag-fin-error"), pagina.text_content("#ag-fin-error")
        assert ".csv" in pagina.text_content("#ag-archivos")

        # 4) La receta sugerida se guarda en «Recetas».
        pagina.click("#ag-sugerida")
        pagina.wait_for_selector("#ag-sugerida-caja:not(.hidden)", timeout=10_000)
        assert "fetch" in pagina.text_content("#ag-sugerida-json")
        pagina.fill("#ag-sugerida-nombre", "portal-de-prueba")
        pagina.click("#ag-guardar-receta")
        pagina.wait_for_function(
            "document.getElementById('ag-sugerida-aviso').textContent.includes('portal-de-prueba')")

        pagina.click("a[data-vista='recetas']")
        pagina.wait_for_function(
            "document.getElementById('rec-tabla').textContent.includes('portal-de-prueba')")
        assert "127.0.0.1" in pagina.text_content("#rec-tabla")

        # 5) La sesión dejó su fila en el historial, como «Agente».
        pagina.click("a[data-vista='historial']")
        pagina.wait_for_function(
            "(() => { const t = document.getElementById('hist-tabla').textContent;"
            " return t.includes('Agente') && t.includes('login.html'); })()", timeout=10_000)
        assert CLAVE not in pagina.content()
        assert errores == []
    finally:
        ctx.close()
