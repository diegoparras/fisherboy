"""Un trabajo no se pierde si se cae el worker, y se puede cancelar."""
from __future__ import annotations

import pytest

from app import worker
from app.cancelacion import Cancelado, revisar, vigilando
from app.config import Settings
from app.fetchers.base import FetchResult
from app.fetchers.router import TierRouter
from app.models import Sobre
from app.pipeline import PipelineDeps
from app.queue import INTENTOS_MAX


class _SeCae(BaseException):
    """El contenedor se muere a mitad del trabajo: nadie llega a limpiar nada."""


def _sobre(job_id: str = "j1", **meta) -> Sobre:
    return Sobre(job_id=job_id, source_url="https://ej.com/", privacy_mode="directo", rol="dios",
                 meta={"dueno": "p:ana", **meta})


def _res(url, *a, **k) -> FetchResult:
    return FetchResult(url=url, status_code=200, content=b"hola", text="hola",
                       content_type="text/plain", tier=0)


def _deps(cola, fetch=_res, **k) -> PipelineDeps:
    return PipelineDeps(fetch=fetch, extract=lambda h, u: "hola", anonymize_opaco=lambda t: (t, 0),
                        progress=cola.save, **k)


def _correr(cola, fetch=_res, job_id=None, **k):
    return worker.handle_one(cola, _deps(cola, fetch, **k), Settings({}), job_id or cola.pop(1))


def _caerse(cola) -> None:
    def fetch(*a, **k):
        raise _SeCae
    with pytest.raises(_SeCae):
        _correr(cola, fetch)


class _Reloj:
    t = 1000.0

    def __call__(self):
        return self.t


@pytest.fixture
def latido(fake_queue):
    reloj = _Reloj()
    lat = worker.Latido(fake_queue, espera_s=30, reloj=reloj)
    lat.reloj = reloj
    return lat


def _pasa_el_tiempo(latido) -> int:
    latido.pasada()
    latido.reloj.t += 31
    return latido.pasada()


# --- el worker se cae ------------------------------------------------------------------------
def test_uno_que_termina_bien_no_deja_rastros(fake_queue):
    fake_queue.enqueue(_sobre())
    assert _correr(fake_queue).status.value == "ok"
    assert fake_queue.en_curso() == [] and fake_queue.depth() == 0


def test_si_el_worker_se_cae_el_trabajo_se_retoma_y_termina(fake_queue, latido):
    for j in ("j1", "j2"):
        fake_queue.enqueue(_sobre(j))
    _caerse(fake_queue)
    assert fake_queue.en_curso() == ["j1"] and fake_queue.get("j1").status.value == "en_proceso"
    assert latido.pasada() == 0                         # recién lo ve: puede ser de otro worker
    latido.reloj.t += 31
    assert latido.pasada() == 1
    s = fake_queue.get("j1")
    assert s.status.value == "pendiente" and s.meta["intentos"] == 2
    assert "vuelve a empezar" in s.meta["progress"][0]
    assert fake_queue.pop(1) == "j1"                    # antes que el que estaba esperando
    assert _correr(fake_queue, job_id="j1").status.value == "ok"


def test_uno_que_otro_worker_esta_procesando_no_se_toca(fake_queue, latido):
    fake_queue.enqueue(_sobre())
    otro = worker.Latido(fake_queue)
    otro.tomar(fake_queue.pop(1))
    assert _pasa_el_tiempo(latido) == 0
    assert fake_queue.en_curso() == ["j1"]


def test_uno_que_tira_abajo_al_worker_no_se_repite_para_siempre(fake_queue, latido):
    fake_queue.enqueue(_sobre())
    for _ in range(INTENTOS_MAX):
        _caerse(fake_queue)
        fake_queue._r.delete("fisherboy:recuperando:j1")
        _pasa_el_tiempo(latido)
    s = fake_queue.get("j1")
    assert s.status.value == "error" and "se cortó 2 veces" in s.error
    assert fake_queue.depth() == 0 and fake_queue.en_curso() == []
    assert fake_queue.terminado_pendiente() == "j1"     # queda en el historial


@pytest.mark.parametrize("meta,pista", [
    ({"actions": [{"do": "click", "sel": "#comprar"}]}, "acciones"),
    ({"login": {"user_sel": "#u"}}, "acciones"),
    ({"html_provisto": True}, "extensión"),
])
def test_lo_que_no_conviene_repetir_se_cierra_y_se_dice(fake_queue, latido, meta, pista):
    avisados = []
    latido._al_cerrar = avisados.append
    fake_queue.enqueue(_sobre(**meta))
    fake_queue.pop(1)
    assert _pasa_el_tiempo(latido) == 1
    s = fake_queue.get("j1")
    assert s.status.value == "error" and pista in s.error
    assert [a.job_id for a in avisados] == ["j1"]


def test_dos_workers_no_retoman_el_mismo_dos_veces(fake_queue):
    fake_queue.enqueue(_sobre())
    fake_queue.pop(1)
    assert fake_queue.retomar("j1") == "cola"
    assert fake_queue.retomar("j1") is None
    assert fake_queue.depth() == 1


def test_si_se_cayo_despues_de_guardar_no_se_repite(fake_queue, latido):
    s = _sobre()
    fake_queue.enqueue(s)
    fake_queue.pop(1)
    s.status = "ok"
    fake_queue.save(s)
    _pasa_el_tiempo(latido)
    assert fake_queue.en_curso() == [] and fake_queue.depth() == 0


def test_con_redis_caido_el_latido_no_tumba_al_worker(fake_queue, latido, monkeypatch):
    monkeypatch.setattr(fake_queue, "en_curso", lambda: 1 / 0)
    assert latido.pasada() == 0


# --- cancelar --------------------------------------------------------------------------------
def test_uno_que_espera_en_la_cola_se_cancela_en_el_acto(client_factory, fake_queue):
    c = client_factory()
    job_id = c.post("/api/jobs", json={"url": "https://93.184.216.34/", "privacy_mode": "directo"}).json()["job_id"]
    assert c.post(f"/api/jobs/{job_id}/cancelar").json() == {"job_id": job_id, "estado": "cancelado"}
    s = c.get(f"/api/jobs/{job_id}").json()
    assert s["status"] == "error" and s["error"] == "Cancelado." and s["meta"]["cancelado"] is True
    assert fake_queue.depth() == 0
    assert c.post(f"/api/jobs/{job_id}/cancelar").json()["estado"] == "terminado"
    assert c.post("/api/jobs/no-existe/cancelar").status_code == 404


def test_uno_que_corre_se_corta_en_el_proximo_paso(fake_queue):
    fake_queue.enqueue(_sobre(crawl_depth=1, max_pages=9, callback_url="https://ej.com/aviso"))
    pedidas = []

    def fetch(url):
        pedidas.append(url)
        if len(pedidas) == 2:
            assert fake_queue.cancelar(fake_queue.get("j1")) == "cancelando"
        r = _res(url)
        r.text = f"<a href='/{len(pedidas)}'>x</a>"
        r.content = r.text.encode()
        r.content_type = "text/html"
        return r

    class F:
        tier, name = 0, "static"
        available = staticmethod(lambda: True)
        fetch = staticmethod(lambda url, ctx: fetch(url))

    from app.crawl.crawler import crawl
    router = TierRouter([F()])
    fake_queue.latir("j1")
    s = _correr(fake_queue, crawl=lambda u, **k: crawl(u, fetch=router.fetch, max_pages=9, max_depth=9))
    assert len(pedidas) == 2                            # la tercera ya no se pide
    assert s.status.value == "error" and s.error == "Cancelado." and s.content_md is None
    assert fake_queue.en_curso() == [] and not fake_queue.cancelado("j1")


def test_uno_cancelado_antes_de_que_el_worker_lo_mire_no_arranca(fake_queue):
    fake_queue.enqueue(_sobre())
    job_id = fake_queue.pop(1)
    fake_queue.latir(job_id)
    assert fake_queue.cancelar(fake_queue.get(job_id)) == "cancelando"
    s = _correr(fake_queue, lambda *a, **k: pytest.fail("no tenía que pedir nada"), job_id)
    assert s.error == "Cancelado."


def test_uno_cuyo_worker_se_cayo_se_cancela_en_el_acto(fake_queue):
    fake_queue.enqueue(_sobre())
    _caerse(fake_queue)
    assert fake_queue.cancelar(fake_queue.get("j1")) == "cancelado"
    assert fake_queue.en_curso() == []


def test_cancelar_no_dispara_el_aviso(fake_queue, monkeypatch):
    monkeypatch.setattr(worker, "post_callback", lambda *a, **k: pytest.fail("no se avisa"))
    fake_queue.enqueue(_sobre(callback_url="https://ej.com/aviso"))
    job_id = fake_queue.pop(1)
    fake_queue.latir(job_id)
    fake_queue.cancelar(fake_queue.get(job_id))
    _correr(fake_queue, job_id=job_id)


def test_revisar_fuera_del_worker_o_sin_redis_no_molesta():
    revisar()
    with vigilando(lambda: 1 / 0):
        revisar()
    with vigilando(lambda: True), pytest.raises(Cancelado):
        revisar()
