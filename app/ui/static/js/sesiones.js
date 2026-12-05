/* Sesiones: los logins guardados de este dueño (/api/sesiones). Se ven con su sitio y sus
   fechas, se borran, y «Nueva» abre el login en pantalla. Nunca se piden sus cookies. */

(function initSesiones() {
  const caja = document.getElementById("ses-tabla");
  if (!caja) return;
  const el = (id) => document.getElementById(id);
  const memoria = el("ses-memoria"), aviso = el("ses-aviso"), cuerpo = el("ses-cuerpo");
  const resumen = el("ses-resumen"), nueva = el("ses-n-form"), errNueva = el("ses-n-error");
  const campoNombre = el("ses-n-nombre"), campoUrl = el("ses-n-url");
  const BORRAR = `<svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M3 6h18M8 6V4h8v2M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6M10 11v6M14 11v6"/></svg>`;
  // La tabla guarda esta misma lista: se cambia su contenido, nunca se reemplaza.
  const filas = [];
  let hayTabla = false;

  function decir(caja_, texto) {
    caja_.textContent = texto || "";
    caja_.classList.toggle("hidden", !texto);
  }
  const avisar = (texto) => decir(aviso, texto);
  function traducir() {
    filas.forEach((f) => {
      f.guardadaTxt = f.actualizada ? tablaFecha(f.actualizada) : "—";
      f.venceTxt = f.vence ? tablaFecha(f.vence) : "—";
    });
    resumen.textContent = T("ses.resumen", { n: filas.length });
  }
  function celda(f, col) {
    if (col === "acciones") {
      const nombre = tablaEsc(T("ses.borrar"));
      return `<span class="facts"><button type="button" class="fbtn ghost peligro" data-ses="borrar" data-nombre="${tablaEsc(f.nombre)}" title="${nombre}" aria-label="${nombre}">${BORRAR}</button></span>`;
    }
    return tablaEsc(f[col]);
  }

  let vuelta = 0;                 // sube al cerrar sesión: lo que llegue después no se pinta
  async function cargar() {
    const mia = vuelta;
    let d;
    try {
      const r = await fetch("/api/sesiones");
      if (!r.ok) throw new Error(String(r.status));
      d = await r.json();
    } catch (e) {
      if (mia !== vuelta) return;
      cuerpo.classList.add("hidden");
      decir(memoria, "");
      avisar(T("ses.error"));
      return;
    }
    if (mia !== vuelta) return;
    cuerpo.classList.remove("hidden");
    memoria.classList.toggle("hidden", d.persistentes !== false);
    filas.splice(0, filas.length, ...(d.sesiones || []).map((s) => ({ ...s })));
    traducir();
    if (hayTabla) { repintarTabla(caja); return; }
    montarTabla(caja, {
      id: "sesiones",
      columnas: [
        { clave: "nombre", titulo: "tabla.col.nombre", orden: "texto", clase: "mono" },
        { clave: "sitio", titulo: "tabla.col.sitio", orden: "texto", clase: "mono" },
        { clave: "guardadaTxt", titulo: "tabla.col.guardada", orden: "texto", filtro: false },
        { clave: "venceTxt", titulo: "tabla.col.vence", orden: "texto", filtro: false },
        { clave: "acciones", titulo: "tabla.col.acciones", orden: false, filtro: false },
      ],
      filas, celda,
    });
    hayTabla = true;
  }

  caja.addEventListener("click", (e) => {
    const b = e.target.closest("button[data-ses='borrar']");
    if (!b) return;
    const nombre = b.dataset.nombre;
    warnModal(T("ses.borrar.tit"), T("ses.borrar.cuerpo", { nombre }), async () => {
      avisar("");
      try {
        const r = await fetch("/api/sesiones/" + encodeURIComponent(nombre), { method: "DELETE" });
        if (!r.ok && r.status !== 404) throw new Error(String(r.status));   // 404: ya no estaba
      } catch (err) { avisar(T("ses.noBorro")); return; }
      await cargar();
    }, T("ses.borrar"));
  });

  // Una nueva: el nombre y dónde entrar, y se abre el login en pantalla.
  el("ses-nueva").addEventListener("click", () => {
    const abrirla = nueva.classList.contains("hidden");
    nueva.classList.toggle("hidden", !abrirla);
    decir(errNueva, "");
    if (abrirla) campoNombre.focus({ preventScroll: true });
  });
  nueva.addEventListener("submit", (e) => {
    e.preventDefault();
    const nombre = campoNombre.value.trim();
    let url = campoUrl.value.trim();
    if (!nombre) { decir(errNueva, T("ses.faltaNombre")); campoNombre.focus(); return; }
    if (!url) { decir(errNueva, T("ses.faltaUrl")); campoUrl.focus(); return; }
    if (!/^https?:\/\//i.test(url)) url = "https://" + url;
    decir(errNueva, "");
    avisar("");
    window.abrirLoginPantalla(url, nombre, async (guardada) => {
      nueva.classList.add("hidden");
      campoNombre.value = ""; campoUrl.value = "";
      await cargar();
      avisar(T("ses.guardada", { nombre: guardada }));
    });
  });

  alEntrar("sesiones", () => { avisar(""); cargar(); });
  window.sesionesOlvidar = () => {
    vuelta++;
    filas.length = 0;
    resumen.textContent = "";
    avisar("");
    nueva.classList.add("hidden");
    if (hayTabla) repintarTabla(caja);
  };
  // Al cambiar de idioma (lo llama `reapplyI18n` antes de repintar las tablas).
  window.sesionesTraducir = () => { if (hayTabla) traducir(); };
})();
