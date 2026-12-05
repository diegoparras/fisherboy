"""Del worker a la API: lo que termina pasa al historial, y la corrida de un programado se anota.

El worker no tiene el volumen de datos. Cuando termina un trabajo con dueño, empuja su id a
una lista de Redis (`JobQueue.avisar_terminado`). Acá, del lado de la API, se vacía esa lista
y se escribe cada trabajo en el historial (`app/historial.py`). Si el trabajo es la corrida
de un programado, antes se anota en él (`Programados.anotar`): eso corre también con el
historial apagado.

Para no perder nada por el camino:
- el id se mira sin sacarlo y se quita recién cuando el trabajo quedó guardado; si la API se
  cae en el medio, a la vuelta lo encuentra de nuevo (guardar dos veces no duplica);
- mientras el almacén no abrió, o si Redis no contesta, la lista no se toca: espera (con
  tope, lo pone quien avisa);
- uno que falla tres veces seguidas (no se pudo escribir, o su sobre no se puede leer) se
  descarta con un aviso en el registro, para que no trabe a los que vienen atrás. Si lo que
  falla es el disco entero, se pierden los que toquen mientras dure.

`pasada()` se puede llamar cuando haga falta (la ruta del historial lo hace antes de listar);
`arrancar()` deja un hilo haciéndolo solo.
"""
from __future__ import annotations

import threading
import time
from collections.abc import Callable

from redis.exceptions import RedisError

from .logging import get_logger
from .models import JobStatus

log = get_logger("fisherboy.recolector")

_INTENTOS = 3
# Redis que no contesta no es culpa del trabajo: se corta la pasada y no cuenta como falla.
_DE_REDIS = (RedisError, OSError)


class Recolector:
    def __init__(self, cola: Callable[[], object], historial, programados=None, *,
                 cada_s: float = 2.0, purga_s: float = 3600.0, por_pasada: int = 200) -> None:
        self._cola = cola               # perezosa: Redis se resuelve recién al usarla
        self._historial = historial
        self._programados = programados
        self._cada_s = cada_s
        self._purga_s = purga_s
        self._por_pasada = por_pasada
        self._candado = threading.Lock()
        self._fallas: dict[str, int] = {}
        self._hilo: threading.Thread | None = None
        self._parar = threading.Event()

    # --- una pasada ------------------------------------------------------------------
    def pasada(self) -> int:
        """Guarda en el historial lo que el worker avisó y anota las corridas de los
        programados. Devuelve cuántos. Nunca lanza."""
        if not (self._historial.disponible() or self._anota()) or not self._candado.acquire(blocking=False):
            return 0
        hechos = 0
        try:
            cola = self._cola()
            for _ in range(self._por_pasada):
                job_id = cola.terminado_pendiente()
                if job_id is None:
                    break
                guardado = self._uno(cola, job_id)
                if guardado:
                    hechos += 1
                elif guardado is False:
                    self._fallas[job_id] = self._fallas.get(job_id, 0) + 1
                    if self._fallas[job_id] < _INTENTOS:
                        break                   # queda en la lista para la próxima pasada
                    log.warning("un trabajo terminado no se pudo guardar y se descarta",
                                extra={"job_id": job_id})
                # Guardado, sin sobre (ya venció), sin dueño o descartado: sale de la lista.
                self._fallas.pop(job_id, None)
                cola.terminado_listo(job_id)
        except Exception as e:  # noqa: BLE001 — Redis caído: se reintenta en la próxima
            log.warning("no se pudo recoger lo terminado (%s)", type(e).__name__)
        finally:
            self._candado.release()
        return hechos

    def _anota(self) -> bool:
        """¿Hay programados donde anotar corridas?"""
        return self._programados is not None and self._programados.disponible()

    def _uno(self, cola, job_id: str) -> bool | None:
        """True: quedó guardado. None: no había nada que guardar. False: falló."""
        try:
            sobre = cola.get(job_id)
            if (sobre is None or not sobre.meta.get("dueno")
                    or sobre.status not in (JobStatus.OK, JobStatus.ERROR)):
                return None
            hecho = None
            # Primero la corrida: si después falla el historial, se reintenta y anotar de
            # nuevo no cuenta doble.
            if self._anota() and isinstance(sobre.meta.get("programado"), dict):
                hecho = self._programados.anotar(sobre)
                if hecho is False:
                    return False
            if self._historial.disponible():
                archivos = {n: cola.artefacto(job_id, n)
                            for n in (sobre.meta.get("artifact_names") or [])}
                return bool(self._historial.guardar(sobre, archivos))
            return hecho
        except _DE_REDIS:
            raise
        except Exception as e:  # noqa: BLE001 — un sobre ilegible, por ejemplo: es una falla más
            log.warning("un trabajo terminado no se pudo leer o guardar (%s)", type(e).__name__,
                        extra={"job_id": job_id})
            return False

    # --- el hilo ---------------------------------------------------------------------
    def _bucle(self, parar: threading.Event) -> None:
        proxima_purga = time.monotonic()
        while not parar.wait(self._cada_s):
            self.pasada()
            if time.monotonic() >= proxima_purga:
                proxima_purga = time.monotonic() + self._purga_s
                try:
                    self._historial.purgar()
                except Exception as e:  # noqa: BLE001
                    log.warning("no se pudo purgar el historial (%s)", type(e).__name__)

    def andando(self) -> bool:
        return self._hilo is not None and self._hilo.is_alive()

    def arrancar(self) -> bool:
        """Deja el hilo recogiendo. False (y no arranca) si no hay para qué: el historial
        está apagado y no puede haber programados (falta `SECRET_KEY`).
        Sin almacén arranca igual: si el volumen aparece después, empieza a guardar solo."""
        if self.andando():
            return True
        if self._historial.apagado and not (self._programados is not None
                                            and self._programados.con_clave):
            return False
        self._parar = threading.Event()
        self._hilo = threading.Thread(target=self._bucle, args=(self._parar,),
                                      name="fisherboy-recolector", daemon=True)
        self._hilo.start()
        return True

    def detener(self) -> None:
        self._parar.set()
        if self._hilo is not None:
            self._hilo.join(timeout=5)
            self._hilo = None
