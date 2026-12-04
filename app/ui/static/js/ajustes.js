/* Ajustes del servidor que sólo ve dios: navegador en la nube y modelo de IA. */

/* ---------- Browser en la nube (Cloudflare) — solo dios ---------- */
(async function initCloudflare() {
  const block = document.getElementById("cf-block");
  if (!block) return;
  let cfg;
  try {
    const r = await fetch("/api/cloudflare/config");
    if (!r.ok) return;   // no dios / sin sesión → queda oculto
    cfg = await r.json();
  } catch (e) { return; }
  block.classList.remove("hidden");
  const enabled = document.getElementById("cf-enabled");
  const account = document.getElementById("cf-account");
  const token = document.getElementById("cf-token");
  const status = document.getElementById("cf-status");
  const TOK_PH = "•••••• (guardado — dejá vacío para conservarlo)";
  enabled.checked = !!cfg.enabled;
  account.value = cfg.account_id || "";
  if (cfg.has_token) token.placeholder = TOK_PH;
  if (cfg.env_fallback) { status.className = "help cf-status"; status.textContent = "Hay credenciales en el entorno (fallback)."; }
  document.getElementById("cf-save").addEventListener("click", async () => {
    status.className = "help cf-status"; status.textContent = "Guardando…";
    try {
      const r = await fetch("/api/cloudflare/config", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ enabled: enabled.checked, account_id: account.value.trim(), api_token: token.value.trim() }) });
      const d = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(d.detail || "no se pudo guardar");
      token.value = ""; if (d.has_token) token.placeholder = TOK_PH;
      status.className = "help cf-status ok"; status.textContent = "Guardado · " + (d.enabled ? "activado" : "apagado");
    } catch (e) { status.className = "help cf-status bad"; status.textContent = e.message; }
  });
  document.getElementById("cf-test").addEventListener("click", async () => {
    status.className = "help cf-status"; status.textContent = "Probando con example.com…";
    try {
      const r = await fetch("/api/cloudflare/test", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ account_id: account.value.trim(), api_token: token.value.trim() }) });
      const d = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(d.detail || "error");
      if (d.ok) { status.className = "help cf-status ok"; status.textContent = `Anduvo · ${d.ms} ms · HTTP ${d.status}${d.title ? " · " + d.title : ""}`; }
      else { status.className = "help cf-status bad"; status.textContent = d.error || "no anduvo"; }
    } catch (e) { status.className = "help cf-status bad"; status.textContent = e.message; }
  });
})();

/* ---------- Modelo de IA — solo dios ---------- */
(function initModeloIA() {
  const modal = document.getElementById("iaModal");
  const abrirBtn = document.getElementById("iaBtn");
  if (!modal || !abrirBtn) return;
  const el = (id) => document.getElementById(id);
  const prov = el("ia-proveedor"), url = el("ia-url"), modelo = el("ia-modelo"), clave = el("ia-clave");
  const estadoEl = el("ia-estado"), avisosEl = el("ia-avisos"), nota = el("ia-clave-nota"), status = el("ia-status");
  const volver = el("ia-volver"), probar = el("ia-probar"), guardar = el("ia-guardar");
  const NOMBRES = { openrouter: "OpenRouter", openai: "OpenAI", anthropic: "Anthropic" };
  const ESTADOS = { pantalla: "ia.estado.pantalla", entorno: "ia.estado.entorno", ninguno: "ia.estado.ninguno" };
  const AVISO = "ia.aviso.";                                  // + el código que manda el servidor
  const SE_LIMPIAN = ["archivo_roto", "clave_ilegible", "sin_clave"];   // avisos que «volver» resuelve
  let E = null;            // lo último que contó el servidor
  let confirmaHasta = 0;   // «volver» pide un segundo toque antes de este instante
  let armadoEn = 0;        // cuándo fue el primer toque (un doble clic no confirma solo)
  let pendientes = 0;      // pedidos en vuelo: los botones vuelven cuando no queda ninguno

  const sinBarra = (s) => (s || "").trim().replace(/\/+$/, "");
  const nombre = (p) => NOMBRES[p] || (p === "otro" ? T("ia.prov.otro") : p);
  // Reemplazo literal: lo que viene del servidor no pasa por el motor de patrones.
  const conHueco = (texto, hueco, valor) => texto.split("{" + hueco + "}").join(valor);
  function decir(txt, clase) {
    status.className = "help ia-status" + (clase ? " " + clase : "");
    status.textContent = txt || "";
  }
  function habilitar() {
    const libre = !pendientes && !!E;
    probar.disabled = guardar.disabled = !libre;
    volver.disabled = !libre || !(E.origen === "pantalla" || E.avisos.some(a => SE_LIMPIAN.includes(a)));
  }
  function ocupado(si) {
    pendientes = Math.max(0, pendientes + (si ? 1 : -1));
    habilitar();
  }
  function desarmar() { confirmaHasta = 0; volver.textContent = T("ia.volver"); }

  // ¿Lo elegido manda la clave al mismo lugar que hoy? Si no, hay que escribirla de nuevo.
  function mismoDestino() {
    if (!E || !E.clave.configurada || prov.value !== E.proveedor) return false;
    return prov.value !== "otro" || sinBarra(url.value) === sinBarra(E.base_url);
  }
  function pintarNota() {
    let txt = clave.value ? "" : T("ia.clave.hacefalta");   // ya la está escribiendo
    if (mismoDestino()) {
      const fin = E.clave.termina_en ? conHueco(T("ia.clave.fin"), "fin", E.clave.termina_en) : "";
      txt = conHueco(T(E.clave.origen === "entorno" ? "ia.clave.delServidor" : "ia.clave.guardada"), "fin", fin);
    }
    nota.textContent = txt;
  }
  function alElegirProveedor() {
    const p = prov.value, esOtro = p === "otro";
    el("ia-url-fila").classList.toggle("hidden", p === "anthropic");
    url.readOnly = !esOtro;
    url.value = esOtro ? (E.proveedor === "otro" ? E.base_url : "") : (E.proveedores[p] || "");
    modelo.value = p === E.proveedor ? E.modelo : (E.sugeridos[p] || "");
    modelo.placeholder = E.sugeridos[p] || "";
    pintarNota();
  }
  function pintar(e) {
    E = e;
    const base = T(ESTADOS[e.origen] || ESTADOS.ninguno);
    estadoEl.textContent = e.modelo ? base + ": " + nombre(e.proveedor) + " · " + e.modelo : base;
    avisosEl.replaceChildren(...e.avisos.map(c => {
      const li = document.createElement("li"); li.textContent = T(AVISO + c); return li;
    }));
    avisosEl.classList.toggle("hidden", !e.avisos.length);
    prov.replaceChildren(...Object.keys(e.proveedores).map(p => {
      const o = document.createElement("option"); o.value = p; o.textContent = nombre(p); return o;
    }));
    prov.value = e.proveedor || "openrouter";
    clave.value = "";
    clave.disabled = !e.puede_guardar_clave;
    alElegirProveedor();
    desarmar();
    habilitar();
  }

  async function pedir(metodo, ruta, cuerpo) {
    const op = { method: metodo };
    if (cuerpo) { op.headers = { "Content-Type": "application/json" }; op.body = JSON.stringify(cuerpo); }
    const r = await fetch(ruta, op);
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(typeof d.detail === "string" ? d.detail : T("ia.error"));
    return d;
  }
  const cuerpo = () => ({ proveedor: prov.value, base_url: prov.value === "otro" ? url.value.trim() : "",
                          modelo: modelo.value.trim(), clave: clave.value.trim() });

  async function abrir() {
    closeMenu();
    modal.classList.remove("hidden");
    ocupado(true); decir(T("ia.cargando"));
    try { pintar(await pedir("GET", "/api/ajustes/ia")); decir(""); }
    catch (e) { decir(e.message, "bad"); }
    ocupado(false);
  }
  function cerrar() { modal.classList.add("hidden"); clave.value = ""; desarmar(); }

  probar.addEventListener("click", async () => {
    ocupado(true); decir(T("ia.probando"));
    try {
      const d = await pedir("POST", "/api/ajustes/ia/probar", cuerpo());
      if (d.ok) decir(T("ia.anduvo", { ms: d.ms }), "ok");
      else decir(T("ia.noAnduvo") + " " + (d.detalle || ""), "bad");
    } catch (e) { decir(e.message, "bad"); }
    ocupado(false);
  });
  guardar.addEventListener("click", async () => {
    ocupado(true); decir(T("ia.guardando"));
    try { pintar(await pedir("PUT", "/api/ajustes/ia", cuerpo())); decir(T("ia.guardado"), "ok"); }
    catch (e) { decir(e.message, "bad"); }
    ocupado(false);
  });
  volver.addEventListener("click", async () => {
    if (Date.now() > confirmaHasta) {            // primer toque: pedir confirmación
      armadoEn = Date.now();
      confirmaHasta = armadoEn + 5000;
      volver.textContent = T("ia.volver.confirmar");
      setTimeout(() => { if (confirmaHasta && Date.now() >= confirmaHasta) desarmar(); }, 5100);
      return;
    }
    if (Date.now() - armadoEn < 600) return;     // segundo golpe de un doble clic: no cuenta
    desarmar(); ocupado(true);
    try { pintar(await pedir("DELETE", "/api/ajustes/ia")); decir(T("ia.vuelto"), "ok"); }
    catch (e) { decir(e.message, "bad"); }
    ocupado(false);
  });
  prov.addEventListener("change", alElegirProveedor);
  url.addEventListener("input", pintarNota);
  clave.addEventListener("input", pintarNota);
  abrirBtn.addEventListener("click", abrir);
  el("ia-close").addEventListener("click", cerrar);
  // No se cierra tocando afuera: es un formulario, y soltar el mouse fuera de la tarjeta
  // al seleccionar un texto lo cerraría con lo escrito adentro.
  window.addEventListener("keydown", (e) => { if (e.key === "Escape" && !modal.classList.contains("hidden")) cerrar(); });
})();
