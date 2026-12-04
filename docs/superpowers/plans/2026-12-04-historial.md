# Historial — plan de implementación (etapa 2 de la 2.0, versión 1.20.0)

> **Para quien lo ejecute:** se trabaja tarea por tarea, con TDD (la prueba primero, verla
> fallar, después el código). Las casillas (`- [ ]`) llevan la cuenta.

**Meta:** lo que Fisherboy scrapeó queda guardado: se puede volver a ver, bajar, relanzar y
borrar, también después de las 24 horas que dura un trabajo en Redis.

**Arquitectura:** el worker, al terminar un trabajo con dueño, empuja su id a una lista de
Redis. La API la vacía (un hilo, y también cada vez que alguien pide el historial) y escribe
una fila en el almacén (`fisherboy.db`, migración 2). El worker no toca el disco.

**Diseño:** `docs/superpowers/specs/2026-12-04-fisherboy-2-design.md`, sección «1. Historial».

## Reglas de toda la etapa

- Sin almacén (o sin dueño) no se guarda nada y nada se rompe: las rutas contestan vacío con
  `"disponible": false` y la pantalla lo dice.
- Ningún secreto llega a la base. El pedido se arma con una **lista de lo que sí se guarda**
  (no con una de lo que se quita); de los secretos sólo queda el nombre.
- El resultado guardado es `Sobre.public_dump()`: lo mismo que ya recibió la persona.
- Lo de otro dueño es 404. `dios` no ve el historial de otros.
- El dueño va resumido (hash), como en las sesiones guardadas.
- Interfaz: tabla común (`montarTabla`: filtro, orden, paginación), sin emojis, iconos de
  línea, claro/oscuro, textos en los 7 idiomas por `i18n.js`.

## Qué puede salir mal sin que lo note una prueba suelta (se prueba cada uno)

1. **Un secreto en la base**: se prueba con cada clave de `_SENSITIVE_META` y con una acción
   marcada `secret`, mirando los bytes crudos del archivo.
2. **Un trabajo terminado que se pierde** porque la API estaba caída o se cayó a mitad de
   escribir: el id se quita de la lista recién después de guardar; guardar dos veces el
   mismo id no duplica.
3. **Un resultado enorme** que infla el archivo: pasado el tope se guarda la fila sin
   contenido, y la pantalla lo dice.
4. **El historial de otro**: listar, ver, bajar un archivo y borrar, cada uno con otro dueño.
5. **Borrar no borra del todo**: la fila, el contenido y los archivos copiados se van juntos.

---

### Tarea 1: guardar y leer (`app/historial.py`, migración 2)

**Archivos:** `app/almacen.py` (migración 2), crear `app/historial.py`, `app/config.py`;
test `tests/test_historial.py`.

**Tabla `historial`:** `id` (PK, el job_id), `dueno` (hash), `rol`, `url`, `pedido_en`,
`terminado_en` (segundos), `estado`, `tier`, `modo`, `formato`, `origen`, `vista`
(`una-pagina` | `rastrear` | `redes`), `pedido` (JSON), `secretos` (JSON, lista de nombres),
`resultado` (BLOB zlib del sobre público), `archivos` (JSON, nombres), `bytes`,
`sin_contenido` (pasó el tope: queda el sobre sin su contenido). Índice `(dueno, terminado_en)`.

**Interfaces que produce:**
- `pedido_de(sobre) -> tuple[dict, list[str]]` — el pedido relanzable y los nombres de los
  secretos que llevaba. Se guardan: `url`, `privacy_mode`, `output_format`, `tier_hint`,
  `crawl_depth`, `max_pages`, `paginate`, `crawl_scope`, `capture_api`, `social`,
  `max_posts`, `tarantula`, `extract_schema`, `session`, y `actions` pasadas por
  `fetchers.actions.redact`. Secretos (sólo el nombre): `proxy`, `captcha`, `cookies`,
  `cookies_browser`, `login`, `callback_url`, y `actions` si alguna iba marcada `secret`.
- `Historial(almacen, data_dir, *, dias, maximo, max_mb)` con:
  `disponible()`, `guardar(sobre, archivos: dict[str, bytes] | None = None) -> bool`
  (sin dueño o sin terminar → False; idempotente), `listar(dueno) -> list[dict]` (sin el
  contenido), `leer(dueno, id) -> dict | None` (el sobre público; `{"sin_contenido": True}`
  en meta si no se guardó), `archivo(dueno, id, nombre) -> bytes | None`,
  `borrar(dueno, id) -> bool`, `borrar_todo(dueno) -> int`, `ocupa(dueno) -> int`,
  `purgar() -> int` (más viejos que `dias` y los que pasan `maximo` por dueño).
- Los archivos (capturas, PDF) van a `<DATA_DIR>/historial/<id>/<nombre>`; el nombre se
  valida contra los que registró el trabajo (nada de rutas).
- Config: `HISTORIAL_DIAS` (30), `HISTORIAL_MAX` (2000), `HISTORIAL_MAX_MB` (20).

- [x] Tests (ver «Qué puede salir mal» 1, 3, 4, 5) + migrar desde la versión 1 con datos.
- [x] Implementar, verde, commit.

### Tarea 2: del worker a la API

**Archivos:** `app/queue.py`, `app/worker.py`, crear `app/recolector.py`,
`app/api/trabajos.py` y `app/mcp_server.py` (de dónde vino), `app/main.py` (el hilo);
tests `tests/test_recolector.py`.

- `JobQueue.avisar_terminado(job_id)` (LPUSH a `fisherboy:terminados`) y
  `JobQueue.terminado_pendiente() -> str | None` / `terminado_listo(job_id)`: se mira el
  más viejo sin sacarlo y se quita recién cuando quedó guardado.
- El worker avisa después de `queue.save(sobre)`, sólo si el sobre tiene dueño.
- `sobre.meta["origen"]`: `pantalla` (cookie de sesión), `api` (`API_TOKEN`), `mcp`.
- `Recolector(queue, historial)`: `pasada() -> int` (vacía la lista; un id sin sobre se
  descarta; si guardar falla, el id queda y se corta la pasada; a la tercera falla del
  mismo id se descarta, para que no trabe a los demás) y `arrancar()`/`detener()`
  (hilo que hace una pasada cada 2 s y purga una vez por hora). El hilo se arranca en el
  arranque de la app sólo si el almacén está disponible; los tests llaman a `pasada()`.

- [x] Tests: «Qué puede salir mal» 2; un trabajo sin dueño no se avisa; el origen.
- [x] Implementar, verde, commit.

### Tarea 3: rutas y permisos

**Archivos:** crear `app/api/historial.py`, `app/api/contexto.py`, `app/main.py`,
`app/api/trabajos.py`, `app/api/sesion.py`, `app/security/auth.py`;
test `tests/test_historial_api.py`.

- `GET /api/historial` → `{"disponible", "filas": [...], "ocupa", "topes": {dias, maximo}}`
  (hace una pasada del recolector antes de listar).
- `GET /api/historial/{id}` → el sobre público. `DELETE /api/historial/{id}`,
  `DELETE /api/historial`.
  Lo borrado también se quita de Redis (si no, se seguiría viendo por su id hasta vencer).
- `GET /api/jobs/{id}` y `GET /api/jobs/{id}/artifacts/{name}`: si ya no está en Redis,
  buscan en el historial del que pregunta.
- `ROLE_CAPS`: `historial: True` en los tres roles. `/api/me`: `"historial"` (hay dueño y el
  rol lo habilita; que haya almacén se ve en `"almacen"`).
- Sin sesión 401; anónimo (sin dueño) 403.

- [x] Tests: «Qué puede salir mal» 4 y 5 por las rutas; sin almacén; el respaldo de
  `GET /api/jobs/{id}`.
- [x] Implementar, verde, commit.

### Tarea 4: la pantalla

**Archivos:** `app/ui/index.html`, crear `app/ui/static/js/historial.js`,
`app/ui/static/js/navegacion.js`, `app/ui/static/fisherboy.css`, `app/ui/i18n.js`;
tests `tests/test_ui_historial.py` (estáticos y en Chromium).

- Vista `historial` en «Scrapear», debajo de las cuatro. La ve quien tiene `historial`.
- Tabla (`montarTabla`, id `historial`): cuándo, dirección, tipo, estado, tamaño, acciones.
- Acciones por fila: **ver** (abre el resultado con el visor de siempre, en «Una página»),
  **bajar** (el sobre completo en JSON), **volver a lanzar** (va a la vista que corresponde
  con las opciones cargadas; si llevaba secretos, un aviso dice cuáles cargar de nuevo) y
  **borrar**. Arriba: cuánto ocupa, los topes y «Borrar todo» (pide confirmación).
- Sin almacén: un aviso en lugar de la tabla. Sin contenido guardado: «ver» lo dice.

- [x] Tests: por rol y por ruta; filtro, orden y paginación; cada acción; los 7 idiomas.
- [x] Implementar, verde, commit.

### Tarea 5: documentación y cierre

- [x] `docs/DEPLOY.md` (qué guarda el historial, topes, cómo apagarlo o vaciarlo),
  `.env.example`, `README` si menciona la ventana de 24 horas.
- [x] `CHANGELOG.md` `[1.20.0]`, versión, `pytest` completo, `ruff`, commit.
