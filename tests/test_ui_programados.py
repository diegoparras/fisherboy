"""La pantalla de programados: la tabla, sus corridas, el formulario y «Programar este trabajo».

Las pruebas en Chromium atajan `/api/programados` y `/api/historial` con un servidor de mentira
(`Falso`): el de prueba no tiene volumen de datos ni `SECRET_KEY`. Las rutas de verdad se
prueban en `test_programados_api.py`.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

import pytest

UI = Path(__file__).resolve().parent.parent / "app" / "ui"
JS = UI / "static" / "js"
IDIOMAS = ["es", "en", "fr", "pt", "it", "zh", "ja"]
T0 = 1_796_400_000
ENCABEZADOS = ["Nombre", "Próxima", "Última corrida", "Último cambio", "Estado", "Acciones"]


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
    desde = html.index('data-vistas="programados"')
    return html[desde:html.index("</section>", desde)]


def test_la_vista_trae_la_tabla_los_avisos_y_las_corridas(html):
    seccion = _seccion(html)
    for id_ in ("prog-tabla", "prog-resumen", "prog-nuevo", "prog-corridas-tabla", "prog-corridas-tit"):
        assert f'id="{id_}"' in seccion, id_
    for id_ in ("prog-falta", "prog-aviso", "prog-corridas-aviso"):
        assert re.search(rf'<p class="[^"]*\bhidden\b[^"]*" id="{id_}" role="status"', seccion), id_
    assert re.search(r'<div class="[^"]*\bhidden\b[^"]*" id="prog-como"', seccion), "la explicación arranca plegada"
    assert re.search(r'<div class="panel hidden" id="prog-corridas"', seccion), "las corridas arrancan ocultas"


def test_el_item_del_menu_va_despues_de_lote_y_trae_el_numero_oculto(html):
    nav = html[html.index('<nav id="nav"'):html.index("</nav>")]
    assert nav.index('data-vista="lote"') < nav.index('data-vista="programados"') \
        < nav.index('data-vista="historial"')
    item = re.search(r'<a class="nav-it hidden"[^>]*data-vista="programados">(.*?)</a>', nav, re.S).group(1)
    assert re.search(r'<b class="nav-num hidden" id="prog-num"></b>', item)


def test_las_tablas_son_la_comun(scripts):
    prog = (JS / "programados.js").read_text(encoding="utf-8")
    assert prog.count("montarTabla(") == 2
    assert 'id: "programados"' in prog and 'id: "programados-corridas"' in prog
    assert "<table" not in prog, "nada de tablas armadas a mano"


def test_el_formulario_tiene_cada_campo_con_su_etiqueta(html):
    desde = html.index('id="progModal"')
    modal = html[desde:html.index("<!-- Modal: novedades", desde)]
    assert 'role="dialog"' in modal and 'aria-labelledby="prog-form-tit"' in modal
    for campo in ("nombre", "tipo", "n", "dia", "hora", "avisar", "webhook", "ignorar"):
        assert re.search(rf'<label for="prog-f-{campo}" data-i18n="prog\.form\.[\w.]+">', modal), campo
        assert re.search(rf'<(?:input|select|textarea) id="prog-f-{campo}"', modal), campo
    assert re.search(r'<button type="submit" id="prog-f-guardar"', modal)
    assert re.search(r'<p class="[^"]*\bhidden\b[^"]*" id="prog-f-error" role="alert"', modal)
    assert "password" not in modal, "el webhook es una dirección: no un campo de clave"


def test_los_textos_estan_en_los_siete_idiomas(html, scripts, textos):
    usadas = set(re.findall(r'data-i18n(?:-ph|-aria|-title|-html)?="(prog\.[\w.]+)"', html))
    usadas |= set(re.findall(r'"(prog\.[\w.]*\w)"', scripts))
    assert len(usadas) >= 70
    propias_es = {k for k in textos["es"] if k.startswith("prog.")}
    assert usadas <= propias_es, sorted(usadas - propias_es)
    assert propias_es <= usadas, f"textos que nadie usa: {sorted(propias_es - usadas)}"
    for idioma in IDIOMAS:
        propias = {k for k in textos[idioma] if k.startswith("prog.")}
        assert propias == propias_es, f"{idioma}: {sorted(propias ^ propias_es)}"
        assert all(textos[idioma][k].strip() for k in propias), idioma
    for clave in sorted(propias_es | {"nav.v.programados", "vista.programados.sub", "hist.programar",
                                      "tabla.col.proxima", "tabla.col.ultima",
                                      "tabla.col.ultimoCambio"}):
        distintos = {textos[i][clave] for i in IDIOMAS}
        assert len(distintos) >= 5, f"{clave}: hay idiomas sin traducir"


@pytest.mark.parametrize("clave,marcas", [
    ("prog.resumen", ["{n}", "{tope}", "{minimo}"]),
    ("prog.sinVer", ["{n}"]),
    ("prog.borrar.cuerpo", ["{nombre}"]),
    ("prog.corridas.tit", ["{nombre}"]),
    ("prog.cada.horas", ["{n}"]),
    ("prog.cada.diario", ["{hora}"]),
    ("prog.cada.semanal", ["{dia}", "{hora}"]),
    ("prog.cambio.nuevos", ["{n}"]), ("prog.cambio.seFueron", ["{n}"]), ("prog.cambio.cambiaron", ["{n}"]),
    ("prog.cambio.lineasMas", ["{n}"]), ("prog.cambio.lineasMenos", ["{n}"]),
    ("prog.form.secretos", ["{lista}"]), ("prog.form.trabado", ["{lista}"]),
])
def test_los_textos_con_hueco_lo_conservan(textos, clave, marcas):
    for idioma in IDIOMAS:
        for marca in marcas:
            assert marca in textos[idioma][clave], f"{idioma}: {clave} sin {marca}"


def test_los_avisos_de_lo_que_falta_dicen_que_configurar(textos):
    for idioma in IDIOMAS:
        assert "SECRET_KEY" in textos[idioma]["prog.falta.clave"], idioma
        assert "DATA_DIR" in textos[idioma]["prog.falta.almacen"], idioma


# --------------------------------------------------------------------------- el servidor de mentira
def _pid(i: int) -> str:
    return f"{i:032x}"


def _job(i: int) -> str:
    return f"trabajo{i:04d}" + "a" * 21


def _prog(i: int = 1, **extra) -> dict:
    url = f"https://ejemplo.com/precios-{i}"
    base = {"id": _pid(i), "nombre": f"Precios {i}", "url": url,
            "pedido": {"url": url, "privacy_mode": "directo", "output_format": "markdown"},
            "cada": {"tipo": "diario", "hora": "08:30"}, "avisar": "cambio", "webhook": False,
            "ignorar": [], "activo": True, "estado": "activo", "creado_en": T0,
            "proxima": T0 + 86_400 + i * 60, "en_curso": False, "fallas": 0,
            "ultima_en": T0 + i * 60, "ultimo_estado": "ok", "ultimo_cambio_en": T0 + i * 60 - 3600,
            "sin_ver": 0}
    return {**base, **extra}


def _corrida(i: int, estado: str = "ok", cambio: bool = False, **resumen) -> dict:
    if estado == "ok" and resumen.get("vacio") is None:
        resumen = {"primera": False, "cambio": cambio, "nuevos": 0, "se_fueron": 0, "cambiaron": 0,
                   "lineas_mas": 0, "lineas_menos": 0, "campos": [], **resumen}
    resumen.pop("vacio", None)
    return {"job_id": _job(i), "cuando": T0 + i * 100, "estado": estado, "cambio": cambio,
            "resumen": resumen}


def _guardado(i: int = 1, **extra) -> dict:
    """Una fila del historial."""
    url = f"https://ejemplo.com/nota-{i}"
    base = {"id": _job(i), "rol": "dios", "url": url, "pedido_en": T0 + i * 60 - 5,
            "terminado_en": T0 + i * 60, "estado": "ok", "tier": 1, "modo": "directo",
            "formato": "markdown", "origen": "pantalla", "vista": "una-pagina",
            "pedido": {"url": url, "privacy_mode": "directo", "output_format": "markdown", "tier_hint": 3},
            "secretos": [], "archivos": [], "bytes": 1000 * i, "sin_contenido": False}
    return {**base, **extra}


def _sobre(i: int = 1, **extra) -> dict:
    return {"job_id": _job(i), "source_url": f"https://ejemplo.com/precios-{i}", "status": "ok",
            "privacy_mode": "directo", "output_format": "markdown", "rol": "dios",
            "content_md": f"# La corrida {i}", "content_json": None, "tier_usado": 1,
            "anonimizado": False, "error": None, "meta": {}, **extra}


class Falso:
    """Lo que contestan `/api/programados` y `/api/historial` en estas pruebas, y qué les pidieron.

    `programar` y `falta` van a `/api/me` (lo demás sale del servidor de prueba)."""

    def __init__(self, filas=(), *, programar=10, falta=None, tope=10, minimo=60, roto=False,
                 corridas=None, historial=(), sobres=(), rechaza=None, correr=None, termina=True):
        self.filas, self.programar, self.falta = list(filas), programar, falta
        self.tope, self.minimo, self.roto = tope, minimo, roto
        self.corridas = corridas or {}
        self.historial = list(historial)
        self.sobres = {s["job_id"]: s for s in sobres}
        self.rechaza = rechaza              # (código, detalle) para lo que guarda
        self.correr = correr                # (código, detalle) para «correr ahora»
        self.termina = termina              # lo que corre termina en la consulta siguiente
        self.llamadas: list[tuple] = []     # (método, ruta, cuerpo)
        # Para probar respuestas que llegan tarde: lo retenido se contesta con `soltar()`.
        self.retener = None                 # retener(pedido) -> bool, para lo de un programado
        self.retener_lista = False          # la lista se contesta después, con lo que había al pedirla
        self.retenidas: list = []

    def __call__(self, pagina):
        pagina.route("**/api/me", self._me)
        pagina.route("**/api/programados", self._lista)
        pagina.route("**/api/programados/**", self._uno)
        pagina.route("**/api/historial", self._historial)
        pagina.route("**/api/historial/*", self._guardado)

    def soltar(self) -> None:
        pendientes, self.retenidas = self.retenidas, []
        for contestar in pendientes:
            contestar()

    def pedidos(self, metodo: str) -> list[tuple]:
        return [ll for ll in self.llamadas if ll[0] == metodo]

    def _me(self, ruta):
        real = ruta.fetch().json()
        ruta.fulfill(json={**real, "historial": True, "programar": self.programar,
                           "programar_falta": self.falta})

    def _fila(self, pid):
        return next((f for f in self.filas if f["id"] == pid), None)

    def _lista(self, ruta):
        pedido = ruta.request
        cuerpo = json.loads(pedido.post_data) if pedido.post_data else None
        self.llamadas.append((pedido.method, "", cuerpo))
        if self.roto:
            codigo = 500 if self.roto is True else int(self.roto)
            return ruta.fulfill(status=codigo, json={"detail": "roto"})
        if pedido.method == "POST":
            if self.rechaza:
                return ruta.fulfill(status=self.rechaza[0], json={"detail": self.rechaza[1]})
            nuevo = _prog(len(self.filas) + 50, nombre=cuerpo["nombre"], cada=cuerpo["cada"],
                          avisar=cuerpo["avisar"], ignorar=cuerpo["ignorar"],
                          webhook=bool(cuerpo.get("webhook")), url=cuerpo["pedido"]["url"],
                          pedido=cuerpo["pedido"], ultima_en=None, ultimo_estado="",
                          ultimo_cambio_en=None)
            self.filas.insert(0, nuevo)
            return ruta.fulfill(status=201, json=nuevo)
        if self.termina:
            for f in self.filas:
                if f["en_curso"] and f.pop("_visto", False):
                    f["en_curso"] = False
                elif f["en_curso"]:
                    f["_visto"] = True
        limpias = [{k: v for k, v in f.items() if not k.startswith("_")} for f in self.filas]
        cuerpo = json.loads(json.dumps({"programados": limpias, "tope": self.tope,
                                        "minimo_minutos": self.minimo}))
        if self.retener_lista:
            self.retenidas.append(lambda: ruta.fulfill(json=cuerpo))
            return None
        return ruta.fulfill(json=cuerpo)

    def _uno(self, ruta):
        pedido = ruta.request
        partes = pedido.url.split("/api/programados/", 1)[1].split("/")
        cuerpo = json.loads(pedido.post_data) if pedido.post_data else None
        self.llamadas.append((pedido.method, "/".join(partes), cuerpo))
        if self.retener and self.retener(pedido):
            self.retenidas.append(lambda: self._contestar_uno(ruta, pedido, partes, cuerpo))
            return None
        return self._contestar_uno(ruta, pedido, partes, cuerpo)

    def _contestar_uno(self, ruta, pedido, partes, cuerpo):
        if partes == ["novedades"]:
            return ruta.fulfill(json={"sin_ver": sum(f["sin_ver"] for f in self.filas)})
        fila = self._fila(partes[0])
        if fila is None:
            return ruta.fulfill(status=404, json={"detail": "Ese programado no existe."})
        if partes[1:] == ["correr"]:
            if self.correr:
                return ruta.fulfill(status=self.correr[0], json={"detail": self.correr[1]})
            fila["en_curso"] = True
            return ruta.fulfill(status=202, json={"job_id": _job(99), "status": "pendiente"})
        if partes[1:] == ["corridas"]:
            fila["sin_ver"] = 0
            return ruta.fulfill(json={"programado": fila, "corridas": self.corridas.get(fila["id"], [])})
        if pedido.method == "DELETE":
            self.filas.remove(fila)
            return ruta.fulfill(status=204)
        if pedido.method == "PUT":
            if self.rechaza:
                return ruta.fulfill(status=self.rechaza[0], json={"detail": self.rechaza[1]})
            for clave in ("nombre", "cada", "avisar", "ignorar", "activo"):
                if clave in cuerpo:
                    fila[clave] = cuerpo[clave]
            if "webhook" in cuerpo:
                fila["webhook"] = bool(cuerpo["webhook"])
            fila["estado"] = "activo" if fila["activo"] else "pausado"
        return ruta.fulfill(json=fila)

    def _historial(self, ruta):
        ruta.fulfill(json={"disponible": True, "filas": self.historial,
                           "ocupa": 0, "topes": {"dias": 30, "maximo": 2000}})

    def _guardado(self, ruta):
        job = ruta.request.url.rsplit("/", 1)[1]
        if job not in self.sobres:
            return ruta.fulfill(status=404, json={"detail": "eso no está en tu historial"})
        return ruta.fulfill(json=self.sobres[job])


def _abrir(abrir_ui, falso, **kw):
    p = abrir_ui("#/programados", antes=falso, **kw)
    p.wait_for_selector("#prog-tabla .paginador, #prog-falta:not(.hidden), #prog-aviso:not(.hidden)")
    return p


def _celdas(p, columna: int, caja: str = "#prog-tabla") -> list[str]:
    return p.locator(f"{caja} tbody tr td:nth-child({columna})").all_inner_texts()


def _nombres(p) -> list[str]:
    return p.locator("#prog-tabla tbody .prog-nombre").all_inner_texts()


def _cadas(p) -> list[str]:
    return p.locator("#prog-tabla tbody .prog-cada").all_inner_texts()


def _dirs(p) -> list[str]:
    return p.locator("#prog-tabla tbody .prog-dir").all_inner_texts()


def _encabezados(p, caja: str = "#prog-tabla") -> list[str]:
    return [t.strip() for t in p.locator(f"{caja} thead th").all_text_contents()]


def _accion(p, cual: str, fila: int = 0):
    return p.locator(f"#prog-tabla tbody tr >> nth={fila}").locator(f'[data-prog="{cual}"]')


def _oculto(p, sel: str) -> bool:
    return p.evaluate("(s) => document.querySelector(s).classList.contains('hidden')", sel)


def _cuando(seg: int) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(seg))


def _abrir_form(p, fila: int = 0):
    _accion(p, "editar", fila).click()
    p.wait_for_selector("#progModal:not(.hidden)")


# --------------------------------------------------------------------------- el menú
@pytest.mark.browser
def test_quien_puede_programar_lo_ve_en_el_menu(abrir_ui):
    p = abrir_ui(antes=Falso())
    item = p.locator('#nav [data-vista="programados"]')
    assert item.is_visible() and item.locator("span").inner_text().strip() == "Programados"
    item.click()
    p.wait_for_function("vistaActual() === 'programados'")
    assert p.evaluate("location.hash") == "#/programados"
    assert p.locator("#vista-tit").inner_text() == "Programados"
    assert p.locator("#crumb").inner_text() == "Scrapear / Programados"
    assert p.locator('section[data-vistas="programados"]').is_visible()
    assert not p.locator("#job-form").is_visible()
    assert p.errores == []


@pytest.mark.browser
def test_quien_no_puede_programar_no_lo_ve_ni_entra_por_la_ruta(abrir_ui):
    p = abrir_ui("#/programados", antes=Falso(programar=0))
    assert not p.locator('#nav [data-vista="programados"]').is_visible()
    assert p.evaluate("location.hash") == "#/una-pagina"


@pytest.mark.browser
def test_el_menu_muestra_cuantos_cambios_faltan_mirar(abrir_ui):
    falso = Falso([_prog(1, sin_ver=2), _prog(2, sin_ver=1), _prog(3)])
    p = abrir_ui(antes=falso)
    p.wait_for_selector("#prog-num:not(.hidden)")
    assert p.locator("#prog-num").inner_text() == "3"
    assert p.locator("#prog-num").get_attribute("aria-label") == "Cambios sin ver: 3"
    assert ("GET", "novedades", None) in falso.llamadas
    assert ("GET", "", None) not in falso.llamadas, "sin entrar a la vista no se pide la lista"


@pytest.mark.browser
def test_sin_cambios_por_mirar_el_menu_no_muestra_numero(abrir_ui):
    falso = Falso([_prog(1)])
    p = abrir_ui(antes=falso)
    p.wait_for_timeout(300)                                     # la sesión ya está: se pidió el número
    assert ("GET", "novedades", None) in falso.llamadas
    assert _oculto(p, "#prog-num") and p.locator("#prog-num").inner_text() == ""


@pytest.mark.browser
def test_mas_de_99_cambios_se_muestran_como_99_mas(abrir_ui):
    p = abrir_ui(antes=Falso([_prog(1, sin_ver=150)]))
    p.wait_for_selector("#prog-num:not(.hidden)")
    assert p.locator("#prog-num").inner_text() == "99+"
    assert p.locator("#prog-num").get_attribute("aria-label") == "Cambios sin ver: 150"


@pytest.mark.browser
def test_el_numero_se_ve_tambien_con_el_menu_plegado(abrir_ui):
    p = abrir_ui(antes=Falso([_prog(1, sin_ver=4)]))
    p.wait_for_selector("#prog-num:not(.hidden)")
    p.locator("#navBtn").click()
    assert p.evaluate("document.documentElement.getAttribute('data-nav')") == "min"
    assert p.locator("#prog-num").is_visible()
    assert not p.locator('#nav [data-vista="programados"] span').is_visible()


# --------------------------------------------------------------------------- la tabla
@pytest.mark.browser
def test_la_tabla_lista_los_programados(abrir_ui):
    falso = Falso([
        _prog(3, cada={"tipo": "horas", "n": 6}, sin_ver=2),
        _prog(2, cada={"tipo": "semanal", "dia": 4, "hora": "07:15"}, activo=False, estado="pausado"),
        _prog(1, cada={"tipo": "horas", "n": 1}, activo=False, estado="con_fallas", fallas=3,
              ultimo_estado="error", ultimo_cambio_en=None),
    ], tope=10, minimo=60)
    p = _abrir(abrir_ui, falso)
    assert _encabezados(p) == ENCABEZADOS
    assert _nombres(p) == ["Precios 3", "Precios 2", "Precios 1"]
    assert _dirs(p) == [f"ejemplo.com/precios-{i}" for i in (3, 2, 1)]      # sin el «https://»
    primera = p.locator("#prog-tabla tbody .prog-dir >> nth=0")             # entera, en el enlace y al pasar el mouse
    assert primera.get_attribute("href") == primera.get_attribute("title") == "https://ejemplo.com/precios-3"
    assert _cadas(p) == ["cada 6 horas", "cada viernes a las 07:15", "cada hora"]
    assert _celdas(p, 2) == [_cuando(T0 + 86_400 + 180), "—", "—"], "lo pausado no tiene próxima"
    ultimas = _celdas(p, 3)
    assert ultimas[0] == _cuando(T0 + 180) and ultimas[2].startswith(_cuando(T0 + 60))
    assert "error" in ultimas[2] and "error" not in ultimas[0]
    cambios = _celdas(p, 4)
    assert cambios[0].split() == [*_cuando(T0 + 180 - 3600).split(), "2"] and cambios[2] == "—"
    assert _celdas(p, 5) == ["activo", "pausado", "pausado por fallas"]
    assert p.locator("#prog-resumen").inner_text() == "3 de 10 programados · mínimo entre corridas: 1 h"
    assert p.locator("#prog-num").inner_text() == "2"
    assert _oculto(p, "#prog-falta") and _oculto(p, "#prog-como") and _oculto(p, "#prog-corridas")
    assert p.errores == []


@pytest.mark.browser
def test_el_minimo_que_no_es_de_horas_enteras_se_dice_en_minutos(abrir_ui):
    p = _abrir(abrir_ui, Falso([_prog(1)], tope=3, minimo=90))
    assert p.locator("#prog-resumen").inner_text() == "1 de 3 programados · mínimo entre corridas: 90 min"


@pytest.mark.browser
def test_cada_accion_tiene_nombre_para_quien_no_ve_el_icono(abrir_ui):
    p = _abrir(abrir_ui, Falso([_prog(2), _prog(1, activo=False, estado="pausado")]))
    nombres = p.locator("#prog-tabla tbody tr [data-prog]").evaluate_all(
        "els => els.map(e => [e.dataset.prog, e.getAttribute('aria-label'), e.title, e.type])")
    assert [n[0] for n in nombres] == ["corridas", "correr", "pausar", "editar", "borrar",
                                       "corridas", "correr", "reanudar", "editar", "borrar"]
    assert [n[1] for n in nombres[:5]] == ["Ver las corridas", "Correr ahora", "Pausar", "Editar", "Borrar"]
    assert nombres[7][1] == "Reanudar"
    for _, aria, titulo, tipo in nombres:
        assert aria and aria == titulo and tipo == "button"
    assert p.locator("#prog-tabla tbody svg[aria-hidden='true']").count() == 10


@pytest.mark.browser
def test_filtro_orden_y_paginador(abrir_ui):
    filas = [_prog(i) for i in range(30, 0, -1)]
    filas[4]["nombre"] = "La única distinta"
    p = _abrir(abrir_ui, Falso(filas, tope=50))
    assert p.locator("#prog-tabla .pag-info").inner_text() == "1–25 de 30"
    assert p.locator("#prog-tabla .pag-sel").input_value() == "25"
    assert p.locator("#prog-tabla .pag-sel option").all_inner_texts() == ["10", "25", "50", "Todas", "Personalizado"]
    p.locator('#prog-tabla .pag-nav button[data-pag="2"]:not([aria-label])').click()
    assert p.locator("#prog-tabla .pag-info").inner_text() == "26–30 de 30"
    p.locator("#prog-tabla .tabla-filtro").fill("unica")
    assert _nombres(p) == ["La única distinta"]
    assert p.locator("#prog-tabla .pag-info").inner_text().startswith("1–1 de 1")
    p.locator("#prog-tabla .tabla-filtro").fill("")
    p.locator("#prog-tabla .tabla-orden >> nth=1").click()          # Próxima, la más cercana primero
    assert _nombres(p)[0] == "Precios 1"
    assert p.locator("#prog-tabla thead th >> nth=5").locator(".tabla-orden").count() == 0
    assert p.errores == []


@pytest.mark.browser
def test_en_una_pantalla_comun_la_tabla_entra_sin_correrla_de_costado(abrir_ui):
    """A 1280 de ancho el estado y las acciones se ven sin scroll horizontal, también con
    nombres y direcciones largos y con el estado más largo."""
    filas = [_prog(3, nombre="Un nombre bastante largo para un trabajo programado",
                   url="https://ejemplo.com/una/direccion/muy/larga/que/no/entra?x=" + "y" * 80),
             _prog(2, cada={"tipo": "semanal", "dia": 2, "hora": "07:15"}, activo=False,
                   estado="con_fallas", ultimo_estado="error", sin_ver=120),
             _prog(1, en_curso=True)]
    p = _abrir(abrir_ui, Falso(filas), ancho=1280)
    total, visible = p.evaluate("""() => { const c = document.querySelector('#prog-tabla .tabla-scroll');
                                           return [c.scrollWidth, c.clientWidth]; }""")
    assert total <= visible, (total, visible)
    assert _nombres(p)[0].startswith("Un nombre bastante largo")
    assert p.locator("#prog-tabla tbody .prog-dir >> nth=0").get_attribute("title").endswith("y" * 80)


@pytest.mark.browser
def test_el_filtro_busca_por_frecuencia_y_estado(abrir_ui):
    p = _abrir(abrir_ui, Falso([_prog(2, cada={"tipo": "horas", "n": 12}),
                                _prog(1, activo=False, estado="pausado")]))
    p.locator("#prog-tabla .tabla-filtro").fill("12 horas")
    assert _nombres(p) == ["Precios 2"]
    p.locator("#prog-tabla .tabla-filtro").fill("pausado")
    assert _nombres(p) == ["Precios 1"]
    p.locator("#prog-tabla .tabla-filtro").fill("precios-2")            # y por la dirección
    assert _nombres(p) == ["Precios 2"]


@pytest.mark.browser
def test_sin_ninguno_se_explica_como_se_crea(abrir_ui):
    p = _abrir(abrir_ui, Falso([]))
    assert p.locator("#prog-tabla .tabla-vacio").is_visible()
    assert p.locator("#prog-resumen").inner_text().startswith("0 de 10 programados")
    assert "Programar este trabajo" in p.locator("#prog-como").inner_text()
    p.locator("#prog-ir-historial").click()
    assert p.evaluate("location.hash") == "#/historial"


@pytest.mark.browser
def test_nuevo_explica_que_se_programa_desde_el_historial(abrir_ui):
    p = _abrir(abrir_ui, Falso([_prog(1)]))
    assert _oculto(p, "#prog-como")
    p.locator("#prog-nuevo").click()
    assert "Historial" in p.locator("#prog-como").inner_text() and p.locator("#prog-ir-historial").is_visible()
    p.locator("#prog-nuevo").click()
    assert _oculto(p, "#prog-como")


@pytest.mark.browser
@pytest.mark.parametrize("falta,dice", [("clave", "SECRET_KEY"), ("almacen", "DATA_DIR")])
def test_si_al_servidor_le_falta_algo_se_avisa_en_lugar_de_la_tabla(abrir_ui, falta, dice):
    falso = Falso([_prog(1, sin_ver=3)], falta=falta)
    p = _abrir(abrir_ui, falso)
    assert dice in p.locator("#prog-falta").inner_text()
    assert _oculto(p, "#prog-cuerpo") and not p.locator("#prog-tabla").is_visible()
    assert falso.pedidos("GET") == [], "ni la lista ni el número: contestarían 503"
    assert _oculto(p, "#prog-num")
    assert p.errores == []


@pytest.mark.browser
def test_si_no_se_puede_cargar_se_dice(abrir_ui):
    p = _abrir(abrir_ui, Falso([_prog(1)], roto=True))
    assert "No se pudieron cargar" in p.locator("#prog-aviso").inner_text()
    assert not p.locator("#prog-tabla").is_visible()


@pytest.mark.browser
def test_al_volver_a_entrar_se_actualiza_sin_perder_el_filtro(abrir_ui):
    falso = Falso([_prog(1)])
    p = _abrir(abrir_ui, falso)
    p.locator("#prog-tabla .tabla-filtro").fill("precios")
    falso.filas.insert(0, _prog(2))
    p.evaluate("irA('novedades')")
    p.evaluate("irA('programados')")
    p.wait_for_function("document.querySelectorAll('#prog-tabla tbody tr').length === 2")
    assert p.locator("#prog-tabla .tabla-filtro").input_value() == "precios"
    assert p.locator("#prog-resumen").inner_text().startswith("2 de 10")


@pytest.mark.browser
def test_el_nombre_y_la_direccion_no_pueden_meter_html(abrir_ui):
    malo = '"><img src=x onerror="window.pinchado=1">'
    p = _abrir(abrir_ui, Falso([_prog(1, nombre="Lista" + malo, url="https://ejemplo.com/" + malo)]))
    assert _nombres(p) == ["Lista" + malo]
    assert p.locator("#prog-tabla tbody img").count() == 0
    _accion(p, "editar").click()
    assert p.locator("#progModal img").count() == 0
    assert p.evaluate("window.pinchado") is None


@pytest.mark.browser
def test_una_direccion_que_no_es_web_no_queda_como_enlace(abrir_ui):
    p = _abrir(abrir_ui, Falso([_prog(1, url="javascript:alert(1)")]))
    assert _dirs(p) == ["javascript:alert(1)"]
    assert p.locator("#prog-tabla tbody td:nth-child(1) a").count() == 0


# --------------------------------------------------------------------------- pausar, correr, borrar
@pytest.mark.browser
def test_pausar_y_reanudar(abrir_ui):
    falso = Falso([_prog(1)])
    p = _abrir(abrir_ui, falso)
    _accion(p, "pausar").click()
    p.wait_for_selector('#prog-tabla [data-prog="reanudar"]')
    assert falso.pedidos("PUT") == [("PUT", _pid(1), {"activo": False})]
    assert _celdas(p, 5) == ["pausado"] and _celdas(p, 2) == ["—"]
    _accion(p, "reanudar").click()
    p.wait_for_selector('#prog-tabla [data-prog="pausar"]')
    assert falso.pedidos("PUT")[-1] == ("PUT", _pid(1), {"activo": True})
    assert _celdas(p, 5) == ["activo"]
    assert p.errores == []


@pytest.mark.browser
def test_correr_ahora_lo_muestra_corriendo_y_despues_vuelve_a_mirar(abrir_ui):
    falso = Falso([_prog(1)])
    p = _abrir(abrir_ui, falso)
    _accion(p, "correr").click()
    p.wait_for_function("document.querySelector('#prog-tabla tbody td:nth-child(5)').innerText === 'corriendo'")
    assert ("POST", f"{_pid(1)}/correr", None) in falso.llamadas
    assert "en la cola" in p.locator("#prog-aviso").inner_text()
    assert _accion(p, "correr").is_disabled()
    # Sin tocar nada, la tabla se entera sola de que terminó.
    p.wait_for_function("document.querySelector('#prog-tabla tbody td:nth-child(5)').innerText === 'activo'",
                        timeout=15_000)
    assert _accion(p, "correr").is_enabled()
    assert p.errores == []


@pytest.mark.browser
def test_al_salir_de_la_vista_se_deja_de_consultar(abrir_ui):
    falso = Falso([_prog(1, en_curso=True)], termina=False)
    p = _abrir(abrir_ui, falso)
    assert _celdas(p, 5) == ["corriendo"]
    p.evaluate("irA('novedades')")
    antes = len(falso.pedidos("GET"))
    p.wait_for_timeout(5000)
    assert len(falso.pedidos("GET")) == antes


@pytest.mark.browser
def test_una_consulta_que_vuelve_despues_de_salir_no_arma_otra(abrir_ui):
    """Salir justo con una consulta en viaje: cuando llega la respuesta, ahí se termina."""
    falso = Falso([_prog(1, en_curso=True)], termina=False)
    p = _abrir(abrir_ui, falso)

    def listas() -> int:
        return len([ll for ll in falso.pedidos("GET") if ll[1] == ""])

    p.evaluate("""() => {
        const real = window.fetch;                  // las respuestas tardan un segundo y medio
        window.fetch = (u, o) => real(u, o).then((r) => new Promise((ok) => setTimeout(() => ok(r), 1500)));
    }""")
    antes = listas()
    for _ in range(100):
        if listas() > antes:
            break
        p.wait_for_timeout(100)
    assert listas() == antes + 1
    p.evaluate("irA('novedades')")                  # la respuesta todavía no llegó
    p.wait_for_timeout(7000)
    assert listas() == antes + 1


@pytest.mark.browser
@pytest.mark.parametrize("contesta,dice", [
    ((409, "conflicto"), "ya está corriendo"),             # con sus palabras, no las del servidor
    ((429, "Demasiados jobs; probá en un minuto."), "Demasiados trabajos"),
    ((403, "Tu rol 'humano' no puede usar el modo 'directo'."), "no puede usar el modo"),
    ((503, "No se pudo encolar el trabajo."), "No se pudo lanzar"),
])
def test_si_no_se_puede_correr_se_dice_por_que(abrir_ui, contesta, dice):
    p = _abrir(abrir_ui, Falso([_prog(1)], correr=contesta))
    _accion(p, "correr").click()
    p.wait_for_selector("#prog-aviso:not(.hidden)")
    assert dice in p.locator("#prog-aviso").inner_text()
    assert _celdas(p, 5) == ["activo"]


@pytest.mark.browser
def test_borrar_pide_confirmacion(abrir_ui):
    falso = Falso([_prog(2), _prog(1)])
    p = _abrir(abrir_ui, falso)
    _accion(p, "borrar", 0).click()
    p.wait_for_selector("#warnmodal:not(.hidden)")
    assert "Precios 2" in p.locator("#warn-body").inner_text()
    assert "historial" in p.locator("#warn-body").inner_text()
    p.locator("#warn-cancel").click()
    assert falso.pedidos("DELETE") == [] and len(_nombres(p)) == 2
    _accion(p, "borrar", 0).click()
    p.locator("#warn-ok").click()
    p.wait_for_function("document.querySelectorAll('#prog-tabla tbody tr').length === 1")
    assert falso.pedidos("DELETE") == [("DELETE", _pid(2), None)]
    assert _nombres(p) == ["Precios 1"]
    assert p.locator("#prog-resumen").inner_text().startswith("1 de 10")
    assert p.errores == []


# --------------------------------------------------------------------------- las corridas
CORRIDAS = [
    _corrida(6, cambio=True, nuevos=2, cambiaron=1, campos=["precio", "stock"]),
    _corrida(5, cambio=True, lineas_mas=3, lineas_menos=1),
    _corrida(4, "error", error="El sitio no respondió."),
    _corrida(3, vacio=True),
    _corrida(2),
    _corrida(1, primera=True),
]


@pytest.mark.browser
def test_ver_las_corridas(abrir_ui):
    falso = Falso([_prog(1, sin_ver=2), _prog(2)], corridas={_pid(1): CORRIDAS})
    p = _abrir(abrir_ui, falso)
    assert p.locator("#prog-num").inner_text() == "2"
    _accion(p, "corridas").click()
    p.wait_for_selector("#prog-corridas:not(.hidden) .paginador")
    assert p.locator("#prog-corridas-tit").inner_text() == "Corridas de Precios 1"
    caja = "#prog-corridas-tabla"
    assert _encabezados(p, caja) == ["Cuándo", "Estado", "Qué cambió", "Acciones"]
    assert _celdas(p, 1, caja) == [_cuando(T0 + i * 100) for i in (6, 5, 4, 3, 2, 1)]
    assert _celdas(p, 2, caja) == ["listo", "listo", "error", "listo", "listo", "listo"]
    assert _celdas(p, 3, caja) == [
        "nuevos: 2 · cambiaron: 1 (precio, stock)",
        "renglones nuevos: 3 · renglones que ya no están: 1",
        "El sitio no respondió.",
        "No se pudo comparar.",
        "Sin cambios.",
        "Primera corrida: queda como referencia.",
    ]
    assert p.locator(f"{caja} .prog-que.cambio").count() == 2
    assert p.locator(f"{caja} .pag-info").inner_text() == "1–6 de 6"
    # Mirarlas es darse por enterado: el número de la fila y el del menú se van.
    assert _celdas(p, 4)[0] == _cuando(T0 + 60 - 3600)
    assert _oculto(p, "#prog-num")
    p.locator("#prog-corridas-cerrar").click()
    assert _oculto(p, "#prog-corridas")
    assert p.errores == []


@pytest.mark.browser
def test_cada_corrida_abre_su_resultado_con_el_visor_de_siempre(abrir_ui):
    falso = Falso([_prog(1)], corridas={_pid(1): CORRIDAS}, sobres=[_sobre(6)])
    p = _abrir(abrir_ui, falso)
    _accion(p, "corridas").click()
    p.wait_for_selector("#prog-corridas:not(.hidden) .paginador")
    ver = p.locator('#prog-corridas-tabla tbody tr >> nth=0').locator('[data-prog="ver"]')
    assert ver.get_attribute("aria-label") == "Ver el resultado"
    ver.click()
    p.wait_for_selector("#result-wrap:not(.hidden)")
    assert p.evaluate("location.hash") == "#/una-pagina"
    assert "La corrida 6" in p.locator("#result-body").inner_text()


@pytest.mark.browser
def test_una_corrida_cuyo_resultado_ya_no_esta_lo_dice(abrir_ui):
    p = _abrir(abrir_ui, Falso([_prog(1)], corridas={_pid(1): CORRIDAS}))
    _accion(p, "corridas").click()
    p.wait_for_selector("#prog-corridas:not(.hidden) .paginador")
    p.locator('#prog-corridas-tabla tbody tr >> nth=1').locator('[data-prog="ver"]').click()
    p.wait_for_selector("#prog-corridas-aviso:not(.hidden)")
    assert "ya no está en el historial" in p.locator("#prog-corridas-aviso").inner_text()
    assert p.evaluate("location.hash") == "#/programados"


@pytest.mark.browser
def test_las_corridas_de_uno_borrado_se_cierran(abrir_ui):
    p = _abrir(abrir_ui, Falso([_prog(1)], corridas={_pid(1): CORRIDAS}))
    _accion(p, "corridas").click()
    p.wait_for_selector("#prog-corridas:not(.hidden) .paginador")
    _accion(p, "borrar").click()
    p.locator("#warn-ok").click()
    p.wait_for_function("document.querySelector('#prog-corridas').classList.contains('hidden')")


# --------------------------------------------------------------------------- editar
@pytest.mark.browser
def test_editar_carga_lo_guardado_y_manda_lo_que_quedo(abrir_ui):
    falso = Falso([_prog(1, ignorar=["Visitas:", "Actualizado"], avisar="siempre")])
    p = _abrir(abrir_ui, falso)
    _abrir_form(p)
    assert p.locator("#prog-form-tit").inner_text() == "Editar el programado"
    assert p.locator("#prog-f-url").inner_text() == "https://ejemplo.com/precios-1"
    assert p.locator("#prog-f-nombre").input_value() == "Precios 1"
    assert p.locator("#prog-f-tipo").input_value() == "diario"
    assert p.locator("#prog-f-hora").input_value() == "08:30"
    assert not p.locator("#prog-f-n").is_visible() and not p.locator("#prog-f-dia").is_visible()
    assert p.locator("#prog-f-avisar").input_value() == "siempre"
    assert p.locator("#prog-f-ignorar").input_value() == "Visitas:\nActualizado"
    assert not p.locator("#prog-f-quitar-caja").is_visible(), "sin webhook guardado no hay qué quitar"
    assert _oculto(p, "#prog-f-secretos") and _oculto(p, "#prog-f-error")
    p.locator("#prog-f-nombre").fill("  Lista de precios  ")
    p.locator("#prog-f-tipo").select_option("horas")
    assert p.locator("#prog-f-n").is_visible() and not p.locator("#prog-f-hora").is_visible()
    p.locator("#prog-f-n").fill("6")
    p.locator("#prog-f-avisar").select_option("nunca")
    p.locator("#prog-f-ignorar").fill("Visitas:\n\n   \nHora del servidor ")
    p.locator("#prog-f-guardar").click()
    p.wait_for_selector("#progModal", state="hidden")
    assert falso.pedidos("PUT") == [("PUT", _pid(1), {
        "nombre": "Lista de precios", "cada": {"tipo": "horas", "n": 6}, "avisar": "nunca",
        "ignorar": ["Visitas:", "Hora del servidor"]})]
    assert _nombres(p) == ["Lista de precios"] and _cadas(p) == ["cada 6 horas"]
    assert "Cambios guardados" in p.locator("#prog-aviso").inner_text()
    assert p.errores == []


@pytest.mark.browser
def test_un_dia_de_la_semana(abrir_ui):
    falso = Falso([_prog(1)])
    p = _abrir(abrir_ui, falso)
    _abrir_form(p)
    p.locator("#prog-f-tipo").select_option("semanal")
    assert p.locator("#prog-f-dia").is_visible() and p.locator("#prog-f-hora").is_visible()
    assert p.locator("#prog-f-dia option").all_inner_texts() == [
        "lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
    p.locator("#prog-f-dia").select_option("6")
    p.locator("#prog-f-hora").fill("21:05")
    p.locator("#prog-f-guardar").click()
    p.wait_for_selector("#progModal", state="hidden")
    assert falso.pedidos("PUT")[0][2]["cada"] == {"tipo": "semanal", "dia": 6, "hora": "21:05"}
    assert _cadas(p) == ["cada domingo a las 21:05"]


@pytest.mark.browser
def test_el_webhook_guardado_no_se_muestra_y_se_puede_cambiar_o_quitar(abrir_ui):
    falso = Falso([_prog(1, webhook=True)])
    p = _abrir(abrir_ui, falso)
    _abrir_form(p)
    assert p.locator("#prog-f-webhook").input_value() == ""
    assert "Ya hay uno guardado" in p.locator("#prog-f-webhook").get_attribute("placeholder")
    assert p.locator("#prog-f-quitar-caja").is_visible()
    p.locator("#prog-f-guardar").click()                                # sin tocarlo: no se manda
    p.wait_for_selector("#progModal", state="hidden")
    assert "webhook" not in falso.pedidos("PUT")[0][2]
    _abrir_form(p)
    p.locator("#prog-f-webhook").fill(" https://ganchos.ejemplo.com/t/abc ")
    p.locator("#prog-f-guardar").click()
    p.wait_for_selector("#progModal", state="hidden")
    assert falso.pedidos("PUT")[1][2]["webhook"] == "https://ganchos.ejemplo.com/t/abc"
    _abrir_form(p)                                                      # «quitar» y además una nueva: vale la nueva
    p.locator("#prog-f-quitar-caja").click()
    p.locator("#prog-f-webhook").fill("https://ganchos.ejemplo.com/t/otro")
    p.locator("#prog-f-guardar").click()
    p.wait_for_selector("#progModal", state="hidden")
    assert falso.pedidos("PUT")[2][2]["webhook"] == "https://ganchos.ejemplo.com/t/otro"
    _abrir_form(p)
    p.locator("#prog-f-quitar-caja").click()
    p.locator("#prog-f-guardar").click()
    p.wait_for_selector("#progModal", state="hidden")
    assert falso.pedidos("PUT")[3][2]["webhook"] == ""
    _abrir_form(p)
    assert not p.locator("#prog-f-quitar-caja").is_visible()
    assert p.locator("#prog-f-webhook").get_attribute("placeholder") == "https://"


@pytest.mark.browser
@pytest.mark.parametrize("campo,valor,dice", [
    ("nombre", "   ", "Ponele un nombre"),
    ("n", "0", "número entero"),
    ("n", "2.5", "número entero"),
    ("n", "", "número entero"),
])
def test_lo_que_falta_se_dice_sin_ir_al_servidor(abrir_ui, campo, valor, dice):
    falso = Falso([_prog(1, cada={"tipo": "horas", "n": 6})])
    p = _abrir(abrir_ui, falso)
    _abrir_form(p)
    p.locator(f"#prog-f-{campo}").fill(valor)
    p.locator("#prog-f-guardar").click()
    assert dice in p.locator("#prog-f-error").inner_text()
    assert p.locator("#progModal").is_visible() and falso.pedidos("PUT") == []


@pytest.mark.browser
def test_sin_hora_no_se_guarda(abrir_ui):
    falso = Falso([_prog(1)])
    p = _abrir(abrir_ui, falso)
    _abrir_form(p)
    p.locator("#prog-f-hora").fill("")
    p.locator("#prog-f-guardar").click()
    assert "Elegí la hora" in p.locator("#prog-f-error").inner_text()
    assert falso.pedidos("PUT") == []


@pytest.mark.browser
def test_lo_que_el_servidor_rechaza_se_muestra_en_el_formulario(abrir_ui):
    falso = Falso([_prog(1)], rechaza=(400, "El mínimo entre corridas es de 2 horas."))
    p = _abrir(abrir_ui, falso)
    _abrir_form(p)
    p.locator("#prog-f-guardar").click()
    p.wait_for_selector("#prog-f-error:not(.hidden)")
    assert p.locator("#prog-f-error").inner_text() == "El mínimo entre corridas es de 2 horas."
    assert p.locator("#progModal").is_visible() and p.locator("#prog-f-guardar").is_enabled()
    falso.rechaza = (500, "Internal Server Error")
    p.locator("#prog-f-guardar").click()
    p.wait_for_function("document.querySelector('#prog-f-error').innerText.includes('No se pudo guardar')")


@pytest.mark.browser
def test_el_formulario_se_cierra_con_cancelar_escape_y_la_cruz(abrir_ui):
    falso = Falso([_prog(1)])
    p = _abrir(abrir_ui, falso)
    for cerrar in (lambda: p.locator("#prog-f-cancelar").click(),
                   lambda: p.keyboard.press("Escape"),
                   lambda: p.locator("#prog-form-cerrar").click()):
        _abrir_form(p)
        assert p.evaluate("document.activeElement.id") == "prog-f-nombre"
        cerrar()
        p.wait_for_selector("#progModal", state="hidden")
    assert falso.pedidos("PUT") == []


# --------------------------------------------------------------------------- desde el historial
def _abrir_historial(abrir_ui, falso, **kw):
    p = abrir_ui("#/historial", antes=falso, **kw)
    p.wait_for_selector("#hist-tabla .paginador")
    return p


@pytest.mark.browser
def test_programar_un_trabajo_del_historial(abrir_ui):
    falso = Falso([], historial=[_guardado(1)])
    p = _abrir_historial(abrir_ui, falso)
    acciones = p.locator("#hist-tabla tbody tr >> nth=0").locator("[data-hist]").evaluate_all(
        "els => els.map(e => e.dataset.hist)")
    assert acciones == ["ver", "bajar", "relanzar", "programar", "borrar"]
    boton = p.locator('#hist-tabla [data-hist="programar"]')
    assert boton.get_attribute("aria-label") == "Programar este trabajo"
    boton.click()
    p.wait_for_selector("#progModal:not(.hidden)")
    assert p.locator("#prog-form-tit").inner_text() == "Programar este trabajo"
    assert p.locator("#prog-f-url").inner_text() == "https://ejemplo.com/nota-1"
    assert p.locator("#prog-f-nombre").input_value() == "ejemplo.com/nota-1"
    assert p.locator("#prog-f-tipo").input_value() == "diario"
    assert p.locator("#prog-f-hora").input_value() == "08:00"
    assert p.locator("#prog-f-avisar").input_value() == "cambio"
    assert _oculto(p, "#prog-f-secretos") and not p.locator("#prog-f-quitar-caja").is_visible()
    p.locator("#prog-f-webhook").fill("https://ganchos.ejemplo.com/t/abc")
    p.locator("#prog-f-guardar").click()
    p.wait_for_function("location.hash === '#/programados'")
    assert falso.pedidos("POST") == [("POST", "", {
        "nombre": "ejemplo.com/nota-1", "cada": {"tipo": "diario", "hora": "08:00"}, "avisar": "cambio",
        "ignorar": [], "webhook": "https://ganchos.ejemplo.com/t/abc",
        "pedido": {"url": "https://ejemplo.com/nota-1", "privacy_mode": "directo",
                   "output_format": "markdown", "tier_hint": 3}})]
    p.wait_for_selector("#prog-tabla .paginador")
    assert _nombres(p) == ["ejemplo.com/nota-1"] and _celdas(p, 3) == ["—"]
    assert "Programado guardado" in p.locator("#prog-aviso").inner_text()
    assert _oculto(p, "#progModal")
    assert p.errores == []


@pytest.mark.browser
def test_quien_no_puede_programar_no_tiene_el_boton_en_el_historial(abrir_ui):
    for falso in (Falso([], historial=[_guardado(1)], programar=0),
                  Falso([], historial=[_guardado(1)], falta="clave")):
        p = _abrir_historial(abrir_ui, falso)
        assert p.locator("#hist-tabla [data-hist]").count() == 4
        assert p.locator('#hist-tabla [data-hist="programar"]').count() == 0


@pytest.mark.browser
def test_si_el_trabajo_llevaba_secretos_se_avisa_que_va_a_correr_sin_ellos(abrir_ui):
    falso = Falso([], historial=[_guardado(1, secretos=["cookies", "proxy"])])
    p = _abrir_historial(abrir_ui, falso)
    p.locator('#hist-tabla [data-hist="programar"]').click()
    p.wait_for_selector("#progModal:not(.hidden)")
    aviso = p.locator("#prog-f-secretos").inner_text()
    assert "las cookies, el proxy" in aviso and "sin ello" in aviso
    assert p.locator("#prog-f-guardar").is_enabled()


@pytest.mark.browser
def test_las_acciones_con_textos_secretos_no_se_pueden_programar(abrir_ui):
    falso = Falso([], historial=[_guardado(1, secretos=["actions"])])
    p = _abrir_historial(abrir_ui, falso)
    p.locator('#hist-tabla [data-hist="programar"]').click()
    p.wait_for_selector("#progModal:not(.hidden)")
    assert "no se pueden programar" in p.locator("#prog-f-secretos").inner_text()
    assert p.locator("#prog-f-guardar").is_disabled()
    p.locator("#prog-f-nombre").press("Enter")                           # tampoco con Enter
    p.wait_for_timeout(200)
    assert falso.pedidos("POST") == [] and p.locator("#progModal").is_visible()
    # Y al abrir otro, el botón vuelve a servir.
    p.locator("#prog-f-cancelar").click()
    falso.historial[0]["secretos"] = []
    p.evaluate("irA('novedades')")
    p.evaluate("irA('historial')")
    p.wait_for_selector("#hist-tabla .paginador")
    p.locator('#hist-tabla [data-hist="programar"]').click()
    assert p.locator("#prog-f-guardar").is_enabled()


@pytest.mark.browser
def test_si_el_servidor_no_lo_acepta_el_formulario_queda_abierto_en_el_historial(abrir_ui):
    falso = Falso([], historial=[_guardado(1)], rechaza=(403, "Tu rol 'angel' admite hasta 10 programados."))
    p = _abrir_historial(abrir_ui, falso)
    p.locator('#hist-tabla [data-hist="programar"]').click()
    p.locator("#prog-f-guardar").click()
    p.wait_for_selector("#prog-f-error:not(.hidden)")
    assert "admite hasta 10" in p.locator("#prog-f-error").inner_text()
    assert p.evaluate("location.hash") == "#/historial" and p.locator("#progModal").is_visible()


# --------------------------------------------------------------------------- pantalla, idioma, salir
@pytest.mark.browser
def test_en_una_pantalla_angosta_la_pagina_no_se_desborda(abrir_ui):
    falso = Falso([_prog(i) for i in range(1, 6)], corridas={_pid(5): CORRIDAS})
    p = _abrir(abrir_ui, falso, ancho=390)
    assert p.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    assert p.locator("#prog-tabla .tabla-scroll").is_visible()
    _accion(p, "corridas").scroll_into_view_if_needed()
    _accion(p, "corridas").click()
    p.wait_for_selector("#prog-corridas:not(.hidden) .paginador")
    assert p.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    _accion(p, "editar").scroll_into_view_if_needed()
    _accion(p, "editar").click()
    p.wait_for_selector("#progModal:not(.hidden)")
    # Quieta: mientras entra es más chica, y tapaba que al final se salía por la derecha.
    p.wait_for_function("!document.querySelector('#progModal .modal-card').getAnimations().length")
    caja = p.locator("#progModal .modal-card").bounding_box()
    assert abs(caja["x"] - (390 - caja["x"] - caja["width"])) < 1, "centrada"
    assert caja["x"] >= 0 and caja["x"] + caja["width"] <= 390
    assert p.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    p.locator("#prog-f-guardar").scroll_into_view_if_needed()
    assert p.locator("#prog-f-guardar").is_visible()


@pytest.mark.browser
def test_cambiar_de_idioma_traduce_la_tabla_las_corridas_y_el_numero(abrir_ui):
    falso = Falso([_prog(1, cada={"tipo": "semanal", "dia": 0, "hora": "09:00"}, sin_ver=1), _prog(2, sin_ver=1)],
                  corridas={_pid(1): CORRIDAS})
    p = _abrir(abrir_ui, falso)
    p.locator("#prog-tabla .tabla-filtro").fill("precios")
    _accion(p, "corridas").click()
    p.wait_for_selector("#prog-corridas:not(.hidden) .paginador")
    p.evaluate("() => { I18N.setLang('en'); reapplyI18n(); }")
    assert _encabezados(p)[:2] == ["Name", "Next run"]
    assert _cadas(p) == ["every Monday at 09:00", "every day at 08:30"]
    assert _celdas(p, 5) == ["active", "active"]
    assert p.locator("#prog-resumen").inner_text() == "2 of 10 scheduled jobs · minimum between runs: 1 h"
    assert _accion(p, "correr").get_attribute("aria-label") == "Run now"
    assert p.locator("#prog-corridas-tit").inner_text() == "Runs of Precios 1"
    assert _celdas(p, 3, "#prog-corridas-tabla")[:2] == ["new: 2 · changed: 1 (precio, stock)",
                                                         "lines added: 3 · lines removed: 1"]
    assert p.locator("#prog-num").get_attribute("aria-label") == "Unseen changes: 1"
    assert p.locator("#prog-tabla .tabla-filtro").input_value() == "precios"     # no se rearma
    p.locator("#prog-tabla .tabla-filtro").fill("monday")                         # y se filtra en inglés
    assert _nombres(p) == ["Precios 1"]


@pytest.mark.browser
def test_al_salir_no_queda_nada_del_que_estaba(abrir_ui):
    falso = Falso([_prog(1, sin_ver=2), _prog(2, sin_ver=3)], corridas={_pid(1): CORRIDAS, _pid(2): CORRIDAS})
    p = _abrir(abrir_ui, falso)
    _accion(p, "corridas").click()
    p.wait_for_selector("#prog-corridas:not(.hidden) .paginador")
    assert not _oculto(p, "#prog-num")                      # queda el otro sin mirar
    p.evaluate("progOlvidar()")
    assert p.locator("#prog-tabla tbody tr td.tabla-vacio").count() == 1
    assert _oculto(p, "#prog-corridas") and _oculto(p, "#prog-num")


@pytest.mark.browser
def test_al_cerrar_la_sesion_la_pantalla_se_vacia(abrir_ui):
    falso = Falso([_prog(1, sin_ver=2)], corridas={_pid(1): CORRIDAS})

    def antes(pagina):
        falso(pagina)
        pagina.route("**/api/logout", lambda r: r.fulfill(json={}))

    p = abrir_ui("#/programados", antes=antes)
    p.wait_for_selector("#prog-tabla .paginador")
    _accion(p, "corridas").click()
    p.wait_for_selector("#prog-corridas:not(.hidden) .paginador")
    p.evaluate("document.getElementById('logoutBtn').click()")      # en modo abierto el botón no se ve
    p.wait_for_selector("#gate:not(.hidden)")
    assert p.locator("#prog-tabla tbody tr td.tabla-vacio").count() == 1
    assert _oculto(p, "#prog-corridas") and _oculto(p, "#prog-num")
    assert p.locator("#prog-corridas-tabla tbody tr td.tabla-vacio").count() == 1
    assert p.locator("#prog-resumen").text_content() == "" and _oculto(p, "#prog-aviso")


@pytest.mark.browser
@pytest.mark.parametrize("tema", ["light", "dark"])
def test_el_numero_del_menu_se_lee_en_los_dos_temas(abrir_ui, tema):
    p = _abrir(abrir_ui, Falso([_prog(1, sin_ver=5)]))
    p.evaluate("(t) => document.documentElement.setAttribute('data-theme', t)", tema)
    colores = p.evaluate("""() => { const e = getComputedStyle(document.querySelector('#prog-num'));
                                  return [e.color, e.backgroundColor]; }""")

    def _luz(color: str) -> float:
        r, g, b = (int(x) / 255 for x in re.findall(r"\d+", color)[:3])
        lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in (r, g, b)]
        return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]

    claro, oscuro = sorted((_luz(colores[0]), _luz(colores[1])), reverse=True)
    assert (claro + 0.05) / (oscuro + 0.05) >= 4, colores


# --------------------------------------------------------------------------- lo que pasa a destiempo
def _esperar(p, que, veces: int = 100):
    """Espera a que `que()` sea cierto (en tiempo de verdad: el reloj de la página puede ser de mentira)."""
    for _ in range(veces):
        if que():
            return
        p.wait_for_timeout(100)
    raise AssertionError("no pasó lo que se esperaba")


@pytest.mark.browser
def test_una_lista_vieja_no_pisa_lo_que_se_acaba_de_hacer(abrir_ui):
    """Pausar justo con una consulta en viaje: cuando llega esa respuesta, de antes de pausar,
    no vuelve a mostrarlo activo."""
    falso = Falso([_prog(1, en_curso=True)], termina=False)
    p = _abrir(abrir_ui, falso)
    falso.retener_lista = True
    _esperar(p, lambda: falso.retenidas)                 # el sondeo salió y la respuesta no llega
    _accion(p, "pausar").click()
    p.wait_for_selector('#prog-tabla [data-prog="reanudar"]')
    falso.retener_lista = False
    falso.soltar()                                       # ahora llega: dice que estaba activo
    p.wait_for_timeout(600)
    assert _accion(p, "reanudar").count() == 1 and _celdas(p, 2) == ["—"]
    antes = len(falso.pedidos("GET"))
    _esperar(p, lambda: len(falso.pedidos("GET")) > antes)      # y se sigue mirando
    assert _accion(p, "reanudar").count() == 1
    assert p.errores == []


@pytest.mark.browser
def test_las_corridas_de_uno_no_aparecen_en_el_panel_de_otro(abrir_ui):
    """Clic en las corridas de uno (lento) y enseguida en las de otro: queda el último pedido."""
    falso = Falso([_prog(2), _prog(1)], corridas={_pid(2): CORRIDAS, _pid(1): CORRIDAS[:1]})
    p = _abrir(abrir_ui, falso)
    falso.retener = lambda pedido: pedido.url.endswith(f"{_pid(2)}/corridas")
    _accion(p, "corridas", 0).click()
    _esperar(p, lambda: falso.retenidas)
    _accion(p, "corridas", 1).click()
    p.wait_for_selector("#prog-corridas:not(.hidden) .paginador")
    falso.retener = None
    falso.soltar()
    p.wait_for_timeout(500)
    assert p.locator("#prog-corridas-tit").inner_text() == "Corridas de Precios 1"
    assert len(_celdas(p, 1, "#prog-corridas-tabla")) == 1


@pytest.mark.browser
def test_guardar_y_cerrar_antes_de_la_respuesta_igual_muestra_lo_guardado(abrir_ui):
    falso = Falso([_prog(1)])
    p = _abrir(abrir_ui, falso)
    _abrir_form(p)
    p.locator("#prog-f-nombre").fill("Nombre nuevo")
    falso.retener = lambda pedido: pedido.method == "PUT"
    p.locator("#prog-f-guardar").click()
    _esperar(p, lambda: falso.retenidas)
    p.keyboard.press("Escape")
    p.wait_for_selector("#progModal", state="hidden")
    falso.retener = None
    falso.soltar()
    p.wait_for_function("document.querySelector('#prog-tabla .prog-nombre').innerText === 'Nombre nuevo'")
    assert "guardados" in p.locator("#prog-aviso").inner_text()
    assert p.locator("#prog-f-error").text_content() == "" and p.errores == []


@pytest.mark.browser
def test_un_guardado_lento_no_cierra_el_formulario_de_otro(abrir_ui):
    falso = Falso([_prog(2), _prog(1)])
    p = _abrir(abrir_ui, falso)
    _abrir_form(p, 0)
    p.locator("#prog-f-nombre").fill("El primero, guardado")
    falso.retener = lambda pedido: pedido.method == "PUT"
    p.locator("#prog-f-guardar").click()
    _esperar(p, lambda: falso.retenidas)
    p.keyboard.press("Escape")
    _abrir_form(p, 1)
    p.locator("#prog-f-nombre").fill("El segundo, a medias")
    falso.retener = None
    falso.soltar()
    p.wait_for_function("document.querySelector('#prog-tabla .prog-nombre').innerText === 'El primero, guardado'")
    assert p.locator("#progModal").is_visible()
    assert p.locator("#prog-f-nombre").input_value() == "El segundo, a medias"
    assert p.locator("#prog-f-guardar").is_enabled() and _oculto(p, "#prog-f-error")


@pytest.mark.browser
def test_si_el_guardado_lento_falla_el_error_no_cae_en_el_formulario_de_otro(abrir_ui):
    falso = Falso([_prog(2), _prog(1)])
    p = _abrir(abrir_ui, falso)
    _abrir_form(p, 0)
    p.locator("#prog-f-nombre").fill("El primero")
    falso.retener = lambda pedido: pedido.method == "PUT"
    p.locator("#prog-f-guardar").click()
    _esperar(p, lambda: falso.retenidas)
    p.keyboard.press("Escape")
    _abrir_form(p, 1)
    p.locator("#prog-f-nombre").fill("El segundo, a medias")
    falso.retener = None
    falso.rechaza = (400, "Ya tenés otro con ese nombre.")
    falso.soltar()
    p.wait_for_selector("#prog-aviso:not(.hidden)")
    assert "Ya tenés otro con ese nombre." in p.locator("#prog-aviso").inner_text()
    assert p.locator("#progModal").is_visible() and _oculto(p, "#prog-f-error")
    assert p.locator("#prog-f-nombre").input_value() == "El segundo, a medias"


# --------------------------------------------------------------------------- enterarse solo
def _con_reloj(falso):
    def antes(pagina):
        pagina.clock.install()
        falso(pagina)
    return antes


@pytest.mark.browser
def test_la_pantalla_se_entera_de_una_corrida_que_arranco_sola(abrir_ui):
    """Nadie apretó nada: la corrida arrancó por horario. Con la pantalla abierta, se ve."""
    falso = Falso([_prog(1)], termina=False)
    p = _abrir(abrir_ui, _con_reloj(falso))
    assert _celdas(p, 5) == ["activo"]
    falso.filas[0]["en_curso"] = True
    p.clock.fast_forward(31_000)
    p.wait_for_function("document.querySelector('#prog-tabla tbody td:nth-child(5)').innerText === 'corriendo'")
    assert p.errores == []


@pytest.mark.browser
def test_el_numero_del_menu_se_actualiza_estando_en_otra_vista(abrir_ui):
    falso = Falso([_prog(1)])
    p = abrir_ui("", antes=_con_reloj(falso))
    p.wait_for_function("typeof SESION !== 'undefined' && SESION !== null")
    _esperar(p, lambda: ("GET", "novedades", None) in falso.llamadas)
    assert _oculto(p, "#prog-num")
    falso.filas[0]["sin_ver"] = 3
    p.clock.fast_forward(61_000)
    p.wait_for_function("document.getElementById('prog-num').textContent === '3'")


@pytest.mark.browser
def test_si_el_servidor_no_contesta_se_reintenta_cada_vez_mas_espaciado(abrir_ui):
    falso = Falso([_prog(1, en_curso=True)], termina=False)
    p = _abrir(abrir_ui, _con_reloj(falso))

    def listas() -> int:
        return len([ll for ll in falso.pedidos("GET") if ll[1] == ""])

    falso.roto = True
    uno = listas()
    p.clock.fast_forward(4_100)                          # el sondeo de siempre: falla
    _esperar(p, lambda: listas() == uno + 1)
    p.wait_for_timeout(300)
    assert _celdas(p, 5) == ["corriendo"], "un sondeo que falla no borra lo que se ve"
    p.clock.fast_forward(4_100)                          # el reintento no es a los 4 segundos
    p.wait_for_timeout(400)
    assert listas() == uno + 1
    p.clock.fast_forward(4_100)                          # sino a los 8
    _esperar(p, lambda: listas() == uno + 2)
    falso.roto = False                                   # volvió: se sigue como siempre
    p.clock.fast_forward(16_100)
    _esperar(p, lambda: listas() == uno + 3)
    p.wait_for_timeout(300)
    p.clock.fast_forward(4_100)
    _esperar(p, lambda: listas() == uno + 4)


@pytest.mark.browser
def test_la_espera_entre_reintentos_no_pasa_de_medio_minuto(abrir_ui):
    """Con el servidor caído un rato largo, se sigue probando cada 30 segundos, no cada vez
    más lejos (si no, cuando vuelve, la pantalla tardaría minutos en enterarse)."""
    falso = Falso([_prog(1, en_curso=True)], termina=False)
    p = _abrir(abrir_ui, _con_reloj(falso))
    falso.roto = True
    for espera in (4_100, 8_100, 16_100, 32_100):        # cuatro fallos (el cuarto, con o sin tope)
        antes = len(falso.pedidos("GET"))
        p.clock.fast_forward(espera)
        _esperar(p, lambda antes=antes: len(falso.pedidos("GET")) > antes)
        p.wait_for_timeout(200)
    antes = len(falso.pedidos("GET"))
    p.clock.fast_forward(30_100)                         # sin tope serían 64 segundos
    _esperar(p, lambda: len(falso.pedidos("GET")) > antes)


@pytest.mark.browser
def test_tres_consultas_fallidas_seguidas_se_avisan(abrir_ui):
    falso = Falso([_prog(1, en_curso=True)], termina=False)
    p = _abrir(abrir_ui, _con_reloj(falso))
    falso.roto = True
    for n, espera in enumerate((4_100, 8_100, 16_100)):
        antes = len(falso.pedidos("GET"))
        p.clock.fast_forward(espera)
        _esperar(p, lambda antes=antes: len(falso.pedidos("GET")) > antes)
        p.wait_for_timeout(300)
        assert _oculto(p, "#prog-aviso") is (n < 2)
    assert "No se pudieron cargar" in p.locator("#prog-aviso").inner_text()
    assert _celdas(p, 5) == ["corriendo"]
    falso.roto = False                                   # cuando vuelve, el aviso se va
    antes = len(falso.pedidos("GET"))
    p.clock.fast_forward(30_100)
    _esperar(p, lambda: len(falso.pedidos("GET")) > antes)
    p.wait_for_function("document.getElementById('prog-aviso').classList.contains('hidden')")


@pytest.mark.browser
@pytest.mark.parametrize("codigo", [401, 403])
def test_si_la_sesion_se_vencio_se_deja_de_consultar_y_se_avisa(abrir_ui, codigo):
    falso = Falso([_prog(1, en_curso=True)], termina=False)
    p = _abrir(abrir_ui, _con_reloj(falso))
    falso.roto = codigo
    antes = len(falso.pedidos("GET"))
    p.clock.fast_forward(4_100)
    _esperar(p, lambda: len(falso.pedidos("GET")) == antes + 1)
    p.wait_for_selector("#prog-aviso:not(.hidden)")
    p.clock.fast_forward(120_000)
    p.wait_for_timeout(500)
    assert len(falso.pedidos("GET")) == antes + 1


@pytest.mark.browser
def test_una_carga_que_fallo_se_reintenta_sola(abrir_ui):
    falso = Falso([_prog(1)], roto=True)
    p = _abrir(abrir_ui, _con_reloj(falso))
    assert "No se pudieron cargar" in p.locator("#prog-aviso").inner_text()
    falso.roto = False
    p.clock.fast_forward(8_100)
    p.wait_for_selector("#prog-tabla .prog-nombre")
    assert _nombres(p) == ["Precios 1"] and _oculto(p, "#prog-aviso")


@pytest.mark.browser
def test_con_las_corridas_abiertas_la_que_termina_aparece_sola(abrir_ui):
    falso = Falso([_prog(1)], corridas={_pid(1): CORRIDAS[-1:]}, termina=False)
    p = _abrir(abrir_ui, falso)
    _accion(p, "corridas").click()
    p.wait_for_selector("#prog-corridas:not(.hidden) .paginador")
    assert len(_celdas(p, 1, "#prog-corridas-tabla")) == 1
    _accion(p, "correr").click()
    p.wait_for_function("document.querySelector('#prog-tabla tbody td:nth-child(5)').innerText === 'corriendo'")
    fila = falso.filas[0]                                # la corrida terminó, y cambió algo
    fila.update(en_curso=False, ultima_en=fila["ultima_en"] + 600, sin_ver=1)
    falso.corridas[_pid(1)] = [_corrida(9, cambio=True, nuevos=1), *CORRIDAS[-1:]]
    p.wait_for_function("document.querySelectorAll('#prog-corridas-tabla tbody tr').length === 2", timeout=15_000)
    p.wait_for_function("document.getElementById('prog-num').classList.contains('hidden')")     # la está mirando
    assert p.errores == []


@pytest.mark.browser
def test_si_nada_cambio_la_tabla_no_se_rehace(abrir_ui):
    """Mientras algo corre se consulta cada 4 segundos: quien anda con el teclado no pierde el foco."""
    falso = Falso([_prog(1, en_curso=True)], termina=False)
    p = _abrir(abrir_ui, falso)
    p.evaluate("""() => { const b = document.querySelector('#prog-tabla [data-prog="editar"]');
                          b.dataset.marca = "1"; b.focus(); }""")
    antes = len(falso.pedidos("GET"))
    _esperar(p, lambda: len(falso.pedidos("GET")) > antes)
    p.wait_for_timeout(400)
    assert p.evaluate("document.activeElement.dataset.marca") == "1"


# --------------------------------------------------------------------------- más cuidados
@pytest.mark.browser
def test_lo_que_ya_no_existe_se_va_de_la_tabla(abrir_ui):
    """Se borró desde otra pestaña: al tocarlo se avisa, y la fila no queda de fantasma."""
    falso = Falso([_prog(2), _prog(1)], corridas={_pid(2): CORRIDAS})
    p = _abrir(abrir_ui, falso)
    _accion(p, "corridas", 0).click()
    p.wait_for_selector("#prog-corridas:not(.hidden) .paginador")
    del falso.filas[0]
    _accion(p, "pausar", 0).click()
    p.wait_for_function("document.querySelectorAll('#prog-tabla .prog-nombre').length === 1")
    assert _nombres(p) == ["Precios 1"] and "ya no existe" in p.locator("#prog-aviso").inner_text()
    assert _oculto(p, "#prog-corridas")


@pytest.mark.browser
def test_un_doble_clic_no_lo_lanza_dos_veces(abrir_ui):
    falso = Falso([_prog(1)], termina=False)
    p = _abrir(abrir_ui, falso)
    _accion(p, "correr").dblclick()
    p.wait_for_function("document.querySelector('#prog-tabla tbody td:nth-child(5)').innerText === 'corriendo'")
    p.wait_for_timeout(300)
    assert len([ll for ll in falso.pedidos("POST") if ll[1].endswith("/correr")]) == 1
    assert "en la cola" in p.locator("#prog-aviso").inner_text()


@pytest.mark.browser
def test_un_doble_clic_en_pausar_no_lo_reanuda(abrir_ui):
    falso = Falso([_prog(1)])
    p = _abrir(abrir_ui, falso)
    _accion(p, "pausar").dblclick()
    p.wait_for_selector('#prog-tabla [data-prog="reanudar"]')
    p.wait_for_timeout(300)
    assert [ll[2] for ll in falso.pedidos("PUT")] == [{"activo": False}]


@pytest.mark.browser
def test_un_doble_clic_no_cuenta_aunque_la_respuesta_llegue_entre_los_dos(abrir_ui):
    """El primer clic pausa y la respuesta vuelve enseguida: en el mismo lugar ahora está
    «Reanudar». El segundo clic del doble clic cae ahí, y no tiene que reanudarlo."""
    falso = Falso([_prog(1)])
    p = _abrir(abrir_ui, falso)
    caja = _accion(p, "pausar").bounding_box()
    x, y = caja["x"] + caja["width"] / 2, caja["y"] + caja["height"] / 2
    p.mouse.click(x, y)
    p.wait_for_selector('#prog-tabla [data-prog="reanudar"]')
    p.mouse.down(click_count=2)                          # el segundo clic de un doble clic
    p.mouse.up(click_count=2)
    p.wait_for_timeout(400)
    assert [ll[2] for ll in falso.pedidos("PUT")] == [{"activo": False}]
    assert _accion(p, "reanudar").count() == 1


@pytest.mark.browser
def test_otro_clic_con_el_pedido_en_viaje_no_manda_otro(abrir_ui):
    falso = Falso([_prog(1)], termina=False)
    p = _abrir(abrir_ui, falso)
    falso.retener = lambda pedido: pedido.url.endswith("/correr")
    _accion(p, "correr").click()
    _esperar(p, lambda: falso.retenidas)
    if _accion(p, "correr").count():
        _accion(p, "correr").click(force=True)           # dos clics sueltos, no un doble clic
    p.wait_for_timeout(300)
    falso.retener = None
    falso.soltar()
    p.wait_for_function("document.querySelector('#prog-tabla tbody td:nth-child(5)').innerText === 'corriendo'")
    p.wait_for_timeout(300)
    assert len([ll for ll in falso.pedidos("POST") if ll[1].endswith("/correr")]) == 1


@pytest.mark.browser
@pytest.mark.parametrize("desde", ["#prog-f-nombre", "#prog-form-tit"])
def test_seleccionar_texto_arrastrando_no_cierra_el_formulario(abrir_ui, desde):
    p = _abrir(abrir_ui, Falso([_prog(1)]))
    _abrir_form(p)
    caja = p.locator(desde).bounding_box()
    p.mouse.move(caja["x"] + caja["width"] - 10, caja["y"] + caja["height"] / 2)
    p.mouse.down()
    p.mouse.move(6, 6, steps=4)                          # se suelta afuera de la tarjeta, sobre el fondo
    p.mouse.up()
    p.wait_for_timeout(200)
    assert p.locator("#progModal").is_visible()
    p.mouse.click(6, 6)                                  # un clic de verdad en el fondo sí lo cierra
    p.wait_for_selector("#progModal", state="hidden")


@pytest.mark.browser
def test_un_nombre_con_signos_raros_sale_tal_cual(abrir_ui):
    nombre = "Precio $& oferta $1 $$"
    falso = Falso([_prog(1, nombre=nombre)], corridas={_pid(1): CORRIDAS})
    p = _abrir(abrir_ui, falso)
    _accion(p, "corridas").click()
    p.wait_for_selector("#prog-corridas:not(.hidden) .paginador")
    assert p.locator("#prog-corridas-tit").inner_text() == "Corridas de " + nombre
    _accion(p, "borrar").click()
    p.wait_for_selector("#warnmodal:not(.hidden)")
    assert nombre in p.locator("#warn-body").inner_text()


@pytest.mark.browser
def test_el_cartel_de_lo_que_falta_tambien_cambia_de_idioma(abrir_ui):
    p = _abrir(abrir_ui, Falso(falta="clave"))
    en_castellano = p.locator("#prog-falta").inner_text()
    p.evaluate("() => { I18N.setLang('en'); reapplyI18n(); }")
    en_ingles = p.locator("#prog-falta").inner_text()
    assert "SECRET_KEY" in en_ingles and en_ingles != en_castellano


def test_en_portugues_el_dia_de_la_semana_no_lleva_articulo_que_no_concuerda(textos):
    """«toda sábado» está mal; la frase tiene que servir para cualquier día."""
    assert not textos["pt"]["prog.cada.semanal"].startswith("toda {dia}")
    assert "{dia}" in textos["pt"]["prog.cada.semanal"] and "{hora}" in textos["pt"]["prog.cada.semanal"]
