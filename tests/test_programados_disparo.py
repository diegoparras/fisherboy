"""El disparador: mira qué programados vencieron y los pone en la cola.

Lo que se cuida: que cada uno corra una vez por turno (aunque haya dos procesos mirando), que
el trabajo salga a nombre de su dueño y con lo necesario para comparar, que una corrida
colgada o perdida no lo deje trabado para siempre, y que nada de esto tumbe el hilo.
"""
from __future__ import annotations

import json
import time
import uuid

import fakeredis
import pytest
from redis.exceptions import ConnectionError as RedisCaido

from app import programados as mod
from app.almacen import Almacen
from app.api.admision import Rechazo, armar_guardado
from app.disparador import Disparador, EnCurso
from app.models import JobStatus, Sobre
from app.privacy_policy import load_policy
from app.programados import Programados
from app.queue import JobQueue
from tests.conftest import MATRIX, make_settings
from tests.test_programados import VIERNES_7, _sobre

HORA = 3600
WEBHOOK = "https://1.1.1.1/gancho?token=muy-secreto"      # una IP: la puerta no sale a resolver nombres


def _armar(pedido: dict, rol: str, dueno: str, webhook: str | None) -> Sobre:
    """Lo que hace la puerta de admisión, sin la puerta."""
    s = Sobre(job_id=uuid.uuid4().hex, source_url=pedido["url"], privacy_mode="opaco", rol=rol)
    s.meta.update({"dueno": dueno, "origen": "programado"})
    if webhook:
        s.meta["callback_url"] = webhook
    return s


class Mundo:
    def __init__(self, tmp_path, monkeypatch) -> None:
        self.tmp_path = tmp_path
        self.t = VIERNES_7
        monkeypatch.setattr(mod, "_ahora", lambda: self.t)
        self.redis = fakeredis.FakeStrictRedis()
        self.cola = JobQueue(self.redis)
        self.prog = self.programados()
        self.disparador = self.nuevo()

    def programados(self, secreto: str = "clave-de-prueba") -> Programados:
        return Programados(Almacen(str(self.tmp_path)), secreto, min_minutos=60)

    def nuevo(self, prog: Programados | None = None, armar=_armar, **k) -> Disparador:
        return Disparador(prog or self.prog, lambda: self.cola, armar,
                          **{"cada_s": 30, "corte_s": 2 * HORA, "ahora": lambda: self.t, **k})

    def crear(self, url: str = "https://ejemplo.com/precios", horas: int = 6, dueno: str = "angel",
              **datos) -> str:
        return self.prog.crear(dueno, "angel", {"nombre": "Precios", "cada": {"tipo": "horas", "n": horas},
                                                **datos}, _sobre(url), tope=50)["id"]

    def fila(self, prog_id: str) -> dict:
        with Almacen(str(self.tmp_path)).conexion() as con:
            return dict(con.execute("SELECT * FROM programados WHERE id = ?", (prog_id,)).fetchone())

    def corridas(self, prog_id: str) -> list[dict]:
        with Almacen(str(self.tmp_path)).conexion() as con:
            return [dict(f) for f in con.execute(
                "SELECT * FROM corridas WHERE programado = ? ORDER BY cuando, rowid", (prog_id,))]

    def encolados(self) -> list[Sobre]:
        ids = [x.decode() for x in self.redis.lrange("fisherboy:queue", 0, -1)]
        return [self.cola.get(i) for i in ids]


@pytest.fixture
def m(tmp_path, monkeypatch) -> Mundo:
    return Mundo(tmp_path, monkeypatch)


# --------------------------------------------------------------------------- a quién le toca
def test_dispara_el_vencido_y_no_el_que_no_vencio(m):
    vencido, falta = m.crear("https://ejemplo.com/a", horas=6), m.crear("https://ejemplo.com/b", horas=12)
    assert m.disparador.pasada() == 0 and m.cola.depth() == 0           # recién creados: nada
    m.t += 6 * HORA + 5
    assert m.disparador.pasada() == 1
    (sobre,) = m.encolados()
    assert str(sobre.source_url) == "https://ejemplo.com/a" and sobre.status is JobStatus.PENDIENTE
    fila = m.fila(vencido)
    assert fila["en_curso"] == sobre.job_id and fila["en_curso_desde"] == m.t
    assert fila["proxima"] == m.t + 6 * HORA                             # el turno que sigue, desde ahora
    assert m.fila(falta)["en_curso"] == "" and m.fila(falta)["proxima"] == VIERNES_7 + 12 * HORA


def test_dos_pasadas_seguidas_no_encolan_dos_veces(m):
    m.crear()
    m.t += 6 * HORA
    assert (m.disparador.pasada(), m.disparador.pasada()) == (1, 0)
    assert m.cola.depth() == 1


def test_dos_disparadores_que_ven_lo_mismo_encolan_una_sola_vez(m):
    """Dos procesos de la API sobre el mismo almacén: los dos leen el vencido antes de que
    ninguno lo tome. Lo corre uno solo."""
    m.crear()
    m.t += 6 * HORA
    otro_prog = m.programados()
    lo_que_vio = otro_prog.vencidos(m.t)
    assert len(lo_que_vio) == 1
    otro_prog.vencidos = lambda *a, **k: lo_que_vio
    assert m.disparador.pasada() == 1
    assert m.nuevo(otro_prog).pasada() == 0
    assert m.cola.depth() == 1


def test_uno_pausado_no_corre(m):
    pausado = m.crear()
    m.prog.cambiar("angel", pausado, {"activo": False})
    m.t += 7 * HORA
    assert m.disparador.pasada() == 0 and m.cola.depth() == 0


def test_por_pasada_se_lanzan_hasta_un_tope_y_el_resto_en_la_que_sigue(m):
    for i in range(3):
        m.crear(f"https://ejemplo.com/{i}")
    m.t += 6 * HORA
    d = m.nuevo(por_pasada=2)
    assert (d.pasada(), d.pasada(), d.pasada()) == (2, 1, 0)


# --------------------------------------------------------------------------- cómo sale el trabajo
def test_el_trabajo_lleva_lo_que_hace_falta_para_comparar(m):
    pid = m.crear(ignorar=["Actualizado:"], avisar="siempre")
    m.t += 6 * HORA
    m.disparador.pasada()
    assert m.encolados()[0].meta["programado"] == {"id": pid, "huella": None, "ignorar": ["Actualizado:"],
                                                    "avisar": "siempre"}
    # Con una corrida anterior, viaja su huella: el worker compara contra esa.
    referencia = {"v": 1, "tipo": "lineas", "l": ["0123456789abcdef"]}
    with Almacen(str(m.tmp_path)).conexion() as con:
        con.execute("UPDATE programados SET en_curso = '', huella = ? WHERE id = ?", (json.dumps(referencia), pid))
    m.t += 6 * HORA
    m.disparador.pasada()
    assert m.encolados()[0].meta["programado"]["huella"] == referencia


def test_el_trabajo_pasa_por_la_puerta_a_nombre_de_su_dueno(m):
    """Con la puerta de verdad: el dueño, el rol guardado, el origen y el webhook."""
    settings, policy = make_settings(), load_policy(str(MATRIX))

    def armar(pedido, rol, dueno, webhook):
        return armar_guardado(settings, policy, pedido, role=rol, dueno=dueno, webhook=webhook)

    sobre = _sobre("https://ejemplo.com/precios", session="mi-sitio", capture_api=True, tier_hint=0)
    pid = m.prog.crear("p:persona-1", "angel", {"nombre": "Precios", "cada": {"tipo": "horas", "n": 6},
                                                "webhook": WEBHOOK}, sobre, tope=10)["id"]
    m.t += 6 * HORA
    assert m.nuevo(armar=armar).pasada() == 1
    (encolado,) = m.encolados()
    assert encolado.meta["dueno"] == "p:persona-1" and encolado.meta["origen"] == "programado"
    assert encolado.rol.value == "angel" and encolado.privacy_mode.value == "opaco"
    assert encolado.meta["callback_url"] == WEBHOOK and encolado.meta["programado"]["id"] == pid
    assert (encolado.meta["session"], encolado.meta["capture_api"], encolado.meta["tier_hint"]) == \
        ("mi-sitio", True, 0)
    assert "owner_jti" not in encolado.meta
    for secreto in ("proxy", "cookies", "cookies_browser", "login", "captcha_api_key"):
        assert secreto not in encolado.meta


def test_la_puerta_puede_rechazar_un_pedido_guardado():
    settings, policy = make_settings(), load_policy(str(MATRIX))
    with pytest.raises(Rechazo):                                        # el rol no admite ese modo
        armar_guardado(settings, policy, {"url": "https://ejemplo.com/a", "privacy_mode": "directo"},
                       role="angel", dueno="angel", webhook=None)
    with pytest.raises(Rechazo, match="callback_url"):                  # el webhook se revisa cada vez
        armar_guardado(settings, policy, {"url": "https://ejemplo.com/a"}, role="angel", dueno="angel",
                       webhook="http://127.0.0.1:8080/gancho")
    with pytest.raises(ValueError):                                     # un pedido que ya no vale
        armar_guardado(settings, policy, {"url": "esto no es una dirección"}, role="angel",
                       dueno="angel", webhook=None)


def test_antes_de_encolar_se_prepara_lo_que_el_worker_necesita(m):
    """Reponer la sesión guardada y la copia del modelo de IA: el worker sólo mira Redis."""
    visto = []
    m.crear(dueno="p:persona-1")
    m.t += 6 * HORA
    d = m.nuevo(preparar=lambda sobre, dueno: visto.append((m.cola.depth(), sobre.job_id, dueno)))
    assert d.pasada() == 1
    assert visto == [(0, m.encolados()[0].job_id, "p:persona-1")]      # antes de entrar a la cola


# --------------------------------------------------------------------------- la corrida anterior
def test_con_el_anterior_sin_terminar_se_saltea_el_turno(m):
    pid = m.crear(horas=1)
    m.t += HORA
    m.disparador.pasada()
    primero = m.fila(pid)["en_curso"]
    m.t += HORA                                                          # le toca de nuevo y sigue en la cola
    assert m.disparador.pasada() == 0 and m.cola.depth() == 1
    fila = m.fila(pid)
    assert (fila["en_curso"], fila["fallas"], fila["proxima"]) == (primero, 0, m.t + HORA)
    assert m.corridas(pid) == []


def test_pasado_el_corte_lo_libera_cuenta_la_falla_y_vuelve_a_correr(m):
    pid = m.crear(horas=6)
    m.t += 6 * HORA
    m.disparador.pasada()
    colgado = m.fila(pid)["en_curso"]
    m.t += 6 * HORA                                                      # 6 horas después: pasó el corte de 2
    assert m.disparador.pasada() == 1                                    # lo libera y, como le toca, corre
    fila = m.fila(pid)
    assert (fila["fallas"], fila["ultimo_estado"], fila["ultima_en"]) == (1, "error", m.t)
    assert fila["en_curso"] not in ("", colgado) and fila["proxima"] == m.t + 6 * HORA
    (corrida,) = m.corridas(pid)
    assert (corrida["job_id"], corrida["estado"], corrida["cambio"]) == (colgado, "error", 0)
    assert "no terminó" in json.loads(corrida["resumen"])["error"]


def test_una_corrida_colgada_se_libera_aunque_todavia_no_le_toque(m):
    """Uno semanal cuyo trabajo se perdió no puede quedar «corriendo» una semana."""
    pid = m.crear(horas=24 * 7)
    perdido = m.disparador.correr_ahora("angel", pid)
    m.redis.flushall()
    m.t += 120
    assert m.disparador.pasada() == 0                                    # no le toca: no corre
    fila = m.fila(pid)
    assert (fila["en_curso"], fila["fallas"], fila["proxima"]) == ("", 1, VIERNES_7 + 24 * 7 * HORA)
    assert m.corridas(pid)[0]["job_id"] == perdido
    # Y uno pausado también se libera.
    m.disparador.correr_ahora("angel", pid)
    m.prog.cambiar("angel", pid, {"activo": False})
    m.t += 3 * HORA
    assert m.disparador.pasada() == 0 and m.fila(pid)["en_curso"] == ""


def test_si_el_trabajo_anterior_se_perdio_cuenta_la_falla_y_vuelve_a_correr(m):
    pid = m.crear(horas=1)
    m.t += HORA
    m.disparador.pasada()
    m.redis.flushall()                                                   # Redis se reinició
    m.t += HORA
    assert m.disparador.pasada() == 1
    assert m.fila(pid)["fallas"] == 1 and m.cola.depth() == 1
    assert "se perdió" in json.loads(m.corridas(pid)[0]["resumen"])["error"]


def test_si_el_anterior_termino_y_falta_anotarlo_espera(m):
    pid = m.crear(horas=1)
    m.t += HORA
    m.disparador.pasada()
    sobre = m.encolados()[0]
    sobre.status = JobStatus.OK
    m.cola.save(sobre)
    m.t += HORA
    antes = m.fila(pid)
    assert m.disparador.pasada() == 0 and m.fila(pid) == antes           # ni falla ni otro trabajo
    m.t += HORA                                                          # y si nadie lo anota, pasa el corte
    assert m.disparador.pasada() == 1 and m.fila(pid)["fallas"] == 1


def test_un_trabajo_recien_tomado_no_se_da_por_perdido(m):
    """Entre que se toma y que entra a la cola hay un instante: otro proceso no lo ve en Redis."""
    pid = m.crear(horas=1)
    m.t += HORA
    with Almacen(str(m.tmp_path)).conexion() as con:
        con.execute("UPDATE programados SET en_curso = ?, en_curso_desde = ? WHERE id = ?",
                    ("a" * 32, m.t - 5, pid))
    assert m.disparador.pasada() == 0
    assert (m.fila(pid)["en_curso"], m.fila(pid)["fallas"]) == ("a" * 32, 0)
    m.t += 120
    assert m.disparador.pasada() == 1 and m.fila(pid)["fallas"] == 1


# --------------------------------------------------------------------------- cuando no se puede
class _Rechazo(Exception):
    detalle = "Tu rol 'angel' no admite el modo 'directo'."


def test_si_la_puerta_lo_rechaza_es_una_falla_con_el_motivo(m):
    def rechaza(*a):
        raise _Rechazo()

    pid = m.crear(horas=1)
    d = m.nuevo(armar=rechaza)
    m.t += HORA
    assert (d.pasada(), d.pasada()) == (0, 0)                            # y no se reintenta cada 30 segundos
    fila = m.fila(pid)
    assert (fila["fallas"], fila["en_curso"], fila["proxima"], fila["activo"]) == (1, "", m.t + HORA, 1)
    (corrida,) = m.corridas(pid)
    assert corrida["estado"] == "error" and json.loads(corrida["resumen"]) == {"error": _Rechazo.detalle}
    assert m.cola.depth() == 0


def test_a_la_tercera_falla_seguida_se_pausa_solo(m):
    def rechaza(*a):
        raise _Rechazo()

    pid = m.crear(horas=1)
    d = m.nuevo(armar=rechaza)
    for _ in range(5):
        m.t += HORA
        d.pasada()
    vista = m.prog.leer("angel", pid)
    assert (vista["fallas"], vista["activo"], vista["estado"]) == (3, False, "con_fallas")
    assert len(m.corridas(pid)) == 3


def test_un_pedido_que_ya_no_se_puede_armar_es_una_falla_sin_detalles_internos(m):
    def rompe(*a):
        raise ValueError("1 validation error for JobRequest\nurl\n  input_value='x'")

    pid = m.crear(horas=1)
    m.t += HORA
    assert m.nuevo(armar=rompe).pasada() == 0
    motivo = json.loads(m.corridas(pid)[0]["resumen"])["error"]
    assert "ya no se puede" in motivo and "validation" not in motivo


def test_sin_poder_leer_de_quien_es_no_corre_y_dice_por_que(m):
    pid = m.crear(horas=1)
    m.t += HORA
    assert m.nuevo(m.programados("otra-clave")).pasada() == 0
    assert m.cola.depth() == 0 and m.fila(pid)["fallas"] == 1
    assert "SECRET_KEY" in json.loads(m.corridas(pid)[0]["resumen"])["error"]


def test_si_no_se_puede_encolar_queda_libre_y_le_sigue_tocando(m):
    class ColaRota:
        def get(self, job_id):
            return None

        def enqueue(self, sobre):
            raise RedisCaido("sin Redis")

    pid = m.crear(horas=1)
    m.t += HORA
    antes = m.fila(pid)
    rota = Disparador(m.prog, ColaRota, _armar, cada_s=30, corte_s=2 * HORA, ahora=lambda: m.t)
    assert rota.pasada() == 0                                            # y no lanza
    assert m.fila(pid) == antes                                          # ni tomado, ni falla, ni corrido de hora
    assert m.disparador.pasada() == 1


def test_si_preparar_falla_tampoco_queda_tomado(m):
    def falla(sobre, dueno):
        raise RedisCaido("sin Redis")

    pid = m.crear(horas=1)
    m.t += HORA
    antes = m.fila(pid)
    assert m.nuevo(preparar=falla).pasada() == 0
    assert m.fila(pid) == antes and m.cola.depth() == 0


def test_sin_redis_o_sin_almacen_no_pasa_nada(m, tmp_path):
    def sin_redis():
        raise RedisCaido("sin Redis")

    m.crear(horas=1)
    m.t += HORA
    assert Disparador(m.prog, sin_redis, _armar, cada_s=30, corte_s=HORA, ahora=lambda: m.t).pasada() == 0
    # Sin dónde guardar o sin SECRET_KEY no hay programados: ni siquiera se molesta a Redis.
    llamadas = []

    def cola_contada():
        llamadas.append(1)
        return m.cola

    sin_almacen = Programados(Almacen(str(tmp_path / "no-existe")), "clave", min_minutos=60)
    for prog in (sin_almacen, m.programados("")):
        d = Disparador(prog, cola_contada, _armar, cada_s=30, corte_s=HORA, ahora=lambda: m.t)
        assert d.pasada() == 0
    assert llamadas == []


# --------------------------------------------------------------------------- correr ahora
def test_correr_ahora_no_espera_a_la_hora_ni_la_cambia(m):
    pid = m.crear(horas=6)
    job_id = m.disparador.correr_ahora("angel", pid)
    (sobre,) = m.encolados()
    assert job_id == sobre.job_id and sobre.meta["programado"]["id"] == pid
    fila = m.fila(pid)
    assert (fila["en_curso"], fila["proxima"]) == (job_id, VIERNES_7 + 6 * HORA)


def test_correr_ahora_tambien_uno_pausado_y_nunca_el_de_otro(m):
    pid = m.crear()
    m.prog.cambiar("angel", pid, {"activo": False})
    assert m.disparador.correr_ahora("beto", pid) is None
    assert m.disparador.correr_ahora("angel", "f" * 32) is None
    assert m.disparador.correr_ahora("angel", "no es un id") is None
    assert m.cola.depth() == 0
    assert m.disparador.correr_ahora("angel", pid) and m.cola.depth() == 1
    assert m.fila(pid)["activo"] == 0                                    # sigue pausado


def test_correr_ahora_con_una_corrida_en_curso_avisa(m):
    pid = m.crear()
    m.disparador.correr_ahora("angel", pid)
    with pytest.raises(EnCurso):
        m.disparador.correr_ahora("angel", pid)
    assert m.cola.depth() == 1


def test_correr_ahora_deja_ver_el_rechazo_y_no_lo_cuenta_como_falla(m):
    def rechaza(*a):
        raise _Rechazo()

    pid = m.crear()
    with pytest.raises(_Rechazo):
        m.nuevo(armar=rechaza).correr_ahora("angel", pid)
    assert (m.fila(pid)["fallas"], m.fila(pid)["en_curso"], m.corridas(pid)) == (0, "", [])


# --------------------------------------------------------------------------- el hilo
def test_el_hilo_dispara_solo_y_se_puede_detener(m):
    m.crear(horas=1)
    m.t += HORA
    d = m.nuevo(cada_s=0.01)
    assert d.andando() is False
    assert d.arrancar() is True and d.arrancar() is True and d.andando() is True
    limite = time.monotonic() + 5
    while m.cola.depth() == 0 and time.monotonic() < limite:
        time.sleep(0.01)
    d.detener()
    assert m.cola.depth() == 1 and d.andando() is False


def test_sin_clave_el_hilo_no_arranca(m):
    d = m.nuevo(m.programados(""))
    assert d.arrancar() is False and d.andando() is False


# --------------------------------------------------------------------------- en la app
def test_la_app_arranca_el_disparador_y_lo_detiene_al_salir(client_factory, tmp_path):
    c = client_factory(DATA_DIR=str(tmp_path), SECRET_KEY="clave-de-prueba")
    d = c.app.state.ctx.disparador
    assert d.andando() is False
    with c:
        assert d.andando() is True
    assert d.andando() is False


def test_sin_clave_la_app_no_arranca_el_disparador(client_factory, tmp_path):
    c = client_factory(DATA_DIR=str(tmp_path))
    with c:
        assert c.app.state.ctx.disparador.andando() is False
        assert c.app.state.ctx.programados.disponible() is False


def test_la_app_le_pasa_a_los_programados_sus_opciones(client_factory, tmp_path):
    ctx = client_factory(DATA_DIR=str(tmp_path), SECRET_KEY="clave-de-prueba", PROGRAMADO_CADA_S=7,
                         PROGRAMADO_CORTE_S=900, PROGRAMADO_MIN_MINUTOS=120).app.state.ctx
    assert (ctx.disparador._cada_s, ctx.disparador._corte_s) == (7, 900)
    with pytest.raises(mod.Invalido):                                   # el mínimo es el de la configuración
        ctx.programados.crear("angel", "angel", {"nombre": "x", "cada": {"tipo": "horas", "n": 1}},
                              _sobre(), tope=10)
    assert ctx.programados.crear("angel", "angel", {"nombre": "x", "cada": {"tipo": "diario", "hora": "08:00"}},
                                 _sobre(), tope=10)["nombre"] == "x"


def test_en_la_app_el_que_vencio_entra_a_la_cola_por_la_puerta_y_con_lo_suyo_repuesto(
        client_factory, tmp_path, fake_queue, monkeypatch):
    from app.api.contexto import Contexto

    repuestas, copias = [], []

    class Sesiones:
        def conciliar(self, dueno, nombre):
            repuestas.append((dueno, nombre))

    c = client_factory(DATA_DIR=str(tmp_path), SECRET_KEY="clave-de-prueba")
    ctx = c.app.state.ctx
    monkeypatch.setattr(Contexto, "login_store", lambda self: Sesiones())
    monkeypatch.setattr("app.ajustes_ia.AjustesIA.asegurar_copia", lambda self: copias.append(1) or True)
    datos = {"nombre": "Precios", "cada": {"tipo": "horas", "n": 6}}
    con_sesion = ctx.programados.crear("p:persona-1", "angel", datos, _sobre(session="mi-sitio"), tope=10)["id"]
    ctx.programados.crear("p:persona-1", "angel", datos, _sobre("https://ejemplo.com/otra"), tope=10)
    with Almacen(str(tmp_path)).conexion() as con:
        con.execute("UPDATE programados SET proxima = 1")                # ya les toca
    assert ctx.disparador.pasada() == 2
    sobres = {s.meta["programado"]["id"]: s for s in
              (fake_queue.get(i.decode()) for i in fake_queue._r.lrange("fisherboy:queue", 0, -1))}
    assert len(sobres) == 2
    sobre = sobres[con_sesion]
    assert (sobre.meta["dueno"], sobre.meta["origen"], sobre.rol.value) == ("p:persona-1", "programado", "angel")
    assert repuestas == [("p:persona-1", "mi-sitio")] and len(copias) == 2


# --------------------------------------------------------------------------- carreras y bordes
def _con_vista_vieja(m, **k) -> Disparador:
    """Otro proceso que leyó los vencidos antes de que pasara lo que sigue en la prueba."""
    otro = m.programados()
    vistos = otro.vencidos(m.t)
    assert vistos
    otro.vencidos = lambda *a, **kw: vistos
    return m.nuevo(otro, **k)


def test_si_lo_corrieron_a_mano_justo_antes_no_se_pisa(m):
    pid = m.crear(horas=1)
    m.t += HORA
    atrasado = _con_vista_vieja(m)
    a_mano = m.disparador.correr_ahora("angel", pid)                    # no toca el horario
    assert atrasado.pasada() == 0
    assert m.fila(pid)["en_curso"] == a_mano and m.cola.depth() == 1


def test_si_otro_ya_lo_corrio_y_termino_el_atrasado_no_lo_corre_de_nuevo(m):
    pid = m.crear(horas=1)
    m.t += HORA
    atrasado = _con_vista_vieja(m)
    assert m.disparador.pasada() == 1
    with Almacen(str(m.tmp_path)).conexion() as con:                    # terminó y se anotó
        con.execute("UPDATE programados SET en_curso = '' WHERE id = ?", (pid,))
    assert atrasado.pasada() == 0 and m.cola.depth() == 1


def test_dos_procesos_no_cuentan_dos_veces_la_misma_falla(m):
    def rechaza(*a):
        raise _Rechazo()

    pid = m.crear(horas=1)
    m.t += HORA
    atrasado = _con_vista_vieja(m, armar=rechaza)
    assert m.nuevo(armar=rechaza).pasada() == 0 and atrasado.pasada() == 0
    assert m.fila(pid)["fallas"] == 1 and len(m.corridas(pid)) == 1


def test_dos_pedidos_de_correr_ahora_a_la_vez_encolan_uno(m):
    pid = m.crear()
    visto = m.prog.para_correr("angel", pid)                            # los dos lo ven libre
    m.disparador.correr_ahora("angel", pid)
    m.prog.para_correr = lambda *a: visto
    with pytest.raises(EnCurso):
        m.disparador.correr_ahora("angel", pid)
    assert m.cola.depth() == 1


def test_a_mano_corre_aunque_no_se_pueda_leer_de_quien_es(m):
    """Quien lo pide ya dijo quién es: no hace falta descifrarlo."""
    pid = m.crear(dueno="p:persona-1")
    otra_clave = m.nuevo(m.programados("otra-clave"))
    assert otra_clave.correr_ahora("p:persona-1", pid)
    assert m.encolados()[0].meta["dueno"] == "p:persona-1"


def test_el_motivo_de_una_falla_se_guarda_recortado(m):
    class Largo(Exception):
        detalle = "x" * 5000

    def rechaza(*a):
        raise Largo()

    pid = m.crear(horas=1)
    m.t += HORA
    m.nuevo(armar=rechaza).pasada()
    assert len(json.loads(m.corridas(pid)[0]["resumen"])["error"]) == 300


def test_una_huella_guardada_ilegible_no_frena_la_corrida(m):
    pid = m.crear(horas=1)
    with Almacen(str(m.tmp_path)).conexion() as con:
        con.execute("UPDATE programados SET huella = 'esto no es json' WHERE id = ?", (pid,))
    m.t += HORA
    assert m.disparador.pasada() == 1
    assert m.encolados()[0].meta["programado"]["huella"] is None        # corre como la primera vez


def test_un_pedido_guardado_no_puede_traer_su_propio_rol_ni_su_aviso():
    settings, policy = make_settings(), load_policy(str(MATRIX))
    sobre = armar_guardado(settings, policy, {"url": "https://ejemplo.com/a", "rol": "dios",
                                              "callback_url": "https://1.1.1.1/otro"},
                           role="angel", dueno="angel", webhook=None)
    assert sobre.rol.value == "angel" and "callback_url" not in sobre.meta
    assert "owner_jti" not in sobre.meta and sobre.meta["origen"] == "programado"


# --------------------------------------------------------------------------- un sobre ilegible
def test_un_sobre_que_no_se_puede_leer_no_frena_a_los_demas(m):
    """Lo que hay en Redis puede no ser un sobre (un worker de otra versión en medio de una
    actualización, un valor cortado). Eso es problema de ese programado, no de todos."""
    trabado = m.crear("https://ejemplo.com/a", horas=6)
    m.t += 6 * HORA + 5
    assert m.disparador.pasada() == 1
    m.redis.set(m.cola._key(m.fila(trabado)["en_curso"]), "{esto no es un sobre")
    otro = m.crear("https://ejemplo.com/b", horas=1)
    m.t += HORA + 5
    assert m.disparador.pasada() == 1                                   # el otro sale igual
    assert m.fila(otro)["en_curso"]
    # Y el del sobre roto queda libre: es una corrida perdida.
    assert m.fila(trabado)["en_curso"] == ""
    assert [c["estado"] for c in m.corridas(trabado)] == ["error"]


def test_un_sobre_ilegible_tampoco_frena_cuando_le_vuelve_a_tocar(m):
    """El mismo caso, pero dentro del minuto de gracia: todavía no se da por perdida."""
    trabado = m.crear("https://ejemplo.com/a", horas=6)
    otro = m.crear("https://ejemplo.com/b", horas=6)
    m.t += 6 * HORA - 10
    job_id = m.disparador.correr_ahora("angel", trabado)                # a mano: no mueve su hora
    m.redis.set(m.cola._key(job_id), "{esto no es un sobre")
    m.t += 15                                                           # vencieron los dos
    assert m.disparador.pasada() == 1
    assert m.fila(otro)["en_curso"] and m.fila(trabado)["en_curso"] == job_id
    assert m.corridas(trabado) == []
