#!/usr/bin/env python3
"""A local web page for Strata's settings: install and switch models, network, start and stop.

    CONFIG-UI.bat          (Windows)
    ./config-ui.sh         (Linux)

It listens on 127.0.0.1 by default; `--host 0.0.0.0` serves the page to this
machine's LAN and Tailscale names. It calls the checked actions of
tools/strata_mcp.py; nothing here runs a shell.
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import re
import secrets
import shlex
import shutil
import string
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOOLS = Path(__file__).resolve().parent
for _p in (TOOLS, ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import strata_mcp as mcp
from settings_accounts import ServiceAccounts, account_workspace, agent_data_dir
from serve import runconfig

DEFAULT_PORT = 8090
MAX_BODY = 1 << 20
HOSTS = ("127.0.0.1", "0.0.0.0")
ENGINE_DEFAULTS = {"spec": 4, "spec_min_p": 0.5}
DREAM_MAX_ITEMS = 400
DREAM_MAX_CHARS = 160_000
DREAM_MAX_VALUE_CHARS = 2_000
DREAM_MAX_KEY_CHARS = 200
DREAM_MAX_CHANGES = 400
DREAM_MAX_OUTPUT_TOKENS = 16_384
MERGE_MAX_VALUE_CHARS = 1_200
CONDENSE_PAGE_SIZE = 12
CONDENSE_BATCH_CHARS = 12_000
CONDENSE_MAX_CUTS = 24
MEMORY_INDEX_KEY = "index:memory-categories"
MEMORY_CATEGORIES = (
    "profile", "preference", "project", "environment",
    "reference", "issue", "contact", "general",
)
MEMORY_CATEGORY_TITLES = {
    "profile": "个人与家庭",
    "preference": "工作偏好",
    "project": "项目与任务",
    "environment": "主机/网络/工具",
    "reference": "外部资料",
    "issue": "问题与修复",
    "contact": "联系人",
    "general": "其他",
}
DREAM_SYSTEM_PROMPT = (
    "You maintain an assistant's memory. You receive session memory (term "
    "\"short\", scope \"session:<id>\") and long-term memory (term \"long\", "
    "scope \"global\").\n"
    "Do four jobs.\n"
    "1. Review every session memory. Promote one to long-term only when the "
    "user asked to remember it for later, when it is a stable preference, "
    "fact, decision, or constraint the user will need again, or when the same "
    "fact appears in several sessions or was recalled repeatedly. Do not "
    "promote transient task details, one-off errors, chat text, or facts "
    "useful only in that conversation.\n"
    "2. Make every long-term entry short and focused: one fact or one small "
    "topic per entry, as short as possible while keeping every fact, number, "
    "date, path, URL, command, name, error, uncertainty, and constraint. Every "
    "long-term value longer than 400 characters MUST be split into several "
    "short entries with their own keys; do not leave such an entry unchanged. "
    "An entry may stay unchanged only when its value is 400 characters or "
    "less. Do not merge unrelated facts into one entry.\n"
    "3. Classify every entry with exactly one category: profile (identity, "
    "family, personal facts, preferences and habits), preference (how the "
    "assistant should work), project (ongoing projects, code, tasks and plans), "
    "environment (hardware, OS, network, paths and installed tools), reference "
    "(external sources, URLs and documents), issue (bugs, incidents, root "
    "causes and fixes), contact (people and contact details), general (anything "
    "else). Use a short, stable key, for example language or nas-address. "
    "Personal facts about the user belong in profile; store one fact per "
    "entry.\n"
    "4. Merge exact duplicates, delete entries only when another operation "
    "keeps every fact from them, and return only the operations that change "
    "something. Omit a memory that stays the same. Never add a fact. Write in "
    "the original language; Chinese input stays Chinese. Never translate.\n"
    "Return JSON only, with this shape:\n"
    '{"summary":"one sentence","operations":[{"op":"update","id":"existing id",'
    '"key":"new key","value":"new value","term":"long","category":"profile",'
    '"reason":"why"},{"op":"create","key":"new key","value":"new value",'
    '"term":"long","category":"profile","session_id":"only for a short create",'
    '"reason":"why"},{"op":"delete","id":"existing id","reason":"why"}]}\n'
    "To promote, use update with term \"long\"; it becomes global. To merge, "
    "update the entry to keep, then delete the others only if every fact from "
    "them is kept. To split, update the original with one part, then create the "
    "other parts. A short create needs the session_id of an existing session "
    "memory."
)
MERGE_SYSTEM_PROMPT = (
    "You merge an assistant's long-term memories. Find groups of entries that "
    "describe the same topic, issue, project, preference, or person. Merge each "
    "group into ONE short entry. Keep every fact, number, date, path, URL, "
    "command, name, error, uncertainty, and constraint. Never add a fact. Do "
    "not merge unrelated topics. The merged value must be 1,200 characters or "
    "less; if a group cannot fit, leave it unmerged. Use the group's category "
    "and a short, stable key.\n"
    "The first id in each group is the entry to keep; the other ids in that "
    "group will be deleted after the merge, so the merged value must keep every "
    "fact from all of them. Return JSON only, with this shape:\n"
    '{"operations":[{"op":"merge","ids":["id-1","id-2"],"key":"merged-key",'
    '"value":"merged value","category":"issue","reason":"same issue"}]}\n'
    "Include every group you can merge. Do not include a group of one entry."
)
CONCISE_SYSTEM_PROMPT = (
    "Choose split points in saved memories containing independent facts, including short Chinese "
    "sentences, numbered lists and semicolon-separated statements. Keep qualifications and examples "
    "with their fact. Omit a single coherent fact, even if it lists several items. Never rewrite text. "
    "For each part AFTER the first, copy its exact first few words as a unique start marker and give "
    "that part a distinct short descriptive key in the original language. All parts must be in source "
    "order, with at most 400 characters in each. For numbered lists include the list marker. "
    "Optionally classify each independent part as profile, preference, project, environment, reference, "
    "issue, contact or general. The outer category applies only to the FIRST part; each cut's category "
    "applies only to the part that starts there. Omit a category to keep the original. "
    'Return only {"operations":[{"id":"existing id","category":"preference","cuts":[{"start":"exact '
    'unique prefix of second fact","key":"new key","category":"project"}]}]}. '
    'If no reliable split exists, return {"operations":[]}.'
)
CLASSIFY_SYSTEM_PROMPT = (
    "You classify an assistant's saved memories. Assign exactly one category "
    "to every memory you receive.\n"
    "Categories: profile (identity, family, personal facts, preferences and "
    "habits), preference (how the assistant should work), project (ongoing "
    "projects, code, tasks and plans), environment (hardware, OS, network, "
    "paths and installed tools), reference (external sources, URLs and "
    "documents), issue (bugs, incidents, root causes and fixes), contact "
    "(people and contact details), general (anything else).\n"
    "Personal facts about the user belong in profile. Do not change a key or a "
    "value. Return JSON only, with this shape:\n"
    '{"operations":[{"op":"update","id":"existing id","category":"profile"}]}'
)
_FOLDER_LOCK = threading.Lock()


def lan_addresses() -> list[str]:
    found = set()
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("8.8.8.8", 80))
            found.add(s.getsockname()[0])
        finally:
            s.close()
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            found.add(info[4][0])
    except OSError:
        pass
    out = []
    for ip in found:
        if ip.startswith(("127.", "169.254.", "0.")):
            continue
        try:
            socket.inet_aton(ip)
        except OSError:
            continue
        out.append(ip)
    return sorted(out, key=lambda x: tuple(int(p) for p in x.split(".")))


def lan_urls(port: int) -> list[str]:
    return [f"http://{ip}:{port}" for ip in lan_addresses()]


class EngineUpdateProgress:
    def __init__(self):
        self.lock = threading.Lock()
        self.file = None
        self.data = self._state("idle", "idle")

    @staticmethod
    def _state(state, stage, message="", result=None):
        return {"state": state, "stage": stage, "component": "", "bytes_done": None,
                "bytes_total": None, "message": message, "result": result}

    def begin(self, progress_file):
        with self.lock:
            if self.data["state"] == "running":
                raise ValueError("An engine update is already in progress.")
            self.file = progress_file
            self.data = self._state("running", "checking")

    def phase(self, stage):
        with self.lock:
            self.data["stage"] = stage

    def finish(self, state, message="", result=None):
        with self.lock:
            self.file = None
            self.data = self._state(state, state, message, result)

    def snapshot(self):
        with self.lock:
            data = self.data.copy()
            if data["stage"] == "installing" and self.file is not None:
                try:
                    event = json.loads(self.file.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    return data
                if isinstance(event, dict) and event.get("stage") in ("downloading", "verifying", "installing"):
                    if event.get("component") in ("control", "engine"):
                        data.update(stage=event["stage"], component=event["component"])
                        for key in ("bytes_done", "bytes_total"):
                            value = event.get(key)
                            if type(value) is int and value >= 0:
                                data[key] = value
            return data


class App:
    def __init__(self, root: Path, port: int):
        self.root = root.resolve()
        self.port = port
        self.strata = mcp.Strata(self.root)
        self.tools = mcp.Tools(self.strata)
        self.token = secrets.token_urlsafe(32)
        self.accounts = ServiceAccounts(self._agent_data_dir(), account_workspace())
        self._state_lock = threading.Lock()
        self.engine_update = EngineUpdateProgress()
        self._state = None
        self._state_at = 0.0
        base = Path(os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_DATA_HOME")
                    or (Path.home() / ".local" / "share"))
        self.store_dir = base / "Strata" / "config-ui"
        self.store_dir.mkdir(parents=True, exist_ok=True)
        # Live console: only a server this page started has its stdout attached here.
        self._console_lines: list[str] = []
        self._console_seq = 0
        self._console_base = 0
        self._console_lock = threading.Lock()
        self._console_proc: subprocess.Popen | None = None
        self._console_log = self.root / ".strata-mcp" / "server.log"
        self._comfy_lock = threading.Lock()
        self._comfy_proc: subprocess.Popen | None = None
        self._comfy_log = None

    def state(self, fresh: bool = False) -> dict:
        with self._state_lock:
            if not fresh and self._state and time.time() - self._state_at < 4:
                return self._state
            status = self.tools.strata_status(hardware=True)
            models = self.tools.strata_models()
            installed = status.get("installed") or self.strata.installed()
            lan = {}
            ports = {m.get("port") for m in installed.get("models", []) if isinstance(m.get("port"), int)}
            for p in sorted(ports):
                lan[p] = lan_urls(p)
            self._state = {"status": status, "models": models, "installed": installed,
                           "image_models": self.image_models(), "lan": lan}
            self._state_at = time.time()
            return self._state

    @staticmethod
    def _image_role(name: str) -> str:
        lower = name.lower()
        if "vae" in lower:
            return "VAE"
        if "text" in lower or "clip" in lower or "encoder" in lower:
            return "Text encoder"
        return "Support"

    @staticmethod
    def _is_image_model_dir(path: Path) -> bool:
        try:
            names = {child.name.lower() for child in path.iterdir() if child.is_dir()}
        except OSError:
            return False
        return any(path.glob("*.gguf")) or bool(
            names & {"diffusion_models", "text_encoders", "vae", "unet", "checkpoints"}
        )

    @staticmethod
    def _comfy_status(probe: bool = True) -> dict:
        url = os.environ.get("STRATA_COMFYUI_URL", "http://127.0.0.1:8188").strip().rstrip("/")
        out = {"url": url, "running": False, "queue": None}
        if not probe:
            return out
        parsed = urllib.parse.urlsplit(url)
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        try:
            with socket.create_connection((host, port), timeout=0.35):
                pass
        except OSError:
            return out
        status, body = mcp.http_json(url + "/system_stats", timeout=1.5)
        if status == 200 and isinstance(body, dict):
            out["running"] = True
            info = body.get("exec_info") if isinstance(body.get("exec_info"), dict) else {}
            queue = info.get("queue_remaining")
            if isinstance(queue, int):
                out["queue"] = queue
        return out

    @staticmethod
    def _image_model_roots() -> list[Path]:
        configured = os.environ.get("STRATA_IMAGE_MODELS_DIR", "").strip()
        if configured:
            return [Path(configured).expanduser()]
        roots = [Path.home() / "lumWorkspace" / "models"]
        for comfy in (
            Path.home() / "ComfyUI-portable" / "ComfyUI_windows_portable" / "ComfyUI",
            Path.home() / "ComfyUI",
        ):
            extra = comfy / "extra_model_paths.yaml"
            try:
                text = extra.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for line in text.splitlines():
                match = re.match(r"\s*base_path\s*:\s*(.+?)\s*(?:#.*)?$", line)
                if match:
                    value = match.group(1).strip().strip("'\"")
                    if value:
                        roots.append(Path(value).expanduser())
        return list(dict.fromkeys(roots))

    def _scan_image_root(self, root: Path) -> list[dict]:
        if not root.is_dir():
            return []
        if self._is_image_model_dir(root):
            directories = [root]
        else:
            directories = [p for p in root.iterdir() if p.is_dir() and self._is_image_model_dir(p)]
        found = []
        for directory in directories:
            variants, shared, total = [], [], 0
            for path in sorted(directory.rglob("*"), key=lambda item: str(item).lower()):
                if not path.is_file() or path.suffix.lower() not in (".gguf", ".safetensors", ".pt", ".pth", ".bin"):
                    continue
                try:
                    size = path.stat().st_size
                except OSError:
                    continue
                total += size
                relative = str(path.relative_to(directory)).lower()
                item = {"file": path.name, "gb": round(size / 1e9, 2)}
                if path.suffix.lower() == ".gguf":
                    label = path.stem
                    for prefix in (directory.name.lower() + "-", "qwen-image-2.1-uc-", "qwen-image-2.1-"):
                        if label.lower().startswith(prefix):
                            label = label[len(prefix):]
                            break
                    item.update({"label": label or path.stem,
                                 "default": "q4" in label.lower() and "q8" not in label.lower()})
                    variants.append(item)
                else:
                    if "vae" in relative:
                        role = "VAE"
                    elif "text" in relative or "clip" in relative or "encoder" in relative:
                        role = "Text encoder"
                    else:
                        role = self._image_role(path.name)
                    item.update({"role": role})
                    shared.append(item)
            if variants:
                found.append({
                    "name": "Qwen-Image-2.1" if "qwen-image" in directory.name.lower() else directory.name,
                    "path": str(directory),
                    "variants": variants,
                    "shared": shared,
                    "total_gb": round(total / 1e9, 2),
                    "ready": bool(variants) and any(x.get("role") == "Text encoder" for x in shared)
                             and any(x.get("role") == "VAE" for x in shared),
                })
        return found

    def image_models(self, probe: bool = True) -> dict:
        """Qwen-Image-2.1 files on disk and the ComfyUI server that runs them."""
        roots = self._image_model_roots()
        comfy = self._comfy_status(probe)
        root = roots[0] if roots else Path.home() / "lumWorkspace" / "models"
        found = []
        for candidate in roots:
            found = self._scan_image_root(candidate)
            if found:
                root = candidate
                break
        for model in found:
            model["comfyui"] = comfy
        managed = bool(self._comfy_proc and self._comfy_proc.poll() is None)
        comfy["managed"] = managed
        comfy["starting"] = managed and not comfy.get("running")
        if managed:
            comfy["pid"] = self._comfy_proc.pid
        return {"directory": str(root), "models": found, "comfyui": comfy}

    def _comfy_launch(self) -> tuple[list[str], Path] | None:
        configured = os.environ.get("STRATA_COMFYUI_BAT", "").strip()
        candidates = [Path(configured).expanduser()] if configured else []
        candidates.extend([
            Path.home() / "ComfyUI-portable" / "ComfyUI_windows_portable" / "run_nvidia_gpu.bat",
            Path.home() / "ComfyUI" / "run_nvidia_gpu.bat",
        ])
        for candidate in candidates:
            if candidate.is_file():
                return [os.environ.get("COMSPEC", "cmd.exe"), "/c", str(candidate)], candidate.parent
        command = os.environ.get("STRATA_COMFYUI_COMMAND", "").strip()
        if command:
            return shlex.split(command, posix=os.name != "nt"), Path.cwd()
        return None

    def start_comfyui(self) -> dict:
        with self._comfy_lock:
            status = self._comfy_status()
            if status.get("running"):
                return {**status, "managed": False, "starting": False}
            if self._comfy_proc is not None and self._comfy_proc.poll() is None:
                return {**status, "managed": True, "starting": True, "pid": self._comfy_proc.pid}
            if self._comfy_log is not None:
                self._comfy_log.close()
                self._comfy_log = None
            launch = self._comfy_launch()
            if launch is None:
                raise ValueError(
                    "ComfyUI launcher not found. Set STRATA_COMFYUI_BAT to run_nvidia_gpu.bat "
                    "or STRATA_COMFYUI_COMMAND to the launch command."
                )
            command, cwd = launch
            log_path = self.store_dir / "comfyui.log"
            log = open(log_path, "ab", buffering=0)
            flags = 0
            if os.name == "nt":
                flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
            try:
                self._comfy_proc = subprocess.Popen(
                    command,
                    cwd=str(cwd),
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    creationflags=flags,
                )
            except OSError as error:
                log.close()
                self._comfy_proc = None
                raise ValueError(f"cannot start ComfyUI: {error}") from error
            self._comfy_log = log
            deadline = time.time() + 12
            while time.time() < deadline:
                status = self._comfy_status()
                if status.get("running") or self._comfy_proc.poll() is not None:
                    break
                time.sleep(0.5)
            status = self._comfy_status()
            managed = bool(self._comfy_proc and self._comfy_proc.poll() is None)
            status["managed"] = managed
            status["starting"] = managed and not status.get("running")
            status["pid"] = self._comfy_proc.pid if self._comfy_proc else None
            status["log"] = str(log_path)
            if self._comfy_proc and self._comfy_proc.poll() is not None:
                status["error"] = (
                    f"ComfyUI exited with code {self._comfy_proc.returncode}; see {log_path}"
                )
            return status

    def stop_comfyui(self) -> dict:
        with self._comfy_lock:
            proc = self._comfy_proc
            if proc is None or proc.poll() is not None:
                if self._comfy_status().get("running"):
                    raise ValueError(
                        "ComfyUI was started outside Lum Config; close it from its own window."
                    )
                return {**self._comfy_status(), "managed": False, "starting": False}
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                    capture_output=True,
                    check=False,
                )
            else:
                proc.terminate()
            try:
                proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                if os.name != "nt":
                    proc.kill()
            if self._comfy_log is not None and proc.poll() is not None:
                self._comfy_log.close()
                self._comfy_log = None
            self._comfy_proc = None
            status = self._comfy_status()
            deadline = time.time() + 8
            while status.get("running") and time.time() < deadline:
                time.sleep(0.5)
                status = self._comfy_status()
            return {**status, "managed": False, "starting": False}

    @staticmethod
    def _keys(cfg: dict) -> list[str]:
        value = cfg.get("api_key")
        if isinstance(value, (list, tuple)):
            return [str(k).strip() for k in value if str(k).strip()]
        if value is None or value == "":
            return []
        return [k.strip() for k in str(value).split(",") if k.strip()]

    @staticmethod
    def _mask(key: str) -> str:
        key = str(key)
        if len(key) <= 8:
            return key[:2] + "…" + key[-2:] if len(key) > 4 else "…"
        return key[:4] + "…" + key[-4:]

    @staticmethod
    def _store_keys(cfg: dict, keys: list[str]) -> None:
        if not keys:
            cfg.pop("api_key", None)
        elif len(keys) == 1:
            cfg["api_key"] = keys[0]
        else:
            cfg["api_key"] = keys

    def config(self, model: str) -> dict:
        path = self.strata.find_config(model)
        cfg = self.strata.read_config(path)
        desc = self.strata.describe_config(path)
        port = int(cfg.get("port") or mcp.DEFAULT_PORT)
        keys = self._keys(cfg)
        return {"model": desc["model"], "file": path.name, "model_name": cfg.get("model_name"),
                "host": cfg.get("host") or "127.0.0.1", "port": port,
                "api_key_set": bool(keys), "api_key_count": len(keys),
                "api_keys": [{"index": i, "label": f"Key {i + 1}", "masked": self._mask(k)}
                             for i, k in enumerate(keys)],
                "context": desc.get("context"),
                "images": desc.get("images"), "kv": desc.get("kv"), "gpu": desc.get("gpu"),
                "low_ram": desc.get("low_ram"), "ready": desc.get("ready"),
                "missing_files": desc.get("missing_files"), "start_script": desc.get("start_script"),
                "chat_url": f"http://127.0.0.1:{port}/", "lan_urls": lan_urls(port)}

    def _components_dir(self) -> Path:
        explicit = os.environ.get("STRATA_COMPONENTS_DIR", "").strip()
        if explicit:
            return Path(explicit).expanduser()
        if os.name == "nt":
            base = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
            return base / "Strata" / "components"
        return Path(os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local" / "share")) / "strata" / "components"

    def _engine_registry_path(self) -> Path:
        return self.store_dir / "engines.json"

    def _engine_registry(self) -> dict:
        try:
            data = json.loads(self._engine_registry_path().read_text(encoding="utf-8-sig"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _active_model_config(self) -> tuple[Path | None, dict]:
        try:
            path = self.strata.find_config(None)
        except (mcp.ToolError, ValueError):
            return None, {}
        return path, self.strata.read_config(path)

    @staticmethod
    def _engine_json(path: Path) -> dict:
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    @staticmethod
    def _same_path(left: str | Path, right: str | Path) -> bool:
        try:
            return os.path.normcase(os.path.realpath(str(left))) == os.path.normcase(
                os.path.realpath(str(right))
            )
        except (OSError, ValueError):
            return False

    def _engine_entry(
        self,
        path: Path,
        *,
        identity: str,
        kind: str,
        label: str,
        active_config: Path | None,
        active_cfg: dict,
    ) -> dict | None:
        path = path.expanduser()
        if not path.is_dir():
            return None
        build = self._engine_json(path / "BUILD.json")
        manifest = self._engine_json(path / "engine-component.json")
        entrypoint = str(manifest.get("entrypoint") or ("strata.exe" if os.name == "nt" else "strata"))
        exe = path / entrypoint
        if not exe.is_file():
            return None
        active_exe = str(active_cfg.get("exe") or "")
        active_path = Path(active_exe) if active_exe else None
        if active_path is not None and not active_path.is_absolute():
            active_path = self.root / active_path
        active = active_path is not None and self._same_path(path, active_path.parent)
        vision_name = "strata-vision.exe" if os.name == "nt" else "strata-vision"
        vision = path / vision_name
        version = str(build.get("version") or manifest.get("version") or "")
        entry = {
            "id": identity,
            "label": label,
            "kind": kind,
            "path": str(path),
            "entrypoint": entrypoint,
            "exe": str(exe),
            "vision": str(vision) if vision.is_file() else None,
            "version": version or "unknown",
            "source": build.get("source") or manifest.get("source") or "",
            "commit": build.get("commit") or manifest.get("build_id") or "",
            "backend": build.get("backend") or manifest.get("backend") or "",
            "archs": build.get("archs") or manifest.get("archs") or [],
            "active": active,
            "running": False,
        }
        if active_config is not None:
            entry["config"] = active_config.name
        return entry

    def engines(self) -> dict:
        active_config, active_cfg = self._active_model_config()
        status = self.tools.strata_status(hardware=False)
        running = bool(status.get("running"))
        source = self.root / "engine"
        candidates: list[tuple[Path, str, str, str]] = [
            (source, "source", "source", "Source engine"),
        ]
        registry = self._engine_registry()
        for item in registry.get("paths", []):
            if not isinstance(item, dict):
                continue
            raw = str(item.get("path") or "").strip()
            if not raw:
                continue
            path = Path(raw)
            digest = hashlib.sha1(str(path).lower().encode("utf-8")).hexdigest()[:10]
            candidates.append((path, f"custom:{digest}", "custom", str(item.get("label") or path.name)))
        component_root = self._components_dir() / "engine"
        if component_root.is_dir():
            for path in sorted(component_root.iterdir()):
                if path.is_dir() and not path.name.startswith("."):
                    candidates.append((path, f"component:{path.name}", "component", f"Control · {path.name}"))
        for path in sorted(self.root.glob("engine-*-backup")):
            if path.is_dir():
                candidates.append((path, f"backup:{path.name}", "backup", f"Backup · {path.name}"))
        found: list[dict] = []
        seen: set[str] = set()
        for path, identity, kind, label in candidates:
            try:
                key = os.path.normcase(os.path.realpath(str(path)))
            except (OSError, ValueError):
                continue
            if key in seen:
                continue
            have = self._engine_entry(
                path, identity=identity, kind=kind, label=label,
                active_config=active_config, active_cfg=active_cfg,
            )
            if have is not None:
                seen.add(key)
                found.append(have)
        found.sort(key=lambda item: (not item["active"], item["kind"] != "source", item["label"].lower()))
        active = next((item for item in found if item["active"]), None)
        servers = [item for item in status.get("running") or [] if isinstance(item, dict)]
        known = {str(server.get("engine_version") or "") for server in servers} - {""}
        for item in found:
            matches = [server for server in servers if str(server.get("engine_version") or "") == item["version"]]
            if matches:
                item["running"] = True
                item["model"] = matches[0].get("model")
                item["loaded"] = matches[0].get("loaded", True)
                port = next((server.get("port") for server in matches
                             if isinstance(server.get("port"), int)), None)
                if port is not None:
                    item["port"] = port
        if active is not None and running and not known and servers:
            active["running"] = True
            active["model"] = servers[0].get("model")
            active["loaded"] = servers[0].get("loaded", True)
            ports = [server.get("port") for server in servers if isinstance(server.get("port"), int)]
            if ports:
                active["port"] = ports[0]
        loading = status.get("loading")
        loading = ({
            "model": loading.get("model"),
            "port": loading.get("port"),
            "last_log_line": loading.get("last_log_line"),
        } if isinstance(loading, dict) else None)
        return {
            "engines": found,
            "active": active["id"] if active else None,
            "active_config": active_config.name if active_config else None,
            "running": running,
            "loading": loading,
            "control_components": str(self._components_dir()),
        }

    def activate_engine(self, body: dict) -> dict:
        engine_id = str(body.get("id") or "").strip()
        if not engine_id:
            raise ValueError("engine id is required")
        engines = self.engines().get("engines") or []
        target = next((item for item in engines if item["id"] == engine_id), None)
        if target is None:
            raise ValueError(f"engine not found: {engine_id}")
        model = str(body.get("model") or "").strip() or None
        path = self.strata.find_config(model)
        cfg = self.strata.read_config(path)
        cfg["exe"] = target["exe"]
        vision = cfg.get("vision")
        if target.get("vision") and isinstance(vision, dict):
            vision["exe"] = target["vision"]
        self._write_config(path, cfg)
        return {
            "activated": engine_id,
            "model": path.stem[len("strata-"):],
            "config": path.name,
            "exe": target["exe"],
            "restart_required": bool(engines and self.tools.strata_status(hardware=False).get("running")),
        }

    def delete_engine(self, body: dict) -> dict:
        engine_id = str(body.get("id") or "").strip()
        if not engine_id:
            raise ValueError("engine id is required")
        engines = self.engines().get("engines") or []
        target = next((item for item in engines if item["id"] == engine_id), None)
        if target is None:
            raise ValueError(f"engine not found: {engine_id}")
        if target.get("active"):
            raise ValueError("the engine in use cannot be deleted")
        status = self.tools.strata_status(hardware=False)
        servers = [item for item in status.get("running") or [] if isinstance(item, dict)]
        version = str(target.get("version") or "")
        used = [server for server in servers if version and str(server.get("engine_version") or "") == version]
        if target.get("running") or used:
            ports = ", ".join(str(server.get("port")) for server in (used or servers) if server.get("port"))
            raise ValueError(
                f"the model server on port {ports or '?'} is still using {version or 'this engine'}; "
                "close it before deleting this engine"
            )
        path = Path(target["path"]).expanduser().resolve()
        kind = str(target.get("kind") or "")
        if kind == "custom":
            data = self._engine_registry()
            items = [item for item in data.get("paths", [])
                     if not (isinstance(item, dict) and self._same_path(item.get("path", ""), path))]
            if len(items) == len(data.get("paths", [])):
                raise ValueError("that custom engine is not in the registry")
            data["paths"] = items
            self._engine_registry_path().write_text(
                json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
            )
            return {"deleted": engine_id, "path": str(path), "files": False}
        if kind == "source":
            if path != (self.root / "engine").resolve():
                raise ValueError("that source engine path is not the Strata engine folder")
        elif kind == "component":
            base = (self._components_dir() / "engine").resolve()
            if path.parent != base or path.name.startswith("."):
                raise ValueError("that component path is not a Control engine folder")
        elif kind == "backup":
            if path.parent != self.root.resolve() or not (
                path.name.startswith("engine-") and path.name.endswith("-backup")
            ):
                raise ValueError("that backup path is not a Strata engine backup folder")
        else:
            raise ValueError("that engine cannot be deleted")
        shutil.rmtree(path)
        return {"deleted": engine_id, "path": str(path), "files": True}

    def add_engine_path(self, body: dict) -> dict:
        raw = str(body.get("path") or "").strip()
        if not raw:
            raise ValueError("engine path is required")
        path = Path(raw).expanduser()
        entry = self._engine_entry(
            path, identity="check", kind="custom", label=path.name,
            active_config=None, active_cfg={},
        )
        if entry is None:
            raise ValueError("that folder has no BUILD.json or engine entrypoint")
        data = self._engine_registry()
        items = data.get("paths") if isinstance(data.get("paths"), list) else []
        if not any(isinstance(item, dict) and self._same_path(item.get("path", ""), path) for item in items):
            items.append({"path": str(path), "label": str(body.get("label") or path.name)})
        data["paths"] = items
        self._engine_registry_path().write_text(
            json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
        )
        return self.engines()

    def register_engine_to_control(self, body: dict | None = None) -> dict:
        body = body or {}
        source = self.root / "engine"
        engine_id = str(body.get("id") or "source").strip()
        if engine_id != "source":
            entries = self.engines().get("engines") or []
            target = next((item for item in entries if item["id"] == engine_id), None)
            if target is None:
                raise ValueError(f"engine not found: {engine_id}")
            source = Path(target["path"])
        manifest_path = source / "engine-component.json"
        manifest = self._engine_json(manifest_path)
        if not manifest:
            raise ValueError("the source engine has no engine-component.json; update it first")
        version = str(manifest.get("version") or "").strip()
        platform = str(manifest.get("platform") or "").strip()
        backend = str(manifest.get("backend") or "").strip()
        if not version or not platform or not backend:
            raise ValueError("the engine component manifest is incomplete")
        variant = str(manifest.get("variant") or "").strip()
        folder = f"{version}-{platform}-{backend}" + (f"-{variant}" if variant else "")
        base = self._components_dir() / "engine"
        target = base / folder
        marker = target / ".lum-source.json"
        if target.exists() and not marker.is_file():
            target = base / f"{folder}-lum"
            marker = target / ".lum-source.json"
        if target.exists():
            if not marker.is_file():
                raise ValueError(f"a Control engine already exists at {target}")
            shutil.rmtree(target)
        target.mkdir(parents=True, exist_ok=True)
        linked = 0
        copied = 0
        try:
            files = manifest.get("files")
            if not isinstance(files, list) or not files:
                raise ValueError("the engine component manifest lists no files")
            for item in files:
                if not isinstance(item, dict):
                    raise ValueError("the engine component manifest has a bad file entry")
                rel = str(item.get("path") or "").replace("\\", "/")
                if not rel or rel.startswith("/") or ".." in Path(rel).parts:
                    raise ValueError("the engine component manifest has an unsafe path")
                src = source / rel
                if not src.is_file():
                    raise ValueError(f"the source engine is missing {rel}")
                dst = target / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                try:
                    os.link(src, dst)
                    linked += 1
                except OSError:
                    shutil.copy2(src, dst)
                    copied += 1
            shutil.copy2(manifest_path, target / manifest_path.name)
            (target / ".lum-source.json").write_text(
                json.dumps({"source": str(source), "registered_at": time.time()}, indent=1),
                encoding="utf-8",
            )
            from strata_control import engine_component as ec
            component = ec.read_manifest(target)
            ec.verify(component, full=True)
        except Exception:
            shutil.rmtree(target, ignore_errors=True)
            raise
        return {
            "registered": str(target),
            "source": str(source),
            "version": version,
            "hardlinks": linked,
            "copied": copied,
            "control_visible": True,
        }

    def check_engine_update(self) -> dict:
        report = self._update_json(["--check"], timeout=90)
        engine = report.get("engine") or {}
        offered = engine.get("offered") or {}
        control = report.get("control") or {}
        current = str((engine.get("installed") or {}).get("version") or "")
        latest = str(offered.get("version") or "")
        return {
            "current": current,
            "latest": latest,
            "engine_status": engine.get("status"),
            "engine_note": engine.get("note") or engine.get("problem") or "",
            "update_available": engine.get("status") in ("available", "install"),
            "download_bytes": engine.get("download_bytes") or offered.get("size") or 0,
            "control_current": str(control.get("installed") or ""),
            "control_latest": str(control.get("offered") or ""),
            "control_update_available": control.get("status") in ("available", "install"),
            "source": "signed update feed",
        }

    def _update_json(self, args: list[str], timeout: float | None = None, progress_file: Path | None = None) -> dict:
        command = [sys.executable, str(self.root / "strata.py"), "update", *args, "--output", "json"]
        env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
        if progress_file is not None:
            env["STRATA_SETTINGS_UPDATE_PROGRESS"] = str(progress_file)
        try:
            done = subprocess.run(
                command, cwd=str(self.root), capture_output=True, encoding="utf-8", errors="replace",
                env=env, timeout=timeout,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except subprocess.TimeoutExpired:
            raise ValueError(f"the update command timed out after {timeout:g} seconds") from None
        text = (done.stdout or "").strip()
        start, end = text.find("{"), text.rfind("}")
        if start < 0 or end < start:
            raise ValueError((done.stderr or text or "the update returned no JSON").strip()[:500])
        report = json.loads(text[start:end + 1])
        if done.returncode or not report.get("ok"):
            failed = [str(item["error"]) for item in report.get("results") or [] if item.get("error")]
            message = (report.get("error") or {}).get("message") or "; ".join(failed) or done.stderr or "the update failed"
            raise ValueError(str(message).strip()[:500])
        return report

    def _engine_config_exe(self, value) -> Path | None:
        text = str(value or "").strip()
        if not text or text.startswith("component:"):
            return None
        path = Path(text)
        if not path.is_absolute():
            path = self.root / path
        try:
            return path.resolve()
        except OSError:
            return path

    def _switch_model_engines(self, new_exe: Path, old_roots: set[Path]) -> list[str]:
        vision_name = "strata-vision.exe" if os.name == "nt" else "strata-vision"
        new_vision = new_exe.parent / vision_name
        changed = []
        for path in self.strata.configs():
            cfg = self.strata.read_config(path)
            target = self._engine_config_exe(cfg.get("exe"))
            if target is None or target.parent not in old_roots:
                continue
            cfg["exe"] = str(new_exe)
            vision = cfg.get("vision")
            if isinstance(vision, dict) and vision.get("exe"):
                existing = self._engine_config_exe(vision.get("exe"))
                if existing is not None and existing.parent in old_roots and new_vision.is_file():
                    vision["exe"] = str(new_vision)
            self._write_config(path, cfg)
            changed.append(path.name)
        return changed

    def _stop_servers(self, servers: list[dict]) -> list[dict]:
        stopped = []
        for server in servers:
            port = server.get("port")
            if not isinstance(port, int):
                continue
            result = self.stop({"port": port})
            summary = result.get("summary") if isinstance(result, dict) else ""
            stopped.append({"port": port, "model": server.get("model"), "summary": summary})
        return stopped

    def _restart_servers(self, stopped: list[dict], configs: list[tuple[Path, dict]]) -> list[dict]:
        started = []
        for server in stopped:
            port = server.get("port")
            path = None
            for config_path, cfg in configs:
                if int(cfg.get("port") or 0) == port and (
                    not server.get("model") or cfg.get("model_name") == server.get("model")
                ):
                    path = config_path
                    break
            if path is None:
                path = next((p for p, cfg in configs if int(cfg.get("port") or 0) == port), None)
            if path is None:
                started.append({"port": port, "error": f"No model configuration found for port {port}."})
                continue
            model = path.stem[len("strata-"):]
            try:
                result = self.tools.strata_start(model=model, port=port, wait_seconds=120)
                started.append({"model": model, "port": port,
                                "loading": bool(result.get("loading")),
                                "summary": result.get("summary") if isinstance(result, dict) else "started"})
            except (mcp.ToolError, ValueError) as exc:
                started.append({"model": model, "port": port, "error": str(exc)})
        return started

    def update_engine(self) -> dict:
        with tempfile.TemporaryDirectory(prefix="strata-update-progress-") as folder:
            progress_file = Path(folder) / "progress.json"
            self.engine_update.begin(progress_file)
            try:
                result = self._run_engine_update(progress_file)
            except Exception as exc:
                self.engine_update.finish("error", str(exc))
                raise
            failures = [item["error"] for item in result["restarted"] if item.get("error")]
            self.engine_update.finish("error" if failures else "done", " / ".join(failures), result)
            return result

    def _run_engine_update(self, progress_file: Path) -> dict:
        status = self.tools.strata_status(hardware=False)
        servers = [item for item in status.get("running") or [] if isinstance(item, dict)]
        loading = status.get("loading")
        if isinstance(loading, dict) and loading.get("port") and not any(
            item.get("port") == loading["port"] for item in servers
        ):
            servers.append(loading)
        configs = [(path, self.strata.read_config(path)) for path in self.strata.configs()]
        check = self._update_json(["--check"], timeout=90)
        engine_check = check.get("engine") or {}
        control_check = check.get("control") or {}
        engine_available = engine_check.get("status") in ("available", "install")
        control_available = control_check.get("status") in ("available", "install")
        before = str((engine_check.get("installed") or {}).get("version") or "")
        control_before_check = str(control_check.get("installed") or "")
        if not engine_available and not control_available:
            return {
                "ok": True,
                "status": engine_check.get("status") or "current",
                "before": before,
                "after": before,
                "control": {"status": control_check.get("status") or "current",
                            "before": control_before_check, "after": control_before_check},
                "configs_switched": [],
                "restarted": [],
                "detail": engine_check.get("note") or engine_check.get("problem")
                          or control_check.get("note") or engine_check.get("status") or "",
            }
        stopped = []
        try:
            if servers:
                self.engine_update.phase("stopping")
            for server in servers:
                stopped.extend(self._stop_servers([server]))
            self.engine_update.phase("installing")
            report = self._update_json([], progress_file=progress_file)
            self.engine_update.phase("applying")
            result = self._apply_engine_update(report, engine_check, before, control_before_check)
        finally:
            if stopped:
                self.engine_update.phase("restarting")
            restarted = self._restart_servers(stopped, configs)
        return {**result, "restarted": restarted}

    def _apply_engine_update(
        self, report: dict, engine_check: dict, before: str, control_before_check: str,
    ) -> dict:
        results = report.get("results") or []
        engine = next((item for item in results if item.get("component") == "engine"), {})
        control = next((item for item in results if item.get("component") == "control"), {})
        before_engine = str((engine.get("installed_before") or {}).get("version") or before)
        after_engine = str((engine.get("installed_after") or {}).get("version") or before_engine)
        changed: list[str] = []
        target = engine.get("installed_after") or engine.get("installed_before") or engine_check.get("installed") or {}
        folder = str(target.get("folder") or "").strip()
        if folder:
            components_engine = (self._components_dir() / "engine").resolve()
            new_root = components_engine / folder
            new_exe = None
            entry = next((item for item in self.engines().get("engines", [])
                          if item["id"] == f"component:{folder}"), None)
            if entry is not None:
                new_exe = Path(entry["exe"])
            else:
                manifest = self._engine_json(new_root / "engine-component.json")
                name = str(manifest.get("entrypoint") or ("strata.exe" if os.name == "nt" else "strata"))
                candidate = new_root / name
                if candidate.is_file():
                    new_exe = candidate
            if new_exe is not None:
                old_roots = {(self.root / "engine").resolve()}
                for view in (engine.get("installed_before"), engine_check.get("installed")):
                    old_folder = str((view or {}).get("folder") or "").strip()
                    if old_folder:
                        old_roots.add((components_engine / old_folder).resolve())
                old_roots.discard(new_root.resolve())
                changed = self._switch_model_engines(new_exe.resolve(), old_roots)
        control_before = str(control.get("installed_before") or control_before_check)
        control_after = str(control.get("installed_after") or control.get("installed_before") or control_before_check)
        return {
            "ok": True,
            "status": engine.get("status") or "current",
            "before": before_engine,
            "after": after_engine,
            "control": {"status": control.get("status") or "current",
                        "before": control_before, "after": control_after},
            "configs_switched": changed,
            "detail": engine.get("error") or engine.get("note")
                      or control.get("error") or control.get("note") or "",
        }

    def key(self, model: str, index: int) -> dict:
        path = self.strata.find_config(model)
        keys = self._keys(self.strata.read_config(path))
        if not 0 <= index < len(keys):
            raise ValueError("no key at that index")
        return {"key": keys[index]}

    def save_config(self, body: dict) -> dict:
        model = str(body.get("model") or "").strip()
        if not model:
            raise ValueError("model is required")
        path = self.strata.find_config(model)
        cfg = self.strata.read_config(path)
        if body.get("host") is not None:
            host = str(body["host"]).strip()
            if host not in HOSTS:
                raise ValueError("host must be 127.0.0.1 (this PC only) or 0.0.0.0 (the local network)")
            cfg["host"] = host
        port = body.get("port")
        if port not in (None, ""):
            try:
                port = int(port)
            except (TypeError, ValueError):
                raise ValueError("port must be a whole number") from None
            if not 1 <= port <= 65535:
                raise ValueError("port must be 1..65535")
            cfg["port"] = port
        keys = self._keys(cfg)
        if body.get("generate_key"):
            keys = [secrets.token_urlsafe(32)]
        elif body.get("clear_key"):
            keys = []
        elif body.get("api_key") is not None:
            key = str(body["api_key"]).strip()
            if len(key) < 16:
                raise ValueError("an API key needs at least 16 characters (use Generate)")
            if any(ord(c) < 32 for c in key):
                raise ValueError("an API key must be one line")
            keys = [key]
        if body.get("add_api_key") is not None:
            key = str(body["add_api_key"]).strip()
            if len(key) < 16:
                raise ValueError("an API key needs at least 16 characters (use Generate)")
            if any(ord(c) < 32 for c in key):
                raise ValueError("an API key must be one line")
            if key in keys:
                raise ValueError("that key is already configured")
            keys.append(key)
        if body.get("remove_api_key") is not None:
            try:
                index = int(body["remove_api_key"])
            except (TypeError, ValueError):
                raise ValueError("remove_api_key must be a key index") from None
            if not 0 <= index < len(keys):
                raise ValueError("remove_api_key: no key at that index")
            del keys[index]
        self._store_keys(cfg, keys)
        self._write_config(path, cfg)
        return self.config(model)

    @staticmethod
    def _write_config(path: Path, cfg: dict) -> None:
        key = cfg.get("api_key")
        if isinstance(key, (list, tuple)):
            if not key or any(not str(k).strip() or any(ord(c) < 32 for c in str(k)) for k in key):
                raise ValueError("an API key list needs non-empty keys without control characters")
        elif key is not None and (not str(key).strip() or any(ord(c) < 32 for c in str(key))):
            raise ValueError("an API key must be one line and not empty")
        if (cfg.get("host") or "127.0.0.1") != "127.0.0.1" and not key:
            raise ValueError("a key is required when other PCs can reach the server")
        backup = path.with_name(path.name + ".bak")
        backup.write_text(path.read_text(encoding="utf-8-sig"), encoding="utf-8")
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(cfg, indent=1, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)

    @staticmethod
    def _arg(cfg: dict, flag: str):
        args = [str(x) for x in (cfg.get("args") if isinstance(cfg.get("args"), list) else [])]
        return args[args.index(flag) + 1] if flag in args[:-1] else None

    @staticmethod
    def _set_arg(cfg: dict, flag: str, value) -> None:
        args = [str(x) for x in (cfg.get("args") if isinstance(cfg.get("args"), list) else [])]
        if flag in args[:-1]:
            i = args.index(flag)
            if value is None:
                del args[i:i + 2]
            else:
                args[i + 1] = str(value)
        elif value is not None:
            args += [flag, str(value)]
        cfg["args"] = args

    def model_config(self, model: str) -> dict:
        path = self.strata.find_config(model)
        cfg = self.strata.read_config(path)
        raw = json.loads(json.dumps(cfg))
        if raw.get("api_key"):
            raw["api_key"] = "__KEEP__"
        engine = {
            "context": self._arg(cfg, "--max-context"),
            "kv": self._arg(cfg, "--kv"),
            "kv_resident": self._arg(cfg, "--kv-resident"),
            "gpu": cfg.get("gpu"),
            "gpus": cfg.get("gpus"),
            "mtp": self._arg(cfg, "--mtp") is not None,
            "spec": self._arg(cfg, "--spec"),
            "spec_min_p": self._arg(cfg, "--spec-min-p"),
        }
        for k in ("context", "kv_resident", "spec"):
            if isinstance(engine[k], str) and engine[k].isdigit():
                engine[k] = int(engine[k])
        try:
            if engine["spec_min_p"] is not None:
                engine["spec_min_p"] = float(engine["spec_min_p"])
        except (TypeError, ValueError):
            engine["spec_min_p"] = None
        return {"model": self.strata.describe_config(path)["model"], "file": path.name,
                "editable": runconfig.view(cfg, path), "engine": engine,
                "engine_flags": {"kv": ["int8", "q4_0", "k8v4"]},
                "raw": json.dumps(raw, indent=1, ensure_ascii=False)}

    def save_model_config(self, body: dict) -> dict:
        model = str(body.get("model") or "").strip()
        if not model:
            raise ValueError("model is required")
        path = self.strata.find_config(model)
        cfg = self.strata.read_config(path)
        old_key = cfg.get("api_key")
        if body.get("raw") not in (None, ""):
            raw = body["raw"]
            if isinstance(raw, str):
                try:
                    raw = json.loads(raw)
                except ValueError:
                    raise ValueError("the JSON is not valid") from None
            if not isinstance(raw, dict):
                raise ValueError("the JSON must be an object")
            if raw.get("api_key") in ("__KEEP__", None):
                if old_key:
                    raw["api_key"] = old_key
                else:
                    raw.pop("api_key", None)
            cfg = raw
        if body.get("values"):
            if not isinstance(body["values"], dict):
                raise ValueError("values must be a JSON object")
            cfg, _changed = runconfig.apply(cfg, body["values"])
        engine = body.get("engine") or {}
        if engine:
            if not isinstance(engine, dict):
                raise ValueError("engine must be a JSON object")
            mtp_off = engine.get("mtp") is False
            if "context" in engine and engine["context"] not in (None, ""):
                try:
                    context = int(engine["context"])
                except (TypeError, ValueError):
                    raise ValueError("context must be a whole number") from None
                if not 8192 <= context <= 262144:
                    raise ValueError("context must be 8192..262144 (run setup for a longer context)")
                self._set_arg(cfg, "--max-context", context)
            if "kv" in engine:
                kv = engine["kv"] or None
                if kv is not None and kv not in ("int8", "q4_0", "k8v4"):
                    raise ValueError("kv must be int8, q4_0 or k8v4")
                self._set_arg(cfg, "--kv", kv)
            if "gpu" in engine:
                gpu = engine["gpu"]
                if gpu in (None, ""):
                    cfg.pop("gpu", None)
                else:
                    try:
                        cfg["gpu"] = int(gpu)
                    except (TypeError, ValueError):
                        raise ValueError("gpu must be a whole number") from None
            if engine.get("mtp") is False:
                for flag in ("--mtp", "--spec", "--spec-min-p"):
                    self._set_arg(cfg, flag, None)
            elif engine.get("mtp") is True:
                mtp = self._arg(cfg, "--mtp") or str(self.strata.data_dir() / "mtp" / "rt")
                if not Path(mtp).exists():
                    raise ValueError(f"the MTP files are missing at {mtp}: run setup again")
                self._set_arg(cfg, "--mtp", mtp)
                self._set_arg(cfg, "--spec", self._arg(cfg, "--spec") or ENGINE_DEFAULTS["spec"])
                self._set_arg(cfg, "--spec-min-p", self._arg(cfg, "--spec-min-p") or ENGINE_DEFAULTS["spec_min_p"])
            if "spec" in engine and not mtp_off and engine["spec"] not in (None, ""):
                try:
                    spec = int(engine["spec"])
                except (TypeError, ValueError):
                    raise ValueError("spec must be a whole number") from None
                if not 1 <= spec <= 8:
                    raise ValueError("spec must be 1..8")
                self._set_arg(cfg, "--spec", spec)
            if "spec_min_p" in engine and not mtp_off and engine["spec_min_p"] not in (None, ""):
                try:
                    p = float(engine["spec_min_p"])
                except (TypeError, ValueError):
                    raise ValueError("spec_min_p must be a number") from None
                if not 0 <= p <= 1:
                    raise ValueError("spec_min_p must be 0..1")
                self._set_arg(cfg, "--spec-min-p", p)
        self._write_config(path, cfg)
        return self.model_config(model)

    def _checked(self, name: str, body: dict) -> dict:
        defs = {d["name"]: d for d in self.tools.defs()}
        return mcp.check_schema(defs[name]["inputSchema"], body or {})

    def plan(self, body: dict) -> dict:
        args = self._checked("strata_install", {**body, "confirm": False})
        return self.tools.strata_install(**args)

    def install(self, body: dict) -> dict:
        status = self.tools.strata_status(hardware=False)
        if status.get("running") or status.get("loading"):
            raise mcp.ToolError("stop the running model first: setup may replace the engine files it uses")
        args = self._checked("strata_install", {**body, "confirm": True})
        return self.tools.strata_install(**args)

    def cancel_install(self) -> dict:
        return self.tools.strata_install(cancel=True)

    def start(self, body: dict) -> dict:
        return self.tools.strata_start(**self._checked("strata_start", body))

    def stop(self, body: dict) -> dict:
        result = self.tools.strata_stop(**self._checked("strata_stop", body))
        port = result.get("port") if isinstance(result, dict) else None
        if not isinstance(port, int):
            port = body.get("port")
        if not isinstance(port, int):
            return result
        still = [item for item in (self.tools.strata_status(hardware=False).get("running") or [])
                 if item.get("port") == port]
        if still:
            pid = self._force_stop_port(port)
            if pid:
                result = {**result, "summary": f"Stopped the server on port {port} (pid {pid}).", "pid": pid}
            else:
                still = [item for item in (self.tools.strata_status(hardware=False).get("running") or [])
                         if item.get("port") == port]
                if still:
                    raise mcp.ToolError(
                        f"the server on port {port} is still running; close its window to end it"
                    )
        return result

    def restart_model(self, body: dict) -> dict:
        status = self.tools.strata_status(hardware=False)
        running = [item for item in status.get("running") or [] if isinstance(item, dict)]
        loading = status.get("loading")
        server = running[0] if running else (loading if isinstance(loading, dict) else None)
        if not server:
            raise ValueError("no running model to restart")
        port = server.get("port")
        if not isinstance(port, int):
            raise ValueError("the running model has no port")
        configs = [(path, self.strata.read_config(path)) for path in self.strata.configs()]
        path = None
        for config_path, cfg in configs:
            if int(cfg.get("port") or 0) != port:
                continue
            if not server.get("model") or cfg.get("model_name") == server.get("model"):
                path = config_path
                break
        if path is None:
            path = next((config_path for config_path, cfg in configs
                         if int(cfg.get("port") or 0) == port), None)
        if path is None:
            raise ValueError(f"no model config uses port {port}")
        model = path.stem[len("strata-"):]
        stopped = self.stop({"port": port, "force": True})
        started = self.tools.strata_start(model=model, port=port, wait_seconds=3)
        return {
            "ok": True,
            "model": model,
            "port": port,
            "stopped": stopped.get("summary") if isinstance(stopped, dict) else "",
            "summary": started.get("summary") if isinstance(started, dict) else f"restarting {model}",
            "server": started,
        }

    # -- services ---------------------------------------------------------

    @staticmethod
    def _port_open(port: int, timeout: float = 0.4) -> bool:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                sock.settimeout(timeout)
                return sock.connect_ex(("127.0.0.1", port)) == 0
        except OSError:
            return False

    @staticmethod
    def _pids_matching(needle: str) -> list[int]:
        if os.name != "nt":
            return []
        ps = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
        if not ps.is_file():
            return []
        script = (
            "Get-CimInstance Win32_Process | Where-Object {"
            " $_.ProcessId -ne $PID -and $_.CommandLine -like '*"
            + needle.replace("'", "''") + "*' } | Select-Object -ExpandProperty ProcessId"
        )
        out = mcp.run_quiet([str(ps), "-NoProfile", "-Command", script], timeout=15)
        return [int(x) for x in out.split() if x.strip().isdigit()]

    def _agent_root(self) -> Path:
        raw = os.environ.get("LUM_AGENT_ROOT", "").strip()
        return Path(raw).expanduser() if raw else ROOT.parent / "lite-strata-agent"

    def _searxng_running(self) -> bool:
        now = time.time()
        if now - getattr(self, "_searx_checked", 0) < 10:
            return getattr(self, "_searx_state", False)
        self._searx_checked = now
        state = mcp.run_quiet(
            ["docker", "inspect", "-f", "{{.State.Running}}", "lum-searxng"], timeout=8
        ).strip().lower()
        up = state == "true"
        if up:
            try:
                with urllib.request.urlopen("http://127.0.0.1:8888/", timeout=2) as response:
                    up = response.status < 500
            except (OSError, urllib.error.URLError):
                up = False
        self._searx_state = up
        return self._searx_state

    def _tunnel_running(self) -> bool:
        now = time.time()
        if now - getattr(self, "_tunnel_checked", 0) < 15:
            return getattr(self, "_tunnel_state", False)
        self._tunnel_checked = now
        self._tunnel_state = bool(
            self._pids_matching("-R 127.0.0.1:18080:127.0.0.1:8080")
        )
        return self._tunnel_state

    def _sidecar_port(self) -> int | None:
        now = time.time()
        if now - getattr(self, "_sidecar_checked", 0) < 10:
            return getattr(self, "_sidecar_port_cache", None)
        self._sidecar_checked = now
        port = None
        try:
            model_port, _ = self._running_target()
            if model_port is not None:
                port = self._external_agent_port(int(model_port))
        except (ValueError, OSError):
            port = None
        self._sidecar_port_cache = port
        return port

    def services(self) -> dict:
        strata_up = self._port_open(8080)
        sidecar_port = self._sidecar_port() if strata_up else None
        mcp_up = self._port_open(8095)
        searx_up = self._searxng_running()
        tunnel_up = self._tunnel_running()
        wiki_up = bool(self._pids_matching("wiki_web.py"))
        news_up = bool(self._pids_matching("news_web.py"))
        feed_up = bool(self._pids_matching("news_service.py"))
        router_up = bool(self._pids_matching("local_router.py"))
        comfy_up = bool(
            self._pids_matching("ComfyUI\\main.py")
            or self._pids_matching("run_nvidia_gpu.bat")
        )
        return {
            "services": [
                {
                    "id": "strata",
                    "name": "Strata API",
                    "endpoint": "0.0.0.0:8080",
                    "exposure": "LAN",
                    "running": strata_up,
                    "detail": "model server and /v1/agent/* proxy",
                    "actions": ["restart", "stop"] if strata_up else ["start"],
                },
                {
                    "id": "sidecar",
                    "name": "Agent sidecar",
                    "endpoint": f"127.0.0.1:{sidecar_port}" if sidecar_port else "127.0.0.1:<ephemeral>",
                    "exposure": "loopback",
                    "running": sidecar_port is not None,
                    "detail": "starts and stops with Strata",
                    "actions": [],
                },
                {
                    "id": "settings",
                    "name": "Lum Settings",
                    "endpoint": f"127.0.0.1:{self.port}",
                    "exposure": "loopback",
                    "running": True,
                    "detail": "this page",
                    "actions": [],
                },
                {
                    "id": "wiki",
                    "name": "Memory wiki",
                    "endpoint": "127.0.0.1:8099 · http://wiki.home/",
                    "exposure": "LAN",
                    "running": wiki_up,
                    "detail": "memory wiki; edits are local-only",
                    "actions": ["restart", "stop"] if wiki_up else ["start"],
                },
                {
                    "id": "news-web",
                    "name": "News reading site",
                    "endpoint": "0.0.0.0:8097 · http://news.home/",
                    "exposure": "LAN",
                    "running": news_up,
                    "detail": "reading.html / news.html / article pages",
                    "actions": ["restart", "stop"] if news_up else ["start"],
                },
                {
                    "id": "news-feed",
                    "name": "News RSS feed",
                    "endpoint": "0.0.0.0:8098 · http://news.home/feed/",
                    "exposure": "LAN",
                    "running": feed_up,
                    "detail": "RSS / OPML subscriptions",
                    "actions": ["restart", "stop"] if feed_up else ["start"],
                },
                {
                    "id": "router",
                    "name": "Local router",
                    "endpoint": "0.0.0.0:80 · http://lum.home/",
                    "exposure": "LAN",
                    "running": router_up,
                    "detail": "lum.home / news.home / wiki.home paths",
                    "actions": ["restart", "stop"] if router_up else ["start"],
                },
                {
                    "id": "mcp",
                    "name": "MCP gateway",
                    "endpoint": "127.0.0.1:8095",
                    "exposure": "loopback",
                    "running": mcp_up,
                    "detail": "lumWorkspace/mcp.json",
                    "actions": ["stop"] if mcp_up else ["start"],
                },
                {
                    "id": "searxng",
                    "name": "SearXNG",
                    "endpoint": "127.0.0.1:8888",
                    "exposure": "loopback",
                    "running": searx_up,
                    "detail": "Docker container lum-searxng",
                    "actions": ["restart", "stop"] if searx_up else ["start"],
                },
                {
                    "id": "comfyui",
                    "name": "ComfyUI",
                    "endpoint": "127.0.0.1:8188",
                    "exposure": "loopback",
                    "running": comfy_up,
                    "detail": "image generation (portable)",
                    "actions": [],
                },
                {
                    "id": "tunnel",
                    "name": "Webhook public entry",
                    "endpoint": "readins.online:443 (via SSH)",
                    "exposure": "public",
                    "running": tunnel_up,
                    "detail": "https://readins.online/wh/<id>/hook",
                    "actions": ["restart", "stop"] if tunnel_up else ["start"],
                },
            ]
        }

    def service_action(self, body: dict) -> dict:
        service_id = str(body.get("id") or "").strip()
        action = str(body.get("action") or "").strip().lower()
        if action not in ("start", "stop", "restart"):
            raise ValueError("action must be start, stop or restart")
        if service_id == "strata":
            return self._strata_service(action)
        if service_id in ("wiki", "news-web", "news-feed", "router"):
            return self._lum_web_service(service_id, action)
        if service_id == "mcp":
            return self._mcp_service(action)
        if service_id == "searxng":
            return self._searxng_service(action)
        if service_id == "tunnel":
            return self._tunnel_service(action)
        raise ValueError(f"service {service_id or '(missing)'} cannot be controlled")

    def _lum_web_service(self, service_id: str, action: str) -> dict:
        root = self._agent_root()
        python = root / "pc-agent" / ".venv" / "Scripts" / "python.exe"
        workspace = Path.home() / "lumWorkspace"
        data_base = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
        agent_db = data_base / "lite-strata-agent" / "agent.db"
        specs = {
            "wiki": {
                "port": 8099, "marker": "wiki_web.py", "pid_key": "wiki",
                "log": "wiki-web.log",
                "args": ["wiki_web.py", "--db", str(agent_db),
                         "--host", "127.0.0.1", "--port", "8099", "--allow-write"],
            },
            "news-web": {
                "port": 8097, "marker": "news_web.py", "pid_key": "news",
                "log": "news-web.log",
                "args": ["news_web.py", "--root", str(workspace / "artifacts" / "html"),
                         "--host", "0.0.0.0", "--port", "8097"],
            },
            "news-feed": {
                "port": 8098, "marker": "news_service.py", "pid_key": "feed",
                "log": "news-feed.log",
                "args": ["news_service.py", "--workspace", str(workspace),
                         "--host", "0.0.0.0", "--port", "8098",
                         "--reading-url", os.environ.get("LUM_NEWS_READING_URL", "http://news.home/")],
            },
            "router": {
                "port": 80, "marker": "local_router.py", "pid_key": "router",
                "log": "local-router.log",
                "args": ["local_router.py", "--host", "0.0.0.0", "--port", "80"],
            },
        }
        spec = specs[service_id]
        if action in ("stop", "restart"):
            pids = set(self._pids_matching(spec["marker"]))
            port_pid = self._port_pid(spec["port"])
            if port_pid:
                pids.add(port_pid)
            for target in sorted(pids):
                subprocess.run(
                    ["taskkill", "/PID", str(target), "/T", "/F"],
                    capture_output=True, timeout=20,
                )
            self._clear_lum_pid(spec["pid_key"])
            if action == "stop":
                return {
                    "summary": f"stopped {service_id} ({len(pids)} process(es))"
                    if pids else f"{service_id} was not running"
                }
        if not python.is_file():
            raise ValueError(f"agent python not found under {root}")
        proc = mcp.spawn_detached(
            [str(python), *spec["args"]],
            root / "pc-agent",
            ROOT / ".strata-mcp" / spec["log"],
        )
        self._set_lum_pid(spec["pid_key"], proc.pid)
        return {"summary": f"starting {service_id}; check the status in a moment"}

    @staticmethod
    def _set_lum_pid(key: str, pid: int) -> None:
        path = ROOT / ".strata-mcp" / "lum-services.json"
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        if not isinstance(data, dict):
            data = {}
        data[key] = int(pid)
        try:
            path.write_text(json.dumps(data, indent=1), encoding="utf-8")
        except OSError:
            pass

    @staticmethod
    def _clear_lum_pid(key: str) -> None:
        path = ROOT / ".strata-mcp" / "lum-services.json"
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if isinstance(data, dict) and key in data:
            data[key] = 0
            try:
                path.write_text(json.dumps(data, indent=1), encoding="utf-8")
            except OSError:
                pass

    def _strata_service(self, action: str) -> dict:
        if action == "restart":
            return self.restart_model({})
        if action == "stop":
            return self.stop({"port": 8080, "force": True})
        configs = [(path, self.strata.read_config(path)) for path in self.strata.configs()]
        path = next(
            (path for path, cfg in configs if int(cfg.get("port") or 0) == 8080), None
        )
        if path is None:
            return self.tools.strata_start(wait_seconds=3)
        model = path.stem[len("strata-"):] if path.stem.startswith("strata-") else path.stem
        return self.tools.strata_start(model=model, port=8080, wait_seconds=3)

    def _mcp_service(self, action: str) -> dict:
        if action in ("stop", "restart"):
            pids = set(self._pids_matching("mcp\\gateway.py"))
            pid = self._port_pid(8095)
            if pid:
                pids.add(pid)
            for target in sorted(pids):
                subprocess.run(
                    ["taskkill", "/PID", str(target), "/T", "/F"],
                    capture_output=True, timeout=20,
                )
            if action == "stop":
                return {
                    "summary": f"stopped the MCP gateway ({len(pids)} process(es))"
                    if pids else "the MCP gateway was not running"
                }
        root = self._agent_root()
        python = root / "pc-agent" / ".venv" / "Scripts" / "python.exe"
        script = root / "pc-agent" / "mcp" / "gateway.py"
        if not python.is_file() or not script.is_file():
            raise ValueError(f"the agent gateway is not installed under {root}")
        config = os.environ.get("STRATA_AGENT_MCP_CONFIG") or str(
            Path.home() / "lumWorkspace" / "mcp.json"
        )
        mcp.spawn_detached(
            [str(python), str(script), "--config", config,
             "--host", "127.0.0.1", "--port", "8095"],
            ROOT, ROOT / ".strata-mcp" / "gateway.log",
        )
        return {"summary": "starting the MCP gateway; check the status in a moment"}

    def _searxng_service(self, action: str) -> dict:
        if action in ("stop", "restart"):
            mcp.run_quiet(["docker", "stop", "lum-searxng"], timeout=30)
            if action == "stop":
                return {"summary": "stopped SearXNG"}
        exists = mcp.run_quiet(
            ["docker", "inspect", "-f", "{{.Name}}", "lum-searxng"], timeout=8
        ).strip()
        if exists:
            mcp.run_quiet(["docker", "start", "lum-searxng"], timeout=30)
            return {"summary": "starting SearXNG"}
        script = self._agent_root() / "scripts" / "searxng" / "start.ps1"
        if not script.is_file():
            raise ValueError(f"{script} not found")
        ps = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
        mcp.spawn_detached(
            [str(ps), "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
            script.parent, ROOT / ".strata-mcp" / "searxng.log",
        )
        return {"summary": "creating the SearXNG container; check the status in a moment"}

    def _tunnel_service(self, action: str) -> dict:
        if action in ("stop", "restart"):
            pids = set(self._pids_matching("webhook-tunnel.bat"))
            pids.update(self._pids_matching("-R 127.0.0.1:18080:127.0.0.1:8080"))
            for target in sorted(pids):
                subprocess.run(
                    ["taskkill", "/PID", str(target), "/T", "/F"],
                    capture_output=True, timeout=20,
                )
            self._tunnel_checked = 0
            if action == "stop":
                return {
                    "summary": f"stopped the webhook tunnel ({len(pids)} process(es))"
                    if pids else "the webhook tunnel was not running"
                }
        script = self._agent_root() / "scripts" / "webhook-tunnel.bat"
        if not script.is_file():
            raise ValueError(f"{script} not found")
        mcp.spawn_detached(
            ["cmd", "/c", str(script)],
            script.parent, ROOT / ".strata-mcp" / "webhook-tunnel.log",
        )
        self._tunnel_checked = 0
        return {"summary": "starting the webhook tunnel; check the status in a moment"}

    def headless(self, body: dict) -> dict:
        """Start or stop the model server exactly like _run_headless.bat does.

        Stop finds whoever listens on 8080 and ends it; start launches the batch file
        detached so its output keeps going to .strata-mcp/server.log.
        """
        action = (body.get("action") or "").strip().lower()
        if action == "stop":
            pid = self._port_pid(8080)
            if not pid:
                return {"summary": "nothing is listening on 8080", "pid": None}
            subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True, timeout=20)
            if self._wait_port_free(8080, 5):
                return {"summary": f"stopped pid {pid}", "pid": pid}
            # A server started from another console can refuse taskkill; the CIM provider runs as SYSTEM.
            self._wmi_terminate(pid)
            if self._wait_port_free(8080, 8):
                return {"summary": f"stopped pid {pid} (WMI fallback)", "pid": pid}
            raise mcp.ToolError(f"could not stop pid {pid} on port 8080")
        if action == "start":
            if self._port_pid(8080):
                return {"summary": "8080 is already listening"}
            bat = ROOT / "_run_console.bat"
            if not bat.is_file():
                raise mcp.ToolError("_run_console.bat is missing next to setup.py")
            flags = 0
            startup = None
            if os.name == "nt":
                # Strata only prints its progress when it has a console; keep one, minimized.
                flags = subprocess.CREATE_NEW_CONSOLE
                startup = subprocess.STARTUPINFO()
                startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                startup.wShowWindow = 7  # SW_SHOWMINNOACTIVE
            with self._console_lock:
                self._console_lines = []
                self._console_base = 0
            # Never hand the child a pipe owned by this page: if the page is
            # restarted, writes to a pipe with no reader block the server while
            # it holds its status lock. The log file is safe.
            self._console_log.parent.mkdir(parents=True, exist_ok=True)
            log_path = self._console_log
            try:
                log_handle = log_path.open("ab", buffering=0)
            except PermissionError:
                # A previous server may still hold the old file open.
                log_path = log_path.with_name(
                    f"server-{time.strftime('%Y%m%d-%H%M%S')}.log"
                )
                log_handle = log_path.open("ab", buffering=0)
            env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONUTF8="1")
            try:
                proc = subprocess.Popen(
                    ["cmd", "/c", str(bat)] if os.name == "nt" else ["/bin/sh", str(bat)],
                    cwd=str(ROOT), creationflags=flags, startupinfo=startup, env=env,
                    stdin=subprocess.DEVNULL, stdout=log_handle,
                    stderr=subprocess.STDOUT, close_fds=True,
                )
            finally:
                log_handle.close()
            self._console_proc = proc
            return {"summary": f"starting; output goes to {log_path}"}
        raise mcp.ToolError("action must be start or stop")

    def _pump_console(self, proc: subprocess.Popen) -> None:
        log = self._console_log
        try:
            log.parent.mkdir(parents=True, exist_ok=True)
            with log.open("w", encoding="utf-8", errors="replace") as handle:
                for line in proc.stdout:
                    body = line.rstrip("\n")
                    text = (time.strftime("%H:%M:%S ") + body) if body.strip() else ""
                    handle.write(text + "\n")
                    handle.flush()
                    with self._console_lock:
                        self._console_lines.append(text)
                        if len(self._console_lines) > 5000:
                            drop = len(self._console_lines) - 4000
                            del self._console_lines[:drop]
                            self._console_base += drop
        except (OSError, ValueError):
            pass

    def console(self, query: dict) -> dict:
        since = int(query.get("since") or 0)
        with self._console_lock:
            start = max(since, self._console_base)
            skip = start - self._console_base
            lines = self._console_lines[skip:]
            seq = self._console_base + len(self._console_lines)
            alive = self._console_proc is not None and self._console_proc.poll() is None
        return {"seq": seq, "lines": lines, "attached": alive}

    @staticmethod
    def _port_pid(port: int) -> int | None:
        out = mcp.run_quiet(["netstat", "-ano"], timeout=15)
        for line in out.splitlines():
            parts = line.split()
            if len(parts) >= 5 and parts[3] == "LISTENING" and parts[1].endswith(f":{port}"):
                try:
                    pid = int(parts[-1])
                except ValueError:
                    continue
                if pid > 0:
                    return pid
        return None

    @staticmethod
    def _server_pids(port: int) -> list[int]:
        ps = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
        if not ps.is_file():
            return []
        script = (
            "Get-CimInstance Win32_Process | Where-Object { $_.Name -eq 'python.exe' -and "
            r"$_.CommandLine -match '\bserve[\\/]server\.py(?:[\"\s]|$)' -and "
            rf"$_.CommandLine -match '(?:^|\s)--port(?:\s+|=){int(port)}(?:\s|$)' }} "
            "| ForEach-Object { $_.ProcessId }"
        )
        out = mcp.run_quiet([str(ps), "-NoProfile", "-Command", script], timeout=30)
        pids = []
        for line in out.splitlines():
            try:
                pids.append(int(line.strip()))
            except ValueError:
                continue
        return pids

    @staticmethod
    def _force_stop_port(port: int) -> int | None:
        if os.name != "nt":
            return None
        pid = App._port_pid(port)
        pids = App._server_pids(port)
        if not pids or (pid is not None and pid not in pids):
            return None
        for target in pids:
            subprocess.run(["taskkill", "/PID", str(target), "/F"], capture_output=True, timeout=20)
        if not App._wait_port_free(port, 3):
            for target in set(pids).intersection(App._server_pids(port)):
                App._wmi_terminate(target)
            if not App._wait_port_free(port, 5):
                return None
        return pid or pids[0]

    @staticmethod
    def _wait_port_free(port: int, seconds: float) -> bool:
        deadline = time.time() + seconds
        while time.time() < deadline:
            if App._port_pid(port) is None and not App._server_pids(port):
                return True
            time.sleep(0.5)
        return False

    @staticmethod
    def _wmi_terminate(pid: int) -> None:
        ps = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
        if not ps.is_file():
            return
        subprocess.run(
            [str(ps), "-NoProfile", "-Command",
             f"Get-CimInstance Win32_Process -Filter 'ProcessId={pid}' | "
             f"Invoke-CimMethod -MethodName Terminate | Out-Null"],
            capture_output=True, timeout=40,
        )

    def logs(self, query: dict) -> dict:
        body = {k: query.get(k) for k in ("source", "model", "lines") if query.get(k) not in (None, "")}
        if "lines" in body:
            body["lines"] = int(body["lines"])
        return self.tools.strata_logs(**self._checked("strata_logs", body))

    def connect(self, port: int | None) -> dict:
        return self.tools.strata_connect_info(port=port)

    def _running_target(self):
        status = self.tools.strata_status(hardware=False)
        running = status.get("running") or []
        if not running:
            loading = status.get("loading") or {}
            port = loading.get("port")
            if port is None:
                return None, None
            port = int(port)
        else:
            port = int(running[0]["port"])
        key = self.strata.api_key_for(port)
        if isinstance(key, (list, tuple)):
            key = next((k for k in key if isinstance(k, str) and k.strip()), None)
        return port, key

    def tasks(self) -> dict:
        port, key = self._running_target()
        if port is None:
            return {"tasks": [], "finished": [], "port": None, "summary": "no running model"}
        status, body = mcp.http_json(f"http://127.0.0.1:{port}/v1/tasks", api_key=key, timeout=5)
        if status != 200 or not isinstance(body, dict):
            raise ValueError(f"cannot read tasks from port {port} (HTTP {status})")
        body["port"] = port
        return body

    def stop_task(self, body: dict) -> dict:
        task_id = str(body.get("id") or "").strip()
        if not task_id:
            raise ValueError("id is required")
        port, key = self._running_target()
        if port is None:
            raise ValueError("no running model")
        status, result = mcp.http_json(f"http://127.0.0.1:{port}/v1/tasks/{task_id}/stop",
                                       method="POST", body={}, api_key=key, timeout=10)
        if status not in (200, 404):
            raise ValueError(f"stop failed (HTTP {status})")
        return result if isinstance(result, dict) else {"id": task_id, "state": "unknown"}

    def clear_tasks(self) -> dict:
        port, key = self._running_target()
        if port is None:
            return {"cleared": 0}
        status, body = mcp.http_json(f"http://127.0.0.1:{port}/v1/tasks/clear",
                                     method="POST", body={}, api_key=key, timeout=5)
        if status != 200:
            raise ValueError(f"clear failed (HTTP {status})")
        return body if isinstance(body, dict) else {"cleared": 0}

    def _agent_data_dir(self) -> Path:
        return agent_data_dir()

    def _local_plugins(self) -> dict:
        path = self._agent_data_dir() / "plugins.json"
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        if not isinstance(data, dict):
            data = {}
        raw_web = data.get("web") if isinstance(data.get("web"), dict) else {}
        web = {key: value for key, value in raw_web.items() if key != "api_key"}
        web["api_key_set"] = bool(str(raw_web.get("api_key") or "").strip())
        raw_map = data.get("map") if isinstance(data.get("map"), dict) else {}
        map_cfg = {key: value for key, value in raw_map.items()
                   if key not in ("api_key", "android_api_key")}
        map_cfg["api_key_set"] = bool(str(raw_map.get("api_key") or "").strip())
        map_cfg["android_api_key_set"] = bool(str(raw_map.get("android_api_key") or "").strip())
        map_cfg["js_api_key_set"] = bool(str(raw_map.get("js_api_key") or "").strip())
        map_cfg["js_security_code_set"] = bool(str(raw_map.get("js_security_code") or "").strip())
        return {
            "plugins": [],
            "web": web,
            "map": map_cfg,
            "agent": data.get("agent") if isinstance(data.get("agent"), dict) else {},
            "sandbox": data.get("sandbox") if isinstance(data.get("sandbox"), dict) else {},
            "host_commands": data.get("host_commands") if isinstance(data.get("host_commands"), list) else [],
            "directory_refs": data.get("directory_refs") if isinstance(data.get("directory_refs"), dict) else {},
            "scopes": data.get("scopes") if isinstance(data.get("scopes"), list) else [],
            "port": None,
        }

    def _save_local_plugins(self, body: dict) -> dict:
        path = self._agent_data_dir() / "plugins.json"
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        if not isinstance(data, dict):
            data = {}
        if isinstance(body.get("disabled"), list):
            data["disabled"] = [str(item) for item in body["disabled"]]
        web = body.get("web")
        if isinstance(web, dict):
            merged = dict(data.get("web") or {})
            for key in ("provider", "url", "allow_fake_ip", "fake_ip_networks"):
                if key in web:
                    merged[key] = web[key]
            if web.get("clear_api_key"):
                merged["api_key"] = ""
            elif isinstance(web.get("api_key"), str) and web["api_key"].strip():
                merged["api_key"] = web["api_key"].strip()
            data["web"] = merged
        map_cfg = body.get("map")
        if isinstance(map_cfg, dict):
            stored_map = data.get("map")
            merged = dict(stored_map) if isinstance(stored_map, dict) else {}
            for key in ("provider", "tile_url", "geocode_url"):
                if key in map_cfg:
                    merged[key] = map_cfg[key]
            if map_cfg.get("clear_api_key"):
                merged["api_key"] = ""
            elif isinstance(map_cfg.get("api_key"), str) and map_cfg["api_key"].strip():
                merged["api_key"] = map_cfg["api_key"].strip()
            if map_cfg.get("clear_android_api_key"):
                merged["android_api_key"] = ""
            elif isinstance(map_cfg.get("android_api_key"), str) and map_cfg["android_api_key"].strip():
                merged["android_api_key"] = map_cfg["android_api_key"].strip()
            if map_cfg.get("clear_js_api_key"):
                merged["js_api_key"] = ""
            elif isinstance(map_cfg.get("js_api_key"), str) and map_cfg["js_api_key"].strip():
                merged["js_api_key"] = map_cfg["js_api_key"].strip()
            if map_cfg.get("clear_js_security_code"):
                merged["js_security_code"] = ""
            elif isinstance(map_cfg.get("js_security_code"), str) and map_cfg["js_security_code"].strip():
                merged["js_security_code"] = map_cfg["js_security_code"].strip()
            data["map"] = merged
        for key in ("agent", "sandbox"):
            value = body.get(key)
            if isinstance(value, dict):
                data[key] = value
        if isinstance(body.get("host_commands"), list):
            data["host_commands"] = [
                str(item).strip() for item in body["host_commands"] if str(item).strip()
            ]
        if isinstance(body.get("directory_refs"), dict):
            data["directory_refs"] = {
                str(name).strip(): str(path).strip()
                for name, path in body["directory_refs"].items()
                if str(name).strip() and str(path).strip()
            }
        if isinstance(body.get("scopes"), list):
            data["scopes"] = body["scopes"]
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(path.suffix + ".tmp")
        temp.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        temp.replace(path)
        return self._local_plugins()

    @staticmethod
    def _external_agent_port(model_port: int) -> int | None:
        if os.name != "nt":
            return None
        ps = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
        if not ps.is_file():
            return None
        script = (
            "Get-CimInstance Win32_Process | Where-Object { $_.Name -eq 'python.exe' -and "
            "$_.CommandLine -like '*lite_strata_agent*serve*' } | "
            "Sort-Object CreationDate -Descending | ForEach-Object { $_.CommandLine }"
        )
        out = mcp.run_quiet([str(ps), "-NoProfile", "-Command", script], timeout=15)
        for line in out.splitlines():
            if f"--strata http://127.0.0.1:{model_port}/v1" not in line:
                continue
            match = re.search(r"--port\s+(\d+)", line)
            if match:
                return int(match.group(1))
        return None

    def _agent_target(self) -> tuple[int, str]:
        port, key = self._running_target()
        if port is None:
            raise ValueError("no running model")
        if not key:
            raise ValueError("no API key configured for the running model")
        external = self._external_agent_port(port)
        return (external if external else port), key

    def plugins(self) -> dict:
        try:
            port, key = self._agent_target()
            status, body = mcp.http_json(
                f"http://127.0.0.1:{port}/v1/agent/plugins", api_key=key, timeout=5
            )
            if status != 200 or not isinstance(body, dict):
                raise ValueError(f"cannot read agent plugins from port {port} (HTTP {status})")
            body["port"] = port
            return body
        except ValueError as error:
            if "no running model" not in str(error):
                raise
            return self._local_plugins()

    def save_plugins(self, body: dict) -> dict:
        try:
            port, key = self._agent_target()
            status, result = mcp.http_json(
                f"http://127.0.0.1:{port}/v1/agent/plugins",
                method="POST", body=body, api_key=key, timeout=10,
            )
            if status != 200 or not isinstance(result, dict):
                raise ValueError(f"cannot save agent plugins (HTTP {status})")
            result["port"] = port
            return result
        except ValueError as error:
            if "no running model" not in str(error):
                raise
            return self._save_local_plugins(body)

    def places(self, query: str = "") -> dict:
        port, key = self._agent_target()
        suffix = "?q=" + urllib.parse.quote(str(query or ""), safe="")
        status, body = mcp.http_json(
            f"http://127.0.0.1:{port}/v1/agent/places{suffix}",
            api_key=key, timeout=5,
        )
        if status != 200 or not isinstance(body, dict):
            raise ValueError(f"cannot read places from port {port} (HTTP {status})")
        body["port"] = port
        return body

    def update_place(self, body: dict) -> dict:
        place_id = str(body.get("id") or "").strip()
        if not place_id:
            raise ValueError("place id is required")
        payload = {"id": place_id}
        for field in ("name", "address", "lat", "lng", "notes", "attachments"):
            if field in body:
                payload[field] = body[field]
        port, key = self._agent_target()
        status, result = mcp.http_json(
            f"http://127.0.0.1:{port}/v1/agent/places",
            method="POST", api_key=key, timeout=10, body=payload,
        )
        if status != 200 or not isinstance(result, dict):
            raise ValueError(
                result.get("error", {}).get("message")
                if isinstance(result, dict) else f"cannot update place (HTTP {status})"
            )
        return result

    def delete_place(self, place_id: str) -> dict:
        place_id = str(place_id or "").strip()
        if not place_id:
            raise ValueError("place id is required")
        port, key = self._agent_target()
        encoded = urllib.parse.quote(place_id, safe="")
        status, result = mcp.http_json(
            f"http://127.0.0.1:{port}/v1/agent/places/{encoded}",
            method="DELETE", api_key=key, timeout=10,
        )
        if status not in (200, 404):
            raise ValueError(f"cannot delete place (HTTP {status})")
        return {"deleted": place_id}

    def schedules(self) -> dict:
        port, key = self._agent_target()
        status, body = mcp.http_json(
            f"http://127.0.0.1:{port}/v1/agent/schedules",
            api_key=key, timeout=5,
        )
        if status != 200 or not isinstance(body, dict):
            raise ValueError(f"cannot read schedules from port {port} (HTTP {status})")
        body["port"] = port
        return body

    def create_schedule(self, body: dict) -> dict:
        content = str(body.get("content") or "").strip()
        if not content:
            raise ValueError("content is required")
        payload: dict = {"content": content}
        for field in ("delay_s", "interval_s", "run_at", "recurrence", "session_id"):
            value = body.get(field)
            if value not in (None, ""):
                payload[field] = value
        port, key = self._agent_target()
        status, result = mcp.http_json(
            f"http://127.0.0.1:{port}/v1/agent/schedules",
            method="POST", body=payload, api_key=key, timeout=10,
        )
        if status != 200 or not isinstance(result, dict):
            raise ValueError(f"cannot create schedule (HTTP {status})")
        result["port"] = port
        return result

    def update_schedule(self, body: dict) -> dict:
        schedule_id = str(body.get("id") or "").strip()
        if not schedule_id:
            raise ValueError("schedule id is required")
        content = str(body.get("content") or "").strip()
        if not content:
            raise ValueError("content is required")
        payload: dict = {"content": content}
        for field in ("delay_s", "interval_s", "run_at", "recurrence"):
            value = body.get(field)
            if value not in (None, ""):
                payload[field] = value
        port, key = self._agent_target()
        encoded = urllib.parse.quote(schedule_id, safe="")
        status, result = mcp.http_json(
            f"http://127.0.0.1:{port}/v1/agent/schedules/{encoded}",
            method="POST", body=payload, api_key=key, timeout=10,
        )
        if status != 200 or not isinstance(result, dict):
            raise ValueError(f"cannot update schedule (HTTP {status})")
        result["port"] = port
        return result

    def set_schedule_enabled(self, schedule_id: str, enabled: bool) -> dict:
        schedule_id = str(schedule_id or "").strip()
        if not schedule_id:
            raise ValueError("schedule id is required")
        port, key = self._agent_target()
        encoded = urllib.parse.quote(schedule_id, safe="")
        status, result = mcp.http_json(
            f"http://127.0.0.1:{port}/v1/agent/schedules/{encoded}/enabled",
            method="POST", body={"enabled": bool(enabled)}, api_key=key, timeout=10,
        )
        if status != 200 or not isinstance(result, dict):
            raise ValueError(f"cannot update schedule (HTTP {status})")
        result["port"] = port
        return result

    def delete_schedule(self, schedule_id: str) -> dict:
        schedule_id = str(schedule_id or "").strip()
        if not schedule_id:
            raise ValueError("schedule id is required")
        port, key = self._agent_target()
        encoded = urllib.parse.quote(schedule_id, safe="")
        status, result = mcp.http_json(
            f"http://127.0.0.1:{port}/v1/agent/schedules/{encoded}",
            method="DELETE", api_key=key, timeout=10,
        )
        if status not in (200, 404):
            raise ValueError(f"cannot delete schedule (HTTP {status})")
        return {"deleted": schedule_id}

    def _webhook_urls(self, webhook_id: str) -> list[str]:
        port, _ = self._running_target()
        if port is None or not webhook_id:
            return []
        encoded = urllib.parse.quote(webhook_id, safe="")
        return [f"{base}/v1/agent/webhooks/{encoded}/hook" for base in lan_urls(port)]

    def webhooks(self) -> dict:
        port, key = self._agent_target()
        status, body = mcp.http_json(
            f"http://127.0.0.1:{port}/v1/agent/webhooks",
            api_key=key, timeout=5,
        )
        if status != 200 or not isinstance(body, dict):
            raise ValueError(f"cannot read webhooks from port {port} (HTTP {status})")
        for hook in body.get("webhooks") or []:
            if isinstance(hook, dict):
                hook["urls"] = self._webhook_urls(str(hook.get("id") or ""))
        body["port"] = port
        return body

    def create_webhook(self, body: dict) -> dict:
        content = str(body.get("content") or "").strip()
        if not content:
            raise ValueError("content is required")
        payload: dict = {"content": content}
        name = str(body.get("name") or "").strip()
        if name:
            payload["name"] = name
        for field in ("secret", "session_id"):
            if field in body:
                payload[field] = body.get(field)
        port, key = self._agent_target()
        status, result = mcp.http_json(
            f"http://127.0.0.1:{port}/v1/agent/webhooks",
            method="POST", body=payload, api_key=key, timeout=10,
        )
        if status != 200 or not isinstance(result, dict):
            raise ValueError(
                result.get("error", {}).get("message")
                if isinstance(result, dict) else f"cannot create webhook (HTTP {status})"
            )
        if isinstance(result.get("webhook"), dict):
            result["webhook"]["urls"] = self._webhook_urls(
                str(result["webhook"].get("id") or "")
            )
        result["port"] = port
        return result

    def update_webhook(self, body: dict) -> dict:
        webhook_id = str(body.get("id") or "").strip()
        if not webhook_id:
            raise ValueError("webhook id is required")
        payload: dict = {}
        for field in ("name", "content", "secret"):
            if field in body:
                payload[field] = body.get(field)
        if not payload:
            raise ValueError("nothing to update")
        port, key = self._agent_target()
        encoded = urllib.parse.quote(webhook_id, safe="")
        status, result = mcp.http_json(
            f"http://127.0.0.1:{port}/v1/agent/webhooks/{encoded}",
            method="POST", body=payload, api_key=key, timeout=10,
        )
        if status != 200 or not isinstance(result, dict):
            raise ValueError(f"cannot update webhook (HTTP {status})")
        if isinstance(result.get("webhook"), dict):
            result["webhook"]["urls"] = self._webhook_urls(webhook_id)
        result["port"] = port
        return result

    def set_webhook_enabled(self, webhook_id: str, enabled: bool) -> dict:
        webhook_id = str(webhook_id or "").strip()
        if not webhook_id:
            raise ValueError("webhook id is required")
        port, key = self._agent_target()
        encoded = urllib.parse.quote(webhook_id, safe="")
        status, result = mcp.http_json(
            f"http://127.0.0.1:{port}/v1/agent/webhooks/{encoded}/enabled",
            method="POST", body={"enabled": bool(enabled)}, api_key=key, timeout=10,
        )
        if status != 200 or not isinstance(result, dict):
            raise ValueError(f"cannot update webhook (HTTP {status})")
        result["port"] = port
        return result

    def delete_webhook(self, webhook_id: str) -> dict:
        webhook_id = str(webhook_id or "").strip()
        if not webhook_id:
            raise ValueError("webhook id is required")
        port, key = self._agent_target()
        encoded = urllib.parse.quote(webhook_id, safe="")
        status, result = mcp.http_json(
            f"http://127.0.0.1:{port}/v1/agent/webhooks/{encoded}",
            method="DELETE", api_key=key, timeout=10,
        )
        if status not in (200, 404):
            raise ValueError(f"cannot delete webhook (HTTP {status})")
        return {"deleted": webhook_id}

    def agent_errors(self, query: dict) -> dict:
        port, key = self._agent_target()
        params = urllib.parse.urlencode(
            {k: v for k, v in query.items() if v not in (None, "")}
        )
        suffix = f"?{params}" if params else ""
        status, body = mcp.http_json(
            f"http://127.0.0.1:{port}/v1/agent/errors{suffix}",
            api_key=key, timeout=8,
        )
        if status != 200 or not isinstance(body, dict):
            raise ValueError(f"cannot read agent errors from port {port} (HTTP {status})")
        body["port"] = port
        return body

    def agent_sessions(self) -> dict:
        port, key = self._agent_target()
        status, body = mcp.http_json(
            f"http://127.0.0.1:{port}/v1/agent/sessions?limit=100",
            api_key=key, timeout=5,
        )
        if status != 200 or not isinstance(body, dict):
            raise ValueError(f"cannot read agent sessions from port {port} (HTTP {status})")
        body["port"] = port
        return body

    def agent_session(self, session_id: str) -> dict:
        session_id = str(session_id or "").strip()
        if not session_id:
            raise ValueError("id is required")
        port, key = self._agent_target()
        encoded = urllib.parse.quote(session_id, safe="")
        status, body = mcp.http_json(
            f"http://127.0.0.1:{port}/v1/agent/sessions/{encoded}",
            api_key=key, timeout=5,
        )
        if status != 200 or not isinstance(body, dict):
            raise ValueError(f"cannot read that agent session (HTTP {status})")
        body["port"] = port
        return body

    def agent_memories(self, query: str = "", category: str = "", *,
                       scope: str = "", limit: int = 500, page_size: int = 0, cursor: str = "") -> dict:
        port, key = self._agent_target()
        url = f"http://127.0.0.1:{port}/v1/agent/memories?limit={limit}"
        if scope:
            url += "&scope=" + urllib.parse.quote(scope, safe="")
        if page_size:
            url += "&" + urllib.parse.urlencode({"page_size": page_size, "cursor": cursor})
        if query.strip():
            url += "&query=" + urllib.parse.quote(query.strip(), safe="")
        if category.strip():
            url += "&category=" + urllib.parse.quote(category.strip(), safe="")
        status, body = mcp.http_json(url, api_key=key, timeout=5)
        if status != 200 or not isinstance(body, dict):
            raise ValueError(f"cannot read agent memories from port {port} (HTTP {status})")
        body["port"] = port
        return body

    def create_agent_memory(self, body: dict) -> dict:
        port, key = self._agent_target()
        scope = str(body.get("scope") or "session").strip() or "session"
        if body.get("term") is None:
            term = "long" if scope == "global" else "short"
        else:
            term = str(body.get("term")).strip() or "short"
        if term not in ("long", "short"):
            raise ValueError("term must be long or short")
        session_id = str(body.get("session_id") or "").strip()
        if scope.startswith("session:") and not session_id:
            session_id = scope[len("session:"):].strip()
        if term == "short" or scope == "session":
            if not session_id:
                raise ValueError("session_id is required for session memory")
            scope = f"session:{session_id}"
            term = "short"
        elif term == "long" and scope in ("", "session"):
            scope = "global"
        category = str(body.get("category") or "general").strip().lower()
        if category not in MEMORY_CATEGORIES:
            raise ValueError("category must be one of " + ", ".join(MEMORY_CATEGORIES))
        payload = {
            "key": str(body.get("key") or "").strip(),
            "value": str(body.get("value") or "").strip(),
            "scope": scope,
            "term": term,
            "category": category,
        }
        if session_id:
            payload["session_id"] = session_id
        status, result = mcp.http_json(
            f"http://127.0.0.1:{port}/v1/agent/memories",
            method="POST", body=payload, api_key=key, timeout=10,
        )
        if status != 200 or not isinstance(result, dict):
            raise ValueError(f"cannot save agent memory (HTTP {status})")
        return result

    def update_agent_memory(self, body: dict) -> dict:
        memory_id = str(body.get("id") or "").strip()
        if not memory_id:
            raise ValueError("id is required")
        port, key = self._agent_target()
        encoded = urllib.parse.quote(memory_id, safe="")
        payload = {}
        for name in ("key", "value", "scope", "term", "session_id", "category"):
            value = body.get(name)
            if value is not None:
                payload[name] = str(value).strip()
        if "category" in payload and payload["category"] not in MEMORY_CATEGORIES:
            raise ValueError("category must be one of " + ", ".join(MEMORY_CATEGORIES))
        scope = payload.get("scope")
        term = payload.get("term")
        session_id = payload.get("session_id", "")
        if scope == "session":
            if not session_id:
                raise ValueError("session_id is required for session memory")
            payload["scope"] = f"session:{session_id}"
            scope = payload["scope"]
        if term == "long" and (
            scope in (None, "") or scope == "global" or scope.startswith("session:")
        ):
            payload["scope"] = "global"
        if term is None and scope == "global":
            payload["term"] = "long"
        if term == "short" and scope == "global":
            raise ValueError("short-term memory must be session-scoped")
        if term == "short" and scope in (None, "") and session_id:
            payload["scope"] = f"session:{session_id}"
        status, result = mcp.http_json(
            f"http://127.0.0.1:{port}/v1/agent/memories/{encoded}/update",
            method="POST", body=payload, api_key=key, timeout=10,
        )
        if status != 200 or not isinstance(result, dict):
            raise ValueError(f"cannot update agent memory (HTTP {status})")
        return result

    def delete_agent_memory(self, memory_id: str) -> dict:
        memory_id = str(memory_id or "").strip()
        if not memory_id:
            raise ValueError("id is required")
        port, key = self._agent_target()
        encoded = urllib.parse.quote(memory_id, safe="")
        status, body = mcp.http_json(
            f"http://127.0.0.1:{port}/v1/agent/memories/{encoded}",
            method="DELETE", api_key=key, timeout=10,
        )
        if status not in (200, 404):
            raise ValueError(f"cannot delete that agent memory (HTTP {status})")
        return {"deleted": memory_id}

    def _running_model(self) -> str:
        status = self.tools.strata_status(hardware=False)
        running = status.get("running") or []
        model = running[0].get("model") if running else None
        return str(model or "local").strip() or "local"

    @staticmethod
    def _dream_operations(content: str) -> dict:
        text = str(content or "").strip()
        if text.startswith("```"):
            text = text.split("\n", 1)[-1]
            if text.rstrip().endswith("```"):
                text = text.rstrip()[:-3]
        start = text.find("{")
        end = text.rfind("}")
        if start < 0 or end < start:
            raise ValueError("the model did not return a JSON object")
        try:
            data = json.loads(text[start:end + 1])
        except ValueError:
            raise ValueError("the model returned invalid JSON") from None
        if not isinstance(data, dict):
            raise ValueError("the model returned no operations")
        operations = data.get("operations")
        if operations is None and isinstance(data.get("entries"), list):
            operations = [
                {"op": "update", "id": item.get("id"), "value": item.get("value")}
                for item in data["entries"]
                if isinstance(item, dict)
            ]
        if not isinstance(operations, list):
            raise ValueError("the model returned no operations")
        return {
            "summary": str(data.get("summary") or "").strip(),
            "operations": [item for item in operations if isinstance(item, dict)],
        }

    def _dream_completion(
        self, prompt: str, system_prompt: str = DREAM_SYSTEM_PROMPT
    ) -> str:
        port, key = self._agent_target()
        status, body = mcp.http_json(
            f"http://127.0.0.1:{port}/v1/chat/completions",
            method="POST",
            body={
                "model": self._running_model(),
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": prompt},
                ],
                "temperature": 0.2,
                "max_tokens": DREAM_MAX_OUTPUT_TOKENS,
                "stream": False,
                "reasoning_effort": "none",
            },
            api_key=key,
            timeout=180,
        )
        if status != 200 or not isinstance(body, dict):
            raise ValueError(f"the model could not dream the memories (HTTP {status})")
        choices = body.get("choices")
        if not isinstance(choices, list) or not choices:
            raise ValueError("the model returned no answer")
        message = choices[0].get("message") if isinstance(choices[0], dict) else None
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, str) or not content.strip():
            raise ValueError("the model returned an empty answer")
        return content

    def _dream_completion_retry(
        self, prompt: str, system_prompt: str = DREAM_SYSTEM_PROMPT
    ) -> dict:
        last_error = None
        for _ in range(2):
            content = self._dream_completion(prompt, system_prompt)
            try:
                return self._dream_operations(content)
            except ValueError as error:
                last_error = error
                if "JSON" not in str(error) and "operations" not in str(error):
                    raise
        raise ValueError(str(last_error or "the model returned invalid JSON"))

    @staticmethod
    def _memory_snapshot(row: dict) -> dict:
        snapshot = {
            "key": str(row.get("key") or ""),
            "value": str(row.get("value") or ""),
            "term": str(row.get("term") or "long"),
            "scope": str(row.get("scope") or ""),
            "category": str(row.get("category") or "general"),
            "session_id": str(row.get("session_id") or ""),
        }
        if row.get("updated_at"):
            snapshot["updated_at"] = row["updated_at"]
        return snapshot

    @staticmethod
    def _is_memory_index(row: dict) -> bool:
        return (row.get("key") == MEMORY_INDEX_KEY and row.get("scope") == "global"
                and row.get("term", "long") == "long")

    @classmethod
    def _dream_changes(cls, operations: list[dict], memories: dict[str, dict]) -> list[dict]:
        changes: list[dict] = []
        updated: set[str] = set()
        deleted: set[str] = set()
        known_sessions = {
            str(row.get("session_id") or "").strip()
            for row in memories.values()
            if str(row.get("session_id") or "").strip()
        }
        touched = {
            str(item.get("id") or "").strip()
            for item in operations
            if str(item.get("op") or "").strip().lower() in ("update", "promote", "delete")
            and str(item.get("id") or "").strip()
        }
        for item in operations:
            op = str(item.get("op") or "").strip().lower()
            if not op:
                op = "update" if str(item.get("id") or "").strip() else "create"
            if op == "promote":
                op = "update"
            memory_id = str(item.get("id") or "").strip()
            reason = str(item.get("reason") or "").strip()[:400]
            if op == "update":
                current = memories.get(memory_id)
                if current is None:
                    raise ValueError(f"memory not found: {memory_id}")
                if memory_id in updated:
                    raise ValueError(f"memory is changed twice: {memory_id}")
                if memory_id in deleted:
                    raise ValueError(f"memory is updated and deleted: {memory_id}")
                key = item.get("key")
                value = item.get("value")
                term = item.get("term")
                key = (str(current.get("key") or "")
                       if key is None else str(key).strip())
                value = (str(current.get("value") or "")
                         if value is None else str(value))
                if not key:
                    raise ValueError("a memory key cannot be empty")
                if len(key) > DREAM_MAX_KEY_CHARS and key != current.get("key"):
                    raise ValueError("a memory key is too long")
                if not value.strip():
                    raise ValueError("a memory value cannot be empty")
                if len(value) > DREAM_MAX_VALUE_CHARS and value != current.get("value"):
                    raise ValueError("a memory value is too long")
                term = str(term or current.get("term") or "long").strip()
                if term not in ("long", "short"):
                    raise ValueError("term must be long or short")
                category = str(
                    item.get("category") or current.get("category") or "general"
                ).strip().lower()
                if category not in MEMORY_CATEGORIES:
                    raise ValueError(
                        "category must be one of " + ", ".join(MEMORY_CATEGORIES)
                    )
                session_id = str(
                    item.get("session_id") or current.get("session_id") or ""
                ).strip()
                if term == "short":
                    if not session_id or session_id not in known_sessions:
                        raise ValueError(
                            f"a short-term memory needs an existing session: {memory_id}"
                        )
                    scope = f"session:{session_id}"
                else:
                    scope = "global"
                    session_id = ""
                before_key = str(current.get("key") or "")
                before_value = str(current.get("value") or "")
                before_term = str(current.get("term") or "long")
                before_scope = str(current.get("scope") or "")
                before_category = str(current.get("category") or "general")
                if (
                    key == before_key
                    and value == before_value
                    and term == before_term
                    and scope == before_scope
                    and category == before_category
                ):
                    updated.add(memory_id)
                    continue
                change = {
                    "op": "update",
                    "id": memory_id,
                    "key": key,
                    "value": value,
                    "term": term,
                    "scope": scope,
                    "category": category,
                    "before": before_value,
                    "before_key": before_key,
                    "before_category": before_category,
                    "expected": cls._memory_snapshot(current),
                    "reason": reason,
                }
                if session_id:
                    change["session_id"] = session_id
                changes.append(change)
                updated.add(memory_id)
            elif op == "create":
                key = str(item.get("key") or "").strip()
                value = item.get("value")
                if not key:
                    raise ValueError("a new memory needs a key")
                if len(key) > DREAM_MAX_KEY_CHARS:
                    raise ValueError("a memory key is too long")
                if not isinstance(value, str) or not value.strip():
                    raise ValueError("a memory value cannot be empty")
                if len(value) > DREAM_MAX_VALUE_CHARS:
                    raise ValueError("a memory value is too long")
                term = str(item.get("term") or "long").strip()
                if term not in ("long", "short"):
                    raise ValueError("term must be long or short")
                category = str(item.get("category") or "general").strip().lower()
                if category not in MEMORY_CATEGORIES:
                    raise ValueError(
                        "category must be one of " + ", ".join(MEMORY_CATEGORIES)
                    )
                session_id = str(item.get("session_id") or "").strip()
                if term == "short" and (
                    not session_id or session_id not in known_sessions
                ):
                    raise ValueError("a new short-term memory needs an existing session")
                scope = "global" if term == "long" else f"session:{session_id}"
                duplicate = any(
                    row_id not in touched
                    and str(row.get("key") or "") == key
                    and str(row.get("value") or "") == value.strip()
                    and str(row.get("term") or "long") == term
                    and str(row.get("scope") or "") == scope
                    and str(row.get("category") or "general") == category
                    for row_id, row in memories.items()
                )
                if duplicate:
                    continue
                change = {
                    "op": "create",
                    "key": key,
                    "value": value.strip(),
                    "term": term,
                    "scope": scope,
                    "category": category,
                    "reason": reason,
                }
                if term == "short":
                    change["session_id"] = session_id
                changes.append(change)
            elif op == "delete":
                current = memories.get(memory_id)
                if current is None:
                    raise ValueError(f"memory not found: {memory_id}")
                if memory_id in updated:
                    raise ValueError(f"memory is updated and deleted: {memory_id}")
                if memory_id in deleted:
                    continue
                changes.append(
                    {
                        "op": "delete",
                        "id": memory_id,
                        "key": str(current.get("key") or ""),
                        "value": str(current.get("value") or ""),
                        "before": str(current.get("value") or ""),
                        "expected": cls._memory_snapshot(current),
                        "term": str(current.get("term") or "long"),
                        "scope": str(current.get("scope") or ""),
                        "category": str(current.get("category") or "general"),
                        "reason": reason,
                    }
                )
                deleted.add(memory_id)
            else:
                raise ValueError(f"unknown memory operation: {op}")
        if len(changes) > DREAM_MAX_CHANGES:
            raise ValueError(f"too many changes (the limit is {DREAM_MAX_CHANGES})")
        return changes

    def dream_agent_memory(self) -> dict:
        memories = self.agent_memories().get("memories") or []
        counts = {"create": 0, "update": 0, "delete": 0}
        if not memories:
            return {
                "summary": "No memories to dream.",
                "scanned": 0,
                "changes": [],
                "counts": counts,
            }
        if len(memories) > DREAM_MAX_ITEMS:
            raise ValueError(
                f"too many memories to dream at once ({len(memories)}; "
                f"the limit is {DREAM_MAX_ITEMS})"
            )
        known: dict[str, dict] = {}
        entries: list[dict] = []
        for item in memories:
            memory_id = str(item.get("id") or "").strip()
            if not memory_id:
                continue
            row = {
                "id": memory_id,
                **self._memory_snapshot(item),
                "created_at": str(item.get("created_at") or ""),
                "last_used_at": str(item.get("last_used_at") or ""),
            }
            known[memory_id] = row
            entries.append(row)
        payload = json.dumps(entries, ensure_ascii=False)
        if len(payload) > DREAM_MAX_CHARS:
            raise ValueError(
                "the selected memories are too large to dream at once "
                f"({len(payload)} characters; the limit is {DREAM_MAX_CHARS})"
            )
        data = self._dream_completion_retry(
            "Review and consolidate the memories below. Promote durable session "
            "memory, merge duplicates, split mixed entries, and rewrite long-term "
            "entries for clarity. Return JSON only with the operations that change "
            "something.\n\n" + payload
        )
        changes = self._dream_changes(data["operations"], known)
        counts = {
            name: sum(1 for change in changes if change["op"] == name)
            for name in ("create", "update", "delete")
        }
        promoted = sum(
            1
            for change in changes
            if change["op"] == "update"
            and str(known.get(change["id"], {}).get("term") or "long") != "long"
            and change["term"] == "long"
        )
        parts = []
        if counts["update"]:
            parts.append(f"{counts['update']} updated")
        if counts["create"]:
            parts.append(f"{counts['create']} new")
        if counts["delete"]:
            parts.append(f"{counts['delete']} removed")
        detail = ", ".join(parts)
        summary = data["summary"] or (
            f"Dreaming proposed {len(changes)} changes across {len(entries)} "
            "memories"
            + (f" ({detail})" if detail else "")
            + ". Nothing is saved until you apply them."
        )
        return {
            "summary": summary,
            "scanned": len(entries),
            "changes": changes,
            "counts": counts,
            "promoted": promoted,
            "request_id": secrets.token_hex(16),
        }

    def classify_agent_memory(self) -> dict:
        memories = self.agent_memories().get("memories") or []
        counts = {"create": 0, "update": 0, "delete": 0}
        if not memories:
            return {
                "summary": "No memories to classify.",
                "scanned": 0,
                "changes": [],
                "counts": counts,
            }
        if len(memories) > DREAM_MAX_ITEMS:
            raise ValueError(
                f"too many memories to classify at once ({len(memories)}; "
                f"the limit is {DREAM_MAX_ITEMS})"
            )
        known: dict[str, dict] = {}
        entries: list[dict] = []
        for item in memories:
            memory_id = str(item.get("id") or "").strip()
            if not memory_id:
                continue
            row = {"id": memory_id, **self._memory_snapshot(item)}
            known[memory_id] = row
            entries.append({**row, "value": row["value"][:500]})
        payload = json.dumps(entries, ensure_ascii=False)
        if len(payload) > DREAM_MAX_CHARS:
            raise ValueError(
                "the selected memories are too large to classify at once "
                f"({len(payload)} characters; the limit is {DREAM_MAX_CHARS})"
            )
        data = self._dream_completion_retry(
            "Assign exactly one category to every memory below. Do not change a "
            "key or a value.\n\n" + payload,
            CLASSIFY_SYSTEM_PROMPT,
        )
        operations: list[dict] = []
        for item in data["operations"]:
            memory_id = str(item.get("id") or "").strip()
            category = str(item.get("category") or "").strip().lower()
            if memory_id in known and category in MEMORY_CATEGORIES:
                operations.append(
                    {"op": "update", "id": memory_id, "category": category}
                )
        index_id = next(
            (
                memory_id
                for memory_id, row in known.items()
                if self._is_memory_index(row)
            ),
            "",
        )
        if index_id:
            operations = [op for op in operations if op["id"] != index_id]
        projected = {op["id"]: op["category"] for op in operations}
        index_operation, _ = self._category_index(known.values(), projected)
        changes = self._dream_changes(operations + [index_operation], known)
        counts = {
            name: sum(1 for change in changes if change["op"] == name)
            for name in ("create", "update", "delete")
        }
        return {
            "summary": (
                f"Classified {len(operations)} of {len(entries)} memories and "
                f"rebuilt the category index. Nothing is saved until you apply."
            ),
            "scanned": len(entries),
            "classified": len(operations),
            "request_id": secrets.token_hex(16),
            "changes": changes,
            "counts": counts,
        }

    def merge_agent_memory(self) -> dict:
        memories = self.agent_memories().get("memories") or []
        counts = {"create": 0, "update": 0, "delete": 0}
        if not memories:
            return {
                "summary": "No memories to merge.",
                "scanned": 0,
                "changes": [],
                "counts": counts,
            }
        known: dict[str, dict] = {}
        entries: list[dict] = []
        for item in memories:
            memory_id = str(item.get("id") or "").strip()
            if not memory_id:
                continue
            if (
                str(item.get("term") or "long") == "short"
                or str(item.get("scope") or "") != "global"
            ):
                continue
            row = {"id": memory_id, **self._memory_snapshot(item)}
            known[memory_id] = row
            entries.append(row)
        if len(entries) < 2:
            return {
                "summary": "Nothing to merge.",
                "scanned": len(entries),
                "changes": [],
                "counts": counts,
            }
        def group_key(row: dict) -> tuple[str, str]:
            key = str(row.get("key") or "")
            base = re.sub(r"(?i)[\s_-]*part[\s_-]*\d+\s*$", "", key)
            base = re.sub(r"\s+-\s+.*$", "", base)
            return (str(row.get("category") or "general"), base.lower()[:80])

        entries.sort(key=group_key)
        batches: list[list[dict]] = []
        batch: list[dict] = []
        batch_chars = 0
        for row in entries:
            size = len(row["key"]) + len(row["value"])
            if batch and (len(batch) >= 40 or batch_chars + size > 12_000):
                batches.append(batch)
                batch = []
                batch_chars = 0
            batch.append(row)
            batch_chars += size
        if batch:
            batches.append(batch)
        operations: list[dict] = []
        merged_groups = 0
        for batch in batches:
            batch_operations, batch_groups = self._merge_batch(batch, known)
            operations.extend(batch_operations)
            merged_groups += batch_groups
        if not operations:
            return {
                "summary": "No related entries to merge.",
                "scanned": len(entries),
                "changes": [],
                "counts": counts,
                "merged": 0,
            }
        changes = self._dream_changes(operations, known)
        updated = {change["id"] for change in changes if change["op"] == "update"}
        # A merge also depends on survivors that already have the desired content.
        guards = [
            {"id": op["id"], "expected": self._memory_snapshot(known[op["id"]])}
            for op in operations if op["op"] == "update" and op["id"] not in updated
        ]
        counts = {
            name: sum(1 for change in changes if change["op"] == name)
            for name in ("create", "update", "delete")
        }
        return {
            "summary": (
                f"Merged {merged_groups} groups: {merged_groups} kept "
                f"and {counts['delete']} old entries deleted. Nothing is saved "
                "until you apply."
            ),
            "scanned": len(entries),
            "merged": merged_groups,
            "guards": guards,
            "request_id": secrets.token_hex(16),
            "changes": changes,
            "counts": counts,
        }

    def _merge_batch(
        self, batch: list[dict], known: dict[str, dict]
    ) -> tuple[list[dict], int]:
        batch_ids = {row["id"] for row in batch}
        try:
            payload = json.dumps(batch, ensure_ascii=False)
            data = self._dream_completion_retry(
                "Find groups of long-term memories that describe the same topic "
                "and merge each group into one short entry. The first id in a "
                "group is kept; the others will be deleted.\n\n" + payload,
                MERGE_SYSTEM_PROMPT,
            )
            operations: list[dict] = []
            used: set[str] = set()
            groups = 0
            for item in data["operations"]:
                if str(item.get("op") or "").strip().lower() != "merge":
                    continue
                ids = item.get("ids")
                if not isinstance(ids, list):
                    continue
                ids = [
                    str(memory_id).strip()
                    for memory_id in ids
                    if str(memory_id).strip()
                ]
                ids = list(dict.fromkeys(ids))
                if len(ids) < 2 or any(
                    memory_id not in batch_ids for memory_id in ids
                ):
                    continue
                if any(memory_id in used for memory_id in ids):
                    continue
                survivor = known[ids[0]]
                key = str(item.get("key") or survivor.get("key") or "").strip()
                value = item.get("value")
                category = str(
                    item.get("category")
                    or survivor.get("category")
                    or "general"
                ).strip().lower()
                if not key or len(key) > DREAM_MAX_KEY_CHARS:
                    continue
                if not isinstance(value, str) or not value.strip():
                    continue
                if len(value) > MERGE_MAX_VALUE_CHARS:
                    continue
                if category not in MEMORY_CATEGORIES:
                    continue
                merged_fact = (key, value.strip(), category)
                facts = [
                    (known[mid]["key"], known[mid]["value"], known[mid]["category"])
                    for mid in ids
                ]
                if merged_fact == facts[0] and any(fact != merged_fact for fact in facts[1:]):
                    continue
                operations.append({
                    "op": "update",
                    "id": ids[0],
                    "key": key,
                    "value": value.strip(),
                    "term": "long",
                    "scope": "global",
                    "category": category,
                    "reason": str(item.get("reason") or "").strip()[:400],
                })
                for memory_id in ids[1:]:
                    operations.append({"op": "delete", "id": memory_id})
                used.update(ids)
                groups += 1
            return operations, groups
        except ValueError:
            if len(batch) <= 1:
                raise
            middle = len(batch) // 2
            left, left_groups = self._merge_batch(batch[:middle], known)
            right, right_groups = self._merge_batch(batch[middle:], known)
            return left + right, left_groups + right_groups

    @classmethod
    def _condense_split(cls, row: dict, plan) -> list[dict]:
        if not isinstance(plan, dict):
            return []
        cuts = plan.get("cuts")
        if not isinstance(cuts, list) or not 1 <= len(cuts) <= CONDENSE_MAX_CUTS:
            return []
        original = row["value"]
        previous = 0
        parts = []
        keys = [row["key"]]
        categories = [plan.get("category")]
        for cut in cuts:
            if not isinstance(cut, dict):
                return []
            start = cut.get("start")
            label = cut.get("key")
            if not isinstance(start, str) or not start.strip() or not isinstance(label, str):
                return []
            pos = original.find(start)
            if pos <= previous or original.find(start, pos + 1) != -1:
                return []
            label = label.strip()
            if not 1 <= len(label) <= 80:
                return []
            key = row["key"][:DREAM_MAX_KEY_CHARS - len(label) - 3] + " · " + label
            if key in keys:
                return []
            parts.append(original[previous:pos])
            previous = pos
            keys.append(key)
            categories.append(cut.get("category"))
        parts.append(original[previous:])
        if any(not part.strip() or len(part) > 400 for part in parts):
            return []
        categories = [name if name in MEMORY_CATEGORIES else row["category"] for name in categories]
        common = {"term": "long", "scope": "global"}
        changes = [{
            **common, "op": "update", "id": row["id"], "key": keys[0], "value": parts[0],
            "category": categories[0], "before_category": row["category"],
            "before": original, "expected": cls._memory_snapshot(row),
        }]
        for key, part, category in zip(keys[1:], parts[1:], categories[1:]):
            child = {**common, "op": "create", "key": key, "value": part, "category": category, "if_absent": True}
            if row["session_id"]:
                child["session_id"] = row["session_id"]
            changes.append(child)
        return changes

    def _condense_batch(self, batch: list[dict]) -> tuple[list[dict], int]:
        payload = json.dumps([{k: row[k] for k in ("id", "key", "value", "category")} for row in batch], ensure_ascii=False)
        result = self._dream_completion_retry("Find independent facts in these memories.\n\n" + payload,
                                             CONCISE_SYSTEM_PROMPT)
        plans = {}
        for proposal in result["operations"]:
            entry_id = proposal.get("id")
            if isinstance(entry_id, str):
                plans[entry_id] = None if entry_id in plans else proposal
        changes = []
        retained = 0
        for row in batch:
            if row["id"] in plans:
                split = self._condense_split(row, plans[row["id"]])
                if split:
                    changes.extend(split)
                else:
                    retained += 1
        return changes, retained

    def _condense_page(self, cursor: str) -> dict:
        legacy_prefix = "legacy:"
        before = None
        if cursor.startswith(legacy_prefix):
            timestamp, separator, memory_id = cursor[len(legacy_prefix):].partition("|")
            if not separator or not timestamp or not memory_id:
                raise ValueError("invalid memory cursor")
            before = (timestamp, memory_id)
        else:
            page = self.agent_memories(scope="global", limit=CONDENSE_PAGE_SIZE,
                                       page_size=CONDENSE_PAGE_SIZE, cursor=cursor)
            if "next_cursor" in page:
                return page
            if cursor:
                raise ValueError("The agent paging protocol changed. Start a new memory review.")

        # Older sidecars accept page_size but only implement scope and limit.
        # Newest first keeps newly split facts out of the rest of this review.
        def position(row):
            return row["created_at"], row["id"]

        rows = self.agent_memories(scope="global", limit=-1)["memories"]
        remaining = sorted((row for row in rows if row["scope"] == "global"
                            and row.get("term", "long") == "long"
                            and (before is None or position(row) < before)),
                           key=position, reverse=True)
        items = remaining[:CONDENSE_PAGE_SIZE]
        next_cursor = None
        if len(remaining) > len(items):
            timestamp, memory_id = position(items[-1])
            next_cursor = f"{legacy_prefix}{timestamp}|{memory_id}"
        return {"memories": items, "next_cursor": next_cursor}

    def concise_agent_memory(self, cursor: str = "") -> dict:
        page = self._condense_page(cursor)
        rows = []
        retained = 0
        for memory in page.get("memories", []):
            row = {"id": memory["id"], **self._memory_snapshot(memory)}
            if (row["scope"] != "global" or row["term"] != "long" or self._is_memory_index(row)
                    or row["key"] == "last-known-location"):
                continue
            rows.append(row)
        batches = []
        batch = []
        chars = 0
        for row in rows:
            size = len(row["value"]) + len(row["key"])
            if size > CONDENSE_BATCH_CHARS:
                retained += 1
                continue
            if batch and (len(batch) >= 6 or chars + size > CONDENSE_BATCH_CHARS):
                batches.append(batch)
                batch, chars = [], 0
            batch.append(row)
            chars += size
        if batch:
            batches.append(batch)
        changes = []
        for batch in batches:
            proposed, invalid = self._condense_batch(batch)
            changes.extend(proposed)
            retained += invalid
        counts = {op: sum(change["op"] == op for change in changes) for op in ("create", "update", "delete")}
        return {
            "mode": "condense", "scanned": len(rows), "retained": retained,
            "summary": f"Reviewed {len(rows)} global memories. Proposed splits for {counts['update']} entries.",
            "next_cursor": page["next_cursor"], "request_id": secrets.token_hex(16),
            "changes": changes, "counts": counts,
        }

    def _category_index(self, memories, projected: dict) -> tuple[dict, dict]:
        long_term = [row for row in memories
                     if row.get("scope") == "global" and row.get("term", "long") == "long"]
        index = next((row for row in long_term if self._is_memory_index(row)), None)
        counts = {name: 0 for name in MEMORY_CATEGORIES}
        for row in long_term:
            category = projected.get(row["id"], row.get("category") or "general")
            if row is index:
                category = "reference"
            counts[category] = counts.get(category, 0) + 1
        if index is None:
            counts["reference"] += 1
        total = sum(counts.values())
        today = time.strftime("%Y-%m-%d")
        summary = "；".join(
            f"{MEMORY_CATEGORY_TITLES[name]} {counts[name]}"
            for name in MEMORY_CATEGORIES if counts[name]
        )
        legend = "；".join(
            f"{name}={MEMORY_CATEGORY_TITLES[name]}" for name in MEMORY_CATEGORIES
        )
        change = {
            "op": "create" if index is None else "update",
            "key": MEMORY_INDEX_KEY,
            "value": (f"记忆库分类索引（{today}）：长期记忆 {total} 条。{summary}。"
                      f"分类：{legend}。按分类筛选或搜索 key。"),
            "term": "long",
            "scope": "global",
            "category": "reference",
            "reason": "Rebuild the memory category index.",
        }
        if index is not None:
            change["id"] = index["id"]
        return change, {"total": total, "counts": counts}

    def refresh_memory_index(self) -> dict:
        # The management list is paged; the index counts every global memory.
        memories = self.agent_memories(scope="global", limit=-1).get("memories") or []
        known = {row["id"]: row for row in memories}
        operation, result = self._category_index(memories, {})
        changes = self._dream_changes([operation], known)
        if changes:
            self._apply_memory_batch(secrets.token_hex(16), changes)
        return result

    def _apply_memory_batch(self, request_id: str, changes: list, guards: list | None = None) -> dict:
        if not isinstance(request_id, str) or not request_id:
            raise ValueError("generate a new memory preview before applying")
        operations = []
        fields = ("key", "value", "category", "term", "scope", "session_id")
        for change in changes:
            if not isinstance(change, dict):
                raise ValueError("each change must be an object")
            op = change.get("op")
            if op not in ("create", "update", "delete"):
                raise ValueError(f"unknown memory operation: {op}")
            operation = {"op": op}
            if op != "create":
                expected = change.get("expected")
                if not isinstance(expected, dict) or not all(k in expected for k in fields):
                    raise ValueError("generate a new memory preview before applying")
                operation.update(id=change.get("id"), expected=expected)
            if op != "delete":
                operation.update({key: change[key] for key in fields if key in change})
            if op == "create" and (self._is_memory_index(operation) or change.get("if_absent") is True):
                operation["if_absent"] = True
            operations.append(operation)
        payload = {"request_id": request_id, "changes": operations}
        if guards:
            payload["guards"] = guards
        port, key = self._agent_target()
        status, result = mcp.http_json(
            f"http://127.0.0.1:{port}/v1/agent/memories/batch",
            method="POST", body=payload, api_key=key, timeout=60,
        )
        if status == 409:
            raise ValueError("memory changed since preview; generate a new preview")
        if status in (404, 405):
            raise ValueError("update the agent sidecar to apply memory previews")
        if status != 200 or not isinstance(result, dict):
            raise ValueError(f"cannot apply the memory batch (HTTP {status})")
        return result

    def apply_agent_memory_dream(self, body: dict) -> dict:
        changes = body.get("changes")
        if not isinstance(changes, list):
            raise ValueError("changes must be a list")
        if len(changes) > DREAM_MAX_CHANGES:
            raise ValueError(f"too many changes (the limit is {DREAM_MAX_CHANGES})")
        result = self._apply_memory_batch(body.get("request_id"), changes, body.get("guards"))
        if body.get("refresh_index"):
            try:
                result["index"] = self.refresh_memory_index()
            except ValueError as error:
                raise ValueError(
                    f"memory changes were applied; retry this preview to refresh the index ({error})"
                ) from error
        return result

    def rename_agent_session(self, session_id: str, title: str) -> dict:
        session_id = str(session_id or "").strip()
        title = str(title or "").strip()
        if not session_id:
            raise ValueError("id is required")
        if not title:
            raise ValueError("title is required")
        port, key = self._agent_target()
        encoded = urllib.parse.quote(session_id, safe="")
        status, body = mcp.http_json(
            f"http://127.0.0.1:{port}/v1/agent/sessions/{encoded}/rename",
            method="POST", body={"title": title[:200]}, api_key=key, timeout=10,
        )
        if status != 200 or not isinstance(body, dict):
            raise ValueError(f"cannot rename that agent session (HTTP {status})")
        return body

    def delete_agent_session(self, session_id: str) -> dict:
        session_id = str(session_id or "").strip()
        if not session_id:
            raise ValueError("id is required")
        port, key = self._agent_target()
        encoded = urllib.parse.quote(session_id, safe="")
        status, body = mcp.http_json(
            f"http://127.0.0.1:{port}/v1/agent/sessions/{encoded}",
            method="DELETE", api_key=key, timeout=10,
        )
        if status not in (200, 404):
            raise ValueError(f"cannot delete that agent session (HTTP {status})")
        return {"deleted": session_id}

    def agent_attachment(self, path: str) -> tuple[str, bytes]:
        value = str(path or "").strip()
        if not value:
            raise ValueError("path is required")
        port, key = self._agent_target()
        url = (f"http://127.0.0.1:{port}/v1/agent/attachments?path="
               + urllib.parse.quote(value, safe=""))
        request = urllib.request.Request(url, headers={"Authorization": f"Bearer {key}"})
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(request, timeout=20) as response:
                data = response.read(32 * 1024 * 1024 + 1)
                if len(data) > 32 * 1024 * 1024:
                    raise ValueError("attachment is larger than 32 MB")
                return response.headers.get_content_type(), data
        except urllib.error.HTTPError as error:
            raise ValueError(f"cannot read attachment (HTTP {error.code})") from None
        except (OSError, ValueError) as error:
            raise ValueError(f"cannot read attachment: {error}") from None

    def pick_folder(self, initial: str = "") -> dict:
        """Open the host's native folder picker (Windows). The page runs locally, so this is the same dialog Explorer uses."""
        if os.name != "nt":
            raise ValueError("the native folder picker is available on Windows; type the folder path")
        if not _FOLDER_LOCK.acquire(blocking=False):
            raise ValueError("a folder picker is already open")
        try:
            powershell = shutil.which("powershell.exe") or shutil.which("powershell")
            if not powershell:
                bundled = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
                if bundled.is_file():
                    powershell = str(bundled)
            if not powershell:
                raise ValueError("PowerShell was not found; type the folder path")
            script = r"""
Add-Type -AssemblyName System.Windows.Forms
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
$owner = New-Object System.Windows.Forms.Form
$owner.Text = 'Lum'
$owner.ShowInTaskbar = $false
$owner.TopMost = $true
$owner.WindowState = 'Minimized'
$owner.Show()
$dialog = New-Object System.Windows.Forms.FolderBrowserDialog
$dialog.Description = '选择模型可访问的本地文件夹'
$dialog.ShowNewFolderButton = $true
if ($env:LUM_FOLDER_INITIAL) { $dialog.SelectedPath = $env:LUM_FOLDER_INITIAL }
$result = $dialog.ShowDialog($owner)
$owner.Close()
if ($result -eq [System.Windows.Forms.DialogResult]::OK) { [Console]::Out.Write($dialog.SelectedPath) }
"""
            env = dict(os.environ, LUM_FOLDER_INITIAL=initial or "")
            proc = subprocess.run(
                [powershell, "-NoProfile", "-STA", "-Command", script],
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=300,
            )
            if proc.returncode != 0:
                detail = (proc.stderr or proc.stdout or "the folder picker failed").strip()
                raise ValueError(detail[:300])
            return {"path": (proc.stdout or "").strip()}
        finally:
            _FOLDER_LOCK.release()

    def browse(self, path: str = "") -> dict:
        path = str(path or "").strip()
        if not path:
            roots = []
            for letter in string.ascii_uppercase:
                root = f"{letter}:\\"
                if os.path.isdir(root):
                    roots.append({"label": root, "path": root})
            for share in ("Family", "web", "home", "photo", "video", "music"):
                root = rf"\\192.168.50.45\{share}"
                if os.path.isdir(root):
                    roots.append({"label": root, "path": root})
            home = str(Path.home())
            if home not in {item["path"] for item in roots}:
                roots.append({"label": f"Home ({home})", "path": home})
            return {"path": "", "parent": None, "roots": roots, "dirs": []}

        normalized = path.rstrip("\\/") or path
        if not os.path.isdir(normalized):
            raise ValueError(f"not a folder: {path}")
        dirs = []
        try:
            with os.scandir(normalized) as entries:
                for entry in entries:
                    try:
                        if entry.is_dir():
                            dirs.append({"name": entry.name, "path": entry.path})
                    except OSError:
                        continue
        except OSError as error:
            raise ValueError(f"cannot read folder: {error}") from None
        dirs.sort(key=lambda item: item["name"].lower())
        parent = os.path.dirname(normalized) or None
        if parent and parent == normalized:
            parent = None
        if normalized.startswith("\\\\") and len(
            [part for part in normalized.strip("\\").split("\\") if part]
        ) <= 2:
            parent = None
        return {"path": normalized, "parent": parent, "roots": [], "dirs": dirs}

    def _read_store(self, name: str, default):
        path = self.store_dir / name
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return default

    def _write_store(self, name: str, value) -> None:
        path = self.store_dir / name
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(value, indent=1, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)

    def sessions(self) -> dict:
        try:
            live = self.tasks()
        except ValueError as e:
            live = {"tasks": [], "finished": [], "summary": str(e)}
        saved = self._read_store("sessions.json", [])
        return {"live": live, "saved": saved if isinstance(saved, list) else []}

    def save_session(self, body: dict) -> dict:
        session_id = str(body.get("id") or "").strip()
        if not session_id:
            raise ValueError("id is required")
        data = self.tasks()
        requests = [t for t in (data.get("tasks", []) + data.get("finished", []))
                    if t.get("session") == session_id]
        if not requests:
            raise ValueError("no requests in that session to save")
        saved = self._read_store("sessions.json", [])
        if not isinstance(saved, list):
            saved = []
        entry = {"id": session_id, "saved_at": time.time(),
                 "model": requests[-1].get("model"), "requests": requests}
        saved = [s for s in saved if s.get("id") != session_id]
        saved.insert(0, entry)
        self._write_store("sessions.json", saved[:100])
        return {"saved": entry, "sessions": saved[:100]}

    def delete_session(self, body: dict) -> dict:
        session_id = str(body.get("id") or "").strip()
        if not session_id:
            raise ValueError("id is required")
        saved = self._read_store("sessions.json", [])
        saved = [s for s in saved if isinstance(s, dict) and s.get("id") != session_id]
        self._write_store("sessions.json", saved)
        return {"sessions": saved}

    def memory(self) -> dict:
        items = self._read_store("memory.json", [])
        return {"items": items if isinstance(items, list) else []}

    def save_memory(self, body: dict) -> dict:
        title = str(body.get("title") or "").strip()
        content = str(body.get("content") or "").strip()
        if not title and not content:
            raise ValueError("title or content is required")
        tags = body.get("tags")
        if isinstance(tags, str):
            tags = [t.strip() for t in tags.split(",") if t.strip()]
        if not isinstance(tags, list):
            tags = []
        items = self._read_store("memory.json", [])
        if not isinstance(items, list):
            items = []
        entry_id = str(body.get("id") or "").strip()
        now = time.time()
        if entry_id:
            entry = next((x for x in items if x.get("id") == entry_id), None)
            if entry is None:
                raise ValueError("no memory with that id")
            entry.update({"title": title, "content": content, "tags": tags, "updated": now})
        else:
            entry = {"id": secrets.token_hex(6), "title": title, "content": content,
                     "tags": tags, "created": now, "updated": now}
            items.insert(0, entry)
        self._write_store("memory.json", items[:200])
        return {"item": entry, "items": items[:200]}

    def delete_memory(self, body: dict) -> dict:
        entry_id = str(body.get("id") or "").strip()
        if not entry_id:
            raise ValueError("id is required")
        items = self._read_store("memory.json", [])
        items = [x for x in items if isinstance(x, dict) and x.get("id") != entry_id]
        self._write_store("memory.json", items)
        return {"items": items}


class Handler(BaseHTTPRequestHandler):
    server_version = "StrataConfig/1.0"

    def log_message(self, fmt, *args):
        sys.stderr.write("[strata-config] " + (fmt % args) + "\n")

    def _app(self) -> App:
        return self.server.app

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        try:
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
            pass  # A navigation or closed tab can cancel a pending response.

    def _json(self, code: int, value) -> None:
        self._send(code, json.dumps(value, ensure_ascii=False).encode("utf-8"),
                   "application/json; charset=utf-8")

    def _error(self, code: int, message) -> None:
        self._json(code, {"error": {"message": str(message)}})

    def _loopback_only(self) -> bool:
        return self.server.server_address[0] in {"127.0.0.1", "::1", "localhost"}

    def _allowed_hostnames(self) -> set[str]:
        names = {"127.0.0.1", "localhost", "::1"}
        if self._loopback_only():
            return names
        names.add(socket.gethostname().lower())
        names.update(address.lower() for address in lan_addresses())
        return names

    @staticmethod
    def _private_name(host: str) -> bool:
        return host.endswith((".home", ".home.arpa", ".ts.net"))

    def _host_ok(self) -> bool:
        host = (self.headers.get("Host") or "").strip().lower()
        port = self.server.server_address[1]
        try:
            split = urllib.parse.urlsplit(f"//{host}")
            hostname = (split.hostname or "").lower()
            hostport = split.port
        except ValueError:
            return False
        if hostport != port:
            return False
        if hostname in self._allowed_hostnames():
            return True
        return not self._loopback_only() and self._private_name(hostname)

    def _token_ok(self) -> bool:
        given = self.headers.get("X-Strata-Token") or ""
        return given.isascii() and hmac.compare_digest(given, self._app().token)

    def _local_account_client(self) -> bool:
        return (
            self.client_address[0] in {"127.0.0.1", "::1"}
            and urllib.parse.urlsplit("//" + self.headers["Host"]).hostname in {"127.0.0.1", "::1", "localhost"}
            and self.headers.get("X-Lum-Account-Client") == "stdio"
            and not any(key.lower() in {"origin", "cookie", "forwarded"} or
                        key.lower().startswith(("sec-fetch-", "x-forwarded-")) for key in self.headers)
        )

    def _direct_accounts_request(self, path):
        if path == "/api/accounts" or path.startswith("/api/accounts/"):
            if any(key.lower().startswith("x-forwarded-") or key.lower() == "forwarded" for key in self.headers):
                self._error(403, f"请在此电脑打开 http://127.0.0.1:{self.server.server_port}/#accounts 管理账号。")
                return False
        return True

    def _origin_ok(self) -> bool:
        origin = (self.headers.get("Origin") or "").rstrip("/")
        if not origin:
            return True
        try:
            parsed = urllib.parse.urlsplit(origin)
            port = parsed.port or (443 if parsed.scheme == "https" else 80)
        except ValueError:
            return False
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            return False
        hostname = parsed.hostname.lower()
        if hostname in self._allowed_hostnames() and port == self.server.server_address[1]:
            return True
        forwarded = (self.headers.get("X-Forwarded-Host") or "").strip().lower()
        if forwarded and not self._loopback_only():
            try:
                proxy = urllib.parse.urlsplit(f"//{forwarded}")
                proxy_port = proxy.port or (443 if parsed.scheme == "https" else 80)
                if (proxy.hostname or "").lower() == hostname and proxy_port == port:
                    return True
            except ValueError:
                pass
        return not self._loopback_only() and self._private_name(hostname)

    def _body(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if length < 0:
            raise ValueError("invalid request body length")
        if length == 0:
            return {}
        if length > MAX_BODY:
            raise ValueError("request body is too large")
        raw = self.rfile.read(length)
        try:
            value = json.loads(raw or b"{}")
        except ValueError:
            raise ValueError("the request body is not JSON") from None
        if not isinstance(value, dict):
            raise ValueError("the request body must be a JSON object")
        return value

    def do_GET(self):
        if not self._host_ok():
            self._error(403, "wrong Host header")
            return
        u = urllib.parse.urlsplit(self.path)
        path = u.path.rstrip("/") or "/"
        if path == "/":
            self._send(200, self.server.html, "text/html; charset=utf-8")
            return
        if path == "/healthz":
            self._json(200, {"ok": True, "engine_update_running": self._app().engine_update.snapshot()["state"] == "running"})
            return
        if path == "/favicon.ico":
            self._send(204, b"", "image/x-icon")
            return
        if path == "/tdesign.css":
            self._send(200, (TOOLS / "tdesign.css").read_bytes(), "text/css; charset=utf-8")
            return
        if path == "/config_ui_shadcn.css":
            self._send(200, (TOOLS / "config_ui_shadcn.css").read_bytes(), "text/css; charset=utf-8")
            return
        if not self._token_ok():
            self._error(401, "open this page from the address it printed")
            return
        if not self._direct_accounts_request(path):
            return
        query = urllib.parse.parse_qs(u.query)
        try:
            if path == "/api/agent/attachment":
                ctype, data = self._app().agent_attachment(query.get("path", [""])[0])
                self._send(200, data, ctype)
                return
            if path == "/api/state":
                self._json(200, self._app().state(fresh=query.get("fresh", ["0"])[0] == "1"))
            elif path == "/api/engines":
                self._json(200, self._app().engines())
            elif path == "/api/engines/update/progress":
                self._json(200, self._app().engine_update.snapshot())
            elif path == "/api/models":
                self._json(200, self._app().tools.strata_models())
            elif path == "/api/config":
                self._json(200, self._app().config(query.get("model", [""])[0]))
            elif path == "/api/key":
                index = query.get("index", ["-1"])[0]
                self._json(200, self._app().key(query.get("model", [""])[0], int(index)))
            elif path == "/api/modelconfig":
                self._json(200, self._app().model_config(query.get("model", [""])[0]))
            elif path == "/api/logs":
                self._json(200, self._app().logs({k: v[0] for k, v in query.items()}))
            elif path == "/api/console":
                self._json(200, self._app().console({k: v[0] for k, v in query.items()}))
            elif path == "/api/connect":
                port = query.get("port", [None])[0]
                self._json(200, self._app().connect(int(port) if port else None))
            elif path == "/api/tasks":
                self._json(200, self._app().tasks())
            elif path == "/api/plugins":
                self._json(200, self._app().plugins())
            elif path == "/api/accounts":
                self._json(200, self._app().accounts.list())
            elif path == "/api/schedules":
                self._json(200, self._app().schedules())
            elif path == "/api/webhooks":
                self._json(200, self._app().webhooks())
            elif path == "/api/services":
                self._json(200, self._app().services())
            elif path == "/api/errors":
                self._json(200, self._app().agent_errors({k: v[0] for k, v in query.items()}))
            elif path == "/api/places":
                self._json(200, self._app().places(query.get("q", [""])[0]))
            elif path == "/api/agent/sessions":
                self._json(200, self._app().agent_sessions())
            elif path == "/api/agent/session":
                self._json(200, self._app().agent_session(query.get("id", [""])[0]))
            elif path == "/api/agent/memory":
                self._json(200, self._app().agent_memories(
                    query.get("query", [""])[0],
                    query.get("category", [""])[0],
                ))
            elif path == "/api/browse":
                self._json(200, self._app().browse(query.get("path", [""])[0]))
            elif path == "/api/pick-folder":
                self._json(200, self._app().pick_folder(query.get("initial", [""])[0]))
            elif path == "/api/sessions":
                self._json(200, self._app().sessions())
            elif path == "/api/memory":
                self._json(200, self._app().memory())
            else:
                self._error(404, "not found")
        except (mcp.ToolError, ValueError) as e:
            self._error(400, e)
        except Exception as e:                                  # noqa: BLE001
            self._error(500, e)

    def do_POST(self):
        if not self._host_ok():
            self._error(403, "wrong Host header")
            return
        path = urllib.parse.urlsplit(self.path).path.rstrip("/") or "/"
        local_open = path == "/api/accounts/open" and self._local_account_client()
        if not local_open and not (self._token_ok() and self._origin_ok()):
            self._error(403, "this request did not come from the settings page")
            return
        if not (self.headers.get("Content-Type") or "").startswith("application/json"):
            self._error(415, "send application/json")
            return
        if not self._direct_accounts_request(path):
            return
        try:
            body = self._body()
            if path == "/api/config":
                self._json(200, self._app().save_config(body))
            elif path == "/api/engines/activate":
                self._json(200, self._app().activate_engine(body))
            elif path == "/api/engines/add":
                self._json(200, self._app().add_engine_path(body))
            elif path == "/api/engines/register":
                self._json(200, self._app().register_engine_to_control(body))
            elif path == "/api/engines/check":
                self._json(200, self._app().check_engine_update())
            elif path == "/api/engines/update":
                self._json(200, self._app().update_engine())
            elif path == "/api/engines/delete":
                self._json(200, self._app().delete_engine(body))
            elif path == "/api/modelconfig":
                self._json(200, self._app().save_model_config(body))
            elif path == "/api/install/plan":
                self._json(200, self._app().plan(body))
            elif path == "/api/install":
                self._json(200, self._app().install(body))
            elif path == "/api/install/cancel":
                self._json(200, self._app().cancel_install())
            elif path == "/api/start":
                self._json(200, self._app().start(body))
            elif path == "/api/stop":
                self._json(200, self._app().stop(body))
            elif path == "/api/comfy/start":
                self._json(200, self._app().start_comfyui())
            elif path == "/api/comfy/stop":
                self._json(200, self._app().stop_comfyui())
            elif path == "/api/restart":
                self._json(200, self._app().restart_model(body))
            elif path == "/api/headless":
                self._json(200, self._app().headless(body))
            elif path == "/api/tasks/stop":
                self._json(200, self._app().stop_task(body))
            elif path == "/api/tasks/clear":
                self._json(200, self._app().clear_tasks())
            elif path == "/api/plugins":
                self._json(200, self._app().save_plugins(body))
            elif path == "/api/accounts/save":
                self._json(200, self._app().accounts.save(body))
            elif path == "/api/accounts/open":
                self._json(200, self._app().accounts.open_service(body))
            elif path == "/api/accounts/delete":
                self._json(200, self._app().accounts.delete(body))
            elif path == "/api/schedules":
                self._json(200, self._app().create_schedule(body))
            elif path == "/api/schedules/update":
                self._json(200, self._app().update_schedule(body))
            elif path == "/api/schedules/enabled":
                self._json(200, self._app().set_schedule_enabled(
                    body.get("id", ""), bool(body.get("enabled"))
                ))
            elif path == "/api/schedules/delete":
                self._json(200, self._app().delete_schedule(body.get("id", "")))
            elif path == "/api/webhooks":
                self._json(200, self._app().create_webhook(body))
            elif path == "/api/webhooks/update":
                self._json(200, self._app().update_webhook(body))
            elif path == "/api/webhooks/enabled":
                self._json(200, self._app().set_webhook_enabled(
                    body.get("id", ""), bool(body.get("enabled"))
                ))
            elif path == "/api/webhooks/delete":
                self._json(200, self._app().delete_webhook(body.get("id", "")))
            elif path == "/api/services/action":
                self._json(200, self._app().service_action(body))
            elif path == "/api/places/update":
                self._json(200, self._app().update_place(body))
            elif path == "/api/places/delete":
                self._json(200, self._app().delete_place(body.get("id", "")))
            elif path == "/api/agent/session/rename":
                self._json(200, self._app().rename_agent_session(
                    body.get("id", ""), body.get("title", "")
                ))
            elif path == "/api/agent/session/delete":
                self._json(200, self._app().delete_agent_session(body.get("id", "")))
            elif path == "/api/agent/memory":
                self._json(200, self._app().create_agent_memory(body))
            elif path == "/api/agent/memory/update":
                self._json(200, self._app().update_agent_memory(body))
            elif path == "/api/agent/memory/delete":
                self._json(200, self._app().delete_agent_memory(body.get("id", "")))
            elif path == "/api/agent/memory/dream":
                self._json(200, self._app().dream_agent_memory())
            elif path == "/api/agent/memory/merge":
                self._json(200, self._app().merge_agent_memory())
            elif path == "/api/agent/memory/classify":
                self._json(200, self._app().classify_agent_memory())
            elif path == "/api/agent/memory/condense":
                self._json(200, self._app().concise_agent_memory(str(body.get("cursor") or "")))
            elif path == "/api/agent/memory/dream/apply":
                self._json(200, self._app().apply_agent_memory_dream(body))
            elif path == "/api/sessions/save":
                self._json(200, self._app().save_session(body))
            elif path == "/api/sessions/delete":
                self._json(200, self._app().delete_session(body))
            elif path == "/api/memory":
                self._json(200, self._app().save_memory(body))
            elif path == "/api/memory/delete":
                self._json(200, self._app().delete_memory(body))
            else:
                self._error(404, "not found")
        except (mcp.ToolError, ValueError) as e:
            self._error(400, e)
        except Exception as e:                                  # noqa: BLE001
            self._error(500, e)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Strata's local settings page (models, network, start/stop).")
    ap.add_argument("--root", default=str(ROOT), help="the Strata folder (default: the one this file is in)")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"the page's port (default {DEFAULT_PORT})")
    ap.add_argument("--host", default="127.0.0.1",
                    help="bind address: 127.0.0.1 (this PC only) or 0.0.0.0 (this machine's LAN/Tailscale names)")
    ap.add_argument("--no-browser", action="store_true", help="do not open the page in the browser")
    a = ap.parse_args(argv)
    root = Path(a.root).expanduser().resolve()
    if not (root / "setup.py").is_file() or not (root / "serve" / "server.py").is_file():
        print(f"[strata-config] {root} is not a Strata folder", file=sys.stderr)
        return 2
    if not 1 <= a.port <= 65535:
        print("[strata-config] the port must be 1..65535", file=sys.stderr)
        return 2
    if a.host not in ("127.0.0.1", "0.0.0.0"):
        print("[strata-config] the host must be 127.0.0.1 or 0.0.0.0", file=sys.stderr)
        return 2
    url = f"http://127.0.0.1:{a.port}/"
    try:
        with urllib.request.urlopen(url + "healthz", timeout=1.5) as r:
            if r.status == 200:
                print(f"[strata-config] already running: {url}", flush=True)
                if not a.no_browser:
                    webbrowser.open(url)
                return 0
    except OSError:
        pass
    app = App(root, a.port)
    template = (TOOLS / "config_ui.html").read_text(encoding="utf-8")
    html = template.replace("__CONFIG_TOKEN__", app.token).encode("utf-8")
    try:
        server = ThreadingHTTPServer((a.host, a.port), Handler)
    except OSError as e:
        print(f"[strata-config] cannot listen on {a.host}:{a.port} ({e}); use --port another number",
              file=sys.stderr)
        return 1
    server.app = app
    server.html = html
    print(f"[strata-config] {url}", flush=True)
    if a.host != "127.0.0.1":
        for address in lan_addresses():
            print(f"[strata-config] LAN: http://{address}:{a.port}/", flush=True)
    if not a.no_browser:
        threading.Timer(0.4, webbrowser.open, [url]).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
