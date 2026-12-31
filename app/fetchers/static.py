"""Tier 0 — fetch estático con httpx. El escalón más barato. Ver ADR-006.

Sin browser, sin JS: pide el HTML crudo. Soporta proxy (lo elige el pool por
intento) y detecta señales de bloqueo/CAPTCHA para que el router escale. Defensa
SSRF en cada salto (anti DNS rebinding), tope de bytes, timeout y máx de redirects.
"""
from __future__ import annotations

import httpx

from ..net import captcha
from ..net.identidad import ua_http
from ..security.ssrf import (
    SSRFError,
    guarded_client,
    resolve_and_validate,
    validate_scheme_and_host,
)
from .base import (
    BlockedError,
    CaptchaError,
    FetchContext,
    FetchError,
    FetchResult,
    TierError,
    cookies_para,
)

# Umbral de cuerpo mínimo para 200 sospechosos de soft-block (tier 0 ve poco JS).
_MIN_OK_BODY = 64


def _falla_de_red(e: httpx.HTTPError, mensaje: str) -> FetchError:
    """¿Puede andar con otro tier? Un corte a mitad de camino o un TLS rechazado, sí: es como
    contestan varios anti-bot. Un puerto cerrado, un servidor que ni acepta la conexión o un
    proxy caído van a fallar igual con cualquiera."""
    mensaje = f"{mensaje}: {type(e).__name__}."
    if isinstance(e, (httpx.ConnectTimeout, httpx.ProxyError)) or "refused" in str(e).lower():
        return FetchError(mensaje)
    return TierError(mensaje)


def _enforce_byte_cap(response: httpx.Response, max_bytes: int) -> bytes:
    chunks: list[bytes] = []
    total = 0
    for chunk in response.iter_bytes():
        total += len(chunk)
        if total > max_bytes:
            response.close()
            raise FetchError(f"El recurso supera el límite de {max_bytes} bytes.")
        chunks.append(chunk)
    return b"".join(chunks)


class StaticFetcher:
    """tier 0. Siempre disponible: httpx es dependencia base."""

    tier = 0
    name = "static"

    def available(self) -> bool:
        return True

    def fetch(self, url: str, ctx: FetchContext) -> FetchResult:
        resolve_and_validate(url, allow_private=ctx.allow_private)  # falla cerrado pre-red

        headers = {"User-Agent": ctx.user_agent or ua_http(),
                   "Accept-Encoding": "gzip, deflate", **ctx.headers}
        current = url
        client_kwargs = dict(
            follow_redirects=False,
            timeout=ctx.timeout_s,
            headers=headers,
            limits=httpx.Limits(max_connections=4),
        )

        # guarded_client pinea la IP validada (anti DNS-rebinding) cuando no hay proxy.
        with guarded_client(allow_private=ctx.allow_private, proxy=ctx.proxy, **client_kwargs) as client:
            for _hop in range(ctx.max_redirects + 1):
                cookies = cookies_para(current, url, ctx.cookies)
                extra = ({"Cookie": "; ".join(f"{k}={v}" for k, v in cookies.items())}
                         if cookies else None)
                try:
                    with client.stream("GET", current, headers=extra) as resp:
                        if resp.is_redirect:
                            location = resp.headers.get("location")
                            if not location:
                                raise FetchError("Redirect sin header Location.")
                            nxt = str(httpx.URL(current).join(location))
                            validate_scheme_and_host(nxt)
                            resolve_and_validate(nxt, allow_private=ctx.allow_private)
                            current = nxt
                            continue

                        raw = _enforce_byte_cap(resp, ctx.max_bytes)
                        ctype = resp.headers.get("content-type", "")
                        encoding = resp.encoding or "utf-8"
                        try:
                            text = raw.decode(encoding, errors="replace")
                        except (LookupError, UnicodeDecodeError):
                            text = raw.decode("utf-8", errors="replace")

                        # Prevención primero: ¿bloqueo o CAPTCHA? → pedir escalado.
                        klass, signal = captcha.classify(
                            resp.status_code, dict(resp.headers), text,
                            min_content_len=_MIN_OK_BODY,
                        )
                        if klass == "captcha":
                            raise CaptchaError(f"CAPTCHA {signal} en tier 0.", vendor=signal)
                        if klass == "blocked":
                            raise BlockedError(f"Bloqueado en tier 0 ({signal}).", signal=signal)

                        if resp.status_code >= 400:
                            raise FetchError(f"El servidor respondió {resp.status_code}.")

                        # `current` y no `resp.url`: el pin conecta a la IP ya validada, y la
                        # dirección que le sirve al que llama es la del sitio.
                        return FetchResult(
                            url=current,
                            status_code=resp.status_code,
                            content=raw,
                            text=text,
                            content_type=ctype,
                            tier=self.tier,
                            proxy_used=ctx.proxy,
                            headers=dict(resp.headers),
                            meta={"necesita_js": True} if captcha.necesita_js(text, ctype) else {},
                        )
                except SSRFError:
                    raise
                except httpx.HTTPError as e:
                    raise _falla_de_red(e, "Fallo de red al traer la URL") from e

        raise FetchError(f"Demasiados redirects (>{ctx.max_redirects}).")


# ---------------------------------------------------------------------------
# Compat / conveniencia: API funcional de v1, ahora sobre el Fetcher.
# ---------------------------------------------------------------------------
def fetch_post(
    url: str,
    data: dict,
    *,
    timeout_s: float = 25.0,
    max_bytes: int = 10 * 1024 * 1024,
    max_redirects: int = 5,
    allow_private: bool = False,
    cookies: dict | None = None,
    proxy: str | None = None,
    user_agent: str = "",
) -> FetchResult:
    """POST form-urlencoded SSRF-safe (postback ASP.NET / forms). Devuelve FetchResult.

    Sigue los redirects A MANO re-validando CADA salto (igual que el GET): NO se delega
    a httpx con follow_redirects=True, porque eso conectaba a destinos intermedios
    (p.ej. 302 → 169.254.169.254) antes de cualquier chequeo SSRF. Tras 301/302/303 el
    método baja a GET (comportamiento estándar de navegadores y clientes HTTP)."""
    resolve_and_validate(url, allow_private=allow_private)
    headers = {"User-Agent": user_agent or ua_http(),
               "Content-Type": "application/x-www-form-urlencoded"}
    client_kwargs = dict(follow_redirects=False, timeout=timeout_s, headers=headers)

    current = url
    method = "POST"
    try:
        with guarded_client(allow_private=allow_private, proxy=proxy, **client_kwargs) as client:
            for _hop in range(max_redirects + 1):
                # El body solo viaja en el POST inicial; tras un redirect se hace GET sin body.
                propias = cookies_para(current, url, cookies)
                extra = ({"Cookie": "; ".join(f"{k}={v}" for k, v in propias.items())}
                         if propias else None)
                stream = (client.stream("POST", current, data=data, headers=extra)
                          if method == "POST" else client.stream("GET", current, headers=extra))
                with stream as resp:
                    if resp.is_redirect:
                        location = resp.headers.get("location")
                        if not location:
                            raise FetchError("Redirect sin header Location.")
                        nxt = str(httpx.URL(current).join(location))
                        validate_scheme_and_host(nxt)
                        resolve_and_validate(nxt, allow_private=allow_private)  # cada salto
                        current = nxt
                        method = "GET"   # 301/302/303 → GET (no reenviar el form)
                        continue
                    raw = _enforce_byte_cap(resp, max_bytes)
                    enc = resp.encoding or "utf-8"
                    try:
                        text = raw.decode(enc, errors="replace")
                    except (LookupError, UnicodeDecodeError):
                        text = raw.decode("utf-8", errors="replace")
                    return FetchResult(
                        url=str(resp.url), status_code=resp.status_code, content=raw, text=text,
                        content_type=resp.headers.get("content-type", ""), tier=0,
                        proxy_used=proxy, headers=dict(resp.headers),
                    )
    except SSRFError:
        raise
    except httpx.HTTPError as e:
        raise FetchError(f"Fallo de red en POST: {type(e).__name__}.") from e
    raise FetchError(f"Demasiados redirects (>{max_redirects}).")


def fetch_static(
    url: str,
    *,
    timeout_s: float = 20.0,
    max_bytes: int = 10 * 1024 * 1024,
    max_redirects: int = 5,
    allow_private: bool = False,
    user_agent: str | None = None,
    proxy: str | None = None,
) -> FetchResult:
    ctx = FetchContext(
        timeout_s=timeout_s,
        max_bytes=max_bytes,
        max_redirects=max_redirects,
        allow_private=allow_private,
        proxy=proxy,
    )
    if user_agent:
        ctx.user_agent = user_agent
    return StaticFetcher().fetch(url, ctx)
