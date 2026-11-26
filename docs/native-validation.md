# Native client validation

On November 27, 2026, all six directed migrations passed on macOS 27.2.1 (Apple silicon) with Claude Code 2.1.153, Codex CLI 0.169.1 and Antigravity CLI 1.5.18. Each route passed twice, once in a fresh destination profile and once in a profile containing another native conversation.

| Source | Destination | Fresh profile | Existing profile |
| --- | --- | --- | --- |
| Claude Code | Codex CLI | Passed | Passed |
| Claude Code | Antigravity CLI | Passed | Passed |
| Codex CLI | Claude Code | Passed | Passed |
| Codex CLI | Antigravity CLI | Passed | Passed |
| Antigravity CLI | Claude Code | Passed | Passed |
| Antigravity CLI | Codex CLI | Passed | Passed |

## What a pass verifies

1. The source CLI creates a conversation and resumes it for a second exchange. Each user message and assistant reply contains a unique marker. The second exchange includes Chinese text, line breaks and inline code.
2. The runner sends the resulting native file through the public `sessionport migrate` command. The source and destination have separate homes and workspaces.
3. The destination CLI resumes by the returned ID. Its model request must contain the four original messages with their roles, text and order preserved, followed by a new user prompt. The CLI must print the reply received from the server.
4. A new destination process opens the same ID. Its model request must include the four source messages, the persisted continuation and the latest prompt. The CLI must print the second reply.

Only model inference is simulated. The native clients create the source transcripts, read the imported sessions and persist the follow-ups. A local HTTP server implements Anthropic Messages, OpenAI Responses and Gemini streaming responses on `127.0.0.1`. Each client receives a temporary home, local endpoint settings and synthetic credentials. This test covers text history and native CLI resume by ID.

## Reproduce

Install the three CLIs, then run these commands from the checkout with Python 3.9 or later.

```sh
python3 tests/native_matrix.py
python3 tests/native_matrix.py --existing-profiles
```

Use `--clients claude codex` to test one pair in both directions. Pass `--antigravity-bin /path/to/agy` for an executable outside PATH. The equivalent overrides are `--claude-bin` and `--codex-bin`.

The runner removes temporary profiles on exit. Add `--keep /path/to/new/directory` to retain the native transcripts and a `model-history.jsonl` in each profile. Each line records the roles and text observed in one model request.
