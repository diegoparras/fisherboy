# Modelo de IA configurable desde la pantalla — plan de implementación

> **Para quien lo ejecute:** se implementa tarea por tarea con TDD (cada prueba se ve fallar
> antes de escribir el código). Los pasos usan casillas (`- [ ]`) para llevar la cuenta.

**Meta:** elegir proveedor, modelo y clave de IA desde la pantalla (sólo `dios`), con soporte
para OpenRouter, OpenAI, Anthropic y «otro compatible», guardado cifrado en un archivo de volumen.

**Arquitectura:** un módulo nuevo (`app/ajustes_ia.py`) es el único que sabe dónde vive la
configuración: archivo en `DATA_DIR` (la verdad, sólo lo toca la API) y copia cifrada en Redis
(para el worker). La API y el worker le piden «el cliente de IA vigente» en vez de leer
`settings.llm_*`. Anthropic entra con un cliente aparte hecho con su SDK oficial.

**Stack:** Python 3.14, FastAPI, Redis, `cryptography` (Fernet + HKDF), `anthropic>=2,<3`,
interfaz en HTML/JS sin build.

**Diseño:** `docs/superpowers/specs/2026-12-03-modelo-de-ia-configurable-design.md`

## Reglas globales

- Repo público: ninguna clave real, ningún dato personal, ningún nombre de otro proyecto.
- La clave de IA nunca aparece en una respuesta, un log, una excepción ni sin cifrar en disco o Redis.
- Todas las rutas nuevas responden 403 a quien no es `dios`, tenga o no sesión.
- Ninguna prueba sale a internet. `ruff check app tests` limpio.
- Versión 1.16.0 con su sección en `CHANGELOG.md` (sin ella el CI no publica).
- Textos de interfaz en los 7 idiomas (`es, en, fr, pt, it, zh, ja`), castellano rioplatense simple.
- Sin push ni merge sin el OK de Diego.

## Foco de revisión

Lo que el diseño implica y más fácil se rompe en uso real; cada línea tiene su prueba en la
tarea que se indica.

1. Archivo roto, vacío o con campos de más → se usa el entorno y la app arranca (Tarea 1).
2. `SECRET_KEY` cambiada después de guardar → vuelve al entorno, con aviso «cargala de nuevo» (Tarea 1).
3. Cambiar proveedor o URL sin escribir clave → rechazado: una clave no viaja a otro destino (Tarea 1).
4. Worker con copia que no puede descifrar → el trabajo con IA falla con error claro, no cae al entorno (Tarea 3).
5. Un error del proveedor que devuelve la clave en su cuerpo (hay APIs que la repiten) → el
   detalle de «Probar» y los logs no la contienen (Tareas 2 y 4).

---

### Tarea 1: Guardado y resolución (`app/ajustes_ia.py`)

**Archivos:** crear `app/ajustes_ia.py`, `tests/test_ajustes_ia.py`; modificar `app/config.py`.

**Produce:**
- `Settings.data_dir` (`DATA_DIR`, por defecto `/data`), `Settings.llm_provider` (`LLM_PROVIDER`, vacío por defecto), `Settings.secret_key` (`SECRET_KEY`, vacío si no está).
- `PROVEEDORES: dict[str, str | None]` = `openrouter → https://openrouter.ai/api/v1`, `openai → https://api.openai.com/v1`, `anthropic → ""`, `otro → None`.
- `MODELO_SUGERIDO: dict[str, str]` (`anthropic → claude-opus-5-5`; el resto vacío).
- `@dataclass(frozen=True) ConfigIA(proveedor: str, base_url: str, modelo: str, clave: str, origen: str, origen_clave: str)` — `origen` ∈ `pantalla | entorno`; `__repr__` no muestra la clave.
- `class AjusteInvalido(ValueError)`, `class ConfigIlegible(Exception)`.
- `class AjustesIA(settings, *, redis=None)` con:
  - `del_entorno() -> ConfigIA | None`
  - `vigente() -> ConfigIA | None` (archivo si se puede leer; si no, entorno; nunca lanza)
  - `guardar(*, proveedor, base_url="", modelo, clave="", quien="") -> ConfigIA` (valida, cifra, escribe atómico con permisos 600, publica la copia)
  - `borrar() -> None`
  - `estado() -> dict` (el cuerpo del `GET`, sin la clave)
  - `asegurar_copia() -> None` (publica en Redis si falta; no lanza)
- `validar_url(base_url: str, settings) -> str`
- Clave de Redis: `fisherboy:ajustes:ia`. Cifrado: Fernet con clave HKDF-SHA256 de `SECRET_KEY`, `info=b"fisherboy/ajustes-ia/v1"`.

- [ ] Pruebas (se ven fallar): ida y vuelta de `guardar`/`vigente`; el archivo y la copia de Redis no contienen la clave en claro; archivo roto / vacío / JSON que no es objeto → `vigente()` da el entorno; `SECRET_KEY` cambiada → entorno y `estado()["avisos"]` incluye `clave_ilegible`; sin `SECRET_KEY`, `guardar` con clave → `AjusteInvalido`, sin clave sobre la config del entorno → funciona y el archivo no tiene clave; cambiar proveedor o URL sin clave → `AjusteInvalido`; `otro` con `http://`, con usuario en la URL o con IP interna → `AjusteInvalido`; la URL igual a `LLM_API_BASE_URL` se acepta aunque sea interna; proveedor desconocido y modelo vacío → `AjusteInvalido`; `estado()` da `termina_en` sólo con claves de 20+ caracteres; `borrar()` vuelve al entorno y limpia Redis; `repr(ConfigIA)` no contiene la clave; `LLM_PROVIDER=anthropic` por entorno.
- [ ] Implementar. Correr `pytest tests/test_ajustes_ia.py -q` en verde. Commit.

### Tarea 2: Clientes (`app/extractors/llm_anthropic.py` y fábrica)

**Archivos:** crear `app/extractors/llm_anthropic.py`, `tests/test_llm_anthropic.py`; modificar `app/ajustes_ia.py`, `requirements.txt`.

**Produce:**
- `AnthropicClient(api_key: str, model: str, *, timeout_s: float = 120.0, http_client=None).complete(system: str, user: str) -> str`. Lanza `LLMError` (la de `llm_extract`).
  - `messages.create(model, max_tokens=16000, system, messages=[user])`, sin `temperature`.
  - Para `claude-fable-5-2`, `claude-fable-5-1`, `claude-opus-5-5`, `claude-opus-5`, `claude-sonnet-5-5`: va por `client.beta.messages.create` con `betas=["server-side-fallback-2026-07-01"]` y `fallbacks="default"`.
  - Junta los bloques `text`; `stop_reason == "refusal"` → `LLMError("El modelo se negó a responder…")`; `max_tokens` → `LLMError` que lo dice; errores del SDK → `LLMError` con el código HTTP, sin el cuerpo.
- `cliente_para(cfg: ConfigIA) -> Callable[[str, str], str]` en `app/ajustes_ia.py`.
- `requirements.txt`: `anthropic>=2,<3`.

- [ ] Pruebas con el transporte del SDK reemplazado (`httpx2.MockTransport`): forma del pedido (sin `temperature`, `system` y `user` en su lugar, `max_tokens`); respuesta normal con un bloque de pensamiento antes del texto; negativa; 401 y 500 → `LLMError` sin la clave ni el cuerpo; modelo de la lista manda `fallbacks`, otro modelo no; `cliente_para` devuelve el cliente que corresponde a cada proveedor.
- [ ] Implementar. Verde. Commit.

### Tarea 3: Enganche en el worker y en el agente

**Archivos:** modificar `app/worker.py`, `app/pipeline.py`, `app/main.py`, `app/ajustes_ia.py`; crear `tests/test_ajustes_ia_worker.py`.

**Produce:**
- `completar_para_worker(settings, redis) -> Callable[[str, str], str] | None` en `app/ajustes_ia.py`: copia de Redis si hay; si no, entorno; si hay copia con clave que no se puede descifrar, devuelve una función que lanza `LLMError` clara y deja la marca `fisherboy:ajustes:ia:worker_error` (TTL 1 hora).
- `worker.handle_one` refresca `deps.llm_complete` antes de cada trabajo.
- `main.py`: la sesión de agente usa `ajustes.vigente()`; `create_job` llama a `asegurar_copia()`.

- [ ] Pruebas: el worker toma un cambio en el trabajo siguiente sin reiniciar; sin copia usa el entorno; copia ilegible → error claro y marca; `estado()` muestra el aviso `worker_no_lee`; el agente arranca con la config de pantalla.
- [ ] Implementar. Verde (más `tests/test_pipeline*.py` y `tests/test_agent_api.py`). Commit.

### Tarea 4: API (`app/ajustes_api.py`)

**Archivos:** crear `app/ajustes_api.py`, `tests/test_ajustes_api.py`; modificar `app/main.py`.

**Produce:** `registrar(app, settings, get_redis)` con `GET`/`PUT`/`DELETE /api/ajustes/ia` y `POST /api/ajustes/ia/probar`; `/api/me` suma `ia: bool`.
- `probar`: arma la config candidata con las mismas reglas que `guardar` (sin escribir), pide `{"ok": true}` al modelo y devuelve `{ok, ms, detalle}`. Límite: 6 por minuto por IP. El detalle nunca incluye la clave.
- Cada cambio: `log.info` con rol, proveedor y modelo.

- [ ] Pruebas: sin sesión, `humano` y `angel` → 403 en las cuatro rutas; ninguna respuesta contiene la clave ni el texto cifrado; `PUT` válido y luego `GET` con `origen: pantalla`; `PUT` inválido → 400 con el motivo; `DELETE` → `origen: entorno`; `probar` con un cliente de mentira que anda, que falla, y que repite la clave en el error; `/api/me` trae `ia`.
- [ ] Implementar. Verde. Commit.

### Tarea 5: Pantalla

**Archivos:** modificar `app/ui/index.html`, `app/ui/i18n.js`; crear `tests/test_ui_ajustes_ia.py`.

- Entrada «Modelo de IA» en el menú (sólo si `/api/me` dice `role: dios`) y un modal con: estado, proveedor, URL (editable sólo en «otro»), modelo, clave (tipo `password`, `autocomplete="off"`), avisos, y los botones «Probar», «Guardar» y «Volver a lo del servidor» (con confirmación).
- Los datos se pintan con `textContent`, nunca con `innerHTML`.
- Claves de i18n con prefijo `ia.` en los 7 idiomas.

- [ ] Pruebas: el HTML servido trae el modal y la entrada del menú; las claves `ia.*` existen en los 7 idiomas (mismo conjunto en todos).
- [ ] Implementar. Verde. Commit.

### Tarea 6: Despliegue, documentación y versión

**Archivos:** `Dockerfile`, `docker-compose.yml`, `docker-compose.standalone.yml`, `docker-compose.vpn.yml`, `.env.example`, `docs/DEPLOY.md`, `README.md` (si menciona el LLM), `CHANGELOG.md`, `app/__init__.py`, `pyproject.toml`.

- [ ] `Dockerfile`: `/data` con dueño `fisher`. Compose: volumen `fisherboy_data:/data` sólo en la API; `SECRET_KEY` también en el worker donde no llegue por `env_file`.
- [ ] `docs/DEPLOY.md`: montar el volumen, la misma `SECRET_KEY` en el worker, qué pasa si falta cada cosa.
- [ ] 1.16.0 y CHANGELOG. Commit.

### Tarea 7: Verificación final

- [ ] Suite completa y `ruff`.
- [ ] Build de la imagen y arranque con el compose standalone; en el navegador: entrar como `dios`, guardar, probar contra un servidor de mentira, redesplegar el contenedor y ver que la configuración sigue; entrar como `angel` y ver que la entrada no aparece.
- [ ] Revisión con ojos nuevos de toda la rama; corregir lo importante.
