const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const app = fs.readFileSync(path.join(__dirname, "web/app.js"), "utf8");
const sendCode = app.slice(app.indexOf("const pendingWebImports = "), app.indexOf('$("composer").onsubmit'));
const text = {choices: [{delta: {content: "public answer"}}]};
const stop = {choices: [{delta: {}, finish_reason: "stop"}], strata_turn_complete: true};
const noop = () => {};

async function send(events, abort = false) {
  const fields = {input: {value: "question"}, chat: {lastElementChild: {}}};
  const imports = [], requests = [];
  const env = vm.createContext({
    AbortController, TextDecoder, performance, busy: null, messages: [], attachments: [], agentMode: false,
    agentAvailable: true, webSessionId: null, settings: {temperature: 0}, health: {model: "test"}, mcpInfo: {tools: 0},
    $: id => fields[id], renderAttachments: noop, autosize: noop, renderChat: noop, setBusy: noop,
    updateAssistant: noop, scrollDown: noop, requestAnimationFrame: () => 1, cancelAnimationFrame: noop,
    saveChat: noop, toast: noop, headers: () => ({}), userText: item => item.text, store: {set: noop},
    apiMessages: () => [], projectionLoaded: () => false, onTool: (item, event) => { item.limit = event.max_rounds; },
    fetch: async (url, options) => {
      const payload = JSON.parse(options.body);
      if (url.endsWith("/import")) {
        imports.push(payload);
        return {ok: true, json: async () => ({session_id: "fixture"})};
      }
      requests.push(payload);
      let sent = false;
      return {ok: true, body: {getReader: () => ({read: async () => {
        if (sent) {
          if (abort) env.busy.controller.abort();
          return {done: true};
        }
        sent = true;
        const lines = events.map(e => "data: " + (typeof e === "string" ? e : JSON.stringify(e)) + "\n\n");
        return {done: false, value: new TextEncoder().encode(lines.join(""))};
      }})}};
    },
  });
  vm.runInContext(sendCode, env);
  await vm.runInContext("send()", env);
  assert.equal(requests[0].strata_web_turn_status, true);
  return imports;
}

test("web imports require both a normal engine finish and the intact SSE terminator", async () => {
  const valid = await send([text, stop, "[DONE]"]);
  assert.equal(valid[0].completed, true);
  assert.equal(valid[0].assistant, "public answer");
  assert.match(valid[0].turn_id, /^web-/);
  for (const events of [
    [text, stop], [text, "[DONE]"], [text, {...stop, strata_turn_complete: false}, "[DONE]"],
    [text, {choices: stop.choices}, "[DONE]"],
    [text, {...stop, choices: [{finish_reason: "length"}]}, "[DONE]"],
    [text, {...stop, choices: [{finish_reason: "tool_calls"}]}, "[DONE]"],
    [text, stop, text, "[DONE]"], [text, stop, stop, "[DONE]"],
    [text, "invalid-json", stop, "[DONE]"], [text, {strata_mcp: {event: "limit", max_rounds: 2}}, stop, "[DONE]"],
  ]) {
    assert.equal((await send(events))[0].completed, false);
  }
  assert.equal((await send([text, stop, "[DONE]"], true))[0].completed, false);
  assert.deepEqual(await send([text, {error: {message: "engine error"}}, "[DONE]"]), []);
  assert.deepEqual(await send([{choices: [{delta: {reasoning_content: "private"}}]}, stop, "[DONE]"]), []);
});

test("overlapping imports share the first session without switching a newly opened chat", async () => {
  const requests = [];
  const env = vm.createContext({
    messages: [], webSessionId: null, userText: m => m.text, headers: () => ({}),
    store: {set: noop}, user: {text: "q", webTurnId: "first"}, answer: {text: "a"},
    fetch: (_url, options) => new Promise(resolve => {
      requests.push({body: JSON.parse(options.body), finish: sid => resolve({ok: true, json: async () => ({session_id: sid})})});
    }),
  });
  vm.runInContext(sendCode, env);
  const first = vm.runInContext("saveWebTurn(user, answer, true)", env);
  const second = vm.runInContext("saveWebTurn({...user, webTurnId:'second'}, answer, true)", env);
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(requests.length, 1);
  env.messages = [];
  env.webSessionId = "new-chat";
  requests[0].finish("old-chat");
  await first;
  assert.equal(requests[1].body.session_id, "old-chat");
  requests[1].finish("old-chat");
  await second;
  assert.equal(env.webSessionId, "new-chat");
});

test("original-message links survive authentication and scroll to the cited message", async () => {
  const location = new URL("http://example.test/agent/?session=fixture&message=answer&q=question");
  let focused, scrolled, status = 401;
  const methods = [];
  const env = vm.createContext({
    location, URLSearchParams, lastMetrics: null, store: {set: noop},
    document: {querySelectorAll: () => []}, messages: [], webSessionId: null,
    $: id => ({focus: () => { focused = id; }, querySelector: selector => ({
      scrollIntoView: () => { scrolled = selector; },
    })}),
    history: {replaceState: (_state, _title, href) => { location.href = new URL(href, location); }},
    saveChat: noop, renderChat: noop, headers: () => ({}), toast: noop,
    fetch: async (url, init) => {
      assert.equal(url, "v1/agent/sessions/fixture");
      methods.push(init.method || "GET");
      return {ok: status === 200, status, json: async () => ({messages: [
        {id: "question", role: "user"}, {id: "answer", role: "assistant"},
      ]})};
    },
  });
  const showTab = app.slice(app.indexOf('let tab = "chat"'), app.indexOf('\nfor (const b of document.querySelectorAll(".st-tab'));
  const params = app.slice(app.indexOf("const launchParams ="), app.indexOf("function saveChat()"));
  const load = app.slice(app.indexOf("async function loadAgentSession("), app.indexOf("function openSessions("));
  vm.runInContext(params + showTab + load, env);
  for (status of [401, 403]) {
    await vm.runInContext("loadAgentSession(linkedSession, false, linkedMessage)", env);
    assert.equal(focused, "api-key");
    assert.equal(location.search, "?session=fixture&message=answer&q=question");
    assert.equal(vm.runInContext("linkedSession", env), "fixture");
  }
  status = 200;
  await vm.runInContext("loadAgentSession(linkedSession, false, linkedMessage)", env);
  assert.equal(scrolled, '[data-i="1"]');
  assert.equal(vm.runInContext("linkedSession", env), null);
  assert.deepEqual(methods, ["GET", "GET", "GET"]);
});
