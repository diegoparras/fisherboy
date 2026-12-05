"""Rutas de la sesión de agente: receta + IA + humano (docs/AGENT.md).

- `GET    /api/agent`                           las sesiones del dueño (para retomar una)
- `POST   /api/agent/start`                     abre una sesión
- `GET    /api/agent/{token}`                   resumen del estado
- `GET    /api/agent/{token}/frame`             la última foto (con espera larga opcional)
- `POST   /api/agent/{token}/event`             click, tecla o scroll de la persona
- `POST   /api/agent/{token}/takeover`          la persona toma el control
- `POST   /api/agent/{token}/ok` y `/no`        respuesta a lo que no se deshace
- `GET    /api/agent/{token}/punto`             qué elemento hay en un punto
- `POST   /api/agent/{token}/resume`            devuelve el control al agente
- `GET    /api/agent/{token}/captures`          respuestas JSON capturadas
- `GET    /api/agent/{token}/receta-sugerida`   receta de `fetch` equivalente
- `GET    /api/agent/{token}/files/{n}`         un archivo que bajó la sesión
- `DELETE /api/agent/{token}`                   cierra la sesión
"""
from __future__ import annotations

from fastapi import FastAPI, HTTPException, Request, Response

from .. import ajustes_ia
from ..logging import get_logger
from ..security import auth
from .contexto import Contexto

# El mismo nombre de siempre: todo lo que registra la API sale como `fisherboy.api`.
log = get_logger("fisherboy.api")

# Tope de la espera larga de /api/agent/{t}/frame. Un cliente no puede hacer que el servidor
# le retenga un pedido indefinidamente (ni ocupar un hilo del pool para siempre).
MAX_FRAME_ESPERA_MS = 5000


def registrar(app: FastAPI, ctx: Contexto) -> None:
    settings = ctx.settings
    _ajustes_ia = ctx.ajustes_ia
    _login_ident = ctx.login_ident
    _login_store = ctx.login_store

    # --- Sesión de agente: receta + IA + humano (docs/AGENT.md) -------------------
    def _agente(token: str, request: Request):
        from ..net import browser_agent
        ses = browser_agent.obtener(token, _login_ident(request))
        if ses is None:
            raise HTTPException(status_code=404, detail="Esa sesión de agente no existe.")
        return ses

    @app.post("/api/agent/start")
    async def agent_start(request: Request):
        """Abre una sesión de agente. `secretos` se usa adentro y no vuelve en ninguna respuesta."""
        from ..net import browser_agent, recipe
        dueno = _login_ident(request)
        try:
            body = await request.json()
        except Exception:  # noqa: BLE001
            body = {}
        url = str(body.get("url") or "").strip()
        permitidos = settings.agent_allowed_domains
        if not permitidos:
            raise HTTPException(status_code=403, detail="La sesión de agente está apagada "
                                                        "(AGENT_ALLOWED_DOMAINS vacío).")
        pedidos = [str(d).strip().lower() for d in (body.get("dominios") or []) if str(d).strip()]
        if permitidos == ["*"]:
            # Abierto: cada sesión dice sus dominios (una lista vacía sería «sin límite»).
            if not pedidos or any(d == "*" for d in pedidos):
                raise HTTPException(status_code=400, detail="Con AGENT_ALLOWED_DOMAINS=* cada sesión "
                                                            "tiene que traer sus `dominios`.")
            dominios = pedidos
        else:
            dominios = [d for d in pedidos if any(d == p or d.endswith("." + p) for p in permitidos)]
            if not dominios:
                dominios = list(permitidos)
        if not url or not recipe.dominio_permitido(url, dominios):
            raise HTTPException(status_code=400, detail="`url` falta o está fuera de los dominios "
                                                        "permitidos para la sesión de agente.")
        # El login guardado con ese nombre (se carga al arrancar y se guarda al terminar).
        session = str(body.get("session") or "").strip()[:80]
        llm = None
        if body.get("ia"):
            # El modelo vigente: lo guardado desde la pantalla o, si no hay, el entorno.
            cfg_ia = _ajustes_ia().vigente()
            if cfg_ia is not None:
                llm = ajustes_ia.cliente_para(cfg_ia)
        rol = auth.role_from_request(request) or ""
        historial = ctx.historial

        def _al_terminar(ses_terminada) -> None:
            # La fila queda a nombre de quien la abrió, con el rol de ese momento.
            if historial is not None:
                historial.guardar_agente(ses_terminada, dueno=dueno, rol=rol)

        try:
            token, ses = browser_agent.abrir(
                url, dueno=dueno, receta=body.get("receta") or [],
                variables=body.get("variables") or {}, secretos=body.get("secretos") or {},
                dominios=dominios, ia=bool(llm), objetivo=str(body.get("objetivo") or ""),
                llm_complete=llm, allow_private=settings.allow_private_targets,
                locale=settings.browser_locale, session=session, mantener=bool(body.get("mantener")),
                store=_login_store() if session else None, traza=bool(body.get("traza")),
                al_terminar=_al_terminar)
        except browser_agent.AgentError as e:
            raise HTTPException(status_code=429 if "sesiones" in str(e) else 400,
                                detail=str(e)) from e
        log.info("sesión de agente abierta", extra={"ia": bool(llm), "pasos": len(body.get("receta") or [])})
        return {"token": token, "estado": ses.estado, "ia": bool(llm),
                "ancho": browser_agent.ANCHO, "alto": browser_agent.ALTO}

    @app.get("/api/agent")
    async def agent_lista(request: Request):
        """Las sesiones del dueño (vivas o terminadas hace poco), para retomar una después de
        recargar la página. `encendido`: si el servidor tiene el agente prendido."""
        from ..net import browser_agent
        dueno = _login_ident(request)
        encendido = bool(settings.agent_allowed_domains)
        return {"encendido": encendido, "max": browser_agent.MAX_SESIONES,
                "sesiones": browser_agent.listar(dueno) if encendido else []}

    @app.get("/api/agent/{token}")
    async def agent_status(token: str, request: Request):
        return _agente(token, request).resumen()

    @app.get("/api/agent/{token}/frame")
    async def agent_frame(token: str, request: Request, desde: int = 0, esperar_ms: int = 0):
        """La última foto de la sesión. `desde` es el número que ya tiene el cliente.

        `esperar_ms` (0–5000) pide ESPERA LARGA: si no hay nada más nuevo que `desde`, el pedido
        se queda esperando y vuelve en el instante en que la foto cambia, o con 204 al
        cumplirse el tiempo. Sin el parámetro, contesta lo que hay y listo (el cliente vuelve a
        preguntar en unos milisegundos, que es lo que agrega el medio segundo de demora cuando
        una persona está manejando el navegador).

        La espera corre en un hilo aparte: es una espera de `threading`, y dejarla en el bucle
        de eventos colgaría toda la API, no solo este pedido.
        """
        import anyio

        ses = _agente(token, request)
        espera_s = min(max(int(esperar_ms), 0), MAX_FRAME_ESPERA_MS) / 1000
        if espera_s and desde >= ses.seq:
            await anyio.to_thread.run_sync(ses.esperar_frame, desde, espera_s)
        # Las cabeceras se arman DESPUÉS de esperar: tienen que decir el seq que hay ahora.
        cab = {"Cache-Control": "no-store", "X-Agent-Estado": ses.estado,
               "X-Agent-Seq": str(ses.seq), "X-Agent-Url": ses.url_actual[:400]}
        if ses.seq and desde >= ses.seq:
            return Response(status_code=204, headers=cab)
        img = ses.frame
        if not img:
            return Response(status_code=202, headers=cab)
        return Response(content=img, media_type="image/jpeg", headers=cab)

    @app.post("/api/agent/{token}/event")
    async def agent_event(token: str, request: Request):
        from ..net import browser_agent
        ses = _agente(token, request)
        try:
            cmd = await request.json()
        except Exception:  # noqa: BLE001
            cmd = {}
        try:
            ses.enviar(cmd if isinstance(cmd, dict) else {})
        except browser_agent.AgentError as e:
            raise HTTPException(status_code=409, detail=str(e)) from e
        return {"ok": True, "estado": ses.estado}

    @app.post("/api/agent/{token}/takeover")
    async def agent_takeover(token: str, request: Request):
        from ..net import browser_agent
        ses = _agente(token, request)
        try:
            ses.tomar_control()
        except browser_agent.AgentError as e:
            raise HTTPException(status_code=409, detail=str(e)) from e
        return {"ok": True, "estado": ses.estado}

    @app.post("/api/agent/{token}/ok")
    async def agent_ok(token: str, request: Request):
        """La persona da el OK para lo que no se deshace (el freno lo puso el código)."""
        from ..net import browser_agent
        ses = _agente(token, request)
        try:
            ses.ok()
        except browser_agent.AgentError as e:
            raise HTTPException(status_code=409, detail=str(e)) from e
        return {"ok": True}

    @app.post("/api/agent/{token}/no")
    async def agent_no(token: str, request: Request):
        from ..net import browser_agent
        ses = _agente(token, request)
        try:
            ses.no()
        except browser_agent.AgentError as e:
            raise HTTPException(status_code=409, detail=str(e)) from e
        return {"ok": True}

    @app.get("/api/agent/{token}/punto")
    async def agent_punto(token: str, request: Request, x: float = 0, y: float = 0, activo: int = 0):
        """Qué elemento hay en ese punto (o el que tiene el foco). Sólo lee la página."""
        import asyncio

        from ..net import browser_agent
        ses = _agente(token, request)
        try:
            return await asyncio.to_thread(ses.punto, x, y, bool(activo))
        except browser_agent.AgentError as e:
            raise HTTPException(status_code=409, detail=str(e)) from e

    @app.post("/api/agent/{token}/resume")
    async def agent_resume(token: str, request: Request):
        ses = _agente(token, request)
        ses.devolver()
        return {"ok": True, "estado": ses.estado}

    @app.get("/api/agent/{token}/captures")
    async def agent_captures(token: str, request: Request):
        """Respuestas JSON capturadas (paso `capture`). Aparte del resumen: pueden pesar."""
        return {"capturas": list(_agente(token, request).capturas)}

    @app.get("/api/agent/{token}/receta-sugerida")
    async def agent_receta_sugerida(token: str, request: Request):
        """La receta de `fetch` que baja lo mismo que vio la sesión, sin manejar la pantalla.

        Es una propuesta para revisar: las variables van como `{{var:...}}`, los ids que salen
        de una respuesta como `{{res:...}}`, y los POST quedan en `omitidos`."""
        return _agente(token, request).receta_sugerida()

    @app.get("/api/agent/{token}/files/{n}")
    async def agent_file(token: str, n: int, request: Request):
        ses = _agente(token, request)
        meta = next((a for a in ses.archivos if a.get("n") == n), None)
        if meta is None:
            raise HTTPException(status_code=404, detail="Ese archivo no es de esta sesión.")
        nombre = str(meta.get("nombre") or f"archivo-{n}").replace('"', "")
        return Response(content=ses.blob(n), media_type=meta.get("tipo") or "application/octet-stream",
                        headers={"Content-Disposition": f'attachment; filename="{nombre}"'})

    @app.delete("/api/agent/{token}")
    async def agent_close(token: str, request: Request):
        from ..net import browser_agent
        return {"ok": browser_agent.cerrar(token, _login_ident(request))}
