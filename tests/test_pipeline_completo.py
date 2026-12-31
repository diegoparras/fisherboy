"""Lo que sale del pipeline: nada crudo en modo opaco, y nada a medias sin avisar."""
from __future__ import annotations

import json

import pytest

from app.crawl.crawler import CrawlPage, crawl
from app.extractors.llm_extract import LLMError, extract_structured, partir
from app.fetchers.base import FetchResult
from app.models import Sobre
from app.pipeline import PipelineDeps, process_job
from app.privacy.anonimal_client import AnonimalError, build_opaco

MAIL = "juan.perez@ejemplo.com"
TEXTO = "Texto real de la página. " * 20 + MAIL
PAGINA = f"<html><body><p>{TEXTO}</p><a href='/ficha?mail={MAIL}'>Juan</a></body></html>"


def _opaco(texto: str):
    return build_opaco(texto, [])


def _roto(texto: str):
    raise AnonimalError("caído")


def _res(url: str, html: str = PAGINA, **k) -> FetchResult:
    return FetchResult(url=url, status_code=200, content=html.encode(), text=html,
                       content_type="text/html", tier=0, **k)


def _sobre(modo: str = "opaco", url: str = "https://ej.com/lista", **meta) -> Sobre:
    return Sobre(job_id="j", source_url=url, privacy_mode=modo, rol="dios", meta=meta)


def _deps(**k) -> PipelineDeps:
    base = {"fetch": lambda u, t=None, **kw: _res(f"https://ej.com/ver?mail={MAIL}"),
            "extract": lambda h, u: TEXTO, "anonymize_opaco": _opaco}
    return PipelineDeps(**{**base, **k})


def _crawl(url, **k):
    otra = f"https://ej.com/ficha?mail={MAIL}"
    return [CrawlPage(url, _res(url), 0), CrawlPage(otra, _res(otra, PAGINA + "2"), 1, url)]


_ENDPOINTS = [{"url": f"https://ej.com/api?u={MAIL}", "bytes": 90, "json": {"a": [{"raro": MAIL}]}}]
_CASOS = {
    "una página": ({}, {}),
    "paginado": ({"paginate": True}, {}),
    "rastreo": ({"crawl_depth": 1, "max_pages": 5}, {"crawl": _crawl}),
    "redes": ({"social": True}, {"capture": lambda *a, **k: _ENDPOINTS}),
    "captura": ({"capture_api": True}, {"capture": lambda *a, **k: _ENDPOINTS}),
    "tarántula": ({"tarantula": True, "crawl_depth": 1, "max_pages": 3},
                  {"capture_page": lambda u, **k: (PAGINA, _ENDPOINTS)}),
    "acciones": ({"actions": [{"do": "eval", "script": "1"}]},
                 {"fetch": lambda u, t=None, **k: _res(u, meta={"actions": [
                     {"n": 1, "do": "eval", "result": MAIL, "ok": True}]})}),
}


@pytest.mark.parametrize("caso", _CASOS)
def test_en_opaco_no_sale_nada_crudo_ni_a_mitad_del_trabajo(caso):
    meta, extra = _CASOS[caso]
    vistos: list[str] = []
    guardar = lambda s: vistos.append(json.dumps(s.public_dump(), ensure_ascii=False))  # noqa: E731
    out = process_job(_sobre(**meta), _deps(progress=guardar, persist=guardar, **extra))
    guardar(out)
    assert out.status.value == "ok", out.error
    assert vistos and all(MAIL not in v for v in vistos)


@pytest.mark.parametrize("caso", _CASOS)
def test_sin_anonimizador_no_queda_nada_de_la_pagina(caso):
    meta, extra = _CASOS[caso]
    out = process_job(_sobre(**meta), _deps(anonymize_opaco=_roto, **extra))
    assert out.status.value == "error"
    assert MAIL not in json.dumps(out.public_dump(), ensure_ascii=False)


def test_en_directo_sale_todo_como_vino():
    out = process_job(_sobre("directo", crawl_depth=1, max_pages=5), _deps(crawl=_crawl))
    assert out.meta["tree"]["children"][0]["url"] == f"https://ej.com/ficha?mail={MAIL}"
    out = process_job(_sobre("directo"), _deps())
    assert out.meta["final_url"] == f"https://ej.com/ver?mail={MAIL}"


def test_en_opaco_la_direccion_que_pidio_la_persona_queda_igual():
    url = f"https://ej.com/ver?mail={MAIL}"
    assert process_job(_sobre(url=url), _deps()).meta["final_url"] == url


# --- avisos: lo que falta se dice ------------------------------------------------------------
def test_una_pagina_que_vino_sin_su_contenido_lo_avisa():
    deps = _deps(fetch=lambda u, t=None, **k: _res(u, meta={"necesita_js": True}))
    assert process_job(_sobre("directo"), deps).meta["avisos"] == [{"codigo": "necesita_js"}]
    assert "avisos" not in process_job(_sobre("directo"), _deps()).meta


def test_el_rastreo_para_en_el_tope_de_bytes():
    paginas = {f"https://ej.com/{i}": f"<a href='/{i + 1}'>x</a>" + str(i) * 1000 for i in range(9)}
    traidas = crawl("https://ej.com/0", fetch=lambda u: _res(u, paginas[u]), max_pages=9,
                    max_depth=9, max_total_bytes=2500)
    assert len(traidas) == 3
    deps = _deps(crawl=lambda u, **k: traidas, max_total_bytes=2500)
    out = process_job(_sobre("directo", crawl_depth=9, max_pages=9), deps)
    assert out.meta["avisos"] == [{"codigo": "tope_bytes", "mb": 0}]


def test_la_tarantula_para_en_el_tope_de_bytes_y_lo_avisa():
    pedidas = []

    def capturar(u, **k):
        pedidas.append(u)
        return f"<a href='/{len(pedidas)}'>x</a>" + "x" * 1000, []

    out = process_job(_sobre("directo", tarantula=True, crawl_depth=9, max_pages=9),
                      _deps(capture_page=capturar, max_total_bytes=1500))
    assert len(pedidas) == 2 and out.meta["avisos"][0]["codigo"] == "tope_bytes"


def test_la_tarantula_lleva_la_sesion_y_las_acciones_a_cada_nodo():
    recibido = []

    def capturar(u, **k):
        recibido.append(k)
        return ("<a href='/b'>b</a>" if len(recibido) == 1 else "fin"), []

    acciones = [{"do": "click", "sel": "#mas"}]
    process_job(_sobre("directo", tarantula=True, crawl_depth=1, max_pages=3, session="mi-login",
                       dueno="p:ana", actions=acciones), _deps(capture_page=capturar))
    assert len(recibido) == 2
    assert all(k == {"actions": acciones, "session_name": "mi-login", "session_owner": "p:ana"}
               for k in recibido)


# --- la IA lee la página entera --------------------------------------------------------------
_SCHEMA = {"type": "object", "required": ["titulo", "productos"], "properties": {
    "titulo": {"type": "string"}, "temas": {"type": "array"},
    "vendedor": {"type": "object"},
    "productos": {"type": "array", "items": {"type": "object"}}}}


def test_partir_corta_entre_parrafos_y_no_pierde_nada():
    texto = "\n\n".join(f"Párrafo {i} " + "x" * 90 for i in range(50))
    partes = partir(texto, 1000)
    assert "".join(partes) == texto and all(len(p) <= 1000 for p in partes)
    assert all(p.startswith("\n\nPárrafo") for p in partes[1:])
    assert partir("a" * 2500, 1000) == ["a" * 1000, "a" * 1000, "a" * 500]


def test_una_pagina_larga_se_lee_por_partes_y_se_junta():
    respuestas = iter([
        {"titulo": "Catálogo", "temas": ["a", "b"], "vendedor": {"nombre": "Ana"},
         "productos": [{"n": 1}]},
        {"titulo": None, "temas": ["b", "c"], "vendedor": {"cuit": "1"}, "productos": [{"n": 2}]},
        {"titulo": "Pie de página", "productos": [{"n": 2}]},
    ])
    vistos, informe = [], {}

    def completar(system, user):
        vistos.append((system, user))
        return json.dumps(next(respuestas))

    out = extract_structured("a" * 60_000 + "b" * 60_000 + "FINAL", _SCHEMA, complete=completar,
                             informe=informe)
    assert out == {"titulo": "Catálogo", "temas": ["a", "b", "c"],
                   "vendedor": {"nombre": "Ana", "cuit": "1"},
                   "productos": [{"n": 1}, {"n": 2}, {"n": 2}]}
    assert "FINAL" in vistos[2][1] and "parte 3 de 3" in vistos[2][0]
    assert informe == {"partes": 3, "sin_leer": 0}


def test_lo_que_no_se_llego_a_leer_queda_avisado():
    sobre = _sobre("directo", extract_schema={"type": "object"})
    sobre.output_format = "json"
    sobre = Sobre.model_validate(sobre.model_dump())
    out = process_job(sobre, _deps(extract=lambda h, u: "x" * 150_000, llm_max_partes=2,
                                   llm_complete=lambda s, u: "{}"))
    assert out.status.value == "ok" and out.meta["ia_partes"] == 2
    assert out.meta["avisos"] == [{"codigo": "ia_recorte", "sin_leer": 30_000, "total": 150_000}]


def test_la_suma_de_las_partes_respeta_el_maximo_del_schema():
    schema = {"type": "object", "properties": {"x": {"type": "array", "maxItems": 3}}}
    out = extract_structured("a" * 130_000, schema, complete=lambda s, u: '{"x": [{"a": 1}, {"a": 2}]}')
    assert len(out["x"]) == 3


def test_si_una_parte_falla_no_se_entrega_un_resultado_a_medias():
    respuestas = iter(['{"titulo": "x"}', "esto no es JSON"])
    with pytest.raises(LLMError):
        extract_structured("a" * 70_000, {"type": "object"}, complete=lambda s, u: next(respuestas))
