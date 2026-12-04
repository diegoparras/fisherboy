"""El aviso bajo el campo de sesión: «acá las sesiones no sobreviven a un reinicio».

Se muestra cuando `/api/me` dice `sesiones_persistentes: false` (falta el volumen de datos o
la `SECRET_KEY`) y sólo a quien puede abrir un navegador, que es quien guarda sesiones.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

UI = Path(__file__).resolve().parent.parent / "app" / "ui"
IDIOMAS = ["es", "en", "fr", "pt", "it", "zh", "ja"]
CLAVE = "sesion.noPersiste"
OCULTO = "() => document.getElementById('sesion-aviso').classList.contains('hidden')"


# --------------------------------------------------------------------------- lo que se sirve
def test_el_aviso_esta_en_el_bloque_de_la_sesion_y_arranca_oculto():
    html = (UI / "index.html").read_text(encoding="utf-8")
    desde = html.index('id="bloque-sesion"')
    bloque = html[desde:html.index("</section>", desde)]
    m = re.search(r'<p class="([^"]*)" id="sesion-aviso"([^>]*)>', bloque)
    assert m, "falta el aviso dentro del bloque de la sesión (se muda con él a «Redes»)"
    assert "hidden" in m.group(1).split()
    assert f'data-i18n="{CLAVE}"' in m.group(2)


def test_el_aviso_esta_en_los_siete_idiomas():
    fuente = (UI / "i18n.js").read_text(encoding="utf-8")
    cortes = [(m.group(1), m.start()) for m in re.finditer(r"^    ([a-z]{2}): \{$", fuente, re.M)]
    assert [c[0] for c in cortes] == IDIOMAS
    vistos = set()
    for i, (idioma, desde) in enumerate(cortes):
        hasta = cortes[i + 1][1] if i + 1 < len(cortes) else len(fuente)
        m = re.search(rf'^\s*"{re.escape(CLAVE)}":\s*"((?:[^"\\]|\\.)+)",?\s*$',
                      fuente[desde:hasta], re.M)
        assert m, f"{idioma}: falta {CLAVE}"
        assert "SECRET_KEY" in m.group(1), f"{idioma}: no dice qué hay que configurar"
        vistos.add(m.group(1))
    assert len(vistos) == len(IDIOMAS), "hay idiomas con el mismo texto (sin traducir)"


# --------------------------------------------------------------------------- en el navegador
def _me_real(p) -> dict:
    return p.evaluate("() => fetch('/api/me').then(r => r.json())")


@pytest.mark.browser
def test_sin_donde_guardar_se_avisa(abrir_ui):
    p = abrir_ui()                       # el servidor de prueba no tiene volumen de datos
    assert _me_real(p)["sesiones_persistentes"] is False
    assert p.evaluate(OCULTO) is False
    assert "SECRET_KEY" in p.locator("#sesion-aviso").inner_text()
    assert p.errores == []


@pytest.mark.browser
def test_con_donde_guardar_no_se_avisa(abrir_ui):
    me = _me_real(abrir_ui())
    p = abrir_ui(me={**me, "sesiones_persistentes": True})
    assert p.evaluate(OCULTO) is True


@pytest.mark.browser
def test_un_servidor_que_no_lo_informa_no_avisa(abrir_ui):
    me = _me_real(abrir_ui())
    me.pop("sesiones_persistentes")
    assert p_oculto(abrir_ui(me=me))


@pytest.mark.browser
def test_a_quien_no_puede_abrir_un_navegador_no_se_le_avisa(abrir_ui):
    from tests.conftest import ME_HUMANO
    assert p_oculto(abrir_ui(me={**ME_HUMANO, "sesiones_persistentes": False}))


def p_oculto(p) -> bool:
    return p.evaluate(OCULTO) is True
