#!/usr/bin/env python3
"""Generate a SELF-CONTAINED, interactive git-graph HTML — no server.

Reads a multi-track tracks.json, inlines the data, and writes one standalone
.html you open with file:// (no process running). Interactivity is preserved
(click a dot to toggle its card, drag the card, side legend) — only the live
polling is dropped; the data is a snapshot. Re-run to refresh, or let the git
commit hook regenerate it on every commit.

Shares the renderer with serve_gitgraph.py via gitgraph_view.py (no drift).

Usage:
    python gen_gitgraph.py [tracks.json] [-o out.html]
    # default out: alongside the json, as <name>.html
"""
import argparse
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from gitgraph_view import page  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("data", nargs="?", default="docs/tracks.json")
    ap.add_argument("-o", "--out", default=None)
    args = ap.parse_args()
    src = pathlib.Path(args.data).resolve()
    if not src.exists():
        print(f"✖ not found: {src}"); return 1
    obj = json.loads(src.read_text(encoding="utf-8"))  # validate
    out = pathlib.Path(args.out).resolve() if args.out else src.with_suffix(".html")

    boot = ("const DATA=" + json.dumps(obj, ensure_ascii=False) + ";\n"
            "data=DATA; build();")
    out.write_text(page(boot), encoding="utf-8")
    print(f"🖼  wrote {out}  ({out.stat().st_size//1024} KB, open with file://, no server)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
