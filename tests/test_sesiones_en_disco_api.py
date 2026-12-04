"""Las rutas usan las sesiones guardadas en el almacén (etapa 1c de la 2.0).

El caso que importa: Redis se reinicia y pierde la copia de la sesión. Lo que venga después
(un trabajo, una descarga de video) la tiene que encontrar igual.
"""
from __future__ import annotations

import os

import pytest

from app.fetchers.session_store import BrowserSessionStore
from app.models import JobStatus

SECRETO = "una-secret-key-de-prueba-bien-larga"
URL = "https://1.1.1.1/"
ESTADO = {"cookies": [{"name": "SID", "value": "de-la-sesion", "domain": ".youtube.com",
                       "path": "/", "expires": -1, "httpOnly": True, "secure": True}]}
NUEVO = {"cookies": [{"name": "SID", "value": "renovada", "domain": ".youtube.com",
                      "path": "/", "expires": -1, "httpOnly": True, "secure": True}]}


@pytest.fixture
def cliente(client_factory, tmp_path):
    """La app con dónde guardar. En los tests se entra como `dios` (modo abierto de desarrollo)."""
    return client_factory(DATA_DIR=str(tmp_path), SECRET_KEY=SECRETO, FILE_DOWNLOAD_MODE="both")


def _guardadas(c):
    return c.app.state.ctx.login_store()


def _en_redis(fake_queue, nombre="mi-sitio"):
    return BrowserSessionStore(fake_queue._r).load("dios", nombre)


# --------------------------------------------------------------------------- /api/me
def test_me_dice_si_hay_donde_guardar(cliente, monkeypatch):
    monkeypatch.setattr(os.path, "ismount", lambda p: True)
    d = cliente.get("/api/me").json()
    assert d["almacen"] is True and d["sesiones_persistentes"] is True


def test_sin_volumen_montado_las_sesiones_no_cuentan_como_persistentes(cliente, monkeypatch):
    """La carpeta existe dentro del contenedor, pero se va con él: se avisa."""
    monkeypatch.setattr(os.path, "ismount", lambda p: False)
    d = cliente.get("/api/me").json()
    assert d["almacen"] is True and d["sesiones_persistentes"] is False


def test_sin_secret_key_no_son_persistentes(client_factory, tmp_path, monkeypatch):
    monkeypatch.setattr(os.path, "ismount", lambda p: True)
    d = client_factory(DATA_DIR=str(tmp_path)).get("/api/me").json()
    assert d["almacen"] is True and d["sesiones_persistentes"] is False


def test_sin_carpeta_de_datos_no_hay_almacen(client_factory, tmp_path):
    d = client_factory(DATA_DIR=str(tmp_path / "no-existe"), SECRET_KEY=SECRETO).get("/api/me").json()
    assert d["almacen"] is False and d["sesiones_persistentes"] is False
    assert not (tmp_path / "no-existe").exists()


# --------------------------------------------------------------------------- trabajos
def test_un_trabajo_encuentra_la_sesion_aunque_redis_se_haya_reiniciado(cliente, fake_queue):
    _guardadas(cliente).save("dios", "mi-sitio", ESTADO)       # como tras «Iniciar sesión acá»
    fake_queue._r.flushall()                                    # Redis vuelve vacío
    assert _en_redis(fake_queue) is None
    r = cliente.post("/api/jobs", json={"url": URL, "session": "mi-sitio"})
    assert r.status_code == 202, r.text
    assert _en_redis(fake_queue) == ESTADO                      # el worker la va a encontrar


def test_lo_que_renovo_el_worker_queda_guardado_al_terminar_el_trabajo(cliente, fake_queue):
    _guardadas(cliente).save("dios", "mi-sitio", ESTADO)
    job = cliente.post("/api/jobs", json={"url": URL, "session": "mi-sitio"}).json()["job_id"]
    # El worker navega, las cookies se renuevan y deja el estado nuevo en Redis.
    BrowserSessionStore(fake_queue._r).save("dios", "mi-sitio", NUEVO)
    sobre = fake_queue.get(job)
    sobre.status = JobStatus.OK
    fake_queue.save(sobre)
    assert cliente.get(f"/api/jobs/{job}").status_code == 200   # la pantalla sondea el resultado
    fake_queue._r.flushall()
    assert _guardadas(cliente).load("dios", "mi-sitio") == NUEVO


def test_un_trabajo_sin_terminar_no_toca_lo_guardado(cliente, fake_queue):
    """Mientras el worker trabaja, lo de Redis puede estar a medio camino."""
    _guardadas(cliente).save("dios", "mi-sitio", ESTADO)
    job = cliente.post("/api/jobs", json={"url": URL, "session": "mi-sitio"}).json()["job_id"]
    BrowserSessionStore(fake_queue._r).save("dios", "mi-sitio", NUEVO)
    assert cliente.get(f"/api/jobs/{job}").status_code == 200   # sigue pendiente
    fake_queue._r.flushall()
    assert _guardadas(cliente).load("dios", "mi-sitio") == ESTADO


def test_al_mirar_un_trabajo_ajeno_se_guarda_la_sesion_de_su_dueno(cliente, fake_queue):
    """`dios` puede pedir el trabajo de otro: lo renovado es del dueño del trabajo, no suyo."""
    _guardadas(cliente).save("p:u-ana", "mi-sitio", ESTADO)
    _guardadas(cliente).save("dios", "mi-sitio", ESTADO)
    job = cliente.post("/api/jobs", json={"url": URL, "session": "mi-sitio"}).json()["job_id"]
    sobre = fake_queue.get(job)
    sobre.meta["dueno"] = "p:u-ana"                             # el trabajo era de Ana
    sobre.status = JobStatus.OK
    fake_queue.save(sobre)
    BrowserSessionStore(fake_queue._r).save("p:u-ana", "mi-sitio", NUEVO)   # su worker
    assert cliente.get(f"/api/jobs/{job}").status_code == 200
    fake_queue._r.flushall()
    assert _guardadas(cliente).load("p:u-ana", "mi-sitio") == NUEVO
    assert _guardadas(cliente).load("dios", "mi-sitio") == ESTADO


def test_sin_almacen_los_trabajos_con_sesion_siguen_como_antes(client_factory, fake_queue,
                                                              tmp_path):
    c = client_factory(DATA_DIR=str(tmp_path / "no-existe"))    # nadie montó dónde guardar
    BrowserSessionStore(fake_queue._r).save("dios", "mi-sitio", ESTADO)
    assert c.post("/api/jobs", json={"url": URL, "session": "mi-sitio"}).status_code == 202
    assert _en_redis(fake_queue) == ESTADO
    assert c.get("/api/me").json()["almacen"] is False


# --------------------------------------------------------------------------- video
def test_el_video_usa_la_sesion_aunque_redis_se_haya_reiniciado(cliente, fake_queue, monkeypatch):
    import time

    from app.net import media
    visto = {"cookies": ""}

    def _captura(url, *, tmpdir, cookiefile, proxy, **k):
        if cookiefile:
            with open(cookiefile, encoding="utf-8") as fh:
                visto["cookies"] = fh.read()
        raise RuntimeError("stop")       # corta antes del archivo real

    monkeypatch.setattr(media, "ytdlp_available", lambda: True)
    monkeypatch.setattr(media, "download_video", _captura)
    _guardadas(cliente).save("dios", "yt", ESTADO)
    fake_queue._r.flushall()
    r = cliente.post("/api/download/video", json={"url": "https://www.youtube.com/watch?v=x",
                                                  "session": "yt"})
    assert r.status_code == 200, r.text
    for _ in range(150):
        if cliente.get(f"/api/download/video/progress/{r.json()['token']}").json().get("status") in (
                "error", "done"):
            break
        time.sleep(0.02)
    assert "de-la-sesion" in visto["cookies"]


# --------------------------------------------------------------------------- configuración
def test_las_sesiones_duran_30_dias_por_defecto():
    from tests.conftest import make_settings
    assert make_settings().browser_session_ttl_s == 30 * 24 * 3600
    assert make_settings(BROWSER_SESSION_TTL_S=3600).browser_session_ttl_s == 3600
