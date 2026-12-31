/* Cookies del formulario: pegadas, importadas o leídas del navegador local. */

/* ---------- importar cookies.txt (reusa la extensión de YouTube) ---------- */
const cookiesFile = document.getElementById("cookies-file");
document.getElementById("cookies-import").addEventListener("click", () => cookiesFile.click());
cookiesFile.addEventListener("change", () => {
  const f = cookiesFile.files[0]; if (!f) return;
  const reader = new FileReader();
  reader.onload = () => {
    const ta = document.getElementById("cookies");
    ta.value = reader.result;
    ta.dispatchEvent(new Event("input", { bubbles: true }));
    cookiesFile.value = "";                   // para poder volver a elegir el mismo archivo
  };
  reader.readAsText(f);
});
/* ---------- cookies del navegador local (sin extensión) ---------- */
let cookiesBrowser = null;
document.querySelectorAll(".mini-btn.bc").forEach(b => {
  b.addEventListener("click", async () => {
    document.querySelectorAll(".mini-btn.bc").forEach(x => x.classList.remove("on"));
    b.classList.add("on");
    cookiesBrowser = b.dataset.b;
    const sel = document.getElementById("bc-sel");
    // Dominio: el del campo URL si hay algo cargado; si no, YouTube (el caso más común).
    let domain = "youtube.com";
    try { const u = ((document.getElementById("url") || {}).value || "").trim(); if (u) domain = new URL(u.includes("://") ? u : "https://" + u).hostname.replace(/^www\./, ""); } catch (e) {}
    sel.textContent = `Leyendo cookies de ${b.textContent} para ${domain}…`;
    try {
      const r = await fetch("/api/cookies/from-browser", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ browser: b.dataset.b, domain }),
      });
      const d = await r.json().catch(() => ({}));
      if (!r.ok || !d.ok) { sel.textContent = d.reason || d.detail || "No se pudieron leer las cookies."; return; }
      const ta = document.getElementById("cookies");
      ta.value = d.cookies;
      ta.dispatchEvent(new Event("input"));
      sel.textContent = `${d.count} cookies de ${b.textContent} (${d.domain}) cargadas en la cajita.`;
    } catch (e) { sel.textContent = "No se pudieron leer las cookies."; }
  });
});

const EYE = `<svg class="ico" viewBox="0 0 24 24"><path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7-10-7-10-7z"/><circle cx="12" cy="12" r="3"/></svg>`;
const EYE_OFF = `<svg class="ico" viewBox="0 0 24 24"><path d="M9.9 4.2A10.9 10.9 0 0 1 12 4c6.5 0 10 7 10 7a16.7 16.7 0 0 1-3.4 4.3M6.6 6.6A16.4 16.4 0 0 0 2 11s3.5 7 10 7a10.6 10.6 0 0 0 4.5-1M3 3l18 18"/></svg>`;
document.getElementById("cookies-eye").addEventListener("click", () => {
  const ta = document.getElementById("cookies");
  const on = ta.classList.toggle("reveal");
  document.getElementById("cookies-eye").innerHTML = (on ? EYE_OFF : EYE) + (on ? "ocultar" : "ver");
});

/* ---------- cookies guardadas: quedan en el servidor como una sesión con nombre ---------- */
(function initCookiesGuardadas() {
  const ta = document.getElementById("cookies"), guardar = document.getElementById("cookies-guardar");
  const lista = document.getElementById("cookies-guardadas"), msg = document.getElementById("cookies-msg");
  const LLAVE = `<svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><circle cx="8" cy="15" r="4"/><path d="m10.8 12.2 9.2-9.2M17 6l3 3M14 9l2 2"/></svg>`;
  let sesiones = [], vuelta = 0;
  const puede = () => !!(CAPS && CAPS.capture);

  function decir(texto, mal) {
    msg.textContent = texto || "";
    msg.classList.toggle("hidden", !texto);
    msg.classList.toggle("mal", !!mal);
  }
  function pintar() {
    guardar.classList.toggle("hidden", !puede() || !ta.value.trim());
    lista.classList.toggle("hidden", !sesiones.length);
    const elegida = form.session.value.trim().toLowerCase();
    lista.innerHTML = `<span class="guardados-lbl">${escapeHtml(T("cookies.guardadas"))}</span>` + sesiones.map((s) =>
      `<button type="button" class="px-saved${s.nombre === elegida ? " on" : ""}" data-sesion="${escapeHtml(s.nombre)}" aria-pressed="${s.nombre === elegida}" title="${escapeHtml(s.sitio || "")}">${LLAVE}${escapeHtml(s.nombre)}</button>`).join("");
  }
  async function cargar() {
    const mia = ++vuelta;
    if (!puede()) { sesiones = []; pintar(); return; }
    try {
      const r = await fetch("/api/sesiones");
      const d = r.ok ? await r.json() : {};
      if (mia !== vuelta) return;
      sesiones = d.sesiones || [];
    } catch (e) { /* sin la lista se puede escribir el nombre igual */ }
    pintar();
  }
  ta.addEventListener("input", () => { decir(""); pintar(); });
  form.session.addEventListener("input", pintar);
  lista.addEventListener("click", (e) => {
    const b = e.target.closest("[data-sesion]");
    if (!b) return;
    const ya = b.getAttribute("aria-pressed") === "true";       // tocar la elegida la suelta
    form.session.value = ya ? "" : b.dataset.sesion;
    form.session.dispatchEvent(new Event("input"));
    decir(ya ? "" : T("cookies.usando", { nombre: b.dataset.sesion }));
  });
  guardar.addEventListener("click", async () => {
    let url = form.url.value.trim();
    if (!url) { decir(T("cookies.faltaUrl"), true); return; }
    if (!/^https?:\/\//i.test(url)) url = "https://" + url;
    let sitio = ""; try { sitio = new URL(url).hostname.replace(/^www\./, ""); } catch (e) {}
    const nombre = (window.prompt(T("cookies.nombre"), sitio.replace(/\./g, "-")) || "").trim();
    if (!nombre) return;
    guardar.disabled = true;
    try {
      const r = await fetch("/api/sesiones", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ nombre, url, cookies: ta.value }) });
      const d = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(typeof d.detail === "string" ? d.detail : T("cookies.noGuardo"));
      // Ya están en el servidor: el campo se vacía y este trabajo las usa por su nombre.
      ta.value = "";
      form.session.value = d.nombre;
      form.session.dispatchEvent(new Event("input"));
      await cargar();
      decir(T("cookies.guardada", { n: d.cookies, nombre: d.nombre }) + (d.persistente ? "" : " " + T("cookies.memoria")));
    } catch (e) { decir(e.message, true); } finally { guardar.disabled = false; }
  });
  window.cookiesCargar = cargar;
  window.cookiesTraducir = pintar;
  window.cookiesOlvidar = () => { vuelta++; sesiones = []; decir(""); pintar(); };
  alEntrar("una-pagina", cargar);           // pudo guardarse una desde «Sesiones»
})();
