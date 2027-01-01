"""La pantalla «Lote»: pegar muchas direcciones, lanzarlas juntas, ver el avance y bajar todo.

Las pruebas en Chromium atajan `/api/lotes` con un servidor de mentira (`Falso`). Las rutas
de verdad se prueban en `test_lotes_api.py`.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

import pytest

from tests.conftest import ME_HUMANO

UI = Path(__file__).resolve().parent.parent / "app" / "ui"
JS = UI / "static" / "js"
IDIOMAS = ["es", "en", "fr", "pt", "it", "zh", "ja"]
T0 = 1_796_400_000


# --------------------------------------------------------------------------- lo que se sirve
@pytest.fixture(scope="module")
def html():
    return (UI / "index.html").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def lote_js():
    return (JS / "lote.js").read_text(encoding="utf-8")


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


def test_el_item_del_menu_va_entre_video_e_historial(html):
    nav = html[html.index('<nav id="nav"'):html.index("</nav>")]
    assert nav.index('data-vista="video-y-audio"') < nav.index('data-vista="lote"') \
        < nav.index('data-vista="historial"')
    assert re.search(r'<a class="nav-it hidden" href="#/lote" data-vista="lote">', nav), \
        "arranca oculto: lo muestra /api/me"


def test_es_una_cara_mas_del_formulario(html):
    seccion = re.search(r'<section class="vista" data-vistas="([\w -]+)">\s*<div class="panel">\s*'
                        r'<form id="job-form">', html).group(1)
    assert "lote" in seccion.split()
    form = html[html.index('<form id="job-form"'):html.index("</form>")]
    bloque = re.search(r'<div class="vista-bloque[^"]*" data-solo-vista="lote">(.*?)\n      </div><!-- /lote -->',
                       form, re.S).group(1)
    for pieza in ('<textarea id="lote-urls"', 'id="lote-subir"', 'id="lote-revisar"',
                  'id="lote-revision"', 'id="lote-limpiar"', 'id="lote-descartadas"', 'id="lote-aviso"'):
        assert pieza in bloque, pieza
    archivo = re.search(r'<input type="file"[^>]*id="lote-archivo"[^>]*>', bloque).group(0)
    assert ".txt" in archivo and ".csv" in archivo
    # La dirección única no se muestra en un lote.
    assert re.search(r'<div data-oculto-en="lote">\s*<label class="field-label" for="url"', form)


def test_el_lote_tiene_su_boton_y_no_usa_el_de_un_trabajo(html):
    acciones = re.search(r'<div class="actions" data-solo-vista="lote">(.*?)\n      </div>', html, re.S).group(1)
    propio = re.search(r'<button[^>]*id="lote-lanzar"[^>]*>', acciones).group(0)
    assert 'type="button"' in propio
    # El de un trabajo suelto va al lado de la dirección, que en un lote no se muestra.
    direccion = re.search(r'<div data-oculto-en="lote">(.*?)\n      </div>', html, re.S).group(1)
    assert 'id="url-buscar"' in direccion


def test_el_avance_y_mis_lotes_van_fuera_del_formulario(html):
    desde = html.index("</form>")
    zona = html[desde:html.index("</section>", desde)]
    assert re.search(r'<div[^>]*data-solo-vista="lote"', zona)
    for pieza in ('id="lote-actual"', 'id="lote-progreso"', 'role="progressbar"', 'id="lote-cuenta"',
                  'id="lote-zip"', 'id="lote-csv"', 'id="lote-borrar"', 'id="lote-filas"',
                  'id="lote-mios"', 'id="lote-lista"', 'id="lote-vacio"'):
        assert pieza in zona, pieza
    # El resultado de un trabajo suelto no se mezcla con el lote.
    assert re.search(r'<div data-oculto-en="lote">\s*<div class="result hidden" id="result-wrap">', zona)


def test_las_tablas_son_la_comun(lote_js):
    for tabla in ('id: "lote-filas"', 'id: "lote-lista"', 'id: "lote-descartadas"'):
        assert tabla in lote_js, tabla
    assert lote_js.count("montarTabla(") == 3
    assert "<table" not in lote_js, "nada de tablas armadas a mano"


def test_los_textos_estan_en_los_siete_idiomas(html, scripts, textos):
    usadas = set(re.findall(r'data-i18n(?:-ph|-aria|-title|-html)?="(lote\.[\w.]+)"', html))
    usadas |= set(re.findall(r'"(lote\.[\w.]*\w)"', scripts))
    usadas |= {"lote.motivo.invalida", "lote.motivo.repetida",          # se arman con el dato
               "lote.estado.corriendo", "lote.estado.terminado"}
    assert len(usadas) >= 30
    propias_es = {k for k in textos["es"] if k.startswith("lote.")}
    assert usadas <= propias_es, sorted(usadas - propias_es)
    assert propias_es <= usadas, f"textos que nadie usa: {sorted(propias_es - usadas)}"
    for idioma in IDIOMAS:
        propias = {k for k in textos[idioma] if k.startswith("lote.")}
        assert propias == propias_es, f"{idioma}: {sorted(propias ^ propias_es)}"
        assert all(textos[idioma][k].strip() for k in propias), idioma
    for clave in sorted(propias_es):
        distintos = {textos[i][clave] for i in IDIOMAS}
        assert len(distintos) >= 5, f"{clave}: hay idiomas sin traducir"


@pytest.mark.parametrize("clave,marcas", [
    ("lote.tope", ["{tope}"]),
    ("lote.revision.quedan", ["{n}"]),
    ("lote.revision.descartadas", ["{n}", "{invalidas}", "{repetidas}"]),
    ("lote.revision.sobran", ["{tope}", "{sobran}"]),
    ("lote.lanzado", ["{n}"]),
    ("lote.lanzado.descartadas", ["{n}"]),
    ("lote.titulo", ["{cuando}"]),
    ("lote.cuenta", ["{hechos}", "{total}"]),
    ("lote.detalle", ["{ok}", "{errores}", "{faltan}"]),
    ("lote.conErrores", ["{n}"]),
    ("lote.borrar.cuerpo", ["{n}"]),
])
def test_los_textos_con_hueco_lo_conservan(textos, clave, marcas):
    for idioma in IDIOMAS:
        for marca in marcas:
            assert marca in textos[idioma][clave], f"{idioma}: {clave} sin {marca}"


def test_el_menu_y_el_boton_tienen_su_texto(textos):
    for idioma in IDIOMAS:
        for clave in ("nav.v.lote", "vista.lote.sub", "enviar.lote", "tabla.col.tier",
                      "tabla.col.motivo", "tabla.col.direcciones", "tabla.col.avance"):
            assert textos[idioma].get(clave, "").strip(), f"{idioma}: {clave}"


# --------------------------------------------------------------------------- el servidor de mentira
def _lid(n: int) -> str:
    return f"lote{n:04d}" + "b" * 24


def _jid(n: int, i: int) -> str:
    return f"t{n:02d}x{i:03d}" + "c" * 25


def _lote(n: int = 1, estados=("ok", "corriendo", "espera"), **extra) -> dict:
    filas = [{"job_id": _jid(n, i), "url": f"https://ejemplo.com/nota-{i}", "estado": e,
              "tier": 1 if e == "ok" else None, "bytes": 1500 * i if e == "ok" else 0,
              "error": "HTTP 404" if e == "error" else None, "registros": 0}
             for i, e in enumerate(estados, 1)]
    hechos = sum(e in ("ok", "error") for e in estados)
    return {"id": _lid(n), "creado_en": T0 + n * 600, "total": len(filas), "hechos": hechos,
            "errores": list(estados).count("error"),
            "estado": "terminado" if hechos == len(filas) else "corriendo",
            "opciones": {"privacy_mode": "directo", "output_format": "markdown"},
            "registros": 0, "descartadas": [], "filas": filas, **extra}


def _resumen(lote: dict) -> dict:
    return {**{k: v for k, v in lote.items() if k != "filas"}, "descartadas": len(lote["descartadas"])}


def _sobre(job_id: str, texto: str = "# Lo que trajo el lote") -> dict:
    return {"job_id": job_id, "source_url": "https://ejemplo.com/nota-1", "status": "ok",
            "privacy_mode": "directo", "output_format": "markdown", "rol": "dios",
            "content_md": texto, "content_json": None, "tier_usado": 1,
            "anonimizado": False, "error": None, "meta": {}}


class Falso:
    """Lo que contesta `/api/lotes` en estas pruebas, y qué le pidieron.

    `pasos[lote_id]` es una lista de estados sucesivos: cada vez que la página pregunta por ese
    lote recibe el siguiente (y se queda en el último). Un paso `None` es «ese lote ya no
    está» y un número es una respuesta con ese estado (500, 401…)."""

    def __init__(self, lotes=(), *, tope=100, revision=None, rechazo=None, descartadas=(),
                 pasos=None, roto=False, cada_ms=120):
        self.lotes = {lote["id"]: lote for lote in lotes}
        self.tope, self.revision, self.rechazo = tope, revision, rechazo
        self.descartadas, self.roto, self.cada_ms = list(descartadas), roto, cada_ms
        self.pasos = {k: list(v) for k, v in (pasos or {}).items()}
        self.llamadas: list[tuple[str, str, object]] = []

    def __call__(self, pagina):
        pagina.add_init_script(f"window.LOTE_CADA_MS = {self.cada_ms};")
        pagina.route("**/api/lotes", self._raiz)
        pagina.route("**/api/lotes/**", self._resto)

    def pedidos(self, metodo: str, camino: str | None = None) -> list:
        return [c for m, r, c in self.llamadas if m == metodo and (camino is None or r == camino)]

    def _raiz(self, ruta):
        pedido = ruta.request
        if pedido.method == "POST":
            cuerpo = json.loads(pedido.post_data)
            self.llamadas.append(("POST", "", cuerpo))
            if self.rechazo:
                return ruta.fulfill(status=self.rechazo[0], json={"detail": self.rechazo[1]})
            lote = _lote(len(self.lotes) + 1, estados=["espera"] * len(cuerpo["urls"]))
            for fila, url in zip(lote["filas"], cuerpo["urls"], strict=True):
                fila["url"] = url
            self.lotes[lote["id"]] = lote
            return ruta.fulfill(status=202, json={"lote_id": lote["id"], "total": lote["total"],
                                                  "descartadas": self.descartadas})
        self.llamadas.append(("GET", "", None))
        if self.roto:
            return ruta.fulfill(status=500, json={"detail": "roto"})
        lista = sorted(self.lotes.values(), key=lambda lote: -lote["creado_en"])
        return ruta.fulfill(json={"lotes": [_resumen(lote) for lote in lista], "tope": self.tope})

    def _resto(self, ruta):
        pedido = ruta.request
        camino = pedido.url.split("/api/lotes/", 1)[1]
        if camino == "revisar":
            cuerpo = json.loads(pedido.post_data)
            self.llamadas.append(("POST", "revisar", cuerpo))
            return ruta.fulfill(json=self.revision or {
                "urls": cuerpo["urls"], "descartadas": [], "tope": self.tope,
                "sobran": max(0, len(cuerpo["urls"]) - self.tope)})
        self.llamadas.append((pedido.method, camino, None))
        lote_id, _, resto = camino.partition("/")
        if self.pasos.get(lote_id) and pedido.method == "GET" and not resto:
            paso = self.pasos[lote_id].pop(0)
            if isinstance(paso, int):
                return ruta.fulfill(status=paso, json={"detail": "no se pudo"})
            if paso is None:
                self.lotes.pop(lote_id, None)
            else:
                self.lotes[lote_id] = paso
        if lote_id not in self.lotes:
            return ruta.fulfill(status=404, json={"detail": "ese lote no es tuyo o ya no está"})
        if pedido.method == "DELETE":
            if self.roto:
                return ruta.fulfill(status=500, json={"detail": "roto"})
            del self.lotes[lote_id]
            return ruta.fulfill(json={"borrado": True})
        if resto.startswith("descarga"):
            if self.roto:
                return ruta.fulfill(status=500, json={"detail": "roto"})
            ext = "csv" if "formato=csv" in resto else "zip"
            return ruta.fulfill(
                body=b"origen,titulo\r\n" if ext == "csv" else b"PK-de-mentira",
                headers={"Content-Type": "text/csv" if ext == "csv" else "application/zip",
                         "Content-Disposition": f'attachment; filename="del-servidor.{ext}"'})
        return ruta.fulfill(json=self.lotes[lote_id])


def _abrir(abrir_ui, falso, **kw):
    p = abrir_ui("#/lote", antes=falso, **kw)
    p.wait_for_function("vistaActual() === 'lote'")
    p.wait_for_selector("#lote-lista .paginador, #lote-vacio:not(.hidden), #lote-mios-aviso:not(.hidden)")
    return p


def _celdas(p, tabla: str, columna: int) -> list[str]:
    return [t.strip() for t in
            p.locator(f"#{tabla} tbody tr td:nth-child({columna})").all_inner_texts()]


def _encabezados(p, tabla: str) -> list[str]:
    return [t.strip() for t in p.locator(f"#{tabla} thead th").all_text_contents()]


def _oculto(p, sel: str) -> bool:
    return p.evaluate("(s) => document.querySelector(s).classList.contains('hidden')", sel)


def _cuando(seg: int) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(seg))


def _pegar(p, *lineas: str):
    p.fill("#lote-urls", "\n".join(lineas))


def _lanzar(p, falso):
    antes = len(falso.pedidos("POST", ""))
    p.click("#lote-lanzar")
    p.wait_for_function("!document.getElementById('lote-lanzar').disabled")
    return falso.pedidos("POST", "")[antes:]


# --------------------------------------------------------------------------- el menú y la vista
@pytest.mark.browser
def test_quien_tiene_lotes_lo_ve_en_el_menu(abrir_ui):
    p = abrir_ui(antes=Falso())
    item = p.locator('#nav [data-vista="lote"]')
    assert item.is_visible() and item.inner_text().strip() == "Lote"
    item.click()
    p.wait_for_function("vistaActual() === 'lote'")
    assert p.evaluate("location.hash") == "#/lote"
    assert p.locator("#vista-tit").inner_text() == "Lote"
    assert p.locator("#vista-sub").inner_text().strip()
    assert p.errores == []


@pytest.mark.browser
def test_quien_no_tiene_lotes_no_lo_ve_ni_entra_por_la_ruta(abrir_ui):
    p = abrir_ui("#/lote", rol="humano", antes=Falso())
    assert not p.locator('#nav [data-vista="lote"]').is_visible()
    assert p.evaluate("vistaActual()") == "una-pagina"
    assert p.errores == []


@pytest.mark.browser
def test_un_rol_con_lotes_lo_ve_con_su_tope(abrir_ui):
    p = _abrir(abrir_ui, Falso(), me={**ME_HUMANO, "lotes": 20})
    assert p.locator('#nav [data-vista="lote"]').is_visible()
    assert p.locator("#lote-tope").inner_text() == "Hasta 20 direcciones por lote."


@pytest.mark.browser
def test_la_vista_cambia_la_direccion_por_la_lista(abrir_ui):
    p = _abrir(abrir_ui, Falso())
    assert p.locator("#lote-urls").is_visible() and not p.locator("#url").is_visible()
    assert p.locator("#lote-lanzar").is_visible() and not p.locator("#url-buscar").is_visible()
    assert p.locator("#lote-lanzar").inner_text().strip() == "Lanzar lote"
    assert p.locator("#privacy_mode").is_visible() and p.locator("#output_format").is_visible()
    assert p.locator("#adv-toggle").is_visible()
    assert p.locator("#lote-mios").is_visible()

    p.click('#nav [data-vista="una-pagina"]')
    p.wait_for_function("vistaActual() === 'una-pagina'")
    assert p.locator("#url").is_visible() and p.locator("#url").is_enabled()
    assert p.locator("#url-buscar").is_visible()
    for sel in ("#lote-urls", "#lote-lanzar", "#lote-mios"):
        assert not p.locator(sel).is_visible(), sel
    assert p.errores == []


# --------------------------------------------------------------------------- lanzar
@pytest.mark.browser
def test_lanzar_manda_la_lista_con_las_opciones(abrir_ui):
    falso = Falso()
    p = _abrir(abrir_ui, falso)
    _pegar(p, "https://a.com/1", "", "   https://b.com/2  ", "c.com/3")
    p.select_option("#output_format", "llms_txt")
    (cuerpo,) = _lanzar(p, falso)
    assert cuerpo == {"urls": ["https://a.com/1", "https://b.com/2", "c.com/3"],
                      "privacy_mode": "directo", "output_format": "llms_txt"}
    assert p.trabajos == [], "un lote no pasa por /api/jobs"

    p.wait_for_selector("#lote-filas .paginador")
    assert p.locator("#lote-actual").is_visible()
    assert p.locator("#lote-cuenta").inner_text() == "0 de 3"
    assert _celdas(p, "lote-filas", 1) == ["https://a.com/1", "https://b.com/2", "c.com/3"]
    assert p.input_value("#lote-urls") == ""
    assert p.locator("#lote-aviso").inner_text() == "Lote lanzado: 3 direcciones."
    p.wait_for_function("document.querySelectorAll('#lote-lista tbody tr').length === 1")
    assert not p.locator("#lote-vacio").is_visible()
    assert p.errores == []


@pytest.mark.browser
def test_lanzar_lleva_las_opciones_avanzadas_y_no_las_de_otra_vista(abrir_ui):
    falso = Falso()
    p = abrir_ui("#/rastrear", antes=falso)
    p.select_option("#spider", "2")
    p.evaluate("form.paginate.checked = true")
    p.evaluate("irA('lote')")
    p.evaluate("""() => { form.tier.value = '2'; form.capture_api.checked = true;
                          form.session.value = 'mi-sesion'; }""")
    _pegar(p, "https://a.com/1")
    (cuerpo,) = _lanzar(p, falso)
    assert cuerpo == {"urls": ["https://a.com/1"], "privacy_mode": "directo",
                      "output_format": "markdown", "tier_hint": 2, "capture_api": True,
                      "session": "mi-sesion"}


@pytest.mark.browser
def test_lanzar_avisa_cuantas_se_descartaron(abrir_ui):
    falso = Falso(descartadas=[{"url": "hola", "motivo": "invalida"}])
    p = _abrir(abrir_ui, falso)
    _pegar(p, "https://a.com/1", "hola")
    _lanzar(p, falso)
    assert p.locator("#lote-aviso").inner_text() == \
        "Lote lanzado: 2 direcciones. Se descartaron 1."


@pytest.mark.browser
def test_lanzar_sin_direcciones_avisa_y_no_manda(abrir_ui):
    falso = Falso()
    p = _abrir(abrir_ui, falso)
    _pegar(p, "   ", "")
    p.click("#lote-lanzar")
    p.wait_for_selector("#lote-aviso:not(.hidden)")
    assert p.locator("#lote-aviso").inner_text() == "Pegá al menos una dirección."
    assert falso.pedidos("POST") == []
    assert _oculto(p, "#lote-actual")


@pytest.mark.browser
def test_si_el_servidor_rechaza_el_lote_se_muestra_por_que(abrir_ui):
    motivo = "Tu rol 'angel' admite hasta 100 direcciones por lote (quedaron 120)."
    falso = Falso(rechazo=(403, motivo))
    p = _abrir(abrir_ui, falso)
    _pegar(p, "https://a.com/1", "https://b.com/2")
    _lanzar(p, falso)
    assert p.locator("#lote-aviso").inner_text() == motivo
    assert p.input_value("#lote-urls") == "https://a.com/1\nhttps://b.com/2", "la lista no se pierde"
    assert _oculto(p, "#lote-actual")
    assert p.errores == [] or all("403" in e for e in p.errores)


@pytest.mark.browser
def test_enviar_el_formulario_en_la_vista_lote_lanza_el_lote(abrir_ui):
    """Un Enter en un campo de las opciones envía el formulario: no tiene que salir un trabajo
    suelto, ni trabarse con el campo de dirección que no se ve."""
    falso = Falso()
    p = _abrir(abrir_ui, falso)
    p.evaluate("form.url.value = 'no es una dirección'")
    _pegar(p, "https://a.com/1")
    p.evaluate("form.requestSubmit()")
    p.wait_for_selector("#lote-filas .paginador")
    assert len(falso.pedidos("POST", "")) == 1 and p.trabajos == []


# --------------------------------------------------------------------------- revisar
@pytest.mark.browser
def test_revisar_dice_que_queda_y_que_se_descarta(abrir_ui):
    a, b = "https://a.com/1", "https://b.com/2"
    falso = Falso(revision={"urls": [a, b], "tope": 100, "sobran": 0, "descartadas": [
        {"url": "hola", "motivo": "invalida"}, {"url": a, "motivo": "repetida"}]})
    p = _abrir(abrir_ui, falso)
    _pegar(p, a, "hola", b, "", a)
    p.click("#lote-revisar")
    p.wait_for_selector("#lote-revision:not(.hidden)")
    assert falso.pedidos("POST", "revisar") == [{"urls": [a, "hola", b, a]}]
    assert p.locator("#lote-revision").inner_text() == \
        "Direcciones para lanzar: 2. Descartadas: 2 (1 mal escritas, 1 repetidas)."
    assert _encabezados(p, "lote-descartadas") == ["Dirección", "Motivo"]
    assert _celdas(p, "lote-descartadas", 1) == ["hola", a]
    assert _celdas(p, "lote-descartadas", 2) == ["mal escrita", "repetida"]
    assert p.locator("#lote-descartadas .paginador").is_visible()
    assert falso.pedidos("POST", "") == [], "revisar no lanza nada"

    p.click("#lote-limpiar")
    assert p.input_value("#lote-urls") == f"{a}\n{b}"
    assert p.locator("#lote-revision").inner_text() == "Direcciones para lanzar: 2."
    assert _oculto(p, "#lote-descartadas") and _oculto(p, "#lote-limpiar")
    assert p.errores == []


@pytest.mark.browser
def test_revisar_avisa_cuando_sobran(abrir_ui):
    urls = [f"https://a.com/{i}" for i in range(120)]
    falso = Falso(revision={"urls": urls, "descartadas": [], "tope": 100, "sobran": 20})
    p = _abrir(abrir_ui, falso)
    _pegar(p, *urls)
    p.click("#lote-revisar")
    p.wait_for_selector("#lote-revision:not(.hidden)")
    assert p.locator("#lote-revision").inner_text() == \
        "Direcciones para lanzar: 120. Tu tope es de 100 por lote: sobran 20."
    assert _oculto(p, "#lote-limpiar") and _oculto(p, "#lote-descartadas")


@pytest.mark.browser
def test_al_tocar_la_lista_la_revision_vieja_se_va(abrir_ui):
    falso = Falso()
    p = _abrir(abrir_ui, falso)
    _pegar(p, "https://a.com/1")
    p.click("#lote-revisar")
    p.wait_for_selector("#lote-revision:not(.hidden)")
    p.locator("#lote-urls").press_sequentially("x")
    assert _oculto(p, "#lote-revision")


@pytest.mark.browser
def test_una_revision_que_llega_tarde_no_pisa_lo_que_se_escribio_despues(abrir_ui):
    falso = Falso()
    p = _abrir(abrir_ui, falso)
    # «Revisar» tarda en salir: mientras tanto la persona sigue escribiendo.
    p.evaluate("""() => {
        const pedir = window.fetch;
        window.fetch = (ruta, opciones) => String(ruta).includes("/api/lotes/revisar")
            ? new Promise((listo) => setTimeout(() => listo(pedir(ruta, opciones)), 350))
            : pedir(ruta, opciones);
    }""")
    _pegar(p, "https://a.com/1")
    p.click("#lote-revisar")
    p.locator("#lote-urls").press_sequentially("x")
    p.wait_for_timeout(800)
    assert falso.pedidos("POST", "revisar") == [{"urls": ["https://a.com/1"]}]
    assert _oculto(p, "#lote-revision"), "la respuesta era de una lista que ya cambió"
    assert p.errores == []


@pytest.mark.browser
def test_revisar_sin_direcciones_avisa(abrir_ui):
    falso = Falso()
    p = _abrir(abrir_ui, falso)
    p.click("#lote-revisar")
    p.wait_for_selector("#lote-aviso:not(.hidden)")
    assert p.locator("#lote-aviso").inner_text() == "Pegá al menos una dirección."
    assert falso.pedidos("POST") == []


# --------------------------------------------------------------------------- subir un archivo
def _subir(p, nombre: str, contenido: bytes):
    p.set_input_files("#lote-archivo", files=[{"name": nombre, "mimeType": "text/plain",
                                              "buffer": contenido}])


@pytest.mark.browser
def test_subir_un_txt_carga_sus_lineas(abrir_ui):
    p = _abrir(abrir_ui, Falso())
    _subir(p, "lista.txt", b"https://a.com/1,con-coma\r\n\r\nhttps://b.com/2\n")
    p.wait_for_function("document.getElementById('lote-urls').value !== ''")
    assert p.input_value("#lote-urls") == "https://a.com/1,con-coma\nhttps://b.com/2"
    # Otro archivo se suma a lo que ya había.
    _subir(p, "mas.txt", b"https://c.com/3")
    p.wait_for_function("document.getElementById('lote-urls').value.includes('c.com')")
    assert p.input_value("#lote-urls") == "https://a.com/1,con-coma\nhttps://b.com/2\nhttps://c.com/3"
    assert p.errores == []


@pytest.mark.browser
def test_de_un_csv_se_toma_la_primera_columna(abrir_ui):
    p = _abrir(abrir_ui, Falso())
    _subir(p, "lista.CSV", '﻿url,nombre\r\n"https://a.com/x,y",uno\r\nhttps://b.com/2;dos\r\n'
                           'https://c.com/3\tres\r\n"https://d.com/""q""",x\r\n'.encode())
    p.wait_for_function("document.getElementById('lote-urls').value !== ''")
    assert p.input_value("#lote-urls") == \
        'url\nhttps://a.com/x,y\nhttps://b.com/2\nhttps://c.com/3\nhttps://d.com/"q"'


@pytest.mark.browser
def test_un_archivo_enorme_no_se_carga(abrir_ui):
    p = _abrir(abrir_ui, Falso())
    _subir(p, "enorme.txt", b"https://a.com/1\n" * 80_000)        # más de 1 MB
    p.wait_for_selector("#lote-aviso:not(.hidden)")
    assert "1 MB" in p.locator("#lote-aviso").inner_text()
    assert p.input_value("#lote-urls") == ""


# --------------------------------------------------------------------------- el avance
@pytest.mark.browser
def test_al_entrar_se_abre_el_lote_que_esta_corriendo_y_avanza_solo(abrir_ui):
    falso = Falso([_lote(1, ("ok", "ok", "ok")), _lote(2, ("espera",) * 3)], pasos={_lid(2): [
        _lote(2, ("espera", "espera", "espera")),
        _lote(2, ("ok", "corriendo", "espera")),
        _lote(2, ("ok", "error", "ok")),
    ]})
    p = _abrir(abrir_ui, falso)
    p.wait_for_function("document.getElementById('lote-cuenta').textContent === '3 de 3'")
    assert p.locator("#lote-tit").inner_text() == f"Lote del {_cuando(T0 + 1200)}"
    assert p.locator("#lote-estado").inner_text() == "terminado"
    assert p.locator("#lote-progreso").get_attribute("aria-valuenow") == "100"
    assert p.locator("#lote-detalle").inner_text() == "2 listas · 1 con error · 0 por hacer"
    # La fila de «Mis lotes» acompaña sin volver a pedir la lista.
    assert _celdas(p, "lote-lista", 3)[0] == "3 de 3"
    # Terminado, no se pregunta más.
    hasta = len(falso.pedidos("GET", _lid(2)))
    p.wait_for_timeout(500)
    assert len(falso.pedidos("GET", _lid(2))) == hasta
    assert p.errores == []


@pytest.mark.browser
def test_sin_lotes_corriendo_no_se_abre_ninguno_hasta_elegirlo(abrir_ui):
    falso = Falso([_lote(1, ("ok", "error")), _lote(2, ("ok", "ok", "ok"))])
    p = _abrir(abrir_ui, falso)
    assert _oculto(p, "#lote-actual")
    assert _encabezados(p, "lote-lista") == ["Cuándo", "Direcciones", "Avance", "Estado", "Acciones"]
    assert _celdas(p, "lote-lista", 1) == [_cuando(T0 + 1200), _cuando(T0 + 600)]
    assert _celdas(p, "lote-lista", 2) == ["3", "2"]
    assert _celdas(p, "lote-lista", 3) == ["3 de 3", "2 de 2"]
    assert _celdas(p, "lote-lista", 4) == ["terminado", "terminado · 1 con error"]

    p.locator('#lote-lista tbody tr >> nth=1').locator('[data-lote="abrir"]').click()
    p.wait_for_selector("#lote-filas .paginador")
    assert p.locator("#lote-tit").inner_text() == f"Lote del {_cuando(T0 + 600)}"
    assert p.locator("#lote-cuenta").inner_text() == "2 de 2"
    assert p.errores == []


@pytest.mark.browser
def test_la_tabla_del_lote_muestra_cada_direccion(abrir_ui):
    falso = Falso([_lote(1, ("ok", "error", "corriendo", "espera"))])
    p = _abrir(abrir_ui, falso)
    p.wait_for_selector("#lote-filas .paginador")
    assert _encabezados(p, "lote-filas") == ["Dirección", "Estado", "Tier", "Tamaño", "Acciones"]
    assert _celdas(p, "lote-filas", 1) == [f"https://ejemplo.com/nota-{i}" for i in range(1, 5)]
    assert _celdas(p, "lote-filas", 2) == ["listo", "error HTTP 404", "procesando", "en espera"]
    assert _celdas(p, "lote-filas", 3) == ["1", "—", "—", "—"]
    assert _celdas(p, "lote-filas", 4)[0] == "1,5 KB"
    # «Ver» sólo donde ya hay algo que ver.
    ver = p.locator('#lote-filas [data-lote-fila="ver"]')
    assert ver.count() == 2 and ver.first.get_attribute("aria-label") == "Ver el resultado"
    assert p.locator("#lote-progreso").get_attribute("aria-valuenow") == "50"
    assert p.locator("#lote-estado").inner_text() == "en curso"

    p.locator("#lote-filas .tabla-filtro").fill("404")
    assert _celdas(p, "lote-filas", 1) == ["https://ejemplo.com/nota-2"]
    p.locator("#lote-filas .tabla-filtro").fill("espera")
    assert _celdas(p, "lote-filas", 1) == ["https://ejemplo.com/nota-4"]


@pytest.mark.browser
def test_el_filtro_y_el_orden_no_se_pierden_cuando_llega_un_avance(abrir_ui):
    falso = Falso([_lote(1, ("espera",) * 3)], pasos={_lid(1): [
        _lote(1, ("espera",) * 3), _lote(1, ("espera",) * 3), _lote(1, ("ok", "ok", "espera")),
        _lote(1, ("ok", "ok", "ok"))]})
    p = _abrir(abrir_ui, falso)
    p.wait_for_selector("#lote-filas .paginador")
    p.locator("#lote-filas .tabla-filtro").fill("nota")
    p.locator("#lote-filas .tabla-orden >> nth=0").click()
    p.locator("#lote-filas .tabla-orden >> nth=0").click()          # descendente
    p.wait_for_function("document.getElementById('lote-cuenta').textContent === '3 de 3'")
    assert p.locator("#lote-filas .tabla-filtro").input_value() == "nota"
    assert _celdas(p, "lote-filas", 1) == [f"https://ejemplo.com/nota-{i}" for i in (3, 2, 1)]


@pytest.mark.browser
def test_al_salir_de_la_vista_se_deja_de_preguntar_y_al_volver_se_retoma(abrir_ui):
    falso = Falso([_lote(1, ("ok", "espera"))])
    p = _abrir(abrir_ui, falso)
    p.wait_for_timeout(450)
    assert len(falso.pedidos("GET", _lid(1))) >= 2, "mientras corre, se pregunta cada tanto"
    p.evaluate("irA('una-pagina')")
    p.wait_for_timeout(200)
    hasta = len(falso.pedidos("GET", _lid(1)))
    p.wait_for_timeout(450)
    assert len(falso.pedidos("GET", _lid(1))) == hasta
    p.evaluate("irA('lote')")
    p.wait_for_timeout(450)
    assert len(falso.pedidos("GET", _lid(1))) > hasta
    assert p.locator("#lote-actual").is_visible()


@pytest.mark.browser
def test_si_el_lote_ya_no_esta_se_avisa(abrir_ui):
    falso = Falso([_lote(1, ("ok", "espera"))], pasos={_lid(1): [_lote(1, ("ok", "espera")), None]})
    p = _abrir(abrir_ui, falso)
    p.wait_for_selector("#lote-mios-aviso:not(.hidden)")
    assert p.locator("#lote-mios-aviso").inner_text() == "Ese lote ya no está (se guardan 24 horas)."
    assert _oculto(p, "#lote-actual")
    p.wait_for_selector("#lote-vacio:not(.hidden)")


@pytest.mark.browser
def test_si_el_avance_no_se_puede_consultar_se_dice_y_se_sigue_intentando(abrir_ui):
    falso = Falso([_lote(1, ("ok", "espera"))], pasos={_lid(1): [
        _lote(1, ("ok", "espera")), 500, 500, _lote(1, ("ok", "ok"))]})
    p = _abrir(abrir_ui, falso)
    p.wait_for_selector("#lote-actual-aviso:not(.hidden)")
    assert p.locator("#lote-actual-aviso").inner_text() == \
        "No se pudo consultar el avance. Se sigue intentando."
    assert p.locator("#lote-actual").is_visible(), "lo que ya se veía sigue a la vista"
    p.wait_for_function("document.getElementById('lote-cuenta').textContent === '2 de 2'")
    assert _oculto(p, "#lote-actual-aviso"), "cuando vuelve a contestar, el aviso se va"


@pytest.mark.browser
def test_el_aviso_del_avance_no_se_lleva_otro_aviso(abrir_ui):
    """Si mientras tanto falló otra cosa (bajar el ZIP), ese aviso no se borra solo."""
    falso = Falso([_lote(1, ("ok", "espera"))], pasos={_lid(1): [
        _lote(1, ("ok", "espera")), 500, _lote(1, ("ok", "espera"))]}, cada_ms=700)
    p = _abrir(abrir_ui, falso)
    p.wait_for_selector("#lote-actual-aviso:not(.hidden)")
    falso.roto = True
    p.click("#lote-zip")
    no_bajo = "No se pudo bajar. Probá de nuevo en un momento."
    p.wait_for_function("(t) => document.getElementById('lote-actual-aviso').textContent === t", arg=no_bajo)
    for _ in range(100):            # hasta que el sondeo vuelva a contestar bien
        if len(falso.pedidos("GET", _lid(1))) >= 3:
            break
        p.wait_for_timeout(50)
    p.wait_for_timeout(200)
    assert len(falso.pedidos("GET", _lid(1))) >= 3
    assert p.locator("#lote-actual-aviso").inner_text() == no_bajo


@pytest.mark.browser
def test_si_el_servidor_no_contesta_se_pregunta_cada_vez_mas_espaciado(abrir_ui):
    falso = Falso([_lote(1, ("ok", "espera"))],
                  pasos={_lid(1): [_lote(1, ("ok", "espera"))] + [500] * 60})
    p = _abrir(abrir_ui, falso)
    p.wait_for_selector("#lote-actual-aviso:not(.hidden)")
    p.wait_for_timeout(1500)
    # Cada 120 ms serían más de doce; duplicando la espera (240, 480, 960…) son tres o cuatro.
    assert len(falso.pedidos("GET", _lid(1))) <= 6


@pytest.mark.browser
def test_cuando_el_servidor_vuelve_se_pregunta_otra_vez_al_ritmo_de_siempre(abrir_ui):
    falso = Falso([_lote(1, ("ok", "espera"))], pasos={_lid(1): [
        _lote(1, ("ok", "espera")), 500, 500, 500, _lote(1, ("ok", "espera"))]})
    p = _abrir(abrir_ui, falso)
    p.wait_for_selector("#lote-actual-aviso:not(.hidden)")
    p.wait_for_selector("#lote-actual-aviso", state="hidden")
    hasta = len(falso.pedidos("GET", _lid(1)))
    p.wait_for_timeout(900)
    # Otra vez cada 120 ms (siete u ocho); con la espera larga que había quedado sería una.
    assert len(falso.pedidos("GET", _lid(1))) - hasta >= 4


@pytest.mark.browser
def test_si_la_sesion_vencio_se_avisa_y_se_deja_de_preguntar(abrir_ui):
    falso = Falso([_lote(1, ("ok", "espera"))],
                  pasos={_lid(1): [_lote(1, ("ok", "espera"))] + [401] * 20})
    p = _abrir(abrir_ui, falso)
    p.wait_for_selector("#lote-actual-aviso:not(.hidden)")
    assert p.locator("#lote-actual-aviso").inner_text() == \
        "Se venció la sesión. Volvé a entrar para seguir el lote."
    hasta = len(falso.pedidos("GET", _lid(1)))
    p.wait_for_timeout(500)
    assert len(falso.pedidos("GET", _lid(1))) == hasta


@pytest.mark.browser
def test_una_direccion_que_se_corto_lo_dice_en_palabras(abrir_ui):
    lote = _lote(1, ("ok", "error", "espera"))
    lote["filas"][1]["error"] = "sin_respuesta"
    p = _abrir(abrir_ui, Falso([lote]))
    p.wait_for_selector("#lote-filas .paginador")
    assert _celdas(p, "lote-filas", 2)[1] == "error se cortó antes de terminar"


@pytest.mark.browser
def test_al_cerrar_la_sesion_no_queda_nada_del_lote_a_la_vista(abrir_ui):
    """Quien entre después en esa misma pestaña no ve lo de quien estuvo antes."""
    falso = Falso([_lote(1, ("ok", "espera"))], revision={
        "urls": ["https://privado.com/1"], "tope": 100, "sobran": 0,
        "descartadas": [{"url": "apunte-privado", "motivo": "invalida"}]})
    p = _abrir(abrir_ui, falso)
    p.wait_for_selector("#lote-filas .paginador")
    _pegar(p, "https://privado.com/1", "apunte-privado")
    p.click("#lote-revisar")
    p.wait_for_selector("#lote-descartadas .paginador")
    p.route("**/api/logout", lambda r: r.fulfill(json={"ok": True}))
    p.evaluate("document.getElementById('logoutBtn').click()")
    p.wait_for_function("document.getElementById('lote-actual').classList.contains('hidden')")
    assert p.input_value("#lote-urls") == ""
    assert _oculto(p, "#lote-revision") and _oculto(p, "#lote-descartadas")
    for caja in ("#lote-filas", "#lote-lista", "#lote-descartadas"):
        dentro = p.locator(caja).inner_html()
        assert "ejemplo.com" not in dentro and "privado" not in dentro, caja
    hasta = len(falso.pedidos("GET", _lid(1)))
    p.wait_for_timeout(450)
    assert len(falso.pedidos("GET", _lid(1))) == hasta, "no se sigue preguntando por el lote"
    assert p.errores == []


@pytest.mark.browser
def test_si_no_se_puede_cargar_la_lista_se_dice(abrir_ui):
    p = _abrir(abrir_ui, Falso(roto=True))
    assert p.locator("#lote-mios-aviso").inner_text() == \
        "No se pudo conectar. Probá de nuevo en un momento."


@pytest.mark.browser
def test_la_direccion_no_puede_meter_html(abrir_ui):
    mala = 'https://ejemplo.com/<img src=x onerror="window.pwn=1">'
    lote = _lote(1, ("ok", "error", "espera"))
    lote["filas"][0]["url"] = mala
    lote["filas"][1]["error"] = "<b>roto</b>"
    p = _abrir(abrir_ui, Falso([lote]))
    p.wait_for_selector("#lote-filas .paginador")
    assert _celdas(p, "lote-filas", 1)[0] == mala
    assert p.locator("#lote-filas img, #lote-filas b").count() == 0
    assert p.evaluate("window.pwn") is None


# --------------------------------------------------------------------------- bajar
@pytest.mark.browser
def test_bajar_todo_descarga_el_zip(abrir_ui):
    falso = Falso([_lote(1, ("ok", "espera"))])
    p = _abrir(abrir_ui, falso)
    p.wait_for_selector("#lote-filas .paginador")
    assert p.locator("#lote-zip").inner_text().strip() == "Bajar todo (ZIP)"
    with p.expect_download() as bajada:
        p.click("#lote-zip")
    assert bajada.value.suggested_filename == "fisherboy-lote-lote0001bbbb.zip"
    assert Path(bajada.value.path()).read_bytes() == b"PK-de-mentira"
    assert falso.pedidos("GET", f"{_lid(1)}/descarga?formato=zip") == [None]
    assert p.evaluate("location.hash") == "#/lote"


@pytest.mark.browser
def test_los_registros_en_csv_se_ofrecen_solo_si_hay(abrir_ui):
    falso = Falso([_lote(1, ("ok", "ok")), _lote(2, ("ok", "espera"), registros=7)])
    p = _abrir(abrir_ui, falso)                       # se abre el 2, que está corriendo
    p.wait_for_selector("#lote-filas .paginador")
    assert p.locator("#lote-csv").is_visible()
    assert p.locator("#lote-csv").inner_text().strip() == "Registros (CSV)"
    with p.expect_download() as bajada:
        p.click("#lote-csv")
    assert bajada.value.suggested_filename == "fisherboy-lote-lote0002bbbb.csv"
    assert falso.pedidos("GET", f"{_lid(2)}/descarga?formato=csv") == [None]

    p.locator('#lote-lista tbody tr >> nth=1').locator('[data-lote="abrir"]').click()
    p.wait_for_function("document.getElementById('lote-cuenta').textContent === '2 de 2'")
    assert _oculto(p, "#lote-csv")


@pytest.mark.browser
def test_se_puede_bajar_el_zip_desde_mis_lotes(abrir_ui):
    falso = Falso([_lote(1, ("ok", "ok"))])
    p = _abrir(abrir_ui, falso)
    with p.expect_download() as bajada:
        p.locator('#lote-lista [data-lote="zip"]').click()
    assert bajada.value.suggested_filename == "fisherboy-lote-lote0001bbbb.zip"


@pytest.mark.browser
def test_si_no_se_puede_bajar_se_avisa(abrir_ui):
    falso = Falso([_lote(1, ("ok", "espera"))])
    p = _abrir(abrir_ui, falso)
    p.wait_for_selector("#lote-filas .paginador")
    falso.roto = True
    p.click("#lote-zip")
    p.wait_for_selector("#lote-actual-aviso:not(.hidden)")
    assert p.locator("#lote-actual-aviso").inner_text() == \
        "No se pudo bajar. Probá de nuevo en un momento."


# --------------------------------------------------------------------------- ver un resultado
@pytest.mark.browser
def test_ver_abre_el_resultado_con_el_visor_de_siempre(abrir_ui):
    falso = Falso([_lote(1, ("ok", "espera"))])
    p = _abrir(abrir_ui, falso, sobre=_sobre(_jid(1, 1)))
    p.wait_for_selector("#lote-filas .paginador")
    p.locator('#lote-filas [data-lote-fila="ver"]').click()
    p.wait_for_function("vistaActual() === 'una-pagina'")
    p.wait_for_selector("#result-wrap:not(.hidden)")
    assert "Lo que trajo el lote" in p.locator("#result-body").inner_text()
    # Al volver, el lote sigue ahí.
    p.evaluate("irA('lote')")
    assert p.locator("#lote-actual").is_visible()
    assert not p.locator("#result-wrap").is_visible(), "el resultado suelto no se mezcla con el lote"
    assert p.errores == []


@pytest.mark.browser
def test_ver_uno_que_ya_vencio_lo_busca_en_el_historial(abrir_ui):
    falso = Falso([_lote(1, ("ok", "ok"))])
    pedidos = []

    def antes(pagina):
        falso(pagina)
        pagina.route("**/api/jobs/*", lambda r: r.fulfill(status=404, json={"detail": "no está"}))

        def historial(ruta):
            pedidos.append(ruta.request.url.rsplit("/", 1)[1])
            ruta.fulfill(json=_sobre(_jid(1, 2), "# Guardado en el historial"))

        pagina.route("**/api/historial/*", historial)

    p = abrir_ui("#/lote", antes=antes)
    p.locator('#lote-lista [data-lote="abrir"]').click()
    p.wait_for_selector("#lote-filas .paginador")
    p.locator('#lote-filas [data-lote-fila="ver"] >> nth=1').click()
    p.wait_for_function("vistaActual() === 'una-pagina'")
    assert "Guardado en el historial" in p.locator("#result-body").inner_text()
    assert pedidos == [_jid(1, 2)]


@pytest.mark.browser
def test_ver_uno_que_no_esta_en_ningun_lado_avisa_y_se_queda(abrir_ui):
    falso = Falso([_lote(1, ("ok", "ok"))])

    def antes(pagina):
        falso(pagina)
        pagina.route("**/api/jobs/*", lambda r: r.fulfill(status=404, json={"detail": "no está"}))
        pagina.route("**/api/historial/*", lambda r: r.fulfill(status=404, json={"detail": "no"}))

    p = abrir_ui("#/lote", antes=antes)
    p.locator('#lote-lista [data-lote="abrir"]').click()
    p.wait_for_selector("#lote-filas .paginador")
    p.locator('#lote-filas [data-lote-fila="ver"] >> nth=0').click()
    p.wait_for_selector("#lote-actual-aviso:not(.hidden)")
    assert p.locator("#lote-actual-aviso").inner_text() == "Ese resultado ya no está."
    assert p.evaluate("vistaActual()") == "lote"


# --------------------------------------------------------------------------- borrar
@pytest.mark.browser
def test_cancelar_y_borrar_pide_confirmacion(abrir_ui):
    falso = Falso([_lote(1, ("ok", "espera", "espera"))])
    p = _abrir(abrir_ui, falso)
    p.wait_for_selector("#lote-filas .paginador")
    assert p.locator("#lote-borrar").inner_text().strip() == "Cancelar y borrar"
    p.click("#lote-borrar")
    assert p.locator("#warnmodal").is_visible()
    assert p.locator("#warn-title").inner_text() == "Borrar el lote"
    assert "3 direcciones" in p.locator("#warn-body").inner_text()
    assert p.locator("#warn-ok").inner_text() == "Borrar"
    p.locator("#warn-cancel").click()
    assert falso.pedidos("DELETE") == [] and p.locator("#lote-actual").is_visible()

    p.click("#lote-borrar")
    p.locator("#warn-ok").click()
    p.wait_for_selector("#lote-vacio:not(.hidden)")
    assert falso.pedidos("DELETE", _lid(1)) == [None]
    assert _oculto(p, "#lote-actual")
    assert p.locator("#lote-vacio").inner_text() == "Todavía no lanzaste ningún lote."
    # Y no se sigue preguntando por un lote que ya no está.
    hasta = len(falso.pedidos("GET", _lid(1)))
    p.wait_for_timeout(400)
    assert len(falso.pedidos("GET", _lid(1))) == hasta
    assert p.errores == []


@pytest.mark.browser
def test_un_lote_terminado_solo_se_borra(abrir_ui):
    falso = Falso([_lote(1, ("ok", "ok"))])
    p = _abrir(abrir_ui, falso)
    p.locator('#lote-lista [data-lote="abrir"]').click()
    p.wait_for_selector("#lote-filas .paginador")
    assert p.locator("#lote-borrar").inner_text().strip() == "Borrar el lote"


@pytest.mark.browser
def test_borrar_desde_mis_lotes_saca_esa_fila(abrir_ui):
    falso = Falso([_lote(1, ("ok", "ok")), _lote(2, ("ok", "error"))])
    p = _abrir(abrir_ui, falso)
    p.locator("#lote-lista .tabla-filtro").fill("de")
    p.locator('#lote-lista tbody tr >> nth=1').locator('[data-lote="borrar"]').click()
    assert "2 direcciones" in p.locator("#warn-body").inner_text()
    p.locator("#warn-ok").click()
    p.wait_for_function("document.querySelectorAll('#lote-lista tbody tr').length === 1")
    assert falso.pedidos("DELETE", _lid(1)) == [None]
    assert _celdas(p, "lote-lista", 1) == [_cuando(T0 + 1200)]
    assert p.locator("#lote-lista .tabla-filtro").input_value() == "de"     # no se rearmó


@pytest.mark.browser
def test_si_borrar_falla_el_lote_queda_y_se_avisa(abrir_ui):
    falso = Falso([_lote(1, ("ok", "ok"))])
    p = _abrir(abrir_ui, falso)
    falso.roto = True
    p.locator('#lote-lista [data-lote="borrar"]').click()
    p.locator("#warn-ok").click()
    p.wait_for_selector("#lote-mios-aviso:not(.hidden)")
    assert p.locator("#lote-mios-aviso").inner_text() == \
        "No se pudo borrar. Probá de nuevo en un momento."
    assert _celdas(p, "lote-lista", 1) == [_cuando(T0 + 600)]
    assert p.locator("#lote-lista").is_visible() and _oculto(p, "#lote-vacio")


# --------------------------------------------------------------------------- idioma y tamaño
@pytest.mark.browser
def test_cambiar_de_idioma_traduce_todo(abrir_ui):
    falso = Falso([_lote(1, ("ok", "error", "espera"))])
    p = _abrir(abrir_ui, falso, me={**ME_HUMANO, "lotes": 20})
    p.wait_for_selector("#lote-filas .paginador")
    p.evaluate("() => { I18N.setLang('en'); reapplyI18n(); }")
    assert p.locator("#lote-lanzar").inner_text().strip() == "Launch batch"
    assert p.locator("#lote-tope").inner_text() == "Up to 20 URLs per batch."
    assert _encabezados(p, "lote-filas")[:2] == ["URL", "Status"]
    assert _celdas(p, "lote-filas", 2) == ["done", "error HTTP 404", "waiting"]
    assert p.locator("#lote-cuenta").inner_text() == "2 of 3"
    assert p.locator("#lote-estado").inner_text() == "running"
    assert _celdas(p, "lote-lista", 4) == ["running · 1 with errors"]
    p.locator("#lote-lista .tabla-filtro").fill("running")              # y se filtra en inglés
    assert len(_celdas(p, "lote-lista", 1)) == 1


@pytest.mark.browser
@pytest.mark.parametrize("ancho", [380, 1280])
def test_la_pagina_no_se_desborda(abrir_ui, ancho):
    larga = "https://ejemplo.com/blog/" + "una-direccion-bien-larga-" * 6
    lote = _lote(1, ("ok", "error", "corriendo", "espera"), registros=3)
    for i, fila in enumerate(lote["filas"]):
        fila["url"] = larga + str(i)
    p = _abrir(abrir_ui, Falso([lote, _lote(2, ("ok", "ok"))]), ancho=ancho)
    p.wait_for_selector("#lote-filas .paginador")
    assert p.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    if ancho == 1280:
        for tabla in ("lote-filas", "lote-lista"):
            assert p.evaluate("""(id) => { const s = document.querySelector(`#${id} .tabla-scroll`);
                                 return s.scrollWidth <= s.clientWidth; }""", tabla), tabla
        assert p.locator('#lote-filas [data-lote-fila="ver"]').first.is_visible()
    assert p.errores == []
