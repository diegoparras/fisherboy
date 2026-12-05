/* Recetas: la biblioteca del agente. Cada uno ve sólo las suyas (/api/recetas). Se crean, se
   editan, se duplican, se exportan e importan como JSON, y «Correr» las abre en «En vivo». */

(function initRecetas() {
  const caja = document.getElementById("rec-tabla");
  if (!caja) return;
  const el = (id) => document.getElementById(id);
  const sinAlmacen = el("rec-sin-almacen"), aviso = el("rec-aviso"), cuerpo = el("rec-cuerpo");
  const resumen = el("rec-resumen"), archivo = el("rec-archivo");
  const modal = el("recModal"), formu = el("rec-form"), errForm = el("rec-f-error"), guardar = el("rec-f-guardar");
  const campo = { nombre: el("rec-f-nombre"), url: el("rec-f-url"), dominios: el("rec-f-dominios"), pasos: el("rec-f-pasos") };
  const svg = (d) => `<svg class="ico" viewBox="0 0 24 24" aria-hidden="true">${d}</svg>`;
  const ACCIONES = [
    ["correr", "rec.correr", svg(`<path d="m6 4 14 8-14 8z"/>`)],
    ["editar", "rec.editar", svg(`<path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4z"/>`)],
    ["duplicar", "rec.duplicar", svg(`<rect x="9" y="9" width="12" height="12" rx="2"/><path d="M5 15H4a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1h10a1 1 0 0 1 1 1v1"/>`)],
    ["exportar", "rec.exportar", svg(`<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4M7 10l5 5 5-5M12 15V3"/>`)],
    ["borrar", "rec.borrar", svg(`<path d="M3 6h18M8 6V4h8v2M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6M10 11v6M14 11v6"/>`)],
  ];
  // La tabla guarda esta misma lista: se cambia su contenido, nunca se reemplaza.
  const filas = [];
  let tope = 0, hayTabla = false, enForm = null;

  function avisar(texto) {
    aviso.textContent = texto || "";
    aviso.classList.toggle("hidden", !texto);
  }
  function pintarResumen() { resumen.textContent = T("rec.resumen", { n: filas.length, tope }); }
  function traducir() {
    filas.forEach((f) => { f.cambiadaTxt = tablaFecha(f.cambiada_en); });
    pintarResumen();
  }
  async function detalle(r, clave) {
    const d = await r.json().catch(() => ({}));
    return typeof d.detail === "string" && d.detail ? d.detail : T(clave);
  }
  // El pedido, o un Error con lo que dijo el servidor (o el texto de `clave` si no dijo nada).
  async function pedir(ruta, opciones, clave) {
    let r;
    try { r = await fetch(ruta, opciones); } catch (e) { throw new Error(T(clave)); }
    if (!r.ok) throw new Error(await detalle(r, clave));
    return r.status === 204 ? null : r.json();
  }
  const conJson = (method, datos) => ({ method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(datos) });
  const ruta = (id) => "/api/recetas/" + encodeURIComponent(id);
  const lo = (r) => ({ nombre: r.nombre, url: r.url, dominios: r.dominios || [], pasos: r.pasos || [] });

  function celda(f, col) {
    if (col === "acciones") {
      return `<span class="facts">` + ACCIONES.map(([accion, clave, icono]) => {
        const nombre = tablaEsc(T(clave));
        return `<button type="button" class="fbtn ghost${accion === "borrar" ? " peligro" : ""}" data-rec="${accion}" data-id="${tablaEsc(f.id)}" title="${nombre}" aria-label="${nombre}">${icono}</button>`;
      }).join("") + `</span>`;
    }
    return tablaEsc(f[col]);
  }

  /* ---------- cargar ---------- */
  let vuelta = 0;                 // sube al cerrar sesión: lo que llegue después no se pinta
  async function cargar() {
    avisar("");
    const mia = vuelta;
    let d;
    try { d = await pedir("/api/recetas", undefined, "rec.error"); } catch (e) {
      if (mia !== vuelta) return;
      cuerpo.classList.add("hidden");
      sinAlmacen.classList.add("hidden");
      avisar(T("rec.error"));
      return;
    }
    if (mia !== vuelta) return;
    const hay = d.disponible !== false;
    sinAlmacen.classList.toggle("hidden", hay);
    cuerpo.classList.toggle("hidden", !hay);
    if (!hay) return;
    tope = d.tope || 0;
    filas.splice(0, filas.length, ...(d.recetas || []).map((r) => ({ ...r })));
    traducir();
    if (hayTabla) { repintarTabla(caja); return; }
    montarTabla(caja, {
      id: "recetas",
      columnas: [
        { clave: "nombre", titulo: "tabla.col.nombre", orden: "texto" },
        { clave: "sitio", titulo: "tabla.col.sitio", orden: "texto", clase: "mono" },
        { clave: "n_pasos", titulo: "tabla.col.pasos", orden: "numero", filtro: false, clase: "num" },
        { clave: "cambiadaTxt", titulo: "tabla.col.cambiada", orden: "texto", filtro: false },
        { clave: "acciones", titulo: "tabla.col.acciones", orden: false, filtro: false },
      ],
      filas, celda,
    });
    hayTabla = true;
  }

  /* ---------- el formulario ---------- */
  function errorForm(texto) {
    errForm.textContent = texto || "";
    errForm.classList.toggle("hidden", !texto);
  }
  // `receta`: la que se edita (con sus pasos), o nada para una nueva.
  function abrirForm(receta) {
    enForm = { id: receta ? receta.id : null };
    el("rec-form-tit").textContent = T(receta ? "rec.form.editar" : "rec.form.nueva");
    campo.nombre.value = receta ? receta.nombre : "";
    campo.url.value = receta ? receta.url : "";
    campo.dominios.value = receta ? (receta.dominios || []).join(", ") : "";
    campo.pasos.value = JSON.stringify(receta ? receta.pasos || [] : [], null, 2);
    errorForm("");
    guardar.disabled = false;
    modal.classList.remove("hidden");
    campo.nombre.focus({ preventScroll: true });
  }
  function cerrarForm() { modal.classList.add("hidden"); enForm = null; }
  function leerForm() {
    let pasos;
    try { pasos = JSON.parse(campo.pasos.value || "[]"); } catch (e) { pasos = null; }
    if (!Array.isArray(pasos)) { errorForm(T("rec.form.malJson")); campo.pasos.focus(); return null; }
    return {
      nombre: campo.nombre.value.trim(), url: campo.url.value.trim(), pasos,
      dominios: [...new Set(campo.dominios.value.split(/[\s,;]+/).map((d) => d.trim().toLowerCase()).filter(Boolean))],
    };
  }
  formu.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!enForm || guardar.disabled) return;
    const datos = leerForm();
    if (!datos) return;
    errorForm("");
    guardar.disabled = true;
    const este = enForm;
    try {
      if (este.id) await pedir(ruta(este.id), conJson("PUT", datos), "rec.noGuardo");
      else await pedir("/api/recetas", conJson("POST", datos), "rec.noGuardo");
      if (enForm === este) cerrarForm();
      await cargar();
      avisar(T(este.id ? "rec.guardada" : "rec.creada"));
    } catch (err) {
      if (enForm === este) errorForm(err.message); else avisar(err.message);
    } finally {
      if (enForm === este) guardar.disabled = false;
    }
  });
  el("rec-nueva").addEventListener("click", () => abrirForm(null));
  el("rec-f-cancelar").addEventListener("click", cerrarForm);
  el("rec-form-cerrar").addEventListener("click", cerrarForm);
  let apretadoEn = null;
  modal.addEventListener("mousedown", (e) => { apretadoEn = e.target; });
  modal.addEventListener("click", (e) => { if (e.target === modal && apretadoEn === modal) cerrarForm(); });
  window.addEventListener("keydown", (e) => { if (e.key === "Escape" && !modal.classList.contains("hidden")) cerrarForm(); });

  /* ---------- las acciones ---------- */
  const leer = (f) => pedir(ruta(f.id), undefined, "rec.noEsta");
  async function correr(f) {
    const r = await leer(f);
    if (window.agenteCargar) window.agenteCargar(lo(r));
  }
  async function editar(f) { abrirForm(await leer(f)); }
  async function duplicar(f) {
    const r = await leer(f);
    await pedir("/api/recetas", conJson("POST", { ...lo(r), nombre: T("rec.copia", { nombre: r.nombre }).slice(0, 80) }), "rec.noGuardo");
    await cargar();
    avisar(T("rec.creada"));
  }
  async function exportar(f) {
    const r = await leer(f);
    const nombre = (r.nombre || "receta").toLowerCase().normalize("NFD").replace(/[̀-ͯ]/g, "")
      .replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 60) || "receta";
    _downloadBlob(JSON.stringify(lo(r), null, 2), "application/json", `receta-${nombre}.json`);
  }
  function borrar(f) {
    warnModal(T("rec.borrar.tit"), T("rec.borrar.cuerpo", { nombre: f.nombre }), async () => {
      avisar("");
      try { await pedir(ruta(f.id), { method: "DELETE" }, "rec.noBorro"); } catch (err) { avisar(err.message); return; }
      await cargar();
    }, T("rec.borrar"));
  }
  const HACER = { correr, editar, duplicar, exportar, borrar };
  caja.addEventListener("click", async (e) => {
    const b = e.target.closest("button[data-rec]");
    if (!b) return;
    const f = filas.find((x) => x.id === b.dataset.id);
    if (!f || !HACER[b.dataset.rec]) return;
    avisar("");
    try { await HACER[b.dataset.rec](f); } catch (err) { avisar(err.message); }
  });

  // Importar: un archivo como el que baja «Exportar».
  el("rec-importar").addEventListener("click", () => archivo.click());
  archivo.addEventListener("change", async () => {
    const elegido = archivo.files && archivo.files[0];
    archivo.value = "";
    if (!elegido) return;
    avisar("");
    let datos;
    try {
      datos = JSON.parse(await elegido.text());
      if (!datos || typeof datos !== "object" || Array.isArray(datos) || typeof datos.nombre !== "string") throw new Error("forma");
    } catch (e) { avisar(T("rec.noImporto")); return; }
    try {
      await pedir("/api/recetas", conJson("POST", lo(datos)), "rec.noImporto");
    } catch (err) { avisar(err.message); return; }
    await cargar();
    avisar(T("rec.importada", { nombre: datos.nombre }));
  });

  alEntrar("recetas", cargar);
  window.recetasOlvidar = () => {
    vuelta++;
    filas.length = 0; tope = 0;
    cerrarForm();
    avisar("");
    resumen.textContent = "";
    if (hayTabla) repintarTabla(caja);
  };
  // Al cambiar de idioma (lo llama `reapplyI18n` antes de repintar las tablas).
  window.recetasTraducir = () => { if (hayTabla) traducir(); };
})();
