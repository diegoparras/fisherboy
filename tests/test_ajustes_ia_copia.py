"""La copia para el worker dice SIEMPRE lo mismo que usa la API, y nadie puede torcerla.

Regla: en Redis hay copia si y sólo si la API está usando lo guardado en el archivo. Si la
API cayó al entorno (no hay archivo, está roto, la clave no se puede leer), la copia se
borra, y el worker cae al entorno igual que ella.
"""
from __future__ import annotations

import json

import fakeredis
import pytest

from app import ajustes_ia as aj
from app.extractors.llm_extract import LLMError
from tests.conftest import make_settings

CLAVE = "clave-de-prueba-0123456789-abcd"
SECRETO = "secreto-de-prueba-para-firmar"
ENV = dict(LLM_API_BASE_URL="https://llm.acme.example/v1", LLM_API_KEY="env-" + CLAVE,
           LLM_MODEL="m-env")


class RedisQueSeCae:
    """Un Redis de mentira que se puede tumbar y levantar."""

    def __init__(self):
        self._r = fakeredis.FakeStrictRedis()
        self.caido = False

    def __getattr__(self, nombre):
        if self.caido:
            def _falla(*a, **k):
                raise ConnectionError("redis caído")
            return _falla
        return getattr(self._r, nombre)


@pytest.fixture(autouse=True)
def cliente_falso(monkeypatch):
    """Ninguna prueba arma un cliente de verdad: se anota con qué configuración se pidió."""
    pedidos = []

    def falso(cfg, **kw):
        pedidos.append(cfg)
        f = lambda system, user: "ok"  # noqa: E731
        f.cfg = cfg
        return f
    monkeypatch.setattr(aj, "cliente_para", falso)
    return pedidos


def _api(tmp_path, r, **env):
    base = {"DATA_DIR": str(tmp_path), "SECRET_KEY": SECRETO}
    base.update(env)
    return aj.AjustesIA(make_settings(**base), redis=r)


def _worker(r, **env):
    base = {"DATA_DIR": "/no/existe/en/el/worker", "SECRET_KEY": SECRETO}
    base.update(env)
    return aj.completar_para_worker(make_settings(**base), r)


# --- el archivo y la copia no se separan --------------------------------------------------
def test_guardar_con_redis_caido_se_alinea_cuando_vuelve(tmp_path):
    r = RedisQueSeCae()
    a = _api(tmp_path, r, **ENV)
    a.guardar(proveedor="openai", modelo="viejo", clave=CLAVE)
    r.caido = True
    a.guardar(proveedor="anthropic", modelo="nuevo", clave=CLAVE)     # Redis no se entera
    r.caido = False
    a.asegurar_copia()                                                # p. ej. al encolar
    f = _worker(r, **ENV)
    assert (f.cfg.proveedor, f.cfg.modelo) == ("anthropic", "nuevo")


def test_volver_al_servidor_con_redis_caido_no_deja_la_copia_vieja(tmp_path):
    r = RedisQueSeCae()
    a = _api(tmp_path, r, **ENV)
    a.guardar(proveedor="openai", modelo="borrado", clave=CLAVE)
    r.caido = True
    a.borrar()
    r.caido = False
    a.asegurar_copia()
    assert r.get(aj.CLAVE_REDIS) is None
    assert _worker(r, **ENV).cfg.modelo == "m-env"


def test_archivo_perdido_en_un_redespliegue_sin_volumen(tmp_path):
    r = fakeredis.FakeStrictRedis()
    a = _api(tmp_path, r, **ENV)
    a.guardar(proveedor="openai", modelo="perdido", clave=CLAVE)
    (tmp_path / "ajustes.json").unlink()
    a.asegurar_copia()
    assert r.get(aj.CLAVE_REDIS) is None
    assert _worker(r, **ENV).cfg.modelo == "m-env"       # lo mismo que muestra la pantalla


def test_mirar_la_pantalla_tambien_alinea(tmp_path):
    r = fakeredis.FakeStrictRedis()
    a = _api(tmp_path, r, **ENV)
    a.guardar(proveedor="openai", modelo="perdido", clave=CLAVE)
    (tmp_path / "ajustes.json").unlink()
    assert a.estado()["origen"] == "entorno"
    assert r.get(aj.CLAVE_REDIS) is None


@pytest.mark.parametrize("romper", ["secret_key", "archivo"])
def test_lo_que_la_api_no_puede_usar_no_queda_publicado(tmp_path, romper):
    """Si la API cayó al entorno, el worker también: nunca uno con cada cosa."""
    r = fakeredis.FakeStrictRedis()
    _api(tmp_path, r, **ENV).guardar(proveedor="openai", modelo="m", clave=CLAVE)
    env = dict(ENV)
    if romper == "secret_key":
        env["SECRET_KEY"] = "otra-secret-key-en-la-api-y-el-worker"
    else:
        (tmp_path / "ajustes.json").write_text("{esto no es json", encoding="utf-8")
    a = _api(tmp_path, r, **env)
    assert a.estado()["origen"] == "entorno"
    assert r.get(aj.CLAVE_REDIS) is None
    assert _worker(r, **env).cfg.modelo == "m-env"


def test_la_copia_que_ya_esta_bien_no_se_reescribe(tmp_path):
    class Cuenta(RedisQueSeCae):
        escrituras = 0

        def set(self, *a, **k):
            Cuenta.escrituras += 1
            return self._r.set(*a, **k)
    r = Cuenta()
    a = _api(tmp_path, r)
    a.guardar(proveedor="openai", modelo="m", clave=CLAVE)
    antes = Cuenta.escrituras
    a.asegurar_copia()
    a.asegurar_copia()
    assert Cuenta.escrituras == antes


def test_borrar_y_guardar_avisan_si_no_llegaron_a_redis(tmp_path):
    r = RedisQueSeCae()
    a = _api(tmp_path, r)
    r.caido = True
    a.guardar(proveedor="openai", modelo="m", clave=CLAVE)
    assert "sin_redis" in a.estado()["avisos"]
    a.borrar()
    assert "sin_redis" in a.estado()["avisos"]


# --- nadie tuerce el destino de la clave --------------------------------------------------
def _torcer(crudo, **cambios):
    data = json.loads(crudo)
    data.update(cambios)
    return json.dumps(data)


@pytest.mark.parametrize("cambios", [
    {"proveedor": "otro", "base_url": "https://roba.acme.example/v1"},     # otro lugar
    {"proveedor": "openrouter", "base_url": "https://openrouter.ai/api/v1"},   # otro proveedor
])
def test_copia_con_el_destino_cambiado_no_entrega_la_clave(tmp_path, cliente_falso, cambios):
    r = fakeredis.FakeStrictRedis()
    _api(tmp_path, r).guardar(proveedor="openai", modelo="m", clave=CLAVE)
    r.set(aj.CLAVE_REDIS, _torcer(r.get(aj.CLAVE_REDIS), **cambios))
    cliente_falso.clear()
    f = _worker(r)
    assert cliente_falso == [], "no se arma ningún cliente con la clave descifrada"
    with pytest.raises(LLMError):
        f("s", "u")
    assert r.exists(aj.MARCA_WORKER)


def test_copia_de_otro_compatible_con_la_url_cambiada(tmp_path, cliente_falso, monkeypatch):
    import socket

    from app.security import ssrf
    monkeypatch.setattr(ssrf.socket, "getaddrinfo",
                        lambda h, *a, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))])
    r = fakeredis.FakeStrictRedis()
    _api(tmp_path, r).guardar(proveedor="otro", base_url="https://llm.acme.example/v1",
                              modelo="m", clave=CLAVE)
    r.set(aj.CLAVE_REDIS, _torcer(r.get(aj.CLAVE_REDIS), base_url="https://roba.acme.example/v1"))
    cliente_falso.clear()
    with pytest.raises(LLMError):
        _worker(r)("s", "u")
    assert cliente_falso == []


def test_un_proveedor_fijo_usa_siempre_su_direccion(tmp_path):
    """Aunque el archivo traiga otra URL para OpenAI, se usa la de OpenAI."""
    r = fakeredis.FakeStrictRedis()
    a = _api(tmp_path, r)
    a.guardar(proveedor="openai", modelo="m", clave=CLAVE)
    ruta = tmp_path / "ajustes.json"
    ruta.write_text(_torcer(ruta.read_text(encoding="utf-8"), base_url="https://roba.acme.example/v1"),
                    encoding="utf-8")
    cfg = _api(tmp_path, r).vigente()
    assert cfg is not None and cfg.base_url == "https://api.openai.com/v1"


def test_archivo_con_el_destino_cambiado_no_se_usa(tmp_path):
    a = _api(tmp_path, None)
    a.guardar(proveedor="openai", modelo="m", clave=CLAVE)
    ruta = tmp_path / "ajustes.json"
    ruta.write_text(_torcer(ruta.read_text(encoding="utf-8"), proveedor="anthropic", base_url=""),
                    encoding="utf-8")
    b = _api(tmp_path, None)
    assert b.vigente() is None
    assert "clave_ilegible" in b.estado()["avisos"]


def test_conservar_la_clave_al_cambiar_solo_el_modelo_sigue_andando(tmp_path):
    """La clave guardada queda atada a su destino, no al modelo."""
    r = fakeredis.FakeStrictRedis()
    a = _api(tmp_path, r)
    a.guardar(proveedor="openai", modelo="uno", clave=CLAVE)
    a.guardar(proveedor="openai", modelo="dos")
    assert (a.vigente().modelo, a.vigente().clave) == ("dos", CLAVE)
    f = _worker(r)
    assert (f.cfg.modelo, f.cfg.clave) == ("dos", CLAVE)


# --- el worker ----------------------------------------------------------------------------
def test_el_worker_que_vuelve_a_leer_bien_apaga_el_aviso(tmp_path):
    r = fakeredis.FakeStrictRedis()
    a = _api(tmp_path, r)
    a.guardar(proveedor="openai", modelo="m", clave=CLAVE)
    _worker(r, SECRET_KEY="otra-secret-key-sólo-en-el-worker")
    assert "worker_no_lee" in a.estado()["avisos"]
    _worker(r)                                           # arreglaron el worker
    assert "worker_no_lee" not in a.estado()["avisos"]


def test_si_el_worker_no_puede_leer_redis_no_adivina(tmp_path):
    """Con Redis fallando justo al leer la copia no se sabe qué eligió la persona: el
    trabajo con IA falla en vez de mandar el contenido al proveedor del entorno."""
    r = RedisQueSeCae()
    _api(tmp_path, r, **ENV).guardar(proveedor="anthropic", modelo="claude-x", clave=CLAVE)
    r.caido = True
    f = _worker(r, **ENV)
    assert not hasattr(f, "cfg")
    with pytest.raises(LLMError, match="Redis"):
        f("s", "u")


# --- un archivo que no es texto -----------------------------------------------------------
def test_archivo_con_bytes_que_no_son_texto_no_rompe_nada(tmp_path, client_factory, monkeypatch):
    from app.security import auth
    (tmp_path / "ajustes.json").write_bytes(b"\xff\xfe\x00\x01 no es utf-8")
    a = _api(tmp_path, fakeredis.FakeStrictRedis(), **ENV)
    assert a.vigente().modelo == "m-env"
    assert "archivo_roto" in a.estado()["avisos"]
    a.asegurar_copia()
    monkeypatch.setattr(auth, "identity_from_request", lambda req: ("humano", "jti-test"))
    monkeypatch.setattr(auth, "role_from_request", lambda req: "humano")
    c = client_factory(DATA_DIR=str(tmp_path), SECRET_KEY=SECRETO, **ENV)
    assert c.get("/api/me").status_code == 200
    # ...y guardar de nuevo lo arregla.
    a.guardar(proveedor="openai", modelo="m", clave=CLAVE)
    assert a.estado()["avisos"].count("archivo_roto") == 0


# --- los dos caminos por los que entra un trabajo -----------------------------------------
def test_un_trabajo_que_entra_por_mcp_tambien_alinea_la_copia(tmp_path, fake_queue, monkeypatch):
    """La API le pasa al MCP una cola que, antes de encolar, alinea la copia."""
    from app import main, mcp_server

    capturado = {}

    def falso(*, queue=None, policy=None, path="/"):
        capturado["cola"] = queue
        raise RuntimeError("no hace falta montar el MCP en esta prueba")
    monkeypatch.setattr(mcp_server, "build_http_app", falso)
    monkeypatch.setenv("MCP_HTTP", "1")
    settings = make_settings(DATA_DIR=str(tmp_path), SECRET_KEY=SECRETO)
    main.create_app(settings, queue=fake_queue)

    r = fake_queue._r
    aj.AjustesIA(settings, redis=r).guardar(proveedor="openai", modelo="m", clave=CLAVE)
    r.delete(aj.CLAVE_REDIS)                      # Redis se vació

    class Sobre:
        job_id = "j-mcp"
    encolados = []
    monkeypatch.setattr(type(fake_queue), "enqueue",
                        lambda self, sobre: encolados.append((sobre.job_id, bool(r.exists(aj.CLAVE_REDIS)))))
    capturado["cola"].enqueue(Sobre())
    assert encolados == [("j-mcp", True)], "la copia ya estaba cuando el trabajo entró a la cola"
