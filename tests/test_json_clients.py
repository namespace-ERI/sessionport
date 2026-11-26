import json
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
import uuid
from contextlib import closing
from pathlib import Path

from sessionport import claude, codex


def msg(role, text):
    return {"role": role, "text": text}


def rollout(kind, **payload):
    return {"type": kind, "payload": payload}


def fixture(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")


class JsonClients(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.sid = str(uuid.uuid4())
        self.data = {"cwd": str(self.root), "title": "A named conversation", "messages": [
            msg("assistant", "Before"), msg("user", "1\n2\n"), msg("user", "👩‍💻"),
            msg("assistant", ""), msg("assistant", "  last  ")]}

    def test_roundtrip_and_discovery(self):
        for adapter in (codex, claude):
            with self.subTest(adapter=adapter.__name__):
                destination = self.root / adapter.__name__
                path = adapter.write(destination, self.data, self.sid)
                parsed = adapter.read(path)
                self.assertEqual(parsed["id"], self.sid)
                self.assertEqual(parsed["title"], self.data["title"])
                self.assertEqual(parsed["messages"], self.data["messages"])
                self.assertEqual(list(adapter.discover(destination)), [path])
                self.assertEqual(path.stat().st_mode & 0o077, 0)

    def test_codex_display_precedence_and_loss_reporting(self):
        path = self.root / "rollout-example.jsonl"
        fixture(path, [
            rollout("session_meta", id=self.sid, cwd=str(self.root)),
            rollout("response_item", type="message", role="developer", content="NATIVE_INTERNAL_TOKEN"),
            rollout("response_item", type="message", role="user", content="injected"),
            rollout("response_item", type="message", role="user", content="input"),
            rollout("event_msg", type="user_message", message="input", images=["data:omit"]),
            rollout("event_msg", type="item_completed", item={"type": "UserMessage", "content": [
                {"type": "text", "text": "input"}, {"type": "image", "url": "NATIVE_INTERNAL_TOKEN"}]}),
            rollout("response_item", type="reasoning", encrypted_content="NATIVE_INTERNAL_TOKEN"),
            rollout("response_item", type="function_call", name="check", arguments="NATIVE_INTERNAL_TOKEN"),
            rollout("response_item", type="function_call_output", output="ok"),
            rollout("response_item", type="message", role="assistant", content="done"),
            rollout("event_msg", type="item_completed", item={"type": "AgentMessage",
                                                             "content": [{"type": "Text", "text": "done"}]}),
            rollout("event_msg", type="task_started"),
            rollout("response_item", type="message", role="user",
                    content=[{"type": "input_text", "text": "again"}, {"type": "input_image"}]),
        ])
        result = codex.read(path)
        self.assertEqual(result["messages"], [msg("user", "input"), msg("assistant", "[Historical tool call: check]"),
                                              msg("assistant", "[Historical tool result]\nok"),
                                              msg("assistant", "done"), msg("user", "again")])
        self.assertIn("1 image blocks omitted", result["notes"])
        self.assertIn("1 input_image blocks omitted", result["notes"])
        self.assertNotIn("NATIVE_INTERNAL_TOKEN", json.dumps(result))

    def test_claude_active_ancestry_and_mixed_blocks(self):
        path = self.root / (self.sid + ".jsonl")

        def row(uid, parent, role, content, **extra):
            return dict(type=role, parentUuid=parent, uuid=uid, sessionId=self.sid,
                        cwd=str(self.root), message={"role": role, "content": content}, **extra)

        fixture(path, [
            row("u", None, "user", "question"),
            row("a", "u", "assistant", "discarded"),
            row("s", "u", "assistant", "subagent", isSidechain=True),
            row("b", "u", "assistant", [{"type": "thinking", "thinking": "hidden"},
                                       {"type": "text", "text": "checking"},
                                       {"type": "tool_use", "name": "read", "input": {"path": "hidden"}}]),
            row("r", "b", "user", [{"type": "tool_result", "content": [
                {"type": "image", "data": "hidden"}, {"type": "text", "text": "42"}]}]),
            row("m", "r", "user", "injected", isMeta=True),
            row("z", "m", "assistant", "done"),
            {"type": "custom-title", "customTitle": "Saved", "sessionId": self.sid}])
        result = claude.read(path)
        self.assertEqual(result["messages"], [msg("user", "question"), msg("assistant", "checking"),
                                              msg("assistant", "[Historical tool call: read]"),
                                              msg("assistant", "[Historical tool result]\n42"),
                                              msg("assistant", "done")])
        self.assertIn("1 off-branch messages omitted", result["notes"])
        self.assertIn("1 sidechain records omitted", result["notes"])
        self.assertIn("1 image blocks omitted", result["notes"])
        self.assertNotIn("hidden", json.dumps(result))
        self.assertEqual(result["title"], "Saved")

    def test_claude_compaction_parent(self):
        path = self.root / (self.sid + ".jsonl")
        fixture(path, [
            {"type": "user", "uuid": "first", "parentUuid": None, "message": {"content": "original"}},
            {"type": "system", "subtype": "compact_boundary", "uuid": "boundary",
             "parentUuid": None, "logicalParentUuid": "first"},
            {"type": "user", "uuid": "summary", "parentUuid": "boundary", "isCompactSummary": True,
             "message": {"content": "summary of work"}},
            {"type": "assistant", "uuid": "last", "parentUuid": "summary", "message": {"content": "done"}}])
        messages = claude.read(path)["messages"]
        self.assertEqual(messages, [msg("user", "original"),
                                    msg("assistant", "[Historical compaction summary]\nsummary of work"),
                                    msg("assistant", "done")])

    def test_private_uuid_no_clobber(self):
        path = claude.write(self.root, self.data, self.sid)
        before = path.read_bytes()
        with self.assertRaises(FileExistsError):
            claude.write(self.root, self.data, self.sid)
        self.assertEqual(path.read_bytes(), before)
        with self.assertRaises(ValueError):
            codex.write(self.root, self.data, "../escape")

    def test_index_and_recovery(self):
        db_path = self.root / "state_5.sqlite"
        with closing(sqlite3.connect(db_path)) as db:
            db.execute("CREATE TABLE threads(id TEXT PRIMARY KEY, rollout_path TEXT, model_provider TEXT)")
        (self.root / "config.toml").write_text('model_provider = "loopback"\n')
        path = codex.write(self.root, self.data, self.sid)
        with closing(sqlite3.connect(db_path)) as db, db:
            self.assertEqual(db.execute("SELECT * FROM threads").fetchone(), (self.sid, str(path), "loopback"))
            db.execute("DELETE FROM threads")
        codex.recover(self.root, path, self.data, self.sid)
        codex.recover(self.root, path, self.data, self.sid)
        self.assertEqual(list(codex.discover(self.root)), [path])
        with closing(sqlite3.connect(db_path)) as db, db:
            db.execute("UPDATE threads SET rollout_path='different.jsonl'")
        with self.assertRaisesRegex(ValueError, "another Codex rollout"):
            codex.recover(self.root, path, self.data, self.sid)

    def test_legacy_flat_rollout(self):
        path = self.root / ("rollout-" + self.sid + ".jsonl")
        fixture(path, [{"id": self.sid, "timestamp": "2025-08-02T12:00:00Z", "instructions": "private"},
                       {"record_type": "state"}, {"type": "message", "role": "user", "content": "one"},
                       {"type": "message", "role": "assistant", "channel": "analysis", "content": "hidden"},
                       {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "two"}]}])
        parsed = codex.read(path)
        self.assertEqual(parsed["messages"], [msg("user", "one"), msg("assistant", "two")])
        self.assertEqual(parsed["cwd"], "")
        self.assertIn("1 reasoning records omitted", parsed["notes"])

    def test_legacy_titles_and_rollback(self):
        path = self.root / "archived_sessions" / ("rollout-" + self.sid + ".jsonl")
        fixture(path, [rollout("session_meta", id=self.sid),
                       rollout("event_msg", type="user_message", message="kept"),
                       rollout("event_msg", type="user_message", message="removed"),
                       rollout("event_msg", type="thread_rolled_back", num_turns=1)])
        fixture(self.root / "session_index.jsonl", [{"id": self.sid, "thread_name": "older"},
                                                    {"id": self.sid, "thread_name": "newer"}])
        result = codex.read(path)
        self.assertEqual(result["title"], "newer")
        self.assertEqual(result["messages"], [msg("user", "kept")])

    @unittest.skipUnless(shutil.which("zstd"), "zstd CLI required to build fixture")
    def test_compressed_archive(self):
        source = codex.write(self.root, self.data, self.sid)
        compressed = self.root / "archived_sessions" / (source.name + ".zst")
        compressed.parent.mkdir()
        subprocess.run(["zstd", "-q", str(source), "-o", str(compressed)], check=True)
        self.assertIn(compressed, list(codex.discover(self.root)))
        self.assertEqual(codex.read(compressed)["messages"], self.data["messages"])

    def test_claude_project_slug_matches_utf16(self):
        self.assertEqual(claude.project_slug("/tmp/工作 😃"), "-tmp------")
        self.assertEqual(claude.project_slug("/" + "a" * 201), "-" + "a" * 199 + "-85qkr6")


if __name__ == "__main__":
    unittest.main()
