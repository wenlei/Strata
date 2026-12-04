_register(
    "opencode_run",
    "Hand a coding task to the opencode CLI in a workspace folder and return its final text. "
    "opencode edits files itself. Requires approval.",
    {
        "type": "object",
        "properties": {
            "prompt": {"type": "string", "description": "The task for opencode."},
            "cwd": {"type": "string", "description": "Folder opencode works in, relative to the workspace. Default '.'."},
            "agent": {"type": "string", "description": "opencode agent name (build, plan, ...)."},
            "model": {"type": "string", "description": "provider/model for opencode."},
            "session": {"type": "string", "description": "Continue this opencode session id."},
            "continue": {"type": "boolean", "description": "Continue opencode's last session."},
            "files": {"type": "array", "items": {"type": "string"}, "description": "Files to attach."},
            "title": {"type": "string"},
            "attach": {"type": "string", "description": "URL of a running opencode server to attach to."},
            "timeout_s": {"type": "number", "default": 600},
        },
        "required": ["prompt"],
    },
    "ask",
    _opencode_run,
)

