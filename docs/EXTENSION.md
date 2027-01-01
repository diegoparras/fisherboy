# Extensión de Chrome: pescar lo que tu navegador ya tiene abierto

Hay páginas que Fisherboy no puede traer solo: las que piden login, las que arman su contenido
con lo que hiciste antes, las que frenan a un navegador del servidor. La extensión hace tres
cosas desde el navegador de todos los días, siempre con un clic tuyo:

1. **Pescar la página.** Manda a Fisherboy la página tal como la estás viendo (o sólo lo que
   marcaste) y Fisherboy la procesa como cualquier trabajo: modo de privacidad, Markdown o
   `llms.txt`, y la fila queda en el **Historial** con origen «extensión».
2. **Prestar la sesión de un sitio.** Copia las cookies de ese sitio a una **sesión guardada**
   de Fisherboy, para que los trabajos, los programados y el agente entren como vos sin hacer
   el login de nuevo en el servidor.
3. **Leer una página mientras carga.** Abre (o recarga) esa página, la mira desde el primer
   momento y se queda con el instante en que tuvo más texto. Sirve para dos cosas:
   - **Las notas que un sitio le frenó a Fisherboy.** Aparecen arriba de todo en la extensión.
     «Abrir y leer» abre la nota en tu Chrome y el resultado vuelve al mismo trabajo.
   - **Las notas que se cortan.** «Recargar y leer mientras carga» lo hace con la pestaña que
     tenés abierta.

Además, «Abrir en Fisherboy» lleva la dirección de la pestaña a «Una página», ya cargada.

## Qué necesita el servidor

- **`DATA_DIR` con un volumen y `SECRET_KEY` fija.** El vínculo de cada navegador se guarda en
  el disco y el token se firma con una clave que sale de `SECRET_KEY`. Sin alguno de los dos,
  la pantalla lo dice y las rutas responden `503`.
- **Entrar con tu usuario.** Un vínculo es de su dueño: sin un usuario (por ejemplo, una
  sesión abierta sin clave) no se puede vincular.
- Opcional: **`PUBLIC_URL`**, la dirección con la que se llega a tu Fisherboy (por ejemplo
  `https://fisherboy.tu-dominio`). El zip trae esa dirección adentro. Si no está, se toma de
  la dirección por la que bajaste el zip (con los encabezados `X-Forwarded-Proto` y
  `X-Forwarded-Host` del proxy). Conviene ponerla si se llega por más de una dirección.

Ver las variables en [DEPLOY.md](DEPLOY.md#environment-reference).

## Instalarla

En Fisherboy, menú de tu usuario → **Extensión** → «Bajar la extensión». Es un zip armado para
tu servidor: no sirve para otro.

1. Descomprimí el zip en una carpeta que no vayas a borrar.
2. En Chrome, abrí `chrome://extensions` y activá el «Modo de desarrollador».
3. Tocá «Cargar descomprimida» y elegí la carpeta.

Chrome no la actualiza sola. Cuando el servidor tiene una versión más nueva, el popup avisa y
se baja de nuevo desde la misma pantalla (se reemplaza la carpeta y se toca «Actualizar» en
`chrome://extensions`).

## Vincularla

1. Abrí la extensión y tocá «Vincular». Se abre Fisherboy en una pestaña nueva.
2. Fisherboy muestra con qué rol vas a quedar vinculado y un nombre para este navegador
   («Chrome», «Notebook del trabajo»). Confirmás.
3. El token pasa de esa página a la extensión, y a ninguna otra: la extensión sólo lo acepta
   si viene de **su** Fisherboy y con el código que ella misma generó al tocar «Vincular».
   Si la extensión no lo recibe, el vínculo recién creado se borra.

El vínculo vale `EXTENSION_TOKEN_DIAS` días (90). Después, la extensión pide vincular de nuevo.
Cada persona puede tener hasta 20 navegadores vinculados a la vez; para sumar otro, revocá
alguno.

## Los permisos y para qué son

| Permiso | Para qué |
|---|---|
| `activeTab` + `scripting` | Leer la página en la que estás **cuando tocás «Pescar»**. No lee nada por su cuenta. |
| `storage` | Guardar el token, el código del vínculo mientras se vincula y cuándo fue lo último que mandaste. |
| Tu Fisherboy (`host_permissions`) | Hablar con tu servidor, y con ningún otro. |
| `cookies` + el sitio, a pedido | Sólo al tocar «Prestar la sesión»: Chrome te pregunta por **ese** sitio y nada más. Sin tu sí, no se lee ninguna cookie. |
| El sitio, a pedido | Al tocar «Abrir y leer» o «Recargar y leer mientras carga»: Chrome te pregunta por **ese** sitio (con y sin `www.`). Chrome recuerda el permiso; se saca en `chrome://extensions` → Detalles → Acceso a sitios. |
| `externally_connectable` | Que la página de tu Fisherboy le pueda pasar el token al vincular. |

## Qué manda y qué queda guardado

- **Al pescar** manda la dirección, el título y el HTML que tu navegador ya tiene cargado (o
  sólo lo marcado). Eso puede incluir datos tuyos que se ven en la página. Fisherboy lo procesa
  con el modo de privacidad que elijas y guarda el resultado en el **Historial**, como
  cualquier trabajo (ver `HISTORIAL_DIAS`). El HTML crudo queda en Redis sólo hasta que el
  worker lo toma. Tope: `EXTENSION_MAX_MB` (8 MB).
- **También la página como llegó del sitio.** Hay sitios que mandan la nota entera y un script la
  tapa o la recorta. Al pescar toda la página, la extensión pide la misma dirección desde la
  pestaña, con tu sesión, y la lee sin ejecutar nada. Sale de lo que Chrome tenga guardado; si no lo
  tiene, el sitio ve un pedido más. Fisherboy usa la más completa de las dos y el resultado lo
  avisa. Si el texto lo trae un script después, o el sitio no contesta ese pedido, queda lo que se
  veía. Con «lo marcado» no se hace.
- **Las notas frenadas.** Cuando un sitio le frena a Fisherboy una página suelta que pediste en la
  pantalla, queda un día en la lista de **tu** extensión (hasta 20, las más nuevas). Los lotes, los
  programados y lo que entra por la API o el MCP no van a esa lista. La extensión no abre nada por
  su cuenta: se abre una por vez y cuando tocás. El resultado queda en el mismo trabajo, con la
  privacidad y la salida que habías elegido. La pestaña que abrió se cierra sola al terminar.
- **Si el sitio pide una verificación** (un CAPTCHA), la extensión no la toca ni la manda: te
  avisa, la resolvés vos en la pestaña y la nota se lee sola. Espera hasta 5 minutos.
- **Al leer mientras carga** el lector corre sólo en esa pestaña y se apaga al terminar. Si el sitio
  nunca le manda el texto a tu navegador, no hay nada para leer.
- **Al prestar la sesión** manda las cookies de ese sitio (incluidas las que la página no
  puede leer). Quedan como cualquier sesión guardada: cifradas en el disco y con una copia de
  trabajo en Redis. Vencen igual que las otras, sin uso, a los `BROWSER_SESSION_TTL_S`. Quien
  tiene la sesión entra al sitio como vos: prestá sólo las que necesitás y borralas en
  «Sesiones» cuando ya no.
- **El token** vive en el almacenamiento de la extensión. Fisherboy guarda sólo el id del
  vínculo, su nombre, el dueño, el rol y las fechas; nunca el token.
- La extensión no manda nada sola, no lee otras pestañas y no habla con otros servidores (salvo
  el sitio que le pediste leer).

## Revocar

Menú de tu usuario → **Extensión** muestra tus navegadores vinculados (con filtro, orden y
paginación). «Revocar» borra el vínculo: la próxima vez que la extensión le hable a
Fisherboy recibe un `401`, borra su token y vuelve a «Vincular». Quien tiene el rol `dios` puede
ver y revocar los de todos.

Un vínculo también deja de valer si:

- vence;
- cambia `SECRET_KEY`;
- **tu rol baja**: si entrás con un rol menor que el del vínculo, el vínculo se borra al
  entrar.

**Ojo al sacarle el acceso a alguien.** El vínculo no depende de la sesión de la pantalla:
dura sus días aunque esa persona no vuelva a entrar. Si le quitás el acceso (la das de baja,
le bajás el rol y no vuelve a entrar, o cambiás la clave de un rol que compartía), entrá como
`dios` a **Extensión**, marcá «Ver los de todos» y revocá sus vínculos. Cambiar `SECRET_KEY`
los corta todos de una vez (y también las sesiones guardadas).

## Rutas

Con la sesión de la pantalla (cookie):

| Ruta | Qué hace |
|---|---|
| `GET /api/extension.zip` | Baja la extensión armada para este servidor. |
| `POST /api/extension/vincular` | `{"nombre"}` → `{"token", "id", "vence"}`. Lo usa la vista «vincular». |
| `GET /api/extension/vinculos` | Tus vínculos (`?todos=1`, sólo `dios`: los de todos). |
| `DELETE /api/extension/vinculos/{id}` | Revoca uno. `204`, o `404` si no está. |

Con el token de la extensión (`Authorization: Bearer fbx_…`; la cookie no sirve acá):

| Ruta | Qué hace |
|---|---|
| `GET /api/extension/estado` | La versión del servidor, cuándo vence el vínculo, si el rol puede prestar sesiones y los modos de privacidad que tiene. En `pendientes`, las notas frenadas: `[{"job_id", "url", "cuando"}]`. |
| `POST /api/extension/pagina` | `{"url", "titulo", "html", "seleccion", "privacy_mode", "output_format", "original", "job_id"}` → `202 {"job_id", "status"}`. `original` es optativo: la página como llegó del sitio (o cuando más texto tuvo). `job_id` también: la página es la de esa nota pendiente y el resultado queda en ese trabajo; `404` si ya no está pendiente, `400` si es de otro sitio. Pasa por el mismo control que un trabajo mandado a mano, con el rol del vínculo. |
| `DELETE /api/extension/pendientes/{job_id}` | Saca una nota de las pendientes. `204`, o `404` si no está. |
| `POST /api/extension/sesion` | `{"dominio", "nombre", "cookies": [...]}` (como las da `chrome.cookies`) → `{"ok", "session", "vence"}`. Pide un rol con `capture`. Hasta 300 cookies, sólo las de ese sitio. |
