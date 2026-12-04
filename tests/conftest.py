"""Fixtures de test. Todo hermético: fakeredis, sin red real, sin Anonimal real."""
from __future__ import annotations

import os
from pathlib import Path

# El modo abierto ahora es opt-in EXPLÍCITO (fail-closed por defecto). Los tests que
# pegan a los endpoints sin parchear role_from_request asumen el modo dev-abierto:
# lo habilitamos acá, igual que el devserver. Cookie no-secure: TestClient va por http.
os.environ.setdefault("FISHERBOY_OPEN_GOD", "1")
os.environ.setdefault("COOKIE_SECURE", "0")

import fakeredis
import pytest

from app.config import Settings
from app.main import create_app
from app.queue import JobQueue

REPO_ROOT = Path(__file__).resolve().parent.parent
MATRIX = REPO_ROOT / "privacy_matrix.yaml"


def make_settings(**overrides) -> Settings:
    env = {
        "APP_MODE": "standalone",
        "PRIVACY_MATRIX_PATH": str(MATRIX),
        "ALLOW_PRIVATE_TARGETS": "0",
    }
    env.update({k: str(v) for k, v in overrides.items()})
    return Settings(env=env)


@pytest.fixture
def fake_redis():
    """Redis en memoria, para lo que guarda estado fuera del Sobre (sesiones de browser,
    artefactos, caches)."""
    return fakeredis.FakeStrictRedis()


@pytest.fixture
def fake_queue() -> JobQueue:
    return JobQueue(fakeredis.FakeStrictRedis())


@pytest.fixture
def portal_maqueta():
    """Maqueta local de un portal servida en 127.0.0.1 (ver tests/portal_maqueta.py)."""
    from tests.portal_maqueta import Maqueta

    with Maqueta() as m:
        yield m


@pytest.fixture
def client_factory(fake_queue):
    from fastapi.testclient import TestClient

    def _factory(**setting_overrides):
        settings = make_settings(**setting_overrides)
        app = create_app(settings, queue=fake_queue)
        return TestClient(app)

    return _factory


@pytest.fixture
def interfaz_servida():
    """La página y todo lo que enlaza bajo `/ui/` (más el CSS de la suite y los textos), en un
    solo texto: lo que el navegador termina cargando."""
    import re

    def _junta(client) -> str:
        pagina = client.get("/").text
        rutas = re.findall(r'(?:src|href)="(/ui/[^"]+|/i18n\.js|/escriba-ui\.css)"', pagina)
        return pagina + "".join("\n" + client.get(r).text for r in rutas)

    return _junta
