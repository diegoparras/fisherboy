"""Las rutas del historial (etapa 2 de la 2.0).

Lo que se cuida: que cada uno vea sólo lo suyo (tampoco `dios` ve lo de otro), que borrar
borre del todo, y que sin almacén todo conteste vacío sin romperse.
"""
from __future__ import annotations

import pytest

from app.models import JobStatus
from app.security import auth

URL = "https://1.1.1.1/"
RUTAS = [("get", "/api/historial"), ("get", "/api/historial/abc123"),
         ("delete", "/api/historial/abc123"), ("delete", "/api/historial")]


@pytest.fixture
def cerrado(monkeypatch):
    """Sin modos abiertos ni API_TOKEN: sólo vale una sesión firmada."""
    monkeypatch.setattr(auth, "_PASSWORDS", {"dios": "zeus", "angel": "gabriel", "humano": "eva"})
    monkeypatch.setattr(auth, "API_TOKEN", None)
    monkeypatch.delenv("FISHERBOY_OPEN_GOD", raising=False)
    monkeypatch.delenv("HUMAN_OPEN", raising=False)


@pytest.fixture
def c(client_factory, cerrado, tmp_path):
    return client_factory(DATA_DIR=str(tmp_path), COOKIE_SECURE="0")


ANA = {"rol": "angel", "sub": "u-ana"}
BETO = {"rol": "angel", "sub": "u-beto"}
ZEUS = {"rol": "dios", "sub": "u-zeus"}


def _como(cliente, quien):
    """Pasa a hablar como esa persona (None: sin sesión)."""
    cliente.cookies.clear()
    if quien:
        cliente.cookies.set(auth.COOKIE_NAME, auth.make_token(quien["rol"], sub=quien["sub"]))
    return cliente


def _terminado(cliente, cola, *, contenido="# Hola", archivos=None, estado=JobStatus.OK,
               **pedido) -> str:
    """Encola por la API (así el dueño lo pone la ruta) y lo deja como lo deja el worker."""
    r = cliente.post("/api/jobs", json={"url": URL, **pedido})
    assert r.status_code == 202, r.text
    job = r.json()["job_id"]
    sobre = cola.get(job)
    sobre.status, sobre.content_md = estado, contenido
    for nombre, blob in (archivos or {}).items():
        sobre.meta.setdefault("artifact_names", []).append(nombre)
        cola._r.set(f"fisherboy:artifact:{job}:{nombre}", blob)
    cola.save(sobre)
    cola.avisar_terminado(job)
    return job


def _filas(cliente) -> list[dict]:
    r = cliente.get("/api/historial")
    assert r.status_code == 200, r.text
    return r.json()["filas"]


# --------------------------------------------------------------------------- listar y ver
def test_lo_terminado_aparece_en_el_historial(c, fake_queue):
    job = _terminado(_como(c, ANA), fake_queue)
    d = c.get("/api/historial").json()              # recoge lo pendiente antes de listar
    assert d["disponible"] is True
    assert d["topes"] == {"dias": 30, "maximo": 2000}
    assert d["ocupa"] > 0
    (fila,) = d["filas"]
    assert fila["id"] == job and fila["url"] == URL and fila["estado"] == "ok"
    assert fila["vista"] == "una-pagina" and fila["origen"] == "pantalla"
    assert fila["pedido"]["url"] == URL
    assert "resultado" not in fila and "dueno" not in fila      # la lista no trae el contenido


def test_los_topes_salen_de_la_configuracion(client_factory, cerrado, tmp_path):
    cli = _como(client_factory(DATA_DIR=str(tmp_path), COOKIE_SECURE="0", HISTORIAL_DIAS="7",
                               HISTORIAL_MAX="50"), ANA)
    assert cli.get("/api/historial").json()["topes"] == {"dias": 7, "maximo": 50}


def test_ver_un_resultado_guardado(c, fake_queue):
    job = _terminado(_como(c, ANA), fake_queue, contenido="# Lo que se scrapeó")
    _filas(c)
    d = c.get(f"/api/historial/{job}").json()
    assert d["job_id"] == job and d["content_md"] == "# Lo que se scrapeó"
    assert d["status"] == "ok"


def test_un_error_tambien_queda(c, fake_queue):
    job = _terminado(_como(c, ANA), fake_queue, estado=JobStatus.ERROR, contenido=None)
    assert [(f["id"], f["estado"]) for f in _filas(c)] == [(job, "error")]


def test_lo_mas_nuevo_va_primero(c, fake_queue, monkeypatch):
    from app import historial as hmod
    reloj = {"t": 1_800_000_000}

    def _tic():
        reloj["t"] += 1
        return reloj["t"]

    monkeypatch.setattr(hmod.time, "time", _tic)
    primero = _terminado(_como(c, ANA), fake_queue)
    segundo = _terminado(c, fake_queue)
    assert [f["id"] for f in _filas(c)] == [segundo, primero]


def test_un_resultado_demasiado_grande_queda_sin_contenido_y_lo_dice(client_factory, cerrado,
                                                                    tmp_path, fake_queue):
    cli = _como(client_factory(DATA_DIR=str(tmp_path), COOKIE_SECURE="0",
                               HISTORIAL_MAX_MB="0.001"), ANA)
    job = _terminado(cli, fake_queue, contenido="x" * 5000)
    (fila,) = _filas(cli)
    assert fila["sin_contenido"] is True
    d = cli.get(f"/api/historial/{job}").json()
    assert d["content_md"] is None and d["meta"]["sin_contenido"] is True


def test_si_redis_no_contesta_igual_se_ve_lo_guardado(c, fake_queue, monkeypatch):
    job = _terminado(_como(c, ANA), fake_queue)
    _filas(c)

    def _caido():
        raise ConnectionError("redis caído")

    monkeypatch.setattr(fake_queue, "terminado_pendiente", _caido)
    assert [f["id"] for f in _filas(c)] == [job]


# --------------------------------------------------------------------------- lo de otro
def test_el_historial_de_otro_no_existe(c, fake_queue):
    job = _terminado(_como(c, ANA), fake_queue, archivos={"foto.png": b"\x89PNG"})
    assert len(_filas(c)) == 1
    fake_queue._r.delete(f"fisherboy:sobre:{job}")          # ya venció en Redis
    for otro in (BETO, ZEUS):                               # ni otro ángel ni `dios`
        _como(c, otro)
        assert _filas(c) == []
        assert c.get("/api/historial").json()["ocupa"] == 0
        assert c.get(f"/api/historial/{job}").status_code == 404
        assert c.get(f"/api/jobs/{job}").status_code == 404
        assert c.get(f"/api/jobs/{job}/artifacts/foto.png").status_code == 404
        assert c.delete(f"/api/historial/{job}").status_code == 404
        assert c.delete("/api/historial").json() == {"borrados": 0}
    assert len(_filas(_como(c, ANA))) == 1                  # y sigue estando para su dueña


def test_con_clave_por_rol_lo_comparten_quienes_comparten_la_clave(c, fake_queue):
    """Como los trabajos: el dueño es el rol, no cada login."""
    c.cookies.clear()
    c.cookies.set(auth.COOKIE_NAME, auth.make_token("angel"))
    job = _terminado(c, fake_queue)
    c.cookies.clear()
    c.cookies.set(auth.COOKIE_NAME, auth.make_token("angel"))       # otro login, misma clave
    assert [f["id"] for f in _filas(c)] == [job]
    c.cookies.clear()
    c.cookies.set(auth.COOKIE_NAME, auth.make_token("humano"))
    assert _filas(c) == []


# --------------------------------------------------------------------------- borrar
def test_borrar_uno_lo_borra_del_todo(c, fake_queue, tmp_path):
    job = _terminado(_como(c, ANA), fake_queue, archivos={"foto.png": b"\x89PNG"})
    queda = _terminado(c, fake_queue)
    _filas(c)
    assert (tmp_path / "historial" / job / "foto.png").exists()
    r = c.delete(f"/api/historial/{job}")
    assert r.status_code == 200 and r.json() == {"borrado": True}
    assert [f["id"] for f in _filas(c)] == [queda]
    assert not (tmp_path / "historial" / job).exists()              # las capturas copiadas
    assert c.get(f"/api/historial/{job}").status_code == 404
    # Tampoco queda en Redis: si no, se seguiría viendo por su id hasta que venza.
    assert fake_queue.get(job) is None
    assert fake_queue.artefacto(job, "foto.png") is None
    assert c.get(f"/api/jobs/{job}").status_code == 404
    assert c.delete(f"/api/historial/{job}").status_code == 404     # ya no está


def test_borrar_todo_borra_solo_lo_mio(c, fake_queue, tmp_path):
    a1 = _terminado(_como(c, ANA), fake_queue, archivos={"foto.png": b"\x89PNG"})
    a2 = _terminado(c, fake_queue)
    de_beto = _terminado(_como(c, BETO), fake_queue)
    _filas(c)
    r = _como(c, ANA).delete("/api/historial")
    assert r.status_code == 200 and r.json() == {"borrados": 2}
    assert _filas(c) == [] and c.get("/api/historial").json()["ocupa"] == 0
    assert not (tmp_path / "historial" / a1).exists()
    assert fake_queue.get(a1) is None and fake_queue.get(a2) is None
    assert [f["id"] for f in _filas(_como(c, BETO))] == [de_beto]
    assert fake_queue.get(de_beto) is not None


def test_borrar_todo_incluye_lo_que_termino_recien(c, fake_queue):
    """Terminó y nadie abrió el historial todavía: «todo» también es eso."""
    job = _terminado(_como(c, ANA), fake_queue)
    assert c.delete("/api/historial").json() == {"borrados": 1}
    assert _filas(c) == [] and fake_queue.get(job) is None


def test_borrar_no_toca_en_redis_un_trabajo_de_otro(c, fake_queue):
    """Por si un id llegara a repetirse: de Redis sólo se quita lo que es de quien borra."""
    job = _terminado(_como(c, ANA), fake_queue)
    _filas(c)
    ajeno = fake_queue.get(job)
    ajeno.meta["dueno"] = "p:u-beto"
    fake_queue.save(ajeno)
    assert c.delete(f"/api/historial/{job}").status_code == 200
    assert fake_queue.get(job) is not None


def test_lo_borrado_no_vuelve_con_un_aviso_repetido(c, fake_queue):
    job = _terminado(_como(c, ANA), fake_queue)
    _filas(c)
    c.delete(f"/api/historial/{job}")
    fake_queue.avisar_terminado(job)                # un aviso que había quedado dando vueltas
    assert _filas(c) == []


def test_un_trabajo_en_curso_no_se_borra_desde_el_historial(c, fake_queue):
    """Borrar es para lo guardado: lo que todavía no terminó no está en el historial."""
    job = _como(c, ANA).post("/api/jobs", json={"url": URL}).json()["job_id"]
    assert c.delete(f"/api/historial/{job}").status_code == 404
    assert fake_queue.get(job) is not None


# --------------------------------------------------------------------------- después de Redis
def test_un_trabajo_que_ya_no_esta_en_redis_se_ve_desde_el_historial(c, fake_queue):
    job = _terminado(_como(c, ANA), fake_queue, contenido="# Sigue acá")
    _filas(c)
    fake_queue._r.flushall()                        # pasaron las 24 horas
    r = c.get(f"/api/jobs/{job}")
    assert r.status_code == 200 and r.json()["content_md"] == "# Sigue acá"
    assert c.get("/api/jobs/no-existe-en-ningun-lado").status_code == 404


def test_la_captura_guardada_se_baja_despues_de_que_redis_la_olvido(c, fake_queue):
    job = _terminado(_como(c, ANA), fake_queue,
                     archivos={"foto.png": b"\x89PNG-guardada", "hoja.pdf": b"%PDF-guardado"})
    _filas(c)
    fake_queue._r.flushall()
    r = c.get(f"/api/jobs/{job}/artifacts/foto.png")
    assert r.status_code == 200 and r.content == b"\x89PNG-guardada"
    assert r.headers["content-type"] == "image/png"
    r = c.get(f"/api/jobs/{job}/artifacts/hoja.pdf")
    assert r.content == b"%PDF-guardado" and r.headers["content-type"] == "application/pdf"
    assert c.get(f"/api/jobs/{job}/artifacts/otra.png").status_code == 404


def test_mientras_esta_en_redis_se_sirve_de_redis(c, fake_queue):
    """El historial es el respaldo, no el camino de siempre."""
    job = _terminado(_como(c, ANA), fake_queue, contenido="# De Redis")
    _filas(c)
    sobre = fake_queue.get(job)
    sobre.content_md = "# Cambió en Redis"
    fake_queue.save(sobre)
    assert c.get(f"/api/jobs/{job}").json()["content_md"] == "# Cambió en Redis"


# --------------------------------------------------------------------------- sin almacén
def test_sin_almacen_contesta_vacio_y_no_rompe(client_factory, cerrado, tmp_path, fake_queue):
    cli = _como(client_factory(DATA_DIR=str(tmp_path / "no-existe"), COOKIE_SECURE="0"), ANA)
    job = _terminado(cli, fake_queue)
    d = cli.get("/api/historial").json()
    assert d["disponible"] is False and d["filas"] == [] and d["ocupa"] == 0
    assert cli.get(f"/api/historial/{job}").status_code == 404
    assert cli.delete(f"/api/historial/{job}").status_code == 404
    assert cli.delete("/api/historial").json() == {"borrados": 0}
    assert cli.get(f"/api/jobs/{job}").status_code == 200       # Redis sigue como siempre
    assert not (tmp_path / "no-existe").exists()


# --------------------------------------------------------------------------- permisos
@pytest.mark.parametrize("metodo,ruta", RUTAS)
def test_sin_sesion_no_se_entra(c, metodo, ruta):
    assert getattr(_como(c, None), metodo)(ruta).status_code == 401


@pytest.mark.parametrize("metodo,ruta", RUTAS)
def test_un_visitante_anonimo_no_tiene_historial(client_factory, monkeypatch, tmp_path,
                                                 metodo, ruta):
    """Sin dueño no hay «mi historial»: si no, todos los anónimos verían lo de todos."""
    monkeypatch.setattr(auth, "_PASSWORDS", {"dios": None, "angel": None, "humano": None})
    monkeypatch.setattr(auth, "API_TOKEN", None)
    monkeypatch.delenv("FISHERBOY_OPEN_GOD", raising=False)
    monkeypatch.setenv("HUMAN_OPEN", "1")
    cli = client_factory(DATA_DIR=str(tmp_path))
    r = getattr(cli, metodo)(ruta)
    assert r.status_code == 403 and "iniciar sesión" in r.json()["detail"]


@pytest.mark.parametrize("metodo,ruta", RUTAS)
def test_un_rol_sin_el_permiso_no_entra(c, monkeypatch, metodo, ruta):
    monkeypatch.setitem(auth.ROLE_CAPS, "humano", {**auth.ROLE_CAPS["humano"], "historial": False})
    c.cookies.clear()
    c.cookies.set(auth.COOKIE_NAME, auth.make_token("humano"))
    assert getattr(c, metodo)(ruta).status_code == 403
    assert c.get("/api/me").json()["historial"] is False


@pytest.mark.parametrize("rol", ["dios", "angel", "humano"])
def test_los_tres_roles_tienen_historial(c, rol):
    c.cookies.clear()
    c.cookies.set(auth.COOKIE_NAME, auth.make_token(rol))
    d = c.get("/api/me").json()
    assert d["historial"] is True and d["caps"]["historial"] is True
    assert c.get("/api/historial").status_code == 200


def test_me_dice_que_el_anonimo_no_tiene_historial(client_factory, monkeypatch, tmp_path):
    monkeypatch.setattr(auth, "_PASSWORDS", {"dios": None, "angel": None, "humano": None})
    monkeypatch.setattr(auth, "API_TOKEN", None)
    monkeypatch.delenv("FISHERBOY_OPEN_GOD", raising=False)
    monkeypatch.setenv("HUMAN_OPEN", "1")
    assert client_factory(DATA_DIR=str(tmp_path)).get("/api/me").json()["historial"] is False


def test_un_id_raro_es_un_404_y_no_toca_el_disco(c, tmp_path):
    _como(c, ANA)
    for raro in ("..", "a b", "x" * 80, "a;b"):
        assert c.get(f"/api/historial/{raro}").status_code == 404
        assert c.delete(f"/api/historial/{raro}").status_code == 404


# --------------------------------------------------------------------------- apagado
def test_con_historial_dias_0_no_se_guarda_ni_se_ofrece(client_factory, cerrado, tmp_path,
                                                         fake_queue):
    cli = _como(client_factory(DATA_DIR=str(tmp_path), COOKIE_SECURE="0", HISTORIAL_DIAS="0"), ANA)
    job = _terminado(cli, fake_queue)
    assert cli.get("/api/me").json()["historial"] is False         # sale del menú
    d = cli.get("/api/historial").json()
    assert d["disponible"] is False and d["filas"] == []
    assert cli.get(f"/api/jobs/{job}").status_code == 200           # Redis sigue como siempre
    fake_queue._r.flushall()
    assert cli.get(f"/api/jobs/{job}").status_code == 404           # y no quedó en ningún lado


def test_apagarlo_vacia_lo_guardado_cuando_arranca_la_api(client_factory, cerrado, tmp_path,
                                                           fake_queue, monkeypatch):
    from app import historial as hmod
    antes = _como(client_factory(DATA_DIR=str(tmp_path), COOKIE_SECURE="0"), ANA)
    job = _terminado(antes, fake_queue, archivos={"foto.png": b"\x89PNG"})
    assert len(_filas(antes)) == 1
    fake_queue._r.flushall()
    real = hmod.time.time
    monkeypatch.setattr(hmod.time, "time", lambda: real() + 60)
    with client_factory(DATA_DIR=str(tmp_path), HISTORIAL_DIAS="0"):   # arranca apagada
        pass
    assert not (tmp_path / "historial" / job).exists()
    despues = _como(client_factory(DATA_DIR=str(tmp_path), COOKIE_SECURE="0"), ANA)
    assert _filas(despues) == []                                        # prenderlo no lo trae


def test_prendido_la_api_no_borra_nada_al_arrancar(client_factory, cerrado, tmp_path, fake_queue):
    antes = _como(client_factory(DATA_DIR=str(tmp_path), COOKIE_SECURE="0"), ANA)
    job = _terminado(antes, fake_queue)
    assert len(_filas(antes)) == 1
    with client_factory(DATA_DIR=str(tmp_path)):
        pass
    assert [f["id"] for f in _filas(antes)] == [job]
