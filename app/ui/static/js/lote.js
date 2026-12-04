/* Lote: muchas direcciones con las mismas opciones. Se pegan (o se suben en un archivo), se
   lanzan juntas, se sigue el avance y se baja todo junto. Los datos salen de /api/lotes;
   cada uno ve sólo sus lotes. */

(function initLote() {
  const urlsEl = document.getElementById("lote-urls");
  if (!urlsEl) return;
  const el = (id) => document.getElementById(id);
  const cajaFilas = el("lote-filas"), cajaLista = el("lote-lista"), cajaDesc = el("lote-descartadas");
  const botonLanzar = el("lote-lanzar");
  const ARCHIVO_MAX = 1024 * 1024;
  // Cada cuánto se pregunta por el avance mientras el lote corre.
  const cadaMs = () => Number(window.LOTE_CADA_MS) || 2000;
  const svg = (d) => `<svg class="ico" viewBox="0 0 24 24" aria-hidden="true">${d}</svg>`;
  const OJO = svg(`<path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7-10-7-10-7z"/><circle cx="12" cy="12" r="3"/>`);
  const ACCIONES = [
    ["abrir", "lote.abrir", OJO],
    ["zip", "lote.zip", svg(`<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4M7 10l5 5 5-5M12 15V3"/>`)],
    ["borrar", "lote.borrar", svg(`<path d="M3 6h18M8 6V4h8v2M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6M10 11v6M14 11v6"/>`)],
  ];
  const ESTADOS = { espera: "lote.fila.espera", corriendo: "status.en_proceso", ok: "status.ok", error: "status.error" };

  let revision = null;          // lo último que contestó «Revisar»
  let pedidoRevision = 0;       // cada «Revisar» lleva su número: sólo vale la respuesta del último
  let fallas = 0;               // consultas del avance que fallaron seguidas
  let avisoAvance = "";         // el aviso que puso el sondeo del avance (para sacar sólo ése)
  let actual = null;            // el lote abierto, como lo dio el servidor
  let vuelta = 0;               // cada pedido de avance lleva su número: sólo vale el último
  let reloj = null, huella = "", montado = null, hayLista = false, hayDesc = false;
  // Las tablas miran estos arreglos: se cambian en el lugar y se repinta, sin rearmarlas.
  const filas = [], lista = [], descartadas = [];

  /* ---------- avisos ---------- */
  const avisador = (id) => (texto) => {
    el(id).textContent = texto || "";
    el(id).classList.toggle("hidden", !texto);
  };
  const avisar = avisador("lote-aviso"), avisarActual = avisador("lote-actual-aviso");
  const avisarMios = avisador("lote-mios-aviso");
  function pintarTope() {
    el("lote-tope").textContent = SESION && SESION.lotes ? T("lote.tope", { tope: SESION.lotes }) : "";
  }

  /* ---------- la lista: pegar, subir, revisar ---------- */
  const lineas = () => urlsEl.value.split(/\r?\n/).map((s) => s.trim()).filter(Boolean);

  // La primera celda de un renglón de CSV (con comillas o sin ellas).
  function primeraColumna(renglon) {
    const m = /^"((?:[^"]|"")*)"/.exec(renglon);
    return m ? m[1].replace(/""/g, '"') : renglon.split(/[,;\t]/)[0];
  }
  function lineasDeArchivo(texto, csv) {
    return texto.replace(/^﻿/, "").split(/\r?\n/)
      .map((l) => (csv ? primeraColumna(l.trim()) : l).trim()).filter(Boolean);
  }
  el("lote-subir").addEventListener("click", () => el("lote-archivo").click());
  el("lote-archivo").addEventListener("change", async (e) => {
    const archivo = e.target.files[0];
    e.target.value = "";                       // el mismo archivo se puede volver a elegir
    if (!archivo) return;
    avisar("");
    if (archivo.size > ARCHIVO_MAX) { avisar(T("lote.archivo.grande")); return; }
    let texto;
    try { texto = await archivo.text(); } catch (err) { avisar(T("lote.archivo.error")); return; }
    urlsEl.value = [...lineas(), ...lineasDeArchivo(texto, /\.csv$/i.test(archivo.name))].join("\n");
    olvidarRevision();
  });

  // Lo revisado ya no vale (y si hay una respuesta en camino, tampoco va a valer).
  function olvidarRevision() {
    pedidoRevision++;
    revision = null;
    pintarRevision();
  }
  function pintarRevision() {
    const caja = el("lote-revision"), d = revision ? revision.descartadas || [] : [];
    caja.classList.toggle("hidden", !revision);
    el("lote-limpiar").classList.toggle("hidden", !d.length);
    cajaDesc.classList.toggle("hidden", !d.length);
    if (!revision) return;
    const cuantas = (motivo) => d.filter((x) => x.motivo === motivo).length;
    const partes = [T("lote.revision.quedan", { n: revision.urls.length })];
    if (d.length) {
      partes.push(T("lote.revision.descartadas", {
        n: d.length, invalidas: d.length - cuantas("repetida"), repetidas: cuantas("repetida") }));
    }
    if (revision.sobran > 0) partes.push(T("lote.revision.sobran", { tope: revision.tope, sobran: revision.sobran }));
    caja.textContent = partes.join(" ");
    descartadas.splice(0, descartadas.length, ...d.map((x) => ({
      url: x.url, motivo: T("lote.motivo." + (x.motivo === "repetida" ? "repetida" : "invalida")) })));
    if (hayDesc) { repintarTabla(cajaDesc); return; }
    hayDesc = true;
    montarTabla(cajaDesc, {
      id: "lote-descartadas",
      columnas: [
        { clave: "url", titulo: "tabla.col.direccion", orden: "texto", clase: "mono hist-dir" },
        { clave: "motivo", titulo: "tabla.col.motivo", orden: "texto" },
      ],
      filas: descartadas,
      celda: (f, col) => (col === "url" ? `<span class="hist-url" title="${tablaEsc(f.url)}">${tablaEsc(f.url)}</span>`
        : `<span class="hist-tipo">${tablaEsc(f.motivo)}</span>`),
    });
  }
  // Una respuesta del servidor que trae su motivo se muestra tal cual; si no, el aviso de siempre.
  async function pedirJson(ruta, opciones) {
    const r = await fetch(ruta, opciones);
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(typeof d.detail === "string" ? d.detail : T("lote.error"));
    return d;
  }
  const conCuerpo = (cuerpo) => ({
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(cuerpo) });

  async function revisar() {
    avisar("");
    const urls = lineas();
    if (!urls.length) { avisar(T("lote.vacio")); return; }
    const turno = ++pedidoRevision;
    let nueva = null, falla = "";
    try { nueva = await pedirJson("/api/lotes/revisar", conCuerpo({ urls })); }
    catch (e) { falla = e instanceof TypeError ? T("lote.error") : e.message; }
    if (turno !== pedidoRevision) return;      // mientras tanto se tocó la lista o se volvió a pedir
    revision = nueva;
    if (falla) avisar(falla);
    pintarRevision();
  }
  el("lote-revisar").addEventListener("click", revisar);
  el("lote-limpiar").addEventListener("click", () => {
    urlsEl.value = revision.urls.join("\n");
    revision = { ...revision, descartadas: [] };
    pintarRevision();
  });
  // Al tocar la lista, lo revisado ya no vale.
  urlsEl.addEventListener("input", () => { olvidarRevision(); avisar(""); });

  /* ---------- lanzar ---------- */
  async function lanzar() {
    if (botonLanzar.disabled) return;
    avisar("");
    const urls = lineas();
    if (!urls.length) { avisar(T("lote.vacio")); return; }
    // Las mismas opciones que un trabajo suelto, sin la dirección única.
    const armado = armarTrabajo("lote");
    if (armado.error) { showError(armado.error, "Revisá las acciones"); return; }
    const cuerpo = { ...armado.trabajo, urls };
    delete cuerpo.url;
    botonLanzar.disabled = true;
    try {
      const d = await pedirJson("/api/lotes", conCuerpo(cuerpo));
      urlsEl.value = "";
      olvidarRevision();
      const sacadas = (d.descartadas || []).length;
      avisar(T("lote.lanzado", { n: d.total }) + (sacadas ? " " + T("lote.lanzado.descartadas", { n: sacadas }) : ""));
      avisarMios("");
      await abrir(d.lote_id);
      cargarLista();
    } catch (e) {
      avisar(e instanceof TypeError ? T("lote.error") : e.message);
    } finally { botonLanzar.disabled = false; }
  }
  botonLanzar.addEventListener("click", lanzar);
  window.lanzarLote = lanzar;       // lo llama el envío del formulario (envio.js)

  /* ---------- el lote abierto: avance y filas ---------- */
  // Los textos que dependen del idioma viven en la fila: así el filtro busca lo que se lee.
  function filaDe(f) {
    const error = f.estado !== "error" ? "" : f.error === "vencido" ? T("lote.fila.vencido")
      : f.error === "sin_respuesta" ? T("lote.fila.cortado") : f.error || "";
    const estado = T(ESTADOS[f.estado] || ESTADOS.espera);
    return { ...f, estadoCorto: estado, errorTxt: error, estadoTxt: estado + (error ? " " + error : "") };
  }
  function resumenDe(l) {
    const corriendo = l.estado !== "terminado", errores = Number(l.errores) || 0;
    const estado = T("lote.estado." + (corriendo ? "corriendo" : "terminado"));
    const conErrores = errores ? "· " + T("lote.conErrores", { n: errores }) : "";
    return {
      id: l.id, creado_en: l.creado_en, total: l.total, hechos: l.hechos, errores, estado: l.estado,
      cuando: tablaFecha(l.creado_en), avance: T("lote.cuenta", { hechos: l.hechos, total: l.total }),
      estadoCorto: estado, conErrores, estadoTxt: estado + (conErrores ? " " + conErrores : ""),
    };
  }
  function celdaFila(f, col) {
    if (col === "url") {
      const u = tablaEsc(f.url);
      return /^https?:\/\//i.test(f.url || "")
        ? `<a class="link hist-url" href="${u}" target="_blank" rel="noopener noreferrer" title="${u}">${u}</a>`
        : `<span class="hist-url" title="${u}">${u}</span>`;
    }
    if (col === "estadoTxt") {
      const clase = f.estado === "ok" ? "ok" : f.estado === "error" ? "error" : "curso";
      const nota = f.errorTxt ? ` <span class="lote-nota" title="${tablaEsc(f.errorTxt)}">${tablaEsc(f.errorTxt)}</span>` : "";
      return `<span class="hist-estado ${clase}">${tablaEsc(f.estadoCorto)}</span>${nota}`;
    }
    if (col === "tier") return f.tier == null ? "—" : tablaEsc(f.tier);
    if (col === "bytes") return f.bytes ? tablaEsc(tablaTamano(f.bytes)) : "—";
    // «Ver» sólo donde ya hay algo que ver.
    if (f.estado !== "ok" && f.estado !== "error") return "";
    const nombre = tablaEsc(T("lote.ver"));
    return `<span class="facts"><button type="button" class="fbtn ghost" data-lote-fila="ver" data-id="${tablaEsc(f.job_id)}" title="${nombre}" aria-label="${nombre}">${OJO}</button></span>`;
  }

  function pintarLote() {
    const l = actual, total = Number(l.total) || 0, hechos = Number(l.hechos) || 0, errores = Number(l.errores) || 0;
    const terminado = l.estado === "terminado";
    el("lote-actual").classList.remove("hidden");
    el("lote-tit").textContent = T("lote.titulo", { cuando: tablaFecha(l.creado_en) });
    el("lote-estado").textContent = T("lote.estado." + (terminado ? "terminado" : "corriendo"));
    el("lote-estado").className = "hist-estado " + (terminado ? "ok" : "curso");
    const pct = total ? Math.round((hechos / total) * 100) : 0;
    el("lote-progreso").setAttribute("aria-valuenow", String(pct));
    el("lote-progreso").firstElementChild.style.width = pct + "%";
    el("lote-cuenta").textContent = T("lote.cuenta", { hechos, total });
    el("lote-detalle").textContent = T("lote.detalle", {
      ok: hechos - errores, errores, faltan: Math.max(0, total - hechos) });
    el("lote-csv").classList.toggle("hidden", !(l.registros > 0));
    el("lote-borrar-txt").textContent = T(terminado ? "lote.borrar" : "lote.cancelar");

    // La tabla sólo se toca si algo cambió: quien está leyendo o filtrando no pierde el lugar.
    const nueva = JSON.stringify(l.filas || []) + "|" + (window.I18N ? I18N.lang : "");
    if (nueva !== huella || montado !== l.id) {
      huella = nueva;
      filas.splice(0, filas.length, ...(l.filas || []).map(filaDe));
      if (montado === l.id) repintarTabla(cajaFilas);
      else {
        montado = l.id;            // otro lote: tabla nueva, sin el filtro del anterior
        montarTabla(cajaFilas, {
          id: "lote-filas",
          columnas: [
            { clave: "url", titulo: "tabla.col.direccion", orden: "texto", clase: "mono hist-dir" },
            { clave: "estadoTxt", titulo: "tabla.col.estado", orden: "texto" },
            { clave: "tier", titulo: "tabla.col.tier", orden: "numero", filtro: false, clase: "num" },
            { clave: "bytes", titulo: "tabla.col.tamano", orden: "numero", filtro: false, clase: "num" },
            { clave: "acciones", titulo: "tabla.col.acciones", orden: false, filtro: false },
          ],
          filas, celda: celdaFila,
        });
      }
    }
    // Su fila en «Mis lotes» acompaña, sin volver a pedir la lista.
    const i = lista.findIndex((x) => x.id === l.id);
    if (i >= 0) {
      const al_dia = resumenDe(l);
      if (al_dia.estadoTxt !== lista[i].estadoTxt || al_dia.avance !== lista[i].avance) {
        lista[i] = al_dia;
        repintarTabla(cajaLista);
      }
    }
  }

  function cerrar() {
    actual = null;
    vuelta++;
    fallas = 0;
    avisoAvance = "";
    clearTimeout(reloj);
    reloj = null;
    el("lote-actual").classList.add("hidden");
    avisarActual("");
  }
  // El sondeo del avance avisa en el panel del lote, y después saca sólo su propio aviso.
  function avisarAvance(texto) {
    const caja = el("lote-actual-aviso");
    if (!texto && (!avisoAvance || caja.textContent !== avisoAvance)) { avisoAvance = ""; return; }
    avisoAvance = texto;
    avisarActual(texto);
  }
  async function refrescar() {
    if (!actual) return;
    const id = actual.id, turno = ++vuelta;
    clearTimeout(reloj);
    reloj = null;
    let r = null, d = null;
    try {
      r = await fetch("/api/lotes/" + encodeURIComponent(id));
      if (r.ok) d = await r.json();
    } catch (e) { r = null; }
    if (turno !== vuelta) return;              // mientras tanto se abrió otro, se cerró o se volvió a pedir
    if (r && r.status === 404) {
      cerrar();
      avisarMios(T("lote.noEsta"));
      cargarLista();
      return;
    }
    if (d) {
      actual = d;
      fallas = 0;
      avisarAvance("");
      pintarLote();
    } else if (!actual.filas) { cerrar(); avisarMios(T("lote.error")); return; }   // ni se llegó a abrir
    else if (r && (r.status === 401 || r.status === 403)) {
      avisarAvance(T("lote.sesion"));          // sin sesión no tiene sentido seguir preguntando
      return;
    } else {
      fallas++;
      avisarAvance(T("lote.sinAvance"));
    }
    // Mientras corre (o si falló la consulta) se vuelve a preguntar, sólo con la vista a la vista.
    // Si el servidor no contesta, cada vez más espaciado (hasta medio minuto).
    if ((!d || d.estado !== "terminado") && vistaActual() === "lote") {
      reloj = setTimeout(refrescar, Math.min(cadaMs() * 2 ** Math.min(fallas, 8), 30000));
    }
  }
  async function abrir(id) {
    avisarActual("");
    actual = { id };
    await refrescar();
  }

  /* ---------- «Mis lotes» ---------- */
  function celdaLista(f, col) {
    if (col === "cuando") return `<span class="hist-cuando">${tablaEsc(f.cuando)}</span>`;
    if (col === "total") return tablaEsc(f.total);
    if (col === "avance") return `<span class="hist-tipo">${tablaEsc(f.avance)}</span>`;
    if (col === "estadoTxt") {
      const nota = f.conErrores ? ` <span class="hist-nota">${tablaEsc(f.conErrores)}</span>` : "";
      return `<span class="hist-estado ${f.estado === "terminado" ? "ok" : "curso"}">${tablaEsc(f.estadoCorto)}</span>${nota}`;
    }
    return `<span class="facts">` + ACCIONES.map(([accion, clave, icono]) => {
      const nombre = tablaEsc(T(accion === "borrar" && f.estado !== "terminado" ? "lote.cancelar" : clave));
      return `<button type="button" class="fbtn ghost${accion === "borrar" ? " peligro" : ""}" data-lote="${accion}" data-id="${tablaEsc(f.id)}" title="${nombre}" aria-label="${nombre}">${icono}</button>`;
    }).join("") + `</span>`;
  }
  function pintarLista() {
    el("lote-vacio").classList.toggle("hidden", lista.length > 0);
    cajaLista.classList.toggle("hidden", !lista.length);
    if (hayLista) { repintarTabla(cajaLista); return; }
    hayLista = true;
    montarTabla(cajaLista, {
      id: "lote-lista",
      columnas: [
        { clave: "cuando", titulo: "tabla.col.cuando", orden: "texto" },
        { clave: "total", titulo: "tabla.col.direcciones", orden: "numero", clase: "num" },
        { clave: "avance", titulo: "tabla.col.avance", orden: "texto" },
        { clave: "estadoTxt", titulo: "tabla.col.estado", orden: "texto" },
        { clave: "acciones", titulo: "tabla.col.acciones", orden: false, filtro: false },
      ],
      filas: lista, celda: celdaLista,
    });
  }
  // Devuelve la lista, o null si no se pudo pedir.
  async function cargarLista() {
    let d;
    try { d = await pedirJson("/api/lotes"); } catch (e) { avisarMios(T("lote.error")); return null; }
    lista.splice(0, lista.length, ...(d.lotes || []).map(resumenDe));
    pintarLista();
    return lista;
  }

  /* ---------- bajar, ver, borrar ---------- */
  async function bajar(id, formato, avisarEn, boton) {
    avisarEn("");
    if (boton) boton.disabled = true;
    try {
      const r = await fetch(`/api/lotes/${encodeURIComponent(id)}/descarga?formato=${formato}`);
      if (!r.ok) throw new Error(String(r.status));
      _downloadBlob(await r.blob(), formato === "csv" ? "text/csv" : "application/zip",
        `fisherboy-lote-${id.slice(0, 12)}.${formato}`);
    } catch (e) { avisarEn(T("lote.noBajo")); }
    finally { if (boton) boton.disabled = false; }
  }
  // El resultado de una dirección: de los trabajos en curso o, si ya venció, del historial.
  async function verFila(jobId) {
    avisarActual("");
    for (const ruta of ["/api/jobs/", ...(HISTORIAL ? ["/api/historial/"] : [])]) {
      try {
        const r = await fetch(ruta + encodeURIComponent(jobId));
        if (r.ok) { abrirResultado(await r.json()); return; }
      } catch (e) { /* se prueba el que sigue */ }
    }
    avisarActual(T("lote.verNoEsta"));
  }
  function borrar(id, total, avisarEn) {
    warnModal(T("lote.borrar.tit"), T("lote.borrar.cuerpo", { n: total }), async () => {
      avisarEn("");
      try {
        const r = await fetch("/api/lotes/" + encodeURIComponent(id), { method: "DELETE" });
        if (!r.ok && r.status !== 404) throw new Error(String(r.status));   // 404: ya no estaba
      } catch (e) { avisarEn(T("lote.noBorro")); return; }
      if (actual && actual.id === id) cerrar();
      const i = lista.findIndex((x) => x.id === id);
      if (i >= 0) lista.splice(i, 1);
      pintarLista();
    }, T("hist.borrar"));
  }

  el("lote-zip").addEventListener("click", (e) => actual && bajar(actual.id, "zip", avisarActual, e.currentTarget));
  el("lote-csv").addEventListener("click", (e) => actual && bajar(actual.id, "csv", avisarActual, e.currentTarget));
  el("lote-borrar").addEventListener("click", () => actual && borrar(actual.id, actual.total, avisarActual));
  cajaFilas.addEventListener("click", (e) => {
    const b = e.target.closest("button[data-lote-fila]");
    if (b) verFila(b.dataset.id);
  });
  cajaLista.addEventListener("click", async (e) => {
    const b = e.target.closest("button[data-lote]");
    const f = b && lista.find((x) => x.id === b.dataset.id);
    if (!f) return;
    avisarMios("");
    if (b.dataset.lote === "zip") bajar(f.id, "zip", avisarMios, b);
    else if (b.dataset.lote === "borrar") borrar(f.id, f.total, avisarMios);
    else {
      await abrir(f.id);
      if (actual) el("lote-actual").scrollIntoView({ block: "start", behavior: "smooth" });
    }
  });

  /* ---------- entrar y salir de la vista ---------- */
  alEntrar("lote", async () => {
    form.url.disabled = true;        // la dirección única no se ve: que no frene el envío
    pintarTope();
    avisarMios("");
    const hay = await cargarLista();
    if (vistaActual() !== "lote") return;
    if (actual) { refrescar(); return; }
    // Si hay uno corriendo (el más nuevo), se abre solo: es lo que se vino a mirar.
    const corriendo = hay && hay.find((x) => x.estado !== "terminado");
    if (corriendo) abrir(corriendo.id);
  });
  alSalir("lote", () => {
    form.url.disabled = false;
    clearTimeout(reloj);
    reloj = null;
  });

  // Al cerrar la sesión (lo llama sesion.js): quien entre después en esta pestaña no tiene que
  // ver el lote, la lista ni las direcciones de quien estuvo antes.
  window.loteOlvidar = () => {
    cerrar();
    urlsEl.value = "";
    olvidarRevision();
    avisar("");
    avisarMios("");
    huella = "";
    for (const [datos, caja, hay] of [[filas, cajaFilas, montado], [descartadas, cajaDesc, hayDesc]]) {
      datos.length = 0;
      if (hay) repintarTabla(caja);
    }
    montado = null;
    lista.length = 0;
    if (hayLista) pintarLista();
  };

  // Al cambiar de idioma (lo llama `reapplyI18n` antes de repintar las tablas).
  window.loteTraducir = () => {
    pintarTope();
    if (revision) pintarRevision();
    lista.forEach((x, i) => { lista[i] = resumenDe(x); });
    if (actual && actual.filas) pintarLote();
  };
})();
