/* Iniciar sesión en el navegador del servidor (pantalla simple y escritorio completo). */

/* ===== Login interactivo (ADR-013) =====
   El navegador vive en el servidor; acá solo se ven fotos y se le mandan los clicks/teclas.
   Las coordenadas se escalan del <img> (que se achica con la pantalla) al tamaño real. */
(() => {
  const modal = document.getElementById("rbmodal");
  if (!modal) return;
  const img = document.getElementById("rb-frame"), espera = document.getElementById("rb-wait");
  const urlEl = document.getElementById("rb-url"), estadoEl = document.getElementById("rb-status");
  const tipeo = document.getElementById("rb-typing");
  let token = null, timer = null, W = 1280, H = 800, blobPrev = null, seq = 0;
  let alGuardar = null;           // quién abrió la ventana y quiere saber cuándo se guardó

  const decir = (t, malo) => { estadoEl.textContent = t || ""; estadoEl.style.color = malo ? "var(--err)" : ""; };

  async function evento(cmd) {
    if (!token) return;
    try {
      await fetch(`/api/browser-login/${token}/event`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify(cmd),
      });
      tick();                        // pedir frame enseguida: se siente más vivo
    } catch (e) { /* un evento perdido no rompe nada */ }
  }

  async function tick() {
    if (!token) return;
    try {
      const r = await fetch(`/api/browser-login/${token}/frame?desde=${seq}`, { cache: "no-store" });
      if (r.status === 202) { decir("arrancando…"); return; }
      if (r.status === 204) return;              // pantalla quieta: no hay nada que redibujar
      seq = parseInt(r.headers.get("X-Login-Seq") || "0", 10) || seq;
      if (!r.ok) { decir("la ventana se cerró", true); parar(); return; }
      const uActual = r.headers.get("X-Login-Url") || "";
      if (document.activeElement !== urlEl) urlEl.value = uActual;   // no pisar lo que tipeás
      const blob = await r.blob();
      if (blobPrev) URL.revokeObjectURL(blobPrev);
      blobPrev = URL.createObjectURL(blob);
      img.src = blobPrev;
      img.hidden = false; espera.hidden = true;
      decir("");
    } catch (e) { /* reintenta en el próximo tick */ }
  }

  function parar() {
    if (timer) { clearInterval(timer); timer = null; }
  }

  function cerrar(avisar) {
    parar();
    alGuardar = null;
    if (token && avisar) {
      fetch(`/api/browser-login/${token}`, { method: "DELETE" }).catch(() => {});
    }
    token = null;
    modal.classList.add("hidden");
    img.hidden = true; img.removeAttribute("src"); espera.hidden = false;
    if (blobPrev) { URL.revokeObjectURL(blobPrev); blobPrev = null; }
  }

  // --- clicks y scroll sobre la imagen: se escalan al tamaño real del navegador remoto
  img.addEventListener("click", (e) => {
    const r = img.getBoundingClientRect();
    evento({ tipo: "click", x: (e.clientX - r.left) * (W / r.width),
             y: (e.clientY - r.top) * (H / r.height) });
    tipeo.focus();                   // el foco vuelve al campo oculto para poder escribir
  });
  img.addEventListener("dblclick", (e) => {
    const r = img.getBoundingClientRect();
    evento({ tipo: "doble", x: (e.clientX - r.left) * (W / r.width),
             y: (e.clientY - r.top) * (H / r.height) });
  });
  document.getElementById("rb-stage").addEventListener("wheel", (e) => {
    e.preventDefault();
    evento({ tipo: "scroll", dy: e.deltaY });
  }, { passive: false });

  // --- teclado: un input invisible captura todo y lo reenvía
  tipeo.addEventListener("keydown", (e) => {
    const especiales = ["Enter", "Tab", "Backspace", "Delete", "Escape",
                        "ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight"];
    if (especiales.includes(e.key)) { e.preventDefault(); evento({ tipo: "tecla", tecla: e.key }); }
  });
  tipeo.addEventListener("input", () => {
    const t = tipeo.value;
    if (t) { tipeo.value = ""; evento({ tipo: "texto", texto: t }); }
  });

  function irA() {
    let u = (urlEl.value || "").trim();
    if (!u) return;
    if (!/^https?:\/\//i.test(u)) u = "https://" + u;   // "youtube.com" también vale
    evento({ tipo: "navegar", url: u });
  }
  document.getElementById("rb-go").addEventListener("click", irA);
  urlEl.addEventListener("keydown", (e) => {
    if (e.key === "Enter") { e.preventDefault(); irA(); }
    e.stopPropagation();          // que no lo capture el teclado del navegador remoto
  });
  document.getElementById("rb-back-btn").addEventListener("click", () => evento({ tipo: "atras" }));
  document.getElementById("rb-reload").addEventListener("click", () => evento({ tipo: "recargar" }));
  document.getElementById("rb-close").addEventListener("click", () => cerrar(true));
  modal.addEventListener("click", (e) => { if (e.target === modal) cerrar(true); });

  document.getElementById("rb-save").addEventListener("click", async () => {
    if (!token) return;
    // Si no le pusiste nombre, se deduce del dominio donde estás: "youtube.com" → "youtube".
    // Abierto desde otra vista (Sesiones), el nombre ya vino de ahí: el campo del formulario
    // de scrapear no se toca, o el próximo trabajo saldría con esa sesión.
    const campo = document.getElementById("session");
    if (!alGuardar && !(campo.value || "").trim()) {
      try {
        const h = new URL(urlEl.value).hostname.replace(/^www\./, "");
        campo.value = h.split(".")[0] || "sesion";
      } catch (e) { campo.value = "sesion"; }
    }
    decir("guardando…");
    try {
      const r = await fetch(`/api/browser-login/${token}/save`, { method: "POST" });
      const d = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(d.detail || "no se pudo guardar");
      const avisar = alGuardar;
      cerrar(false);
      if (avisar) avisar(d.session);
      else showError(`Sesión "${d.session}" guardada. Los próximos jobs con ese nombre entran ` +
                     `ya logueados.`, "Listo");
    } catch (e) { decir(e.message, true); }
  });

  // --- abrir
  // `guardado(nombre)`, si viene, se llama al guardar en lugar del cartel de siempre.
  async function abrir(url, nombre, guardado) {
    alGuardar = guardado || null;
    modal.classList.remove("hidden");
    espera.hidden = false; img.hidden = true;
    decir("");
    try {
      const r = await fetch("/api/browser-login/start", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ url, session: nombre, proxy: proxyCanonical() || "" }),
      });
      const d = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(d.detail || "no se pudo abrir el navegador");
      token = d.token; W = d.ancho || 1280; H = d.alto || 800; seq = 0;
      timer = setInterval(tick, 220);
      tick();
      setTimeout(() => tipeo.focus(), 300);
    } catch (e) {
      cerrar(false);
      showError(e.message, "No se pudo abrir");
    }
  }
  window.abrirLoginPantalla = abrir;
  document.getElementById("btn-login-nav").addEventListener("click", () => {
    // Sin requisitos para abrir: es un navegador. La URL sale del formulario si la pusiste,
    // y si no arranca en una página en blanco y navegás desde la barra de adentro. El nombre
    // de sesión recién hace falta al guardar (y si falta, se deduce del dominio).
    const nombre = (document.getElementById("session").value || "").trim() || "sesion-temporal";
    const url = (form.url.value || "").trim() || "https://www.google.com";
    abrir(url, nombre);
  });

  window.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !modal.classList.contains("hidden")) cerrar(true);
  });
})();

/* ===== Login por VNC (ADR-013, modo completo) =====
   Muestra el ESCRITORIO del server con noVNC. Se ofrece solo si la imagen trae x11vnc; si no,
   queda oculto y está el modo liviano. El VNC nunca sale al exterior: noVNC se conecta a un
   WebSocket de esta misma API, que hace de puente hasta el 127.0.0.1 del contenedor. */
(() => {
  const modal = document.getElementById("vncmodal");
  const btn = document.getElementById("btn-login-vnc");
  if (!modal || !btn) return;
  const marco = document.getElementById("vnc-frame"), espera = document.getElementById("vnc-wait");
  const info = document.getElementById("vnc-info"), estado = document.getElementById("vnc-status");
  let token = null, poll = null;

  const decir = (t, malo) => { estado.textContent = t || ""; estado.style.color = malo ? "var(--err)" : ""; };

  // ¿La imagen soporta el modo pesado? Si no, ni mostramos el botón.
  fetch("/api/browser-login/vnc/available").then(r => r.json()).then(d => {
    if (d && d.ok) btn.classList.remove("hidden");
  }).catch(() => {});

  function cerrar(avisar) {
    if (poll) { clearInterval(poll); poll = null; }
    if (token && avisar) fetch(`/api/browser-login/vnc/${token}`, { method: "DELETE" }).catch(() => {});
    token = null;
    modal.classList.add("hidden");
    marco.hidden = true; marco.removeAttribute("src"); espera.hidden = false;
  }

  btn.addEventListener("click", async () => {
    const nombre = (document.getElementById("session").value || "").trim();
    const url = (form.url.value || "").trim();
    if (!nombre) { showError("Poné primero un nombre en «Sesión de browser» (ej. mi-facebook).", "Falta el nombre"); return; }
    if (!url) { showError("Poné arriba la URL del sitio donde te querés loguear.", "Falta la URL"); return; }
    modal.classList.remove("hidden"); espera.hidden = false; marco.hidden = true; decir("");
    try {
      const r = await fetch("/api/browser-login/vnc/start", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ url, session: nombre, proxy: proxyCanonical() || "" }),
      });
      const d = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(d.detail || "no se pudo abrir el escritorio");
      token = d.token;
      // Esperar a que el navegador esté arriba antes de conectar noVNC.
      poll = setInterval(async () => {
        try {
          const s = await (await fetch(`/api/browser-login/vnc/${token}/status`)).json();
          info.textContent = "estado: " + s.estado;
          if (s.estado === "listo") {
            clearInterval(poll); poll = null;
            // noVNC arma la URL del WS como <host>/<path>; se lo damos ya resuelto.
            marco.src = "/novnc/vnc_lite.html?autoconnect=1&resize=scale&path=" +
              encodeURIComponent(`api/browser-login/vnc/${token}/ws`);
            marco.hidden = false; espera.hidden = true;
            decir("");
          } else if (s.estado === "error") {
            clearInterval(poll); poll = null;
            decir(s.error || "falló", true);
          }
        } catch (e) { /* reintenta */ }
      }, 900);
    } catch (e) { cerrar(false); showError(e.message, "No se pudo abrir"); }
  });

  document.getElementById("vnc-save").addEventListener("click", async () => {
    if (!token) return;
    decir("guardando…");
    try {
      const r = await fetch(`/api/browser-login/vnc/${token}/save`, { method: "POST" });
      const d = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(d.detail || "no se pudo guardar");
      cerrar(false);
      showError(`Sesión "${d.session}" guardada. Los próximos jobs con ese nombre entran ya logueados.`, "Listo");
    } catch (e) { decir(e.message, true); }
  });

  document.getElementById("vnc-close").addEventListener("click", () => cerrar(true));
  window.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !modal.classList.contains("hidden")) cerrar(true);
  });
})();
