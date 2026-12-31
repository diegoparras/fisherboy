"""Tier 1 — fetch con fingerprint TLS realista (curl_cffi). Ver ADR-006.

Muchos sitios bloquean por JA3/JA4: el handshake TLS de httpx/requests no se parece
al de un Chrome real, y el WAF lo cachetea sin siquiera mirar el User-Agent.
curl_cffi impersona el TLS de navegadores reales (`impersonate="chrome"`), lo que
pasa la mayoría de esos filtros sin pagar el costo de un browser.

Los redirects se siguen a mano, como en el tier 0: cada salto se valida ANTES de conectar
(si no, un 302 a la red interna llega igual, aunque después se descarte la respuesta) y se
conecta a la IP ya validada.

Sin JS todavía: si el sitio exige render, escala a tier 2/3. Import perezoso: si
curl_cffi no está instalado, `available()` es False y el router salta este tier.
"""
from __future__ import annotations

from urllib.parse import urljoin

from ..net import captcha
from ..security.ssrf import SSRFError, resolve_and_validate, validate_scheme_and_host
from .base import (
    BlockedError,
    CaptchaError,
    FetchContext,
    FetchError,
    FetchResult,
    TierError,
    cookies_para,
    motivo,
)

_MIN_OK_BODY = 64
# Perfil de impersonación por defecto. curl_cffi rota esto bien con un Chrome reciente.
_IMPERSONATE = "chrome"
_REDIRECTS = {301, 302, 303, 307, 308}
# Fallas de curl que otro tier no arregla: no resuelve el proxy (5), no resuelve el host (6),
# nadie escucha en ese puerto (7), el proxy no contesta (97).
_CURL_SIN_REMEDIO = {5, 6, 7, 97}


def _pin(url: str, ips: list[str]) -> str:
    """La regla de curl que ata el host a su IP validada (anti DNS-rebinding)."""
    _esquema, host, puerto = validate_scheme_and_host(url)
    ip = f"[{ips[0]}]" if ":" in ips[0] else ips[0]
    return f"{host}:{puerto}:{ip}"


class TLSFetcher:
    tier = 1
    name = "tls"

    def available(self) -> bool:
        try:
            import curl_cffi  # noqa: F401
            return True
        except ImportError:
            return False

    def _bajar(self, resp, max_bytes: int) -> bytes:
        """El cuerpo de a trozos: el tope corta la descarga, no la mide cuando ya entró entera."""
        trozos: list[bytes] = []
        total = 0
        for trozo in resp.iter_content():
            total += len(trozo)
            if total > max_bytes:
                raise FetchError(f"El recurso supera el límite de {max_bytes} bytes.")
            trozos.append(trozo)
        return b"".join(trozos)

    def fetch(self, url: str, ctx: FetchContext) -> FetchResult:
        try:
            from curl_cffi import CurlOpt
            from curl_cffi import requests as creq
        except ImportError as e:  # pragma: no cover
            raise FetchError("tier 1 no disponible: instalá curl_cffi.") from e

        proxies = {"http": ctx.proxy, "https": ctx.proxy} if ctx.proxy else None
        # Sin un User-Agent fijado, curl_cffi manda el del navegador que imita: así coincide
        # con su TLS y con sus `sec-ch-ua`.
        headers = {**({"User-Agent": ctx.user_agent} if ctx.user_agent else {}), **ctx.headers}
        actual = url
        jar = None      # las cookies que el sitio pone en un salto valen en el siguiente
        try:
            for _salto in range(ctx.max_redirects + 1):
                ips = resolve_and_validate(actual, allow_private=ctx.allow_private)
                opciones = {} if ctx.proxy else {CurlOpt.RESOLVE: [_pin(actual, ips)]}
                with creq.Session(impersonate=ctx.extra.get("impersonate", _IMPERSONATE),
                                  curl_options=opciones, trust_env=False, cookies=jar) as s:
                    resp = s.get(actual, proxies=proxies, headers=headers or None,
                                 cookies=cookies_para(actual, url, ctx.cookies) or None,
                                 timeout=ctx.timeout_s, allow_redirects=False, stream=True)
                    try:
                        if resp.status_code in _REDIRECTS and resp.headers.get("location"):
                            siguiente = urljoin(actual, resp.headers["location"])
                            validate_scheme_and_host(siguiente)
                            actual, jar = siguiente, s.cookies
                            continue
                        content = self._bajar(resp, ctx.max_bytes)
                        return self._armar(actual, resp, content, ctx)
                    finally:
                        resp.close()
        except (SSRFError, FetchError):
            raise
        except Exception as e:  # noqa: BLE001 — curl_cffi tira su propia jerarquía
            mensaje = f"Fallo de red en tier 1: {motivo(e)}."
            if int(getattr(e, "code", 0) or 0) in _CURL_SIN_REMEDIO:
                raise FetchError(mensaje) from e
            raise TierError(mensaje) from e
        raise FetchError(f"Demasiados redirects (>{ctx.max_redirects}).")

    def _armar(self, url: str, resp, content: bytes, ctx: FetchContext) -> FetchResult:
        try:
            text = content.decode(resp.charset or "utf-8", errors="replace")
        except LookupError:
            text = content.decode("utf-8", errors="replace")
        ctype = resp.headers.get("content-type", "") or ""

        klass, signal = captcha.classify(
            resp.status_code, dict(resp.headers), text, min_content_len=_MIN_OK_BODY
        )
        if klass == "captcha":
            raise CaptchaError(f"CAPTCHA {signal} en tier 1.", vendor=signal)
        if klass == "blocked":
            raise BlockedError(f"Bloqueado en tier 1 ({signal}).", signal=signal)
        if resp.status_code >= 400:
            raise FetchError(f"El servidor respondió {resp.status_code}.")

        return FetchResult(
            url=url,
            status_code=resp.status_code,
            content=content,
            text=text,
            content_type=ctype,
            tier=self.tier,
            proxy_used=ctx.proxy,
            headers=dict(resp.headers),
            meta={"necesita_js": True} if captcha.necesita_js(text, ctype) else {},
        )
