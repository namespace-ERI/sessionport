"""Read and publish Antigravity CLI SQLite trajectories (see docs/antigravity.md)."""
from contextlib import closing, contextmanager
import os
from pathlib import Path
import sqlite3
import tempfile
import time
from urllib.parse import unquote, urlsplit
from uuid import UUID, uuid4

from .agy_wire import field, fields, value_at


def discover(root):
    return (root / "conversations").glob("*.db")


@contextmanager
def _snapshot(path):
    # A normal read transaction includes committed WAL pages. On SQLite builds
    # that cannot open a checkpointed WAL database read-only without its SHM,
    # immutable mode works as long as the main file stays stable during the read.
    path = path.resolve()
    uri = path.as_uri() + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    stable = None
    wal = Path(str(path) + "-wal")
    journal = Path(str(path) + "-journal")
    try:
        try:
            conn.execute("BEGIN")
            conn.execute("SELECT count(*) FROM sqlite_master").fetchone()
        except sqlite3.OperationalError:
            conn.close()
            if wal.exists() or journal.exists():
                raise
            stable = path.stat()
            conn = sqlite3.connect(uri + "&immutable=1", uri=True)
        conn.execute("PRAGMA trusted_schema=OFF")
        yield conn
        if stable:
            after = path.stat()
            if wal.exists() or journal.exists() or (stable.st_ino, stable.st_ctime_ns, stable.st_size) != (
                    after.st_ino, after.st_ctime_ns, after.st_size):
                raise ValueError("Antigravity database changed during this read. Retry.")
    finally:
        conn.close()


def _workspace(blob):
    uri = value_at(blob, 7) or value_at(blob, 1, 1)
    if not uri:
        return ""
    if not isinstance(uri, bytes):
        raise ValueError("Invalid Antigravity workspace URI.")
    parts = urlsplit(uri.decode("utf-8"))
    if parts.scheme != "file" or parts.netloc not in ("", "localhost"):
        return ""
    path = unquote(parts.path)
    if os.name == "nt" and len(path) >= 3 and path[0] == "/" and path[2] == ":":
        return path[1:]
    return path


def _title(path, session_id, messages):
    summary = path.parent.parent / "conversation_summaries.db"
    if path.parent.name == "conversations" and summary.is_file():
        # The optional shared picker index can be rebuilding during startup.
        try:
            with _snapshot(summary) as db:
                row = db.execute("SELECT title FROM conversation_summaries WHERE conversation_id = ?",
                                 (session_id,)).fetchone()
            if row and isinstance(row[0], str) and row[0]:
                return row[0]
        except (OSError, sqlite3.Error, ValueError):
            pass
    first = next((m["text"] for m in messages if m["role"] == "user" and m["text"].strip()), "")
    return next((line.strip()[:120] for line in first.splitlines() if line.strip()), "")


def read(path):
    with _snapshot(path) as db:
        rows = db.execute("SELECT cascade_id FROM trajectory_meta WHERE trajectory_type=4 AND source=17").fetchall()
        if len(rows) != 1:
            raise ValueError("Expected one Antigravity CLI conversation trajectory.")
        session_id, = rows[0]
        meta = db.execute("SELECT data FROM trajectory_metadata_blob WHERE id='main'").fetchone()
        cwd = _workspace(meta[0]) if meta and meta[0] else ""
        messages, skipped, extra = [], 0, 0
        steps = db.execute("SELECT idx, step_type, status, step_format, step_payload FROM steps ORDER BY idx")
        for expected, (idx, kind, status, encoding, payload) in enumerate(steps):
            if idx != expected or encoding != 0:
                raise ValueError("Unsupported Antigravity step sequence or encoding.")
            if kind not in (14, 15):
                skipped += 1
                continue
            if value_at(payload, 1) != kind or (value_at(payload, 4) or 0) != status:
                raise ValueError("Antigravity step payload disagrees with its SQLite row.")
            container = value_at(payload, 19 if kind == 14 else 20)
            if container is None:
                raise ValueError("Missing Antigravity message payload.")
            text = value_at(container, 2 if kind == 14 else 1)
            if text is not None:
                if not isinstance(text, bytes):
                    raise ValueError("Invalid Antigravity text field.")
                messages.append({"role": "user" if kind == 14 else "assistant", "text": text.decode("utf-8")})
            else:
                skipped += 1
            if kind == 15 and any(k in (3, 7) for k, _ in fields(container)):
                extra += 1
    notes = []
    if skipped:
        notes.append(f"Omitted {skipped} Antigravity step(s) without visible conversation text.")
    if extra:
        notes.append(f"Omitted tool or reasoning fields in {extra} Antigravity response(s).")
    return {"version": 1, "source": "antigravity", "id": session_id, "cwd": cwd,
            "title": _title(path, session_id, messages), "messages": messages, "notes": notes}


def _schema(db):
    db.executescript("""
        PRAGMA page_size=32768;
        PRAGMA user_version=1;
        CREATE TABLE trajectory_meta (
            trajectory_id TEXT PRIMARY KEY, cascade_id TEXT, trajectory_type INTEGER, source INTEGER
        );
        CREATE TABLE steps (
            idx INTEGER PRIMARY KEY, step_type INTEGER NOT NULL DEFAULT 0, status INTEGER NOT NULL DEFAULT 0,
            has_subtrajectory NUMERIC NOT NULL DEFAULT false, metadata BLOB, error_details BLOB,
            permissions BLOB, task_details BLOB, render_info BLOB, step_payload BLOB,
            step_format INTEGER NOT NULL DEFAULT 0
        );
        CREATE INDEX idx_steps_status ON steps(status);
        CREATE INDEX idx_steps_step_type ON steps(step_type);
        CREATE TABLE gen_metadata (idx INTEGER PRIMARY KEY, data BLOB, size INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE trajectory_metadata_blob (id TEXT DEFAULT 'main' PRIMARY KEY, data BLOB);
    """)
    for table in ("executor_metadata", "parent_references", "battle_mode_infos"):
        db.execute(f"CREATE TABLE {table} (idx INTEGER PRIMARY KEY, data BLOB)")


def _populate(db, data, session_id):
    _schema(db)
    trajectory_id = str(uuid4())
    uri = Path(data["cwd"]).as_uri()
    timestamp = field(1, int(time.time()))
    workspace = field(1, uri)
    meta = (field(1, workspace) + field(2, timestamp) + field(6, session_id) +
            field(7, uri) + field(18, "default-cli-project"))
    db.execute("INSERT INTO trajectory_meta VALUES (?, ?, 4, 17)", (trajectory_id, session_id))
    db.execute("INSERT INTO trajectory_metadata_blob VALUES ('main', ?)", (meta,))
    for idx, message in enumerate(data["messages"]):
        if message["role"] == "user":
            kind = 14
            # Field 2 is display text. The nested text item is used for replay.
            text = message["text"]
            payload = field(19, field(2, text) + field(3, field(1, text)))
        elif message["role"] == "assistant":
            kind = 15
            payload = field(20, field(1, message["text"]) + field(6, str(uuid4())))
        else:
            raise ValueError("Unsupported message role in Antigravity trajectory.")
        ref = field(1, trajectory_id) + field(2, idx) + field(4, session_id)
        metadata = field(20, ref)
        step = field(1, kind) + field(4, 3) + field(5, metadata) + payload
        db.execute("INSERT INTO steps (idx,step_type,status,metadata,step_payload) VALUES (?,?,3,?,?)",
                   (idx, kind, metadata, step))


def write(root, data, session_id):
    if str(UUID(session_id)) != session_id:
        raise ValueError("Expected a canonical conversation UUID.")
    folder = root / "conversations"
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    dest = folder / (session_id + ".db")
    with tempfile.NamedTemporaryFile(dir=folder, prefix=".sessionport-", delete=False) as out:
        staging = Path(out.name)
    try:
        with closing(sqlite3.connect(staging)) as db, db:
            _populate(db, data, session_id)
        os.link(staging, dest)
    finally:
        staging.unlink(missing_ok=True)
    return dest
