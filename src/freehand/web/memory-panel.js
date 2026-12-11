// Memory: a small panel beside the conversation title. It shows what `q`
// indexed for this project (code graph, facts, lessons, past sessions) and how
// much output the tools kept out of context. The server reads q; this file only
// draws. No dependency, and nothing animates when the person asked for less.
(() => {
  "use strict";
  if (window.freehandMemory) return;
  const state = { session: "", open: false, data: null, at: 0, asking: false, error: "" };
  let trigger = null, panel = null, body = null;
  state.polling = false; state.pollTimer = null;

  const el = (tag, cls, text) => {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined) node.textContent = text;
    return node;
  };
  const svg = (tag, attrs) => {
    const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (const [k, v] of Object.entries(attrs || {})) node.setAttribute(k, String(v));
    return node;
  };
  const reduced = () => window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const compact = (n) => {
    const v = Number(n) || 0;
    return v >= 1e6 ? `${(v / 1e6).toFixed(1)}M` : v >= 1e4 ? `${(v / 1e3).toFixed(1)}k`
      : v >= 1e3 ? `${(v / 1e3).toFixed(1)}k` : String(Math.round(v));
  };
  const days = (n) => (n === 0 ? "today" : n === 1 ? "1d" : `${n}d`);
  const clip = (s, n) => (s && s.length > n ? s.slice(0, n - 1) + "…" : s || "");

  function position() {
    if (!trigger || !panel) return;
    const r = trigger.getBoundingClientRect();
    panel.style.setProperty("--mp-top", `${Math.round(r.bottom + 8)}px`);
    panel.style.setProperty("--mp-right", `${Math.round(Math.max(8, window.innerWidth - r.right - 2))}px`);
  }

  function build() {
    trigger = document.getElementById("memory");
    if (!trigger) return;
    panel = el("div", "memory-panel");
    panel.id = "memory-panel";
    panel.hidden = true;
    panel.tabIndex = -1;
    panel.setAttribute("role", "dialog");
    panel.setAttribute("aria-label", "Memory for this project");
    body = el("div");
    panel.append(body);
    document.body.append(panel);
    trigger.addEventListener("click", (ev) => { ev.stopPropagation(); toggle(); });
    panel.addEventListener("pointerdown", (ev) => ev.stopPropagation());
    document.addEventListener("pointerdown", (ev) => {
      if (state.open && panel && !panel.contains(ev.target) && !trigger.contains(ev.target)) close();
    });
    document.addEventListener("keydown", (ev) => {
      if (ev.key === "Escape" && state.open) { ev.stopPropagation(); close(); }
    });
    window.addEventListener("resize", position);
    if (state.session) trigger.hidden = false;
  }

  function setSession(id) {
    state.session = id || "";
    if (trigger) trigger.hidden = !state.session;
    if (state.open) load(true);
  }

  function toggle() { state.open ? close() : open(); }

  function open() {
    if (!trigger || !panel) return;
    state.open = true;
    panel.hidden = false;
    position();
    trigger.setAttribute("aria-expanded", "true");
    panel.style.animation = "none";
    void panel.offsetWidth;
    panel.style.animation = "";
    panel.focus({ preventScroll: true });
    load(false);
  }

  function close() {
    if (!panel) return;
    state.open = false;
    panel.hidden = true;
    if (trigger) {
      trigger.setAttribute("aria-expanded", "false");
      trigger.focus({ preventScroll: true });
    }
  }

  function skeleton() {
    body.replaceChildren();
    const head = el("div", "mp-head");
    head.append(el("h2", "mp-title", "Memory"));
    body.append(head);
    const box = el("div", "mp-skel");
    box.append(el("i"), el("i"), el("i"));
    body.append(box);
  }

  async function load(force) {
    if (!state.session) {
      body.replaceChildren();
      const head = el("div", "mp-head");
      head.append(el("h2", "mp-title", "Memory"));
      body.append(head, el("p", "mp-empty", "Open a conversation to see the memory for its project."));
      return;
    }
    if (state.asking) return;
    if (!force && state.data && Date.now() - state.at < 1500) { render(state.data); return; }
    state.asking = true;
    skeleton();
    try {
      const headers = window.freehandAuthHeaders ? window.freehandAuthHeaders() : {};
      const res = await fetch(`/api/memory/${encodeURIComponent(state.session)}`, { headers });
      if (!res.ok) throw new Error(`${res.status}`);
      const data = await res.json();
      state.data = data;
      state.at = Date.now();
      state.error = "";
      render(data);
    } catch (err) {
      state.error = String(err && err.message ? err.message : err);
      body.replaceChildren();
      body.append(el("div", "mp-head"), el("p", "mp-error", "Could not read memory: " + state.error));
    } finally {
      state.asking = false;
    }
  }

  function countTo(node, value, fmt) {
    const target = Number(value) || 0;
    if (reduced() || target <= 0) { node.textContent = fmt ? fmt(target) : String(target); return; }
    const start = performance.now(), dur = 620;
    const step = (now) => {
      const t = Math.min(1, (now - start) / dur), ease = 1 - Math.pow(1 - t, 3);
      node.textContent = fmt ? fmt(target * ease) : String(Math.round(target * ease));
      if (t < 1) requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  }

  function ring(label, value, opts) {
    const known = value !== null && value !== undefined && !Number.isNaN(Number(value));
    const v = known ? Math.max(0, Math.min(100, Math.round(Number(value)))) : 0;
    const box = el("div", "mp-gauge" + (known ? "" : " unknown"));
    const pic = svg("svg", { class: "mp-ring", viewBox: "0 0 42 42", "aria-hidden": "true" });
    pic.append(svg("circle", { class: "mp-track", cx: 21, cy: 21, r: 16 }));
    const fill = svg("circle", { class: "mp-fill" + (v < 50 ? " low" : ""), cx: 21, cy: 21, r: 16,
                                 pathLength: 100, "stroke-dasharray": "0 100" });
    pic.append(fill);
    const num = el("b", "", known ? "0%" : "—");
    box.append(pic, num, el("span", "", label));
    if (known) {
      requestAnimationFrame(() => requestAnimationFrame(() => {
        fill.style.setProperty("--p", String(v));
        fill.setAttribute("stroke-dasharray", `${v} 100`);
      }));
      countTo(num, v, (n) => `${Math.round(n)}%`);
    }
    if (opts && opts.title) box.title = opts.title;
    return box;
  }

  function head(data) {
    const wrap = el("div", "mp-head");
    const text = el("div", "mp-headtext");
    text.append(el("h2", "mp-title", "Memory"));
    const repo = el("div", "mp-repo");
    const name = (data.repo && data.repo.name) || "this project";
    const branch = (data.repo && data.repo.branch) || "";
    repo.append(el("b", "", name));
    if (branch) repo.append(document.createTextNode(` · ${branch}`));
    text.append(repo);
    const closeBtn = el("button", "mp-close", "✕");
    closeBtn.type = "button";
    closeBtn.setAttribute("aria-label", "Close memory");
    closeBtn.addEventListener("click", close);
    wrap.append(text, closeBtn);
    return wrap;
  }

  function gauges(data) {
    const g = data.gauges || {};
    const indexed = Boolean(data.graph && data.graph.files);
    const stored = ((data.memory && data.memory.facts) || []).length
      + ((data.memory && data.memory.lessons) || []).length;
    const box = el("div", "mp-gauges");
    box.append(
      ring("fresh", indexed ? g.freshness : null, { title: "How recently the code graph was rebuilt" }),
      ring("verified", stored ? g.verified : null, { title: "Facts confirmed in the last 30 days" }),
      ring("activity", g.activity, { title: "Turns recorded in the last week" }),
    );
    return box;
  }

  function tiles(data) {
    const g = data.graph || {}, s = data.sessions || {};
    const box = el("div", "mp-tiles");
    const here = s.here || 0;
    const rows = [
      [g.files || 0, "files", compact],
      [g.symbols || 0, "symbols", compact],
      [g.edges || 0, "edges", compact],
      [here || s.turns || 0, here ? "turns here" : "turns", compact],
    ];
    for (const [value, label, fmt] of rows) {
      const tile = el("div", "mp-tile");
      const num = el("b", "", "0");
      tile.append(num, el("span", "", label));
      countTo(num, value, fmt);
      box.append(tile);
    }
    return box;
  }

  function section(title, note, index) {
    const box = el("section", "mp-section");
    box.style.setProperty("--i", String(index));
    const h = el("h3", "", title);
    if (note) h.append(el("em", "", note));
    box.append(h);
    return box;
  }

  function constellation(data) {
    const top = (data.graph && data.graph.top) || [];
    const links = (data.graph && data.graph.links) || [];
    if (!top.length) return null;
    const W = 340, H = 128, cx = 170, cy = 62;
    const pic = svg("svg", { class: "mp-graph", viewBox: `0 0 ${W} ${H}`, role: "img",
                             "aria-label": "Most connected symbols in this project" });
    const pos = new Map();
    top.forEach((n, i) => {
      const a = (-90 + i * 137.508) * Math.PI / 180;
      const rad = i < 3 ? 27 : i < 8 ? 47 : 61;
      pos.set(n.name, { x: cx + Math.cos(a) * rad, y: cy + Math.sin(a) * rad * 0.55 });
    });
    const maxDeg = Math.max(...top.map((n) => n.deg || 1), 1);
    for (const [a, b] of links) {
      const p = pos.get(a), q = pos.get(b);
      if (!p || !q) continue;
      pic.append(svg("line", { x1: p.x.toFixed(1), y1: p.y.toFixed(1), x2: q.x.toFixed(1), y2: q.y.toFixed(1) }));
    }
    top.forEach((n, i) => {
      const p = pos.get(n.name);
      const r = (2.4 + 5 * Math.sqrt((n.deg || 1) / maxDeg)).toFixed(1);
      const dot = svg("circle", { cx: p.x.toFixed(1), cy: p.y.toFixed(1), r });
      dot.style.setProperty("--i", String(i));
      const title = svg("title");
      title.textContent = `${n.name} · ${n.path}:${n.line} · ${n.deg} links`;
      dot.append(title);
      pic.append(dot);
      if (i < 4) {
        const label = svg("text", { x: (p.x + 5).toFixed(1), y: (p.y + 2.4).toFixed(1) });
        label.textContent = clip(n.name, 17);
        pic.append(label);
      }
    });
    return pic;
  }

  function memoryRow(item, lesson) {
    const row = el("div", "mp-row");
    row.append(el("i", "mp-dot" + (lesson ? " lesson" : "")));
    const text = el("div", "mp-text", item.text);
    if (item.evidence) text.append(el("small", "", item.evidence));
    row.append(text, el("span", "mp-when", days(item.days)));
    row.title = item.evidence ? `${item.text}\n${item.evidence}` : item.text;
    return row;
  }

  function factsAndLessons(data) {
    const out = [];
    const facts = (data.memory && data.memory.facts) || [];
    const lessons = (data.memory && data.memory.lessons) || [];
    if (facts.length) {
      const s = section("Facts", `${facts.length}`, 2);
      const rows = el("div", "mp-rows");
      for (const f of facts.slice(0, 5)) rows.append(memoryRow(f, false));
      s.append(rows);
      out.push(s);
    }
    if (lessons.length) {
      const s = section("Lessons", `${lessons.length}`, 3);
      const rows = el("div", "mp-rows");
      for (const l of lessons.slice(0, 4)) rows.append(memoryRow(l, true));
      s.append(rows);
      out.push(s);
    }
    if (!facts.length && !lessons.length) {
      const s = section("Memory", "empty", 2);
      const p = el("div", "mp-empty");
      p.append(document.createTextNode("Nothing recorded yet. Teach it with "));
      p.append(el("code", "", "q remember \"...\" --evidence path:line"));
      s.append(p);
      out.push(s);
    }
    const cand = Number((data.memory && data.memory.candidates) || 0);
    const drift = Number((data.memory && data.memory.drift) || 0);
    if (cand || drift) {
      const s = section("Needs a decision", "", 3);
      if (cand) s.append(el("div", "mp-empty", `${cand} candidate${cand > 1 ? "s" : ""} from sessions · q candidates`));
      if (drift) s.append(el("div", "mp-empty", `${drift} no longer match evidence · q audit`));
      out.push(s);
    }
    return out;
  }

  function sessionSection(data) {
    const sess = data.sessions || {};
    const here = Number(sess.here) || 0;
    const s = section("Sessions", here ? `${here} in this project` : "all projects", 4);
    const heat = (data.sessions && data.sessions.heat) || [];
    const strip = el("div", "mp-heat");
    const byDay = new Map(heat.map((h) => [h.day, h.n]));
    const max = Math.max(1, ...heat.map((h) => h.n));
    const today = new Date();
    for (let i = 13; i >= 0; i--) {
      const d = new Date(today.getTime() - i * 86400000);
      const key = d.toISOString().slice(0, 10);
      const n = byDay.get(key) || 0;
      const bar = el("i", n ? "on" : "");
      bar.title = `${key}: ${n} turn${n === 1 ? "" : "s"}`;
      bar.style.setProperty("--h", `${Math.max(2, Math.round((n / max) * 24))}px`);
      strip.append(bar);
    }
    s.append(strip);
    const recent = (here ? sess.recent_here : sess.recent) || [];
    if (recent.length) {
      const rows = el("div", "mp-rows");
      for (const r of recent.slice(0, 3)) {
        const row = el("button", "mp-row mp-session");
        row.type = "button";
        const text = el("div", "mp-text", clip(r.text, 120));
        text.append(el("small", "", `${(r.ts || "").slice(0, 10)} · ${r.role}`));
        row.append(el("i", "mp-dot"), text, el("span", "mp-when", "open"));
        row.addEventListener("click", () => { location.hash = r.session; close(); });
        rows.append(row);
      }
      s.append(rows);
    }
    return s;
  }

  function savingsSection(data) {
    const s = section("Kept out of context", "this project", 5);
    const v = data.savings || {};
    if (!v.calls) {
      s.append(el("div", "mp-empty", "No compressed commands yet. Use q cond -- <cmd>."));
      return s;
    }
    const top = el("div", "mp-save");
    top.append(el("b", "", `${v.pct || 0}%`));
    top.append(el("span", "", `${v.calls} command${v.calls === 1 ? "" : "s"} · ${compact((v.chars_in || 0) - (v.chars_out || 0))} chars smaller`));
    s.append(top);
    const bar = el("div", "mp-bar");
    const fill = el("i");
    fill.style.setProperty("--w", "0%");
    bar.append(fill);
    s.append(bar);
    requestAnimationFrame(() => requestAnimationFrame(() => fill.style.setProperty("--w", `${v.pct || 0}%`)));
    if (v.top && v.top.length) {
      s.append(el("div", "mp-empty", `Most saved: ${clip(v.top[0].cmd, 60)}`));
    }
    return s;
  }

  function footer(data) {
    const box = el("div", "mp-foot");
    const g = data.graph || {};
    const age = Number(g.age_hours) || 0;
    box.append(el("span", "", g.files ? `graph ${age < 1 ? "fresh" : age.toFixed(0) + "h old"}` : "no graph yet"));
    box.append(el("span", "", "q panel --json"));
    return box;
  }

  let activeView = "overview";

  function tabbar(counts) {
    const bar = el("div", "mp-tabs");
    bar.setAttribute("role", "tablist");
    bar.setAttribute("aria-label", "Memory sections");
    const tabs = [["overview", "Overview", ""], ["memory", "Memory", counts.memory],
                  ["history", "History", counts.history]];
    for (const [name, label, count] of tabs) {
      const tab = el("button", "mp-tab");
      tab.type = "button";
      tab.setAttribute("role", "tab");
      tab.setAttribute("aria-selected", name === activeView ? "true" : "false");
      tab.dataset.view = name;
      tab.append(document.createTextNode(label));
      if (count) tab.append(el("em", "", String(count)));
      tab.addEventListener("click", () => activate(name));
      tab.addEventListener("keydown", (ev) => {
        if (ev.key !== "ArrowLeft" && ev.key !== "ArrowRight") return;
        ev.preventDefault();
        const order = ["overview", "memory", "history"];
        const next = order[(order.indexOf(name) + (ev.key === "ArrowRight" ? 1 : -1) + 3) % 3];
        activate(next);
        bar.querySelector(`[data-view="${next}"]`)?.focus();
      });
      bar.append(tab);
    }
    return bar;
  }

  function viewEl(name, children) {
    const box = el("div", "mp-view");
    box.dataset.view = name;
    box.setAttribute("role", "tabpanel");
    box.hidden = name !== activeView;
    for (const child of children) if (child) box.append(child);
    return box;
  }

  function activate(name) {
    activeView = name;
    for (const tab of body.querySelectorAll(".mp-tab")) {
      tab.setAttribute("aria-selected", tab.dataset.view === name ? "true" : "false");
    }
    for (const view of body.querySelectorAll(".mp-view")) {
      view.hidden = view.dataset.view !== name;
      if (!view.hidden) {
        view.style.animation = "none";
        void view.offsetWidth;
        view.style.animation = "";
      }
    }
  }

  async function startIndex() {
    if (!state.session || state.polling) return;
    state.polling = true;
    try {
      const headers = window.freehandAuthHeaders ? window.freehandAuthHeaders() : {};
      headers["Content-Type"] = "application/json";
      const res = await fetch(`/api/memory/${encodeURIComponent(state.session)}/index`,
                              { method: "POST", headers, body: "{}" });
      const said = await res.json().catch(() => ({}));
      if (!res.ok || said.started === false) {
        state.polling = false;
        if (said.reason) state.error = said.reason;
        await load(true);
        return;
      }
      pollIndex();
    } catch (err) {
      state.polling = false;
      state.error = String(err && err.message ? err.message : err);
    }
  }

  function pollIndex() {
    if (state.polling && state.pollTimer) return;
    const started = Date.now();
    const tick = async () => {
      await load(true);
      const files = (state.data && state.data.graph && state.data.graph.files) || 0;
      if (files > 0 || Date.now() - started > 180000 || !state.open) {
        state.polling = false;
        state.pollTimer = null;
        return;
      }
      state.pollTimer = setTimeout(tick, 1800);
    };
    state.pollTimer = setTimeout(tick, 1200);
  }

  function render(data) {
    if (panel.hidden) return;
    body.replaceChildren();
    body.append(head(data));
    if (data.installed === false) {
      const p = el("div", "mp-empty");
      p.append(document.createTextNode(`${data.reason || "q is not installed"}. `));
      p.append(el("code", "", data.install || "run install.py from freehand-memory"));
      body.append(p, footer(data));
      return;
    }
    if (data.error) {
      body.append(el("p", "mp-error", data.error), footer(data));
      return;
    }
    const facts = (data.memory && data.memory.facts) || [];
    const lessons = (data.memory && data.memory.lessons) || [];
    const counts = {
      memory: facts.length + lessons.length,
      history: (data.sessions && (data.sessions.here || data.sessions.turns)) || 0,
    };
    const overview = [gauges(data), tiles(data)];
    if (!(data.graph && data.graph.files)) {
      const hint = section("No code graph yet", data.indexing ? "working" : "one click", 0);
      const p = el("div", "mp-empty", "Index this folder to answer questions without reading files.");
      const button = el("button", "mp-index", data.indexing ? "Indexing…" : "Index this project");
      button.type = "button";
      button.disabled = Boolean(data.indexing);
      button.addEventListener("click", startIndex);
      hint.append(p, button);
      overview.push(hint);
      if (data.indexing) pollIndex();
    }
    const pic = constellation(data);
    if (pic) {
      const s = section("Constellation", "most connected", 1);
      s.append(pic);
      overview.push(s);
    }
    const memory = factsAndLessons(data);
    const history = [sessionSection(data), savingsSection(data)];
    body.append(tabbar(counts), viewEl("overview", overview), viewEl("memory", memory),
                viewEl("history", history), footer(data));
    const age = Number((data.graph || {}).age_hours) || 0;
    const stale = Number((data.graph || {}).stale_files) || 0;
    if (trigger) trigger.dataset.state = age < 24 && !stale ? "fresh" : "stale";
    activate(activeView);
  }

  window.freehandMemory = { setSession, open, close, toggle, refresh: () => load(true) };
  build();
})();
