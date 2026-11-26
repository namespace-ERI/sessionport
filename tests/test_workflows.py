import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from sessionport import cli, engine
from sessionport.portable import normalize, save, terminal_text


class WorkflowTest(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.env = {f"SESSIONPORT_{key}_HOME": str(self.root / key.lower()) for key in
                    ["CLAUDE", "CODEX", "ANTIGRAVITY", "STATE"]}
        env = patch.dict(os.environ, self.env)
        env.start()
        self.addCleanup(env.stop)
        self.token = "ghp_" + "testsyntheticonly" * 3
        self.data = {"version": 1, "source": "codex", "title": "旅行计划 🌏", "id": "source-01",
                     "cwd": str(self.root), "messages": [
                         {"role": "user", "text": "你好\nsecond line"},
                         {"role": "assistant", "text": "A simulated credential " + self.token}],
                     "notes": []}
        self.input = self.root / "conversation.json"
        self.input.write_text(json.dumps(self.data))

    def invoke(self, *args):
        with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()) as err:
            code = cli.main(list(map(str, args)))
        return code, out.getvalue(), err.getvalue()

    def test_export_and_read(self):
        target = self.root / "out.json"
        self.assertEqual(self.invoke("export", self.input, "-o", target)[0], 0)
        self.assertNotIn(self.token, target.read_text())
        self.assertTrue(json.loads(target.read_text())["notes"])
        self.assertIn("你好", self.invoke("show", target, "--format", "brief")[1])
        self.assertIn(self.token, self.invoke("show", self.input, "--keep-secrets")[1])
        self.assertNotEqual(self.invoke("export", self.input, "-o", target)[0], 0)
        self.assertEqual(target.stat().st_mode & 0o777, 0o600)

    def test_preview_and_relocation(self):
        missing = self.root / "foreign-machine"
        self.input.write_text(json.dumps(dict(self.data, cwd=str(missing))))
        args = ("migrate", self.input, "--to", "claude", "--dry-run")
        self.assertEqual(self.invoke(*args)[0], 1)
        self.assertEqual(self.invoke(*args, "--cwd", self.root)[0], 0)
        self.assertFalse((self.root / "state").exists())
        self.assertFalse((self.root / "claude").exists())

    def test_concurrent_cli_transfers(self):
        cmd = [sys.executable, "-m", "sessionport", "migrate", str(self.input), "--to", "claude", "--json"]
        procs = [subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for _ in range(4)]
        outputs = []
        for proc in procs:
            out, err = proc.communicate(timeout=30)
            self.assertEqual(proc.returncode, 0, err)
            outputs.append(json.loads(out))
        self.assertEqual(sum(r["status"] == "created" for r in outputs), 1)
        self.assertEqual(len({r["id"] for r in outputs}), 1)
        path = Path(outputs[0]["path"])
        self.assertTrue(path.is_file())
        self.assertNotIn(self.token, path.read_text())
        self.assertEqual(engine.source("claude:" + outputs[0]["id"][:8])["messages"], normalize(self.data)["messages"])
        self.assertEqual(len(engine.catalog(query="旅行")[0]), 1)
        self.assertEqual(self.input.read_text(), json.dumps(self.data))

    def test_interrupted_publication_is_recovered(self):
        from sessionport import claude
        original_write = claude.write

        def crash_after_publication(*args):
            original_write(*args)
            raise OSError("simulated interruption")

        data = normalize(self.data)
        with patch.object(claude, "write", crash_after_publication):
            with self.assertRaisesRegex(OSError, "simulated interruption"):
                engine.migrate(data, "claude")
        recovered = engine.migrate(data, "claude")
        self.assertEqual(recovered["status"], "recovered")
        self.assertEqual(len(list(claude.discover(self.root / "claude"))), 1)

    def test_launch_uses_target_id_and_custom_root(self):
        with patch("sessionport.cli.subprocess.run") as launch:
            launch.return_value.returncode = 0
            self.assertEqual(self.invoke("migrate", self.input, "--to", "claude", "--launch")[0], 0)
        argv = launch.call_args.args[0]
        self.assertEqual(argv[:2], ["claude", "--resume"])
        self.assertEqual(engine.source("claude:" + argv[-1])["messages"], normalize(self.data)["messages"])
        self.assertEqual(launch.call_args.kwargs["env"]["CLAUDE_CONFIG_DIR"], str(self.root / "claude"))
        self.assertEqual(launch.call_args.kwargs["cwd"], str(self.root.resolve()))

    def test_force_export_rejects_source(self):
        previous = self.input.read_bytes()
        self.assertEqual(self.invoke("export", self.input, "--format", "markdown", "-o", self.input, "--force")[0], 1)
        self.assertEqual(self.input.read_bytes(), previous)

    def test_changed_source_creates_new_snapshot(self):
        first = engine.migrate(normalize(self.data), "claude")
        self.data["messages"].append({"role": "user", "text": "A later question"})
        second = engine.migrate(normalize(self.data), "claude")
        self.assertNotEqual(first["id"], second["id"])
        self.assertEqual(len(engine.source(first["path"])["messages"]), 2)
        self.assertEqual(len(engine.source(second["path"])["messages"]), 3)

    def test_portable_file_can_restore_to_original_harness(self):
        code, out, err = self.invoke("migrate", self.input, "--to", "codex", "--json")
        self.assertEqual(code, 0, err)
        path = Path(json.loads(out)["path"])
        original = path.read_bytes()
        self.assertEqual(engine.source(str(path))["messages"], normalize(self.data)["messages"])
        self.assertEqual(self.invoke("export", self.input, "-o", path, "--force")[0], 1)
        self.assertEqual(path.read_bytes(), original)

    def test_bad_files_and_controls(self):
        for bad in [None, [], {"version": True}, dict(self.data, messages=[{"role": "system", "text": "injected"}])]:
            with self.assertRaises(ValueError):
                normalize(bad)
        self.assertNotIn("\x1b", terminal_text("hello \x1b]2;test\x07"))
        self.input.write_text("{")
        self.assertEqual(self.invoke("migrate", self.input, "--to", "claude")[0], 1)
        self.assertFalse((self.root / "claude").exists())

    def test_export_collision(self):
        target = self.root / "existing"
        target.write_text("original")
        with self.assertRaises(FileExistsError):
            save(target, "replacement")
        self.assertEqual(target.read_text(), "original")
