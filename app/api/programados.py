"""Los programados por la API: un trabajo guardado que se repite solo.

- `GET    /api/programados`                 los de quien pregunta, el tope de su rol y el mínimo entre corridas
- `POST   /api/programados`                 guarda uno nuevo
- `GET    /api/programados/novedades`       cuántos cambios hubo que todavía no miró (el número del menú)
- `GET    /api/programados/{id}`            uno
- `PUT    /api/programados/{id}`            cambia lo que venga (pausar y reanudar es `activo`)
- `DELETE /api/programados/{id}`            lo borra, con sus corridas (los resultados quedan en el historial)
- `POST   /api/programados/{id}/correr`     lo corre ya, sin esperar a la hora
- `GET    /api/programados/{id}/corridas`   sus corridas; mirarlas las da por vistas

El `pedido` (los mismos campos que `POST /api/jobs`) pasa por la puerta de admisión al
guardarlo y otra vez cada vez que corre: lo que el rol no puede pedir, tampoco lo puede
programar. Un programado no guarda secretos (proxy propio, cookies, login, CAPTCHA, acciones con
textos secretos): se rechaza diciendo cuál y qué usar en su lugar. El webhook se revisa como
cualquier `callback_url`, se guarda cifrado y no vuelve en ninguna respuesta.

Un programado es de su dueño: lo de otro es 404, también para `dios`. Hace falta ser alguien
que pueda volver (un visitante anónimo, o una sesión que no dice quién es, no programa), un
rol que programe, un volumen de datos y `SECRET_KEY`.
"""
from __future__ import annotations

import sqlite3
from typing import Any

from fastapi import FastAPI, HTTPException, Request, Response
from pydantic import BaseModel
from redis.exceptions import RedisError

from ..almacen import AlmacenNoDisponible
from ..disparador import EnCurso
from ..logging import get_logger
from ..models import JobRequest, JobStatus, Sobre
from ..programados import Invalido, Lleno, SinClave
from ..security import auth, ratelimit
from ..security.ip import ip_del_cliente
from ..security.ssrf import SSRFError, validate_callback_url
from .admision import Rechazo, armar_sobre
from .contexto import Contexto
from .trabajos import _effective_role

log = get_logger("fisherboy.api")

_FALTA = {
    "clave": "Los programados necesitan que el servidor tenga SECRET_KEY.",
    "almacen": "Los programados necesitan un volumen de datos (DATA_DIR).",
}
_NO_SE_ARMA = "El pedido guardado ya no se puede armar. Editá el programado y guardalo de nuevo."


class _Cuerpo(BaseModel):
    """Lo que se carga de un programado. Los tipos los revisa `Programados` (así el motivo
    sale en claro); el `pedido` es un pedido de trabajo como cualquier otro."""

    nombre: Any = None
    cada: Any = None
    avisar: Any = None
    webhook: Any = None         # "" lo quita; sin mandarlo, queda como está
    ignorar: Any = None
    activo: Any = None
    pedido: JobRequest | None = None


def puede_programar(dueno: str | None) -> bool:
    """¿Es alguien que puede volver a ver lo que programe? Un visitante anónimo no es dueño
    de nada, y una sesión del hub que no dice quién es (`s:…`) vale sólo para ese login."""
    return bool(dueno) and not dueno.startswith("s:")


def registrar(app: FastAPI, ctx: Contexto) -> None:
    settings = ctx.settings
    programados = ctx.programados

    def _quien(request: Request) -> tuple[str, str]:
        """(rol de la sesión, dueño). 401 sin sesión; 403 si no puede programar; 503 si al
        servidor le falta algo."""
        rol = auth.role_from_request(request)
        if rol is None:
            raise HTTPException(status_code=401, detail="Necesitás iniciar sesión.")
        dueno = auth.dueno_de(request)
        if dueno is None:
            raise HTTPException(status_code=403,
                                detail="Para programar trabajos necesitás iniciar sesión.")
        if not puede_programar(dueno):
            raise HTTPException(
                status_code=403,
                detail="Tu sesión no dice quién sos: lo que programes quedaría corriendo sin que "
                       "puedas volver a verlo. Entrá de nuevo.")
        if int(auth.caps_for(rol).get("programar") or 0) <= 0:
            raise HTTPException(status_code=403,
                                detail=f"Tu rol '{rol}' no puede programar trabajos.")
        falta = programados.falta()
        if falta:
            raise HTTPException(status_code=503, detail=_FALTA[falta])
        return rol, dueno

    def _datos(cuerpo: _Cuerpo) -> dict:
        """Lo que vino, sin el pedido. El webhook, si viene, ya revisado."""
        datos = cuerpo.model_dump(exclude_unset=True, exclude={"pedido"})
        webhook = datos.get("webhook")
        if isinstance(webhook, str) and webhook.strip():
            try:
                validate_callback_url(webhook.strip(), allowlist=settings.callback_allowlist,
                                      allow_private=settings.allow_private_targets)
            except SSRFError as e:
                raise HTTPException(status_code=400, detail=f"webhook inválido: {e}") from e
        return datos

    def _por_la_puerta(request: Request, pedido: JobRequest, dueno: str) -> tuple[str, Sobre]:
        """El rol con el que va a correr (el de la sesión; no se puede subir) y el sobre ya
        admitido. Lo que la puerta rechaza, sale con su código y su motivo."""
        session_role, _ = auth.identity_from_request(request)
        role = _effective_role(request, pedido.rol, session_role)
        try:
            return role, armar_sobre(settings, app.state.policy, pedido, role=role, dueno=dueno,
                                     owner_jti=None, origen="programado")
        except Rechazo as e:
            raise HTTPException(status_code=e.status, detail=e.detalle) from e

    def _sin_donde() -> HTTPException:
        return HTTPException(status_code=503, detail=_FALTA[programados.falta() or "almacen"])

    def _ocupado() -> HTTPException:
        return HTTPException(status_code=503, detail="No se pudo guardar. Probá de nuevo en un momento.")

    @app.get("/api/programados")
    def listar(request: Request):
        rol, dueno = _quien(request)
        return {"programados": programados.listar(dueno),
                "tope": int(auth.caps_for(rol).get("programar") or 0),
                "minimo_minutos": settings.programado_min_minutos}

    @app.post("/api/programados", status_code=201)
    def crear(cuerpo: _Cuerpo, request: Request):
        _, dueno = _quien(request)
        if cuerpo.pedido is None:
            raise HTTPException(status_code=400, detail="Falta el pedido: qué trabajo se repite.")
        datos = _datos(cuerpo)
        role, sobre = _por_la_puerta(request, cuerpo.pedido, dueno)
        tope = int(auth.caps_for(role).get("programar") or 0)
        try:
            nuevo = programados.crear(dueno, role, datos, sobre, tope=tope)
        except Invalido as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        except Lleno as e:
            raise HTTPException(status_code=403,
                                detail=f"Tu rol '{role}' admite hasta {tope} programados.") from e
        except (SinClave, AlmacenNoDisponible) as e:
            raise _sin_donde() from e
        except sqlite3.Error as e:
            raise _ocupado() from e
        log.info("programado creado", extra={"programado": nuevo["id"], "rol": role})
        return nuevo

    # Antes que `/{prog_id}`: si no, «novedades» se leería como un id.
    @app.get("/api/programados/novedades")
    def novedades(request: Request):
        _, dueno = _quien(request)
        return {"sin_ver": programados.sin_ver(dueno)}

    @app.get("/api/programados/{prog_id}")
    def ver(prog_id: str, request: Request):
        _, dueno = _quien(request)
        vista = programados.leer(dueno, prog_id)
        if vista is None:
            raise HTTPException(status_code=404, detail="Ese programado no existe.")
        return vista

    @app.put("/api/programados/{prog_id}")
    def cambiar(prog_id: str, cuerpo: _Cuerpo, request: Request):
        _, dueno = _quien(request)
        datos = _datos(cuerpo)
        role, sobre = (None, None) if cuerpo.pedido is None else _por_la_puerta(request, cuerpo.pedido, dueno)
        try:
            vista = programados.cambiar(dueno, prog_id, datos, sobre, rol=role)
        except Invalido as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        except AlmacenNoDisponible as e:
            raise _sin_donde() from e
        except sqlite3.Error as e:
            raise _ocupado() from e
        if vista is None:
            raise HTTPException(status_code=404, detail="Ese programado no existe.")
        return vista

    @app.delete("/api/programados/{prog_id}", status_code=204)
    def borrar(prog_id: str, request: Request):
        _, dueno = _quien(request)
        try:
            hecho = programados.borrar(dueno, prog_id)
        except AlmacenNoDisponible as e:
            raise _sin_donde() from e
        except sqlite3.Error as e:
            raise _ocupado() from e
        if not hecho:
            raise HTTPException(status_code=404, detail="Ese programado no existe.")
        return Response(status_code=204)

    @app.post("/api/programados/{prog_id}/correr", status_code=202)
    def correr(prog_id: str, request: Request):
        _, dueno = _quien(request)
        if programados.leer(dueno, prog_id) is None:
            raise HTTPException(status_code=404, detail="Ese programado no existe.")
        # Encola un trabajo: cuenta para el límite por minuto de siempre.
        client_ip = ip_del_cliente(request)
        if not ratelimit.allow(ctx.queue()._r, f"jobs:{client_ip}", limit=settings.max_jobs_per_min):
            raise HTTPException(status_code=429, detail="Demasiados jobs; probá en un minuto.")
        try:
            job_id = ctx.disparador.correr_ahora(dueno, prog_id)
        except EnCurso as e:
            raise HTTPException(status_code=409,
                                detail="Ese programado ya está corriendo. Esperá a que termine.") from e
        except Rechazo as e:
            raise HTTPException(status_code=e.status, detail=e.detalle) from e
        except (RedisError, OSError) as e:
            raise HTTPException(status_code=503,
                                detail="No se pudo encolar el trabajo. Probá de nuevo en un momento.") from e
        except (ValueError, TypeError) as e:        # lo guardado ya no es un pedido válido
            raise HTTPException(status_code=400, detail=_NO_SE_ARMA) from e
        if job_id is None:
            raise HTTPException(status_code=404, detail="Ese programado no existe.")
        return {"job_id": job_id, "status": JobStatus.PENDIENTE.value}

    @app.get("/api/programados/{prog_id}/corridas")
    def corridas(prog_id: str, request: Request):
        _, dueno = _quien(request)
        vista = programados.leer(dueno, prog_id)
        lista = None if vista is None else programados.corridas(dueno, prog_id)
        if vista is None or lista is None:
            raise HTTPException(status_code=404, detail="Ese programado no existe.")
        programados.marcar_visto(dueno, prog_id)        # mirarlas es darse por enterado
        return {"programado": {**vista, "sin_ver": 0}, "corridas": lista}
