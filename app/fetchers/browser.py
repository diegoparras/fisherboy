"""Tier 3 — browser de último recurso (nodriver / Playwright), endurecido. Ver ADR-006.

El escalón más caro y más capaz: Chrome real por CDP. nodriver (sucesor de
undetected-chromedriver) es lo más difícil de detectar; Playwright es el fallback.

Hardening anti-detección (clave para targets hostiles):
- args que apagan las señales de automatización (AutomationControlled, etc.),
- `headless` configurable: en modo headful (con display o xvfb) la huella es mucho más
  creíble; en server se deja headless,
- proxy inyectado en el LAUNCH del browser (no solo en httpx),
- espera de asentado (`settle_s`) + scroll para disparar contenido lazy/JS,
- UA y locale realistas.

Aun así, contra un anti-bot serio sin proxy residencial el sitio puede ganar: ahí entra
el override de proxy/solver por job desde la UI. Esto sube la vara, no garantiza magia.
"""
from __future__ import annotations

from ..net import captcha
from ..net.identidad import ua_del_browser
from ..security.salida import Salida, salida_vigilada
from ..security.ssrf import SSRFError, resolve_and_validate
from .actions import persist_session, run_actions, session_state
from .base import (
    BlockedError,
    CaptchaError,
    FetchContext,
    FetchError,
    FetchResult,
    SinTexto,
    TierError,
    motivo,
)
from .instantes import Instantes


def _has(mod: str) -> bool:
    import importlib.util

    return importlib.util.find_spec(mod) is not None


def _stealth_args(ctx: FetchContext) -> list[str]:
    return [
        "--window-size=1920,1080",
        "--disable-blink-features=AutomationControlled",
        "--disable-features=IsolateOrigins,site-per-process,AutomationControlled",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-infobars",
        f"--lang={ctx.locale}",
    ]


class BrowserFetcher:
    tier = 3
    name = "browser"

    def available(self) -> bool:
        return _has("nodriver") or _has("playwright")

    def _render_nodriver(self, url: str, ctx: FetchContext, salida: Salida):
        import asyncio

        import nodriver as uc

        args = _stealth_args(ctx)
        if salida.proxy:
            # `<-loopback>`: sin eso Chrome va directo a 127.0.0.1 y a 169.254/16.
            args += [f"--proxy-server={salida.proxy['server']}", "--proxy-bypass-list=<-loopback>"]

        async def _run() -> tuple[str, str]:
            browser = await uc.start(headless=ctx.headless, browser_args=args)
            page = await browser.get(url)
            await page.sleep(ctx.settle_s)            # deja asentar el JS / anti-bot
            if ctx.scroll:                            # dispara contenido lazy
                for _ in range(4):
                    try:
                        await page.scroll_down(600)
                    except Exception:  # noqa: BLE001
                        break
                    await page.sleep(0.6)
            html = await page.get_content()
            final = page.url or url
            browser.stop()
            return html, final

        loop = asyncio.new_event_loop()
        try:
            html, final = loop.run_until_complete(_run())
        finally:
            loop.close()
        return html, 200, {}, final, None

    def _render_playwright(self, url: str, ctx: FetchContext, salida: Salida):
        from playwright.sync_api import sync_playwright

        launch = {"headless": ctx.headless, "args": _stealth_args(ctx)}
        if salida.proxy:
            launch["proxy"] = salida.proxy
        with sync_playwright() as p:
            browser = p.chromium.launch(**launch)
            opts = {"user_agent": ua_del_browser(browser, ctx.user_agent), "locale": ctx.locale,
                    "viewport": {"width": 1920, "height": 1080},
                    "java_script_enabled": not ctx.sin_js}
            state = session_state(ctx)      # sesión guardada → arranca ya logueado
            if state:
                opts["storage_state"] = state
            context = browser.new_context(**opts)
            if ctx.cookies:
                context.add_cookies([
                    {"name": k, "value": str(v), "url": url} for k, v in ctx.cookies.items()
                ])
            page = context.new_page()
            instantes = Instantes(page, activo=not (ctx.actions or ctx.sin_js), max_bytes=ctx.max_bytes)
            resp = instantes.abrir(url, timeout_s=ctx.timeout_s,
                                   hasta="domcontentloaded" if ctx.sin_js else "networkidle")
            if not ctx.sin_js:
                instantes.esperar(ctx.settle_s * 1000)
            if ctx.scroll and not ctx.sin_js:
                for _ in range(4):
                    page.mouse.wheel(0, 600)
                    instantes.esperar(500)
            outcome = (run_actions(page, ctx.actions, allow_private=ctx.allow_private,
                                   default_timeout_s=min(ctx.timeout_s, 30.0))
                       if ctx.actions else None)
            html = page.content()
            ctx.extra["antes"] = instantes.mas_completa(html, resp)
            status = resp.status if resp else 200
            headers = dict(resp.headers) if resp else {}
            final = page.url
            persist_session(context, ctx)
            browser.close()
            return html, status, headers, final, outcome

    def fetch(self, url: str, ctx: FetchContext) -> FetchResult:
        resolve_and_validate(url, allow_private=ctx.allow_private)

        # nodriver es el más indetectable, pero NO habla la API de Playwright: no sabe correr
        # acciones, restaurar una sesión, llevar cookies ni apagar JavaScript. Si el job pide algo
        # de eso, Playwright gana; para el fetch simple se mantiene el orden de siempre (nodriver
        # primero).
        needs_pw = bool(ctx.actions or ctx.session_name or ctx.cookies or ctx.sin_js)
        # Tampoco sabe mandarle usuario y clave a un proxy.
        con_clave = "@" in (ctx.proxy or "")
        with salida_vigilada(proxy=ctx.proxy, allow_private=ctx.allow_private) as salida:
            try:
                if _has("nodriver") and not ((needs_pw or con_clave) and _has("playwright")):
                    if needs_pw:
                        raise FetchError(
                            "Las acciones, las sesiones, las cookies y abrir sin JavaScript "
                            "necesitan Playwright, y no está instalado."
                        )
                    html, status, headers, final, outcome = self._render_nodriver(url, ctx, salida)
                elif _has("playwright"):
                    html, status, headers, final, outcome = self._render_playwright(url, ctx, salida)
                else:  # pragma: no cover
                    raise FetchError("tier 3 no disponible: instalá nodriver o playwright.")
            except (FetchError, SSRFError):
                raise
            except Exception as e:  # noqa: BLE001
                salida.revisar()
                raise TierError(f"Fallo de browser en tier 3: {motivo(e)}.") from e
            salida.revisar(final)

        resolve_and_validate(final, allow_private=ctx.allow_private)
        # Acción no opcional que falló = la página no quedó como el usuario pidió. Falla claro
        # en vez de entregar en silencio el HTML equivocado.
        if outcome is not None and outcome.failed:
            raise FetchError(f"Acciones de browser: {outcome.failed}")
        content = html.encode("utf-8", errors="replace")
        if len(content) > ctx.max_bytes:
            raise FetchError(f"El recurso supera el límite de {ctx.max_bytes} bytes.")

        klass, signal = captcha.classify(status, headers, html, min_content_len=0)
        if klass == "captcha":
            solver = ctx.solver
            if solver is not None and getattr(solver, "can_solve", lambda v: False)(signal):
                token = solver.solve(vendor=signal, url=final, sitekey=ctx.extra.get("sitekey"))
                if not token:
                    raise CaptchaError(f"CAPTCHA {signal} no resuelto en tier 3.", vendor=signal)
            else:
                raise CaptchaError(f"CAPTCHA {signal} en tier 3 (último recurso).", vendor=signal)
        if klass == "blocked":
            raise BlockedError(f"Bloqueado en tier 3 ({signal}).", signal=signal)

        if ctx.sin_js and (captcha.sin_texto(html) or captcha.necesita_js(html, "text/html")):
            raise SinTexto("La página no trae texto con JavaScript apagado.")

        result = FetchResult(
            url=final,
            status_code=status,
            content=content,
            text=html,
            content_type="text/html",
            tier=self.tier,
            proxy_used=ctx.proxy,
            headers=headers,
        )
        if ctx.extra.get("antes"):      # la página se recortó sola: así estaba antes
            result.meta["antes"] = ctx.extra["antes"]
        if outcome is not None:
            result.meta["actions"] = outcome.log
            result.meta["artifacts"] = outcome.artifacts
        return result
