"""Claude Code project JSONL transcripts."""
import re
import uuid
from collections import Counter
from pathlib import Path

from .jsonl_io import check_id, content_text, first_title, install, notes, records, timestamp


def discover(root):
    for path in sorted((root / "projects").glob("*/*.jsonl")):
        try:
            uuid.UUID(path.stem)
        except ValueError:
            continue
        yield path


def project_slug(cwd):
    # Claude indexes JavaScript UTF-16 code units, including surrogate pairs.
    raw = cwd.encode("utf-16-le")
    units = [int.from_bytes(raw[i:i + 2], "little") for i in range(0, len(raw), 2)]
    slug = re.sub(r"[^a-zA-Z0-9]", "-", "".join(chr(unit) for unit in units))
    if len(slug) <= 200:
        return slug
    value = 0
    for unit in units:
        value = (31 * value + unit) & 0xffffffff
    value = min(value, 2**32 - value)
    suffix = ""
    while value:
        value, digit = divmod(value, 36)
        suffix = "0123456789abcdefghijklmnopqrstuvwxyz"[digit] + suffix
    return slug[:200] + "-" + (suffix or "0")


def _messages(row, counts):
    role = row["type"]
    content = row["message"].get("content")
    if not isinstance(content, list):
        if isinstance(content, str):
            yield {"role": role, "text": content}
        return
    pending = []

    def flush():
        if pending:
            message = {"role": role, "text": "\n".join(pending)}
            pending.clear()
            return [message]
        return []

    for block in content:
        kind = block.get("type") if isinstance(block, dict) else None
        if kind in ("tool_use", "server_tool_use"):
            yield from flush()
            yield {"role": "assistant", "text": "[Historical tool call: %s]" % block.get("name", "unknown")}
            counts["tool calls rendered as names only"] += 1
        elif kind == "tool_result":
            yield from flush()
            text = content_text(block.get("content"), counts)
            yield {"role": "assistant", "text": "[Historical tool result]" + ("\n" + text if text else "")}
            counts["tool results rendered as text"] += 1
        else:
            text = content_text([block], counts)
            if text is not None:
                pending.append(text)
    yield from flush()


def read(path):
    by_uuid = {}
    logical_edges = set()
    leaf = None
    title = None
    cwd = ""
    session_id = path.stem
    counts = Counter()
    for row in records(path):
        kind = row.get("type")
        if row.get("isSidechain"):
            counts["sidechain records omitted"] += 1
            continue
        if kind in ("custom-title", "ai-title"):
            title = row.get("customTitle") or title or row.get("aiTitle")
        uid = row.get("uuid")
        if not uid:
            continue
        row_counts = Counter()
        messages = []
        conversational = kind in ("user", "assistant") and isinstance(row.get("message"), dict)
        if row.get("isMeta"):
            row_counts["internal records omitted"] += 1
        elif conversational:
            messages = list(_messages(row, row_counts))
            if row.get("isCompactSummary"):
                for message in messages:
                    message.update(role="assistant", text="[Historical compaction summary]\n" + message["text"])
                row_counts["generated compaction summaries labeled"] += 1
        elif kind == "attachment":
            row_counts["attachment records omitted"] += 1
        # Keep only visible material and parent links in memory. Some native
        # rows carry large inline images, tool parameters or thinking blocks.
        parent = row.get("parentUuid")
        if not parent and row.get("subtype") == "compact_boundary":
            parent = row.get("logicalParentUuid")
            if parent:
                logical_edges.add(uid)
        by_uuid[uid] = (parent, messages, row_counts, conversational)
        if conversational:
            if row.get("sessionId"):
                session_id = row["sessionId"]
            cwd = row.get("cwd") or cwd
            leaf = uid
    if not leaf:
        raise ValueError("no Claude Code message records in %s" % path)
    # Forks and conversation rewinds can leave siblings in the same file.
    chain = []
    seen = set()
    while leaf in by_uuid:
        if leaf in seen:
            if logical_edges.intersection(seen):
                counts["overlapping compaction histories stopped at repeated message"] += 1
                leaf = None
                break
            raise ValueError("cycle in Claude Code transcript: %s" % path)
        seen.add(leaf)
        parent, messages, row_counts, _ = by_uuid[leaf]
        chain.append(messages)
        counts.update(row_counts)
        leaf = parent
    if leaf:
        counts["missing parent links (earlier history may be incomplete)"] += 1
    counts["off-branch messages omitted"] += sum(
        conversational for key, (_, _, _, conversational) in by_uuid.items() if key not in seen
    )
    messages = [message for segment in reversed(chain) for message in segment]
    return {"version": 1, "source": "claude", "id": session_id, "cwd": cwd,
            "title": title or first_title(messages), "messages": messages, "notes": notes(counts)}


def write(root, data, session_id):
    check_id(session_id)
    cwd = str(Path(data["cwd"]).resolve())
    path = root / "projects" / project_slug(cwd) / (session_id + ".jsonl")

    def rows():
        parent = None
        for item in data["messages"]:
            uid = str(uuid.uuid4())
            role = item["role"]
            if role == "assistant":
                message = {"id": "msg_" + uuid.uuid4().hex, "type": "message", "role": role,
                           "model": "<synthetic>", "content": [{"type": "text", "text": item["text"]}],
                           "stop_reason": "end_turn", "stop_sequence": None,
                           "usage": {"input_tokens": 0, "output_tokens": 0}}
            else:
                message = {"role": role, "content": item["text"]}
            yield {"type": role, "parentUuid": parent, "uuid": uid, "sessionId": session_id,
                   "isSidechain": False, "userType": "external", "cwd": cwd, "version": "2.1.153",
                   "timestamp": timestamp(), "message": message}
            parent = uid
        if data.get("title"):
            yield {"type": "custom-title", "customTitle": data["title"], "sessionId": session_id}

    return install(path, rows())
