"""El ingreso por el hub federado deja a la persona en la sesión (dueño estable)."""
from __future__ import annotations

from app.security import auth


class _HubFalso:
    """Cliente OIDC de mentira: no sale a la red y entrega los claims que le pasan."""

    def __init__(self, claims: dict):
        self.claims = claims

    def unsign(self, valor):
        return {"verifier": "v", "state": "estado", "nonce": "n"} if valor == "tx" else None

    def exchange(self, code, verifier):
        return {"id_token": "id", "access_token": "acceso"}

    def verify_jwt(self, token, audience=None, nonce=None):
        return dict(self.claims)


def _entrar(client_factory, claims: dict):
    """Hace el callback del hub con esos claims; devuelve (cliente, payload de la sesión)."""
    c = client_factory(AUTH_MODE="federado", LOCKATUS_ISSUER="https://hub.example",
                       LOCKATUS_REDIRECT_URI="https://fb.example/auth/callback",
                       COOKIE_SECURE="0")
    c.app.state.lk = _HubFalso(claims)
    c.cookies.set("fb_oidc", "tx")
    r = c.get("/auth/callback?code=c&state=estado", follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == "/"
    return c, auth.verify_token_payload(r.cookies[auth.COOKIE_NAME])


def test_el_callback_deja_a_la_persona_en_la_sesion(client_factory):
    _, p = _entrar(client_factory, {"sub": "u-ana", "name": "Ana Pérez", "role": "editor"})
    assert (p["role"], p["sub"], p["nombre"]) == ("angel", "u-ana", "Ana Pérez")


def test_sin_name_se_usa_el_usuario(client_factory):
    _, p = _entrar(client_factory, {"sub": "u-ana", "preferred_username": "ana", "role": "dios"})
    assert p["nombre"] == "ana"


def test_sin_name_ni_usuario_se_usa_el_correo(client_factory):
    _, p = _entrar(client_factory, {"sub": "u-ana", "email": "ana@example.com", "role": "dios"})
    assert p["nombre"] == "ana@example.com"


def test_un_hub_que_no_dice_quien_es_deja_la_sesion_aislada(client_factory, monkeypatch):
    """Sin `sub` no hay persona: la sesión vale, pero lo que guarde es sólo de ese login."""
    monkeypatch.setenv("AUTH_MODE", "federado")
    monkeypatch.delenv("FISHERBOY_OPEN_GOD", raising=False)
    c, p = _entrar(client_factory, {"role": "editor"})
    assert p["role"] == "angel" and "sub" not in p and "nombre" not in p
    job = c.post("/api/jobs", json={"url": "https://1.1.1.1/"}).json()["job_id"]
    assert c.app.state.queue.get(job).meta["dueno"] == "s:" + p["jti"]


def test_me_dice_el_nombre_de_quien_entro_por_el_hub(client_factory, monkeypatch):
    monkeypatch.delenv("FISHERBOY_OPEN_GOD", raising=False)
    c, _ = _entrar(client_factory, {"sub": "u-ana", "name": "Ana Pérez", "role": "dios"})
    d = c.get("/api/me").json()
    assert d["role"] == "dios" and d["nombre"] == "Ana Pérez"


def test_me_no_inventa_un_nombre_con_clave_por_rol(client_factory, monkeypatch):
    monkeypatch.setattr(auth, "_PASSWORDS", {"dios": "zeus", "angel": None, "humano": None})
    c = client_factory(COOKIE_SECURE="0")
    assert c.post("/api/login", json={"key": "zeus"}).status_code == 200
    assert "nombre" not in c.get("/api/me").json()
