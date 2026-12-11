// The team, inside the harness: a popup reading teamd's ledger.
// Direct fetch to :7879 when the page allows it; otherwise an iframe on teamd's origin relays the
// same JSON, because the harness CSP permits localhost frames but not cross-port fetch.
(() => {
  "use strict";
  if (window.freehandTeamdPanel) return;
  const API = "http://127.0.0.1:7879";
  const fmt = (n) => (n >= 1e6 ? (n / 1e6).toFixed(n >= 1e7 ? 0 : 1) + "M" : n >= 1e3 ? (n / 1e3).toFixed(1) + "k" : String(n || 0));
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

  const back = document.createElement("div");
  back.id = "teamd-modal";
  back.hidden = true;
  back.innerHTML = `
    <div class="td-card" role="dialog" aria-modal="true" aria-labelledby="td-title">
      <header id="td-head">
        <span class="td-dot"></span><b id="td-title">Team</b>
        <span class="td-run" id="td-run"></span>
        <span class="td-gap"></span>
        <label class="td-auto" title="Auto-team: the agent orchestrates without being asked">
          <input type="checkbox" id="td-auto"><span class="td-knob"></span><span class="td-lab">auto</span>
        </label>
        <span class="td-pill" id="td-status">—</span>
        <button id="td-close" type="button" aria-label="Close">✕</button>
      </header>
      <div class="td-budget"><div class="td-track"><i id="td-fill"></i></div><span id="td-blabel">no budget</span></div>
      <div class="td-body" id="td-body"></div>
      <pre id="td-logs" hidden></pre>
      <div class="td-steer" id="td-steerrow" hidden>
        <input id="td-steerinput" type="text" placeholder="Steering note for the selected lane (or all running)…" aria-label="Steering note">
        <button id="td-steersend" type="button">Send</button>
      </div>
      <div class="td-actions" role="toolbar" aria-label="Team controls">
        <button id="tdb-refresh" type="button">Refresh</button>
        <button id="tdb-logs" type="button">Logs</button>
        <button id="tdb-retry" type="button">Retry</button>
        <button id="tdb-steer" type="button">Steer</button>
        <button id="tdb-merge" type="button">Merge</button>
        <button id="tdb-cancel" type="button" class="danger">Cancel</button>
        <button id="tdb-clean" type="button">Clean WT</button>
        <button id="tdb-doctor" type="button">Doctor</button>
        <button id="tdb-prune" type="button" class="danger">Prune stale</button>
        <span class="td-gap"></span>
        <span class="td-hint" id="td-msg"></span>
      </div>
      <footer>
        <select id="td-pick" aria-label="Run"></select>
        <span class="td-gap"></span>
        <span class="td-hint" id="td-hint"></span>
      </footer>
    </div>`;
  document.body.appendChild(back);

  const $ = (s) => back.querySelector(s);
  let runs = [], runId = null, auto = false, timer = null, frame = null, bridge = false, selected = null, seq = 0; const pending = new Map();

  function lane(w) {
    const idle = w.lastOutputAt ? Math.max(0, Math.round((Date.now() - new Date(w.lastOutputAt).getTime()) / 1000)) : null;
    let verdict = w.verdict || w.error || "";
    if (!verdict && w.status === "running") verdict = `step ${w.currentStep || 0}${w.lastTool ? " · " + w.lastTool : ""}${idle !== null ? " · idle " + idle + "s" : ""}`;
    if (!verdict && w.status === "queued") verdict = "queued";
    if (w.stepLimitHit) verdict = (verdict + " · step limit hit").trim();
    return `<section class="td-lane ${esc(w.status)}${selected === w.name ? " sel" : ""}" data-name="${esc(w.name)}">
      <span class="td-node"></span>
      <div class="td-main">
        <div class="td-row"><b>${esc(w.name)}</b>
          <span class="td-chip">${esc(w.model || "auto")}</span>
          <span class="td-chip">${esc(w.effort || "auto")}</span>
          ${w.attempts > 1 ? `<span class="td-chip warn">retry ${w.attempts}</span>` : ""}
          ${w.stepLimitHit ? `<span class="td-chip warn">step limit</span>` : ""}
          <span class="td-gap"></span>
          <span class="td-num">${fmt((w.tokensIn || 0) + (w.tokensOut || 0))} tok</span>
        </div>
        <div class="td-verdict">${esc(String(verdict).slice(0, 240))}</div>
      </div>
    </section>`;
  }

  function setAuto(on) { auto = !!on; $("#td-auto").checked = auto; }

  function render() {
    const run = runs.find(r => r.id === runId);
    if (!run) {
      ["tdb-logs", "tdb-retry", "tdb-steer", "tdb-merge", "tdb-cancel", "tdb-clean"].forEach(id => {
        const btn = document.getElementById(id); if (btn) btn.disabled = true;
      });
      $("#td-run").textContent = "";
      $("#td-body").innerHTML = `<div class="td-empty">No runs yet. Ask the agent to start a team.</div>`;
      $("#td-blabel").textContent = "no budget";
      $("#td-fill").style.width = "0%";
      return;
    }
    $("#td-run").textContent = run.name || run.id;
    const st = $("#td-status");
    if (run.stale) { st.textContent = "stale · ghost"; st.className = "td-pill stale"; }
    else { st.textContent = run.status; st.className = "td-pill " + run.status; }
    const total = (run.budget && run.budget.total) || 0;
    const spent = (run.totals?.tokensIn || 0) + (run.totals?.tokensOut || 0);
    $("#td-fill").style.width = total ? Math.min(100, 100 * spent / total).toFixed(1) + "%" : "0%";
    $("#td-blabel").textContent = total ? `${fmt(spent)} / ${fmt(total)}` : `${fmt(spent)} used · no budget`;
    $("#td-body").innerHTML = (run.workers || []).map(lane).join("") || `<div class="td-empty">No workers in this run.</div>`;
    $("#td-auto").checked = auto;

    const pick = $("#td-pick");
    const sig = runs.map(r => r.id).join("|");
    if (pick.dataset.sig !== sig) {
      pick.innerHTML = runs.map(r => `<option value="${esc(r.id)}">${esc(r.name || r.id)} · ${esc(r.status)}</option>`).join("");
      pick.dataset.sig = sig;
    }
    if (runId) pick.value = runId;
    ["tdb-logs", "tdb-retry", "tdb-steer", "tdb-merge", "tdb-cancel", "tdb-clean"].forEach(id => {
      const btn = document.getElementById(id); if (btn) btn.disabled = false;
    });
  }

  function offline(msg) {
    $("#td-body").innerHTML = `<div class="td-empty">teamd is not running on 127.0.0.1:7879.<br>Start it with <code>teamd daemon</code>.<br><small>${esc(msg || "")}</small></div>`;
    const st = $("#td-status"); st.textContent = "offline"; st.className = "td-pill failed";
    $("#td-hint").textContent = "";
  }

  function startBridge() {
    if (frame) return;
    bridge = true;
    frame = document.createElement("iframe");
    frame.src = API + "/bridge.html";
    frame.hidden = true;
    frame.setAttribute("aria-hidden", "true");
    document.body.appendChild(frame);
  }

  async function tick() {
    if (bridge) { frame.contentWindow?.postMessage({ cmd: "select", id: runId }, "*"); return; }
    try {
      const settings = await (await fetch(`${API}/api/settings`)).json().catch(() => ({}));
      setAuto(settings.autoTeam);
      const list = await (await fetch(`${API}/api/runs`)).json();
      runs = list || [];
      if (!runId && runs[0]) runId = runs[0].id;
      if (runs.length) runs = runs.map(r => r);
      if (runId) {
        const run = await (await fetch(`${API}/api/run/${runId}`)).json();
        if (!run || run.error) throw new Error("run not found");
        runs = runs.map(r => (r.id === run.id ? run : r));
      }
      render();
      $("#td-hint").textContent = "live";
    } catch (e) {
      if (!frame) { startBridge(); $("#td-hint").textContent = "connecting…"; }
      setTimeout(() => { if (bridge && !runs.length) offline(e && e.message); }, 1800);
    }
  }

  addEventListener("message", (e) => {
    const d = e.data || {};
    if (d.source !== "teamd") return;
    if (d.kind === "action-result") {
      const pend = pending.get(d.id);
      if (pend) { pending.delete(d.id); d.ok ? pend.res(d.out) : pend.rej(new Error((d.out && d.out.error) || "action failed")); }
      return;
    }
    if (d.kind === "error") return offline(d.message);
    if (d.kind === "data") {
      runs = d.runs || [];
      if (!runId && runs[0]) runId = runs[0].id;
      if (d.run) runs = runs.map(r => (r.id === d.run.id ? d.run : r));
      setAuto(d.settings && d.settings.autoTeam);
      render();
      $("#td-hint").textContent = "live";
    }
  });

  const api = {
    open() {
      back.hidden = false;
      if (new URLSearchParams(location.search).has("bridge")) startBridge();
      tick();
      clearInterval(timer); timer = setInterval(tick, 1500);
      $("#td-close").focus();
    },
    close() { back.hidden = true; clearInterval(timer); timer = null; },
    toggle() { back.hidden ? api.open() : api.close(); },
  };
  window.freehandTeamdPanel = api;

  $("#td-close").onclick = api.close;
  back.addEventListener("click", (e) => { if (e.target === back) api.close(); });
  addEventListener("keydown", (e) => { if (e.key === "Escape" && !back.hidden) api.close(); });
  $("#td-pick").onchange = (e) => { runId = e.target.value; tick(); };
  $("#td-auto").onchange = async (e) => {
    const on = e.target.checked;
    setAuto(on);
    if (bridge && frame) { frame.contentWindow.postMessage({ cmd: "setAuto", value: on }, "*"); return; }
    try {
      await fetch(`${API}/api/settings`, { method: "POST", headers: { "content-type": "application/json" },
        body: JSON.stringify({ autoTeam: on }) });
    } catch { $("#td-hint").textContent = "teamd offline"; setAuto(!on); }
  };

  // ---- bottom control bar: every manual teamd command, as a button ----
  const NL = String.fromCharCode(10);
  const say = (t) => { const el = $("#td-msg"); if (el) el.textContent = t || ""; };
  const showLog = (t) => { const el = $("#td-logs"); el.hidden = false; el.textContent = t; };
  const cur = () => runs.find(r => r.id === runId);
  function rpc(msg, direct) {
    return new Promise((res, rej) => {
      const id = ++seq;
      pending.set(id, { res, rej });
      setTimeout(() => { if (pending.delete(id)) rej(new Error("timeout")); }, 25000);
      if (bridge && frame) { frame.contentWindow.postMessage(Object.assign({ id }, msg), "*"); return; }
      direct().then(out => { if (pending.delete(id)) res(out); })
              .catch(e => { if (pending.delete(id)) rej(e); });
    });
  }
  const postAction = (path, body) => rpc({ cmd: "action", path, body }, async () => {
    const r = await fetch(API + path, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body || {}) });
    const o = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(o.error || r.status);
    return o;
  });
  const getVia = (path, msg, direct) => rpc(msg, direct);
  async function actBtn(label, fn) {
    say(label + "…");
    try { const out = await fn(); say(label + " done"); tick(); return out; }
    catch (e) { say(label + " failed: " + (e.message || e)); }
  }
  function arm(btn, label, fn) {
    if (btn.dataset.armed) { btn.dataset.armed = ""; btn.classList.remove("armed"); btn.textContent = label; fn(); return; }
    btn.dataset.armed = "1"; btn.classList.add("armed"); btn.textContent = label + "?";
    setTimeout(() => { btn.dataset.armed = ""; btn.classList.remove("armed"); btn.textContent = label; }, 3500);
  }
  $("#td-body").addEventListener("click", (e) => {
    const el = e.target.closest(".td-lane");
    if (!el) return;
    selected = selected === el.dataset.name ? null : el.dataset.name;
    say(selected ? "lane: " + selected : "");
    render();
  });
  const btn = (id) => document.getElementById(id);
  btn("tdb-refresh").onclick = () => { tick(); say("refreshed"); };
  btn("tdb-doctor").onclick = () => actBtn("doctor", async () => {
    const out = await getVia("/api/doctor?run=" + encodeURIComponent(runId || ""), { cmd: "doctor", runId: runId || "" }, async () => {
      const r = await fetch(API + "/api/doctor?run=" + encodeURIComponent(runId || "")); return r.json();
    });
    const one = out.run;
    let txt;
    if (one) {
      txt = `${one.name} · ${one.status}${one.stale ? " · STALE (heartbeat " + one.heartbeatAgeSec + "s)" : ""} · adapter ${one.adapter}: ${(one.adapterHealth || {}).detail || ""}` + NL
        + one.workers.map(w => `${w.name}: ${w.status}${w.cwdExists ? "" : " (no worktree)"} idle ${w.idleSec === null ? "-" : w.idleSec}s step ${w.currentStep || 0}${w.error ? " · " + w.error : ""}`).join(NL);
    } else {
      txt = "stale runs: " + ((out.staleRuns || []).join(", ") || "none") + NL
        + (out.runs || []).map(r => `${r.name}: ${r.status}${r.stale ? " STALE" : ""} (${r.adapter})`).join(NL);
    }
    showLog(txt);
    return out;
  });
  btn("tdb-logs").onclick = () => {
    if (!cur()) return;
    actBtn("logs", async () => {
      const out = await getVia(`/api/run/${runId}/logs?worker=${encodeURIComponent(selected || "")}&tail=120`, { cmd: "logs", runId, worker: selected || "" }, async () => {
        const r = await fetch(`${API}/api/run/${runId}/logs?worker=${encodeURIComponent(selected || "")}&tail=120`); return r.json();
      });
      showLog((out.workers || []).map(w => `--- ${w.name} (${w.status})${w.error ? " " + w.error : ""}` + NL + (w.log || "")).join(NL) || "no logs");
      return out;
    });
  };
  btn("tdb-retry").onclick = () => { if (cur()) actBtn("retry", () => postAction(`/api/run/${runId}/retry`, selected ? { workers: [selected] } : {})); };
  btn("tdb-steer").onclick = () => {
    const row = $("#td-steerrow");
    row.hidden = !row.hidden;
    if (!row.hidden) $("#td-steerinput").focus();
  };
  const sendSteer = () => {
    const msg = $("#td-steerinput").value.trim();
    if (!msg || !cur()) return;
    actBtn("steer", () => postAction(`/api/run/${runId}/steer`, { worker: selected || undefined, message: msg }))
      .then(() => { $("#td-steerinput").value = ""; $("#td-steerrow").hidden = true; });
  };
  btn("tdb-steersend").onclick = sendSteer;
  $("#td-steerinput").addEventListener("keydown", (e) => { if (e.key === "Enter") sendSteer(); });
  btn("tdb-merge").onclick = () => { if (cur()) actBtn("merge", () => postAction(`/api/run/${runId}/merge`, selected ? { workers: [selected] } : {})); };
  btn("tdb-cancel").onclick = (e) => { if (cur()) arm(e.currentTarget, "Cancel", () => actBtn("cancel", () => postAction(`/api/run/${runId}/cancel`, {}))); };
  btn("tdb-clean").onclick = (e) => { if (cur()) arm(e.currentTarget, "Clean WT", () => actBtn("clean", () => postAction(`/api/run/${runId}/cleanup`, { branches: true }))); };
  btn("tdb-prune").onclick = (e) => arm(e.currentTarget, "Prune stale", () => actBtn("prune", () => postAction("/api/prune", { cleanup: true })));
})();
