"""Exercise csync against disposable clones and fake interactive CLIs."""

import json
import os
from pathlib import Path
import pty
import shutil
import signal
import subprocess
import tempfile
import time
import unittest

HERE = Path(__file__).parent
CSYNC = Path(os.environ.get("CSYNC_UNDER_TEST", HERE.parent / "tools" / "csync")).resolve()
CRESUME = Path(os.environ.get("CRESUME_UNDER_TEST", shutil.which("cresume") or "cresume")).resolve()
THREAD = "01a1132b-6e92-7cd3-80a3-dd2bac27686d"
OTHER = "01a11303-6602-7770-9a11-6697e91f193b"
STAMP = "2026/11/28/rollout-2026-11-28T17-12-00-"
ROOT = STAMP + THREAD + ".jsonl"
SECOND = STAMP + OTHER + ".jsonl"


class SyncTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
                        GIT_AUTHOR_NAME="Test", GIT_AUTHOR_EMAIL="test@example.invalid",
                        GIT_COMMITTER_NAME="Test", GIT_COMMITTER_EMAIL="test@example.invalid")
        for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
            self.env.pop(name, None)
        self.remote = self.root / "shared.git"
        self.a = self.root / "laptop" / "sessions"
        self.b = self.root / "desktop" / "sessions"
        self.git(self.root, "init", "--bare", "--initial-branch=main", str(self.remote))
        self.git(self.root, "clone", str(self.remote), str(self.a))
        self.write(self.a, ROOT, THREAD)
        self.git(self.a, "add", ".")
        self.git(self.a, "commit", "-m", "seed")
        self.git(self.a, "push", "-u", "origin", "main")
        self.git(self.root, "clone", str(self.remote), str(self.b))
        bin_dir = self.root / "bin"
        bin_dir.mkdir()
        (bin_dir / "cresume").symlink_to(CRESUME)
        (bin_dir / "codex").write_text('#!/usr/bin/env bash\nset -eu\nexec bash -c "$FAKE_BODY" bash "$@"\n')
        (bin_dir / "fzf").write_text('#!/bin/sh\nsed -n "1p"\n')
        for name in ("codex", "fzf"):
            (bin_dir / name).chmod(0o755)
        self.env["PATH"] = str(bin_dir) + os.pathsep + self.env["PATH"]

    def git(self, cwd, *args):
        call = subprocess.run(["git", "-C", str(cwd), *args], env=self.env,
                              capture_output=True, text=True, check=True)
        return call.stdout.strip()

    def write(self, root, name, thread_id, message="seed"):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        records = [
            {"type": "session_meta", "payload": {"id": thread_id, "cwd": str(self.root)}},
            {"type": "event_msg", "payload": {"type": "user_message", "message": message}},
        ]
        path.write_text("\n".join(map(json.dumps, records)) + "\n")
        return path

    def start(self, repo, *args, **env):
        return subprocess.Popen(["bash", str(CSYNC), *args], cwd=self.root,
                                env=dict(self.env, CODEX_HOME=str(repo.parent), **env),
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)

    def finish(self, process):
        output, _ = process.communicate(timeout=10)
        return process.returncode, output

    def sync(self, repo, *args, **env):
        return self.finish(self.start(repo, *args, **env))

    def ok(self, repo, *args, **env):
        code, output = self.sync(repo, *args, **env)
        self.assertEqual(code, 0, output)
        return output

    def expect_background_push(self, repo, tip):
        log = repo / ".git" / "csync-terminal-close.log"
        deadline = time.monotonic() + 5
        while self.git(repo, "rev-parse", "origin/main") == tip and time.monotonic() < deadline:
            time.sleep(.02)
        self.assertNotEqual(self.git(self.remote, "rev-parse", "HEAD"), tip,
                            log.read_text() if log.exists() else "No terminal-close log")
        self.assertTrue(self.git(self.remote, "show", "HEAD:" + ROOT).endswith("{}"))

    def test_resume_selects_real_picker_row_and_pushes_on_exit(self):
        self.ok(self.a, "resume", ROLLOUT=ROOT, THREAD=THREAD,
                FAKE_BODY='[[ "$1" == resume && "$2" == "$THREAD" ]]; '
                          'echo "{}" >> "$CODEX_HOME/sessions/$ROLLOUT"')
        self.ok(self.b, "pull")
        self.assertEqual((self.b / ROOT).read_bytes(), (self.a / ROOT).read_bytes())

    def test_terminal_close_pushes_after_codex_finishes_writing(self):
        ready = self.root / "ready"
        tip = self.git(self.remote, "rev-parse", "HEAD")
        env = dict(self.env, CODEX_HOME=str(self.a.parent), ROLLOUT=ROOT, READY=str(ready),
                   FAKE_BODY='read -r input; [[ "$input" == terminal-input ]]; '
                             'file="$CODEX_HOME/sessions/$ROLLOUT"; '
                             'finish() { printf "}\\n" >> "$file"; exit 129; }; trap finish HUP; '
                             'printf "{" >> "$file"; touch "$READY"; while :; do sleep .02; done')
        pid, terminal = pty.fork()
        if pid == 0:
            os.chdir(self.root)
            os.execvpe("bash", ["bash", str(CSYNC), "codex"], env)
        try:
            os.write(terminal, b"terminal-input\n")
            deadline = time.monotonic() + 5
            while not ready.exists() and time.monotonic() < deadline:
                time.sleep(.02)
            self.assertTrue(ready.exists())
            self.assertEqual(self.git(self.remote, "rev-parse", "HEAD"), tip)
            os.close(terminal)
            terminal = None

            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                exited, status = os.waitpid(pid, os.WNOHANG)
                if exited:
                    pid = None
                    self.assertEqual(os.waitstatus_to_exitcode(status), 129)
                    break
                time.sleep(.02)
            self.assertIsNone(pid, "csync did not exit after the terminal closed")

            self.expect_background_push(self.a, tip)
        finally:
            if terminal is not None:
                os.close(terminal)
            if pid is not None:
                try:
                    os.killpg(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                os.waitpid(pid, 0)

    @unittest.skipUnless(shutil.which("setsid"), "requires a detached session")
    def test_background_push_survives_wrapper_death_and_waits_for_codex(self):
        ready, release = self.root / "ready", self.root / "release"
        tip = self.git(self.remote, "rev-parse", "HEAD")
        active = self.start(self.a, "codex", ROLLOUT=ROOT, READY=str(ready), RELEASE=str(release),
                            FAKE_BODY='file="$CODEX_HOME/sessions/$ROLLOUT"; printf "{" >> "$file"; '
                                      'touch "$READY"; while [[ ! -e "$RELEASE" ]]; do sleep .02; done; '
                                      'printf "}\\n" >> "$file"')
        try:
            deadline = time.monotonic() + 5
            while not ready.exists() and active.poll() is None and time.monotonic() < deadline:
                time.sleep(.02)
            self.assertTrue(ready.exists())
            active.kill()
            active.wait(timeout=5)
            self.assertNotEqual(self.sync(self.a, "push")[0], 0)
            self.assertEqual(self.git(self.remote, "rev-parse", "HEAD"), tip)
        finally:
            release.touch()
            if active.poll() is None:
                active.kill()
            self.finish(active)
        self.expect_background_push(self.a, tip)

    def test_concurrent_sessions_defer_upload_until_the_last_exits(self):
        self.write(self.a, SECOND, OTHER)
        self.ok(self.a, "push")
        tip = self.git(self.remote, "rev-parse", "HEAD")
        ready, release = self.root / "ready", self.root / "release"
        active = self.start(self.a, "codex", ROLLOUT=ROOT, READY=str(ready), RELEASE=str(release),
                            FAKE_BODY='file="$CODEX_HOME/sessions/$ROLLOUT"; printf "{" >> "$file"; '
                                      'touch "$READY"; while [[ ! -e "$RELEASE" ]]; do sleep .02; done; '
                                      'printf "}\\n" >> "$file"')
        try:
            deadline = time.monotonic() + 5
            while not ready.exists() and active.poll() is None and time.monotonic() < deadline:
                time.sleep(.02)
            self.assertTrue(ready.exists())
            self.ok(self.a, "codex", ROLLOUT=SECOND,
                    FAKE_BODY='echo "{}" >> "$CODEX_HOME/sessions/$ROLLOUT"')
            self.assertNotEqual(self.sync(self.a, "pull")[0], 0)
            self.assertNotEqual(self.sync(self.a, "pull", "--stash")[0], 0)
            self.assertEqual(self.git(self.a, "stash", "list"), "")
            self.assertNotEqual(self.sync(self.a, "push")[0], 0)
            self.assertEqual(self.git(self.remote, "rev-parse", "HEAD"), tip)
        finally:
            release.touch()
            code, output = self.finish(active)
        self.assertEqual(code, 0, output)
        self.ok(self.b, "pull")
        for path in (ROOT, SECOND):
            self.assertTrue((self.b / path).read_bytes().endswith(b"{}\n"))

    def test_two_hosts_can_publish_different_threads(self):
        self.write(self.a, STAMP + "11111111-1111-1111-1111-111111111111.jsonl", "11111111-1111-1111-1111-111111111111")
        self.write(self.b, SECOND, OTHER)
        self.ok(self.a, "push")
        self.ok(self.b, "push")
        self.ok(self.a, "pull")
        self.assertEqual(len(list(self.a.rglob("rollout-*.jsonl"))), 3)

    def test_push_retries_when_the_other_host_wins_the_race(self):
        self.write(self.a, STAMP + "11111111-1111-1111-1111-111111111111.jsonl", "11111111-1111-1111-1111-111111111111")
        self.write(self.b, SECOND, OTHER)
        ready, release = self.root / "ready", self.root / "release"
        hook = self.a / ".git/hooks/pre-push"
        hook.write_text('#!/bin/sh\ntouch "$READY"\nwhile [ ! -e "$RELEASE" ]; do sleep .02; done\n')
        hook.chmod(0o755)
        active = self.start(self.a, "push", READY=str(ready), RELEASE=str(release))
        try:
            deadline = time.monotonic() + 5
            while not ready.exists() and active.poll() is None and time.monotonic() < deadline:
                time.sleep(.02)
            self.assertTrue(ready.exists())
            self.ok(self.b, "push")
        finally:
            release.touch()
            code, output = self.finish(active)
        self.assertEqual(code, 0, output)
        self.ok(self.b, "pull")
        self.assertEqual(len(list(self.b.rglob("rollout-*.jsonl"))), 3)

    def test_can_publish_rollout_compression_rename(self):
        before = (self.a / ROOT).read_bytes()
        (self.a / ROOT).rename(self.a / (ROOT + ".zst"))
        self.ok(self.a, "push")
        self.ok(self.b, "pull")
        self.assertFalse((self.b / ROOT).exists())
        self.assertEqual((self.b / (ROOT + ".zst")).read_bytes(), before)

    def test_cross_host_changes_to_one_uuid_under_different_paths_stop(self):
        alt_a = STAMP + THREAD + "_11111111-1111-1111-1111-111111111111.jsonl"
        alt_b = STAMP + THREAD + "_22222222-2222-2222-2222-222222222222.jsonl"
        self.write(self.a, alt_a, THREAD, "laptop history")
        self.write(self.b, alt_b, THREAD, "desktop history")
        self.ok(self.a, "push")
        code, output = self.sync(self.b, "push")
        self.assertNotEqual(code, 0, output)
        self.assertIn("changed differently", output)
        self.assertEqual(self.git(self.b, "status", "--porcelain"), "")
        self.assertIn(alt_b, self.git(self.b, "ls-tree", "-r", "--name-only", "HEAD"))
        self.assertNotIn(alt_b, self.git(self.remote, "ls-tree", "-r", "--name-only", "HEAD"))

    def test_identical_updates_on_both_hosts_can_converge(self):
        self.write(self.a, ROOT, THREAD, "same on both")
        self.write(self.b, ROOT, THREAD, "same on both")
        self.ok(self.a, "push")
        self.ok(self.b, "push")
        self.assertEqual(self.git(self.b, "rev-parse", "HEAD"), self.git(self.remote, "rev-parse", "HEAD"))

    def test_large_already_staged_blob_is_not_committed(self):
        tip = self.git(self.a, "rev-parse", "HEAD")
        path = self.a / SECOND
        with path.open("wb") as stream:
            stream.truncate(96 * 1024 * 1024)
        self.git(self.a, "add", SECOND)
        code, output = self.sync(self.a, "push")
        self.assertNotEqual(code, 0, output)
        self.assertIn("over 95 MiB", output)
        self.assertEqual(self.git(self.a, "rev-parse", "HEAD"), tip)

    def test_unrelated_files_are_never_auto_committed(self):
        (self.a / "private.txt").write_text("unrelated synthetic data")
        self.ok(self.a, "push")
        self.assertNotIn("private.txt", self.git(self.remote, "ls-tree", "-r", "--name-only", "HEAD"))
        self.git(self.a, "add", "private.txt")
        code, output = self.sync(self.a, "push")
        self.assertNotEqual(code, 0, output)
        self.assertIn("unrelated file is staged", output)

    def test_untracked_scratch_file_does_not_block_pulling_rollouts(self):
        (self.b / "scratch.txt").write_text("stay local")
        self.write(self.a, SECOND, OTHER)
        self.ok(self.a, "push")
        self.ok(self.b, "pull")
        self.assertTrue((self.b / SECOND).is_file())
        self.assertEqual((self.b / "scratch.txt").read_text(), "stay local")

    def test_pull_with_stash_preserves_laptop_rollouts_locally(self):
        self.write(self.a, ROOT, THREAD, "laptop edit")
        self.git(self.a, "add", ROOT)
        self.write(self.a, SECOND, OTHER, "laptop-only thread")
        self.git(self.a, "config", "status.showUntrackedFiles", "no")
        scratch = self.a / "scratch.txt"
        scratch.write_text("stay local")
        self.write(self.b, ROOT, THREAD, "desktop edit")
        self.ok(self.b, "push")
        tip = self.git(self.remote, "rev-parse", "HEAD")

        self.ok(self.a, "pull", "--stash")

        self.assertEqual(self.git(self.a, "rev-parse", "HEAD"), tip)
        self.assertEqual(self.git(self.remote, "rev-parse", "HEAD"), tip)
        self.assertEqual((self.a / ROOT).read_bytes(), (self.b / ROOT).read_bytes())
        self.assertFalse((self.a / SECOND).exists())
        self.assertEqual(scratch.read_text(), "stay local")
        self.assertIn("laptop edit", self.git(self.a, "show", f"stash@{{0}}^2:{ROOT}"))
        self.assertIn("laptop-only thread", self.git(self.a, "show", f"stash@{{0}}^3:{SECOND}"))
        stashes = self.git(self.a, "stash", "list")
        self.ok(self.a, "pull", "--stash")
        self.assertEqual(self.git(self.a, "stash", "list"), stashes)

    def test_pull_with_stash_restores_a_locally_deleted_rollout(self):
        self.git(self.a, "rm", ROOT)
        scratch = self.a / "scratch.txt"
        scratch.write_text("stay staged")
        self.git(self.a, "add", scratch.name)
        self.ok(self.a, "pull", "--stash")
        self.assertTrue((self.a / ROOT).is_file())
        self.assertEqual(self.git(self.a, "ls-tree", "stash@{0}^2", ROOT), "")
        self.assertEqual(self.git(self.a, "diff", "--cached", "--name-only"), scratch.name)

    def test_pull_with_stash_stops_if_local_commits_could_be_pushed(self):
        self.write(self.a, SECOND, OTHER)
        self.git(self.a, "add", SECOND)
        self.git(self.a, "commit", "-m", "local only")
        self.write(self.a, ROOT, THREAD, "uncommitted edit")
        tip = self.git(self.a, "rev-parse", "HEAD")
        remote_tip = self.git(self.remote, "rev-parse", "HEAD")

        code, output = self.sync(self.a, "pull", "--stash")

        self.assertNotEqual(code, 0, output)
        self.assertIn("commits absent from origin/main", output)
        self.assertEqual(self.git(self.a, "rev-parse", "HEAD"), tip)
        self.assertEqual(self.git(self.remote, "rev-parse", "HEAD"), remote_tip)
        self.assertIn("uncommitted edit", (self.a / ROOT).read_text())
        self.assertEqual(self.git(self.a, "stash", "list"), "")

    def test_offline_exit_leaves_a_commit_for_retry(self):
        self.git(self.a, "remote", "set-url", "origin", str(self.root / "missing.git"))
        code, output = self.sync(self.a, "codex", ROLLOUT=ROOT,
                                 FAKE_BODY='echo "{}" >> "$CODEX_HOME/sessions/$ROLLOUT"')
        self.assertNotEqual(code, 0, output)
        self.assertEqual(self.git(self.a, "status", "--porcelain"), "")
        self.assertTrue(self.git(self.a, "show", "HEAD:" + ROOT).endswith("{}"))
        self.git(self.a, "remote", "set-url", "origin", str(self.remote))
        self.ok(self.a, "push")
        self.ok(self.b, "pull")
        self.assertEqual((self.b / ROOT).read_bytes(), (self.a / ROOT).read_bytes())


if __name__ == "__main__":
    unittest.main()
