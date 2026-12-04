OPENCODE_MAX_TIMEOUT_S = 3600.0
OPENCODE_MAX_OUTPUT_CHARS = 200_000


def _opencode_executable() -> str:
    explicit = os.environ.get("OPENCODE_BIN", "").strip().strip('"')
    if explicit:
        if Path(explicit).is_file():
            return explicit
        found = shutil.which(explicit)
        if found:
            return found
        raise ToolError(f"OPENCODE_BIN does not point to a program: {explicit}")
    for name in ("opencode.cmd", "opencode.exe", "opencode"):
        found = shutil.which(name)
        if found:
            return found
    raise ToolError(
        "opencode is not installed or not on PATH; set OPENCODE_BIN to its full path"
    )


def _opencode_clip(text: str, limit: int = OPENCODE_MAX_OUTPUT_CHARS) -> str:
    if len(text) <= limit:
        return text
    return text[: limit - 1] + "\u2026"


def _opencode_events(raw: str) -> tuple[str, list[dict[str, Any]], list[str], str]:
    """`opencode run --format json` -> (final text, events, errors, session id)."""
    events: list[dict[str, Any]] = []
    errors: list[str] = []
    texts: list[str] = []
    session = ""
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
        events.append(event)
        if not session and isinstance(event.get("sessionID"), str):
            session = event["sessionID"]
        kind = event.get("type")
        part = event.get("part") if isinstance(event.get("part"), dict) else {}
        if kind == "text" and part.get("type") == "text":
            value = part.get("text")
            if isinstance(value, str):
                texts.append(value)
        elif kind == "error":
            error = event.get("error")
            if isinstance(error, dict):
                data = error.get("data") if isinstance(error.get("data"), dict) else {}
                errors.append(str(data.get("message") or error.get("name") or "error"))
            else:
                errors.append(str(error or "error"))
    return "".join(texts), events, errors, session


async def _opencode_run(context: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    prompt = _string(args, "prompt")
    workdir = _optional_string(args, "cwd") or "."
    agent_name = _optional_string(args, "agent")
    model = _optional_string(args, "model")
    session_id = _optional_string(args, "session")
    continue_last = _bool(args, "continue", False)
    title = _optional_string(args, "title")
    attach = _optional_string(args, "attach")
    files = args.get("files") or []
    if not isinstance(files, list) or any(not isinstance(item, str) for item in files):
        raise ToolError("files must be a list of paths")
    timeout_value = args.get("timeout_s")
    timeout = min(
        float(timeout_value) if timeout_value is not None else 600.0,
        OPENCODE_MAX_TIMEOUT_S,
    )

    target = context.workspace.resolve(workdir, must_exist=True, write=True, shell=True)
    if not target.is_dir():
        raise ToolError(f"cwd is not a directory: {workdir}")

    command = [_opencode_executable(), "run", "--format", "json", "--dir", str(target)]
    if agent_name:
        command += ["--agent", agent_name]
    if model:
        command += ["--model", model]
    if session_id:
        command += ["--session", session_id]
    elif continue_last:
        command += ["--continue"]
    if title:
        command += ["--title", title]
    if attach:
        command += ["--attach", attach]
    for item in files:
        resolved = context.workspace.resolve(item, must_exist=True)
        command += ["--file", str(resolved)]
    command.append(prompt)

    process = await asyncio.create_subprocess_exec(
        *command,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=context.workspace.shell_env(),
    )
    try:
        stdout, stderr = await asyncio.wait_for(process.communicate(), timeout)
    except asyncio.TimeoutError:
        process.kill()
        await process.wait()
        raise ToolError(f"opencode did not finish within {timeout:g} s")

    out = stdout.decode("utf-8", "replace")
    err = stderr.decode("utf-8", "replace")
    text, events, errors, session = _opencode_events(out)
    result: dict[str, Any] = {
        "cwd": context.workspace.relative(target),
        "exit_code": process.returncode,
        "text": _opencode_clip(text),
        "events": len(events),
        "ok": process.returncode == 0 and not errors,
    }
    if session_id:
        result["session"] = session_id
    elif session:
        result["session"] = session
    if errors:
        result["errors"] = errors[:10]
    if process.returncode != 0:
        result["stderr"] = _opencode_clip(err, 20_000)
    elif not events:
        result["stdout"] = _opencode_clip(out, 20_000)
    return result


