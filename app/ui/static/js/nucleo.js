/* Lo que usa todo el resto: referencias, tema, menú de usuario, novedades, textos. */

const form = document.getElementById("job-form");
const wrap = document.getElementById("result-wrap");
const pill = document.getElementById("pill-status");
const jobChip = document.getElementById("job-chip");
const metaEl = document.getElementById("meta");
const bodyEl = document.getElementById("result-body");
const btn = document.getElementById("submit-btn");
const roleBadge = document.getElementById("roleBadge");
// Mientras corre un trabajo no se manda otro: valen los dos botones, el de la barra y el de abajo.
function trabajando(si) {
  btn.disabled = document.getElementById("url-buscar").disabled = si;
  document.getElementById("btn-label").textContent = si ? T("form.submitting") : etiquetaEnviar();
}
let polling = null;
let CAPS = null;
let DLMODE = "both";   // FILE_DOWNLOAD_MODE: both|direct|proxy|off (lo dice /api/me)
let VIDEO_DL = false;  // ¿hay yt-dlp + rol con permiso? → botón "Descargar video" en embeds
let FFMPEG_OK = false; // ¿hay ffmpeg en el server? → HD real + mp3 (si no, 360p y audio nativo)
let GALLERY_DL = false; // ¿hay gallery-dl + rol con permiso? → botón "Descargar galería"
let IG_DATA = false;    // ¿hay instaloader + IG_SESSIONID + dios? → datos de Instagram
let COMMENTS_DL = false; // ¿rol con permiso? → comentarios (Reddit/YouTube/X/TikTok)
let HISTORIAL = false;   // ¿tiene historial? (lo tiene quien es dueño de lo que scrapea)
let LOTES = 0;           // cuántas direcciones admite un lote para este rol (0 = no tiene lotes)
let PROGRAMAR = 0;       // cuántos programados admite este rol (0 = no programa)
let PROGRAMAR_FALTA = null;   // qué le falta al servidor para programar: "clave", "almacen" o null
let AGENTE = false;         // si el agente está prendido en este servidor (AGENT_ALLOWED_DOMAINS)
let AGENTE_ABIERTO = false;  // AGENT_ALLOWED_DOMAINS=*: cada sesión tiene que decir sus dominios

/* ---------- tema (íconos SVG, claro por defecto · ecosistema) ---------- */
const themeBtn = document.getElementById("themeBtn");
const ICO_MOON = `<svg class="ico" viewBox="0 0 24 24"><path d="M21 12.8A9 9 0 1 1 11.2 3 7 7 0 0 0 21 12.8z"/></svg>`;
const ICO_SUN = `<svg class="ico" viewBox="0 0 24 24"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M2 12h2M20 12h2M5 5l1.4 1.4M17.6 17.6 19 19M19 5l-1.4 1.4M6.4 17.6 5 19"/></svg>`;
function applyTheme(t) {
  document.documentElement.setAttribute("data-theme", t);
  const ti = document.getElementById("themeIcon");
  if (ti) ti.innerHTML = t === "dark" ? ICO_SUN : ICO_MOON;
  try { localStorage.setItem("fb-theme", t); } catch (e) {}
}
themeBtn.addEventListener("click", () => {
  const cur = document.documentElement.getAttribute("data-theme");
  applyTheme(cur === "dark" ? "light" : "dark");
});

/* ---------- menú kebab (abrir/cerrar + acciones) ---------- */
const menuBtn = document.getElementById("menuBtn");
const headerMenu = document.getElementById("headerMenu");
function closeMenu() { headerMenu.classList.add("hidden"); menuBtn.setAttribute("aria-expanded", "false"); }
menuBtn.addEventListener("click", (e) => {
  e.stopPropagation();
  const open = headerMenu.classList.toggle("hidden") === false;
  menuBtn.setAttribute("aria-expanded", String(open));
});
document.addEventListener("click", (e) => {
  if (!headerMenu.classList.contains("hidden") && !headerMenu.contains(e.target) && e.target !== menuBtn) closeMenu();
});
window.addEventListener("keydown", (e) => { if (e.key === "Escape" && !headerMenu.classList.contains("hidden")) closeMenu(); });
// Acerca de → modal.
const aboutModal = document.getElementById("aboutModal");
function closeAbout() { aboutModal.classList.add("hidden"); }
document.getElementById("aboutBtn").addEventListener("click", () => { closeMenu(); aboutModal.classList.remove("hidden"); });
document.getElementById("about-close").addEventListener("click", closeAbout);
aboutModal.addEventListener("click", (e) => { if (e.target === aboutModal) closeAbout(); });
window.addEventListener("keydown", (e) => { if (e.key === "Escape" && !aboutModal.classList.contains("hidden")) closeAbout(); });
try { applyTheme(localStorage.getItem("fb-theme") || "light"); } catch (e) { applyTheme("light"); }

/* ---------- Novedades: qué cambió en cada versión (sale del CHANGELOG.md) ---------- */
// Se avisa UNA vez por navegador después de cada actualización, con esta ventana:
// localStorage guarda la última versión vista. Las notas vienen de /api/novedades (misma
// sesión que el resto). La lista completa es la vista «Novedades» (ajustes.js).
const NOV_KEY = "fb-version-vista";
const novModal = document.getElementById("novModal");
const novT = (k, v) => (window.I18N ? window.I18N.t(k, v) : k);
function novEsc(s) {
  return String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
}
// Primero se escapa TODO el texto; recién después se convierten **negrita** y `código`.
function novMd(s) {
  return novEsc(s).replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>").replace(/`([^`]+)`/g, "<code>$1</code>");
}
function novHtml(versiones) {
  return versiones.map((v) =>
    `<div class="nov-ver"><b>v${novEsc(v.version)}</b>${v.fecha ? `<span>${novEsc(v.fecha)}</span>` : ""}</div>` +
    v.secciones.map((s) => `<div class="nov-sec">${novMd(s.titulo)}</div><ul class="nov-list">${s.items.map((i) => `<li>${novMd(i)}</li>`).join("")}</ul>`).join("")
  ).join("");
}
function verNovedades(r, bajada) {
  document.getElementById("nov-bajada").innerHTML = bajada;
  document.getElementById("nov-body").innerHTML = r.versiones.length
    ? novHtml(r.versiones) : `<p class="nov-vacio">${novEsc(novT("news.empty"))}</p>`;
  novModal.classList.remove("hidden");
  document.getElementById("nov-ok").focus();
}
function closeNov() { novModal.classList.add("hidden"); }
async function novPedir(q) {
  const r = await fetch("/api/novedades" + q);
  if (!r.ok) throw new Error(String(r.status));
  return r.json();
}
async function avisarNovedades() {
  let vista = null; try { vista = localStorage.getItem(NOV_KEY); } catch (e) {}
  let r; try { r = await novPedir(vista ? "?desde=" + encodeURIComponent(vista) : ""); } catch (e) { return; }
  try { localStorage.setItem(NOV_KEY, r.version); } catch (e) {}
  if (vista === r.version || !r.versiones.length) return;
  verNovedades(r, novT("news.updated", { v: novEsc(r.version) }));
}
// «Qué cambió», en Acerca de, lleva a la vista con todas las versiones.
document.getElementById("about-news").addEventListener("click", () => { closeAbout(); irA("novedades"); });
document.getElementById("nov-close").addEventListener("click", closeNov);
document.getElementById("nov-ok").addEventListener("click", closeNov);
novModal.addEventListener("click", (e) => { if (e.target === novModal) closeNov(); });
window.addEventListener("keydown", (e) => { if (e.key === "Escape" && !novModal.classList.contains("hidden")) closeNov(); });

/* ---------- ayuda dinámica (privacidad / salida) ---------- */
const T = (k, v) => (window.I18N ? window.I18N.t(k, v) : k);
const privSel = document.getElementById("privacy_mode");
const outSel = document.getElementById("output_format");
function syncHelps() {
  document.getElementById("privacy-help").textContent = T("priv.help." + privSel.value);
  document.getElementById("output-help").textContent = T("out.help." + outSel.value);
}
privSel.addEventListener("change", syncHelps);
outSel.addEventListener("change", syncHelps);

/* ---------- i18n: poblar selector, aplicar, cambiar de idioma ---------- */
// La versión y el modo, los que informa el servidor (/healthz, ver ping()); hasta que llegan, sin versión.
function syncFooter() {
  const f = document.getElementById("footer-line1");
  if (!f) return;
  const info = window.FB_INFO || {};
  f.innerHTML = T("footer.line1", {
    v: info.version ? "v" + novEsc(info.version) : "",
    modo: novEsc(info.modo || "—"),
    api: '<a href="/docs">' + T("footer.apiLink") + "</a>",
  }).replace(/ {2,}/g, " ");
}
function reapplyI18n() {
  if (!window.I18N) return;
  I18N.apply(document);
  syncHelps();
  syncFooter();
  pintarCabecera();      // migas, título de la vista y texto del botón
  pintarMenu();
  if (window.histTraducir) window.histTraducir();   // los textos de sus filas, antes de repintarlas
  if (window.loteTraducir) window.loteTraducir();
  if (window.progTraducir) window.progTraducir();
  if (window.agenteTraducir) window.agenteTraducir();
  if (window.recetasTraducir) window.recetasTraducir();
  if (window.sesionesTraducir) window.sesionesTraducir();
  if (window.copiasTraducir) window.copiasTraducir();
  if (window.proxiesTraducir) window.proxiesTraducir();
  if (window.cookiesTraducir) window.cookiesTraducir();
  if (window.extensionTraducir) window.extensionTraducir();
  repintarTablas();
  pintarAvanzadas();     // el aviso de cuántas opciones avanzadas hay cargadas
  if (typeof currentSobre !== "undefined" && currentSobre) { try { render(currentSobre); } catch (e) {} }
}
(function initI18n() {
  if (!window.I18N) return;
  const sel = document.getElementById("langsel");
  I18N.LANGS.forEach(l => {
    const o = document.createElement("option");
    o.value = l; o.textContent = I18N.NAMES[l];
    if (l === I18N.lang) o.selected = true;
    sel.appendChild(o);
  });
  sel.addEventListener("change", () => { I18N.setLang(sel.value); reapplyI18n(); });
  I18N.apply(document);
  syncHelps();
  syncFooter();
})();
