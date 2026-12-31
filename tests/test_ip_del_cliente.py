"""Detrás de un proxy, el límite cuenta por persona; y nadie se inventa la dirección."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from starlette.datastructures import Headers

from app.config import Settings
from app.security.ip import ip_del_cliente, redes_de_confianza


def _pide(directa, xff=None, confianza=""):
    crudos = [(b"x-forwarded-for", x.encode()) for x in ([xff] if isinstance(xff, str) else xff or [])]
    settings = SimpleNamespace(trusted_proxies=redes_de_confianza(confianza))
    return ip_del_cliente(SimpleNamespace(
        client=SimpleNamespace(host=directa) if directa else None, headers=Headers(raw=crudos),
        app=SimpleNamespace(state=SimpleNamespace(settings=settings))))


@pytest.mark.parametrize("directa,xff,confianza,sale", [
    ("10.0.0.2", "200.1.1.1", "", "10.0.0.2"),                     # sin configurar: no se le cree
    ("10.0.0.2", "200.1.1.1", "private", "200.1.1.1"),
    ("190.5.5.5", "200.1.1.1", "private", "190.5.5.5"),            # llegó sin pasar por el proxy
    ("10.0.0.2", "9.9.9.9, 200.1.1.1", "private", "200.1.1.1"),    # lo de adelante es inventado
    ("10.0.0.2", ["9.9.9.9", "200.1.1.1"], "private", "200.1.1.1"),
    ("10.0.0.2", "200.1.1.1, 10.0.0.7", "private", "200.1.1.1"),   # dos proxies en cadena
    ("10.0.0.2", "9.9.9.9, basura, 10.0.0.7", "private", "10.0.0.7"),
    ("10.0.0.2", None, "private", "10.0.0.2"),
    ("10.0.0.2", "200.1.1.1:5555", "10.0.0.2", "200.1.1.1"),
    ("10.0.0.3", "200.1.1.1", "10.0.0.2", "10.0.0.3"),
    ("::ffff:10.0.0.2", "[2800:a:b:c:1::9]:443", "10.0.0.0/8", "2800:a:b:c::"),
    ("2800:a:b:c:ffff::1", None, "", "2800:a:b:c::"),              # una casa, un cupo
    ("testclient", "200.1.1.1", "private", "testclient"),
    (None, None, "private", "?"),
])
def test_de_quien_es_el_pedido(directa, xff, confianza, sale):
    assert _pide(directa, xff, confianza) == sale


def test_una_red_mal_escrita_frena_el_arranque():
    with pytest.raises(ValueError, match="TRUSTED_PROXIES.*10.0.0"):
        Settings({"TRUSTED_PROXIES": "private, 10.0.0"})


def test_uno_que_se_pasa_no_deja_afuera_a_los_demas(client_factory, monkeypatch):
    from starlette.testclient import TestClient
    app = client_factory(TRUSTED_PROXIES="private", MAX_LOGINS_PER_MIN="2").app
    c = TestClient(app, client=("10.0.0.2", 5000))

    def entra(ip):
        return c.post("/api/login", json={"key": "mal"},
                      headers={"X-Forwarded-For": f"1.2.3.4, {ip}"}).status_code
    assert [entra("200.1.1.1") for _ in range(3)][-1] == 429
    assert entra("200.1.1.2") != 429
