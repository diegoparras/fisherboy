"""Tests de la Capa 3: detección de CAPTCHA, pool de proxies y escalado del router."""
from __future__ import annotations

import pytest

from app.fetchers.base import (
    BlockedError,
    CaptchaError,
    FetchError,
    FetchResult,
    TierError,
    cookies_para,
)
from app.fetchers.router import InMemoryTierCache, TierRouter
from app.fetchers.static import StaticFetcher
from app.net import captcha
from app.net.proxies import ProxyPool, load_proxies


# --------------------------------------------------------------------------- captcha
def test_classify_cloudflare_captcha():
    body = "<html><head><title>Just a moment...</title><script src='/cdn-cgi/challenge-platform/x'></script></head></html>"
    klass, signal = captcha.classify(403, {"server": "cloudflare"}, body)
    assert klass == "captcha"
    assert signal == "cloudflare"


def test_classify_recaptcha():
    body = "<div class='g-recaptcha' data-sitekey='abc'></div>"
    assert captcha.classify(200, {}, body) == ("captcha", "recaptcha")


def test_classify_blocked_status():
    assert captcha.classify(429, {}, "rate limited")[0] == "blocked"
    assert captcha.classify(403, {}, "forbidden")[0] == "blocked"


def test_classify_ok():
    assert captcha.classify(200, {}, "<html><body>contenido normal y largo</body></html>") == ("ok", "")


def test_classify_soft_block_empty():
    assert captcha.classify(200, {}, "  ", min_content_len=64)[0] == "blocked"


_PROSA = "<p>" + "Un párrafo de verdad, de los que se leen. " * 20 + "</p>"


@pytest.mark.parametrize("marca", [
    "<script src='https://www.google.com/recaptcha/api.js'></script><div class='g-recaptcha'></div>",
    "<script>a.src='/cdn-cgi/challenge-platform/scripts/jsd/main.js'</script>",
    "<script src='https://js.hcaptcha.com/1/api.js'></script>",
    "<script src='https://js.datadome.co/tags.js'></script>",
    "<p>La pantalla que dice «Just a moment...» es de Cloudflare.</p>",
])
def test_nombrar_a_un_proveedor_no_es_estar_bloqueado(marca):
    pagina = f"<html><head><title>Nota</title></head><body>{_PROSA}{marca}</body></html>"
    assert captcha.classify(200, {"x-datadome": "protected"}, pagina) == ("ok", "")


def test_un_formulario_con_recaptcha_es_contenido():
    login = ("<h1>Entrar</h1><form><input type='email'><input type='password'>"
             "<div class='g-recaptcha'></div></form>")
    assert captcha.classify(200, {}, login) == ("ok", "")


@pytest.mark.parametrize("status,pagina,proveedor", [
    (403, f"{_PROSA}<script src='https://www.google.com/recaptcha/api.js'></script>", "recaptcha"),
    (200, "<title>Just a moment...</title><script>window._cf_chl_opt={}</script>", "cloudflare"),
    (403, "<iframe src='https://geo.captcha-delivery.com/captcha/?x=1'></iframe>", "datadome"),
    (200, "<div id='px-captcha'></div><p>Press and hold</p>", "perimeterx"),
])
def test_un_desafio_de_verdad_se_sigue_detectando(status, pagina, proveedor):
    assert captcha.classify(status, {}, pagina) == ("captcha", proveedor)


def test_los_headers_de_un_waf_solo_cuentan_si_freno_el_pedido():
    assert captcha.classify(200, {"X-PX-Id": "1"}, _PROSA) == ("ok", "")
    assert captcha.classify(403, {"X-DataDome": "protected"}, "no") == ("blocked", "waf:datadome")
    assert captcha.classify(200, {"cf-mitigated": "challenge"}, _PROSA) == ("blocked", "waf:cloudflare")


@pytest.mark.parametrize("html,necesita", [
    ("<div id='root'></div><script src='/a.js'></script>", True),
    ("<noscript>You need to enable JavaScript to run this app.</noscript><script></script>", True),
    ("<p>Necesitás activar JavaScript</p><script src='/a.js'></script>", True),
    ("<app-root></app-root><script src='/main.js'></script>", True),
    (f"<div id='__next'>{_PROSA}</div><script src='/a.js'></script>", False),
    ("<h1>Página corta</h1><script src='/analytics.js'></script>", False),
    ("<div id='root'></div>", False),
    ('{"id": "root"}', False),
])
def test_necesita_js(html, necesita):
    assert captcha.necesita_js(html) is necesita


def test_necesita_js_no_mira_lo_que_no_es_html():
    assert not captcha.necesita_js("<div id='root'></div><script></script>", "application/xml")


def test_html_roto_a_proposito_no_cuelga_el_detector():
    import time
    t = time.perf_counter()
    for basura in ("<svg" * 300_000, "<!--" * 300_000, "<script " * 200_000, "<div id=" * 200_000):
        captcha.classify(200, {}, basura)
        captcha.necesita_js(basura)
    assert time.perf_counter() - t < 5


# --------------------------------------------------------------------------- proxies
def test_load_proxies_filters_invalid():
    raw = "http://a:8080, socks5://b:1080, not-a-proxy, https://user:pass@c:3128"
    got = load_proxies(raw)
    assert got == ["http://a:8080", "socks5://b:1080", "https://user:pass@c:3128"]


def test_pool_round_robin_rotates():
    pool = ProxyPool(["http://a:1", "http://b:2", "http://c:3"], strategy="round_robin")
    picks = {pool.acquire() for _ in range(6)}
    assert picks == {"http://a:1", "http://b:2", "http://c:3"}


def test_pool_sticky_same_domain():
    pool = ProxyPool(["http://a:1", "http://b:2", "http://c:3"], strategy="sticky")
    first = pool.acquire(domain="ejemplo.com")
    assert all(pool.acquire(domain="ejemplo.com") == first for _ in range(5))


def test_pool_cooldown_removes_failed():
    pool = ProxyPool(["http://a:1"], strategy="round_robin", cooldown_s=999)
    pool.report_failure("http://a:1")
    assert pool.acquire() is None      # único proxy quemado → salida directa
    assert pool.stats()["healthy"] == 0


def test_empty_pool_returns_none():
    assert ProxyPool([]).acquire() is None


# --------------------------------------------------------------------------- router
def _result(tier: int) -> FetchResult:
    return FetchResult(url="https://x.com/a", status_code=200, content=b"ok",
                       text="ok", content_type="text/html", tier=tier)


class FakeFetcher:
    def __init__(self, tier, name, behavior):
        self.tier = tier
        self.name = name
        self.behavior = behavior
        self.calls = 0

    def available(self):
        return True

    def fetch(self, url, ctx):
        self.calls += 1
        b = self.behavior(self.calls) if callable(self.behavior) else self.behavior
        if isinstance(b, Exception):
            raise b
        return b


def test_router_escalates_on_block_and_caches_tier():
    f0 = FakeFetcher(0, "static", BlockedError("403", signal="status:403"))
    f1 = FakeFetcher(1, "tls", _result(1))
    cache = InMemoryTierCache()
    router = TierRouter([f0, f1], cache=cache, proxy_attempts=1)

    res = router.fetch("https://x.com/a")
    assert res.tier == 1
    assert any("t0" in e for e in res.meta["escalation"])
    assert cache.get("x.com") == 1

    # Segunda URL del mismo dominio arranca en tier 1: tier 0 no se vuelve a tocar.
    f0.calls = 0
    res2 = router.fetch("https://x.com/b")
    assert res2.tier == 1
    assert f0.calls == 0


def test_router_captcha_escalates_immediately():
    f0 = FakeFetcher(0, "static", CaptchaError("captcha", vendor="recaptcha"))
    f1 = FakeFetcher(1, "tls", _result(1))
    router = TierRouter([f0, f1], proxy_attempts=3)  # captcha no reintenta proxy
    res = router.fetch("https://x.com/a")
    assert res.tier == 1
    assert f0.calls == 1   # un solo intento: el captcha rompe a escalar


def test_router_retries_proxy_within_tier():
    # Bloquea el 1er intento, gana el 2do (rotando proxy en el mismo tier 0).
    f0 = FakeFetcher(0, "static", lambda n: _result(0) if n >= 2 else BlockedError("403", signal="ip"))
    pool = ProxyPool(["http://a:1", "http://b:2"], strategy="round_robin")
    router = TierRouter([f0], proxies=pool, proxy_attempts=2)
    res = router.fetch("https://x.com/a")
    assert res.tier == 0
    assert f0.calls == 2


def test_router_tier_hint_forces_start():
    f0 = FakeFetcher(0, "static", _result(0))
    f1 = FakeFetcher(1, "tls", _result(1))
    router = TierRouter([f0, f1])
    res = router.fetch("https://x.com/a", tier_hint=1)
    assert res.tier == 1
    assert f0.calls == 0


class Remoto(FakeFetcher):
    """El navegador en la nube: no lleva nada del trabajo."""
    remoto = True


@pytest.mark.parametrize("propio", [
    {"proxy_override": "http://AR:x@vpn:8888"}, {"cookies_override": {"s": "1"}},
    {"actions": [{"do": "click", "sel": "a"}]}, {"session_name": "mia", "session_owner": "yo"}])
def test_router_lo_que_eligio_el_trabajo_no_va_al_navegador_en_la_nube(propio):
    """No usa ni proxy, ni cookies, ni acciones: usarlo igual era ignorarlos sin avisar."""
    nube, local = Remoto(3, "cloudflare", _result(3)), FakeFetcher(3, "browser", _result(3))
    router = TierRouter([nube, local])
    assert router.fetch("https://x.com/a", tier_hint=3).meta["tier_name"] == "cloudflare"
    assert router.fetch("https://x.com/a", tier_hint=3, **propio).meta["tier_name"] == "browser"
    assert nube.calls == 1


def test_router_sin_navegador_propio_usa_lo_que_haya_o_lo_dice():
    nube = Remoto(3, "cloudflare", _result(3))
    router = TierRouter([FakeFetcher(0, "static", _result(0)), nube])
    res = router.fetch("https://x.com/a", tier_hint=3, proxy_override="http://p:1")
    assert res.meta["tier_name"] == "static"
    with pytest.raises(FetchError, match="navegador en la nube"):
        TierRouter([nube]).fetch("https://x.com/a", tier_hint=3, cookies_override={"s": "1"})
    assert nube.calls == 0


def test_router_plain_error_does_not_escalate():
    # Un 404 real no se arregla subiendo de tier: se levanta sin tocar tier 1.
    f0 = FakeFetcher(0, "static", FetchError("404"))
    f1 = FakeFetcher(1, "tls", _result(1))
    router = TierRouter([f0, f1])  # pool vacío → sin proxy
    with pytest.raises(FetchError):
        router.fetch("https://x.com/a")
    assert f1.calls == 0


def _cascara(tier: int) -> FetchResult:
    r = _result(tier)
    r.meta["necesita_js"] = True
    return r


def test_router_sube_si_el_sitio_corta_la_conexion():
    f0 = FakeFetcher(0, "static", TierError("cortó"))
    f1 = FakeFetcher(1, "tls", _result(1))
    res = TierRouter([f0, f1], proxy_attempts=3).fetch("https://x.com/a")
    assert res.tier == 1 and f0.calls == 1          # sin proxy, repetir en el mismo tier no suma
    assert res.meta["escalation"] == ["t0:red"]


def test_router_un_corte_con_proxy_del_pool_reintenta_antes_de_subir():
    f0 = FakeFetcher(0, "static", lambda n: _result(0) if n >= 2 else TierError("cortó"))
    pool = ProxyPool(["http://a:1", "http://b:2"], strategy="round_robin")
    assert TierRouter([f0], proxies=pool, proxy_attempts=2).fetch("https://x.com/a").tier == 0


def test_router_si_todos_cortan_dice_por_que():
    f0 = FakeFetcher(0, "static", TierError("cortó el 0"))
    f1 = FakeFetcher(1, "tls", TierError("cortó el 1"))
    with pytest.raises(FetchError, match="cortó el 1"):
        TierRouter([f0, f1]).fetch("https://x.com/a")


def test_router_una_pagina_vacia_va_derecho_al_browser():
    f0, f1 = FakeFetcher(0, "static", _cascara(0)), FakeFetcher(1, "tls", _result(1))
    f2 = FakeFetcher(2, "stealth", _result(2))
    cache = InMemoryTierCache()
    res = TierRouter([f0, f1, f2], cache=cache).fetch("https://x.com/a")
    assert res.tier == 2 and f1.calls == 0           # el tier 1 tampoco ejecuta JS
    assert "necesita_js" not in res.meta and cache.get("x.com") == 2


@pytest.mark.parametrize("arriba", [
    None, FetchError("404"), BlockedError("403", signal="s"), TierError("no levantó")])
def test_router_si_nadie_ejecuta_el_js_queda_lo_que_vino(arriba):
    fetchers = [FakeFetcher(0, "static", _cascara(0))]
    if arriba is not None:
        fetchers.append(FakeFetcher(2, "stealth", arriba))
    cache = InMemoryTierCache()
    res = TierRouter(fetchers, cache=cache).fetch("https://x.com/a")
    assert res.tier == 0 and res.meta["necesita_js"] and res.meta["tier_name"] == "static"
    assert cache.get("x.com") is None


def test_router_una_pagina_vacia_respeta_el_tope_del_rol():
    f0, f2 = FakeFetcher(0, "static", _cascara(0)), FakeFetcher(2, "stealth", _result(2))
    res = TierRouter([f0, f2]).fetch("https://x.com/a", max_tier_override=1)
    assert res.tier == 0 and f2.calls == 0


def test_router_all_blocked_raises():
    f0 = FakeFetcher(0, "static", BlockedError("403", signal="s"))
    f1 = FakeFetcher(1, "tls", BlockedError("403", signal="s"))
    router = TierRouter([f0, f1], max_tier=1, proxy_attempts=1)
    with pytest.raises(BlockedError):
        router.fetch("https://x.com/a")


# --------------------------------------------------------------------------- identidad y sesión
def test_la_direccion_final_es_la_del_sitio_y_no_la_ip(monkeypatch):
    """El tier 0 conecta a la IP validada: si esa IP queda como dirección de la página, los
    enlaces relativos y el rastreo se arman contra la IP."""
    import httpx

    from app.fetchers import static
    from app.fetchers.base import FetchContext
    from app.security import ssrf

    for m in (ssrf, static):
        monkeypatch.setattr(m, "resolve_and_validate", lambda u, allow_private=False: ["93.184.216.34"])
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", lambda self, r: httpx.Response(
        200, request=r, html=f"<html><body>{_PROSA}</body></html>"))
    res = StaticFetcher().fetch("https://ejemplo.com/nota?a=1", FetchContext())
    assert res.url == "https://ejemplo.com/nota?a=1"


@pytest.mark.parametrize("url,van", [
    ("https://ejemplo.com/b", True), ("https://www.ejemplo.com/b", True),
    ("https://cuenta.ejemplo.com/", True), ("https://otro.com/", False),
    ("https://noejemplo.com/", False), ("https://ejemplo.com.malo.net/", False),
])
def test_la_sesion_no_viaja_a_otro_sitio(url, van):
    cookies = {"sid": "1"}
    assert cookies_para(url, "https://ejemplo.com/a", cookies) == (cookies if van else {})


def test_el_user_agent_coincide_con_la_version_real():
    from types import SimpleNamespace

    from app.net import identidad
    assert "Chrome/159.0.0.0" in identidad.ua_del_browser(SimpleNamespace(version="159.0.1.2"))
    assert "Headless" not in identidad.ua_del_browser(SimpleNamespace(version="159.0.1.2"))
    assert identidad.ua_del_browser(SimpleNamespace(version="159.0"), "El mío/1.0") == "El mío/1.0"
    assert identidad.ua_del_browser(SimpleNamespace(version="")) is None
    assert f"Chrome/{identidad._version_actual()}.0.0.0" in identidad.ua_http()


# --- el error dice qué pasó ----------------------------------------------------------------
@pytest.mark.parametrize("texto, dice, codigo", [
    ("Page.goto: net::ERR_HTTP2_PROTOCOL_ERROR at https://a.example/proxy-timeout", "cortó la conexión",
     "ERR_HTTP2_PROTOCOL_ERROR"),
    ("Page.goto: net::ERR_NAME_NOT_RESOLVED at https://a.example/", "no existe", "ERR_NAME_NOT_RESOLVED"),
    ("Page.goto: net::ERR_TUNNEL_CONNECTION_FAILED at https://a.example/", "el proxy", "ERR_TUNNEL"),
    ("BrowserType.launch: Executable doesn't exist at /ms-playwright/x", "no está instalado", "Error"),
])
def test_el_error_del_navegador_dice_que_paso(texto, dice, codigo):
    from app.fetchers.base import motivo

    Error = type("Error", (Exception,), {})          # así se llaman los de Playwright, todos igual
    m = motivo(Error(texto))
    assert dice in m and codigo in m


def test_el_motivo_no_muestra_la_direccion_ni_el_proxy():
    from app.fetchers.base import motivo

    m = motivo(RuntimeError("no anduvo http://yo:clave@proxy.example:8000 para https://a.example/x?t=1"))
    assert m == "RuntimeError"
