"""Las rutas de los lotes (etapa 3 de la 2.0).

Lo que se cuida: que al admitir valga lo mismo que para un trabajo suelto, que el tope del
rol no se pueda esquivar, y que nadie vea ni borre el lote de otro (tampoco `dios`).
"""
from __future__ import annotations

import asyncio

import pytest

from app.lotes import Lotes
from app.models import JobStatus
from app.security import auth

RUTAS = [("post", "/api/lotes"), ("post", "/api/lotes/revisar"), ("get", "/api/lotes"),
         ("get", "/api/lotes/" + "a" * 32), ("delete", "/api/lotes/" + "a" * 32)]


@pytest.fixture
def cerrado(monkeypatch):
    """Sin modos abiertos ni API_TOKEN: sólo vale una sesión firmada."""
    monkeypatch.setattr(auth, "_PASSWORDS", {"dios": "zeus", "angel": "gabriel", "humano": "eva"})
    monkeypatch.setattr(auth, "API_TOKEN", None)
    monkeypatch.delenv("FISHERBOY_OPEN_GOD", raising=False)
    monkeypatch.delenv("HUMAN_OPEN", raising=False)


@pytest.fixture
def c(client_factory, cerrado, tmp_path):
    return client_factory(DATA_DIR=str(tmp_path), COOKIE_SECURE="0", LOTE_TANDA="3")


ANA = {"rol": "angel", "sub": "u-ana"}
BETO = {"rol": "angel", "sub": "u-beto"}
ZEUS = {"rol": "dios", "sub": "u-zeus"}
EVA = {"rol": "humano", "sub": "u-eva"}


def _como(cliente, quien):
    cliente.cookies.clear()
    if quien:
        cliente.cookies.set(auth.COOKIE_NAME, auth.make_token(quien["rol"], sub=quien["sub"]))
    return cliente


def _urls(n: int) -> list[str]:
    return [f"https://ejemplo.com/p{i}" for i in range(n)]


def _lanzar(cliente, urls=None, **opciones):
    return cliente.post("/api/lotes", json={"urls": urls if urls is not None else _urls(5), **opciones})


def _en_cola(cola) -> list[str]:
    return [x.decode() for x in reversed(cola._r.lrange("fisherboy:queue", 0, -1))]


# --------------------------------------------------------------------------- quién puede
@pytest.mark.parametrize("metodo,ruta", RUTAS)
def test_sin_sesion_no_se_entra(c, metodo, ruta):
    assert getattr(_como(c, None), metodo)(ruta, **({"json": {"urls": []}} if metodo == "post" else {})
                                           ).status_code == 401


@pytest.mark.parametrize("metodo,ruta", RUTAS)
def test_el_visitante_anonimo_no_tiene_lotes(client_factory, cerrado, monkeypatch, metodo, ruta):
    monkeypatch.setattr(auth, "_PASSWORDS", {"dios": "", "angel": "", "humano": ""})
    monkeypatch.setenv("HUMAN_OPEN", "1")
    c = client_factory()
    r = getattr(c, metodo)(ruta, **({"json": {"urls": ["https://ejemplo.com/"]}} if metodo == "post" else {}))
    assert r.status_code == 403 and "iniciar sesión" in r.json()["detail"]


def test_me_dice_el_tope_de_lotes_del_rol(c):
    assert _como(c, ANA).get("/api/me").json()["lotes"] == 100
    assert _como(c, EVA).get("/api/me").json()["lotes"] == 20
    assert _como(c, ZEUS).get("/api/me").json()["lotes"] == 500


def test_me_no_ofrece_lotes_al_visitante_anonimo(client_factory, cerrado, monkeypatch):
    monkeypatch.setattr(auth, "_PASSWORDS", {"dios": "", "angel": "", "humano": ""})
    monkeypatch.setenv("HUMAN_OPEN", "1")
    assert client_factory().get("/api/me").json()["lotes"] == 0


# --------------------------------------------------------------------------- lanzar
def test_lanzar_un_lote_encola_la_primera_tanda(c, fake_queue):
    r = _lanzar(_como(c, ANA), _urls(5))
    assert r.status_code == 202, r.text
    d = r.json()
    assert d["total"] == 5 and d["descartadas"] == [] and len(d["lote_id"]) == 32
    assert len(_en_cola(fake_queue)) == 3
    lote = c.get("/api/lotes/" + d["lote_id"]).json()
    assert [f["url"] for f in lote["filas"]] == _urls(5)
    assert [f["estado"] for f in lote["filas"]] == ["corriendo"] * 3 + ["espera"] * 2
    assert (lote["total"], lote["hechos"], lote["estado"]) == (5, 0, "corriendo")


def test_guardar_un_lote_no_frena_a_los_demas_pedidos(c, fake_queue, monkeypatch):
    """Guardar quinientos sobres tarda: se hace en un hilo aparte, no en el bucle de todos."""
    donde = []
    de_verdad = Lotes.crear

    def espiada(self, *a, **kw):
        try:
            asyncio.get_running_loop()
            donde.append("en el bucle")
        except RuntimeError:
            donde.append("aparte")
        return de_verdad(self, *a, **kw)

    monkeypatch.setattr(Lotes, "crear", espiada)
    assert _lanzar(_como(c, ANA)).status_code == 202
    assert donde == ["aparte"] and len(_en_cola(fake_queue)) == 3


def test_borrar_un_lote_tampoco_frena_a_los_demas_pedidos(c, fake_queue, monkeypatch):
    """Borrar espera a que termine la pasada del que alimenta: que espere en un hilo aparte."""
    donde = []
    de_verdad = Lotes.borrar

    def espiada(self, *a, **kw):
        try:
            asyncio.get_running_loop()
            donde.append("en el bucle")
        except RuntimeError:
            donde.append("aparte")
        return de_verdad(self, *a, **kw)

    monkeypatch.setattr(Lotes, "borrar", espiada)
    lote_id = _lanzar(_como(c, ANA)).json()["lote_id"]
    assert c.delete("/api/lotes/" + lote_id).status_code == 200
    assert donde == ["aparte"]


def test_cada_trabajo_del_lote_es_un_trabajo_comun_de_su_dueno(c, fake_queue):
    d = _lanzar(_como(c, ANA), _urls(2), output_format="json").json()
    lote = c.get("/api/lotes/" + d["lote_id"]).json()
    for fila in lote["filas"]:
        sobre = fake_queue.get(fila["job_id"])
        assert sobre.meta["dueno"] == "p:u-ana" and sobre.meta["origen"] == "lote"
        assert sobre.meta["lote"] == d["lote_id"] and sobre.output_format.value == "json"
        assert sobre.rol.value == "angel" and sobre.meta["max_tier"] == 2
        assert c.get("/api/jobs/" + fila["job_id"]).status_code == 200      # pedible por su id
    assert len({f["job_id"] for f in lote["filas"]}) == 2


def test_las_opciones_valen_para_todas_las_direcciones(c, fake_queue):
    d = _lanzar(_como(c, ANA), _urls(3), tier_hint=2, capture_api=True, cookies="sid=1",
                proxy="http://8.8.8.8:8080", session="mi-sitio",
                actions=[{"do": "click", "sel": "#x"}]).json()
    for fila in c.get("/api/lotes/" + d["lote_id"]).json()["filas"]:
        meta = fake_queue.get(fila["job_id"]).meta
        assert meta["tier_hint"] == 2 and meta["capture_api"] is True and meta["cookies"] == "sid=1"
        assert meta["proxy"] == "http://8.8.8.8:8080" and meta["session"] == "mi-sitio"
        assert meta["actions"] == [{"do": "click", "sel": "#x"}]


def test_el_lote_dice_sus_opciones_sin_los_secretos(c, fake_queue):
    d = _lanzar(_como(c, ANA), _urls(2), output_format="json", tier_hint=2, cookies="sid=galleta",
                proxy="http://u:clave@8.8.8.8:8080").json()
    lote = c.get("/api/lotes/" + d["lote_id"]).json()
    assert lote["opciones"] == {"privacy_mode": lote["opciones"]["privacy_mode"],
                                "output_format": "json", "tier_hint": 2}
    assert "galleta" not in c.get("/api/lotes").text and "clave" not in c.get("/api/lotes").text
    assert b"galleta" not in fake_queue._r.get("fisherboy:lote:" + d["lote_id"])


def test_una_direccion_invalida_no_frena_al_resto(c):
    r = _lanzar(_como(c, ANA), ["https://ejemplo.com/a", "no es una dirección", "", "ejemplo.com/b",
                                "https://ejemplo.com/a", "ftp://ejemplo.com/x"])
    assert r.status_code == 202
    d = r.json()
    assert d["total"] == 2
    assert d["descartadas"] == [{"url": "no es una dirección", "motivo": "invalida"},
                                {"url": "https://ejemplo.com/a", "motivo": "repetida"},
                                {"url": "ftp://ejemplo.com/x", "motivo": "invalida"}]
    lote = c.get("/api/lotes/" + d["lote_id"]).json()
    assert [f["url"] for f in lote["filas"]] == ["https://ejemplo.com/a", "https://ejemplo.com/b"]
    assert lote["descartadas"] == d["descartadas"]


def test_sin_ninguna_direccion_valida_no_hay_lote(c, fake_queue):
    for urls in ([], ["", "   "], ["no", "tampoco esto"]):
        r = _lanzar(_como(c, ANA), urls)
        assert r.status_code == 400 and "ninguna dirección" in r.json()["detail"]
    assert c.get("/api/lotes").json()["lotes"] == [] and _en_cola(fake_queue) == []


@pytest.mark.parametrize("opcion", [{"crawl_depth": 1}, {"paginate": True}, {"social": True},
                                    {"tarantula": True}])
def test_un_lote_no_rastrea_ni_hace_redes(c, fake_queue, opcion):
    r = _lanzar(_como(c, ZEUS), _urls(2), **opcion)
    assert r.status_code == 400 and "lote" in r.json()["detail"]
    assert _en_cola(fake_queue) == []


@pytest.mark.parametrize("opciones,quien,status", [
    ({"privacy_mode": "directo"}, EVA, 403),                    # rol × modo
    ({"tier_hint": 3}, ANA, 403),                               # capacidad del rol
    ({"proxy": "http://8.8.8.8:8080"}, EVA, 403),
    ({"proxy": "http://127.0.0.1:9"}, ZEUS, 400),               # red interna
    ({"callback_url": "http://127.0.0.1/aviso"}, ZEUS, 400),
    ({"actions": [{"do": "no-existe"}]}, ZEUS, 400),
])
def test_lo_que_no_se_admite_en_un_trabajo_tampoco_en_un_lote(c, fake_queue, opciones, quien, status):
    r = _lanzar(_como(c, quien), _urls(3), **opciones)
    assert r.status_code == status, r.text
    assert _en_cola(fake_queue) == [] and c.get("/api/lotes").json()["lotes"] == []
    assert fake_queue._r.keys("fisherboy:sobre:*") == []        # no quedó ningún sobre suelto


def test_no_se_puede_pedir_un_rol_mayor_al_propio(c, fake_queue):
    d = _lanzar(_como(c, EVA), _urls(1), rol="dios").json()
    fila = c.get("/api/lotes/" + d["lote_id"]).json()["filas"][0]
    assert fake_queue.get(fila["job_id"]).rol.value == "humano"


# --------------------------------------------------------------------------- topes
@pytest.mark.parametrize("quien,tope", [(EVA, 20), (ANA, 100)])
def test_el_tope_de_direcciones_es_el_del_rol(c, fake_queue, quien, tope):
    assert _lanzar(_como(c, quien), _urls(tope)).status_code == 202
    r = _lanzar(c, _urls(tope + 1))
    assert r.status_code == 403 and str(tope) in r.json()["detail"]


def test_las_repetidas_y_las_invalidas_no_cuentan_para_el_tope(c):
    urls = _urls(20) + _urls(20) + ["basura"] * 30
    assert _lanzar(_como(c, EVA), urls).json()["total"] == 20


def test_una_lista_cruda_enorme_se_rechaza_antes_de_mirarla(c):
    r = _lanzar(_como(c, ZEUS), ["https://ejemplo.com/a"] * 2001)
    assert r.status_code == 413
    assert c.post("/api/lotes/revisar", json={"urls": ["x"] * 2001}).status_code == 413


def test_un_lote_cuenta_como_un_pedido_para_el_limite_por_minuto(client_factory, cerrado, tmp_path, fake_queue):
    c = _como(client_factory(DATA_DIR=str(tmp_path), COOKIE_SECURE="0", MAX_JOBS_PER_MIN="2"), ANA)
    assert _lanzar(c, _urls(50)).status_code == 202             # 50 direcciones, un pedido
    assert _lanzar(c, _urls(50)).status_code == 202
    assert _lanzar(c, _urls(1)).status_code == 429


def test_hay_un_tope_de_lotes_por_hora(client_factory, cerrado, tmp_path):
    c = _como(client_factory(DATA_DIR=str(tmp_path), COOKIE_SECURE="0", MAX_LOTES_PER_HOUR="2"), ANA)
    assert _lanzar(c).status_code == 202 and _lanzar(c).status_code == 202
    r = _lanzar(c)
    assert r.status_code == 429 and "lotes" in r.json()["detail"]


def test_un_lote_rechazado_no_gasta_el_tope_por_hora(client_factory, cerrado, tmp_path):
    c = _como(client_factory(DATA_DIR=str(tmp_path), COOKIE_SECURE="0", MAX_LOTES_PER_HOUR="1"), ANA)
    assert _lanzar(c, ["basura"]).status_code == 400
    assert _lanzar(c, _urls(2), tier_hint=3).status_code == 403
    assert _lanzar(c).status_code == 202


# --------------------------------------------------------------------------- revisar
def test_revisar_dice_que_queda_y_que_se_descarta_sin_lanzar_nada(c, fake_queue):
    r = _como(c, EVA).post("/api/lotes/revisar", json={"urls": ["ejemplo.com/a", "ejemplo.com/a", "x y"]})
    assert r.status_code == 200
    assert r.json() == {"urls": ["https://ejemplo.com/a"], "tope": 20, "sobran": 0,
                        "descartadas": [{"url": "ejemplo.com/a", "motivo": "repetida"},
                                        {"url": "x y", "motivo": "invalida"}]}
    assert _en_cola(fake_queue) == [] and c.get("/api/lotes").json()["lotes"] == []


def test_revisar_avisa_cuantas_sobran(c):
    d = _como(c, EVA).post("/api/lotes/revisar", json={"urls": _urls(25)}).json()
    assert len(d["urls"]) == 25 and d["tope"] == 20 and d["sobran"] == 5


# --------------------------------------------------------------------------- listar, ver, borrar
def _terminar(cola, job_id, estado=JobStatus.OK):
    cola._r.lrem("fisherboy:queue", 0, job_id)
    s = cola.get(job_id)
    s.status, s.content_md, s.tier_usado = estado, "# Listo", 1
    cola.save(s)


def test_la_lista_trae_mis_lotes_con_su_avance(c, fake_queue):
    d = _lanzar(_como(c, ANA), _urls(4)).json()
    _terminar(fake_queue, _en_cola(fake_queue)[0])
    r = c.get("/api/lotes")                                 # alimenta antes de contestar
    assert r.status_code == 200 and r.json()["tope"] == 100
    (lote,) = r.json()["lotes"]
    assert lote["id"] == d["lote_id"] and (lote["total"], lote["hechos"], lote["errores"]) == (4, 1, 0)
    assert lote["estado"] == "corriendo" and "filas" not in lote
    assert len(_en_cola(fake_queue)) == 3                   # entró el que esperaba


def test_ver_un_lote_lo_pone_al_dia(c, fake_queue):
    d = _lanzar(_como(c, ANA), _urls(4)).json()
    for job_id in _en_cola(fake_queue):
        _terminar(fake_queue, job_id, JobStatus.ERROR)
    lote = c.get("/api/lotes/" + d["lote_id"]).json()
    assert [f["estado"] for f in lote["filas"]] == ["error"] * 3 + ["corriendo"]
    assert (lote["hechos"], lote["errores"]) == (3, 3)


@pytest.mark.parametrize("otro", [BETO, ZEUS])
def test_el_lote_de_otro_es_404_tambien_para_dios(c, fake_queue, otro):
    d = _lanzar(_como(c, ANA), _urls(4)).json()
    _como(c, otro)
    assert c.get("/api/lotes").json()["lotes"] == []
    assert c.get("/api/lotes/" + d["lote_id"]).status_code == 404
    assert c.delete("/api/lotes/" + d["lote_id"]).status_code == 404
    assert _como(c, ANA).get("/api/lotes/" + d["lote_id"]).status_code == 200      # sigue ahí
    assert len(_en_cola(fake_queue)) == 3


def test_borrar_cancela_lo_que_no_empezo_y_saca_el_lote(c, fake_queue):
    d = _lanzar(_como(c, ANA), _urls(6)).json()
    r = c.delete("/api/lotes/" + d["lote_id"])
    assert r.status_code == 200 and r.json() == {"borrado": True}
    assert _en_cola(fake_queue) == [] and fake_queue._r.keys("fisherboy:sobre:*") == []
    assert c.get("/api/lotes").json()["lotes"] == []
    assert c.get("/api/lotes/" + d["lote_id"]).status_code == 404
    assert c.delete("/api/lotes/" + d["lote_id"]).status_code == 404


@pytest.mark.parametrize("raro", ["no-existe", "A" * 32, "..%2Fx", "a" * 31])
def test_un_id_raro_es_404(c, raro):
    assert _como(c, ANA).get("/api/lotes/" + raro).status_code == 404
    assert c.delete("/api/lotes/" + raro).status_code == 404


# --------------------------------------------------------------------------- el hilo
def test_la_app_arranca_el_que_alimenta_y_lo_detiene_al_salir(client_factory, tmp_path):
    c = client_factory(DATA_DIR=str(tmp_path))
    lotes = c.app.state.ctx.lotes
    assert lotes.andando() is False
    with c:
        assert lotes.andando() is True
    assert lotes.andando() is False


def test_la_app_le_pasa_a_los_lotes_la_tanda_y_el_corte(client_factory, tmp_path):
    lotes = client_factory(DATA_DIR=str(tmp_path), LOTE_TANDA="7", LOTE_CORTE_S="77").app.state.ctx.lotes
    assert (lotes._tanda, lotes._corte) == (7, 77)


def test_lo_que_termina_de_un_lote_llega_al_historial_como_lote(c, fake_queue):
    d = _lanzar(_como(c, ANA), _urls(1)).json()
    (job_id,) = _en_cola(fake_queue)
    _terminar(fake_queue, job_id)
    fake_queue.avisar_terminado(job_id)
    (fila,) = c.get("/api/historial").json()["filas"]
    assert fila["id"] == job_id and fila["origen"] == "lote" and fila["vista"] == "una-pagina"
    assert c.get("/api/lotes/" + d["lote_id"]).json()["estado"] == "terminado"
