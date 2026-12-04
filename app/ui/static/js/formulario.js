/* Cookies del formulario: pegadas, importadas o leídas del navegador local. */

/* ---------- importar cookies.txt (reusa la extensión de YouTube) ---------- */
const cookiesFile = document.getElementById("cookies-file");
document.getElementById("cookies-import").addEventListener("click", () => cookiesFile.click());
cookiesFile.addEventListener("change", () => {
  const f = cookiesFile.files[0]; if (!f) return;
  const reader = new FileReader();
  reader.onload = () => { document.getElementById("cookies").value = reader.result; };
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
