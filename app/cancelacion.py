"""Frenar un trabajo que ya está corriendo.

Un trabajo corre en un solo hilo del worker, y nadie puede cortarlo desde afuera sin dejar un
navegador colgado. Así que se corta solo: en cada paso (cada página, cada tier que prueba) el
código llama a `revisar()`, que pregunta si alguien lo canceló y, si es así, lanza `Cancelado`.

`Cancelado` hereda de `BaseException` a propósito: el rastreo, el paginado y la tarántula
siguen de largo ante cualquier `Exception` de una página, y esto no es una página que falló.
Los `with` del navegador igual se cierran.
"""
from __future__ import annotations

from collections.abc import Callable
from contextlib import contextmanager
from contextvars import ContextVar

_pregunta: ContextVar[Callable[[], bool] | None] = ContextVar("fisherboy_cancelado", default=None)


class Cancelado(BaseException):
    """Alguien canceló el trabajo que está corriendo."""


@contextmanager
def vigilando(cancelado: Callable[[], bool]):
    """Mientras dure, `revisar()` le pregunta a `cancelado`."""
    ficha = _pregunta.set(cancelado)
    try:
        yield
    finally:
        _pregunta.reset(ficha)


def revisar() -> None:
    """Lanza `Cancelado` si el trabajo de este hilo se canceló. Fuera del worker no hace nada."""
    pregunta = _pregunta.get()
    if pregunta is None:
        return
    try:
        cancelado = pregunta()
    except Exception:  # noqa: BLE001 — Redis no contesta: el trabajo sigue
        return
    if cancelado:
        raise Cancelado
