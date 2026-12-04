const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const html = fs.readFileSync(path.join(__dirname, "config_ui.html"), "utf8");
const start = html.indexOf("async function serviceAction(");
const end = html.indexOf("function render()", start);
assert.ok(start >= 0 && end > start);

function page() {
  const elements = new Map();
  function $(id) {
    if (!elements.has(id)) elements.set(id, {value: "", textContent: "", innerHTML: ""});
    return elements.get(id);
  }
  $("err-limit").value = "100";
  let pending, lastBlob;
  const env = vm.createContext({
    $, tr: text => text, esc: String, toast() {}, AbortController, Blob, URLSearchParams,
    api(url) {
      return new Promise((resolve, reject) => { pending = {url, resolve, reject}; });
    },
    URL: {
      createObjectURL(blob) { lastBlob = blob; return "blob:fixture"; },
      revokeObjectURL() {},
    },
    document: {
      createElement() { return {click() {}, remove() {}}; },
      body: {appendChild() {}},
    },
  });
  vm.runInContext(html.slice(start, end), env);
  return {
    $,
    load(days) {
      $("err-days").value = String(days);
      pending = null;
      const finished = env.loadErrors();
      assert.equal(new URL(pending.url, "https://settings.invalid/").searchParams.get("days"), String(days));
      return {...pending, finished};
    },
    async download() {
      lastBlob = null;
      env.exportErrors();
      return lastBlob ? JSON.parse(await lastBlob.text()) : null;
    },
  };
}

function snapshot(total, tag) {
  return {
    counts: {tool: total, total},
    trend: [{date: "2026-11-28", total}],
    alert: {last_24h: total, threshold: 30, triggered: total >= 30},
    groups: [{kind: "tool", target: tag, signature: tag + "-group", count: total}],
    items: [{kind: "tool", tool: tag, title: tag + "-title", error: tag + "-error"}],
  };
}

async function assertSnapshot(ui, data) {
  const {counts, trend, alert, groups, items} = data;
  assert.ok(ui.$("err-summary").innerHTML.includes("total " + counts.total + "<"));
  assert.ok(ui.$("err-trend").innerHTML.includes("11-28 " + trend[0].total + "<"));
  assert.equal(ui.$("err-trend").innerHTML.includes("High failure rate"), alert.triggered);
  assert.ok(ui.$("err-groups").innerHTML.includes(groups[0].signature));
  assert.ok(ui.$("err-list").innerHTML.includes(items[0].error));
  assert.ok(!ui.$("err-export").disabled);
  assert.deepEqual(await ui.download(), data);
}

test("only the latest window can render or export when older reads succeed or fail late", async () => {
  const ui = page();
  const month = ui.load(30);
  const week = ui.load(7);
  const day = ui.load(1);
  const current = snapshot(1, "current");
  day.resolve(current);
  await day.finished;
  await assertSnapshot(ui, current);
  month.resolve(snapshot(60, "obsolete"));
  await month.finished;
  await assertSnapshot(ui, current);
  week.reject(new Error("obsolete failure"));
  await week.finished;
  assert.equal(ui.$("err-days").value, "1");
  assert.doesNotMatch(ui.$("err-msg").textContent, /obsolete failure/);
  await assertSnapshot(ui, current);
});

test("switching windows blocks export until the requested window arrives", async () => {
  const ui = page();
  const initial = ui.load(7);
  initial.resolve(snapshot(40, "initial"));
  await initial.finished;
  const current = ui.load(1);
  assert.equal(ui.$("err-export").disabled, true);
  assert.equal(await ui.download(), null);
  const result = snapshot(1, "current");
  current.resolve(result);
  await current.finished;
  await assertSnapshot(ui, result);
});

async function assertFailedRefresh(ui) {
  assert.match(ui.$("err-msg").textContent, /503/);
  for (const id of ["err-summary", "err-trend", "err-groups"]) assert.equal(ui.$(id).innerHTML, "");
  assert.equal(ui.$("err-updated").textContent, "");
  assert.doesNotMatch(ui.$("err-list").innerHTML, /initial-error|late-error/);
  assert.equal(ui.$("err-export").disabled, true);
  assert.equal(await ui.download(), null);
}

test("a failed refresh clears the snapshot, blocks export, and recovers on a fresh read", async () => {
  const ui = page();
  const first = ui.load(7);
  const initial = snapshot(40, "initial");
  first.resolve(initial);
  await first.finished;
  await assertSnapshot(ui, initial);

  const late = ui.load(30);
  const refresh = ui.load(7);
  refresh.reject(new Error("HTTP 503"));
  await refresh.finished;
  await assertFailedRefresh(ui);
  late.resolve(snapshot(50, "late"));
  await late.finished;
  await assertFailedRefresh(ui);

  const retry = ui.load(7);
  const recovered = snapshot(2, "recovered");
  retry.resolve(recovered);
  await retry.finished;
  assert.doesNotMatch(ui.$("err-msg").textContent, /503/);
  await assertSnapshot(ui, recovered);
});
