/* Acciones de navegador: el editor de la receta y sus atajos. */

/* ===== Acciones de browser =====
   Escribir el JSON a mano asusta, así que los presets pegan el paso ya armado y solo hay que
   cambiar el selector. La validación corre mientras se escribe: mejor enterarse acá que
   después de encolar el job. */
const actsEl = document.getElementById("actions");
const actsStatus = document.getElementById("actions-status");
const ACT_PRESETS = {
  banner: { do: "click", sel: "#aceptar-cookies", optional: true },
  login: [
    { do: "type", sel: "#usuario", text: "TU-USUARIO" },
    { do: "type", sel: "#clave", text: "TU-CLAVE", secret: true },
    { do: "click", sel: "button[type=submit]" },
    { do: "wait_for", sel: ".panel" },
  ],
  scroll: { do: "scroll_until", max_rounds: 10 },
  shot: { do: "screenshot", name: "final", full_page: true },
  wait: { do: "wait_for", sel: ".resultados" },
};

function actsParse(txt) {
  const t = (txt || "").trim();
  if (!t) return { ok: true, list: [] };
  try {
    const v = JSON.parse(t);
    const list = Array.isArray(v) ? v : [v];
    for (const a of list) {
      if (!a || typeof a !== "object" || !a.do) return { ok: false, err: "cada paso necesita un \"do\"" };
    }
    return { ok: true, list };
  } catch (e) {
    return { ok: false, err: "JSON inválido: " + e.message };
  }
}

function actsCheck() {
  if (!actsEl) return;
  const r = actsParse(actsEl.value);
  if (!actsEl.value.trim()) { actsStatus.textContent = ""; actsStatus.className = "help act-status"; return; }
  if (r.ok) {
    actsStatus.textContent = `${r.list.length} paso${r.list.length === 1 ? "" : "s"} · se usará navegador (tier 2+)`;
    actsStatus.className = "help act-status ok";
  } else {
    actsStatus.textContent = r.err;
    actsStatus.className = "help act-status bad";
  }
}

if (actsEl) {
  actsEl.addEventListener("input", actsCheck);
  document.querySelectorAll(".act-presets [data-preset]").forEach(b => {
    b.addEventListener("click", () => {
      if (b.dataset.preset === "clear") { actsEl.value = ""; actsCheck(); return; }
      const add = ACT_PRESETS[b.dataset.preset];
      const cur = actsParse(actsEl.value);
      const list = cur.ok ? cur.list : [];
      actsEl.value = JSON.stringify(list.concat(add), null, 2);
      actsCheck();
      actsEl.focus();
    });
  });
}

/* Redes sociales: el tope de posts solo tiene sentido con el modo prendido. */
(() => {
  const sw = document.getElementById("social"), opts = document.getElementById("social-opts");
  if (!sw || !opts) return;
  const sync = () => opts.classList.toggle("hidden", !sw.checked);
  sw.addEventListener("change", sync); sync();
})();
