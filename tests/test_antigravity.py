from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase
from uuid import uuid4

from sessionport import antigravity
from sessionport.agy_wire import field, fields


class AntigravityStoreTest(TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.cwd = Path(self.temp.name) / "a #project 中文"
        self.cwd.mkdir()
        self.root = Path(self.temp.name) / "store"
        self.id = str(uuid4())
        self.messages = [
            {"role": "user", "text": "first line\n你好 🐙"},
            {"role": "assistant", "text": "answer with \t spacing\n"},
            {"role": "user", "text": ""},
        ]

    def write(self):
        return antigravity.write(self.root, {"cwd": str(self.cwd), "messages": self.messages}, self.id)

    def test_standalone_native_database(self):
        path = self.write()
        self.assertEqual(list(antigravity.discover(self.root)), [path])
        self.assertEqual(path.stat().st_mode & 0o077, 0)
        self.assertEqual(antigravity.read(path), {
            "source": "antigravity", "version": 1, "title": "first line", "id": self.id,
            "cwd": str(self.cwd), "messages": self.messages, "notes": [],
        })
        with closing(sqlite3.connect(path)) as db:
            # agy otherwise silently starts a new, empty session.
            self.assertEqual(db.execute("PRAGMA user_version").fetchone(), (1,))
        before = path.read_bytes()
        with self.assertRaises(FileExistsError):
            self.write()
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(list(self.root.iterdir()), [self.root / "conversations"])

    def test_native_payloads_and_uncommitted_wal(self):
        path = self.write()
        with closing(sqlite3.connect(path)) as db:
            db.execute("PRAGMA journal_mode=WAL")
            # Observed native user and planner fields. Native duplicates visible
            # text and includes private or runtime fields in the same envelope.
            native_user = field(19, field(2, "new input") + field(3, field(1, "new input")))
            planner = field(1, "new reply") + field(3, "private") + field(8, "new reply")
            for idx, kind, payload in [(3, 14, native_user), (4, 15, field(20, planner)), (5, 101, b"")]:
                db.execute("INSERT INTO steps(idx,step_type,status,step_payload) VALUES (?,?,3,?)",
                           (idx, kind, field(1, kind) + field(4, 3) + payload))
            db.commit()
            db.execute("DELETE FROM steps")
            exported = antigravity.read(path)
            self.assertEqual(exported["messages"], self.messages + [
                {"role": "user", "text": "new input"}, {"role": "assistant", "text": "new reply"},
            ])
            self.assertEqual(len(exported["notes"]), 2)
            self.assertNotIn("private", repr(exported))

    def test_renamed_title_and_corrupt_step(self):
        path = self.write()
        with closing(sqlite3.connect(self.root / "conversation_summaries.db")) as index, index:
            index.execute("CREATE TABLE conversation_summaries(conversation_id TEXT, title TEXT)")
            index.execute("INSERT INTO conversation_summaries VALUES(?, ?)", (self.id, "Custom name"))
        self.assertEqual(antigravity.read(path)["title"], "Custom name")
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("UPDATE steps SET step_format=7 WHERE idx=0")
        with self.assertRaisesRegex(ValueError, "encoding"):
            antigravity.read(path)

    def test_truncated_wire_fields(self):
        for payload in (b"\x0a\x05abc", b"\x80", b"\x00\x01", b"\x09\x01"):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                list(fields(payload))
