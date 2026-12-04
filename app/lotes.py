"""Lotes: muchas direcciones con las mismas opciones, como un grupo de trabajos comunes.

El worker no sabe que existen. La API arma un sobre por dirección y los guarda en Redis sin
encolarlos; los ids quedan en una lista «en espera». `alimentar()` los va pasando a la cola
de a tandas: nunca hay más de `tanda` trabajos de un mismo lote encolados o corriendo, así
un lote de quinientas no deja esperando a quien pide una sola página.

Todo el estado vive en Redis y vence con los trabajos (24 horas): si la API se reinicia, el
lote sigue donde estaba. Lo que termina llega al historial por el camino de siempre.

Claves (`<id>` es el del lote):
- `fisherboy:lote:<id>`           el registro: de quién es, opciones y la lista de trabajos
- `fisherboy:lote:<id>:espera`    ids que todavía no entraron a la cola
- `fisherboy:lote:<id>:vuelo`     ids que entraron y no terminaron
- `fisherboy:lote:<id>:filas`     cómo terminó cada uno (estado, tier, tamaño, error)
- `fisherboy:lote:<id>:fuera`     desde cuándo salió de la cola cada uno que no terminó
- `fisherboy:lotes:activos`       lotes con algo pendiente
- `fisherboy:lotes:de:<dueño>`    los lotes de un dueño, por fecha

El registro no lleva los secretos del pedido (viven en cada sobre, como siempre) y el dueño
va resumido.

Si el worker se cae con un trabajo en la mano, ese trabajo no termina nunca. Para que no le
ocupe un lugar de la tanda al lote hasta que venza, al que salió de la cola hace más de
`corte_s` y sigue sin terminar se lo da por perdido (`sin_respuesta`) y entra el siguiente.
Si al final termina, la fila se corrige sola.
"""
from __future__ import annotations

import json
import re
import threading
import time
import uuid
from collections.abc import Callable

from pydantic import HttpUrl, TypeAdapter, ValidationError
from redis.exceptions import ConnectionError as RedisCaido
from redis.exceptions import TimeoutError as RedisLento

from .almacen import resumen_dueno
from .logging import get_logger
from .models import JobStatus, Sobre
from .queue import _QUEUE_KEY, _SOBRE_TTL_S

log = get_logger("fisherboy.lotes")

_PREFIJO = "fisherboy:lote:"
_ACTIVOS = "fisherboy:lotes:activos"
_DE = "fisherboy:lotes:de:"
_ID_RE = re.compile(r"^[0-9a-f]{32}$")
_URL = TypeAdapter(HttpUrl)
_URL_MAX = 2048                 # una línea más larga que esto no es una dirección
_FINAL = (JobStatus.OK, JobStatus.ERROR)
_ESQUEMA = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")
_CON_PUERTO = re.compile(r"^[^/:@\s]+:\d{1,5}(?:[/?#]|$)")     # «sitio.com:8080/x», sin esquema
_DESCARTADAS_MAX = 100          # las que se guardan con el lote (se cuentan todas)
_SIN_RESPUESTA = "sin_respuesta"


def _ahora() -> int:
    return int(time.time())


def _txt(valor) -> str:
    return valor.decode("utf-8") if isinstance(valor, bytes | bytearray) else str(valor)


# --------------------------------------------------------------------------- limpiar la lista
def _direccion(cruda: str) -> str | None:
    """La dirección como se va a pedir, o None si no es una dirección web."""
    if len(cruda) > _URL_MAX or any(c.isspace() for c in cruda):
        return None
    # «sitio.com:8080» empieza como un esquema, pero lo que sigue a los dos puntos es un puerto.
    tiene_esquema = _ESQUEMA.match(cruda) and not _CON_PUERTO.match(cruda)
    con_esquema = cruda if tiene_esquema else "https://" + cruda
    try:
        url = _URL.validate_python(con_esquema)
    except ValidationError:
        return None
    host = url.host or ""
    # Una palabra suelta («url», el encabezado de una planilla) no es un sitio.
    if "." not in host and ":" not in host and host != "localhost":
        return None
    return str(url)


def limpiar_direcciones(crudas: list) -> tuple[list[str], list[dict]]:
    """Las direcciones que quedan (sin espacios, sin vacías, sin repetidas, con esquema) y
    las descartadas, cada una con su motivo: `invalida` o `repetida`."""
    quedan: list[str] = []
    vistas: set[str] = set()
    descartadas: list[dict] = []
    for cruda in crudas or []:
        texto = cruda.strip() if isinstance(cruda, str) else str(cruda)
        if isinstance(cruda, str) and not texto:
            continue
        url = _direccion(texto) if isinstance(cruda, str) else None
        if url is None:
            descartadas.append({"url": texto[:300], "motivo": "invalida"})
        elif url in vistas:
            descartadas.append({"url": texto[:300], "motivo": "repetida"})
        else:
            vistas.add(url)
            quedan.append(url)
    return quedan, descartadas


def _peso(sobre: Sobre) -> int:
    """Cuánto ocupa el contenido que trajo (lo que se ve en la columna «tamaño»)."""
    n = len((sobre.content_md or "").encode("utf-8"))
    if sobre.content_json is not None:
        n += len(json.dumps(sobre.content_json, ensure_ascii=False).encode("utf-8"))
    return n


def _fila_de(sobre: Sobre | None) -> dict | None:
    """Cómo terminó. None si todavía no terminó."""
    if sobre is None:
        return {"estado": "error", "tier": None, "bytes": 0, "error": "vencido", "registros": 0}
    if sobre.status not in _FINAL:
        return None
    registros = sobre.meta.get("records")
    return {"estado": sobre.status.value,
            "tier": None if sobre.tier_usado is None else int(sobre.tier_usado),
            "bytes": _peso(sobre), "error": sobre.error,
            "registros": len(registros) if isinstance(registros, list) else 0}


class Lotes:
    def __init__(self, cola: Callable[[], object], *, tanda: int = 3, cada_s: float = 2.0,
                 ttl_s: int = _SOBRE_TTL_S, corte_s: int = 1800) -> None:
        self._cola = cola               # perezosa: Redis se resuelve recién al usarla
        self._tanda = max(1, int(tanda))
        self._corte = max(0, int(corte_s))      # 0: no se da a nadie por perdido
        self._cada_s = cada_s
        self._ttl = ttl_s
        self._candado = threading.Lock()
        self._hilo: threading.Thread | None = None
        self._parar = threading.Event()

    # --- claves ----------------------------------------------------------------------
    @staticmethod
    def _k(lote_id: str, parte: str = "") -> str:
        return f"{_PREFIJO}{lote_id}{':' + parte if parte else ''}"

    def _registro(self, r, lote_id: str) -> dict | None:
        if not _ID_RE.match(lote_id or ""):
            return None
        crudo = r.get(self._k(lote_id))
        if crudo is None:
            return None
        try:
            return json.loads(_txt(crudo))
        except ValueError:
            return None

    def _suyo(self, r, dueno: str | None, lote_id: str) -> dict | None:
        """El registro, sólo si es de este dueño."""
        if not dueno:
            return None
        registro = self._registro(r, lote_id)
        if registro is None or registro.get("dueno") != resumen_dueno(dueno):
            return None
        return registro

    def _renovar(self, r, registro: dict) -> None:
        """Mientras el lote avanza, lo suyo no vence."""
        p = r.pipeline()
        for parte in ("", "espera", "vuelo", "filas", "fuera"):
            p.expire(self._k(registro["id"], parte), self._ttl)
        p.expire(f"{_DE}{registro['dueno']}", self._ttl)
        p.execute()

    # --- crear -----------------------------------------------------------------------
    def crear(self, dueno: str, rol: str, opciones: dict, sobres: list[Sobre],
              descartadas: list[dict]) -> dict:
        """Guarda el lote y sus sobres (todavía fuera de la cola) y lanza la primera tanda."""
        cola = self._cola()
        r = cola._r
        lote_id = uuid.uuid4().hex
        registro = {"id": lote_id, "dueno": resumen_dueno(dueno), "rol": rol,
                    "creado_en": _ahora(), "opciones": opciones, "total": len(sobres),
                    "trabajos": [{"job_id": s.job_id, "url": str(s.source_url)} for s in sobres],
                    "descartadas": descartadas[:_DESCARTADAS_MAX],
                    "descartadas_n": len(descartadas)}
        for sobre in sobres:
            sobre.meta["lote"] = lote_id
            cola.save(sobre)
        p = r.pipeline()
        p.set(self._k(lote_id), json.dumps(registro, ensure_ascii=False), ex=self._ttl)
        if sobres:
            # LPUSH de a uno: el primero queda al fondo, que es de donde saca RPOPLPUSH.
            p.lpush(self._k(lote_id, "espera"), *[s.job_id for s in sobres])
            p.expire(self._k(lote_id, "espera"), self._ttl)
            p.sadd(_ACTIVOS, lote_id)
        p.zadd(f"{_DE}{registro['dueno']}", {lote_id: registro["creado_en"]})
        p.expire(f"{_DE}{registro['dueno']}", self._ttl)
        p.execute()
        with self._candado:                     # que no se cruce con una pasada del hilo
            self._alimentar_uno(cola, lote_id)
        return {"id": lote_id, "total": len(sobres), "descartadas": descartadas}

    # --- las tandas ------------------------------------------------------------------
    def _perdido(self, r, fuera: str, job_id: str, en_cola: set[str]) -> bool:
        """¿Salió de la cola hace más que el corte y sigue sin terminar? Mientras espera en
        la cola el reloj no corre: sólo cuenta el tiempo desde que el worker lo sacó."""
        if job_id in en_cola:
            return False
        ahora = _ahora()
        r.hsetnx(fuera, job_id, ahora)
        desde = r.hget(fuera, job_id)
        return desde is not None and ahora - int(_txt(desde)) > self._corte

    def _alimentar_uno(self, cola, lote_id: str) -> int:
        """Anota los que terminaron y completa la tanda. → cuántos pasó a la cola."""
        r = cola._r
        registro = self._registro(r, lote_id)
        if registro is None:                    # venció o lo borraron: no hay nada que mover
            r.srem(_ACTIVOS, lote_id)
            r.delete(*(self._k(lote_id, p) for p in ("espera", "vuelo", "filas", "fuera")))
            return 0
        vuelo, espera, filas, fuera = (self._k(lote_id, p)
                                       for p in ("vuelo", "espera", "filas", "fuera"))
        en_cola: set[str] | None = None
        for crudo in r.smembers(vuelo):
            job_id = _txt(crudo)
            fila = _fila_de(cola.get(job_id))
            if fila is None and self._corte:
                if en_cola is None:
                    en_cola = {_txt(x) for x in r.lrange(_QUEUE_KEY, 0, -1)}
                if self._perdido(r, fuera, job_id, en_cola):
                    fila = {"estado": "error", "tier": None, "bytes": 0, "error": _SIN_RESPUESTA,
                            "registros": 0}
            if fila is not None:
                r.hset(filas, job_id, json.dumps(fila, ensure_ascii=False))
                r.srem(vuelo, job_id)
                r.hdel(fuera, job_id)
        pasados = 0
        while r.scard(vuelo) < self._tanda:
            # Una sola operación: aunque dos réplicas alimenten a la vez, sale una vez.
            job_id = r.rpoplpush(espera, _QUEUE_KEY)
            if job_id is None:
                break
            r.sadd(vuelo, _txt(job_id))
            pasados += 1
        if r.llen(espera) == 0 and r.scard(vuelo) == 0:
            r.srem(_ACTIVOS, lote_id)
        self._renovar(r, registro)
        return pasados

    def alimentar(self) -> int:
        """Una pasada por todos los lotes con algo pendiente. → cuántos trabajos encoló.
        Nunca lanza: si Redis no contesta, se reintenta en la próxima."""
        if not self._candado.acquire(blocking=False):
            return 0
        pasados = 0
        try:
            cola = self._cola()
            for lote_id in cola._r.smembers(_ACTIVOS):
                try:
                    pasados += self._alimentar_uno(cola, _txt(lote_id))
                except (RedisCaido, RedisLento, OSError):
                    raise                       # sin Redis no tiene sentido seguir con los demás
                except Exception as e:  # noqa: BLE001 — un lote roto no frena a los otros
                    log.warning("no se pudo alimentar un lote (%s)", type(e).__name__)
        except Exception as e:  # noqa: BLE001
            log.warning("no se pudieron alimentar los lotes (%s)", type(e).__name__)
        finally:
            self._candado.release()
        return pasados

    # --- leer ------------------------------------------------------------------------
    def _resumen(self, r, registro: dict, filas: dict[str, dict]) -> dict:
        errores = sum(1 for f in filas.values() if f.get("estado") == "error")
        activo = bool(r.sismember(_ACTIVOS, registro["id"]))
        return {"id": registro["id"], "creado_en": registro["creado_en"],
                "total": registro["total"], "hechos": len(filas), "errores": errores,
                "estado": "corriendo" if activo or len(filas) < registro["total"] else "terminado",
                "opciones": registro.get("opciones") or {},
                # Cuántos registros trajeron entre todos (si hay, se pueden bajar en un CSV).
                "registros": sum(int(f.get("registros") or 0) for f in filas.values()),
                "descartadas": int(registro.get("descartadas_n",
                                                len(registro.get("descartadas") or [])))}

    def _filas(self, cola, lote_id: str) -> dict[str, dict]:
        r, clave = cola._r, self._k(lote_id, "filas")
        out = {}
        for crudo_id, crudo in r.hgetall(clave).items():
            try:
                fila = json.loads(_txt(crudo))
            except ValueError:
                continue
            job_id = _txt(crudo_id)
            if fila.get("error") == _SIN_RESPUESTA:
                # Se lo dio por perdido; si al final terminó (tardó más que el corte), vale eso.
                sobre = cola.get(job_id)
                if sobre is not None and sobre.status in _FINAL:
                    fila = _fila_de(sobre)
                    r.hset(clave, job_id, json.dumps(fila, ensure_ascii=False))
            out[job_id] = fila
        return out

    def listar(self, dueno: str | None) -> list[dict]:
        """Los lotes del dueño, lo más nuevo primero, sin las filas."""
        if not dueno:
            return []
        cola = self._cola()
        r = cola._r
        indice = f"{_DE}{resumen_dueno(dueno)}"
        out = []
        for crudo in r.zrevrange(indice, 0, -1):
            lote_id = _txt(crudo)
            registro = self._registro(r, lote_id)
            if registro is None:                # venció: sale del índice
                r.zrem(indice, lote_id)
                continue
            out.append(self._resumen(r, registro, self._filas(cola, lote_id)))
        return out

    def leer(self, dueno: str | None, lote_id: str) -> dict | None:
        """El lote con sus filas, en el orden pedido. None si no es suyo o no está."""
        cola = self._cola()
        r = cola._r
        registro = self._suyo(r, dueno, lote_id)
        if registro is None:
            return None
        filas = self._filas(cola, lote_id)
        vuelo = {_txt(x) for x in r.smembers(self._k(lote_id, "vuelo"))}
        espera = {_txt(x) for x in r.lrange(self._k(lote_id, "espera"), 0, -1)}
        salida = []
        for t in registro["trabajos"]:
            job_id = t["job_id"]
            fila = filas.get(job_id)
            if fila is None and job_id not in vuelo and job_id not in espera:
                # Entró a la cola y no quedó anotado (la API se cayó justo ahí): se mira el
                # trabajo mismo, y si ya terminó queda anotado.
                fila = _fila_de(cola.get(job_id))
                if fila is not None:
                    r.hset(self._k(lote_id, "filas"), job_id, json.dumps(fila, ensure_ascii=False))
                    r.expire(self._k(lote_id, "filas"), self._ttl)
                    filas[job_id] = fila
            if fila is None:
                fila = {"estado": "espera" if job_id in espera else "corriendo",
                        "tier": None, "bytes": 0, "error": None, "registros": 0}
            salida.append({"job_id": job_id, "url": t["url"], **fila})
        resumen = self._resumen(r, registro, filas)
        # Las descartadas, hasta un tope; `descartadas_total` dice cuántas fueron.
        return {**resumen, "filas": salida, "descartadas": registro.get("descartadas") or [],
                "descartadas_total": resumen["descartadas"]}

    # --- borrar ----------------------------------------------------------------------
    def borrar(self, dueno: str | None, lote_id: str) -> bool:
        """Cancela lo que no empezó y borra el lote. Lo que ya corre termina y queda como un
        trabajo suelto (pedible por su id, y en el historial)."""
        cola = self._cola()
        r = cola._r
        with self._candado:                     # que no se cruce con una pasada del hilo
            registro = self._suyo(r, dueno, lote_id)
            if registro is None:
                return False
            espera, vuelo = self._k(lote_id, "espera"), self._k(lote_id, "vuelo")
            sin_empezar = [_txt(x) for x in r.lrange(espera, 0, -1)]
            r.delete(espera)                    # primero: que no entre ninguno más
            r.srem(_ACTIVOS, lote_id)
            for crudo in r.smembers(vuelo):
                job_id = _txt(crudo)
                if r.lrem(_QUEUE_KEY, 0, job_id):   # seguía en la cola: no llegó a empezar
                    sin_empezar.append(job_id)
            if sin_empezar:
                r.delete(*(cola._key(j) for j in sin_empezar))
            r.delete(self._k(lote_id), vuelo, self._k(lote_id, "filas"), self._k(lote_id, "fuera"))
            r.zrem(f"{_DE}{registro['dueno']}", lote_id)
            return True

    # --- el hilo ---------------------------------------------------------------------
    def _bucle(self, parar: threading.Event) -> None:
        while not parar.wait(self._cada_s):
            self.alimentar()

    def andando(self) -> bool:
        return self._hilo is not None and self._hilo.is_alive()

    def arrancar(self) -> bool:
        if self.andando():
            return True
        self._parar = threading.Event()
        self._hilo = threading.Thread(target=self._bucle, args=(self._parar,),
                                      name="fisherboy-lotes", daemon=True)
        self._hilo.start()
        return True

    def detener(self) -> None:
        self._parar.set()
        if self._hilo is not None:
            self._hilo.join(timeout=5)
            self._hilo = None
