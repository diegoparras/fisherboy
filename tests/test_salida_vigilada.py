"""Nadie llega a la red interna por una redirección, en ningún tier (security/salida.py)."""
from __future__ import annotations

import http.client
import importlib
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from app.fetchers.base import FetchContext, FetchError, TierError
from app.fetchers.browser import BrowserFetcher
from app.fetchers.capture import capture_page
from app.fetchers.static import StaticFetcher
from app.fetchers.stealth import StealthFetcher
from app.fetchers.tls import TLSFetcher, _pin
from app.security import ssrf
from app.security.salida import proxy_para_browser, salida_vigilada
from app.security.ssrf import DestinoBloqueado

PROSA = "<p>" + "Una nota de verdad, con texto de sobra para leer. " * 12 + "</p>"


def _servir(host: str, manejar):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            manejar(self)

    srv = ThreadingHTTPServer((host, 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def _contestar(h, cuerpo: str, status: int = 200, **cabeceras) -> None:
    datos = cuerpo.encode()
    h.send_response(status)
    h.send_header("content-type", "text/html; charset=utf-8")
    h.send_header("content-length", str(len(datos)))
    for k, v in cabeceras.items():
        h.send_header(k.replace("_", "-"), v)
    h.end_headers()
    h.wfile.write(datos)


@pytest.fixture
def redes(monkeypatch):
    """127.0.0.1 hace de internet y 127.0.0.2 de red interna. → (dirección pública, lo que
    recibió el servicio interno, lo que recibió el sitio)."""
    monkeypatch.setattr(ssrf, "_ip_is_blocked", lambda ip: str(ip) == "127.0.0.2")
    adentro, afuera = [], []

    def interno(h):
        adentro.append(h.path)
        _contestar(h, "SECRETO")

    interna = _servir("127.0.0.2", interno)

    def publico(h):
        afuera.append((h.path, {k.lower(): v for k, v in h.headers.items()}))
        if h.path == "/salta":
            _contestar(h, "", 302, location=f"http://127.0.0.2:{interna.server_port}/interno")
        elif h.path == "/con-imagen":
            _contestar(h, f"<h1>Nota</h1>{PROSA}<img src='http://127.0.0.2:{interna.server_port}/img'>")
        elif h.path == "/ida":
            _contestar(h, "", 302, location="/vuelta", set_cookie="paso=1; Path=/")
        else:
            _contestar(h, f"<h1>Nota</h1>{PROSA}")

    publica = _servir("127.0.0.1", publico)
    yield f"http://127.0.0.1:{publica.server_port}", adentro, afuera
    for s in (publica, interna):
        s.shutdown()
        s.server_close()


def _en_hilo(f, *a, **k):
    """En un hilo propio: el Playwright de la suite ya ocupa el principal."""
    with ThreadPoolExecutor(1) as ex:
        return ex.submit(f, *a, **k).result(timeout=60)


@pytest.fixture(scope="module")
def con_browser():
    """con_browser("patchright") → saltea el test si ese browser no se puede abrir acá."""
    def _probar(libreria: str) -> bool:
        with importlib.import_module(f"{libreria}.sync_api").sync_playwright() as p:
            p.chromium.launch().close()
        return True

    andan: dict[str, bool] = {}

    def _pedir(libreria: str) -> None:
        if libreria not in andan:
            try:
                andan[libreria] = _en_hilo(_probar, libreria)
            except Exception:  # noqa: BLE001
                andan[libreria] = False
        if not andan[libreria]:
            pytest.skip(f"el Chromium de {libreria} no está disponible")

    return _pedir


def _ctx(**k) -> FetchContext:
    return FetchContext(settle_s=0, scroll=False, timeout_s=15, user_agent="", **k)


@pytest.mark.parametrize("fetcher", [StaticFetcher(), TLSFetcher()], ids=["tier0", "tier1"])
def test_un_redirect_a_la_red_interna_no_conecta(redes, fetcher):
    base, adentro, _ = redes
    with pytest.raises(DestinoBloqueado):
        fetcher.fetch(f"{base}/salta", _ctx())
    assert adentro == []


@pytest.mark.browser
@pytest.mark.parametrize("fetcher,libreria", [(StealthFetcher(), "patchright"),
                                              (BrowserFetcher(), "playwright")],
                         ids=["tier2", "tier3"])
def test_un_browser_tampoco(con_browser, redes, fetcher, libreria):
    con_browser(libreria)
    base, adentro, _ = redes
    with pytest.raises(DestinoBloqueado):
        _en_hilo(fetcher.fetch, f"{base}/salta", _ctx())
    assert adentro == []


@pytest.mark.browser
def test_la_captura_de_api_tampoco(con_browser, redes):
    con_browser("patchright")
    base, adentro, _ = redes
    with pytest.raises(DestinoBloqueado):
        _en_hilo(capture_page, f"{base}/salta", _ctx())
    assert adentro == []


@pytest.mark.browser
def test_un_recurso_interno_no_se_carga_pero_la_pagina_si(con_browser, redes):
    con_browser("patchright")
    base, adentro, _ = redes
    r = _en_hilo(StealthFetcher().fetch, f"{base}/con-imagen", _ctx())
    assert "Una nota de verdad" in r.text and r.url == f"{base}/con-imagen"
    assert adentro == []


def test_el_tier_1_sigue_los_redirects_buenos_con_sus_cookies(redes):
    base, _, afuera = redes
    r = TLSFetcher().fetch(f"{base}/ida", _ctx(cookies={"sid": "abc"}))
    assert r.url == f"{base}/vuelta"
    cookie = dict(afuera)["/vuelta"]["cookie"]
    assert "paso=1" in cookie and "sid=abc" in cookie


def test_el_tier_1_corta_los_redirects_en_circulo(redes, monkeypatch):
    base, _, _ = redes
    with pytest.raises(FetchError, match="Demasiados redirects"):
        TLSFetcher().fetch(f"{base}/ida", _ctx(max_redirects=0))


def test_el_tier_1_corta_por_tamano(redes):
    base, _, _ = redes
    with pytest.raises(FetchError, match="supera el límite"):
        TLSFetcher().fetch(f"{base}/x", _ctx(max_bytes=50))


def test_el_pin_de_curl():
    assert _pin("https://ejemplo.com/x", ["93.184.216.34"]) == "ejemplo.com:443:93.184.216.34"
    assert _pin("http://ejemplo.com:8080/", ["2606:2800::1"]) == "ejemplo.com:8080:[2606:2800::1]"


# --- el proxy vigilado, pedido por pedido ---------------------------------------------------
def _por(salida) -> tuple[str, int]:
    host, puerto = salida.proxy["server"].removeprefix("http://").split(":")
    return host, int(puerto)


def test_deja_pasar_lo_publico_y_anota_lo_que_frena(redes):
    base, adentro, _ = redes
    with salida_vigilada() as salida:
        c = http.client.HTTPConnection(*_por(salida), timeout=5)
        c.request("GET", f"{base}/hola?a=1")
        r = c.getresponse()
        assert r.status == 200 and "Una nota" in r.read().decode()
        c = http.client.HTTPConnection(*_por(salida), timeout=5)
        c.request("GET", "http://127.0.0.2:1/x")
        assert c.getresponse().status == 403
        assert salida.bloqueados == {"127.0.0.2"}
        salida.revisar(f"{base}/hola")                      # frenó un recurso, no la página
        for final in ("http://127.0.0.2:1/x", ""):
            with pytest.raises(DestinoBloqueado):
                salida.revisar(final)
    assert adentro == []


def test_un_post_con_el_cuerpo_atrasado_llega_entero(monkeypatch):
    """El navegador manda la cabecera y después el cuerpo: se quedaba esperando la respuesta de
    un sitio que todavía no lo había recibido."""
    monkeypatch.setattr(ssrf, "_ip_is_blocked", lambda ip: False)
    recibido = []

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            recibido.append(len(self.rfile.read(int(self.headers["content-length"]))))
            _contestar(self, "listo")

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        with salida_vigilada() as salida:
            c = http.client.HTTPConnection(*_por(salida), timeout=5)
            c.putrequest("POST", f"http://127.0.0.1:{srv.server_port}/x")
            c.putheader("content-length", "300000")
            c.endheaders()
            time.sleep(0.2)
            c.send(b"x" * 300000)
            assert c.getresponse().read() == b"listo" and recibido == [300000]
    finally:
        srv.shutdown()
        srv.server_close()


def test_un_tunel_a_la_red_interna_tampoco():
    with salida_vigilada() as salida, socket.create_connection(_por(salida), timeout=5) as s:
        s.sendall(b"CONNECT 169.254.169.254:443 HTTP/1.1\r\n\r\n")
        assert s.recv(100).startswith(b"HTTP/1.1 403")


def test_un_pedido_que_no_se_entiende_no_tira_el_proxy(redes):
    base, _, _ = redes
    with salida_vigilada() as salida:
        for basura in (b"\r\n\r\n", b"GET /relativa HTTP/1.1\r\n\r\n", b"CONNECT :::: HTTP/1.1\r\n\r\n"):
            with socket.create_connection(_por(salida), timeout=5) as s:
                s.sendall(basura)
                assert b" 200 " not in s.recv(100)
        c = http.client.HTTPConnection(*_por(salida), timeout=5)
        c.request("GET", f"{base}/x")
        assert c.getresponse().status == 200


def test_al_terminar_no_queda_nadie_escuchando():
    with salida_vigilada() as salida:
        donde = _por(salida)
    with pytest.raises(OSError):
        socket.create_connection(donde, timeout=1)


def test_con_proxy_propio_la_clave_va_aparte():
    """Playwright descarta en silencio el usuario y la clave metidos en `server`."""
    with salida_vigilada(proxy="http://ana:c%40ve@proxy.ejemplo:8080") as salida:
        assert salida.proxy == {"server": "http://proxy.ejemplo:8080", "username": "ana",
                                "password": "c@ve"}
    assert proxy_para_browser("socks5://1.2.3.4:1080") == {"server": "socks5://1.2.3.4:1080"}


# --- qué falla escala y cuál no --------------------------------------------------------------
def test_un_corte_escala_y_un_puerto_cerrado_no(monkeypatch):
    def corta(h):
        h.connection.close()

    srv = _servir("127.0.0.1", corta)
    try:
        for f in (StaticFetcher(), TLSFetcher()):
            with pytest.raises(TierError):
                f.fetch(f"http://127.0.0.1:{srv.server_port}/", _ctx(allow_private=True))
    finally:
        srv.shutdown()
        srv.server_close()
    for f in (StaticFetcher(), TLSFetcher()):
        with pytest.raises(FetchError) as e:
            f.fetch(f"http://127.0.0.1:{srv.server_port}/", _ctx(allow_private=True))
        assert not isinstance(e.value, TierError)
