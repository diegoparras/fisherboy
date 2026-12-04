"""Lotes: un grupo de trabajos comunes que entra a la cola de a tandas (etapa 3 de la 2.0).

Lo que importa: que un lote grande no tape la cola, que ningún trabajo entre dos veces, que
un reinicio de la API no lo deje a medias, y que nadie vea ni borre el lote de otro.
"""
from __future__ import annotations

import threading
import time
import uuid

import pytest

from app.lotes import Lotes, limpiar_direcciones
from app.models import JobStatus, Sobre
from app.queue import JobQueue


def _sobres(n: int, dueno="angel") -> list[Sobre]:
    out = []
    for i in range(n):
        s = Sobre(job_id=uuid.uuid4().hex, source_url=f"https://ejemplo.com/p{i}",
                  privacy_mode="opaco", rol="angel")
        s.meta.update({"dueno": dueno, "origen": "lote"})
        out.append(s)
    return out


def _lotes(cola, tanda=3, corte_s=1800) -> Lotes:
    return Lotes(lambda: cola, tanda=tanda, corte_s=corte_s)


def _crear(lotes, n=10, dueno="angel", descartadas=()):
    sobres = _sobres(n, dueno)
    lote = lotes.crear(dueno, "angel", {"privacy_mode": "opaco", "output_format": "markdown"},
                       sobres, list(descartadas))
    return lote, sobres


def _en_cola(cola: JobQueue) -> list[str]:
    """Los ids en la cola, del próximo en salir al último."""
    return [x.decode() for x in reversed(cola._r.lrange("fisherboy:queue", 0, -1))]


def _terminar(cola: JobQueue, job_id: str, status=JobStatus.OK, md="# Listo", error=None):
    """Lo que hace el worker: saca el trabajo de la cola y lo deja terminado."""
    cola._r.lrem("fisherboy:queue", 0, job_id)
    s = cola.get(job_id)
    s.status, s.content_md, s.error, s.tier_usado = status, md, error, 1
    cola.save(s)


def _estados(lote: dict) -> list[str]:
    return [f["estado"] for f in lote["filas"]]


@pytest.fixture
def cola(fake_queue):
    return fake_queue


# --------------------------------------------------------------------------- limpiar la lista
def test_limpiar_quita_espacios_vacias_y_repetidas():
    urls, descartadas = limpiar_direcciones(
        ["  https://ejemplo.com/a  ", "", "   ", "https://ejemplo.com/b", "https://ejemplo.com/a"])
    assert urls == ["https://ejemplo.com/a", "https://ejemplo.com/b"]
    assert descartadas == [{"url": "https://ejemplo.com/a", "motivo": "repetida"}]


def test_limpiar_completa_el_esquema_que_falta():
    urls, descartadas = limpiar_direcciones(["ejemplo.com/a", "www.ejemplo.com", "http://sin-s.com/x"])
    assert urls == ["https://ejemplo.com/a", "https://www.ejemplo.com/", "http://sin-s.com/x"]
    assert descartadas == []


def test_dos_formas_de_escribir_la_misma_direccion_son_una():
    urls, descartadas = limpiar_direcciones(["ejemplo.com", "https://ejemplo.com/", "HTTPS://EJEMPLO.COM"])
    assert urls == ["https://ejemplo.com/"]
    assert [d["motivo"] for d in descartadas] == ["repetida", "repetida"]


@pytest.mark.parametrize("mala", ["hola mundo", "url", "ftp://ejemplo.com/x", "javascript:alert(1)",
                                  "https://", "mailto:a@ejemplo.com", "ejemplo .com", "//",
                                  "https://ejemplo.com/a b", "ejemplo.com/a	otra.com",
                                  "https://ejemplo.com/" + "a" * 3000])
def test_lo_que_no_es_una_direccion_web_se_descarta_con_su_motivo(mala):
    urls, descartadas = limpiar_direcciones(["https://ejemplo.com/a", mala])
    assert urls == ["https://ejemplo.com/a"]
    assert [d["motivo"] for d in descartadas] == ["invalida"]
    assert descartadas[0]["url"] == mala.strip()[:300]


def test_una_direccion_local_o_una_ip_no_se_descartan_por_la_forma():
    """Si se puede ir o no lo decide el worker (el chequeo de red interna), no la limpieza."""
    urls, _ = limpiar_direcciones(["http://localhost:8080/x", "http://10.0.0.5/a", "http://[::1]/b"])
    assert len(urls) == 3


@pytest.mark.parametrize("cruda,queda", [
    ("ejemplo.com:8080/x", "https://ejemplo.com:8080/x"),
    ("localhost:3000", "https://localhost:3000/"),
    ("10.0.0.5:8000/a?b=1", "https://10.0.0.5:8000/a?b=1"),
])
def test_un_sitio_con_puerto_y_sin_esquema_tambien_vale(cruda, queda):
    assert limpiar_direcciones([cruda]) == ([queda], [])


@pytest.mark.parametrize("mala", ["tel:12345", "sitio:80", "ejemplo.com:99999/x", "mailto:1234"])
def test_lo_que_parece_un_puerto_pero_no_es_un_sitio_se_descarta(mala):
    assert limpiar_direcciones([mala]) == ([], [{"url": mala, "motivo": "invalida"}])


def test_limpiar_no_se_rompe_con_cosas_que_no_son_texto():
    urls, descartadas = limpiar_direcciones(["https://ejemplo.com/a", None, 7, {"x": 1}])
    assert urls == ["https://ejemplo.com/a"] and len(descartadas) == 3


# --------------------------------------------------------------------------- las tandas
def test_al_crear_entra_la_primera_tanda_y_el_resto_espera(cola):
    lotes = _lotes(cola, tanda=3)
    lote, sobres = _crear(lotes, 10)
    assert lote["total"] == 10 and len(lote["id"]) == 32
    assert _en_cola(cola) == [s.job_id for s in sobres[:3]]            # en el orden pedido
    leido = lotes.leer("angel", lote["id"])
    assert _estados(leido) == ["corriendo"] * 3 + ["espera"] * 7
    assert [f["url"] for f in leido["filas"]] == [f"https://ejemplo.com/p{i}" for i in range(10)]
    assert all(cola.get(s.job_id) is not None for s in sobres)         # todos pedibles por su id


def test_cada_trabajo_del_lote_sabe_de_que_lote_es(cola):
    lotes = _lotes(cola)
    lote, sobres = _crear(lotes, 2)
    assert {cola.get(s.job_id).meta["lote"] for s in sobres} == {lote["id"]}


def test_nunca_hay_mas_que_la_tanda_en_la_cola_o_corriendo(cola):
    lotes = _lotes(cola, tanda=3)
    lote, sobres = _crear(lotes, 10)
    for _ in range(5):
        lotes.alimentar()                                   # insistir no mete más
    assert len(_en_cola(cola)) == 3
    cola.pop(timeout_s=1)                                   # el worker tomó uno: sigue contando
    lotes.alimentar()
    assert len(_en_cola(cola)) == 2
    assert _estados(lotes.leer("angel", lote["id"])).count("corriendo") == 3


def test_cuando_uno_termina_entra_el_siguiente(cola):
    lotes = _lotes(cola, tanda=3)
    lote, sobres = _crear(lotes, 10)
    _terminar(cola, sobres[0].job_id)
    _terminar(cola, sobres[1].job_id, status=JobStatus.ERROR, md=None, error="no respondió")
    assert lotes.alimentar() == 2
    assert _en_cola(cola) == [s.job_id for s in sobres[2:5]]
    leido = lotes.leer("angel", lote["id"])
    assert _estados(leido) == ["ok", "error"] + ["corriendo"] * 3 + ["espera"] * 5
    assert leido["filas"][0]["tier"] == 1 and leido["filas"][0]["bytes"] == len("# Listo")
    assert leido["filas"][1]["error"] == "no respondió"
    assert (leido["hechos"], leido["errores"], leido["estado"]) == (2, 1, "corriendo")


def test_un_trabajo_suelto_no_espera_a_todo_el_lote(cola):
    lotes = _lotes(cola, tanda=3)
    _crear(lotes, 200)
    suelto = Sobre(job_id="suelto", source_url="https://otro.com/", privacy_mode="opaco", rol="angel")
    cola.enqueue(suelto)
    assert _en_cola(cola).index("suelto") == 3              # detrás de una tanda, no de 200


def test_el_lote_termina_cuando_no_queda_nada(cola):
    lotes = _lotes(cola, tanda=4)
    lote, sobres = _crear(lotes, 6)
    for _ in range(3):
        for job_id in _en_cola(cola):
            _terminar(cola, job_id)
        lotes.alimentar()
    leido = lotes.leer("angel", lote["id"])
    assert _estados(leido) == ["ok"] * 6
    assert (leido["hechos"], leido["errores"], leido["estado"]) == (6, 0, "terminado")
    assert lotes.alimentar() == 0 and _en_cola(cola) == []


def test_dos_apis_alimentando_no_encolan_dos_veces(cola):
    """Dos réplicas sobre el mismo Redis: cada trabajo sale de la espera una sola vez."""
    a, b = _lotes(cola, tanda=3), _lotes(cola, tanda=3)
    lote, sobres = _crear(a, 30)
    vistos: list[str] = []
    for _ in range(40):
        for job_id in _en_cola(cola):
            vistos.append(job_id)
            _terminar(cola, job_id)
        a.alimentar()
        b.alimentar()
    assert sorted(vistos) == sorted(s.job_id for s in sobres)
    assert b.leer("angel", lote["id"])["estado"] == "terminado"


def test_si_la_api_se_reinicia_el_lote_sigue_donde_estaba(cola):
    lote, sobres = _crear(_lotes(cola, tanda=2), 5)
    _terminar(cola, sobres[0].job_id)
    nueva = _lotes(cola, tanda=2)                           # otra instancia: no recuerda nada
    assert nueva.alimentar() == 1
    assert _estados(nueva.leer("angel", lote["id"])) == ["ok", "corriendo", "corriendo", "espera", "espera"]


def test_uno_que_quedo_sin_anotar_se_resuelve_mirando_el_trabajo(cola):
    """La API se cayó justo después de pasarlo a la cola: no está en espera ni en vuelo."""
    lotes = _lotes(cola, tanda=1)
    lote, sobres = _crear(lotes, 2)
    cola._r.srem(f"fisherboy:lote:{lote['id']}:vuelo", sobres[0].job_id)
    assert _estados(lotes.leer("angel", lote["id"]))[0] == "corriendo"
    _terminar(cola, sobres[0].job_id)
    assert _estados(lotes.leer("angel", lote["id"]))[0] == "ok"


def test_un_trabajo_que_desaparecio_no_deja_el_lote_colgado(cola):
    lotes = _lotes(cola, tanda=1)
    lote, sobres = _crear(lotes, 2)
    cola._r.delete(cola._key(sobres[0].job_id))             # lo borró su dueño, o venció
    cola._r.lrem("fisherboy:queue", 0, sobres[0].job_id)
    assert lotes.alimentar() == 1
    leido = lotes.leer("angel", lote["id"])
    assert _estados(leido) == ["error", "corriendo"] and leido["filas"][0]["error"] == "vencido"


def test_lo_que_anota_al_leer_tambien_vence(cola):
    lotes = _lotes(cola, tanda=1)
    lote, sobres = _crear(lotes, 2)
    cola._r.srem(f"fisherboy:lote:{lote['id']}:vuelo", sobres[0].job_id)
    _terminar(cola, sobres[0].job_id)
    assert _estados(lotes.leer("angel", lote["id"]))[0] == "ok"
    assert 0 < cola._r.ttl(f"fisherboy:lote:{lote['id']}:filas") <= 24 * 3600


# --------------------------------------------------------------------------- el worker se cayó
@pytest.fixture
def reloj(monkeypatch):
    """El tiempo, a mano: `reloj[0] += 60` es un minuto después."""
    from app import lotes as mod
    ahora = [1_800_000_000]
    monkeypatch.setattr(mod, "_ahora", lambda: ahora[0])
    return ahora


def _lo_saca_el_worker(cola, job_id):
    cola._r.lrem("fisherboy:queue", 0, job_id)


def test_uno_que_el_worker_dejo_a_medias_no_frena_el_lote(cola, reloj):
    lotes = _lotes(cola, tanda=1, corte_s=600)
    lote, sobres = _crear(lotes, 3)
    _lo_saca_el_worker(cola, sobres[0].job_id)              # …y se cae sin terminarlo
    assert lotes.alimentar() == 0                           # recién salió de la cola: se lo espera
    reloj[0] += 599
    assert lotes.alimentar() == 0
    assert _estados(lotes.leer("angel", lote["id"])) == ["corriendo", "espera", "espera"]
    reloj[0] += 2
    assert lotes.alimentar() == 1                           # pasó el corte: entra el que sigue
    leido = lotes.leer("angel", lote["id"])
    assert _estados(leido) == ["error", "corriendo", "espera"]
    assert leido["filas"][0]["error"] == "sin_respuesta" and leido["errores"] == 1


def test_esperar_en_la_cola_no_cuenta_para_el_corte(cola, reloj):
    """El reloj corre desde que el worker lo sacó, no desde que entró a la cola."""
    lotes = _lotes(cola, tanda=1, corte_s=600)
    lote, sobres = _crear(lotes, 2)
    assert lotes.alimentar() == 0
    reloj[0] += 10_000                                      # la cola venía muy cargada
    assert lotes.alimentar() == 0
    assert _estados(lotes.leer("angel", lote["id"])) == ["corriendo", "espera"]
    _lo_saca_el_worker(cola, sobres[0].job_id)
    assert lotes.alimentar() == 0
    reloj[0] += 599
    assert lotes.alimentar() == 0
    assert _estados(lotes.leer("angel", lote["id"])) == ["corriendo", "espera"]


def test_si_el_que_se_dio_por_perdido_al_final_termina_la_fila_se_corrige(cola, reloj):
    lotes = _lotes(cola, tanda=1, corte_s=600)
    lote, sobres = _crear(lotes, 2)
    _lo_saca_el_worker(cola, sobres[0].job_id)
    lotes.alimentar()
    reloj[0] += 601
    lotes.alimentar()
    assert lotes.listar("angel")[0]["errores"] == 1
    _terminar(cola, sobres[0].job_id)                       # tardó, pero llegó
    assert lotes.listar("angel")[0]["errores"] == 0
    leido = lotes.leer("angel", lote["id"])
    assert _estados(leido) == ["ok", "corriendo"] and leido["filas"][0]["error"] is None


def test_el_que_se_dio_por_perdido_sigue_diciendo_que_se_corto_aunque_venza(cola, reloj):
    lotes = _lotes(cola, tanda=1, corte_s=600)
    lote, sobres = _crear(lotes, 2)
    _lo_saca_el_worker(cola, sobres[0].job_id)
    lotes.alimentar()
    reloj[0] += 601
    lotes.alimentar()
    cola._r.delete(cola._key(sobres[0].job_id))             # pasaron las 24 horas
    assert lotes.leer("angel", lote["id"])["filas"][0]["error"] == "sin_respuesta"


def test_borrar_no_deja_nada_del_lote_en_redis(cola, reloj):
    lotes = _lotes(cola, tanda=2, corte_s=600)
    lote, sobres = _crear(lotes, 4)
    _terminar(cola, sobres[0].job_id)
    _lo_saca_el_worker(cola, sobres[1].job_id)
    lotes.alimentar()
    assert len(cola._r.keys(f"fisherboy:lote:{lote['id']}*")) == 5
    assert lotes.borrar("angel", lote["id"]) is True
    assert cola._r.keys(f"fisherboy:lote:{lote['id']}*") == []


def test_el_lote_termina_aunque_el_ultimo_haya_quedado_a_medias(cola, reloj):
    lotes = _lotes(cola, tanda=2, corte_s=600)
    lote, sobres = _crear(lotes, 2)
    _terminar(cola, sobres[0].job_id)
    _lo_saca_el_worker(cola, sobres[1].job_id)
    lotes.alimentar()
    assert lotes.listar("angel")[0]["estado"] == "corriendo"
    reloj[0] += 601
    lotes.alimentar()
    resumen = lotes.listar("angel")[0]
    assert (resumen["estado"], resumen["hechos"], resumen["errores"]) == ("terminado", 2, 1)
    assert cola._r.scard("fisherboy:lotes:activos") == 0


def test_con_el_corte_en_cero_no_se_da_a_nadie_por_perdido(cola, reloj):
    lotes = _lotes(cola, tanda=1, corte_s=0)
    lote, sobres = _crear(lotes, 2)
    _lo_saca_el_worker(cola, sobres[0].job_id)
    lotes.alimentar()
    reloj[0] += 500_000
    assert lotes.alimentar() == 0
    assert _estados(lotes.leer("angel", lote["id"])) == ["corriendo", "espera"]


def test_lo_que_se_anota_para_el_corte_se_va_con_el_trabajo(cola, reloj):
    lotes = _lotes(cola, tanda=1, corte_s=600)
    lote, sobres = _crear(lotes, 1)
    _lo_saca_el_worker(cola, sobres[0].job_id)
    lotes.alimentar()
    assert 0 < cola._r.ttl(f"fisherboy:lote:{lote['id']}:fuera") <= 24 * 3600
    _terminar(cola, sobres[0].job_id)
    lotes.alimentar()
    assert cola._r.exists(f"fisherboy:lote:{lote['id']}:fuera") == 0


# --------------------------------------------------------------------------- cuando algo falla
def test_un_lote_roto_no_frena_a_los_demas(cola, monkeypatch):
    lotes = _lotes(cola, tanda=1)
    roto, _ = _crear(lotes, 2)
    sano, sobres = _crear(lotes, 2)
    cola._r.delete(f"fisherboy:lote:{roto['id']}:vuelo")
    cola._r.set(f"fisherboy:lote:{roto['id']}:vuelo", "esto no es un conjunto")
    # El roto primero, para que la prueba no dependa del orden en que Redis los devuelve.
    de_verdad = cola._r.smembers

    def el_roto_primero(clave):
        todos = de_verdad(clave)
        if clave != "fisherboy:lotes:activos":
            return todos
        return sorted(todos, key=lambda x: (x.decode() if isinstance(x, bytes) else x) != roto["id"])

    monkeypatch.setattr(cola._r, "smembers", el_roto_primero)
    _terminar(cola, sobres[0].job_id)
    assert lotes.alimentar() == 1
    assert _estados(lotes.leer("angel", sano["id"])) == ["ok", "corriendo"]


def test_si_redis_se_cae_a_mitad_de_la_pasada_no_se_insiste_con_cada_lote(cola, monkeypatch):
    from redis.exceptions import ConnectionError as RedisCaido
    lotes = _lotes(cola, tanda=1)
    for _ in range(3):
        _crear(lotes, 2)
    intentos = []

    def caido(_cola, lote_id):
        intentos.append(lote_id)
        raise RedisCaido("se cortó")

    monkeypatch.setattr(lotes, "_alimentar_uno", caido)
    assert lotes.alimentar() == 0 and len(intentos) == 1


def test_borrar_espera_a_que_termine_la_pasada_del_que_alimenta(cola):
    lotes = _lotes(cola)
    lote, _ = _crear(lotes, 5)
    lotes._candado.acquire()                                # una pasada en curso
    try:
        hilo = threading.Thread(target=lotes.borrar, args=("angel", lote["id"]))
        hilo.start()
        hilo.join(0.3)
        assert hilo.is_alive() and lotes.leer("angel", lote["id"]) is not None
    finally:
        lotes._candado.release()
    hilo.join(3)
    assert not hilo.is_alive() and lotes.leer("angel", lote["id"]) is None


def test_la_primera_tanda_no_se_cruza_con_una_pasada_en_curso(cola):
    lotes = _lotes(cola)
    lotes._candado.acquire()
    try:
        hilo = threading.Thread(target=_crear, args=(lotes, 5))
        hilo.start()
        hilo.join(0.3)
        assert hilo.is_alive() and _en_cola(cola) == []
    finally:
        lotes._candado.release()
    hilo.join(3)
    assert not hilo.is_alive() and len(_en_cola(cola)) == 3


def test_redis_caido_no_tumba_al_que_alimenta():
    def _sin_cola():
        raise ConnectionError("no hay redis")

    assert Lotes(_sin_cola, tanda=3).alimentar() == 0


# --------------------------------------------------------------------------- listar y de quién es
def test_listar_trae_los_lotes_del_dueno_lo_mas_nuevo_primero(cola, monkeypatch):
    from app import lotes as mod
    reloj = iter(range(1_800_000_000, 1_800_000_100))
    monkeypatch.setattr(mod, "_ahora", lambda: next(reloj))
    lotes = _lotes(cola)
    viejo, _ = _crear(lotes, 2)
    nuevo, sobres = _crear(lotes, 4, descartadas=[{"url": "x", "motivo": "invalida"}])
    _terminar(cola, sobres[0].job_id, status=JobStatus.ERROR, error="falló")
    lotes.alimentar()
    lista = lotes.listar("angel")
    assert [x["id"] for x in lista] == [nuevo["id"], viejo["id"]]
    assert (lista[0]["total"], lista[0]["hechos"], lista[0]["errores"]) == (4, 1, 1)
    assert lista[0]["estado"] == "corriendo" and lista[0]["creado_en"] > lista[1]["creado_en"]
    assert lista[0]["descartadas"] == 1 and "filas" not in lista[0]
    assert lista[0]["opciones"] == {"privacy_mode": "opaco", "output_format": "markdown"}


def test_las_descartadas_se_guardan_hasta_un_tope_pero_se_cuentan_todas(cola):
    """Dos mil líneas malas no viajan en cada consulta del avance."""
    lotes = _lotes(cola)
    muchas = [{"url": f"mala {i}", "motivo": "invalida"} for i in range(250)]
    lote, _ = _crear(lotes, 2, descartadas=muchas)
    assert lote["descartadas"] == muchas                    # a quien lo lanzó se le dicen todas
    leido = lotes.leer("angel", lote["id"])
    assert leido["descartadas"] == muchas[:100] and leido["descartadas_total"] == 250
    assert lotes.listar("angel")[0]["descartadas"] == 250


def test_el_lote_de_otro_no_existe(cola):
    lotes = _lotes(cola)
    lote, sobres = _crear(lotes, 3, dueno="p:ana")
    assert lotes.listar("p:beto") == [] and lotes.listar("") == []
    assert lotes.leer("p:beto", lote["id"]) is None and lotes.leer(None, lote["id"]) is None
    assert lotes.borrar("p:beto", lote["id"]) is False
    assert lotes.leer("p:ana", lote["id"]) is not None       # sigue ahí
    assert lotes.leer("p:ana", "no-existe") is None and lotes.leer("p:ana", "../x") is None


def test_el_dueno_no_queda_en_claro_en_el_registro(cola):
    lote, _ = _crear(_lotes(cola), 1, dueno="p:u-ana-123")
    assert b"u-ana-123" not in cola._r.get(f"fisherboy:lote:{lote['id']}")


def test_el_registro_del_lote_no_lleva_secretos(cola):
    lotes = _lotes(cola)
    sobres = _sobres(2)
    for s in sobres:
        s.meta.update({"proxy": "http://u:clave-del-proxy@1.2.3.4:8080", "cookies": "sid=galleta"})
    lote = lotes.crear("angel", "angel", {"privacy_mode": "opaco"}, sobres, [])
    crudo = cola._r.get(f"fisherboy:lote:{lote['id']}")
    assert b"clave-del-proxy" not in crudo and b"galleta" not in crudo


# --------------------------------------------------------------------------- borrar
def test_borrar_cancela_lo_que_no_empezo(cola):
    lotes = _lotes(cola, tanda=3)
    lote, sobres = _crear(lotes, 8)
    corriendo = cola.pop(timeout_s=1)                       # el worker ya tomó uno
    assert lotes.borrar("angel", lote["id"]) is True
    assert cola._r.scard("fisherboy:lotes:activos") == 0 and cola._r.keys("fisherboy:lotes:de:*") == []
    assert _en_cola(cola) == []                             # los dos encolados sin empezar, afuera
    assert lotes.alimentar() == 0 and _en_cola(cola) == []  # y no entra ninguno más
    assert cola.get(corriendo) is not None                  # el que corría sigue su camino
    assert [s.job_id for s in sobres if cola.get(s.job_id) is not None] == [corriendo]
    assert lotes.listar("angel") == [] and lotes.leer("angel", lote["id"]) is None
    assert cola._r.keys(f"fisherboy:lote:{lote['id']}*") == []


def test_borrar_no_se_lleva_lo_que_ya_termino(cola):
    lotes = _lotes(cola, tanda=2)
    lote, sobres = _crear(lotes, 3)
    _terminar(cola, sobres[0].job_id)
    lotes.alimentar()
    lotes.borrar("angel", lote["id"])
    assert cola.get(sobres[0].job_id).status == JobStatus.OK    # sigue pedible por su id


def test_borrar_dos_veces_no_rompe(cola):
    lotes = _lotes(cola)
    lote, _ = _crear(lotes, 2)
    assert lotes.borrar("angel", lote["id"]) is True
    assert lotes.borrar("angel", lote["id"]) is False


# --------------------------------------------------------------------------- vencimiento y el hilo
def test_todo_lo_del_lote_vence_con_sus_trabajos(cola):
    lotes = _lotes(cola, tanda=1)
    lote, sobres = _crear(lotes, 3)
    _terminar(cola, sobres[0].job_id)
    lotes.alimentar()
    for clave in cola._r.keys(f"fisherboy:lote:{lote['id']}*") + cola._r.keys("fisherboy:lotes:de:*"):
        assert 0 < cola._r.ttl(clave) <= 24 * 3600, clave


def test_un_lote_cuyo_registro_vencio_sale_de_los_activos(cola):
    lotes = _lotes(cola, tanda=1)
    lote, _ = _crear(lotes, 3)
    cola._r.delete(f"fisherboy:lote:{lote['id']}")
    assert lotes.alimentar() == 0
    assert cola._r.scard("fisherboy:lotes:activos") == 0
    assert lotes.listar("angel") == [] and cola._r.keys("fisherboy:lotes:de:*") == []


def _esperar(condicion, segundos=3.0):
    limite = time.time() + segundos
    while time.time() < limite:
        if condicion():
            return True
        time.sleep(0.02)
    return False


def test_el_hilo_alimenta_solo(cola):
    lotes = Lotes(lambda: cola, tanda=1, cada_s=0.05)
    lote, sobres = _crear(lotes, 3)
    assert lotes.andando() is False
    assert lotes.arrancar() is True and lotes.andando() is True
    try:
        _terminar(cola, sobres[0].job_id)
        assert _esperar(lambda: _en_cola(cola) == [sobres[1].job_id])
    finally:
        lotes.detener()
    assert lotes.andando() is False
    lotes.detener()                                         # dos veces no lanza
