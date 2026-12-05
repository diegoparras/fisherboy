"""Cuando la corrida de un programado termina.

Del lado del worker: compara con la corrida anterior y decide si avisa. Del lado de la API:
el recolector anota la corrida (queda la referencia nueva, la cuenta de fallas, lo que falta
mirar). Lo que se cuida: que no avise de más ni de menos, que un error no pise la referencia
buena, y que anotar dos veces lo mismo no cuente doble.
"""
from __future__ import annotations

import json
import uuid

import pytest

from app import programados as mod
from app import worker
from app.almacen import Almacen
from app.historial import Historial
from app.huella import clave_id, comparar, huella_de
from app.models import JobStatus, Sobre
from app.pipeline import PipelineDeps
from app.programados import FALLAS_MAX, Programados
from app.recolector import Recolector
from tests.conftest import make_settings
from tests.test_programados import VIERNES_7
from tests.test_programados import _sobre as _pedido

S = "clave-de-prueba"
WEBHOOK = "https://1.1.1.1/gancho?token=muy-secreto"
SIN_CAMBIO = {"primera": False, "cambio": False, "nuevos": 0, "se_fueron": 0, "cambiaron": 0,
              "campos": [], "lineas_mas": 0, "lineas_menos": 0}


# =========================================================================== el worker
def _de_programado(avisar="cambio", referencia=None, prog_id="a" * 32, **meta) -> Sobre:
    """Un trabajo como lo deja el disparador en la cola."""
    s = Sobre(job_id=uuid.uuid4().hex, source_url="https://ejemplo.com/precios", privacy_mode="opaco",
              rol="angel")
    s.meta.update({"dueno": "angel", "origen": "programado", "callback_url": WEBHOOK,
                   "programado_id": prog_id,
                   "programado": {"id": prog_id, "huella": referencia, "ignorar": [], "avisar": avisar},
                   **meta})
    return s


def _worker(cola, sobre, monkeypatch, *, texto="Pan 100", final=JobStatus.OK, con_huella=True):
    """Corre el worker sobre ese trabajo. → (el sobre como quedó guardado, los avisos que salieron)."""
    avisos = []

    def _proceso(s, deps):
        s.status = final
        # La huella se saca apenas se trae la página: un trabajo que falla después (el
        # modelo de IA, por ejemplo) la lleva igual.
        if con_huella and isinstance(s.meta.get("programado"), dict):
            s.meta["huella"] = huella_de(S, texto=texto)
        if final is JobStatus.OK:
            s.content_md = texto
        else:
            s.error = "No se pudo traer la página."
        return s

    def _aviso(s, url, **k):
        avisos.append((url, s.public_dump(mode="json")))
        return True

    monkeypatch.setattr(worker, "process_job", _proceso)
    monkeypatch.setattr(worker, "post_callback", _aviso)
    cola.save(sobre)
    deps = PipelineDeps(fetch=None, extract=None, anonymize_opaco=None)
    worker.handle_one(cola, deps, make_settings(), sobre.job_id)
    return cola.get(sobre.job_id), avisos


def test_la_primera_corrida_queda_de_referencia_y_no_avisa(fake_queue, monkeypatch):
    guardado, avisos = _worker(fake_queue, _de_programado(), monkeypatch)
    assert avisos == []
    assert guardado.meta["cambio"] == {**SIN_CAMBIO, "primera": True}
    assert guardado.meta["huella"] == huella_de(S, texto="Pan 100")      # la API la guarda de referencia
    assert fake_queue.terminado_pendiente() == guardado.job_id           # y se entera de que terminó


def test_si_no_cambio_no_avisa(fake_queue, monkeypatch):
    sobre = _de_programado(referencia=huella_de(S, texto="Pan 100"))
    guardado, avisos = _worker(fake_queue, sobre, monkeypatch)
    assert avisos == [] and guardado.meta["cambio"] == SIN_CAMBIO


def test_si_cambio_avisa_una_vez_y_dice_que_cambio(fake_queue, monkeypatch):
    sobre = _de_programado(referencia=huella_de(S, texto="Pan 90\nLeche 200"))
    guardado, avisos = _worker(fake_queue, sobre, monkeypatch, texto="Pan 100\nLeche 200")
    ((url, cuerpo),) = avisos
    assert url == WEBHOOK
    assert cuerpo["meta"]["cambio"] == {**SIN_CAMBIO, "cambio": True, "lineas_mas": 1, "lineas_menos": 1}
    assert cuerpo["meta"]["programado_id"] == "a" * 32 and cuerpo["status"] == "ok"
    # Lo interno no sale en el aviso.
    for clave in ("huella", "programado", "callback_url", "dueno"):
        assert clave not in cuerpo["meta"]
    assert guardado.meta["cambio"]["cambio"] is True


def test_la_huella_anterior_no_vuelve_a_viajar(fake_queue, monkeypatch):
    """Ya se comparó: no hace falta que el sobre la siga cargando (pesa)."""
    sobre = _de_programado(referencia=huella_de(S, texto="Pan 90"))
    guardado, _ = _worker(fake_queue, sobre, monkeypatch)
    assert guardado.meta["programado"] == {"id": "a" * 32, "ignorar": [], "avisar": "cambio"}


@pytest.mark.parametrize("referencia,final", [(None, JobStatus.OK), (huella_de(S, texto="Pan 100"), JobStatus.OK),
                                               (huella_de(S, texto="Pan 90"), JobStatus.OK),
                                               (huella_de(S, texto="Pan 100"), JobStatus.ERROR)])
def test_con_avisar_siempre_avisa_cada_corrida(fake_queue, monkeypatch, referencia, final):
    sobre = _de_programado(avisar="siempre", referencia=referencia)
    _, avisos = _worker(fake_queue, sobre, monkeypatch, final=final)
    assert len(avisos) == 1 and avisos[0][1]["status"] == final.value


@pytest.mark.parametrize("avisar", ["nunca", "otra cosa", None, 1])
def test_con_avisar_nunca_o_un_valor_raro_no_avisa_ni_con_cambio(fake_queue, monkeypatch, avisar):
    sobre = _de_programado(avisar=avisar, referencia=huella_de(S, texto="Pan 90"))
    guardado, avisos = _worker(fake_queue, sobre, monkeypatch)
    assert avisos == [] and guardado.meta["cambio"]["cambio"] is True    # se anota igual


def test_un_error_no_es_un_cambio(fake_queue, monkeypatch):
    sobre = _de_programado(referencia=huella_de(S, texto="Pan 90"))
    guardado, avisos = _worker(fake_queue, sobre, monkeypatch, final=JobStatus.ERROR)
    assert avisos == [] and "cambio" not in guardado.meta


def test_sin_huella_no_hay_con_que_comparar(fake_queue, monkeypatch):
    """El worker sin SECRET_KEY no saca huella: no puede decir que cambió."""
    sobre = _de_programado(referencia=huella_de(S, texto="Pan 90"))
    guardado, avisos = _worker(fake_queue, sobre, monkeypatch, con_huella=False)
    assert avisos == [] and "cambio" not in guardado.meta
    _, avisos = _worker(fake_queue, _de_programado(avisar="siempre"), monkeypatch, con_huella=False)
    assert len(avisos) == 1


def test_si_comparar_falla_el_trabajo_igual_queda_terminado_y_no_avisa(fake_queue, monkeypatch):
    def _rota(*a):
        raise RuntimeError("no se pudo")

    monkeypatch.setattr(worker, "comparar", _rota)
    sobre = _de_programado(avisar="cambio", referencia=huella_de(S, texto="Pan 90"))
    guardado, avisos = _worker(fake_queue, sobre, monkeypatch)
    assert guardado.status is JobStatus.OK and avisos == []
    assert fake_queue.terminado_pendiente() == guardado.job_id


def test_un_trabajo_comun_avisa_como_siempre(fake_queue, monkeypatch):
    comun = _de_programado()
    del comun.meta["programado"]
    guardado, avisos = _worker(fake_queue, comun, monkeypatch)
    assert len(avisos) == 1 and "cambio" not in guardado.meta
    raro = _de_programado()
    raro.meta["programado"] = "no es de un programado"
    assert len(_worker(fake_queue, raro, monkeypatch)[1]) == 1


def test_sin_webhook_no_hay_a_quien_avisar(fake_queue, monkeypatch):
    sobre = _de_programado(avisar="siempre")
    del sobre.meta["callback_url"]
    guardado, avisos = _worker(fake_queue, sobre, monkeypatch)
    assert avisos == [] and guardado.meta["cambio"]["primera"] is True


# =========================================================================== la API anota
class Mundo:
    def __init__(self, tmp_path, monkeypatch, cola) -> None:
        self.tmp_path, self.cola, self.t = tmp_path, cola, VIERNES_7
        monkeypatch.setattr(mod, "_ahora", lambda: self.t)
        self.prog = Programados(Almacen(str(tmp_path)), S, min_minutos=60)
        self.id = self.crear()

    def crear(self, dueno="angel") -> str:
        return self.prog.crear(dueno, "angel", {"nombre": "Precios", "cada": {"tipo": "horas", "n": 6}},
                               _pedido(), tope=50)["id"]

    def corrida(self, texto="Pan 100", *, final=JobStatus.OK, prog_id=None, dueno="angel",
                en_curso=True, con_huella=True) -> Sobre:
        """Un trabajo del programado, terminado, como lo deja el worker."""
        prog_id = prog_id or self.id
        fila = self.fila(prog_id) or {}
        s = Sobre(job_id=uuid.uuid4().hex, source_url="https://ejemplo.com/precios", privacy_mode="opaco",
                  rol="angel", status=final)
        s.meta.update({"dueno": dueno, "origen": "programado", "programado_id": prog_id,
                       "programado": {"id": prog_id, "ignorar": [], "avisar": "cambio"}})
        if final is JobStatus.OK:
            s.content_md = texto
            if con_huella:
                s.meta["huella"] = huella_de(S, texto=texto)
                s.meta["cambio"] = comparar(json.loads(fila.get("huella") or "null"), s.meta["huella"])
        else:
            s.error = "No se pudo traer la página."
        if en_curso and fila:
            with Almacen(str(self.tmp_path)).conexion() as con:
                con.execute("UPDATE programados SET en_curso = ?, en_curso_desde = ? WHERE id = ?",
                            (s.job_id, self.t, prog_id))
        return s

    def fila(self, prog_id=None) -> dict | None:
        with Almacen(str(self.tmp_path)).conexion() as con:
            f = con.execute("SELECT * FROM programados WHERE id = ?", (prog_id or self.id,)).fetchone()
        return dict(f) if f else None

    def vista(self) -> dict:
        return self.prog.leer("angel", self.id)

    def corridas(self) -> list[dict]:
        return self.prog.corridas("angel", self.id)

    def guardadas(self, prog_id=None) -> int:
        """Cuántas corridas hay de verdad en el almacén (la lista sólo trae hasta el tope)."""
        with Almacen(str(self.tmp_path)).conexion() as con:
            return con.execute("SELECT COUNT(*) FROM corridas WHERE programado = ?",
                               (prog_id or self.id,)).fetchone()[0]


@pytest.fixture
def m(tmp_path, monkeypatch, fake_queue) -> Mundo:
    return Mundo(tmp_path, monkeypatch, fake_queue)


def test_la_primera_corrida_queda_anotada_y_deja_la_referencia(m):
    sobre = m.corrida("Pan 100")
    m.t += 90
    assert m.prog.anotar(sobre) is True
    vista = m.vista()
    assert (vista["ultima_en"], vista["ultimo_estado"], vista["fallas"], vista["en_curso"]) == (m.t, "ok", 0, False)
    assert (vista["sin_ver"], vista["ultimo_cambio_en"]) == (0, None)    # la primera no es un cambio
    assert json.loads(m.fila()["huella"]) == huella_de(S, texto="Pan 100")
    assert m.corridas() == [{"job_id": sobre.job_id, "cuando": m.t, "estado": "ok", "cambio": False,
                             "resumen": {**SIN_CAMBIO, "primera": True}}]


def test_una_corrida_con_cambio_suma_a_lo_que_falta_mirar_y_pasa_a_ser_la_referencia(m):
    m.prog.anotar(m.corrida("Pan 100"))
    m.t += 6 * 3600
    distinta = m.corrida("Pan 120")
    assert m.prog.anotar(distinta) is True
    vista = m.vista()
    assert (vista["sin_ver"], vista["ultimo_cambio_en"], vista["ultima_en"]) == (1, m.t, m.t)
    assert json.loads(m.fila()["huella"]) == huella_de(S, texto="Pan 120")
    ultima = m.corridas()[0]
    assert (ultima["job_id"], ultima["cambio"]) == (distinta.job_id, True)
    assert ultima["resumen"] == {**SIN_CAMBIO, "cambio": True, "lineas_mas": 1, "lineas_menos": 1}
    # Otra igual a ésta: no suma.
    m.t += 6 * 3600
    m.prog.anotar(m.corrida("Pan 120"))
    assert (m.vista()["sin_ver"], m.vista()["ultimo_cambio_en"]) == (1, m.t - 6 * 3600)
    assert [c["cambio"] for c in m.corridas()] == [False, True, False]


def test_un_error_no_pisa_la_referencia_y_cuenta_una_falla(m):
    m.prog.anotar(m.corrida("Pan 100"))
    m.t += 60
    fallida = m.corrida(final=JobStatus.ERROR)
    # Falló después de traer la página: trae huella, y hasta un «cambió». No valen.
    fallida.meta["huella"] = huella_de(S, texto="una página de error")
    fallida.meta["cambio"] = {**SIN_CAMBIO, "cambio": True, "lineas_mas": 1}
    assert m.prog.anotar(fallida) is True
    assert (m.vista()["sin_ver"], m.vista()["ultimo_cambio_en"]) == (0, None)
    vista = m.vista()
    assert (vista["fallas"], vista["ultimo_estado"], vista["en_curso"], vista["activo"]) == (1, "error", False, True)
    assert json.loads(m.fila()["huella"]) == huella_de(S, texto="Pan 100")
    assert m.corridas()[0] == {"job_id": fallida.job_id, "cuando": m.t, "estado": "error", "cambio": False,
                               "resumen": {"error": "No se pudo traer la página."}}


def test_tres_fallas_seguidas_lo_pausan_y_una_buena_en_el_medio_vuelve_a_cero(m):
    for _ in range(FALLAS_MAX - 1):
        m.prog.anotar(m.corrida(final=JobStatus.ERROR))
    assert (m.vista()["fallas"], m.vista()["activo"]) == (2, True)
    m.prog.anotar(m.corrida("Pan 100"))                                  # una buena
    assert m.vista()["fallas"] == 0
    for _ in range(FALLAS_MAX):
        assert m.vista()["activo"] is True
        m.prog.anotar(m.corrida(final=JobStatus.ERROR))
    assert (m.vista()["fallas"], m.vista()["activo"], m.vista()["estado"]) == (3, False, "con_fallas")


def test_anotar_dos_veces_la_misma_corrida_no_cuenta_doble(m):
    m.prog.anotar(m.corrida("Pan 100"))
    distinta, fallida = m.corrida("Pan 120"), m.corrida(final=JobStatus.ERROR)
    for sobre in (distinta, distinta, fallida, fallida):
        assert m.prog.anotar(sobre) is True
    assert (m.vista()["sin_ver"], m.vista()["fallas"], len(m.corridas())) == (1, 1, 3)


def test_si_el_programado_se_borro_mientras_corria_no_hay_nada_que_anotar(m):
    sobre = m.corrida("Pan 100")
    m.prog.borrar("angel", m.id)
    assert m.prog.anotar(sobre) is None
    with Almacen(str(m.tmp_path)).conexion() as con:
        assert con.execute("SELECT COUNT(*) FROM corridas").fetchone()[0] == 0


def test_lo_que_no_es_la_corrida_terminada_de_un_programado_suyo_no_se_anota(m):
    ajeno = m.corrida("Pan 100", dueno="beto", en_curso=False)           # dice ser de otro
    sin_terminar = m.corrida("Pan 100", en_curso=False)
    sin_terminar.status = JobStatus.PENDIENTE
    comun = m.corrida("Pan 100", en_curso=False)
    del comun.meta["programado"]
    raro = m.corrida("Pan 100", en_curso=False)
    raro.meta["programado"] = {"id": "no es un id"}
    antes = m.fila()
    for sobre in (ajeno, sin_terminar, comun, raro):
        assert m.prog.anotar(sobre) is None
    assert m.fila() == antes and m.corridas() == []


def test_anotar_una_corrida_vieja_no_libera_la_que_esta_corriendo_ahora(m):
    vieja = m.corrida("Pan 100", en_curso=False)
    nueva = m.corrida("Pan 100")                                         # ésta es la que está en curso
    assert m.prog.anotar(vieja) is True
    assert m.fila()["en_curso"] == nueva.job_id
    m.prog.anotar(nueva)
    assert (m.fila()["en_curso"], m.fila()["en_curso_desde"]) == ("", 0)


def test_una_corrida_que_ya_se_dio_por_perdida_no_se_anota_de_nuevo_si_al_final_termina(m):
    tardia = m.corrida("Pan 100")
    interno = m.prog.para_correr("angel", m.id)
    assert m.prog.falla(interno, "La corrida anterior no terminó a tiempo.", m.t, mover=False)
    assert m.prog.anotar(tardia) is True                                 # ya estaba cerrada: nada más
    assert (m.vista()["fallas"], m.vista()["ultimo_estado"], m.fila()["huella"]) == (1, "error", "")
    assert [c["estado"] for c in m.corridas()] == ["error"]


def test_una_corrida_que_no_se_pudo_comparar_es_una_falla(m):
    """El worker sin SECRET_KEY trae la página pero no saca huella: el programado correría
    «bien» para siempre sin avisar nunca nada. Tiene que notarse."""
    m.prog.anotar(m.corrida("Pan 100"))
    sin_huella = m.corrida("Pan 120", con_huella=False)
    assert m.prog.anotar(sin_huella) is True
    assert json.loads(m.fila()["huella"]) == huella_de(S, texto="Pan 100")       # la referencia no se toca
    assert (m.vista()["ultimo_estado"], m.vista()["sin_ver"], m.vista()["fallas"]) == ("error", 0, 1)
    ultima = m.corridas()[0]
    assert ultima["estado"] == "error" and "SECRET_KEY" in ultima["resumen"]["error"]
    for _ in range(2):
        m.t += 60
        m.prog.anotar(m.corrida("Pan 120", con_huella=False))
    assert m.vista()["activo"] is False                                     # a la tercera, pausado


@pytest.mark.parametrize("huella", [
    huella_de("otra-clave", texto="Pan 120"),                # el worker tiene otra SECRET_KEY
    {"v": 1, "tipo": "lineas", "l": ["0123456789abcdef"]},   # no dice con qué clave se hizo
    {"v": 1, "tipo": "lineas", "l": "no es una lista", "k": clave_id(S)},   # con la clave, pero rota
    "una huella", ["x"], 7,
])
def test_una_huella_de_otra_clave_o_rota_no_pasa_a_ser_la_referencia(m, huella):
    m.prog.anotar(m.corrida("Pan 100"))
    sobre = m.corrida("Pan 120")
    sobre.meta["huella"] = huella
    sobre.meta["cambio"] = {"cambio": True, "lineas_mas": 1}
    assert m.prog.anotar(sobre) is True
    assert json.loads(m.fila()["huella"]) == huella_de(S, texto="Pan 100")
    assert (m.vista()["ultimo_estado"], m.vista()["sin_ver"], m.vista()["fallas"]) == ("error", 0, 1)
    assert "SECRET_KEY" in m.corridas()[0]["resumen"]["error"]


def test_del_resumen_se_guarda_solo_lo_que_se_espera(m):
    """Lo que viene de Redis no se cree a ciegas: ni claves de más ni textos enormes."""
    sobre = m.corrida("Pan 100")
    sobre.meta["cambio"] = {"cambio": True, "nuevos": 3, "campos": ["precio", 7, "x" * 500] + ["c"] * 50,
                            "lineas_mas": "muchas", "se_fueron": 10 ** 30, "otra": {"cosa": "x" * 10_000}}
    sobre.error = None
    m.prog.anotar(sobre)
    resumen = m.corridas()[0]["resumen"]
    assert set(resumen) == set(SIN_CAMBIO)
    assert (resumen["cambio"], resumen["nuevos"], resumen["lineas_mas"]) == (True, 3, 0)
    assert len(resumen["campos"]) <= 20 and all(isinstance(c, str) and len(c) <= 60 for c in resumen["campos"])
    assert resumen["campos"][0] == "precio" and resumen["se_fueron"] == 1_000_000
    # Y el motivo de un error, recortado.
    fallida = m.corrida(final=JobStatus.ERROR)
    fallida.error = "e" * 5000
    m.prog.anotar(fallida)
    assert len(m.corridas()[0]["resumen"]["error"]) == 300


@pytest.mark.parametrize("basura", ["cambió", ["cambio"], 7, True])
def test_un_cambio_que_no_es_lo_esperado_se_anota_sin_resumen(m, basura):
    m.prog.anotar(m.corrida("Pan 100"))
    sobre = m.corrida("Pan 120")
    sobre.meta["cambio"] = basura
    assert m.prog.anotar(sobre) is True
    assert m.corridas()[0]["resumen"] == {} and m.corridas()[0]["cambio"] is False
    assert (m.vista()["ultimo_estado"], m.vista()["sin_ver"]) == ("ok", 0)


def test_de_cada_programado_se_guardan_solo_las_ultimas_corridas(m, monkeypatch):
    """La lista no crece para siempre: pasado el tope se van las más viejas."""
    monkeypatch.setattr(mod, "CORRIDAS_MAX", 3)
    otro = m.crear()
    ajena = m.corrida("Pan 100", prog_id=otro)
    m.prog.anotar(ajena)
    hechas = []
    for i in range(5):
        m.t += 60
        sobre = m.corrida(f"Pan {100 + i}")
        assert m.prog.anotar(sobre) is True
        hechas.append(sobre.job_id)
    assert [c["job_id"] for c in m.corridas()] == hechas[:1:-1]          # las tres últimas
    assert m.guardadas() == 3                                            # y las demás se borraron de verdad
    assert [c["job_id"] for c in m.prog.corridas("angel", otro)] == [ajena.job_id]   # las de otro no se tocan
    # Las que no salieron cuentan igual para el tope.
    m.t += 60
    interno = m.prog.para_correr("angel", m.id)
    assert m.prog.falla(interno, "La puerta lo rechazó.", m.t, mover=True)
    assert [c["estado"] for c in m.corridas()] == ["error", "ok", "ok"]
    assert [c["job_id"] for c in m.corridas()][1:] == hechas[:2:-1]
    assert m.guardadas() == 3


def test_la_lista_de_corridas_trae_hasta_el_tope(m):
    assert mod.CORRIDAS_MAX == 500
    for i in range(3):
        m.t += 60
        m.prog.anotar(m.corrida(f"Pan {i}"))
    assert len(m.corridas()) == 3 and len(m.prog.corridas("angel", m.id, limite=2)) == 2


def test_sin_donde_guardar_la_corrida_queda_para_despues(tmp_path, monkeypatch, fake_queue):
    m = Mundo(tmp_path, monkeypatch, fake_queue)
    sobre = m.corrida("Pan 100")
    sin_almacen = Programados(Almacen(str(tmp_path / "no-existe")), S, min_minutos=60)
    assert sin_almacen.anotar(sobre) is False                            # False: se reintenta


# =========================================================================== el recolector
def _historial(tmp_path, dias=30) -> Historial:
    return Historial(Almacen(str(tmp_path)), str(tmp_path), dias=dias, maximo=2000, max_mb=20)


def _terminar(m: Mundo, sobre: Sobre) -> Sobre:
    m.cola.save(sobre)
    m.cola.avisar_terminado(sobre.job_id)
    return sobre


def test_el_recolector_anota_la_corrida_y_ademas_la_guarda_en_el_historial(m, tmp_path):
    h = _historial(tmp_path)
    sobre = _terminar(m, m.corrida("Pan 100"))
    assert Recolector(lambda: m.cola, h, m.prog).pasada() == 1
    assert m.vista()["ultimo_estado"] == "ok" and len(m.corridas()) == 1
    (fila,) = h.listar("angel")
    assert fila["id"] == sobre.job_id and fila["origen"] == "programado"
    guardado = h.leer("angel", sobre.job_id)
    assert guardado["meta"]["programado_id"] == m.id and "huella" not in guardado["meta"]
    assert m.cola.terminado_pendiente() is None


def test_con_el_historial_apagado_las_corridas_igual_se_anotan(m, tmp_path):
    apagado = _historial(tmp_path, dias=0)
    _terminar(m, m.corrida("Pan 100"))
    comun = Sobre(job_id=uuid.uuid4().hex, source_url="https://ejemplo.com/a", privacy_mode="opaco",
                  rol="angel", status=JobStatus.OK, content_md="# Hola")
    comun.meta["dueno"] = "angel"
    _terminar(m, comun)
    r = Recolector(lambda: m.cola, apagado, m.prog)
    assert r.pasada() == 1                                               # la corrida; el común no se guarda
    assert m.vista()["ultimo_estado"] == "ok" and m.cola.terminado_pendiente() is None
    assert _historial(tmp_path).listar("angel") == []


def test_sin_programados_el_recolector_anda_como_antes(m, tmp_path):
    h = _historial(tmp_path)
    sobre = _terminar(m, m.corrida("Pan 100"))
    assert Recolector(lambda: m.cola, h).pasada() == 1
    assert [f["id"] for f in h.listar("angel")] == [sobre.job_id] and m.corridas() == []


class _AnotaMal:
    """Programados que falla al anotar las primeras `veces`."""

    con_clave = True

    def __init__(self, real, veces):
        self._real, self.veces, self.intentos = real, veces, 0

    def disponible(self):
        return True

    def anotar(self, sobre):
        self.intentos += 1
        return False if self.intentos <= self.veces else self._real.anotar(sobre)


def test_si_no_se_pudo_anotar_queda_para_la_proxima_pasada(m, tmp_path):
    h = _historial(tmp_path)
    _terminar(m, m.corrida("Pan 100"))
    r = Recolector(lambda: m.cola, h, _AnotaMal(m.prog, veces=1))
    assert r.pasada() == 0 and m.cola.terminado_pendiente() is not None and m.corridas() == []
    assert h.listar("angel") == []                                       # primero se anota; después, el historial
    assert r.pasada() == 1 and len(m.corridas()) == 1 and len(h.listar("angel")) == 1


def test_una_corrida_que_nunca_se_puede_anotar_no_traba_la_lista(m, tmp_path):
    _terminar(m, m.corrida("Pan 100"))
    r = Recolector(lambda: m.cola, _historial(tmp_path), _AnotaMal(m.prog, veces=99))
    for _ in range(4):
        r.pasada()
    assert m.cola.terminado_pendiente() is None


def test_el_hilo_del_recolector_arranca_si_hay_programados_aunque_no_haya_historial(m, tmp_path):
    apagado = _historial(tmp_path, dias=0)
    sin_clave = Programados(Almacen(str(tmp_path)), "", min_minutos=60)
    assert Recolector(lambda: m.cola, apagado, sin_clave, cada_s=0.05).arrancar() is False
    r = Recolector(lambda: m.cola, apagado, m.prog, cada_s=0.05)
    try:
        assert r.arrancar() is True and r.andando() is True
    finally:
        r.detener()


# =========================================================================== de punta a punta
def test_en_la_app_una_corrida_va_del_disparador_al_worker_y_vuelve_anotada(
        client_factory, tmp_path, fake_queue, monkeypatch):
    c = client_factory(DATA_DIR=str(tmp_path), SECRET_KEY=S)
    ctx = c.app.state.ctx
    pid = ctx.programados.crear("angel", "angel", {"nombre": "Precios", "cada": {"tipo": "horas", "n": 6},
                                                   "webhook": WEBHOOK}, _pedido(), tope=10)["id"]

    def _una_corrida(texto: str) -> list:
        with Almacen(str(tmp_path)).conexion() as con:
            con.execute("UPDATE programados SET proxima = 1 WHERE id = ?", (pid,))
        assert ctx.disparador.pasada() == 1
        job_id = fake_queue.pop(timeout_s=1)
        encolado = fake_queue.get(job_id)
        assert encolado.public_dump()["meta"]["programado_id"] == pid
        _, avisos = _worker(fake_queue, encolado, monkeypatch, texto=texto)
        assert ctx.recolector.pasada() == 1
        return avisos

    assert _una_corrida("Pan 100") == []                                 # la primera: referencia
    assert _una_corrida("Pan 100") == []                                 # igual
    avisos = _una_corrida("Pan 120")                                     # cambió: avisa
    assert len(avisos) == 1 and avisos[0][0] == WEBHOOK
    vista = ctx.programados.leer("angel", pid)
    assert (vista["sin_ver"], vista["ultimo_estado"], vista["en_curso"], vista["fallas"]) == (1, "ok", False, 0)
    assert [x["cambio"] for x in ctx.programados.corridas("angel", pid)] == [True, False, False]
    assert len(ctx.historial.listar("angel")) == 3
