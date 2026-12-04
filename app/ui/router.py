"""Router de UI. Se monta SOLO en APP_MODE=standalone (ADR-001).

Sirve la página (sin build step) y sus estáticos, que hablan con el mismo REST de la
Capa 0. El pipeline es idéntico al de sidekick; lo único propio es esta cara.

`index.html` trae el armazón y el marcado; los estilos propios y el script viven en
`static/` y se sirven bajo `/ui/`. No hay paso de compilación: lo que está en disco es lo
que carga el navegador.
"""
from __future__ import annotations

import hashlib
import html
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, Response

_INDEX = Path(__file__).parent / "index.html"
_I18N = Path(__file__).parent / "i18n.js"
_CSS = Path(__file__).parent / "escriba-ui.css"
_STATIC = Path(__file__).parent / "static"
# Lo único que `/ui/` entrega. Una extensión que no está acá es un 404 aunque el archivo exista.
_TIPOS = {".css": "text/css; charset=utf-8", ".js": "application/javascript; charset=utf-8"}


def _estatico(ruta: str) -> Path | None:
    """El archivo de `static/` que corresponde a `ruta`, o None si no hay que servirlo.

    La ruta llega ya decodificada (un `%2e%2e` es un `..`), así que se valida tramo por
    tramo y además se comprueba que, resuelta, siga adentro de la carpeta."""
    tramos = ruta.split("/")
    if any(not t or t.startswith(".") or "\\" in t or ":" in t for t in tramos):
        return None
    if Path(tramos[-1]).suffix not in _TIPOS:
        return None
    raiz = _STATIC.resolve()
    archivo = raiz.joinpath(*tramos).resolve()
    if not archivo.is_relative_to(raiz) or not archivo.is_file():
        return None
    return archivo


def build_ui_router(escriba_web_url: str = "", auth_mode: str = "local") -> APIRouter:
    router = APIRouter()

    # Inyecta el sitio de Escriba (ESCRIBA_WEB_URL) en el <meta> al arrancar. Vacío → "/".
    page = _INDEX.read_text(encoding="utf-8").replace(
        '<meta name="fb-escriba-url" content="" />',
        f'<meta name="fb-escriba-url" content="{html.escape(escriba_web_url, quote=True)}" />',
    )
    # Modo de auth: en 'federado' la pantalla de login muestra "Entrar con Lockatus"
    # (delega en el hub) en vez del campo de clave por rol.
    page = page.replace(
        '<meta name="fb-auth-mode" content="" />',
        f'<meta name="fb-auth-mode" content="{html.escape(auth_mode, quote=True)}" />',
    )

    @router.get("/", response_class=HTMLResponse, include_in_schema=False)
    async def index() -> str:
        return page

    @router.get("/i18n.js", include_in_schema=False)
    async def i18n() -> Response:
        return Response(_I18N.read_text(encoding="utf-8"),
                        media_type="application/javascript; charset=utf-8")

    @router.get("/escriba-ui.css", include_in_schema=False)
    async def escriba_ui_css() -> Response:
        # Sistema de diseño canónico de la Suite (branding/escriba-ui.css). Se importa
        # ANTES del CSS propio en index.html; lo único que la app agrega es su acento.
        return Response(_CSS.read_text(encoding="utf-8"),
                        media_type="text/css; charset=utf-8")

    @router.get("/ui/{ruta:path}", include_in_schema=False)
    async def estatico(ruta: str, request: Request) -> Response:
        archivo = _estatico(ruta)
        if archivo is None:
            raise HTTPException(status_code=404)
        cuerpo = archivo.read_bytes()
        # `no-cache` = el navegador pregunta siempre; con el ETag la respuesta es un 304
        # corto mientras el archivo no cambie. Así una versión nueva nunca queda a medias.
        cabeceras = {"Cache-Control": "no-cache",
                     "ETag": '"' + hashlib.sha256(cuerpo).hexdigest()[:24] + '"'}
        if request.headers.get("if-none-match") == cabeceras["ETag"]:
            return Response(status_code=304, headers=cabeceras)
        return Response(cuerpo, media_type=_TIPOS[archivo.suffix], headers=cabeceras)

    return router
