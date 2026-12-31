/* Estado del servidor y piezas del resultado: markdown, descargas, envío a Escriba. */

/* ---------- health ---------- */
async function ping() {
  const dot = document.getElementById("healthDot");
  const txt = document.getElementById("healthTxt");
  try {
    const r = await fetch("/healthz");
    const d = await r.json();
    dot.className = "status-dot ok";
    txt.textContent = d.app_mode;
    // "Acerca de": versión y modo reales del server (/healthz → app/__init__.__version__).
    const av = document.getElementById("about-version"); if (av) av.textContent = "v" + d.version;
    const am = document.getElementById("about-mode"); if (am) am.textContent = d.app_mode;
    window.FB_INFO = { version: d.version, modo: d.app_mode };
    if (typeof syncFooter === "function") syncFooter();
  } catch (e) {
    dot.className = "status-dot crit";
    txt.textContent = "sin conexión";
  }
}

/* ---------- render ---------- */
function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, c => ({ "&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;" }[c]));
}
function highlightTokens(s) {
  return escapeHtml(s).replace(/«[A-ZÁÉÍÓÚ]+_\d+»/g, m => `<span class="tok">${m}</span>`);
}
function renderMarkdown(md) {
  try {
    let h = window.marked ? marked.parse(md) : escapeHtml(md);
    if (window.DOMPurify) h = DOMPurify.sanitize(h);
    return h.replace(/«[A-ZÁÉÍÓÚ]+_\d+»/g, m => `<span class="tok">${m}</span>`);
  } catch (e) { return `<pre>${highlightTokens(md)}</pre>`; }
}
/* ---------- descarga (3 formatos) ---------- */
function _download(obj, suffix) {
  const id = (currentSobre && currentSobre.job_id || "job").slice(0, 12);
  const blob = new Blob([JSON.stringify(obj, null, 2)], { type: "application/json" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = `fisherboy-${id}-${suffix}.json`;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 2000);
}
function buildDownload(kind) {
  const s = currentSobre; if (!s) return;
  const m = s.meta || {};
  if (kind === "records") return _download(m.records || [], "registros");
  if (kind === "data") return _download({
    url: s.source_url, content_json: s.content_json, content_md: s.content_md,
    records: m.records, tree: m.tree, hyperlinks: m.hyperlinks, api_urls: m.api_urls,
  }, "datos");
  _download(s, "completo");   // sobre entero (todo)
}
document.querySelectorAll("#dlcard .dlbtn").forEach(b =>
  b.addEventListener("click", () => buildDownload(b.dataset.dl)));

/* ---------- Enviar a Escriba (handoff del ecosistema, same-origin) ---------- */
function recordsToCsv(recs) {
  if (!recs || !recs.length) return null;
  const cols = [...recs.reduce((s, r) => { Object.keys(r).forEach(k => s.add(k)); return s; }, new Set())];
  const esc = v => `"${String(v == null ? "" : v).replace(/"/g, '""')}"`;
  return [cols.join(",")].concat(recs.map(r => cols.map(c => esc(r[c])).join(","))).join("\n");
}
const sendEscribaBtn = document.getElementById("send-escriba");
sendEscribaBtn.addEventListener("click", () => {
  const s = currentSobre; if (!s || !s.content_md) return;
  const title = (s.content_md.match(/^#\s+(.+)$/m) || [])[1]
    || (s.source_url || "").replace(/^https?:\/\//, "").slice(0, 80) || "Fisherboy";
  const recs = (s.meta || {}).records;
  const handoff = {
    from: "fisherboy", version: 1, title, source: s.source_url || "",
    mime: "text/markdown", content: s.content_md,
    alt: recs && recs.length ? { csv: recordsToCsv(recs) } : undefined,
    ts: Date.now(),
  };
  // Canal 1 (mismo origen): storage. localStorage se comparte al instante entre pestañas del mismo
  // origen; sessionStorage es el contrato. Escriba lee cualquiera.
  try { const str = JSON.stringify(handoff); localStorage.setItem("escriba.handoff", str); sessionStorage.setItem("escriba.handoff", str); } catch (e) {}
  // Destino: override local > inyectado por ESCRIBA_WEB_URL (meta) > "/".
  let url = ""; try { url = localStorage.getItem("fb-escriba-url") || ""; } catch (e) {}
  if (!url) url = (document.querySelector('meta[name="fb-escriba-url"]') || {}).content || "";
  url = url || "/";
  // Canal 2 (CROSS-ORIGEN): postMessage. El storage no cruza orígenes distintos (Fisherboy y Escriba
  // en subdominios distintos). Abro sin noopener; cuando Escriba avisa "ready" le mando el handoff.
  let targetOrigin = "*"; try { targetOrigin = new URL(url, location.origin).origin; } catch (e) {}
  let win = null;
  const onMsg = (e) => { if (win && e.source === win && e.data && e.data.type === "escriba-ready") { try { win.postMessage({ type: "escriba-handoff", payload: handoff }, targetOrigin); } catch (er) {} } };
  window.addEventListener("message", onMsg);
  setTimeout(() => window.removeEventListener("message", onMsg), 120000);
  win = window.open(url, "_blank");
  sendEscribaBtn.lastChild.textContent = " enviado";
  setTimeout(() => { sendEscribaBtn.lastChild.textContent = " Enviar a Escriba"; }, 1800);
});

function renderProgress(steps) {
  steps = steps || [];
  if (!steps.length) return `<div class="placeholder">Procesando… el worker está pescando.</div>`;
  const last = steps.slice(-9);
  return `<div class="prog">` + last.map((s, i) => {
    const active = i === last.length - 1;
    return `<div class="pstep${active ? " act" : ""}"><span class="pdot"></span>${escapeHtml(s)}</div>`;
  }).join("") + `</div>`;
}

function renderTree(node, depth) {
  depth = depth || 0;
  if (!node) return "";
  const pad = 14 * depth;
  const label = node.title ? `${node.title}` : (node.url || "").replace(/^https?:\/\//, "");
  let h = "";
  if (node.depth >= 0) {
    const bits = [];
    if (node.markdown_chars) bits.push(`${(node.markdown_chars/1024).toFixed(1)} KB texto`);
    if (node.records_count) bits.push(`${node.records_count} reg`);
    if (node.endpoints_count) bits.push(`${node.endpoints_count} API`);
    const meta = bits.length ? `<span class="tmeta">${bits.join(" · ")}</span>` : "";
    h += `<div class="tnode" style="padding-left:${pad}px">` +
      `<span class="tdot"></span><a href="${escapeHtml(node.url)}" target="_blank" rel="noopener">${escapeHtml(label).slice(0,90)}</a>${meta}</div>`;
  }
  (node.children || []).forEach(c => { h += renderTree(c, node.depth >= 0 ? depth + 1 : depth); });
  return h;
}
const STATUS_LABEL = { pendiente: "en cola", en_proceso: "procesando", ok: "listo", error: "error" };  // fallback; ver T("status.*")
function statusPill(status) {
  const cls = (status === "ok") ? "ok" : (status === "error") ? "crit" : "run";
  return `<span class="status-dot ${cls}"></span>${T("status." + status) !== ("status." + status) ? T("status." + status) : (STATUS_LABEL[status] || status)}`;
}

let currentSobre = null;
