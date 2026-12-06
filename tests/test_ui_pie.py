"""El pie de la página: la versión y el modo son los que informa el servidor (/healthz), no un
texto fijo que queda viejo con cada versión."""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from app import __version__

UI = Path(__file__).resolve().parent.parent / "app" / "ui"
IDIOMAS = ["es", "en", "fr", "pt", "it", "zh", "ja"]


def _textos(clave: str) -> dict[str, str]:
    fuente = (UI / "i18n.js").read_text(encoding="utf-8")
    cortes = [(m.group(1), m.start()) for m in re.finditer(r"^    ([a-z]{2}): \{$", fuente, re.M)]
    assert [c[0] for c in cortes] == IDIOMAS
    out = {}
    for i, (idioma, desde) in enumerate(cortes):
        hasta = cortes[i + 1][1] if i + 1 < len(cortes) else len(fuente)
        m = re.search(rf'^\s*"{re.escape(clave)}":\s*"((?:[^"\\]|\\.)+)",?\s*$',
                      fuente[desde:hasta], re.M)
        assert m, f"{idioma}: falta {clave}"
        out[idioma] = m.group(1)
    return out


def test_el_pie_no_trae_la_version_ni_el_modo_escritos_a_mano():
    for idioma, texto in _textos("footer.line1").items():
        assert "{v}" in texto and "{modo}" in texto, idioma
        assert "v1" not in texto and "standalone" not in texto, idioma
    html = (UI / "index.html").read_text(encoding="utf-8")
    pie = re.search(r'<span id="footer-line1">(.*?)</span>', html).group(1)
    assert "v1" not in pie and "standalone" not in pie


@pytest.mark.browser
def test_el_pie_muestra_la_version_y_el_modo_del_servidor(abrir_ui):
    p = abrir_ui()
    p.wait_for_function("v => document.getElementById('footer-line1').textContent.includes(v)",
                        arg="v" + __version__)
    texto = p.text_content("#footer-line1")
    assert "standalone" in texto, texto
    assert "{" not in texto, texto
    # Al cambiar de idioma se vuelve a armar con los mismos datos.
    p.evaluate("() => { I18N.setLang('en'); reapplyI18n(); }")
    assert "v" + __version__ in p.text_content("#footer-line1")
    assert p.errores == []
