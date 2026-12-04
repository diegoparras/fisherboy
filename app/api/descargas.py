"""Rutas de descargas y medios: bajar archivos, video y galerías a través de Fisherboy.

- `POST /api/proxy/test`                        prueba un proxy (IP de salida y latencia)
- `GET  /api/download`                          baja un archivo remoto (stream)
- `POST /api/download/zip`                      varios archivos en un ZIP
- `GET  /api/download/pot/health`               ¿vive el proveedor de PO tokens?
- `POST /api/download/video`                    arranca la descarga de un video o su audio
- `GET  /api/download/video/progress/{token}`   avance de esa descarga
- `GET  /api/download/video/file/{token}`       el archivo ya bajado
- `GET  /api/download/gallery`                  galería de imágenes en un ZIP
- `POST /api/cookies/from-browser`              cookies del navegador local (sólo standalone)

Son tres funciones y no una porque `create_app` las registra en tres momentos distintos, para
no mover el orden de las rutas (ver el comentario de allá).
"""
from __future__ import annotations

import uuid

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from ..security import auth, ratelimit
from ..security.ssrf import SSRFError, validate_proxy_url
from .contexto import Contexto


class ProxyTestRequest(BaseModel):
    proxy: str


class DownloadZipRequest(BaseModel):
    urls: list[str]
    name: str | None = None


def registrar_archivos(app: FastAPI, ctx: Contexto) -> None:
    settings = ctx.settings
    _queue = ctx.queue
    _download_enabled = ctx.download_enabled

    @app.post("/api/proxy/test")
    async def proxy_test(req: ProxyTestRequest, request: Request):
        """Prueba un proxy: rutea una request por él y devuelve la IP de salida + latencia.

        Da feedback inmediato en la UI antes de correr un job. Gateado al rol que habilita
        proxy (ángel/dios), rate-limited, y el proxy se valida contra la denylist SSRF.
        El destino de prueba es FIJO (echo de IP), no controlado por el usuario.
        """
        role, _ = auth.identity_from_request(request)
        if role is None:
            raise HTTPException(status_code=401, detail="Necesitás iniciar sesión.")
        if not auth.caps_for(role).get("proxy"):
            raise HTTPException(status_code=403, detail=f"Tu rol '{role}' no habilita usar proxy.")
        client_ip = request.client.host if request.client else "?"
        if not ratelimit.allow(_queue()._r, f"proxytest:{client_ip}", limit=settings.max_jobs_per_min):
            raise HTTPException(status_code=429, detail="Demasiadas pruebas; probá en un minuto.")
        try:
            validate_proxy_url(req.proxy, allow_private=settings.allow_private_targets)
        except SSRFError as e:
            raise HTTPException(status_code=400, detail=f"proxy inválido: {e}")

        import time as _time

        import httpx

        def _egress_ip() -> str:
            """IP de salida REAL (sin proxy), para sugerirle al usuario qué autorizar."""
            try:
                rr = httpx.get("http://ip-api.com/json/?fields=query", timeout=6.0)
                return (rr.json() or {}).get("query", "")
            except Exception:  # noqa: BLE001
                return ""

        # Echo de IP a través del proxy (destino fijo y seguro). ip-api da IP + país.
        t0 = _time.monotonic()
        try:
            with httpx.Client(proxy=req.proxy, timeout=12.0, follow_redirects=False) as c:
                r = c.get("http://ip-api.com/json/?fields=status,country,countryCode,query")
                ms = int((_time.monotonic() - t0) * 1000)
                data = {}
                try:
                    data = r.json()
                except Exception:  # noqa: BLE001
                    data = {}
                ip = data.get("query") or ""
                if not ip:  # fallback: solo IP, por HTTPS
                    rr = c.get("https://api.ipify.org?format=json")
                    try:
                        ip = (rr.json() or {}).get("ip", "")
                    except Exception:  # noqa: BLE001
                        ip = ""
                if not ip:
                    return {"ok": False, "error": "el proxy respondió pero no se pudo leer la IP de salida"}
                return {"ok": True, "ip": ip, "country": data.get("country", ""),
                        "country_code": data.get("countryCode", ""), "ms": ms}
        except httpx.ProxyError:
            return {"ok": False, "kind": "auth",
                    "error": "el proxy rechazó la autenticación — revisá usuario y clave."}
        except (httpx.ConnectError, httpx.ConnectTimeout):
            # El proxy no contesta a nivel TCP: caído, puerto mal, o (lo más común) tu IP
            # no está autorizada. Muchos proveedores (InstantProxies, etc.) usan whitelist de IP.
            return {"ok": False, "kind": "noconnect", "your_ip": _egress_ip(),
                    "error": "no conecta con el proxy (timeout). Si tu proveedor autoriza por IP, "
                             "habilitá tu IP de salida:"}
        except httpx.HTTPError as e:
            return {"ok": False, "error": f"falló por el proxy ({type(e).__name__})"}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": f"falló la prueba ({type(e).__name__})"}

    # --- Descarga de archivos vía Fisherboy (proxy stream) ----------------------
    @app.get("/api/download")
    async def download(request: Request, url: str):
        """Baja un archivo remoto a través de Fisherboy (stream SSRF-seguro, tope de tamaño).

        Útil para hotlink-protection o para usar el egress del server. Gateado a sesión
        y rate-limited. La URL se valida contra la denylist SSRF en cada salto."""
        role, _ = auth.identity_from_request(request)
        if role is None:
            raise HTTPException(status_code=401, detail="Necesitás iniciar sesión.")
        _download_enabled()
        client_ip = request.client.host if request.client else "?"
        if not ratelimit.allow(_queue()._r, f"dl:{client_ip}", limit=settings.max_jobs_per_min):
            raise HTTPException(status_code=429, detail="Demasiadas descargas; probá en un minuto.")

        from ..fetchers.base import FetchError
        from ..net.download import open_stream, safe_filename
        from ..security.ssrf import SSRFError
        try:
            dl_client, resp = open_stream(url, allow_private=settings.allow_private_targets,
                                          timeout_s=settings.fetch_timeout_s)
        except SSRFError as e:
            raise HTTPException(status_code=400, detail=f"URL no permitida: {e}")
        except FetchError as e:
            raise HTTPException(status_code=502, detail=str(e))

        ctype = resp.headers.get("content-type", "application/octet-stream")
        clen = resp.headers.get("content-length")
        if clen and clen.isdigit() and int(clen) > settings.download_max_bytes:
            resp.close()
            dl_client.close()
            raise HTTPException(status_code=413,
                                detail=f"El archivo supera el límite de {settings.download_max_bytes} bytes.")
        fname = safe_filename(url, resp.headers.get("content-disposition", ""), ctype)
        cap = settings.download_max_bytes

        def _gen():
            total = 0
            try:
                for chunk in resp.iter_bytes():
                    total += len(chunk)
                    if total > cap:
                        break   # corta el stream si excede el tope (sin content-length previo)
                    yield chunk
            finally:
                resp.close()
                dl_client.close()

        from urllib.parse import quote
        disp = f"attachment; filename*=UTF-8''{quote(fname)}"
        return StreamingResponse(_gen(), media_type=ctype, headers={"Content-Disposition": disp})

    @app.post("/api/download/zip")
    async def download_zip(req: DownloadZipRequest, request: Request):
        """Empaqueta varios archivos remotos en un ZIP (a memoria, con tope total)."""
        role, _ = auth.identity_from_request(request)
        if role is None:
            raise HTTPException(status_code=401, detail="Necesitás iniciar sesión.")
        _download_enabled()
        client_ip = request.client.host if request.client else "?"
        if not ratelimit.allow(_queue()._r, f"dlzip:{client_ip}", limit=settings.max_jobs_per_min):
            raise HTTPException(status_code=429, detail="Demasiadas descargas; probá en un minuto.")
        urls = [u for u in (req.urls or []) if isinstance(u, str) and u.strip()][:100]
        if not urls:
            raise HTTPException(status_code=400, detail="No hay URLs para empaquetar.")

        import io
        import zipfile

        from ..fetchers.base import FetchError
        from ..net.download import fetch_bytes
        from ..security.ssrf import SSRFError

        buf = io.BytesIO()
        budget = settings.download_max_bytes
        used = 0
        added = 0
        seen_names: set[str] = set()
        errors: list[str] = []
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            for u in urls:
                remaining = budget - used
                if remaining <= 0:
                    errors.append("tope total alcanzado")
                    break
                try:
                    data, name, _ct = fetch_bytes(
                        u, max_bytes=remaining,
                        allow_private=settings.allow_private_targets,
                        timeout_s=settings.fetch_timeout_s)
                except (SSRFError, FetchError) as e:
                    errors.append(f"{u}: {e}")
                    continue
                used += len(data)
                base = name or "archivo"
                final = base
                i = 1
                while final in seen_names:   # evita colisiones de nombre en el zip
                    stem, dot, ext = base.rpartition(".")
                    final = f"{stem}_{i}.{ext}" if dot else f"{base}_{i}"
                    i += 1
                seen_names.add(final)
                zf.writestr(final, data)
                added += 1
            if added == 0:
                raise HTTPException(status_code=502,
                                    detail="No se pudo bajar ningún archivo. " + (errors[0] if errors else ""))
        buf.seek(0)
        headers = {"Content-Disposition": "attachment; filename=fisherboy-archivos.zip"}
        return StreamingResponse(iter([buf.getvalue()]), media_type="application/zip", headers=headers)


def registrar_medios(app: FastAPI, ctx: Contexto) -> None:
    settings = ctx.settings
    _queue = ctx.queue
    _download_enabled = ctx.download_enabled

    @app.get("/api/download/pot/health")
    async def download_pot_health(request: Request):
        """¿El proveedor de PO tokens (bgutil) está vivo y habla el mismo idioma que la imagen?

        Sin PO token YouTube no entrega formatos, así que este es el primer lugar donde mirar
        cuando una descarga falla. Devuelve {ok, server, plugin, mismatch, error}: `mismatch`
        avisa que el sidecar y el plugin quedaron en majors distintas (se despliegan por
        separado) — se arregla redeployando, no fijando versiones."""
        role, _ = auth.identity_from_request(request)
        if role is None:
            raise HTTPException(status_code=401, detail="Necesitás iniciar sesión.")
        if not auth.caps_for(role).get("capture"):
            raise HTTPException(status_code=403, detail="Sin permiso.")
        import anyio

        from ..net import media
        # pot_probe hace una llamada HTTP bloqueante: al threadpool, para no frenar el loop.
        return await anyio.to_thread.run_sync(media.pot_probe, settings.yt_pot_url)

    @app.post("/api/download/video")
    async def download_video(request: Request):
        """Baja un video (mp4) o solo el audio (mp3) de YouTube/Vimeo/etc. con yt-dlp.

        Body JSON {url, quality?, audio?, cookies?, proxy?}. Las cookies y el proxy que el
        usuario cargó en la UI (este job) GANAN sobre YT_COOKIES/YT_PROXY del server: las
        cookies se escriben a un cookiefile temporal Netscape (secreto efímero, se borra al
        terminar). `quality`: 'best' o altura ('1080','720','480','360'), capada a
        VIDEO_MAX_HEIGHT. `audio=true`: solo audio (mp3 si hay ffmpeg, si no nativo).
        Gateado a rol con capacidad (ángel/dios), rate-limited, y la URL se restringe a
        plataformas conocidas (no es un proxy genérico). Tope de tamaño por formato.
        Si YouTube/la plataforma exige sesión (IP bloqueada) devuelve 422 needs_cookies en
        vez de un 502 (que el gateway se come y deja el error ilegible)."""
        role, _ = auth.identity_from_request(request)
        if role is None:
            raise HTTPException(status_code=401, detail="Necesitás iniciar sesión.")
        if not auth.caps_for(role).get("capture"):   # ángel/dios (operación cara)
            raise HTTPException(status_code=403, detail=f"Tu rol '{role}' no habilita descargar video.")
        _download_enabled()
        try:
            body = await request.json()
        except Exception:  # noqa: BLE001
            body = {}
        url = (body.get("url") or "").strip()
        quality = body.get("quality") or "best"
        audio = bool(body.get("audio"))
        raw_cookies = body.get("cookies") or ""
        req_proxy = ctx.proxy_valido(body.get("proxy"))
        from ..net import media
        if not url:
            raise HTTPException(status_code=400, detail="Falta la URL.")
        if not media.ytdlp_available():
            raise HTTPException(status_code=503, detail="yt-dlp no está instalado en el servidor.")
        if not media.host_allowed(url):
            raise HTTPException(status_code=400,
                                detail="Solo se pueden bajar videos de plataformas conocidas (YouTube, Vimeo, etc.).")
        client_ip = request.client.host if request.client else "?"
        if not ratelimit.allow(_queue()._r, f"dlvid:{client_ip}", limit=settings.max_jobs_per_min):
            raise HTTPException(status_code=429, detail="Demasiadas descargas; probá en un minuto.")

        import json
        import mimetypes
        import os
        import shutil
        import tempfile
        import threading
        from urllib.parse import urlsplit

        from ..security import cookies as cookmod

        quality = quality if quality in media.QUALITIES else "best"

        # Cookies de la UI (este job) > YT_COOKIES del server. Cookiefile temporal Netscape,
        # se borra al terminar. El proxy de la UI gana sobre YT_PROXY del server.
        host = (urlsplit(url).hostname or "").lower()
        dom = ("." + (host[4:] if host.startswith("www.") else host)) if host else ".youtube.com"
        netscape = cookmod.to_netscape(raw_cookies, dom) if raw_cookies else ""
        # Puente con el login interactivo (ADR-013): si el job nombra una sesion de browser, sus
        # cookies valen tambien para bajar video. Es lo que cierra el circulo de YouTube: te
        # logueas UNA vez en pantalla y las descargas andan, sin exportar cookies a mano.
        # Las pegadas a mano ganan (son mas explicitas); la sesion es el fallback comodo.
        if not netscape:
            _sess = (body.get("session") or "").strip()[:64]
            if _sess:
                from ..fetchers.session_store import BrowserSessionStore
                _dueno = auth.dueno_de(request)      # el mismo que la guardó en pantalla
                _estado = BrowserSessionStore(
                    _queue()._r, ttl_s=settings.browser_session_ttl_s).load(_dueno, _sess)                     if _dueno else None
                netscape = cookmod.storage_state_to_netscape(_estado)
        tmp_cookiefile = ""
        if netscape:
            fd, tmp_cookiefile = tempfile.mkstemp(prefix="fb-vid-", suffix=".txt")
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(netscape)
        cookiefile = tmp_cookiefile or settings.yt_cookies
        had_cookies = bool(tmp_cookiefile or settings.yt_cookies)
        proxy = req_proxy or settings.yt_proxy

        # La descarga corre en background; el progreso vive en Redis bajo un token efímero.
        token = uuid.uuid4().hex
        prog_key = f"fbdl:{token}"
        r = _queue()._r

        def _set(d):
            try:
                r.set(prog_key, json.dumps(d), ex=900)   # best-effort; 15 min de TTL
            except Exception:  # noqa: BLE001
                pass

        _set({"status": "downloading", "percent": 0})

        def _hook(d):   # yt-dlp lo llama por fragmento/archivo (corre en el threadpool)
            st = d.get("status")
            if st == "downloading":
                total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                done = d.get("downloaded_bytes") or 0
                if total:
                    pct = int(done * 100 / total)
                elif d.get("fragment_count"):
                    pct = int((d.get("fragment_index") or 0) * 100 / d["fragment_count"])
                else:
                    pct = 0
                _set({"status": "downloading", "percent": min(99, max(1, pct)), "downloaded": done, "total": total})
            elif st == "finished":
                _set({"status": "procesando", "percent": 99})   # muxeo/conversión sin hook

        tmpdir = tempfile.mkdtemp(prefix="fbvid_")

        # Corre en un thread daemon (independiente del event loop): la descarga es bloqueante
        # y larga; el cliente sigue el avance por /progress y baja el archivo por /file.
        def _run_sync():
            try:
                path, name = media.download_video(
                    url, tmpdir=tmpdir,
                    max_bytes=settings.download_max_bytes, max_height=settings.video_max_height,
                    quality=quality, audio_only=audio,
                    proxy=proxy, cookiefile=cookiefile, pot_url=settings.yt_pot_url,
                    timeout_s=int(settings.fetch_timeout_s), progress_hook=_hook,
                )
                ctype = mimetypes.guess_type(name)[0] or ("audio/mpeg" if audio else "video/mp4")
                _set({"status": "done", "percent": 100, "name": name, "path": path, "ctype": ctype})
            except Exception as e:  # noqa: BLE001 — yt-dlp lanza tipos varios
                shutil.rmtree(tmpdir, ignore_errors=True)
                reason = str(e).splitlines()[0][:400] if str(e) else type(e).__name__
                # Anti-bot / pide sesión → el front muestra el modal de cookies (distinto si ya
                # había cookies cargadas → entonces están vencidas/inválidas).
                if media.is_auth_required(reason):
                    _set({"status": "error", "needs_cookies": True, "had_cookies": had_cookies, "error": reason})
                else:
                    _set({"status": "error", "error": f"No se pudo bajar: {reason}"})
            finally:
                if tmp_cookiefile:
                    try:
                        os.unlink(tmp_cookiefile)
                    except OSError:
                        pass

        threading.Thread(target=_run_sync, daemon=True).start()
        return {"token": token}

    @app.get("/api/download/video/progress/{token}")
    async def download_video_progress(token: str, request: Request):
        """Avance de una descarga: {status, percent, …}. status: downloading|procesando|done|error."""
        import json
        role, _ = auth.identity_from_request(request)
        if role is None:
            raise HTTPException(status_code=401, detail="Necesitás iniciar sesión.")
        raw = _queue()._r.get(f"fbdl:{token}")
        if not raw:
            raise HTTPException(status_code=404, detail="Descarga no encontrada o expirada.")
        try:
            data = json.loads(raw)
        except Exception:  # noqa: BLE001
            data = {"status": "error", "error": "estado ilegible"}
        data.pop("path", None)   # el path del server no se expone al cliente
        return data

    @app.get("/api/download/video/file/{token}")
    async def download_video_file(token: str, request: Request):
        """Sirve el archivo ya bajado (descarga nativa del navegador) y limpia al terminar."""
        import json
        import os
        import shutil
        from urllib.parse import quote
        role, _ = auth.identity_from_request(request)
        if role is None:
            raise HTTPException(status_code=401, detail="Necesitás iniciar sesión.")
        if not auth.caps_for(role).get("capture"):
            raise HTTPException(status_code=403, detail="Sin permiso.")
        prog_key = f"fbdl:{token}"
        r = _queue()._r
        raw = r.get(prog_key)
        if not raw:
            raise HTTPException(status_code=404, detail="Descarga no encontrada o expirada.")
        data = json.loads(raw)
        if data.get("status") != "done":
            raise HTTPException(status_code=409, detail="La descarga todavía no terminó.")
        path = data.get("path")
        name = data.get("name") or "video.mp4"
        ctype = data.get("ctype") or "application/octet-stream"
        if not path or not os.path.isfile(path):
            raise HTTPException(status_code=404, detail="El archivo ya no está disponible.")
        tmpdir = os.path.dirname(path)

        def _gen():
            try:
                with open(path, "rb") as fh:
                    while True:
                        chunk = fh.read(65536)
                        if not chunk:
                            break
                        yield chunk
            finally:
                shutil.rmtree(tmpdir, ignore_errors=True)
                try:
                    r.delete(prog_key)
                except Exception:  # noqa: BLE001
                    pass

        disp = f"attachment; filename*=UTF-8''{quote(name)}"
        return StreamingResponse(_gen(), media_type=ctype, headers={"Content-Disposition": disp})

    @app.get("/api/download/gallery")
    async def download_gallery(request: Request, url: str):
        """Baja las imágenes/galería de Instagram/X/Reddit/etc. con gallery-dl → ZIP.

        Gemelo del de video. Gateado a rol con capacidad (ángel/dios), rate-limited, y la
        URL se restringe a plataformas conocidas. Tope de cantidad y de bytes total."""
        role, _ = auth.identity_from_request(request)
        if role is None:
            raise HTTPException(status_code=401, detail="Necesitás iniciar sesión.")
        if not auth.caps_for(role).get("capture"):   # ángel/dios
            raise HTTPException(status_code=403, detail=f"Tu rol '{role}' no habilita descargar galerías.")
        _download_enabled()
        from ..net import gallery
        if not gallery.gallerydl_available():
            raise HTTPException(status_code=503, detail="gallery-dl no está instalado en el servidor.")
        if not gallery.gallery_host_allowed(url):
            raise HTTPException(status_code=400,
                                detail="Solo se pueden bajar galerías de plataformas conocidas (Instagram, X, Reddit, etc.).")
        client_ip = request.client.host if request.client else "?"
        if not ratelimit.allow(_queue()._r, f"dlgal:{client_ip}", limit=settings.max_jobs_per_min):
            raise HTTPException(status_code=429, detail="Demasiadas descargas; probá en un minuto.")

        import io
        import os
        import shutil
        import tempfile
        import zipfile

        from starlette.concurrency import run_in_threadpool

        tmpdir = tempfile.mkdtemp(prefix="fbgal_")
        try:
            files = await run_in_threadpool(
                gallery.download_gallery, url, tmpdir=tmpdir, max_files=50,
                proxy=settings.yt_proxy, cookiefile=settings.yt_cookies,
                timeout_s=max(60, int(settings.fetch_timeout_s) * 6),
            )
            buf = io.BytesIO()
            budget = settings.download_max_bytes
            used = 0
            seen: set[str] = set()
            with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
                for fp in files:
                    size = os.path.getsize(fp)
                    if used + size > budget:
                        break
                    used += size
                    base = os.path.basename(fp)
                    final, i = base, 1
                    while final in seen:
                        stem, dot, ext = base.rpartition(".")
                        final = f"{stem}_{i}.{ext}" if dot else f"{base}_{i}"
                        i += 1
                    seen.add(final)
                    zf.write(fp, final)
            payload = buf.getvalue()
        except RuntimeError as e:
            raise HTTPException(status_code=502, detail=f"No se pudo bajar la galería: {e}")
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)

        return StreamingResponse(iter([payload]), media_type="application/zip",
                                 headers={"Content-Disposition": "attachment; filename=fisherboy-galeria.zip"})


def registrar_cookies(app: FastAPI, ctx: Contexto) -> None:
    settings = ctx.settings

    @app.post("/api/cookies/from-browser")
    async def cookies_from_browser(request: Request):
        """Lee las cookies del navegador LOCAL (Chrome/Firefox/Edge/Brave) para un dominio y las
        devuelve en formato header (`k=v; k2=v2`) para cargarlas en la cajita de cookies.

        OJO: lee el navegador de la MÁQUINA DONDE CORRE el server. Solo sirve en standalone en
        tu propia máquina; en un server remoto no tiene tu navegador. Gateado a rol dios."""
        role, _ = auth.identity_from_request(request)
        if role != "dios":
            raise HTTPException(status_code=403, detail="Leer cookies del navegador es solo para el rol dios.")
        if settings.app_mode.value != "standalone":
            raise HTTPException(status_code=400,
                                detail="Solo en modo standalone (Fisherboy en tu máquina). En el server remoto, exportá un cookies.txt e importalo.")
        try:
            body = await request.json()
        except Exception:  # noqa: BLE001
            body = {}
        browser = (body.get("browser") or "chrome").strip().lower()
        domain = (body.get("domain") or "youtube.com").strip().lower()
        from ..security import browser_cookies as bc
        if not bc.available():
            return {"ok": False, "reason": "El lector de cookies del navegador no está instalado en este server."}
        from starlette.concurrency import run_in_threadpool
        jar = await run_in_threadpool(bc.read_cookies, domain, browser)
        if not jar:
            return {"ok": False, "reason": f"No pude leer cookies de {browser} para {domain}. "
                    "Probá cerrar el navegador (el store puede estar bloqueado) o exportá un cookies.txt e importalo."}
        header = "; ".join(f"{k}={v}" for k, v in jar.items())
        return {"ok": True, "count": len(jar), "domain": domain, "browser": browser, "cookies": header}
