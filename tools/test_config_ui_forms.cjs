const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const html = fs.readFileSync(path.join(__dirname, "config_ui.html"), "utf8");
const script = (start, end) => html.slice(html.indexOf(start), html.indexOf(end, html.indexOf(start)));

function engineFixture(api) {
  const elements = new Map();
  const $ = id => {
    if (!elements.has(id)) elements.set(id, {
      setAttribute(key, value) { this[key] = value; },
      removeAttribute(key) { delete this[key]; },
    });
    return elements.get(id);
  };
  const timers = new Map();
  const env = vm.createContext({
    $, api, LANG: "en", tab: "overview", document: {hidden: false}, AbortController,
    tr: text => text, toast() {}, refresh() {}, loadEngines() {}, confirm: () => true,
    setTimeout(fn, delay) { const key = Symbol(); timers.set(key, {fn, delay}); return key; },
    clearTimeout(key) { timers.delete(key); },
  });
  vm.runInContext(script("function engineUpdateReport(", "function renderImageModels("), env);
  return {$, run: expression => vm.runInContext(expression, env), timers};
}

test("restored downloads show byte progress and later installation phases stay indeterminate", async () => {
  let state = {state: "running", stage: "downloading", component: "engine",
    bytes_done: 9_990_000, bytes_total: 10_000_000};
  const {$, run} = engineFixture(async () => state);
  await run("readEngineProgress()");
  const bar = $("engine-progress-bar");
  assert.equal($("engine-update").disabled, true);
  assert.equal(bar.value, 99);
  assert.equal($("engine-progress-size").textContent, "99% · 9.99 / 10 MB");
  state.bytes_total = null;
  await run("readEngineProgress()");
  assert.equal(bar.value, undefined);
  assert.equal($("engine-progress-size").textContent, "9.99 MB");
  state = {state: "running", stage: "verifying", component: "control"};
  await run("readEngineProgress()");
  assert.equal(bar.value, undefined);
  assert.equal($("engine-progress-size").textContent, "");
  assert.equal($("engine-progress-label").textContent, "Verifying the download · Control");
  state = {state: "error", stage: "error", message: "archive checksum mismatch"};
  await run("readEngineProgress()");
  assert.equal(bar.hidden, true);
  assert.equal($("engine-progress-note").textContent, state.message);
  assert.equal($("engine-update").disabled, false);
});

test("starting once ignores an older poll and preserves the synchronous final report", async () => {
  let pendingGet, finishPost, posts = 0;
  let next = () => ({state: "idle"});
  const {$, run} = engineFixture(async (url) => {
    if (url.endsWith("/progress")) return next();
    posts++;
    return new Promise(resolve => { finishPost = resolve; });
  });
  await run("readEngineProgress()");
  next = () => new Promise(resolve => { pendingGet = resolve; });
  const stale = run("readEngineProgress()");
  const update = run("updateEngine()");
  await run("updateEngine()");
  assert.equal(posts, 1);
  pendingGet({state: "done", stage: "done"});
  await stale;
  next = () => ({state: "done", stage: "done"});
  await run("readEngineProgress()");
  assert.equal($("engine-progress-label").textContent, "Checking for updates");
  finishPost({ok: true, status: "updated", before: "1", after: "2", restarted: []});
  await update;
  assert.equal($("engine-progress-label").textContent, "Update complete");
  assert.equal($("engine-progress-bar").value, 100);
  assert.match($("engine-progress-note").textContent, /engine 1 -> 2/);
});

test("a timed-out update reconciles from GET and never repeats the POST", async () => {
  let state = {state: "idle"}, posts = 0;
  const {$, run, timers} = engineFixture(async (url, options) => {
    if (url.endsWith("/progress")) return state;
    posts++;
    return new Promise((_resolve, reject) => {
      options.signal.addEventListener("abort", () => reject(options.signal.reason));
    });
  });
  await run("readEngineProgress()");
  const update = run("updateEngine()");
  [...timers.values()].find(timer => timer.delay === 120000).fn();
  await update;
  assert.equal($("engine-update").disabled, true);
  assert.match($("engine-msg").textContent, /timed out/);
  state = {state: "running", stage: "restarting"};
  await run("readEngineProgress()");
  assert.equal($("engine-msg").textContent, "");
  assert.equal($("engine-progress-label").textContent, "Restarting the model");
  await run("updateEngine()");
  assert.equal(posts, 1);
});

test("failed status reads disable start until recovery; a failed restart is reported on HTTP success", async () => {
  let offline = true;
  const {$, run} = engineFixture(async (url) => {
    if (url.endsWith("/progress")) {
      if (offline) throw new Error("service unavailable");
      return {state: "idle"};
    }
    return {status: "updated", before: "1", after: "2", restarted: [{error: "model failed"}]};
  });
  await run("readEngineProgress()");
  assert.match($("engine-progress-note").textContent, /Retrying.*service unavailable/);
  assert.equal($("engine-update").disabled, true);
  offline = false;
  await run("readEngineProgress()");
  assert.equal($("engine-update").disabled, false);
  await run("updateEngine()");
  assert.equal($("engine-progress-label").textContent, "Update failed");
  assert.equal($("engine-progress-bar").hidden, true);
  assert.match($("engine-progress-note").textContent, /model failed/);
});

function fixture(extra = {}) {
  const elements = new Map();
  const $ = id => {
    if (!elements.has(id)) elements.set(id, {value: "", scrollIntoView() {}});
    return elements.get(id);
  };
  return vm.createContext({
    $, tr: text => text, esc: text => text, LANG: "en",
    toast(message, failed) { if (failed) throw new Error(message); },
    document: {querySelectorAll: () => []}, loadCron: async () => {}, ...extra,
  });
}

function globalMemoryFixture(language) {
  const env = fixture({LANG: language, agentEditing: ""});
  const run = code => vm.runInContext(code, env);
  run(script("const esc = ", "let S = "));
  run(script("const ZH = ", "function translateDom("));
  run(script("let agentMemoryItems = ", "function setMemoryTab("));
  const list = env.$("agent-memory-list");
  list.querySelectorAll = () => [];
  env.items = [
    {id: "p1", category: "project", key: "First", value: "shared"},
    {id: "legacy", key: "Without category", value: "second match"},
    {id: "p2", category: "project", key: "second", value: "different"},
    {id: "custom", category: "Save", key: "custom", value: "<tag>"},
    {id: "session", category: "project", scope: "session:x", term: "short"},
    {id: "short", category: "project", scope: "global", term: "short"},
  ];
  run("agentMemoryItems = items; setMemoryCategoryCounts([])");
  const render = (query = "", category = "") => {
    env.$("am-search").value = query;
    env.$("am-filter-category").value = category;
    run("renderGlobalMemory(agentMemoryItems)");
    return list.innerHTML;
  };
  const groups = markup => Array.from(markup.matchAll(
    /<h3><span translate="no">([^<]*)<\/span>\s*<span class="memory-group-count">([^<]*)<\/span>/g
  ), match => [match[1], match[2]]);
  return {env, render, groups};
}

test("global memory groups keep entry order, language, custom filters and per-item actions", () => {
  const {env, render, groups} = globalMemoryFixture("zh");
  const markup = render();
  assert.deepEqual(groups(markup), [["项目与任务", "2 条"], ["其他", "1 条"], ["Save", "1 条"]]);
  assert.equal(env.$("am-count").textContent, "4");
  for (const action of ["edit", "forget"]) {
    assert.deepEqual(Array.from(markup.matchAll(new RegExp(`data-memory-${action}="([^"]+)"`, "g")),
      match => match[1]), ["p1", "p2", "legacy", "custom"]);
  }
  assert.match(env.$("am-filter-category").innerHTML, /value="Save">Save \(1\)/);
  assert.doesNotMatch(env.$("am-new-category").innerHTML, /value="Save"/);
  assert.match(render("", "Save"), /&lt;tag&gt;/);
  const english = globalMemoryFixture("en");
  assert.deepEqual(english.groups(english.render()), [
    ["project", "2 entries"], ["general", "1 entry"], ["Save", "1 entry"],
  ]);
});

test("global memory counts visible hits per category and distinguishes filtered and empty lists", () => {
  const {env, render, groups} = globalMemoryFixture("zh");
  assert.deepEqual(groups(render("SECOND")), [["项目与任务", "1 条"], ["其他", "1 条"]]);
  assert.deepEqual(groups(render("项目", "project")), [["项目与任务", "2 条"]]);
  assert.deepEqual(groups(render("project", "project")), [["项目与任务", "2 条"]]);
  assert.deepEqual(groups(render("second", "general")), [["其他", "1 条"]]);
  assert.equal(env.$("am-count").textContent, "4");
  assert.match(render("", "contact"), /没有匹配的全局记忆/);
  assert.match(render("nonsense"), /试试其他关键词或分类/);
  env.items.length = 0;
  assert.match(render("nonsense"), /还没有全局记忆/);
});

test("condense pages advance after an empty preview and preserve pending changes until discarded", () => {
  const nodes = [], cursors = [];
  const controls = {replaceChildren() { nodes.length = 0; }, append(node) { nodes.push(node); }};
  const env = fixture({
    $: () => controls, LANG: "zh", confirm: () => false, dreamPreview: null,
    document: {createElement: () => ({addEventListener(_event, fn) { this.click = fn; }})},
    condenseAgentMemory: cursor => cursors.push(cursor),
  });
  vm.runInContext(script("function renderCondensePage(", "function renderDreamPreview("), env);
  env.data = {mode: "condense", scanned: 12, changes: [], counts: {update: 0}, retained: 1, next_cursor: "12:38"};
  vm.runInContext("renderCondensePage(data)", env);
  assert.match(nodes[0].textContent, /本页检查 12 条.*1 条.*已保留原文/);
  nodes[1].click();
  assert.deepEqual(cursors, ["12:38"]);
  env.data.changes.push({op: "update"});
  env.dreamPreview = env.data;
  nodes[1].click();
  assert.deepEqual(cursors, ["12:38"]);
  env.confirm = () => true;
  nodes[1].click();
  assert.deepEqual(cursors, ["12:38", "12:38"]);
  vm.runInContext("renderCondensePage({mode: 'classify'})", env);
  assert.equal(controls.hidden, true);
});

test("reapplying the memory preview resends the original request ID, row snapshots and guards", async () => {
  const calls = [];
  const env = fixture({
    toast() {}, dreamError: s => s, loadAgentMemory: async () => {},
    api: async (_url, options) => {
      calls.push(JSON.parse(options.body));
      if (calls.length === 1) throw Error("response lost");
      return {created: 0, updated: 0, deleted: 1};
    },
  });
  env.dreamPreview = {request_id: "preview-id",
    changes: [{op: "delete", id: "b", expected: {value: "original"}, before: "display"}],
    guards: [{id: "a", expected: {value: "survivor"}}]};
  vm.runInContext(script("async function applyDreaming(", "async function loadAgentSessionOptions("), env);
  await vm.runInContext("applyDreaming()", env);
  assert.ok(env.dreamPreview);
  await vm.runInContext("applyDreaming()", env);
  assert.equal(env.dreamPreview, null);
  assert.equal(calls.length, 2);
  assert.deepEqual(calls[0], calls[1]);
  assert.equal(calls[0].request_id, "preview-id");
  assert.deepEqual(calls[0].changes, [{op: "delete", id: "b", expected: {value: "original"}}]);
  assert.deepEqual(calls[0].guards, [{id: "a", expected: {value: "survivor"}}]);
});

async function saveEditedSchedule(item, edit = "") {
  let payload;
  const env = fixture({
    cronItems: [{id: "entry", content: "before", next_run_at: "2099-05-01T01:00:37Z", ...item}],
    api: async (url, options) => {
      assert.equal(url, "/api/schedules/update");
      payload = JSON.parse(options.body);
    },
  });
  vm.runInContext(script("function parseCronRule(", "let webhookItems ="), env);
  await vm.runInContext(`editCron("entry"); $("cron-content").value = "after"; ${edit}; addCron()`, env);
  return payload;
}

test("editing a prompt preserves cron expressions, fixed intervals and the precise next run", async () => {
  const cron = {kind: "cron", expr: "0 9 * * 1-5", timezone: "Asia/Shanghai"};
  const saved = await saveEditedSchedule({recurrence: JSON.stringify(cron)});
  assert.deepEqual(saved.recurrence, cron);
  assert.equal(saved.run_at, "2099-05-01T01:00:37Z");
  assert.equal((await saveEditedSchedule({interval_s: 300})).interval_s, 300);
  const once = await saveEditedSchedule({recurrence: JSON.stringify(cron)}, 'setCronRepeat("once")');
  assert.equal(once.recurrence, undefined);
  const daily = {kind: "daily", time: "15:00", timezone: "Europe/Berlin"};
  const later = await saveEditedSchedule({recurrence: JSON.stringify(daily)}, '$("cron-time").value = "16:00"');
  assert.deepEqual(later.recurrence, {...daily, time: "16:00"});
});

test("rescheduling with a delay sends a future time compatible with older agents", async () => {
  const start = Date.now();
  const saved = await saveEditedSchedule({}, '$("cron-date").value = ""; $("cron-delay").value = "10"');
  const runAt = Date.parse(saved.run_at);
  assert.ok(runAt >= start + 600_000 && runAt <= Date.now() + 600_000);
});

test("offline plugins render without assuming the tool cards exist", () => {
  const list = {}, message = {};
  const env = fixture({$: id => ({ "p-list": list, "p-msg": message })[id] ?? null});
  vm.runInContext(script("let savedToolSettings =", "async function loadPlugins("), env);
  vm.runInContext("renderPlugins({plugins: [], port: null})", env);
  assert.match(list.textContent, /Start the model/);
});

test("MCP configuration rows show the last Agent catalog and effective tool counts", async () => {
  const env = fixture({api: async () => { throw new Error("HTTP 503"); }});
  vm.runInContext(script("let savedToolSettings =", "async function loadWebFetch("), env);
  const servers = [{name: "local-secrets"}, {name: "unavailable"}];
  const details = [
    {name: "mcp__local-secrets__find", server: "local-secrets", enabled: true},
    {name: "mcp__local-secrets__save", enabled: false},
    {name: "mcp__other__list", server: "other", enabled: true},
  ];
  const mcpPlugin = {id: "mcp", enabled: true, tool_details: details};
  env.payload = {plugins: [mcpPlugin], port: 12345, mcp: {config_path: "/mcp.json", servers}};
  const render = () => {
    vm.runInContext("renderPlugins(payload)", env);
    return env.$("p-mcp-list").innerHTML;
  };
  assert.match(render(), /local-secrets<\/b>\s*<span class="tag">Agent last reported 2 tools, 1 enabled/);
  assert.match(render(), /unavailable<\/b>\s*<span class="tag">No tools in the last Agent catalog/);
  assert.match(env.$("p-mcp-note").textContent, /last tool catalog/);
  mcpPlugin.enabled = false;
  assert.match(render(), /2 tools, 0 enabled \(MCP plugin disabled\)/);
  delete mcpPlugin.tool_details;
  assert.match(render(), /Agent has not reported a tool catalog/);
  await vm.runInContext("loadPlugins()", env);
  assert.match(env.$("p-list").innerHTML, /HTTP 503/);
  assert.match(env.$("p-msg").textContent, /catalog unavailable/);
});

test("saving plugins reads back legacy responses and preserves preferences for unavailable tools", async () => {
  for (const complete of [true, false]) {
    const calls = [];
    const env = fixture({
      savedToolSettings: {disabled_tools: ["offline"], tool_policies: {offline: "ask"}},
      renderPlugins(data) { assert.ok(Array.isArray(data.plugins[0].tool_details)); },
      api: async (_url, options) => {
        calls.push(options ? "POST" : "GET");
        if (options) {
          const sent = JSON.parse(options.body);
          assert.deepEqual(sent.disabled_tools, ["offline"]);
          assert.deepEqual(sent.tool_policies, {offline: "ask"});
        }
        return {plugins: [!options || complete ? {id: "web", tool_details: []} : {id: "web"}]};
      },
    });
    vm.runInContext(script("async function savePlugins(", "function renderScopes("), env);
    await vm.runInContext("savePlugins()", env);
    assert.deepEqual(calls, complete ? ["POST"] : ["POST", "GET"]);
  }
});
