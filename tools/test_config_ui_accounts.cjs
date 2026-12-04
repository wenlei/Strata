const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");

// Use the host's existing browser-test dependency. All page traffic is intercepted.
let chromium;
try {
  ({ chromium } = require(require.resolve("playwright-core", {
    paths: [path.join(__dirname, "../apps/host")],
  })));
} catch (err) {
  if (err.code !== "MODULE_NOT_FOUND") throw err;
}
const executablePath = [
  process.env.STRATA_TEST_BROWSER, chromium?.executablePath(),
  process.env.ProgramFiles && path.join(process.env.ProgramFiles, "Google/Chrome/Application/chrome.exe"),
  process.env["ProgramFiles(x86)"] && path.join(process.env["ProgramFiles(x86)"], "Microsoft/Edge/Application/msedge.exe"),
  "/usr/bin/chromium", "/usr/bin/google-chrome", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
].find(file => file && fs.existsSync(file));

test("settings entry points preserve API, stylesheet and attachment routes on reload", {
  skip: !chromium || !executablePath ? "Install host dependencies and set STRATA_TEST_BROWSER to Chromium." : false,
}, async t => {
  const browser = await chromium.launch({ executablePath, headless: true });
  try {
    for (const entry of ["http://127.0.0.1/settings/", "http://settings.home/", "http://127.0.0.1:8090/"]) {
      await t.test(entry, async () => {
        const ctx = await browser.newContext({ serviceWorkers: "block" });
        try {
          const base = new URL(entry);
          const attachment = "images/测试 #1&2.gif";
          let errorTitle = "Error before reload";
          await ctx.route("**/*", route => {
            const url = new URL(route.request().url());
            if (url.origin !== base.origin || !url.pathname.startsWith(base.pathname)) {
              return route.fulfill({ status: 404, body: "Outside settings" });
            }
            switch (url.pathname.slice(base.pathname.length)) {
              case "":
                return route.fulfill({ path: path.join(__dirname, "config_ui.html"), contentType: "text/html" });
              case "config_ui_shadcn.css":
                return route.fulfill({ path: path.join(__dirname, "config_ui_shadcn.css"), contentType: "text/css" });
              case "api/state":
                return route.fulfill({ json: { status: {}, models: {}, installed: {} } });
              case "api/errors":
                return route.fulfill({ json: { counts: { tool: 1, total: 1 },
                  items: [{ kind: "tool", title: errorTitle }] } });
              case "api/agent/sessions":
                return route.fulfill({ json: { sessions: [{ id: "fixture", title: "Test chat" }] } });
              case "api/agent/session":
                return route.fulfill({ json: { messages: [{ role: "assistant",
                  content: "[[lum-attachment:" + JSON.stringify({ path: attachment, mime: "image/gif" }) + "]]" }] } });
              case "api/agent/attachment":
                if (url.searchParams.get("path") !== attachment) return route.fulfill({ status: 400 });
                return route.fulfill({ contentType: "image/gif",
                  body: Buffer.from("R0lGODlhAQABAIAAAAAAAP///ywAAAAAAQABAAACAUwAOw==", "base64") });
              default:
                return route.fulfill({ status: 404 });
            }
          });
          const page = await ctx.newPage();
          page.setDefaultTimeout(5000);
          const checkErrors = async () => {
            await page.locator("#err-list").getByText(errorTitle, { exact: true }).waitFor();
            await page.locator("#status-pill.ok").waitFor();
            assert.ok(await page.evaluate(() => [...document.styleSheets].some(sheet =>
              sheet.href?.endsWith("/config_ui_shadcn.css") && sheet.cssRules.length > 0)));
          };
          await page.goto(entry + "?lang=en#errors");
          await checkErrors();
          errorTitle = "Error after reload";
          await page.reload();
          await checkErrors();
          await page.locator('nav [data-tab="chats"]').click();
          await page.locator('[data-chat="fixture"]').click();
          await page.waitForFunction(() => document.querySelector(".chat-image")?.naturalWidth === 1);
        } finally {
          await ctx.close();
        }
      });
    }
  } finally {
    await browser.close();
  }
});

test("account forms, open actions, and copy controls on an isolated settings page", {
  skip: !chromium || !executablePath ? "Install host dependencies and set STRATA_TEST_BROWSER to Chromium." : false,
}, async () => {
  const browser = await chromium.launch({ executablePath, headless: true });
  try {
    const ctx = await browser.newContext({ serviceWorkers: "block" });
    await ctx.addInitScript(() => Object.defineProperty(navigator, "clipboard", {
      value: { writeText: async text => { window.copied = text; } },
    }));
    const accounts = [{
      id: "linked-profile", name: "Existing", mode: "password", url: "https://shop.invalid/",
      username: "fixture", external_credential: true,
    }];
    const posts = [];
    await ctx.route("**/*", async route => {
      const req = route.request(), target = new URL(req.url()).pathname;
      if (target === "/") return route.fulfill({ path: path.join(__dirname, "config_ui.html"), contentType: "text/html" });
      if (target === "/config_ui_shadcn.css") return route.fulfill({ path: path.join(__dirname, "config_ui_shadcn.css"), contentType: "text/css" });
      if (target === "/api/accounts") return route.fulfill({ json: { accounts, presets: [] } });
      if (target.startsWith("/api/accounts/") && req.method() === "POST") {
        const payload = req.postDataJSON();
        posts.push({ target, payload });
        if (target === "/api/accounts/save") {
          const existing = accounts.find(item => item.id === payload.id);
          const { password, ...visible } = payload;
          if (existing) Object.assign(existing, visible);
          else accounts.push({ ...visible, id: payload.mode + "-profile" });
        }
      }
      return route.fulfill({ json: {} });
    });
    const page = await ctx.newPage();
    page.setDefaultTimeout(8000);
    const field = name => page.locator("#accounts-" + name);
    const row = id => page.locator('[data-account-id="' + id + '"]');
    const action = (id, act) => row(id).locator('[data-account-action="' + act + '"]');
    const openForm = async mode => {
      await field("add").click();
      await field("mode").selectOption(mode);
      await field("name").fill(mode + " fixture");
    };
    const save = async () => {
      await field("save").click();
      await field("form").waitFor({ state: "hidden" });
      return posts.at(-1).payload;
    };

    await page.goto("https://settings.invalid/?lang=zh#accounts");
    assert.equal(await field("mode").locator('option[value="sms"]').textContent(), "短信验证码");
    for (const mode of ["browser", "sms", "password", "mcp"]) {
      await openForm(mode);
      const payload = { name: mode + " fixture", url: "", mode };
      assert.equal(await field("url").evaluate(input => input.required), mode !== "mcp");
      if (mode !== "mcp") {
        payload.url = "https://" + mode + ".invalid/";
        await field("url").fill(payload.url);
      }
      if (mode === "sms") assert.match(await field("login-help").textContent(), /短信验证码/);
      if (mode === "password") {
        payload.username = "test-user";
        payload.password = "synthetic";
        await field("username").fill(payload.username);
        await field("password").fill(payload.password);
      }
      if (mode === "mcp") {
        assert.equal(await field("form").evaluate(form => form.checkValidity()), false);
        payload.mcp_url = "https://connector.invalid/mcp";
        payload.mcp_tool = "open_service";
        await field("mcp-url").fill(payload.mcp_url);
        await field("mcp-tool").fill(payload.mcp_tool);
      }
      assert.deepEqual(await save(), payload);
      const id = mode + "-profile";
      await action(id, "open").click();
      await action(id, "edit").click();
      assert.deepEqual(posts.at(-1), { target: "/api/accounts/open", payload: { id } });
      assert.equal(await field("mode").isDisabled(), true);
      if (mode === "mcp") {
        assert.equal(await field("mcp-tool").inputValue(), payload.mcp_tool);
        await field("mcp-tool").fill("open_another");
        payload.mcp_tool = "open_another";
      }
      if (mode === "password") delete payload.password;
      payload.name += " edited";
      await field("name").fill(payload.name);
      assert.deepEqual(await save(), { ...payload, id });
    }

    await action("linked-profile", "edit").click();
    assert.equal(await field("username").isDisabled(), true);
    assert.equal(await field("password").isDisabled(), true);
    assert.match(await field("external-help").textContent(), /Local Secrets/);
    await field("name").fill("Renamed");
    assert.deepEqual(await save(), { name: "Renamed", url: "https://shop.invalid/", mode: "password",
      id: "linked-profile", username: "fixture" });
    await action("linked-profile", "copy-id").click();
    await page.waitForFunction(() => window.copied === "linked-profile");
    await field("copy-endpoint").click();
    await page.waitForFunction(() => window.copied === "http://127.0.0.1:8095/mcp/accounts");
    await page.goto("https://settings.invalid/?lang=en#accounts");
    assert.equal(await field("mode").locator('option[value="mcp"]').textContent(), "MCP service link");
  } finally {
    await browser.close();
  }
});
