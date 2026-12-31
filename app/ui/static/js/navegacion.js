/* Navegación: el menú lateral, las vistas y la ruta (location.hash). */

// Cada vista: su grupo del menú, la clave de sus textos (`nav.v.<clave>`, `vista.<clave>.sub`)
// y, si no es para todos, quién la ve: `solo` un rol, o `puede(sesion)`.
// `form: true` = es una cara del formulario de scraping (las cinco comparten una sección).
// `menu: "usuario"` = no está en el menú lateral: se llega desde el menú de usuario (o un enlace).
const VISTA_INICIAL = "una-pagina";
const VISTAS = {
  "una-pagina": { grupo: "scrapear", clave: "unaPagina", form: true },
  "rastrear": { grupo: "scrapear", clave: "rastrear", form: true, puede: (s) => !!(s.caps.crawl || s.caps.paginate || s.caps.tarantula) },
  "redes": { grupo: "scrapear", clave: "redes", form: true },
  "video-y-audio": { grupo: "scrapear", clave: "video", form: true, puede: (s) => !!s.media },
  "lote": { grupo: "scrapear", clave: "lote", form: true, puede: (s) => s.lotes > 0 },
  "programados": { grupo: "scrapear", clave: "programados", puede: (s) => s.programar > 0 },
  "historial": { grupo: "scrapear", clave: "historial", puede: (s) => !!s.historial },
  "en-vivo": { grupo: "agente", clave: "enVivo", puede: (s) => !!s.caps.capture },
  "recetas": { grupo: "agente", clave: "recetas", puede: (s) => !!s.caps.capture },
  "sesiones": { grupo: "agente", clave: "sesiones", puede: (s) => !!s.caps.capture },
  "modelo-de-ia": { grupo: "sistema", clave: "ia", solo: "dios" },
  "navegador-en-la-nube": { grupo: "sistema", clave: "nube", solo: "dios" },
  "novedades": { grupo: "sistema", clave: "novedades" },
  "extension": { grupo: "cuenta", clave: "extension", menu: "usuario", puede: (s) => !!s.caps.extension },
  "vincular": { grupo: "cuenta", clave: "vincular", menu: "usuario", puede: (s) => !!s.caps.extension },
};
// El texto del botón de enviar (al lado de la dirección), según la vista del formulario: sin
// lugar para textos largos, dice «Buscar» salvo donde confunde. «Lote» tiene su propio botón.
const ENVIAR = { "rastrear": "enviar.rastrear" };

let SESION = null;        // { rol, caps, media, historial, lotes, programar, programarFalta, agente, agenteAbierto } — lo que dijo /api/me. null = todavía no se sabe.
let vistaVisible = null;
let ultimaDeForm = VISTA_INICIAL;   // adónde llevan las opciones avanzadas desde una vista sin formulario
const ganchos = { entrar: {}, salir: {}, parametros: {} };

function alEntrar(id, fn) { (ganchos.entrar[id] = ganchos.entrar[id] || []).push(fn); }
function alSalir(id, fn) { (ganchos.salir[id] = ganchos.salir[id] || []).push(fn); }
// Cada vez que la ruta lleva a esta vista, con lo que trae después del `?` (vacío si nada).
function alParametros(id, fn) { (ganchos.parametros[id] = ganchos.parametros[id] || []).push(fn); }
function vistaActual() { return vistaVisible || VISTA_INICIAL; }
function etiquetaEnviar() { return T(ENVIAR[vistaActual()] || "url.buscar"); }
// En pantallas angostas el botón queda sólo con el icono: el texto va también como nombre.
function rotularEnviar(txt) {
  document.getElementById("btn-label").textContent = btn.title = txt;
  btn.setAttribute("aria-label", txt);
}

function vistaPermitida(id) {
  const v = VISTAS[id];
  if (!v) return false;
  if (!v.solo && !v.puede) return true;
  if (!SESION) return false;
  return v.solo ? SESION.rol === v.solo : !!v.puede(SESION);
}

// La ruta es `#/<vista>` o `#/<vista>?<parámetros>`: la vista es lo de antes del `?`.
function vistaDelHash() {
  const m = /^#\/([\w-]+)(?:\?.*)?$/.exec(location.hash);
  return m ? m[1] : "";
}
function parametrosDelHash() {
  const i = location.hash.indexOf("?");
  return new URLSearchParams(i < 0 ? "" : location.hash.slice(i + 1));
}

// Cambia de vista por la ruta, así el botón Atrás y los enlaces directos funcionan.
// La vista cambia en el momento (no espera al evento `hashchange`), para que quien llama
// pueda seguir con lo suyo ya parado en la vista nueva.
function irA(id) {
  if (vistaDelHash() !== id) location.hash = "#/" + id;
  aplicarRuta();
}

function pintarMenu() {
  const actual = vistaActual();
  let grupo = null, visibles = 0;
  const cerrarGrupo = () => { if (grupo) grupo.classList.toggle("hidden", !visibles); };
  [...document.getElementById("nav").children].forEach((el) => {
    if (el.classList.contains("nav-g")) { cerrarGrupo(); grupo = el; visibles = 0; return; }
    const id = el.dataset.vista;
    if (!VISTAS[id]) return;
    const ve = vistaPermitida(id);
    el.classList.toggle("hidden", !ve);
    el.classList.toggle("active", id === actual);
    if (id === actual) el.setAttribute("aria-current", "page"); else el.removeAttribute("aria-current");
    el.title = T("nav.v." + VISTAS[id].clave);     // con el menú plegado sólo queda el icono
    if (ve) visibles++;
  });
  cerrarGrupo();                                   // un grupo sin ítems visibles no muestra su título
  const ext = document.getElementById("extBtn");   // la extensión va en el menú de usuario
  if (ext) ext.classList.toggle("hidden", !vistaPermitida("extension"));
}

function pintarCabecera() {
  const v = VISTAS[vistaActual()];
  const nombre = T("nav.v." + v.clave);
  document.getElementById("crumb").textContent = T("nav.g." + v.grupo) + " / " + nombre;
  document.getElementById("vista-tit").textContent = nombre;
  document.getElementById("vista-sub").textContent = T("vista." + v.clave + ".sub");
  if (!btn.disabled) rotularEnviar(etiquetaEnviar());
}

function mostrarVista(id) {
  const anterior = vistaVisible;
  if (anterior === id) { pintarMenu(); return; }
  if (anterior) (ganchos.salir[anterior] || []).forEach((f) => f(id));
  vistaVisible = id;
  if (VISTAS[id].form) ultimaDeForm = id;
  const esta = (lista) => lista.split(" ").includes(id);
  document.querySelectorAll("section.vista").forEach((s) => s.classList.toggle("hidden", !esta(s.dataset.vistas)));
  document.querySelectorAll("[data-solo-vista]").forEach((el) => el.classList.toggle("hidden", !esta(el.dataset.soloVista)));
  document.querySelectorAll("[data-oculto-en]").forEach((el) => el.classList.toggle("hidden", esta(el.dataset.ocultoEn)));
  // El panel de opciones avanzadas sólo acompaña al formulario de scraping.
  document.documentElement.toggleAttribute("data-vista-form", !!VISTAS[id].form);
  cerrarAvanzadasMovil();
  pintarAvanzadas();
  pintarCabecera();
  pintarMenu();
  (ganchos.entrar[id] || []).forEach((f) => f(anterior));
  cerrarNavMovil();
  if (anterior) window.scrollTo(0, 0);
}

// Decide qué mostrar según la ruta. Una vista que no existe, o que este rol no puede ver,
// lleva a la inicial. Mientras no se sabe quién entró no se decide nada: se muestra la inicial
// sin tocar la ruta, y cuando llega /api/me se vuelve a mirar.
function aplicarRuta() {
  const pedida = vistaDelHash();
  if (VISTAS[pedida] && vistaPermitida(pedida)) {
    mostrarVista(pedida);
    const ps = parametrosDelHash();
    (ganchos.parametros[pedida] || []).forEach((f) => f(ps));
    return;
  }
  if (!(VISTAS[pedida] && !SESION)) {
    try { history.replaceState(null, "", "#/" + VISTA_INICIAL); } catch (e) {}
  }
  mostrarVista(VISTA_INICIAL);
}

// La llama la sesión cuando sabe quién entró (o `null` al salir).
function permitirVistas(sesion) {
  SESION = sesion;
  pintarMenu();
  aplicarRuta();
}

/* ---------- el panel: plegado a iconos en escritorio, cajón en pantallas angostas ---------- */
const navBtn = document.getElementById("navBtn");
const navMovil = () => matchMedia("(max-width: 760px)").matches;
function syncNavBtn() {
  const raiz = document.documentElement;
  const abierto = navMovil() ? raiz.getAttribute("data-nav-movil") === "abierto" : raiz.getAttribute("data-nav") !== "min";
  navBtn.setAttribute("aria-expanded", String(abierto));
}
function alternarNav() {
  const raiz = document.documentElement;
  if (navMovil()) {
    if (raiz.getAttribute("data-nav-movil") === "abierto") raiz.removeAttribute("data-nav-movil");
    else { cerrarAvanzadasMovil(); raiz.setAttribute("data-nav-movil", "abierto"); }
  } else {
    const plegar = raiz.getAttribute("data-nav") !== "min";
    if (plegar) raiz.setAttribute("data-nav", "min"); else raiz.removeAttribute("data-nav");
    try { localStorage.setItem("fb-nav", plegar ? "min" : "full"); } catch (e) {}
  }
  syncNavBtn();
}
function cerrarNavMovil() { document.documentElement.removeAttribute("data-nav-movil"); syncNavBtn(); }
// El panel pegajoso y la esquina curva dependen del alto real de la barra superior.
function medirTopbar() {
  const h = document.getElementById("topbar");
  if (h && h.offsetHeight) document.documentElement.style.setProperty("--top-h", h.offsetHeight + "px");
}

/* ---------- las opciones avanzadas: panel a la derecha, cajón en pantallas angostas ---------- */
// En escritorio queda acoplado y corre el formulario (y se recuerda abierto); cuando no hay
// lugar es un cajón sobre la página, que no se recuerda: taparía la pantalla al entrar.
// Se abre desde el menú lateral, que está en todas las vistas; el panel es sólo del formulario.
const advToggle = document.getElementById("adv-toggle");
const advAngosto = () => matchMedia("(max-width: 1180px)").matches;
function avanzadasAbiertas() {
  const raiz = document.documentElement;
  if (!raiz.hasAttribute("data-vista-form")) return false;
  return raiz.getAttribute(advAngosto() ? "data-avanzadas-movil" : "data-avanzadas") === "abierto";
}
function syncAvanzadas() { advToggle.setAttribute("aria-expanded", String(avanzadasAbiertas())); }
function abrirAvanzadas() {
  const raiz = document.documentElement;
  if (advAngosto()) { cerrarNavMovil(); raiz.setAttribute("data-avanzadas-movil", "abierto"); }
  else {
    raiz.setAttribute("data-avanzadas", "abierto");
    try { localStorage.setItem("fb-avanzadas", "abierto"); } catch (e) {}
  }
  syncAvanzadas();
  document.getElementById("adv-cerrar").focus({ preventScroll: true });
}
function cerrarAvanzadasMovil() { document.documentElement.removeAttribute("data-avanzadas-movil"); syncAvanzadas(); }
function cerrarAvanzadas() {
  const raiz = document.documentElement;
  if (advAngosto()) raiz.removeAttribute("data-avanzadas-movil");
  else {
    raiz.removeAttribute("data-avanzadas");
    try { localStorage.setItem("fb-avanzadas", "cerrado"); } catch (e) {}
  }
  syncAvanzadas();
  // En el celular el menú ya se cerró: el foco vuelve al botón que lo abre.
  (navMovil() ? navBtn : advToggle).focus({ preventScroll: true });
}
advToggle.addEventListener("click", () => {
  if (avanzadasAbiertas()) { cerrarAvanzadas(); return; }
  if (!VISTAS[vistaActual()].form) irA(ultimaDeForm);
  abrirAvanzadas();
});
document.getElementById("adv-cerrar").addEventListener("click", cerrarAvanzadas);
document.getElementById("adv-scrim").addEventListener("click", cerrarAvanzadas);

navBtn.addEventListener("click", alternarNav);
document.getElementById("scrim").addEventListener("click", cerrarNavMovil);
window.addEventListener("resize", () => {
  medirTopbar();
  if (!navMovil()) cerrarNavMovil(); else syncNavBtn();
  if (!advAngosto()) cerrarAvanzadasMovil(); else syncAvanzadas();
});
window.addEventListener("keydown", (e) => {
  if (e.key !== "Escape") return;
  const raiz = document.documentElement;
  if (raiz.getAttribute("data-nav-movil") === "abierto") cerrarNavMovil();
  // El cajón de avanzadas se cierra con Escape salvo que haya una ventana encima.
  else if (raiz.getAttribute("data-avanzadas-movil") === "abierto" && !document.querySelector(".modal-back:not(.hidden)")) cerrarAvanzadas();
});
window.addEventListener("hashchange", aplicarRuta);

// «Una página» con `?url=`: la precarga (la usa «Abrir en Fisherboy» de la extensión). Sólo
// una dirección web; después la ruta vuelve a quedar sin parámetros.
alParametros("una-pagina", (ps) => {
  const url = (ps.get("url") || "").trim();
  if (!ps.has("url")) return;
  const campo = document.getElementById("url");
  if (campo && /^https?:\/\/\S+$/i.test(url) && url.length <= 2000) {
    campo.value = url;
    campo.dispatchEvent(new Event("input", { bubbles: true }));
  }
  try { history.replaceState(null, "", "#/una-pagina"); } catch (e) {}
});
medirTopbar();
syncNavBtn();
syncAvanzadas();
