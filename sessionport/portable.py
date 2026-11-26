"""Versioned, inspectable representations of a conversation."""
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile

PROVIDERS = ("codex", "claude", "antigravity")
SECRET = re.compile(
    r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----[\s\S]*?-----END (?:[A-Z0-9]+ )*PRIVATE KEY-----"
    r"|\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}"
    r"|sk-(?:ant-|proj-)?[A-Za-z0-9_\-]{20,}|AIza[A-Za-z0-9_\-]{35})\b"
    r"|(?i:\bBearer\s+[A-Za-z0-9._~+/=\-]{16,})"
)


def normalize(raw, redact=True):
    if not isinstance(raw, dict) or type(raw.get("version")) is not int or raw["version"] != 1:
        raise ValueError("Expected a SessionPort version 1 conversation.")
    if raw.get("source") not in PROVIDERS:
        raise ValueError("Unknown conversation source.")
    redactions = 0

    def clean(text):
        nonlocal redactions
        if not isinstance(text, str):
            raise ValueError("Expected a text field in conversation.")
        if redact:
            text, count = SECRET.subn("[REDACTED]", text)
            redactions += count
        return text

    result = {"version": 1, "source": raw["source"]}
    for key in ("id", "cwd", "title"):
        result[key] = clean(raw.get(key, ""))
    if not result["id"] or "\x00" in result["cwd"]:
        raise ValueError("Invalid source identity or workspace.")
    if not isinstance(raw.get("messages"), list):
        raise ValueError("Conversation messages must be an array.")
    messages = []
    for message in raw["messages"]:
        if not isinstance(message, dict) or message.get("role") not in ("user", "assistant"):
            raise ValueError("Unsupported message role.")
        messages.append({"role": message["role"], "text": clean(message["text"])})
    if not messages or not any(m["text"].strip() for m in messages):
        raise ValueError("No readable conversation messages.")
    notes = raw.get("notes", [])
    if not isinstance(notes, list):
        raise ValueError("Conversion notes must be an array.")
    result["messages"] = messages
    result["notes"] = [clean(n) for n in notes]
    if redactions:
        result["notes"].append(f"Masked {redactions} recognized credential occurrence(s).")
    return result


def fingerprint(value):
    canonical = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def markdown(data):
    sections = [f"# {data['title'] or 'Conversation'}", f"Source: {data['source']} · {data['id']}"]
    for message in data["messages"]:
        sections.extend(["## " + message["role"].title(), message["text"]])
    if data["notes"]:
        sections.extend(["## Conversion notes", "\n".join("- " + note for note in data["notes"])])
    return "\n\n".join(sections) + "\n"


def brief(data):
    """Extractive briefing. It never invents a decision or asks another model."""
    turns = data["messages"]
    selected = []
    first = next((i for i, m in enumerate(turns) if m["role"] == "user"), 0)
    for i in sorted({first, *range(max(0, len(turns) - 3), len(turns))}):
        text = turns[i]["text"]
        if len(text) > 1600:
            text = text[:800] + "\n[… excerpt …]\n" + text[-800:]
        selected.append(f"## {turns[i]['role'].title()} · {i + 1}/{len(turns)}\n\n{text}")
    return "\n\n".join([f"# {data['title'] or 'Conversation'}", "Extractive handoff", *selected]) + "\n"


def save(path, content, replace=False):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w", encoding="utf-8") as out:
        temp = Path(out.name)
        try:
            out.write(content)
            out.flush()
            os.fsync(out.fileno())
            out.close()
            if replace:
                os.replace(temp, path)
            else:
                os.link(temp, path)
        finally:
            temp.unlink(missing_ok=True)


def terminal_text(value):
    # Never emit OSC/CSI, carriage-return or other terminal controls from history.
    return "".join(ch if ch in "\n\t" or ch.isprintable() else "�" for ch in str(value))
