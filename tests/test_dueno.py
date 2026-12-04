"""De quién es un pedido: `auth.dueno_de` (dueño estable, etapa 1 de la 2.0).

Con el hub federado el dueño es la persona (`sub`); con clave por rol o con API_TOKEN, el
rol; un visitante anónimo (HUMAN_OPEN) no es dueño de nada.
"""
from __future__ import annotations

import pytest

from app.security import auth


class _Pedido:
    """Lo mínimo que `auth` le mira a un request."""

    def __init__(self, *, cookie: str | None = None, headers: dict | None = None):
        self.cookies = {auth.COOKIE_NAME: cookie} if cookie else {}
        self.headers = {k.lower(): v for k, v in (headers or {}).items()}


@pytest.fixture
def cerrado(monkeypatch):
    """Sin modos abiertos ni API_TOKEN: sólo vale una sesión firmada."""
    monkeypatch.setattr(auth, "_PASSWORDS", {"dios": "zeus", "angel": "gabriel", "humano": "eva"})
    monkeypatch.setattr(auth, "API_TOKEN", None)
    monkeypatch.delenv("FISHERBOY_OPEN_GOD", raising=False)
    monkeypatch.delenv("HUMAN_OPEN", raising=False)


# --------------------------------------------------------------------------- el token
def test_el_token_local_no_lleva_persona():
    p = auth.verify_token_payload(auth.make_token("angel"))
    assert p["role"] == "angel" and p["jti"]
    assert "sub" not in p and "nombre" not in p


def test_el_token_federado_lleva_persona_y_nombre():
    p = auth.verify_token_payload(auth.make_token("angel", sub="u-123", nombre="Ana"))
    assert (p["role"], p["sub"], p["nombre"]) == ("angel", "u-123", "Ana")


def test_el_nombre_se_recorta():
    p = auth.verify_token_payload(auth.make_token("dios", sub="u", nombre="n" * 500))
    assert len(p["nombre"]) == 80


def test_un_sub_largo_no_se_recorta_se_resume(cerrado):
    """Recortarlo haría que dos personas con el mismo comienzo fueran la misma dueña."""
    ana, beto = "x" * 300 + "ana", "x" * 300 + "beto"
    d_ana = auth.dueno_de(_Pedido(cookie=auth.make_token("angel", sub=ana)))
    d_beto = auth.dueno_de(_Pedido(cookie=auth.make_token("angel", sub=beto)))
    assert d_ana != d_beto and d_ana.startswith("p:") and len(d_ana) < 100
    assert d_ana == auth.dueno_de(_Pedido(cookie=auth.make_token("dios", sub=ana)))


def test_sub_vacio_es_como_no_tenerlo():
    p = auth.verify_token_payload(auth.make_token("dios", sub="  ", nombre=""))
    assert "sub" not in p and "nombre" not in p


# --------------------------------------------------------------------------- dueno_de
def test_con_clave_por_rol_el_dueno_es_el_rol(cerrado):
    assert auth.dueno_de(_Pedido(cookie=auth.make_token("angel"))) == "angel"


def test_dos_logins_del_mismo_rol_son_el_mismo_dueno(cerrado):
    a, b = auth.make_token("angel"), auth.make_token("angel")
    assert a != b
    assert auth.dueno_de(_Pedido(cookie=a)) == auth.dueno_de(_Pedido(cookie=b))


def test_con_el_hub_el_dueno_es_la_persona(cerrado):
    ana = _Pedido(cookie=auth.make_token("angel", sub="u-ana"))
    beto = _Pedido(cookie=auth.make_token("angel", sub="u-beto"))
    assert auth.dueno_de(ana) == "p:u-ana"
    assert auth.dueno_de(ana) != auth.dueno_de(beto)


def test_la_misma_persona_sigue_siendo_duena_al_volver_a_entrar(cerrado):
    antes = _Pedido(cookie=auth.make_token("angel", sub="u-ana"))
    despues = _Pedido(cookie=auth.make_token("dios", sub="u-ana"))     # hasta con otro rol
    assert auth.dueno_de(antes) == auth.dueno_de(despues) == "p:u-ana"


def test_una_persona_no_puede_llamarse_como_un_rol(cerrado):
    """El prefijo separa los dos mundos: un `sub` que diga 'dios' no es el rol dios."""
    assert auth.dueno_de(_Pedido(cookie=auth.make_token("humano", sub="dios"))) == "p:dios"


def test_el_token_por_bearer_vale_igual(cerrado):
    tok = auth.make_token("dios", sub="u-ana")
    assert auth.dueno_de(_Pedido(headers={"Authorization": f"Bearer {tok}"})) == "p:u-ana"


def test_con_api_token_el_dueno_es_su_rol(cerrado, monkeypatch):
    monkeypatch.setattr(auth, "API_TOKEN", "secreto-de-prueba")
    monkeypatch.setattr(auth, "API_TOKEN_ROLE", "angel")
    assert auth.dueno_de(_Pedido(headers={"X-API-Key": "secreto-de-prueba"})) == "angel"


def test_sin_sesion_no_hay_dueno(cerrado):
    assert auth.dueno_de(_Pedido()) is None
    assert auth.dueno_de(_Pedido(cookie="basura.firmada")) is None


def test_modo_abierto_de_desarrollo_es_dios(monkeypatch):
    monkeypatch.setattr(auth, "_PASSWORDS", {"dios": None, "angel": None, "humano": None})
    monkeypatch.setattr(auth, "API_TOKEN", None)
    monkeypatch.setenv("FISHERBOY_OPEN_GOD", "1")
    assert auth.dueno_de(_Pedido()) == "dios"


def test_el_visitante_anonimo_no_es_dueno_de_nada(monkeypatch):
    monkeypatch.setattr(auth, "_PASSWORDS", {"dios": None, "angel": None, "humano": None})
    monkeypatch.setattr(auth, "API_TOKEN", None)
    monkeypatch.delenv("FISHERBOY_OPEN_GOD", raising=False)
    monkeypatch.setenv("HUMAN_OPEN", "1")
    assert auth.role_from_request(_Pedido()) == "humano"       # entra…
    assert auth.dueno_de(_Pedido()) is None                    # …pero nada es suyo


def test_el_rol_sale_de_identity_from_request(cerrado, monkeypatch):
    """Los tests del resto de la app fijan la identidad parcheando esa función: el dueño
    tiene que respetarlo."""
    monkeypatch.setattr(auth, "identity_from_request", lambda req: ("humano", "jti-test"))
    assert auth.dueno_de(_Pedido()) == "humano"


# --------------------------------------------------------------------------- nombre_de
def test_nombre_de(cerrado):
    assert auth.nombre_de(_Pedido(cookie=auth.make_token("angel", sub="u", nombre="Ana"))) == "Ana"
    assert auth.nombre_de(_Pedido(cookie=auth.make_token("angel"))) is None
    assert auth.nombre_de(_Pedido()) is None


# --------------------------------------------------------------------------- bordes
def test_con_el_hub_una_sesion_sin_persona_es_solo_de_ese_login(cerrado, monkeypatch):
    """Con el hub no hay «rol compartido»: si la sesión no dice quién es (una cookie de antes
    de actualizar, o un hub que no manda `sub`), queda aislada por login, como siempre. Nunca
    cae al grupo del rol, donde la verían las demás personas de ese rol."""
    monkeypatch.setenv("AUTH_MODE", "federado")
    a, b = auth.make_token("angel"), auth.make_token("angel")
    d_a, d_b = auth.dueno_de(_Pedido(cookie=a)), auth.dueno_de(_Pedido(cookie=b))
    assert d_a == "s:" + auth.verify_token_payload(a)["jti"]
    assert d_a != d_b and "angel" not in (d_a, d_b)
    assert auth.dueno_de(_Pedido(cookie=auth.make_token("angel", sub="u-ana"))) == "p:u-ana"


def test_un_sub_que_no_identifica_no_cuenta_como_persona(cerrado, monkeypatch):
    monkeypatch.setenv("AUTH_MODE", "federado")
    for raro in (0, "", "   ", None):
        d = auth.dueno_de(_Pedido(cookie=auth.make_token("angel", sub=raro)))
        assert d.startswith("s:"), raro


def test_api_token_y_cookie_juntos_gana_el_token(cerrado, monkeypatch):
    monkeypatch.setattr(auth, "API_TOKEN", "secreto-de-prueba")
    monkeypatch.setattr(auth, "API_TOKEN_ROLE", "angel")
    pedido = _Pedido(cookie=auth.make_token("dios", sub="u-ana"),
                     headers={"X-API-Key": "secreto-de-prueba"})
    assert auth.role_from_request(pedido) == "angel"
    assert auth.dueno_de(pedido) == "angel"


def test_si_la_sesion_vence_en_el_medio_no_cae_al_rol(cerrado, monkeypatch):
    """El token se lee más de una vez: si vence entre lecturas, el pedido no puede terminar
    como dueño «angel» (el grupo compartido) siendo de una persona."""
    real, lecturas = auth.verify_token_payload, []

    def _vence_despues_de_la_primera(token):
        lecturas.append(1)
        return real(token) if len(lecturas) == 1 else None

    monkeypatch.setattr(auth, "verify_token_payload", _vence_despues_de_la_primera)
    assert auth.dueno_de(_Pedido(cookie=auth.make_token("angel", sub="u-ana"))) != "angel"
