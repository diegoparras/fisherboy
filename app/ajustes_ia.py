"""Modelo de IA configurable desde la pantalla.

Este módulo es el único que sabe dónde vive la configuración del modelo de IA:

- **La verdad** es un archivo (`DATA_DIR/ajustes.json`) que sólo escribe la API. Montando un
  volumen en `DATA_DIR`, sobrevive a un redespliegue.
- **El worker** no comparte disco con la API: lee una copia en Redis. La API la deja igual
  a lo que ella misma está usando cada vez que guarda, borra, encola un trabajo o alguien
  mira la pantalla: hay copia si y sólo si la API usa lo del archivo. Así la pantalla y el
  worker no pueden quedar hablando con proveedores distintos.
- **Lo vigente** = el archivo si existe y se puede leer; si no, las variables de entorno
  (`LLM_API_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL`, `LLM_PROVIDER`); si no, nada.

La clave se guarda cifrada (Fernet, con una clave derivada de `SECRET_KEY`) y nunca sale en
una respuesta, un log ni un `repr`. Va cifrada JUNTO con su destino (proveedor y dirección):
si alguien cambia el destino en el archivo o en Redis, la clave no se entrega. Si la clave ya
está en el entorno, no se copia: el archivo guarda proveedor y modelo, y la clave se sigue
leyendo del entorno.
"""
from __future__ import annotations

import base64
import json
import os
import tempfile
import threading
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
# Guardar, borrar y alinear la copia van de a uno: si no, una copia vieja puede pisar a una nueva.
_CANDADO = threading.RLock()
_YA_AVISADO: set[str] = set()       # avisos de log que alcanza con decir una vez por proceso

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


def _cifrar(clave: str, secreto: str, proveedor: str, base_url: str) -> str:
    """La clave cifrada junto con su destino. Proveedor y dirección viajan también en claro
    (hacen falta para mostrarlos), pero los que valen son los de acá adentro."""
    sobre = json.dumps({"k": clave, "p": proveedor, "u": _sin_barra(base_url)})
    return _fernet(secreto).encrypt(sobre.encode("utf-8")).decode("ascii")


def _descifrar(cifrada: str, secreto: str, proveedor: str, base_url: str) -> str:
    """La clave, sólo si el destino pedido es el mismo con el que se cifró."""
    if not secreto:
        raise ConfigIlegible("clave_ilegible")
    try:
        sobre = json.loads(_fernet(secreto).decrypt(cifrada.encode("ascii")).decode("utf-8"))
        clave, p, u = sobre["k"], sobre["p"], sobre["u"]
    except Exception:  # noqa: BLE001 — token inválido, otra SECRET_KEY, texto roto
        raise ConfigIlegible("clave_ilegible") from None
    if not isinstance(clave, str) or p != proveedor or u != _sin_barra(base_url):
        raise ConfigIlegible("clave_ilegible")      # alguien cambió el destino por afuera
    return clave


def _avisar_una_vez(codigo: str, mensaje: str) -> None:
    if codigo not in _YA_AVISADO:
        _YA_AVISADO.add(codigo)
        log.warning(mensaje, extra={"motivo": codigo})


# --- validación ---------------------------------------------------------------------------
def _sin_barra(url: str) -> str:
    return (url or "").strip().rstrip("/")


def validar_url(base_url: str, settings) -> str:
    """URL de un servicio «otro compatible». Exige https, sin usuario ni clave, sin consulta
    ni fragmento, y que no apunte a la red interna. Devuelve la URL sin la barra final."""
    url = _sin_barra(base_url)
    if not url:
        raise AjusteInvalido("Falta la URL del servicio.")
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in url):
        raise AjusteInvalido("La URL no puede llevar espacios.")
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
    # Viaja en una cabecera HTTP: sólo caracteres ASCII visibles.
    if len(c) > _MAX_CLAVE or any(not (32 < ord(ch) < 127) for ch in c):
        raise AjusteInvalido("La clave no es válida (sin espacios, saltos de línea ni "
                             "letras con acento).")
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
    fija = PROVEEDORES[proveedor]
    if fija is not None:
        base_url = fija           # un proveedor fijo usa SU dirección, diga lo que diga el texto
    return {"proveedor": proveedor, "modelo": modelo.strip(), "base_url": _sin_barra(base_url),
            "clave_cifrada": cifrada}


def _resolver(data: dict, settings) -> ConfigIA:
    """De lo guardado (ya parseado) a una configuración usable. Lanza ConfigIlegible."""
    if data["clave_cifrada"]:
        clave = _descifrar(data["clave_cifrada"], settings.secret_key, data["proveedor"],
                           data["base_url"])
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

    def _leer_crudo(self) -> tuple[bytes | None, str]:
        """(los bytes del archivo, aviso). (None, "") si no hay archivo."""
        try:
            with open(self.ruta, "rb") as fh:      # en binario: un archivo que no es texto
                return fh.read(), ""               # es un archivo roto, no una excepción
        except FileNotFoundError:
            return None, ""
        except OSError as e:
            _avisar_una_vez("no_se_lee", f"ajustes de IA: no se pudo leer el archivo ({type(e).__name__})")
            return None, "archivo_roto"

    def _leer(self) -> tuple[dict | None, str]:
        """(lo guardado ya parseado, aviso). (None, "") si no hay archivo."""
        crudo, aviso = self._leer_crudo()
        if crudo is None:
            return None, aviso
        try:
            return _parsear(crudo), ""
        except ConfigIlegible as e:
            _avisar_una_vez(e.codigo, "ajustes de IA: archivo inválido; se usa el entorno")
            return None, e.codigo

    def _resolver(self) -> tuple[ConfigIA | None, list[str]]:
        data, aviso = self._leer()
        avisos = [aviso] if aviso else []
        if data is not None:
            try:
                return _resolver(data, self.settings), avisos
            except ConfigIlegible as e:
                _avisar_una_vez(e.codigo, "ajustes de IA: lo guardado no se puede usar; se usa el entorno")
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
        url_env = _sin_barra(self.settings.llm_api_base_url)
        if fija is not None:
            url = fija
        elif url_env and _sin_barra(base_url) == url_env:
            url = url_env               # la que ya eligió quien administra el servidor
        else:
            url = validar_url(base_url, self.settings)
        if clave:
            if not self.settings.secret_key:
                raise AjusteInvalido("Para guardar una clave desde la pantalla, el servidor "
                                     "necesita una SECRET_KEY fija.")
            cfg = ConfigIA(proveedor, url, modelo, clave, origen="pantalla", origen_clave="pantalla")
            return cfg, _cifrar(clave, self.settings.secret_key, proveedor, url)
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
        with _CANDADO:
            cfg, cifrada = self.candidata(proveedor=proveedor, base_url=base_url, modelo=modelo,
                                          clave=clave)
            contenido = json.dumps({
                "v": 1, "proveedor": cfg.proveedor, "base_url": cfg.base_url, "modelo": cfg.modelo,
                "clave_cifrada": cifrada,
                "cambiado": datetime.now(UTC).isoformat(timespec="seconds"),
                "quien": str(quien or "")[:40],
            }, ensure_ascii=False)
            self._escribir(contenido)
            self.asegurar_copia()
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
        with _CANDADO:
            try:
                os.unlink(self.ruta)
            except FileNotFoundError:
                pass
            except OSError as e:
                raise NoSePudoGuardar(f"No se pudo borrar el archivo ({type(e).__name__}).") from None
            self.asegurar_copia()       # sin archivo: borra la copia (o lo hará al volver Redis)
            self._limpiar_marca()

    # --- la copia para el worker ----------------------------------------------------------
    def _para_publicar(self) -> str | None:
        """El texto que tiene que haber en Redis: el del archivo si la API lo está usando;
        None si la API cayó al entorno (sin archivo, roto, o con una clave que no se lee)."""
        crudo, _ = self._leer_crudo()
        if crudo is None:
            return None
        try:
            _resolver(_parsear(crudo), self.settings)
            return crudo.decode("utf-8")
        except (ConfigIlegible, UnicodeDecodeError):
            return None

    def _limpiar_marca(self) -> None:
        try:
            if self.redis is not None:
                self.redis.delete(MARCA_WORKER)
        except Exception:  # noqa: BLE001
            pass

    def asegurar_copia(self) -> bool:
        """Deja la copia de Redis igual a lo que la API está usando: la escribe si falta o
        es distinta, y la borra si la API ya no usa el archivo. Se llama al guardar, al
        borrar, antes de encolar cada trabajo y al mirar la pantalla, así que una caída de
        Redis en el medio se corrige sola. Nunca lanza; devuelve False si no llegó a Redis."""
        if self.redis is None:
            return False
        with _CANDADO:
            deseado = self._para_publicar()
            try:
                actual = self.redis.get(CLAVE_REDIS)
                if isinstance(actual, bytes):
                    actual = actual.decode("utf-8", "replace")
                if deseado is None:
                    if actual is not None:
                        self.redis.delete(CLAVE_REDIS)
                elif actual != deseado:
                    self.redis.set(CLAVE_REDIS, deseado)
                return True
            except Exception as e:  # noqa: BLE001 — Redis caído: se alinea en la próxima
                _avisar_una_vez("sin_redis", "ajustes de IA: no se pudo alinear la copia en Redis "
                                             f"({type(e).__name__})")
                return False

    # --- lo que ve la pantalla ------------------------------------------------------------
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
        if not self.asegurar_copia():      # de paso deja la copia igual a lo que se muestra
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
_ESPERA_DE_PRUEBA_S = 30.0


def cliente_para(cfg: ConfigIA, *, prueba: bool = False) -> Callable[[str, str], str]:
    """La función `(system, user) -> str` que corresponde al proveedor. Con `prueba`, para
    el botón «Probar»: espera corta y sin reintentos, así la pantalla no queda colgada."""
    if cfg.proveedor == "anthropic":
        from .extractors.llm_anthropic import AnthropicClient
        if prueba:
            return AnthropicClient(cfg.clave, cfg.modelo, timeout_s=_ESPERA_DE_PRUEBA_S,
                                   max_retries=0).complete
        return AnthropicClient(cfg.clave, cfg.modelo).complete
    from .extractors.llm_extract import LLMClient
    if prueba:
        return LLMClient(cfg.base_url, cfg.clave, cfg.modelo, timeout_s=_ESPERA_DE_PRUEBA_S).complete
    return LLMClient(cfg.base_url, cfg.clave, cfg.modelo).complete


def _que_falla(mensaje: str) -> Callable[[str, str], str]:
    def falla(system: str, user: str) -> str:
        from .extractors.llm_extract import LLMError
        raise LLMError(mensaje)
    return falla


def completar_para_worker(settings, redis) -> Callable[[str, str], str] | None:
    """El modelo de IA para UN trabajo del worker. Se llama antes de cada trabajo, así un
    cambio hecho en la pantalla vale para el siguiente sin reiniciar nada.

    - Sin copia en Redis: el entorno del worker (es lo que la API también está usando).
    - Con copia: lo de la pantalla.
    - Si Redis falla justo al leerla: no se sabe qué eligió la persona, así que tampoco se
      adivina. Devuelve una función que falla.
    - Con una copia que no se puede usar (otra `SECRET_KEY`, texto roto): NO se cae al
      entorno, porque eso mandaría el contenido a un proveedor distinto del que muestra la
      pantalla. Devuelve una función que falla con un mensaje claro, y deja una marca para
      que la pantalla avise.
    """
    try:
        crudo = redis.get(CLAVE_REDIS) if redis is not None else None
    except Exception as e:  # noqa: BLE001
        log.error("ajustes de IA: el worker no pudo leer la configuración en Redis",
                  extra={"error": type(e).__name__})
        return _que_falla("No se pudo leer de Redis la configuración del modelo de IA. "
                          "Reintentá el trabajo.")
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
    try:
        redis.delete(MARCA_WORKER)      # leyó bien: si había un aviso viejo, ya no corre
    except Exception:  # noqa: BLE001
        pass
    return cliente_para(cfg)
