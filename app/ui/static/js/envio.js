/* Envío del formulario: arma el trabajo y lo sigue hasta que termina. */

form.addEventListener("submit", (ev) => {
  ev.preventDefault();
  const media = detectMedia(form.url.value.trim());
  if (media && ((media.isVideo && VIDEO_DL) || (media.isGallery && GALLERY_DL))) {
    openMediaModal(media);
    return;
  }
  runScrape();
});

async function runScrape() {
  if (polling) clearInterval(polling);
  btn.disabled = true; document.getElementById("btn-label").textContent = T("form.submitting");
  wrap.classList.remove("hidden");
  pill.innerHTML = statusPill("pendiente");
  jobChip.textContent = "";
  metaEl.innerHTML = "";
  bodyEl.innerHTML = `<div class="placeholder">Encolando job…</div>`;

  const payload = {
    url: form.url.value.trim(),
    privacy_mode: form.privacy_mode.value,
    output_format: form.output_format.value,
  };
  if (form.tier.value !== "") payload.tier_hint = parseInt(form.tier.value, 10);
  const pxUrl = proxyCanonical();
  if (pxUrl) payload.proxy = pxUrl;
  if (form.captcha_api_url.value.trim() && form.captcha_api_key.value.trim()) {
    payload.captcha_api_url = form.captcha_api_url.value.trim();
    payload.captcha_api_key = form.captcha_api_key.value.trim();
  }
  if (form.cookies.value.trim()) payload.cookies = form.cookies.value.trim();
  if (cookiesBrowser) payload.cookies_browser = cookiesBrowser;
  if (form.paginate.checked) {
    payload.paginate = true;
    payload.max_pages = parseInt(form.max_pages.value, 10) || 10;
  }
  // Acciones de browser: se validan ANTES de encolar (un JSON roto no debe llegar al server).
  if (actsEl && actsEl.value.trim()) {
    const r = actsParse(actsEl.value);
    if (!r.ok) {
      btn.disabled = false;
      document.getElementById("btn-label").textContent = T("form.submit");
      showError(r.err, "Revisá las acciones");
      return;
    }
    if (r.list.length) payload.actions = r.list;
  }
  const sessEl = document.getElementById("session");
  if (sessEl && sessEl.value.trim()) payload.session = sessEl.value.trim();
  if (form.capture_api.checked) payload.capture_api = true;
  if (form.social && form.social.checked) {
    payload.social = true;
    payload.max_posts = parseInt(document.getElementById("max_posts").value, 10) || 100;
  }
  if (form.tarantula.checked) {
    payload.tarantula = true;
    payload.crawl_depth = parseInt(form.spider.value, 10) || 1;
    payload.max_pages = parseInt(form.max_pages.value, 10) || 10;
  } else if (form.spider.value !== "0") {
    payload.crawl_depth = parseInt(form.spider.value, 10);
    payload.max_pages = parseInt(form.max_pages.value, 10) || 50;
  }

  try {
    const r = await fetch("/api/jobs", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload),
    });
    const data = await r.json();
    if (!r.ok) throw new Error(data.detail || "el gateway rechazó el job");
    jobChip.textContent = data.job_id.slice(0, 12) + "…";
    bodyEl.innerHTML = `<div class="placeholder">Job en cola. Esperando al worker…</div>`;
    polling = setInterval(() => poll(data.job_id), 1200);
    poll(data.job_id);
  } catch (e) {
    btn.disabled = false; document.getElementById("btn-label").textContent = T("form.submit");
    pill.innerHTML = statusPill("error");
    bodyEl.innerHTML = `<div class="err-box">${escapeHtml(e.message)}</div>`;
  }
}
