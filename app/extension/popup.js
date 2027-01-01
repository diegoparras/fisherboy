// El popup: todo lo que hace la extensión pasa acá, con un clic de la persona.
//
// Habla sólo con SERVIDOR (config.js) y con el token del vínculo. Un 401 quiere decir que el
// vínculo ya no vale (revocado, vencido, otra SECRET_KEY): se borra el token y se vuelve a
// «Vincular».
"use strict";

const T = (clave, huecos) => chrome.i18n.getMessage(clave, huecos) || clave;
const $ = (id) => document.getElementById(id);

const MODOS = {
  directo: () => T("modoDirecto"),
  opaco: () => T("modoOpaco"),
  reversible: () => T("modoReversible"),
};

class Desvinculada extends Error {}

let pestana = null;     // la pestaña sobre la que se trabaja
let estado = null;      // lo que dijo GET /api/extension/estado
let cookiesListas = []; // las del sitio, leídas al tocar «Prestar»

function traducir() {
  document.querySelectorAll("[data-i18n]").forEach((el) => {
    el.textContent = T(el.dataset.i18n);
  });
  document.documentElement.lang = chrome.i18n.getUILanguage() || "es";
}

function mostrar(id, si) {
  $(id).classList.toggle("hidden", !si);
}

function avisar(texto, esError) {
  const el = $("aviso");
  el.textContent = texto || "";
  el.classList.toggle("error", !!esError);
  mostrar("aviso", !!texto);
}

async function token() {
  return (await chrome.storage.local.get("token")).token || "";
}

async function api(ruta, opciones = {}) {
  const t = await token();
  const r = await fetch(SERVIDOR + ruta, {
    ...opciones,
    headers: { "Content-Type": "application/json", Authorization: "Bearer " + t },
  });
  if (r.status === 401) {
    await chrome.storage.local.remove(["token", "vence"]);
    sinVinculo(T("vincularDeNuevo"));
    throw new Desvinculada();
  }
  let datos = null;
  try {
    datos = await r.json();
  } catch (_e) {
    datos = null;
  }
  if (!r.ok) {
    throw new Error((datos && typeof datos.detail === "string" && datos.detail) || ("HTTP " + r.status));
  }
  return datos;
}

function fallo(e) {
  if (e instanceof Desvinculada) return;
  avisar(T("error", [String((e && e.message) || e)]), true);
}

// --------------------------------------------------------------------------- la pestaña
async function pestanaObjetivo() {
  // `popup.html?tab=<id>` fija la pestaña (abrir el popup como página); si no, la activa.
  const fija = new URLSearchParams(location.search).get("tab");
  if (fija && /^\d+$/.test(fija)) {
    try {
      return await chrome.tabs.get(Number(fija));
    } catch (_e) {
      return null;
    }
  }
  const [activa] = await chrome.tabs.query({ active: true, currentWindow: true });
  return activa || null;
}

function esWeb(url) {
  return /^https?:\/\//i.test(url || "");
}

function hostDe(url) {
  try {
    return new URL(url).hostname;
  } catch (_e) {
    return "";
  }
}

// Corre en la página (no en el popup): devuelve lo que el navegador ya tiene cargado.
function leerPagina(marcado) {
  let html = document.documentElement.outerHTML;
  if (marcado) {
    const sel = window.getSelection();
    if (sel && sel.rangeCount) {
      const caja = document.createElement("div");
      for (let i = 0; i < sel.rangeCount; i++) caja.appendChild(sel.getRangeAt(i).cloneContents());
      html = "<!doctype html><html><body>" + caja.innerHTML + "</body></html>";
    }
  }
  return { url: location.href, titulo: document.title, html };
}

function haySeleccion() {
  const sel = window.getSelection();
  return !!(sel && sel.toString().trim());
}

async function enLaPagina(func, args = []) {
  const [res] = await chrome.scripting.executeScript({ target: { tabId: pestana.id }, func, args });
  return res ? res.result : null;
}

// --------------------------------------------------------------------------- las vistas
function sinVinculo(motivo) {
  $("estado").textContent = T("desconectado");
  mostrar("con-vinculo", false);
  mostrar("sin-vinculo", true);
  avisar(motivo || "", false);
}

function mayor(a, b) {
  const pa = String(a).split(".").map((x) => parseInt(x, 10) || 0);
  const pb = String(b).split(".").map((x) => parseInt(x, 10) || 0);
  for (let i = 0; i < Math.max(pa.length, pb.length); i++) {
    if ((pa[i] || 0) !== (pb[i] || 0)) return (pa[i] || 0) > (pb[i] || 0);
  }
  return false;
}

async function pintarUltimo() {
  const { ultimo } = await chrome.storage.local.get("ultimo");
  if (!ultimo || !ultimo.cuando) {
    mostrar("ultimo", false);
    return;
  }
  const min = Math.floor((Date.now() - ultimo.cuando) / 60000);
  const hace = min < 1 ? T("recien") : T("haceMin", [String(min)]);
  $("ultimo-texto").textContent = T("ultimo", [hace]);
  mostrar("ultimo", true);
}

async function conVinculo() {
  $("estado").textContent = T("conectado");
  mostrar("sin-vinculo", false);
  mostrar("con-vinculo", true);
  mostrar("version-nueva", mayor(estado.version, chrome.runtime.getManifest().version));

  const modo = $("modo");
  modo.replaceChildren();
  for (const m of estado.modos || []) {
    const op = document.createElement("option");
    op.value = m;
    op.textContent = MODOS[m] ? MODOS[m]() : m;
    op.selected = m === estado.modo;
    modo.appendChild(op);
  }

  const url = pestana && pestana.url;
  const web = esWeb(url);
  $("direccion").textContent = web ? url.replace(/^https?:\/\//i, "") : T("noSePuede");
  $("pescar").disabled = !web;
  $("recargar").disabled = !web;
  $("abrir").disabled = !web;
  pintarPendientes();
  const host = hostDe(url);
  mostrar("prestar", web && !!estado.capture && !!host);
  $("prestar").textContent = T("prestar", [host]);
  if (web) {
    try {
      mostrar("alcance", !!(await enLaPagina(haySeleccion)));
    } catch (_e) {
      $("direccion").textContent = T("noSePuede");
      $("pescar").disabled = $("recargar").disabled = true;
    }
  }
  await pintarUltimo();
}

// Cómo va, o cómo terminó, la lectura que lleva adelante el service worker.
async function pintarLectura() {
  const { lectura, ultimaLectura: u } = await chrome.storage.session.get(["lectura", "ultimaLectura"]);
  // Si la dirección llevó a otro sitio, ahí la extensión no tiene permiso y no contesta nadie.
  const hace = lectura ? Date.now() - lectura.desde : 0;
  if (lectura && (hace > 6 * 60 * 1000 || (!lectura.vista && hace > 20 * 1000))) {
    await chrome.runtime.sendMessage({ tipo: "soltar" });
    await chrome.action.setBadgeText({ text: "" });
    avisar(T("noSeLeyo"), true);
  } else if (lectura) {
    avisar(T(lectura.verificacion ? "verificacion" : "leyendo", [hostDe(lectura.url)]), false);
  } else if (u) {
    await chrome.storage.session.remove("ultimaLectura");
    await chrome.action.setBadgeText({ text: "" });
    avisar(u.estado === "ok" ? T("mandada") : T("error", [u.detalle]), u.estado !== "ok");
    await pintarUltimo();
  }
}

// Las notas que un sitio le frenó al servidor: se abren acá, en el Chrome de la persona.
function pintarPendientes() {
  const lista = $("pendientes-lista");
  lista.replaceChildren();
  for (const p of estado.pendientes || []) {
    if (!esWeb(p.url)) continue;
    const fila = document.createElement("li");
    const direccion = document.createElement("span");
    direccion.textContent = p.url.replace(/^https?:\/\/(www\.)?/i, "");
    direccion.title = p.url;
    const leer = document.createElement("button");
    leer.type = "button";
    leer.className = "primario";
    leer.textContent = T("abrirYLeer");
    leer.addEventListener("click", () => pedirLectura({ url: p.url, job: p.job_id, previa: pestana && pestana.id }));
    const quitar = document.createElement("button");
    quitar.type = "button";
    quitar.textContent = "×";
    quitar.title = T("quitar");
    quitar.setAttribute("aria-label", T("quitar"));
    quitar.addEventListener("click", () => descartar(p.job_id).catch(fallo));
    fila.append(direccion, leer, quitar);
    lista.append(fila);
  }
  mostrar("pendientes", !!lista.children.length);
}

// --------------------------------------------------------------------------- las acciones
async function vincular() {
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  const codigo = Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
  await chrome.storage.session.set({ codigo });
  const destino = SERVIDOR + "/#/vincular?ext=" + encodeURIComponent(chrome.runtime.id)
    + "&codigo=" + codigo;
  await chrome.tabs.create({ url: destino });
  avisar(T("vincularAbierto"), false);
}

async function pescar() {
  const boton = $("pescar");
  boton.disabled = true;
  avisar(T("mandando"), false);
  try {
    const marcado = !$("alcance").classList.contains("hidden")
      && document.querySelector("input[name=alcance]:checked").value === "marcado";
    const pagina = await enLaPagina(leerPagina, [marcado]);
    if (!pagina || !pagina.html) throw new Error(T("noSePuede"));
    const original = marcado || !estado.max_mb ? "" :
      await enLaPagina(leerComoLlego, [estado.max_mb * 1024 * 1024]).catch(() => "");
    const datos = await api("/api/extension/pagina", {
      method: "POST",
      body: JSON.stringify({
        url: pagina.url, titulo: pagina.titulo, html: pagina.html, seleccion: marcado,
        original: original || undefined,
        privacy_mode: $("modo").value || null, output_format: $("salida").value,
      }),
    });
    await chrome.storage.local.set({ ultimo: { job: datos.job_id, cuando: Date.now() } });
    avisar(T("mandada"), false);
    await pintarUltimo();
  } catch (e) {
    fallo(e);
  } finally {
    boton.disabled = false;
  }
}

// El sitio de esa dirección, con y sin `www.`: es adonde suelen redirigir.
function origenesDe(direccion) {
  const url = new URL(direccion);
  const hosts = [url.hostname];
  if (url.hostname.startsWith("www.")) hosts.push(url.hostname.slice(4));
  else if (/^[^.]+\.([^.]+|(com?|org|net|gob|gov|edu|ac)\.[a-z]{2})$/i.test(url.hostname)) hosts.push("www." + url.hostname);
  const esquemas = url.protocol === "http:" ? ["http:", "https:"] : ["https:"];
  return esquemas.flatMap((e) => hosts.map((h) => e + "//" + h + "/*"));
}

// Leer una página mientras carga: una pendiente (se abre en otra pestaña) o la que ya está
// abierta (se recarga). El permiso se pide para ese sitio; el resto lo sigue background.js, porque
// este popup se cierra cuando Chrome pregunta o cuando se abre la pestaña.
async function pedirLectura(que) {
  try {
    const origenes = origenesDe(que.url);
    await chrome.storage.session.set({ lecturaPedida: { ...que, origenes, cuando: Date.now(),
      max: (estado.max_mb || 8) * 1024 * 1024, modo: $("modo").value, salida: $("salida").value } });
    if (!(await chrome.permissions.request({ origins: origenes }))) {
      await chrome.storage.session.remove("lecturaPedida");
      avisar(T("sinPermisoSitio"), true);
      return;
    }
    avisar(T("leyendo", [hostDe(que.url)]), false);
    const r = await chrome.runtime.sendMessage({ tipo: "leer" });
    if (r && r.error) throw new Error(r.error);
  } catch (e) {
    fallo(e);
  }
}

async function descartar(job) {
  await api("/api/extension/pendientes/" + encodeURIComponent(job), { method: "DELETE" });
  estado.pendientes = estado.pendientes.filter((p) => p.job_id !== job);
  pintarPendientes();
}

async function prepararPrestamo() {
  const url = new URL(pestana.url);
  const host = url.hostname;
  // El permiso para leer las cookies se pide ahora y sólo para este sitio. Va sin puerto:
  // Chrome decide qué cookies se ven por su dominio, que no tiene puerto.
  const origen = url.protocol + "//" + host + "/*";
  if (!(await chrome.permissions.contains({ origins: [origen] }))) {
    // Chrome puede cerrar el popup al mostrar su cuadro: el paso queda anotado y, al volver a
    // abrirlo con el permiso dado, se retoma solo (ver iniciar).
    await chrome.storage.session.set({ prestarPendiente: { tab: pestana.id, origen } });
    const ok = await chrome.permissions.request({ origins: [origen] });
    await chrome.storage.session.remove("prestarPendiente");
    if (!ok) {
      avisar(T("sinPermiso"), true);
      return;
    }
  }
  const vistas = new Map();
  const todas = [...await chrome.cookies.getAll({ url: pestana.url }),
    ...await chrome.cookies.getAll({ domain: host })];
  for (const c of todas) vistas.set([c.name, c.domain, c.path].join("\u0000"), c);
  cookiesListas = [...vistas.values()];
  if (!cookiesListas.length) {
    avisar(T("sinCookies"), true);
    return;
  }
  $("prestar-resumen").textContent = T("prestarResumen",
    [String(cookiesListas.length), host, String(estado.sesion_dias)]);
  $("prestar-nombre").value = host;
  mostrar("prestar-caja", true);
  avisar("", false);
}

async function prestar() {
  const boton = $("prestar-ok");
  boton.disabled = true;
  try {
    const datos = await api("/api/extension/sesion", {
      method: "POST",
      body: JSON.stringify({
        dominio: hostDe(pestana.url), nombre: $("prestar-nombre").value, cookies: cookiesListas,
      }),
    });
    cookiesListas = [];
    mostrar("prestar-caja", false);
    avisar(T("prestada", [datos.session]), false);
  } catch (e) {
    fallo(e);
  } finally {
    boton.disabled = false;
  }
}

function abrir(ruta) {
  chrome.tabs.create({ url: SERVIDOR + ruta });
}

// --------------------------------------------------------------------------- arranque
async function iniciar() {
  traducir();
  $("vincular").addEventListener("click", () => vincular().catch(fallo));
  $("pescar").addEventListener("click", pescar);
  $("recargar").addEventListener("click", () => pedirLectura({ url: pestana.url, tab: pestana.id }));
  $("prestar").addEventListener("click", () => prepararPrestamo().catch(fallo));
  $("prestar-ok").addEventListener("click", prestar);
  $("prestar-no").addEventListener("click", () => {
    cookiesListas = [];
    mostrar("prestar-caja", false);
  });
  $("abrir").addEventListener("click", () => abrir("/#/una-pagina?url=" + encodeURIComponent(pestana.url)));
  $("ver").addEventListener("click", (ev) => {
    ev.preventDefault();
    abrir("/#/historial");
  });

  pestana = await pestanaObjetivo();
  if (!(await token())) {
    sinVinculo();
    return;
  }
  try {
    estado = await api("/api/extension/estado");
  } catch (e) {
    if (!(e instanceof Desvinculada)) avisar(T("servidorNoResponde"), true);
    return;
  }
  await conVinculo();
  await retomarPrestamo();
  await pintarLectura();
  chrome.storage.session.onChanged.addListener((c) => {
    if (c.lectura || (c.ultimaLectura && c.ultimaLectura.newValue)) pintarLectura().catch(fallo);
  });
}

// Si Chrome cerró el popup mientras pedía el permiso para prestar la sesión, se sigue desde ahí:
// sólo en la misma pestaña y si el permiso quedó dado.
async function retomarPrestamo() {
  const { prestarPendiente: p } = await chrome.storage.session.get("prestarPendiente");
  if (!p) return;
  await chrome.storage.session.remove("prestarPendiente");
  if (!pestana || p.tab !== pestana.id || !estado.capture || !esWeb(pestana.url)) return;
  const url = new URL(pestana.url);
  if (p.origen !== url.protocol + "//" + url.hostname + "/*") return;   // ya está en otro sitio
  if (!(await chrome.permissions.contains({ origins: [p.origen] }))) return;
  await prepararPrestamo().catch(fallo);
}

iniciar();
