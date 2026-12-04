"""Bajar todo un lote junto.

- El ZIP trae un archivo por dirección que terminó bien y un `indice.csv` con todas (también
  las que fallaron, las que siguen corriendo y las que ya vencieron).
- El CSV junta los registros (`meta.records`) de todos los trabajos, con la dirección de
  origen en la primera columna.

Los dos se arman con lo que la persona ya puede ver de cada trabajo (el sobre público): acá
no hay secretos que cuidar, pero sí nombres de archivo (salen de direcciones que escribió
cualquiera) y celdas que una planilla podría tomar por fórmulas.
"""
from __future__ import annotations

import csv
import io
import json
import re
import unicodedata
import zipfile
from collections.abc import Callable
from urllib.parse import unquote, urlsplit

_NOMBRE_MAX = 120
_EXT = {"markdown": "md", "json": "json", "llms_txt": "txt"}
_FORMULA = ("=", "+", "-", "@", "\t", "\r")


def nombre_archivo(n: int, url: str, ext: str, usados: set[str]) -> str:
    """`001-sitio-ruta.ext`: sólo letras, números, guion, punto y guion bajo; sin `..`, corto
    y sin repetir (lo anota en `usados`)."""
    partes = urlsplit(url)
    sitio = partes.netloc.rpartition("@")[2]        # sin «usuario:clave@», si la dirección lo trae
    crudo = unquote(f"{sitio}{partes.path}{'-' + partes.query if partes.query else ''}")
    llano = unicodedata.normalize("NFKD", crudo).encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^A-Za-z0-9._]+", "-", llano)
    slug = re.sub(r"\.{2,}", ".", slug)
    slug = re.sub(r"-{2,}", "-", re.sub(r"[-.]*-[-.]*", "-", slug)).strip("-._") or "pagina"
    prefijo, sufijo = f"{n:03d}-", f".{ext}"
    base = slug[:_NOMBRE_MAX - len(prefijo) - len(sufijo) - 4].strip("-._") or "pagina"
    nombre, intento = f"{prefijo}{base}{sufijo}", 1
    while nombre in usados:
        intento += 1
        nombre = f"{prefijo}{base}-{intento}{sufijo}"
    usados.add(nombre)
    return nombre


def _celda(valor) -> str:
    """Un valor como texto de planilla. Lo que es texto y empieza como una fórmula lleva un
    apóstrofo adelante: al abrirlo no se ejecuta nada."""
    if valor is None:
        return ""
    if isinstance(valor, dict | list):
        return json.dumps(valor, ensure_ascii=False)
    if isinstance(valor, str):
        return "'" + valor if valor.startswith(_FORMULA) else valor
    return str(valor)


def _csv(columnas: list[str], filas: list[dict]) -> bytes:
    salida = io.StringIO(newline="")
    w = csv.writer(salida, lineterminator="\r\n")
    w.writerow([_celda(c) for c in columnas])       # los nombres también pueden venir del sitio
    for fila in filas:
        w.writerow([_celda(fila.get(c)) for c in columnas])
    return ("﻿" + salida.getvalue()).encode("utf-8")       # con BOM: Excel lo abre bien


def _contenido(sobre: dict, formato: str) -> tuple[str, str]:
    """(texto, extensión) de lo que trajo un trabajo, según la salida pedida."""
    if formato == "json" and sobre.get("content_json") is not None:
        return json.dumps(sobre["content_json"], ensure_ascii=False, indent=2), "json"
    return sobre.get("content_md") or "", ("md" if formato == "json" else _EXT.get(formato, "md"))


def escribir_zip(destino, lote: dict, traer: Callable[[str], dict | None]) -> None:
    """Escribe el ZIP del lote en `destino` (un archivo abierto para escribir en binario).
    `traer(job_id)` devuelve el sobre público de ese trabajo, o None si ya no está."""
    formato = (lote.get("opciones") or {}).get("output_format") or "markdown"
    usados: set[str] = {"indice.csv"}
    indice = []
    with zipfile.ZipFile(destino, "w", zipfile.ZIP_DEFLATED) as z:
        for n, fila in enumerate(lote.get("filas") or [], 1):
            estado, archivo = fila.get("estado") or "", ""
            if estado == "ok":
                sobre = traer(fila["job_id"])
                if sobre is None:
                    estado = "vencido"
                else:
                    texto, ext = _contenido(sobre, formato)
                    if texto:
                        archivo = nombre_archivo(n, fila.get("url") or "", ext, usados)
                        z.writestr(archivo, texto.encode("utf-8"))
            indice.append({"n": n, "direccion": fila.get("url") or "", "estado": estado,
                           "archivo": archivo, "error": fila.get("error") or ""})
        z.writestr("indice.csv", _csv(["n", "direccion", "estado", "archivo", "error"], indice))


def armar_csv(lote: dict, traer: Callable[[str], dict | None]) -> bytes | None:
    """Todos los registros de todos los trabajos, con su dirección de origen. None si ningún
    trabajo trajo registros."""
    columnas = ["origen"]
    filas = []
    for fila in lote.get("filas") or []:
        if fila.get("estado") != "ok":
            continue
        sobre = traer(fila["job_id"])
        registros = ((sobre or {}).get("meta") or {}).get("records") or []
        for registro in registros if isinstance(registros, list) else []:
            if not isinstance(registro, dict):
                registro = {"valor": registro}
            # Una columna del sitio que se llame «origen» no puede pisar la dirección.
            linea = {("origen_2" if k == "origen" else str(k)): v for k, v in registro.items()}
            for clave in linea:
                if clave not in columnas:
                    columnas.append(clave)
            filas.append({**linea, "origen": fila.get("url") or ""})
    return _csv(columnas, filas) if filas else None
