# Menú lateral — plan de implementación

> **Para quien lo ejecute:** se implementa en una sola sesión, tarea por tarea, con la prueba
> antes que el código. Los pasos usan casillas (`- [ ]`).

**Objetivo:** que la interfaz de Fisherboy tenga el armazón de la suite (barra superior, menú
lateral agrupado, una vista por función) sin perder ninguna función de hoy.

**Arquitectura:** la página sigue siendo HTML, CSS y JS sin paso de build. `index.html` queda
con el armazón y el marcado de las vistas; los estilos y el script se parten en archivos
servidos bajo `/ui/`. La navegación es por `location.hash`. El formulario de scraping es uno
solo: cada vista de «Scrapear» muestra lo suyo y el envío arma el trabajo según la vista.

**Spec:** `docs/superpowers/specs/2026-12-01-menu-lateral-y-servicio-conectado-design.md`,
punto 2 («Menú lateral»). Es la entrega 2 del orden de ese documento.

## Qué entra y qué no

Entra: armazón y menú, vistas de lo que ya existe, tabla común con filtro, orden y paginación
aplicada a los listados de hoy, partición de `index.html`, versión 1.17.0.

No entra (son otras entregas del mismo diseño): partir `main.py`, rol `deidad`, servicio
conectado y pantallas del agente. El grupo «Agente» no aparece en el menú hasta que existan.

## Restricciones globales

- Ninguna ruta de la API cambia. Sólo se agrega `GET /ui/{archivo}` (estáticos de la interfaz).
- Repo público: sin datos personales ni nombres de otros proyectos.
- Sin emojis ni brillos, iconos SVG de línea, claro/oscuro por `data-theme`.
- Todo texto nuevo pasa por `app/ui/i18n.js`, en los 7 idiomas (es, en, fr, pt, it, zh, ja).
- Toda tabla o listado: filtro, orden por columna y paginador («Filas por página» 10, 25, 50,
  Todas, Personalizado de 1 a 1000; rango «26–50 de 690»; botones de página; 25 por defecto;
  se recuerda por tabla en `localStorage`; vuelve a la página 1 al filtrar u ordenar).
- `pytest` en verde, `ruff check app tests` limpio, cobertura ≥ 65 %.

## Vistas

| Grupo | Vista | Ruta | Quién la ve | Qué muestra |
|---|---|---|---|---|
| Scrapear | Una página | `#/una-pagina` (por defecto) | todos | URL, privacidad, salida; avanzadas plegadas |
| Scrapear | Rastrear un sitio | `#/rastrear` | quien puede rastrear o barrer paginado | lo anterior + profundidad, páginas máximas, alcance, barrer paginado, tarántula |
| Scrapear | Redes sociales | `#/redes` | todos | URL, privacidad, salida, máximo de publicaciones y sesión de navegador |
| Scrapear | Video y audio | `#/video-y-audio` | quien puede bajar video, galerías o comentarios | URL y «Buscar»; abre el cuadro de descarga que ya existe |
| Sistema | Modelo de IA | `#/modelo-de-ia` | `dios` | la pantalla de 1.16.0, como vista en vez de ventana |
| Sistema | Navegador en la nube | `#/navegador-en-la-nube` | `dios` | el bloque de Cloudflare que hoy está dentro de las avanzadas |
| Sistema | Novedades | `#/novedades` | todos | todas las versiones, con filtro, orden y paginador |

Tema, idioma, «Acerca de» y «Salir» quedan en el menú de usuario de la barra superior. El
aviso de «Fisherboy se actualizó» sigue saliendo una vez por versión, como ventana.

Una ruta desconocida, o una vista que el rol no puede ver, lleva a `#/una-pagina`.

## Archivos

- `app/ui/escriba-ui.css` — se actualiza desde el CSS canónico (trae menú lateral y paginador).
- `app/ui/index.html` — armazón, vistas y ventanas. Sin `<style>` ni `<script>` propios, salvo
  el arranque del tema y del menú plegado en el `<head>` (para que no parpadee).
- `app/ui/static/fisherboy.css` — los estilos propios, tal como están hoy, más los nuevos.
- `app/ui/static/js/*.js` — el script de hoy cortado en el mismo orden: `nucleo`, `navegacion`
  (nuevo), `tabla` (nuevo), `sesion`, `formulario`, `ajustes`, `proxy`, `resultado-base`,
  `acciones`, `login-pantalla`, `resultado`, `media`, `envio`, `editor`, `arranque`.
- `app/ui/router.py` — sirve `/ui/{ruta}` sólo desde `static/`, con tipo por extensión.

Los scripts son clásicos (no módulos) y comparten el ámbito global, igual que hoy. Lo único que
cambia de lugar es lo que arranca solo (`checkSession()`, `ping()`): pasa a `arranque.js`, el
último, para que nada corra antes de que estén todas las funciones.

## Foco de revisión

1. **Hash desconocido o prohibido** (`#/modelo-de-ia` como `humano`): cae en «Una página».
2. **Cambiar de vista con un trabajo corriendo**: el resultado sigue a la vista y el sondeo no
   se corta.
3. **Opciones de otra vista que quedaron marcadas** (tarántula marcada y paso a «Una página»):
   el trabajo no las lleva.
4. **Filtro que deja cero filas, y tamaño personalizado fuera de rango** (0, 5000, letras): el
   paginador muestra «0 de N» y el tamaño se acota a 1–1000.
5. **Un archivo estático que no existe o que intenta salir de la carpeta** (`/ui/../main.py`):
   404, nunca el archivo.

---

### Tarea 1: partir `index.html` y servir los estáticos

**Archivos:** `app/ui/router.py`, `app/ui/index.html`, `app/ui/static/**`,
`tests/test_ui_estaticos.py` (nuevo), `tests/conftest.py` (ayuda `interfaz_servida`).

- [ ] Prueba: `/` enlaza `fisherboy.css` y cada script, en orden; cada uno responde 200 con su
      tipo; `/ui/no-existe.js`, `/ui/../main.py`, `/ui/%2e%2e/main.py` y `/ui/notas.txt` dan 404;
      en `sidekick` `/ui/…` no existe; `index.html` no trae `<style>` ni script en línea salvo el
      del `<head>`.
- [ ] Cortar el CSS y el script con un guion (por rangos de línea, mismo orden).
- [ ] `GET /ui/{ruta:path}` en el router: resuelve dentro de `static/`, extensiones `.css` y
      `.js`, `Cache-Control: no-cache`.
- [ ] Adaptar las pruebas que leían el script desde `index.html` para que lean la interfaz
      servida completa (`interfaz_servida(client)` = la página más sus estáticos).
- [ ] Mirar la página en el navegador: sin errores de consola, todo funciona como antes.

### Tarea 2: armazón, menú y navegación

**Archivos:** `app/ui/escriba-ui.css`, `app/ui/index.html`, `static/fisherboy.css`,
`static/js/navegacion.js`, `static/js/nucleo.js`, `static/js/sesion.js`, `app/ui/i18n.js`,
`tests/test_ui_menu.py` (nuevo).

**Interfaz que usan las demás tareas** (`navegacion.js`):
- `VISTAS`: `{id: {grupo, form?: true}}`; `vistaActual(): string`.
- `alEntrar(id, fn)`, `alSalir(id, fn)`: ganchos por vista.
- `irA(id)`: cambia el hash. `permitirVistas(fn)`: `fn(id) -> bool`, la llama `applyCaps`.

- [ ] Prueba: la página trae `header.esc-topbar`, `aside.sidenav`, `main`, un `.nav-it` por
      vista con su `data-vista` y una `section.vista` por vista; el CSS servido trae `.sidenav`
      y `.paginador`; cada `nav.*` y `vista.*` usado existe en los 7 idiomas; los ítems de
      `dios` salen ocultos.
- [ ] Marcado del armazón y estilos; `navegacion.js`; `applyCaps` decide qué ítems se ven.
- [ ] Menú plegado (`fb-nav` en `localStorage`, `data-nav="min"`) y cajón en pantallas angostas.

### Tarea 3: las vistas de «Scrapear»

**Archivos:** `app/ui/index.html`, `static/js/envio.js`, `static/js/navegacion.js`,
`static/js/media.js`, `app/ui/i18n.js`, `tests/test_ui_menu.py`.

- [ ] Prueba: el formulario es uno solo; los bloques propios de cada vista llevan
      `data-solo-vista`; `envio.js` arma el trabajo con `vistaActual()`.
- [ ] `armarTrabajo(vista)` en `envio.js`: función pura sobre el formulario, devuelve el
      cuerpo de `POST /api/jobs`. Recorrido sólo en `rastrear`; `social` sólo en `redes`.
- [ ] «Video y audio»: enviar busca el medio; si la dirección no es de un sitio conocido, lo
      dice en la vista en vez de scrapear.
- [ ] Texto del botón por vista (`etiquetaEnviar()` reemplaza a `T("form.submit")`).

### Tarea 4: las vistas de «Sistema»

**Archivos:** `app/ui/index.html`, `static/js/ajustes.js`, `static/js/nucleo.js`,
`tests/test_ui_ajustes_ia.py`, `tests/test_novedades.py`.

- [ ] Modelo de IA: de ventana a vista (`alEntrar` carga, `alSalir` borra la clave escrita).
- [ ] Navegador en la nube: el bloque de Cloudflare sale del formulario a su vista.
- [ ] Novedades: vista con todas las versiones, sobre la tabla común.

### Tarea 5: tabla común

**Archivos:** `static/js/tabla.js`, `static/js/resultado.js`, `static/fisherboy.css`,
`app/ui/i18n.js`, `tests/test_ui_tabla.py` (nuevo, marcador `browser`).

**Interfaz:** `montarTabla(contenedor, {id, columnas, filas, celda?, filaHtml?, vacio?})`.
`columnas`: `[{clave, titulo, orden?: "texto"|"numero"|false}]`. `id` nombra la preferencia
guardada (`fb-tabla-<id>`). Funciones puras, probadas en el navegador de pruebas:
`tablaFiltrar(filas, texto, columnas)`, `tablaOrdenar(filas, columna, sentido)`,
`tablaPagina(total, tam, pagina) -> {desde, hasta, paginas, pagina}`,
`tablaTamValido(v) -> entero 1..1000 | null`.

- [ ] Prueba (Chromium): filtrar, ordenar por texto y por número, paginar, «Todas»,
      personalizado acotado, cero resultados, la elección se recuerda, vuelve a la página 1.
- [ ] Implementar y aplicar a: registros, endpoints capturados, hipervínculos, archivos y
      novedades.

### Tarea 6: pasada en el navegador y entrega

- [ ] Prueba (Chromium, `tests/test_ui_navegador.py`): la app levanta sin errores de consola;
      cada vista abre por su hash; un `humano` no ve ni puede abrir las de `dios`; un trabajo
      enviado desde «Rastrear» lleva `crawl_depth` y desde «Una página» no.
- [ ] `CHANGELOG.md` `[1.17.0]`, versión en `app/__init__.py` y `pyproject.toml`.
- [ ] `pytest` completo y `ruff`.
