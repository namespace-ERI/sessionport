# SessionPort

Move a conversation between **Claude Code**, **Codex**, and **Google Antigravity CLI** on your own computer. Pick a conversation, click its destination, then use the printed command to continue it in the destination's native client. You can also carry the conversation to another machine in an inspectable JSON file.

[简体中文](README.zh-CN.md) · [Native client test procedure](docs/native-validation.md)

## Try it

Requires Python 3.9+ and the client you want to resume in. The core uses the Python standard library. From a checkout run `python3 -m sessionport`. To install a command on your PATH:

```sh
pipx install git+https://github.com/namespace-ERI/sessionport.git
sessionport doctor
sessionport gui
```

The desktop browser uses Tk. Search by title, directory or ID, select a row to preview its transcript, then click **→ Claude**, **→ Codex** or **→ Antigravity**. **Workspace…** changes where the new session will open. **Copy resume command** copies the exact ID and working directory. A terminal-only installation has the same migration engine through `sessionport pick`.

## One-command migration

```sh
sessionport list --from codex --limit 10
sessionport migrate codex:0123abcd --to claude --launch
```

Replace the example prefix with one printed by `list`. An ambiguous prefix produces an error. With `--launch`, SessionPort opens the destination CLI in the selected workspace. Omit the flag to print the resume command for later. The destination client handles its own account and model.

```sh
# Inspect the transfer count, destination and conversion notes before writing.
sessionport migrate claude:0123abcd --to antigravity --dry-run

# Select an exact path; --from also accepts native files that have been renamed.
sessionport migrate /path/to/rollout.jsonl --from codex --to antigravity --cwd "$PWD"

# Read as Markdown, print a compact extract, or export a portable copy.
sessionport show codex:0123abcd
sessionport show codex:0123abcd --format brief
sessionport export codex:0123abcd -o conversation.json
sessionport export codex:0123abcd --format markdown -o conversation.md

# On a different computer, select its local checkout.
sessionport migrate conversation.json --to claude --cwd "$PWD" --json
```

JSON is the versioned interchange format. Markdown is a readable transcript. A brief quotes the opening request and recent turns with explicit excerpt markers. All three are generated locally. Move the project files separately when changing computers.

## What travels

| Data | Behavior |
|---|---|
| User and assistant text | Stored as ordered messages with speaker roles. SessionPort reads the new native session back and checks the ordered text and UUID before reporting a completed transfer. |
| Tools and media | Readers can render historical tool activity as text. Support varies by source. Conversion notes report transformations and omissions. Images, attachments and executable tool state are outside the v1 portable format. |
| Working directory and title | The source directory is the default. Use `--cwd` to remap it. Providers can derive their picker title from the first user message. |
| Identity and retries | Every new snapshot has a fresh native ID. Repeating the same conversion reuses the receipt, including after the target has more turns. Changed source content creates a separate snapshot. |
| Instructions and runtime state | The destination uses its own account, settings, tool permissions and context window. Hidden reasoning, runtime caches, original timestamps and subagent processes are outside the portable format. |

The transfer is a snapshot. Subsequent replies belong to the destination session. To take those replies back to the first harness, migrate the updated destination session. Long conversations remain subject to the destination client's context window and compaction rules.

This targets **local native sessions**. For Antigravity that means the **CLI store used by `agy`**. Antigravity App and IDE keep separate histories. Google's CLI can import a desktop conversation from its `/resume` picker before exporting it with SessionPort. [Google's resume guide](https://antigravity.google/docs/cli/commands/resume)

## Where data lives

| Harness | Default root | Override |
|---|---|---|
| Codex | `~/.codex` | `SESSIONPORT_CODEX_HOME` (also honors `CODEX_HOME`) |
| Claude Code | `~/.claude` | `SESSIONPORT_CLAUDE_HOME` (also honors `CLAUDE_CONFIG_DIR`) |
| Antigravity CLI | `~/.gemini/antigravity-cli` | `SESSIONPORT_ANTIGRAVITY_HOME` |

`sessionport doctor` reports paths and available executables. For Antigravity, an override outside the native `HOME/.gemini/antigravity-cli` layout is a staging directory. Use the native layout to get a working resume command. SessionPort masks recognized credential patterns before display, export and migration. Free-form secrets can still appear in transcripts, including tool output. Review a portable file before sharing it. `--keep-secrets` explicitly retains the original strings. Reading, converting and exporting a conversation run locally.

Receipts contain a content fingerprint, target UUID and file path under `$XDG_STATE_HOME/sessionport` (default `~/.local/state/sessionport`). Set `SESSIONPORT_STATE_HOME` for a separate ledger. Each adapter installs a new native file. Portable exports refuse to replace an existing file unless `--force` is supplied.

## Development

```sh
python3 -m unittest discover -s tests -v
python3 tests/gui_smoke.py             # requires a display and Tk
python3 tests/native_matrix.py --help  # opt-in integration with vendor executables
```

All six directions passed with real destination clients, both in fresh profiles and in profiles with existing conversations. Each client resumed the imported conversation, sent its history to a loopback model server, and loaded its new replies on reopening. See the [native matrix](docs/native-validation.md), [Codex and Claude Code formats](docs/json-clients.md) and [Antigravity format](docs/antigravity.md).

MIT licensed. Independent community project.
