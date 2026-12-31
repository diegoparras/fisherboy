"""Rutas de redes: datos de Instagram y comentarios de otras plataformas.

- `GET  /api/instagram/comments`  comentarios de un post (sólo rol dios)
- `GET  /api/instagram/follows`   seguidores o seguidos de un perfil (sólo rol dios)
- `POST /api/comments`            comentarios de Reddit/YouTube; X/TikTok, experimental
"""
from __future__ import annotations

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

from ..security import auth, ratelimit
from ..security.ip import ip_del_cliente
from .contexto import Contexto


def registrar(app: FastAPI, ctx: Contexto) -> None:
    settings = ctx.settings
    _queue = ctx.queue
    _download_enabled = ctx.download_enabled

    # --- Datos de Instagram (instaloader): comentarios + seguidores/seguidos -----
    async def _ig_data(request: Request, url: str, fetch_fn, expect_kind: str, **fn_kw):
        role, _ = auth.identity_from_request(request)
        if role is None:
            raise HTTPException(status_code=401, detail="Necesitás iniciar sesión.")
        if role != "dios":   # usa la sesión personal de IG → solo dios
            raise HTTPException(status_code=403, detail="Los datos de Instagram son solo para el rol dios.")
        _download_enabled()
        from ..net import instagram
        if not instagram.instaloader_available():
            raise HTTPException(status_code=503, detail="instaloader no está instalado en el servidor.")
        if not settings.ig_sessionid:
            raise HTTPException(status_code=503,
                                detail="Falta IG_SESSIONID (el cookie de sesión de Instagram) en la config.")
        if instagram.url_kind(url) != expect_kind:
            raise HTTPException(status_code=400,
                                detail=f"La URL no es un {'post' if expect_kind == 'post' else 'perfil'} de Instagram.")
        client_ip = ip_del_cliente(request)
        if not ratelimit.allow(_queue()._r, f"ig:{client_ip}", limit=settings.max_jobs_per_min):
            raise HTTPException(status_code=429, detail="Demasiados pedidos; probá en un minuto.")

        from starlette.concurrency import run_in_threadpool
        try:
            items = await run_in_threadpool(fetch_fn, url, settings.ig_sessionid,
                                            max_items=settings.ig_max_items, **fn_kw)
        except RuntimeError as e:
            raise HTTPException(status_code=502, detail=str(e))
        except Exception as e:  # noqa: BLE001 — instaloader lanza tipos varios
            raise HTTPException(status_code=502,
                                detail=f"Instagram falló: {str(e).splitlines()[0][:160] if str(e) else type(e).__name__}")
        return JSONResponse({"count": len(items), "items": items})

    @app.get("/api/instagram/comments")
    async def ig_comments(request: Request, url: str):
        from ..net import instagram
        return await _ig_data(request, url, instagram.get_comments, "post")

    @app.get("/api/instagram/follows")
    async def ig_follows(request: Request, url: str, which: str = "followers"):
        from ..net import instagram
        which = "followees" if which == "followees" else "followers"
        return await _ig_data(request, url, instagram.get_follows, "profile", which=which)

    @app.post("/api/comments")
    async def comments_ep(request: Request):
        """Comentarios de Reddit/YouTube (confiable) o X/TikTok (experimental, puede fallar).

        Body JSON {url, cookies?}. Las cookies que el usuario cargó en la UI ganan sobre el
        YT_COOKIES del servidor: se escriben a un cookiefile temporal Netscape (secreto efímero,
        se borra al terminar). Si la plataforma pide sesión y no alcanzan, devuelve needs_cookies.
        """
        role, _ = auth.identity_from_request(request)
        if role is None:
            raise HTTPException(status_code=401, detail="Necesitás iniciar sesión.")
        if not auth.caps_for(role).get("capture"):
            raise HTTPException(status_code=403, detail=f"Tu rol '{role}' no habilita traer comentarios.")
        _download_enabled()
        try:
            body = await request.json()
        except Exception:  # noqa: BLE001
            body = {}
        url = (body.get("url") or "").strip()
        raw_cookies = body.get("cookies") or ""
        req_proxy = ctx.proxy_valido(body.get("proxy"), request)   # proxy de la UI (este job) > YT_PROXY del server
        if not url:
            raise HTTPException(status_code=400, detail="Falta la URL.")
        from ..net import comments as cmod
        from ..net import media
        from ..security import cookies as cookmod
        plat = cmod.comment_platform(url)
        if not plat:
            raise HTTPException(status_code=400, detail="Plataforma sin soporte de comentarios.")
        if plat != "reddit" and not media.ytdlp_available():
            raise HTTPException(status_code=503, detail="yt-dlp no está instalado en el servidor.")
        client_ip = ip_del_cliente(request)
        if not ratelimit.allow(_queue()._r, f"cmt:{client_ip}", limit=settings.max_jobs_per_min):
            raise HTTPException(status_code=429, detail="Demasiados pedidos; probá en un minuto.")

        # Cookies de la UI (este job) > YT_COOKIES del server. Cookiefile temporal, se borra abajo.
        import os
        import tempfile
        from urllib.parse import urlsplit
        host = (urlsplit(url).hostname or "").lower()
        dom = ("." + (host[4:] if host.startswith("www.") else host)) if host else ".youtube.com"
        netscape = cookmod.to_netscape(raw_cookies, dom) if raw_cookies else ""
        tmp_cookiefile = ""
        if netscape:
            fd, tmp_cookiefile = tempfile.mkstemp(prefix="fb-cmt-", suffix=".txt")
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(netscape)
        cookiefile = tmp_cookiefile or settings.yt_cookies
        had_cookies = bool(tmp_cookiefile or settings.yt_cookies)
        proxy = req_proxy or settings.yt_proxy   # mismo criterio que la descarga de video

        from starlette.concurrency import run_in_threadpool
        try:
            items = await run_in_threadpool(
                cmod.get_comments, url, max_items=settings.ig_max_items,
                timeout_s=int(settings.fetch_timeout_s),
                proxy=proxy, cookiefile=cookiefile)
        except cmod.CommentsAuthRequired as e:
            # La plataforma pide sesión: el front muestra el modal de cookies (distinto si ya
            # había cookies cargadas → entonces están vencidas/inválidas).
            return JSONResponse(status_code=422, content={
                "needs_cookies": True, "had_cookies": had_cookies,
                "platform": plat, "detail": str(e)})
        except Exception as e:  # noqa: BLE001
            reason = str(e).splitlines()[0][:160] if str(e) else type(e).__name__
            raise HTTPException(status_code=502, detail=f"No se pudieron traer los comentarios: {reason}")
        finally:
            if tmp_cookiefile:
                try:
                    os.unlink(tmp_cookiefile)
                except OSError:
                    pass
        return JSONResponse({"count": len(items), "items": items, "platform": plat,
                             "experimental": plat in cmod.EXPERIMENTAL})
