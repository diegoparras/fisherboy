"""Fixtures de test. Todo hermético: fakeredis, sin red real, sin Anonimal real."""
from __future__ import annotations

import os
from pathlib import Path

# El modo abierto ahora es opt-in EXPLÍCITO (fail-closed por defecto). Los tests que
# pegan a los endpoints sin parchear role_from_request asumen el modo dev-abierto:
# lo habilitamos acá, igual que el devserver. Cookie no-secure: TestClient va por http.
os.environ.setdefault("FISHERBOY_OPEN_GOD", "1")
os.environ.setdefault("COOKIE_SECURE", "0")

import fakeredis
import pytest

from app import __version__
from app.config import Settings
from app.main import create_app
from app.queue import JobQueue

REPO_ROOT = Path(__file__).resolve().parent.parent
MATRIX = REPO_ROOT / "privacy_matrix.yaml"


def make_settings(**overrides) -> Settings:
    env = {
        "APP_MODE": "standalone",
        "PRIVACY_MATRIX_PATH": str(MATRIX),
        "ALLOW_PRIVATE_TARGETS": "0",
    }
    env.update({k: str(v) for k, v in overrides.items()})
    return Settings(env=env)


@pytest.fixture
def fake_redis():
    """Redis en memoria, para lo que guarda estado fuera del Sobre (sesiones de browser,
    artefactos, caches)."""
    return fakeredis.FakeStrictRedis()


@pytest.fixture
def fake_queue() -> JobQueue:
    return JobQueue(fakeredis.FakeStrictRedis())


@pytest.fixture
def portal_maqueta():
    """Maqueta local de un portal servida en 127.0.0.1 (ver tests/portal_maqueta.py)."""
    from tests.portal_maqueta import Maqueta

    with Maqueta() as m:
        yield m


@pytest.fixture
def client_factory(fake_queue):
    from fastapi.testclient import TestClient

    def _factory(**setting_overrides):
        settings = make_settings(**setting_overrides)
        app = create_app(settings, queue=fake_queue)
        return TestClient(app)

    return _factory


@pytest.fixture
def interfaz_servida():
    """La página y todo lo que enlaza bajo `/ui/` (más el CSS de la suite y los textos), en un
    solo texto: lo que el navegador termina cargando."""
    import re

    def _junta(client) -> str:
        pagina = client.get("/").text
        rutas = re.findall(r'(?:src|href)="(/ui/[^"]+|/i18n\.js|/escriba-ui\.css)"', pagina)
        return pagina + "".join("\n" + client.get(r).text for r in rutas)

    return _junta


# --- la interfaz en un navegador de verdad (tests marcados `browser`) ----------------------
@pytest.fixture(scope="session")
def chromium():
    """Un Chromium de Playwright para toda la corrida; si no está instalado, el test se saltea."""
    try:
        from playwright.sync_api import sync_playwright
        pw = sync_playwright().start()
        navegador = pw.chromium.launch()
    except Exception:  # noqa: BLE001  # pragma: no cover
        pytest.skip("Chromium de Playwright no disponible")
    yield navegador
    navegador.close()
    pw.stop()


@pytest.fixture(scope="session")
def servidor_ui():
    """La app en modo standalone escuchando en 127.0.0.1 (puerto libre). Devuelve la URL base."""
    import socket
    import threading
    import time

    import uvicorn

    app = create_app(make_settings(), queue=JobQueue(fakeredis.FakeStrictRedis()))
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
    servidor.should_exit = True
    hilo.join(timeout=5)


# Lo que contesta /api/me para un rol sin permisos de más (el modo abierto de los tests es `dios`).
ME_HUMANO = {
    "role": "humano", "auth_enabled": True, "download_mode": "both",
    "caps": {"max_tier": 1, "proxy": False, "capture": False, "solver": False,
             "crawl": False, "paginate": False, "tarantula": False},
    "video_download": False, "ffmpeg": False, "pot": False, "gallery_download": False,
    "instagram_data": False, "comments_download": False, "ia": False,
    "allowed_modes": ["directo"], "default_mode": "directo",
}


@pytest.fixture
def abrir_ui(chromium, servidor_ui):
    """abrir_ui(ruta="", rol="dios", ancho=1280, me=None) → página ya cargada, con `.errores` (consola y
    excepciones) y `.trabajos` (los cuerpos de cada POST /api/jobs, que no llegan al servidor).
    `antes(pagina)` corre antes de cargar la página: para atajar otras rutas de la API."""
    import json

    contextos = []

    def _abrir(ruta: str = "", *, rol: str = "dios", ancho: int = 1280, sobre=None, me=None,
               antes=None):
        # Idioma fijo: la interfaz elige el suyo por el del navegador, y el Chromium del CI
        # arranca en inglés. Los tests afirman los textos en castellano.
        ctx = chromium.new_context(viewport={"width": ancho, "height": 900}, locale="es-AR")
        contextos.append(ctx)
        # Como alguien que ya vio esta versión: sin el cartel de novedades tapando la página.
        ctx.add_init_script(f"try {{ localStorage.setItem('fb-version-vista', '{__version__}'); }} catch (e) {{}}")
        pagina = ctx.new_page()
        pagina.errores, pagina.trabajos = [], []
        pagina.sobre = sobre or {"status": "error", "error": "prueba"}   # lo que contesta el sondeo
        pagina.on("pageerror", lambda e: pagina.errores.append(str(e)))
        pagina.on("console", lambda m: pagina.errores.append(m.text) if m.type == "error" else None)
        if me is not None:                 # lo que contesta /api/me, a medida
            pagina.route("**/api/me", lambda r: r.fulfill(json=me))
        elif rol != "dios":
            pagina.route("**/api/me", lambda r: r.fulfill(json=ME_HUMANO))

        def _trabajos(ruta_):
            pedido = ruta_.request
            if pedido.method == "POST":
                pagina.trabajos.append(json.loads(pedido.post_data))
                ruta_.fulfill(json={"job_id": "trabajo-de-prueba-0001"})
            else:
                ruta_.fulfill(json={"job_id": "trabajo-de-prueba-0001", **pagina.sobre})

        pagina.route("**/api/jobs", _trabajos)
        pagina.route("**/api/jobs/*", _trabajos)
        if antes is not None:
            antes(pagina)
        pagina.goto(servidor_ui + "/" + ruta)
        pagina.wait_for_function("typeof SESION !== 'undefined' && SESION !== null")
        return pagina

    yield _abrir
    for ctx in contextos:
        ctx.close()
