"""Las rutas de los programados (etapa 4 de la 2.0).

Lo que se cuida: que programar no sirva para pedir lo que de a uno no se puede, que no se
guarde ningún secreto, que el webhook no vuelva en ninguna respuesta y que nadie vea ni toque
el programado de otro (tampoco `dios`).
"""
from __future__ import annotations

import json
import sqlite3
import uuid

import pytest

from app.almacen import Almacen
from app.huella import comparar, huella_de
from app.models import JobStatus, Sobre
from app.security import auth

CLAVE = "clave-de-prueba"
ID = "a" * 32
WEBHOOK = "https://1.1.1.1/gancho?token=muy-secreto"
RUTAS = [("get", "/api/programados"), ("post", "/api/programados"), ("get", "/api/programados/novedades"),
         ("get", f"/api/programados/{ID}"), ("put", f"/api/programados/{ID}"),
         ("delete", f"/api/programados/{ID}"), ("post", f"/api/programados/{ID}/correr"),
         ("get", f"/api/programados/{ID}/corridas")]
NUEVO = {"nombre": "Precios", "cada": {"tipo": "horas", "n": 6}, "pedido": {"url": "https://ejemplo.com/precios"}}


@pytest.fixture
def cerrado(monkeypatch):
    """Sin modos abiertos ni API_TOKEN: sólo vale una sesión firmada."""
    monkeypatch.setattr(auth, "_PASSWORDS", {"dios": "zeus", "angel": "gabriel", "humano": "eva"})
    monkeypatch.setattr(auth, "API_TOKEN", None)
    monkeypatch.delenv("FISHERBOY_OPEN_GOD", raising=False)
    monkeypatch.delenv("HUMAN_OPEN", raising=False)
    monkeypatch.delenv("AUTH_MODE", raising=False)


@pytest.fixture
def c(client_factory, cerrado, tmp_path):
    return client_factory(DATA_DIR=str(tmp_path), SECRET_KEY=CLAVE, COOKIE_SECURE="0")


ANA = {"rol": "angel", "sub": "u-ana"}
BETO = {"rol": "angel", "sub": "u-beto"}
ZEUS = {"rol": "dios", "sub": "u-zeus"}
EVA = {"rol": "humano", "sub": "u-eva"}


def _como(cliente, quien):
    cliente.cookies.clear()
    if quien:
        cliente.cookies.set(auth.COOKIE_NAME, auth.make_token(quien["rol"], sub=quien.get("sub")))
    return cliente


def _pedir(cliente, metodo: str, ruta: str):
    return getattr(cliente, metodo)(ruta, **({"json": NUEVO} if metodo in ("post", "put") else {}))


def _crear(cliente, **datos) -> dict:
    r = cliente.post("/api/programados", json={**NUEVO, **datos})
    assert r.status_code == 201, r.text
    return r.json()


def _en_cola(cola) -> list[Sobre]:
    return [cola.get(x.decode()) for x in cola._r.lrange("fisherboy:queue", 0, -1)]


# --------------------------------------------------------------------------- quién puede
@pytest.mark.parametrize("metodo,ruta", RUTAS)
def test_sin_sesion_no_se_entra(c, metodo, ruta):
    assert _pedir(_como(c, None), metodo, ruta).status_code == 401


@pytest.mark.parametrize("metodo,ruta", RUTAS)
def test_el_visitante_anonimo_no_tiene_programados(client_factory, cerrado, monkeypatch, tmp_path, metodo, ruta):
    monkeypatch.setattr(auth, "_PASSWORDS", {"dios": "", "angel": "", "humano": ""})
    monkeypatch.setenv("HUMAN_OPEN", "1")
    monkeypatch.setitem(auth.ROLE_CAPS["humano"], "programar", 5)       # ni aunque el rol pudiera
    r = _pedir(client_factory(DATA_DIR=str(tmp_path), SECRET_KEY=CLAVE), metodo, ruta)
    assert r.status_code == 403 and "iniciar sesión" in r.json()["detail"]


@pytest.mark.parametrize("metodo,ruta", RUTAS)
def test_un_rol_que_no_programa_no_entra(c, metodo, ruta):
    r = _pedir(_como(c, EVA), metodo, ruta)
    assert r.status_code == 403 and "programar" in r.json()["detail"]


@pytest.mark.parametrize("metodo,ruta", RUTAS)
def test_una_sesion_que_no_dice_quien_es_no_programa(c, monkeypatch, metodo, ruta):
    """Con el hub, una sesión sin persona es sólo de ese login: lo que programe quedaría
    corriendo para siempre sin que nadie pueda volver a verlo."""
    monkeypatch.setenv("AUTH_MODE", "federado")
    r = _pedir(_como(c, {"rol": "angel"}), metodo, ruta)
    assert r.status_code == 403 and "quién sos" in r.json()["detail"]


def test_me_dice_cuantos_programados_admite_el_rol(c):
    assert _como(c, ANA).get("/api/me").json()["programar"] == 10
    assert _como(c, ZEUS).get("/api/me").json()["programar"] == 50
    assert _como(c, EVA).get("/api/me").json()["programar"] == 0
    assert _como(c, ANA).get("/api/me").json()["programar_falta"] is None


def test_me_dice_cero_a_quien_no_puede_volver_a_ver_lo_que_programe(client_factory, cerrado, monkeypatch,
                                                                    tmp_path):
    monkeypatch.setitem(auth.ROLE_CAPS["humano"], "programar", 5)
    c = client_factory(DATA_DIR=str(tmp_path), SECRET_KEY=CLAVE, COOKIE_SECURE="0")
    assert _como(c, EVA).get("/api/me").json()["programar"] == 5         # con persona, sí
    monkeypatch.setenv("AUTH_MODE", "federado")
    assert _como(c, {"rol": "angel"}).get("/api/me").json()["programar"] == 0    # sesión sin persona
    monkeypatch.delenv("AUTH_MODE")
    monkeypatch.setattr(auth, "_PASSWORDS", {"dios": "", "angel": "", "humano": ""})
    monkeypatch.setenv("HUMAN_OPEN", "1")
    anonimo = client_factory(DATA_DIR=str(tmp_path), SECRET_KEY=CLAVE).get("/api/me").json()
    assert (anonimo["role"], anonimo["programar"]) == ("humano", 0)


def test_a_quien_le_sacan_el_permiso_se_le_pausan_los_programados(c):
    """Un programado corre con el rol con el que se guardó. Si a esa persona después le bajan
    el rol ya no puede entrar a pausarlo: se pausa solo cuando vuelve a entrar."""
    propio = _crear(_como(c, ANA))["id"]
    ajeno = _crear(_como(c, BETO))["id"]
    assert _como(c, ANA).get("/api/me").json()["programar"] == 10
    assert c.get(f"/api/programados/{propio}").json()["activo"] is True      # entrar no pausa nada
    assert _como(c, {"rol": "humano", "sub": "u-ana"}).get("/api/me").json()["programar"] == 0
    assert _como(c, ANA).get(f"/api/programados/{propio}").json()["estado"] == "pausado"
    assert _como(c, BETO).get(f"/api/programados/{ajeno}").json()["activo"] is True


def test_con_el_almacen_ocupado_guardar_pide_que_pruebes_de_nuevo(c, monkeypatch):
    """Ni un error sin explicación ni un «no existe» que no es cierto."""
    prog_id = _crear(_como(c, ANA))["id"]

    def _ocupado(*a, **k):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(Almacen, "conexion", _ocupado)
    for r in (c.post("/api/programados", json=NUEVO),
              c.put(f"/api/programados/{prog_id}", json={"nombre": "Otro"}),
              c.delete(f"/api/programados/{prog_id}")):
        assert r.status_code == 503 and "de nuevo" in r.json()["detail"], r.text


def test_me_dice_que_le_falta_al_servidor_para_programar(client_factory, cerrado, tmp_path):
    sin_clave = _como(client_factory(DATA_DIR=str(tmp_path), COOKIE_SECURE="0"), ANA).get("/api/me").json()
    assert (sin_clave["programar"], sin_clave["programar_falta"]) == (10, "clave")
    sin_volumen = _como(client_factory(DATA_DIR=str(tmp_path / "no-existe"), SECRET_KEY=CLAVE,
                                       COOKIE_SECURE="0"), ANA).get("/api/me").json()
    assert (sin_volumen["programar"], sin_volumen["programar_falta"]) == (10, "almacen")


@pytest.mark.parametrize("metodo,ruta", RUTAS)
@pytest.mark.parametrize("falta,dice", [("clave", "SECRET_KEY"), ("almacen", "DATA_DIR")])
def test_sin_clave_o_sin_volumen_es_503_y_dice_que_falta(client_factory, cerrado, tmp_path, metodo, ruta,
                                                        falta, dice):
    opciones = ({"DATA_DIR": str(tmp_path)} if falta == "clave"
                else {"DATA_DIR": str(tmp_path / "no-existe"), "SECRET_KEY": CLAVE})
    r = _pedir(_como(client_factory(COOKIE_SECURE="0", **opciones), ANA), metodo, ruta)
    assert r.status_code == 503 and dice in r.json()["detail"]


# --------------------------------------------------------------------------- crear y leer
def test_crear_devuelve_el_programado_y_queda_en_la_lista(c):
    nuevo = _crear(_como(c, ANA))
    assert (nuevo["nombre"], nuevo["url"], nuevo["cada"]) == ("Precios", "https://ejemplo.com/precios",
                                                              {"tipo": "horas", "n": 6})
    assert (nuevo["avisar"], nuevo["webhook"], nuevo["activo"], nuevo["estado"]) == ("cambio", False, True, "activo")
    assert isinstance(nuevo["proxima"], int) and len(nuevo["id"]) == 32
    lista = c.get("/api/programados").json()
    assert [p["id"] for p in lista["programados"]] == [nuevo["id"]]
    assert (lista["tope"], lista["minimo_minutos"]) == (10, 60)
    assert c.get(f"/api/programados/{nuevo['id']}").json() == nuevo
    # Corre con el rol de quien lo guardó y a su nombre.
    interno = c.app.state.ctx.programados.para_correr("p:u-ana", nuevo["id"])
    assert (interno["rol"], interno["dueno"]) == ("angel", "p:u-ana")


def test_el_pedido_guarda_las_opciones_que_se_eligieron(c):
    nuevo = _crear(_como(c, ANA), pedido={"url": "https://ejemplo.com/api", "capture_api": True, "tier_hint": 2,
                                          "session": "mi-sitio", "privacy_mode": "opaco"})
    assert nuevo["pedido"] == {"url": "https://ejemplo.com/api", "privacy_mode": "opaco",
                               "output_format": "markdown", "capture_api": True, "tier_hint": 2,
                               "session": "mi-sitio"}


@pytest.mark.parametrize("cuerpo,dice", [
    ({"nombre": ""}, "nombre"), ({"cada": {"tipo": "horas", "n": 0}}, "horas"),
    ({"cada": None}, "cada cuánto"), ({"avisar": "a veces"}, "Avisar"), ({"ignorar": "x"}, "Ignorar"),
    ({"activo": "si"}, "Activo"), ({"cada": {"tipo": "diario", "hora": "8"}}, "HH:MM"),
])
def test_lo_que_esta_mal_cargado_es_400_y_dice_que(c, cuerpo, dice):
    r = _como(c, ANA).post("/api/programados", json={**NUEVO, **cuerpo})
    assert r.status_code == 400 and dice in r.json()["detail"]


def test_sin_pedido_no_hay_que_programar(c):
    r = _como(c, ANA).post("/api/programados", json={"nombre": "x", "cada": {"tipo": "horas", "n": 6}})
    assert r.status_code == 400 and "pedido" in r.json()["detail"]
    r = c.post("/api/programados", json={**NUEVO, "pedido": {"url": "esto no es una dirección"}})
    assert r.status_code == 422


def test_el_minimo_entre_corridas_es_el_de_la_instalacion(client_factory, cerrado, tmp_path):
    c = _como(client_factory(DATA_DIR=str(tmp_path), SECRET_KEY=CLAVE, COOKIE_SECURE="0",
                             PROGRAMADO_MIN_MINUTOS=180), ANA)
    r = c.post("/api/programados", json={**NUEVO, "cada": {"tipo": "horas", "n": 2}})
    assert r.status_code == 400 and "3 horas" in r.json()["detail"]
    assert c.get("/api/programados").json()["minimo_minutos"] == 180


# --------------------------------------------------------------------------- lo que no se puede programar
def test_lo_que_el_rol_no_puede_pedir_tampoco_lo_puede_programar(c):
    r = _como(c, ANA).post("/api/programados", json={**NUEVO, "pedido": {"url": "https://ejemplo.com/a",
                                                                         "privacy_mode": "directo"}})
    assert r.status_code == 403
    r = c.post("/api/programados", json={**NUEVO, "pedido": {"url": "https://ejemplo.com/a", "rol": "dios"}})
    assert r.status_code in (201, 403)                                   # nunca sube de rol
    if r.status_code == 201:
        assert c.app.state.ctx.programados.para_correr("p:u-ana", r.json()["id"])["rol"] == "angel"


@pytest.mark.parametrize("secreto,nombre,en_su_lugar", [
    ({"cookies": "sid=abc"}, "cookies", "sesión guardada"),
    ({"login": {"user_sel": "#u", "user": "ana", "pass_sel": "#p", "password": "x"}}, "login", "sesión guardada"),
    ({"proxy": "http://1.1.1.1:8080"}, "proxy", "proxy del servidor"),
    ({"callback_url": "https://1.1.1.1/aviso"}, "callback_url", "webhook del programado"),
    ({"actions": [{"do": "type", "sel": "#q", "text": "clave", "secret": True}]}, "actions", "secretos"),
])
def test_un_secreto_en_el_pedido_es_400_y_dice_cual_y_que_usar(c, secreto, nombre, en_su_lugar):
    r = _como(c, ZEUS).post("/api/programados", json={**NUEVO, "pedido": {"url": "https://ejemplo.com/a", **secreto}})
    assert r.status_code == 400, r.text
    assert nombre in r.json()["detail"] and en_su_lugar in r.json()["detail"]
    assert c.get("/api/programados").json()["programados"] == []


def test_el_tope_del_rol(c, monkeypatch):
    monkeypatch.setitem(auth.ROLE_CAPS["angel"], "programar", 2)
    _como(c, ANA)
    _crear(c), _crear(c)
    r = c.post("/api/programados", json=NUEVO)
    assert r.status_code == 403 and "2" in r.json()["detail"]
    assert len(c.get("/api/programados").json()["programados"]) == 2
    assert _crear(_como(c, BETO))["nombre"] == "Precios"                 # el tope es por dueño


# --------------------------------------------------------------------------- el webhook
def test_el_webhook_se_guarda_y_no_vuelve_en_ninguna_respuesta(c):
    r = _como(c, ANA).post("/api/programados", json={**NUEVO, "webhook": WEBHOOK})
    assert r.status_code == 201 and r.json()["webhook"] is True
    pid = r.json()["id"]
    for texto in (r.text, c.get("/api/programados").text, c.get(f"/api/programados/{pid}").text,
                  c.put(f"/api/programados/{pid}", json={"nombre": "Otro"}).text):
        assert "muy-secreto" not in texto and "1.1.1.1" not in texto
    assert c.app.state.ctx.programados.webhook_de("p:u-ana", pid) == WEBHOOK
    # Sin mandarlo, queda; con texto vacío, se quita.
    assert c.get(f"/api/programados/{pid}").json()["webhook"] is True
    assert c.put(f"/api/programados/{pid}", json={"webhook": ""}).json()["webhook"] is False


@pytest.mark.parametrize("webhook", ["http://127.0.0.1:8080/gancho", "http://169.254.169.254/latest",
                                     "ftp://1.1.1.1/x", "esto no es una dirección"])
def test_un_webhook_a_una_direccion_interna_o_mal_escrito_es_400(c, webhook):
    r = _como(c, ANA).post("/api/programados", json={**NUEVO, "webhook": webhook})
    assert r.status_code == 400 and "webhook" in r.json()["detail"].lower()
    pid = _crear(c)["id"]
    r = c.put(f"/api/programados/{pid}", json={"webhook": webhook})
    assert r.status_code == 400 and c.get(f"/api/programados/{pid}").json()["webhook"] is False


# --------------------------------------------------------------------------- cambiar, pausar, borrar
def test_cambiar_toca_solo_lo_que_se_manda(c):
    antes = _crear(_como(c, ANA), ignorar=["visitas"])
    r = c.put(f"/api/programados/{antes['id']}", json={"nombre": "Otro nombre"})
    assert r.status_code == 200 and r.json() == {**antes, "nombre": "Otro nombre"}
    r = c.put(f"/api/programados/{antes['id']}", json={"activo": False})
    assert (r.json()["activo"], r.json()["estado"]) == (False, "pausado")
    r = c.put(f"/api/programados/{antes['id']}", json={"activo": True, "avisar": "siempre",
                                                      "cada": {"tipo": "diario", "hora": "08:30"}})
    assert (r.json()["estado"], r.json()["avisar"], r.json()["cada"]["tipo"]) == ("activo", "siempre", "diario")
    r = c.put(f"/api/programados/{antes['id']}", json={"cada": {"tipo": "mensual"}})
    assert r.status_code == 400
    assert c.get(f"/api/programados/{antes['id']}").json()["cada"]["tipo"] == "diario"


def test_cambiar_el_pedido_pasa_de_nuevo_por_la_puerta(c):
    pid = _crear(_como(c, ANA))["id"]
    r = c.put(f"/api/programados/{pid}", json={"pedido": {"url": "https://ejemplo.com/otra", "capture_api": True}})
    assert r.status_code == 200 and r.json()["url"] == "https://ejemplo.com/otra"
    assert r.json()["pedido"]["capture_api"] is True
    assert c.put(f"/api/programados/{pid}", json={"pedido": {"url": "https://ejemplo.com/a",
                                                             "privacy_mode": "directo"}}).status_code == 403
    assert c.put(f"/api/programados/{pid}", json={"pedido": {"url": "https://ejemplo.com/a",
                                                             "cookies": "sid=1"}}).status_code == 400
    assert c.get(f"/api/programados/{pid}").json()["url"] == "https://ejemplo.com/otra"


def test_al_cambiar_el_pedido_el_rol_guardado_pasa_a_ser_el_de_quien_lo_cambia(c, monkeypatch):
    """Si a alguien le bajaron el rol, lo que edite corre con el rol que tiene ahora."""
    monkeypatch.setitem(auth.ROLE_CAPS["humano"], "programar", 5)
    pid = _crear(_como(c, {"rol": "angel", "sub": "u-carla"}))["id"]
    prog = c.app.state.ctx.programados
    carla_bajada = {"rol": "humano", "sub": "u-carla"}
    assert _como(c, carla_bajada).put(f"/api/programados/{pid}", json={"nombre": "Otro"}).status_code == 200
    assert prog.para_correr("p:u-carla", pid)["rol"] == "angel"          # sólo el nombre: no cambia
    assert c.put(f"/api/programados/{pid}", json={"pedido": {"url": "https://ejemplo.com/b"}}).status_code == 200
    assert prog.para_correr("p:u-carla", pid)["rol"] == "humano"


def test_el_rol_no_cambia_si_no_cambia_el_pedido(c):
    """`rol` acompaña al pedido nuevo: solo, no toca con qué rol corre."""
    pid = _crear(_como(c, ANA))["id"]
    prog = c.app.state.ctx.programados
    assert prog.cambiar("p:u-ana", pid, {"nombre": "Otro"}, None, rol="dios")["nombre"] == "Otro"
    assert prog.para_correr("p:u-ana", pid)["rol"] == "angel"


def test_se_puede_programar_con_un_rol_menor_pero_no_con_uno_mayor(c):
    """`rol` en el pedido baja el rol (para probar cómo corre con menos permisos); no lo sube."""
    prog = c.app.state.ctx.programados
    como_angel = {**NUEVO["pedido"], "rol": "angel"}
    pid = _crear(_como(c, ZEUS), pedido=como_angel)["id"]
    assert prog.para_correr("p:u-zeus", pid)["rol"] == "angel"           # con ése va a correr
    # Lo que un ángel no puede pedir, dios pidiendo como ángel tampoco lo programa.
    r = c.post("/api/programados", json={**NUEVO, "pedido": {**como_angel, "privacy_mode": "directo"}})
    assert r.status_code == 403
    assert _crear(c, pedido={**NUEVO["pedido"], "privacy_mode": "directo"})["pedido"]["privacy_mode"] == "directo"
    # Y al revés no sirve: un ángel que pide «como dios» sigue siendo ángel.
    pid = _crear(_como(c, ANA), pedido={**NUEVO["pedido"], "rol": "dios"})["id"]
    assert prog.para_correr("p:u-ana", pid)["rol"] == "angel"
    # Al editar el pedido vale lo mismo.
    assert _como(c, ZEUS).put(f"/api/programados/{_crear(c)['id']}",
                              json={"pedido": {**como_angel, "privacy_mode": "directo"}}).status_code == 403


def test_borrar(c):
    pid = _crear(_como(c, ANA))["id"]
    assert c.delete(f"/api/programados/{pid}").status_code == 204
    assert c.get(f"/api/programados/{pid}").status_code == 404
    assert c.delete(f"/api/programados/{pid}").status_code == 404
    assert c.get("/api/programados").json()["programados"] == []


@pytest.mark.parametrize("otro", [BETO, ZEUS])
def test_lo_de_otro_no_existe_tampoco_para_dios(c, otro):
    pid = _crear(_como(c, ANA), webhook=WEBHOOK)["id"]
    _como(c, otro)
    assert c.get("/api/programados").json()["programados"] == []
    assert c.get(f"/api/programados/{pid}").status_code == 404
    assert c.put(f"/api/programados/{pid}", json={"nombre": "mío"}).status_code == 404
    assert c.post(f"/api/programados/{pid}/correr").status_code == 404
    assert c.get(f"/api/programados/{pid}/corridas").status_code == 404
    assert c.delete(f"/api/programados/{pid}").status_code == 404
    assert c.get("/api/programados/novedades").json() == {"sin_ver": 0}
    assert _como(c, ANA).get(f"/api/programados/{pid}").json()["nombre"] == "Precios"


@pytest.mark.parametrize("raro", ["no-es-un-id", "A" * 32, "a" * 31, "..%2f..%2fetc"])
def test_un_id_raro_es_404(c, raro):
    _como(c, ANA)
    assert c.get(f"/api/programados/{raro}").status_code == 404
    assert c.delete(f"/api/programados/{raro}").status_code == 404
    assert c.post(f"/api/programados/{raro}/correr").status_code == 404


# --------------------------------------------------------------------------- correr ahora
def test_correr_ahora_encola_el_trabajo(c, fake_queue):
    pid = _crear(_como(c, ANA), webhook=WEBHOOK, ignorar=["Actualizado:"])["id"]
    r = c.post(f"/api/programados/{pid}/correr")
    assert r.status_code == 202
    (sobre,) = _en_cola(fake_queue)
    assert r.json() == {"job_id": sobre.job_id, "status": "pendiente"}
    assert (sobre.meta["dueno"], sobre.meta["origen"], sobre.rol.value) == ("p:u-ana", "programado", "angel")
    assert sobre.meta["programado"]["id"] == pid and sobre.meta["callback_url"] == WEBHOOK
    assert c.get(f"/api/programados/{pid}").json()["en_curso"] is True
    # Y se puede seguir como cualquier trabajo suyo.
    assert c.get(f"/api/jobs/{sobre.job_id}").status_code == 200
    assert "muy-secreto" not in c.get(f"/api/jobs/{sobre.job_id}").text


def test_correr_ahora_con_una_corrida_en_curso_es_409(c, fake_queue):
    pid = _crear(_como(c, ANA))["id"]
    assert c.post(f"/api/programados/{pid}/correr").status_code == 202
    r = c.post(f"/api/programados/{pid}/correr")
    assert r.status_code == 409 and "corriendo" in r.json()["detail"]
    assert len(_en_cola(fake_queue)) == 1


def test_correr_ahora_un_pedido_que_hoy_no_se_admite_dice_por_que(c, tmp_path, fake_queue):
    pid = _crear(_como(c, ANA))["id"]
    with Almacen(str(tmp_path)).conexion() as con:
        con.execute("UPDATE programados SET pedido = ? WHERE id = ?",
                    (json.dumps({"url": "https://ejemplo.com/a", "privacy_mode": "directo"}), pid))
    assert c.post(f"/api/programados/{pid}/correr").status_code == 403
    with Almacen(str(tmp_path)).conexion() as con:
        con.execute("UPDATE programados SET pedido = ? WHERE id = ?", (json.dumps({"url": "x"}), pid))
    r = c.post(f"/api/programados/{pid}/correr")
    assert r.status_code == 400 and "ya no se puede" in r.json()["detail"] and "validation" not in r.text
    assert _en_cola(fake_queue) == [] and c.get(f"/api/programados/{pid}").json()["en_curso"] is False


def test_correr_ahora_cuenta_para_el_limite_por_minuto(client_factory, cerrado, tmp_path):
    c = _como(client_factory(DATA_DIR=str(tmp_path), SECRET_KEY=CLAVE, COOKIE_SECURE="0",
                             MAX_JOBS_PER_MIN=2), ANA)
    ids = [_crear(c)["id"] for _ in range(3)]                            # crear no gasta el límite
    for _ in range(5):                                                   # pedir uno que no existe, tampoco
        assert c.post(f"/api/programados/{ID}/correr").status_code == 404
    assert [c.post(f"/api/programados/{i}/correr").status_code for i in ids] == [202, 202, 429]


# --------------------------------------------------------------------------- corridas y novedades
def _anotar_corrida(c, pid: str, texto: str, dueno="p:u-ana") -> Sobre:
    """Una corrida terminada, como la dejan el worker y el recolector."""
    prog = c.app.state.ctx.programados
    referencia = prog.para_correr(dueno, pid)["huella"]
    s = Sobre(job_id=uuid.uuid4().hex, source_url="https://ejemplo.com/precios", privacy_mode="opaco",
              rol="angel", status=JobStatus.OK, content_md=texto)
    s.meta.update({"dueno": dueno, "programado": {"id": pid}, "huella": huella_de(CLAVE, texto=texto)})
    s.meta["cambio"] = comparar(referencia, s.meta["huella"])
    assert prog.anotar(s) is True
    return s


def test_las_corridas_se_listan_y_mirarlas_baja_el_numero_del_menu(c):
    pid = _crear(_como(c, ANA))["id"]
    otro = _crear(c, nombre="Otro")["id"]
    assert c.get("/api/programados/novedades").json() == {"sin_ver": 0}
    primera, segunda = _anotar_corrida(c, pid, "Pan 100"), _anotar_corrida(c, pid, "Pan 120")
    _anotar_corrida(c, otro, "a"), _anotar_corrida(c, otro, "b")
    assert c.get("/api/programados/novedades").json() == {"sin_ver": 2}
    assert c.get(f"/api/programados/{pid}").json()["sin_ver"] == 1       # mirar el programado no lo baja
    r = c.get(f"/api/programados/{pid}/corridas")
    assert r.status_code == 200
    corridas = r.json()["corridas"]
    assert [x["job_id"] for x in corridas] == [segunda.job_id, primera.job_id]
    assert (corridas[0]["estado"], corridas[0]["cambio"], corridas[0]["resumen"]["lineas_mas"]) == ("ok", True, 1)
    assert corridas[1]["resumen"]["primera"] is True
    assert (r.json()["programado"]["id"], r.json()["programado"]["sin_ver"]) == (pid, 0)
    assert c.get("/api/programados/novedades").json() == {"sin_ver": 1}  # queda el del otro programado
    assert c.get(f"/api/programados/{pid}").json()["sin_ver"] == 0


def test_borrar_un_programado_se_lleva_sus_corridas_y_sus_novedades(c):
    pid = _crear(_como(c, ANA))["id"]
    _anotar_corrida(c, pid, "Pan 100"), _anotar_corrida(c, pid, "Pan 120")
    assert c.delete(f"/api/programados/{pid}").status_code == 204
    assert c.get("/api/programados/novedades").json() == {"sin_ver": 0}
    assert c.get(f"/api/programados/{pid}/corridas").status_code == 404
