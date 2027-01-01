"""Worker: saca jobs de la cola, corre el pipeline, guarda el sobre y hace callback.

`python -m app.worker`. Loop simple y robusto: un job que explota nunca tumba el
worker (process_job no lanza). Escala horizontal corriendo más réplicas del worker.
"""
from __future__ import annotations

import signal
import threading
import time
from collections.abc import Callable

from . import novedades
from .ajustes_ia import completar_para_worker
from .callbacks import post_callback
from .cancelacion import vigilando
from .config import get_settings
from .huella import comparar
from .logging import get_logger, setup_logging
from .models import JobStatus, Sobre
from .pipeline import PipelineDeps, build_default_deps, process_job
from .queue import CANCELADO, LATIDO_TTL_S, JobQueue, get_queue

log = get_logger("fisherboy.worker")

_running = True


def _stop(*_args) -> None:
    global _running
    _running = False
    log.info("worker recibió señal de apagado")


class Latido:
    """Un hilo que dice que el worker sigue vivo y busca trabajos que quedaron sin nadie.

    Mientras hay un trabajo en la mano renueva su latido. Y mira los que están en curso: uno
    sin latido durante `espera_s` seguidos quedó huérfano (se cayó el worker que lo tenía) y
    vuelve a la cola. La espera cubre el instante entre sacar un trabajo y el primer latido."""

    def __init__(self, cola: JobQueue, *, cada_s: float = LATIDO_TTL_S / 6,
                 espera_s: float = 30.0, reloj=time.monotonic,
                 al_cerrar: Callable[[Sobre], None] | None = None) -> None:
        self._cola, self._cada_s, self._espera_s, self._reloj = cola, cada_s, espera_s, reloj
        self._al_cerrar = al_cerrar     # uno que no se retoma: hay que avisarlo como a los demás
        self._job_id: str | None = None
        self._sin_latido: dict[str, float] = {}
        self._parar = threading.Event()
        self._hilo: threading.Thread | None = None

    def tomar(self, job_id: str) -> None:
        self._job_id = job_id
        self._cola.latir(job_id)

    def soltar(self) -> None:
        self._job_id = None

    def pasada(self) -> int:
        """Una vuelta. → cuántos trabajos retomó o cerró. Nunca lanza."""
        hechos = 0
        try:
            mio = self._job_id
            if mio is not None:
                self._cola.latir(mio)
            ahora, vistos = self._reloj(), set()
            for job_id in self._cola.en_curso():
                if job_id == mio or self._cola.late(job_id):
                    continue
                vistos.add(job_id)
                if ahora - self._sin_latido.setdefault(job_id, ahora) < self._espera_s:
                    continue
                que = self._cola.retomar(job_id)
                if que is not None:
                    hechos += 1
                    log.warning("trabajo huérfano", extra={"job_id": job_id, "resultado": que})
                sobre = self._cola.get(job_id) if que == "error" else None
                if sobre is not None and self._al_cerrar is not None:
                    self._al_cerrar(sobre)
            self._sin_latido = {j: t for j, t in self._sin_latido.items() if j in vistos}
        except Exception as e:  # noqa: BLE001 — Redis no contesta: se reintenta en la próxima
            log.warning("no se pudo mirar lo que está en curso (%s)", type(e).__name__)
        return hechos

    def _bucle(self) -> None:
        while not self._parar.wait(self._cada_s):
            self.pasada()

    def arrancar(self) -> None:
        self._hilo = threading.Thread(target=self._bucle, name="fisherboy-latido", daemon=True)
        self._hilo.start()

    def detener(self) -> None:
        self._parar.set()
        if self._hilo is not None:
            self._hilo.join(timeout=5)


def _cerrar_programado(sobre: Sobre) -> bool:
    """La corrida de un programado terminó: se compara con la anterior. Dice si hay que avisar.

    Deja en `meta["cambio"]` qué cambió (sale en el aviso y queda en el historial) y saca del
    sobre la huella anterior: ya se usó, y pesa. La primera corrida es la referencia, no un
    cambio. Sin huella —el worker sin `SECRET_KEY`, o un trabajo que falló— no hay con qué
    comparar. Avisa según lo que eligió la persona: siempre, sólo si cambió, o nunca."""
    programado = sobre.meta["programado"]
    referencia = programado.pop("huella", None)
    cambio = None
    if sobre.status is JobStatus.OK and sobre.meta.get("huella"):
        cambio = comparar(referencia, sobre.meta["huella"])
        sobre.meta["cambio"] = cambio
    avisar = programado.get("avisar")
    if avisar == "siempre":
        return True
    return avisar == "cambio" and bool(cambio and cambio["cambio"])


def _avisar(sobre: Sobre, settings) -> None:
    """El POST al `callback_url` del trabajo, si pidió uno (viaja en meta: el Sobre del contrato
    no lo incluye). Uno cancelado no avisa: quien lo canceló ya lo sabe."""
    callback_url = sobre.meta.get("callback_url")
    if callback_url and not sobre.meta.get("cancelado"):
        post_callback(
            sobre,
            callback_url,
            timeout_s=settings.callback_timeout_s,
            allowlist=settings.callback_allowlist,
            allow_private=settings.allow_private_targets,
        )


def _avisar_huerfano(sobre: Sobre, settings) -> None:
    """Uno que se cerró sin volver a intentarse. De un programado, sólo si pidió enterarse
    siempre (no hay cambio que contar)."""
    programado = sobre.meta.get("programado")
    if not isinstance(programado, dict) or programado.get("avisar") == "siempre":
        _avisar(sobre, settings)


def es_para_tu_chrome(sobre: Sobre) -> bool:
    """¿Queda pendiente para que su dueño la abra en su Chrome, desde la extensión? Sólo una
    página suelta que una persona pidió en la pantalla: un lote, un programado o la API pueden
    traer cientos, y esto es para leer notas de a una."""
    m = sobre.meta
    return (sobre.status is JobStatus.ERROR and bool(m.get("frenado")) and bool(m.get("dueno"))
            and m.get("origen") == "pantalla" and not m.get("crawl_depth")
            and not any(m.get(k) for k in ("paginate", "tarantula", "social", "capture_api",
                                           "actions", "login")))


def handle_one(queue: JobQueue, deps: PipelineDeps, settings, job_id: str) -> Sobre | None:
    sobre = queue.get(job_id)
    if sobre is None:
        log.warning("job_id sin sobre en el store", extra={"job_id": job_id})
        queue.listo(job_id)
        return None

    if sobre.status in (JobStatus.OK, JobStatus.ERROR):     # quedó repetido en la cola
        queue.listo(job_id)
        return sobre
    if queue.cancelado(job_id):
        queue.cerrar(sobre, CANCELADO)
        return sobre

    # El modelo de IA se resuelve por trabajo: si se cambió desde la pantalla, vale ya.
    deps.llm_complete = completar_para_worker(settings, queue._r)
    with vigilando(lambda: queue.cancelado(job_id)):
        sobre = process_job(sobre, deps)
    avisar = True
    if isinstance(sobre.meta.get("programado"), dict):
        try:
            avisar = _cerrar_programado(sobre)
        except Exception:  # noqa: BLE001 — comparar es un extra: el trabajo igual terminó
            log.warning("no se pudo comparar la corrida", extra={"job_id": job_id})
            avisar = False
    if es_para_tu_chrome(sobre):
        try:
            sobre.meta["en_tu_chrome"] = True
            queue.anotar_frenada(sobre)
        except Exception:  # noqa: BLE001 — es una ayuda: el trabajo igual terminó
            sobre.meta.pop("en_tu_chrome", None)
            log.warning("no se pudo dejar pendiente la nota frenada", extra={"job_id": job_id})
    queue.save(sobre)
    # Camino al historial: la API lo recoge de esta lista (el worker no tiene el volumen de
    # datos). Lo que no tiene dueño no se guarda. Si el aviso falla, el trabajo igual terminó.
    if sobre.meta.get("dueno"):
        try:
            queue.avisar_terminado(sobre.job_id)
        except Exception:  # noqa: BLE001
            log.warning("no se pudo avisar el trabajo terminado", extra={"job_id": job_id})
    # Recién ahora: el resultado está guardado y ya no hay nada que retomar si esto se corta.
    queue.listo(job_id)

    if avisar:
        _avisar(sobre, settings)
    return sobre


def run() -> None:
    # Cartel de arranque (versión + qué cambia): lo PRIMERO que escribe el worker en los
    # registros del contenedor (EasyPanel). Nunca tira.
    novedades.imprimir_cartel("worker")
    settings = get_settings()
    setup_logging(settings.log_level)
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)

    queue = get_queue(settings)
    deps = build_default_deps(settings)
    deps.progress = queue.save   # persiste cada paso → la UI ve el progreso en vivo
    latido = Latido(queue, al_cerrar=lambda s: _avisar_huerfano(s, settings))
    latido.arrancar()
    log.info("worker arrancado", extra={"app_mode": settings.app_mode.value})

    fallas = 0
    while _running:
        try:
            job_id = queue.pop(timeout_s=5)
        except Exception as e:  # noqa: BLE001 — Redis caído: reintentar, no morir
            fallas += 1
            espera = min(30, 2 ** min(fallas, 5))   # sin espera, llena el disco de registros
            log.warning("no se pudo sacar de la cola (%s); se reintenta en %s s",
                        type(e).__name__, espera)
            time.sleep(espera)
            continue
        fallas = 0
        if job_id is None:
            continue
        try:
            latido.tomar(job_id)
            handle_one(queue, deps, settings, job_id)
        except Exception:  # noqa: BLE001 — red de seguridad final
            # Sigue anotado como en curso y ya sin latido: se retoma o se cierra con error.
            log.exception("error manejando job", extra={"job_id": job_id})
        finally:
            latido.soltar()

    latido.detener()
    log.info("worker detenido")


if __name__ == "__main__":
    run()
