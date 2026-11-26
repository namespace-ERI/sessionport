# Antigravity CLI sessions

SessionPort reads and creates one SQLite database per conversation under
`~/.gemini/antigravity-cli/conversations/<uuid>.db`. Run the printed
`agy --conversation <uuid>` command in the destination workspace. To move a
desktop conversation into the CLI first, open `/resume`, select **Other**, and
confirm the import. [Google’s resume guide](https://antigravity.google/docs/cli/commands/resume/)

## What travels

SessionPort reads the ordered user-input and planner-response steps of a CLI
trajectory. It takes user text from the user payload's field 2 and assistant
text from the planner payload's field 1. Runtime steps, tools, images, and
private reasoning stay in the source. Earlier encrypted `.pb` histories and
desktop/IDE databases are outside the supported format.

The destination gets a fresh session UUID, trajectory UUID, and a workspace
file URI. The first user message supplies the preview. A custom source title
can appear in a portable export. Native Antigravity assigns the destination
title. Use `/title` there to rename it.

Publication creates a private staging database in the conversation directory,
commits its SQLite transaction, then links it to its final name only if that
name is available. Antigravity builds its own summaries on startup. An existing
native process may need to restart before its picker refreshes. For an isolated
profile, point the client's `HOME` at the directory containing `.gemini`.

## Format and verification

The writer creates the seven trajectory tables used by the CLI, sets SQLite
`user_version` to 1, stores a cascade trajectory (type 4, CLI source 17), and
emits completed type 14 and type 15 steps. Each step carries its own native
index and trajectory reference. A user step includes both display text and the
nested text item used for provider replay. The format is private and can change
between CLI releases. Earlier public observations informed the field mapping.
The implementation uses Python’s standard library. [MIT-licensed Antigravity
interoperability notes](https://github.com/xhluca/antigravity-session-interoperability/blob/main/docs/format.md) ·
[session-migrate’s format research](https://github.com/xhluca/session-migrate/blob/main/docs/antigravity-format.md)

On November 27, 2026 (Asia/Shanghai), Antigravity CLI 1.5.18 on macOS arm64
resumed a SessionPort database in a fresh profile. A local Gemini-compatible
endpoint received the imported user and assistant messages in their original
roles, followed by a new user message. The native client saved the follow-up
and reply under the imported UUID. On a separate cold launch with an imported
conversation and an empty index, the CLI itself registered the UUID, first
prompt preview, and step count in `conversation_summaries.db`. The tests used
synthetic prompts and a dummy key. [Native validation](native-validation.md) ·
[Google’s custom endpoint configuration](https://antigravity.google/docs/install?tab=cli)

The test download came from Google’s macOS ARM manifest. The archive matched
the manifest’s SHA-512. The extracted executable’s SHA-256 was
`89d0b97a9ebcefcaebbdfe4ffeb2de877ef92ee4504de188e35a38489136be13`.
[Official manifest](https://antigravity-cli-auto-updater-974169037036.us-central1.run.app/manifests/darwin_arm64.json)
