"""El zip de la extensión: lo arma Fisherboy en el momento, con su propia dirección adentro.

Lo que se cuida: que traiga todo y nada más, los permisos exactos (nunca `<all_urls>`),
ningún secreto del servidor, nada de código traído de afuera, y los textos en los 7 idiomas.
"""
from __future__ import annotations

import io
import json
import re
import zipfile
from pathlib import Path

import pytest

from app import __version__
from app.security import auth

CLAVE = "clave-de-prueba-para-firmar-" + "x" * 16
CARPETA = Path(__file__).resolve().parent.parent / "app" / "extension"
IDIOMAS = {"es", "en", "fr", "pt_BR", "it", "zh_CN", "ja"}
SECRETOS = {"dios": "contrasena-de-dios-7731", "angel": "contrasena-de-angel-7731",
            "humano": "contrasena-de-humano-7731"}
API_TOKEN = "token-de-api-de-prueba-7731"


@pytest.fixture
def cerrado(monkeypatch):
    monkeypatch.setattr(auth, "_PASSWORDS", dict(SECRETOS))
    monkeypatch.setattr(auth, "API_TOKEN", API_TOKEN)
    monkeypatch.delenv("FISHERBOY_OPEN_GOD", raising=False)
    monkeypatch.delenv("HUMAN_OPEN", raising=False)


@pytest.fixture
def cliente(client_factory, tmp_path, cerrado):
    def _cliente(rol="angel", **ajustes):
        c = client_factory(SECRET_KEY=CLAVE, DATA_DIR=str(tmp_path), COOKIE_SECURE="0", **ajustes)
        if rol:
            c.cookies.set(auth.COOKIE_NAME, auth.make_token(rol, sub=f"u-{rol}"))
        return c
    return _cliente


def _zip(c, **headers) -> dict[str, str]:
    r = c.get("/api/extension.zip", headers=headers)
    assert r.status_code == 200, r.text
    assert r.headers["content-type"] == "application/zip"
    assert f'filename="fisherboy-extension-{__version__}.zip"' in r.headers["content-disposition"]
    with zipfile.ZipFile(io.BytesIO(r.content)) as z:
        return {n: z.read(n).decode("utf-8") for n in z.namelist()}


def _archivos_de_la_carpeta() -> set[str]:
    return {p.relative_to(CARPETA).as_posix() for p in CARPETA.rglob("*") if p.is_file()}


# --------------------------------------------------------------------------- el zip
def test_trae_todos_los_archivos_con_la_direccion_y_la_version(cliente):
    archivos = _zip(cliente())
    assert set(archivos) == _archivos_de_la_carpeta()
    assert {"manifest.json", "config.js", "background.js", "popup.html", "popup.css",
            "popup.js"} <= set(archivos)
    for nombre, texto in archivos.items():
        assert "__SERVIDOR__" not in texto and "__VERSION__" not in texto, nombre
    assert '"http://testserver"' in archivos["config.js"]
    assert f'"{__version__}"' in archivos["config.js"]


def test_el_manifiesto_pide_exactamente_lo_necesario(cliente):
    archivos = _zip(cliente())
    m = json.loads(archivos["manifest.json"])
    assert m["manifest_version"] == 3 and m["version"] == __version__
    assert m["default_locale"] == "es"
    assert sorted(m["permissions"]) == ["activeTab", "cookies", "scripting", "storage"]
    assert m["host_permissions"] == ["http://testserver/*"]
    assert m["optional_host_permissions"] == ["https://*/*", "http://*/*"]
    assert m["externally_connectable"] == {"matches": ["http://testserver/*"]}
    assert m["background"] == {"service_worker": "background.js"}
    assert m["action"]["default_popup"] == "popup.html"
    assert "content_scripts" not in m and "icons" not in m
    assert not any("<all_urls>" in t for t in archivos.values())


def test_public_url_manda(cliente):
    archivos = _zip(cliente(PUBLIC_URL="https://fb.ejemplo.com/"))
    assert '"https://fb.ejemplo.com"' in archivos["config.js"]
    assert json.loads(archivos["manifest.json"])["host_permissions"] == ["https://fb.ejemplo.com/*"]


def test_detras_de_un_proxy_respeta_el_esquema_y_el_host(cliente):
    archivos = _zip(cliente(), **{"X-Forwarded-Proto": "https", "X-Forwarded-Host": "fb.ejemplo.com"})
    assert '"https://fb.ejemplo.com"' in archivos["config.js"]


@pytest.mark.parametrize("host", ['fb.ejemplo.com"+alert(1)+"', "fb.ejemplo.com/otra", "a b"])
def test_un_host_raro_no_se_escribe_en_el_codigo(cliente, host):
    r = cliente().get("/api/extension.zip", headers={"X-Forwarded-Host": host})
    assert r.status_code == 400


def test_ningun_secreto_del_servidor_viaja_en_el_zip(cliente):
    archivos = _zip(cliente())
    todo = "\n".join(archivos.values())
    for secreto in (CLAVE, API_TOKEN, *SECRETOS.values()):
        assert secreto not in todo


def test_nada_de_codigo_de_afuera_ni_evaluado(cliente):
    for nombre, texto in _zip(cliente()).items():
        assert not re.search(r"<script[^>]+src=[\"']?https?:", texto), nombre
        assert "eval(" not in texto and "new Function(" not in texto, nombre
        assert "innerHTML =" not in texto or nombre != "popup.js", nombre


def test_sin_sesion_no_se_baja(cliente):
    assert cliente(None).get("/api/extension.zip").status_code == 401


def test_humano_tambien_la_baja(cliente):
    assert cliente("humano").get("/api/extension.zip").status_code == 200


# --------------------------------------------------------------------------- los textos
def _mensajes() -> dict[str, dict]:
    raiz = CARPETA / "_locales"
    return {d.name: json.loads((d / "messages.json").read_text(encoding="utf-8"))
            for d in raiz.iterdir() if d.is_dir()}


def test_los_siete_idiomas_tienen_las_mismas_claves_y_huecos():
    msgs = _mensajes()
    assert set(msgs) == IDIOMAS
    base = msgs["es"]
    for idioma, m in msgs.items():
        assert set(m) == set(base), idioma
        for clave, v in m.items():
            assert v["message"].strip(), (idioma, clave)
            assert set(v.get("placeholders", {})) == set(base[clave].get("placeholders", {})), \
                (idioma, clave)
            for hueco in v.get("placeholders", {}):
                assert f"${hueco.upper()}$" in v["message"].upper(), (idioma, clave, hueco)


def test_cada_texto_usado_existe():
    claves = set(_mensajes()["es"])
    usadas: set[str] = set()
    for p in CARPETA.rglob("*"):
        if p.suffix not in (".json", ".js", ".html") or "_locales" in p.parts:
            continue
        texto = p.read_text(encoding="utf-8")
        usadas |= set(re.findall(r"__MSG_(\w+)__", texto))
        usadas |= set(re.findall(r"\bT\(\s*\"(\w+)\"", texto))
        usadas |= set(re.findall(r"getMessage\(\s*\"(\w+)\"", texto))
        usadas |= set(re.findall(r"data-i18n=\"(\w+)\"", texto))
    assert usadas, "no se encontró ningún texto usado"
    assert usadas <= claves, usadas - claves


# --------------------------------------------------------------------------- el estado
def test_el_estado_dice_los_modos_del_rol_del_vinculo(cliente):
    c = cliente("humano")
    token = c.post("/api/extension/vincular", json={"nombre": "Chrome"}).json()["token"]
    d = c.get("/api/extension/estado", headers={"Authorization": f"Bearer {token}"}).json()
    assert d["modos"] == ["opaco"] and d["modo"] == "opaco"
