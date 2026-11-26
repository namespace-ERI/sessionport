"""Discovery, portable import/export and idempotent target publication."""
from contextlib import closing, contextmanager
import importlib
import json
import os
from pathlib import Path
import shlex
import shutil
import sqlite3
import uuid

from .portable import PROVIDERS, fingerprint, normalize, save


def roots():
    home = Path.home()
    defaults = {
        "codex": os.environ.get("CODEX_HOME") or home / ".codex",
        "claude": os.environ.get("CLAUDE_CONFIG_DIR") or home / ".claude",
        "antigravity": home / ".gemini" / "antigravity-cli",
    }
    return {name: Path(os.environ.get("SESSIONPORT_" + name.upper() + "_HOME") or path)
            .expanduser().resolve() for name, path in defaults.items()}


def adapter(name):
    if name not in PROVIDERS:
        raise ValueError("Unknown harness: " + str(name))
    return importlib.import_module("." + name, __package__)


def candidates(provider=None, errors=None):
    result = []
    for name, root in roots().items():
        if (provider and provider != name) or not root.is_dir():
            continue
        try:
            for path in adapter(name).discover(root):
                try:
                    result.append((path.stat().st_mtime, name, path))
                except FileNotFoundError:
                    continue
        except (OSError, ValueError, sqlite3.Error) as exc:
            if errors is None:
                raise
            errors.append({"path": str(root), "error": str(exc)})
    return sorted(result, reverse=True)


def catalog(provider=None, query="", limit=30):
    rows, errors = [], []
    for mtime, name, path in candidates(provider, errors):
        try:
            data = normalize(adapter(name).read(path))
        except (OSError, ValueError, sqlite3.Error, KeyError) as exc:
            errors.append({"path": str(path), "error": str(exc)})
            continue
        fields = [data["title"], data["cwd"], data["id"]]
        if query and not any(query.casefold() in field.casefold() for field in fields):
            continue
        rows.append({"provider": name, "id": data["id"], "title": data["title"],
                     "cwd": data["cwd"], "path": str(path), "messages": len(data["messages"]),
                     "modified": mtime})
        if limit and len(rows) >= limit:
            break
    return rows, errors


def source(spec, provider=None, redact=True):
    path = Path(spec).expanduser()
    if path.is_file():
        if provider:
            raw = adapter(provider).read(path)
        elif path.suffix.lower() == ".json":
            raw = json.loads(path.read_text(encoding="utf-8"))
        elif path.suffix.lower() == ".db":
            raw = adapter("antigravity").read(path)
        elif path.name.startswith("rollout-"):
            raw = adapter("codex").read(path)
        elif path.suffix == ".jsonl":
            raw = adapter("claude").read(path)
        else:
            raise ValueError("For an unrecognized native file name specify --from PROVIDER.")
        return normalize(raw, redact)
    if ":" in spec:
        explicit, key = spec.split(":", 1)
        if explicit not in PROVIDERS or (provider and provider != explicit):
            raise ValueError("Use provider:session-id or an existing local file.")
        provider = explicit
    else:
        key = spec
    if len(key) < 4 or not all(c in "abcdef0123456789-" for c in key.lower()):
        raise ValueError("Use a session ID, an ID prefix (4+ characters), or a file path.")
    matches = []
    for _, name, item in candidates(provider):
        # Native session file names include their UUID, often after a timestamp.
        if key.lower() not in item.name.lower():
            continue
        data = normalize(adapter(name).read(item), redact)
        if data["id"].lower().startswith(key.lower()):
            matches.append(data)
    if len(matches) != 1:
        raise ValueError(f"{len(matches)} matching sessions. Use list and pass an exact file path.")
    return matches[0]


@contextmanager
def ledger():
    default = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state") / "sessionport"
    state = Path(os.environ.get("SESSIONPORT_STATE_HOME") or default).expanduser()
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    with closing(sqlite3.connect(state / "transfers.sqlite3", timeout=60)) as db:
        db.execute("CREATE TABLE IF NOT EXISTS transfers "
                   "(key TEXT PRIMARY KEY, target_id TEXT NOT NULL, path TEXT)")
        with db:
            db.execute("BEGIN IMMEDIATE")
            yield db


def resume_info(target, session_id, cwd):
    binary = {"claude": "claude", "codex": "codex", "antigravity": "agy"}[target]
    option = {"claude": "--resume", "codex": "resume", "antigravity": "--conversation"}[target]
    argv = [binary, option, session_id]
    env = {}
    if os.environ.get("SESSIONPORT_" + target.upper() + "_HOME"):
        if target in ("claude", "codex"):
            variable = "CLAUDE_CONFIG_DIR" if target == "claude" else "CODEX_HOME"
            env[variable] = str(roots()[target])
        elif target == "antigravity":
            store = roots()[target]
            if store != Path.home().resolve() / ".gemini" / "antigravity-cli":
                if store.parts[-2:] != (".gemini", "antigravity-cli"):
                    return {"argv": [], "env": {}, "resume": None, "resume_hint":
                            "This is a staging store. To resume, migrate into the native "
                            "HOME/.gemini/antigravity-cli directory or its isolated-home equivalent."}
                env["HOME"] = str(store.parent.parent)
    parts = ["env", *(f"{key}={value}" for key, value in env.items()), *argv] if env else argv
    return {"argv": argv, "env": env, "resume": "cd " + shlex.quote(cwd) + " && " + shlex.join(parts)}


def export_file(path, content, source_spec, replace=False):
    path = Path(path).expanduser()
    if replace and path.exists():
        source_path = Path(source_spec).expanduser()
        if source_path.is_file() and path.samefile(source_path):
            raise ValueError("Choose a different export path to preserve the source session.")
        if any(path.resolve().is_relative_to(root) for root in roots().values()):
            raise ValueError("Choose an export path outside the native session stores.")
    save(path, content, replace)


def migrate(data, target, cwd=None, dry_run=False):
    if cwd is None and (not data["cwd"] or not Path(data["cwd"]).expanduser().is_absolute()):
        raise ValueError("Source has no absolute workspace. Supply --cwd.")
    folder = Path(cwd or data["cwd"]).expanduser().resolve()
    if not folder.is_dir():
        raise ValueError("Workspace directory does not exist. Supply --cwd for this machine.")
    data = dict(data, cwd=str(folder))
    root = roots()[target]
    base = {"target": target, "cwd": str(folder), "messages": len(data["messages"]), "notes": data["notes"]}
    if dry_run:
        return dict(base, status="preview", root=str(root))
    key = fingerprint([str(root), target, data])
    module = adapter(target)
    # Persist an assigned identity before external stores are touched. If killed
    # between publication and receipt, a retry can recognize its exact UUID.
    with ledger() as db:
        inserted = db.execute("INSERT OR IGNORE INTO transfers VALUES (?, ?, NULL)", (key, str(uuid.uuid4())))
        check_interrupted = inserted.rowcount == 0
        recorded = db.execute("SELECT path FROM transfers WHERE key=?", (key,)).fetchone()[0]
        if recorded and not Path(recorded).is_file():
            db.execute("UPDATE transfers SET target_id=?, path=NULL WHERE key=?", (str(uuid.uuid4()), key))
            check_interrupted = False
    with ledger() as db:
        row = db.execute("SELECT target_id, path FROM transfers WHERE key=?", (key,)).fetchone()
        session_id, location = row
        path = Path(location) if location else None
        if path and path.is_file():
            existing = module.read(path)
            if existing["id"] != session_id:
                raise ValueError("The recorded target file now belongs to another session.")
            return dict(base, status="existing", id=session_id, path=str(path),
                        **resume_info(target, session_id, str(folder)))
        paths = []
        if check_interrupted and root.is_dir():
            paths = [p for p in module.discover(root) if session_id in p.name]
        if len(paths) > 1:
            raise ValueError("Multiple native files claim the interrupted transfer UUID: " + session_id)
        if paths:
            path = paths[0]
            status = "recovered"
        else:
            path = module.write(root, data, session_id)
            status = "created"
        verified = module.read(path)
        if verified["id"] != session_id or verified["messages"] != data["messages"]:
            raise ValueError(f"Target read-back differs from the portable messages: {path}")
        if status == "recovered" and hasattr(module, "recover"):
            module.recover(root, path, data, session_id)
        db.execute("UPDATE transfers SET target_id=?, path=? WHERE key=?", (session_id, str(path), key))
    return dict(base, status=status, id=session_id, path=str(path),
                **resume_info(target, session_id, str(folder)))


def doctor():
    binaries = {"codex": "codex", "claude": "claude", "antigravity": "agy"}
    return [{"provider": n, "root": str(r), "store_found": r.is_dir(),
             "executable": shutil.which(binaries[n])} for n, r in roots().items()]
