// El service worker hace dos cosas, y ninguna por su cuenta:
//
// - recibir el token cuando la pantalla de Fisherboy termina de vincular. Acepta el mensaje sólo
//   si viene del Fisherboy de esta extensión (SERVIDOR) y trae el código que el popup guardó al
//   pedir el vínculo: otra página no puede meter un token ajeno;
// - llevar adelante la lectura que la persona pidió en el popup: abrir (o recargar) esa página,
//   leerla mientras carga con lector.js y mandarla. De a una, y sólo en esa pestaña.
"use strict";
importScripts("config.js");

chrome.runtime.onMessageExternal.addListener((mensaje, quien, responder) => {
  (async () => {
    if (!quien || quien.origin !== SERVIDOR || !mensaje || mensaje.tipo !== "vinculo") {
      responder({ ok: false });
      return;
    }
    const { codigo } = await chrome.storage.session.get("codigo");
    const valido = typeof codigo === "string" && codigo.length >= 32
      && mensaje.codigo === codigo
      && typeof mensaje.token === "string" && mensaje.token.startsWith("fbx_");
    if (!valido) {
      responder({ ok: false });
      return;
    }
    await chrome.storage.local.set({ token: mensaje.token, vence: Number(mensaje.vence) || 0 });
    await chrome.storage.session.remove("codigo");
    responder({ ok: true });
  })().catch(() => responder({ ok: false }));
  return true;      // la respuesta llega después (asíncrona)
});

// --------------------------------------------------------------------------- leer una página
// En chrome.storage.session (se vacía al cerrar Chrome):
//   lecturaPedida  lo que el popup pidió leer, mientras Chrome pregunta por el permiso
//   lectura        la que está en curso: {tab, propia, previa, url, job, max, modo, salida, desde,
//                  vista (la página contestó), verificacion (pide un CAPTCHA)}
//   ultimaLectura  cómo terminó, para contarlo en el popup: {estado, detalle, url}
const PEDIDA_MAX_MS = 2 * 60 * 1000;
const LECTURA_MAX_MS = 6 * 60 * 1000;
const sesion = chrome.storage.session;

// De a un paso por vez: el permiso concedido y el aviso del popup llegan casi juntos.
let turno = Promise.resolve();
function enTurno(paso) {
  const este = turno.then(paso);
  turno = este.catch(() => {});
  return este;
}

function marca(texto) {
  return chrome.action.setBadgeText({ text: texto });
}

async function enCurso() {
  const { lectura } = await sesion.get("lectura");
  return lectura && Date.now() - lectura.desde < LECTURA_MAX_MS ? lectura : null;
}

async function soltar() {
  await chrome.scripting.unregisterContentScripts({ ids: ["lector"] }).catch(() => {});
  await sesion.remove("lectura");
}

async function terminar(lectura, estado, detalle) {
  await soltar();
  await sesion.set({ ultimaLectura: { estado, detalle: detalle || "", url: lectura.url } });
  await marca(estado === "ok" ? "✓" : "!");
}

async function empezar() {
  const { lecturaPedida: p } = await sesion.get("lecturaPedida");
  if (!p) return;
  const vieja = Date.now() - p.cuando > PEDIDA_MAX_MS;
  if (!vieja && !(await chrome.permissions.contains({ origins: p.origenes }))) return;
  await sesion.remove("lecturaPedida");
  if (vieja) return;
  await soltar();
  await sesion.remove("ultimaLectura");
  await chrome.scripting.registerContentScripts([{
    id: "lector", js: ["pagina.js", "lector.js"], matches: p.origenes,
    runAt: "document_start", persistAcrossSessions: false,
  }]);
  const lectura = { url: p.url, job: p.job || null, max: p.max, modo: p.modo, salida: p.salida,
    previa: p.previa || null, propia: !p.tab, tab: p.tab || null, desde: Date.now() };
  await marca("…");
  if (p.tab) {
    await sesion.set({ lectura });
    await chrome.tabs.reload(p.tab);
  } else {
    lectura.tab = (await chrome.tabs.create({ url: p.url, active: true })).id;
    await sesion.set({ lectura });
  }
}

async function mandar(lectura, pagina) {
  const { token } = await chrome.storage.local.get("token");
  const r = await fetch(SERVIDOR + "/api/extension/pagina", {
    method: "POST",
    headers: { "Content-Type": "application/json", Authorization: "Bearer " + (token || "") },
    body: JSON.stringify({
      url: pagina.url, titulo: pagina.titulo, html: pagina.html, seleccion: false,
      original: pagina.original || undefined,
      ...(lectura.job ? { job_id: lectura.job }
        : { privacy_mode: lectura.modo || null, output_format: lectura.salida || "markdown" }),
    }),
  });
  const datos = await r.json().catch(() => null);
  if (!r.ok) {
    throw new Error((datos && typeof datos.detail === "string" && datos.detail) || ("HTTP " + r.status));
  }
  await chrome.storage.local.set({ ultimo: { job: datos.job_id, cuando: Date.now() } });
}

async function delLector(mensaje, tab) {
  const lectura = await enCurso();
  if (!lectura || lectura.tab !== tab) return { mia: false };
  if (mensaje.tipo !== "leida") {
    const verificacion = mensaje.tipo === "verificacion";
    await sesion.set({ lectura: { ...lectura, vista: true, verificacion } });
    await marca(verificacion ? "?" : "…");
  }
  if (mensaje.tipo === "leida") {
    try {
      await mandar(lectura, mensaje);
      await terminar(lectura, "ok");
    } catch (e) {
      await terminar(lectura, "error", String((e && e.message) || e));
      return { mia: true };
    }
    if (lectura.propia) {       // la abrió la extensión: se cierra y se vuelve adonde estaba
      if (lectura.previa) await chrome.tabs.update(lectura.previa, { active: true }).catch(() => {});
      await chrome.tabs.remove(tab).catch(() => {});
    }
  }
  return { mia: true, max: lectura.max };
}

chrome.runtime.onMessage.addListener((mensaje, quien, responder) => {
  if (!mensaje || quien.id !== chrome.runtime.id) return false;
  const delPopup = (quien.url || "").startsWith(chrome.runtime.getURL(""));
  let paso = null;
  if (mensaje.tipo === "leer" && delPopup) paso = empezar;
  else if (mensaje.tipo === "soltar" && delPopup) paso = soltar;
  else if (["lector", "verificacion", "leida"].includes(mensaje.tipo) && quien.tab && !quien.frameId) {
    paso = () => delLector(mensaje, quien.tab.id);
  }
  if (!paso) return false;
  enTurno(paso).then((r) => responder(r || { ok: true }), (e) => responder({ error: String(e) }));
  return true;
});

// Al preguntar por el permiso, Chrome puede cerrar el popup: se sigue desde acá.
chrome.permissions.onAdded.addListener(() => { enTurno(empezar).catch(() => {}); });
chrome.tabs.onRemoved.addListener((tab) => {
  enTurno(async () => {
    const { lectura } = await sesion.get("lectura");
    if (!lectura || lectura.tab !== tab) return;
    await soltar();
    await marca("");
  }).catch(() => {});
});
