// The account, on the service card in the sidebar. Freehand's own app.js draws that card when the model or reasoning
// effort changes; this fills it with the plan's facts whenever it is rebuilt, and refreshes them while it is open.
// The composer's bar is left to say what this conversation is doing -- the two never repeat each other.
(() => {
  "use strict";
  const zh = () => document.documentElement.lang === "zh-CN";
  const tr = (en, cn) => (zh() && cn ? cn : en);
  const money = (n) => (n === null || n === undefined ? "—"
    : Math.abs(n) >= 100 ? `$${n.toFixed(0)}` : Math.abs(n) >= 0.005 ? `$${n.toFixed(2)}` : `$${n.toFixed(3)}`);
  const compact = (n) => {
    const v = Number(n) || 0;
    return v >= 1e9 ? `${(v / 1e9).toFixed(2)}B` : v >= 1e6 ? `${(v / 1e6).toFixed(2)}M`
      : v >= 1e3 ? `${(v / 1e3).toFixed(1)}K` : String(Math.round(v));
  };
  const pct = (n) => (n >= 10 ? Math.round(n) : n >= 1 ? n.toFixed(1) : n > 0 ? "<1" : "0");
  function windowName(minutes) {
    const m = Number(minutes) || 0;
    if (m >= 10080) return tr(`${Math.round(m / 1440)}-day limit`, `${Math.round(m / 1440)} 天限额`);
    if (m >= 1440) return tr(`${Math.round(m / 1440)}-day limit`, `${Math.round(m / 1440)} 天限额`);
    return m ? tr(`${Math.round(m / 60)}h limit`, `${Math.round(m / 60)} 小时限额`) : tr("Limit", "限额");
  }
  function resetIn(t) {
    if (!t) return "";
    const mins = Math.max(0, Math.round((t * 1000 - Date.now()) / 60000)), d = Math.floor(mins / 1440);
    const h = Math.floor(mins % 1440 / 60), m = mins % 60;
    const left = d ? `${d}d ${h}h` : h ? `${h}h ${m}m` : `${m}m`;
    return tr(`Resets in ${left}`, `${left} 后重置`);
  }
  const el = (tag, cls, text) => {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined) node.textContent = text;
    return node;
  };
  const state = { item: null, at: 0, asking: false, drawn: "", want: false };

  function draw() {
    const card = document.getElementById("service-card");
    if (!card) return;
    const item = state.item;
    if (!item || item.state !== "ok" || !item.windows || !item.windows.length) return;
    const key = JSON.stringify([item.plan, item.checked, item.windows.map((w) => Math.round(w.used_percent * 10))]);
    if (key === state.drawn && card.querySelector(".cc-acct-head")) return;
    state.drawn = key;

    const bits = [];
    const head = el("div", "cc-acct-head");
    head.append(el("span", "", item.plan ? `Command Code · ${item.plan}` : "Command Code"),
      el("span", "", item.account && item.account.user ? item.account.user : ""));
    bits.push(head);

    for (const w of item.windows) {
      const left = Math.max(0, 100 - (Number(w.used_percent) || 0));
      const row = el("div", "cc-meter-row");
      row.append(el("i", "", windowName(w.minutes)), el("b", "", `${pct(left)}% ${tr("left", "剩余")}`));
      bits.push(row);
      if (Number(w.cap) > 0) {
        const bar = el("div", "cc-cap" + (left <= 10 ? " full" : left <= 25 ? " low" : ""));
        const fill = el("span");
        fill.style.width = `${Math.max(1.5, Math.min(100, Number(w.used_percent) || 0))}%`;
        bar.append(fill);
        bits.push(bar);
        const line = el("div", "cc-when", `${money(w.used)} / ${money(w.cap)}`);
        if (w.resets_at) line.textContent += ` · ${resetIn(w.resets_at)}`;
        bits.push(line);
      } else if (w.resets_at) bits.push(el("div", "cc-when", resetIn(w.resets_at)));
    }

    bits.push(el("div", "cc-sep"));
    const credits = item.credits || {};
    if (credits.monthly !== null && credits.monthly !== undefined) {
      const r = el("div", "cc-line-row");
      r.append(el("i", "", tr("Monthly credits", "月度额度")), el("b", "", money(credits.monthly)));
      bits.push(r);
    }
    const spend = item.spend || {};
    if (spend.cost !== null && spend.cost !== undefined) {
      const r = el("div", "cc-line-row");
      r.append(el("i", "", tr("Spent this period", "本周期花费")), el("b", "", money(spend.cost)));
      bits.push(r);
      const second = el("div", "cc-line-row");
      second.append(el("i", "", tr("Tokens", "Token")),
        el("b", "", `${compact(spend.in)} in / ${compact(spend.out)} out`));
      bits.push(second);
      if (item.period_end) bits.push(el("div", "cc-when", item.cancel_at_period_end
        ? tr(`Ends ${new Date(item.period_end * 1000).toLocaleDateString()}`, `${new Date(item.period_end * 1000).toLocaleDateString()} 到期`)
        : tr(`Renews ${new Date(item.period_end * 1000).toLocaleDateString()}`, `${new Date(item.period_end * 1000).toLocaleDateString()} 续费`)));
    }
    if (item.failures && item.failures.length) {
      bits.push(el("div", "cc-when", tr("Some account figures could not be read.", "部分账户数据未能读取。")));
    }
    card.replaceChildren(...bits);
  }

  // the card is rebuilt by app.js whenever the model changes; fill it again when it is shown
  function watch() {
    const card = document.getElementById("service-card");
    const wrap = document.getElementById("service-wrap");
    if (!card || !wrap) return;
    new MutationObserver(() => {
      const open = !card.hidden && card.matches(":hover") || wrap.matches(":hover");
      if (!open) { state.drawn = ""; return; }        // contents replaced while shut: redraw on the way in
      draw();
    }).observe(card, { childList: true });
    wrap.addEventListener("mouseenter", () => { fetchPlan(); draw(); });
  }

  async function fetchPlan(fresh = false) {
    if (state.asking) return;
    state.asking = true;
    try {
      const response = await fetch(`/api/workbench/limits${fresh ? "?fresh=1" : ""}`,
        { headers: { ...window.freehandAuthHeaders() } });
      if (!response.ok) throw new Error(String(response.status));
      const found = await response.json();
      state.item = (found.items || []).find((item) => item.service === "Command Code") || null;
      state.at = Date.now();
      state.drawn = "";
      draw();
    } catch { /* the card keeps what it last showed */ } finally { state.asking = false; }
  }

  window.freehandCommandCodeAccount = { refresh: () => fetchPlan(true) };
  const start = () => { watch(); if (document.getElementById("service")) fetchPlan(); };
  if (document.readyState === "loading") addEventListener("DOMContentLoaded", start, { once: true });
  else start();
  // while the card is open, keep it to the minute; otherwise only when it opens
  setInterval(() => {
    const wrap = document.getElementById("service-wrap");
    if (!document.hidden && wrap && wrap.matches(":hover") && Date.now() - state.at > 60000) fetchPlan();
  }, 15000);
})();
