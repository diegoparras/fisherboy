/* En vivo: una sesión de agente (receta, IA y persona en el mismo navegador del servidor).
   Se arranca con un formulario, se mira en vivo (la foto llega con espera larga), se puede
   tomar el control y, al terminar, quedan los archivos y una receta sugerida para guardar.
   Los secretos se mandan al arrancar y se borran del formulario: no se guardan en ningún lado. */

(function initAgente() {
  const form = document.getElementById("ag-form");
  if (!form) return;
  const el = (id) => document.getElementById(id);
  const cajaForm = el("ag-form-caja"), vivo = el("ag-vivo"), fin = el("ag-fin");
  const apagado = el("ag-apagado"), aviso = el("ag-aviso"), error = el("ag-error");
  const campoUrl = el("ag-url"), campoDominios = el("ag-dominios"), campoReceta = el("ag-receta");
  const elegirReceta = el("ag-receta-sel"), campoVariables = el("ag-variables");
  const secretos = el("ag-secretos"), campoSesion = el("ag-sesion"), listaSesiones = el("ag-sesiones-lista");
  const img = el("ag-frame"), espera = el("ag-espera"), tipeo = el("ag-tipeo"), escena = el("ag-stage");
  const estadoEl = el("ag-estado"), donde = el("ag-donde"), registro = el("ag-log");
  const motivo = el("ag-motivo"), alerta = el("ag-alerta"), okCaja = el("ag-ok");
  const barra = el("ag-nav"), dir = el("ag-dir"), manejo = el("ag-manejo");
  const btnTomar = el("ag-tomar"), btnDevolver = el("ag-devolver");
  const capturasBtn = el("ag-ver-capturas"), capturasPre = el("ag-capturas");
  const sugeridaAviso = el("ag-sugerida-aviso"), sugeridaCaja = el("ag-sugerida-caja");

  const ESTADOS = {
    arrancando: "ag.estado.arrancando", corriendo: "ag.estado.corriendo", humano: "ag.estado.humano",
    esperando_humano: "ag.estado.esperando_humano", esperando_ok: "ag.estado.esperando_ok",
    terminado: "ag.estado.terminado", cerrado: "ag.estado.cerrado", error: "ag.estado.error",
  };
  const ORIGENES = { receta: "ag.origen.receta", ia: "ag.origen.ia", humano: "ag.origen.humano" };
  const TERMINADOS = ["terminado", "cerrado", "error"];
  const EN_MANOS = ["humano", "esperando_humano"];
  const ESPERA_MS = 4000, RESUMEN_MS = 1500, PAUSA_MS = 400, LOG_MAX = 300;

  // La sesión que se está mirando: su token, el tamaño del navegador remoto y la última foto.
  let token = null, W = 1280, H = 800, seq = 0, estado = "", ultimo = null;
  let inicio = { url: "", dominios: [] };      // con qué arrancó: para guardar la receta sugerida
  let turno = 0, corte = null, reloj = null, blobPrev = null, sugerida = null;

  const esperar = (ms) => new Promise((r) => setTimeout(r, ms));
  function mostrar(que) {
    cajaForm.classList.toggle("hidden", que !== "form");
    vivo.classList.toggle("hidden", que !== "vivo");
    fin.classList.toggle("hidden", que !== "fin");
    apagado.classList.toggle("hidden", que !== "apagado");
  }
  function decir(caja, texto) {
    caja.textContent = texto || "";
    caja.classList.toggle("hidden", !texto);
  }
  async function detalle(r, clave) {
    const d = await r.json().catch(() => ({}));
    return typeof d.detail === "string" && d.detail ? d.detail : T(clave);
  }

  /* ---------- el formulario ---------- */
  function filaSecreto(nombre, sola) {
    const fila = document.createElement("div");
    fila.className = "ag-sec-fila";
    if (sola) fila.dataset.sola = "1";       // la trajo la receta, no la persona
    fila.innerHTML = `<input class="ag-sec-nombre mono" type="text" autocomplete="off" spellcheck="false" maxlength="60">` +
      `<input class="ag-sec-valor" type="password" autocomplete="new-password">` +
      `<button type="button" class="fbtn ghost"><svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M18 6 6 18M6 6l12 12"/></svg></button>`;
    const [nom, val, quitar] = fila.children;
    nom.value = nombre || "";
    nom.setAttribute("aria-label", T("ag.secretos.nombre"));
    val.setAttribute("aria-label", T("ag.secretos.valor"));
    quitar.setAttribute("aria-label", T("ag.secretos.quitar"));
    quitar.title = T("ag.secretos.quitar");
    quitar.addEventListener("click", () => fila.remove());
    secretos.appendChild(fila);
    return fila;
  }
  // Los secretos que nombra la receta aparecen solos, para cargarles el valor.
  function detectarSecretos() {
    const nombra = new Set([...(campoReceta.value || "").matchAll(/\{\{secret:([A-Za-z0-9_]+)\}\}/g)].map((m) => m[1]));
    // Las que vinieron solas, siguen vacías y la receta ya no nombra: estaban a medio escribir.
    secretos.querySelectorAll(".ag-sec-fila[data-sola]").forEach((f) => {
      if (!nombra.has(f.querySelector(".ag-sec-nombre").value.trim()) && !f.querySelector(".ag-sec-valor").value) f.remove();
    });
    const tiene = new Set([...secretos.querySelectorAll(".ag-sec-nombre")].map((i) => i.value.trim()));
    for (const nombre of nombra) {
      if (!tiene.has(nombre)) filaSecreto(nombre, true);
    }
  }
  campoReceta.addEventListener("change", detectarSecretos);
  campoReceta.addEventListener("input", detectarSecretos);
  el("ag-sec-agregar").addEventListener("click", () => filaSecreto("").querySelector("input").focus());

  const listaDominios = (texto) => [...new Set(String(texto || "").split(/[\s,;]+/)
    .map((d) => d.trim().toLowerCase()).filter(Boolean))];

  // Lo que se manda a /api/agent/start, o un error para mostrar.
  function armar() {
    let url = campoUrl.value.trim(), dominios = listaDominios(campoDominios.value), pasos = [];
    const texto = campoReceta.value.trim();
    if (texto) {
      let dato;
      try { dato = JSON.parse(texto); } catch (e) { return { error: T("ag.err.receta") }; }
      if (Array.isArray(dato)) pasos = dato;
      else if (dato && Array.isArray(dato.pasos)) {
        // Lo que baja «Exportar» en Recetas: trae su dirección y sus dominios.
        pasos = dato.pasos;
        if (!url && typeof dato.url === "string") url = dato.url;
        if (!dominios.length && Array.isArray(dato.dominios)) dominios = listaDominios(dato.dominios.join(","));
      } else return { error: T("ag.err.receta") };
    }
    if (!/^https?:\/\/\S+$/i.test(url)) return { error: T("ag.err.url") };
    if (SESION && SESION.agenteAbierto && !dominios.length) return { error: T("ag.err.dominios") };
    const variables = {};
    for (const linea of campoVariables.value.split("\n")) {
      if (!linea.trim()) continue;
      const i = linea.indexOf("=");
      const clave = i > 0 ? linea.slice(0, i).trim() : "";
      if (!clave) return { error: T("ag.err.variables", { linea: linea.trim() }) };
      variables[clave] = linea.slice(i + 1).trim();
    }
    const claves = {};
    secretos.querySelectorAll(".ag-sec-fila").forEach((f) => {
      const nombre = f.querySelector(".ag-sec-nombre").value.trim();
      if (nombre) claves[nombre] = f.querySelector(".ag-sec-valor").value;
    });
    return { cuerpo: {
      url, dominios, receta: pasos, variables, secretos: claves,
      session: campoSesion.value.trim(), ia: el("ag-ia").checked,
      objetivo: el("ag-objetivo").value.trim(), mantener: el("ag-mantener").checked,
      traza: el("ag-traza").checked,
    } };
  }

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    decir(error, "");
    const { cuerpo, error: falla } = armar();
    if (falla) { decir(error, falla); return; }
    const boton = el("ag-arrancar");
    boton.disabled = true;
    let r;
    try {
      r = await fetch("/api/agent/start", {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(cuerpo),
      });
    } catch (err) { r = null; }
    finally {
      boton.disabled = false;
      // El valor de cada secreto ya viajó: no queda en la página.
      secretos.querySelectorAll(".ag-sec-valor").forEach((i) => { i.value = ""; });
    }
    if (!r || !r.ok) { decir(error, r ? await detalle(r, "ag.err.arranque") : T("ag.err.arranque")); return; }
    const d = await r.json();
    inicio = { url: cuerpo.url, dominios: cuerpo.dominios };
    abrir(d.token, d.estado, d.ancho, d.alto);
  });

  /* ---------- la biblioteca y las sesiones guardadas ---------- */
  async function cargarListas() {
    try {
      const r = await fetch("/api/recetas");
      const d = r.ok ? await r.json() : null;
      const elegida = elegirReceta.value;
      [...elegirReceta.options].slice(1).forEach((o) => o.remove());
      ((d && d.disponible !== false && d.recetas) || []).forEach((rec) => {
        const o = document.createElement("option");
        o.value = rec.id; o.textContent = rec.nombre + (rec.sitio ? " · " + rec.sitio : "");
        elegirReceta.appendChild(o);
      });
      elegirReceta.value = [...elegirReceta.options].some((o) => o.value === elegida) ? elegida : "";
    } catch (e) { /* sin biblioteca, se pega a mano */ }
    try {
      const r = await fetch("/api/sesiones");
      const d = r.ok ? await r.json() : null;
      listaSesiones.replaceChildren(...((d && d.sesiones) || []).map((s) => {
        const o = document.createElement("option");
        o.value = s.nombre; if (s.sitio) o.label = s.nombre + " · " + s.sitio;
        return o;
      }));
    } catch (e) { /* el nombre se escribe a mano */ }
  }
  function cargar(datos) {
    if (typeof datos.url === "string") campoUrl.value = datos.url;
    if (Array.isArray(datos.dominios)) campoDominios.value = datos.dominios.join(", ");
    if (Array.isArray(datos.pasos)) campoReceta.value = JSON.stringify(datos.pasos, null, 2);
    detectarSecretos();
    decir(error, "");
  }
  elegirReceta.addEventListener("change", async () => {
    const id = elegirReceta.value;
    if (!id) return;
    try {
      const r = await fetch("/api/recetas/" + encodeURIComponent(id));
      if (!r.ok) throw new Error(await detalle(r, "ag.err.receta"));
      cargar(await r.json());
    } catch (e) { decir(error, e.message); }
  });

  /* ---------- la sesión en vivo ---------- */
  function abrir(t, est, ancho, alto) {
    token = t; W = ancho || 1280; H = alto || 800; seq = 0; estado = est || "arrancando"; ultimo = null;
    registro.replaceChildren();
    img.hidden = true; img.removeAttribute("src"); espera.hidden = false;
    pintar({ estado });
    mostrar("vivo");
    seguir();
  }
  function seguir() {
    parar();
    const mio = ++turno;
    corte = new AbortController();
    fotos(mio, corte.signal);
    consultar();
    reloj = setInterval(consultar, RESUMEN_MS);
  }
  function parar() {
    turno++;
    if (corte) { corte.abort(); corte = null; }
    if (reloj) { clearInterval(reloj); reloj = null; }
  }
  // La foto llega con espera larga: el pedido vuelve en cuanto cambia, o vacío a los 4 s.
  async function fotos(mio, senal) {
    while (token && turno === mio) {
      const desde = Date.now();
      let r = null;
      try {
        r = await fetch(`/api/agent/${token}/frame?desde=${seq}&esperar_ms=${ESPERA_MS}`, { cache: "no-store", signal: senal });
      } catch (e) {
        if (turno !== mio) return;
        await esperar(1000);
        continue;
      }
      if (turno !== mio) return;
      if (r.status === 404) { perdida(); return; }
      if (r.status === 401 || r.status === 403) { parar(); return; }   // venció el login
      const est = r.headers.get("X-Agent-Estado") || "";
      if (r.status === 200) {
        seq = parseInt(r.headers.get("X-Agent-Seq") || "0", 10) || seq;
        const blob = await r.blob().catch(() => null);
        if (blob && turno === mio) {
          if (blobPrev) URL.revokeObjectURL(blobPrev);
          blobPrev = URL.createObjectURL(blob);
          img.src = blobPrev; img.hidden = false; espera.hidden = true;
        }
      }
      if (est && est !== estado) consultar();
      if (TERMINADOS.includes(est)) return;
      // Un servidor que contesta enseguida (sin espera larga) no se pide a lo loco.
      if (r.status !== 200 && Date.now() - desde < PAUSA_MS) await esperar(PAUSA_MS);
    }
  }
  async function consultar() {
    const t = token, mio = turno;
    if (!t) return;
    let r;
    try { r = await fetch(`/api/agent/${t}`, { cache: "no-store" }); } catch (e) { return; }
    if (t !== token || mio !== turno) return;
    if (r.status === 404) { perdida(); return; }
    if (r.status === 401 || r.status === 403) { parar(); return; }
    if (!r.ok) return;
    pintar(await r.json());
  }
  function perdida() {
    parar();
    token = null;
    decir(aviso, T("ag.perdida"));
    mostrar("form");
  }

  function textoPaso(p) {
    const partes = [String(p.do || "?")];
    ["sel", "url", "texto", "text", "motivo", "objetivo", "error"].forEach((k) => {
      if (typeof p[k] === "string" && p[k]) partes.push(p[k]);
    });
    const origen = ORIGENES[p.origen] ? T(ORIGENES[p.origen]) + ": " : "";
    return origen + partes.join(" · ");
  }
  function pintarLog(log) {
    const pasos = (log || []).slice(-LOG_MAX);
    registro.replaceChildren(...pasos.map((p) => {
      const li = document.createElement("li");
      li.textContent = textoPaso(p || {});
      if (p && p.ok === false) li.className = "error";
      return li;
    }));
  }
  function pintar(r) {
    ultimo = r;
    estado = r.estado || estado;
    estadoEl.textContent = T(ESTADOS[estado] || "ag.estado.corriendo");
    estadoEl.dataset.estado = estado;
    donde.textContent = r.url || "";
    if (document.activeElement !== dir) dir.value = r.url || "";
    const enManos = EN_MANOS.includes(estado);
    btnTomar.classList.toggle("hidden", enManos || estado === "esperando_ok");
    btnDevolver.classList.toggle("hidden", !enManos);
    barra.classList.toggle("hidden", !enManos);
    manejo.classList.toggle("hidden", !enManos);
    escena.classList.toggle("manejable", enManos);
    decir(motivo, enManos ? r.motivo_humano || T("ag.estado." + "humano") : "");
    decir(alerta, r.alerta || "");
    const pedido = estado === "esperando_ok" && r.ok_pedido;
    okCaja.classList.toggle("hidden", !pedido);
    el("ag-ok-texto").textContent = pedido ? r.ok_pedido.texto || "" : "";
    el("ag-ok-motivo").textContent = pedido ? r.ok_pedido.motivo || "" : "";
    if (r.log) pintarLog(r.log);
    if (TERMINADOS.includes(estado)) terminar(r);
  }

  /* ---------- manejarla: tomar el control, el OK, clics y teclas ---------- */
  async function mandar(accion, cuerpo) {
    if (!token) return null;
    decir(aviso, "");
    let r;
    try {
      r = await fetch(`/api/agent/${token}/${accion}`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: cuerpo ? JSON.stringify(cuerpo) : undefined,
      });
    } catch (e) { decir(aviso, T("ag.err.red")); return null; }
    if (!r.ok && accion !== "event") decir(aviso, await detalle(r, "ag.err.red"));
    if (accion !== "event") consultar();
    return r;
  }
  btnTomar.addEventListener("click", () => mandar("takeover"));
  btnDevolver.addEventListener("click", () => mandar("resume"));
  el("ag-ok-si").addEventListener("click", () => mandar("ok"));
  el("ag-ok-no").addEventListener("click", () => mandar("no"));

  const enManos = () => EN_MANOS.includes(estado);
  const punto = (e) => {
    const r = img.getBoundingClientRect();
    return { x: (e.clientX - r.left) * (W / r.width), y: (e.clientY - r.top) * (H / r.height) };
  };
  img.addEventListener("click", (e) => {
    if (!enManos()) return;
    mandar("event", { tipo: "click", ...punto(e) });
    tipeo.focus({ preventScroll: true });     // el foco vuelve al campo oculto para poder escribir
  });
  img.addEventListener("dblclick", (e) => { if (enManos()) mandar("event", { tipo: "doble", ...punto(e) }); });
  escena.addEventListener("wheel", (e) => {
    if (!enManos()) return;
    e.preventDefault();
    mandar("event", { tipo: "scroll", dy: e.deltaY });
  }, { passive: false });
  const ESPECIALES = ["Enter", "Tab", "Backspace", "Delete", "Escape", "ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight"];
  tipeo.addEventListener("keydown", (e) => {
    if (ESPECIALES.includes(e.key)) { e.preventDefault(); mandar("event", { tipo: "tecla", tecla: e.key }); }
  });
  tipeo.addEventListener("input", () => {
    const t = tipeo.value;
    if (t) { tipeo.value = ""; mandar("event", { tipo: "texto", texto: t }); }
  });
  function irADireccion() {
    let u = dir.value.trim();
    if (!u) return;
    if (!/^https?:\/\//i.test(u)) u = "https://" + u;
    mandar("event", { tipo: "navegar", url: u });
  }
  el("ag-ir").addEventListener("click", irADireccion);
  dir.addEventListener("keydown", (e) => {
    if (e.key === "Enter") { e.preventDefault(); irADireccion(); }
  });
  el("ag-atras").addEventListener("click", () => mandar("event", { tipo: "atras" }));
  el("ag-recargar").addEventListener("click", () => mandar("event", { tipo: "recargar" }));

  /* ---------- cerrarla y lo que deja ---------- */
  async function soltar() {
    const t = token;
    parar();
    token = null;
    if (t) { try { await fetch(`/api/agent/${t}`, { method: "DELETE" }); } catch (e) { /* vence sola */ } }
  }
  function aLaPrimera() {
    estado = ""; ultimo = null; sugerida = null;
    decir(aviso, "");
    mostrar("form");
  }
  el("ag-cerrar").addEventListener("click", () => {
    warnModal(T("ag.cerrar.tit"), T("ag.cerrar.cuerpo"), async () => { await soltar(); aLaPrimera(); }, T("ag.cerrar"));
  });
  el("ag-nueva").addEventListener("click", async () => { await soltar(); aLaPrimera(); });

  function terminar(r) {
    parar();
    el("ag-resumen").textContent = r.resumen || T("ag.estado." + (r.estado === "error" ? "error" : "terminado"));
    decir(el("ag-fin-error"), r.error || "");
    const lista = el("ag-archivos");
    lista.replaceChildren(...(r.archivos || []).map((a) => {
      const li = document.createElement("li"), link = document.createElement("a");
      link.href = `/api/agent/${token}/files/${a.n}`;
      link.setAttribute("download", a.nombre || "");
      link.className = "link";
      link.textContent = `${a.nombre || ""} (${tablaTamano(a.bytes || 0)})`;
      li.appendChild(link);
      return li;
    }));
    capturasBtn.textContent = T("ag.capturas", { n: r.capturas || 0 });
    capturasBtn.classList.toggle("hidden", !r.capturas);
    decir(capturasPre, "");
    decir(sugeridaAviso, "");
    sugeridaCaja.classList.add("hidden");
    mostrar("fin");
  }
  capturasBtn.addEventListener("click", async () => {
    if (!token) return;
    try {
      const r = await fetch(`/api/agent/${token}/captures`);
      if (!r.ok) throw new Error(await detalle(r, "ag.err.red"));
      decir(capturasPre, JSON.stringify((await r.json()).capturas || [], null, 2));
    } catch (e) { decir(sugeridaAviso, e.message); }
  });
  el("ag-sugerida").addEventListener("click", async () => {
    if (!token) return;
    decir(sugeridaAviso, "");
    try {
      const r = await fetch(`/api/agent/${token}/receta-sugerida`);
      if (!r.ok) throw new Error(await detalle(r, "ag.err.red"));
      sugerida = await r.json();
    } catch (e) { decir(sugeridaAviso, e.message); return; }
    if (!sugerida.receta || !sugerida.receta.length) {
      sugeridaCaja.classList.add("hidden");
      decir(sugeridaAviso, T("ag.sugerida.vacia"));
      return;
    }
    el("ag-sugerida-json").textContent = JSON.stringify(sugerida.receta, null, 2);
    el("ag-sugerida-notas").replaceChildren(...[...(sugerida.notas || []),
      ...(sugerida.omitidos || []).map((o) => `${o.url || ""} — ${o.motivo || ""}`)].map((n) => {
      const li = document.createElement("li"); li.textContent = n; return li;
    }));
    const nombre = el("ag-sugerida-nombre");
    if (!nombre.value) {
      try { nombre.value = new URL(inicio.url).hostname.replace(/^www\./, ""); } catch (e) { /* queda vacío */ }
    }
    sugeridaCaja.classList.remove("hidden");
  });
  el("ag-guardar-receta").addEventListener("click", async () => {
    if (!sugerida) return;
    const nombre = el("ag-sugerida-nombre").value.trim();
    let r;
    try {
      r = await fetch("/api/recetas", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ nombre, url: inicio.url, dominios: inicio.dominios, pasos: sugerida.receta }),
      });
    } catch (e) { decir(sugeridaAviso, T("ag.err.red")); return; }
    decir(sugeridaAviso, r.ok ? T("ag.guardada", { nombre }) : await detalle(r, "ag.err.red"));
    if (r.ok) cargarListas();
  });

  /* ---------- entrar y salir de la vista ---------- */
  async function entrar() {
    decir(error, "");
    el("ag-dominios-falta").classList.toggle("hidden", !(SESION && SESION.agenteAbierto));
    cargarListas();
    if (token) { mostrar(fin.classList.contains("hidden") ? "vivo" : "fin"); if (!TERMINADOS.includes(estado)) seguir(); return; }
    let d;
    try {
      const r = await fetch("/api/agent");
      d = r.ok ? await r.json() : null;
    } catch (e) { d = null; }
    if (vistaActual() !== "en-vivo" || token) return;
    if (d && d.encendido === false) { mostrar("apagado"); return; }
    // Después de recargar la página: la sesión que siga viva se retoma.
    const viva = ((d && d.sesiones) || []).find((s) => !TERMINADOS.includes(s.estado));
    if (viva) {
      inicio = { url: viva.inicio || viva.url || "", dominios: Array.isArray(viva.dominios) ? viva.dominios : [] };
      abrir(viva.token, viva.estado);
      return;
    }
    mostrar("form");
  }
  alEntrar("en-vivo", entrar);
  alSalir("en-vivo", parar);

  // Para abrir «En vivo» con algo ya cargado: una receta de la biblioteca, o el historial.
  window.agenteCargar = async (datos) => {
    irA("en-vivo");
    if (token && TERMINADOS.includes(estado)) { await soltar(); aLaPrimera(); }
    cargar(datos || {});
    if (token) decir(aviso, T("ag.ocupada"));
  };
  window.agenteOlvidar = () => {
    parar();
    token = null; estado = ""; ultimo = null; sugerida = null;
    inicio = { url: "", dominios: [] };
    form.reset();
    secretos.replaceChildren();
    registro.replaceChildren();
    [...elegirReceta.options].slice(1).forEach((o) => o.remove());
    listaSesiones.replaceChildren();
    if (blobPrev) { URL.revokeObjectURL(blobPrev); blobPrev = null; }
    img.hidden = true; img.removeAttribute("src");
    dir.value = ""; donde.textContent = "";
    el("ag-resumen").textContent = "";
    el("ag-archivos").replaceChildren();
    el("ag-sugerida-json").textContent = "";
    el("ag-sugerida-notas").replaceChildren();
    el("ag-sugerida-nombre").value = "";
    sugeridaCaja.classList.add("hidden");
    [aviso, error, el("ag-fin-error"), capturasPre, sugeridaAviso].forEach((c) => decir(c, ""));
    mostrar("none");
  };
  // Al cambiar de idioma.
  window.agenteTraducir = () => {
    secretos.querySelectorAll(".ag-sec-fila").forEach((f) => {
      const [nom, val, quitar] = f.children;
      nom.setAttribute("aria-label", T("ag.secretos.nombre"));
      val.setAttribute("aria-label", T("ag.secretos.valor"));
      quitar.setAttribute("aria-label", T("ag.secretos.quitar"));
      quitar.title = T("ag.secretos.quitar");
    });
    if (!ultimo) return;
    // Terminada, sólo cambian los textos: volver a pintarla borraría lo que se abrió.
    if (!TERMINADOS.includes(ultimo.estado)) { pintar(ultimo); return; }
    estadoEl.textContent = T(ESTADOS[ultimo.estado]);
    capturasBtn.textContent = T("ag.capturas", { n: ultimo.capturas || 0 });
  };
})();
