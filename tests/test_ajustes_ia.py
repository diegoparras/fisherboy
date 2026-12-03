"""Modelo de IA configurable: guardado cifrado en un archivo y resolución de lo vigente."""
from __future__ import annotations

import json

import fakeredis
import pytest

from app import ajustes_ia as aj
from tests.conftest import make_settings

CLAVE = "clave-de-prueba-0123456789-abcd"      # inventada; 31 caracteres
SECRETO = "secreto-de-prueba-para-firmar"


def _ajustes(tmp_path, redis=None, **env):
    base = {"DATA_DIR": str(tmp_path), "SECRET_KEY": SECRETO}
    base.update(env)
    return aj.AjustesIA(make_settings(**base), redis=redis)


def _archivo(tmp_path):
    return tmp_path / "ajustes.json"


@pytest.fixture(autouse=True)
def dns_falso(monkeypatch):
    """Ninguna prueba consulta DNS de verdad: `*.acme.example` resuelve a una IP pública
    inventada, y cualquier otro nombre no resuelve."""
    import socket

    from app.security import ssrf

    def falso(host, *a, **k):
        if str(host).endswith(".acme.example"):
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))]
        raise socket.gaierror("no resuelve (prueba)")
    monkeypatch.setattr(ssrf.socket, "getaddrinfo", falso)


# --- ida y vuelta -------------------------------------------------------------------------
def test_guardar_y_leer(tmp_path):
    a = _ajustes(tmp_path)
    a.guardar(proveedor="openrouter", modelo="acme/modelo-1", clave=CLAVE, quien="dios")
    cfg = _ajustes(tmp_path).vigente()          # otra instancia: lee del disco
    assert (cfg.proveedor, cfg.modelo, cfg.clave) == ("openrouter", "acme/modelo-1", CLAVE)
    assert cfg.base_url == "https://openrouter.ai/api/v1"
    assert (cfg.origen, cfg.origen_clave) == ("pantalla", "pantalla")


def test_la_clave_no_queda_en_claro_ni_en_disco_ni_en_redis(tmp_path):
    r = fakeredis.FakeStrictRedis()
    _ajustes(tmp_path, redis=r).guardar(proveedor="openai", modelo="m", clave=CLAVE)
    assert CLAVE not in _archivo(tmp_path).read_text(encoding="utf-8")
    copia = r.get(aj.CLAVE_REDIS)
    assert copia and CLAVE.encode() not in copia


def test_repr_no_muestra_la_clave(tmp_path):
    a = _ajustes(tmp_path)
    cfg = a.guardar(proveedor="openai", modelo="m", clave=CLAVE)
    assert CLAVE not in repr(cfg) and CLAVE not in str(cfg)


def test_sin_nada_configurado_no_hay_vigente(tmp_path):
    a = _ajustes(tmp_path)
    assert a.vigente() is None
    assert a.estado()["origen"] == "ninguno"


# --- el entorno ---------------------------------------------------------------------------
def test_entorno_compatible(tmp_path):
    a = _ajustes(tmp_path, LLM_API_BASE_URL="https://llm.acme.example/v1/",
                 LLM_API_KEY=CLAVE, LLM_MODEL="m-env")
    cfg = a.vigente()
    assert (cfg.proveedor, cfg.base_url, cfg.modelo) == ("otro", "https://llm.acme.example/v1", "m-env")
    assert (cfg.origen, cfg.origen_clave) == ("entorno", "entorno")


def test_entorno_reconoce_openrouter_y_anthropic(tmp_path):
    a = _ajustes(tmp_path, LLM_API_BASE_URL="https://openrouter.ai/api/v1", LLM_API_KEY=CLAVE)
    assert a.vigente().proveedor == "openrouter"
    b = _ajustes(tmp_path, LLM_PROVIDER="anthropic", LLM_API_KEY=CLAVE, LLM_MODEL="claude-x")
    cfg = b.vigente()
    assert (cfg.proveedor, cfg.base_url, cfg.modelo) == ("anthropic", "", "claude-x")


def test_la_pantalla_le_gana_al_entorno_y_borrar_vuelve(tmp_path):
    r = fakeredis.FakeStrictRedis()
    env = dict(LLM_API_BASE_URL="https://llm.acme.example/v1", LLM_API_KEY=CLAVE, LLM_MODEL="m-env")
    a = _ajustes(tmp_path, redis=r, **env)
    a.guardar(proveedor="anthropic", modelo="claude-x", clave="otra-" + CLAVE)
    assert a.vigente().proveedor == "anthropic"
    a.borrar()
    assert a.vigente().modelo == "m-env"
    assert not _archivo(tmp_path).exists() and r.get(aj.CLAVE_REDIS) is None


def test_cambiar_solo_el_modelo_no_copia_la_clave_del_entorno(tmp_path):
    env = dict(LLM_API_BASE_URL="https://openrouter.ai/api/v1", LLM_API_KEY=CLAVE, LLM_MODEL="m-env")
    a = _ajustes(tmp_path, **env)
    a.guardar(proveedor="openrouter", modelo="m-nuevo")
    guardado = json.loads(_archivo(tmp_path).read_text(encoding="utf-8"))
    assert guardado["clave_cifrada"] == ""
    cfg = _ajustes(tmp_path, **env).vigente()
    assert (cfg.modelo, cfg.clave, cfg.origen, cfg.origen_clave) == ("m-nuevo", CLAVE, "pantalla", "entorno")


def test_cambiar_solo_el_modelo_funciona_sin_secret_key(tmp_path):
    env = dict(LLM_API_BASE_URL="https://openrouter.ai/api/v1", LLM_API_KEY=CLAVE, SECRET_KEY="")
    a = _ajustes(tmp_path, **env)
    a.guardar(proveedor="openrouter", modelo="m-nuevo")
    assert a.vigente().modelo == "m-nuevo"


def test_sin_secret_key_no_se_guarda_una_clave(tmp_path):
    a = _ajustes(tmp_path, SECRET_KEY="")
    with pytest.raises(aj.AjusteInvalido, match="SECRET_KEY"):
        a.guardar(proveedor="openai", modelo="m", clave=CLAVE)
    assert not _archivo(tmp_path).exists()


# --- la clave no viaja a otro destino -----------------------------------------------------
def test_cambiar_de_proveedor_sin_clave_se_rechaza(tmp_path):
    a = _ajustes(tmp_path)
    a.guardar(proveedor="openrouter", modelo="m", clave=CLAVE)
    with pytest.raises(aj.AjusteInvalido, match="clave"):
        a.guardar(proveedor="openai", modelo="m")
    assert a.vigente().proveedor == "openrouter"       # no cambió nada


def test_cambiar_la_url_sin_clave_se_rechaza(tmp_path):
    a = _ajustes(tmp_path)
    a.guardar(proveedor="otro", base_url="https://llm.acme.example/v1", modelo="m", clave=CLAVE)
    with pytest.raises(aj.AjusteInvalido, match="clave"):
        a.guardar(proveedor="otro", base_url="https://otro.acme.example/v1", modelo="m")
    assert a.vigente().base_url == "https://llm.acme.example/v1"


def test_mismo_destino_sin_clave_conserva_la_guardada(tmp_path):
    a = _ajustes(tmp_path)
    a.guardar(proveedor="openrouter", modelo="m1", clave=CLAVE)
    a.guardar(proveedor="openrouter", modelo="m2")
    cfg = _ajustes(tmp_path).vigente()
    assert (cfg.modelo, cfg.clave, cfg.origen_clave) == ("m2", CLAVE, "pantalla")


def test_sin_clave_en_ningun_lado_se_rechaza(tmp_path):
    with pytest.raises(aj.AjusteInvalido, match="clave"):
        _ajustes(tmp_path).guardar(proveedor="openai", modelo="m")


# --- validación ---------------------------------------------------------------------------
@pytest.mark.parametrize("url", [
    "http://llm.acme.example/v1",             # sin cifrar
    "https://usuario:clave@llm.acme.example/v1",
    "https://127.0.0.1/v1", "https://10.0.0.5/v1", "https://169.254.169.254/latest",
    "https://[::1]/v1", "ftp://llm.acme.example/v1", "", "no-es-una-url",
    "https://llm.acme.example/v1?x=1", "https://llm.acme.example/v1#f",
    "https://no-resuelve.invalid/v1", "https://llm.acme.example:99999/v1",
])
def test_otro_compatible_rechaza_urls_peligrosas(tmp_path, url):
    with pytest.raises(aj.AjusteInvalido):
        _ajustes(tmp_path).guardar(proveedor="otro", base_url=url, modelo="m", clave=CLAVE)
    assert not _archivo(tmp_path).exists()


def test_la_url_del_entorno_se_acepta_aunque_sea_interna(tmp_path):
    env = dict(LLM_API_BASE_URL="http://10.0.0.5:11434/v1", LLM_API_KEY=CLAVE, LLM_MODEL="m-env")
    a = _ajustes(tmp_path, **env)
    a.guardar(proveedor="otro", base_url="http://10.0.0.5:11434/v1/", modelo="m-nuevo")
    cfg = a.vigente()
    assert (cfg.base_url, cfg.modelo) == ("http://10.0.0.5:11434/v1", "m-nuevo")


def test_los_proveedores_fijos_ignoran_la_url_que_llega(tmp_path):
    a = _ajustes(tmp_path)
    cfg = a.guardar(proveedor="openai", base_url="https://10.0.0.5/v1", modelo="m", clave=CLAVE)
    assert cfg.base_url == "https://api.openai.com/v1"


@pytest.mark.parametrize("kw", [
    {"proveedor": "inventado", "modelo": "m"},
    {"proveedor": "openai", "modelo": ""},
    {"proveedor": "openai", "modelo": "   "},
    {"proveedor": "openai", "modelo": "con espacios"},
    {"proveedor": "openai", "modelo": "m" * 201},
    {"proveedor": "openai", "modelo": "m\nx"},
])
def test_proveedor_o_modelo_invalidos(tmp_path, kw):
    with pytest.raises(aj.AjusteInvalido):
        _ajustes(tmp_path).guardar(clave=CLAVE, **kw)


def test_la_url_del_entorno_se_acepta_aunque_el_entorno_no_tenga_clave(tmp_path):
    # Un servidor propio dentro de la red, con la clave escrita desde la pantalla.
    a = _ajustes(tmp_path, LLM_API_BASE_URL="http://10.0.0.5:11434/v1")
    a.guardar(proveedor="otro", base_url="http://10.0.0.5:11434/v1", modelo="m", clave=CLAVE)
    assert a.vigente().base_url == "http://10.0.0.5:11434/v1"


@pytest.mark.parametrize("url", ["https://llm.acme.\texample/v1", "https://llm.acme.example/v1 x",
                                 "https://llm.acme.example/\nv1"])
def test_una_url_con_espacios_se_rechaza_al_guardar(tmp_path, url):
    # Si pasara, reventaría recién al usarla, en medio de un trabajo.
    with pytest.raises(aj.AjusteInvalido):
        _ajustes(tmp_path).guardar(proveedor="otro", base_url=url, modelo="m", clave=CLAVE)


def test_clave_demasiado_larga_o_con_saltos(tmp_path):
    for mala in ("x" * 501, "abc\ndef" + CLAVE, "clavé-con-acento-" + CLAVE, "a b" + CLAVE):
        with pytest.raises(aj.AjusteInvalido):
            _ajustes(tmp_path).guardar(proveedor="openai", modelo="m", clave=mala)


# --- lo que se rompe en la vida real ------------------------------------------------------
@pytest.mark.parametrize("contenido", ["", "{", "[]", "null", '"texto"', '{"v": 1}',
                                       '{"proveedor": "openai", "modelo": 5}',
                                       '{"proveedor": "inventado", "modelo": "m", "base_url": ""}'])
def test_archivo_roto_vuelve_al_entorno_sin_romper(tmp_path, contenido):
    _archivo(tmp_path).write_text(contenido, encoding="utf-8")
    a = _ajustes(tmp_path, LLM_API_BASE_URL="https://llm.acme.example/v1", LLM_API_KEY=CLAVE)
    assert a.vigente().origen == "entorno"
    e = a.estado()
    assert e["origen"] == "entorno" and "archivo_roto" in e["avisos"]


def test_secret_key_cambiada_vuelve_al_entorno_y_avisa(tmp_path):
    _ajustes(tmp_path).guardar(proveedor="openrouter", modelo="m", clave=CLAVE)
    b = _ajustes(tmp_path, SECRET_KEY="otro-secreto-distinto", LLM_API_BASE_URL="https://llm.acme.example/v1",
                 LLM_API_KEY="env-" + CLAVE, LLM_MODEL="m-env")
    assert b.vigente().modelo == "m-env"
    assert "clave_ilegible" in b.estado()["avisos"]


def test_archivo_sin_clave_y_entorno_que_ya_no_coincide(tmp_path):
    env = dict(LLM_API_BASE_URL="https://openrouter.ai/api/v1", LLM_API_KEY=CLAVE)
    _ajustes(tmp_path, **env).guardar(proveedor="openrouter", modelo="m-nuevo")
    b = _ajustes(tmp_path, LLM_API_BASE_URL="https://api.openai.com/v1", LLM_API_KEY=CLAVE, LLM_MODEL="m-env")
    assert b.vigente().modelo == "m-env"
    assert "sin_clave" in b.estado()["avisos"]


def test_data_dir_que_no_se_puede_escribir(tmp_path):
    ocupado = tmp_path / "no-es-carpeta"
    ocupado.write_text("x", encoding="utf-8")
    a = aj.AjustesIA(make_settings(DATA_DIR=str(ocupado), SECRET_KEY=SECRETO))
    with pytest.raises(aj.NoSePudoGuardar):
        a.guardar(proveedor="openai", modelo="m", clave=CLAVE)


def test_guardar_crea_la_carpeta_si_falta(tmp_path):
    a = aj.AjustesIA(make_settings(DATA_DIR=str(tmp_path / "nueva" / "data"), SECRET_KEY=SECRETO))
    a.guardar(proveedor="openai", modelo="m", clave=CLAVE)
    assert a.vigente().modelo == "m"


def test_redis_caido_no_impide_guardar(tmp_path):
    class Caido:
        def __getattr__(self, _n):
            def _f(*a, **k):
                raise ConnectionError("redis caído")
            return _f
    a = _ajustes(tmp_path, redis=Caido())
    a.guardar(proveedor="openai", modelo="m", clave=CLAVE)
    assert a.vigente().modelo == "m"
    assert "sin_redis" in a.estado()["avisos"]
    a.asegurar_copia()      # no lanza


# --- el estado que ve la pantalla ---------------------------------------------------------
def test_estado_nunca_trae_la_clave(tmp_path):
    a = _ajustes(tmp_path)
    a.guardar(proveedor="openrouter", modelo="acme/m", clave=CLAVE)
    e = a.estado()
    crudo = json.dumps(e)
    assert CLAVE not in crudo and "gAAAA" not in crudo
    assert e["origen"] == "pantalla" and e["proveedor"] == "openrouter" and e["modelo"] == "acme/m"
    assert e["clave"] == {"configurada": True, "termina_en": CLAVE[-4:], "origen": "pantalla"}
    assert e["puede_guardar_clave"] is True
    assert set(e["proveedores"]) == {"openrouter", "openai", "anthropic", "otro"}


def test_estado_no_muestra_el_final_de_una_clave_corta(tmp_path):
    a = _ajustes(tmp_path)
    a.guardar(proveedor="openai", modelo="m", clave="corta-123")
    assert a.estado()["clave"]["termina_en"] == ""


def test_estado_avisa_sin_secret_key_y_sin_volumen(tmp_path):
    e = _ajustes(tmp_path, SECRET_KEY="").estado()
    assert "sin_secret_key" in e["avisos"] and e["puede_guardar_clave"] is False
    assert e["volumen"] is False and "sin_volumen" in e["avisos"]     # tmp_path no es un montaje


# --- la copia para el worker --------------------------------------------------------------
def test_asegurar_copia_la_repone_si_falta(tmp_path):
    r = fakeredis.FakeStrictRedis()
    a = _ajustes(tmp_path, redis=r)
    a.guardar(proveedor="openai", modelo="m", clave=CLAVE)
    r.flushall()
    a.asegurar_copia()
    assert json.loads(r.get(aj.CLAVE_REDIS))["modelo"] == "m"


def test_asegurar_copia_sin_archivo_no_publica_nada(tmp_path):
    r = fakeredis.FakeStrictRedis()
    _ajustes(tmp_path, redis=r).asegurar_copia()
    assert r.get(aj.CLAVE_REDIS) is None
