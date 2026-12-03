# Modelo de IA configurable desde la pantalla — diseño

Fecha: 2026-12-03 · Versión objetivo: 1.16.0

## Para qué

Hoy el modelo de IA que usa Fisherboy (para la extracción a JSON y para el agente) se
define sólo con tres variables de entorno: `LLM_API_BASE_URL`, `LLM_API_KEY` y `LLM_MODEL`.
Cambiarlo obliga a entrar al panel del hosting y redesplegar. Además, Fisherboy sólo habla
el formato de OpenAI (`/chat/completions`), así que no puede usar la API de Anthropic.

Se quiere:

1. Elegir el proveedor, el modelo y la clave **desde la pantalla**, sin redesplegar.
2. Que funcione con **OpenRouter**, con la **API de OpenAI** y con la **API de Anthropic**.

## Metas

- Una pantalla «Modelo de IA», sólo para el rol `dios`.
- Cuatro proveedores: OpenRouter, OpenAI, Anthropic y «otro compatible con OpenAI».
- La clave se escribe y no se vuelve a mostrar nunca; se guarda cifrada.
- Un botón «Probar» que dice si el modelo responde.
- Lo que se guarda desde la pantalla sobrevive a redespliegues (archivo en un volumen).
- Lo de la pantalla le gana al entorno; se puede volver al entorno con un botón.

## No-metas

- Los embeddings (`EMBEDDING_MODEL`) siguen saliendo del entorno, como hoy.
- Un modelo distinto por usuario, por trabajo o por función: hay uno solo para toda la app.
- Listar los modelos disponibles de cada proveedor: el nombre del modelo se escribe.
- Otros ajustes en esa pantalla. Es sólo el modelo de IA.

## Lo que haría de esto un fracaso

- Que la clave aparezca en una respuesta de la API, en un log, en el registro de cambios o
  sin cifrar en el disco o en Redis.
- Que alguien que no es `dios` pueda leer o cambiar la configuración.
- Que apuntar la URL a una dirección interna sirva para espiar la red del servidor.
- Que un archivo roto o una clave que ya no se puede descifrar tumbe la app en vez de
  volver al entorno.

## Cómo está hoy

- `app/extractors/llm_extract.py`: `LLMClient(base_url, api_key, model).complete(system, user) -> str`.
  Pide `response_format: json_object` y `temperature: 0`.
- Lo usan dos lugares: `app/pipeline.py` (el **worker**, al armar las dependencias) y
  `app/main.py` (la **API**, al abrir una sesión de agente con `ia`).
- Los dos leen `settings.llm_*`, que se cargan del entorno una vez al arrancar.
- La API y el worker son servicios separados. En el despliegue real cada uno es un servicio
  aparte del hosting: no comparten disco. Comparten Redis. `SECRET_KEY` hoy sólo la usa la
  API; el worker no la lee.
- La imagen corre con el usuario `fisher` (uid 10001). No hay ningún volumen de datos propio.
- Ya hay un ajuste que `dios` guarda desde la interfaz: el bloque de Cloudflare del panel
  Avanzado (`/api/cloudflare/config`). Guarda en Redis, sin cifrar, y responde 403 a quien
  no es `dios`, tenga o no sesión. No se toca en este trabajo; de ahí se toma sólo la
  convención del 403.
- El menú tiene «Acerca de», que abre un modal.

## Caminos considerados

1. **Guardar en Redis.** Sin infraestructura nueva y lo ven la API y el worker. Los compose
   lo corren con persistencia a disco, pero sigue siendo el lugar de las colas y las
   sesiones: se vacía o se recrea con más facilidad que un archivo propio.
2. **Archivo en un volumen compartido por la API y el worker.** Firme, pero en el hosting
   los dos servicios no comparten disco: habría que montar la misma carpeta del servidor en
   los dos y arreglar permisos a mano.
3. **Archivo en un volumen de la API, con copia en Redis para el worker.** *(elegido)* El
   archivo es la verdad y sólo la API lo toca. La API publica una copia cifrada en Redis,
   que es de donde lee el worker. Si Redis se vacía, la API la vuelve a publicar.

Diego eligió archivo en volumen (camino 2 o 3) frente a Redis. Entre 2 y 3 la elección es
mía: el 3 pide montar un solo volumen, en un solo servicio.

## Diseño

### Proveedores

| Proveedor | URL | Formato |
|---|---|---|
| OpenRouter | `https://openrouter.ai/api/v1` (fija) | OpenAI |
| OpenAI | `https://api.openai.com/v1` (fija) | OpenAI |
| Anthropic | la del SDK oficial (fija) | Anthropic |
| Otro compatible | la escribe el operador | OpenAI |

- Los tres formatos OpenAI usan el `LLMClient` que ya existe, sin cambios de comportamiento.
- Anthropic usa un cliente nuevo, en un archivo aparte, hecho con el **SDK oficial**
  (`anthropic`, dependencia nueva). Ofrece la misma función `complete(system, user) -> str`.
  - No manda `temperature` (los modelos actuales la rechazan) ni relleno de respuesta.
  - Pide JSON por el texto del sistema, que ya lo pide; el lector de JSON que ya existe
    tolera texto alrededor. `max_tokens` 16000, sin streaming.
  - Si el modelo se niega a responder (`stop_reason: "refusal"`), el error lo dice con
    claridad en vez de «respuesta inválida».
  - Modelo sugerido en la pantalla al elegir Anthropic: `claude-opus-5-5`.
- «Otro compatible» exige `https://`, sin usuario ni clave en la URL, y pasa por la misma
  validación contra direcciones internas que usa el scraper (`resolve_and_validate`).
- **Excepción: la URL que ya está en `LLM_API_BASE_URL` se acepta siempre**, aunque sea
  `http://` o de la red interna (un Ollama o un gateway propio). Quien administra el
  servidor ya la eligió; desde la pantalla se le puede cambiar el modelo, pero no apuntar a
  otra dirección interna. Con `ALLOW_PRIVATE_TARGETS` (sólo para desarrollo y pruebas) la
  validación queda apagada, como en el resto de la app.
- Una configuración por entorno sigue valiendo y se interpreta como «otro compatible» (o
  como OpenRouter/OpenAI si la URL coincide). Se agrega `LLM_PROVIDER=anthropic` para
  quien quiera usar Anthropic sólo con variables de entorno.

### Dónde se guarda

- Carpeta de datos: variable `DATA_DIR`, por defecto `/data`. La imagen la crea con dueño
  `fisher`. Archivo: `DATA_DIR/ajustes.json`, permisos 600, escrito de forma atómica
  (archivo temporal + renombrar).
- Contenido: proveedor, URL, modelo, la clave **cifrada**, y cuándo y quién lo cambió (el
  rol y el identificador de sesión que ya usa la app; nunca datos personales).
- Cifrado: Fernet, con una clave derivada de `SECRET_KEY` (HKDF, con un contexto propio
  para no reusar la clave de firma tal cual). `cryptography` ya es dependencia.
- **La clave del entorno no se copia.** Si se guarda sin escribir una clave y el proveedor
  y la URL coinciden con los del entorno, el archivo guarda sólo proveedor, URL y modelo, y
  la clave se sigue leyendo de `LLM_API_KEY`. Es el caso «cambiar sólo el modelo».
- Si `SECRET_KEY` no está definida (hoy la app inventa una por proceso), **no se puede
  guardar una clave** desde la pantalla: el error explica que hace falta una `SECRET_KEY`
  fija. Guardar sin clave (el caso de arriba) sí se puede.
- Si el archivo no existe, está roto o la clave no se puede descifrar (cambió
  `SECRET_KEY`): se registra un aviso sin datos sensibles y se usa el entorno. La pantalla
  avisa «la clave guardada ya no se puede leer; cargala de nuevo».
- Si `DATA_DIR` no es un volumen montado, se puede guardar igual, pero la pantalla avisa
  que se va a perder al redesplegar y cómo montar el volumen.

### Cómo llega a cada parte

- **Configuración vigente** = la del archivo si existe y se puede leer; si no, la del
  entorno; si no, ninguna (la IA queda apagada, como hoy).
- **API (agente):** resuelve la configuración vigente al abrir cada sesión. Un cambio vale
  para la próxima sesión; las que están corriendo siguen con lo que tenían.
- **Worker (extracción):** lee una copia de Redis (`fisherboy:ajustes:ia`, con la clave
  cifrada igual que en el archivo). La API la publica al arrancar, al guardar, al borrar y
  cada vez que encola un trabajo si falta. El worker la resuelve **por trabajo**, no una
  vez al arrancar: hoy arma el cliente al inicio, y eso cambia. Si en Redis no hay copia,
  el worker usa el entorno.
- Para descifrar la copia, el worker necesita la misma `SECRET_KEY` que la API (hoy no la
  usa: pasa a ser requisito y se documenta). Si hay copia con clave y **no la puede
  descifrar**, el trabajo que pide IA **falla con un error claro**; no cae al entorno en
  silencio, porque eso mandaría el contenido a un proveedor distinto del que muestra la
  pantalla. El worker deja además una marca en Redis y la pantalla la muestra como aviso.
- Sin Redis disponible, guardar funciona igual y el agente lo toma; la pantalla avisa que
  el worker no se va a enterar.

### API (todas exigen rol `dios`; cualquier otro, con o sin sesión, recibe 403)

- `GET /api/ajustes/ia` → `{origen: "pantalla" | "entorno" | "ninguno", proveedor,
  base_url, modelo, clave: {configurada: bool, termina_en: "…c8"}, volumen: bool,
  avisos: [...]}`. Nunca devuelve la clave ni su versión cifrada. `termina_en` son los
  últimos 4 caracteres, y sólo si la clave tiene 20 o más.
- `PUT /api/ajustes/ia` con `{proveedor, base_url?, modelo, clave?}`. Sin `clave` se
  conserva la que ya valía (la guardada, o la del entorno sin copiarla) **sólo si no cambió
  el proveedor ni la URL**; si cambiaron, la clave es obligatoria (para que una clave no
  termine viajando a otro destino). `clave.origen` en el `GET` dice de dónde sale:
  `"pantalla"` o `"entorno"`.
- `DELETE /api/ajustes/ia` → borra el archivo y la copia de Redis: se vuelve al entorno.
- `POST /api/ajustes/ia/probar` con el mismo cuerpo que `PUT` (o vacío, para probar lo
  vigente) → hace un pedido mínimo y devuelve `{ok, ms, detalle}`. No guarda nada. El
  detalle de un fallo dice el código HTTP y un motivo corto, nunca la clave ni el cuerpo
  crudo de la respuesta. Con límite de frecuencia, como el login.
- `/api/me` suma `ia: bool` (si hay un modelo configurado), para que la pantalla sepa.
- Cada cambio deja una línea en el log: quién (rol), qué proveedor y modelo. Sin clave.

### Pantalla

- Entrada nueva «Modelo de IA» en el menú donde está «Acerca de», visible sólo para `dios`.
  Abre un modal con el mismo estilo que los que ya hay.
- Arriba, el estado: «Usando lo configurado acá» / «Usando las variables del servidor» /
  «Sin modelo de IA», con proveedor y modelo.
- Campos: proveedor (lista), URL (sólo editable en «otro compatible»), modelo (texto, con
  la sugerencia del proveedor), clave (campo de clave, vacío; debajo dice «configurada,
  termina en …c8» si hay una).
- Botones: «Probar», «Guardar» y «Volver a lo del servidor» (pide confirmación).
- Los avisos (sin volumen, clave ilegible, sin `SECRET_KEY`, sin Redis) se muestran en el
  mismo modal.
- Textos en los 7 idiomas de la interfaz.

### Despliegue

- `Dockerfile`: crea `/data` con dueño `fisher`.
- Los compose montan un volumen nombrado en `/data`, sólo en la API.
- `docs/DEPLOY.md`: el paso para montar el volumen en el hosting, qué pasa si no se monta,
  y que el worker necesita la misma `SECRET_KEY` que la API.
- En el compose de integración la API no recibe `SECRET_KEY`; ahí tampoco hay interfaz, así
  que no se toca.
- `.env.example`: `DATA_DIR` y `LLM_PROVIDER`.

## Pruebas

- Guardado: ida y vuelta cifrada; el archivo en disco no contiene la clave; archivo roto y
  `SECRET_KEY` cambiada vuelven al entorno sin romper; sin `SECRET_KEY` no se guarda.
- API: sin sesión, `humano` y `angel` reciben 403; ninguna respuesta contiene la clave;
  cambiar proveedor o URL sin clave se rechaza; guardar sólo el modelo sobre una
  configuración del entorno no copia la clave al archivo; `DELETE` vuelve al entorno.
- URL: `http://`, usuario en la URL y direcciones internas se rechazan, salvo la que ya
  está en `LLM_API_BASE_URL`.
- Clientes: los dos contra servidores de mentira locales. El de Anthropic se prueba con el
  transporte del SDK reemplazado: forma del pedido, respuesta normal, negativa, error HTTP.
- Worker: toma el cambio en el trabajo siguiente sin reiniciar; sin copia en Redis usa el
  entorno; con una copia que no puede descifrar, el trabajo con IA falla con un error claro
  y queda la marca para la pantalla.
- Ninguna prueba sale a internet ni usa claves reales.

## Lo que queda para quien lo construye

- Nombres de módulos y funciones internas, y el texto exacto de los mensajes.
- Los detalles del pedido a Anthropic que el SDK fija (versión, cabeceras) y si conviene
  activar el reintento automático ante negativas que ofrece el SDK; se decide leyendo la
  documentación vigente del SDK al escribir el plan.
- El pedido exacto de «Probar» (algo mínimo, del estilo «respondé `{"ok": true}`»).

## Cambios después de la revisión de la rama

Una revisión independiente del código encontró casos que este diseño no cubría. Lo que
cambió respecto de lo escrito arriba:

- **La copia en Redis se alinea, no sólo se repone.** Regla: hay copia si y sólo si la API
  está usando lo del archivo. Se alinea al guardar, al borrar, antes de encolar un trabajo
  (por REST y por MCP) y al abrir la pantalla. No se hace al arrancar la API: no hace falta
  (todo trabajo pasa por un encolado) y evitaría demorar el arranque si Redis no responde.
  Cubre: guardar o borrar con Redis caído, archivo perdido por falta de volumen, y
  `SECRET_KEY` cambiada en la API (la API cae al entorno y el worker también).
- **La clave se cifra junto con su destino** (proveedor y dirección). Cambiar el destino en
  el archivo o en Redis deja la clave ilegible en vez de mandarla a otro lado. Un proveedor
  fijo usa siempre su dirección, diga lo que diga el texto guardado.
- **Si el worker no puede leer Redis al buscar la copia, el trabajo con IA falla** en vez de
  usar el entorno: no se sabe qué eligió la persona.
- **El aviso `worker_no_lee` se apaga** en el primer trabajo que el worker resuelve bien.
- **«Probar» espera 30 segundos y no reintenta**, para no dejar la pantalla colgada.
- **La dirección de Anthropic va fija en el código**; no se toma de `ANTHROPIC_BASE_URL`.
- La URL del entorno se acepta aunque el entorno no tenga clave. Una URL con espacios y una
  clave con caracteres que no caben en una cabecera se rechazan al guardar.
- El campo de la clave usa `autocomplete="new-password"` (los navegadores ignoran `off`).

Queda sin hacer, a propósito: volver a validar la dirección «otro compatible» en cada uso
(hoy se valida al guardar; se exige `https` y sólo el administrador puede configurarla) y
usar streaming en el cliente de Anthropic para respuestas que tarden más de dos minutos.
