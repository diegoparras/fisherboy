"""Páginas que mandan la nota entera y la recortan un instante después: se guarda la completa."""
from __future__ import annotations

import json
import threading
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from app.extractors.completo import cuerpo_declarado, texto_completo
from app.extractors.convert import html_to_markdown_rich
from app.extractors.text_main import ExtractError
from app.fetchers.base import FetchContext
from app.fetchers.browser import BrowserFetcher
from app.fetchers.instantes import largo_de_nota
from app.fetchers.stealth import StealthFetcher
from app.security import ssrf

FRASE = "Este párrafo de la nota cuenta algo con bastante detalle, para que se lea como prosa de verdad. "
PARRAFOS = "".join(f"<p>Párrafo {i}. {FRASE * 2}</p>" for i in range(20))
ADELANTO = f"<p>Párrafo 0. {FRASE * 2}</p>"
RECORTAR = "document.querySelectorAll('#nota p').forEach((p, i) => { if (i) p.remove(); });"


def _pagina(cuerpo: str, script: str = "") -> str:
    return (f"<!doctype html><html><head><title>Nota</title></head><body><article id='nota'><h1>Una nota</h1>"
            f"{cuerpo}</article><script>{script}</script></body></html>")


PAGINAS = {
    # El muro llega a los 300 ms: menos de lo que tarda una persona en leer la primera línea.
    "/recorta": _pagina(PARRAFOS, f"setTimeout(() => {{ {RECORTAR} }}, 300)"),
    # Se recorta antes de que el navegador termine de cargar: no hay instante que mirar.
    "/al-toque": _pagina(PARRAFOS, RECORTAR),
    # La nota la arma el JavaScript, está un momento y se va: no está en el HTML que llegó.
    "/la-arma-js": _pagina("", f"""setTimeout(() => {{ document.getElementById('nota').innerHTML = {json.dumps(PARRAFOS)};
        setTimeout(() => {{ {RECORTAR} }}, 500); }}, 200)"""),
    "/vacia": _pagina(PARRAFOS, "setTimeout(() => { document.body.innerHTML = '<div>Suscribite</div>'; }, 300)"),
    "/normal": _pagina(PARRAFOS),
    "/crece": _pagina(ADELANTO, f"setTimeout(() => {{ document.getElementById('nota').innerHTML += {json.dumps(PARRAFOS)}; }}, 300)"),
    # Un desafío que se reemplaza por la página de verdad: lo de la primera no vale.
    "/desafio": _pagina(PARRAFOS.replace("Párrafo", "Desafío"), "setTimeout(() => location.replace('/corta'), 400)"),
    "/corta": _pagina(ADELANTO),
}


@pytest.fixture
def sitio(monkeypatch):
    monkeypatch.setattr(ssrf, "_ip_is_blocked", lambda ip: False)

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            datos = PAGINAS.get(self.path, "").encode()
            self.send_response(200 if datos else 404)
            self.send_header("content-type", "text/html; charset=utf-8")
            self.send_header("content-length", str(len(datos)))
            self.end_headers()
            self.wfile.write(datos)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()
    srv.server_close()


def _traer(fetcher, url, **k):
    """En un hilo propio: el Playwright de la suite ya ocupa el principal."""
    ctx = FetchContext(**{"settle_s": 1.2, "scroll": False, "timeout_s": 15, "user_agent": "", **k})
    with ThreadPoolExecutor(1) as ex:
        try:
            return ex.submit(fetcher.fetch, url, ctx).result(timeout=60)
        except Exception as e:  # noqa: BLE001
            if "navegador no está instalado" in str(e):
                pytest.skip("no hay Chromium para este tier")
            raise


def _parrafos(r) -> int:
    md, _ = texto_completo(r.text, r.url, lambda h, u: html_to_markdown_rich(h, url=u)[0], r.meta.get("antes"))
    return md.count("Párrafo ")


tiers = pytest.mark.parametrize("fetcher", [StealthFetcher(), BrowserFetcher()], ids=["tier2", "tier3"])


@pytest.mark.browser
@tiers
@pytest.mark.parametrize("ruta", ["/recorta", "/al-toque", "/la-arma-js", "/vacia"])
def test_se_guarda_la_nota_entera(sitio, fetcher, ruta):
    r = _traer(fetcher, sitio + ruta)
    assert largo_de_nota(r.text) < 500, "la página de verdad terminó recortada"
    assert r.meta["antes"] and _parrafos(r) == 20


@pytest.mark.browser
@tiers
@pytest.mark.parametrize("ruta,hay", [("/normal", 20), ("/crece", 21), ("/desafio", 1)])
def test_una_pagina_que_no_se_recorta_queda_como_estaba(sitio, fetcher, ruta, hay):
    r = _traer(fetcher, sitio + ruta)
    assert "antes" not in r.meta and _parrafos(r) == hay


@pytest.mark.browser
def test_con_acciones_vale_como_quedo_despues(sitio):
    r = _traer(BrowserFetcher(), sitio + "/recorta", actions=[{"do": "wait", "ms": 600}])
    assert "antes" not in r.meta


# --- los datos para buscadores -----------------------------------------------------------------
def _ld(dato) -> str:
    return f'<script type="application/ld+json">{json.dumps(dato)}</script>'


def _extraer(html, _url):
    return html_to_markdown_rich(html, url="https://x.example/")[0]


CUERPO = "\n".join(f"Parte {i}. {FRASE * 2}" for i in range(20))


@pytest.mark.parametrize("dato", [
    {"@type": "NewsArticle", "headline": "Una &amp; otra", "articleBody": CUERPO},
    [{"@type": "Organization"}, {"@type": "NewsArticle", "headline": "Una &amp; otra", "articleBody": CUERPO}],
    {"@graph": [{"@type": "NewsArticle", "headline": "Una &amp; otra", "articleBody": CUERPO}]}])
def test_el_cuerpo_que_el_sitio_publica_aparte(dato):
    html = _pagina(ADELANTO).replace("</head>", _ld(dato) + "</head>")
    md, mejoro = texto_completo(html, "https://x.example/", _extraer)
    assert mejoro and md.startswith("# Una & otra\n\nParte 0.") and md.count("Parte ") == 20


def test_no_se_cambia_si_lo_que_hay_alcanza():
    dato = {"@type": "NewsArticle", "articleBody": f"Parte 0. {FRASE * 2}"}
    html = _pagina(PARRAFOS).replace("</head>", _ld(dato) + "</head>")
    md, mejoro = texto_completo(html, "https://x.example/", _extraer)
    assert not mejoro and md.count("Párrafo ") == 20


def test_una_portada_con_varias_notas_no_elige_una():
    dos = [{"@type": "NewsArticle", "articleBody": f"{x} {CUERPO}"} for x in "ab"]
    assert cuerpo_declarado(_ld(dos)) == ""


@pytest.mark.parametrize("roto", ["", "<p>x</p>", '<script type="application/ld+json">{mal</script>',
                                  _ld({"articleBody": 7}), _ld([None, 3, "x"])])
def test_lo_que_no_se_entiende_se_ignora(roto):
    assert cuerpo_declarado(roto) == ""


def test_sin_nada_en_ninguna_version_se_dice():
    def nada(*_):
        raise ExtractError("nada")
    with pytest.raises(ExtractError):
        texto_completo("<p></p>", "https://x.example/", nada, "<p></p>")


@pytest.mark.parametrize("antes,avisos,parrafos", [
    (_pagina(PARRAFOS), ["version_completa"], 20), (None, ["suscriptores"], 1)])
def test_el_trabajo_avisa_que_recupero_el_texto(antes, avisos, parrafos):
    from app.pipeline import process_job
    from tests.test_pipeline_advanced import _base_deps, _html, _sobre
    muro = _ld({"@type": "NewsArticle", "isAccessibleForFree": False})
    r = _html(_pagina(ADELANTO).replace("</head>", muro + "</head>"))
    if antes:
        r.meta["antes"] = antes
    s = process_job(_sobre(privacy_mode="directo"), _base_deps(fetch=lambda *a, **k: r, extract=_extraer))
    assert s.status == "ok", s.error
    assert [a["codigo"] for a in s.meta["avisos"]] == avisos and s.content_md.count("Párrafo ") == parrafos
    assert "antes" not in s.meta
