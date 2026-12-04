#!/usr/bin/env python3
"""Doc-gap scanner — find missing/empty DEVDOCS, gather project signals, and split
each gap into "auto-draftable from the project" vs "must ask the user".

This is the deterministic half. An agent runs it, then for each gap either drafts
from the listed project signals (facts: README/structure/deps/git) or asks the
listed key questions (intent: why/assumptions/success criteria) — never inventing
intent. See references/fill-gaps.md for the agent procedure.

Usage:
    python gaps.py [project_root] [--json]
"""
import argparse
import json
import pathlib
import re
import subprocess
import sys

# doc -> (what it holds, can it be drafted from facts?, key questions to ask the user)
DOCS = {
    "DEVDOC.md":      ("入口/规矩/地图", "partial", ["团队特有约定(提交格式/命名/分支)?"]),
    "background.md":  ("为什么做", "facts+intent",
                       ["问题陈述:解决什么问题、为何现状不够?", "目标用户是谁?",
                        "成功标准(尽量可衡量)?", "Out of Scope:明确不做什么?"]),
    "architecture.md":("是什么/组件", "facts",
                       ["核心组件/分层?", "每个组件刻意不做什么(边界)?", "数据/控制怎么流动?"]),
    "deploy.md":      ("部署/运维手册", "facts+intent",
                       ["生产环境/拓扑(主机/端口/服务)?", "平台/服务器如何接入(入口、账号/项目标识、主机、方式)?",
                        "部署步骤 + 回滚怎么做?", "密钥/凭据安全存放在哪、文档只留什么定位信息?",
                        "有哪些部署坑/共享机纪律?"]),
    "decisions.md":   ("为何这么选(ADR)", "intent",
                       ["最近有哪些关键技术选型?", "每个:选了什么、否决了什么、为什么?"]),
    "terms.md":       ("术语/命名债", "facts+intent",
                       ["有哪些易混术语/缩写?", "有没有命名债(代码名≠实际含义)?"]),
    "tracks.json":    ("多轨任务链", "facts",
                       ["当前在做什么(游标)?", "有哪些并行工作流?里程碑怎么分?"]),
    "NOW.md":         ("当前游标", "facts", ["此刻在做哪一步、卡在哪、下一步?"]),
    "todo.md":        ("backlog", "facts", ["还没做的事/技术债有哪些?"]),
    "changelog.md":   ("变更日志", "facts", []),
    "bugs.md":        ("bug 记录", "facts", []),
    "risks.md":       ("风险/假设", "intent",
                       ["当前依赖哪些没验证的假设?", "哪条假设若不成立影响最大?"]),
}
PLACEHOLDER = ["[待补充]", "[这个", "[谁会", "[选了", "[为什么", "[第一个", "[功能一]",
               "[技术约束", "[怎样算", "[明确", "[组件 A]", "[它负责的]",
               "[入口", "[构建", "[放在哪", "[怎么退", "[发布"]
IGNORE_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build",
               "DEVDOCS", "references", ".idea", ".vscode", "target", ".next"}
PKG_FILES = {"package.json": "Node", "requirements.txt": "Python", "pyproject.toml": "Python",
             "go.mod": "Go", "Cargo.toml": "Rust", "pom.xml": "Java", "Gemfile": "Ruby"}


def state_of(p: pathlib.Path):
    if not p.exists():
        return "missing"
    txt = p.read_text(encoding="utf-8", errors="ignore")
    # strip HTML comments first: scaffold templates carry placeholder examples
    # inside <!-- 模板: ... --> blocks, which must not count as real placeholders
    no_comments = re.sub(r"<!--.*?-->", "", txt, flags=re.S)
    body = re.sub(r"^#.*$", "", no_comments, flags=re.M).strip()  # drop headings
    if len(body) < 40:
        return "empty"
    if any(ph in no_comments for ph in PLACEHOLDER):
        return "placeholder"
    return "ok"


def signals(root: pathlib.Path):
    sig = {}
    readmes = list(root.glob("README*")) + list(root.glob("readme*"))
    if readmes:
        sig["readme"] = {"file": readmes[0].name,
                         "head": readmes[0].read_text(encoding="utf-8", errors="ignore")[:400]}
    sig["src_dirs"] = sorted(p.name for p in root.iterdir()
                             if p.is_dir() and p.name not in IGNORE_DIRS and not p.name.startswith("."))[:12]
    sig["stack"] = sorted({lang for f, lang in PKG_FILES.items() if (root / f).exists()})
    sig["pkg_files"] = [f for f in PKG_FILES if (root / f).exists()]
    try:
        out = subprocess.check_output(["git", "-C", str(root), "log", "--oneline", "-8"],
                                      text=True, stderr=subprocess.DEVNULL)
        sig["recent_commits"] = [l for l in out.splitlines() if l][:8]
    except Exception:
        sig["recent_commits"] = []
    return sig


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("root", nargs="?", default=".")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    root = pathlib.Path(args.root).resolve()
    dd = root / "DEVDOCS"
    if not dd.exists():
        dd = root / "docs" if (root / "docs").exists() else dd

    gaps = []
    for fname, (holds, kind, qs) in DOCS.items():
        st = state_of(dd / fname)
        if st != "ok":
            gaps.append({"file": fname, "holds": holds, "state": st, "kind": kind, "ask": qs})
    sig = signals(root)

    if args.json:
        print(json.dumps({"devdocs_dir": str(dd), "gaps": gaps, "signals": sig}, ensure_ascii=False, indent=2))
        return 0

    # human report
    print(f"📁 DEVDOCS: {dd}")
    if not gaps:
        print("✅ 无缺口:所有文档齐全且非占位。"); return 0
    auto = [g for g in gaps if "facts" in g["kind"]]
    ask = [g for g in gaps if "intent" in g["kind"] or g["kind"] == "facts+intent"]
    print(f"\n⚠️  发现 {len(gaps)} 处缺口:")
    for g in gaps:
        print(f"  · {g['file']:<16} [{g['state']}]  {g['holds']}  →  {g['kind']}")
    print("\n🔍 项目信号(可用于自动起草事实部分):")
    if sig.get("readme"): print(f"  README: {sig['readme']['file']}")
    print(f"  目录: {', '.join(sig['src_dirs']) or '—'}")
    print(f"  技术栈: {', '.join(sig['stack']) or '—'}  ({', '.join(sig['pkg_files']) or '无包文件'})")
    if sig["recent_commits"]:
        print(f"  近期提交: {len(sig['recent_commits'])} 条 (用于推断 tracks/NOW/changelog)")
    print("\n🤖 自动起草(从项目事实):")
    for g in auto:
        frm = []
        if g["file"] in ("background.md", "DEVDOC.md") and sig.get("readme"): frm.append("README")
        if g["file"] == "architecture.md": frm.append("目录/依赖")
        if g["file"] == "deploy.md": frm.append("Dockerfile/compose/CI/部署脚本")
        if g["file"] in ("tracks.json", "NOW.md", "todo.md", "changelog.md"): frm.append("git log")
        print(f"  · {g['file']}  ← {', '.join(frm) or '项目结构'}")
    print("\n❓ 需向用户提问(意图,项目里查不到):")
    for g in ask:
        if g["ask"]:
            print(f"  · {g['file']}:")
            for q in g["ask"]:
                print(f"      - {q}")
    print("\n下一步(agent):对「自动起草」逐个出草稿请用户确认;对「提问」整理成清单问用户、据答补全。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
