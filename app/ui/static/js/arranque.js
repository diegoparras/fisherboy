/* Lo último que corre: decora los campos de clave y echa a andar la sesión. */

/* ===== Ojito mostrar/ocultar en todos los campos de contraseña (login, proxy, captcha) ===== */
const EYE_SVG = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7-10-7-10-7z"/><circle cx="12" cy="12" r="3"/></svg>`;
const EYE_OFF_SVG = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="M9.9 4.24A9.1 9.1 0 0 1 12 4c6.4 0 10 7 10 7a13.2 13.2 0 0 1-1.67 2.68M6.6 6.6A13.4 13.4 0 0 0 2 11s3.6 7 10 7a9.1 9.1 0 0 0 5.4-1.6"/><path d="M14.12 14.12A3 3 0 1 1 9.88 9.88"/><line x1="2" y1="2" x2="22" y2="22"/></svg>`;
function eyeify(root) {
  (root || document).querySelectorAll('input[type="password"]').forEach((inp) => {
    if (inp.dataset.eye || inp.closest(".pass-wrap")) return;   // ya decorado
    inp.dataset.eye = "1";
    const w = document.createElement("span");
    w.className = "pass-wrap";
    if (inp.style.width) { w.style.width = inp.style.width; inp.style.width = "100%"; }
    inp.parentNode.insertBefore(w, inp); w.appendChild(inp);
    const b = document.createElement("button");
    b.type = "button"; b.className = "pass-toggle"; b.tabIndex = -1;
    b.setAttribute("aria-label", "Mostrar u ocultar la contraseña");
    b.innerHTML = EYE_SVG;
    b.addEventListener("click", () => {
      const show = inp.type === "password";
      inp.type = show ? "text" : "password";
      b.innerHTML = show ? EYE_OFF_SVG : EYE_SVG;
      inp.focus();
    });
    w.appendChild(b);
  });
}
eyeify();

// Recién acá, con todas las funciones ya definidas, arranca lo que pide datos al servidor.
ping();
aplicarRuta();        // la vista que pide la ruta, con lo que se puede ver sin saber quién entró
checkSession();
