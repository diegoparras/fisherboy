# Extensión de Chrome (etapa 6 de la 2.0) — plan de implementación

> **Para quien lo ejecute:** seguir tarea por tarea, con la prueba antes del código
> (superpowers:subagent-driven-development o superpowers:executing-plans). Las casillas
> (`- [ ]`) marcan el avance.

**Objetivo:** una extensión de Chrome que se baja de Fisherboy como zip y, con un clic de la
persona, le manda la página que está viendo o la sesión de ese sitio.

**Arquitectura:** la extensión (Manifest V3, sin código remoto) vive en `app/extension/` y la
API la empaqueta con su propia dirección adentro. Habla con la API con un **token propio**
(un «vínculo»): firmado, atado a un dueño y un rol, guardado en el almacén para poder
revocarlo en el momento, y aceptado **sólo** por las rutas `/api/extension/*`. La página
mandada entra como un trabajo común que trae el HTML puesto (el worker no va a buscarla); la
sesión prestada se guarda como las del login en pantalla.

**Con qué:** FastAPI, SQLite (`app/almacen.py`), Redis, la interfaz sin paso de build,
Playwright 1.65 (Chromium con la extensión cargada, para la prueba de punta a punta).

**Diseño:** `docs/superpowers/specs/2026-12-04-fisherboy-2-design.md`, sección «5. Extensión
de Chrome» (y «Pruebas» → «Extensión»).

## Reglas que valen para todo

- Rama `feat/extension`, versión **`2.0.0`**. Sin push ni merge sin el OK de quien mantiene el
  repo.
- El repo es público: nada de datos personales ni nombres de otros proyectos.
- Nada sin un clic: la extensión no corre en segundo plano mirando pestañas ni manda nada
  solo. El service worker sólo atiende el mensaje de vinculación.
- Permisos de la extensión, exactos: `activeTab`, `scripting`, `storage`, `cookies`;
  `host_permissions` sólo el Fisherboy vinculado; el acceso a un sitio para leer sus cookies
  se pide en el momento (`optional_host_permissions`) y sólo para el dominio de la pestaña.
  Nunca `<all_urls>` al instalar.
- La extensión sólo habla con el servidor cuya dirección trae escrita el zip.
- El token de la extensión no abre ninguna otra ruta; la cookie de sesión no abre las rutas
  de la extensión.
- Lo que se manda pasa por la privacidad del rol del vínculo (la matriz), como en la pantalla.
- Ningún secreto en el zip (ni `SECRET_KEY`, ni claves, ni `API_TOKEN`), ni el HTML mandado en
  el sobre, en un log o en el historial más allá del resultado convertido.
- Textos nuevos de la interfaz en `app/ui/i18n.js`, 7 idiomas; los de la extensión en
  `app/extension/_locales/{es,en,fr,pt_BR,it,zh_CN,ja}/messages.json`, mismas claves en los 7.
  Sin emojis, íconos de línea, claro/oscuro. Toda tabla con filtro, orden y paginación.

## Qué puede salir mal (y lo prueba alguna tarea)

1. Un sitio cualquiera hace un `POST` a `/api/extension/pagina` desde el navegador de alguien
   con sesión iniciada en Fisherboy (la cookie viaja sola). → las rutas de la extensión
   ignoran la cookie: sin `Authorization: Bearer fbx_…` válido, 401 (tarea 1).
2. Se rota `SECRET_KEY` o se borra el vínculo. → el token viejo da 401 con «Vinculá la
   extensión de nuevo», nunca 500; la extensión borra su token y muestra «Vincular» (tareas 1
   y 4).
3. «Prestar la sesión» recibe cookies de otro dominio (extensión vieja, bug, alguien que arma
   el pedido a mano). → 400 sin guardar nada (tarea 3).
4. La página pesa más que el tope, o viene vacía. → 413 / 400, nada encolado (tarea 2).
5. El zip sale con `http://` detrás de un proxy que termina el TLS. → `PUBLIC_URL` manda; sin
   ella, se respeta `X-Forwarded-Proto` (tarea 4).

---

### Tarea 1: los vínculos (el token de la extensión)

**Archivos:** `app/almacen.py` (migración 5), crear `app/vinculos.py` y
`app/api/extension.py` (registrar en `app/api/__init__.py`), `app/security/auth.py`
(capacidad), `app/api/sesion.py` (`/api/me`), `app/config.py`, `app/api/contexto.py`,
`app/main.py`. Pruebas: `tests/test_vinculos.py`.

**Interfaces:**
- Produce: `Vinculos(almacen, secreto: str, *, dias: int)` con
  `crear(dueno, rol, nombre, quien) -> tuple[str, dict]` (token, fila),
  `verificar(token) -> Vinculo | None`, `listar(dueno, *, todos=False) -> list[dict]`,
  `revocar(dueno, id, *, es_dios=False) -> bool`, `bajar_rol(dueno, rol) -> int`,
  `disponible() -> bool`. `Vinculo` = dataclass `id, dueno, rol, nombre, vence`.
- Produce: `ctx.vinculo(request) -> Vinculo` (401 si no hay uno válido) en
  `app/api/contexto.py`, para las tareas 2 y 3.

**Migración 5:** tabla `vinculos`: `id` (TEXT, `uuid4().hex`), `dueno` (resumido con
`resumen_dueno`), `rol`, `nombre` (1–60, «Chrome de la notebook»), `quien` (lo que muestra la
lista a `dios`: `auth.nombre_de(request)` o el rol, hasta 80), `creado_en`, `vence_en`.
Índice por `dueno`. Revocar = borrar la fila.

**Token:** `fbx_` + `b64url(json{"v": id, "d": dueno, "r": rol, "e": vence})` + `.` +
`b64url(HMAC-SHA256(clave, cuerpo))`, con `clave = HKDF(SECRET_KEY, info=b"fisherboy/extension/v1")`
(distinta de la del token de sesión: uno no sirve por el otro). `verificar` exige firma,
`e` sin vencer, y que la fila `v` exista con el mismo dueño resumido y el mismo rol. Sin
`SECRET_KEY` configurada (la clave aleatoria por proceso de `auth`) o sin almacén:
`disponible()` es False y todo da 503 «La extensión necesita DATA_DIR y SECRET_KEY».

**Quién puede vincular:** con sesión (cookie), capacidad nueva `extension` en `ROLE_CAPS`
(True para los tres roles), y un dueño de verdad: no `None` (visitante) ni `s:` (como
`puede_programar`). `EXTENSION_TOKEN_DIAS` (entorno, 90).

**Rutas:**
- `POST /api/extension/vincular` (cookie) `{nombre}` → `{token, id, vence}`.
- `GET /api/extension/vinculos` (cookie) → `{vinculos: [{id, nombre, creado, vence}], disponible}`;
  `?todos=1` sólo para `dios`, y suma `quien`.
- `DELETE /api/extension/vinculos/{id}` (cookie) → 204; de otro, 404 salvo `dios`.
- `GET /api/extension/estado` (token) → `{version, vence, capture, sesion_dias}`.

`ctx.vinculo(request)` lee sólo `Authorization: Bearer fbx_…`; no mira la cookie ni el
`API_TOKEN`. Y `auth.identity_from_request` no acepta un `fbx_` (ya no verifica: otra clave,
otro formato; la prueba lo fija).

**Rol más bajo:** en `/api/me`, junto a `_programar`, `ctx.vinculos.bajar_rol(dueno, rol)`
borra los vínculos de ese dueño con un rol mayor que el de ahora (orden humano < angel < dios).

- [ ] Pruebas: vincular y usar el token en `/estado`; el token no abre `/api/jobs`,
  `/api/historial` ni `/api/sesiones` (401 con contraseñas puestas) ni el MCP; la cookie sola no abre
  `/estado` ni `/pagina` (401); cookie de `dios` + token de `humano` → actúa como humano;
  revocado → 401 en el momento; vencido (reloj inyectado) → 401; firmado con otra
  `SECRET_KEY` → 401, no 500; un token de sesión (`make_token`) con prefijo `fbx_` → 401;
  la lista es del dueño y `?todos=1` sólo para `dios`; revocar uno ajeno 404 (ángel) y 204
  (dios); visitante y `s:` no vinculan (403); sin almacén o sin `SECRET_KEY` 503; con
  Lockatus, entrar como ángel borra los vínculos de dios de esa persona y deja los de ángel;
  la migración 5 corre de cero y desde la 4 sin tocar recetas ni sesiones.
- [ ] Implementar. Verde. Ruff. Commit.

### Tarea 2: pescar una página

**Archivos:** `app/api/extension.py`, `app/queue.py`, `app/pipeline.py`, `app/models.py`
(`_SENSITIVE_META`), `app/config.py`. Pruebas: `tests/test_extension_pagina.py`.

**Interfaces:**
- Consume: `ctx.vinculo(request)` (tarea 1), `armar_sobre(settings, policy, req, *, role,
  dueno, owner_jti, origen)` de `app/api/admision.py`.
- Produce: `JobQueue.guardar_provisto(job_id: str, html: bytes) -> None` y
  `JobQueue.provisto(job_id: str) -> bytes | None` (clave `fisherboy:provisto:{job_id}`,
  vence con `_SOBRE_TTL_S`); en `deps` del pipeline, `provisto(job_id) -> bytes | None`.

**`POST /api/extension/pagina`** (token) `{url, titulo, html, seleccion: bool, privacy_mode,
output_format}`:
- `html` vacío → 400; más de `EXTENSION_MAX_MB` (entorno, 8) en UTF-8 → 413; `url` http/https
  (la valida `JobRequest`).
- Mismo rate limit que `/api/jobs` (`jobs:{ip}`).
- `JobRequest(url, privacy_mode, output_format)` → `armar_sobre(..., role=vinculo.rol,
  dueno=vinculo.dueno, owner_jti=None, origen="extension")`; `Rechazo` → su código.
- `meta`: `html_provisto: True`, `titulo` (hasta 200), `seleccion`. El HTML **no** va en el
  sobre: `queue.guardar_provisto(job_id, html)` antes de `enqueue`.
- Responde `{job_id}`.

**Worker:** al principio de `_gather`, si `sobre.meta.get("html_provisto")`: el HTML de
`deps.provisto(job_id)` como `FetchResult(url=url, status_code=200, content=…, text=…,
content_type="text/html", tier=None)`; si ya no está → error «La página que mandó la
extensión venció antes de procesarse». Sin crawl ni paginado. Después, todo igual: conversión,
privacidad, archivos enlazados, historial. Se borra la clave al terminar.

- [ ] Pruebas: pescar con un `deps.fetch` que falla si lo llaman → el resultado sale del HTML
  mandado; `humano` con `privacy_mode=directo` cuando su matriz no lo deja → 403 y nada
  encolado; con `opaco` pasa por `anonymize_opaco` (falso que marca); 8 MB + 1 byte → 413;
  vacío → 400; el sobre público y la fila del historial no traen el HTML ni `html_provisto`
  crudo más allá de la marca; `origen` es `extension` en el historial; la clave
  `fisherboy:provisto:*` no queda después de procesar; HTML vencido → error claro.
- [ ] Implementar. Verde. Ruff. Commit.

### Tarea 3: prestar la sesión de un sitio

**Archivos:** `app/api/extension.py`, crear `app/cookies_extension.py`. Pruebas:
`tests/test_extension_sesion.py`.

**Interfaces:**
- Consume: `ctx.vinculo(request)`, `ctx.login_store().save(owner, name, state)`.
- Produce: `de_chrome(cookies: list[dict], dominio: str) -> list[dict]` (cookies en el formato
  de Playwright) que lanza `ValueError` si una no es de `dominio`.

**`POST /api/extension/sesion`** (token) `{dominio, nombre, cookies}`:
- El rol del vínculo necesita `capture` → si no, 403.
- `dominio`: un nombre de host válido (sin esquema ni puerto). Una cookie es «de ese dominio»
  si su `domain` (sin el punto inicial) es igual, un dominio padre (`.ejemplo.com` para
  `www.ejemplo.com`) o un subdominio. Cualquier otra → 400 sin guardar nada.
- Hasta 300 cookies; el estado armado hasta `MAX_STATE_BYTES` (512 KB) → si no, 413.
- Chrome → Playwright: `name, value, domain, path, httpOnly, secure`; `expires` =
  `expirationDate` o `-1` si es de sesión; `sameSite`: `no_restriction`→`None`,
  `lax`→`Lax`, `strict`→`Strict`, `unspecified`→`Lax`.
- `nombre` obligatorio (el store lo normaliza). Guarda `{"cookies": …, "origins": []}` y
  responde `{ok: true, session: <nombre normalizado>, vence}`. Nunca devuelve las cookies.

- [ ] Pruebas: se guarda y aparece en `GET /api/sesiones` del mismo dueño con su sitio; una
  cookie de otro dominio → 400 y no hay sesión; padre y subdominio se aceptan; `sameSite` y
  `expires` se traducen; `humano` → 403; la respuesta no trae ningún `value`; 301 cookies →
  413.
- [ ] Implementar. Verde. Ruff. Commit.

### Tarea 4: la extensión y el zip

**Archivos:** crear `app/extension/` (`manifest.json`, `config.js`, `background.js`,
`popup.html`, `popup.css`, `popup.js`, `_locales/*/messages.json`), `app/api/extension.py`
(`GET /api/extension.zip`), `app/config.py` (`PUBLIC_URL`). Pruebas:
`tests/test_extension_zip.py`.

**`GET /api/extension.zip`** (cookie, cualquier rol con dueño): arma el zip en memoria (como
`app/api/descargas.py`) con todo `app/extension/`, reemplazando `__SERVIDOR__` (origen
`https://host[:puerto]`, sin barra final) y `__VERSION__` (`app.__version__`). El origen:
`PUBLIC_URL` si está; si no, el del pedido respetando `X-Forwarded-Proto`/`X-Forwarded-Host`.
`Content-Disposition: attachment; filename="fisherboy-extension-<version>.zip"`.

**`manifest.json`:** MV3, `name`/`description` por `__MSG_…__`, `default_locale: "es"`,
`version: "__VERSION__"`, `action.default_popup: popup.html`, `background.service_worker:
background.js`, `permissions` y `host_permissions` como en las reglas,
`optional_host_permissions: ["https://*/*", "http://*/*"]`,
`externally_connectable.matches: ["__SERVIDOR__/*"]`. Sin íconos (Chrome usa la inicial).

**Vincular:** el popup sin token muestra «Vincular»: genera un `codigo` al azar, lo guarda en
`chrome.storage.session` y abre `__SERVIDOR__/#/vincular?ext=<chrome.runtime.id>&codigo=<codigo>`.
La pantalla de Fisherboy (tarea 5) confirma, pide el token y lo pasa con
`chrome.runtime.sendMessage(ext, {tipo: "vinculo", codigo, token, vence})`. `background.js`
(`onMessageExternal`) lo acepta sólo si `sender.origin === SERVIDOR` y el `codigo` coincide;
guarda el token en `chrome.storage.local` y borra el código.

**Popup con token** (el boceto del diseño): estado «conectado» (`GET /estado`), dirección de la
pestaña; **Pescar esta página** (privacidad y salida; «toda la página» / «lo marcado», que se
ofrece sólo si hay selección) con `chrome.scripting.executeScript` sobre la pestaña activa
(`outerHTML`, `title`, el HTML de la selección); **Prestar la sesión de <dominio>** (sólo si
`capture`): pide `chrome.permissions.request({origins: ["<esquema>://<dominio>/*"]})`, lee
`chrome.cookies.getAll({domain})`, muestra dominio, cantidad y hasta cuándo (`sesion_dias`) y
manda al confirmar; **Abrir en Fisherboy** (`__SERVIDOR__/#/una-pagina?url=<dirección>`,
tarea 5); «Último: hace N min · ver
resultado» (abre `#/historial`). Un 401 borra el token y vuelve a «Vincular» con «Vinculá la
extensión de nuevo». Si `estado.version` es mayor que la del manifiesto: «Hay una versión
nueva: bajala desde Fisherboy». La pestaña objetivo es la activa; `popup.html?tab=<id>` la
fija (para abrir el popup como página, lo usa la prueba de la tarea 6). Textos con
`chrome.i18n.getMessage` y `data-i18n`.

- [ ] Pruebas: el zip trae todos los archivos de `app/extension/`, sin `__SERVIDOR__` ni
  `__VERSION__` sin reemplazar; el manifiesto es JSON válido con exactamente esos permisos y
  sin `<all_urls>`; `PUBLIC_URL` gana; `X-Forwarded-Proto: https` da `https://`; ningún
  archivo trae `SECRET_KEY`, las contraseñas de rol ni `API_TOKEN` (con valores de prueba
  puestos); ningún `<script src="http`, `eval(` ni `new Function(`; los 7
  `messages.json` tienen las mismas claves y cada `__MSG_x__`/`getMessage("x")`/`data-i18n`
  usado existe; sin sesión 401; la versión del manifiesto es la de la app.
- [ ] Implementar. Verde. Ruff. Commit.

### Tarea 5: las pantallas en Fisherboy

**Archivos:** `app/ui/index.html`, crear `app/ui/static/js/extension.js`,
`app/ui/static/js/navegacion.js`, `app/ui/static/js/sesion.js`, `app/ui/i18n.js`,
`app/ui/static/fisherboy.css`. Pruebas: `tests/test_ui_extension.py`, ajustar
`tests/test_ui_menu.py` y `tests/test_ui_estaticos.py`.

**Interfaces:**
- Consume: las rutas de la tarea 1 y `GET /api/extension.zip`.
- Produce: vistas `extension` y `vincular` en `VISTAS` con `menu: "usuario"` (no tienen
  `.nav-it`; `pintarMenu` las salta), `puede: (s) => !!s.caps.extension`.

**Menú de usuario:** «Extensión de Chrome» en `#headerMenu`, antes de «Acerca de», → `irA("extension")`.

**Vista «Extensión de Chrome»:** botón «Bajar la extensión» (`/api/extension.zip`), los tres
pasos (descomprimir; abrir `chrome://extensions` y activar el modo de desarrollador; «Cargar
descomprimida» y elegir la carpeta), y la tabla de vinculados (`montarTabla`, id
`vinculos`): nombre, creado, vence, [de quién, sólo con «Ver los de todos» de `dios`],
Revocar (con `warnModal`). Sin almacén o sin `SECRET_KEY`: lo avisa, como «Recetas».

**Vista «vincular»** (`#/vincular?ext=…&codigo=…`): «Vincular la extensión a tu cuenta» con
el rol, campo «Nombre» (por defecto «Chrome»), Confirmar / Cancelar. Confirmar → `POST
/vincular` → `chrome.runtime.sendMessage(ext, …)`; con respuesta ok: «Listo: ya podés cerrar
esta pestaña»; si no hay `chrome.runtime` o no contesta: «No se pudo hablar con la extensión:
¿está instalada en este navegador?» y revoca el vínculo recién creado. `ext` tiene que ser
`[a-p]{32}`; si no, la pantalla no ofrece confirmar. Al salir de la sesión, `extensionOlvidar`.

**La ruta con parámetros:** hoy `vistaDelHash` sólo acepta `#/<vista>`. Pasa a aceptar
`#/<vista>?<parámetros>` (la vista es lo de antes del `?`) y `parametrosDelHash()` devuelve un
`URLSearchParams`. `#/una-pagina?url=…` precarga la dirección (http/https sola); `vincular` lee
`ext` y `codigo`. Al irse de esas vistas los parámetros se olvidan.

- [ ] Pruebas (Chromium con rutas falsas, como `test_ui_recetas.py`): el ítem del menú de
  usuario abre la vista; la tabla con filtro, orden y paginación; revocar pide confirmación y
  manda el `DELETE`; «Ver los de todos» sólo para `dios`; la vista vincular con un `ext`
  inválido no deja confirmar; sin `chrome.runtime` revoca lo creado y lo dice; `#/una-pagina?url=`
  precarga; textos en los 7 idiomas, con los huecos; `humano` ve la vista (todos tienen
  `extension`); orden de scripts y de vistas al día en `test_ui_menu`/`test_ui_estaticos`.
- [ ] Implementar. Verde. Ruff. Commit.

### Tarea 6: la extensión de verdad, en Chromium

**Archivos:** crear `tests/test_extension_punta_a_punta.py`.

La app de verdad (como `tests/test_agente_punta_a_punta.py`: uvicorn, `DATA_DIR` en
`tmp_path`, `SECRET_KEY` de prueba, contraseña de `angel`) con las páginas de la maqueta
(`tests/fixtures/portal/`) montadas en el mismo origen (`/maqueta/`, `StaticFiles`, sólo en
la prueba): así el `host_permissions` del Fisherboy alcanza también a la maqueta. Se baja el
zip de la app, se descomprime en `tmp_path` y se carga con
`launch_persistent_context(..., args=["--disable-extensions-except=…", "--load-extension=…"])`
y su **propio** Playwright (no el `chromium` de la corrida: deja un bucle de eventos abierto).
El id de la extensión sale del service worker.

- [ ] Prueba: entrar a Fisherboy como ángel; abrir el popup como página
  (`chrome-extension://<id>/popup.html?tab=<id de la maqueta>`), «Vincular», confirmar en la
  pestaña de Fisherboy; en la maqueta, poner la cookie de sesión (`galleta.html?poner=1`) y
  «Pescar esta página» → el trabajo termina y en el historial aparece con `origen`
  `extension` y con «ya estuviste» en el resultado (lo agrega el JavaScript de la página sólo
  con la cookie: el servidor solo no lo vería); «Prestar la sesión» → aparece en
  `/api/sesiones` con su sitio; revocar desde la pantalla → el popup vuelve a «Vincular».
  Si este Chromium no carga extensiones, `pytest.skip` con el motivo (y se dice en el
  informe: no se da por probada).
- [ ] Implementar lo que falte. Verde. Commit.

### Tarea 7: cierre

- [ ] `docs/EXTENSION.md` (qué hace, cómo se instala y vincula, permisos y por qué, qué
  manda y la privacidad, revocar, las rutas), `docs/DEPLOY.md` (`EXTENSION_TOKEN_DIAS`,
  `EXTENSION_MAX_MB`, `PUBLIC_URL`; necesita `DATA_DIR` y `SECRET_KEY`), `.env.example`,
  `README.md`, `CHANGELOG.md` `[2.0.0]` (con un resumen de lo que trae la 2.0 entera), versión
  en `app/__init__.py` y `pyproject.toml`.
- [ ] Batería completa en los dos entornos, ruff, revisión independiente.
- [ ] PR.
