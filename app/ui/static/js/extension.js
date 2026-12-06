/* La extensión de Chrome: bajarla, los navegadores vinculados (/api/extension/vinculos) y la
   vista «vincular», a donde la lleva la extensión para recibir su token. El token sólo pasa de
   la respuesta del servidor a la extensión: no se guarda ni se muestra. */

(function initExtension() {
  const caja = document.getElementById("ext-tabla");
  if (!caja) return;
  const el = (id) => document.getElementById(id);
  const falta = el("ext-falta"), aviso = el("ext-aviso"), resumen = el("ext-resumen");
  const todosCaja = el("ext-todos"), todosCheck = el("ext-todos-check");
  const REVOCAR = `<svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="m5.7 5.7 12.6 12.6"/></svg>`;
  // La tabla guarda esta misma lista: se cambia su contenido, nunca se reemplaza.
  const filas = [];
  let montada = null;             // con qué columnas está: "propios" | "todos"
  let vuelta = 0;                 // sube al cerrar sesión: lo que llegue después no se pinta

  function decir(caja_, texto) {
    caja_.textContent = texto || "";
    caja_.classList.toggle("hidden", !texto);
  }
  const avisar = (texto) => decir(aviso, texto);
  const esDios = () => !!(SESION && SESION.rol === "dios");

  function traducir() {
    filas.forEach((f) => {
      f.creadoTxt = f.creado ? tablaFecha(f.creado) : "—";
      f.venceTxt = f.vence ? tablaFecha(f.vence) : "—";
    });
    resumen.textContent = T("ext.resumen", { n: filas.length });
  }
  function celda(f, col) {
    if (col === "acciones") {
      const nombre = tablaEsc(T("ext.revocar"));
      return `<span class="facts"><button type="button" class="fbtn ghost peligro" data-ext="revocar" data-id="${tablaEsc(f.id)}" data-nombre="${tablaEsc(f.nombre)}" title="${nombre}" aria-label="${nombre}">${REVOCAR}</button></span>`;
    }
    return tablaEsc(f[col]);
  }
  function columnas(todos) {
    return [
      { clave: "nombre", titulo: "tabla.col.nombre", orden: "texto" },
      ...(todos ? [{ clave: "quien", titulo: "tabla.col.quien", orden: "texto", clase: "mono" }] : []),
      { clave: "creadoTxt", titulo: "tabla.col.creado", orden: "texto", filtro: false },
      { clave: "venceTxt", titulo: "tabla.col.vence", orden: "texto", filtro: false },
      { clave: "acciones", titulo: "tabla.col.acciones", orden: false, filtro: false },
    ];
  }

  async function cargar() {
    const mia = vuelta;
    const todos = esDios() && todosCheck.checked;
    let d;
    try {
      const r = await fetch("/api/extension/vinculos" + (todos ? "?todos=1" : ""));
      if (!r.ok) throw new Error(String(r.status));
      d = await r.json();
    } catch (e) {
      if (mia !== vuelta) return;
      avisar(T("ext.error"));
      return;
    }
    if (mia !== vuelta) return;
    falta.classList.toggle("hidden", d.disponible !== false);
    filas.splice(0, filas.length, ...(d.vinculos || []).map((v) => ({ ...v })));
    traducir();
    const modo = todos ? "todos" : "propios";
    if (montada === modo) { repintarTabla(caja); return; }
    montarTabla(caja, { id: "vinculos", columnas: columnas(todos), filas, celda });
    montada = modo;
  }

  caja.addEventListener("click", (e) => {
    const b = e.target.closest("button[data-ext='revocar']");
    if (!b) return;
    const { id, nombre } = b.dataset;
    warnModal(T("ext.revocar.tit"), T("ext.revocar.cuerpo", { nombre }), async () => {
      avisar("");
      try {
        const r = await fetch("/api/extension/vinculos/" + encodeURIComponent(id), { method: "DELETE" });
        if (!r.ok && r.status !== 404) throw new Error(String(r.status));   // 404: ya no estaba
      } catch (err) { avisar(T("ext.noRevoco")); return; }
      await cargar();
    }, T("ext.revocar"));
  });
  todosCheck.addEventListener("change", cargar);

  el("extBtn").addEventListener("click", () => { closeMenu(); irA("extension"); });
  alEntrar("extension", () => {
    todosCaja.classList.toggle("hidden", !esDios());
    if (!esDios()) todosCheck.checked = false;
    avisar("");
    cargar();
  });

  /* ---------- vincular ---------- */
  const vForm = el("vin-form"), vNombre = el("vin-nombre"), vOk = el("vin-ok");
  const vAviso = el("vin-aviso"), vListo = el("vin-listo"), vRol = el("vin-rol");
  let pedido = null;              // { ext, codigo } de la ruta, si son válidos
  let vClave = null;              // la ruta ya leída: un /api/me nuevo no vuelve a armar el formulario

  function pintarRol() {
    vRol.textContent = T("ext.vin.rol", { rol: SESION ? SESION.rol : "" });
  }

  alParametros("vincular", (ps) => {
    const ext = ps.get("ext") || "", codigo = ps.get("codigo") || "";
    const clave = ext + "|" + codigo;
    if (clave === vClave) return;
    vClave = clave;
    vListo.classList.add("hidden");
    decir(vAviso, "");
    // El id de una extensión de Chrome: 32 letras de la a a la p. El código, el que generó ella.
    const valido = /^[a-p]{32}$/.test(ext) && /^[0-9a-f]{32}$/.test(codigo);
    pedido = valido ? { ext, codigo } : null;
    vForm.classList.toggle("hidden", !valido);
    if (!valido) { decir(vAviso, T("ext.vin.invalido")); return; }
    vNombre.value = "Chrome";
    vOk.disabled = false;
    pintarRol();
  });
  alSalir("vincular", () => { vClave = null; pedido = null; });

  // La página le pasa el token a la extensión, y a ninguna otra: el id viene de la ruta y la
  // extensión sólo lo acepta si este origen es su Fisherboy y el código es el que ella generó.
  function hablarConLaExtension(ext, mensaje) {
    return new Promise((resolver) => {
      const rt = window.chrome && window.chrome.runtime;
      if (!rt || typeof rt.sendMessage !== "function") { resolver(false); return; }
      let listo = false;
      const fin = (ok) => { if (!listo) { listo = true; resolver(ok); } };
      setTimeout(() => fin(false), 5000);
      try {
        rt.sendMessage(ext, mensaje, (resp) => {
          void rt.lastError;      // leerlo evita el aviso de Chrome si la extensión no está
          fin(!!(resp && resp.ok));
        });
      } catch (e) { fin(false); }
    });
  }

  vForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!pedido) return;
    const { ext, codigo } = pedido;
    vOk.disabled = true;
    decir(vAviso, "");
    let d;
    try {
      const r = await fetch("/api/extension/vincular", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ nombre: vNombre.value.trim() || "Chrome" }),
      });
      d = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error((d && d.detail) || String(r.status));
    } catch (err) {
      decir(vAviso, T("ext.vin.error", { detalle: err.message }));
      vOk.disabled = false;
      return;
    }
    const ok = await hablarConLaExtension(ext, { tipo: "vinculo", codigo, token: d.token, vence: d.vence });
    if (!ok) {
      // Sin nadie que lo reciba, el vínculo recién hecho no sirve: se borra.
      try { await fetch("/api/extension/vinculos/" + encodeURIComponent(d.id), { method: "DELETE" }); } catch (err) {}
      decir(vAviso, T("ext.vin.sinExtension"));
      vOk.disabled = false;
      return;
    }
    pedido = null;
    vForm.classList.add("hidden");
    vListo.classList.remove("hidden");
  });
  el("vin-no").addEventListener("click", () => { pedido = null; irA(VISTA_INICIAL); });

  window.extensionOlvidar = () => {
    vuelta++;
    filas.length = 0;
    resumen.textContent = "";
    avisar("");
    todosCheck.checked = false;
    if (montada) repintarTabla(caja);
    pedido = null;
    vClave = null;
    vForm.classList.add("hidden");
    vListo.classList.add("hidden");
    decir(vAviso, "");
  };
  // Al cambiar de idioma (lo llama `reapplyI18n` antes de repintar las tablas).
  window.extensionTraducir = () => {
    if (montada) traducir();
    if (pedido) pintarRol();
  };
})();
