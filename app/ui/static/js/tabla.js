/* Tabla común: filtro, orden por columna y paginador. Toda tabla o listado de la interfaz
   se monta con `montarTabla`, así las tres cosas se comportan igual en todos lados. */

const TABLA_TAMS = [10, 25, 50];
const TABLA_TAM_DEFECTO = 25;
const TABLA_TAM_MAX = 1000;

/* ---------- funciones puras (sin DOM) ---------- */
function tablaTexto(v) { return v == null ? "" : String(v); }
// Para comparar y buscar: sin mayúsculas ni tildes.
function tablaNormal(v) {
  return tablaTexto(v).toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "");
}

// Las filas que contienen TODAS las palabras del texto, en cualquiera de las columnas.
function tablaFiltrar(filas, texto, columnas) {
  const palabras = tablaNormal(texto).split(/\s+/).filter(Boolean);
  if (!palabras.length) return filas.slice();
  const claves = columnas.filter((c) => c.filtro !== false).map((c) => c.clave);
  return filas.filter((f) => {
    const pajar = claves.map((k) => tablaNormal(f[k])).join("\u0001");
    return palabras.every((p) => pajar.includes(p));
  });
}

// "1.234,56", "$ 1,234.56", "12,5" o 12.5 → número. Lo que no tiene dígitos → null.
function tablaNumero(v) {
  if (typeof v === "number") return Number.isFinite(v) ? v : null;
  let s = tablaTexto(v).replace(/[^\d,.-]/g, "");
  if (!/\d/.test(s)) return null;
  const coma = s.lastIndexOf(","), punto = s.lastIndexOf(".");
  if (coma > -1 && punto > -1) {
    // Con los dos, el último es el decimal y el otro separa miles.
    s = coma > punto ? s.replace(/\./g, "").replace(",", ".") : s.replace(/,/g, "");
  } else if (coma > -1 || punto > -1) {
    // Un solo tipo de separador. Separa miles si se repite ("1.234.567") o si agrupa de a tres
    // detrás de un entero que no es cero ("1.000", "12,500"); si no, es el decimal ("12,5", "0.125").
    const sep = coma > -1 ? "," : ".";
    const miles = s.split(sep).length > 2 || /^-?[1-9]\d{0,2}[.,]\d{3}$/.test(s);
    s = miles ? s.split(sep).join("") : s.replace(",", ".");
  }
  const n = parseFloat(s);
  return Number.isNaN(n) ? null : n;
}

// Ordena por una columna. `sentido`: 1 ascendente, -1 descendente. Es estable, y lo vacío
// queda siempre al final, en cualquier sentido.
function tablaOrdenar(filas, columna, sentido) {
  if (!columna || !columna.orden) return filas.slice();
  const k = columna.clave, tipo = columna.orden;
  const valor = tipo === "numero" ? (f) => tablaNumero(f[k])
    : tipo === "version" ? (f) => (tablaTexto(f[k]).trim() ? tablaTexto(f[k]).split(".").map((n) => parseInt(n, 10) || 0) : null)
    : (f) => (tablaNormal(f[k]).trim() || null);
  const con = filas.map((f, i) => ({ f, i, v: valor(f) }));
  con.sort((a, b) => {
    if (a.v == null || b.v == null) return ((a.v == null) - (b.v == null)) || (a.i - b.i);
    let d = 0;
    if (tipo === "numero") d = a.v - b.v;
    else if (tipo === "version") {
      for (let j = 0; j < Math.max(a.v.length, b.v.length) && !d; j++) d = (a.v[j] || 0) - (b.v[j] || 0);
    } else d = a.v.localeCompare(b.v, undefined, { numeric: true });
    return (d * sentido) || (a.i - b.i);
  });
  return con.map((x) => x.f);
}

// Tamaño personalizado: un entero, acotado a 1..1000. Lo que no es un número entero → null.
function tablaTamValido(v) {
  const s = tablaTexto(v).trim();
  if (!/^-?\d+$/.test(s)) return null;
  return Math.min(TABLA_TAM_MAX, Math.max(1, parseInt(s, 10)));
}

// Qué tramo se ve: { pagina, paginas, desde, hasta } (desde/hasta cuentan desde 1).
function tablaPagina(total, tam, pagina) {
  if (!total) return { pagina: 1, paginas: 1, desde: 0, hasta: 0 };
  if (tam === "todas") return { pagina: 1, paginas: 1, desde: 1, hasta: total };
  const paginas = Math.ceil(total / tam);
  const p = Math.min(Math.max(1, pagina || 1), paginas);
  return { pagina: p, paginas, desde: (p - 1) * tam + 1, hasta: Math.min(total, p * tam) };
}

// Los botones de página: siempre la primera, la última y las vecinas; el resto, un hueco.
function tablaBotones(pagina, paginas) {
  const ver = new Set([1, paginas, pagina - 1, pagina, pagina + 1]);
  const out = [];
  for (let p = 1; p <= paginas; p++) {
    if (ver.has(p)) out.push(p);
    else if (out[out.length - 1] !== "…") out.push("…");
  }
  return out;
}

/* ---------- lo que se recuerda por tabla ---------- */
function tablaLeerPref(id) {
  try {
    const p = JSON.parse(localStorage.getItem("fb-tabla-" + id) || "null");
    if (p && p.tam === "todas") return { tam: "todas", personal: false };
    const n = p ? tablaTamValido(p.tam) : null;
    if (n) return { tam: n, personal: !!p.personal || !TABLA_TAMS.includes(n) };
  } catch (e) {}
  return { tam: TABLA_TAM_DEFECTO, personal: false };
}
function tablaGuardarPref(id, pref) {
  try { localStorage.setItem("fb-tabla-" + id, JSON.stringify({ tam: pref.tam, personal: pref.personal })); } catch (e) {}
}

/* ---------- el componente ---------- */
const tablasVivas = new Map();      // contenedor → función que la vuelve a pintar
const TABLA_FLECHA = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m6 15 6-6 6 6"/></svg>`;
const TABLA_ANT = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m15 18-6-6 6-6"/></svg>`;
const TABLA_SIG = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m9 18 6-6-6-6"/></svg>`;
function tablaEsc(s) {
  return tablaTexto(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
}

// Fecha y hora locales, en un formato que además ordena y se filtra bien como texto.
function tablaFecha(segundos) {
  const d = new Date((segundos || 0) * 1000), dos = (n) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${dos(d.getMonth() + 1)}-${dos(d.getDate())} ${dos(d.getHours())}:${dos(d.getMinutes())}`;
}
function tablaTamano(bytes) {
  const n = Number(bytes) || 0;
  if (n < 1024) return n + " B";
  const [valor, unidad] = n < 1024 * 1024 ? [n / 1024, "KB"] : [n / (1024 * 1024), "MB"];
  return valor.toLocaleString(window.I18N ? I18N.lang : "es", { maximumFractionDigits: 1 }) + " " + unidad;
}

// opts: { id, columnas: [{clave, titulo, orden?, filtro?, clase?}], filas: [objeto], celda?(fila, clave) }
//   id       nombra la preferencia guardada (filas por página).
//   titulo   clave de i18n del encabezado.
//   orden    "texto" | "numero" | "version" | false (columna que no se ordena).
//   celda    devuelve el HTML de una celda; por defecto, el valor como texto.
function montarTabla(contenedor, opts) {
  if (!contenedor) return;
  const cols = opts.columnas;
  const est = { filtro: "", col: -1, sentido: 1, pagina: 1, ...tablaLeerPref(opts.id) };
  const celda = opts.celda || ((fila, clave) => tablaEsc(fila[clave]));

  contenedor.classList.add("tabla");
  contenedor.innerHTML = `
    <div class="tabla-barra"><input type="search" class="tabla-filtro" autocomplete="off" spellcheck="false" /></div>
    <div class="tabla-scroll"><table class="tabla-t"><thead><tr></tr></thead><tbody></tbody></table></div>
    <div class="paginador">
      <label class="pag-tam"><span class="pag-tam-lbl"></span><select class="pag-sel"></select><input class="pag-num hidden" type="number" min="1" max="${TABLA_TAM_MAX}" step="1" inputmode="numeric" /></label>
      <span class="pag-info" role="status"></span>
      <span class="pag-nav"></span>
    </div>`;
  const q = (s) => contenedor.querySelector(s);
  const filtro = q(".tabla-filtro"), cabeza = q("thead tr"), cuerpo = q("tbody");
  const sel = q(".pag-sel"), num = q(".pag-num"), info = q(".pag-info"), navP = q(".pag-nav");

  function pintar() {
    // textos (se rehacen al cambiar de idioma)
    filtro.placeholder = T("tabla.filtrar");
    filtro.setAttribute("aria-label", T("tabla.filtrar"));
    q(".pag-tam-lbl").textContent = T("tabla.filas");
    sel.innerHTML = TABLA_TAMS.map((n) => `<option value="${n}">${n}</option>`).join("") +
      `<option value="todas">${tablaEsc(T("tabla.todas"))}</option><option value="personal">${tablaEsc(T("tabla.personalizado"))}</option>`;
    sel.setAttribute("aria-label", T("tabla.filas"));
    sel.value = est.personal ? "personal" : String(est.tam);
    num.classList.toggle("hidden", !est.personal);
    num.setAttribute("aria-label", T("tabla.personalizado"));
    if (est.personal && document.activeElement !== num) num.value = est.tam;

    cabeza.innerHTML = cols.map((c, i) => {
      const titulo = tablaEsc(T(c.titulo));
      const clase = c.clase ? ` class="${c.clase}"` : "";
      if (!c.orden) return `<th scope="col"${clase}><span class="tabla-th">${titulo}</span></th>`;
      const aria = est.col === i ? (est.sentido === 1 ? "ascending" : "descending") : "none";
      return `<th scope="col"${clase} aria-sort="${aria}"><button type="button" class="tabla-orden" data-col="${i}">${titulo}${TABLA_FLECHA}</button></th>`;
    }).join("");

    const filtradas = tablaFiltrar(opts.filas, est.filtro, cols);
    const ordenadas = est.col < 0 ? filtradas : tablaOrdenar(filtradas, cols[est.col], est.sentido);
    const pg = tablaPagina(ordenadas.length, est.tam, est.pagina);
    est.pagina = pg.pagina;
    const visibles = ordenadas.slice(Math.max(0, pg.desde - 1), pg.hasta);
    cuerpo.innerHTML = visibles.length
      ? visibles.map((f) => `<tr>${cols.map((c) => `<td${c.clase ? ` class="${c.clase}"` : ""}>${celda(f, c.clave)}</td>`).join("")}</tr>`).join("")
      : `<tr><td class="tabla-vacio" colspan="${cols.length}">${tablaEsc(T("tabla.vacio"))}</td></tr>`;

    const total = opts.filas.length;
    let txt = T("tabla.ninguna", { total });            // el filtro no dejó nada
    if (ordenadas.length) {
      txt = T("tabla.rango", { desde: pg.desde, hasta: pg.hasta, total: ordenadas.length });
      if (ordenadas.length !== total) txt += " · " + T("tabla.filtrados", { total });
    }
    info.textContent = txt;

    const boton = (p, cont, extra) => `<button type="button" class="ghost" data-pag="${p}"${extra || ""}>${cont}</button>`;
    navP.innerHTML =
      boton(pg.pagina - 1, TABLA_ANT, ` aria-label="${tablaEsc(T("tabla.anterior"))}"${pg.pagina <= 1 ? " disabled" : ""}`) +
      tablaBotones(pg.pagina, pg.paginas).map((p) => p === "…" ? `<span class="pag-gap">…</span>`
        : boton(p, p, p === pg.pagina ? ` aria-current="page"` : "")).join("") +
      boton(pg.pagina + 1, TABLA_SIG, ` aria-label="${tablaEsc(T("tabla.siguiente"))}"${pg.pagina >= pg.paginas ? " disabled" : ""}`);
  }

  // Filtrar, ordenar o cambiar el tamaño vuelven a la página 1.
  filtro.addEventListener("input", () => { est.filtro = filtro.value; est.pagina = 1; pintar(); });
  filtro.addEventListener("keydown", (e) => { if (e.key === "Enter") e.preventDefault(); });   // no envía un formulario que la contenga
  cabeza.addEventListener("click", (e) => {
    const b = e.target.closest(".tabla-orden");
    if (!b) return;
    const i = parseInt(b.dataset.col, 10);
    // Mismo encabezado: ascendente → descendente → sin orden (el original).
    if (est.col !== i) { est.col = i; est.sentido = 1; }
    else if (est.sentido === 1) est.sentido = -1;
    else { est.col = -1; est.sentido = 1; }
    est.pagina = 1;
    pintar();
    const foco = cabeza.querySelector(`.tabla-orden[data-col="${i}"]`);
    if (foco) foco.focus();
  });
  sel.addEventListener("change", () => {
    if (sel.value === "personal") {
      est.personal = true;
      if (est.tam === "todas") est.tam = TABLA_TAM_DEFECTO;
    } else {
      est.personal = false;
      est.tam = sel.value === "todas" ? "todas" : parseInt(sel.value, 10);
    }
    est.pagina = 1;
    tablaGuardarPref(opts.id, est);
    pintar();
    if (est.personal) { num.focus(); num.select(); }
  });
  const aplicarNum = () => {
    const n = tablaTamValido(num.value);
    if (n) { est.tam = n; est.pagina = 1; tablaGuardarPref(opts.id, est); }
    num.value = est.tam;                 // lo inválido vuelve al último valor bueno
    pintar();
  };
  num.addEventListener("change", aplicarNum);
  num.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); aplicarNum(); } });
  navP.addEventListener("click", (e) => {
    const b = e.target.closest("button[data-pag]");
    if (!b || b.disabled) return;
    est.pagina = parseInt(b.dataset.pag, 10);
    pintar();
  });

  tablasVivas.set(contenedor, pintar);
  pintar();
}

// Una sola, cuando cambiaron sus filas: el filtro, el orden y la página quedan como estaban.
function repintarTabla(contenedor) {
  const pintar = tablasVivas.get(contenedor);
  if (pintar) pintar();
}

// Al cambiar de idioma: se vuelven a pintar las que siguen en la página.
function repintarTablas() {
  tablasVivas.forEach((pintar, contenedor) => {
    if (document.contains(contenedor)) pintar(); else tablasVivas.delete(contenedor);
  });
}
