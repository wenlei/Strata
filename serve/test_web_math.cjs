const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");
const katex = require("./web/katex.min.js");

const app = fs.readFileSync(path.join(__dirname, "web/app.js"), "utf8");
const helpers = app.slice(app.indexOf("const SPRITE ="), app.indexOf("const fmt ="));
const renderer = app.slice(app.indexOf("// ------------------------------------------------------------------ Markdown"),
                           app.indexOf("// ------------------------------------------------------------------ Chat"));
const markdown = vm.runInNewContext(helpers + renderer + "\nmarkdown", {katex, window: {katex}});

test("renders the number-theory formula inline inside a Markdown list", () => {
  const html = markdown("- **素数分布的最优误差项**：$\\psi(x) = x + O(\\sqrt{x}\\log^2 x)$ 这类结果。");
  assert.match(html, /<ul><li><strong>素数分布的最优误差项<\/strong>/);
  assert.match(html, /<msqrt>/);
  assert.match(html, /<msup>/);
  assert.doesNotMatch(html, /katex-display/);
  assert.match(html, /这类结果。<\/li><\/ul>/);
});

test("preserves TeX operators and subscripts before Markdown formatting", () => {
  const html = markdown("**乘积** \\(x_i * y * z < 1\\)");
  assert.match(html, /<msub>/);
  assert.match(html, /<annotation[^>]*>x_i \* y \* z &lt; 1<\/annotation>/);
  assert.doesNotMatch(html, /<em>/);

  const table = markdown("| Formula | Name |\n| --- | --- |\n| $|x|$ | norm |");
  assert.equal((table.match(/<td>/g) || []).length, 2);
  assert.match(table, /<annotation[^>]*>\|x\|<\/annotation>/);
});

test("both display delimiters typeset multiline aligned equations", () => {
  for (const [open, close] of [["$$", "$$"], ["\\[", "\\]"]]) {
    const html = markdown(["上文", open, "\\begin{aligned}", "a &= b \\\\", "c &= d",
                           "\\end{aligned}", close, "下文"].join("\n"));
    assert.match(html, /上文[\s\S]*class="katex-display"[\s\S]*下文/);
    assert.match(html, /<mtable\b/);
  }
});

test("keeps delimiters literal in inline code and fenced code", () => {
  const html = markdown(["示例：`$x$`", "```tex", "\\[x^2\\]", "$$y$$", "```", "公式 $z$"].join("\n"));
  assert.match(html, /<code class="inline">\$x\$<\/code>/);
  assert.match(html, /<pre><code>\\\[x\^2\\\]\n\$\$y\$\$<\/code><\/pre>/);
  assert.equal((html.match(/<math\b/g) || []).length, 1);
});

test("preserves currency amounts and escaped dollars next to real math", () => {
  const html = markdown("Costs $5 and $10. Literal \\$x\\$. Formula $x^2$.");
  assert.equal((html.match(/<math\b/g) || []).length, 1);
  assert.match(html, /Costs \$5 and \$10\. Literal \$x\$\./);
  assert.match(html, /<msup>/);
});

test("keeps dollar-containing link destinations and image paths intact", () => {
  const html = markdown("[文档](https://example.test/$doc$/page) ![图](images/$id$.png) 和 $y$");
  assert.match(html, /href="https:\/\/example\.test\/\$doc\$\/page"/);
  assert.match(html, /data-local-image="images\/\$id\$\.png"/);
  assert.equal((html.match(/<math\b/g) || []).length, 1);
});

test("shows a streamed formula as source until its closing delimiter arrives", () => {
  const chunk = "结果：$\\sqrt{x}";
  const partial = markdown(chunk);
  assert.doesNotMatch(partial, /<math\b/);
  assert.ok(partial.includes("$\\sqrt{x}"));
  assert.match(markdown(chunk + "$"), /<msqrt>/);
});

test("a malformed formula stays readable beside a valid formula", () => {
  const html = markdown("原文 $\\frac{<x}$ 随后 $y^2$。");
  assert.doesNotMatch(html, /<x>/);
  assert.match(html, /\\frac\{&lt;x\}/);
  assert.match(html, /<msup>/);
});

test("a complete Lum document marker becomes a card between the invoice heading and CSV", () => {
  const path = "C:\\workspace\\artifacts\\html\\sample.html";
  const marker = "[[lum-html:" + JSON.stringify({path, title: 'Invoice <Oct> & "Nov"'}) + "]]";
  const html = markdown(["**账单文档**", marker, "", "**CSV**：" + "`outputs/sample.csv`"].join("\n"));
  assert.ok(html.includes('data-artifact-path="' + path + '"'));
  assert.ok(html.includes("Invoice &lt;Oct&gt; &amp; &quot;Nov&quot;"));
  assert.match(html, /<strong>账单文档<\/strong>[\s\S]*artifact-card[\s\S]*data-download-path="outputs\/sample.csv"/);
  assert.doesNotMatch(html, /\[\[lum-html:/);
  for (const incomplete of [marker.slice(0, -1), "[[lum-html:{}]]", "[[lum-html:{broken}]]"]) {
    assert.doesNotMatch(markdown(incomplete), /data-artifact-path/);
  }
});

test("fenced examples and inline marker examples stay literal", () => {
  const marker = '[[lum-html:{"path":"artifacts/html/report.html"}]]';
  for (const fence of ["~~~", "```", "````"]) {
    const html = markdown([fence + "text", marker, "`outputs/sample.csv`", fence, marker].join("\n"));
    assert.equal((html.match(/data-artifact-path=/g) || []).length, 1);
    assert.doesNotMatch(html, /data-download-path/);
    assert.match(html, /<pre><code>\[\[lum-html:/);
  }
  assert.doesNotMatch(markdown("`" + marker + "`"), /data-artifact-path/);
});
