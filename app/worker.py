"""Worker: saca jobs de la cola, corre el pipeline, guarda el sobre y hace callback.

`python -m app.worker`. Loop simple y robusto: un job que explota nunca tumba el
worker (process_job no lanza). Escala horizontal corriendo más réplicas del worker.
"""
from __future__ import annotations

import signal

from . import novedades
from .ajustes_ia import completar_para_worker
from .callbacks import post_callback
from .config import get_settings
from .huella import comparar
from .logging import get_logger, setup_logging
from .models import JobStatus, Sobre
from .pipeline import PipelineDeps, build_default_deps, process_job
from .queue import JobQueue, get_queue

log = get_logger("fisherboy.worker")

_running = True


def _stop(*_args) -> None:
    global _running
    _running = False
    log.info("worker recibió señal de apagado")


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


def handle_one(queue: JobQueue, deps: PipelineDeps, settings, job_id: str) -> Sobre | None:
    sobre = queue.get(job_id)
    if sobre is None:
        log.warning("job_id sin sobre en el store", extra={"job_id": job_id})
        return None

    # El modelo de IA se resuelve por trabajo: si se cambió desde la pantalla, vale ya.
    deps.llm_complete = completar_para_worker(settings, queue._r)
    sobre = process_job(sobre, deps)
    avisar = True
    if isinstance(sobre.meta.get("programado"), dict):
        try:
            avisar = _cerrar_programado(sobre)
        except Exception:  # noqa: BLE001 — comparar es un extra: el trabajo igual terminó
            log.warning("no se pudo comparar la corrida", extra={"job_id": job_id})
            avisar = False
    queue.save(sobre)
    # Camino al historial: la API lo recoge de esta lista (el worker no tiene el volumen de
    # datos). Lo que no tiene dueño no se guarda. Si el aviso falla, el trabajo igual terminó.
    if sobre.meta.get("dueno"):
        try:
            queue.avisar_terminado(sobre.job_id)
        except Exception:  # noqa: BLE001
            log.warning("no se pudo avisar el trabajo terminado", extra={"job_id": job_id})

    # El callback_url viaja en meta (el Sobre del contrato no lo incluye).
    callback_url = sobre.meta.get("callback_url")
    if callback_url and avisar:
        post_callback(
            sobre,
            callback_url,
            timeout_s=settings.callback_timeout_s,
            allowlist=settings.callback_allowlist,
            allow_private=settings.allow_private_targets,
        )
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
    log.info("worker arrancado", extra={"app_mode": settings.app_mode.value})

    while _running:
        try:
            job_id = queue.pop(timeout_s=5)
        except Exception:  # noqa: BLE001 — Redis caído: reintentar, no morir
            log.exception("error al sacar de la cola")
            continue
        if job_id is None:
            continue
        try:
            handle_one(queue, deps, settings, job_id)
        except Exception:  # noqa: BLE001 — red de seguridad final
            log.exception("error manejando job", extra={"job_id": job_id})

    log.info("worker detenido")


if __name__ == "__main__":
    run()
