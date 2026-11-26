"""A local Tk session browser. The window never starts a model or a web server."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import engine
from .portable import PROVIDERS, brief, markdown


def run():
    try:
        import tkinter as tk
        from tkinter import ttk, filedialog, messagebox
    except ImportError as exc:
        raise RuntimeError("Tk is unavailable in this Python. Use 'sessionport pick' or install Tk.") from exc
    try:
        win = tk.Tk()
    except tk.TclError as exc:
        raise RuntimeError(f"Cannot open a desktop window: {exc}. Use 'sessionport pick'.") from exc
    win.title("SessionPort")
    win.geometry("1050x650")
    win.minsize(720, 440)
    frame = ttk.Frame(win, padding=14)
    frame.pack(fill="both", expand=True)
    frame.columnconfigure(0, weight=1)
    frame.rowconfigure(1, weight=1)
    top = ttk.Frame(frame)
    top.grid(row=0, column=0, sticky="ew", pady=(0, 12))
    top.columnconfigure(0, weight=1)
    query = tk.StringVar()
    entry = ttk.Entry(top, textvariable=query)
    entry.grid(row=0, column=0, sticky="ew")
    split = ttk.Panedwindow(frame, orient="horizontal")
    split.grid(row=1, column=0, sticky="nsew")
    left = ttk.Frame(split)
    right = ttk.Frame(split)
    split.add(left, weight=2)
    split.add(right, weight=3)
    tree = ttk.Treeview(left, columns=("source", "title"), show="headings", selectmode="browse")
    for key, name, width in (("source", "Harness", 95), ("title", "Conversation", 240)):
        tree.heading(key, text=name)
        tree.column(key, width=width)
    bar = ttk.Scrollbar(left, command=tree.yview)
    tree.configure(yscrollcommand=bar.set)
    bar.pack(side="right", fill="y")
    tree.pack(fill="both", expand=True)

    preview = tk.Text(right, wrap="word", state="disabled", padx=12, pady=9, relief="flat")
    scroll = ttk.Scrollbar(right, command=preview.yview)
    preview.configure(yscrollcommand=scroll.set)
    scroll.pack(side="right", fill="y")
    preview.pack(fill="both", expand=True)
    status = tk.StringVar()
    workspace = tk.StringVar()
    ttk.Label(frame, textvariable=status, wraplength=920).grid(row=2, column=0, sticky="w", pady=8)
    bar = ttk.Frame(frame)
    bar.grid(row=3, column=0, sticky="ew")
    pool = ThreadPoolExecutor(max_workers=1)
    rows = {}
    selected = {}
    selected_path = None
    migrate_buttons = {}
    latest = {}
    generation = 0

    def display(text):
        preview.configure(state="normal")
        preview.delete("1.0", "end")
        preview.insert("end", text)
        preview.configure(state="disabled")

    def reset_selection():
        nonlocal selected_path
        selected_path = None
        selected.clear()
        latest.clear()
        for button in migrate_buttons.values():
            button.state(["disabled"])
        copy_button.state(["disabled"])
        export_button.state(["disabled"])
        workspace.set("")
        display("")

    def task(func, done, label, current=None):
        status.set(label)
        future = pool.submit(func)

        def poll():
            if not future.done():
                win.after(80, poll)
                return
            if current is not None and current != generation:
                return
            try:
                done(future.result())
            except Exception as exc:
                status.set(str(exc))
                messagebox.showerror("SessionPort", str(exc), parent=win)
        win.after(80, poll)

    def refresh(*_):
        nonlocal generation
        generation += 1
        reset_selection()
        tree.delete(*tree.get_children())
        rows.clear()
        phrase = query.get().strip()

        def filled(result):
            found, skipped = result
            for i, row in enumerate(found):
                key = str(i)
                rows[key] = row
                tree.insert("", "end", iid=key, values=(row["provider"], row["title"] or row["id"]))
            status.set(f"{len(found)} conversations shown · {len(skipped)} files skipped")
        task(lambda: engine.catalog(query=phrase, limit=100), filled, "Searching local sessions…", generation)

    def show(data, path):
        nonlocal selected_path
        selected_path = Path(path)
        selected.update(data)
        workspace.set(data["cwd"])
        transcript = markdown(data)
        if len(transcript) > 80000:
            transcript = transcript[:80000] + "\n\n[Preview truncated. Export to read the full transcript.]"
        display(transcript)
        status.set(f"{len(data['messages'])} messages · {data['cwd'] or 'Choose a workspace'}")
        export_button.state(["!disabled"])
        for provider, button in migrate_buttons.items():
            same_native = provider == data["source"] and selected_path.suffix.lower() != ".json"
            button.state(["disabled" if same_native else "!disabled"])

    def select(*_):
        nonlocal generation
        selection = tree.selection()
        if not selection or selection[0] not in rows:
            return
        generation += 1
        reset_selection()
        row = rows[selection[0]]
        task(lambda: engine.source(row["path"], row["provider"]), lambda data: show(data, row["path"]),
             "Reading conversation…", generation)

    def open_file():
        nonlocal generation
        path = filedialog.askopenfilename(title="Open a portable JSON or native session")
        if path:
            generation += 1
            tree.selection_remove(*tree.selection())
            reset_selection()
            task(lambda: engine.source(path), lambda data: show(data, path), "Opening conversation…", generation)

    def migrate(provider):
        data = dict(selected)
        cwd = workspace.get()
        def finished(result):
            latest.update(result)
            copy_button.state(["!disabled" if result["resume"] else "disabled"])
            status.set(f"{result['status'].title()} · {provider} · {result['id']}")
            display((result["resume"] or result["resume_hint"]) + "\n\n" + brief(data) + "\n" + "\n".join(result["notes"]))
        task(lambda: engine.migrate(data, provider, cwd or None), finished, "Creating native session…", generation)

    def export():
        from .cli import render
        path = filedialog.asksaveasfilename(defaultextension=".json",
                   filetypes=[("Portable conversation", "*.json"), ("Markdown transcript", "*.md")])
        if path:
            try:
                content = render(selected, "markdown" if path.lower().endswith(".md") else "json")
                engine.export_file(path, content, selected_path, replace=True)
                status.set("Exported " + path)
            except (OSError, ValueError) as exc:
                messagebox.showerror("Export failed", str(exc), parent=win)

    def choose_workspace():
        cwd = filedialog.askdirectory(title="Destination workspace", mustexist=True)
        if cwd:
            workspace.set(cwd)
            status.set("Destination workspace · " + cwd)

    def copy():
        win.clipboard_clear()
        win.clipboard_append(latest["resume"])
        status.set("Resume command copied.")

    ttk.Button(top, text="Search", command=refresh).grid(row=0, column=1, padx=(6, 0))
    ttk.Button(top, text="Open file…", command=open_file).grid(row=0, column=2, padx=(6, 0))
    for provider in PROVIDERS:
        button = ttk.Button(bar, text="→ " + provider.title(), command=lambda n=provider: migrate(n))
        button.pack(side="left", padx=(0, 4))
        migrate_buttons[provider] = button
    ttk.Button(bar, text="Workspace…", command=choose_workspace).pack(side="left")
    export_button = ttk.Button(bar, text="Export…", command=export)
    export_button.pack(side="right")
    copy_button = ttk.Button(bar, text="Copy resume command", command=copy)
    copy_button.pack(side="right", padx=4)
    entry.bind("<Return>", refresh)
    tree.bind("<<TreeviewSelect>>", select)
    win.after_idle(refresh)
    try:
        win.mainloop()
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
