"""Cola sobre Redis + store del sobre. Ver FISHERBOY-build §1.

v1 usa una cola liviana propia (LPUSH/BRPOP) y guarda cada sobre como JSON con TTL.
Es deliberadamente simple: en v3 Crawlee toma la cola persistente y las sesiones.
El cliente Redis se inyecta, así los tests corren con fakeredis sin un Redis real.
"""
from __future__ import annotations

import time

from .models import JobStatus, Sobre

_QUEUE_KEY = "fisherboy:queue"
# Lo que un worker sacó de la cola y todavía no terminó. Sacar de la cola y anotar acá es una
# sola operación de Redis: un trabajo está siempre en una de las dos listas, y si el worker se
# muere con uno en la mano (un deploy, falta de memoria), queda a la vista para retomarlo.
_EN_CURSO_KEY = "fisherboy:en_curso"
# El latido: mientras un worker procesa un trabajo, renueva esta clave. Si vence, se murió.
_LATIDO_PREFIX = "fisherboy:latido:"
LATIDO_TTL_S = 90
_CANCELAR_PREFIX = "fisherboy:cancelar:"
_RECUPERANDO_KEY = "fisherboy:recuperando"
# Cuántas veces se intenta un trabajo. Si tira abajo al worker dos veces, el problema es él.
INTENTOS_MAX = 2
CANCELADO = "Cancelado."
_SOBRE_PREFIX = "fisherboy:sobre:"
# TTL del sobre en Redis. Cubre cola + proceso + ventana de consulta del resultado.
_SOBRE_TTL_S = 24 * 60 * 60
# Los trabajos terminados que la API todavía no pasó al historial (ver app/recolector.py).
# Con tope: sin volumen de datos nadie la vacía, y no puede crecer para siempre.
_TERMINADOS_KEY = "fisherboy:terminados"
TERMINADOS_MAX = 5000
_ARTEFACTO_PREFIX = "fisherboy:artifact:"
# El HTML que mandó la extensión de Chrome: no viaja en el sobre (pesa y es crudo). El worker
# lo saca una sola vez; si nadie lo saca, vence con el sobre.
_PROVISTO_PREFIX = "fisherboy:provisto:"
# Las notas de cada persona que un sitio le frenó al servidor y que esperan a que las abra en su
# Chrome, desde la extensión. Con tope: si nadie las mira, se caen las más viejas.
_FRENADAS_PREFIX = "fisherboy:frenadas:"
FRENADAS_MAX = 20


def _txt(v) -> str:
    return v.decode("utf-8") if isinstance(v, bytes) else str(v)


class JobQueue:
    def __init__(self, redis_client, *, sobre_ttl_s: int = _SOBRE_TTL_S) -> None:
        self._r = redis_client
        self._ttl = sobre_ttl_s

    def _key(self, job_id: str) -> str:
        return f"{_SOBRE_PREFIX}{job_id}"

    def save(self, sobre: Sobre) -> None:
        self._r.set(self._key(sobre.job_id), sobre.model_dump_json(), ex=self._ttl)

    def get(self, job_id: str) -> Sobre | None:
        raw = self._r.get(self._key(job_id))
        if raw is None:
            return None
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8")
        return Sobre.model_validate_json(raw)

    def enqueue(self, sobre: Sobre) -> None:
        """Persiste el sobre y empuja su id a la cola, en ese orden: el worker
        nunca debe sacar un id cuyo sobre todavía no esté guardado."""
        self.save(sobre)
        self._r.lpush(_QUEUE_KEY, sobre.job_id)

    def pop(self, timeout_s: int = 5) -> str | None:
        """Bloquea hasta sacar un job_id o agotar el timeout. None si no hubo. El id queda en
        la lista de los que están en curso hasta que se llame a `listo`.

        Cuando la cola está vacía, la lectura bloqueante puede cortar el socket
        por timeout (Redis/red que cierra la conexión idle, típico en PaaS). Eso NO es
        un error: se trata como 'cola vacía' y el worker reintenta. Las fallas reales de
        conexión sí se propagan (el worker las loguea y reintenta)."""
        try:
            item = self._r.brpoplpush(_QUEUE_KEY, _EN_CURSO_KEY, timeout=timeout_s)
        except Exception as exc:  # noqa: BLE001
            from redis.exceptions import TimeoutError as RedisTimeout
            if isinstance(exc, RedisTimeout):
                return None
            raise
        if item is None:
            return None
        return _txt(item)

    def depth(self) -> int:
        return int(self._r.llen(_QUEUE_KEY))

    # --- lo que está corriendo --------------------------------------------------------
    def latir(self, job_id: str) -> None:
        """El worker sigue vivo con este trabajo en la mano."""
        self._r.set(f"{_LATIDO_PREFIX}{job_id}", 1, ex=LATIDO_TTL_S)

    def listo(self, job_id: str) -> None:
        """Este trabajo terminó (su sobre ya está guardado): sale de los que están en curso."""
        p = self._r.pipeline()
        p.lrem(_EN_CURSO_KEY, 0, job_id)
        p.delete(f"{_LATIDO_PREFIX}{job_id}", f"{_CANCELAR_PREFIX}{job_id}")
        p.execute()

    def en_curso(self) -> list[str]:
        return [_txt(x) for x in self._r.lrange(_EN_CURSO_KEY, 0, -1)]

    def late(self, job_id: str) -> bool:
        return bool(self._r.exists(f"{_LATIDO_PREFIX}{job_id}"))

    def retomar(self, job_id: str) -> str | None:
        """Un trabajo que quedó en curso sin nadie que lo procese. Vuelve al frente de la cola,
        o se cierra con el motivo si repetirlo no corresponde. → "cola", "error" o None (ya
        había terminado, venció, o lo está atendiendo otro worker)."""
        # Un worker por vez: que dos réplicas no lo encolen las dos.
        if not self._r.set(f"{_RECUPERANDO_KEY}:{job_id}", 1, nx=True, ex=30):
            return None
        sobre = self.get(job_id)
        if sobre is None or sobre.status in (JobStatus.OK, JobStatus.ERROR):
            self.listo(job_id)
            return None
        intentos = int(sobre.meta.get("intentos") or 1)
        motivo = None
        if self.cancelado(job_id):
            motivo = CANCELADO
        elif intentos >= INTENTOS_MAX:
            motivo = (f"El servidor se cortó {intentos} veces mientras procesaba este trabajo, "
                      "así que no se vuelve a intentar. Si es una página muy pesada, probá con "
                      "menos páginas o con un tier más bajo.")
        elif sobre.meta.get("actions") or sobre.meta.get("login"):
            motivo = ("El servidor se cortó mientras procesaba este trabajo. Como tiene acciones "
                      "(clics, formularios), no se repite solo: fijate qué llegó a hacer y "
                      "volvé a lanzarlo.")
        elif sobre.meta.get("html_provisto"):
            motivo = ("El servidor se cortó mientras procesaba esta página. Mandala de nuevo "
                      "desde la extensión.")
        if motivo is not None:
            self.cerrar(sobre, motivo)
            return "error"
        sobre.status = JobStatus.PENDIENTE
        sobre.meta.pop("avisos", None)
        sobre.meta.update({"intentos": intentos + 1,
                           "progress": ["El servidor se cortó: el trabajo vuelve a empezar."]})
        self.save(sobre)
        p = self._r.pipeline()                      # las dos cosas o ninguna
        p.lrem(_EN_CURSO_KEY, 0, job_id)
        p.rpush(_QUEUE_KEY, job_id)                 # al frente: ya había esperado su turno
        p.execute()
        return "cola"

    def cerrar(self, sobre: Sobre, motivo: str) -> None:
        """Termina un trabajo sin resultado: queda con error y camino al historial."""
        sobre.status = JobStatus.ERROR
        sobre.error = motivo
        if motivo == CANCELADO:
            sobre.meta["cancelado"] = True
        self.save(sobre)
        if sobre.meta.get("dueno"):
            self.avisar_terminado(sobre.job_id)
        self.listo(sobre.job_id)

    # --- cancelar ---------------------------------------------------------------------
    def cancelar(self, sobre: Sobre) -> str:
        """→ "cancelado" (no llegó a empezar, o nadie lo estaba procesando), "cancelando" (el
        worker lo corta en el próximo paso) o "terminado" (ya no hay nada que cancelar)."""
        if sobre.status in (JobStatus.OK, JobStatus.ERROR):
            return "terminado"
        job_id = sobre.job_id
        # Primero la marca: si justo ahora un worker lo está sacando de la cola, la va a ver.
        self._r.set(f"{_CANCELAR_PREFIX}{job_id}", 1, ex=self._ttl)
        if self._r.lrem(_QUEUE_KEY, 0, job_id):
            self.cerrar(sobre, CANCELADO)
            return "cancelado"
        if job_id in self.en_curso() and not self.late(job_id):
            self.cerrar(sobre, CANCELADO)           # el worker que lo tenía se cayó
            return "cancelado"
        return "cancelando"

    def cancelado(self, job_id: str) -> bool:
        return bool(self._r.exists(f"{_CANCELAR_PREFIX}{job_id}"))

    # --- lo terminado, camino al historial ------------------------------------------
    def avisar_terminado(self, job_id: str) -> None:
        """El worker avisa que este trabajo terminó (el sobre ya está guardado)."""
        p = self._r.pipeline()
        p.lpush(_TERMINADOS_KEY, job_id)
        p.ltrim(_TERMINADOS_KEY, 0, TERMINADOS_MAX - 1)     # se caen los más viejos
        p.execute()

    def terminado_pendiente(self) -> str | None:
        """El aviso más viejo, SIN sacarlo: se quita con `terminado_listo` una vez guardado."""
        item = self._r.lindex(_TERMINADOS_KEY, -1)
        if item is None:
            return None
        return item.decode("utf-8") if isinstance(item, bytes) else item

    def terminado_listo(self, job_id: str) -> None:
        self._r.lrem(_TERMINADOS_KEY, -1, job_id)

    def olvidar(self, sobre: Sobre) -> None:
        """Quita de Redis un trabajo y sus capturas (lo pidió su dueño al borrarlo)."""
        self.quitar_frenada(sobre)
        self._r.delete(self._key(sobre.job_id),
                       *(f"{_ARTEFACTO_PREFIX}{sobre.job_id}:{n}"
                         for n in (sobre.meta.get("artifact_names") or [])))

    def guardar_provisto(self, job_id: str, html: bytes, original: bytes | None = None) -> None:
        """Guarda el HTML que mandó la extensión para este trabajo (antes de encolarlo): la
        página como se veía y, si la hay, como llegó del sitio."""
        self._r.set(f"{_PROVISTO_PREFIX}{job_id}", html, ex=self._ttl)
        if original:
            self._r.set(f"{_PROVISTO_PREFIX}{job_id}:original", original, ex=self._ttl)

    def provisto(self, job_id: str) -> bytes | None:
        """Saca el HTML que mandó la extensión: lo entrega una vez y lo borra. None si ya no
        está (venció, o ya se usó)."""
        return self._sacar(f"{_PROVISTO_PREFIX}{job_id}")

    def provisto_original(self, job_id: str) -> bytes | None:
        """Lo mismo, con la página como llegó del sitio."""
        return self._sacar(f"{_PROVISTO_PREFIX}{job_id}:original")

    def _sacar(self, clave: str) -> bytes | None:
        p = self._r.pipeline()
        p.get(clave)
        p.delete(clave)
        return p.execute()[0]

    # --- lo que un sitio le frenó al servidor: lo puede abrir la persona en su Chrome -----
    def _frenadas(self, sobre: Sobre) -> str:
        return f"{_FRENADAS_PREFIX}{sobre.meta.get('dueno')}"

    def anotar_frenada(self, sobre: Sobre) -> None:
        """Queda pendiente para la extensión de su dueño. Si la misma nota ya esperaba de un
        intento anterior, queda sólo éste."""
        for otra, _ in self.frenadas(sobre.meta["dueno"]):
            if otra.source_url == sobre.source_url and self.quitar_frenada(otra):
                otra.meta.pop("en_tu_chrome", None)
                self.save(otra)
        clave = self._frenadas(sobre)
        p = self._r.pipeline()
        p.zadd(clave, {sobre.job_id: time.time()})
        p.zremrangebyrank(clave, 0, -FRENADAS_MAX - 1)
        p.expire(clave, self._ttl)
        p.execute()

    def frenadas(self, dueno: str) -> list[tuple[Sobre, int]]:
        """Las pendientes de esa persona y desde cuándo, lo más nuevo primero. Saca de la lista
        las que ya no están (vencieron, o se volvieron a lanzar)."""
        vivas = []
        for crudo, cuando in self._r.zrevrange(f"{_FRENADAS_PREFIX}{dueno}", 0, -1, withscores=True):
            sobre = self.get(_txt(crudo))
            if sobre is None or not sobre.meta.get("en_tu_chrome"):
                self._r.zrem(f"{_FRENADAS_PREFIX}{dueno}", crudo)
            else:
                vivas.append((sobre, int(cuando)))
        return vivas

    def quitar_frenada(self, sobre: Sobre) -> bool:
        """False si ya no estaba: de dos que lleguen a la vez, sólo una sigue."""
        return bool(self._r.zrem(self._frenadas(sobre), sobre.job_id))

    def artefacto(self, job_id: str, nombre: str) -> bytes | None:
        """Una captura o PDF que dejaron las acciones de navegador (vive lo que el sobre)."""
        return self._r.get(f"{_ARTEFACTO_PREFIX}{job_id}:{nombre}")


def build_redis(redis_url: str):
    import redis  # import perezoso: los tests con fakeredis no necesitan redis-py real

    # socket_keepalive + health_check: evita que la red/PaaS tire la conexión idle y la
    # detecta si murió, en vez de colgar la lectura bloqueante del worker.
    return redis.Redis.from_url(
        redis_url, socket_keepalive=True, health_check_interval=30,
    )


def get_queue(settings) -> JobQueue:
    return JobQueue(build_redis(settings.redis_url))
