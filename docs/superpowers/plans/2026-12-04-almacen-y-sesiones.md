# Almacén en disco y sesiones cifradas — plan de implementación (etapa 1c de la 2.0)

> **Para quien lo ejecute:** se implementa tarea por tarea, con TDD. Los pasos usan casillas
> (`- [x]`) para seguir el avance.

**Meta:** que una sesión de navegador guardada sobreviva a un reinicio, y dejar listo el
archivo donde después van el historial, los lotes y los programados.

**Arquitectura:** `app/almacen.py` abre un SQLite (`fisherboy.db`, WAL) en `DATA_DIR`, con
migraciones numeradas; lo toca sólo la API. `app/sesiones_guardadas.py` envuelve el guardado
de sesiones de hoy (Redis) con la misma interfaz (`load/save/delete`): el archivo tiene el
original, cifrado; Redis lleva la copia que usa el worker. Las dos se ponen de acuerdo
(«conciliar») cada vez que la API toca una sesión.

**Tecnología:** `sqlite3` de la biblioteca estándar y `cryptography` (ya es dependencia).

**Diseño:** `docs/superpowers/specs/2026-12-04-fisherboy-2-design.md`, sección 0 («Sesiones
guardadas, en el almacén», «Almacén» y decisión 2). Las capacidades nuevas de `ROLE_CAPS` que
esa sección lista se agregan con la función que las usa (historial, lotes, programados,
extensión), no acá.

## Restricciones

- Repo público: sin datos personales ni nombres de otros proyectos.
- TDD, `pytest` en verde, `ruff check app tests` limpio, cobertura ≥ 65 %.
- Versión `1.19.0`, con su sección en `CHANGELOG.md`.
- El worker no cambia: sigue leyendo y escribiendo sesiones en Redis, y no tiene el volumen.
- Sin volumen, sin `SECRET_KEY` o sin poder abrir el archivo, todo funciona como en 1.18.0
  (sesiones sólo en Redis) y la interfaz lo avisa.
- Texto nuevo de interfaz, por `app/ui/i18n.js` en los 7 idiomas.
- `BROWSER_SESSION_TTL_S` pasa de 7 a 30 días por defecto.

## Qué revisar con lupa

1. **Otra `SECRET_KEY`** (o una fila rota): la sesión se trata como si no estuviera; nada se
   cae y la próxima vez que se guarde, se pisa.
2. **`DATA_DIR` que no existe, no se puede escribir o tiene un archivo roto**: el almacén no
   está disponible, se avisa una vez en el registro y la app sigue.
3. **Una fila de otro dueño**: no se puede leer aunque se la copie a mano dentro del archivo
   (lo cifrado lleva adentro de quién es y cómo se llama, y se comprueba al abrir).
4. **Una sesión vencida** no se repone a Redis; se borra.
5. **Redis caído al leer desde la API** (login en pantalla, video): la sesión sale del archivo.
6. **El dueño no queda en claro en el disco**: se guarda resumido (hash), como en Redis.
7. **Lo que guarda el worker**: si Redis tiene una copia, es la más nueva y manda. Se pasa al
   archivo al encolar el trabajo siguiente, al leer la sesión desde la API y cuando la API ve
   terminado un trabajo que la usó. (Cuando exista el aviso de «trabajo terminado» del
   historial, también ahí.)

---

### Tarea 1: el almacén

**Archivos:** crear `app/almacen.py`; test `tests/test_almacen.py`.

**Interfaces que produce:**
- `Almacen(data_dir: str)`; `.ruta` (`<data_dir>/fisherboy.db`).
- `.disponible() -> bool` — abre (y crea) el archivo y corre las migraciones pendientes; False
  si no se puede. No lanza.
- `.conexion()` — administrador de contexto: una conexión `sqlite3` (filas por nombre), hace
  commit al salir bien y rollback si hubo error. Lanza `AlmacenNoDisponible`.
- `MIGRACIONES: list[str]` — la número N lleva `PRAGMA user_version` a N. La 1 crea
  `sesiones(dueno TEXT, nombre TEXT, cifrada TEXT, huella TEXT, actualizada INTEGER,
  vence INTEGER, PRIMARY KEY (dueno, nombre))`.

- [x] Tests: crea el archivo y la tabla; reabrir no repite migraciones; una migración que
  falla no deja la versión a medias; carpeta imposible → `disponible()` False sin lanzar;
  archivo que no es SQLite → False; commit y rollback de `conexion()`.
- [x] Implementar, verde, commit.

### Tarea 2: sesiones guardadas en el archivo, cifradas

**Archivos:** crear `app/sesiones_guardadas.py`; test `tests/test_sesiones_guardadas.py`.

**Interfaces que produce:** `SesionesGuardadas(redis_store, almacen, secreto: str, ttl_s: int)`
con `persistentes() -> bool`, `load(owner, name) -> dict | None`, `save(owner, name, state)
-> bool`, `delete(owner, name) -> bool`, `conciliar(owner, name) -> None`, `purgar() -> int`.

- [x] Tests: guardar escribe en los dos lados y en el archivo no hay nada legible; Redis
  vacío → `load` repone desde el archivo, con el tiempo que le queda; Redis con una copia más
  nueva → `conciliar` la pasa al archivo; sin cambios no reescribe; vencida → no se repone y
  se borra; otra `SECRET_KEY` → como si no estuviera; fila movida a otro dueño → no abre;
  Redis caído → sale del archivo; sin almacén o sin secreto → igual que el guardado de hoy;
  `delete` borra de los dos lados.
- [x] Implementar, verde, commit.

### Tarea 3: enganchar la API

**Archivos:** `app/api/contexto.py`, `app/main.py`, `app/api/trabajos.py`,
`app/api/descargas.py`, `app/api/sesion.py`, `app/config.py`; tests de rutas.

- [x] `Contexto.almacen` y `Contexto.login_store()` devuelve `SesionesGuardadas` (login en
  pantalla, VNC y agente no cambian: misma interfaz). El puente del video usa el mismo.
- [x] `POST /api/jobs` con `session`: concilia antes de encolar. `GET /api/jobs/{id}` de un
  trabajo terminado que usó una sesión: concilia.
- [x] `GET /api/me`: `"almacen"` y `"sesiones_persistentes"`.
- [x] `BROWSER_SESSION_TTL_S` por defecto 30 días.
- [x] Tests de punta a punta con `DATA_DIR` temporal: guardar, vaciar Redis, encolar → el
  worker la encuentra; sin `DATA_DIR` usable → todo como antes.

### Tarea 4: la interfaz avisa, documentación y cierre

- [x] Aviso bajo el campo de sesión cuando `sesiones_persistentes` es falso (7 idiomas);
  test estático y en Chromium.
- [x] `docs/DEPLOY.md`, `docs/ACTIONS.md`, encabezado de `session_store.py`, `.env.example`.
- [x] `CHANGELOG.md` `[1.19.0]`, versión, `pytest` completo, `ruff`, commit.
