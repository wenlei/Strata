# opencode plugin for Lum

Lum (`lite-strata-agent`, the agent behind Strata's `/v1/agent/*` and the Android app) keeps its tools in one
place: `pc-agent/src/lite_strata_agent/plugins.py` lists the plugin groups, and `tools.py` registers the tool each
group contains. There is no drop-in plugin folder; a plugin is a new entry in that list plus a tool function.

This folder holds the opencode plugin for Lum. It lets a Lum task hand a coding job to the `opencode` CLI and read
the result back, instead of Lum doing the edits itself.

## Files

| Where | File | What |
| --- | --- | --- |
| Lum | `pc-agent/src/lite_strata_agent/plugins.py` | the `opencode` plugin entry (`id: "opencode"`, tool `opencode_run`) |
| Lum | `pc-agent/src/lite_strata_agent/tools.py` | `_opencode_run` and its `_register("opencode_run", ...)` block |
| Lum | `pc-agent/tests/test_opencode.py` | tests; no opencode install needed (a fake launcher stands in) |
| Strata | `integrations/lum/opencode_run.py` | the tool code alone (helpers and handler), for reading and for other hosts |
| Strata | `integrations/lum/opencode_run_spec.py` | the `_register("opencode_run", ...)` block, kept next to it |

The copies here are a snapshot. When the two disagree, the files in the Lum repository are the ones that run.

## Install

The plugin is part of the Lum source tree, so a Lum checkout that has these files already has it. To bring it to
another checkout, add the `opencode` entry to `PLUGINS` in `plugins.py` and the `_opencode_run` / `_register(...)`
pair from `tools.py` (plus the `os` and `shutil` imports at the top of `tools.py`).

Then:

1. Install opencode and sign in to a provider (`opencode providers`). Check that `opencode run "say hi"` works in a
   terminal on the same machine that runs Lum.
2. If `opencode` is not on `PATH`, set `OPENCODE_BIN` to the full path of `opencode.cmd` (Windows) or `opencode`.
3. Lum finds the tool in Settings, under the `opencode` group. It is on by default.

## The tool

`opencode_run` runs one `opencode run --format json` per call and returns when opencode has finished.

| Argument | Type | Meaning |
| --- | --- | --- |
| `prompt` | string, required | the task for opencode |
| `cwd` | string, default `.` | folder opencode works in, relative to the Lum workspace (or `/workspace/...`, `/scopes/<name>/...`) |
| `agent` | string | opencode agent, for example `build` or `plan` |
| `model` | string | `provider/model` for opencode |
| `session` | string | continue this opencode session |
| `continue` | boolean | continue opencode's last session in `cwd` |
| `files` | list of strings | files to attach; each must be inside the workspace |
| `title` | string | session title |
| `attach` | string | URL of a running `opencode serve` to attach to |
| `timeout_s` | number, default 600 | how long Lum waits before it kills opencode (at most 3600) |

The result is one object:

```json
{"cwd": "project", "exit_code": 0, "text": "fixed the parser and ran the tests",
 "events": 42, "ok": true, "session": "ses_..."}
```

`text` is the last text opencode wrote, joined from the `text` events of `--format json`. `session` is the id, so a
later call can pass it back as `session` to continue the same conversation. When opencode fails, `ok` is false,
`errors` lists what it reported, and `stderr` carries its error output.

The approval policy is `ask`: with Lum's approval mode on `ask`, the user approves each call before opencode runs.
opencode itself can edit files, so keep `cwd` to the folder the task is about.

## Limits

- One call is one opencode run. There is no streaming into Lum: the answer arrives when opencode exits.
- opencode uses its own model and provider settings, not Strata's model card. Point opencode at Strata with
  `strata connect opencode --write` if you want the same local model. Both then share the GPU, so a long task in
  Lum and a Strata chat at the same time will queue.
- Linux and macOS without a shell wrapper are untested; only Windows was run.

## Tests

```sh
cd pc-agent
.venv/Scripts/python -m unittest discover -s tests -p "test_opencode.py" -v
.venv/Scripts/ruff check src tests
```

The tests replace the executable with a small launcher that prints the same JSON events opencode prints, so they
pass on a machine with no opencode install.
