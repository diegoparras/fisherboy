"""Sesiones de browser persistentes — que un login sobreviva al job. Ver ADR-011.

Loguearse cuesta caro (un browser, varios pasos, a veces un 2FA). Sin esto habría que repetir
el login en cada job. Acá se guarda el `storage_state` de Playwright (cookies + localStorage)
bajo un nombre elegido por el usuario, y el próximo job que pida esa sesión arranca ya logueado.

    job 1: {"actions": [...login...], "session": "mi-sitio"}   → guarda el estado
    job 2: {"url": ".../panel", "session": "mi-sitio"}          → entra directo, sin login

Seguridad, dos decisiones que importan:
- El estado es UN SECRETO (son cookies de sesión vivas). Acá vive en Redis con TTL; nunca
  viaja en el Sobre ni se devuelve por ninguna API. Esta es la copia de trabajo, la única que
  ve el worker. El original que sobrevive a un reinicio lo guarda la API en el disco, cifrado:
  ver `app/sesiones_guardadas.py`.
- La clave incluye al DUEÑO. Sin eso, cualquiera que adivinara el nombre "mi-sitio" heredaría
  la sesión logueada de otro. El nombre es del usuario; el namespace lo pone el server.
"""
from __future__ import annotations

import hashlib
import json
import re
import time

_KEY_RE = re.compile(r"[^a-z0-9_.-]+")
MAX_STATE_BYTES = 512 * 1024      # un storage_state sano pesa KBs; más que esto es sospechoso


def _slug(name: str) -> str:
    return _KEY_RE.sub("-", (name or "").strip().lower())[:64]


def _prefijo(owner: str) -> str:
    # El dueño va hasheado: la clave de Redis no tiene por qué exponer el jti de nadie.
    who = hashlib.sha256((owner or "anon").encode("utf-8")).hexdigest()[:16]
    return f"fisherboy:bsession:{who}:"


def _key(owner: str, name: str) -> str:
    return _prefijo(owner) + _slug(name)


def _key_fecha(owner: str, name: str) -> str:
    # Al lado del estado: cuándo se guardó. El slug no admite ":", así que no choca con otra.
    return _key(owner, name) + ":t"


def _sello(fecha: int, blob: str) -> str:
    """La fecha junto con un resumen del estado al que pertenece: si alguien cambia el estado
    sin tocar la fecha (un worker anterior, una escritura a medias), se nota al leer."""
    return f"{int(fecha)}:{hashlib.sha256(blob.encode('utf-8')).hexdigest()[:16]}"


def _texto(crudo) -> str:
    return crudo.decode("utf-8") if isinstance(crudo, bytes | bytearray) else str(crudo)


class BrowserSessionStore:
    """Guarda/lee el storage_state de una sesión de browser. Best-effort: si Redis no está,
    todo sigue andando (solo que la sesión no persiste entre jobs)."""

    def __init__(self, redis_client, ttl_s: int = 7 * 24 * 3600) -> None:
        self._r = redis_client
        self._ttl = int(ttl_s)

    def load(self, owner: str, name: str) -> dict | None:
        if not (self._r and name):
            return None
        try:
            raw = self._r.get(_key(owner, name))
        except Exception:  # noqa: BLE001 — Redis caído: seguimos sin sesión
            return None
        if not raw:
            return None
        try:
            data = json.loads(raw)
            return data if isinstance(data, dict) else None
        except (ValueError, TypeError):
            return None

    def load_con_fecha(self, owner: str, name: str) -> tuple[dict | None, int | None]:
        """El estado y cuándo se guardó. La fecha es None cuando no se sabe (lo guardó una
        versión anterior, o la fecha que hay al lado es de otro estado). La usa la API para
        decidir cuál copia es la más nueva: ver `app/sesiones_guardadas.py`."""
        if not (self._r and name):
            return None, None
        try:
            crudo, sello = self._r.mget(_key(owner, name), _key_fecha(owner, name))
        except Exception:  # noqa: BLE001 — Redis caído: seguimos sin sesión
            return None, None
        if not crudo:
            return None, None
        try:
            blob = _texto(crudo)
            data = json.loads(blob)
        except (ValueError, TypeError):
            return None, None
        if not isinstance(data, dict):
            return None, None
        fecha = None
        if sello:
            cuando, _, resumen = _texto(sello).partition(":")
            if cuando.isdigit() and _sello(int(cuando), blob) == f"{cuando}:{resumen}":
                fecha = int(cuando)
        return data, fecha

    def save(self, owner: str, name: str, state: dict, ttl_s: int | None = None, *,
             solo_si_falta: bool = False, fecha: int | None = None) -> bool:
        """`ttl_s`: cuánto dura esta copia, si no es el plazo de siempre. `solo_si_falta`: no
        pisa una copia que ya esté. `fecha`: cuándo es el estado, si no es de ahora. Los tres
        los usa la API al reponer una sesión desde el almacén."""
        if not (self._r and name and isinstance(state, dict)):
            return False
        try:
            blob = json.dumps(state)
        except (TypeError, ValueError):
            return False
        if len(blob) > MAX_STATE_BYTES:
            return False
        ex = max(1, int(ttl_s)) if ttl_s else self._ttl
        try:
            if solo_si_falta:
                if not self._r.set(_key(owner, name), blob, ex=ex, nx=True):
                    return False
            else:
                self._r.set(_key(owner, name), blob, ex=ex)
        except Exception:  # noqa: BLE001
            return False
        try:        # la fecha es un dato de más: si no entra, el estado igual quedó guardado
            self._r.set(_key_fecha(owner, name),
                        _sello(time.time() if fecha is None else fecha, blob), ex=ex)
        except Exception:  # noqa: BLE001
            pass
        return True

    def nombres(self, owner: str) -> list[str]:
        """Los nombres de las sesiones del dueño que hay en Redis. [] si Redis no contesta."""
        if not self._r:
            return []
        prefijo = _prefijo(owner)
        try:
            claves = [_texto(k) for k in self._r.scan_iter(match=prefijo + "*", count=200)]
        except Exception:  # noqa: BLE001
            return []
        return sorted({k[len(prefijo):] for k in claves if not k.endswith(":t")})

    def queda(self, owner: str, name: str) -> int | None:
        """Cuántos segundos le quedan a esta copia. None si no se sabe."""
        if not (self._r and name):
            return None
        try:
            segundos = int(self._r.ttl(_key(owner, name)))
        except Exception:  # noqa: BLE001
            return None
        return segundos if segundos > 0 else None

    def delete(self, owner: str, name: str) -> bool:
        if not (self._r and name):
            return False
        try:
            return bool(self._r.delete(_key(owner, name), _key_fecha(owner, name)))
        except Exception:  # noqa: BLE001
            return False
