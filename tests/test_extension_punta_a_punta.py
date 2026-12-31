"""La extensión de Chrome de punta a punta, sin nada de mentira: la app de verdad (con almacén,
`SECRET_KEY` y un worker que procesa la cola), el zip que ella arma, y un Chromium que lo
carga como extensión.

La maqueta del portal se sirve en el mismo origen (`/maqueta/`), así el permiso que la
extensión trae para su Fisherboy alcanza también a la página de prueba.

Vincula desde el popup, pesca una página cuyo contenido sólo existe con la cookie del
navegador, presta la sesión, y al revocar desde la pantalla el popup vuelve a «Vincular».
"""
from __future__ import annotations

import io
import json
import os
import socket
import threading
import time
import zipfile
from pathlib import Path

import fakeredis
import pytest

from app import __version__, worker
from app.main import create_app
from app.pipeline import build_default_deps
from app.queue import JobQueue
from app.security import auth
from tests.conftest import make_settings

pytestmark = pytest.mark.browser

CLAVE = "clave-de-prueba-para-firmar-" + "x" * 16
PORTAL = Path(__file__).resolve().parent / "fixtures" / "portal"


@pytest.fixture
def servidor(tmp_path, monkeypatch):
    """La app con la maqueta montada, un worker en un hilo, y quién entra: un ángel."""
    import uvicorn
    from starlette.routing import Mount
    from starlette.staticfiles import StaticFiles

    monkeypatch.setattr(auth, "_PASSWORDS", {"dios": "", "angel": "clave-angel", "humano": ""})
    monkeypatch.setattr(auth, "API_TOKEN", None)
    monkeypatch.delenv("FISHERBOY_OPEN_GOD", raising=False)
    monkeypatch.delenv("HUMAN_OPEN", raising=False)

    ajustes = make_settings(SECRET_KEY=CLAVE, DATA_DIR=str(tmp_path / "datos"),
                            ALLOW_PRIVATE_TARGETS="1", COOKIE_SECURE="0")
    (tmp_path / "datos").mkdir()
    r = fakeredis.FakeStrictRedis()
    cola = JobQueue(r)
    app = create_app(ajustes, queue=cola)
    app.router.routes.insert(0, Mount("/maqueta", app=StaticFiles(directory=str(PORTAL))))

    parar = threading.Event()

    def _trabajar():
        deps = build_default_deps(ajustes, redis_client=r)
        while not parar.is_set():
            job_id = cola.pop(timeout_s=1)
            if job_id:
                worker.handle_one(cola, deps, ajustes, job_id)

    hilo_worker = threading.Thread(target=_trabajar, daemon=True)
    hilo_worker.start()

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        puerto = s.getsockname()[1]
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=puerto, log_level="error"))
    hilo = threading.Thread(target=srv.run, daemon=True)
    hilo.start()
    limite = time.time() + 15
    while not srv.started and time.time() < limite:
        time.sleep(0.05)
    assert srv.started, "la app no arrancó"
    yield f"http://127.0.0.1:{puerto}"
    parar.set()
    srv.should_exit = True
    hilo.join(timeout=5)
    hilo_worker.join(timeout=5)


@pytest.fixture
def chromium_con_extension(servidor, tmp_path):
    """Un Chromium con la extensión que bajó de la app, con su propio Playwright (el de toda
    la corrida deja un bucle de eventos abierto que rompe los `asyncio.run()` de otras)."""
    import httpx

    r = httpx.get(servidor + "/api/extension.zip",
                  cookies={auth.COOKIE_NAME: auth.make_token("angel", sub="u-angel")})
    assert r.status_code == 200, r.text
    carpeta = tmp_path / "extension"
    zipfile.ZipFile(io.BytesIO(r.content)).extractall(carpeta)
    # «Prestar la sesión» pide permiso para el sitio con el cuadro de Chrome, que una prueba
    # no puede tocar: acá ese permiso ya está dado (como si la persona hubiera dicho que sí).
    # Todo lo demás es el zip tal como sale.
    manifiesto = json.loads((carpeta / "manifest.json").read_text(encoding="utf-8"))
    manifiesto["host_permissions"].append("http://127.0.0.1/*")
    (carpeta / "manifest.json").write_text(json.dumps(manifiesto), encoding="utf-8")

    try:
        from playwright.sync_api import sync_playwright
        pw = sync_playwright().start()
    except Exception:  # noqa: BLE001  # pragma: no cover
        pytest.skip("Playwright no disponible")
    # Las extensiones necesitan el Chromium completo (el «headless shell» no las carga).
    # FISHERBOY_CHROMIUM: otro ejecutable, para una máquina donde ese no esté entero.
    propio = os.environ.get("FISHERBOY_CHROMIUM")
    donde = {"executable_path": propio} if propio else {"channel": "chromium"}
    try:
        ctx = pw.chromium.launch_persistent_context(
            str(tmp_path / "perfil"), headless=True, locale="es-AR", **donde,
            args=[f"--disable-extensions-except={carpeta}", f"--load-extension={carpeta}",
                  "--lang=es"])
    except Exception as e:  # noqa: BLE001  # pragma: no cover
        pw.stop()
        pytest.skip(f"este Chromium no carga extensiones: {type(e).__name__}: {e}")
    try:
        trabajadores = ctx.service_workers or [ctx.wait_for_event("serviceworker", timeout=10_000)]
    except Exception as e:  # noqa: BLE001  # pragma: no cover
        ctx.close()
        pw.stop()
        pytest.skip(f"la extensión no arrancó en este Chromium: {e}")
    ext_id = trabajadores[0].url.split("/")[2]
    yield ctx, ext_id
    ctx.close()
    pw.stop()


def _esperar(condicion, que: str, segundos: float = 20.0, pagina=None):
    limite = time.time() + segundos
    while time.time() < limite:
        valor = condicion()
        if valor:
            return valor
        if pagina is not None:
            pagina.wait_for_timeout(100)
        else:
            time.sleep(0.1)
    raise AssertionError(f"no pasó a tiempo: {que}")


def test_vincular_pescar_prestar_y_revocar(servidor, chromium_con_extension):
    ctx, ext_id = chromium_con_extension
    ctx.add_cookies([{"name": auth.COOKIE_NAME, "value": auth.make_token("angel", sub="u-angel"),
                      "url": servidor}])
    ctx.add_init_script(f"try {{ localStorage.setItem('fb-version-vista', '{__version__}'); }} catch (e) {{}}")
    errores: list[str] = []

    # La página con contenido que sólo aparece con la cookie del navegador.
    maqueta = ctx.new_page()
    maqueta.goto(servidor + "/maqueta/galleta.html?poner=1")
    maqueta.wait_for_selector("#con-galleta")

    popup = ctx.new_page()
    popup.on("pageerror", lambda e: errores.append(str(e)))
    popup.goto(f"chrome-extension://{ext_id}/popup.html")
    tab_id = popup.evaluate("async (u) => (await chrome.tabs.query({url: u}))[0].id",
                            servidor + "/maqueta/*")
    popup.goto(f"chrome-extension://{ext_id}/popup.html?tab={tab_id}")
    popup.wait_for_selector("#sin-vinculo:not(.hidden)")

    # 1) Vincular: el popup abre Fisherboy, ahí se confirma y el token llega a la extensión.
    with ctx.expect_page() as nueva:
        popup.click("#vincular")
    fisherboy = nueva.value
    fisherboy.on("pageerror", lambda e: errores.append(str(e)))
    fisherboy.wait_for_selector("#vin-form:not(.hidden)", timeout=15_000)
    fisherboy.fill("#vin-nombre", "Chrome de prueba")
    fisherboy.click("#vin-ok")
    fisherboy.wait_for_selector("#vin-listo:not(.hidden)", timeout=10_000)
    assert popup.evaluate("(async () => (await chrome.storage.local.get('token')).token)()").startswith("fbx_")

    popup.reload()
    popup.wait_for_selector("#con-vinculo:not(.hidden)")
    assert "galleta.html" in popup.text_content("#direccion")

    # 2) Pescar: el resultado trae lo que sólo veía el navegador.
    popup.click("#pescar")
    popup.wait_for_selector("#ultimo:not(.hidden)", timeout=10_000)
    pedido = fisherboy.request

    def _fila():
        filas = pedido.get(servidor + "/api/historial").json().get("filas") or []
        return next((f for f in filas if f.get("origen") == "extension"), None)

    fila = _esperar(_fila, "la fila en el historial", pagina=fisherboy)
    resultado = pedido.get(servidor + "/api/historial/" + fila["id"]).json()
    assert "ya estuviste" in (resultado.get("content_md") or ""), resultado.get("error")

    # 2b) Una nota que el sitio ya recortó en la pestaña: llega entera, como la mandó.
    maqueta.goto(servidor + "/maqueta/muro.html")
    maqueta.wait_for_selector("#muro")
    assert maqueta.locator("#nota p").count() == 1
    popup.reload()
    popup.wait_for_selector("#con-vinculo:not(.hidden)")
    popup.click("#pescar")

    def _nota():
        filas = pedido.get(servidor + "/api/historial").json().get("filas") or []
        return next((f for f in filas if f["url"].endswith("muro.html")), None)

    fila = _esperar(_nota, "la nota en el historial", pagina=fisherboy)
    resultado = pedido.get(servidor + "/api/historial/" + fila["id"]).json()
    assert (resultado.get("content_md") or "").count("Párrafo ") == 20, resultado.get("error")
    assert [a["codigo"] for a in resultado["meta"]["avisos"]] == ["version_completa"]
    maqueta.goto(servidor + "/maqueta/galleta.html")

    # 3) Prestar la sesión del sitio. Chrome puede cerrar el popup al mostrar su cuadro de
    # permiso: el popup deja anotado el paso y, al reabrirlo con el permiso ya dado, lo retoma
    # solo. Acá se simula eso: el paso anotado y el popup que se vuelve a abrir.
    popup.evaluate("(t) => chrome.storage.session.set({prestarPendiente: {tab: t, origen: 'http://127.0.0.1/*'}})",
                   tab_id)
    popup.reload()
    popup.wait_for_selector("#prestar-caja:not(.hidden), #aviso.error:not(.hidden)", timeout=10_000)
    assert popup.evaluate("(async () => (await chrome.storage.session.get('prestarPendiente')).prestarPendiente)()") is None
    assert popup.is_visible("#prestar-caja"), popup.text_content("#aviso")
    popup.fill("#prestar-nombre", "maqueta")
    popup.click("#prestar-ok")
    popup.wait_for_selector("#prestar-caja.hidden", state="attached", timeout=10_000)
    sesiones = pedido.get(servidor + "/api/sesiones").json()["sesiones"]
    assert [(s["nombre"], s["sitio"]) for s in sesiones] == [("maqueta", "127.0.0.1")]

    # 4) Revocar desde la pantalla: el popup vuelve a «Vincular».
    fisherboy.goto(servidor + "/#/extension")
    fisherboy.wait_for_selector("#ext-tabla button[data-ext='revocar']", timeout=10_000)
    fisherboy.click("#ext-tabla button[data-ext='revocar']")
    fisherboy.click("#warn-ok")
    _esperar(lambda: not fisherboy.locator("#ext-tabla button[data-ext='revocar']").count(),
             "la fila revocada", pagina=fisherboy)
    popup.reload()
    popup.wait_for_selector("#sin-vinculo:not(.hidden)")
    assert popup.evaluate("(async () => (await chrome.storage.local.get('token')).token)()") is None
    assert errores == []
