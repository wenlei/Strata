#!/usr/bin/env python3
"""Todo service: a web page, a REST API, and an MCP server in one file.

    python todo_server.py            # web page + MCP over HTTP
    python todo_server.py --stdio    # MCP over stdio (for Claude Desktop, Cursor, ...)

Only the Python standard library is used. Tasks live in a local SQLite file.
"""

from __future__ import annotations

import argparse
import json
import re
import secrets
import sqlite3
import sys
import threading
import traceback
import uuid
import webbrowser
from contextlib import contextmanager
from datetime import date, datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Iterator
from urllib.parse import parse_qs, unquote, urlsplit

APP_VERSION = "1.0.0"
SERVICE_NAME = "todo-service"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8787
DEFAULT_DB = Path(__file__).resolve().parent / "data" / "todo.db"
WEB_DIR = Path(__file__).resolve().parent / "web"

MAX_BODY = 1024 * 1024
MAX_TASK_TITLE = 500
MAX_TASK_NOTES = 10_000
MAX_QUERY = 200
PRIORITIES = {1: "high", 2: "normal", 3: "low"}

LATEST_PROTOCOL_VERSION = "2025-11-25"
SUPPORTED_PROTOCOL_VERSIONS = (
    "2025-11-25",
    "2025-06-18",
    "2025-03-26",
    "2024-11-05",
)

TASK_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "id": {"type": "string", "description": "Task id, for example t_1a2b3c4d5e."},
        "title": {"type": "string"},
        "notes": {"type": "string"},
        "status": {"type": "string", "enum": ["open", "done"]},
        "priority": {"type": "integer", "minimum": 1, "maximum": 3},
        "due": {"type": ["string", "null"], "format": "date"},
        "created_at": {"type": "string", "format": "date-time"},
        "updated_at": {"type": "string", "format": "date-time"},
        "completed_at": {"type": ["string", "null"], "format": "date-time"},
    },
    "required": [
        "id",
        "title",
        "notes",
        "status",
        "priority",
        "due",
        "created_at",
        "updated_at",
        "completed_at",
    ],
    "additionalProperties": False,
}

STATS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "total": {"type": "integer", "minimum": 0},
        "open": {"type": "integer", "minimum": 0},
        "done": {"type": "integer", "minimum": 0},
        "overdue": {"type": "integer", "minimum": 0},
    },
    "required": ["total", "open", "done", "overdue"],
    "additionalProperties": False,
}


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def json_text(payload: Any, *, pretty: bool = False) -> str:
    if pretty:
        return json.dumps(payload, ensure_ascii=False, indent=2)
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def clean_title(value: Any) -> str:
    if not isinstance(value, str):
        raise ValueError("title must be a string")
    value = value.strip()
    if not value:
        raise ValueError("title cannot be empty")
    if len(value) > MAX_TASK_TITLE:
        raise ValueError(f"title is too long (max {MAX_TASK_TITLE} characters)")
    return value


def clean_notes(value: Any) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError("notes must be a string")
    value = value.replace("\x00", "").strip()
    if len(value) > MAX_TASK_NOTES:
        raise ValueError(f"notes are too long (max {MAX_TASK_NOTES} characters)")
    return value


def clean_due(value: Any) -> str | None:
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise ValueError("due must be a YYYY-MM-DD string")
    value = value.strip()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ValueError("due must use the YYYY-MM-DD format")
    try:
        date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError("due is not a real date") from exc
    return value


def clean_priority(value: Any, *, default: int = 2) -> int:
    if value is None:
        return default
    if isinstance(value, bool):
        raise ValueError("priority must be 1 (high), 2 (normal) or 3 (low)")
    if isinstance(value, str) and value.strip().isdigit():
        value = int(value.strip())
    if not isinstance(value, int) or value not in PRIORITIES:
        raise ValueError("priority must be 1 (high), 2 (normal) or 3 (low)")
    return value


def clean_status(value: Any) -> str:
    if value not in ("open", "done"):
        raise ValueError('status must be "open" or "done"')
    return value


def escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def row_to_task(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "title": row["title"],
        "notes": row["notes"],
        "status": row["status"],
        "priority": int(row["priority"]),
        "due": row["due"] or None,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "completed_at": row["completed_at"] or None,
    }


# ---------------------------------------------------------------------------
# SQLite store
# ---------------------------------------------------------------------------

SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    id           TEXT PRIMARY KEY,
    title        TEXT NOT NULL,
    notes        TEXT NOT NULL DEFAULT '',
    status       TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'done')),
    priority     INTEGER NOT NULL DEFAULT 2 CHECK (priority IN (1, 2, 3)),
    due          TEXT,
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL,
    completed_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status);
CREATE INDEX IF NOT EXISTS idx_tasks_due ON tasks(due);
"""


class TodoStore:
    """All task reads and writes. A fresh SQLite connection per call, so the
    HTTP server and a stdio MCP process can share the same database safely."""

    def __init__(self, path: str | Path):
        self.path = str(path)

    @contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path, timeout=15)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA busy_timeout = 15000")
            conn.execute("PRAGMA synchronous = NORMAL")
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    def init(self) -> None:
        if self.path == ":memory:":
            raise ValueError("an in-memory database cannot be shared between requests")
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        with self._db() as conn:
            conn.executescript(SCHEMA)
            conn.execute("PRAGMA journal_mode = WAL")

    def get_task(self, task_id: str) -> dict[str, Any] | None:
        with self._db() as conn:
            row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        return row_to_task(row) if row else None

    def create_task(
        self,
        title: Any,
        notes: Any = "",
        due: Any = None,
        priority: Any = 2,
    ) -> dict[str, Any]:
        title = clean_title(title)
        notes = clean_notes(notes)
        due = clean_due(due)
        priority = clean_priority(priority)
        now = utc_now()
        task_id = "t_" + uuid.uuid4().hex[:10]
        with self._db() as conn:
            conn.execute(
                """
                INSERT INTO tasks
                    (id, title, notes, status, priority, due, created_at, updated_at, completed_at)
                VALUES (?, ?, ?, 'open', ?, ?, ?, ?, NULL)
                """,
                (task_id, title, notes, priority, due, now, now),
            )
        task = self.get_task(task_id)
        if task is None:
            raise RuntimeError("the task was written but could not be read back")
        return task

    def update_task(self, task_id: str, fields: dict[str, Any]) -> dict[str, Any] | None:
        current = self.get_task(task_id)
        if current is None:
            return None

        allowed = {"title", "notes", "due", "priority", "status"}
        unknown = sorted(set(fields) - allowed)
        if unknown:
            raise ValueError(f"unknown field(s): {', '.join(unknown)}")

        updates: dict[str, Any] = {}
        if "title" in fields:
            updates["title"] = clean_title(fields["title"])
        if "notes" in fields:
            updates["notes"] = clean_notes(fields["notes"])
        if "due" in fields:
            updates["due"] = clean_due(fields["due"])
        if "priority" in fields:
            updates["priority"] = clean_priority(fields["priority"])
        if "status" in fields:
            status = clean_status(fields["status"])
            updates["status"] = status
            if status == "done" and current["status"] != "done":
                updates["completed_at"] = utc_now()
            elif status == "open" and current["status"] == "done":
                updates["completed_at"] = None

        if not updates:
            return current

        updates["updated_at"] = utc_now()
        assignments = ", ".join(f"{key} = ?" for key in updates)
        values = list(updates.values()) + [task_id]
        with self._db() as conn:
            conn.execute(f"UPDATE tasks SET {assignments} WHERE id = ?", values)
        return self.get_task(task_id)

    def set_status(self, task_id: str, done: bool) -> dict[str, Any] | None:
        return self.update_task(task_id, {"status": "done" if done else "open"})

    def delete_task(self, task_id: str) -> dict[str, Any] | None:
        task = self.get_task(task_id)
        if task is None:
            return None
        with self._db() as conn:
            conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
        return task

    def clear_completed(self) -> int:
        with self._db() as conn:
            cursor = conn.execute("DELETE FROM tasks WHERE status = 'done'")
            deleted = int(cursor.rowcount)
        return deleted

    def list_tasks(
        self,
        status: str = "all",
        query: str = "",
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        if status not in ("all", "open", "done"):
            raise ValueError('status must be "all", "open" or "done"')
        if not isinstance(query, str):
            raise ValueError("query must be a string")
        query = query.strip()
        if len(query) > MAX_QUERY:
            raise ValueError(f"query is too long (max {MAX_QUERY} characters)")

        clauses: list[str] = []
        params: list[Any] = []
        if status != "all":
            clauses.append("status = ?")
            params.append(status)
        if query:
            like = f"%{escape_like(query)}%"
            clauses.append("(title LIKE ? ESCAPE '\\' OR notes LIKE ? ESCAPE '\\')")
            params.extend([like, like])

        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        sql = f"""
            SELECT * FROM tasks
            {where}
            ORDER BY
                CASE status WHEN 'open' THEN 0 ELSE 1 END,
                CASE WHEN status = 'open' AND due IS NOT NULL AND due <> '' THEN 0
                     WHEN status = 'open' THEN 1 ELSE 0 END,
                CASE WHEN status = 'open' THEN due END ASC,
                CASE WHEN status = 'open' THEN priority ELSE 4 END ASC,
                CASE WHEN status = 'done' THEN completed_at END DESC,
                created_at DESC
        """
        if limit is not None:
            if not isinstance(limit, int) or limit < 1:
                raise ValueError("limit must be a positive integer")
            sql += " LIMIT ?"
            params.append(limit)

        with self._db() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [row_to_task(row) for row in rows]

    def stats(self) -> dict[str, int]:
        today = date.today().isoformat()
        with self._db() as conn:
            row = conn.execute(
                """
                SELECT
                    COUNT(*) AS total,
                    COALESCE(SUM(CASE WHEN status = 'open' THEN 1 ELSE 0 END), 0) AS open_count,
                    COALESCE(SUM(CASE WHEN status = 'done' THEN 1 ELSE 0 END), 0) AS done_count,
                    COALESCE(SUM(CASE
                        WHEN status = 'open'
                         AND due IS NOT NULL
                         AND due <> ''
                         AND due < ?
                        THEN 1 ELSE 0 END), 0) AS overdue_count
                FROM tasks
                """,
                (today,),
            ).fetchone()
        return {
            "total": int(row["total"]),
            "open": int(row["open_count"]),
            "done": int(row["done_count"]),
            "overdue": int(row["overdue_count"]),
        }


# ---------------------------------------------------------------------------
# MCP
# ---------------------------------------------------------------------------


class RpcError(Exception):
    def __init__(self, code: int, message: str, data: Any = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data


PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603
RESOURCE_NOT_FOUND = -32002


def _schema_object(properties: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    schema: dict[str, Any] = {
        "type": "object",
        "properties": properties,
        "additionalProperties": False,
    }
    if required:
        schema["required"] = required
    return schema


def task_output_schema() -> dict[str, Any]:
    return _schema_object({"task": TASK_SCHEMA}, ["task"])


def tool_specs() -> list[dict[str, Any]]:
    return [
        {
            "name": "list_tasks",
            "title": "List tasks",
            "description": (
                "List todo tasks, by default only the open ones. Use this before adding "
                "a task so you do not create duplicates. Tasks are ordered with due dates "
                "first, then priority (1 is high)."
            ),
            "inputSchema": _schema_object(
                {
                    "status": {
                        "type": "string",
                        "enum": ["open", "done", "all"],
                        "default": "open",
                        "description": "Which tasks to return. Defaults to open.",
                    },
                    "query": {
                        "type": "string",
                        "maxLength": MAX_QUERY,
                        "description": "Optional text to search in titles and notes.",
                    },
                    "limit": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 500,
                        "default": 100,
                        "description": "Maximum number of tasks to return.",
                    },
                }
            ),
            "outputSchema": _schema_object(
                {
                    "tasks": {"type": "array", "items": TASK_SCHEMA},
                    "stats": STATS_SCHEMA,
                },
                ["tasks", "stats"],
            ),
            "annotations": {
                "title": "List tasks",
                "readOnlyHint": True,
                "destructiveHint": False,
                "idempotentHint": True,
                "openWorldHint": False,
            },
        },
        {
            "name": "get_task",
            "title": "Get a task",
            "description": "Read one task by its id (ids look like t_1a2b3c4d5e).",
            "inputSchema": _schema_object(
                {"task_id": {"type": "string", "description": "The task id."}},
                ["task_id"],
            ),
            "outputSchema": task_output_schema(),
            "annotations": {
                "title": "Get a task",
                "readOnlyHint": True,
                "destructiveHint": False,
                "idempotentHint": True,
                "openWorldHint": False,
            },
        },
        {
            "name": "add_task",
            "title": "Add a task",
            "description": (
                "Create a todo task and return it. Title is required. Priority 1 is high, "
                "2 normal, 3 low. Due dates are YYYY-MM-DD."
            ),
            "inputSchema": _schema_object(
                {
                    "title": {
                        "type": "string",
                        "minLength": 1,
                        "maxLength": MAX_TASK_TITLE,
                        "description": "What needs doing.",
                    },
                    "notes": {
                        "type": "string",
                        "maxLength": MAX_TASK_NOTES,
                        "description": "Optional details.",
                    },
                    "due": {
                        "type": ["string", "null"],
                        "format": "date",
                        "description": "Optional due date, YYYY-MM-DD.",
                    },
                    "priority": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 3,
                        "default": 2,
                        "description": "1 high, 2 normal, 3 low.",
                    },
                },
                ["title"],
            ),
            "outputSchema": task_output_schema(),
            "annotations": {
                "title": "Add a task",
                "readOnlyHint": False,
                "destructiveHint": False,
                "idempotentHint": False,
                "openWorldHint": False,
            },
        },
        {
            "name": "update_task",
            "title": "Update a task",
            "description": (
                "Change a task's title, notes, due date, priority or status. Send only the "
                "fields you want to change. Use due: null to remove a due date."
            ),
            "inputSchema": _schema_object(
                {
                    "task_id": {"type": "string", "description": "The task id."},
                    "title": {"type": "string", "minLength": 1, "maxLength": MAX_TASK_TITLE},
                    "notes": {"type": "string", "maxLength": MAX_TASK_NOTES},
                    "due": {
                        "type": ["string", "null"],
                        "format": "date",
                        "description": "YYYY-MM-DD, or null to clear it.",
                    },
                    "priority": {"type": "integer", "minimum": 1, "maximum": 3},
                    "status": {"type": "string", "enum": ["open", "done"]},
                },
                ["task_id"],
            ),
            "outputSchema": task_output_schema(),
            "annotations": {
                "title": "Update a task",
                "readOnlyHint": False,
                "destructiveHint": False,
                "idempotentHint": True,
                "openWorldHint": False,
            },
        },
        {
            "name": "complete_task",
            "title": "Complete or reopen a task",
            "description": "Mark a task done, or reopen it with done: false.",
            "inputSchema": _schema_object(
                {
                    "task_id": {"type": "string", "description": "The task id."},
                    "done": {
                        "type": "boolean",
                        "default": True,
                        "description": "true completes the task, false reopens it.",
                    },
                },
                ["task_id"],
            ),
            "outputSchema": task_output_schema(),
            "annotations": {
                "title": "Complete or reopen a task",
                "readOnlyHint": False,
                "destructiveHint": False,
                "idempotentHint": True,
                "openWorldHint": False,
            },
        },
        {
            "name": "delete_task",
            "title": "Delete a task",
            "description": "Delete one task permanently. This cannot be undone.",
            "inputSchema": _schema_object(
                {"task_id": {"type": "string", "description": "The task id."}},
                ["task_id"],
            ),
            "outputSchema": _schema_object(
                {"deleted": {"type": "boolean"}, "task": TASK_SCHEMA},
                ["deleted", "task"],
            ),
            "annotations": {
                "title": "Delete a task",
                "readOnlyHint": False,
                "destructiveHint": True,
                "idempotentHint": False,
                "openWorldHint": False,
            },
        },
        {
            "name": "clear_completed",
            "title": "Clear completed tasks",
            "description": "Delete every completed task. Open tasks are untouched.",
            "inputSchema": _schema_object({}),
            "outputSchema": _schema_object(
                {"deleted": {"type": "integer", "minimum": 0}},
                ["deleted"],
            ),
            "annotations": {
                "title": "Clear completed tasks",
                "readOnlyHint": False,
                "destructiveHint": True,
                "idempotentHint": True,
                "openWorldHint": False,
            },
        },
    ]


def _tool_result(text: str, structured: dict[str, Any] | None = None) -> dict[str, Any]:
    result: dict[str, Any] = {"content": [{"type": "text", "text": text}]}
    if structured is not None:
        result["structuredContent"] = structured
    return result


def _tool_error(message: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": message}], "isError": True}


def _reject_unknown_args(args: dict[str, Any], allowed: set[str]) -> None:
    extra = sorted(set(args) - allowed)
    if extra:
        raise RpcError(INVALID_PARAMS, f"unknown argument(s): {', '.join(extra)}")


def _arg_str(
    args: dict[str, Any],
    key: str,
    *,
    required: bool = True,
    default: Any = None,
) -> Any:
    if key not in args or args[key] is None:
        if required:
            raise RpcError(INVALID_PARAMS, f"missing required argument: {key}")
        return default
    value = args[key]
    if not isinstance(value, str):
        raise RpcError(INVALID_PARAMS, f"{key} must be a string")
    return value


def _arg_int(
    args: dict[str, Any],
    key: str,
    *,
    default: int,
    minimum: int,
    maximum: int,
) -> int:
    if key not in args or args[key] is None:
        return default
    value = args[key]
    if isinstance(value, bool) or not isinstance(value, int):
        raise RpcError(INVALID_PARAMS, f"{key} must be an integer")
    if not minimum <= value <= maximum:
        raise RpcError(INVALID_PARAMS, f"{key} must be between {minimum} and {maximum}")
    return value


def _arg_bool(args: dict[str, Any], key: str, *, default: bool) -> bool:
    if key not in args or args[key] is None:
        return default
    value = args[key]
    if not isinstance(value, bool):
        raise RpcError(INVALID_PARAMS, f"{key} must be a boolean")
    return value


def _format_task_line(task: dict[str, Any]) -> str:
    parts = [f"[{task['id']}] {task['title']}"]
    if task["status"] == "done":
        parts.append("done")
    parts.append(PRIORITIES[task["priority"]])
    if task["due"]:
        due = task["due"]
        if task["status"] == "open":
            today = date.today().isoformat()
            if due < today:
                due += " (overdue)"
            elif due == today:
                due += " (today)"
        parts.append("due " + due)
    return "- " + " · ".join(parts)


def _format_task_detail(task: dict[str, Any]) -> str:
    lines = [
        f"Task {task['id']}",
        f"title: {task['title']}",
        f"status: {task['status']}",
        f"priority: {task['priority']} ({PRIORITIES[task['priority']]})",
        f"due: {task['due'] or '-'}",
        f"notes: {task['notes'] or '-'}",
        f"created: {task['created_at']}",
        f"updated: {task['updated_at']}",
        f"completed: {task['completed_at'] or '-'}",
    ]
    return "\n".join(lines)


def call_tool(name: Any, args: Any, store: TodoStore) -> dict[str, Any]:
    if not isinstance(name, str):
        raise RpcError(INVALID_PARAMS, "tool name must be a string")
    if args is None:
        args = {}
    if not isinstance(args, dict):
        raise RpcError(INVALID_PARAMS, "tool arguments must be an object")

    if name == "list_tasks":
        _reject_unknown_args(args, {"status", "query", "limit"})
        status = args.get("status", "open")
        if status not in ("all", "open", "done"):
            raise RpcError(INVALID_PARAMS, 'status must be "open", "done" or "all"')
        query = _arg_str(args, "query", required=False, default="")
        limit = _arg_int(args, "limit", default=100, minimum=1, maximum=500)
        tasks = store.list_tasks(status=status, query=query, limit=limit)
        stats = store.stats()
        if tasks:
            header = f"{len(tasks)} task(s) returned (status: {status})."
            text = header + "\n" + "\n".join(_format_task_line(task) for task in tasks)
        else:
            text = f"No tasks found (status: {status})."
        text += (
            f"\n\nSummary: {stats['open']} open, {stats['done']} done, "
            f"{stats['overdue']} overdue."
        )
        return _tool_result(text, {"tasks": tasks, "stats": stats})

    if name == "get_task":
        _reject_unknown_args(args, {"task_id"})
        task_id = _arg_str(args, "task_id")
        task = store.get_task(task_id)
        if task is None:
            return _tool_error(f"No task with id {task_id!r}.")
        return _tool_result(_format_task_detail(task), {"task": task})

    if name == "add_task":
        _reject_unknown_args(args, {"title", "notes", "due", "priority"})
        title = _arg_str(args, "title")
        notes = _arg_str(args, "notes", required=False, default="")
        due = args.get("due")
        if due is not None and not isinstance(due, str):
            raise RpcError(INVALID_PARAMS, "due must be a YYYY-MM-DD string or null")
        priority = _arg_int(args, "priority", default=2, minimum=1, maximum=3)
        task = store.create_task(title=title, notes=notes, due=due, priority=priority)
        return _tool_result(
            "Added task.\n" + _format_task_line(task),
            {"task": task},
        )

    if name == "update_task":
        _reject_unknown_args(
            args, {"task_id", "title", "notes", "due", "priority", "status"}
        )
        task_id = _arg_str(args, "task_id")
        fields: dict[str, Any] = {}
        for key in ("title", "notes", "due", "priority", "status"):
            if key not in args:
                continue
            value = args[key]
            if key == "due":
                if value is not None and not isinstance(value, str):
                    raise RpcError(INVALID_PARAMS, "due must be a YYYY-MM-DD string or null")
            elif key == "priority":
                if isinstance(value, bool) or not isinstance(value, int):
                    raise RpcError(INVALID_PARAMS, "priority must be an integer")
            elif not isinstance(value, str):
                raise RpcError(INVALID_PARAMS, f"{key} must be a string")
            fields[key] = value
        if not fields:
            raise RpcError(
                INVALID_PARAMS,
                "provide at least one of title, notes, due, priority or status",
            )
        task = store.update_task(task_id, fields)
        if task is None:
            return _tool_error(f"No task with id {task_id!r}.")
        return _tool_result("Updated task.\n" + _format_task_detail(task), {"task": task})

    if name == "complete_task":
        _reject_unknown_args(args, {"task_id", "done"})
        task_id = _arg_str(args, "task_id")
        done = _arg_bool(args, "done", default=True)
        task = store.set_status(task_id, done)
        if task is None:
            return _tool_error(f"No task with id {task_id!r}.")
        state = "done" if done else "open"
        return _tool_result(
            f"Task {task_id} is now {state}: {task['title']}", {"task": task}
        )

    if name == "delete_task":
        _reject_unknown_args(args, {"task_id"})
        task_id = _arg_str(args, "task_id")
        task = store.delete_task(task_id)
        if task is None:
            return _tool_error(f"No task with id {task_id!r}.")
        return _tool_result(f"Deleted task {task_id}: {task['title']}", {"deleted": True, "task": task})

    if name == "clear_completed":
        _reject_unknown_args(args, set())
        deleted = store.clear_completed()
        return _tool_result(f"Deleted {deleted} completed task(s).", {"deleted": deleted})

    raise RpcError(INVALID_PARAMS, f"unknown tool: {name}")


def _error_response(request_id: Any, code: int, message: str, data: Any = None) -> dict[str, Any]:
    error: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        error["data"] = data
    return {"jsonrpc": "2.0", "id": request_id, "error": error}


def _initialize_result(params: Any) -> dict[str, Any]:
    requested = params.get("protocolVersion") if isinstance(params, dict) else None
    version = requested if requested in SUPPORTED_PROTOCOL_VERSIONS else LATEST_PROTOCOL_VERSION
    return {
        "protocolVersion": version,
        "capabilities": {
            "tools": {"listChanged": False},
            "resources": {"subscribe": False, "listChanged": False},
        },
        "serverInfo": {
            "name": SERVICE_NAME,
            "title": "Todo Service",
            "version": APP_VERSION,
        },
        "instructions": (
            "This server manages one local todo list. Use list_tasks before adding a task "
            "so you do not create duplicates. Task ids look like t_1a2b3c4d5e. Priority 1 "
            "is high, 2 normal, 3 low. Due dates are YYYY-MM-DD. complete_task marks work "
            "done; pass done: false to reopen it. The same data is visible in the web page."
        ),
    }


def _resource_list() -> dict[str, Any]:
    return {
        "resources": [
            {
                "uri": "todo://tasks/open",
                "name": "open-tasks",
                "title": "Open tasks",
                "description": "Every task that is still open, as JSON.",
                "mimeType": "application/json",
            },
            {
                "uri": "todo://tasks/done",
                "name": "completed-tasks",
                "title": "Completed tasks",
                "description": "Every completed task, as JSON.",
                "mimeType": "application/json",
            },
            {
                "uri": "todo://tasks/all",
                "name": "all-tasks",
                "title": "All tasks",
                "description": "All tasks and counts, as JSON.",
                "mimeType": "application/json",
            },
            {
                "uri": "todo://stats",
                "name": "stats",
                "title": "Task statistics",
                "description": "Open, done, overdue and total counts.",
                "mimeType": "application/json",
            },
        ]
    }


def _read_resource(uri: Any, store: TodoStore) -> dict[str, Any]:
    if not isinstance(uri, str):
        raise RpcError(INVALID_PARAMS, "uri must be a string")

    if uri == "todo://stats":
        payload: Any = store.stats()
    elif uri in ("todo://tasks/open", "todo://tasks/done", "todo://tasks/all"):
        status = uri.rsplit("/", 1)[-1]
        tasks = store.list_tasks(status=status)
        payload = {"tasks": tasks, "stats": store.stats()}
    elif uri.startswith("todo://task/"):
        task_id = unquote(uri[len("todo://task/") :])
        task = store.get_task(task_id)
        if task is None:
            raise RpcError(RESOURCE_NOT_FOUND, "resource not found", {"uri": uri})
        payload = {"task": task}
    else:
        raise RpcError(RESOURCE_NOT_FOUND, "resource not found", {"uri": uri})

    return {
        "contents": [
            {
                "uri": uri,
                "mimeType": "application/json",
                "text": json_text(payload, pretty=True),
            }
        ]
    }


def dispatch_rpc(method: str, params: Any, store: TodoStore) -> dict[str, Any]:
    if params is None:
        params = {}
    if not isinstance(params, dict):
        raise RpcError(INVALID_PARAMS, "params must be an object")

    if method == "initialize":
        return _initialize_result(params)
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": tool_specs()}
    if method == "tools/call":
        name = params.get("name")
        args = params.get("arguments", {})
        return call_tool(name, args, store)
    if method == "resources/list":
        return _resource_list()
    if method == "resources/templates/list":
        return {
            "resourceTemplates": [
                {
                    "uriTemplate": "todo://task/{task_id}",
                    "name": "task",
                    "title": "One task",
                    "description": "Read a single task by id, as JSON.",
                    "mimeType": "application/json",
                }
            ]
        }
    if method == "resources/read":
        return _read_resource(params.get("uri"), store)
    if method == "logging/setLevel":
        return {}
    raise RpcError(METHOD_NOT_FOUND, f"method not found: {method}")


def handle_message(message: Any, store: TodoStore) -> dict[str, Any] | None:
    """Handle one JSON-RPC message. Returns None for notifications."""
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        return _error_response(None, INVALID_REQUEST, "invalid JSON-RPC 2.0 request")

    if "method" not in message:
        # A response from the client; nothing for us to answer.
        return None

    method = message.get("method")
    if not isinstance(method, str):
        if "id" in message:
            return _error_response(None, INVALID_REQUEST, "method must be a string")
        return None

    if "id" not in message:
        # Notifications (including notifications/initialized) never get a reply.
        return None

    request_id = message.get("id")
    if isinstance(request_id, bool) or not isinstance(request_id, (str, int, float, type(None))):
        return _error_response(None, INVALID_REQUEST, "id must be a string, number or null")

    try:
        result = dispatch_rpc(method, message.get("params"), store)
        return {"jsonrpc": "2.0", "id": request_id, "result": result}
    except RpcError as exc:
        return _error_response(request_id, exc.code, exc.message, exc.data)
    except ValueError as exc:
        return _error_response(request_id, INVALID_PARAMS, str(exc))
    except Exception:
        traceback.print_exc(file=sys.stderr)
        return _error_response(request_id, INTERNAL_ERROR, "internal server error")


def handle_payload(payload: Any, store: TodoStore) -> tuple[Any, bool]:
    """Handle a single message or a batch. Returns (response_or_None, did_initialize)."""
    if isinstance(payload, list):
        if not payload:
            return _error_response(None, INVALID_REQUEST, "empty batch"), False
        responses = []
        initialized = False
        for item in payload:
            response = handle_message(item, store)
            if response is not None:
                responses.append(response)
            if (
                isinstance(item, dict)
                and item.get("method") == "initialize"
                and "id" in item
            ):
                initialized = True
        return (responses if responses else None), initialized

    response = handle_message(payload, store)
    initialized = (
        isinstance(payload, dict)
        and payload.get("method") == "initialize"
        and "id" in payload
        and response is not None
        and "result" in response
    )
    return response, initialized


# ---------------------------------------------------------------------------
# HTTP server
# ---------------------------------------------------------------------------


class ApiError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


STATIC_FILES: dict[str, tuple[str, str]] = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/favicon.svg": ("favicon.svg", "image/svg+xml"),
}

CSP = (
    "default-src 'self'; img-src 'self' data:; "
    "style-src 'self' 'unsafe-inline'; script-src 'self'; "
    "base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
)

TASK_PATH_RE = re.compile(r"^/api/tasks/([^/]+)$")
TASK_TOGGLE_RE = re.compile(r"^/api/tasks/([^/]+)/toggle$")


class TodoHandler(BaseHTTPRequestHandler):
    server_version = f"TodoService/{APP_VERSION}"
    protocol_version = "HTTP/1.1"

    # -- plumbing ----------------------------------------------------------

    @property
    def store(self) -> TodoStore:
        return self.server.store  # type: ignore[attr-defined]

    @property
    def quiet(self) -> bool:
        return self.server.quiet  # type: ignore[attr-defined]

    def log_message(self, fmt: str, *args: Any) -> None:
        if not self.quiet:
            sys.stderr.write(f"{self.address_string()} - {fmt % args}\n")

    def _send(
        self,
        status: int,
        body: bytes = b"",
        content_type: str = "application/json; charset=utf-8",
        *,
        extra_headers: dict[str, str] | None = None,
        close: bool = False,
    ) -> None:
        self.send_response(status)
        if body:
            self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        if extra_headers:
            for key, value in extra_headers.items():
                self.send_header(key, value)
        if close:
            self.send_header("Connection", "close")
            self.close_connection = True
        self.end_headers()
        if body:
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                self.close_connection = True

    def _json(
        self,
        status: int,
        payload: Any,
        *,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        self._send(
            status,
            json_text(payload).encode("utf-8"),
            "application/json; charset=utf-8",
            extra_headers=extra_headers,
        )

    def _error(self, status: int, message: str) -> None:
        # Error paths can leave an unread request body behind. Drain it before
        # closing, otherwise Windows clients can see a connection reset instead
        # of the error response.
        self._drain_request_body()
        self._send(
            status,
            json_text({"error": {"status": status, "message": message}}).encode("utf-8"),
            "application/json; charset=utf-8",
            close=True,
        )

    def _drain_request_body(self) -> None:
        remaining = min(getattr(self, "_body_remaining", 0), MAX_BODY)
        if remaining <= 0:
            return
        try:
            self.connection.settimeout(1.0)
        except OSError:
            pass
        try:
            while remaining > 0:
                chunk = self.rfile.read(min(remaining, 64 * 1024))
                if not chunk:
                    break
                remaining -= len(chunk)
        except (OSError, ValueError):
            self.close_connection = True
        finally:
            self._body_remaining = 0

    def _host_allowed(self) -> bool:
        if self.server.allow_request_host_origin:  # type: ignore[attr-defined]
            return True
        host_header = self.headers.get("Host")
        if not host_header:
            # HTTP/1.0 clients are allowed; browsers always send Host.
            return True
        host = host_header.strip().lower()
        if host.startswith("["):
            end = host.find("]")
            host = host[1:end] if end != -1 else host
        elif host.count(":") == 1:
            host = host.split(":", 1)[0]
        return host in self.server.allowed_origin_hosts  # type: ignore[attr-defined]

    def _origin_allowed(self) -> bool:
        origin = self.headers.get("Origin")
        if not origin:
            return True
        try:
            parts = urlsplit(origin)
        except ValueError:
            return False
        if parts.scheme not in ("http", "https"):
            return False
        host = (parts.hostname or "").lower()
        if host in self.server.allowed_origin_hosts:  # type: ignore[attr-defined]
            return True
        if self.server.allow_request_host_origin:  # type: ignore[attr-defined]
            request_host = (self.headers.get("Host") or "").split(":")[0].strip("[]").lower()
            return bool(host and host == request_host)
        return False

    def _require_json_origin(self) -> None:
        if not self._origin_allowed():
            raise ApiError(HTTPStatus.FORBIDDEN, "origin is not allowed")

    def _read_raw(self, *, limit: int = MAX_BODY, required: bool = True) -> bytes:
        length_header = self.headers.get("Content-Length")
        if length_header is None:
            if required:
                raise ApiError(HTTPStatus.LENGTH_REQUIRED, "Content-Length is required")
            return b""
        try:
            length = int(length_header)
        except ValueError as exc:
            raise ApiError(HTTPStatus.BAD_REQUEST, "invalid Content-Length") from exc
        if length < 0:
            raise ApiError(HTTPStatus.BAD_REQUEST, "invalid Content-Length")
        if length > limit:
            raise ApiError(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "request body is too large")
        if length == 0:
            if required:
                raise ApiError(HTTPStatus.BAD_REQUEST, "request body is required")
            return b""
        body = self.rfile.read(length)
        self._body_remaining = max(0, getattr(self, "_body_remaining", length) - len(body))
        return body

    def _read_json(self, *, optional: bool = False) -> dict[str, Any]:
        length_header = self.headers.get("Content-Length")
        if optional and (length_header is None or length_header == "0"):
            return {}
        content_type = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if content_type != "application/json":
            raise ApiError(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "use Content-Type: application/json")
        raw = self._read_raw(required=not optional)
        if not raw:
            return {}
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ApiError(HTTPStatus.BAD_REQUEST, f"invalid JSON: {exc}") from exc
        if not isinstance(payload, dict):
            raise ApiError(HTTPStatus.BAD_REQUEST, "JSON body must be an object")
        return payload

    @staticmethod
    def _reject_unknown(payload: dict[str, Any], allowed: set[str]) -> None:
        extra = sorted(set(payload) - allowed)
        if extra:
            raise ApiError(HTTPStatus.BAD_REQUEST, f"unknown field(s): {', '.join(extra)}")

    def _guard(self, route: Any) -> None:
        try:
            length_header = self.headers.get("Content-Length")
            self._body_remaining = max(0, int(length_header)) if length_header else 0
        except (TypeError, ValueError):
            self._body_remaining = 0
        try:
            if not self._host_allowed():
                raise ApiError(HTTPStatus.FORBIDDEN, "host is not allowed")
            route()
        except ApiError as exc:
            self._error(exc.status, exc.message)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True
        except Exception:
            traceback.print_exc(file=sys.stderr)
            try:
                self._error(HTTPStatus.INTERNAL_SERVER_ERROR, "internal server error")
            except (BrokenPipeError, ConnectionResetError):
                self.close_connection = True

    # -- HTTP verbs --------------------------------------------------------

    def do_GET(self) -> None:
        self._guard(self._get)

    def do_POST(self) -> None:
        self._guard(self._post)

    def do_PATCH(self) -> None:
        self._guard(self._patch)

    def do_DELETE(self) -> None:
        self._guard(self._delete)

    def do_OPTIONS(self) -> None:
        self._send(HTTPStatus.METHOD_NOT_ALLOWED, close=False)

    # -- routes ------------------------------------------------------------

    def _get(self) -> None:
        parsed = urlsplit(self.path)
        path = parsed.path

        if path == "/mcp":
            self._send(
                HTTPStatus.METHOD_NOT_ALLOWED,
                json_text({"error": {"message": "use POST for the MCP endpoint"}}).encode("utf-8"),
                extra_headers={"Allow": "POST, DELETE"},
            )
            return

        if path == "/api/health":
            self._json(
                HTTPStatus.OK,
                {
                    "ok": True,
                    "service": SERVICE_NAME,
                    "version": APP_VERSION,
                    "time": utc_now(),
                    "stats": self.store.stats(),
                },
            )
            return

        if path == "/api/stats":
            self._json(HTTPStatus.OK, {"stats": self.store.stats()})
            return

        if path == "/api/tasks":
            query = parse_qs(parsed.query, keep_blank_values=True)
            status = (query.get("status") or ["all"])[0]
            search = (query.get("q") or [""])[0]
            limit_value = (query.get("limit") or [None])[0]
            limit = None
            if limit_value:
                try:
                    limit = int(limit_value)
                except ValueError as exc:
                    raise ApiError(HTTPStatus.BAD_REQUEST, "limit must be an integer") from exc
            try:
                tasks = self.store.list_tasks(status=status, query=search, limit=limit)
            except ValueError as exc:
                raise ApiError(HTTPStatus.BAD_REQUEST, str(exc)) from exc
            self._json(HTTPStatus.OK, {"tasks": tasks, "stats": self.store.stats()})
            return

        match = TASK_PATH_RE.match(path)
        if match:
            task = self.store.get_task(unquote(match.group(1)))
            if task is None:
                raise ApiError(HTTPStatus.NOT_FOUND, "task not found")
            self._json(HTTPStatus.OK, {"task": task})
            return

        if path in STATIC_FILES:
            filename, content_type = STATIC_FILES[path]
            try:
                body = (WEB_DIR / filename).read_bytes()
            except OSError:
                raise ApiError(HTTPStatus.NOT_FOUND, "file not found")
            headers = {"Cache-Control": "no-cache"}
            if content_type.startswith("text/html"):
                headers["Content-Security-Policy"] = CSP
            self._send(HTTPStatus.OK, body, content_type, extra_headers=headers)
            return

        raise ApiError(HTTPStatus.NOT_FOUND, "not found")

    def _post(self) -> None:
        self._require_json_origin()
        path = urlsplit(self.path).path

        if path == "/mcp":
            self._post_mcp()
            return

        if path == "/api/tasks":
            payload = self._read_json()
            self._reject_unknown(payload, {"title", "notes", "due", "priority"})
            try:
                task = self.store.create_task(
                    title=payload.get("title"),
                    notes=payload.get("notes", ""),
                    due=payload.get("due"),
                    priority=payload.get("priority", 2),
                )
            except ValueError as exc:
                raise ApiError(HTTPStatus.BAD_REQUEST, str(exc)) from exc
            self._json(HTTPStatus.CREATED, {"task": task, "stats": self.store.stats()})
            return

        match = TASK_TOGGLE_RE.match(path)
        if match:
            payload = self._read_json(optional=True)
            self._reject_unknown(payload, {"done"})
            task_id = unquote(match.group(1))
            current = self.store.get_task(task_id)
            if current is None:
                raise ApiError(HTTPStatus.NOT_FOUND, "task not found")
            if "done" in payload:
                if not isinstance(payload["done"], bool):
                    raise ApiError(HTTPStatus.BAD_REQUEST, "done must be true or false")
                done = payload["done"]
            else:
                done = current["status"] != "done"
            task = self.store.set_status(task_id, done)
            self._json(HTTPStatus.OK, {"task": task, "stats": self.store.stats()})
            return

        if path == "/api/clear-completed":
            self._read_json(optional=True)
            deleted = self.store.clear_completed()
            self._json(HTTPStatus.OK, {"deleted": deleted, "stats": self.store.stats()})
            return

        raise ApiError(HTTPStatus.NOT_FOUND, "not found")

    def _patch(self) -> None:
        self._require_json_origin()
        path = urlsplit(self.path).path
        match = TASK_PATH_RE.match(path)
        if not match:
            raise ApiError(HTTPStatus.NOT_FOUND, "not found")
        payload = self._read_json()
        self._reject_unknown(payload, {"title", "notes", "due", "priority", "status"})
        if not payload:
            raise ApiError(HTTPStatus.BAD_REQUEST, "provide at least one field to update")
        task_id = unquote(match.group(1))
        try:
            task = self.store.update_task(task_id, payload)
        except ValueError as exc:
            raise ApiError(HTTPStatus.BAD_REQUEST, str(exc)) from exc
        if task is None:
            raise ApiError(HTTPStatus.NOT_FOUND, "task not found")
        self._json(HTTPStatus.OK, {"task": task, "stats": self.store.stats()})

    def _delete(self) -> None:
        self._require_json_origin()
        parsed = urlsplit(self.path)
        if parsed.path == "/mcp":
            self._send(HTTPStatus.NO_CONTENT)
            return
        match = TASK_PATH_RE.match(parsed.path)
        if not match:
            raise ApiError(HTTPStatus.NOT_FOUND, "not found")
        task = self.store.delete_task(unquote(match.group(1)))
        if task is None:
            raise ApiError(HTTPStatus.NOT_FOUND, "task not found")
        self._json(HTTPStatus.OK, {"deleted": True, "task": task, "stats": self.store.stats()})

    # -- MCP over HTTP -----------------------------------------------------

    def _post_mcp(self) -> None:
        content_type = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if content_type != "application/json":
            raise ApiError(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "use Content-Type: application/json")
        raw = self._read_raw(limit=4 * MAX_BODY)
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            self._json(HTTPStatus.BAD_REQUEST, _error_response(None, PARSE_ERROR, f"parse error: {exc}"))
            return

        response, initialized = handle_payload(payload, self.store)
        headers: dict[str, str] = {}
        if initialized:
            headers["Mcp-Session-Id"] = secrets.token_hex(16)
        if response is None:
            self._send(HTTPStatus.ACCEPTED, extra_headers=headers)
        elif isinstance(response, list):
            self._json(HTTPStatus.OK, response, extra_headers=headers)
        else:
            self._json(HTTPStatus.OK, response, extra_headers=headers)


class TodoServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        address: tuple[str, int],
        store: TodoStore,
        quiet: bool = False,
        *,
        allowed_origin_hosts: set[str] | None = None,
        allow_request_host_origin: bool = False,
    ):
        self.store = store
        self.quiet = quiet
        self.allowed_origin_hosts = {
            "127.0.0.1",
            "localhost",
            "::1",
        } | {host.lower() for host in (allowed_origin_hosts or set())}
        self.allow_request_host_origin = allow_request_host_origin
        super().__init__(address, TodoHandler)


# ---------------------------------------------------------------------------
# stdio MCP transport
# ---------------------------------------------------------------------------


def run_stdio(store: TodoStore, quiet: bool = False) -> int:
    if not quiet:
        sys.stderr.write(f"{SERVICE_NAME} MCP stdio ready (db: {store.path})\n")
        sys.stderr.flush()

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            payload = json.loads(line)
        except json.JSONDecodeError as exc:
            response: Any = _error_response(None, PARSE_ERROR, f"parse error: {exc}")
        else:
            response, _ = handle_payload(payload, store)
        if response is not None:
            try:
                sys.stdout.write(json_text(response) + "\n")
                sys.stdout.flush()
            except BrokenPipeError:
                return 0
    return 0


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="todo_server.py",
        description="A small todo service with a web page, REST API and MCP server.",
    )
    parser.add_argument(
        "--stdio",
        action="store_true",
        help="run as an MCP server over stdin/stdout instead of starting the web server",
    )
    parser.add_argument("--host", default=DEFAULT_HOST, help=f"bind address (default: {DEFAULT_HOST})")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"port (default: {DEFAULT_PORT})")
    parser.add_argument(
        "--db",
        default=str(DEFAULT_DB),
        help=f"SQLite database path (default: {DEFAULT_DB})",
    )
    parser.add_argument("--open", action="store_true", dest="open_browser", help="open the page in a browser")
    parser.add_argument("--quiet", action="store_true", help="do not log HTTP requests")
    parser.add_argument("--version", action="version", version=f"%(prog)s {APP_VERSION}")
    return parser


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except (AttributeError, ValueError):
            pass

    args = build_parser().parse_args(argv)
    db_path = Path(args.db).expanduser()

    try:
        store = TodoStore(db_path)
        store.init()
    except (OSError, ValueError, sqlite3.Error) as exc:
        print(f"error: cannot open database: {exc}", file=sys.stderr)
        return 1

    if args.stdio:
        try:
            return run_stdio(store, quiet=args.quiet)
        except KeyboardInterrupt:
            return 130

    loopback = args.host in ("127.0.0.1", "localhost", "::1")
    if not loopback:
        print(
            "WARNING: this service has no login. Anyone who can reach "
            f"{args.host}:{args.port} can read and change the tasks.",
            file=sys.stderr,
        )

    allowed_origin_hosts = {args.host.lower()} if args.host not in ("0.0.0.0", "::") else set()
    try:
        server = TodoServer(
            (args.host, args.port),
            store,
            quiet=args.quiet,
            allowed_origin_hosts=allowed_origin_hosts,
            allow_request_host_origin=args.host in ("0.0.0.0", "::"),
        )
    except OSError as exc:
        print(f"error: cannot listen on {args.host}:{args.port}: {exc}", file=sys.stderr)
        return 1

    port = server.server_port
    display_host = "127.0.0.1" if args.host in ("0.0.0.0", "::") else args.host
    url = f"http://{display_host}:{port}/"
    print(f"{SERVICE_NAME} {APP_VERSION}")
    print(f"  page   {url}")
    print(f"  API    {url}api/tasks")
    print(f"  MCP    {url}mcp  (Streamable HTTP)")
    print(f"  MCP    python todo_server.py --stdio  (stdio)")
    print(f"  data   {db_path}")
    print("Press Ctrl+C to stop.")
    sys.stdout.flush()

    if args.open_browser:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()

    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        print("\nstopped.")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
