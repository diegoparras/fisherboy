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
  const escrito = document.getElementById("proxy").value.trim();
  if (/^(guardado|proton):/i.test(escrito)) return escrito;      // el servidor sabe cuál es
  return buildProxyUrl(parseProxy(escrito));
}
const PX_CHK = `<svg class="ico" viewBox="0 0 24 24"><path d="M20 6 9 17l-5-5"/></svg>`;
const PX_BAD = `<svg class="ico" viewBox="0 0 24 24"><path d="M18 6 6 18M6 6l12 12"/></svg>`;
const PX_SPIN = `<svg class="ico" viewBox="0 0 24 24"><path d="M21 12a9 9 0 1 1-6.2-8.5"/></svg>`;
function proxyParsedChip() {
  const raw = document.getElementById("proxy").value.trim();
  if (!raw) return "";
  if (/^guardado:/i.test(raw)) {
    const g = proxyGuardado(raw.slice(9).trim());
    return `<span class="px-chip ${g ? "ok" : "bad"}">${g ? PX_CHK : PX_BAD}${escapeHtml(g ? T("proxy.usando", { nombre: g.nombre, servidor: g.servidor || "" }) : T("proxy.noEsta"))}</span>`;
  }
  if (/^proton:/i.test(raw)) {
    const donde = vpnNombre(raw.slice(7).trim());
    return `<span class="px-chip ${donde ? "ok" : "bad"}">${donde ? PX_CHK : PX_BAD}${escapeHtml(donde ? T("vpn.usando", { donde }) : T("vpn.noEsta"))}</span>`;
  }
  const p = parseProxy(raw);
  if (p && p.host && p.port) return `<span class="px-chip ok">${PX_CHK}entendido: <b>${escapeHtml(p.host)}:${escapeHtml(p.port)}</b>${p.user ? " · con usuario" : ""}</span>`;
  if (p && p.host && !p.port) return `<span class="px-chip bad">${PX_BAD}falta el puerto</span>`;
  return `<span class="px-chip bad">${PX_BAD}no entendí el formato</span>`;
}
function updateProxyChip() {
  document.getElementById("proxy-chips").innerHTML = proxyParsedChip();
  if (window.vpnPintar) window.vpnPintar();
}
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
/* ---------- Proton VPN: país y servidor ---------- */
// Lo elegido se escribe en el mismo campo (`proton:AR`, `proton:AR-53`): así viaja como cualquier
// proxy, en trabajos, lotes, programados y descargas. Las listas siguen a lo que diga el campo.
(function initVpn() {
  const fila = document.getElementById("vpn-fila"), campo = document.getElementById("proxy");
  const selPais = document.getElementById("vpn-pais"), selServidor = document.getElementById("vpn-servidor");
  const otra = document.getElementById("vpn-otra");
  let paises = [], vuelta = 0, pintado = "";

  const nombreDe = (p) => {
    try { return new Intl.DisplayNames([window.I18N.lang], { type: "region" }).of(p.codigo) || p.nombre; }
    catch (e) { return p.nombre; }
  };
  const visible = (id) => id.replace(/-(\d+)$/, "#$1");      // como lo escribe Proton: AR#53
  // Qué hay elegido en el campo: { pais, servidor } (servidor "" = automático), o null.
  const elegido = (texto) => {
    const id = texto.trim().toUpperCase().replace("#", "-");
    const pais = paises.find((p) => p.codigo === id || p.servidores.some((s) => s.id === id));
    return pais ? { pais, servidor: pais.codigo === id ? "" : id } : null;
  };
  const actual = () => (/^proton:/i.test(campo.value.trim()) ? elegido(campo.value.trim().slice(7)) : null);
  const poner = (valor) => {
    document.getElementById("proxy-fields").classList.add("hidden");      // si no, ganan los campos separados
    campo.value = valor;
    campo.dispatchEvent(new Event("input", { bubbles: true }));
  };
  const opcion = (valor, texto) => { const o = document.createElement("option"); o.value = valor; o.textContent = texto; return o; };

  window.vpnNombre = (texto) => {
    const e = elegido(texto);
    return e && `${nombreDe(e.pais)} · ${e.servidor ? visible(e.servidor) : T("vpn.auto")}`;
  };
  window.vpnPintar = () => {
    fila.classList.toggle("hidden", !paises.length);
    if (!paises.length) return;
    const clave = window.I18N.lang + paises.length;
    if (pintado !== clave) {                 // los nombres dependen del idioma
      pintado = clave;
      const orden = paises.map((p) => [p.codigo, nombreDe(p)]).sort((a, b) => a[1].localeCompare(b[1], window.I18N.lang));
      selPais.replaceChildren(opcion("", T("vpn.sin")), ...orden.map(([c, n]) => opcion(c, n)));
    }
    const e = actual();
    selPais.value = e ? e.pais.codigo : "";
    selServidor.replaceChildren(opcion("", T("vpn.auto")), ...(e ? e.pais.servidores.map((s) =>
      opcion(s.id, visible(s.id) + (s.ciudad ? ` · ${s.ciudad}` : ""))) : []));
    selServidor.value = e ? e.servidor : "";
    selServidor.disabled = !e;
    otra.disabled = !e || e.pais.servidores.length < 2;
  };
  selPais.addEventListener("change", () => poner(selPais.value ? "proton:" + selPais.value : ""));
  selServidor.addEventListener("change", () => poner("proton:" + (selServidor.value || selPais.value)));
  // Otra IP del mismo país: otro servidor. Se prueba enseguida, para ver cuál quedó.
  otra.addEventListener("click", () => {
    const e = actual();
    if (!e) return;
    const resto = e.pais.servidores.filter((s) => s.id !== e.servidor);
    poner("proton:" + resto[Math.floor(Math.random() * resto.length)].id);
    document.getElementById("proxy-test").click();
  });
  window.vpnCargar = async () => {
    const mia = ++vuelta;
    let lista = [];
    if (CAPS && CAPS.proxy) {
      try {
        const r = await fetch("/api/vpn");
        if (r.ok) lista = (await r.json()).paises || [];
      } catch (e) { /* sin la lista no se ofrece */ }
    }
    if (mia !== vuelta) return;
    paises = lista; pintado = "";
    updateProxyChip();
  };
  window.vpnOlvidar = () => {
    vuelta++;
    paises = [];
    if (/^proton:/i.test(campo.value.trim())) campo.value = "";
    updateProxyChip();
  };
})();
/* ---------- guardados: en el servidor, cifrados; sin dónde guardar, en este navegador ---------- */
// Uno del servidor se usa por su nombre (`guardado:casa`): su usuario y su clave no vuelven acá.
(function initProxiesGuardados() {
  const caja = document.getElementById("proxy-saved"), campo = document.getElementById("proxy");
  const MARCA = `<svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M19 21l-7-5-7 5V5a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2z"/></svg>`;
  let remotos = [], enServidor = false, vuelta = 0;

  const locales = () => { try { return JSON.parse(localStorage.getItem("fb-proxies") || "[]"); } catch (e) { return []; } };
  const guardarLocales = (arr) => { try { localStorage.setItem("fb-proxies", JSON.stringify(arr)); } catch (e) {} };
  const decir = (texto, bien) => {
    document.getElementById("proxy-chips").innerHTML = `<span class="px-chip ${bien ? "ok" : "bad"}">${bien ? PX_CHK : PX_BAD}${escapeHtml(texto)}</span>`;
  };
  const pedir = async (ruta, opts) => {
    const r = await fetch("/api/proxies" + ruta, opts);
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(typeof d.detail === "string" ? d.detail : T("proxy.noGuardo"));
    return d;
  };
  const alServidor = (nombre, proxy) => pedir("", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ nombre, proxy }) });

  function pintar() {
    const aca = locales();
    const chip = (nombre, dato, detalle, mal) => {
      const quitar = escapeHtml(T("proxy.borrar", { nombre }));
      return `<span class="px-saved${mal ? " mal" : ""}" ${dato}><button type="button" class="px-usar" title="${escapeHtml(detalle)}">${MARCA}${escapeHtml(nombre)}</button><button type="button" class="px-del" title="${quitar}" aria-label="${quitar}">×</button></span>`;
    };
    const chips = remotos.map((p) => chip(p.nombre, `data-id="${escapeHtml(p.id)}"`, p.legible ? p.servidor : T("proxy.ilegible"), !p.legible))
      .concat(aca.map((p, i) => chip(p.name, `data-i="${i}"`, T("proxy.local"))));
    const pasar = enServidor && aca.length
      ? `<button type="button" class="proxy-link" data-pasar>${escapeHtml(T("proxy.pasar", { n: aca.length }))}</button>` : "";
    caja.classList.toggle("hidden", !chips.length);
    caja.innerHTML = `<span class="guardados-lbl">${escapeHtml(T("proxy.guardados"))}</span>${chips.join("")}${pasar}`;
  }
  async function cargar() {
    const mia = ++vuelta;
    remotos = []; enServidor = false;
    if (CAPS && CAPS.proxy) {
      try {
        const d = await pedir("");
        if (mia !== vuelta) return;
        remotos = d.proxies || []; enServidor = !!d.disponible;
      } catch (e) { if (mia !== vuelta) return; }
    }
    pintar();
  }
  window.proxyGuardado = (nombre) => remotos.find((p) => p.nombre.toLowerCase() === nombre.toLowerCase());

  caja.addEventListener("click", async (e) => {
    const el = e.target.closest(".px-saved");
    if (e.target.closest("[data-pasar]")) {
      let quedan = [], error = "";
      for (const p of locales()) {
        try { await alServidor(p.name, p.url); } catch (err) { quedan.push(p); error = err.message; }
      }
      guardarLocales(quedan);
      await cargar();
      decir(error || T("proxy.pasados"), !error);
      return;
    }
    if (!el) return;
    const local = el.dataset.i != null ? locales()[+el.dataset.i] : null;
    const remoto = remotos.find((p) => p.id === el.dataset.id);
    if (!local && !remoto) return;
    const nombre = local ? local.name : remoto.nombre;
    if (e.target.closest(".px-del")) {
      warnModal(T("proxy.borrar.tit"), T("proxy.borrar.cuerpo", { nombre }), async () => {
        if (local) guardarLocales(locales().filter((_, i) => i !== +el.dataset.i));
        else {
          try {
            const r = await fetch("/api/proxies/" + encodeURIComponent(remoto.id), { method: "DELETE" });
            if (!r.ok && r.status !== 404) throw new Error();
          } catch (err) { decir(T("proxy.noBorro")); return; }
          if (campo.value.trim().toLowerCase() === "guardado:" + nombre.toLowerCase()) { campo.value = ""; updateProxyChip(); }
        }
        await cargar();
      }, T("ses.borrar"));
      return;
    }
    if (remoto && !remoto.legible) { decir(T("proxy.ilegible")); return; }
    document.getElementById("proxy-fields").classList.add("hidden");      // si no, ganan los campos separados
    campo.value = local ? local.url : "guardado:" + nombre;
    campo.dispatchEvent(new Event("input", { bubbles: true }));
  });
  document.getElementById("proxy-save").addEventListener("click", async () => {
    const url = proxyCanonical();
    if (!url) { decir(T("proxy.falta")); return; }
    if (/^guardado:/i.test(url)) { decir(T("proxy.yaEsta"), true); return; }
    if (/^proton:/i.test(url)) { decir(T("vpn.noGuardar"), true); return; }
    const nombre = (window.prompt(T("proxy.nombre"), "Residencial AR") || "").trim();
    if (!nombre) return;
    if (!enServidor) {
      guardarLocales([...locales().filter((p) => p.name !== nombre), { name: nombre, url }]);
      pintar();
      return;
    }
    try {
      const p = await alServidor(nombre, url);
      await cargar();
      document.getElementById("proxy-fields").classList.add("hidden");
      campo.value = "guardado:" + p.nombre;
      campo.dispatchEvent(new Event("input", { bubbles: true }));
    } catch (e) { decir(e.message); }
  });
  window.proxiesCargar = cargar;
  window.proxiesTraducir = () => { pintar(); updateProxyChip(); };
  window.proxiesOlvidar = () => {
    vuelta++;
    remotos = []; enServidor = false;
    if (/^guardado:/i.test(campo.value.trim())) { campo.value = ""; updateProxyChip(); }
    pintar();
  };
})();
