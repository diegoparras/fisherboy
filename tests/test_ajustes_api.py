"""API del modelo de IA configurable: sólo `dios`, y la clave no sale nunca."""
from __future__ import annotations

import pytest

from app import ajustes_ia as aj
from app.extractors.llm_extract import LLMError
from app.security import auth

CLAVE = "clave-de-prueba-0123456789-abcd"
SECRETO = "secreto-de-prueba-para-firmar"
RUTA = "/api/ajustes/ia"
ENV = dict(LLM_API_BASE_URL="https://openrouter.ai/api/v1", LLM_API_KEY="env-" + CLAVE,
           LLM_MODEL="m-env")


def _como(monkeypatch, rol):
    monkeypatch.setattr(auth, "identity_from_request", lambda req: (rol, "jti-test" if rol else None))
    monkeypatch.setattr(auth, "role_from_request", lambda req: rol)


@pytest.fixture
def cliente(tmp_path, client_factory, monkeypatch):
    def _c(rol="dios", **env):
        _como(monkeypatch, rol)
        base = {"DATA_DIR": str(tmp_path), "SECRET_KEY": SECRETO}
        base.update(env)
        return client_factory(**base)
    return _c


# --- quién puede --------------------------------------------------------------------------
@pytest.mark.parametrize("rol", [None, "humano", "angel"])
def test_solo_dios(cliente, rol):
    c = cliente(rol)
    cuerpo = {"proveedor": "openai", "modelo": "m", "clave": CLAVE}
    assert c.get(RUTA).status_code == 403
    assert c.put(RUTA, json=cuerpo).status_code == 403
    assert c.delete(RUTA).status_code == 403
    assert c.post(RUTA + "/probar", json=cuerpo).status_code == 403
    # ...y no dejó nada guardado.
    _como_dios = cliente("dios")
    assert _como_dios.get(RUTA).json()["origen"] == "ninguno"


# --- guardar, leer, borrar ----------------------------------------------------------------
def test_guardar_leer_y_volver_al_entorno(cliente):
    c = cliente(**ENV)
    assert c.get(RUTA).json()["origen"] == "entorno"

    r = c.put(RUTA, json={"proveedor": "anthropic", "modelo": "claude-x", "clave": CLAVE})
    assert r.status_code == 200, r.text
    e = c.get(RUTA).json()
    assert (e["origen"], e["proveedor"], e["modelo"]) == ("pantalla", "anthropic", "claude-x")
    assert e["clave"] == {"configurada": True, "termina_en": CLAVE[-4:], "origen": "pantalla"}

    assert c.delete(RUTA).status_code == 200
    e = c.get(RUTA).json()
    assert (e["origen"], e["modelo"]) == ("entorno", "m-env")


def test_ninguna_respuesta_trae_la_clave(cliente):
    c = cliente(**ENV)
    cuerpo = {"proveedor": "openai", "modelo": "m", "clave": CLAVE}
    textos = [c.put(RUTA, json=cuerpo).text, c.get(RUTA).text, c.get("/api/me").text,
              c.put(RUTA, json={"proveedor": "inventado", "modelo": "m", "clave": CLAVE}).text,
              c.delete(RUTA).text, c.get(RUTA).text]
    for t in textos:
        assert CLAVE not in t and "gAAAA" not in t      # ni en claro ni cifrada


@pytest.mark.parametrize("cuerpo,pista", [
    ({"proveedor": "inventado", "modelo": "m", "clave": CLAVE}, "Proveedor"),
    ({"proveedor": "openai", "modelo": "", "clave": CLAVE}, "modelo"),
    ({"proveedor": "openai", "modelo": "m"}, "clave"),                       # cambia el destino
    ({"proveedor": "otro", "base_url": "https://10.0.0.5/v1", "modelo": "m", "clave": CLAVE}, "dirección"),
    ({"proveedor": "otro", "base_url": "http://llm.acme.example/v1", "modelo": "m", "clave": CLAVE}, "https"),
])
def test_guardar_invalido_da_400_con_el_motivo(cliente, cuerpo, pista):
    c = cliente(**ENV)
    r = c.put(RUTA, json=cuerpo)
    assert r.status_code == 400 and pista in r.json()["detail"]
    assert c.get(RUTA).json()["origen"] == "entorno"       # no cambió nada


@pytest.mark.parametrize("cuerpo", ["no es json", "[]", '"texto"', "null",
                                    '{"proveedor": 5, "modelo": ["m"]}',
                                    '{"proveedor": "openai", "modelo": "m", "clave": {"a": 1}}'])
def test_cuerpo_malformado_da_400(cliente, cuerpo):
    c = cliente()
    r = c.put(RUTA, content=cuerpo, headers={"content-type": "application/json"})
    assert r.status_code == 400
    r = c.post(RUTA + "/probar", content=cuerpo, headers={"content-type": "application/json"})
    assert r.status_code == 400


def test_sin_secret_key_explica_por_que_no_guarda(cliente):
    c = cliente(SECRET_KEY="")
    r = c.put(RUTA, json={"proveedor": "openai", "modelo": "m", "clave": CLAVE})
    assert r.status_code == 400 and "SECRET_KEY" in r.json()["detail"]


def test_carpeta_que_no_se_puede_escribir_da_503(cliente, tmp_path):
    ocupado = tmp_path / "no-es-carpeta"
    ocupado.write_text("x", encoding="utf-8")
    c = cliente(DATA_DIR=str(ocupado))
    r = c.put(RUTA, json={"proveedor": "openai", "modelo": "m", "clave": CLAVE})
    assert r.status_code == 503 and CLAVE not in r.text


def test_cambiar_solo_el_modelo_sobre_el_entorno(cliente):
    c = cliente(**ENV)
    assert c.put(RUTA, json={"proveedor": "openrouter", "modelo": "m-nuevo"}).status_code == 200
    e = c.get(RUTA).json()
    assert (e["origen"], e["modelo"], e["clave"]["origen"]) == ("pantalla", "m-nuevo", "entorno")


def test_guardar_publica_la_copia_para_el_worker(cliente, fake_queue):
    c = cliente()
    c.put(RUTA, json={"proveedor": "openai", "modelo": "m", "clave": CLAVE})
    copia = fake_queue._r.get(aj.CLAVE_REDIS)
    assert copia and CLAVE.encode() not in copia
    c.delete(RUTA)
    assert fake_queue._r.get(aj.CLAVE_REDIS) is None


# --- /api/me ------------------------------------------------------------------------------
def test_me_dice_si_hay_ia(cliente):
    assert cliente().get("/api/me").json()["ia"] is False
    assert cliente(**ENV).get("/api/me").json()["ia"] is True


# --- probar -------------------------------------------------------------------------------
modos = []      # con qué opciones se pidió el cliente en cada prueba


def _cliente_ia(monkeypatch, responder):
    vistos = []
    modos.clear()

    def falso(cfg, **kw):
        vistos.append(cfg)
        modos.append(kw)
        return responder
    monkeypatch.setattr(aj, "cliente_para", falso)
    return vistos


def test_probar_lo_que_se_esta_por_guardar_sin_guardarlo(cliente, monkeypatch):
    vistos = _cliente_ia(monkeypatch, lambda s, u: '{"ok": true}')
    c = cliente(**ENV)
    r = c.post(RUTA + "/probar", json={"proveedor": "anthropic", "modelo": "claude-x", "clave": CLAVE})
    assert r.status_code == 200, r.text
    cuerpo = r.json()
    assert cuerpo["ok"] is True and isinstance(cuerpo["ms"], int)
    assert (vistos[0].proveedor, vistos[0].modelo, vistos[0].clave) == ("anthropic", "claude-x", CLAVE)
    assert c.get(RUTA).json()["origen"] == "entorno"       # probar no guarda


def test_probar_sin_cuerpo_prueba_lo_vigente(cliente, monkeypatch):
    vistos = _cliente_ia(monkeypatch, lambda s, u: "cualquier texto sirve")
    r = cliente(**ENV).post(RUTA + "/probar", json={})
    assert r.json()["ok"] is True and vistos[0].modelo == "m-env"


def test_probar_sin_nada_configurado(cliente, monkeypatch):
    _cliente_ia(monkeypatch, lambda s, u: "x")
    r = cliente().post(RUTA + "/probar", json={})
    assert r.status_code == 200 and r.json()["ok"] is False


def test_probar_que_falla_cuenta_el_motivo_sin_la_clave(cliente, monkeypatch):
    def falla(s, u):
        # Un proveedor mal educado que repite la clave en su error.
        raise LLMError(f"El LLM respondió 401. clave={CLAVE}")
    _cliente_ia(monkeypatch, falla)
    r = cliente().post(RUTA + "/probar", json={"proveedor": "openai", "modelo": "m", "clave": CLAVE})
    cuerpo = r.json()
    assert r.status_code == 200 and cuerpo["ok"] is False
    assert "401" in cuerpo["detalle"] and CLAVE not in r.text


def test_probar_con_una_excepcion_cualquiera_no_filtra_nada(cliente, monkeypatch):
    def explota(s, u):
        raise RuntimeError(f"interno {CLAVE}")
    _cliente_ia(monkeypatch, explota)
    r = cliente().post(RUTA + "/probar", json={"proveedor": "openai", "modelo": "m", "clave": CLAVE})
    assert r.status_code == 200 and r.json()["ok"] is False and CLAVE not in r.text


def test_probar_invalido_da_400(cliente, monkeypatch):
    _cliente_ia(monkeypatch, lambda s, u: "x")
    r = cliente().post(RUTA + "/probar", json={"proveedor": "otro", "base_url": "https://10.0.0.5/v1",
                                               "modelo": "m", "clave": CLAVE})
    assert r.status_code == 400


def test_probar_tiene_limite_de_frecuencia(cliente, monkeypatch):
    _cliente_ia(monkeypatch, lambda s, u: "x")
    c = cliente(**ENV)
    estados = [c.post(RUTA + "/probar", json={}).status_code for _ in range(8)]
    assert estados[:6] == [200] * 6 and 429 in estados[6:]


def test_probar_pide_el_cliente_de_espera_corta(cliente, monkeypatch):
    _cliente_ia(monkeypatch, lambda s, u: "x")
    cliente(**ENV).post(RUTA + "/probar", json={})
    assert modos == [{"prueba": True}]


# --- con sesiones de verdad ---------------------------------------------------------------
def test_con_cookie_real_solo_entra_dios(tmp_path, client_factory, monkeypatch):
    """Sin reemplazar la autenticación: se entra con la clave de cada rol."""
    monkeypatch.setattr(auth, "_PASSWORDS", {"dios": "zeus-de-prueba", "angel": "gabriel-de-prueba",
                                             "humano": "juan-de-prueba"})
    monkeypatch.delenv("FISHERBOY_OPEN_GOD", raising=False)
    cuerpo = {"proveedor": "openai", "modelo": "m", "clave": CLAVE}
    for clave_rol, esperado in (("gabriel-de-prueba", 403), ("juan-de-prueba", 403), ("zeus-de-prueba", 200)):
        c = client_factory(DATA_DIR=str(tmp_path), SECRET_KEY=SECRETO, COOKIE_SECURE="0")
        assert c.get(RUTA).status_code == 403                         # todavía sin sesión
        assert c.post("/api/login", json={"key": clave_rol}).status_code == 200
        assert c.get(RUTA).status_code == esperado
        assert c.put(RUTA, json=cuerpo).status_code == esperado
        assert c.delete(RUTA).status_code == esperado
