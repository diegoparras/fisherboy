"""Lo que comparten las rutas de la API: la configuración, la cola y un par de controles.

`create_app` arma un `Contexto` por app y se lo pasa a cada módulo de `app/api/`. No hay
globales de módulo: cada app tiene el suyo (los tests arman muchas apps distintas).
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from fastapi import HTTPException, Request

from ..ajustes_ia import AjustesIA
from ..config import Settings
from ..queue import JobQueue
from ..security import auth


@dataclass(frozen=True)
class Contexto:
    settings: Settings
    # Perezosas las dos: la cola (y con ella Redis) se resuelve recién cuando una ruta la usa.
    queue: Callable[[], JobQueue]
    ajustes_ia: Callable[[], AjustesIA]

    def download_enabled(self) -> None:
        """Corta con 403 si la descarga vía Fisherboy está apagada. La usan descargas y redes."""
        if self.settings.file_download_mode in ("off", "direct"):
            raise HTTPException(status_code=403,
                                detail="La descarga vía Fisherboy está deshabilitada (FILE_DOWNLOAD_MODE).")

    def login_store(self):
        """El mismo store de sesiones que usan los jobs, para que lo guardado sirva allá."""
        from ..fetchers.session_store import BrowserSessionStore
        return BrowserSessionStore(self.queue()._r, ttl_s=self.settings.browser_session_ttl_s)

    def login_ident(self, request: Request) -> str:
        """Dueño de la sesión de login. Namespacea igual que en los jobs."""
        role, jti = auth.identity_from_request(request)
        if role is None:
            raise HTTPException(status_code=401, detail="Necesitás iniciar sesión.")
        if not auth.caps_for(role).get("capture"):
            raise HTTPException(status_code=403,
                                detail=f"Tu rol '{role}' no habilita abrir un navegador.")
        return str(jti or role)
