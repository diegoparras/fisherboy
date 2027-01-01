/* El resultado de un trabajo: resumen, registros, enlaces, archivos y descargas. */

// Los listados del resultado se arman como texto (innerHTML) y la tabla necesita un nodo:
// cada uno deja un hueco `data-tabla` y anota acá con qué montarlo cuando el HTML ya está.
const tablasPendientes = [];
function huecoTabla(opts) {
  tablasPendientes.push(opts);
  return `<div data-tabla="${opts.id}"></div>`;
}
function montarPendientes(raiz) {
  tablasPendientes.splice(0).forEach((opts) => montarTabla(raiz.querySelector(`[data-tabla="${opts.id}"]`), opts));
}
const enlaceBuscable = (u) => /^https?:\/\//i.test(u || "");
const enlaceHttp = (u) => (/^https?:/.test(u) ? u : "https://" + u);

// La nota que el sitio le frenó al servidor espera en la extensión de quien la pidió. Un día,
// que es lo que el trabajo vive en la cola: una fila más vieja del historial ya no está ahí.
function esperaEnTuChrome(sobre) {
  return sobre.status === "error" && !!(sobre.meta || {}).en_tu_chrome
    && Date.now() - Date.parse(sobre.created_at) < 24 * 60 * 60 * 1000;
}

function render(sobre) {
  currentSobre = sobre;
  wrap.classList.remove("hidden");
  pill.innerHTML = statusPill(sobre.status);
  jobChip.textContent = sobre.job_id.slice(0, 12) + "…";
  document.getElementById("dlcard").classList.toggle("hidden", sobre.status !== "ok");
  const canSend = sobre.status === "ok" && !!(sobre.content_md && sobre.content_md.trim());
  document.getElementById("send-escriba").classList.toggle("hidden", !canSend);

  const m = sobre.meta || {};
  const chips = [];
  if (sobre.tier_usado != null) chips.push(`tier ${sobre.tier_usado}${m.tier_name ? " · " + m.tier_name : ""}`);
  if (m.proxied) chips.push("vía proxy");
  if (Array.isArray(m.escalation) && m.escalation.length) chips.push(`escaló ${m.escalation.length}×`);
  if (sobre.anonimizado) chips.push("anonimizado");
  if (m.entidades_anonimizadas != null) chips.push(`${m.entidades_anonimizadas} entidades`);
  if (m.http_status) chips.push(`HTTP ${m.http_status}`);
  if (m.paginas) chips.push(`${m.paginas} páginas`);
  if (m.paginas_barridas) chips.push(`${m.paginas_barridas} págs barridas`);
  if (m.api_endpoints != null) chips.push(`${m.api_endpoints} endpoints`);
  if (m.records && m.records.length) chips.push(`${m.records.length} registros`);
  if (m.nodos) chips.push(`${m.nodos} nodos`);
  if (m.hyperlinks_total != null) chips.push(`${m.hyperlinks_total} links`);
  if (m.bytes) chips.push(`${(m.bytes / 1024).toFixed(1)} KB`);
  metaEl.innerHTML = chips.map(c => `<span class="chip">${c}</span>`).join("");

  // Se puede cancelar mientras espera o corre (los que llegan del historial ya terminaron).
  cancelarBtn.classList.toggle("hidden", !(sobre.status === "pendiente" || sobre.status === "en_proceso"));

  let html = "";
  if (m.cancelado) { bodyEl.innerHTML = `<div class="placeholder">${escapeHtml(T("res.cancelado"))}</div>`; return; }
  if (sobre.status === "error") {
    html = `<div class="err-box">${escapeHtml(sobre.error || "Error desconocido")}</div>`;
    // Si frenaron al servidor, el navegador de la persona quizás sí entre.
    const conExtension = m.frenado && vistaPermitida("extension");
    if (conExtension) html += `<p class="help">${escapeHtml(T(esperaEnTuChrome(sobre) ? "res.enTuChrome" : "res.frenado"))}</p>`;
    // Si la página no se pudo leer, quizás haya una copia pública.
    const conCopias = !m.copia && m.origen !== "agente" && enlaceBuscable(sobre.source_url);
    if (conExtension || conCopias)
      html += '<p class="tras-error">' +
        (conExtension ? `<a class="fbtn" href="#/extension">${escapeHtml(T("nav.v.extension"))}</a> ` : "") +
        (conCopias ? `<button type="button" class="fbtn" data-buscar-copias>${escapeHtml(T("copias.btn"))}</button>` : "") + "</p>";
    // Una sesión de agente que falló igual deja sus pasos y lo que bajó: se muestran abajo.
    if (m.origen !== "agente") { bodyEl.innerHTML = html; return; }
  } else if (sobre.status !== "ok") {
    bodyEl.innerHTML = renderProgress(m.progress);
    return;
  }

  tablasPendientes.length = 0;
  // Un resultado del historial que pasó el tope: quedó la fila, no el contenido.
  html += avisosDelResultado(m);
  if (m.sin_contenido) html += `<p class="vista-aviso">${escapeHtml(T("hist.sinContenido"))}</p>`;

  // Capturas que dejaron las acciones. Son bytes: no vienen en el sobre, se piden por su
  // endpoint (con la cookie de sesión, por eso alcanza con un <img src>).
  // Los de una sesión de agente pueden ser cualquier cosa (.csv, .zip): sólo una imagen se ve.
  const shots = m.artifact_names || [];
  const esImagen = (n) => /\.(png|jpe?g|gif|webp)$/i.test(n);
  if (shots.length) {
    const titulo = m.origen === "agente" ? T("res.archivos", { n: shots.length })
      : `${shots.length} captura${shots.length === 1 ? "" : "s"}`;
    html += `<div class="flabel">${escapeHtml(titulo)}</div><div class="shots">` +
      shots.map(n => {
        const u = `/api/jobs/${encodeURIComponent(sobre.job_id)}/artifacts/${encodeURIComponent(n)}`;
        const prev = esImagen(n) ? `<img src="${u}" alt="${escapeHtml(n)}" loading="lazy">` : "";
        return `<a class="shot" href="${u}" target="_blank" rel="noopener">${prev}<span class="shot-name">${escapeHtml(n)}</span></a>`;
      }).join("") + `</div>`;
  }

  // Qué hizo cada acción. Sirve para depurar selectores; los secretos ya vienen redactados.
  const alog = m.actions_log || [];
  if (alog.length) {
    html += `<details class="fcat"><summary>${CHAT_ICO}<b>Acciones ejecutadas</b><span class="fcount">${alog.length}</span></summary><div class="actlog">` +
      alog.map(st => {
        const extra = st.error ? " · " + escapeHtml(st.error)
          : (st.rounds != null ? ` · ${st.rounds} vueltas` : (st.bytes != null ? ` · ${(st.bytes / 1024).toFixed(0)} KB` : ""));
        return `<span class="st${st.ok ? "" : " bad"}">${st.ok ? "✓" : "✗"} <b>${escapeHtml(st.do || "")}</b>${st.sel ? " " + escapeHtml(st.sel) : ""}${extra}</span>`;
      }).join("") + `</div></details>`;
  }

  // Registros aplanados (productos/resultados) — lo más útil
  const recs = m.records || [];
  if (recs.length) {
    // La columna de precio sólo aparece si algún registro lo trae.
    const columnas = [{ clave: "titulo", titulo: "tabla.col.titulo", orden: "texto" }];
    if (recs.some(r => r.price != null)) columnas.push({ clave: "precio", titulo: "tabla.col.precio", orden: "numero", clase: "num" });
    if (recs.some(r => r.url)) columnas.push({ clave: "enlace", titulo: "tabla.col.enlace", orden: "texto" });
    html += `<div class="flabel">${recs.length} registros extraídos</div>` + huecoTabla({
      id: "registros", columnas,
      filas: recs.map(r => ({ titulo: r.title || r.id || "—", precio: r.price != null ? String(r.price) : "", enlace: r.url || "" })),
      celda: (f, col) => col === "enlace" && f.enlace
        ? `<a class="link" href="${escapeHtml(enlaceHttp(f.enlace))}" target="_blank" rel="noopener">${escapeHtml(f.enlace)}</a>`
        : escapeHtml(f[col]),
    });
  }
  // Endpoints capturados (capture_api)
  if (Array.isArray(m.api_urls) && m.api_urls.length) {
    html += `<div class="flabel">Endpoints JSON capturados</div>` + huecoTabla({
      id: "endpoints", columnas: [{ clave: "url", titulo: "tabla.col.direccion", orden: "texto", clase: "mono" }],
      filas: m.api_urls.map(u => ({ url: u })),
    });
  }
  // Cuerpo: JSON capturado (pre) o markdown RENDERIZADO
  if (sobre.content_json) {
    html += `<div class="preview"><pre>${escapeHtml(JSON.stringify(sobre.content_json, null, 2).slice(0, 12000))}</pre></div>`;
  } else if (sobre.output_format === "json") {
    html += `<div class="preview"><pre>${highlightTokens(sobre.content_md || "(sin contenido)")}</pre></div>`;
  } else {
    html += `<div class="md">${renderMarkdown(sobre.content_md || "_(sin contenido)_")}</div>`;
  }
  // Árbol del spider (jerarquía padre→hijos)
  if (m.tree) {
    html += `<details class="links" open><summary>Mapa del sitio (árbol de la araña)</summary>` +
      `<div class="tree">${renderTree(m.tree)}</div></details>`;
  }
  // Hipervínculos del barrido
  const links = m.hyperlinks || [];
  if (links.length) {
    html += `<details class="links"><summary>${m.hyperlinks_total} hipervínculos recuperados</summary>` + huecoTabla({
      id: "enlaces", columnas: [{ clave: "url", titulo: "tabla.col.direccion", orden: "texto", clase: "mono" }],
      filas: links.map(u => ({ url: u })),
      celda: (f) => `<a class="link" href="${escapeHtml(f.url)}" target="_blank" rel="noopener">${escapeHtml(f.url)}</a>`,
    }) + `</details>`;
  }
  // Archivos y media descargables
  html += renderFiles(m.files);
  bodyEl.innerHTML = html;
  montarPendientes(bodyEl);
}

// Lo que la persona tiene que saber de este resultado: de dónde salió, y si le falta algo.
function avisosDelResultado(m) {
  let h = "";
  if (m.copia) {
    const ver = m.copia.url ? ` <a class="link" href="${escapeHtml(m.copia.url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(T("copias.archivo"))}</a>` : "";
    h += `<p class="vista-aviso">${escapeHtml(T("res.copia", { fecha: fechaDeCopia(m.copia) }))}${ver}</p>`;
  }
  (m.avisos || []).forEach((a) => {
    const datos = { ...a };
    if (a.total) datos.pct = Math.max(1, Math.round((100 * a.sin_leer) / a.total));
    const boton = a.codigo === "suscriptores"
      ? ` <button type="button" class="fbtn" data-buscar-copias>${escapeHtml(T("copias.btn"))}</button>` : "";
    h += `<p class="vista-aviso">${escapeHtml(T("res.aviso." + a.codigo, datos))}${boton}</p>`;
  });
  return h;
}
bodyEl.addEventListener("click", (e) => {
  if (!e.target.closest("[data-buscar-copias]") || !currentSobre) return;
  buscarCopias(currentSobre.source_url);
  form.url.scrollIntoView({ block: "center" });
});

/* ---------- cancelar el trabajo que se está mirando ---------- */
const cancelarBtn = document.getElementById("cancelar-btn");
function cancelando(si) {
  cancelarBtn.disabled = si;
  cancelarBtn.querySelector("span").textContent = T(si ? "res.cancelando" : "res.cancelar");
}
let siguiendo = null;             // el id entero del trabajo en curso (en pantalla va recortado)
cancelarBtn.addEventListener("click", async () => {
  const id = siguiendo;
  if (!id) return;
  cancelando(true);
  try {
    const r = await fetch(`/api/jobs/${encodeURIComponent(id)}/cancelar`, { method: "POST" });
    if (!r.ok) throw new Error(String(r.status));
    if (siguiendo === id) await poll(id);         // si no había empezado ya está; si no, sigue mirando
  } catch (e) {
    cancelando(false);
    cancelarBtn.querySelector("span").textContent = T("res.noCancelo");
  }
});

/* ---------- Archivos y media (manifiesto descargable) ---------- */
const FILE_CATS = [
  ["document", "files.cat.document", `<svg class="ico" viewBox="0 0 24 24"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6"/></svg>`],
  ["archive",  "files.cat.archive", `<svg class="ico" viewBox="0 0 24 24"><path d="M21 8v13H3V8M1 3h22v5H1zM10 12h4"/></svg>`],
  ["audio",    "files.cat.audio", `<svg class="ico" viewBox="0 0 24 24"><path d="M9 18V5l12-2v13"/><circle cx="6" cy="18" r="3"/><circle cx="18" cy="16" r="3"/></svg>`],
  ["video",    "files.cat.video", `<svg class="ico" viewBox="0 0 24 24"><path d="m23 7-7 5 7 5zM1 5h15v14H1z"/></svg>`],
  ["image",    "files.cat.image", `<svg class="ico" viewBox="0 0 24 24"><path d="M3 3h18v18H3z"/><circle cx="8.5" cy="8.5" r="1.5"/><path d="m21 15-5-5L5 21"/></svg>`],
  ["embed",    "files.cat.embed", `<svg class="ico" viewBox="0 0 24 24"><path d="m16 18 6-6-6-6M8 6l-6 6 6 6"/></svg>`],
];
const DL_ICO = `<svg class="ico" viewBox="0 0 24 24"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4M7 10l5 5 5-5M12 15V3"/></svg>`;
const EXT_ICO = `<svg class="ico" viewBox="0 0 24 24"><path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6M15 3h6v6M10 14 21 3"/></svg>`;
const MUSIC_ICO = `<svg class="ico" viewBox="0 0 24 24"><path d="M9 18V5l12-2v13"/><circle cx="6" cy="18" r="3"/><circle cx="18" cy="16" r="3"/></svg>`;
const GAL_ICO = `<svg class="ico" viewBox="0 0 24 24"><path d="M3 3h18v18H3z"/><circle cx="8.5" cy="8.5" r="1.5"/><path d="m21 15-5-5L5 21"/></svg>`;
const CHAT_ICO = `<svg class="ico" viewBox="0 0 24 24"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/></svg>`;
const USERS_ICO = `<svg class="ico" viewBox="0 0 24 24"><path d="M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M23 21v-2a4 4 0 0 0-3-3.87M16 3.13a4 4 0 0 1 0 7.75"/></svg>`;

function renderFiles(files) {
  if (!files || DLMODE === "off") return "";
  const total = files.total || 0;
  if (!total) return "";
  const masked = !!files.masked;
  const direct = (DLMODE === "both" || DLMODE === "direct") && !masked;
  const viaFb = (DLMODE === "both" || DLMODE === "proxy") && !masked;

  // Una fila por archivo, con su categoría como columna (se puede filtrar y ordenar por ella).
  const filas = [];
  const zipUrls = [];
  for (const [key, label, ico] of FILE_CATS) {
    const isEmbed = key === "embed";
    for (const it of (files[key] || [])) {
      let actions = "";
      if (masked) actions = `<span class="fmask">${T("files.masked.tag")}</span>`;
      else {
        const safeUrl = escapeHtml(it.url);
        actions = `<a class="fbtn ghost" href="${safeUrl}" target="_blank" rel="noopener" title="Abrir en pestaña">${EXT_ICO}</a>`;
        if (isEmbed && VIDEO_DL && it.dl_video) {
          const u = encodeURIComponent(it.url);
          const hd = FFMPEG_OK ? "" : " title=\"Sin ffmpeg en el server: el video baja en ~360p\"";
          actions += `<select class="qsel"${hd}><option value="best">Mejor</option><option value="1080">1080p</option><option value="720">720p</option><option value="480">480p</option><option value="360">360p</option></select>`;
          actions += `<button class="fbtn alt" onclick="dlMedia('${u}', this, false)" title="Descargar el video (mp4)">${DL_ICO}<span>Video</span></button>`;
          const mp3t = FFMPEG_OK ? "Bajar solo el audio (mp3)" : "Sin ffmpeg: baja el audio en formato nativo (m4a)";
          actions += `<button class="fbtn" onclick="dlMedia('${u}', this, true)" title="${mp3t}">${MUSIC_ICO}<span>MP3</span></button>`;
        }
        if (isEmbed && GALLERY_DL && it.dl_gallery)
          actions += `<button class="fbtn alt" onclick="dlGallery('${encodeURIComponent(it.url)}', this)" title="Descargar las imágenes (ZIP)">${GAL_ICO}<span>Descargar galería</span></button>`;
        if (!isEmbed && direct) actions += `<a class="fbtn" href="${safeUrl}" download="${escapeHtml(it.name || '')}" title="Descarga directa">${DL_ICO}<span>${T("files.btn.direct")}</span></a>`;
        if (!isEmbed && viaFb) {
          actions += `<button class="fbtn alt" onclick="dlVia('${encodeURIComponent(it.url)}')" title="Bajar a través de Fisherboy">${DL_ICO}<span>${T("files.btn.fisherboy")}</span></button>`;
          zipUrls.push(it.url);
        }
      }
      filas.push({ nombre: it.name || it.url || "", tipo: T(label), ext: it.ext || "", origen: it.via || "", _ico: ico, _acciones: actions });
    }
  }
  const body = huecoTabla({
    id: "archivos",
    columnas: [
      { clave: "nombre", titulo: "tabla.col.nombre", orden: "texto" },
      { clave: "tipo", titulo: "tabla.col.tipo", orden: "texto" },
      { clave: "ext", titulo: "tabla.col.ext", orden: "texto" },
      { clave: "origen", titulo: "tabla.col.origen", orden: "texto" },
      { clave: "acciones", titulo: "tabla.col.acciones", orden: false, filtro: false },
    ],
    filas,
    celda: (f, col) => col === "acciones" ? `<span class="facts">${f._acciones}</span>`
      : col === "tipo" ? `<span class="ftipo">${f._ico}${escapeHtml(f.tipo)}</span>`
      : col === "ext" && f.ext ? `<span class="fx">${escapeHtml(f.ext)}</span>`
      : escapeHtml(f[col]),
  });

  let head = `<div class="flabel">${T("files.label")}${masked ? ' · <span class="fmask">' + T("files.masked") + '</span>' : ""}</div>`;
  let zipBtn = "";
  if (viaFb && zipUrls.length > 1) {
    window.__zipUrls = zipUrls;
    zipBtn = `<button class="fbtn alt zipall" onclick="dlZipAll()">${DL_ICO}<span>${T("msg.zipAll",{n:zipUrls.length})}</span></button>`;
  }
  return `<div class="files-panel">${head}${zipBtn}${body}</div>`;
}

function dlVia(encodedUrl) {
  const a = document.createElement("a");
  a.href = "/api/download?url=" + encodedUrl;
  document.body.appendChild(a); a.click(); a.remove();
}

/* Modal de error reutilizable (reemplaza alert para los errores del server). */
const SAD_SVG = `<svg viewBox="0 0 48 48" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><circle cx="24" cy="24" r="20"/><path d="M16 32 Q24 25 32 32"/><line x1="16.5" y1="20" x2="20.5" y2="20"/><line x1="27.5" y1="20" x2="31.5" y2="20"/></svg>`;
function showError(msg, title) {
  let m = document.getElementById("err-modal");
  if (!m) {
    m = document.createElement("div");
    m.id = "err-modal"; m.className = "err-back hidden";
    m.innerHTML = `<div class="err-card" role="alertdialog" aria-modal="true">
      <div class="err-face">${SAD_SVG}</div>
      <h3 class="err-title" id="err-title"></h3>
      <p class="err-msg" id="err-msg"></p>
      <button type="button" class="btn-pill err-ok" id="err-ok">Aceptar</button></div>`;
    document.body.appendChild(m);
    const close = () => m.classList.add("hidden");
    m.querySelector("#err-ok").addEventListener("click", close);
    m.addEventListener("click", (e) => { if (e.target === m) close(); });
    document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !m.classList.contains("hidden")) close(); });
  }
  m.querySelector("#err-title").textContent = title || "Tu servidor muestra este error:";
  m.querySelector("#err-msg").textContent = msg || "";
  m.classList.remove("hidden");
  m.querySelector("#err-ok").focus();
}

function sesionActual() {
  const el = document.getElementById("session");
  return el ? (el.value || "").trim() : "";
}

async function dlMedia(encodedUrl, btn, audio) {
  const prev = btn ? btn.innerHTML : "";
  const ico = audio ? MUSIC_ICO : DL_ICO;
  const setBtn = (txt) => { if (btn) btn.innerHTML = `${ico}<span>${txt}</span>`; };
  // Barra de progreso inyectada debajo del botón (en el modal y en los resultados inline).
  const ensureBar = () => {
    if (!btn || !btn.parentElement) return null;
    let b = btn.parentElement.querySelector(".dlprog");
    if (!b) { b = document.createElement("div"); b.className = "dlprog"; b.innerHTML = "<i></i>"; btn.parentElement.appendChild(b); }
    return b;
  };
  const setBar = (pct) => { const b = ensureBar(); if (b) b.firstChild.style.width = (pct || 0) + "%"; };
  const killBar = () => { if (btn && btn.parentElement) { const b = btn.parentElement.querySelector(".dlprog"); if (b) b.remove(); } };
  if (btn) btn.disabled = true;
  setBtn(audio ? T("msg.dlAudio") : T("msg.dlVideo"));
  try {
    let q = "best";
    const sel = btn && btn.parentElement && btn.parentElement.querySelector(".qsel");
    if (sel) q = sel.value || "best";
    // Cookies y proxy del panel Avanzado (este job) — el server los prioriza sobre su env.
    const cookies = ((document.getElementById("cookies") || {}).value || "").trim();
    let proxy = ""; try { proxy = proxyCanonical() || ""; } catch (e) {}
    const r = await fetch("/api/download/video", {
      method: "POST", headers: { "Content-Type": "application/json" },
      // `session`: si te logueaste con el navegador en pantalla, esas cookies sirven tambien
      // para bajar video. Las pegadas a mano ganan; la sesion es el fallback comodo.
      body: JSON.stringify({ url: decodeURIComponent(encodedUrl), quality: q, audio: !!audio,
                             cookies, proxy, session: sesionActual() }),
    });
    if (!r.ok) { let d = {}; try { d = await r.json(); } catch (e) {} throw new Error(d.detail || "no se pudo bajar"); }
    const { token } = await r.json();
    // Seguir el avance hasta done/error. El server baja a disco; al terminar, descarga nativa.
    for (;;) {
      await new Promise((res) => setTimeout(res, 500));
      let p;
      try { p = await (await fetch(`/api/download/video/progress/${token}`)).json(); }
      catch (e) { continue; }
      if (p.status === "downloading") { setBtn(`${p.percent || 0}%`); setBar(p.percent); }
      else if (p.status === "procesando") { setBtn("procesando…"); setBar(99); }
      else if (p.status === "error") {
        if (p.needs_cookies) { showError(p.had_cookies ? T("err.cookiesStale") : T("err.cookiesNeeded"), "Cookies de YouTube"); return; }
        throw new Error(p.error || "no se pudo bajar");
      } else if (p.status === "done") {
        setBtn("100%"); setBar(100);
        const a = document.createElement("a");           // descarga nativa (lleva la cookie de sesión)
        a.href = `/api/download/video/file/${token}`;
        document.body.appendChild(a); a.click(); a.remove();
        return;
      }
    }
  } catch (e) {
    showError(e.message);
  } finally {
    killBar();
    if (btn) { btn.disabled = false; btn.innerHTML = prev; }
  }
}

function _toCsv(items) {
  if (!items.length) return "";
  const cols = Object.keys(items[0]);
  const esc = v => { const s = String(v == null ? "" : v); return /[",\n]/.test(s) ? '"' + s.replace(/"/g, '""') + '"' : s; };
  return cols.join(",") + "\n" + items.map(r => cols.map(c => esc(r[c])).join(",")).join("\n");
}
function _downloadBlob(content, type, name) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([content], { type })); a.download = name;
  document.body.appendChild(a); a.click();
  setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
}
async function dlInstagram(encodedUrl, btn, kind) {
  const prev = btn ? btn.innerHTML : "";
  const ico = kind === "comments" ? CHAT_ICO : USERS_ICO;
  if (btn) { btn.disabled = true; btn.innerHTML = `${ico}<span>Trayendo…</span>`; }
  try {
    const ep = kind === "comments" ? "/api/instagram/comments?url=" + encodedUrl
      : "/api/instagram/follows?which=" + kind + "&url=" + encodedUrl;
    const r = await fetch(ep);
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(d.detail || "no se pudo traer");
    const items = d.items || [];
    if (!items.length) { alert(T("msg.noData")); return; }
    const base = "instagram-" + kind + "-" + items.length;
    _downloadBlob(_toCsv(items), "text/csv", base + ".csv");
    _downloadBlob(JSON.stringify(items, null, 2), "application/json", base + ".json");
  } catch (e) {
    alert(T("err.instagram") + e.message);
  } finally {
    if (btn) { btn.disabled = false; btn.innerHTML = prev; }
  }
}

// Modal de aviso genérico (confirmar antes de algo frágil/riesgoso).
const warnModalEl = document.getElementById("warnmodal");
let _warnOk = null;
// `okTexto`: cómo se llama el botón que confirma (por defecto «Continuar igual»).
function warnModal(title, body, onOk, okTexto) {
  document.getElementById("warn-title").textContent = title;
  document.getElementById("warn-body").textContent = body;
  document.getElementById("warn-ok").textContent = okTexto || T("warn.continue");
  _warnOk = onOk; warnModalEl.classList.remove("hidden");
}
function closeWarn() { warnModalEl.classList.add("hidden"); _warnOk = null; }
document.getElementById("warn-cancel").addEventListener("click", closeWarn);
document.getElementById("warn-ok").addEventListener("click", () => { const f = _warnOk; closeWarn(); if (f) f(); });
warnModalEl.addEventListener("click", (e) => { if (e.target === warnModalEl) closeWarn(); });
window.addEventListener("keydown", (e) => { if (e.key === "Escape" && !warnModalEl.classList.contains("hidden")) closeWarn(); });

// Seguidores/seguidos de IG: confirma primero (riesgo de cuenta).
function igFollows(u, btn, which) {
  warnModal(T("warn.followTitle", { which: which === "followees" ? T("modal.followees") : T("modal.followers") }),
    T("warn.followBody"), () => dlInstagram(u, btn, which));
}

// Comentarios: si la plataforma es experimental, avisa antes.
function dlComments(u, btn, experimental) {
  const run = () => _fetchComments(u, btn);
  if (experimental) warnModal(T("warn.commentsTitle"), T("warn.commentsBody"), run);
  else run();
}
async function _fetchComments(encodedUrl, btn) {
  const prev = btn ? btn.innerHTML : "";
  if (btn) { btn.disabled = true; btn.innerHTML = `${CHAT_ICO}<span>${T("msg.fetching")}</span>`; }
  try {
    const cookies = ((document.getElementById("cookies") || {}).value || "").trim();
    let proxy = ""; try { proxy = proxyCanonical() || ""; } catch (e) {}
    const r = await fetch("/api/comments", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url: decodeURIComponent(encodedUrl), cookies, proxy }),
    });
    const d = await r.json().catch(() => ({}));
    if (r.status === 422 && d.needs_cookies) {
      alert(d.had_cookies ? T("err.cookiesStale") : T("err.cookiesNeeded"));
      return;
    }
    if (!r.ok) throw new Error(d.detail || "no se pudo traer");
    const items = d.items || [];
    if (!items.length) { alert(T("msg.noComments")); return; }
    const base = "comentarios-" + (d.platform || "x") + "-" + items.length;
    _downloadBlob(_toCsv(items), "text/csv", base + ".csv");
    _downloadBlob(JSON.stringify(items, null, 2), "application/json", base + ".json");
  } catch (e) { alert(T("err.comments") + e.message); }
  finally { if (btn) { btn.disabled = false; btn.innerHTML = prev; } }
}

async function dlGallery(encodedUrl, btn) {
  const prev = btn ? btn.innerHTML : "";
  if (btn) { btn.disabled = true; btn.innerHTML = `${GAL_ICO}<span>${T("msg.dlGallery")}</span>`; }
  try {
    const r = await fetch("/api/download/gallery?url=" + encodedUrl);
    if (!r.ok) { let d = {}; try { d = await r.json(); } catch (e) {} throw new Error(d.detail || "no se pudo bajar"); }
    const blob = await r.blob();
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob); a.download = "fisherboy-galeria.zip";
    document.body.appendChild(a); a.click();
    setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
  } catch (e) {
    alert(T("err.gallery") + e.message);
  } finally {
    if (btn) { btn.disabled = false; btn.innerHTML = prev; }
  }
}

async function dlZipAll() {
  const urls = window.__zipUrls || [];
  if (!urls.length) return;
  const btn = document.querySelector(".zipall");
  const prev = btn ? btn.innerHTML : "";
  if (btn) { btn.disabled = true; btn.innerHTML = `${DL_ICO}<span>${T("msg.zipping")}</span>`; }
  try {
    const r = await fetch("/api/download/zip", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ urls }),
    });
    if (!r.ok) { let d = {}; try { d = await r.json(); } catch (e) {} throw new Error(d.detail || "no se pudo armar el ZIP"); }
    const blob = await r.blob();
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob); a.download = "fisherboy-archivos.zip";
    document.body.appendChild(a); a.click();
    setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
  } catch (e) {
    alert(T("err.zip") + e.message);
  } finally {
    if (btn) { btn.disabled = false; btn.innerHTML = prev; }
  }
}

// Muestra un resultado que ya se tiene (del historial, de un lote) con el visor de siempre.
function abrirResultado(sobre) {
  // Si había un trabajo en curso se deja de seguir (termina igual y queda en el historial).
  if (polling) { clearInterval(polling); polling = null; }
  siguiendo = null;
  trabajando(false);
  irA(VISTA_INICIAL);
  render(sobre);
  wrap.scrollIntoView({ block: "start" });
}

async function poll(jobId) {
  // Ya terminó, pero la nota espera en la extensión: se mira cada tanto por si vuelve.
  const esperando = !!currentSobre && currentSobre.job_id === jobId && esperaEnTuChrome(currentSobre);
  try {
    const r = await fetch(`/api/jobs/${jobId}`);
    if (!r.ok) throw new Error("no se pudo consultar el job");
    const sobre = await r.json();
    if (siguiendo !== jobId) return;        // se abrió otro resultado mientras contestaba
    if (esperando && esperaEnTuChrome(sobre)) return;      // todavía nada
    render(sobre);
    if (sobre.status === "ok" || sobre.status === "error") {
      clearInterval(polling); polling = null;
      trabajando(false);
      if (esperaEnTuChrome(sobre)) polling = setInterval(() => poll(jobId), 3000);
    }
  } catch (e) {
    if (siguiendo !== jobId || esperando) return;
    clearInterval(polling); polling = null;
    trabajando(false);
    wrap.classList.remove("hidden");
    bodyEl.innerHTML = `<div class="err-box">${escapeHtml(e.message)}</div>`;
  }
}
