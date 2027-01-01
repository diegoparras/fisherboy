// Corre en la página, nunca en el popup: la usan «Pescar» (que la inyecta) y lector.js.
"use strict";

// Muchos sitios mandan la nota entera y un script la tapa o la
// recorta: acá se pide la misma dirección y se lee como llega, sin ejecutar nada. Sale de lo que
// el navegador tenga guardado; si no lo tiene, es un pedido más, con la sesión de la persona.
// "" si no se pudo o si contestó otra cosa: lo que se ve en la pestaña se manda igual.
async function leerComoLlego(maxBytes) {
  const corte = new AbortController();
  const reloj = setTimeout(() => corte.abort(), 10000);
  try {
    const r = await fetch(location.href, {
      cache: "force-cache", credentials: "same-origin", signal: corte.signal,
    });
    const enOtroLado = r.redirected && new URL(r.url).pathname !== location.pathname;
    if (!r.ok || enOtroLado || !/html/i.test(r.headers.get("content-type") || "")) return "";
    const html = await r.text();
    return new Blob([html]).size <= maxBytes ? html : "";
  } catch (_e) {
    return "";
  } finally {
    clearTimeout(reloj);
  }
}
