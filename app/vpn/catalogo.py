"""Los países y servidores de Proton VPN que se pueden elegir (`proton.json`).

La lista es pública y va con Fisherboy: se rehace con `scripts/actualizar-servidores-proton.py`.
Un servidor se nombra como lo hace Proton, con guion en lugar de numeral: `AR-53` es AR#53.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

_ARCHIVO = Path(__file__).with_name("proton.json")
_ALIAS = {"UK": "GB"}


@dataclass(frozen=True)
class Servidor:
    id: str
    pais: str
    ciudad: str
    clave_publica: str
    ip: str


@dataclass(frozen=True)
class Catalogo:
    actualizado: str
    paises: dict[str, str]                      # código → nombre en inglés
    servidores: dict[str, Servidor]
    por_pais: dict[str, tuple[Servidor, ...]]


@lru_cache(maxsize=1)
def catalogo() -> Catalogo:
    d = json.loads(_ARCHIVO.read_text(encoding="utf-8"))
    servidores = {k: Servidor(k, *v) for k, v in d["servidores"].items()}
    por_pais: dict[str, list[Servidor]] = {}
    for s in servidores.values():
        por_pais.setdefault(s.pais, []).append(s)
    return Catalogo(d["actualizado"], d["paises"], servidores,
                    {k: tuple(v) for k, v in por_pais.items()})


def normalizar(eleccion: str) -> str:
    """`ar`, `Argentina`, `AR#53` o `ar-53` → `AR` o `AR-53`. ValueError si no existe."""
    cat = catalogo()
    limpio = " ".join(str(eleccion or "").split())
    codigo = limpio.upper().replace("#", "-")
    codigo = _ALIAS.get(codigo, codigo)
    if codigo in cat.paises or codigo in cat.servidores:
        return codigo
    for cod, nombre in cat.paises.items():
        if nombre.lower() == limpio.lower():
            return cod
    raise ValueError(f"Proton no tiene un país o servidor «{limpio[:40]}» "
                     "(por ejemplo: AR, o AR-53 para un servidor)")
