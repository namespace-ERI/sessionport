# Codex and Claude Code session files

## Codex

SessionPort discovers active and archived `rollout-*.jsonl` files, their `.jsonl.zst` equivalents, and paths registered in the local `state_*.sqlite` thread index. Compressed history requires Python 3.14+ with the standard `compression.zstd` module, or the `zstd` executable on PATH. The reader also understands early flat JSONL rollouts with an ID/timestamp header, plus legacy user and assistant events. If the source has no workspace, pass `--cwd` when importing it. [Codex rollout recorder](https://github.com/openai/codex/blob/main/codex-rs/rollout/src/recorder.rs) · [Example legacy rollout](https://github.com/openai/codex/issues/26877)

For each turn and role, SessionPort uses the completed display items when present, followed in order by legacy display events and model messages. This avoids duplicate prompts and answers. The reader honors rollback records and looks up saved titles in the native indexes. Tool calls become labeled assistant messages containing their names. Tool results retain visible text. Images, structured tool arguments, reasoning, internal instructions, and compaction snapshots are excluded. Conversion notes report omitted content blocks and flattened tool records. Timing, model usage, UI-only tool activity, and application settings stay in the source.

Import creates a new UUID and a dated rollout in `$CODEX_HOME/sessions/YYYY/MM/DD/`. Each turn has display events for the client and response items for the model. In an initialized home, publication also inserts a row in the existing thread index. The destination's configured provider supplies the index value. A new home can index the rollout on startup. SessionPort uses durable transfer receipts and can repair an index entry if an import stops between file publication and index commit.

## Claude Code

SessionPort discovers `projects/<project>/<uuid>.jsonl` under `$CLAUDE_CONFIG_DIR`, which defaults to `~/.claude`. On export it traces the last main conversation message through its parent UUIDs. The result follows the active branch and reports omitted sibling messages, subagent sidechains and broken parent links. When a compaction boundary records a logical parent, the reader follows it to the preceding segment. Generated summaries carry an explicit label. A segment with no surviving parent link can fall outside the branch. User text, assistant text, tool names and textual results survive. Attachments, thinking, structured arguments and session settings stay in the source. [Claude Code sessions](https://code.claude.com/docs/en/how-claude-code-works)

Import creates a new parent-linked chain with a custom title. The project directory name derives from the resolved workspace path, including Claude's truncation and hash for long paths. Run the generated resume command in that workspace.

## Native checks

The loopback model test starts the installed clients in isolated temporary homes, seeds each client, migrates the conversation and reopens it twice. It checks the roles and turn order in the request that the destination client sends. Run the JSONL routes with the following command.

```sh
python3 tests/native_matrix.py --clients claude codex
```

Codex CLI 0.169.1 and Claude Code 2.1.153 passed both directions on macOS. A separate app-server check initialized a synthetic Codex home before importing, then verified that `thread/list` returned the new UUID and title, `thread/read` returned the user and assistant items, and `thread/resume` reopened the conversation. [Codex app-server protocol](https://developers.openai.com/codex/app-server/)
