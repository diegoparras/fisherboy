/* Copias archivadas de una página: la última de Internet Archive se lee acá mismo (es un
   trabajo como cualquiera, sin publicidad ni scripts) y las de archive.today se abren allá. */

(function initCopias() {
  const boton = document.getElementById("copias-btn"), caja = document.getElementById("copias");
  if (!boton || !caja) return;
  const LIBRO = `<svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 6.5C10 5 7 4.5 3 5v14c4-.5 7 0 9 1.5 2-1.5 5-2 9-1.5V5c-4-.5-7 0-9 1.5zM12 6.5v14"/></svg>`;
  let vuelta = 0;                 // sube con cada búsqueda: lo que llegue tarde no se pinta
  let actual = null;              // { url, d } — lo que se está mostrando, para repintar en otro idioma

  const fecha = (iso) => new Date(iso).toLocaleDateString(window.I18N ? I18N.lang : "es", { day: "numeric", month: "long", year: "numeric" });
  window.fechaDeCopia = (c) => (c && c.cuando ? fecha(c.cuando) : "");

  function decir(texto) {
    caja.innerHTML = `<p class="copias-txt">${escapeHtml(texto)}</p>`;
    caja.classList.remove("hidden");
  }
  function pintar() {
    if (!actual) return;
    const { d } = actual, e = d.enlaces;
    const texto = d.ultima ? T("copias.hay", { fecha: fecha(d.ultima.cuando) })
      : T(d.contesto ? "copias.no" : "copias.noContesto");
    // Si no contestó no se sabe: leerla igual se puede intentar.
    const leer = d.ultima || !d.contesto
      ? `<button type="button" class="fbtn alt" data-copia="leer">${LIBRO}<span>${escapeHtml(T("copias.leer"))}</span></button>` : "";
    const enlace = (u, clave) => `<a class="fbtn" href="${escapeHtml(u)}" target="_blank" rel="noopener noreferrer">${EXT_ICO}<span>${escapeHtml(T(clave))}</span></a>`;
    caja.innerHTML = `<p class="copias-txt">${escapeHtml(texto)}</p><div class="copias-acc">${leer}` +
      enlace(d.ultima ? d.ultima.url : e.wayback, "copias.archivo") +
      enlace(e.archive_today, "copias.nueva") + enlace(e.archive_today_vieja, "copias.vieja") +
      `</div><p class="help">${escapeHtml(T("copias.nota"))}</p>`;
    caja.classList.remove("hidden");
  }

  // Busca copias de una dirección y las muestra debajo del campo (también desde un resultado).
  window.buscarCopias = async (url) => {
    if (url) {
      irA(VISTA_INICIAL);
      form.url.value = url;
      form.url.dispatchEvent(new Event("input"));
    }
    url = form.url.value.trim();
    if (url && !/^[a-z][\w+.-]*:/i.test(url)) url = form.url.value = "https://" + url;
    const mia = ++vuelta;
    actual = null;
    if (!url || !form.url.checkValidity()) { decir(T("copias.faltaUrl")); form.url.focus(); return; }
    decir(T("copias.buscando"));
    boton.disabled = true;
    try {
      const r = await fetch("/api/copias?url=" + encodeURIComponent(url));
      const d = await r.json().catch(() => ({}));
      if (mia !== vuelta) return;
      if (!r.ok) throw new Error(typeof d.detail === "string" ? d.detail : "");
      actual = { url, d };
      pintar();
    } catch (e) {
      if (mia === vuelta) decir(e.message || T("copias.error"));
    } finally { if (mia === vuelta) boton.disabled = false; }
  };
  function cerrar() {
    vuelta++;
    actual = null;
    boton.disabled = false;
    caja.classList.add("hidden");
    caja.innerHTML = "";
  }
  boton.addEventListener("click", () => window.buscarCopias());
  caja.addEventListener("click", (e) => {
    if (e.target.closest("[data-copia='leer']") && actual) runScrape({ url: actual.url });
  });
  // Otra dirección: lo que se mostraba era de la anterior.
  form.url.addEventListener("input", () => { if (actual && form.url.value.trim() !== actual.url) cerrar(); });
  alEntrar("una-pagina", () => caja.classList.toggle("hidden", !caja.innerHTML));
  window.copiasOlvidar = cerrar;
  window.copiasTraducir = pintar;
})();
