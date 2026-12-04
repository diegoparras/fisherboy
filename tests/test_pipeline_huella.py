"""La huella dentro del pipeline: sólo para los trabajos de un programado, y antes de anonimizar.

Lo que se cuida: que la anonimización (cuyos marcadores pueden cambiar de una corrida a otra)
no haga parecer cambiado lo que no cambió, que cada tipo de trabajo deje su huella, que un
trabajo común no cargue con nada, y que la huella no salga por ningún lado.
"""
from __future__ import annotations

import json

import pytest

from app.fetchers.base import FetchResult
from app.huella import comparar, huella_de
from app.models import OutputFormat, PrivacyMode, Rol, Sobre
from app.pipeline import PipelineDeps, build_default_deps, process_job
from app.privacy.anonimal_client import AnonimalError
from tests.conftest import make_settings

S = "clave-de-prueba"
TEXTO = "# Precios\nPan 100 de juan@mail.com\nLeche 200"


def _sobre(programado: dict | None = None, **kw) -> Sobre:
    base = dict(job_id="h1", source_url="https://1.1.1.1/a", privacy_mode=PrivacyMode.OPACO, rol=Rol.DIOS)
    base.update(kw)
    sobre = Sobre(**base)
    if programado is not None:
        sobre.meta["programado"] = {"id": "p1", "huella": None, "ignorar": [], "avisar": "cambio",
                                    **programado}
    return sobre


def _pagina(texto: str) -> FetchResult:
    return FetchResult(url="https://1.1.1.1/a", status_code=200, content=texto.encode(), text=texto,
                       content_type="text/html", tier=0)


def _deps(texto: str = TEXTO, *, marcador: str = "«EMAIL_1»", secreto: str = S, **over) -> PipelineDeps:
    d = dict(
        fetch=lambda url, tier_hint=None: _pagina(texto),
        extract=lambda html, url: html,
        anonymize_opaco=lambda md: (md.replace("juan@mail.com", marcador), 1),
        huella_secreto=secreto,
    )
    d.update(over)
    return PipelineDeps(**d)


# --------------------------------------------------------------------------- texto
def test_un_trabajo_programado_sale_con_su_huella():
    out = process_job(_sobre({}), _deps())
    assert out.status.value == "ok"
    assert out.meta["huella"] == huella_de(S, texto=TEXTO)


def test_la_huella_se_saca_antes_de_anonimizar():
    """Mismo contenido, distinto marcador del anonimizador: no cambió nada."""
    una = process_job(_sobre({}), _deps(marcador="«EMAIL_1»"))
    otra = process_job(_sobre({}), _deps(marcador="«EMAIL_7»"))
    assert una.content_md != otra.content_md               # lo anonimizado sí salió distinto
    assert comparar(una.meta["huella"], otra.meta["huella"])["cambio"] is False
    # Y un cambio de verdad se ve.
    cambiada = process_job(_sobre({}), _deps(TEXTO.replace("Pan 100", "Pan 120")))
    assert comparar(una.meta["huella"], cambiada.meta["huella"])["cambio"] is True


def test_en_la_huella_no_viaja_el_contenido():
    out = process_job(_sobre({}), _deps())
    volcado = json.dumps(out.meta["huella"], ensure_ascii=False)
    for palabra in ("Precios", "Pan", "juan", "mail", "Leche"):
        assert palabra not in volcado


def test_lo_que_se_pidio_ignorar_llega_a_la_huella():
    antes = process_job(_sobre({"ignorar": ["leche"]}), _deps())
    ahora = process_job(_sobre({"ignorar": ["leche"]}), _deps(TEXTO.replace("Leche 200", "Leche 999")))
    assert comparar(antes.meta["huella"], ahora.meta["huella"])["cambio"] is False


def test_un_trabajo_comun_no_carga_con_la_huella():
    out = process_job(_sobre(), _deps())
    assert out.status.value == "ok"
    assert "huella" not in out.meta


@pytest.mark.parametrize("programado", ["p1", ["p1"], 1, True])
def test_un_programado_mal_armado_no_rompe_el_trabajo(programado):
    sobre = _sobre()
    sobre.meta["programado"] = programado
    out = process_job(sobre, _deps())
    assert out.status.value == "ok" and "huella" not in out.meta


def test_sin_clave_el_trabajo_sale_igual_y_sin_huella():
    out = process_job(_sobre({}), _deps(secreto=""))
    assert out.status.value == "ok"
    assert "huella" not in out.meta


def test_si_la_huella_falla_el_trabajo_sale_igual(monkeypatch):
    def _rota(*a, **k):
        raise RuntimeError("no se pudo")

    monkeypatch.setattr("app.pipeline.huella_de", _rota)
    out = process_job(_sobre({}), _deps())
    assert out.status.value == "ok" and out.content_md
    assert "huella" not in out.meta


def test_en_directo_tambien_hay_huella():
    out = process_job(_sobre({}, privacy_mode=PrivacyMode.DIRECTO), _deps())
    assert out.meta["huella"] == huella_de(S, texto=TEXTO)


def test_con_salida_json_la_huella_es_de_la_fuente_y_no_de_lo_que_dijo_el_modelo():
    """El modelo puede redactar distinto dos veces lo mismo: se compara lo que se trajo."""
    def _corrida(respuesta: str, texto: str = TEXTO) -> Sobre:
        sobre = _sobre({}, output_format=OutputFormat.JSON)
        sobre.meta["extract_schema"] = {"type": "object"}
        return process_job(sobre, _deps(texto, llm_complete=lambda s, u: respuesta))

    una, otra = _corrida('{"pan": 100}'), _corrida('{"precio_pan": "100"}')
    assert una.status.value == otra.status.value == "ok"
    assert una.meta["huella"] == otra.meta["huella"] == huella_de(S, texto=TEXTO)
    cambiada = _corrida('{"pan": 100}', TEXTO.replace("Pan 100", "Pan 120"))
    assert comparar(una.meta["huella"], cambiada.meta["huella"])["cambio"] is True


# --------------------------------------------------------------------------- registros
EPS = [{"url": "https://api.x.com/items", "status": 200, "content_type": "application/json", "bytes": 90,
        "json": {"results": [{"name": "juan@mail.com", "price": 10, "permalink": "https://x.com/a"},
                             {"name": "Leche", "price": 20, "permalink": "https://x.com/b"}]}}]


def _captura(eps=EPS, **k) -> Sobre:
    sobre = _sobre({}, **k)
    sobre.meta["capture_api"] = True
    return process_job(sobre, _deps(capture=lambda u, tier_hint=None, **kw: eps))


def test_la_captura_de_api_deja_una_huella_por_registros_y_antes_de_anonimizar():
    opaco, directo = _captura(), _captura(privacy_mode=PrivacyMode.DIRECTO)
    assert opaco.meta["huella"]["tipo"] == "registros" and len(opaco.meta["huella"]["r"]) == 2
    # Sólo los registros: lo demás que devuelve la página cambia en cada visita y sería ruido.
    assert "l" not in opaco.meta["huella"]
    # La misma en opaco y en directo: se calculó con los datos crudos, no con los enmascarados.
    assert opaco.meta["huella"] == directo.meta["huella"]
    otro_precio = json.loads(json.dumps(EPS).replace('"price": 20', '"price": 25'))
    cambio = comparar(opaco.meta["huella"], _captura(otro_precio).meta["huella"])
    assert (cambio["cambiaron"], cambio["campos"]) == (1, ["price"])


def test_una_captura_sin_registros_deja_la_huella_del_texto():
    eps = [{"url": "https://api.x.com/uno", "status": 200, "content_type": "application/json",
            "bytes": 9, "json": None}]
    out = _captura(eps)
    assert out.meta["huella"]["tipo"] == "lineas" and out.meta["huella"]["l"]


def test_la_tarantula_deja_su_huella():
    pages = {"https://x.com/": ("<a href='/a'>a</a>", [{"url": "https://api.x.com/home", "status": 200,
                                                         "bytes": 100, "json": {"items": [1, 2]}}]),
             "https://x.com/a": ("hoja", [])}

    def _corrida(paginas) -> Sobre:
        sobre = _sobre({}, source_url="https://x.com/")
        sobre.meta.update({"tarantula": True, "crawl_depth": 1, "max_pages": 5})
        return process_job(sobre, _deps(capture_page=lambda u, **kw: paginas.get(u, ("", []))))

    una = _corrida(pages)
    assert una.status.value == "ok" and una.meta["huella"]
    assert comparar(una.meta["huella"], _corrida(pages).meta["huella"])["cambio"] is False
    otras = {**pages, "https://x.com/a": ("hoja nueva", [])}
    assert comparar(una.meta["huella"], _corrida(otras).meta["huella"])["cambio"] is True
    # Sin registros, lo capturado de cada nodo también cuenta.
    otros_datos = {**pages, "https://x.com/": ("<a href='/a'>a</a>", [
        {"url": "https://api.x.com/home", "status": 200, "bytes": 100, "json": {"items": [1, 3]}}])}
    assert comparar(una.meta["huella"], _corrida(otros_datos).meta["huella"])["cambio"] is True


def test_la_tarantula_con_registros_tambien_mira_el_texto_de_cada_pagina():
    def _corrida(texto_hoja: str, precio: int = 10) -> Sobre:
        datos = {"results": [{"name": "Pan", "price": precio, "permalink": "https://x.com/pan"}]}
        pages = {"https://x.com/": ("<a href='/a'>a</a>", [{"url": "https://api.x.com/home", "status": 200,
                                                             "bytes": 100, "json": datos}]),
                 "https://x.com/a": (texto_hoja, [])}
        sobre = _sobre({}, source_url="https://x.com/")
        sobre.meta.update({"tarantula": True, "crawl_depth": 1, "max_pages": 5})
        return process_job(sobre, _deps(capture_page=lambda u, **kw: pages.get(u, ("", []))))

    una = _corrida("Abierto de 9 a 18")
    assert una.meta["huella"]["tipo"] == "registros" and len(una.meta["huella"]["r"]) == 1
    assert comparar(una.meta["huella"], _corrida("Abierto de 9 a 18").meta["huella"])["cambio"] is False
    texto = comparar(una.meta["huella"], _corrida("Abierto de 9 a 20").meta["huella"])
    assert (texto["lineas_mas"], texto["lineas_menos"], texto["cambiaron"]) == (1, 1, 0)
    precio = comparar(una.meta["huella"], _corrida("Abierto de 9 a 18", precio=12).meta["huella"])
    assert (precio["cambiaron"], precio["campos"], precio["lineas_mas"]) == (1, ["price"], 0)


def test_las_redes_dejan_una_huella_por_publicacion(monkeypatch):
    posts = [{"platform": "x", "author": "diego", "text": "hola mundo", "likes": 12,
              "url": "https://x.com/diego/status/1"}]
    monkeypatch.setattr("app.net.social.extract_posts", lambda *a, **k: [dict(p) for p in posts])

    def _corrida() -> Sobre:
        sobre = _sobre({"ignorar": ["likes"]}, source_url="https://x.com/diego")
        sobre.meta.update({"social": True, "max_posts": 30})
        return process_job(sobre, _deps(capture=lambda u, tier_hint=None, **kw: [{"url": u, "json": {}}]))

    una = _corrida()
    assert una.status.value == "ok" and "records" not in una.meta       # opaco: no salen crudos
    assert una.meta["huella"]["tipo"] == "registros"
    posts[0]["likes"] = 999                                             # pedido ignorar
    assert comparar(una.meta["huella"], _corrida().meta["huella"])["cambio"] is False
    posts.append({"platform": "x", "author": "diego", "text": "otra", "likes": 1,
                  "url": "https://x.com/diego/status/2"})
    assert comparar(una.meta["huella"], _corrida().meta["huella"])["nuevos"] == 1


# --------------------------------------------------------------------------- lo que no sale
def test_si_no_se_pudo_anonimizar_tampoco_queda_la_huella():
    def _cae(md):
        raise AnonimalError("Anonimal caído")

    out = process_job(_sobre({}), _deps(anonymize_opaco=_cae))
    assert out.status.value == "error" and out.content_md is None
    assert "huella" not in out.meta


def test_ni_la_huella_ni_el_programado_salen_hacia_afuera():
    out = process_job(_sobre({"huella": huella_de(S, texto="lo de antes")}), _deps())
    assert out.meta["huella"] and out.meta["programado"]["id"] == "p1"   # adentro sí están
    publico = out.public_dump()
    assert "huella" not in publico["meta"] and "programado" not in publico["meta"]


def test_el_worker_arma_la_huella_con_la_clave_de_la_instalacion():
    assert build_default_deps(make_settings(SECRET_KEY="clave-real")).huella_secreto == "clave-real"
    assert build_default_deps(make_settings()).huella_secreto == ""
