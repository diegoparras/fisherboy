/* Programados: trabajos guardados que se repiten solos y dicen cuándo cambió lo que traen.
   Los datos salen de /api/programados; cada uno ve sólo los suyos. Un programado nace de un
   trabajo que ya se hizo: en el historial, «Programar este trabajo». */

(function initProgramados() {
  const caja = document.getElementById("prog-tabla");
  if (!caja) return;
  const el = (id) => document.getElementById(id);
  const falta = el("prog-falta"), cuerpo = el("prog-cuerpo"), resumen = el("prog-resumen");
  const aviso = el("prog-aviso"), como = el("prog-como"), numero = el("prog-num");
  const panelCorridas = el("prog-corridas"), cajaCorridas = el("prog-corridas-tabla");
  const avisoCorridas = el("prog-corridas-aviso"), titCorridas = el("prog-corridas-tit");
  const modal = el("progModal"), formu = el("prog-form"), errForm = el("prog-f-error");
  const svg = (d) => `<svg class="ico" viewBox="0 0 24 24" aria-hidden="true">${d}</svg>`;
  const ICONOS = {
    corridas: svg(`<path d="M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01"/>`),
    correr: svg(`<path d="m6 4 14 8-14 8z"/>`),
    pausar: svg(`<path d="M8 5v14M16 5v14"/>`),
    reanudar: svg(`<path d="M3 12a9 9 0 1 0 3-6.7L3 8"/><path d="M3 3v5h5"/><path d="m10 9 5 3-5 3z"/>`),
    editar: svg(`<path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4z"/>`),
    borrar: svg(`<path d="M3 6h18M8 6V4h8v2M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6M10 11v6M14 11v6"/>`),
    ver: svg(`<path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7-10-7-10-7z"/><circle cx="12" cy="12" r="3"/>`),
  };
  const NOMBRES = {
    corridas: "prog.corridas", correr: "prog.correr", pausar: "prog.pausar", reanudar: "prog.reanudar",
    editar: "prog.editar", borrar: "prog.borrar", ver: "prog.corrida.ver",
  };
  const ESTADOS = {
    activo: "prog.estado.activo", pausado: "prog.estado.pausado",
    con_fallas: "prog.estado.con_fallas", corriendo: "prog.estado.corriendo",
  };
  const FALTA = { clave: "prog.falta.clave", almacen: "prog.falta.almacen" };
  const DIAS = ["prog.dia.0", "prog.dia.1", "prog.dia.2", "prog.dia.3", "prog.dia.4", "prog.dia.5", "prog.dia.6"];
  // Cada cuánto se vuelve a mirar: seguido mientras algo corre, y de tanto en tanto si no
  // (una corrida puede arrancar sola, por horario). Si el servidor no contesta, cada vez más
  // espaciado. El número del menú se refresca aparte, estando en otra vista.
  const SONDEO_MS = 4000, CALMA_MS = 30000, ESPERA_MAX_MS = 30000, NOVEDADES_MS = 60000;
  const FALLOS_AVISO = 3;
  const filas = [], corridas = [];
  const ocupadas = new Set();           // filas con un pedido en viaje: no se les manda otro
  let tope = 0, minimo = 60, hayTabla = false, hayCorridas = false, corridasDe = null;
  let sondeo = null, enForm = null;
  // `turno` cambia con cada carga y con cada cosa que hace el usuario: una lista que venía
  // viajando desde antes se descarta al llegar. `turnoCorridas`, lo mismo para el panel.
  let turno = 0, turnoCorridas = 0, fallos = 0, cortado = false, conError = false;
  let firma = "", corridasUltima = null, sinVer = 0;

  /* ---------- cómo se muestra cada dato ---------- */
  const raya = "—";
  const cuando = (seg) => (seg ? tablaFecha(seg) : raya);
  function textoCada(c) {
    if (!c) return raya;
    if (c.tipo === "horas") return c.n === 1 ? T("prog.cada.hora") : T("prog.cada.horas", { n: c.n });
    if (c.tipo === "diario") return T("prog.cada.diario", { hora: c.hora });
    return T("prog.cada.semanal", { dia: T(DIAS[c.dia] || DIAS[0]), hora: c.hora });
  }
  const textoMinimo = () => (minimo % 60 ? minimo + " min" : minimo / 60 + " h");
  const estadoDe = (f) => (f.en_curso ? "corriendo" : ESTADOS[f.estado] ? f.estado : "pausado");
  // Qué pasó en una corrida, en una línea.
  function textoCambio(c) {
    const r = c.resumen || {};
    if (c.estado !== "ok") return r.error || T("prog.cambio.error");
    if (r.primera) return T("prog.cambio.primera");
    if (r.cambio !== true) return r.cambio === false ? T("prog.cambio.igual") : T("prog.cambio.sinComparar");
    const partes = [];
    if (r.nuevos) partes.push(T("prog.cambio.nuevos", { n: r.nuevos }));
    if (r.se_fueron) partes.push(T("prog.cambio.seFueron", { n: r.se_fueron }));
    if (r.cambiaron) {
      const campos = Array.isArray(r.campos) && r.campos.length ? " (" + r.campos.join(", ") + ")" : "";
      partes.push(T("prog.cambio.cambiaron", { n: r.cambiaron }) + campos);
    }
    if (r.lineas_mas) partes.push(T("prog.cambio.lineasMas", { n: r.lineas_mas }));
    if (r.lineas_menos) partes.push(T("prog.cambio.lineasMenos", { n: r.lineas_menos }));
    return partes.length ? partes.join(" · ") : T("prog.cambio.hubo");
  }
  // Los textos que dependen del idioma viven en la fila: así el filtro busca lo que se lee.
  function traducir() {
    filas.forEach((f) => {
      f.cadaTxt = textoCada(f.cada);
      f.quienTxt = [f.nombre, f.cadaTxt, f.url].join(" ");      // lo que se filtra y ordena en la primera columna
      f.proximaTxt = f.activo ? cuando(f.proxima) : raya;
      f.ultimaTxt = cuando(f.ultima_en) + (f.ultimo_estado === "error" ? " " + T("status.error") : "");
      f.cambioTxt = cuando(f.ultimo_cambio_en);
      f.estadoTxt = T(ESTADOS[estadoDe(f)]);
    });
    corridas.forEach((c) => {
      c.estadoTxt = T("status." + (c.estado === "ok" ? "ok" : "error"));
      c.queTxt = textoCambio(c);
    });
    pintarResumen();
    if (corridasDe) pintarTituloCorridas();
  }
  function pintarResumen() {
    resumen.textContent = T("prog.resumen", { n: filas.length, tope, minimo: textoMinimo() });
    if (!filas.length) como.classList.remove("hidden");     // sin ninguno, se explica cómo se crea
    pintarNumero(filas.reduce((s, f) => s + (Number(f.sin_ver) || 0), 0));
  }
  function avisar(texto) {
    aviso.textContent = texto || "";
    aviso.classList.toggle("hidden", !texto);
  }
  function avisarCorridas(texto) {
    avisoCorridas.textContent = texto || "";
    avisoCorridas.classList.toggle("hidden", !texto);
  }

  /* ---------- el número del menú: cambios que todavía no miró ---------- */
  function pintarNumero(n) {
    sinVer = n;
    const hay = n > 0;
    numero.textContent = hay ? (n > 99 ? "99+" : String(n)) : "";
    numero.classList.toggle("hidden", !hay);
    if (hay) numero.setAttribute("aria-label", T("prog.sinVer", { n })); else numero.removeAttribute("aria-label");
  }
  const puede = () => !!(SESION && SESION.programar > 0);
  async function novedades() {
    if (!puede() || SESION.programarFalta) { pintarNumero(0); return; }
    try {
      const r = await fetch("/api/programados/novedades");
      if (!r.ok) return;
      pintarNumero(Number((await r.json()).sin_ver) || 0);
    } catch (e) {}
  }

  /* ---------- la tabla ---------- */
  function boton(accion, id, extra) {
    const nombre = tablaEsc(T(NOMBRES[accion]));
    return `<button type="button" class="fbtn ghost${accion === "borrar" ? " peligro" : ""}" data-prog="${accion}" data-id="${tablaEsc(id)}" title="${nombre}" aria-label="${nombre}"${extra || ""}>${ICONOS[accion]}</button>`;
  }
  function celda(f, col) {
    if (col === "quienTxt") {
      // Nombre arriba; debajo, cada cuánto y la dirección (sin el «https://», entera en el título).
      const u = tablaEsc(f.url), corta = tablaEsc(String(f.url || "").replace(/^https?:\/\//i, ""));
      const dir = /^https?:\/\//i.test(f.url || "")
        ? `<a class="link prog-dir" href="${u}" target="_blank" rel="noopener noreferrer" title="${u}">${corta}</a>`
        : `<span class="prog-dir" title="${u}">${corta}</span>`;
      return `<span class="prog-nombre" title="${tablaEsc(f.nombre)}">${tablaEsc(f.nombre)}</span>` +
        `<span class="prog-sub"><span class="prog-cada">${tablaEsc(f.cadaTxt)}</span><span aria-hidden="true">·</span>${dir}</span>`;
    }
    if (col === "cambioTxt") {
      const n = Number(f.sin_ver) || 0;
      const nuevo = n ? ` <span class="prog-nuevo" title="${tablaEsc(T("prog.sinVer", { n }))}">${n > 99 ? "99+" : n}</span>` : "";
      return `<span class="hist-cuando">${tablaEsc(f.cambioTxt)}</span>${nuevo}`;
    }
    if (col === "ultimaTxt") {
      const mal = f.ultimo_estado === "error" ? ` <span class="hist-estado error">${tablaEsc(T("status.error"))}</span>` : "";
      return `<span class="hist-cuando">${tablaEsc(cuando(f.ultima_en))}</span>${mal}`;
    }
    if (col === "estadoTxt") {
      const e = estadoDe(f);
      const clase = e === "activo" ? "ok" : e === "con_fallas" ? "error" : "curso";
      return `<span class="hist-estado ${clase}">${tablaEsc(f.estadoTxt)}</span>`;
    }
    if (col === "acciones") {
      return `<span class="facts">` + boton("corridas", f.id) + boton("correr", f.id, f.en_curso ? " disabled" : "") +
        boton(f.activo ? "pausar" : "reanudar", f.id) + boton("editar", f.id) + boton("borrar", f.id) + `</span>`;
    }
    return `<span class="hist-cuando">${tablaEsc(f[col])}</span>`;
  }
  function celdaCorrida(c, col) {
    if (col === "estadoTxt") return `<span class="hist-estado ${c.estado === "ok" ? "ok" : "error"}">${tablaEsc(c.estadoTxt)}</span>`;
    if (col === "queTxt") return `<span class="prog-que${c.cambio ? " cambio" : ""}">${tablaEsc(c.queTxt)}</span>`;
    if (col === "acciones") return `<span class="facts">${boton("ver", c.job_id)}</span>`;
    return `<span class="hist-cuando">${tablaEsc(c[col])}</span>`;
  }

  /* ---------- cargar ---------- */
  function dejarDeSondear() { if (sondeo) { clearTimeout(sondeo); sondeo = null; } }
  // Mientras la vista siga a la vista, se vuelve a mirar (con la pestaña tapada, se espera).
  function seguir() {
    dejarDeSondear();
    if (vistaActual() !== "programados" || cortado) return;
    const espera = fallos ? Math.min(ESPERA_MAX_MS, SONDEO_MS * 2 ** fallos)
      : filas.some((f) => f.en_curso) ? SONDEO_MS : CALMA_MS;
    sondeo = setTimeout(() => (document.hidden ? seguir() : cargar(true)), espera);
  }
  // Lo que hace el usuario manda sobre una lista que venía viajando: esa se descarta.
  function porHacer() { turno += 1; firma = ""; dejarDeSondear(); }
  async function cargar(callado) {
    dejarDeSondear();
    const vuelta = ++turno;
    if (!callado) { avisar(""); conError = false; fallos = 0; cortado = false; }
    const sin = SESION && SESION.programarFalta;
    falta.textContent = FALTA[sin] ? T(FALTA[sin]) : "";
    falta.classList.toggle("hidden", !FALTA[sin]);
    cuerpo.classList.toggle("hidden", !!FALTA[sin]);
    if (FALTA[sin]) { cerrarCorridas(); pintarNumero(0); return; }
    let d, codigo = 0;
    try {
      const r = await fetch("/api/programados");
      codigo = r.status;
      if (!r.ok) throw new Error(String(r.status));
      d = await r.json();
    } catch (e) {
      if (vuelta !== turno) return;
      fallos += 1;
      cortado = codigo === 401 || codigo === 403;      // la sesión se venció: insistir no sirve
      if (!callado || cortado) {
        cuerpo.classList.add("hidden");
        cerrarCorridas();
      }
      // Un sondeo que falla no borra lo que se ve; si siguen fallando, se avisa.
      if (!callado || cortado || fallos >= FALLOS_AVISO) { avisar(T("prog.error")); conError = true; }
      seguir();
      return;
    }
    if (vuelta !== turno) return;                // mientras viajaba, pasó otra cosa: vale lo nuevo
    fallos = 0;
    if (conError) { avisar(""); conError = false; }
    cuerpo.classList.remove("hidden");
    const nueva = JSON.stringify(d);
    if (callado && hayTabla && nueva === firma) { seguir(); return; }   // nada cambió: no se rehace nada
    firma = nueva;
    tope = Number(d.tope) || 0;
    minimo = Number(d.minimo_minutos) || 60;
    filas.splice(0, filas.length, ...(d.programados || []));
    traducir();
    if (hayTabla) repintarTabla(caja);
    else {
      montarTabla(caja, {
        id: "programados",
        columnas: [
          { clave: "quienTxt", titulo: "tabla.col.nombre", orden: "texto", clase: "prog-quien" },
          { clave: "proximaTxt", titulo: "tabla.col.proxima", orden: "texto" },
          { clave: "ultimaTxt", titulo: "tabla.col.ultima", orden: "texto" },
          { clave: "cambioTxt", titulo: "tabla.col.ultimoCambio", orden: "texto" },
          { clave: "estadoTxt", titulo: "tabla.col.estado", orden: "texto" },
          { clave: "acciones", titulo: "tabla.col.acciones", orden: false, filtro: false },
        ],
        filas, celda,
      });
      hayTabla = true;
    }
    const abierta = corridasDe && filas.find((f) => f.id === corridasDe);
    if (corridasDe && !abierta) cerrarCorridas();
    // Con las corridas a la vista, la que acaba de terminar aparece sola.
    else if (abierta && abierta.ultima_en !== corridasUltima) abrirCorridas(abierta, true).catch(() => {});
    seguir();
  }
  function poner(vista) {
    const i = filas.findIndex((f) => f.id === vista.id);
    if (i < 0) filas.unshift(vista); else filas[i] = vista;
    traducir();
    repintarTabla(caja);
  }
  // Ya no está (se borró acá, o desde otro lado): se va de la tabla.
  function quitar(id) {
    const i = filas.findIndex((x) => x.id === id);
    if (i >= 0) filas.splice(i, 1);
    if (corridasDe === id) cerrarCorridas();
    pintarResumen();
    repintarTabla(caja);
  }

  /* ---------- hablar con el servidor ---------- */
  // Devuelve lo que contestó, o lanza un error con el motivo para mostrar.
  async function pedir(ruta, opciones, generico) {
    let r;
    try { r = await fetch(ruta, opciones); } catch (e) { throw new Error(T(generico)); }
    if (r.status === 204) return null;
    let d = null;
    try { d = await r.json(); } catch (e) {}
    if (r.ok) return d;
    if (r.status === 404) throw new Error(T("prog.noEsta"));
    if (r.status === 409) throw new Error(T("prog.yaCorre"));
    if (r.status === 429) throw new Error(T("prog.despacio"));
    // Lo que el servidor rechaza (400, 403) trae el motivo: se muestra tal cual.
    const motivo = d && typeof d.detail === "string" && r.status < 500 ? d.detail : "";
    throw new Error(motivo || T(generico));
  }
  const ruta = (id, resto) => "/api/programados/" + encodeURIComponent(id) + (resto || "");
  const conJson = (metodo, cuerpoJson) => ({
    method: metodo, headers: { "Content-Type": "application/json" }, body: JSON.stringify(cuerpoJson),
  });

  /* ---------- las acciones de una fila ---------- */
  async function correr(f) {
    porHacer();
    await pedir(ruta(f.id, "/correr"), { method: "POST" }, "prog.noCorrio");
    const fila = filas.find((x) => x.id === f.id);       // la de ahora: la lista pudo recargarse
    if (fila) fila.en_curso = true;
    traducir();
    repintarTabla(caja);
    avisar(T("prog.corriendo"));
  }
  async function activar(f, activo) {
    porHacer();
    poner(await pedir(ruta(f.id), conJson("PUT", { activo }), "prog.noGuardo"));
  }
  function borrar(f) {
    warnModal(T("prog.borrar.tit"), T("prog.borrar.cuerpo", { nombre: f.nombre }), async () => {
      avisar("");
      porHacer();
      try { await pedir(ruta(f.id), { method: "DELETE" }, "prog.noBorro"); }
      catch (err) { if (err.message !== T("prog.noEsta")) { avisar(err.message); seguir(); return; } }
      quitar(f.id);
      seguir();
    }, T("prog.borrar"));
  }

  /* ---------- las corridas de uno ---------- */
  function pintarTituloCorridas() {
    const f = filas.find((x) => x.id === corridasDe);
    titCorridas.textContent = T("prog.corridas.tit", { nombre: f ? f.nombre : "" });
  }
  function cerrarCorridas() {
    turnoCorridas += 1;                     // lo que venía viajando ya no abre nada
    corridasDe = null;
    panelCorridas.classList.add("hidden");
  }
  // `callado`: refrescar las que ya están a la vista, sin mover la página.
  async function abrirCorridas(f, callado) {
    const vuelta = ++turnoCorridas;
    if (!callado) porHacer();
    const d = await pedir(ruta(f.id, "/corridas"), undefined, "prog.error");
    if (vuelta !== turnoCorridas) return;   // se pidieron las de otro, o se cerró el panel
    corridasDe = f.id;
    corridas.splice(0, corridas.length, ...((d && d.corridas) || []).map((c) => ({ ...c, cuandoTxt: cuando(c.cuando) })));
    const fila = filas.find((x) => x.id === f.id);
    if (fila) fila.sin_ver = 0;             // mirarlas es darse por enterado
    corridasUltima = fila ? fila.ultima_en : null;
    firma = "";
    traducir();
    repintarTabla(caja);
    avisarCorridas("");
    panelCorridas.classList.remove("hidden");
    if (hayCorridas) repintarTabla(cajaCorridas);
    else {
      montarTabla(cajaCorridas, {
        id: "programados-corridas",
        columnas: [
          { clave: "cuandoTxt", titulo: "tabla.col.cuando", orden: "texto" },
          { clave: "estadoTxt", titulo: "tabla.col.estado", orden: "texto" },
          { clave: "queTxt", titulo: "tabla.col.cambios", orden: "texto" },
          { clave: "acciones", titulo: "tabla.col.acciones", orden: false, filtro: false },
        ],
        filas: corridas, celda: celdaCorrida,
      });
      hayCorridas = true;
    }
    if (!callado) panelCorridas.scrollIntoView({ block: "nearest" });
  }
  async function verCorrida(jobId) {
    let r;
    try { r = await fetch("/api/historial/" + encodeURIComponent(jobId)); } catch (e) { throw new Error(T("prog.error")); }
    if (!r.ok) throw new Error(T(r.status === 404 ? "prog.corrida.noEsta" : "prog.error"));
    abrirResultado(await r.json());
  }

  /* ---------- el formulario: programar un trabajo, o editar un programado ---------- */
  const campo = {
    url: el("prog-f-url"), nombre: el("prog-f-nombre"), tipo: el("prog-f-tipo"), n: el("prog-f-n"),
    dia: el("prog-f-dia"), hora: el("prog-f-hora"), avisar: el("prog-f-avisar"),
    webhook: el("prog-f-webhook"), quitar: el("prog-f-quitar"), ignorar: el("prog-f-ignorar"),
  };
  const guardarBtn = el("prog-f-guardar"), secretosAviso = el("prog-f-secretos");
  function pintarTipo() {
    const tipo = campo.tipo.value;
    el("prog-f-n-caja").classList.toggle("hidden", tipo !== "horas");
    el("prog-f-dia-caja").classList.toggle("hidden", tipo !== "semanal");
    el("prog-f-hora-caja").classList.toggle("hidden", tipo === "horas");
  }
  function errorForm(texto) {
    errForm.textContent = texto || "";
    errForm.classList.toggle("hidden", !texto);
  }
  function nombreDe(url) {
    try { const u = new URL(url); return (u.hostname + (u.pathname === "/" ? "" : u.pathname)).slice(0, 80); }
    catch (e) { return String(url || "").slice(0, 80); }
  }
  // `que`: { fila } para editar, o { pedido, secretos } para uno nuevo.
  function abrirForm(que) {
    const f = que.fila;
    enForm = f ? { id: f.id } : { pedido: que.pedido };
    el("prog-form-tit").textContent = T(f ? "prog.form.editar" : "prog.form.nuevo");
    const url = f ? f.url : (que.pedido && que.pedido.url) || "";
    campo.url.textContent = url;
    campo.url.title = url;
    campo.nombre.value = f ? f.nombre : nombreDe(url);
    const cada = (f && f.cada) || { tipo: "diario", hora: "08:00" };
    campo.tipo.value = cada.tipo;
    campo.n.value = cada.tipo === "horas" ? cada.n : Math.max(1, Math.ceil(minimo / 60));
    campo.dia.value = String(cada.tipo === "semanal" ? cada.dia : 0);
    campo.hora.value = cada.hora || "08:00";
    campo.avisar.value = f ? f.avisar : "cambio";
    campo.webhook.value = "";
    const hayWebhook = !!(f && f.webhook);
    campo.webhook.placeholder = hayWebhook ? T("prog.form.webhookHay") : "https://";
    campo.quitar.checked = false;
    el("prog-f-quitar-caja").classList.toggle("hidden", !hayWebhook);
    campo.ignorar.value = ((f && f.ignorar) || []).join("\n");
    // Lo que el trabajo llevaba y un programado no guarda. Las acciones con textos secretos
    // no se pueden repetir sin esos textos: ahí no se deja guardar.
    const secretos = (!f && que.secretos) || [];
    const trabado = secretos.includes("actions");
    const lista = secretos.map((s) => T("hist.secreto." + s)).join(", ");
    secretosAviso.textContent = !secretos.length ? ""
      : trabado ? T("prog.form.trabado", { lista }) : T("prog.form.secretos", { lista });
    secretosAviso.classList.toggle("hidden", !secretos.length);
    guardarBtn.disabled = trabado;
    errorForm("");
    pintarTipo();
    modal.classList.remove("hidden");
    campo.nombre.focus({ preventScroll: true });
    campo.nombre.select();
  }
  function cerrarForm() { modal.classList.add("hidden"); enForm = null; }
  // Lo cargado, o null (y el motivo a la vista) si falta algo.
  function leerForm() {
    const nombre = campo.nombre.value.trim();
    if (!nombre) { errorForm(T("prog.form.faltaNombre")); campo.nombre.focus(); return null; }
    const tipo = campo.tipo.value;
    let cada;
    if (tipo === "horas") {
      const n = Number(campo.n.value);
      if (!Number.isInteger(n) || n < 1) { errorForm(T("prog.form.faltaHoras")); campo.n.focus(); return null; }
      cada = { tipo, n };
    } else {
      const hora = campo.hora.value.slice(0, 5);
      if (!/^\d\d:\d\d$/.test(hora)) { errorForm(T("prog.form.faltaHora")); campo.hora.focus(); return null; }
      cada = tipo === "semanal" ? { tipo, dia: Number(campo.dia.value), hora } : { tipo, hora };
    }
    const datos = {
      nombre, cada, avisar: campo.avisar.value,
      ignorar: campo.ignorar.value.split("\n").map((t) => t.trim()).filter(Boolean),
    };
    // Una dirección escrita vale más que «quitar»; "" lo quita; sin mandarlo queda como está.
    const webhook = campo.webhook.value.trim();
    if (webhook) datos.webhook = webhook;
    else if (campo.quitar.checked) datos.webhook = "";
    return datos;
  }
  formu.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!enForm || guardarBtn.disabled) return;
    const datos = leerForm();
    if (!datos) return;
    errorForm("");
    guardarBtn.disabled = true;
    // Mientras viaja, el formulario se puede cerrar y hasta abrir para otro: lo que vuelve
    // es de `este`, y no toca un formulario que ya no es el suyo.
    const este = enForm, nuevo = !este.id;
    porHacer();
    try {
      const vista = nuevo
        ? await pedir("/api/programados", conJson("POST", { ...datos, pedido: este.pedido }), "prog.noGuardo")
        : await pedir(ruta(este.id), conJson("PUT", datos), "prog.noGuardo");
      if (enForm === este) cerrarForm();
      if (nuevo && vistaActual() !== "programados") irA("programados");     // al entrar se carga
      else if (vista) poner(vista);
      avisar(T(nuevo ? "prog.creado" : "prog.guardado"));
    } catch (err) {
      if (enForm === este) errorForm(err.message); else avisar(err.message);
    } finally {
      if (enForm === este) guardarBtn.disabled = false;
      seguir();
    }
  });
  campo.tipo.addEventListener("change", pintarTipo);
  el("prog-f-cancelar").addEventListener("click", cerrarForm);
  el("prog-form-cerrar").addEventListener("click", cerrarForm);
  // Clic en el fondo: cierra. Pero no si el botón se apretó adentro (seleccionar un texto
  // arrastrando y soltar afuera también termina en un «click» sobre el fondo).
  let apretadoEn = null;
  modal.addEventListener("mousedown", (e) => { apretadoEn = e.target; });
  modal.addEventListener("click", (e) => { if (e.target === modal && apretadoEn === modal) cerrarForm(); });
  window.addEventListener("keydown", (e) => { if (e.key === "Escape" && !modal.classList.contains("hidden")) cerrarForm(); });

  /* ---------- los botones ---------- */
  caja.addEventListener("click", async (e) => {
    const b = e.target.closest("button[data-prog]");
    // El segundo clic de un doble clic no cuenta: caería sobre el botón que quedó en ese lugar.
    if (!b || b.disabled || e.detail > 1) return;
    const f = filas.find((x) => x.id === b.dataset.id);
    if (!f) return;
    const accion = b.dataset.prog;
    if (accion === "editar") { avisar(""); abrirForm({ fila: f }); return; }
    if (accion === "borrar") { avisar(""); borrar(f); return; }
    if (ocupadas.has(f.id)) return;                      // ya hay un pedido suyo en viaje
    ocupadas.add(f.id);
    avisar("");
    try {
      if (accion === "corridas") await abrirCorridas(f);
      else if (accion === "correr") await correr(f);
      else if (accion === "pausar") await activar(f, false);
      else if (accion === "reanudar") await activar(f, true);
    } catch (err) {
      avisar(err.message);
      if (err.message === T("prog.noEsta")) quitar(f.id);
    } finally {
      ocupadas.delete(f.id);
      seguir();
    }
  });
  cajaCorridas.addEventListener("click", async (e) => {
    const b = e.target.closest('button[data-prog="ver"]');
    if (!b) return;
    avisarCorridas("");
    try { await verCorrida(b.dataset.id); } catch (err) { avisarCorridas(err.message); }
  });
  el("prog-corridas-cerrar").addEventListener("click", cerrarCorridas);
  el("prog-nuevo").addEventListener("click", () => como.classList.toggle("hidden"));
  el("prog-ir-historial").addEventListener("click", () => irA("historial"));

  alEntrar("programados", () => {
    como.classList.add("hidden");
    el("prog-ir-historial").classList.toggle("hidden", !vistaPermitida("historial"));
    cargar();
  });
  alSalir("programados", dejarDeSondear);
  // Al volver a la pestaña, se mira ya. Y estando en otra vista, el número del menú se
  // refresca de tanto en tanto (en ésta lo trae la lista).
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden && vistaActual() === "programados" && sondeo) cargar(true);
  });
  setInterval(() => { if (!document.hidden && vistaActual() !== "programados") novedades(); }, NOVEDADES_MS);

  // Desde el historial: programar el trabajo de esa fila.
  window.progProgramar = (fila) => {
    abrirForm({ pedido: fila.pedido && fila.pedido.url ? fila.pedido : { url: fila.url }, secretos: fila.secretos || [] });
  };
  window.progPuede = () => puede() && !SESION.programarFalta;
  // Cuando se sabe quién entró (o salió): el número del menú.
  window.progNovedades = novedades;
  window.progOlvidar = () => {
    porHacer();                             // lo que venía viajando era del que se fue
    filas.length = 0; corridas.length = 0;
    cerrarCorridas();
    cerrarForm();
    pintarNumero(0);
    resumen.textContent = "";
    avisar("");
    if (hayTabla) repintarTabla(caja);
    if (hayCorridas) repintarTabla(cajaCorridas);
  };
  // Al cambiar de idioma (lo llama `reapplyI18n` antes de repintar las tablas).
  window.progTraducir = () => {
    const sin = SESION && SESION.programarFalta;
    if (FALTA[sin]) falta.textContent = T(FALTA[sin]);
    if (hayTabla) traducir(); else pintarNumero(sinVer);
  };
})();
