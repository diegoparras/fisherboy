"""Las sesiones de navegador guardadas y las ventanas en vivo son del dueño, no del login.

Una sesión guardada (login en pantalla, VNC, agente, acción `save_session`) tiene que servir
después de volver a entrar, y la tienen que encontrar los trabajos, la descarga de video y
el agente por igual: todos preguntan por el mismo dueño (`auth.dueno_de`).
"""
from __future__ import annotations

import pytest
from fastapi import HTTPException

from app.api.contexto import Contexto
from app.fetchers.session_store import BrowserSessionStore
from app.models import Rol, Sobre
from app.pipeline import _job_overrides
from app.security import auth
from tests.conftest import make_settings

URL = "https://1.1.1.1/"
ESTADO = {"cookies": [{"name": "SID", "value": "de-la-sesion", "domain": ".youtube.com",
                       "path": "/", "expires": -1, "httpOnly": True, "secure": True}]}


class _Pedido:
    def __init__(self, cookie: str | None = None):
        self.cookies = {auth.COOKIE_NAME: cookie} if cookie else {}
        self.headers = {}


@pytest.fixture
def cerrado(monkeypatch):
    monkeypatch.setattr(auth, "_PASSWORDS", {"dios": "zeus", "angel": "gabriel", "humano": "eva"})
    monkeypatch.setattr(auth, "API_TOKEN", None)
    monkeypatch.delenv("FISHERBOY_OPEN_GOD", raising=False)
    monkeypatch.delenv("HUMAN_OPEN", raising=False)


def _ctx() -> Contexto:
    return Contexto(settings=make_settings(), queue=lambda: None, ajustes_ia=lambda: None)


def _sobre(**meta) -> Sobre:
    s = Sobre(job_id="j1", source_url=URL, rol=Rol("angel"), privacy_mode="opaco")
    s.meta.update(session="mi-sitio", **meta)
    return s


# --------------------------------------------------------------------------- en el worker
def test_el_trabajo_busca_la_sesion_de_su_dueno():
    assert _job_overrides(_sobre(dueno="p:u-ana", owner_jti="jti-1"))["session_owner"] == "p:u-ana"


def test_un_trabajo_anterior_la_busca_como_antes():
    """Sobres encolados antes de actualizar: el login, o el rol si entró por API_TOKEN."""
    assert _job_overrides(_sobre(owner_jti="jti-1"))["session_owner"] == "jti-1"
    assert _job_overrides(_sobre())["session_owner"] == "angel"


# --------------------------------------------------------------------------- en las rutas
def test_las_ventanas_son_del_dueno_no_del_login(cerrado):
    ctx = _ctx()
    a, b = _Pedido(auth.make_token("angel")), _Pedido(auth.make_token("angel"))
    assert ctx.login_ident(a) == ctx.login_ident(b) == "angel"


def test_con_el_hub_cada_persona_tiene_las_suyas(cerrado):
    ctx = _ctx()
    ana = ctx.login_ident(_Pedido(auth.make_token("angel", sub="u-ana")))
    beto = ctx.login_ident(_Pedido(auth.make_token("angel", sub="u-beto")))
    assert ana == "p:u-ana" and beto == "p:u-beto"


def test_abrir_un_navegador_sigue_pidiendo_sesion_y_permiso(cerrado):
    ctx = _ctx()
    with pytest.raises(HTTPException) as sin_sesion:
        ctx.login_ident(_Pedido())
    assert sin_sesion.value.status_code == 401
    with pytest.raises(HTTPException) as sin_permiso:
        ctx.login_ident(_Pedido(auth.make_token("humano")))
    assert sin_permiso.value.status_code == 403


def test_lo_guardado_en_pantalla_lo_encuentra_un_trabajo_de_otro_login(client_factory, cerrado,
                                                                      fake_queue):
    """El caso que motiva el cambio: iniciar sesión en pantalla hoy y lanzar el trabajo
    mañana, con otro login del mismo rol."""
    guardada_por = _ctx().login_ident(_Pedido(auth.make_token("angel")))
    c = client_factory(COOKIE_SECURE="0")
    c.cookies.set(auth.COOKIE_NAME, auth.make_token("angel"))
    r = c.post("/api/jobs", json={"url": URL, "session": "mi-sitio"})
    assert r.status_code == 202, r.text
    assert _job_overrides(fake_queue.get(r.json()["job_id"]))["session_owner"] == guardada_por


# --------------------------------------------------------------------------- video
def _bajar_con_sesion(client_factory, fake_queue, monkeypatch, token) -> str:
    """Pide un video nombrando la sesión `yt`; devuelve las cookies que le llegaron a yt-dlp."""
    from app.net import media
    visto = {"cookies": ""}

    def _captura(url, *, tmpdir, cookiefile, proxy, **k):
        if cookiefile:
            with open(cookiefile, encoding="utf-8") as fh:
                visto["cookies"] = fh.read()
        raise RuntimeError("stop")       # corta antes del archivo real

    monkeypatch.setattr(media, "ytdlp_available", lambda: True)
    monkeypatch.setattr(media, "download_video", _captura)
    c = client_factory(FILE_DOWNLOAD_MODE="both", COOKIE_SECURE="0")
    c.cookies.set(auth.COOKIE_NAME, token)
    r = c.post("/api/download/video", json={"url": "https://www.youtube.com/watch?v=x",
                                            "session": "yt"})
    assert r.status_code == 200, r.text
    import time
    for _ in range(150):       # la descarga corre en segundo plano
        if c.get(f"/api/download/video/progress/{r.json()['token']}").json().get("status") in (
                "error", "done"):
            break
        time.sleep(0.02)
    return visto["cookies"]


def test_el_video_usa_la_sesion_guardada_por_otro_login_del_rol(client_factory, cerrado,
                                                               fake_queue, monkeypatch):
    BrowserSessionStore(fake_queue._r).save("angel", "yt", ESTADO)
    cookies = _bajar_con_sesion(client_factory, fake_queue, monkeypatch, auth.make_token("angel"))
    assert "de-la-sesion" in cookies


def test_el_video_no_usa_la_sesion_de_otra_persona(client_factory, cerrado, fake_queue,
                                                   monkeypatch):
    BrowserSessionStore(fake_queue._r).save("p:u-ana", "yt", ESTADO)
    cookies = _bajar_con_sesion(client_factory, fake_queue, monkeypatch,
                                auth.make_token("angel", sub="u-beto"))
    assert "de-la-sesion" not in cookies
