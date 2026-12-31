"""Lo que comparten las rutas de la API: la configuración, la cola y un par de controles.

`create_app` arma un `Contexto` por app y se lo pasa a cada módulo de `app/api/`. No hay
globales de módulo: cada app tiene el suyo (los tests arman muchas apps distintas).
"""
from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass

from fastapi import HTTPException, Request

from ..ajustes_ia import AjustesIA
from ..almacen import Almacen
from ..config import Settings
from ..disparador import Disparador
from ..historial import Historial
from ..lotes import Lotes
from ..programados import Programados
from ..proxies_guardados import ProxiesGuardados
from ..queue import JobQueue
from ..recetas import Recetas
from ..recolector import Recolector
from ..security import auth
from ..security.ssrf import SSRFError, validate_proxy_url
from ..vinculos import PREFIJO, Vinculo, Vinculos

SIN_VINCULOS = "La extensión necesita DATA_DIR (un volumen) y SECRET_KEY en el servidor."


@dataclass(frozen=True)
class Contexto:
    settings: Settings
    # Perezosas las dos: la cola (y con ella Redis) se resuelve recién cuando una ruta la usa.
    queue: Callable[[], JobQueue]
    ajustes_ia: Callable[[], AjustesIA]
    almacen: Almacen        # lo que sobrevive a un reinicio (opcional: ver app/almacen.py)
    historial: Historial    # lo scrapeado que queda guardado (vive en el almacén)
    recolector: Recolector  # pasa al historial lo que el worker avisa que terminó
    lotes: Lotes            # los lotes (en Redis) y el hilo que los mete en la cola de a tandas
    programados: Programados  # los trabajos que se repiten solos (viven en el almacén)
    disparador: Disparador  # el hilo que pone en la cola los programados que vencieron
    recetas: Recetas        # la biblioteca de recetas del agente (vive en el almacén)
    proxies: ProxiesGuardados   # los proxies que guardó cada dueño, cifrados (almacén)
    vinculos: Vinculos | None = None  # los navegadores con la extensión vinculada (almacén)

    def download_enabled(self) -> None:
        """Corta con 403 si la descarga vía Fisherboy está apagada. La usan descargas y redes."""
        if self.settings.file_download_mode in ("off", "direct"):
            raise HTTPException(status_code=403,
                                detail="La descarga vía Fisherboy está deshabilitada (FILE_DOWNLOAD_MODE).")

    def proxy_real(self, dueno: str | None, proxy) -> str:
        """La dirección del proxy que vino en el pedido: si es `guardado:<nombre>`, la que ese
        dueño tiene guardada. 400 si no tiene uno con ese nombre. Falta revisarla."""
        try:
            return self.proxies.resolver(dueno, str(proxy or "").strip())
        except ValueError as e:
            raise HTTPException(status_code=400, detail=f"proxy inválido: {e}") from e

    def proxy_valido(self, proxy, request: Request | None = None) -> str:
        """El proxy que vino en el pedido, ya revisado; "" si no vino ninguno. Con `request`
        acepta también `guardado:<nombre>`, el de quien pide.

        El tráfico sale POR el proxy, así que uno que apunte a la red interna serviría para
        alcanzarla esquivando la denylist del destino. Toda ruta que acepte un proxy del
        pedido lo pasa por acá (los trabajos encolados hacen lo mismo al admitirse)."""
        proxy = str(proxy or "").strip()
        if request is not None:
            proxy = self.proxy_real(auth.dueno_de(request), proxy)
        if not proxy:
            return ""
        try:
            validate_proxy_url(proxy, allow_private=self.settings.allow_private_targets)
        except SSRFError as e:
            raise HTTPException(status_code=400, detail=f"proxy inválido: {e}") from e
        return proxy

    def login_store(self):
        """Las sesiones guardadas: la copia de trabajo en Redis (la que ve el worker) y, si
        hay dónde, el original cifrado en el almacén. Misma interfaz que el store de Redis."""
        from ..fetchers.session_store import BrowserSessionStore
        from ..sesiones_guardadas import SesionesGuardadas
        ttl = self.settings.browser_session_ttl_s
        return SesionesGuardadas(BrowserSessionStore(self.queue()._r, ttl_s=ttl),
                                 self.almacen, self.settings.secret_key, ttl)

    def sesiones_persistentes(self) -> bool:
        """¿Una sesión guardada sobrevive a un reinicio? Hace falta el almacén, una
        `SECRET_KEY` para cifrar y que `DATA_DIR` sea un volumen de verdad: una carpeta de
        adentro del contenedor se va con él. No toca Redis."""
        from ..sesiones_guardadas import hay_donde_guardar
        return (hay_donde_guardar(self.almacen, self.settings.secret_key)
                and os.path.ismount(self.settings.data_dir))

    def login_ident(self, request: Request) -> str:
        """Dueño de una ventana de navegador (login en pantalla, VNC, agente) y de la sesión
        que guarde. Es el mismo dueño que el de los trabajos (`auth.dueno_de`), así lo que se
        guarda acá lo encuentran después, también tras volver a entrar."""
        role = auth.role_from_request(request)
        if role is None:
            raise HTTPException(status_code=401, detail="Necesitás iniciar sesión.")
        if not auth.caps_for(role).get("capture"):
            raise HTTPException(status_code=403,
                                detail=f"Tu rol '{role}' no habilita abrir un navegador.")
        dueno = auth.dueno_de(request)
        if dueno is None:       # no debería pasar: ningún rol anónimo tiene `capture`
            raise HTTPException(status_code=401, detail="Necesitás iniciar sesión.")
        return dueno

    def vinculo(self, request: Request) -> Vinculo:
        """El vínculo de la extensión que hace el pedido. Sólo cuenta `Authorization: Bearer
        fbx_...`: la cookie de sesión no abre las rutas de la extensión (si no, cualquier
        sitio podría mandar páginas en nombre de quien tenga Fisherboy abierto)."""
        cabecera = request.headers.get("authorization", "")
        token = cabecera[7:].strip() if cabecera.lower().startswith("bearer ") else ""
        if not token.startswith(PREFIJO):
            raise HTTPException(status_code=401, detail="Vinculá la extensión desde Fisherboy.")
        if self.vinculos is None or not self.vinculos.disponible():
            raise HTTPException(status_code=503, detail=SIN_VINCULOS)
        v = self.vinculos.verificar(token)
        if v is None:
            raise HTTPException(status_code=401, detail="Este vínculo ya no vale: vinculá la "
                                                        "extensión de nuevo desde Fisherboy.")
        return v
