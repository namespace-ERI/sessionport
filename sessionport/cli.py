"""Command-line interface and interactive session picker."""
import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

from . import __version__, engine
from .portable import PROVIDERS, brief, markdown, terminal_text


def parser():
    root = argparse.ArgumentParser(prog="sessionport", description="Move a local coding conversation to another harness.")
    root.add_argument("--version", action="version", version=__version__)
    actions = root.add_subparsers(dest="command")
    actions.add_parser("pick", help="Choose a session and destination interactively")
    actions.add_parser("gui", help="Open the local desktop session browser (Tk)")
    ls = actions.add_parser("list", help="Find recent sessions by title, workspace or ID")
    ls.add_argument("query", nargs="?", default="")
    ls.add_argument("--from", dest="provider", choices=PROVIDERS)
    ls.add_argument("--limit", type=int, default=30, help="Maximum results (0 for all)")
    ls.add_argument("--json", action="store_true")
    for cmd, desc in (("show", "Read a transcript or an extractive handoff"),
                      ("export", "Save portable JSON, Markdown, or a brief"),
                      ("migrate", "Create a native session and print its resume command")):
        p = actions.add_parser(cmd, help=desc)
        p.add_argument("source", help="provider:ID, ID prefix, native path or portable JSON")
        p.add_argument("--from", dest="provider", choices=PROVIDERS, help="Native input format override")
        p.add_argument("--keep-secrets", action="store_true", help="Keep recognized credential strings in local output")
        if cmd == "migrate":
            p.add_argument("--to", required=True, choices=PROVIDERS)
            p.add_argument("--cwd", help="Bind the destination to this workspace")
            mode = p.add_mutually_exclusive_group()
            mode.add_argument("--launch", action="store_true", help="Start the destination CLI interactively after migration")
            mode.add_argument("--dry-run", action="store_true", help="Preview contents and destination before writing")
            p.add_argument("--json", action="store_true")
        else:
            p.add_argument("--format", choices=["json", "markdown", "brief"],
                           default="json" if cmd == "export" else "markdown")
            if cmd == "export":
                p.add_argument("-o", "--output", required=True)
                p.add_argument("--force", action="store_true", help="Replace the selected export file")
    diagnostics = actions.add_parser("doctor", help="Check native CLI availability and store locations")
    diagnostics.add_argument("--json", action="store_true")
    return root


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, indent=2)


def render(data, fmt):
    if fmt == "markdown":
        return markdown(data)
    if fmt == "brief":
        return brief(data)
    return encode(data) + "\n"


def print_result(info):
    print(f"{info['status'].title()} · {info['target']} · {info['messages']} messages")
    for note in info["notes"]:
        print(terminal_text("  " + note))
    if "resume" in info:
        print(terminal_text(info["path"]))
        print(terminal_text(info["resume"] or info["resume_hint"]))
    else:
        print(terminal_text(info["root"]))


def row_label(row):
    date = datetime.fromtimestamp(row["modified"]).strftime("%Y-%m-%d")
    title = " ".join(row["title"].split())[:72] or "(untitled)"
    return terminal_text(f"{date}  {row['provider']:12}  {row['id']}  {title}")


def pick():
    query = input("Filter by title, workspace or ID (Enter for recent): ").strip()
    rows, errors = engine.catalog(query=query)
    if errors:
        print(f"Skipped {len(errors)} unreadable file(s); list --json includes details.", file=sys.stderr)
    if not rows:
        raise ValueError("No sessions matched. Run sessionport doctor to check store locations.")
    for index, row in enumerate(rows, 1):
        print(f"{index:2}. {row_label(row)}")
    choice = int(input("Session number: "))
    if not 1 <= choice <= len(rows):
        raise ValueError("Session number outside the list.")
    row = rows[choice - 1]
    targets = [p for p in PROVIDERS if p != row["provider"]]
    target = input("Migrate to " + " / ".join(targets) + ": ").strip().lower()
    if target not in targets:
        raise ValueError("Unknown destination.")
    print_result(engine.migrate(engine.source(row["path"], row["provider"]), target))


def main(argv=None):
    root = parser()
    args = root.parse_args(argv)
    try:
        if args.command is None:
            if not sys.stdin.isatty():
                root.print_help()
                return 0
            pick()
        elif args.command == "pick":
            pick()
        elif args.command == "gui":
            from .desktop import run
            run()
        elif args.command == "doctor":
            rows = engine.doctor()
            if args.json:
                print(encode(rows))
            else:
                for row in rows:
                    status = "found" if row["store_found"] else "absent"
                    print(terminal_text(f"{row['provider']:12} CLI {row['executable'] or 'absent'}  |  store {status}: {row['root']}"))
        elif args.command == "list":
            if args.limit < 0:
                raise ValueError("--limit must be nonnegative")
            rows, errors = engine.catalog(args.provider, args.query, args.limit)
            if args.json:
                print(encode({"sessions": rows, "skipped": errors}))
            else:
                for row in rows:
                    print(row_label(row))
                if errors:
                    print(f"Skipped {len(errors)} unreadable files. See list --json.", file=sys.stderr)
        else:
            data = engine.source(args.source, args.provider, redact=not args.keep_secrets)
            if args.command == "migrate":
                if args.launch and args.json:
                    root.error("--launch and --json produce different output; choose one.")
                info = engine.migrate(data, args.to, args.cwd, args.dry_run)
                if args.json:
                    print(encode(info))
                else:
                    print_result(info)
                if args.launch:
                    if not info["resume"]:
                        raise ValueError(info["resume_hint"])
                    env = dict(os.environ, **info["env"])
                    return subprocess.run(info["argv"], cwd=info["cwd"], env=env).returncode
            elif args.command == "export":
                path = Path(args.output).expanduser()
                engine.export_file(path, render(data, args.format), args.source, args.force)
                print(terminal_text(str(path)))
            else:
                content = render(data, args.format)
                print(terminal_text(content) if sys.stdout.isatty() else content, end="")
    except (OSError, ValueError, KeyError, RuntimeError, sqlite3.Error, EOFError) as exc:
        print("sessionport: " + terminal_text(str(exc)), file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0
