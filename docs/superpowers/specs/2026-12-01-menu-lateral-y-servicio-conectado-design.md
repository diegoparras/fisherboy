# Menú lateral, pantallas del agente, orden interno y servicio conectado — diseño

Fecha: 2026-12-01 · Estado: a aprobar

## Para qué

Fisherboy creció función por función y hoy su interfaz es una sola página larga
(`app/ui/index.html`, 2.881 líneas) y su entrada es un solo archivo (`app/main.py`,
1.681 líneas). Tres cosas se quieren resolver:

1. **Que la interfaz se parezca al resto de la suite**: menú lateral con secciones,
   como las otras apps que comparten `escriba-ui.css`.
2. **Que el código se pueda seguir tocando sin miedo**: `main.py` partido por áreas.
3. **Que el agente se pueda usar desde la pantalla.** Hoy la sesión de agente
   (receta, IA y persona en el mismo navegador) sólo existe por API.
4. **Que Fisherboy pueda alojar las pantallas de un servicio externo** que el
   operador conecte por configuración, y mostrarlas dentro de su propio menú.

## Metas

- Menú lateral con secciones agrupadas; cada función de hoy sigue estando, en su
  propia vista.
- `main.py` partido en routers por área, sin cambiar ninguna ruta ni respuesta.
- Tres pantallas nuevas para el agente: correr una sesión y verla en vivo, una
  biblioteca de recetas, y las sesiones guardadas.
- Un rol nuevo, `deidad`, por encima de `dios`, que sólo se obtiene por Lockatus.
- Un «servicio conectado»: una URL y un token. Con el servicio configurado, sesión
  federada y rol `deidad`, el menú muestra el grupo que el servicio declara y sus
  pantallas se ven dentro de Fisherboy.

## Lo que no se hace

- Usuarios propios dentro de Fisherboy: la identidad, cuando hay, viene de Lockatus.
- Guardar secretos de una receta. La biblioteca guarda los nombres de los
  secretos que la receta pide, nunca sus valores.
- Más de un servicio conectado. Configurarlo desde un panel (va por entorno).
- Paso de compilación para la interfaz: sigue siendo HTML, CSS y JS sin build.
- WebSockets a través del servicio conectado.

## Lo que sería un fracaso aunque funcione

- Que el repo diga qué hace el servicio conectado. Fisherboy sólo sabe que hay
  «un servicio»: el nombre y las secciones llegan en tiempo de ejecución. Nada de
  eso va en el código, los tests, los commits, el CHANGELOG ni la documentación.
- Que cambie o se rompa alguna ruta de la API, el MCP o una receta existente.
- Que una función de hoy quede inalcanzable desde el menú nuevo.
- Que el rol `deidad` se pueda obtener sin Lockatus.

## Restricciones

- Repo público: sin datos personales ni nombres de otros proyectos.
- TDD, `pytest` en verde, `ruff` limpio, cobertura ≥ 65 %. Los 483 tests de hoy
  son la red de seguridad del reordenamiento y no se reescriben para acomodarlo.
- Cada entrega sube la versión en `app/__init__.py` y agrega su sección al
  `CHANGELOG.md` (sin esa sección la imagen no se publica).
- Interfaz en los idiomas que ya soporta `app/ui/i18n.js`; todo texto nuevo pasa
  por ahí.
- Reglas de la suite: sin emojis ni brillos, iconos SVG de línea, claro/oscuro por
  `data-theme`, fuentes vendorizadas.
- Toda tabla o listado lleva filtro, orden por columna y paginación: «Filas por
  página» con 10, 25, 50, Todas y Personalizado (1 a 1000), el rango visible
  («26–50 de 690») y botones de página. Por defecto 25; la elección se recuerda
  por tabla en el navegador y se vuelve a la página 1 al filtrar u ordenar.

## Caminos considerados

Para mostrar las pantallas del servicio dentro de Fisherboy:

| Camino | A favor | En contra |
|---|---|---|
| **Marco apuntando a la dirección pública del servicio** | Fisherboy casi no cambia | El servicio tiene que estar expuesto a internet; las cookies dentro de un marco de otro origen son frágiles; el login de Lockatus prohíbe mostrarse en marcos |
| **Enlaces que llevan al servicio** | Lo más simple | Son dos lugares; no es «dentro de Fisherboy» |
| **Pasarela: Fisherboy reenvía `/servicio/*` al servicio y lo muestra en un marco del mismo origen** (elegido) | El servicio puede quedar en la red interna; las cookies son de primera parte; el login va a pantalla completa y vuelve | Fisherboy reenvía tráfico y hay que cuidar qué cabeceras y cookies pasan |

Que las pantallas se vean dentro de Fisherboy lo pidió el dueño del producto. El
mecanismo (pasarela) es decisión de diseño.

## Diseño

### 1. Partir `main.py` (sin cambio de comportamiento)

`create_app` queda en `app/main.py` y sólo arma la app. Las rutas pasan a routers
de FastAPI en `app/api/`, uno por área: sesión y login, trabajos, agente, login en
pantalla, descargas y medios, redes, Cloudflare, novedades. Las mismas rutas,
métodos, códigos y cuerpos. No se tocan `pipeline.py` ni `net/`.

Se entrega solo, antes que lo demás, como versión de parche.

### 2. Menú lateral

Estructura igual a la de las otras apps de la suite: barra superior (botón de
menú, logo, miga de pan, menú de apps, menú de usuario), `aside.sidenav` con las
secciones y `main` con la vista. En pantallas angostas el menú se pliega.

Secciones propuestas (el constructor ajusta nombres al contenido real de hoy):

- **Scrapear**: Una página · Rastrear un sitio · Redes sociales · Video y audio
- **Agente**: En vivo · Recetas · Sesiones guardadas (pantallas nuevas, punto 3)
- **Sistema**: Ajustes · Novedades

Hoy el scraper es un único formulario con interruptores (rastrear, redes,
paginado), y video y audio aparece como ventana al detectar la dirección. Cada
vista de «Scrapear» es ese mismo formulario con lo propio de la sección a la
vista y lo demás plegado: se reordena, no se reescribe el envío del trabajo.

El armazón sale del CSS canónico vigente de la suite (`branding/escriba-ui.css`
del repo de identidad): la copia de este repo está atrasada y no trae el menú
lateral, así que primero se actualiza. La barra superior es la que define ese
CSS. No se agrega menú de apps: queda el enlace a Escriba que ya existe
(`ESCRIBA_WEB_URL`).

La regla de filtro, orden y paginación alcanza también a los listados que ya
existen (registros, archivos, enlaces del paginado): se hace un componente de
tabla común y se aplica al mudarlos. Una grilla de edición no es un listado; ahí
decide el constructor.

Navegación por `location.hash` (`#/una-pagina`), para que el botón Atrás y los
enlaces directos funcionen. El rol sigue decidiendo qué se ve: lo que hoy está
oculto para `humano` o `angel` sigue oculto.

`index.html` se parte en archivos estáticos servidos por `app/ui/router.py`
(estilos, un módulo JS por vista, el armazón). Cómo se reparten es decisión del
constructor; la condición es que no haya paso de build.

### 3. Pantallas del agente

Las ve quien tiene la capacidad `capture` (hoy `angel` y `dios`), igual que la
API. Si `AGENT_ALLOWED_DOMAINS` está vacío, la sección explica que el agente está
apagado y cómo se enciende.

**Dueño estable.** Hoy las sesiones guardadas son del login que las creó (`jti`):
al volver a entrar, se pierden de vista. Para que una biblioteca tenga sentido:

- En modo federado, la sesión de Fisherboy guarda el `sub` y el nombre que manda
  Lockatus; el dueño pasa a ser esa persona. El nombre se muestra en la barra.
- En modo local no hay personas, sólo contraseñas por rol. Las sesiones guardadas
  siguen siendo del login, como hoy (son cookies vivas). Las recetas, que no
  llevan secretos, son del rol.
- El `API_TOKEN` sigue siendo dueño por rol, como hoy.

**En vivo.** Un formulario para arrancar y, debajo, la sesión corriendo.

- Para arrancar: dirección, dominios, receta (elegida de la biblioteca o pegada),
  variables, secretos (campos de clave; no se guardan en ningún lado), sesión
  guardada a usar, IA con su objetivo, «mantener» y «traza».
- Corriendo: la pantalla del navegador (con `esperar_ms`, como ya hace la API), el
  registro de pasos y el estado. Botones: tomar el control, devolverlo, y cerrar.
  En modo humano, el mouse y el teclado se mandan al navegador, reutilizando lo
  que ya hace el login en pantalla.
- Cuando la sesión queda en `esperando_ok`, un aviso muestra qué está por hacerse
  y pide «Dar el OK» o «Negarlo».
- Al terminar: el resumen, los archivos bajados, las respuestas capturadas, la
  traza si hubo falla, y la receta sugerida con un botón «Guardar en Recetas».
- Ruta nueva `GET /api/agent`: las sesiones abiertas del dueño, para poder
  retomar una después de recargar la página.

**Recetas.** Biblioteca del dueño.

- Tabla (nombre, sitio, cantidad de pasos, última modificación) con filtro, orden
  y paginación. Acciones: nueva, editar, duplicar, borrar, exportar e importar
  JSON, y «Correr» (abre «En vivo» con la receta cargada).
- El editor es el de JSON que ya tiene la interfaz. Al guardar se valida con el
  mismo validador que usa `start`, y el error se muestra en el paso que falla.
- Rutas nuevas: `GET` y `POST /api/recetas`; `GET`, `PUT` y `DELETE
  /api/recetas/{id}`.
- Se guardan en un archivo SQLite dentro de un volumen (`DATA_DIR`), no en Redis:
  Redis acá es memoria temporal y una biblioteca no puede perderse al reiniciar.
  Sin volumen montado, la pantalla lo avisa.

**Sesiones guardadas.**

- Tabla (nombre, sitio, cuándo se guardó, cuándo vence) con filtro, orden y
  paginación. Acciones: nueva (abre el login en pantalla, que ya existe y se muda
  acá) y borrar.
- Rutas nuevas: `GET /api/sesiones` (nombres y datos, nunca el estado guardado) y
  `DELETE /api/sesiones/{nombre}`. Para listar hace falta guardar junto a cada
  sesión su sitio y su fecha.

### 4. Rol `deidad`

- Cuarto rol, por encima de `dios` (`_RANK`: humano 0, angel 1, dios 2, deidad 3).
- Mismas capacidades que `dios`, más la de ver el servicio conectado.
- Sólo se obtiene por Lockatus: el rol llega en el token y ya se respeta si existe
  en `ROLE_CAPS`. No hay contraseña local para `deidad`, y `API_TOKEN_ROLE` y
  `MCP_ROLE` lo rechazan (si se configuran así, caen a su valor por defecto y se
  avisa en el log).
- `deidad` existe sólo en la sesión y en `GET /api/me`. Puertas adentro vale como
  `dios`: en los trabajos, en el `Rol` de `app/models.py`, en la matriz de
  privacidad, en el Sobre y en los callbacks viaja `dios`. Así ninguna respuesta de
  la API cambia y una matriz de privacidad propia sin `deidad` sigue funcionando.
  Los chequeos `role != "dios"` pasan a comparar por rango.
- En Lockatus hay que sumar `deidad` como rol más alto de la app `fisherboy`. Hoy
  Lockatus vuelve a escribir la lista de roles de esa app en cada arranque, así
  que el cambio va en su código de arranque y no sólo en el panel. Es un cambio en
  otro repo y se coordina aparte.

### 5. Servicio conectado

**Configuración** (sólo por entorno): `SERVICIO_URL` y `SERVICIO_TOKEN`. La URL se
valida al arrancar por su forma, sin resolver DNS (un servicio de Docker puede no
responder todavía): `http` o `https`; sin usuario ni clave; no puede apuntar a
metadata de la nube ni a link-local; fuera de la red interna tiene que ser `https`
(el token viaja en cada pedido). «Red interna» es un nombre sin puntos,
`localhost` o una IP privada escrita como tal. Si falta alguno de los dos valores,
la función no existe. Si la URL no valida, la función queda apagada con un aviso
claro en el log y Fisherboy arranca igual: un error acá no puede tumbar el scraper.

**Cuándo está activo.** Las cuatro a la vez: servicio configurado,
`APP_MODE=standalone` (en `sidekick` no hay interfaz), `AUTH_MODE=federado` y rol
`deidad`. Si falta una, el menú no muestra nada y `/servicio/*` responde 404 (no
403: no se revela que existe).

**Manifiesto.** Fisherboy pide `GET {SERVICIO_URL}/manifest` con la cabecera
`X-Servicio-Token: {SERVICIO_TOKEN}` (la misma que usa la pasarela) y espera:

```json
{"nombre": "…", "version": "…",
 "secciones": [{"id": "…", "titulo": "…", "ruta": "/…", "aviso": 0}]}
```

Se guarda 60 segundos. Si falla o no valida, el grupo no aparece y se registra el
motivo (sin el token). `GET /api/me` suma `servicio: {nombre, secciones}` sólo
cuando está activo. El nombre y los títulos se escapan al mostrarlos. `aviso` es
un contador que se muestra como globo en el ítem; mientras la pestaña está a la
vista, el menú vuelve a pedir `/api/me` una vez por minuto para refrescarlo.

**Pasarela.** `/servicio/{ruta}` (cualquier método) reenvía a `{SERVICIO_URL}/{ruta}`:

- Hacia el servicio pasan: método, query, cuerpo (con tope de tamaño), y sólo las
  cabeceras `accept`, `accept-language`, `content-type`, `range`, `if-none-match`.
  De las cookies, sólo las que empiezan con `svc_`; la de Fisherboy nunca.
- Se agregan `X-Servicio-Token`, `X-Forwarded-Host`, `X-Forwarded-Proto` y
  `X-Forwarded-Prefix: /servicio`.
- Hacia el navegador vuelven: estado, cuerpo en streaming, y las cabeceras
  `content-type`, `content-length`, `content-range`, `accept-ranges`,
  `content-disposition`, `cache-control`, `etag`, `last-modified`, `location` y
  `set-cookie`. La lista es cerrada. De `set-cookie` sólo pasan cookies `svc_`,
  forzadas a `Path=/servicio`, `HttpOnly`, `SameSite=Lax` y `Secure` según
  `COOKIE_SECURE`.
- El origen público de Fisherboy se toma de `LOCKATUS_REDIRECT_URI` (siempre está
  en modo federado), nunca de la cabecera `Host`. De ahí salen
  `X-Forwarded-Host` y `X-Forwarded-Proto`.
- La pasarela no sigue redirecciones ni reescribe cuerpos: es el servicio el que
  respeta `X-Forwarded-Prefix` al armar sus enlaces. Un `location` relativo se
  reescribe bajo `/servicio`; uno absoluto sólo pasa si apunta a `LOCKATUS_ISSUER`
  (el login) o al origen público de Fisherboy.
- Tiempo máximo por pedido y tope de respuesta configurables. Sin WebSockets.

**Vista.** Una sección del servicio es un marco del mismo origen:
`<iframe src="/servicio{ruta}?embed=1">`. Antes de cargarlo, el armazón pide
`GET /servicio/api/sesion`; si responde 401, navega a pantalla completa a
`/servicio/auth/login?volver=<hash actual>`. Tras su login, el servicio redirige
con una URL absoluta al origen público de Fisherboy más ese hash (por ejemplo
`https://…/#/servicio/inicio`), que la pasarela deja pasar por ser el propio
origen. `volver` sólo admite un hash que empiece con `#/`.

**Confianza.** Las pantallas del servicio corren en el origen de Fisherboy: pueden
llamar a su API con la sesión del operador. Por eso el servicio conectado es código
de plena confianza, se configura sólo por entorno y sólo lo ve `deidad`. Se
documenta en `SECURITY.md`: conectar únicamente servicios que el operador controla.

### Pruebas

- Reordenamiento: la suite actual, sin cambios, en verde.
- Menú: tests de que el HTML servido contiene el armazón, de `/api/me` por rol, y
  una pasada con Playwright sobre las vistas principales.
- Agente: las rutas nuevas con su control de dueño (lo de otro devuelve 404);
  una receta inválida no se guarda; ningún valor de secreto llega a la base ni a
  una respuesta; la lista de sesiones nunca devuelve el estado; y una pasada con
  Playwright que arranca una sesión contra la maqueta de portal, toma el control,
  lo devuelve y da un OK.
- Servicio conectado: un servicio de mentira en `tests/` (como la maqueta de portal
  que ya existe). Casos mínimos: inactivo sin federación; inactivo con rol `dios`;
  404 fuera de las tres condiciones; la cookie de Fisherboy no llega al servicio;
  una cookie sin prefijo `svc_` no llega al navegador; `location` absoluto ajeno
  bloqueado; manifiesto caído o inválido no rompe `/api/me`; token nunca en logs.

## Orden de entrega

1. Partir `main.py` — parche.
2. Menú lateral con lo que ya existe — versión menor.
3. Rol `deidad` y servicio conectado — versión menor.
4. Agente: dueño estable y sesiones guardadas — versión menor.
5. Agente: recetas y «En vivo» — versión menor.

## Queda a criterio del constructor

- Reparto de archivos de la interfaz y de los routers.
- Nombres finales de secciones e iconos, siguiendo el skill `escriba-design-system`.
- Valores por defecto de topes y tiempos de la pasarela.
