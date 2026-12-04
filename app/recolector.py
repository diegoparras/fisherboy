"""Del worker a la API: lo que termina pasa al historial.

El worker no tiene el volumen de datos. Cuando termina un trabajo con dueño, empuja su id a
una lista de Redis (`JobQueue.avisar_terminado`). Acá, del lado de la API, se vacía esa lista
y se escribe cada trabajo en el historial (`app/historial.py`).

Para no perder nada por el camino:
- el id se mira sin sacarlo y se quita recién cuando el trabajo quedó guardado; si la API se
  cae en el medio, a la vuelta lo encuentra de nuevo (guardar dos veces no duplica);
- sin almacén la lista no se toca: espera (con tope, lo pone quien avisa);
- uno que falla tres veces seguidas se descarta con un aviso en el registro, para que no
  trabe a los que vienen atrás.

`pasada()` se puede llamar cuando haga falta (la ruta del historial lo hace antes de listar);
`arrancar()` deja un hilo haciéndolo solo.
"""
from __future__ import annotations

import threading
import time
from collections.abc import Callable

from .logging import get_logger
from .models import JobStatus

log = get_logger("fisherboy.recolector")

_INTENTOS = 3


class Recolector:
    def __init__(self, cola: Callable[[], object], historial, *, cada_s: float = 2.0,
                 purga_s: float = 3600.0, por_pasada: int = 200) -> None:
        self._cola = cola               # perezosa: Redis se resuelve recién al usarla
        self._historial = historial
        self._cada_s = cada_s
        self._purga_s = purga_s
        self._por_pasada = por_pasada
        self._candado = threading.Lock()
        self._fallas: dict[str, int] = {}
        self._hilo: threading.Thread | None = None
        self._parar = threading.Event()

    # --- una pasada ------------------------------------------------------------------
    def pasada(self) -> int:
        """Guarda en el historial lo que el worker avisó. Devuelve cuántos. Nunca lanza."""
        if not self._historial.disponible() or not self._candado.acquire(blocking=False):
            return 0
        hechos = 0
        try:
            cola = self._cola()
            for _ in range(self._por_pasada):
                job_id = cola.terminado_pendiente()
                if job_id is None:
                    break
                sobre = cola.get(job_id)
                if (sobre is not None and sobre.meta.get("dueno")
                        and sobre.status in (JobStatus.OK, JobStatus.ERROR)):
                    archivos = {n: cola.artefacto(job_id, n)
                                for n in (sobre.meta.get("artifact_names") or [])}
                    if self._historial.guardar(sobre, archivos):
                        hechos += 1
                    else:
                        self._fallas[job_id] = self._fallas.get(job_id, 0) + 1
                        if self._fallas[job_id] < _INTENTOS:
                            break               # queda en la lista para la próxima pasada
                        log.warning("un trabajo terminado no se pudo guardar en el historial "
                                    "y se descarta", extra={"job_id": job_id})
                # Guardado, sin sobre (ya venció), sin dueño o descartado: sale de la lista.
                self._fallas.pop(job_id, None)
                cola.terminado_listo(job_id)
        except Exception as e:  # noqa: BLE001 — Redis caído: se reintenta en la próxima
            log.warning("no se pudo recoger lo terminado (%s)", type(e).__name__)
        finally:
            self._candado.release()
        return hechos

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
        """Deja el hilo recogiendo. False (y no arranca) si no hay almacén."""
        if self.andando():
            return True
        if not self._historial.disponible():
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
