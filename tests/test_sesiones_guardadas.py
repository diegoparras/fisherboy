"""Sesiones de navegador que sobreviven a un reinicio: el original cifrado en el almacén,
la copia de trabajo en Redis (etapa 1c de la 2.0)."""
from __future__ import annotations

import pytest

from app import sesiones_guardadas as mod
from app.almacen import Almacen
from app.fetchers.session_store import BrowserSessionStore
from app.sesiones_guardadas import SesionesGuardadas

SECRETO = "una-secret-key-de-prueba-bien-larga"
DIA = 24 * 3600
ESTADO = {"cookies": [{"name": "SID", "value": "galleta-secreta-123", "domain": ".ejemplo.com"}]}
OTRO = {"cookies": [{"name": "SID", "value": "galleta-renovada-456", "domain": ".ejemplo.com"}]}


@pytest.fixture
def reloj(monkeypatch):
    """Un reloj que se puede adelantar."""
    ahora = {"t": 1_800_000_000}
    monkeypatch.setattr(mod.time, "time", lambda: ahora["t"])
    return ahora


def _armar(tmp_path, fake_redis, *, secreto=SECRETO, ttl=30 * DIA, almacen=True):
    return SesionesGuardadas(BrowserSessionStore(fake_redis, ttl_s=ttl),
                             Almacen(str(tmp_path)) if almacen else None, secreto, ttl)


def _filas(tmp_path):
    with Almacen(str(tmp_path)).conexion() as con:
        return [dict(f) for f in con.execute("SELECT * FROM sesiones")]


def _vaciar(fake_redis):
    """Como un reinicio de Redis sin persistencia."""
    fake_redis.flushall()


def _clave(fake_redis) -> bytes:
    """La clave de Redis donde está el estado (al lado va otra, `…:t`, con su fecha)."""
    (clave,) = [k for k in fake_redis.keys("fisherboy:bsession:*") if not k.endswith(b":t")]
    return clave


def _foto(fake_redis) -> dict:
    """Lo que Redis tiene ahora, como lo dejaría escrito un snapshot."""
    return {k: fake_redis.get(k) for k in fake_redis.keys("*")}


def _volver_a(fake_redis, foto: dict) -> None:
    """Redis se cae y arranca desde un snapshot atrasado."""
    fake_redis.flushall()
    for k, v in foto.items():
        fake_redis.set(k, v, ex=30 * DIA)


# --------------------------------------------------------------------------- guardar
def test_guardar_escribe_en_redis_y_en_el_archivo(tmp_path, fake_redis, reloj):
    s = _armar(tmp_path, fake_redis)
    assert s.persistentes() is True
    assert s.save("angel", "Mi Sitio", ESTADO) is True
    assert BrowserSessionStore(fake_redis).load("angel", "mi-sitio") == ESTADO
    (fila,) = _filas(tmp_path)
    assert fila["nombre"] == "mi-sitio" and fila["vence"] == reloj["t"] + 30 * DIA


def test_en_el_disco_no_queda_nada_legible(tmp_path, fake_redis):
    _armar(tmp_path, fake_redis).save("p:u-ana", "mi-sitio", ESTADO)
    crudo = b"".join(p.read_bytes() for p in tmp_path.iterdir())
    assert b"galleta-secreta-123" not in crudo
    assert b"u-ana" not in crudo and b"ejemplo.com" not in crudo


# --------------------------------------------------------------------------- reponer
def test_si_redis_la_perdio_se_repone_desde_el_archivo(tmp_path, fake_redis):
    s = _armar(tmp_path, fake_redis)
    s.save("angel", "mi-sitio", ESTADO)
    _vaciar(fake_redis)
    assert s.load("angel", "mi-sitio") == ESTADO
    # …y queda de nuevo en Redis, que es donde la busca el worker.
    assert BrowserSessionStore(fake_redis).load("angel", "mi-sitio") == ESTADO


def test_al_reponer_dura_lo_que_le_quedaba(tmp_path, fake_redis, reloj):
    s = _armar(tmp_path, fake_redis)
    s.save("angel", "mi-sitio", ESTADO)
    _vaciar(fake_redis)
    reloj["t"] += 20 * DIA
    s.conciliar("angel", "mi-sitio")
    assert 10 * DIA - 60 <= fake_redis.ttl(_clave(fake_redis)) <= 10 * DIA


def test_una_sesion_vencida_no_se_repone_y_se_borra(tmp_path, fake_redis, reloj):
    s = _armar(tmp_path, fake_redis)
    s.save("angel", "mi-sitio", ESTADO)
    _vaciar(fake_redis)
    reloj["t"] += 31 * DIA
    assert s.load("angel", "mi-sitio") is None
    assert _filas(tmp_path) == []


def test_purgar_borra_las_vencidas(tmp_path, fake_redis, reloj):
    s = _armar(tmp_path, fake_redis)
    s.save("angel", "vieja", ESTADO)
    reloj["t"] += 20 * DIA
    s.save("angel", "nueva", ESTADO)
    reloj["t"] += 15 * DIA
    assert s.purgar() == 1
    assert [f["nombre"] for f in _filas(tmp_path)] == ["nueva"]


def test_al_guardar_una_se_van_las_vencidas_de_cualquiera(tmp_path, fake_redis, reloj):
    """Una sesión vencida que nadie vuelve a pedir no queda para siempre en el archivo."""
    s = _armar(tmp_path, fake_redis)
    s.save("angel", "vieja", ESTADO)
    reloj["t"] += 31 * DIA
    s.save("p:u-ana", "nueva", ESTADO)
    assert [f["nombre"] for f in _filas(tmp_path)] == ["nueva"]


# --------------------------------------------------------------------------- lo que guarda el worker
def test_lo_que_el_worker_dejo_en_redis_pasa_al_archivo(tmp_path, fake_redis, reloj):
    """El worker sólo escribe en Redis. Si ahí hay una copia, es la más nueva."""
    s = _armar(tmp_path, fake_redis)
    s.save("angel", "mi-sitio", ESTADO)
    reloj["t"] += 5 * DIA
    BrowserSessionStore(fake_redis, ttl_s=30 * DIA).save("angel", "mi-sitio", OTRO)   # el worker
    s.conciliar("angel", "mi-sitio")
    _vaciar(fake_redis)
    assert s.load("angel", "mi-sitio") == OTRO
    assert _filas(tmp_path)[0]["vence"] == reloj["t"] + 30 * DIA      # usarla la renueva


def test_una_sesion_que_solo_estaba_en_redis_entra_al_archivo(tmp_path, fake_redis):
    BrowserSessionStore(fake_redis).save("angel", "de-antes", ESTADO)
    s = _armar(tmp_path, fake_redis)
    assert s.load("angel", "de-antes") == ESTADO
    assert [f["nombre"] for f in _filas(tmp_path)] == ["de-antes"]


def test_conciliar_sin_cambios_no_reescribe(tmp_path, fake_redis, reloj):
    s = _armar(tmp_path, fake_redis)
    s.save("angel", "mi-sitio", ESTADO)
    (antes,) = _filas(tmp_path)
    reloj["t"] += 60
    s.conciliar("angel", "mi-sitio")
    assert _filas(tmp_path) == [antes]


def test_una_sesion_de_plazo_corto_tambien_se_renueva_al_usarla(tmp_path, fake_redis, reloj):
    s = _armar(tmp_path, fake_redis, ttl=3600)
    s.save("angel", "mi-sitio", ESTADO)
    reloj["t"] += 20 * 60
    s.conciliar("angel", "mi-sitio")                # se usó a los 20 minutos
    assert _filas(tmp_path)[0]["vence"] == reloj["t"] + 3600


# --------------------------------------------------------------------------- cuál copia manda
def test_si_redis_vuelve_con_una_copia_mas_vieja_manda_el_archivo(tmp_path, fake_redis, reloj):
    """Redis con persistencia a medias (snapshots): se cae después de un login nuevo y vuelve
    con el estado anterior. Lo nuevo está en el archivo y no se pisa."""
    s = _armar(tmp_path, fake_redis)
    s.save("angel", "mi-sitio", ESTADO)
    foto = _foto(fake_redis)
    reloj["t"] += DIA
    s.save("angel", "mi-sitio", OTRO)               # el login nuevo, en pantalla
    _volver_a(fake_redis, foto)
    reloj["t"] += 60
    s.conciliar("angel", "mi-sitio")
    assert BrowserSessionStore(fake_redis).load("angel", "mi-sitio") == OTRO    # para el worker
    _vaciar(fake_redis)
    assert s.load("angel", "mi-sitio") == OTRO


def test_una_copia_en_redis_sin_fecha_sigue_mandando(tmp_path, fake_redis, reloj):
    """Quien escribe sin fecha (un worker de una versión anterior) es el más nuevo, como
    siempre: la fecha vieja que quedó al lado no cuenta porque no es de ese estado."""
    import json
    s = _armar(tmp_path, fake_redis)
    s.save("angel", "mi-sitio", ESTADO)
    clave = _clave(fake_redis)
    fecha_vieja = fake_redis.get(clave + b":t")     # la de ESTADO, de ayer
    reloj["t"] += DIA
    s.save("angel", "mi-sitio", ESTADO)             # el archivo queda con fecha de hoy
    fake_redis.set(clave, json.dumps(OTRO), ex=30 * DIA)        # el worker anterior: sin fecha
    fake_redis.set(clave + b":t", fecha_vieja, ex=30 * DIA)     # y al lado, una que no es suya
    s.conciliar("angel", "mi-sitio")
    _vaciar(fake_redis)
    assert s.load("angel", "mi-sitio") == OTRO


class _RedisQueTropieza:
    """Un Redis de verdad al que le falla la próxima lectura (un timeout suelto)."""

    def __init__(self, real):
        self._real, self.fallar = real, 0

    def __getattr__(self, nombre):
        real = getattr(self._real, nombre)
        if nombre in ("get", "mget") and self.fallar:
            def _falla(*a, **k):
                self.fallar -= 1
                raise TimeoutError("redis no contestó a tiempo")
            return _falla
        return real


def test_un_tropiezo_de_redis_al_leer_no_pisa_la_copia_nueva(tmp_path, fake_redis, reloj):
    """Que una lectura falle no quiere decir que Redis perdió la sesión: reponer la del
    archivo encima borraría lo que el worker acababa de renovar."""
    tropieza = _RedisQueTropieza(fake_redis)
    s = SesionesGuardadas(BrowserSessionStore(tropieza, ttl_s=30 * DIA), Almacen(str(tmp_path)),
                          SECRETO, 30 * DIA)
    s.save("angel", "mi-sitio", ESTADO)
    reloj["t"] += DIA
    BrowserSessionStore(fake_redis, ttl_s=30 * DIA).save("angel", "mi-sitio", OTRO)   # el worker
    tropieza.fallar = 1
    s.conciliar("angel", "mi-sitio")
    assert BrowserSessionStore(fake_redis).load("angel", "mi-sitio") == OTRO
    s.conciliar("angel", "mi-sitio")                # y a la siguiente pasa al archivo
    _vaciar(fake_redis)
    assert s.load("angel", "mi-sitio") == OTRO


# --------------------------------------------------------------------------- de quién es
def test_cada_dueno_tiene_las_suyas(tmp_path, fake_redis):
    s = _armar(tmp_path, fake_redis)
    s.save("p:u-ana", "mi-sitio", ESTADO)
    _vaciar(fake_redis)
    assert s.load("p:u-beto", "mi-sitio") is None
    assert s.load("angel", "mi-sitio") is None
    assert s.load("p:u-ana", "mi-sitio") == ESTADO


def test_una_fila_copiada_a_otro_dueno_no_abre(tmp_path, fake_redis):
    """Quien pudiera escribir el archivo no puede regalarse la sesión de otro: lo cifrado
    lleva adentro de quién es y cómo se llama."""
    s = _armar(tmp_path, fake_redis)
    s.save("p:u-ana", "mi-sitio", ESTADO)
    s.save("p:u-beto", "otra", OTRO)
    _vaciar(fake_redis)
    with Almacen(str(tmp_path)).conexion() as con:
        de_ana = con.execute("SELECT cifrada FROM sesiones WHERE nombre='mi-sitio'").fetchone()[0]
        con.execute("UPDATE sesiones SET cifrada = ? WHERE nombre = 'otra'", (de_ana,))
    assert s.load("p:u-beto", "otra") is None


def test_con_otra_secret_key_es_como_si_no_estuviera(tmp_path, fake_redis):
    _armar(tmp_path, fake_redis).save("angel", "mi-sitio", ESTADO)
    _vaciar(fake_redis)
    otra = _armar(tmp_path, fake_redis, secreto="otra-secret-key-distinta")
    assert otra.load("angel", "mi-sitio") is None
    assert otra.save("angel", "mi-sitio", OTRO) is True          # y se puede pisar
    _vaciar(fake_redis)
    assert otra.load("angel", "mi-sitio") == OTRO


# --------------------------------------------------------------------------- cuando algo falta
class _RedisCaido:
    def get(self, *a, **k):
        raise ConnectionError("redis caído")

    set = delete = get


def test_con_redis_caido_la_api_la_saca_del_archivo(tmp_path, fake_redis):
    _armar(tmp_path, fake_redis).save("angel", "mi-sitio", ESTADO)
    s = SesionesGuardadas(BrowserSessionStore(_RedisCaido()), Almacen(str(tmp_path)),
                          SECRETO, 30 * DIA)
    assert s.load("angel", "mi-sitio") == ESTADO


@pytest.mark.parametrize("caso", ["sin_almacen", "sin_secreto", "carpeta_imposible"])
def test_sin_donde_guardar_funciona_como_antes(tmp_path, fake_redis, caso):
    if caso == "sin_almacen":
        s = _armar(tmp_path, fake_redis, almacen=False)
    elif caso == "sin_secreto":
        s = _armar(tmp_path, fake_redis, secreto="")
    else:
        ocupado = tmp_path / "archivo"
        ocupado.write_text("x")
        s = _armar(ocupado / "adentro", fake_redis)
    assert s.persistentes() is False
    assert s.save("angel", "mi-sitio", ESTADO) is True
    assert s.load("angel", "mi-sitio") == ESTADO
    s.conciliar("angel", "mi-sitio")
    assert s.purgar() == 0
    _vaciar(fake_redis)
    assert s.load("angel", "mi-sitio") is None            # sólo estaba en Redis


def test_borrar_la_saca_de_los_dos_lados(tmp_path, fake_redis):
    s = _armar(tmp_path, fake_redis)
    s.save("angel", "mi-sitio", ESTADO)
    assert s.delete("angel", "mi-sitio") is True
    assert s.load("angel", "mi-sitio") is None and _filas(tmp_path) == []


def test_un_estado_desmedido_no_se_guarda_en_ningun_lado(tmp_path, fake_redis):
    s = _armar(tmp_path, fake_redis)
    assert s.save("angel", "enorme", {"basura": "z" * 600_000}) is False
    assert _filas(tmp_path) == []


def test_sin_nombre_no_hay_nada_que_hacer(tmp_path, fake_redis):
    s = _armar(tmp_path, fake_redis)
    assert s.save("angel", "", ESTADO) is False
    assert s.load("angel", "") is None
    s.conciliar("angel", "")
    assert _filas(tmp_path) == []
