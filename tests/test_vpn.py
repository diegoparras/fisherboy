"""La salida por Proton VPN: elegir país o servidor, abrir el túnel y pasar el pedido.

`wireproxy` se reemplaza por un programa de mentira que lee la misma configuración, contesta
`/metrics` y hace de SOCKS5: anota por qué servidor salió cada conexión.
"""
from __future__ import annotations

import base64
import http.client
import http.server
import json
import stat
import sys
import textwrap
import threading
import time

import httpx
import pytest

from app.config import Settings
from app.security.ssrf import SSRFError
from app.vpn import cliente, servicio, tuneles
from app.vpn.__main__ import clave_de
from app.vpn.catalogo import catalogo, normalizar
from app.vpn.tuneles import SinTunel, Tuneles

CLAVE = base64.b64encode(b"k" * 32).decode()
TOKEN = "token-de-la-vpn-0123456789"
URL_VPN = "http://fisherboy-vpn:8888"
AR = {s.id for s in catalogo().por_pais["AR"]}

FALSO = '''
import configparser, http.server, json, os, socket, socketserver, struct, sys, threading
arg = sys.argv
ruta, info = arg[arg.index("--config") + 1], arg[arg.index("--info") + 1]
c = configparser.ConfigParser(); c.read(ruta)
ip = c["Peer"]["Endpoint"].split(":")[0]
aca = os.path.dirname(os.path.abspath(__file__))
with open(aca + "/arranques", "a") as f:
    f.write(json.dumps({"ip": ip, "modo": oct(os.stat(ruta).st_mode & 0o777), "ruta": ruta,
                        "clave": c["Interface"]["PrivateKey"]}) + "\\n")
def lista(nombre):
    try: return open(aca + "/" + nombre).read().split()
    except OSError: return []
class M(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        t = 0 if ip in lista("mudos") else (1 if ip in lista("muertos") else __import__("time").time())
        b = f"last_handshake_time_sec={int(t)}\\n".encode()
        self.send_response(200); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def log_message(self, *a): pass
class S(socketserver.BaseRequestHandler):
    def handle(self):
        s = self.request; s.recv(3); s.sendall(b"\\x05\\x00")
        _, _, _, tipo = s.recv(4); n = s.recv(1)[0]; host = s.recv(n).decode(); s.recv(2)
        with open(aca + "/salidas", "a") as f: f.write(ip + " " + host + "\\n")
        if host.startswith("no-anda"): s.sendall(b"\\x05\\x04\\x00\\x01" + bytes(6)); return
        d = socket.create_connection(("127.0.0.1", int(open(aca + "/sitio").read())))
        s.sendall(b"\\x05\\x00\\x00\\x01" + bytes(6))
        def pasar(a, b):
            try:
                while (x := a.recv(65536)): b.sendall(x)
                b.shutdown(socket.SHUT_WR)
            except OSError: pass
        h = threading.Thread(target=pasar, args=(s, d), daemon=True); h.start(); pasar(d, s); h.join(5)
socketserver.ThreadingTCPServer.allow_reuse_address = True
socketserver.ThreadingTCPServer.daemon_threads = True
m = http.server.ThreadingHTTPServer((info.split(":")[0], int(info.split(":")[1])), M)
threading.Thread(target=m.serve_forever, daemon=True).start()
b = c["Socks5"]["BindAddress"].split(":")
socketserver.ThreadingTCPServer((b[0], int(b[1])), S).serve_forever()
'''


class _Sitio(http.server.BaseHTTPRequestHandler):
    def _contestar(self):
        n = int(self.headers.get("Content-Length") or 0)
        b = json.dumps({"ruta": self.path, "host": self.headers.get("Host"),
                        "cuerpo": self.rfile.read(n).decode(),
                        "cabeceras": sorted(k.lower() for k in self.headers)}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    do_GET = do_POST = _contestar

    def log_message(self, *a):
        pass


class Falso:
    """La carpeta del programa de mentira: qué arrancó y por dónde salió."""

    def __init__(self, carpeta):
        self.carpeta = carpeta
        self.programa = carpeta / "wireproxy"
        self.programa.write_text(f"#!{sys.executable}\n" + textwrap.dedent(FALSO))
        self.programa.chmod(self.programa.stat().st_mode | stat.S_IXUSR)

    def _lineas(self, nombre):
        ruta = self.carpeta / nombre
        return ruta.read_text().splitlines() if ruta.exists() else []

    @property
    def arranques(self):
        return [json.loads(x) for x in self._lineas("arranques")]

    @property
    def salidas(self):
        return [tuple(x.split()) for x in self._lineas("salidas")]

    def marcar(self, nombre, *servidores):
        (self.carpeta / nombre).write_text("\n".join(catalogo().servidores[s].ip for s in servidores))


@pytest.fixture
def falso(tmp_path):
    f = Falso(tmp_path)
    sitio = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Sitio)
    threading.Thread(target=sitio.serve_forever, daemon=True).start()
    (tmp_path / "sitio").write_text(str(sitio.server_address[1]))
    yield f
    sitio.shutdown()
    sitio.server_close()


@pytest.fixture
def abrir(falso):
    hechos = []

    def hacer(**k):
        t = Tuneles(CLAVE, binario=str(falso.programa), **{"esperar_s": 10.0, **k})
        hechos.append(t)
        return t
    yield hacer
    for t in hechos:
        t.cerrar()


@pytest.fixture
def proxy(abrir):
    """El servicio andando. → una función que arma su dirección para una elección."""
    t = abrir()
    s = servicio.Servicio(("127.0.0.1", 0), t, TOKEN)
    threading.Thread(target=s.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()

    def url(eleccion, clave=TOKEN):
        return f"http://{eleccion}:{clave}@127.0.0.1:{s.server_address[1]}"
    url.tuneles, url.puerto = t, s.server_address[1]
    yield url
    s.shutdown()
    s.server_close()


def _ip(servidor):
    return catalogo().servidores[servidor].ip


# --- la lista --------------------------------------------------------------------------------
def test_la_lista_trae_paises_y_servidores_usables():
    cat = catalogo()
    assert len(cat.paises) > 100 and len(AR) >= 3 and set(cat.por_pais) == set(cat.paises)
    for s in cat.servidores.values():
        assert tuneles.clave_valida(s.clave_publica) and s.ip.count(".") == 3 and s.pais in cat.paises


@pytest.mark.parametrize("escrito,queda", [
    ("AR", "AR"), ("ar", "AR"), ("Argentina", "AR"), (" argentina ", "AR"), ("AR#53", "AR-53"),
    ("ar-53", "AR-53"), ("UK", "GB"), ("united  states", "US")])
def test_se_puede_escribir_de_varias_formas(escrito, queda):
    assert normalizar(escrito) == queda


@pytest.mark.parametrize("escrito", ["", "ZZ", "AR-99999", "AR:x@otro", "../AR", None])
def test_lo_que_no_esta_en_la_lista_no_va(escrito):
    with pytest.raises(ValueError):
        normalizar(escrito)


# --- del lado de Fisherboy ---------------------------------------------------------------------
def _settings(**k):
    return Settings({"VPN_URL": URL_VPN, "VPN_TOKEN": "a/b:c@d-0123456789", **k})


def test_la_eleccion_pasa_a_ser_la_direccion_del_servicio():
    assert cliente.direccion(_settings(), "proton:argentina") == \
        "http://AR:a%2Fb%3Ac%40d-0123456789@fisherboy-vpn:8888"
    assert cliente.proxy_revisado(_settings(), "Proton:AR#53").startswith("http://AR-53:")


@pytest.mark.parametrize("faltan", [{"VPN_URL": ""}, {"VPN_TOKEN": ""}])
def test_sin_configurar_se_dice(faltan):
    with pytest.raises(ValueError, match="VPN_URL"):
        cliente.proxy_revisado(_settings(**faltan), "proton:AR")


@pytest.mark.parametrize("proxy", ["http://AR:x@127.0.0.1:8888", "http://10.0.4.9:8888"])
def test_la_direccion_interna_no_se_puede_escribir_a_mano(proxy):
    with pytest.raises(SSRFError):
        cliente.proxy_revisado(_settings(), proxy)


# --- los túneles -------------------------------------------------------------------------------
def test_un_servidor_se_abre_una_vez_y_la_clave_no_queda_en_el_disco(abrir, falso):
    from pathlib import Path
    t = abrir()
    for _ in range(3):
        with t.usar("AR-53") as (servidor, _puerto):
            assert servidor == "AR-53"
    assert len(falso.arranques) == 1
    a = falso.arranques[0]
    assert (a["ip"], a["modo"], a["clave"]) == (_ip("AR-53"), "0o600", CLAVE)
    assert not Path(a["ruta"]).exists() and not Path(a["ruta"]).parent.exists()


def test_un_pais_mantiene_su_servidor(abrir):
    t = abrir()
    vistos = set()
    for _ in range(5):
        with t.usar("AR") as (servidor, _):
            vistos.add(servidor)
    assert len(vistos) == 1 and vistos <= AR


def test_pedidos_a_la_vez_no_abren_dos_veces_el_mismo(abrir, falso):
    t, errores = abrir(), []

    def uno():
        try:
            with t.usar("AR-1"):
                time.sleep(0.05)
        except Exception as e:  # noqa: BLE001
            errores.append(e)
    hilos = [threading.Thread(target=uno) for _ in range(8)]
    [h.start() for h in hilos]
    [h.join() for h in hilos]
    assert not errores and len(falso.arranques) == 1
    assert t.estado() == [{"servidor": "AR-1", "pais": "AR", "en_uso": 0}]


def test_si_un_servidor_no_contesta_se_prueba_otro_del_pais(abrir, falso):
    mudos = sorted(AR)[:-1][:2]
    falso.marcar("mudos", *mudos)
    t = abrir(esperar_s=1.5)
    t._del_pais["AR"] = mudos[0]
    with t.usar("AR") as (servidor, _):
        assert servidor not in mudos
    antes = len(falso.arranques)
    with t.usar("AR") as (otra_vez, _):
        assert otra_vez == servidor
    assert len(falso.arranques) == antes


def test_un_servidor_elegido_que_no_contesta_no_se_cambia_por_otro(abrir, falso):
    falso.marcar("mudos", "AR-53")
    t = abrir(esperar_s=1.0)
    with pytest.raises(SinTunel, match="AR-53"), t.usar("AR-53"):
        pass
    assert {a["ip"] for a in falso.arranques} == {_ip("AR-53")} and t.estado() == []


def test_el_tope_cierra_el_que_hace_mas_que_no_se_usa(abrir):
    t = abrir(maximo=2)
    for s in ("AR-1", "AR-25", "AR-53"):
        with t.usar(s):
            pass
    assert [x["servidor"] for x in t.estado()] == ["AR-25", "AR-53"]
    with t.usar("AR-25"), t.usar("AR-53"), pytest.raises(SinTunel, match="tope"), t.usar("AR-1"):
        pass


def test_los_quietos_se_cierran_y_los_que_estan_en_uso_no(abrir):
    t = abrir(quieto_s=0.0)
    with t.usar("AR-1"):
        with t.usar("AR-25"):
            pass
        time.sleep(0.01)
        t.cerrar_quietos()
        assert [x["servidor"] for x in t.estado()] == ["AR-1"]


def test_con_otro_abierto_el_que_no_se_usa_se_cierra_enseguida(abrir):
    """Con la misma clave en varios servidores, Proton corta alguno: que no quede uno de más."""
    t = abrir(acompanado_s=0.0)
    with t.usar("AR-1"):
        pass
    time.sleep(0.01)
    t.cerrar_quietos()
    assert [x["servidor"] for x in t.estado()] == ["AR-1"], "solo, espera el rato largo"
    with t.usar("US"):
        assert [x["pais"] for x in t.estado()] == ["US"]
        with t.usar("AR-1"):
            assert {x["pais"] for x in t.estado()} == {"AR", "US"}, "en uso no se corta ninguno"
    time.sleep(0.01)
    t.cerrar_quietos()
    assert [x["pais"] for x in t.estado()] == ["US"], "queda el último que se usó"


def test_un_tunel_que_dejo_de_contestar_se_cambia(abrir, falso):
    t = abrir()
    with t.usar("AR") as (servidor, _):
        pass
    t.fallo(servidor)
    assert t.estado(), "si Proton contesta, el problema era del sitio"
    falso.marcar("muertos", servidor)
    t.fallo(servidor)
    assert t.estado() == []
    with t.usar("AR") as (otro, _):
        assert otro != servidor


def test_sin_el_programa_se_dice(abrir):
    t = abrir()
    t._binario = "/no/existe/wireproxy"
    with pytest.raises(SinTunel, match="wireproxy"), t.usar("AR-1"):
        pass


# --- el proxy ----------------------------------------------------------------------------------
def test_un_pedido_sale_por_el_servidor_elegido(proxy, falso):
    with httpx.Client(proxy=proxy("AR-53")) as c:
        r = c.post("http://sitio.example/ruta?a=1", content="hola")
    d = r.json()
    assert (d["ruta"], d["host"], d["cuerpo"]) == ("/ruta?a=1", "sitio.example", "hola")
    assert "proxy-authorization" not in d["cabeceras"], "la clave no le llega al sitio"
    assert falso.salidas == [(_ip("AR-53"), "sitio.example")]


def test_connect_arma_el_tunel_y_el_nombre_viaja_sin_resolver(proxy, falso):
    con = http.client.HTTPConnection("127.0.0.1", proxy.puerto, timeout=10)
    cred = base64.b64encode(f"AR-25:{TOKEN}".encode()).decode()
    con.set_tunnel("no-existe-en-ningun-dns.example", 443, {"Proxy-Authorization": f"Basic {cred}"})
    con.request("GET", "/x")
    assert json.loads(con.getresponse().read())["ruta"] == "/x"
    con.close()
    assert falso.salidas == [(_ip("AR-25"), "no-existe-en-ningun-dns.example")]


def test_cada_trabajo_sale_por_su_pais_con_un_solo_servicio(proxy, falso):
    for eleccion in ("AR", "US", "AR"):
        with httpx.Client(proxy=proxy(eleccion)) as c:
            assert c.get("http://sitio.example/").status_code == 200
    paises = [next(s.pais for s in catalogo().servidores.values() if s.ip == ip)
              for ip, _ in falso.salidas]
    assert paises == ["AR", "US", "AR"] and falso.salidas[0] == falso.salidas[2]


@pytest.mark.parametrize("clave", ["", "otra-clave-cualquiera"])
def test_sin_la_clave_no_se_pasa(proxy, falso, clave):
    with httpx.Client(proxy=proxy("AR-1", clave)) as c:
        r = c.get("http://sitio.example/")
    assert r.status_code == 407 and "Basic" in r.headers["proxy-authenticate"]
    assert falso.arranques == []


@pytest.mark.parametrize("destino,codigo", [
    ("http://127.0.0.1/", 403), ("http://10.0.4.4:8000/", 403), ("http://localhost/", 403),
    ("http://169.254.169.254/", 403)])
def test_no_lleva_a_la_red_interna(proxy, falso, destino, codigo):
    with httpx.Client(proxy=proxy("AR-1")) as c:
        assert c.get(destino).status_code == codigo
    assert falso.arranques == []


def test_lo_que_falla_se_explica(proxy, falso):
    with httpx.Client(proxy=proxy("AR-1")) as c:
        r = c.get("http://no-anda.example/")
        assert (r.status_code, r.reason_phrase) == (502, "AR-1: el sitio no contesta")
        with pytest.raises(httpx.ProxyError, match="AR-1: el sitio no contesta"):
            c.get("https://no-anda.example/")
    with httpx.Client(proxy=proxy("ZZ")) as c:
        assert c.get("http://sitio.example/").status_code == 400
    falso.marcar("mudos", "AR-53")
    proxy.tuneles._esperar_s = 1.0
    with httpx.Client(proxy=proxy("AR-53")) as c:
        r = c.get("http://sitio.example/")
        assert (r.status_code, r.reason_phrase) == (503, "Proton no contesta en AR-53")


def test_la_salud_contesta_sin_clave_y_no_cuenta_nada(proxy):
    r = httpx.get(f"http://127.0.0.1:{proxy.puerto}/salud", trust_env=False)
    assert r.status_code == 200 and r.json() == {"ok": True}
    assert httpx.get(f"http://127.0.0.1:{proxy.puerto}/otra", trust_env=False).status_code == 404


# --- el arranque -------------------------------------------------------------------------------
def test_la_clave_sirve_sola_o_con_el_archivo_entero():
    assert clave_de(f" {CLAVE} ") == CLAVE
    assert clave_de(f"[Interface]\nPrivateKey = {CLAVE}\nAddress = 10.2.0.2/32") == CLAVE


@pytest.mark.parametrize("env,dice", [
    ({}, "PROTON_CLAVE"), ({"PROTON_CLAVE": "corta", "VPN_TOKEN": TOKEN}, "PROTON_CLAVE"),
    ({"PROTON_CLAVE": CLAVE}, "VPN_TOKEN"), ({"PROTON_CLAVE": CLAVE, "VPN_TOKEN": "corto"}, "VPN_TOKEN")])
def test_sin_lo_necesario_no_arranca_y_dice_que_falta(monkeypatch, caplog, env, dice):
    from app.vpn import __main__ as arranque
    for k in ("PROTON_CLAVE", "VPN_TOKEN"):
        monkeypatch.delenv(k, raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(arranque.novedades, "imprimir_cartel", lambda _: None)
    monkeypatch.setattr(arranque, "setup_logging", lambda _: None)
    assert arranque.main() == 1
    assert dice in caplog.text and CLAVE not in caplog.text


# --- las rutas ---------------------------------------------------------------------------------
@pytest.fixture
def como(client_factory, tmp_path, monkeypatch):
    from app.security import auth
    monkeypatch.setattr(auth, "_PASSWORDS", {"dios": "zeus", "angel": "gabriel", "humano": "eva"})
    monkeypatch.setattr(auth, "API_TOKEN", None)
    monkeypatch.delenv("FISHERBOY_OPEN_GOD", raising=False)
    monkeypatch.delenv("HUMAN_OPEN", raising=False)

    def hacer(rol="angel", **k):
        c = client_factory(**{"COOKIE_SECURE": "0", "DATA_DIR": str(tmp_path), "SECRET_KEY": "s" * 40,
                              "VPN_URL": URL_VPN, "VPN_TOKEN": TOKEN, **k})
        if rol:
            c.cookies.set(auth.COOKIE_NAME, auth.make_token(rol, sub="u-ana"))
        return c
    return hacer


def test_la_lista_para_la_pantalla(como):
    d = como().get("/api/vpn").json()
    ar = next(p for p in d["paises"] if p["codigo"] == "AR")
    assert d["disponible"] is True and {s["id"] for s in ar["servidores"]} == AR
    assert TOKEN not in str(d) and "fisherboy-vpn" not in str(d)
    assert como(VPN_TOKEN="").get("/api/vpn").json() == {"disponible": False, "paises": []}
    assert como("humano").get("/api/vpn").status_code == 403
    assert como(None).get("/api/vpn").status_code == 401


def test_un_trabajo_sale_por_proton_sin_que_la_clave_vuelva(como, fake_queue):
    c = como()
    r = c.post("/api/jobs", json={"url": "https://1.1.1.1/", "proxy": "proton:argentina"})
    assert r.status_code == 202, r.text
    sobre = fake_queue.get(r.json()["job_id"])
    assert sobre.meta["proxy"] == f"http://AR:{TOKEN}@fisherboy-vpn:8888"       # lo que ve el worker
    visto = c.get(f"/api/jobs/{sobre.job_id}").text
    assert TOKEN not in visto and "fisherboy-vpn" not in visto and "proton:AR" in visto


def test_un_lote_tambien_y_la_direccion_interna_a_mano_no(como, fake_queue):
    c = como()
    urls = ["https://1.1.1.1/", "https://8.8.8.8/"]
    assert c.post("/api/lotes", json={"urls": urls, "proxy": "proton:AR-53"}).status_code == 202
    for proxy in (f"http://AR:{TOKEN}@127.0.0.1:8888", "proton:ZZ"):
        r = c.post("/api/jobs", json={"url": urls[0], "proxy": proxy})
        assert r.status_code == 400 and "proxy" in r.json()["detail"], r.text
    r = como(VPN_URL="").post("/api/jobs", json={"url": urls[0], "proxy": "proton:AR"})
    assert r.status_code == 400 and "VPN_URL" in r.json()["detail"]


def test_un_programado_la_guarda_y_sale_con_la_clave_de_hoy(como):
    from app.api.admision import armar_guardado
    from app.privacy_policy import get_policy
    c = como()
    r = c.post("/api/programados", json={
        "nombre": "todos los días", "cada": {"tipo": "horas", "n": 24},
        "pedido": {"url": "https://1.1.1.1/", "proxy": "proton:ar"}})
    assert r.status_code == 201, r.text
    assert "proton:AR" in r.text and TOKEN not in c.get("/api/programados").text
    s = _settings(VPN_TOKEN="otra-clave-0123456789")
    sobre = armar_guardado(s, get_policy(s.privacy_matrix_path), {"url": "https://1.1.1.1/", "proxy": "proton:AR"},
                           role="angel", dueno="p:u-ana", webhook=None)
    assert sobre.meta["proxy"] == "http://AR:otra-clave-0123456789@fisherboy-vpn:8888"


def test_el_historial_la_recuerda_y_un_proxy_propio_no():
    from app.historial import pedido_de
    from app.models import Sobre
    def sobre(**meta):
        return Sobre(job_id="x", source_url="https://1.1.1.1/", privacy_mode="opaco", rol="angel", meta=meta)
    pedido, secretos = pedido_de(sobre(proxy=f"http://AR:{TOKEN}@v:1", proton="proton:AR"))
    assert pedido["proxy"] == "proton:AR" and "proxy" not in secretos
    assert pedido_de(sobre(proton="proton:AR"))[0]["proxy"] == "proton:AR", "con la dirección ya borrada"
    pedido, secretos = pedido_de(sobre(proxy="http://a:b@8.8.8.8:1"))
    assert "proxy" not in pedido and secretos == ["proxy"]


def test_no_se_guarda_como_un_proxy_mas(como):
    r = como().post("/api/proxies", json={"nombre": "ar", "proxy": "proton:AR"})
    assert r.status_code == 400 and "Proton" in r.json()["detail"]


def test_probar_dice_por_que_no_salio(como, proxy, falso, monkeypatch):
    monkeypatch.setenv("NO_PROXY", "")
    c = como(VPN_URL=f"http://127.0.0.1:{proxy.puerto}")
    falso.marcar("mudos", "AR-53")
    proxy.tuneles._esperar_s = 1.0
    d = c.post("/api/proxy/test", json={"proxy": "proton:AR-53"}).json()
    assert d["ok"] is False and TOKEN not in str(d)


def test_el_mcp_tambien_la_acepta(fake_queue, monkeypatch):
    from app import mcp_server
    from tests.test_mcp_http import _llamar_tool
    monkeypatch.setenv("MCP_ROLE", "angel")
    monkeypatch.setattr(mcp_server, "get_settings", lambda: _settings(VPN_TOKEN=TOKEN))
    d = _llamar_tool(fake_queue, "submit_job", {"url": "https://1.1.1.1/", "proxy": "proton:AR#53"})
    assert fake_queue.get(d["job_id"]).meta["proxy"] == f"http://AR-53:{TOKEN}@fisherboy-vpn:8888"
    with pytest.raises(Exception, match="proxy"):
        _llamar_tool(fake_queue, "submit_job", {"url": "https://1.1.1.1/", "proxy": "http://127.0.0.1:8888"})
