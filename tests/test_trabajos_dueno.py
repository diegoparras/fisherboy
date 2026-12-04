"""Los trabajos son del dueño, no del login (dueño estable, etapa 1 de la 2.0).

Quien vuelve a entrar sigue viendo lo suyo. Con el hub federado cada persona ve sólo lo
propio; con clave por rol, quienes comparten la clave comparten los trabajos de ese rol.
"""
from __future__ import annotations

import asyncio

import pytest

from app.models import Rol, Sobre
from app.security import auth

URL = "https://1.1.1.1/"


@pytest.fixture
def cerrado(monkeypatch):
    """Sin modos abiertos ni API_TOKEN: sólo vale una sesión firmada."""
    monkeypatch.setattr(auth, "_PASSWORDS", {"dios": "zeus", "angel": "gabriel", "humano": "eva"})
    monkeypatch.setattr(auth, "API_TOKEN", None)
    monkeypatch.delenv("FISHERBOY_OPEN_GOD", raising=False)
    monkeypatch.delenv("HUMAN_OPEN", raising=False)


def _como(cliente, token):
    """Pasa a hablar como quien tiene esa sesión."""
    cliente.cookies.clear()
    if token:
        cliente.cookies.set(auth.COOKIE_NAME, token)
    return cliente


def _encolar(cliente, **extra) -> str:
    r = cliente.post("/api/jobs", json={"url": URL, **extra})
    assert r.status_code == 202, r.text
    return r.json()["job_id"]


# --------------------------------------------------------------------------- clave por rol
def test_otro_login_del_mismo_rol_ve_el_trabajo(client_factory, cerrado):
    """Decisión 1 del diseño: con clave por rol el dueño es el rol. Es lo que deja seguir
    viendo un trabajo después de que venza la sesión (12 horas) y haya que volver a entrar."""
    c = client_factory(COOKIE_SECURE="0")
    job = _encolar(_como(c, auth.make_token("angel")))
    assert _como(c, auth.make_token("angel")).get(f"/api/jobs/{job}").status_code == 200


def test_un_rol_mas_bajo_no_ve_el_trabajo_de_otro_rol(client_factory, cerrado):
    c = client_factory(COOKIE_SECURE="0")
    job = _encolar(_como(c, auth.make_token("angel")))
    assert _como(c, auth.make_token("humano")).get(f"/api/jobs/{job}").status_code == 404


def test_dios_ve_cualquier_trabajo_por_su_id(client_factory, cerrado):
    c = client_factory(COOKIE_SECURE="0")
    job = _encolar(_como(c, auth.make_token("angel", sub="u-ana")))
    assert _como(c, auth.make_token("dios")).get(f"/api/jobs/{job}").status_code == 200


# --------------------------------------------------------------------------- hub federado
def test_con_el_hub_otra_persona_del_mismo_rol_no_lo_ve(client_factory, cerrado):
    c = client_factory(COOKIE_SECURE="0")
    job = _encolar(_como(c, auth.make_token("angel", sub="u-ana")))
    r = _como(c, auth.make_token("angel", sub="u-beto")).get(f"/api/jobs/{job}")
    assert r.status_code == 404 and r.json()["detail"] == "job no encontrado"


def test_con_el_hub_la_misma_persona_lo_ve_al_volver_a_entrar(client_factory, cerrado):
    c = client_factory(COOKIE_SECURE="0")
    job = _encolar(_como(c, auth.make_token("angel", sub="u-ana")))
    assert _como(c, auth.make_token("angel", sub="u-ana")).get(f"/api/jobs/{job}").status_code == 200


def test_quien_entro_por_el_hub_no_ve_los_trabajos_del_rol(client_factory, cerrado):
    """Una persona del hub y el rol compartido son dueños distintos, aunque el rol coincida."""
    c = client_factory(COOKIE_SECURE="0")
    job = _encolar(_como(c, auth.make_token("angel")))
    assert _como(c, auth.make_token("angel", sub="u-ana")).get(f"/api/jobs/{job}").status_code == 404


def test_los_archivos_del_trabajo_siguen_la_misma_regla(client_factory, cerrado):
    c = client_factory(COOKIE_SECURE="0")
    job = _encolar(_como(c, auth.make_token("angel", sub="u-ana")))
    ajeno = _como(c, auth.make_token("angel", sub="u-beto")).get(f"/api/jobs/{job}/artifacts/x.png")
    assert ajeno.status_code == 404 and ajeno.json()["detail"] == "job no encontrado"
    propio = _como(c, auth.make_token("angel", sub="u-ana")).get(f"/api/jobs/{job}/artifacts/x.png")
    assert propio.status_code == 404 and "no es de este job" in propio.json()["detail"]


# --------------------------------------------------------------------------- lo que se guarda
def test_el_sobre_guarda_al_dueno_y_no_lo_muestra(client_factory, cerrado, fake_queue):
    c = client_factory(COOKIE_SECURE="0")
    job = _encolar(_como(c, auth.make_token("angel", sub="u-ana")))
    assert fake_queue.get(job).meta["dueno"] == "p:u-ana"
    meta = c.get(f"/api/jobs/{job}").json()["meta"]
    assert "dueno" not in meta and "owner_jti" not in meta


def test_con_api_token_el_trabajo_es_del_rol_del_token(client_factory, cerrado, monkeypatch, fake_queue):
    monkeypatch.setattr(auth, "API_TOKEN", "secreto-de-prueba")
    monkeypatch.setattr(auth, "API_TOKEN_ROLE", "angel")
    c = _como(client_factory(COOKIE_SECURE="0"), None)
    r = c.post("/api/jobs", json={"url": URL}, headers={"X-API-Key": "secreto-de-prueba"})
    assert r.status_code == 202
    assert fake_queue.get(r.json()["job_id"]).meta["dueno"] == "angel"


def test_lo_que_entra_por_mcp_es_del_rol_del_servidor(fake_queue, monkeypatch):
    pytest.importorskip("fastmcp")
    from fastmcp import Client

    from app.mcp_server import build_server
    from app.privacy_policy import get_policy
    from tests.conftest import make_settings
    monkeypatch.setenv("MCP_ROLE", "angel")
    mcp = build_server(queue=fake_queue, policy=get_policy(make_settings().privacy_matrix_path))

    async def _correr():
        async with Client(mcp) as cli:
            res = await cli.call_tool("submit_job", {"url": "https://example.com/una", "rol": "humano"})
            return res.data if hasattr(res, "data") else res

    sobre = fake_queue.get(asyncio.run(_correr())["job_id"])
    assert sobre.rol.value == "humano"          # el pedido bajó de rol…
    assert sobre.meta["dueno"] == "angel"       # …pero el dueño es el del servidor


# --------------------------------------------------------------------------- lo de antes
def test_un_trabajo_anterior_se_sigue_controlando_por_login(client_factory, cerrado, fake_queue):
    """Un sobre encolado antes de actualizar sólo trae `owner_jti`: vale la regla vieja hasta
    que venza (24 horas)."""
    de_ana, de_beto = auth.make_token("angel"), auth.make_token("angel")
    viejo = Sobre(job_id="viejo-0001", source_url=URL, rol=Rol("angel"), privacy_mode="opaco")
    viejo.meta["owner_jti"] = auth.verify_token_payload(de_ana)["jti"]
    fake_queue.enqueue(viejo)
    c = client_factory(COOKIE_SECURE="0")
    assert _como(c, de_ana).get("/api/jobs/viejo-0001").status_code == 200
    assert _como(c, de_beto).get("/api/jobs/viejo-0001").status_code == 404


# --------------------------------------------------------------------------- sin dueño
@pytest.fixture
def anonimo(monkeypatch):
    """HUMAN_OPEN: cualquiera entra como humano, sin sesión."""
    monkeypatch.setattr(auth, "_PASSWORDS", {"dios": None, "angel": None, "humano": None})
    monkeypatch.setattr(auth, "API_TOKEN", None)
    monkeypatch.delenv("FISHERBOY_OPEN_GOD", raising=False)
    monkeypatch.setenv("HUMAN_OPEN", "1")


def test_el_trabajo_de_un_visitante_anonimo_no_tiene_dueno(client_factory, anonimo, fake_queue):
    c = _como(client_factory(), None)
    job = _encolar(c, privacy_mode="opaco")
    assert "dueno" not in fake_queue.get(job).meta
    assert c.get(f"/api/jobs/{job}").status_code == 200       # se pide por su id, como siempre


def test_un_visitante_anonimo_no_usa_sesiones_guardadas(client_factory, anonimo):
    """Sin dueño no hay «mis sesiones»: si no, todos los anónimos compartirían las de todos."""
    c = _como(client_factory(), None)
    r = c.post("/api/jobs", json={"url": URL, "privacy_mode": "opaco", "session": "mi-sitio"})
    assert r.status_code == 403 and "iniciar sesión" in r.json()["detail"]


# --------------------------------------------------------------------------- bordes
def test_con_el_hub_una_cookie_sin_persona_no_comparte_con_el_rol(client_factory, cerrado,
                                                                 monkeypatch):
    """Las primeras horas después de actualizar, quien ya había entrado por el hub tiene una
    cookie sin `sub`. No puede pasar a compartir trabajos con las demás personas de su rol."""
    monkeypatch.setenv("AUTH_MODE", "federado")
    de_ana, de_beto = auth.make_token("angel"), auth.make_token("angel")
    c = client_factory(COOKIE_SECURE="0")
    job = _encolar(_como(c, de_ana))
    assert _como(c, de_beto).get(f"/api/jobs/{job}").status_code == 404
    assert _como(c, de_ana).get(f"/api/jobs/{job}").status_code == 200


def test_bajar_de_rol_en_el_pedido_no_cambia_el_dueno(client_factory, cerrado, fake_queue):
    c = client_factory(COOKIE_SECURE="0")
    job = _encolar(_como(c, auth.make_token("angel", sub="u-ana")), rol="humano")
    sobre = fake_queue.get(job)
    assert sobre.rol.value == "humano" and sobre.meta["dueno"] == "p:u-ana"
    assert _como(c, auth.make_token("humano")).get(f"/api/jobs/{job}").status_code == 404


def _mcp_get_job(fake_queue, job_id):
    pytest.importorskip("fastmcp")
    from fastmcp import Client

    from app.mcp_server import build_server
    from app.privacy_policy import get_policy
    from tests.conftest import make_settings
    mcp = build_server(queue=fake_queue, policy=get_policy(make_settings().privacy_matrix_path))

    async def _correr():
        async with Client(mcp) as cli:
            res = await cli.call_tool("get_job", {"job_id": job_id})
            return res.data if hasattr(res, "data") else res

    return asyncio.run(_correr())


def _sobre_de(fake_queue, job_id, dueno=None):
    s = Sobre(job_id=job_id, source_url=URL, rol=Rol("humano"), privacy_mode="opaco")
    if dueno:
        s.meta["dueno"] = dueno
    fake_queue.enqueue(s)


def test_por_mcp_no_se_ve_el_trabajo_de_otro_dueno(fake_queue, monkeypatch):
    """El MCP es del rol de MCP_ROLE: ve lo de ese rol, igual que el REST con ese token."""
    monkeypatch.setenv("MCP_ROLE", "humano")
    _sobre_de(fake_queue, "de-ana", "p:u-ana")
    _sobre_de(fake_queue, "del-rol", "humano")
    _sobre_de(fake_queue, "sin-dueno")
    assert _mcp_get_job(fake_queue, "de-ana") == {"error": "job no encontrado", "job_id": "de-ana"}
    assert _mcp_get_job(fake_queue, "del-rol")["job_id"] == "del-rol"
    assert _mcp_get_job(fake_queue, "sin-dueno")["job_id"] == "sin-dueno"


def test_por_mcp_como_dios_se_ve_cualquiera(fake_queue, monkeypatch):
    monkeypatch.setenv("MCP_ROLE", "dios")
    _sobre_de(fake_queue, "de-ana", "p:u-ana")
    assert _mcp_get_job(fake_queue, "de-ana")["job_id"] == "de-ana"
