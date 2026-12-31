/* Sesión: quién entró, qué puede hacer su rol, entrar y salir. */

/* ---------- sesión / auth ---------- */
const gate = document.getElementById("gate");
const loginForm = document.getElementById("login-form");
const logoutBtn = document.getElementById("logoutBtn");

function setRoleBadge(role) {
  roleBadge.textContent = role === "angel" ? "ángel" : role;
  roleBadge.className = "badge " + role;
}

// Quién entró (sólo lo sabe el hub federado). Va como texto: es un dato de afuera.
function setUserName(nombre) {
  const el = document.getElementById("userName");
  el.textContent = nombre || "";
  el.classList.toggle("hidden", !nombre);
}

function applyCaps(role, caps, authEnabled) {
  CAPS = caps;
  setRoleBadge(role);
  logoutBtn.classList.toggle("hidden", !authEnabled);
  // Gating visual: deshabilitar lo que el rol no puede (Jobs: no ofrecer lo prohibido).
  const cap = caps || {};
  const lock = (id, ok, why) => {
    const el = document.getElementById(id); if (!el) return;
    el.disabled = !ok;
    const field = el.closest(".field") || el.closest("label");
    if (field) field.classList.toggle("locked", !ok);
  };
  document.getElementById("capture_api").disabled = !cap.capture;
  document.getElementById("paginate").disabled = !cap.paginate;
  lock("proxy", cap.proxy);
  // gating del bloque proxy completo (probar / campos / guardar)
  ["proxy-test", "proxy-fields-toggle", "proxy-save", "px-host", "px-port", "px-user", "px-pass"].forEach(id => {
    const e = document.getElementById(id); if (e) e.disabled = !cap.proxy;
  });
  lock("captcha_api_url", cap.solver);
  lock("captcha_api_key", cap.solver);
  document.getElementById("spider").disabled = !cap.crawl;
  document.getElementById("tarantula").disabled = !cap.tarantula;
  // Leer cookies del navegador = secreto local → solo dios (cap.solver es exclusivo de dios… usamos tarantula que también lo es).
  document.getElementById("browser-cookies").classList.toggle("locked", !cap.tarantula);
  // Tier: limitar opciones por encima de max_tier.
  [...document.getElementById("tier").options].forEach(o => {
    if (o.value !== "" && parseInt(o.value, 10) > cap.max_tier) o.disabled = true;
  });
  // Qué vistas ve este rol en este servidor: el menú lateral muestra sólo esas, y la ruta
  // se vuelve a mirar (un enlace a una vista prohibida cae en la inicial).
  permitirVistas({ rol: role, caps: cap, media: VIDEO_DL || GALLERY_DL || COMMENTS_DL || IG_DATA, historial: HISTORIAL, lotes: LOTES,
    programar: PROGRAMAR, programarFalta: PROGRAMAR_FALTA, agente: AGENTE, agenteAbierto: AGENTE_ABIERTO });
  if (window.progNovedades) window.progNovedades();     // el número del menú: cambios sin ver
  if (window.proxiesCargar) window.proxiesCargar();
  if (window.vpnCargar) window.vpnCargar();
  if (window.cookiesCargar) window.cookiesCargar();
}

// Modos de privacidad permitidos por el rol: deshabilita los prohibidos y, si el
// seleccionado (directo por defecto) no está habilitado, cae al mejor permitido.
function applyAllowedModes(modes) {
  if (!Array.isArray(modes) || !modes.length) return;
  const sel = document.getElementById("privacy_mode");
  [...sel.options].forEach(o => { o.disabled = !modes.includes(o.value); });
  if (!modes.includes(sel.value)) {
    sel.value = modes.includes("opaco") ? "opaco" : modes[0];
    sel.dispatchEvent(new Event("change"));
  }
}

const AUTH_MODE = ((document.querySelector('meta[name="fb-auth-mode"]') || {}).content || "local").trim();
function showLogin() {
  gate.classList.remove("hidden");
  loginForm.classList.remove("hidden");
  // En federado, ocultar el campo de clave por rol y mostrar el botón "Entrar con Lockatus".
  const fed = AUTH_MODE === "federado";
  document.getElementById("login-local").classList.toggle("hidden", fed);
  document.getElementById("login-sso").classList.toggle("hidden", !fed);
}
async function checkSession() {
  try {
    const r = await fetch("/api/me");
    if (r.status === 401) { showLogin(); return; }
    const d = await r.json();
    gate.classList.add("hidden");          // hay sesión → revelar la app (sin flash de login)
    if (d.download_mode) DLMODE = d.download_mode;
    VIDEO_DL = !!d.video_download;
    FFMPEG_OK = !!d.ffmpeg;
    GALLERY_DL = !!d.gallery_download;
    IG_DATA = !!d.instagram_data;
    COMMENTS_DL = !!d.comments_download;
    HISTORIAL = !!d.historial;
    LOTES = Number(d.lotes) || 0;
    PROGRAMAR = Number(d.programar) || 0;
    PROGRAMAR_FALTA = d.programar_falta || null;
    AGENTE = !!d.agente;
    AGENTE_ABIERTO = !!d.agente_abierto;
    applyCaps(d.role, d.caps, d.auth_enabled);
    // Sin volumen de datos o sin SECRET_KEY las sesiones guardadas viven sólo en memoria: se
    // le avisa a quien puede guardarlas. Un servidor que no lo informa no dispara el aviso.
    document.getElementById("sesion-aviso").classList.toggle(
      "hidden", !(d.sesiones_persistentes === false && d.caps && d.caps.capture));
    setUserName(d.nombre);
    applyAllowedModes(d.allowed_modes);
    setTimeout(avisarNovedades, 400);   // "Fisherboy se actualizó a la vX.Y.Z" (una vez)
  } catch (e) { showLogin(); }
}

loginForm.addEventListener("submit", async (ev) => {
  ev.preventDefault();
  if (AUTH_MODE === "federado") { location.href = "/auth/login"; return; }
  const errEl = document.getElementById("login-err"); errEl.textContent = "";
  try {
    const r = await fetch("/api/login", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ key: document.getElementById("login-key").value }),
    });
    if (!r.ok) { errEl.textContent = "Clave inválida."; return; }
    document.getElementById("login-key").value = "";
    await checkSession();
  } catch (e) { errEl.textContent = "No se pudo conectar."; }
});

// Ojito mostrar/ocultar la clave de login (canónico .pass-toggle; en federado el
// bloque #login-local está oculto, así que el ojito tampoco se ve).
(function initLoginEye() {
  const eye = document.getElementById("login-key-eye");
  const key = document.getElementById("login-key");
  if (!eye || !key) return;
  const SHOW = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7-10-7-10-7z"/><circle cx="12" cy="12" r="3"/></svg>`;
  const HIDE = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M9.9 4.2A10.9 10.9 0 0 1 12 4c6.5 0 10 7 10 7a16.7 16.7 0 0 1-3.4 4.3M6.6 6.6A16.4 16.4 0 0 0 2 11s3.5 7 10 7a10.6 10.6 0 0 0 4.5-1M3 3l18 18"/></svg>`;
  eye.innerHTML = SHOW;
  eye.addEventListener("click", () => {
    const show = key.type === "password";
    key.type = show ? "text" : "password";
    eye.innerHTML = show ? HIDE : SHOW;
  });
})();

logoutBtn.addEventListener("click", async () => {
  try { await fetch("/api/logout", { method: "POST" }); } catch (e) {}
  permitirVistas(null);      // sin sesión no queda a la vista nada que dependa del rol
  if (window.loteOlvidar) window.loteOlvidar();
  if (window.progOlvidar) window.progOlvidar();
  if (window.agenteOlvidar) window.agenteOlvidar();
  if (window.recetasOlvidar) window.recetasOlvidar();
  if (window.sesionesOlvidar) window.sesionesOlvidar();
  if (window.proxiesOlvidar) window.proxiesOlvidar();
  if (window.vpnOlvidar) window.vpnOlvidar();
  if (window.cookiesOlvidar) window.cookiesOlvidar();
  if (window.copiasOlvidar) window.copiasOlvidar();
  if (window.extensionOlvidar) window.extensionOlvidar();
  setUserName("");
  showLogin();
});
