# Programados (etapa 4 de la 2.0) — plan de implementación

> **Para quien lo ejecute:** seguir tarea por tarea, con la prueba antes del código
> (superpowers:executing-plans). Las casillas (`- [ ]`) marcan el avance.

**Objetivo:** un trabajo guardado que se repite solo y avisa cuando el contenido cambió.

**Arquitectura:** el programado vive en el almacén (SQLite, sólo la API). Un hilo de la API
mira cada 30 segundos cuáles vencieron y encola un trabajo común. El worker calcula una
huella del resultado antes de anonimizar, la compara con la de la corrida anterior (que viaja
en el sobre) y avisa por webhook si corresponde. Cuando el trabajo vuelve a la API por el
camino de siempre (el recolector), se anota la corrida.

**Con qué:** FastAPI, SQLite (`app/almacen.py`), Redis, la interfaz sin paso de build.

**Diseño:** `docs/superpowers/specs/2026-12-04-fisherboy-2-design.md`, sección «3. Programados».

## Reglas que valen para todo

- Rama `feat/programados`, versión `1.22.0`. Sin push ni merge sin el OK de Diego.
- El repo es público: nada de datos personales ni nombres de otros proyectos.
- Un programado no guarda secretos por trabajo. Si el pedido trae uno se rechaza diciendo
  cuál y qué usar en su lugar (una sesión guardada, el proxy del servidor).
- Cada uno ve y toca sólo sus programados (también `dios`): lo de otro es 404.
- Toda tabla de la interfaz lleva filtro, orden y paginación (la tabla común, `montarTabla`).
- Textos nuevos en `app/ui/i18n.js`, en los 7 idiomas. Sin emojis, íconos de línea.
- La hora de «todos los días a las…» es la de la zona `TZ` del servidor; la pantalla lo dice.
- En las pruebas el reloj se inyecta: nada espera de verdad.

## Qué puede salir mal (y lo prueba alguna tarea)

1. Dos réplicas de la API disparan el mismo programado dos veces. → candado en Redis y
   «tomar» el programado con un `UPDATE … WHERE en_curso = ''` (tarea 3).
2. Un programado avisa «cambió» siempre porque la página trae la hora o un contador. →
   «ignorar las líneas que contengan…» (tarea 2).
3. En modo opaco los marcadores de la anonimización cambian de una corrida a otra y todo
   parece distinto. → la huella se calcula antes de anonimizar (tarea 2).
4. La huella deja ver el contenido. → son resúmenes HMAC con `SECRET_KEY`, y no salen por
   ninguna respuesta ni van al historial (tarea 2).
5. El worker se cae con la corrida a medias y el programado queda «en curso» para siempre. →
   pasado un tiempo sin noticias cuenta como falla y se libera (tarea 3).
6. Un sitio caído hace fallar el programado cada hora para siempre. → tres fallas seguidas
   lo pausan y lo marcan (tarea 4).
7. Alguien programa algo que su rol no puede pedir, o más programados que su tope. → la
   misma puerta que un trabajo suelto, al crear y en cada corrida (tareas 1 y 3).
8. El webhook apunta a una dirección interna. → las reglas de `callback_url` que ya existen,
   al guardar y al avisar (tareas 1 y 4).
9. Sin volumen de datos no hay dónde guardar. → la pantalla lo avisa y las rutas dan 503
   (tareas 1 y 5).

---

### Tarea 1: guardar un programado

**Archivos:** `app/almacen.py` (migración 3), crear `app/programados.py`, `app/security/auth.py`
(`programar`), `app/config.py`. Pruebas: `tests/test_programados.py`.

**Tablas** (migración 3):

- `programados`: `id`, `dueno` (resumido), `rol`, `nombre`, `pedido` (JSON, sin secretos: lo
  que arma `historial.pedido_de`), `cada` (JSON), `avisar` (`cambio` | `siempre` | `nunca`),
  `webhook` (cifrado con `SECRET_KEY`, o vacío), `ignorar` (JSON, lista de textos), `activo`,
  `creado_en`, `proxima`, `en_curso` (id del trabajo que no terminó), `en_curso_desde`,
  `fallas`, `huella` (la referencia), `ultima_en`, `ultimo_estado`, `ultimo_cambio_en`,
  `sin_ver`.
- `corridas`: `job_id` (clave), `programado`, `cuando`, `estado`, `cambio` (0/1), `resumen`
  (JSON). Índice por `(programado, cuando)`.

**Cada cuánto** (`cada`): `{"tipo": "horas", "n": 6}`, `{"tipo": "diario", "hora": "08:30"}` o
`{"tipo": "semanal", "dia": 0..6, "hora": "08:30"}` (0 = lunes). Mínimo
`PROGRAMADO_MIN_MINUTOS` (60) entre corridas.

**Produce:**

- `proxima(cada: dict, desde: int) -> int` — la próxima corrida después de `desde`.
- `validar_cada(cada, min_minutos) -> dict` (lanza `ValueError` con el motivo).
- `secretos_de(pedido: dict) -> list[str]` — los nombres de lo que no se puede guardar.
- `class Programados(almacen, secreto, *, min_minutos, max_por_rol)` con `disponible()`,
  `crear(dueno, rol, datos) -> dict`, `listar(dueno)`, `leer(dueno, id)`,
  `cambiar(dueno, id, datos)`, `borrar(dueno, id)`, `corridas(dueno, id)`, `sin_ver(dueno)`,
  `marcar_visto(dueno, id)`.
- `ROLE_CAPS[...]["programar"]`: humano 0, ángel 10, dios 50.
- Config: `programado_min_minutos` (60), `programado_cada_s` (30), `programado_corte_s` (7200).

- [x] Pruebas: `proxima` en los tres tipos (incluido «hoy ya pasó la hora» y cambio de
  semana); mínimo entre corridas; un pedido con proxy, cookies, login, resolvedor o acciones
  con secreto se rechaza nombrando cuál; tope por rol; el de otro no existe; el webhook no
  queda en claro en el archivo; sin almacén `disponible()` es False y nada lanza.
- [x] Implementar, ver las pruebas pasar, commit.

### Tarea 2: la huella y la comparación

**Archivos:** crear `app/huella.py`; `app/pipeline.py` (calcularla antes de anonimizar, en las
cuatro ramas), `app/models.py` (`_SENSITIVE_META`). Pruebas: `tests/test_huella.py`,
`tests/test_pipeline_huella.py`.

**Produce:**

- `huella_de(secreto: str, *, texto: str | None, registros: list | None, ignorar: list[str]) -> dict`
  - con registros: `{"tipo": "registros", "r": {clave: {campo: resumen}}}`; la clave es el
    enlace (`url`, `link`, `href`, `permalink`) o, si no hay, el título; si tampoco, el
    resumen del registro entero.
  - sin registros: `{"tipo": "lineas", "l": [resumen, …]}` del Markdown, línea por línea, sin
    espacios de más, sin líneas vacías y sin las que contengan algún texto de `ignorar`.
  - con registros **y** texto (la araña: registros más el texto de cada página): la de
    registros con una lista `l` además, y se comparan las dos cosas.
  - Los resúmenes son HMAC-SHA256 con `secreto`, cortados a 16 caracteres. Tope: 5.000
    líneas o 1.000 registros (lo que sobra se resume junto en una entrada). El tope es bajo
    porque la huella viaja en el sobre, la anterior y la nueva.
  - Sin `secreto` devuelve `None`: sin `SECRET_KEY` no hay comparación.
- `comparar(antes: dict | None, ahora: dict) -> dict`:
  `{"primera": bool, "cambio": bool, "nuevos": n, "se_fueron": n, "cambiaron": n,
  "campos": [nombres], "lineas_mas": n, "lineas_menos": n}`. Si cambia el tipo de huella
  (antes líneas, ahora registros) es un cambio sin detalle.
- El pipeline deja `sobre.meta["huella"]` sólo si `sobre.meta["programado"]` existe.
  Qué se compara en cada rama: página común (también con salida JSON) → el Markdown que se
  trajo, no lo que redactó el modelo; redes → las publicaciones; captura de API → los
  registros y, si no hay, todo lo capturado; araña → registros más el texto de cada página.
  `huella` y `programado` entran en `_SENSITIVE_META`: no salen por la API, el callback ni
  el historial.

- [x] Pruebas: mismo contenido → sin cambio; una línea con la hora, ignorada, no cuenta; un
  registro nuevo, uno que se fue y uno que cambió de precio se cuentan bien y dicen el campo,
  no el valor; el orden de los registros no importa; en modo opaco dos corridas del mismo
  contenido dan la misma huella aunque el anonimizador devuelva marcadores distintos; la
  huella no contiene ningún texto del contenido; un trabajo común no lleva huella.
- [x] Implementar, commit.

### Tarea 3: el que dispara

**Archivos:** crear `app/disparador.py` (clase `Disparador`); `app/programados.py` (lo que
usa: `vencidos`, `corriendo`, `para_correr`, `tomar`, `soltar`, `saltear`, `falla`),
`app/api/admision.py` (`armar_guardado`), `app/main.py`, `app/api/contexto.py`,
`app/almacen.py` (columna `de_quien`). Pruebas: `tests/test_programados_disparo.py`.

**Lo que cambió al hacerlo:**

- El almacén guarda al dueño resumido y un programado corre sin nadie que diga «soy yo»:
  se guarda además quién es, cifrado con `SECRET_KEY` (columna `de_quien`, atado al id). Por
  eso **sin `SECRET_KEY` no hay programados** (`SinClave`, `disponible()` da False).
- No hay candado en Redis: «tomar» es un solo `UPDATE` que vale si el programado sigue como
  se lo vio (`en_curso = ''` y la misma `proxima`). Lo mismo `falla` y `saltear`. Dos
  procesos no lanzan ni cuentan dos veces.

**Cómo:** un hilo cada `programado_cada_s`. Cada pasada:

1. revisa **todas** las corridas sin cerrar (le toque o no, activo o no): si el trabajo ya
   no está en Redis (pasado un minuto de gracia) o lleva más de `programado_corte_s`, es una
   falla con su motivo y queda libre;
2. busca los `activo = 1 AND proxima <= ahora`. Si el anterior sigue corriendo, ese turno se
   saltea; si terminó y falta anotarlo, espera. Si está libre: arma el sobre con
   `admision.armar_guardado(...)` (la puerta de siempre, con el rol guardado y el webhook
   como `callback_url`); si la puerta lo rechaza es una falla con ese motivo y pasa al turno
   que sigue; a la tercera seguida se pausa solo;
3. le agrega `meta["programado"] = {"id", "huella": la referencia, "ignorar", "avisar"}`, lo
   toma (pasa al turno que sigue, contado desde ahora), repone la sesión guardada y la copia
   del modelo de IA (`preparar`) y encola. Si no llega a entrar a la cola, lo suelta.

**Produce:** `Disparador(programados, cola, armar, *, preparar=None, cada_s, corte_s,
por_pasada=50, ahora=time.time)` con `pasada() -> int`, `correr_ahora(dueno, id) -> str | None`
(lanza `EnCurso`; deja pasar el `Rechazo` de la puerta; no toca el horario), `arrancar()`,
`detener()`, `andando()`.

- [x] Pruebas (con reloj a mano): dispara el vencido y no el que no venció; dos pasadas
  seguidas no encolan dos veces; dos disparadores sobre el mismo almacén y el mismo Redis
  encolan una sola vez; con el anterior sin terminar no encola otro; pasado el corte lo
  libera y cuenta la falla; uno pausado no corre; el trabajo encolado es de su dueño, con
  origen `programado`, sin secretos; `correr_ahora` no espera a la hora; Redis caído o
  almacén no disponible no tumban el hilo.
- [x] Implementar, commit.

### Tarea 4: cuando la corrida termina

**Archivos:** `app/worker.py` (comparar y decidir el aviso), `app/recolector.py` (anotar la
corrida), `app/programados.py` (`anotar(sobre)`), `app/main.py`. Pruebas:
`tests/test_programados_corrida.py`, `tests/test_worker.py`.

- **En el worker**, después de `process_job`: si el sobre es de un programado y terminó bien,
  `meta["cambio"] = comparar(referencia, huella)`. El webhook se llama si `avisar` es
  `siempre`, o si es `cambio` y hubo cambio; la primera corrida nunca avisa. El cuerpo del
  aviso es el sobre público de siempre, que ya trae `meta.cambio`.
- **En la API**, el recolector llama a `programados.anotar(sobre)` para lo que trae
  `meta["programado"]`: guarda la corrida, libera `en_curso`, actualiza la referencia (sólo
  si terminó bien), `ultima_en`, `ultimo_estado`; si cambió, `ultimo_cambio_en` y `sin_ver + 1`;
  si falló, `fallas + 1` y a la tercera seguida `activo = 0`; si anduvo, `fallas = 0`.
- El recolector arranca si el historial está prendido **o** si hay programados; con el
  historial apagado sólo anota corridas.
- Lo que quedó distinto al escribirlo: `avisar: siempre` avisa también cuando la corrida
  falla; el sobre lleva además `meta["programado_id"]`, que sí sale en el aviso y en el
  historial (`meta["programado"]` es interno); una corrida que el disparador ya dio por
  perdida no se reabre si al final termina; de `meta["cambio"]` se guarda sólo lo esperado
  y con tope (viene por Redis).

- [x] Pruebas: la primera corrida es la referencia y no avisa; la segunda igual no avisa y
  la distinta sí (según `avisar`); `nunca` no llama; un error no cambia la referencia; tres
  fallas seguidas pausan y una buena en el medio vuelve la cuenta a cero; anotar dos veces
  la misma corrida no duplica; un programado borrado mientras corría no rompe; con el
  historial apagado las corridas igual se anotan.
- [x] Implementar, commit.

### Tarea 5: las rutas

**Archivos:** crear `app/api/programados.py`; `app/main.py`; `app/api/sesion.py` (`/api/me`
informa `programar`). Pruebas: `tests/test_programados_api.py`.

`GET` y `POST /api/programados`; `GET`, `PUT` y `DELETE /api/programados/{id}`;
`POST /api/programados/{id}/correr`; `GET /api/programados/{id}/corridas` (marca como vistos
sus cambios); `GET /api/programados/novedades` → `{"sin_ver": n}`.

El cuerpo de `POST`/`PUT`: `nombre`, `cada`, `avisar`, `webhook`, `ignorar`, `activo` y
`pedido` (los campos de `JobRequest`). El `pedido` pasa por `armar_sobre` en seco: lo que el
rol no puede pedir, tampoco se puede programar.

Lo que quedó distinto al escribirlo: `/api/me` informa además `programar_falta` (`"clave"`,
`"almacen"` o nada) y da `programar: 0` a quien no podría volver a ver lo que programe (el
visitante anónimo, una sesión que no dice quién es); al cambiar el pedido el programado pasa
a correr con el rol de quien lo edita (el `rol` del pedido puede bajarlo, nunca subirlo);
`correr` responde 409 si ya hay una corrida en curso y cuenta para `MAX_JOBS_PER_MIN`; de
cada programado se guardan las últimas 500 corridas (`CORRIDAS_MAX`).

- [x] Pruebas: sin sesión 401, visitante anónimo 403, rol sin `programar` 403; crear, leer,
  cambiar, pausar, borrar; lo de otro es 404 también para `dios`; el tope del rol; un
  secreto en el pedido es 400 diciendo cuál; un webhook a una dirección interna es 400; el
  webhook no vuelve en las respuestas (sólo si hay o no); sin almacén 503; `correr` encola.
- [x] Implementar, commit.

### Tarea 6: la pantalla

**Archivos:** `app/ui/index.html`, `navegacion.js`, crear `app/ui/static/js/programados.js`,
`historial.js` («Programar este trabajo»), `sesion.js`, `fisherboy.css`, `i18n.js`. Pruebas:
`tests/test_ui_programados.py` y las de menú y estáticos.

- Vista «Programados» en «Scrapear», después de «Lote». Tabla: nombre, dirección, cada
  cuánto, última corrida, último cambio, estado (activo, pausado, con fallas). Acciones:
  editar, correr ahora, pausar o reanudar, ver corridas, borrar (con confirmación).
- Un programado se crea desde un trabajo que ya se hizo: en el historial, «Programar este
  trabajo» abre el formulario (nombre, cada cuánto, avisar, webhook, ignorar líneas) con el
  pedido de esa fila. «Nuevo» en la pantalla explica eso y lleva al historial. Si el pedido
  llevaba secretos, el formulario dice cuáles hay que reemplazar y no deja guardar.
- «Ver corridas»: tabla con cuándo, estado, si cambió y el resumen («3 nuevos, 1 cambió»);
  cada fila abre el resultado con el visor de siempre.
- El ítem del menú lleva un número con los cambios sin ver (se pide al cargar y al entrar).
- Sin almacén: un aviso en lugar de la tabla.
- Lo que quedó distinto al escribirlo: si el trabajo original llevaba secretos (proxy,
  cookies, login), el formulario **avisa cuáles no se guardan y deja programar** — el
  historial nunca los guardó, así que el pedido ya viene sin ellos —; sólo traba el guardado
  cuando eran acciones con textos secretos, porque sin ellas el trabajo no es el mismo. La
  tabla quedó en seis columnas para que entre en una pantalla de 1280 sin correrla de
  costado: nombre (debajo, cada cuánto y la dirección), próxima, última corrida, último
  cambio, estado y acciones; las fechas van en dos renglones. Mientras hay una corrida en
  curso la pantalla se actualiza sola; el aviso de qué le falta al servidor (clave o
  volumen) sale de `/api/me`.

- [x] Pruebas estáticas y con Chromium (API falsa), claro y oscuro, 1280 y 390.
- [x] Implementar, mirar capturas, commit.

### Tarea 7: documentación y versión

- [x] `docs/DEPLOY.md` (sección «Scheduled jobs», variables), `.env.example`, `README.md`,
  `CHANGELOG.md` `[1.22.0]`, versión en `pyproject.toml` y `app/__init__.py`.
- [x] Batería completa en los dos entornos, ruff, revisión independiente. *(1819 pruebas en
  Python 3.13 y 3.14; dos revisiones independientes —servidor y pantalla— con sus arreglos y
  mutantes para cada uno.)*
- [ ] PR.
