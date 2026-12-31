"""El worker y el agente usan el modelo de IA vigente, no el que había al arrancar."""
from __future__ import annotations

import fakeredis
import pytest

from app import ajustes_ia as aj
from app import worker
from app.extractors.llm_extract import LLMError
from app.pipeline import PipelineDeps
from tests.conftest import make_settings

CLAVE = "clave-de-prueba-0123456789-abcd"
SECRETO = "secreto-de-prueba-para-firmar"
ENV = dict(LLM_API_BASE_URL="https://llm.acme.example/v1", LLM_API_KEY="env-" + CLAVE,
           LLM_MODEL="m-env")


@pytest.fixture(autouse=True)
def cliente_falso(monkeypatch):
    """`cliente_para` devuelve una función que cuenta con qué configuración se armó."""
    def falso(cfg, **kw):
        f = lambda system, user: f"{cfg.proveedor}|{cfg.modelo}|{cfg.clave}"  # noqa: E731
        f.cfg = cfg
        return f
    monkeypatch.setattr(aj, "cliente_para", falso)


def _api(tmp_path, r, **env):
    base = {"DATA_DIR": str(tmp_path), "SECRET_KEY": SECRETO}
    base.update(env)
    return aj.AjustesIA(make_settings(**base), redis=r)


def _worker_settings(**env):
    base = {"DATA_DIR": "/no/existe/en/el/worker", "SECRET_KEY": SECRETO}
    base.update(env)
    return make_settings(**base)


# --- completar_para_worker ----------------------------------------------------------------
def test_sin_copia_y_sin_entorno_no_hay_ia():
    assert aj.completar_para_worker(_worker_settings(), fakeredis.FakeStrictRedis()) is None


def test_sin_copia_usa_el_entorno():
    f = aj.completar_para_worker(_worker_settings(**ENV), fakeredis.FakeStrictRedis())
    assert (f.cfg.modelo, f.cfg.origen) == ("m-env", "entorno")


def test_con_copia_usa_lo_de_la_pantalla(tmp_path):
    r = fakeredis.FakeStrictRedis()
    _api(tmp_path, r).guardar(proveedor="anthropic", modelo="claude-x", clave=CLAVE)
    f = aj.completar_para_worker(_worker_settings(**ENV), r)
    assert (f.cfg.proveedor, f.cfg.modelo, f.cfg.clave) == ("anthropic", "claude-x", CLAVE)


def test_copia_sin_clave_hereda_la_del_entorno_del_worker(tmp_path):
    env = dict(LLM_API_BASE_URL="https://openrouter.ai/api/v1", LLM_API_KEY="env-" + CLAVE)
    r = fakeredis.FakeStrictRedis()
    _api(tmp_path, r, **env).guardar(proveedor="openrouter", modelo="m-nuevo")
    f = aj.completar_para_worker(_worker_settings(**env), r)
    assert (f.cfg.modelo, f.cfg.clave) == ("m-nuevo", "env-" + CLAVE)


@pytest.mark.parametrize("env_worker", [
    {"SECRET_KEY": "otro-secreto-distinto"},     # copiaron mal la SECRET_KEY
    {"SECRET_KEY": ""},                          # no la copiaron
])
def test_copia_que_no_se_puede_descifrar_falla_claro_y_no_cae_al_entorno(tmp_path, env_worker):
    r = fakeredis.FakeStrictRedis()
    _api(tmp_path, r).guardar(proveedor="anthropic", modelo="claude-x", clave=CLAVE)
    f = aj.completar_para_worker(_worker_settings(**{**ENV, **env_worker}), r)
    assert f is not None and not hasattr(f, "cfg")      # NO es el cliente del entorno
    with pytest.raises(LLMError, match="SECRET_KEY"):
        f("s", "u")
    assert r.exists(aj.MARCA_WORKER) and 0 < r.ttl(aj.MARCA_WORKER) <= 3600
    # ...y la pantalla se entera.
    assert "worker_no_lee" in _api(tmp_path, r).estado()["avisos"]


def test_copia_rota_falla_claro(tmp_path):
    r = fakeredis.FakeStrictRedis()
    r.set(aj.CLAVE_REDIS, "{no es json")
    f = aj.completar_para_worker(_worker_settings(**ENV), r)
    with pytest.raises(LLMError):
        f("s", "u")


def test_guardar_de_nuevo_limpia_la_marca_del_worker(tmp_path):
    r = fakeredis.FakeStrictRedis()
    a = _api(tmp_path, r)
    a.guardar(proveedor="anthropic", modelo="claude-x", clave=CLAVE)
    aj.completar_para_worker(_worker_settings(SECRET_KEY="otro-secreto-distinto"), r)
    assert r.exists(aj.MARCA_WORKER)
    a.guardar(proveedor="anthropic", modelo="claude-y", clave=CLAVE)
    assert not r.exists(aj.MARCA_WORKER)


def test_redis_caido_al_leer_la_copia_no_cae_al_entorno():
    # Sin poder leer Redis no se sabe qué se eligió en la pantalla: no se adivina.
    class Caido:
        def __getattr__(self, _n):
            def _f(*a, **k):
                raise ConnectionError("redis caído")
            return _f
    f = aj.completar_para_worker(_worker_settings(**ENV), Caido())
    assert not hasattr(f, "cfg")
    with pytest.raises(LLMError, match="Redis"):
        f("s", "u")


def test_sin_redis_a_mano_usa_el_entorno():
    assert aj.completar_para_worker(_worker_settings(**ENV), None).cfg.modelo == "m-env"


# --- el worker lo resuelve por trabajo ----------------------------------------------------
class _ColaFalsa:
    def __init__(self, r):
        self._r = r

    def get(self, job_id):
        class Sobre:
            meta = {}
            status = "pendiente"
        return Sobre()

    def save(self, sobre):
        pass

    def cancelado(self, job_id):
        return False

    def listo(self, job_id):
        pass


def test_el_worker_toma_el_cambio_en_el_trabajo_siguiente(tmp_path, monkeypatch):
    r = fakeredis.FakeStrictRedis()
    settings = _worker_settings(**ENV)
    deps = PipelineDeps(fetch=None, extract=None, anonymize_opaco=None)
    vistos = []
    monkeypatch.setattr(worker, "process_job",
                        lambda sobre, d: vistos.append(d.llm_complete and d.llm_complete.cfg.modelo) or sobre)
    cola = _ColaFalsa(r)

    worker.handle_one(cola, deps, settings, "j1")                       # todavía el entorno
    _api(tmp_path, r).guardar(proveedor="anthropic", modelo="claude-x", clave=CLAVE)
    worker.handle_one(cola, deps, settings, "j2")                       # sin reiniciar el worker
    _api(tmp_path, r).borrar()
    worker.handle_one(cola, deps, settings, "j3")                       # volvió al entorno
    assert vistos == ["m-env", "claude-x", "m-env"]


def test_el_worker_sin_ia_deja_none(monkeypatch):
    deps = PipelineDeps(fetch=None, extract=None, anonymize_opaco=None)
    deps.llm_complete = lambda s, u: "viejo"
    monkeypatch.setattr(worker, "process_job", lambda sobre, d: sobre)
    worker.handle_one(_ColaFalsa(fakeredis.FakeStrictRedis()), deps, _worker_settings(), "j1")
    assert deps.llm_complete is None


# --- el agente (API) ----------------------------------------------------------------------
def test_el_agente_arranca_con_lo_configurado_en_pantalla(tmp_path, client_factory, monkeypatch):
    from app.net import browser_agent as ba
    from app.security import auth
    monkeypatch.setattr(auth, "identity_from_request", lambda req: ("dios", "jti-test"))
    monkeypatch.setattr(auth, "role_from_request", lambda req: "dios")
    capturado = {}

    def falso(url, **kw):
        capturado.update(kw)

        class S:
            estado = "corriendo"
        return "tok", S()
    monkeypatch.setattr(ba, "abrir", falso)

    c = client_factory(DATA_DIR=str(tmp_path), SECRET_KEY=SECRETO,
                       AGENT_ALLOWED_DOMAINS="acme.example", **ENV)
    cuerpo = {"url": "https://acme.example/", "ia": True, "objetivo": "x"}
    assert c.post("/api/agent/start", json=cuerpo).status_code == 200
    assert capturado["llm_complete"].cfg.modelo == "m-env"                       # entorno

    aj.AjustesIA(make_settings(DATA_DIR=str(tmp_path), SECRET_KEY=SECRETO, **ENV)).guardar(
        proveedor="anthropic", modelo="claude-x", clave=CLAVE)
    assert c.post("/api/agent/start", json=cuerpo).status_code == 200
    assert capturado["llm_complete"].cfg.modelo == "claude-x"                    # sin reiniciar la API

    assert c.post("/api/agent/start", json={**cuerpo, "ia": False}).status_code == 200
    assert capturado["llm_complete"] is None
