#!/usr/bin/env python3
"""Install the devdocs pre-commit hook into a project's .git/hooks.

Chains with any existing pre-commit: if one is already there (and isn't ours),
it's preserved and called first, so we don't clobber other tooling (lint, etc.).

Usage:  python install_hook.py [target_repo]   (default: cwd)
"""
import pathlib
import shutil
import stat
import subprocess
import sys

MARK = "# devdocs pre-commit"


def main() -> int:
    target = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
    try:
        git_dir = subprocess.check_output(
            ["git", "-C", str(target), "rev-parse", "--git-dir"], text=True).strip()
    except subprocess.CalledProcessError:
        print(f"✖ {target} is not a git repo")
        return 1
    hooks = (target / git_dir / "hooks") if not pathlib.Path(git_dir).is_absolute() \
        else pathlib.Path(git_dir) / "hooks"
    hooks.mkdir(parents=True, exist_ok=True)
    src = pathlib.Path(__file__).parent / "git_hooks" / "pre-commit"
    dest = hooks / "pre-commit"

    if dest.exists() and MARK not in dest.read_text(encoding="utf-8", errors="ignore"):
        # preserve the existing hook, call it first
        backup = hooks / "pre-commit.precommit-prev"
        shutil.copy2(dest, backup)
        wrapper = f'#!/usr/bin/env bash\n{MARK} wrapper\n"{backup}" "$@" || exit $?\nexec "{dest}.docsystem" "$@"\n'
        shutil.copy2(src, hooks / "pre-commit.docsystem")
        (hooks / "pre-commit.docsystem").chmod(0o755)
        dest.write_text(wrapper, encoding="utf-8")
        print(f"↩ existing pre-commit preserved as {backup.name}, now chained")
    else:
        shutil.copy2(src, dest)
        print("✓ installed pre-commit hook")
    dest.chmod(dest.stat().st_mode | stat.S_IEXEC | stat.S_IXGRP | stat.S_IXOTH)
    print(f"  → {dest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
