// Senses beside the Memory button: opens the side panel at the Senses tab and shows whether perceptions are
// being watched right now. The panel itself is a local service on 127.0.0.1:8765; nothing here talks to a model.
(() => {
  "use strict";
  if (window.freehandSenses) return;
  window.freehandSenses = true;
  const API = "http://127.0.0.1:8765";
  const btn = document.createElement("button");
  btn.id = "senses";
  btn.className = "icon senses-trigger";
  btn.type = "button";
  btn.title = "Senses — watch video and hear audio through the Gemini free tier";
  btn.setAttribute("aria-label", "Senses");
  btn.innerHTML = `<span class="senses-glyph" aria-hidden="true"><svg viewBox="0 0 24 24" fill="none">
      <path d="M2.4 12c2.3-3.9 5.3-5.9 8.5-5.9 3.1 0 6.1 2 8.4 5.9-2.3 3.9-5.3 5.9-8.4 5.9-3.2 0-6.2-2-8.5-5.9Z" stroke="currentColor" stroke-width="1.5"/>
      <circle cx="10.9" cy="12" r="2.4" fill="currentColor"/>
      <path d="M17.6 7.4c1.2 1.3 2 2.8 2.5 4.6M17.6 16.6c1.2-1.3 2-2.8 2.5-4.6" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" opacity=".75"/>
    </svg></span><span class="senses-dot" hidden></span><span class="senses-n" hidden></span>`;
  const anchor = document.getElementById("memory");
  if (anchor && anchor.parentNode) anchor.parentNode.insertBefore(btn, anchor);
  else (document.querySelector(".head-tools") || document.body).appendChild(btn);
  btn.addEventListener("click", () => {
    if (window.freehandPanels && window.freehandPanels.openPanel) window.freehandPanels.openPanel("senses");
    else window.open(API + "/?embed=1", "senses", "width=1280,height=900");
  });
  const dot = btn.querySelector(".senses-dot"), num = btn.querySelector(".senses-n");
  let last = "";
  const tip = (text) => { if (text === last) return; last = text; btn.title = text; };
  async function pulse() {
    try {
      const r = await fetch(API + "/api/pulse", { cache: "no-store" });
      if (!r.ok) throw new Error("down");
      const p = await r.json();
      const active = (p.running || 0) + (p.waiting || 0);
      btn.classList.toggle("live", (p.running || 0) > 0);
      btn.classList.toggle("armed", Boolean(p.has_key));
      btn.classList.remove("down");
      dot.hidden = !active;
      num.hidden = !active;
      if (active) num.textContent = String(active);
      tip(active ? `Senses · ${p.running || 0} running, ${p.waiting || 0} waiting`
        : (p.has_key ? "Senses — quota deck, composer and perceptions" : "Senses — add a Gemini API key in the panel"));
    } catch (e) {
      btn.classList.remove("live", "armed");
      btn.classList.add("down");
      dot.hidden = true; num.hidden = true;
      tip("Senses — local service not running (open the Senses tab in the side panel)");
    }
  }
  pulse();
  setInterval(pulse, 4000);
})();
