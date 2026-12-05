/* El historial: lo que quedó guardado de lo scrapeado. Se puede volver a ver, bajar, volver a
   lanzar y borrar. Los datos salen de /api/historial; cada uno ve sólo lo suyo. */

(function initHistorial() {
  const caja = document.getElementById("hist-tabla");
  if (!caja) return;
  const el = (id) => document.getElementById(id);
  const sinAlmacen = el("hist-sin-almacen"), cuerpo = el("hist-cuerpo"), resumen = el("hist-resumen");
  const aviso = el("hist-aviso"), botonTodo = el("hist-borrar-todo");
  const TIPOS = { "una-pagina": "unaPagina", "rastrear": "rastrear", "redes": "redes" };
  const svg = (d) => `<svg class="ico" viewBox="0 0 24 24" aria-hidden="true">${d}</svg>`;
  const ACCIONES = [
    ["ver", "hist.ver", svg(`<path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7-10-7-10-7z"/><circle cx="12" cy="12" r="3"/>`)],
    ["bajar", "hist.bajar", svg(`<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4M7 10l5 5 5-5M12 15V3"/>`)],
    ["relanzar", "hist.relanzar", svg(`<path d="M3 12a9 9 0 1 0 3-6.7L3 8"/><path d="M3 3v5h5"/>`)],
    ["programar", "hist.programar", svg(`<circle cx="12" cy="13" r="8"/><path d="M12 9v4l2.5 2.5M9 2h6M12 2v3"/>`)],
    ["borrar", "hist.borrar", svg(`<path d="M3 6h18M8 6V4h8v2M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6M10 11v6M14 11v6"/>`)],
  ];
  let filas = [], topes = { dias: 0, maximo: 0 }, hayTabla = false;

  /* ---------- cómo se muestra cada dato ---------- */
  const cuando = tablaFecha, tamano = tablaTamano;
  // Los textos que dependen del idioma viven en la fila: así el filtro busca lo que se lee.
  function traducir() {
    filas.forEach((f) => {
      // Lo que vino de un lote lo dice: fue una página, pero no se pidió suelta.
      // Una sesión de agente no es un scrapeo: lo dice con el nombre del grupo.
      f.tipo = f.vista === "agente" ? T("nav.g.agente")
        : T("nav.v." + (f.origen === "lote" ? "lote" : TIPOS[f.vista] || TIPOS["una-pagina"]));
      f.estadoTxt = T("status." + f.estado) + (f.sin_contenido ? " " + T("hist.sinContenido.corto") : "");
    });
    pintarResumen();
  }
  function pintarResumen() {
    resumen.textContent = T("hist.resumen", {
      n: filas.length, tam: tamano(filas.reduce((s, f) => s + (Number(f.bytes) || 0), 0)),
      dias: topes.dias, maximo: topes.maximo,
    });
    botonTodo.classList.toggle("hidden", !filas.length);
  }
  function avisar(texto) {
    aviso.textContent = texto || "";
    aviso.classList.toggle("hidden", !texto);
  }

  function celda(f, col) {
    if (col === "cuando") return `<span class="hist-cuando">${tablaEsc(f.cuando)}</span>`;
    if (col === "url") {
      const u = tablaEsc(f.url);
      // Sólo una dirección web se vuelve enlace: lo demás queda como texto.
      return /^https?:\/\//i.test(f.url || "")
        ? `<a class="link hist-url" href="${u}" target="_blank" rel="noopener noreferrer" title="${u}">${u}</a>`
        : `<span class="hist-url" title="${u}">${u}</span>`;
    }
    if (col === "tipo") return `<span class="hist-tipo">${tablaEsc(f.tipo)}</span>`;
    if (col === "estadoTxt") {
      const nota = f.sin_contenido ? ` <span class="hist-nota">${tablaEsc(T("hist.sinContenido.corto"))}</span>` : "";
      return `<span class="hist-estado ${f.estado === "ok" ? "ok" : "error"}">${tablaEsc(T("status." + f.estado))}</span>${nota}`;
    }
    if (col === "bytes") return tablaEsc(tamano(f.bytes));
    // «Programar este trabajo» sólo para quien puede programar en este servidor.
    // Tampoco una sesión de agente: no es un trabajo que se pueda repetir solo.
    const programa = !!(window.progPuede && window.progPuede()) && f.vista !== "agente";
    return `<span class="facts">` + ACCIONES.filter(([accion]) => accion !== "programar" || programa).map(([accion, clave, icono]) => {
      const nombre = tablaEsc(T(clave));
      return `<button type="button" class="fbtn ghost${accion === "borrar" ? " peligro" : ""}" data-hist="${accion}" data-id="${tablaEsc(f.id)}" title="${nombre}" aria-label="${nombre}">${icono}</button>`;
    }).join("") + `</span>`;
  }

  /* ---------- cargar ---------- */
  async function cargar() {
    avisar("");
    avisoRelanzar("");
    let d;
    try {
      const r = await fetch("/api/historial");
      if (!r.ok) throw new Error(String(r.status));
      d = await r.json();
    } catch (e) {
      cuerpo.classList.add("hidden");
      sinAlmacen.classList.add("hidden");
      avisar(T("hist.error"));
      return;
    }
    const hay = d.disponible !== false;
    sinAlmacen.classList.toggle("hidden", hay);
    cuerpo.classList.toggle("hidden", !hay);
    if (!hay) return;
    topes = d.topes || topes;
    filas = (d.filas || []).map((f) => ({ ...f, cuando: cuando(f.terminado_en) }));
    traducir();
    montarTabla(caja, {
      id: "historial",
      columnas: [
        { clave: "cuando", titulo: "tabla.col.cuando", orden: "texto" },
        { clave: "url", titulo: "tabla.col.direccion", orden: "texto", clase: "mono hist-dir" },
        { clave: "tipo", titulo: "tabla.col.tipo", orden: "texto" },
        { clave: "estadoTxt", titulo: "tabla.col.estado", orden: "texto" },
        { clave: "bytes", titulo: "tabla.col.tamano", orden: "numero", filtro: false, clase: "num" },
        { clave: "acciones", titulo: "tabla.col.acciones", orden: false, filtro: false },
      ],
      filas, celda,
    });
    hayTabla = true;
  }
  // Sacar filas sin rearmar la tabla: el filtro, el orden y la página quedan como estaban.
  function quitar(ids) {
    for (let i = filas.length - 1; i >= 0; i--) if (ids.includes(filas[i].id)) filas.splice(i, 1);
    pintarResumen();
    repintarTablas();
  }

  /* ---------- las acciones ---------- */
  async function pedir(id) {
    let r;
    try { r = await fetch("/api/historial/" + encodeURIComponent(id)); } catch (e) { throw new Error(T("hist.error")); }
    if (!r.ok) throw new Error(T(r.status === 404 ? "hist.noEsta" : "hist.error"));
    return r.json();
  }
  async function ver(f) { abrirResultado(await pedir(f.id)); }
  async function bajar(f) {
    const sobre = await pedir(f.id);
    _downloadBlob(JSON.stringify(sobre, null, 2), "application/json", `fisherboy-${f.id.slice(0, 12)}-completo.json`);
  }
  function relanzar(f) {
    // Una sesión de agente se vuelve a abrir en «En vivo», con su dirección.
    if (f.vista === "agente" && vistaPermitida("en-vivo") && window.agenteCargar) {
      window.agenteCargar({ url: (f.pedido && f.pedido.url) || f.url });
      return;
    }
    irA(vistaPermitida(f.vista) && VISTAS[f.vista].form ? f.vista : VISTA_INICIAL);
    cargarPedido(f.pedido && f.pedido.url ? f.pedido : { url: f.url });
    const secretos = (f.secretos || []).map((s) => T("hist.secreto." + s));
    avisoRelanzar(T("hist.relanzado") + (secretos.length ? " " + T("hist.relanzado.secretos", { lista: secretos.join(", ") }) : ""));
    form.url.focus({ preventScroll: true });
  }
  async function borrarEnServidor(ruta) {
    try {
      const r = await fetch(ruta, { method: "DELETE" });
      if (!r.ok && r.status !== 404) throw new Error(String(r.status));   // 404: ya no estaba
      return true;
    } catch (e) { avisar(T("hist.noBorro")); return false; }
  }
  function borrar(f) {
    warnModal(T("hist.borrarUno.tit"), T("hist.borrarUno.cuerpo", { url: f.url }), async () => {
      avisar("");
      if (await borrarEnServidor("/api/historial/" + encodeURIComponent(f.id))) quitar([f.id]);
    }, T("hist.borrar"));
  }
  botonTodo.addEventListener("click", () => {
    warnModal(T("hist.borrarTodo.tit"), T("hist.borrarTodo.cuerpo", { n: filas.length }), async () => {
      avisar("");
      if (await borrarEnServidor("/api/historial")) quitar(filas.map((f) => f.id));
    }, T("hist.borrar"));
  });

  function programar(f) { if (window.progProgramar) window.progProgramar(f); }

  const HACER = { ver, bajar, relanzar, programar, borrar };
  caja.addEventListener("click", async (e) => {
    const b = e.target.closest("button[data-hist]");
    if (!b) return;
    const f = filas.find((x) => x.id === b.dataset.id);
    if (!f || !HACER[b.dataset.hist]) return;
    avisar("");
    try { await HACER[b.dataset.hist](f); } catch (err) { avisar(err.message); }
  });

  alEntrar("historial", cargar);
  // Al cambiar de idioma (lo llama `reapplyI18n` antes de repintar las tablas).
  window.histTraducir = () => { if (hayTabla) traducir(); };
})();
