"""La salida por Proton VPN: un solo servicio que se conecta al país o servidor que se elija.

- `catalogo`  la lista de países y servidores (la trae Fisherboy)
- `cliente`   lo que usa el resto de la app: `proton:AR` → la dirección del proxy
- `tuneles`   abre y cierra los túneles WireGuard (un proceso `wireproxy` por servidor en uso)
- `servicio`  el proxy HTTP que elige el túnel según quién pide: `python -m app.vpn`
"""
