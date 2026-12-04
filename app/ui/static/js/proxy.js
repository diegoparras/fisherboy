/* Proxy de salida: pegado en cualquier formato, prueba y guardados. */

/* ---------- Proxy: pegado inteligente + probar + campos + guardados ---------- */
function parseProxy(raw) {
  let s = (raw || "").trim(); if (!s) return null;
  let scheme = "http";
  const m = s.match(/^(https?|socks5h?):\/\//i);
  if (m) { scheme = m[1].toLowerCase(); s = s.slice(m[0].length); }
  s = s.replace(/\/+$/, "");
  let user = "", pass = "", host = "", port = "";
  if (s.includes("@")) {
    const at = s.lastIndexOf("@"), creds = s.slice(0, at), hp = s.slice(at + 1);
    const ci = creds.indexOf(":"); user = ci >= 0 ? creds.slice(0, ci) : creds; pass = ci >= 0 ? creds.slice(ci + 1) : "";
    const parts = hp.split(":"); host = parts[0] || ""; port = parts[1] || "";
  } else {
    const parts = s.split(":");
    if (parts.length >= 4) { host = parts[0]; port = parts[1]; user = parts[2]; pass = parts.slice(3).join(":"); }
    else if (parts.length === 3) { host = parts[0]; port = parts[1]; user = parts[2]; }
    else if (parts.length === 2) { host = parts[0]; port = parts[1]; }
    else host = parts[0];
  }
  if (!host) return null;
  return { scheme, host, port, user, pass };
}
function buildProxyUrl(p) {
  if (!p || !p.host) return "";
  const cred = p.user ? `${encodeURIComponent(p.user)}${p.pass ? ":" + encodeURIComponent(p.pass) : ""}@` : "";
  return `${p.scheme || "http"}://${cred}${p.host}${p.port ? ":" + p.port : ""}`;
}
function proxyCanonical() {
  const fields = document.getElementById("proxy-fields");
  if (!fields.classList.contains("hidden") && document.getElementById("px-host").value.trim()) {
    const t = document.querySelector(".px-type-btn.on");
    return buildProxyUrl({
      scheme: t ? t.dataset.scheme : "http",
      host: document.getElementById("px-host").value.trim(),
      port: document.getElementById("px-port").value.trim(),
      user: document.getElementById("px-user").value.trim(),
      pass: document.getElementById("px-pass").value,
    });
  }
  return buildProxyUrl(parseProxy(document.getElementById("proxy").value));
}
const PX_CHK = `<svg class="ico" viewBox="0 0 24 24"><path d="M20 6 9 17l-5-5"/></svg>`;
const PX_BAD = `<svg class="ico" viewBox="0 0 24 24"><path d="M18 6 6 18M6 6l12 12"/></svg>`;
const PX_SPIN = `<svg class="ico" viewBox="0 0 24 24"><path d="M21 12a9 9 0 1 1-6.2-8.5"/></svg>`;
function proxyParsedChip() {
  const raw = document.getElementById("proxy").value.trim();
  if (!raw) return "";
  const p = parseProxy(raw);
  if (p && p.host && p.port) return `<span class="px-chip ok">${PX_CHK}entendido: <b>${escapeHtml(p.host)}:${escapeHtml(p.port)}</b>${p.user ? " · con usuario" : ""}</span>`;
  if (p && p.host && !p.port) return `<span class="px-chip bad">${PX_BAD}falta el puerto</span>`;
  return `<span class="px-chip bad">${PX_BAD}no entendí el formato</span>`;
}
function updateProxyChip() { document.getElementById("proxy-chips").innerHTML = proxyParsedChip(); }
document.getElementById("proxy").addEventListener("input", updateProxyChip);
document.getElementById("proxy-fields-toggle").addEventListener("click", () => document.getElementById("proxy-fields").classList.toggle("hidden"));
document.querySelectorAll(".px-type-btn").forEach(b => b.addEventListener("click", () => { document.querySelectorAll(".px-type-btn").forEach(x => x.classList.remove("on")); b.classList.add("on"); }));
document.getElementById("proxy-test").addEventListener("click", async () => {
  const url = proxyCanonical(), chips = document.getElementById("proxy-chips");
  if (!url) { chips.innerHTML = `<span class="px-chip bad">${PX_BAD}poné un proxy primero</span>`; return; }
  const btn = document.getElementById("proxy-test"); btn.disabled = true;
  chips.innerHTML = proxyParsedChip() + `<span class="px-chip run" id="px-testing">${PX_SPIN}probando…</span>`;
  try {
    const r = await fetch("/api/proxy/test", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ proxy: url }) });
    const d = await r.json();
    if (!r.ok) throw new Error(d.detail || "falló la prueba");
    const t = document.getElementById("px-testing");
    if (d.ok) {
      const cc = (d.country_code || d.country) ? ` (${escapeHtml(d.country_code || d.country)})` : "";
      t.outerHTML = `<span class="px-chip ok">${PX_CHK}funciona · salís por <b>${escapeHtml(d.ip)}</b>${cc} · ${d.ms} ms</span>`;
    } else {
      const ipHint = d.your_ip ? ` <b class="px-ip" title="Click para copiar">${escapeHtml(d.your_ip)}</b>` : "";
      t.outerHTML = `<span class="px-chip bad">${PX_BAD}${escapeHtml(d.error || "no responde")}${ipHint}</span>`;
      const ipEl = document.querySelector("#proxy-chips .px-ip");
      if (ipEl) ipEl.addEventListener("click", () => { try { navigator.clipboard.writeText(ipEl.textContent); ipEl.textContent += " ✓"; } catch (e) {} });
    }
  } catch (e) {
    const t = document.getElementById("px-testing"); if (t) t.outerHTML = `<span class="px-chip bad">${PX_BAD}${escapeHtml(e.message)}</span>`;
  } finally { btn.disabled = false; }
});
function loadSavedProxies() {
  let arr = []; try { arr = JSON.parse(localStorage.getItem("fb-proxies") || "[]"); } catch (e) {}
  const wrap = document.getElementById("proxy-saved"), lbl = document.getElementById("proxy-saved-lbl");
  lbl.textContent = arr.length ? "guardados:" : "";
  wrap.innerHTML = arr.map((p, i) => `<span class="px-saved" data-i="${i}"><svg class="ico" viewBox="0 0 24 24"><path d="M19 21l-7-5-7 5V5a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2z"/></svg>${escapeHtml(p.name)}<span class="px-del" data-del="${i}" title="borrar">×</span></span>`).join("");
  wrap.querySelectorAll(".px-saved").forEach(el => el.addEventListener("click", (e) => {
    if (e.target.dataset.del != null) { arr.splice(+e.target.dataset.del, 1); localStorage.setItem("fb-proxies", JSON.stringify(arr)); loadSavedProxies(); return; }
    document.getElementById("proxy").value = arr[+el.dataset.i].url; updateProxyChip();
  }));
}
document.getElementById("proxy-save").addEventListener("click", () => {
  const url = proxyCanonical();
  if (!url) { document.getElementById("proxy-chips").innerHTML = `<span class="px-chip bad">${PX_BAD}poné un proxy para guardar</span>`; return; }
  const name = (window.prompt("Nombre para este proxy:", "Residencial AR") || "").trim(); if (!name) return;
  let arr = []; try { arr = JSON.parse(localStorage.getItem("fb-proxies") || "[]"); } catch (e) {}
  arr.push({ name, url }); try { localStorage.setItem("fb-proxies", JSON.stringify(arr)); } catch (e) {}
  loadSavedProxies();
});
loadSavedProxies();
