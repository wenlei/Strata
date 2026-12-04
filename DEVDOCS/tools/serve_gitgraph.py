#!/usr/bin/env python3
"""LIVE git-graph view for multi-track task chains (polls the json, auto-updates).

Shares its renderer with gen_gitgraph.py via gitgraph_view.py, so the live and
static views never drift. This file only adds the fetch+poll bootstrap.

Usage:  python serve_gitgraph.py [data.json] [--port 8800]   # open http://localhost:8800
For a no-server static snapshot instead, use gen_gitgraph.py.
"""
import argparse
import http.server
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from gitgraph_view import page  # noqa: E402

SERVE_BOOT = r"""
async function tick(){
 let raw; try{raw=await (await fetch('/api/data?_='+Date.now())).text();}catch(e){return;}
 if(raw===lastRaw)return; lastRaw=raw;
 try{data=JSON.parse(raw);}catch(e){return;}
 if(data.error){$('menu').style.display='block';$('menu').innerHTML='<pre style="color:#c0392b;white-space:pre-wrap;margin:0">'+esc(data.error)+'</pre>';return;}
 build();
 if(sel){const n=(data.nodes||[]).find(x=>x.id===sel); if(n){const h=menuHTML(n,Object.keys(data.tracks)); if(h!==lastMenuH){$('menu').innerHTML=h;lastMenuH=h;}} else hideMenu();}
 const d=$('dot');d.classList.add('pulse');setTimeout(()=>d.classList.remove('pulse'),400);$('ts').textContent='更新 '+new Date().toLocaleTimeString();
}
tick(); setInterval(tick,1500);
"""
PAGE = page(SERVE_BOOT)


def make_handler(path: pathlib.Path):
    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, body, ctype):
            data = body.encode("utf-8")
            self.send_response(200); self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data))); self.send_header("Cache-Control", "no-store")
            self.end_headers(); self.wfile.write(data)

        def do_GET(self):
            if self.path.startswith("/api/data"):
                try:
                    self._send(path.read_text(encoding="utf-8"), "application/json; charset=utf-8")
                except Exception as e:
                    self._send(json.dumps({"error": f"{path.name}: {e}"}), "application/json; charset=utf-8")
            else:
                self._send(PAGE, "text/html; charset=utf-8")
    return H


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("data", nargs="?", default="docs/tracks.json")
    ap.add_argument("--port", type=int, default=8800)
    args = ap.parse_args()
    p = pathlib.Path(args.data).resolve()
    if not p.exists():
        print(f"✖ not found: {p}"); return 1
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(p))
    print(f"▶ git-graph tracks (live): http://localhost:{args.port}  (watching {p})")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
