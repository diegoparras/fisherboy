# Fisherboy 2.0 — diseño

Fecha: 2026-12-04 · Estado: aprobado

## Para qué

Hoy Fisherboy es un formulario: se pide una cosa, se mira el resultado y, al pedir la
siguiente, la anterior se pierde de vista. El agente sólo se usa por API. Y los sitios que
piden iniciar sesión obligan a pasar cookies a mano o a loguearse en una pantalla remota.

La 2.0 lo convierte en un lugar donde se trabaja: lo que se corrió queda guardado, se puede
repetir solo y avisar cuando cambia, se le pueden dar muchas direcciones de una vez, el
agente tiene pantallas, y una extensión del navegador le manda la página tal como la ve la
persona.

## Metas

1. **Pantallas del agente**: correr una sesión y verla en vivo, biblioteca de recetas y
   sesiones guardadas. Ya están diseñadas en
   `2026-12-01-menu-lateral-y-servicio-conectado-design.md` (sección 3); acá sólo se ubican
   en el orden de entrega.
2. **Historial**: todo trabajo terminado queda guardado, se puede volver a ver, bajar y
   lanzar de nuevo.
3. **Programados**: un trabajo que se repite solo, y avisa cuando el contenido cambió.
4. **Lotes**: una lista de direcciones con las mismas opciones, y un resultado junto.
5. **Extensión de Chrome**: se baja de Fisherboy como zip y manda la página que la persona
   está viendo, o la sesión de ese sitio.

## Lo que no se hace

- Guardar secretos de un trabajo (proxy con usuario y clave, cookies pegadas, clave del
  resolvedor de CAPTCHA, acciones con contraseñas) en el historial ni en un programado. Lo
  que se repite solo usa una **sesión guardada** (por nombre) y el proxy del servidor.
- Avisos por correo. El aviso es un webhook y una marca en el menú.
- Elegir qué parte de la página se compara al buscar cambios (por selector). Se compara el
  contenido extraído entero; lo otro queda para después si hace falta.
- Publicar la extensión en la tienda de Chrome, ni versión para Firefox.
- Que la extensión capture el tráfico de red de la página, o que haga algo sin un clic.
- El rol `deidad` y el servicio conectado: siguen en su diseño, fuera de la 2.0.
- Usuarios propios dentro de Fisherboy, ni paso de compilación para la interfaz.

## Lo que sería un fracaso aunque funcione

- Que alguien vea un trabajo, un programado, una receta o una sesión de otro dueño.
- Que un secreto por trabajo termine en la base, en una respuesta o en un log.
- Que el historial llene el disco: tiene que tener tope y limpiarse solo.
- Que un programado avise «cambió» todas las veces porque la página trae la hora o un
  anuncio distinto, y la gente deje de mirar los avisos.
- Que la extensión pueda mandar páginas o cookies sin que la persona lo pida en ese
  momento, o a un servidor que no sea el Fisherboy con el que se vinculó.
- Que se rompa una ruta de la API, el MCP o una receta existente.

## Restricciones

Las del diseño anterior, sin cambios: repo público (sin datos personales ni nombres de otros
proyectos), TDD con `pytest` en verde, `ruff` limpio, cobertura ≥ 65 %, cada entrega sube la
versión y agrega su sección al `CHANGELOG.md`, todo texto por `app/ui/i18n.js` en los 7
idiomas, reglas de la suite (sin emojis ni brillos, iconos de línea, claro/oscuro), y **toda
tabla con filtro, orden y paginación** (la tabla común de la 1.17, `montarTabla`).

Del despliegue: el volumen de datos (`DATA_DIR`, por defecto `/data`) está montado **sólo en
el servicio de la API**. El worker no lo tiene y no lo va a tener: habla con la API por Redis.

## Caminos considerados

**Cómo se entrega**

- *Una sola rama grande hasta la 2.0.* Un PR imposible de revisar y meses sin publicar nada.
- *Primero la extensión, que es lo más vistoso.* Necesita dónde dejar lo que manda (el
  historial) y con qué identificarse (el dueño estable): quedaría armada sobre nada.
- **Por etapas sobre una base común (elegido).** Cada etapa es un PR que se publica y se
  puede usar. La base (dónde se guarda y de quién es cada cosa) va primero porque la
  necesitan las cinco. La última etapa es la que se llama 2.0.0.

**Dónde se guarda**

- *Todo en Redis, con vencimiento más largo.* No pide volumen, pero Redis acá es memoria
  temporal: un reinicio se llevaría el historial y los programados.
- *Montar el volumen también en el worker y que escriba él.* Dos servicios escribiendo el
  mismo archivo, y cambia el despliegue que se acaba de documentar para la 1.16.
- **Un archivo SQLite en `DATA_DIR`, que sólo toca la API (elegido).** El worker avisa por
  Redis qué terminó; la API lo pasa al archivo. Es el mismo reparto que ya usa el modelo de
  IA. Sin volumen montado, las pantallas lo avisan y no guardan.

**Quién dispara los programados**

- *Un servicio nuevo.* Otro contenedor que desplegar y mantener.
- *El worker.* No tiene el archivo donde están los programados.
- **Un hilo dentro de la API (elegido)**, con un candado en Redis para que, si hay más de
  una réplica de la API, dispare una sola.

## Diseño

### 0. Base común

**Rutas en `app/api/`.** Antes de sumar nada se parte `main.py` como estaba previsto
(sección 1 del diseño anterior): mismas rutas y respuestas, repartidas en routers por área.
Todo lo nuevo nace en su router, no en `main.py`.

**Dueño estable.** Como lo define el diseño anterior: con Lockatus, la persona (`sub`); en
modo local, el rol; con `API_TOKEN`, el rol del token. Se resuelve en un solo lugar,
`dueno_de(request) -> str | None`. En modo abierto sin login (`HUMAN_OPEN`) no hay dueño: ahí
nada se guarda. Con `FISHERBOY_OPEN_GOD` (sólo desarrollo) el dueño es `dios`.

En modo local eso significa que quienes comparten la contraseña de un rol comparten el
historial, los programados, las recetas **y las sesiones guardadas** de ese rol. Se dice en
la documentación de despliegue: quien quiera separar personas usa Lockatus. *(Decisión 1: reemplaza lo
del diseño anterior, donde las sesiones guardadas en modo local seguían siendo del login.)*

Para que valga lo mismo en todos lados, el trabajo en vuelo también pasa a ser del dueño
estable: el sobre lleva `dueno` además de `owner_jti`, y `GET /api/jobs/{id}` compara por
dueño. Así quien vuelve a entrar sigue viendo su trabajo, y lo que muestra Redis y lo que
muestra el historial coinciden. `dios` sigue pudiendo pedir cualquier trabajo por su id,
como hoy.

Lo que entra por MCP es del rol de `MCP_ROLE`, igual que lo que entra con `API_TOKEN` es del
rol de `API_TOKEN_ROLE`.

**Sesiones guardadas, en el almacén.** Hoy viven sólo en Redis, 7 días, y a propósito nunca
tocan el disco. Un programado o un rastreo que se repite necesita que la sesión sobreviva a
un reinicio, así que pasan al almacén **cifradas** con `SECRET_KEY` (igual que la clave del
modelo de IA), con vencimiento (`BROWSER_SESSION_TTL_S`, que pasa de 7 a 30 días y se renueva
cada vez que la sesión se usa bien). El almacén es el original; Redis lleva la copia que usa
el worker: la API la repone al encolar y recoge la actualizada al terminar. Sin `SECRET_KEY`
o sin volumen, las sesiones siguen como hoy, sólo en Redis, y la pantalla lo avisa.
*(Decisión 2.)*

Las sesiones que ya existen (del login) no se migran: vencen solas en 7 días.

**Almacén.** `app/almacen.py`: un archivo `fisherboy.db` (SQLite, modo WAL) en `DATA_DIR`.
Un módulo, funciones chicas, migraciones numeradas que corren al arrancar. Lo usa sólo la
API. `almacen.disponible()` dice si hay dónde escribir; `GET /api/me` lo informa
(`"almacen": true|false`) para que la interfaz avise.

**Permisos.** Capacidades nuevas en `ROLE_CAPS`:

| Capacidad | humano | angel | dios |
|---|---|---|---|
| `historial` | sí | sí | sí |
| `lotes` (tope de direcciones) | 20 | 100 | 500 |
| `programar` (tope de programados) | no | 10 | 50 |
| `extension` | sí | sí | sí |

### 1. Historial

**Qué se guarda.** Cuando un trabajo termina (bien o con error), una fila: id, dueño, rol,
dirección, cuándo se pidió y cuándo terminó, estado, tier usado, modo de privacidad, formato,
de dónde vino (`pantalla`, `api`, `mcp`, `lote`, `programado`, `agente`, `extension`), el pedido **sin
secretos**, los nombres de los secretos que llevaba (para pedirlos al relanzar), y el
resultado público (lo mismo que devuelve hoy `GET /api/jobs/{id}`) comprimido.

Los secretos se quitan con la misma lista que ya protege las respuestas
(`_SENSITIVE_META`), con una salvedad: las **acciones de navegador** se guardan pasadas por
el redactor que ya existe (`fetchers/actions.py::redact`), para que «volver a lanzar» no
pierda los clics y las esperas; lo que el redactor tapa se pide de nuevo. `login` no se
guarda nunca. El resultado es el que ya pasó por la anonimización: el historial nunca tiene
más que lo que la persona recibió.

Las capturas y los PDF que dejan las acciones (hoy en Redis, 24 horas) se copian a una
carpeta del almacén y cuentan para el tope de tamaño.

**Cómo llega.** El worker, al guardar un sobre terminado, empuja su id a una lista de Redis
(`fisherboy:terminados`). Un hilo de la API la vacía y escribe en el almacén. Si la API está
caída, la lista espera; el sobre sigue en Redis 24 horas, que es la ventana para recuperarlo.
Los trabajos sin dueño no se guardan.

**Topes.** `HISTORIAL_DIAS` (30) y `HISTORIAL_MAX` por dueño (2000): lo más viejo se borra
solo, una vez por hora. Un resultado de más de `HISTORIAL_MAX_MB` (20) guarda la fila sin el
contenido, y la pantalla lo dice. La pantalla muestra cuánto ocupa.

**Rutas.**
- `GET /api/historial` — filas del dueño, sin el contenido.
- `GET /api/historial/{id}` — el resultado, con la misma forma que `GET /api/jobs/{id}`.
- `DELETE /api/historial/{id}` y `DELETE /api/historial` (todo lo del dueño).
- `GET /api/jobs/{id}` no cambia; si el sobre ya venció en Redis, busca en el historial.

Lo de otro dueño devuelve 404, como hoy. `dios` no ve el historial de otros: hoy puede pedir
cualquier trabajo por id durante 24 horas, pero una lista de lo que hizo cada uno es otra
cosa.

**Pantalla «Historial»** (grupo «Scrapear», debajo de las cuatro vistas). Tabla: cuándo,
dirección, tipo (una página, rastreo, redes, lote, programado, extensión), estado, tamaño.
Acciones por fila: ver (abre el resultado con el mismo visor de hoy), bajar, **volver a
lanzar** (abre la vista que corresponde con las opciones cargadas; si llevaba secretos, un
aviso dice cuáles hay que cargar de nuevo) y borrar. Arriba, «Borrar todo».

### 2. Lotes

Un lote es un grupo de trabajos comunes: el worker no cambia.

**Pantalla «Lote»** (grupo «Scrapear»). Un cuadro para pegar direcciones, una por línea, o
subir un `.txt` o `.csv` (primera columna). Se limpian espacios, se descartan repetidas y
líneas vacías, y antes de lanzar se muestra cuántas quedaron y cuáles se descartaron por
inválidas. Las opciones son las de «Una página» (privacidad, salida, avanzadas); no hay
rastreo ni redes dentro de un lote.

Corriendo: «37 de 120», y una tabla (dirección, estado, tier, tamaño, ver) que se va
llenando. Al terminar, **bajar todo**: un ZIP con un archivo por dirección y un índice; si la
salida es JSON con registros, también un CSV único con todos los registros y una columna con
la dirección de origen.

**Rutas.**
- `POST /api/lotes` — `{urls: [...], …opciones de un trabajo}` → `{lote_id, total,
  descartadas}`. Al admitir valida lo mismo que un trabajo (forma de la dirección, rol,
  privacidad, capacidades). Una inválida no frena el resto: vuelve en `descartadas` con su
  motivo. El chequeo de red interna (SSRF) sigue donde está hoy, en el worker: esa dirección
  aparece en la tabla como trabajo fallido, con el motivo.
- `GET /api/lotes` y `GET /api/lotes/{id}` — estado y filas.
- `GET /api/lotes/{id}/descarga?formato=zip|csv`.
- `DELETE /api/lotes/{id}` — cancela lo que no empezó y borra.

El tope por rol es la capacidad `lotes`. El límite de trabajos por minuto que ya existe no se
aplica dirección por dirección (un lote lo agotaría): se cuenta un lote como un pedido, y hay
un tope aparte de lotes por hora. Los trabajos de un lote entran a la cola de a tandas, así
un lote grande no deja esperando a quien pide una sola página.

Los secretos por trabajo de un lote viven sólo en Redis, en cada sobre, como hoy.

### 3. Programados

**Qué es.** Un trabajo guardado (sin secretos) más: nombre, cada cuánto, si avisa, adónde, y
si está activo.

- **Cada cuánto**: cada N horas, todos los días a una hora, o un día de la semana a una
  hora. Mínimo una hora entre corridas (`PROGRAMADO_MIN_MINUTOS`, 60). La hora es la de la
  zona `TZ` del servidor, y la pantalla lo aclara.
- **Qué puede llevar**: lo de «Una página», «Rastrear» y «Redes», una sesión guardada por
  nombre, el proxy del servidor, y acciones de navegador que no lleven nada que el redactor
  tape. Si el pedido trae un secreto por trabajo, se rechaza diciendo cuál y qué usar en su
  lugar.
- **Avisar**: «cuando cambia» (por defecto), «siempre» o «nunca». Adónde: un webhook
  (validado con las reglas de `callback_url` que ya existen) y, siempre, la marca en el menú.

**Cómo corre.** El hilo de la API mira cada 30 segundos qué programados vencieron, toma el
candado y encola un trabajo común con `programado_id`. Si el anterior de ese programado no
terminó, no encola otro. Tres fallas seguidas lo pausan y lo marcan en la pantalla.

**Cómo se sabe si cambió.** El worker calcula la huella del resultado **antes** de
anonimizar (los marcadores de la anonimización pueden no ser iguales de una corrida a otra, y
todo parecería cambiado). La huella son resúmenes HMAC con `SECRET_KEY`, nunca el contenido:
viaja en el sobre y es lo único que se compara.

- Con registros (salida JSON, redes, captura de API): por registro, usando como clave el
  enlace o, si no hay, el título, y un resumen por campo. Se sabe cuáles son **nuevos**,
  cuáles **se fueron** y cuáles **cambiaron** (y en qué campo, no el valor).
- Sin registros: el Markdown ya limpio, línea por línea, ignorando espacios. Se sabe cuántas
  líneas se agregaron y cuántas se quitaron.

La primera corrida no avisa: es la referencia. El aviso lleva el resumen («3 nuevos, 1
cambió de precio») y el enlace a la corrida. Para la página que cambia siempre por una fecha
o un contador, cada programado tiene «ignorar las líneas que contengan…» (una lista de
textos). Es lo mínimo para que el aviso sirva.

**Rutas.** `GET` y `POST /api/programados`; `GET`, `PUT` y `DELETE /api/programados/{id}`;
`POST /api/programados/{id}/correr` (ahora); `GET /api/programados/{id}/corridas`.

**Pantalla «Programados»** (grupo «Scrapear»). Tabla: nombre, dirección, cada cuánto, última
corrida, último cambio, estado (activo, pausado, con fallas). Acciones: nuevo, editar, correr
ahora, pausar, borrar, ver corridas (el historial filtrado, con una columna «cambió»). Desde
cualquier fila del historial: «Programar este trabajo». El ítem del menú lleva un número con
los cambios sin ver.

### 4. Agente

Las tres pantallas del diseño anterior, en un grupo «Agente» del menú: «En vivo»,
«Recetas» y «Sesiones». Usan el almacén y el dueño de la base común. El único agregado: una
sesión de agente terminada deja su fila en el historial (tipo «agente»), con el resumen y los
archivos, sin la traza.

### 5. Extensión de Chrome

**Para qué sirve.** Para la página que cuesta: la que pide iniciar sesión, la que bloquea a
un servidor, la que se arma con JavaScript. La persona ya la tiene abierta y cargada; la
extensión se la manda a Fisherboy así como está.

**Qué hace**, siempre con un clic de la persona en esa pestaña:

1. **Pescar esta página.** Toma el HTML ya cargado de la pestaña, la dirección y el título,
   y lo manda. Fisherboy hace lo de siempre menos ir a buscarla: la pasa a Markdown o JSON,
   aplica la privacidad del rol, junta los archivos enlazados y la deja en el historial. Si
   hay texto seleccionado, ofrece mandar sólo eso.
2. **Prestar la sesión de este sitio.** Lee las cookies de **ese** dominio y las guarda en
   Fisherboy como una sesión guardada, con el nombre que la persona le ponga. Desde ahí la
   usan un rastreo, un programado o el agente. Antes de mandar muestra el dominio y cuántas
   cookies son, y dice hasta cuándo queda guardada.
3. **Abrir en Fisherboy.** Abre «Una página» con la dirección de la pestaña cargada.

```
+------------------------------------------+
|  Fisherboy                    conectado  |
|  ejemplo.com/catalogo/zapatillas         |
|                                          |
|  [ Pescar esta página ]                  |
|    Privacidad [directo v]  Salida [md v] |
|    ( ) toda la página  ( ) lo marcado    |
|                                          |
|  [ Prestar la sesión de ejemplo.com ]    |
|  [ Abrir en Fisherboy ]                  |
|                                          |
|  Último: hace 2 min · ver resultado      |
+------------------------------------------+
```

**Cómo se instala.** En el menú de usuario, «Extensión de Chrome»: una pantalla con el botón
para bajar el zip y los tres pasos (descomprimir, abrir `chrome://extensions`, activar el
modo de desarrollador y «Cargar descomprimida»). Chrome no deja instalar de otra forma algo
que no viene de su tienda, y no la actualiza solo: la extensión compara su versión con la del
servidor y avisa cuando hay una nueva.

El zip lo arma Fisherboy en el momento (`GET /api/extension.zip`) desde `app/extension/`, con
su propia dirección ya escrita adentro, para no tener que tipearla.

**Cómo se vincula.** La extensión no usa la contraseña ni el `API_TOKEN`. Al abrirla por
primera vez muestra «Vincular»: abre Fisherboy en una pestaña, la persona (ya con su sesión)
confirma, y Fisherboy le entrega a la extensión un **token propio**: firmado, atado a ese
dueño y a ese rol, con nombre («Chrome de la notebook») y fecha. Vence a los 90 días
(`EXTENSION_TOKEN_DIAS`) y se renueva vinculando de nuevo. En la misma pantalla de la
extensión se listan los vinculados y se pueden **revocar** de a uno; `dios` puede revocar los
de cualquiera. El token sirve sólo para las rutas de la extensión.

El rol del token es el del momento de vincular. Con Lockatus, si esa persona vuelve a entrar
con un rol más bajo, sus vínculos se revocan solos.

«Prestar la sesión» pide la capacidad `capture`, la misma que hoy pide guardar una sesión:
`humano` no ve ese botón (tampoco podría usarla).

**Rutas.**
- `POST /api/extension/vincular` (con sesión) → token. `GET` y `DELETE
  /api/extension/vinculos[/{id}]`.
- `POST /api/extension/pagina` — `{url, titulo, html, seleccion?, privacy_mode,
  output_format}` → `{job_id}`. Tope de tamaño (`EXTENSION_MAX_MB`, 8). Encola un trabajo
  común que lleva el HTML en lugar de ir a buscarlo; el resto del recorrido es el mismo,
  privacidad incluida.
- `POST /api/extension/sesion` — `{dominio, nombre, cookies}` → guarda una sesión como las
  que crea el login en pantalla.
- `GET /api/extension/estado` — versión del servidor y si el token sigue vigente.

**Permisos que pide** (Manifest V3, sin código remoto): `activeTab` y `scripting` (leer la
pestaña sólo cuando se hace clic), `storage` (guardar el token), `cookies` con permiso de
sitio **pedido en el momento** y sólo para el dominio de la pestaña, y acceso a la dirección
del Fisherboy vinculado. No pide «todos los sitios» al instalarse. No corre en segundo plano
mirando pestañas.

**Lo que hay que saber.** El HTML que manda es lo que ve la persona: puede traer sus datos
(su nombre, su carrito). Por eso la privacidad se elige en el popup y vale la matriz del rol,
igual que en la pantalla. Prestar una sesión es darle a Fisherboy la llave de esa cuenta
mientras dure: la pantalla «Sesiones» muestra cuáles hay y deja borrarlas.

### Menú al terminar

```
SCRAPEAR                 AGENTE              SISTEMA
  Una página               En vivo             Modelo de IA
  Rastrear un sitio        Recetas             Navegador en la nube
  Redes sociales           Sesiones            Novedades
  Video y audio
  Lote
  Programados  (2)
  Historial
```

«Extensión de Chrome» va en el menú de usuario (los tres puntos), junto a «Acerca de».

### Pruebas

- Base: el almacén migra de cero y desde la versión anterior; sin volumen no rompe nada;
  `dueno_de` en cada modo.
- Historial: lo de otro dueño es 404; ningún secreto llega a la base (se prueba con cada
  clave de `_SENSITIVE_META`); los topes borran lo viejo; la API caída no pierde trabajos
  terminados dentro de la ventana.
- Lotes: tope por rol; una dirección inválida no frena el resto; la descarga con cero, uno y
  muchos resultados; un lote grande no bloquea un trabajo suelto.
- Programados: el reloj se inyecta (nada de esperar de verdad); dos réplicas no disparan dos
  veces; no se encola si el anterior no terminó; la primera corrida no avisa; registros
  nuevos, quitados y cambiados; las líneas ignoradas; tres fallas pausan; un secreto en el
  pedido se rechaza.
- Extensión: el token sólo abre sus rutas; uno revocado o vencido deja de servir en el momento;
  HTML de más del tope se rechaza; la página mandada pasa por la privacidad del rol; el zip
  trae la dirección del servidor y ningún secreto. La extensión misma se prueba cargándola
  en Chromium con Playwright contra la maqueta de portal: pescar una página con sesión
  iniciada y prestar la sesión.
- Pantallas: cada tabla con filtro, orden y paginación; cada vista por su ruta y por rol,
  como las de la 1.17.

## Decisiones tomadas

1. **En modo local, el dueño es el rol.** Quienes comparten la contraseña de un rol comparten
   historial, programados, recetas y sesiones guardadas. Se descartó dejar las sesiones atadas
   al login: todo se perdería de vista al volver a entrar, y programados y extensión con
   sesión sólo funcionarían con Lockatus.
2. **Las sesiones guardadas van al disco, cifradas.** Se descartó dejarlas sólo en Redis: un
   reinicio las borraría y rompería los programados que las usan.

## Orden de entrega

| Etapa | Qué | Versión |
|---|---|---|
| 0 | Menú lateral y panel de avanzadas (ya hecho, falta publicarlo) | 1.17.0 |
| 1a | Partir `main.py` en `app/api/` (sin cambios de comportamiento) | 1.17.1 |
| 1b | Dueño estable: trabajos, sesiones guardadas y ventanas en vivo | 1.18.0 |
| 1c | Almacén en disco y sesiones guardadas cifradas | 1.19.0 |
| 2 | Historial | 1.20.0 |
| 3 | Lotes | 1.21.0 |
| 4 | Programados y aviso de cambios | 1.22.0 |
| 5 | Agente: sesiones guardadas, recetas y «En vivo» | 1.23.0 |
| 6 | Extensión de Chrome | **2.0.0** |

La base (etapa 1) se entrega en tres partes para que cada una se pueda revisar sola: la
primera no cambia nada para quien usa Fisherboy, la segunda cambia de quién son las cosas y
la tercera agrega el disco.

Cada etapa es una rama `feat/`, un PR y una imagen publicada. La extensión cierra porque usa
todo lo anterior: el dueño, el historial donde deja lo que pesca y las sesiones guardadas.

## Queda a criterio del constructor

- Esquema exacto de las tablas y reparto de archivos del almacén y de los routers.
- Valores por defecto de los topes, dentro del orden de magnitud que se dice acá.
- Nombres finales de las secciones e iconos, siguiendo el sistema de diseño de la suite.
- Cómo se reparte en tandas un lote, y cada cuánto limpia el historial.
- El diseño fino del popup de la extensión, respetando lo que hace y lo que pide.
