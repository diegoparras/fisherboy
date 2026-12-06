// El service worker hace una sola cosa: recibir el token cuando la pantalla de Fisherboy
// termina de vincular. No mira pestañas ni manda nada por su cuenta.
//
// Acepta el mensaje sólo si viene del Fisherboy de esta extensión (SERVIDOR) y trae el código
// que el popup guardó al pedir el vínculo: otra página no puede meter un token ajeno.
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
