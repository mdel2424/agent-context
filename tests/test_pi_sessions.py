import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

TOOLS = Path(__file__).resolve().parents[1] / "tools"


def load(name, path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, loader))
    loader.exec_module(module)
    return module


psync = load("psync", TOOLS / "psync")
importer = load("codex_to_pi", TOOLS / "codex-to-pi")
picker = load("pi_session_picker", TOOLS / "pi_session_picker.py")


class SyncTests(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(tmp)
        self.enterContext(patch.dict(os.environ, {"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null",
                                                  "GIT_AUTHOR_NAME": "test", "GIT_AUTHOR_EMAIL": "test@example.test",
                                                  "GIT_COMMITTER_NAME": "test", "GIT_COMMITTER_EMAIL": "test@example.test"}))
        remote = self.root / "remote.git"
        subprocess.run(["git", "init", "--bare", "-b", "main", str(remote)], check=True, capture_output=True)
        self.enterContext(patch.object(psync, "private_url", return_value=str(remote)))
        self.a, self.b = (psync.Sync(self.root / name / "sessions") for name in ("a", "b"))
        with contextlib.redirect_stdout(io.StringIO()):
            for repo in (self.a, self.b):
                repo.setup("test/private-pi-sessions")
                repo.verify_repo()

    def session(self, repo, id, marker="fixture", folder="--project--"):
        file = repo.root / folder / f"2026-12-04T12-00-00-123Z_{id}.jsonl"
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(json.dumps(dict(type="session", version=3, id=id, cwd="/project")) + "\n"
                        + json.dumps({"type": "custom", "data": marker}) + "\n")
        return file.relative_to(repo.root)

    def test_push_and_initial_pull_keep_unrelated_local_files(self):
        path = self.session(self.a, "alpha")
        unrelated = self.a.root / "auth.json"
        unrelated.write_text("do not sync")
        beta = self.session(self.b, "beta")
        self.a.push()
        self.b.pull()
        self.assertTrue((self.b.root / path).is_file())
        self.assertTrue((self.b.root / beta).is_file())
        self.assertFalse((self.b.root / unrelated.name).exists())
        self.b.push()
        self.a.pull()
        self.assertTrue((self.a.root / beta).is_file())

    def test_nonoverlap_rebases_same_session_divergence_does_not(self):
        self.session(self.a, "initial")
        self.a.push()
        self.b.pull()
        self.session(self.a, "alpha")
        self.session(self.b, "beta")
        self.a.push()
        self.b.push()
        self.a.pull()
        self.session(self.a, "initial", "first device")
        local = self.session(self.b, "initial", "second device")
        self.a.push()
        with self.assertRaisesRegex(psync.SyncError, "changed on both devices: initial"):
            self.b.push()
        self.assertIn("second device", (self.b.root / local).read_text())
        self.assertIn("first device", self.b.text("show", f"origin/main:{local}"))

    def test_stash_only_transcripts_before_fast_forward(self):
        path = self.session(self.a, "initial")
        self.a.push()
        self.b.pull()
        self.session(self.a, "initial", "incoming")
        self.a.push()
        self.session(self.b, "initial", "local")
        extra = self.session(self.b, "untracked")
        note = self.b.root / "notes.txt"
        note.write_text("leave alone")
        self.b.pull(stash=True)
        self.assertIn("incoming", (self.b.root / path).read_text())
        self.assertFalse((self.b.root / extra).exists())
        self.assertTrue(note.is_file())
        self.assertIn("local", self.b.text("show", f"stash@{{0}}:{path}"))

    def test_terminal_hangup_pushes_after_pi_exits(self):
        path = self.session(self.a, "hangup")
        ready = self.root / "ready"
        fake_pi = self.root / "pi"
        fake_pi.write_text('#!/bin/sh\ntrap "exit 129" HUP\n: > "$READY"\ni=0; while [ "$i" -lt 200 ]; do sleep 0.05; i=$((i + 1)); done\n')
        fake_pi.chmod(0o700)
        with patch.dict(os.environ, {"PATH": f"{self.root}:{os.environ['PATH']}", "READY": str(ready)}):
            pid = os.fork()
            if pid == 0:
                try:
                    os._exit(self.a.launch([]))
                finally:
                    os._exit(1)
        result = None
        try:
            deadline = time.monotonic() + 8
            while not ready.exists() and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertTrue(ready.exists())
            os.kill(pid, signal.SIGHUP)
            while time.monotonic() < deadline:
                waited, status = os.waitpid(pid, os.WNOHANG)
                if waited:
                    result = status
                    break
                time.sleep(0.02)
            self.assertIsNotNone(result)
            self.assertEqual(os.waitstatus_to_exitcode(result), 129)
            self.b.pull()
            self.assertTrue((self.b.root / path).is_file())
            self.assertIn("Sync finished", (self.a.gitdir / "psync-terminal-close.log").read_text())
        finally:
            if result is None:
                with contextlib.suppress(ProcessLookupError):
                    os.kill(pid, signal.SIGTERM)
                os.waitpid(pid, 0)

    def test_rejects_manual_bad_commits_and_pending_index(self):
        path = self.session(self.a, "alpha")
        (self.a.root / path).write_text("not a Pi transcript\n")
        with self.assertRaisesRegex(psync.SyncError, "Not a complete native Pi transcript"):
            self.a.push()
        self.a.git("add", "--", str(path))
        with self.assertRaisesRegex(psync.SyncError, "contains staged paths"):
            self.a.push()
        self.a.git("commit", "-m", "bad manual commit")
        with self.assertRaisesRegex(psync.SyncError, "non-Pi blob"):
            self.a.push()
        self.assertFalse(self.a.rev("origin/main"))

    def test_rejects_non_pi_remote(self):
        (self.a.root / "README.md").write_text("wrong repo")
        self.a.git("add", "README.md")
        self.a.git("commit", "-m", "wrong repo")
        self.a.git("push", "origin", "main")
        with self.assertRaisesRegex(psync.SyncError, "remote contains non-Pi paths"):
            self.b.pull()
        self.assertFalse((self.b.root / "README.md").exists())

    @contextlib.contextmanager
    def fake_picker(self, script):
        picker_file = self.root / "pi_session_picker.py"
        picker_file.write_text(script)
        with contextlib.ExitStack() as stack:
            stack.enter_context(patch.object(psync, "__file__", str(self.root / "psync")))
            stack.enter_context(patch.object(psync.shutil, "which", return_value="/fake/fzf"))
            for stream in (psync.sys.stdin, psync.sys.stdout, psync.sys.stderr):
                stack.enter_context(patch.object(stream, "isatty", return_value=True))
            yield

    def test_resume_pulls_before_picker_and_does_not_hold_writer_lock(self):
        path = self.session(self.a, "picker")
        self.a.push()
        script = f"""
import fcntl, os, sys
from pathlib import Path
root = Path(sys.argv[1])
assert sys.argv[2:] == ['--cwd-only']
selected = root / {str(path)!r}
assert selected.is_file(), 'pull must precede the chooser'
with (root / '.git/psync-active.lock').open('ab') as lock:
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
sys.stdout.buffer.write(os.fsencode(selected))
"""
        with self.fake_picker(script):
            args, prepared = self.b.pick_resume(["--resume", "--cwd-only", "--thinking", "high"])
        self.assertEqual(args, ["--session", str(self.b.root / path), "--thinking", "high"])
        self.assertTrue(prepared)

    def test_resume_cancel_never_launches_pi_or_pushes_sessions(self):
        with self.fake_picker("raise SystemExit(1)\n"), patch.object(self.a, "push") as push:
            self.assertEqual(self.a.launch(["--resume"], picker=True), 0)
            push.assert_not_called()

    def test_resume_native_opt_out_strips_wrapper_flag(self):
        self.assertEqual(self.a.pick_resume(["--resume", "--native", "--offline"]),
                         (["--resume", "--offline"], False))

    def test_manual_sync_refuses_active_wrapper(self):
        with self.a.lock("active", shared=True):
            with self.assertRaises(BlockingIOError):
                with self.a.lock("active", nonblocking=True):
                    self.fail("lock acquired during a session")


class PickerTests(unittest.TestCase):
    def test_name_fallback_last_sent_order_and_control_safety(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            def make(id, cwd, entries):
                directory = root / f"--{id}--"
                directory.mkdir()
                path = directory / f"2026-12-04T12-00-00-123Z_{id}.jsonl"
                header = dict(type="session", version=3, id=id, cwd=cwd, timestamp="2026-12-04T00:00:00Z")
                path.write_text("".join(json.dumps(value) + "\n" for value in [header, *entries]))
                return path

            old = make("old", "/workspace/api", [
                {"type": "message", "timestamp": "2026-12-04T07:00:00Z", "message": {"role": "user", "content": "First prompt"}},
                {"type": "message", "timestamp": "2026-12-04T08:00:00Z", "message": {"role": "user", "content": [
                    {"type": "image", "data": "not for the picker"}, {"type": "text", "text": "Last prompt\nprivate body"},
                ]}},
                {"type": "message", "timestamp": "2026-12-04T10:00:00Z", "message": {"role": "assistant", "content": "Do not put in picker"}},
                {"type": "session_info", "name": "Cleared title"}, {"type": "session_info"},
            ])
            new = make("new", "/workspace/ui", [
                {"type": "session_info", "name": "Earlier title"},
                {"type": "session_info", "name": "東京\x1b[31m\u202e\0 renewed"},
                {"type": "message", "timestamp": "2026-12-04T09:00:00Z", "message": {"role": "user", "content": "Please verify this"}},
            ])
            newest = make("newest", "/other/api", [
                {"type": "message", "timestamp": "2026-12-04T10:00:00Z", "message": {"role": "user", "content": [{"type": "image"}]}},
            ])
            os.utime(old, None)  # A later Git checkout mtime must not outrank the last sent message.
            (new.parent / "not-a-session.jsonl").write_text("{}")
            (new.parent / "linked.jsonl").symlink_to(old)
            sessions = picker.list_sessions(root)
            self.assertEqual([item.path for item in sessions], [newest, old, new])
            self.assertEqual([item.name for item in sessions], ["api", "api", "東京 renewed"])
            self.assertEqual([item.path for item in picker.list_sessions(root, "/workspace/api")], [old])
            widths = picker.table_widths(80)
            rows = list(picker.picker_rows(sessions, picker.timestamp("2026-12-04T11:00:00Z"), widths))
            self.assertTrue(rows[2].startswith("2\t\x1b[1m東京 renewed".encode()))
            self.assertNotIn(b"\x1b[31m", rows[2])
            self.assertNotIn("\u202e".encode(), rows[2])
            self.assertEqual(rows[2].count(b"\0"), 1)
            self.assertNotIn(b"/workspace/ui", rows[2])
            self.assertIn(b"2h ago", rows[2])
            self.assertIn(b"[Image]", rows[0])
            self.assertIn(b"Last prompt", rows[1])
            self.assertIn(b"3h ago", rows[1])
            for hidden in (b"First prompt", b"private body", b"Do not put in picker"):
                self.assertNotIn(hidden, rows[1])
            for row in rows:
                self.assertNotIn(b"\n", row)
                text = picker.ANSI.sub("", row.decode().split("\t", 1)[1].removesuffix("\0"))
                self.assertEqual(sum(map(picker.display_width, text)), sum(widths) + 2 * len(picker.COLUMN_GAP))

    def test_fixed_columns_fit_wide_and_narrow_terminals_with_unicode(self):
        for columns in (30, 50, 80, 120):
            widths = picker.table_widths(columns)
            names = ("a", "東京夜景" * 30, "e\u0301")
            for name in names:
                for message in ("ok", "明日の予定" * 100):
                    row = picker.table_row((name, message, "10m ago"), widths)
                    before_time = row.index("10") if "10" in row else row.index("1…")
                    self.assertEqual(sum(map(picker.display_width, row[:before_time])),
                                     widths[0] + widths[1] + 2 * len(picker.COLUMN_GAP))
                    self.assertLessEqual(sum(map(picker.display_width, row)), columns - 5)


class LaunchTests(unittest.TestCase):
    def test_codex_alias_uses_pi_provider_scope_not_legacy_cli(self):
        self.assertEqual(psync.launch_args("codex", ["--thinking", "high"]),
                         ["--models", "openai-codex/*", "--thinking", "high"])
        self.assertEqual(psync.launch_args("codex", ["--model", "anthropic/example"]),
                         ["--model", "anthropic/example"])
        self.assertEqual(psync.launch_args("resume", ["--offline"]), ["--resume", "--offline"])
        self.assertEqual(psync.launch_args("pi", []), [])


class PrivacyTests(unittest.TestCase):
    def test_declines_public_repo_and_renamed_target(self):
        for visibility, name in [("public", "test/pi"), ("private", "test/different")]:
            with patch.object(psync.subprocess, "run", return_value=subprocess.CompletedProcess(
                [], 0, json.dumps({"visibility": visibility, "full_name": name})
            )):
                with self.assertRaises(psync.SyncError):
                    psync.private_url("test/pi")


class ImportTests(unittest.TestCase):
    def test_visible_only_and_pi_can_resume(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            source = work / "rollout-fixture.jsonl"
            events = [
                ("session_meta", {"cwd": str(work), "creator_account_id": "private-account-id"}),
                ("response_item", {"type": "message", "role": "user", "content": [{"text": "<environment_context>hidden</environment_context>"}]}),
                ("event_msg", {"type": "item_completed", "item": {"type": "UserMessage", "content": [{"type": "text", "text": "Visible prompt"}]}}),
                ("response_item", {"type": "custom_tool_call_output", "output": "hidden tool output"}),
                ("event_msg", {"type": "item_completed", "item": {"type": "AgentMessage", "content": [{"type": "text", "text": "Visible reply"}]}}),
            ]
            source.write_text("".join(json.dumps(dict(type=kind, payload=p)) + "\n" for kind, p in events))
            original = source.read_bytes()
            if shutil.which("zstd"):
                compressed = work / (source.name + ".zst")
                with compressed.open("wb") as stream:
                    subprocess.run(["zstd", "-cq", str(source)], stdout=stream, check=True)
                self.assertEqual(importer.read_rollout(source, 24), importer.read_rollout(compressed, 24))
            dest = importer.import_rollout(source, work / "agent", None, 24, "Test import")
            content = dest.read_text()
            self.assertEqual(source.read_bytes(), original)
            self.assertEqual(dest.stat().st_mode & 0o777, 0o600)
            self.assertIn("Visible prompt", content)
            self.assertIn("Visible reply", content)
            self.assertNotIn("private-account-id", content)
            self.assertNotIn("hidden", content)
            if shutil.which("pi"):
                result = subprocess.run(
                    ["pi", "--offline", "--agent-dir", str(work / "agent"), "--no-extensions",
                     "--no-approve", "--mode", "rpc", "--session", str(dest)],
                    input='{"id":"import","type":"get_messages"}\n', text=True, check=True,
                    capture_output=True, timeout=20,
                )
                messages = next(json.loads(line) for line in result.stdout.splitlines()
                                if json.loads(line).get("id") == "import")
                self.assertTrue(messages["success"])
                self.assertIn("Visible prompt", json.dumps(messages["data"]))
                self.assertIn("Visible reply", json.dumps(messages["data"]))


if __name__ == "__main__":
    unittest.main()
