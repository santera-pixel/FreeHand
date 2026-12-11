// Command Code's meter: one line above the composer saying what the plan has left and what this conversation is
// doing with it -- the five-hour and weekly windows, its own spend, throughput and cache hit. Everything drawn here
// was read by the server (/api/workbench/commandcode): the plan from Command Code's account endpoints, the numbers
// from this session's own journal. A conversation on another service draws no bar at all.
(() => {
  "use strict";
  if (window.freehandCommandCode) return;
  const REFRESH_MS = 3000, PLAN_MS = 20000, SPEED_WINDOW = 15, SPEED_CAP = 400;
  const zh = () => document.documentElement.lang === "zh-CN";
  const tr = (en, cn) => (zh() && cn ? cn : en);
  // money as money: cents from a cent up, and a third decimal below it, where a conversation's cost lives
  const money = (n) => (n === null || n === undefined ? "—"
    : Math.abs(n) >= 100 ? `$${n.toFixed(0)}` : Math.abs(n) >= 0.005 ? `$${n.toFixed(2)}` : `$${n.toFixed(3)}`);
  const compact = (n) => {
    const v = Number(n) || 0;
    return v >= 1e9 ? `${(v / 1e9).toFixed(2)}B` : v >= 1e6 ? `${(v / 1e6).toFixed(2)}M`
      : v >= 1e3 ? `${(v / 1e3).toFixed(1)}K` : String(Math.round(v));
  };
  const pct = (n) => (n >= 10 ? Math.round(n) : n >= 1 ? n.toFixed(1) : n > 0 ? "<1" : "0");
  const speed = (n) => (n >= 1000 ? `${(n / 1000).toFixed(1)}k` : n >= 100 ? String(Math.round(n)) : n.toFixed(0));
  function windowName(w) {
    const m = Number(w.minutes) || 0;
    return m >= 10080 ? tr(`${Math.round(m / 1440)}d`, `${Math.round(m / 1440)}天`)
      : m >= 1440 ? tr(`${Math.round(m / 1440)}d`, `${Math.round(m / 1440)}天`)
      : m ? `${Math.round(m / 60)}h` : tr("limit", "额度");
  }
  function resetIn(t) {
    if (!t) return "";
    const mins = Math.max(0, Math.round((t * 1000 - Date.now()) / 60000)), d = Math.floor(mins / 1440);
    const h = Math.floor(mins % 1440 / 60), m = mins % 60;
    const left = d ? tr(`${d}d ${h}h`, `${d}天${h}小时`) : h ? tr(`${h}h ${m}m`, `${h}小时${m}分`) : tr(`${m}m`, `${m}分`);
    return tr(`resets in ${left}`, `${left}后重置`);
  }
  // the shortest window is the one a long task runs into first
  const soonest = (windows) => [...(windows || [])].sort((a, b) => (a.minutes || Infinity) - (b.minutes || Infinity))[0];
  const worst = (windows) => (windows || []).reduce((a, w) => Math.max(a, Number(w.used_percent) || 0), 0);

  const root = document.createElement("div");
  root.id = "cc-meter";
  root.className = "cc-meter";
  root.hidden = true;
  // reachable by Tab, so the card it opens on hover can be read with the keyboard too
  root.tabIndex = 0;
  root.setAttribute("role", "group");
  root.setAttribute("aria-label", tr("Command Code plan and usage", "Command Code 额度与用量"));
  const line = document.createElement("div");
  line.className = "cc-line";
  root.append(line);
  const card = document.createElement("div");
  card.className = "cc-card";
  card.setAttribute("role", "tooltip");
  card.hidden = true;
  root.append(card);

  const state = { data: null, at: 0, asking: false, session: "", drawn: "", speed: 0, speedAt: 0, busy: false };

  function mount() {
    const hint = document.getElementById("hint");
    if (!hint || !hint.parentNode) return false;
    if (root.parentNode !== hint.parentNode) hint.parentNode.insertBefore(root, hint);
    return true;
  }

  function spark(values) {
    const points = values.filter((v) => Number.isFinite(v)).slice(-SPEED_WINDOW);
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("class", "cc-spark");
    svg.setAttribute("viewBox", "0 0 60 14");
    svg.setAttribute("preserveAspectRatio", "none");
    svg.setAttribute("aria-hidden", "true");
    if (points.length < 2) return svg;
    const top = Math.max(...points, 1), step = 60 / (Math.max(points.length - 1, 1));
    const d = points.map((v, i) => `${i ? "L" : "M"}${(i * step).toFixed(1)} ${(13 - 12 * (v / top)).toFixed(1)}`).join("");
    const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
    path.setAttribute("d", d);
    path.setAttribute("fill", "none");
    path.setAttribute("stroke", "currentColor");
    path.setAttribute("stroke-width", "1.3");
    path.setAttribute("stroke-linejoin", "round");
    svg.append(path);
    return svg;
  }
  const part = (cls, label, value) => {
    const span = document.createElement("span");
    span.className = cls;
    if (label) span.append(Object.assign(document.createElement("i"), { textContent: label }));
    if (value !== undefined) span.append(Object.assign(document.createElement("b"), { textContent: value }));
    return span;
  };

  function draw() {
    if (!mount()) return;
    const data = state.data;
    const plan = data && data.plan && data.plan.state === "ok" ? data.plan : null;
    const usage = data && data.session;
    root.hidden = !plan && !usage;
    if (root.hidden) return;
    const windows = plan ? plan.windows || [] : [];
    const totals = (usage && usage.totals) || {};
    const live = state.busy ? state.speed : totals.last_tok_s || 0;
    const key = JSON.stringify([Math.round(live), Math.round(totals.cache_hit || 0), money(totals.cost),
      totals.context, state.busy]);
    if (key !== state.drawn) {
      state.drawn = key;
      const next = [];
      if (usage && usage.totals) {
        const t = usage.totals;
        next.push(part("cc-speed" + (state.busy ? " on" : ""), "tok/s", speed(live)));
        next.push(part("cc-cache", tr("cache", "缓存"), `${pct(t.cache_hit)}%`));
        next.push(part("cc-ctx", tr("ctx", "上下文"), compact(t.context)));
        next.push(part("cc-spend", tr("cost", "花费"), money(t.cost)));
      }
      line.replaceChildren(...next);
    }
    card.hidden = !usage;
    // redrawn when the numbers behind it change, so it never shows an older answer
    if (usage) {
      const t = usage.totals;
      const stamp = `${plan ? plan.checked : ""}|${t.in}|${t.out}|${t.calls}`;
      if (card.dataset.stamp !== stamp) drawCard(plan, usage, usage);
    }
  }

  function row(left, label, value) {
    const r = document.createElement("span");
    r.className = "cc-row";
    r.append(Object.assign(document.createElement("i"), { textContent: label }),
      Object.assign(document.createElement("b"), { textContent: value }));
    if (left !== undefined && left !== null) r.style.setProperty("--left", String(Math.max(0, 100 - left)));
    return r;
  }

  // ---- the card above the bar: this conversation only. The plan's own facts (windows, credits, period spend) belong
  // to the account and are shown where the account is, on the service card in the sidebar.
  function drawCard(plan, usage, session) {
    const bits = [];
    const head = document.createElement("div");
    head.className = "cc-head";
    const mostly = (usage.recent || []).slice(-12);
    const cacheNow = mostly.length ? 100 * mostly.reduce((a, c) => a + c.cached, 0) / Math.max(1, mostly.reduce((a, c) => a + c.in, 0)) : 0;
    const t = usage.totals;
    head.textContent = `${tr("This conversation", "本次对话")}${session && session.turn ? ` · ${tr(`turn ${session.turn}`, `第 ${session.turn} 轮`)}` : ""}`;
    bits.push(head);
    bits.push(row(null, "cost", money(t.cost)));
    bits.push(row(null, tr("tokens in", "输入"), `${compact(t.in)} (${pct(t.cache_hit)}% ${tr("cached", "命中")})`));
    bits.push(row(null, tr("tokens out", "输出"), `${compact(t.out)}${t.reasoning ? ` (+${compact(t.reasoning)} ${tr("thinking", "思考")})` : ""}`));
    bits.push(row(null, tr("context", "上下文"), compact(t.context)));
    const speeds = (usage.recent || []).map((c) => c.tok_s);
    if (speeds.length > 1) {
      const chart = spark(speeds);
      chart.setAttribute("class", "cc-spark cc-card-spark");   // the card's chart spans its width
      bits.push(chart);
    }
    bits.push(row(null, tr("average", "平均"), `${speed(t.tok_s)} tok/s`));
    bits.push(row(null, tr("last reply", "最近回复"),
      `${t.last_out} ${tr("tokens", "token")} · ${t.last_latency}s · ${speed(t.last_tok_s)} tok/s`));
    if (cacheNow > 0) bits.push(row(null, tr("recent cache", "近期缓存"), `${pct(cacheNow)}%`));
    bits.push(row(null, tr("calls", "调用"), String(t.calls)));
    const foot = document.createElement("a");
    foot.className = "cc-foot";
    foot.href = "https://commandcode.ai/profile";
    foot.target = "_blank";
    foot.rel = "noopener noreferrer";
    foot.textContent = tr("Account and plan, bottom left", "账户与额度：左下角");
    bits.push(foot);
    card.replaceChildren(...bits);
    card.dataset.stamp = `${plan ? plan.checked : ""}|${t.in}|${t.out}|${t.calls}`;
  }

  async function ask(fresh = false) {
    if (state.asking) return;
    state.asking = true;
    try {
      const query = new URLSearchParams();
      if (state.session) query.set("session", state.session);
      if (fresh) query.set("fresh", "1");
      const response = await fetch(`/api/workbench/commandcode${query.size ? `?${query}` : ""}`,
        { headers: { ...window.freehandAuthHeaders() } });
      if (!response.ok) throw new Error(String(response.status));
      state.data = await response.json();
      state.at = Date.now();
      state.drawn = "";
      draw();
    } catch { /* the bar keeps what it last showed; a meter that cannot read is not worth an error */ }
    finally { state.asking = false; }
  }

  function setSession(sid) {
    if (sid === state.session) return;
    state.session = sid || "";
    state.speed = 0;
    if (state.session) ask(); else draw();
  }
  function setBusy(busy) {
    if (!busy) {
      if (state.busy) ask();                 // the turn that just ended is in the journal: take its speed from there
      state.busy = false;
      state.drawn = "";
      draw();
      return;
    }
    state.busy = true;
    state.speedAt = 0;
    draw();
  }

  // while a turn runs the bar counts up from the reply streaming in: characters over seconds, on the same 15-second
  // window the server's journal numbers describe, so the two never disagree by much
  let last = null;
  setInterval(() => {
    const log = document.getElementById("log");
    if (!log) return;
    const text = log.textContent || "", now = Date.now();
    if (!state.busy) { last = null; return; }
    if (!last) { last = { text, at: now }; return; }
    if (text === last.text) {
      if (state.speed && now - state.speedAt > 4000) { state.speed = 0; state.speedAt = now; draw(); }
      return;
    }
    const dt = Math.max(0.2, (now - last.at) / 1000), added = Math.max(0, text.length - last.text.length);
    const instant = Math.min(SPEED_CAP, added / 4 / dt);   // about four characters to a token
    state.speed = state.speed ? state.speed * 0.65 + instant * 0.35 : instant;
    state.speedAt = now;
    last = { text, at: now };
    draw();
  }, 500);

  // the conversation's numbers every few seconds (the server answers from its journal, no network); the account
  // itself only when the card is looked at, so an open page costs a handful of requests an hour
  setInterval(() => { if (!document.hidden && state.session && Date.now() - state.at > REFRESH_MS) ask(); }, REFRESH_MS);
  root.addEventListener("mouseenter", () => { if (Date.now() - state.at > PLAN_MS) ask(true); });
  root.addEventListener("focusin", () => { if (Date.now() - state.at > PLAN_MS) ask(true); });

  window.freehandCommandCode = { setSession, setBusy, refresh: () => ask(true), get data() { return state.data; } };
  const start = () => { mount(); const sid = window.view && window.view.session; if (sid) setSession(sid); };
  if (document.readyState === "loading") addEventListener("DOMContentLoaded", start, { once: true });
  else start();
})();
