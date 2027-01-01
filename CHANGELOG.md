# Changelog

Formato basado en [Keep a Changelog](https://keepachangelog.com/es/1.0.0/).
Versionado semántico. Cada versión publicada tiene su sección: sin ella, el CI no publica.

## [2.5.0] - 2027-01-01

### Agregado
- **Lo que un sitio le frena a Fisherboy, lo abrís en tu Chrome.** La nota frenada aparece en la
  extensión: tocás «Abrir y leer», se abre en tu navegador, se lee y el resultado vuelve al mismo
  trabajo. Si el sitio pide una verificación, la resolvés vos y la nota se lee sola. De a una y
  siempre con un toque; los lotes, los programados y la API no van a esa lista.
- **Leer mientras la página carga.** La extensión mira la nota desde el primer momento y se queda
  con el instante en que tuvo más texto, aunque después la tapen o la recorten. Para una página que
  ya tenés abierta: «Recargar y leer mientras carga».
- Chrome pide permiso para cada sitio la primera vez. Chrome no actualiza la extensión sola: bajala
  de nuevo desde «Extensión de Chrome».

## [2.4.0] - 2026-12-31

### Agregado
- **La extensión también lee la nota que el sitio tapó.** Al pescar una página, además de lo que
  se ve, pide la misma dirección desde tu pestaña y la lee como llega, sin ejecutar los scripts que
  la tapan o la recortan. Fisherboy se queda con la más completa y avisa cuando usó esa. No pide
  permisos nuevos. Chrome no la actualiza sola: bajala de nuevo desde «Extensión de Chrome».
- Cuando un sitio frena al servidor, el resultado ofrece mandar la página desde tu Chrome con la
  extensión.

### Cambiado
- **Un solo botón para lanzar.** Se fue «Pescar»: queda el que está al lado de la dirección.
- «Opciones avanzadas» pasó al menú lateral, con la cuenta de lo que tengas cargado.

### Arreglado
- «CAPTCHA datadome en tier 2» ahora se dice en palabras: el sitio frenó la visita del servidor y
  no mandó la página.
- En el celular, las ventanas quedaban corridas hacia la derecha.

## [2.3.0] - 2026-12-31

### Agregado
- **«Sin JavaScript», en la lista de tiers.** Lee la página sin ejecutar nada: primero sin
  navegador (tiers 0 y 1) y después con el navegador propio y JavaScript apagado. Sirve cuando el
  texto está en la página y un script lo tapa o lo borra. En la API y el MCP: `sin_js`.
- Si el navegador trae una página sin texto, Fisherboy la prueba solo sin JavaScript antes de dar
  un error.
- La versión para imprimir o AMP, cuando la página la anuncia: se mira si no hay texto, si el sitio
  la marca para suscriptores o si pediste leer sin JavaScript, y se usa si es más completa.

### Arreglado
- **El tier que elegís ahora se respeta.** Fisherboy recuerda una semana qué tier anduvo en cada
  sitio, y eso le ganaba al que elegías: pedir el 0 en un sitio que había quedado en 3 no hacía
  nada. Además, si desde el recordado no se puede, prueba los de abajo, y una página vacía ya no
  cuenta como que anduvo.
- El navegador de último recurso (con nodriver instalado) no llevaba las cookies del trabajo.
- **El navegador en la nube ignoraba lo que elegías.** Con Cloudflare prendido, un trabajo que
  llegaba al navegador (tier 3) salía por la red de Cloudflare aunque hubieras elegido un proxy o
  un país de Proton, y sin tus cookies, acciones ni sesión. Ahora esos trabajos usan el navegador
  propio del servidor.
- El navegador en la nube daba por buena la pantalla de bloqueo de un sitio, o una página vacía.
  Ahora se prueba con el navegador propio y, si tampoco puede, el error dice quién frenó la visita.
- «Ningún motor de conversión encontró contenido» ahora explica qué pasó.

## [2.2.1] - 2026-12-31

### Arreglado
- **Salida por Proton: menos cortes al usar dos países.** El túnel de un país que ya nadie usaba
  quedaba abierto 10 minutos y le cortaba pedidos al otro. Ahora, si hay otro abierto, se cierra a
  los 10 segundos.

## [2.2.0] - 2026-12-31

### Agregado
- **Salida por Proton VPN, con un solo servicio.** Cargás tu clave de Proton una vez y en cada
  trabajo elegís el país y el servidor; «Cambiar IP» pasa a otro del mismo país y muestra cuál
  quedó. Sirve en trabajos, lotes, programados, descargas, API y MCP (`proton:AR`,
  `proton:AR-53`). No pide permisos especiales. Es la misma imagen con `python -m app.vpn`; cómo
  ponerlo, en `docs/DEPLOY.md`.
- **El texto antes de que lo tapen.** Hay sitios que mandan la nota entera y un instante después
  la cubren o la recortan. Fisherboy mira la página mientras carga y se queda con la versión más
  completa; también usa el texto que muchos diarios publican para los buscadores. El resultado
  avisa cuando pasó.
- `GET /api/vpn`: los países y servidores para elegir.

### Arreglado
- Un formulario largo enviado a un sitio `http://` desde el navegador quedaba colgado.
- La ayuda decía que Proton da acceso por SOCKS5: no lo da.

## [2.1.0] - 2026-12-31

### Agregado
- **Buscar y borrar en el campo de dirección.** Un botón «Buscar» al lado del campo, que hace lo
  mismo que «Pescar», y una cruz para borrar lo escrito.
- **Copias archivadas.** En «Una página», «Buscar una copia archivada» dice si Internet Archive
  tiene una copia y de cuándo es. «Leer acá» trae su texto a Fisherboy, sin publicidad; también
  hay enlaces para abrirla allá o en archive.today. Si el sitio marca la página como sólo para
  suscriptores, el resultado lo avisa y ofrece buscar una copia. Por API y MCP: `archivada`.
- **Proxies guardados en el servidor**, con nombre y cifrados, cada uno los suyos: sirven desde
  cualquier navegador y en trabajos, lotes, programados y descargas (`guardado:<nombre>`). Los que
  tenías en el navegador siguen andando y se pasan con un clic. Necesita `DATA_DIR` y
  `SECRET_KEY`.
- **Cookies guardadas.** Las que pegás se guardan con un nombre, cifradas, como una sesión más, y
  se eligen con un clic. Se guardan sólo las del sitio que pusiste arriba.
- **Cancelar un trabajo** que espera o que está corriendo.
- **El resultado avisa si le falta algo**: una página que necesita JavaScript, el tope de tamaño
  del trabajo, o un texto tan largo que el modelo de IA no llegó a leerlo entero.
- `TRUSTED_PROXIES`: a qué proxies creerles la dirección de quien pide. Detrás de EasyPanel, los
  límites por persona contaban a todos juntos. `LLM_MAX_PARTES`: en cuántas partes se lee una
  página larga con IA (8).
- Rutas nuevas: `POST /api/jobs/{id}/cancelar`, `GET /api/copias`, `/api/proxies` y
  `POST /api/sesiones`.

### Arreglado
- **Rastrear un sitio volvía con una sola página** en muchos sitios: la dirección final quedaba
  escrita con la IP del servidor y sus enlaces parecían de otro sitio.
- **Páginas que se daban por bloqueadas sin estarlo**, por nombrar un CAPTCHA o a Cloudflare.
- Si el sitio corta la conexión, o la página llega vacía porque se arma con JavaScript, se prueba
  con el siguiente nivel en lugar de fallar o entregar nada.
- **El modo opaco dejaba datos personales sin enmascarar** en enlaces, archivos, registros y en
  el árbol del sitio.
- **Un trabajo ya no se pierde si el worker se reinicia**: se retoma una vez, y si vuelve a
  fallar termina con su error.
- La extracción con IA leía sólo el comienzo de una página larga: ahora la lee por partes y junta
  lo que encuentra.
- La tarántula no usaba la sesión guardada ni las acciones.
- **«Fallo de browser stealth en tier 2: Error.» no decía nada.** Ahora el error explica qué pasó
  (el sitio cortó la conexión, el proxy no anda, la dirección no existe…) y ofrece buscar una
  copia archivada.
- Los botones chicos no se leían con el mouse encima.

### Seguridad
- Las redirecciones se revisan una por una también en los niveles que imitan un navegador, para
  que una página de afuera no lleve a la red interna.

## [2.0.1] - 2026-12-06

### Arreglado
- **El pie de la página dice la versión de verdad.** Decía «Fisherboy v1» y «modo standalone»
  escritos a mano; ahora muestra la versión y el modo que informa el servidor.

## [2.0.0] - 2026-12-05

### La 2.0 entera
- **Con esta versión se cierra Fisherboy 2.0.** Lo que trae, sumando las versiones 1.17 a
  1.23: un menú lateral; lo tuyo (trabajos y sesiones guardadas) es de tu usuario y no del
  login de turno; las sesiones guardadas sobreviven a un reinicio, cifradas en el disco; el
  **Historial** de lo que scrapeaste; los **Lotes** de muchas direcciones con las mismas
  opciones; los **Programados**, que repiten un trabajo solos y avisan si algo cambió; el
  **Agente** con pantalla («En vivo», «Recetas» y «Sesiones»); y ahora la **extensión de
  Chrome**.

### Agregado
- **Extensión de Chrome.** En el menú de tu usuario, «Extensión» baja un zip armado para tu
  servidor; se carga en Chrome como extensión descomprimida. Todo lo que hace pasa con un
  clic tuyo y habla sólo con tu Fisherboy.
- **Pescar la página** tal como la ves (con tu login, después de tus clics) o sólo lo que
  marcaste. Fisherboy la procesa como cualquier trabajo, con el modo de privacidad y la salida
  que elijas, y queda en el Historial con origen «extensión». Tope: `EXTENSION_MAX_MB` (8).
- **Prestar la sesión del sitio**: copia sus cookies a una sesión guardada, para que los
  trabajos, los programados y el agente entren como vos. Chrome pide permiso para ese sitio y
  nada más. Pide un rol que pueda capturar.
- **Abrir en Fisherboy**: lleva la dirección de la pestaña a «Una página», ya cargada.
- **Cada navegador se vincula con su propio token**, que la página de Fisherboy le pasa sólo
  a la extensión que lo pidió. En «Extensión» ves tus navegadores vinculados y los podés
  revocar; el rol `dios` ve los de todos. Un vínculo vence a los `EXTENSION_TOKEN_DIAS` días
  (90) y se borra solo si tu rol baja; hasta 20 por persona. Necesita `DATA_DIR` y
  `SECRET_KEY`. Al sacarle el acceso a alguien, revocá sus vínculos desde ahí.
- `PUBLIC_URL`: la dirección pública de Fisherboy, que el zip lleva adentro. Si no está, se
  toma del pedido.
- Rutas nuevas: `GET /api/extension.zip`, `/api/extension/vincular`, `/api/extension/vinculos`
  y, con el token de la extensión, `/api/extension/estado`, `/pagina` y `/sesion`. Ver
  `docs/EXTENSION.md`.

## [1.23.0] - 2026-12-05

### Agregado
- **El agente tiene pantalla.** En el menú hay un grupo nuevo, «Agente», con tres pantallas
  para quien puede capturar.
- **En vivo.** Armás la sesión con un formulario (dirección, dominios, una sesión guardada, la
  receta, variables, secretos, objetivo para la IA) y ves el navegador del servidor casi al
  instante. Podés tomar el control (clic, escribir, scroll, ir a otra dirección) y
  devolverlo, darle o negarle el OK a lo que no se deshace y, al terminar, bajar los archivos,
  ver las respuestas capturadas y guardar la receta sugerida. Si recargás, la sesión se
  retoma. Los secretos se escriben en campos de clave y se vacían al arrancar: la pantalla no
  los guarda en ningún lado. Al cerrar la sesión de la pantalla, «En vivo» olvida el
  formulario y lo que dejó la última sesión.
- **Recetas.** Una biblioteca de recetas por persona: crear, editar, duplicar, exportar a
  `.json`, importar y borrar; «Correr en vivo» la abre en «En vivo». Tope por persona con
  `RECETAS_MAX` (200). Nunca guardan el valor de un secreto.
- **Sesiones.** Los logins guardados, con su sitio, cuándo se guardaron y cuándo vencen. Se
  borran desde ahí, y «Nueva» abre el login en pantalla. Nunca se muestran sus cookies.
- **El historial suma las sesiones del agente.** Una que termina sola deja su fila (tipo
  «Agente») con la dirección, el resumen, los pasos y los archivos; «Volver a lanzar» abre
  «En vivo». Sin la traza, las variables ni los secretos.
- Rutas nuevas: `GET /api/agent` (las sesiones del dueño), `/api/recetas` y `/api/sesiones`.
  Ver `docs/AGENT.md`.

### Seguridad
- **Los archivos de un trabajo sólo se muestran en el navegador si son imagen o PDF.** Lo
  demás (por ejemplo un `.html` que bajó el agente) sale como descarga, con `nosniff`: abierto
  desde el mismo sitio, podía correr su código.

## [1.22.1] - 2026-12-05

### Arreglado
- **La fila de la sesión de navegador ya no se sale de su caja.** En «Redes sociales», con el
  panel de opciones abierto (o con zoom), el botón «Iniciar sesión acá» quedaba afuera del
  formulario. Ahora el campo se achica y, si igual no entra, los botones bajan a la línea de
  abajo.

## [1.22.0] - 2026-12-04

### Agregado
- **Programados.** Un trabajo que ya hiciste puede repetirse solo: cada tantas horas, todos
  los días o un día de la semana. En el menú, bajo «Scrapear», hay una pantalla nueva con tus
  programados: cada cuánto corren, cuándo les toca, cuándo fue la última corrida y el último
  cambio. Podés pausarlos, reanudarlos, editarlos, correrlos ya o borrarlos.
- **Se crean desde el historial**: en la fila del trabajo que querés repetir, «Programar este
  trabajo». Le ponés un nombre, cada cuánto corre y, si querés, textos para ignorar al
  comparar (una fecha, un contador de visitas).
- **Te dice cuándo cambió.** Cada corrida se compara con la anterior: qué hay de nuevo, qué
  ya no está y qué cambió (en los registros, también qué campos). El menú muestra cuántos
  cambios todavía no miraste, y «Ver las corridas» lista cada una con lo que pasó; desde ahí
  abrís el resultado con el visor de siempre.
- **La pantalla se actualiza sola**: una corrida que arranca o termina mientras la mirás
  aparece sin recargar, y el número del menú se refresca aunque estés en otra pantalla. Si
  el servidor no contesta, reintenta cada vez más espaciado y te avisa.
- Guardar un programado sin cambiarle la frecuencia no le mueve la próxima corrida.
- Si editás qué se compara —el pedido o los textos a ignorar— la comparación empieza de
  nuevo: la corrida siguiente queda como referencia, sin avisar un cambio que no hubo. El
  orden en que el sitio muestra las cosas tampoco cuenta como cambio.
- **Aviso por webhook** (opcional): cuando cambia, siempre que corre o nunca. Llega el mismo
  resultado que a un `callback_url`, con el detalle del cambio en `meta.cambio`.
- Rutas nuevas: `GET` y `POST /api/programados`, `GET`, `PUT` y `DELETE /api/programados/{id}`,
  `POST /api/programados/{id}/correr`, `GET /api/programados/{id}/corridas` y
  `GET /api/programados/novedades`.

### Seguridad
- Cada corrida pasa por **la misma puerta que un trabajo lanzado a mano** (rol, modo de
  privacidad, direcciones internas): lo que hoy no podés pedir, tampoco corre programado.
- **Un programado no guarda secretos.** Un pedido con proxy, cookies, datos de login, clave
  del solver de CAPTCHA o acciones con textos secretos se rechaza diciendo cuál y qué usar en
  su lugar (una sesión guardada, el proxy del servidor, el webhook del programado).
- **No se guarda el contenido para comparar**: de cada resultado queda una huella (resúmenes
  con clave de cada renglón o campo), calculada antes de anonimizar. El webhook y el dueño de
  cada programado van cifrados; el webhook no vuelve en ninguna respuesta y se revisa como
  cualquier dirección de aviso (nada de direcciones internas).
- **Cada uno ve sólo sus programados**, también `dios`. Un visitante anónimo (`HUMAN_OPEN`) y
  una sesión que no dice quién es la persona no pueden programar.
- Topes: programados por dueño según el rol (ángel 10, dios 50; humano no programa), un mínimo
  entre corridas (`PROGRAMADO_MIN_MINUTOS`), y «Correr ahora» cuenta para `MAX_JOBS_PER_MIN`.
- Tres corridas fallidas seguidas pausan el programado, para que no insista contra un sitio
  que ya no responde.
- De cada programado se guardan las últimas 500 corridas: la lista no crece para siempre.
- Cada programado corre con el rol con el que se guardó. Si a esa persona después le sacan
  el permiso de programar, lo suyo se pausa la próxima vez que entra.
- Si el worker no tiene la misma `SECRET_KEY` que la API, la corrida queda como fallida y lo
  dice: sin eso no hay con qué comparar, y el programado correría sin avisar nunca nada.

### Para quien despliega
- Los programados necesitan **`SECRET_KEY` (la misma en la API y en el worker) y el volumen de
  datos** (`DATA_DIR`, sólo en la API). Si falta alguno, la pantalla dice cuál. No hay ningún
  servicio nuevo: la API los lanza y el worker de siempre los corre.
- Las horas son las de la zona horaria del contenedor (`TZ`).
- Tres variables nuevas, sólo en la API: `PROGRAMADO_MIN_MINUTOS` (60; mínimo entre corridas),
  `PROGRAMADO_CADA_S` (30; cada cuánto se mira qué venció) y `PROGRAMADO_CORTE_S` (7200; a los
  cuántos segundos se da por perdida una corrida que no termina).
- Si cambiás `SECRET_KEY`, los programados que ya había no se pueden leer: hay que borrarlos
  y crearlos de nuevo.
- El detalle, en `docs/DEPLOY.md` («Scheduled jobs: a saved job that repeats on its own»).

## [1.21.0] - 2026-12-04

### Agregado
- **Lotes.** En el menú, bajo «Scrapear», hay una pantalla nueva: «Lote». Pegás una lista de
  direcciones (una por línea) o subís un `.txt` o un `.csv`, elegís las opciones una sola vez
  y las lanzás todas juntas. Cada dirección es un trabajo de una página.
- **«Revisar la lista»** te dice, antes de lanzar, cuántas direcciones quedan, cuáles se
  descartan (mal escritas o repetidas) y si te pasás del tope de tu rol.
- **El avance a la vista**: cuántas van, una barra y una tabla con el estado de cada
  dirección, que se actualiza sola. De cada una podés ver el resultado con el visor de siempre.
- **Bajar todo junto**: un ZIP con un archivo por dirección y un índice, y —si los trabajos
  trajeron registros— un CSV con todos, con la dirección de origen en la primera columna.
- **«Mis lotes»**: tus lotes de las últimas 24 horas, para volver a abrirlos, bajarlos o
  borrarlos. «Cancelar y borrar» frena lo que todavía no empezó; lo que ya terminó no se pierde.
- En el historial, lo que vino de un lote dice «Lote» en el tipo.
- Rutas nuevas: `POST /api/lotes/revisar`, `POST /api/lotes`, `GET /api/lotes`,
  `GET /api/lotes/{id}`, `GET /api/lotes/{id}/descarga?formato=zip|csv` y
  `DELETE /api/lotes/{id}`.

### Cambiado
- **Un lote no tapa la cola.** La API va pasando las direcciones de a pocas (3 por lote a la
  vez): un trabajo suelto que mandes mientras tanto no espera detrás de 500 direcciones.
- **Un lote no se queda trabado.** Si el worker se cae con una dirección a medias, a la media
  hora de haberla sacado de la cola el lote la da por perdida —queda como error: «se cortó
  antes de terminar»— y sigue con las demás. Si al final termina, la fila se corrige sola.

### Seguridad
- Las opciones de un lote pasan por **la misma puerta que un trabajo suelto** (rol, modo de
  privacidad, proxy, direcciones internas): lo que no podés pedir de a uno, tampoco en lote.
  Un lote es una página por dirección: no rastrea, no pagina y no scrapea redes.
- **Cada uno ve sólo sus lotes**, también `dios`. Un visitante anónimo (`HUMAN_OPEN`) no tiene
  lotes.
- Topes: direcciones por lote según el rol (humano 20, ángel 100, dios 500), lotes por hora
  (`MAX_LOTES_PER_HOUR`), y un lote cuenta como un pedido para `MAX_JOBS_PER_MIN`.
- En el CSV de registros, una celda —o el nombre de una columna— que empieza como una fórmula
  (`=`, `+`, `-`, `@`) va con un apóstrofo adelante: al abrirlo en una planilla no se ejecuta
  nada. Los nombres de archivo del ZIP salen de las direcciones, pero no pueden escaparse de
  la carpeta ni llevan el usuario y la clave, si la dirección los trae.
- Al cerrar la sesión, la pantalla «Lote» se vacía: quien entre después en esa pestaña no ve
  el lote ni las direcciones de quien estuvo antes.

### Para quien despliega
- No hace falta nada nuevo: un lote vive en Redis 24 horas, como sus trabajos, y el worker no
  cambia. Lo que termina queda además en el historial, si lo tenés prendido.
- Tres variables nuevas, sólo en la API: `LOTE_TANDA` (3; cuántos trabajos de un mismo lote
  están en la cola a la vez — subila si corrés varios workers), `MAX_LOTES_PER_HOUR` (20
  lotes por hora por IP; 0 lo deja sin tope) y `LOTE_CORTE_S` (1800; a los cuántos segundos
  de haber salido de la cola se da por perdido un trabajo que no termina; 0 = nunca).
- El detalle, en `docs/DEPLOY.md` («Batches: many URLs with the same options»).

## [1.20.0] - 2026-12-04

### Agregado
- **Historial.** Lo que scrapeás queda guardado: en el menú, bajo «Scrapear», hay una
  pantalla nueva con todos los trabajos terminados. De cada uno podés **ver** el resultado
  con el visor de siempre, **bajarlo** completo, **volver a lanzarlo** (carga las opciones en
  su pantalla para que las revises) y **borrarlo**. Sigue ahí después de las 24 horas que
  dura un trabajo en la cola, con sus capturas.
- La tabla del historial se filtra, se ordena y se pagina como las demás, y dice cuánto
  ocupa lo guardado. «Borrar todo» pide confirmación.
- Un trabajo que ya venció en la cola se sigue pudiendo pedir por su id (`GET /api/jobs/{id}`
  y sus capturas): sale del historial de quien lo pide.
- Rutas nuevas: `GET /api/historial`, `GET /api/historial/{id}`, `DELETE /api/historial/{id}`
  y `DELETE /api/historial`.
- Cada trabajo anota de dónde vino: la pantalla, la API (`API_TOKEN`) o el MCP.

### Seguridad
- **Los secretos de un pedido no se guardan nunca**: ni el proxy, ni las cookies, ni la clave
  del solver, ni los datos de login, ni la dirección de aviso. Queda sólo el dato de que el
  trabajo los llevaba, para que «volver a lanzar» te diga cuáles cargar de nuevo. Los textos
  marcados como secretos en las acciones de navegador se guardan tapados.
- «Volver a lanzar» **vacía** los campos de proxy, cookies y clave del solver: lo que había
  quedado cargado para otro sitio no viaja con el trabajo relanzado.
- La dirección se guarda tal como se escribió: no pongas usuario, clave ni tokens en la URL.
- **Cada uno ve sólo lo suyo**, también `dios`: no hay un «historial de todos». Un visitante
  anónimo (`HUMAN_OPEN`) no tiene historial.
- El contenido guardado es el mismo que ya recibió la persona (si el trabajo pidió
  anonimizar, lo que queda es el texto anonimizado) y va **sin cifrar** en el disco del
  servidor. Si eso no te sirve para lo que scrapeás, apagalo con `HISTORIAL_DIAS=0`.
- Borrar quita la fila, las capturas y la copia que quedaba en la cola.

### Para quien despliega
- Usa el mismo volumen que las sesiones guardadas: **`/data` en el servicio de la API**. Sin
  volumen no se guarda nada y la pantalla lo dice; el resto funciona igual.
- **Actualizá la API y el worker juntos**: es el worker el que avisa que un trabajo terminó.
  Con un worker anterior, el historial queda vacío.
- Tres variables nuevas, sólo en la API: `HISTORIAL_DIAS` (30; **0 lo apaga y borra lo
  guardado**), `HISTORIAL_MAX` (2000 resultados por dueño; 0 también lo apaga) y
  `HISTORIAL_MAX_MB` (20; un resultado más grande queda en la lista sin su contenido).
- El detalle, en `docs/DEPLOY.md` («History: what Fisherboy keeps of what you scraped»).

## [1.19.0] - 2026-12-04

### Agregado
- **Las sesiones guardadas sobreviven a un reinicio.** El login que hacés en pantalla ya no
  depende de que Redis conserve su memoria: la API guarda un original **cifrado** en la
  carpeta de datos (`/data`) y lo repone sola cuando hace falta. Si Redis se reinicia o se
  redespliega, el próximo trabajo con esa sesión entra igual, sin volver a iniciar sesión.
  Vale para los trabajos, la descarga de video, el login en pantalla y el agente.
- **La pantalla avisa cuando no hay dónde guardar.** Si al servidor le falta el volumen de
  datos o la `SECRET_KEY`, debajo del campo de sesión aparece un aviso: las sesiones siguen
  andando, pero se pierden si el servidor se reinicia.

### Cambiado
- Las sesiones guardadas duran **30 días** sin usarse (antes 7). Se cambia con
  `BROWSER_SESSION_TTL_S`.

### Seguridad
- Las cookies de una sesión guardada ahora quedan **escritas en el disco del servidor,
  cifradas** con una clave derivada de `SECRET_KEY`. Lo cifrado lleva adentro de quién es la
  sesión, así que copiar una fila a otro dueño dentro del archivo no sirve. El nombre de la
  sesión queda legible y el dueño va resumido (un hash: lo saca de la vista, no es un secreto).
- Si cambiás `SECRET_KEY`, las sesiones guardadas dejan de poder abrirse: hay que iniciar
  sesión en pantalla otra vez.

### Para quien despliega
- Hace falta lo mismo que para el modelo de IA: **un volumen en `/data` en el servicio de la
  API** (no en el worker) y una **`SECRET_KEY` fija**. Sin eso todo funciona como en 1.18.0.
- El worker no cambia: sigue sin volumen y lee las sesiones de Redis.
- Las sesiones que ya estaban guardadas entran solas al archivo la primera vez que se usan.
- Si tu `.env` tiene `BROWSER_SESSION_TTL_S=604800` (venía así en el ejemplo), siguen durando
  7 días: borrá esa línea o poné `2592000` para los 30.
- Si Redis se cae y vuelve con una copia atrasada (persistencia por snapshots), no pisa un
  login más nuevo: gana la copia de fecha más reciente.
- La persistencia de Redis deja de ser lo que mantiene tu login. El detalle, en
  `docs/DEPLOY.md` («Saved browser sessions: what keeps your login»).

### Interno
- `app/almacen.py`: un archivo SQLite (`fisherboy.db`) en `DATA_DIR`, con migraciones
  numeradas, que sólo toca la API. Es opcional: si no se puede abrir, se avisa una vez y lo
  demás sigue. Es la base del historial, los lotes y los trabajos programados que vienen.
- `/api/me` informa `almacen` y `sesiones_persistentes`.
- Cada sesión en Redis lleva al lado su fecha (`…:t`), que es lo que permite saber cuál copia
  es la más nueva. La API y el worker tienen que actualizarse juntos, como en la 1.18.0.

## [1.18.0] - 2026-12-04

### Cambiado
- **Lo tuyo sigue siendo tuyo al volver a entrar.** Un trabajo y una sesión de navegador
  guardada pasan a ser de su **dueño** y no del login que los creó. Antes, cuando vencía la
  sesión (12 horas) y volvías a entrar, dejabas de ver los trabajos en curso y las sesiones
  guardadas en pantalla ya no servían.
  - Con **clave por rol**, el dueño es el rol: quienes comparten la clave de un rol comparten
    sus trabajos y sus sesiones guardadas.
  - Con el **ingreso federado**, el dueño es la persona: cada una ve sólo lo suyo, tenga el
    rol que tenga. Una sesión que no dice quién es la persona queda aislada en ese login.
  - Con `API_TOKEN` es el rol del token, y por MCP el de `MCP_ROLE`.
  - `dios` sigue pudiendo pedir cualquier trabajo por su id.
- **El menú dice quién entró.** Con el ingreso federado, el menú de usuario muestra el nombre
  de la persona arriba del rol.

### Seguridad
- Un visitante anónimo (`HUMAN_OPEN`) ya no puede nombrar una sesión guardada en un trabajo:
  sin dueño no hay «mis sesiones».
- Un trabajo lanzado con `API_TOKEN` ahora tiene dueño (el rol del token): un rol más bajo ya
  no puede pedirlo por su id.
- Por MCP, `get_job` ya no devuelve el trabajo de otro dueño (salvo con `MCP_ROLE=dios`).

### Para quien despliega
- **Actualizar la API y el worker juntos.** Con la API nueva y el worker viejo, un trabajo
  con sesión guardada corre sin iniciar sesión.
- Las sesiones de navegador guardadas antes de actualizar quedaron atadas al login que las
  guardó y ya no se encuentran. Vencen solas; hay que iniciar sesión en pantalla una vez más
  para volver a guardarlas. Los trabajos en curso no se pierden.
- Quién es dueño de qué, en `docs/DEPLOY.md` («Who owns jobs and saved sessions»).

### Interno
- Una sola función, `auth.dueno_de`, dice de quién es un pedido. La usan los trabajos, el
  login en pantalla, el VNC, el agente, la descarga de video y el worker. Es la base del
  historial, los lotes y los trabajos programados que vienen.

## [1.17.1] - 2026-12-04

### Seguridad
- **El proxy de un pedido se revisa en todas las rutas.** La descarga de video, los
  comentarios y el login por VNC aceptaban un proxy sin pasarlo por el control que ya tienen
  los trabajos: un rol con permiso para usarlas (ángel o dios) podía apuntarlo a la red
  interna del servidor. Ahora las cuatro rutas que reciben un proxy lo rechazan con un 400
  si resuelve a una dirección interna.

### Interno
- **Las rutas de la API, repartidas por tema.** `app/main.py` tenía todas las rutas en un solo
  archivo de 1700 líneas; ahora arma la app y las rutas viven en `app/api/`, un módulo por
  área (trabajos, descargas, login en pantalla, agente, redes, sesión, Cloudflare y sistema).
  Ninguna ruta cambia: la tabla de rutas y el OpenAPI son idénticos a los de 1.17.0.

## [1.17.0] - 2026-12-04

### Agregado
- **Menú lateral.** La interfaz deja de ser una sola página larga: a la izquierda hay un menú
  con una pantalla por cada cosa. En «Scrapear»: Una página, Rastrear un sitio, Redes sociales
  y Video y audio. En «Sistema»: Modelo de IA, Navegador en la nube y Novedades. Se pliega a
  iconos (y lo recuerda), y en el celular es un cajón que se abre con el botón de arriba.
- **Cada pantalla tiene su dirección.** `#/rastrear`, `#/redes`, `#/novedades`…: se pueden
  guardar o compartir, y el botón Atrás del navegador vuelve a la pantalla anterior.
- **Las opciones avanzadas, en un panel a la derecha.** Se abre con el botón que está junto al
  de enviar y queda al costado del formulario, así se ven la dirección y las opciones a la
  vez; abierto se recuerda. En pantallas angostas es un cajón. Cerrado, el botón dice cuántas
  opciones hay cargadas, para no lanzar un trabajo con un proxy o unas cookies olvidadas.
- **Cada rol ve sólo lo suyo.** Las pantallas que un rol no puede usar no aparecen en el menú,
  y entrar por la dirección lleva a «Una página».
- **Tablas con filtro, orden y páginas.** Los registros extraídos, los endpoints capturados,
  los hipervínculos, los archivos y las novedades se muestran en la misma tabla: se filtra
  escribiendo, se ordena tocando el encabezado y abajo se elige cuántas filas ver (10, 25, 50,
  todas o una cantidad a mano, de 1 a 1000). La elección se recuerda por tabla. Antes las
  listas largas se cortaban a las primeras 100 o 200 filas.

### Cambiado
- **Las opciones están donde se usan.** El recorrido (araña, páginas máximas, alcance,
  paginado, tarántula) está en «Rastrear un sitio»; el máximo de publicaciones y la sesión de
  navegador, en «Redes sociales». Lo elegido en una pantalla no viaja en un trabajo lanzado
  desde otra.
- **«Redes sociales» y «Rastrear un sitio» van derecho al trabajo.** La ventana que ofrece
  bajar el video o la galería de una dirección queda para «Una página» y «Video y audio».
- **«Modelo de IA», «Navegador en la nube» y «Novedades» son pantallas**, no ventanas ni
  bloques dentro de las opciones avanzadas. El menú de los tres puntos queda para el tema, el
  idioma, «Acerca de» y salir.

### Corregido
- **El alcance del recorrido no se enviaba.** Elegir «sólo esta sección» no hacía nada: la
  pantalla mostraba la opción pero no la mandaba, y la araña recorría todo el dominio.
- **Una imagen construida con las bibliotecas de hoy respondía error a todo.** La telemetría
  interna de FastAPI se activaba sola con `opentelemetry-api` 1.46.0 y fallaba en cada
  pedido. Fisherboy no la usa: queda apagada, y lo que cambie esa biblioteca ya no lo afecta.

### Interno
- La página se partió en un armazón, una hoja de estilos y scripts servidos bajo `/ui/`, sin
  paso de build. Tests nuevos con un Chromium de verdad para el menú, los permisos por rol, el
  trabajo que sale de cada pantalla y la tabla.

## [1.16.0] - 2026-12-03

### Agregado
- **El modelo de IA se elige desde la pantalla.** En el menú hay una entrada nueva, «Modelo de
  IA», que sólo ve el rol `dios`. Ahí se elige el proveedor (OpenRouter, OpenAI, Anthropic u
  otro compatible con OpenAI), el modelo y la clave, se prueba con un pedido mínimo y se
  guarda. Vale desde el trabajo siguiente, sin reiniciar nada, y le gana a las variables
  `LLM_*` del servidor. «Volver a lo del servidor» borra lo guardado.
- **La API de Anthropic, directa.** Además del formato OpenAI, Fisherboy habla con la API de
  Anthropic usando su SDK oficial. Se elige en la pantalla o con `LLM_PROVIDER=anthropic`.
  Para los modelos que pueden negarse a un pedido se pide el respaldo del lado del servidor:
  si el modelo declina, Anthropic lo reintenta en otro modelo suyo dentro de la misma llamada.

### Seguridad
- **La clave no vuelve a salir.** Se guarda cifrada con `SECRET_KEY`, en un archivo dentro de
  `DATA_DIR` (por defecto `/data`). Ninguna respuesta de la API la devuelve: la pantalla sólo
  muestra en qué termina. Los errores de un proveedor se muestran sin la clave adentro.
- **La clave no se manda a otro lado sin que la escribas.** Cambiar de proveedor o de dirección
  exige escribir la clave de nuevo; la del servidor nunca se copia al archivo.
- **La clave queda atada a su destino.** Se cifra junto con el proveedor y la dirección: si
  alguien cambia el destino en el archivo o en Redis, la clave no se entrega.
- **Una dirección «otro compatible» se valida al guardarla:** sólo `https`, sin usuario ni
  clave en la URL, sin espacios, y no puede apuntar a la red interna.
- **La pantalla y el worker no quedan hablando con proveedores distintos.** La copia que lee
  el worker se alinea con lo que usa la API cada vez que se guarda, se borra, se encola un
  trabajo (por la API o por MCP) o se abre la pantalla; una caída de Redis en el medio se
  corrige sola. Si el worker no puede abrir la configuración (otra `SECRET_KEY`) o no puede
  leerla, el trabajo con IA falla con un mensaje claro en vez de usar en silencio otro
  proveedor, y la pantalla lo avisa.

### Para quien despliega
- **Montá un volumen en `/data`, sólo en el servicio de la API.** Sin volumen todo funciona,
  pero lo que guardes desde la pantalla se pierde al redesplegar (la pantalla lo avisa). Los
  archivos de compose ya lo traen.
- **El worker necesita la misma `SECRET_KEY` que la API.** Hasta ahora sólo la usaba la API.
- Variables nuevas: `LLM_PROVIDER` y `DATA_DIR`. Dependencia nueva: `anthropic`.
- Detalle en `docs/DEPLOY.md`.

## [1.15.1] - 2026-12-03

### Corregido
- **Agente: un paso opcional que falla ya no figura como bien hecho.** En una receta, un paso
  con `optional: true` que fallaba quedaba en el registro con `ok: true` cuando era un `click`,
  `wait_for`, `type`, `fill` o cualquier otro verbo compartido con el scraper. Ahora queda con
  `ok: false` y su motivo, y la receta sigue de largo, igual que ya pasaba con `wait_url`,
  `fetch` y `switch_tab`. Sirve para preguntar «¿está este elemento?» sin cortar la sesión:
  la respuesta se lee en el registro.

## [1.15.0] - 2026-11-28

### Cambiado
- **La IA mira la página como árbol de accesibilidad.** En vez de una lista de elementos
  armada a mano, recibe la página como la lee un lector de pantalla: roles y nombres
  (`button "Buscar" [ref=e12]`), con el texto alrededor. No depende de ids ni clases del portal,
  y pesa menos: **37 % menos** en las páginas de la maqueta (2288 → 1433 caracteres).
  - El `ref` que devuelve la IA pasa de número a `eN`, y solo puede ser uno del árbol: va
    directo a un selector, y cualquier otra cosa sería un selector elegido por el modelo.
  - Si el elemento ya no está (la página cambió), la acción falla enseguida diciéndolo, en
    vez de esperar 8 s; la IA lo ve y mira la página de nuevo.
  - Requiere Playwright 1.60 o más nuevo.

### Seguridad
- **Una clave tipeada a mano no llega a la IA.** El árbol de accesibilidad muestra el valor de
  cada campo, también el de un campo de clave (medido antes de cambiar nada). Las claves de la
  sesión (`{{secret:}}`) ya se tapaban; una que tipeó una persona en modo humano no era
  conocida. Ahora se tapa el valor de todo campo de clave, mirando el campo y no el valor.
- Los tests de enmascarado usan los datos de prueba de la maqueta, como el resto.

## [1.14.1] - 2026-11-27

### Corregido
- **Tomar el control ya no espera a que termine el paso.** El pedido se miraba solo entre un
  paso y el siguiente: durante un `wait` largo, quien pedía el control miraba una pantalla que
  no podía tocar hasta que el paso terminaba. Ahora se atiende enseguida, y al devolverlo el
  paso sigue donde estaba.

### Medido y descartado
- **Vista en vivo por screencast de Chromium (CDP) en vez de capturas.** Medido contra Chromium
  real, 4 rondas de 25 clics, del clic a la imagen nueva: capturas 49–52 ms de mediana (p95
  55–83); screencast 51–64 ms (p95 67–86). No mejora: el piso de ~45 ms es lo que tarda Chromium
  en dibujar y codificar el cuadro después del clic, no el costo de pedirle la captura.

## [1.14.0] - 2026-11-27

### Nuevo
- **La receta que está detrás de la pantalla.** Después de que una sesión recorre un portal
  —manejada por una persona, por la IA o con una receta de clics—, `GET
  /api/agent/{t}/receta-sugerida` propone una receta de `fetch` con las consultas JSON que hizo
  la página: lo que se hacía con calendario, botón, tabla y exportación pasa a ser una o dos
  consultas, y deja de romperse cuando el portal mueve un botón. Probado de punta a punta: la
  receta sugerida, corrida en una sesión nueva, baja los mismos datos sin un clic.
  - Las variables de la sesión van como `{{var:...}}`, nunca literales: la receta sugerida no
    se lleva un CUIT ni un rango de fechas escritos a mano. Un id que sale de una respuesta y
    se usa en la siguiente queda encadenado con `{{res:...}}`.
  - Solo aprende de los dominios que la sesión permite y lo guarda en memoria. Los POST
    quedan aparte (`fetch` solo hace GET). Nuevo módulo `app/net/sugerir.py`.

## [1.13.1] - 2026-11-27

### Interno
- **El CI revisa el código además de correr los tests.** `ruff` (pyflakes, bugbear, imports y
  sintaxis moderna; reglas y excepciones en `pyproject.toml`) corre antes que pytest, y la
  cobertura tiene piso: 65 %, uno menos que lo medido al agregarlo.
- De lo que encontró: imports sin usar, y `zip()` sin `strict` en la máscara de archivos — ahí
  las tres listas tienen que medir lo mismo, y ahora si no miden lo mismo falla en vez de
  dejar archivos sin enmascarar.

## [1.13.0] - 2026-11-27

### Nuevo
- **Traza de Playwright cuando algo falla.** Con `"traza": true` en `/api/agent/start`, la
  sesión graba todo lo que pasa y, si un paso falla (aunque la IA lo repare) o la sesión
  termina con error, deja `traza.zip` entre sus archivos. Se abre en
  https://trace.playwright.dev: cada acción con una foto del antes y el después, el DOM de cada
  momento, la red con sus tiempos y la consola. Si todo sale bien, no se guarda nada.
  - **Sale limpia.** Medido contra Playwright 1.60: la clave tipeada y el valor de las cookies
    quedan adentro de la traza, y con la cookie de sesión de un portal se entra sin clave.
    Antes de guardarla se vacían los headers de credenciales (`Cookie`, `Set-Cookie`,
    `Authorization`) y las cookies estén donde estén, y se tapan los secretos de la sesión
    también escapados o codificados en una URL. Nuevo módulo `app/net/traza.py`.
  - Las cookies de un login guardado (`session`) no entran: la grabación arranca después de
    cargarlas.

### Corregido
- **"Terminado" ahora quiere decir que ya está todo guardado.** La sesión avisaba que había
  terminado y recién después guardaba el login: quien abría la próxima sesión con ese mismo
  login apenas veía terminar la anterior podía arrancar sin él y tener que volver a ingresar.
  Ahora primero guarda (el login y la traza) y después avisa. Era también la causa de un test
  que fallaba una de cada tres veces.

## [1.12.1] - 2026-11-26

### Seguridad
- **Una redirección ya no saca la sesión de agente de los dominios permitidos.** El guardia de
  dominios revisaba cada navegación que se pedía, pero no los saltos de una redirección HTTP
  (301/302): si un host permitido redirigía a otro, el navegador lo seguía y la sesión, ya
  logueada en el portal, quedaba en un dominio ajeno. Hallazgo P-02 de una auditoría externa.
  - Ahora se vigila cada navegación de la pestaña (también la que llega por una redirección y la
    de pestañas nuevas), y la URL se revisa otra vez al terminar cada paso.
  - En una receta o con la IA, la sesión corta con «dominio no permitido».
  - Si la URL inicial redirige afuera, la sesión no arranca.
  - En modo humano, la pestaña vuelve a una página en blanco y queda el aviso; la sesión sigue
    en manos de la persona.

## [1.12.0] - 2026-11-25

### Nuevo
- **Verbo de receta `fetch`: pedirle el JSON al portal en vez de manejar la pantalla.** Una vez
  logueada, la sesión puede hacer un GET desde adentro de la página, con sus cookies, y recibir
  los datos que el portal usa para armar sus tablas. Un recorrido de calendario, botón, tabla y
  exportación pasa a ser una o dos consultas de menos de un segundo.
  - `guardar` deja la respuesta para los pasos que siguen, que la usan con
    `{{res:nombre.ruta}}` (por ejemplo, el id de una consulta que hay que pedir después).
    `name` la guarda como archivo de la sesión.
  - Si la respuesta no es JSON, el paso falla diciendo qué vino: una sesión vencida que el
    portal contesta con su página de login y status 200 se ve como tal, no como datos vacíos.
  - Pasa por la misma allowlist de dominios y el mismo chequeo SSRF que la navegación, y no
    sigue redirecciones. El cuerpo no va al log. Es solo de receta: la IA no puede pedirlo.
- **Cuando un paso falla, la foto es la del fallo.** Antes, la última imagen de la sesión era la
  del paso anterior —el que salió bien— y el momento del error no se veía. Ahora se saca una
  foto apenas falla, y se puede bajar también con la sesión en `error`, hasta cerrarla.
  - La entrada del paso en el log suma `pagina` (en qué URL estaba) y `pendientes`: las
    consultas que salieron y no volvieron, con cuánto llevaban esperando. Un paso que espera
    una tabla y vence porque la página quedó colgada de una consulta ahora lo dice.

## [1.11.1] - 2026-11-25

### Corregido
- **Un video incrustado en la página ya no tumba la sesión de agente.** Si la página traía un
  iframe de otro dominio (un video, un mapa, un widget de chat), la sesión cortaba con
  «dominio no permitido» y el paso que estuviera corriendo en ese momento fallaba — un paso
  que ni siquiera navegaba a ningún lado, como escribir en un campo. El iframe ajeno se sigue
  bloqueando, pero en silencio: no carga y la sesión sigue.
  - Pasaba porque el guardia de dominios trata toda «navegación» igual, y cargar un iframe es
    una navegación para el navegador. Ahora distingue la pestaña del iframe incrustado: lo que
    pide la receta frena la sesión, lo que trae la página sola no.
  - La pestaña yéndose a otro dominio **sigue frenando** la sesión, como antes. Si no se puede
    determinar de qué frame viene el pedido, se lo trata como la pestaña (lo conservador).

## [1.11.0] - 2026-11-20

### Nuevo
- **La vista en vivo de la sesión de agente responde al instante.** `GET
  /api/agent/{t}/frame` acepta `esperar_ms` (0–5000): si la pantalla no cambió, el pedido se
  queda esperando y vuelve en el momento en que cambia, en vez de contestar «nada nuevo» y
  hacer que el cliente pregunte de nuevo. Medido contra un Chromium real, del clic a tener la
  imagen: **135–165 ms de mediana (p95 255) bajan a 50 ms (p95 96)**. Sin el parámetro, todo
  funciona como antes.
  - No hay bucle de consulta por dentro: el hilo del navegador despierta a los que esperan
    cuando la imagen cambia, y la espera corre fuera del bucle de eventos de la API, así que
    un pedido esperando no frena al resto.
  - Al cerrar la sesión, el que esté esperando vuelve enseguida en vez de quedar colgado
    hasta que se cumpla el tiempo.

### Corregido
- El mensaje de cuando se niega una acción irreversible llevaba **un nombre propio escrito en
  el código**, así que cualquiera que instalara Fisherboy veía el nombre de otra persona en su
  propia sesión. Ahora dice «quien maneja la sesión».

### Medido y descartado
- **Bajar el ritmo de captura a 80 ms con una persona al mando no sirve**, aunque la intuición
  diga lo contrario: no mejora la mediana y empeora la cola (p95 de 89 a 144 ms). Con la
  espera larga, lo que queda es el costo de sacar la captura (~44 ms); duplicar las capturas
  solo ocupa más el hilo del navegador, y un clic que llega mientras hay una captura en curso
  espera a que termine. Los números quedaron anotados en `browser_agent.py`.
- **Bajar la calidad JPEG de 70 a 55** ahorra 8% de bytes (12.1K → 11.1K por pantalla), que no
  paga el halo de compresión sobre el texto.

## [1.10.0] - 2026-11-20

### Nuevo
- **La sesión de agente puede guardar el login.** Con `session` y `mantener`, las cookies y el
  almacenamiento quedan guardados al terminar y se reutilizan en la siguiente: el segundo
  ingreso al mismo portal ya no pide clave ni segundo factor.
- **Si la IA falla, la sesión no muere.** Con `mantener`, un paso que la IA no logra deja la
  sesión en `esperando_humano` en vez de cortarla con error: la persona resuelve y la sesión
  sigue desde ahí.
- **Resumen al terminar.** `done` devuelve en lenguaje natural qué encontró, con los datos
  reales restaurados (la IA trabaja con marcadores, el resumen final los rehidrata).
- **Freno antes de lo que no se deshace.** Un paso que parece irreversible (confirmar, enviar,
  pagar, borrar) pausa y pide un OK explícito antes de tocarlo, en vez de ejecutarlo y avisar
  después. Nuevo módulo `app/net/irreversible.py`; `POST /api/agent/{t}/ok` y `/no`.
- **Preguntar qué hay en un punto de la pantalla**, para cuando el recorrido necesita leer algo
  que no está en el selector esperado.
- **Dominios por sesión.** Cada sesión puede declarar su propia allowlist; sigue sin poder
  ampliar la de `AGENT_ALLOWED_DOMAINS`, solo acotarla. Con `AGENT_ALLOWED_DOMAINS=*` el
  pedido está obligado a decir en qué dominios trabaja.

## [1.9.1] - 2026-11-20

### Nuevo
- **Cada deploy dice qué versión es y qué cambia**: lo primero que escriben la API y el worker
  en los registros del contenedor (EasyPanel, Resumen) es un cartel con la versión, la fecha,
  qué proceso es (API o worker, y en qué modo) y la lista de cambios.
- La interfaz avisa **Novedades** al entrar después de una actualización, con lo que cambió
  desde la última versión que viste en ese navegador. El historial queda en el menú
  (**Novedades**) y en **Acerca de** ("Qué cambió"). Por API: `GET /api/novedades?desde=X.Y.Z`.
- El CI etiqueta la imagen también con la versión (`ghcr.io/diegoparras/fisherboy:X.Y.Z`),
  crea el Release vX.Y.Z en GitHub con estas notas y las muestra en el resumen de la corrida.
