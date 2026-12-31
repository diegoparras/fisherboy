"""«Pescar esta página» desde la extensión: el HTML lo manda el navegador y el servidor no va a
buscarlo. Lo que se cuida: que pase por la misma admisión y la misma privacidad que un trabajo
de la pantalla, que el HTML no viaje en el sobre ni quede guardado, y los topes.
"""
from __future__ import annotations

import fakeredis
import pytest

from app.almacen import Almacen
from app.historial import Historial
from app.models import JobStatus, PrivacyMode, Rol, Sobre
from app.pipeline import PipelineDeps, build_default_deps, process_job
from app.queue import JobQueue
from app.security import auth
from tests.conftest import make_settings

CLAVE = "clave-de-prueba-para-firmar-" + "x" * 16
HTML = "<html><head><title>T</title></head><body><article>Hola juan@mail.com, ya estuviste</article></body></html>"
URL = "https://ejemplo.com/articulo"


@pytest.fixture
def cerrado(monkeypatch):
    monkeypatch.setattr(auth, "_PASSWORDS", {"dios": "zeus", "angel": "gabriel", "humano": "eva"})
    monkeypatch.setattr(auth, "API_TOKEN", None)
    monkeypatch.delenv("FISHERBOY_OPEN_GOD", raising=False)
    monkeypatch.delenv("HUMAN_OPEN", raising=False)


@pytest.fixture
def extension(client_factory, tmp_path, cerrado):
    """(cliente sin cookie, token del vínculo) para un rol."""
    def _ext(rol="angel", **ajustes):
        c = client_factory(SECRET_KEY=CLAVE, DATA_DIR=str(tmp_path), COOKIE_SECURE="0", **ajustes)
        c.cookies.set(auth.COOKIE_NAME, auth.make_token(rol, sub=f"u-{rol}"))
        token = c.post("/api/extension/vincular", json={"nombre": "Chrome"}).json()["token"]
        c.cookies.clear()
        return c, token
    return _ext


def _mandar(c, token, **cuerpo):
    datos = {"url": URL, "titulo": "Un artículo", "html": HTML, "seleccion": False, **cuerpo}
    return c.post("/api/extension/pagina", json=datos, headers={"Authorization": f"Bearer {token}"})


# --------------------------------------------------------------------------- la API
@pytest.mark.parametrize("token", ["fbx_é.abc", "fbx_abc.é"])
def test_un_token_con_letras_raras_da_401_y_no_500(extension, token):
    c, _ = extension("angel")
    r = c.get("/api/extension/estado", headers={"Authorization": ("Bearer " + token).encode("latin-1")})
    assert r.status_code == 401


def test_encola_con_el_dueno_y_el_rol_del_vinculo(extension, fake_queue):
    c, token = extension("angel")
    r = _mandar(c, token, privacy_mode="opaco")
    assert r.status_code == 202, r.text
    sobre = fake_queue.get(r.json()["job_id"])
    assert sobre.meta["origen"] == "extension" and sobre.meta["html_provisto"] is True
    assert sobre.meta["dueno"] == "p:u-angel" and sobre.rol is Rol.ANGEL
    assert sobre.meta["titulo"] == "Un artículo" and sobre.meta["seleccion"] is False
    assert "owner_jti" not in sobre.meta
    # El HTML no viaja en el sobre: está aparte, para el worker.
    assert HTML not in sobre.model_dump_json()
    assert fake_queue.provisto(sobre.job_id) == HTML.encode("utf-8")


def test_la_cookie_sola_no_manda_paginas(client_factory, tmp_path, cerrado, fake_queue):
    c = client_factory(SECRET_KEY=CLAVE, DATA_DIR=str(tmp_path), COOKIE_SECURE="0")
    c.cookies.set(auth.COOKIE_NAME, auth.make_token("dios"))
    r = c.post("/api/extension/pagina", json={"url": URL, "html": HTML})
    assert r.status_code == 401 and fake_queue.depth() == 0


def test_la_matriz_del_rol_manda(extension, fake_queue):
    c, token = extension("humano")
    r = _mandar(c, token, privacy_mode="directo")
    assert r.status_code == 403
    assert fake_queue.depth() == 0 and not fake_queue._r.keys("fisherboy:provisto:*")


def test_vacia_no_se_encola(extension, fake_queue):
    c, token = extension()
    assert _mandar(c, token, html="   ").status_code == 400
    assert fake_queue.depth() == 0


def test_mas_grande_que_el_tope_no_se_encola(extension, fake_queue):
    c, token = extension(EXTENSION_MAX_MB="1")
    r = _mandar(c, token, html="a" * (1024 * 1024 + 1))
    assert r.status_code == 413 and fake_queue.depth() == 0
    assert _mandar(c, token, html="a" * (1024 * 1024)).status_code == 202


def test_el_tope_por_defecto_es_8_mb():
    assert make_settings().extension_max_mb == 8


def test_una_direccion_que_no_es_web_no_se_encola(extension, fake_queue):
    c, token = extension()
    assert _mandar(c, token, url="file:///etc/passwd").status_code in (400, 422)
    assert fake_queue.depth() == 0


def test_el_mismo_limite_de_ritmo_que_los_trabajos(extension):
    c, token = extension(MAX_JOBS_PER_MIN="1")
    assert _mandar(c, token).status_code == 202
    assert _mandar(c, token).status_code == 429


# --------------------------------------------------------------------------- el worker
def _sobre_provisto(modo=PrivacyMode.OPACO) -> Sobre:
    s = Sobre(job_id="a" * 32, source_url=URL, privacy_mode=modo, rol=Rol.ANGEL)
    s.meta.update({"html_provisto": True, "origen": "extension", "dueno": "p:u-ana",
                   "titulo": "Un artículo", "seleccion": False})
    return s


def _no_busques(*a, **k):
    raise AssertionError("con el HTML de la extensión no se va a buscar la página")


def _deps(provisto, anon=None) -> PipelineDeps:
    return PipelineDeps(fetch=_no_busques, crawl=_no_busques,
                        extract=lambda html, url: "# Artículo\n\nHola juan@mail.com, ya estuviste",
                        anonymize_opaco=anon or (lambda t: (t.replace("juan@mail.com", "[EMAIL_1]"), 1)),
                        provisto=provisto)


def test_el_resultado_sale_del_html_mandado_y_pasa_por_la_privacidad():
    s = process_job(_sobre_provisto(), _deps(lambda job_id: HTML.encode("utf-8")))
    assert s.status is JobStatus.OK, s.error
    assert "ya estuviste" in s.content_md and "[EMAIL_1]" in s.content_md
    assert "juan@mail.com" not in s.content_md and s.anonimizado is True


def test_si_el_html_ya_vencio_lo_dice():
    s = process_job(_sobre_provisto(), _deps(lambda job_id: None))
    assert s.status is JobStatus.ERROR and "venció antes de procesarse" in (s.error or "")


def test_el_historial_lo_guarda_como_extension_sin_el_html(tmp_path):
    s = process_job(_sobre_provisto(PrivacyMode.DIRECTO), _deps(lambda job_id: HTML.encode("utf-8")))
    h = Historial(Almacen(str(tmp_path)), str(tmp_path), dias=30, maximo=2000, max_mb=20)
    assert h.guardar(s) is True
    fila = h.listar("p:u-ana")[0]
    assert fila["origen"] == "extension"
    guardado = h.leer("p:u-ana", s.job_id)
    assert "<article>" not in str(guardado) and "ya estuviste" in guardado["content_md"]


def test_la_cola_entrega_el_html_una_sola_vez():
    cola = JobQueue(fakeredis.FakeStrictRedis())
    cola.guardar_provisto("b" * 32, b"<p>x</p>")
    assert 0 < cola._r.ttl("fisherboy:provisto:" + "b" * 32) <= 24 * 3600
    assert cola.provisto("b" * 32) == b"<p>x</p>"
    assert cola.provisto("b" * 32) is None
    assert not cola._r.keys("fisherboy:provisto:*")


def test_el_worker_de_verdad_lee_de_la_cola():
    r = fakeredis.FakeStrictRedis()
    JobQueue(r).guardar_provisto("c" * 32, b"<p>x</p>")
    deps = build_default_deps(make_settings(), redis_client=r)
    assert deps.provisto("c" * 32) == b"<p>x</p>"
    assert not r.keys("fisherboy:provisto:*")


# --------------------------------------------------------------------------- como llegó del sitio
def test_la_pagina_como_llego_del_sitio_va_aparte(extension, fake_queue):
    c, token = extension("angel", EXTENSION_MAX_MB="1")
    id_ = _mandar(c, token, original="<p>entera</p>").json()["job_id"]
    assert fake_queue.provisto_original(id_) == b"<p>entera</p>"
    assert fake_queue.provisto_original(id_) is None and fake_queue.provisto(id_)


@pytest.mark.parametrize("cuerpo", [{}, {"original": 7}, {"original": ""}, {"original": "a" * (1024 * 1024 + 1)},
                                    {"original": "<p>x</p>", "seleccion": True}])
def test_si_no_sirve_el_trabajo_sigue_con_la_que_se_veia(extension, fake_queue, cuerpo):
    c, token = extension("angel", EXTENSION_MAX_MB="1")
    r = _mandar(c, token, **cuerpo)
    assert r.status_code == 202
    assert fake_queue.provisto_original(r.json()["job_id"]) is None


@pytest.mark.parametrize("original,parrafos,avisos", [
    ("larga", 20, ["version_completa"]), ("corta", 1, []), (None, 1, [])])
def test_se_queda_con_la_mas_completa(original, parrafos, avisos):
    from tests.test_version_completa import ADELANTO, PARRAFOS, _extraer, _pagina
    paginas = {"larga": _pagina(PARRAFOS).encode(), "corta": _pagina(ADELANTO).encode(), None: None}
    deps = PipelineDeps(fetch=_no_busques, extract=_extraer, anonymize_opaco=lambda t: (t, 0),
                        provisto=lambda _: paginas["corta"], provisto_original=lambda _: paginas[original])
    s = process_job(_sobre_provisto(PrivacyMode.DIRECTO), deps)
    assert s.status == "ok" and s.content_md.count("Párrafo ") == parrafos
    assert [a["codigo"] for a in s.meta.get("avisos", [])] == avisos
