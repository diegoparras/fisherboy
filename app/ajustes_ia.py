"""Modelo de IA configurable desde la pantalla.

Este módulo es el único que sabe dónde vive la configuración del modelo de IA:

- **La verdad** es un archivo (`DATA_DIR/ajustes.json`) que sólo escribe la API. Montando un
  volumen en `DATA_DIR`, sobrevive a un redespliegue.
- **El worker** no comparte disco con la API: lee una copia en Redis que la API publica al
  guardar, al borrar y cada vez que encola un trabajo si falta.
- **Lo vigente** = el archivo si existe y se puede leer; si no, las variables de entorno
  (`LLM_API_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL`, `LLM_PROVIDER`); si no, nada.

La clave se guarda cifrada (Fernet, con una clave derivada de `SECRET_KEY`) y nunca sale en
una respuesta, un log ni un `repr`. Si ya está en el entorno, no se copia: el archivo guarda
proveedor y modelo, y la clave se sigue leyendo del entorno.
"""
from __future__ import annotations

import base64
import json
import os
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from urllib.parse import urlsplit

from .logging import get_logger

log = get_logger("fisherboy.ajustes_ia")

ARCHIVO = "ajustes.json"
CLAVE_REDIS = "fisherboy:ajustes:ia"
MARCA_WORKER = "fisherboy:ajustes:ia:worker_error"
_MARCA_TTL_S = 3600
_INFO_HKDF = b"fisherboy/ajustes-ia/v1"

# Proveedor → URL fija. "" = no usa URL (SDK propio). None = la escribe el operador.
PROVEEDORES: dict[str, str | None] = {
    "openrouter": "https://openrouter.ai/api/v1",
    "openai": "https://api.openai.com/v1",
    "anthropic": "",
    "otro": None,
}
MODELO_SUGERIDO: dict[str, str] = {
    "openrouter": "", "openai": "", "anthropic": "claude-opus-5-5", "otro": "",
}
_MAX_MODELO = 200
_MAX_CLAVE = 500
_MIN_CLAVE_PARA_MOSTRAR_FINAL = 20


class AjusteInvalido(ValueError):
    """Lo que se quiso guardar no es válido. El mensaje es para mostrarle a la persona."""


class NoSePudoGuardar(Exception):
    """El archivo no se pudo escribir (carpeta inexistente, sin permisos, disco lleno)."""


class ConfigIlegible(Exception):
    """Hay algo guardado, pero no se puede usar. `codigo` dice por qué."""

    def __init__(self, codigo: str):
        super().__init__(codigo)
        self.codigo = codigo


@dataclass(frozen=True)
class ConfigIA:
    proveedor: str
    base_url: str
    modelo: str
    clave: str = field(repr=False)        # nunca en un repr ni en un log
    origen: str = "entorno"               # pantalla | entorno
    origen_clave: str = "entorno"         # pantalla | entorno


# --- cifrado ------------------------------------------------------------------------------
def _fernet(secreto: str):
    from cryptography.fernet import Fernet
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    derivada = HKDF(algorithm=hashes.SHA256(), length=32, salt=None,
                    info=_INFO_HKDF).derive(secreto.encode("utf-8"))
    return Fernet(base64.urlsafe_b64encode(derivada))


def _cifrar(clave: str, secreto: str) -> str:
    return _fernet(secreto).encrypt(clave.encode("utf-8")).decode("ascii")


def _descifrar(cifrada: str, secreto: str) -> str:
    if not secreto:
        raise ConfigIlegible("clave_ilegible")
    try:
        return _fernet(secreto).decrypt(cifrada.encode("ascii")).decode("utf-8")
    except Exception:  # noqa: BLE001 — token inválido, otra SECRET_KEY, texto roto
        raise ConfigIlegible("clave_ilegible") from None


# --- validación ---------------------------------------------------------------------------
def _sin_barra(url: str) -> str:
    return (url or "").strip().rstrip("/")


def validar_url(base_url: str, settings) -> str:
    """URL de un servicio «otro compatible». Exige https, sin usuario ni clave, sin consulta
    ni fragmento, y que no apunte a la red interna. Devuelve la URL sin la barra final."""
    url = _sin_barra(base_url)
    if not url:
        raise AjusteInvalido("Falta la URL del servicio.")
    try:
        p = urlsplit(url)
        _ = p.port
    except ValueError:
        raise AjusteInvalido("La URL no es válida.") from None
    if p.scheme.lower() not in ("http", "https") or not p.hostname:
        raise AjusteInvalido("La URL tiene que empezar con https://")
    if p.username or p.password:
        raise AjusteInvalido("La URL no puede llevar usuario ni clave.")
    if p.query or p.fragment:
        raise AjusteInvalido("La URL no puede llevar parámetros ni «#».")
    if settings.allow_private_targets:          # sólo desarrollo y pruebas
        return url
    if p.scheme.lower() != "https":
        raise AjusteInvalido("La URL tiene que empezar con https://")
    from .security.ssrf import SSRFError, resolve_and_validate
    try:
        resolve_and_validate(url, allow_private=False)
    except SSRFError as e:
        raise AjusteInvalido(f"No se puede usar esa dirección: {e}") from None
    return url


def _validar_modelo(modelo: str) -> str:
    m = (modelo or "").strip()
    if not m:
        raise AjusteInvalido("Falta el nombre del modelo.")
    if len(m) > _MAX_MODELO or any(c.isspace() or ord(c) < 32 for c in m):
        raise AjusteInvalido("El nombre del modelo no es válido (sin espacios, hasta "
                             f"{_MAX_MODELO} caracteres).")
    return m


def _validar_clave(clave: str) -> str:
    c = (clave or "").strip()
    if len(c) > _MAX_CLAVE or any(ch.isspace() or ord(ch) < 32 for ch in c):
        raise AjusteInvalido("La clave no es válida (sin espacios ni saltos de línea).")
    return c


# --- del entorno y de lo guardado ---------------------------------------------------------
def del_entorno(settings) -> ConfigIA | None:
    """La configuración que dan las variables de entorno, o None si no alcanza."""
    clave = (settings.llm_api_key or "").strip()
    if not clave:
        return None
    modelo = (settings.llm_model or "").strip()
    if settings.llm_provider == "anthropic":
        return ConfigIA("anthropic", "", modelo, clave)
    url = _sin_barra(settings.llm_api_base_url)
    if not url:
        return None
    proveedor = next((p for p, fija in PROVEEDORES.items() if fija and fija == url), "otro")
    return ConfigIA(proveedor, url, modelo, clave)


def _mismo_destino(a: ConfigIA | None, proveedor: str, base_url: str) -> bool:
    return a is not None and a.proveedor == proveedor and _sin_barra(a.base_url) == _sin_barra(base_url)


def _parsear(crudo: str | bytes | None) -> dict:
    """El JSON guardado, validado en su forma. Lanza ConfigIlegible('archivo_roto')."""
    try:
        if isinstance(crudo, bytes):
            crudo = crudo.decode("utf-8")
        data = json.loads(crudo or "")
    except (ValueError, UnicodeDecodeError):
        raise ConfigIlegible("archivo_roto") from None
    if not isinstance(data, dict):
        raise ConfigIlegible("archivo_roto")
    proveedor, modelo = data.get("proveedor"), data.get("modelo")
    base_url, cifrada = data.get("base_url", ""), data.get("clave_cifrada", "")
    if (proveedor not in PROVEEDORES or not isinstance(modelo, str) or not modelo.strip()
            or not isinstance(base_url, str) or not isinstance(cifrada, str)):
        raise ConfigIlegible("archivo_roto")
    if proveedor != "anthropic" and not base_url.strip():
        raise ConfigIlegible("archivo_roto")
    return {"proveedor": proveedor, "modelo": modelo.strip(), "base_url": _sin_barra(base_url),
            "clave_cifrada": cifrada}


def _resolver(data: dict, settings) -> ConfigIA:
    """De lo guardado (ya parseado) a una configuración usable. Lanza ConfigIlegible."""
    if data["clave_cifrada"]:
        clave = _descifrar(data["clave_cifrada"], settings.secret_key)
        return ConfigIA(data["proveedor"], data["base_url"], data["modelo"], clave,
                        origen="pantalla", origen_clave="pantalla")
    env = del_entorno(settings)
    if not _mismo_destino(env, data["proveedor"], data["base_url"]):
        raise ConfigIlegible("sin_clave")       # no hay clave guardada y el entorno ya no coincide
    return ConfigIA(data["proveedor"], data["base_url"], data["modelo"], env.clave,
                    origen="pantalla", origen_clave="entorno")


# --- la API: dueña del archivo ------------------------------------------------------------
class AjustesIA:
    def __init__(self, settings, *, redis=None):
        self.settings = settings
        self.redis = redis
        self.ruta = os.path.join(settings.data_dir, ARCHIVO)

    def del_entorno(self) -> ConfigIA | None:
        return del_entorno(self.settings)

    def _leer(self) -> tuple[dict | None, str]:
        """(lo guardado ya parseado, aviso). (None, "") si no hay archivo."""
        try:
            with open(self.ruta, encoding="utf-8") as fh:
                crudo = fh.read()
        except FileNotFoundError:
            return None, ""
        except OSError as e:
            log.warning("ajustes de IA: no se pudo leer el archivo", extra={"error": type(e).__name__})
            return None, "archivo_roto"
        try:
            return _parsear(crudo), ""
        except ConfigIlegible as e:
            log.warning("ajustes de IA: archivo inválido; se usa el entorno")
            return None, e.codigo

    def _resolver(self) -> tuple[ConfigIA | None, list[str]]:
        data, aviso = self._leer()
        avisos = [aviso] if aviso else []
        if data is not None:
            try:
                return _resolver(data, self.settings), avisos
            except ConfigIlegible as e:
                avisos.append(e.codigo)
        return self.del_entorno(), avisos

    def vigente(self) -> ConfigIA | None:
        """Lo que hay que usar ahora. Nunca lanza: ante cualquier problema, el entorno."""
        return self._resolver()[0]

    def candidata(self, *, proveedor: str, base_url: str = "", modelo: str,
                  clave: str = "") -> tuple[ConfigIA, str]:
        """Valida lo que se quiere guardar SIN guardarlo. Devuelve (config usable, clave
        cifrada a escribir). La clave cifrada va vacía cuando se hereda la del entorno."""
        if proveedor not in PROVEEDORES:
            raise AjusteInvalido("Proveedor desconocido.")
        modelo = _validar_modelo(modelo)
        clave = _validar_clave(clave)
        fija = PROVEEDORES[proveedor]
        env = self.del_entorno()
        if fija is not None:
            url = fija
        elif env is not None and env.proveedor == "otro" and _sin_barra(base_url) == env.base_url:
            url = env.base_url          # la que ya eligió quien administra el servidor
        else:
            url = validar_url(base_url, self.settings)
        if clave:
            if not self.settings.secret_key:
                raise AjusteInvalido("Para guardar una clave desde la pantalla, el servidor "
                                     "necesita una SECRET_KEY fija.")
            cfg = ConfigIA(proveedor, url, modelo, clave, origen="pantalla", origen_clave="pantalla")
            return cfg, _cifrar(clave, self.settings.secret_key)
        actual = self.vigente()
        if not _mismo_destino(actual, proveedor, url):
            raise AjusteInvalido("Hace falta escribir la clave: cambió el proveedor o la "
                                 "dirección, y la clave anterior no se manda a otro lugar.")
        cifrada = ""
        if actual.origen_clave == "pantalla":
            data, _ = self._leer()
            cifrada = (data or {}).get("clave_cifrada", "")
        cfg = ConfigIA(proveedor, url, modelo, actual.clave, origen="pantalla",
                       origen_clave=actual.origen_clave)
        return cfg, cifrada

    def guardar(self, *, proveedor: str, base_url: str = "", modelo: str, clave: str = "",
                quien: str = "") -> ConfigIA:
        cfg, cifrada = self.candidata(proveedor=proveedor, base_url=base_url, modelo=modelo,
                                      clave=clave)
        contenido = json.dumps({
            "v": 1, "proveedor": cfg.proveedor, "base_url": cfg.base_url, "modelo": cfg.modelo,
            "clave_cifrada": cifrada,
            "cambiado": datetime.now(UTC).isoformat(timespec="seconds"),
            "quien": str(quien or "")[:40],
        }, ensure_ascii=False)
        self._escribir(contenido)
        self._publicar(contenido)
        self._limpiar_marca()
        return cfg

    def _escribir(self, contenido: str) -> None:
        carpeta = os.path.dirname(self.ruta)
        tmp = None
        try:
            os.makedirs(carpeta, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=carpeta, prefix=".ajustes-", suffix=".tmp")
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(contenido)
            try:
                os.chmod(tmp, 0o600)
            except OSError:
                pass
            os.replace(tmp, self.ruta)          # atómico: nunca queda un archivo a medias
        except OSError as e:
            if tmp:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
            raise NoSePudoGuardar(f"No se pudo escribir en {carpeta} ({type(e).__name__}).") from None

    def borrar(self) -> None:
        try:
            os.unlink(self.ruta)
        except FileNotFoundError:
            pass
        except OSError as e:
            raise NoSePudoGuardar(f"No se pudo borrar el archivo ({type(e).__name__}).") from None
        try:
            if self.redis is not None:
                self.redis.delete(CLAVE_REDIS)
        except Exception:  # noqa: BLE001 — Redis caído no impide volver al entorno
            pass
        self._limpiar_marca()

    # --- la copia para el worker ----------------------------------------------------------
    def _publicar(self, contenido: str) -> bool:
        if self.redis is None:
            return False
        try:
            self.redis.set(CLAVE_REDIS, contenido)
            return True
        except Exception as e:  # noqa: BLE001
            log.warning("ajustes de IA: no se pudo publicar la copia en Redis",
                        extra={"error": type(e).__name__})
            return False

    def _limpiar_marca(self) -> None:
        try:
            if self.redis is not None:
                self.redis.delete(MARCA_WORKER)
        except Exception:  # noqa: BLE001
            pass

    def asegurar_copia(self) -> None:
        """Si hay archivo y falta la copia en Redis (se vació), la repone. Nunca lanza."""
        if self.redis is None:
            return
        try:
            if self.redis.exists(CLAVE_REDIS):
                return
            with open(self.ruta, encoding="utf-8") as fh:
                crudo = fh.read()
            _parsear(crudo)
            self.redis.set(CLAVE_REDIS, crudo)
        except Exception:  # noqa: BLE001 — sin archivo, archivo roto o Redis caído: nada que publicar
            return

    # --- lo que ve la pantalla ------------------------------------------------------------
    def _redis_anda(self) -> bool:
        if self.redis is None:
            return False
        try:
            self.redis.exists(CLAVE_REDIS)
            return True
        except Exception:  # noqa: BLE001
            return False

    def _worker_no_lee(self) -> bool:
        try:
            return self.redis is not None and bool(self.redis.exists(MARCA_WORKER))
        except Exception:  # noqa: BLE001
            return False

    def estado(self) -> dict:
        cfg, avisos = self._resolver()
        volumen = os.path.ismount(self.settings.data_dir)
        if not volumen:
            avisos.append("sin_volumen")
        if not self.settings.secret_key:
            avisos.append("sin_secret_key")
        if not self._redis_anda():
            avisos.append("sin_redis")
        elif self._worker_no_lee():
            avisos.append("worker_no_lee")
        clave = {"configurada": False, "termina_en": "", "origen": ""}
        if cfg is not None:
            fin = cfg.clave[-4:] if len(cfg.clave) >= _MIN_CLAVE_PARA_MOSTRAR_FINAL else ""
            clave = {"configurada": True, "termina_en": fin, "origen": cfg.origen_clave}
        return {
            "origen": cfg.origen if cfg else "ninguno",
            "proveedor": cfg.proveedor if cfg else "",
            "base_url": cfg.base_url if cfg else "",
            "modelo": cfg.modelo if cfg else "",
            "clave": clave,
            "volumen": volumen,
            "puede_guardar_clave": bool(self.settings.secret_key),
            "avisos": avisos,
            "proveedores": {p: (u or "") for p, u in PROVEEDORES.items()},
            "sugeridos": dict(MODELO_SUGERIDO),
        }


# --- del lado de quien usa el modelo ------------------------------------------------------
def cliente_para(cfg: ConfigIA) -> Callable[[str, str], str]:
    """La función `(system, user) -> str` que corresponde al proveedor."""
    if cfg.proveedor == "anthropic":
        from .extractors.llm_anthropic import AnthropicClient
        return AnthropicClient(cfg.clave, cfg.modelo).complete
    from .extractors.llm_extract import LLMClient
    return LLMClient(cfg.base_url, cfg.clave, cfg.modelo).complete


def _que_falla(mensaje: str) -> Callable[[str, str], str]:
    def falla(system: str, user: str) -> str:
        from .extractors.llm_extract import LLMError
        raise LLMError(mensaje)
    return falla


def completar_para_worker(settings, redis) -> Callable[[str, str], str] | None:
    """El modelo de IA para UN trabajo del worker. Se llama antes de cada trabajo, así un
    cambio hecho en la pantalla vale para el siguiente sin reiniciar nada.

    - Sin copia en Redis (o Redis caído): el entorno del worker.
    - Con copia: lo de la pantalla.
    - Con una copia que no se puede usar (otra `SECRET_KEY`, texto roto): NO se cae al
      entorno, porque eso mandaría el contenido a un proveedor distinto del que muestra la
      pantalla. Devuelve una función que falla con un mensaje claro, y deja una marca para
      que la pantalla avise.
    """
    try:
        crudo = redis.get(CLAVE_REDIS) if redis is not None else None
    except Exception:  # noqa: BLE001 — Redis caído: no hay forma de saber; el entorno
        crudo = None
    if not crudo:
        cfg = del_entorno(settings)
        return cliente_para(cfg) if cfg else None
    try:
        cfg = _resolver(_parsear(crudo), settings)
    except ConfigIlegible as e:
        try:
            redis.set(MARCA_WORKER, e.codigo, ex=_MARCA_TTL_S)
        except Exception:  # noqa: BLE001
            pass
        log.error("ajustes de IA: el worker no puede usar la configuración guardada",
                  extra={"motivo": e.codigo})
        motivos = {
            "clave_ilegible": "El worker no puede leer la clave de IA guardada desde la "
                              "pantalla: su SECRET_KEY tiene que ser la misma que la de la API.",
            "sin_clave": "La configuración de IA guardada hereda la clave del servidor, pero "
                         "el worker no tiene LLM_API_KEY/LLM_API_BASE_URL iguales a los de la API.",
        }
        return _que_falla(motivos.get(e.codigo, "La configuración de IA guardada está dañada: "
                                                "volvé a guardarla desde la pantalla."))
    return cliente_para(cfg)
