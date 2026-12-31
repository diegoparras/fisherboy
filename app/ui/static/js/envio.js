/* Envío del formulario: arma el trabajo según la vista y lo sigue hasta que termina. */

/* ---------- lo propio de cada vista del formulario ---------- */
// En «Redes sociales» la sesión es lo primero que hace falta: su campo se muda al bloque de
// la vista, y al salir vuelve a las opciones avanzadas. Es el mismo campo, no una copia.
alEntrar("redes", () => document.getElementById("sesion-en-redes").appendChild(document.getElementById("bloque-sesion")));
alSalir("redes", () => document.getElementById("sesion-casa").appendChild(document.getElementById("bloque-sesion")));

// «Rastrear» sin profundidad ni paginado sería una sola página: la primera vez arranca en 1 nivel.
let rastrearVisto = false;
alEntrar("rastrear", () => {
  if (rastrearVisto) return;
  rastrearVisto = true;
  const sp = form.spider;
  if (sp.value === "0" && !sp.disabled && !form.paginate.checked && !form.tarantula.checked) sp.value = "1";
});

// El aviso de «Video y audio» (dirección no reconocida, o nada para bajar con este rol).
const mediaAvisoEl = document.getElementById("media-aviso");
function mediaAviso(txt) {
  mediaAvisoEl.textContent = txt || "";
  mediaAvisoEl.classList.toggle("hidden", !txt);
}
alEntrar("video-y-audio", () => mediaAviso(""));

// El aviso de «volver a lanzar» (historial): qué se cargó y qué secretos hay que poner de nuevo.
const relanzarAvisoEl = document.getElementById("relanzar-aviso");
function avisoRelanzar(txt) {
  relanzarAvisoEl.textContent = txt || "";
  relanzarAvisoEl.classList.toggle("hidden", !txt);
}
form.url.addEventListener("input", () => mediaAviso(""));

/* ---------- cuántas opciones avanzadas hay cargadas ---------- */
// Con el panel cerrado no se ven: el ítem del menú lleva la cuenta. Sólo cuenta lo que el panel
// muestra en esta vista (en «Redes» la sesión está en la pantalla; en «Video y audio» no hay
// acciones ni captura).
function contarAvanzadas() {
  const vista = vistaActual(), video = vista === "video-y-audio";
  let n = 0;
  if (form.tier.value !== "") n++;
  if (proxyCanonical()) n++;
  if (form.cookies.value.trim() || cookiesBrowser) n++;
  if (form.captcha_api_url.value.trim() && form.captcha_api_key.value.trim()) n++;
  if (!video && actsEl && actsEl.value.trim()) n++;
  if (vista !== "redes" && form.session.value.trim()) n++;
  if (!video && form.capture_api.checked) n++;
  return n;
}
function pintarAvanzadas() {
  const el = document.getElementById("adv-cuenta");
  if (!el || typeof form === "undefined") return;
  const n = contarAvanzadas();
  el.textContent = n;
  el.title = T("vista.avanzadasN", { n });
  el.classList.toggle("hidden", !n);
}
// Varias opciones se cargan con botones (proxy guardado, cookies del navegador, acciones
// prearmadas) que no disparan `input`: se vuelve a contar después de cualquier clic del panel.
["input", "change", "click"].forEach((ev) =>
  document.getElementById("adv-panel").addEventListener(ev, () => setTimeout(pintarAvanzadas, 0)));
form.session.addEventListener("input", pintarAvanzadas);      // en «Redes» el campo está fuera del panel

/* ---------- enviar ---------- */
form.addEventListener("submit", (ev) => {
  ev.preventDefault();
  avisoRelanzar("");
  // En «Lote» no hay una dirección sino una lista: un Enter en un campo lanza el lote.
  if (vistaActual() === "lote") { window.lanzarLote(); return; }
  const media = detectMedia(form.url.value.trim());
  if (vistaActual() === "video-y-audio") {
    // Acá no se scrapea: o hay algo para bajar de esa dirección, o se dice por qué no.
    if (!media) { mediaAviso(T("media.v.noReconocida")); return; }
    const hay = (media.isVideo && VIDEO_DL) || (media.isGallery && GALLERY_DL) ||
      (media.comments && COMMENTS_DL) || (media.igKind && IG_DATA);
    if (!hay) { mediaAviso(T("media.v.noDisponible")); return; }
    mediaAviso("");
    openMediaModal(media);
    return;
  }
  // En «Una página» una dirección de video o galería ofrece bajarla. En «Rastrear» y «Redes»
  // ya se dijo qué se quiere: va derecho al trabajo.
  if (vistaActual() === "una-pagina" && media && ((media.isVideo && VIDEO_DL) || (media.isGallery && GALLERY_DL))) {
    openMediaModal(media);
    return;
  }
  runScrape();
});

// El cuerpo de POST /api/jobs según la vista. Las opciones de OTRA vista no viajan aunque
// hayan quedado marcadas: el recorrido sólo sale de «Rastrear» y las redes sólo de «Redes».
// Devuelve { trabajo } o, si las acciones están mal escritas, { error }.
function armarTrabajo(vista) {
  const payload = {
    url: form.url.value.trim(),
    privacy_mode: form.privacy_mode.value,
    output_format: form.output_format.value,
  };
  if (form.tier.value === "sinjs") { if (vista !== "redes") payload.sin_js = true; }   // las redes lo necesitan
  else if (form.tier.value !== "") payload.tier_hint = parseInt(form.tier.value, 10);
  const pxUrl = proxyCanonical();
  if (pxUrl) payload.proxy = pxUrl;
  if (form.captcha_api_url.value.trim() && form.captcha_api_key.value.trim()) {
    payload.captcha_api_url = form.captcha_api_url.value.trim();
    payload.captcha_api_key = form.captcha_api_key.value.trim();
  }
  if (form.cookies.value.trim()) payload.cookies = form.cookies.value.trim();
  if (cookiesBrowser) payload.cookies_browser = cookiesBrowser;
  // Acciones de browser: se validan ANTES de encolar (un JSON roto no debe llegar al server).
  if (actsEl && actsEl.value.trim()) {
    const r = actsParse(actsEl.value);
    if (!r.ok) return { error: r.err };
    if (r.list.length) payload.actions = r.list;
  }
  const sessEl = document.getElementById("session");
  if (sessEl && sessEl.value.trim()) payload.session = sessEl.value.trim();
  if (form.capture_api.checked) payload.capture_api = true;
  if (vista === "redes") {
    payload.social = true;
    payload.max_posts = parseInt(form.max_posts.value, 10) || 100;
  }
  if (vista === "rastrear") {
    if (form.paginate.checked) {
      payload.paginate = true;
      payload.max_pages = parseInt(form.max_pages.value, 10) || 10;
    }
    if (form.tarantula.checked) {
      payload.tarantula = true;
      payload.crawl_depth = parseInt(form.spider.value, 10) || 1;
      payload.max_pages = parseInt(form.max_pages.value, 10) || 10;
    } else if (form.spider.value !== "0") {
      payload.crawl_depth = parseInt(form.spider.value, 10);
      payload.max_pages = parseInt(form.max_pages.value, 10) || 50;
    }
    if (payload.crawl_depth && form.crawl_scope.value === "path") payload.crawl_scope = "path";
  }
  return { trabajo: payload };
}

// Lo inverso de `armarTrabajo`: carga en el formulario un pedido guardado en el historial.
// Los secretos (proxy, cookies, claves) no se guardan: esos campos quedan VACÍOS, para que
// las cookies o el proxy que habían quedado cargados para otro sitio no viajen a este.
function vaciarSecretos() {
  ["proxy", "px-host", "px-port", "px-user", "px-pass"].forEach((id) => { document.getElementById(id).value = ""; });
  updateProxyChip();
  form.captcha_api_url.value = "";
  form.captcha_api_key.value = "";
  form.cookies.value = "";
  cookiesBrowser = null;
  document.querySelectorAll(".mini-btn.bc").forEach((b) => b.classList.remove("on"));
  document.getElementById("bc-sel").textContent = "";
}
function cargarPedido(p) {
  // Un valor que el rol no puede usar (opción deshabilitada o inexistente) no se elige.
  const elegir = (sel, valor, porDefecto) => {
    const o = [...sel.options].find((x) => x.value === String(valor) && !x.disabled);
    sel.value = o ? o.value : porDefecto;
  };
  const marcar = (caja, si) => { caja.checked = !!si && !caja.disabled; };
  form.url.value = p.url || "";
  form.url.dispatchEvent(new Event("input"));
  if (p.archivada) buscarCopias(p.url);       // era la lectura de una copia: se ofrece de nuevo
  vaciarSecretos();
  if (/^proton:/.test(p.proxy || "")) { form.proxy.value = p.proxy; updateProxyChip(); }   // no es un secreto
  elegir(form.privacy_mode, p.privacy_mode, form.privacy_mode.value);
  elegir(form.output_format, p.output_format, "markdown");
  elegir(form.tier, p.sin_js ? "sinjs" : p.tier_hint != null ? p.tier_hint : "", "");
  form.session.value = p.session || "";
  marcar(form.capture_api, p.capture_api);
  if (actsEl) {
    actsEl.value = Array.isArray(p.actions) && p.actions.length ? JSON.stringify(p.actions, null, 2) : "";
    actsCheck();
  }
  form.max_posts.value = p.max_posts || 100;
  marcar(form.paginate, p.paginate);
  marcar(form.tarantula, p.tarantula);
  elegir(form.spider, p.crawl_depth || 0, "0");
  form.max_pages.value = p.max_pages || 10;
  elegir(form.crawl_scope, p.crawl_scope || "domain", "domain");
  [form.privacy_mode, form.output_format].forEach((s) => s.dispatchEvent(new Event("change")));
  mediaAviso("");
  pintarAvanzadas();
  if (window.cookiesTraducir) window.cookiesTraducir();      // la sesión elegida pudo cambiar
}

// El botón de borrar aparece cuando hay algo escrito. Vacía el campo como si lo hubiera hecho
// la persona (`input`), así se entera todo lo que mira la dirección.
const urlBorrar = document.getElementById("url-borrar");
function pintarUrlBorrar() { urlBorrar.classList.toggle("hidden", !form.url.value); }
form.url.addEventListener("input", pintarUrlBorrar);
urlBorrar.addEventListener("click", () => {
  form.url.value = "";
  form.url.dispatchEvent(new Event("input"));
  form.url.focus();
});
pintarUrlBorrar();

// `copia`: { url } para leer la copia archivada de esa página en lugar del original.
async function runScrape(copia) {
  let armado = armarTrabajo(vistaActual());
  if (copia && !armado.error) {
    // La copia es pública y de una sola página: cookies, sesión y acciones no van.
    const { privacy_mode, output_format, proxy } = armado.trabajo;
    armado = { trabajo: { url: copia.url, privacy_mode, output_format, archivada: true, ...(proxy ? { proxy } : {}) } };
  }
  if (armado.error) { showError(armado.error, "Revisá las acciones"); return; }
  if (polling) clearInterval(polling);
  siguiendo = null;
  trabajando(true);
  cancelando(false);
  cancelarBtn.classList.add("hidden");
  wrap.classList.remove("hidden");
  pill.innerHTML = statusPill("pendiente");
  jobChip.textContent = "";
  metaEl.innerHTML = "";
  bodyEl.innerHTML = `<div class="placeholder">Encolando job…</div>`;

  try {
    const r = await fetch("/api/jobs", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(armado.trabajo),
    });
    const data = await r.json();
    if (!r.ok) throw new Error(data.detail || "el gateway rechazó el job");
    jobChip.textContent = data.job_id.slice(0, 12) + "…";
    bodyEl.innerHTML = `<div class="placeholder">Job en cola. Esperando al worker…</div>`;
    siguiendo = data.job_id;
    polling = setInterval(() => poll(data.job_id), 1200);
    poll(data.job_id);
  } catch (e) {
    trabajando(false);
    pill.innerHTML = statusPill("error");
    bodyEl.innerHTML = `<div class="err-box">${escapeHtml(e.message)}</div>`;
  }
}
