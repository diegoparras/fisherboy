/* Editor del resultado: Markdown, JSON y tabla, con buscar y reemplazar. */

/* ================= Editor modal (Markdown · JSON · Tabla) ================= */
const ED = { tab: "md", preview: true, src: {}, tableArr: null, cols: [] };
const edBody = document.getElementById("ed-body");
const edMd = document.getElementById("ed-md");
const edJson = document.getElementById("ed-json");
const edTableWrap = document.getElementById("ed-table");
const edPreview = document.getElementById("ed-preview");
const edInfo = document.getElementById("ed-info");
const edErr = document.getElementById("ed-err");
const edToolbar = document.getElementById("ed-toolbar");
const edModal = document.getElementById("editor");
function edSetErr(m) { edErr.textContent = m || ""; }

function edAsTableArray(d) {
  return (Array.isArray(d) && d.length && d.every(x => x && typeof x === "object" && !Array.isArray(x))) ? d : null;
}
function edColsOf(arr) {
  const cols = [], seen = new Set();
  arr.forEach(r => Object.keys(r).forEach(k => { if (!seen.has(k)) { seen.add(k); cols.push(k); } }));
  return cols;
}
function edCoerce(v) {
  const t = String(v).trim();
  if (t === "") return "";
  if (t === "true") return true; if (t === "false") return false; if (t === "null") return null;
  if (/^-?\d+(\.\d+)?$/.test(t) && t.length < 16) return Number(t);
  return v;
}
function edAvail(s) {
  const md = (s.output_format !== "json") && typeof s.content_md === "string" && s.content_md.trim() ? s.content_md : null;
  const recs = s.meta && Array.isArray(s.meta.records) && s.meta.records.length ? s.meta.records : null;
  const jsonData = s.content_json != null ? s.content_json : recs;
  const tableArr = edAsTableArray(recs) || edAsTableArray(jsonData);
  return { md, jsonData, tableArr };
}
function edRenderTable() {
  const arr = ED.tableArr || [];
  ED.cols = arr.length ? edColsOf(arr) : [];
  if (!arr.length || !ED.cols.length) {
    edTableWrap.innerHTML = `<div style="padding:26px;color:var(--muted);font-size:13px">El JSON no es tabulable (necesita un array de objetos planos). Editalo en la pestaña JSON.</div>`;
    return;
  }
  let h = `<table class="ed-table"><thead><tr>` + ED.cols.map(c => `<th>${escapeHtml(c)}</th>`).join("") + `</tr></thead><tbody>`;
  arr.forEach((row, ri) => {
    h += `<tr>` + ED.cols.map(c => {
      const v = row[c]; const disp = v == null ? "" : (typeof v === "object" ? JSON.stringify(v) : String(v));
      return `<td><div class="cell" contenteditable="true" data-r="${ri}" data-c="${escapeHtml(c)}">${escapeHtml(disp)}</div></td>`;
    }).join("") + `</tr>`;
  });
  edTableWrap.innerHTML = h + `</tbody></table>`;
  edTableWrap.querySelectorAll(".cell").forEach(cell =>
    cell.addEventListener("input", () => { ED.tableArr[+cell.dataset.r][cell.dataset.c] = edCoerce(cell.textContent); }));
}
function edSyncFromJson() {
  try { ED.tableArr = (() => { const a = edAsTableArray(JSON.parse(edJson.value || "null")); return a ? a.map(o => ({ ...o })) : null; })(); edSetErr(""); return true; }
  catch (e) { edSetErr("JSON inválido: " + e.message); return false; }
}
function edSyncToJson() { if (ED.tableArr) edJson.value = JSON.stringify(ED.tableArr, null, 2); }
function edUpdateInfo() {
  if (ED.tab === "md") { const s = edMd.value; edInfo.textContent = `${s.length} caracteres · ${(s.match(/\S+/g) || []).length} palabras`; }
  else if (ED.tab === "json") edInfo.textContent = `${edJson.value.length} caracteres`;
  else edInfo.textContent = `${(ED.tableArr || []).length} filas · ${ED.cols.length} columnas`;
}
let edPrevT = null;
function edPreviewUpdate() { edPreview.innerHTML = renderMarkdown(edMd.value || ""); }
function edSwitch(tab) {
  if (ED.tab === "json" && tab === "table") { if (!edSyncFromJson()) return; edRenderTable(); }
  if (ED.tab === "table" && tab === "json") edSyncToJson();
  ED.tab = tab;
  edBody.dataset.tab = tab;
  document.querySelectorAll("#ed-tabs .ed-tab").forEach(b => b.classList.toggle("on", b.dataset.tab === tab));
  edToolbar.style.display = tab === "md" ? "" : "none";
  edBody.classList.toggle("split", tab === "md" && ED.preview);
  if (tab === "table") edFind.classList.remove("on");        // sin textarea → sin buscar
  else if (edFind.classList.contains("on")) edFindGo(1);     // recontar en la nueva pestaña
  if (tab === "json") { edJsonHlUpdate(); edJsonHlSync(); }  // refrescar el overlay coloreado
  edUpdateInfo();
}
edMd.addEventListener("input", () => { edUpdateInfo(); clearTimeout(edPrevT); edPrevT = setTimeout(edPreviewUpdate, 200); });
edJson.addEventListener("input", () => { edUpdateInfo(); edSetErr(""); edJsonHlUpdate(); edJsonHlSync(); });

/* ===== Resaltado de sintaxis JSON (overlay coloreado detrás del textarea) ===== */
const edJsonHl = document.getElementById("ed-json-hl");
function edHlEsc(x) { return x.replace(/[&<>]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;" }[c])); }
function edJsonHL(s) {
  return edHlEsc(s).replace(
    /("(?:\\.|[^"\\])*")(\s*:)?|(-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)|\b(true|false)\b|\b(null)\b/g,
    (m, str, colon, num, bool, nul) => {
      if (str !== undefined) return colon ? `<span class="jk">${str}</span>${colon}` : `<span class="js">${str}</span>`;
      if (num !== undefined) return `<span class="jn">${num}</span>`;
      if (bool !== undefined) return `<span class="jb">${bool}</span>`;
      if (nul !== undefined) return `<span class="ju">${nul}</span>`;
      return m;
    });
}
function edJsonHlUpdate() {
  edJsonHl.innerHTML = edJsonHL(edJson.value) + "\n";
  let bad = false;
  if (edJson.value.trim()) { try { JSON.parse(edJson.value); } catch { bad = true; } }
  edJsonHl.classList.toggle("bad", bad);
}
function edJsonHlSync() { edJsonHl.scrollTop = edJson.scrollTop; edJsonHl.scrollLeft = edJson.scrollLeft; }
edJson.addEventListener("scroll", edJsonHlSync);
document.getElementById("ed-prev-toggle").addEventListener("click", () => {
  ED.preview = !ED.preview;
  document.getElementById("ed-prev-toggle").classList.toggle("on", ED.preview);
  edBody.classList.toggle("split", ED.tab === "md" && ED.preview);
});
function edWrap(before, after) {
  const ta = edMd, s = ta.selectionStart, e = ta.selectionEnd, v = ta.value, sel = v.slice(s, e) || "texto";
  ta.value = v.slice(0, s) + before + sel + after + v.slice(e);
  ta.focus(); ta.selectionStart = s + before.length; ta.selectionEnd = s + before.length + sel.length;
  edUpdateInfo(); edPreviewUpdate();
}
function edPrefixLines(prefix) {
  const ta = edMd, s = ta.selectionStart, e = ta.selectionEnd, v = ta.value;
  const ls = v.lastIndexOf("\n", s - 1) + 1; let le = v.indexOf("\n", e); if (le === -1) le = v.length;
  const numbered = prefix === "1. ";
  const out = v.slice(ls, le).split("\n").map((ln, i) => (numbered ? (i + 1) + ". " : prefix) + ln).join("\n");
  ta.value = v.slice(0, ls) + out + v.slice(le);
  ta.focus(); ta.selectionStart = ls; ta.selectionEnd = ls + out.length;
  edUpdateInfo(); edPreviewUpdate();
}
const ED_MDTABLE = "\n| Columna A | Columna B |\n| --- | --- |\n| valor | valor |\n";
const ED_MD = { bold: () => edWrap("**", "**"), italic: () => edWrap("*", "*"), strike: () => edWrap("~~", "~~"),
  h1: () => edPrefixLines("# "), h2: () => edPrefixLines("## "), h3: () => edPrefixLines("### "),
  ul: () => edPrefixLines("- "), ol: () => edPrefixLines("1. "), quote: () => edPrefixLines("> "),
  code: () => edWrap("`", "`"), link: () => edWrap("[", "](https://)"),
  table: () => { const ta = edMd, p = ta.selectionStart; ta.value = ta.value.slice(0, p) + ED_MDTABLE + ta.value.slice(p); edUpdateInfo(); edPreviewUpdate(); } };
edToolbar.querySelectorAll(".ed-tool").forEach(btn => btn.addEventListener("click", () => { const f = ED_MD[btn.dataset.md]; if (f) f(); }));
document.querySelectorAll("#ed-tabs .ed-tab").forEach(b => b.addEventListener("click", () => { if (!b.classList.contains("hidden")) edSwitch(b.dataset.tab); }));

/* ===== Buscar y reemplazar en el editor (markdown / JSON), sin dependencias ===== */
const edFind = document.createElement("div");
edFind.className = "ed-find";
edFind.innerHTML = `
  <input type="text" class="ed-find-q" placeholder="Buscar" autocomplete="off" spellcheck="false">
  <input type="text" class="ed-find-r" placeholder="Reemplazar" autocomplete="off" spellcheck="false">
  <button type="button" class="ed-find-prev" title="Anterior (Shift+Enter)">↑</button>
  <button type="button" class="ed-find-next" title="Siguiente (Enter)">↓</button>
  <button type="button" class="ed-find-rep">Reemplazar</button>
  <button type="button" class="ed-find-all">Todo</button>
  <label style="font-size:12px;color:var(--muted);display:flex;gap:4px;align-items:center;cursor:pointer"><input type="checkbox" class="ed-find-case"> Aa</label>
  <span class="ed-find-count"></span>
  <button type="button" class="ed-find-x" title="Cerrar (Esc)">✕</button>`;
edBody.parentNode.insertBefore(edFind, edBody);
const edFindQ = edFind.querySelector(".ed-find-q"), edFindR = edFind.querySelector(".ed-find-r");
const edFindCase = edFind.querySelector(".ed-find-case"), edFindCount = edFind.querySelector(".ed-find-count");
const edActiveTa = () => ED.tab === "json" ? edJson : (ED.tab === "md" ? edMd : null);
function edFindMatches(ta, q) {
  if (!q) return [];
  const hay = edFindCase.checked ? ta.value : ta.value.toLowerCase();
  const needle = edFindCase.checked ? q : q.toLowerCase();
  const idx = []; let i = hay.indexOf(needle);
  while (i !== -1) { idx.push(i); i = hay.indexOf(needle, i + needle.length); }
  return idx;
}
function edFindGo(dir) {
  const ta = edActiveTa(); if (!ta) { edFindCount.textContent = ""; return; }
  const q = edFindQ.value, m = edFindMatches(ta, q);
  if (!m.length) { edFindCount.textContent = q ? "0/0" : ""; return; }
  let pos;
  if (dir < 0) { pos = m.filter(i => i < ta.selectionStart).pop(); if (pos == null) pos = m[m.length - 1]; }
  else { pos = m.find(i => i >= ta.selectionEnd); if (pos == null) pos = m[0]; }
  ta.focus(); ta.setSelectionRange(pos, pos + q.length);
  edFindCount.textContent = `${m.indexOf(pos) + 1}/${m.length}`;
}
function edAfterEdit(ta) { edUpdateInfo(); if (ta === edMd) edPreviewUpdate(); else if (ta === edJson) { edSetErr(""); edJsonHlUpdate(); edJsonHlSync(); } }
function edReplaceOne() {
  const ta = edActiveTa(); if (!ta) return;
  const q = edFindQ.value; if (!q) return;
  const selTxt = ta.value.slice(ta.selectionStart, ta.selectionEnd);
  const eq = edFindCase.checked ? selTxt === q : selTxt.toLowerCase() === q.toLowerCase();
  if (eq) {
    const s = ta.selectionStart;
    ta.value = ta.value.slice(0, s) + edFindR.value + ta.value.slice(ta.selectionEnd);
    ta.setSelectionRange(s, s + edFindR.value.length); edAfterEdit(ta);
  }
  edFindGo(1);
}
function edReplaceAll() {
  const ta = edActiveTa(); if (!ta) return;
  const q = edFindQ.value; if (!q) return;
  const m = edFindMatches(ta, q); if (!m.length) { edFindCount.textContent = "0/0"; return; }
  let v = ta.value;
  for (let k = m.length - 1; k >= 0; k--) v = v.slice(0, m[k]) + edFindR.value + v.slice(m[k] + q.length);
  ta.value = v; edAfterEdit(ta); edFindCount.textContent = `${m.length} reempl.`;
}
function edToggleFind(show) {
  const on = show != null ? show : !edFind.classList.contains("on");
  edFind.classList.toggle("on", on);
  if (on) {
    const ta = edActiveTa();
    if (ta) { const sel = ta.value.slice(ta.selectionStart, ta.selectionEnd); if (sel && sel.length < 80) edFindQ.value = sel; }
    edFindQ.focus(); edFindQ.select(); edFindGo(1);
  } else { const ta = edActiveTa(); if (ta) ta.focus(); }
}
edFind.querySelector(".ed-find-next").addEventListener("click", () => edFindGo(1));
edFind.querySelector(".ed-find-prev").addEventListener("click", () => edFindGo(-1));
edFind.querySelector(".ed-find-rep").addEventListener("click", edReplaceOne);
edFind.querySelector(".ed-find-all").addEventListener("click", edReplaceAll);
edFind.querySelector(".ed-find-x").addEventListener("click", () => edToggleFind(false));
edFindCase.addEventListener("change", () => edFindGo(1));
edFindQ.addEventListener("input", () => edFindGo(1));
edFindQ.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); edFindGo(e.shiftKey ? -1 : 1); } else if (e.key === "Escape") { e.preventDefault(); edToggleFind(false); } });
edFindR.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); edReplaceOne(); } else if (e.key === "Escape") { e.preventDefault(); edToggleFind(false); } });
edModal.addEventListener("keydown", (e) => { if ((e.ctrlKey || e.metaKey) && (e.key === "f" || e.key === "F")) { e.preventDefault(); edToggleFind(true); } });

function openEditor() {
  const s = currentSobre; if (!s) return;
  const a = edAvail(s); ED.src = a; edSetErr("");
  const tabs = [];
  if (a.md != null) tabs.push("md");
  if (a.jsonData != null) tabs.push("json");
  if (a.tableArr != null) tabs.push("table");
  if (!tabs.length) return;
  document.querySelectorAll("#ed-tabs .ed-tab").forEach(b => b.classList.toggle("hidden", !tabs.includes(b.dataset.tab)));
  edMd.value = a.md || "";
  edJson.value = a.jsonData != null ? JSON.stringify(a.jsonData, null, 2) : "";
  edJsonHlUpdate();
  ED.tableArr = a.tableArr ? a.tableArr.map(o => ({ ...o })) : null;
  if (ED.tableArr) edRenderTable();
  ED.preview = true; document.getElementById("ed-prev-toggle").classList.add("on");
  edPreviewUpdate();
  edModal.classList.remove("hidden");
  edSwitch(tabs[0]);
}
function closeEditor() { edModal.classList.add("hidden"); edFind.classList.remove("on"); }
document.getElementById("edit-btn").addEventListener("click", openEditor);
document.getElementById("ed-close").addEventListener("click", closeEditor);
document.getElementById("ed-cancel").addEventListener("click", closeEditor);
edModal.addEventListener("click", (e) => { if (e.target === edModal) closeEditor(); });
window.addEventListener("keydown", (e) => { if (e.key === "Escape" && !edModal.classList.contains("hidden")) closeEditor(); });
function edTableToCsv() {
  const arr = ED.tableArr || []; if (!arr.length) return "";
  const cols = ED.cols.length ? ED.cols : edColsOf(arr);
  const esc = v => `"${String(v == null ? "" : (typeof v === "object" ? JSON.stringify(v) : v)).replace(/"/g, '""')}"`;
  return [cols.join(",")].concat(arr.map(r => cols.map(c => esc(r[c])).join(","))).join("\n");
}
document.getElementById("ed-download").addEventListener("click", () => {
  const id = (currentSobre && currentSobre.job_id || "job").slice(0, 12);
  let content, mime, ext;
  if (ED.tab === "md") { content = edMd.value; mime = "text/markdown"; ext = "md"; }
  else if (ED.tab === "json") { content = edJson.value; mime = "application/json"; ext = "json"; }
  else { content = edTableToCsv(); mime = "text/csv"; ext = "csv"; }
  const blob = new Blob([content], { type: mime });
  const a = document.createElement("a"); a.href = URL.createObjectURL(blob);
  a.download = `fisherboy-${id}-editado.${ext}`; a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 2000);
});
document.getElementById("ed-save").addEventListener("click", () => {
  const s = currentSobre; if (!s) return;
  if (ED.src.md != null) s.content_md = edMd.value;
  if (ED.tab === "table") edSyncToJson();
  if (ED.src.jsonData != null) {
    let parsed;
    try { parsed = JSON.parse(edJson.value || "null"); }
    catch (e) { edSetErr("JSON inválido: " + e.message); edSwitch("json"); return; }
    if (s.content_json != null) s.content_json = parsed;
    if (Array.isArray(parsed) && s.meta && Array.isArray(s.meta.records)) s.meta.records = parsed;
    else if (s.content_json == null && Array.isArray(parsed) && s.meta) s.meta.records = parsed;
  }
  render(s);
  closeEditor();
});
