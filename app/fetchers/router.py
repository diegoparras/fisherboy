"""TierRouter — el cerebro del fetch escalonado por costo. Ver ADR-006.

Arranca en el tier más barato disponible y sube solo cuando el sitio bloquea:

  tier 0 httpx → tier 1 TLS → tier 2 stealth → tier 3 browser

Reglas de escalado:
- BLOQUEO (403/429/WAF): puede ser por IP. Rota proxy dentro del MISMO tier hasta
  `proxy_attempts`; si sigue bloqueado, sube de tier.
- CAPTCHA: un proxy no lo arregla; sube de tier directo (un browser previene o, en
  último recurso, el solver lo resuelve).
- EL TIER NO PUDO (el sitio corta la conexión, el browser no levanta): sube de tier. Hay
  anti-bots que en vez de contestar 403 cortan el handshake.
- PÁGINA VACÍA que se arma con JavaScript: sube a un tier que lo ejecute. Si ninguno puede,
  se entrega lo que había, marcado con `necesita_js`.
- ERROR real (404, tamaño, demasiados redirects): NO escala (subir no lo arregla).
  Si se usó proxy, reintenta una vez por si el proxy está muerto; si no, falla.

Cachea el tier que ganó por dominio (Redis con TTL, o memoria): la próxima URL del
mismo sitio arranca directo en el tier que ya sabemos que funciona, sin pagar el
escalado de nuevo.
"""
from __future__ import annotations

from urllib.parse import urlsplit

from ..cancelacion import revisar
from ..logging import get_logger
from ..net.captcha import CaptchaSolver, NoopSolver
from ..net.proxies import ProxyPool
from .base import (
    BlockedError,
    CaptchaError,
    FetchContext,
    FetchError,
    FetchResult,
    TierError,
)
from .browser import BrowserFetcher
from .cloudflare import CloudflareBrowserFetcher
from .static import StaticFetcher
from .stealth import StealthFetcher
from .tls import TLSFetcher

log = get_logger("fisherboy.router")


# ---------------------------------------------------------------------------
# Cache de tier por dominio
# ---------------------------------------------------------------------------
class InMemoryTierCache:
    def __init__(self) -> None:
        self._d: dict[str, int] = {}

    def get(self, domain: str) -> int | None:
        return self._d.get(domain)

    def set(self, domain: str, tier: int) -> None:
        self._d[domain] = tier


class RedisTierCache:
    """Cache compartida entre workers. Key: fisherboy:tier:{domain}."""

    def __init__(self, redis_client, ttl_s: int = 7 * 24 * 3600) -> None:
        self._r = redis_client
        self._ttl = ttl_s

    def get(self, domain: str) -> int | None:
        try:
            v = self._r.get(f"fisherboy:tier:{domain}")
        except Exception:  # noqa: BLE001 — Redis caído: la cache es best-effort
            return None
        if v is None:
            return None
        if isinstance(v, bytes):
            v = v.decode("utf-8")
        try:
            return int(v)
        except ValueError:
            return None

    def set(self, domain: str, tier: int) -> None:
        try:
            self._r.set(f"fisherboy:tier:{domain}", int(tier), ex=self._ttl)
        except Exception:  # noqa: BLE001
            pass


def _domain(url: str) -> str:
    return (urlsplit(url).hostname or "").lower()


# ---------------------------------------------------------------------------
# Router
# ---------------------------------------------------------------------------
class TierRouter:
    def __init__(
        self,
        fetchers: list,
        *,
        cache=None,
        proxies: ProxyPool | None = None,
        solver: CaptchaSolver | None = None,
        ctx_template: FetchContext | None = None,
        max_tier: int = 3,
        proxy_attempts: int = 2,
        session_store=None,
    ) -> None:
        # Orden estable por tier; el router consulta available() en caliente.
        self.fetchers = sorted(fetchers, key=lambda f: f.tier)
        self.cache = cache or InMemoryTierCache()
        self.proxies = proxies or ProxyPool([])
        self.solver = solver or NoopSolver()
        self.ctx_template = ctx_template or FetchContext()
        self.max_tier = max_tier
        self.proxy_attempts = max(1, proxy_attempts)
        self.session_store = session_store

    def _build_ctx(self, proxy: str | None) -> FetchContext:
        t = self.ctx_template
        return FetchContext(
            timeout_s=t.timeout_s,
            max_bytes=t.max_bytes,
            max_redirects=t.max_redirects,
            allow_private=t.allow_private,
            user_agent=t.user_agent,
            proxy=proxy,
            headers=dict(t.headers),
            solver=self.solver,
            cookies=dict(t.cookies),
            headless=t.headless,
            settle_s=t.settle_s,
            scroll=t.scroll,
            locale=t.locale,
            extra=dict(t.extra),
            session_store=self.session_store,
        )

    def _eligible(self, start_tier: int) -> list:
        avail = [f for f in self.fetchers if f.tier <= self.max_tier and f.available()]
        chain = [f for f in avail if f.tier >= start_tier]
        if not chain and avail:
            chain = [avail[0]]  # siempre intentar algo (el más barato disponible)
        return chain

    def fetch(
        self,
        url: str,
        *,
        tier_hint: int | None = None,
        proxy_override: str | None = None,
        solver_override=None,
        cookies_override: dict | None = None,
        max_tier_override: int | None = None,
        actions: list | None = None,
        session_name: str = "",
        session_owner: str = "",
    ) -> FetchResult:
        domain = _domain(url)
        cached = self.cache.get(domain)
        cap = self.max_tier if max_tier_override is None else min(self.max_tier, int(max_tier_override))
        start = min(max(int(tier_hint or 0), int(cached or 0)), cap)
        # Un click no se puede hacer con httpx: si el job trae acciones (o quiere reusar una
        # sesión de browser), el piso es el tier 2. Sin esto el router resolvería la URL con un
        # fetch estático y las acciones se perderían en silencio.
        if actions or session_name:
            start = max(start, 2)
            if cap < 2:
                raise FetchError(
                    "Las acciones de browser necesitan tier 2+; este job/rol lo tiene capado "
                    f"en {cap}."
                )
        chain = [f for f in self._eligible(start) if f.tier <= cap]
        if not chain:
            chain = self._eligible(start)[:1]
        # El navegador en la nube sale por su red y no lleva nada del trabajo. Si se eligió un
        # proxy, cookies, acciones o una sesión, usarlo sería ignorarlos en silencio.
        if proxy_override or cookies_override or actions or session_name:
            propios = [f for f in chain if not getattr(f, "remoto", False)]
            if chain and not propios:
                piso = 2 if actions or session_name else 0
                propios = [f for f in self.fetchers if piso <= f.tier <= cap and f.available()
                           and not getattr(f, "remoto", False)]
                if not propios:
                    raise FetchError(
                        "El navegador en la nube no puede usar el proxy, las cookies ni las "
                        "acciones del trabajo, y este servidor no tiene navegador propio.")
            chain = propios
        if not chain:
            raise FetchError("No hay ningún tier de fetch disponible.")

        last_exc: Exception | None = None
        escalation: list[str] = []
        cascara: FetchResult | None = None      # lo que vino sin el contenido que pone el JS

        for fetcher in chain:
            if cascara is not None and fetcher.tier < 2:
                continue                        # tampoco ejecuta JS: traería lo mismo
            for attempt in range(self.proxy_attempts):
                revisar()       # ¿lo cancelaron? Cada intento puede tardar minutos
                # Override por job (UI Avanzado): proxy fijo, sin rotar el pool.
                proxy = proxy_override or self.proxies.acquire(domain=domain)
                ctx = self._build_ctx(proxy)
                if solver_override is not None:
                    ctx.solver = solver_override
                if cookies_override:
                    ctx.cookies = cookies_override
                if actions:
                    ctx.actions = actions
                if session_name:
                    ctx.session_name = session_name
                    ctx.session_owner = session_owner
                try:
                    result = fetcher.fetch(url, ctx)
                    self.proxies.report_success(proxy)
                    if result.meta.get("necesita_js") and fetcher.tier < 2:
                        cascara = result
                        escalation.append(f"t{fetcher.tier}:js")
                        result.meta.update({"escalation": escalation, "tier_name": fetcher.name,
                                            "proxy_attempts": attempt + 1})
                        break
                    # Ojo: si el tier lo forzaron las acciones (no un bloqueo del sitio), NO se
                    # cachea. Si no, un solo job con clicks dejaría a todo el dominio arrancando
                    # en browser para siempre — caro y sin motivo.
                    if not (actions or session_name):
                        self.cache.set(domain, fetcher.tier)
                    result.meta.update(
                        {"escalation": escalation, "tier_name": fetcher.name,
                         "proxy_attempts": attempt + 1}
                    )
                    log.info(
                        "fetch ok",
                        extra={"url": url, "tier": fetcher.tier, "tier_name": fetcher.name,
                               "proxied": bool(proxy) and not getattr(fetcher, "remoto", False),
                               "escalation": escalation},
                    )
                    return result

                except CaptchaError as e:
                    last_exc = e
                    self.proxies.report_failure(proxy)
                    escalation.append(f"t{fetcher.tier}:{e.signal}")
                    break  # captcha: rotar proxy no ayuda → escalar tier

                except BlockedError as e:
                    last_exc = e
                    self.proxies.report_failure(proxy)
                    escalation.append(f"t{fetcher.tier}:{e.signal}")
                    if proxy_override:
                        break  # proxy fijo del job: rotar no ayuda → escalar tier
                    continue  # bloqueo por IP: probar otro proxy en el mismo tier

                except TierError as e:
                    last_exc = e
                    escalation.append(f"t{fetcher.tier}:red")
                    if proxy and not proxy_override:
                        self.proxies.report_failure(proxy)
                        continue  # quizás fue el proxy del pool: un reintento en este tier
                    break         # este tier no puede; el siguiente quizás sí

                except FetchError as e:
                    last_exc = e
                    escalation.append(f"t{fetcher.tier}:error")
                    if cascara is not None:
                        break     # hay algo para entregar: que un browser caído no lo tape
                    if proxy and not proxy_override:
                        self.proxies.report_failure(proxy)
                        continue  # quizás el proxy del pool está muerto: un reintento
                    # Error real (404, tamaño, redirects) o proxy fijo: subir no arregla.
                    raise

        if cascara is not None:
            log.info("fetch sin JS: queda la página como vino",
                     extra={"url": url, "tier": cascara.tier, "escalation": escalation})
            return cascara
        log.info("fetch agotó todos los tiers", extra={"url": url, "escalation": escalation})
        if last_exc is not None:
            raise last_exc
        raise FetchError("Todos los tiers de fetch se agotaron.")


# ---------------------------------------------------------------------------
# Construcción desde settings
# ---------------------------------------------------------------------------
def build_router(settings, *, redis_client=None) -> TierRouter:
    from ..net.captcha import build_solver
    from ..net.proxies import build_pool

    # CloudflareBrowserFetcher es tier 3 igual que el Chromium local, pero va ANTES en la lista:
    # si está configurado (CF_ACCOUNT_ID + token) el router lo prueba primero y cae al local si
    # falla. Si no está configurado, available()=False y el router lo saltea.
    fetchers = [
        StaticFetcher(), TLSFetcher(), StealthFetcher(),
        CloudflareBrowserFetcher(settings.cf_account_id, settings.cf_api_token, redis_client=redis_client),
        BrowserFetcher(),
    ]

    pool = build_pool(
        settings.proxies_raw,
        strategy=settings.proxy_rotation,
        cooldown_s=settings.proxy_cooldown_s,
    )
    solver = build_solver(
        settings.captcha_solver,
        api_url=settings.captcha_solver_url,
        api_key=settings.captcha_solver_key,
    )
    cache = (
        RedisTierCache(redis_client, ttl_s=settings.tier_cache_ttl_s)
        if redis_client is not None
        else InMemoryTierCache()
    )
    ctx = FetchContext(
        timeout_s=settings.fetch_timeout_s,
        max_bytes=settings.fetch_max_bytes,
        max_redirects=settings.fetch_max_redirects,
        allow_private=settings.allow_private_targets,
        headless=settings.browser_headless,
        settle_s=settings.browser_settle_s,
        scroll=settings.browser_scroll,
        user_agent=settings.browser_user_agent,
        locale=settings.browser_locale,
    )
    # Sesiones de browser (ADR-011): viven en Redis. Sin Redis no hay persistencia entre jobs
    # (el login habría que repetirlo), pero todo lo demás sigue funcionando igual.
    from .session_store import BrowserSessionStore
    sessions = (BrowserSessionStore(redis_client, ttl_s=settings.browser_session_ttl_s)
                if redis_client is not None else None)

    return TierRouter(
        fetchers,
        cache=cache,
        proxies=pool,
        solver=solver,
        ctx_template=ctx,
        max_tier=settings.max_fetch_tier,
        proxy_attempts=settings.proxy_attempts,
        session_store=sessions,
    )
