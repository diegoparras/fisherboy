"""El disparador: cada tanto mira qué programados vencieron y los pone en la cola.

Vive del lado de la API (es la que tiene el almacén). Una pasada hace dos cosas:

1. Revisa las corridas sin cerrar. Si el trabajo ya no está en Redis (se reinició, venció) o
   lleva más de `corte_s` sin terminar, se anota como falla y el programado queda libre. Sin
   esto, uno colgado no volvería a correr nunca.
2. Lanza los que vencieron. Si el anterior sigue corriendo, ese turno se saltea. El trabajo
   pasa por la puerta de admisión de siempre (`armar`), a nombre de su dueño y con el rol con
   el que se guardó; si la puerta lo rechaza es una falla con ese motivo, y a la tercera
   seguida el programado se pausa solo.

Para que dos procesos de la API no lancen lo mismo dos veces, «tomar» un programado es un
solo `UPDATE` que vale únicamente si nadie lo tomó antes (ver `programados.py`). No hace
falta más candado que ése.

Lo que corre lleva `meta["programado"]`: con eso el worker saca la huella, la compara con la
de la corrida anterior y decide si avisa.
"""
from __future__ import annotations

import threading
import time
from collections.abc import Callable

from .logging import get_logger
from .models import JobStatus, Sobre

log = get_logger("fisherboy.disparador")

# Entre que se toma y que entra a la cola hay un instante en que el trabajo no está en Redis.
_GRACIA_S = 60
_PERDIDO = "La corrida anterior se perdió antes de terminar (¿se reinició el servidor?)."
_COLGADO = "La corrida anterior no terminó a tiempo."
_SIN_DUENO = ("No se puede leer de quién es este programado (¿cambió SECRET_KEY?). "
              "Borralo y volvé a crearlo.")
_NO_SE_ARMA = "El pedido guardado ya no se puede armar. Editá el programado y guardalo de nuevo."


class EnCurso(Exception):
    """Ya hay una corrida de ese programado sin terminar."""


class Disparador:
    def __init__(self, programados, cola: Callable[[], object],
                 armar: Callable[[dict, str, str, str | None], Sobre], *,
                 preparar: Callable[[Sobre, str], None] | None = None, cada_s: float = 30.0,
                 corte_s: float = 7200.0, por_pasada: int = 50,
                 ahora: Callable[[], float] = time.time) -> None:
        self._programados = programados
        self._cola = cola               # perezosa: Redis se resuelve recién al usarla
        self._armar = armar             # (pedido, rol, dueño, webhook) -> sobre, o lanza
        self._preparar = preparar       # (sobre, dueño): lo que el worker necesita en Redis
        self._cada_s = cada_s
        self._corte_s = corte_s
        self._por_pasada = por_pasada
        self._ahora = ahora
        self._candado = threading.Lock()
        self._hilo: threading.Thread | None = None
        self._parar = threading.Event()

    # --- una pasada ------------------------------------------------------------------
    def pasada(self) -> int:
        """Revisa lo que quedó corriendo y lanza lo que venció. Devuelve cuántos lanzó.
        Nunca lanza una excepción."""
        if not self._programados.disponible() or not self._candado.acquire(blocking=False):
            return 0
        lanzados = 0
        try:
            cola, ahora = self._cola(), int(self._ahora())
            for p in self._programados.corriendo():
                self._revisar(cola, p, ahora)
            for p in self._programados.vencidos(ahora):
                if lanzados >= self._por_pasada:
                    break
                if p["en_curso"]:
                    anterior = self._leer(cola, p["en_curso"])
                    if anterior is not None and anterior.status not in (JobStatus.OK, JobStatus.ERROR):
                        self._programados.saltear(p, ahora)     # sigue corriendo: este turno no
                    # Si terminó, falta que se anote: se mira de nuevo en la próxima pasada.
                elif self._lanzar(cola, p, ahora):
                    lanzados += 1
        except Exception as e:  # noqa: BLE001 — Redis caído, por ejemplo: en la próxima
            log.warning("no se pudieron disparar los programados (%s)", type(e).__name__)
        finally:
            self._candado.release()
        return lanzados

    @staticmethod
    def _leer(cola, job_id: str) -> Sobre | None:
        """El sobre de ese trabajo; None si no está o si lo que hay no es un sobre (un worker
        de otra versión, un valor cortado). Eso es problema de ese programado: no frena la
        pasada, como sí la frena Redis caído."""
        try:
            return cola.get(job_id)
        except ValueError:
            log.warning("el sobre de una corrida no se puede leer", extra={"job_id": job_id})
            return None

    def _revisar(self, cola, p: dict, ahora: int) -> None:
        """Una corrida sin cerrar: si se perdió o pasó el corte, es una falla y queda libre."""
        lleva = ahora - int(p["en_curso_desde"] or 0)
        if lleva >= self._corte_s:
            self._programados.falla(p, _COLGADO, ahora, mover=False)
        elif lleva >= _GRACIA_S and self._leer(cola, p["en_curso"]) is None:
            self._programados.falla(p, _PERDIDO, ahora, mover=False)

    def _sobre_de(self, p: dict, dueno: str) -> Sobre:
        sobre = self._armar(p["pedido"], p["rol"], dueno, p["webhook"])
        sobre.meta["programado"] = {"id": p["id"], "huella": p["huella"], "ignorar": p["ignorar"],
                                    "avisar": p["avisar"]}
        sobre.meta["programado_id"] = p["id"]       # éste sí sale: en el aviso y en el historial
        return sobre

    def _encolar(self, cola, p: dict, sobre: Sobre, dueno: str, ahora: int, *, manual: bool) -> bool:
        """Lo toma y lo mete en la cola. False si otro lo tomó antes. Si no llega a entrar
        (Redis caído), lo suelta y deja pasar el error."""
        if not self._programados.tomar(p, sobre.job_id, ahora, manual=manual):
            return False
        try:
            if self._preparar is not None:
                self._preparar(sobre, dueno)
            cola.enqueue(sobre)
        except BaseException:
            self._programados.soltar(p, sobre.job_id)
            raise
        return True

    def _lanzar(self, cola, p: dict, ahora: int) -> bool:
        if not p["dueno"]:
            self._programados.falla(p, _SIN_DUENO, ahora, mover=True)
            return False
        try:
            sobre = self._sobre_de(p, p["dueno"])
        except Exception as e:  # noqa: BLE001 — la puerta lo rechazó, o lo guardado ya no vale
            motivo = getattr(e, "detalle", None)        # el de un `Rechazo` se puede mostrar
            self._programados.falla(p, motivo if isinstance(motivo, str) and motivo else _NO_SE_ARMA,
                                    ahora, mover=True)
            return False
        hecho = self._encolar(cola, p, sobre, p["dueno"], ahora, manual=False)
        if hecho:
            log.info("programado encolado", extra={"job_id": sobre.job_id, "programado": p["id"]})
        return hecho

    # --- a mano ----------------------------------------------------------------------
    def correr_ahora(self, dueno: str, prog_id: str) -> str | None:
        """Lo corre ya, sin esperar a la hora y sin cambiarla (también si está pausado).
        Devuelve el id del trabajo, o None si no es suyo o no está. Lanza `EnCurso` si ya
        hay una corrida sin terminar, y deja pasar lo que diga la puerta de admisión (acá
        no cuenta como falla: lo ve quien lo pidió)."""
        p = self._programados.para_correr(dueno, prog_id)
        if p is None:
            return None
        if p["en_curso"]:
            raise EnCurso()
        sobre = self._sobre_de(p, dueno)
        if not self._encolar(self._cola(), p, sobre, dueno, int(self._ahora()), manual=True):
            raise EnCurso()
        log.info("programado encolado a mano", extra={"job_id": sobre.job_id, "programado": p["id"]})
        return sobre.job_id

    # --- el hilo ---------------------------------------------------------------------
    def _bucle(self, parar: threading.Event) -> None:
        while not parar.wait(self._cada_s):
            self.pasada()

    def andando(self) -> bool:
        return self._hilo is not None and self._hilo.is_alive()

    def arrancar(self) -> bool:
        """Deja el hilo disparando. False (y no arranca) si falta `SECRET_KEY`: eso no
        aparece solo. Sin almacén arranca igual: si el volumen aparece después, empieza."""
        if self.andando():
            return True
        if not self._programados.con_clave:
            return False
        self._parar = threading.Event()
        self._hilo = threading.Thread(target=self._bucle, args=(self._parar,),
                                      name="fisherboy-disparador", daemon=True)
        self._hilo.start()
        return True

    def detener(self) -> None:
        self._parar.set()
        if self._hilo is not None:
            self._hilo.join(timeout=5)
            self._hilo = None
