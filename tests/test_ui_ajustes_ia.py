"""La pantalla del modelo de IA: el HTML que se sirve y sus textos en los 7 idiomas."""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from app import ajustes_ia as aj

UI = Path(__file__).resolve().parent.parent / "app" / "ui"
IDIOMAS = ["es", "en", "fr", "pt", "it", "zh", "ja"]


@pytest.fixture(scope="module")
def html():
    """La página y sus scripts, tal como están en disco."""
    partes = [UI / "index.html", *sorted((UI / "static" / "js").glob("*.js"))]
    return "\n".join(p.read_text(encoding="utf-8") for p in partes)


@pytest.fixture(scope="module")
def textos():
    """{idioma: {clave: texto}} sólo con las claves `ia.*` de i18n.js."""
    fuente = (UI / "i18n.js").read_text(encoding="utf-8")
    cortes = [(m.group(1), m.start()) for m in re.finditer(r"^    ([a-z]{2}): \{$", fuente, re.M)]
    assert [c[0] for c in cortes] == IDIOMAS
    out = {}
    for i, (idioma, desde) in enumerate(cortes):
        hasta = cortes[i + 1][1] if i + 1 < len(cortes) else len(fuente)
        out[idioma] = dict(re.findall(r'^\s*"(ia\.[\w.]+)":\s*"((?:[^"\\]|\\.)*)",?\s*$',
                                      fuente[desde:hasta], re.M))
    return out


def _bloque_js(_html=None):
    """El script de la pantalla: en `ajustes.js`, de su comentario de cabecera al final."""
    fuente = (UI / "static" / "js" / "ajustes.js").read_text(encoding="utf-8")
    m = re.search(r"/\* -{5,} Modelo de IA.*?\*/(.*)\Z", fuente, re.S)
    assert m, "falta el bloque de script «Modelo de IA»"
    return m.group(1)


# --- el HTML ------------------------------------------------------------------------------
def test_la_pagina_servida_trae_la_entrada_del_menu_y_la_vista(client_factory, interfaz_servida):
    servido = interfaz_servida(client_factory(APP_MODE="standalone"))
    for trozo in ('id="iaBtn"', 'id="vista-modelo-de-ia"', 'id="ia-proveedor"', 'id="ia-url"', 'id="ia-modelo"',
                  'id="ia-clave"', 'id="ia-probar"', 'id="ia-guardar"', 'id="ia-volver"',
                  "/api/ajustes/ia"):
        assert trozo in servido, trozo


def test_la_entrada_del_menu_arranca_oculta(html):
    # Sólo `dios` la ve: sale oculta y el script la muestra según el rol de /api/me.
    item = re.search(r'<a[^>]*id="iaBtn"[^>]*>', html).group(0)
    assert "hidden" in re.search(r'class="([^"]*)"', item).group(1).split()
    assert 'href="#/modelo-de-ia"' in item
    assert re.search(r'^  "modelo-de-ia": \{.*solo: "dios"', html, re.M)


def test_la_vista_arranca_oculta_y_ya_no_es_un_modal(html):
    assert re.search(r'<section class="vista hidden" id="vista-modelo-de-ia" data-vistas="modelo-de-ia">', html)
    assert 'id="iaModal"' not in html
    js = _bloque_js(html)
    assert 'alEntrar("modelo-de-ia"' in js and 'alSalir("modelo-de-ia"' in js


def test_el_campo_de_la_clave_no_se_ve_ni_se_autocompleta(html):
    campo = re.search(r'<input[^>]*id="ia-clave"[^>]*>', html).group(0)
    # `new-password` y no `off`: los navegadores ignoran `off` en un campo de clave y
    # ofrecerían la contraseña de inicio de sesión como clave de IA.
    assert 'type="password"' in campo and 'autocomplete="new-password"' in campo
    assert "value=" not in campo


def test_los_datos_se_pintan_como_texto(html):
    js = _bloque_js(html)
    assert "innerHTML" not in js and "insertAdjacentHTML" not in js and "document.write" not in js
    assert "textContent" in js


def test_la_pantalla_usa_las_cuatro_rutas(html):
    js = _bloque_js(html)
    assert '"/api/ajustes/ia"' in js and '"/api/ajustes/ia/probar"' in js
    for metodo in ('"PUT"', '"DELETE"', '"POST"'):
        assert metodo in js, metodo


# --- los textos ---------------------------------------------------------------------------
def test_los_siete_idiomas_tienen_las_mismas_claves(textos):
    base = set(textos["es"])
    assert len(base) >= 20
    for idioma in IDIOMAS:
        assert set(textos[idioma]) == base, f"{idioma}: {sorted(base ^ set(textos[idioma]))}"
        assert all(v.strip() for v in textos[idioma].values()), f"{idioma}: hay textos vacíos"


def test_todo_texto_que_usa_la_pantalla_existe(html, textos):
    js = _bloque_js(html)
    modal = html[html.index('id="vista-modelo-de-ia"'):html.index("<!-- Navegador en la nube")]
    usadas = set(re.findall(r'data-i18n(?:-ph|-aria|-title)?="(ia\.[\w.]+)"', html))
    # Toda clave escrita entera en el script (las que se arman con un código del servidor,
    # como los avisos, terminan en punto y tienen su propia prueba).
    usadas |= set(re.findall(r'"(ia\.[\w.]*\w)"', js))
    assert usadas and 'data-i18n="ia.' in modal
    assert usadas <= set(textos["es"]), sorted(usadas - set(textos["es"]))


def test_cada_aviso_del_servidor_tiene_su_texto(textos):
    # Los códigos que puede devolver `estado()["avisos"]`.
    codigos = {"archivo_roto", "clave_ilegible", "sin_clave", "sin_volumen", "sin_secret_key",
               "sin_redis", "worker_no_lee"}
    assert {"ia.aviso." + c for c in codigos} <= set(textos["es"])


def test_cada_proveedor_tiene_nombre_en_la_pantalla(html, textos):
    js = _bloque_js(html)
    for proveedor in aj.PROVEEDORES:
        assert f'{proveedor}:' in js or f'"ia.prov.{proveedor}"' in js, proveedor
    assert "ia.prov.otro" in textos["es"]


@pytest.mark.parametrize("clave,marca", [("ia.clave.guardada", "{fin}"), ("ia.clave.delServidor", "{fin}"),
                                         ("ia.anduvo", "{ms}")])
def test_los_textos_con_hueco_lo_conservan_en_todos_los_idiomas(textos, clave, marca):
    for idioma in IDIOMAS:
        assert marca in textos[idioma][clave], f"{idioma}: {clave}"
