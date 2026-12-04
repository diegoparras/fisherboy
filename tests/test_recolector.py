"""Del worker a la API: el trabajo terminado llega al historial (etapa 2 de la 2.0).

El worker no tiene el volumen de datos: avisa por una lista de Redis. La API la vacía y
escribe. Lo que importa: que ningún trabajo terminado se pierda por el camino.
"""
from __future__ import annotations

import time
import uuid

import pytest

from app import worker
from app.almacen import Almacen
from app.historial import Historial
from app.models import JobStatus, Sobre
from app.pipeline import PipelineDeps
from app.queue import JobQueue
from app.recolector import Recolector
from tests.conftest import make_settings

URL = "https://1.1.1.1/"


def _sobre(dueno="angel", status=JobStatus.OK, **meta) -> Sobre:
    s = Sobre(job_id=uuid.uuid4().hex, source_url="https://ejemplo.com/a", privacy_mode="opaco",
              rol="angel", status=status, content_md="# Hola")
    if dueno:
        s.meta["dueno"] = dueno
    s.meta.update(meta)
    return s


def _historial(tmp_path) -> Historial:
    return Historial(Almacen(str(tmp_path)), str(tmp_path), dias=30, maximo=2000, max_mb=20)


def _terminar(cola: JobQueue, sobre: Sobre) -> Sobre:
    """Lo que hace el worker al terminar un trabajo."""
    cola.save(sobre)
    cola.avisar_terminado(sobre.job_id)
    return sobre


@pytest.fixture
def cola(fake_queue):
    return fake_queue


# --------------------------------------------------------------------------- el worker avisa
def _correr_worker(cola, sobre, monkeypatch, final=JobStatus.OK):
    def _proceso(s, deps):
        s.status = final
        return s

    monkeypatch.setattr(worker, "process_job", _proceso)
    cola.save(sobre)
    deps = PipelineDeps(fetch=None, extract=None, anonymize_opaco=None)
    worker.handle_one(cola, deps, make_settings(), sobre.job_id)


@pytest.mark.parametrize("final", [JobStatus.OK, JobStatus.ERROR])
def test_el_worker_avisa_cuando_termina_un_trabajo_con_dueno(cola, monkeypatch, final):
    s = _sobre(status=JobStatus.PENDIENTE)
    _correr_worker(cola, s, monkeypatch, final)
    assert cola.terminado_pendiente() == s.job_id


def test_el_worker_no_avisa_los_trabajos_sin_dueno(cola, monkeypatch):
    _correr_worker(cola, _sobre(dueno=None, status=JobStatus.PENDIENTE), monkeypatch)
    assert cola.terminado_pendiente() is None


def test_si_el_aviso_falla_el_trabajo_igual_termina(cola, monkeypatch):
    def _roto(job_id):
        raise ConnectionError("redis no contestó")

    monkeypatch.setattr(cola, "avisar_terminado", _roto)
    s = _sobre(status=JobStatus.PENDIENTE)
    _correr_worker(cola, s, monkeypatch)               # no lanza
    assert cola.get(s.job_id).status == JobStatus.OK


def test_la_lista_de_avisos_tiene_tope(cola):
    """Sin volumen de datos nadie la vacía: no puede crecer para siempre."""
    from app import queue as q
    for i in range(q.TERMINADOS_MAX + 25):
        cola.avisar_terminado(f"job-{i}")
    assert cola._r.llen(q._TERMINADOS_KEY) == q.TERMINADOS_MAX
    assert cola.terminado_pendiente() == "job-25"       # se cayeron los más viejos


# --------------------------------------------------------------------------- la API recoge
def test_una_pasada_guarda_lo_terminado_y_vacia_la_lista(cola, tmp_path):
    h = _historial(tmp_path)
    a, b = _terminar(cola, _sobre()), _terminar(cola, _sobre(status=JobStatus.ERROR))
    assert Recolector(lambda: cola, h).pasada() == 2
    assert {f["id"] for f in h.listar("angel")} == {a.job_id, b.job_id}
    assert cola.terminado_pendiente() is None


def test_se_guarda_en_el_orden_en_que_terminaron(cola, tmp_path, monkeypatch):
    from app import historial as hmod
    ahora = {"t": 1_800_000_000}

    def _tic():
        ahora["t"] += 1
        return ahora["t"]

    monkeypatch.setattr(hmod.time, "time", _tic)
    h = _historial(tmp_path)
    primero, segundo = _terminar(cola, _sobre()), _terminar(cola, _sobre())
    Recolector(lambda: cola, h).pasada()
    assert [f["id"] for f in h.listar("angel")] == [segundo.job_id, primero.job_id]


def test_las_capturas_viajan_con_el_trabajo(cola, tmp_path):
    h = _historial(tmp_path)
    s = _sobre(artifact_names=["foto.png"])
    cola._r.set(f"fisherboy:artifact:{s.job_id}:foto.png", b"\x89PNG-de-prueba")
    _terminar(cola, s)
    Recolector(lambda: cola, h).pasada()
    assert h.archivo("angel", s.job_id, "foto.png") == b"\x89PNG-de-prueba"


def test_un_aviso_repetido_no_duplica(cola, tmp_path):
    h = _historial(tmp_path)
    s = _terminar(cola, _sobre())
    cola.avisar_terminado(s.job_id)
    Recolector(lambda: cola, h).pasada()
    assert len(h.listar("angel")) == 1 and cola.terminado_pendiente() is None


def test_un_aviso_sin_sobre_se_descarta_y_no_traba_a_los_demas(cola, tmp_path):
    h = _historial(tmp_path)
    cola.avisar_terminado("ya-vencio-en-redis")
    s = _terminar(cola, _sobre())
    assert Recolector(lambda: cola, h).pasada() == 1
    assert [f["id"] for f in h.listar("angel")] == [s.job_id]
    assert cola.terminado_pendiente() is None


def test_sin_almacen_los_avisos_esperan(cola, tmp_path):
    """La API sin dónde guardar no tira lo que el worker avisó: queda para cuando haya."""
    s = _terminar(cola, _sobre())
    sin = Historial(Almacen(str(tmp_path / "no-existe")), str(tmp_path / "no-existe"),
                    dias=30, maximo=2000, max_mb=20)
    r = Recolector(lambda: cola, sin)
    for _ in range(5):                                  # por más que insista: no se descarta
        assert r.pasada() == 0
    assert cola.terminado_pendiente() == s.job_id
    assert Recolector(lambda: cola, _historial(tmp_path)).pasada() == 1    # apareció el volumen


class _HistorialQueFalla:
    """Guarda recién después de fallar `veces` veces."""

    def __init__(self, real, veces):
        self._real, self.veces, self.intentos = real, veces, 0

    apagado = False

    def disponible(self):
        return True

    def guardar(self, sobre, archivos=None):
        self.intentos += 1
        if self.intentos <= self.veces:
            return False
        return self._real.guardar(sobre, archivos)

    def purgar(self):
        return 0


def test_si_no_se_pudo_guardar_el_aviso_queda_para_la_proxima(cola, tmp_path):
    h = _historial(tmp_path)
    s = _terminar(cola, _sobre())
    otro = _terminar(cola, _sobre())
    r = Recolector(lambda: cola, _HistorialQueFalla(h, veces=1))
    assert r.pasada() == 0                              # falló: no se saca de la lista…
    assert cola.terminado_pendiente() == s.job_id
    assert r.pasada() == 2                              # …y a la siguiente entran los dos
    assert {f["id"] for f in h.listar("angel")} == {s.job_id, otro.job_id}


def test_uno_que_nunca_se_puede_guardar_no_traba_la_lista_para_siempre(cola, tmp_path):
    h = _historial(tmp_path)
    malo = _terminar(cola, _sobre())
    bueno = _terminar(cola, _sobre())
    falla = _HistorialQueFalla(h, veces=3)
    r = Recolector(lambda: cola, falla)
    for _ in range(4):
        r.pasada()
    assert [f["id"] for f in h.listar("angel")] == [bueno.job_id]
    assert malo.job_id not in {f["id"] for f in h.listar("angel")}
    assert cola.terminado_pendiente() is None


def test_un_sobre_ilegible_no_traba_a_los_que_vienen_atras(cola, tmp_path):
    """Un sobre que la API no sabe leer (un worker más nuevo, por ejemplo) cuenta como una
    falla más: a la tercera se descarta, no deja a todos esperando hasta que venza."""
    h = _historial(tmp_path)
    cola._r.set("fisherboy:sobre:ilegible", "{esto no es un sobre")
    cola.avisar_terminado("ilegible")
    bueno = _terminar(cola, _sobre())
    r = Recolector(lambda: cola, h)
    for _ in range(4):
        r.pasada()
    assert [f["id"] for f in h.listar("angel")] == [bueno.job_id]
    assert cola.terminado_pendiente() is None


def test_si_guardar_revienta_tampoco_se_traba(cola, tmp_path):
    class _Revienta(_HistorialQueFalla):
        def guardar(self, sobre, archivos=None):
            if sobre.job_id == malo.job_id:
                raise RuntimeError("algo que nadie previó")
            return self._real.guardar(sobre, archivos)

    h = _historial(tmp_path)
    malo = _terminar(cola, _sobre())
    bueno = _terminar(cola, _sobre())
    r = Recolector(lambda: cola, _Revienta(h, veces=0))
    for _ in range(4):
        r.pasada()
    assert [f["id"] for f in h.listar("angel")] == [bueno.job_id]
    assert cola.terminado_pendiente() is None


def test_redis_caido_en_el_medio_no_descarta_nada(cola, tmp_path):
    """Que Redis no conteste no es culpa del trabajo: por más pasadas que falle, el aviso queda."""
    h = _historial(tmp_path)
    s = _terminar(cola, _sobre())

    class _SeCae:
        caida = True

        def __getattr__(self, nombre):
            return getattr(cola, nombre)

        def get(self, job_id):
            if self.caida:
                raise ConnectionError("redis no contestó")
            return cola.get(job_id)

    floja = _SeCae()
    r = Recolector(lambda: floja, h)
    for _ in range(5):
        assert r.pasada() == 0
    assert cola.terminado_pendiente() == s.job_id
    floja.caida = False
    assert r.pasada() == 1


def test_redis_caido_no_tumba_la_pasada(tmp_path):
    class _Caida:
        def terminado_pendiente(self):
            raise ConnectionError("redis caído")

    assert Recolector(lambda: _Caida(), _historial(tmp_path)).pasada() == 0

    def _sin_cola():
        raise ConnectionError("no hay redis")

    assert Recolector(_sin_cola, _historial(tmp_path)).pasada() == 0


# --------------------------------------------------------------------------- el hilo
def _esperar(condicion, segundos=3.0):
    limite = time.time() + segundos
    while time.time() < limite:
        if condicion():
            return True
        time.sleep(0.02)
    return False


def test_el_hilo_recoge_solo(cola, tmp_path):
    h = _historial(tmp_path)
    r = Recolector(lambda: cola, h, cada_s=0.05)
    assert r.arrancar() is True
    try:
        s = _terminar(cola, _sobre())
        assert _esperar(lambda: [f["id"] for f in h.listar("angel")] == [s.job_id])
    finally:
        r.detener()
    assert r.andando() is False
    _terminar(cola, _sobre())                           # ya detenido: no lo recoge
    time.sleep(0.2)
    assert len(h.listar("angel")) == 1


def test_si_el_almacen_aparece_despues_el_hilo_lo_aprovecha(cola, tmp_path):
    """El volumen puede tardar en estar: el hilo arranca igual y recoge cuando haya dónde."""
    class _Tarda(_HistorialQueFalla):
        hay = False

        def disponible(self):
            return self.hay

    h = _historial(tmp_path)
    tarda = _Tarda(h, veces=0)
    r = Recolector(lambda: cola, tarda, cada_s=0.05)
    assert r.arrancar() is True and r.andando() is True
    try:
        s = _terminar(cola, _sobre())
        time.sleep(0.2)
        assert h.listar("angel") == [] and cola.terminado_pendiente() == s.job_id
        tarda.hay = True
        assert _esperar(lambda: [f["id"] for f in h.listar("angel")] == [s.job_id])
    finally:
        r.detener()


def test_apagado_el_hilo_no_arranca(cola, tmp_path):
    apagado = Historial(Almacen(str(tmp_path)), str(tmp_path), dias=0, maximo=2000, max_mb=20)
    r = Recolector(lambda: cola, apagado, cada_s=0.05)
    assert r.arrancar() is False and r.andando() is False
    r.detener()                                         # no lanza


def test_el_hilo_purga_cada_tanto(cola, tmp_path):
    class _Cuenta(_HistorialQueFalla):
        purgas = 0

        def purgar(self):
            type(self).purgas += 1
            return 0

    r = Recolector(lambda: cola, _Cuenta(_historial(tmp_path), veces=0), cada_s=0.02, purga_s=0.05)
    r.arrancar()
    try:
        assert _esperar(lambda: _Cuenta.purgas >= 2)
    finally:
        r.detener()


# --------------------------------------------------------------------------- de dónde vino
def test_lo_que_sale_de_la_pantalla_dice_pantalla(client_factory, fake_queue):
    c = client_factory()
    job = c.post("/api/jobs", json={"url": URL}).json()["job_id"]
    assert fake_queue.get(job).meta["origen"] == "pantalla"
    assert c.get(f"/api/jobs/{job}").json()["meta"]["origen"] == "pantalla"


def test_lo_que_entra_con_api_token_dice_api(client_factory, fake_queue, monkeypatch):
    from app.security import auth
    monkeypatch.setattr(auth, "API_TOKEN", "secreto-de-prueba")
    monkeypatch.setattr(auth, "API_TOKEN_ROLE", "angel")
    r = client_factory().post("/api/jobs", json={"url": URL},
                              headers={"X-API-Key": "secreto-de-prueba"})
    assert fake_queue.get(r.json()["job_id"]).meta["origen"] == "api"


def test_lo_que_entra_por_mcp_dice_mcp(fake_queue):
    pytest.importorskip("fastmcp")
    from tests.test_mcp_http import _llamar_tool
    datos = _llamar_tool(fake_queue, "submit_job", {"url": "https://example.com/una"})
    assert fake_queue.get(datos["job_id"]).meta["origen"] == "mcp"


# --------------------------------------------------------------------------- en la app
@pytest.mark.parametrize("mcp", ["1", "0"])
def test_la_app_arranca_el_recolector_y_lo_detiene_al_salir(client_factory, tmp_path,
                                                            monkeypatch, mcp):
    monkeypatch.setenv("MCP_HTTP", mcp)
    c = client_factory(DATA_DIR=str(tmp_path))
    recolector = c.app.state.ctx.recolector
    assert recolector.andando() is False                # recién con la app andando
    with c:
        assert recolector.andando() is True
        assert c.get("/healthz").status_code == 200
    assert recolector.andando() is False


def test_sin_almacen_la_app_arranca_igual_y_los_avisos_esperan(client_factory, fake_queue, tmp_path):
    c = client_factory(DATA_DIR=str(tmp_path / "no-existe"))
    s = _terminar(fake_queue, _sobre())
    with c:
        assert c.get("/healthz").status_code == 200
        assert c.app.state.ctx.recolector.pasada() == 0
    assert c.app.state.ctx.historial.disponible() is False
    assert fake_queue.terminado_pendiente() == s.job_id


def test_lo_que_termina_llega_al_historial_de_la_app(client_factory, fake_queue, tmp_path):
    c = client_factory(DATA_DIR=str(tmp_path), HISTORIAL_MAX="7")
    job = c.post("/api/jobs", json={"url": URL}).json()["job_id"]
    s = fake_queue.get(job)
    assert s.meta.get("dueno")
    s.status = JobStatus.OK
    _terminar(fake_queue, s)
    ctx = c.app.state.ctx
    assert ctx.recolector.pasada() == 1
    assert [f["id"] for f in ctx.historial.listar(s.meta["dueno"])] == [job]
    assert ctx.historial.maximo == 7                    # los topes salen de la configuración
