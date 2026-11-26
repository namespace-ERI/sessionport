"""Opt-in real Tk window test. Uses temporary local stores and synthetic messages."""
import os
from pathlib import Path
import sys
import tempfile
import time
import tkinter as tk
from tkinter import ttk
import uuid
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sessionport import claude, codex, desktop


def descend(widget):
    yield widget
    for child in widget.winfo_children():
        yield from descend(child)


def main():
    with tempfile.TemporaryDirectory() as tmp:
        scratch = Path(tmp)
        env = {"SESSIONPORT_" + key + "_HOME": str(scratch / key.lower())
               for key in ("CLAUDE", "CODEX", "ANTIGRAVITY", "STATE")}
        data = {"version": 1, "source": "claude", "id": str(uuid.uuid4()),
                "messages": [{"role": "user", "text": "GUI seed 資料"},
                             {"role": "assistant", "text": "GUI first reply"}],
                "title": "Window smoke test", "cwd": tmp, "notes": []}
        claude.write(scratch / "claude", data, data["id"])
        create_root = tk.Tk
        result = []

        def test_window():
            win = create_root()
            end = time.monotonic() + 20
            clicked = False
            def poll():
                nonlocal clicked
                if time.monotonic() > end:
                    win.destroy()
                    return
                widgets = list(descend(win))
                tree = next(w for w in widgets if isinstance(w, ttk.Treeview))
                button = next(w for w in widgets if isinstance(w, ttk.Button) and w["text"] == "→ Codex")
                if tree.get_children() and not tree.selection():
                    tree.selection_set(tree.get_children()[0])
                elif button.instate(["!disabled"]) and not clicked:
                    clicked = True
                    button.invoke()
                copy = next(w for w in widgets if isinstance(w, ttk.Button) and w["text"] == "Copy resume command")
                if clicked and copy.instate(["!disabled"]):
                    copy.invoke()
                    result.append(win.clipboard_get())
                    win.destroy()
                    return
                win.after(80, poll)
            win.after(100, poll)
            return win

        with patch.dict(os.environ, env), patch.object(tk, "Tk", test_window):
            desktop.run()
        assert len(result) == 1, "GUI migration did not finish"
        paths = list(codex.discover(scratch / "codex"))
        assert len(paths) == 1 and codex.read(paths[0])["messages"] == data["messages"]
        assert codex.read(paths[0])["id"] in result[0]
        print("PASS Tk list → select → Codex → copy resume command; imported messages match.")


if __name__ == "__main__":
    main()
