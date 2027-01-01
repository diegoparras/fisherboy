"""La pantalla «En vivo» del agente: arrancar una sesión, verla, manejarla y lo que deja.

Las pruebas en Chromium atajan `/api/agent`, `/api/recetas` y `/api/sesiones` con un servidor
de mentira (`Falso`): el de prueba no tiene el agente prendido ni un navegador de verdad. Las
rutas de verdad se prueban en `test_agente_pantalla_api.py` y `test_browser_agent.py`.
"""
from __future__ import annotations

import json
import re
import struct
import time
import zlib
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

UI = Path(__file__).resolve().parent.parent / "app" / "ui"
JS = UI / "static" / "js"
IDIOMAS = ["es", "en", "fr", "pt", "it", "zh", "ja"]
TOKEN = "t" * 32
SECRETO = "s3creto-que-no-se-guarda"


# --------------------------------------------------------------------------- lo que se sirve
@pytest.fixture(scope="module")
def html():
    return (UI / "index.html").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def scripts():
    return "\n".join(p.read_text(encoding="utf-8") for p in sorted(JS.glob("*.js")))


@pytest.fixture(scope="module")
def textos():
    fuente = (UI / "i18n.js").read_text(encoding="utf-8")
    cortes = [(m.group(1), m.start()) for m in re.finditer(r"^    ([a-z]{2}): \{$", fuente, re.M)]
    assert [c[0] for c in cortes] == IDIOMAS
    out = {}
    for i, (idioma, desde) in enumerate(cortes):
        hasta = cortes[i + 1][1] if i + 1 < len(cortes) else len(fuente)
        out[idioma] = dict(re.findall(r'^\s*"([\w.]+)":\s*"((?:[^"\\]|\\.)*)",?\s*$',
                                      fuente[desde:hasta], re.M))
    return out


def _seccion(html: str) -> str:
    desde = html.index('data-vistas="en-vivo"')
    return html[desde:html.index("</section>", desde)]


def test_la_vista_trae_el_formulario_la_pantalla_y_el_final(html):
    seccion = _seccion(html)
    for id_ in ("ag-form", "ag-url", "ag-dominios", "ag-receta-sel", "ag-receta", "ag-variables",
                "ag-secretos", "ag-sec-agregar", "ag-sesion", "ag-ia", "ag-objetivo", "ag-mantener",
                "ag-traza", "ag-arrancar", "ag-vivo", "ag-estado", "ag-tomar", "ag-devolver",
                "ag-cerrar", "ag-stage", "ag-frame", "ag-tipeo", "ag-log", "ag-ok", "ag-ok-si",
                "ag-ok-no", "ag-fin", "ag-archivos", "ag-sugerida", "ag-nueva"):
        assert f'id="{id_}"' in seccion, id_
    for id_ in ("ag-apagado", "ag-aviso"):
        assert re.search(rf'<p class="[^"]*\bhidden\b[^"]*" id="{id_}" role="status"', seccion), id_
    assert re.search(r'<p class="[^"]*\bhidden\b[^"]*" id="ag-error" role="alert"', seccion)
    assert re.search(r'<div class="panel hidden" id="ag-vivo"', seccion), "la pantalla arranca oculta"
    assert re.search(r'<div class="panel hidden" id="ag-fin"', seccion), "el final arranca oculto"


def test_cada_campo_tiene_su_etiqueta(html):
    seccion = _seccion(html)
    for campo in ("url", "dominios", "receta-sel", "receta", "variables", "sesion", "objetivo"):
        assert re.search(rf'<label[^>]* for="ag-{campo}" data-i18n="ag\.[\w.]+">', seccion), campo


def test_el_item_del_menu_va_en_su_grupo_entre_scrapear_y_sistema(html):
    nav = html[html.index('<nav id="nav"'):html.index("</nav>")]
    assert nav.index('data-vista="historial"') < nav.index('data-i18n="nav.g.agente"') \
        < nav.index('data-vista="en-vivo"') < nav.index('data-i18n="nav.g.sistema"')


def test_el_script_se_carga_y_no_guarda_nada_en_el_navegador(html):
    assert '<script src="/ui/js/agente.js"></script>' in html
    assert html.index("/ui/js/agente.js") < html.index("/ui/js/arranque.js")
    agente = (JS / "agente.js").read_text(encoding="utf-8")
    assert "localStorage" not in agente and "sessionStorage" not in agente


def test_los_textos_estan_en_los_siete_idiomas(html, scripts, textos):
    usadas = set(re.findall(r'data-i18n(?:-ph|-aria|-title|-html)?="(ag\.[\w.]+)"', html))
    usadas |= set(re.findall(r'"(ag\.[\w.]*\w)"', scripts))
    assert len(usadas) >= 40
    propias_es = {k for k in textos["es"] if k.startswith("ag.")}
    assert usadas <= propias_es, sorted(usadas - propias_es)
    assert propias_es <= usadas, f"textos que nadie usa: {sorted(propias_es - usadas)}"
    for idioma in IDIOMAS:
        propias = {k for k in textos[idioma] if k.startswith("ag.")}
        assert propias == propias_es, f"{idioma}: {sorted(propias ^ propias_es)}"
        assert all(textos[idioma][k].strip() for k in propias), idioma
    # «Agente» se escribe igual en varios idiomas: el nombre del grupo no entra en la cuenta.
    for clave in sorted(propias_es | {"nav.v.enVivo", "vista.enVivo.sub"}):
        distintos = {textos[i][clave] for i in IDIOMAS}
        assert len(distintos) >= 5, f"{clave}: hay idiomas sin traducir"


@pytest.mark.parametrize("clave,marcas", [
    ("ag.err.variables", ["{linea}"]),
    ("ag.capturas", ["{n}"]),
    ("ag.guardada", ["{nombre}"]),
])
def test_los_textos_con_hueco_lo_conservan(textos, clave, marcas):
    for idioma in IDIOMAS:
        for marca in marcas:
            assert marca in textos[idioma][clave], f"{idioma}: {clave} sin {marca}"


def test_el_aviso_de_apagado_dice_que_configurar(textos):
    for idioma in IDIOMAS:
        assert "AGENT_ALLOWED_DOMAINS" in textos[idioma]["ag.apagado"], idioma


# --------------------------------------------------------------------------- el servidor de mentira
def _png(ancho: int = 1280, alto: int = 800) -> bytes:
    """Una imagen lisa del tamaño del navegador remoto (para que los clics se escalen)."""
    def trozo(tipo: bytes, datos: bytes) -> bytes:
        return struct.pack(">I", len(datos)) + tipo + datos + struct.pack(">I", zlib.crc32(tipo + datos))
    filas = b"".join(b"\x00" + b"\x80\x90\xa0" * ancho for _ in range(alto))
    return (b"\x89PNG\r\n\x1a\n" + trozo(b"IHDR", struct.pack(">IIBBBBB", ancho, alto, 8, 2, 0, 0, 0))
            + trozo(b"IDAT", zlib.compress(filas, 9)) + trozo(b"IEND", b""))


IMAGEN = _png()
VIVOS = ("arrancando", "corriendo", "humano", "esperando_humano", "esperando_ok")


def _resumen(estado: str = "corriendo", **extra) -> dict:
    base = {"estado": estado, "error": "", "motivo_humano": "", "alerta": "",
            "url": "https://portal.example.com/inicio", "seq": 1, "ia": False, "log": [],
            "archivos": [], "resumen": "", "ok_pedido": None, "capturas": 0}
    return {**base, **extra}


class Falso:
    """Lo que contestan las rutas del agente en estas pruebas, y qué les pidieron.

    `resumen` es lo que dice la sesión ahora (las pruebas lo cambian para que avance)."""

    def __init__(self, *, encendido=True, abierto=False, sesiones=(), resumen=None, recetas=(),
                 guardadas=(), arranque=None, sugerida=None, capturas=()):
        self.encendido, self.abierto = encendido, abierto
        self.sesiones = list(sesiones)
        self.resumen = resumen or _resumen("arrancando", seq=0)
        self.recetas = list(recetas)
        self.guardadas = list(guardadas)
        self.arranque = arranque            # (código, detalle) para rechazar el arranque
        self.sugerida = sugerida if sugerida is not None else {"receta": [], "omitidos": [], "notas": []}
        self.capturas = list(capturas)
        self.llamadas: list[tuple] = []     # (método, ruta, cuerpo)
        self.fotos: list[dict] = []         # los parámetros de cada pedido de foto
        self.vencido = False                # el login de la pantalla venció: todo da 401

    def __call__(self, pagina):
        pagina.route("**/api/me", self._me)
        pagina.route(re.compile(r"/api/agent(?:[/?]|$)"), self._agente)
        pagina.route(re.compile(r"/api/recetas(?:[/?]|$)"), self._recetas)
        pagina.route(re.compile(r"/api/sesiones(?:[/?]|$)"), self._sesiones)

    def pedidos(self, metodo: str, ruta: str | None = None) -> list[tuple]:
        return [ll for ll in self.llamadas if ll[0] == metodo and (ruta is None or ll[1] == ruta)]

    def _me(self, ruta):
        real = ruta.fetch().json()
        ruta.fulfill(json={**real, "agente": self.encendido, "agente_abierto": self.abierto})

    def _agente(self, ruta):
        pedido = ruta.request
        partes = urlsplit(pedido.url)
        resto = partes.path.split("/api/agent", 1)[1].strip("/")
        cuerpo = json.loads(pedido.post_data) if pedido.post_data else None
        if not resto.endswith("frame"):
            self.llamadas.append((pedido.method, resto, cuerpo))
        if resto == "" and pedido.method == "GET":
            return ruta.fulfill(json={"encendido": self.encendido, "max": 2, "sesiones": self.sesiones})
        if resto == "start":
            if self.arranque:
                return ruta.fulfill(status=self.arranque[0], json={"detail": self.arranque[1]})
            self.resumen = _resumen("corriendo", seq=1, url=cuerpo.get("url", ""))
            self.sesiones = [{"token": TOKEN, "estado": "corriendo", "url": cuerpo.get("url", ""),
                              "ia": bool(cuerpo.get("ia")), "hace_s": 0}]
            return ruta.fulfill(json={"token": TOKEN, "estado": "arrancando", "ia": bool(cuerpo.get("ia")),
                                      "ancho": 1280, "alto": 800})
        token, _, accion = resto.partition("/")
        if self.vencido:
            if accion == "frame":
                self.fotos.append({})
            return ruta.fulfill(status=401, json={"detail": "Necesitás iniciar sesión."})
        if token != TOKEN:
            return ruta.fulfill(status=404, json={"detail": "Esa sesión de agente no existe."})
        if accion == "frame":
            q = {k: v[0] for k, v in parse_qs(partes.query).items()}
            self.fotos.append(q)
            cab = {"X-Agent-Estado": self.resumen["estado"], "X-Agent-Seq": str(self.resumen["seq"]),
                   "X-Agent-Url": self.resumen["url"], "Cache-Control": "no-store"}
            if int(q.get("desde", "0")) >= self.resumen["seq"]:
                return ruta.fulfill(status=204, headers=cab)
            return ruta.fulfill(status=200, headers={**cab, "Content-Type": "image/png"}, body=IMAGEN)
        if accion == "" and pedido.method == "GET":
            return ruta.fulfill(json=self.resumen)
        if accion == "" and pedido.method == "DELETE":
            self.resumen = _resumen("cerrado", seq=self.resumen["seq"])
            self.sesiones = []
            return ruta.fulfill(json={"ok": True})
        if accion == "takeover":
            self.resumen = {**self.resumen, "estado": "humano", "motivo_humano": "Control tomado por una persona"}
        elif accion == "resume":
            self.resumen = {**self.resumen, "estado": "corriendo", "motivo_humano": ""}
        elif accion in ("ok", "no"):
            self.resumen = {**self.resumen, "estado": "corriendo", "ok_pedido": None}
        elif accion == "captures":
            return ruta.fulfill(json={"capturas": self.capturas})
        elif accion == "receta-sugerida":
            return ruta.fulfill(json=self.sugerida)
        elif accion.startswith("files/"):
            return ruta.fulfill(body=b"%PDF-1.4 prueba", headers={"Content-Type": "application/pdf"})
        return ruta.fulfill(json={"ok": True, "estado": self.resumen["estado"]})

    def _recetas(self, ruta):
        pedido = ruta.request
        resto = urlsplit(pedido.url).path.split("/api/recetas", 1)[1].strip("/")
        cuerpo = json.loads(pedido.post_data) if pedido.post_data else None
        self.llamadas.append((pedido.method, "recetas/" + resto, cuerpo))
        if resto == "" and pedido.method == "GET":
            lista = [{k: v for k, v in r.items() if k != "pasos"} | {"n_pasos": len(r["pasos"])}
                     for r in self.recetas]
            return ruta.fulfill(json={"recetas": lista, "tope": 200, "disponible": True})
        if resto == "" and pedido.method == "POST":
            nueva = {"id": "f" * 32, "sitio": "portal.example.com", **cuerpo}
            self.recetas.insert(0, nueva)
            return ruta.fulfill(status=201, json=nueva)
        receta = next((r for r in self.recetas if r["id"] == resto), None)
        if receta is None:
            return ruta.fulfill(status=404, json={"detail": "Esa receta no existe."})
        return ruta.fulfill(json=receta)

    def _sesiones(self, ruta):
        self.llamadas.append((ruta.request.method, "sesiones", None))
        ruta.fulfill(json={"sesiones": self.guardadas, "persistentes": True})


def _abrir(abrir_ui, falso: Falso, **kw):
    pagina = abrir_ui("#/en-vivo", antes=falso, **kw)
    pagina.wait_for_function("['ag-form-caja', 'ag-vivo', 'ag-apagado'].some("
                             "(id) => !document.getElementById(id).classList.contains('hidden'))")
    return pagina


def _esperar(pagina, condicion, segundos: float = 5.0, que: str = "") -> None:
    """Espera dándole la vuelta a Playwright: las rutas falsas sólo contestan mientras tanto."""
    limite = time.time() + segundos
    while time.time() < limite:
        if condicion():
            return
        pagina.wait_for_timeout(50)
    raise AssertionError(f"no pasó a tiempo: {que}")


def _arrancar(pagina, url: str = "https://portal.example.com/") -> None:
    pagina.fill("#ag-url", url)
    pagina.click("#ag-arrancar")
    pagina.wait_for_selector("#ag-vivo:not(.hidden)")


# --------------------------------------------------------------------------- en el navegador


@pytest.mark.browser
def test_arrancar_manda_lo_que_se_cargo_y_no_guarda_el_secreto(abrir_ui):
    falso = Falso()
    pagina = _abrir(abrir_ui, falso)
    receta = [{"do": "type", "sel": "#clave", "text": "{{secret:clave_portal}}"},
              {"do": "click", "sel": "#entrar"}]
    pagina.fill("#ag-url", "https://portal.example.com/login")
    pagina.fill("#ag-dominios", "portal.example.com, Otro.Example.com")
    pagina.fill("#ag-receta", json.dumps(receta))
    pagina.dispatch_event("#ag-receta", "change")
    # El secreto que pide la receta aparece solo, para cargarle el valor.
    pagina.wait_for_selector(".ag-sec-fila .ag-sec-nombre")
    assert pagina.input_value(".ag-sec-fila .ag-sec-nombre") == "clave_portal"
    assert pagina.get_attribute(".ag-sec-fila .ag-sec-valor", "type") == "password"
    pagina.fill(".ag-sec-fila .ag-sec-valor", SECRETO)
    pagina.fill("#ag-variables", "cuit = 20111111112\nzona=norte")
    pagina.fill("#ag-sesion", "mi-portal")
    pagina.click("label.switch:has(#ag-ia)")
    pagina.fill("#ag-objetivo", "Entrar y bajar el comprobante")
    pagina.click("label.switch:has(#ag-mantener)")
    pagina.click("label.switch:has(#ag-traza)")
    pagina.click("#ag-arrancar")
    pagina.wait_for_selector("#ag-vivo:not(.hidden)")
    (_, _, cuerpo), = falso.pedidos("POST", "start")
    assert cuerpo == {
        "url": "https://portal.example.com/login",
        "dominios": ["portal.example.com", "otro.example.com"],
        "receta": receta, "variables": {"cuit": "20111111112", "zona": "norte"},
        "secretos": {"clave_portal": SECRETO}, "session": "mi-portal", "ia": True,
        "objetivo": "Entrar y bajar el comprobante", "mantener": True, "traza": True,
    }
    # El valor del secreto no queda en ningún lado: ni en el campo ni en el navegador.
    assert pagina.input_value(".ag-sec-fila .ag-sec-valor") == ""
    guardado = pagina.evaluate("JSON.stringify(Object.assign({}, localStorage, sessionStorage))")
    assert SECRETO not in guardado
    assert pagina.errores == []


@pytest.mark.browser
def test_una_receta_exportada_tambien_sirve_pegada(abrir_ui):
    """Lo que baja «Exportar» en Recetas es un objeto con url, dominios y pasos."""
    falso = Falso()
    pagina = _abrir(abrir_ui, falso)
    exportada = {"nombre": "Portal", "url": "https://portal.example.com/x",
                 "dominios": ["portal.example.com"], "pasos": [{"do": "click", "sel": "#a"}]}
    pagina.fill("#ag-receta", json.dumps(exportada))
    pagina.dispatch_event("#ag-receta", "change")
    pagina.click("#ag-arrancar")
    pagina.wait_for_selector("#ag-vivo:not(.hidden)")
    (_, _, cuerpo), = falso.pedidos("POST", "start")
    assert cuerpo["url"] == "https://portal.example.com/x"
    assert cuerpo["dominios"] == ["portal.example.com"]
    assert cuerpo["receta"] == exportada["pasos"]


@pytest.mark.browser
@pytest.mark.parametrize("campo,valor,clave", [
    ("#ag-receta", "[{ esto no es json", "ag.err.receta"),
    ("#ag-variables", "sin signo igual", "ag.err.variables"),
])
def test_lo_mal_cargado_no_arranca_y_lo_dice(abrir_ui, campo, valor, clave):
    falso = Falso()
    pagina = _abrir(abrir_ui, falso)
    pagina.fill("#ag-url", "https://portal.example.com/")
    pagina.fill(campo, valor)
    pagina.click("#ag-arrancar")
    pagina.wait_for_selector("#ag-error:not(.hidden)")
    esperado = pagina.evaluate(f"T('{clave}', {{ linea: 'sin signo igual' }})")
    assert pagina.text_content("#ag-error") == esperado
    assert falso.pedidos("POST", "start") == []


@pytest.mark.browser
def test_sin_direccion_no_arranca(abrir_ui):
    falso = Falso()
    pagina = _abrir(abrir_ui, falso)
    pagina.click("#ag-arrancar")
    pagina.wait_for_selector("#ag-error:not(.hidden)")
    assert pagina.text_content("#ag-error") == pagina.evaluate("T('ag.err.url')")
    assert falso.pedidos("POST", "start") == []


@pytest.mark.browser
def test_abierto_pide_los_dominios(abrir_ui):
    """Con AGENT_ALLOWED_DOMAINS=* cada sesión dice los suyos: sin dominios no se arranca."""
    falso = Falso(abierto=True)
    pagina = _abrir(abrir_ui, falso)
    assert pagina.is_visible("#ag-dominios-falta")
    pagina.fill("#ag-url", "https://portal.example.com/")
    pagina.click("#ag-arrancar")
    pagina.wait_for_selector("#ag-error:not(.hidden)")
    assert pagina.text_content("#ag-error") == pagina.evaluate("T('ag.err.dominios')")
    assert falso.pedidos("POST", "start") == []


@pytest.mark.browser
def test_el_rechazo_del_servidor_se_muestra(abrir_ui):
    falso = Falso(arranque=(429, "Ya hay 2 sesiones de agente abiertas."))
    pagina = _abrir(abrir_ui, falso)
    pagina.fill("#ag-url", "https://portal.example.com/")
    pagina.click("#ag-arrancar")
    pagina.wait_for_selector("#ag-error:not(.hidden)")
    assert pagina.text_content("#ag-error") == "Ya hay 2 sesiones de agente abiertas."
    assert pagina.is_hidden("#ag-vivo")


@pytest.mark.browser
def test_la_imagen_se_pide_con_espera_larga_y_se_deja_de_pedir_al_salir(abrir_ui):
    falso = Falso()
    pagina = _abrir(abrir_ui, falso)
    _arrancar(pagina)
    pagina.wait_for_function("document.getElementById('ag-frame').src.startsWith('blob:')")
    assert falso.fotos[0] == {"desde": "0", "esperar_ms": "4000"}
    _esperar(pagina, lambda: any(f["desde"] == "1" for f in falso.fotos), que="pide desde la última")
    pagina.evaluate("irA('una-pagina')")
    pagina.wait_for_timeout(400)
    antes = len(falso.fotos)
    pagina.wait_for_timeout(1500)
    assert len(falso.fotos) <= antes + 1, "siguió pidiendo fotos fuera de la vista"
    # Al volver, retoma la misma sesión sin arrancar otra.
    pagina.evaluate("irA('en-vivo')")
    _esperar(pagina, lambda: len(falso.fotos) > antes + 1, que="vuelve a pedir fotos")
    assert len(falso.pedidos("POST", "start")) == 1
    assert pagina.errores == []


@pytest.mark.browser
def test_tomar_el_control_manejar_y_devolverlo(abrir_ui):
    falso = Falso()
    pagina = _abrir(abrir_ui, falso)
    _arrancar(pagina)
    pagina.wait_for_function("document.getElementById('ag-frame').src.startsWith('blob:')")
    assert pagina.is_hidden("#ag-devolver") and pagina.is_hidden("#ag-nav")
    # Fuera del modo humano un clic en la imagen no manda nada.
    pagina.click("#ag-frame")
    assert falso.pedidos("POST", f"{TOKEN}/event") == []
    pagina.click("#ag-tomar")
    pagina.wait_for_selector("#ag-devolver:not(.hidden)")
    assert falso.pedidos("POST", f"{TOKEN}/takeover")
    assert pagina.is_visible("#ag-nav") and pagina.is_hidden("#ag-tomar")
    caja = pagina.locator("#ag-frame").bounding_box()
    pagina.mouse.click(caja["x"] + caja["width"] / 2, caja["y"] + caja["height"] / 4)
    _esperar(pagina, lambda: falso.pedidos("POST", f"{TOKEN}/event"), que="el clic")
    (_, _, clic), = falso.pedidos("POST", f"{TOKEN}/event")
    assert clic["tipo"] == "click"
    assert abs(clic["x"] - 640) < 2 and abs(clic["y"] - 200) < 2, clic
    pagina.keyboard.type("hola")
    pagina.keyboard.press("Enter")
    _esperar(pagina, lambda: {"tipo": "tecla", "tecla": "Enter"}
             in [c for _, _, c in falso.pedidos("POST", f"{TOKEN}/event")], que="el teclado")
    eventos = [c for _, _, c in falso.pedidos("POST", f"{TOKEN}/event")]
    assert "".join(e.get("texto", "") for e in eventos if e["tipo"] == "texto") == "hola"
    assert {"tipo": "tecla", "tecla": "Enter"} in eventos
    pagina.fill("#ag-dir", "portal.example.com/otra")
    pagina.click("#ag-ir")
    _esperar(pagina, lambda: {"tipo": "navegar", "url": "https://portal.example.com/otra"}
             in [c for _, _, c in falso.pedidos("POST", f"{TOKEN}/event")], que="navegar")
    pagina.click("#ag-devolver")
    pagina.wait_for_selector("#ag-tomar:not(.hidden)")
    assert falso.pedidos("POST", f"{TOKEN}/resume")
    assert pagina.is_hidden("#ag-nav")
    assert pagina.errores == []


@pytest.mark.browser
def test_el_ok_se_pide_y_se_contesta(abrir_ui):
    falso = Falso()
    pagina = _abrir(abrir_ui, falso)
    _arrancar(pagina)
    falso.resumen = _resumen("esperando_ok", ok_pedido={"texto": "Pagar", "motivo": "No se deshace"})
    pagina.wait_for_selector("#ag-ok:not(.hidden)")
    assert "Pagar" in pagina.text_content("#ag-ok") and "No se deshace" in pagina.text_content("#ag-ok")
    pagina.click("#ag-ok-no")
    _esperar(pagina, lambda: falso.pedidos("POST", f"{TOKEN}/no"), que="el no")
    pagina.wait_for_selector("#ag-ok", state="hidden")
    falso.resumen = _resumen("esperando_ok", ok_pedido={"texto": "Enviar", "motivo": "Manda un formulario"})
    pagina.wait_for_selector("#ag-ok:not(.hidden)")
    pagina.click("#ag-ok-si")
    _esperar(pagina, lambda: falso.pedidos("POST", f"{TOKEN}/ok"), que="el sí")


@pytest.mark.browser
def test_el_registro_muestra_los_pasos_como_texto(abrir_ui):
    falso = Falso()
    pagina = _abrir(abrir_ui, falso)
    _arrancar(pagina)
    falso.resumen = _resumen("corriendo", log=[
        {"do": "goto", "url": "https://portal.example.com/", "ok": True, "origen": "receta"},
        {"do": "click", "sel": "<img src=x onerror=alert(1)>", "ok": False, "error": "no está",
         "origen": "receta"}])
    pagina.wait_for_function("document.querySelectorAll('#ag-log li').length === 2")
    assert pagina.locator("#ag-log img").count() == 0
    assert "<img src=x onerror=alert(1)>" in pagina.text_content("#ag-log li:nth-child(2)")
    assert "error" in pagina.get_attribute("#ag-log li:nth-child(2)", "class")


@pytest.mark.browser
def test_al_terminar_muestra_lo_que_dejo_y_guarda_la_receta(abrir_ui):
    sugerida = {"receta": [{"do": "fetch", "url": "https://portal.example.com/api/datos"}],
                "omitidos": [], "notas": ["Revisala antes de usarla."]}
    falso = Falso(sugerida=sugerida, capturas=[{"url": "https://portal.example.com/api/datos",
                                                 "json": {"total": 3}}])
    pagina = _abrir(abrir_ui, falso)
    pagina.fill("#ag-dominios", "portal.example.com")
    _arrancar(pagina, "https://portal.example.com/inicio")
    falso.resumen = _resumen("terminado", resumen="Bajé el comprobante.", capturas=1, archivos=[
        {"n": 0, "nombre": "comprobante.pdf", "tipo": "application/pdf", "bytes": 2048}])
    pagina.wait_for_selector("#ag-fin:not(.hidden)")
    assert "Bajé el comprobante." in pagina.text_content("#ag-fin")
    enlace = pagina.locator("#ag-archivos a")
    assert enlace.get_attribute("href") == f"/api/agent/{TOKEN}/files/0"
    assert "comprobante.pdf" in enlace.text_content()
    # Terminada, deja de pedir fotos.
    antes = len(falso.fotos)
    pagina.wait_for_timeout(1200)
    assert len(falso.fotos) <= antes + 1
    pagina.click("#ag-ver-capturas")
    pagina.wait_for_selector("#ag-capturas:not(.hidden)")
    assert '"total": 3' in pagina.text_content("#ag-capturas")
    pagina.click("#ag-sugerida")
    pagina.wait_for_selector("#ag-sugerida-caja:not(.hidden)")
    assert "api/datos" in pagina.text_content("#ag-sugerida-json")
    pagina.fill("#ag-sugerida-nombre", "Datos del portal")
    pagina.click("#ag-guardar-receta")
    pagina.wait_for_selector("#ag-sugerida-aviso:not(.hidden)")
    (_, _, cuerpo), = falso.pedidos("POST", "recetas/")
    assert cuerpo == {"nombre": "Datos del portal", "url": "https://portal.example.com/inicio",
                      "dominios": ["portal.example.com"], "pasos": sugerida["receta"]}
    assert pagina.text_content("#ag-sugerida-aviso") == pagina.evaluate(
        "T('ag.guardada', { nombre: 'Datos del portal' })")
    # «Nueva sesión» cierra la terminada y vuelve al formulario.
    pagina.click("#ag-nueva")
    pagina.wait_for_selector("#ag-form-caja:not(.hidden)")
    assert falso.pedidos("DELETE", TOKEN)
    assert pagina.errores == []


@pytest.mark.browser
def test_una_sesion_sin_receta_sugerida_lo_dice(abrir_ui):
    falso = Falso()
    pagina = _abrir(abrir_ui, falso)
    _arrancar(pagina)
    falso.resumen = _resumen("error", error="El portal no contestó.")
    pagina.wait_for_selector("#ag-fin:not(.hidden)")
    assert "El portal no contestó." in pagina.text_content("#ag-fin")
    assert pagina.is_hidden("#ag-ver-capturas")
    pagina.click("#ag-sugerida")
    pagina.wait_for_selector("#ag-sugerida-aviso:not(.hidden)")
    assert pagina.text_content("#ag-sugerida-aviso") == pagina.evaluate("T('ag.sugerida.vacia')")
    assert pagina.is_hidden("#ag-sugerida-caja")


@pytest.mark.browser
def test_cerrar_pide_confirmacion_y_vuelve_al_formulario(abrir_ui):
    falso = Falso()
    pagina = _abrir(abrir_ui, falso)
    _arrancar(pagina)
    pagina.click("#ag-cerrar")
    pagina.click("#warn-ok")
    pagina.wait_for_selector("#ag-form-caja:not(.hidden)")
    assert falso.pedidos("DELETE", TOKEN)
    assert pagina.is_hidden("#ag-vivo")


@pytest.mark.browser
def test_al_recargar_retoma_la_sesion_viva(abrir_ui):
    falso = Falso(sesiones=[{"token": TOKEN, "estado": "humano", "url": "https://portal.example.com/",
                             "ia": False, "hace_s": 30}],
                  resumen=_resumen("humano", motivo_humano="el portal pide un captcha"))
    pagina = _abrir(abrir_ui, falso)
    pagina.wait_for_selector("#ag-vivo:not(.hidden)")
    assert falso.pedidos("POST", "start") == []
    pagina.wait_for_selector("#ag-devolver:not(.hidden)")
    assert "el portal pide un captcha" in pagina.text_content("#ag-vivo")
    _esperar(pagina, lambda: falso.fotos, que="pide la imagen de la sesión retomada")


@pytest.mark.browser
def test_la_sugerida_de_una_sesion_retomada_guarda_con_que_arranco(abrir_ui):
    """Después de recargar, la receta se guarda con la dirección y los dominios del arranque,
    no con la página en la que quedó el navegador."""
    sugerida = {"receta": [{"do": "goto", "url": "https://portal.example.com/datos"}],
                "omitidos": [], "notas": []}
    falso = Falso(sugerida=sugerida,
                  sesiones=[{"token": TOKEN, "estado": "terminado", "url": "https://portal.example.com/paso/9",
                             "ia": False, "hace_s": 5, "inicio": "https://portal.example.com/entrar",
                             "dominios": ["portal.example.com"]}],
                  resumen=_resumen("terminado"))
    falso.sesiones[0]["estado"] = "corriendo"
    pagina = abrir_ui("#/en-vivo", antes=falso)       # retoma y enseguida ve que terminó
    pagina.wait_for_selector("#ag-fin:not(.hidden)")
    pagina.click("#ag-sugerida")
    pagina.wait_for_selector("#ag-sugerida-caja:not(.hidden)")
    pagina.fill("#ag-sugerida-nombre", "Retomada")
    pagina.click("#ag-guardar-receta")
    pagina.wait_for_selector("#ag-sugerida-aviso:not(.hidden)")
    (_, _, cuerpo), = falso.pedidos("POST", "recetas/")
    assert cuerpo["url"] == "https://portal.example.com/entrar"
    assert cuerpo["dominios"] == ["portal.example.com"]


@pytest.mark.browser
def test_apagado_muestra_el_cartel_y_no_el_formulario(abrir_ui):
    falso = Falso(encendido=False)
    pagina = _abrir(abrir_ui, falso)
    pagina.wait_for_selector("#ag-apagado:not(.hidden)")
    assert pagina.is_hidden("#ag-form")
    assert pagina.text_content("#ag-apagado") == pagina.evaluate("T('ag.apagado')")


@pytest.mark.browser
def test_elegir_una_receta_de_la_biblioteca_la_carga(abrir_ui):
    receta = {"id": "a" * 32, "nombre": "Comprobantes", "sitio": "portal.example.com",
              "url": "https://portal.example.com/entrar", "dominios": ["portal.example.com"],
              "pasos": [{"do": "type", "sel": "#c", "text": "{{secret:clave}}"}],
              "creada_en": 1, "cambiada_en": 2}
    falso = Falso(recetas=[receta])
    pagina = _abrir(abrir_ui, falso)
    pagina.wait_for_selector("#ag-receta-sel option[value='" + "a" * 32 + "']", state="attached")
    pagina.select_option("#ag-receta-sel", "a" * 32)
    pagina.wait_for_function("document.getElementById('ag-url').value.endsWith('/entrar')")
    assert pagina.input_value("#ag-dominios") == "portal.example.com"
    assert json.loads(pagina.input_value("#ag-receta")) == receta["pasos"]
    assert pagina.input_value(".ag-sec-fila .ag-sec-nombre") == "clave"


@pytest.mark.browser
def test_las_sesiones_guardadas_se_ofrecen_para_elegir(abrir_ui):
    falso = Falso(guardadas=[{"nombre": "mi-portal", "sitio": "portal.example.com",
                              "actualizada": 1, "vence": None}])
    pagina = _abrir(abrir_ui, falso)
    pagina.wait_for_selector("#ag-sesiones-lista option[value='mi-portal']", state="attached")
    assert pagina.get_attribute("#ag-sesion", "list") == "ag-sesiones-lista"


@pytest.mark.browser
def test_humano_no_ve_el_grupo_del_agente(abrir_ui):
    pagina = abrir_ui("#/en-vivo", rol="humano")
    assert pagina.evaluate("vistaActual()") == "una-pagina"
    assert pagina.is_hidden(".nav-it[data-vista='en-vivo']")
    assert pagina.is_hidden(".nav-g[data-i18n='nav.g.agente']")


@pytest.mark.browser
def test_volver_a_pedir_una_sesion_del_historial_abre_en_vivo(abrir_ui):
    falso = Falso()
    pagina = _abrir(abrir_ui, falso)
    pagina.evaluate("irA('una-pagina')")
    pagina.evaluate("window.agenteCargar({ url: 'https://portal.example.com/de-nuevo' })")
    assert pagina.evaluate("vistaActual()") == "en-vivo"
    assert pagina.input_value("#ag-url") == "https://portal.example.com/de-nuevo"


@pytest.mark.browser
def test_al_cerrar_sesion_no_queda_nada_de_quien_la_usaba(abrir_ui):
    """En una compu compartida, el que entra después no ve el formulario ni lo que bajó el otro."""
    falso = Falso(capturas=[{"url": "https://portal.example.com/api", "json": {"cuit": "20111111112"}}])
    pagina = _abrir(abrir_ui, falso)
    pagina.fill("#ag-dominios", "portal.example.com")
    pagina.fill("#ag-variables", "cuit=20111111112")
    pagina.fill("#ag-objetivo", "Bajar los comprobantes")
    _arrancar(pagina, "https://portal.example.com/inicio")
    falso.resumen = _resumen("terminado", resumen="Listo: 3 comprobantes.", capturas=1, archivos=[
        {"n": 0, "nombre": "comprobantes.csv", "tipo": "text/csv", "bytes": 10}])
    pagina.wait_for_selector("#ag-fin:not(.hidden)")
    pagina.click("#ag-ver-capturas")
    pagina.wait_for_selector("#ag-capturas:not(.hidden)")
    pagina.evaluate("window.agenteOlvidar()")
    for campo in ("#ag-url", "#ag-dominios", "#ag-variables", "#ag-objetivo", "#ag-receta", "#ag-sesion"):
        assert pagina.input_value(campo) == "", campo
    for caja in ("#ag-resumen", "#ag-archivos", "#ag-capturas", "#ag-sugerida-json"):
        assert pagina.text_content(caja) == "", caja
    assert "20111111112" not in pagina.inner_html("#ag-fin")
    assert pagina.get_attribute("#ag-frame", "src") is None


@pytest.mark.browser
def test_si_vence_el_login_deja_de_pedir(abrir_ui):
    falso = Falso()
    pagina = _abrir(abrir_ui, falso)
    _arrancar(pagina)
    _esperar(pagina, lambda: falso.fotos, que="pide la primera foto")
    falso.vencido = True
    pagina.wait_for_timeout(1500)
    antes = len(falso.fotos), len(falso.pedidos("GET", TOKEN))
    pagina.wait_for_timeout(2500)
    assert (len(falso.fotos), len(falso.pedidos("GET", TOKEN))) == antes


@pytest.mark.browser
def test_un_secreto_a_medio_escribir_no_deja_filas(abrir_ui):
    falso = Falso()
    pagina = _abrir(abrir_ui, falso)
    for nombre in ("c", "cl", "clave", "clave_portal"):
        pagina.fill("#ag-receta", json.dumps([{"do": "type", "sel": "#c", "text": "{{secret:" + nombre + "}}"}]))
    nombres = pagina.eval_on_selector_all(".ag-sec-nombre", "es => es.map(e => e.value)")
    assert nombres == ["clave_portal"]
    # Una que la persona ya llenó no se pierde aunque la receta deje de nombrarla.
    pagina.fill(".ag-sec-valor", "algo")
    pagina.fill("#ag-receta", "[]")
    assert pagina.eval_on_selector_all(".ag-sec-nombre", "es => es.map(e => e.value)") == ["clave_portal"]


@pytest.mark.browser
def test_correr_una_receta_con_la_anterior_terminada_vuelve_al_formulario(abrir_ui):
    falso = Falso()
    pagina = _abrir(abrir_ui, falso)
    _arrancar(pagina)
    falso.resumen = _resumen("terminado")
    pagina.wait_for_selector("#ag-fin:not(.hidden)")
    pagina.evaluate("irA('recetas')")
    pagina.evaluate("window.agenteCargar({ url: 'https://portal.example.com/otra', pasos: [] })")
    pagina.wait_for_selector("#ag-form-caja:not(.hidden)")
    assert pagina.input_value("#ag-url") == "https://portal.example.com/otra"
    assert falso.pedidos("DELETE", TOKEN)


@pytest.mark.browser
def test_correr_una_receta_con_otra_sesion_viva_lo_avisa(abrir_ui):
    falso = Falso()
    pagina = _abrir(abrir_ui, falso)
    _arrancar(pagina)
    pagina.evaluate("irA('recetas')")
    pagina.evaluate("window.agenteCargar({ url: 'https://portal.example.com/otra', pasos: [] })")
    pagina.wait_for_selector("#ag-aviso:not(.hidden)")
    assert pagina.text_content("#ag-aviso") == pagina.evaluate("T('ag.ocupada')")
    assert pagina.is_visible("#ag-vivo")
    assert falso.pedidos("DELETE", TOKEN) == []
    assert pagina.input_value("#ag-url") == "https://portal.example.com/otra"
