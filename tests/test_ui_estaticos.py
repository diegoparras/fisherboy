"""Los estáticos de la interfaz: la página enlaza su CSS y sus scripts, y `/ui/` sólo sirve eso."""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from app.ui import router as ui_router

UI = Path(__file__).resolve().parent.parent / "app" / "ui"

# El orden importa: son scripts clásicos que comparten el ámbito global, y `arranque` es el
# único que echa a andar algo (sesión, estado del servidor).
ORDEN = ["nucleo", "navegacion", "tabla", "sesion", "formulario", "ajustes", "proxy",
         "resultado-base", "acciones", "login-pantalla", "resultado", "media", "envio", "copias",
         "historial", "lote",
         "programados", "agente", "recetas", "sesiones", "extension", "editor",
         "arranque"]


def test_la_pagina_enlaza_sus_estilos_y_scripts_en_orden(client_factory):
    html = client_factory(APP_MODE="standalone").get("/").text
    assert html.index('href="/escriba-ui.css"') < html.index('href="/ui/fisherboy.css"'), \
        "primero el CSS de la suite, después el propio"
    assert re.findall(r'<script src="/ui/js/([\w-]+)\.js"></script>', html) == ORDEN


def test_cada_estatico_se_sirve_con_su_tipo(client_factory):
    c = client_factory(APP_MODE="standalone")
    r = c.get("/ui/fisherboy.css")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/css")
    for nombre in ORDEN:
        r = c.get(f"/ui/js/{nombre}.js")
        assert r.status_code == 200, nombre
        assert r.headers["content-type"].startswith("application/javascript"), nombre
        assert r.headers["cache-control"] == "no-cache", nombre
        assert r.text.strip(), nombre


def test_un_estatico_sin_cambios_responde_304(client_factory):
    c = client_factory(APP_MODE="standalone")
    r = c.get("/ui/js/arranque.js")
    etag = r.headers["etag"]
    r2 = c.get("/ui/js/arranque.js", headers={"If-None-Match": etag})
    assert r2.status_code == 304 and not r2.content and r2.headers["etag"] == etag
    assert c.get("/ui/js/arranque.js", headers={"If-None-Match": '"otro"'}).status_code == 200


def test_no_queda_ningun_script_sin_enlazar():
    en_disco = sorted(p.stem for p in (UI / "static" / "js").glob("*.js"))
    assert en_disco == sorted(ORDEN)


@pytest.mark.parametrize("ruta", [
    "/ui/no-existe.js",
    "/ui/",
    "/ui/js/",
    "/ui/js",
    "/ui/notas.txt",              # existe, pero no es CSS ni JS
    "/ui/.oculto.js",
    "/ui/../secreto.js",          # el cliente la normaliza: tampoco puede existir
    "/ui/%2e%2e/secreto.js",
    "/ui/..%2fsecreto.js",
    "/ui/js/..%2f..%2fsecreto.js",
    "/ui/js%2f..%2f..%2fsecreto.js",
    "/ui/..%5csecreto.js",
])
def test_ui_no_sirve_nada_fuera_de_sus_estaticos(client_factory, monkeypatch, tmp_path, ruta):
    estaticos = tmp_path / "static"
    (estaticos / "js").mkdir(parents=True)
    (estaticos / "js" / "bien.js").write_text("// bien", encoding="utf-8")
    (estaticos / "notas.txt").write_text("no", encoding="utf-8")
    (estaticos / ".oculto.js").write_text("no", encoding="utf-8")
    (tmp_path / "secreto.js").write_text("NO-SALE", encoding="utf-8")
    monkeypatch.setattr(ui_router, "_STATIC", estaticos)
    c = client_factory(APP_MODE="standalone")
    assert c.get("/ui/js/bien.js").status_code == 200, "la carpeta de prueba se sirve"
    r = c.get(ruta)
    assert r.status_code == 404, ruta
    assert "NO-SALE" not in r.text


def test_sidekick_no_sirve_estaticos(client_factory):
    assert client_factory(APP_MODE="sidekick").get("/ui/fisherboy.css").status_code == 404


def test_la_pagina_no_trae_estilos_ni_script_en_linea():
    html = (UI / "index.html").read_text(encoding="utf-8")
    assert "<style" not in html
    en_linea = re.findall(r"<script>(.*?)</script>", html, re.S)
    # Lo único en línea es lo que tiene que correr antes de pintar: el tema y el menú plegado.
    assert len(en_linea) == 1 and "data-theme" in en_linea[0]
    assert not re.search(r"\son[a-z]+=\"", html), "sin manejadores en línea en el marcado"


def test_interfaz_servida_junta_la_pagina_y_sus_estaticos(client_factory, interfaz_servida):
    todo = interfaz_servida(client_factory(APP_MODE="standalone"))
    assert 'id="job-form"' in todo and "function runScrape" in todo and ".sidenav" in todo
