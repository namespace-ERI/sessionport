"""Private helpers for native JSON Lines transcripts."""
import json
import os
import shutil
import subprocess
import tempfile
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def check_id(value):
    if str(uuid.UUID(value)) != value:
        raise ValueError("destination session ID must be a lowercase, hyphenated UUID")


@contextmanager
def open_text(path):
    if path.suffix != ".zst":
        with path.open(encoding="utf-8") as stream:
            yield stream
        return
    try:
        from compression import zstd
    except ImportError:
        binary = shutil.which("zstd")
        if not binary:
            raise ValueError("reading .zst transcripts requires Python 3.14+ or the zstd command")
        with subprocess.Popen([binary, "-dcq", "--", str(path)], stdout=subprocess.PIPE,
                              encoding="utf-8", stderr=subprocess.DEVNULL) as process:
            try:
                yield process.stdout
                if process.wait():
                    raise ValueError("could not decompress transcript: %s" % path)
            finally:
                process.stdout.close()
                if process.poll() is None:
                    process.kill()
    else:
        with zstd.open(path, "rt", encoding="utf-8") as stream:
            yield stream


def records(path):
    with open_text(path) as stream:
        for number, line in enumerate(stream, 1):
            if not line.strip():
                continue
            try:
                item = json.loads(line)
            except ValueError as exc:
                raise ValueError("%s line %s: invalid JSON" % (path, number)) from exc
            if not isinstance(item, dict):
                raise ValueError("%s line %s: expected a JSON object" % (path, number))
            yield item


def install(path, rows):
    """Stage complete private bytes and publish only if the name is still free."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent,
                                     prefix=".sessionport-", delete=False) as stream:
        stage = Path(stream.name)
        try:
            for row in rows:
                json.dump(row, stream, ensure_ascii=False, separators=(",", ":"))
                stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
            stream.close()
            os.link(stage, path)
        finally:
            stage.unlink(missing_ok=True)
    return path


def first_title(messages):
    for message in messages:
        if message["role"] == "user" and message["text"].strip():
            return message["text"].strip().splitlines()[0][:120]
    return "Imported conversation"


def content_text(content, counts):
    """Keep visible text blocks and count other native content by kind."""
    if isinstance(content, str):
        return content
    parts = []
    for block in content if isinstance(content, list) else []:
        if not isinstance(block, dict):
            counts["unknown content blocks omitted"] += 1
        elif block.get("type") in {"text", "Text", "input_text", "output_text"} and isinstance(block.get("text"), str):
            parts.append(block["text"])
        else:
            kind = block.get("type") or "unknown"
            counts[str(kind) + " blocks omitted"] += 1
    return "\n".join(parts) if parts else None


def notes(counts):
    return ["%d %s" % (count, key) for key, count in sorted(counts.items()) if count]
