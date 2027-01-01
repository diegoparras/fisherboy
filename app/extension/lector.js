// Lee una página mientras carga. Lo registra background.js sólo para el sitio que la persona
// pidió leer y por lo que dure esa lectura. Arranca antes que los scripts del sitio y guarda cómo
// estaba la página cuando más texto tenía, por si después la tapan o la recortan.
//
// Si el sitio pide una verificación (un CAPTCHA), no hace nada con ella: avisa, y la resuelve la
// persona en la pestaña. Cuando aparece la nota, se lee sola.
"use strict";

(async () => {
  const CADA_MS = 120;            // cada cuánto se mira
  const QUIETA_MS = 1500;         // cuánto sin cambios para darla por terminada
  const CARGA_MAX_MS = 15000;     // una página que no termina nunca de cargar
  const ESPERA_MAX_MS = 5 * 60 * 1000;
  const POCO = 600;               // con menos letras de nota que esto, puede ser un cartel
  const CORTA = 3000;             // con menos que esto se mira también cómo llegó del sitio

  let mejor = 0;
  let instante = "";
  let ultimaMirada = 0;
  const largo = (doc) => {
    let n = 0;
    for (const e of doc.querySelectorAll("p, blockquote")) n += e.textContent.length;
    return n;
  };
  const mirar = () => {
    ultimaMirada = performance.now();
    const n = largo(document);
    // Con un margen: si no, una página que carga de a poco se copiaría en cada vuelta.
    if (n > mejor * 1.05 + 200) {
      mejor = n;
      instante = document.documentElement.outerHTML;
    }
    return n;
  };
  const reloj = setInterval(mirar, CADA_MS);
  const cambios = new MutationObserver(() => {
    if (performance.now() - ultimaMirada > CADA_MS / 2) mirar();
  });
  cambios.observe(document, { childList: true, subtree: true });
  document.addEventListener("DOMContentLoaded", mirar, { once: true });
  const terminar = () => {
    clearInterval(reloj);
    cambios.disconnect();
  };
  const pausa = (ms) => new Promise((listo) => setTimeout(listo, ms));
  const decir = (mensaje) => chrome.runtime.sendMessage(mensaje).catch(() => null);

  // ¿Es la pestaña que se pidió leer? En cualquier otra del mismo sitio, no se sigue.
  const orden = await decir({ tipo: "lector" });
  if (!orden || !orden.mia) {
    terminar();
    return;
  }

  const frenada = () => {
    if (mejor >= POCO) return false;
    const [nav] = performance.getEntriesByType("navigation");
    return [401, 403, 405, 429, 503].includes(nav ? nav.responseStatus : 0)
      || !!document.querySelector('iframe[src*="captcha-delivery.com"], iframe[src*="hcaptcha.com"], '
        + 'iframe[src*="challenges.cloudflare.com"], iframe[src*="arkoselabs.com"], #px-captcha');
  };
  const asentada = async () => {
    const desde = performance.now();
    let antes = -1;
    let quieta = desde;
    for (;;) {
      await pausa(CADA_MS);
      const ahora = performance.now();
      const n = largo(document);
      if (n !== antes) {
        antes = n;
        quieta = ahora;
      }
      if (document.readyState === "complete" && ahora - quieta >= QUIETA_MS) return;
      if (ahora - desde > CARGA_MAX_MS) return;
    }
  };

  await asentada();
  for (let avisada = false; frenada(); avisada = true) {
    if (!avisada) await decir({ tipo: "verificacion" });
    if (performance.now() > ESPERA_MAX_MS) {
      terminar();
      return;
    }
    await asentada();
  }
  mirar();
  terminar();

  const html = document.documentElement.outerHTML;
  let original = instante;
  if (mejor < CORTA) {
    const llego = await leerComoLlego(orden.max);
    if (llego && largo(new DOMParser().parseFromString(llego, "text/html")) > mejor) original = llego;
  }
  if (original === html || new Blob([original]).size > orden.max) original = "";
  await decir({ tipo: "leida", url: location.href, titulo: document.title, html, original });
})();
