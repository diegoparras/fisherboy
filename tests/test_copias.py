"""Copias archivadas: se encuentran, se leen como la página original, y no se inventan."""
from __future__ import annotations

import json

import pytest

from app.fetchers.base import FetchError, FetchResult
from app.models import Sobre
from app.net import copias
from app.pipeline import PipelineDeps, process_job

URL = "https://diario.com/nota?id=7"
SELLO = "20260503101112"
HAY = {"archived_snapshots": {"closest": {"available": True, "status": "200", "timestamp": SELLO,
                                          "url": f"http://web.archive.org/web/{SELLO}/{URL}"}}}
NOTA = "<html><body><article><h1>Nota</h1><p>" + "El texto completo. " * 40 + "<a href='/otra'>otra</a></p></article></body></html>"
MURO = '<script type="application/ld+json">{"@type":"NewsArticle","isAccessibleForFree":%s}</script>'


class Web:
    """Internet Archive de mentira."""

    def __init__(self, disponible=HAY, pagina=NOTA, status=200, sello=SELLO):
        self.disponible, self.pagina, self.status, self.sello = disponible, pagina, status, sello
        self.pedidos: list[tuple[str, dict]] = []

    def __call__(self, url, tier=None, **k):
        self.pedidos.append((url, k))
        if url.startswith("https://archive.org/wayback/available"):
            texto, status, final = json.dumps(self.disponible), 200, url
        else:
            texto, status = self.pagina, self.status
            final = f"https://web.archive.org/web/{self.sello}id_/{url.split('id_/', 1)[1]}"
        return FetchResult(url=final, status_code=status, content=texto.encode(), text=texto,
                           content_type="text/html", tier=0)


def test_la_ultima_copia_y_su_fecha():
    web = Web()
    c = copias.ultima("https://ana:clave@diario.com/nota?id=7#parte", web)
    assert c.cuando == "2026-05-03T10:11:12+00:00"
    assert c.para_ver == f"https://web.archive.org/web/{SELLO}/{URL}"
    assert web.pedidos[0][0].endswith("?url=https%3A%2F%2Fdiario.com%2Fnota%3Fid%3D7")


def test_no_tener_no_es_lo_mismo_que_no_contestar():
    assert copias.ultima(URL, Web({"archived_snapshots": {}})) is None
    # Así contesta de verdad cuando está cargado.
    cargado = {"url": URL, "archived_snapshots": {}, "error": {"code": "timeout"}}
    with pytest.raises(FetchError, match="no contestó"):
        copias.ultima(URL, Web(cargado))
    with pytest.raises(FetchError):
        copias.ultima(URL, lambda u: FetchResult(url=u, status_code=200, content=b"x", text="<html>",
                                                 content_type="text/html", tier=0))


def test_se_lee_la_copia_con_la_direccion_original():
    r, c = copias.leer(URL, Web(sello="20260503101199"))
    assert r.url == URL and r.text == NOTA
    assert c.sello == "20260503101199"                  # vale la que dio, no la anunciada


def test_si_la_consulta_falla_igual_prueba_con_la_mas_nueva():
    web = Web({"error": {"code": "timeout"}})
    copias.leer(URL, web)
    assert web.pedidos[1][0] == f"https://web.archive.org/web/2id_/{URL}"


@pytest.mark.parametrize("status,pista", [(404, "no tiene una copia"), (503, "HTTP 503")])
def test_sin_copia_se_dice(status, pista):
    with pytest.raises(FetchError, match=pista):
        copias.leer(URL, Web(status=status))


def _correr(web, modo="directo", **meta):
    sobre = Sobre(job_id="j", source_url=URL, privacy_mode=modo, rol="dios", meta=meta)
    from app.extractors.text_main import html_to_markdown
    from app.privacy.anonimal_client import build_opaco
    return process_job(sobre, PipelineDeps(fetch=web, extract=lambda h, u: html_to_markdown(h, url=u),
                                           anonymize_opaco=lambda t: build_opaco(t, [])))


def test_un_trabajo_sobre_la_copia(monkeypatch):
    web = Web()
    s = _correr(web, archivada=True, proxy="http://8.8.8.8:1", max_tier=3)
    assert s.status.value == "ok", s.error
    assert "El texto completo" in s.content_md and s.meta["final_url"] == URL
    assert s.meta["copia"] == {"fuente": "Internet Archive", "cuando": "2026-05-03T10:11:12+00:00",
                               "url": f"https://web.archive.org/web/{SELLO}/{URL}"}
    assert all(k == {"max_tier": 1, "proxy": "http://8.8.8.8:1"} for _, k in web.pedidos)
    assert "url" not in _correr(Web(), "opaco", archivada=True).meta["copia"]


def test_sin_copia_el_trabajo_falla_y_lo_dice():
    s = _correr(Web(status=404), archivada=True)
    assert s.status.value == "error" and "no tiene una copia" in s.error


@pytest.mark.parametrize("html,si", [
    (MURO % "false", True), (MURO % '"False"', True), (MURO % "true", False),
    ('<p>"isAccessibleForFree": false</p>', False), ("", False),
    ('<script type="application/ld+json">' * 100_000, False),
])
def test_el_muro_lo_declara_el_sitio(html, si):
    assert copias.muro_de_pago(html) is si


def test_una_nota_para_suscriptores_se_avisa_salvo_que_ya_sea_la_copia():
    pagina = NOTA.replace("<body>", "<body>" + MURO % "false")

    def fetch(url, tier=None, **k):
        return FetchResult(url=url, status_code=200, content=pagina.encode(), text=pagina,
                           content_type="text/html", tier=0)
    assert _correr(fetch).meta["avisos"] == [{"codigo": "suscriptores"}]
    assert "avisos" not in _correr(Web(pagina=pagina), archivada=True).meta


# --- las rutas -------------------------------------------------------------------------------
def test_la_ruta_de_busqueda(client_factory, monkeypatch):
    from app.api import copias as ruta
    c = client_factory()
    web = Web()
    monkeypatch.setattr(ruta, "_traer", web)
    d = c.get("/api/copias", params={"url": URL}).json()
    assert d["contesto"] is True and d["ultima"]["cuando"].startswith("2026-05-03")
    assert d["enlaces"]["archive_today"] == f"https://archive.ph/newest/{URL}"
    assert d["enlaces"]["archive_today_vieja"] == f"https://archive.ph/oldest/{URL}"
    monkeypatch.setattr(ruta, "_traer", Web({"error": {"code": "timeout"}}))
    assert c.get("/api/copias", params={"url": URL}).json()["contesto"] is False
    for mala in ("", "ftp://x.com/", "javascript:alert(1)"):
        assert c.get("/api/copias", params={"url": mala}).status_code == 400
    monkeypatch.setattr(ruta, "_POR_MINUTO", 1)
    assert c.get("/api/copias", params={"url": URL}).status_code == 429


@pytest.mark.parametrize("extra", [
    {"crawl_depth": 1}, {"max_pages": 3}, {"paginate": True}, {"cookies": "a=1"},
    {"actions": [{"do": "click", "sel": "#a"}]}, {"capture_api": True},
])
def test_la_copia_no_se_mezcla_con_lo_que_no_le_sirve(client_factory, extra):
    c = client_factory()
    r = c.post("/api/jobs", json={"url": "https://1.1.1.1/", "archivada": True, **extra})
    assert r.status_code in (400, 403)


def test_el_pedido_viaja_y_queda_para_relanzar(client_factory, fake_queue):
    from app.historial import pedido_de
    c = client_factory()
    r = c.post("/api/jobs", json={"url": "https://1.1.1.1/", "archivada": True})
    assert r.status_code == 202, r.text
    assert pedido_de(fake_queue.get(r.json()["job_id"]))[0]["archivada"] is True
