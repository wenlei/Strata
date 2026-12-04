// serve/web/app.js - the Strata web app: Chat, Monitor, About. No framework, no network beyond this server.
// The Monitor tab rebuilds PR #22's dashboard idea (code-martin) on the server's own /metrics.
"use strict";

const $ = (id) => document.getElementById(id);
const SPRITE = "web/sprite.svg";
const icon = (name, cls = "st-icon") => `<svg class="${cls}" aria-hidden="true"><use href="${SPRITE}#i-${name}"/></svg>`;
const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
const fmt = (n, d = 0) => (n == null || Number.isNaN(n) ? "–" : Number(n).toLocaleString(undefined, {maximumFractionDigits: d, minimumFractionDigits: d}));
const kfmt = (n) => (n == null ? "–" : n >= 1000 ? `${fmt(n / 1000, n >= 10000 ? 0 : 1)}k` : fmt(n));
// a context size: 32768 -> "32K" (powers of two), else like kfmt
const ctxfmt = (n) => (n && n % 1024 === 0 ? `${fmt(n / 1024)}K` : kfmt(n));
const gb = (b, d = 1) => (b == null ? "–" : fmt(b / 1073741824, d));   // memory: binary GB, as Windows shows it

const store = {
  get(k, d) { try { const v = localStorage.getItem("strata." + k); return v === null ? d : JSON.parse(v); } catch (e) { return d; } },
  set(k, v) { try { localStorage.setItem("strata." + k, JSON.stringify(v)); } catch (e) { /* private mode: in memory only */ } },
};

// ------------------------------------------------------------------ toasts
function toast(kind, title, text = "", ms = 3500, action = null) {
  const names = {info: "info", success: "check", warn: "warning", error: "error"};
  const el = document.createElement("div");
  el.className = `st-toast st-toast--${kind}`;
  el.innerHTML = `${icon(names[kind] || "info")}<div><div class="st-toast__title"></div><div class="t-text"></div></div>`;
  el.querySelector(".st-toast__title").textContent = title;
  el.querySelector(".t-text").textContent = text;
  if (action) {
    const b = document.createElement("button");
    b.className = "st-btn st-btn--secondary";
    b.style.height = "32px";
    b.style.marginLeft = "auto";
    b.textContent = action.label;
    b.onclick = () => { action.run(); el.remove(); };
    el.appendChild(b);
  }
  $("toasts").appendChild(el);
  setTimeout(() => el.remove(), ms);
}

async function copyText(text, btn) {
  try {
    await navigator.clipboard.writeText(text);
  } catch (e) {                                   // http on another host: no async clipboard
    const ta = document.createElement("textarea");
    ta.value = text; document.body.appendChild(ta); ta.select(); document.execCommand("copy"); ta.remove();
  }
  if (btn) {
    const use = btn.querySelector("use");
    use.setAttribute("href", `${SPRITE}#i-check`);
    setTimeout(() => use.setAttribute("href", `${SPRITE}#i-copy`), 1500);
  }
  toast("success", "Copied to clipboard", "", 1800);
}

// ------------------------------------------------------------------ theme and tabs
// the system's theme until the user picks one (only a click is saved)
function setTheme(t, save) {
  document.documentElement.dataset.theme = t;
  if (save) try { localStorage.setItem("strata.theme", t); } catch (e) { /* ignore */ }
  $("theme-icon").setAttribute("href", `${SPRITE}#i-${t === "dark" ? "sun" : "moon"}`);
  $("dark-toggle").setAttribute("aria-checked", String(t === "dark"));
}
const flipTheme = () => setTheme(document.documentElement.dataset.theme === "dark" ? "light" : "dark", true);
$("theme-btn").onclick = flipTheme;
$("dark-toggle").onclick = flipTheme;
setTheme(document.documentElement.dataset.theme || "light", false);
matchMedia("(prefers-color-scheme: dark)").addEventListener("change", (e) => {
  let saved = null;
  try { saved = localStorage.getItem("strata.theme"); } catch (err) { /* ignore */ }
  if (!saved) setTheme(e.matches ? "dark" : "light", false);
});

let tab = "chat";
function showTab(name) {
  tab = ["chat", "images", "monitor", "about"].includes(name) ? name : "chat";
  for (const b of document.querySelectorAll(".st-tab[data-tab]")) b.setAttribute("aria-selected", String(b.dataset.tab === tab));
  for (const v of ["chat", "images", "monitor", "about"]) $(`view-${v}`).hidden = v !== tab;
  if (tab === "images") $("img-prompt").focus();
  if (location.hash.slice(1) !== tab) {
    const path = location.pathname + location.search;
    history.replaceState(null, "", tab === "chat" ? path : path + `#${tab}`);
  }
  if (tab === "chat") $("input").focus();
  if (lastMetrics) render(lastMetrics);
}
for (const b of document.querySelectorAll(".st-tab[data-tab]")) b.onclick = () => showTab(b.dataset.tab);
window.addEventListener("hashchange", () => showTab(location.hash.slice(1)));

// ------------------------------------------------------------------ server access
function headers(json = false) {
  const h = {};
  const key = store.get("apikey", "");
  if (key) h.Authorization = "Bearer " + key;
  if (json) h["Content-Type"] = "application/json";
  return h;
}
$("api-key").value = store.get("apikey", "");
$("api-key").onchange = () => {
  store.set("apikey", $("api-key").value.trim());
  toast("success", "API key saved", "Kept in this browser only.");
  void loadAgentHealth();
};

let health = {model: "strata", images: false, max_context: 0};
async function loadHealth() {
  try {
    health = await (await fetch("health")).json();
    $("attach-btn").title = health.images ? "Attach a text file or a picture (or drop it here)"
                                          : "Attach a text file (or drop it here)";
    $("chat-empty-sub").textContent = `${health.model} runs on this PC. Nothing leaves it.`;
    $("tab-btn-images").hidden = !health.image_generation;
    if (location.hash === "#images" && health.image_generation) showTab("images");
  } catch (e) {
    setTimeout(loadHealth, 2000);
  }
}

// ------------------------------------------------------------------ Monitor
const METRICS = [
  {key: "speed", label: "Speed", icon: "gauge", unit: "t/s", series: "tok_s"},
  {key: "gpu", label: "GPU load", icon: "gpu", unit: "%", series: "gpu_util", max: 100},
  {key: "vram", label: "VRAM", icon: "layers", unit: "GB", series: "gpu_mem_used"},
  {key: "temp", label: "GPU temp", icon: "thermometer", unit: "°C", series: "gpu_temp", tone: "warn"},
  {key: "power", label: "Power", icon: "bolt", unit: "W", series: "gpu_power"},
  {key: "pcie", label: "PCIe", icon: "link", unit: "", series: "gpu_pcie_rx_mb", tone: "info"},
  {key: "cpu", label: "CPU", icon: "cpu", unit: "%", series: "cpu", max: 100},
  {key: "disk", label: "Disk read", icon: "disk", unit: "MB/s", series: "disk_read_mb", tone: "info"},
];
$("metrics").innerHTML = METRICS.map((m) => `
  <div class="st-card metric-card"><div class="st-metric">
    <span class="st-metric__label">${icon(m.icon, "st-icon st-icon--sm")}${esc(m.label)}</span>
    ${m.key === "speed" ? `<div class="speed-values">
      <div><span class="st-metric__value" id="mv-speed">-</span><span class="st-metric__sub" id="ms-speed">Decode</span></div>
      <div class="speed-prefill"><span class="st-metric__value" id="mv-prefill">-</span><span class="st-metric__sub" id="ms-prefill">Prefill</span></div>
    </div>` : `<span class="st-metric__value" id="mv-${m.key}">–</span>
    <span class="st-metric__sub" id="ms-${m.key}"></span>`}
    <svg class="st-metric__spark" id="sp-${m.key}" viewBox="0 0 100 32" preserveAspectRatio="none"${m.tone ? ` data-tone="${m.tone}"` : ""}>
      <path class="area" fill="currentColor" opacity=".12"/><path class="line" fill="none" stroke="currentColor"
      stroke-width="1.6" stroke-linejoin="round" stroke-linecap="round" vector-effect="non-scaling-stroke"/>
      ${m.key === "speed" ? `<g id="sp-prefill" class="speed-prefill"><path class="area" fill="currentColor" opacity=".12"/>
        <path class="line" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round"
        stroke-linecap="round" vector-effect="non-scaling-stroke"/></g>` : ""}</svg>
  </div></div>`).join("");

function spark(id, values, max) {
  const svg = $(id);
  const v = (values || []).map((x) => (x == null ? 0 : x));
  if (v.length < 2) { svg.querySelector(".line").setAttribute("d", ""); svg.querySelector(".area").setAttribute("d", ""); return; }
  const top = Math.max(max || 0, ...v, 1);
  const pts = v.map((x, i) => [(i / (v.length - 1)) * 100, 30 - (x / top) * 26]);
  const line = pts.map((p, i) => `${i ? "L" : "M"}${p[0].toFixed(2)},${p[1].toFixed(2)}`).join("");
  svg.querySelector(".line").setAttribute("d", line);
  svg.querySelector(".area").setAttribute("d", `${line}L100,32L0,32Z`);
}
function setMetric(key, value, unit, sub) {
  $(`mv-${key}`).innerHTML = value == null ? "–" : `${esc(value)}${unit ? `<small>${esc(unit)}</small>` : ""}`;
  $(`ms-${key}`).textContent = sub || "";
}

let lastMetrics = null, metricsFailures = 0, keyWarned = false;
let reqShowAll = false;   // the Monitor's request table: the last 12, or every one the server keeps (issue #35)
async function poll() {
  try {
    const r = await fetch(reqShowAll ? "metrics?requests=all" : "metrics", {headers: headers()});
    if (r.status === 401) {
      setPill("error", "API key needed");
      if (!keyWarned) { keyWarned = true; toast("warn", "API key needed", "This server needs a key: add it under About > Settings.", 6000); }
    } else if (r.ok) {
      lastMetrics = await r.json();
      metricsFailures = 0;
      render(lastMetrics);
    } else {
      throw new Error(`HTTP ${r.status}`);
    }
  } catch (e) {
    if (++metricsFailures === 3) setPill("error", "Server not reachable");
  }
  setTimeout(poll, 1000);
}

function setPill(state, text) {
  $("pill").dataset.state = state === "error" ? "queued" : state;
  $("pill-text").textContent = text;
}

function render(m) {
  const live = m.live || {}, hw = m.hardware || {}, st = m.hardware_static || {}, eng = m.engine || {}, h = m.history || {};
  const last = (m.requests || [])[0];
  // the header pill
  if (live.state === "reading") {
    const pct = live.prompt_total ? Math.round((100 * live.prompt_read) / live.prompt_total) : null;
    setPill("reading", pct != null ? `Reading prompt · ${pct}%` : "Reading prompt");
  } else if (live.state === "generating") {
    setPill("generating", `Generating · ${fmt(live.tok_s, 1)} tok/s`);
  } else {
    setPill("idle", "Idle");
  }
  if (live.queued > 0) setPill("queued", `${live.queued} queued`);
  if (tab === "monitor") renderMonitor(live, hw, st, eng, h, last, m.requests || [], m.totals, m.requests_kept);
  if (tab === "monitor") renderConvCache(m.conversation_cache);
  if (tab === "about") renderAbout(eng, hw, st);
}

// #596: the conversation cache - the prompt's state the engine keeps between requests (always), and the whole
// conversations it parks in RAM when "--conversation-cache-mib N" is in the run config's args (opt-in)
function since(t) {
  if (!t) return "";
  const s = Math.max(0, Date.now() / 1000 - t);
  return s < 60 ? "just now" : s < 3600 ? `${fmt(s / 60)} min ago` : `${fmt(s / 3600, 1)} h ago`;
}
function renderConvCache(c) {
  $("cc-card").hidden = !c;
  if (!c) return;                                  // an older server
  const pct = (a, b) => (b ? `${Math.min(100, (100 * a) / b)}%` : "0%");
  $("cc-bars").hidden = !c.enabled;
  if (c.enabled) {
    $("cc-slots-text").textContent = `${fmt(c.parked)} / ${fmt(c.slots)}`;
    $("cc-slots-bar").style.width = pct(c.parked, c.slots);
    const budget = c.budget_mib * 1048576;
    $("cc-mem-text").textContent = `${gb(c.bytes)} / ${gb(budget)} GB`;
    $("cc-mem-bar").style.width = pct(c.bytes, budget);
  }
  $("cc-sum").textContent = c.requests ? `${fmt(c.requests_reused)} of ${fmt(c.requests)} requests reused part of their prompt` : "";
  const share = c.prompt_tokens ? ` (${fmt((100 * c.reused_tokens) / c.prompt_tokens)}% of all prompt tokens)` : "";
  const event = c.last_event ? `${c.last_event === "parked" ? "Parked" : "Restored"} ${fmt(c.last_tokens)} tokens, ${since(c.last_at)}` : null;
  facts($("cc-facts"), [
    ["Last request", c.last_prompt != null ? `${fmt(c.last_reused || 0)} of ${fmt(c.last_prompt)} prompt tokens reused` : null],
    ["Reused since start", c.requests ? `${fmt(c.reused_tokens)} tokens${share}` : null],
    ["Parked / restored", c.enabled ? `${fmt(c.parks)} / ${fmt(c.restores)}${c.evictions ? ` · ${fmt(c.evictions)} evicted` : ""}` : null],
    ["Last switch", c.enabled ? event : null],
  ]);
  $("cc-note").textContent = c.enabled
    ? "A request that continues a parked conversation gets its state back instead of reading it again; the oldest goes when the slots or the memory are full."
    : "The engine keeps the last conversation's state, so a follow-up reads only what is new. To keep several conversations (agents taking turns), add \"--conversation-cache-mib\", \"8192\" to the run config's args (docs/DETAILS.md).";
}

function renderTotals(t) {
  if (!t || !t.requests) return "";
  const since = new Date(t.since * 1000).toLocaleString([], {weekday: "short", hour: "2-digit", minute: "2-digit"});
  const read = t.prompt_tokens - t.reused;
  const pSpeed = t.prompt_ms > 0 && read > 0 ? ` at ${fmt(read / (t.prompt_ms / 1000))} tok/s` : "";
  const oSpeed = t.decode_ms > 0 && t.output_tokens > 0 ? ` at ${fmt(t.output_tokens / (t.decode_ms / 1000), 1)} tok/s` : "";
  return `Since ${since}: ${fmt(t.requests)} requests · ${fmt(read)} prompt tokens read${pSpeed} (${fmt(t.reused)} reused) · ` +
         `${fmt(t.output_tokens)} written${oSpeed}`;
}
function renderMonitor(live, hw, st, eng, h, last, requests, totals, kept) {
  // model state
  const on = live.queued > 0 ? "queued" : live.state;
  for (const b of document.querySelectorAll("#state-badges .st-badge")) b.classList.toggle("on", b.dataset.s === on || b.dataset.s === live.state);
  const prog = $("state-progress");
  let label = "Waiting for a request", detail = "", pct = 0;
  if (live.state === "reading") {
    label = "Reading prompt";
    prog.dataset.tone = "info";
    if (live.prompt_total) {
      pct = (100 * live.prompt_read) / live.prompt_total;
      detail = `${fmt(live.prompt_read)} / ${fmt(live.prompt_total)} tokens · ${fmt(pct)}%`;
    } else {
      detail = `${fmt(live.prompt_tokens)} tokens`;
    }
  } else if (live.state === "generating") {
    label = live.phase ? live.phase[0].toUpperCase() + live.phase.slice(1) : "Generating";
    delete prog.dataset.tone;
    pct = live.max_tokens ? Math.min(100, (100 * live.generated) / live.max_tokens) : 0;
    detail = `${fmt(live.generated)} tokens · ${fmt(live.tok_s, 1)} tok/s`;
  } else if (last) {
    delete prog.dataset.tone;
    detail = `last: ${fmt(last.output_tokens)} tokens${last.decode_tok_s ? ` at ${fmt(last.decode_tok_s, 1)} tok/s` : ""}`;
  }
  $("state-label").textContent = label;
  $("state-detail").textContent = detail;
  $("state-bar").style.width = `${pct}%`;

  // the eight cards
  const speed = live.state === "generating" ? live.tok_s : last ? last.decode_tok_s : null;
  setMetric("speed", speed == null ? null : fmt(speed, 1), "t/s",
            live.state === "generating" ? "Decode now" : last ? "Decode last request" : "Decode");
  const prefill = live.state !== "idle" ? live.prefill_tok_s_mean
                : last && last.prompt_ms > 0 ? Math.max(0, last.prompt_tokens - (last.reused || 0)) / (last.prompt_ms / 1000) : null;
  setMetric("prefill", prefill == null ? null : fmt(prefill), "t/s",
            live.state === "reading" ? "Prefill now" : live.state === "generating" ? "Prefill this request" : last ? "Prefill last request" : "Prefill");
  spark("sp-speed", h.tok_s);
  spark("sp-prefill", h.prefill_tok_s_mean);
  // a model split across several cards (issue #112): the cards show their total / mean / hottest, and each card's own
  const per = (f) => (hw.gpus || []).map((g) => `GPU ${g.index} ${f(g)}`).join(" · ");
  const multi = (hw.gpus || []).length > 1;
  setMetric("gpu", hw.gpu_util == null ? null : fmt(hw.gpu_util), "%",
            multi ? per((g) => (g.util == null ? "–" : `${fmt(g.util)}%`)) : st.gpu_name || (st.gpu_note ? "not available" : ""));
  spark("sp-gpu", h.gpu_util, 100);
  setMetric("vram", hw.gpu_mem_used == null ? null : gb(hw.gpu_mem_used), hw.gpu_mem_total ? `/ ${gb(hw.gpu_mem_total, 0)} GB` : "GB",
            multi ? per((g) => (g.mem_used == null ? "–" : `${gb(g.mem_used)} GB`))
                  : eng.expert_slots ? `${fmt(eng.expert_slots)} experts cached` : (st.gpu_note ? "not available on Windows AMD yet" : ""));
  spark("sp-vram", h.gpu_mem_used, hw.gpu_mem_total);
  setMetric("temp", hw.gpu_temp == null ? null : fmt(hw.gpu_temp), "°C",
            multi ? per((g) => (g.temp == null ? "–" : `${fmt(g.temp)}°`)) : "");
  spark("sp-temp", h.gpu_temp, 90);
  setMetric("power", hw.gpu_power == null ? null : fmt(hw.gpu_power), "W", hw.gpu_power_limit ? `of ${fmt(hw.gpu_power_limit)} W limit` : "");
  spark("sp-power", h.gpu_power, hw.gpu_power_limit);
  const gen = hw.gpu_pcie_gen_max || hw.gpu_pcie_gen;
  setMetric("pcie", gen ? `Gen${gen}` : null, hw.gpu_pcie_width ? `x${hw.gpu_pcie_width}` : "",
            hw.gpu_pcie_rx_mb == null ? "" : `to GPU ${fmt(hw.gpu_pcie_rx_mb, hw.gpu_pcie_rx_mb < 10 ? 1 : 0)} MB/s` +
            (hw.gpu_pcie_gen && gen && hw.gpu_pcie_gen < gen ? ` · idle Gen${hw.gpu_pcie_gen}` : ""));
  spark("sp-pcie", h.gpu_pcie_rx_mb);
  setMetric("cpu", hw.cpu == null ? null : fmt(hw.cpu), "%", st.threads ? `${st.cores ? `${st.cores} cores · ` : ""}${st.threads} threads` : "");
  spark("sp-cpu", h.cpu, 100);
  if (hw.disk_read_mb == null) {
    setMetric("disk", null, "", st.psutil ? "" : "needs psutil (setup installs it)");
  } else {
    const big = hw.disk_read_mb >= 1000;
    setMetric("disk", big ? fmt(hw.disk_read_mb / 1024, 2) : fmt(hw.disk_read_mb, hw.disk_read_mb < 10 ? 1 : 0), big ? "GB/s" : "MB/s",
              hw.disk_write_mb == null ? "" : `write ${fmt(hw.disk_write_mb, 1)} MB/s`);
  }
  spark("sp-disk", h.disk_read_mb);

  // context fill: the running request, else the last one
  const ctx = eng.max_context || 0;
  let used = 0;
  if (live.state !== "idle") used = (live.prompt_tokens || 0) + (live.generated || 0);
  else if (last) used = (last.prompt_tokens || 0) + (last.output_tokens || 0);
  const frac = ctx ? Math.min(1, used / ctx) : 0;
  $("ctx-fill").setAttribute("stroke-dasharray", `${(235.6 * frac).toFixed(1)} 314.2`);
  $("ctx-fill").style.opacity = 235.6 * frac >= 3 ? "1" : "0";         // a near-zero arc would draw just its round cap
  $("ctx-pct").textContent = `${Math.round(frac * 100)}%`;
  $("ctx-sub").textContent = ctx ? `${kfmt(used)} / ${ctxfmt(ctx)}` : "–";
  const cacheBytes = (eng.expert_cache_mib || 0) * 1048576;
  $("slots-text").textContent = eng.expert_slots ? `${fmt(eng.expert_slots)} · ${gb(cacheBytes)} GB` : "–";
  $("slots-bar").style.width = hw.gpu_mem_total ? `${Math.min(100, (100 * cacheBytes) / hw.gpu_mem_total)}%` : "0%";
  $("ram-text").textContent = hw.ram_total ? `${gb(hw.ram_used)} / ${gb(hw.ram_total, 0)} GB` : "–";
  const ramPct = hw.ram_total ? (100 * hw.ram_used) / hw.ram_total : 0;
  $("ram-bar").style.width = `${ramPct}%`;
  if (ramPct > 92) $("ram-progress").dataset.tone = "danger"; else delete $("ram-progress").dataset.tone;
  $("temp-text").textContent = hw.gpu_temp == null ? "–" : `${fmt(hw.gpu_temp)} °C`;
  $("temp-bar").style.width = hw.gpu_temp == null ? "0%" : `${Math.min(100, hw.gpu_temp)}%`;

  // recent requests
  const body = $("req-body");
  if (!requests.length) {
    body.innerHTML = `<tr><td colspan="9" class="muted">No requests yet</td></tr>`;
  } else {
    const badge = {stop: ["", "Done"], length: ["", "Max tokens"], cancel: ["st-badge--queued", "Stopped"],
                   disconnect: ["st-badge--queued", "Closed"], error: ["st-badge--error", "Error"]};
    body.innerHTML = requests.slice(0, reqShowAll ? requests.length : 12).map((r) => {
      const [cls, text] = badge[r.finish] || ["", r.finish || "–"];
      const t = new Date(r.time * 1000).toLocaleTimeString([], {hour: "2-digit", minute: "2-digit", second: "2-digit"});
      const proj = r.projection == null ? "" : ` <span class="st-badge${r.projection ? " st-badge--reading" : ""}" title="experimental speed projection ${r.projection ? "on" : "off"}">${r.projection ? "ESP" : "stock"}</span>`;
      // #588: the VRAM share; the PCIe share (--pcie-frac) beside it when there is one
      const hit = r.hit_rate == null ? "–" : `${(r.hit_rate * 100).toFixed(1)}%` +
        (r.pcie_share ? ` <span class="muted" title="routed experts the GPU read over PCIe (--pcie-frac) or another GPU computed">+${(r.pcie_share * 100).toFixed(1)}% PCIe</span>` : "");
      // Reused tokens are not prefetched again. Match the Monitor's existing Prefill metric.
      const fresh = r.prompt_tokens == null ? null : Math.max(0, r.prompt_tokens - (r.reused || 0));
      const prefillRate = fresh > 0 && r.prompt_ms > 0 ? fresh / (r.prompt_ms / 1000) : null;
      return `<tr><td>${esc(t)}</td><td><span class="st-badge ${cls}">${esc(text)}</span>${proj}</td><td class="num">${fmt(r.prompt_tokens)}</td>
        <td class="num">${fmt(r.reused)}</td><td class="num">${fmt(r.output_tokens)}</td><td class="num">${fmt(prefillRate)}</td><td class="num">${fmt(r.decode_tok_s, 1)}</td>
        <td class="num">${hit}</td><td class="num">${fmt(r.duration_s, 1)} s</td></tr>`;
    }).join("");
  }
  const all = $("req-all");
  kept = kept == null ? requests.length : kept;
  all.hidden = kept <= 12;
  all.textContent = reqShowAll ? "Show fewer" : `Show all (${kept})`;
  $("req-wrap").classList.toggle("all", reqShowAll);
  $("req-totals").textContent = renderTotals(totals);
}

function facts(el, rows) {
  el.innerHTML = rows.filter((r) => r[1] != null && r[1] !== "").map(([k, v, copy]) =>
    `<dt>${esc(k)}</dt><dd>${copy ? `<code>${esc(v)}</code><button class="st-btn st-btn--icon" data-copy="${esc(v)}" aria-label="Copy">${icon("copy")}</button>` : esc(v)}</dd>`).join("");
}
// INFO cvec=project:4-44[:singleL] | add:A-B | 0
function projectionText(c) {
  if (!c || c === "0" || c === 0) return null;
  const [mode, range, single] = String(c).split(":");
  const [a, b] = (range || "").split("-");
  return `${mode === "project" ? "Projection" : "Additive"} control vector on layers ${a}–${b}` +
         `${single ? ` (layer ${single.replace("single", "")}'s direction)` : ""}. Per chat in Sampling. Its package ` +
         "describes the vector as a refusal-direction projection; measure the speed yourself";
}
function renderAbout(eng, hw, st) {
  const kv = {int8: "8-bit", q4_0: "4-bit (Hadamard-rotated)", fp16: "16-bit"}[eng.kv] || eng.kv;
  facts($("facts-engine"), [
    ["Model", eng.model],
    ["Engine", eng.version ? `v${eng.version}` : "built from source"],
    ["Context", eng.max_context ? `${fmt(eng.max_context)} tokens` : null],
    ["KV cache", kv ? `${kv}${eng.kv_resident ? `, streamed: ${fmt(eng.kv_resident)} positions per layer in VRAM, the rest in RAM` : ", all in VRAM"}` : null],
    ["Experts in VRAM", eng.expert_slots ? `${fmt(eng.expert_slots)} (${gb((eng.expert_cache_mib || 0) * 1048576)} GB)` : null],
    ["Speculation", eng.spec ? `MTP drafts up to ${Math.max(0, (eng.mtp_max || eng.spec) - 1)} tokens${eng.lookup ? ", prompt lookup on" : ""}` : null],
    ["Images", eng.images ? "on" : "off"],
    ["Experimental speed projection", projectionText(eng.cvec)],
  ]);
  facts($("facts-hw"), [
    ["GPU", st.gpu_name ? `${st.gpu_name}${hw.gpu_mem_total ? `, ${gb(hw.gpu_mem_total, 0)} GB` : ""}` : (st.gpu_note || "not readable (NVML)")],
    ["CPU", st.cpu_name ? `${st.cpu_name}${st.threads ? `, ${st.threads} threads` : ""}` : null],
    ["RAM", hw.ram_total ? `${gb(hw.ram_total, 0)} GB` : null],
  ]);
  const base = location.origin;
  facts($("facts-api"), [
    ["OpenAI base URL", `${base}/v1`, true],
    ["Anthropic base URL", base, true],
    ["Model name", eng.model, true],
  ]);
}
document.addEventListener("click", (e) => {
  const b = e.target.closest("[data-copy]");
  if (b) copyText(b.dataset.copy, b);
});
$("req-all").addEventListener("click", () => { reqShowAll = !reqShowAll; if (lastMetrics) render(lastMetrics); });

// ------------------------------------------------------------------ MCP servers (GET /mcp)
// Tools from the MCP servers in the run config: the chat offers them to the model (opt-in per request,
// "strata_mcp": true, which only this page sends). This page only needs to know whether any exist.
let mcpInfo = {servers: [], tools: 0}, mcpRetry = null;
async function loadMcp() {
  try {
    const r = await fetch("mcp", {headers: headers()});
    if (!r.ok) return;
    mcpInfo = await r.json();
  } catch (e) { return; /* an older server: no MCP */ }
  renderMcp();
  clearTimeout(mcpRetry);                          // right after the start, servers may still be starting (npx downloads)
  if ((mcpInfo.servers || []).some((s) => s.status === "starting")) mcpRetry = setTimeout(loadMcp, 3000);
}
function renderMcp() {
  const servers = mcpInfo.servers || [];
  $("mcp-row").hidden = !servers.length;
  const ready = servers.filter((s) => s.status === "ready" || s.status === "stopped");
  $("mcp-row-sub").textContent = mcpInfo.tools ? `${fmt(mcpInfo.tools)} tools from ${ready.map((s) => s.name).join(", ")}; the model calls them when it decides to`
                                               : "no server is connected yet";
}

// ------------------------------------------------------------------ Markdown (escaped first, then formatted)
function localImageHtml(path, alt = "") {
  return `<img class="st-bubble__img" data-local-image="${esc(path)}" alt="${esc(alt || "image")}" loading="lazy">`;
}
function bareImagePath(line) {
  return /^(?:\/workspace\/|\/scopes\/[^/\s]+\/|[A-Za-z]:[\\/]|\.?\.?\/)?[^\s:<>"|?*]+\.(?:png|jpe?g|gif|webp|bmp)$/i.test(line);
}
function artifactCard(line) {
  const match = line.trim().match(/^\[\[lum-html:\s*(\{.*\})\s*\]\]$/);
  if (!match) return null;
  try {
    const {path, title} = JSON.parse(match[1]);
    if (typeof path !== "string" || !path.trim()) return null;
    const label = typeof title === "string" && title.trim() ? title.trim() : path.split(/[\\/]/).pop();
    return `<button type="button" class="st-btn st-btn--secondary artifact-card" data-artifact-path="${esc(path)}">` +
      icon("layers") + `<span>${esc(label)}</span>${icon("chevron")}</button>`;
  } catch {
    return null;
  }
}
function attachmentRequest(path, options = {}) {
  return fetch("v1/agent/attachments?path=" + encodeURIComponent(path), {...options, headers: headers()});
}
function attachmentMarker(line) {
  const text = line.trim();
  if (!text.startsWith("[[lum-attachment:") || !text.endsWith("]]")) return null;
  try {
    const item = JSON.parse(text.slice("[[lum-attachment:".length, -2));
    const path = String(item.path || "");
    const mime = String(item.mime || "");
    const isImage = mime.startsWith("image/") || String(item.type || "").toLowerCase() === "image"
      || /\.(png|jpe?g|gif|webp|bmp|heic)$/i.test(path);
    return isImage && path ? {path, alt: item.name || "image"} : null;
  } catch (e) {
    return null;
  }
}
async function hydrateLocalImages(root) {
  for (const img of root.querySelectorAll("img[data-local-image]")) {
    const path = img.dataset.localImage;
    try {
      const r = await attachmentRequest(path);
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      img.src = URL.createObjectURL(await r.blob());
      delete img.dataset.localImage;
    } catch (e) {
      img.alt = "Image unavailable";
      img.title = e.message || "Image unavailable";
    }
  }
}
const mathCache = new Map();
function mathHtml(source, open) {
  if (mathCache.has(source)) return mathCache.get(source);
  let html;
  try {
    html = katex.renderToString(source.slice(open.length, -open.length).trim(), {
      displayMode: open === "$$" || open === "\\[", trust: false, throwOnError: true,
      strict: "ignore", maxExpand: 500, maxSize: 30,
    });
  } catch {
    return esc(source);
  }
  // During a streamed reply the whole bubble is redrawn as each chunk arrives.
  if (mathCache.size >= 256) mathCache.clear();
  mathCache.set(source, html);
  return html;
}
function mathEnd(text, start, open) {
  const close = open === "\\(" ? "\\)" : open === "\\[" ? "\\]" : open;
  const inline = open === "$" || open === "\\(";
  if (open === "$" && /\s/.test(text[start])) return -1;
  for (let i = start; i < text.length; i++) {
    if (inline && (text[i] === "\n" || text[i] === "`")) return -1;
    if (text.startsWith(close, i)) {
      // Keep prices such as "$5 and $10" in the surrounding prose.
      if (open === "$" && (/\s/.test(text[i - 1]) || /\d/.test(text[i + 1]))) return -1;
      return i > start ? i + close.length : -1;
    }
    if (text[i] === "\\" && text[i + 1] !== "\n") i++;
  }
  return -1;
}
function emphasis(text) {
  return esc(text).replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>")
                  .replace(/(^|[^*\w])\*([^*\n]+)\*(?![*\w])/g, "$1<em>$2</em>");
}
// Protect code, destinations and TeX before line breaks, table pipes or emphasis can split them.
function tokenizeInline(text) {
  const parts = [];
  const pattern = /`([^`\n]+)`|(!?)\[([^\]\n]*)\]\(([^)\s]+)\)|\\(?:\\|\$|\(|\[)|\${1,2}/g;
  let masked = "", pos = 0, match;
  while ((match = pattern.exec(text))) {
    const [open, code, image, label, url] = match;
    let html;
    if (code !== undefined) {
      if (/^(?:\/workspace\/)?outputs\/(?:[^/\\\r\n]+\/)*[^/\\\r\n]+\.csv$/i.test(code) &&
          !code.split("/").some(segment => segment === ".." || segment === ".")) {
        html = `<button type="button" class="file-download" data-download-path="${esc(code)}">${icon("download")}${esc(code)}</button>`;
      } else {
        html = `<code class="inline">${esc(code)}</code>`;
      }
    } else if (url !== undefined) {
      const web = /^https?:\/\//.test(url);
      if (image) {
        html = web || /^data:image\/(?:png|jpe?g|gif|webp);base64,/.test(url)
          ? `<img class="st-bubble__img" src="${esc(url)}" alt="${esc(label)}" loading="lazy">`
          : localImageHtml(url, label);
      } else if (web) {
        const content = tokenizeInline(label);
        html = `<a href="${esc(url)}" target="_blank" rel="noopener noreferrer">${content.inline(content.text)}</a>`;
      } else {
        continue;
      }
    } else if (open === "\\\\") {
      continue;
    } else if (open === "\\$") {
      html = "$";
    } else {
      const end = mathEnd(text, pattern.lastIndex, open);
      if (end < 0) continue;
      html = mathHtml(text.slice(match.index, end), open);
      pattern.lastIndex = end;
    }
    masked += text.slice(pos, match.index) + `\0${parts.length}\0`;
    parts.push({html, source: text.slice(match.index, pattern.lastIndex)});
    pos = pattern.lastIndex;
  }
  return {
    text: masked + text.slice(pos),
    inline: s => emphasis(s).replace(/\0(\d+)\0/g, (_, i) => parts[i].html),
    source: s => s.replace(/\0(\d+)\0/g, (_, i) => parts[i].source),
  };
}
function codeBlock(lang, code) {
  return `<div class="st-code"><div class="st-code__head"><span>${esc(lang || "code")}</span>` +
    `<button class="st-btn st-btn--icon" data-code-copy aria-label="Copy code">${icon("copy")}</button></div>` +
    `<pre><code>${esc(code)}</code></pre></div>`;
}
function blocks(text) {
  const tokens = tokenizeInline(text.replace(/\0/g, "\uFFFD"));
  const inline = tokens.inline;
  const out = [], lines = tokens.text.split("\n");
  let para = [], list = null;
  const flushPara = () => { if (para.length) out.push(`<p>${para.map(inline).join("<br>")}</p>`); para = []; };
  const flushList = () => { if (list) out.push(`<${list.tag}>${list.items.map((i) => `<li>${inline(i)}</li>`).join("")}</${list.tag}>`); list = null; };
  for (let i = 0; i < lines.length; i++) {
    const l = lines[i];
    let m;
    if (!l.trim()) { flushPara(); flushList(); continue; }
    if ((m = l.match(/^(#{1,6})\s+(.*)$/))) { flushPara(); flushList(); out.push(`<${m[1].length <= 2 ? "h3" : "h4"}>${inline(m[2])}</${m[1].length <= 2 ? "h3" : "h4"}>`); continue; }
    if (/^\s*([-*_])\s*\1\s*\1[\s\1]*$/.test(l)) { flushPara(); flushList(); out.push("<hr>"); continue; }
    if ((m = l.match(/^>\s?(.*)$/))) { flushPara(); flushList(); out.push(`<blockquote>${inline(m[1])}</blockquote>`); continue; }
    const source = tokens.source(l);
    const card = artifactCard(source);
    if (card) { flushPara(); flushList(); out.push(card); continue; }
    const attached = attachmentMarker(source);
    if (attached) {
      flushPara(); flushList(); out.push(localImageHtml(attached.path, attached.alt)); continue;
    }
    if (bareImagePath(source.trim())) {
      flushPara(); flushList(); out.push(localImageHtml(source.trim())); continue;
    }
    if (/^\s*\|.*\|\s*$/.test(l) && i + 1 < lines.length && /^\s*\|?[\s:-]+\|[\s|:-]*$/.test(lines[i + 1])) {
      flushPara(); flushList();
      const cells = (row) => row.trim().replace(/^\||\|$/g, "").split("|").map((c) => inline(c.trim()));
      let html = `<table><thead><tr>${cells(l).map((c) => `<th>${c}</th>`).join("")}</tr></thead><tbody>`;
      i += 2;
      while (i < lines.length && /^\s*\|.*\|\s*$/.test(lines[i])) html += `<tr>${cells(lines[i++]).map((c) => `<td>${c}</td>`).join("")}</tr>`;
      i--;
      out.push(html + "</tbody></table>");
      continue;
    }
    if ((m = l.match(/^\s*(?:[-*+]|(\d+)[.)])\s+(.*)$/))) {
      flushPara();
      const tag = m[1] ? "ol" : "ul";
      if (!list || list.tag !== tag) { flushList(); list = {tag, items: []}; }
      list.items.push(m[2]);
      continue;
    }
    if (list && /^\s{2,}\S/.test(l)) { list.items[list.items.length - 1] += " " + l.trim(); continue; }
    flushList();
    para.push(l);
  }
  flushPara(); flushList();
  return out.join("");
}
function markdown(text) {
  let html = "", rest = text;
  for (;;) {
    const m = rest.match(/(^|\n)(`{3,}|~{3,})([^\n]*)\n/);
    if (!m) { html += blocks(rest); break; }
    html += blocks(rest.slice(0, m.index));
    rest = rest.slice(m.index + m[0].length);
    const end = rest.match(new RegExp("(^|\\n)" + m[2][0] + "{" + m[2].length + ",}[ \\t]*(\\n|$)"));
    if (!end) { html += codeBlock(m[3].trim(), rest); break; }         // still streaming
    html += codeBlock(m[3].trim(), rest.slice(0, end.index));
    rest = rest.slice(end.index + end[0].length);
  }
  return html;
}

// ------------------------------------------------------------------ Chat
// The sampling shown until the user changes it is the model card's thinking set. Untouched, the page sends NO sampling
// fields: the server picks the card's set for the request's thinking state (thinking 1.0 / 0.95 / 20, not thinking
// 0.7 / 0.8 / 20 with a presence penalty). Before 0.1.45 the page sent 0.6 itself; a stored 0.6 with the other two
// values untouched counts as "not set" too.
const DEFAULTS = {thinking: "high", temperature: 1.0, top_p: 0.95, top_k: 20, max: "", seed: "", show: true, esp: true, mcp: true};
const OLD_DEFAULT_TEMPERATURE = 0.6;
function samplingUntouched(s) {
  const t = +s.temperature;
  return (t === DEFAULTS.temperature || t === OLD_DEFAULT_TEMPERATURE) && +s.top_p === DEFAULTS.top_p && +s.top_k === DEFAULTS.top_k;
}
let settings = {...DEFAULTS, ...store.get("sampling", {})};
if (samplingUntouched(settings)) settings.temperature = DEFAULTS.temperature;
let messages = store.get("chat", []);
let webSessionId = store.get("webSessionId", null);
let attachments = [];                 // {name, url}
let busy = null;                      // {controller, msg, taskId}
let agentAvailable = false;           // /v1/agent/health answered
let agentMode = store.get("agent", true) !== false;
let agentSessions = [];
const launchParams = new URLSearchParams(location.search);
let linkedSession = launchParams.get("session");
const linkedMessage = launchParams.get("message");

function clearSourceLink() {
  const url = new URL(location.href);
  if (!url.searchParams.has("session")) return;
  linkedSession = null;
  for (const name of ["session", "message", "q"]) url.searchParams.delete(name);
  history.replaceState(null, "", url);
}

function saveChat() {
  store.set("chat", messages.map((m) => ({...m, images: (m.images || []).map((i) => ({name: i.name})),
                                           files: (m.files || []).map((f) => ({name: f.name}))})));
}
function timeStr(t) { return new Date(t).toLocaleTimeString([], {hour: "2-digit", minute: "2-digit"}); }

function msgEl(m, i) {
  const el = document.createElement("div");
  el.className = `st-msg st-msg--${m.role}`;
  el.dataset.i = i;
  if (m.role === "user") {
    if (m.files && m.files.length) {
      const wrap = document.createElement("div");
      wrap.className = "msg-images";
      for (const f of m.files) {
        const c = document.createElement("span");
        c.className = "chip";
        c.innerHTML = icon("attach", "st-icon st-icon--sm");
        c.append(f.name);
        wrap.appendChild(c);
      }
      el.appendChild(wrap);
    }
    if (m.images && m.images.length) {
      const wrap = document.createElement("div");
      wrap.className = "msg-images";
      for (const im of m.images) {
        if (im.url) { const img = document.createElement("img"); img.src = im.url; img.alt = im.name || "image"; wrap.appendChild(img); }
        else { const c = document.createElement("span"); c.className = "chip"; c.innerHTML = icon("image", "st-icon st-icon--sm"); c.append(im.name || "image"); wrap.appendChild(c); }
      }
      el.appendChild(wrap);
    }
    const b = document.createElement("div");
    b.className = "st-bubble";
    b.textContent = m.text;
    el.appendChild(b);
    const meta = document.createElement("div");
    meta.className = "st-msg__meta";
    meta.textContent = `You · ${timeStr(m.time)}`;
    el.appendChild(meta);
  } else {
    el.innerHTML = `<details class="st-collapse think" hidden><summary>${icon("thinking", "st-icon st-icon--sm")}<span class="think-title"></span>` +
      `${icon("chevron", "st-icon st-icon--sm st-chev")}</summary><div class="st-collapse__body thinking"></div></details>` +
      `<div class="st-bubble"></div><div class="st-msg__meta"><span class="meta-text"></span>` +
      `<button class="st-btn st-btn--icon" data-msg-copy aria-label="Copy the answer" title="Copy">${icon("copy")}</button></div>`;
    updateAssistant(el, m, false);
  }
  return el;
}
// One MCP tool call in the answer: a compact block (name, state, a one-line preview) that opens to the arguments and
// the result as the model read it.  Its body is built only while open: a result can be 20,000 characters.
const TOOL_STATE = {writing: ["st-badge--reading", "Writing"], running: ["st-badge--generating", "Running"], done: ["", "Done"],
                    error: ["st-badge--error", "Error"], denied: ["st-badge--error", "Denied"],
                    approval: ["st-badge--queued", "Approval"], skipped: ["st-badge--queued", "Not run"]};
function toolHtml(t, k) {
  const [cls, label] = TOOL_STATE[t.state] || ["", t.state];
  const args = t.arguments == null ? "" : JSON.stringify(t.arguments, null, 2);
  const preview = t.result != null ? t.result : args.replace(/\s+/g, " ");
  let body = "";
  if (t.open) {
    body = `<div class="tool-call__label">Arguments</div><pre class="tool-call__pre">${esc(args || "(being written)")}</pre>`;
    if (t.result != null) {
      body += `<div class="tool-call__label">${t.ok ? "Result" : "Error"}${t.chars ? ` �� ${fmt(t.chars)} characters` : ""}` +
              `${t.truncated ? ", cut for the model" : ""}</div><pre class="tool-call__pre">${esc(t.result)}</pre>`;
    }
  }
  let approval = "";
  if (t.state === "approval" && t.approval) {
    approval = `<div class="tool-approval" data-approval="${esc(t.approval.id)}" data-task="${esc(t.approval.task || "")}">` +
      `<span class="small">Needs approval</span>` +
      `<select data-approval-scope aria-label="Approval scope"><option value="once">Once</option>` +
      `<option value="session">This chat</option><option value="always">Always</option></select>` +
      `<button type="button" class="st-btn st-btn--primary" data-approve>Approve</button>` +
      `<button type="button" class="st-btn st-btn--secondary" data-deny>Deny</button></div>`;
  }
  return `<details class="st-collapse tool-call" data-tool="${k}" data-state="${esc(t.state)}"${t.open || t.state === "approval" ? " open" : ""}>` +
    `<summary>${icon("tool", "st-icon st-icon--sm")}<span class="tool-call__name" title="${esc(t.name || "")}">${esc(t.tool || t.name || "tool")}</span>` +
    (t.server ? `<span class="muted small">${esc(t.server)}</span>` : "") +
    `<span class="tool-call__preview muted">${esc(preview.slice(0, 200))}</span>` +
    `<span class="st-badge ${cls}">${esc(label)}</span>${t.ms != null && t.state !== "skipped" ? `<span class="muted small">${fmt(t.ms / 1000, 1)} s</span>` : ""}` +
    `${icon("chevron", "st-icon st-icon--sm st-chev")}</summary><div class="st-collapse__body">${body}</div></details>${approval}`;
}
// the answer's text with the tool blocks where the model called them
function answerHtml(m) {
  if (!m.tools || !m.tools.length) return markdown(m.text || "");
  let html = "", pos = 0;
  m.tools.forEach((t, k) => {
    const at = Math.min(Math.max(t.at || 0, pos), m.text.length);
    if (at > pos) html += markdown(m.text.slice(pos, at));
    pos = at;
    html += toolHtml(t, k);
  });
  return html + markdown(m.text.slice(pos));
}
// a tool event from the stream (the `strata_mcp` field of a chunk)
function onTool(m, x) {
  if (x.event === "limit") { m.limit = x.max_rounds; return; }
  m.tools = m.tools || [];
  let t = m.tools.find((y) => y.id === x.id);
  if (!t) { t = {id: x.id, name: x.name, at: m.text.length, rat: m.reasoning.length, state: "writing"}; m.tools.push(t); }
  if (x.event === "call") {
    Object.assign(t, {name: x.name, server: x.server, tool: x.tool, arguments: x.arguments, round: x.round, state: "running"});
  } else if (x.event === "result") {
    Object.assign(t, {result: x.text, ok: x.ok, chars: x.chars, truncated: x.truncated, ms: x.ms,
                      state: x.skipped ? "skipped" : x.ok ? "done" : "error"});
  }
}
function updateAssistant(el, m, streaming) {
  const det = el.querySelector("details.think");
  if (m.reasoning) {
    det.hidden = false;
    const thinkingNow = streaming && !m.text;
    el.querySelector(".think-title").textContent = thinkingNow ? "Thinking…" :
      m.thinkSecs != null ? `Thought for ${fmt(m.thinkSecs, 1)} s` : "Thoughts";
    const body = el.querySelector(".thinking");
    if (det.open || thinkingNow) body.textContent = m.reasoning;
    else body.dataset.pending = "1";
    // open while it streams (if wanted), closed once the answer starts - unless the user toggled it themselves
    if (thinkingNow && settings.show && !det.dataset.touched && !det.open) { det._auto = true; det.open = true; }
    if (!thinkingNow && det.open && !det.dataset.touched) { det._auto = true; det.open = false; }
  }
  const bubble = el.querySelector(".st-bubble");
  if (m.error) {
    bubble.innerHTML = `<div class="msg-error"></div>`;
    bubble.firstChild.textContent = m.error;
  } else if (!m.text && streaming && !(m.tools && m.tools.length)) {
    bubble.innerHTML = m.reasoning ? `<span class="muted cursor">Writing</span>` : `<span class="cursor"></span>`;
  } else {
    bubble.innerHTML = answerHtml(m);
    if (streaming) bubble.classList.add("cursor"); else bubble.classList.remove("cursor");
    hydrateLocalImages(bubble);
  }
  el.querySelector(".meta-text").textContent = m.meta || (streaming ? "" : m.stopped ? "Stopped" : "");
  el.querySelector("[data-msg-copy]").hidden = streaming || !m.text;
}
function renderChat() {
  const chat = $("chat");
  chat.querySelectorAll(".st-msg").forEach((e) => e.remove());
  $("chat-empty").hidden = messages.length > 0;
  messages.forEach((m, i) => chat.appendChild(msgEl(m, i)));
  scrollDown(true);
}
function nearBottom() { const s = $("chat-scroll"); return s.scrollHeight - s.scrollTop - s.clientHeight < 120; }
function scrollDown(force) { const s = $("chat-scroll"); if (force || nearBottom()) s.scrollTop = s.scrollHeight; }

const artifactViewer = $("artifact-viewer");
let artifactRequest;
$("artifact-close").onclick = () => artifactViewer.close();
artifactViewer.addEventListener("close", () => {
  if (artifactViewer.open) return;
  artifactRequest?.abort();
  $("artifact-frame").removeAttribute("srcdoc");
});
async function openArtifact(button) {
  artifactRequest?.abort();
  const request = artifactRequest = new AbortController();
  const frame = $("artifact-frame"), status = $("artifact-status");
  frame.hidden = true;
  frame.removeAttribute("srcdoc");
  $("artifact-title").textContent = button.querySelector("span").textContent;
  status.textContent = "正在打开文档…";
  status.hidden = false;
  artifactViewer.showModal();
  try {
    const response = await attachmentRequest(button.dataset.artifactPath, {signal: request.signal});
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const html = await response.text();
    if (request.signal.aborted || !artifactViewer.open) return;
    frame.srcdoc = html;
    frame.hidden = false;
    status.hidden = true;
  } catch (e) {
    if (!request.signal.aborted) status.textContent = "无法打开文档：" + e.message;
  }
}
async function downloadOutput(button) {
  button.disabled = true;
  try {
    const path = button.dataset.downloadPath;
    const response = await attachmentRequest(path);
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const url = URL.createObjectURL(await response.blob());
    const link = document.createElement("a");
    link.href = url;
    link.download = path.split("/").pop();
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 60000);
  } catch (e) {
    toast("error", "无法下载文件", e.message);
  } finally {
    button.disabled = false;
  }
}

$("chat").addEventListener("click", (e) => {
  const doc = e.target.closest("[data-artifact-path]");
  if (doc) { void openArtifact(doc); return; }
  const download = e.target.closest("[data-download-path]");
  if (download) { void downloadOutput(download); return; }
  const cc = e.target.closest("[data-code-copy]");
  if (cc) { copyText(cc.closest(".st-code").querySelector("pre").textContent, cc); return; }
  const mc = e.target.closest("[data-msg-copy]");
  if (mc) { const i = +mc.closest(".st-msg").dataset.i; copyText(messages[i].text, mc); return; }
  const ab = e.target.closest("[data-approve],[data-deny]");
  if (ab) { e.preventDefault(); void approveTool(ab); return; }
  // a tool block: its open state lives in the message (the answer is rebuilt while it streams), so the click sets it
  const sum = e.target.closest(".tool-call > summary");
  if (sum) {
    e.preventDefault();
    const el = sum.closest(".st-msg"), m = messages[+el.dataset.i], t = m && m.tools && m.tools[+sum.parentElement.dataset.tool];
    if (!t) return;
    t.open = !t.open;
    updateAssistant(el, m, !!busy && busy.msg === m);
  }
});
$("chat").addEventListener("toggle", (e) => {
  const d = e.target;
  if (d.tagName !== "DETAILS" || !d.classList.contains("think")) return;
  if (d._auto) { d._auto = false; return; }          // our own open/close, not the user's
  d.dataset.touched = "1";
  const body = d.querySelector(".thinking");
  if (d.open && body.dataset.pending) { body.textContent = messages[+d.closest(".st-msg").dataset.i].reasoning; delete body.dataset.pending; }
}, true);

function apiMessages() {
  const out = [];
  for (const m of messages) {
    if (m.role === "user") {
      const imgs = (m.images || []).filter((i) => i.url);
      const text = userText(m);
      out.push({role: "user", content: imgs.length ? [{type: "text", text},
        ...imgs.map((i) => ({type: "image_url", image_url: {url: i.url}}))] : text});
    } else if (!(busy && busy.msg === m)) {            // the answer being asked for now is not history yet
      out.push(...assistantMessages(m));
    }
  }
  return out;
}
// An answer that used MCP tools goes back as the model wrote it: per round the text before the calls, the calls and
// their results (as the model read them), then the rest - so the next question can build on what the tools found.
function assistantMessages(m) {
  const ran = (m.tools || []).filter((t) => t.round != null && t.result != null && t.state !== "skipped");
  // #1392: a turn with no answer text (only reasoning, a stop before the first content token, or an error) still goes
  // back as an assistant turn, so the history keeps alternating and a reasoning model sees that it already answered.
  // The server leaves such a turn out of the prompt itself (serve/frontend.py, #843); reasoning_content rides along.
  if (!ran.length) {
    const msg = {role: "assistant", content: m.text || ""};
    if (!m.text && m.reasoning) msg.reasoning_content = m.reasoning;
    return [msg];
  }
  const out = [];
  let pos = 0;
  for (const r of [...new Set(ran.map((t) => t.round))]) {
    const calls = ran.filter((t) => t.round === r);
    const at = Math.min(Math.max(pos, calls[0].at || 0), m.text.length);
    out.push({role: "assistant", content: m.text.slice(pos, at).trim(),
              tool_calls: calls.map((t) => ({id: t.id, type: "function", function: {name: t.name, arguments: JSON.stringify(t.arguments || {})}}))});
    for (const t of calls) out.push({role: "tool", tool_call_id: t.id, content: t.result});
    pos = at;
  }
  const rest = m.text.slice(pos).trim();
  if (rest) out.push({role: "assistant", content: rest});
  return out;
}

function setBusy(on) {
  $("stop-btn").hidden = !on;
  $("send-btn").disabled = on;
  $("composer-hint").textContent = on ? "" : "Shift+Enter: new line";
  renderMessageMode();
}

// ------------------------------------------------------------------ agent chat
function parseSse(raw) {
  let event = "", data = "";
  for (const line of raw.split("\n")) {
    if (line.startsWith("event:")) event = line.slice(6).trim();
    else if (line.startsWith("data:")) data += line.slice(5).trim();
  }
  if (!data) return null;
  try { const j = JSON.parse(data); if (!j.type) j.type = event; return j; } catch (e) { return null; }
}
function agentTool(m, id, patch) {
  m.tools = m.tools || [];
  let t = m.tools.find((x) => x.id === id);
  if (!t) { t = {id, name: patch.name || "tool", at: m.text.length, rat: m.reasoning.length, state: "running"}; m.tools.push(t); }
  Object.assign(t, patch);
  return t;
}
function applyAgentEvent(m, evt, taskId) {
  const d = evt.data || {};
  switch (evt.type) {
    case "token": {
      const lastTool = m.tools && m.tools.length ? m.tools[m.tools.length - 1] : null;
      if (d.reasoning) {
        if (lastTool && m.reasoning && lastTool.rat === m.reasoning.length) m.reasoning += "\n\n";
        m.reasoning += d.reasoning;
      }
      if (d.content) {
        if (lastTool && m.text && lastTool.at === m.text.length) m.text += "\n\n";
        m.text += d.content;
      }
      break;
    }
    case "step.started": m.meta = "Agent working…"; break;
    case "tool.requested":
      agentTool(m, d.tool_call_id, {name: d.name, arguments: d.arguments, state: "running"});
      break;
    case "approval.required":
      agentTool(m, d.tool_call_id, {name: d.name, arguments: d.arguments, state: "approval",
        approval: {id: d.tool_call_id, task: evt.task_id || taskId, timeout: d.timeout_s}});
      break;
    case "approval.resolved": {
      const t = (m.tools || []).find((x) => x.id === d.tool_call_id);
      if (t) {
        t.approval = null;
        if (d.decision === "approve") t.state = "running";
        else { t.state = "denied"; t.result = "Denied"; }
      }
      break;
    }
    case "tool.result": {
      const t = agentTool(m, d.tool_call_id, {name: d.name});
      t.result = typeof d.result === "string" ? d.result : JSON.stringify(d.result, null, 2);
      t.ok = d.status === "ok";
      t.state = d.status === "ok" ? "done" : d.status === "denied" ? "denied" : "error";
      t.chars = t.result ? t.result.length : 0;
      break;
    }
    case "task.status":
      if (d.status === "waiting_approval") m.meta = "Waiting for approval";
      else if (d.status === "running") m.meta = "Agent working…";
      break;
    case "task.done":
      if (d.usage && d.usage.completion_tokens) m.meta = `${fmt(d.usage.completion_tokens)} tokens · Agent`;
      break;
    case "task.failed":
    case "error":
      m.error = d.error || "The agent stopped.";
      break;
    case "task.cancelled":
      m.stopped = true;
      break;
  }
}
async function approveTool(btn) {
  const box = btn.closest(".tool-approval");
  if (!box) return;
  const id = box.dataset.approval;
  const taskId = box.dataset.task || (busy && busy.taskId);
  if (!id || !taskId) return;
  const decision = btn.hasAttribute("data-approve") ? "approve" : "deny";
  const scope = (box.querySelector("[data-approval-scope]") || {}).value || "once";
  btn.disabled = true;
  try {
    const r = await fetch(`v1/agent/tasks/${encodeURIComponent(taskId)}/approve`, {
      method: "POST", headers: headers(true),
      body: JSON.stringify({tool_call_id: id, decision, scope})
    });
    if (!r.ok) throw new Error((await r.json()).error?.message || `HTTP ${r.status}`);
  } catch (e) {
    btn.disabled = false;
    toast("error", "Approval failed", e.message || String(e), 6000);
    return;
  }
  const msgEl = box.closest(".st-msg");
  const m = msgEl && messages[+msgEl.dataset.i];
  const t = m && (m.tools || []).find((x) => x.approval && x.approval.id === id);
  if (t) {
    t.approval = null;
    t.state = decision === "approve" ? "running" : "denied";
    if (decision === "deny") t.result = "Denied";
    updateAssistant(msgEl, m, !!busy && busy.msg === m);
  }
}
async function hydrateAgentResult(taskId, m) {
  try {
    const r = await fetch(`v1/agent/tasks/${encodeURIComponent(taskId)}/messages`, {headers: headers()});
    if (!r.ok) return;
    const data = await r.json();
    const last = [...(data.messages || [])].reverse().find((x) => x.role === "assistant");
    if (last) {
      if (last.content) m.text = last.content;
      if (last.reasoning) m.reasoning = last.reasoning;
    }
  } catch (e) { /* live tokens are already on screen */ }
}
async function sendAgent(userMessage, m, el, controller) {
  let frame = 0, taskId = null;
  const paint = () => { frame = 0; updateAssistant(el, m, true); scrollDown(); };
  try {
    const payload = {content: userText(userMessage), model: health.model,
      client_request_id: `web-${Date.now()}-${Math.random().toString(36).slice(2)}`};
    if (webSessionId) payload.session_id = webSessionId;
    let r = await fetch("v1/agent/tasks", {method: "POST", headers: headers(true),
      body: JSON.stringify(payload), signal: controller.signal});
    if (r.status === 404 && payload.session_id) {
      webSessionId = null;
      store.set("webSessionId", null);
      delete payload.session_id;
      r = await fetch("v1/agent/tasks", {method: "POST", headers: headers(true),
        body: JSON.stringify(payload), signal: controller.signal});
    }
    if (!r.ok) {
      let msg = `HTTP ${r.status}`;
      try { msg = (await r.json()).error.message || msg; } catch (e) { /* not json */ }
      throw new Error(msg);
    }
    const started = await r.json();
    taskId = started.task_id;
    if (busy) busy.taskId = taskId;
    if (started.session_id) {
      webSessionId = started.session_id;
      store.set("webSessionId", webSessionId);
    }
    m.meta = "Agent working…";
    const er = await fetch(`v1/agent/tasks/${encodeURIComponent(taskId)}/events`, {
      headers: headers(), signal: controller.signal
    });
    if (!er.ok) throw new Error((await er.json()).error?.message || `HTTP ${er.status}`);
    const reader = er.body.getReader(), dec = new TextDecoder();
    let buf = "";
    for (;;) {
      const {value, done} = await reader.read();
      if (done) break;
      buf += dec.decode(value, {stream: true});
      let cut;
      while ((cut = buf.indexOf("\n\n")) >= 0) {
        const raw = buf.slice(0, cut);
        buf = buf.slice(cut + 2);
        const evt = parseSse(raw);
        if (!evt) continue;
        applyAgentEvent(m, evt, taskId);
        if (!frame) frame = requestAnimationFrame(paint);
      }
    }
  } catch (e) {
    if (e.name === "AbortError") m.stopped = true;
    else { m.error = e.message || String(e); toast("error", "The agent failed", m.error, 7000); }
  }
  if (taskId) {
    if (m.stopped) {
      try { await fetch(`v1/agent/tasks/${encodeURIComponent(taskId)}/cancel`, {method: "POST", headers: headers(true)}); } catch (e) { /* already stopped */ }
    } else if (!m.error) {
      await hydrateAgentResult(taskId, m);
    }
  }
  for (const t of m.tools || []) {
    if (t.state === "writing" || t.state === "running" || t.state === "approval")
      t.state = t.result != null ? (t.ok ? "done" : "error") : "skipped";
  }
  const ran = (m.tools || []).filter((t) => ["done", "error", "denied"].includes(t.state)).length;
  m.meta = m.stopped ? "Stopped" : ran ? `Agent · ${ran} tool call${ran > 1 ? "s" : ""}` : "Agent";
  busy = null;
  setBusy(false);
  if (frame) cancelAnimationFrame(frame);
  updateAssistant(el, m, false);
  saveChat();
  if ($("sessions-drawer").dataset.open === "true") void loadAgentSessions();
  scrollDown();
}
function agentUnavailableReason() {
  if (!agentAvailable) return "Agent service unavailable";
  if (attachments.some((a) => a.kind !== "file")) return "Pictures use Chat";
  return "";
}
function renderMessageMode() {
  const reason = agentUnavailableReason();
  const useAgent = busy ? busy.useAgent : agentMode && !reason;
  const chat = $("mode-chat"), agent = $("mode-agent");
  chat.checked = !useAgent;
  agent.checked = useAgent;
  chat.disabled = !!busy;
  agent.disabled = !!busy || !!reason;
  agent.parentElement.title = reason || "Use tools, memory and approvals";
}
async function loadAgentHealth() {
  let needsKey = false;
  try {
    const r = await fetch("v1/agent/health", {headers: headers()});
    agentAvailable = r.ok;
    needsKey = r.status === 401 || r.status === 403;
  } catch (e) {
    agentAvailable = false;
  }
  renderMessageMode();
  if (linkedSession && !busy) {
    if (needsKey) {
      showTab("about");
      $("api-key").focus();
      toast("info", "Open the original chat", "Enter the API key for this server.");
    } else if (agentAvailable) {
      showTab("chat");
      await loadAgentSession(linkedSession, false, linkedMessage);
    } else {
      toast("error", "Could not open the chat", "The agent service is unavailable.");
    }
    return;
  }
  if (agentAvailable && agentMode && webSessionId && !busy) await loadAgentSession(webSessionId, true);
}
function renderSessionList(query = "") {
  const list = $("sessions-list");
  const q = String(query || "").trim().toLowerCase();
  const rows = agentSessions.filter((s) => !q || String(s.title || "").toLowerCase().includes(q));
  if (!rows.length) {
    list.innerHTML = `<p class="muted small">${agentSessions.length ? "No matching chats." : "No chats yet."}</p>`;
    return;
  }
  list.innerHTML = rows.map((s) => {
    const title = s.title || "Untitled chat";
    const when = s.updated_at ? new Date(s.updated_at).toLocaleString([], {month: "short", day: "numeric", hour: "2-digit", minute: "2-digit"}) : "";
    return `<button type="button" class="st-btn st-btn--secondary session-item" data-session="${esc(s.id)}"${s.id === webSessionId ? ' data-current="true"' : ""}>` +
      `<strong>${esc(title)}</strong><span>${esc(when)}</span></button>`;
  }).join("");
}
async function loadAgentSessions() {
  const list = $("sessions-list");
  try {
    const r = await fetch("v1/agent/sessions?limit=50", {headers: headers()});
    if (!r.ok) throw new Error((await r.json()).error?.message || `HTTP ${r.status}`);
    const data = await r.json();
    agentSessions = data.sessions || [];
    renderSessionList($("sessions-search").value);
  } catch (e) {
    list.innerHTML = `<p class="muted small">Could not load chats: ${esc(e.message || String(e))}</p>`;
  }
}
async function loadAgentSession(id, silent = false, messageId = null) {
  const previousCount = messages.length;
  const outdated = () => silent && (!agentMode || busy || webSessionId !== id || messages.length !== previousCount);
  try {
    const r = await fetch(`v1/agent/sessions/${encodeURIComponent(id)}`, {headers: headers()});
    if (outdated()) return;
    if ((r.status === 401 || r.status === 403) && linkedSession === id) {
      showTab("about");
      $("api-key").focus();
      toast("info", "Open the original chat", "Enter the API key for this server.");
      return;
    }
    if (r.status === 404) {
      if (linkedSession === id) linkedSession = null;
      if (webSessionId === id) {
        webSessionId = null;
        store.set("webSessionId", null);
      }
      if (!silent) toast("error", "Chat not found", "This conversation is no longer available.");
      return;
    }
    if (!r.ok) throw new Error((await r.json()).error?.message || `HTTP ${r.status}`);
    const data = await r.json();
    if (outdated()) return;
    if (linkedSession === id) linkedSession = null;
    messages = (data.messages || []).filter((m) => m.role === "user" || m.role === "assistant").map((m) => ({
      id: m.id,
      role: m.role,
      text: m.content || "",
      reasoning: m.reasoning || "",
      time: Date.parse(m.created_at) || Date.now()
    }));
    webSessionId = id;
    store.set("webSessionId", webSessionId);
    saveChat();
    renderChat();
    if (messageId) {
      const index = messages.findIndex((m) => m.id === messageId);
      if (index >= 0) $("chat").querySelector(`[data-i="${index}"]`)?.scrollIntoView({block: "center"});
      else toast("info", "Original chat opened", "The cited message is outside the current version of this chat.");
    }
  } catch (e) {
    if (!silent) toast("error", "Could not open the chat", e.message || String(e), 6000);
  }
}
function openSessions(open) {
  if (open) openDrawer(false);
  $("sessions-drawer").dataset.open = String(open);
  $("sessions-drawer").setAttribute("aria-hidden", String(!open));
  $("scrim").hidden = !open && $("drawer").dataset.open !== "true";
  if (open) {
    $("sessions-search").value = "";
    void loadAgentSessions();
    $("sessions-search").focus();
  }
}

const pendingWebImports = new WeakMap();

async function saveWebTurn(userMessage, assistantMessage, completed) {
  if (!assistantMessage || !assistantMessage.text || assistantMessage.error) return;
  const conversation = messages;
  const payload = {
    title: String(userMessage.text || "").slice(0, 80),
    turn_id: userMessage.webTurnId,
    completed,
    user: userText(userMessage),
    assistant: assistantMessage.text,
    reasoning: assistantMessage.reasoning || ""
  };
  const previous = pendingWebImports.get(conversation) || Promise.resolve(webSessionId);
  const pending = previous.then(async sessionId => {
    try {
      const r = await fetch("v1/agent/sessions/import", {
        method: "POST", headers: headers(true), body: JSON.stringify({...payload, session_id: sessionId || undefined})
      });
      if (r.ok) {
        const data = await r.json();
        sessionId = data.session_id || sessionId;
        if (sessionId && messages === conversation) {
          webSessionId = sessionId;
          store.set("webSessionId", sessionId);
        }
      }
    } catch (e) {
      console.warn("could not save web chat session", e);
    }
    return sessionId;
  });
  pendingWebImports.set(conversation, pending);
  try {
    await pending;
  } finally {
    if (pendingWebImports.get(conversation) === pending) pendingWebImports.delete(conversation);
  }
}

async function send() {
  const text = $("input").value.trim();
  if ((!text && !attachments.length) || busy) return;
  const useAgent = agentMode && !agentUnavailableReason();
  const userMessage = {role: "user", text, images: attachments.filter((a) => a.kind !== "file"),
                       files: attachments.filter((a) => a.kind === "file"), time: Date.now()};
  if (!useAgent) userMessage.webTurnId = `web-${Date.now()}-${Math.random().toString(36).slice(2)}`;
  messages.push(userMessage);
  attachments = [];
  renderAttachments();
  $("input").value = "";
  autosize();
  const m = {role: "assistant", text: "", reasoning: "", time: Date.now()};
  messages.push(m);
  renderChat();
  const el = $("chat").lastElementChild;
  const controller = new AbortController();
  busy = {controller, msg: m, useAgent};
  setBusy(true);

  if (useAgent) {
    await sendAgent(userMessage, m, el, controller);
    return;
  }
  if (agentAvailable && agentMode && userMessage.images.length)
    toast("info", "Pictures use plain chat", "Agent mode is skipped for this message.", 4000);

  const body = {model: health.model, messages: apiMessages(), stream: true, strata_web_turn_status: true,
                reasoning_effort: settings.thinking};
  if (!(settings.temperature > 0)) {
    body.temperature = 0;
  } else if (!samplingUntouched(settings)) {
    Object.assign(body, {temperature: +settings.temperature, top_p: +settings.top_p, top_k: +settings.top_k});
  }
  if (settings.seed) body.seed = +settings.seed;
  if (settings.max) body.max_tokens = +settings.max;
  if (projectionLoaded()) body.experimental_speed_projection = !!settings.esp;
  if (settings.mcp !== false && mcpInfo.tools > 0) body.strata_mcp = true;   // this server may run MCP tools for it

  let firstAt = null, thinkStart = null, usage = null, frame = 0;
  let sawFinish = false, confirmedStop = false, sawDone = false, invalidStream = false;
  const paint = () => { frame = 0; updateAssistant(el, m, true); scrollDown(); };
  try {
    const r = await fetch("v1/chat/completions", {method: "POST", headers: headers(true), body: JSON.stringify(body),
                                                   signal: controller.signal});
    if (!r.ok) {
      let msg = `HTTP ${r.status}`;
      try { msg = (await r.json()).error.message || msg; } catch (e) { /* not json */ }
      if (r.status === 401) msg = "This server needs an API key: add it under About > Settings.";
      throw new Error(msg);
    }
    const reader = r.body.getReader(), dec = new TextDecoder();
    let buf = "";
    for (;;) {
      const {value, done} = await reader.read();
      if (done) break;
      buf += dec.decode(value, {stream: true});
      let nl;
      while ((nl = buf.indexOf("\n")) >= 0) {
        const line = buf.slice(0, nl).trim();
        buf = buf.slice(nl + 1);
        if (!line.startsWith("data:")) continue;              // ": keep-alive" comments while a long prompt is read
        const data = line.slice(5).trim();
        if (data === "[DONE]") { sawDone = true; continue; }
        if (sawDone) invalidStream = true;
        let j;
        try { j = JSON.parse(data); } catch (e) { invalidStream = true; continue; }
        if (j.error) throw new Error(j.error.message || "the engine reported an error");
        if (j.usage) usage = j.usage;
        if (j.strata_mcp) onTool(m, j.strata_mcp);
        const choice = j.choices && j.choices[0];
        if (sawFinish && (choice || j.strata_mcp)) invalidStream = true;
        if (choice && choice.finish_reason != null) {
          sawFinish = true;
          confirmedStop = choice.finish_reason === "stop" && j.strata_turn_complete === true;
        }
        const d = (choice && choice.delta) || {};
        const lastTool = m.tools && m.tools.length ? m.tools[m.tools.length - 1] : null;   // a new round after a tool
        if (d.reasoning_content) {
          if (!firstAt) firstAt = performance.now();
          if (!thinkStart) thinkStart = performance.now();
          if (lastTool && m.reasoning && lastTool.rat === m.reasoning.length) m.reasoning += "\n\n";
          m.reasoning += d.reasoning_content;
        }
        if (d.content) {
          if (!firstAt) firstAt = performance.now();
          if (thinkStart && m.thinkSecs == null) m.thinkSecs = (performance.now() - thinkStart) / 1000;
          if (lastTool && m.text && lastTool.at === m.text.length) m.text += "\n\n";
          m.text += d.content;
        }
        if (!frame) frame = requestAnimationFrame(paint);
      }
    }
  } catch (e) {
    if (e.name === "AbortError") m.stopped = true;
    else { m.error = e.message || String(e); toast("error", "The request failed", m.error, 6000); }
  }
  if (thinkStart && m.thinkSecs == null) m.thinkSecs = (performance.now() - thinkStart) / 1000;
  const n = usage ? usage.completion_tokens : null;
  if (n && firstAt) {
    const secs = (performance.now() - firstAt) / 1000;
    m.meta = `${fmt(n)} tokens${secs > 0.25 ? ` · ${fmt(n / secs, 1)} tok/s` : ""}${m.stopped ? " · stopped" : ""}` +
             (projectionLoaded() ? (settings.esp ? " · projection on" : " · projection off") : "");
  } else if (m.stopped) {
    m.meta = "Stopped";
  }
  for (const t of m.tools || []) if (t.state === "writing" || t.state === "running") { t.state = "skipped"; t.ms = null; }
  const ran = (m.tools || []).filter((t) => t.state === "done" || t.state === "error").length;
  if (ran) m.meta = `${m.meta ? `${m.meta} · ` : ""}${ran} tool call${ran > 1 ? "s" : ""}`;
  if (m.limit) m.meta = `${m.meta || ""} · stopped at the limit of ${m.limit} tool rounds (mcp.max_rounds)`;
  busy = null;
  setBusy(false);
  if (frame) cancelAnimationFrame(frame);
  updateAssistant(el, m, false);
  saveChat();
  saveWebTurn(userMessage, m, confirmedStop && sawDone && !invalidStream &&
    !controller.signal.aborted && !m.stopped && !m.error && !m.limit);
  scrollDown();
}

$("composer").onsubmit = (e) => { e.preventDefault(); send(); };
$("stop-btn").onclick = () => {
  if (!busy) return;
  if (busy.taskId) {
    fetch(`v1/agent/tasks/${encodeURIComponent(busy.taskId)}/cancel`, {method: "POST", headers: headers(true)}).catch(() => {});
  }
  busy.controller.abort();
};
$("input").addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); send(); }
});
function autosize() { const t = $("input"); t.style.height = "auto"; t.style.height = `${Math.min(t.scrollHeight, innerHeight * 0.4)}px`; }
$("input").addEventListener("input", autosize);

$("new-btn").onclick = () => {
  if (busy) { toast("warn", "Still writing", "Stop the answer first."); return; }
  if (!messages.length && !webSessionId && !linkedSession) return;
  clearSourceLink();
  const backup = messages, backupSession = webSessionId;
  messages = [];
  webSessionId = null;
  store.set("webSessionId", null);
  saveChat();
  renderChat();
  toast("info", "New chat", "The last one was cleared.", 6000, {label: "Undo", run: () => {
    messages = backup;
    webSessionId = backupSession;
    store.set("webSessionId", webSessionId);
    saveChat();
    renderChat();
  }});
};
$("export-btn").onclick = () => {
  if (!messages.length) { toast("info", "Nothing to save yet"); return; }
  const tools = (m) => (m.tools || []).filter((t) => t.result != null).map((t) =>
    `<details><summary>Tool ${t.server ? `${t.server} / ` : ""}${t.tool || t.name}${t.ok ? "" : " (error)"}</summary>\n\n` +
    `\`\`\`json\n${JSON.stringify(t.arguments || {}, null, 2)}\n\`\`\`\n\n\`\`\`\n${t.result}\n\`\`\`\n\n</details>\n\n`).join("");
  const md = messages.map((m) => m.role === "user" ? `## You\n\n${m.text}\n` :
    `## ${health.model}\n\n${m.reasoning ? `<details><summary>Thinking</summary>\n\n${m.reasoning}\n\n</details>\n\n` : ""}${tools(m)}${m.text || m.error || ""}\n`).join("\n");
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([md], {type: "text/markdown"}));
  a.download = `strata-chat-${new Date().toISOString().slice(0, 16).replace(/[:T]/g, "-")}.md`;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 5000);
};

// pictures and text files: the attach button, dropping them on the chat, or pasting a picture (issue #30)
const TEXT_EXT = /\.(txt|md|markdown|rst|tex|py|pyi|ipynb|js|mjs|cjs|ts|tsx|jsx|vue|svelte|json|jsonl|csv|tsv|log|ya?ml|toml|ini|cfg|conf|env|xml|html?|css|scss|less|c|cc|cpp|cxx|h|hh|hpp|cu|cuh|rs|go|java|kt|kts|swift|rb|php|pl|lua|r|jl|scala|sql|sh|bash|zsh|fish|ps1|psm1|bat|cmd|diff|patch|gradle|cmake|mk|dockerfile|gitignore|proto|graphql)$/i;
const MAX_TEXT_FILE = 512 * 1024;
function isTextFile(f) {
  return f.type.startsWith("text/") || /json|xml|javascript|yaml|toml|x-sh|x-python/.test(f.type) ||
         TEXT_EXT.test(f.name) || /(^|[\\/])(makefile|dockerfile|readme|license)$/i.test(f.name);
}
function addFiles(files) {
  for (const f of files) {
    if (f.type.startsWith("image/")) {
      if (!health.images) { toast("warn", "Pictures are off", "This model was set up for text only."); continue; }
      if (f.size > 20e6) { toast("warn", "Picture too large", `${f.name} is over 20 MB.`); continue; }
      const r = new FileReader();
      r.onload = () => { attachments.push({kind: "image", name: f.name || "pasted image", url: r.result}); renderAttachments(); };
      r.readAsDataURL(f);
      continue;
    }
    if (!isTextFile(f)) { toast("warn", "Not a text file", `${f.name}: attach text files (code, notes, logs, data)${health.images ? " or pictures" : ""}.`); continue; }
    if (f.size > MAX_TEXT_FILE) { toast("warn", "File too large", `${f.name} is over 512 KB.`); continue; }
    const r = new FileReader();
    r.onload = () => {
      const text = String(r.result);
      if (text.includes("\u0000")) { toast("warn", "Not a text file", `${f.name} looks like a binary file.`); return; }
      attachments.push({kind: "file", name: f.name, text});
      renderAttachments();
    };
    r.readAsText(f);
  }
}
// a file's text in the message, fenced with more backticks than it contains itself
function fileBlock(f) {
  const longest = Math.max(2, ...(f.text.match(/`+/g) || []).map((s) => s.length));
  const fence = "`".repeat(longest + 1);
  return `File: ${f.name}\n${fence}\n${f.text}\n${fence}`;
}
function userText(m) {
  const files = (m.files || []).filter((f) => f.text != null);
  return [m.text, ...files.map(fileBlock)].filter((s) => s).join("\n\n");
}
function renderAttachments() {
  renderMessageMode();
  const box = $("attachments");
  box.hidden = !attachments.length;
  box.innerHTML = "";
  attachments.forEach((a, i) => {
    if (a.kind === "image" && a.url) {
      const wrap = document.createElement("span");
      wrap.className = "attach-thumb-wrap";
      const img = document.createElement("img");
      img.className = "attach-thumb";
      img.src = a.url;
      img.alt = a.name || "image";
      img.title = a.name || "image";
      const x = document.createElement("button");
      x.type = "button"; x.className = "st-btn st-btn--icon attach-thumb__remove"; x.setAttribute("aria-label", "Remove");
      x.innerHTML = icon("trash");
      x.onclick = (e) => { e.stopPropagation(); attachments.splice(i, 1); renderAttachments(); };
      wrap.append(img, x);
      box.appendChild(wrap);
      return;
    }
    const c = document.createElement("span");
    c.className = "chip";
    c.innerHTML = icon("attach", "st-icon st-icon--sm");
    c.append(a.name);
    const x = document.createElement("button");
    x.type = "button"; x.className = "st-btn st-btn--icon"; x.setAttribute("aria-label", "Remove");
    x.innerHTML = icon("trash");
    x.onclick = () => { attachments.splice(i, 1); renderAttachments(); };
    c.appendChild(x);
    box.appendChild(c);
  });
}
$("attach-btn").onclick = () => $("file").click();
// drop files on the chat or the message box
for (const id of ["chat", "composer"]) {
  const el = $(id);
  el.addEventListener("dragover", (e) => {
    if (![...(e.dataTransfer || {}).types || []].includes("Files")) return;
    e.preventDefault();
    $("composer").classList.add("dragging");
  });
  el.addEventListener("dragleave", () => $("composer").classList.remove("dragging"));
  el.addEventListener("drop", (e) => {
    $("composer").classList.remove("dragging");
    if (!e.dataTransfer || !e.dataTransfer.files.length) return;
    e.preventDefault();
    addFiles(e.dataTransfer.files);
    $("input").focus();
  });
}
$("file").onchange = () => { addFiles($("file").files); $("file").value = ""; };
$("input").addEventListener("paste", (e) => {
  if (!health.images) return;
  const files = [...(e.clipboardData || {}).files || []].filter((f) => f.type.startsWith("image/"));
  if (files.length) { e.preventDefault(); addFiles(files); }
});

// ------------------------------------------------------------------ the sampling drawer
function openDrawer(open) {
  if (open) openSessions(false);
  $("drawer").dataset.open = String(open);
  $("drawer").setAttribute("aria-hidden", String(!open));
  $("scrim").hidden = !open && $("sessions-drawer").dataset.open !== "true";
  if (open) { loadDrawer(); loadShared(); loadMcp(); }
}
function loadDrawer(s = settings) {
  for (const b of $("s-thinking").children) b.setAttribute("aria-checked", String(b.dataset.v === s.thinking));
  $("s-temp").value = s.temperature; $("s-topp").value = s.top_p; $("s-topk").value = s.top_k;
  $("s-max").value = s.max; $("s-seed").value = s.seed;
  $("s-show").setAttribute("aria-checked", String(!!s.show));
  $("s-esp").setAttribute("aria-checked", String(s.esp !== false));
  $("esp-row").hidden = !projectionLoaded();
  $("s-mcp").setAttribute("aria-checked", String(s.mcp !== false));
  $("s-share").setAttribute("aria-checked", String(sharedOn));
  outputs();
}
// "Use for other apps too": the server keeps these settings as every client's defaults (GET/POST /settings)
let sharedOn = false;
async function loadShared() {
  try {
    const r = await fetch("settings", {headers: headers()});
    if (r.ok) sharedOn = !!(await r.json()).shared;
  } catch (e) { /* an older server: the switch just stays off */ }
  $("s-share").setAttribute("aria-checked", String(sharedOn));
}
function sharedDefaults(s) {
  const d = {reasoning_effort: s.thinking};
  if (!(+s.temperature > 0)) d.temperature = 0;
  else if (!samplingUntouched(s)) Object.assign(d, {temperature: +s.temperature, top_p: +s.top_p, top_k: +s.top_k});
  if (s.seed) d.seed = +s.seed;
  if (s.max) d.max_tokens = +s.max;
  if (projectionLoaded()) d.experimental_speed_projection = s.esp !== false;
  return d;
}
async function saveShared(on, s) {
  const r = await fetch("settings", {method: "POST", headers: headers(true),
                                      body: JSON.stringify({defaults: on ? sharedDefaults(s) : null})});
  if (!r.ok) {
    let msg = `HTTP ${r.status}`;
    try { msg = (await r.json()).error.message || msg; } catch (e) { /* not json */ }
    throw new Error(msg);
  }
  sharedOn = !!(await r.json()).shared;
}
// the engine was started with the experimental-speed-projection control vector (INFO cvec=...)
function projectionLoaded() {
  const c = lastMetrics && lastMetrics.engine ? lastMetrics.engine.cvec : 0;
  return !!c && c !== "0";
}
function outputs() {
  const t = +$("s-temp").value;
  $("o-temp").textContent = t === 0 ? "0 · greedy" : t.toFixed(2);
  $("o-topp").textContent = (+$("s-topp").value).toFixed(2);
  $("o-topk").textContent = $("s-topk").value;
  const sel = [...$("s-thinking").children].find((b) => b.getAttribute("aria-checked") === "true");
  $("o-thinking").textContent = sel ? {none: "answers right away", low: "short", medium: "medium", high: "thorough (default)"}[sel.dataset.v] : "";
  for (const id of ["s-topp", "s-topk"]) $(id).disabled = t === 0;
}
for (const b of $("s-thinking").children) b.onclick = () => { for (const x of $("s-thinking").children) x.setAttribute("aria-checked", String(x === b)); outputs(); };
for (const id of ["s-temp", "s-topp", "s-topk"]) $(id).oninput = outputs;
$("s-show").onclick = () => $("s-show").setAttribute("aria-checked", String($("s-show").getAttribute("aria-checked") !== "true"));
$("s-esp").onclick = () => $("s-esp").setAttribute("aria-checked", String($("s-esp").getAttribute("aria-checked") !== "true"));
$("s-mcp").onclick = () => $("s-mcp").setAttribute("aria-checked", String($("s-mcp").getAttribute("aria-checked") !== "true"));
$("s-share").onclick = () => $("s-share").setAttribute("aria-checked", String($("s-share").getAttribute("aria-checked") !== "true"));
$("s-reset").onclick = () => loadDrawer(DEFAULTS);
$("s-apply").onclick = async () => {
  const sel = [...$("s-thinking").children].find((b) => b.getAttribute("aria-checked") === "true");
  settings = {thinking: sel ? sel.dataset.v : "high", temperature: +$("s-temp").value, top_p: +$("s-topp").value,
              top_k: +$("s-topk").value, max: $("s-max").value.trim(), seed: $("s-seed").value.trim(),
              show: $("s-show").getAttribute("aria-checked") === "true",
              esp: $("s-esp").getAttribute("aria-checked") === "true",
              mcp: $("s-mcp").getAttribute("aria-checked") === "true"};
  store.set("sampling", settings);
  const share = $("s-share").getAttribute("aria-checked") === "true";
  openDrawer(false);
  if (share || sharedOn) {
    try {
      await saveShared(share, settings);
      toast("success", "Sampling saved", share ? "Other apps (omp, API clients) use these settings from their next request."
                                               : "Other apps use their own settings again.");
    } catch (e) {
      toast("error", "Saved here, but not for other apps", e.message, 6000);
    }
    return;
  }
  toast("success", "Sampling saved", settings.temperature === 0 ? "Greedy: the same question gives the same answer." : "");
};
$("sampling-btn").onclick = () => openDrawer(true);
$("drawer-close").onclick = () => openDrawer(false);
$("history-btn").onclick = () => openSessions(true);
$("sessions-close").onclick = () => openSessions(false);
$("sessions-search").oninput = () => renderSessionList($("sessions-search").value);
$("sessions-list").addEventListener("click", (e) => {
  const b = e.target.closest("[data-session]");
  if (!b) return;
  if (busy) { toast("warn", "Still writing", "Stop the answer first."); return; }
  openSessions(false);
  if (b.dataset.session !== webSessionId) clearSourceLink();
  void loadAgentSession(b.dataset.session);
});
$("message-mode").onchange = (e) => {
  agentMode = e.target.value === "agent";
  store.set("agent", agentMode);
  renderMessageMode();
  if (agentMode && agentAvailable && webSessionId) void loadAgentSession(webSessionId, true);
};
$("scrim").onclick = () => { openDrawer(false); openSessions(false); };
document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape") return;
  if ($("drawer").dataset.open === "true") openDrawer(false);
  if ($("sessions-drawer").dataset.open === "true") openSessions(false);
});

// A picture (composer thumbnail, a user image, or Markdown output) opens full-screen; click or Escape closes it.
function showLightbox(src) {
  const box = document.createElement("div");
  box.className = "st-lightbox";
  const img = document.createElement("img");
  img.src = src;
  img.alt = "";
  const close = () => { box.remove(); document.removeEventListener("keydown", onKey); };
  const onKey = (e) => { if (e.key === "Escape") close(); };
  box.onclick = close;
  document.addEventListener("keydown", onKey);
  box.appendChild(img);
  document.body.appendChild(box);
}
document.addEventListener("click", (e) => {
  const pic = e.target.closest(".attach-thumb, .msg-images img, .st-bubble__img");
  if (!pic || !pic.src) return;
  e.preventDefault();
  showLightbox(pic.src);
});

// ------------------------------------------------------------------ start
setBusy(false);
renderChat();
const startQuestion = !linkedSession && launchParams.get("q");   // /?q=... starts a chat (a shortcut)
if (startQuestion) history.replaceState(null, "", location.pathname + location.hash);
loadHealth().then(loadAgentHealth).then(loadMcp).then(() => { if (startQuestion) { $("input").value = startQuestion; send(); } });
showTab(location.hash.slice(1) || "chat");
poll();

// ------------------------------------------------------------------ images (POST /v1/images/generations)
$("img-form").onsubmit = async (ev) => {
  ev.preventDefault();
  const prompt = $("img-prompt").value.trim();
  if (!prompt) return;
  const body = {prompt, size: $("img-size").value, response_format: "b64_json"};
  if ($("img-seed").value !== "") body.seed = Number($("img-seed").value);
  $("img-go").disabled = true;
  const t0 = performance.now();
  $("img-hint").textContent = "Generating\u2026 (a minute or more on a small GPU)";
  try {
    const r = await fetch("v1/images/generations", {method: "POST", headers: headers(true), body: JSON.stringify(body)});
    const j = await r.json();
    if (!r.ok) throw new Error((j.error && j.error.message) || r.statusText);
    for (const d of j.data) {
      const fig = document.createElement("figure");
      const img = document.createElement("img");
      img.src = "data:image/png;base64," + d.b64_json;
      img.alt = prompt;
      const cap = document.createElement("figcaption");
      cap.textContent = `${j.size}, seed ${d.seed}, ${((performance.now() - t0) / 1000).toFixed(0)} s: ${prompt}`;
      fig.append(img, cap);
      $("img-results").prepend(fig);
    }
    $("img-hint").textContent = "Done. Right-click an image to save it.";
  } catch (e) {
    $("img-hint").textContent = "";
    toast("error", "No image", String(e.message || e), 8000);
  } finally {
    $("img-go").disabled = false;
  }
};
