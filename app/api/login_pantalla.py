"""Rutas del login en pantalla (ADR-013): el navegador del server, manejado desde la UI.

Modo liviano (fotos + eventos):
- `POST   /api/browser-login/start`           abre el navegador
- `GET    /api/browser-login/{token}/frame`   la última foto
- `POST   /api/browser-login/{token}/event`   click, tecla o scroll
- `POST   /api/browser-login/{token}/save`    guarda la sesión y cierra
- `DELETE /api/browser-login/{token}`         cierra sin guardar

Modo VNC (el escritorio entero: popups, pestañas):
- `GET    /api/browser-login/vnc/available`
- `POST   /api/browser-login/vnc/start`
- `GET    /api/browser-login/vnc/{token}/status`
- `POST   /api/browser-login/vnc/{token}/save`
- `DELETE /api/browser-login/vnc/{token}`
- `WS     /api/browser-login/vnc/{token}/ws`  puente hacia el x11vnc local

Son dos funciones porque `create_app` registra el modo VNC más tarde, después de las rutas del
agente, para no mover el orden de las rutas (ver el comentario de allá).
"""
from __future__ import annotations

from fastapi import FastAPI, HTTPException, Request, Response, WebSocket

from ..logging import get_logger
from ..security import auth
from ..security.ssrf import SSRFError, validate_proxy_url
from .contexto import Contexto

# El mismo nombre de siempre: todo lo que registra la API sale como `fisherboy.api`.
log = get_logger("fisherboy.api")


def registrar(app: FastAPI, ctx: Contexto) -> None:
    settings = ctx.settings
    _login_ident = ctx.login_ident
    _login_store = ctx.login_store

    # --- Login interactivo (ADR-013): el navegador del server, en tu pantalla ---------
    @app.post("/api/browser-login/start")
    async def browser_login_start(request: Request):
        """Abre un navegador en el server, apuntando a `url`, para que el usuario se loguee.

        Es la única vía que aguanta 2FA y captchas: los resuelve la persona. Lo que se guarda
        al final es el storage_state bajo `session`, que es lo que después consumen los jobs."""
        from ..net import browser_login
        dueno = _login_ident(request)
        try:
            body = await request.json()
        except Exception:  # noqa: BLE001
            body = {}
        url = (body.get("url") or "").strip()
        nombre = (body.get("session") or "").strip()[:64]
        if not url or not nombre:
            raise HTTPException(status_code=400, detail="Faltan `url` y `session` (el nombre).")
        try:
            validate_proxy_url(body.get("proxy") or "") if body.get("proxy") else None
        except SSRFError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        try:
            token, ses = browser_login.abrir(
                url, nombre=nombre, dueno=dueno, store=_login_store(),
                proxy=(body.get("proxy") or "").strip() or settings.yt_proxy,
                allow_private=settings.allow_private_targets,
                locale=settings.browser_locale, user_agent=settings.browser_user_agent,
            )
        except browser_login.LoginError as e:
            raise HTTPException(status_code=429, detail=str(e)) from e
        log.info("login interactivo abierto", extra={"session": nombre})
        return {"token": token, "estado": ses.estado,
                "ancho": browser_login.ANCHO, "alto": browser_login.ALTO}

    @app.get("/api/browser-login/{token}/frame")
    async def browser_login_frame(token: str, request: Request, desde: int = 0):
        """La última foto del navegador remoto. La UI la pide en bucle.

        `desde` es el número del último cuadro que ya tiene el cliente: si la pantalla no
        cambió desde entonces, se devuelve 204 sin cuerpo. En una pantalla quieta (que es la
        mayor parte del tiempo mientras leés un formulario) el tráfico baja a cero."""
        from ..net import browser_login
        dueno = _login_ident(request)
        ses = browser_login.obtener(token, dueno)
        if ses is None:
            raise HTTPException(status_code=404, detail="Esa ventana de login no existe.")
        cab = {"Cache-Control": "no-store", "X-Login-Estado": ses.estado,
               "X-Login-Seq": str(ses.seq), "X-Login-Url": ses.url_actual[:400]}
        if ses.seq and desde >= ses.seq:
            return Response(status_code=204, headers=cab)   # nada nuevo que mandar
        img = ses.frame
        if not img:
            # Todavía no hay primer frame (el navegador está arrancando).
            raise HTTPException(status_code=202, detail=ses.error or "arrancando")
        return Response(content=img, media_type="image/jpeg", headers=cab)

    @app.post("/api/browser-login/{token}/event")
    async def browser_login_event(token: str, request: Request):
        """Reinyecta un click/tecla/scroll en el navegador remoto."""
        from ..net import browser_login
        dueno = _login_ident(request)
        ses = browser_login.obtener(token, dueno)
        if ses is None:
            raise HTTPException(status_code=404, detail="Esa ventana de login no existe.")
        try:
            cmd = await request.json()
        except Exception:  # noqa: BLE001
            cmd = {}
        if cmd.get("tipo") == "guardar":     # guardar tiene su propio endpoint
            raise HTTPException(status_code=400, detail="Usá /save para guardar.")
        try:
            ses.enviar(cmd)
        except browser_login.LoginError as e:
            raise HTTPException(status_code=409, detail=str(e)) from e
        return {"ok": True, "estado": ses.estado}

    @app.post("/api/browser-login/{token}/save")
    async def browser_login_save(token: str, request: Request):
        """Guarda la sesión ya logueada y cierra el navegador."""
        from ..net import browser_login
        dueno = _login_ident(request)
        ses = browser_login.obtener(token, dueno)
        if ses is None:
            raise HTTPException(status_code=404, detail="Esa ventana de login no existe.")
        import anyio
        ok = await anyio.to_thread.run_sync(ses.guardar)   # bloquea hasta ~6s: al threadpool
        browser_login.cerrar(token, dueno)
        if not ok:
            raise HTTPException(status_code=500,
                                detail=ses.error or "No se pudo guardar la sesión.")
        return {"ok": True, "session": ses.nombre}

    @app.delete("/api/browser-login/{token}")
    async def browser_login_close(token: str, request: Request):
        from ..net import browser_login
        dueno = _login_ident(request)
        return {"ok": browser_login.cerrar(token, dueno)}


def registrar_vnc(app: FastAPI, ctx: Contexto) -> None:
    settings = ctx.settings
    _login_ident = ctx.login_ident
    _login_store = ctx.login_store

    # --- Modo VNC: el escritorio del server (popups, pestañas) --------------------
    # Archivos del cliente noVNC (los trae el paquete `novnc` de Debian). Se montan solo si
    # estan: sin ellos el modo VNC no se ofrece y el liviano anda igual.
    for _novnc_dir in ("/usr/share/novnc", "/usr/share/webapps/novnc"):
        import os as _os
        if _os.path.isdir(_novnc_dir):
            from fastapi.staticfiles import StaticFiles
            app.mount("/novnc", StaticFiles(directory=_novnc_dir, html=True), name="novnc")
            break

    @app.get("/api/browser-login/vnc/available")
    async def vnc_available(request: Request):
        """¿La imagen trae Xvfb/x11vnc? La UI lo usa para ofrecer o no el modo pesado."""
        _login_ident(request)
        from ..net import browser_vnc
        ok, motivo = browser_vnc.disponible()
        return {"ok": ok, "motivo": motivo}

    @app.post("/api/browser-login/vnc/start")
    async def vnc_start(request: Request):
        """Levanta pantalla virtual + VNC + Chromium con ventana, y devuelve por dónde verlo."""
        from ..net import browser_vnc
        dueno = _login_ident(request)
        try:
            body = await request.json()
        except Exception:  # noqa: BLE001
            body = {}
        url = (body.get("url") or "").strip()
        nombre = (body.get("session") or "").strip()[:64]
        if not url or not nombre:
            raise HTTPException(status_code=400, detail="Faltan `url` y `session` (el nombre).")
        try:
            token, ses = browser_vnc.abrir(
                url, nombre=nombre, dueno=dueno, store=_login_store(),
                proxy=(body.get("proxy") or "").strip() or settings.yt_proxy,
                allow_private=settings.allow_private_targets, locale=settings.browser_locale,
            )
        except browser_vnc.VncError as e:
            raise HTTPException(status_code=429, detail=str(e)) from e
        return {"token": token, "estado": ses.estado,
                "ancho": browser_vnc.ANCHO, "alto": browser_vnc.ALTO}

    @app.get("/api/browser-login/vnc/{token}/status")
    async def vnc_status(token: str, request: Request):
        from ..net import browser_vnc
        dueno = _login_ident(request)
        ses = browser_vnc.obtener(token, dueno)
        if ses is None:
            raise HTTPException(status_code=404, detail="Esa ventana VNC no existe.")
        return {"estado": ses.estado, "error": ses.error}

    @app.post("/api/browser-login/vnc/{token}/save")
    async def vnc_save(token: str, request: Request):
        from ..net import browser_vnc
        dueno = _login_ident(request)
        ses = browser_vnc.obtener(token, dueno)
        if ses is None:
            raise HTTPException(status_code=404, detail="Esa ventana VNC no existe.")
        import anyio
        ok = await anyio.to_thread.run_sync(ses.guardar)
        browser_vnc.cerrar(token, dueno)
        if not ok:
            raise HTTPException(status_code=500, detail=ses.error or "No se pudo guardar.")
        return {"ok": True, "session": ses.nombre}

    @app.delete("/api/browser-login/vnc/{token}")
    async def vnc_close(token: str, request: Request):
        from ..net import browser_vnc
        dueno = _login_ident(request)
        return {"ok": browser_vnc.cerrar(token, dueno)}

    @app.websocket("/api/browser-login/vnc/{token}/ws")
    async def vnc_ws(websocket: WebSocket, token: str):
        """Puente WebSocket ↔ el x11vnc local. Es lo que hace websockify, pero acá adentro.

        Así el VNC no necesita un puerto propio expuesto (ni tocar el deploy de EasyPanel):
        viaja por el mismo dominio y la misma cookie de sesión que el resto de la API. El
        x11vnc escucha solo en 127.0.0.1, así que este puente es la ÚNICA puerta, y exige
        sesión + rol antes de tender el túnel."""
        import anyio

        from ..net import browser_vnc

        # Auth: el WebSocket no pasa por las dependencias HTTP, hay que validarlo a mano.
        role, jti = auth.identity_from_request(websocket)
        if role is None or not auth.caps_for(role).get("capture"):
            await websocket.close(code=1008)
            return
        if browser_vnc.obtener(token, str(jti or role)) is None:
            await websocket.close(code=1008)
            return

        # Subprotocolo: SOLO se devuelve si el cliente pidio uno. noVNC moderno abre el
        # WebSocket con la lista VACIA; si el server igual contesta "binary", el navegador ve
        # un subprotocolo que nunca pidio y CORTA la conexion ("connection is closed").
        _pedidos = [x.strip() for x in
                    (websocket.headers.get("sec-websocket-protocol") or "").split(",") if x.strip()]
        await websocket.accept(subprotocol=(_pedidos[0] if _pedidos else None))
        try:
            stream = await anyio.connect_tcp("127.0.0.1", browser_vnc.VNC_PORT)
        except OSError:
            await websocket.close(code=1011)
            return

        async def del_vnc_al_navegador():
            try:
                async for chunk in stream:
                    await websocket.send_bytes(chunk)
            except Exception:  # noqa: BLE001 — se cortó una punta: cerramos las dos
                pass

        async def del_navegador_al_vnc():
            try:
                while True:
                    # receive() y no receive_bytes(): si un cliente manda un marco de TEXTO,
                    # receive_bytes lanza y se cortaria la sesion entera por nada.
                    msg = await websocket.receive()
                    if msg.get("type") == "websocket.disconnect":
                        break
                    dato = msg.get("bytes")
                    if dato is None and msg.get("text") is not None:
                        dato = msg["text"].encode("latin-1", errors="ignore")
                    if dato:
                        await stream.send(dato)
            except Exception:  # noqa: BLE001
                pass

        try:
            async with anyio.create_task_group() as tg:
                tg.start_soon(del_vnc_al_navegador)
                tg.start_soon(del_navegador_al_vnc)
        finally:
            await stream.aclose()
