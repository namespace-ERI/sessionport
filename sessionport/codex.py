"""Codex rollout JSONL and local thread index."""
import re
import sqlite3
import uuid
from collections import Counter
from contextlib import closing
from datetime import datetime
from functools import lru_cache
from pathlib import Path

from .jsonl_io import check_id, content_text, first_title, install, notes, records, timestamp


def _database(root):
    candidates = []
    for path in root.glob("state_*.sqlite"):
        suffix = path.stem.partition("_")[2]
        if suffix.isdigit():
            candidates.append((int(suffix), path))
    return max(candidates)[1] if candidates else None


def _connect(database, mode):
    return sqlite3.connect(database.resolve().as_uri() + "?mode=" + mode, uri=True, timeout=8)


def discover(root):
    seen = set()
    for dirname in ("sessions", "archived_sessions"):
        for path in sorted((root / dirname).rglob("rollout-*.jsonl*")):
            if path.name.endswith((".jsonl", ".jsonl.zst")):
                seen.add(path.resolve())
                yield path
    database = _database(root)
    if database:
        with closing(_connect(database, "ro")) as db:
            for (name,) in db.execute("SELECT rollout_path FROM threads"):
                path = Path(name)
                if not path.is_absolute():
                    path = root / path
                if path.resolve() not in seen and path.is_file():
                    seen.add(path.resolve())
                    yield path


@lru_cache(maxsize=4)
def _session_names(index, modified_ns, size):
    names = {}
    for row in records(index):
        if isinstance(row.get("thread_name"), str):
            names[row.get("id")] = row["thread_name"]
    return names


def _index_title(path, session_id):
    for parent in path.parents:
        if parent.name not in ("sessions", "archived_sessions"):
            continue
        database = _database(parent.parent)
        if database:
            with closing(_connect(database, "ro")) as db:
                columns = {row[1] for row in db.execute("PRAGMA table_info(threads)")}
                if "title" in columns:
                    field = "coalesce(nullif(name,''),title)" if "name" in columns else "title"
                    row = db.execute("SELECT " + field + " FROM threads WHERE id=?", (session_id,)).fetchone()
                    if row and row[0]:
                        return row[0]
        index = parent.parent / "session_index.jsonl"
        if index.is_file():
            stat = index.stat()
            return _session_names(index, stat.st_mtime_ns, stat.st_size).get(session_id)
        break
    return None


def _tool(payload, counts):
    kind = payload.get("type")
    if kind in {"function_call", "custom_tool_call", "local_shell_call", "web_search_call"}:
        counts["tool calls rendered as names only"] += 1
        return "[Historical tool call: %s]" % (payload.get("name") or kind)
    if kind in {"function_call_output", "custom_tool_call_output"}:
        counts["tool results rendered as text"] += 1
        text = content_text(payload.get("output"), counts)
        return "[Historical tool result]" + ("\n" + text if text else "")
    return None


def read(path):
    meta = None
    counts = Counter()
    messages = []
    pending = []
    selected = {}
    title = None

    def collect():
        for channel, role, text, omitted in pending:
            if channel != "tool" and channel != selected.get(role, "response"):
                continue
            counts.update(omitted)
            if text is not None:
                messages.append({"role": role, "text": text})
        pending.clear()
        selected.clear()

    flat = False
    for position, row in enumerate(records(path)):
        kind = row.get("type")
        p = row.get("payload")
        if position == 0 and kind is None and "id" in row and "timestamp" in row:
            # Early CLI rollouts start with a flat metadata object. Subsequent
            # response items are stored directly, interspersed with state rows.
            flat = True
            meta = row
            continue
        if flat and kind is not None:
            kind, p = "response_item", row
        if not isinstance(p, dict):
            continue
        event = p.get("type")
        if kind == "session_meta" and meta is None:
            meta = p
        elif kind == "response_item":
            role = p.get("role")
            if p.get("channel") == "analysis":
                counts["reasoning records omitted"] += 1
                continue
            if event == "message" and role in ("user", "assistant"):
                # Display events usually duplicate model messages. Assess content
                # losses on the selected copy only; prefer the user-facing one.
                fallback_counts = Counter()
                text = content_text(p.get("content"), fallback_counts)
                if role == "user" and text and text.startswith(("<environment_context>", "# AGENTS.md instructions for ")):
                    counts["injected context messages omitted"] += 1
                    continue
                pending.append(("response", role, text, fallback_counts))
            else:
                text = _tool(p, counts)
                if text is not None:
                    pending.append(("tool", "assistant", text, ()))
                elif event == "reasoning":
                    counts["reasoning records omitted"] += 1
                elif role not in ("system", "developer") and event not in ("configuration_update",):
                    counts["unsupported response records omitted"] += 1
        elif kind == "event_msg":
            if event == "task_started":
                collect()
            elif event == "thread_rolled_back":
                collect()
                remaining = p.get("num_turns", 0)
                while messages and remaining > 0:
                    if messages.pop()["role"] == "user":
                        remaining -= 1
            elif event == "thread_name_updated":
                title = p.get("thread_name") or title
            elif event in ("user_message", "agent_message"):
                role = "user" if event == "user_message" else "assistant"
                selected.setdefault(role, "legacy")
                images = len(p.get("images") or []) + len(p.get("local_images") or [])
                pending.append(("legacy", role, p.get("message"), {"image blocks omitted": images}))
            elif event == "item_completed":
                item = p.get("item", {})
                item_type = item.get("type")
                if item_type in ("UserMessage", "AgentMessage"):
                    role = "user" if item_type == "UserMessage" else "assistant"
                    omitted = Counter()
                    text = content_text(item.get("content"), omitted)
                    selected[role] = "item"
                    pending.append(("item", role, text, omitted))
        elif kind == "compacted":
            counts["compaction records omitted"] += 1
    collect()
    if not meta or not isinstance(meta.get("id"), str):
        raise ValueError("no Codex session metadata in %s" % path)
    session_id = meta["id"]
    return {"version": 1, "source": "codex", "id": session_id, "cwd": meta.get("cwd") or "",
            "title": title or _index_title(path, session_id) or first_title(messages),
            "messages": messages, "notes": notes(counts)}


def _rows(data, session_id, now):
    def line(kind, payload):
        return {"timestamp": now, "type": kind, "payload": payload}

    yield line("session_meta", {"id": session_id, "timestamp": now, "cwd": data["cwd"],
                                "originator": "sessionport", "cli_version": "0.169.1", "source": "cli"})
    turn = None
    for message in data["messages"]:
        role, text = message["role"], message["text"]
        if role == "user" or turn is None:
            if turn:
                yield line("event_msg", {"type": "task_complete", "turn_id": turn})
            turn = str(uuid.uuid4())
            yield line("event_msg", {"type": "task_started", "turn_id": turn})
        block = {"type": "input_text" if role == "user" else "output_text", "text": text}
        yield line("response_item", {"type": "message", "role": role, "content": [block]})
        event = {"type": "user_message" if role == "user" else "agent_message", "message": text}
        if role == "user":
            event.update({"images": [], "local_images": [], "text_elements": []})
        yield line("event_msg", event)
    if turn:
        yield line("event_msg", {"type": "task_complete", "turn_id": turn})
    if data.get("title"):
        yield line("event_msg", {"type": "thread_name_updated", "thread_id": session_id,
                                 "thread_name": data["title"]})


def _provider(root):
    config = root / "config.toml"
    if not config.exists():
        return "openai"
    # Use the standard TOML parser where available. Older Python versions
    # need only the quoted provider/profile names from this configuration.
    try:
        import tomllib
    except ImportError:
        section = ""
        values = {}
        for line in config.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if stripped.startswith("["):
                section = stripped.partition("]")[0][1:].strip()
                continue
            match = re.fullmatch(r"""(model_provider|profile)\s*=\s*(["'])([\w.-]+)\2\s*(?:#.*)?""", stripped)
            if match:
                values[(section, match[1])] = match[3]
        profile = values.get(("", "profile"), "")
        for section in ("profiles." + profile, 'profiles."' + profile + '"', "profiles.'" + profile + "'"):
            if (section, "model_provider") in values:
                return values[(section, "model_provider")]
        return values.get(("", "model_provider"), "openai")
    with config.open("rb") as handle:
        values = tomllib.load(handle)
    profile = values.get("profiles", {}).get(values.get("profile"), {})
    return profile.get("model_provider") or values.get("model_provider", "openai")


def _register(db, path, data, session_id, now, provider):
    millis = int(datetime.fromisoformat(now.replace("Z", "+00:00")).timestamp() * 1000)
    columns = {row[1] for row in db.execute("PRAGMA table_info(threads)")}
    first = next((m["text"] for m in data["messages"] if m["role"] == "user"), "")
    values = {"id": session_id, "rollout_path": str(path.resolve()), "created_at": millis // 1000,
              "updated_at": millis // 1000, "created_at_ms": millis, "updated_at_ms": millis,
              "recency_at": millis // 1000, "recency_at_ms": millis, "source": "cli",
              "model_provider": provider, "cwd": data["cwd"], "title": data.get("title") or first_title(data["messages"]),
              "sandbox_policy": '{"type":"read-only"}', "approval_mode": "on-request",
              "has_user_event": int(any(m["role"] == "user" for m in data["messages"])),
              "first_user_message": first, "preview": first[:1024], "cli_version": "0.169.1",
              "history_mode": "legacy", "thread_source": "user", "originator": "sessionport",
              "name": data.get("title")}
    fields = [key for key in values if key in columns]
    if not {"id", "rollout_path"}.issubset(fields):
        raise ValueError("unsupported Codex threads index schema")
    db.execute("INSERT INTO threads (" + ",".join(fields) + ") VALUES (" + ",".join("?" for _ in fields) + ")",
               [values[key] for key in fields])


def write(root, data, session_id):
    check_id(session_id)
    now = timestamp()
    day = now[:10].split("-")
    path = root / "sessions" / Path(*day) / ("rollout-%s-%s.jsonl" % (now[:19].replace(":", "-"), session_id))
    database = _database(root)
    if not database:
        return install(path, _rows(data, session_id, now))
    # Hold the SQLite writer lock while publishing the completed rollout.
    # Clients querying the index only see the row after the file exists.
    with closing(_connect(database, "rw")) as db:
        db.execute("BEGIN IMMEDIATE")
        _register(db, path, data, session_id, now, _provider(root))
        install(path, _rows(data, session_id, now))
        try:
            db.commit()
        except BaseException:
            path.unlink()
            raise
    return path


def recover(root, path, data, session_id):
    """Repair an interrupted publication after the caller verified the rollout."""
    database = _database(root)
    if not database:
        return
    with closing(_connect(database, "rw")) as db, db:
        db.execute("BEGIN IMMEDIATE")
        existing = db.execute("SELECT rollout_path FROM threads WHERE id=?", (session_id,)).fetchone()
        if existing:
            indexed = Path(existing[0])
            if not indexed.is_absolute():
                indexed = root / indexed
            if indexed.resolve() != path.resolve():
                raise ValueError("another Codex rollout is indexed for this UUID")
        else:
            _register(db, path, data, session_id, timestamp(), _provider(root))
