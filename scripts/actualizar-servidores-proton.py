"""Rehace `app/vpn/proton.json`, la lista de servidores de Proton VPN que trae Fisherboy.

    python scripts/actualizar-servidores-proton.py protonvpn.json

El archivo de entrada es `pkg/servers/protonvpn.json` de github.com/qdm12/gluetun-servers (MIT),
que se actualiza seguido. Quedan los servidores comunes de WireGuard: afuera los gratuitos, los
de Tor y los de doble salto.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

SALIDA = Path(__file__).resolve().parent.parent / "app" / "vpn" / "proton.json"
ISO = {"UK": "GB"}          # Proton usa UK; el código del país es GB


def main(entrada: str) -> None:
    datos = json.loads(Path(entrada).read_text(encoding="utf-8"))
    paises, servidores = {}, {}
    for s in datos["servers"]:
        if s.get("vpn") != "wireguard" or any(s.get(k) for k in ("free", "tor", "secure_core")):
            continue
        ipv4 = next((ip for ip in s.get("ips", []) if ":" not in ip), "")
        nombre = s["server_name"]
        codigo = nombre[:2].upper()
        if not ipv4 or not s.get("wgpubkey"):
            continue
        codigo = ISO.get(codigo, codigo)
        paises[codigo] = s["country"]
        servidores[nombre.replace("#", "-")] = [codigo, s.get("city") or "", s["wgpubkey"], ipv4]

    def orden(par):
        letras, _, numero = par[0].rpartition("-")
        return letras, int(numero) if numero.isdigit() else 0

    lineas = ",\n".join(f"  {json.dumps(k)}: {json.dumps(v, ensure_ascii=False)}"
                        for k, v in sorted(servidores.items(), key=orden))
    SALIDA.write_text(
        '{\n "fuente": "github.com/qdm12/gluetun-servers (MIT, (c) Quentin McGaw)",\n'
        f' "actualizado": "{time.strftime("%Y-%m-%d", time.gmtime(datos["timestamp"]))}",\n'
        f' "paises": {json.dumps(dict(sorted(paises.items())), ensure_ascii=False)},\n'
        f' "servidores": {{\n{lineas}\n }}\n}}\n', encoding="utf-8")
    print(f"{len(servidores)} servidores en {len(paises)} países → {SALIDA}")


if __name__ == "__main__":
    main(sys.argv[1])
