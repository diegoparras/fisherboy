# Dueño estable — plan de implementación (etapa 1 de la 2.0)

> **Para quien lo ejecute:** se implementa tarea por tarea, con TDD. Los pasos usan casillas
> (`- [x]`) para seguir el avance.

**Meta:** que lo de cada uno siga siendo suyo al volver a entrar: los trabajos, las sesiones
guardadas y las sesiones de agente pasan de ser «del login» a ser «del dueño».

**Arquitectura:** una sola función, `auth.dueno_de(request)`, dice de quién es un pedido. Con
Lockatus es la persona (`sub` del token, que ahora viaja en la cookie de Fisherboy); con
contraseña por rol o con `API_TOKEN`, el rol; en modo abierto anónimo, nadie. El sobre lleva
`meta["dueno"]` y todo control de pertenencia compara contra eso.

**Tecnología:** FastAPI, pytest, sin dependencias nuevas.

**Diseño:** `docs/superpowers/specs/2026-12-04-fisherboy-2-design.md`, sección 0 («Dueño
estable» y decisión 1). La sección 0 del diseño se entrega en tres partes, cada una con su
revisión: partir `main.py` (1.17.1, ya hecha), **esta** (1.18.0) y el almacén en disco con
las sesiones guardadas cifradas (la siguiente). Acá las sesiones siguen en Redis: sólo
cambia de quién son.

## Restricciones

- Repo público: sin datos personales ni nombres de otros proyectos.
- TDD, `pytest` en verde, `ruff check app tests` limpio, cobertura ≥ 65 %.
- Versión `1.18.0` en `app/__init__.py` y `pyproject.toml`, con su sección en `CHANGELOG.md`.
- Ninguna ruta cambia de forma. `identity_from_request` y `role_from_request` conservan firma
  y comportamiento (los tests los parchean).
- Texto nuevo de interfaz, por `app/ui/i18n.js` en los 7 idiomas.
- Una cookie emitida antes de actualizar (sin `sub`) sigue valiendo hasta que vence.

## Qué revisar con lupa

1. **Cookie vieja con Lockatus**: sin `sub`, el dueño es el rol hasta que la persona vuelva a
   entrar; no tiene que dar error.
2. **Dos personas del mismo rol con Lockatus** no se ven los trabajos ni las sesiones; **dos
   logins del mismo rol en modo local**, sí (decisión 1).
3. **Visitante anónimo (`HUMAN_OPEN`)**: sin dueño. Su trabajo se sigue pudiendo pedir por id
   como hoy, y no puede guardar ni usar sesiones con nombre de otros.
4. **Un sobre en vuelo creado antes de actualizar** (sólo `owner_jti`) se sigue controlando
   con la regla vieja.
5. **Un `sub` con caracteres raros o muy largo** no rompe una clave de Redis ni un nombre de
   archivo: en las claves va resumido (hash), como ya se hace con el dueño de las sesiones.
6. **Ventanas en vivo** (login en pantalla, VNC, agente corriendo): siguen pidiendo su token
   al azar, que sólo recibe quien la abrió. El dueño es una segunda traba, no la única.

---

### Tarea 1: `dueno_de` y el `sub` en la cookie

**Archivos:** modificar `app/security/auth.py`; test nuevo `tests/test_dueno.py`.

**Interfaces que produce:**
- `auth.make_token(role: str, *, sub: str | None = None, nombre: str | None = None) -> str` —
  el payload suma `sub` y `nombre` sólo si vienen (`nombre` recortado a 80 caracteres).
- `auth.dueno_de(request) -> str | None` — `"p:<sub>"` si la cookie trae `sub`; si no, el rol
  (`"dios"`, `"angel"`, `"humano"`); `None` si no hay sesión o si el rol salió de
  `HUMAN_OPEN` sin credencial.
- `auth.nombre_de(request) -> str | None`.

- [x] Tests (fallan primero): cookie local → rol; cookie con `sub` → `p:<sub>`; `API_TOKEN` →
  su rol; sin credencial y `FISHERBOY_OPEN_GOD` → `"dios"`; sin credencial y `HUMAN_OPEN` →
  `None`; sin nada → `None`; con `identity_from_request` parcheado a `("humano", "j1")` y sin
  cookie → `"humano"` (el rol sale de ahí, no de otro lado); token viejo sin `sub` válido.
- [x] Implementar. `dueno_de` toma el rol de `identity_from_request` (por el módulo, para que
  un parche valga) y sólo mira el token para el `sub`.
- [x] Verde, y commit.

### Tarea 2: Lockatus entrega la persona

**Archivos:** el router de sesión (`app/api/`, tras partir `main.py`); `tests/test_lockatus*.py`
o el que cubra `/auth/callback`; `app/ui/` para mostrar el nombre.

- [x] Test: tras `/auth/callback` con claims `{sub, name, role}`, la cookie de Fisherboy trae
  `sub` y `nombre`; `GET /api/me` devuelve `"nombre"` (y no lo devuelve en modo local).
  Nombre: `name`, o `preferred_username` si falta.
- [x] Implementar: `make_token(role, sub=claims.get("sub"), nombre=…)`; `/api/me` suma
  `nombre` cuando hay.
- [x] Interfaz: el nombre aparece en el menú de usuario, junto al rol (se pinta como texto).
  Test estático y uno en Chromium simulando `/api/me`.
- [x] Verde, y commit.

### Tarea 3: los trabajos son del dueño

**Archivos:** router de trabajos, `app/mcp_server.py`, `app/models.py` (`_SENSITIVE_META` suma
`"dueno"`), tests de trabajos.

**Regla:** al admitir, `sobre.meta["dueno"] = dueno_de(request)` (en el MCP, el rol de
`MCP_ROLE`); `owner_jti` se sigue escribiendo. Al leer (`GET /api/jobs/{id}` y sus
artefactos): si el sobre tiene `dueno`, pasa quien tenga ese dueño o sea `dios`; si no lo
tiene, vale la regla de hoy con `owner_jti`.

- [x] Tests: mismo rol local, otro login → 200 (antes 404); Lockatus, otra persona del mismo
  rol → 404; `dios` → 200; sobre viejo sin `dueno` → regla vieja; `dueno` no sale en la
  respuesta ni en el callback; trabajo anónimo sin dueño → como hoy.
- [x] Los tests existentes que afirman «otro login del mismo rol recibe 404» cambian a
  propósito: es la decisión 1. Se listan en el commit.
- [x] Implementar, verde, commit.

### Tarea 4: las sesiones guardadas y las del agente son del dueño

**Archivos:** los cuatro lugares donde hoy se arma el dueño como `str(jti or role)`:
`app/pipeline.py` (`kw["session_owner"]`, hoy `owner_jti` o el rol), el ayudante
`_login_ident` del login en pantalla (lo usan también VNC y su WebSocket), la descarga de
video (puente con la sesión guardada) y el agente; y sus tests.

**Regla:** el dueño de una sesión guardada es `meta["dueno"]` del trabajo (si el sobre es
viejo y no lo trae, `owner_jti` o el rol, como hoy) o `dueno_de` del pedido en las rutas que
guardan o leen directo. Sin dueño (anónimo) no se guardan ni se leen sesiones con nombre. Las
ventanas en vivo (login en pantalla, VNC, agente) se controlan con ese mismo dueño, además
de su token.

- [x] Tests: guardar con un login y usar con otro del mismo rol → entra logueado; Lockatus,
  otra persona → no la encuentra; anónimo → no guarda; con `API_TOKEN` sigue igual que hoy
  (la clave de Redis no cambia para el dueño por rol).
- [x] Implementar, verde, commit.

### Tarea 5: cierre

- [x] `docs/DEPLOY.md`: en modo local, quienes comparten la contraseña de un rol comparten
  sus trabajos y sesiones guardadas; para separar personas, Lockatus. Las sesiones guardadas
  antes de actualizar con login por contraseña dejan de verse y vencen solas en 7 días.
- [x] `CHANGELOG.md` `[1.18.0]`, versión, `pytest` completo, `ruff`, commit.
