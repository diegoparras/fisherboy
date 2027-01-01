"""Pipeline de un job: gather (fetch/crawl) → markdown → privacidad → salida → sobre.

Un job vive entero en un worker (ADR-001): no se reparte entre procesos. Esta
función es pura respecto de la infraestructura — recibe sus dependencias por
inyección, así se testea sin red, sin Redis, sin Anonimal ni LLM reales.

El privacy_mode manda en las DOS ramas de salida (ADR-002, rev. 2026-06-18):

- `directo`            → contenido CRUDO, no pasa por Anonimal. Solo para data no
  sensible; es responsabilidad de quien lo pide.
- `opaco`              → la PII se enmascara con marcadores tipados estables
  («PERSONA_1»). Fail-closed: si Anonimal falla, el job termina en error sin devolver
  contenido crudo.
- `reversible`         → como opaco en la rama local; en la rama LLM (json) además
  re-hidrata la salida con la tabla de mapeo cifrada.

Antes la rama local anonimizaba SIEMPRE; se cambió para que `directo` signifique de
verdad "crudo" en todos los formatos (decisión del dueño del proyecto).

Las dependencias avanzadas (crawl, reversible, llm, persist, metrics) son opcionales:
si no están inyectadas, esa capacidad simplemente no se usa.
"""
from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from .cancelacion import Cancelado, revisar
from .extractors.completo import texto_completo
from .extractors.documents import filename_from_url, is_document
from .extractors.llm_extract import LLMError, extract_structured
from .extractors.text_main import ExtractError
from .fetchers.base import BlockedError, CaptchaError, FetchError, FetchResult, SinTexto
from .huella import huella_de
from .logging import get_logger
from .models import FetchTier, JobStatus, OutputFormat, PrivacyMode, Sobre
from .net.copias import muro_de_pago
from .net.versiones import anunciadas
from .output.formats import bundle_pages, title_from_markdown, to_llms_txt
from .privacy.anonimal_client import AnonimalClient, AnonimalError, build_opaco
from .security.ssrf import SSRFError

log = get_logger("fisherboy.pipeline")


@dataclass
class PipelineDeps:
    """Dependencias inyectables. Las tres primeras son obligatorias; el resto opcional."""

    fetch: Callable[..., FetchResult]                   # (url, tier_hint=None) -> FetchResult
    extract: Callable[[str, str | None], str]           # (html, url) -> markdown
    anonymize_opaco: Callable[[str], tuple[str, int]]   # texto -> (anon, n_entidades)
    crawl: Callable[..., list[FetchResult]] | None = None       # (seed, tier_hint, max_pages, max_depth)
    convert_document: Callable[[bytes, str], str] | None = None  # (bytes, filename) -> markdown
    reversible: object | None = None                    # ReversibleAnonymizer
    llm_complete: Callable[[str, str], str] | None = None       # (system, user) -> str
    post: Callable[..., FetchResult] | None = None              # POST SSRF-safe (paginado ASP.NET)
    capture: Callable[..., list] | None = None                  # captura de XHR/JSON oculto (ADR-010)
    capture_page: Callable[..., tuple] | None = None            # (html, endpoints) — modo tarántula
    persist: Callable[[Sobre], bool] | None = None
    index_content: Callable[[Sobre], bool] | None = None        # embeddings → vector store
    metrics: object | None = None
    progress: Callable[[Sobre], None] | None = None             # persiste el sobre en cada paso (UI en vivo)
    save_artifact: Callable[[str, str, bytes], bool] | None = None  # (job_id, name, blob) — screenshots/PDF
    redis: object | None = None                                 # cache de anclas aprendidas (ADR-014)
    file_download_mode: str = "both"                            # both|direct|proxy|off (FILE_DOWNLOAD_MODE)
    huella_secreto: str = ""                                    # SECRET_KEY: la clave de la huella
    provisto: Callable[[str], bytes | None] | None = None       # (job_id) -> HTML de la extensión (lo consume)
    provisto_original: Callable[[str], bytes | None] | None = None  # el mismo, como llegó del sitio
    max_total_bytes: int = 0                                    # tope de lo bajado por trabajo (0 = sin tope)
    llm_max_partes: int = 8                                     # en cuántas partes lee la IA una página larga


def _avisar(sobre: Sobre, codigo: str, **datos) -> None:
    """Deja anotado que al resultado le falta algo y por qué: un «ok» a medias sin decirlo es
    peor que un error. La pantalla traduce el código (`res.aviso.<codigo>`)."""
    avisos = sobre.meta.setdefault("avisos", [])
    if not any(a.get("codigo") == codigo for a in avisos):
        avisos.append({"codigo": codigo, **datos})


def _enmascarar(deps: PipelineDeps, valor):
    """`valor` (texto, lista, dict) con los datos personales tapados. None si no se pudo: el
    que llama lo descarta, nunca lo entrega crudo."""
    try:
        if isinstance(valor, str):
            return deps.anonymize_opaco(valor)[0]
        return json.loads(deps.anonymize_opaco(json.dumps(valor, ensure_ascii=False))[0])
    except Exception:  # noqa: BLE001 — sin anonimizador o JSON roto por un marcador: no sale
        return None


# Lo que en `meta` viene de la página (y no del pedido): puede traer datos de personas. Se pone
# SIEMPRE con `_poner_de_la_pagina`.
_DE_LA_PAGINA = ("records", "api_urls", "files", "huella", "hyperlinks", "tree", "final_url",
                 "actions_log", "social_muestra", "social_urls")


def _poner_de_la_pagina(sobre: Sobre, deps: PipelineDeps, clave: str, valor) -> None:
    """Deja en `meta` algo que salió de la página. Fuera de `directo` se tapa ANTES de tocar el
    sobre: el progreso lo guarda en Redis a mitad del trabajo, y de ahí ya sale por la API."""
    if valor in (None, "", [], {}):
        return
    if sobre.privacy_mode is not PrivacyMode.DIRECTO:
        valor = _enmascarar(deps, valor)
        if valor is None:
            sobre.meta.pop(clave, None)
            return
    sobre.meta[clave] = valor


def _huella(sobre: Sobre, deps: PipelineDeps, *, texto: str | None = None,
            registros: list | None = None) -> None:
    """Deja en el sobre la huella del resultado (ver huella.py). Sólo para los trabajos de un
    programado, que son los que se comparan con la corrida anterior.

    Se llama con lo que se trajo **antes** de anonimizar: los marcadores de la anonimización
    pueden cambiar de una corrida a otra y todo parecería distinto. La huella no lleva
    contenido. Y nunca tumba el trabajo: sin huella, esa corrida no se compara y listo."""
    programado = sobre.meta.get("programado")
    if not isinstance(programado, dict):
        return
    try:
        huella = huella_de(deps.huella_secreto, texto=texto, registros=registros,
                           ignorar=programado.get("ignorar") or ())
    except Exception:  # noqa: BLE001 — comparar es un extra: el trabajo sale igual
        log.warning("no se pudo sacar la huella", extra={"job_id": sobre.job_id})
        return
    if huella is not None:
        sobre.meta["huella"] = huella


def _report(deps: PipelineDeps, sobre: Sobre, msg: str) -> None:
    """Agrega un paso al progreso del job y lo persiste para que la UI lo vea en vivo. Si
    alguien canceló el trabajo, acá se corta."""
    revisar()
    steps = sobre.meta.setdefault("progress", [])
    steps.append(msg)
    if len(steps) > 60:
        del steps[:-60]
    if deps.progress is not None:
        try:
            deps.progress(sobre)
        except Exception:  # noqa: BLE001 — el reporte de progreso nunca corta el job
            pass


def build_default_deps(settings, *, redis_client=None) -> PipelineDeps:
    """Arma las dependencias reales desde la config: router, Anonimal, conversión,
    crawler, reversible, LLM, persistencia y métricas."""
    from .crawl.crawler import crawl as _crawl_bfs
    from .crawl.discovery import extract_links  # noqa: F401  (lo usa el crawler)
    from .crawl.robots import RobotsChecker
    from .extractors.convert import html_to_markdown_rich
    from .fetchers.router import build_router

    anon = AnonimalClient(
        settings.anonimal_url,
        timeout_s=settings.anonimal_timeout_s,
        service_token=settings.anonimal_token,
    )

    if redis_client is None:
        try:
            from .queue import build_redis
            redis_client = build_redis(settings.redis_url)
        except Exception:  # noqa: BLE001 — sin Redis, cache de tier/reversible en memoria
            redis_client = None

    router = build_router(settings, redis_client=redis_client)

    def _fetch(url: str, tier_hint=None, proxy=None, solver=None, cookies=None, max_tier=None,
               actions=None, session_name="", session_owner="", sin_js=False) -> FetchResult:
        return router.fetch(url, tier_hint=tier_hint, proxy_override=proxy,
                            solver_override=solver, cookies_override=cookies,
                            max_tier_override=max_tier, actions=actions,
                            session_name=session_name, session_owner=session_owner, sin_js=sin_js)

    def _extract(html: str, url: str | None) -> str:
        return html_to_markdown_rich(html, url=url)[0]

    def _post(u: str, data: dict, proxy=None, cookies=None) -> FetchResult:
        from .fetchers.static import fetch_post
        return fetch_post(u, data, allow_private=settings.allow_private_targets,
                          max_bytes=settings.fetch_max_bytes, cookies=cookies, proxy=proxy)

    def _capture(u: str, tier_hint=None, proxy=None, solver=None, cookies=None, max_tier=None,
                 actions=None, session_name="", session_owner="") -> list:
        from .fetchers.base import FetchContext
        from .fetchers.capture import capture_xhr
        ctx = FetchContext(
            timeout_s=settings.fetch_timeout_s, max_bytes=settings.fetch_max_bytes,
            allow_private=settings.allow_private_targets, headless=settings.browser_headless,
            settle_s=settings.browser_settle_s, scroll=settings.browser_scroll,
            user_agent=settings.browser_user_agent, locale=settings.browser_locale,
            proxy=proxy, cookies=cookies or {},
            actions=actions or [], session_name=session_name, session_owner=session_owner,
            session_store=getattr(router, "session_store", None),
        )
        return capture_xhr(u, ctx)

    def _capture_page(u: str, proxy=None, cookies=None, actions=None, session_name="",
                      session_owner="", **_ignore) -> tuple:
        from .fetchers.base import FetchContext
        from .fetchers.capture import capture_page
        ctx = FetchContext(
            timeout_s=settings.fetch_timeout_s, max_bytes=settings.fetch_max_bytes,
            allow_private=settings.allow_private_targets, headless=settings.browser_headless,
            settle_s=settings.browser_settle_s, scroll=settings.browser_scroll,
            user_agent=settings.browser_user_agent, locale=settings.browser_locale,
            proxy=proxy, cookies=cookies or {},
            actions=actions or [], session_name=session_name, session_owner=session_owner,
            session_store=getattr(router, "session_store", None),
        )
        return capture_page(u, ctx)

    # robots: trae el robots.txt con el mismo router (tier 0), tolerante a fallos.
    def _robots_text(robots_url: str) -> str | None:
        try:
            return router.fetch(robots_url, tier_hint=0).text
        except Exception:  # noqa: BLE001
            return None

    robots = RobotsChecker(_robots_text, user_agent="Fisherboy")

    def _crawl(seed: str, *, tier_hint=None, max_pages=10, max_depth=1, proxy=None,
               solver=None, cookies=None, max_tier=None, scope_path=None,
               actions=None, session_name="", session_owner="", sin_js=False) -> list[FetchResult]:
        fetch = _con_piso(lambda u, t: _fetch(
            u, t, proxy, solver, cookies, max_tier, actions, session_name, session_owner, sin_js),
            tier_hint, sin_js)
        # Las acciones se aplican a CADA página del crawl, no solo a la semilla: lo que se
        # suele pedir (cerrar el banner de cookies, estar logueado) vale para todas.
        return _crawl_bfs(
            seed,
            fetch=fetch,
            robots_allowed=robots.allowed if settings.respect_robots else None,
            max_pages=max_pages,
            max_depth=max_depth,
            scope_path=scope_path,
            max_total_bytes=settings.job_max_total_bytes,
        )  # devuelve CrawlPage[] (con parent/depth) → el pipeline arma el árbol

    # Anonimización opaca: si hay ANONIMAL_URL usa el NER de Anonimal; si no (standalone
    # self-host sin Escriba), degrada al anonimizador REGEX incorporado (PII de alto
    # riesgo: email/CUIT/IP/tarjeta-Luhn/teléfono) para que opaco funcione igual.
    if settings.anonimal_url:
        _anon_opaco = anon.process_opaco
    else:
        log.warning("ANONIMAL_URL vacío: modo opaco usa el anonimizador regex incorporado (sin NER).")
        _anon_opaco = lambda text: build_opaco(text, [])  # noqa: E731

    # Los screenshots/PDF que producen las acciones son bytes: no entran en el Sobre (que es
    # JSON y va a Redis/callback). Se guardan aparte con el TTL del job y se sirven por
    # GET /api/jobs/{id}/artifacts/{nombre}. Sin Redis, simplemente no se guardan.
    def _save_artifact(job_id: str, name: str, blob: bytes) -> bool:
        if redis_client is None or not blob:
            return False
        try:
            from .queue import _SOBRE_TTL_S  # mismo TTL que el Sobre: mueren juntos
            redis_client.set(f"fisherboy:artifact:{job_id}:{name}", blob, ex=_SOBRE_TTL_S)
            return True
        except Exception:  # noqa: BLE001 — best-effort: el job no falla por un screenshot
            return False

    def _provisto(job_id: str) -> bytes | None:
        if redis_client is None:
            return None
        from .queue import JobQueue
        return JobQueue(redis_client).provisto(job_id)

    def _provisto_original(job_id: str) -> bytes | None:
        if redis_client is None:
            return None
        from .queue import JobQueue
        return JobQueue(redis_client).provisto_original(job_id)

    deps = PipelineDeps(
        provisto=_provisto,
        provisto_original=_provisto_original,
        fetch=_fetch,
        extract=_extract,
        anonymize_opaco=_anon_opaco,
        crawl=_crawl,
        post=_post,
        capture=_capture,
        capture_page=_capture_page,
        save_artifact=_save_artifact,
        redis=redis_client,
        file_download_mode=settings.file_download_mode,
        huella_secreto=settings.secret_key,
        max_total_bytes=settings.job_max_total_bytes,
        llm_max_partes=settings.llm_max_partes,
    )

    # Sub-pipeline documental: delega PDFs/docs a Escriba si ESCRIBA_URL está.
    if settings.escriba_url:
        from .extractors.documents import EscribaClient
        escriba = EscribaClient(settings.escriba_url, token=getattr(settings, "escriba_token", ""))

        def _convert_document(content: bytes, filename: str) -> str:
            return escriba.convert(content, filename=filename)

        deps.convert_document = _convert_document

    # Reversible (cripto): opcional, falla cerrado si se pide sin cripto.
    try:
        from .privacy.reversible import build_reversible_anonymizer
        from .privacy_policy import get_policy
        policy = get_policy(settings.privacy_matrix_path)
        deps.reversible = build_reversible_anonymizer(
            settings, anon, policy=policy, redis_client=redis_client
        )
    except Exception as e:  # noqa: BLE001 — sin cripto, reversible no disponible
        log.warning("reversible no disponible", extra={"error": type(e).__name__})

    # LLM: opcional. Sin base_url/key, la rama JSON dará error claro.
    if settings.llm_api_base_url and settings.llm_api_key:
        from .extractors.llm_extract import LLMClient
        client = LLMClient(settings.llm_api_base_url, settings.llm_api_key, settings.llm_model)
        deps.llm_complete = client.complete

    # Persistencia: opcional (Postgres).
    from .store.postgres import build_store
    store = build_store(settings)
    if store is not None:
        deps.persist = store.save_sobre

    # Métricas: singleton (no-op si prometheus_client no está).
    from .obs.metrics import get_metrics
    deps.metrics = get_metrics()

    # Embeddings / vector store: opcional. Necesita LLM + Postgres+pgvector.
    if settings.embeddings_enabled and settings.llm_api_base_url and settings.llm_api_key and store is not None:
        from .store.vectors import EmbeddingClient, PgVectorStore
        emb = EmbeddingClient(settings.llm_api_base_url, settings.llm_api_key, settings.embedding_model)
        vstore = PgVectorStore(store)

        def _index(sobre: Sobre) -> bool:
            text = sobre.content_md or ""
            if not text.strip() or not emb.available():
                return False
            try:
                vector = emb.embed([text[:8000]])[0]
            except Exception as exc:  # noqa: BLE001 — embeddings no debe tumbar el job
                log.warning("embeddings falló", extra={"job_id": sobre.job_id, "error": type(exc).__name__})
                return False
            return vstore.save_embedding(sobre.job_id, vector)

        deps.index_content = _index

    return deps


def _looks_like_html(content_type: str, text: str) -> bool:
    ct = (content_type or "").lower()
    if "html" in ct:
        return True
    if "text/plain" in ct or "markdown" in ct:
        return False
    head = text[:512].lstrip().lower()
    return head.startswith("<!doctype html") or "<html" in head


def _to_markdown(result: FetchResult, deps: PipelineDeps) -> tuple[str, bool]:
    """(markdown, si el texto salió de una versión más completa que la que dejó el sitio)."""
    # Documentos (PDF/doc/xls…) → sub-pipeline de Escriba (Capa 5, ADR-001).
    if deps.convert_document is not None and is_document(result.content_type, result.url):
        return deps.convert_document(result.content, filename_from_url(result.url)), False
    if _looks_like_html(result.content_type, result.text):
        return texto_completo(result.text, result.url, deps.extract, result.meta.get("antes"))
    return result.text.strip(), False


def _con_piso(traer: Callable, tier_hint, sin_js: bool = False) -> Callable[[str], FetchResult]:
    """`traer(url, tier)` para varias páginas de un mismo trabajo. Con el tier elegido a mano no
    se usa lo recordado del sitio: lo que hizo falta en una página es el piso de las que siguen,
    para no pagar la subida en cada una."""
    piso = tier_hint

    def una(url: str) -> FetchResult:
        nonlocal piso
        r = traer(url, piso)
        if tier_hint is not None or sin_js:
            piso = max(int(piso or 0), int(r.tier or 0))
        return r
    return una


def _job_overrides(sobre: Sobre) -> dict:
    """Overrides por job (panel Avanzado): proxy fijo y solver de CAPTCHA externo."""
    kw: dict = {}
    proxy = sobre.meta.get("proxy")
    if proxy:
        kw["proxy"] = proxy
    cu, ck = sobre.meta.get("captcha_api_url"), sobre.meta.get("captcha_api_key")
    if cu and ck:
        from .net.captcha import ExternalSolver
        kw["solver"] = ExternalSolver(cu, ck)
    jar: dict = {}
    browser = sobre.meta.get("cookies_browser")
    if browser:   # leer del navegador local (reemplaza a la extensión); solo dios
        from urllib.parse import urlsplit

        from .security.browser_cookies import read_cookies
        host = urlsplit(str(sobre.source_url)).hostname or ""
        jar.update(read_cookies(host, browser))
    raw_cookies = sobre.meta.get("cookies")
    if raw_cookies:
        from .security.cookies import parse_cookies
        jar.update(parse_cookies(raw_cookies))   # lo pegado a mano pisa al navegador
    if jar:
        kw["cookies"] = jar
    if sobre.meta.get("max_tier") is not None:
        kw["max_tier"] = int(sobre.meta["max_tier"])
    # Acciones de browser (ADR-011). Ya vienen validadas desde el gateway (un `actions` inválido
    # es un 400, no un fallo del worker). `login` es azúcar que se expande a acciones y va
    # ADELANTE: primero te logueás, después hacés el resto.
    actions = list(sobre.meta.get("actions") or [])
    login = sobre.meta.get("login")
    if login:
        from .fetchers.actions import from_login
        actions = from_login(login) + actions
    if actions:
        kw["actions"] = actions
    session = sobre.meta.get("session")
    if session:
        kw["session_name"] = str(session)
        # El dueño namespacea la sesión: sin esto, adivinar el nombre daría acceso al login
        # de otro usuario. Es el dueño estable del trabajo (auth.dueno_de), el mismo con el
        # que se guardó desde la pantalla. Un sobre anterior a eso sólo trae el jti del login
        # (o nada, si entró por API_TOKEN). Ninguno de los dos sale del Sobre.
        kw["session_owner"] = str(sobre.meta.get("dueno") or sobre.meta.get("owner_jti")
                                  or sobre.rol.value)
    return kw


def _sweep_pagination(sobre, deps, url, tier_hint, max_pages, overrides) -> list[FetchResult]:
    """Barre el paginado de la URL semilla y junta los hipervínculos de cada página."""
    from .crawl.discovery import extract_links
    from .crawl.pagination import paginate

    traer = _con_piso(lambda u, t: deps.fetch(u, t, **overrides), tier_hint,
                      bool(overrides.get("sin_js")))
    first = traer(url)
    get_text = lambda u: traer(u).text  # noqa: E731

    post_text = None
    if deps.post is not None:
        post_kw = {k: overrides[k] for k in ("proxy", "cookies") if k in overrides}
        post_text = lambda u, data: deps.post(u, data, **post_kw).text  # noqa: E731

    swept = paginate(first.text, first.url, get_text=get_text, post_text=post_text,
                     max_pages=max(max_pages, 1), max_total_bytes=deps.max_total_bytes)

    results, links, seen = [], [], set()
    for u, html in swept:
        results.append(FetchResult(
            url=u, status_code=200, content=html.encode("utf-8", "replace"),
            text=html, content_type="text/html", tier=first.tier,
        ))
        for link in extract_links(html, u, same_domain=False):
            if link not in seen:
                seen.add(link)
                links.append(link)

    _poner_de_la_pagina(sobre, deps, "hyperlinks", links[:1000])
    sobre.meta["hyperlinks_total"] = len(links)
    sobre.meta["paginas_barridas"] = len(results)
    return results


def _scope_path(sobre: Sobre) -> str | None:
    """Si el job pidió foco 'path', devuelve el prefijo de path de la semilla."""
    if sobre.meta.get("crawl_scope") == "path":
        from urllib.parse import urlsplit
        return urlsplit(str(sobre.source_url)).path or "/"
    return None


def _harvest_actions(sobre: Sobre, deps: PipelineDeps, pages: list[FetchResult]) -> None:
    """Pasa del FetchResult al Sobre lo que dejaron las acciones de browser (ADR-011).

    Dos destinos distintos a propósito: el LOG va al Sobre (ya redactado, es lo que el usuario
    necesita para depurar sus selectores), y los ARTEFACTOS (screenshot/PDF, que son bytes) van
    a Redis con el TTL del job; en el Sobre solo quedan sus nombres para poder pedirlos."""
    log: list[dict] = []
    names: list[str] = []
    for p in pages:
        log.extend(p.meta.get("actions") or [])
        for name, blob in (p.meta.get("artifacts") or {}).items():
            if deps.save_artifact is not None and deps.save_artifact(sobre.job_id, name, blob):
                names.append(name)
        p.meta.pop("artifacts", None)   # los bytes no siguen viaje dentro del resultado
    if log:
        _poner_de_la_pagina(sobre, deps, "actions_log", log)
    if names:
        sobre.meta["artifact_names"] = names
        _report(deps, sobre, f"Capturas guardadas: {', '.join(names)}")


def _pagina_provista(sobre: Sobre, deps: PipelineDeps, url: str) -> FetchResult:
    html = deps.provisto(sobre.job_id) if deps.provisto is not None else None
    original = deps.provisto_original(sobre.job_id) if deps.provisto_original is not None else None
    if not html:
        raise FetchError("La página que mandó la extensión venció antes de procesarse. "
                         "Mandala de nuevo.")
    meta = {"tier_name": "extension"}
    if original:        # el sitio pudo taparla o recortarla después: se queda la más completa
        meta["antes"] = original.decode("utf-8", errors="replace")
    return FetchResult(url=url, status_code=200, content=html,
                       text=html.decode("utf-8", errors="replace"),
                       content_type="text/html; charset=utf-8", meta=meta)


_NOMBRES = {"datadome": "DataDome", "cloudflare": "Cloudflare", "perimeterx": "PerimeterX",
            "recaptcha": "reCAPTCHA", "hcaptcha": "hCaptcha", "arkose": "Arkose"}


def _por_que_lo_frenaron(e: BlockedError) -> str:
    """El sitio reconoció al servidor y no le mandó la página: dicho para una persona."""
    if isinstance(e, CaptchaError):
        quien = _NOMBRES.get(e.vendor, e.vendor)
        return (f"El sitio frenó la visita del servidor con un CAPTCHA{f' ({quien})' if quien else ''} "
                "y no mandó la página.")
    return f"El sitio frenó la visita del servidor y no mandó la página. {e}"


def _copia_archivada(sobre: Sobre, deps: PipelineDeps, url: str) -> FetchResult:
    """La página como quedó en Internet Archive. Va por los tiers sin navegador: el archivo no
    bloquea, y lo que devuelve es el HTML de aquel día."""
    from .net import copias
    kw = {"max_tier": 1}
    if sobre.meta.get("proxy"):
        kw["proxy"] = sobre.meta["proxy"]
    _report(deps, sobre, "Buscando la última copia en Internet Archive…")
    result, copia = copias.leer(url, lambda u: deps.fetch(u, None, **kw))
    sobre.meta["copia"] = {"fuente": "Internet Archive", "cuando": copia.cuando}
    if sobre.privacy_mode is PrivacyMode.DIRECTO:
        sobre.meta["copia"]["url"] = copia.para_ver
    return result


def _gather(sobre: Sobre, deps: PipelineDeps) -> list[FetchResult]:
    """Trae la(s) página(s): crawl si se pidió y hay crawler, si no un solo fetch."""
    url = str(sobre.source_url)
    tier_hint = sobre.meta.get("tier_hint")
    crawl_depth = int(sobre.meta.get("crawl_depth", 0) or 0)
    max_pages = int(sobre.meta.get("max_pages", 1) or 1)
    overrides = _job_overrides(sobre)
    if sobre.meta.get("sin_js"):
        overrides["sin_js"] = True

    # La página la mandó la extensión de Chrome (con lo que el navegador ya veía): no se va a
    # buscar. Sin rastreo ni paginado: es esa página y nada más.
    if sobre.meta.get("html_provisto"):
        return [_pagina_provista(sobre, deps, url)]
    if sobre.meta.get("archivada"):
        return [_copia_archivada(sobre, deps, url)]

    # Modo barrer paginado: recorre TODAS las páginas (postback ASP.NET / links / ?page=)
    # y junta los hipervínculos de cada una.
    if sobre.meta.get("paginate"):
        return _sweep_pagination(sobre, deps, url, tier_hint, max_pages, overrides)

    if deps.crawl is not None and (crawl_depth > 0 or max_pages > 1):
        items = deps.crawl(
            url, tier_hint=tier_hint, max_pages=max_pages, max_depth=crawl_depth,
            scope_path=_scope_path(sobre), **overrides
        )
        if not items:
            raise FetchError("El crawl no trajo ninguna página.")
        # items pueden ser CrawlPage (con árbol) o FetchResult (tests / simple).
        if hasattr(items[0], "result"):
            from .crawl.crawler import build_tree
            _poner_de_la_pagina(sobre, deps, "tree", build_tree(items))
            return [it.result for it in items]
        return items
    try:
        return [deps.fetch(url, tier_hint, **overrides)]
    except SinTexto:
        otra = _sin_javascript(sobre, deps, url) if _releible(sobre) else None
        if otra is None:
            raise
        return [otra[0]]


def _releible(sobre: Sobre) -> bool:
    """¿Se puede volver a pedir la página de otra manera? No si la mandó la extensión, si es una
    copia archivada o si lo que muestra depende de lo que se hizo en el navegador."""
    return not any(sobre.meta.get(k) for k in
                   ("html_provisto", "archivada", "paginate", "actions", "login", "session"))


def _pedir_sin_js(sobre: Sobre, deps: PipelineDeps, url: str,
                  tier: int | None = None) -> tuple[FetchResult, str] | None:
    """(página, markdown) leyendo `url` sin JavaScript, o None si no trajo nada para leer."""
    try:
        r = deps.fetch(url, tier, **(_job_overrides(sobre) | {"sin_js": True}))
        if r.status_code >= 400 or r.meta.get("necesita_js"):
            return None
        md = _to_markdown(r, deps)[0]
    except (FetchError, ExtractError, SSRFError):
        return None
    return (r, md) if md.strip() else None


def _sin_javascript(sobre: Sobre, deps: PipelineDeps, url: str,
                    probados: list[str] | None = None) -> tuple[FetchResult, str] | None:
    """El navegador trajo la página sin texto: se prueba sin JavaScript antes de dar un error."""
    if sobre.meta.get("sin_js"):
        return None
    _report(deps, sobre, "Vino sin texto: probando sin JavaScript…")
    # Los tiers sin navegador que ya fallaron en este pedido no se repiten.
    otra = _pedir_sin_js(sobre, deps, url,
                         2 if any(p.startswith("t0") for p in probados or []) else None)
    if otra is not None:
        _avisar(sobre, "sin_js")
    return otra


def _leer_una(sobre: Sobre, deps: PipelineDeps, pagina: FetchResult) -> tuple[FetchResult, str, bool]:
    """Una página suelta → (página, markdown, si salió de una versión más completa).

    Antes de dar un error por falta de texto la pide sin JavaScript. Y si hace falta (no hay
    texto, el sitio la marca para suscriptores o se pidió sin JavaScript), mira la versión para
    imprimir o AMP que anuncie la página, y se la queda sólo si es bastante más larga."""
    error: ExtractError | None = None
    try:
        md, mejoro = _to_markdown(pagina, deps)
    except ExtractError as e:
        md, mejoro, error = "", False, e
    if not _releible(sobre) or not _looks_like_html(pagina.content_type, pagina.text):
        if error is not None:
            raise error
        return pagina, md, mejoro
    if error is not None and (pagina.tier or 0) >= 2:
        otra = _sin_javascript(sobre, deps, str(sobre.source_url), pagina.meta.get("escalation"))
        if otra is not None:
            (pagina, md), error = otra, None
    if error is not None or sobre.meta.get("sin_js") or muro_de_pago(pagina.text):
        for direccion in anunciadas(pagina.text, pagina.url):
            _report(deps, sobre, "Probando la versión para imprimir o AMP…")
            otra = _pedir_sin_js(sobre, deps, direccion)
            if otra is not None and len(otra[1].split()) > len(md.split()) * 1.2 + 60:
                _avisar(sobre, "otra_version")
                return pagina, otra[1], False
    if error is not None:
        raise error
    return pagina, md, mejoro


def _json_branch(sobre: Sobre, combined_md: str, deps: PipelineDeps) -> None:
    """Rama de extracción estructurada por LLM. Acá manda el privacy_mode (ADR-002)."""
    if deps.llm_complete is None:
        raise LLMError("La salida JSON necesita un modelo de IA configurado (menú → Modelo de IA, o "
                       "las variables LLM_API_BASE_URL/LLM_API_KEY).")
    schema = sobre.meta.get("extract_schema")
    if not schema:
        raise LLMError("La salida JSON necesita extract_schema en el job.")

    mode = sobre.privacy_mode
    mapping_ref: str | None = None

    if mode is PrivacyMode.DIRECTO:
        text_for_llm = combined_md
    elif mode is PrivacyMode.REVERSIBLE and deps.reversible is not None:
        text_for_llm, mapping_ref, n = deps.reversible.process(combined_md, sobre.rol)
        sobre.anonimizado = True
        sobre.meta["entidades_anonimizadas"] = n
    else:  # opaco (o reversible sin cripto → cae a opaco, nunca crudo)
        text_for_llm, n = deps.anonymize_opaco(combined_md)
        sobre.anonimizado = True
        sobre.meta["entidades_anonimizadas"] = n

    informe: dict = {}
    extracted = extract_structured(text_for_llm, schema, complete=deps.llm_complete,
                                   max_partes=deps.llm_max_partes, informe=informe)
    if informe.get("partes", 1) > 1:
        sobre.meta["ia_partes"] = informe["partes"]
    if informe.get("sin_leer"):
        _avisar(sobre, "ia_recorte", sin_leer=informe["sin_leer"], total=len(text_for_llm))

    # Reversible: rehidratar la salida del LLM con la tabla de mapeo (local).
    if mode is PrivacyMode.REVERSIBLE and mapping_ref and deps.reversible is not None:
        reverted = deps.reversible.revert(
            json.dumps(extracted, ensure_ascii=False), mapping_ref, sobre.rol
        )
        extracted = json.loads(reverted)

    sobre.content_json = extracted


def _safe_meta_pii(deps: PipelineDeps, records: list | None, api_urls: list | None):
    """Anonimiza records/api_urls para opaco/reversible. Fail-closed: si algo no se
    puede enmascarar, se descarta (nunca se devuelve PII cruda en estos campos).

    Antes de la auditoría 2026-06 estos dos campos salían CRUDOS aunque content_md
    estuviera enmascarado: la descarga 'registros'/'datos' y el webhook filtraban PII.
    """
    safe_recs: list = []
    safe_urls: list = []
    if records:
        try:
            anon, _ = deps.anonymize_opaco(json.dumps(records, ensure_ascii=False))
            loaded = json.loads(anon)
            safe_recs = loaded if isinstance(loaded, list) else []
        except Exception:  # noqa: BLE001 — si no se puede anonimizar, no se devuelve
            safe_recs = []
    if api_urls:
        try:
            anon, _ = deps.anonymize_opaco("\n".join(u or "" for u in api_urls))
            safe_urls = [u for u in anon.split("\n") if u]
        except Exception:  # noqa: BLE001
            safe_urls = []
    return safe_recs, safe_urls


_FILE_KINDS = ("document", "archive", "audio", "video", "image", "embed")
_FILE_CAP = {"document": 200, "archive": 200, "audio": 200, "video": 200, "image": 300, "embed": 100}


def _mask_files(deps: PipelineDeps, manifest: dict) -> None:
    """Enmascara url + name de cada archivo para opaco/reversible. Fail-closed: si no se
    puede anonimizar, vacía las listas (nunca devuelve una URL cruda con un token dentro)."""
    items = [it for k in _FILE_KINDS for it in manifest.get(k, [])]
    if not items:
        return

    def _anon_block(values: list[str]) -> list[str] | None:
        try:
            anon, _ = deps.anonymize_opaco("\n".join(v or "" for v in values))
            out = anon.split("\n")
            return out if len(out) == len(values) else None
        except Exception:  # noqa: BLE001
            return None

    urls = _anon_block([it.get("url", "") for it in items])
    names = _anon_block([it.get("name", "") for it in items])
    if urls is None or names is None:   # fail-closed
        for k in _FILE_KINDS:
            manifest[k] = []
        return
    for it, u, nm in zip(items, urls, names, strict=True):   # _anon_block garantiza el largo
        it["url"] = u
        it["name"] = nm or it.get("name", "")


def _harvest_files(deps: PipelineDeps, sobre: Sobre, pages: list[FetchResult]) -> None:
    """Olfatea archivos/media de las páginas traídas → sobre.meta['files'].

    Respeta privacy_mode: en `directo` las URLs van crudas (descargables); en
    opaco/reversible se enmascaran (fail-closed) y la descarga directa queda
    inhabilitada (la UI lo avisa). Se apaga con FILE_DOWNLOAD_MODE=off.
    """
    if getattr(deps, "file_download_mode", "both") == "off":
        return
    from .extractors.assets import harvest_assets

    merged: dict[str, list] = {k: [] for k in _FILE_KINDS}
    seen: set = set()
    for p in pages:
        try:
            man = harvest_assets(p.text or "", p.url)
        except Exception:  # noqa: BLE001 — una página que no parsea no corta el job
            continue
        for kind in _FILE_KINDS:
            for item in man.get(kind, []):
                if item["url"] in seen or len(merged[kind]) >= _FILE_CAP[kind]:
                    continue
                seen.add(item["url"])
                merged[kind].append(item)

    # Si la URL semilla del job ES de una plataforma de video o de galería (le pegaste un
    # link de YouTube/Instagram directo, no embebido), ofrecé ese media como descargable.
    seed = str(sobre.source_url)
    from .net.gallery import gallery_provider
    from .net.media import video_provider
    vprov = video_provider(seed)
    if vprov and not any(e.get("url") == seed for e in merged["embed"]):
        merged["embed"].insert(0, {
            "url": seed, "name": f"Video de {vprov.capitalize()}",
            "provider": vprov, "dl_video": True,
        })
    gprov = gallery_provider(seed)
    if gprov and not any(e.get("url") == seed and e.get("dl_gallery") for e in merged["embed"]):
        merged["embed"].insert(0, {
            "url": seed, "name": f"Galería de {gprov.capitalize()}",
            "provider": gprov, "dl_gallery": True,
        })

    total = sum(len(merged[k]) for k in _FILE_KINDS)
    if not total:
        return
    if sobre.privacy_mode is not PrivacyMode.DIRECTO:
        _mask_files(deps, merged)
        merged["masked"] = True
        total = sum(len(merged[k]) for k in _FILE_KINDS)
    merged["total"] = total
    if total:
        sobre.meta["files"] = merged


def _social_branch(sobre: Sobre, deps: PipelineDeps) -> Sobre:
    """Trae publicaciones de una red social como registros normalizados (ADR-012).

    Reusa toda la maquinaria que ya existe: navegador con sesión (para pasar el login),
    acciones (para agotar el scroll y que la timeline pida mas paginas) y captura de XHR
    (para quedarse con la API interna en vez del HTML). Lo unico propio es el extractor
    que reconoce los posts por su forma."""
    from .net import social

    url = str(sobre.source_url)
    plat = social.social_platform(url) or ""
    max_posts = int(sobre.meta.get("max_posts") or 100)
    overrides = _job_overrides(sobre)

    # El scroll se suma a las acciones del usuario (si puso un login a mano, corre primero).
    acts = list(overrides.get("actions") or [])
    acts += social.scroll_actions(max_posts)
    overrides["actions"] = acts

    if social.needs_session(plat) and not (overrides.get("session_name") or overrides.get("cookies")):
        _report(deps, sobre, f"Ojo: {plat} exige sesion iniciada; sin cookies vas a ver poco y nada")

    # Facebook rinde mucho mas por mbasic (HTML plano, sin GraphQL ofuscado).
    pedir = social.prefer_url(url)
    if pedir != url:
        _report(deps, sobre, "Usando mbasic.facebook.com: HTML plano, mas facil de leer")

    _report(deps, sobre, f"Abriendo {plat or 'la pagina'} y bajando hasta {max_posts} posts...")
    # capture_page da (html, endpoints): el JSON es lo confiable, el HTML es el plan B de
    # Facebook. Si no esta inyectado, se cae a la captura solo-JSON.
    html = ""
    if deps.capture_page is not None:
        html, endpoints = deps.capture_page(pedir, **overrides)
    else:
        endpoints = deps.capture(pedir, sobre.meta.get("tier_hint"), **overrides)
    posts = social.extract_posts(plat, endpoints, max_posts=max_posts, html=html)

    # Cascada de reparacion (ADR-014). Lo determinista primero: si saco posts, no se gasta
    # nada. Solo cuando NO sacó nada —o sea, cuando la plataforma cambió de formato— entran
    # los planes B y C.
    if not posts:
        from .net import social_ai
        _r = getattr(deps, "redis", None)
        # B) Anclas que ya aprendimos antes para esta red: determinista y gratis.
        previas = social_ai.anclas_guardadas(_r, plat)
        if previas:
            posts = social.extract_with_anchors(endpoints, previas, max_posts=max_posts,
                                                platform=plat)
            if posts:
                _report(deps, sobre, "Reparado con las anclas aprendidas antes (sin gastar IA)")
                sobre.meta["social_anclas"] = previas
        # C) Preguntarle al modelo DONDE quedaron los campos. Nunca produce los datos: solo
        # nombres de campo, que se validan contra el JSON real antes de aceptarse.
        if not posts and deps.llm_complete is not None:
            _report(deps, sobre, "No reconoci el formato; preguntandole a la IA donde quedaron")
            anclas, posts = social_ai.descubrir(endpoints, plat, deps.llm_complete,
                                                max_posts=max_posts)
            if posts:
                social_ai.guardar_anclas(_r, plat, anclas)
                sobre.meta["social_anclas"] = anclas
                sobre.meta["social_reparado_por_ia"] = True
                _report(deps, sobre, f"La IA encontro el formato nuevo: {anclas.get('texto')}. "
                                     "Queda aprendido para los proximos jobs.")

    _report(deps, sobre, f"{len(posts)} publicaciones extraidas de {len(endpoints)} endpoints")

    sobre.tier_usado = FetchTier.BROWSER
    sobre.fetched_at = datetime.now(UTC)
    sobre.meta["social_platform"] = plat
    sobre.meta["api_endpoints"] = len(endpoints)
    # Depuracion: si no salio nada, guardar una MUESTRA de lo que devolvio la plataforma. Sin
    # esto, un "0 publicaciones" es un callejon sin salida: no hay forma de ver que llego.
    if not posts or sobre.meta.get("social_debug"):
        from .net import social_ai as _sa
        try:
            _poner_de_la_pagina(sobre, deps, "social_muestra", _sa.muestra(endpoints, max_chars=6000))
            _poner_de_la_pagina(sobre, deps, "social_urls",
                                [e.get("url", "")[:200] for e in (endpoints or [])[:15]])
        except Exception:  # noqa: BLE001 — la depuracion nunca puede tumbar el job
            pass

    if not posts:
        # Sin posts no se inventa nada: se dice por que puede ser y se entrega lo crudo.
        sobre.meta["social_note"] = (
            "No se reconocieron publicaciones. Suele ser falta de sesion (login) o que la "
            "plataforma todavia no tiene extractor propio: " + ", ".join(social.supported())
        )

    _huella(sobre, deps, registros=posts)
    body = json.dumps(posts, ensure_ascii=False, indent=2)
    if sobre.privacy_mode is PrivacyMode.DIRECTO:
        sobre.content_json = {"posts": posts}
        sobre.content_md = body
        sobre.anonimizado = False
        if posts:
            sobre.meta["records"] = posts
    else:   # opaco/reversible: los posts son datos de personas, se enmascara TODO lo que sale
        anon, n = deps.anonymize_opaco(body)
        sobre.content_md = anon
        sobre.anonimizado = True
        sobre.meta["entidades_anonimizadas"] = n
    sobre.status = JobStatus.OK
    return sobre


def _capture_branch(sobre: Sobre, deps: PipelineDeps) -> Sobre:
    """Captura los endpoints JSON/XHR ocultos y los entrega. Respeta privacy_mode."""
    url = str(sobre.source_url)
    tier_hint = sobre.meta.get("tier_hint")
    overrides = _job_overrides(sobre)
    _report(deps, sobre, "Renderizando con browser y capturando el API/XHR…")
    endpoints = deps.capture(url, tier_hint, **overrides)
    _report(deps, sobre, f"{len(endpoints)} endpoints de datos capturados")
    sobre.tier_usado = FetchTier.BROWSER
    sobre.fetched_at = datetime.now(UTC)
    sobre.meta["api_endpoints"] = len(endpoints)
    api_urls = [e.get("url") for e in endpoints[:20]]
    # Aplana el endpoint más jugoso (el primero, ya rankeado) a registros limpios.
    records = []
    if endpoints and endpoints[0].get("json") is not None:
        from .extractors.records import flatten_records
        records = flatten_records(endpoints[0]["json"])
    body = json.dumps(endpoints, ensure_ascii=False, indent=2)
    # Con registros se comparan los registros (lo demás que devuelve la página suele ser
    # ruido que cambia en cada visita); sin registros, todo lo que se capturó.
    _huella(sobre, deps, texto=None if records else body, registros=records)

    if sobre.privacy_mode is PrivacyMode.DIRECTO:
        sobre.content_json = {"endpoints": endpoints}
        sobre.content_md = body
        sobre.anonimizado = False
        sobre.meta["api_urls"] = api_urls
        if records:
            sobre.meta["records"] = records
    else:  # opaco/reversible: enmascara TODO lo que sale (content + records + api_urls)
        anon, n = deps.anonymize_opaco(body)
        sobre.content_md = anon
        sobre.anonimizado = True
        sobre.meta["entidades_anonimizadas"] = n
        safe_recs, safe_urls = _safe_meta_pii(deps, records, api_urls)
        sobre.meta["api_urls"] = safe_urls
        if safe_recs:
            sobre.meta["records"] = safe_recs

    sobre.status = JobStatus.OK if endpoints else JobStatus.ERROR
    if not endpoints:
        sobre.error = (
            "Solo se vieron endpoints de telemetría/tracking, no un API de datos. "
            "Probable: la página está gateada (login/ubicación) o el dato necesita "
            "interacción (buscar/filtrar). Probá con cookies de sesión o el tier browser."
        )
    if deps.persist is not None:
        deps.persist(sobre)
    if deps.metrics is not None:
        deps.metrics.inc_job(sobre.status.value)
    log.info("captura API", extra={"job_id": sobre.job_id, "endpoints": len(endpoints)})
    return sobre


_TARANTULA_HARD_CAP = 25   # tope duro de nodos: un browser por nodo es caro


def _tarantula_branch(sobre: Sobre, deps: PipelineDeps) -> Sobre:
    """Araña profunda: BFS donde CADA nodo se renderiza y se le captura el JSON/XHR.
    Arma un árbol de DATOS (no de links). Tope duro de nodos por costo."""
    from collections import deque

    from .crawl.discovery import extract_links

    url = str(sobre.source_url)
    overrides = _job_overrides(sobre)
    # La sesión y las acciones van en cada nodo, como en el rastreo común.
    cap_kw = {k: overrides[k] for k in ("proxy", "cookies", "actions", "session_name",
                                        "session_owner") if k in overrides}
    max_pages = min(int(sobre.meta.get("max_pages", 10) or 10), _TARANTULA_HARD_CAP)
    max_depth = int(sobre.meta.get("crawl_depth", 1) or 1)

    scope_path = _scope_path(sobre)
    seen = {url}
    nodes: dict[str, dict] = {}
    order: list[str] = []
    queue = deque([(url, 0, None)])
    total_endpoints = total_bytes = 0

    from urllib.parse import urlsplit
    while queue and len(order) < max_pages:
        if deps.max_total_bytes and total_bytes >= deps.max_total_bytes:
            break
        u, depth, parent = queue.popleft()
        # El camino de la página puede nombrar a alguien: sólo se muestra en modo directo.
        donde = (f": {urlsplit(u).path or '/'}"
                 if sobre.privacy_mode is PrivacyMode.DIRECTO else "")
        _report(deps, sobre, f"Nodo {len(order) + 1}/{max_pages}{donde}")
        try:
            html, endpoints = deps.capture_page(u, **cap_kw)
        except Exception as e:  # noqa: BLE001 — un nodo que falla no corta la araña
            log.info("tarantula: nodo falló", extra={"url": u, "error": type(e).__name__})
            continue
        total_endpoints += len(endpoints)
        total_bytes += len(html or "") + sum(int(e.get("bytes") or 0) for e in endpoints)
        # El contenido REAL de la subpágina: el HTML renderizado → markdown limpio.
        # Sin esto el nodo solo tendría el JSON/XHR capturado (que en sitios gateados
        # o con API cifrada es ruido). Así cada link trae su texto, pase lo que pase.
        node_md = ""
        try:
            node_md = deps.extract(html, u) if html else ""
        except Exception:  # noqa: BLE001 — un nodo sin markdown no corta la araña
            node_md = ""
        # Registros de este nodo (del endpoint de datos más grande, si lo hay).
        node_recs = []
        node_best = max((e for e in endpoints if e.get("json") is not None),
                        key=lambda e: e.get("bytes", 0), default=None)
        if node_best is not None:
            from .extractors.records import flatten_records
            node_recs = flatten_records(node_best["json"])
        nodes[u] = {"url": u, "depth": depth, "parent": parent,
                    "markdown": node_md, "records": node_recs,
                    "endpoints": endpoints, "children": []}
        order.append(u)
        if depth < max_depth and len(order) < max_pages:
            for link in extract_links(html, u, same_domain=True,
                                      drop_chrome=True, scope_path=scope_path):
                if link not in seen:
                    seen.add(link)
                    queue.append((link, depth + 1, u))

    if not order:
        sobre.status = JobStatus.ERROR
        sobre.error = "La tarántula no pudo capturar ningún nodo (¿sitio gateado/bloqueado?)."
        if deps.metrics is not None:
            deps.metrics.inc_job("error")
        return sobre

    # Árbol padre→hijos con los datos (endpoints) de cada nodo.
    roots = []
    for u in order:
        node = nodes[u]
        p = nodes.get(node["parent"]) if node["parent"] else None
        (p["children"] if p and p is not node else roots).append(node)
    tree = roots[0] if len(roots) == 1 else {"url": url, "depth": -1, "endpoints": [], "children": roots}

    # Árbol de DISPLAY para meta/UI: solo url/depth/conteos, SIN cuerpos.
    def _strip(n):
        return {"url": n["url"], "depth": n["depth"],
                "endpoints_count": len(n.get("endpoints", [])),
                "markdown_chars": len(n.get("markdown", "") or ""),
                "records_count": len(n.get("records", []) or []),
                "children": [_strip(c) for c in n.get("children", [])]}

    sobre.tier_usado = FetchTier.BROWSER
    sobre.fetched_at = datetime.now(UTC)
    total_md = sum(len(n.get("markdown", "") or "") for n in nodes.values())
    sobre.meta.update({"nodos": len(order), "api_endpoints": total_endpoints,
                       "markdown_total_chars": total_md})
    _poner_de_la_pagina(sobre, deps, "tree", _strip(tree))
    if queue and deps.max_total_bytes and total_bytes >= deps.max_total_bytes:
        _avisar(sobre, "tope_bytes", mb=deps.max_total_bytes // (1024 * 1024))
    # Registros de TODA la araña: junta los de cada nodo (ya aplanados arriba).
    all_recs = [r for u in order for r in nodes[u].get("records", [])]

    full = json.dumps({"tree": tree}, ensure_ascii=False, indent=2)
    # La huella: los registros y además el texto de cada página, línea por línea. Sin
    # registros, también lo que se capturó de cada nodo.
    texto_nodos = "\n".join(nodes[u].get("markdown") or "" for u in order)
    if not all_recs:
        texto_nodos += "\n" + json.dumps([nodes[u].get("endpoints") for u in order],
                                         ensure_ascii=False, indent=2)
    _huella(sobre, deps, texto=texto_nodos, registros=all_recs)
    if sobre.privacy_mode is PrivacyMode.DIRECTO:
        sobre.content_json = {"tree": tree}        # datos crudos
        sobre.anonimizado = False
        if all_recs:
            sobre.meta["records"] = all_recs
    else:
        anon, n = deps.anonymize_opaco(full)        # enmascara la PII de los cuerpos
        sobre.content_md = anon
        sobre.anonimizado = True
        sobre.meta["entidades_anonimizadas"] = n
        # records también enmascarados (fail-closed).
        safe_recs, _ = _safe_meta_pii(deps, all_recs, None)
        if safe_recs:
            sobre.meta["records"] = safe_recs
    sobre.status = JobStatus.OK
    if deps.persist is not None:
        deps.persist(sobre)
    if deps.metrics is not None:
        deps.metrics.inc_job("ok")
    log.info("tarantula ok", extra={"job_id": sobre.job_id, "nodos": len(order),
                                    "endpoints": total_endpoints})
    return sobre


def process_job(sobre: Sobre, deps: PipelineDeps) -> Sobre:
    """Procesa un job de punta a punta. Nunca lanza: las fallas quedan en el sobre."""
    sobre.status = JobStatus.EN_PROCESO
    url = str(sobre.source_url)
    log.info("job en proceso", extra={"job_id": sobre.job_id, "url": url})

    try:
        _report(deps, sobre, "Procesando el pedido…")
        # Tarántula: araña profunda que captura el JSON/XHR de CADA nodo → árbol de datos.
        if sobre.meta.get("tarantula") and deps.capture_page is not None:
            return _tarantula_branch(sobre, deps)

        # Redes sociales (ADR-012): posts como registros. Va ANTES de la captura genérica
        # porque es un caso especial de ella: misma técnica, extractor propio.
        if sobre.meta.get("social") and deps.capture is not None:
            return _social_branch(sobre, deps)

        # Keystone (ADR-010): capturar el API/XHR oculto en vez de pelear el HTML.
        if sobre.meta.get("capture_api") and deps.capture is not None:
            return _capture_branch(sobre, deps)

        pages = _gather(sobre, deps)
        _harvest_actions(sobre, deps, pages)
        first = pages[0]
        sobre.tier_usado = FetchTier(first.tier) if first.tier is not None else FetchTier.ESTATICO
        sobre.fetched_at = datetime.now(UTC)
        _kb = sum(len(p.content) for p in pages) / 1024
        _report(deps, sobre, f"Traído: tier {int(sobre.tier_usado)} · {len(pages)} pág · {_kb:.0f} KB")
        if len(pages) > 1 and deps.max_total_bytes and _kb * 1024 >= deps.max_total_bytes:
            _avisar(sobre, "tope_bytes", mb=deps.max_total_bytes // (1024 * 1024))
        if any(p.meta.get("necesita_js") for p in pages):
            _avisar(sobre, "necesita_js")

        _report(deps, sobre, "Convirtiendo a markdown…")
        sections, completas = [], 0
        if len(pages) == 1:
            first, md, completas = _leer_una(sobre, deps, first)
            pages, sections = [first], [(first.url, md)]
            sobre.tier_usado = FetchTier(first.tier) if first.tier is not None else sobre.tier_usado
        else:
            for p in pages:
                md, mejoro = _to_markdown(p, deps)
                sections.append((p.url, md))
                completas += mejoro
        if completas:
            _avisar(sobre, "version_completa")
        elif len(pages) == 1 and not sobre.meta.get("archivada") and muro_de_pago(first.text):
            _avisar(sobre, "suscriptores")
        combined = bundle_pages(sections) if len(sections) > 1 else sections[0][1]
        if not combined or not combined.strip():
            raise ExtractError("No se encontró contenido utilizable.")
        # También con salida JSON: se compara lo que se trajo, no lo que redactó el modelo
        # (que puede decir lo mismo de otra manera en cada corrida).
        _huella(sobre, deps, texto=combined)

        if sobre.output_format is OutputFormat.JSON:
            _report(deps, sobre, "Extrayendo datos con el LLM…")
            _json_branch(sobre, combined, deps)
        else:
            # El privacy_mode manda también en la rama local (ADR-002, rev. 2026-06-18):
            #   directo            → crudo, NO pasa por Anonimal (solo data no sensible)
            #   opaco / reversible → enmascarado opaco con marcadores estables (fail-closed)
            if sobre.privacy_mode is PrivacyMode.DIRECTO:
                body, n_entidades = combined, 0
                sobre.anonimizado = False
            else:
                _report(deps, sobre, "Anonimizando (Anonimal)…")
                body, n_entidades = deps.anonymize_opaco(combined)
                sobre.anonimizado = True
            if sobre.output_format is OutputFormat.LLMS_TXT:
                body = to_llms_txt(body, title=title_from_markdown(body), source_url=url)
            sobre.content_md = body
            sobre.meta["entidades_anonimizadas"] = n_entidades
            # Spider/crawl en directo: además del bundle, el contenido POR PÁGINA estructurado
            # (para que la descarga "datos" traiga el contenido de cada link).
            if len(sections) > 1 and sobre.privacy_mode is PrivacyMode.DIRECTO:
                sobre.content_json = {"pages": [{"url": u, "markdown": md} for u, md in sections]}

        # Manifiesto de archivos/media descargables (FILE_DOWNLOAD_MODE).
        _report(deps, sobre, "Buscando archivos y media descargables…")
        _harvest_files(deps, sobre, pages)

        sobre.status = JobStatus.OK
        sobre.meta.update(
            {
                "http_status": first.status_code,
                "content_type": first.content_type,
                "bytes": sum(len(p.content) for p in pages),
                "paginas": len(pages),
                "tier_name": first.meta.get("tier_name"),
                "escalation": first.meta.get("escalation", []),
                "proxied": bool(first.proxy_used),
            }
        )
        # La dirección que pidió la persona ya es suya; adonde la llevó el sitio, no.
        if first.url == url:
            sobre.meta["final_url"] = url
        else:
            _poner_de_la_pagina(sobre, deps, "final_url", first.url)
        if deps.persist is not None:
            deps.persist(sobre)
        if deps.index_content is not None:
            deps.index_content(sobre)
        if deps.metrics is not None:
            deps.metrics.inc_job("ok")
            deps.metrics.inc_tier(int(sobre.tier_usado) if sobre.tier_usado is not None else None)
        log.info("job ok", extra={"job_id": sobre.job_id, "paginas": len(pages),
                                  "tier": int(sobre.tier_usado)})

    except Cancelado:
        # Lo que se había traído hasta acá no se entrega a medias.
        sobre.content_md = sobre.content_json = None
        for _k in _DE_LA_PAGINA:
            sobre.meta.pop(_k, None)
        sobre.status = JobStatus.ERROR
        sobre.error = "Cancelado."
        sobre.meta["cancelado"] = True
        if deps.metrics is not None:
            deps.metrics.inc_job("cancelado")
        log.info("job cancelado", extra={"job_id": sobre.job_id})
    except (FetchError, ExtractError, LLMError) as e:
        sobre.status = JobStatus.ERROR
        sobre.error = str(e)
        if isinstance(e, BlockedError) and not sobre.meta.get("archivada"):
            sobre.error = _por_que_lo_frenaron(e)
            sobre.meta["frenado"] = True        # la pantalla ofrece mandarla desde el navegador
        elif sobre.meta.get("de_tu_chrome") and not isinstance(e, LLMError):
            # Se abrió en el Chrome de la persona pero no trajo la nota: se puede repetir.
            if isinstance(e, ExtractError):
                sobre.error = f"La página que leyó tu Chrome no trae texto. {e}"
            sobre.meta["frenado"] = True
        if deps.metrics is not None:
            deps.metrics.inc_job("error")
        log.info("job error", extra={"job_id": sobre.job_id, "error": str(e)})
    except AnonimalError as e:
        # Fail-closed: NO devolver contenido crudo si no se pudo anonimizar.
        sobre.content_md = None
        sobre.content_json = None
        sobre.anonimizado = False
        # También los campos derivados de meta que podrían llevar PII cruda.
        for _k in _DE_LA_PAGINA:
            sobre.meta.pop(_k, None)
        sobre.status = JobStatus.ERROR
        sobre.error = f"Anonimización falló, no se devuelve contenido: {e}"
        if deps.metrics is not None:
            deps.metrics.inc_job("error")
        log.warning("fail-closed: anonimización falló", extra={"job_id": sobre.job_id})
    except SSRFError as e:
        # NO ES UN ERROR INESPERADO Y NO PUEDE CAER EN EL CATCH-ALL DE ABAJO.
        #
        # El catch-all esconde str(e) a propósito —el mensaje de una excepción
        # que nadie previó puede llevar rutas o internals— y eso está bien. Pero
        # SSRFError es un error de dominio, PREVISTO, y su mensaje es seguro:
        # lleva sólo el host que el propio llamador pidió.
        #
        # LO QUE COSTÓ ESCONDERLO, medido el 2026-08-25: el colector del Boletín
        # Oficial de Oculum figuraba caído con "Error inesperado: SSRFError." y
        # nada más. La URL era pública y sana; lo que fallaba era el DNS del
        # contenedor. Con el nombre de la clase pelado, el diagnóstico mandaba a
        # revisar la URL, que era exactamente lo que no había que tocar.
        sobre.status = JobStatus.ERROR
        sobre.error = str(e)
        if deps.metrics is not None:
            deps.metrics.inc_job("error")
        log.warning(
            "job rechazado por el guard de destino",
            extra={"job_id": sobre.job_id, "clase": type(e).__name__, "error": str(e)},
        )
    except Exception as e:  # noqa: BLE001 — red de seguridad: nunca tumbar el worker
        sobre.status = JobStatus.ERROR
        sobre.error = f"Error inesperado: {type(e).__name__}."
        if deps.metrics is not None:
            deps.metrics.inc_job("error")
        log.exception("job error inesperado", extra={"job_id": sobre.job_id})

    return sobre
