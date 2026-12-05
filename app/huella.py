"""La huella de un resultado: saber si cambió sin guardar el contenido.

Un programado compara cada corrida con la anterior. Para eso no hace falta el contenido:
alcanza con resúmenes (HMAC-SHA256 con `SECRET_KEY`, cortados) de cada línea o de cada campo
de cada registro. La huella viaja en el sobre y se guarda en el almacén; con ella sola no se
puede leer nada de lo que se scrapeó.

Se calcula **antes** de anonimizar: los marcadores de la anonimización pueden no ser iguales
de una corrida a otra, y todo parecería cambiado.

- Con registros: por registro. La clave es su enlace o, si no tiene, su título; de cada
  campo queda el nombre (hace falta para decir «cambió el precio») y el resumen del valor.
  Así se sabe cuáles son nuevos, cuáles se fueron y cuáles cambiaron, y en qué campo.
- Sin registros: el texto línea por línea, sin espacios de más y sin líneas vacías. Se sabe
  cuántas líneas se agregaron y cuántas se quitaron.
- Con las dos cosas (la araña trae registros y además el texto de cada página): las dos.

El orden en que el sitio muestra las cosas no cuenta: ni el de las líneas ni el de los
registros (tampoco entre dos con el mismo enlace, ni pasado el tope).

La huella dice además con qué clave se hizo (`k`, un resumen de la clave, no la clave): dos
huellas de claves distintas no se pueden comparar —todo parecería cambiado—, y así se nota
cuando el worker y la API no tienen la misma `SECRET_KEY`.

`ignorar` es la lista de textos que la persona cargó («ignorar las líneas que contengan…»):
una línea que contiene alguno no entra en la huella, y tampoco un campo cuyo nombre o valor
lo contenga. Sin distinguir mayúsculas.
"""
from __future__ import annotations

import hashlib
import hmac
import json
from collections import Counter

# Pasado el tope, lo que sigue se resume junto en una sola entrada: el cambio se nota igual,
# sólo se pierde el detalle. La huella viaja en el sobre (la anterior y la nueva), así que su
# tamaño importa: 5.000 líneas son unos 100 KB.
LINEAS_MAX = 5_000
REGISTROS_MAX = 1_000
CAMPOS_MAX = 20                 # cuántos nombres de campo se informan como «cambiaron»
_CAMPO_LARGO = 60
_LARGO = 16
_ENLACE = ("url", "link", "href", "permalink", "enlace")
_TITULO = ("title", "titulo", "título", "name", "nombre")
_NADA = {"primera": False, "cambio": False, "nuevos": 0, "se_fueron": 0, "cambiaron": 0,
         "campos": [], "lineas_mas": 0, "lineas_menos": 0}


def _res(clave: bytes, *partes: str) -> str:
    return hmac.new(clave, "\x1f".join(partes).encode("utf-8"), hashlib.sha256).hexdigest()[:_LARGO]


def _canon(valor) -> str:
    """El valor como texto, igual aunque las claves de un objeto vengan en otro orden."""
    return json.dumps(valor, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)


def clave_id(secreto: str | None) -> str | None:
    """Con qué clave se hizo una huella, sin decir la clave. None si no hay clave."""
    return _res(secreto.encode("utf-8"), "clave") if secreto else None


def _lineas(clave: bytes, texto: str, ignorar: list[str]) -> list[str]:
    out: list[str] = []
    for cruda in texto.splitlines():
        linea = " ".join(cruda.split())
        if not linea:
            continue
        baja = linea.casefold()
        if any(t in baja for t in ignorar):
            continue
        out.append(_res(clave, "l", linea))
    if len(out) <= LINEAS_MAX:
        return out
    out.sort()                                  # cuáles sobran no depende del orden en que vinieron
    sobra = hmac.new(clave, b"sobra", hashlib.sha256)
    for resumen in out[LINEAS_MAX:]:
        sobra.update(resumen.encode("ascii"))
    return [*out[:LINEAS_MAX], sobra.hexdigest()[:_LARGO]]


def _clave_de(clave: bytes, registro: dict, campos: dict) -> str:
    """Qué registro es: por su enlace, si no por su título, y si no por todo lo que trae."""
    por_nombre = {str(k).casefold(): v for k, v in registro.items()}
    for tipo, nombres in (("e", _ENLACE), ("t", _TITULO)):
        for nombre in nombres:
            valor = por_nombre.get(nombre)
            if isinstance(valor, str | int | float) and not isinstance(valor, bool) and str(valor).strip():
                return _res(clave, "k", tipo, str(valor).strip())
    return _res(clave, "k", "todo", _canon(campos))


def _registros(clave: bytes, registros: list, ignorar: list[str]) -> dict[str, dict[str, str]]:
    entradas: list[tuple[str, str, dict[str, str]]] = []
    for registro in registros:
        if not isinstance(registro, dict):
            registro = {"valor": registro}
        campos: dict[str, str] = {}
        for nombre_crudo, valor in registro.items():
            nombre = str(nombre_crudo)[:_CAMPO_LARGO]
            texto = valor if isinstance(valor, str) else _canon(valor)
            if any(t in nombre.casefold() or t in texto.casefold() for t in ignorar):
                continue
            campos[nombre] = _res(clave, "c", _canon(valor))
        entradas.append((_clave_de(clave, registro, campos), _canon(campos), campos))
    # Ordenados por lo que son y lo que traen: ni cuál queda con el «#2» entre dos con el mismo
    # enlace, ni cuáles sobran pasado el tope, dependen del orden en que el sitio los mostró.
    entradas.sort(key=lambda e: e[:2])
    out: dict[str, dict[str, str]] = {}
    sobra = None
    for n, (base, canon, campos) in enumerate(entradas):
        if n >= REGISTROS_MAX:
            sobra = sobra or hmac.new(clave, b"sobra", hashlib.sha256)
            sobra.update(canon.encode("utf-8"))
            continue
        cual = base
        repetido = 1
        while cual in out:                      # dos con el mismo enlace: no se pisan
            repetido += 1
            cual = f"{base}#{repetido}"
        out[cual] = campos
    if sobra is not None:
        out["resto"] = {"*": sobra.hexdigest()[:_LARGO]}
    return out


def huella_de(secreto: str | None, *, texto: str | None = None, registros: list | None = None,
              ignorar: list[str] | tuple = ()) -> dict | None:
    """La huella del resultado. None si no hay `secreto` (sin clave no se resume nada)."""
    if not secreto:
        return None
    clave = secreto.encode("utf-8")
    ign = [t.casefold().strip() for t in ignorar or () if isinstance(t, str) and t.strip()]
    lineas = _lineas(clave, texto or "", ign)
    if isinstance(registros, list) and registros:
        huella = {"v": 1, "k": clave_id(secreto), "tipo": "registros",
                  "r": _registros(clave, registros, ign)}
        if lineas:
            huella["l"] = lineas
        return huella
    return {"v": 1, "k": clave_id(secreto), "tipo": "lineas", "l": lineas}


def _lista(valor) -> bool:
    return isinstance(valor, list) and all(isinstance(x, str) for x in valor)


def _sirve(huella) -> bool:
    if not isinstance(huella, dict):
        return False
    if huella.get("tipo") == "lineas":
        return _lista(huella.get("l"))
    return (huella.get("tipo") == "registros" and isinstance(huella.get("r"), dict)
            and _lista(huella.get("l", [])))


def huella_sirve(huella, secreto: str | None) -> bool:
    """¿Es una huella bien formada y hecha con esa clave? Lo que no, no se guarda como
    referencia: viene de un worker con otra `SECRET_KEY`, o no es una huella."""
    return bool(secreto) and _sirve(huella) and huella.get("k") == clave_id(secreto)


def comparar(antes, ahora) -> dict:
    """Qué cambió entre dos huellas. Sin una anterior que sirva —o hecha con otra clave—, es
    la primera corrida: queda como referencia y no hay cambio que avisar."""
    out = {**_NADA, "campos": []}
    if not _sirve(antes):
        return {**out, "primera": True}
    if not _sirve(ahora):
        return out
    if antes.get("k") != ahora.get("k"):
        return {**out, "primera": True}
    if antes["tipo"] != ahora["tipo"]:          # antes texto y ahora registros (o al revés)
        return {**out, "cambio": True}
    lineas_a, lineas_b = Counter(antes.get("l", [])), Counter(ahora.get("l", []))
    out["lineas_mas"] = sum((lineas_b - lineas_a).values())
    out["lineas_menos"] = sum((lineas_a - lineas_b).values())
    if ahora["tipo"] == "registros":
        a, b = antes["r"], ahora["r"]
        out["nuevos"] = sum(1 for k in b if k not in a)
        out["se_fueron"] = sum(1 for k in a if k not in b)
        campos: set[str] = set()
        for k in b:
            if k in a and a[k] != b[k]:
                out["cambiaron"] += 1
                viejo = a[k] if isinstance(a[k], dict) else {}
                nuevo = b[k] if isinstance(b[k], dict) else {}
                campos.update(c for c in viejo.keys() | nuevo.keys() if viejo.get(c) != nuevo.get(c))
        out["campos"] = sorted(campos)[:CAMPOS_MAX]
    out["cambio"] = any(out[c] for c in ("nuevos", "se_fueron", "cambiaron", "lineas_mas", "lineas_menos"))
    return out
