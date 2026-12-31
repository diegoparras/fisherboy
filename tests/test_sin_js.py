"""Leer sin JavaScript, la versión para imprimir o AMP, y el tier elegido a mano."""
from __future__ import annotations

import pytest

from app.api.admision import sin_js_no_admite
from app.extractors.text_main import ExtractError
from app.fetchers.base import (
    BlockedError,
    CaptchaError,
    FetchError,
    FetchResult,
    SinTexto,
    TierError,
)
from app.fetchers.browser import BrowserFetcher
from app.fetchers.router import TierRouter
from app.fetchers.stealth import StealthFetcher
from app.historial import pedido_de
from app.models import JobRequest
from app.net.versiones import anunciadas
from app.pipeline import _con_piso, process_job
from tests.test_fetch_tiers import FakeFetcher, Remoto, _result
from tests.test_pipeline_advanced import _base_deps, _sobre
from tests.test_version_completa import (  # noqa: F401
    PAGINAS,
    PARRAFOS,
    _extraer,
    _pagina,
    _traer,
    sitio,
)

URL = "https://diario.example/nota"
VACIA = "<html><body><div></div></body></html>"
FALLA = BlockedError("403", signal="waf")


# ---------------------------------------------------------------- el tier elegido y el recordado
def test_el_tier_elegido_manda_sobre_el_recordado():
    f0, f3 = FakeFetcher(0, "static", _result(0)), FakeFetcher(3, "browser", _result(3))
    router = TierRouter([f0, f3])
    router.cache.set("diario.example", 3)
    assert router.fetch(URL).tier == 3
    assert router.fetch(URL, tier_hint=0).tier == 0
    assert router.cache.get("diario.example") == 3, "elegirlo a mano no cambia lo aprendido"


def test_si_desde_el_recordado_no_se_puede_se_prueban_los_de_abajo():
    f0, f3 = FakeFetcher(0, "static", _result(0)), FakeFetcher(3, "browser", TierError("no abre"))
    router = TierRouter([f0, f3])
    router.cache.set("diario.example", 3)
    r = router.fetch(URL)
    assert r.tier == 0 and r.meta["escalation"] == ["t3:red"]
    assert router.cache.get("diario.example") == 0


def test_si_tampoco_pueden_los_de_abajo_queda_el_primer_motivo():
    f0 = FakeFetcher(0, "static", FALLA)
    f3 = FakeFetcher(3, "browser", CaptchaError("CAPTCHA datadome en tier 3.", vendor="datadome"))
    router = TierRouter([f0, f3])
    router.cache.set("diario.example", 3)
    with pytest.raises(CaptchaError, match="datadome"):
        router.fetch(URL)
    assert f0.calls and f3.calls == 1


def test_un_navegador_sin_texto_no_se_recuerda():
    r = FetchResult(url=URL, status_code=200, content=b"", text=VACIA, content_type="text/html", tier=3)
    router = TierRouter([FakeFetcher(0, "static", FALLA), FakeFetcher(3, "browser", r)])
    router.fetch(URL)
    assert router.cache.get("diario.example") is None


@pytest.mark.parametrize("elegido,sin_js,pisos", [
    (None, False, [None, None, None]), (1, False, [1, 3, 3]), (None, True, [None, 3, 3])])
def test_en_un_rastreo_lo_que_hizo_falta_es_el_piso_de_las_que_siguen(elegido, sin_js, pisos):
    vistos = []

    def traer(url, tier):
        vistos.append(tier)
        return _result(3 if len(vistos) == 1 else 1)
    una = _con_piso(traer, elegido, sin_js)
    for _ in range(3):
        una(URL)
    assert vistos == pisos


# ---------------------------------------------------------------- el router sin JavaScript
class Anota(FakeFetcher):
    def fetch(self, url, ctx):
        self.sin_js = ctx.sin_js
        return super().fetch(url, ctx)


def test_sin_js_empieza_de_cero_y_usa_un_solo_navegador_propio():
    f0, f1 = Anota(0, "static", FALLA), Anota(1, "tls", FALLA)
    f2, nube = Anota(2, "stealth", _result(2)), Remoto(3, "cloudflare", _result(3))
    router = TierRouter([f0, f1, f2, nube, FakeFetcher(3, "browser", _result(3))])
    router.cache.set("diario.example", 3)
    r = router.fetch(URL, sin_js=True)
    assert r.tier == 2 and r.meta["sin_js"] and f0.calls and f1.calls and f2.sin_js is True
    assert router.cache.get("diario.example") == 3
    f2.behavior = TierError("no abre")
    with pytest.raises(TierError):
        router.fetch(URL, sin_js=True)
    assert nube.calls == 0


def test_sin_js_respeta_el_tope_del_rol():
    f0, f2 = FakeFetcher(0, "static", FALLA), FakeFetcher(2, "stealth", _result(2))
    with pytest.raises(BlockedError):
        TierRouter([f0, f2]).fetch(URL, sin_js=True, max_tier_override=1)
    assert f2.calls == 0


def test_sin_js_entrega_la_cascara_si_no_hay_nada_mejor():
    f0 = FakeFetcher(0, "static", _result(0))
    f0.behavior.meta["necesita_js"] = True
    f2 = FakeFetcher(2, "stealth", SinTexto("sin texto"))
    r = TierRouter([f0, f2]).fetch(URL, sin_js=True)
    assert r.tier == 0 and r.meta["necesita_js"] and f2.calls == 1


@pytest.mark.parametrize("fetcher", [StealthFetcher(), BrowserFetcher()])
def test_el_navegador_abre_sin_ejecutar_javascript(sitio, fetcher, monkeypatch):  # noqa: F811
    if not fetcher.available():
        pytest.skip("sin navegador")
    borra = _pagina(PARRAFOS, "document.body.innerHTML = ''")
    monkeypatch.setitem(PAGINAS, "/borra", borra)
    monkeypatch.setitem(PAGINAS, "/la-pone-js", '<html><body><div id="root"></div><script>1</script></body></html>')
    r = _traer(fetcher, f"{sitio}/borra", allow_private=True, sin_js=True)
    assert r.text.count("Párrafo ") == 20
    with pytest.raises(SinTexto):
        _traer(fetcher, f"{sitio}/la-pone-js", allow_private=True, sin_js=True)


# ---------------------------------------------------------------- la versión para imprimir o AMP
def test_encuentra_las_versiones_que_anuncia_la_pagina():
    html = ("<link rel=stylesheet media=print href=/print.css><link rel='amphtml' href='https://amp.diario.example/n?a=1&amp;b=2'>"
            '<link href="/nota/imprimir#x" media="print" rel="alternate">')
    assert anunciadas(html, URL) == ["https://diario.example/nota/imprimir",
                                     "https://amp.diario.example/n?a=1&b=2"]


@pytest.mark.parametrize("href", ["https://otro.example/n", "http://diario.example/amp", URL, URL + "#amp",
                                  "javascript:1", "", "https://[mal", "file:///etc/passwd"])
def test_no_sigue_a_otro_sitio_ni_baja_a_http(href):
    assert anunciadas(f'<link rel="amphtml" href="{href}">', URL) == []


# ---------------------------------------------------------------- el trabajo entero
def _res(html: str, tier: int = 0, url: str = URL, **meta) -> FetchResult:
    return FetchResult(url=url, status_code=200, content=html.encode(), text=html,
                       content_type="text/html", tier=tier, meta=meta)


def _correr(responder, **meta):
    pedidos = []

    def fetch(url, tier=None, **kw):
        pedidos.append((url, tier, bool(kw.get("sin_js"))))
        r = responder(url, bool(kw.get("sin_js")))
        if isinstance(r, Exception):
            raise r
        return r

    def extraer(html, url):
        if "<p" not in html:
            raise ExtractError("La página llegó sin texto para extraer.")
        return _extraer(html, url)
    s = _sobre(privacy_mode="directo", source_url=URL)
    s.meta.update(meta)
    s = process_job(s, _base_deps(fetch=fetch, extract=extraer))
    return s, pedidos, [a["codigo"] for a in s.meta.get("avisos", [])]


@pytest.mark.parametrize("primero,tier", [
    (_res(VACIA, 3), None), (_res(VACIA, 3, escalation=["t0:waf", "t1:waf"]), 2), (SinTexto("vacía"), None)])
def test_si_el_navegador_no_trae_texto_prueba_sin_javascript(primero, tier):
    s, pedidos, avisos = _correr(lambda u, sin: _res(_pagina(PARRAFOS), 2) if sin else primero)
    assert s.status == "ok" and s.content_md.count("Párrafo ") == 20
    assert avisos == ["sin_js"] and pedidos == [(URL, None, False), (URL, tier, True)]
    assert int(s.tier_usado) == 2


@pytest.mark.parametrize("segundo", [SinTexto("x"), FetchError("x"), _res(VACIA, 2),
                                     _res(_pagina("<p>Activá JavaScript</p>"), 0, necesita_js=True)])
def test_si_tampoco_asi_queda_el_error_del_principio(segundo):
    s, pedidos, _ = _correr(lambda u, sin: segundo if sin else _res(VACIA, 3))
    assert s.status == "error" and "sin texto para extraer" in s.error and len(pedidos) == 2


@pytest.mark.parametrize("meta", [{"session": "mia"}, {"actions": [{"do": "wait", "ms": 1}]}, {"sin_js": True}])
def test_no_se_repite_si_depende_del_navegador_o_ya_fue_sin_javascript(meta):
    s, pedidos, _ = _correr(lambda u, sin: _res(VACIA, 3), **meta)
    assert s.status == "error" and len(pedidos) == 1


MURO = '<script type="application/ld+json">{"@type": "NewsArticle", "isAccessibleForFree": false}</script>'
AMP = '<link rel="amphtml" href="/nota/amp">'


def _con_amp(corta: str, larga: str):
    return lambda u, sin: _res(larga, 0, u) if u.endswith("/amp") else _res(corta, 0)


@pytest.mark.parametrize("muro,meta,la_mira", [(MURO, {}, True), ("", {"sin_js": True}, True), ("", {}, False)])
def test_la_version_amp_se_mira_solo_si_hace_falta(muro, meta, la_mira):
    corta = _pagina("<p>Un adelanto.</p>").replace("</head>", AMP + muro + "</head>")
    s, pedidos, avisos = _correr(_con_amp(corta, _pagina(PARRAFOS)), **meta)
    assert s.status == "ok" and (len(pedidos) == 2) == la_mira == ("otra_version" in avisos)
    assert (s.content_md.count("Párrafo ") == 20) == la_mira
    assert s.meta["final_url"] == URL


def test_la_version_amp_no_reemplaza_si_no_trae_mas():
    entera = _pagina(PARRAFOS).replace("</head>", AMP + MURO + "</head>")
    s, pedidos, avisos = _correr(_con_amp(entera, _pagina("<p>Un adelanto.</p>")))
    assert len(pedidos) == 2 and avisos == ["suscriptores"] and s.content_md.count("Párrafo ") == 20


# ---------------------------------------------------------------- el pedido
def test_sin_js_no_va_con_lo_que_necesita_javascript():
    assert sin_js_no_admite(JobRequest(url=URL, sin_js=True, session="mia", crawl_depth=1)) is None
    for k in ({"capture_api": True}, {"social": True}, {"tarantula": True}, {"actions": [{"do": "wait"}]},
              {"login": {"user": "x"}}):
        assert "JavaScript" in sin_js_no_admite(JobRequest(url=URL, sin_js=True, **k))
        assert sin_js_no_admite(JobRequest(url=URL, **k)) is None


def test_sin_js_queda_en_el_historial_para_repetirlo():
    s = _sobre()
    assert "sin_js" not in pedido_de(s)[0]
    s.meta["sin_js"] = True
    assert pedido_de(s)[0]["sin_js"] is True


# ---------------------------------------------------------------- cuando frenan al servidor
@pytest.mark.parametrize("error,dice", [
    (CaptchaError("CAPTCHA datadome en tier 2.", vendor="datadome"), "con un CAPTCHA (DataDome) y no mandó"),
    (BlockedError("Bloqueado en tier 3 (status:403).", signal="status:403"), "(status:403)")])
def test_si_frenan_al_servidor_se_dice_en_palabras(error, dice):
    s, _, _ = _correr(lambda u, sin: error)
    assert s.status == "error" and s.error.startswith("El sitio frenó la visita del servidor") and dice in s.error
    assert s.meta["frenado"] is True


def test_otro_error_no_dice_que_lo_frenaron():
    s, _, _ = _correr(lambda u, sin: FetchError("HTTP 404"))
    assert s.error == "HTTP 404" and "frenado" not in s.meta
