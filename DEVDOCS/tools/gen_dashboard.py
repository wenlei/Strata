#!/usr/bin/env python3
"""Generate a self-contained PROJECT dashboard from a DEVDOCS/ folder — no server.

index.html = the project's home. Left nav switches views:
  • 概览 (home) = project background + progress (stat cards + interactive git-graph)
  • each doc = its own rendered view (offline md→html)
  • references/ = links
Every doc / heading / ADR has a stable anchor → click ¶ to copy a citation link;
deep-linking (index.html#adr-7) opens the right view and scrolls to it.

Self-contained & offline: git-graph is pure SVG (shared gitgraph_view core),
markdown via a tiny stdlib converter. No CDN, no server.

Usage:  python gen_dashboard.py [DEVDOCS_dir] [-o index.html]
"""
import argparse
import html as _html
import json
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from gitgraph_view import SCRIPT_CORE  # noqa: E402

DOC_ORDER = ["DEVDOC", "architecture", "deploy", "decisions", "terms",
             "NOW", "todo", "changelog", "bugs", "risks"]  # background goes in 概览


def slug(s):
    s = re.sub(r"[#*`]", "", s).strip().lower()
    s = re.sub(r"\s+", "-", s)
    s = re.sub(r"[^\w一-鿿-]", "", s)
    return s or "x"


def _inline(t):
    t = _html.escape(t)
    t = re.sub(r"`([^`]+)`", r"<code>\1</code>", t)
    t = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", t)
    t = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r'<a href="\2">\1</a>', t)
    t = re.sub(r"\[\[([^\]]+)\]\]", r'<span class="ref">[[\1]]</span>', t)
    return t


def md_to_html(md, prefix):
    md = re.sub(r"<!--.*?-->", "", md, flags=re.S)   # 剥 HTML 注释(模板示例块),别漏成正文
    out, i, lines = [], 0, md.split("\n")
    while i < len(lines):
        ln = lines[i]
        if ln.startswith("```"):
            lang = ln[3:].strip().lower()
            i += 1; buf = []
            while i < len(lines) and not lines[i].startswith("```"):
                buf.append(_html.escape(lines[i])); i += 1
            i += 1
            if lang == "mermaid":
                out.append('<pre class="mermaid">' + "\n".join(buf) + "</pre>")
            else:
                out.append("<pre><code>" + "\n".join(buf) + "</code></pre>")
            continue
        m = re.match(r"(#{1,6})\s+(.*)", ln)
        if m:
            lvl = len(m.group(1)); txt = m.group(2)
            aid = prefix + "-" + slug(txt); tag = "h" + str(min(lvl + 1, 6))
            out.append(f'<{tag} id="{aid}">{_inline(txt)}'
                       f'<a class="cite" onclick="cite(\'{aid}\')" title="复制引用">¶</a></{tag}>')
            i += 1; continue
        if re.match(r"^\s*[-*]\s+", ln):
            items = []
            while i < len(lines) and re.match(r"^\s*[-*]\s+", lines[i]):
                items.append("<li>" + _inline(re.sub(r"^\s*[-*]\s+", "", lines[i])) + "</li>"); i += 1
            out.append("<ul>" + "".join(items) + "</ul>"); continue
        if re.match(r"^\s*\d+\.\s+", ln):
            items = []
            while i < len(lines) and re.match(r"^\s*\d+\.\s+", lines[i]):
                items.append("<li>" + _inline(re.sub(r"^\s*\d+\.\s+", "", lines[i])) + "</li>"); i += 1
            out.append("<ol>" + "".join(items) + "</ol>"); continue
        if ln.strip().startswith("|") and "|" in ln:
            rows = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                rows.append(lines[i]); i += 1
            cells = lambda r: [c.strip() for c in r.strip().strip("|").split("|")]
            body = [r for r in rows if not re.match(r"^\s*\|[\s:|-]+\|?\s*$", r)]
            if body:
                head = "<tr>" + "".join(f"<th>{_inline(c)}</th>" for c in cells(body[0])) + "</tr>"
                trs = "".join("<tr>" + "".join(f"<td>{_inline(c)}</td>" for c in cells(r)) + "</tr>"
                              for r in body[1:])
                out.append(f"<table>{head}{trs}</table>")
            continue
        if ln.startswith(">"):
            q = []                                    # 连续 > 行合并成一个 blockquote,而非各自成框
            while i < len(lines) and lines[i].startswith(">"):
                q.append(_inline(lines[i].lstrip("> ").rstrip())); i += 1
            out.append("<blockquote>" + "<br>".join(q) + "</blockquote>"); continue
        if re.match(r"^\s*---+\s*$", ln):
            out.append("<hr>"); i += 1; continue
        if ln.strip() == "":
            i += 1; continue
        para = [ln]; i += 1
        while i < len(lines) and lines[i].strip() and not re.match(r"^(#|```|\s*[-*]\s|\s*\d+\.\s|\||>)", lines[i]):
            para.append(lines[i]); i += 1
        out.append("<p>" + _inline(" ".join(para)) + "</p>")
    return "\n".join(out)


CSS = """
:root{--bg:#f4f2ec;--surface:#fffdf9;--line:#e6e2d8;--ink:#23211c;--muted:#8d877b;
 --accent:#345a86;--accent-soft:#eaf0f8;--radius:9px;
 --serif:Georgia,'Songti SC','Noto Serif CJK SC',serif;--sans:-apple-system,'Segoe UI','PingFang SC',sans-serif;--mono:ui-monospace,SFMono-Regular,monospace}
*{box-sizing:border-box} html,body{margin:0;height:100%}
body{font-family:var(--sans);color:var(--ink);background:var(--bg);display:flex;flex-direction:column;font-size:15px;line-height:1.62}
header.top{padding:.75rem 1.5rem;background:var(--surface);border-bottom:1px solid var(--line);display:flex;align-items:baseline;gap:.9rem}
header.top .logo{font-family:var(--serif);font-size:1.18rem;font-weight:700;cursor:pointer}
header.top .sub{color:var(--muted);font-size:.82rem}
#body{flex:1;display:flex;min-height:0}
nav{flex:0 0 236px;background:var(--surface);border-right:1px solid var(--line);overflow:auto;padding:16px 14px}
nav h5{margin:1.15rem .55rem .35rem;font-size:.69rem;letter-spacing:.1em;text-transform:uppercase;color:var(--muted)}
nav a{display:block;padding:.32rem .6rem;border-radius:6px;color:#4c473f;text-decoration:none;border-left:2px solid transparent;font-size:.9rem;cursor:pointer}
nav a:hover{background:#efece4}
nav a.active{background:var(--accent-soft);border-left-color:var(--accent);color:var(--accent);font-weight:600}
main{flex:1;overflow:auto}
.view{display:none}.view.show{display:block}
.wrap{max-width:900px;margin:0 auto;padding:30px 38px 90px}
.hero h1{font-family:var(--serif);font-size:2rem;margin:.2rem 0 .15rem}
.hero .lead{color:var(--muted);font-size:1rem;margin:.1rem 0 1.3rem}
.stats{display:flex;gap:14px;flex-wrap:wrap;margin-bottom:26px}
.stat{flex:1;min-width:118px;background:var(--surface);border:1px solid var(--line);border-radius:var(--radius);padding:.85rem 1.05rem}
.stat .n{font-family:var(--serif);font-size:1.7rem;font-weight:700;line-height:1}
.stat .l{color:var(--muted);font-size:.77rem;margin-top:.35rem}
.panel{background:var(--surface);border:1px solid var(--line);border-radius:11px;overflow:hidden;margin-bottom:34px;box-shadow:0 1px 2px rgba(40,35,25,.04)}
.panel>.head{padding:.65rem 1.1rem;border-bottom:1px solid var(--line);font-weight:600;display:flex;align-items:center;gap:.5rem;font-size:.95rem}
button.more{background:none;border:none;cursor:pointer;font:inherit;color:var(--accent);margin-left:auto;font-size:.82rem;font-weight:500}
.graphbox{display:flex;height:58vh;background:#faf9f5;position:relative}
.graphbox.full{position:fixed;inset:0;height:100vh;z-index:60;border-radius:0}
.zoomclose{display:none;position:absolute;top:10px;right:12px;z-index:61;background:#23211c;color:#fff;border:none;border-radius:7px;padding:.35rem .7rem;cursor:pointer;font-size:.82rem}
.graphbox.full .zoomclose{display:block}
.graphbox #wrap{flex:1;overflow:auto;position:relative;min-width:0}
.graphbox aside#legend{flex:0 0 198px;background:var(--surface);border-right:1px solid var(--line);padding:12px 14px;overflow:auto}
aside#legend h4{margin:.1rem 0 .55rem;font-size:.72rem;letter-spacing:.07em;text-transform:uppercase;color:var(--muted)}
.lg{display:flex;align-items:center;gap:.5rem;padding:.3rem 0;font-size:.85rem}
.lg .sw{width:12px;height:12px;border-radius:3px;flex:0 0 auto} .lg .nm{flex:1}
.lg .pg{font-size:.75rem;color:#8a857b;font-family:var(--mono)}
h2.sec{font-family:var(--serif);font-size:1.55rem;margin:.4rem 0 .8rem;padding-bottom:.35rem;border-bottom:1px solid var(--line)}
main h3,main h4{font-family:var(--serif)} main h3{font-size:1.16rem;margin:1.5rem 0 .4rem} main h4{font-size:1rem;margin:1.1rem 0 .3rem}
main p{margin:.55rem 0} main ul,main ol{margin:.5rem 0;padding-left:1.4rem} main li{margin:.2rem 0}
.cite{margin-left:.45rem;color:#cdc8bd;cursor:pointer;font-weight:400;text-decoration:none;opacity:0;transition:opacity .15s}
h2:hover .cite,h3:hover .cite,h4:hover .cite,.head:hover .cite{opacity:1}
.cite:hover{color:var(--accent)}
.ref{color:var(--accent);background:var(--accent-soft);border-radius:4px;padding:0 .32rem;font-size:.92em}
main code{background:#efece3;border-radius:4px;padding:.06rem .34rem;font-family:var(--mono);font-size:.88em}
main pre{background:#2b2823;color:#ece8df;border-radius:9px;padding:.85rem 1.1rem;overflow:auto;font-size:.86rem;line-height:1.5}
main pre code{background:none;color:inherit;padding:0}
main pre.mermaid{background:#faf9f5;color:inherit;border:1px solid var(--line);text-align:center;padding:1rem}
main table{border-collapse:collapse;width:100%;font-size:.89rem;margin:.7rem 0;border:1px solid var(--line);border-radius:8px;overflow:hidden}
main th,main td{border-bottom:1px solid var(--line);padding:.4rem .7rem;text-align:left}
main th{background:#f1eee6;font-weight:600} main tr:last-child td{border-bottom:none}
main tbody tr:nth-child(even){background:#faf8f3}
main blockquote{border-left:3px solid var(--accent);margin:.7rem 0;padding:.3rem .95rem;color:#5a5448;background:var(--accent-soft);border-radius:0 6px 6px 0}
main hr{border:none;border-top:1px solid var(--line);margin:1.6rem 0}
#menu{position:absolute;display:none;min-width:236px;max-width:340px;background:var(--surface);border:1px solid var(--line);border-radius:10px;box-shadow:0 12px 32px rgba(40,35,25,.18);padding:.7rem .85rem;font-size:.86rem;z-index:70;cursor:default}
#menu .bar{margin:-.7rem -.85rem .5rem;padding:.35rem .85rem;background:#f3f0e8;border-bottom:1px solid var(--line);border-radius:10px 10px 0 0;cursor:move;font-size:.74rem;color:var(--muted);user-select:none}
#menu h3{margin:.1rem 0 .3rem;font-size:.98rem;font-family:var(--serif)} #menu .x{float:right;cursor:pointer;color:var(--muted)}
#menu .chip{display:inline-block;padding:.05rem .5rem;border-radius:10px;font-size:.72rem;margin-right:.3rem;border:1px solid rgba(0,0,0,.08)}
#menu .muted{color:#7b766b;font-size:.79rem} #menu ul{list-style:none;padding:0;margin:.35rem 0}
#menu li{margin:.2rem 0;padding-left:1.2rem;text-indent:-1.2rem}
.st-done::before{content:"✓ ";color:#2e9e54} .st-now::before{content:"▶ ";color:#d99700}
.st-todo::before{content:"○ ";color:#9aa4b2} .st-blocked::before{content:"⛔ "}
.lk{color:var(--accent)} text{user-select:none}
#toast{position:fixed;bottom:22px;left:50%;transform:translateX(-50%);background:#23211c;color:#fff;padding:.5rem 1.1rem;border-radius:8px;opacity:0;transition:opacity .2s;pointer-events:none;font-size:.85rem}
#toast.on{opacity:.96}
"""

PAGE = """<!doctype html><html lang="zh"><head><meta charset="utf-8"><title>{title} — 项目看板</title>
<style>{css}</style></head><body>
<header class="top"><span class="logo" onclick="location.hash='overview'">{title}</span><span class="sub">项目看板 · 概览 + 文档</span></header>
<div id="body">
  <nav>{nav}</nav>
  <main>
    <div id="view-overview" class="view"><div class="wrap">
      <div class="hero"><h1>{title}</h1><p class="lead">项目背景 + 进度概览</p></div>
      {stats}
      <div class="panel">
        <div class="head">📈 任务进度图<button class="more" onclick="zoomGraph()">放大 ⤢</button></div>
        <div class="graphbox"><button class="zoomclose" onclick="zoomGraph()">✕ 退出全屏 (Esc)</button><aside id="legend"></aside><div id="wrap"><svg id="svg"></svg><div id="menu"></div></div></div>
      </div>
      {background}
    </div></div>
    {doc_views}
    <span id="title" hidden></span><span id="dot" hidden></span><span id="ts" hidden></span>
  </main>
</div>
<div id="toast">已复制引用</div>
{mermaid_lib}
<script>
{core}
const DATA={data};
data=DATA;
function showView(v){{document.querySelectorAll('.view').forEach(x=>x.classList.toggle('show',x.id==='view-'+v));
  document.querySelectorAll('nav a').forEach(a=>a.classList.toggle('active',a.getAttribute('data-v')===v));
  const m=document.querySelector('main');if(m)m.scrollTop=0;
  if(v==='overview'&&data){{setTimeout(()=>build(),10);}}
  if(window.mermaid){{try{{mermaid.run({{querySelector:'#view-'+v+' .mermaid'}});}}catch(e){{}}}}}}
function route(){{let h=decodeURIComponent(location.hash.slice(1))||'overview';let el=document.getElementById(h);
  if(el&&el.classList.contains('view')){{showView(h.replace('view-',''));return;}}
  if(el){{const view=el.closest('.view');if(view){{showView(view.id.replace('view-',''));el.scrollIntoView();return;}}}}
  showView(h);}}
window.addEventListener('hashchange',route);
function cite(id){{const url=location.href.split('#')[0]+'#'+id;try{{navigator.clipboard.writeText(url);}}catch(e){{}}
  const el=document.getElementById(id),view=el&&el.closest('.view');if(view)showView(view.id.replace('view-',''));if(el)el.scrollIntoView();
  const t=document.getElementById('toast');t.textContent='已复制引用: #'+id;t.classList.add('on');setTimeout(()=>t.classList.remove('on'),1200);}}
function zoomGraph(){{document.querySelector('.graphbox').classList.toggle('full');setTimeout(()=>{{if(data)build();}},30);}}
document.addEventListener('keydown',e=>{{if(e.key==='Escape'){{const g=document.querySelector('.graphbox');if(g&&g.classList.contains('full')){{g.classList.remove('full');setTimeout(()=>{{if(data)build();}},30);}}}}}});
route();
</script></body></html>"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("devdocs", nargs="?", default="DEVDOCS")
    ap.add_argument("-o", "--out", default=None)
    args = ap.parse_args()
    d = pathlib.Path(args.devdocs).resolve()
    if not d.exists():
        print(f"✖ not found: {d}"); return 1
    tracks = d / "tracks.json"
    data = json.loads(tracks.read_text(encoding="utf-8")) if tracks.exists() else {"tracks": {}, "nodes": []}
    title = data.get("title") or d.parent.name

    nodes = data.get("nodes", [])
    tn = len(nodes); dn = sum(1 for n in nodes if n.get("status") == "done")
    nown = sum(1 for n in nodes if n.get("status") == "now")
    stat_data = [(len(data.get("tracks", {})), "工作流"), (f"{dn}/{tn}", "节点完成"),
                 (nown, "进行中"), (len(data.get("milestones", {})), "里程碑")]
    stats = '<div class="stats">' + "".join(
        f'<div class="stat"><div class="n">{v}</div><div class="l">{l}</div></div>' for v, l in stat_data) + "</div>"

    mds = {p.stem: p for p in d.glob("*.md")}
    # background → 概览; the rest → their own views
    background = ""
    if "background" in mds:
        background = ('<section id="doc-background"><h2 class="sec">项目背景'
                      '<a class="cite" onclick="cite(\'doc-background\')">¶</a></h2>'
                      + md_to_html(mds["background"].read_text(encoding="utf-8"), "doc-background") + "</section>")

    docs = [n for n in DOC_ORDER if n in mds and n != "background"]
    docs += [n for n in sorted(mds) if n not in DOC_ORDER and n != "background"]

    nav = ['<a href="#overview" data-v="overview">🏠 概览</a>', "<h5>文档</h5>"]
    if "background" in mds:
        nav.append('<a href="#overview" data-v="overview">background(见概览)</a>')
    doc_views = []
    for name in docs:
        vid = "doc-" + slug(name)
        nav.append(f'<a href="#{vid}" data-v="{vid}">{name}</a>')
        body = md_to_html(mds[name].read_text(encoding="utf-8"), vid)
        doc_views.append(f'<div id="view-{vid}" class="view"><div class="wrap">'
                         f'<h2 class="sec">{name}<a class="cite" onclick="cite(\'{vid}\')">¶</a></h2>{body}</div></div>')

    refs = d.parent / "references"
    if refs.exists():
        def _is_secret(p):
            n = p.name.lower()
            return n.endswith(".local.md") or "secret" in n or n.startswith(".env")
        ref_mds = [p for p in sorted(refs.glob("*.md")) if not _is_secret(p)]
        ref_other = [p for p in sorted(refs.iterdir())
                     if p.is_file() and p.suffix.lower() != ".md" and not _is_secret(p)]
        parts = [md_to_html(mp.read_text(encoding="utf-8"), "ref-" + slug(mp.stem)) for mp in ref_mds]
        if ref_other:
            parts.append("<h3>文件</h3><ul>" + "".join(
                f'<li><a href="{refs.name}/{p.name}">{_html.escape(p.name)}</a></li>' for p in ref_other) + "</ul>")
        if parts:
            doc_views.append('<div id="view-references" class="view"><div class="wrap">'
                             '<h2 class="sec">参考材料<a class="cite" onclick="cite(\'references\')">¶</a></h2>'
                             + "\n".join(parts) + "</div></div>")
            nav.append('<h5>参考材料</h5><a href="#references" data-v="references">📎 参考材料</a>')

    doc_html = "\n".join(doc_views)
    mermaid_lib = ('<script src="https://cdn.jsdelivr.net/npm/mermaid@10/dist/mermaid.min.js"></script>'
                   '<script>try{mermaid.initialize({startOnLoad:false,securityLevel:"loose",theme:"neutral"});}catch(e){}</script>'
                   ) if 'class="mermaid"' in (background + doc_html) else ""

    out = pathlib.Path(args.out).resolve() if args.out else d / "index.html"
    out.write_text(PAGE.format(title=_html.escape(title), css=CSS, nav="".join(nav), stats=stats,
                               background=background, doc_views=doc_html, mermaid_lib=mermaid_lib,
                               core=SCRIPT_CORE, data=json.dumps(data, ensure_ascii=False)), encoding="utf-8")
    print(f"🖼  wrote {out}  ({out.stat().st_size // 1024} KB · 项目看板 · 无服务器)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
