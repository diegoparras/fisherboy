"""Tests de la superficie: modos APP_MODE, health, contrato del sobre."""
from __future__ import annotations

from app.models import PrivacyMode, Rol, Sobre


def test_app_mode_sidekick_no_ui(client_factory):
    client = client_factory(APP_MODE="sidekick")
    # En sidekick no se monta el router de UI: la raíz no existe.
    assert client.get("/").status_code == 404
    # Pero el REST sigue vivo.
    assert client.get("/healthz").status_code == 200
    assert client.get("/healthz").json()["app_mode"] == "sidekick"


def test_app_mode_standalone_serves_ui(client_factory):
    client = client_factory(APP_MODE="standalone")
    resp = client.get("/")
    assert resp.status_code == 200
    assert "text/html" in resp.headers["content-type"]
    assert "Fisherboy" in resp.text


def test_healthz(client_factory):
    client = client_factory()
    body = client.get("/healthz").json()
    assert body["status"] == "ok"
    from app import __version__
    assert body["version"] == __version__


def test_get_unknown_job_404(client_factory):
    client = client_factory()
    assert client.get("/api/jobs/nope").status_code == 404


def test_sobre_contract_roundtrip():
    sobre = Sobre(
        job_id="abc",
        source_url="https://example.com/x",
        privacy_mode=PrivacyMode.OPACO,
        rol=Rol.ANGEL,
        content_md="hola «EMAIL_1»",
        anonimizado=True,
        meta={"entidades_anonimizadas": 1},
    )
    raw = sobre.model_dump_json()
    back = Sobre.model_validate_json(raw)
    assert back == sobre
    assert back.privacy_mode is PrivacyMode.OPACO
    assert back.rol is Rol.ANGEL


def test_job_enqueue_then_fetch_roundtrip(client_factory, fake_queue):
    client = client_factory()
    resp = client.post(
        "/api/jobs", json={"url": "https://1.1.1.1/", "rol": "dios", "privacy_mode": "opaco"}
    )
    job_id = resp.json()["job_id"]
    got = client.get(f"/api/jobs/{job_id}")
    assert got.status_code == 200
    assert got.json()["job_id"] == job_id
    assert got.json()["status"] == "pendiente"


def test_public_dump_scrubs_secrets():
    sobre = Sobre(
        job_id="x", source_url="https://x.com/", privacy_mode=PrivacyMode.DIRECTO, rol=Rol.DIOS,
        meta={"proxy": "http://u:p@1.2.3.4:8080", "captcha_api_key": "SECRET",
              "cookies": "sid=abc", "cookies_browser": "chrome", "owner_jti": "j",
              "callback_url": "https://hook/", "records": [{"title": "ok"}]},
    )
    pub = sobre.public_dump()
    for k in ("proxy", "captcha_api_key", "cookies", "cookies_browser", "owner_jti", "callback_url"):
        assert k not in pub["meta"], f"{k} no debería salir"
    assert pub["meta"]["records"] == [{"title": "ok"}]   # lo no-sensible sí


def test_get_job_does_not_leak_job_secrets(client_factory, fake_queue):
    client = client_factory()
    resp = client.post("/api/jobs", json={
        "url": "https://1.1.1.1/", "rol": "dios", "privacy_mode": "directo",
        "proxy": "http://user:pass@9.9.9.9:3128", "capture_api": True,
        "captcha_api_url": "https://so023.com", "captcha_api_key": "KEY123",
    })
    job_id = resp.json()["job_id"]
    body = client.get(f"/api/jobs/{job_id}").json()
    blob = str(body)
    assert "KEY123" not in blob and "user:pass" not in blob


def test_la_app_no_depende_de_la_telemetria_de_fastapi(client_factory, monkeypatch):
    """Fisherboy no exporta trazas ni métricas por OpenTelemetry. Con la telemetría nativa de
    FastAPI prendida, una versión de `opentelemetry-api` incompatible con ella (la 1.46.0)
    hizo fallar TODOS los pedidos. Apagada, lo que cambie esa biblioteca no nos toca."""
    import pytest
    otel = pytest.importorskip("opentelemetry._logs")

    def _incompatible(*a, **k):
        raise TypeError("get_logger() cambió de firma")

    monkeypatch.setattr(otel, "get_logger", _incompatible)
    assert client_factory().get("/healthz").status_code == 200
