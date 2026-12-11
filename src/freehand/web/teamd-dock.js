// teamd beside the composer: a Team button that opens the crew panel, and the token budget that
// every team started from here inherits. Sits outside the composer's right edge, never inside it.
(() => {
  "use strict";
  if (window.freehandTeamd) return;
  window.freehandTeamd = true;
  const API = "http://127.0.0.1:7879";
  const PRESETS = [["no cap", 0], ["5M", 5e6], ["10M", 1e7], ["30M", 3e7], ["50M", 5e7], ["100M", 1e8]];
  const label = (v) => (PRESETS.find(p => p[1] === v) || [, 0])[0];

  const root = document.createElement("div");
  root.id = "teamd-dock";
  root.innerHTML = `
    <button id="teamd-open" type="button" title="Open the team panel">
      <span class="dot" aria-hidden="true"></span><span class="t">Team</span><span class="n" hidden></span>
    </button>
    <button id="teamd-budget" type="button" title="Token budget for the whole team" aria-haspopup="true" aria-expanded="false">
      <span class="v">10M</span><span class="c" aria-hidden="true">▾</span>
    </button>
    <div id="teamd-menu" role="menu" hidden></div>`;
  document.body.appendChild(root);
  const open = root.querySelector("#teamd-open");
  const budget = root.querySelector("#teamd-budget");
  const menu = root.querySelector("#teamd-menu");
  const count = root.querySelector(".n");

  let value = Number(localStorage.getItem("teamd.budget") || 1e7);
  const render = () => {
    budget.querySelector(".v").textContent = label(value);
    budget.title = `Token budget for the whole team: ${label(value)}`;
    menu.innerHTML = PRESETS.map(([k, v]) =>
      `<button role="menuitem" type="button" data-v="${v}" class="${v === value ? "on" : ""}">${k}</button>`).join("");
    menu.querySelectorAll("button").forEach(b => b.onclick = (ev) => {
      ev.stopPropagation();
      value = Number(b.dataset.v);
      localStorage.setItem("teamd.budget", String(value));
      render(); toggle(false);
      fetch(`${API}/api/settings`, { method: "POST", headers: { "content-type": "application/json" },
        body: JSON.stringify({ defaultBudget: value || "0" }) }).catch(() => {});
    });
  };
  const toggle = (on) => {
    const next = on === undefined ? menu.hidden : on;
    menu.hidden = !next;
    budget.setAttribute("aria-expanded", String(next));
  };
  budget.onclick = (ev) => { ev.stopPropagation(); toggle(); };
  document.addEventListener("click", () => toggle(false));
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") toggle(false); });

  open.onclick = () => {
    if (window.freehandTeamdPanel) window.freehandTeamdPanel.toggle();
    else window.open(`${API}/`, "teamd", "width=560,height=820");
  };

  // keep the stack just outside the composer's right edge, aligned to its bar
  const place = () => {
    const composer = document.getElementById("composer");
    if (!composer) return;
    const r = composer.getBoundingClientRect();
    const w = 86;
    if (r.right + w + 16 > window.innerWidth || r.width < 200) { root.style.display = "none"; return; }
    root.style.display = "";
    root.style.left = `${Math.round(r.right + 10)}px`;
    root.style.top = `${Math.round(r.bottom - 58)}px`;
  };
  addEventListener("resize", place);
  addEventListener("scroll", place, true);
  setInterval(place, 800);
  place();

  // a quiet live count, so the button says when a team is actually working
  const poll = async () => {
    try {
      const runs = await (await fetch(`${API}/api/runs`)).json();
      const live = (runs || []).filter(r => r.status === "running" || r.status === "queued");
      const n = live.reduce((a, r) => a + (r.workers || 0), 0);
      count.hidden = !live.length;
      count.textContent = String(n);
      open.classList.toggle("live", !!live.length);
    } catch { count.hidden = true; open.classList.remove("live"); }
  };
  poll(); setInterval(poll, 4000);

  render();
  fetch(`${API}/api/settings`).then(r => r.json()).then(s => {
    if (s && s.defaultBudget !== undefined) { value = Number(s.defaultBudget) || 0; render(); }
  }).catch(() => {});
})();
