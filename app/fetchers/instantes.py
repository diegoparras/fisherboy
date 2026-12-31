"""La versión más completa de una página que se recorta sola.

Muchos sitios mandan la nota entera y la tapan o la recortan un instante después, con
JavaScript. Mientras el navegador carga se la mira unas ocho veces por segundo, y se guarda cómo
estaba cuando más texto tenía. También cuenta el HTML tal como llegó, antes de que corriera nada.

Sirve si el texto llegó. Lo que el servidor no manda no aparece en ningún instante.

- Los tiers 0 y 1 no lo necesitan: no corren JavaScript, así que nada recorta lo que traen.
- Con acciones no se usa: quien las pide quiere la página como quedó después.
"""
from __future__ import annotations

import time

_CADA_MS = 120
# Cuánto texto de nota hay y, si es más que lo guardado, cómo está la página en ese momento. Va
# junto en una sola llamada: entre medir y copiar, la página podría recortarse.
_MIRAR = """(mejor) => {
  let n = 0;
  for (const e of document.querySelectorAll('p, blockquote')) n += e.textContent.length;
  return [performance.timeOrigin, n, n > mejor ? document.documentElement.outerHTML : null];
}"""


def largo_de_nota(html: str) -> int:
    """Lo mismo que mide el navegador, sobre un HTML ya traído."""
    from lxml import html as lx
    try:
        arbol = lx.fromstring(html)
    except Exception:  # noqa: BLE001 — vacío o ilegible: no hay nota que medir
        return 0
    return sum(len(e.text_content()) for e in arbol.iter("p", "blockquote"))


class Instantes:
    def __init__(self, page, *, activo: bool = True, max_bytes: int = 10 * 1024 * 1024) -> None:
        self._page, self._activo, self._max = page, activo, max_bytes
        self._mejor, self._html = 0, ""
        self._documento, self._documentos = None, 0

    def mirar(self) -> None:
        if not self._activo:
            return
        try:
            # Con un margen: si no, una página que carga de a poco se copiaría en cada vuelta.
            documento, largo, html = self._page.evaluate(_MIRAR, int(self._mejor * 1.05) + 200)
        except Exception:  # noqa: BLE001 — está navegando: se mira en la próxima vuelta
            return
        if documento != self._documento:        # otra página (pasó un desafío): lo viejo no vale
            self._documento, self._documentos = documento, self._documentos + 1
            self._mejor, self._html = 0, ""
        if html and len(html) <= self._max:
            self._mejor, self._html = largo, html

    def esperar(self, ms: float) -> None:
        """Como `page.wait_for_timeout`, mirando mientras tanto."""
        fin = time.monotonic() + ms / 1000
        while (falta := (fin - time.monotonic()) * 1000) > 0:
            self.mirar()
            self._page.wait_for_timeout(min(_CADA_MS, falta))

    def abrir(self, url: str, *, timeout_s: float, hasta: str):
        """`page.goto` hasta ese estado de carga, mirando desde el primer momento."""
        if not self._activo:
            return self._page.goto(url, timeout=timeout_s * 1000, wait_until=hasta)
        fin = time.monotonic() + timeout_s
        resp = self._page.goto(url, timeout=timeout_s * 1000, wait_until="commit")
        while True:
            self.mirar()
            try:
                self._page.wait_for_load_state(hasta, timeout=_CADA_MS)
                self.mirar()
                return resp
            except Exception as e:
                # Cada librería trae su propia clase TimeoutError.
                if type(e).__name__ != "TimeoutError" or time.monotonic() > fin:
                    raise

    def mas_completa(self, final: str, resp) -> str | None:
        """El instante con bastante más nota que la página al final, si lo hubo."""
        if not self._activo:
            return None
        piso = largo_de_nota(final) * 1.2 + 400
        opciones = [self._html]
        if self._documentos <= 1 and resp is not None:
            try:
                opciones.append(resp.text())
            except Exception:  # noqa: BLE001 — el navegador ya no lo tiene
                pass
        largo, html = max(((largo_de_nota(h), h) for h in opciones if h and len(h) <= self._max),
                          key=lambda x: x[0], default=(0, ""))
        return html if largo > piso else None
