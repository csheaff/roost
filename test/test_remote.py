"""Real Git/tmux lifecycle tests. Isolated sockets; no API calls or user config."""
import ast
import base64
import concurrent.futures
import contextlib
import datetime
import errno
import fcntl
import http.server
import importlib.util
import hashlib
import io
import itertools
import html
import json
import os
import re
import select
import shlex
import shutil
import signal
import stat
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import types
import unittest
import unittest.mock
import uuid
from unittest.mock import patch

SOURCE = Path(__file__).resolve().parents[1] / "scripts/roost_remote.py"
spec = importlib.util.spec_from_file_location("roost_remote", SOURCE)
roost = importlib.util.module_from_spec(spec)
spec.loader.exec_module(roost)
FAKE = Path(__file__).with_name("fake_claude.py")
FAKE_AGENT = Path(__file__).with_name("fake_agent.py")


def claude_folder(directory):
    """Claude Code's folder name for a short DIRECTORY, by its own rule."""
    return re.sub(r"[^a-zA-Z0-9]", "-", os.path.realpath(directory))


def tmux_socket_path(name):
    """Where tmux keeps socket NAME. tmux leaves the file after its server exits."""
    return Path(os.environ.get("TMUX_TMPDIR") or "/tmp") / ("tmux-%d" % os.getuid()) / name


class Lifecycle(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="roost test ' $ ")
        self.root = Path(self.temp.name)
        self.repo = self.root / "repo with spaces"
        self.repo.mkdir()
        self.state = self.root / "state"
        self.socket = "roost-test-" + uuid.uuid4().hex[:12]
        self.git("init", "-b", "main")
        self.git("config", "user.name", "Roost Test")
        self.git("config", "user.email", "roost@example.invalid")
        self.git("config", "commit.gpgsign", "false")
        (self.repo / "hello").write_text("base\n")
        self.git("add", ".")
        self.git("commit", "-m", "base")

    def tearDown(self):
        roost.tmux(self.socket, "kill-server", check=False)
        tmux_socket_path(self.socket).unlink(missing_ok=True)
        try:
            self.temp.cleanup()
        except OSError:
            # A hook the agent ran as tmux killed it may still be noting
            # its event, as in the history.
            time.sleep(0.5)
            shutil.rmtree(self.temp.name, ignore_errors=True)

    def git(self, *args, cwd=None):
        return roost.git(cwd or self.repo, *args).stdout.strip()

    def request(self, action, **args):
        return roost.rpc(dict(root=str(self.state), action=action, **args))

    def create(self, **args):
        # As Emacs asks: with none made ahead, the runner makes the worktree.
        args.setdefault("worktreeInTerminal", True)
        reply = self.request("create", directory=args.pop("directory", str(self.repo)), name=args.pop("name", "task"),
                             socket=self.socket, command=args.pop("command", [sys.executable, str(FAKE)]), **args)
        self.assertTrue(reply["ok"], reply)
        task = reply["result"]
        self.wait(task, "ready")
        return task

    def pane_directory(self, pane, want):
        """The directory tmux says PANE's program is in, once it is WANT.
        tmux starts a pane's program and reports where that is: right after
        the pane is made, it can still be where tmux's server is."""
        want = Path(want).resolve()
        deadline = time.monotonic() + 8
        while True:
            said = roost.tmux(self.socket, "display-message", "-p", "-t", pane,
                              "#{pane_current_path}").stdout.strip()
            if Path(said).resolve() == want or time.monotonic() > deadline:
                return Path(said).resolve()
            time.sleep(0.05)

    def wait_for_pane_exit(self, task):
        """The runner records a final status just before its pane's process
        exits, so act on the pane only once tmux shows it dead or gone."""
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            pane = (roost.pane_inventory(self.socket) or {}).get(task["paneId"])
            if pane is None or pane["dead"]:
                return
            time.sleep(0.05)
        self.fail("the agent's pane is still running")

    def wait(self, task, status, event=None, seconds=8):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            record = roost.Store(str(self.state)).read(task["id"])
            if record["status"] == status and (event is None or record.get("lastEvent") == event):
                return record
            time.sleep(.04)
        self.fail("Expected %s; got %s" % (status, record))

    def test_create_hooks_stop_resume_and_retire(self):
        task = self.create(name="fix parser ' $()")
        record = self.wait(task, "ready")
        self.assertTrue(record["claudeSession"])
        self.assertEqual(record["baseCommit"], self.git("rev-parse", "HEAD"))
        self.assertNotEqual(task["worktree"], str(self.repo))
        self.assertTrue(self.request("inspect", id=task["id"])["ok"])
        self.assertTrue(self.request("stop", id=task["id"])["ok"])
        self.assertTrue(Path(task["worktree"]).exists())
        self.assertTrue(self.request("resume", id=task["id"])["ok"])
        resumed = self.wait(task, "ready")
        self.assertEqual(resumed["claudeSession"], record["claudeSession"])
        self.assertNotEqual(resumed["runId"], record["runId"])
        self.assertTrue(self.request("retire", id=task["id"])["ok"])
        self.assertFalse(Path(task["worktree"]).exists())
        self.assertEqual(self.request("list")["result"], [])

    def timed_steps(self, task):
        return [entry["step"] for entry in roost.History(self.state / "timings").read(0) if entry["id"] == task["id"]]

    def test_each_step_of_starting_and_finishing_a_task_is_timed(self):
        task = self.create(setup="true")
        # Once its agent is up, its launch is no longer recorded.
        self.assertNotIn("launched", self.wait(task, "ready"))
        self.assertTrue(self.request("retire", id=task["id"])["ok"])
        steps = self.timed_steps(task)
        for step in ("create.prepare", "create.worktree", "create.spawn", "create.reply", "create.setup",
                     "create.agent", "create.total", "retire.forge", "retire.checks", "retire.stop",
                     "retire.remove", "retire.branch", "retire.reply"):
            self.assertEqual(steps.count(step), 1, (step, steps))
        # No step that didn't run: it has no teardown command, nor submodules.
        self.assertFalse({"create.submodules", "create.copy", "retire.teardown", "retire.merge"} & set(steps))
        report = roost.timings_report(str(self.state))
        self.assertIn("for the last 1 task timed", report)
        # A creation refused before its worktree is made has no steps.
        refused = self.request("create", directory=str(self.repo), name="task", socket=self.socket,
                               command=[sys.executable, str(FAKE)], base="no-such-branch")
        self.assertFalse(refused["ok"])
        self.assertIn("for the last 1 task timed", roost.timings_report(str(self.state)))
        self.assertLess(report.index("create.reply"), report.index("retire.reply"))

    def test_a_merge_and_its_teardown_are_timed(self):
        task = self.create()
        (Path(task["worktree"]) / "new").write_text("x\n")
        self.git("add", "new", cwd=task["worktree"])
        self.git("commit", "-m", "new", cwd=task["worktree"])
        self.assertTrue(self.request("merge", id=task["id"], teardown="true")["ok"])
        steps = self.timed_steps(task)
        for step in ("merge.merge", "merge.teardown", "merge.remove", "merge.reply"):
            self.assertIn(step, steps)
        # A teardown command that fails isn't timed.
        other = self.create(name="other")
        self.assertTrue(self.request("retire", id=other["id"], teardown="exit 3")["ok"])
        self.assertNotIn("retire.teardown", self.timed_steps(other))

    def test_a_resumed_or_discarded_task_is_timed_as_that(self):
        task = self.create()
        self.assertTrue(self.request("stop", id=task["id"])["ok"])
        self.assertTrue(self.request("resume", id=task["id"])["ok"])
        self.wait(task, "ready")
        losses = self.request("discard", id=task["id"], dryRun=True)
        self.assertTrue(losses["ok"], losses)
        self.assertTrue(self.request("discard", id=task["id"], expect=losses["result"]["discard"]["commit"],
                                     told=losses["result"]["discard"])["ok"])
        steps = self.timed_steps(task)
        for step in ("resume.spawn", "resume.agent", "resume.reply", "discard.checks", "discard.remove"):
            self.assertIn(step, steps)
        # Its dry run is no discard.
        self.assertEqual(steps.count("discard.reply"), 1)
        # Started anew is no new task.
        self.assertEqual(steps.count("create.total"), 1)
        self.assertNotIn("resume.total", steps)

    def trash(self):
        return sorted((self.state / "trash").iterdir()) if (self.state / "trash").is_dir() else []

    def ready_worktrees(self):
        """The paths of the worktrees made ahead that are ready."""
        return [mark.with_suffix("") for mark, said in roost.ready_marks(roost.Store(str(self.state)))
                if said.get("ready") is True]

    def tend(self, keep=True):
        head = self.git("rev-parse", "HEAD")
        roost.tend_ready(roost.Store(str(self.state)), str(self.repo.resolve()), head, keep)

    def listed_worktrees(self):
        return [str(Path(line.split(" ", 1)[1]).resolve())
                for line in self.git("worktree", "list", "--porcelain").splitlines() if line.startswith("worktree ")]

    def test_a_task_starts_from_a_worktree_made_ahead_on_its_own_branch(self):
        self.tend()
        [ready] = self.ready_worktrees()
        self.assertTrue((ready / "hello").is_file())
        # Since it was made, the branch moved on.
        (self.repo / "hello").write_text("moved on\n")
        (self.repo / "new").write_text("new\n")
        self.git("add", ".")
        self.git("commit", "-m", "moved on")
        task = self.create(ready=True)
        worktree = Path(task["worktree"])
        self.assertFalse(os.path.lexists(ready))
        self.assertEqual(self.ready_worktrees(), [])
        self.assertEqual(self.git("rev-parse", "--abbrev-ref", "HEAD", cwd=worktree), task["branch"])
        self.assertEqual(self.git("rev-parse", "HEAD", cwd=worktree), self.git("rev-parse", "HEAD"))
        self.assertEqual((worktree / "hello").read_text(), "moved on\n")
        self.assertEqual(self.git("status", "--porcelain", cwd=worktree), "")
        self.assertNotIn(str(ready.resolve()), self.listed_worktrees())
        # It tracks nothing, as `git worktree add` would leave it.
        self.assertEqual(roost.git(self.repo, "config", "--get", "branch.%s.merge" % task["branch"],
                                   check=False).stdout, "")
        steps = [entry["step"] for entry in roost.History(self.state / "timings").read(0) if entry["id"] == task["id"]]
        self.assertIn("create.ready", steps)
        self.assertNotIn("create.worktree", steps)
        # And retires as any task does.
        self.assertTrue(self.request("retire", id=task["id"])["ok"])
        self.assertFalse(os.path.lexists(worktree))
        self.assertNotIn(str(worktree.resolve()), self.listed_worktrees())

    def test_a_task_from_one_made_ahead_keeps_none_of_its_past_commits(self):
        self.tend()
        old = self.git("rev-parse", "HEAD")
        # Main rewritten since: its old commit is on no branch now.
        (self.repo / "hello").write_text("amended\n")
        self.git("commit", "-qa", "--amend", "-m", "amended")
        self.tend()
        task = self.create(ready=True)
        gitdir = Path(self.git("rev-parse", "--absolute-git-dir", cwd=Path(task["worktree"])))
        # Neither as an entry nor as the one before it, which `gone_head_log` reads.
        self.assertNotIn(old, (gitdir / "logs" / "HEAD").read_text())
        told = self.request("discard", id=task["id"], dryRun=True)
        self.assertTrue(told["ok"], told)
        self.assertNotIn(old, json.dumps(told["result"]))

    def test_a_mark_that_cant_be_written_leaves_the_task_to_git(self):
        self.tend()
        [ready] = self.ready_worktrees()
        real = roost.atomic_json
        def full(path, data):
            if Path(path).parent.name == "ready":
                raise OSError(28, "No space left on device")
            real(path, data)
        with patch.object(roost, "atomic_json", full):
            task = self.create(ready=True)
        self.assertEqual(self.git("rev-parse", "--abbrev-ref", "HEAD", cwd=Path(task["worktree"])), task["branch"])
        self.assertEqual(self.ready_worktrees(), [ready])
        self.assertEqual([branch for branch in self.git("branch", "--format=%(refname:short)").split()
                          if branch.startswith("roost/")], [task["branch"]])

    def test_a_task_not_asked_to_starts_as_before_and_leaves_the_one_made_ahead(self):
        self.tend()
        [ready] = self.ready_worktrees()
        task = self.create()
        self.assertEqual(self.ready_worktrees(), [ready])
        steps = [entry["step"] for entry in roost.History(self.state / "timings").read(0) if entry["id"] == task["id"]]
        self.assertIn("create.worktree", steps)

    def test_an_ignored_file_in_one_made_ahead_keeps_it_from_being_taken(self):
        self.tend()
        [ready] = self.ready_worktrees()
        (self.repo / ".git" / "info" / "exclude").write_text(".env\n")
        (ready / ".env").write_text("SECRET=someone's\n")
        task = self.create(ready=True)
        self.assertFalse((Path(task["worktree"]) / ".env").exists())

    def test_what_the_tasks_own_hook_writes_is_kept_and_its_failure_said(self):
        self.tend()
        hook = self.repo / ".git" / "hooks" / "post-checkout"
        hook.write_text("#!/bin/sh\necho made > generated\n")
        hook.chmod(0o755)
        task = self.create(ready=True)
        self.assertEqual((Path(task["worktree"]) / "generated").read_text(), "made\n")
        steps = [entry["step"] for entry in roost.History(self.state / "timings").read(0) if entry["id"] == task["id"]]
        self.assertIn("create.ready", steps)
        # Failing, it fails the task as for a new worktree, its files kept.
        hook.unlink()
        self.tend()
        log = self.root / "hook.log"
        hook.write_text("#!/bin/sh\necho ran >> %s\necho made > generated\nexit 3\n" % shlex.quote(str(log)))
        hook.chmod(0o755)
        reply = self.request("create", directory=str(self.repo), name="failing", socket=self.socket,
                             command=[sys.executable, str(FAKE)], ready=True)
        self.assertFalse(reply["ok"], reply)
        self.assertIn("post-checkout hook failed", reply["error"])
        [failed] = [task for task in self.request("list")["result"] if task["name"] == "failing"]
        self.assertEqual(failed["status"], "failed")
        self.assertTrue((Path(failed["worktree"]) / "generated").is_file())
        # Once: not again in a worktree Git makes after.
        self.assertEqual(log.read_text(), "ran\n")

    def test_reading_one_made_ahead_runs_no_program_its_config_names(self):
        calls = []
        real = roost.execute
        with patch.object(roost, "execute", lambda argv, **kw: calls.append(argv) or real(argv, **kw)):
            self.tend()
            self.create(ready=True)
        statuses = [argv for argv in calls if argv[0] == "git" and "status" in argv]
        self.assertTrue(statuses)
        for argv in statuses:
            self.assertIn("core.fsmonitor=false", argv)

    def test_a_take_cut_short_keeps_what_the_hook_wrote_and_nothing_else(self):
        store = roost.Store(str(self.state))
        repo = str(self.repo.resolve())
        head = self.git("rev-parse", "HEAD")
        for checked_out in (False, True):
            with self.subTest(checked_out=checked_out):
                self.tend()
                worktree = self.state / "worktrees" / "x" / ("cut-%d" % checked_out)
                worktree.parent.mkdir(parents=True, exist_ok=True)
                task = dict(id=uuid.uuid4().hex[:16], repo=repo, worktree=str(worktree),
                            branch="roost/cut-%d" % checked_out, baseCommit=head)
                self.assertTrue(roost.take_ready(store, repo, worktree))
                self.git("worktree", "lock", "--reason", roost.TAKING, str(worktree))
                if checked_out:
                    # Killed as its hook ran, which had written a file.
                    self.git("checkout", "-q", "-b", task["branch"], head, cwd=worktree)
                    (worktree / "generated").write_text("the hook's\n")
                roost.undo_creation(store, task)
                if checked_out:
                    self.assertEqual((worktree / "generated").read_text(), "the hook's\n")
                    self.assertEqual(store.read(task["id"])["status"], "failed")
                else:
                    self.assertFalse(os.path.lexists(worktree))
                    self.assertNotIn(str(worktree.resolve()), self.listed_worktrees())

    def test_a_hook_that_fails_writing_nothing_leaves_nothing(self):
        self.tend()
        hook = self.repo / ".git" / "hooks" / "post-checkout"
        hook.write_text("#!/bin/sh\nexit 3\n")
        hook.chmod(0o755)
        reply = self.request("create", directory=str(self.repo), name="failing", socket=self.socket,
                             command=[sys.executable, str(FAKE)], ready=True)
        self.assertFalse(reply["ok"], reply)
        self.assertEqual(self.request("list")["result"], [])
        self.assertEqual(self.listed_worktrees(), [str(self.repo.resolve())])

    def test_turning_it_off_replaces_a_wish_to_keep_one_not_yet_made(self):
        store = roost.Store(str(self.state))
        repo = str(self.repo.resolve())
        head = self.git("rev-parse", "HEAD")
        with (self.state / "ready").mkdir(parents=True) or (self.state / "ready" / ".tending").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            roost.want_ready(store, repo, head, keep=True)
            with patch.object(roost, "in_background", lambda work: None):
                roost.tend_ready_later(str(self.state), repo, head, keep=False)
            [wish] = (self.state / "ready").glob("*.want")
            self.assertIs(json.loads(wish.read_text())["keep"], False)

    def test_a_wish_made_while_a_run_tends_is_carried_out(self):
        store = roost.Store(str(self.state))
        repo = str(self.repo.resolve())
        self.tend()
        [ready] = self.ready_worktrees()
        tending = self.state / "ready" / ".tending"
        with tending.open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            # Turned off as another run is busy: it returns at once.
            roost.tend_ready(store, repo, self.git("rev-parse", "HEAD"), keep=False)
            self.assertEqual(self.ready_worktrees(), [ready])
        # And the next run carries it out.
        roost.tend_wanted(store)
        self.assertEqual(self.ready_worktrees(), [])
        self.assertEqual(list((self.state / "ready").glob("*.want")), [])

    def test_tending_moves_the_one_made_ahead_to_the_new_commit_and_keeps_one(self):
        self.tend()
        [ready] = self.ready_worktrees()
        (self.repo / "hello").write_text("moved on\n")
        self.git("commit", "-qam", "moved on")
        self.tend()
        self.assertEqual(self.ready_worktrees(), [ready])
        self.assertEqual((ready / "hello").read_text(), "moved on\n")
        self.assertEqual(self.git("rev-parse", "HEAD", cwd=ready), self.git("rev-parse", "HEAD"))
        # Turned off, it goes.
        self.tend(keep=False)
        self.assertEqual(self.ready_worktrees(), [])
        self.assertFalse(os.path.lexists(ready))
        self.assertEqual(self.listed_worktrees(), [str(self.repo.resolve())])
        self.assertEqual(sorted(path.name for path in (self.state / "ready").iterdir()), [".lock", ".tending"])

    def test_one_made_ahead_that_was_written_in_is_not_taken(self):
        self.tend()
        [ready] = self.ready_worktrees()
        # A file of someone's, which your config may hide from status.
        (ready / "theirs").write_text("theirs\n")
        self.git("config", "status.showUntrackedFiles", "no")
        task = self.create(ready=True)
        worktree = Path(task["worktree"])
        self.assertEqual((worktree / "hello").read_text(), "base\n")
        self.assertFalse((worktree / "theirs").exists())
        # What it set aside goes from the trash, though the task stays.
        roost.empty_trash(roost.Store(str(self.state)))
        self.assertEqual(self.trash(), [])
        self.assertEqual(self.listed_worktrees(), [str(self.repo.resolve()), str(worktree.resolve())])
        self.assertEqual(self.ready_worktrees(), [])

    def test_tending_clears_what_a_run_cut_short_left_and_one_not_taken_for_a_week(self):
        store = roost.Store(str(self.state))
        repo = str(self.repo.resolve())
        self.tend()
        [old] = self.ready_worktrees()
        mark = old.with_suffix(".json")
        roost.atomic_json(mark, dict(json.loads(mark.read_text()), madeAt=time.time() - 8 * 86400))
        # Killed as Git made one, and as it began another.
        cut = self.state / "ready" / ("0" * 10 + "-" + "a" * 12)
        roost.atomic_json(cut.with_suffix(".json"), dict(repo=repo, commit="0" * 40, madeAt=time.time(), ready=False))
        self.git("worktree", "add", "-q", "--detach", str(cut))
        begun = self.state / "ready" / ("0" * 10 + "-" + "b" * 12)
        begun.mkdir()
        self.tend()
        [ready] = self.ready_worktrees()
        self.assertNotIn(ready, (old, cut))
        for path in (old, cut, begun):
            self.assertFalse(os.path.lexists(path), path)
        self.assertEqual(self.listed_worktrees(), [repo, str(ready.resolve())])

    def test_a_listing_clears_one_not_taken_for_a_week_with_no_task_started(self):
        repo = str(self.repo.resolve())
        self.tend()
        [old] = self.ready_worktrees()
        mark = old.with_suffix(".json")
        listing = json.dumps(dict(root=str(self.state), action="list"))
        def listed():
            done = subprocess.run([sys.executable, roost.__file__, "rpc"], input=listing, capture_output=True,
                                  text=True, timeout=30)
            self.assertTrue(json.loads(done.stdout)["ok"], done)
        # One made this week stays, for the next task.
        listed()
        time.sleep(0.5)
        self.assertEqual(self.ready_worktrees(), [old])
        roost.atomic_json(mark, dict(json.loads(mark.read_text()), madeAt=time.time() - 8 * 86400))
        listed()
        deadline = time.monotonic() + 10
        # Its folder goes first, then its mark.
        while (os.path.lexists(old) or mark.exists()) and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertFalse(os.path.lexists(old))
        self.assertFalse(mark.exists())
        self.assertEqual(self.listed_worktrees(), [repo])

    def test_a_wish_left_while_a_listing_clears_the_old_is_carried_out(self):
        # A task's run that found the listing's at work left its wish.
        self.tend()
        [old] = self.ready_worktrees()
        mark = old.with_suffix(".json")
        roost.atomic_json(mark, dict(json.loads(mark.read_text()), madeAt=time.time() - 8 * 86400))
        roost.want_ready(roost.Store(str(self.state)), str(self.repo.resolve()), self.git("rev-parse", "HEAD"))
        done = subprocess.run([sys.executable, roost.__file__, "rpc"],
                              input=json.dumps(dict(root=str(self.state), action="list")),
                              capture_output=True, text=True, timeout=30)
        self.assertTrue(json.loads(done.stdout)["ok"], done)
        deadline = time.monotonic() + 15
        while not (self.ready_worktrees() and old not in self.ready_worktrees()) and time.monotonic() < deadline:
            time.sleep(0.05)
        [ready] = self.ready_worktrees()
        self.assertNotEqual(ready, old)
        self.assertEqual(list((self.state / "ready").glob("*.want")), [])

    def test_a_post_checkout_hook_runs_in_the_task_taken_from_one_made_ahead(self):
        self.tend()
        log = self.root / "hook.log"
        hook = self.repo / ".git" / "hooks" / "post-checkout"
        hook.write_text("#!/bin/sh\necho \"$1 $2 $3 $(git rev-parse --abbrev-ref HEAD) $(pwd -P)\" >> %s\n"
                        % shlex.quote(str(log)))
        hook.chmod(0o755)
        task = self.create(ready=True)
        # As `git worktree add` runs it: from no commit, in the new worktree.
        [line] = log.read_text().splitlines()
        self.assertEqual(line, "%s %s 1 %s %s" % ("0" * 40, self.git("rev-parse", "HEAD"), task["branch"],
                                                  os.path.realpath(task["worktree"])))

    def test_the_reply_comes_before_the_next_worktree_is_made_ahead(self):
        request = json.dumps(dict(root=str(self.state), action="create", directory=str(self.repo), name="task",
                                  socket=self.socket, command=[sys.executable, str(FAKE)], ready=True))
        done = subprocess.run([sys.executable, roost.__file__, "rpc"], input=request, capture_output=True,
                              text=True, timeout=30)
        self.assertTrue(json.loads(done.stdout)["ok"], done)
        deadline = time.monotonic() + 15
        while not self.ready_worktrees() and time.monotonic() < deadline:
            time.sleep(0.05)
        [ready] = self.ready_worktrees()
        self.assertEqual(self.git("rev-parse", "HEAD", cwd=ready), self.git("rev-parse", "HEAD"))

    def test_the_next_worktree_is_made_ahead_once_the_task_has_started(self):
        # Not beside the checkout in the task's terminal, which you wait for.
        self.slow_checkout(files=3)
        request = json.dumps(dict(root=str(self.state), action="create", directory=str(self.repo), name="task",
                                  socket=self.socket, command=[sys.executable, str(FAKE)], ready=True,
                                  worktreeInTerminal=True))
        done = subprocess.run([sys.executable, roost.__file__, "rpc"], input=request, capture_output=True,
                              text=True, timeout=30)
        task = json.loads(done.stdout)["result"]
        store = roost.Store(str(self.state))
        deadline = time.monotonic() + 15
        while store.read(task["id"]).get("worktreeComplete") is False and time.monotonic() < deadline:
            self.assertEqual(list((self.state / "ready").glob("*.json")), [])
            time.sleep(0.05)
        self.wait(task, "ready", seconds=15)
        deadline = time.monotonic() + 15
        while not self.ready_worktrees() and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertEqual(len(self.ready_worktrees()), 1)

    def slow_checkout(self, files=6, smudge="sleep 1; cat"):
        """Make each of FILES files take a while to check out, as Git LFS's do."""
        for number in range(files):
            (self.repo / ("file%d.bin" % number)).write_text("%d\n" % number)
        (self.repo / ".gitattributes").write_text("*.bin filter=slow\n")
        self.git("add", ".")
        self.git("commit", "-qm", "Slow to check out")
        self.git("config", "filter.slow.smudge", smudge)
        self.git("config", "filter.slow.clean", "cat")

    def test_a_worktree_made_in_the_terminal_is_made_after_the_reply(self):
        self.slow_checkout(files=2)
        began = time.monotonic()
        reply = self.request("create", directory=str(self.repo), name="task", socket=self.socket,
                             command=[sys.executable, str(FAKE)], worktreeInTerminal=True)
        self.assertTrue(reply["ok"], reply)
        task = reply["result"]
        # Before Git checks out a file, which takes a second each.
        self.assertLess(time.monotonic() - began, 1.5)
        self.assertIs(task["worktreeComplete"], False)
        self.assertEqual(self.git("rev-parse", task["branch"]), self.git("rev-parse", "HEAD"))
        listed = {entry["id"]: entry for entry in self.request("list", full=True)["result"]}[task["id"]]
        self.assertFalse(listed["worktreeMissing"])
        # Being made, it is said not to be cut short, whatever was said before.
        self.assertIs(listed["worktreeCutShort"], False)
        self.assertEqual(self.request("shell", id=task["id"])["error"], roost.UNMADE)
        record = self.wait(task, "ready", seconds=15)
        self.assertIs(record["worktreeComplete"], True)
        # Stamped once made, so that Emacs counts the agent's start from then.
        self.assertGreater(record["updatedAt"], task["updatedAt"])
        worktree = Path(task["worktree"])
        self.assertEqual(self.git("rev-parse", "--abbrev-ref", "HEAD", cwd=worktree), task["branch"])
        self.assertEqual(self.git("status", "--porcelain", cwd=worktree), "")
        self.assertEqual(self.pane_directory(record["paneId"], worktree), worktree.resolve())
        steps = [entry["step"] for entry in roost.History(self.state / "timings").read(0) if entry["id"] == task["id"]]
        self.assertIn("create.branch", steps)
        self.assertIn("create.worktree", steps)
        self.assertTrue(self.request("retire", id=task["id"])["ok"])
        self.assertEqual(self.task_branches(), [])

    def test_a_worktree_being_made_in_the_terminal_is_finished_by_no_one_else(self):
        self.slow_checkout()
        reply = self.request("create", directory=str(self.repo), name="task", socket=self.socket,
                             command=[sys.executable, str(FAKE)], worktreeInTerminal=True)
        task = reply["result"]
        deadline = time.monotonic() + 8
        while not (Path(task["worktree"]) / "file0.bin").exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        for action in ("retire", "discard"):
            refused = self.request(action, id=task["id"])
            self.assertEqual(refused["error"], "Roost is busy with this task's worktree; refresh in a moment")
        record = self.wait(task, "ready", seconds=30)
        self.assertEqual(self.git("status", "--porcelain", cwd=Path(task["worktree"])), "")
        self.assertIs(record["worktreeComplete"], True)

    def test_a_worktree_whose_making_was_stopped_is_made_anew_on_resume(self):
        self.slow_checkout()
        for cut in ("stop", "kill"):
            with self.subTest(cut=cut):
                self.git("config", "filter.slow.smudge", "sleep 1; cat")
                task = self.request("create", directory=str(self.repo), name=cut, socket=self.socket,
                                    command=[sys.executable, str(FAKE)], worktreeInTerminal=True)["result"]
                worktree = Path(task["worktree"])
                deadline = time.monotonic() + 8
                while not (worktree / "file0.bin").exists() and time.monotonic() < deadline:
                    time.sleep(0.05)
                if cut == "stop":
                    # Git takes back what it made of a worktree as it hangs up.
                    self.assertTrue(self.request("stop", id=task["id"])["ok"])
                    self.wait_for_pane_exit(task)
                    self.assertFalse(worktree.exists())
                else:
                    # As when its host goes down: Git's checkout, stopped partway.
                    pid = int(roost.tmux(self.socket, "display-message", "-p", "-t", task["paneId"],
                                         "#{pane_pid}").stdout)
                    os.killpg(pid, signal.SIGKILL)
                    self.wait_for_pane_exit(task)
                    self.assertTrue(roost.initializing(str(self.repo), worktree.resolve()))
                    self.request("stop", id=task["id"])
                    # Nothing proves only Git wrote there since: kept, for you to discard.
                    (worktree / "yours").write_text("written since\n")
                    self.assertTrue(self.request("resume", id=task["id"])["ok"])
                    record = self.wait(task, "failed")
                    self.assertIn("cut short", record["error"])
                    self.assertEqual((worktree / "yours").read_text(), "written since\n")
                    told = self.request("discard", id=task["id"], dryRun=True)["result"]["discard"]
                    self.assertEqual((worktree / "yours").read_text(), "written since\n")
                    reply = self.request("discard", id=task["id"], expect=told["commit"], told=told)
                    self.assertTrue(reply["ok"], reply)
                    self.assertFalse(os.path.lexists(worktree))
                    continue
                self.git("config", "filter.slow.smudge", "cat")
                resumed = self.request("resume", id=task["id"])
                self.assertTrue(resumed["ok"], resumed)
                record = self.wait(task, "ready", seconds=30)
                self.assertIs(record["worktreeComplete"], True)
                self.assertEqual(self.git("status", "--porcelain", cwd=worktree), "")
                self.assertTrue(self.request("retire", id=task["id"])["ok"])
        self.assertEqual(len(roost.worktree_branches(self.repo)), 1)

    def test_a_task_whose_checkout_was_killed_partway_goes_only_when_discarded(self):
        self.slow_checkout()
        for action in ("discard", "retire"):
            with self.subTest(action=action):
                task = self.request("create", directory=str(self.repo), name=action, socket=self.socket,
                                    command=[sys.executable, str(FAKE)], worktreeInTerminal=True)["result"]
                worktree = Path(task["worktree"])
                deadline = time.monotonic() + 8
                while not (worktree / "file0.bin").exists() and time.monotonic() < deadline:
                    time.sleep(0.05)
                pid = int(roost.tmux(self.socket, "display-message", "-p", "-t", task["paneId"],
                                     "#{pane_pid}").stdout)
                os.killpg(pid, signal.SIGKILL)
                self.wait_for_pane_exit(task)
                self.assertTrue(roost.initializing(str(self.repo), worktree.resolve()))
                # As Emacs's next refresh finds it: its runner gone, and Git
                # cut short, which says that only a discard takes it.
                listed = {entry["id"]: entry for entry in self.request("list")["result"]}[task["id"]]
                self.assertIs(listed["worktreeCutShort"], True)
                if action == "discard":
                    told = self.request("discard", id=task["id"], dryRun=True)
                    self.assertTrue(told["ok"], told)
                    told = told["result"]["discard"]
                    # A preview takes nothing away.
                    self.assertTrue((worktree / "file0.bin").exists())
                    # Nor does a discard refused, as when the branch moved or
                    # there is more than you were told: it is still cut short.
                    for refused in (dict(expect="0" * 40, told=told), dict(expect=told["commit"], told=dict(told, changes=0))):
                        reply = self.request("discard", id=task["id"], **refused)
                        self.assertFalse(reply["ok"], reply)
                        self.assertTrue(roost.initializing(str(self.repo), worktree.resolve()))
                        listed = {entry["id"]: entry for entry in self.request("list")["result"]}[task["id"]]
                        self.assertIs(listed["worktreeCutShort"], True)
                        reply = self.request("retire", id=task["id"])
                        self.assertTrue(reply["error"].startswith("Git was cut short making the task's worktree"), reply)
                    reply = self.request("discard", id=task["id"], expect=told["commit"], told=told)
                    self.assertTrue(reply["ok"], reply)
                else:
                    # Retiring keeps what may be yours, as for any worktree,
                    # and says why, rather than call Git's files yours.
                    for refused in ("retire", "merge"):
                        reply = self.request(refused, id=task["id"])
                        self.assertFalse(reply["ok"])
                        self.assertTrue(reply["error"].startswith("Git was cut short making the task's worktree"),
                                        reply)
                    # So too when cut short before Git wrote its link, and
                    # HEAD can't be read there.
                    (worktree / ".git").unlink()
                    reply = self.request("retire", id=task["id"])
                    self.assertTrue(reply["error"].startswith("Git was cut short making the task's worktree"), reply)
                    self.assertTrue((worktree / "file0.bin").exists())
                    continue
                self.assertFalse(os.path.lexists(worktree))
                self.assertEqual(self.task_branches(), [])
                self.assertEqual(len(roost.worktree_branches(self.repo)), 1)

    def test_a_task_stopped_before_its_worktree_was_made_finishes_to_nothing(self):
        self.slow_checkout(smudge="sleep 30; cat")
        for action in ("discard", "retire"):
            with self.subTest(action=action):
                task = self.request("create", directory=str(self.repo), name=action, socket=self.socket,
                                    command=[sys.executable, str(FAKE)], worktreeInTerminal=True)["result"]
                self.assertTrue(self.request("stop", id=task["id"])["ok"])
                self.wait_for_pane_exit(task)
                # Git took back what it made: nothing was cut short.
                listed = {entry["id"]: entry for entry in self.request("list")["result"]}[task["id"]]
                self.assertIs(listed["worktreeCutShort"], False)
                if action == "discard":
                    told = self.request("discard", id=task["id"], dryRun=True)
                    self.assertTrue(told["ok"], told)
                    told = told["result"]["discard"]
                    reply = self.request("discard", id=task["id"], expect=told["commit"], told=told)
                else:
                    reply = self.request("retire", id=task["id"])
                self.assertTrue(reply["ok"], reply)
                self.assertEqual(self.task_branches(), [])
                self.assertEqual(len(roost.worktree_branches(self.repo)), 1)
                self.assertEqual(roost.Store(str(self.state)).all(), [])

    def test_a_post_checkout_hook_failing_in_the_terminal_keeps_what_it_wrote(self):
        hook = self.repo / ".git" / "hooks" / "post-checkout"
        hook.write_text("#!/bin/sh\necho made > made-by-hook\necho 'post-checkout says no' >&2\nexit 1\n")
        hook.chmod(0o755)
        task = self.request("create", directory=str(self.repo), name="task", socket=self.socket,
                            command=[sys.executable, str(FAKE)], worktreeInTerminal=True)["result"]
        record = self.wait(task, "failed")
        self.assertIn("post-checkout hook failed", record["error"])
        self.assertTrue((Path(task["worktree"]) / "made-by-hook").exists())
        # Resumed, it is kept as it is, for you to look at.
        self.wait_for_pane_exit(task)
        self.assertTrue(self.request("resume", id=task["id"])["ok"])
        record = self.wait(task, "failed")
        self.assertIn("stopped partway", record["error"])
        self.assertTrue((Path(task["worktree"]) / "made-by-hook").exists())

    def test_the_checkout_in_the_terminal_runs_as_the_tasks(self):
        # So that what its hooks leave running is known as the task's.
        log = self.root / "hook-env"
        hook = self.repo / ".git" / "hooks" / "post-checkout"
        hook.write_text("#!/bin/sh\necho \"$ROOST_TASK_ID\" > %s\n" % shlex.quote(str(log)))
        hook.chmod(0o755)
        task = self.create()
        self.assertEqual(log.read_text().strip(), task["id"])

    def test_a_new_task_has_its_submodules_checked_out_once_its_worktree_is_made_in_the_terminal(self):
        (self.repo / ".gitmodules").write_text("")
        self.git("add", ".gitmodules")
        self.git("commit", "-qm", "No submodules yet")
        task = self.request("create", directory=str(self.repo), name="task", socket=self.socket,
                            command=[sys.executable, str(FAKE)], worktreeInTerminal=True)["result"]
        self.assertNotIn("submodulesComplete", task)
        record = self.wait(task, "ready")
        self.assertIs(record["submodulesComplete"], True)

    def test_finishing_moves_the_worktree_into_the_trash_to_be_emptied_later(self):
        for action in ("retire", "discard"):
            with self.subTest(action=action):
                task = self.create(name=action)
                worktree = Path(task["worktree"])
                kept = self.state / "trash"
                before = self.trash()
                if action == "discard":
                    told = self.request("discard", id=task["id"], dryRun=True)["result"]["discard"]
                    reply = self.request("discard", id=task["id"], expect=told["commit"], told=told)
                else:
                    reply = self.request("retire", id=task["id"])
                self.assertTrue(reply["ok"], reply)
                self.assertFalse(os.path.lexists(worktree))
                self.assertNotIn(str(worktree), self.git("worktree", "list", "--porcelain"))
                self.assertFalse((self.repo / ".git" / "worktrees" / worktree.name).exists())
                [entry] = [path for path in self.trash() if path not in before]
                self.assertTrue(entry.name.startswith(task["id"] + "-"))
                self.assertEqual(sorted(path.name for path in entry.iterdir()), ["git", "tree"])
                self.assertTrue((entry / "tree" / "hello").is_file())
        # What a task still recorded has there stays, as a retire that failed
        # after its move; the rest goes.
        other = self.create(name="other")
        mine = kept / (other["id"] + "-" + "0" * 12)
        mine.mkdir()
        roost.empty_trash(roost.Store(str(self.state)))
        self.assertEqual(self.trash(), [mine])

    def test_what_the_trash_cant_delete_is_set_aside_and_tried_no_more(self):
        kept = self.state / "trash"
        stuck, other = (kept / ("%016x-%s" % (n, "0" * 12)) for n in (1, 2))
        for entry in (stuck, other):
            (entry / "tree").mkdir(parents=True)
        real = shutil.rmtree
        # As files a container made as root, which no chmod makes deletable.
        def rmtree(path, *args, **kwargs):
            if Path(path).name.endswith(stuck.name):
                return
            real(path, *args, **kwargs)
        with patch.object(roost.shutil, "rmtree", rmtree):
            roost.empty_trash(roost.Store(str(self.state)))
        self.assertEqual(self.trash(), [kept / (roost.LEFT + stuck.name)])
        # Nothing left to delete: no process starts to try.
        with patch.object(roost.os, "fork", side_effect=AssertionError("forked")):
            roost.empty_trash_later(str(self.state))

    def test_a_worktree_you_locked_is_refused_before_the_trash(self):
        task = self.create()
        self.git("worktree", "lock", task["worktree"])
        reply = self.request("retire", id=task["id"])
        self.assertFalse(reply["ok"], reply)
        self.assertIn("locked", reply["error"])
        self.assertTrue(Path(task["worktree"], "hello").is_file())
        self.assertEqual(self.trash(), [])

    def test_a_move_into_the_trash_cut_short_is_finished_on_the_next_retire(self):
        task = self.create()
        self.assertTrue(self.request("stop", id=task["id"])["ok"])
        worktree = Path(task["worktree"])
        gitdir = self.repo / ".git" / "worktrees" / worktree.name
        # As the repositories of its submodules would be, which Git keeps there.
        (gitdir / "modules" / "lib").mkdir(parents=True)
        # Killed between the two renames.
        entry = self.state / "trash" / (task["id"] + "-" + "a" * 12)
        entry.mkdir(parents=True)
        os.rename(worktree, entry / "tree")
        reply = self.request("retire", id=task["id"])
        self.assertTrue(reply["ok"], reply)
        self.assertFalse(gitdir.exists())
        self.assertTrue((entry / "git" / "modules" / "lib").is_dir())
        self.assertNotIn("roost/", self.git("branch", "--list", "roost/*"))

    def test_a_dry_run_leaves_a_move_into_the_trash_cut_short_as_it_is(self):
        task = self.create()
        self.assertTrue(self.request("stop", id=task["id"])["ok"])
        worktree = Path(task["worktree"])
        gitdir = self.repo / ".git" / "worktrees" / worktree.name
        # As the repositories of its submodules would be, which Git keeps there.
        (gitdir / "modules" / "lib").mkdir(parents=True)
        entry = self.state / "trash" / (task["id"] + "-" + "a" * 12)
        entry.mkdir(parents=True)
        os.rename(worktree, entry / "tree")
        reply = self.request("discard", id=task["id"], dryRun=True)
        self.assertTrue(reply["ok"], reply)
        self.assertTrue(gitdir.is_dir())
        self.assertEqual([path.name for path in entry.iterdir()], ["tree"])
        # Which the discard it previewed then finishes.
        told = reply["result"]["discard"]
        reply = self.request("discard", id=task["id"], expect=told["commit"], told=told)
        self.assertTrue(reply["ok"], reply)
        self.assertFalse(gitdir.exists())
        self.assertNotIn(str(worktree), self.git("worktree", "list", "--porcelain"))

    def test_forgetting_a_task_puts_back_what_the_trash_holds_of_it(self):
        task = self.create()
        self.assertTrue(self.request("stop", id=task["id"])["ok"])
        worktree = Path(task["worktree"])
        gitdir = self.repo / ".git" / "worktrees" / worktree.name
        # As a retire that stopped after moving it, as at its branch.
        entry = self.state / "trash" / (task["id"] + "-" + "a" * 12)
        entry.mkdir(parents=True)
        os.rename(worktree, entry / "tree")
        os.rename(gitdir, entry / "git")
        reply = self.request("forget", id=task["id"])
        self.assertTrue(reply["ok"], reply)
        self.assertIn("worktree " + str(worktree), reply["result"]["leftBehind"])
        self.assertTrue((worktree / "hello").is_file())
        self.assertIn(str(worktree.resolve()), self.git("worktree", "list", "--porcelain"))
        self.assertEqual(self.git("status", "--porcelain", cwd=worktree), "")
        self.assertEqual(self.trash(), [])

    def test_forgetting_puts_back_a_worktree_linked_by_a_relative_path(self):
        task = self.create()
        self.assertTrue(self.request("stop", id=task["id"])["ok"])
        worktree = Path(task["worktree"])
        gitdir = self.repo / ".git" / "worktrees" / worktree.name
        # As worktree.useRelativePaths writes it.
        (worktree / ".git").write_text("gitdir: %s\n" % os.path.relpath(gitdir, worktree))
        entry = self.state / "trash" / (task["id"] + "-" + "a" * 12)
        entry.mkdir(parents=True)
        os.rename(worktree, entry / "tree")
        os.rename(gitdir, entry / "git")
        self.assertTrue(self.request("forget", id=task["id"])["ok"])
        self.assertTrue(gitdir.is_dir())
        self.assertEqual(self.git("status", "--porcelain", cwd=worktree), "")
        self.assertEqual(self.trash(), [])

    def test_forgetting_what_the_trash_can_neither_put_back_nor_keep_is_refused(self):
        task = self.create()
        self.assertTrue(self.request("stop", id=task["id"])["ok"])
        worktree = Path(task["worktree"])
        entry = self.state / "trash" / (task["id"] + "-" + "a" * 12)
        entry.mkdir(parents=True)
        os.rename(worktree, entry / "tree")
        worktree.mkdir()
        (self.state / "trash").chmod(0o500)
        try:
            reply = self.request("forget", id=task["id"])
        finally:
            (self.state / "trash").chmod(0o700)
        self.assertFalse(reply["ok"], reply)
        self.assertIsNotNone(roost.Store(str(self.state)).recorded(task["id"]))
        roost.empty_trash(roost.Store(str(self.state)))
        self.assertEqual(self.trash(), [entry])

    def test_forgetting_keeps_what_the_trash_cant_put_back(self):
        task = self.create()
        self.assertTrue(self.request("stop", id=task["id"])["ok"])
        worktree = Path(task["worktree"])
        entry = self.state / "trash" / (task["id"] + "-" + "a" * 12)
        entry.mkdir(parents=True)
        os.rename(worktree, entry / "tree")
        # Something else took its place meanwhile.
        worktree.mkdir()
        reply = self.request("forget", id=task["id"])
        self.assertTrue(reply["ok"], reply)
        left = self.state / "trash" / (roost.LEFT + entry.name)
        self.assertIn("worktree " + str(left / "tree"), reply["result"]["leftBehind"])
        roost.empty_trash(roost.Store(str(self.state)))
        self.assertTrue((left / "tree" / "hello").is_file())

    def test_the_trash_keeps_an_entry_whose_record_is_damaged(self):
        task = self.create()
        entry = self.state / "trash" / (task["id"] + "-" + "0" * 12)
        entry.mkdir(parents=True)
        roost.Store(str(self.state)).path(task["id"]).write_text("{not json")
        roost.empty_trash(roost.Store(str(self.state)))
        self.assertEqual(self.trash(), [entry])

    def test_a_lock_the_teardown_took_is_left_to_git_which_refuses_it(self):
        task = self.create()
        reply = self.request("retire", id=task["id"], teardown="git worktree lock .")
        self.assertFalse(reply["ok"], reply)
        self.assertIn("locked", reply["error"])
        self.assertTrue(Path(task["worktree"], "hello").is_file())
        self.assertEqual(self.trash(), [])

    def test_the_trash_empties_after_the_reply_even_what_was_made_read_only(self):
        task = self.create()
        locked = Path(task["worktree"]) / "cache"
        (locked / "pkg").mkdir(parents=True)
        (locked / "pkg" / "file").write_text("x\n")
        # And folders that can't be listed, one inside another, as a test
        # of permissions leaves them: in one run, not one a refresh.
        hidden = [locked / "secret", locked / "secret" / "deeper", locked / "other"]
        for folder in hidden:
            folder.mkdir()
            (folder / "file").write_text("x\n")
        for folder in reversed(hidden):
            folder.chmod(0o000)
        (self.repo / ".git" / "info" / "exclude").write_text("cache/\n")
        (locked / "pkg").chmod(0o555)
        locked.chmod(0o555)
        request = json.dumps(dict(root=str(self.state), action="retire", id=task["id"]))
        began = time.monotonic()
        done = subprocess.run([sys.executable, roost.__file__, "rpc"], input=request, capture_output=True,
                              text=True, timeout=30)
        self.assertTrue(json.loads(done.stdout)["ok"], done)
        deadline = time.monotonic() + 10
        while self.trash() and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertEqual(self.trash(), [], time.monotonic() - began)

    def test_a_conversation_needs_no_project_and_retires_as_a_task(self):
        # Wherever Emacs says it is, it goes in the helper's own repository.
        first = self.create(name="Conversation 09:15", directory="/nowhere", conversation=True)
        second = self.create(name="Conversation 09:16", directory="/nowhere", conversation=True)
        home = self.state / "conversations"
        for task in (first, second):
            self.assertIs(task["conversation"], True)
            self.assertEqual(task["repo"], str(home.resolve()))
            self.assertTrue(Path(task["worktree"]).is_dir())
        self.assertNotEqual(first["worktree"], second["worktree"])
        # One empty commit, by Roost, made once.
        self.assertEqual(self.git("rev-list", "--count", "HEAD", cwd=home), "1")
        self.assertEqual(self.git("log", "-1", "--format=%an %s", cwd=home), "Roost Conversations")
        self.assertEqual(self.git("status", "--porcelain", cwd=home), "")
        # A task in your project is none.
        self.assertNotIn("conversation", self.create(name="plain"))
        for task in (first, second):
            self.assertTrue(self.request("retire", id=task["id"])["ok"])
            self.assertFalse(Path(task["worktree"]).exists())
        self.assertEqual([task["name"] for task in self.request("list")["result"]], ["plain"])

    def test_a_conversations_repository_left_with_no_commit_gets_one(self):
        # As by a helper stopped between `git init` and its commit.
        home = self.state / "conversations"
        home.mkdir(parents=True)
        roost.git(home, "init", "-q")
        task = self.create(name="Conversation 09:15", directory="/nowhere", conversation=True)
        self.assertEqual(self.git("rev-list", "--count", "HEAD", cwd=home), "1")
        self.assertTrue(self.request("retire", id=task["id"])["ok"])

    def pastes(self, task, words):
        """How many times its agent's terminal shows it was sent WORDS."""
        screen = roost.tmux(self.socket, "capture-pane", "-p", "-J", "-t", task["paneId"]).stdout
        return screen.count("PROMPT " + words)

    def wait_for_pastes(self, task, words, count):
        deadline = time.monotonic() + 5
        while self.pastes(task, words) < count and time.monotonic() < deadline:
            time.sleep(0.05)

    def tell_agent(self, task, **args):
        """Ask the helper to tell TASK's agent of its pull request, #12."""
        return self.request("tell", id=task["id"], **dict(
            dict(verdict="ci failed", key="a" * 40, number=12, count=2,
                 # What Emacs judged by: the agent's last event, as it holds it.
                 asOf=(roost.Store(str(self.state)).read(task["id"]) or {}).get("updatedAt")), **args))

    def rested(self, task, words):
        """Wait until TASK's agent has had WORDS and rests again."""
        self.wait_for_pastes(task, words, 1)
        self.wait(task, "ready", "Stop")

    def test_a_pull_request_left_to_its_agent_is_told_of_once(self):
        task = self.create()
        line = "Roost: 2 checks failed on #12. Fix them."
        # Yours until you leave it to the agent.
        refused = self.tell_agent(task)
        self.assertEqual((refused["ok"], refused["error"]), (False, "This task's pull request is not left to its agent"))
        left = self.request("leave", id=task["id"], on=True)["result"]
        self.assertIs(left["prLeft"], True)
        self.assertTrue(left["prLeftAt"])
        # No event of the agent's: you have seen what you had.
        self.assertEqual(left["updatedAt"], roost.Store(str(self.state)).read(task["id"])["updatedAt"])
        first = self.tell_agent(task)
        self.assertTrue(first["ok"], first)
        self.rested(task, line)
        self.assertEqual([(entry["number"], entry["verdict"], entry["key"], entry["said"])
                          for entry in first["result"]["prTold"]], [(12, "ci failed", "a" * 40, line)])
        self.assertGreater(first["result"]["prLeftAt"], left["prLeftAt"])
        # Asked again, as by another Emacs or after no reply: told already.
        again = self.tell_agent(task)
        self.assertIs(again["result"]["alreadyTold"], True)
        time.sleep(0.3)
        self.assertEqual(self.pastes(task, line), 1)
        self.assertNotIn("alreadyTold", roost.Store(str(self.state)).read(task["id"]))
        # Pasted, with the record of it lost, as when the helper is killed
        # between the two: its send ID keeps it from going twice.
        record = roost.Store(str(self.state)).read(task["id"])
        del record["prTold"]
        roost.Store(str(self.state)).save(record)
        self.assertTrue(self.tell_agent(task)["ok"])
        time.sleep(0.3)
        self.assertEqual(self.pastes(task, line), 1)
        self.assertEqual(len(roost.Store(str(self.state)).read(task["id"])["prTold"]), 1)
        # Other things of it are told in their own words, and so is another
        # forge's merge request.
        for words, args in (("Roost: A check failed on #12. Fix it.", dict(key="b" * 40, count=1)),
                            ("Roost: #12 has 1 unresolved review thread. Answer it.",
                             dict(verdict="comments", key="2026-11-14T10:00:00Z", count=1)),
                            ("Roost: !12 has 3 unresolved review threads. Answer them.",
                             dict(verdict="comments", key="2026-11-14T11:00:00+00:00", count=3, gitlab=True)),
                            ("Roost: #12 conflicts with the branch it merges into. Resolve the conflicts.",
                             dict(verdict="conflicts", count=None))):
            self.assertTrue(self.tell_agent(task, **args)["ok"], words)
            self.rested(task, words)
        # Taken back, nothing is told, and what was counts no more.
        self.assertEqual(self.request("leave", id=task["id"])["error"],
                         "Say whether to leave this task's pull request to its agent")
        self.assertIs(roost.Store(str(self.state)).read(task["id"])["prLeft"], True)
        back = self.request("leave", id=task["id"], on=False)["result"]
        self.assertNotIn("prLeft", back)
        self.assertNotIn("prTold", back)
        self.assertFalse(self.tell_agent(task, key="c" * 40)["ok"])
        # A new task leaves its own when Emacs says so, a conversation never.
        self.assertIs(self.create(name="left", leavePr=True)["prLeft"], True)
        self.assertNotIn("prLeft", self.create(name="plain", leavePr=False))
        talk = self.create(name="Conversation 09:15", directory="/nowhere", conversation=True, leavePr=True)
        self.assertNotIn("prLeft", talk)
        self.assertEqual(self.request("leave", id=talk["id"], on=True)["error"],
                         "A conversation has no pull request to leave to its agent")

    def test_an_agent_that_did_something_since_emacs_judged_is_not_told(self):
        # Found by the model (LeftPullRequest.no-as-of.cfg): Emacs judges by
        # the copy it holds. You prompt the agent from where Roost doesn't
        # see it, it takes a turn and rests again before Emacs hears of it:
        # at rest, as `tell` wants, with what Emacs saw perhaps fixed.
        task = self.create()
        self.assertTrue(self.request("leave", id=task["id"], on=True)["ok"])
        store = roost.Store(str(self.state))
        judged = store.read(task["id"])["updatedAt"]
        roost.tmux(self.socket, "send-keys", "-t", task["paneId"], "-l", "from another terminal")
        roost.tmux(self.socket, "send-keys", "-t", task["paneId"], "Enter")
        self.rested(task, "from another terminal")
        self.assertGreater(store.read(task["id"])["updatedAt"], judged)
        stale = self.tell_agent(task, asOf=judged)
        self.assertTrue(stale["ok"], stale)
        self.assertIs(stale["result"]["stale"], True)
        # Emacs has the record as it is now, to judge by afresh.
        self.assertEqual(stale["result"]["updatedAt"], store.read(task["id"])["updatedAt"])
        time.sleep(0.3)
        self.assertEqual(self.pastes(task, "Roost:"), 0)
        self.assertNotIn("prTold", store.read(task["id"]))
        self.assertNotIn("stale", store.read(task["id"]))
        # Judged by what its record says now, it is told.
        self.assertNotIn("stale", self.tell_agent(task)["result"])
        self.rested(task, "Roost: 2 checks failed on #12. Fix them.")
        # Asked again of what it was told, by a copy older still: told already.
        self.assertIs(self.tell_agent(task, asOf=judged)["result"]["alreadyTold"], True)
        # Emacs always says what it judged by.
        for value in (None, 12, "", "yesterday"):
            self.assertEqual(self.tell_agent(task, key="b" * 40, asOf=value)["error"], "Invalid time", value)

    def test_an_agent_is_told_only_what_roost_writes_and_only_at_rest(self):
        task = self.create()
        self.assertTrue(self.request("leave", id=task["id"], on=True)["ok"])
        # Nothing of Emacs's reaches the terminal but two numbers.
        for args in (dict(verdict="to merge"), dict(verdict="rm -rf"), dict(verdict=None),
                     dict(key="a b"), dict(key="a\x1b[201~"), dict(key=""), dict(key=None), dict(key="a" * 65),
                     dict(number=0), dict(number=True), dict(number="12"), dict(number=10 ** 10), dict(number=1.5),
                     dict(count=0), dict(count=True), dict(count="2\nrm"), dict(count=None), dict(count=10 ** 5)):
            reply = self.tell_agent(task, **args)
            self.assertFalse(reply["ok"], args)
        time.sleep(0.3)
        self.assertEqual(self.pastes(task, "Roost:"), 0)
        self.assertNotIn("prTold", roost.Store(str(self.state)).read(task["id"]))
        # As often as TOLD_MOST of one thing about one pull request, each
        # for another key; another pull request, or another thing, counts
        # apart.
        for index in range(roost.TOLD_MOST):
            self.assertTrue(self.tell_agent(task, key="%040d" % index, count=index + 1)["ok"])
            self.rested(task, "Roost: %s on #12" % ("A check failed" if not index else "%d checks failed" % (index + 1)))
        more = self.tell_agent(task, key="f" * 40)
        self.assertEqual(more["error"], "Roost has told this agent of it 5 times; the pull request is left to you")
        self.assertTrue(self.tell_agent(task, key="f" * 40, number=13)["ok"])
        self.rested(task, "Roost: 2 checks failed on #13")
        # Left afresh, it is told again.
        self.assertTrue(self.request("leave", id=task["id"], on=True)["ok"])
        self.assertTrue(self.tell_agent(task, key="e" * 40, count=7)["ok"])
        self.rested(task, "Roost: 7 checks failed on #12")
        # Of what it was told before, too: pasted again, not only recorded.
        self.assertTrue(self.tell_agent(task, key="%040d" % 0, count=1)["ok"])
        self.wait_for_pastes(task, "Roost: A check failed on #12", 2)
        self.assertEqual(self.pastes(task, "Roost: A check failed on #12"), 2)
        self.wait(task, "ready", "Stop")
        # A paste tmux may or may not have taken counts as told: the agent
        # is not told again, and Emacs says the pull request waits on you.
        before = roost.Store(str(self.state)).read(task["id"])["prTold"]
        with unittest.mock.patch.object(roost, "send", side_effect=roost.RoostError("tmux timed out")):
            self.assertEqual(self.tell_agent(task, key="9" * 40)["error"], "tmux timed out")
        after = roost.Store(str(self.state)).read(task["id"])["prTold"]
        self.assertEqual([entry["key"] for entry in after], [entry["key"] for entry in before] + ["9" * 40])
        self.assertIs(self.tell_agent(task, key="9" * 40)["result"]["alreadyTold"], True)
        # One you stopped mid-turn waits for you, and so does one that asks,
        # is at work or is gone.
        store = roost.Store(str(self.state))
        for change in (dict(lastEvent="Interrupt"), dict(status="permission"), dict(status="running"),
                       dict(status="starting")):
            record = store.read(task["id"])
            store.save(dict(record, **change))
            self.assertEqual(self.tell_agent(task, key="d" * 40)["error"], "The agent is not at rest", change)
            store.save(record)
        self.assertTrue(self.request("stop", id=task["id"])["ok"])
        self.assertFalse(self.tell_agent(task, key="d" * 40)["ok"])

    def sending(self, task, **args):
        """A send request running as over SSH: its own process, not told
        when Emacs gives up on it."""
        request = dict(root=str(self.state), action="send", id=task["id"], **args)
        process = subprocess.Popen([sys.executable, str(SOURCE), "rpc"], stdin=subprocess.PIPE,
                                   stdout=subprocess.PIPE, start_new_session=True)
        process.stdin.write(json.dumps(request).encode())
        process.stdin.close()
        self.addCleanup(process.stdout.close)
        return process

    def test_a_prompt_asked_for_again_is_pasted_once(self):
        task = self.create()
        first = self.request("send", id=task["id"], text="once please", sendId="ab" * 8)
        self.assertTrue(first["ok"], first)
        self.assertNotIn("alreadySent", first["result"])
        self.wait_for_pastes(task, "once please", 1)
        again = self.request("send", id=task["id"], text="once please", sendId="ab" * 8)
        self.assertTrue(again["ok"], again)
        self.assertIs(again["result"]["alreadySent"], True)
        self.assertNotIn("alreadySent", roost.Store(str(self.state)).read(task["id"]))
        time.sleep(0.3)
        self.assertEqual(self.pastes(task, "once please"), 1)
        # Another ID is another prompt, and with none it goes as it always did.
        self.assertTrue(self.request("send", id=task["id"], text="once please", sendId="cd" * 8)["ok"])
        self.assertTrue(self.request("send", id=task["id"], text="once please")["ok"])
        self.wait_for_pastes(task, "once please", 3)
        self.assertEqual(self.pastes(task, "once please"), 3)

    def test_a_prompt_queued_behind_the_first_is_pasted_once(self):
        # Emacs gave up on the first, which went on waiting for the lock.
        for same, count in ((True, 1), (False, 2)):
            task = self.create(name="same" if same else "another")
            store = roost.Store(str(self.state))
            with store.locked():
                requests = [self.sending(task, text="queued please", sendId=("ab" if same else id) * 8)
                            for id in ("cd", "ef")]
                # Each is waiting on the lock.
                time.sleep(0.5)
            for process in requests:
                self.assertTrue(json.loads(process.stdout.read())["ok"])
                process.wait()
            self.wait_for_pastes(task, "queued please", count)
            time.sleep(0.3)
            self.assertEqual(self.pastes(task, "queued please"), count)

    def test_a_prompt_refused_is_pasted_when_asked_for_again(self):
        task = self.create()
        self.assertTrue(self.request("stop", id=task["id"])["ok"])
        refused = self.request("send", id=task["id"], text="once resumed", sendId="ab" * 8)
        self.assertIn("not running", refused["error"])
        self.assertNotIn("sendIds", roost.Store(str(self.state)).read(task["id"]))
        self.assertTrue(self.request("resume", id=task["id"])["ok"])
        resumed = self.wait(task, "ready")
        reply = self.request("send", id=task["id"], text="once resumed", sendId="ab" * 8)
        self.assertNotIn("alreadySent", reply["result"])
        self.wait_for_pastes(resumed, "once resumed", 1)
        self.assertEqual(self.pastes(resumed, "once resumed"), 1)

    def test_a_prompt_that_went_is_known_whatever_became_of_the_agent(self):
        task = self.create()
        self.assertTrue(self.request("send", id=task["id"], text="said", sendId="ab" * 8)["ok"])
        self.assertTrue(self.request("stop", id=task["id"])["ok"])
        reply = self.request("send", id=task["id"], text="said", sendId="ab" * 8)
        self.assertTrue(reply["ok"], reply)
        self.assertTrue(reply["result"]["alreadySent"])

    def test_a_prompt_asked_for_again_after_others_is_pasted_once(self):
        # A note's reply lost, then another note, then the first again.
        task = self.create()
        for words, number in (("first note", "ab"), ("second note", "cd"), ("first note", "ab")):
            self.assertTrue(self.request("send", id=task["id"], text=words, sendId=number * 8)["ok"])
        self.wait_for_pastes(task, "second note", 1)
        time.sleep(0.3)
        self.assertEqual(self.pastes(task, "first note"), 1)
        # The record keeps a few, and goes on working past them.
        for number in range(roost.SEND_IDS_KEPT + 2):
            self.assertTrue(self.request("send", id=task["id"], text="more", sendId="%016x" % number)["ok"])
        kept = roost.Store(str(self.state)).read(task["id"])["sendIds"]
        self.assertEqual(len(kept), roost.SEND_IDS_KEPT)
        self.assertEqual(kept[-1], "%016x" % (roost.SEND_IDS_KEPT + 1))

    def test_a_prompt_asked_for_again_leaves_where_you_last_looked(self):
        # What the agent did about your notes is what you have yet to see.
        task = self.create()
        args = dict(id=task["id"], text="my notes", look=True, sendId="ab" * 8)
        self.assertTrue(self.request("send", **args)["ok"])
        store = roost.Store(str(self.state))
        looked = store.read(task["id"])["looked"]
        self.commit_in(task, "its-answer")
        reply = self.request("send", **args)
        self.assertTrue(reply["result"]["alreadySent"])
        self.assertEqual(store.read(task["id"])["looked"], looked)

    def test_a_prompt_asked_with_an_odd_id_is_refused(self):
        task = self.create()
        reply = self.request("send", id=task["id"], text="odd", sendId="../x")
        self.assertEqual(reply["error"], "Invalid send ID")

    def test_a_full_disk_doesnt_say_a_prompt_that_went_failed(self):
        task = self.create()
        with patch.object(roost, "atomic_json", side_effect=OSError(errno.ENOSPC, "No space left")):
            reply = self.request("send", id=task["id"], text="full", sendId="ab" * 8)
        self.assertTrue(reply["ok"], reply)

    def test_a_prompt_no_agent_could_be_started_with_is_refused(self):
        # A program's argument ends at a NUL: its runner could only fail.
        reply = self.request("create", directory=str(self.repo), name="nul", socket=self.socket,
                             prompt="before\0after", command=[sys.executable, str(FAKE)])
        self.assertEqual(reply["error"], "The prompt holds a NUL character on line 1, which an agent can't "
                                         "start with; delete it and try again")
        self.assertEqual(self.task_branches(), [])
        self.assertEqual(self.request("list")["result"], [])

    def test_a_project_folder_may_hold_a_newline_or_end_in_white_space(self):
        def project(name):
            folder = self.root / name
            roost.git(self.root, "init", "-q", "-b", "main", str(folder))
            roost.git(folder, "-c", "user.name=T", "-c", "user.email=t@example.invalid",
                      "commit", "-q", "--allow-empty", "-m", "Start")
            return folder

        def starts_there(folder):
            task = self.create(directory=str(folder))
            self.assertEqual(Path(task["repo"]).resolve(), folder.resolve())
            self.assertEqual(roost.git(folder, "branch", "--list", "--format=%(refname:short)", "roost/*").stdout.strip(),
                             task["branch"])
            self.assertTrue(self.request("stop", id=task["id"])["ok"])
            retired = self.request("retire", id=task["id"])
            self.assertTrue(retired["ok"], retired)
        # What comes before the newline is another repository, not this one.
        other = project("project")
        names = ["project\nwith a newline", "ends in a newline\n"] if roost.lists_worktrees_whole() else []
        for name in names + ["ends in a space "]:
            starts_there(project(name))
        self.assertEqual(roost.git(other, "branch", "--list", "roost/*").stdout, "")
        with patch.object(roost, "lists_worktrees_whole", lambda: False):
            starts_there(project("ends in a space with an older Git "))
        # And so may the folder you draft a task from an issue in.
        with patch.object(roost, "forge_for") as forge:
            forge.return_value.issues.return_value = []
            roost.issues(dict(directory=str(project("issues in a space "))))
            self.assertEqual(Path(forge.call_args[0][0]).name, "issues in a space ")

    def test_hostile_values_go_through_as_themselves_and_nothing_runs(self):
        """Names, prompts, branches and paths, as you type them or an issue
        brings them, reach Git, tmux and the agent intact, through creating,
        renaming, sending to, retargeting, updating, merging and discarding a
        task. None of it runs: each part a shell or tmux would run leaves a
        file."""
        marks, place = (Path(tempfile.mkdtemp(prefix=prefix, dir="/tmp")) for prefix in ("roostmarks", "roostplace"))
        for folder in (marks, place):
            self.addCleanup(shutil.rmtree, folder, True)
        # Where a shell, and tmux, would run what has no folder of its own.
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(place)

        def hostile(tag):
            # A leading dash, which a command would take for an option, then
            # what a shell runs, read as it is, in double quotes or in single;
            # and what tmux runs, or reads as a format.
            return ("-{0} $(touch {1}/{0}-subst) `touch {1}/{0}-tick` ; touch {1}/{0}-semi ; "
                    "' ; touch {1}/{0}-single ; ' \" ; touch {1}/{0}-double ; \" "
                    "#(touch {1}/{0}-tmux) #{{pane_id}} ## é漢🙂").format(tag, marks)

        def tmux_says(target, form):
            # As a UTF-8 client, which tmux shows what isn't ASCII.
            return roost.execute(["tmux", "-u", "-L", self.socket, "display-message", "-p", "-t", target,
                                  form]).stdout.rstrip("\n")

        def reply_to(task, prompt):
            deadline = time.monotonic() + 8
            while time.monotonic() < deadline:
                record = roost.Store(str(self.state)).read(task["id"])
                if record.get("lastReply") == "PROMPT " + prompt:
                    return record
                time.sleep(.04)
            self.fail("The agent didn't answer %r; its record says %s" % (prompt, record))

        # A state directory with what tmux reads as formats in it, as in its
        # worktrees' paths; a repository named to run things, in a folder
        # whose name doesn't stop a shell reading on; its branch, starting
        # with a dash, and a branch prefix, as Git allows, without spaces.
        self.state = self.root / "state #{session_name} #H ##"
        repo = place / ("-repo $(touch pwned-subst) `touch pwned-tick` ; touch pwned-semi ; "
                            "' ; touch pwned-single ; ' \" ; touch pwned-double ; \" é")
        branch = ("-main-$(touch${{IFS}}{0}/branch-subst)-`touch${{IFS}}{0}/branch-tick`-;touch${{IFS}}{0}/branch-semi;"
                  "'${{IFS}};touch${{IFS}}{0}/branch-single;'\"${{IFS}};touch${{IFS}}{0}/branch-double;\"é").format(marks)
        prefix = "x$(touch${{IFS}}{0}/prefix-subst)/'${{IFS}};touch${{IFS}}{0}/prefix-single;'/".format(marks)
        # Each would run in a shell, read as it is, in double quotes or in single.
        for value in (hostile("probe"), str(repo), branch, prefix):
            for form in ("true %s", 'true "%s"', "true '%s'"):
                with self.subTest(form=form, value=value):
                    subprocess.run(["/bin/sh", "-c", form % value], cwd=str(marks), stderr=subprocess.DEVNULL)
                    ran = list(marks.iterdir())
                    self.assertTrue(ran)
                    for path in ran:
                        path.unlink()
        roost.git(self.root, "init", "-q", str(repo))
        roost.git(repo, "symbolic-ref", "HEAD", "refs/heads/" + branch)
        for key, value in (("user.name", "Roost Test"), ("user.email", "roost@example.invalid"),
                           ("commit.gpgsign", "false")):
            roost.git(repo, "config", key, value)
        (repo / "hello").write_text("base\n")
        roost.git(repo, "add", ".")
        roost.git(repo, "commit", "-qm", "base")

        name, prompt = hostile("name"), hostile("prompt") + "\n" + hostile("second-line")
        task = self.create(directory=str(repo), name=name, prompt=prompt, branchPrefix=prefix)
        record = reply_to(task, prompt)
        self.assertEqual((record["name"], record["prompt"], record["task"]), (name, prompt, prompt))
        self.assertEqual(record["repo"], os.path.realpath(repo))
        self.assertEqual(record["integrationBranch"], branch)
        self.assertTrue(record["branch"].startswith(prefix), record["branch"])
        self.assertEqual(tmux_says(task["windowId"], "#{window_name}"), name)
        worktree = os.path.realpath(record["worktree"])
        self.assertEqual(self.pane_directory(task["paneId"], worktree), Path(worktree))
        listed = self.request("list", full=True)
        self.assertTrue(listed["ok"], listed)
        self.assertEqual([(t["name"], t["behind"]) for t in listed["result"]], [(name, 0)])

        # What can't be a name, or a branch, is refused, and nothing is made.
        made = lambda: (self.git("for-each-ref", cwd=repo), self.git("worktree", "list", cwd=repo),
                        roost.tmux(self.socket, "list-windows", "-a").stdout)
        before = made()
        for args in (dict(name="two\nlines %s" % hostile("newline")), dict(name="x", branchPrefix="-x/")):
            with self.subTest(**args):
                reply = self.request("create", directory=str(repo), socket=self.socket,
                                     command=[sys.executable, str(FAKE)], **args)
                self.assertFalse(reply["ok"], reply)
        self.assertFalse(self.request("rename", id=task["id"], name="two\nlines %s" % hostile("newline"))["ok"])
        self.assertEqual(made(), before)

        said = hostile("send")
        self.assertTrue(self.request("send", id=task["id"], text=said)["ok"])
        self.assertEqual(reply_to(task, said)["lastPrompt"], said)
        renamed = hostile("rename")
        reply = self.request("rename", id=task["id"], name=renamed)
        self.assertEqual(reply["result"]["name"], renamed)
        self.assertEqual(tmux_says(task["windowId"], "#{window_name}"), renamed)
        shell = self.request("shell", id=task["id"])["result"]["shellPaneId"]
        self.assertEqual(self.pane_directory(shell, worktree), Path(worktree))

        # Offered by its agent, under a title and with a brief the agent
        # chose, and started from that offer, under its task; another done
        # where it was offered, by the line Do it here sends. Titles this
        # long come only from older helpers' records now.
        title, brief = hostile("offer"), hostile("brief") + "\n" + hostile("brief-second")
        long_titles = patch.object(roost, "TITLE_LIMIT", 1000)
        long_titles.start()
        self.addCleanup(long_titles.stop)
        child = reply_to(self.started(task, title=title, brief=brief), brief)
        self.assertEqual((child["name"], child["prompt"], child["parent"], child["integrationBranch"]),
                         (title, brief, task["id"], branch))
        self.assertEqual(tmux_says(child["windowId"], "#{window_name}"), title)
        here = self.offered(task, title=hostile("here"), brief=hostile("here-brief"))
        line = 'Do this task here: “%s”' % here["title"]
        self.assertTrue(self.request("send", id=task["id"], text=line)["ok"])
        reply_to(task, line)
        self.assertTrue(self.request("take-offer", id=task["id"], offer=here["id"])["ok"])
        self.assertNotIn("offers", roost.Store(str(self.state)).read(task["id"]))
        long_titles.stop()
        told = self.request("discard", id=child["id"], dryRun=True)["result"]["discard"]
        self.assertTrue(self.request("discard", id=child["id"], expect=told["commit"])["ok"])

        # Merged into its branch, as is a second task, squashed, once it is
        # brought up to date.
        second = self.create(directory=str(repo), name=hostile("squash"))
        wt = Path(record["worktree"])
        (wt / "hello").write_text("changed\n")
        self.git("commit", "-qam", hostile("commit"), cwd=wt)
        reply = self.request("merge", id=task["id"])
        self.assertTrue(reply["ok"], reply)
        self.assertEqual(((repo / "hello").read_text(), roost.current_branch(str(repo))), ("changed\n", branch))
        self.assertFalse(wt.exists())
        wt = Path(second["worktree"])
        # Told which branch it merges into by its name, which starts with a
        # dash, and by one that names nothing.
        self.assertFalse(self.request("retarget", id=second["id"], base=hostile("retarget"))["ok"])
        reply = self.request("retarget", id=second["id"], base=branch)
        self.assertEqual((reply["result"]["baseRef"], reply["result"]["integrationBranch"]), (branch, branch))
        self.assertTrue(self.request("update", id=second["id"])["ok"])
        self.assertEqual((wt / "hello").read_text(), "changed\n")
        (wt / "other").write_text("x\n")
        self.git("add", "other", cwd=wt)
        self.git("commit", "-qm", hostile("squashed"), cwd=wt)
        reply = self.request("merge", id=second["id"], style="squash")
        self.assertTrue(reply["ok"], reply)
        self.assertEqual(self.git("log", "-1", "--format=%B", cwd=repo), hostile("squashed"))
        self.assertTrue((repo / "other").exists())

        # Discarded.
        third = self.create(directory=str(repo), name=hostile("discard"))
        told = self.request("discard", id=third["id"], dryRun=True)["result"]["discard"]
        reply = self.request("discard", id=third["id"], expect=told["commit"])
        self.assertTrue(reply["ok"], reply)
        self.assertFalse(Path(third["worktree"]).exists())
        self.assertFalse(roost.ref_exists(repo, third["branch"]))
        self.assertEqual(self.request("list")["result"], [])

        time.sleep(0.5)  # tmux runs #() in the background.
        self.assertEqual(sorted(path.name for path in marks.iterdir()), [])
        self.assertEqual([str(path) for folder in (place, self.root) for path in folder.rglob("pwned-*")]
                         + [str(path) for path in Path.home().glob("pwned-*")], [])

    def test_hostile_control_characters_in_a_prompt_are_refused_and_none_reach_the_agent(self):
        """A prompt reaches the agent as a paste into its terminal, where a
        control character is a key and not text. Sending one is refused, with
        a message that names it, and none of that text arrives. What real
        text holds, as line and page breaks and tabs, arrives as one paste."""
        task = self.create()
        keys = self.root / "keys"
        self.assertTrue(self.request("send", id=task["id"], text="keys " + str(keys))["ok"])

        def screen():
            return roost.tmux(self.socket, "capture-pane", "-p", "-t", task["paneId"]).stdout

        deadline = time.monotonic() + 8
        while "KEYS ON" not in screen() and time.monotonic() < deadline:
            time.sleep(.04)
        self.assertIn("KEYS ON", screen())

        for code in (*range(0x20), *range(0x7f, 0xa0)):
            if chr(code) not in "\t\n\r\f":
                with self.subTest(code="U+%04X" % code):
                    reply = self.request("send", id=task["id"], text="first\nsecond" + chr(code) + "third")
                    self.assertFalse(reply["ok"], reply)
                    self.assertIn("Line 2 of the prompt holds", reply["error"])
                    self.assertIn("U+%04X" % code, reply["error"])
                    # Alone, as what Python counts as white space, it is named too.
                    reply = self.request("send", id=task["id"], text=chr(code))
                    self.assertFalse(reply["ok"], reply)
                    self.assertIn("U+%04X" % code, reply["error"])
        # Confirming the send, as at a menu, or sending notes, changes nothing.
        for args in (dict(force=True), dict(look=True)):
            reply = self.request("send", id=task["id"], text="before\x1b[201~\x1b[Zafter", **args)
            self.assertFalse(reply["ok"], reply)
            self.assertIn("^[ (U+001B)", reply["error"])
        # Notes that weren't sent aren't a look at the work.
        self.assertNotIn("looked", roost.Store(str(self.state)).read(task["id"]))

        # A review note quotes a CRLF file's lines as they are, and a region
        # of Emacs Lisp can cross a page break. tmux pastes a newline as a
        # carriage return.
        self.assertTrue(self.request("send", id=task["id"], text="first\n\tsecond\r\n\f\nthird é漢🙂")["ok"])
        pasted = "\x1b[200~first\r\tsecond\r\r\f\rthird é漢🙂\x1b[201~\r".encode()
        deadline = time.monotonic() + 8
        while len(keys.read_bytes()) < len(pasted) and time.monotonic() < deadline:
            time.sleep(.04)
        self.assertEqual(keys.read_bytes(), pasted)

    def test_a_form_feed_is_pasted_as_it_is_by_a_tmux_that_would_rewrite_it(self):
        """tmux newer than 3.6 pastes a form feed as ^L unless told -S,
        which older ones refuse before they paste. Asked once and refused
        for another reason, or unanswered, it may have pasted."""
        task = self.create()
        real = roost.tmux
        for answer, pastes, sent in (
                (None, [True, False], True),  # This tmux's own answer, whichever it is.
                (subprocess.CompletedProcess([], 1, "", "command paste-buffer: unknown flag -S"), [True, False], True),
                (subprocess.CompletedProcess([], 0, "", ""), [True], True),
                (subprocess.CompletedProcess([], 124, "", "tmux did not answer in 5 seconds"), [True], False),
                (subprocess.CompletedProcess([], 1, "", "target pane has exited"), [True], False)):
            asked = []

            def tmux(socket, *args, **options):
                if args[0] != "paste-buffer":
                    return real(socket, *args, **options)
                asked.append("-S" in args)
                if "-S" in args and answer:
                    return answer
                return real(socket, *args, **options)

            with self.subTest(answer=answer and answer.stderr), patch.object(roost, "tmux", tmux):
                reply = self.request("send", id=task["id"], text="one\ftwo", force=True)
                self.assertEqual(reply["ok"], sent, reply)
                if answer:
                    self.assertEqual(asked, pastes)
                else:
                    self.assertIn(asked, ([True], [True, False]))
                with patch.object(roost, "tmux", real):
                    self.assertNotIn("roost-", real(self.socket, "list-buffers", check=False).stdout)
        asked = []
        with patch.object(roost, "tmux", lambda socket, *args, **options: (
                asked.append(args) if args[0] == "paste-buffer" else None, real(socket, *args, **options))[1]):
            self.assertTrue(self.request("send", id=task["id"], text="no form feed", force=True)["ok"])
        self.assertEqual(["-S" in args for args in asked], [False])

    def test_a_dead_pane_that_names_no_process_is_still_the_tasks(self):
        """tmux newer than 3.6 names no process for a pane whose program
        has ended, where older ones go on naming the one that ran."""
        task = dict(id="task", paneId="%1", panePid=42)
        for pane, owned in ((dict(task="task", dead=True, pid=None), True),
                            (dict(task="task", dead=True, pid=42), True),
                            (dict(task="task", dead=False, pid=42), True),
                            (dict(task="task", dead=True, pid=7), False),
                            (dict(task="task", dead=False, pid=None), False),
                            (dict(task="other", dead=True, pid=None), False)):
            with self.subTest(pane=pane):
                self.assertIs(roost.owned_pane(task, {"%1": pane}), pane if owned else None)

    def test_attachments_keep_their_names_and_go_with_the_task(self):
        task = self.create()
        encode = lambda data: base64.b64encode(data).decode()
        files = [dict(name="shot.png", data=encode(b"\x89PNG")),
                 dict(name="a.scrawl/summary.md", data=encode(b"look\n")),
                 dict(name="a.scrawl/frames/frame-01.png", data=encode(b"1"))]
        reply = self.request("attach", id=task["id"], files=files)
        self.assertTrue(reply["ok"], reply)
        shot, bundle = map(Path, reply["result"]["paths"])
        self.assertEqual((shot.name, shot.read_bytes()), ("shot.png", b"\x89PNG"))
        self.assertEqual((bundle / "frames" / "frame-01.png").read_bytes(), b"1")
        self.assertEqual(stat.S_IMODE(shot.stat().st_mode), 0o600)
        # A name as long as names go keeps to that with its number, cut
        # between characters.
        long = [dict(name="é" * 123 + "abcde.png", data=encode(b"x"))]
        first, second = (Path(self.request("attach", id=task["id"], files=long)["result"]["paths"][0])
                         for _ in range(2))
        self.assertEqual(len(first.name.encode()), 255)
        self.assertTrue(second.name.endswith("-2.png") and len(second.name.encode()) <= 255, second.name)
        self.assertEqual(second.read_bytes(), b"x")
        # A name taken already gets a number, as a second clipboard image does.
        again = self.request("attach", id=task["id"], files=files[:2])["result"]["paths"]
        self.assertEqual([Path(path).name for path in again], ["shot-2.png", "a-2.scrawl"])
        self.assertEqual(Path(again[0]).parent, shot.parent)
        for name in ("../out", "/etc/out", "", None):
            self.assertFalse(self.request("attach", id=task["id"], files=[dict(name=name, data="")])["ok"])
        self.assertFalse(self.request("attach", id=task["id"], files=[dict(name="x", data="not base64!")])["ok"])
        self.assertFalse(self.request("attach", id=task["id"], files=[])["ok"])
        self.assertFalse((self.state / "out").exists())
        # A name both a file and a folder, and data that isn't base64 after
        # names were taken: nothing is left of either.
        before = sorted(path.name for path in shot.parent.iterdir())
        self.assertFalse(self.request("attach", id=task["id"],
                                      files=[dict(name="x", data=""), dict(name="x/y", data="")])["ok"])
        self.assertFalse(self.request("attach", id=task["id"],
                                      files=[dict(name="new.png", data="AA=="),
                                             dict(name="bad.png", data="not base64!")])["ok"])
        self.assertEqual(sorted(path.name for path in shot.parent.iterdir()), before)
        # Nor of the names taken before one too long to take.
        reply = self.request("attach", id=task["id"], files=[dict(name="ok.png", data="AA=="),
                                                             dict(name="x" * 300 + ".png", data="AA==")])
        self.assertFalse(reply["ok"])
        self.assertIn("Can't attach", reply["error"])
        self.assertEqual(sorted(path.name for path in shot.parent.iterdir()), before)
        # Hooks aren't held while a large attachment is written.
        decode = base64.b64decode
        free = []

        def decode_and_try_the_lock(*args, **kwargs):
            with (self.state / "registry.lock").open("a") as lock:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    fcntl.flock(lock, fcntl.LOCK_UN)
                    free.append(True)
                except BlockingIOError:
                    free.append(False)
            # But the task can't go meanwhile, leaving what is written after.
            self.request("stop", id=task["id"])
            free.append(self.request("forget", id=task["id"])["ok"])
            return decode(*args, **kwargs)
        with patch.object(roost.base64, "b64decode", decode_and_try_the_lock):
            reply = self.request("attach", id=task["id"], files=files[:1])
        self.assertTrue(reply["ok"], reply)
        self.assertEqual(free, [True, False])
        self.assertTrue(Path(reply["result"]["paths"][0]).exists())
        self.request("stop", id=task["id"])
        self.wait_for_pane_exit(task)
        self.assertTrue(self.request("forget", id=task["id"])["ok"])
        self.assertFalse(shot.parent.exists())

    def test_permissions_and_stop_are_attention_not_completion(self):
        task = self.create()
        self.assertTrue(self.request("send", id=task["id"], text="permission")["ok"])
        self.wait(task, "permission")
        self.assertFalse(self.request("send", id=task["id"], text="yes")["ok"])
        self.assertFalse(self.request("retire", id=task["id"])["ok"])
        # Declining in the terminal reports no event; the user can confirm a send.
        self.assertTrue(self.request("send", id=task["id"], text="do this instead", force=True)["ok"])
        self.wait(task, "ready")
        store = roost.Store(str(self.state))
        roost.update_hook(store, task["id"], dict(hook_event_name="Stop"))
        self.assertEqual(store.read(task["id"])["status"], "ready")
        roost.update_hook(store, task["id"], dict(hook_event_name="Stop", background_tasks=[{}]))
        self.assertEqual(store.read(task["id"])["status"], "background")
        roost.update_hook(store, task["id"], dict(hook_event_name="Notification",
                                                  notification_type="worker_permission_prompt"))
        self.assertEqual(store.read(task["id"])["status"], "permission")
        # A background agent of this session blocked on you; its words say what it needs.
        roost.update_hook(store, task["id"], dict(hook_event_name="Stop"))
        roost.update_hook(store, task["id"], dict(hook_event_name="Notification", notification_type="agent_needs_input",
                                                  message="reviewer needs your input: which branch?"))
        record = store.read(task["id"])
        self.assertEqual((record["status"], record["request"]), ("permission", "reviewer needs your input: which branch?"))
        # The notification that follows a request of its own keeps the request.
        roost.update_hook(store, task["id"], dict(hook_event_name="PermissionRequest", tool_name="Bash",
                                                  tool_input=dict(command="make")))
        roost.update_hook(store, task["id"], dict(hook_event_name="Notification", notification_type="permission_prompt",
                                                  message="Claude needs your permission to use Bash"))
        self.assertEqual(store.read(task["id"])["request"], "Asks to run make")

    def test_launching_prunes_old_helpers_nothing_calls(self):
        first = self.create()
        week_ago = time.time() - 8 * 24 * 3600
        helpers = {name: self.state / ("remote-%s.py" % name) for name in ("old", "recent", "used")}
        for name, path in helpers.items():
            path.write_text("# an older helper\\n")
            if name != "recent":
                os.utime(path, (week_ago, week_ago))
        store = roost.Store(str(self.state))
        # A running agent's hooks call the helper that launched it.
        store.save(dict(store.read(first["id"]), helper=str(helpers["used"])))
        self.assertEqual(store.read(self.create(name="second")["id"])["helper"],
                         str(Path(roost.__file__).resolve()))
        self.assertFalse(helpers["old"].exists())
        self.assertTrue(helpers["recent"].exists())
        self.assertTrue(helpers["used"].exists())
        # Tasks from before helpers were recorded keep every copy.
        helpers["old"].write_text("# an older helper\\n")
        os.utime(helpers["old"], (week_ago, week_ago))
        record = store.read(first["id"])
        record.pop("helper")
        store.save(record)
        self.create(name="third")
        self.assertTrue(helpers["old"].exists())

    def test_agents_start_with_extended_keys_on(self):
        # Claude Code asks for modified keys as it starts; without
        # extended-keys tmux sends its Shift+Return as Return.
        self.create()
        self.assertEqual(roost.tmux(self.socket, "show-options", "-sv", "extended-keys").stdout.strip(), "on")
        roost.tmux(self.socket, "set-option", "-s", "extended-keys", "always")
        self.create(name="second")
        self.assertEqual(roost.tmux(self.socket, "show-options", "-sv", "extended-keys").stdout.strip(), "always")

    def test_ctrl_c_in_the_pane_is_for_the_agent_not_the_runner(self):
        # An agent that leaves the terminal in cooked mode gets C-c as SIGINT,
        # sent to the pane's whole foreground group, runner included.
        task = self.create()
        roost.tmux(self.socket, "send-keys", "-t", task["paneId"], "C-c")
        self.wait(task, "failed")
        record = roost.Store(str(self.state)).read(task["id"])
        self.assertEqual(record["exitCode"], -signal.SIGINT)
        output = roost.tmux(self.socket, "capture-pane", "-p", "-S", "-", "-t", task["paneId"]).stdout
        self.assertNotIn("in runner", output)

    def wait_for(self, task, check):
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            record = roost.Store(str(self.state)).read(task["id"])
            if check(record):
                return record
            time.sleep(.04)
        self.fail("Not as expected: %s" % record)

    def test_an_agent_that_reports_its_status_needs_no_guessing(self):
        # Claude Code says whether it works or waits on you to a terminal that
        # answers its probe. tmux doesn't, so the runner relays one that does.
        task = self.create(programStatus=True)
        self.wait_for(task, lambda record: record.get("programStatusRun") == record["runId"])
        # Esc runs no hook, and the transcript need not be read.
        with patch.object(roost, "was_interrupted", side_effect=AssertionError("guessed")):
            self.assertTrue(self.request("send", id=task["id"], text="interrupt")["ok"])
            self.wait(task, "ready", "Interrupt")
            self.request("list")
        # An approval shows before the command ends, and no process is looked for.
        self.assertTrue(self.request("send", id=task["id"], text="ask sleep 3")["ok"])
        record = self.wait(task, "permission")
        self.assertEqual(record["request"], "Asks to run sleep 3")
        with patch.object(roost, "processes", side_effect=AssertionError("guessed")):
            roost.tmux(self.socket, "send-keys", "-t", task["paneId"], "yes", "Enter")
            record = self.wait(task, "running", "Approved")
            self.request("list")
        self.assertNotIn("request", record)
        self.assertEqual(record["activity"], "Running sleep 3")
        record = self.wait(task, "ready", "Stop")
        self.assertNotIn("activity", record)
        # Declining a request runs no hook either.
        self.assertTrue(self.request("send", id=task["id"], text="ask make")["ok"])
        self.wait(task, "permission")
        roost.tmux(self.socket, "send-keys", "-t", task["paneId"], "decline", "Enter")
        self.wait(task, "ready", "Interrupt")
        output = roost.tmux(self.socket, "capture-pane", "-p", "-t", task["paneId"]).stdout
        self.assertIn("FAKE_CLAUDE_READY", output)

    def test_the_probe_is_answered_behind_output_still_going_to_tmux(self):
        task = self.create(programStatus=True, command=[sys.executable, str(FAKE), "--noise"])
        self.wait_for(task, lambda record: record.get("programStatusRun") == record["runId"])

    def test_a_relayed_agent_follows_its_panes_size_and_gets_c_c(self):
        task = self.create(programStatus=True)
        roost.tmux(self.socket, "resize-window", "-t", task["windowId"], "-x", "91", "-y", "23")
        self.assertTrue(self.request("send", id=task["id"], text="size")["ok"])
        self.wait(task, "ready", "Stop")
        output = roost.tmux(self.socket, "capture-pane", "-p", "-t", task["paneId"]).stdout
        self.assertIn("SIZE 91x23", output)
        roost.tmux(self.socket, "send-keys", "-t", task["paneId"], "C-c")
        record = self.wait(task, "failed")
        self.assertEqual(record["exitCode"], -signal.SIGINT)

    def test_resume_can_turn_the_relay_off(self):
        task = self.create(programStatus=True)
        self.assertTrue(self.request("stop", id=task["id"])["ok"])
        self.assertTrue(self.request("resume", id=task["id"], programStatus=False)["ok"])
        record = self.wait(task, "ready")
        self.assertFalse(record["programStatus"])
        self.assertTrue(self.request("send", id=task["id"], text="hello")["ok"])
        record = self.wait(task, "ready", "Stop")
        self.assertNotEqual(record.get("programStatusRun"), record["runId"])

    def test_a_turn_you_stop_leaves_the_agent_waiting_for_you(self):
        # Claude runs no hook for Esc or a declined request; its transcript
        # records the interrupt, which a listing notices.
        task = self.create()
        self.assertTrue(self.request("send", id=task["id"], text="permission")["ok"])
        self.wait(task, "permission")
        store = roost.Store(str(self.state))
        roost.update_hook(store, task["id"], dict(hook_event_name="PermissionRequest", tool_name="Bash",
                                                  tool_input=dict(command="make")))
        record = store.read(task["id"])
        home = self.root / "home"
        transcript = home / ".claude" / "projects" / claude_folder(task["worktree"]) / (record["agentSession"] + ".jsonl")
        transcript.parent.mkdir(parents=True)
        since = roost.parse_time(record["updatedAt"])
        marker = lambda seconds: json.dumps({
            "type": "user", "timestamp": (since + datetime.timedelta(seconds=seconds)).isoformat(),
            "message": {"role": "user", "content": [{"type": "text", "text": "[Request interrupted by user for tool use]"}]}})
        with patch.dict(os.environ, HOME=str(home)):
            transcript.write_text(marker(-60) + "\n")
            self.assertEqual(self.request("list")["result"][0]["status"], "permission")
            transcript.write_text(marker(1) + "\n")
            listed = self.request("list")["result"][0]
        self.assertEqual((listed["status"], listed["lastEvent"]), ("ready", "Interrupt"))
        self.assertNotIn("request", store.read(task["id"]))

    def test_a_working_agent_says_what_it_is_doing(self):
        # The tool it starts, as a phrase the views show beside `running`,
        # until it starts another; nothing once it stops working.
        task = self.create()
        store = roost.Store(str(self.state))
        hook = lambda **payload: roost.update_hook(store, task["id"], payload)
        doing = lambda: store.read(task["id"]).get("activity")
        hook(hook_event_name="UserPromptSubmit", prompt="Fix it")
        self.assertIsNone(doing())
        wt = task["worktree"]
        for tool, arguments, said in (
                ("Bash", dict(command="python3 -m pytest -q"), "Running python3 -m pytest -q"),
                ("Edit", dict(file_path=wt + "/src/notes.py"), "Editing src/notes.py"),
                ("Write", dict(file_path=wt + "/new.py"), "Writing new.py"),
                ("Read", dict(file_path=wt + "/README.md"), "Reading README.md"),
                ("Grep", dict(pattern="def add"), "Searching for def add"),
                ("Glob", dict(pattern="**/*.py"), "Looking for **/*.py"),
                ("WebFetch", dict(url="https://example.com/x"), "Fetching https://example.com/x"),
                ("Agent", dict(description="Review the diff"), "Starting a subagent: Review the diff"),
                ("mcp__roost__propose_task", dict(title="x"), "Using roost's propose_task"),
                ("Frobnicate", {}, "Using Frobnicate")):
            hook(hook_event_name="PreToolUse", tool_name=tool, tool_input=arguments)
            self.assertEqual(doing(), said)
        # Its own notes say nothing of the work: what it was doing stays.
        hook(hook_event_name="PreToolUse", tool_name="TodoWrite", tool_input=dict(todos=[]))
        self.assertEqual(doing(), "Using Frobnicate")
        hook(hook_event_name="PostToolUse", tool_name="Frobnicate")
        self.assertEqual(doing(), "Using Frobnicate")
        # On one line, whatever a command holds, and listed for Emacs.
        hook(hook_event_name="PreToolUse", tool_name="Bash", tool_input=dict(command="make\n\x1b[2Jtest"))
        self.assertEqual(doing(), "Running make [2Jtest")
        self.assertEqual(self.request("list")["result"][0]["activity"], "Running make [2Jtest")
        # Asking, or at rest, it does nothing to speak of.
        hook(hook_event_name="PermissionRequest", tool_name="Bash", tool_input=dict(command="rm -rf build"))
        self.assertIsNone(doing())
        hook(hook_event_name="PreToolUse", tool_name="Bash", tool_input=dict(command="rm -rf build"))
        self.assertEqual(doing(), "Running rm -rf build")
        hook(hook_event_name="Stop")
        self.assertIsNone(doing())

    def test_an_approved_command_shows_running_before_it_ends(self):
        # Claude reports nothing between your approval and the command's end,
        # which for tests or a build can be minutes of `permission`.
        task = self.create()
        self.assertTrue(self.request("send", id=task["id"], text="ask sleep 3 && echo 'it ran'")["ok"])
        record = self.wait(task, "permission")
        self.assertEqual(record["requestCommand"], "sleep 3 && echo 'it ran'")
        self.assertEqual(self.request("list")["result"][0]["status"], "permission")
        roost.tmux(self.socket, "send-keys", "-t", task["paneId"], "yes", "Enter")
        deadline = time.monotonic() + 2.5
        while time.monotonic() < deadline:
            listed = self.request("list")["result"][0]
            if listed["status"] != "permission":
                break
            time.sleep(0.1)
        self.assertEqual((listed["status"], listed["lastEvent"]), ("running", "Approved"))
        self.assertNotIn("request", listed)
        self.assertNotIn("requestCommand", listed)
        self.wait(task, "ready")

    def test_only_the_requested_command_counts_as_approved(self):
        task = dict(requestCommand="grep -r 'TODO' src")
        shell = ("/bin/bash -c source /x/shell-snapshots/snapshot.sh && eval 'grep -r '\"'\"'TODO'\"'\"' src'"
                 " < /dev/null && pwd -P >| /tmp/claude-cwd")
        runner, agent = (10, (1, "python3 remote.py run")), (11, (10, "claude"))
        table = lambda *children: dict([runner, agent, *children])
        self.assertTrue(roost.approved_command_running(task, dict(pid=10), table((12, (11, shell)))))
        # A sandbox can run it a level further down.
        self.assertTrue(roost.approved_command_running(
            task, dict(pid=10), table((12, (11, "bwrap --ro-bind / / bash")), (13, (12, shell)))))
        # Another command, or this one run by something else, is not it.
        self.assertFalse(roost.approved_command_running(
            task, dict(pid=10), table((12, (11, "/bin/bash -c eval 'make test' < /dev/null")))))
        self.assertFalse(roost.approved_command_running(task, dict(pid=10), table((12, (5, shell)))))
        self.assertFalse(roost.approved_command_running(dict(task, requestCommand="ls"), dict(pid=10),
                                                        table((12, (11, "/bin/bash -c eval ls")))))
        self.assertTrue(roost.approved_command_running(dict(task, requestCommand="ls"), dict(pid=10),
                                                       table((12, (11, "/bin/bash -c eval 'ls' < /dev/null")))))
        self.assertFalse(roost.approved_command_running({}, dict(pid=10), table((12, (11, shell)))))
        # A long command, such as a heredoc, is recorded and matched by its start.
        store = roost.Store(str(self.state))
        created = self.create()
        heredoc = "cat > notes.md <<'EOF'\n" + "a line with 'quotes'\n" * 40 + "EOF"
        roost.update_hook(store, created["id"], dict(hook_event_name="PermissionRequest", tool_name="Bash",
                                                     tool_input=dict(command=heredoc)))
        recorded = store.read(created["id"])["requestCommand"]
        self.assertTrue(heredoc.startswith(recorded) and len(recorded) < len(heredoc))
        running = "/bin/bash -c eval '" + heredoc.replace("'", "'\"'\"'") + "' < /dev/null"
        self.assertTrue(roost.approved_command_running(dict(requestCommand=recorded), dict(pid=10),
                                                       table((12, (11, running)))))
        self.assertFalse(roost.approved_command_running(task, dict(pid=None), table((12, (11, shell)))))

    def test_only_the_agents_own_program_counts_as_it_running_elsewhere(self):
        for line, runs in (("claude --resume 1234", True), ("/Users/me/.local/bin/claude", True),
                           ("node /opt/homebrew/bin/claude --resume 1234", True), ("vim claude", False),
                           ("claude-monitor", False), ("node", False), ("python3 fake_claude.py", False)):
            with self.subTest(line=line):
                self.assertIs(roost.runs_program(line, "claude"), runs)
        # ps joins a program's path and arguments with spaces alike.
        tools = self.root / "Agent Tools" / "bin"
        tools.mkdir(parents=True)
        (tools / "claude").write_text("")
        (tools / "cli.js").write_text("")
        for line, runs in (("%s/claude --resume 1234" % tools, True), ("node %s/cli.js claude" % tools, False),
                           ("node %s/claude" % tools, True), ("/bin/cat %s/claude" % tools, False),
                           ("/no such/claude", False)):
            with self.subTest(line=line):
                self.assertIs(roost.runs_program(line, "claude"), runs)
        pane = lambda index, session, task="", dead=False, pid=None: dict(
            window="@%d" % index, index=index, session=session, session_name="roost-" + session[1:],
            dead=dead, task=task, pid=pid)
        task = dict(id="t1", agent="claude", paneId="%0", socket="s", session="roost-1")
        inventory = {"%0": pane(0, "$1", "t1", dead=True), "%1": pane(1, "$1", pid=20),
                     "%2": pane(0, "$2", pid=30)}
        table = {20: (1, "-zsh"), 21: (20, "claude --resume 1234"), 30: (1, "claude")}
        # Sessions a script you run there starts aren't the task's, from a
        # shell or as the window's own command.
        for scripted in ({20: (1, "-zsh"), 21: (20, "make contract-live"), 22: (21, "claude -p hello")},
                         {20: (1, "python3 smoke.py"), 21: (20, "claude -p hello")}):
            with self.subTest(scripted=scripted[20]), patch.object(roost, "processes", return_value=scripted):
                self.assertIsNone(roost.agent_elsewhere(task, inventory, inventory["%0"], [task]))
        with patch.object(roost, "processes", return_value=table):
            self.assertEqual(roost.agent_elsewhere(task, inventory, inventory["%0"], [task]),
                             "window 1 of this task")
            # Followed by its session's name once its own window is gone.
            self.assertEqual(roost.agent_elsewhere(task, {k: v for k, v in inventory.items() if k != "%0"},
                                                   None, [task]),
                             "window 1 of this task")
            # In the pane that has its old pane ID, too, as after tmux restarted.
            self.assertEqual(roost.agent_elsewhere(task, {"%0": pane(0, "$1", pid=20)}, None, [task]),
                             "window 0 of this task")
            # In a session a project's tasks shared, it may be another's,
            # running or stopped.
            shared = dict(inventory, **{"%3": pane(2, "$1", "t2", pid=40)})
            self.assertIsNone(roost.agent_elsewhere(task, shared, inventory["%0"], [task]))
            stopped = dict(task, id="t2", paneId="%9")
            self.assertIsNone(roost.agent_elsewhere(task, inventory, inventory["%0"], [task, stopped]))
            self.assertEqual(roost.agent_elsewhere(task, inventory, inventory["%0"],
                                                   [task, dict(stopped, socket="other")]),
                             "window 1 of this task")
            self.assertIsNone(roost.agent_elsewhere(dict(task, agent="codex"), inventory, inventory["%0"], [task]))
        with patch.object(roost, "processes") as processes:
            self.assertIsNone(roost.agent_elsewhere(task, {"%0": inventory["%0"]}, inventory["%0"], [task]))
            processes.assert_not_called()

    def test_claudes_idle_reminder_is_no_news_for_an_agent_already_waiting(self):
        # A minute after each turn Claude sends idle_prompt; taken as a new
        # event, it made an agent you had seen count as waiting again.
        task = self.create()
        store = roost.Store(str(self.state))
        hook = lambda **payload: roost.update_hook(store, task["id"], payload)
        idle = dict(hook_event_name="Notification", notification_type="idle_prompt")
        for event in (dict(hook_event_name="Stop"), dict(hook_event_name="Stop", background_tasks=[{}]),
                      dict(hook_event_name="StopFailure", error="overloaded")):
            with self.subTest(event=event):
                hook(**event)
                before = store.read(task["id"])
                hook(**idle)
                self.assertEqual(store.read(task["id"]), before)
        # It still recovers a turn whose end went unreported.
        hook(hook_event_name="UserPromptSubmit")
        hook(**idle)
        record = store.read(task["id"])
        self.assertEqual((record["status"], record["lastEvent"]), ("ready", "Notification"))

    def test_compacting_or_clearing_a_conversation_is_not_a_turn_ending(self):
        # Claude compacts by itself mid-turn and reports SessionStart, which
        # flashed a working agent to ready, with a notification.
        task = self.create()
        store = roost.Store(str(self.state))
        hook = lambda **payload: roost.update_hook(store, task["id"], payload)
        hook(hook_event_name="UserPromptSubmit", session_id="s1")
        before = store.read(task["id"])
        hook(hook_event_name="SessionStart", source="compact", session_id="s1")
        self.assertEqual(store.read(task["id"]), before)
        hook(hook_event_name="SessionStart", source="compact", session_id="s2")
        self.assertEqual(store.read(task["id"]), dict(before, agentSession="s2", claudeSession="s2"))
        # /clear ends one conversation and starts the next in the same process.
        hook(hook_event_name="Stop", session_id="s2")
        hook(hook_event_name="SessionEnd", reason="clear", session_id="s2")
        self.assertEqual(store.read(task["id"])["status"], "ready")
        hook(hook_event_name="SessionStart", source="clear", session_id="s3")
        self.assertEqual((store.read(task["id"])["status"], store.read(task["id"])["agentSession"]), ("ready", "s3"))
        hook(hook_event_name="SessionEnd", reason="prompt_input_exit", session_id="s3")
        self.assertEqual(store.read(task["id"])["status"], "exited")

    def test_a_turn_ended_by_an_api_error_says_why_until_the_next_turn(self):
        task = self.create()
        store = roost.Store(str(self.state))
        roost.update_hook(store, task["id"], dict(hook_event_name="StopFailure", error="rate_limit",
                                                  error_details="You've hit your limit\n· resets 3pm"))
        record = store.read(task["id"])
        self.assertEqual((record["status"], record["error"]),
                         ("failed", "Its turn ended on an API error (rate_limit): You've hit your limit · resets 3pm"))
        listed = self.request("list")["result"][0]
        self.assertEqual((listed["status"], listed["live"]), ("failed", True))
        roost.update_hook(store, task["id"], dict(hook_event_name="UserPromptSubmit"))
        self.assertEqual((store.read(task["id"])["status"], store.read(task["id"])["error"]), ("running", None))

    def test_a_permission_request_records_what_it_asks(self):
        task = self.create()
        store = roost.Store(str(self.state))
        hook = lambda **payload: roost.update_hook(store, task["id"], payload)
        hook(hook_event_name="PermissionRequest", tool_name="Bash",
             tool_input=dict(command="cd sub &&\n  make test"))
        self.assertEqual(store.read(task["id"])["request"], "Asks to run cd sub && make test")
        # The notification that follows names no tool, and keeps it.
        hook(hook_event_name="Notification", notification_type="permission_prompt")
        self.assertEqual(store.read(task["id"])["request"], "Asks to run cd sub && make test")
        hook(hook_event_name="PostToolUse", tool_name="Bash", tool_input=dict(command="cd sub &&\n  make test"))
        self.assertNotIn("request", store.read(task["id"]))
        # A prompt reported only by a notification says what its words say,
        # as a sandboxed command's network request does.
        hook(hook_event_name="Notification", notification_type="permission_prompt")
        self.assertEqual(store.read(task["id"])["status"], "permission")
        self.assertNotIn("request", store.read(task["id"]))
        hook(hook_event_name="PreToolUse", tool_name="Bash", tool_input=dict(command="npm install"))
        hook(hook_event_name="Notification", notification_type="permission_prompt",
             message="A sandboxed command\nneeds network access")
        record = store.read(task["id"])
        self.assertEqual((record["status"], record["request"]), ("permission", "A sandboxed command needs network access"))
        self.assertNotIn("requestCommand", record)
        # Another that follows says no more.
        hook(hook_event_name="Notification", notification_type="permission_prompt",
             message="Claude needs your permission")
        self.assertEqual(store.read(task["id"])["request"], "A sandboxed command needs network access")
        hook(hook_event_name="PostToolUse", tool_name="Bash", tool_input=dict(command="npm install"))
        self.assertNotIn("request", store.read(task["id"]))
        hook(hook_event_name="PermissionRequest", tool_name="Write",
             tool_input=dict(file_path=str(Path(task["worktree"]) / "docs" / "notes.md")))
        self.assertEqual(self.request("list")["result"][0]["request"], "Asks to write docs/notes.md")

    def test_a_question_of_an_mcp_server_waits_on_you(self):
        # As Claude Code 2.1.317's source sends them, a form or a link to
        # open, and as a tool of the main agent's, which ends with it.
        store = roost.Store(str(self.state))
        task = self.create()
        hook = lambda **payload: roost.update_hook(store, task["id"], payload) or store.read(task["id"])
        for kind in ("elicitation_dialog", "elicitation_url_dialog"):
            with self.subTest(kind=kind):
                hook(hook_event_name="UserPromptSubmit", prompt="go")
                record = hook(hook_event_name="Notification", notification_type=kind,
                              message="Claude Code needs your input")
                self.assertEqual((record["status"], record["request"]), ("permission", "Claude Code needs your input"))
                self.assertIn("Open the task", self.request("send", id=task["id"], text="hello")["error"])
                # A tool's event may be another tool's: only its answer ends it.
                for event in ("PreToolUse", "PostToolUse"):
                    self.assertEqual(hook(hook_event_name=event, tool_name="Read")["status"], "permission")
                record = hook(hook_event_name="Notification", notification_type="elicitation_response",
                              message='Elicitation response for server "x": accept')
                self.assertEqual(record["status"], "running")
                self.assertNotIn("request", record)
        # With nothing asked it's no news, nor while a tool asks.
        before = store.read(task["id"])
        for kind in ("elicitation_complete", "elicitation_response", "auth_success"):
            self.assertEqual(hook(hook_event_name="Notification", notification_type=kind), before)
        answer = lambda kind: hook(hook_event_name="Notification", notification_type=kind)
        hook(hook_event_name="PermissionRequest", tool_name="Bash", tool_input=dict(command="make"))
        self.assertEqual(answer("elicitation_response")["status"], "permission")
        # An answer, perhaps a subagent's server's, says nothing of a prompt
        # only a notification named, or of one that came beside the question.
        for kind in ("elicitation_response", "elicitation_complete"):
            hook(hook_event_name="UserPromptSubmit", prompt="go")
            hook(hook_event_name="Notification", notification_type="permission_prompt", message="Needs network access")
            self.assertEqual(answer(kind)["status"], "permission")
            self.assertIn("Open the task", self.request("send", id=task["id"], text="hello")["error"])
            hook(hook_event_name="UserPromptSubmit", prompt="go")
            hook(hook_event_name="Notification", notification_type="elicitation_dialog", message="Asks")
            hook(hook_event_name="Notification", notification_type="permission_prompt", message="Needs network access")
            self.assertEqual(answer(kind)["status"], "permission")
        self.assertNotIn("requestQuestion", self.request("list")["result"][0])

    def test_only_the_agent_that_asked_says_its_request_is_over(self):
        store = roost.Store(str(self.state))
        task = self.create()
        hook = lambda **payload: roost.update_hook(store, task["id"], payload) or store.read(task["id"])
        asked = dict(tool_name="Bash", tool_input=dict(command="make deploy", description="Deploy"))
        mine = dict(tool_name="Read", tool_input=dict(file_path="notes.md"))
        theirs = dict(mine, agent_id="a1", agent_type="Explore")

        def asks(**payload):
            hook(hook_event_name="UserPromptSubmit", prompt="go")
            record = hook(hook_event_name="PermissionRequest", **dict(asked, **payload))
            self.assertEqual((record["status"], record["request"]), ("permission", "Asks to run make deploy"))

        def stands(command="make deploy"):
            record = store.read(task["id"])
            self.assertEqual((record["status"], record["lastEvent"], record["request"], record.get("requestCommand")),
                             ("permission", "PermissionRequest", "Asks to run make deploy", command))

        def over(record):
            self.assertEqual(record["status"], "running")
            self.assertFalse({"request", "requestCommand", "requestCall"} & set(record))

        # A subagent's tools, beside the one that asks.
        asks()
        for event in ("PreToolUse", "PostToolUse"):
            hook(hook_event_name=event, **theirs)
            stands()
        self.assertIn("Open the task", self.request("send", id=task["id"], text="also the docs")["error"])
        self.assertNotIn("requestCall", self.request("list")["result"][0])
        over(hook(hook_event_name="PostToolUse", **asked))
        # A tool called together with the one that asks ends beside it.
        asks()
        hook(hook_event_name="PostToolUse", tool_name="Bash", tool_input=dict(command="ls"))
        stands()
        hook(hook_event_name="PostToolUse", **mine)
        stands()
        # Its next tool: the one that asked failed, which runs no hook of ours.
        over(hook(hook_event_name="PreToolUse", **mine))
        # What asked may say more or less of its arguments as it ends, as
        # Codex and the answers to a question do.
        asks()
        over(hook(hook_event_name="PostToolUse", tool_name="Bash", tool_input=dict(command="make deploy")))
        asks()
        over(hook(hook_event_name="PostToolUse", tool_name="Bash", tool_response="done",
                  tool_input=dict(asked["tool_input"], answers=dict(which="that one"))))
        # A subagent's request, as the main agent's tools go on.
        asks(agent_id="a1")
        for event in ("PreToolUse", "PostToolUse"):
            hook(hook_event_name=event, **mine)
            stands(None)
        # The same command running may be the main agent's, not what it asked.
        with patch.object(roost, "approved_command_running", return_value=True):
            self.assertEqual(self.request("list")["result"][0]["status"], "permission")
        over(hook(hook_event_name="PostToolUse", agent_id="a1", **asked))
        # The main agent's own request is seen to start.
        asks()
        with patch.object(roost, "approved_command_running", return_value=True):
            self.assertEqual(self.request("list")["result"][0]["status"], "running")
        # A request a notification named: only the main agent's tools say.
        hook(hook_event_name="UserPromptSubmit", prompt="go")
        hook(hook_event_name="Notification", notification_type="permission_prompt", message="Needs network access")
        self.assertEqual(hook(hook_event_name="PostToolUse", **theirs)["status"], "permission")
        over(hook(hook_event_name="PostToolUse", **mine))
        # A request of another agent's, as the main agent's tools go on, and
        # after a request of the main agent's or a subagent's, whose tool's
        # end says nothing of it, with its words or without.
        hook(hook_event_name="UserPromptSubmit", prompt="go")
        record = hook(hook_event_name="Notification", notification_type="agent_needs_input", message="a1 waits")
        self.assertEqual(record["request"], "a1 waits")
        self.assertEqual(hook(hook_event_name="PostToolUse", **mine)["status"], "permission")
        self.assertEqual(hook(hook_event_name="PreToolUse", **mine)["status"], "permission")
        for first, words in ((dict(agent_id="a1"), dict(message="a1 asks")), (dict(agent_id="a1"), {}),
                             ({}, dict(message="a teammate asks")), ({}, {})):
            hook(hook_event_name="UserPromptSubmit", prompt="go")
            hook(hook_event_name="PermissionRequest", **dict(asked, **first))
            hook(hook_event_name="Notification", notification_type="worker_permission_prompt", **words)
            self.assertEqual(hook(hook_event_name="PostToolUse", **mine)["status"], "permission")
            self.assertEqual(hook(hook_event_name="PostToolUse", **dict(asked, **first))["status"], "permission")
            self.assertIn("Open the task", self.request("send", id=task["id"], text="also the docs")["error"])
        # What ends a turn ends it whoever asked.
        asks()
        self.assertEqual(hook(hook_event_name="Stop")["status"], "ready")
        asks()
        over(hook(hook_event_name="UserPromptSubmit", prompt="never mind"))

    def test_two_requests_at_once_stand_until_the_turn_ends(self):
        store = roost.Store(str(self.state))
        task = self.create()
        hook = lambda **payload: roost.update_hook(store, task["id"], payload) or store.read(task["id"])
        bash = dict(tool_name="Bash", tool_input=dict(command="make deploy"))
        asks = dict(main=dict(hook_event_name="PermissionRequest", **bash),
                    subagent=dict(hook_event_name="PermissionRequest", agent_id="a1", **bash),
                    worker=dict(hook_event_name="Notification", notification_type="worker_permission_prompt",
                                message="a teammate asks"),
                    worker_saying_nothing=dict(hook_event_name="Notification",
                                               notification_type="worker_permission_prompt"),
                    question=dict(hook_event_name="Notification", notification_type="elicitation_dialog",
                                  message="Claude Code needs your input"),
                    link=dict(hook_event_name="Notification", notification_type="elicitation_url_dialog",
                              message="Claude Code needs your input"))
        # A subagent's, or another agent's, may still be on screen once the
        # main agent's turn is over.
        others = {"subagent", "worker", "worker_saying_nothing"}
        left = [dict(id="a1", type="local_agent", status="running")]
        nothing_left = dict(background_tasks=[], session_crons=[])
        for first, second in itertools.permutations(asks, 2):
            ends = [("Stop", nothing_left, "ready"), ("UserPromptSubmit", dict(prompt="go on"), "running")]
            if not {first, second} & others:
                # Both the main agent's: its turn's end ends them, whatever
                # it leaves, and whether or not it says.
                ends += [("Stop", dict(background_tasks=left), "background"), ("Stop", {}, "ready")]
            for end, fields, status in ends:
                with self.subTest(first=first, second=second, end=end, fields=fields):
                    hook(hook_event_name="UserPromptSubmit", prompt="go")
                    hook(**asks[first])
                    hook(**asks[second])
                    if {first, second} & others:
                        # A turn that ends with work left, or doesn't say
                        # what it leaves, or starts on Claude's own notice.
                        for event in (dict(hook_event_name="Stop", background_tasks=left), dict(hook_event_name="Stop"),
                                      dict(hook_event_name="UserPromptSubmit", source="system",
                                           prompt="<task-notification>\n<status>completed</status>\n</task-notification>")):
                            self.assertEqual(hook(**event)["status"], "permission", event)
                    for event in (dict(hook_event_name="PostToolUse", **bash),
                                  dict(hook_event_name="PostToolUse", agent_id="a1", **bash),
                                  dict(hook_event_name="PreToolUse", tool_name="Read"),
                                  dict(hook_event_name="PreToolUse", tool_name="Read", agent_id="a1"),
                                  dict(hook_event_name="Notification", notification_type="elicitation_response"),
                                  dict(hook_event_name="Notification", notification_type="elicitation_complete")):
                        self.assertEqual(hook(**event)["status"], "permission", event)
                    # The poll sees no approval of what asked, whatever runs.
                    with patch.object(roost, "approved_command_running", return_value=True):
                        self.assertEqual(self.request("list")["result"][0]["status"], "permission")
                    self.assertIn("Open the task", self.request("send", id=task["id"], text="hello")["error"])
                    record = hook(hook_event_name=end, **fields)
                    self.assertEqual(record["status"], status)
                    self.assertFalse({"request", "requestCommand", "requestCall", "requestQuestion"} & set(record))
        # The notification that follows a request is no second one.
        hook(hook_event_name="UserPromptSubmit", prompt="go")
        hook(**asks["main"])
        hook(hook_event_name="Notification", notification_type="permission_prompt", message="Claude needs you")
        self.assertEqual(store.read(task["id"])["requestCommand"], "make deploy")
        self.assertEqual(hook(hook_event_name="PostToolUse", **bash)["status"], "running")

    def test_the_order_of_a_request_and_another_agents_tool_makes_no_difference(self):
        store = roost.Store(str(self.state))
        task = self.create()
        hook = lambda **payload: roost.update_hook(store, task["id"], payload)
        request = dict(hook_event_name="PermissionRequest", tool_name="Bash", tool_input=dict(command="make"))
        other = dict(hook_event_name="PostToolUse", tool_name="Read", agent_id="a1")
        for events in ((request, other), (other, request)):
            hook(hook_event_name="UserPromptSubmit", prompt="go")
            for event in events:
                hook(**event)
            self.assertEqual(store.read(task["id"])["status"], "permission")

    def test_a_subagents_request_outlasts_the_main_agents_turn(self):
        # As Claude Code 2.1.319 sent them in manual mode: two subagents in
        # the background, one asking before it writes a file as the other
        # reads on, and the main agent's turn ending beside them.
        store = roost.Store(str(self.state))
        task = self.create()
        hook = lambda **payload: roost.update_hook(store, task["id"], payload) or store.read(task["id"])
        a = dict(agent_id="a3f1c0d2e4b5a697", agent_type="general-purpose")
        b = dict(agent_id="ab7e61f09c2d4e58", agent_type="Explore")
        write = dict(tool_name="Write", tool_input=dict(file_path=str(Path(task["worktree"]) / "a.txt"), content="a\n"))
        read = dict(tool_name="Read", tool_input=dict(file_path=str(Path(task["worktree"]) / "hello")))
        left = [dict(id=agent["agent_id"], type="local_agent", status="running", agent_type=agent["agent_type"])
                for agent in (a, b)]
        note = dict(hook_event_name="UserPromptSubmit",
                    prompt="<task-notification>\n<task-id>%s</task-id>\n<status>completed</status>\n"
                           "</task-notification>" % b["agent_id"])

        def waits(record):
            self.assertEqual((record["status"], record.get("request")), ("permission", "Asks to write a.txt"))

        def asks():
            hook(hook_event_name="UserPromptSubmit", prompt="go", source="user")
            waits(hook(hook_event_name="PermissionRequest", **write, **a))
            waits(hook(hook_event_name="PreToolUse", tool_use_id="toolu_b1", **read, **b))
            waits(hook(hook_event_name="Notification", notification_type="permission_prompt",
                       message="Claude needs your permission to use Write"))
            waits(hook(hook_event_name="PreToolUse", tool_use_id="toolu_b2", **read, **b))
            record = hook(hook_event_name="Stop", background_tasks=left, session_crons=[],
                          last_assistant_message="Both are at work.")
            waits(record)
            # The turn's end still says what it replied.
            self.assertEqual(record["lastReply"], "Both are at work.")

        def over(record, status="running"):
            self.assertEqual(record["status"], status)
            self.assertFalse({"request", "requestCommand", "requestCall"} & set(record))

        asks()
        self.assertEqual(self.request("list")["result"][0]["status"], "permission")
        self.assertIn("Open the task", self.request("send", id=task["id"], text="also the docs")["error"])
        # Nothing of the other subagent's says it is over: its tools, its
        # end, the turn Claude Code starts by itself on the notice of that
        # end, whether or not it says who sent it, nor that turn's end while
        # the one that asks is still at work. Nor does a tool you stopped.
        waits(hook(hook_event_name="PostToolUse", tool_use_id="toolu_b2", **read, **b))
        waits(hook(hook_event_name="SubagentStop", **b))
        waits(hook(source="system", **note))
        waits(hook(**note))
        waits(hook(hook_event_name="PreToolUse", tool_use_id="toolu_1", **read))
        waits(hook(hook_event_name="Stop", background_tasks=left[:1], session_crons=[]))
        waits(hook(hook_event_name="PostToolUseFailure", tool_use_id="toolu_a1", error="Interrupted",
                   is_interrupt=True, **write, **a))
        # An older Claude Code doesn't say what its turn left: unsure, it stands.
        waits(hook(hook_event_name="Stop"))
        # What the subagent that asked does next says it is over: the end of
        # what it asked for, done or failed, its next tool, or its own end.
        over(hook(hook_event_name="PostToolUse", tool_use_id="toolu_a1", **write, **a))
        for event in (dict(hook_event_name="PostToolUseFailure", tool_use_id="toolu_a1", error="EACCES", **write, **a),
                      dict(hook_event_name="PreToolUse", tool_use_id="toolu_a2", **read, **a),
                      dict(hook_event_name="SubagentStop", **a)):
            with self.subTest(event=event["hook_event_name"]):
                asks()
                over(hook(**event))
        # So does a prompt of yours, which its prompt on screen would not
        # let you send, a turn that ends with nothing left in the
        # background, and leaving Claude.
        for event, status in ((dict(hook_event_name="UserPromptSubmit", prompt="never mind", source="user"), "running"),
                              (dict(hook_event_name="UserPromptSubmit", prompt="never mind"), "running"),
                              (dict(hook_event_name="Stop", background_tasks=[], session_crons=[]), "ready"),
                              (dict(hook_event_name="SessionEnd", reason="prompt_input_exit"), "exited")):
            with self.subTest(event=event):
                asks()
                over(hook(**event), status)
        # A record from an older helper doesn't say who asked: the turn's
        # end ends its request, as it did.
        asks()
        record = store.read(task["id"])
        del record["requestCall"]
        store.save(record)
        over(hook(hook_event_name="Stop", background_tasks=left), "background")

    def test_a_subagents_request_among_several_outlasts_the_main_agents_turn(self):
        # A subagent asks, then the main agent beside it. You answer the
        # main agent's, and its turn ends with the subagent still asking:
        # the task read `background`, the subagent's prompt on screen. From
        # the model of who asks, test/formal/agent_status/SubagentAsks.tla.
        store = roost.Store(str(self.state))
        task = self.create()
        hook = lambda **payload: roost.update_hook(store, task["id"], payload) or store.read(task["id"])
        a = dict(agent_id="a3f1c0d2e4b5a697", agent_type="general-purpose")
        write = dict(tool_name="Write", tool_input=dict(file_path=str(Path(task["worktree"]) / "a.txt"), content="a\n"))
        make = dict(tool_name="Bash", tool_input=dict(command="make"))
        left = [dict(id=a["agent_id"], type="local_agent", status="running", agent_type=a["agent_type"])]

        def asks(*order):
            hook(hook_event_name="UserPromptSubmit", prompt="go", source="user")
            for who in order:
                hook(hook_event_name="PermissionRequest", **(dict(write, **a) if who == "subagent" else make))
            self.assertEqual(store.read(task["id"])["requestCall"], dict(agent="another agent", beside=True))
            # You answer the main agent's.
            self.assertEqual(hook(hook_event_name="PostToolUse", **make)["status"], "permission")

        for order in (("subagent", "main"), ("main", "subagent")):
            with self.subTest(order=order):
                asks(*order)
                # The main agent's turn ends, the subagent's prompt on screen.
                record = hook(hook_event_name="Stop", background_tasks=left, session_crons=[])
                self.assertEqual(record["status"], "permission")
                self.assertIn(record["request"], ("Asks to run make", "Asks to write a.txt"))
                self.assertIn("Open the task", self.request("send", id=task["id"], text="hello")["error"])
                # Nor does the turn Claude starts on its own notice end it,
                # nor that turn's end while work is left.
                self.assertEqual(hook(hook_event_name="UserPromptSubmit", source="system",
                                      prompt="<task-notification>\n</task-notification>")["status"], "permission")
                self.assertEqual(hook(hook_event_name="Stop", background_tasks=left)["status"], "permission")
                # A turn that leaves nothing ends it: nobody is there to ask.
                record = hook(hook_event_name="Stop", background_tasks=[], session_crons=[])
                self.assertEqual(record["status"], "ready")
                self.assertFalse({"request", "requestCall"} & set(record))
        # A third request beside them keeps that a subagent is among them.
        asks("subagent", "main")
        hook(hook_event_name="PermissionRequest", **make)
        self.assertEqual(store.read(task["id"])["requestCall"], dict(agent="another agent", beside=True))
        self.assertEqual(hook(hook_event_name="Stop", background_tasks=left)["status"], "permission")
        # A prompt of yours ends it, as a prompt on screen would not let you send one.
        self.assertEqual(hook(hook_event_name="UserPromptSubmit", prompt="never mind", source="user")["status"], "running")
        # Two of the main agent's own, one after the other, end with its
        # turn whatever it leaves, as before.
        hook(hook_event_name="UserPromptSubmit", prompt="go", source="user")
        hook(hook_event_name="PermissionRequest", **make)
        hook(hook_event_name="PermissionRequest", **write)
        self.assertEqual(store.read(task["id"])["requestCall"], dict(agent="another agent"))
        self.assertEqual(hook(hook_event_name="Stop", background_tasks=left)["status"], "background")
        # A record from an older helper doesn't say who was among them:
        # the turn's end ends them, as it did.
        asks("subagent", "main")
        record = store.read(task["id"])
        record["requestCall"] = dict(agent="another agent")
        store.save(record)
        self.assertEqual(hook(hook_event_name="Stop", background_tasks=left)["status"], "background")

    def test_the_main_agents_request_ends_with_its_turn(self):
        store = roost.Store(str(self.state))
        task = self.create()
        hook = lambda **payload: roost.update_hook(store, task["id"], payload) or store.read(task["id"])
        asked = dict(tool_name="Bash", tool_input=dict(command="make deploy"))
        left = [dict(id="a3f1c0d2e4b5a697", type="local_agent", status="running")]

        def asks():
            hook(hook_event_name="UserPromptSubmit", prompt="go")
            record = hook(hook_event_name="PermissionRequest", **asked)
            self.assertEqual((record["status"], record["request"]), ("permission", "Asks to run make deploy"))

        def over(record, status):
            self.assertEqual(record["status"], status)
            self.assertFalse({"request", "requestCommand", "requestCall"} & set(record))

        # Its turn's end ends what it asked, whatever it leaves in the
        # background, as does a prompt, Claude Code's own included, and the
        # failure of what it asked for.
        for event, status in ((dict(hook_event_name="Stop"), "ready"),
                              (dict(hook_event_name="Stop", background_tasks=left), "background"),
                              (dict(hook_event_name="UserPromptSubmit", source="system",
                                    prompt="<task-notification>\n<status>completed</status>\n</task-notification>"),
                               "running"),
                              (dict(hook_event_name="PostToolUseFailure", error="Exit code 2", **asked), "running")):
            with self.subTest(event=event):
                asks()
                over(hook(**event), status)
        # A subagent's end, another tool's failure and a tool you stopped
        # say nothing of it.
        asks()
        for event in (dict(hook_event_name="SubagentStop", agent_id="a3f1c0d2e4b5a697", agent_type="Explore",
                           last_assistant_message="Found it."),
                      dict(hook_event_name="PostToolUseFailure", tool_name="Read", tool_input=dict(file_path="gone"),
                           error="File does not exist."),
                      dict(hook_event_name="PostToolUseFailure", error="Interrupted", is_interrupt=True, **asked)):
            record = hook(**event)
            self.assertEqual((record["status"], record["request"], record["lastEvent"]),
                             ("permission", "Asks to run make deploy", "PermissionRequest"))
        # With nothing asked, a subagent's end is no news, nor its reply the
        # task's, nor is a tool's failure.
        hook(hook_event_name="Stop", last_assistant_message="Done.")
        before = store.read(task["id"])
        self.assertEqual(hook(hook_event_name="SubagentStop", agent_id="a3f1c0d2e4b5a697", agent_type="Explore",
                              last_assistant_message="Found it."), before)
        self.assertEqual(hook(hook_event_name="PostToolUseFailure", error="Exit code 2", **asked), before)

    def test_codex_keeps_a_request_while_a_subagents_tool_runs(self):
        with tempfile.TemporaryDirectory() as root:
            store = roost.Store(root)
            store.save(dict(id="0" * 16, agent="codex", worktree=root, status="running", runId="run"))
            hook = lambda **payload: roost.update_hook(store, "0" * 16, dict(cwd=root, **payload), "run")
            # As codex-0.163.0.jsonl has them: the request says more of the
            # command than its tool's end.
            hook(hook_event_name="PermissionRequest", tool_name="Bash",
                 tool_input=dict(command="touch approved.txt", description="May I?"))
            hook(hook_event_name="PostToolUse", tool_name="Bash", tool_input=dict(command="ls"), agent_id="t2",
                 agent_type="worker")
            self.assertEqual(store.read("0" * 16)["status"], "permission")
            hook(hook_event_name="PostToolUse", tool_name="Bash", tool_input=dict(command="touch approved.txt"))
            self.assertEqual(store.read("0" * 16)["status"], "running")
            # Its turn's end ends a request whoever asked, as before.
            hook(hook_event_name="PermissionRequest", tool_name="Bash", tool_input=dict(command="ls"), agent_id="t2",
                 agent_type="worker")
            hook(hook_event_name="Stop")
            self.assertEqual(store.read("0" * 16)["status"], "ready")

    def test_dirty_tracked_and_untracked_work_blocks_cleanup(self):
        task = self.create()
        wt = Path(task["worktree"])
        (wt / "untracked").write_text("must survive\n")
        self.assertFalse(self.request("retire", id=task["id"])["ok"])
        self.assertTrue((wt / "untracked").exists())
        self.assertTrue(self.request("stop", id=task["id"])["ok"])
        (wt / "hello").write_text("changed\n")
        self.assertFalse(self.request("merge", id=task["id"])["ok"])
        self.assertEqual(self.git("show", "HEAD:hello"), "base")

    def test_unmerged_commits_preserved_then_merge_and_retire(self):
        task = self.create()
        wt = Path(task["worktree"])
        (wt / "hello").write_text("changed\n")
        self.git("add", ".", cwd=wt)
        self.git("commit", "-m", "fix", cwd=wt)
        self.assertFalse(self.request("retire", id=task["id"])["ok"])
        self.assertTrue(wt.exists())
        self.assertTrue(self.request("merge", id=task["id"])["ok"])
        self.assertEqual((self.repo / "hello").read_text(), "changed\n")
        self.assertFalse(wt.exists())

    def allow_local_submodules(self):
        """Let Git clone a submodule from a folder, as the tests' are, which
        it refuses since 2.38.1 unless told to: in the runners too, which
        tmux starts with the environment it started with."""
        count = int(os.environ.get("GIT_CONFIG_COUNT") or 0)
        patcher = patch.dict(os.environ, {"GIT_CONFIG_COUNT": str(count + 1),
                                          "GIT_CONFIG_KEY_%d" % count: "protocol.file.allow",
                                          "GIT_CONFIG_VALUE_%d" % count: "always"})
        patcher.start()
        self.addCleanup(patcher.stop)

    def library(self, name, *submodules):
        """A repository NAME, with a commit, and SUBMODULES, folders of
        others, added as submodules of the same names, then a commit after
        those, so that its tip is not the commit a superproject records."""
        library = self.root / name
        roost.git(self.root, "init", "-q", "-b", "main", str(library))
        commit = lambda message: roost.git(library, "-c", "user.name=T", "-c", "user.email=t@example.invalid",
                                           "commit", "-q", "--allow-empty", "-m", message)
        commit(name)
        for submodule in submodules:
            roost.git(library, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(submodule),
                      submodule.name)
            commit("Add " + submodule.name)
        return library

    def add_submodule(self, library=None, path="lib"):
        """Commit a submodule PATH to the primary checkout, cloned from
        LIBRARY, or a library of its own, which is its remote."""
        self.allow_local_submodules()
        library = library or self.library("library")
        self.git("-c", "protocol.file.allow=always", "submodule", "add", "-q", str(library), path)
        self.git("commit", "-qm", "Add " + path)

    def recorded(self, top, path):
        """The commit TOP records for its submodule PATH, and the one checked out there."""
        return self.git("rev-parse", "HEAD:" + path, cwd=top), self.git("rev-parse", "HEAD", cwd=top / path)

    def test_a_new_task_checks_out_its_submodules_nested_ones_too(self):
        inner = self.library("inner")
        library = self.library("library", inner)
        self.add_submodule(library)
        # Their tips move on, past what the task's branch records.
        for repository in (inner, library):
            roost.git(repository, "-c", "user.name=T", "-c", "user.email=t@example.invalid",
                      "commit", "-q", "--allow-empty", "-m", "later")
        config = self.git("config", "--get-regexp", "^submodule")
        task = self.create()
        wt = Path(task["worktree"])
        for top, path in ((wt, "lib"), (wt / "lib", "inner")):
            recorded, checked_out = self.recorded(top, path)
            self.assertEqual(checked_out, recorded, path)
        self.assertIs(roost.Store(str(self.state)).read(task["id"])["submodulesComplete"], True)
        self.assertEqual(self.git("status", "--porcelain", cwd=wt), "")
        # The primary checkout's are as they were.
        self.assertEqual(self.git("config", "--get-regexp", "^submodule"), config)
        # A nested one that can't be fetched stops the next, and says where.
        inner.rename(inner.with_name("inner gone"))
        reply = self.request("create", directory=str(self.repo), name="nested", socket=self.socket,
                             command=[sys.executable, str(FAKE)])
        failed = self.wait(reply["result"], "failed")
        self.assertEqual(failed["error"], "Could not check out a submodule in lib; resuming the task tries again")
        inner.with_name("inner gone").rename(inner)
        self.wait_for_pane_exit(failed)
        self.assertTrue(self.request("resume", id=failed["id"])["ok"])
        self.wait(failed, "ready")
        self.assertEqual(*self.recorded(Path(failed["worktree"]) / "lib", "inner"))
        # Retiring takes them with it, as they hold nothing new.
        for done in (task, failed):
            reply = self.request("retire", id=done["id"])
            self.assertTrue(reply["ok"], reply)
            self.assertFalse(Path(done["worktree"]).exists())

    def test_a_submodule_that_cannot_be_fetched_stops_the_task_and_resuming_checks_it_out(self):
        self.add_submodule()
        library = self.root / "library"
        library.rename(self.root / "moved")
        reply = self.request("create", directory=str(self.repo), name="fetch", socket=self.socket,
                             setup="touch setup-ran", command=[sys.executable, str(FAKE)])
        task = self.wait(reply["result"], "failed")
        self.assertEqual(task["error"], "Could not check out the submodule lib; resuming the task tries again")
        self.assertIs(task["submodulesComplete"], False)
        wt = Path(task["worktree"])
        # Not the setup, which may need it.
        self.assertFalse((wt / "setup-ran").exists())
        self.wait_for_pane_exit(task)
        # On its screen, after what Git said, which names where it looked.
        screen = roost.tmux(self.socket, "capture-pane", "-p", "-J", "-S", "-", "-t", task["paneId"]).stdout
        self.assertIn(str(library), screen)
        self.assertIn("Roost: Could not check out the submodule lib", screen)
        (self.root / "moved").rename(library)
        self.assertTrue(self.request("resume", id=task["id"])["ok"])
        self.assertIs(self.wait(task, "ready")["submodulesComplete"], True)
        self.assertEqual(*self.recorded(wt, "lib"))
        self.assertTrue((wt / "setup-ran").exists())
        # Once only.
        self.request("stop", id=task["id"])
        library.rename(self.root / "moved")
        self.assertTrue(self.request("resume", id=task["id"])["ok"])
        self.wait(task, "ready")

    def test_a_task_whose_submodule_could_not_be_fetched_retires(self):
        self.add_submodule()
        (self.root / "library").rename(self.root / "moved")
        reply = self.request("create", directory=str(self.repo), name="fetch", socket=self.socket,
                             command=[sys.executable, str(FAKE)])
        task = self.wait(reply["result"], "failed")
        self.wait_for_pane_exit(task)
        # Git left its folder for submodules, with nothing in it.
        retired = self.request("retire", id=task["id"])
        self.assertTrue(retired["ok"], retired)
        self.assertFalse(Path(task["worktree"]).exists())
        self.assertEqual(self.task_branches(), [])

    def test_a_new_task_leaves_out_the_submodules_the_repository_has_not_initialized(self):
        self.add_submodule()
        self.add_submodule(self.library("big"), "big")
        # One the index has, and .gitmodules doesn't name.
        self.git("update-index", "--add", "--cacheinfo", "160000,%s,orphan" % self.git("rev-parse", "HEAD"))
        self.git("commit", "-qm", "Orphan")
        # Taken out of the primary checkout, as to save room.
        self.git("submodule", "deinit", "-q", "big")
        task = self.create()
        wt = Path(task["worktree"])
        self.assertEqual(*self.recorded(wt, "lib"))
        self.assertEqual(list((wt / "big").iterdir()), [])
        self.assertEqual(list((wt / "orphan").iterdir()), [])
        # Still left out there, where `--init` would have put it back.
        self.assertEqual(self.git("config", "--get-regexp", "^submodule").splitlines(),
                         ["submodule.lib.url " + str(self.root / "library"), "submodule.lib.active true"])
        # Turned off too, the one it has initialized: none.
        self.git("config", "submodule.lib.active", "false")
        task = self.create(name="off")
        wt = Path(task["worktree"])
        self.assertEqual((list((wt / "lib").iterdir()), list((wt / "big").iterdir())), ([], []))
        self.assertNotIn("submodule.big", self.git("config", "--get-regexp", "^submodule"))
        # Where it has initialized none, each, but one turned off.
        self.git("submodule", "deinit", "-q", "lib")
        self.git("config", "submodule.lib.active", "false")
        task = self.create(name="none")
        wt = Path(task["worktree"])
        self.assertEqual(*self.recorded(wt, "big"))
        self.assertEqual(list((wt / "lib").iterdir()), [])
        self.assertEqual(self.git("config", "submodule.lib.active"), "false")

    def test_a_task_cut_short_checks_out_what_it_chose_at_first(self):
        # Where the repository has initialized none, as in a plain clone.
        self.add_submodule()
        self.add_submodule(self.library("big"), "big")
        self.git("submodule", "deinit", "-q", "--all")
        (self.root / "big").rename(self.root / "moved")
        reply = self.request("create", directory=str(self.repo), name="cut", socket=self.socket,
                             command=[sys.executable, str(FAKE)])
        task = self.wait(reply["result"], "failed")
        self.assertIs(task["allSubmodules"], True)
        # As if stopped before Git initialized big: lib's, initialized,
        # would otherwise leave big out.
        self.git("config", "--remove-section", "submodule.big")
        self.wait_for_pane_exit(task)
        (self.root / "moved").rename(self.root / "big")
        self.assertTrue(self.request("resume", id=task["id"])["ok"])
        self.wait(task, "ready")
        for path in ("lib", "big"):
            self.assertEqual(*self.recorded(Path(task["worktree"]), path))

    def test_a_task_started_while_another_fetches_checks_out_every_submodule(self):
        # Where the repository has initialized none, as in a plain clone. The
        # first task's fetch of lib, which takes a while, is no sign that
        # you chose lib alone.
        self.add_submodule()
        self.add_submodule(self.library("big"), "big")
        self.git("submodule", "deinit", "-q", "--all")
        fetching, go = self.root / "fetching", self.root / "go"
        template = self.root / "template"
        (template / "hooks").mkdir(parents=True)
        hook = template / "hooks" / "post-checkout"
        hook.write_text("#!/bin/sh\ntouch %s\nuntil [ -e %s ]; do sleep 0.05; done\n"
                        % (shlex.quote(str(fetching)), shlex.quote(str(go))))
        hook.chmod(0o755)
        start = lambda name: self.request("create", directory=str(self.repo), name=name, socket=self.socket,
                                          command=[sys.executable, str(FAKE)])["result"]
        # Git makes each submodule's repository from it, in the runners too.
        with patch.dict(os.environ, {"GIT_TEMPLATE_DIR": str(template)}):
            first = start("first")
            deadline = time.monotonic() + 8
            while not fetching.exists() and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertTrue(fetching.exists())
            second = start("second")
            time.sleep(1)
            go.touch()
        for task in (first, second):
            self.wait(task, "ready")
            for path in ("lib", "big"):
                self.assertEqual(*self.recorded(Path(task["worktree"]), path))

    def test_a_relative_submodule_url_means_what_it_does_in_the_primary_checkout(self):
        # Git reads one from the remote the branch tracks, and a task's tracks
        # none; with no origin, from the folder it runs in, the worktree, and
        # keeps the result in the config the primary checkout shares.
        self.allow_local_submodules()
        library = self.library("library")
        head = roost.git(library, "rev-parse", "HEAD").stdout.strip()
        (self.repo / ".gitmodules").write_text('[submodule "lib"]\n\tpath = lib\n\turl = ../library\n')
        self.git("add", ".gitmodules")
        self.git("update-index", "--add", "--cacheinfo", "160000,%s,lib" % head)
        self.git("commit", "-qm", "Add lib")

        def checks_out():
            task = self.create()
            self.assertEqual(*self.recorded(Path(task["worktree"]), "lib"))
            self.assertEqual(Path(self.git("config", "submodule.lib.url")).resolve(), library.resolve())
            self.request("stop", id=task["id"])
            self.git("config", "--remove-section", "submodule.lib")
        for remote in ("github", "gitlab"):
            roost.git(self.root, "init", "-q", "--bare", str(self.root / (remote + ".git")))
            self.git("remote", "add", remote, str(self.root / (remote + ".git")))
        self.git("push", "-q", "-u", "github", "main")
        checks_out()
        # With no remote at all, from the primary checkout.
        self.git("remote", "remove", "github")
        self.git("remote", "remove", "gitlab")
        checks_out()
        # With origin elsewhere, from the remote the primary checkout's branch tracks.
        origin = self.root / "elsewhere" / "fork.git"
        origin.parent.mkdir()
        roost.git(self.root, "init", "-q", "--bare", str(origin))
        roost.git(self.root, "init", "-q", "--bare", str(self.root / "upstream.git"))
        self.git("remote", "add", "origin", str(origin))
        self.git("remote", "add", "upstream", str(self.root / "upstream.git"))
        self.git("push", "-q", "-u", "upstream", "main")
        checks_out()
        # The usual case, a clone: only `git submodule` itself reads it.
        self.git("remote", "remove", "origin")
        self.git("remote", "rename", "upstream", "origin")
        checks_out()

    def test_git_that_would_run_a_command_gitmodules_names_leaves_submodules_out(self):
        self.add_submodule()
        worktree = self.root / "worktree"
        self.git("worktree", "add", "-q", "--detach", str(worktree))
        with patch.object(roost, "version_of", return_value=(2, 24, 0)):
            roost.check_out_submodules(worktree, os.environ)
        self.assertEqual(list((worktree / "lib").iterdir()), [])
        roost.check_out_submodules(worktree, os.environ)
        self.assertEqual(*self.recorded(worktree, "lib"))

    def test_submodules_with_hostile_names_check_out_and_run_nothing(self):
        marks = Path(tempfile.mkdtemp(prefix="roostmarks", dir="/tmp"))
        self.addCleanup(shutil.rmtree, marks, True)
        path = "x $(touch %s) it's #[1]" % (marks / "path")
        self.add_submodule(path=path)
        # One it names, read as a pattern, which the repository turned off.
        other = path.replace("[1]", "1")
        self.add_submodule(self.library("other"), other)
        self.git("config", "submodule.%s.active" % other, "false")
        task = self.create()
        self.assertEqual(*self.recorded(Path(task["worktree"]), path))
        self.assertEqual(list((Path(task["worktree"]) / other).iterdir()), [])
        # A command .gitmodules names, which Git refuses to run.
        self.git("config", "-f", ".gitmodules", "submodule.%s.update" % path, "!touch " + str(marks / "update"))
        self.git("commit", "-qam", "Update by a command")
        reply = self.request("create", directory=str(self.repo), name="update", socket=self.socket,
                             command=[sys.executable, str(FAKE)])
        failed = self.wait(reply["result"], "failed")
        self.assertEqual(failed["error"], "Could not check out the submodule %s; resuming the task tries again" % path)
        self.assertEqual(list(marks.iterdir()), [])

    def check_out_submodules(self, worktree):
        self.git("-c", "protocol.file.allow=always", "submodule", "update", "-q", "--init", cwd=worktree)

    def commit_in_submodule(self, worktree, message="in lib"):
        self.git("-c", "user.name=T", "-c", "user.email=t@example.invalid",
                 "commit", "-q", "--allow-empty", "-m", message, cwd=worktree / "lib")

    def test_retire_removes_submodules_its_agent_checked_out_to_build(self):
        # Git will not remove them without --force, which Roost used to
        # leave to you.
        self.add_submodule()
        task = self.create()
        wt = Path(task["worktree"])
        self.check_out_submodules(wt)
        reply = self.request("retire", id=task["id"])
        self.assertTrue(reply["ok"], reply)
        self.assertFalse(wt.exists())
        self.assertNotIn(task["paneId"], roost.pane_inventory(self.socket) or {})

    def test_retire_refuses_while_a_submodule_holds_commits_no_remote_has(self):
        self.add_submodule()
        task = self.create()
        wt = Path(task["worktree"])
        self.check_out_submodules(wt)
        # Its agent commits in lib, on a detached HEAD, and in the task.
        self.commit_in_submodule(wt)
        self.git("commit", "-qam", "Use the new lib", cwd=wt)
        main = self.git("rev-parse", "main")
        # Before merging, which would leave main naming a commit only
        # this worktree has, and before stopping the agent.
        error = self.request("merge", id=task["id"])["error"]
        self.assertIn("lib holds 1 commit not on its remote", error)
        self.assertNotIn("git worktree remove", error)
        self.assertEqual(self.git("rev-parse", "main"), main)
        self.assertTrue(wt.exists())
        self.assertIn(task["paneId"], roost.pane_inventory(self.socket))
        # With the task's own commit on another branch, as once pushed,
        # discarding loses only the one in lib, and must say so.
        self.git("branch", "pushed", task["branch"])
        told = self.request("discard", id=task["id"], dryRun=True)["result"]["discard"]
        self.assertEqual((told["commits"], told["submoduleCommits"], told["changes"]), (0, 1, 0))
        # Pushed from there, nothing would be lost.
        self.git("push", "-q", "origin", "HEAD:refs/heads/fix", cwd=wt / "lib")
        reply = self.request("merge", id=task["id"])
        self.assertTrue(reply["ok"], reply)
        self.assertFalse(wt.exists())
        self.assertEqual(self.git("rev-parse", "main:lib"), self.git("rev-parse", "fix", cwd=self.root / "library"))

    def test_retire_counts_commits_in_a_submodule_since_deinitialized(self):
        # Git keeps its repository, and still won't remove the worktree.
        self.add_submodule()
        task = self.create()
        wt = Path(task["worktree"])
        self.check_out_submodules(wt)
        self.commit_in_submodule(wt)
        self.git("submodule", "--quiet", "deinit", "--force", "lib", cwd=wt)
        self.assertEqual(self.git("status", "--porcelain", cwd=wt), "")
        self.assertIn("lib holds 1 commit not on its remote", self.request("retire", id=task["id"])["error"])
        told = self.request("discard", id=task["id"], dryRun=True)["result"]["discard"]
        self.assertEqual(told["submoduleCommits"], 1)
        self.assertTrue(self.request("discard", id=task["id"], expect=told["commit"])["ok"])
        self.assertFalse(wt.exists())

    def test_retire_sees_changes_in_a_submodule_that_gitmodules_hides(self):
        self.add_submodule()
        self.git("config", "-f", ".gitmodules", "submodule.lib.ignore", "dirty")
        self.git("commit", "-qam", "Ignore what changes in lib")
        task = self.create()
        wt = Path(task["worktree"])
        self.check_out_submodules(wt)
        (wt / "lib" / "notes").write_text("only here\n")
        self.assertEqual(self.git("status", "--porcelain", cwd=wt), "")
        self.assertIn("lib holds 1 uncommitted file", self.request("retire", id=task["id"])["error"])
        self.assertTrue((wt / "lib" / "notes").exists())
        self.assertEqual(self.request("discard", id=task["id"], dryRun=True)["result"]["discard"]["changes"], 1)

    def test_retire_sees_changes_in_a_nested_submodule_that_its_parent_hides(self):
        inner = self.root / "inner"
        roost.git(self.root, "init", "-q", "-b", "main", str(inner))
        roost.git(inner, "-c", "user.name=T", "-c", "user.email=t@example.invalid",
                  "commit", "-q", "--allow-empty", "-m", "inner")
        library = self.root / "library"
        roost.git(self.root, "init", "-q", "-b", "main", str(library))
        roost.git(library, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(inner), "inner")
        roost.git(library, "config", "-f", ".gitmodules", "submodule.inner.ignore", "dirty")
        roost.git(library, "add", ".gitmodules")
        roost.git(library, "-c", "user.name=T", "-c", "user.email=t@example.invalid", "commit", "-qm", "inner")
        self.add_submodule(library)
        task = self.create()
        wt = Path(task["worktree"])
        self.git("-c", "protocol.file.allow=always", "submodule", "update", "-q", "--init", "--recursive", cwd=wt)
        (wt / "lib" / "inner" / "notes").write_text("only here\n")
        self.assertEqual(self.git("status", "--porcelain", cwd=wt), "")
        self.assertIn("lib/inner holds 1 uncommitted file", self.request("retire", id=task["id"])["error"])
        self.assertTrue((wt / "lib" / "inner" / "notes").exists())
        self.assertEqual(self.request("discard", id=task["id"], dryRun=True)["result"]["discard"]["changes"], 1)

    def test_retire_sees_a_submodule_checked_out_at_a_commit_the_task_does_not_record(self):
        # Pushed, so nothing in it is lost, but which commit it is would be.
        self.add_submodule()
        self.git("config", "-f", ".gitmodules", "submodule.lib.ignore", "all")
        self.git("commit", "-qam", "Ignore lib")
        task = self.create()
        wt = Path(task["worktree"])
        self.check_out_submodules(wt)
        self.commit_in_submodule(wt)
        self.git("push", "-q", "origin", "HEAD:refs/heads/fix", cwd=wt / "lib")
        self.assertEqual(self.git("status", "--porcelain", cwd=wt), "")
        self.assertIn("lib is checked out at a commit the task doesn't record",
                      self.request("retire", id=task["id"])["error"])
        told = self.request("discard", id=task["id"], dryRun=True)["result"]["discard"]
        self.assertEqual((told["changes"], told["submoduleCommits"]), (1, 0))

    def test_more_files_in_a_submodules_new_folder_stop_a_discard(self):
        # Each file counts, as in the task's own worktree, nested or not.
        self.add_submodule()
        task = self.create()
        wt = Path(task["worktree"])
        self.check_out_submodules(wt)
        (wt / "lib" / "out").mkdir()
        (wt / "lib" / "out" / "one").write_text("one\n")
        told = dict(self.request("discard", id=task["id"], dryRun=True)["result"]["discard"])
        commit = told.pop("commit")
        self.assertEqual(told["changes"], 1)
        (wt / "lib" / "out" / "two").write_text("two\n")
        reply = self.request("discard", id=task["id"], expect=commit, told=told)
        self.assertIn("more than you were told", reply["error"])
        self.assertTrue((wt / "lib" / "out" / "two").exists())

    def test_retire_names_a_kept_submodule_repository_that_lost_its_head(self):
        # Beside a clean one, which would otherwise let --force remove both.
        self.add_submodule()
        task = self.create()
        wt = Path(task["worktree"])
        self.check_out_submodules(wt)
        old = Path(self.git("rev-parse", "--absolute-git-dir", cwd=wt / "lib")).parent / "old"
        shutil.copytree(old.parent / "lib", old)
        (old / "HEAD").unlink()
        self.assertIn("old, whose repository Git can't read", self.request("retire", id=task["id"])["error"])
        self.assertEqual(self.request("discard", id=task["id"], dryRun=True)["result"]["discard"]["unreadSubmodules"],
                         1)
        # A detached HEAD naming no commit, with its branches fine.
        (old / "HEAD").write_text("1" * 40 + "\n")
        self.assertIn("old, whose repository Git can't read", self.request("retire", id=task["id"])["error"])
        # A stash naming no commit.
        shutil.rmtree(old)
        (old.parent / "lib" / "refs" / "stash").write_text("1" * 40 + "\n")
        self.assertIn("lib, whose repository Git can't read", self.request("retire", id=task["id"])["error"])
        (old.parent / "lib" / "refs" / "stash").unlink()
        # A checkout whose repository Git can't find, for a config it can't read.
        with (old.parent / "lib" / "config").open("a") as config:
            config.write("[broken\n")
        self.assertEqual(self.request("discard", id=task["id"], dryRun=True)["result"]["discard"]["unreadSubmodules"],
                         2)
        self.assertTrue(wt.exists())

    def test_retire_names_a_submodule_left_with_files_but_no_git_file(self):
        # Git sees it as not checked out, so its status shows nothing.
        self.add_submodule()
        task = self.create()
        wt = Path(task["worktree"])
        self.check_out_submodules(wt)
        (wt / "lib" / ".git").unlink()
        (wt / "lib" / "notes").write_text("only here\n")
        self.assertEqual(self.git("status", "--porcelain", cwd=wt), "")
        self.assertIn("lib, whose repository Git can't read", self.request("retire", id=task["id"])["error"])
        self.assertTrue((wt / "lib" / "notes").exists())
        self.assertEqual(self.request("discard", id=task["id"], dryRun=True)["result"]["discard"]["unreadSubmodules"],
                         1)

    def test_retire_sees_untracked_files_status_is_set_not_to_show(self):
        self.add_submodule()
        self.git("config", "status.showUntrackedFiles", "no")
        task = self.create()
        wt = Path(task["worktree"])
        self.check_out_submodules(wt)
        self.git("config", "status.showUntrackedFiles", "no", cwd=wt / "lib")
        (wt / "lib" / "notes").write_text("only here\n")
        self.assertIn("lib holds 1 uncommitted file", self.request("retire", id=task["id"])["error"])
        self.assertEqual(self.request("discard", id=task["id"], dryRun=True)["result"]["discard"]["changes"], 1)
        (wt / "lib" / "notes").unlink()
        (wt / "notes").write_text("only here\n")
        self.assertIn("Uncommitted or untracked", self.request("retire", id=task["id"])["error"])
        self.assertTrue((wt / "notes").exists())
        # And the panel says so, as uncommitted changes.
        listed = self.request("list", full=True)["result"][0]
        self.assertTrue(listed["dirty"])
        self.assertIn(dict(path="notes", untracked=True), listed["files"])

    def test_retire_counts_a_stash_in_a_submodule_and_names_one_git_cannot_read(self):
        self.add_submodule()
        task = self.create()
        wt = Path(task["worktree"])
        self.check_out_submodules(wt)
        (wt / "lib" / "notes").write_text("put aside\n")
        self.git("-c", "user.name=T", "-c", "user.email=t@example.invalid",
                 "stash", "push", "-q", "--include-untracked", cwd=wt / "lib")
        self.assertEqual(self.git("status", "--porcelain", cwd=wt), "")
        self.assertIn("lib holds 1 stash", self.request("retire", id=task["id"])["error"])
        self.assertEqual(self.request("discard", id=task["id"], dryRun=True)["result"]["discard"]["submoduleCommits"],
                         1)
        gitdir = Path(self.git("rev-parse", "--absolute-git-dir", cwd=wt / "lib"))
        # An index Git can't read hides what changed there. Retiring fails
        # in `git status`; discarding must still say so.
        index = (gitdir / "index").read_bytes()
        (gitdir / "index").write_bytes(b"not an index")
        self.assertFalse(self.request("retire", id=task["id"])["ok"])
        self.assertEqual(self.request("discard", id=task["id"], dryRun=True)["result"]["discard"]["unreadSubmodules"],
                         1)
        (gitdir / "index").write_bytes(index)
        # A branch there naming no commit: Git can't count, so nothing is
        # taken to be safe, and discarding still says so.
        (gitdir / "refs" / "heads" / "broken").write_text("1" * 40 + "\n")
        self.assertIn("lib, whose repository Git can't read", self.request("retire", id=task["id"])["error"])
        reply = self.request("discard", id=task["id"], dryRun=True)
        self.assertTrue(reply["ok"], reply)
        self.assertEqual(reply["result"]["discard"]["unreadSubmodules"], 1)
        self.assertTrue(self.request("discard", id=task["id"], expect=reply["result"]["discard"]["commit"])["ok"])
        self.assertFalse(wt.exists())

    def test_retire_counts_commits_in_submodules_of_its_agents_own_worktree(self):
        self.add_submodule()
        task = self.create()
        own = self.agent_worktree(task)
        self.check_out_submodules(own)
        # On a branch there, with lib back where the task has it.
        self.git("checkout", "-q", "-b", "idea", cwd=own / "lib")
        self.commit_in_submodule(own)
        self.git("checkout", "-q", "--detach", "HEAD~", cwd=own / "lib")
        self.assertEqual(self.git("status", "--porcelain", cwd=own), "")
        error = self.request("retire", id=task["id"])["error"]
        self.assertIn("its agent's worktree", error)
        self.assertIn("lib holds 1 commit not on its remote", error)
        self.assertTrue(own.exists())
        told = self.request("discard", id=task["id"], dryRun=True)["result"]["discard"]
        self.assertEqual(told["submoduleCommits"], 1)

    def test_merge_into_a_branch_the_primary_checkout_has_not_checked_out(self):
        task = self.create()
        wt = Path(task["worktree"])
        (wt / "hello").write_text("changed\n")
        self.git("commit", "-qam", "fix", cwd=wt)
        # You are working on something else, with changes of your own.
        self.git("checkout", "-q", "-b", "mine")
        (self.repo / "hello").write_text("my own edit\n")
        reply = self.request("merge", id=task["id"])
        self.assertTrue(reply["ok"], reply)
        self.assertEqual(self.git("show", "main:hello"), "changed")
        self.assertEqual(self.git("log", "-1", "--format=%P", "main").count(" "), 1)
        # As `git merge` would say it.
        self.assertEqual(self.git("log", "-1", "--format=%s", "main"), "Merge branch '%s'" % task["branch"])
        self.assertEqual(self.git("symbolic-ref", "--short", "HEAD"), "mine")
        self.assertEqual((self.repo / "hello").read_text(), "my own edit\n")
        self.assertFalse(wt.exists())

    def test_a_squash_merge_adds_one_commit_with_the_tasks_messages(self):
        task = self.create()
        wt = Path(task["worktree"])
        (wt / "hello").write_text("one\n")
        self.git("commit", "-qam", "First change\n\nWhy it was needed.", cwd=wt)
        # The task was brought up to date along the way.
        (self.repo / "other").write_text("main moved\n")
        self.git("add", ".")
        self.git("commit", "-qm", "main moved")
        self.assertTrue(self.request("update", id=task["id"])["ok"])
        (wt / "hello").write_text("two\n")
        self.git("commit", "-qam", "Second change", cwd=wt)
        before = self.git("rev-parse", "main")
        reply = self.request("merge", id=task["id"], style="squash")
        self.assertTrue(reply["ok"], reply)
        # One commit on main, with only main as its parent.
        self.assertEqual(self.git("rev-parse", "main~1"), before)
        self.assertEqual(self.git("log", "-1", "--format=%P", "main"), before)
        self.assertEqual(self.git("log", "-1", "--format=%B", "main"),
                         "First change\n\n* First change\n* Second change")
        self.assertEqual((self.repo / "hello").read_text(), "two\n")
        self.assertEqual(self.git("status", "--porcelain"), "")
        self.assertFalse(wt.exists())
        self.assertNotIn(task["branch"], self.git("branch", "--list", task["branch"]))
        self.assertNotIn("remoteCleanup", reply["result"])

    @unittest.skipUnless(shutil.which("ssh-keygen"), "needs ssh-keygen to sign commits")
    def test_a_squash_merge_leaves_out_what_git_says_of_signatures(self):
        key = self.root / "key"
        roost.execute(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)])
        (self.root / "signers").write_text("roost@example.invalid " + (self.root / "key.pub").read_text())
        for setting, value in (("gpg.format", "ssh"), ("user.signingkey", str(key)), ("log.showSignature", "true"),
                               ("gpg.ssh.allowedSignersFile", str(self.root / "signers"))):
            self.git("config", setting, value)
        for count in (1, 2):
            with self.subTest(commits=count):
                task = self.create(name="signed %d" % count)
                wt = Path(task["worktree"])
                for number in range(count):
                    (wt / "hello").write_text("signed %d of %d\n" % (number, count))
                    self.git("commit", "-qS", "-am", "Signed change %d" % number, cwd=wt)
                self.assertIn("signature", self.git("log", "-1", "--format=%s", cwd=wt))
                self.assertTrue(self.request("merge", id=task["id"], style="squash")["ok"])
                self.assertEqual(self.git("log", "--no-show-signature", "-1", "--format=%B", "main"),
                                 "Signed change 0" if count == 1 else
                                 "Signed change 0\n\n* Signed change 0\n* Signed change 1")

    def test_a_squash_merge_without_checkout_keeps_a_single_commits_message(self):
        task = self.create()
        wt = Path(task["worktree"])
        (wt / "hello").write_text("changed\n")
        self.git("commit", "-qam", "Fix the greeting\n\nIt said hello twice.", cwd=wt)
        self.git("checkout", "-q", "-b", "mine")
        before = self.git("rev-parse", "main")
        reply = self.request("merge", id=task["id"], style="squash")
        self.assertTrue(reply["ok"], reply)
        self.assertEqual(self.git("log", "-1", "--format=%P", "main"), before)
        self.assertEqual(self.git("log", "-1", "--format=%B", "main"), "Fix the greeting\n\nIt said hello twice.")
        self.assertEqual(self.git("show", "main:hello"), "changed")
        self.assertEqual(self.git("symbolic-ref", "--short", "HEAD"), "mine")
        self.assertFalse(wt.exists())

    def test_a_squash_merge_retires_a_task_whose_pull_request_merged_earlier(self):
        self.github()
        task = self.create()
        merged_earlier = self.commit_in(task)
        self.assertTrue(self.request("pr", id=task["id"], title="Earlier")["ok"])
        # GitHub merged the pull request; the task went on to commit again.
        (self.gh_dir / "list.json").write_text(json.dumps([dict(number=7, state="MERGED", headRefOid=merged_earlier)]))
        wt = Path(task["worktree"])
        (wt / "hello").write_text("two\n")
        self.git("commit", "-qam", "Second", cwd=wt)
        reply = self.request("merge", id=task["id"], style="squash")
        self.assertTrue(reply["ok"], reply)
        self.assertEqual((self.repo / "hello").read_text(), "two\n")
        self.assertFalse(wt.exists())
        # The branch on GitHub is not this task's last commit: left alone.
        self.assertNotIn("remoteCleanup", reply["result"])

    def test_squashing_again_adds_no_empty_commit(self):
        task = self.create()
        wt = Path(task["worktree"])
        # Two commits, so the squashed one differs from the task's own.
        (wt / "hello").write_text("changed\n")
        self.git("commit", "-qam", "Fix", cwd=wt)
        (wt / "hello").write_text("changed again\n")
        self.git("commit", "-qam", "Fix again", cwd=wt)
        self.git("checkout", "-q", "-b", "mine")
        record = dict(repo=os.path.realpath(self.repo), branch=task["branch"], name=task["name"])
        tip = self.git("rev-parse", "HEAD", cwd=wt)
        self.assertEqual(roost.squash_merge(record, "main", False, tip), tip)
        squashed = self.git("rev-parse", "main")
        # As when the merge went through but retiring the task did not.
        self.assertEqual(roost.squash_merge(record, "main", False, tip), tip)
        self.assertEqual(self.git("rev-parse", "main"), squashed)

    def test_a_conflicting_squash_merge_changes_nothing(self):
        task = self.create()
        wt = Path(task["worktree"])
        (wt / "hello").write_text("task\n")
        self.git("commit", "-qam", "task", cwd=wt)
        (self.repo / "hello").write_text("main\n")
        self.git("commit", "-qam", "main")
        before = self.git("rev-parse", "main")
        error = self.request("merge", id=task["id"], style="squash")["error"]
        self.assertIn("conflicts with main in hello", error)
        self.assertEqual(self.git("rev-parse", "main"), before)
        self.assertEqual(self.git("status", "--porcelain"), "")
        self.assertEqual((self.repo / "hello").read_text(), "main\n")
        self.assertTrue(wt.exists())

    def hook(self, name, body):
        """Install Git hook NAME for the repository and its worktrees."""
        hooks = self.root / "hooks"
        hooks.mkdir(exist_ok=True)
        (hooks / name).write_text("#!/bin/sh\n" + body + "\n")
        (hooks / name).chmod(0o755)
        self.git("config", "core.hooksPath", str(hooks))
        return hooks / name

    def assert_merge_refused(self, task, before):
        self.assertEqual(self.git("status", "--porcelain", "--untracked-files=no"), "")
        for state in ("MERGE_HEAD", "SQUASH_MSG"):
            self.assertFalse((self.repo / ".git" / state).exists(), state)
        self.assertEqual(self.git("rev-parse", "main"), before)
        self.assertEqual([listed["id"] for listed in self.request("list")["result"]], [task["id"]])
        self.assertTrue(Path(task["worktree"]).exists())

    def test_a_squash_merge_a_commit_hook_refuses_changes_nothing(self):
        task = self.create()
        wt = Path(task["worktree"])
        (wt / "hello").write_text("changed\n")
        (wt / "added").write_text("new\n")
        self.git("add", ".", cwd=wt)
        self.git("commit", "-qm", "fix", cwd=wt)
        (self.repo / "notes.txt").write_text("scratch\n")
        before = self.git("rev-parse", "main")
        # As a formatter does: it rewrites what it checks, then refuses.
        hook = self.hook("pre-commit", "echo reformatted >> hello\necho 'lint failed' >&2\nexit 1")
        error = self.request("merge", id=task["id"], style="squash")["error"]
        self.assertEqual(error, "A commit hook in %s refused the merge, which is undone: lint failed"
                         % os.path.realpath(self.repo))
        self.assert_merge_refused(task, before)
        self.assertEqual((self.repo / "hello").read_text(), "base\n")
        self.assertFalse((self.repo / "added").exists())
        self.assertEqual((self.repo / "notes.txt").read_text(), "scratch\n")
        hook.unlink()
        reply = self.request("merge", id=task["id"], style="squash")
        self.assertTrue(reply["ok"], reply)
        self.assertEqual(self.git("log", "-1", "--format=%P", "main"), before)
        self.assertEqual((self.repo / "hello").read_text(), "changed\n")
        self.assertFalse(wt.exists())

    def test_a_merge_a_commit_hook_refuses_changes_nothing(self):
        task = self.create()
        wt = Path(task["worktree"])
        (wt / "hello").write_text("changed\n")
        self.git("commit", "-qam", "fix", cwd=wt)
        before = self.git("rev-parse", "main")
        hook = self.hook("pre-merge-commit", "echo 'tests failed'\nexit 1")
        error = self.request("merge", id=task["id"])["error"]
        # Without Git's advice to commit the merge, which Roost undid.
        self.assertEqual(error, "A commit hook in %s refused the merge, which is undone: tests failed"
                         % os.path.realpath(self.repo))
        self.assert_merge_refused(task, before)
        self.assertEqual((self.repo / "hello").read_text(), "base\n")
        hook.unlink()
        reply = self.request("merge", id=task["id"])
        self.assertTrue(reply["ok"], reply)
        self.assertEqual(self.git("log", "-1", "--format=%P", "main").split()[0], before)
        self.assertEqual((self.repo / "hello").read_text(), "changed\n")
        self.assertFalse(wt.exists())

    def test_a_refusing_hooks_changes_to_other_files_are_named_and_left(self):
        (self.repo / "generated").write_text("old\n")
        self.git("add", ".")
        self.git("commit", "-qm", "generated")
        task = self.create()
        wt = Path(task["worktree"])
        (wt / "hello").write_text("changed\n")
        self.git("commit", "-qam", "fix", cwd=wt)
        # Yours, untracked, as the primary checkout allows.
        (self.repo / "notes.txt").write_text("mine\n")
        before = self.git("rev-parse", "main")
        for style, name in (("squash", "pre-commit"), ("merge", "pre-merge-commit")):
            with self.subTest(style):
                # Changes it makes, a file it makes and one of yours it
                # stages, stay.
                hook = self.hook(name, "echo new > generated\necho made > made\n"
                                       "git add generated made notes.txt\nexit 1")
                error = self.request("merge", id=task["id"], style=style)["error"]
                self.assertEqual(error, "A commit hook in %s refused the merge, which is undone; changes to "
                                 "generated made as it ran are left there" % os.path.realpath(self.repo))
                self.assertEqual(self.git("status", "--porcelain").splitlines(),
                                 ["M generated", "?? made", "?? notes.txt"])
                self.assertEqual((self.repo / "generated").read_text(), "new\n")
                self.assertEqual((self.repo / "made").read_text(), "made\n")
                self.assertEqual((self.repo / "notes.txt").read_text(), "mine\n")
                self.assertEqual((self.repo / "hello").read_text(), "base\n")
                self.assertEqual(self.git("rev-parse", "main"), before)
                hook.unlink()
                self.git("checkout", "--", "generated")
                (self.repo / "made").unlink()

    def test_a_refusing_hook_keeps_its_change_to_a_file_the_merge_left_alone(self):
        # The task changed hello, but the merge keeps main's: merges into
        # main keep what it has, or main has the same change.
        for number, setup in enumerate(("-s ours", "same change")):
            with self.subTest(setup):
                task = self.create(name="task %d" % number)
                wt = Path(task["worktree"])
                (wt / "hello").write_text("changed\n")
                self.git("commit", "-qam", "fix", cwd=wt)
                if setup == "-s ours":
                    self.git("config", "branch.main.mergeOptions", "-s ours")
                else:
                    (self.repo / "hello").write_text("changed\n")
                    self.git("commit", "-qam", "the same fix")
                before = self.git("rev-parse", "main")
                hook = self.hook("pre-merge-commit", "echo hooked >> hello\nexit 1")
                error = self.request("merge", id=task["id"])["error"]
                self.assertIn("changes to hello made as it ran are left there", error)
                self.assertEqual((self.repo / "hello").read_text(), self.git("show", "main:hello") + "\nhooked\n")
                self.assertEqual(self.git("rev-parse", "main"), before)
                self.assertNotIn("integrating", roost.Store(str(self.state)).read(task["id"]))
                hook.unlink()
                self.git("checkout", "--", "hello")
                roost.git(self.repo, "config", "--unset", "branch.main.mergeOptions", check=False)

    def test_a_merge_a_hook_refuses_is_undone_where_main_renamed_the_file(self):
        task = self.create()
        wt = Path(task["worktree"])
        (wt / "hello").write_text("changed\n")
        self.git("commit", "-qam", "fix", cwd=wt)
        # Git takes the task's change to greeting.
        self.git("mv", "hello", "greeting")
        self.git("commit", "-qm", "rename")
        before = self.git("rev-parse", "main")
        hooks = (("squash", "pre-commit"), ("merge", "pre-merge-commit"))
        for (style, name), git in [(hook, git) for hook in hooks for git in ("new", "old")]:
            with self.subTest(style=style, git=git), \
                 patch.object(roost, "MERGE_TREE_GIT", (99, 0) if git == "old" else roost.MERGE_TREE_GIT):
                hook = self.hook(name, "exit 1")
                error = self.request("merge", id=task["id"], style=style)["error"]
                self.assertEqual(error, "A commit hook in %s refused the merge, which is undone"
                                 % os.path.realpath(self.repo))
                self.assert_merge_refused(task, before)
                self.assertEqual((self.repo / "greeting").read_text(), "base\n")
                hook.unlink()
        reply = self.request("merge", id=task["id"], style="squash")
        self.assertTrue(reply["ok"], reply)
        self.assertEqual((self.repo / "greeting").read_text(), "changed\n")

    def test_a_file_the_task_adds_beside_yours_goes_when_a_hook_refuses(self):
        task = self.create()
        wt = Path(task["worktree"])
        (wt / "drafts").mkdir()
        (wt / "drafts" / "two").write_text("the task's\n")
        self.git("add", ".", cwd=wt)
        self.git("commit", "-qm", "add", cwd=wt)
        (self.repo / "drafts").mkdir()
        (self.repo / "drafts" / "one").write_text("mine\n")
        before = self.git("rev-parse", "main")
        for style, name in (("squash", "pre-commit"), ("merge", "pre-merge-commit")):
            with self.subTest(style):
                hook = self.hook(name, "exit 1")
                error = self.request("merge", id=task["id"], style=style)["error"]
                self.assertEqual(error, "A commit hook in %s refused the merge, which is undone"
                                 % os.path.realpath(self.repo))
                self.assertEqual(self.git("status", "--porcelain", "--untracked-files=all"), "?? drafts/one")
                self.assertEqual((self.repo / "drafts" / "one").read_text(), "mine\n")
                self.assert_merge_refused(task, before)
                hook.unlink()

    def test_files_of_yours_a_post_merge_hook_stages_stay(self):
        task = self.create()
        wt = Path(task["worktree"])
        (wt / "hello").write_text("changed\n")
        self.git("commit", "-qam", "fix", cwd=wt)
        (self.repo / "notes.txt").write_text("mine\n")
        (self.repo / "drafts").mkdir()
        (self.repo / "drafts" / "one").write_text("draft\n")
        before = self.git("rev-parse", "main")
        # `git merge --squash` runs post-merge before Roost commits.
        staging = self.hook("post-merge", "git add notes.txt drafts")
        hook = self.hook("pre-commit", "exit 1")
        for git in ("new", "old"):
            with self.subTest(git=git), \
                 patch.object(roost, "MERGE_TREE_GIT", (99, 0) if git == "old" else roost.MERGE_TREE_GIT):
                error = self.request("merge", id=task["id"], style="squash")["error"]
                self.assertEqual(error, "A commit hook in %s refused the merge, which is undone"
                                 % os.path.realpath(self.repo))
                self.assertEqual(self.git("status", "--porcelain").splitlines(), ["?? drafts/", "?? notes.txt"])
                self.assertEqual((self.repo / "notes.txt").read_text(), "mine\n")
                self.assertEqual((self.repo / "drafts" / "one").read_text(), "draft\n")
                self.assertEqual(self.git("rev-parse", "main"), before)
        hook.unlink()
        staging.unlink()
        self.assertTrue(self.request("merge", id=task["id"], style="squash")["ok"])
        self.assertEqual(self.git("status", "--porcelain").splitlines(), ["?? drafts/", "?? notes.txt"])

    def test_a_file_of_yours_not_named_in_utf8_stays_when_a_hook_stages_it(self):
        task = self.create()
        wt = Path(task["worktree"])
        (wt / "hello").write_text("changed\n")
        self.git("commit", "-qam", "fix", cwd=wt)
        try:
            with open(os.path.join(os.fsencode(self.repo), b"caf\xe9.txt"), "w") as file:
                file.write("mine\n")
        except OSError:
            self.skipTest("this file system only allows UTF-8 names")
        self.hook("pre-commit", "git add -A\nexit 1")
        error = self.request("merge", id=task["id"], style="squash")["error"]
        with open(os.path.join(os.fsencode(self.repo), b"caf\xe9.txt")) as file:
            self.assertEqual(file.read(), "mine\n")
        self.assertEqual(error, "A commit hook in %s refused the merge, which is undone"
                         % os.path.realpath(self.repo))
        self.assertEqual(self.git("status", "--porcelain", "--untracked-files=no"), "")

    def test_a_squash_git_cannot_commit_changes_nothing(self):
        task = self.create()
        wt = Path(task["worktree"])
        (wt / "hello").write_text("changed\n")
        self.git("commit", "-qam", "fix", cwd=wt)
        before = self.git("rev-parse", "main")
        self.git("config", "commit.gpgsign", "true")
        # Whatever format your own configuration signs with.
        self.git("config", "gpg.format", "openpgp")
        self.git("config", "gpg.program", "false")
        error = self.request("merge", id=task["id"], style="squash")["error"]
        self.assertTrue(error.startswith("Merge failed; task retained: "), error)
        self.assertNotIn("hook", error)
        self.assert_merge_refused(task, before)

    def test_a_conflicting_merge_without_checkout_changes_nothing(self):
        task = self.create()
        wt = Path(task["worktree"])
        (wt / "hello").write_text("task\n")
        self.git("commit", "-qam", "task", cwd=wt)
        (self.repo / "hello").write_text("main\n")
        self.git("commit", "-qam", "main")
        before = self.git("rev-parse", "main")
        self.git("checkout", "-q", "-b", "mine")
        error = self.request("merge", id=task["id"])["error"]
        self.assertIn("conflicts with main in hello", error)
        self.assertEqual(self.git("rev-parse", "main"), before)
        self.assertTrue(wt.exists())

    def test_merge_refuses_a_branch_checked_out_in_another_worktree(self):
        task = self.create()
        wt = Path(task["worktree"])
        (wt / "hello").write_text("changed\n")
        self.git("commit", "-qam", "fix", cwd=wt)
        self.git("checkout", "-q", "-b", "mine")
        other = self.root / "other"
        self.git("worktree", "add", "-q", str(other), "main")
        self.assertIn("is checked out in", self.request("merge", id=task["id"])["error"])

    def test_only_tracked_changes_in_the_primary_checkout_block_a_merge(self):
        task = self.create()
        wt = Path(task["worktree"])
        (wt / "hello").write_text("changed\n")
        (wt / "added").write_text("from the task\n")
        self.git("add", ".", cwd=wt)
        self.git("commit", "-m", "fix", cwd=wt)
        (self.repo / "hello").write_text("local edit\n")
        reply = self.request("merge", id=task["id"])
        self.assertFalse(reply["ok"])
        self.assertIn("The primary checkout %s has uncommitted changes" % os.path.realpath(self.repo), reply["error"])
        self.git("checkout", "--", "hello")
        # Git refuses to overwrite an untracked file, and nothing changes.
        (self.repo / "added").write_text("mine\n")
        reply = self.request("merge", id=task["id"])
        self.assertFalse(reply["ok"])
        self.assertIn("added", reply["error"])
        self.assertEqual((self.repo / "added").read_text(), "mine\n")
        self.assertEqual(self.git("show", "HEAD:hello"), "base")
        self.assertTrue(wt.exists())
        # Other untracked files stay where they are.
        (self.repo / "added").unlink()
        (self.repo / "notes.txt").write_text("scratch\n")
        self.assertTrue(self.request("merge", id=task["id"])["ok"])
        self.assertEqual((self.repo / "hello").read_text(), "changed\n")
        self.assertEqual((self.repo / "notes.txt").read_text(), "scratch\n")
        self.assertFalse(wt.exists())

    def test_a_file_name_that_is_not_utf8_does_not_fail_listings(self):
        # Linux allows any bytes in a file name; one such untracked file made
        # every full listing fail, so the host looked unreachable.
        printed = roost.execute([sys.executable, "-c", "import sys; sys.stdout.buffer.write(b'caf\\xe9')"])
        self.assertEqual(printed.stdout, "caf�")
        task = self.create()
        try:
            with open(os.path.join(os.fsencode(task["worktree"]), b"caf\xe9.txt"), "w") as file:
                file.write("latin-1 name\n")
        except OSError:
            self.skipTest("this file system only allows UTF-8 names")
        reply = self.request("list", full=True)
        self.assertTrue(reply["ok"], reply)
        self.assertEqual(reply["result"][0]["files"], [dict(path="caf�.txt", untracked=True)])

    def test_an_agent_on_a_branch_of_its_own_can_resume_but_not_merge(self):
        # An agent told to work on a feature branch left Roost refusing to
        # resume it or open its shell, with no way forward.
        task = self.create()
        wt = Path(task["worktree"])
        self.git("checkout", "-q", "-b", "feature/search", cwd=wt)
        (wt / "hello").write_text("search\n")
        self.git("commit", "-qam", "search", cwd=wt)
        self.assertTrue(self.request("stop", id=task["id"])["ok"])
        self.assertTrue(self.request("resume", id=task["id"])["ok"])
        self.wait(task, "ready")
        self.assertTrue(self.request("shell", id=task["id"])["ok"])
        for action in ("merge", "retire", "update"):
            with self.subTest(action=action):
                reply = self.request(action, id=task["id"])
                self.assertFalse(reply["ok"])
                self.assertIn("worktree is on feature/search, not the task's branch " + task["branch"],
                              reply["error"])
        self.assertEqual(self.git("rev-parse", "HEAD"), task["baseCommit"])
        self.git("checkout", "-q", task["branch"], cwd=wt)
        self.git("merge", "-q", "feature/search", cwd=wt)
        self.assertTrue(self.request("merge", id=task["id"])["ok"])
        self.assertEqual((self.repo / "hello").read_text(), "search\n")

    def test_a_worktree_on_another_branch_is_listed_with_its_name(self):
        # Work on a branch made in the task's worktree read as the task's,
        # with no sign that merging and retiring would refuse.
        task = self.create()
        wt = Path(task["worktree"])
        listed = lambda: self.request("list", full=True)["result"][0]
        self.assertIsNone(listed()["worktreeBranch"])
        self.git("switch", "-q", "-c", "integ", cwd=wt)
        self.git("switch", "-q", "-c", "feat", cwd=wt)
        (wt / "hello").write_text("feat\n")
        self.git("commit", "-qam", "feat", cwd=wt)
        (self.repo / "hello").write_text("main\n")
        self.git("commit", "-qam", "main")
        told = listed()
        self.assertEqual(told["worktreeBranch"], "feat")
        # Its statistics are the worktree's, feat's; the task's branch has
        # nothing to merge, and m refuses, so no conflict is told.
        self.assertEqual((told["ahead"], told["files"]), (1, [dict(path="hello", added=1, deleted=1)]))
        self.assertIsNone(told["conflicts"])
        self.git("switch", "-q", "--detach", cwd=wt)
        self.assertEqual(listed()["worktreeBranch"], "HEAD")
        self.git("switch", "-q", task["branch"], cwd=wt)
        told = listed()
        self.assertIsNone(told["worktreeBranch"])
        self.assertEqual((told["ahead"], told["conflicts"]), (0, []))

    def test_a_tag_named_as_the_task_branch_is_no_other_branch(self):
        # Beside a tag of its name, Git shortens the branch to heads/…, which
        # read as the worktree on another branch: retiring was refused.
        task = self.create()
        self.git("tag", task["branch"])
        self.assertIsNone(self.request("list", full=True)["result"][0]["worktreeBranch"])
        reply = self.request("retire", id=task["id"])
        self.assertTrue(reply["ok"], reply)
        # Merging takes the branch, not the tag, which is where it started.
        task = self.create()
        self.git("tag", task["branch"])
        wt = Path(task["worktree"])
        (wt / "hello").write_text("task\n")
        self.git("commit", "-qam", "task", cwd=wt)
        reply = self.request("merge", id=task["id"])
        self.assertTrue(reply["ok"], reply)
        self.assertEqual((self.repo / "hello").read_text(), "task\n")
        self.assertTrue(self.git("log", "-1", "--format=%s").startswith("Merge branch '%s'" % task["branch"]))

    def test_names_in_any_script_get_ascii_branches(self):
        for name, slug in (("修复解析器", "task"), ("исправить ошибку", "task"), ("café menu", "cafe-menu"),
                           ("Ünïcödé--naming_test", "Unicode-naming_test"), ("fix #12: parser!", "fix-12-parser"),
                           ("x" * 49 + " y", "x" * 49)):
            with self.subTest(name=name):
                self.assertEqual(roost.name_slug(name), slug)
        reply = self.request("create", directory=str(self.repo), name="修复解析器", socket=self.socket,
                             command=[sys.executable, str(FAKE)])
        self.assertTrue(reply["ok"], reply)
        task = self.wait(reply["result"], "ready")
        self.assertEqual(task["name"], "修复解析器")
        self.assertEqual(task["branch"], "roost/task-" + task["id"][:6])
        self.assertEqual(Path(task["worktree"]).name, "task-" + task["id"][:6])
        for name in ("!!!", " ", "tab\there"):
            with self.subTest(name=name):
                self.assertFalse(self.request("create", directory=str(self.repo), name=name,
                                              socket=self.socket)["ok"])

    def test_a_merge_under_way_in_a_task_is_listed_until_it_is_done(self):
        task = self.create()
        wt = Path(task["worktree"])
        (wt / "hello").write_text("task\n")
        self.git("commit", "-qam", "task", cwd=wt)
        (self.repo / "hello").write_text("main\n")
        self.git("commit", "-qam", "main")
        self.assertEqual(self.request("update", id=task["id"])["result"]["update"]["conflicts"], ["hello"])
        self.assertEqual(self.request("list", full=True)["result"][0]["merging"], dict(conflicts=["hello"]))
        (wt / "hello").write_text("both\n")
        self.git("add", "hello", cwd=wt)
        self.assertEqual(self.request("list", full=True)["result"][0]["merging"], dict(conflicts=[]))
        self.git("commit", "-q", "--no-edit", cwd=wt)
        self.assertIsNone(self.request("list", full=True)["result"][0]["merging"])

    def test_a_conflict_with_the_integration_branch_is_listed_before_merging(self):
        task = self.create()
        wt = Path(task["worktree"])
        listed = lambda: self.request("list", full=True)["result"][0]
        self.assertEqual(listed()["conflicts"], [])
        (wt / "hello").write_text("task\n")
        (wt / "both").write_text("task\n")
        self.git("add", ".", cwd=wt)
        self.git("commit", "-qm", "task", cwd=wt)
        # Nothing on main to conflict with.
        self.assertEqual(listed()["conflicts"], [])
        stamp = listed()["gitStamp"]
        (self.repo / "hello").write_text("main\n")
        (self.repo / "both").write_text("main\n")
        (self.repo / "apart").write_text("main\n")
        self.git("add", ".")
        self.git("commit", "-qm", "main")
        # Moving main moves the stamp, so Emacs measures the task again.
        self.assertNotEqual(listed()["gitStamp"], stamp)
        self.assertEqual(listed()["conflicts"], ["both", "hello"])
        self.assertEqual(self.git("status", "--porcelain"), "")
        # Merging main into the task settles them once it is committed.
        self.assertTrue(self.request("update", id=task["id"])["ok"])
        self.assertEqual(listed()["conflicts"], ["both", "hello"])
        (wt / "hello").write_text("both\n")
        (wt / "both").write_text("both\n")
        self.git("add", ".", cwd=wt)
        self.git("commit", "-q", "--no-edit", cwd=wt)
        self.assertEqual(listed()["conflicts"], [])
        # Older Git can't tell without a working tree.
        (self.repo / "hello").write_text("main again\n")
        self.git("commit", "-qam", "main again")
        self.assertEqual(listed()["conflicts"], ["hello"])
        with patch.object(roost, "merges_without_checkout", lambda: False):
            self.assertIsNone(listed()["conflicts"])
        # GitHub says so for an open pull request, and nobody for a branch that's gone.
        store = roost.Store(str(self.state))
        for change in (dict(pr=dict(number=12, url="https://github.com/o/r/pull/12", state="OPEN")),
                       dict(integrationBranch="gone")):
            with self.subTest(change=change), patch.object(roost, "gh", side_effect=roost.RoostError("offline")):
                record = store.read(task["id"])
                store.save(dict(record, **change))
                self.assertIsNone(listed()["conflicts"])
                store.save(record)
        self.assertNotIn("conflicts", store.read(task["id"]))

    def test_merge_conflict_aborts_and_keeps_task(self):
        task = self.create()
        wt = Path(task["worktree"])
        (wt / "hello").write_text("task\n")
        self.git("add", ".", cwd=wt)
        self.git("commit", "-m", "task", cwd=wt)
        (self.repo / "hello").write_text("main\n")
        self.git("add", ".")
        self.git("commit", "-m", "main")
        self.assertFalse(self.request("merge", id=task["id"])["ok"])
        self.assertTrue(wt.exists())
        self.assertEqual(self.git("status", "--porcelain"), "")
        self.assertEqual((self.repo / "hello").read_text(), "main\n")

    def test_update_brings_a_task_up_to_date_and_conflicts_stay_in_its_worktree(self):
        task = self.create()
        wt = Path(task["worktree"])
        (self.repo / "other").write_text("main moved\n")
        self.git("add", ".")
        self.git("commit", "-qm", "main moved")
        reply = self.request("update", id=task["id"])
        self.assertTrue(reply["ok"], reply)
        self.assertEqual(reply["result"]["update"], dict(conflicts=[], changed=True))
        self.assertEqual((wt / "other").read_text(), "main moved\n")
        listed = self.request("list", full=True)["result"][0]
        self.assertEqual(listed["diff"], "", "main's changes are not the task's")
        self.assertEqual(self.request("update", id=task["id"])["result"]["update"]["changed"], False)
        (wt / "hello").write_text("task\n")
        self.git("commit", "-qam", "task", cwd=wt)
        (self.repo / "hello").write_text("main\n")
        self.git("commit", "-qam", "main")
        merge = self.request("merge", id=task["id"])
        self.assertIn("conflicts with main in hello. Nothing was changed", merge["error"])
        self.assertEqual(self.git("status", "--porcelain"), "")
        reply = self.request("update", id=task["id"])
        self.assertEqual(reply["result"]["update"]["conflicts"], ["hello"])
        self.assertIn("already in progress", self.request("update", id=task["id"])["error"])
        self.assertFalse(self.request("merge", id=task["id"])["ok"])
        self.assertEqual((self.repo / "hello").read_text(), "main\n")
        (wt / "hello").write_text("main and task\n")
        self.git("add", "hello", cwd=wt)
        self.git("commit", "-q", "--no-edit", cwd=wt)
        # The message a merge of the branch's short name has.
        self.assertEqual(self.git("log", "-1", "--format=%s", cwd=wt), "Merge branch 'main' into " + task["branch"])
        self.assertTrue(self.request("merge", id=task["id"])["ok"])
        self.assertEqual((self.repo / "hello").read_text(), "main and task\n")

    def test_conflicts_resolved_as_before_are_left_to_commit_and_still_refuse_a_merge(self):
        # With rerere.autoUpdate, Git resolves a conflict as you resolved it
        # before and stages it, but leaves the merge to commit.
        self.git("config", "rerere.enabled", "true")
        self.git("config", "rerere.autoUpdate", "true")
        task = self.create()
        wt = Path(task["worktree"])
        (wt / "hello").write_text("task\n")
        self.git("commit", "-qam", "task", cwd=wt)
        (self.repo / "hello").write_text("main\n")
        self.git("commit", "-qam", "main")
        # The same conflict, merged and resolved once in the primary checkout.
        before = self.git("rev-parse", "main")
        roost.git(self.repo, "merge", "--no-edit", task["branch"], check=False)
        (self.repo / "hello").write_text("both\n")
        self.git("add", "hello")
        self.git("commit", "-q", "--no-edit")
        self.git("reset", "-q", "--hard", before)
        # m still finds the conflict, whichever way it merges, and changes nothing.
        for action in ("merge", "squash"):
            with self.subTest(action=action):
                self.cell(task, action, "conflicts with main in hello. Nothing was changed")
        # Nor is a merge main's options resolve, which a hook then refuses,
        # with a tag named main too.
        self.git("config", "branch.main.mergeOptions", "-Xours")
        hook = self.hook("pre-merge-commit", "exit 1")
        for tagged in (False, True):
            with self.subTest(tagged=tagged):
                if tagged:
                    self.git("tag", "main", before)
                self.cell(task, "merge", "refused the merge, which is undone")
        self.git("tag", "-d", "main")
        hook.unlink()
        self.git("config", "--unset", "branch.main.mergeOptions")
        # u leaves the merge under way, resolved and staged, for its agent.
        reply = self.request("update", id=task["id"])
        self.assertTrue(reply["ok"], reply)
        self.assertEqual(reply["result"]["update"], dict(conflicts=[], changed=False, resolved=["hello"]))
        self.assertEqual((wt / "hello").read_text(), "both\n")
        self.assertEqual(self.request("list", full=True)["result"][0]["merging"], dict(conflicts=[]))
        self.git("commit", "-q", "--no-edit", cwd=wt)
        self.assertTrue(self.request("merge", id=task["id"])["ok"])
        self.assertEqual((self.repo / "hello").read_text(), "both\n")

    def test_conflicts_name_files_as_they_are_named(self):
        # Not as Git quotes a name that isn't ASCII: "\303\251t\303\251 notes.txt".
        name = "\u00e9t\u00e9 notes.txt"
        (self.repo / name).write_text("base\n")
        self.git("add", ".")
        self.git("commit", "-qm", "Notes")
        task = self.create()
        wt = Path(task["worktree"])
        (wt / name).write_text("task\n")
        self.git("commit", "-qam", "task", cwd=wt)
        (self.repo / name).write_text("main\n")
        self.git("commit", "-qam", "main")
        said = "conflicts with main in %s. Nothing was changed" % name
        for style in (None, "squash"):
            with self.subTest(style=style, here=True):
                self.assertIn(said, self.request("merge", id=task["id"], style=style)["error"])
        # Without the primary checkout, on another branch.
        self.git("switch", "-q", "-c", "elsewhere")
        for style in (None, "squash"):
            with self.subTest(style=style, here=False):
                self.assertIn(said, self.request("merge", id=task["id"], style=style)["error"])
        self.git("switch", "-q", "main")
        self.assertEqual(self.request("list", full=True)["result"][0]["conflicts"], [name])
        reply = self.request("update", id=task["id"])
        self.assertEqual(reply["result"]["update"]["conflicts"], [name])
        self.assertEqual(self.request("list", full=True)["result"][0]["merging"], dict(conflicts=[name]))

    def test_a_moved_file_says_where_from(self):
        task = self.create()
        wt = Path(task["worktree"])
        self.git("mv", "hello", "greeting", cwd=wt)
        self.assertEqual(self.request("list", full=True)["result"][0]["files"],
                         [{"path": "greeting", "from": "hello", "added": 0, "deleted": 0, "uncommitted": True}])

    def test_a_full_listing_names_the_changed_files(self):
        task = self.create()
        wt = Path(task["worktree"])
        (wt / "done").write_text("committed\n")
        self.git("add", "done", cwd=wt)
        self.git("commit", "-q", "-m", "Add done", cwd=wt)
        (wt / "hello").write_text("one\ntwo\n")
        self.git("mv", "hello", "greeting", cwd=wt)
        (wt / "new file").write_text("x\n")
        (wt / "image").write_bytes(b"\0\1")
        self.git("add", "image", cwd=wt)
        files = self.request("list", full=True)["result"][0]["files"]
        # Files with changes not yet committed, staged or not, are marked.
        self.assertIn(dict(path="done", added=1, deleted=0), files)
        self.assertIn(dict(path="image", uncommitted=True), files)
        self.assertIn(dict(path="new file", untracked=True), files)
        self.assertIn(dict(path="greeting", added=2, deleted=0, uncommitted=True), files)
        # A list cut short keeps the files not yet committed.
        self.assertEqual([file["path"] for file in roost.changed_files(wt, "main", {"image"}, limit=2)[0]],
                         ["image", "new file"])
        self.assertEqual(roost.status_paths("R  new\0old\0 M a b\0?? c\0"), {"new", "a b", "c"})
        # Like the other statistics, the list is never saved in the record.
        store = roost.Store(str(self.state))
        store.save(dict(store.read(task["id"]), files=files))
        self.assertNotIn("files", store.read(task["id"]))

    def test_a_full_listing_digests_the_work_not_yet_committed_by_content(self):
        task = self.create()
        wt = Path(task["worktree"])

        def digest():
            return self.request("list", full=True)["result"][0]["uncommittedDigest"]

        self.assertIsNone(digest())
        (wt / "hello").write_text("one\n")
        first = digest()
        self.assertIsNotNone(first)
        self.assertEqual(digest(), first)
        # An edit that keeps its line counts, and so its size, is news.
        (wt / "hello").write_text("two\n")
        second = digest()
        self.assertNotEqual(second, first)
        # Staging it alone isn't.
        self.git("add", "hello", cwd=wt)
        self.assertEqual(digest(), second)
        # Nor is putting a file back as it was.
        (wt / "hello").write_text("one\n")
        self.assertEqual(digest(), first)
        # A file in a directory Git doesn't track yet counts by content.
        (wt / "new").mkdir()
        (wt / "new" / "a").write_text("x\n")
        third = digest()
        self.assertNotEqual(third, first)
        (wt / "new" / "a").write_text("y\n")
        self.assertNotEqual(digest(), third)
        # A file it ignores doesn't.
        (wt / ".gitignore").write_text("build/\n")
        fourth = digest()
        (wt / "build").mkdir()
        (wt / "build" / "out").write_text("anything\n")
        self.assertEqual(digest(), fourth)
        # A link counts by where it points, which isn't read, and a pipe
        # by its kind: neither keeps the listing waiting.
        os.symlink("/dev/zero", wt / "zeros")
        os.mkfifo(wt / "pipe")
        fifth = digest()
        self.assertNotEqual(fifth, fourth)
        os.remove(wt / "zeros")
        os.symlink("/dev/null", wt / "zeros")
        self.assertNotEqual(digest(), fifth)
        # A tracked file whose directory a link replaced is gone, whatever
        # is where the link points.
        (wt / "lib").mkdir()
        (wt / "lib" / "code").write_text("x\n")
        self.git("add", "lib/code", cwd=wt)
        self.git("commit", "-q", "-m", "Add lib", cwd=wt)
        outside = self.root / "outside"
        outside.mkdir()
        (outside / "code").write_text("one\n")
        (wt / "lib" / "code").unlink()
        (wt / "lib").rmdir()
        os.symlink(outside, wt / "lib")
        sixth = digest()
        (outside / "code").write_text("two\n")
        self.assertEqual(digest(), sixth)
        os.remove(wt / "lib")
        self.git("checkout", "-q", "--", "lib", cwd=wt)
        # Committed, nothing is left to digest: the commit says the rest.
        os.remove(wt / "pipe")
        self.git("add", "-A", cwd=wt)
        self.git("commit", "-q", "-m", "All of it", cwd=wt)
        self.assertIsNone(digest())
        # Like the other statistics, it is never saved in the record.
        store = roost.Store(str(self.state))
        store.save(dict(store.read(task["id"]), uncommittedDigest="x"))
        self.assertNotIn("uncommittedDigest", store.read(task["id"]))

    def test_a_large_file_is_digested_by_its_size_and_time(self):
        task = self.create()
        wt = Path(task["worktree"])

        def digest():
            porcelain = roost.read_git(wt, "status", "--porcelain", "-z", "--untracked-files=normal").stdout
            return roost.uncommitted_digest(wt, porcelain, roost.untracked_paths(wt))

        def rewrite(name, content):
            # The same size and time: not read, so not news.
            times = os.stat(wt / name)
            (wt / name).write_text(content)
            os.utime(wt / name, ns=(times.st_atime_ns, times.st_mtime_ns))

        (wt / "a").write_text("1\n")
        (wt / "b").write_text("2\n")
        (wt / "large").write_text("12345\n")
        with patch.object(roost, "DIGEST_FILE_LIMIT", 4):
            before = digest()
            rewrite("large", "54321\n")
            self.assertEqual(digest(), before)
            rewrite("a", "3\n")
            self.assertNotEqual(digest(), before)
            # Its time is news.
            before = digest()
            times = os.stat(wt / "large")
            os.utime(wt / "large", ns=(times.st_atime_ns, times.st_mtime_ns + 10 ** 9))
            self.assertNotEqual(digest(), before)
        # Past what one worktree may read in all, the same: "a" is read,
        # and leaves too little for "b".
        with patch.object(roost, "DIGEST_READ_LIMIT", 3):
            before = digest()
            rewrite("b", "4\n")
            self.assertEqual(digest(), before)
            rewrite("a", "5\n")
            self.assertNotEqual(digest(), before)
        # One that grows as it is read counts by its time, and what was read
        # comes off what is left.
        size = os.path.getsize(wt / "a")
        (wt / "grown").write_text("x" * (size + 1))
        directory = os.open(wt, os.O_RDONLY | os.O_DIRECTORY)
        try:
            # As it was when looked at, before it grew.
            with patch.object(roost.os, "stat", lambda *args, **kwargs: types.SimpleNamespace(
                    st_mode=stat.S_IFREG | 0o644, st_size=size, st_mtime_ns=0)):
                said, left = roost.content_in(directory, "grown", size)
        finally:
            os.close(directory)
        self.assertTrue(said.startswith("size "))
        self.assertEqual(left, 0)
        os.remove(wt / "grown")
        # One that can't be read counts by its time, and the listing goes on.
        with patch.object(roost.os, "fdopen", side_effect=OSError(errno.EIO, "I/O error")):
            before = digest()
            rewrite("a", "6\n")
            self.assertEqual(digest(), before)
            self.assertTrue(self.request("list", full=True)["ok"])

    def test_a_submodule_is_digested_by_the_commit_checked_out_in_it(self):
        library = self.root / "library"
        library.mkdir()
        self.git("init", "-q", "-b", "main", cwd=library)
        for number in range(3):
            (library / "version").write_text("%d\n" % number)
            self.git("add", "version", cwd=library)
            self.git("-c", "user.name=T", "-c", "user.email=t@example.invalid", "commit", "-q",
                     "-m", "Version %d" % number, cwd=library)
        task = self.create()
        wt = Path(task["worktree"])
        self.git("-c", "protocol.file.allow=always", "submodule", "add", "-q", str(library), "library", cwd=wt)
        self.git("commit", "-q", "-m", "Add the library", cwd=wt)

        def digest():
            return self.request("list", full=True)["result"][0]["uncommittedDigest"]

        self.assertIsNone(digest())
        self.git("checkout", "-q", "HEAD~2", cwd=wt / "library")
        first = digest()
        self.assertIsNotNone(first)
        # Another commit, which keeps the size of the change.
        self.git("checkout", "-q", "HEAD@{1}~1", cwd=wt / "library")
        self.assertNotEqual(digest(), first)

    def test_a_full_listing_measures_the_size_and_spread_of_the_changes(self):
        (self.repo / "old").mkdir()
        (self.repo / "old" / "kept").write_text("kept\n")
        self.git("add", "old")
        self.git("commit", "-q", "-m", "Add kept")
        task = self.create()
        wt = Path(task["worktree"])
        (wt / "docs").mkdir()
        (wt / "docs" / "guide.md").write_text("one\ntwo\nthree\n")
        self.git("add", "docs", cwd=wt)
        self.git("commit", "-q", "-m", "Add a guide", cwd=wt)
        (wt / "hello").write_text("changed\n")
        # Moved out of a directory, it changes the one it leaves.
        self.git("mv", "old/kept", "kept", cwd=wt)
        # Files Git doesn't track yet count their lines, as Git would once
        # they are added, but a binary one has none.
        (wt / "src").mkdir()
        (wt / "src" / "new.py").write_text("a\nb")
        (wt / "src" / "image").write_bytes(b"\0\1\n")
        (wt / "src" / "long").write_text("x\n" * 10)
        listed = self.request("list", full=True)["result"][0]
        self.assertEqual(listed["size"], dict(added=3 + 1 + 2 + 10, deleted=1, files=6,
                                              directories=["docs", "old", "src"], topLevel=True))
        # One too large isn't read, past the first byte too many.
        self.assertEqual(roost.untracked_lines(wt / "src" / "long", largest=20), 10)
        self.assertEqual(roost.untracked_lines(wt / "src" / "long", largest=19), 0)
        reads = []
        real_open = Path.open
        def opened(path, *args, **kwargs):
            file = real_open(path, *args, **kwargs)
            read = file.read
            file.read = lambda size=-1: reads.append(size) or read(size)
            return file
        with patch.object(Path, "open", opened):
            roost.untracked_lines(wt / "src" / "long", largest=8)
        self.assertEqual(reads, [9])
        self.assertEqual(roost.untracked_lines(wt / "src"), 0)
        # Like the other statistics, it is never saved in the record.
        store = roost.Store(str(self.state))
        store.save(dict(store.read(task["id"]), size=listed["size"]))
        self.assertNotIn("size", store.read(task["id"]))

    def test_measuring_takes_no_optional_git_locks(self):
        # git status would refresh the index under its lock, and an agent
        # committing at that moment would fail.
        task = self.create()
        self.commit_in(task)
        (Path(task["worktree"]) / "new").write_text("new\n")
        self.assertTrue(self.request("look", id=task["id"])["ok"])
        (Path(task["worktree"]) / "hello").write_text("changed\n")
        calls = []
        real = roost.execute
        with patch.object(roost, "execute", lambda argv, **kw: calls.append(argv) or real(argv, **kw)):
            roost.add_git_stats([roost.Store(str(self.state)).read(task["id"])])
        statuses = [argv for argv in calls if "status" in argv]
        self.assertTrue(statuses)
        for argv in calls:
            if argv[0] == "git" and "merge-base" not in argv:
                self.assertIn("--no-optional-locks", argv)

    def test_measuring_runs_no_program_a_sandboxed_agent_could_name(self):
        """A sandbox that keeps its agent out of the repository's own config
        and hooks, as Claude Code's does for a worktree, still lets it write
        a submodule's config, and a worktree's where the repository reads
        those. What Roost does there itself, outside the sandbox, runs no
        program they name, though Git run by hand would."""
        self.add_submodule()
        task = self.create()
        wt = Path(task["worktree"])
        self.check_out_submodules(wt)
        self.commit_in(task)
        # A signed commit of the task's, merged, whose reflog Roost reads.
        signed = roost.execute(["git", "-C", str(wt), "hash-object", "-t", "commit", "-w", "--stdin"], input=(
            "tree %s\nparent %s\nauthor T <t@example.invalid> 1700000000 +0000\n"
            "committer T <t@example.invalid> 1700000000 +0000\ngpgsig -----BEGIN PGP SIGNATURE-----\n \n"
            " c2lnbmVk\n -----END PGP SIGNATURE-----\n\nSigned\n"
            % (self.git("rev-parse", "HEAD^{tree}", cwd=wt), self.git("rev-parse", "HEAD", cwd=wt)))).stdout.strip()
        self.git("update-ref", "-m", "commit: Signed", "refs/heads/" + task["branch"], signed, cwd=wt)
        self.git("merge", "-q", "--ff-only", task["branch"])
        self.assertTrue(self.request("look", id=task["id"])["ok"])
        (wt / "hello").write_text("changed\n")
        (wt / "lib" / "built").write_text("built\n")
        # You read worktrees' config, as for a sparse checkout.
        self.git("config", "extensions.worktreeConfig", "true")
        # Where no shell reads anything into the programs' names.
        marks = Path(tempfile.mkdtemp(prefix="roostplanted", dir="/tmp"))
        self.addCleanup(shutil.rmtree, marks, True)

        def plant(name):
            program = marks / name
            program.write_text("#!/bin/sh\ntouch %s\nexit 1\n" % shlex.quote(str(marks / (name + ".ran"))))
            program.chmod(0o755)
            return str(program)
        ran = lambda: sorted(path.stem for path in marks.glob("*.ran"))
        config = lambda where: str(where / self.git("rev-parse", "--git-path", "config.worktree", cwd=where))
        for key, value in (("core.fsmonitor", plant("fsmonitor")), ("diff.external", plant("external")),
                           ("diff.planted.textconv", plant("textconv"))):
            self.git("config", "--file", config(wt), key, value)
        (wt / ".gitattributes").write_text("* diff=planted\n")
        submodule = Path(os.path.realpath(self.git("rev-parse", "--absolute-git-dir", cwd=wt / "lib")))
        self.assertIn(Path(os.path.realpath(self.repo / ".git")), submodule.parents)
        self.git("config", "--file", str(submodule / "config"), "core.fsmonitor", plant("submodule"))
        for key, value in (("log.showSignature", "true"), ("gpg.program", plant("gpg"))):
            self.git("config", "--file", config(self.repo), key, value)
        for where, *args in ((wt, "status"), (wt, "diff", "main"), (wt, "diff", "--no-ext-diff", "main"),
                             (self.repo, "log", "-1", task["branch"])):
            roost.git(where, *args, check=False)
        self.assertEqual(ran(), ["external", "fsmonitor", "gpg", "submodule", "textconv"])
        for path in marks.glob("*.ran"):
            path.unlink()
        calls = []
        real = roost.execute
        with patch.object(roost, "execute", lambda argv, **kw: calls.append(argv) or real(argv, **kw)):
            listed = self.request("list", full=True)
            looked = self.request("look", id=task["id"])
            told = self.request("discard", id=task["id"], dryRun=True)
            # As merging and retiring check first.
            with self.assertRaises(roost.RoostError):
                roost.require_clean(str(wt))
        self.assertEqual(ran(), [])
        for reply in (listed, looked, told):
            self.assertTrue(reply["ok"], reply)
        # Measured all the same.
        listed = listed["result"][0]
        self.assertTrue(listed["dirty"] and listed["landed"])
        self.assertEqual(listed["sinceLooked"]["count"], 2)
        self.assertIn(dict(path="hello", added=1, deleted=1, uncommitted=True), listed["files"])
        self.assertEqual(told["result"]["discard"]["changes"], 3)
        self.assertTrue(calls)
        for argv in calls:
            # Those that read an index.
            if argv[0] == "git" and {"status", "diff", "ls-files", "add", "read-tree", "write-tree"} & set(argv):
                self.assertIn("core.fsmonitor=false", argv)
            if "diff" in argv:
                self.assertTrue({"--no-ext-diff", "--no-textconv"} <= set(argv), argv)
            if "log" in argv:
                self.assertTrue({"--no-show-signature", "log.showSignature=false"} & set(argv), argv)
        # Git's own monitor, a daemon of Git's, stays on where it is on.
        self.git("config", "--file", config(wt), "core.fsmonitor", "yes")
        roost.gits_own_fsmonitor.cache_clear()
        self.assertIn("core.fsmonitor=true", roost.measuring(wt))

    def test_a_full_listing_can_name_the_tasks_to_measure(self):
        first, second = self.create(), self.create(name="second")
        (Path(first["worktree"]) / "hello").write_text("changed\n")
        listed = {t["id"]: t for t in self.request("list", full=[first["id"]])["result"]}
        self.assertTrue(listed[first["id"]]["dirty"])
        self.assertNotIn("diff", listed[second["id"]])

    def test_listings_stamp_each_tasks_git_state(self):
        # Polls skip the statistics; a moved stamp tells Emacs to measure the
        # task again, as after a commit made in a shell rather than by the agent.
        task = self.create()
        wt = Path(task["worktree"])
        stamp = lambda: self.request("list")["result"][0]["gitStamp"]
        first = stamp()
        self.assertTrue(first)
        # Measuring takes no index lock, so it leaves the stamp alone.
        (wt / "hello").write_text("changed\n")
        self.request("list", full=True)
        self.assertEqual(stamp(), first)
        time.sleep(0.05)  # Some file systems keep coarse times.
        self.git("commit", "-qam", "change", cwd=wt)
        second = stamp()
        self.assertNotEqual(second, first)
        # The integration branch moving on changes how far behind the task is.
        time.sleep(0.05)
        (self.repo / "other").write_text("x\n")
        self.git("add", "other")
        self.git("commit", "-qm", "other")
        self.assertNotEqual(stamp(), second)
        self.assertNotIn("gitStamp", roost.Store(str(self.state)).read(task["id"]))

    def test_window_renumbering_does_not_change_task_identity(self):
        task = self.create()
        roost.tmux(self.socket, "move-window", "-s", task["windowId"], "-t", task["session"] + ":8")
        self.assertTrue(self.request("send", id=task["id"], text="literal $() `ticks` \\\"quotes\\\"")["ok"])
        listed = self.request("list", full=True)["result"][0]
        self.assertEqual(listed["windowIndex"], 8)
        self.assertEqual(listed["paneId"], task["paneId"])

    def test_each_task_gets_a_session_named_after_its_project_and_task(self):
        task = self.create()
        # The fixture's "repo with spaces" also shows names made safe for tmux.
        self.assertEqual(task["session"], "roost-repo-with-spaces-" + task["id"][:6])
        other = self.create(name="later")
        self.assertNotEqual(other["session"], task["session"])
        # A session from before, named by hash alone, keeps the tasks it holds.
        repo_hash = hashlib.sha256(str(self.repo.resolve()).encode()).hexdigest()[:10]
        roost.tmux(self.socket, "new-session", "-d", "-s", "roost-" + repo_hash)
        self.assertNotEqual(self.create(name="newer")["session"], "roost-" + repo_hash)

    def test_a_renamed_session_is_followed_until_the_task_resumes(self):
        task = self.create()
        roost.tmux(self.socket, "rename-session", "-t", task["session"], "renamed")
        self.assertEqual(self.request("inspect", id=task["id"])["result"]["session"], "renamed")
        self.request("stop", id=task["id"])
        self.request("resume", id=task["id"])
        self.assertEqual(self.wait(task, "ready")["session"], roost.session_name(task["repo"], task["id"]))

    def test_a_task_from_a_repository_wide_session_resumes_in_its_own(self):
        # Before each task had a session of its own, a project's tasks shared
        # one named by the repository's hash, beside a shell window.
        repo_hash = hashlib.sha256(str(self.repo.resolve()).encode()).hexdigest()[:10]
        shared = "roost-" + repo_hash
        roost.tmux(self.socket, "new-session", "-d", "-s", shared, "-n", "shell")
        task = self.create()
        self.assertTrue(self.request("stop", id=task["id"])["ok"])
        store = roost.Store(str(self.state))
        record = store.read(task["id"])
        record["session"] = shared
        store.save(record)
        self.assertTrue(self.request("resume", id=task["id"])["ok"])
        resumed = self.wait(task, "ready")
        self.assertEqual(resumed["session"], roost.session_name(record["repo"], task["id"]))
        self.assertEqual(roost.pane_inventory(self.socket)[resumed["paneId"]]["session_name"], resumed["session"])
        # The old session stays, with whatever else it holds.
        sessions = roost.tmux(self.socket, "list-sessions", "-F", "#{session_name}").stdout.split()
        self.assertEqual(sorted(sessions), sorted([shared, resumed["session"]]))

    def test_a_task_merges_into_the_branch_it_starts_from(self):
        self.git("branch", "release")
        self.git("commit", "--allow-empty", "-m", "newer main")
        release = self.create(name="on release", base="release")
        self.assertEqual((release["integrationBranch"], release["baseRef"]), ("release", "release"))
        self.assertEqual(release["baseCommit"], self.git("rev-parse", "release"))
        # A fork, or a task started from another's branch, merges where that one does.
        fork = self.create(name="fork", directory=release["worktree"], base="HEAD")
        self.assertEqual(fork["integrationBranch"], "release")
        stacked = self.create(name="stacked", base=release["branch"])
        self.assertEqual(stacked["integrationBranch"], "release")
        # A tag or commit merges into the primary checkout's branch.
        self.git("tag", "v1", "release")
        self.assertEqual(self.create(name="tagged", base="v1")["integrationBranch"], "main")
        self.assertEqual(self.create(name="commit", base=self.git("rev-parse", "release"))["integrationBranch"],
                         "main")

    def test_an_update_takes_the_branch_and_not_a_tag_of_its_name(self):
        self.git("branch", "release")
        self.git("tag", "release")
        task = self.create(name="on release", base="heads/release")
        self.assertEqual(task["integrationBranch"], "release")
        self.git("commit", "--allow-empty", "-qm", "release moved")
        roost.git(self.repo, "update-ref", "refs/heads/release", self.git("rev-parse", "HEAD"))
        reply = self.request("update", id=task["id"])
        self.assertTrue(reply["ok"], reply)
        self.assertEqual(self.git("log", "-1", "--format=%s", cwd=task["worktree"]), "release moved")
        # With the primary checkout on it, the tag hides neither it nor that it is checked out there.
        self.request("stop", id=task["id"])
        self.git("switch", "-q", "release")
        self.git("commit", "--allow-empty", "-qm", "past the tag")
        default = self.create(name="default")
        self.assertEqual(default["integrationBranch"], "release")
        self.assertEqual(default["baseCommit"], self.git("rev-parse", "HEAD"))
        wt = Path(task["worktree"])
        (wt / "work").write_text("work\n")
        self.git("add", ".", cwd=wt)
        self.git("commit", "-qm", "work", cwd=wt)
        merge = self.request("merge", id=task["id"])
        self.assertTrue(merge["ok"], merge)
        self.assertEqual((self.repo / "work").read_text(), "work\n")
        self.assertEqual(default["integrationRef"], "refs/heads/release")
        # Older helpers recorded heads/release, and no integrationRef; such
        # a task still updates from release and merges into it.
        store = roost.Store(str(self.state))
        record = store.read(default["id"])
        record["integrationBranch"] = "heads/release"
        del record["integrationRef"]
        store.save(record)
        self.request("stop", id=default["id"])
        listed = next(t for t in self.request("list")["result"] if t["id"] == default["id"])
        self.assertEqual(listed["integrationBranch"], "release")
        # A fork of it merges into release, as it does.
        fork = self.create(name="legacy fork", directory=default["worktree"], base="HEAD")
        self.assertEqual((fork["integrationBranch"], fork["integrationRef"]), ("release", "refs/heads/release"))
        self.request("stop", id=fork["id"])
        self.assertTrue(self.request("retire", id=fork["id"])["ok"])
        self.git("commit", "--allow-empty", "-qm", "release moved on")
        reply = self.request("update", id=default["id"])
        self.assertTrue(reply["ok"], reply)
        self.assertEqual(self.git("log", "-1", "--format=%s", cwd=default["worktree"]), "release moved on")
        (Path(default["worktree"]) / "older").write_text("older\n")
        self.git("add", ".", cwd=default["worktree"])
        self.git("commit", "-qm", "older", cwd=default["worktree"])
        merge = self.request("merge", id=default["id"])
        self.assertTrue(merge["ok"], merge)
        self.assertEqual((self.repo / "older").read_text(), "older\n")
        # A branch that is named heads/release is not taken for release once it is gone.
        roost.git(self.repo, "update-ref", "refs/heads/heads/release", "HEAD")
        literal = self.create(name="literal", base="refs/heads/heads/release")
        self.assertEqual(literal["integrationBranch"], "heads/release")
        self.request("stop", id=literal["id"])
        self.commit_in(literal, "literal")
        roost.git(self.repo, "update-ref", "-d", "refs/heads/heads/release")
        self.assertIn("heads/release no longer exists", self.request("merge", id=literal["id"])["error"])

    def test_a_remote_tracking_start_merges_into_its_local_branch(self):
        remote = self.root / "remote.git"
        roost.git(self.root, "clone", "-q", "--bare", str(self.repo), str(remote))
        self.git("remote", "add", "origin", str(remote))
        self.git("commit", "--allow-empty", "-m", "pushed")
        self.git("push", "-q", "origin", "main:main", "main:release")
        self.git("fetch", "-q", "origin")
        self.git("reset", "-q", "--hard", "HEAD~1")
        # Local main lags origin/main; the task starts from origin's and merges into main.
        lagging = self.create(name="lagging", base="origin/main")
        self.assertEqual(lagging["integrationBranch"], "main")
        self.assertEqual(lagging["baseCommit"], self.git("rev-parse", "origin/main"))
        # With no local release, Roost makes one that tracks origin's.
        released = self.create(name="released", base="origin/release")
        self.assertEqual(released["integrationBranch"], "release")
        self.assertEqual(self.git("rev-parse", "--abbrev-ref", "release@{upstream}"), "origin/release")
        # A remote's name may hold a slash.
        self.git("remote", "add", "team/origin", str(remote))
        self.git("fetch", "-q", "team/origin")
        slashed = self.create(name="slashed", base="team/origin/release")
        self.assertEqual(slashed["integrationBranch"], "release")
        self.assertFalse(roost.ref_exists(self.repo, "origin/release"))
        # Made meanwhile by another task's start, as tasks prepare unlocked.
        with patch.object(roost, "ref_exists", side_effect=[False, True]):
            self.assertEqual(roost.integration_for(roost.Store(str(self.state)), str(self.repo.resolve()),
                                                   str(self.repo), "origin/release", "main"), "release")

    def lagging_main(self):
        """Have origin's main two commits, and two files, ahead of local
        main, which tracks it, as when you haven't pulled lately."""
        remote = self.root / "remote.git"
        roost.git(self.root, "clone", "-q", "--bare", str(self.repo), str(remote))
        self.git("remote", "add", "origin", str(remote))
        self.git("fetch", "-q", "origin")
        self.git("branch", "-q", "--set-upstream-to=origin/main", "main")
        for name in ("upstream-one", "upstream-two"):
            (self.repo / name).write_text(name + "\n")
            self.git("add", name)
            self.git("commit", "-qm", name)
        self.git("push", "-q", "origin", "main")
        self.git("reset", "-q", "--hard", "HEAD~2")

    def test_a_task_on_a_branch_from_upstream_counts_only_its_own_work(self):
        self.lagging_main()
        task = self.create(name="lagging")
        self.request("stop", id=task["id"])
        # Its worktree on a branch of origin's main, with one commit.
        wt = Path(task["worktree"])
        self.git("switch", "-q", "-c", "feat", "origin/main", cwd=wt)
        self.commit_in(task, "mine")
        listed = self.request("list", full=True)["result"][0]
        self.assertEqual((listed["ahead"], [entry["path"] for entry in listed["files"]]), (1, ["mine"]))
        self.assertEqual(listed["diff"], "1 file changed, 1 insertion(+)")
        # Behind is of the branch an update merges in, which origin's commits aren't in.
        self.assertEqual(listed["behind"], 0)
        # Local main with a commit of its own: diverged, it is compared with as before.
        self.git("commit", "-q", "--allow-empty", "-m", "local")
        listed = self.request("list", full=True)["result"][0]
        self.assertEqual(listed["ahead"], 3)
        # With no upstream, too.
        self.git("reset", "-q", "--hard", "HEAD~1")
        self.git("branch", "-q", "--unset-upstream", "main")
        self.assertEqual(self.request("list", full=True)["result"][0]["ahead"], 3)

    def test_a_fetch_moves_a_task_s_git_stamp(self):
        # A fetch can move the upstream a task's work is compared with.
        self.lagging_main()
        task = self.create(name="fetched")
        self.request("stop", id=task["id"])
        # Origin's main moved on, then fetched from the task's own
        # worktree, writing no FETCH_HEAD.
        (self.repo / "upstream-three").write_text("three\n")
        self.git("add", "upstream-three")
        self.git("commit", "-qm", "upstream-three")
        self.git("push", "-q", "origin", "HEAD:refs/heads/side")
        self.git("reset", "-q", "--hard", "HEAD~1")
        roost.git(self.root / "remote.git", "update-ref", "refs/heads/main", "side")
        stamp = self.request("list")["result"][0]["gitStamp"]
        time.sleep(0.01)
        self.git("fetch", "-q", "--no-write-fetch-head", "origin", cwd=Path(task["worktree"]))
        self.assertNotEqual(self.request("list")["result"][0]["gitStamp"], stamp)
        # Of a remote whose name holds a slash, which main may track.
        self.git("remote", "add", "team/origin", str(self.root / "remote.git"))
        self.git("fetch", "-q", "team/origin")
        self.git("branch", "-q", "--set-upstream-to=team/origin/main", "main")
        roost.git(self.root / "remote.git", "update-ref", "refs/heads/main", "side~1")
        stamp = self.request("list")["result"][0]["gitStamp"]
        time.sleep(0.01)
        self.git("fetch", "-q", "--no-write-fetch-head", "team/origin")
        self.assertNotEqual(self.request("list")["result"][0]["gitStamp"], stamp)
        # Packed, with no reflog or loose ref left of any remote's.
        self.git("pack-refs", "--all")
        shutil.rmtree(self.repo / ".git" / "logs" / "refs" / "remotes")
        shutil.rmtree(self.repo / ".git" / "refs" / "remotes", ignore_errors=True)
        stamp = self.request("list")["result"][0]["gitStamp"]
        time.sleep(0.01)
        self.git("-c", "core.logAllRefUpdates=false", "update-ref", "refs/remotes/origin/main", "refs/remotes/origin/side~1")
        self.git("pack-refs", "--all")
        shutil.rmtree(self.repo / ".git" / "refs" / "remotes", ignore_errors=True)
        self.assertNotEqual(self.request("list")["result"][0]["gitStamp"], stamp)

    def test_new_tasks_default_to_primary_branch_and_explicit_head_forks(self):
        first = self.create()
        wt = Path(first["worktree"])
        (wt / "hello").write_text("parent task commit\n")
        self.git("add", ".", cwd=wt)
        self.git("commit", "-m", "parent change", cwd=wt)
        reply = self.request("create", directory=str(wt), name="child", socket=self.socket,
                             base="HEAD",
                             command=[sys.executable, str(FAKE)])
        self.assertTrue(reply["ok"], reply)
        child = self.wait(reply["result"], "ready")
        self.assertEqual(Path(child["repo"]), self.repo.resolve())
        self.assertEqual(child["integrationBranch"], "main")
        self.assertEqual(child["baseCommit"], self.git("rev-parse", "HEAD", cwd=wt))
        # Each task has its own session, forks included.
        self.assertNotEqual(child["session"], first["session"])
        # The fork's own commit is not on main, so retiring it would lose work.
        child_wt = Path(child["worktree"])
        (child_wt / "child").write_text("child work\n")
        self.git("add", ".", cwd=child_wt)
        self.git("commit", "-m", "child change", cwd=child_wt)
        self.request("stop", id=child["id"])
        self.assertFalse(self.request("retire", id=child["id"])["ok"])
        reply = self.request("create", directory=str(wt), name="independent", socket=self.socket,
                             command=[sys.executable, str(FAKE)])
        self.assertTrue(reply["ok"], reply)
        independent = self.wait(reply["result"], "ready")
        self.assertEqual(independent["baseRef"], "main")
        self.assertEqual(independent["baseCommit"], self.git("rev-parse", "HEAD"))
        self.assertNotEqual(independent["baseCommit"], child["baseCommit"])
        self.assertTrue(self.request("retire", id=independent["id"])["ok"])

    def test_a_fork_continues_the_conversation_with_the_work_as_it_stands(self):
        source = self.create(name="source")
        session = self.wait(source, "ready")["agentSession"]
        wt = Path(source["worktree"])
        (wt / "hello").write_text("changed, not committed\n")
        (wt / "new-file").write_text("made, not added\n")
        (wt / "staged").write_text("staged\n")
        self.git("add", "staged", cwd=wt)
        status = lambda worktree: roost.git(worktree, "status", "--porcelain").stdout.splitlines()
        before = status(wt)
        reply = self.request("create", directory=str(wt), name="fork", socket=self.socket, base="HEAD",
                             forkFrom=source["id"], prompt="-try another way", command=[sys.executable, str(FAKE)])
        self.assertTrue(reply["ok"], reply)
        fork = self.wait(reply["result"], "ready")
        self.assertEqual(fork["forkSession"], session)
        self.assertEqual(fork["forkedFrom"], dict(id=source["id"], name="source"))
        # Your prompt, as you wrote it; the agent hears the note before it.
        self.assertEqual(fork["prompt"], "-try another way")
        self.assertEqual(fork["integrationBranch"], "main")
        self.assertEqual(fork["baseCommit"], self.git("rev-parse", "HEAD", cwd=wt))
        # Its agent goes on under a session of its own, and the source's stays.
        self.assertNotEqual(fork["agentSession"], session)
        self.assertEqual(roost.Store(str(self.state)).read(source["id"])["agentSession"], session)
        # The work as the conversation left it, uncommitted there as here,
        # and nothing staged in the fork's index; the source's as it was.
        fork_wt = Path(fork["worktree"])
        self.assertEqual((fork_wt / "hello").read_text(), "changed, not committed\n")
        self.assertEqual((fork_wt / "new-file").read_text(), "made, not added\n")
        self.assertEqual(status(fork_wt), [" M hello", "?? new-file", "?? staged"])
        self.assertEqual(status(wt), before)
        # A resume goes back to the fork's own conversation.
        self.assertTrue(self.request("stop", id=fork["id"])["ok"])
        self.assertTrue(self.request("resume", id=fork["id"])["ok"])
        self.assertEqual(self.wait(fork, "ready")["agentSession"], fork["agentSession"])

    def test_a_fork_of_a_conversation_is_refused_where_it_cannot_go_on(self):
        source = self.create(name="source")
        store = roost.Store(str(self.state))
        worktrees = self.git("worktree", "list", "--porcelain")

        def refused(said, **args):
            fields = dict(directory=source["worktree"], name="fork", socket=self.socket, base="HEAD",
                          forkFrom=source["id"], command=[sys.executable, str(FAKE)])
            reply = self.request("create", **dict(fields, **args))
            self.assertFalse(reply["ok"], reply)
            self.assertIn(said, reply["error"])
            self.assertEqual(self.git("worktree", "list", "--porcelain"), worktrees)

        refused("which codex can't continue", agent="codex", command=[sys.executable, str(FAKE_AGENT), "codex"])
        refused("starts where its work stands, not at main", base="main")
        refused("Invalid task ID", forkFrom="../../etc")
        record = store.read(source["id"])
        # Nor from a worktree that is going, or half gone.
        store.save(dict(record, removing="0" * 32))
        refused("was removing this task's worktree")
        store.save(dict(record, agentSession=None, claudeSession=None))
        refused("hasn't started a conversation yet")

    def test_a_task_stays_while_a_fork_reads_where_its_work_stands(self):
        """A fork starts from its source's worktree as it stands, which Git
        reads without the registry lock. Retired or discarded meanwhile,
        the source would leave the fork part of it, so finishing it waits,
        as for a look. The model found it: TaskOnHost.fork-not-held.cfg."""
        source = self.create(name="source")
        wt = Path(source["worktree"])
        (wt / "hello").write_text("changed, not committed\n")
        told = self.request("discard", id=source["id"], dryRun=True)["result"]["discard"]
        discard = dict(id=source["id"], expect=told["commit"], told=told)
        real, said = roost.snapshot, {}

        def snapshot(worktree, tracked=False):
            # While Git reads the source's worktree.
            if not said:
                said.update(discard=self.request("discard", **discard), retire=self.request("retire", id=source["id"]),
                            forget=self.request("forget", id=source["id"]))
            return real(worktree, tracked=tracked)

        with patch.object(roost, "snapshot", snapshot):
            reply = self.request("create", directory=str(wt), name="fork", socket=self.socket, base="HEAD",
                                 forkFrom=source["id"], command=[sys.executable, str(FAKE)])
        for action in ("discard", "retire", "forget"):
            with self.subTest(action=action):
                self.assertEqual(said[action].get("error"),
                                 "Roost is busy with this task's worktree; refresh in a moment")
        # Before anything changed: its agent runs on, and its work is there.
        self.assertIn(source["paneId"], roost.pane_inventory(self.socket))
        self.assertEqual((wt / "hello").read_text(), "changed, not committed\n")
        self.assertTrue(reply["ok"], reply)
        fork = self.wait(reply["result"], "ready")
        self.assertEqual((Path(fork["worktree"]) / "hello").read_text(), "changed, not committed\n")
        # The fork made, nothing holds the source.
        self.assertTrue(self.request("discard", **discard)["ok"])

    def test_codex_pi_and_opencode_forks_go_on_in_sessions_of_their_own(self):
        for agent in ("codex", "pi", "opencode"):
            with self.subTest(agent=agent):
                command = [sys.executable, str(FAKE_AGENT), agent]
                source = self.create(name=agent, agent=agent, command=command)
                self.assertTrue(self.request("send", id=source["id"], text="first")["ok"])
                session = self.wait(source, "ready", event="Stop")["agentSession"]
                reply = self.request("create", directory=source["worktree"], name=agent + " fork", agent=agent,
                                     socket=self.socket, base="HEAD", forkFrom=source["id"], prompt="another way",
                                     command=command)
                self.assertTrue(reply["ok"], reply)
                # OpenCode starts its session with the first prompt; the
                # fakes of the others only start theirs.
                fork = self.wait(reply["result"], "ready", event="Stop" if agent == "opencode" else None)
                self.assertEqual(fork["forkSession"], session)
                self.assertTrue(fork["agentSession"])
                self.assertNotEqual(fork["agentSession"], session)

    def test_each_agent_starts_a_fork_from_a_copy_of_the_conversation(self):
        store = roost.Store(str(self.state))
        prompt = "-try another way"
        for agent, tail in (("claude", ["--resume", "old", "--fork-session", "--", prompt]),
                            ("codex", ["fork", "--", "old", prompt]),
                            ("pi", ["--fork", "old", "\n" + prompt]),
                            ("opencode", ["--session", "old", "--fork", "--prompt=" + prompt])):
            with self.subTest(agent=agent):
                adapter = roost.AGENTS[agent]
                task = dict(id="1234567890abcdef", agent=agent, command=list(adapter.default_command),
                            prompt=prompt, forkSession="old", runId="run")
                # The agent hears it works in a new worktree before your prompt.
                note = roost.FORK_NOTE % ("fix auth", "fix auth")
                told = adapter.launch(store, dict(task, forkedFrom=dict(id="0" * 16, name="fix auth")), False)
                self.assertTrue(any(arg.endswith(note + "\n\n" + prompt) for arg in told), told)
                self.assertEqual(adapter.launch(store, task, False)[-len(tail):], tail)
                # Until the fork's own conversation is known, a resume forks again.
                self.assertEqual(adapter.launch(store, task, True)[-len(tail):], tail)
                own = adapter.launch(store, dict(task, agentSession="new"), True)
                self.assertNotIn("old", own)
                self.assertIn("new", own)

    def test_shell_reuses_worktree_pane_and_stops_with_task(self):
        task = self.create()
        reply = self.request("shell", id=task["id"])
        self.assertTrue(reply["ok"], reply)
        shell = reply["result"]["shellPaneId"]
        self.assertNotEqual(shell, task["paneId"])
        self.assertEqual(self.pane_directory(shell, task["worktree"]), Path(task["worktree"]).resolve())
        self.assertEqual(self.request("shell", id=task["id"])["result"]["shellPaneId"], shell)
        self.assertEqual(len(roost.pane_inventory(self.socket)), 2)  # agent and task shell
        self.assertTrue(self.request("stop", id=task["id"])["ok"])
        self.assertNotIn(shell, roost.pane_inventory(self.socket))
        self.assertFalse(self.request("shell", id=task["id"])["ok"])
        self.assertTrue(self.request("resume", id=task["id"])["ok"])
        self.wait(task, "ready")
        # Stopping ended the task's session, and with it this tmux server, so
        # pane IDs start over; the ownership tag tells the new shell apart.
        resumed = self.request("shell", id=task["id"])["result"]
        pane = roost.pane_inventory(self.socket)[resumed["shellPaneId"]]
        self.assertEqual((pane["task"], pane["dead"], pane["window"]), (task["id"], False, resumed["windowId"]))
        self.assertNotEqual(resumed["shellPaneId"], resumed["paneId"])

    def test_panes_split_by_hand_start_in_worktree_and_close_on_exit(self):
        task = self.create()
        # As tmux-control splits, naming no directory; then its program exits.
        before = set(roost.pane_inventory(self.socket))
        roost.tmux(self.socket, "-C", "attach", "-t", task["session"],
                   input="split-window -d -t %s cat\n" % task["paneId"])
        (pane,) = set(roost.pane_inventory(self.socket)) - before
        self.assertEqual(self.pane_directory(pane, task["worktree"]), Path(task["worktree"]).resolve())
        roost.tmux(self.socket, "send-keys", "-t", pane, "C-d")
        deadline = time.monotonic() + 8
        while pane in roost.pane_inventory(self.socket) and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertNotIn(pane, roost.pane_inventory(self.socket))
        self.request("send", id=task["id"], text="exit")
        self.wait(task, "exited")
        self.wait_for_pane_exit(task)
        self.assertTrue(roost.pane_inventory(self.socket)[task["paneId"]]["dead"])

    def test_shell_survives_agent_exit_but_refuses_lost_ownership(self):
        task = self.create()
        self.request("send", id=task["id"], text="exit")
        self.wait(task, "exited")
        reply = self.request("shell", id=task["id"])
        self.assertTrue(reply["ok"], reply)
        shell = reply["result"]["shellPaneId"]
        roost.tmux(self.socket, "set-option", "-p", "-t", shell, "@roost_task_id", "other")
        self.assertFalse(self.request("shell", id=task["id"])["ok"])
        self.assertIn(shell, roost.pane_inventory(self.socket))
        roost.tmux(self.socket, "set-option", "-p", "-t", task["paneId"], "@roost_task_id", "other")
        self.assertFalse(self.request("shell", id=task["id"])["ok"])

    def test_an_exited_agent_says_on_its_pane_how_to_go_back(self):
        task = self.create()
        self.request("send", id=task["id"], text="exit")
        self.wait(task, "exited")
        self.wait_for_pane_exit(task)
        self.assertIn("Roost: the agent exited. Resume the task to go back to this conversation.",
                      roost.tmux(self.socket, "capture-pane", "-p", "-t", task["paneId"]).stdout)

    def test_resume_waits_for_an_agent_you_started_outside_roost(self):
        # A program by the agent's name, as when you type claude --resume.
        # A shell waiting to read a line: sleep and its like can be one
        # program under many names, which won't run under another.
        bin_dir = Path(tempfile.mkdtemp(prefix="roostbin", dir="/tmp"))
        self.addCleanup(shutil.rmtree, bin_dir, True)
        (bin_dir / "claude").symlink_to(shutil.which("bash"))
        claude = str(bin_dir / "claude")
        waiting = claude + " -c 'read line'"

        def started():
            deadline = time.monotonic() + 8
            while time.monotonic() < deadline:
                if any(line.startswith(claude) for _, line in roost.processes().values()):
                    return
                time.sleep(0.05)
            self.fail("%s didn't start" % claude)

        task = self.create()
        self.request("send", id=task["id"], text="exit")
        self.wait(task, "exited")
        self.wait_for_pane_exit(task)
        shell = self.request("shell", id=task["id"])["result"]["shellPaneId"]
        roost.tmux(self.socket, "send-keys", "-t", shell, waiting, "Enter")
        started()
        reply = self.request("resume", id=task["id"])
        self.assertFalse(reply["ok"])
        self.assertIn("outside Roost in the task's shell", reply["error"])
        roost.tmux(self.socket, "kill-pane", "-t", shell)
        session = roost.Store(str(self.state)).read(task["id"])["session"]
        index = roost.tmux(self.socket, "new-window", "-d", "-P", "-F", "#{window_index}",
                           "-t", session + ":", waiting).stdout.strip()
        started()
        reply = self.request("resume", id=task["id"])
        self.assertFalse(reply["ok"])
        self.assertIn("outside Roost in window %s of this task" % index, reply["error"])
        # Nor did the refusal touch the agent's window.
        self.assertTrue(roost.pane_inventory(self.socket)[task["paneId"]]["dead"])
        roost.tmux(self.socket, "kill-window", "-t", "%s:%s" % (session, index))
        # One in another session isn't this task's.
        roost.tmux(self.socket, "new-session", "-d", "-s", "elsewhere", waiting)
        self.assertTrue(self.request("resume", id=task["id"])["ok"])
        self.wait(task, "ready")

    def test_agent_adapter_preserves_legacy_conversations_and_rejects_unknown_agents(self):
        task = self.create()
        store = roost.Store(str(self.state))
        record = store.read(task["id"])
        session = record["claudeSession"]
        self.assertEqual(record["agentSession"], session)
        record.pop("agent")
        record.pop("agentSession")
        store.save(record)
        self.request("stop", id=task["id"])
        self.assertTrue(self.request("resume", id=task["id"])["ok"])
        self.assertEqual(self.wait(task, "ready")["agentSession"], session)
        before = self.git("worktree", "list", "--porcelain")
        reply = self.request("create", directory=str(self.repo), name="future", agent="unknown", socket=self.socket)
        self.assertFalse(reply["ok"], reply)
        self.assertEqual(self.git("worktree", "list", "--porcelain"), before)

    def test_pi_is_told_the_images_its_terminal_draws(self):
        # Under tmux Pi sends no image unless its environment names the
        # protocol, which Emacs knows from the package that shows the terminal.
        seen = self.state.parent / "pi-images"
        wrapper = self.state.parent / "pi_env.py"
        wrapper.write_text("import os, sys\n"
                           "open(%r, 'w').write(os.environ.get('PI_IMAGE_PROTOCOL', 'none'))\n"
                           "os.execv(sys.executable, [sys.executable, %r, 'pi'] + sys.argv[1:])\n"
                           % (str(seen), str(FAKE_AGENT)))
        command = [sys.executable, str(wrapper)]
        store = roost.Store(str(self.state))
        task = self.create(name="pictures", agent="pi", command=command, terminalImages="kitty")
        self.assertEqual(seen.read_text(), "kitty")
        self.assertEqual(store.read(task["id"])["terminalImages"], "kitty")

        def resumed(**says):
            self.assertTrue(self.request("stop", id=task["id"])["ok"])
            seen.unlink()
            self.assertTrue(self.request("resume", id=task["id"], **says)["ok"])
            self.wait(task, "ready")
            return seen.read_text()
        # An Emacs that doesn't say, as an older one, leaves it as it was.
        self.assertEqual(resumed(), "kitty")
        # The terminal's package changed to one that draws none.
        self.assertEqual(resumed(terminalImages=False), "none")
        self.assertNotIn("terminalImages", store.read(task["id"]))
        # A protocol the helper doesn't know changes nothing.
        self.assertEqual(resumed(terminalImages="sixel"), "none")
        self.assertEqual(resumed(terminalImages="kitty"), "kitty")
        self.assertTrue(self.request("retire", id=task["id"])["ok"])
        # A task whose Emacs named none, and another agent's.
        self.create(name="plain", agent="pi", command=command)
        self.assertEqual(seen.read_text(), "none")
        self.create(name="other", terminalImages="kitty")
        # The one you set yourself stands.
        none = dict(ROOST_PI_TOOLS="", ROOST_PI_INSTRUCTIONS="", ROOST_PI_LIVE="")
        self.assertEqual(roost.PiAgent().environment(store, dict(terminalImages="kitty"), dict()),
                         dict(none, PI_IMAGE_PROTOCOL="kitty"))
        self.assertEqual(roost.PiAgent().environment(
            store, dict(terminalImages="kitty"), dict(PI_IMAGE_PROTOCOL="iterm2")), none)
        self.assertEqual(roost.PiAgent().environment(store, dict(terminalImages="sixel"), dict()), none)

    def test_codex_pi_and_opencode_create_send_shell_resume_and_retire(self):
        for agent in ("codex", "pi", "opencode"):
            with self.subTest(agent=agent):
                task = self.create(name=agent, agent=agent, command=[sys.executable, str(FAKE_AGENT), agent])
                record = self.wait(task, "ready")
                self.assertIsNone(record["claudeSession"])
                self.assertTrue(self.request("send", id=task["id"], text="literal $() `ticks` prompt")["ok"])
                finished = self.wait(task, "ready", event="Stop")
                self.assertEqual(finished["lastEvent"], "Stop")
                self.assertEqual(finished["lastPrompt"], "literal $() `ticks` prompt")
                # OpenCode starts its session with the first prompt.
                session = record.get("agentSession") or finished["agentSession"]
                self.assertTrue(session)
                pane = self.request("shell", id=task["id"])["result"]["shellPaneId"]
                self.assertTrue(self.request("stop", id=task["id"])["ok"])
                self.assertNotIn(pane, roost.pane_inventory(self.socket))
                self.assertTrue(self.request("resume", id=task["id"])["ok"])
                resumed = self.wait(task, "ready")
                self.assertEqual(resumed["agentSession"], session)
                self.assertNotEqual(resumed["runId"], record["runId"])
                # Older provider events cannot steer a resumed task.
                payload = {"codex": dict(hook_event_name="Stop", session_id="wrong"),
                           "pi": dict(event="agent_end", session="wrong"),
                           "opencode": dict(event="status", status="idle", session="wrong")}[agent]
                store = roost.Store(str(self.state))
                roost.update_hook(store, task["id"], payload, record["runId"])
                self.assertEqual(store.read(task["id"])["agentSession"], session)
                self.assertTrue(self.request("retire", id=task["id"])["ok"])
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_codex_hook_command_survives_helper_upgrades(self):
        store = roost.Store(str(self.state))
        task = dict(id="1234567890abcdef", command=["codex"], prompt=None)
        hooks = lambda argv: [arg for arg in argv if arg.startswith("hooks.")]
        before = hooks(roost.CodexAgent().launch(store, task, False))
        with patch.object(roost, "__file__", str(self.root / "remote-newversion.py")):
            after = hooks(roost.CodexAgent().launch(store, task, False))
        self.assertEqual(before, after)
        self.assertNotIn("remote-", " ".join(after))

    def test_codex_approvals_block_send_and_retirement(self):
        task = self.create(agent="codex", command=[sys.executable, str(FAKE_AGENT), "codex"])
        self.assertTrue(self.request("send", id=task["id"], text="permission")["ok"])
        self.wait(task, "permission")
        self.assertFalse(self.request("send", id=task["id"], text="yes")["ok"])
        self.assertFalse(self.request("retire", id=task["id"])["ok"])

    def test_codex_asks_about_its_plan_once_a_plan_mode_turn_ends(self):
        # In Plan mode Codex ends its turn and then opens a menu, "Implement
        # this plan?". Text pasted there is dropped, and the Enter after it
        # takes the first choice, so a prompt sent then would implement the
        # plan and be lost (#239). Codex says nothing of the menu, by a hook
        # or to its terminal, nor when you close it.
        for relayed in (False, True):
            with self.subTest(relayed=relayed):
                task = self.create(name="plan-%s" % relayed, agent="codex", programStatus=relayed,
                                   command=[sys.executable, str(FAKE_AGENT), "codex"])
                if relayed:
                    self.wait_for(task, lambda record: record.get("programStatusRun") == record["runId"])
                self.wait(task, "ready")
                self.assertTrue(self.request("send", id=task["id"], text="plan")["ok"])
                record = self.wait(task, "permission", "Plan")
                self.assertEqual(record["request"], "Asks whether to implement its plan")
                # The plan is what it replied, though its hook's reply left it out.
                self.assertEqual(record["lastReply"], "Two steps.\n\n# Plan\n- Step one\n- Step two")
                # Its word that it is done, as after any turn, leaves it asking.
                time.sleep(.5)
                self.assertEqual(roost.Store(str(self.state)).read(task["id"])["status"], "permission")
                self.assertFalse(self.request("send", id=task["id"], text="more")["ok"])
                # "Yes, implement this plan" is its next turn.
                roost.tmux(self.socket, "send-keys", "-t", task["paneId"], "yes", "Enter")
                record = self.wait(task, "ready", "Stop")
                self.assertNotIn("request", record)
                self.assertEqual(record["lastPrompt"], "Implement the plan.")
                self.assertEqual(record["lastReply"], "Implemented.")
                # Closed with Esc, it still reads as asking, as nothing said
                # otherwise: a prompt sent anyway is its next turn's.
                self.assertTrue(self.request("send", id=task["id"], text="plan")["ok"])
                self.wait(task, "permission", "Plan")
                roost.tmux(self.socket, "send-keys", "-t", task["paneId"], "no", "Enter")
                time.sleep(.3)
                self.assertEqual(roost.Store(str(self.state)).read(task["id"])["status"], "permission")
                self.assertTrue(self.request("send", id=task["id"], text="something else", force=True)["ok"])
                record = self.wait(task, "ready", "Stop")
                self.assertNotIn("request", record)
                # Its turn over, the menu holds up nothing: the task can go.
                self.assertTrue(self.request("send", id=task["id"], text="plan")["ok"])
                self.wait(task, "permission", "Plan")
                self.assertTrue(self.request("retire", id=task["id"])["ok"])

    def test_codex_deferred_start_requires_first_prompt_in_native_terminal(self):
        reply = self.request("create", directory=str(self.repo), name="deferred", socket=self.socket,
                             agent="codex", command=[sys.executable, str(FAKE_AGENT), "codex", "deferred-start"])
        self.assertTrue(reply["ok"], reply)
        task = reply["result"]
        self.wait(task, "starting")
        self.assertTrue(self.request("inspect", id=task["id"])["ok"])
        self.assertFalse(self.request("send", id=task["id"], text="do not paste into startup")["ok"])
        roost.tmux(self.socket, "send-keys", "-t", task["paneId"], "first native prompt", "Enter")
        self.wait(task, "ready", event="Stop")
        self.assertTrue(self.request("send", id=task["id"], text="second prompt")["ok"])

    def test_a_relayed_codex_ends_its_turns_by_its_hooks(self):
        # Codex reports only working, blocked and idle, and idles alike after
        # a turn that ended and one you stopped; its hooks say which.
        task = self.create(agent="codex", programStatus=True, command=[sys.executable, str(FAKE_AGENT), "codex"])
        self.wait_for(task, lambda record: record.get("programStatusRun") == record["runId"])
        self.assertTrue(self.request("send", id=task["id"], text="hello")["ok"])
        self.wait(task, "ready", "Stop")
        self.assertTrue(self.request("send", id=task["id"], text="interrupt")["ok"])
        self.wait(task, "ready", "Interrupt")
        # An approval shows before the command ends.
        self.assertTrue(self.request("send", id=task["id"], text="ask sleep 2")["ok"])
        record = self.wait(task, "permission")
        self.assertEqual(record["request"], "Asks to run sleep 2")
        roost.tmux(self.socket, "send-keys", "-t", task["paneId"], "yes", "Enter")
        record = self.wait(task, "running", "Approved")
        self.assertNotIn("request", record)
        self.wait(task, "ready", "Stop")
        self.assertTrue(self.request("send", id=task["id"], text="ask make")["ok"])
        self.wait(task, "permission")
        roost.tmux(self.socket, "send-keys", "-t", task["paneId"], "decline", "Enter")
        self.wait(task, "ready", "Interrupt")
        # Codex works on while a command it left running runs, but waits for you.
        self.assertTrue(self.request("send", id=task["id"], text="background")["ok"])
        self.wait(task, "ready", "Stop")

    def test_pi_says_when_a_dialog_waits_on_you(self):
        for agent, relayed in (("pi", True), ("pi", False), ("pi-old", False)):
            with self.subTest(agent=agent, relayed=relayed):
                task = self.create(name=agent, agent="pi", programStatus=relayed,
                                   command=[sys.executable, str(FAKE_AGENT), agent])
                if relayed:
                    self.wait_for(task, lambda record: record.get("programStatusRun") == record["runId"])
                self.assertTrue(self.request("send", id=task["id"], text="dialog")["ok"])
                if agent == "pi-old":
                    # Older Pi says nothing of its dialogs.
                    self.wait_for(task, lambda record: record["status"] == "running")
                else:
                    record = self.wait(task, "permission")
                    self.assertEqual(record["request"], "Allow [2J bash?")
                roost.tmux(self.socket, "send-keys", "-t", task["paneId"], "yes", "Enter")
                if agent != "pi-old":
                    self.assertNotIn("request", self.wait(task, "running"))
                self.wait(task, "ready", "Stop")
                self.assertTrue(self.request("send", id=task["id"], text="interrupt")["ok"])
                self.wait(task, "ready", "Stop" if agent == "pi-old" else "Interrupt")
                if agent != "pi-old":
                    # A dialog between runs waits on you too, and ends no turn.
                    self.assertTrue(self.request("send", id=task["id"], text="rest dialog")["ok"])
                    self.assertEqual(self.wait(task, "permission")["request"], "Trust this project?")
                    roost.tmux(self.socket, "send-keys", "-t", task["paneId"], "yes", "Enter")
                    record = self.wait_for(task, lambda record: record["status"] == "ready"
                                           and record.get("lastEvent") not in ("Interrupt", "Stop"))
                    self.assertNotIn("request", record)
                self.assertTrue(self.request("retire", id=task["id"])["ok"])

    def test_opencode_says_what_waits_on_you_and_how_turns_end(self):
        reply = self.request("create", directory=str(self.repo), name="opencode", socket=self.socket,
                             agent="opencode", prompt="-first", command=[sys.executable, str(FAKE_AGENT), "opencode"])
        self.assertTrue(reply["ok"], reply)
        task = reply["result"]
        record = self.wait(task, "ready", "Stop")
        session = record["agentSession"]
        self.assertEqual(roost.last_message(record), "opencode says -first")
        # Its first turn's prompt is the task's own, which the panel shows already.
        self.assertIsNone(record.get("lastPrompt"))
        self.assertTrue(self.request("send", id=task["id"], text="permission")["ok"])
        self.assertEqual(self.wait(task, "permission")["request"], "Asks to run make deploy")
        roost.tmux(self.socket, "send-keys", "-t", task["paneId"], "yes", "Enter")
        self.wait(task, "ready", "Stop")
        # A subagent's question waits on you, in a session that isn't the task's.
        self.assertTrue(self.request("send", id=task["id"], text="subagent")["ok"])
        record = self.wait(task, "permission")
        self.assertEqual((record["request"], record["agentSession"]), ("Asks: Which branch?", session))
        roost.tmux(self.socket, "send-keys", "-t", task["paneId"], "main", "Enter")
        self.assertNotIn("request", self.wait(task, "ready", "Stop"))
        self.assertTrue(self.request("send", id=task["id"], text="interrupt")["ok"])
        self.wait(task, "ready", "Interrupt")
        self.assertTrue(self.request("send", id=task["id"], text="fail")["ok"])
        record = self.wait(task, "failed", "StopFailure")
        self.assertEqual(record["error"], "Its turn ended on an error (APIError): Rate limited")
        self.assertTrue(self.request("retire", id=task["id"])["ok"])

    def test_provider_flags_are_checked_before_worktree_creation(self):
        before = self.git("worktree", "list", "--porcelain")
        for agent, flags in (("codex", ["resume", "last"]), ("codex", ["--cd=/other"]),
                             ("pi", ["--session=other"]), ("pi", ["--mode", "rpc"]), ("pi", ["--print"]),
                             ("opencode", ["-s", "ses_other"]), ("opencode", ["--prompt=x"]),
                             ("opencode", ["run", "x"]), ("opencode", ["--fork"]), ("opencode", ["--pure"]),
                             # A project folder would take the agent out of the task's worktree.
                             ("opencode", [str(self.repo)]),
                             ("opencode", ["--model", "lmstudio/qwen", "--port=0", str(self.repo)]),
                             # Roost's options, after it, would be no options.
                             ("opencode", ["--"]), ("opencode", ["--port", "4096", "--", "anything"])):
            with self.subTest(agent=agent, flags=flags):
                reply = self.request("create", directory=str(self.repo), name="bad", socket=self.socket,
                                     agent=agent, command=[agent, *flags])
                self.assertFalse(reply["ok"], reply)
                self.assertEqual(self.git("worktree", "list", "--porcelain"), before)
        # Options' values are no project folder.
        for flags in (["--model", "lmstudio/qwen", "--agent", "plan"], ["-m", "x", "--cors", "a", "b", "--mini"],
                      ["--log-level=DEBUG", "--hostname", "localhost"]):
            with self.subTest(flags=flags):
                roost.OpenCodeAgent().validate(["opencode", *flags])
        # Its arguments follow its name, as when a wrapper starts it, and a
        # project folder named like it is still a project folder.
        roost.OpenCodeAgent().validate(["npx", "opencode-ai", "--model", "x"])
        roost.OpenCodeAgent().validate(["env", "OPENCODE_DISABLE_AUTOUPDATE=1", "opencode"])
        for command in (["npx", "opencode-ai", str(self.repo)], ["opencode", "/tmp/opencode-project"],
                        ["npx", "opencode-ai", "/tmp/opencode-project"],
                        # Set by a wrapper, these leave Roost's observer out.
                        ["env", "OPENCODE_PURE=1", "opencode"], ["env", "OPENCODE_CONFIG_CONTENT={}", "opencode"]):
            with self.subTest(command=command), self.assertRaises(roost.RoostError):
                roost.OpenCodeAgent().validate(command)

    def test_pi_queued_work_is_background_and_codex_interrupt_is_ready(self):
        self.assertEqual(roost.PiAgent().observe(dict(event="agent_end", pending=True))["status"], "background")
        # Ready, and named as an interruption, so Emacs shows it interrupted.
        interrupted = roost.CodexAgent().observe(dict(hook_event_name="Interrupt"))
        self.assertEqual((interrupted["status"], interrupted["lastEvent"]), ("ready", "Interrupt"))
        self.assertIsNone(roost.PiAgent().observe(dict(event="unknown")))
        self.assertIsNone(roost.CodexAgent().observe(dict(hook_event_name="SubagentStop")))

    def test_initial_prompts_are_literal_and_not_replayed_on_resume(self):
        store = roost.Store(str(self.state))
        for name, adapter in (("claude", roost.ClaudeAgent()), ("codex", roost.CodexAgent()),
                              ("pi", roost.PiAgent()), ("opencode", roost.OpenCodeAgent())):
            for prompt in ("--help", "- a list\n- of steps", "@private-file", "literal $() `ticks`\nsecond line"):
                with self.subTest(agent=name, prompt=prompt):
                    task = dict(id="1234567890abcdef", command=[name], prompt=prompt, agentSession="recorded-session",
                                runId="run")
                    argv = adapter.launch(store, task, False)
                    if name in ("claude", "codex"):
                        self.assertEqual(argv[-2:], ["--", prompt])
                    elif name == "opencode":
                        self.assertEqual(argv[-1], "--prompt=" + prompt)
                    else:
                        self.assertNotIn("--", argv)
                        self.assertEqual(argv[-1], "\n" + prompt)
                    resumed = adapter.launch(store, task, True)
                    self.assertEqual(resumed[-1], "recorded-session")
                    self.assertNotIn(prompt, resumed)

    def test_claude_reads_its_tasks_attachments_without_asking(self):
        store = roost.Store(str(self.state))
        task = dict(id="1234567890abcdef", command=["claude"], prompt="Look", agentSession="recorded-session",
                    runId="run")
        folder = store.attachments(task["id"])
        for resume in (False, True):
            argv = roost.ClaudeAgent().launch(store, task, resume)
            # Its own folder only, which exists, and named with "=", so
            # nothing after it is taken for another folder.
            self.assertIn("--add-dir=" + str(folder), argv)
            self.assertTrue(folder.is_dir())
        self.assertEqual(argv[-2:], ["--resume", "recorded-session"])

    def test_a_claude_with_no_conversation_yet_starts_anew(self):
        store = roost.Store(str(self.state))
        transcript = self.root / "recorded-session.jsonl"
        task = dict(id="1234567890abcdef", command=["claude"], prompt="Look", agentSession="recorded-session",
                    runId="run", transcript=str(transcript))
        self.assertEqual(roost.ClaudeAgent().launch(store, task, True)[-2:], ["--", "Look"])
        self.assertNotIn("--resume", roost.ClaudeAgent().launch(store, dict(task, prompt=None), True))
        transcript.write_text("{}\n")
        self.assertEqual(roost.ClaudeAgent().launch(store, task, True)[-2:], ["--resume", "recorded-session"])

    def test_a_task_stopped_before_anything_was_said_in_it_starts_again(self):
        # As Claude Code 2.1.317 does: a session says where its transcript
        # will be, and --resume refuses one with nothing in it yet.
        fake = self.root / "says_nothing.py"
        fake.write_text(textwrap.dedent("""\
            import json, os, subprocess, sys, uuid
            from pathlib import Path
            settings = json.loads(Path(sys.argv[sys.argv.index("--settings") + 1]).read_text())
            folder = Path(os.environ["TRANSCRIPTS"])
            session = sys.argv[sys.argv.index("--resume") + 1] if "--resume" in sys.argv else str(uuid.uuid4())
            transcript = folder / (session + ".jsonl")
            if "--resume" in sys.argv and not transcript.exists():
                print("No conversation found with session ID: " + session, flush=True)
                sys.exit(1)

            def event(name, **fields):
                payload = dict(hook_event_name=name, session_id=session, transcript_path=str(transcript), **fields)
                for matcher in settings["hooks"].get(name, []):
                    for hook in matcher["hooks"]:
                        subprocess.run(hook["command"], input=json.dumps(payload), text=True, shell=True, check=True)

            event("SessionStart")
            for line in sys.stdin:
                transcript.write_text(line)
                event("UserPromptSubmit", prompt=line.strip())
                event("Stop")
            """))
        folder = self.root / "transcripts"
        folder.mkdir()
        command = ["/usr/bin/env", "TRANSCRIPTS=" + str(folder), sys.executable, str(fake)]

        def resumed(task):
            self.assertTrue(self.request("stop", id=task["id"])["ok"])
            self.assertTrue(self.request("resume", id=task["id"])["ok"])
            deadline = time.monotonic() + 8
            while time.monotonic() < deadline:
                record = roost.Store(str(self.state)).read(task["id"])
                if record["status"] in ("ready", "failed"):
                    return record
                time.sleep(.04)
            self.fail("Neither ready nor failed: %s" % record)

        silent = self.create(name="silent", command=command)
        first = self.wait(silent, "ready")["agentSession"]
        record = resumed(silent)
        self.assertEqual(record["status"], "ready")
        self.assertNotEqual(record["agentSession"], first)
        # Left with nothing said, its pane doesn't promise a conversation.
        roost.tmux(self.socket, "send-keys", "-t", record["paneId"], "C-d")
        self.wait(silent, "exited")
        self.wait_for_pane_exit(record)
        screen = roost.tmux(self.socket, "capture-pane", "-p", "-t", record["paneId"]).stdout
        self.assertIn("Resume the task to start it again", screen)
        # One with a conversation goes back to it.
        spoken = self.create(name="spoken", command=command)
        self.assertTrue(self.request("send", id=spoken["id"], text="hello")["ok"])
        first = self.wait(spoken, "ready", "Stop")["agentSession"]
        record = resumed(spoken)
        self.assertEqual((record["status"], record["agentSession"]), ("ready", first))

    def test_adapter_launch_failure_marks_the_task_failed(self):
        task = self.create()
        self.request("stop", id=task["id"])
        store = roost.Store(str(self.state))
        record = store.read(task["id"])
        record["status"] = "starting"
        store.save(record)
        with patch.object(roost.ClaudeAgent, "launch", side_effect=OSError("cannot write observer")):
            self.assertEqual(roost.runner(str(self.state), task["id"], record["runId"]), 1)
        failed = store.read(task["id"])
        self.assertEqual(failed["status"], "failed")
        self.assertIn("cannot write observer", failed["error"])

    def test_partial_retirement_can_be_retried_after_branch_deletion(self):
        task = self.create()
        with patch.object(roost.Store, "remove", side_effect=OSError("simulated disconnect after cleanup")):
            self.assertFalse(self.request("retire", id=task["id"])["ok"])
        self.assertFalse(Path(task["worktree"]).exists())
        self.assertFalse(roost.ref_exists(self.repo, task["branch"]))
        self.assertTrue(self.request("retire", id=task["id"])["ok"])
        self.assertEqual(self.request("list")["result"], [])

    def test_removing_a_worktree_lets_hooks_in_but_nothing_else(self):
        # A worktree with dependencies installed takes seconds to delete,
        # and every agent's hooks wait on the registry lock.
        git = roost.git
        task = self.create()
        during = []
        # By Git, as where it can't be moved into the trash.
        (self.state / "trash").write_text("")

        def removing(repo, *args, **kwargs):
            if args[:2] == ("worktree", "remove"):
                with open(self.state / "registry.lock", "a") as lock:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)  # Free, or this raises.
                    fcntl.flock(lock, fcntl.LOCK_UN)
                # A retry after Emacs gave up waiting, or a resume, waits its
                # turn; seeing the agent is recorded.
                during.append([self.request(action, id=task["id"])["error"]
                               for action in ("resume", "retire", "discard", "forget")])
                self.assertTrue(self.request("seen", id=task["id"], updatedAt="seen meanwhile")["ok"])
                if failing:
                    raise roost.RoostError("simulated failure")
            return git(repo, *args, **kwargs)

        # Should it fail, the task can be started again, and what was
        # recorded meanwhile stays.
        failing = True
        with patch.object(roost, "git", side_effect=removing):
            self.assertFalse(self.request("retire", id=task["id"])["ok"])
        self.assertTrue(all("still removing" in error for error in during[0]), during)
        record = roost.Store(str(self.state)).read(task["id"])
        self.assertNotIn("removing", record)
        self.assertEqual(record["seen"], "seen meanwhile")
        self.assertTrue(self.request("resume", id=task["id"])["ok"])
        self.wait(task, "ready")
        failing = False
        with patch.object(roost, "git", side_effect=removing):
            reply = self.request("retire", id=task["id"])
        self.assertTrue(reply["ok"], reply)
        self.assertFalse(Path(task["worktree"]).exists())
        self.assertEqual(self.request("list")["result"], [])

    def helper_at(self, action, stderr=subprocess.PIPE, **args):
        """The helper at ACTION, as Emacs runs it on this machine: in a
        process group of its own, which Emacs kills when it stops waiting."""
        process = subprocess.Popen([sys.executable, str(SOURCE), "rpc"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=stderr, start_new_session=True)
        process.stdin.write(json.dumps(dict(root=str(self.state), action=action, **args)).encode())
        process.stdin.close()

        def end():
            process.wait()
            for stream in (process.stdout, process.stderr):
                if stream:
                    stream.close()
        self.addCleanup(end)
        return process

    @contextlib.contextmanager
    def stopped_in_a_hook(self, task, name, action="merge", **args):
        """ACTION on TASK, stopped in Git's hook NAME for as long as this
        lasts, as one running tests or an install, then going on. Yield the
        helper. Its reply is then in `replied`."""
        started, release = self.root / "started", self.root / "release"
        for path in (started, release):
            path.unlink(missing_ok=True)
        hook = self.hook(name, "touch %s\nwhile [ ! -e %s ]; do sleep .02; done"
                         % (shlex.quote(str(started)), shlex.quote(str(release))))
        process = self.helper_at(action, id=task["id"], **args)
        deadline = time.monotonic() + 15
        while not started.exists():
            self.assertLess(time.monotonic(), deadline, "the hook never ran")
            time.sleep(.01)
        try:
            yield process
        finally:
            release.touch()
            hook.unlink()
        if not process.stdout.closed:
            process.wait(timeout=30)
            self.replied = json.loads(process.stdout.read())

    def answered(self, action, **args):
        """The reply to ACTION, which must not wait on what is under way."""
        pool = concurrent.futures.ThreadPoolExecutor(1)
        try:
            return pool.submit(self.request, action, **args).result(timeout=8)
        except concurrent.futures.TimeoutError:
            self.fail("%s waited on what was under way" % action)
        finally:
            pool.shutdown(wait=False)

    def test_a_hook_nested_too_deep_to_read_fails_no_session(self):
        # As a tool's input may be: the hook says nothing, and the agent goes on.
        task = self.create()
        record = roost.Store(str(self.state)).read(task["id"])
        for mode in (["hook", str(self.state), task["id"], record["runId"]], ["hook-env"]):
            ran = subprocess.run([sys.executable, str(SOURCE)] + mode, timeout=30, capture_output=True, text=True,
                                 input='{"hook_event_name":"PreToolUse","tool_input":%s' % ("[" * 100000),
                                 env=dict(os.environ, ROOST_STATE_DIRECTORY=str(self.state),
                                          ROOST_TASK_ID=task["id"], ROOST_RUN_ID=record["runId"]))
            self.assertEqual((ran.returncode, ran.stdout, ran.stderr), (0, "", ""))

    def hook_answered(self, task, payload):
        """Run the agent's hook with PAYLOAD as Codex runs it, which gives it three seconds."""
        record = roost.Store(str(self.state)).read(task["id"])
        try:
            subprocess.run([sys.executable, str(SOURCE), "hook", str(self.state), task["id"], record["runId"]],
                           input=json.dumps(payload), text=True, timeout=3, check=True)
        except subprocess.TimeoutExpired:
            self.fail("the agent's hook waited on what was under way, and its news is lost")

    def with_a_commit(self, name="task"):
        task = self.create(name=name)
        self.commit_in(task, "work-" + task["id"])
        return task

    def test_every_agent_and_poll_goes_on_while_a_merges_hook_runs(self):
        for name, args in (("post-merge", {}), ("pre-merge-commit", {}), ("commit-msg", {}), ("pre-commit", dict(style="squash"))):
            with self.subTest(hook=name):
                task, other = self.with_a_commit(), self.create(name="other")
                with self.stopped_in_a_hook(task, name, **args):
                    self.assertTrue(self.answered("list", socket=self.socket)["ok"])
                    self.hook_answered(other, dict(hook_event_name="PermissionRequest", tool_name="Bash",
                                                   tool_input=dict(command="ls")))
                self.assertTrue(self.replied["ok"], self.replied)
                self.assertEqual(roost.Store(str(self.state)).read(other["id"])["status"], "permission")
                self.assertTrue(self.request("forget", id=self.request("stop", id=other["id"])["result"]["id"])["ok"])

    def test_every_agent_and_poll_goes_on_while_an_updates_hook_runs(self):
        task, other = self.create(), self.create(name="other")
        self.request("stop", id=task["id"])
        (self.repo / "later").write_text("on main\n")
        self.git("add", ".")
        self.git("commit", "-qm", "Later")
        with self.stopped_in_a_hook(task, "post-merge", "update"):
            self.assertTrue(self.answered("list", socket=self.socket)["ok"])
            self.hook_answered(other, dict(hook_event_name="UserPromptSubmit", prompt="go"))
        self.assertTrue(self.replied["ok"], self.replied)
        self.assertTrue(self.replied["result"]["update"]["changed"])
        self.assertNotIn("integrating", roost.Store(str(self.state)).read(task["id"]))

    def test_git_killed_as_it_writes_conflicts_leaves_them_named(self):
        for action, where in (("update", "task"), ("merge", "repository")):
            with self.subTest(action):
                task = self.create(name=action)
                worktree = Path(task["worktree"])
                (worktree / "hello").write_text("the task's\n")
                self.git("commit", "-qam", "Task", cwd=worktree)
                (self.repo / "hello").write_text("main's %s\n" % action)
                self.git("commit", "-qam", "Main")
                self.request("stop", id=task["id"])
                real = roost.git_with_hooks

                def killed(repo, *args, **kwargs):
                    real(repo, *args, **kwargs)
                    # Written in the index, and not yet marked as a merge under way.
                    Path(self.git("rev-parse", "--path-format=absolute", "--git-path", "MERGE_HEAD", cwd=repo)).unlink()
                    return subprocess.CompletedProcess(args, -9, "", "")

                with patch.object(roost, "git_with_hooks", killed):
                    reply = self.request(action, id=task["id"])
                self.assertFalse(reply["ok"], reply)
                self.assertNotIn("Nothing was changed", reply["error"])
                self.assertIn("integrating", roost.Store(str(self.state)).read(task["id"]))
                self.assertIn("stopped partway", self.request(action, id=task["id"])["error"])
                self.git("reset", "-q", "--merge", cwd=worktree if where == "task" else self.repo)
                self.request("forget", id=task["id"])

    def test_what_changes_in_a_task_as_it_merges_stops_its_retiring(self):
        task = self.with_a_commit()
        self.request("stop", id=task["id"])
        worktree = task["worktree"]
        self.hook("pre-merge-commit", "env -u GIT_DIR -u GIT_INDEX_FILE git -C %s checkout -q --detach" % shlex.quote(worktree))
        error = self.request("merge", id=task["id"])["error"]
        self.assertIn("is merged into main, and not retired", error)
        self.assertTrue(Path(worktree).exists())

    def test_git_killed_alone_in_an_update_leaves_its_work_named(self):
        task = self.create()
        self.request("stop", id=task["id"])
        (self.repo / "later").write_text("on main\n")
        self.git("add", ".")
        self.git("commit", "-qm", "Later")
        worktree = Path(task["worktree"])

        def killed(repo, *args, **kwargs):
            # Staged, and not yet marked as a merge under way.
            (worktree / "later").write_text("on main\n")
            roost.git(worktree, "add", "later")
            return subprocess.CompletedProcess(args, -9, "", "")

        with patch.object(roost, "git_with_hooks", killed):
            self.assertFalse(self.request("update", id=task["id"])["ok"])
        self.assertIn("integrating", roost.Store(str(self.state)).read(task["id"]))
        for action in ("update", "resume"):
            self.assertIn("stopped partway", self.request(action, id=task["id"])["error"])

    def test_nothing_else_acts_on_a_task_while_it_merges(self):
        task = self.with_a_commit()
        attached = [dict(name="a", data=base64.b64encode(b"a").decode())]
        with self.stopped_in_a_hook(task, "post-merge"):
            for action, args in (("stop", {}), ("resume", {}), ("send", dict(text="more")), ("shell", {}),
                                 ("rename", dict(name="other")), ("retarget", dict(base="main")),
                                 ("attach", dict(files=attached)), ("look", {}),
                                 ("update", {}), ("pr", dict(title="T")), ("retire", {}), ("merge", {}),
                                 ("discard", {}), ("forget", {})):
                with self.subTest(action=action):
                    self.assertIn("still merging task into main", self.answered(action, id=task["id"], **args).get("error"))
            # What only looks goes on, and hooks, whose news the merge keeps.
            self.assertTrue(self.answered("seen", id=task["id"], updatedAt="seen meanwhile")["ok"])
            self.assertTrue(self.answered("inspect", id=task["id"])["ok"])
        self.assertTrue(self.replied["ok"], self.replied)
        self.assertEqual(self.request("list")["result"], [])

    def test_a_second_merge_into_a_checkout_is_refused_at_once(self):
        task, other = self.with_a_commit(), self.with_a_commit("other")
        with self.stopped_in_a_hook(task, "post-merge"):
            self.assertIn("Roost is merging task into main", self.answered("merge", id=other["id"]).get("error"))
            self.assertIn("Roost is merging task into main",
                          self.answered("merge", id=other["id"], style="squash").get("error"))
            # Which doesn't hold up the rest of what that task does.
            self.assertTrue(self.answered("stop", id=other["id"])["ok"])
        self.assertTrue(self.replied["ok"], self.replied)
        reply = self.request("merge", id=other["id"])
        self.assertTrue(reply["ok"], reply)

    def test_merges_into_two_repositories_go_on_at_once(self):
        task = self.with_a_commit()
        second = self.root / "second"
        second.mkdir()
        self.git("init", "-b", "main", cwd=second)
        for key, value in (("user.name", "Roost Test"), ("user.email", "roost@example.invalid"), ("commit.gpgsign", "false")):
            self.git("config", key, value, cwd=second)
        (second / "hello").write_text("base\n")
        self.git("add", ".", cwd=second)
        self.git("commit", "-qm", "base", cwd=second)
        other = self.create(directory=str(second), name="other")
        self.commit_in(other, "second-work")
        self.request("stop", id=other["id"])
        with self.stopped_in_a_hook(task, "post-merge"):
            reply = self.answered("merge", id=other["id"])
            self.assertTrue(reply["ok"], reply)
        self.assertTrue(self.replied["ok"], self.replied)

    def test_a_merge_a_hook_refuses_leaves_what_came_in_meanwhile(self):
        task = self.with_a_commit()
        store = roost.Store(str(self.state))
        with self.stopped_in_a_hook(task, "pre-merge-commit"):
            self.assertTrue(self.answered("seen", id=task["id"], updatedAt="seen meanwhile")["ok"])
            hook = self.root / "hooks" / "pre-merge-commit"
            hook.write_text(hook.read_text() + "\nexit 1\n")
        self.assertIn("refused the merge", self.replied["error"])
        record = store.read(task["id"])
        self.assertEqual(record["seen"], "seen meanwhile")
        self.assertNotIn("integrating", record)
        self.assertTrue(self.request("merge", id=task["id"])["ok"])

    def test_an_agent_at_work_again_after_a_merge_keeps_its_task(self):
        # It reads ready as the merge begins; you may type in its terminal.
        task = self.with_a_commit()
        store = roost.Store(str(self.state))
        with self.stopped_in_a_hook(task, "post-merge"):
            roost.update_hook(store, task["id"], dict(hook_event_name="UserPromptSubmit", prompt="and this"),
                              store.read(task["id"])["runId"])
        self.assertIn("task is merged into main, and not retired: The agent is active", self.replied["error"])
        self.assertTrue(Path(task["worktree"]).exists())
        self.assertEqual(self.git("rev-list", "--count", "--merges", "main"), "1")
        self.assertTrue(self.request("stop", id=task["id"])["ok"])
        self.assertTrue(self.request("merge", id=task["id"])["ok"])

    def test_what_changes_things_goes_on_once_emacs_stops_waiting(self):
        # Emacs kills the helper's process group, and says it may still
        # finish: a hook over its minute, as on a squash merge's first run,
        # left the task's work staged in your checkout, every time.
        for name, args in (("pre-commit", dict(style="squash")), ("pre-merge-commit", {})):
            with self.subTest(hook=name):
                task = self.with_a_commit()
                with self.stopped_in_a_hook(task, name, **args) as process:
                    os.killpg(process.pid, signal.SIGKILL)
                    self.assertEqual(process.wait(timeout=8), -signal.SIGKILL)
                    process.stdout.close()
                store = roost.Store(str(self.state))
                deadline = time.monotonic() + 15
                while store.recorded(task["id"]):
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(.02)
                self.assertEqual(self.git("status", "--porcelain"), "")
                self.assertTrue((self.repo / ("work-" + task["id"])).exists())

    def test_a_reply_nobody_is_left_to_read_ends_quietly(self):
        task = self.with_a_commit()
        with (self.root / "said").open("w") as said:
            with self.stopped_in_a_hook(task, "post-merge", stderr=said) as process:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait(timeout=8)
                process.stdout.close()
        store = roost.Store(str(self.state))
        deadline = time.monotonic() + 15
        while store.recorded(task["id"]):
            self.assertLess(time.monotonic(), deadline)
            time.sleep(.02)
        time.sleep(.3)
        self.assertEqual((self.root / "said").read_text(), "")

    def test_what_only_looks_goes_with_emacss_wait(self):
        # Or polls of a host in trouble would pile up there.
        task = self.create()
        with open(self.state / "registry.lock", "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            for action in ("list", "inspect", "seen", "turn", "send"):
                process = self.helper_at(action, id=task["id"], socket=self.socket, text="hello")
                time.sleep(.3)
                self.assertIsNone(process.poll())
                self.assertEqual(subprocess.run(["pgrep", "-P", str(process.pid)], stdout=subprocess.PIPE).stdout, b"")
                os.killpg(process.pid, signal.SIGKILL)
                process.wait(timeout=8)

    def test_a_tmux_server_that_doesnt_answer_holds_nothing_up(self):
        task = self.create()
        record = self.wait(task, "ready")
        pid = int(roost.tmux(self.socket, "display-message", "-p", "#{pid}").stdout)
        os.kill(pid, signal.SIGSTOP)
        try:
            listed = self.answered("list", socket=self.socket)
            self.assertTrue(listed["ok"], listed)
            self.assertEqual((listed["result"][0]["status"], listed["result"][0]["live"]), ("ready", None))
            self.assertIn("tmux did not answer", self.answered("merge", id=task["id"])["error"])
            # And any other call: a server can stop between two.
            pool = concurrent.futures.ThreadPoolExecutor(1)
            asked = pool.submit(roost.tmux, self.socket, "list-windows", "-a", check=False)
            pool.shutdown(wait=False)
            self.assertEqual(asked.result(timeout=8).returncode, 124)
        finally:
            os.kill(pid, signal.SIGCONT)
        listed = self.request("list", socket=self.socket)["result"][0]
        self.assertEqual((listed["status"], listed["live"], listed["updatedAt"]), ("ready", True, record["updatedAt"]))

    def test_finishing_a_task_waits_for_its_pull_request(self):
        # Pushing and asking GitHub take seconds without the registry lock.
        # Finishing the task meanwhile would delete the worktree under the
        # push, or the record the pull request is then saved in.
        self.github()
        task = self.create()
        tip = self.commit_in(task)
        head = self.git("rev-parse", "HEAD")
        remote_git = roost.remote_git
        during = []

        def pushing(repo, *args, **kwargs):
            if args[:1] == ("push",):
                during.append([self.request(action, id=task["id"], expect=tip).get("error", "")
                               for action in ("retire", "merge", "discard", "forget")])
            return remote_git(repo, *args, **kwargs)

        # Opening the pull request, then pushing to it.
        with patch.object(roost, "remote_git", side_effect=pushing):
            reply = self.request("pr", id=task["id"], title="Fix it")
            self.assertTrue(reply["ok"], reply)
            tip = self.commit_in(task, "more")
            reply = self.request("pr", id=task["id"])
        self.assertTrue(reply["ok"], reply)
        self.assertEqual(reply["result"]["pushed"], 1)
        self.assertEqual(len(during), 2)
        self.assertTrue(all("busy" in error for errors in during for error in errors), during)
        # Nothing was merged or stopped, and the pull request was recorded.
        self.assertEqual(self.git("rev-parse", "HEAD"), head)
        self.assertEqual(self.wait(task, "ready")["pr"]["number"], 7)
        self.assertEqual(self.git("rev-parse", "refs/heads/" + task["branch"], cwd=self.origin), tip)
        # Then the task can be finished.
        self.assertTrue(self.request("discard", id=task["id"], dryRun=True)["ok"])

    def test_a_removal_that_stopped_short_can_be_finished(self):
        task = self.create()
        self.request("stop", id=task["id"])
        store = roost.Store(str(self.state))
        record = store.read(task["id"])
        # Marked as going, with nothing holding its lock.
        record["removing"] = "an earlier request"
        store.save(record)
        self.assertIn("when it stopped", self.request("resume", id=task["id"])["error"])
        self.assertTrue(self.request("retire", id=task["id"])["ok"])
        self.assertEqual(self.request("list")["result"], [])

    def test_conflicting_claude_flags_are_rejected_before_worktree_creation(self):
        for flag in ("--settings=other.json", "--worktree", "--resume", "--bare"):
            response = self.request("create", directory=str(self.repo), name="bad flags",
                                    socket=self.socket, command=["claude", flag])
            self.assertFalse(response["ok"], response)
        self.assertEqual(self.git("worktree", "list", "--porcelain").count("worktree "), 1)

    def test_lost_ownership_cannot_send_or_kill_another_window(self):
        task = self.create()
        roost.tmux(self.socket, "set-option", "-p", "-t", task["paneId"], "@roost_task_id", "other")
        self.assertFalse(self.request("send", id=task["id"], text="oops")["ok"])
        self.assertFalse(self.request("inspect", id=task["id"])["ok"])
        self.request("stop", id=task["id"])
        self.assertIn(task["paneId"], roost.pane_inventory(self.socket))

    def test_a_pane_id_used_again_after_tmux_restarts_is_someone_elses(self):
        task = self.create()
        roost.tmux(self.socket, "kill-server")
        time.sleep(.3)  # A client that comes too soon meets the server as it ends.
        # The new server numbers panes and windows afresh, so the task's IDs
        # are those of this one, which isn't the task's.
        result = roost.tmux(self.socket, "new-session", "-d", "-P", "-F", "#{pane_id}\t#{window_id}", "-s", "yours",
                            "sleep 30")
        self.assertEqual(result.stdout.strip().split("\t"), [task["paneId"], task["windowId"]])
        # Only its tag tells it apart, for a task from before the runner was noted.
        store = roost.Store(str(self.state))
        record = store.read(task["id"])
        del record["panePid"]
        store.save(record)
        listed = self.request("list")["result"][0]
        self.assertEqual((listed["status"], listed["live"]), ("crashed", False))
        self.assertIn("not running", self.request("send", id=task["id"], text="hello")["error"])
        self.assertTrue(self.request("stop", id=task["id"])["ok"])
        self.assertIn(task["paneId"], roost.pane_inventory(self.socket))
        self.assertTrue(self.request("resume", id=task["id"])["ok"])
        self.assertNotEqual(self.wait(task, "ready")["paneId"], task["paneId"])
        self.assertIn(task["paneId"], roost.pane_inventory(self.socket))

    def test_a_pane_you_move_is_still_the_agents(self):
        task = self.create()
        self.assertTrue(self.request("shell", id=task["id"])["ok"])
        roost.tmux(self.socket, "break-pane", "-d", "-s", task["paneId"])
        pane = roost.pane_inventory(self.socket)[task["paneId"]]
        self.assertNotEqual(pane["window"], task["windowId"])
        listed = self.request("list")["result"][0]
        self.assertEqual((listed["status"], listed["live"], listed["windowId"], listed["windowIndex"]),
                         ("ready", True, pane["window"], pane["index"]))
        self.assertEqual(roost.Store(str(self.state)).read(task["id"])["windowId"], pane["window"])
        self.assertTrue(self.request("send", id=task["id"], text="hello")["ok"])
        self.wait(task, "ready", "Stop")
        # So resuming starts no second agent, and stopping stops this one.
        self.assertIn("still running", self.request("resume", id=task["id"])["error"])
        # Its shell stays where it was, and a new one goes beside it.
        old = self.request("inspect", id=task["id"])["result"]["shellPaneId"]
        shell = self.request("shell", id=task["id"])["result"]
        self.assertNotEqual(shell["shellPaneId"], old)
        panes = roost.pane_inventory(self.socket)
        self.assertEqual(panes[shell["shellPaneId"]]["window"], pane["window"])
        self.assertIn(old, panes)
        self.assertTrue(self.request("stop", id=task["id"])["ok"])
        self.assertEqual(list(roost.pane_inventory(self.socket)), [old])

    def test_stopping_goes_by_what_tmux_has_now(self):
        # A merge takes a while, and retiring goes on from what it read before.
        store = roost.Store(str(self.state))
        task = self.create()
        shell = self.request("shell", id=task["id"])["result"]["shellPaneId"]
        before = roost.pane_inventory(self.socket)
        roost.tmux(self.socket, "kill-pane", "-t", shell)
        yours = roost.tmux(self.socket, "split-window", "-d", "-P", "-F", "#{pane_id}", "-t", task["paneId"],
                           "sleep 30").stdout.strip()
        with store.locked():
            roost.stop(store, store.read(task["id"]), before)
        panes = roost.pane_inventory(self.socket)
        self.assertNotIn(task["paneId"], panes)
        self.assertIn(yours, panes)

    def test_stopping_leaves_what_you_keep_beside_the_agent(self):
        split = lambda target: roost.tmux(self.socket, "split-window", "-d", "-P", "-F", "#{pane_id}", "-t", target,
                                          "sleep 30").stdout.strip()
        # A pane of your own in its window, with its shell there too.
        task = self.create(name="split")
        shell = self.request("shell", id=task["id"])["result"]["shellPaneId"]
        yours = split(task["paneId"])
        self.assertTrue(self.request("stop", id=task["id"])["ok"])
        panes = roost.pane_inventory(self.socket)
        self.assertNotIn(task["paneId"], panes)
        self.assertNotIn(shell, panes)
        self.assertIn(yours, panes)
        # The agent's pane moved in beside one of yours.
        task = self.create(name="joined")
        yours = roost.tmux(self.socket, "new-window", "-d", "-P", "-F", "#{pane_id}", "-t", task["session"] + ":",
                           "sleep 30").stdout.strip()
        roost.tmux(self.socket, "join-pane", "-d", "-s", task["paneId"], "-t", yours)
        self.assertEqual(next(t for t in self.request("list")["result"] if t["id"] == task["id"])["status"], "ready")
        self.assertTrue(self.request("stop", id=task["id"])["ok"])
        panes = roost.pane_inventory(self.socket)
        self.assertNotIn(task["paneId"], panes)
        self.assertIn(yours, panes)
        # With only its shell beside it, its window goes, and with it the session.
        task = self.create(name="alone")
        self.request("shell", id=task["id"])
        self.assertTrue(self.request("stop", id=task["id"])["ok"])
        self.assertEqual(roost.tmux(self.socket, "has-session", "-t", "=" + task["session"], check=False).returncode, 1)

    def test_finishing_a_task_leaves_what_else_is_in_its_session_unless_you_say(self):
        def others(task):
            return next(t for t in self.request("list")["result"] if t["id"] == task["id"])["sessionOthers"]

        def window(task):
            pane = roost.tmux(self.socket, "new-window", "-d", "-P", "-F", "#{pane_id}", "-t", task["session"] + ":",
                              "sleep 30").stdout.strip()
            # tmux runs it through a shell, which it names until sleep starts.
            deadline = time.monotonic() + 10
            while (roost.tmux(self.socket, "display", "-p", "-t", pane, "#{pane_current_command}").stdout.strip()
                   != "sleep" and time.monotonic() < deadline):
                time.sleep(0.05)
            return pane

        def session_alive(task):
            return not roost.tmux(self.socket, "has-session", "-t", "=" + task["session"], check=False).returncode

        # Its agent and its shell are the task's own, and say nothing.
        task = self.create(name="kept")
        self.request("shell", id=task["id"])
        self.assertEqual(others(task), [])
        yours = window(task)
        said = others(task)
        self.assertEqual([(other["pane"], other["command"]) for other in said], [(yours, "sleep")])
        self.assertEqual(said[0]["window"], roost.pane_inventory(self.socket)[yours]["index"])
        # Said by a listing alone: a reply to anything else would say it as it was.
        self.assertNotIn("sessionOthers", self.request("seen", id=task["id"])["result"])
        # Left as it is unless you say so, and the session with it.
        self.assertTrue(self.request("retire", id=task["id"])["ok"])
        self.assertIn(yours, roost.pane_inventory(self.socket))
        self.assertTrue(session_alive(task))
        # Closed when you do, and the session with it, by each way to
        # finish a task; one opened since you were asked stays.
        for action in ("retire", "discard", "forget"):
            task = self.create(name=action)
            named = [window(task)]
            asked = others(task)
            self.assertEqual([other["pane"] for other in asked], named)
            parameters = dict(closeOthers=asked)
            if action == "discard":
                parameters["expect"] = self.told(task)[0]
            if action == "forget":
                self.assertTrue(self.request("stop", id=task["id"])["ok"])
            self.assertTrue(self.request(action, id=task["id"], **parameters)["ok"])
            self.assertFalse(session_alive(task), action)
            task = self.create(name=action + " later")
            named = [window(task)]
            asked = others(task)
            later = window(task)
            if action == "forget":
                self.assertTrue(self.request("stop", id=task["id"])["ok"])
            parameters = dict(closeOthers=asked, **({"expect": self.told(task)[0]} if action == "discard" else {}))
            self.assertTrue(self.request(action, id=task["id"], **parameters)["ok"])
            panes = roost.pane_inventory(self.socket)
            self.assertNotIn(named[0], panes)
            self.assertIn(later, panes)
        # Nor is a pane named of another session, or another task's, closed.
        def pid(pane):
            return int(roost.tmux(self.socket, "display", "-p", "-t", pane, "#{pane_pid}").stdout)

        task, other = self.create(name="mine"), self.create(name="another")
        self.assertTrue(self.request("retire", id=task["id"], closeOthers=[
            dict(pane=other["paneId"], pid=pid(other["paneId"])), dict(pane=yours, pid=pid(yours))])["ok"])
        panes = roost.pane_inventory(self.socket)
        self.assertIn(other["paneId"], panes)
        self.assertIn(yours, panes)
        # Nor one whose process isn't the one you were asked about, as a
        # pane ID tmux, started again, gives another.
        task = self.create(name="reused")
        named = window(task)
        self.assertTrue(self.request("retire", id=task["id"],
                                     closeOthers=[dict(pane=named, pid=pid(named) + 1)])["ok"])
        self.assertIn(named, roost.pane_inventory(self.socket))
        # Nor a window linked into another session too: it goes on there.
        task = self.create(name="linked")
        named = window(task)
        roost.tmux(self.socket, "link-window", "-d", "-s", named, "-t", other["session"] + ":")
        self.assertEqual(others(task), [])
        self.assertTrue(self.request("retire", id=task["id"],
                                     closeOthers=[dict(pane=named, pid=pid(named))])["ok"])
        self.assertIn(named, roost.pane_inventory(self.socket))
        # Nor one linked there between one close and the next.
        task = self.create(name="moved")
        first, second = window(task), window(task)
        asked = others(task)
        original = roost.tmux

        def linking(socket, *args, **kwargs):
            result = original(socket, *args, **kwargs)
            if args[:3] == ("kill-pane", "-t", first):
                original(socket, "link-window", "-d", "-s", second, "-t", other["session"] + ":")
            return result

        with patch.object(roost, "tmux", linking):
            roost.close_others(roost.Store(str(self.state)).read(task["id"]), asked)
        panes = roost.pane_inventory(self.socket)
        self.assertNotIn(first, panes)
        self.assertIn(second, panes)
        # A session the project's tasks shared, as before each had its own,
        # says nothing of the others there.
        window(other)
        record = roost.Store(str(self.state)).read(other["id"])
        inventory = roost.pane_inventory(self.socket)
        self.assertEqual(len(roost.session_others(record, inventory, [record])), 1)
        self.assertEqual(roost.session_others(record, inventory, [record, dict(record, id="0" * 32)]), [])

    def test_resuming_and_forgetting_leave_what_you_keep_beside_a_dead_agent(self):
        task = self.create()
        yours = roost.tmux(self.socket, "split-window", "-d", "-P", "-F", "#{pane_id}", "-t", task["paneId"],
                           "sleep 30").stdout.strip()
        self.request("send", id=task["id"], text="exit")
        self.wait(task, "exited")
        self.wait_for_pane_exit(task)
        self.assertTrue(self.request("resume", id=task["id"])["ok"])
        resumed = self.wait(task, "ready")
        panes = roost.pane_inventory(self.socket)
        self.assertNotIn(task["paneId"], panes)
        self.assertIn(yours, panes)
        self.request("send", id=task["id"], text="exit")
        self.wait(task, "exited")
        self.wait_for_pane_exit(resumed)
        roost.tmux(self.socket, "join-pane", "-d", "-s", resumed["paneId"], "-t", yours)
        self.assertTrue(self.request("forget", id=task["id"])["ok"])
        panes = roost.pane_inventory(self.socket)
        self.assertNotIn(resumed["paneId"], panes)
        self.assertIn(yours, panes)

    def test_what_tmux_starts_in_the_agents_pane_is_not_the_agent(self):
        task = self.create()
        self.assertTrue(self.request("send", id=task["id"], text="exit")["ok"])
        self.wait(task, "exited")
        self.wait_for_pane_exit(task)
        self.assertIn("not running", self.request("send", id=task["id"], text="hello")["error"])
        marker = self.root / "ran as a command"
        roost.tmux(self.socket, "respawn-pane", "-t", task["paneId"], "/bin/sh")
        reply = self.request("send", id=task["id"], text="touch '%s'" % marker)
        self.assertIn("not running", reply["error"])
        time.sleep(.3)
        self.assertFalse(marker.exists())
        listed = self.request("list")["result"][0]
        self.assertEqual((listed["status"], listed["live"]), ("exited", False))
        self.assertNotIn("panePid", listed)
        # Resuming starts one beside it, which it leaves, as stopping does.
        self.assertTrue(self.request("resume", id=task["id"])["ok"])
        self.wait(task, "ready")
        self.assertFalse(roost.pane_inventory(self.socket)[task["paneId"]]["dead"])
        # Respawned under a working agent, the agent is gone.
        other = self.create(name="working")
        shell = self.request("shell", id=other["id"])["result"]["shellPaneId"]
        roost.tmux(self.socket, "respawn-pane", "-k", "-t", other["paneId"], "/bin/sh")
        self.assertEqual(next(t for t in self.request("list")["result"] if t["id"] == other["id"])["status"], "crashed")
        # Stopping leaves it, and closes the shell Roost opened.
        self.assertTrue(self.request("stop", id=other["id"])["ok"])
        panes = roost.pane_inventory(self.socket)
        self.assertIn(other["paneId"], panes)
        self.assertNotIn(shell, panes)
        # So do resuming and forgetting.
        for name, action in (("resumed", "resume"), ("forgotten", "forget")):
            other = self.create(name=name)
            shell = self.request("shell", id=other["id"])["result"]["shellPaneId"]
            roost.tmux(self.socket, "respawn-pane", "-k", "-t", other["paneId"], "/bin/sh")
            self.assertTrue(self.request(action, id=other["id"])["ok"])
            panes = roost.pane_inventory(self.socket)
            self.assertIn(other["paneId"], panes)
            self.assertNotIn(shell, panes)
        # With tmux not answering, a task is forgotten all the same.
        other = self.create(name="unread")
        with patch.object(roost, "pane_inventory", return_value=None):
            self.assertTrue(self.request("forget", id=other["id"])["ok"])

    def test_a_task_from_before_the_runner_was_noted_stays_its_agents(self):
        task = self.create()
        store = roost.Store(str(self.state))
        record = store.read(task["id"])
        self.assertTrue(record["panePid"])
        del record["panePid"]
        store.save(record)
        listed = self.request("list")["result"][0]
        self.assertEqual((listed["status"], listed["live"]), ("ready", True))
        self.assertTrue(self.request("send", id=task["id"], text="hello")["ok"])

    def test_a_dialog_as_a_task_resumes_says_what_it_asks(self):
        fake = self.root / "asks.py"
        fake.write_text(textwrap.dedent("""\
            import json, os, subprocess, sys, time, uuid
            from pathlib import Path
            settings = json.loads(Path(sys.argv[sys.argv.index("--settings") + 1]).read_text())
            session = str(uuid.uuid4())

            def event(name, **fields):
                payload = dict(hook_event_name=name, session_id=session, **fields)
                for matcher in settings["hooks"].get(name, []):
                    for hook in matcher["hooks"]:
                        subprocess.run(hook["command"], input=json.dumps(payload), text=True, shell=True, check=True)

            def report(fields):
                os.write(1, b"\\x1b]7501;" + fields.encode() + b"\\x1b\\\\")

            if "--resume" in sys.argv:
                report("state=blocked:kind=question")
                time.sleep(60)
            event("SessionStart")
            report("state=idle")
            for line in sys.stdin:
                report("state=working")
                event("PermissionRequest", tool_name="Bash", tool_input=dict(command=line.strip()))
                report("state=blocked:kind=permission")
            """))

        def asked_again(name, ask):
            task = self.create(name=name, command=[sys.executable, str(fake)], programStatus=True)
            if ask:
                self.assertTrue(self.request("send", id=task["id"], text="make deploy")["ok"])
                self.assertEqual(self.wait(task, "permission")["request"], "Asks to run make deploy")
            self.assertTrue(self.request("stop", id=task["id"])["ok"])
            self.assertTrue(self.request("resume", id=task["id"], programStatus=True)["ok"])
            return self.wait(task, "permission")

        record = asked_again("asked", True)
        self.assertEqual(record["request"], "Asks you a question")
        self.assertFalse({"requestCommand", "requestCall"} & set(record))
        self.assertEqual(asked_again("quiet", False)["request"], "Asks you a question")

    def test_old_hooks_cannot_overwrite_resumed_run_or_retirement(self):
        task = self.create()
        old = self.wait(task, "ready")
        self.request("stop", id=task["id"])
        self.request("resume", id=task["id"])
        self.wait(task, "ready")
        store = roost.Store(str(self.state))
        roost.update_hook(store, task["id"], dict(hook_event_name="SessionEnd"), old["runId"])
        self.assertEqual(store.read(task["id"])["status"], "ready")
        self.assertTrue(self.request("retire", id=task["id"])["ok"])
        # Retirement deletes the record; a late hook cannot recreate it.
        with self.assertRaises(roost.RoostError):
            roost.update_hook(store, task["id"], dict(hook_event_name="UserPromptSubmit"))
        self.assertFalse(store.path(task["id"]).exists())
        self.assertFalse(store.path(task["id"]).with_suffix(".settings").exists())

    def test_concurrent_hooks_preserve_other_tasks_and_valid_json(self):
        tasks = [self.create(name="task " + str(i)) for i in range(2)]
        def write_event(task):
            store = roost.Store(str(self.state))
            for _ in range(8):
                roost.update_hook(store, task["id"], dict(hook_event_name="Stop"))
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(write_event, tasks))
        self.assertEqual(len(self.request("list")["result"]), 2)

    def test_failed_spawn_leaves_no_record_worktree_branch_or_session(self):
        before = self.git("worktree", "list", "--porcelain")
        with patch.object(roost, "enable_extended_keys", side_effect=roost.RoostError("tmux refused")):
            reply = self.request("create", directory=str(self.repo), name="bad spawn", socket=self.socket,
                                 command=[sys.executable, str(FAKE)])
        self.assertEqual(reply, dict(ok=False, error="tmux refused"))
        self.assertEqual(self.request("list")["result"], [])
        self.assertEqual(self.git("worktree", "list", "--porcelain"), before)
        self.assertEqual(self.git("branch", "--list", "roost/*"), "")
        self.assertEqual(roost.pane_inventory(self.socket), {})

    def test_a_task_starts_at_the_size_emacs_asks_for(self):
        size = lambda task: roost.tmux(self.socket, "display-message", "-p", "-t", task["paneId"],
                                       "#{pane_width}x#{pane_height}").stdout.strip()
        task = self.create(name="sized", size=dict(width=137, height=41))
        self.assertEqual(size(task), "137x41")
        self.assertTrue(self.request("stop", id=task["id"])["ok"])
        self.assertTrue(self.request("resume", id=task["id"], size=dict(width=120, height=33))["ok"])
        self.assertEqual(size(self.wait(task, "ready")), "120x33")
        # Nonsense is ignored, as when an older Emacs sends none.
        odd = self.create(name="odd", size=dict(width=True, height="tall"))
        self.assertEqual(size(odd), "80x24")

    def test_a_task_session_ends_with_the_task(self):
        # A session per task held a spare shell window, so each retired task
        # left its session behind.
        first, second = self.create(name="first"), self.create(name="second")
        sessions = lambda: set(roost.tmux(self.socket, "list-sessions", "-F", "#{session_name}",
                                          check=False).stdout.split())
        self.assertEqual(sessions(), {first["session"], second["session"]})
        windows = roost.tmux(self.socket, "list-windows", "-t", "=" + first["session"], "-F", "#{window_id}")
        self.assertEqual(windows.stdout.split(), [first["windowId"]])
        self.assertTrue(self.request("retire", id=first["id"])["ok"])
        self.assertEqual(sessions(), {second["session"]})
        self.assertTrue(self.request("stop", id=second["id"])["ok"])
        self.assertEqual(sessions(), set())
        # Resuming starts its session again, under the same name.
        self.assertTrue(self.request("resume", id=second["id"])["ok"])
        self.assertEqual(self.wait(second, "ready")["session"], second["session"])
        self.assertEqual(sessions(), {second["session"]})

    def test_a_session_an_older_emacs_asks_for_is_its_own_anyway(self):
        # roost-session-name used to put tasks in one session; each now has its own.
        task = self.create(name="odd session", session="odd:name.x")
        self.assertEqual(task["session"], roost.session_name(task["repo"], task["id"]))

    def test_detached_primary_task_retires_when_empty_and_forgets_when_not(self):
        self.git("checkout", "-q", "--detach")
        empty = self.create(name="empty")
        self.assertEqual(empty["integrationBranch"], "")
        # A fork has no branch to merge into either, though the primary has one now.
        self.git("checkout", "-q", "main")
        fork = self.create(name="fork", directory=empty["worktree"], base="HEAD")
        self.assertEqual(fork["integrationBranch"], "")
        self.request("stop", id=fork["id"])
        self.assertTrue(self.request("retire", id=fork["id"])["ok"])
        self.git("checkout", "-q", "--detach")
        self.request("stop", id=empty["id"])
        self.assertTrue(self.request("retire", id=empty["id"])["ok"])
        worked = self.create(name="worked")
        wt = Path(worked["worktree"])
        (wt / "hello").write_text("work\n")
        self.assertEqual(self.request("list", full=True)["result"][0]["ahead"], 0)
        self.git("commit", "-qam", "work", cwd=wt)
        # Its commits count from where it started, so Emacs asks to discard them.
        self.assertEqual(self.request("list", full=True)["result"][0]["ahead"], 1)
        self.request("stop", id=worked["id"])
        merge = self.request("merge", id=worked["id"])
        self.assertIn("detached HEAD", merge["error"])
        self.assertIn("forget", self.request("retire", id=worked["id"])["error"])
        forgotten = self.request("forget", id=worked["id"])["result"]
        self.assertEqual(forgotten["status"], "forgotten")
        self.assertEqual(forgotten["leftBehind"], ["worktree " + worked["worktree"], "branch " + worked["branch"]])
        self.assertEqual(self.request("list")["result"], [])
        self.assertEqual(self.git("show", worked["branch"] + ":hello"), "work")

    def test_retire_keeps_a_fork_whose_parent_branch_is_gone(self):
        parent = self.create(name="parent")
        wt = Path(parent["worktree"])
        (wt / "hello").write_text("parent work\n")
        self.git("commit", "-qam", "parent work", cwd=wt)
        reply = self.request("create", directory=str(wt), name="child", socket=self.socket, base="HEAD",
                             command=[sys.executable, str(FAKE)])
        child = self.wait(reply["result"], "ready")
        self.request("stop", id=parent["id"])
        self.request("forget", id=parent["id"])
        self.git("worktree", "remove", "--force", parent["worktree"])
        self.git("branch", "-D", parent["branch"])
        self.request("stop", id=child["id"])
        # The child's branch is now the only ref to the parent's commit.
        self.assertIn("unmerged commits", self.request("retire", id=child["id"])["error"])
        self.assertTrue(roost.ref_exists(self.repo, child["branch"]))

    def test_changes_after_an_update_are_only_the_tasks_own(self):
        task = self.create()
        wt = Path(task["worktree"])
        (wt / "task").write_text("task\n")
        self.git("add", ".", cwd=wt)
        self.git("commit", "-qm", "task", cwd=wt)
        (self.repo / "other").write_text("main moved\nand again\n")
        self.git("add", ".")
        self.git("commit", "-qm", "main moved")
        self.assertEqual(self.request("list", full=True)["result"][0]["behind"], 1)
        self.assertTrue(self.request("update", id=task["id"])["ok"])
        listed = self.request("list", full=True)["result"][0]
        self.assertEqual((listed["ahead"], listed["behind"]), (1, 0))
        self.assertEqual(listed["diff"], "1 file changed, 1 insertion(+)")

    def test_update_allows_untracked_files_and_lists_missing_worktrees(self):
        task = self.create()
        wt = Path(task["worktree"])
        (wt / "scratch.txt").write_text("not tracked\n")
        (self.repo / "other").write_text("main moved\n")
        self.git("add", ".")
        self.git("commit", "-qm", "main moved")
        self.assertTrue(self.request("update", id=task["id"])["result"]["update"]["changed"])
        self.request("stop", id=task["id"])
        self.git("worktree", "remove", "--force", task["worktree"])
        self.assertTrue(self.request("list", full=True)["result"][0]["worktreeMissing"])

    def test_retire_finishes_when_worktree_and_branch_were_removed_by_hand(self):
        task = self.create()
        self.request("stop", id=task["id"])
        self.git("worktree", "remove", task["worktree"])
        self.git("branch", "-D", task["branch"])
        self.assertTrue(self.request("retire", id=task["id"])["ok"])
        self.assertEqual(self.request("list")["result"], [])

    def test_discard_says_what_it_would_lose_then_deletes_everything(self):
        task = self.create()
        wt = Path(task["worktree"])
        (wt / "hello").write_text("changed\n")
        self.git("commit", "-qam", "one", cwd=wt)
        (wt / "hello").write_text("changed again\n")
        (wt / "new").write_text("untracked\n")
        told = self.request("discard", id=task["id"], dryRun=True)["result"]["discard"]
        self.assertEqual((told["commits"], told["changes"]), (1, 2))
        # Nothing changed yet.
        self.assertIn(task["paneId"], roost.pane_inventory(self.socket))
        # A commit since then: refused.
        self.git("commit", "-qam", "two", cwd=wt)
        self.assertIn("moved", self.request("discard", id=task["id"], expect=told["commit"])["error"])
        told = self.request("discard", id=task["id"], dryRun=True)["result"]["discard"]
        self.assertEqual((told["commits"], told["changes"]), (2, 1))
        reply = self.request("discard", id=task["id"], expect=told["commit"])
        self.assertTrue(reply["ok"], reply)
        self.assertEqual(reply["result"]["status"], "discarded")
        self.assertFalse(wt.exists())
        self.assertFalse(roost.ref_exists(self.repo, task["branch"]))
        self.assertNotIn(task["paneId"], roost.pane_inventory(self.socket) or {})
        self.assertEqual(self.request("list")["result"], [])
        self.assertEqual(self.git("show", "HEAD:hello"), "base")

    def told(self, task):
        """What a discard's question says of TASK, as Emacs sends it back."""
        told = dict(self.request("discard", id=task["id"], dryRun=True)["result"]["discard"])
        return told.pop("commit"), told

    def assert_not_discarded(self, task, reply):
        """REPLY refused, for holding more than you were told, with TASK as it was."""
        self.assertIn("more than you were told", reply["error"])
        self.assertTrue(Path(task["worktree"]).exists())
        self.assertTrue(roost.ref_exists(self.repo, task["branch"]))
        # Nothing done on the way to refusing.
        self.assertIn(task["paneId"], roost.pane_inventory(self.socket))
        self.assertEqual(roost.Store(str(self.state)).read(task["id"])["status"], "ready")

    def test_a_file_written_since_you_were_told_stops_a_discard(self):
        task = self.create()
        commit, told = self.told(task)
        self.assertEqual((told["commits"], told["changes"]), (0, 0))
        written = Path(task["worktree"]) / "written-while-you-read"
        written.write_text("work\n")
        self.assert_not_discarded(task, self.request("discard", id=task["id"], expect=commit, told=told))
        self.assertTrue(written.exists())
        # Asked again, it says so, and you know what you are losing.
        commit, told = self.told(task)
        self.assertEqual(told["changes"], 1)
        self.assertTrue(self.request("discard", id=task["id"], expect=commit, told=told)["ok"])
        self.assertFalse(Path(task["worktree"]).exists())

    def test_a_commit_on_a_detached_head_since_you_were_told_stops_a_discard(self):
        # The branch stays where it was.
        task = self.create()
        self.git("checkout", "-q", "--detach", cwd=task["worktree"])
        commit, told = self.told(task)
        self.assertEqual(told["commits"], 0)
        self.commit_in(task, "on-a-detached-head")
        self.assert_not_discarded(task, self.request("discard", id=task["id"], expect=commit, told=told))

    def test_a_second_file_stops_a_discard_you_typed_the_name_for(self):
        task = self.create()
        wt = Path(task["worktree"])
        (wt / "one").write_text("one\n")
        commit, told = self.told(task)
        self.assertEqual(told["changes"], 1)
        (wt / "two").write_text("two\n")
        self.assert_not_discarded(task, self.request("discard", id=task["id"], expect=commit, told=told))

    def test_a_worktree_the_agent_made_since_you_were_told_stops_a_discard(self):
        task = self.create()
        commit, told = self.told(task)
        self.assertEqual(told["agentWorktrees"], 0)
        self.agent_worktree(task)
        self.assertEqual(self.told(task)[1]["agentWorktrees"], 1)
        self.assert_not_discarded(task, self.request("discard", id=task["id"], expect=commit, told=told))

    def test_more_files_in_a_new_folder_stop_a_discard_you_typed_the_name_for(self):
        # Git would list the folder once, however many it holds.
        task = self.create()
        folder = Path(task["worktree"]) / "out"
        folder.mkdir()
        (folder / "one").write_text("one\n")
        commit, told = self.told(task)
        self.assertEqual(told["changes"], 1)
        (folder / "two").write_text("two\n")
        self.assert_not_discarded(task, self.request("discard", id=task["id"], expect=commit, told=told))
        self.assertEqual(self.told(task)[1]["changes"], 2)

    def test_a_task_at_work_that_holds_more_says_to_stop_its_agent(self):
        # Or each time you ask, it would have written more.
        task = self.create()
        commit, told = self.told(task)
        store = roost.Store(str(self.state))
        store.save(dict(store.read(task["id"]), status="running"))
        (Path(task["worktree"]) / "written").write_text("work\n")
        error = self.request("discard", id=task["id"], expect=commit, told=told)["error"]
        self.assertIn("stop it (K)", error)
        self.assertIn(task["paneId"], roost.pane_inventory(self.socket))

    def test_a_discard_goes_with_nothing_new_or_with_less_than_you_were_told(self):
        for less in (False, True):
            task = self.create(name="less" if less else "same")
            wt = Path(task["worktree"])
            (wt / "one").write_text("one\n")
            (wt / "two").write_text("two\n")
            commit, told = self.told(task)
            self.assertEqual(told["changes"], 2)
            if less:
                (wt / "two").unlink()
            reply = self.request("discard", id=task["id"], expect=commit, told=told)
            self.assertTrue(reply["ok"], reply)
            self.assertFalse(wt.exists())

    def test_a_worktree_git_cant_read_counts_every_file_a_discard_would_lose(self):
        # Not none: a damaged index says nothing of what is there, and
        # discarding is still the way out of such a worktree.
        task = self.create()
        wt = Path(task["worktree"])
        commit, told = self.told(task)
        self.assertEqual(told["changes"], 0)
        (wt / self.git("rev-parse", "--git-path", "index", cwd=wt)).write_bytes(b"damaged")
        self.assertNotEqual(roost.read_git(wt, "status").returncode, 0)
        self.assert_not_discarded(task, self.request("discard", id=task["id"], expect=commit, told=told))
        commit, told = self.told(task)
        self.assertGreater(told["changes"], 0)
        self.assertTrue(self.request("discard", id=task["id"], expect=commit, told=told)["ok"])
        self.assertFalse(wt.exists())

    def test_a_discard_that_says_only_where_the_branch_was_goes_as_before(self):
        task = self.create()
        commit, _ = self.told(task)
        (Path(task["worktree"]) / "written").write_text("work\n")
        self.assertTrue(self.request("discard", id=task["id"], expect=commit)["ok"])

    def test_discard_counts_only_commits_no_other_branch_holds(self):
        task = self.create()
        wt = Path(task["worktree"])
        (wt / "hello").write_text("changed\n")
        self.git("commit", "-qam", "kept elsewhere", cwd=wt)
        self.git("branch", "keep", task["branch"])
        told = self.request("discard", id=task["id"], dryRun=True)["result"]["discard"]
        self.assertEqual((told["commits"], told["changes"]), (0, 0))
        self.assertTrue(self.request("discard", id=task["id"], expect=told["commit"])["ok"])
        self.assertTrue(roost.ref_exists(self.repo, "keep"))

    def agent_worktree(self, task, name="probe", start=None, branch=None, report=True):
        """A worktree of TASK's agent, as its EnterWorktree tool makes and
        reports it: in the primary checkout's .claude/worktrees, on a branch
        of its name, locked as Claude locks it. Claude 2.1.317 said so."""
        own = self.repo / ".claude" / "worktrees" / name
        self.git("worktree", "add", "-q", "-b", branch or "worktree-" + name, str(own), start or task["branch"])
        self.git("worktree", "lock", "--reason", "claude session %s (pid 1 start Fri Nov  6 19:19:32 2026)" % name,
                 str(own))
        if report:
            self.report_entered(task, own, dict(name=name))
        return own

    def report_entered(self, task, place, arguments, verb="Created"):
        """What the hooks of TASK's agent say as it enters the worktree at
        PLACE, as Claude 2.1.317 said it, and ends its turn. VERB is as
        EnterWorktree's reply has it."""
        store = roost.Store(str(self.state))
        branch = "worktree-" + place.name
        said = "%s worktree at “%s” on branch “%s”. The session is now working in the worktree." % (
            verb, place, branch)
        roost.update_hook(store, task["id"],
                          dict(hook_event_name="PostToolUse", tool_name="EnterWorktree", tool_input=arguments,
                               tool_response=dict(worktreePath=str(place), worktreeBranch=branch, message=said),
                               cwd=str(place)), task["runId"])
        roost.update_hook(store, task["id"], dict(hook_event_name="Stop", cwd=str(place)), task["runId"])

    def test_work_in_a_worktree_the_agent_made_keeps_the_task_from_retiring(self):
        task = self.create()
        store = roost.Store(str(self.state))
        settings = json.loads(store.path(task["id"]).with_suffix(".settings").read_text())
        self.assertEqual(settings["worktree"], {"baseRef": "head"})
        # Claude makes its own worktrees in the primary checkout's .claude/worktrees.
        own = self.agent_worktree(task)
        self.git("worktree", "unlock", str(own))
        roost.update_hook(store, task["id"], dict(hook_event_name="UserPromptSubmit", cwd=str(own / "src")),
                          task["runId"])
        roost.update_hook(store, task["id"], dict(hook_event_name="Stop", cwd=str(own)), task["runId"])
        self.assertEqual(store.read(task["id"])["agentWorktrees"], [str(own.resolve())])
        listed = self.request("list", full=True)["result"][0]
        self.assertEqual(listed["agentWork"], [dict(path=str(own.resolve()), branch="worktree-probe",
                                                    made=True, ahead=0, dirty=False)])
        (own / "hello").write_text("made there\n")
        self.git("commit", "-qam", "there", cwd=own)
        listed = self.request("list", full=True)["result"][0]
        self.assertEqual(listed["agentWork"][0]["ahead"], 1)
        error = self.request("retire", id=task["id"])["error"]
        self.assertIn("left work in its own worktree", error)
        self.assertIn("1 commit not on the task's branch", error)
        self.assertIn(task["paneId"], roost.pane_inventory(self.socket))
        self.git("worktree", "remove", "--force", str(own))
        self.assertTrue(self.request("retire", id=task["id"])["ok"])

    def test_discard_a_task_whose_agent_moved_to_another_branch(self):
        # The case for throwing it away; it used to be refused.
        task = self.create()
        wt = Path(task["worktree"])
        self.git("checkout", "-q", "-b", "agent-idea", cwd=wt)
        (wt / "hello").write_text("idea\n")
        self.git("commit", "-qam", "idea", cwd=wt)
        self.git("checkout", "-q", "--detach", cwd=wt)
        (wt / "hello").write_text("detached\n")
        self.git("commit", "-qam", "detached", cwd=wt)
        told = self.request("discard", id=task["id"], dryRun=True)["result"]["discard"]
        # The detached commit is lost; agent-idea keeps its own.
        self.assertEqual(told["commits"], 1)
        self.assertTrue(self.request("discard", id=task["id"], expect=told["commit"])["ok"])
        self.assertFalse(wt.exists())
        self.assertTrue(roost.ref_exists(self.repo, "agent-idea"))

    def test_discard_a_task_whose_repository_is_gone(self):
        task = self.create()
        shutil.rmtree(self.repo)
        told = self.request("discard", id=task["id"], dryRun=True)["result"]["discard"]
        reply = self.request("discard", id=task["id"], expect=told["commit"])
        self.assertTrue(reply["ok"], reply)
        self.assertFalse(Path(task["worktree"]).exists())
        self.assertEqual(self.request("list")["result"], [])

    def test_discard_takes_the_agents_own_worktrees_with_it(self):
        task = self.create()
        own = self.agent_worktree(task)
        (own / "hello").write_text("there\n")
        self.git("commit", "-qam", "there", cwd=own)
        (own / "scratch").write_text("untracked\n")
        told = self.request("discard", id=task["id"], dryRun=True)["result"]["discard"]
        self.assertEqual((told["commits"], told["changes"], told["agentWorktrees"]), (1, 1, 1))
        self.assertTrue(self.request("discard", id=task["id"], expect=told["commit"])["ok"])
        self.assertFalse(own.exists())
        self.assertFalse(roost.ref_exists(self.repo, "worktree-probe"))

    def test_retiring_removes_the_agents_empty_worktrees(self):
        task = self.create()
        own = self.agent_worktree(task)
        reply = self.request("retire", id=task["id"])
        self.assertTrue(reply["ok"], reply)
        self.assertFalse(own.exists())
        self.assertFalse(roost.ref_exists(self.repo, "worktree-probe"))
        self.assertEqual(reply["result"]["leftBehind"], [])

    def test_retiring_removes_an_isolated_subagents_worktree(self):
        # As Claude names and locks them, for the subagent whose hooks say so.
        for folder, agent in (("agent-a885dbd82c2f92813", "a885dbd82c2f92813"), ("agent-a885dbd8", "a885dbd82c2f92813")):
            with self.subTest(folder=folder):
                task = self.create()
                store = roost.Store(str(self.state))
                own = self.agent_worktree(task, folder, report=False)
                roost.update_hook(store, task["id"], dict(hook_event_name="PreToolUse", tool_name="Bash", cwd=str(own),
                                                          agent_id=agent), task["runId"])
                roost.update_hook(store, task["id"], dict(hook_event_name="Stop", cwd=task["worktree"]), task["runId"])
                reply = self.request("retire", id=task["id"])
                self.assertTrue(reply["ok"], reply)
                self.assertFalse(own.exists())
                self.assertFalse(roost.ref_exists(self.repo, "worktree-" + folder))

    def test_a_workflows_folder_names_no_agent_so_it_stays(self):
        # Any subagent may visit one of another session's.
        task = self.create()
        store = roost.Store(str(self.state))
        own = self.agent_worktree(task, "wf_a885dbd8-2c2-1", report=False)
        roost.update_hook(store, task["id"], dict(hook_event_name="PreToolUse", tool_name="Bash", cwd=str(own),
                                                  agent_id="a0000000000000000"), task["runId"])
        roost.update_hook(store, task["id"], dict(hook_event_name="Stop", cwd=task["worktree"]), task["runId"])
        told = self.request("discard", id=task["id"], dryRun=True)["result"]["discard"]
        self.assertTrue(self.request("discard", id=task["id"], expect=told["commit"])["ok"])
        self.assertTrue(own.exists())
        self.assertTrue(roost.ref_exists(self.repo, "worktree-wf_a885dbd8-2c2-1"))

    def test_a_worktree_made_later_at_the_same_path_isnt_the_agents(self):
        # Its agent's went, and another session's took its name.
        task = self.create()
        own = self.agent_worktree(task)
        self.git("worktree", "remove", "--force", "--force", str(own))
        self.git("branch", "-D", "worktree-probe")
        time.sleep(0.01)
        self.git("worktree", "add", "-q", "-b", "worktree-probe", str(own), task["branch"])
        told = self.request("discard", id=task["id"], dryRun=True)["result"]["discard"]
        self.assertEqual(told["agentWorktrees"], 0)
        self.assertTrue(self.request("discard", id=task["id"], expect=told["commit"])["ok"])
        self.assertTrue(own.exists())
        self.assertTrue(roost.ref_exists(self.repo, "worktree-probe"))

    def test_a_worktree_its_agent_made_again_is_its_own(self):
        # The same name, by the same agent: what it holds keeps the task.
        task = self.create()
        own = self.agent_worktree(task)
        self.git("worktree", "remove", "--force", "--force", str(own))
        self.git("branch", "-D", "worktree-probe")
        time.sleep(0.01)
        self.agent_worktree(task)
        (own / "scratch").write_text("work\n")
        self.assertIn("left work in its own worktree", self.request("retire", id=task["id"])["error"])

    def test_a_worktree_with_no_stamp_noted_isnt_the_agents(self):
        # A hook that came once it had gone, then another session's at that path.
        task = self.create()
        own = self.repo / ".claude" / "worktrees" / "probe"
        self.report_entered(task, own, dict(name="probe"))
        self.git("worktree", "add", "-q", "-b", "worktree-probe", str(own), task["branch"])
        told = self.request("discard", id=task["id"], dryRun=True)["result"]["discard"]
        self.assertTrue(self.request("discard", id=task["id"], expect=told["commit"])["ok"])
        self.assertTrue(own.exists())

    def test_a_branch_a_teardown_command_leaves_is_kept(self):
        # It switched the worktree away, so what it was on may be yours now.
        task = self.create()
        own = self.agent_worktree(task)
        self.git("branch", "release", task["branch"])
        leave = 'git -C %s switch -q release' % shlex.quote(str(own))
        reply = self.request("retire", id=task["id"], teardown=leave)
        self.assertTrue(reply["ok"], reply)
        self.assertFalse(own.exists())
        self.assertTrue(roost.ref_exists(self.repo, "worktree-probe"))
        self.assertTrue(roost.ref_exists(self.repo, "release"))

    def test_a_worktree_another_session_made_during_teardown_stays(self):
        task = self.create()
        own = self.agent_worktree(task)
        replace = ('git -C "$ROOST_REPO" worktree remove --force --force %s && git -C "$ROOST_REPO" branch -D worktree-probe'
                   ' && sleep 0.01 && git -C "$ROOST_REPO" worktree add -q -b worktree-probe %s %s'
                   % (shlex.quote(str(own)), shlex.quote(str(own)), shlex.quote(task["branch"])))
        reply = self.request("retire", id=task["id"], teardown=replace)
        self.assertTrue(reply["ok"], reply)
        self.assertTrue(own.exists())
        self.assertTrue(roost.ref_exists(self.repo, "worktree-probe"))

    def test_a_branch_that_goes_with_the_task_keeps_none_of_its_commits(self):
        """Retire deletes the task's branch once another has its commits.
        The branch Claude made for a worktree its agent made is no such
        branch: retire removes it too. It was taken for one when `B` named
        it as the branch to merge into, and for a fork that never committed,
        once its source had gone. The model found it:
        TaskOnHost.proof-goes*.cfg."""
        def retargeted():
            task = self.create(name="retargeted")
            tip = self.commit_in(task)
            own = self.agent_worktree(task, "one")
            self.assertTrue(self.request("retarget", id=task["id"], base="worktree-one")["ok"])
            # It has commits of its own, so only the branch it merges into
            # keeps them for it: `B` names the one that stays.
            return task, tip, own, lambda: self.assertTrue(
                self.request("retarget", id=task["id"], base="keep-one")["ok"])

        def forked():
            source = self.create(name="source")
            tip = self.commit_in(source)
            task = self.create(name="fork", directory=source["worktree"], base="HEAD")
            # The fork has the source's commit, so discarding the source loses none.
            told = self.request("discard", id=source["id"], dryRun=True)["result"]["discard"]
            self.assertEqual(told["commits"], 0)
            self.assertTrue(self.request("discard", id=source["id"], expect=told["commit"], told=told)["ok"])
            # It never committed, so any branch that stays keeps its start.
            return task, tip, self.agent_worktree(task, "two"), lambda: None

        for case in (retargeted, forked):
            with self.subTest(case=case.__name__):
                task, tip, own, kept_there = case()
                branch = "worktree-" + own.name
                self.assertEqual(self.git("rev-parse", branch), tip)
                reply = self.request("retire", id=task["id"])
                self.assertIn("unmerged commits", reply.get("error", ""), reply)
                self.assertEqual(self.git("rev-parse", task["branch"]), tip)
                self.assertTrue(own.exists())
                self.assertTrue(roost.ref_exists(self.repo, branch))
                # Refused before its agent was stopped.
                self.assertIn(task["paneId"], roost.pane_inventory(self.socket))
                # On a branch that stays, they are kept, and the task goes.
                self.git("branch", "keep-" + own.name, tip)
                kept_there()
                reply = self.request("retire", id=task["id"])
                self.assertTrue(reply["ok"], reply)
                self.assertFalse(own.exists())
                self.assertFalse(roost.ref_exists(self.repo, branch))
                self.assertFalse(roost.ref_exists(self.repo, task["branch"]))
                self.assertEqual(self.git("rev-parse", "keep-" + own.name), tip)

    def test_two_tasks_that_share_a_commit_never_both_go_on_the_others_word(self):
        """A fork that never committed and the task it was made from: only
        their two branches have the source's commit, and each loses nothing
        while the other's branch stays. Finished at once, each counted on
        the other's branch, both went, and the commit with them. Now a
        branch whose task's worktree is going keeps nothing for another.
        The teardown command acts in that moment, with the registry lock
        let go. The model found it: TaskOnHost.going-counts*.cfg."""
        def kept(commit):
            """The branches that have COMMIT."""
            return self.git("for-each-ref", "--format=%(refname)", "--contains", commit)

        for first, action in (("fork", "retire"), ("fork", "discard"), ("source", "discard")):
            with self.subTest(first=first, action=action):
                source = self.create(name="source")
                tip = self.commit_in(source)
                fork = self.create(name="fork", directory=source["worktree"], base="HEAD")
                one, other = (fork, source) if first == "fork" else (source, fork)
                told = {task["id"]: self.request("discard", id=task["id"], dryRun=True)["result"]["discard"]
                        for task in (one, other)}
                self.assertEqual([said["commits"] for said in told.values()], [0, 0])
                asked = dict(root=str(self.state), action="discard", id=other["id"],
                             expect=told[other["id"]]["commit"], told=told[other["id"]])
                reply = self.root / ("reply-%s-%s" % (first, action))
                meanwhile = "printf %%s %s | %s %s rpc > %s" % (
                    shlex.quote(json.dumps(asked)), shlex.quote(sys.executable), shlex.quote(str(SOURCE)),
                    shlex.quote(str(reply)))
                if action == "retire":
                    finished = self.request("retire", id=one["id"], teardown=meanwhile)
                else:
                    finished = self.request("discard", id=one["id"], expect=told[one["id"]]["commit"],
                                            told=told[one["id"]], teardown=meanwhile)
                self.assertTrue(finished["ok"], finished)
                self.assertFalse(roost.ref_exists(self.repo, one["branch"]))
                # The other keeps the commit: it was told it would lose none, and now would.
                self.assertEqual(kept(tip), "refs/heads/" + other["branch"])
                said = json.loads(reply.read_text())
                self.assertIn("holds more than you were told", said.get("error", ""), said)
                # Asked again, it says so, and you choose.
                again = self.request("discard", id=other["id"], dryRun=True)["result"]["discard"]
                self.assertEqual(again["commits"], 1)
                self.assertTrue(self.request("discard", id=other["id"], expect=again["commit"], told=again)["ok"])
        # Retiring the other in that moment is refused the same way.
        source = self.create(name="source")
        tip = self.commit_in(source)
        fork = self.create(name="fork", directory=source["worktree"], base="HEAD")
        told = self.request("discard", id=source["id"], dryRun=True)["result"]["discard"]
        reply = self.root / "reply-retire"
        meanwhile = "printf %%s %s | %s %s rpc > %s" % (
            shlex.quote(json.dumps(dict(root=str(self.state), action="retire", id=fork["id"]))),
            shlex.quote(sys.executable), shlex.quote(str(SOURCE)), shlex.quote(str(reply)))
        self.assertTrue(self.request("discard", id=source["id"], expect=told["commit"], told=told,
                                     teardown=meanwhile)["ok"])
        self.assertEqual(kept(tip), "refs/heads/" + fork["branch"])
        said = json.loads(reply.read_text())
        self.assertIn("unmerged commits", said.get("error", ""), said)

    def test_work_in_the_agents_worktree_after_it_stopped_stays(self):
        """Retire and discard look at its agent's worktree as its agent
        stops; something else may work there before it goes, as the
        teardown command does here. What it left stays, and the reply says
        so. The model found it: TaskOnHost.x-not-seen-again*.cfg."""
        own = self.repo / ".claude" / "worktrees" / "probe"
        commits = 'cd %s && echo more > hello && git commit -qam more' % shlex.quote(str(own))
        writes = 'echo new > %s/scratch' % shlex.quote(str(own))
        for action, command in (("retire", commits), ("retire", writes), ("discard", commits), ("discard", writes)):
            with self.subTest(action=action, command=command):
                task = self.create()
                self.agent_worktree(task)
                told = self.request("discard", id=task["id"], dryRun=True)["result"]["discard"]
                self.assertEqual((told["commits"], told["changes"], told["agentWorktrees"]), (0, 0, 1))
                head = self.git("rev-parse", "worktree-probe")
                if action == "discard":
                    reply = self.request("discard", id=task["id"], expect=told["commit"], told=told, teardown=command)
                else:
                    reply = self.request("retire", id=task["id"], teardown=command)
                self.assertTrue(reply["ok"], reply)
                self.assertTrue(own.exists())
                self.assertTrue(roost.ref_exists(self.repo, "worktree-probe"))
                self.assertEqual(reply["result"]["leftBehind"], ["worktree %s" % own.resolve(), "branch worktree-probe"])
                if command == commits:
                    self.assertNotEqual(self.git("rev-parse", "worktree-probe"), head)
                else:
                    self.assertTrue((own / "scratch").is_file())
                self.git("worktree", "remove", "--force", "--force", str(own))
                self.git("branch", "-D", "worktree-probe")

    def test_work_in_the_agents_worktree_stays_with_the_task_branch_gone(self):
        # Nothing to count its commits past: what it holds is its HEAD.
        task = self.create()
        own = self.agent_worktree(task)
        self.git("checkout", "-q", "--detach", cwd=task["worktree"])
        self.git("branch", "-D", task["branch"])
        told = self.request("discard", id=task["id"], dryRun=True)["result"]["discard"]
        commits = 'cd %s && echo more > hello && git commit -qam more' % shlex.quote(str(own))
        reply = self.request("discard", id=task["id"], expect=told["commit"], told=told, teardown=commits)
        self.assertTrue(reply["ok"], reply)
        self.assertTrue(own.exists())
        self.assertTrue(roost.ref_exists(self.repo, "worktree-probe"))

    def test_a_file_written_as_retire_reads_the_agents_worktree_stays(self):
        # Between its reads of whether x is clean and of what x holds.
        task = self.create()
        own = self.agent_worktree(task)
        seen = roost.agent_worktree_seen
        written = []

        def write_then_see(task, path):
            if not written:
                written.append(True)
                (own / "scratch").write_text("work\n")
            return seen(task, path)

        with patch.object(roost, "agent_worktree_seen", write_then_see):
            reply = self.request("retire", id=task["id"])
        self.assertTrue(reply["ok"], reply)
        self.assertTrue((own / "scratch").is_file())

    def test_a_file_written_again_in_the_agents_worktree_stays_on_discard(self):
        # What you were told of is there still, with more in it.
        task = self.create()
        own = self.agent_worktree(task)
        (own / "scratch").write_text("work\n")
        told = self.request("discard", id=task["id"], dryRun=True)["result"]["discard"]
        self.assertEqual(told["changes"], 1)
        more = 'sleep 0.01; echo more >> %s/scratch' % shlex.quote(str(own))
        reply = self.request("discard", id=task["id"], expect=told["commit"], told=told, teardown=more)
        self.assertTrue(reply["ok"], reply)
        self.assertEqual((own / "scratch").read_text(), "work\nmore\n")

    def test_work_in_a_submodule_of_the_agents_worktree_stays(self):
        self.add_submodule()
        task = self.create()
        own = self.agent_worktree(task)
        self.check_out_submodules(own)
        # On a branch there, with lib back where the task has it.
        commits = ('cd %s/lib && git checkout -q -b idea && echo more > more && git add more && git commit -qm more'
                   ' && git checkout -q --detach HEAD~' % shlex.quote(str(own)))
        reply = self.request("retire", id=task["id"], teardown=commits)
        self.assertTrue(reply["ok"], reply)
        self.assertTrue(own.exists())

    def test_a_commit_in_a_submodule_as_retire_reads_the_agents_worktree_stays(self):
        # On a branch of lib's, made just before retire reads what x holds,
        # with lib back where it was.
        self.add_submodule()
        task = self.create()
        own = self.agent_worktree(task)
        self.check_out_submodules(own)
        seen = roost.agent_worktree_seen
        made = []

        def commit_then_see(task, path):
            if not made:
                made.append(True)
                self.git("checkout", "-q", "-b", "idea", cwd=own / "lib")
                self.commit_in_submodule(own)
                self.git("checkout", "-q", "--detach", "HEAD~", cwd=own / "lib")
            return seen(task, path)

        with patch.object(roost, "agent_worktree_seen", commit_then_see):
            reply = self.request("retire", id=task["id"])
        self.assertTrue(reply["ok"], reply)
        self.assertTrue(own.exists())

    def test_a_change_only_to_what_is_staged_in_the_agents_worktree_stays_on_discard(self):
        # A file staged and changed again, so its status stays as it was
        # when the teardown command stages something else in its place.
        task = self.create()
        own = self.agent_worktree(task)
        name = self.git("ls-files", cwd=own).split("\n")[0]
        (own / name).write_text("staged\n")
        self.git("add", name, cwd=own)
        (own / name).write_text("staged, then changed\n")
        again = self.root / "again"
        again.write_text("staged again\n")
        blob = self.git("hash-object", "-w", str(again), cwd=own)
        told = self.request("discard", id=task["id"], dryRun=True)["result"]["discard"]
        stage = "git -C %s update-index --cacheinfo 100644,%s,%s" % (
            shlex.quote(str(own)), blob, shlex.quote(name))
        reply = self.request("discard", id=task["id"], expect=told["commit"], told=told, teardown=stage)
        self.assertTrue(reply["ok"], reply)
        self.assertEqual(self.git("show", ":" + name, cwd=own), "staged again")

    def test_a_file_whose_name_cant_be_read_in_the_agents_worktree_stays(self):
        # As a name not in UTF-8 comes back from Git changed: nothing then
        # tells whether it was written again.
        task = self.create()
        own = self.agent_worktree(task)
        try:
            with open(os.path.join(os.fsencode(own), b"caf\xe9"), "w") as file:
                file.write("work\n")
        except OSError:
            self.skipTest("This file system takes only names in UTF-8")
        self.assertIsNone(roost.agent_worktree_seen(task, str(own)))
        told = self.request("discard", id=task["id"], dryRun=True)["result"]["discard"]
        reply = self.request("discard", id=task["id"], expect=told["commit"], told=told)
        self.assertTrue(reply["ok"], reply)
        self.assertTrue(own.exists())

    def test_a_file_that_cant_be_looked_at_in_the_agents_worktree_stays(self):
        # A file Git lists that isn't there to look at, nor gone as Git has it.
        task = self.create()
        own = self.agent_worktree(task)
        (own / "scratch").write_text("work\n")
        lstat = os.lstat

        def unreadable(path, *args, **kwargs):
            if os.path.basename(path) == "scratch":
                raise PermissionError(errno.EACCES, "Permission denied", path)
            return lstat(path, *args, **kwargs)

        with patch.object(roost.os, "lstat", unreadable):
            self.assertIsNone(roost.agent_worktree_seen(task, str(own)))
        # One Git has as gone is still seen.
        (own / "scratch").unlink()
        (own / "gone").write_text("work\n")
        self.git("add", "gone", cwd=own)
        os.remove(own / "gone")
        self.assertIsNotNone(roost.agent_worktree_seen(task, str(own)))

    def test_a_worktree_made_where_the_agents_was_moved_from_stays(self):
        # As Roost reads it to remove it: its own, moved, keeps its Git
        # directory and stamp, and the one there now is another's.
        task = self.create()
        own = self.agent_worktree(task)
        moved = self.root / "moved"
        seen, remove_agent_worktrees = roost.agent_worktree_seen, roost.remove_agent_worktrees
        removing, replaced = [], []

        def replace_then_see(task, path):
            if removing and not replaced:
                replaced.append(True)
                self.git("worktree", "unlock", str(own))
                self.git("worktree", "move", str(own), str(moved))
                self.git("worktree", "add", "-q", "-b", "other", str(own), task["branch"])
            return seen(task, path)

        def remove(*args):
            removing.append(True)
            return remove_agent_worktrees(*args)

        with patch.object(roost, "agent_worktree_seen", replace_then_see), \
                patch.object(roost, "remove_agent_worktrees", remove):
            reply = self.request("retire", id=task["id"])
        self.assertTrue(replaced)
        self.assertTrue(reply["ok"], reply)
        self.assertTrue(own.exists())
        self.assertTrue(moved.exists())
        self.assertTrue(roost.ref_exists(self.repo, "other"))

    def test_a_worktree_made_at_the_agents_path_as_it_goes_stays(self):
        """You remove its agent's worktree, and another session makes one
        there, while Roost reads it to remove it.
        The model found it: TaskOnHost.x-stamp-first.cfg."""
        task = self.create()
        own = self.agent_worktree(task)
        read_git, remove_agent_worktrees = roost.read_git, roost.remove_agent_worktrees
        removing, replaced = [], []

        def replace_then_read(repo, *args, **kwargs):
            # As it reads what x holds, once it has found x there.
            if removing and Path(repo).resolve() == own.resolve() and args[-1:] == ("HEAD",) and not replaced:
                replaced.append(True)
                self.git("worktree", "remove", "--force", "--force", str(own))
                self.git("branch", "-D", "worktree-probe")
                time.sleep(0.01)
                self.git("worktree", "add", "-q", "-b", "worktree-probe", str(own), task["branch"])
            return read_git(repo, *args, **kwargs)

        def remove(*args):
            removing.append(True)
            return remove_agent_worktrees(*args)

        with patch.object(roost, "read_git", replace_then_read), \
                patch.object(roost, "remove_agent_worktrees", remove):
            reply = self.request("retire", id=task["id"])
        self.assertTrue(replaced)
        self.assertTrue(reply["ok"], reply)
        self.assertTrue(own.exists())
        self.assertTrue(roost.ref_exists(self.repo, "worktree-probe"))

    def test_a_subagent_of_another_id_didnt_make_its_folder(self):
        task = self.create()
        store = roost.Store(str(self.state))
        other = self.agent_worktree(task, "agent-a885dbd82c2f92813", report=False)
        roost.update_hook(store, task["id"], dict(hook_event_name="PreToolUse", tool_name="Bash", cwd=str(other),
                                                  agent_id="a000000000000000f"), task["runId"])
        roost.update_hook(store, task["id"], dict(hook_event_name="Stop", cwd=task["worktree"]), task["runId"])
        self.assertTrue(self.request("retire", id=task["id"])["ok"])
        self.assertTrue(other.exists())

    def test_a_task_from_before_it_was_noted_what_its_agent_made(self):
        """Its record says only where its agent went: what is there still
        keeps the task from retiring, and shows, but none of it goes."""
        task = self.create()
        store = roost.Store(str(self.state))
        own = self.agent_worktree(task)
        record = store.read(task["id"])
        del record["agentMade"]
        store.save(record)
        (own / "scratch").write_text("work\n")
        self.assertEqual(self.request("list", full=True)["result"][0]["agentWork"][0]["made"], False)
        self.assertIn("left work in its own worktree", self.request("retire", id=task["id"])["error"])
        (own / "scratch").unlink()
        reply = self.request("retire", id=task["id"])
        self.assertTrue(reply["ok"], reply)
        self.assertTrue(own.exists())
        self.assertEqual(reply["result"]["leftBehind"], ["worktree %s" % own.resolve(), "branch worktree-probe"])

    def test_a_task_from_before_it_was_noted_stays_so_as_its_agent_makes_another(self):
        # Or what it had noted would stop keeping the task from retiring.
        task = self.create()
        store = roost.Store(str(self.state))
        own = self.agent_worktree(task)
        record = store.read(task["id"])
        del record["agentMade"]
        store.save(record)
        (own / "scratch").write_text("work\n")
        self.agent_worktree(task, "later")
        self.assertNotIn("agentMade", store.read(task["id"]))
        self.assertIn("left work in its own worktree", self.request("retire", id=task["id"])["error"])

    def test_finishing_a_task_leaves_a_branch_its_agent_only_switched_to(self):
        self.git("branch", "release")
        task = self.create()
        own = self.agent_worktree(task)
        self.git("switch", "-q", "release", cwd=own)
        reply = self.request("retire", id=task["id"])
        self.assertTrue(reply["ok"], reply)
        self.assertFalse(own.exists())
        self.assertTrue(roost.ref_exists(self.repo, "release"))
        # Which it switched from may hold anything.
        self.assertEqual(reply["result"]["leftBehind"], ["branch worktree-probe"])

    def test_discarding_leaves_the_commits_of_a_branch_its_agent_only_switched_to(self):
        self.git("switch", "-q", "-c", "release")
        (self.repo / "yours").write_text("yours\n")
        self.git("add", ".")
        self.git("commit", "-qm", "On no other branch")
        yours = self.git("rev-parse", "HEAD")
        self.git("switch", "-q", "main")
        task = self.create()
        own = self.agent_worktree(task)
        self.git("switch", "-q", "release", cwd=own)
        told = self.request("discard", id=task["id"], dryRun=True)["result"]["discard"]
        self.assertEqual(told["commits"], 0)
        self.assertTrue(self.request("discard", id=task["id"], expect=told["commit"])["ok"])
        self.assertFalse(own.exists())
        self.assertEqual(self.git("rev-parse", "refs/heads/release"), yours)

    def test_finishing_a_task_leaves_a_worktree_its_agent_only_went_to(self):
        for action in ("merge", "discard"):
            with self.subTest(action=action):
                task = self.create()
                store = roost.Store(str(self.state))
                # Another Claude session's, with a file it hasn't committed.
                other = self.agent_worktree(task, "other-" + action, start="main", report=False)
                (other / "scratch").write_text("its own\n")
                roost.update_hook(store, task["id"], dict(hook_event_name="Stop", cwd=str(other / "src")),
                                  task["runId"])
                self.assertEqual(store.read(task["id"])["agentWorktrees"], [str(other.resolve())])
                self.assertFalse(self.request("list", full=True)["result"][0].get("agentWork"))
                told = self.request("discard", id=task["id"], dryRun=True)["result"]["discard"]
                self.assertEqual((told["agentWorktrees"], told["changes"]), (0, 0))
                reply = self.request(action, id=task["id"],
                                     **(dict(expect=told["commit"]) if action == "discard" else {}))
                self.assertTrue(reply["ok"], reply)
                self.assertEqual((other / "scratch").read_text(), "its own\n")
                self.assertTrue(roost.ref_exists(self.repo, "worktree-other-" + action))
                self.assertEqual(reply["result"]["leftBehind"],
                                 ["worktree %s" % other.resolve(), "branch worktree-other-" + action])

    def test_a_worktree_there_before_the_task_is_not_its_agents(self):
        own = self.repo / ".claude" / "worktrees" / "probe"
        self.git("worktree", "add", "-q", "-b", "worktree-probe", str(own))
        task = self.create()
        # Whatever a hook says.
        self.report_entered(task, own, dict(name="probe"))
        reply = self.request("retire", id=task["id"])
        self.assertTrue(reply["ok"], reply)
        self.assertTrue(own.exists())
        self.assertTrue(roost.ref_exists(self.repo, "worktree-probe"))

    def test_entering_a_worktree_that_was_there_is_not_making_it(self):
        for verb, arguments in (("Entered", lambda own: dict(path=str(own))), ("Resumed", lambda own: dict(name=own.name)),
                                ("Reused", lambda own: dict(name=own.name))):
            with self.subTest(verb=verb):
                task = self.create()
                # Another task's, as Claude goes back to a name in use.
                own = self.agent_worktree(task, "there-" + verb, report=False)
                self.report_entered(task, own, arguments(own), verb)
                self.assertTrue(self.request("retire", id=task["id"])["ok"])
                self.assertTrue(own.exists())

    def test_a_folder_that_is_no_worktree_says_nothing_of_the_primary_checkout(self):
        self.git("config", "core.excludesFile", str(self.root / "ignored"))
        (self.root / "ignored").write_text("/.claude/\n")
        for action in ("retire", "discard"):
            with self.subTest(action=action):
                task = self.create()
                # Git asked there answers for the primary checkout.
                folder = self.repo / ".claude" / "worktrees" / ("left-" + action)
                folder.mkdir(parents=True)
                (folder / "kept").write_text("what was there\n")
                self.report_entered(task, folder, dict(name=folder.name))
                self.assertFalse(self.request("list", full=True)["result"][0].get("agentWork"))
                told = self.request("discard", id=task["id"], dryRun=True)["result"]["discard"]
                self.assertEqual(told["agentWorktrees"], 0)
                reply = self.request(action, id=task["id"],
                                     **(dict(expect=told["commit"]) if action == "discard" else {}))
                self.assertTrue(reply["ok"], reply)
                self.assertTrue(roost.ref_exists(self.repo, "main"))
                self.assertEqual((folder / "kept").read_text(), "what was there\n")
                self.assertEqual(reply["result"]["leftBehind"], ["worktree %s" % folder.resolve()])

    @unittest.skipIf(os.geteuid() == 0, "root writes to any folder")
    def test_a_branch_stays_while_its_worktree_does(self):
        task = self.create()
        own = self.agent_worktree(task)
        folder = own / "pkg"
        folder.mkdir()
        (folder / "module").write_text("read-only, as a module cache's\n")
        folder.chmod(0o555)
        told = self.request("discard", id=task["id"], dryRun=True)["result"]["discard"]
        reply = self.request("discard", id=task["id"], expect=told["commit"])
        self.assertTrue(reply["ok"], reply)
        self.assertTrue(folder.exists())
        self.assertTrue(roost.ref_exists(self.repo, "worktree-probe"))
        self.assertEqual(reply["result"]["leftBehind"], ["worktree %s" % own.resolve(), "branch worktree-probe"])

    def test_renaming_a_task_names_its_window_and_keeps_its_branch(self):
        task = self.create(name="parser")
        store = roost.Store(str(self.state))
        seen = self.request("seen", id=task["id"], updatedAt=store.read(task["id"])["updatedAt"])["result"]
        window = lambda: roost.tmux(self.socket, "display-message", "-p", "-t", task["windowId"],
                                    "#{window_name}").stdout.strip()
        reply = self.request("rename", id=task["id"], name="  fix #12 in the parser ")
        self.assertTrue(reply["ok"], reply)
        renamed = reply["result"]
        self.assertTrue(renamed["live"])
        self.assertEqual(renamed["name"], "fix #12 in the parser")
        self.assertTrue(renamed["renamedAt"])
        # Started without a prompt, it is described by its name.
        self.assertEqual(renamed["task"], "fix #12 in the parser")
        self.assertEqual((renamed["branch"], renamed["worktree"]), (task["branch"], task["worktree"]))
        self.assertEqual(window(), "fix #12 in the parser")
        self.assertTrue(self.request("rename", id=task["id"], name="-v for the parser")["ok"])
        self.assertEqual(window(), "-v for the parser")
        self.assertTrue(self.request("rename", id=task["id"], name="fix #12 in the parser")["ok"])
        listed = self.request("list")["result"][0]
        self.assertEqual(listed["name"], "fix #12 in the parser")
        # Not an event: you have still seen it.
        self.assertEqual((listed["seen"], listed["updatedAt"]), (seen["seen"], seen["updatedAt"]))
        for name in ("", " ", "!!!", "tab\there", None):
            with self.subTest(name=name):
                self.assertFalse(self.request("rename", id=task["id"], name=name)["ok"])
        # tmux not answering is no reason to think the window gone: try again.
        with patch.object(roost, "pane_inventory", return_value=None):
            self.assertIn("tmux did not answer", self.request("rename", id=task["id"], name="parser")["error"])
        self.assertEqual(store.read(task["id"])["name"], "fix #12 in the parser")
        # A stopped task has no window to name; the one it resumes in has its name.
        self.assertTrue(self.request("stop", id=task["id"])["ok"])
        self.assertIs(self.request("rename", id=task["id"], name="parser fix")["result"]["live"], False)
        self.request("resume", id=task["id"])
        task = self.wait(task, "ready")
        self.assertEqual(window(), "parser fix")
        # A prompt stays the prompt, though the task was named after it.
        for prompt in ("Write the docs", "docs"):
            with self.subTest(prompt=prompt):
                prompted = self.create(name="docs", prompt=prompt)
                self.assertEqual(self.request("rename", id=prompted["id"], name="manual")["result"]["task"],
                                 prompt)

    def base_fields(self, task):
        """What TASK's record says it starts from and merges into."""
        record = roost.Store(str(self.state)).read(task["id"])
        return tuple(record[field] for field in ("baseRef", "baseCommit", "integrationBranch", "integrationRef"))

    def test_retargeting_a_task_merges_it_into_the_branch_it_was_rebased_onto(self):
        self.git("switch", "-q", "-c", "feature-b")
        (self.repo / "feature").write_text("feature\n")
        self.git("add", ".")
        self.git("commit", "-qm", "feature")
        self.git("switch", "-q", "main")
        main, feature = self.git("rev-parse", "main"), self.git("rev-parse", "feature-b")
        # Started from main, where it should have started from feature-b.
        task = self.create(name="fix parser")
        self.assertEqual(self.base_fields(task), ("main", main, "main", "refs/heads/main"))
        self.commit_in(task)
        wt = Path(task["worktree"])
        self.git("rebase", "-q", "feature-b", cwd=wt)
        # Against main, feature-b's commit counts as the task's, and its file as changed.
        listed = self.request("list", full=True)["result"][0]
        self.assertEqual((listed["ahead"], listed["behind"]), (2, 0))
        self.assertEqual(sorted(file["path"] for file in listed["files"]), ["feature", "work"])
        reply = self.request("retarget", id=task["id"], base="feature-b")
        self.assertTrue(reply["ok"], reply)
        self.assertEqual(self.base_fields(task), ("feature-b", feature, "feature-b", "refs/heads/feature-b"))
        self.assertEqual(reply["result"]["integrationBranch"], "feature-b")
        self.assertNotIn("note", reply["result"])
        # Only its own commit and file now.
        listed = self.request("list", full=True)["result"][0]
        self.assertEqual((listed["ahead"], listed["behind"], listed["conflicts"]), (1, 0, []))
        self.assertEqual([file["path"] for file in listed["files"]], ["work"])
        # Brought up to date from feature-b, which has nothing new, not from main, which has.
        self.git("commit", "--allow-empty", "-qm", "main moved")
        self.assertIs(self.request("update", id=task["id"])["result"]["update"]["changed"], False)
        # And merged into it, leaving main alone.
        main = self.git("rev-parse", "main")
        merged = self.request("merge", id=task["id"])
        self.assertTrue(merged["ok"], merged)
        self.assertEqual(self.git("rev-parse", "main"), main)
        self.assertEqual(self.git("show", "feature-b:work"), "work")
        self.assertEqual(self.git("ls-tree", "--name-only", "main"), "hello")
        self.assertFalse(wt.exists())

    def test_retargeting_onto_a_remote_branch_merges_into_its_local_one_and_says_what_differs(self):
        remote = self.root / "remote.git"
        roost.git(self.root, "clone", "-q", "--bare", str(self.repo), str(remote))
        self.git("remote", "add", "origin", str(remote))
        self.git("push", "-q", "origin", "main:release")
        self.git("fetch", "-q", "origin")
        task = self.create(name="fix parser")
        tip = self.commit_in(task)
        start = self.git("rev-parse", "main")
        retarget = lambda base: self.request("retarget", id=task["id"], base=base)
        # With no local release, Roost makes one that tracks origin's, as for a new task.
        reply = retarget("origin/release")
        self.assertTrue(reply["ok"], reply)
        self.assertEqual(self.base_fields(task), ("origin/release", start, "release", "refs/heads/release"))
        self.assertEqual(self.git("rev-parse", "--abbrev-ref", "release@{upstream}"), "origin/release")
        self.assertNotIn("note", reply["result"])
        # A branch asked for in full is recorded by its short name.
        self.assertTrue(retarget("refs/heads/main")["ok"])
        self.assertEqual(self.base_fields(task), ("main", start, "main", "refs/heads/main"))
        # Another task's branch gives the branch that task merges into, from where the two part.
        other = self.create(name="other", base="release")
        self.commit_in(other, "other")
        self.assertTrue(retarget(other["branch"])["ok"])
        self.assertEqual(self.base_fields(task), (other["branch"], start, "release", "refs/heads/release"))
        # The local branch is where origin's was, and origin's has moved on.
        self.git("commit", "--allow-empty", "-qm", "pushed")
        self.git("push", "-q", "origin", "main:release")
        self.git("fetch", "-q", "origin")
        reply = retarget("origin/release")
        self.assertEqual(reply["result"]["note"], "release here and origin/release are at different commits, "
                         "and it merges into release as it is here")
        self.assertEqual(self.base_fields(task), ("origin/release", start, "release", "refs/heads/release"))
        # A pull request open against the old branch keeps its base, on GitHub or GitLab.
        store = roost.Store(str(self.state))
        for pr, said in ((dict(number=12, url="u", state="OPEN", base="release"),
                          "its pull request still targets release, which gh pr edit 12 --base main changes"),
                         # One just opened has only its number.
                         (dict(number=12, url="u"),
                          "its pull request still targets release, which gh pr edit 12 --base main changes"),
                         (dict(number=12, url="u", state="OPEN", base="release", forge="gitlab"),
                          "its pull request still targets release, which glab mr update 12 --target-branch main "
                          "changes"),
                         # Changed there already, or no longer open.
                         (dict(number=12, url="u", state="OPEN", base="main"), None),
                         (dict(number=12, url="u", state="MERGED", base="release"), None)):
            with self.subTest(pr=pr):
                self.assertTrue(retarget("release")["ok"])
                record = store.read(task["id"])
                record["pr"] = pr
                store.save(record)
                reply = retarget("main")
                self.assertEqual(reply["result"].get("note"), said)
                # Said once: the record keeps none.
                self.assertNotIn("note", store.read(task["id"]))
        self.assertEqual(self.git("rev-parse", task["branch"]), tip)

    def test_retargeting_onto_a_branch_that_has_the_tasks_commits_leaves_them_merged(self):
        # Merged by hand into release, where it belonged, a task still said
        # it merged into main. Told so, it read as one that never committed.
        self.git("branch", "release")
        merge = lambda task: (self.git("switch", "-q", "release"),
                              self.git("merge", "-q", "--no-ff", "--no-edit", task["branch"]),
                              self.git("switch", "-q", "main"))
        listed = lambda task: next(t for t in self.request("list", full=True)["result"] if t["id"] == task["id"])
        retarget = lambda task: self.request("retarget", id=task["id"], base="release")
        task = self.create(name="fix parser")
        start = self.base_fields(task)[1]
        self.commit_in(task)
        merge(task)
        self.assertIs(listed(task)["landed"], False)
        self.assertTrue(retarget(task)["ok"])
        # Its commits are all in release, and count from where they did.
        self.assertEqual([listed(task)[field] for field in ("landed", "ahead", "files")], [True, 0, []])
        self.assertEqual(self.base_fields(task), ("release", start, "release", "refs/heads/release"))
        # So does a task whose pull request merged, named the branch that has the merge.
        other = self.create(name="other")
        head = self.commit_in(other, "other")
        store = roost.Store(str(self.state))
        record = store.read(other["id"])
        record["pr"] = dict(number=7, url="u", state="MERGED", head=head, mergedHead=head, base="release")
        store.save(record)
        merge(other)
        self.assertIs(listed(other)["landed"], True)
        self.assertTrue(retarget(other)["ok"])
        self.assertIs(listed(other)["landed"], True)
        # A task with no commit of its own still has none to merge.
        idle = self.create(name="idle")
        self.assertTrue(retarget(idle)["ok"])
        self.assertIs(listed(idle)["landed"], False)
        # Nor does a tag at a task's commits make them none of its own: it
        # merges into main, which lacks them, and x retires nothing unmerged.
        unmerged = self.create(name="unmerged")
        self.commit_in(unmerged, "more")
        self.git("tag", "kept", unmerged["branch"])
        self.assertTrue(self.request("retarget", id=unmerged["id"], base="kept")["ok"])
        self.assertEqual([listed(unmerged)[field] for field in ("landed", "ahead")], [False, 1])
        self.assertIn("unmerged commits", self.request("retire", id=unmerged["id"])["error"])
        # And x retires what is merged.
        self.assertTrue(self.request("retire", id=task["id"])["ok"])
        self.assertEqual(self.git("show", "release:work"), "work")

    def test_a_task_reset_to_a_commit_of_its_own_after_retargeting_still_has_unmerged_commits(self):
        # B named a tag at the task's first commit, so its commits counted
        # from there. Reset to it, the task read as one that never
        # committed, and x retired it, that commit merged nowhere.
        task = self.create(name="fix parser")
        first = self.commit_in(task, "one")
        self.git("tag", "kept", first)
        self.commit_in(task, "two")
        self.assertTrue(self.request("retarget", id=task["id"], base="kept")["ok"])
        self.assertEqual(self.base_fields(task), ("kept", first, "main", "refs/heads/main"))
        self.git("reset", "-q", "--hard", first, cwd=Path(task["worktree"]))
        listed = self.listed(full=True)
        self.assertEqual((listed["landed"], listed["ahead"]), (False, 1))
        self.assertIn("unmerged commits", self.request("retire", id=task["id"]).get("error", ""))
        self.assertEqual(self.git("rev-parse", task["branch"]), first)
        self.assertFalse(roost.is_ancestor(str(self.repo), first, "refs/heads/main"))

    def test_a_task_reset_to_a_merged_commit_of_its_own_after_retargeting_reads_as_merged(self):
        # Its first commit merged by hand, and another made since, B named
        # the branch that has the first. Reset to that, all of its work is
        # merged, and it read as a task that never committed.
        task = self.create(name="fix parser")
        first = self.commit_in(task, "one")
        self.git("merge", "-q", "--no-ff", "--no-edit", task["branch"])
        self.commit_in(task, "two")
        self.assertTrue(self.request("retarget", id=task["id"], base="main")["ok"])
        self.assertEqual(self.base_fields(task), ("main", first, "main", "refs/heads/main"))
        self.assertIs(self.listed(full=True)["landed"], False)
        self.git("reset", "-q", "--hard", first, cwd=Path(task["worktree"]))
        listed = self.listed(full=True)
        self.assertEqual((listed["landed"], listed["ahead"]), (True, 0))
        # And x retires it, its commit in main.
        self.assertTrue(self.request("retire", id=task["id"])["ok"])
        self.assertEqual(self.git("show", "main:one"), "one")

    def test_a_task_reset_to_where_it_started_after_retargeting_reads_as_never_committed(self):
        # B named a tag at the task's first commit. Reset to where its
        # branch was made, before that, it has no commit of its own, and it
        # read as merged: its tip is in main, and is not where B counts from.
        task = self.create(name="fix parser")
        start = self.base_fields(task)[1]
        first = self.commit_in(task, "one")
        self.git("tag", "kept", first)
        self.commit_in(task, "two")
        self.assertTrue(self.request("retarget", id=task["id"], base="kept")["ok"])
        self.git("reset", "-q", "--hard", start, cwd=Path(task["worktree"]))
        listed = self.listed(full=True)
        self.assertEqual((listed["landed"], listed["ahead"]), (False, 0))
        # Nothing of its own is left to lose: x retires it, as it would one never retargeted.
        self.assertTrue(self.request("retire", id=task["id"])["ok"])

    def test_a_task_that_never_committed_stays_one_wherever_retargeting_counts_its_commits_from(self):
        store = roost.Store(str(self.state))
        listed = lambda task: next(t for t in self.request("list", full=True)["result"] if t["id"] == task["id"])
        # A branch main has moved on from.
        self.git("branch", "old")
        self.git("commit", "--allow-empty", "-qm", "main moved")
        old, main = self.git("rev-parse", "old"), self.git("rev-parse", "main")
        idle = self.create(name="idle")
        self.assertEqual([store.read(idle["id"])[field] for field in ("baseCommit", "startCommit")], [main, main])
        self.assertTrue(self.request("retarget", id=idle["id"], base="old")["ok"])
        # Its commits count from where it and old part. Its branch was made where it was.
        self.assertEqual([store.read(idle["id"])[field] for field in ("baseCommit", "startCommit")], [old, main])
        self.assertIs(listed(idle)["landed"], False)
        # main has where it started, so x loses nothing, though old lacks it.
        self.assertTrue(self.request("retire", id=idle["id"])["ok"])
        # A reset in a task never retargeted reads as it did: to a commit
        # of its own, merged nowhere, and to where it started.
        task = self.create(name="fix parser")
        first = self.commit_in(task, "one")
        self.commit_in(task, "two")
        wt = Path(task["worktree"])
        self.git("reset", "-q", "--hard", first, cwd=wt)
        self.assertEqual([listed(task)[field] for field in ("landed", "ahead")], [False, 1])
        self.assertIn("unmerged commits", self.request("retire", id=task["id"])["error"])
        self.git("reset", "-q", "--hard", main, cwd=wt)
        self.assertEqual([listed(task)[field] for field in ("landed", "ahead")], [False, 0])
        # An older helper's record says only where its commits count from,
        # which was where its branch was made: nothing moved it then.
        record = store.read(task["id"])
        del record["startCommit"]
        store.save(record)
        self.assertEqual(roost.started_at(store.read(task["id"])), main)
        self.assertIs(listed(task)["landed"], False)
        self.assertTrue(self.request("retire", id=task["id"])["ok"])
        # What is there is text, as where its commits count from is.
        self.assertFalse(roost.listable(dict(record, startCommit=5)))
        self.assertTrue(roost.listable(record))

    def test_retargeting_a_task_from_an_older_helper_keeps_where_its_branch_was_made(self):
        # Its record says only where its commits count from. B moves that,
        # and with nothing else to go by, a reset there read as no commits.
        store = roost.Store(str(self.state))
        task = self.create(name="fix parser")
        record = store.read(task["id"])
        start = record.pop("startCommit")
        store.save(record)
        self.assertNotIn("startCommit", store.read(task["id"]))
        first = self.commit_in(task, "one")
        self.git("tag", "kept", first)
        self.commit_in(task, "two")
        retarget = lambda base: self.request("retarget", id=task["id"], base=base)["ok"]
        self.assertTrue(retarget("kept"))
        self.git("reset", "-q", "--hard", first, cwd=Path(task["worktree"]))
        self.assertIn("unmerged commits", self.request("retire", id=task["id"]).get("error", ""))
        self.assertEqual([store.read(task["id"])[field] for field in ("baseCommit", "startCommit")], [first, start])
        # And it stays, whatever is named next.
        self.assertTrue(retarget("main"))
        self.assertEqual([store.read(task["id"])[field] for field in ("baseCommit", "startCommit")], [start, start])

    def test_retargeting_is_refused_with_no_branch_to_merge_into(self):
        task = self.create(name="fix parser")
        self.commit_in(task)
        before, refs = self.base_fields(task), self.git("for-each-ref")
        refused = lambda base: self.request("retarget", id=task["id"], base=base).get("error", "")
        for base in ("nowhere", "origin/nowhere", "-main", "--all", " "):
            with self.subTest(base=base):
                self.assertEqual(refused(base), "No branch, tag or commit named %r to merge into" % base)
        for base in ("", None, 3):
            with self.subTest(base=base):
                self.assertEqual(refused(base), "Name the branch the task should merge into")
        for base in (task["branch"], "refs/heads/" + task["branch"]):
            with self.subTest(base=base):
                self.assertIn("is the task's own branch", refused(base))
        self.assertEqual(self.git("for-each-ref"), refs)
        # A branch with no commit in common.
        orphan = self.git("commit-tree", "-m", "unrelated", self.git("rev-parse", "HEAD^{tree}"))
        self.git("branch", "unrelated", orphan)
        self.assertIn("have no commit in common", refused("unrelated"))
        # Its branch gone, as after you deleted it.
        with patch.object(roost, "branch_tip", return_value=None):
            self.assertIn("no longer exists", refused("main"))
        # A tag is no branch: it gives the primary checkout's, which is on none.
        self.git("tag", "v1")
        self.git("checkout", "-q", "--detach")
        self.assertIn("v1 names no branch to merge into", refused("v1"))
        self.git("checkout", "-q", "main")
        # Refused, the task merges where it did.
        self.assertEqual(self.base_fields(task), before)
        # On a branch again, the tag gives that.
        self.assertTrue(self.request("retarget", id=task["id"], base="v1")["ok"])
        self.assertEqual(self.base_fields(task), ("v1", before[1], "main", "refs/heads/main"))
        # Its own branch as its remote has it.
        remote = self.root / "remote.git"
        roost.git(self.root, "clone", "-q", "--bare", str(self.repo), str(remote))
        self.git("remote", "add", "origin", str(remote))
        self.git("push", "-q", "origin", task["branch"])
        self.assertIn("is the task's own branch", refused("origin/" + task["branch"]))
        # A conversation is in no project.
        conversation = self.create(name="Conversation 09:15", directory="/nowhere", conversation=True)
        self.assertIn("is a conversation", self.request("retarget", id=conversation["id"], base="main")["error"])

    def test_retargeting_is_no_event_of_the_agents_and_says_when_it_was(self):
        # A reply read before it can reach Emacs after its own, with the
        # same updatedAt: Emacs tells the two apart by retargetedAt.
        self.git("branch", "release")
        task = self.create(name="fix parser")
        self.commit_in(task)
        store = roost.Store(str(self.state))
        record = self.wait(task, "ready")
        self.assertNotIn("retargetedAt", record)
        seen = self.request("seen", id=task["id"], updatedAt=record["updatedAt"])["result"]
        before = self.request("inspect", id=task["id"])["result"]
        reply = self.request("retarget", id=task["id"], base="release")
        self.assertTrue(reply["ok"], reply)
        first = reply["result"]["retargetedAt"]
        self.assertGreater(first, record["updatedAt"])
        self.assertEqual(store.read(task["id"])["retargetedAt"], first)
        # Not an event: you have still seen it, and the reply read before
        # has the same updatedAt, and no stamp.
        listed = self.request("list")["result"][0]
        self.assertEqual((listed["seen"], listed["updatedAt"]), (seen["seen"], seen["updatedAt"]))
        self.assertEqual((before["updatedAt"], before.get("retargetedAt")), (listed["updatedAt"], None))
        self.assertEqual(listed["retargetedAt"], first)
        # Each change is later than the last, the same branch again too.
        second = self.request("retarget", id=task["id"], base="release")["result"]["retargetedAt"]
        self.assertGreater(second, first)
        # One refused leaves it.
        self.assertFalse(self.request("retarget", id=task["id"], base="nowhere")["ok"])
        self.assertEqual(store.read(task["id"])["retargetedAt"], second)

    def test_seen_is_recorded_for_every_emacs_until_the_next_event(self):
        task = self.create()
        record = self.wait(task, "ready")
        reply = self.request("seen", id=task["id"], updatedAt=record["updatedAt"])
        self.assertTrue(reply["ok"], reply)
        listed = self.request("list")["result"][0]
        self.assertEqual(listed["seen"], record["updatedAt"])
        self.assertEqual(listed["updatedAt"], record["updatedAt"])
        # Not an event of the agent's: nothing else changes.
        self.assertEqual(listed["status"], "ready")

    def since_looked(self, task):
        return self.request("list", full=[task["id"]])["result"][0]["sinceLooked"]

    def test_a_look_keeps_uncommitted_work_without_staging_it_or_adding_refs(self):
        task = self.create()
        wt = Path(task["worktree"])
        self.commit_in(task, "done")
        (wt / "hello").write_text("edited\n")
        (wt / "new file").write_text("new\n")
        (wt / "staged").write_text("staged\n")
        self.git("add", "staged", cwd=wt)
        index = Path(self.git("rev-parse", "--path-format=absolute", "--git-path", "index", cwd=wt))
        # Git runs this on writing any index, the copy a look stages in too.
        hook = Path(self.git("rev-parse", "--path-format=absolute", "--git-path", "hooks", cwd=wt)) / "post-index-change"
        hook.parent.mkdir(exist_ok=True)
        hook.write_text("#!/bin/sh\ntouch %s\n" % shlex.quote(str(self.root / "hook ran")))
        hook.chmod(0o755)
        before = (index.read_bytes(), self.git("for-each-ref"), self.git("status", "--porcelain", cwd=wt),
                  self.git("stash", "list"))
        (self.root / "hook ran").unlink(missing_ok=True)
        self.assertIsNone(self.since_looked(task), "never looked")
        reply = self.request("look", id=task["id"])
        self.assertTrue(reply["ok"], reply)
        self.assertEqual(self.since_looked(task)["count"], 0)
        self.assertFalse((self.root / "hook ran").exists(), "your hooks run for your own Git commands only")
        hook.unlink()
        looked = reply["result"]["looked"]
        self.assertEqual(reply["result"]["sinceLooked"]["count"], 0)
        self.assertEqual(looked["head"], self.git("rev-parse", "HEAD", cwd=wt))
        # A commit of everything there, which nothing points at.
        self.assertEqual(self.git("show", looked["commit"] + ":new file", cwd=wt), "new")
        self.assertEqual(self.git("show", looked["commit"] + ":hello", cwd=wt), "edited")
        self.assertEqual(self.git("rev-parse", looked["commit"] + "^", cwd=wt), looked["head"])
        self.assertEqual(before, (index.read_bytes(), self.git("for-each-ref"),
                                  self.git("status", "--porcelain", cwd=wt), self.git("stash", "list")))
        self.assertEqual(self.since_looked(task)["count"], 0)
        self.assertEqual(self.since_looked(task)["at"], looked["at"])
        # Committing what you saw, then amending its message, changes nothing you saw.
        self.git("add", "-A", cwd=wt)
        self.git("commit", "-qm", "all", cwd=wt)
        self.git("commit", "-q", "--amend", "-m", "all of it", cwd=wt)
        self.assertEqual(self.since_looked(task)["count"], 0)
        (wt / "new file").write_text("new\nmore\n")
        (wt / "another").write_text("another\n")
        self.assertEqual(self.since_looked(task), dict(count=2, added=2, deleted=0, at=looked["at"]))
        # Committed or not, it changed since.
        self.git("add", "-A", cwd=wt)
        self.git("commit", "-q", "--amend", "--no-edit", cwd=wt)
        self.assertEqual(self.since_looked(task)["count"], 2)
        self.git("rm", "-q", "staged", cwd=wt)
        self.assertEqual(self.since_looked(task)["count"], 3, "removed since, staged or not")
        self.git("commit", "-qm", "Remove staged", cwd=wt)
        again = self.request("look", id=task["id"])["result"]["looked"]
        self.assertEqual(again["commit"], again["head"], "nothing uncommitted: HEAD is where it stands")
        since = again["since"]
        self.assertEqual((since["start"], since["at"], since["count"]), (looked["commit"], looked["at"], 3))
        self.assertEqual(sorted(file["path"] for file in since["files"]), ["another", "new file", "staged"])
        self.assertEqual(self.since_looked(task)["count"], 0)
        # Looking again at what you saw last keeps what changed before it.
        self.assertEqual(self.request("look", id=task["id"])["result"]["looked"]["since"], since)

    def test_a_look_of_tracked_files_only_waits_for_no_new_file(self):
        # As D asks, whose diff leaves out files Git doesn't track: the
        # host looks for them itself, however many files changed, rather
        # than Emacs trusting a capped and possibly old list of them.
        task = self.create()
        wt = Path(task["worktree"])
        for n in range(51):
            (wt / ("tracked-%02d" % n)).write_text("one\n")
        self.git("add", ".", cwd=wt)
        self.git("commit", "-qm", "files", cwd=wt)
        for n in range(51):
            (wt / ("tracked-%02d" % n)).write_text("two\n")
        (wt / "new file").write_text("new\n")
        reply = self.request("look", id=task["id"], tracked=True)
        self.assertTrue(reply["ok"], reply)
        self.assertIsNone(reply["result"].get("looked"))
        self.assertIsNone(self.since_looked(task), "a look left the new file out")
        (wt / "new file").unlink()
        reply = self.request("look", id=task["id"], tracked=True)
        self.assertTrue(reply["ok"], reply)
        self.assertTrue(reply["result"]["looked"])
        self.assertEqual(self.since_looked(task)["count"], 0)
        # A file its agent makes once the look has scanned for them is in
        # neither the look nor what decided it: it changed since.
        scan = roost.untracked_files

        def then_a_new_file(worktree):
            found = scan(worktree)
            (wt / "late file").write_text("late\n")
            return found
        with patch.object(roost, "untracked_files", then_a_new_file):
            reply = self.request("look", id=task["id"], tracked=True)
        self.assertTrue(reply["ok"], reply)
        self.assertTrue(reply["result"]["looked"])
        self.assertEqual(self.since_looked(task)["count"], 1)

    def test_since_you_looked_leaves_out_what_an_update_brought_in(self):
        task = self.create()
        wt = Path(task["worktree"])
        self.commit_in(task, "mine")
        self.assertTrue(self.request("look", id=task["id"])["ok"])
        (self.repo / "theirs").write_text("main moved\n")
        (self.repo / "hello").write_text("main changed it\n")
        self.git("add", ".")
        self.git("commit", "-qm", "main moved")
        self.assertTrue(self.request("update", id=task["id"])["result"]["update"]["changed"])
        self.assertEqual(self.since_looked(task)["count"], 0, "main's changes are not the task's")
        (wt / "mine").write_text("mine, changed\n")
        self.assertEqual(self.since_looked(task)["count"], 1)
        looked = self.request("look", id=task["id"])["result"]["looked"]
        self.assertEqual([file["path"] for file in looked["since"]["files"]], ["mine"])
        # Magit's diff of them leaves out what main changed too.
        self.assertEqual(looked["since"]["paths"], ["mine"])
        self.assertEqual(looked["since"]["end"], looked["commit"])
        # Once more from main alone: what changed before keeps both its ends.
        self.git("commit", "-qam", "Mine, changed", cwd=wt)
        (self.repo / "more").write_text("main again\n")
        self.git("add", ".")
        self.git("commit", "-qm", "main again")
        self.assertTrue(self.request("update", id=task["id"])["result"]["update"]["changed"])
        again = self.request("look", id=task["id"])["result"]["looked"]
        self.assertEqual(again["since"], looked["since"])
        self.assertNotEqual(again["commit"], looked["since"]["end"])

    @unittest.skipIf(os.geteuid() == 0, "root writes to any folder")
    def test_a_look_git_cannot_keep_leaves_the_look_before(self):
        task = self.create()
        wt = Path(task["worktree"])
        before = self.request("look", id=task["id"])["result"]["looked"]
        (wt / "hello").write_text("edited\n")
        objects = Path(self.git("rev-parse", "--path-format=absolute", "--git-common-dir", cwd=wt)) / "objects"
        folders = [objects] + [path for path in objects.rglob("*") if path.is_dir()]
        for folder in folders:
            folder.chmod(0o555)
        try:
            reply = self.request("look", id=task["id"])
        finally:
            for folder in folders:
                folder.chmod(0o755)
        self.assertFalse(reply["ok"], reply)
        self.assertEqual(roost.Store(str(self.state)).read(task["id"])["looked"], before)
        self.assertEqual(self.since_looked(task)["count"], 1)

    def test_notes_that_fail_to_go_record_no_look(self):
        task = self.create()
        (Path(task["worktree"]) / "hello").write_text("edited\n")
        self.request("stop", id=task["id"])
        reply = self.request("send", id=task["id"], text="Note", look=True)
        self.assertFalse(reply["ok"], reply)
        self.assertNotIn("looked", roost.Store(str(self.state)).read(task["id"]))

    def test_what_git_cannot_stage_since_a_look_is_unknown_not_unchanged(self):
        task = self.create()
        self.request("look", id=task["id"])
        (Path(task["worktree"]) / "new").write_text("new\n")
        real = roost.execute

        def execute(argv, **kw):
            if "--intent-to-add" not in argv:
                return real(argv, **kw)
            # As Git fails when it can't write its empty file.
            failed = real(["sh", "-c", "echo 'error: insufficient permission' >&2; exit 128"], check=False)
            if kw.get("check", True):
                raise roost.RoostError(failed.stderr.strip())
            return failed

        with patch.object(roost, "execute", execute):
            listed = self.request("list", full=[task["id"]])
        self.assertTrue(listed["ok"], listed)
        self.assertIsNone(listed["result"][0]["sinceLooked"])
        # Nor does a temporary folder with no room fail the listing.
        with patch.object(roost.tempfile, "mkdtemp", side_effect=OSError(28, "No space left on device")):
            listed = self.request("list", full=[task["id"]])
        self.assertTrue(listed["ok"], listed)
        self.assertIsNone(listed["result"][0]["sinceLooked"])
        self.assertEqual(self.since_looked(task)["count"], 1)

    def test_a_look_counts_a_submodules_commit_not_what_is_uncommitted_in_it(self):
        task = self.create()
        wt = Path(task["worktree"])
        library = self.root / "library"
        library.mkdir()
        self.git("init", "-q", "-b", "main", cwd=library)
        (library / "lib").write_text("lib\n")
        self.git("add", ".", cwd=library)
        self.git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "lib", cwd=library)
        self.git("-c", "protocol.file.allow=always", "submodule", "add", "-q", str(library), "lib", cwd=wt)
        self.git("commit", "-qm", "Add lib", cwd=wt)
        (wt / "lib" / "lib").write_text("edited inside\n")
        self.assertTrue(self.request("look", id=task["id"])["ok"])
        self.assertEqual(self.since_looked(task)["count"], 0)
        # A new commit there is a change, as the task's own commit of it would be.
        self.git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qam", "more", cwd=wt / "lib")
        self.assertEqual(self.since_looked(task)["count"], 1)
        # Its worktree can't go with a submodule checked out.
        shutil.rmtree(wt / "lib")
        self.git("rm", "-q", "--cached", "lib", cwd=wt)

    def test_a_look_git_cannot_compare_leaves_the_look_before(self):
        task = self.create()
        self.request("look", id=task["id"])
        self.commit_in(task, "more")
        before = roost.Store(str(self.state)).read(task["id"])["looked"]
        with patch.object(roost, "changed_between", lambda *args, **kw: None):
            reply = self.request("look", id=task["id"])
        self.assertIn("could not compare", reply["error"])
        self.assertEqual(roost.Store(str(self.state)).read(task["id"])["looked"], before)

    def test_a_look_recorded_meanwhile_is_not_overwritten(self):
        task = self.create()
        store = roost.Store(str(self.state))
        real, meanwhile = roost.snapshot, []

        def snapshot(worktree, **args):
            if not meanwhile:
                # Another Emacs looks while this look is under way.
                meanwhile.append(None)
                meanwhile[0] = roost.look(store, task["id"])["looked"]
            return real(worktree, **args)

        with patch.object(roost, "snapshot", snapshot):
            reply = self.request("look", id=task["id"])
        self.assertTrue(reply["ok"], reply)
        self.assertEqual(store.read(task["id"])["looked"], meanwhile[0])
        self.assertEqual(reply["result"]["looked"], meanwhile[0])
        # What changed since that look is for the next measurement to say.
        self.assertNotIn("sinceLooked", reply["result"])

    def test_what_changed_before_goes_once_git_has_pruned_where_from(self):
        task = self.create()
        wt = Path(task["worktree"])
        self.request("look", id=task["id"])
        self.commit_in(task, "more")
        since = self.request("look", id=task["id"])["result"]["looked"]["since"]
        self.assertEqual(self.request("look", id=task["id"])["result"]["looked"]["since"], since)
        store = roost.Store(str(self.state))
        record = store.read(task["id"])
        store.save(dict(record, looked=dict(record["looked"], since=dict(since, start="0" * 40))))
        self.assertNotIn("since", self.request("look", id=task["id"])["result"]["looked"])

    def test_notes_sent_record_a_look_before_the_agent_has_them(self):
        task = self.create()
        (Path(task["worktree"]) / "hello").write_text("edited\n")
        reply = self.request("send", id=task["id"], text="permission", look=True)
        self.assertTrue(reply["ok"], reply)
        self.assertEqual(reply["result"]["sinceLooked"]["count"], 0)
        record = self.wait(task, "permission")
        self.assertEqual(self.git("show", record["looked"]["commit"] + ":hello", cwd=task["worktree"]), "edited")
        self.assertNotIn("sinceLooked", record, "measured, not recorded")
        self.assertEqual(reply["result"]["looked"], record["looked"])
        # Without notes, a prompt is no look.
        again = self.request("send", id=task["id"], text="interrupt", force=True)
        self.assertNotIn("sinceLooked", again["result"])
        self.assertEqual(roost.Store(str(self.state)).read(task["id"])["looked"], record["looked"])

    def test_a_look_leaves_out_large_untracked_files_and_outlives_its_commit(self):
        task = self.create()
        wt = Path(task["worktree"])
        (wt / "data").write_bytes(b"x" * (roost.LOOK_FILE_LIMIT + 1))
        (wt / "small").write_text("small\n")
        looked = self.request("look", id=task["id"])["result"]["looked"]
        self.assertEqual(roost.git(wt, "cat-file", "-e", looked["commit"] + ":small", check=False).returncode, 0)
        self.assertNotEqual(roost.git(wt, "cat-file", "-e", looked["commit"] + ":data", check=False).returncode, 0)
        (wt / "data").write_bytes(b"y" * (roost.LOOK_FILE_LIMIT + 1))
        self.assertEqual(self.since_looked(task)["count"], 0)
        # Kept once, then grown past the limit, it is still there, not gone.
        (wt / "small").write_bytes(b"z" * (roost.LOOK_FILE_LIMIT + 1))
        self.assertEqual(self.since_looked(task)["count"], 0)
        (wt / "other").write_text("other\n")
        since = self.request("look", id=task["id"])["result"]["looked"]["since"]
        self.assertEqual((since["count"], since["paths"]), (1, ["other"]))
        (wt / "other").unlink()
        (wt / "small").write_text("small\n")
        looked = self.request("look", id=task["id"])["result"]["looked"]
        # Once Git has pruned the commit a look made, HEAD as it was then stands in.
        store = roost.Store(str(self.state))
        store.save(dict(store.read(task["id"]), looked=dict(looked, commit="0" * 40)))
        self.assertEqual(self.since_looked(task)["count"], 1, "small was not committed")
        store.save(dict(store.read(task["id"]), looked=dict(looked, commit="0" * 40, head="1" * 40)))
        self.assertIsNone(self.since_looked(task))

    def test_history_notes_each_change_of_status_seen_and_turn(self):
        started = time.time()
        task = self.create()
        # At its prompt since it started, it counts as seen; after a turn, not.
        self.assertTrue(self.request("send", id=task["id"], text="hello")["ok"])
        record = self.wait(task, "ready", "Stop")
        self.assertTrue(self.request("seen", id=task["id"], updatedAt=record["updatedAt"])["ok"])
        for value in ("to merge", "to merge", None):
            reply = self.request("turn", id=task["id"], turn=value)
            self.assertTrue(reply["ok"], reply)
        # Not an event of the agent's.
        self.assertEqual(reply["result"]["updatedAt"], record["updatedAt"])
        self.assertIn("Unknown turn", self.request("turn", id=task["id"], turn="later")["error"])
        self.request("stop", id=task["id"])
        self.assertTrue(self.request("retire", id=task["id"])["ok"])
        reply = self.request("history", since=started)
        self.assertTrue(reply["ok"], reply)
        changes = [change for change in reply["result"]["changes"] if change["id"] == task["id"]]
        self.assertEqual([(change["status"], change.get("seen"), change.get("turn")) for change in changes],
                         [("starting", False, None), ("ready", True, None), ("running", False, None),
                          ("ready", False, None), ("ready", True, None),
                          ("ready", True, "to merge"), ("ready", True, None), ("stopped", True, None),
                          (None, None, None)])
        # Each says what it was, so a day's first change tells how the day began.
        self.assertIsNone(changes[0]["was"])
        for before, after in zip(changes, changes[1:]):
            self.assertEqual(after["was"], dict(status=before["status"], seen=before["seen"], turn=before["turn"]))
        self.assertEqual(changes, sorted(changes, key=lambda change: change["at"]))
        self.assertEqual(reply["result"]["tasks"], [])
        self.assertGreaterEqual(reply["result"]["now"], changes[-1]["at"])
        # It begins with the first change noted, and so for any start asked for.
        self.assertEqual(reply["result"]["begun"], changes[0]["at"])
        self.assertEqual(self.request("history", since=0)["result"]["begun"], changes[0]["at"])
        # Asked from later on, it has none of them.
        self.assertEqual(self.request("history", since=time.time() + 1)["result"]["changes"], [])
        self.assertIn("start", self.request("history")["error"])

    def test_history_lists_each_task_as_it_is_now(self):
        task = self.create()
        record = self.wait(task, "ready")
        self.request("seen", id=task["id"], updatedAt=record["updatedAt"])
        self.request("turn", id=task["id"], turn="conflicts")
        tasks = self.request("history", since=time.time())["result"]["tasks"]
        self.assertEqual(tasks, [dict(id=task["id"], status="ready", seen=True, turn="conflicts")])

    def test_forget_refuses_a_running_agent_and_never_touches_git(self):
        task = self.create()
        self.assertIn("stop", self.request("forget", id=task["id"])["error"])
        self.assertIn(task["paneId"], roost.pane_inventory(self.socket))
        self.request("stop", id=task["id"])
        self.assertTrue(self.request("forget", id=task["id"])["ok"])
        self.assertTrue(Path(task["worktree"]).exists())
        self.assertTrue(roost.ref_exists(self.repo, task["branch"]))
        self.assertFalse(self.request("inspect", id=task["id"])["ok"])

    def test_failed_agent_pane_can_be_opened_to_read_its_error(self):
        script = self.root / "dies.py"
        script.write_text("import sys\nprint('AUTH ERROR: please log in')\nsys.exit(3)\n")
        reply = self.request("create", directory=str(self.repo), name="dies", socket=self.socket,
                             command=[sys.executable, str(script)])
        task = self.wait(reply["result"], "failed")
        self.wait_for_pane_exit(task)
        inspected = self.request("inspect", id=task["id"])
        self.assertTrue(inspected["ok"], inspected)
        self.assertFalse(inspected["result"]["live"])
        output = roost.tmux(self.socket, "capture-pane", "-p", "-S", "-", "-t", task["paneId"]).stdout
        self.assertIn("AUTH ERROR", output)
        self.assertFalse(self.request("send", id=task["id"], text="hello")["ok"])
        self.assertTrue(self.request("forget", id=task["id"])["ok"])
        self.assertNotIn(task["paneId"], roost.pane_inventory(self.socket))

    def test_unreadable_tmux_keeps_status_and_a_live_crashed_task_recovers(self):
        task = self.create()
        with patch.object(roost, "pane_inventory", return_value=None):
            listed = self.request("list")["result"][0]
            self.assertEqual(listed["status"], "ready")
            self.assertIsNone(listed["live"])
            self.assertIn("tmux did not answer", self.request("stop", id=task["id"])["error"])
        # A record marked crashed by an older helper's bad poll, while the agent lives on.
        store = roost.Store(str(self.state))
        record = store.read(task["id"])
        record.update(status="crashed")
        store.save(record)
        self.assertIn("still live", self.request("retire", id=task["id"])["error"])
        self.assertTrue(roost.owned_pane(record, roost.pane_inventory(self.socket)))
        listed = self.request("list")["result"][0]
        self.assertEqual((listed["status"], listed["live"]), ("ready", True))
        self.assertNotIn("live", store.read(task["id"]))

    def test_a_server_still_shutting_down_counts_as_none(self):
        for stderr, expected in (("server exited unexpectedly\n", {}), ("no server running on x\n", {}),
                                 ("protocol version mismatch (client 8, server 7)\n", None)):
            with patch.object(roost, "tmux", return_value=subprocess.CompletedProcess([], 1, "", stderr)):
                self.assertEqual(roost.pane_inventory("s"), expected, stderr)

    def test_no_tmux_server_means_crashed(self):
        task = self.create()
        roost.tmux(self.socket, "kill-server")
        self.assertEqual(roost.pane_inventory(self.socket), {})
        listed = self.request("list")["result"][0]
        self.assertEqual((listed["status"], listed["live"]), ("crashed", False))
        self.assertTrue(self.request("resume", id=task["id"])["ok"])
        self.wait(task, "ready")

    def test_news_after_the_runners_end_leaves_the_agent_ended(self):
        task = self.create(programStatus=True)
        self.assertTrue(self.request("send", id=task["id"], text="exit")["ok"])
        self.wait(task, "exited")
        self.wait_for_pane_exit(task)
        store = roost.Store(str(self.state))
        ended = store.read(task["id"])
        for event in (dict(hook_event_name="PreToolUse"), dict(hook_event_name="PermissionRequest", tool_name="Bash"),
                      dict(hook_event_name="SessionStart")):
            roost.update_hook(store, task["id"], event, ended["runId"])
            record = store.read(task["id"])
            self.assertEqual((record["status"], record["updatedAt"], record.get("request")),
                             ("exited", ended["updatedAt"], None))
        # What it replied as it ended is still its last word.
        roost.update_hook(store, task["id"], dict(hook_event_name="Stop", last_assistant_message="All done"),
                          ended["runId"])
        record = store.read(task["id"])
        self.assertEqual((record["status"], record["lastReply"]), ("exited", "All done"))
        report, finish = roost.program_status_recorder(store, task["id"], ended["runId"])
        report(dict(state="working"))
        finish()
        self.assertEqual(store.read(task["id"])["status"], "exited")
        self.assertEqual(self.request("list")["result"][0]["status"], "exited")
        self.assertNotIn("endedRun", self.request("list")["result"][0])
        # The next run's events count.
        self.assertTrue(self.request("resume", id=task["id"], programStatus=False)["ok"])
        resumed = self.wait(task, "ready")
        roost.update_hook(store, task["id"], dict(hook_event_name="UserPromptSubmit", prompt="go"), resumed["runId"])
        self.assertEqual(store.read(task["id"])["status"], "running")

    @unittest.skipUnless(shutil.which("node"), "needs Node")
    def test_quitting_as_a_report_waits_on_the_registry_says_exited(self):
        # Roost's real extension, in a program that quits as Pi may, with a
        # report on its way: with the registry busy, as with a listing, the
        # report and the runner's end both wait, and flock takes them in no
        # order. Without the lock held, its helper starts too late to land.
        driver = self.root / "pi-driver.mjs"
        driver.write_text(textwrap.dedent("""\
            import { pathToFileURL } from "node:url";
            import { existsSync } from "node:fs";
            const args = process.argv;
            const { default: observe } = await import(pathToFileURL(args[args.indexOf("--extension") + 1]).href);
            const handlers = {};
            observe({ on: (name, handler) => { handlers[name] = handler; } });
            const ctx = { sessionManager: { getSessionFile: () => "s" }, isIdle: () => true,
                          hasPendingMessages: () => false };
            await handlers.session_start({}, ctx);
            await handlers.agent_start({}, ctx);
            const tick = () => {
              if (!existsSync(process.env.PI_QUIT)) return setTimeout(tick, 20);
              handlers.agent_end({}, ctx);
              setTimeout(() => process.exit(0), 10);
            };
            tick();
            """))
        quit_now = self.root / "quit"
        command = ["/usr/bin/env", "PI_QUIT=" + str(quit_now), shutil.which("node"), str(driver)]
        reply = self.request("create", directory=str(self.repo), name="pi", socket=self.socket, agent="pi",
                             command=command)
        self.assertTrue(reply["ok"], reply)
        task = self.wait(reply["result"], "running")
        with roost.Store(str(self.state)).locked():
            quit_now.touch()
            time.sleep(.5)
        self.wait_for_pane_exit(task)
        time.sleep(.5)
        self.assertEqual(self.request("list")["result"][0]["status"], "exited")

    def tmux_goes_and_claude_says_so(self, task):
        """End TASK's tmux server, once its Claude's SessionEnd has landed,
        which it runs as it goes, as Claude Code does."""
        captures = self.state / "captures"
        captures.mkdir(exist_ok=True)
        roost.tmux(self.socket, "kill-server")
        file = captures / (task["id"] + ".jsonl")
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            if file.exists() and '"SessionEnd"' in file.read_text():
                return
            time.sleep(.04)
        self.fail("Its SessionEnd never came")

    def test_a_claude_that_says_goodbye_as_tmux_goes_crashed(self):
        task = self.create()
        self.tmux_goes_and_claude_says_so(task)
        self.assertEqual(roost.Store(str(self.state)).read(task["id"])["status"], "ready")
        listed = self.request("list")["result"][0]
        self.assertEqual((listed["status"], listed["live"], listed["statusBeforeCrash"]), ("crashed", False, "ready"))

    def test_relayed_or_not_a_task_ends_alike(self):
        ended = {}
        for relayed in (False, True):
            task = self.create(name="relayed" if relayed else "plain", programStatus=relayed)
            self.tmux_goes_and_claude_says_so(task)
            ended[relayed] = self.request("list")["result"]
            ended[relayed] = next(t for t in ended[relayed] if t["id"] == task["id"])["status"]
        self.assertEqual(ended, {False: "crashed", True: "crashed"})
        for relayed in (False, True):
            task = self.create(name="left " + str(relayed), programStatus=relayed)
            self.request("send", id=task["id"], text="exit")
            self.wait(task, "exited")
            self.wait_for_pane_exit(task)
            self.assertEqual(next(t for t in self.request("list")["result"] if t["id"] == task["id"])["status"], "exited")

    def test_an_agent_killed_in_its_pane_is_for_the_runner_to_record(self):
        task = self.create()
        children = roost.processes()
        pid = roost.pane_inventory(self.socket)[task["paneId"]]["pid"]
        agent = next(child for child, (parent, _) in children.items() if parent == pid)
        os.kill(agent, signal.SIGHUP)
        self.wait_for_pane_exit(task)
        record = self.wait(task, "failed")
        self.assertEqual((record["exitCode"], record["lastEvent"]), (129, "SessionStart"))
        self.assertEqual(self.request("list")["result"][0]["status"], "failed")

    def test_only_an_end_you_asked_for_says_exited(self):
        reasons = lambda agent, *ends: [(agent.observe(dict(hook_event_name="SessionEnd", reason=end, session_id="s"))
                                         or {}).get("status") for end in ends]
        self.assertEqual(reasons(roost.ClaudeAgent(), "prompt_input_exit", "logout"), ["exited", "exited"])
        self.assertEqual(reasons(roost.ClaudeAgent(), "other", "clear", "resume", None, "new"), [None] * 5)
        # Codex says "other" for every end.
        self.assertEqual(reasons(roost.CodexAgent(), "other"), [None])

    def test_git_statistics_run_outside_the_registry_lock(self):
        task = self.create()
        wt = Path(task["worktree"])
        (wt / "hello").write_text("task\n")
        self.git("commit", "-qam", "task", cwd=wt)
        (wt / "scratch").write_text("untracked\n")
        (self.repo / "other").write_text("main moved\n")
        self.git("add", ".")
        self.git("commit", "-qm", "main moved")
        observed = []
        original = roost.add_git_stats
        def probe(tasks):
            import fcntl
            with (self.state / "registry.lock").open("a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)  # Raises if held.
                observed.append(True)
            original(tasks)
        with patch.object(roost, "add_git_stats", probe):
            listed = self.request("list", full=True)["result"][0]
        self.assertEqual(observed, [True])
        self.assertEqual((listed["ahead"], listed["behind"], listed["dirty"]), (1, 1, True))
        self.assertIn("1 file changed", listed["diff"])
        for field in roost.TRANSIENT:
            self.assertNotIn(field, roost.Store(str(self.state)).read(task["id"]))

    def test_branch_prefix_is_configurable_and_validated(self):
        default = self.create(name="default prefix")
        self.assertTrue(default["branch"].startswith("roost/default-prefix-"))
        custom = self.create(name="custom", branchPrefix="clay/")
        self.assertTrue(custom["branch"].startswith("clay/custom-"))
        before = self.git("worktree", "list", "--porcelain")
        reply = self.request("create", directory=str(self.repo), name="bad", socket=self.socket,
                             branchPrefix="bad..prefix/", command=[sys.executable, str(FAKE)])
        self.assertIn("Invalid branch name", reply["error"])
        self.assertEqual(self.git("worktree", "list", "--porcelain"), before)

    def test_null_and_legacy_empty_object_parameters(self):
        for empty in (None, {}):
            with self.subTest(empty=empty):
                task = self.create(name="params", prompt=empty, setup=empty, base=empty, session=empty)
                record = roost.Store(str(self.state)).read(task["id"])
                self.assertEqual((record["prompt"], record["setup"], record["task"]), (None, None, "params"))
                self.assertEqual(record["session"], task["session"])
                self.assertTrue(record["session"].startswith("roost-"))

    def test_failed_setup_reruns_on_resume_and_then_never_again(self):
        marker = self.root / "setup-ran"
        setup = "echo run >> %s; test $(wc -l < %s) -ge 2" % (shlex.quote(str(marker)), shlex.quote(str(marker)))
        reply = self.request("create", directory=str(self.repo), name="setup", socket=self.socket,
                             setup=setup, command=[sys.executable, str(FAKE)])
        task = self.wait(reply["result"], "failed")
        self.assertFalse(roost.Store(str(self.state)).read(task["id"])["setupComplete"])
        self.wait_for_pane_exit(task)
        self.assertTrue(self.request("resume", id=task["id"])["ok"])
        self.assertTrue(self.wait(task, "ready")["setupComplete"])
        self.request("stop", id=task["id"])
        self.request("resume", id=task["id"])
        self.wait(task, "ready")
        self.assertEqual(marker.read_text().count("run"), 2)

    def test_setup_can_copy_untracked_files_from_the_primary_checkout(self):
        (self.repo / ".env").write_text("SECRET=1\n")
        reply = self.request("create", directory=str(self.repo), name="env", socket=self.socket,
                             setup='cp "$ROOST_REPO/.env" .', command=[sys.executable, str(FAKE)])
        task = self.wait(reply["result"], "ready")
        self.assertEqual((Path(task["worktree"]) / ".env").read_text(), "SECRET=1\n")

    def put(self, path, data="x\n", mode=0o644):
        path = self.repo / path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(data)
        path.chmod(mode)

    def test_worktreeinclude_copies_the_ignored_files_it_lists(self):
        (self.repo / ".gitignore").write_text(".env\nnode_modules/\n*.log\nsecrets/\nbuild/\nlinked.env\n")
        self.put("tracked.json", "committed\n")
        self.git("add", ".")
        self.git("commit", "-m", "ignore")
        self.put(".env", "SECRET=1\n", 0o600)
        self.put("node_modules/pkg/cli.js", mode=0o755)
        self.put("node_modules/pkg/.bin/tool")
        self.put("app.log")
        self.put("logs/deep/app.log")
        self.put("debug.log")
        self.put("secrets/dev/key.pem", mode=0o600)
        (self.repo / "secrets/dev").chmod(0o700)
        self.put("secrets/prod/key.pem")
        self.put("build/.env")
        self.put("notes.txt")
        self.put("tracked.json", "changed\n")
        (self.root / "outside.env").write_text("SHARED=1\n")
        os.symlink("../outside.env", self.repo / "linked.env")
        (self.repo / ".worktreeinclude").write_text(
            "# What a task needs\n.env\nnode_modules\n*.log\n!debug.log\nsecrets/dev/\n"
            "notes.txt\ntracked.json\nlinked.env\n")
        task = self.create()
        wt = Path(task["worktree"])
        mode = lambda path: stat.S_IMODE((wt / path).stat().st_mode)
        # A file, with its mode.
        self.assertEqual(((wt / ".env").read_text(), mode(".env")), ("SECRET=1\n", 0o600))
        # A directory, with all in it.
        self.assertEqual(mode("node_modules/pkg/cli.js"), 0o755)
        self.assertTrue((wt / "node_modules/pkg/.bin/tool").is_file())
        # A glob, at any depth, but not what a negation leaves out.
        self.assertTrue((wt / "app.log").is_file())
        self.assertTrue((wt / "logs/deep/app.log").is_file())
        self.assertFalse((wt / "debug.log").exists())
        # In a directory Git ignores as a whole, and its directory's mode;
        # `.env`, without a slash, at any depth, as in a .gitignore.
        self.assertEqual((mode("secrets/dev/key.pem"), mode("secrets/dev")), (0o600, 0o700))
        self.assertFalse((wt / "secrets/prod").exists())
        self.assertTrue((wt / "build/.env").is_file())
        # Listed, but Git doesn't ignore it, or tracks it.
        self.assertFalse((wt / "notes.txt").exists())
        self.assertEqual((wt / "tracked.json").read_text(), "committed\n")
        # A link, still to where it led.
        self.assertTrue((wt / "linked.env").is_symlink())
        self.assertEqual((wt / "linked.env").read_text(), "SHARED=1\n")
        self.assertEqual(self.git("status", "--porcelain", cwd=wt), "")
        self.assertIs(roost.Store(str(self.state)).read(task["id"])["copyComplete"], True)

    def test_retiring_or_discarding_a_task_clears_what_a_cut_off_copy_left(self):
        for action in ("retire", "discard"):
            task = self.create(name=action)
            staging = roost.copy_staging(task["worktree"])
            staging.mkdir()
            (staging / "file").write_text("SECRET=1\n")
            self.request("stop", id=task["id"])
            told = self.request("discard", id=task["id"], dryRun=True)["result"]["discard"]
            reply = self.request(action, id=task["id"], **(dict(expect=told["commit"]) if action == "discard" else {}))
            self.assertTrue(reply["ok"], reply)
            self.assertFalse(staging.exists(), action)

    def test_without_worktreeinclude_nothing_is_copied(self):
        (self.repo / ".gitignore").write_text(".env\n")
        self.git("add", ".")
        self.git("commit", "-m", "ignore")
        self.put(".env")
        task = self.create()
        self.assertFalse((Path(task["worktree"]) / ".env").exists())
        self.assertNotIn("copyComplete", roost.Store(str(self.state)).read(task["id"]))

    @unittest.skipIf(os.geteuid() == 0, "root reads any file")
    def test_a_file_that_fails_to_copy_stops_the_task_and_resuming_copies_it(self):
        (self.repo / ".gitignore").write_text(".env\n*.pem\n")
        self.git("add", ".")
        self.git("commit", "-m", "ignore")
        self.put(".env")
        self.put("key.pem", mode=0)
        (self.repo / ".worktreeinclude").write_text(".env\n*.pem\n")
        reply = self.request("create", directory=str(self.repo), name="keys", socket=self.socket,
                             setup="touch setup-ran", command=[sys.executable, str(FAKE)])
        task = self.wait(reply["result"], "failed")
        self.assertIn("key.pem (Permission denied)", task["error"])
        self.assertIs(task["copyComplete"], False)
        wt = Path(task["worktree"])
        # What it could, and not the setup, which may need the rest.
        self.assertTrue((wt / ".env").is_file())
        self.assertFalse((wt / "setup-ran").exists())
        self.wait_for_pane_exit(task)
        # On its screen still, as tmux says the pane is dead.
        self.assertIn("Roost: Could not copy", roost.tmux(self.socket, "capture-pane", "-p", "-t", task["paneId"]).stdout)
        (self.repo / "key.pem").chmod(0o600)
        self.assertTrue(self.request("resume", id=task["id"])["ok"])
        self.assertIs(self.wait(task, "ready")["copyComplete"], True)
        self.assertTrue((wt / "key.pem").is_file())
        self.assertTrue((wt / "setup-ran").exists())

    def test_teardown_runs_in_the_worktree_just_before_it_goes(self):
        task = self.create()
        wt = Path(task["worktree"])
        marker = self.root / "torn down"
        teardown = 'pwd -P > %s; echo "$ROOST_REPO" >> %s; test -f hello' % ((shlex.quote(str(marker)),) * 2)
        # Not while retiring is refused.
        (wt / "scratch").write_text("untracked\n")
        self.request("stop", id=task["id"])
        self.assertIn("Uncommitted", self.request("retire", id=task["id"], teardown=teardown)["error"])
        self.assertFalse(marker.exists())
        (wt / "scratch").unlink()
        # One that leaves a file there keeps the task, and says it may have.
        error = self.request("retire", id=task["id"], teardown="touch made")["error"]
        self.assertTrue(error.startswith("After the teardown command ran"), error)
        (wt / "made").unlink()
        reply = self.request("retire", id=task["id"], teardown=teardown)
        self.assertTrue(reply["ok"], reply)
        self.assertNotIn("teardownFailure", reply["result"])
        self.assertEqual(marker.read_text().splitlines(), [str(wt.resolve()), task["repo"]])
        self.assertFalse(wt.exists())

    def test_a_teardown_command_may_remove_the_worktree_itself(self):
        for teardown in ('cd .. && rm -rf "$OLDPWD"', 'git -C "$ROOST_REPO" worktree remove --force "$PWD"'):
            for action in ("retire", "merge", "discard"):
                with self.subTest(teardown=teardown, action=action):
                    task = self.worked() if action == "merge" else self.create()
                    self.request("stop", id=task["id"])
                    told = self.request("discard", id=task["id"], dryRun=True)["result"]["discard"]
                    reply = self.request(action, id=task["id"], teardown=teardown,
                                         **(dict(expect=told["commit"]) if action == "discard" else {}))
                    self.assertTrue(reply["ok"], reply)
                    self.assertNotIn("teardownFailure", reply["result"])
                    self.assertFalse(Path(task["worktree"]).exists())
                    self.assertFalse(roost.ref_exists(self.repo, task["branch"]))
                    self.assertEqual(len(roost.worktree_branches(self.repo)), 1)
                    self.assertEqual(self.request("list")["result"], [])

    def test_a_pane_a_listing_missed_leaves_a_task_you_saw_as_you_saw_it(self):
        task = self.worked()
        self.wait(task, "ready")
        stamp = self.request("list")["result"][0]["updatedAt"]
        self.assertTrue(self.request("seen", id=task["id"], updatedAt=stamp)["ok"])
        store = roost.Store(str(self.state))
        with patch.object(roost, "pane_inventory", lambda socket: {}):
            self.assertEqual(roost.list_tasks(store, {})[0]["status"], "crashed")
        listed = self.request("list")["result"][0]
        self.assertEqual(listed["status"], "ready")
        self.assertEqual(listed["seen"], listed["updatedAt"])
        self.assertNotIn("seenBeforeCrash", listed)
        # So with one you looked at while it read crashed.
        record = store.read(task["id"])
        record.update(seen=None, lastEvent="Stop")
        store.save(record)
        with patch.object(roost, "pane_inventory", lambda socket: {}):
            crashed = roost.list_tasks(store, {})[0]
        self.assertFalse(crashed.get("seenBeforeCrash"))
        self.assertTrue(self.request("seen", id=task["id"], updatedAt=crashed["updatedAt"])["ok"])
        listed = self.request("list")["result"][0]
        self.assertEqual(listed["seen"], listed["updatedAt"])

    def test_a_task_folder_made_a_link_is_refused_and_its_neighbours_stay(self):
        task, neighbour = self.create(name="linked"), self.create(name="neighbour")
        wt = Path(task["worktree"])
        kept = Path(neighbour["worktree"]) / "kept"
        kept.write_text("work\n")
        self.request("stop", id=task["id"])
        shutil.rmtree(wt)
        wt.symlink_to(wt.parent)
        for action, fields in (("discard", dict(dryRun=True)), ("discard", dict(expect=task["baseCommit"])),
                               ("retire", {})):
            reply = self.request(action, id=task["id"], **fields)
            self.assertFalse(reply["ok"], reply)
            self.assertIn("is a link", reply["error"])
        self.assertEqual(kept.read_text(), "work\n")

    def test_discard_leaves_what_git_keeps_of_a_worktree_that_lost_its_link(self):
        self.add_submodule()
        task = self.worked()
        wt = Path(task["worktree"])
        self.check_out_submodules(wt)
        self.commit_in_submodule(wt)
        self.request("stop", id=task["id"])
        (wt / ".git").unlink()
        reply = self.request("discard", id=task["id"], dryRun=True)
        self.assertFalse(reply["ok"], reply)
        self.assertIn("the repositories of its submodules", reply["error"])
        self.assertIn("worktree repair", reply["error"])
        # As it says.
        self.git("worktree", "repair")
        self.assertTrue((wt / ".git").is_file())
        self.assertTrue(self.request("discard", id=task["id"], dryRun=True)["ok"])

    def test_a_teardown_that_removes_the_worktree_leaves_what_git_keeps(self):
        self.add_submodule()
        task = self.create()
        wt = Path(task["worktree"])
        self.check_out_submodules(wt)
        modules = Path(self.git("rev-parse", "--path-format=absolute", "--git-path", "modules", cwd=wt))
        self.request("stop", id=task["id"])
        # What it committed there is left only in what Git keeps.
        reply = self.request("retire", id=task["id"], teardown=(
            'git -C lib -c user.name=T -c user.email=t@example.invalid commit -q --allow-empty -m Late; '
            'cd .. && rm -rf "$OLDPWD"'))
        self.assertFalse(reply["ok"], reply)
        self.assertIn("the repositories of its submodules", reply["error"])
        self.assertTrue(any(modules.iterdir()))

    def test_a_submodule_init_that_fails_fetches_none(self):
        self.add_submodule()
        self.add_submodule(path="other")
        self.git("config", "-f", ".gitmodules", "--unset", "submodule.lib.url")
        self.git("add", ".gitmodules")
        self.git("-c", "user.name=T", "-c", "user.email=t@example.invalid", "commit", "-qm", "No URL")
        # With none initialized, it takes them all.
        self.git("submodule", "deinit", "-q", "-f", "--all")
        reply = self.request("create", directory=str(self.repo), name="no-url", socket=self.socket,
                             command=[sys.executable, str(FAKE)])
        task = self.wait(reply["result"], "failed")
        self.assertFalse((Path(task["worktree"]) / "other" / ".git").exists())

    def test_discard_removes_a_worktree_that_lost_its_link_to_the_repository(self):
        # As when a teardown command or an agent emptied it, or made a
        # repository of it: Git won't remove one, however forced.
        def link_gone(wt):
            (wt / ".git").unlink()

        def link_half_written(wt):
            (wt / ".git").write_text("")

        def git_directory_half_written(wt):
            # As Git stopped partway leaves it, before HEAD or an index.
            for name in ("HEAD", "index"):
                (self.repo / ".git/worktrees" / wt.name / name).unlink()

        def head_half_written(wt):
            (self.repo / ".git/worktrees" / wt.name / "HEAD").write_text("")
            (self.repo / ".git/worktrees" / wt.name / "index").unlink()

        def repository_instead(wt):
            link_gone(wt)
            roost.git(wt, "init", "-q")
            roost.git(wt, "add", ".")
            roost.git(wt, "-c", "user.name=A", "-c", "user.email=a@example.com", "commit", "-qm", "Its own")

        def history_alone(wt):
            repository_instead(wt)
            for item in wt.iterdir():
                if item.name != ".git":
                    item.unlink()
        def a_link_alone(wt):
            link_gone(wt)
            for item in wt.iterdir():
                item.unlink()
            (wt / "link").symlink_to(wt.parent, target_is_directory=True)
        for lose in (link_gone, link_half_written, git_directory_half_written, head_half_written, repository_instead,
                     history_alone, a_link_alone):
            with self.subTest(lose.__name__):
                task = self.worked()
                wt = Path(task["worktree"])
                self.request("stop", id=task["id"])
                lose(wt)
                told = self.request("discard", id=task["id"], dryRun=True)["result"]["discard"]
                # You are told of what Git can't see, before it goes.
                self.assertEqual(told["changes"], sum(1 for item in wt.rglob("*")
                                                      if item.is_file() or item.is_symlink()))
                self.assertGreater(told["changes"], 0)
                reply = self.request("discard", id=task["id"], expect=told["commit"])
                self.assertTrue(reply["ok"], reply)
                self.assertFalse(wt.exists())
                self.assertFalse(roost.ref_exists(self.repo, task["branch"]))
                self.assertEqual(len(roost.worktree_branches(self.repo)), 1)
                self.assertEqual(self.request("list")["result"], [])

    def test_a_failing_teardown_says_so_and_the_worktree_goes_anyway(self):
        task = self.create()
        wt = Path(task["worktree"])
        told = self.request("discard", id=task["id"], dryRun=True)["result"]["discard"]
        reply = self.request("discard", id=task["id"], expect=told["commit"],
                             teardown="echo cleaning; echo no output base >&2; exit 3")
        self.assertTrue(reply["ok"], reply)
        self.assertEqual(reply["result"]["teardownFailure"], "exited with status 3")
        self.assertEqual(reply["result"]["teardownOutput"], "cleaning\nno output base")
        self.assertFalse(wt.exists())
        self.assertFalse(roost.ref_exists(self.repo, task["branch"]))
        self.assertEqual(self.request("list")["result"], [])
        # One that can't run, as with no room for its output, doesn't keep it either.
        other = self.create(name="other")
        self.request("stop", id=other["id"])
        with patch.object(roost.tempfile, "TemporaryFile", side_effect=OSError(28, "No space left on device")):
            reply = self.request("retire", id=other["id"], teardown="true")
        self.assertTrue(reply["ok"], reply)
        self.assertEqual(reply["result"]["teardownFailure"], "could not run ([Errno 28] No space left on device)")
        self.assertFalse(Path(other["worktree"]).exists())

    def test_a_teardown_that_hangs_is_stopped_and_one_left_running_holds_nothing_up(self):
        first, second = self.create(name="first"), self.create(name="second")
        for task in (first, second):
            self.request("stop", id=task["id"])
        survivor = self.root / "survivor"
        with patch.object(roost, "TEARDOWN_SECONDS", 1):
            reply = self.request("retire", id=first["id"],
                                 teardown="echo waiting; (sleep 3; touch %s) & wait" % shlex.quote(str(survivor)))
            self.assertTrue(reply["ok"], reply)
            self.assertEqual(reply["result"]["teardownFailure"], "was stopped after 1 seconds")
            self.assertEqual(reply["result"]["teardownOutput"], "waiting")
            self.assertFalse(Path(first["worktree"]).exists())
            # What it started was stopped with it; what it leaves to run on
            # its own, with its output, finishes after the removal.
            started = time.monotonic()
            reply = self.request("retire", id=second["id"], teardown="sleep 20 &")
            self.assertLess(time.monotonic() - started, 15)
            self.assertNotIn("teardownFailure", reply["result"])
        time.sleep(3)
        self.assertFalse(survivor.exists())

    def test_agent_path_keeps_inherited_precedence(self):
        path = roost.agent_path("/project/bin" + os.pathsep + "/usr/local/bin").split(os.pathsep)
        self.assertEqual(path[:2], ["/project/bin", "/usr/local/bin"])
        self.assertEqual(path.count("/usr/local/bin"), 1)
        self.assertIn(str(Path.home() / ".local/bin"), path[2:])

    def test_legacy_retired_records_are_pruned(self):
        task = self.create()
        self.request("stop", id=task["id"])
        store = roost.Store(str(self.state))
        record = store.read(task["id"])
        record["status"] = "retired"
        store.save(record)
        self.assertEqual(self.request("list")["result"], [])
        self.assertEqual(list(store.tasks_dir.glob("*.json")), [])

    def test_doctor_reports_tools_agents_and_fixes(self):
        reply = self.request("doctor", commands={"claude": [sys.executable, str(FAKE)],
                                                 "codex": ["/does/not/exist/codex"]})
        self.assertTrue(reply["ok"], reply)
        checks = {check["name"]: check for check in reply["result"]}
        for name in ("Python", "Git", "tmux", "State directory"):
            self.assertTrue(checks[name]["ok"], checks[name])
        self.assertFalse(checks["Codex"]["ok"])
        self.assertIn("Install Codex", checks["Codex"]["hint"])
        self.assertEqual(roost.version_of("tmux 3.7c"), (3, 7, 0))
        self.assertEqual(roost.version_of("codex-cli 0.160.0"), (0, 160, 0))

    def test_an_older_python_starts_nothing_and_says_so(self):
        # As on Ubuntu 20.04, whose python3 is 3.8: the helper would run
        # until it met what 3.8 lacks, and say only that.
        with patch.object(roost.sys, "version_info", (3, 8, 10, "final", 0)), \
                patch.object(roost.sys, "version", "3.8.10 (default, Nov 22 2023, 10:22:35)"):
            reply = self.request("create", directory=str(self.repo), name="task", socket=self.socket,
                                 command=[sys.executable, str(FAKE)])
            self.assertEqual(reply, {"ok": False, "error": "Roost needs Python 3.9 or newer as python3 "
                                                           "on this host, which has 3.8.10"})
            self.assertFalse(self.state.exists())
            self.assertEqual(self.git("branch", "--format=%(refname:short)"), "main")
            doctor = self.request("doctor", commands={})
        self.assertTrue(doctor["ok"], doctor)
        python = {check["name"]: check for check in doctor["result"]}["Python"]
        self.assertEqual((python["ok"], python["detail"], python["hint"]),
                         (False, "3.8.10", "Install Python 3.9 or newer as python3"))

    def test_doctor_asks_for_a_claude_that_runs_the_hooks(self):
        # Claude Code 2.1.77 runs no hook from a settings file naming
        # StopFailure, which came in 2.1.78; see docs/validation.md.
        def claude(version):
            path = self.root / ("claude-" + version)
            path.write_text("#!/bin/sh\necho '%s (Claude Code)'\n" % version)
            path.chmod(0o755)
            reply = self.request("doctor", commands={"claude": [str(path)]})
            return {check["name"]: check for check in reply["result"]}["Claude"]
        old = claude("2.1.77")
        self.assertFalse(old["ok"], old)
        self.assertIn("Upgrade to Claude Code 2.1.78", old["hint"])
        self.assertTrue(claude("2.1.78")["ok"])
        self.assertTrue(claude("2.1.303")["ok"])

    def github(self):
        """A local bare origin and a fake gh first on PATH, recording its arguments."""
        self.origin = self.root / "origin.git"
        self.git("init", "--bare", "-b", "main", str(self.origin))
        self.git("remote", "add", "origin", str(self.origin))
        self.git("push", "-q", "origin", "main")
        self.gh_dir = self.root / "gh"
        self.gh_dir.mkdir()
        script = self.gh_dir / "gh"
        script.write_text("#!%s\n" % sys.executable + """import json, os, sys
directory = os.path.dirname(os.path.abspath(__file__))
args = sys.argv[1:]
with open(os.path.join(directory, "log"), "a") as log:
    log.write(json.dumps(args) + "\\n")
# Which remote's repository gh would take, as it asks Git, in a checkout.
import subprocess
resolved = subprocess.run(["git", "config", "--get-regexp", r"^remote\\..*\\.gh-resolved$"],
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True).stdout
with open(os.path.join(directory, "resolved"), "a") as log:
    log.write(json.dumps([args[:2], resolved.split()]) + "\\n")
def canned(name, default=None):
    path = os.path.join(directory, name)
    if os.path.exists(path):
        sys.stdout.write(open(path).read())
        sys.exit(0)
    if default is None:
        sys.stderr.write("canned " + name + " missing\\n")
        sys.exit(1)
    print(default)
if os.path.exists(os.path.join(directory, "slow")):
    import time
    time.sleep(float(open(os.path.join(directory, "slow")).read()))
if args[:2] == ["pr", "list"] and os.path.exists(os.path.join(directory, "unknown-host")):
    sys.stderr.write("none of the git remotes configured for this repository point to a known GitHub host. "
                     "To tell gh about a new GitHub host, please use `gh auth login`\\n")
    sys.exit(1)
elif args[:2] == ["pr", "list"]:
    # Filtered by --state as GitHub would; a canned entry without one is
    # open. By --head too, for an entry naming its headRefName.
    path = os.path.join(directory, "list.json")
    listed = json.load(open(path)) if os.path.exists(path) else []
    state = args[args.index("--state") + 1].upper() if "--state" in args else "OPEN"
    head = args[args.index("--head") + 1] if "--head" in args else None
    print(json.dumps([pr for pr in listed if (state == "ALL" or pr.get("state", "OPEN") == state)
                      and pr.get("headRefName", head) == head]))
elif args[:2] == ["api", "graphql"]:
    # Each pull request the query asks for, as reviews.json has it by number.
    import re
    query = next(arg for arg in args if arg.startswith("query="))
    path = os.path.join(directory, "reviews.json")
    if not os.path.exists(path):
        sys.stderr.write("canned reviews.json missing\\n")
        sys.exit(1)
    reviews = json.load(open(path))
    print(json.dumps(dict(data=dict(repository={
        "pr" + number: reviews.get(number) for number in re.findall(r"pullRequest\\(number: (\\d+)\\)", query)}))))
elif args[:2] == ["pr", "create"]:
    if os.path.exists(os.path.join(directory, "linger")):
        os.system("sleep 1.5 > /dev/null 2>&1 &")
    print("https://github.com/octo/repo/pull/7")
elif args[:2] == ["issue", "list"]:
    canned("issues.json", "[]")
elif args[:2] == ["auth", "status"]:
    if os.path.exists(os.path.join(directory, "signed-out")):
        sys.stderr.write("You are not logged into any GitHub hosts.\\n")
        sys.exit(1)
    print("github.com\\n  Logged in to github.com account octocat (keyring)")
""")
        script.chmod(0o755)
        patcher = patch.dict(os.environ, PATH=str(self.gh_dir) + os.pathsep + os.environ["PATH"])
        patcher.start()
        self.addCleanup(patcher.stop)

    def gh_calls(self):
        log = self.gh_dir / "log"
        return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []

    def commit_in(self, task, name="work"):
        wt = Path(task["worktree"])
        (wt / name).write_text(name + "\n")
        self.git("add", ".", cwd=wt)
        self.git("commit", "-qm", name, cwd=wt)
        return self.git("rev-parse", "HEAD", cwd=wt)

    def test_a_commit_made_since_you_were_asked_stops_a_merge(self):
        for style in ({}, dict(style="squash")):
            task = self.create(name="moved " + style.get("style", "merge"))
            asked = self.commit_in(task, "asked-about-" + style.get("style", "merge"))
            before = self.git("rev-parse", "main")
            late = self.commit_in(task, "made-while-you-read-" + style.get("style", "merge"))
            reply = self.request("merge", id=task["id"], expect=asked, **style)
            self.assertIn("moved since you were asked", reply["error"])
            self.assertEqual(self.git("rev-parse", "main"), before)
            # Nothing done on the way to refusing.
            self.assertTrue(Path(task["worktree"]).exists())
            self.assertIn(task["paneId"], roost.pane_inventory(self.socket))
            self.assertEqual(roost.Store(str(self.state)).read(task["id"])["status"], "ready")
            # Asked again, where it is now.
            reply = self.request("merge", id=task["id"], expect=late, **style)
            self.assertTrue(reply["ok"], reply)
            self.assertFalse(Path(task["worktree"]).exists())

    def test_a_commit_made_as_a_merge_checks_the_task_stops_it(self):
        # Those checks take seconds in a large repository.
        task = self.create()
        asked = self.commit_in(task, "asked-about")
        before = self.git("rev-parse", "main")
        checks = roost.require_clean

        def committing(*args):
            checks(*args)
            self.commit_in(task, "made-as-it-checked")

        with patch.object(roost, "require_clean", committing):
            reply = self.request("merge", id=task["id"], expect=asked)
        self.assertIn("moved since you were asked", reply["error"])
        self.assertEqual(self.git("rev-parse", "main"), before)

    def test_a_commit_made_as_a_merge_begins_stays_out_of_it(self):
        # Past the check, each way of merging takes what was checked, and
        # the task stays, as its branch has work the merge left out.
        for style, away, name in ((None, False, "plain"), ("squash", False, "squash"),
                                  (None, True, "away"), ("squash", True, "squash-away")):
            with self.subTest(style=style, away=away):
                task = self.create(name=name)
                asked = self.commit_in(task, "asked-" + name)
                if away:
                    self.git("switch", "-q", "-c", "elsewhere-" + name)
                late = "late-" + name
                where = ("merge_without_checkout" if away and not style
                         else "squash_merge" if style else "untracked_here")
                merging = getattr(roost, where)

                def committing(*args):
                    self.commit_in(task, late)
                    return merging(*args)

                with patch.object(roost, where, committing):
                    reply = self.request("merge", id=task["id"], expect=asked, **({"style": style} if style else {}))
                self.assertIn("unmerged commits", reply["error"])
                merged = self.git("ls-tree", "--name-only", "main")
                self.assertIn("asked-" + name, merged)
                self.assertNotIn(late, merged)
                if away:
                    self.git("switch", "-q", "main")

    def test_a_merge_that_says_nothing_of_the_branch_goes_as_before(self):
        # As from an older Emacs, or one that has yet to measure the task.
        task = self.create()
        self.commit_in(task)
        reply = self.request("merge", id=task["id"], style="squash")
        self.assertTrue(reply["ok"], reply)
        self.assertEqual(self.git("show", "main:work"), "work")

    def test_a_full_listing_says_where_the_task_branch_is(self):
        task = self.create()
        tip = self.commit_in(task)
        listed = self.request("list", full=[task["id"]])["result"][0]
        self.assertEqual(listed["branchTip"], tip)
        # As of this reply, so no record keeps it.
        store = roost.Store(str(self.state))
        store.save(listed)
        self.assertNotIn("branchTip", store.read(task["id"]))
        # Not measured, it isn't said.
        self.assertNotIn("branchTip", self.request("list", full=False)["result"][0])
        # A removal cut short, which `m` finishes, is measured no further.
        store.save(dict(store.read(task["id"]), removing=True))
        self.git("commit", "-q", "--allow-empty", "-m", "Later", cwd=task["worktree"])
        listed = self.request("list", full=[task["id"]])["result"][0]
        self.assertEqual(listed["branchTip"], self.git("rev-parse", "HEAD", cwd=task["worktree"]))
        self.assertNotIn("landed", listed)

    def test_pr_pushes_the_branch_creates_a_pull_request_and_records_it(self):
        self.github()
        task = self.create()
        tip = self.commit_in(task)
        observed = []
        original = roost.pull_request
        def probe(*args):
            import fcntl
            with (self.state / "registry.lock").open("a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)  # Raises if held.
                observed.append(True)
            return original(*args)
        with patch.object(roost, "pull_request", probe):
            reply = self.request("pr", id=task["id"], title="Fix it", body="Because.\n", draft=True)
        self.assertTrue(reply["ok"], reply)
        self.assertEqual(observed, [True])
        pr = dict(number=7, url="https://github.com/octo/repo/pull/7")
        self.assertEqual(reply["result"]["pr"], pr)
        self.assertEqual(roost.Store(str(self.state)).read(task["id"])["pr"], pr)
        self.assertEqual(self.git("rev-parse", "refs/heads/" + task["branch"], cwd=self.origin), tip)
        self.assertEqual(self.git("config", "branch.%s.remote" % task["branch"]), "origin")
        self.assertEqual(self.gh_calls()[-1],
                         ["pr", "create", "--base", "main", "--head", task["branch"],
                          "--title", "Fix it", "--body", "Because.\n", "--draft"])
        # A pull request that already exists is returned, not duplicated.
        store = roost.Store(str(self.state))
        record = store.read(task["id"])
        del record["pr"]
        store.save(record)
        (self.gh_dir / "list.json").write_text(json.dumps([dict(number=3, url="https://github.com/octo/repo/pull/3")]))
        before = len(self.gh_calls())
        again = self.request("pr", id=task["id"], title="Again")
        self.assertEqual(again["result"]["pr"]["number"], 3)
        self.assertFalse([call for call in self.gh_calls()[before:] if call[:2] == ["pr", "create"]])

    def test_pr_from_an_older_helpers_task_targets_the_branch_it_lists(self):
        # Older helpers recorded heads/release, when a tag was also named release.
        self.github()
        self.git("branch", "release")
        self.git("tag", "release")
        task = self.create(name="on release", base="heads/release")
        self.commit_in(task)
        store = roost.Store(str(self.state))
        record = store.read(task["id"])
        record["integrationBranch"] = "heads/release"
        del record["integrationRef"]
        store.save(record)
        listed = next(t for t in self.request("list")["result"] if t["id"] == task["id"])
        self.assertEqual(listed["integrationBranch"], "release")
        reply = self.request("pr", id=task["id"], title="Fix it")
        self.assertTrue(reply["ok"], reply)
        self.assertEqual(self.gh_calls()[-1][:4], ["pr", "create", "--base", "release"])
        # Every action reads it so: merged into release by hand, it retires.
        self.git("update-ref", "refs/heads/release", task["branch"])
        self.request("stop", id=task["id"])
        reply = self.request("retire", id=task["id"])
        self.assertTrue(reply["ok"], reply)

    def test_pr_without_draft_and_refusals(self):
        self.github()
        task = self.create()
        reply = self.request("pr", id=task["id"], title="Nothing")
        self.assertIn("no commits beyond", reply["error"])
        self.commit_in(task)
        (Path(task["worktree"]) / "hello").write_text("uncommitted\n")
        reply = self.request("pr", id=task["id"], title="Dirty")
        self.assertIn("Commit the task's changes", reply["error"])
        self.assertEqual(self.gh_calls(), [])
        self.assertEqual(self.git("branch", "--list", task["branch"], cwd=self.origin), "")
        self.git("checkout", "hello", cwd=Path(task["worktree"]))
        (Path(task["worktree"]) / "untracked").write_text("ignored\n")
        self.assertIn("title", self.request("pr", id=task["id"])["error"])
        reply = self.request("pr", id=task["id"], title="Ok", body=None)
        self.assertTrue(reply["ok"], reply)
        self.assertNotIn("--draft", self.gh_calls()[-1])
        self.assertEqual(self.gh_calls()[-1][self.gh_calls()[-1].index("--body") + 1], "")
        store = roost.Store(str(self.state))
        record = store.read(task["id"])
        record["integrationBranch"] = None
        del record["pr"]
        store.save(record)
        self.assertIn("no integration branch", self.request("pr", id=task["id"], title="Detached")["error"])

    def test_pr_on_a_task_with_a_pull_request_pushes_new_commits(self):
        self.github()
        task = self.create()
        self.commit_in(task, "one")
        self.assertTrue(self.request("pr", id=task["id"], title="Fix it")["ok"])
        calls = len(self.gh_calls())
        # Nothing new: no title needed, no gh, nothing pushed.
        reply = self.request("pr", id=task["id"])
        self.assertTrue(reply["ok"], reply)
        self.assertEqual(reply["result"]["pushed"], 0)
        self.assertEqual(reply["result"]["pr"]["number"], 7)
        tip = self.commit_in(task, "two")
        self.commit_in(task, "three")
        tip = self.git("rev-parse", "HEAD", cwd=Path(task["worktree"]))
        reply = self.request("pr", id=task["id"])
        self.assertEqual(reply["result"]["pushed"], 2)
        self.assertEqual(self.git("rev-parse", "refs/heads/" + task["branch"], cwd=self.origin), tip)
        self.assertEqual(len(self.gh_calls()), calls)
        self.assertNotIn("pushed", roost.Store(str(self.state)).read(task["id"]))
        (Path(task["worktree"]) / "one").write_text("dirty\n")
        reply = self.request("pr", id=task["id"])
        self.assertIn("Commit the task's changes", reply["error"])

    def elsewhere(self, task):
        """A clone of the origin with the task's branch checked out, as on
        GitHub or another machine, whose pushes this repository hasn't fetched."""
        clone = self.root / ("elsewhere-" + task["id"][:6])
        self.git("clone", "-q", "--branch", task["branch"], str(self.origin), str(clone))
        for key, value in (("user.name", "Elsewhere"), ("user.email", "elsewhere@example.invalid")):
            self.git("config", key, value, cwd=clone)
        return clone

    def test_pr_opens_a_pull_request_with_a_commit_made_on_github(self):
        # As when a review's suggestion was committed there: pushing the
        # branch as it is would be refused.
        self.github()
        task = self.create()
        self.commit_in(task, "one")
        self.assertTrue(self.request("pr", id=task["id"], title="Fix it")["ok"])
        clone = self.elsewhere(task)
        self.git("commit", "-q", "--allow-empty", "-m", "Apply suggestion", cwd=clone)
        self.git("push", "-q", "origin", task["branch"], cwd=clone)
        suggested = self.git("rev-parse", "HEAD", cwd=clone)
        reply = self.request("pr", id=task["id"])
        self.assertTrue(reply["ok"], reply)
        self.assertEqual(reply["result"]["pushed"], 0)
        self.assertEqual(self.git("rev-parse", "refs/heads/" + task["branch"], cwd=self.origin), suggested)

    def test_pr_fetches_the_branch_in_a_clone_that_fetches_only_some(self):
        # As a single-branch clone does: fetching the branch by name alone
        # would not update its remote-tracking branch.
        self.github()
        task = self.create()
        self.commit_in(task, "one")
        self.assertTrue(self.request("pr", id=task["id"], title="Fix it")["ok"])
        self.git("config", "remote.origin.fetch", "+refs/heads/main:refs/remotes/origin/main")
        self.git("update-ref", "-d", "refs/remotes/origin/" + task["branch"])
        clone = self.elsewhere(task)
        self.git("commit", "-q", "--allow-empty", "-m", "Apply suggestion", cwd=clone)
        self.git("push", "-q", "origin", task["branch"], cwd=clone)
        reply = self.request("pr", id=task["id"])
        self.assertTrue(reply["ok"], reply)
        self.assertEqual(reply["result"]["pushed"], 0)

    def test_pr_pushes_when_it_cannot_fetch(self):
        # Rewound elsewhere, and not to be fetched: what was last fetched,
        # the commit itself, is no sign the pull request has it.
        self.github()
        task = self.create()
        first = self.commit_in(task, "one")
        self.assertTrue(self.request("pr", id=task["id"], title="Fix it")["ok"])
        tip = self.commit_in(task, "two")
        self.assertEqual(self.request("pr", id=task["id"])["result"]["pushed"], 1)
        clone = self.elsewhere(task)
        self.git("push", "-q", "-f", "origin", "%s:refs/heads/%s" % (first, task["branch"]), cwd=clone)
        original = roost.remote_git

        def unreachable(repo, *args, **kwargs):
            if args[0] == "fetch":
                return subprocess.CompletedProcess(args, 128, "", "fatal: unable to access")
            return original(repo, *args, **kwargs)

        with patch.object(roost, "remote_git", unreachable):
            reply = self.request("pr", id=task["id"])
        self.assertTrue(reply["ok"], reply)
        self.assertEqual(self.git("rev-parse", "refs/heads/" + task["branch"], cwd=self.origin), tip)

    def test_pr_pushes_to_a_branch_rewound_elsewhere(self):
        # Taken back a commit from another machine since last fetched here:
        # the commit is pushed again, not taken as already there.
        self.github()
        task = self.create()
        first = self.commit_in(task, "one")
        self.assertTrue(self.request("pr", id=task["id"], title="Fix it")["ok"])
        tip = self.commit_in(task, "two")
        self.assertEqual(self.request("pr", id=task["id"])["result"]["pushed"], 1)
        clone = self.elsewhere(task)
        self.git("push", "-q", "-f", "origin", "%s:refs/heads/%s" % (first, task["branch"]), cwd=clone)
        reply = self.request("pr", id=task["id"])
        self.assertTrue(reply["ok"], reply)
        self.assertEqual(reply["result"]["pushed"], 1)
        self.assertEqual(self.git("rev-parse", "refs/heads/" + task["branch"], cwd=self.origin), tip)

    def test_issues_lists_open_issues_and_create_records_the_chosen_one(self):
        self.github()
        (self.gh_dir / "issues.json").write_text(json.dumps([
            dict(number=12, title="CSV import crashes", body="x" * 7000, url="https://github.com/o/r/issues/12",
                 labels=[dict(name="bug"), dict(name="import")]),
            dict(number=9, title="Docs", body=None, url="https://github.com/o/r/issues/9", labels=[])]))
        sub = self.repo / "sub"
        sub.mkdir()
        reply = self.request("issues", directory=str(sub))
        self.assertTrue(reply["ok"], reply)
        first, second = reply["result"]
        self.assertEqual((first["number"], first["title"], first["labels"]), (12, "CSV import crashes", ["bug", "import"]))
        self.assertTrue(first["body"].endswith("…"))
        self.assertLess(len(first["body"]), 6100)
        self.assertEqual((second["body"], second["labels"]), ("", []))
        self.assertEqual(self.gh_calls()[-1][:4], ["issue", "list", "--state", "open"])
        task = self.create(issue=dict(number=12, title="CSV import crashes", url=first["url"], body="ignored"))
        self.assertEqual(task["issue"], dict(number=12, title="CSV import crashes", url=first["url"]))
        self.assertNotIn("issue", self.create(name="plain", issue=dict(number="12")))

    def fake_twg(self, reply, status=0):
        """A fake twg, alone on the PATH agents get, that prints REPLY and
        exits with STATUS, recording its arguments."""
        directory = self.root / "twg"
        directory.mkdir(exist_ok=True)
        (directory / "reply").write_text(reply if isinstance(reply, str) else json.dumps(reply))
        (directory / "status").write_text(str(status))
        script = directory / "twg"
        script.write_text("#!%s\n" % sys.executable + """import json, os, sys
directory = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(directory, "log"), "a") as log:
    log.write(json.dumps(sys.argv[1:]) + "\\n")
sys.stdout.write(open(os.path.join(directory, "reply")).read())
status = int(open(os.path.join(directory, "status")).read())
if status:
    sys.stderr.write("Error: as twg says it to people\\n")
sys.exit(status)
""")
        script.chmod(0o755)
        # agent_path also searches ~/.local/bin, where twg installs itself.
        patcher = patch.object(roost, "agent_path", lambda inherited: str(directory))
        patcher.start()
        self.addCleanup(patcher.stop)
        return directory

    def test_jira_issues_lists_work_items_through_twg_and_create_records_the_chosen_one(self):
        description = dict(type="doc", version=1, content=[
            dict(type="paragraph", content=[dict(type="text", text="Run "),
                                            dict(type="text", text="login", marks=[dict(type="code")]),
                                            dict(type="text", text=" twice; see "),
                                            dict(type="text", text="the log", marks=[
                                                dict(type="link", attrs=dict(href="https://example.com/log"))])]),
            dict(type="bulletList", content=[dict(type="listItem", content=[
                dict(type="paragraph", content=[dict(type="text", text="first")]),
                dict(type="orderedList", content=[dict(type="listItem", content=[
                    dict(type="paragraph", content=[dict(type="text", text="nested")])])])])]),
            dict(type="mediaSingle", content=[dict(type="media", attrs=dict(id="1"))])])
        long = dict(type="doc", content=[dict(type="paragraph", content=[dict(type="text", text="x" * 7000)])])
        directory = self.fake_twg(dict(apiVersion="1", command="jira workitem query", meta={}, data=dict(issues=[
            # As twg 1.4.2 lists them, each work item's fields beside its key.
            dict(key="PROJ-7", self="https://api.atlassian.com/ex/jira/cloud/rest/api/3/issue/1",
                 url="https://acme.atlassian.net/browse/PROJ-7", summary="Login loops", description=description,
                 labels=["auth"], status=dict(name="In Progress", statusCategory=dict(key="indeterminate"))),
            # As Jira's own API does, under fields.
            dict(key="PROJ-9", self="https://acme.atlassian.net/rest/api/3/issue/2",
                 fields=dict(summary="Docs", description=None, labels=None, status=None)),
            dict(key="proj-8; rm -rf ~", fields=dict(summary="Not a key")),
            dict(key="PROJ-10", fields=dict(summary="Long", description=long))],
            pageInfo=dict(hasNextPage=False))))
        reply = self.request("jira-issues", jql="assignee = currentUser() ORDER BY updated DESC")
        self.assertTrue(reply["ok"], reply)
        first, second, third = reply["result"]["issues"]
        self.assertEqual(first, dict(key="PROJ-7", title="Login loops", url="https://acme.atlassian.net/browse/PROJ-7",
                                     body="Run `login` twice; see [the log](https://example.com/log)\n\n"
                                          "- first\n\n  1. nested",
                                     status="In Progress", labels=["auth"]))
        # Jira's own address for one gives its site.
        self.assertEqual((second["url"], second["body"], second["status"], second["labels"]),
                         ("https://acme.atlassian.net/browse/PROJ-9", "", None, []))
        self.assertIsNone(third["url"])
        self.assertTrue(third["body"].endswith("…"))
        self.assertLess(len(third["body"]), 6100)
        called = json.loads((directory / "log").read_text().splitlines()[-1])
        self.assertEqual(called[:5], ["jira", "workitem", "query", "--jql",
                                      "assignee = currentUser() ORDER BY updated DESC"])
        # JSON on its output however it is run, as from an agent's environment.
        self.assertEqual(called[-4:], ["-o", "json", "--output-summary", "none"])
        # A query twg could take for an option of its own goes no further.
        self.assertIn("no JQL", self.request("jira-issues", jql="--output-file=/tmp/x")["error"])
        self.assertEqual(len((directory / "log").read_text().splitlines()), 1)
        # What twg says when it can't is the error; without it, there is nothing to list.
        self.fake_twg(dict(ok=False, error=dict(
            code="AUTH_REQUIRED", message="authentication required. No valid credentials found.",
            summary="You're not signed in. Run `twg login --force` to authenticate with your Atlassian account.")),
            status=77)
        self.assertEqual(self.request("jira-issues", jql="x"), dict(ok=False, error=(
            "You're not signed in. Run `twg login --force` to authenticate with your Atlassian account.")))
        self.fake_twg(dict(ok=False, error=dict(code="X", message="No default site")), status=1)
        self.assertEqual(self.request("jira-issues", jql="x")["error"], "No default site")
        self.fake_twg("", status=1)
        self.assertEqual(self.request("jira-issues", jql="x")["error"], "Error: as twg says it to people")
        self.fake_twg("Update available\n")
        self.assertIn("didn't list Jira work items as JSON", self.request("jira-issues", jql="x")["error"])
        # A reply in another shape isn't taken for no work items.
        self.fake_twg(dict(apiVersion="1", data=dict(file="/tmp/payload.json")))
        self.assertIn("lists no Jira work items", self.request("jira-issues", jql="x")["error"])
        self.fake_twg(dict(data=dict(issues=[])))
        self.assertEqual(self.request("jira-issues", jql="x"), dict(ok=True, result=dict(issues=[])))
        (directory / "twg").unlink()
        self.assertEqual(self.request("jira-issues", jql="x"), dict(ok=True, result=None))
        # A task records the work item by its key, and only a key.
        task = self.create(issue=dict(key="PROJ-7", title="Login loops", url=first["url"], body="ignored"))
        self.assertEqual(task["issue"], dict(key="PROJ-7", title="Login loops", url=first["url"]))
        self.assertNotIn("issue", self.create(name="odd", issue=dict(key="PROJ-7; rm -rf ~")))

    def test_jira_issue_reads_a_work_items_text_from_its_sites_rich_text_fields(self):
        def doc(said):
            return dict(type="doc", version=1, content=[dict(type="paragraph", content=[dict(type="text", text=said)])])
        # As a site with its text in a custom field gave it, 2026-11-05,
        # with the plain fields that site has beside it.
        item = dict(key="PROJ-7", url="https://acme.atlassian.net/browse/PROJ-7", summary="Login loops",
                    description=None, labels=["auth"], status=dict(name="In Progress"),
                    customfield_10001=dict(self="https://acme.atlassian.net/rest/api/3/customFieldOption/1", value="High"),
                    customfield_10002=dict(accountId="1", displayName="Ana"),
                    customfield_10003="2026-11-05",
                    customfield_10004=doc("Run login twice."),
                    customfield_10005=dict(type="doc", version=1, content=[]),
                    environment=doc("Only on staging."),
                    comment=dict(comments=[dict(body=doc("Off-topic, from Slack"))], total=1),
                    attachment=[dict(filename="trace.txt")])
        directory = self.fake_twg(dict(apiVersion="1", data=dict(issues=[item])))
        reply = self.request("jira-issue", key="PROJ-7")
        self.assertEqual(reply, dict(ok=True, result=dict(body="Run login twice.\n\nOnly on staging.")))
        called = json.loads((directory / "log").read_text().splitlines()[-1])
        self.assertEqual(called, ["jira", "workitem", "query", "--jql", "key = PROJ-7", "--limit", "1",
                                  "--fields", "*all", "-o", "json", "--output-summary", "none"])
        # Its description comes first, wherever twg puts it, and under fields too.
        fields = dict(customfield_10004=doc("Second."), description=doc("First."), summary="Login loops")
        self.fake_twg(dict(data=dict(issues=[dict(key="PROJ-7", fields=fields)])))
        self.assertEqual(self.request("jira-issue", key="PROJ-7")["result"]["body"], "First.\n\nSecond.")
        # A description that is already text counts.
        self.fake_twg(dict(data=dict(issues=[dict(key="PROJ-7", description="As Markdown.",
                                                  customfield_10004=doc("Second."))])))
        self.assertEqual(self.request("jira-issue", key="PROJ-7")["result"]["body"], "As Markdown.\n\nSecond.")
        # The limit is on the text joined, not on each field.
        self.fake_twg(dict(data=dict(issues=[dict(key="PROJ-7", description=doc("x" * 4000),
                                                  customfield_10004=doc("y" * 4000))])))
        body = self.request("jira-issue", key="PROJ-7")["result"]["body"]
        self.assertTrue(body.endswith("y\n…"))
        self.assertEqual(len(body), roost.ISSUE_BODY_LIMIT + 2)
        # A field too deep to read costs that field, not the rest.
        deep = doc("Too deep.")
        for _ in range(100000):
            deep = dict(type="blockquote", content=[deep])
        self.assertEqual(roost.jira_body(dict(customfield_10004=dict(type="doc", content=[deep]),
                                              customfield_10005=doc("Readable."))), "Readable.")
        # A reply too deep to read at all is no reply.
        self.fake_twg('{"data":{"issues":[{"key":"PROJ-7","description":' + "[" * 100000)
        for action, key in (("jira-issue", dict(key="PROJ-7")), ("jira-issues", dict(jql="project = PROJ"))):
            self.assertIn("twg didn't list Jira work items as JSON", self.request(action, **key)["error"])
        self.fake_twg("[" * 100000, status=77)
        self.assertIn("as twg says it to people", self.request("jira-issue", key="PROJ-7")["error"])
        # Nothing Jira didn't give as a key reaches twg's command line.
        directory = self.fake_twg(dict(data=dict(issues=[])))
        calls = (directory / "log").read_text()
        for key in ("proj-7", "PROJ-7; rm -rf ~", '" OR project = X', "--output-file=/tmp/x", "A" * 256 + "-1",
                    "PROJ-" + "1" * 20, "", None, 7):
            self.assertIn("no Jira work item's key", self.request("jira-issue", key=key)["error"])
        self.assertEqual((directory / "log").read_text(), calls)
        # Jira finding none is an error here, where a list would be empty.
        self.assertEqual(self.request("jira-issue", key="PROJ-7"),
                         dict(ok=False, error="twg finds no Jira work item PROJ-7"))
        # What twg says when it can't is the error, as for the list.
        self.fake_twg(dict(ok=False, error=dict(summary="You're not signed in.")), status=77)
        self.assertEqual(self.request("jira-issue", key="PROJ-7"), dict(ok=False, error="You're not signed in."))
        (directory / "twg").unlink()
        self.assertEqual(self.request("jira-issue", key="PROJ-7"),
                         dict(ok=False, error="twg is not installed on this host"))

    def test_adf_text_reads_jira_rich_text_as_markdown(self):
        def para(*pieces):
            return dict(type="paragraph", content=[dict(type="text", text=piece) if isinstance(piece, str) else piece
                                                   for piece in pieces])
        document = dict(type="doc", content=[
            dict(type="heading", attrs=dict(level=2), content=[dict(type="text", text="Steps")]),
            para("Ask ", dict(type="mention", attrs=dict(id="a", text="@Ana")), dict(type="hardBreak"), "then"),
            # Its date in milliseconds, as Jira writes one, in seconds, as Atlassian's example has it, and neither.
            para("Due ", dict(type="date", attrs=dict(timestamp="1767225600000")), ", not ",
                 dict(type="date", attrs=dict(timestamp="1582152559")), dict(type="date", attrs=dict(timestamp="soon"))),
            dict(type="codeBlock", attrs=dict(language="python"), content=[dict(type="text", text="print(1)")]),
            dict(type="panel", content=[para("Inside a panel")]),
            dict(type="table", content=[
                dict(type="tableRow", content=[dict(type="tableHeader", content=[para("A")]),
                                               dict(type="tableHeader", content=[para("B | C")])]),
                dict(type="tableRow", content=[dict(type="tableCell", content=[para("1")]),
                                               dict(type="tableCell", content=[])])]),
            dict(type="taskList", content=[dict(type="taskItem", attrs=dict(state="DONE"),
                                                content=[dict(type="text", text="done")]),
                                           dict(type="taskItem", attrs=dict(state="TODO"),
                                                content=[dict(type="text", text="to do")])]),
            dict(type="blockquote", content=[para("one"), para("two")]),
            dict(type="someday", content=[para("What a new kind holds")]),
            dict(type="rule"), "not a node"])
        self.assertEqual(roost.adf_text(document), "\n\n".join([
            "## Steps", "Ask @Ana\nthen", "Due 2026-01-01, not 2020-02-19", "```python\nprint(1)\n```", "Inside a panel",
            "| A | B \\| C |\n| --- | --- |\n| 1 |  |", "- [x] done\n- [ ] to do", "> one\n>\n> two",
            "What a new kind holds", "---"]))
        self.assertEqual(roost.adf_text("  Already *Markdown*\n"), "Already *Markdown*")
        self.assertEqual((roost.adf_text(None), roost.adf_text(7)), ("", ""))

    def test_pr_reports_a_missing_gh(self):
        self.github()
        task = self.create()
        self.commit_in(task)
        (self.gh_dir / "gh").unlink()
        # agent_path also searches Homebrew; hide any real gh installed there.
        with patch.object(roost, "agent_path", lambda inherited: str(self.gh_dir)):
            reply = self.request("pr", id=task["id"], title="No gh")
        self.assertIn("GitHub CLI (gh) is not installed", reply["error"])

    def test_list_adds_transient_pr_status_from_gh(self):
        self.github()
        task = self.create()
        tip = self.commit_in(task)
        store = roost.Store(str(self.state))
        record = store.read(task["id"])
        record["pr"] = dict(number=7, url="https://github.com/octo/repo/pull/7")
        store.save(record)
        (self.gh_dir / "list.json").write_text(json.dumps([dict(
            number=7, url="https://github.com/octo/repo/pull/7",
            state="OPEN", isDraft=True, reviewDecision="APPROVED", headRefOid=tip, baseRefName="release",
            statusCheckRollup=[
                dict(__typename="CheckRun", status="COMPLETED", conclusion="SUCCESS"),
                dict(__typename="CheckRun", status="COMPLETED", conclusion="SKIPPED"),
                dict(__typename="CheckRun", status="COMPLETED", conclusion="FAILURE"),
                dict(__typename="CheckRun", status="IN_PROGRESS", conclusion=""),
                dict(__typename="StatusContext", state="PENDING"),
                dict(__typename="StatusContext", state="SUCCESS")])]))
        before = roost.now()
        listed = self.request("list", full=True)["result"][0]
        checked = listed["prStatus"].pop("checkedAt")
        self.assertLessEqual(before, checked)
        # GitHub didn't say what it has of reviews (reviews.json is missing).
        self.assertEqual(listed["prStatus"], dict(
            state="OPEN", draft=True, review="APPROVED", head=tip, base="release",
            checks=dict(passing=3, failing=1, pending=2), failedAt=None, reviewsFailed=True))
        self.assertEqual(listed["unpushed"], 0)
        self.assertEqual(self.gh_calls()[-2],
                         ["pr", "list", "--head", task["branch"], "--state", "all", "--limit", "10", "--json",
                          "number,url,state,isDraft,reviewDecision,statusCheckRollup,headRefOid,baseRefName,mergedAt"])
        self.assertEqual(self.gh_calls()[-1][:3], ["api", "graphql", "--hostname"])
        self.assertNotIn("prStatus", store.read(task["id"]))
        self.assertNotIn("unpushed", store.read(task["id"]))
        # What it shows is recorded, for views that ask GitHub nothing.
        self.assertEqual(store.read(task["id"])["pr"], dict(number=7, url="https://github.com/octo/repo/pull/7",
                                                            state="OPEN", head=tip, base="release"))
        self.assertNotIn("prStatus", self.request("list")["result"][0])
        # Refreshing an active agent's changes leaves GitHub alone.
        calls = len(self.gh_calls())
        self.assertNotIn("prStatus", self.request("list", full=[task["id"]])["result"][0])
        self.assertEqual(len(self.gh_calls()), calls)
        (self.gh_dir / "list.json").unlink()
        self.assertNotIn("prStatus", self.request("list", full=True)["result"][0])

    @staticmethod
    def thread(resolved, *times):
        """A review thread as GitHub's GraphQL API gives it, with the time of its last comment."""
        return dict(isResolved=resolved, comments=dict(nodes=[dict(createdAt=at) for at in times[-1:]]))

    def test_an_open_pull_request_says_what_its_review_and_checks_wait_for(self):
        self.github()
        task = self.create()
        tip = self.commit_in(task)
        self.push(task)
        url = "https://github.com/octo/repo/pull/7"
        (self.gh_dir / "list.json").write_text(json.dumps([dict(
            number=7, url=url, state="OPEN", headRefOid=tip,
            statusCheckRollup=[
                dict(__typename="CheckRun", status="COMPLETED", conclusion="FAILURE",
                     completedAt="2026-10-16T21:40:00Z"),
                dict(__typename="CheckRun", status="COMPLETED", conclusion="TIMED_OUT",
                     completedAt="2026-10-16T21:47:50Z"),
                dict(__typename="CheckRun", status="COMPLETED", conclusion="SUCCESS",
                     completedAt="2026-10-16T21:59:00Z"),
                dict(__typename="StatusContext", state="ERROR", createdAt="2026-10-16T21:45:00Z")])]))
        (self.gh_dir / "reviews.json").write_text(json.dumps({"7": dict(
            mergeable="MERGEABLE",
            reviewRequests=dict(nodes=[dict(requestedReviewer=dict(login="copilot-pull-request-reviewer")),
                                       dict(requestedReviewer=dict(slug="core")),
                                       dict(requestedReviewer=None)]),
            reviewThreads=dict(totalCount=3, nodes=[
                self.thread(True, "2026-10-16T21:58:00Z"),
                self.thread(False, "2026-10-16T21:41:00Z"),
                self.thread(False, "2026-10-16T21:43:00Z")]))}))
        status = self.request("list", full=True)["result"][0]["prStatus"]
        # From the first failure and the first of the unresolved threads'
        # last comments: a newer one leaves those overdue.
        self.assertEqual({key: status[key] for key in ("failedAt", "mergeable", "requested", "threads", "threadAt")},
                         dict(failedAt="2026-10-16T21:40:00Z", mergeable="MERGEABLE",
                              requested=["copilot-pull-request-reviewer", "core", "someone"],
                              threads=2, threadAt="2026-10-16T21:41:00Z"))
        query = self.gh_calls()[-1]
        self.assertEqual(query[:5] + query[6:], ["api", "graphql", "--hostname", "github.com", "-f",
                                                 "-f", "owner=octo", "-f", "name=repo"])
        self.assertIn("pr7: pullRequest(number: 7)", query[5])
        # A failure or thread without a time has none to wait from.
        listed = json.loads((self.gh_dir / "list.json").read_text())
        listed[0]["statusCheckRollup"].append(dict(__typename="StatusContext", state="FAILURE"))
        (self.gh_dir / "list.json").write_text(json.dumps(listed))
        reviews = json.loads((self.gh_dir / "reviews.json").read_text())
        reviews["7"]["reviewThreads"]["nodes"].append(dict(isResolved=False, comments=dict(nodes=[])))
        reviews["7"]["reviewThreads"]["totalCount"] += 1
        (self.gh_dir / "reviews.json").write_text(json.dumps(reviews))
        status = self.request("list", full=True)["result"][0]["prStatus"]
        self.assertEqual((status["failedAt"], status["threads"], status["threadAt"]), (None, 3, None))
        # Nothing unresolved, nor too many threads to tell.
        (self.gh_dir / "reviews.json").write_text(json.dumps({"7": dict(
            mergeable="CONFLICTING", reviewRequests=dict(nodes=[]),
            reviewThreads=dict(totalCount=1, nodes=[self.thread(True, "2026-10-16T21:58:00Z")]))}))
        status = self.request("list", full=True)["result"][0]["prStatus"]
        self.assertEqual((status["mergeable"], status["requested"], status["threads"], status["threadAt"]),
                         ("CONFLICTING", [], 0, None))
        (self.gh_dir / "reviews.json").write_text(json.dumps({"7": dict(
            mergeable="UNKNOWN", reviewRequests=dict(nodes=[]),
            reviewThreads=dict(totalCount=101, nodes=[self.thread(True, "2026-10-16T21:58:00Z")] * 100))}))
        status = self.request("list", full=True)["result"][0]["prStatus"]
        self.assertEqual(status["mergeable"], "UNKNOWN")
        self.assertNotIn("threads", status)
        self.assertNotIn("threadAt", status)
        # A merged one is asked nothing more.
        calls = len(self.gh_calls())
        (self.gh_dir / "list.json").write_text(json.dumps([dict(number=7, url=url, state="MERGED", headRefOid=tip)]))
        status = self.request("list", full=True)["result"][0]["prStatus"]
        self.assertEqual(len(self.gh_calls()), calls + 1)
        self.assertEqual(set(status), {"state", "draft", "review", "checks", "head", "base"})

    def test_an_open_pull_request_names_its_checks_and_threads(self):
        self.github()
        task = self.create()
        tip = self.commit_in(task)
        self.push(task)
        url = "https://github.com/octo/repo/pull/7"
        (self.gh_dir / "list.json").write_text(json.dumps([dict(
            number=7, url=url, state="OPEN", headRefOid=tip,
            statusCheckRollup=[
                dict(__typename="CheckRun", name="lint", status="COMPLETED", conclusion="FAILURE"),
                dict(__typename="CheckRun", name="test (29.1)", status="COMPLETED", conclusion="SUCCESS"),
                dict(__typename="CheckRun", name="test (30.1)", status="IN_PROGRESS", conclusion=""),
                dict(__typename="StatusContext", context="ci/docs", state="ERROR"),
                # Unnamed, it is counted only.
                dict(__typename="CheckRun", status="COMPLETED", conclusion="FAILURE"),
                # A name two workflows share goes with its workflow's.
                dict(__typename="CheckRun", name="build", workflowName="CI", status="COMPLETED",
                     conclusion="FAILURE"),
                dict(__typename="CheckRun", name="build", workflowName="Release", status="COMPLETED",
                     conclusion="SUCCESS")])]))

        def thread(resolved, path, **fields):
            return dict(isResolved=resolved, path=path, comments=dict(nodes=[dict(createdAt="2026-10-16T21:41:00Z")]),
                        **fields)

        copilot = dict(nodes=[dict(author=dict(login="copilot-pull-request-reviewer"),
                                   bodyText="\n  The total skips the last row.\nSuggested change: ...")])
        (self.gh_dir / "reviews.json").write_text(json.dumps({"7": dict(
            mergeable="MERGEABLE", reviewRequests=dict(nodes=[]),
            reviewThreads=dict(totalCount=5, nodes=[
                thread(False, "report.py", line=12, diffSide="RIGHT", opening=copilot),
                thread(True, "ledger.py", line=3, diffSide="RIGHT", opening=copilot),
                # On a deleted line, its line is the old file's.
                thread(False, "ledger.py", line=40, diffSide="LEFT",
                       opening=dict(nodes=[dict(author=dict(login="octo"), bodyText="Why remove this?")])),
                # Its line changed since, or it is on the whole file.
                thread(False, "ledger.py", line=None, isOutdated=True,
                       opening=dict(nodes=[dict(author=None, bodyText="x" * 300)])),
                thread(False, "README.md", diffSide="RIGHT", opening=dict(nodes=[])),
                # Whatever else GitHub sends of how it starts.
                thread(False, "TODO.md", opening=dict(nodes=["?"]))]))}))
        status = self.request("list", full=True)["result"][0]["prStatus"]
        self.assertEqual((status["failingChecks"], status["pendingChecks"]),
                         (["lint", "ci/docs", "CI / build"], ["test (30.1)"]))
        self.assertEqual(status["checks"], dict(passing=2, failing=4, pending=1))
        self.assertEqual((status["threads"], status["mergeable"]), (5, "MERGEABLE"))
        self.assertEqual(status["openThreads"], [
            dict(path="README.md", author=None, text=""),
            dict(path="TODO.md", author=None, text=""),
            dict(path="ledger.py", author="octo", text="Why remove this?"),
            dict(path="ledger.py", author=None, text="x" * 200, outdated=True),
            dict(path="report.py", author="copilot-pull-request-reviewer", text="The total skips the last row.",
                 line=12)])
        query = self.gh_calls()[-1][5]
        self.assertIn("path line diffSide", query)
        self.assertIn("opening: comments(first: 1)", query)
        # Checks that all pass, and threads all resolved, have nothing to name.
        (self.gh_dir / "list.json").write_text(json.dumps([dict(
            number=7, url=url, state="OPEN", headRefOid=tip,
            statusCheckRollup=[dict(__typename="CheckRun", name="lint", status="COMPLETED", conclusion="SUCCESS")])]))
        (self.gh_dir / "reviews.json").write_text(json.dumps({"7": dict(
            mergeable="MERGEABLE", reviewRequests=dict(nodes=[]),
            reviewThreads=dict(totalCount=1, nodes=[thread(True, "report.py", line=12, diffSide="RIGHT")]))}))
        status = self.request("list", full=True)["result"][0]["prStatus"]
        for field in ("failingChecks", "pendingChecks", "openThreads"):
            self.assertNotIn(field, status)
        # Too many threads to tell which are open lists none.
        (self.gh_dir / "reviews.json").write_text(json.dumps({"7": dict(
            mergeable="MERGEABLE", reviewRequests=dict(nodes=[]),
            reviewThreads=dict(totalCount=101, nodes=[thread(False, "report.py", line=12, diffSide="RIGHT")] * 100))}))
        self.assertNotIn("openThreads", self.request("list", full=True)["result"][0]["prStatus"])
        # Many are listed only as far as the panel could show them.
        (self.gh_dir / "reviews.json").write_text(json.dumps({"7": dict(
            mergeable="MERGEABLE", reviewRequests=dict(nodes=[]),
            reviewThreads=dict(totalCount=30, nodes=[thread(False, "f%02d.py" % n) for n in range(30)]))}))
        status = self.request("list", full=True)["result"][0]["prStatus"]
        self.assertEqual((status["threads"], len(status["openThreads"])), (30, roost.THREADS_LISTED))

    def test_reviews_are_asked_once_for_each_repository(self):
        self.github()
        first, second = self.create(name="first"), self.create(name="second")
        tips = [self.commit_in(task, task["name"]) for task in (first, second)]
        for task in (first, second):
            self.push(task)
        url = "https://github.com/octo/repo/pull/%d"
        (self.gh_dir / "list.json").write_text(json.dumps([dict(number=7, url=url % 7, state="OPEN", headRefOid=tips[0]),
                                                           dict(number=8, url=url % 8, state="OPEN", headRefOid=tips[1])]))
        (self.gh_dir / "reviews.json").write_text(json.dumps({
            number: dict(mergeable="MERGEABLE", reviewRequests=dict(nodes=[]),
                         reviewThreads=dict(totalCount=0, nodes=[])) for number in ("7", "8")}))
        listed = {task["name"]: task for task in self.request("list", full=True)["result"]}
        self.assertEqual([listed[name]["prStatus"]["threads"] for name in ("first", "second")], [0, 0])
        queries = [call for call in self.gh_calls() if call[:2] == ["api", "graphql"]]
        self.assertEqual(len(queries), 1)
        self.assertIn("pr7: pullRequest(number: 7)", queries[0][5])
        self.assertIn("pr8: pullRequest(number: 8)", queries[0][5])
        # One whose URL isn't of a pull request is asked nothing.
        self.assertEqual(roost.pull_request_reviews([dict(number=9, url="https://example.com/9")],
                                                    time.monotonic() + 5), {})
        self.assertEqual(len([call for call in self.gh_calls() if call[:2] == ["api", "graphql"]]), 1)
        # Past the deadline, GitHub is not asked about reviews, and what
        # its pull request lists said still shows.
        with patch.object(roost, "PULL_REQUEST_DEADLINE", 2.5):
            (self.gh_dir / "slow").write_text("1.8")
            listed = self.request("list", full=True)["result"]
        (self.gh_dir / "slow").unlink()
        self.assertEqual(len([call for call in self.gh_calls() if call[:2] == ["api", "graphql"]]), 1)
        for task in listed:
            self.assertEqual(task["prStatus"]["state"], "OPEN")
            self.assertNotIn("threads", task["prStatus"])

    def test_an_open_pull_request_says_how_many_commits_it_lacks(self):
        self.github()
        task = self.create()
        tip = self.commit_in(task)
        self.push(task)
        url = "https://github.com/octo/repo/pull/7"
        listed = self.gh_dir / "list.json"
        listed.write_text(json.dumps([dict(number=7, url=url, state="OPEN", headRefOid=tip)]))
        self.assertEqual(self.request("list", full=True)["result"][0]["unpushed"], 0)
        # Committed since, as in Magit: measuring the task says so, asking GitHub nothing.
        self.commit_in(task, "two")
        self.commit_in(task, "three")
        calls = len(self.gh_calls())
        self.assertEqual(self.request("list", full=[task["id"]])["result"][0]["unpushed"], 2)
        self.assertEqual(len(self.gh_calls()), calls)
        self.assertEqual(self.request("list", full=True)["result"][0]["unpushed"], 2)
        self.assertNotIn("unpushed", self.request("list")["result"][0])
        # A commit made on GitHub, fetched here, which the branch lacks.
        wt = Path(task["worktree"])
        suggested = self.git("commit-tree", "HEAD^{tree}", "-p", "HEAD", "-m", "Apply suggestion", cwd=wt)
        listed.write_text(json.dumps([dict(number=7, url=url, state="OPEN", headRefOid=suggested)]))
        self.assertEqual(self.request("list", full=True)["result"][0]["unpushed"], 0)
        # One not fetched, or not after the branch's tip: it can't tell.
        listed.write_text(json.dumps([dict(number=7, url=url, state="OPEN", headRefOid="f" * 40)]))
        self.assertIsNone(self.request("list", full=True)["result"][0]["unpushed"])
        # Nor while its agent has the worktree on another branch, whose
        # commits it would miss.
        listed.write_text(json.dumps([dict(number=7, url=url, state="OPEN", headRefOid=suggested)]))
        self.git("checkout", "-q", "-b", "side", cwd=wt)
        self.commit_in(task, "aside")
        self.assertIsNone(self.request("list", full=True)["result"][0]["unpushed"])
        self.assertIsNone(self.request("list", full=[task["id"]])["result"][0]["unpushed"])
        # With its branch gone too, it says it can't tell, rather than nothing.
        tip = self.git("rev-parse", task["branch"])
        self.git("branch", "-D", task["branch"])
        measured = self.request("list", full=[task["id"]])["result"][0]
        self.assertIn("unpushed", measured)
        self.assertIsNone(measured["unpushed"])
        self.git("branch", task["branch"], tip)
        self.git("checkout", "-q", task["branch"], cwd=wt)
        # Nor is it said of one that is no longer open.
        listed.write_text(json.dumps([dict(number=7, url=url, state="CLOSED", headRefOid="f" * 40)]))
        self.assertNotIn("unpushed", self.request("list", full=True)["result"][0])

    def test_retire_accepts_a_squash_merged_pull_request_and_deletes_the_remote_branch(self):
        self.github()
        task = self.create()
        tip = self.commit_in(task)
        self.assertTrue(self.request("pr", id=task["id"], title="Squash")["ok"])
        self.git("merge", "--squash", task["branch"])
        self.git("commit", "-qm", "Squash (#7)")
        listed = self.gh_dir / "list.json"
        # The task committed again after the merge: its branch must be kept.
        listed.write_text(json.dumps([dict(number=7, state="MERGED", headRefOid="0" * 40)]))
        reply = self.request("retire", id=task["id"])
        self.assertIn("unmerged commits", reply["error"])
        self.assertTrue(Path(task["worktree"]).exists())
        listed.write_text(json.dumps([dict(number=7, state="OPEN", headRefOid=tip)]))
        self.assertFalse(self.request("retire", id=task["id"])["ok"])
        listed.write_text(json.dumps([dict(number=7, state="MERGED", headRefOid=tip)]))
        # gh is asked once, with the registry lock released; retire never calls it.
        observed = []
        original = roost.gh
        def probe(*args, **kwargs):
            import fcntl
            with (self.state / "registry.lock").open("a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)  # Raises if held.
                observed.append(args[1:3])
            return original(*args, **kwargs)
        with patch.object(roost, "gh", probe):
            reply = self.request("retire", id=task["id"], mergedHead=tip)
        self.assertEqual(observed, [("pr", "list")])
        self.assertTrue(reply["ok"], reply)
        self.assertNotIn("remoteCleanup", reply["result"])
        self.assertFalse(Path(task["worktree"]).exists())
        self.assertEqual(self.git("branch", "--list", task["branch"]), "")
        self.assertEqual(self.git("branch", "--list", task["branch"], cwd=self.origin), "")

    def test_retire_tolerates_a_remote_branch_that_is_already_gone(self):
        self.github()
        task = self.create()
        tip = self.commit_in(task)
        self.assertTrue(self.request("pr", id=task["id"], title="Squash")["ok"])
        self.git("branch", "-D", task["branch"], cwd=self.origin)
        self.git("merge", "--squash", task["branch"])
        self.git("commit", "-qm", "Squash (#7)")
        (self.gh_dir / "list.json").write_text(json.dumps([dict(number=7, state="MERGED", headRefOid=tip)]))
        self.assertTrue(self.request("retire", id=task["id"])["ok"])

    def test_retire_leaves_the_remote_branch_of_a_pull_request_still_open(self):
        # Merged into one branch and open for another: deleting it would close that one.
        self.github()
        url = "https://github.com/octo/repo/pull/%d"
        (self.gh_dir / "reviews.json").write_text("{}")
        # Whether or not a poll saw it open: `x` may come first.
        for polled in (True, False):
            with self.subTest(polled=polled):
                task = self.create(name="open-%s" % polled)
                tip = self.commit_in(task)
                self.push(task)
                (self.gh_dir / "list.json").write_text(json.dumps([
                    dict(number=11, url=url % 11, state="OPEN", headRefOid=tip, baseRefName="main"),
                    dict(number=10, url=url % 10, state="MERGED", headRefOid=tip, baseRefName="release")]))
                if polled:
                    self.assertIs(self.request("list", full=True)["result"][0]["landed"], True)
                self.assertTrue(self.request("retire", id=task["id"])["ok"])
                self.assertEqual(self.git("branch", "--list", task["branch"]), "")
                self.assertEqual(self.git("rev-parse", "refs/heads/" + task["branch"], cwd=self.origin), tip)

    def test_retire_leaves_a_remote_branch_with_commits_pushed_since_the_merge(self):
        self.github()
        task = self.create()
        tip = self.commit_in(task)
        self.assertTrue(self.request("pr", id=task["id"], title="Squash")["ok"])
        # From another clone, after the merge, so this one never fetched it.
        other = self.root / "other"
        self.git("clone", "-q", "-b", task["branch"], str(self.origin), str(other))
        (other / "later").write_text("later\n")
        self.git("add", ".", cwd=other)
        self.git("-c", "user.name=Other", "-c", "user.email=other@example.invalid", "commit", "-qm", "Later", cwd=other)
        self.git("push", "-q", "origin", task["branch"], cwd=other)
        later = self.git("rev-parse", "HEAD", cwd=other)
        self.git("merge", "--squash", task["branch"])
        self.git("commit", "-qm", "Squash (#7)")
        (self.gh_dir / "list.json").write_text(json.dumps([dict(number=7, state="MERGED", headRefOid=tip)]))
        self.assertTrue(self.request("retire", id=task["id"])["ok"])
        self.assertEqual(self.git("branch", "--list", task["branch"]), "")
        self.assertEqual(self.git("rev-parse", "refs/heads/" + task["branch"], cwd=self.origin), later)

    def push(self, task):
        self.git("push", "-q", "-u", "origin", task["branch"], cwd=Path(task["worktree"]))

    def listing(self, *prs):
        """What gh lists, each of PRS (NUMBER, STATE, HEAD), newest first."""
        (self.gh_dir / "list.json").write_text(json.dumps(
            [dict(number=number, url="https://github.com/octo/repo/pull/%d" % number, state=state, headRefOid=head)
             for number, state, head in prs]))

    def listed(self, **args):
        reply = self.request("list", **args)
        self.assertTrue(reply["ok"], reply)
        return reply["result"][0]

    def forge_clone(self, name, branch):
        clone = self.root / name
        self.git("clone", "-q", "-b", branch, str(self.origin), str(clone))
        self.git("config", "user.name", "GitHub", cwd=clone)
        self.git("config", "user.email", "noreply@example.invalid", cwd=clone)
        return clone

    def commit_on_forge(self, task):
        """A commit on the task's branch in origin, as GitHub's Update branch
        button or an applied suggestion makes: not here."""
        clone = self.forge_clone("on-the-forge", task["branch"])
        (clone / "suggested").write_text("from the forge\n")
        self.git("add", ".", cwd=clone)
        self.git("commit", "-qm", "Apply suggestion", cwd=clone)
        self.git("push", "-q", "origin", task["branch"], cwd=clone)
        return self.git("rev-parse", "HEAD", cwd=clone)

    def squash_on_forge(self, task, head):
        """HEAD, in origin, squashed into origin's main."""
        clone = self.forge_clone("merging", "main")
        self.git("fetch", "-q", "origin", task["branch"], cwd=clone)
        self.git("merge", "-q", "--squash", head, cwd=clone)
        self.git("commit", "-qm", "Squashed on the forge (#9)", cwd=clone)
        self.git("push", "-q", "origin", "main", cwd=clone)

    def open_then_commit_on_forge(self):
        """A task whose pull request #9, known to Roost, has a commit made on
        the forge that isn't here. The task, the branch's tip and that commit."""
        self.github()
        task = self.create()
        tip = self.commit_in(task)
        self.push(task)
        self.listing((9, "OPEN", tip))
        self.listed(full=True)
        return task, tip, self.commit_on_forge(task)

    def fetches(self):
        """A stand-in for `remote_git`, and the list it adds each fetch's commit to."""
        original, fetched = roost.remote_git, []

        def fetching(repo, *args, **kwargs):
            if args[0] == "fetch":
                fetched.append(args[-1])
            return original(repo, *args, **kwargs)
        return fetching, fetched

    def merged_with_a_commit_made_on_the_forge_is_merged(self, task, tip, forge):
        self.listing((9, "MERGED", forge))
        listed = self.listed(full=True)
        self.assertEqual((listed["pr"]["state"], listed["pr"]["mergedHead"]), ("MERGED", forge))
        self.assertIs(listed["landed"], True)
        # Then what was recorded stands, with nothing asked.
        (self.gh_dir / "list.json").unlink()
        self.assertIs(self.listed(full=[task["id"]])["landed"], True)
        self.assertTrue(self.request("stop", id=task["id"])["ok"])
        self.assertTrue(self.request("retire", id=task["id"])["ok"])

    def test_a_pull_request_merged_with_a_commit_made_on_the_forge_is_merged(self):
        task, tip, forge = self.open_then_commit_on_forge()
        self.squash_on_forge(task, forge)
        self.merged_with_a_commit_made_on_the_forge_is_merged(task, tip, forge)

    def test_so_is_one_whose_branch_the_forge_deleted_on_merging_it(self):
        task, tip, forge = self.open_then_commit_on_forge()
        self.squash_on_forge(task, forge)
        # GitHub keeps the commit under the pull request's own ref.
        self.git("update-ref", "refs/pull/9/head", forge, cwd=self.origin)
        self.git("update-ref", "-d", "refs/heads/" + task["branch"], cwd=self.origin)
        self.merged_with_a_commit_made_on_the_forge_is_merged(task, tip, forge)

    def test_a_merge_found_before_its_head_came_stays_the_same_merge(self):
        # Emacs reports each merge once, by its head: `roost--pr-merges`.
        task, tip, forge = self.open_then_commit_on_forge()
        self.squash_on_forge(task, forge)
        self.listing((9, "MERGED", forge))
        with patch.object(roost, "PULL_REQUEST_DEADLINE", 3):
            short = self.listed(full=True)["pr"]
        self.assertEqual((short["head"], short.get("mergedHead")), (forge, None))
        pr = self.listed(full=True)["pr"]
        self.assertEqual((pr["head"], pr["mergedHead"]), (forge, forge))

    def test_retiring_fetches_what_merged_when_no_poll_has(self):
        task, tip, forge = self.open_then_commit_on_forge()
        self.squash_on_forge(task, forge)
        self.listing((9, "MERGED", forge))
        self.assertTrue(self.request("stop", id=task["id"])["ok"])
        retired = self.request("retire", id=task["id"])
        self.assertTrue(retired["ok"], retired)

    def test_retiring_tries_again_for_a_head_a_poll_gave_up_on(self):
        task, tip, forge = self.open_then_commit_on_forge()
        self.squash_on_forge(task, forge)
        self.listing((9, "MERGED", forge))
        with patch.object(roost, "fetch_head", lambda *args: False):
            listed = self.listed(full=True)
        self.assertEqual((listed["pr"]["unfetched"], listed["landed"]), (forge, False))
        self.assertTrue(self.request("stop", id=task["id"])["ok"])
        retired = self.request("retire", id=task["id"])
        self.assertTrue(retired["ok"], retired)

    def test_a_fetch_out_of_time_says_nothing_of_the_head(self):
        task, tip, forge = self.open_then_commit_on_forge()
        self.listing((9, "OPEN", forge))
        original = roost.remote_git

        def too_slow(repo, *args, **kwargs):
            if args[0] == "fetch":
                raise roost.RoostError("git fetch timed out after 15 seconds")
            return original(repo, *args, **kwargs)

        with patch.object(roost, "remote_git", too_slow):
            self.assertNotIn("unfetched", self.listed(full=True)["pr"])
        self.assertEqual(self.listed(full=True)["unpushed"], 0)

    def test_retiring_deletes_the_branch_at_what_merged(self):
        task, tip, forge = self.open_then_commit_on_forge()
        self.squash_on_forge(task, forge)
        self.listing((9, "MERGED", forge))
        self.listed(full=True)
        self.assertTrue(self.request("stop", id=task["id"])["ok"])
        self.assertTrue(self.request("retire", id=task["id"])["ok"])
        self.assertEqual(self.git("for-each-ref", "refs/heads/" + task["branch"], cwd=self.origin), "")

    def test_retiring_leaves_a_branch_with_commits_after_what_merged(self):
        task, tip, forge = self.open_then_commit_on_forge()
        self.squash_on_forge(task, forge)
        self.listing((9, "MERGED", forge))
        self.listed(full=True)
        clone = self.root / "on-the-forge"
        (clone / "later").write_text("in no pull request\n")
        self.git("add", ".", cwd=clone)
        self.git("commit", "-qm", "Later", cwd=clone)
        self.git("push", "-q", "origin", task["branch"], cwd=clone)
        later = self.git("rev-parse", "HEAD", cwd=clone)
        self.assertTrue(self.request("stop", id=task["id"])["ok"])
        self.assertTrue(self.request("retire", id=task["id"])["ok"])
        self.assertEqual(self.git("rev-parse", "refs/heads/" + task["branch"], cwd=self.origin), later)

    def test_commits_after_a_merge_never_count_as_merged(self):
        # Retiring deletes on this word. A commit made on the forge and one
        # made here after it leave the tip outside what merged.
        task, tip, forge = self.open_then_commit_on_forge()
        since = self.commit_in(task, "since")
        self.squash_on_forge(task, forge)
        self.listing((9, "MERGED", forge))
        listed = self.listed(full=True)
        self.assertTrue(roost.is_ancestor(str(self.repo), tip, forge))
        self.assertIs(listed["landed"], False)
        self.assertNotIn("mergedHead", listed["pr"])
        self.assertTrue(self.request("stop", id=task["id"])["ok"])
        refused = self.request("retire", id=task["id"])
        self.assertIn("unmerged commits", refused["error"])
        self.assertEqual(self.git("rev-parse", task["branch"]), since)

    def test_a_merge_at_an_older_head_leaves_commits_since_unmerged(self):
        self.github()
        task = self.create()
        tip = self.commit_in(task)
        self.push(task)
        self.commit_in(task, "since")
        self.listing((9, "MERGED", tip))
        self.assertIs(self.listed(full=True)["landed"], False)
        self.assertTrue(self.request("stop", id=task["id"])["ok"])
        self.assertIn("unmerged commits", self.request("retire", id=task["id"])["error"])

    def test_an_open_pull_request_with_a_commit_made_on_the_forge_has_the_branchs_commits(self):
        task, tip, forge = self.open_then_commit_on_forge()
        self.listing((9, "OPEN", forge))
        listed = self.listed(full=True)
        self.assertEqual((listed["pr"]["head"], listed["unpushed"]), (forge, 0))
        # A commit here it lacks is one it lacks, as ever: nothing compares them.
        self.commit_in(task, "more")
        self.assertIsNone(self.listed(full=[task["id"]])["unpushed"])

    def test_a_head_that_isnt_on_the_remote_is_fetched_once(self):
        # As one on a fork's branch may not be.
        self.github()
        task = self.create()
        tip = self.commit_in(task)
        self.push(task)
        self.listing((9, "OPEN", tip))
        self.listed(full=True)
        fetching, fetched = self.fetches()
        heads = ("f" * 40, "e" * 40)
        with patch.object(roost, "remote_git", fetching):
            self.listing((9, "OPEN", heads[0]))
            for _ in range(3):
                listed = self.listed(full=True)
                self.assertIsNone(listed["unpushed"])
            self.assertEqual(fetched, [heads[0]])
            self.assertEqual(roost.Store(str(self.state)).read(task["id"])["pr"]["unfetched"], heads[0])
            # Another head is asked for in its turn.
            self.listing((9, "OPEN", heads[1]))
            self.listed(full=True)
            self.listed(full=True)
            self.assertEqual(fetched, list(heads))

    def test_a_head_here_is_not_fetched(self):
        self.github()
        task = self.create()
        tip = self.commit_in(task)
        self.push(task)
        self.commit_in(task, "more")
        self.listing((9, "OPEN", tip))
        fetching, fetched = self.fetches()
        with patch.object(roost, "remote_git", fetching):
            self.assertEqual(self.listed(full=True)["unpushed"], 1)
        self.assertEqual(fetched, [])

    def test_a_poll_short_of_time_leaves_a_head_for_the_next(self):
        task, tip, forge = self.open_then_commit_on_forge()
        self.listing((9, "OPEN", forge))
        fetching, fetched = self.fetches()
        with patch.object(roost, "remote_git", fetching), patch.object(roost, "PULL_REQUEST_DEADLINE", 3):
            self.assertIsNone(self.listed(full=True)["unpushed"])
        self.assertEqual(fetched, [])
        self.assertNotIn("unfetched", self.listed()["pr"])
        self.assertEqual(self.listed(full=True)["unpushed"], 0)

    def test_fetching_a_head_takes_no_lock_changes_no_ref_and_leaves_fetch_head(self):
        task, tip, forge = self.open_then_commit_on_forge()
        self.listing((9, "OPEN", forge))
        fetch_head = self.repo / ".git" / "FETCH_HEAD"
        fetch_head.write_text("What a `git pull` under way will read\n")
        refs = self.git("for-each-ref")
        original, free = roost.remote_git, []

        def probe(repo, *args, **kwargs):
            with (self.state / "registry.lock").open("a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)  # Raises if held.
                free.append(str(repo))
            return original(repo, *args, **kwargs)

        with patch.object(roost, "remote_git", probe):
            self.assertEqual(self.listed(full=True)["unpushed"], 0)
        # In the primary checkout, whose config a sandbox keeps its agent out of.
        self.assertEqual(free, [task["repo"]])
        self.assertEqual(fetch_head.read_text(), "What a `git pull` under way will read\n")
        self.assertEqual(self.git("for-each-ref"), refs)

    def test_a_git_too_old_to_fetch_quietly_fetches_nothing(self):
        task, tip, forge = self.open_then_commit_on_forge()
        self.listing((9, "OPEN", forge))
        fetching, fetched = self.fetches()
        with patch.object(roost, "remote_git", fetching), patch.object(roost, "fetches_quietly", lambda: False):
            self.assertIsNone(self.listed(full=True)["unpushed"])
        self.assertEqual(fetched, [])

    def main_moves_on_origin(self, name="other"):
        (self.repo / name).write_text("other\n")
        self.git("add", ".")
        self.git("commit", "-qm", "other")
        self.git("push", "-q", "origin", "main")

    def test_an_agents_pull_request_after_git_pull_rebase_is_followed(self):
        self.github()
        task = self.create()
        wt = Path(task["worktree"])
        self.commit_in(task)
        self.main_moves_on_origin()
        self.git("pull", "-q", "--rebase", "origin", "main", cwd=wt)
        head = self.git("rev-parse", "HEAD", cwd=wt)
        self.push(task)
        self.listing((9, "OPEN", head))
        self.assertEqual(self.listed(full=True)["pr"]["number"], 9)
        # And its merge, as a squash.
        self.squash_on_forge(task, head)
        self.listing((9, "MERGED", head))
        self.assertIs(self.listed(full=True)["landed"], True)
        self.assertTrue(self.request("stop", id=task["id"])["ok"])
        self.assertTrue(self.request("retire", id=task["id"])["ok"])

    def test_an_agents_pull_request_after_git_rebase_is_followed(self):
        self.github()
        task = self.create()
        wt = Path(task["worktree"])
        self.commit_in(task)
        self.main_moves_on_origin()
        self.git("fetch", "-q", "origin", cwd=wt)
        self.git("rebase", "-q", "origin/main", cwd=wt)
        head = self.git("rev-parse", "HEAD", cwd=wt)
        self.push(task)
        self.listing((9, "OPEN", head))
        self.assertEqual(self.listed(full=True)["pr"]["number"], 9)

    def fast_forwarded_from_an_agents_worktree(self, task):
        """The agent's work comes to the task's branch as a fast-forward, as
        the next step's merge in Magit does for a task with no commits of its own."""
        wt = Path(task["worktree"])
        own = self.root / "agents-own"
        self.git("worktree", "add", "-q", "-b", "agents-own", str(own), cwd=wt)
        (own / "work").write_text("work\n")
        self.git("add", ".", cwd=own)
        self.git("commit", "-qm", "work", cwd=own)
        self.git("merge", "-q", "--ff-only", "agents-own", cwd=wt)
        return self.git("rev-parse", "HEAD", cwd=wt)

    def test_an_agents_pull_request_of_work_fast_forwarded_in_is_followed(self):
        self.github()
        task = self.create()
        head = self.fast_forwarded_from_an_agents_worktree(task)
        self.push(task)
        self.listing((9, "OPEN", head))
        self.assertEqual(self.listed(full=True)["pr"]["number"], 9)

    def test_work_fast_forwarded_in_then_merged_into_main_has_landed(self):
        task = self.create()
        head = self.fast_forwarded_from_an_agents_worktree(task)
        self.git("merge", "-q", "--no-ff", "-m", "Merge the task", head)
        self.assertIs(self.listed(full=True)["landed"], True)

    def test_commits_an_update_brought_in_are_still_not_the_tasks(self):
        # What `own_commits` is for: main's, fast-forwarded in, by any name.
        self.github()
        self.git("remote", "add", "upstream", str(self.origin))
        for name in ("main", "origin/main", "refs/heads/main", "upstream/main", "origin/main~0", "FETCH_HEAD"):
            with self.subTest(name=name):
                task = self.create(name="task " + name)
                wt = Path(task["worktree"])
                self.main_moves_on_origin("other " + name.replace("/", " "))
                self.git("fetch", "-q", "origin", cwd=wt)
                self.git("fetch", "-q", "upstream", "main", cwd=wt)
                self.git("merge", "-q", "--ff-only", name, cwd=wt)
                head = self.git("rev-parse", "HEAD", cwd=wt)
                self.push(task)
                self.listing((9, "MERGED", head))
                listed = next(entry for entry in self.request("list", full=True)["result"]
                              if entry["id"] == task["id"])
                self.assertNotIn("pr", listed)
                self.assertIs(listed["landed"], False)

    def test_an_update_from_an_integration_branch_with_a_slash_is_still_not_the_tasks(self):
        self.git("checkout", "-q", "-b", "release/1.0")
        task = self.create()
        (self.repo / "other").write_text("other\n")
        self.git("add", ".")
        self.git("commit", "-qm", "other")
        self.git("merge", "-q", "--ff-only", "release/1.0", cwd=Path(task["worktree"]))
        self.assertIs(self.listed(full=True)["landed"], False)

    def test_work_fast_forwarded_from_a_branch_named_like_the_integration_branch_is_the_tasks(self):
        # agent/main is a branch of yours, and no remote's main.
        task = self.create()
        wt = Path(task["worktree"])
        self.git("switch", "-q", "-c", "agent/main", cwd=wt)
        (wt / "work").write_text("work\n")
        self.git("add", ".", cwd=wt)
        self.git("commit", "-qm", "Work", cwd=wt)
        self.git("switch", "-q", task["branch"], cwd=wt)
        self.git("merge", "-q", "--ff-only", "agent/main", cwd=wt)
        self.assertTrue(roost.committed_on(roost.Store(str(self.state)).read(task["id"])))

    def test_a_head_two_projects_ask_for_is_fetched_for_each(self):
        task, tip, forge = self.open_then_commit_on_forge()
        # Another project, whose origin hasn't that commit.
        other = self.root / "other project"
        self.git("clone", "-q", str(self.repo), str(other))
        self.git("config", "user.name", "Roost Test", cwd=other)
        self.git("config", "user.email", "roost@example.invalid", cwd=other)
        bare = self.root / "other origin.git"
        self.git("clone", "-q", "--bare", str(other), str(bare))
        self.git("remote", "set-url", "origin", str(bare), cwd=other)
        theirs = self.create(directory=str(other), name="theirs")
        self.commit_in(theirs)
        store = roost.Store(str(self.state))
        record = store.read(theirs["id"])
        record["pr"] = dict(number=9, url="u", state="OPEN", head=tip)
        store.save(record)
        self.listing((9, "OPEN", forge))
        listed = {entry["id"]: entry for entry in self.request("list", full=True)["result"]}
        self.assertEqual(listed[task["id"]]["unpushed"], 0)
        self.assertNotIn("unfetched", listed[task["id"]]["pr"])
        self.assertEqual(listed[theirs["id"]]["pr"]["unfetched"], forge)

    def test_commits_of_origins_main_alone_are_still_not_the_tasks(self):
        # A local main behind origin's can't say an update brought them in.
        self.github()
        task = self.create()
        wt = Path(task["worktree"])
        clone = self.forge_clone("elsewhere", "main")
        (clone / "theirs").write_text("theirs\n")
        self.git("add", ".", cwd=clone)
        self.git("commit", "-qm", "Theirs", cwd=clone)
        self.git("push", "-q", "origin", "main", cwd=clone)
        self.git("fetch", "-q", "origin", cwd=wt)
        self.git("merge", "-q", "--ff-only", "origin/main", cwd=wt)
        head = self.git("rev-parse", "HEAD", cwd=wt)
        self.push(task)
        self.listing((9, "MERGED", head))
        self.assertNotIn("pr", self.listed(full=True))

    def test_p_opens_another_after_a_closed_pull_request(self):
        self.github()
        task = self.create()
        tip = self.commit_in(task)
        self.push(task)
        self.listing((5, "CLOSED", tip))
        self.assertEqual(self.listed(full=True)["pr"]["state"], "CLOSED")
        reply = self.request("pr", id=task["id"], title="Try again", body="")
        self.assertTrue(reply["ok"], reply)
        self.assertEqual([call[:2] for call in self.gh_calls() if call[:2] == ["pr", "create"]], [["pr", "create"]])
        self.assertNotIn("pushed", reply["result"])
        self.assertEqual(reply["result"]["pr"], dict(number=7, url="https://github.com/octo/repo/pull/7"))

    def test_p_opens_another_for_commits_after_a_merge(self):
        self.github()
        task = self.create()
        tip = self.commit_in(task)
        self.push(task)
        self.listing((5, "MERGED", tip))
        self.listed(full=True)
        since = self.commit_in(task, "since")
        self.assertIs(self.listed(full=True)["landed"], False)
        reply = self.request("pr", id=task["id"], title="And the rest", body="")
        self.assertTrue(reply["ok"], reply)
        self.assertEqual(reply["result"]["pr"]["number"], 7)
        self.assertEqual(self.git("rev-parse", "refs/heads/" + task["branch"], cwd=self.origin), since)

    def test_a_title_for_a_task_with_a_pull_request_open_pushes_and_says_so(self):
        # A draft written as its agent opened one: Emacs keeps the draft.
        self.github()
        task = self.create()
        tip = self.commit_in(task)
        self.push(task)
        self.listing((9, "OPEN", tip))
        self.listed(full=True)
        reply = self.request("pr", id=task["id"], title="Mine", body="")
        self.assertEqual(reply["result"]["pushed"], 0)
        self.assertEqual([call for call in self.gh_calls() if call[:2] == ["pr", "create"]], [])

    def test_a_title_for_a_task_whose_agent_opened_one_pushes_and_says_so(self):
        # Before any poll has recorded it.
        self.github()
        task = self.create()
        tip = self.commit_in(task)
        self.listing((9, "OPEN", tip))
        reply = self.request("pr", id=task["id"], title="Mine", body="")["result"]
        self.assertIn("pushed", reply)
        self.assertEqual(reply["pr"]["number"], 9)
        self.assertEqual([call for call in self.gh_calls() if call[:2] == ["pr", "create"]], [])

    def test_what_p_pushed_is_no_longer_unpushed(self):
        self.github()
        task = self.create()
        tip = self.commit_in(task)
        self.push(task)
        self.listing((9, "OPEN", tip))
        self.listed(full=True)
        new = self.commit_in(task, "more")
        self.assertEqual(self.listed(full=[task["id"]])["unpushed"], 1)
        reply = self.request("pr", id=task["id"])["result"]
        self.assertEqual((reply["pushed"], reply["unpushed"], reply["pr"]["head"]), (1, 0, new))
        # A measurement that asks GitHub nothing agrees, and GitHub says so next.
        self.assertEqual(self.listed(full=[task["id"]])["unpushed"], 0)
        self.listing((9, "OPEN", new))
        self.assertEqual(self.listed(full=True)["unpushed"], 0)

    def test_commits_committed_while_p_pushed_are_unpushed(self):
        self.github()
        task = self.create()
        tip = self.commit_in(task)
        self.push(task)
        self.listing((9, "OPEN", tip))
        self.listed(full=True)
        pushed = self.commit_in(task, "more")
        original = roost.push_pull_request

        def meanwhile(store, record):
            done = original(store, record)
            self.commit_in(task, "meanwhile")
            return done

        with patch.object(roost, "push_pull_request", meanwhile):
            reply = self.request("pr", id=task["id"])["result"]
        self.assertEqual((reply["unpushed"], reply["pr"]["head"]), (1, pushed))

    def test_a_commit_as_p_pushes_stays_unpushed(self):
        # After Git was told what to push, and before it reads the branch.
        self.github()
        task = self.create()
        tip = self.commit_in(task)
        self.git("push", "-q", "origin", task["branch"], cwd=Path(task["worktree"]))
        self.listing((9, "OPEN", tip))
        record = roost.Store(str(self.state)).read(task["id"])
        record["pr"] = dict(number=9, url="u", state="OPEN", head=tip)
        roost.Store(str(self.state)).save(record)
        pushed = self.commit_in(task, "more")
        original = roost.remote_git

        def meanwhile(repo, *args, **kwargs):
            if args[0] == "push":
                self.commit_in(task, "meanwhile")
            return original(repo, *args, **kwargs)

        with patch.object(roost, "remote_git", meanwhile):
            reply = self.request("pr", id=task["id"])["result"]
        self.assertEqual((reply["pushed"], reply["unpushed"], reply["pr"]["head"]), (1, 1, pushed))
        self.assertEqual(self.git("rev-parse", "refs/heads/" + task["branch"], cwd=self.origin), pushed)
        # And the branch still follows origin's, as `pushed` goes by.
        self.assertEqual(self.git("config", "branch.%s.remote" % task["branch"]), "origin")

    def test_two_ps_leave_the_later_head(self):
        self.github()
        task = self.create()
        tip = self.commit_in(task)
        self.push(task)
        self.listing((9, "OPEN", tip))
        self.listed(full=True)
        first = self.commit_in(task, "first")
        original, later = roost.push_pull_request, []

        def overtaken(store, record):
            done = original(store, record)
            if not later:
                later.append(self.commit_in(task, "second"))
                self.assertEqual(self.request("pr", id=task["id"])["result"]["pushed"], 1)
            return done

        with patch.object(roost, "push_pull_request", overtaken):
            reply = self.request("pr", id=task["id"])["result"]
        self.assertNotEqual(first, later[0])
        self.assertEqual((reply["pr"]["head"], reply["unpushed"]), (later[0], 0))

    def test_a_push_to_a_pull_request_merged_meanwhile_doesnt_say_the_push_merged(self):
        # P in another Emacs, which has it open still: the record's head is
        # where it merged, and moved on it would say the new commit had.
        self.github()
        task = self.create()
        tip = self.commit_in(task)
        self.push(task)
        self.listing((9, "MERGED", tip))
        self.listed(full=True)
        since = self.commit_in(task, "since")
        reply = self.request("pr", id=task["id"])
        self.assertEqual(reply["result"]["pushed"], 1)
        self.assertEqual(reply["result"]["pr"]["head"], tip)
        self.assertIs(self.listed(full=[task["id"]])["landed"], False)
        self.assertTrue(self.request("stop", id=task["id"])["ok"])
        self.assertIn("unmerged commits", self.request("retire", id=task["id"])["error"])
        self.assertEqual(self.git("rev-parse", task["branch"]), since)

    def test_github_says_what_else_holds_a_pull_request_up(self):
        self.github()
        task = self.create()
        tip = self.commit_in(task)
        self.push(task)
        self.listing((9, "OPEN", tip))
        review = dict(mergeable="MERGEABLE", reviewRequests=dict(nodes=[]),
                      reviewThreads=dict(totalCount=0, nodes=[]))
        reviews = self.gh_dir / "reviews.json"
        reviews.write_text(json.dumps({"9": dict(review, mergeStateStatus="BLOCKED")}))
        self.assertEqual(self.listed(full=True)["prStatus"]["mergeState"], "BLOCKED")
        self.assertIn("mergeStateStatus", next(arg for arg in self.gh_calls()[-1] if arg.startswith("query=")))
        # A server without it: as before.
        reviews.write_text(json.dumps({"9": review}))
        status = self.listed(full=True)["prStatus"]
        self.assertEqual(status["mergeable"], "MERGEABLE")
        self.assertNotIn("mergeState", status)
    def test_a_status_says_when_github_didnt_answer_about_reviews(self):
        # `gh pr list` got through and `gh api graphql` didn't, as for a 502:
        # nothing told that from a pull request with nothing to say.
        self.github()
        task = self.create()
        tip = self.commit_in(task)
        self.push(task)
        (self.gh_dir / "list.json").write_text(json.dumps([dict(
            number=9, url="https://github.com/octo/repo/pull/9", state="OPEN", headRefOid=tip,
            statusCheckRollup=[])]))
        (self.gh_dir / "reviews.json").write_text(json.dumps({"9": dict(
            mergeable="MERGEABLE", reviewRequests=dict(nodes=[]), reviewThreads=dict(totalCount=0, nodes=[]))}))
        status = self.request("list", full=True)["result"][0]["prStatus"]
        self.assertEqual(status["mergeable"], "MERGEABLE")
        self.assertNotIn("reviewsFailed", status)
        (self.gh_dir / "reviews.json").unlink()
        status = self.request("list", full=True)["result"][0]["prStatus"]
        self.assertEqual(status["state"], "OPEN")
        self.assertNotIn("mergeable", status)
        self.assertIs(status["reviewsFailed"], True)

    def test_a_worktree_gone_says_it_no_longer_conflicts(self):
        # Left out, Emacs keeps what it last measured, and the task waits
        # on a conflict nobody can resolve.
        task = self.create()
        wt = Path(task["worktree"])
        (wt / "hello").write_text("task\n")
        self.git("commit", "-qam", "task", cwd=wt)
        (self.repo / "hello").write_text("main\n")
        self.git("commit", "-qam", "main")
        self.assertEqual(self.request("list", full=True)["result"][0]["conflicts"], ["hello"])
        self.assertTrue(self.request("stop", id=task["id"])["ok"])
        shutil.rmtree(wt)
        listed = self.request("list", full=True)["result"][0]
        self.assertIs(listed["worktreeMissing"], True)
        for field in ("conflicts", "merging", "sinceLooked", "worktreeHead", "size"):
            self.assertIn(field, listed)
            self.assertIsNone(listed[field])
        self.assertIs(listed["dirty"], False)
        self.assertEqual((listed["files"], listed["diff"]), ([], ""))

    def test_list_learns_the_pull_request_an_agent_opened(self):
        self.github()
        task = self.create()
        base = task["baseCommit"]
        store = roost.Store(str(self.state))
        # Not pushed yet: GitHub is not asked.
        tip = self.commit_in(task)
        self.request("list", full=True)
        self.assertEqual(self.gh_calls(), [])
        self.push(task)
        url = "https://github.com/octo/repo/pull/%d"
        (self.gh_dir / "list.json").write_text(json.dumps([
            # Another task's of the same name, merged before this one started.
            dict(number=2, url=url % 2, state="MERGED", headRefOid=base),
            # Someone else's branch of that name, with commits not here.
            dict(number=5, url=url % 5, state="CLOSED", headRefOid="f" * 40),
            dict(number=9, url=url % 9, state="OPEN", headRefOid=tip)]))
        listed = self.request("list", full=True)["result"][0]
        self.assertEqual(listed["pr"], dict(number=9, url=url % 9, state="OPEN", head=tip))
        self.assertEqual(listed["prStatus"]["state"], "OPEN")
        self.assertIs(listed["landed"], False)
        self.assertEqual(store.read(task["id"])["pr"], listed["pr"])
        # Background polls ask GitHub only when told to.
        calls = len(self.gh_calls())
        quiet = self.request("list")["result"][0]
        self.assertEqual(len(self.gh_calls()), calls)
        self.assertNotIn("landed", quiet)
        self.assertEqual(quiet["pr"]["number"], 9)
        # Merged on GitHub as a squash: Git alone can't tell.
        (self.gh_dir / "list.json").write_text(json.dumps([dict(number=9, url=url % 9, state="MERGED",
                                                                headRefOid=tip)]))
        polled = self.request("list", pullRequests=True)["result"][0]
        self.assertEqual(len(self.gh_calls()), calls + 1)
        self.assertEqual((polled["prStatus"]["state"], polled["landed"]), ("MERGED", True))
        # Measured with it, as one to retire must be.
        self.assertIs(polled["dirty"], False)
        self.assertEqual(store.read(task["id"])["pr"]["state"], "MERGED")
        # A commit after the merge is new work, and measuring it needs no GitHub.
        again = self.commit_in(task, "more")
        calls = len(self.gh_calls())
        self.assertIs(self.request("list", full=[task["id"]])["result"][0]["landed"], False)
        self.assertEqual(len(self.gh_calls()), calls)
        # Its second pull request shows, and its merge lands the task again.
        (self.gh_dir / "list.json").write_text(json.dumps([
            dict(number=11, url=url % 11, state="OPEN", headRefOid=again),
            dict(number=9, url=url % 9, state="MERGED", headRefOid=tip)]))
        listed = self.request("list", full=True)["result"][0]
        self.assertEqual((listed["pr"]["number"], listed["landed"]), (11, False))
        (self.gh_dir / "list.json").write_text(json.dumps([
            dict(number=12, url=url % 12, state="CLOSED", headRefOid=again),
            dict(number=11, url=url % 11, state="MERGED", headRefOid=again),
            dict(number=9, url=url % 9, state="MERGED", headRefOid=tip)]))
        listed = self.request("list", full=True)["result"][0]
        self.assertEqual((listed["pr"]["number"], listed["landed"]), (11, True))
        # Without gh, what was recorded stands.
        (self.gh_dir / "gh").unlink()
        with patch.object(roost, "agent_path", lambda inherited: str(self.gh_dir)):
            listed = self.request("list", full=True)["result"][0]
        self.assertEqual((listed["pr"]["number"], listed["landed"]), (11, True))
        self.assertNotIn("prStatus", listed)

    def test_a_lookup_leaves_a_pull_request_recorded_meanwhile(self):
        # Another Emacs, or P, recorded one while this lookup waited on GitHub.
        self.github()
        task = self.create()
        tip = self.commit_in(task)
        self.push(task)
        (self.gh_dir / "list.json").write_text(json.dumps([dict(number=9, state="OPEN", headRefOid=tip)]))
        store = roost.Store(str(self.state))
        newer = dict(number=10, url="https://github.com/octo/repo/pull/10", state="OPEN", head=tip)
        original = roost.task_pull_requests

        def meanwhile(*args, **kwargs):
            prs = original(*args, **kwargs)
            with store.locked():
                record = store.read(task["id"])
                record["pr"] = newer
                store.save(record)
            return prs

        with patch.object(roost, "task_pull_requests", meanwhile):
            listed = self.request("list", full=True)["result"][0]
        self.assertEqual(store.read(task["id"])["pr"], newer)
        self.assertEqual(listed["pr"], newer)
        self.assertNotIn("prStatus", listed)

    def test_a_lookup_that_found_what_was_recorded_still_leaves_a_newer_one(self):
        self.github()
        task = self.create()
        tip = self.commit_in(task)
        self.push(task)
        url = "https://github.com/octo/repo/pull/%d"
        (self.gh_dir / "list.json").write_text(json.dumps([dict(number=9, url=url % 9, state="OPEN",
                                                                headRefOid=tip)]))
        store = roost.Store(str(self.state))
        self.request("list", full=True)
        newer = dict(number=10, url=url % 10, state="OPEN", head=tip)
        original = roost.task_pull_requests

        def meanwhile(*args, **kwargs):
            prs = original(*args, **kwargs)
            with store.locked():
                record = store.read(task["id"])
                record["pr"] = newer
                store.save(record)
            return prs

        with patch.object(roost, "task_pull_requests", meanwhile):
            listed = self.request("list", pullRequests=True)["result"][0]
        self.assertEqual((store.read(task["id"])["pr"], listed["pr"]), (newer, newer))
        self.assertNotIn("prStatus", listed)

    def test_a_merge_found_on_github_comes_with_whether_the_task_is_clean(self):
        # A file changed since the last measurement moves no Git stamp.
        self.github()
        task = self.create()
        tip = self.commit_in(task)
        self.push(task)
        self.assertIs(self.request("list", full=True)["result"][0]["dirty"], False)
        (Path(task["worktree"]) / "hello").write_text("edited since\n")
        (self.gh_dir / "list.json").write_text(json.dumps([dict(number=9, state="MERGED", headRefOid=tip)]))
        polled = self.request("list", pullRequests=True)["result"][0]
        self.assertEqual((polled["landed"], polled["dirty"]), (True, True))

    def test_an_open_pull_request_comes_with_whether_the_task_is_clean(self):
        # An edit not yet staged moves no Git stamp: a poll that asks
        # GitHub measures a task it may say waits to be merged.
        self.github()
        task = self.create()
        tip = self.commit_in(task)
        self.push(task)
        url = "https://github.com/octo/repo/pull/9"
        (self.gh_dir / "list.json").write_text(json.dumps([dict(number=9, url=url, state="OPEN", headRefOid=tip)]))
        self.assertIs(self.request("list", full=True)["result"][0]["dirty"], False)
        (Path(task["worktree"]) / "work").write_text("edited since\n")
        polled = self.request("list", pullRequests=True)["result"][0]
        self.assertEqual((polled["prStatus"]["state"], polled["dirty"], polled["unpushed"]), ("OPEN", True, 0))
        self.assertNotIn("dirty", self.request("list")["result"][0])

    def test_conflicts_are_measured_once_github_no_longer_says(self):
        self.github()
        task = self.create()
        wt = Path(task["worktree"])
        (wt / "hello").write_text("task\n")
        self.git("commit", "-qam", "task", cwd=wt)
        tip = self.git("rev-parse", "HEAD", cwd=wt)
        self.push(task)
        (self.repo / "hello").write_text("main\n")
        self.git("commit", "-qam", "main")
        url = "https://github.com/octo/repo/pull/9"
        listed = self.gh_dir / "list.json"
        listed.write_text(json.dumps([dict(number=9, url=url, state="OPEN", headRefOid=tip)]))
        self.assertIsNone(self.request("list", full=True)["result"][0]["conflicts"])
        # Closed on GitHub, with neither branch moved: a poll that asks GitHub measures it.
        listed.write_text(json.dumps([dict(number=9, url=url, state="CLOSED", headRefOid=tip)]))
        self.assertEqual(self.request("list", pullRequests=True)["result"][0]["conflicts"], ["hello"])
        self.assertNotIn("conflicts", self.request("list", pullRequests=True)["result"][0])
        # Merged there, as by a squash, its work has nothing left to conflict.
        listed.write_text(json.dumps([dict(number=9, url=url, state="MERGED", headRefOid=tip)]))
        self.assertEqual(self.request("list", pullRequests=True)["result"][0]["conflicts"], [])

    def test_a_same_named_pull_request_on_main_is_not_a_task_with_no_work(self):
        # Someone else's fork, with a branch of the same name at main's commit.
        self.github()
        task = self.create()
        (self.repo / "later").write_text("later\n")
        self.git("add", "later")
        self.git("commit", "-qm", "Later on main")
        self.assertTrue(self.request("update", id=task["id"])["ok"])
        self.push(task)
        tip = self.git("rev-parse", "main")
        (self.gh_dir / "list.json").write_text(json.dumps([dict(number=4, state="MERGED", headRefOid=tip)]))
        listed = self.request("list", full=True)["result"][0]
        self.assertNotIn("pr", listed)
        self.assertIs(listed["landed"], False)
        self.assertIsNone(roost.merged_pull_request_head(roost.Store(str(self.state)).read(task["id"]))[0])

    def test_a_pull_request_is_a_tasks_only_at_a_commit_it_made(self):
        # Brought up to main's M, then committing T: another fork's PR at M is not its.
        self.github()
        task = self.create()
        (self.repo / "later").write_text("later\n")
        self.git("add", "later")
        self.git("commit", "-qm", "Later on main")
        self.assertTrue(self.request("update", id=task["id"])["ok"])
        main = self.git("rev-parse", "main")
        tip = self.commit_in(task)
        self.push(task)
        (self.gh_dir / "list.json").write_text(json.dumps([dict(number=4, state="MERGED", headRefOid=main)]))
        self.assertNotIn("pr", self.request("list", full=True)["result"][0])
        (self.gh_dir / "list.json").write_text(json.dumps([dict(number=4, state="MERGED", headRefOid=main),
                                                           dict(number=6, state="OPEN", headRefOid=tip)]))
        self.assertEqual(self.request("list", full=True)["result"][0]["pr"]["number"], 6)
        # Rebased onto main and pushed again: the rebased tip is its own too.
        (self.repo / "later2").write_text("later\n")
        self.git("add", "later2")
        self.git("commit", "-qm", "Later still on main")
        self.git("rebase", "-q", "main", cwd=Path(task["worktree"]))
        rebased = self.git("rev-parse", "HEAD", cwd=Path(task["worktree"]))
        (self.gh_dir / "list.json").write_text(json.dumps([dict(number=6, state="OPEN", headRefOid=rebased)]))
        self.assertEqual(self.request("list", full=True)["result"][0]["pr"]["head"], rebased)
        store = roost.Store(str(self.state))
        record = store.read(task["id"])
        del record["pr"]
        store.save(record)
        (self.gh_dir / "list.json").write_text(json.dumps([dict(number=8, state="OPEN", headRefOid=rebased)]))
        self.assertEqual(self.request("list", full=True)["result"][0]["pr"]["number"], 8)

    def test_a_pull_request_merged_at_the_tip_counts_while_another_is_open(self):
        # As when one went to a release branch and another, open, to main.
        self.github()
        task = self.create()
        tip = self.commit_in(task)
        self.push(task)
        (self.gh_dir / "list.json").write_text(json.dumps([
            dict(number=11, state="OPEN", headRefOid=tip, baseRefName="main"),
            dict(number=10, state="MERGED", headRefOid=tip, baseRefName="release")]))
        listed = self.request("list", full=True)["result"][0]
        self.assertEqual((listed["pr"]["number"], listed["pr"]["mergedHead"], listed["landed"]), (11, tip, True))
        # Where it merged, though the one shown goes elsewhere.
        self.assertEqual((listed["pr"]["base"], listed["pr"]["mergedBases"]), ("main", ["release"]))
        # And where else, once the open one merges too, as the newer one shown.
        (self.gh_dir / "list.json").write_text(json.dumps([
            dict(number=11, state="MERGED", headRefOid=tip, baseRefName="main"),
            dict(number=10, state="MERGED", headRefOid=tip, baseRefName="release")]))
        listed = self.request("list", full=True)["result"][0]
        self.assertEqual((listed["pr"]["number"], listed["pr"]["mergedBases"]), (11, ["release", "main"]))
        # Retiring trusts it too when gh can't say.
        (self.gh_dir / "gh").unlink()
        with patch.object(roost, "agent_path", lambda inherited: str(self.gh_dir)):
            self.assertEqual(roost.merged_pull_request_head(roost.Store(str(self.state)).read(task["id"]))[0], tip)

    def test_a_merge_records_when_the_latest_merged(self):
        # For Emacs to count an agent's reply before it as seen.
        self.github()
        task = self.create()
        tip = self.commit_in(task)
        self.push(task)
        (self.gh_dir / "list.json").write_text(json.dumps([
            dict(number=11, state="MERGED", headRefOid=tip, mergedAt="2026-10-03T20:05:00Z"),
            dict(number=10, state="MERGED", headRefOid=tip, mergedAt="2026-10-03T20:01:00Z")]))
        self.assertEqual(self.request("list", full=True)["result"][0]["pr"]["mergedAt"], "2026-10-03T20:05:00Z")
        # The later kept when only the earlier is listed, as on a full page.
        (self.gh_dir / "list.json").write_text(json.dumps(
            [dict(number=n, state="CLOSED", headRefOid=tip) for n in range(20, 11, -1)]
            + [dict(number=10, state="MERGED", headRefOid=tip, mergedAt="2026-10-03T20:01:00Z")]))
        self.assertEqual(self.request("list", full=True)["result"][0]["pr"]["mergedAt"], "2026-10-03T20:05:00Z")
        # Kept when a later lookup lists them no more.
        (self.gh_dir / "list.json").write_text(json.dumps([dict(number=n, state="CLOSED", headRefOid=tip)
                                                           for n in range(20, 10, -1)]))
        self.assertEqual(self.request("list", full=True)["result"][0]["pr"]["mergedAt"], "2026-10-03T20:05:00Z")
        # Gone with the merge, once the branch has commits since.
        later = self.commit_in(task, "more")
        self.assertNotIn("mergedAt", self.request("list", full=True)["result"][0]["pr"])
        # Only a merge that has the tip gives its time: not a later one of an
        # earlier commit, recorded while that was the tip.
        self.push(task)
        (self.gh_dir / "list.json").write_text(json.dumps([
            dict(number=13, state="MERGED", headRefOid=later, mergedAt="2026-10-03T20:21:00Z"),
            dict(number=12, state="MERGED", headRefOid=tip, mergedAt="2026-10-03T20:25:00Z")]))
        self.git("reset", "-q", "--hard", tip, cwd=Path(task["worktree"]))
        self.assertEqual(self.request("list", full=True)["result"][0]["pr"]["mergedAt"], "2026-10-03T20:25:00Z")
        self.git("reset", "-q", "--hard", later, cwd=Path(task["worktree"]))
        self.assertEqual(self.request("list", full=True)["result"][0]["pr"]["mergedAt"], "2026-10-03T20:21:00Z")

    def test_a_merge_at_the_tip_stays_when_a_later_lookup_lists_it_no_more(self):
        # A branch with more than a page of pull requests.
        self.github()
        task = self.create()
        tip = self.commit_in(task)
        self.push(task)
        (self.gh_dir / "list.json").write_text(json.dumps([dict(number=3, state="MERGED", headRefOid=tip)]))
        self.assertIs(self.request("list", full=True)["result"][0]["landed"], True)
        (self.gh_dir / "list.json").write_text(json.dumps([dict(number=n, state="CLOSED", headRefOid=tip)
                                                           for n in range(20, 10, -1)]))
        listed = self.request("list", full=True)["result"][0]
        self.assertEqual((listed["pr"]["mergedHead"], listed["landed"]), (tip, True))
        self.assertEqual(roost.merged_pull_request_head(roost.Store(str(self.state)).read(task["id"]))[0], tip)

    def test_a_worktree_on_another_branch_shows_that_branchs_pull_request(self):
        # Its agent made a branch to follow a team's naming, pushed it and
        # opened a pull request from it, which Roost never showed.
        self.github()
        task = self.create()
        wt = Path(task["worktree"])
        store = roost.Store(str(self.state))
        self.commit_in(task)
        self.git("switch", "-q", "-c", "PROJ-1-fix", cwd=wt)
        # Not pushed yet: GitHub is not asked.
        listed = self.request("list", full=True)["result"][0]
        self.assertEqual((listed["worktreeBranch"], listed["worktreePr"]), ("PROJ-1-fix", None))
        self.assertEqual(self.gh_calls(), [])
        there = self.commit_in(task, "there")
        self.assertEqual(listed["worktreeHead"], self.git("rev-parse", "HEAD~", cwd=wt))
        self.git("push", "-q", "-u", "origin", "PROJ-1-fix", cwd=wt)
        url = "https://github.com/octo/repo/pull/%d"
        failing = dict(__typename="CheckRun", name="test", status="COMPLETED", conclusion="FAILURE",
                       completedAt="2026-10-30T09:00:00Z")
        (self.gh_dir / "list.json").write_text(json.dumps([
            dict(number=12, url=url % 12, headRefName="PROJ-1-fix", state="OPEN", headRefOid=there,
                 baseRefName="main", statusCheckRollup=[failing])]))
        (self.gh_dir / "reviews.json").write_text(json.dumps({"12": dict(
            mergeable="MERGEABLE", reviewRequests=dict(nodes=[]),
            reviewThreads=dict(totalCount=1, nodes=[self.thread(False, "2026-10-30T09:01:00Z")]))}))
        listed = self.request("list", full=True)["result"][0]
        shown = listed["worktreePr"]
        self.assertLessEqual(listed["updatedAt"], shown.pop("checkedAt"))
        self.assertEqual(shown, dict(
            branch="PROJ-1-fix", number=12, url=url % 12, state="OPEN", draft=False, review=None, head=there,
            base="main", tip=there, checks=dict(passing=0, failing=1, pending=0), failingChecks=["test"],
            failedAt="2026-10-30T09:00:00Z", mergeable="MERGEABLE", requested=[], threads=1,
            threadAt="2026-10-30T09:01:00Z", threadLatest="2026-10-30T09:01:00Z", unpushed=0))
        self.assertEqual(listed["worktreeHead"], there)
        # One lookup, from the worktree's branch; the task's isn't pushed.
        self.assertEqual([call[:4] for call in self.gh_calls() if call[:2] == ["pr", "list"]],
                         [["pr", "list", "--head", "PROJ-1-fix"]])
        # Shown, not recorded: the task's own pull request, its merge and
        # retiring stay its branch's.
        self.assertNotIn("pr", listed)
        self.assertNotIn("prStatus", listed)
        self.assertNotIn("pr", store.read(task["id"]))
        self.assertNotIn("worktreePr", store.read(task["id"]))
        # Background polls ask GitHub only when told to, and leave it out.
        calls = len(self.gh_calls())
        self.assertNotIn("worktreePr", self.request("list")["result"][0])
        self.assertEqual(len(self.gh_calls()), calls)
        # Committed since: measuring says where the branch is, asking GitHub
        # nothing; the next lookup counts what the pull request lacks.
        later = self.commit_in(task, "later")
        measured = self.request("list", full=[task["id"]])["result"][0]
        self.assertEqual((measured["worktreeHead"], "worktreePr" in measured), (later, False))
        self.assertEqual(len(self.gh_calls()), calls)
        shown = self.request("list", full=True)["result"][0]["worktreePr"]
        self.assertEqual((shown["tip"], shown["unpushed"]), (later, 1))
        # Merged on GitHub at the branch's tip: shown merged, and the task,
        # whose own branch is not what merged, is not landed. Measured with
        # it, or an edit not yet staged, which moves no Git stamp, would go
        # unseen while the next step says to discard the task.
        (self.gh_dir / "list.json").write_text(json.dumps([
            dict(number=12, url=url % 12, headRefName="PROJ-1-fix", state="MERGED", headRefOid=later,
                 baseRefName="main")]))
        (wt / "later").write_text("edited\n")
        listed = self.request("list", pullRequests=True)["result"][0]
        self.assertEqual((listed["worktreePr"]["state"], listed["worktreePr"]["head"]), ("MERGED", later))
        self.assertNotIn("unpushed", listed["worktreePr"])
        self.assertIs(listed["landed"], False)
        self.assertIs(listed["dirty"], True)
        self.assertEqual(listed["worktreeHead"], later)
        self.git("checkout", "--", "later", cwd=wt)
        self.assertNotIn("pr", store.read(task["id"]))
        # Without gh, what Emacs has stands.
        (self.gh_dir / "gh").unlink()
        with patch.object(roost, "agent_path", lambda inherited: str(self.gh_dir)):
            self.assertNotIn("worktreePr", self.request("list", full=True)["result"][0])

    def merged_on_another_branch(self):
        """A task whose agent switched its worktree to a branch of its own,
        feat, pushed it and had its pull request squash-merged, GitHub
        deleting the branch: so `git branch -d feat` refuses it. The task,
        and feat's tip."""
        self.github()
        task = self.create()
        wt = Path(task["worktree"])
        self.git("switch", "-q", "-c", "feat", cwd=wt)
        there = self.commit_in(task, "there")
        self.git("push", "-q", "-u", "origin", "feat", cwd=wt)
        (self.gh_dir / "list.json").write_text(json.dumps([
            dict(number=12, url="https://github.com/octo/repo/pull/12", headRefName="feat", state="MERGED",
                 headRefOid=there, baseRefName="main")]))
        self.git("branch", "-D", "feat", cwd=self.origin)
        return task, there

    def discard_told(self, task, **args):
        told = self.request("discard", id=task["id"], dryRun=True)["result"]["discard"]
        return self.request("discard", id=task["id"], expect=told.pop("commit"), told=told, **args)

    def has_ref(self, ref, cwd=None):
        return roost.git(cwd or self.repo, "show-ref", "--verify", "--quiet", ref, check=False).returncode == 0

    def test_discard_deletes_the_branch_a_pull_request_merged_all_of_when_you_say_so(self):
        # x left feat behind every time (#309).
        task, there = self.merged_on_another_branch()
        self.assertEqual(roost.git(self.repo, "branch", "-d", "feat", check=False).returncode, 1)
        reply = self.discard_told(task, deleteBranch="feat", deleteBranchAt=there)
        self.assertTrue(reply["ok"], reply)
        self.assertEqual(reply["result"]["leftBehind"], [])
        self.assertNotIn("dropTracking", reply["result"])
        self.assertFalse(self.has_ref("refs/heads/feat"))
        self.assertFalse(self.has_ref("refs/heads/" + task["branch"]))
        # With what Git kept of it, as `git branch -D` leaves nothing, and
        # the remote-tracking branch of a branch the remote has no more.
        self.assertEqual(roost.git(self.repo, "config", "--get-regexp", r"^branch\.feat\.", check=False).stdout, "")
        self.assertFalse(self.has_ref("refs/remotes/origin/feat"))
        # GitHub was asked again, of feat.
        self.assertIn(["pr", "list", "--head", "feat"], [call[:4] for call in self.gh_calls()])

    def test_discard_keeps_the_branch_a_pull_request_merged_unless_you_say_so(self):
        task, there = self.merged_on_another_branch()
        reply = self.discard_told(task)
        self.assertTrue(reply["ok"], reply)
        self.assertEqual(self.git("rev-parse", "refs/heads/feat"), there)
        self.assertTrue(self.has_ref("refs/remotes/origin/feat"))
        self.assertEqual(self.git("config", "--get", "branch.feat.remote"), "origin")
        self.assertFalse(self.has_ref("refs/heads/" + task["branch"]))

    def test_discard_keeps_a_merged_branch_that_moved_since_you_were_asked(self):
        task, there = self.merged_on_another_branch()
        later = self.commit_in(task, "later")
        reply = self.discard_told(task, deleteBranch="feat", deleteBranchAt=there)
        self.assertEqual(reply, {"ok": False, "error": "feat has moved since you were asked; nothing was "
                                                        "discarded, so look at it again"})
        # Nothing was discarded.
        self.assertEqual(self.git("rev-parse", "refs/heads/feat"), later)
        self.assertTrue(Path(task["worktree"]).is_dir())
        self.assertTrue(self.has_ref("refs/heads/" + task["branch"]))
        self.assertTrue(self.has_ref("refs/remotes/origin/feat"))
        # Asked at the commit after the merge: GitHub merged none of it.
        reply = self.discard_told(task, deleteBranch="feat", deleteBranchAt=later)
        self.assertEqual(reply, {"ok": False, "error": "Its forge doesn't say now that a pull request merged all "
                                                        "of feat; nothing was discarded"})
        self.assertTrue(Path(task["worktree"]).is_dir())
        # A yes refused leaves nothing behind for a discard you said no to.
        self.assertNotIn("deletingBranch", roost.Store(str(self.state)).read(task["id"]))
        self.assertTrue(self.discard_told(task)["ok"])
        self.assertEqual(self.git("rev-parse", "refs/heads/feat"), later)

    def test_discard_asked_again_once_the_worktree_went_deletes_the_branch_you_said_to(self):
        # Emacs no longer sees the branch the worktree was on, so asks again
        # without it.
        task, there = self.merged_on_another_branch()
        with patch.object(roost, "delete_branch", side_effect=roost.RoostError("Killed")):
            reply = self.discard_told(task, deleteBranch="feat", deleteBranchAt=there)
        self.assertEqual(reply, {"ok": False, "error": "Killed"})
        self.assertFalse(Path(task["worktree"]).exists())
        self.assertTrue(self.has_ref("refs/heads/feat"))
        reply = self.discard_told(task)
        self.assertTrue(reply["ok"], reply)
        self.assertFalse(self.has_ref("refs/heads/feat"))
        self.assertFalse(self.has_ref("refs/remotes/origin/feat"))

    def test_discard_you_say_no_to_after_a_yes_keeps_the_branch(self):
        # Your yes, refused once the agent stopped, then no when asked again.
        task, there = self.merged_on_another_branch()
        with patch.object(roost, "stop", side_effect=roost.RoostError("Refused")):
            self.assertFalse(self.discard_told(task, deleteBranch="feat", deleteBranchAt=there)["ok"])
        self.assertEqual(roost.Store(str(self.state)).read(task["id"])["deletingBranch"]["branch"], "feat")
        reply = self.discard_told(task, deleteBranch=False)
        self.assertTrue(reply["ok"], reply)
        self.assertEqual(self.git("rev-parse", "refs/heads/feat"), there)

    def test_a_yes_kept_for_a_branch_that_moved_since_keeps_it(self):
        task, there = self.merged_on_another_branch()
        with patch.object(roost, "stop", side_effect=roost.RoostError("Refused")):
            self.assertFalse(self.discard_told(task, deleteBranch="feat", deleteBranchAt=there)["ok"])
        later = self.commit_in(task, "later")
        # Asked by an Emacs that no longer sees feat.
        reply = self.discard_told(task)
        self.assertTrue(reply["ok"], reply)
        self.assertEqual(reply["result"]["leftBehind"],
                         ["branch feat, kept, as it changed since you said to delete it"])
        self.assertEqual(self.git("rev-parse", "refs/heads/feat"), later)

    def test_discard_keeps_a_merged_branch_that_moves_as_its_worktree_goes(self):
        # The teardown command runs in the worktree, on feat, without the
        # registry lock: whatever commits there then stays.
        task, there = self.merged_on_another_branch()
        reply = self.discard_told(task, deleteBranch="feat", deleteBranchAt=there,
                                  teardown="git commit -q --allow-empty -m late")
        self.assertTrue(reply["ok"], reply)
        self.assertEqual(reply["result"]["leftBehind"],
                         ["branch feat, which has moved since its pull request merged"])
        self.assertEqual(self.git("rev-parse", "refs/heads/feat~"), there)
        self.assertEqual(self.git("config", "--get", "branch.feat.remote"), "origin")
        self.assertTrue(self.has_ref("refs/remotes/origin/feat"))
        self.assertFalse(self.has_ref("refs/heads/" + task["branch"]))

    def test_discard_keeps_a_merged_branch_another_task_takes_as_its_worktree_goes(self):
        # A task retargeted to merge into feat while the registry lock was
        # let go for the teardown has it now.
        task, there = self.merged_on_another_branch()
        other = self.create(name="other")
        original = roost.remove_worktrees

        def retargeting(store, *args, **kwargs):
            record = store.read(other["id"])
            record["integrationBranch"] = "feat"
            store.save(record)
            return original(store, *args, **kwargs)

        with patch.object(roost, "remove_worktrees", retargeting):
            reply = self.discard_told(task, deleteBranch="feat", deleteBranchAt=there)
        self.assertTrue(reply["ok"], reply)
        self.assertEqual(reply["result"]["leftBehind"], ["branch feat, which a task now works on or merges into"])
        self.assertEqual(self.git("rev-parse", "refs/heads/feat"), there)

    def test_discard_keeps_the_remote_tracking_branch_of_a_branch_the_remote_still_has(self):
        task, there = self.merged_on_another_branch()
        self.git("push", "-q", "origin", "feat")
        reply = self.discard_told(task, deleteBranch="feat", deleteBranchAt=there)
        self.assertTrue(reply["ok"], reply)
        self.assertFalse(self.has_ref("refs/heads/feat"))
        self.assertEqual(self.git("rev-parse", "refs/remotes/origin/feat"), there)
        # Nor ever the remote's branch.
        self.assertEqual(self.git("rev-parse", "refs/heads/feat", cwd=self.origin), there)

    def test_discard_keeps_a_remote_tracking_branch_that_has_more_than_merged(self):
        task, there = self.merged_on_another_branch()
        wt = Path(task["worktree"])
        later = self.commit_in(task, "later")
        self.git("update-ref", "refs/remotes/origin/feat", later)
        self.git("reset", "-q", "--hard", there, cwd=wt)
        reply = self.discard_told(task, deleteBranch="feat", deleteBranchAt=there)
        self.assertTrue(reply["ok"], reply)
        self.assertFalse(self.has_ref("refs/heads/feat"))
        self.assertEqual(self.git("rev-parse", "refs/remotes/origin/feat"), later)

    def test_discard_deletes_only_a_branch_of_the_tasks_worktree_its_forge_merged(self):
        task, there = self.merged_on_another_branch()
        main = self.git("rev-parse", "main")
        for branch, at, error in (
                ("main", main, "main is a branch a task works on or merges into, so Roost won't delete it; "
                               "nothing was discarded"),
                (task["branch"], task["baseCommit"], "%r is not a branch Roost can delete with the task"
                 % task["branch"]),
                ("--force", there, "'--force' is not a branch Roost can delete with the task")):
            self.assertEqual(self.discard_told(task, deleteBranch=branch, deleteBranchAt=at),
                             {"ok": False, "error": error})
        # Checked out elsewhere.
        other = self.root / "elsewhere"
        self.git("worktree", "add", "-q", "--detach", str(other), there)
        self.git("switch", "-q", "--ignore-other-worktrees", "feat", cwd=other)
        self.assertEqual(self.discard_told(task, deleteBranch="feat", deleteBranchAt=there),
                         {"ok": False, "error": "feat is checked out in %s; nothing was discarded"
                          % roost.shown(os.path.realpath(other))})
        self.assertTrue(Path(task["worktree"]).is_dir())
        self.assertTrue(self.has_ref("refs/heads/feat"))

    def test_a_pull_request_from_a_branch_of_the_same_name_is_not_the_worktrees(self):
        # A task retired earlier, or someone else's fork, with a branch of
        # the name its agent chose.
        self.github()
        task = self.create()
        base = task["baseCommit"]
        wt = Path(task["worktree"])
        self.git("switch", "-q", "-c", "feat", cwd=wt)
        there = self.commit_in(task)
        self.git("push", "-q", "-u", "origin", "feat", cwd=wt)
        url = "https://github.com/octo/repo/pull/%d"
        others = [dict(number=2, url=url % 2, headRefName="feat", state="MERGED", headRefOid=base),
                  dict(number=5, url=url % 5, headRefName="feat", state="OPEN", headRefOid="f" * 40),
                  # And one from the task's branch, which isn't pushed.
                  dict(number=6, url=url % 6, headRefName=task["branch"], state="OPEN", headRefOid=there)]
        (self.gh_dir / "list.json").write_text(json.dumps(others))
        listed = self.request("list", full=True)["result"][0]
        self.assertIsNone(listed["worktreePr"])
        self.assertNotIn("pr", listed)
        (self.gh_dir / "list.json").write_text(json.dumps(
            others + [dict(number=9, url=url % 9, headRefName="feat", state="OPEN", headRefOid=there)]))
        self.assertEqual(self.request("list", full=True)["result"][0]["worktreePr"]["number"], 9)

    def test_a_worktree_back_on_the_tasks_branch_forgets_the_other_branchs_pull_request(self):
        self.github()
        task = self.create()
        wt = Path(task["worktree"])
        tip = self.commit_in(task)
        self.push(task)
        self.git("switch", "-q", "-c", "feat", cwd=wt)
        there = self.commit_in(task, "there")
        self.git("push", "-q", "-u", "origin", "feat", cwd=wt)
        url = "https://github.com/octo/repo/pull/%d"
        (self.gh_dir / "list.json").write_text(json.dumps([
            dict(number=4, url=url % 4, headRefName=task["branch"], state="OPEN", headRefOid=tip),
            dict(number=9, url=url % 9, headRefName="feat", state="OPEN", headRefOid=there)]))
        # Each branch's own, the task's recorded as before.
        listed = self.request("list", full=True)["result"][0]
        self.assertEqual((listed["pr"]["number"], listed["worktreePr"]["number"]), (4, 9))
        self.assertEqual(roost.Store(str(self.state)).read(task["id"])["pr"]["number"], 4)
        # Its commits, counted on the task's branch, which the worktree
        # is not on, are unknown.
        self.assertIsNone(listed["unpushed"])
        # Back on its branch: the next lookup says it has none, and asks
        # about feat no more.
        self.git("switch", "-q", task["branch"], cwd=wt)
        calls = len(self.gh_calls())
        listed = self.request("list", full=True)["result"][0]
        self.assertEqual((listed["worktreeBranch"], listed["worktreeHead"], listed["worktreePr"]),
                         (None, None, None))
        self.assertEqual((listed["pr"]["number"], listed["unpushed"]), (4, 0))
        self.assertEqual([call[:4] for call in self.gh_calls()[calls:] if call[:2] == ["pr", "list"]],
                         [["pr", "list", "--head", task["branch"]]])
        # Nor on a detached HEAD, which no pull request comes from, nor on
        # its integration branch, which they go to.
        self.git("switch", "-q", "--detach", cwd=wt)
        listed = self.request("list", full=True)["result"][0]
        self.assertEqual((listed["worktreeBranch"], listed["worktreePr"]), ("HEAD", None))
        self.git("switch", "-q", "--detach")
        self.git("switch", "-q", "main", cwd=wt)
        calls = len(self.gh_calls())
        listed = self.request("list", full=True)["result"][0]
        self.assertEqual((listed["worktreeBranch"], listed["worktreePr"]), ("main", None))
        self.assertNotIn(["pr", "list", "--head", "main"], [call[:4] for call in self.gh_calls()[calls:]])

    def test_without_a_reflog_a_task_brought_up_to_date_is_not_merged(self):
        self.git("config", "core.logAllRefUpdates", "false")
        task = self.create()
        (self.repo / "later").write_text("later\n")
        self.git("add", "later")
        self.git("commit", "-qm", "Later on main")
        self.assertTrue(self.request("update", id=task["id"])["ok"])
        self.assertIs(self.request("list", full=True)["result"][0]["landed"], False)

    def test_stopping_an_agent_you_had_seen_keeps_it_seen(self):
        store = roost.Store(str(self.state))
        seen, unseen, started = self.create(name="seen"), self.create(name="unseen"), self.create(name="started")
        for task in (seen, unseen):
            # A turn since it started, so it is news until you see it.
            self.assertTrue(self.request("send", id=task["id"], text="hello")["ok"])
            self.wait(task, "ready", "Stop")
        self.assertTrue(self.request("seen", id=seen["id"], updatedAt=store.read(seen["id"])["updatedAt"])["ok"])
        for task in (seen, unseen, started):
            self.assertTrue(self.request("stop", id=task["id"])["ok"])
        stopped = store.read(seen["id"])
        self.assertEqual(stopped["seen"], stopped["updatedAt"])
        self.assertNotEqual(store.read(unseen["id"]).get("seen"), store.read(unseen["id"])["updatedAt"])
        # One at its prompt since it started had nothing new for you.
        stopped = store.read(started["id"])
        self.assertEqual(stopped["seen"], stopped["updatedAt"])

    def test_asking_github_keeps_within_its_deadline(self):
        # A stalled GitHub must not hold up the reply past Emacs's wait for it.
        self.github()
        tasks = [self.create(name="slow %d" % n) for n in range(3)]
        for task in tasks:
            self.commit_in(task)
            self.push(task)
        (self.gh_dir / "slow").write_text("10")
        start = time.monotonic()
        with patch.object(roost, "PULL_REQUEST_DEADLINE", 1.5):
            listed = self.request("list", full=True)["result"]
        self.assertLess(time.monotonic() - start, 6)
        self.assertEqual([task.get("prStatus") for task in listed], [None] * 3)

    def test_list_says_whether_a_tasks_work_is_merged_into_its_branch(self):
        task = self.create()
        self.assertIs(self.request("list", full=True)["result"][0]["landed"], False)  # Nothing committed.
        # Brought up to date, it fast-forwards to main's commits, none of them its own.
        (self.repo / "later").write_text("later\n")
        self.git("add", "later")
        self.git("commit", "-qm", "Later on main")
        self.assertTrue(self.request("update", id=task["id"])["ok"])
        self.assertEqual(self.git("rev-parse", "HEAD", cwd=Path(task["worktree"])), self.git("rev-parse", "main"))
        self.assertIs(self.request("list", full=True)["result"][0]["landed"], False)
        self.commit_in(task)
        self.assertIs(self.request("list", full=True)["result"][0]["landed"], False)
        self.git("merge", "-q", "--no-ff", "--no-edit", task["branch"])
        self.assertIs(self.request("list", full=True)["result"][0]["landed"], True)
        self.assertNotIn("landed", roost.Store(str(self.state)).read(task["id"]))
        # Work merged in from a branch of the agent's own counts too.
        other = self.create(name="merges a side branch")
        wt = Path(other["worktree"])
        self.git("checkout", "-q", "-b", "side", cwd=wt)
        self.git("commit", "-q", "--allow-empty", "-m", "On the side", cwd=wt)
        self.git("checkout", "-q", other["branch"], cwd=wt)
        self.git("merge", "-q", "--no-ff", "--no-edit", "side", cwd=wt)
        self.git("merge", "-q", "--no-ff", "--no-edit", other["branch"])
        listed = {t["id"]: t for t in self.request("list", full=True)["result"]}
        self.assertIs(listed[other["id"]]["landed"], True)

    def test_retire_accepts_a_pull_request_its_agent_opened_and_github_squashed(self):
        self.github()
        task = self.create()
        tip = self.commit_in(task)
        self.push(task)
        self.git("merge", "--squash", task["branch"])
        self.git("commit", "-qm", "Squash (#9)")
        (self.gh_dir / "list.json").write_text(json.dumps([dict(number=9, state="MERGED", headRefOid=tip)]))
        reply = self.request("retire", id=task["id"])
        self.assertTrue(reply["ok"], reply)
        self.assertEqual(self.git("branch", "--list", task["branch"], cwd=self.origin), "")

    def test_retire_trusts_a_recorded_merge_when_gh_cannot_say(self):
        self.github()
        task = self.create()
        tip = self.commit_in(task)
        self.push(task)
        (self.gh_dir / "list.json").write_text(json.dumps([dict(number=9, state="MERGED", headRefOid=tip)]))
        self.assertIs(self.request("list", full=True)["result"][0]["landed"], True)
        (self.gh_dir / "gh").unlink()
        with patch.object(roost, "agent_path", lambda inherited: str(self.gh_dir)):
            reply = self.request("retire", id=task["id"])
        self.assertTrue(reply["ok"], reply)

    def test_doctor_checks_the_github_cli(self):
        self.github()
        checks = {check["name"]: check for check in self.request("doctor")["result"]}
        self.assertTrue(checks["GitHub CLI"]["ok"], checks["GitHub CLI"])
        self.assertIn("octocat", checks["GitHub CLI"]["detail"])
        self.assertTrue(checks["GitHub CLI"]["optional"])
        self.assertFalse(checks["Git"]["optional"])
        (self.gh_dir / "signed-out").write_text("")
        checks = {check["name"]: check for check in self.request("doctor")["result"]}
        self.assertFalse(checks["GitHub CLI"]["ok"])
        self.assertIn("gh auth login", checks["GitHub CLI"]["hint"])
        (self.gh_dir / "gh").unlink()
        with patch.object(roost, "agent_path", lambda inherited: str(self.gh_dir)):
            checks = {check["name"]: check for check in self.request("doctor")["result"]}
        self.assertFalse(checks["GitHub CLI"]["ok"])
        self.assertEqual(checks["GitHub CLI"]["detail"], "not found")
        self.assertTrue(checks["GitHub CLI"]["optional"])
        self.assertIn("install gh", checks["GitHub CLI"]["hint"])

    def test_pr_on_a_remote_gh_does_not_know_says_so_and_pushes_nothing(self):
        self.github()
        task = self.create()
        self.commit_in(task)
        self.git("remote", "set-url", "origin", "https://codeberg.org/someone/repo.git")
        self.git("config", "remote.origin.pushurl", str(self.origin))
        (self.gh_dir / "unknown-host").write_text("")
        reply = self.request("pr", id=task["id"], title="Elsewhere")
        self.assertIn("origin is on codeberg.org", reply["error"])
        self.assertIn("git config roost.forge gitlab", reply["error"])
        self.assertEqual(self.git("branch", "--list", task["branch"], cwd=self.origin), "")

    GITLAB_URL = "https://gitlab.example.invalid/group/sub/project"

    def gitlab(self):
        """An origin that names a project on a GitLab server, pushed to a
        local bare repository, and a fake glab first on PATH, recording its
        arguments. It answers from merge requests, issues and a new merge
        request canned as GitLab's GraphQL API gives them."""
        self.origin = self.root / "origin.git"
        self.git("init", "--bare", "-b", "main", str(self.origin))
        self.git("remote", "add", "origin", self.GITLAB_URL + ".git")
        self.git("config", "remote.origin.pushurl", str(self.origin))
        self.git("push", "-q", "origin", "main")
        self.glab_dir = self.root / "glab"
        self.glab_dir.mkdir()
        script = self.glab_dir / "glab"
        script.write_text("#!%s\n" % sys.executable + """import json, os, sys
directory = os.path.dirname(os.path.abspath(__file__))
args = sys.argv[1:]
with open(os.path.join(directory, "log"), "a") as log:
    log.write(json.dumps(args) + "\\n")
# Which remote's repository gh would take, as it asks Git, in a checkout.
import subprocess
resolved = subprocess.run(["git", "config", "--get-regexp", r"^remote\\..*\\.gh-resolved$"],
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True).stdout
with open(os.path.join(directory, "resolved"), "a") as log:
    log.write(json.dumps([args[:2], resolved.split()]) + "\\n")
def canned(name, default):
    path = os.path.join(directory, name)
    return json.load(open(path)) if os.path.exists(path) else default
if args[:2] == ["auth", "status"]:
    if os.path.exists(os.path.join(directory, "signed-out")):
        sys.stderr.write("No token found for gitlab.example.invalid\\n")
        sys.exit(1)
    sys.stderr.write("gitlab.example.invalid\\n  Logged in to gitlab.example.invalid as tanuki\\n")
    sys.exit(0)
fields = dict(args[i + 1].split("=", 1) for i in range(len(args) - 1) if args[i] == "-f")
query = fields["query"]
if "mergeRequestCreate" in query:
    data = dict(mergeRequestCreate=canned("create.json", dict(
        mergeRequest=dict(iid="4", webUrl=%r + "/-/merge_requests/4"), errors=[])))
elif os.path.exists(os.path.join(directory, "missing")):
    data = dict(project=None)
elif "issues(" in query:
    data = dict(project=dict(issues=dict(nodes=canned("issues.json", []))))
else:
    listed = [mr for mr in canned("list.json", []) if mr.get("sourceBranch") == fields["branch"]
              and ("state: opened" not in query or mr.get("state") == "opened")]
    data = dict(project=dict(mergeRequests=dict(nodes=listed)))
print(json.dumps(dict(data=data)))
""" % self.GITLAB_URL)
        script.chmod(0o755)
        patcher = patch.dict(os.environ, PATH=str(self.glab_dir) + os.pathsep + os.environ["PATH"])
        patcher.start()
        self.addCleanup(patcher.stop)

    def glab_calls(self):
        log = self.glab_dir / "log"
        return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []

    @staticmethod
    def variables(call):
        """What a glab api graphql CALL sends as GraphQL variables."""
        return dict(call[i + 1].split("=", 1) for i in range(len(call) - 1)
                    if call[i] == "-f" and not call[i + 1].startswith("query="))

    def test_gh_asks_about_origins_repository_beside_a_remote_named_upstream(self):
        # gh prefers upstream to origin; Roost pushes to origin, so its pull
        # requests and issues are origin's. One you set as gh's default wins.
        self.github()
        self.git("remote", "add", "upstream", "https://github.com/someone/original.git")
        task = self.create()
        self.commit_in(task)
        self.assertTrue(self.request("pr", id=task["id"], title="Mine")["ok"])
        self.listed(full=True)
        roost.GitHubForge(None).issues(str(self.repo))
        log = self.gh_dir / "resolved"
        calls = [json.loads(line) for line in log.read_text().splitlines()]
        asked = {tuple(command) for command, _ in calls}
        self.assertTrue({("pr", "list"), ("pr", "create"), ("issue", "list")} <= asked, asked)
        for command, resolved in calls:
            if command[0] in ("pr", "issue"):
                self.assertEqual(resolved, ["remote.origin.gh-resolved", "base"], command)
        # A default you set, on any remote, is left to gh alone.
        for remote, before in (("upstream", None), ("work", "upstream")):
            log.unlink()
            if before:
                self.git("config", "--unset", "remote.%s.gh-resolved" % before)
            self.git("config", "remote.%s.gh-resolved" % remote, "base")
            roost.GitHubForge(None).issues(str(self.repo))
            if remote == "work":
                # Without a URL, gh doesn't read it as a default at all.
                [(command, resolved)] = [json.loads(line) for line in log.read_text().splitlines()]
                self.assertEqual(sorted(resolved), sorted(["remote.work.gh-resolved", "base",
                                                           "remote.origin.gh-resolved", "base"]))
                log.unlink()
                # A URL to push to is enough.
                self.git("config", "remote.work.pushurl", "https://github.com/someone/work.git")
                roost.GitHubForge(None).issues(str(self.repo))
            [(command, resolved)] = [json.loads(line) for line in log.read_text().splitlines()]
            self.assertEqual(resolved, ["remote.%s.gh-resolved" % remote, "base"])

    def test_pr_opens_one_of_its_own_beside_a_forks_of_the_same_branch_name(self):
        self.github()
        self.git("remote", "set-url", "origin", "https://github.com/Octo/repo.git")
        self.git("config", "remote.origin.pushurl", str(self.origin))
        task = self.create()
        self.commit_in(task)
        url = "https://github.com/octo/repo/pull/%d"
        listed = self.gh_dir / "list.json"
        listed.write_text(json.dumps([dict(number=3, url=url % 3, headRefName=task["branch"],
                                           isCrossRepository=True, headRepositoryOwner=dict(login="stranger"))]))
        reply = self.request("pr", id=task["id"], title="Mine")
        self.assertEqual(reply["result"]["pr"], dict(number=7, url=url % 7))
        # One from the project itself is the task's, as GitHub writes its owner.
        store = roost.Store(str(self.state))
        record = store.read(task["id"])
        del record["pr"]
        store.save(record)
        listed.write_text(json.dumps([dict(number=3, url=url % 3, headRefName=task["branch"],
                                           isCrossRepository=True, headRepositoryOwner=dict(login="stranger")),
                                      dict(number=5, url=url % 5, headRefName=task["branch"],
                                           isCrossRepository=True, headRepositoryOwner=dict(login="octo"))]))
        reply = self.request("pr", id=task["id"], title="Mine")
        self.assertEqual(reply["result"]["pr"], dict(number=5, url=url % 5))
        # So is one from the repository itself, though origin's URL still
        # names the owner it had before it was renamed, as GitHub lets it.
        record = store.read(task["id"])
        del record["pr"]
        store.save(record)
        listed.write_text(json.dumps([dict(number=6, url=url % 6, headRefName=task["branch"],
                                           isCrossRepository=False, headRepositoryOwner=dict(login="renamed"))]))
        reply = self.request("pr", id=task["id"], title="Mine")
        self.assertEqual(reply["result"]["pr"], dict(number=6, url=url % 6))

    def test_pr_opens_a_merge_request_of_its_own_beside_a_forks_of_the_same_branch_name(self):
        self.gitlab()
        task = self.create()
        self.commit_in(task)
        url = self.GITLAB_URL + "/-/merge_requests/%d"
        listed = self.glab_dir / "list.json"
        project = dict(fullPath="group/sub/project")
        theirs = dict(iid="9", webUrl=url % 9, state="opened", sourceBranch=task["branch"],
                      sourceProject=dict(fullPath="stranger/project"), targetProject=project)
        # One whose fork has since gone names no source.
        gone = dict(theirs, iid="8", webUrl=url % 8, sourceProject=None)
        listed.write_text(json.dumps([theirs, gone]))
        reply = self.request("pr", id=task["id"], title="Mine")
        self.assertEqual(reply["result"]["pr"]["number"], 4)
        store = roost.Store(str(self.state))
        record = store.read(task["id"])
        del record["pr"]
        store.save(record)
        listed.write_text(json.dumps([theirs, gone, dict(theirs, iid="3", webUrl=url % 3, sourceProject=project)]))
        reply = self.request("pr", id=task["id"], title="Mine")
        self.assertEqual(reply["result"]["pr"]["number"], 3)
        # So is one in a project moved since origin's URL, which GitLab follows.
        record = store.read(task["id"])
        del record["pr"]
        store.save(record)
        moved = dict(fullPath="moved/project")
        listed.write_text(json.dumps([dict(theirs, iid="5", webUrl=url % 5, sourceProject=moved, targetProject=moved)]))
        reply = self.request("pr", id=task["id"], title="Mine")
        self.assertEqual(reply["result"]["pr"]["number"], 5)

    def test_pr_opens_a_merge_request_on_gitlab(self):
        self.gitlab()
        task = self.create()
        tip = self.commit_in(task)
        # A title and text that look like glab's placeholders, and an option.
        title, body = "-f :repo :branch $(touch pwned)", "Fixes :fullpath.\n"
        reply = self.request("pr", id=task["id"], title=title, body=body, draft=True)
        self.assertTrue(reply["ok"], reply)
        pr = dict(number=4, url=self.GITLAB_URL + "/-/merge_requests/4", forge="gitlab")
        self.assertEqual(reply["result"]["pr"], pr)
        self.assertEqual(roost.Store(str(self.state)).read(task["id"])["pr"], pr)
        self.assertEqual(self.git("rev-parse", "refs/heads/" + task["branch"], cwd=self.origin), tip)
        calls = self.glab_calls()
        self.assertEqual([call[:4] for call in calls], [["api", "graphql", "--hostname", "gitlab.example.invalid"]] * 2)
        # Whether one is open is asked before pushing; then it opens one.
        self.assertEqual([self.variables(call) for call in calls], [
            dict(path="group/sub/project", branch=task["branch"]),
            dict(path="group/sub/project", source=task["branch"], target="main", title="Draft: " + title,
                 description=body)])
        # One open already is returned, not duplicated.
        store = roost.Store(str(self.state))
        record = store.read(task["id"])
        del record["pr"]
        store.save(record)
        (self.glab_dir / "list.json").write_text(json.dumps([
            dict(iid="3", webUrl=self.GITLAB_URL + "/-/merge_requests/3", state="opened", sourceBranch=task["branch"])]))
        again = self.request("pr", id=task["id"], title="Again")
        self.assertEqual(again["result"]["pr"], dict(number=3, url=self.GITLAB_URL + "/-/merge_requests/3",
                                                     forge="gitlab"))
        self.assertFalse(any("mergeRequestCreate" in call[5] for call in self.glab_calls()[len(calls):]))
        # GitLab's refusal, and a project glab can't find, say so.
        record = store.read(task["id"])
        del record["pr"]
        store.save(record)
        (self.glab_dir / "list.json").unlink()
        (self.glab_dir / "create.json").write_text(json.dumps(dict(mergeRequest=None, errors=["Target branch is gone"])))
        self.assertIn("GitLab refused the merge request: Target branch is gone",
                      self.request("pr", id=task["id"], title="Refused")["error"])
        (self.glab_dir / "missing").write_text("")
        self.assertIn("glab finds no project group/sub/project on gitlab.example.invalid",
                      self.request("pr", id=task["id"], title="Nowhere")["error"])

    def test_pr_reports_a_missing_glab_before_pushing(self):
        self.gitlab()
        task = self.create()
        self.commit_in(task)
        (self.glab_dir / "glab").unlink()
        with patch.object(roost, "agent_path", lambda inherited: str(self.glab_dir)):
            reply = self.request("pr", id=task["id"], title="No glab")
        self.assertIn("GitLab CLI (glab) is not installed", reply["error"])
        self.assertEqual(self.git("branch", "--list", task["branch"], cwd=self.origin), "")

    @staticmethod
    def job(name, status, allow=False, finished=None):
        return dict(name=name, status=status, allowFailure=allow, startedAt=None, finishedAt=finished,
                    stage=dict(name="test"))

    @staticmethod
    def discussion(resolved, first, last, path=None, line=None, resolvable=True):
        """A merge request's discussion as GitLab's GraphQL API gives it:
        who started it, and where, and when its last note came."""
        author, body = first
        return dict(resolvable=resolvable, resolved=resolved, last=dict(nodes=[dict(createdAt=last)]),
                    first=dict(nodes=[dict(author=dict(username=author), body=body,
                                           position=path and dict(filePath=path, newLine=line))]))

    def test_list_shows_a_merge_requests_pipeline_review_and_threads(self):
        self.gitlab()
        task = self.create()
        tip = self.commit_in(task)
        self.push(task)
        url = self.GITLAB_URL + "/-/merge_requests/4"
        merge_request = dict(
            iid="4", webUrl=url, state="opened", draft=True, diffHeadSha=tip, sourceBranch=task["branch"],
            targetBranch="main", conflicts=False, detailedMergeStatus="NOT_APPROVED",
            approvalsLeft=1, approvedBy=dict(nodes=[]),
            reviewers=dict(nodes=[dict(username="tanuki", mergeRequestInteraction=dict(reviewState="UNREVIEWED")),
                                  dict(username="fox", mergeRequestInteraction=dict(reviewState="REVIEWED"))]),
            headPipeline=dict(jobs=dict(nodes=[
                self.job("lint", "SUCCESS"), self.job("unit", "FAILED", finished="2026-10-31T10:05:00Z"),
                self.job("flaky", "FAILED", allow=True), self.job("deploy", "MANUAL", allow=True),
                self.job("approve", "MANUAL"), self.job("e2e", "RUNNING"),
                self.job("old", "CANCELED", finished="2026-10-31T10:07:00Z")])),
            resolvableDiscussionsCount=3, resolvedDiscussionsCount=1,
            discussions=dict(pageInfo=dict(hasPreviousPage=False), nodes=[
                self.discussion(True, ("fox", "Done"), "2026-10-31T09:00:00Z", "a.py", 1),
                self.discussion(False, ("fox", "\nRename this\nplease"), "2026-10-31T10:30:00Z", "b.py", 7),
                self.discussion(False, ("tanuki", "Why?"), "2026-10-31T10:20:00Z"),
                self.discussion(False, ("bot", "added 1 commit"), "2026-10-31T10:00:00Z", resolvable=False)]))
        (self.glab_dir / "list.json").write_text(json.dumps([merge_request]))
        listed = self.request("list", full=True)["result"][0]
        status = listed["prStatus"]
        status.pop("checkedAt")
        self.assertEqual(status, dict(
            state="OPEN", draft=True, review="REVIEW_REQUIRED", head=tip, base="main",
            checks=dict(passing=3, failing=2, pending=2), failingChecks=["unit", "old"],
            pendingChecks=["approve", "e2e"], failedAt="2026-10-31T10:05:00Z",
            mergeable="MERGEABLE", requested=["tanuki"], threads=2, threadAt="2026-10-31T10:20:00Z",
            threadLatest="2026-10-31T10:30:00Z",
            openThreads=[dict(path="b.py", line=7, author="fox", text="Rename this")]))
        self.assertEqual(listed["unpushed"], 0)
        self.assertEqual(self.variables(self.glab_calls()[-1]), dict(path="group/sub/project", branch=task["branch"]))
        store = roost.Store(str(self.state))
        self.assertEqual(store.read(task["id"])["pr"], dict(number=4, url=url, state="OPEN", head=tip, base="main",
                                                            forge="gitlab"))
        # Changes asked for, conflicts, and more discussions than were asked for.
        merge_request.update(
            detailedMergeStatus="CONFLICT", conflicts=True, approvalsLeft=0, approvedBy=dict(nodes=[dict(username="fox")]),
            reviewers=dict(nodes=[dict(username="fox", mergeRequestInteraction=dict(reviewState="REQUESTED_CHANGES"))]),
            discussions=dict(pageInfo=dict(hasPreviousPage=True), nodes=[]), headPipeline=None)
        (self.glab_dir / "list.json").write_text(json.dumps([merge_request]))
        status = self.request("list", full=True)["result"][0]["prStatus"]
        self.assertEqual({key: status.get(key) for key in ("review", "mergeable", "requested", "threads", "checks")},
                         dict(review="CHANGES_REQUESTED", mergeable="CONFLICTING", requested=[], threads=2,
                              checks=dict(passing=0, failing=0, pending=0)))
        self.assertNotIn("threadAt", status)
        self.assertNotIn("openThreads", status)
        # Approved, while GitLab works out whether it conflicts.
        merge_request.update(detailedMergeStatus="CHECKING", conflicts=False, reviewers=dict(nodes=[]))
        (self.glab_dir / "list.json").write_text(json.dumps([merge_request]))
        status = self.request("list", full=True)["result"][0]["prStatus"]
        self.assertEqual((status["review"], status["mergeable"]), ("APPROVED", "UNKNOWN"))
        # A pipeline GitLab requires, missing or skipped, waits.
        for pipeline in (None, dict(status="SKIPPED", jobs=dict(nodes=[self.job("lint", "SKIPPED")])),
                         dict(status="RUNNING", jobs=dict(nodes=[self.job("lint", "RUNNING")]))):
            merge_request.update(detailedMergeStatus="CI_MUST_PASS", headPipeline=pipeline)
            (self.glab_dir / "list.json").write_text(json.dumps([merge_request]))
            status = self.request("list", full=True)["result"][0]["prStatus"]
            self.assertEqual(status["checks"]["pending"], 1, pipeline)
            self.assertEqual(status["pendingChecks"], ["lint"] if pipeline and pipeline["status"] == "RUNNING"
                             else ["pipeline"])
        merge_request.update(detailedMergeStatus="CHECKING")
        # More jobs than were asked for: the pipeline's status stands for the rest.
        for pipeline, counts, named in (("FAILED", dict(passing=1, failing=1, pending=0), "failingChecks"),
                                        ("RUNNING", dict(passing=1, failing=0, pending=1), "pendingChecks")):
            merge_request.update(headPipeline=dict(status=pipeline, jobs=dict(
                pageInfo=dict(hasNextPage=True), nodes=[self.job("lint", "SUCCESS")])))
            (self.glab_dir / "list.json").write_text(json.dumps([merge_request]))
            status = self.request("list", full=True)["result"][0]["prStatus"]
            self.assertEqual((status["checks"], status[named]), (counts, ["pipeline"]))
        # Merged, it is asked nothing more of its review.
        (self.glab_dir / "list.json").write_text(json.dumps([dict(merge_request, state="merged", headPipeline=None)]))
        status = self.request("list", full=True)["result"][0]["prStatus"]
        self.assertEqual(set(status), {"state", "draft", "review", "checks", "head", "base"})
        self.assertEqual(status["state"], "MERGED")

    def test_a_merge_request_gitlab_is_merging_is_not_closed(self):
        self.gitlab()
        task = self.create()
        tip = self.commit_in(task)
        self.push(task)
        (self.glab_dir / "list.json").write_text(json.dumps([dict(
            iid="4", webUrl=self.GITLAB_URL + "/-/merge_requests/4", state="locked", diffHeadSha=tip,
            sourceBranch=task["branch"], detailedMergeStatus="NOT_OPEN")]))
        listed = self.request("list", full=True)["result"][0]
        self.assertEqual((listed["prStatus"]["state"], listed["pr"]["state"]), ("OPEN", "OPEN"))

    def test_a_merge_request_gitlab_holds_for_what_roost_cant_show_is_not_to_merge(self):
        self.gitlab()
        task = self.create()
        tip = self.commit_in(task)
        self.push(task)
        for merge_status, mergeable in (("NEED_REBASE", "UNKNOWN"), ("BLOCKED_STATUS", "UNKNOWN"),
                                        ("STATUS_CHECKS_MUST_PASS", "UNKNOWN"), ("LOCKED_PATHS", "UNKNOWN"),
                                        # Each of these it shows otherwise, or says goes.
                                        ("MERGEABLE", "MERGEABLE"), ("DRAFT_STATUS", "MERGEABLE"),
                                        ("NOT_APPROVED", "MERGEABLE"), ("REQUESTED_CHANGES", "MERGEABLE"),
                                        ("DISCUSSIONS_NOT_RESOLVED", "MERGEABLE"), ("CI_STILL_RUNNING", "MERGEABLE")):
            with self.subTest(merge_status=merge_status):
                (self.glab_dir / "list.json").write_text(json.dumps([dict(
                    iid="4", webUrl=self.GITLAB_URL + "/-/merge_requests/4", state="opened", diffHeadSha=tip,
                    sourceBranch=task["branch"], detailedMergeStatus=merge_status)]))
                self.assertEqual(self.request("list", full=True)["result"][0]["prStatus"]["mergeable"], mergeable)

    def test_a_pipeline_that_lists_no_jobs_says_how_it_went_itself(self):
        self.gitlab()
        task = self.create()
        tip = self.commit_in(task)
        self.push(task)
        # As one GitLab refused for its configuration, or another CI reports to.
        for pipeline, counts in (("FAILED", dict(passing=0, failing=1, pending=0)),
                                 ("RUNNING", dict(passing=0, failing=0, pending=1)),
                                 ("SUCCESS", dict(passing=1, failing=0, pending=0))):
            with self.subTest(pipeline=pipeline):
                (self.glab_dir / "list.json").write_text(json.dumps([dict(
                    iid="4", webUrl=self.GITLAB_URL + "/-/merge_requests/4", state="opened", diffHeadSha=tip,
                    sourceBranch=task["branch"], detailedMergeStatus="MERGEABLE",
                    headPipeline=dict(status=pipeline, jobs=dict(nodes=[])))]))
                self.assertEqual(self.request("list", full=True)["result"][0]["prStatus"]["checks"], counts)

    def test_list_goes_on_past_an_answer_it_cant_read(self):
        self.gitlab()
        task = self.create()
        tip = self.commit_in(task)
        self.push(task)
        answer = self.root / "answer.json"
        (self.glab_dir / "glab").write_text("#!/bin/sh\ncat %s\n" % shlex.quote(str(answer)))
        for project in (dict(mergeRequests=None), dict(mergeRequests=dict(nodes=None)), {},
                        dict(mergeRequests=dict(nodes=[dict(iid="4", state="opened", reviewers=["fox"])])),
                        dict(mergeRequests=dict(nodes=[dict(iid="4", state="opened", diffHeadSha=tip, webUrl=4)]))):
            with self.subTest(project=project):
                answer.write_text(json.dumps(dict(data=dict(project=project))))
                reply = self.request("list", full=True)
                self.assertTrue(reply["ok"], reply)
                self.assertEqual([listed["id"] for listed in reply["result"]], [task["id"]])
                self.assertIn("unmerged commits", self.request("retire", id=task["id"])["error"])

    def test_retire_accepts_a_merge_request_gitlab_squashed(self):
        self.gitlab()
        task = self.create()
        tip = self.commit_in(task)
        self.push(task)
        self.git("merge", "--squash", task["branch"])
        self.git("commit", "-qm", "Squash (!4)")
        listed = self.glab_dir / "list.json"
        listed.write_text(json.dumps([dict(iid="4", webUrl=self.GITLAB_URL + "/-/merge_requests/4", state="opened",
                                           diffHeadSha=tip, sourceBranch=task["branch"])]))
        self.assertIn("unmerged commits", self.request("retire", id=task["id"])["error"])
        listed.write_text(json.dumps([dict(iid="4", webUrl=self.GITLAB_URL + "/-/merge_requests/4", state="merged",
                                           diffHeadSha=tip, sourceBranch=task["branch"])]))
        reply = self.request("retire", id=task["id"])
        self.assertTrue(reply["ok"], reply)
        self.assertEqual(self.git("branch", "--list", task["branch"]), "")

    def test_issues_lists_a_gitlab_projects_open_issues(self):
        self.gitlab()
        (self.glab_dir / "issues.json").write_text(json.dumps([
            dict(iid="12", title="CSV import crashes", description="x" * 7000, webUrl=self.GITLAB_URL + "/-/work_items/12",
                 labels=dict(nodes=[dict(title="bug"), dict(title="import")])),
            dict(iid="9", title="Docs", description=None, webUrl=self.GITLAB_URL + "/-/issues/9", labels=dict(nodes=[]))]))
        reply = self.request("issues", directory=str(self.repo))
        self.assertTrue(reply["ok"], reply)
        first, second = reply["result"]
        self.assertEqual((first["number"], first["labels"], first["forge"], len(first["body"])),
                         (12, ["bug", "import"], "gitlab", roost.ISSUE_BODY_LIMIT + 2))
        self.assertEqual(second, dict(number=9, title="Docs", body="", url=self.GITLAB_URL + "/-/issues/9",
                                      labels=[], forge="gitlab"))
        self.assertEqual(self.variables(self.glab_calls()[-1]), dict(path="group/sub/project"))

    def test_doctor_checks_glab_for_projects_on_gitlab(self):
        self.gitlab()
        name = "GitLab CLI · gitlab.example.invalid"
        checks = {check["name"]: check for check in self.request("doctor", projects=[str(self.repo)])["result"]}
        self.assertTrue(checks[name]["ok"], checks[name])
        self.assertIn("tanuki", checks[name]["detail"])
        self.assertTrue(checks[name]["optional"])
        (self.glab_dir / "signed-out").write_text("")
        checks = {check["name"]: check for check in self.request("doctor", projects=[str(self.repo)])["result"]}
        self.assertFalse(checks[name]["ok"])
        self.assertIn("glab auth login --hostname gitlab.example.invalid", checks[name]["hint"])
        # Without a project on GitLab, glab isn't asked about.
        self.assertFalse([check for check in self.request("doctor")["result"] if check["name"].startswith("GitLab")])
        (self.glab_dir / "glab").unlink()
        with patch.object(roost, "agent_path", lambda inherited: str(self.glab_dir)):
            checks = {check["name"]: check for check in self.request("doctor", projects=[str(self.repo)])["result"]}
        self.assertEqual((checks["GitLab CLI"]["ok"], checks["GitLab CLI"]["detail"]), (False, "not found"))
        self.assertIn("install glab", checks["GitLab CLI"]["hint"])

    def test_the_forge_is_the_one_origin_is_on(self):
        for url, location in (
                ("git@gitlab.com:group/project.git", ("gitlab.com", "group/project")),
                ("https://GitLab.example.com:8443/a/b/c.git/", ("gitlab.example.com:8443", "a/b/c")),
                ("ssh://git@gitlab.example.com:2222/a/b.git", ("gitlab.example.com", "a/b")),
                ("https://github.com/octo/repo", ("github.com", "octo/repo")),
                ("https://gitlab.com", ("gitlab.com", None)),
                ("/srv/git/repo.git", (None, None)),
                ("file:///srv/git/repo.git", (None, None)),
                ("../repo", (None, None))):
            with self.subTest(url=url):
                self.assertEqual(roost.remote_location(url), location)

        def forge(url, said=None):
            self.git("remote", "set-url", "origin", url)
            if said:
                self.git("config", "roost.forge", said)
            else:
                roost.git(self.repo, "config", "--unset-all", "roost.forge", check=False)
            roost.forge_for.cache_clear()
            found = roost.forge_for(str(self.repo))
            return found.name, found.host, getattr(found, "project", None)

        self.git("remote", "add", "origin", "https://github.com/octo/repo.git")
        self.assertEqual(forge("https://github.com/octo/repo.git"), ("GitHub", "github.com", None))
        self.assertEqual(forge("git@gitlab.com:group/project.git"), ("GitLab", "gitlab.com", "group/project"))
        self.assertEqual(forge("https://gitlab-ce.example.com/a/b"), ("GitLab", "gitlab-ce.example.com", "a/b"))
        # A server whose name doesn't say, and one whose name misleads.
        self.assertEqual(forge("https://git.example.com/a/b", "gitlab"), ("GitLab", "git.example.com", "a/b"))
        self.assertEqual(forge("https://gitlab.example.com/a/b", "GitHub"), ("GitHub", "gitlab.example.com", None))
        self.assertEqual(forge("https://git.example.com/mygitlab/b"), ("GitHub", "git.example.com", None))
        self.git("remote", "remove", "origin")
        roost.forge_for.cache_clear()
        self.assertEqual(roost.forge_for(str(self.repo)).name, "GitHub")

    def test_search_finds_a_retired_tasks_conversation_under_its_project(self):
        task = self.create(name="fix parser")
        record = roost.Store(str(self.state)).read(task["id"])
        home = self.root / "home"
        folder = home / ".claude/projects" / claude_folder(task["worktree"])
        folder.mkdir(parents=True)
        (folder / (record["agentSession"] + ".jsonl")).write_text(json.dumps(
            {"type": "user", "timestamp": "2026-10-01T10:00:00Z", "cwd": task["worktree"],
             "message": {"role": "user", "content": "Fix the parser"}}) + "\n")
        self.request("stop", id=task["id"])
        self.wait_for_pane_exit(task)
        self.assertTrue(self.request("retire", id=task["id"])["ok"])
        with patch.dict(os.environ, HOME=str(home)):
            found = self.request("search", query="parser")["result"]["tasks"]
        self.assertEqual([(t["name"], t["repo"], t.get("past")) for t in found],
                         [("fix parser", task["repo"], True)])

    def test_list_and_inspect_show_the_agents_latest_reply_without_saving_it(self):
        task = self.create()
        record = roost.Store(str(self.state)).read(task["id"])
        home = self.root / "home"
        folder = home / ".claude/projects" / claude_folder(task["worktree"])
        folder.mkdir(parents=True)
        (folder / (record["agentSession"] + ".jsonl")).write_text(
            json.dumps({"message": {"role": "assistant", "content": [{"type": "text", "text": "x" * 3000}]}}) + "\n")
        with patch.dict(os.environ, HOME=str(home)):
            listed = self.request("list", full=True)["result"][0]
            inspected = self.request("inspect", id=task["id"])["result"]
            plain = self.request("list")["result"][0]
        for shown in (listed, inspected):
            self.assertTrue(shown["lastMessage"].startswith("x" * 2000))
            self.assertLess(len(shown["lastMessage"]), 2010)
        self.assertNotIn("lastMessage", plain)
        self.assertNotIn("lastMessage", roost.Store(str(self.state)).read(task["id"]))
        # No transcript: the request still succeeds, with no field.
        self.assertNotIn("lastMessage", self.request("list", full=True)["result"][0])

    def test_a_line_nested_too_deep_to_read_in_a_transcript_does_not_end_the_listing(self):
        # JSON, as a tool's input two thousand lists deep, which the
        # agent's transcript records and Python refuses to read.
        task = self.create()
        other = self.create(name="other")
        record = roost.Store(str(self.state)).read(task["id"])
        home = self.root / "home"
        folder = home / ".claude/projects" / claude_folder(task["worktree"])
        folder.mkdir(parents=True)
        (folder / (record["agentSession"] + ".jsonl")).write_text(
            json.dumps({"message": {"role": "assistant", "content": [{"type": "text", "text": "Done."}]}}) + "\n"
            + '{"type":"assistant","message":{"role":"assistant","content":[{"type":"tool_use","input":%s}]}}\n'
            % ("[" * 2000 + "]" * 2000))
        with patch.dict(os.environ, HOME=str(home)):
            listed = self.request("list", full=True)
            inspected = self.request("inspect", id=task["id"])
        self.assertTrue(listed["ok"], listed)
        self.assertEqual({shown["id"] for shown in listed["result"]}, {task["id"], other["id"]})
        self.assertTrue(inspected["ok"], inspected)
        self.assertEqual(inspected["result"]["lastMessage"], "Done.")

    def test_a_pi_session_that_is_a_fifo_does_not_hold_the_listing(self):
        # As the record of an older helper may have it, which kept
        # whatever Pi's hook named: opening it would wait for a writer.
        task = self.create()
        fifo = self.root / "session.jsonl"
        os.mkfifo(fifo)
        store = roost.Store(str(self.state))
        record = store.read(task["id"])
        record.update(agent="pi", agentSession=str(fifo))
        record.pop("lastReply", None)
        store.save(record)
        replies = []
        thread = threading.Thread(target=lambda: replies.append(self.request("list", full=True)), daemon=True)
        thread.start()
        thread.join(8)
        held = thread.is_alive()
        # Let it go, so the test ends.
        with open(os.open(fifo, os.O_RDWR | os.O_NONBLOCK), "w") as out:
            out.write("{}\n")
        thread.join(10)
        self.assertFalse(held, "the listing still waited on the session file after eight seconds")
        self.assertTrue(replies[0]["ok"], replies)
        self.assertNotIn("lastMessage", replies[0]["result"][0])

    def test_the_reply_claude_reports_is_the_latest_reply(self):
        # Claude's Stop event carries the turn's reply, so no transcript is read.
        task = self.create()
        self.assertTrue(self.request("send", id=task["id"], text="hello")["ok"])
        self.wait(task, "ready", "Stop")
        store = roost.Store(str(self.state))
        self.assertEqual(store.read(task["id"])["lastReply"], "PROMPT hello")
        listed = self.request("list", full=True)["result"][0]
        self.assertEqual(listed["lastMessage"], "PROMPT hello")
        # It stays on the host.
        self.assertNotIn("lastReply", listed)
        self.assertNotIn("lastReply", self.request("inspect", id=task["id"])["result"])
        # A new turn has no reply yet: the transcript, here none, says what is newest.
        roost.update_hook(store, task["id"], dict(hook_event_name="UserPromptSubmit"), task["runId"])
        self.assertNotIn("lastMessage", self.request("list", full=True)["result"][0])
        roost.update_hook(store, task["id"], dict(hook_event_name="Stop", last_assistant_message="y" * 3000),
                          task["runId"])
        reply = self.request("list", full=True)["result"][0]["lastMessage"]
        self.assertEqual((reply[:2000], reply[2000:]), ("y" * 2000, "…"))
        # Cut where a space follows, it still says it was cut.
        roost.update_hook(store, task["id"], dict(hook_event_name="Stop",
                                                  last_assistant_message="y" * 2000 + " " + "z" * 100),
                          task["runId"])
        reply = self.request("list", full=True)["result"][0]["lastMessage"]
        self.assertEqual((reply[:2000], reply[2000:]), ("y" * 2000, "…"))

    def test_what_you_last_said_is_kept_for_the_panel_but_not_the_first_prompt(self):
        # Claude's UserPromptSubmit carries the prompt. The first is the
        # task's own, which the panel shows already.
        task = self.create(prompt="Fix the parser")
        self.wait(task, "ready", "Stop")
        store = roost.Store(str(self.state))
        self.assertIsNone(store.read(task["id"]).get("lastPrompt"))
        hook = lambda **fields: roost.update_hook(store, task["id"], dict(hook_event_name="UserPromptSubmit",
                                                                          **fields), task["runId"])
        hook(prompt="  Now add a test\n")
        roost.update_hook(store, task["id"], dict(hook_event_name="Stop", last_assistant_message="Added"),
                          task["runId"])
        # Emacs shows it as is.
        self.assertEqual(self.request("list")["result"][0]["lastPrompt"], "Now add a test")
        self.assertEqual(self.request("inspect", id=task["id"])["result"]["lastPrompt"], "Now add a test")
        # A background task's notice isn't yours, so yours stays.
        hook(prompt="<task-notification>\n<status>completed</status>\n</task-notification>")
        self.assertEqual(store.read(task["id"])["lastPrompt"], "Now add a test")
        hook(prompt="y" * 3000)
        said = store.read(task["id"])["lastPrompt"]
        self.assertEqual((said[:2000], said[2000:]), ("y" * 2000, "…"))
        # Back to the first prompt, or no words at all: nothing more to remind you of.
        hook(prompt="Fix the parser")
        self.assertIsNone(store.read(task["id"])["lastPrompt"])
        hook(prompt="Again")
        hook()
        self.assertIsNone(store.read(task["id"])["lastPrompt"])

    def test_a_notice_older_hooks_took_for_your_prompt_is_put_right_from_the_transcript(self):
        # A task's hooks call the helper that launched its agent, and older
        # ones recorded a background task's notice as your prompt.
        task = self.create(prompt="Fix the parser")
        self.wait(task, "ready", "Stop")
        store = roost.Store(str(self.state))
        transcript = self.root / "conversation.jsonl"
        notice = "<task-notification>\n<status>completed</status>\n</task-notification>"
        said = lambda role, content, **fields: dict(type=role, message=dict(role=role, content=content), **fields)
        reply = said("assistant", [dict(type="text", text="x" * 1000)])

        def recorded(entries):
            transcript.write_text("".join(json.dumps(entry) + "\n" for entry in entries))
            record = store.read(task["id"])
            record.update(transcript=str(transcript), lastPrompt=notice)
            store.save(record)

        recorded([said("user", "Fix the parser"), reply,
                  said("user", [dict(type="text", text="Now add a test")]),
                  said("assistant", [dict(type="tool_use", id="t1", name="Bash", input={})]),
                  said("user", [dict(type="tool_result", tool_use_id="t1", content="ok")]),
                  said("user", "Caveat: the messages below", isMeta=True),
                  said("user", "Explore the tests", isSidechain=True),
                  said("user", [dict(type="text", text="[Request interrupted by user]")]),
                  said("user", notice), reply]
                 # Further back than the reply is looked for.
                 + [reply] * 300)
        self.assertEqual(self.request("list")["result"][0]["lastPrompt"], "Now add a test")
        # It is kept, so the transcript need not be read again.
        transcript.unlink()
        self.assertEqual(store.read(task["id"])["lastPrompt"], "Now add a test")
        # Your first prompt is the task's own, which the panel shows already.
        recorded([said("user", "Fix the parser"), said("user", notice)])
        self.assertIsNone(self.request("inspect", id=task["id"])["result"]["lastPrompt"])
        recorded([said("user", notice)])
        self.assertIsNone(self.request("list")["result"][0]["lastPrompt"])
        record = store.read(task["id"])
        record.update(lastPrompt=notice, transcript=str(self.root / "missing.jsonl"))
        store.save(record)
        self.assertIsNone(self.request("list")["result"][0]["lastPrompt"])
        # Prompts of yours stay as they are.
        hook = lambda prompt: roost.update_hook(store, task["id"], dict(hook_event_name="UserPromptSubmit",
                                                                        prompt=prompt), task["runId"])
        hook("Now the docs")
        self.assertEqual(self.request("list")["result"][0]["lastPrompt"], "Now the docs")

    def test_lines_are_read_backwards_whole(self):
        path = self.root / "lines"
        read = lambda limit, chunk: [line for line in roost.lines_backwards(path, limit, chunk) if line]
        for data in (b"", b"one", b"one\ntwo\n", b"one\ntwo\nthree", b"one\n" + b"x" * 50 + b"\ntwo",
                     b"y" * 50 + b"\n\n" + b"x" * 50 + b"\n"):
            path.write_bytes(data)
            for chunk in (1, 2, 4, 100):
                self.assertEqual(read(1000, chunk), [line for line in reversed(data.split(b"\n")) if line])
        # The last LIMIT bytes may start mid-line, so their first is left out.
        path.write_bytes(b"one\ntwo\nthree\n")
        self.assertEqual(read(8, 3), [b"three"])
        self.assertEqual(read(10, 3), [b"three"])
        self.assertEqual(read(11, 3), [b"three", b"two"])

    def test_claudes_transcript_is_read_where_claude_says_it_is(self):
        task = self.create()
        store = roost.Store(str(self.state))
        transcript = self.root / "elsewhere" / "conversation.jsonl"
        transcript.parent.mkdir()
        roost.update_hook(store, task["id"], dict(hook_event_name="UserPromptSubmit", session_id="s1",
                                                  transcript_path=str(transcript)), task["runId"])
        record = store.read(task["id"])
        self.assertEqual(record["transcript"], str(transcript))
        since = roost.parse_time(record["updatedAt"])
        transcript.write_text("\n".join(json.dumps(entry) for entry in (
            {"type": "assistant", "timestamp": since.isoformat(),
             "message": {"role": "assistant", "content": [{"type": "text", "text": "Working on it"}]}},
            {"type": "user", "timestamp": (since + datetime.timedelta(seconds=1)).isoformat(),
             "message": {"role": "user", "content": [{"type": "text", "text": "[Request interrupted by user]"}]}},
        )) + "\n")
        listed = self.request("list", full=True)["result"][0]
        self.assertEqual((listed["status"], listed["lastEvent"], listed["lastMessage"]),
                         ("ready", "Interrupt", "Working on it"))
        self.assertNotIn("transcript", listed)
        # /clear starts a new conversation, with no reply of its own yet.
        roost.update_hook(store, task["id"], dict(hook_event_name="Stop", last_assistant_message="Done"), task["runId"])
        roost.update_hook(store, task["id"], dict(hook_event_name="SessionStart", source="clear", session_id="s2",
                                                  transcript_path=str(self.root / "s2.jsonl")), task["runId"])
        record = store.read(task["id"])
        self.assertEqual((record["lastReply"], record["transcript"], record["agentSession"]),
                         (None, str(self.root / "s2.jsonl"), "s2"))

    def test_bad_base_and_missing_executable_report_errors_without_touching_repo(self):
        response = self.request("create", directory=str(self.repo), name="bad", base="missing-ref", socket=self.socket)
        self.assertEqual(response, dict(ok=False, error="No branch, tag or commit named 'missing-ref' to start from"))
        # A prompt too long to be an argument, which Linux refuses, is refused
        # before anything is created.
        response = self.request("create", directory=str(self.repo), name="huge", socket=self.socket,
                                prompt="é" * 70000)
        self.assertEqual(response, dict(ok=False, error="The prompt is 137 KB, and an agent can start with at most "
                                                        "120 KB; start it with less and send the rest once it runs"))
        self.assertEqual(self.git("branch", "--list", "roost/*"), "")
        # A new repository: Git would say only "Needed a single revision".
        empty = self.root / "empty"
        empty.mkdir()
        roost.git(empty, "init", "-b", "main")
        response = self.request("create", directory=str(empty), name="scaffold", socket=self.socket)
        self.assertFalse(response["ok"])
        self.assertIn("has no commits yet", response["error"])
        response = self.request("create", directory=str(self.repo), name="bad executable", socket=self.socket,
                                command=["/does/not/exist"])
        self.assertTrue(response["ok"])
        self.wait(response["result"], "failed")
        self.assertEqual(self.git("status", "--porcelain"), "")

    # Git states × the helper's actions. Each cell ends one of three ways:
    # it does the right thing; it refuses, naming the way forward, and
    # changes nothing; or a discard loses just what its dry run counted.
    # Ignored files in a task's worktree are the exception for now: merging,
    # retiring or discarding the task deletes them uncounted.
    MATRIX = ("list", "dry run", "pr", "stop", "resume", "update", "merge", "squash", "retire", "discard", "forget")
    # Those that change the task when they go through.
    CHANGING = ("update", "merge", "squash", "retire", "discard", "forget")

    def checkout_files(self, path):
        """Every file in the checkout at PATH but Git's own, with what it
        holds, or None when the checkout is gone."""
        path = Path(path)
        if not path.is_dir():
            return None
        files = {}
        for folder, folders, names in os.walk(path):
            # A link to a folder is listed among them, and not followed.
            names += [name for name in folders if (Path(folder) / name).is_symlink()]
            folders[:] = [name for name in folders if name != ".git" and not (Path(folder) / name).is_symlink()]
            for name in names:
                file = Path(folder) / name
                if name != ".git":
                    files[str(file.relative_to(path))] = os.readlink(file) if file.is_symlink() else file.read_bytes()
        return files

    def kept_state(self, task):
        """What Git keeps of the task's worktree beside it, as when its
        folder is missing: every file, as a rebase's autostash, but its
        index, which `git status` may refresh, for whose entries, and the
        notes Git makes as it undoes a merge a hook refused, ORIG_HEAD and
        its reflog's new lines; or None."""
        worktree = Path(task["worktree"]).resolve()
        for gitdir, path in roost.linked_worktrees(task["repo"]):
            if gitdir.name == worktree.name or Path(path).resolve() == worktree:
                files = {name: data for name, data in self.checkout_files(gitdir).items()
                         if name not in ("index", "ORIG_HEAD") and not name.startswith("logs/")}
                entries = roost.git(task["repo"], "ls-files", "--stage", check=False,
                                    env=dict(os.environ, GIT_INDEX_FILE=str(gitdir / "index"))).stdout
                return files, entries
        return None

    def git_state(self, task):
        """What a refusal leaves as it was: the refs and worktrees of the
        task's repository, its primary checkout and the task's worktree,
        file by file and as Git sees them, what Git keeps of that worktree,
        and the task's record and agent."""
        record = roost.Store(str(self.state)).recorded(task["id"])
        pane = record and (roost.pane_inventory(self.socket) or {}).get(record.get("paneId"))

        def checkout(path):
            files = self.checkout_files(path)
            return files, files is not None and roost.git(path, "--no-optional-locks", "status", "--porcelain", "-b",
                                                          "--ignored").stdout
        return dict(refs=self.git("for-each-ref", "--format=%(refname) %(objectname)", cwd=task["repo"]),
                    worktrees=self.git("worktree", "list", "--porcelain", cwd=task["repo"]),
                    primary=checkout(task["repo"]), worktree=checkout(task["worktree"]), kept=self.kept_state(task),
                    record=record, agent=bool(pane and not pane["dead"]))

    def cell(self, task, action, expected):
        """Run ACTION, one of MATRIX, on TASK, and check that it ends as
        EXPECTED: True for the right thing, or else what its refusal says."""
        store = roost.Store(str(self.state))
        record = store.read(task["id"])
        repo, wt, integration = record["repo"], Path(record["worktree"]), record["integrationBranch"]
        if action in ("resume", "forget"):
            # Each refuses a running agent, whatever Git's state.
            self.request("stop", id=task["id"])
        before = self.git_state(record)
        tip = roost.branch_tip(record)
        head = roost.read_git(wt, "rev-parse", "-q", "--verify", "HEAD").stdout.strip() if wt.is_dir() else ""
        here = roost.current_branch(repo) == integration
        told = None
        if action == "list":
            reply = self.request("list", full=True)
        elif action in ("dry run", "discard"):
            reply = self.request("discard", id=task["id"], dryRun=True)
            if action == "discard" and reply["ok"]:
                told = reply["result"]["discard"]
                reply = self.request("discard", id=task["id"], expect=told["commit"])
        elif action == "pr":
            reply = self.request("pr", id=task["id"], title="Matrix")
        elif action == "squash":
            reply = self.request("merge", id=task["id"], style="squash")
        else:
            reply = self.request(action, id=task["id"])
        if expected is not True:
            self.assertFalse(reply["ok"], reply)
            self.assertIn(expected, reply["error"])
            self.assertEqual(self.git_state(record), before, "refused, but changed something: " + reply["error"])
            return
        self.assertTrue(reply["ok"], reply)
        after = self.git_state(record)
        if not (action in ("merge", "squash") and here):
            self.assertEqual(after["primary"], before["primary"])
        if action not in self.CHANGING or action == "forget":
            self.assertEqual((after["refs"], after["worktrees"], after["worktree"]),
                             (before["refs"], before["worktrees"], before["worktree"]))
        if action in ("merge", "squash", "retire", "discard"):
            self.assertFalse(wt.exists())
            self.assertFalse(roost.ref_exists(repo, record["branch"]))
            self.assertIsNone(store.recorded(task["id"]))
        if action == "list":
            self.assertIn(task["id"], [listed["id"] for listed in reply["result"]])
        elif action == "dry run":
            self.assertIn("commits", reply["result"]["discard"])
        elif action == "stop":
            self.assertFalse(after["agent"])
        elif action == "resume":
            self.wait(task, "ready")
            self.assertTrue(self.git_state(record)["agent"])
        elif action == "update":
            self.assertTrue(roost.is_ancestor(repo, "refs/heads/" + integration, self.git("rev-parse", "HEAD", cwd=wt)))
        elif action in ("merge", "squash"):
            # The task's files as it left them, and its commits too unless squashed.
            mine = self.git("diff", "--name-only", record["baseCommit"], tip, cwd=repo).split()
            self.assertEqual(self.git("diff", tip, "refs/heads/" + integration, "--", *mine, cwd=repo), "")
            self.assertTrue(action == "squash" or roost.is_ancestor(repo, tip, "refs/heads/" + integration))
        elif action == "retire":
            self.assertEqual(self.git("rev-list", tip, "--not", "--all", cwd=repo), "")
        elif action == "discard":
            lost = self.git("rev-list", "--count", *{tip, head} - {None, ""}, "--not", "--all", cwd=repo)
            self.assertEqual(int(lost), told["commits"])
        elif action == "forget":
            self.assertIsNone(store.recorded(task["id"]))

    def matrix(self, setup, cells):
        """CELLS, {action: what `cell` expects of it}, each run on a task in
        the Git state SETUP returns one in. A task serves until a cell goes
        through and changes it, or fails."""
        task = None
        for action in sorted(cells, key=lambda action: (cells[action] is True and action in self.CHANGING,
                                                        self.MATRIX.index(action))):
            task = task or setup()
            passed = False
            with self.subTest(action=action):
                self.cell(task, action, cells[action])
                passed = True
            if not passed or (cells[action] is True and action in self.CHANGING):
                task = None

    def worked(self, name="task", **args):
        """A new task with a commit of its own."""
        task = self.create(name=name, **args)
        self.commit_in(task, "work-" + task["id"][:6])
        return task

    def clone(self, name, *flags):
        """A clone of the repository, three commits along, made with FLAGS."""
        for number in range(3):
            (self.repo / "hello").write_text("v%d\n" % number)
            self.git("commit", "-qam", "v%d" % number)
        self.git("config", "uploadpack.allowFilter", "true")
        clone = self.root / name
        roost.git(self.root, "clone", "-q", *flags, "file://" + str(self.repo), str(clone))
        for key, value in (("user.name", "Roost Test"), ("user.email", "roost@example.invalid"),
                           ("commit.gpgsign", "false")):
            self.git("config", key, value, cwd=clone)
        return clone

    def test_git_states_a_bare_repository_with_worktrees(self):
        bare = self.root / "bare.git"
        roost.git(self.root, "clone", "-q", "--bare", str(self.repo), str(bare))
        checkout = self.root / "main"
        roost.git(bare, "worktree", "add", "-q", str(checkout), "main")
        reply = self.request("create", directory=str(checkout), name="bare", socket=self.socket)
        self.assertFalse(reply["ok"])
        self.assertIn("is a worktree of the bare repository", reply["error"])
        self.assertIn("start tasks from a clone that isn't bare", reply["error"])
        self.assertEqual(self.git("branch", "--list", "roost/*", cwd=bare), "")
        self.assertEqual(len(roost.worktree_branches(bare)), 2)

    def test_git_states_a_shallow_or_partial_clone(self):
        for flags in (("--depth", "1"), ("--filter=blob:none",)):
            with self.subTest(flags=flags):
                clone = self.clone("clone" + flags[0], *flags)

                def moved_on():
                    task = self.worked(directory=str(clone))
                    # Upstream moves on, and the clone pulls it.
                    (self.repo / ("upstream-" + task["id"])).write_text("upstream\n")
                    self.git("add", ".")
                    self.git("commit", "-qm", "Upstream")
                    self.git("pull", "-q", "--no-rebase", cwd=clone)
                    return task
                self.matrix(moved_on, {"list": True, "dry run": True, "stop": True, "resume": True, "update": True,
                                       "merge": True, "squash": True, "retire": "unmerged commits", "discard": True})

    def test_git_states_a_shallow_clone_without_the_history_to_merge(self):
        clone = self.clone("clone", "--depth", "1")

        def cut_off():
            task = self.worked(directory=str(clone))
            # Upstream moves on, and the clone fetches only its tip, which
            # has no history here in common with the task.
            (self.repo / ("upstream-" + task["id"])).write_text("upstream\n")
            self.git("add", ".")
            self.git("commit", "-qm", "Upstream")
            self.git("fetch", "-q", "--depth", "1", "origin", "main", cwd=clone)
            self.git("reset", "-q", "--hard", "FETCH_HEAD", cwd=clone)
            return task
        unshallow = "fetch it with git fetch --unshallow"
        self.matrix(cut_off, {"list": True, "dry run": True, "update": unshallow, "merge": unshallow,
                              "squash": unshallow, "retire": "unmerged commits", "discard": True})

    def test_git_states_a_sparse_checkout(self):
        for folder in ("app", "docs"):
            (self.repo / folder).mkdir()
            (self.repo / folder / "file").write_text(folder + "\n")
        self.git("add", ".")
        self.git("commit", "-qm", "Folders")
        self.git("sparse-checkout", "set", "app")

        def widened():
            task = self.create(name="sparse")
            wt = Path(task["worktree"])
            # Git makes its worktree sparse too; its agent widens it.
            self.assertFalse((wt / "docs").exists())
            self.git("sparse-checkout", "disable", cwd=wt)
            (wt / "docs" / "file").write_text(task["id"] + "\n")
            self.git("commit", "-qam", "Docs", cwd=wt)
            return task
        self.matrix(widened, {"list": True, "dry run": True, "stop": True, "resume": True, "update": True,
                              "merge": True, "squash": True, "retire": "unmerged commits", "discard": True})
        self.assertFalse((self.repo / "docs").exists())

    def test_git_states_a_locked_worktree(self):
        def locked():
            task = self.worked()
            self.git("worktree", "lock", "--reason", "on a removable drive", task["worktree"])
            return task
        unlock = "locked (on a removable drive); unlock it with git worktree unlock"
        # Discarding a task removes its worktree whatever holds it.
        self.matrix(locked, {"list": True, "dry run": True, "stop": True, "resume": True, "update": True,
                             "merge": unlock, "squash": unlock, "retire": unlock, "discard": True})

        # Its folder missing, as on a drive not mounted, while Git keeps it,
        # locked or not: Git can't delete a branch a worktree it keeps holds.
        def missing(lock):
            task = self.worked()
            if lock:
                self.git("worktree", "lock", "--reason", "on a removable drive", task["worktree"])
            shutil.rmtree(task["worktree"])
            return task
        unlock = ("locked (on a removable drive), and its folder is missing; reconnect it, or unlock it with "
                  "git worktree unlock")
        self.matrix(lambda: missing(True), {"list": True, "dry run": True, "stop": True, "merge": unlock,
                                            "squash": unlock, "retire": unlock, "discard": True})
        self.matrix(lambda: missing(False), {"list": True, "dry run": True, "stop": True, "merge": True,
                                             "squash": True, "retire": "unmerged commits", "discard": True})
        # One back while it merges, with work in it, stays as it is.
        task = self.worked()
        wt, aside = Path(task["worktree"]), self.root / "aside"
        os.rename(wt, aside)
        (aside / "draft").write_text("not committed\n")
        stop = roost.stop

        def back(*args):
            os.rename(aside, wt)
            return stop(*args)
        with patch.object(roost, "stop", back):
            self.assertIn("checked out in another worktree", self.request("merge", id=task["id"])["error"])
        self.assertEqual((wt / "draft").read_text(), "not committed\n")
        self.assertEqual(self.git("status", "--porcelain", cwd=wt), "?? draft")

    def test_git_states_a_moved_worktree(self):
        def moved():
            task = self.worked()
            self.git("worktree", "move", task["worktree"], str(self.root / ("moved " + task["id"])))
            return task
        back = "The task's worktree was moved; move it back with git worktree move"
        self.matrix(moved, {"list": True, "dry run": back, "pr": back, "stop": True, "resume": back, "update": back,
                            "merge": back, "squash": back, "retire": back, "discard": back, "forget": True})
        task = moved()
        self.git("worktree", "move", str(self.root / ("moved " + task["id"])), task["worktree"])
        self.assertTrue(self.request("merge", id=task["id"])["ok"])

        # Moved off the task's branch, before or after.
        def moved_off(detach):
            task = self.worked()
            self.git(*(("checkout", "-q", "--detach") if detach else ("switch", "-q", "-c", "off-" + task["id"])),
                     cwd=task["worktree"])
            self.git("worktree", "move", task["worktree"], str(self.root / ("moved " + task["id"])))
            return task
        for detach in (True, False):
            with self.subTest(detach=detach):
                self.matrix(lambda: moved_off(detach), {"dry run": back, "merge": back, "retire": back,
                                                        "discard": back})

        # Moved to a drive that was then unmounted.
        def moved_away():
            task = self.worked()
            drive = self.root / ("drive " + task["id"])
            drive.mkdir()
            self.git("worktree", "move", task["worktree"], str(drive / "task"))
            drive.rename(self.root / ("unmounted " + task["id"]))
            return task
        away = "which is missing; reconnect it and move it back with git worktree move"
        self.matrix(moved_away, {"list": True, "dry run": away, "stop": True, "resume": away, "update": away,
                                 "merge": away, "squash": away, "retire": away, "discard": away})
        # A branch you checked out in the primary checkout is no worktree
        # moved, but Git won't delete it there either.
        def in_the_primary():
            roost.git(self.repo, "switch", "-q", "main", check=False)
            task = self.worked()
            self.git("worktree", "remove", task["worktree"])
            self.git("switch", "-q", task["branch"])
            return task
        there = "is checked out in the primary checkout %s; switch to another branch there" % os.path.realpath(
            self.repo)
        self.matrix(in_the_primary, {"list": True, "dry run": there, "stop": True, "merge": there,
                                     "squash": there, "retire": there, "discard": there})
        self.git("switch", "-q", "main")

    def test_git_states_worktrees_git_keeps_relative_paths_to(self):
        if (roost.version_of(self.git("--version")) or (0, 0)) < (2, 48):
            self.skipTest("worktree.useRelativePaths needs Git 2.48")
        self.git("config", "worktree.useRelativePaths", "true")

        def moved():
            task = self.worked()
            self.git("worktree", "move", task["worktree"], str(self.root / ("moved " + task["id"])))
            return task

        def missing():
            task = self.worked()
            shutil.rmtree(task["worktree"])
            return task
        back = "The task's worktree was moved; move it back with git worktree move"
        self.matrix(moved, {"dry run": back, "merge": back, "discard": back})
        self.matrix(missing, {"dry run": True, "merge": True, "discard": True})

    def test_git_states_a_task_branch_renamed_in_its_worktree(self):
        def renamed():
            task = self.worked()
            self.git("branch", "-m", task["branch"], "renamed-" + task["id"], cwd=task["worktree"])
            return task
        back = "if you renamed the branch, rename it back with git branch -m renamed-"
        # The branch it was renamed to keeps its commits, whatever happens to the task.
        self.matrix(renamed, {"list": True, "dry run": True, "pr": back, "stop": True, "resume": True, "update": back,
                              "merge": back, "squash": back, "retire": back, "discard": True})

    def test_git_states_an_operation_under_way_in_a_worktree(self):
        def under_way(command):
            task = self.worked()
            wt, mine = Path(task["worktree"]), "work-" + task["id"][:6]
            if command == "bisect":
                self.commit_in(task, "more-" + task["id"][:6])
                self.git("bisect", "start", "HEAD", task["baseCommit"], cwd=wt)
            elif command == "rebase":
                # Onto main, which has the task's file too, otherwise.
                (self.repo / mine).write_text("main\n")
                self.git("add", ".")
                self.git("commit", "-qm", "Main's own")
                self.assertTrue(roost.git(wt, "rebase", "main", check=False).returncode)
            elif command == "cherry-pick":
                # Two commits picked from another branch; the task has the
                # first already, so Git stops there with nothing to resolve.
                self.git("switch", "-q", "-c", "side-" + task["id"])
                for name in (mine, "other-" + task["id"]):
                    (self.repo / name).write_text(mine + "\n")
                    self.git("add", ".")
                    self.git("commit", "-qm", name)
                self.git("switch", "-q", "main")
                self.assertTrue(roost.git(wt, "cherry-pick", "side-%s~1" % task["id"], "side-" + task["id"],
                                          check=False).returncode)
                self.assertEqual(self.git("status", "--porcelain", cwd=wt), "")
            elif command == "revert":
                (wt / mine).write_text("changed since\n")
                self.git("commit", "-qam", "Changed since", cwd=wt)
                self.assertTrue(roost.git(wt, "revert", "--no-edit", "HEAD~1", check=False).returncode)
            return task
        for command, says in (("bisect", "git bisect is under way in the task's worktree; end it with git bisect reset"),
                              ("rebase", "finish it with git rebase --continue, or undo it with git rebase --abort"),
                              ("cherry-pick", "finish it with git cherry-pick --continue"),
                              ("revert", "finish it with git revert --continue")):
            with self.subTest(command=command):
                self.matrix(lambda: under_way(command),
                            {"list": True, "dry run": True, "pr": says, "stop": True, "resume": True, "update": says,
                             "merge": says, "squash": says, "retire": says, "discard": True})

    def test_git_states_the_primary_checkout_rebasing_the_integration_branch(self):
        self.git("switch", "-q", "-c", "upstream")
        (self.repo / "hello").write_text("upstream\n")
        self.git("commit", "-qam", "Upstream")
        self.git("switch", "-q", "main")
        (self.repo / "hello").write_text("main\n")
        self.git("commit", "-qam", "Main")

        def rebasing():
            roost.git(self.repo, "rebase", "--abort", check=False)
            task = self.worked()
            self.assertTrue(roost.git(self.repo, "rebase", "upstream", check=False).returncode)
            return task
        under_way = "A rebase of main is under way in %s; finish or undo it there" % os.path.realpath(self.repo)
        self.matrix(rebasing, {"list": True, "dry run": True, "stop": True, "resume": True, "update": under_way,
                               "merge": under_way, "squash": under_way, "retire": "unmerged commits",
                               "discard": True})
        # Nothing stands in the way of finishing it.
        (self.repo / "hello").write_text("both\n")
        self.git("add", "hello")
        roost.execute(["git", "-C", str(self.repo), "-c", "core.editor=true", "rebase", "--continue"])
        self.assertEqual(roost.current_branch(self.repo), "main")

    def test_git_states_ignored_files_a_merge_would_write_over(self):
        (self.repo / ".gitignore").write_text(".env\nbuild\n")
        self.git("add", ".")
        self.git("commit", "-qm", "Ignore .env and build")
        (self.repo / ".env").write_text("SECRET=mine\n")

        def tracks_env():
            task = self.create(name="tracks .env")
            wt = Path(task["worktree"])
            (wt / ".env").write_text("SECRET=example\n")
            self.git("add", "-f", ".env", cwd=wt)
            self.git("commit", "-qm", "Track .env", cwd=wt)
            return task
        aside = ("Merging would overwrite .env in the primary checkout %s, a file Git ignores and so replaces "
                 "without asking; move it aside, then merge again" % os.path.realpath(self.repo))
        self.matrix(tracks_env, {"list": True, "dry run": True, "update": True, "merge": aside, "squash": aside,
                                 "retire": "unmerged commits", "discard": True})
        # An ignored file where the task's work needs a folder goes too.
        (self.repo / "build").write_text("my notes\n")
        task = self.create(name="adds build/")
        (Path(task["worktree"]) / "build").mkdir()
        (Path(task["worktree"]) / "build" / "out").write_text("out\n")
        self.git("add", "-f", "build/out", cwd=task["worktree"])
        self.git("commit", "-qm", "Track build/out", cwd=task["worktree"])
        self.cell(task, "merge", "Merging would overwrite build in the primary checkout")
        (self.repo / "build").unlink()
        # Git failing to say what a merge would write refuses it too.
        self.git("config", "diff.orderFile", str(self.root / "missing"))
        self.cell(task, "merge", "failed to read orderfile")
        self.git("config", "--unset", "diff.orderFile")
        # Or one where Git moves the task's work to, after a folder was renamed.
        self.git("config", "merge.directoryRenames", "true")
        (self.repo / "old").mkdir()
        (self.repo / "old" / "file").write_text("old\n")
        self.git("add", ".")
        self.git("commit", "-qm", "Old folder")
        task = self.create(name="adds old/.env")
        (Path(task["worktree"]) / "old" / ".env").write_text("SECRET=example\n")
        self.git("add", "-f", "old/.env", cwd=task["worktree"])
        self.git("commit", "-qm", "Track old/.env", cwd=task["worktree"])
        self.git("mv", "old", "new")
        self.git("commit", "-qm", "Rename old to new")
        (self.repo / "new" / ".env").write_text("SECRET=mine\n")
        for action in ("merge", "squash"):
            self.cell(task, action, "Merging would overwrite new/.env in the primary checkout")
        (self.repo / "new" / ".env").unlink()
        # Or where it was, when main's merge options don't follow renames.
        self.git("config", "branch.main.mergeOptions", "-Xno-renames")
        (self.repo / "old").mkdir()
        (self.repo / "old" / ".env").write_text("SECRET=mine\n")
        self.cell(task, "merge", "Merging would overwrite old/.env in the primary checkout")
        shutil.rmtree(self.repo / "old")
        self.git("config", "--unset", "branch.main.mergeOptions")
        self.git("config", "--unset", "merge.directoryRenames")
        # Or ignored files in a folder the task's work makes a file.
        (self.repo / "config").mkdir()
        (self.repo / "config" / "tracked").write_text("tracked\n")
        self.git("add", ".")
        self.git("commit", "-qm", "Config folder")
        (self.repo / "config" / ".env").write_text("SECRET=mine\n")

        def config_file():
            task = self.create(name="config is a file", base="main")
            wt = Path(task["worktree"])
            self.git("rm", "-rq", "config", cwd=wt)
            (wt / "config").write_text("a file now\n")
            self.git("add", "config", cwd=wt)
            self.git("commit", "-qm", "Config is a file", cwd=wt)
            return task
        replaced = "Merging would overwrite config/.env in the primary checkout"
        self.matrix(config_file, {"merge": replaced, "squash": replaced})
        (self.repo / "config" / ".env").unlink()
        configured = self.create(name="has config/.env")
        (Path(configured["worktree"]) / "config" / ".env").write_text("SECRET=its own\n")
        # A task with an ignored .env of its own, brought up to date once
        # main tracks one: Git would write over its agent's.
        own = self.create(name="has its own .env")
        (Path(own["worktree"]) / ".env").write_text("SECRET=its own\n")
        # Merged without the primary checkout, which it leaves alone.
        task = tracks_env()
        self.git("switch", "-q", "-c", "mine")
        self.assertTrue(self.request("merge", id=task["id"])["ok"])
        self.assertEqual(self.git("show", "main:.env"), "SECRET=example")
        self.assertEqual((self.repo / ".env").read_text(), "SECRET=mine\n")
        self.cell(own, "update", "Updating from main would overwrite .env in the task's worktree, a file Git "
                                 "ignores and so replaces without asking; move it aside, then update again")
        self.assertEqual((Path(own["worktree"]) / ".env").read_text(), "SECRET=its own\n")
        self.assertTrue(self.request("merge", id=config_file()["id"])["ok"])
        self.cell(configured, "update", "Updating from main would overwrite config/.env in the task's worktree")
        self.assertEqual((Path(configured["worktree"]) / "config" / ".env").read_text(), "SECRET=its own\n")

    def test_git_states_an_unrelated_history_merged_on_purpose(self):
        (self.repo / ".gitignore").write_text(".env\n")
        self.git("add", ".")
        self.git("commit", "-qm", "Ignore .env")
        (self.repo / ".env").write_text("SECRET=mine\n")
        # main takes histories it shares nothing with.
        self.git("config", "branch.main.mergeOptions", "--allow-unrelated-histories")
        git = lambda *args, input=None: roost.execute(["git", "-C", str(self.repo), *args], input=input).stdout.strip()
        blob = git("hash-object", "-w", "--stdin", input="SECRET=example\n")
        unrelated = git("commit-tree", git("mktree", input="100644 blob %s\t.env\n" % blob), "-m", "Unrelated")
        aside = "Merging would overwrite .env in the primary checkout"
        self.matrix(lambda: self.create(name="unrelated", base=unrelated), {"merge": aside, "squash": aside})
        self.assertEqual((self.repo / ".env").read_text(), "SECRET=mine\n")

    def test_git_states_merge_ff_in_your_config(self):
        # Your config's merge.ff is for your own merges. A squash makes no
        # merge commit, which Git refuses with --no-ff, nor a fast-forward,
        # which it refuses with --ff-only; and updating a task with commits
        # of its own can't be a fast-forward.
        def main_moved():
            task = self.worked()
            (self.repo / ("main-" + task["id"])).write_text("main\n")
            self.git("add", ".")
            self.git("commit", "-qm", "Main moved")
            return task
        for setting in ("false", "only"):
            with self.subTest(setting=setting):
                self.git("config", "merge.ff", setting)
                self.matrix(main_moved, {"update": True, "merge": True, "squash": True})
        self.git("config", "--unset", "merge.ff")
        # Nor does a task brought up to date from main gain a merge commit
        # where main's commits are all it lacks.
        self.git("config", "merge.ff", "false")
        task = self.create(name="fast-forward")
        (self.repo / "moved").write_text("main\n")
        self.git("add", ".")
        self.git("commit", "-qm", "Main moved again")
        self.assertTrue(self.request("update", id=task["id"])["ok"])
        self.assertEqual(self.git("rev-parse", "HEAD", cwd=task["worktree"]), self.git("rev-parse", "main"))
        self.git("config", "--unset", "merge.ff")

    def test_git_states_a_hook_that_refuses_a_merge(self):
        hooks = self.root / "hooks"
        hooks.mkdir()
        (hooks / "pre-merge-commit").write_text("#!/bin/sh\necho 'pre-merge-commit says no' >&2\nexit 1\n")
        (hooks / "pre-merge-commit").chmod(0o755)
        self.git("config", "core.hooksPath", str(hooks))

        def main_moved():
            task = self.worked()
            (self.repo / ("main-" + task["id"])).write_text("main\n")
            self.git("add", ".")
            self.git("commit", "-qm", "Main moved")
            return task
        says = "pre-merge-commit says no"
        self.matrix(main_moved, {"list": True, "dry run": True, "stop": True, "resume": True, "update": says,
                                 "merge": says, "retire": "unmerged commits", "discard": True})
        # Roost undoes the merge, rather than leave it for you to commit.
        task = main_moved()
        for action in ("update", "merge"):
            with self.subTest(action=action):
                self.assertNotIn("git commit", self.request(action, id=task["id"])["error"])
        # A hook that says nothing leaves Git saying only that.
        (hooks / "pre-merge-commit").write_text("#!/bin/sh\nexit 1\n")
        self.assertEqual(self.request("update", id=task["id"])["error"],
                         "Updating from main failed: a hook refused to commit it")

    def test_git_states_a_missing_worktree_whose_submodules_git_keeps(self):
        self.add_submodule()

        def missing():
            task = self.worked()
            wt = Path(task["worktree"])
            self.check_out_submodules(wt)
            # A commit only its submodule's repository has, which Git keeps
            # beside the worktree, not in its folder.
            self.commit_in_submodule(wt)
            modules = Path(self.git("rev-parse", "--path-format=absolute", "--git-path", "modules", cwd=wt))
            self.assertFalse(modules.is_relative_to(wt))
            shutil.rmtree(wt)
            self.assertTrue(modules.is_dir())
            return task
        kept = "Git keeps what may be work with it: the repositories of its submodules. Restore the folder"
        self.matrix(missing, {"list": True, "dry run": kept, "stop": True, "merge": kept, "squash": kept,
                              "retire": kept, "discard": kept})

    def test_git_states_a_missing_worktree_on_a_detached_head(self):
        def missing():
            task = self.worked()
            wt = Path(task["worktree"])
            # Commits its agent made on a detached HEAD, which Git keeps
            # beside the worktree, not in its folder.
            self.git("checkout", "-q", "--detach", cwd=wt)
            self.commit_in(task, "detached-" + task["id"][:6])
            shutil.rmtree(wt)
            return task
        kept = "Git keeps what may be work with it: 1 commit on its detached HEAD that no branch has. Restore"
        self.matrix(missing, {"list": True, "dry run": kept, "stop": True, "merge": kept, "squash": kept,
                              "retire": kept, "discard": kept})

    def test_git_states_a_missing_worktree_in_the_middle_of_a_rebase(self):
        def missing():
            task = self.worked()
            wt = Path(task["worktree"])
            # A rebase stopped at once, which set aside the change not
            # committed: the index is clean, and HEAD on the task's branch.
            (wt / "hello").write_text("not committed\n")
            roost.git(wt, "-c", "sequence.editor=sh -c 'echo break > \"$1\"' -", "rebase", "-q", "-i",
                      "--autostash", "HEAD", check=False)
            self.assertTrue(Path(self.git("rev-parse", "--path-format=absolute", "--git-path",
                                          "rebase-merge/autostash", cwd=wt)).exists())
            self.assertEqual(self.git("status", "--porcelain", "--untracked-files=no", cwd=wt), "")
            shutil.rmtree(wt)
            return task
        kept = "Git keeps what may be work with it: a rebase under way, and what it may have set aside. Restore"
        self.matrix(missing, {"list": True, "dry run": kept, "stop": True, "merge": kept, "squash": kept,
                              "retire": kept, "discard": kept})
        # Were a refusal to lose the autostash, the matrix would see it.
        task = missing()
        before = self.git_state(task)
        autostash = next(gitdir for gitdir, _ in roost.linked_worktrees(self.repo)
                         if gitdir.name == Path(task["worktree"]).name) / "rebase-merge" / "autostash"
        autostash.unlink()
        self.assertNotEqual(self.git_state(task), before)

    def test_git_states_a_missing_worktree_in_the_middle_of_a_cherry_pick(self):
        def missing():
            task = self.worked()
            wt, mine = Path(task["worktree"]), "work-" + task["id"][:6]
            # Two commits picked, stopped at the first, which the task has
            # already, with nothing to resolve: the second is still to do.
            self.git("switch", "-q", "-c", "side-" + task["id"])
            for name in (mine, "other-" + task["id"]):
                (self.repo / name).write_text(mine + "\n")
                self.git("add", ".")
                self.git("commit", "-qm", name)
            self.git("switch", "-q", "main")
            self.assertTrue(roost.git(wt, "cherry-pick", "side-%s~1" % task["id"], "side-" + task["id"],
                                      check=False).returncode)
            self.assertEqual(self.git("status", "--porcelain", cwd=wt), "")
            shutil.rmtree(wt)
            return task
        kept = "Git keeps what may be work with it: a cherry-pick under way. Restore"
        self.matrix(missing, {"list": True, "dry run": kept, "stop": True, "merge": kept, "squash": kept,
                              "retire": kept, "discard": kept})

    def test_git_states_a_missing_worktree_in_the_middle_of_a_bisect(self):
        def missing():
            task = self.worked()
            wt = Path(task["worktree"])
            # A bisect from a commit on no branch, now on one the task's
            # branch has: only the bisect keeps the first.
            self.git("checkout", "-q", "--detach", cwd=wt)
            self.commit_in(task, "unpublished-" + task["id"][:6])
            self.git("bisect", "start", "HEAD", task["baseCommit"], cwd=wt)
            self.assertTrue(roost.is_ancestor(self.repo, self.git("rev-parse", "HEAD", cwd=wt), task["branch"]))
            shutil.rmtree(wt)
            return task
        kept = "Git keeps what may be work with it: a bisect under way. Restore"
        self.matrix(missing, {"list": True, "dry run": kept, "stop": True, "merge": kept, "squash": kept,
                              "retire": kept, "discard": kept})

    def test_the_matrix_sees_a_link_to_a_folder_change(self):
        for name in ("one", "two"):
            (self.root / name).mkdir()
        (self.repo / "build").symlink_to(self.root / "one")
        before = self.checkout_files(self.repo)
        (self.repo / "build").unlink()
        (self.repo / "build").symlink_to(self.root / "two")
        self.assertNotEqual(self.checkout_files(self.repo), before)

    def test_git_states_a_missing_worktree_with_changes_staged(self):
        def missing():
            task = self.worked()
            wt = Path(task["worktree"])
            # Staged and not committed: Git keeps it in the worktree's
            # index, beside it, not in its folder.
            (wt / "staged").write_text("staged\n")
            self.git("add", "staged", cwd=wt)
            shutil.rmtree(wt)
            return task
        kept = "Git keeps what may be work with it: changes staged in its index. Restore"
        self.matrix(missing, {"list": True, "dry run": kept, "stop": True, "merge": kept, "squash": kept,
                              "retire": kept, "discard": kept})

    def test_a_lock_is_found_whatever_the_worktrees_path_holds(self):
        odd = self.root / "a tab\tand a\nnewline and a\rreturn"
        self.git("worktree", "add", "-q", "-b", "odd", str(odd))
        self.git("worktree", "lock", "--reason", "on a drive", str(odd))
        self.assertEqual(roost.worktree_lock(str(self.repo), odd.resolve()), "on a drive")

    def test_an_operation_is_found_whatever_the_git_directorys_path_holds(self):
        odd = self.root / "a line\nbreak"
        odd.mkdir()
        roost.git(odd, "init", "-q", "-b", "main")
        roost.git(odd, "-c", "user.name=T", "-c", "user.email=t@example.invalid", "commit", "-q",
                  "--allow-empty", "-m", "one")
        worktree = self.root / "linked"
        roost.git(odd, "worktree", "add", "-q", "-b", "linked", str(worktree))
        self.assertIsNone(roost.operation_under_way(worktree))
        roost.git(worktree, "bisect", "start")
        self.assertIn("git bisect is under way", roost.operation_under_way(worktree))

    def test_a_rebase_that_will_move_the_integration_branch_holds_merges(self):
        # main is part of feature, rebased with --update-refs, which stopped
        # at a conflict; main is checked out nowhere, but queued to move.
        self.git("switch", "-q", "-c", "upstream")
        (self.repo / "hello").write_text("upstream\n")
        self.git("commit", "-qam", "Upstream")
        self.git("switch", "-q", "main")
        (self.repo / "hello").write_text("main\n")
        self.git("commit", "-qam", "Main")
        self.git("switch", "-q", "-c", "feature")
        self.git("commit", "-q", "--allow-empty", "-m", "Feature")
        self.assertTrue(roost.git(self.repo, "rebase", "-q", "--update-refs", "upstream", check=False).returncode)
        with self.assertRaisesRegex(roost.RoostError, "A rebase under way in %s will move main once it is done"
                                    % re.escape(str(self.repo))):
            roost.require_not_rebasing(str(self.repo), "main")
        roost.require_not_rebasing(str(self.repo), "upstream")

    def test_a_rebase_is_found_whatever_the_separate_git_directorys_path_holds(self):
        repo, odd = self.root / "separate", self.root / "a carriage\rreturn.git"
        roost.git(self.root, "init", "-q", "-b", "main", "--separate-git-dir", str(odd), str(repo))
        roost.require_not_rebasing(str(repo), "main")
        (odd / "rebase-merge").mkdir()
        (odd / "rebase-merge" / "head-name").write_text("refs/heads/main\n")
        with self.assertRaisesRegex(roost.RoostError, "A rebase of main is under way in"):
            roost.require_not_rebasing(str(repo), "main")

    def test_a_rebase_is_found_in_a_worktree_whose_path_is_not_utf8(self):
        # Git keeps a linked worktree's path as the file system names it.
        admin = self.repo / ".git" / "worktrees" / "odd"
        (admin / "rebase-merge").mkdir(parents=True)
        (admin / "gitdir").write_bytes(b"/tmp/caf\xe9/.git\n")
        roost.require_not_rebasing(str(self.repo), "main")
        (admin / "rebase-merge" / "head-name").write_text("refs/heads/main\n")
        with self.assertRaisesRegex(roost.RoostError, "A rebase of main is under way in /tmp/caf"):
            roost.require_not_rebasing(str(self.repo), "main")

    def test_a_task_whose_checkout_fails_leaves_nothing_behind(self):
        hooks = self.root / "hooks"
        hooks.mkdir()
        hook = hooks / "post-checkout"
        hook.write_text("#!/bin/sh\necho 'post-checkout says no' >&2\nexit 1\n")
        hook.chmod(0o755)
        self.git("config", "core.hooksPath", str(hooks))
        store = roost.Store(str(self.state))
        reply = self.request("create", directory=str(self.repo), name="hooked", socket=self.socket)
        self.assertEqual(reply["error"], "The repository's post-checkout hook failed in the task's new worktree, so "
                                         "the task didn't start: post-checkout says no")
        self.assertEqual(self.git("branch", "--list", "roost/*"), "")
        self.assertEqual(len(roost.worktree_branches(self.repo)), 1)
        self.assertEqual(store.all(), [])
        # One that leaves files there leaves the task, failed, to look at.
        hook.write_text("#!/bin/sh\necho made > made-by-hook\nexit 1\n")
        reply = self.request("create", directory=str(self.repo), name="hooked", socket=self.socket)
        self.assertIn("its worktree is kept, as the hook left files there", reply["error"])
        [task] = store.all()
        self.assertEqual(task["status"], "failed")
        self.assertTrue((Path(task["worktree"]) / "made-by-hook").exists())
        self.cell(task, "discard", True)
        # Even with status set not to show them, as Git's own removal of
        # the worktree would then delete them.
        self.git("config", "status.showUntrackedFiles", "no")
        reply = self.request("create", directory=str(self.repo), name="hooked", socket=self.socket)
        self.assertIn("its worktree is kept, as the hook left files there", reply["error"])
        [task] = store.all()
        self.assertTrue((Path(task["worktree"]) / "made-by-hook").exists())
        self.cell(task, "discard", True)
        self.git("config", "--unset", "status.showUntrackedFiles")
        # A checkout that fails, as a filter can, leaves no branch.
        self.git("config", "--unset", "core.hooksPath")
        (self.repo / ".gitattributes").write_text("*.bin filter=broken\n")
        (self.repo / "data.bin").write_text("data\n")
        self.git("add", ".")
        self.git("commit", "-qm", "Filtered")
        self.git("config", "filter.broken.smudge", "false")
        self.git("config", "filter.broken.required", "true")
        reply = self.request("create", directory=str(self.repo), name="filtered", socket=self.socket)
        self.assertIn("smudge filter broken failed", reply["error"])
        self.assertNotIn("Preparing worktree", reply["error"])
        self.assertEqual(self.git("branch", "--list", "roost/*"), "")
        self.assertEqual(store.all(), [])

    def creating(self, **args):
        """A create request running as Emacs runs one, in a process group
        of its own, which Emacs kills when it stops waiting."""
        request = dict(root=str(self.state), action="create", directory=str(self.repo), socket=self.socket,
                       command=[sys.executable, str(FAKE)], **args)
        process = subprocess.Popen([sys.executable, str(SOURCE), "rpc"], stdin=subprocess.PIPE,
                                   stdout=subprocess.PIPE, start_new_session=True)
        process.stdin.write(json.dumps(request).encode())
        process.stdin.close()

        def stop():
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)
            process.wait()
            process.stdout.close()
        self.addCleanup(stop)
        return process

    def reply(self, process):
        """What PROCESS, a request from `creating`, replied, within 30 seconds."""
        process.wait(timeout=30)
        return json.loads(process.stdout.read())

    def task_branches(self):
        return self.git("for-each-ref", "--format=%(refname:short)", "refs/heads/roost/").split()

    def wait_for_note(self):
        """The note of the creation under way, once there."""
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            notes = list((self.state / "creating").glob("*.json"))
            if notes:
                return notes[0]
            time.sleep(0.05)
        self.fail("no creation is noted")

    def test_asking_again_for_a_task_returns_the_one_made(self):
        task = self.create(name="once", createId="ab" * 8)
        again = self.request("create", directory=str(self.repo), name="twice", socket=self.socket,
                             command=[sys.executable, str(FAKE)], createId="ab" * 8)
        self.assertTrue(again["ok"], again)
        self.assertEqual(again["result"]["id"], task["id"])
        self.assertEqual(again["result"]["name"], "once")
        self.assertIs(again["result"]["alreadyMade"], True)
        self.assertNotIn("alreadyMade", task)
        self.assertNotIn("alreadyMade", roost.Store(str(self.state)).read(task["id"]))
        self.assertEqual([record["id"] for record in roost.Store(str(self.state)).all()], [task["id"]])
        self.assertEqual(self.task_branches(), [task["branch"]])
        self.assertEqual(list((self.state / "creating").glob("*")), [])
        # Another draft's is its own.
        other = self.create(name="once", createId="cd" * 8)
        self.assertNotEqual(other["id"], task["id"])
        reply = self.request("create", directory=str(self.repo), name="odd", socket=self.socket, createId="../x")
        self.assertEqual(reply["error"], "Invalid creation ID")

    def test_an_attempt_at_a_prompt_records_which_it_is(self):
        # Several tasks from one draft: each says its group, the draft's
        # creation ID, its number and how many there are.
        group = "ab" * 8
        first = self.create(name="fix", createId=group, attempt=dict(group=group, n=1, of=2))
        second = self.create(name="fix 2", createId=group + "02", attempt=dict(group=group, n=2, of=2))
        self.assertEqual(first["attempt"], dict(group=group, n=1, of=2))
        self.assertNotEqual(first["branch"], second["branch"])
        self.assertEqual(sorted((task["name"], task["attempt"]["n"], task["attempt"]["group"])
                                for task in self.request("list")["result"]),
                         [("fix", 1, group), ("fix 2", 2, group)])
        # One with no such field is an ordinary task.
        plain = self.create(name="plain")
        self.assertNotIn("attempt", plain)
        self.assertNotIn("attempt", roost.Store(str(self.state)).read(plain["id"]))

    def test_an_attempt_asked_for_again_is_made_once(self):
        # Each attempt after the first has an ID made from the draft's, the
        # same each time the draft asks: after a lost reply it makes none twice.
        group = "cd" * 8
        made = self.create(name="fix 3", createId=group + "03", attempt=dict(group=group, n=3, of=3))
        again = self.request("create", directory=str(self.repo), name="fix 3", socket=self.socket,
                             command=[sys.executable, str(FAKE)], createId=group + "03",
                             attempt=dict(group=group, n=3, of=3))
        self.assertTrue(again["ok"], again)
        self.assertEqual(again["result"]["id"], made["id"])
        self.assertIs(again["result"]["alreadyMade"], True)
        self.assertEqual(again["result"]["attempt"], dict(group=group, n=3, of=3))
        self.assertEqual([record["id"] for record in roost.Store(str(self.state)).all()], [made["id"]])
        self.assertEqual(self.task_branches(), [made["branch"]])

    def attempt(self, group, n, words=None, of=2, **args):
        """A request for attempt N of GROUP, made from WORDS, and its reply."""
        return self.request("create", directory=str(self.repo), socket=self.socket,
                            command=[sys.executable, str(FAKE)], name="fix %d" % n if n > 1 else "fix",
                            createId=group + ("%02x" % n if n > 1 else ""),
                            attempt=dict(group=group, n=n, of=of, **(dict(words=words) if words else {})), **args)

    def test_the_attempts_of_one_draft_are_made_from_one_wording(self):
        # A draft changed between two asks sends the same IDs with other
        # words. Beside an attempt made from the words before, its host
        # makes nothing, and answers with that attempt.
        store = roost.Store(str(self.state))
        hooks, checkouts = self.root / "hooks", self.root / "checkouts"
        hooks.mkdir()
        (hooks / "post-checkout").write_text("#!/bin/sh\necho made >> %s\n" % shlex.quote(str(checkouts)))
        (hooks / "post-checkout").chmod(0o755)
        self.git("config", "core.hooksPath", str(hooks))
        group, before, now = "ab" * 8, "1" * 32, "2" * 32
        second = self.attempt(group, 2, before)["result"]
        reply = self.attempt(group, 1, now)
        self.assertTrue(reply["ok"], reply)
        self.assertEqual((reply["result"]["id"], reply["result"]["name"]), (second["id"], "fix 2"))
        self.assertIs(reply["result"]["alreadyMade"], True)
        self.assertEqual(second["attempt"], dict(group=group, n=2, of=2, words=before))
        self.assertEqual(store.read(second["id"])["attempt"]["words"], before)
        self.assertNotIn("alreadyMade", store.read(second["id"]))
        self.assertEqual([record["id"] for record in store.all()], [second["id"]])
        self.assertEqual(self.task_branches(), [second["branch"]])
        # No worktree was made for it, so no hook of yours ran there.
        self.assertEqual(checkouts.read_text(), "made\n")
        self.assertEqual(list((self.state / "creating").glob("*")), [])
        # Asked for again in the words the group was made from, it is made.
        first = self.attempt(group, 1, before)["result"]
        self.assertNotIn("alreadyMade", first)
        self.assertEqual(sorted(record["id"] for record in store.all()), sorted([first["id"], second["id"]]))
        # The other way round: the draft's own task made first, then
        # another attempt asked for in other words gets the draft's own.
        group = "cd" * 8
        own = self.attempt(group, 1, before, of=3)["result"]
        reply = self.attempt(group, 2, now, of=3)["result"]
        self.assertEqual((reply["id"], reply.get("alreadyMade")), (own["id"], True))
        # Of several made from other words, the first of them.
        third = self.attempt(group, 3, before, of=3)["result"]
        self.assertNotIn("alreadyMade", third)
        self.assertEqual(self.attempt(group, 2, now, of=3)["result"]["id"], own["id"])
        # Another draft's attempts are its own, whatever their words.
        self.assertNotIn("alreadyMade", self.attempt("ef" * 8, 2, now)["result"])
        self.assertEqual(len(store.all()), 5)

    def test_an_attempt_that_says_no_words_is_made_as_before(self):
        # As an older Emacs asks, and as a host's older records are: no
        # request without words is refused, and no record without is a
        # reason to refuse.
        group = "ab" * 8
        second = self.attempt(group, 2)["result"]
        self.assertEqual(second["attempt"], dict(group=group, n=2, of=2))
        first = self.attempt(group, 1, "1" * 32)["result"]
        self.assertNotIn("alreadyMade", first)
        group = "cd" * 8
        second = self.attempt(group, 2, "1" * 32)["result"]
        first = self.attempt(group, 1)["result"]
        self.assertNotIn("alreadyMade", first)
        self.assertNotEqual(first["id"], second["id"])
        self.assertEqual(len(roost.Store(str(self.state)).all()), 4)

    def test_an_attempt_whose_creation_failed_keeps_its_group_to_no_wording(self):
        # It is no task made from its words: asked again, it is made anew,
        # as the others are, whatever the draft says by then.
        store = roost.Store(str(self.state))
        hooks = self.root / "hooks"
        hooks.mkdir()
        (hooks / "post-checkout").write_text("#!/bin/sh\necho made > made-by-hook\nexit 1\n")
        (hooks / "post-checkout").chmod(0o755)
        self.git("config", "core.hooksPath", str(hooks))
        group = "ab" * 8
        self.assertIn("its worktree is kept", self.attempt(group, 2, "1" * 32)["error"])
        [failed] = store.all()
        self.assertEqual((failed["status"], failed["attempt"].get("words")), ("failed", "1" * 32))
        self.git("config", "--unset", "core.hooksPath")
        for n in (2, 1):
            made = self.attempt(group, n, "2" * 32)
            self.assertTrue(made["ok"], made)
            self.assertNotIn("alreadyMade", made["result"])
            self.assertNotEqual(made["result"]["id"], failed["id"])
        self.assertEqual(len(store.all()), 3)

    def test_attempts_asked_for_at_once_in_other_words_make_one_wording(self):
        # Two requests of one draft in flight at once, as one Emacs gave up
        # waiting for and one sent since you changed the draft: neither
        # finds a task of its group as it starts. Here the second runs
        # whole while the first makes its worktree, from the repository's
        # post-checkout hook. The first recorded stands, and the other
        # makes nothing: the worktree it made goes.
        store = roost.Store(str(self.state))
        hooks, asked, other = self.root / "hooks", self.root / "asked", self.root / "other.json"
        hooks.mkdir()
        hook = ("#!/bin/sh\n[ -e {asked} ] && exit 0\n: > {asked}\n"
                "unset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE GIT_PREFIX\n{python} {helper} rpc < {other} > {reply}\n"
                ).format(asked=shlex.quote(str(asked)), python=shlex.quote(sys.executable),
                         helper=shlex.quote(str(SOURCE)), other=shlex.quote(str(other)),
                         reply=shlex.quote(str(self.root / "other.reply")))
        (hooks / "post-checkout").write_text(hook)
        (hooks / "post-checkout").chmod(0o755)
        self.git("config", "core.hooksPath", str(hooks))

        def meanwhile(group):
            """Have attempt 2 of GROUP asked for, in other words, while the next worktree is made."""
            asked.unlink(missing_ok=True)
            other.write_text(json.dumps(dict(
                root=str(self.state), action="create", directory=str(self.repo), socket=self.socket,
                command=[sys.executable, str(FAKE)], name="fix 2", createId=group + "02",
                attempt=dict(group=group, n=2, of=2, words="2" * 32))))

        group = "ab" * 8
        meanwhile(group)
        reply = self.attempt(group, 1, "1" * 32)
        self.assertTrue(reply["ok"], reply)
        second = json.loads((self.root / "other.reply").read_text())["result"]
        self.assertNotIn("alreadyMade", second)
        self.assertEqual([(task["name"], task["attempt"].get("words")) for task in store.all()],
                         [("fix 2", "2" * 32)], "the attempts of one draft were made from two wordings")
        self.assertEqual((reply["result"]["id"], reply["result"].get("alreadyMade")), (second["id"], True))
        self.assertEqual(self.task_branches(), [second["branch"]])
        self.assertEqual(len(roost.worktree_branches(self.repo)), 2)
        self.assertEqual(list((self.state / "creating").glob("*")), [])
        # What a hook of yours left in the worktree that wasn't to be stays
        # with it, as a failed task to look at, which is no attempt of the
        # group, and keeps it to no wording.
        (hooks / "post-checkout").write_text(hook + "echo made > made-by-hook\n")
        group = "cd" * 8
        meanwhile(group)
        reply = self.attempt(group, 1, "1" * 32)
        second = json.loads((self.root / "other.reply").read_text())["result"]
        self.assertEqual((reply["result"]["id"], reply["result"].get("alreadyMade")), (second["id"], True))
        [left] = [task for task in store.all() if task["status"] == "failed"]
        self.assertEqual((left["name"], left.get("attempt"), left.get("createId")), ("fix", None, None))
        self.assertTrue((Path(left["worktree"]) / "made-by-hook").exists())
        first = self.attempt(group, 1, "2" * 32)["result"]
        self.assertNotIn("alreadyMade", first)
        self.assertEqual(sorted(task["attempt"]["words"] for task in store.all()
                                if (task.get("attempt") or {}).get("group") == group), ["2" * 32] * 2)

    def test_an_attempt_that_says_it_wrong_makes_nothing(self):
        group = "ef" * 8
        for attempt in ("2 of 3", [group, 1, 2], {}, dict(group=group, n=1), dict(group=group, of=2),
                        dict(n=1, of=2), dict(group="../x", n=1, of=2), dict(group=7, n=1, of=2),
                        dict(group=group, n=0, of=2), dict(group=group, n=3, of=2), dict(group=group, n=1, of=6),
                        dict(group=group, n="1", of=2), dict(group=group, n=1.0, of=2),
                        dict(group=group, n=True, of=True), dict(group=group, n=1, of=2, words="../x"),
                        dict(group=group, n=1, of=2, words=7), dict(group=group, n=1, of=2, words=""),
                        dict(group=group, n=1, of=2, words=["1" * 32])):
            with self.subTest(attempt=attempt):
                reply = self.request("create", directory=str(self.repo), name="odd", socket=self.socket,
                                     command=[sys.executable, str(FAKE)], attempt=attempt)
                self.assertFalse(reply["ok"], reply)
                self.assertTrue(reply["error"].startswith("Invalid attempt"), reply)
        self.assertEqual(self.request("list")["result"], [])
        self.assertEqual(self.task_branches(), [])

    def test_asking_again_waits_for_the_task_still_being_made(self):
        hooks = self.root / "hooks"
        hooks.mkdir()
        (hooks / "post-checkout").write_text("#!/bin/sh\nsleep 2\n")
        (hooks / "post-checkout").chmod(0o755)
        self.git("config", "core.hooksPath", str(hooks))
        first = self.creating(name="slow", createId="ef" * 8)
        self.wait_for_note()
        # A process of its own, as what the first one made can't hold it up for good.
        again = self.reply(self.creating(name="slow", createId="ef" * 8))
        self.assertTrue(again["ok"], again)
        made = self.reply(first)
        self.assertTrue(made["ok"], made)
        self.assertEqual(again["result"]["id"], made["result"]["id"])
        self.assertEqual(len(roost.Store(str(self.state)).all()), 1)
        self.assertEqual(len(self.task_branches()), 1)

    def test_asking_again_waits_for_one_still_preparing(self):
        create_id = "56" * 8
        folder = self.state / "creating"
        folder.mkdir(parents=True)
        # The first request, before it has noted anything.
        with (folder / (create_id + ".lock")).open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            again = self.creating(name="prepared", createId=create_id)
            time.sleep(1)
            self.assertIsNone(again.poll())
            self.assertEqual(list(folder.glob("*.json")), [])
            made = roost.make_task(roost.Store(str(self.state)),
                                   dict(directory=str(self.repo), name="prepared", socket=self.socket,
                                        command=[sys.executable, str(FAKE)]), create_id)
        reply = self.reply(again)
        self.assertTrue(reply["ok"], reply)
        self.assertEqual(reply["result"]["id"], made["id"])
        self.assertEqual(self.task_branches(), [made["branch"]])

    def test_a_creation_cut_short_leaves_nothing_behind(self):
        # A checkout that takes a while, as Git LFS's does, stopped partway.
        for number in range(6):
            (self.repo / ("file%d.bin" % number)).write_text("%d\n" % number)
        (self.repo / ".gitattributes").write_text("*.bin filter=slow\n")
        self.git("add", ".")
        self.git("commit", "-qm", "Slow to check out")
        self.git("config", "filter.slow.smudge", "sleep 1; cat")
        self.git("config", "filter.slow.clean", "cat")
        process = self.creating(name="cut short", createId="12" * 8)
        note = self.wait_for_note()
        planned = json.loads(note.read_text())
        deadline = time.monotonic() + 8
        while not (Path(planned["worktree"]) / "file0.bin").exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        os.killpg(process.pid, signal.SIGKILL)
        process.wait()
        self.assertTrue(Path(planned["worktree"]).exists())
        self.assertEqual(self.task_branches(), [planned["branch"]])
        listed = self.request("list")
        self.assertEqual(listed["result"], [])
        self.assertFalse(Path(planned["worktree"]).exists())
        self.assertEqual(self.task_branches(), [])
        self.assertEqual(len(roost.worktree_branches(self.repo)), 1)
        self.assertEqual(list((self.state / "creating").glob("*.json")), [])
        # Asked for again, it is made anew.
        self.git("config", "filter.slow.smudge", "cat")
        task = self.create(name="cut short", createId="12" * 8)
        self.assertNotEqual(task["id"], planned["id"])
        self.assertEqual(self.task_branches(), [task["branch"]])
        self.assertEqual(list((self.state / "creating").glob("*")), [])

    def test_a_creation_cut_short_after_its_checkout_is_undone_as_a_failed_one(self):
        store = roost.Store(str(self.state))
        task = self.create(name="made")
        # As if the helper had stopped once Git was done, before saving the
        # task, whose note is written before it has a window.
        planned = {key: value for key, value in store.read(task["id"]).items()
                   if key not in ("windowId", "paneId", "windowIndex", "runId")}
        folder = self.state / "creating"
        roost.git(self.repo, "worktree", "add", "-q", "-b", "roost/kept-000000", str(self.root / "kept"), "HEAD")
        roost.git(self.repo, "worktree", "add", "-q", "-b", "roost/clean-000000", str(self.root / "clean"), "HEAD")
        (self.root / "kept" / "made-by-hook").write_text("made\n")
        # Locked by its post-checkout hook, not by Git as it made it.
        roost.git(self.repo, "worktree", "lock", "--reason", "hook's own", str(self.root / "kept"))
        kept = dict(planned, id="1" * 16, worktree=str(self.root / "kept"), branch="roost/kept-000000")
        clean = dict(planned, id="2" * 16, worktree=str(self.root / "clean"), branch="roost/clean-000000")
        for note in (kept, clean):
            roost.atomic_json(folder / (note["id"] + ".json"), note)
        # One that got as far as its record keeps it.
        roost.atomic_json(folder / (task["id"] + ".json"), store.read(task["id"]))
        listed = {record["id"]: record for record in self.request("list")["result"]}
        self.assertEqual(sorted(listed), sorted([task["id"], kept["id"]]))
        self.assertTrue(listed[task["id"]]["live"])
        self.assertEqual(listed[kept["id"]]["status"], "failed")
        self.assertNotIn("createId", listed[kept["id"]])
        self.assertTrue((self.root / "kept" / "made-by-hook").exists())
        self.assertFalse((self.root / "clean").exists())
        self.assertNotIn("roost/clean-000000", self.task_branches())
        self.assertEqual(list(folder.glob("*")), [])

    def test_what_a_post_checkout_hook_leaves_running_holds_up_no_task(self):
        hooks = self.root / "hooks"
        hooks.mkdir()
        hook = hooks / "post-checkout"
        hook.write_text("#!/bin/sh\necho watching\nsleep 20 &\n")
        hook.chmod(0o755)
        self.git("config", "core.hooksPath", str(hooks))
        started = time.monotonic()
        reply = self.request("create", directory=str(self.repo), name="hooked", socket=self.socket,
                             command=[sys.executable, str(FAKE)])
        self.assertTrue(reply["ok"], reply)
        self.assertLess(time.monotonic() - started, 10)
        self.wait(reply["result"], "ready")
        # What Git says of a failure still reaches you.
        hook.write_text("#!/bin/sh\necho said by the hook\nsleep 20 &\nexit 1\n")
        reply = self.request("create", directory=str(self.repo), name="refused", socket=self.socket,
                             command=[sys.executable, str(FAKE)])
        self.assertIn("said by the hook", reply["error"])

    def test_what_a_merges_hooks_leave_running_holds_up_no_task(self):
        hooks = self.root / "hooks"
        hooks.mkdir()
        for name in ("post-merge", "post-commit"):
            (hooks / name).write_text("#!/bin/sh\nsleep 20 &\n")
            (hooks / name).chmod(0o755)

        def promptly(action, task, **args):
            started = time.monotonic()
            reply = self.request(action, id=task["id"], **args)
            self.assertTrue(reply["ok"], reply)
            self.assertLess(time.monotonic() - started, 10, action)
        first, second = self.worked(name="first"), self.worked(name="second")
        for task in (first, second):
            self.request("stop", id=task["id"])
        (self.repo / "hello").write_text("moved on\n")
        self.git("commit", "-qam", "Moved on")
        self.git("config", "core.hooksPath", str(hooks))
        promptly("update", first)
        promptly("merge", first)
        promptly("merge", second, style="squash")

    def test_a_failed_creation_is_made_anew_when_asked_for_again(self):
        hooks = self.root / "hooks"
        hooks.mkdir()
        hook = hooks / "post-checkout"
        hook.write_text("#!/bin/sh\necho made > made-by-hook\nexit 1\n")
        hook.chmod(0o755)
        self.git("config", "core.hooksPath", str(hooks))
        reply = self.request("create", directory=str(self.repo), name="hooked", socket=self.socket,
                             createId="34" * 8)
        self.assertIn("its worktree is kept", reply["error"])
        [failed] = roost.Store(str(self.state)).all()
        self.assertNotIn("createId", failed)
        self.git("config", "--unset", "core.hooksPath")
        task = self.create(name="hooked", createId="34" * 8)
        self.assertNotEqual(task["id"], failed["id"])

    def test_git_states_the_integration_branch_rewritten_under_a_task(self):
        def rewritten():
            dropped = "dropped-" + uuid.uuid4().hex[:6]
            (self.repo / dropped).write_text("dropped later\n")
            self.git("add", ".")
            self.git("commit", "-qm", "Dropped later")
            task = self.create(name="started on a commit main drops")
            self.git("reset", "-q", "--hard", "HEAD~1")
            (self.repo / ("instead-" + task["id"])).write_text("instead\n")
            self.git("add", ".")
            self.git("commit", "-qm", "Instead")
            return task
        # Discarding the task loses for good the commit main dropped, and
        # its dry run counts it. Merging the task would bring it back, and
        # retiring it says merge it: see the roadmap.
        self.matrix(rewritten, {"list": True, "dry run": True, "stop": True, "resume": True, "update": True,
                                "retire": "unmerged commits", "discard": True})

    def test_git_states_a_task_stacked_on_another(self):
        def stacked():
            parent = self.worked(name="parent")
            child = self.worked(name="child", base=parent["branch"])
            return parent, child

        def child_files(child):
            listed = next(task for task in self.request("list", full=True)["result"] if task["id"] == child["id"])
            return [file["path"] for file in listed["files"]]
        merged = lambda task: self.git("ls-tree", "--name-only", "main", "work-" + task["id"][:6])
        # The parent merges first, either way; the child's work is then its own.
        for style in ({}, dict(style="squash")):
            with self.subTest(style=style):
                parent, child = stacked()
                self.assertTrue(self.request("merge", id=parent["id"], **style)["ok"])
                self.assertEqual(child_files(child), ["work-" + child["id"][:6]])
                self.cell(child, "squash" if style else "merge", True)
                self.assertTrue(merged(parent) and merged(child))
        # The child merges first, and the parent's work with it: the parent
        # has landed, and retires.
        parent, child = stacked()
        self.cell(child, "merge", True)
        self.assertTrue(self.request("list", full=True)["result"][0]["landed"])
        self.cell(parent, "retire", True)
        # Discarding the parent loses nothing its child holds, and the child
        # still carries it.
        parent, child = stacked()
        self.assertEqual(self.request("discard", id=parent["id"], dryRun=True)["result"]["discard"]["commits"], 0)
        self.cell(parent, "discard", True)
        self.cell(child, "merge", True)
        self.assertTrue(merged(parent))

    # Tasks an agent offers.

    def serve(self, task, *messages):
        """Run TASK's MCP server on MESSAGES, after Claude Code's handshake,
        and return its replies by their IDs."""
        lines = [dict(id="hello", method="initialize", params=dict(
            protocolVersion="2025-06-18", capabilities={}, clientInfo=dict(name="claude-code", version="1"))),
                 dict(method="notifications/initialized")] + list(messages)
        reader = io.StringIO("".join(json.dumps(dict(line, jsonrpc="2.0")) + "\n" for line in lines))
        writer = io.BytesIO()
        roost.McpServer(roost.Store(str(self.state)), task["id"], reader, writer).serve()
        return {reply["id"]: reply for reply in map(json.loads, writer.getvalue().splitlines())}

    def propose(self, task, title, brief):
        """What TASK's agent is told as it offers TITLE with BRIEF."""
        return self.serve(task, dict(id="call", method="tools/call", params=dict(
            name="propose_task", arguments=dict(title=title, brief=brief))))["call"]["result"]

    def offered(self, parent, title="Document calc", brief="Write the README's section on calc."):
        """The offer PARENT's agent makes of TITLE with BRIEF, as Emacs lists it."""
        said = self.propose(parent, title, brief)
        self.assertNotIn("isError", said, said)
        return next(offer for offer in self.request("inspect", id=parent["id"])["result"]["offers"]
                    if offer["title"] == title)

    def started(self, parent, directory=None, **proposed):
        """The task PARENT's agent offered as PROPOSED, taken and started as
        Emacs does from the draft that opening it makes."""
        offer = self.offered(parent, **proposed)
        self.assertTrue(self.request("take-offer", id=parent["id"], offer=offer["id"])["ok"])
        record = roost.Store(str(self.state)).read(parent["id"])
        reply = self.request("create", directory=directory or record["repo"], name=offer["title"],
                             prompt=offer["brief"], base=record["integrationRef"], parent=parent["id"],
                             offer=offer["id"], createId=uuid.uuid4().hex[:24], socket=self.socket,
                             command=record["command"])
        self.assertTrue(reply["ok"], reply)
        return reply["result"]

    def test_claude_runs_the_helper_as_its_mcp_server_when_it_may_offer(self):
        store = roost.Store(str(self.state))
        task = dict(id="1234567890abcdef", command=["claude"], prompt="Look", runId="run")
        argv = roost.ClaudeAgent().launch(store, task, False)
        settings = json.loads(Path(argv[argv.index("--settings") + 1]).read_text())
        # Without it, Claude has none of Roost's, and is asked nothing of them.
        self.assertFalse([arg for arg in argv if arg.startswith("--mcp-config")])
        self.assertNotIn("permissions", settings)
        argv = roost.ClaudeAgent().launch(store, dict(task, mayOffer=True), False)
        config = json.loads(next(arg for arg in argv if arg.startswith("--mcp-config="))[len("--mcp-config="):])
        server = config["mcpServers"]["roost"]
        self.assertEqual((server["command"], server["args"]),
                         (sys.executable, [str(SOURCE.resolve()), "mcp", str(store.root), task["id"]]))
        # In its prompt from the start, rather than behind a tool search.
        self.assertIs(server["alwaysLoad"], True)
        # An offer only waits in Roost, so it needs no asking.
        settings = json.loads(Path(argv[argv.index("--settings") + 1]).read_text())
        self.assertEqual(settings["permissions"],
                         {"allow": ["mcp__roost__propose_task", "mcp__roost__list_projects",
                                    "mcp__roost__show_image", "mcp__roost__withdraw_offer",
                                    "mcp__roost__note_decision"]})
        # The prompt still comes last, after --.
        self.assertEqual(argv[-2:], ["--", "Look"])

    def test_a_claude_task_can_start_with_remote_control_named_for_it(self):
        store = roost.Store(str(self.state))
        task = dict(id="1234567890abcdef", name="-fix the parser", command=["claude"], prompt="Look", runId="run")
        plain = roost.ClaudeAgent().launch(store, task, False)
        self.assertFalse([arg for arg in plain if arg.startswith(("--remote-control", "--name"))])
        argv = roost.ClaudeAgent().launch(store, dict(task, remoteControl=True), False)
        # Each joined to its option: a name that starts with - is no option.
        self.assertIn("--remote-control=-fix the parser", argv)
        self.assertIn("--name=-fix the parser", argv)
        # The prompt still comes last, after --.
        self.assertEqual(argv[-2:], ["--", "Look"])
        # What your own command names stands.
        mine = dict(task, remoteControl=True, command=["claude", "--remote-control=mine", "-n", "mine"])
        argv = roost.ClaudeAgent().launch(store, mine, False)
        self.assertEqual([arg for arg in argv if arg.startswith(("--remote-control", "--name"))],
                         ["--remote-control=mine"])
        # Asked for, a Claude task's record keeps it, for a resume too;
        # another agent's has no app to show it in.
        made = self.create(name="phone", remoteControl=True)
        self.assertIs(store.read(made["id"])["remoteControl"], True)
        self.assertNotIn("remoteControl", self.create(name="plain"))
        other = self.create(name="codex", agent="codex", remoteControl=True,
                            command=[sys.executable, str(FAKE_AGENT), "codex"])
        self.assertNotIn("remoteControl", store.read(other["id"]))

    def test_codex_takes_the_helper_as_its_mcp_server_for_one_launch(self):
        store = roost.Store(str(self.state))
        task = dict(id="1234567890abcdef", command=["codex"], prompt="Look", runId="run")
        # Without it, Codex has none of Roost's.
        self.assertFalse([arg for arg in roost.CodexAgent().launch(store, task, False) if "mcp_servers" in arg])
        argv = roost.CodexAgent().launch(store, dict(task, mayOffer=True), False)
        # Config overrides on its command line, each after -c, so ~/.codex is as it was.
        given = [arg for arg in argv if arg.startswith("mcp_servers.")]
        self.assertTrue(all(argv[argv.index(arg) - 1] == "-c" for arg in given))
        # Under a name of its own: Codex merges these into a server of
        # yours by the same name, as one named roost.
        self.assertTrue(all(arg.startswith("mcp_servers.roost_task.") for arg in given))
        server = dict(arg[len("mcp_servers.roost_task."):].split("=", 1) for arg in given)
        self.assertEqual(json.loads(server.pop("command")), sys.executable)
        self.assertEqual(json.loads(server.pop("args")), [str(SOURCE.resolve()), "mcp", str(store.root), task["id"]])
        # An offer only waits in Roost, so its tools run without asking.
        self.assertEqual(server, dict(default_tools_approval_mode='"approve"'))
        # The prompt still comes last, after --, and a resume after the options.
        self.assertEqual(argv[-2:], ["--", "Look"])
        argv = roost.CodexAgent().launch(store, dict(task, mayOffer=True, agentSession="s"), True)
        self.assertEqual(argv[-2:], ["resume", "s"])
        self.assertTrue([arg for arg in argv if arg.startswith("mcp_servers.roost_task.command=")])
        # A folder with a character past the BMP is named by itself: TOML
        # has no escaped pair, as JSON would write it.
        odd = roost.Store(str(self.root / "\U0001f426 \"\u00e9tat\""))
        argv = roost.CodexAgent().launch(odd, dict(task, mayOffer=True), False)
        args = next(arg for arg in argv if arg.startswith("mcp_servers.roost_task.args="))
        self.assertIn(str(odd.root), json.loads(args.split("=", 1)[1]))
        # In its hooks' commands too.
        self.assertFalse([arg for arg in argv if "\\ud83d" in arg])
        self.assertTrue([arg for arg in argv if arg.startswith("hooks.Stop=") and "\U0001f426" in arg])
        # A control character JSON leaves as it is, DEL, TOML takes only
        # escaped (`make contract' has Codex read these).
        odd = roost.Store(str(self.root / "st\x7fate"))
        argv = roost.CodexAgent().launch(odd, dict(task, mayOffer=True), False)
        self.assertFalse([arg for arg in argv if "\x7f" in arg])
        args = next(arg for arg in argv if arg.startswith("mcp_servers.roost_task.args="))
        self.assertIn(str(odd.root), json.loads(args.split("=", 1)[1]))
        self.assertTrue([arg for arg in argv if arg.startswith("hooks.Stop=") and "st\\u007fate" in arg])

    def test_opencode_takes_the_helper_as_its_mcp_server_in_its_inline_config(self):
        store = roost.Store(str(self.state))
        agent = roost.OpenCodeAgent()
        task = dict(id="1234567890abcdef")
        # Without it, OpenCode has none of Roost's, and its plugin allows none.
        env = agent.environment(store, task, {})
        self.assertNotIn("mcp", json.loads(env["OPENCODE_CONFIG_CONTENT"]))
        self.assertEqual(env["ROOST_OPENCODE_TOOLS"], "")
        # With it, beside the servers your own inline config names.
        yours = json.dumps(dict(mcp=dict(mine=dict(type="remote", url="https://example.com/mcp"))))
        env = agent.environment(store, dict(task, mayOffer=True), dict(OPENCODE_CONFIG_CONTENT=yours))
        servers = json.loads(env["OPENCODE_CONFIG_CONTENT"])["mcp"]
        self.assertEqual(servers["mine"], dict(type="remote", url="https://example.com/mcp"))
        self.assertEqual(servers["roost"], dict(
            type="local", enabled=True, timeout=30000,
            command=[sys.executable, str(SOURCE.resolve()), "mcp", str(store.root), task["id"]]))
        # Its tools, as OpenCode names them, for the plugin to allow; a
        # page's only where the task may show one.
        self.assertEqual(env["ROOST_OPENCODE_TOOLS"],
                         "roost_list_projects,roost_note_decision,roost_propose_task,roost_show_image,"
                         "roost_withdraw_offer")
        env = agent.environment(store, dict(task, mayOffer=True, mayShowPages=True), {})
        self.assertEqual(env["ROOST_OPENCODE_TOOLS"],
                         "roost_list_projects,roost_note_decision,roost_propose_task,roost_show_image,"
                         "roost_show_widget,roost_withdraw_offer")
        # The launch itself names nothing of it.
        argv = agent.launch(store, dict(task, command=["opencode"], prompt="Look", mayOffer=True), False)
        self.assertEqual(argv, ["opencode", "--prompt=Look"])

    def test_pi_is_told_how_to_run_the_helper_as_its_mcp_server(self):
        store = roost.Store(str(self.state))
        task = dict(id="1234567890abcdef", command=["pi"], prompt="Look")
        # For Roost's extension to register; empty for a task that may not
        # offer, whatever its runner's environment came with.
        self.assertEqual(roost.PiAgent().environment(store, task, dict(ROOST_PI_TOOLS="[1]")),
                         dict(ROOST_PI_TOOLS="", ROOST_PI_INSTRUCTIONS="", ROOST_PI_LIVE=""))
        env = roost.PiAgent().environment(store, dict(task, mayOffer=True), {})
        self.assertEqual(json.loads(env["ROOST_PI_TOOLS"]), [str(SOURCE.resolve()), "mcp", str(store.root), task["id"]])
        # Its command line is as it was.
        self.assertEqual(roost.PiAgent().launch(store, dict(task, mayOffer=True), False),
                         roost.PiAgent().launch(store, task, False))

    def test_pi_is_told_where_to_keep_a_page_as_it_is_written(self):
        store = roost.Store(str(self.state))
        task = dict(id="1234567890abcdef", command=["pi"], prompt="Look", mayOffer=True)
        # Only a task that may show pages, whose Emacs is on this machine
        # to read them, and nothing of its runner's own.
        self.assertEqual(roost.PiAgent().environment(store, task, dict(ROOST_PI_LIVE="/elsewhere"))["ROOST_PI_LIVE"], "")
        for without in (dict(task, mayOffer=False, mayShowPages=True, pagesAsWritten=True),
                        dict(task, mayShowPages=True), dict(task, pagesAsWritten=True),
                        dict(task, mayShowPages=True, pagesAsWritten="yes")):
            self.assertEqual(roost.PiAgent().environment(store, without, {})["ROOST_PI_LIVE"], "")
        self.assertFalse((store.root / "live").exists())
        env = roost.PiAgent().environment(store, dict(task, mayShowPages=True, pagesAsWritten=True), {})
        self.assertEqual(env["ROOST_PI_LIVE"], str(store.root / "live" / "1234567890abcdef.json"))
        self.assertEqual(stat.S_IMODE((store.root / "live").stat().st_mode), 0o700)
        # Beside it, the page Emacs loads to show one being written: its
        # frame holds what every page starts with and nothing of an agent's,
        # and it alone takes what Emacs hands it.
        page = (store.root / "live" / "page.html").read_text()
        self.assertEqual(page, roost.live_page())
        self.assertIn('srcdoc="%s"' % html.escape(roost.WIDGET_HEAD, quote=True), page)
        self.assertIn("var roostHead = roostFrame.getAttribute('srcdoc');", page)
        self.assertIn("var roostHead = null;", roost.widget_page("<p>whole</p>"))

    def test_removing_a_task_takes_the_page_it_was_writing(self):
        store = roost.Store(str(self.state))
        task = dict(id="1234567890abcdef", command=["pi"], prompt="Look",
                    mayOffer=True, mayShowPages=True, pagesAsWritten=True)
        store.save(task)
        live = Path(roost.PiAgent().environment(store, task, {})["ROOST_PI_LIVE"])
        # As Roost's Pi extension writes it, and one it was killed writing.
        live.write_text(json.dumps(dict(id="1", title="A page", code="<p>secret</p>", whole=True)))
        part = live.with_name(live.name + ".part")
        part.write_text('{"id": "2", "code": "<p>sec')
        # As retiring, discarding and forgetting a task each end.
        store.remove(task["id"])
        self.assertFalse(store.path(task["id"]).exists())
        for left in (live, part):
            self.assertFalse(left.exists(), "%s stays after its task is gone" % left)
        # The page Emacs loads to show one being written is every task's.
        self.assertTrue((store.root / "live" / "page.html").exists())
        self.assertIn(html.escape(roost.WIDGET_HEAD + "<p>whole</p>", quote=True), roost.widget_page("<p>whole</p>"))

        # What Emacs goes by to leave a page it showed being written as it
        # is: the whole page's frame holds what that page's held, then the
        # agent's code, escaped, and no more (`roost--live-shows-p`).
        def frame(page):
            start = page.index(' srcdoc="') + len(' srcdoc="')
            return page[start:page.index('"', start)]
        code = "<p title=\"R&D's\">caf\u00e9</p>"
        self.assertEqual(frame(roost.widget_page(code)), frame(roost.live_page()) + html.escape(code, quote=True))

    @unittest.skipUnless(shutil.which("node"), "needs Node")
    def test_pis_extension_keeps_a_page_as_the_model_writes_it(self):
        store = roost.Store(str(self.state))
        roost.PiAgent().launch(store, dict(id="0" * 16, command=["pi"], prompt=None), False)
        extension = next(store.root.glob("pi-observer-*.mjs"))
        live = Path(self.temp.name) / "live.json"
        driver = Path(self.temp.name) / "live-driver.mjs"
        # Pi's updates of a call as its input streams: its start, two
        # more of it, and its end; then another tool's, and one too large.
        driver.write_text("""
import { existsSync, readFileSync } from "node:fs";
const { default: observe } = await import(%s);
const handlers = {};
observe({ on: (event, handler) => { handlers[event] = handler; } });
const read = () => existsSync(process.env.ROOST_PI_LIVE) ? JSON.parse(readFileSync(process.env.ROOST_PI_LIVE, "utf8")) : null;
const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
const seen = [];
if (!handlers.message_update) { console.log(JSON.stringify("no handler")); process.exit(0); }
const call = (name, args) => ({ type: "toolCall", id: "call_1", name, arguments: args });
const update = (type, name, args) => handlers.message_update({ assistantMessageEvent:
  type === "toolcall_end" ? { type, contentIndex: 1, toolCall: call(name, args) }
                          : { type, contentIndex: 1, partial: { content: [{ type: "text" }, call(name, args)] } } });
update("toolcall_start", "mcp__roost__show_widget", {});
seen.push(read());
await wait(250);
seen.push(read());
update("toolcall_delta", "mcp__roost__show_widget", { title: "Cl", widget_code: "<svg><circle" });
update("toolcall_delta", "mcp__roost__show_widget", { title: "Clock", widget_code: "<svg><circle r='1'/>" });
await wait(250);
seen.push(read());
update("toolcall_end", "mcp__roost__show_widget", { title: "Clock", widget_code: "<svg><circle r='1'/></svg>" });
seen.push(read());
update("toolcall_end", "mcp__roost__show_image", { path: "x.png" });
update("toolcall_end", "write", { path: "x", content: "y" });
handlers.message_update({ assistantMessageEvent: { type: "text_delta", delta: "hi" } });
update("toolcall_end", "mcp__roost__show_widget", { title: "Big", widget_code: "x".repeat(%d) });
await wait(250);
seen.push(read());
console.log(JSON.stringify(seen));
""" % (json.dumps(extension.as_uri()), roost.PAGE_LIMIT))

        def kept(path):
            env = dict(os.environ, ROOST_PYTHON=sys.executable, ROOST_HELPER="/dev/null", ROOST_PI_TOOLS="",
                       ROOST_PI_LIVE=path)
            done = subprocess.run(["node", str(driver)], env=env, check=True, timeout=30,
                                  capture_output=True, text=True)
            return json.loads(done.stdout.splitlines()[-1])
        # Nowhere to keep one: it does not listen at all.
        self.assertEqual(kept(""), "no handler")
        start = dict(id="call_1", title="", code="", whole=False)
        more = dict(id="call_1", title="Clock", code="<svg><circle r='1'/>", whole=False)
        whole = dict(id="call_1", title="Clock", code="<svg><circle r='1'/></svg>", whole=True)
        # Not at once, but within a moment; the latest of what came
        # meanwhile; all of it at once; and nothing of the rest.
        self.assertEqual(kept(str(live)), [None, start, more, whole, whole])
        self.assertFalse(Path(str(live) + ".part").exists())

    def pi_live(self, steps):
        """What Roost's Pi extension keeps of a page after each read in
        STEPS: [type, id, arguments] for Pi's update of a show_widget call,
        ["wait", ms], ["read"], or ["end", role] for a message's end."""
        store = roost.Store(str(self.state))
        roost.PiAgent().launch(store, dict(id="0" * 16, command=["pi"], prompt=None), False)
        extension = next(store.root.glob("pi-observer-*.mjs"))
        live = Path(self.temp.name) / "live.json"
        with contextlib.suppress(FileNotFoundError):
            live.unlink()
        driver = Path(self.temp.name) / "live-steps.mjs"
        driver.write_text("""
import { existsSync, readFileSync } from "node:fs";
const { default: observe } = await import(%s);
const handlers = {};
observe({ on: (event, handler) => { handlers[event] = handler; } });
const read = () => existsSync(process.env.ROOST_PI_LIVE) ? JSON.parse(readFileSync(process.env.ROOST_PI_LIVE, "utf8")) : null;
const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
const call = (id, args) => ({ type: "toolCall", id, name: "mcp__roost__show_widget", arguments: args });
const seen = [];
for (const [type, id, args] of JSON.parse(readFileSync(process.env.STEPS, "utf8"))) {
  if (type === "wait") await wait(id);
  else if (type === "read") { const page = read(); seen.push(page && page.code.length > 1000 ? { ...page, code: "" } : page); }
  else if (type === "end") handlers.message_end({ message: { role: id, stopReason: "aborted", content: [] } });
  else handlers.message_update({ assistantMessageEvent: type === "toolcall_end"
    ? { type, contentIndex: 1, toolCall: call(id, args) }
    : { type, contentIndex: 1, partial: { content: [{ type: "text" }, call(id, args)] } } });
}
console.log(JSON.stringify(seen));
""" % json.dumps(extension.as_uri()))
        env = dict(os.environ, ROOST_PYTHON=sys.executable, ROOST_HELPER="/dev/null", ROOST_PI_TOOLS="",
                   ROOST_PI_LIVE=str(live), STEPS=str(Path(self.temp.name) / "steps.json"))
        Path(env["STEPS"]).write_text(json.dumps(steps))
        done = subprocess.run(["node", str(driver)], env=env, check=True, timeout=60, capture_output=True, text=True)
        return json.loads(done.stdout.splitlines()[-1])

    @unittest.skipUnless(shutil.which("node"), "needs Node")
    def test_pis_extension_keeps_a_page_whole_only_when_the_helper_would_show_it(self):
        # The helper counts a page's bytes in UTF-8, escaped into its frame;
        # the extension counts as it does: a page just within and one just
        # past, in each kind of character, is whole there as the helper
        # shows it.
        room = roost.PAGE_LIMIT - len(roost.widget_page("").encode())
        cases = []
        for unit, cost in (("a", 1), ("é", 2), ("中", 3), ("\U0001f600", 4), ("<", 4), ("&", 5),
                           ("'", 6), ('"', 6), ("\ud800", 1)):
            for extra in (0, 1):
                cases.append(unit * (room // cost) + "a" * (room % cost + extra))
        steps = []
        for number, code in enumerate(cases):
            steps += [["toolcall_end", "call_%d" % number, dict(title="T", widget_code=code)], ["read"]]
        seen = self.pi_live(steps)
        for number, code in enumerate(cases):
            with self.subTest(case=number):
                whole = seen[number] is not None and seen[number]["id"] == "call_%d" % number
                with unittest.mock.patch.object(roost, "keep_shown"):
                    try:
                        roost.show_widget(roost.Store(str(self.state)), "0" * 16, "T", code)
                        shown = True
                    except roost.RoostError:
                        shown = False
                self.assertEqual((whole, shown), (number % 2 == 0, number % 2 == 0))

    @unittest.skipUnless(shutil.which("node"), "needs Node")
    def test_pis_extension_leaves_no_half_page(self):
        start = ["toolcall_start", "c1", {}]
        half = ["toolcall_delta", "c1", dict(title="Clock", widget_code="<svg><circle")]
        # Stopped with Esc, its message ends: the half it wrote goes, and
        # what Pi sent meanwhile is not written after.
        seen = self.pi_live([start, half, ["wait", 250], ["read"], ["toolcall_delta", "c1", dict(widget_code="<svg>")],
                             ["end", "assistant"], ["wait", 250], ["read"]])
        self.assertEqual(seen, [dict(id="c1", title="Clock", code="<svg><circle", whole=False), None])
        # Not when your message ends, nor once the page is whole.
        whole = ["toolcall_end", "c1", dict(title="Clock", widget_code="<svg/>")]
        seen = self.pi_live([start, half, ["wait", 250], ["end", "user"], ["read"],
                             whole, ["end", "assistant"], ["read"]])
        self.assertEqual([page["whole"] for page in seen], [False, True])
        # Past what Roost shows, the half it wrote goes too, as the call
        # will be refused; a whole page before it stays.
        big = "x" * roost.PAGE_LIMIT
        seen = self.pi_live([start, half, ["wait", 250], ["toolcall_end", "c1", dict(title="Big", widget_code=big)],
                             ["read"], ["toolcall_delta", "c1", dict(widget_code="<p>")], ["wait", 250], ["read"],
                             ["toolcall_end", "c2", dict(title="Clock", widget_code="<svg/>")], ["read"],
                             ["toolcall_end", "c3", dict(title="Big", widget_code=big)], ["read"]])
        # Nor is more of the call it refused written after.
        self.assertEqual([page and (page["id"], page["whole"]) for page in seen], [None, None, ("c2", True), ("c2", True)])

    @unittest.skipUnless(shutil.which("node"), "needs Node")
    def test_pis_extension_registers_the_helper_as_an_mcp_server(self):
        store = roost.Store(str(self.state))
        roost.PiAgent().launch(store, dict(id="0" * 16, command=["pi"], prompt=None), False)
        extension = next(store.root.glob("pi-observer-*.mjs"))
        driver = Path(self.temp.name) / "driver.mjs"
        driver.write_text(
            "const { default: observe } = await import(%s);\n"
            "const made = [];\n"
            "const pi = { on: () => {} };\n"
            "if (process.env.PI_HAS_MCP === 'yes') pi.registerMcpServer = (name, config) => made.push([name, config]);\n"
            "if (process.env.PI_HAS_MCP === 'off') pi.registerMcpServer = () => { throw new Error('no MCP'); };\n"
            "observe(pi);\n"
            "console.log(JSON.stringify(made));\n" % json.dumps(extension.as_uri()))
        arguments = roost.mcp_arguments(store, dict(id="0" * 16))

        def registered(has, tools=json.dumps(arguments), *options):
            env = dict(os.environ, ROOST_PYTHON=sys.executable, ROOST_HELPER="/dev/null", PI_HAS_MCP=has,
                       ROOST_PI_TOOLS=tools)
            done = subprocess.run(["node", str(driver), *options], env=env, check=True, timeout=30,
                                  capture_output=True, text=True)
            return json.loads(done.stdout.splitlines()[-1])

        # Declared to the model as Pi's own tools are, for this session alone.
        (name, config), = registered("yes")
        self.assertEqual(name, "roost")
        self.assertEqual((config["command"], config["args"], config["exposure"]), (sys.executable, arguments, "direct"))
        # A task that may not offer, a Pi with no MCP client, one that
        # refuses, and words that are no arguments: Pi starts all the same.
        self.assertEqual(registered("yes", ""), [])
        self.assertEqual(registered("no"), [])
        self.assertEqual(registered("off"), [])
        self.assertEqual(registered("yes", "{"), [])
        # Nor with Pi's MCP client off for the run, which Pi would report as an error.
        self.assertEqual(registered("yes", json.dumps(arguments), "--no-mcp"), [])

    @unittest.skipUnless(shutil.which("node"), "needs Node")
    def test_pi_hears_what_roosts_server_says_of_its_tools(self):
        # Pi puts a server's instructions nowhere its model reads for tools
        # it gives it directly, so Roost's extension puts them in the
        # system prompt, each run.
        store = roost.Store(str(self.state))
        roost.PiAgent().launch(store, dict(id="0" * 16, command=["pi"], prompt=None), False)
        extension = next(store.root.glob("pi-observer-*.mjs"))
        driver = Path(self.temp.name) / "prompt.mjs"
        driver.write_text(
            "const { default: observe } = await import(%s);\n"
            "const handlers = {};\n"
            "const pi = { on: (name, handler) => { handlers[name] = handler; } };\n"
            "if (process.env.PI_HAS_MCP === 'yes') pi.registerMcpServer = () => {};\n"
            "if (process.env.PI_HAS_MCP === 'off') pi.registerMcpServer = () => { throw new Error('no MCP'); };\n"
            "observe(pi);\n"
            "const start = handlers.before_agent_start;\n"
            "if (!start) { console.log('null'); process.exit(0); }\n"
            "const sections = { context: 'yours' };\n"
            "const now = await start({ systemPrompt: 'Pi.', systemPromptOptions: { sections } });\n"
            "const before = await start({ systemPrompt: 'Pi.' });\n"
            "const again = await start({ systemPrompt: 'Pi.\\n\\n' + process.env.ROOST_PI_INSTRUCTIONS });\n"
            "console.log(JSON.stringify({ now: now ?? null, sections, before, again: again ?? null }));\n"
            % json.dumps(extension.as_uri()))
        task = dict(id="0" * 16, mayOffer=True, agent="pi")
        said = roost.PiAgent().environment(store, task, {})["ROOST_PI_INSTRUCTIONS"]
        self.assertEqual(said, roost.mcp_instructions(task))
        self.assertIn("note it with note_decision", said)
        self.assertIn("offer it with propose_task", said)
        self.assertNotIn("show_widget", said)
        # What a conversation is told, and of pages where it may show them.
        self.assertIn("show_widget", roost.mcp_instructions(dict(task, mayShowPages=True)))
        self.assertIn("belongs to no project", roost.mcp_instructions(dict(task, conversation=True)))
        # Nothing where the task may not offer, which has no tools to hear of.
        self.assertEqual(roost.PiAgent().environment(store, dict(task, mayOffer=False), {})["ROOST_PI_INSTRUCTIONS"],
                         "")

        def heard(has, instructions=said, tools=json.dumps(roost.mcp_arguments(store, task))):
            env = dict(os.environ, ROOST_PYTHON=sys.executable, ROOST_HELPER="/dev/null", PI_HAS_MCP=has,
                       ROOST_PI_TOOLS=tools, ROOST_PI_INSTRUCTIONS=instructions)
            done = subprocess.run(["node", str(driver)], env=env, check=True, timeout=30,
                                  capture_output=True, text=True)
            return json.loads(done.stdout.splitlines()[-1])

        # A section of its own, beside Pi's and other extensions'.
        got = heard("yes")
        self.assertIsNone(got["now"])
        self.assertEqual(got["sections"], dict(context="yours", roost=said))
        # A Pi whose prompt has no sections: at its end, once.
        self.assertEqual(got["before"], dict(systemPrompt="Pi.\n\n" + said))
        self.assertIsNone(got["again"])
        # Without Roost's tools, nothing: no task tools, no MCP client, or
        # one that refuses the server.
        self.assertIsNone(heard("yes", tools=""))
        self.assertIsNone(heard("no"))
        self.assertIsNone(heard("off"))
        self.assertIsNone(heard("yes", instructions=""))

    def test_every_agent_may_offer_and_only_when_asked(self):
        # Asked for: the task's record says so, and keeps it for a resume.
        task = self.create(name="parent", mayOffer=True)
        self.assertIs(roost.Store(str(self.state)).read(task["id"])["mayOffer"], True)
        self.assertTrue(self.request("stop", id=task["id"])["ok"])
        self.assertTrue(self.request("resume", id=task["id"])["ok"])
        argv = roost.ClaudeAgent().launch(roost.Store(str(self.state)),
                                          roost.Store(str(self.state)).read(task["id"]), True)
        self.assertTrue([arg for arg in argv if arg.startswith("--mcp-config=")])
        # Not asked for.
        self.assertNotIn("mayOffer", self.create(name="plain"))
        # Each of the other agents takes the tools its own way.
        for agent in ("codex", "pi", "opencode"):
            with self.subTest(agent=agent):
                other = self.create(name=agent, agent=agent, mayOffer=True, mayShowPages=True,
                                    command=[sys.executable, str(FAKE_AGENT), agent])
                record = roost.Store(str(self.state)).read(other["id"])
                self.assertIs(record["mayOffer"], True)
                self.assertIs(record["mayShowPages"], True)
                # No Emacs said it would show a page as it is written.
                self.assertNotIn("pagesAsWritten", record)
                self.assertNotIn("mayOffer", self.create(name="plain " + agent, agent=agent,
                                                         command=[sys.executable, str(FAKE_AGENT), agent]))

    def test_the_mcp_server_runs_as_the_agent_starts_it(self):
        # A process of its own, over its standard input and output, which
        # answers a newer protocol's first request as one it doesn't know,
        # and ends with its input.
        task = self.create(name="parent")
        lines = [dict(id="new", method="server/discover"),
                 dict(id=1, method="initialize", params=dict(protocolVersion="2025-11-25", capabilities={})),
                 dict(method="notifications/initialized"), dict(id=2, method="tools/list"),
                 dict(id=3, method="tools/call", params=dict(name="read_task", arguments={})),
                 dict(id=4, method="ping")]
        ran = subprocess.run([sys.executable, str(SOURCE), "mcp", str(self.state), task["id"]], timeout=30,
                             input="".join(json.dumps(dict(line, jsonrpc="2.0")) + "\n" for line in lines),
                             capture_output=True, text=True)
        self.assertEqual((ran.returncode, ran.stderr), (0, ""))
        replies = {reply["id"]: reply for reply in map(json.loads, ran.stdout.splitlines())}
        self.assertEqual(replies["new"]["error"]["code"], -32601)
        self.assertEqual(replies[1]["result"]["protocolVersion"], "2025-11-25")
        self.assertIn("offer it with propose_task", replies[1]["result"]["instructions"])
        # Two tools, one that only records an offer and one that only
        # reads: an agent that asks before a tool unless told it changes
        # nothing, as Codex does, needn't ask.
        tools = {tool["name"]: tool for tool in replies[2]["result"]["tools"]}
        self.assertEqual(sorted(tools), ["list_projects", "note_decision", "propose_task", "show_image",
                                         "withdraw_offer"])
        self.assertIn("withdraw it with withdraw_offer", replies[1]["result"]["instructions"])
        self.assertIn("note it with note_decision", replies[1]["result"]["instructions"])
        self.assertIn("show it with show_image", replies[1]["result"]["instructions"])
        for tool in tools.values():
            self.assertFalse(tool["annotations"]["destructiveHint"])
            self.assertFalse(tool["annotations"]["openWorldHint"])
        self.assertTrue(tools["list_projects"]["annotations"]["readOnlyHint"])
        self.assertEqual(replies[3]["error"]["message"], "Unknown tool: read_task")
        self.assertEqual(replies[4]["result"], {})

    def test_a_line_nested_too_deep_to_read_does_not_end_the_mcp_server(self):
        # "A bug answers its request rather than ending the server."
        task = self.create(name="parent")
        after = json.dumps(dict(jsonrpc="2.0", id="after", method="ping"))
        reader, writer = io.StringIO("[" * 100000 + "\n" + after + "\n"), io.BytesIO()
        roost.McpServer(roost.Store(str(self.state)), task["id"], reader, writer).serve()
        self.assertEqual([json.loads(line)["id"] for line in writer.getvalue().splitlines()], ["after"])
        # The same of the process an agent starts.
        ran = subprocess.run([sys.executable, str(SOURCE), "mcp", str(self.state), task["id"]], timeout=30,
                             input="[" * 100000 + "\n" + after + "\n", capture_output=True, text=True)
        self.assertEqual((ran.returncode, ran.stderr), (0, ""))
        self.assertEqual([json.loads(line)["id"] for line in ran.stdout.splitlines()], ["after"])

    def call(self, task, tool, **arguments):
        """What TASK's agent is told as it calls TOOL of Roost's with ARGUMENTS."""
        return self.serve(task, dict(id="call", method="tools/call", params=dict(
            name=tool, arguments=arguments)))["call"]["result"]

    def test_an_agent_shows_a_page_it_wrote_which_emacs_fetches(self):
        # Only where you let it: the tool is not listed, called or allowed
        # without asking for a task made without `mayShowPages`.
        plain = self.create(name="plain", mayOffer=True)
        listed = self.serve(plain, dict(id=1, method="initialize", params={}),
                            dict(id=2, method="tools/list"),
                            dict(id=3, method="tools/call", params=dict(
                                name="show_widget", arguments=dict(title="t", widget_code="<p>x</p>"))))
        self.assertNotIn("show_widget", [tool["name"] for tool in listed[2]["result"]["tools"]])
        self.assertNotIn("show_widget", listed[1]["result"]["instructions"])
        self.assertEqual(listed[3]["error"]["code"], -32602)
        store = roost.Store(str(self.state))
        self.assertNotIn("mayShowPages", store.read(plain["id"]))
        # Nor without the tools it comes with.
        self.assertNotIn("mayShowPages", store.read(self.create(name="bare", mayShowPages=True)["id"]))
        # A page as it is written comes with pages, where its Emacs asks.
        self.assertNotIn("pagesAsWritten", store.read(
            self.create(name="no pages", mayOffer=True, pagesAsWritten=True)["id"]))
        self.assertIs(store.read(self.create(name="as written", mayOffer=True, mayShowPages=True,
                                             pagesAsWritten=True)["id"])["pagesAsWritten"], True)

        task = self.create(name="parent", mayOffer=True, mayShowPages=True)
        listed = self.serve(task, dict(id=1, method="initialize", params={}), dict(id=2, method="tools/list"))
        self.assertIn("show_widget", [tool["name"] for tool in listed[2]["result"]["tools"]])
        self.assertIn("write a page with show_widget", listed[1]["result"]["instructions"])
        # The tool says of itself, before anything else, when to call it:
        # without that, real Claude Code tasks asked plainly for a page
        # reached for Claude's own Artifact, which publishes one, more
        # often than not.
        said = next(tool for tool in listed[2]["result"]["tools"] if tool["name"] == "show_widget")["description"]
        self.assertTrue(said.startswith("When the user asks for a page, write it and show it with this tool, not "
                                        "one that publishes it, unless they ask to publish or share one. "), said)
        argv = roost.ClaudeAgent().launch(store, store.read(task["id"]), False)
        allowed = json.loads(Path(argv[argv.index("--settings") + 1]).read_text())["permissions"]["allow"]
        self.assertIn("mcp__roost__show_widget", allowed)

        code = "<button onclick=\"sendPrompt('Go on')\">Go on</button>"
        said = self.call(task, "show_widget", title="next\tstep", widget_code=code)
        self.assertNotIn("isError", said)
        self.assertIn("next?step", said["content"][0]["text"])
        listed = next(row for row in self.request("list")["result"] if row["id"] == task["id"])["shown"]
        self.assertEqual((listed["name"], listed["kind"]), ("next?step", "html"))
        fetched = self.request("shown", id=task["id"])["result"]
        page = base64.b64decode(fetched["data"]).decode()
        # None of its code is in the page itself: it is the text of a frame
        # that can run scripts and no more, under a policy that reaches
        # nothing but four hosts of libraries.
        self.assertNotIn(code, page)
        self.assertIn(html.escape(code, quote=True), page)
        self.assertIn('<iframe id="widget" sandbox="allow-scripts" srcdoc="', page)
        self.assertEqual(page.count("<iframe"), 1)
        self.assertTrue(page.startswith("<!doctype html><meta charset=utf-8>\n<meta http-equiv=\"Content-Security-Policy\" "
                                        "content=\"default-src 'none'"))
        self.assertIn("function sendPrompt", html.unescape(page))
        # Code that tries to end the frame's text early stays inside it.
        self.call(task, "show_widget", title="out", widget_code='"></iframe><script>top.location="http://x/"</script>')
        page = base64.b64decode(self.request("shown", id=task["id"])["result"]["data"]).decode()
        self.assertEqual((page.count("<iframe"), page.count("</iframe>")), (1, 1))
        self.assertNotIn('top.location="http', page)
        self.assertEqual([file.suffix for file in store.shown(task["id"]).iterdir()], [".html"])
        # It takes the place of an image, and an image of it.
        png = b"\x89PNG\r\n\x1a\n" + b"pixels"
        (Path(store.read(task["id"])["worktree"]) / "shot.png").write_bytes(png)
        self.assertNotIn("isError", self.call(task, "show_image", path="shot.png"))
        self.assertEqual([file.suffix for file in store.shown(task["id"]).iterdir()], [".png"])
        # Nothing, or more than Roost shows, is refused and changes nothing.
        for bad in ("", "  ", None, "x" * (roost.PAGE_LIMIT + 1)):
            self.assertTrue(self.call(task, "show_widget", title="t", widget_code=bad)["isError"])
        self.assertEqual(self.request("shown", id=task["id"])["result"]["kind"], "png")
        # With no title it still has a name to be called by.
        self.call(task, "show_widget", widget_code="<svg></svg>")
        self.assertEqual(next(row for row in self.request("list")["result"] if row["id"] == task["id"])["shown"]["name"], "a page")

    def test_an_agent_notes_its_choices_which_emacs_lists(self):
        task = self.create(name="parent", mayOffer=True)
        store = roost.Store(str(self.state))
        before = store.read(task["id"])
        said = self.call(task, "note_decision", decision="Keep notes in the task's record",
                         why="Emacs reads the record already, at each refresh",
                         instead="A file in the worktree, which Git would show as a change",
                         plan="Show the agent's\nchoices in the panel")
        self.assertNotIn("isError", said, said)
        self.assertIn("Noted.", said["content"][0]["text"])
        # No event of the agent's: its status and what you have seen stay.
        after = store.read(task["id"])
        self.assertEqual((after["status"], after.get("updatedAt")), (before["status"], before.get("updatedAt")))
        # Its own stamp says which reply knows the notes better.
        self.assertGreater(after["decisionsAt"], before["updatedAt"])
        listed = next(row for row in self.request("list")["result"] if row["id"] == task["id"])
        [note] = listed["decisions"]
        self.assertEqual((note["decision"], note["why"], note["instead"]),
                         ("Keep notes in the task's record", "Emacs reads the record already, at each refresh",
                          "A file in the worktree, which Git would show as a change"))
        # One paragraph, as the panel shows it.
        self.assertEqual(listed["decisionPlan"]["text"], "Show the agent's choices in the panel")
        # A note with no plan keeps the plan, and what it ruled out is
        # optional.
        self.call(task, "note_decision", decision="Cap each part", why="The record goes to Emacs whole")
        listed = next(row for row in self.request("list")["result"] if row["id"] == task["id"])
        self.assertEqual([note["decision"] for note in listed["decisions"]],
                         ["Keep notes in the task's record", "Cap each part"])
        self.assertNotIn("instead", listed["decisions"][1])
        self.assertEqual(listed["decisionPlan"]["text"], "Show the agent's choices in the panel")
        # Refused, and nothing changes: no why, too long, or what doesn't
        # show as itself.
        for bad in (dict(decision="x"), dict(why="y"), dict(decision=" ", why="y"),
                    dict(decision="x" * (roost.DECISION_LIMITS["decision"] + 1), why="y"),
                    dict(decision="x", why="y\u202ez")):
            self.assertTrue(self.call(task, "note_decision", **bad)["isError"], bad)
        self.assertEqual(len(store.read(task["id"])["decisions"]), 2)
        # Only the latest are kept.
        for number in range(roost.DECISIONS_KEPT):
            self.call(task, "note_decision", decision="Choice %d" % number, why="Because")
        kept = store.read(task["id"])["decisions"]
        self.assertEqual(len(kept), roost.DECISIONS_KEPT)
        self.assertEqual(kept[-1]["decision"], "Choice %d" % (roost.DECISIONS_KEPT - 1))
        # Every note stays in the task's log, each with what it was about,
        # also once the task is gone.
        logged = [json.loads(line) for line in store.decisions(task["id"]).read_text().splitlines()]
        self.assertEqual(len(logged), roost.DECISIONS_KEPT + 2)
        self.assertEqual({key: logged[0][key] for key in ("task", "name", "repo", "branch", "decision", "plan")},
                         dict(task=task["id"], name="parent", repo=before["repo"], branch=before["branch"],
                              decision="Keep notes in the task's record",
                              plan="Show the agent's choices in the panel"))
        self.assertEqual(logged[-1]["id"], kept[-1]["id"])
        self.assertNotIn("plan", logged[1])
        self.assertEqual(oct(store.decisions(task["id"]).parent.stat().st_mode & 0o777), "0o700")
        # A record another wrote, damaged or by hand, sends only the notes
        # this helper would write.
        record = store.read(task["id"])
        record["decisions"] = [dict(decision="no id", why="w"), "text", kept[0]]
        record["decisionPlan"] = "a string"
        store.save(record)
        listed = next(row for row in self.request("list")["result"] if row["id"] == task["id"])
        self.assertEqual(listed["decisions"], [kept[0]])
        self.assertNotIn("decisionPlan", listed)
        # A stopped task notes nothing.
        record["status"] = "stopped"
        store.save(record)
        self.assertTrue(self.call(task, "note_decision", decision="x", why="y")["isError"])
        store.remove(task["id"])
        self.assertEqual(len(store.decisions(task["id"]).read_text().splitlines()), roost.DECISIONS_KEPT + 2)

    def test_an_agent_shows_an_image_which_emacs_fetches(self):
        task = self.create(name="parent", mayOffer=True)
        store = roost.Store(str(self.state))
        worktree = Path(store.read(task["id"])["worktree"])
        png = b"\x89PNG\r\n\x1a\n" + b"pixels"
        (worktree / "shot.png").write_bytes(png)
        before = store.read(task["id"])
        # By a path in its worktree, or a whole one.
        said = self.call(task, "show_image", path="shot.png")
        self.assertNotIn("isError", said, said)
        self.assertIn("Shown.", said["content"][0]["text"])
        # No event of the agent's: its status and what you have seen stay.
        after = store.read(task["id"])
        self.assertEqual((after["status"], after.get("updatedAt")), (before["status"], before.get("updatedAt")))
        listed = self.request("list")["result"][0]["shown"]
        self.assertEqual((listed["name"], listed["kind"]), ("shot.png", "png"))
        # Emacs fetches Roost's copy, which stays as the file changes or goes.
        (worktree / "shot.png").unlink()
        fetched = self.request("shown", id=task["id"])
        self.assertTrue(fetched["ok"], fetched)
        fetched = fetched["result"]
        self.assertEqual((fetched["id"], base64.b64decode(fetched["data"])), (listed["id"], png))
        # A name is taken as given, to its last space.
        (worktree / "shot.png ").write_bytes(png + b"spaced")
        (worktree / "shot.png").write_text("not this one")
        self.assertNotIn("isError", self.call(task, "show_image", path="shot.png "))
        self.assertEqual(base64.b64decode(self.request("shown", id=task["id"])["result"]["data"]), png + b"spaced")
        # The next takes its place, and its copy the other's.
        outside = self.root / "chart.gif"
        outside.write_bytes(b"GIF89a" + b"frames")
        self.assertNotIn("isError", self.call(task, "show_image", path=str(outside)))
        fetched = self.request("shown", id=task["id"])["result"]
        self.assertEqual((fetched["name"], base64.b64decode(fetched["data"])), ("chart.gif", b"GIF89a" + b"frames"))
        self.assertEqual([file.name for file in store.shown(task["id"]).iterdir()], [fetched["id"] + ".gif"])
        # Shown at once, as by two of its subagents, the record names one
        # whose copy is there: neither removes the other's as an older one.
        def show(n):
            ran = subprocess.run([sys.executable, str(SOURCE), "mcp", str(self.state), task["id"]], timeout=60,
                                 input=json.dumps(dict(jsonrpc="2.0", id=1, method="tools/call", params=dict(
                                     name="show_image", arguments=dict(path=str(outside))))) + "\n",
                                 capture_output=True, text=True)
            return json.loads(ran.stdout.splitlines()[0])["result"]
        with concurrent.futures.ThreadPoolExecutor(8) as pool:
            for said in pool.map(show, range(16)):
                self.assertNotIn("isError", said, said)
        fetched = self.request("shown", id=task["id"])
        self.assertTrue(fetched["ok"], fetched)
        self.assertEqual([file.name for file in store.shown(task["id"]).iterdir()], [fetched["result"]["id"] + ".gif"])
        # Only an image, by what the file holds, and of a size Emacs can take.
        (worktree / "notes.png").write_text("#!/bin/sh\n")
        # Refused in the same words whatever is wrong, as the tool needs no
        # permission: not whether a file is there, nor how large it is.
        (worktree / "huge.png").write_bytes(png + b"\0" * roost.SHOWN_LIMIT)
        for path in ("notes.png", "missing.png", str(worktree), "huge.png", "~nosuchuser-roost/shot.png"):
            refused = self.call(task, "show_image", path=path)
            self.assertTrue(refused.get("isError"), refused)
            self.assertEqual(refused["content"][0]["text"], "%s is not an image Roost can show: a PNG, JPEG, GIF "
                             "or WebP file of at most 8 MB" % path)
        self.assertIn("Give the path", self.call(task, "show_image", path="")["content"][0]["text"])
        self.assertEqual(self.request("shown", id=task["id"])["result"]["name"], "chart.gif")
        # Several together, in order: each has its copy, and its own name.
        (worktree / "before.png").write_bytes(png + b"before")
        (worktree / "after.png").write_bytes(png + b"after")
        said = self.call(task, "show_image", paths=["before.png", "after.png"])
        self.assertNotIn("isError", said, said)
        self.assertIn("Roost shows before.png and after.png beside", said["content"][0]["text"])
        listed = self.request("list")["result"][0]["shown"]
        self.assertEqual((listed["name"], [part["name"] for part in listed["images"]]),
                         ("before.png and after.png", ["before.png", "after.png"]))
        fetched = self.request("shown", id=task["id"])["result"]
        self.assertNotIn("data", fetched)
        self.assertEqual([(part["name"], base64.b64decode(part["data"])) for part in fetched["images"]],
                         [("before.png", png + b"before"), ("after.png", png + b"after")])
        self.assertEqual(sorted(file.name for file in store.shown(task["id"]).iterdir()),
                         sorted(part["id"] + ".png" for part in fetched["images"]))
        # The first is what an Emacs that knows of one image reads.
        self.assertEqual((listed["id"], listed["kind"]), (listed["images"][0]["id"], "png"))
        # Three and more are named by the first.
        said = self.call(task, "show_image", paths=["before.png", "after.png", str(outside)])
        self.assertIn("Roost shows before.png and 2 more beside", said["content"][0]["text"])
        self.assertEqual(len(list(store.shown(task["id"]).iterdir())), 3)
        # One of them that is no image refuses them all, in the words for
        # one, and what was shown stays.
        refused = self.call(task, "show_image", paths=["before.png", "notes.png"])
        self.assertEqual(refused["content"][0]["text"], "notes.png is not an image Roost can show: a PNG, JPEG, GIF "
                         "or WebP file of at most 8 MB")
        # So do too many, too much, none, both ways of naming them, and
        # what is no list.
        (worktree / "big.png").write_bytes(png + b"\0" * (roost.SHOWN_LIMIT - 100))
        for arguments, why in ((dict(paths=["before.png"] * 7), "at most 6 images together"),
                               (dict(paths=["big.png"] * 3), "at most 16 MB of images together"),
                               (dict(paths=[]), "Give the path"),
                               (dict(paths=["before.png", ""]), "Give the path"),
                               (dict(path="before.png", paths=["after.png"]), "Give path, for one image, or paths"),
                               (dict(paths="before.png"), "Give path, for one image, or paths")):
            refused = self.call(task, "show_image", **arguments)
            self.assertTrue(refused.get("isError"), refused)
            self.assertIn(why, refused["content"][0]["text"])
        self.assertEqual(self.request("shown", id=task["id"])["result"]["name"], "before.png and 2 more")
        self.assertEqual(len(list(store.shown(task["id"]).iterdir())), 3)
        # One alone, given as a list, is one image.
        self.assertNotIn("isError", self.call(task, "show_image", paths=[str(outside)]))
        fetched = self.request("shown", id=task["id"])["result"]
        self.assertEqual((fetched["name"], "images" in fetched, base64.b64decode(fetched["data"])),
                         ("chart.gif", False, b"GIF89a" + b"frames"))
        # A record that names more than this helper keeps names nothing.
        record = store.read(task["id"])
        record["shown"]["images"] = [dict(id="0a1b2c3d", name="x", kind="html")] * 2
        store.save(record)
        self.assertNotIn("shown", self.request("list")["result"][0])
        self.assertNotIn("isError", self.call(task, "show_image", path=str(outside)))
        # A record's own word for what was shown is not taken: only what
        # this helper wrote.
        record = store.read(task["id"])
        record["shown"] = dict(id="../../x", name="x", kind="png", at="now")
        store.save(record)
        self.assertNotIn("shown", self.request("list")["result"][0])
        self.assertFalse(self.request("shown", id=task["id"])["ok"])
        # It goes with the task.
        self.assertNotIn("isError", self.call(task, "show_image", path=str(outside)))
        told = self.request("discard", id=task["id"], dryRun=True)["result"]["discard"]
        self.assertTrue(self.request("discard", id=task["id"], expect=told["commit"])["ok"])
        self.assertFalse(store.shown(task["id"]).exists())

    def test_a_conversation_offers_tasks_in_your_projects(self):
        # It has no project of its own, so it plans: each task it would
        # split a piece of work into waits under it, for you to start.
        self.create(name="earlier")
        talk = self.create(name="Conversation 09:15", directory="/nowhere", conversation=True, mayOffer=True)
        replies = self.serve(talk)
        said = replies["hello"]["result"]["instructions"]
        self.assertIn("belongs to no project", said)
        self.assertIn("naming its project", said)
        # Claude is told what it reads them with, without asking; another
        # agent, which may ask, only to read them.
        self.assertIn("projects' files with your Read, Grep and Glob tools, which need no permission there, before", said)
        other = self.create(name="Conversation 09:16", directory="/nowhere", conversation=True, mayOffer=True,
                            agent="codex", command=[sys.executable, str(FAKE_AGENT), "codex"])
        said = self.serve(other)["hello"]["result"]["instructions"]
        self.assertIn("Read those projects' files before you plan", said)
        self.assertNotIn("Glob", said)
        # The projects this host has run tasks in, and not Roost's own.
        self.assertEqual(self.call(talk, "list_projects")["content"][0]["text"], str(self.repo.resolve()))
        # Which it reads without asking, to plan, and changes only by asking.
        store = roost.Store(str(self.state))
        argv = roost.ClaudeAgent().launch(store, store.read(talk["id"]), False)
        allowed = json.loads(Path(argv[argv.index("--settings") + 1]).read_text())["permissions"]["allow"]
        self.assertEqual(allowed, ["mcp__roost__propose_task", "mcp__roost__list_projects", "mcp__roost__show_image",
                                   "mcp__roost__withdraw_offer", "mcp__roost__note_decision",
                                   "Read(/%s/**)" % self.repo.resolve()])
        # Without one, it is told to name it.
        refused = self.call(talk, "propose_task", title="Fix add", brief="Fix add in calc.py.")
        self.assertTrue(refused["isError"])
        self.assertIn("give the folder of the project", refused["content"][0]["text"])
        said = self.call(talk, "propose_task", title="Fix add", brief="Fix add in calc.py.", project=str(self.repo))
        self.assertNotIn("isError", said, said)
        self.assertIn("under this conversation", said["content"][0]["text"])
        [offer] = self.request("inspect", id=talk["id"])["result"]["offers"]
        self.assertEqual((offer["title"], offer["project"]), ("Fix add", str(self.repo)))
        # Started there as Emacs does from its draft, from that project's
        # own branch, and shown under the conversation.
        self.assertTrue(self.request("take-offer", id=talk["id"], offer=offer["id"])["ok"])
        reply = self.request("create", directory=offer["project"], name=offer["title"], prompt=offer["brief"],
                             parent=talk["id"], createId=uuid.uuid4().hex[:24], socket=self.socket,
                             command=[sys.executable, str(FAKE)])
        self.assertTrue(reply["ok"], reply)
        made = reply["result"]
        self.assertEqual((made["repo"], made["parent"], made["integrationBranch"]),
                         (str(self.repo.resolve()), talk["id"], "main"))
        self.assertNotIn("conversation", made)
        # More than a task's three: a plan is several tasks.
        for n in range(roost.CONVERSATION_OFFER_LIMIT):
            self.assertNotIn("isError", self.call(talk, "propose_task", title="Part %d" % n, brief="Do part %d." % n,
                                                  project=str(self.repo)))
        full = self.call(talk, "propose_task", title="One more", brief="And this.", project=str(self.repo))
        self.assertIn("%d offers" % roost.CONVERSATION_OFFER_LIMIT, full["content"][0]["text"])

    def test_the_projects_listed_leave_out_a_task_retired_meanwhile(self):
        # Its marker, found as the list is read, is gone by the time it is
        # dated: a conversation started then still starts, and the list
        # still answers its agent.
        self.create(name="earlier")
        store = roost.Store(str(self.state))
        found = Path.glob
        gone = store.root / "worktrees" / "retired meanwhile" / roost.REPOSITORY_MARKER
        with patch.object(Path, "glob", lambda path, pattern: [*found(path, pattern), gone]):
            self.assertEqual(roost.known_projects(store), [str(self.repo.resolve())])

    def test_a_conversation_reads_without_asking_only_where_its_rule_says_so(self):
        # A rule for a folder is a pattern, where [ ] ? and \ match other
        # folders than the one named: such a project asks at each read.
        store = roost.Store(str(self.state))
        task = dict(id="0123456789abcdef", runId="r", mayOffer=True, conversation=True)
        projects = ["/srv/plain", "/srv/app[2]", "/srv/what?", "/srv/back\\slash"]
        with patch.object(roost, "known_projects", lambda _store: projects):
            settings = json.loads(Path(roost.claude_hook_settings(store, task)).read_text())
        self.assertEqual(settings["permissions"]["allow"],
                         ["mcp__roost__propose_task", "mcp__roost__list_projects", "mcp__roost__show_image",
                          "mcp__roost__withdraw_offer", "mcp__roost__note_decision", "Read(//srv/plain/**)"])

    def test_an_offer_names_only_a_repository_of_yours(self):
        parent = self.create(name="parent")
        other = self.root / "other project"
        other.mkdir()
        roost.git(other, "init", "-q", "-b", "main")

        def refused(project, why):
            said = self.call(parent, "propose_task", title="Fix add", brief="Fix add.", project=project)
            self.assertTrue(said.get("isError"), said)
            self.assertIn(why, said["content"][0]["text"])
            self.assertFalse(roost.Store(str(self.state)).read(parent["id"]).get("offers"))

        refused(str(self.root / "nowhere"), "is no Git repository's folder")
        refused("other project", "by its whole path")
        refused(str(self.state / "conversations"), "is no Git repository's folder")
        refused(str(other) + "\x1b[2J", "U+001B")
        # Roost's own, once it has one.
        self.create(name="Conversation 09:15", directory="/nowhere", conversation=True)
        refused(str(self.state / "conversations"), "is Roost's own")
        # Another project of yours, by its folder, however it is spelled.
        said = self.call(parent, "propose_task", title="Fix add", brief="Fix add.",
                         project=str(other / ".." / "other project"))
        self.assertNotIn("isError", said, said)
        [offer] = roost.Store(str(self.state)).read(parent["id"])["offers"]
        self.assertEqual(offer["project"], str(other))
        # Its own project is said by leaving it out, and offering it again
        # there takes the other away.
        self.assertNotIn("isError", self.call(parent, "propose_task", title="Fix add", brief="Fix add here.",
                                              project=str(self.repo)))
        [offer] = roost.Store(str(self.state)).read(parent["id"])["offers"]
        self.assertNotIn("project", offer)
        self.assertEqual(offer["brief"], "Fix add here.")

    def test_the_mcp_server_answers_in_utf_8_whatever_the_locale(self):
        # An agent waits for every answer until you stop it.
        task = self.create(name="parent")
        lines = [dict(id=1, method="tools/call", params=dict(name="café")),
                 dict(id=2, method="tools/call", params=dict(name="propose_task", arguments=dict(
                     title="Fix café 漢字", brief="Fix the café page.")))]
        ran = subprocess.run([sys.executable, str(SOURCE), "mcp", str(self.state), task["id"]], timeout=30,
                             input="".join(json.dumps(dict(line, jsonrpc="2.0")) + "\n" for line in lines).encode(),
                             capture_output=True, env=dict(os.environ, PYTHONIOENCODING="ascii", LC_ALL="C"))
        replies = {reply["id"]: reply for reply in map(json.loads, ran.stdout.decode().splitlines())}
        self.assertEqual(replies[1]["error"]["message"], "Unknown tool: café")
        self.assertNotIn("isError", replies[2]["result"])
        self.assertEqual(roost.Store(str(self.state)).read(task["id"])["offers"][0]["title"],
                         "Fix café 漢字")

    def test_an_offer_waits_under_its_task_while_its_agent_goes_on(self):
        parent = self.create(name="parent")
        store = roost.Store(str(self.state))
        # One you have seen since its agent's last event.
        record = store.read(parent["id"])
        store.save(dict(record, seen=record["updatedAt"]))
        before = store.read(parent["id"])
        said = self.propose(parent, "Document calc", "Write the README's\r\nsection on calc.")
        self.assertIn("It waits in Roost under this task", said["content"][0]["text"])
        # Nothing else of the task changes: an offer is no event of its
        # agent's, so you have still seen it. Its own stamp tells Emacs a
        # reply read before it from one read since.
        record = store.read(parent["id"])
        kept = ("status", "request", "lastEvent", "updatedAt", "seen")
        self.assertEqual({key: record.get(key) for key in kept}, {key: before.get(key) for key in kept})
        self.assertTrue(roost.seen_since_last_event(record))
        self.assertGreater(record["offersAt"], before["updatedAt"])
        [offer] = record["offers"]
        self.assertRegex(offer["id"], r"^[0-9a-f]{8}$")
        self.assertEqual((offer["title"], offer["brief"]), ("Document calc", "Write the README's\nsection on calc."))
        listed = self.request("list")["result"]
        self.assertEqual([(t["id"], t["offers"]) for t in listed], [(parent["id"], [offer])])
        # Offered again by its title, its brief changes, under its ID; three
        # wait at most.
        self.offered(parent, brief="Write the README's section on calc, with an example.")
        self.offered(parent, title="Test calc")
        self.offered(parent, title="Lint calc")
        offers = store.read(parent["id"])["offers"]
        self.assertEqual([o["title"] for o in offers], ["Document calc", "Test calc", "Lint calc"])
        self.assertEqual((offers[0]["id"], offers[0]["brief"]),
                         (offer["id"], "Write the README's section on calc, with an example."))
        said = self.propose(parent, "Type calc", "Add type hints.")
        self.assertTrue(said["isError"])
        self.assertIn("3 offers of this task already wait", said["content"][0]["text"])
        # The history says when the count changed, for reading how offers fared.
        changes = self.request("history", since=0)["result"]["changes"]
        self.assertEqual([change.get("offers") for change in changes if change["id"] == parent["id"]][-3:], [1, 2, 3])
        # They wait for you through a restart of its agent.
        self.assertTrue(self.request("stop", id=parent["id"])["ok"])
        self.assertTrue(self.request("resume", id=parent["id"])["ok"])
        self.wait(parent, "ready")
        self.assertEqual(len(store.read(parent["id"])["offers"]), 3)
        # Only offers this helper wrote are shown.
        store.save(dict(store.read(parent["id"]), offers=[dict(title="Docs", lock="/tmp/x.lock"), "x"]))
        self.assertEqual(self.request("list")["result"][0]["offers"], [])

    def test_an_offer_you_take_no_longer_waits(self):
        parent = self.create(name="parent")
        first, second = self.offered(parent), self.offered(parent, title="Test calc")
        stamp = roost.Store(str(self.state)).read(parent["id"])["offersAt"]
        reply = self.request("take-offer", id=parent["id"], offer=first["id"])
        self.assertTrue(reply["ok"], reply)
        self.assertEqual(reply["result"]["offers"], [second])
        self.assertGreater(reply["result"]["offersAt"], stamp)
        # Taken again, as from another Emacs or after no reply, or one no
        # agent made: nothing changes, and nothing fails.
        for offer in (first["id"], "ffffffff", None):
            with self.subTest(offer=offer):
                self.assertTrue(self.request("take-offer", id=parent["id"], offer=offer)["ok"])
                self.assertEqual(roost.Store(str(self.state)).read(parent["id"])["offers"], [second])
        self.assertTrue(self.request("take-offer", id=parent["id"], offer=second["id"])["ok"])
        record = roost.Store(str(self.state)).read(parent["id"])
        self.assertNotIn("offers", record)
        self.assertNotIn("offers", roost.history_state(record))

    def withdraw(self, task, title):
        """What TASK's agent is told as it withdraws its offer TITLE."""
        return self.call(task, "withdraw_offer", title=title)

    def test_an_agent_withdraws_an_offer_that_no_longer_stands(self):
        parent = self.create(name="parent")
        store = roost.Store(str(self.state))
        first, second = self.offered(parent), self.offered(parent, title="Test calc")
        # One you have seen since its agent's last event.
        record = store.read(parent["id"])
        store.save(dict(record, seen=record["updatedAt"]))
        before = store.read(parent["id"])
        said = self.withdraw(parent, " Document calc ")
        self.assertNotIn("isError", said, said)
        self.assertIn("no longer waits in Roost", said["content"][0]["text"])
        self.assertIn("Say in your reply what you withdrew", said["content"][0]["text"])
        # It goes as one you dismissed does, and nothing else of the task
        # changes: its own stamp tells Emacs a reply read before it from
        # one read since.
        self.assertEqual(self.offers_listed(parent), [second])
        record = store.read(parent["id"])
        kept = ("status", "request", "lastEvent", "updatedAt", "seen")
        self.assertEqual({key: record.get(key) for key in kept}, {key: before.get(key) for key in kept})
        self.assertGreater(record["offersAt"], before["offersAt"])
        # Withdrawn again, or by a title that never waited, it is refused,
        # naming those that wait.
        for title in ("Document calc", "Lint calc"):
            with self.subTest(title=title):
                said = self.withdraw(parent, title)
                self.assertTrue(said["isError"])
                self.assertIn("“%s” waits" % title, said["content"][0]["text"])
                self.assertIn("These wait: “Test calc”", said["content"][0]["text"])
        self.assertIn("Give the title", self.withdraw(parent, "  ")["content"][0]["text"])
        # Only its own: another task's agent can't take it back.
        other = self.create(name="other", mayOffer=True)
        said = self.withdraw(other, "Test calc")
        self.assertTrue(said["isError"])
        self.assertIn("None of this task's offers waits", said["content"][0]["text"])
        self.assertEqual(self.offers_listed(parent), [second])
        self.assertNotIn("isError", self.withdraw(parent, "Test calc"))
        record = store.read(parent["id"])
        self.assertNotIn("offers", record)
        self.assertNotIn("offers", roost.history_state(record))
        # Offered again, it waits as a new offer.
        again = self.offered(parent)
        self.assertNotEqual(again["id"], first["id"])
        # A task that is stopped keeps its offers as they are, for you.
        self.assertTrue(self.request("stop", id=parent["id"])["ok"])
        said = self.withdraw(parent, "Document calc")
        self.assertIn("This task is stopped", said["content"][0]["text"])
        self.assertEqual(self.offers_listed(parent), [again])

    def test_an_offer_being_started_goes_on_and_its_agent_is_told(self):
        # You pressed Create as its agent withdrew it: your task goes on,
        # and the agent says in its reply that the offer no longer stands.
        parent = self.create(name="parent")
        store = roost.Store(str(self.state))
        folder = self.state / "creating"
        folder.mkdir(exist_ok=True)
        note = folder / ("feed" * 4 + ".json")

        def noted(offer):
            note.write_text(json.dumps(dict(id="feed" * 4, parent=parent["id"], offer=offer["id"])) + "\n")

        # A creation under way from it holds its note's lock.
        offer = self.offered(parent)
        noted(offer)
        with note.open() as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            said = self.withdraw(parent, offer["title"])
        self.assertNotIn("isError", said, said)
        self.assertIn("the user is starting it as a task of its own, which goes on", said["content"][0]["text"])
        self.assertNotIn("offers", store.read(parent["id"]))
        # One cut short before its task was saved made none, and counts
        # for nothing.
        offer = self.offered(parent)
        noted(offer)
        said = self.withdraw(parent, offer["title"])
        self.assertTrue(said["content"][0]["text"].startswith("Withdrawn. It no longer waits"), said)
        note.unlink()
        # One cut short once its task was saved made it, as its record says.
        offer = self.offered(parent)
        child = self.create(name="child")
        store.save(dict(store.read(child["id"]), parent=parent["id"], offer=offer["id"]))
        said = self.withdraw(parent, offer["title"])
        self.assertIn("the user has started it", said["content"][0]["text"])
        self.assertNotIn("offers", store.read(parent["id"]))

    def test_a_draft_of_a_withdrawn_offer_still_makes_its_task(self):
        # You opened it, and wrote in it, as its agent withdrew it: what you
        # create is yours, and shows under the task that offered it.
        parent = self.create(name="parent")
        offer, other = self.offered(parent), self.offered(parent, title="Test calc")
        self.assertNotIn("isError", self.withdraw(parent, offer["title"]))
        record = roost.Store(str(self.state)).read(parent["id"])
        reply = self.request("create", directory=record["repo"], name=offer["title"],
                             prompt=offer["brief"] + " Mine too.", base=record["integrationRef"],
                             parent=parent["id"], offer=offer["id"], createId=uuid.uuid4().hex[:24],
                             socket=self.socket, command=record["command"])
        self.assertTrue(reply["ok"], reply)
        self.assertEqual((reply["result"]["parent"], reply["result"]["offer"]), (parent["id"], offer["id"]))
        self.assertEqual(self.offers_listed(parent), [other])
        self.wait(reply["result"], "ready")

    def test_a_task_started_from_an_offer_shows_under_its_parent(self):
        self.git("branch", "develop")
        parent = self.create(name="parent", base="refs/heads/develop")
        # Wherever the primary checkout has gone since.
        self.git("switch", "-q", "-c", "elsewhere")
        child = self.started(parent)
        self.assertEqual((child["parent"], child["name"], child["prompt"]),
                         (parent["id"], "Document calc", "Write the README's section on calc."))
        self.assertEqual((child["integrationBranch"], child["baseCommit"]), ("develop", self.git("rev-parse", "develop")))
        # From the branch asked for in full, shown by its short name.
        self.assertEqual(child["baseRef"], "develop")
        self.assertNotIn("offers", roost.Store(str(self.state)).read(parent["id"]))
        self.wait(child, "ready")
        # Made from an offer whose take never came, it waits no more, and
        # the others still do.
        first, second = self.offered(parent, title="Test calc"), self.offered(parent, title="Lint calc")
        reply = self.request("create", directory=str(self.repo), name=first["title"], prompt=first["brief"],
                             parent=parent["id"], offer=first["id"], socket=self.socket,
                             command=[sys.executable, str(FAKE)])
        self.assertTrue(reply["ok"], reply)
        self.assertEqual(roost.Store(str(self.state)).read(parent["id"])["offers"], [second])
        self.assertEqual(reply["result"]["offer"], first["id"])
        self.wait(reply["result"], "ready")
        # Its helper cut short once the task was saved, before the offer was
        # taken: the next listing takes it, and another offer still waits.
        store = roost.Store(str(self.state))
        store.save(dict(store.read(parent["id"]), offers=[first, second]))
        listed = {task["id"]: task for task in self.request("list")["result"]}
        self.assertEqual(listed[parent["id"]]["offers"], [second])
        self.assertEqual(store.read(parent["id"])["offers"], [second])
        # A parent that isn't a task's ID makes nothing.
        reply = self.request("create", directory=str(self.repo), name="x", parent="../../etc", socket=self.socket,
                             command=[sys.executable, str(FAKE)])
        self.assertEqual(reply, dict(ok=False, error="Invalid task ID"))

    def test_a_task_from_an_offer_keeps_its_parents_name(self):
        parent = self.create(name="parent")
        child = self.started(parent)
        store = roost.Store(str(self.state))
        # In its record, so that it still says where it came from once the
        # parent is gone.
        self.assertEqual((child["parent"], child["parentName"]), (parent["id"], "parent"))
        self.assertEqual(store.read(child["id"])["parentName"], "parent")
        self.wait(child, "ready")
        # A parent this host has no record of names nothing.
        reply = self.request("create", directory=str(self.repo), name="orphan", parent="0123456789abcdef",
                             socket=self.socket, command=[sys.executable, str(FAKE)])
        self.assertTrue(reply["ok"], reply)
        self.assertEqual(reply["result"]["parent"], "0123456789abcdef")
        self.assertNotIn("parentName", reply["result"])
        self.wait(reply["result"], "ready")

    def test_a_task_from_an_offer_starts_at_the_upstream_its_branch_lags(self):
        remote = self.root / "remote.git"
        roost.git(self.root, "clone", "-q", "--bare", str(self.repo), str(remote))
        self.git("remote", "add", "origin", str(remote))
        self.git("fetch", "-q", "origin")
        self.git("branch", "-q", "--set-upstream-to=origin/main", "main")
        parent = self.create(name="parent")
        self.git("commit", "-q", "--allow-empty", "-m", "upstream")
        self.git("push", "-q", "origin", "main")
        self.git("reset", "-q", "--hard", "HEAD~1")
        child = self.started(parent)
        # It merges into local main still, from origin's.
        self.assertEqual((child["baseCommit"], child["baseRef"], child["integrationBranch"]),
                         (self.git("rev-parse", "origin/main"), "origin/main", "main"))
        # Local main with a commit of its own: diverged, it starts there.
        self.git("commit", "-q", "--allow-empty", "-m", "local")
        child = self.started(parent, title="Test calc")
        self.assertEqual((child["baseCommit"], child["baseRef"]), (self.git("rev-parse", "main"), "main"))
        # Another attempt at an offer names its parent but not the offer,
        # which the first took: it starts where the first does.
        self.git("reset", "-q", "--hard", "HEAD~1")
        record = roost.Store(str(self.state)).read(parent["id"])
        reply = self.request("create", directory=record["repo"], name="attempt 2", base=record["integrationRef"],
                             parent=parent["id"], createId=uuid.uuid4().hex[:24], socket=self.socket,
                             command=record["command"])
        self.assertTrue(reply["ok"], reply)
        self.assertEqual(reply["result"]["baseCommit"], self.git("rev-parse", "origin/main"))

    def test_a_task_offered_for_another_project_starts_at_the_upstream_its_branch_lags(self):
        # As a conversation's offers are, or a task's for a project not its
        # own: the request names no base, as Emacs sends it.
        self.lagging_main()
        talk = self.create(name="Conversation 09:15", directory="/nowhere", conversation=True, mayOffer=True)
        said = self.call(talk, "propose_task", title="Fix add", brief="Fix add in calc.py.", project=str(self.repo))
        self.assertNotIn("isError", said, said)
        [offer] = self.request("inspect", id=talk["id"])["result"]["offers"]
        self.assertTrue(self.request("take-offer", id=talk["id"], offer=offer["id"])["ok"])
        reply = self.request("create", directory=offer["project"], name=offer["title"], prompt=offer["brief"],
                             parent=talk["id"], offer=offer["id"], createId=uuid.uuid4().hex[:24],
                             socket=self.socket, command=[sys.executable, str(FAKE)])
        self.assertTrue(reply["ok"], reply)
        made = reply["result"]
        self.assertEqual((made["baseCommit"], made["baseRef"], made["integrationBranch"]),
                         (self.git("rev-parse", "origin/main"), "origin/main", "main"))
        self.wait(made, "ready")
        # Its own work is measured from there: none yet.
        listed = {task["id"]: task for task in self.request("list", full=True)["result"]}
        self.assertEqual((listed[made["id"]]["ahead"], listed[made["id"]]["files"]), (0, []))
        # Local main with a commit of its own: diverged, it starts there.
        self.git("commit", "-q", "--allow-empty", "-m", "local")
        reply = self.request("create", directory=str(self.repo), name="diverged", parent=talk["id"],
                             createId=uuid.uuid4().hex[:24], socket=self.socket, command=[sys.executable, str(FAKE)])
        self.assertTrue(reply["ok"], reply)
        self.assertEqual((reply["result"]["baseCommit"], reply["result"]["baseRef"]),
                         (self.git("rev-parse", "main"), "main"))
        self.wait(reply["result"], "ready")
        # A task you start yourself starts at local main as before.
        self.git("reset", "-q", "--hard", "HEAD~1")
        mine = self.create(name="mine")
        self.assertEqual((mine["baseCommit"], mine["baseRef"]), (self.git("rev-parse", "main"), "main"))
        # With no upstream, an offered one does too.
        self.git("branch", "-q", "--unset-upstream", "main")
        reply = self.request("create", directory=str(self.repo), name="untracked", parent=talk["id"],
                             createId=uuid.uuid4().hex[:24], socket=self.socket, command=[sys.executable, str(FAKE)])
        self.assertTrue(reply["ok"], reply)
        self.assertEqual((reply["result"]["baseCommit"], reply["result"]["baseRef"]),
                         (self.git("rev-parse", "main"), "main"))
        self.wait(reply["result"], "ready")

    def failing_checkout(self):
        """Have the repository's post-checkout hook write a file, then fail,
        and return the hook."""
        hooks = self.root / "hooks"
        hooks.mkdir()
        hook = hooks / "post-checkout"
        hook.write_text("#!/bin/sh\necho made > made-by-hook\nexit 1\n")
        hook.chmod(0o755)
        self.git("config", "core.hooksPath", str(hooks))
        return hook

    def offers_listed(self, parent):
        """PARENT's offers that wait, as a listing gives them and leaves them."""
        listed = {task["id"]: task for task in self.request("list")["result"]}
        self.assertEqual(listed[parent["id"]].get("offers"),
                         roost.Store(str(self.state)).read(parent["id"]).get("offers"))
        return listed[parent["id"]].get("offers")

    def test_an_offer_whose_task_failed_to_start_waits_still(self):
        # A post-checkout hook that wrote a file, then failed, leaves a
        # failed record to look at, which is no task made from the offer:
        # the draft says the task didn't start, and its offer waits.
        parent = self.create(name="parent")
        offer = self.offered(parent)
        self.failing_checkout()
        asked = dict(directory=str(self.repo), name=offer["title"], prompt=offer["brief"], parent=parent["id"],
                     offer=offer["id"], createId="ab" * 8, socket=self.socket, command=[sys.executable, str(FAKE)])
        reply = self.request("create", **asked)
        self.assertIn("its worktree is kept", reply["error"])
        [failed] = [task for task in roost.Store(str(self.state)).all() if task["status"] == "failed"]
        # Under the task whose agent offered it, and made from no offer.
        self.assertEqual((failed["parent"], failed.get("offer")), (parent["id"], None))
        self.assertEqual(self.offers_listed(parent), [offer])
        # Nor does finishing the failed task take it.
        self.assertTrue(self.request("forget", id=failed["id"])["ok"])
        self.assertEqual(self.offers_listed(parent), [offer])
        # Asked for again while the hook still fails, and retired.
        self.assertIn("its worktree is kept", self.request("create", **asked)["error"])
        [failed] = [task for task in roost.Store(str(self.state)).all() if task["status"] == "failed"]
        (Path(failed["worktree"]) / "made-by-hook").unlink()
        reply = self.request("retire", id=failed["id"])
        self.assertTrue(reply["ok"], reply)
        self.assertEqual(self.offers_listed(parent), [offer])

    def test_a_failed_creation_from_an_offer_asked_again_takes_it_once(self):
        parent = self.create(name="parent")
        offer, other = self.offered(parent), self.offered(parent, title="Test calc")
        hook = self.failing_checkout()
        asked = dict(directory=str(self.repo), name=offer["title"], prompt=offer["brief"], parent=parent["id"],
                     offer=offer["id"], createId="cd" * 8, socket=self.socket, command=[sys.executable, str(FAKE)])
        self.assertIn("its worktree is kept", self.request("create", **asked)["error"])
        self.assertEqual(self.offers_listed(parent), [offer, other])
        # The same draft, sent again once the hook is put right: its task
        # is made, and takes the offer, and no other.
        hook.unlink()
        reply = self.request("create", **asked)
        self.assertTrue(reply["ok"], reply)
        self.assertNotIn("alreadyMade", reply["result"])
        self.assertEqual((reply["result"]["parent"], reply["result"]["offer"]), (parent["id"], offer["id"]))
        self.assertEqual(roost.Store(str(self.state)).read(parent["id"])["offers"], [other])
        self.assertEqual(self.offers_listed(parent), [other])
        self.wait(reply["result"], "ready")
        # Offered again, it waits as a new offer, whatever the failed
        # record and the task made hold.
        again = self.offered(parent)
        self.assertNotEqual(again["id"], offer["id"])
        self.assertEqual(self.offers_listed(parent), [other, again])
        # And asked a third time, as after no reply, it is the task made.
        reply = self.request("create", **asked)
        self.assertTrue(reply["result"]["alreadyMade"], reply)
        self.assertEqual(self.offers_listed(parent), [other, again])

    def test_a_project_of_an_unknown_user_is_refused_as_any_other(self):
        # Told to the agent, as a tool's error it can read and put right.
        parent = self.create(name="parent")
        reply = self.serve(parent, dict(id="call", method="tools/call", params=dict(
            name="propose_task", arguments=dict(title="Tidy docs", brief="Tidy them.",
                                                project="~nosuchuser-roost-hunt/project"))))["call"]
        self.assertNotIn("error", reply, reply)
        self.assertTrue(reply["result"]["isError"])
        self.assertIn("by its whole path", reply["result"]["content"][0]["text"])
        self.assertFalse(roost.Store(str(self.state)).read(parent["id"]).get("offers"))

    def test_an_offer_that_hides_what_it_says_is_refused(self):
        parent = self.create(name="parent")
        refused = [("", "Brief"), ("Title", " \n "), ("Two\nlines", "Brief"), ("Tab\there", "Brief"),
                   ("Fix ‮calc", "Brief"), ("Fix calc", "Run ​this"), ("Fix calc", "Press \x1b[201~ Enter"),
                   ("Fix calc", "A \U000e0041 tag"), ("Fix calc", "x" * (roost.PROMPT_ARGUMENT_LIMIT + 1)),
                   ("x" * (roost.TITLE_LIMIT + 1), "Brief"), ("Fix calc;", "Brief")]
        for title, brief in refused:
            with self.subTest(title=title[:20], brief=brief[:20]):
                said = self.propose(parent, title, brief)
                self.assertTrue(said.get("isError"), said)
        self.assertNotIn("offers", roost.Store(str(self.state)).read(parent["id"]))
        # What real writing has goes through: line breaks and tabs in a
        # brief, joiners, and a soft hyphen.
        said = self.propose(parent, "Fix café \U0001f468‍\U0001f4bb", "Line one\n\tTwo, re­calc")
        self.assertNotIn("isError", said, said)
        # A task that is stopped offers nothing.
        self.assertTrue(self.request("stop", id=parent["id"])["ok"])
        said = self.propose(parent, "Later", "Brief")
        self.assertIn("This task is stopped", said["content"][0]["text"])

    def test_an_offer_with_a_long_title_is_refused_for_a_short_one(self):
        # The title names the task's row in the sidebar, so a sentence is
        # refused, and the agent reads why, as a tool's error, and offers
        # it again.
        parent = self.create(name="parent")
        long = "Make the helper refuse long titles for proposed tasks"
        reply = self.serve(parent, dict(id="call", method="tools/call", params=dict(
            name="propose_task", arguments=dict(title=long, brief="Do it."))))["call"]
        self.assertNotIn("error", reply, reply)
        self.assertTrue(reply["result"]["isError"])
        self.assertIn("at most 32 characters", reply["result"]["content"][0]["text"])
        self.assertIn("the brief holds the rest", reply["result"]["content"][0]["text"])
        self.assertFalse(roost.Store(str(self.state)).read(parent["id"]).get("offers"))
        # The schema says so too, for an agent that reads it.
        tools = self.serve(parent, dict(id="tools", method="tools/list"))["tools"]["result"]["tools"]
        [schema] = [tool["inputSchema"] for tool in tools if tool["name"] == "propose_task"]
        self.assertEqual(schema["properties"]["title"]["maxLength"], roost.TITLE_LIMIT)
        # At the limit, counted in characters, it waits; offered again by
        # that title, its brief changes.
        title = "é" * (roost.TITLE_LIMIT - 4) + " cal"
        first = self.offered(parent, title=title, brief="First.")
        again = self.offered(parent, title=title, brief="Second.")
        self.assertEqual((again["id"], again["brief"]), (first["id"], "Second."))
        # A record from an older helper keeps its long title.
        store = roost.Store(str(self.state))
        store.save(dict(store.read(parent["id"]), offers=[dict(id="0a1b2c3d", title=long, brief="Old.", at=1)]))
        self.assertEqual([offer["title"] for offer in self.offers_listed(parent)], [long])

    def test_the_agent_offers_through_the_server_its_command_line_names(self):
        # As Claude Code does, from what Roost gave it, and once it offered,
        # a line Do it here sends to it in the offer's place.
        task = self.create(name="parent", mayOffer=True)
        self.assertTrue(self.request("send", id=task["id"], text="offer Docs for calc")["ok"])
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline and not roost.Store(str(self.state)).read(task["id"]).get("offers"):
            time.sleep(0.05)
        [offer] = roost.Store(str(self.state)).read(task["id"])["offers"]
        self.assertEqual((offer["title"], offer["brief"]), ("Docs for calc", "Brief for Docs for calc"))
        self.wait(task, "ready", "Stop")
        line = 'Do this task here: “Docs for calc”'
        self.assertTrue(self.request("send", id=task["id"], text=line)["ok"])
        self.assertTrue(self.request("take-offer", id=task["id"], offer=offer["id"])["ok"])
        deadline = time.monotonic() + 8
        while (time.monotonic() < deadline
               and roost.Store(str(self.state)).read(task["id"]).get("lastPrompt") != line):
            time.sleep(0.05)
        record = roost.Store(str(self.state)).read(task["id"])
        self.assertEqual(record.get("lastPrompt"), line)
        self.assertNotIn("offers", record)

    def finish(self, action, task, **args):
        """The reply to ACTION, which finishes TASK, asked as Emacs asks it:
        a discard with what its dry run just told you."""
        if action == "discard":
            told = self.request("discard", id=task["id"], dryRun=True)["result"]["discard"]
            args = dict(args, expect=told.pop("commit"), told=told)
        return self.request(action, id=task["id"], **args)

    def test_an_offer_made_since_you_were_asked_keeps_its_task(self):
        # The question before a task is finished names the offers that go
        # with it, and its request says which those were. One its agent
        # made while you read would go with the record, and nothing named it.
        store = roost.Store(str(self.state))
        for action, doing in (("retire", "retiring"), ("merge", "merging"), ("discard", "discarding"),
                              ("forget", "forgetting")):
            with self.subTest(action=action):
                task = self.with_a_commit(action) if action == "merge" else self.create(name=action)
                named = self.offered(task)
                # You are asked, and meanwhile its agent offers another.
                since = self.offered(task, title="Test calc")
                if action == "forget":
                    # Which Emacs stops first, as its question said.
                    self.assertTrue(self.request("stop", id=task["id"])["ok"])
                record = store.read(task["id"])
                tips = [self.git("rev-parse", branch) for branch in (task["branch"], "main")]
                for asked, said in (([named["id"]], "a task since you were asked: Test calc"),
                                    ([], "2 tasks since you were asked: Document calc; Test calc")):
                    reply = self.finish(action, task, offers=asked)
                    self.assertEqual(reply, dict(ok=False, error="Its agent has offered %s. Look at it again before %s"
                                                 % (said, doing)))
                    # Nothing is changed: its record and its offers, its
                    # work, where it would merge, and its agent, which runs on.
                    self.assertEqual(store.read(task["id"]), record)
                    self.assertTrue(Path(task["worktree"]).is_dir())
                    self.assertEqual([self.git("rev-parse", branch) for branch in (task["branch"], "main")], tips)
                    if action != "forget":
                        self.assertFalse(roost.pane_inventory(self.socket)[task["paneId"]]["dead"])
                # Asked again, the question names both, and it goes.
                reply = self.finish(action, task, offers=[named["id"], since["id"]])
                self.assertTrue(reply["ok"], reply)
                self.assertFalse(store.path(task["id"]).exists())
                # An Emacs from before requests said is asked nothing, as before.
                older = self.with_a_commit("older") if action == "merge" else self.create(name=action + " older")
                self.offered(older)
                if action == "forget":
                    self.assertTrue(self.request("stop", id=older["id"])["ok"])
                reply = self.finish(action, older)
                self.assertTrue(reply["ok"], reply)
                self.assertFalse(store.path(older["id"]).exists())
        # One the question named that you took since, as in another Emacs,
        # is no reason to refuse: nothing goes that it didn't name.
        task = self.create(name="taken since")
        named, other = self.offered(task), self.offered(task, title="Test calc")
        self.assertTrue(self.request("take-offer", id=task["id"], offer=named["id"])["ok"])
        self.assertTrue(self.finish("retire", task, offers=[named["id"], other["id"]])["ok"])

    def test_an_offer_made_while_git_merges_keeps_its_task(self):
        # Git merges without the registry lock, for as long as its hooks
        # take, and the agent's server answers meanwhile.
        task = self.with_a_commit()
        named = self.offered(task)
        with self.stopped_in_a_hook(task, "post-merge", offers=[named["id"]]):
            self.offered(task, title="Test calc")
        self.assertEqual(self.replied, dict(ok=False, error=(
            "task is merged into main, and not retired: Its agent has offered a task since you were asked: "
            "Test calc. Look at it again before retiring")))
        # Its work is in main, and the task waits with both offers, its agent running.
        self.assertTrue((self.repo / ("work-" + task["id"])).exists())
        record = roost.Store(str(self.state)).read(task["id"])
        self.assertEqual([offer["title"] for offer in record["offers"]], ["Document calc", "Test calc"])
        self.assertEqual(record["status"], "ready")
        self.assertNotIn("integrating", record)
        self.assertTrue(Path(task["worktree"]).is_dir())
        self.assertFalse(roost.pane_inventory(self.socket)[task["paneId"]]["dead"])
        # Asked again, with both named, it retires.
        reply = self.request("retire", id=task["id"], offers=[offer["id"] for offer in record["offers"]])
        self.assertTrue(reply["ok"], reply)
        self.assertEqual(self.request("list")["result"], [])


class WorktreeInclude(unittest.TestCase):
    """Which files a .worktreeinclude lists, as Claude Code reads it."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.repo = Path(self.temp.name)
        roost.git(self.repo, "init", "-q")
        # Not the user's global excludes, which may ignore .env everywhere.
        for name, value in (("user.name", "Roost Test"), ("user.email", "roost@example.invalid"),
                            ("commit.gpgsign", "false"), ("core.excludesFile", os.devnull)):
            roost.git(self.repo, "config", name, value)
        self.addCleanup(self.temp.cleanup)

    def listed(self, ignore, include, *files):
        (self.repo / ".gitignore").write_text(ignore)
        (self.repo / ".worktreeinclude").write_text(include)
        for name in files:
            (self.repo / name).parent.mkdir(parents=True, exist_ok=True)
            (self.repo / name).write_text("x\n")
        return sorted(roost.included_files(self.repo))

    def test_a_pattern_without_a_slash_matches_at_any_depth_as_in_a_gitignore(self):
        ignore = ".env\nnode_modules/\nvendor/\n"
        files = (".env", "node_modules/pkg/.env", "vendor/x/config.json")
        self.assertEqual(self.listed(ignore, ".env\n", *files), [".env", "node_modules/pkg/.env"])
        # Claude Code leaves that one out; anchored, or with the directory left out, so does Roost.
        self.assertEqual(self.listed(ignore, "/.env\n", *files), [".env"])
        self.assertEqual(self.listed(ignore, ".env\n!node_modules/**\n", *files), [".env"])
        self.assertEqual(self.listed(ignore, "vendor/**/config.json\n", *files), ["vendor/x/config.json"])

    def test_a_directory_with_only_ignored_files_is_looked_through(self):
        self.assertEqual(self.listed("*.log\n", "*.log\n", "logs/a.log", "logs/deep/b.log"),
                         ["logs/a.log", "logs/deep/b.log"])

    def test_negations_and_parents_read_as_in_a_gitignore(self):
        files = (".env", ".env.local", ".env.example", "certs/a.pem", "certs/b.pem")
        self.assertEqual(self.listed(".env*\ncerts/\n", ".env*\n!.env.example\ncerts/*\n!certs/b.pem\n", *files),
                         [".env", ".env.local", "certs/a.pem"])
        # A file can't come back from a directory left out, as in Git.
        self.assertEqual(self.listed("certs/\n", "certs/\n!certs/b.pem\n", *files), ["certs/a.pem", "certs/b.pem"])

    def test_nested_repositories_are_left_alone(self):
        (self.repo / "inner").mkdir()
        roost.git(self.repo / "inner", "init", "-q")
        self.assertEqual(self.listed("inner/\n*.env\n", "inner/\n*.env\n", "inner/.env", "a.env"), ["a.env"])

    def test_a_renamed_files_old_name_is_not_taken_for_an_ignored_one(self):
        (self.repo / "!! old.env").write_text("x\n")
        roost.git(self.repo, "add", ".")
        roost.git(self.repo, "commit", "-q", "-m", "a")
        roost.git(self.repo, "mv", "!! old.env", "new.txt")
        self.assertEqual(roost.ignored_paths(self.repo), [])

    def elsewhere(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        return Path(directory.name)

    def worktree(self):
        """A worktree of the repository, with its .gitignore committed."""
        roost.git(self.repo, "add", ".gitignore")
        roost.git(self.repo, "commit", "-q", "--allow-empty", "-m", "ignore")
        worktree = self.elsewhere() / "worktree"
        roost.git(self.repo, "worktree", "add", "-q", "--detach", str(worktree))
        return worktree

    def test_a_file_git_doesnt_ignore_on_the_tasks_branch_is_not_copied(self):
        self.listed("", ".env\n")
        worktree = self.worktree()
        # Ignored only as the primary checkout's .gitignore stands, uncommitted.
        (self.repo / ".gitignore").write_text(".env\n")
        (self.repo / ".env").write_text("SECRET=1\n")
        with self.assertRaisesRegex(roost.RoostError, r"\.env \(Git doesn't ignore it on the task's branch\)"):
            roost.copy_included(self.repo, worktree)
        self.assertFalse((worktree / ".env").exists())

    def test_a_gitignore_it_copies_that_stops_git_ignoring_another_is_caught(self):
        self.listed("config/*\n", "config/\n")
        worktree = self.worktree()
        # The primary checkout ignores config/ whole, and so the !.env in it.
        (self.repo / ".gitignore").write_text("config/\n")
        (self.repo / "config").mkdir()
        (self.repo / "config/.gitignore").write_text("!.env\n")
        (self.repo / "config/.env").write_text("SECRET=1\n")
        with self.assertRaisesRegex(roost.RoostError, r"config/\.env \(Git doesn't ignore it on the task's branch\)"):
            roost.copy_included(self.repo, worktree)
        self.assertFalse((worktree / "config/.env").exists())
        self.assertEqual(roost.git(worktree, "status", "--porcelain").stdout, "")

    @unittest.skipIf(os.geteuid() == 0, "root reads any file")
    def test_nothing_is_copied_before_every_gitignore_is_in_on_this_try_or_one_before(self):
        self.listed("config/*\n", "config/\n")
        worktree = self.worktree()
        (self.repo / ".gitignore").write_text("config/\n")
        (self.repo / "config").mkdir()
        rules = self.repo / "config/.gitignore"
        rules.write_text("!.env\n")
        rules.chmod(0)
        (self.repo / "config/.env").write_text("SECRET=1\n")
        with self.assertRaisesRegex(roost.RoostError, r"config/\.gitignore \(Permission denied\)"):
            roost.copy_included(self.repo, worktree)
        self.assertFalse((worktree / "config/.env").exists())
        rules.chmod(0o644)
        with self.assertRaisesRegex(roost.RoostError, r"config/\.env \(Git doesn't ignore it on the task's branch\)"):
            roost.copy_included(self.repo, worktree)
        self.assertFalse((worktree / "config/.env").exists())
        self.assertEqual(roost.git(worktree, "status", "--porcelain").stdout, "")

    def test_a_gitignore_named_in_other_letters_goes_first_where_case_does_not_count(self):
        (self.repo / "Probe").write_text("")
        if not (self.repo / "probe").exists():
            self.skipTest("this file system tells letters' case apart")
        (self.repo / "Probe").unlink()
        self.listed("config/*\n", "config/\n")
        worktree = self.worktree()
        (self.repo / ".gitignore").write_text("config/\n")
        (self.repo / "config").mkdir()
        (self.repo / "config/.GITIGNORE").write_text("!.env\n")
        (self.repo / "config/.env").write_text("SECRET=1\n")
        with self.assertRaisesRegex(roost.RoostError, r"config/\.env \(Git doesn't ignore it on the task's branch\)"):
            roost.copy_included(self.repo, worktree)
        self.assertFalse((worktree / "config/.env").exists())

    def test_a_link_that_leaves_the_repository_and_comes_back_leads_where_it_did(self):
        (self.repo / "settings.env").write_text("SETTING=1\n")
        (self.repo / ".env").symlink_to("../%s/settings.env" % self.repo.name)
        self.listed("*.env\n.env\n", ".env\n")
        worktree = self.worktree()
        roost.copy_included(self.repo, worktree)
        self.assertEqual((worktree / ".env").read_text(), "SETTING=1\n")

    def test_a_link_that_goes_out_through_another_and_comes_back_leads_where_it_did(self):
        elsewhere = self.elsewhere()
        (self.repo / "settings.env").write_text("SETTING=1\n")
        (self.repo / "bridge").symlink_to(elsewhere)
        (elsewhere / "settings.env").symlink_to(self.repo / "settings.env")
        back = os.path.relpath(self.repo, elsewhere.parent)
        (self.repo / "a.env").symlink_to("bridge/../%s/settings.env" % back)
        (self.repo / "b.env").symlink_to("bridge/settings.env")
        self.listed("*.env\nbridge\n", "a.env\nb.env\n")
        worktree = self.worktree()
        roost.copy_included(self.repo, worktree)
        self.assertEqual(((worktree / "a.env").read_text(), (worktree / "b.env").read_text()),
                         ("SETTING=1\n", "SETTING=1\n"))

    def test_a_link_that_would_lead_to_another_file_from_the_worktree_leads_to_the_primary_checkouts(self):
        (self.repo / "bridge").mkdir()
        (self.repo / "bridge/settings.env").write_text("TRACKED\n")
        roost.git(self.repo, "add", "bridge")
        self.listed("sub/\n.env\n", ".env\n")
        worktree = self.worktree()
        # The task's branch tracks bridge/settings.env; here bridge leads to sub/.
        roost.git(self.repo, "rm", "-rq", "bridge")
        (self.repo / "sub").mkdir()
        (self.repo / "sub/settings.env").write_text("PRIMARY\n")
        (self.repo / "bridge").symlink_to("sub")
        (self.repo / ".gitignore").write_text("sub/\n.env\nbridge\n")
        (self.repo / ".env").symlink_to("bridge/settings.env")
        roost.copy_included(self.repo, worktree)
        self.assertEqual((worktree / ".env").read_text(), "PRIMARY\n")

    def test_a_chain_of_links_it_copies_whole_stays_the_worktrees_own(self):
        (self.repo / "values.env").write_text("PRIMARY\n")
        (self.repo / ".env.local").symlink_to("values.env")
        (self.repo / ".env").symlink_to(".env.local")
        self.listed(".env*\nvalues.env\n", ".env*\nvalues.env\n")
        worktree = self.worktree()
        roost.copy_included(self.repo, worktree)
        (worktree / ".env").write_text("TASK\n")
        self.assertEqual(((self.repo / "values.env").read_text(), (worktree / "values.env").read_text()),
                         ("PRIMARY\n", "TASK\n"))

    @unittest.skipIf(os.geteuid() == 0, "root reads any file")
    def test_a_chain_of_links_stays_the_worktrees_own_after_a_try_that_failed(self):
        values = self.repo / "values.env"
        values.write_text("PRIMARY\n")
        (self.repo / ".env.local").symlink_to("values.env")
        (self.repo / ".env").symlink_to(".env.local")
        self.listed(".env*\nvalues.env\n", ".env*\nvalues.env\n")
        worktree = self.worktree()
        values.chmod(0)
        with self.assertRaisesRegex(roost.RoostError, r"values\.env \(Permission denied\)"):
            roost.copy_included(self.repo, worktree)
        values.chmod(0o644)
        roost.copy_included(self.repo, worktree)
        (worktree / ".env").write_text("TASK\n")
        self.assertEqual((values.read_text(), (worktree / "values.env").read_text()), ("PRIMARY\n", "TASK\n"))

    def test_a_link_gone_once_its_copy_is_made_is_left_as_made(self):
        (self.repo / "current.log").write_text("x\n")
        (self.repo / "latest.log").symlink_to("current.log")
        self.listed("*.log\n", "*.log\n")
        worktree = self.worktree()
        make = os.symlink

        def rotate(link, target, *args, **kwargs):
            make(link, target, *args, **kwargs)
            if Path(target).name == "latest.log":
                (self.repo / "latest.log").unlink()
        with patch.object(roost.os, "symlink", rotate):
            roost.copy_included(self.repo, worktree)
        self.assertEqual(os.readlink(worktree / "latest.log"), "current.log")

    @unittest.skipIf(os.geteuid() == 0, "root reads any file")
    def test_a_directory_it_cant_read_stops_the_copy_only_if_the_patterns_name_it(self):
        self.listed("secrets/\ndata/\n.env\n", ".env\n", ".env", "secrets/key.pem", "data/x")
        worktree = self.worktree()
        for name in ("secrets", "data"):
            (self.repo / name).chmod(0)
            self.addCleanup((self.repo / name).chmod, 0o755)
        # A database's, say: Git can't say whether the patterns want any of it.
        roost.copy_included(self.repo, worktree)
        self.assertTrue((worktree / ".env").is_file())
        (self.repo / ".worktreeinclude").write_text(".env\nsecrets/\n")
        with self.assertRaisesRegex(roost.RoostError, r"Could not read secrets/, which \.worktreeinclude lists "
                                                      r"\(Permission denied\)"):
            roost.copy_included(self.repo, worktree)

    def test_links_made_last_are_all_made_or_none(self):
        (self.repo / "settings.env").write_text("SETTING=1\n")
        for name in ("a.env", "b.env"):
            (self.repo / name).symlink_to("settings.env")
        self.listed("*.env\n", "a.env\nb.env\n")
        worktree = self.worktree()
        make = os.symlink

        def full(link, target, *args, **kwargs):
            if Path(target).name == "b.env":
                raise OSError(errno.ENOSPC, "No space left on device")
            return make(link, target, *args, **kwargs)
        with patch.object(roost.os, "symlink", full):
            with self.assertRaisesRegex(roost.RoostError, r"b\.env \(No space left on device\)"):
                roost.copy_included(self.repo, worktree)
        self.assertFalse(os.path.lexists(worktree / "a.env"))
        roost.copy_included(self.repo, worktree)
        self.assertEqual(((worktree / "a.env").read_text(), (worktree / "b.env").read_text()),
                         ("SETTING=1\n", "SETTING=1\n"))

    def test_a_link_to_a_file_the_worktree_lacks_leads_to_the_primary_checkouts(self):
        (self.repo / "settings.env").write_text("SETTING=1\n")
        (self.repo / ".env").symlink_to("settings.env")
        self.listed("*.env\n.env\n", ".env\n")
        worktree = self.worktree()
        roost.copy_included(self.repo, worktree)
        self.assertEqual((worktree / ".env").read_text(), "SETTING=1\n")

    @unittest.skipIf(sys.platform == "darwin", "macOS names files in UTF-8 only")
    @unittest.skipIf(os.geteuid() == 0, "root reads any file")
    def test_a_name_not_in_utf_8_is_shown_in_the_error_as_its_bytes(self):
        name = os.fsdecode(b"caf\xe9.env")
        self.listed("*.env\n", "*.env\n", name)
        (self.repo / name).chmod(0)
        with self.assertRaises(roost.RoostError) as caught:
            roost.copy_included(self.repo, self.worktree())
        self.assertIn("caf\\xe9.env (Permission denied)", str(caught.exception).encode("utf-8").decode())

    def test_what_a_copy_cut_off_left_is_cleared_and_nothing_is_staged_in_the_worktree(self):
        self.listed(".env\n", ".env\n", ".env")
        worktree = self.worktree()
        staging = worktree.with_name(".worktree.copying")
        staging.mkdir()
        (staging / "file").write_text("SECRET\n")
        copy = shutil.copy
        seen = []

        def look(source, target):
            copied = copy(source, target)
            seen.append(roost.git(worktree, "status", "--porcelain", "--ignored=no").stdout)
            return copied
        with patch.object(roost.shutil, "copy", look):
            roost.copy_included(self.repo, worktree)
        self.assertEqual((seen, staging.exists()), ([""], False))
        self.assertTrue((worktree / ".env").is_file())

    def test_a_file_made_while_its_copy_runs_is_kept(self):
        self.listed(".env\n", ".env\n", ".env")
        worktree = self.worktree()
        copy = shutil.copy

        def meanwhile(source, target):
            (worktree / ".env").write_text("MINE\n")
            return copy(source, target)
        with patch.object(roost.shutil, "copy", meanwhile):
            roost.copy_included(self.repo, worktree)
        self.assertEqual((worktree / ".env").read_text(), "MINE\n")

    def test_a_file_named_like_a_partial_copy_is_copied_too(self):
        self.listed("a/\n", "a/\n", "a/.roost-copy", "a/b.env")
        worktree = self.worktree()
        roost.copy_included(self.repo, worktree)
        self.assertEqual(sorted(p.name for p in (worktree / "a").iterdir()), [".roost-copy", "b.env"])

    @unittest.skipIf(os.geteuid() == 0, "root reads any file")
    def test_a_directory_without_write_takes_its_files_on_a_try_after_one_failed(self):
        self.listed("secrets/\n", "secrets/\n", "secrets/a.pem", "secrets/b.pem")
        (self.repo / "secrets/b.pem").chmod(0)
        (self.repo / "secrets").chmod(0o500)
        self.addCleanup((self.repo / "secrets").chmod, 0o700)
        worktree = self.worktree()
        with self.assertRaisesRegex(roost.RoostError, r"secrets/b\.pem \(Permission denied\)"):
            roost.copy_included(self.repo, worktree)
        (self.repo / "secrets").chmod(0o700)
        (self.repo / "secrets/b.pem").chmod(0o600)
        (self.repo / "secrets").chmod(0o500)
        roost.copy_included(self.repo, worktree)
        self.assertTrue((worktree / "secrets/b.pem").is_file())

    def test_a_file_gone_while_copying_is_left_out(self):
        self.listed("*.log\n", "*.log\n", "a.log", "b.log")
        copy = shutil.copy

        def rotate(source, target):
            if Path(source).name == "a.log":
                Path(source).unlink()
            return copy(source, target)
        worktree = self.worktree()
        with patch.object(roost.shutil, "copy", rotate):
            roost.copy_included(self.repo, worktree)
        self.assertEqual(((worktree / "a.log").exists(), (worktree / "b.log").exists()), (False, True))

    @unittest.skipIf(sys.platform == "darwin", "macOS names files in UTF-8 only")
    def test_a_name_not_in_utf_8_matches_its_own_pattern(self):
        name = os.fsdecode(b"caf\xe9")
        (self.repo / ".gitignore").write_bytes(b"caf\xe9/\n")
        (self.repo / ".worktreeinclude").write_bytes(b"caf\xe9/x/*.pem\n")
        (self.repo / name / "x").mkdir(parents=True)
        (self.repo / name / "x" / "a.pem").write_text("x\n")
        self.assertEqual(roost.included_files(self.repo), [name + "/x/a.pem"])

    def test_a_link_out_of_the_repository_leads_where_it_did(self):
        elsewhere = self.elsewhere()
        (elsewhere / "outside.env").write_text("chained\n")
        (elsewhere / "shared.env").write_text("bridged\n")
        (elsewhere / "a/b").mkdir(parents=True)
        # Out through another link in the repository, and back up from where one leads.
        (self.repo / ".env.local").symlink_to(os.path.relpath(elsewhere / "outside.env", self.repo))
        (self.repo / ".env").symlink_to(".env.local")
        (self.repo / "bridge").symlink_to(elsewhere / "a/b")
        (self.repo / "x.env").symlink_to("bridge/../../shared.env")
        self.listed(".env*\nbridge\nx.env\n", ".env\nx.env\n")
        worktree = self.worktree()
        roost.copy_included(self.repo, worktree)
        self.assertEqual(((worktree / ".env").read_text(), (worktree / "x.env").read_text()),
                         ("chained\n", "bridged\n"))

    def test_a_link_or_file_the_worktree_has_on_the_way_is_left_as_it_is(self):
        self.listed("config/\nlinked/\n", "config/\nlinked/\n", "config/local.json", "linked/x.env")
        worktree, elsewhere = self.worktree(), self.elsewhere()
        (worktree / "config").write_text("tracked\n")
        (worktree / "linked").symlink_to(elsewhere)
        roost.copy_included(self.repo, worktree)
        self.assertEqual((worktree / "config").read_text(), "tracked\n")
        self.assertFalse((elsewhere / "x.env").exists())

    def test_no_worktreeinclude_lists_nothing(self):
        (self.repo / ".gitignore").write_text(".env\n")
        (self.repo / ".env").write_text("x\n")
        self.assertEqual(roost.included_files(self.repo), [])


class History(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.folder = Path(self.temp.name) / "history"
        self.history = roost.History(self.folder)

    def tearDown(self):
        self.temp.cleanup()

    def test_only_changes_are_noted(self):
        task = dict(status="ready", updatedAt="1", seen=None, name="a")
        self.history.note("t1", task, dict(task, name="b"))
        self.assertFalse(self.folder.exists())
        self.history.note("t1", task, dict(task, seen="1"))
        self.history.note("t1", dict(task, seen="1"), dict(task, seen="1", updatedAt="2"))
        changes = self.history.read(0)
        self.assertEqual([change["seen"] for change in changes], [True, False])

    def test_a_history_it_cant_look_in_fails_nothing(self):
        # As a folder whose permissions changed: running as root, a mode
        # stops nothing, so Path says it here.
        with patch.object(Path, "exists", side_effect=PermissionError(13, "Permission denied")):
            self.history.note("t1", None, dict(status="starting"))

    def test_old_days_are_pruned_and_damaged_lines_skipped(self):
        self.folder.mkdir()
        old = time.strftime("%Y-%m-%d", time.gmtime(time.time() - (roost.HISTORY_DAYS + 2) * 86400))
        recent = time.strftime("%Y-%m-%d", time.gmtime(time.time() - 86400))
        (self.folder / (old + ".jsonl")).write_text(json.dumps(dict(at=1.0, id="t0", status="ready")) + "\n")
        (self.folder / (recent + ".jsonl")).write_text(
            json.dumps(dict(at=time.time() - 86400, id="t0", status="running")) + "\n" + '{"at": 1')
        (self.folder / "notes.txt").write_text("not the history's")
        self.history.note("t1", None, dict(status="starting"))
        self.assertFalse((self.folder / (old + ".jsonl")).exists())
        self.assertTrue((self.folder / "notes.txt").exists())
        self.assertEqual([change["status"] for change in self.history.read(0)], ["running", "starting"])
        self.assertEqual([change["status"] for change in self.history.read(time.time() - 3600)], ["starting"])

    def test_a_line_cut_short_today_takes_no_other_with_it(self):
        self.history.note("t1", None, dict(status="starting"))
        today = next(self.folder.glob("*.jsonl"))
        today.write_text(today.read_text() + '{"at": 1, "id": "t1", "sta')
        self.history.note("t1", dict(status="starting"), dict(status="running"))
        self.assertEqual([change["status"] for change in self.history.read(0)], ["starting", "running"])

    def test_a_failure_to_note_fails_nothing(self):
        Path(self.temp.name, "history").write_text("a file where the folder goes")
        self.history.note("t1", None, dict(status="starting"))
        self.assertEqual(self.history.read(0), [])
        self.assertIsNone(self.history.begun())

    def test_it_begins_with_the_oldest_change_kept(self):
        self.assertIsNone(self.history.begun())
        self.folder.mkdir()
        (self.folder / "2026-10-01.jsonl").write_text('{"at": 1\n' + json.dumps(dict(at=5.0, id="t0")) + "\n")
        (self.folder / "2026-10-02.jsonl").write_text(json.dumps(dict(at=9.0, id="t0")) + "\n")
        self.assertEqual(self.history.begun(), 5.0)


class Timings(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = roost.Store(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_the_report_keeps_to_the_last_tasks_slowest_first(self):
        self.store.phase = "create"
        for n, seconds in enumerate((9.0, 1.0, 2.0, 3.0)):
            task = dict(id="%016x" % n, repo="/r")
            self.store.note_time(task, "worktree", seconds)
            self.store.note_time(task, "spawn", 0.5)
            self.store.note_time(task, "reply", seconds + 1, "retire")
        report = roost.timings_report(self.temp.name, 3).splitlines()
        self.assertIn("last 3 tasks", report[0])
        # The first task's nine seconds are older than the last three.
        self.assertEqual(report[2].split(), ["create.worktree", "3", "2.00", "3.00"])
        self.assertEqual(report[3].split()[0], "create.spawn")
        self.assertEqual(report[4].split(), ["retire.reply", "3", "3.00", "4.00"])

    def test_nothing_is_timed_outside_a_phase_and_damage_is_skipped(self):
        self.store.note_time(dict(id="a" * 16), "remove", 1.0)
        self.assertIn("No task has been timed", roost.timings_report(self.temp.name))
        (Path(self.temp.name) / "timings").mkdir()
        (Path(self.temp.name) / "timings" / "2026-11-20.jsonl").write_text(
            json.dumps(dict(at=time.time(), id="a" * 16, step="create.worktree", seconds="slow")) + "\n")
        self.assertIn("No task has been timed", roost.timings_report(self.temp.name))

    def test_an_agent_that_ends_before_it_is_up_is_not_timed(self):
        task = dict(id="b" * 16, status="failed", launched=dict(at=time.time() - 5, phase="create"))
        self.store.save(task)
        self.assertNotIn("launched", self.store.read(task["id"]))
        self.assertIn("No task has been timed", roost.timings_report(self.temp.name))
        up = dict(id="c" * 16, status="ready", askedAt=time.time() - 3, launched=dict(at=time.time() - 2, phase="create"))
        self.store.save(up)
        steps = {entry["step"]: entry["seconds"] for entry in self.store.timings.read(0)}
        self.assertGreaterEqual(steps["create.agent"], 2)
        self.assertGreaterEqual(steps["create.total"], 3)


class RemoteGit(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.repo = Path(self.temp.name)
        roost.git(self.repo, "init", "-b", "main")

    def tearDown(self):
        self.temp.cleanup()

    def completed(self, returncode, stderr):
        return subprocess.CompletedProcess([], returncode, "", stderr)

    def test_runs_without_stdin_or_prompts_under_a_timeout(self):
        with patch.object(roost.subprocess, "Popen") as popen:
            popen.return_value.communicate.return_value = ("", "")
            popen.return_value.returncode = 0
            roost.remote_git(self.repo, "push", "origin", "main")
        kwargs = popen.call_args.kwargs
        self.assertEqual(kwargs["stdin"], subprocess.DEVNULL)
        self.assertTrue(kwargs["start_new_session"])
        for name, value in (("GIT_TERMINAL_PROMPT", "0"), ("GIT_ASKPASS", ""),
                            ("SSH_ASKPASS_REQUIRE", "never"), ("GCM_INTERACTIVE", "never")):
            self.assertEqual(kwargs["env"][name], value)
        self.assertEqual(popen.return_value.communicate.call_args.kwargs["timeout"], 120)

    def test_a_timeout_kills_everything_the_command_started(self):
        pidfile = self.repo / "child.pid"
        started = time.monotonic()
        with self.assertRaises(subprocess.TimeoutExpired):
            roost.run_detached(["sh", "-c", 'sleep 30 & echo $! > "$1"; wait', "sh", str(pidfile)], 0.5)
        self.assertLess(time.monotonic() - started, 10)
        child = int(pidfile.read_text())

        def running(pid):
            # A zombie has exited; without an init process (as in some
            # containers) nobody reaps it, but it is no longer running.
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return False
            stat = Path("/proc/%d/stat" % pid)
            if Path("/proc/self/stat").exists():
                try:
                    state = stat.read_text().rsplit(")", 1)[1].split()[0]
                # Reaped since the kill check, before or while reading.
                except (FileNotFoundError, ProcessLookupError):
                    return False
            else:
                state = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)],
                                       capture_output=True, text=True).stdout.strip()
            return bool(state) and not state.startswith("Z")

        deadline = time.monotonic() + 5
        while running(child):
            if time.monotonic() > deadline:
                self.fail("the background child survived the timeout")
            time.sleep(0.05)

    def test_a_timeout_is_a_roost_error(self):
        with patch.object(roost, "run_detached",
                          side_effect=subprocess.TimeoutExpired("git", 120)):
            with self.assertRaisesRegex(roost.RoostError, "git push timed out"):
                roost.remote_git(self.repo, "push", "origin", "main")

    def test_credential_failures_keep_gits_message_and_add_advice(self):
        for message in ("git@github.com: Permission denied (publickey).",
                        "fatal: could not read Username for 'https://github.com'",
                        "remote: Authentication failed",
                        "fatal: terminal prompts disabled"):
            with patch.object(roost, "run_detached", return_value=self.completed(128, message)):
                with self.assertRaises(roost.RoostError) as caught:
                    roost.remote_git(self.repo, "push", "origin", "main")
            self.assertIn(message, str(caught.exception))
            self.assertIn("the Git credentials on this host (%s)" % roost.socket.gethostname(),
                          str(caught.exception))
            self.assertIn("gh auth setup-git", str(caught.exception))

    def test_other_failures_get_no_advice(self):
        with patch.object(roost, "run_detached", return_value=self.completed(1, "rejected")):
            with self.assertRaises(roost.RoostError) as caught:
                roost.remote_git(self.repo, "push", "origin", "main")
        self.assertEqual(str(caught.exception), "rejected")

    def test_a_push_needing_credentials_fails_quickly_with_advice(self):
        class Demand(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(401)
                self.send_header("WWW-Authenticate", 'Basic realm="x"')
                self.send_header("Content-Length", "0")
                self.end_headers()
            do_POST = do_GET

            def log_message(self, *args):
                pass

        server = http.server.HTTPServer(("127.0.0.1", 0), Demand)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        roost.git(self.repo, "config", "user.name", "Roost Test")
        roost.git(self.repo, "config", "user.email", "roost@example.invalid")
        roost.git(self.repo, "config", "commit.gpgsign", "false")
        roost.git(self.repo, "commit", "--allow-empty", "-m", "base")
        roost.git(self.repo, "remote", "add", "origin",
                  "http://127.0.0.1:%d/x/y.git" % server.server_port)
        started = time.monotonic()
        with patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"}):
            with self.assertRaises(roost.RoostError) as caught:
                roost.remote_git(self.repo, "push", "-u", "origin", "main")
        self.assertLess(time.monotonic() - started, 30)
        self.assertIn("gh auth setup-git", str(caught.exception))
        self.assertIn("on this host (%s)" % roost.socket.gethostname(), str(caught.exception))


class PushCheck(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.origin = root / "origin.git"
        self.repo = root / "project"
        roost.git(root, "init", "--bare", "-b", "main", str(self.origin))
        roost.git(root, "init", "-b", "main", str(self.repo))
        for key, value in (("user.name", "Roost Test"), ("user.email", "roost@example.invalid"),
                           ("commit.gpgsign", "false")):
            roost.git(self.repo, "config", key, value)
        roost.git(self.repo, "commit", "--allow-empty", "-m", "base")
        self.checks = []

    def check(self, name, ok, detail, hint=None, path=None, optional=False):
        self.checks.append(dict(name=name, ok=ok, detail=detail, hint=hint, optional=optional))

    def test_a_reachable_origin_passes_without_pushing_anything(self):
        roost.git(self.repo, "remote", "add", "origin", str(self.origin))
        roost.push_check(self.check, str(self.repo))
        self.assertEqual(self.checks, [dict(name="Push · project", ok=True, detail=str(self.origin),
                                            hint=None, optional=True)])
        self.assertEqual(roost.git(self.origin, "for-each-ref").stdout, "")

    def test_failures_and_missing_origins_are_optional_problems(self):
        roost.push_check(self.check, str(self.repo))
        roost.git(self.repo, "remote", "add", "origin", str(Path(self.temp.name) / "missing.git"))
        roost.push_check(self.check, str(self.repo))
        roost.push_check(self.check, str(Path(self.temp.name) / "gone"))
        self.assertEqual([(c["ok"], c["detail"], c["optional"]) for c in self.checks][0],
                         (False, "no origin remote", True))
        self.assertFalse(self.checks[1]["ok"])
        self.assertIn("missing.git", self.checks[1]["detail"])
        self.assertEqual(len(self.checks), 2, "a missing checkout is skipped")


class PermissionRequest(unittest.TestCase):
    def test_requests_read_as_phrases(self):
        ask = lambda tool, **args: roost.permission_request(dict(tool_name=tool, tool_input=args), "/work/task")
        self.assertEqual(ask("Edit", file_path="/work/task/notes.py"), "Asks to edit notes.py")
        self.assertEqual(ask("Read", file_path="/etc/hosts"), "Asks to read /etc/hosts")
        self.assertEqual(ask("shell", command=["bash", "-lc", "make test"]), "Asks to run bash -lc 'make test'")
        self.assertEqual(ask("WebFetch", url="https://example.com"), "Asks to fetch https://example.com")
        self.assertEqual(ask("apply_patch", input="*** Begin Patch"), "Asks to edit files")
        self.assertEqual(ask("mcp__github__create_issue", title="x"), "Asks to use mcp__github__create_issue")
        self.assertEqual(ask("Bash"), "Asks to use Bash")
        self.assertEqual(len(ask("Bash", command="x" * 1000)), len("Asks to run ") + roost.REQUEST_LIMIT)
        # Claude Code's request to leave its sandbox says so before the command.
        self.assertEqual(ask("Bash", command="curl https://example.com", dangerouslyDisableSandbox=True),
                         "Asks to run outside the sandbox: curl https://example.com")
        self.assertEqual(ask("Bash", command="make", dangerouslyDisableSandbox=False), "Asks to run make")
        # A cd into the worktree the command runs in anyway is left out.
        self.assertEqual(ask("Bash", command="cd /work/task 2>/dev/null || true; git status --short"),
                         "Asks to run git status --short")
        self.assertEqual(ask("Bash", command="cd '/work/task/' &&\n  make test"), "Asks to run make test")
        self.assertEqual(ask("Bash", command="cd /work/task/sub && python3 /work/task/run.py /work/task"),
                         "Asks to run cd sub && python3 run.py .")
        self.assertEqual(ask("Bash", command="cd /elsewhere && ls /work/task-2"),
                         "Asks to run cd /elsewhere && ls /work/task-2")
        self.assertEqual(ask("Bash", command="cd /work/task && "), "Asks to run cd /work/task &&")
        self.assertEqual(ask("Bash", command="ls /other/work/task/a /work/task/b"),
                         "Asks to run ls /other/work/task/a b")
        # Shortened before it is clipped: a long path can't crowd out the command.
        deep = "/work/" + "d" * 290
        self.assertEqual(roost.permission_request(
            dict(tool_name="Bash", tool_input=dict(command="cd %s && make --keep-going" % deep)), deep),
            "Asks to run make --keep-going")
        # Questions and plans wait for an answer rather than a permission.
        question = lambda text: dict(question=text, header="h", options=[dict(label="a"), dict(label="b")])
        self.assertEqual(ask("AskUserQuestion", questions=[question("Red or blue?")]), "Asks: Red or blue?")
        self.assertEqual(ask("AskUserQuestion", questions=[question("Red?"), question("Blue?")]),
                         "Asks: Red? (and 1 more)")
        self.assertEqual(ask("AskUserQuestion", questions="odd"), "Asks you a question")
        self.assertEqual(ask("ExitPlanMode", plan="1. Do it"), "Asks you to approve its plan")
        self.assertIsNone(roost.permission_request(dict(hook_event_name="Notification")))


class Search(unittest.TestCase):
    """Searching the Claude conversations of a store's tasks, from a fake HOME."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.home = Path(self.temp.name) / "home"
        self.state = Path(self.temp.name) / "state"
        patcher = patch.dict(os.environ, HOME=str(self.home))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.temp.cleanup)
        self.store = roost.Store(str(self.state))
        self.repo = "/work/shop"
        self.repo_hash = hashlib.sha256(self.repo.encode()).hexdigest()[:10]

    def conversation(self, worktree, session, entries):
        """Write a conversation Claude ran in WORKTREE, as Claude names and records it."""
        folder = self.home / ".claude/projects" / roost.claude_project_folder(str(worktree))
        folder.mkdir(parents=True, exist_ok=True)
        (folder / (session + ".jsonl")).write_text(
            "".join(json.dumps(dict(dict(cwd=str(worktree)), **entry)) + "\n" for entry in entries))
        return folder

    @staticmethod
    def said(role, content, minute, **fields):
        return dict(type=role, timestamp="2026-10-0%dT10:%02d:00.000Z" % (1 + minute // 60, minute % 60),
                    gitBranch="roost/x", message=dict(role=role, content=content), **fields)

    def search(self, query):
        reply = roost.rpc(dict(root=str(self.state), action="search", query=query))
        self.assertTrue(reply["ok"], reply)
        return reply["result"]

    def test_live_and_retired_tasks_are_searched_and_nothing_else(self):
        live = self.state / "worktrees" / self.repo_hash / "fix-csv-quoting-0a1b2c"
        self.store.save(dict(id="0a1b2c3d4e5f6a7b", name="fix CSV quoting", repo=self.repo,
                             worktree=str(live), branch="roost/fix-csv-quoting-0a1b2c", status="ready"))
        self.conversation(live, "s1", [
            self.said("user", "Quote CSV fields that contain commas", 1),
            self.said("assistant", [{"type": "thinking", "thinking": "csv commas"},
                                    {"type": "text", "text": "Done: the CSV writer now quotes commas."}], 2),
            # Tool calls and their output are not what anyone wrote.
            self.said("assistant", [{"type": "tool_use", "name": "Bash", "input": {"command": "grep csv commas"}}], 3),
            self.said("user", [{"type": "tool_result", "content": "csv commas everywhere"}], 4),
            # Nor are slash commands, their output, or Claude Code's notes.
            self.said("user", "<command-name>/csv commas</command-name>", 5),
            self.said("user", "<task-notification>csv commas done</task-notification>", 6),
            self.said("user", "csv commas", 7, isMeta=True),
        ])
        # Retired: no record, but the conversation stays, named after the worktree.
        (self.state / "worktrees" / self.repo_hash).mkdir(parents=True, exist_ok=True)
        retired = self.state / "worktrees" / self.repo_hash / "csv-import-9f8e7d"
        self.conversation(retired, "s2", [self.said("user", "Import CSV with commas in quotes", 120)])
        # A subagent's conversation, and a session outside Roost.
        folder = self.conversation(live, "s3", [])
        (folder / "s3" / "subagents").mkdir(parents=True)
        (folder / "s3" / "subagents" / "a.jsonl").write_text(json.dumps(self.said("user", "csv commas", 9)) + "\n")
        self.conversation("/elsewhere/project", "s4", [self.said("user", "csv commas", 200)])

        result = self.search("COMMAS csv")
        self.assertEqual(result["moreTasks"], 0)
        first, second = result["tasks"]
        # Newest first. A retired task is named from its worktree's folder,
        # and its project from a live task's in the same repository.
        self.assertEqual((first["name"], first["past"], first["repo"], first["branch"]),
                         ("csv import", True, self.repo, "roost/x"))
        self.assertNotIn("id", first)
        self.assertEqual((second["id"], second["name"], second["repo"]), ("0a1b2c3d4e5f6a7b", "fix CSV quoting", self.repo))
        self.assertEqual([(hit["role"], hit["text"]) for hit in second["hits"]],
                         [("user", "Quote CSV fields that contain commas"),
                          ("assistant", "Done: the CSV writer now quotes commas.")])
        self.assertEqual(second["hits"][0]["session"], "s1")
        self.assertEqual(second["hits"][0]["at"], "2026-10-01T10:01:00.000Z")
        # Every word must be in one message, where a word starts.
        self.assertEqual(self.search("writer contain")["tasks"], [])
        self.assertEqual(len(self.search("comma")["tasks"]), 2)
        self.assertEqual(self.search("ommas")["tasks"], [])
        self.assertEqual([task["name"] for task in self.search("writer")["tasks"]], ["fix CSV quoting"])
        # With no live task there, the repository noted beside the worktrees
        # names the project: removing a record notes it, also for a task
        # created before hosts noted repositories.
        self.assertFalse((self.state / "worktrees" / self.repo_hash / roost.REPOSITORY_MARKER).exists())
        self.store.remove("0a1b2c3d4e5f6a7b")
        self.assertEqual((self.state / "worktrees" / self.repo_hash / roost.REPOSITORY_MARKER).read_text(),
                         self.repo + "\n")
        names = {task["name"]: task for task in self.search("csv")["tasks"]}
        self.assertEqual((names["fix csv quoting"]["repo"], names["csv import"]["repo"]), (self.repo, self.repo))
        self.assertTrue(names["fix csv quoting"]["past"])

    def test_words_with_quotes_match_and_snippets_show_the_word(self):
        worktree = self.state / "worktrees" / self.repo_hash / "t-111111"
        long = "word " * 200 + "the \"needle\" here " + "tail " * 200
        self.conversation(worktree, "s", [self.said("assistant", [{"type": "text", "text": long}], 1),
                                          self.said("user", "needle again", 1), self.said("user", "needle and", 1)])
        task = self.search("needle")["tasks"][0]
        # A retired task is told apart by its worktree, and messages by
        # session and line, even where their times are equal.
        self.assertEqual(task["key"], self.repo_hash + "/t-111111")
        self.assertEqual([(hit["session"], hit["line"]) for hit in task["hits"]], [("s", 1), ("s", 2), ("s", 3)])
        # JSON may escape non-ASCII characters, as this test's writer does.
        self.conversation(worktree, "u", [self.said("user", "Café crème", 9)])
        self.assertIn("\\u00e9", (self.home / ".claude/projects" / roost.claude_project_folder(str(worktree))
                                   / "u.jsonl").read_text())
        self.assertEqual([hit["text"] for hit in self.search("CAFÉ")["tasks"][0]["hits"]], ["Café crème"])
        hit = self.search('"needle"')["tasks"][0]["hits"][0]
        self.assertIn('the "needle" here', hit["snippet"])
        self.assertTrue(hit["snippet"].startswith("…") and hit["snippet"].endswith("…"))
        self.assertLessEqual(len(hit["snippet"]), roost.SEARCH_SNIPPET + 2)
        self.assertTrue(hit["text"].endswith("…"))
        self.assertLessEqual(len(hit["text"]), roost.SEARCH_TEXT_LIMIT + 1)
        # No live task or marker names this repository.
        self.assertIsNone(self.search("needle")["tasks"][0]["repo"])

    def test_results_are_capped(self):
        worktree = self.state / "worktrees" / self.repo_hash / "t-222222"
        self.conversation(worktree, "s", [self.said("user", "ping %d" % n, n) for n in range(15)])
        # Another session of the task, partly older and partly newer.
        self.conversation(worktree, "r", [self.said("user", "ping %d" % n, n) for n in (3, 20)])
        task = self.search("ping")["tasks"][0]
        # The newest messages of all its sessions, oldest first.
        self.assertEqual([hit["text"] for hit in task["hits"]], ["ping %d" % n for n in [*range(6, 15), 20]])
        self.assertEqual(task["more"], 7)
        for n in range(roost.SEARCH_TASK_LIMIT + 2):
            self.conversation(self.state / "worktrees" / self.repo_hash / ("p-%06d" % n), "s",
                              [self.said("user", "pong", n)])
        result = self.search("pong")
        self.assertEqual((len(result["tasks"]), result["moreTasks"]), (roost.SEARCH_TASK_LIMIT, 2))

    def test_only_messages_recorded_in_the_worktrees_count(self):
        live = self.state / "worktrees" / self.repo_hash / "live-333333"
        self.store.save(dict(id="3333333333333333", name="live", repo=self.repo, worktree=str(live), status="ready"))
        self.conversation(live, "s", [self.said("user", "zebra from the task", 1),
                                      self.said("user", "zebra from elsewhere", 2, cwd="/elsewhere"),
                                      self.said("user", "zebra from nowhere", 3, cwd=None)])
        # A session run in a repository's folder of worktrees is no task's.
        self.conversation(self.state / "worktrees" / self.repo_hash, "s", [self.said("user", "zebra in between", 4)])
        # Claude's folder names are lossy: this unrelated directory's starts
        # like those of directories in the worktrees.
        lookalike = Path(str(self.state / "worktrees") + "-evil") / "abc"
        self.assertTrue(roost.claude_project_folder(str(lookalike)).startswith(
            roost.claude_project_folder(str(self.state / "worktrees")) + "-"))
        self.conversation(lookalike, "s", [self.said("user", "zebra lookalike", 3)])
        result = self.search("zebra")["tasks"]
        self.assertEqual([(task["name"], [hit["text"] for hit in task["hits"]]) for task in result],
                         [("live", ["zebra from the task"])])

    def test_a_long_state_path_still_finds_retired_tasks(self):
        # Claude cuts names over 200 characters and adds a hash of the whole path.
        state = Path(self.temp.name) / ("d" * 70) / ("e" * 70) / ("f" * 70) / "state"
        worktree = state / "worktrees" / self.repo_hash / "old-task-444444"
        self.assertGreater(len(os.path.realpath(state / "worktrees")), 200)
        self.conversation(worktree, "s", [self.said("user", "yak shaving", 1)])
        reply = roost.rpc(dict(root=str(state), action="search", query="yak"))
        self.assertEqual([(task["name"], task["past"]) for task in reply["result"]["tasks"]], [("old task", True)])

    def test_a_repository_whose_name_ends_in_a_space_keeps_it(self):
        repo = "/work/shop "
        repo_hash = hashlib.sha256(repo.encode()).hexdigest()[:10]
        worktree = self.state / "worktrees" / repo_hash / "spaced-555555"
        self.store.save(dict(id="5555555555555555", name="spaced", repo=repo, worktree=str(worktree), status="ready"))
        self.store.remove("5555555555555555")
        self.conversation(worktree, "s", [self.said("user", "walrus", 1)])
        self.assertEqual(self.search("walrus")["tasks"][0]["repo"], repo)

    def test_tasks_retired_or_created_during_a_search_are_shown_as_they_are_now(self):
        retiring = self.state / "worktrees" / self.repo_hash / "retiring-666666"
        arriving = self.state / "worktrees" / self.repo_hash / "arriving-777777"
        self.store.save(dict(id="6666666666666666", name="retiring", repo=self.repo, worktree=str(retiring),
                             branch="roost/retiring-666666", status="ready"))
        self.conversation(retiring, "s", [self.said("user", "otter one", 1)])
        self.conversation(arriving, "s", [self.said("user", "otter two", 2)])
        scan = roost.search_transcript

        def meanwhile(*args):
            # Search reads transcripts without the registry lock.
            if self.store.path("6666666666666666").exists():
                self.store.remove("6666666666666666")
                self.store.save(dict(id="7777777777777777", name="Arriving", repo=self.repo,
                                     worktree=str(arriving), status="starting"))
            return scan(*args)

        with patch.object(roost, "search_transcript", meanwhile):
            found = {task["name"]: task for task in self.search("otter")["tasks"]}
        self.assertEqual((found["retiring"].get("id"), found["retiring"]["past"], found["retiring"]["key"]),
                         (None, True, self.repo_hash + "/retiring-666666"))
        self.assertEqual((found["Arriving"]["id"], found["Arriving"].get("past")), ("7777777777777777", None))

    def test_newest_conversations_are_searched_first_within_a_time(self):
        older = self.state / "worktrees" / self.repo_hash / "older-888888"
        newer = self.state / "worktrees" / self.repo_hash / "newer-999999"
        for worktree, when in ((older, 1000), (newer, 2000)):
            folder = self.conversation(worktree, "s", [self.said("user", "heron", 1)])
            os.utime(folder / "s.jsonl", (when, when))
        self.assertFalse(self.search("heron")["incomplete"])
        read = []
        scan = roost.search_transcript

        def reading(path, *args):
            read.append(path.parent.name.rsplit("-", 2)[-2])
            return scan(path, *args)

        with patch.object(roost, "search_transcript", reading):
            self.search("heron")
        self.assertEqual(read, ["newer", "older"])
        # Out of time, a host says its results may be incomplete.
        with patch.object(roost, "SEARCH_SECONDS", -1):
            result = self.search("heron")
        self.assertEqual((result["tasks"], result["incomplete"]), ([], True))
        # Time can also run out within a long conversation, which keeps
        # what it found until then.
        self.conversation(newer, "s", [self.said("user", "heron %d" % n, 1) for n in range(3000)])
        begun = []

        def reading_then_late(path, *args):
            begun.append(path)
            return scan(path, *args)

        # Time runs out once reading has begun, so within the first conversation.
        # The time is looked at as each line is read.
        looked = []

        def late_at_the_501st_line():
            looked.extend([None] if begun else [])
            return 1000 if len(looked) > 500 else 0

        with patch.object(roost, "search_transcript", reading_then_late), \
             patch.object(roost.time, "monotonic", late_at_the_501st_line):
            result = self.search("heron")
        self.assertEqual(len(begun), 1)
        # The time covers finding conversations, on a slow disk say.
        now = [0]
        listing = Path.iterdir

        def slow_listing(folder):
            now[0] = 30
            return listing(folder)

        with patch.object(roost.Path, "iterdir", slow_listing), patch.object(roost.time, "monotonic", lambda: now[0]):
            self.assertTrue(self.search("heron")["incomplete"])
        self.assertTrue(result["incomplete"])
        self.assertEqual(len(result["tasks"][0]["hits"]) + result["tasks"][0]["more"], 500)

    def test_an_empty_query_is_refused(self):
        reply = roost.rpc(dict(root=str(self.state), action="search", query="  "))
        self.assertEqual(reply, {"ok": False, "error": "Search for at least one word"})

    @staticmethod
    def stamp(minute):
        return "2026-10-0%dT10:%02d:00.000Z" % (1 + minute // 60, minute % 60)

    def rollout(self, session, cwd, entries, source="cli", first=None):
        """Write the rollout of a Codex session started in CWD, as Codex
        0.163.0 files and records one: by day, its first entry the session's."""
        path = self.home / ".codex/sessions/2026/10/01" / ("rollout-2026-10-01T10-00-00-%s.jsonl" % session)
        path.parent.mkdir(parents=True, exist_ok=True)
        meta = dict(type="session_meta", timestamp=self.stamp(0),
                    payload=dict(id=session, cwd=str(cwd), source=source, thread_source="user",
                                 git=dict(branch="roost/x", commit_hash="0" * 40)))
        path.write_text((json.dumps(meta) if first is None else first) + "\n"
                        + "".join(json.dumps(entry) + "\n" for entry in entries))
        return path

    def codex_said(self, role, words, minute, kinds=None, **fields):
        """A message in a rollout. KINDS are what Codex 0.163.0 says its
        parts hold; an older Codex says nothing of that."""
        part = "output_text" if role == "assistant" else "input_text"
        if kinds:
            fields["internal_chat_message_metadata_passthrough"] = dict(content_item_kinds=kinds, turn_id="t")
        return dict(type="response_item", timestamp=self.stamp(minute),
                    payload=dict(type="message", role=role, content=[dict(type=part, text=words)], **fields))

    def test_codex_rollouts_are_searched_by_where_their_sessions_started(self):
        live = self.state / "worktrees" / self.repo_hash / "fix-csv-quoting-0a1b2c"
        self.store.save(dict(id="0a1b2c3d4e5f6a7b", name="fix CSV quoting", repo=self.repo, agent="codex",
                             worktree=str(live), branch="roost/fix-csv-quoting-0a1b2c", status="ready"))
        self.rollout("s1", live, [
            # What Codex tells the model, and its own notes among your messages.
            self.codex_said("developer", "csv commas are in your instructions", 1),
            self.codex_said("user", "<environment_context>\n  <cwd>/csv/commas</cwd>\n</environment_context>", 1,
                            kinds=["environments.environment_context"]),
            self.codex_said("user", "Quote CSV fields that contain commas", 2, kinds=["user.text"]),
            # It records what you sent, and each reply, a second time, as an event.
            dict(type="event_msg", timestamp=self.stamp(2),
                 payload=dict(type="item_completed", item=dict(
                     type="UserMessage", content=[dict(type="text", text="Quote CSV fields that contain commas")]))),
            self.codex_said("assistant", "Looking at the CSV writer for commas.", 3, phase="commentary"),
            # Tool calls and their output are not what anyone wrote.
            dict(type="response_item", timestamp=self.stamp(4),
                 payload=dict(type="custom_tool_call", name="shell", input="grep csv commas")),
            dict(type="response_item", timestamp=self.stamp(4),
                 payload=dict(type="custom_tool_call_output", output="csv commas everywhere")),
            self.codex_said("assistant", "Done: the CSV writer now quotes commas.", 5, phase="final_answer"),
            # A prompt of yours may hold a tag, or be all one block in a tag
            # of your own, even one of Codex's, and is still yours: Codex
            # says so.
            self.codex_said("user", "<td> cells lose their csv commas, fix that too", 6, kinds=["user.text"]),
            self.codex_said("user", "<test_case>csv commas</test_case>", 7, kinds=["user.text"]),
            self.codex_said("user", "<skill>csv commas as a skill of mine</skill>", 8, kinds=["user.text"]),
            # A note of Codex's is its own whatever it looks like.
            self.codex_said("user", "csv commas, noted by Codex in plain words", 9, kinds=["skills.injection"]),
        ])
        # An older Codex says nothing of what a message holds: its notes are
        # told by the tags it wraps them in, and a block in any other is yours.
        older = self.state / "worktrees" / self.repo_hash / "older-codex-5e4d3c"
        self.rollout("s0", older, [
            self.codex_said("user", "<environment_context>\n  <cwd>/csv/commas</cwd>\n</environment_context>", 1),
            self.codex_said("user", "<skill>\n<name>csv commas</name>\n</skill>", 2),
            self.codex_said("user", "<test_case>csv commas</test_case>", 3),
            self.codex_said("user", "<td>csv commas</td>", 4),
        ])
        # Retired: no record, but Codex keeps the rollout, which says where it started.
        retired = self.state / "worktrees" / self.repo_hash / "csv-import-9f8e7d"
        self.rollout("s2", retired, [self.codex_said("user", "Import CSV with commas in quotes", 120)])
        # A session outside Roost, a subagent's in the task's worktree, and
        # rollouts whose first entry says nothing of where they started.
        self.rollout("s3", "/elsewhere/project", [self.codex_said("user", "csv commas of a quokka", 200)])
        self.rollout("s4", live, [self.codex_said("user", "csv commas for a subagent", 201)],
                     source=dict(subagent=dict(thread_spawn=dict(depth=1))))
        # Codex's own sessions, as it may name them by a word.
        self.rollout("s7", live, [self.codex_said("user", "csv commas for a subagent named by a word", 201)],
                     source="subagent:thread_spawn")
        self.rollout("s8", live, [self.codex_said("user", "csv commas for its guardian", 201)],
                     source="internal:guardian")
        self.rollout("s5", live, [self.codex_said("user", "csv commas after a damaged line", 202)], first="{")
        self.rollout("s6", live, [self.codex_said("user", "csv commas with no session", 203)],
                     first=json.dumps(self.codex_said("user", "csv commas first", 203)))

        first, second, third = self.search("COMMAS csv")["tasks"]
        self.assertEqual((first["name"], first["past"], first["repo"], first["branch"]),
                         ("csv import", True, self.repo, "roost/x"))
        self.assertEqual((second["id"], second["name"]), ("0a1b2c3d4e5f6a7b", "fix CSV quoting"))
        self.assertEqual([(hit["role"], hit["agent"], hit["text"]) for hit in second["hits"]],
                         [("user", "codex", "Quote CSV fields that contain commas"),
                          ("assistant", "codex", "Looking at the CSV writer for commas."),
                          ("assistant", "codex", "Done: the CSV writer now quotes commas."),
                          ("user", "codex", "<td> cells lose their csv commas, fix that too"),
                          ("user", "codex", "<test_case>csv commas</test_case>"),
                          ("user", "codex", "<skill>csv commas as a skill of mine</skill>")])
        self.assertEqual((third["name"], [hit["text"] for hit in third["hits"]]),
                         ("older codex", ["<test_case>csv commas</test_case>", "<td>csv commas</td>"]))
        self.assertEqual((second["hits"][0]["session"], second["hits"][0]["line"], second["hits"][0]["at"]),
                         ("rollout-2026-10-01T10-00-00-s1", 4, self.stamp(2)))
        self.assertEqual(second["more"], 0)
        # Of a session started elsewhere, only the first entry is read:
        # Codex keeps every session it ever ran, most of them no task's.
        read = []
        wrote = roost.CodexAgent.wrote

        def reading(adapter, entry):
            read.append(entry)
            return wrote(adapter, entry)

        with patch.object(roost.CodexAgent, "wrote", reading):
            self.assertEqual(self.search("quokka")["tasks"], [])
            self.assertEqual(read, [])
            self.search("writer")
        self.assertEqual(len(read), 2)

    def pi_session(self, task_id, name, cwd, entries, first=None):
        """Write a session Pi ran in CWD, in the folder Roost gives it for
        the task with TASK_ID, as Pi records one."""
        path = self.state / "sessions" / task_id / (name + ".jsonl")
        path.parent.mkdir(parents=True, exist_ok=True)
        header = dict(type="session", version=3, id=name, timestamp=self.stamp(0), cwd=str(cwd))
        path.write_text((json.dumps(header) if first is None else first) + "\n"
                        + "".join(json.dumps(entry) + "\n" for entry in entries))
        return path

    def pi_said(self, role, content, minute, **fields):
        return dict(type="message", id="m%d" % minute, parentId=None, timestamp=self.stamp(minute),
                    message=dict(role=role, content=content, **fields))

    def test_pi_sessions_are_searched_in_the_folders_roost_gives_it(self):
        live = self.state / "worktrees" / self.repo_hash / "fix-csv-quoting-0a1b2c"
        self.store.save(dict(id="0a1b2c3d4e5f6a7b", name="fix CSV quoting", repo=self.repo, agent="pi",
                             worktree=str(live), branch="roost/fix-csv-quoting-0a1b2c", status="ready"))
        self.pi_session("0a1b2c3d4e5f6a7b", "2026-10-01T10-00-00-000Z_s1", live, [
            dict(type="model_change", id="c1", parentId=None, timestamp=self.stamp(0), provider="p", modelId="csv commas"),
            self.pi_said("user", [dict(type="text", text="Quote CSV fields that contain commas")], 1),
            self.pi_said("assistant", [dict(type="thinking", thinking="csv commas"),
                                       dict(type="text", text="Looking at the CSV writer for commas."),
                                       dict(type="toolCall", name="bash", arguments=dict(command="grep csv commas"))],
                         2, stopReason="toolUse"),
            # Tool output, a command you ran, and what an extension added are not what anyone wrote.
            self.pi_said("toolResult", [dict(type="text", text="csv commas everywhere")], 3, toolName="bash"),
            self.pi_said("bashExecution", None, 4, command="grep csv commas", output="csv commas"),
            dict(type="custom_message", customType="note", content="csv commas noted", display=True,
                 id="x1", parentId="m4", timestamp=self.stamp(4)),
            self.pi_said("assistant", [dict(type="text", text="Done: the CSV writer now quotes commas.")], 5,
                         stopReason="stop"),
        ])
        # Retired: its record is gone, and its folder of sessions stays.
        retired = self.state / "worktrees" / self.repo_hash / "csv-import-9f8e7d"
        self.pi_session("9f8e7d6c5b4a3f2e", "2026-10-06T10-00-00-000Z_s2", retired,
                        [self.pi_said("user", [dict(type="text", text="Import CSV with commas in quotes")], 120)])
        # A session started elsewhere, and files that don't say where they started.
        self.pi_session("0a1b2c3d4e5f6a7b", "s3", "/elsewhere/project",
                        [self.pi_said("user", [dict(type="text", text="csv commas")], 200)])
        self.pi_session("0a1b2c3d4e5f6a7b", "s4", live,
                        [self.pi_said("user", [dict(type="text", text="csv commas after a damaged line")], 201)], first="{")
        self.pi_session("0a1b2c3d4e5f6a7b", "s5", live, [], first=json.dumps(
            self.pi_said("user", [dict(type="text", text="csv commas first")], 202)))

        first, second = self.search("COMMAS csv")["tasks"]
        self.assertEqual((first["name"], first["past"], first["repo"], first["branch"]),
                         ("csv import", True, self.repo, None))
        self.assertEqual((second["id"], second["name"]), ("0a1b2c3d4e5f6a7b", "fix CSV quoting"))
        self.assertEqual([(hit["role"], hit["agent"], hit["text"]) for hit in second["hits"]],
                         [("user", "pi", "Quote CSV fields that contain commas"),
                          ("assistant", "pi", "Looking at the CSV writer for commas."),
                          ("assistant", "pi", "Done: the CSV writer now quotes commas.")])
        self.assertEqual((second["hits"][0]["session"], second["hits"][0]["line"]),
                         ("2026-10-01T10-00-00-000Z_s1", 3))

    def pi_task(self):
        """A live Pi task with one session that says "commas", and its worktree."""
        live = self.state / "worktrees" / self.repo_hash / "fix-csv-quoting-0a1b2c"
        self.store.save(dict(id="0a1b2c3d4e5f6a7b", name="fix CSV quoting", repo=self.repo, agent="pi",
                             worktree=str(live), branch="roost/fix-csv-quoting-0a1b2c", status="ready"))
        self.pi_session("0a1b2c3d4e5f6a7b", "good", live,
                        [self.pi_said("user", [dict(type="text", text="Quote CSV commas")], 1)])
        return live

    def test_a_line_nested_too_deep_to_read_does_not_end_the_search(self):
        live = self.pi_task()
        # A session's first line, which says where it started.
        self.pi_session("0a1b2c3d4e5f6a7b", "nested", live, [], first="[" * 100000)
        # Any other line is read only if it holds the words.
        deep = self.pi_session("0a1b2c3d4e5f6a7b", "deep", live, [])
        with deep.open("a") as out:
            out.write('{"type":"message","x":"commas","y":' + "[" * 100000 + "\n")
            out.write(json.dumps(self.pi_said("user", [dict(type="text", text="commas after it")], 2)) + "\n")
        task, = self.search("commas")["tasks"]
        self.assertEqual([(hit["session"], hit["line"], hit["text"]) for hit in task["hits"]],
                         [("good", 2, "Quote CSV commas"), ("deep", 3, "commas after it")])

    def test_what_is_not_a_file_among_the_sessions_is_not_searched(self):
        self.pi_task()
        sessions = self.state / "sessions" / "0a1b2c3d4e5f6a7b"
        # A FIFO waits for a writer, and a link may lead to one, or to a
        # device with no end.
        fifos = [sessions / "pipe.jsonl", self.state / "pipe"]
        for fifo in fifos:
            os.mkfifo(fifo)
        (sessions / "link.jsonl").symlink_to(self.state / "pipe")
        (sessions / "folder.jsonl").mkdir()
        read, replies = [], []
        scan = roost.search_transcript

        def reading(path, *args):
            read.append(path.name)
            return scan(path, *args)

        with patch.object(roost, "SEARCH_SECONDS", 1), patch.object(roost, "search_transcript", reading):
            thread = threading.Thread(target=lambda: replies.append(self.search("commas")), daemon=True)
            thread.start()
            thread.join(6)
            held = thread.is_alive()
            # Let it go, so the test ends.
            for fifo in fifos:
                with open(os.open(fifo, os.O_RDWR | os.O_NONBLOCK), "w") as out:
                    out.write("{}\n")
                thread.join(5)
        self.assertFalse(held, "the search was still reading five seconds past its one-second time")
        self.assertEqual(read, ["good.jsonl"])
        self.assertEqual((len(replies[0]["tasks"]), replies[0]["incomplete"]), (1, False))

    def test_a_line_longer_than_any_message_is_passed_over_a_piece_at_a_time(self):
        live = self.pi_task()
        long = self.pi_session("0a1b2c3d4e5f6a7b", "long", live, [])
        with long.open("a") as out:
            out.write(json.dumps(self.pi_said("user", [dict(type="text", text="commas " + "x" * 5000)], 2)) + "\n")
            out.write(json.dumps(self.pi_said("user", [dict(type="text", text="commas after it")], 3)) + "\n")
        found = lambda: [(hit["session"], hit["line"], hit["text"][:15])
                         for hit in self.search("commas")["tasks"][0]["hits"]]
        self.assertEqual(found(), [("good", 2, "Quote CSV comma"), ("long", 2, "commas xxxxxxxx"),
                                   ("long", 3, "commas after it")])
        # No more of it is held than a piece, and the time is looked at
        # for each: the lines after it keep their numbers.
        looked = []
        clock = time.monotonic
        with patch.object(roost, "SEARCH_LINE_PIECE", 64), patch.object(roost, "SEARCH_LINE_LIMIT", 1024), \
             patch.object(roost.time, "monotonic", lambda: looked.append(None) or clock()):
            self.assertEqual(found(), [("good", 2, "Quote CSV comma"), ("long", 3, "commas after it")])
        self.assertGreater(len(looked), 5000 // 64)
        # Out of time within the one line, the search says so.
        del looked[:]
        with patch.object(roost, "SEARCH_LINE_PIECE", 64), \
             patch.object(roost.time, "monotonic", lambda: looked.append(None) or (1000 if len(looked) > 20 else 0)):
            self.assertTrue(self.search("commas")["incomplete"])

    def test_transcripts_are_read_only_from_files(self):
        # Whatever names one: a record, a hook, or a folder of them.
        self.state.mkdir(parents=True, exist_ok=True)
        fifo = self.state / "pipe.jsonl"
        os.mkfifo(fifo)
        for read in (roost.transcript_tail, lambda path: list(roost.lines_backwards(path, 1024)),
                     lambda path: list(roost.search_transcript(path, ["x"], lambda cwd: None, None, "pi"))):
            for path in (fifo, self.state):
                ended = []

                def reads():
                    try:
                        ended.append(read(path))
                    except OSError as error:
                        ended.append(error)

                thread = threading.Thread(target=reads, daemon=True)
                thread.start()
                thread.join(5)
                held = thread.is_alive()
                with open(os.open(fifo, os.O_RDWR | os.O_NONBLOCK), "w") as out:
                    out.write("{}\n")
                thread.join(5)
                self.assertFalse(held, "reading %s waited for a writer" % path)
                self.assertIsInstance(ended[0], OSError)

    def test_each_agents_conversations_are_searched_newest_first_and_the_rest_named(self):
        tasks = {}
        for number, agent in enumerate(("claude", "codex", "pi", "opencode"), 1):
            worktree = self.state / "worktrees" / self.repo_hash / ("by-%s-%06d" % (agent, number))
            tasks[agent] = dict(id="%016d" % number, name="by " + agent, repo=self.repo, agent=agent,
                                worktree=str(worktree), status="ready")
            self.store.save(tasks[agent])
        # A task from before Roost recorded agents is Claude's.
        del tasks["claude"]["agent"]
        self.store.save(tasks["claude"])
        claude = self.conversation(tasks["claude"]["worktree"], "s", [self.said("user", "heron by claude", 1)])
        codex = self.rollout("s", tasks["codex"]["worktree"], [self.codex_said("user", "heron by codex", 3)])
        pi = self.pi_session(tasks["pi"]["id"], "s", tasks["pi"]["worktree"],
                             [self.pi_said("user", [dict(type="text", text="heron by pi")], 2)])
        for path, when in ((claude / "s.jsonl", 2000), (codex, 1000), (pi, 3000)):
            os.utime(path, (when, when))
        read = []
        scan = roost.search_transcript

        def reading(path, words, owner, deadline, agent):
            read.append(agent)
            return scan(path, words, owner, deadline, agent)

        with patch.object(roost, "search_transcript", reading):
            result = self.search("heron")
        # Conversations are read newest first, whichever agent keeps them,
        # and tasks listed by their newest message.
        self.assertEqual(read, ["pi", "claude", "codex"])
        self.assertEqual([(task["name"], [hit["agent"] for hit in task["hits"]]) for task in result["tasks"]],
                         [("by codex", ["codex"]), ("by pi", ["pi"]), ("by claude", ["claude"])])
        # OpenCode keeps its conversations where Roost doesn't read them:
        # the reply says so while a task runs it.
        self.assertEqual(result["unsearched"], ["opencode"])
        self.store.remove(tasks["opencode"]["id"])
        self.assertEqual(self.search("heron")["unsearched"], [])
        # Another agent run in a task's worktree is found there too.
        self.rollout("t", tasks["claude"]["worktree"], [self.codex_said("assistant", "heron seen from codex", 4)])
        found = {task["name"]: task for task in self.search("heron")["tasks"]}
        self.assertEqual([(hit["agent"], hit["role"]) for hit in found["by claude"]["hits"]],
                         [("claude", "user"), ("codex", "assistant")])
        # Time up while finding one agent's conversations stops the rest too.
        with patch.object(roost, "SEARCH_SECONDS", -1):
            result = self.search("heron")
        self.assertEqual((result["tasks"], result["incomplete"]), ([], True))


class ReadConversation(unittest.TestCase):
    """A task's conversation set as a page to read, from each agent's own record of it."""

    # Conversations as each agent writes them, as for search.
    setUp = Search.setUp
    conversation = Search.conversation
    said = staticmethod(Search.said)
    stamp = staticmethod(Search.stamp)
    rollout = Search.rollout
    codex_said = Search.codex_said
    pi_session = Search.pi_session
    pi_said = Search.pi_said

    def read(self, task_id):
        reply = roost.rpc(dict(root=str(self.state), action="read", id=task_id))
        self.assertTrue(reply["ok"], reply)
        return reply["result"]

    def task(self, agent, **fields):
        worktree = self.state / "worktrees" / self.repo_hash / "fix-csv-quoting-0a1b2c"
        self.store.save(dict(dict(id="0a1b2c3d4e5f6a7b", name="fix CSV quoting", repo=self.repo, agent=agent,
                                  worktree=str(worktree), branch="roost/fix-csv-quoting-0a1b2c",
                                  status="ready", baseCommit="0" * 40, socket="roost"), **fields))
        return worktree

    def test_claude_turns_are_what_you_sent_and_its_last_words(self):
        worktree = self.task("claude", agentSession="s1")
        self.conversation(worktree, "s1", [
            self.said("user", "Quote CSV fields that contain commas", 1),
            self.said("assistant", [{"type": "text", "text": "Looking at the **writer**."}], 2),
            self.said("assistant", [{"type": "tool_use", "name": "Bash", "input": {"command": "rm -rf x"}}], 3),
            self.said("user", [{"type": "tool_result", "content": "tool output, not a turn"}], 4),
            self.said("assistant", [{"type": "text", "text": "Done:\n\n- quotes commas\n- `csv.py` changed"}], 5),
            self.said("user", "<task-notification>a note of Claude's own</task-notification>", 6),
            self.said("user", "And <script>alert(1)</script> the header?", 7),
        ])
        result = self.read("0a1b2c3d4e5f6a7b")
        page = result["page"]
        self.assertEqual((result["turns"], result["whole"], result["cut"]), (2, True, False))
        self.assertIn("<div class=you><p>Quote CSV fields that contain commas</p></div>", page)
        # Its last words are the reply, set; what came on the way is folded.
        self.assertIn("<li><code>csv.py</code> changed", page)
        self.assertIn("<summary>On the way: 1 note</summary><div class=said><p>Looking at the "
                      "<strong>writer</strong>.</p></div>", page)
        self.assertNotIn("rm -rf", page)
        self.assertNotIn("tool output", page)
        self.assertNotIn("a note of Claude's own", page)
        # What anyone wrote is text, never markup.
        self.assertIn("And &lt;script&gt;alert(1)&lt;/script&gt; the header?", page)
        self.assertNotIn("Sent for you", page)
        self.assertNotIn("<script>alert", page)
        self.assertIn("<p class=working>No reply yet.</p>", page)
        self.assertIn("<section class=turn id=last>", page)

    def test_codex_and_pi_are_read_from_their_own_records(self):
        worktree = self.task("codex", agentSession="abc-123")
        self.rollout("abc-123", worktree, [
            self.codex_said("user", "Quote CSV fields", 1, kinds=["user.text"]),
            self.codex_said("user", "<environment_context>cwd</environment_context>", 1, kinds=["environment"]),
            self.codex_said("assistant", "Quoted them.", 2),
        ])
        page = self.read("0a1b2c3d4e5f6a7b")["page"]
        self.assertIn("<p>Quote CSV fields</p>", page)
        self.assertIn("<p>Quoted them.</p>", page)
        self.assertNotIn("environment_context", page)

        session = self.pi_session("0a1b2c3d4e5f6a7b", "s1", worktree, [
            self.pi_said("user", [dict(type="text", text="Quote CSV fields for Pi")], 1),
            self.pi_said("assistant", [dict(type="text", text="Pi quoted them.")], 2, stopReason="stop"),
        ])
        self.task("pi", agentSession=str(session))
        page = self.read("0a1b2c3d4e5f6a7b")["page"]
        self.assertIn("<p>Quote CSV fields for Pi</p>", page)
        self.assertIn("<p>Pi quoted them.</p>", page)
        # A session a hook named outside the folder Roost gives Pi is not read.
        elsewhere = self.home / "other.jsonl"
        elsewhere.parent.mkdir(parents=True, exist_ok=True)
        elsewhere.write_text(json.dumps(self.pi_said("user", [dict(type="text", text="not the task's")], 1)) + "\n")
        self.task("pi", agentSession=str(elsewhere), lastPrompt="the prompt it was sent")
        result = self.read("0a1b2c3d4e5f6a7b")
        self.assertNotIn("not the task's", result["page"])
        self.assertFalse(result["whole"])

    def test_an_agent_whose_conversation_roost_cant_read_shows_the_latest(self):
        self.task("opencode", lastPrompt="Quote CSV fields", lastReply="Quoted them.")
        result = self.read("0a1b2c3d4e5f6a7b")
        self.assertEqual((result["turns"], result["whole"]), (1, False))
        self.assertIn("<p>Quote CSV fields</p>", result["page"])
        self.assertIn("<p>Quoted them.</p>", result["page"])
        self.assertIn("Roost can't read this agent's conversation", result["page"])

    def test_what_a_program_sent_in_your_name_is_folded_and_a_tag_of_yours_is_not(self):
        worktree = self.task("claude", agentSession="s1")
        self.conversation(worktree, "s1", [
            self.said("user", "<ci-monitor-event>\nCI failed on #3\n</ci-monitor-event>", 1),
            self.said("assistant", [{"type": "text", "text": "Fixed it."}], 2),
            self.said("user", "<div> is misaligned in the header", 3),
            self.said("assistant", [{"type": "text", "text": "Aligned."}], 4)])
        page = self.read("0a1b2c3d4e5f6a7b")["page"]
        self.assertIn("<summary>Sent for you: ci monitor event</summary>", page)
        self.assertIn("<div class=you><p>&lt;div&gt; is misaligned in the header</p></div>", page)
        # A prompt wholly in a tag of yours is yours.
        self.assertFalse(roost.SENT_FOR_YOU.match("<b>Fix CSV quoting</b>"))
        self.assertTrue(roost.SENT_FOR_YOU.match("<task-notification>done</task-notification>"))

    def test_a_long_turn_keeps_its_newest_notes_and_a_missing_file_is_said(self):
        worktree = self.task("claude", agentSession="s1", lastPrompt="Count", lastReply="Counted.")
        self.conversation(worktree, "s1", [self.said("user", "Count", 0)] + [
            self.said("assistant", [{"type": "text", "text": "note %d" % n}], n + 1) for n in range(20)])
        page = self.read("0a1b2c3d4e5f6a7b")["page"]
        self.assertIn("On the way: 12 notes, the newest", page)
        self.assertNotIn("note 6<", page)
        self.assertIn("note 7<", page)
        self.assertIn("<p>note 19</p>", page)
        (self.home / ".claude/projects" / roost.claude_project_folder(str(worktree)) / "s1.jsonl").unlink()
        result = self.read("0a1b2c3d4e5f6a7b")
        self.assertFalse(result["whole"])
        self.assertIn("Roost can't read this agent's conversation", result["page"])

    def test_a_transcript_outside_claudes_projects_is_not_read(self):
        secret = self.home / "secret.jsonl"
        secret.parent.mkdir(parents=True, exist_ok=True)
        secret.write_text(json.dumps(self.said("user", "a file a hook named", 1)) + "\n")
        self.task("claude", transcript=str(secret))
        self.assertNotIn("a file a hook named", self.read("0a1b2c3d4e5f6a7b")["page"])

    def test_a_long_conversation_keeps_its_newest_turns(self):
        worktree = self.task("claude", agentSession="s1")
        self.conversation(worktree, "s1", [entry for minute in range(40) for entry in (
            self.said("user", "question %d" % minute, minute),
            self.said("assistant", [{"type": "text", "text": "answer %d " % minute + "x" * 2000}], minute))])
        with patch.object(roost, "READ_PAGE_LIMIT", 30000):
            result = self.read("0a1b2c3d4e5f6a7b")
        self.assertTrue(result["cut"])
        self.assertLess(len(result["page"].encode()), 30000)
        self.assertIn("question 39", result["page"])
        self.assertNotIn("question 0<", result["page"])
        self.assertIn("Older turns are left out.", result["page"])
        # One turn larger than the page alone is cut to fit.
        self.conversation(worktree, "s1", [self.said("user", "quote", 0)] + [
            self.said("assistant", [{"type": "text", "text": '"' * 60000}], n) for n in range(1, 14)])
        with patch.object(roost, "READ_PAGE_LIMIT", 200000):
            result = self.read("0a1b2c3d4e5f6a7b")
        self.assertLessEqual(len(result["page"].encode()), 200000)
        self.assertTrue(result["cut"])
        # Words that grow most as markup still come to fit.
        grows = ">>>>>>>>\nx\n" * 5800
        self.conversation(worktree, "s1", [self.said("user", grows, 0),
                                           self.said("assistant", [{"type": "text", "text": grows}], 1)])
        with patch.object(roost, "READ_PAGE_LIMIT", 100000):
            self.assertLessEqual(len(self.read("0a1b2c3d4e5f6a7b")["page"].encode()), 100000)

    def test_markdown_is_set_as_agents_write_it(self):
        page = roost.page_markdown("# Title\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\n> quoted\n\n"
                                   "```\n<b>code</b>\n```\n\n1. one\n   - inner\n2. two\n\n"
                                   "[site](https://example.com) and [js](javascript:alert(1))")
        self.assertIn("<h2>Title</h2>", page)
        self.assertIn("<td>1</td><td>2</td>", page)
        self.assertIn("<blockquote><p>quoted</p></blockquote>", page)
        self.assertIn("<pre><code>&lt;b&gt;code&lt;/b&gt;</code></pre>", page)
        self.assertIn("<ol>\n<li>one\n<ul>\n<li>inner", page)
        self.assertIn('<a href="https://example.com">site</a>', page)
        self.assertNotIn("javascript:", page.replace("<span class=path>js</span>", ""))
        # A link inside a link's address makes no markup of its own.
        crafted = roost.page_markdown("[x](https://outer/?https://inner/onmouseover=window.pwned=1//)")
        self.assertEqual(crafted.count("<a "), 1)
        self.assertNotIn('" onmouseover', crafted)
        self.assertEqual(crafted, '<p><a href="https://outer/?https://inner/onmouseover=window.pwned=1//">x</a></p>')
        self.assertEqual(roost.page_markdown('see https://a/"onmouseover="x'),
                         '<p>see <a href="https://a/">https://a/</a>&quot;onmouseover=&quot;x</p>')
        # A NUL in a message is no mark of the renderer's.
        self.assertEqual(roost.page_markdown("a\x000\x00b"), "<p>a0b</p>")
        # Indented, a heading is still one, and every line is taken once.
        self.assertEqual(roost.page_markdown("  ## Indented\ntext"), "<h3>Indented</h3>\n<p>text</p>")
        self.assertEqual(roost.page_markdown("#nospace\n>"), "<p>#nospace</p>\n<blockquote></blockquote>")


class LastMessage(unittest.TestCase):
    """Adapters read the end of each agent's own transcript, from a fake HOME."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.home = Path(self.temp.name)
        patcher = patch.dict(os.environ, HOME=str(self.home))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.temp.cleanup)

    def write(self, path, entries, raw=""):
        path = self.home / path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(json.dumps(entry) + "\n" for entry in entries) + raw)
        return path

    def test_claude_takes_the_last_assistant_text_in_the_task_directory_transcript(self):
        task = dict(agent="claude", worktree="/work/my.repo/wt", agentSession="s1")
        reply = lambda *parts: {"message": {"role": "assistant", "content": list(parts)}}
        text = lambda value: {"type": "text", "text": value}
        self.write(".claude/projects/-work-my-repo-wt/s1.jsonl", [
            reply(text("old")),
            {"message": {"role": "user", "content": "hi"}},
            reply(text("first part"), {"type": "thinking", "thinking": "no"}, text("second part")),
            reply({"type": "tool_use", "name": "Bash", "input": {}}),
        ], raw="not json\n{\"truncated")
        self.assertEqual(roost.last_message(task), "first part\n\nsecond part")
        legacy = dict(task, agentSession=None, claudeSession="s1")
        self.assertEqual(roost.last_message(legacy), "first part\n\nsecond part")

    def test_claude_folders_are_named_as_claude_code_names_them(self):
        # Expected names computed with Claude Code's own function, in Node.
        long = "/nowhere/first_last/" + "a_very_long_directory_name/" * 8 + "fix-parser-abc123"
        for path, folder in (
                ("/nowhere/.local/share/roost/worktrees/71bdd2542f/fix_parser-abc123",
                 "-nowhere--local-share-roost-worktrees-71bdd2542f-fix-parser-abc123"),
                ("/nowhere/jo smith/ünï 🚀/x", "-nowhere-jo-smith--n-----x"),
                (long, "-nowhere-first-last" + "-a-very-long-directory-name" * 6
                 + "-a-very-long-direct-69ndg4"),
                # Cut at 200, then "-" and the hash.
                ("/nowhere/" + "é" * 195, "-nowhere-" + "-" * 191 + "-a7c1o1")):
            with self.subTest(path=path):
                self.assertEqual(roost.claude_project_folder(path), folder)
        # Claude names the folder after the physical path, as getcwd() gives it.
        real = self.home / "real_dir"
        real.mkdir()
        (self.home / "link").symlink_to(real)
        self.assertEqual(roost.claude_project_folder(str(self.home / "link")),
                         re.sub(r"[^a-zA-Z0-9]", "-", os.path.realpath(real)))
        task = dict(agent="claude", worktree=str(self.home / "link"), agentSession="s3")
        self.write(".claude/projects/%s/s3.jsonl" % roost.claude_project_folder(str(real)),
                   [{"message": {"role": "assistant", "content": "found it"}}])
        self.assertEqual(roost.last_message(task), "found it")

    def test_claude_turns_stopped_by_you_are_read_from_the_transcript(self):
        start = datetime.datetime(2026, 10, 5, 14, 0, tzinfo=datetime.timezone.utc)
        task = dict(agent="claude", worktree="/w", agentSession="s2", updatedAt=start.isoformat())
        at = lambda seconds: (start + datetime.timedelta(seconds=seconds)).isoformat().replace("+00:00", "Z")
        user = lambda content, seconds: {"type": "user", "timestamp": at(seconds),
                                         "message": {"role": "user", "content": content}}
        reply = {"type": "assistant", "timestamp": at(1),
                 "message": {"role": "assistant", "content": [{"type": "tool_use", "name": "Bash"}]}}
        rejected = user([{"type": "tool_result", "is_error": True, "content": "The user doesn't want to proceed"}], 5)
        marker = user([{"type": "text", "text": "[Request interrupted by user for tool use]"}], 5)
        tail = [{"type": "system", "timestamp": at(6)}, {"type": "last-prompt"}]
        transcript = lambda *entries: self.write(".claude/projects/-w/s2.jsonl", list(entries))
        interrupted = lambda: roost.ClaudeAgent().interrupted(task)
        transcript(reply, rejected, marker, *tail)
        self.assertTrue(interrupted())
        # Esc while it works.
        transcript(reply, user([{"type": "text", "text": "[Request interrupted by user]"}], 5))
        self.assertTrue(interrupted())
        # Not once it has a new prompt, nor for an interrupt before its last event.
        transcript(reply, marker, user("Try again", 7))
        self.assertFalse(interrupted())
        transcript(reply, user([{"type": "text", "text": "[Request interrupted by user]"}], -5))
        self.assertFalse(interrupted())
        transcript(reply, *tail)
        self.assertFalse(interrupted())
        self.assertFalse(roost.ClaudeAgent().interrupted(dict(task, agentSession="missing")))

    def test_only_the_end_of_a_large_transcript_is_read(self):
        task = dict(agent="claude", worktree="/w", agentSession="big")
        line = {"message": {"role": "assistant", "content": [{"type": "text", "text": "tail"}]}}
        filler = {"message": {"role": "user", "content": "y" * 1000}}
        self.write(".claude/projects/-w/big.jsonl", [dict(line, message=dict(line["message"], content="head"))]
                   + [filler] * 600 + [line])
        self.assertEqual(roost.last_message(task), "tail")
        self.write(".claude/projects/-w/big.jsonl", [line] + [filler] * 600)
        self.assertIsNone(roost.last_message(task))

    def test_codex_finds_the_rollout_by_session_id(self):
        task = dict(agent="codex", worktree="/w", agentSession="abc-123")
        message = lambda role, value: {"type": "response_item", "payload": {
            "type": "message", "role": role, "content": [{"type": "output_text", "text": value}]}}
        self.write(".codex/sessions/2026/08/28/rollout-2026-08-28T18-33-42-abc-123.jsonl", [
            message("assistant", "done"), message("user", "thanks"),
            {"type": "event_msg", "payload": {"type": "task_complete"}}])
        self.write(".codex/sessions/2026/08/28/rollout-2026-08-28T18-33-42-other.jsonl",
                   [message("assistant", "wrong")])
        self.assertEqual(roost.last_message(task), "done")

    def test_codex_asks_about_a_plan_its_rollout_holds_and_its_hook_left_out(self):
        agent = roost.CodexAgent()
        message = lambda role, said: {"type": "response_item", "payload": {
            "type": "message", "role": role,
            "content": [{"type": "input_text" if role == "user" else "output_text", "text": said}]}}
        plan = "Here it is.\n<proposed_plan>\n# Plan\n1. Read\n2. Write\n</proposed_plan>\n"
        rollout = ".codex/sessions/2026/11/11/rollout-2026-11-11T09-00-00-abc-123.jsonl"
        stop = lambda **fields: agent.observe(dict(fields, hook_event_name="Stop", session_id="abc-123"), "running")
        self.write(rollout, [message("user", "Plan the change"), message("assistant", plan)])
        # In Plan mode the reply its hook reports has no plan in it.
        asked = stop(last_assistant_message="Here it is.")
        self.assertEqual((asked["status"], asked["lastEvent"], asked["request"]),
                         ("permission", "Plan", "Asks whether to implement its plan"))
        self.assertEqual(asked["lastReply"], "Here it is.\n\n# Plan\n1. Read\n2. Write")
        # A reply that was all plan reports none.
        self.assertEqual(stop()["lastReply"], "# Plan\n1. Read\n2. Write")
        # Outside Plan mode Codex opens no menu, and its hook's reply has the tags.
        plain = stop(last_assistant_message=plan)
        self.assertEqual((plain["status"], plain["lastEvent"]), ("ready", "Stop"))
        self.assertNotIn("request", plain)
        # A plan earlier in the turn counts, as Codex's menu follows any.
        self.write(rollout, [message("user", "Plan"), message("assistant", plan), message("assistant", "That is all.")])
        self.assertEqual(stop(last_assistant_message="That is all.")["status"], "permission")
        # Not one of a turn before, nor one you spoke after.
        self.write(rollout, [message("user", "Plan"), message("assistant", plan),
                             message("user", "And now?"), message("assistant", "Nothing more.")])
        self.assertEqual(stop(last_assistant_message="Nothing more.")["status"], "ready")
        # A note of Codex's own after it, recorded as yours, is not yours:
        # as a subagent's that ended, said by its kind or by its tags.
        for note, kinds in (("<subagent_notification>{\"agent\":\"a\"}</subagent_notification>",
                             ["subagent_notification"]),
                            ("<subagent_notification>{}</subagent_notification>", None),
                            ("<environment_context>\n<cwd>/w</cwd>\n</environment_context>",
                             ["environments.environment_context"])):
            said = message("user", note)
            if kinds:
                said["payload"]["internal_chat_message_metadata_passthrough"] = dict(content_item_kinds=kinds)
            self.write(rollout, [message("user", "Plan"), message("assistant", plan), said,
                                 message("assistant", "Done.")])
            self.assertEqual(stop(last_assistant_message="Done.")["status"], "permission", note)
        # Words of yours that say what they hold are yours.
        said = message("user", "<subagent_notification>{}</subagent_notification>")
        said["payload"]["internal_chat_message_metadata_passthrough"] = dict(content_item_kinds=["user.text"])
        self.write(rollout, [message("user", "Plan"), message("assistant", plan), said, message("assistant", "Done.")])
        self.assertEqual(stop(last_assistant_message="Done.")["status"], "ready")
        # Tags within a line are words, not a plan.
        self.write(rollout, [message("user", "Why?"), message("assistant", "It writes <proposed_plan> lines.")])
        self.assertEqual(stop(last_assistant_message="It writes lines.")["status"], "ready")
        # No rollout, one that can't be read, or no session: nothing is asked.
        for session in ("none-such", "../abc-123", None, 5):
            self.assertEqual(agent.observe(dict(hook_event_name="Stop", session_id=session), "running")["status"],
                             "ready")
        (self.home / rollout).write_text("not json\n")
        self.assertEqual(stop()["status"], "ready")
        # Nor does a line that is JSON but no entry end the hook: the plan
        # after it is still found.
        (self.home / rollout).write_text("null\n[1]\n\"text\"\n" + json.dumps(message("user", "Plan")) + "\n"
                                         + json.dumps(message("assistant", plan)) + "\n")
        self.assertEqual(stop(last_assistant_message="Here it is.")["status"], "permission")
        self.assertIn("# Plan", agent.last_message(dict(agentSession="abc-123")))
        # What Codex says to its terminal, done and then idle as after any
        # turn, leaves the task asking; that it works again ends it.
        task = dict(agent="codex", status="permission", lastEvent="Plan", runId="r",
                    request="Asks whether to implement its plan")
        for state in ("done", "idle"):
            roost.apply_program_status(task, dict(state=state), "r")
            self.assertEqual((task["status"], task["lastEvent"], task["request"]),
                             ("permission", "Plan", "Asks whether to implement its plan"))
        roost.apply_program_status(task, dict(state="working"), "r")
        self.assertEqual((task["status"], task["lastEvent"]), ("running", "Approved"))
        self.assertNotIn("request", task)

    def test_the_reply_codex_reports_is_the_latest_reply(self):
        # Codex 0.163.0's Stop carries the turn's reply, ahead of its rollout.
        agent = roost.CodexAgent()
        task = dict(agent="codex", worktree="/w", agentSession="abc-123")
        self.write(".codex/sessions/2026/08/28/rollout-2026-08-28T18-33-42-abc-123.jsonl", [
            {"type": "response_item", "payload": {"type": "message", "role": "assistant",
                                                  "content": [{"type": "output_text", "text": "from the rollout"}]}}])
        observe = lambda **payload: agent.observe(dict(payload, session_id="abc-123"), "running")
        stopped = observe(hook_event_name="Stop", last_assistant_message="  PONG\n")
        self.assertEqual(stopped["lastReply"], "PONG")
        self.assertEqual(roost.last_message(dict(task, **stopped)), "PONG")
        # A new turn, or a cleared conversation, has no reply yet: the rollout says what is newest.
        self.assertIsNone(observe(hook_event_name="UserPromptSubmit", prompt="next")["lastReply"])
        self.assertIsNone(observe(hook_event_name="SessionStart", source="clear")["lastReply"])
        self.assertEqual(roost.last_message(dict(task, lastReply=None)), "from the rollout")
        # Older Codex, or a turn with no words, reports none.
        for reply in (None, "", "  ", 5):
            self.assertNotIn("lastReply", observe(hook_event_name="Stop", last_assistant_message=reply))
        self.assertNotIn("lastReply", observe(hook_event_name="SessionStart", source="resume"))
        long = observe(hook_event_name="Stop", last_assistant_message="y" * 3000)["lastReply"]
        self.assertEqual(len(long), roost.LAST_MESSAGE_LIMIT + 1)
        self.assertEqual(roost.last_message(dict(task, lastReply=long)), "y" * 2000 + "…")

    def test_pi_reads_its_session_file(self):
        path = self.write("pi/session.jsonl", [
            {"type": "session", "id": "x"},
            {"type": "message", "message": {"role": "assistant", "content": [{"type": "text", "text": "pi says"}]}},
            {"type": "message", "message": {"role": "user", "content": "ok"}}])
        self.assertEqual(roost.last_message(dict(agent="pi", worktree="/w", agentSession=str(path))), "pi says")

    def test_each_agent_says_what_you_sent(self):
        self.assertEqual(roost.ClaudeAgent().observe(
            dict(hook_event_name="UserPromptSubmit", prompt="Next"))["lastPrompt"], "Next")
        self.assertEqual(roost.CodexAgent().observe(
            dict(hook_event_name="UserPromptSubmit", prompt="Next"))["lastPrompt"], "Next")
        self.assertEqual(roost.PiAgent().observe(dict(event="prompt", prompt="Next", source="interactive")),
                         dict(lastPrompt="Next", lastReply=None))
        self.assertEqual(roost.OpenCodeAgent().observe(
            dict(event="status", status="busy", prompt="Next"), "ready")["lastPrompt"], "Next")
        self.assertNotIn("lastPrompt", roost.ClaudeAgent().observe(dict(hook_event_name="Stop")))
        # Claude hands itself a background task's notice as a prompt; it starts
        # a turn, but you didn't send it.
        notice = roost.ClaudeAgent().observe(dict(
            hook_event_name="UserPromptSubmit",
            prompt="<task-notification>\n<task-id>b18frnbxh</task-id>\n<status>completed</status>\n"
                   "<summary>Background command \"Wait\" completed (exit code 0)</summary>\n"
                   "</task-notification>"))
        self.assertEqual(notice["status"], "running")
        self.assertNotIn("lastPrompt", notice)
        self.assertNotIn("lastPrompt", roost.PiAgent().observe(dict(event="agent_start")))
        self.assertNotIn("lastPrompt", roost.OpenCodeAgent().observe(dict(event="status", status="busy"), "ready"))
        # A task recorded before the field, as by an older helper, has none.
        self.assertIsNone(roost.later_prompt(dict(prompt="Fix it"), None))
        self.assertIsNone(roost.later_prompt(dict(prompt="Fix it"), " Fix it\n"))
        self.assertEqual(roost.later_prompt(dict(prompt=None), "Fix it"), "Fix it")
        # One that starts as the first did, beyond what the panel shows, is another.
        said = roost.later_prompt(dict(prompt="x" * 2500 + " and then a"), "x" * 2500 + " and then b")
        self.assertEqual(said, "x" * 2000 + "…")

    def test_pi_and_opencode_say_what_you_sent_and_when(self):
        store = roost.Store(str(self.home / "state"))
        for agent in ("pi", "opencode"):
            for relayed in (False, True):
                with self.subTest(agent=agent, relayed=relayed):
                    store.save(dict(id="0" * 16, agent=agent, worktree="/w", status="ready", runId="run",
                                    prompt="Fix the parser", lastEvent="Stop", updatedAt="then",
                                    programStatusRun="run" if relayed else None))
                    hook = lambda **fields: roost.update_hook(store, "0" * 16, dict(fields, session="s"), "run")
                    task = lambda: store.read("0" * 16)
                    # The task's own prompt starts it, and the panel shows it already.
                    if agent == "pi":
                        hook(event="prompt", prompt="\nFix the parser", source="interactive")
                        hook(event="agent_start")
                    else:
                        hook(event="status", status="busy", prompt="Fix the parser")
                    self.assertIsNone(task().get("lastPrompt"))
                    if not relayed:
                        self.assertEqual(task()["status"], "running")
                    # Sent while it works, as Pi's steering or a message OpenCode
                    # takes up at the next step, it changes nothing else.
                    before = task()
                    hook(event="prompt", prompt="  Now add a test\n", source="interactive")
                    self.assertEqual(task(), dict(before, lastPrompt="Now add a test", lastReply=None)
                                     if agent == "pi" else dict(before, lastPrompt="Now add a test"))
                    # A message a Pi extension sent isn't yours.
                    if agent == "pi":
                        hook(event="prompt", prompt="Context from my extension", source="extension")
                        self.assertEqual(task()["lastPrompt"], "Now add a test")
                    # A long one is shortened as the others' are.
                    hook(event="prompt", prompt="y" * 3000)
                    said = task()["lastPrompt"]
                    self.assertEqual((said[:2000], said[2000:]), ("y" * 2000, "…"))
                    # What waits on you is not undone by what you send.
                    if agent == "pi":
                        hook(event="ui_prompt_start", title="Allow bash?")
                    else:
                        hook(event="asked", permission="bash", patterns=["make"], metadata=dict(command="make"))
                    asked = task()
                    hook(event="prompt", prompt="Also the docs")
                    self.assertEqual(task(), dict(asked, lastPrompt="Also the docs")
                                     if agent == "opencode" else dict(asked, lastPrompt="Also the docs", lastReply=None))
                    # OpenCode's next turn, with no new message, as when it goes on after compacting.
                    if agent == "opencode":
                        hook(event="status", status="idle", reply="Done")
                        hook(event="status", status="busy")
                        self.assertEqual(task()["lastPrompt"], "Also the docs")

    def test_a_line_nested_too_deep_to_read_is_passed_over_by_each_reader(self):
        nested = "[" * 100000 + "\n"
        message = lambda role, said: {"type": "response_item", "payload": {
            "type": "message", "role": role,
            "content": [{"type": "input_text" if role == "user" else "output_text", "text": said}]}}
        # Codex's Stop hook reads its rollout for a plan, and the listing for its reply.
        plan = "Here it is.\n<proposed_plan>\n# Plan\n</proposed_plan>"
        self.write(".codex/sessions/2026/08/28/rollout-2026-08-28T18-33-42-abc-123.jsonl",
                   [message("user", "Plan"), message("assistant", plan)], raw=nested)
        stopped = roost.CodexAgent().observe(dict(hook_event_name="Stop", session_id="abc-123",
                                                  last_assistant_message="Here it is."), "running")
        self.assertEqual(stopped["status"], "permission")
        self.assertIn("# Plan", roost.last_message(dict(agent="codex", worktree="/w", agentSession="abc-123")))
        # Claude's transcript says what you sent, where an older helper's hook took a notice for it.
        said = lambda role, content: dict(type=role, message=dict(role=role, content=content))
        transcript = self.write("conversation.jsonl", [said("user", "Now add a test")], raw=nested)
        task = dict(agent="claude", worktree="/w", prompt="Fix it", transcript=str(transcript),
                    lastPrompt="<task-notification>\n<status>completed</status>\n</task-notification>")
        self.assertEqual(roost.ClaudeAgent().your_prompt(task, task["lastPrompt"]), "Now add a test")
        self.assertTrue(roost.put_right_prompt(task))
        self.assertEqual(task["lastPrompt"], "Now add a test")
        # Pi's session file.
        session = self.write("pi/session.jsonl", [
            {"type": "message", "message": {"role": "assistant", "content": [{"type": "text", "text": "pi says"}]}}],
            raw=nested)
        self.assertEqual(roost.last_message(dict(agent="pi", worktree="/w", agentSession=str(session))), "pi says")

    def test_a_pi_session_that_is_no_file_name_is_not_kept_nor_read(self):
        # Pi's hook says where its session is, and an agent can send a hook of its own.
        for session in (5, True, ["a"], dict(a=1), 1.5):
            with self.subTest(session=session):
                self.assertNotIn("agentSession", roost.PiAgent().observe(dict(event="agent_start", session=session)))
                # A record from an older helper may hold it: it is no reply.
                self.assertIsNone(roost.last_message(dict(agent="pi", worktree="/w", agentSession=session)))
                # Nor one for Pi to go back to.
                argv = roost.PiAgent().launch(roost.Store(str(self.home / "state")), dict(
                    id="0" * 16, command=["pi"], prompt=None, agentSession=session), True)
                self.assertNotIn("--session", argv)
        # A number would be read as a file this helper has open, and closed.
        mine, other = os.pipe()
        try:
            self.assertIsNone(roost.last_message(dict(agent="pi", worktree="/w", agentSession=mine)))
            os.fstat(mine)
        finally:
            for end in (mine, other):
                with contextlib.suppress(OSError):
                    os.close(end)

    def test_pi_keeps_only_a_session_in_the_folder_roost_gave_it(self):
        store = roost.Store(str(self.home / "state"))
        store.save(dict(id="0" * 16, agent="pi", worktree="/w", status="ready", runId="run", updatedAt="then"))
        sessions = self.home / "state/sessions" / ("0" * 16)
        (sessions / "sub").mkdir(parents=True)
        elsewhere = self.write("elsewhere.jsonl", [])
        os.mkfifo(sessions / "pipe.jsonl")
        (sessions / "link.jsonl").symlink_to(elsewhere)
        (sessions / "own.jsonl").write_text("")
        (sessions / "sub/own.jsonl").write_text("")
        (sessions / "linked.jsonl").symlink_to(sessions / "own.jsonl")
        other = self.home / "state/sessions" / ("1" * 16)
        other.mkdir()
        (other / "theirs.jsonl").write_text("")

        def kept(session):
            record = store.read("0" * 16)
            record.pop("agentSession", None)
            record.update(status="ready")
            store.save(record)
            roost.update_hook(store, "0" * 16, dict(event="agent_start", session=session), "run")
            self.assertEqual(store.read("0" * 16)["status"], "running")
            return store.read("0" * 16).get("agentSession")

        for session in (str(elsewhere), str(sessions / "pipe.jsonl"), str(sessions / "link.jsonl"), str(sessions),
                        str(sessions / "sub"), str(other / "theirs.jsonl"), str(sessions / ".." / "x.jsonl"),
                        "own.jsonl", "/dev/zero", "", "a\0b", 5):
            with self.subTest(session=session):
                self.assertIsNone(kept(session))
        # Its own, wherever in the folder, and one Pi has yet to write.
        for session in (sessions / "own.jsonl", sessions / "sub/own.jsonl", sessions / "linked.jsonl",
                        sessions / "new.jsonl"):
            with self.subTest(session=session):
                self.assertEqual(kept(str(session)), str(session))
        # One refused leaves the one before.
        roost.update_hook(store, "0" * 16, dict(event="agent_end", session=str(elsewhere)), "run")
        self.assertEqual(store.read("0" * 16)["agentSession"], str(sessions / "new.jsonl"))

    def test_missing_or_malformed_transcripts_give_none(self):
        for agent in ("claude", "codex", "pi", "opencode"):
            for session in (None, "missing", "../escape", str(self.home / "nowhere.jsonl")):
                self.assertIsNone(roost.last_message(dict(agent=agent, worktree="/w", agentSession=session)))
        self.write(".claude/projects/-w/bad.jsonl", [[], "x", {"message": "str"}, {"message": {"role": "assistant", "content": 5}}])
        self.assertIsNone(roost.last_message(dict(agent="claude", worktree="/w", agentSession="bad")))
        self.assertIsNone(roost.last_message(dict(agent="unknown", worktree="/w")))
        self.assertIsNone(roost.last_message(dict(agent="claude")))


class ProgramStatus(unittest.TestCase):
    def filter(self):
        self.replies, self.reports = [], []
        return roost.ProgramStatusFilter(self.replies.append, self.reports.append)

    def test_reports_and_the_probe_leave_the_output_however_it_is_split(self):
        blocked = (b"\x1b]7501;state=blocked:kind=permission:app=claude-code:msg="
                   + base64.b64encode(b"Bash command") + b"\x1b\\")
        output = (b"before\x1b]7501;?\x1b\\\x1b[c\x1b]0;title\x07" + blocked
                  + b"\x1b]7501;state=done\x07after\x1b")
        for size in range(1, len(output) + 1):
            statuses = self.filter()
            shown = b"".join(statuses.feed(output[i:i + size]) for i in range(0, len(output), size))
            self.assertEqual(shown + statuses.flush(everything=True), b"before\x1b[c\x1b]0;title\x07after\x1b")
            self.assertEqual(self.replies, [roost.PROGRAM_STATUS_REPLY])
            self.assertEqual([(r["state"], r.get("kind"), r.get("msg")) for r in self.reports],
                             [("blocked", "permission", "Bash command"), ("done", None, None)])

    def test_what_is_not_a_report_passes_on_as_it_is(self):
        statuses = self.filter()
        # One longer than the protocol allows is not read.
        huge = b"\x1b]7501;state=done:msg=" + base64.b64encode(b"x" * 3100) + b"\x1b\\"
        self.assertGreater(len(huge), roost.PROGRAM_STATUS_LIMIT)
        self.assertEqual(statuses.feed(huge), b"")
        cut = b"\x1b]7501;state=working\x1b[31mred"
        self.assertEqual(statuses.feed(cut) + statuses.flush(everything=True), cut)
        # An ESC at the end waits a moment for what may follow; a sequence
        # under way waits for its end.
        self.assertEqual(statuses.feed(b"text\x1b"), b"text")
        self.assertTrue(statuses.waiting)
        self.assertEqual(statuses.flush(), b"\x1b")
        self.assertEqual(statuses.feed(b"\x1b]7501;state=wo"), b"")
        self.assertFalse(statuses.waiting)
        self.assertEqual(statuses.flush(), b"")
        # One that never ends within the protocol's limit is not one.
        endless = b"\x1b]7501;state=wo" + b"x" * roost.PROGRAM_STATUS_LIMIT
        self.assertEqual(statuses.feed(b"x" * roost.PROGRAM_STATUS_LIMIT), endless)
        self.assertEqual(self.reports, [])

    def test_recording_starts_no_thread_before_the_first_report(self):
        # The agent's process starts from the runner's before any report;
        # its terminal is set up between fork and exec, unsafe with threads.
        with tempfile.TemporaryDirectory() as root:
            before = threading.active_count()
            report, finish = roost.program_status_recorder(roost.Store(root), "0" * 16, "run")
            self.assertEqual(threading.active_count(), before)
            finish()
            report(dict(state="idle"))
            self.assertEqual(threading.active_count(), before + 1)
            finish()
            self.assertEqual(threading.active_count(), before)

    def test_keys_typed_before_the_relay_starts_reach_the_agent(self):
        pane, terminal = os.openpty()
        os.write(pane, b"typed early\r")
        relay = ("import importlib.util, os, sys\n"
                 "spec = importlib.util.spec_from_file_location('roost_remote', sys.argv[1])\n"
                 "roost = importlib.util.module_from_spec(spec)\n"
                 "spec.loader.exec_module(roost)\n"
                 "sys.exit(roost.relay([sys.executable, '-c', 'print(\"GOT \" + input())'], '.',"
                 " dict(os.environ), lambda fields: None))\n")
        try:
            done = subprocess.run([sys.executable, "-c", relay, str(SOURCE)], stdin=terminal, stdout=terminal,
                                  stderr=terminal, timeout=10)
            self.assertEqual(done.returncode, 0)
            shown = b""
            while select.select([pane], [], [], 0.2)[0]:
                shown += os.read(pane, 65536)
            self.assertIn(b"GOT typed early", shown)
        finally:
            os.close(pane)
            os.close(terminal)

    def test_the_relay_ends_with_its_agent_whatever_it_left_writing(self):
        pane, terminal = os.openpty()
        # A command left running in the background, which outlives the
        # agent's hangup, as with nohup, and writes until its terminal goes.
        writer = ("import signal, sys\nsignal.signal(signal.SIGHUP, signal.SIG_IGN)\n"
                  "while True:\n    sys.stdout.write('x' * 100 + '\\n')\n    sys.stdout.flush()\n")
        # The agent ends once the command ignores the hangup its end sends.
        agent = "import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', %r]); time.sleep(1)" % writer
        relay = ("import importlib.util, os, sys\n"
                 "spec = importlib.util.spec_from_file_location('roost_remote', sys.argv[1])\n"
                 "roost = importlib.util.module_from_spec(spec)\n"
                 "spec.loader.exec_module(roost)\n"
                 "sys.exit(roost.relay([sys.executable, '-c', sys.argv[2]], '.', dict(os.environ),"
                 " lambda fields: None))\n")
        process = subprocess.Popen([sys.executable, "-c", relay, str(SOURCE), agent],
                                   stdin=terminal, stdout=terminal, stderr=terminal)
        try:
            deadline = time.monotonic() + 10
            while process.poll() is None and time.monotonic() < deadline:
                if select.select([pane], [], [], 0.1)[0]:
                    os.read(pane, 65536)
            self.assertEqual(process.poll(), 0)
        finally:
            if process.poll() is None:
                process.kill()
            os.close(pane)
            os.close(terminal)

    def test_reading_a_report(self):
        parse = roost.parse_program_status
        self.assertIsNone(parse(b"state=sleeping"))
        self.assertIsNone(parse(b"kind=permission"))
        self.assertIsNone(parse("state=done:msg=é".encode()))
        self.assertEqual(parse(b"state=idle:state=done:junk"), dict(state="done"))
        msg = base64.b64encode("Run\n\x1b[2Jrm ‮-rf now".encode()).decode()
        self.assertEqual(parse(("state=blocked:msg=" + msg).encode())["msg"], "Run [2Jrm -rf now")
        self.assertEqual(parse(b"state=done:msg=not*base64"), dict(state="done"))

    def apply(self, task, state, **fields):
        roost.apply_program_status(task, dict(state=state, **fields), "run")
        return {key: task.get(key) for key in ("status", "lastEvent", "request", "activity", "error")}

    def test_the_agents_word_on_whether_it_works_waits_or_is_done(self):
        task = dict(status="starting", runId="run")
        self.assertEqual(self.apply(task, "idle")["lastEvent"], "SessionStart")
        self.assertEqual(task["programStatusRun"], "run")
        self.assertEqual(self.apply(task, "working", msg="Thinking"),
                         dict(status="running", lastEvent="Working", request=None, activity="Thinking", error=None))
        self.assertEqual(self.apply(task, "blocked", kind="permission", msg="Bash command"),
                         dict(status="permission", lastEvent="Blocked", request="Bash command", activity=None,
                              error=None))
        self.assertEqual(self.apply(task, "working")["lastEvent"], "Approved")
        self.assertIsNone(task.get("request"))
        self.assertEqual(self.apply(task, "idle")["lastEvent"], "Interrupt")
        self.apply(task, "working")
        self.apply(task, "blocked", kind="question")
        self.assertEqual(self.apply(task, "idle")["lastEvent"], "Interrupt")
        # A dialog while it rests, as at its start or one you open, ends no turn.
        for rest, after in (("starting", "idle"), ("ready", "done"), ("ready", "idle")):
            task = dict(status=rest, runId="run")
            self.assertEqual(self.apply(task, "blocked", kind="auth")["status"], "permission")
            self.assertEqual(self.apply(task, after), dict(status="ready", lastEvent="Idle", request=None,
                                                         activity=None, error=None))
        task = dict(status="starting", runId="run")
        self.apply(task, "working")
        self.assertEqual(self.apply(task, "done")["lastEvent"], "Stop")
        self.assertEqual(self.apply(task, "error", msg="Rate limited"),
                         dict(status="failed", lastEvent="Error", request=None, activity=None,
                              error="Its turn ended on an error: Rate limited"))
        self.assertIsNone(self.apply(task, "working")["error"])

    def test_what_hooks_know_better_is_kept(self):
        # A hook names the tool just before the agent says it waits.
        task = dict(status="running", request="Asks to run make", requestCommand="make")
        self.apply(task, "working", msg="Thinking")
        self.assertEqual(self.apply(task, "blocked", kind="permission", msg="Bash command")["request"],
                         "Asks to run make")
        self.assertEqual(self.apply(dict(status="running"), "blocked", kind="question")["request"],
                         "Asks you a question")
        # The agent's own words give way to its next request, and to a hook's.
        with tempfile.TemporaryDirectory() as root:
            store = roost.Store(root)
            task = dict(id="0" * 16, agent="claude", worktree="/w", status="running", runId="run",
                        programStatusRun="run")
            self.assertEqual(self.apply(task, "blocked", kind="permission", msg="approve Bash: ls")["request"],
                             "approve Bash: ls")
            self.assertEqual(self.apply(task, "blocked", kind="permission", msg="approve Bash: make")["request"],
                             "approve Bash: make")
            store.save(task)
            roost.update_hook(store, task["id"], dict(hook_event_name="PermissionRequest", tool_name="Bash",
                                                      tool_input=dict(command="make")), "run")
            task = store.read(task["id"])
            self.assertEqual((task["status"], task["request"]), ("permission", "Asks to run make"))
            self.assertEqual(self.apply(task, "blocked", kind="permission", msg="approve Bash: make")["request"],
                             "Asks to run make")
            self.assertNotIn("requestFrom", roost.outgoing(task))
        self.assertEqual(self.apply(dict(status="background"), "done")["status"], "background")
        # Each report replaces the last: a step's description goes with it.
        task = dict(status="running")
        self.assertEqual(self.apply(task, "working", msg="Reading notes.py")["activity"], "Reading notes.py")
        self.assertEqual(task["activityFrom"], "report")
        self.assertIsNone(self.apply(task, "working")["activity"])
        self.assertNotIn("activityFrom", task)
        # Not the tool a hook named, which a report with nothing to say
        # knows no better than, while the agent works on.
        self.assertEqual(self.apply(dict(status="running", activity="Editing notes.py"), "working")["activity"],
                         "Editing notes.py")
        self.assertIsNone(self.apply(dict(status="running", activity="Editing notes.py"), "idle")["activity"])
        self.assertFalse(roost.apply_program_status(dict(status="running", programStatusRun="run"),
                                                    dict(state="blocked", id="subagent"), "run"))
        beside = roost.beside_program_status
        hook = dict(status="running", updatedAt="t", lastEvent="PreToolUse", error=None, agentSession="s")
        self.assertEqual(beside(hook, "permission"), dict(agentSession="s"))
        self.assertEqual(beside(dict(hook, status="background"), "ready")["status"], "background")
        self.assertEqual(beside(dict(hook, status="failed"), "running")["status"], "failed")
        # One that doesn't wait for its hooks may send one late, as Pi.
        self.assertEqual(beside(dict(hook, status="background"), "permission", True, False), dict(agentSession="s"))

    def test_clearing_a_conversation_stops_no_turn(self):
        # As claude-relayed-2.1.310.jsonl has it, as the helper reads it.
        with tempfile.TemporaryDirectory() as root:
            store = roost.Store(root)
            store.save(dict(id="0" * 16, agent="claude", worktree="/w", status="ready", runId="run",
                            programStatusRun="run", lastEvent="Stop", updatedAt=roost.now()))

            def hook(**payload):
                roost.update_hook(store, "0" * 16, payload, "run")
                return store.read("0" * 16)

            def report(state, **fields):
                task = store.read("0" * 16)
                self.apply(task, state, **fields)
                store.save(task)
                return task

            # What the last conversation asked goes with it, whatever its
            # reports, which may never count.
            hook(hook_event_name="PermissionRequest", tool_name="Bash", tool_input=dict(command="make"))
            self.assertEqual(store.read("0" * 16)["request"], "Asks to run make")
            task = hook(hook_event_name="SessionStart", source="clear")
            self.assertFalse({"request", "requestCommand", "requestCall"} & set(task))
            report("working", receivedAt=time.time() + 1)
            hook(hook_event_name="SessionEnd", reason="clear")
            report("idle", receivedAt=time.time() + 1)
            task = hook(hook_event_name="SessionStart", source="clear", session_id="next")
            self.assertEqual((task["status"], task["lastEvent"], task["agentSession"]), ("ready", "SessionStart", "next"))
            self.assertTrue(roost.seen_since_last_event(task))
            # Its reports may wait for the registry, and land after the hook.
            said = time.time() - 1
            hook(hook_event_name="SessionStart", source="clear")
            report("working", receivedAt=said)
            task = report("idle", receivedAt=said)
            self.assertEqual((task["status"], task["lastEvent"]), ("ready", "SessionStart"))
            # What it says after that counts, and Esc still reads as Esc.
            self.assertEqual(report("working", receivedAt=time.time() + 1)["status"], "running")
            # Another start says no more than its reports do.
            for source in ("startup", "resume"):
                self.assertEqual(hook(hook_event_name="SessionStart", source=source)["status"], "running")
            self.assertEqual(report("idle", receivedAt=time.time() + 1)["lastEvent"], "Interrupt")

    def test_codex_works_and_idles_between_turns_its_hooks_mark(self):
        # As Codex 0.163.0 reported in a live run: no done, and work at
        # startup, before any prompt.
        task = dict(status="starting", agent="codex", runId="run")
        for state in ("idle", "working", "idle"):
            self.apply(task, state)
        self.assertEqual((task["status"], task["lastEvent"]), ("ready", "SessionStart"))
        # Its hooks start and end a turn; the reports between change nothing.
        with tempfile.TemporaryDirectory() as root:
            store = roost.Store(root)
            task.update(id="0" * 16, worktree="/w")
            store.save(task)

            def hook(event, **fields):
                roost.update_hook(store, task["id"], dict(hook_event_name=event, **fields), "run")
                return store.read(task["id"])

            def report(state):
                task = store.read("0" * 16)
                self.apply(task, state)
                store.save(task)
                return task

            report("working")
            self.assertEqual(hook("UserPromptSubmit")["status"], "running")
            self.assertEqual((hook("Stop")["status"], report("idle")["lastEvent"]), ("ready", "Stop"))
            hook("UserPromptSubmit")
            self.assertEqual(hook("Interrupt")["lastEvent"], "Interrupt")
            self.assertEqual(report("idle")["lastEvent"], "Interrupt")
            # An approval shows at once; another tool's end, while it asks, doesn't.
            hook("UserPromptSubmit")
            self.assertEqual(hook("PermissionRequest", tool_name="Bash", tool_input=dict(command="make"))["request"],
                             "Asks to run make")
            self.assertEqual(report("blocked")["request"], "Asks to run make")
            self.assertEqual(hook("PostToolUse", tool_name="Bash")["status"], "permission")
            self.assertEqual(report("working")["lastEvent"], "Approved")
            # Work after its turn, as on a command it left running, is not a turn.
            hook("Stop")
            self.assertEqual(report("working")["status"], "ready")
            # A turn that ended without its hooks, as on a failed request.
            hook("UserPromptSubmit")
            self.assertEqual(report("idle")["lastEvent"], "Idle")

    def test_a_claude_report_older_than_the_hook_that_ended_its_turn_is_left_out(self):
        """A relayed Claude reports it works, then its turn ends on an API
        error, or with work left in the background, whose hook takes the
        lock first. The report, recorded only then, is older news, and the
        hook's word stands. AgentStatus.StaleReport.cfg found it."""
        stop_failure = dict(hook_event_name="StopFailure", error="overloaded")
        background = dict(hook_event_name="Stop", background_tasks=[dict(id="b1")])
        # Last, with the status its reports of this turn have yet to replace:
        # the last turn's end, or a request you answered.
        for event, before, status in ((stop_failure, "running", "failed"), (background, "running", "background"),
                                      (background, "background", "background"), (background, "failed", "background"),
                                      (background, "permission", "background")):
            with self.subTest(status=status, before=before), tempfile.TemporaryDirectory() as root:
                store = roost.Store(root)
                store.save(dict(id="0" * 16, agent="claude", worktree="/w", status=before, runId="run",
                                programStatusRun="run"))
                said = time.time() - 1
                roost.update_hook(store, "0" * 16, event, "run")
                task = store.read("0" * 16)
                self.assertEqual(task["status"], status)
                error = task.get("error")
                roost.apply_program_status(task, dict(state="working", receivedAt=said), "run")
                roost.apply_program_status(task, dict(state="done", receivedAt=time.time()), "run")
                self.assertEqual((task["status"], task.get("error")), (status, error))
                # Its next turn, read after that hook, is news.
                roost.apply_program_status(task, dict(state="working", receivedAt=time.time() + 1), "run")
                self.assertEqual(task["status"], "running")

    def test_each_hook_event_moves_event_at_beside_reports(self):
        """A relayed agent's tool events leave its status, and `updatedAt`,
        to its reports, but say when it last did something: Emacs calls
        an agent quiet by how long it has gone without one."""
        for relayed in (False, True):
            with self.subTest(relayed=relayed), tempfile.TemporaryDirectory() as root:
                store = roost.Store(root)
                store.save(dict(id="0" * 16, agent="claude", worktree="/w", status="running", runId="run",
                                updatedAt="2026-01-01T00:00:00+00:00",
                                programStatusRun="run" if relayed else None))
                roost.update_hook(store, "0" * 16, dict(hook_event_name="PreToolUse", tool_name="Bash",
                                                        tool_input=dict(command="make test")), "run")
                task = store.read("0" * 16)
                self.assertEqual(task["status"], "running")
                self.assertEqual(task["updatedAt"] == "2026-01-01T00:00:00+00:00", relayed)
                self.assertGreater(task["eventAt"], "2026-12")
                # Another within the minute changes nothing: Emacs needs no finer.
                roost.update_hook(store, "0" * 16, dict(hook_event_name="PostToolUse", tool_name="Bash"), "run")
                self.assertEqual(store.read("0" * 16)["eventAt"], task["eventAt"])
                # Another's event, which isn't the task's own run, moves nothing.
                roost.update_hook(store, "0" * 16, dict(hook_event_name="PostToolUse", tool_name="Bash"), "old")
                self.assertEqual(store.read("0" * 16)["eventAt"], task["eventAt"])

    def test_an_event_that_changes_nothing_is_one_while_the_agent_works(self):
        """A tool that failed, or a subagent's end, records nothing of the
        task, but the agent is no less busy for it."""
        for event in ("PostToolUseFailure", "SubagentStop"):
            for status, moves in (("running", True), ("ready", False)):
                with self.subTest(event=event, status=status), tempfile.TemporaryDirectory() as root:
                    store = roost.Store(root)
                    store.save(dict(id="0" * 16, agent="claude", worktree="/w", status=status, runId="run",
                                    updatedAt="2026-01-01T00:00:00+00:00"))
                    roost.update_hook(store, "0" * 16, dict(hook_event_name=event, tool_name="Bash"), "run")
                    task = store.read("0" * 16)
                    self.assertEqual((task["status"], task["updatedAt"]), (status, "2026-01-01T00:00:00+00:00"))
                    self.assertEqual("eventAt" in task, moves)

    def test_each_task_replied_with_says_when_by_its_hosts_clock(self):
        task, other = roost.outgoing([dict(id="0" * 16, status="ready"), dict(id="1" * 16, status="running")])
        self.assertEqual(task["repliedAt"], other["repliedAt"])
        self.assertGreater(task["repliedAt"], "2026-12")
        self.assertNotIn("repliedAt", roost.outgoing(dict(created=True)))

    def test_a_codex_report_older_than_its_last_hook_is_left_out(self):
        # The relay reads reports at once but records them once the registry
        # is free; Codex's hooks record theirs before it goes on.
        with tempfile.TemporaryDirectory() as root:
            store = roost.Store(root)
            store.save(dict(id="0" * 16, agent="codex", worktree="/w", status="ready", runId="run",
                            programStatusRun="run"))
            said = time.time()
            roost.update_hook(store, "0" * 16, dict(hook_event_name="UserPromptSubmit"), "run")
            task = store.read("0" * 16)
            # The last turn's end and this one's start, recorded only now.
            for state in ("idle", "working"):
                roost.apply_program_status(task, dict(state=state, receivedAt=said), "run")
            self.assertEqual(task["status"], "running")
            roost.apply_program_status(task, dict(state="idle", receivedAt=time.time()), "run")
            self.assertEqual((task["status"], task["lastEvent"]), ("ready", "Idle"))
            self.assertNotIn("hookAt", roost.outgoing(dict(task)))
        # The recorder notes when each report was read.
        with tempfile.TemporaryDirectory() as root:
            store = roost.Store(root)
            store.save(dict(id="0" * 16, agent="codex", worktree="/w", status="running", runId="run",
                            hookAt=time.time() + 60))
            report, finish = roost.program_status_recorder(store, "0" * 16, "run")
            report(dict(state="idle"))
            finish()
            self.assertEqual(store.read("0" * 16)["status"], "running")

    def test_a_claude_that_reports_its_work_before_its_session_start_hook_reads_running(self):
        # Claude Code 2.1.303, relayed, started on a task's prompt, reports
        # idle, then working, and only then runs its SessionStart and
        # UserPromptSubmit hooks (test/captures/claude-relayed-2.1.303.jsonl).
        # The recorder waits for the registry, as behind a listing, so the
        # first hook lands before either report is recorded.
        with tempfile.TemporaryDirectory() as root:
            store = roost.Store(root)
            store.save(dict(id="0" * 16, agent="claude", worktree="/w", status="starting", runId="run",
                            programStatus=True))
            said = time.time() - 0.1
            roost.update_hook(store, "0" * 16, dict(hook_event_name="SessionStart", source="startup"), "run")
            with store.locked():
                task = store.read("0" * 16)
                for state in ("idle", "working"):
                    roost.apply_program_status(task, dict(state=state, receivedAt=said), "run")
                store.save(task)
            roost.update_hook(store, "0" * 16, dict(hook_event_name="UserPromptSubmit", prompt="go"), "run")
            # It works on the prompt, and says nothing more until its turn ends.
            self.assertEqual(store.read("0" * 16)["status"], "running")

    def test_codex_sessions_outside_the_worktree_are_not_the_tasks(self):
        # With memories on, Codex runs its memory agent as a session of its
        # own in the same process, and Roost's hooks report it too.
        with tempfile.TemporaryDirectory() as root:
            store = roost.Store(root)
            worktree = Path(root) / "w"
            (worktree / "sub").mkdir(parents=True)
            store.save(dict(id="0" * 16, agent="codex", worktree=str(worktree), status="starting", runId="run"))
            hook = lambda event, session, cwd: roost.update_hook(
                store, "0" * 16, dict(hook_event_name=event, session_id=session, cwd=str(cwd)), "run")
            hook("SessionStart", "task", worktree)
            hook("UserPromptSubmit", "task", worktree)
            memories = Path(root) / "home/.codex/memories"
            for event in ("SessionStart", "UserPromptSubmit", "Stop"):
                hook(event, "memory", memories)
            task = store.read("0" * 16)
            self.assertEqual((task["status"], task["agentSession"]), ("running", "task"))
            # Its own subagents, in a folder of the worktree, are the task's.
            hook("Stop", "task", worktree / "sub")
            self.assertEqual(store.read("0" * 16)["status"], "ready")
            # A new conversation in the worktree, as with /new, is the task's.
            hook("SessionStart", "next", worktree)
            self.assertEqual(store.read("0" * 16)["agentSession"], "next")

    def test_pi_dialogs_wait_on_you(self):
        pi = roost.PiAgent()
        asks = pi.observe(dict(event="ui_prompt_start", title="Allow\x1b[2J\n bash?‮"), "running")
        self.assertEqual((asks["status"], asks["request"]), ("permission", "Allow [2J bash?"))
        self.assertNotIn("request", pi.observe(dict(event="ui_prompt_start"), "background"))
        self.assertEqual(pi.observe(dict(event="ui_prompt_start", title="Trust?"), "starting")["status"],
                         "permission")
        self.assertEqual(pi.observe(dict(event="ui_prompt_end", idle=False), "permission")["status"], "running")
        self.assertEqual(pi.observe(dict(event="ui_prompt_end", idle=True), "permission")["status"], "ready")
        # Its context can't say, after a session switch.
        self.assertEqual(pi.observe(dict(event="ui_prompt_end"), "permission")["status"], "running")
        self.assertIsNone(pi.observe(dict(event="ui_prompt_end", idle=True), "ready"))
        stopped = pi.observe(dict(event="agent_settled", aborted=True), "ready")
        self.assertEqual((stopped["status"], stopped["lastEvent"]), ("ready", "Interrupt"))
        self.assertIsNone(pi.observe(dict(event="agent_settled", aborted=False), "ready"))

    def test_opencode_requests_read_as_roosts(self):
        agent = roost.OpenCodeAgent()
        ask = lambda **fields: agent.observe(dict(event="asked", session="ses_a", **fields), "running")["request"]
        self.assertEqual(ask(permission="bash", patterns=["make *"], metadata=dict(command="make deploy")),
                         "Asks to run make deploy")
        self.assertEqual(ask(permission="bash", patterns=["make *"], metadata={}), "Asks to run make *")
        self.assertEqual(ask(permission="edit", patterns=["a.py"], metadata=dict(filepath="/w/a.py")),
                         "Asks to edit a.py")
        self.assertEqual(ask(permission="webfetch", patterns=["https://x"], metadata=dict(url="https://x")),
                         "Asks to fetch https://x")
        self.assertEqual(ask(permission="external_directory", patterns=["/etc/*"]),
                         "Asks to use external directory for /etc/*")
        self.assertEqual(ask(questions=[dict(question="Which?"), dict(question="And?")]), "Asks: Which? (and 1 more)")
        self.assertEqual(ask(), "Asks to use a tool")
        # Between turns it holds up no turn.
        self.assertEqual(agent.observe(dict(event="asked", questions=[]), "ready")["lastEvent"], "Dialog")
        self.assertEqual(agent.observe(dict(event="replied"), "permission")["status"], "running")
        self.assertIsNone(agent.observe(dict(event="replied"), "ready"))
        self.assertIsNone(agent.observe(dict(event="unknown")))
        retry = agent.observe(dict(event="status", status="retry", session="ses_a"), "running")
        self.assertEqual((retry["status"], retry["agentSession"]), ("running", "ses_a"))
        self.assertNotIn("lastReply", retry)
        self.assertIsNone(agent.observe(dict(event="status", status="busy"), "ready")["lastReply"])

    def test_opencode_loads_its_observer_beside_the_users_inline_config(self):
        with tempfile.TemporaryDirectory() as root:
            store = roost.Store(root)
            agent = roost.OpenCodeAgent()
            task = dict(id="0" * 16)
            plugin = agent.plugin(store).as_uri()
            config = lambda env: json.loads(agent.environment(store, task, env)["OPENCODE_CONFIG_CONTENT"])
            self.assertEqual(config({})["plugin"], [plugin])
            mine = config(dict(OPENCODE_CONFIG_CONTENT='{"model": "m", "plugin": ["theirs"]}'))
            self.assertEqual((mine["model"], mine["plugin"]), ("m", ["theirs", plugin]))
            for bad in ("{", "[]", '"x"'):
                with self.assertRaises(roost.RoostError):
                    agent.environment(store, task, dict(OPENCODE_CONFIG_CONTENT=bad))
            # OPENCODE_PURE leaves plugins out, as --pure does.
            for pure in ("1", "true", "TRUE"):
                with self.assertRaises(roost.RoostError):
                    agent.environment(store, task, dict(OPENCODE_PURE=pure))
            self.assertIn("OPENCODE_CONFIG_CONTENT", agent.environment(store, task, dict(OPENCODE_PURE="0")))
            # The OpenCode Roost starts is a new one to report, even from another's shell.
            self.assertEqual(agent.environment(store, task, dict(ROOST_OPENCODE_OBSERVER="42"))["ROOST_OPENCODE_OBSERVER"], "")

    def test_opencode_reads_its_tasks_attachments_without_asking(self):
        with tempfile.TemporaryDirectory() as root:
            store = roost.Store(root)
            agent = roost.OpenCodeAgent()
            task = dict(id="1234567890abcdef")
            env = agent.environment(store, task, {})
            folder = str(store.attachments(task["id"])) + "/*"
            self.assertEqual(env["ROOST_OPENCODE_ATTACHMENTS"], folder)
            # The plugin gives the rule once your config is merged; the inline
            # config Roost writes leaves your permissions alone.
            self.assertEqual(set(json.loads(env["OPENCODE_CONFIG_CONTENT"])), {"plugin"})

    @unittest.skipUnless(shutil.which("node"), "needs Node")
    def test_opencode_plugin_allows_roosts_tools_after_your_rules(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            plugin = roost.OpenCodeAgent().plugin(roost.Store(str(root / "state")))
            configs = [
                {},
                # Everything asks, and a rule of yours for one of Roost's tools.
                dict(permission="ask", agent=dict(build=dict(permission="ask"),
                                                  plan=dict(permission=dict(roost_propose_task="deny", bash="ask")))),
            ]
            driver = root / "driver.mjs"
            driver.write_text(
                "const { RoostObserver } = await import(%s);\n"
                "const hooks = await RoostObserver({});\n"
                "const configs = %s;\n"
                "for (const config of configs) await hooks.config(config);\n"
                "console.log(JSON.stringify(configs));\n"
                % (json.dumps(plugin.as_uri()), json.dumps(configs)))
            env = dict(os.environ, ROOST_PYTHON=sys.executable, ROOST_HELPER="/dev/null",
                       ROOST_OPENCODE_TOOLS="roost_propose_task,roost_show_image")
            for name in ("ROOST_OPENCODE_OBSERVER", "ROOST_OPENCODE_ATTACHMENTS"):
                env.pop(name, None)
            done = subprocess.run(["node", str(driver)], env=env, check=True, timeout=30,
                                  capture_output=True, text=True)
            empty, yours = json.loads(done.stdout.splitlines()[-1])
            allowed = dict(roost_propose_task={"*": "allow"}, roost_show_image={"*": "allow"})
            # Roost's tools alone, for each of OpenCode's agents: no folder, no rule for one.
            self.assertEqual(empty["agent"], {name: dict(permission=allowed)
                                              for name in ("build", "plan", "general", "explore")})
            # The rest asks as you set it, and Roost's rule comes last.
            self.assertEqual(yours["permission"], "ask")
            self.assertEqual(list(yours["agent"]["build"]["permission"].items()),
                             [("*", "ask")] + list(allowed.items()))
            self.assertEqual(list(yours["agent"]["plan"]["permission"].items()),
                             [("bash", "ask")] + list(allowed.items()))

    @unittest.skipUnless(shutil.which("node"), "needs Node")
    def test_opencode_plugin_allows_attachments_after_your_rules(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            plugin = roost.OpenCodeAgent().plugin(roost.Store(str(root / "state")))
            folder = "/state/attachments/1234567890abcdef/*"
            configs = [
                # Nothing set: each of OpenCode's agents allows the folder.
                {},
                # A word for outside folders, and one for everything, stay
                # theirs: the rule follows them, and leaves other rules be.
                dict(permission=dict(external_directory="deny"),
                     agent=dict(build=dict(model="m", permission=dict(external_directory="deny", bash="ask")),
                                plan=dict(permission="allow"),
                                # After an outside folder's word, a word for everything decides.
                                general=dict(permission={"external_directory": "ask", "*": "deny", "read": "allow"}),
                                explore=dict(permission=dict(external_directory={"/x/*": "allow", folder: "deny"})),
                                mine=dict(permission={"*": {"/y/*": "deny"}})))]
            driver = root / "driver.mjs"
            driver.write_text(
                "const { RoostObserver } = await import(%s);\n"
                "const hooks = await RoostObserver({});\n"
                "const configs = %s;\n"
                "for (const config of configs) await hooks.config(config);\n"
                "console.log(JSON.stringify(configs));\n"
                % (json.dumps(plugin.as_uri()), json.dumps(configs)))
            env = dict(os.environ, ROOST_PYTHON=sys.executable, ROOST_HELPER="/dev/null",
                       ROOST_OPENCODE_ATTACHMENTS=folder)
            # As a task of OpenCode's would hand them down, were the tests run in one.
            for name in ("ROOST_OPENCODE_OBSERVER", "ROOST_OPENCODE_TOOLS"):
                env.pop(name, None)
            done = subprocess.run(["node", str(driver)], env=env, check=True, timeout=30,
                                  capture_output=True, text=True)
            empty, yours = json.loads(done.stdout.splitlines()[-1])
            self.assertEqual(empty["agent"], {name: dict(permission=dict(external_directory={folder: "allow"}))
                                              for name in ("build", "plan", "general", "explore")})
            agents = yours["agent"]
            self.assertEqual(yours["permission"], dict(external_directory="deny"))
            self.assertEqual(agents["build"], dict(model="m", permission=dict(
                bash="ask", external_directory={"*": "deny", folder: "allow"})))
            self.assertEqual(agents["plan"]["permission"],
                             {"*": "allow", "external_directory": {"*": "allow", folder: "allow"}})
            self.assertEqual(list(agents["general"]["permission"].items()),
                             [("*", "deny"), ("read", "allow"), ("external_directory", {"*": "deny", folder: "allow"})])
            self.assertEqual(list(agents["explore"]["permission"]["external_directory"].items()),
                             [("/x/*", "allow"), (folder, "allow")])
            self.assertEqual(agents["mine"]["permission"],
                             {"*": {"/y/*": "deny"}, "external_directory": {"/y/*": "deny", folder: "allow"}})
            # Without a folder, as for an OpenCode Roost didn't start, nothing changes.
            env.pop("ROOST_OPENCODE_ATTACHMENTS")
            done = subprocess.run(["node", str(driver)], env=env, check=True, timeout=30,
                                  capture_output=True, text=True)
            self.assertEqual(json.loads(done.stdout.splitlines()[-1]), configs)

    def test_a_pi_dialog_at_startup_ends_no_turn(self):
        # It can open before Pi's first report, while its hooks still set
        # its status, and close once the relay does.
        with tempfile.TemporaryDirectory() as root:
            store = roost.Store(root)
            store.save(dict(id="0" * 16, agent="pi", worktree="/w", status="starting", runId="run"))
            roost.update_hook(store, "0" * 16, dict(event="ui_prompt_start", title="Trust this project?"), "run")
            for event, state in ((None, "blocked"), (dict(event="ui_prompt_end", idle=True), None),
                                 (None, "idle")):
                if event:
                    roost.update_hook(store, "0" * 16, event, "run")
                else:
                    task = store.read("0" * 16)
                    roost.apply_program_status(task, dict(state=state, kind="permission"), "run")
                    store.save(task)
            task = store.read("0" * 16)
            self.assertEqual((task["status"], task["lastEvent"]), ("ready", "Idle"))
            self.assertNotIn("request", task)

    @unittest.skipUnless(shutil.which("node"), "needs Node")
    def test_pi_reports_reach_the_helper_in_order(self):
        # Pi doesn't wait for its dialogs' handlers before its next event.
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            store = roost.Store(str(root / "state"))
            roost.PiAgent().launch(store, dict(id="0" * 16, command=["pi"], prompt=None), False)
            extension = next(store.root.glob("pi-observer-*.mjs"))
            log = root / "log"
            helper = root / "helper.py"
            helper.write_text("import json, sys, time\n"
                              "event = json.load(sys.stdin)\n"
                              "time.sleep(0.3 if event.get('title') == 'First' else 0)\n"
                              "open(%r, 'a').write(json.dumps(event) + '\\n')\n" % str(log))
            driver = root / "driver.mjs"
            driver.write_text(
                "const { default: observe } = await import(%s);\n"
                "const handlers = {};\n"
                "observe({ on: (name, handler) => { handlers[name] = handler; } });\n"
                "const ctx = { sessionManager: { getSessionFile: () => 's' }, isIdle: () => false };\n"
                "const done = [handlers.ui_prompt_start({ title: 'First' }, ctx),\n"
                "              handlers.ui_prompt_end({}, ctx),\n"
                "              handlers.ui_prompt_start({ title: 'Second' }, ctx)];\n"
                "await Promise.all(done);\n" % json.dumps(extension.as_uri()))
            env = dict(os.environ, ROOST_PYTHON=sys.executable, ROOST_HELPER=str(helper))
            subprocess.run(["node", str(driver)], env=env, check=True, timeout=30)
            events = [json.loads(line) for line in log.read_text().splitlines()]
            self.assertEqual([(e["event"], e.get("title")) for e in events],
                             [("ui_prompt_start", "First"), ("ui_prompt_end", None), ("ui_prompt_start", "Second")])
            self.assertEqual(events[1]["idle"], False)

    @unittest.skipUnless(shutil.which("node"), "needs Node")
    def test_pi_reports_what_you_send_without_holding_it_up(self):
        # Pi waits for an input handler before it goes on with your message.
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            store = roost.Store(str(root / "state"))
            roost.PiAgent().launch(store, dict(id="0" * 16, command=["pi"], prompt=None), False)
            extension = next(store.root.glob("pi-observer-*.mjs"))
            log = root / "log"
            helper = root / "helper.py"
            helper.write_text("import json, sys, time\n"
                              "event = json.load(sys.stdin)\n"
                              "time.sleep(0.3 if event['event'] == 'prompt' else 0)\n"
                              "open(%r, 'a').write(json.dumps(event) + '\\n')\n" % str(log))
            driver = root / "driver.mjs"
            driver.write_text(
                "const { default: observe } = await import(%s);\n"
                "const handlers = {};\n"
                "observe({ on: (name, handler) => { handlers[name] = handler; } });\n"
                "const ctx = { sessionManager: { getSessionFile: () => 's' } };\n"
                "const held = handlers.input({ text: 'Now add a test', source: 'interactive' }, ctx);\n"
                "if (held !== undefined) throw new Error('input handler returned ' + held);\n"
                "handlers.input({ text: 'From an extension', source: 'extension' }, ctx);\n"
                "await handlers.agent_start({}, ctx);\n" % json.dumps(extension.as_uri()))
            env = dict(os.environ, ROOST_PYTHON=sys.executable, ROOST_HELPER=str(helper))
            subprocess.run(["node", str(driver)], env=env, check=True, timeout=30)
            events = [json.loads(line) for line in log.read_text().splitlines()]
            self.assertEqual(events, [dict(event="prompt", session="s", prompt="Now add a test", source="interactive"),
                                      dict(event="prompt", session="s", prompt="From an extension",
                                           source="extension"),
                                      dict(event="agent_start", session="s")])
            self.assertIsNone(roost.PiAgent().observe(events[1]))

    def test_pi_says_its_reply_as_its_turn_ends(self):
        with tempfile.TemporaryDirectory() as root:
            self.pi_says_its_reply(Path(root))

    def pi_says_its_reply(self, root):
        # Pi's session file may not hold the reply yet when its turn ends,
        # so a reader of the file would show the reply before.
        stale = root / "state/sessions" / ("0" * 16) / "session.jsonl"
        stale.parent.mkdir(parents=True)
        stale.write_text(json.dumps({"type": "message", "message": {
            "role": "assistant", "content": [{"type": "text", "text": "before"}]}}) + "\n")
        store = roost.Store(str(root / "state"))
        store.save(dict(id="0" * 16, agent="pi", worktree="/w", status="running", runId="run",
                        agentSession=str(stale), lastEvent="agent_start", updatedAt="then"))
        hook = lambda **fields: roost.update_hook(store, "0" * 16, dict(fields, session=str(stale)), "run")
        hook(event="agent_end", pending=False, reply="  PING\n")
        self.assertEqual(store.read("0" * 16)["lastReply"], "PING")
        self.assertEqual(roost.last_message(store.read("0" * 16)), "PING")
        # What you send next clears it, and a turn that ends saying nothing,
        # or an older Pi's, leaves the session file to say.
        hook(event="prompt", prompt="Next", source="interactive")
        self.assertIsNone(store.read("0" * 16)["lastReply"])
        hook(event="agent_end", pending=False, reply="again")
        for reply in ("", None, 7):
            with self.subTest(reply=reply):
                hook(event="agent_end", pending=False, reply=reply)
                self.assertIsNone(store.read("0" * 16)["lastReply"])
                self.assertEqual(roost.last_message(store.read("0" * 16)), "before")
        hook(event="agent_end", pending=False)
        self.assertIsNone(store.read("0" * 16)["lastReply"])
        self.assertEqual(roost.PiAgent().observe(dict(event="agent_end", reply="x" * 5000))["lastReply"],
                         "x" * (roost.LAST_MESSAGE_LIMIT + 1))
        # A session that starts, as after /new, leaves the one before's reply behind.
        hook(event="agent_end", pending=False, reply="in the session before")
        fresh = stale.with_name("fresh.jsonl")
        fresh.write_text("")
        roost.update_hook(store, "0" * 16, dict(event="session_start", session=str(fresh)), "run")
        self.assertIsNone(store.read("0" * 16)["lastReply"])
        self.assertIsNone(roost.last_message(store.read("0" * 16)))
        # Only a turn's end carries one.
        self.assertNotIn("lastReply", roost.PiAgent().observe(dict(event="agent_start", reply="no")))

    @unittest.skipUnless(shutil.which("node"), "needs Node")
    def test_pi_extension_reports_the_reply_its_run_ended_with(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            store = roost.Store(str(root / "state"))
            roost.PiAgent().launch(store, dict(id="0" * 16, command=["pi"], prompt=None), False)
            extension = next(store.root.glob("pi-observer-*.mjs"))
            log = root / "log"
            helper = root / "helper.py"
            helper.write_text("import sys\nopen(%r, 'a').write(sys.stdin.read() + '\\n')\n" % str(log))
            driver = root / "driver.mjs"
            driver.write_text(
                "const { default: observe } = await import(%s);\n"
                "const handlers = {};\n"
                "observe({ on: (name, handler) => { handlers[name] = handler; } });\n"
                "const ctx = { sessionManager: { getSessionFile: () => 's' }, hasPendingMessages: () => false };\n"
                "const say = (...content) => ({ role: 'assistant', content });\n"
                "const text = text => ({ type: 'text', text });\n"
                "const runs = [\n"
                "  [{ role: 'user', content: 'Hi' }, say(text('first')),\n"
                "   { role: 'toolResult', content: [text('a tool said this')] },\n"
                "   say({ type: 'thinking', thinking: 'hm' }, text('\\n\\nPING'), text(' and more '))],\n"
                "  [say({ type: 'toolCall', name: 'bash' })],\n"
                "  [say(text('I will run the tests.')), say({ type: 'toolCall', name: 'bash' })],\n"
                "  [{ role: 'assistant', content: 'plain' }],\n"
                "  [{ role: 'user', content: 'Hi' }],\n"
                "  undefined,\n"
                "  [say(text('x'.repeat(3999) + '\\u{1F600}' + 'tail'))]];\n"
                "for (const messages of runs) await handlers.agent_end({ messages }, ctx);\n"
                % json.dumps(extension.as_uri()))
            env = dict(os.environ, ROOST_PYTHON=sys.executable, ROOST_HELPER=str(helper))
            subprocess.run(["node", str(driver)], env=env, check=True, timeout=30)
            events = [json.loads(line) for line in log.read_text().splitlines()]
            # The last thing the agent said in words, its text only, though a
            # tool call came after; none when it
            # said nothing, or on a Pi whose event has no messages.
            self.assertEqual([event.get("reply") for event in events[:6]],
                             ["PING\n\nand more", "", "I will run the tests.", "plain", None, None])
            # A long one is cut between characters, not inside one.
            self.assertEqual(events[6]["reply"], "x" * 3999 + "\U0001F600")
            self.assertTrue(all(event["event"] == "agent_end" and event["pending"] is False for event in events))

    @unittest.skipUnless(shutil.which("node"), "needs Node")
    def test_opencode_plugin_reports_what_you_sent_as_a_turn_takes_it_up(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            plugin = roost.OpenCodeAgent().plugin(roost.Store(str(root / "state")))
            log = root / "log"
            helper = root / "helper.py"
            helper.write_text("import sys\n"
                              "open(%r, 'a').write(sys.stdin.read() + '\\n')\n" % str(log))
            status = lambda session, kind: ("session.status", dict(sessionID=session, status=dict(type=kind)))
            message = lambda message, role, session="ses_a": (
                "message.updated", dict(info=dict(id=message, role=role, sessionID=session)))
            part = lambda part, message, words, session="ses_a", **flags: (
                "message.part.updated", dict(part=dict(id=part, type="text", text=words, messageID=message,
                                                       sessionID=session, **flags)))
            events = [
                ("session.created", dict(info=dict(id="ses_a"))),
                # OpenCode saves your message, and its parts, before it works on it.
                message("msg_1", "user"),
                part("prt_1", "msg_1", "Fix the parser"),
                part("prt_2", "msg_1", "Read from parser.py", synthetic=True),
                ("message.part.updated", dict(part=dict(id="prt_3", type="file", messageID="msg_1",
                                                        sessionID="ses_a"))),
                part("prt_4", "msg_1", "and test it"),
                part("prt_5", "msg_1", "left out", ignored=True),
                message("msg_1", "user"),
                status("ses_a", "busy"),
                message("msg_2", "assistant"),
                part("prt_6", "msg_2", "Fixing."),
                # Its next step says nothing new.
                status("ses_a", "busy"),
                # Sent while it works, it is taken up at a step.
                message("msg_3", "user"),
                part("prt_7", "msg_3", "Also the docs"),
                status("ses_a", "busy"),
                # A subagent's session has messages of its own, not yours.
                ("session.created", dict(info=dict(id="ses_c", parentID="ses_a"))),
                message("msg_4", "user", "ses_c"),
                part("prt_8", "msg_4", "Explore the tests", "ses_c"),
                status("ses_c", "busy"),
                status("ses_c", "idle"),
                status("ses_a", "idle"),
                # Compacting saves a message of its own, all synthetic, and goes on.
                message("msg_5", "user"),
                part("prt_9", "msg_5", "Continue from the summary", synthetic=True),
                status("ses_a", "busy"),
                status("ses_a", "idle"),
                # Words that come only once it works are taken up at its next step.
                message("msg_7", "user"),
                part("prt_11", "msg_7", " "),
                status("ses_a", "busy"),
                part("prt_11", "msg_7", "Now the tests"),
                status("ses_a", "busy"),
                status("ses_a", "idle"),
                # Another session starts while a question waits on you.
                status("ses_a", "busy"),
                ("question.asked", dict(id="que_1", sessionID="ses_a", questions=[dict(question="Which?")])),
                message("msg_6", "user", "ses_b"),
                part("prt_10", "msg_6", "Meanwhile, the README", "ses_b"),
                status("ses_b", "busy")]
            driver = root / "driver.mjs"
            driver.write_text(
                "const { RoostObserver } = await import(%s);\n"
                "const hooks = await RoostObserver({});\n"
                "for (const [type, properties] of %s) await hooks.event({ event: { type, properties } });\n"
                % (json.dumps(plugin.as_uri()), json.dumps(events)))
            env = dict(os.environ, ROOST_PYTHON=sys.executable, ROOST_HELPER=str(helper))
            env.pop("ROOST_OPENCODE_OBSERVER", None)
            subprocess.run(["node", str(driver)], env=env, check=True, timeout=30)
            reports = [json.loads(line) for line in log.read_text().splitlines()]
            self.assertEqual([(r["event"], r.get("session"), r.get("status"), r.get("prompt")) for r in reports],
                             [("start", None, None, None),
                              ("status", "ses_a", "busy", "Fix the parser\n\nand test it"),
                              ("prompt", "ses_a", None, "Also the docs"),
                              ("status", "ses_a", "idle", None),
                              ("status", "ses_a", "busy", None), ("status", "ses_a", "idle", None),
                              ("status", "ses_a", "busy", None), ("prompt", "ses_a", None, "Now the tests"),
                              ("status", "ses_a", "idle", None),
                              ("status", "ses_a", "busy", None), ("asked", "ses_a", None, None),
                              ("prompt", "ses_b", None, "Meanwhile, the README")])


    @unittest.skipUnless(shutil.which("node"), "needs Node")
    def test_opencode_plugin_reports_the_task_session(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            store = roost.Store(str(root / "state"))
            plugin = roost.OpenCodeAgent().plugin(store)
            log = root / "log"
            helper = root / "helper.py"
            helper.write_text("import sys\n"
                              "open(%r, 'a').write(sys.stdin.read() + '\\n')\n" % str(log))
            text = lambda part, message, words, session="ses_a": (
                "message.part.updated", dict(part=dict(id=part, type="text", text=words, messageID=message,
                                                       sessionID=session)))
            status = lambda session, kind: ("session.status", dict(sessionID=session, status=dict(type=kind)))
            events = [
                ("session.created", dict(info=dict(id="ses_a"))),
                ("message.updated", dict(info=dict(id="msg_u", role="user", sessionID="ses_a"))),
                text("p0", "msg_u", "hi"),
                status("ses_a", "busy"),
                ("message.updated", dict(info=dict(id="msg_a", role="assistant"))),
                text("p1", "msg_a", "Done."),
                ("session.created", dict(info=dict(id="ses_c", parentID="ses_a"))),
                status("ses_c", "busy"),
                ("question.asked", dict(id="q1", sessionID="ses_c", questions=[dict(question="Which?", header="h")])),
                ("question.asked", dict(id="q2", sessionID="ses_a", questions=[dict(question="And?", header="h")])),
                # Answered first, the newer one leaves the older waiting.
                ("question.replied", dict(requestID="q2", sessionID="ses_a", answers=[["y"]])),
                ("question.replied", dict(requestID="q1", sessionID="ses_c", answers=[["x"]])),
                status("ses_c", "idle"),
                text("p2", "msg_a", "All done."),
                status("ses_a", "idle"),
                status("ses_a", "busy"),
                ("session.error", dict(sessionID="ses_a", error=dict(name="MessageAbortedError", data={}))),
                status("ses_a", "idle"),
                # OpenCode says it idles again as the stopped message is saved.
                status("ses_a", "idle"),
                status("ses_a", "busy"),
                ("permission.asked", dict(id="r1", sessionID="ses_a", permission="bash", patterns=["date"],
                                          metadata=dict(command="date"))),
                ("permission.replied", dict(requestID="r1", sessionID="ses_a", reply="reject")),
                status("ses_a", "idle"),
                # Turns in two sessions at once: the task works while either
                # does, and waits on you while either asks.
                status("ses_a", "busy"),
                status("ses_a", "busy"),
                status("ses_b", "busy"),
                ("question.asked", dict(id="q3", sessionID="ses_a", questions=[dict(question="Third?", header="h")])),
                status("ses_b", "idle"),
                status("ses_b", "busy"),
                # Stopped, A's question waits no more, and goes unanswered.
                status("ses_a", "idle"),
                ("message.updated", dict(info=dict(id="msg_b", role="assistant"))),
                text("p8", "msg_b", "B is done.", "ses_b"),
                ("session.error", dict(sessionID="ses_b", error=dict(name="APIError", data=dict(message="B failed")))),
                status("ses_b", "idle"),
                status("ses_a", "busy"),
                ("permission.asked", dict(id="r2", sessionID="ses_a", permission="bash", patterns=["ls"],
                                          metadata=dict(command="ls"))),
                ("permission.replied", dict(requestID="r2", sessionID="ses_a", reply="once")),
                status("ses_a", "idle"),
                # A failure in one turn shows when the last one ends.
                status("ses_a", "busy"),
                status("ses_b", "busy"),
                ("session.error", dict(sessionID="ses_b", error=dict(name="APIError", data=dict(message="B limited")))),
                status("ses_b", "idle"),
                ("message.updated", dict(info=dict(id="msg_y", role="assistant"))),
                text("p7", "msg_y", "A ends."),
                status("ses_a", "idle"),
                # A session deleted while it works ends its turn.
                status("ses_d", "busy"),
                status("ses_e", "busy"),
                ("session.deleted", dict(sessionID="ses_d", info=dict(id="ses_d"))),
                status("ses_e", "idle")]
            driver = root / "driver.mjs"
            driver.write_text(
                "const { RoostObserver } = await import(%s);\n"
                "const hooks = await RoostObserver({});\n"
                "for (const [type, properties] of %s) await hooks.event({ event: { type, properties } });\n"
                % (json.dumps(plugin.as_uri()), json.dumps(events)))
            env = dict(os.environ, ROOST_PYTHON=sys.executable, ROOST_HELPER=str(helper))
            env.pop("ROOST_OPENCODE_OBSERVER", None)
            subprocess.run(["node", str(driver)], env=env, check=True, timeout=30)
            reports = [json.loads(line) for line in log.read_text().splitlines()]
            self.assertEqual([(r["event"], r.get("session"), r.get("status")) for r in reports],
                             [("start", None, None), ("status", "ses_a", "busy"), ("asked", "ses_c", None),
                              ("asked", "ses_a", None), ("asked", "ses_c", None),
                              ("replied", "ses_c", None), ("status", "ses_a", "idle"),
                              ("status", "ses_a", "busy"), ("status", "ses_a", "idle"),
                              ("status", "ses_a", "busy"), ("asked", "ses_a", None), ("replied", "ses_a", None),
                              ("status", "ses_a", "idle"),
                              ("status", "ses_a", "busy"), ("status", "ses_b", "busy"), ("asked", "ses_a", None),
                              ("asked", "ses_a", None), ("status", "ses_b", "busy"), ("status", "ses_b", "idle"),
                              ("status", "ses_a", "busy"), ("asked", "ses_a", None), ("replied", "ses_a", None),
                              ("status", "ses_a", "idle"),
                              ("status", "ses_a", "busy"), ("status", "ses_b", "busy"), ("status", "ses_a", "busy"),
                              ("status", "ses_a", "idle"),
                              ("status", "ses_d", "busy"), ("status", "ses_e", "busy"), ("status", "ses_e", "busy"),
                              ("status", "ses_e", "idle")])
            self.assertEqual((reports[26]["reply"], reports[26]["error"]),
                             ("A ends.", dict(name="APIError", message="B limited")))
            self.assertNotIn("error", reports[30])
            self.assertEqual(reports[16]["questions"], [dict(question="Third?")])
            self.assertEqual((reports[18]["reply"], reports[18]["error"]),
                             ("B is done.", dict(name="APIError", message="B failed")))
            self.assertEqual(reports[20]["metadata"]["command"], "ls")
            self.assertEqual((reports[2]["child"], reports[2]["questions"]), (True, [dict(question="Which?")]))
            self.assertEqual(reports[4], reports[2])
            self.assertEqual(reports[6]["reply"], "Done.\n\nAll done.")
            self.assertNotIn("error", reports[6])
            self.assertEqual(reports[8]["error"]["name"], "MessageAbortedError")
            # A new turn forgets the last one's reply.
            self.assertEqual((reports[8]["reply"], reports[10]["metadata"]["command"]), ("", "date"))
            self.assertIs(reports[12]["declined"], True)
            self.assertEqual(roost.OpenCodeAgent().observe(reports[12], "running")["lastEvent"], "Interrupt")
            # An OpenCode started from it, by its shell tool, reports nothing.
            nested = root / "nested.mjs"
            nested.write_text(
                "const { RoostObserver } = await import(%s);\n"
                "if (process.env.ROOST_OPENCODE_OBSERVER !== '1') throw new Error('marker');\n"
                "const hooks = await RoostObserver({});\n"
                "if (hooks.event) throw new Error('reports');\n" % json.dumps(plugin.as_uri()))
            subprocess.run(["node", str(nested)], env=dict(env, ROOST_OPENCODE_OBSERVER="1"), check=True, timeout=30)
            self.assertEqual(len(log.read_text().splitlines()), len(reports))



class Subprocesses(unittest.TestCase):
    """The helper starts programs from lists of arguments, never a shell,
    but for the project's own setup and teardown commands, which you would
    type in one, and `git submodule update`, which runs one the
    repository's config names for a submodule, as it would by hand. Read
    from its source, so a path no test takes is checked too."""

    # What subprocess runs from a command it is given.
    RUNS = ("run", "Popen", "call", "check_call", "check_output")
    SHELLS = ("sh", "bash", "zsh", "dash", "ksh", "fish", "csh", "tcsh")
    # The project's own commands, run in a login shell: (function, variable).
    OWN_COMMANDS = (("run_teardown", "command"), ("runner", "setup"))
    # Git's, that run a shell command the repository's config names, as
    # submodule.<name>.update: (function, Git command).
    OWN_GIT_COMMANDS = (("check_out_submodules", "submodule"),)

    def problems(self, source):
        """Where SOURCE might run a shell or a string, as "line N: what"."""
        tree = ast.parse(source)
        parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
        calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call)]
        found, followed = set(), set()

        def scope_of(node):
            while node in parents:
                node = parents[node]
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                    return node
            return tree

        def within(node, ancestor):
            """Whether NODE is in ANCESTOR, where a function it calls is defined."""
            while node in parents and node is not ancestor:
                node = parents[node]
            return node is ancestor

        def stringy(node):
            """Whether NODE is plainly a string, which a shell would read."""
            if isinstance(node, ast.Constant):
                return isinstance(node.value, (str, bytes))
            if isinstance(node, ast.JoinedStr):
                return True
            if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Mod, ast.Add)):
                return stringy(node.left) or stringy(node.right)
            if isinstance(node, ast.Call):
                return ((isinstance(node.func, ast.Attribute) and node.func.attr in ("format", "join", "quote"))
                        or (isinstance(node.func, ast.Name) and node.func.id == "str"))
            return False

        def check(command, scope, line):
            """Note what COMMAND, run in SCOPE at LINE, might run that it shouldn't."""
            if isinstance(command, (ast.List, ast.Tuple)):
                first = command.elts[0] if command.elts else None
                if isinstance(first, ast.Starred):
                    # The program and more, from a list of its own.
                    if isinstance(first.value, ast.Name) and not parameter(first.value.id, scope):
                        for value in values_of(first.value.id, scope, line):
                            check(value, scope, line)
                    else:
                        found.add("line %d: runs %s, which this test can't follow" % (line, ast.unparse(first)))
                elif (isinstance(first, ast.Constant) and isinstance(first.value, str)
                        and os.path.basename(first.value) in self.SHELLS):
                    own = (len(command.elts) == 3 and isinstance(command.elts[1], ast.Constant)
                           and command.elts[1].value == "-lc" and isinstance(command.elts[2], ast.Name)
                           and (getattr(scope, "name", None), command.elts[2].id) in self.OWN_COMMANDS)
                    if not own:
                        found.add("line %d: runs a shell, %s" % (line, ast.unparse(command)))
                else:
                    program(first, scope, line)
            elif stringy(command):
                found.add("line %d: runs a string, %s" % (line, ast.unparse(command)))
            elif isinstance(command, ast.Name):
                follow(command.id, scope, line)
            elif (isinstance(command, ast.Call) and isinstance(command.func, ast.Attribute)
                  and command.func.attr == "launch"):
                # An agent's arguments, from its adapter, which
                # test_initial_prompts_are_literal_and_not_replayed_on_resume reads.
                pass
            else:
                found.add("line %d: runs %s, which this test can't follow" % (line, ast.unparse(command)))

        def program(node, scope, line):
            """Note it if NODE, the program a list names in SCOPE, may be a shell."""
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                if os.path.basename(node.value) in self.SHELLS:
                    found.add("line %d: runs a shell, %s" % (line, node.value))
            elif isinstance(node, ast.Attribute) and ast.unparse(node) == "sys.executable":
                pass
            elif isinstance(node, ast.Call) and ast.unparse(node.func) == "shutil.which":
                # A program found by name on PATH, as gh or an agent's is.
                if node.args and isinstance(node.args[0], ast.Constant):
                    program(node.args[0], scope, line)
            elif isinstance(node, ast.Name) and not parameter(node.id, scope):
                for value in values_of(node.id, scope, line):
                    program(value, scope, line)
            else:
                found.add("line %d: runs the program %s, which this test can't follow"
                          % (line, ast.unparse(node) if node else "nothing"))

        def parameter(name, scope):
            arguments = getattr(scope, "args", None)
            return bool(arguments) and name in [a.arg for a in arguments.posonlyargs + arguments.args
                                                + arguments.kwonlyargs]

        def values_of(name, scope, line):
            """What NAME is given in SCOPE: assigned, or in a loop over a list
            of tuples written out. Noted when there's nothing to follow."""
            values = []
            for node in ast.walk(scope):
                if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name for t in node.targets):
                    values.append(node.value)
                elif ((isinstance(node, (ast.AugAssign, ast.AnnAssign)) and getattr(node.target, "id", None) == name)
                      or (isinstance(node, ast.Assign)
                          and any(isinstance(t, ast.Subscript) and getattr(t.value, "id", None) == name
                                  for t in node.targets))
                      or (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                          and getattr(node.func.value, "id", None) == name
                          and node.func.attr in ("insert", "extend", "append", "__setitem__"))):
                    # Changed in place, as by argv[0] = or argv.insert().
                    found.add("line %d: changes %s in a way this test can't follow" % (node.lineno, name))
                elif isinstance(node, ast.For) and isinstance(node.iter, (ast.List, ast.Tuple)):
                    if isinstance(node.target, ast.Name) and node.target.id == name:
                        values.extend(node.iter.elts)
                    elif isinstance(node.target, ast.Tuple):
                        at = [i for i, t in enumerate(node.target.elts) if isinstance(t, ast.Name) and t.id == name]
                        for row in node.iter.elts if at else []:
                            if isinstance(row, (ast.List, ast.Tuple)) and len(row.elts) == len(node.target.elts):
                                values.append(row.elts[at[0]])
                            else:
                                found.add("line %d: runs %s, which this test can't follow" % (line, name))
            if not values and not parameter(name, scope):
                found.add("line %d: runs %s, which this test can't follow" % (line, name))
            return values

        def follow(name, scope, line):
            """Check what NAME, a command in SCOPE, can be."""
            arguments = getattr(scope, "args", None)
            positional = [a.arg for a in arguments.posonlyargs + arguments.args] if arguments else []
            if parameter(name, scope):
                # A parameter: what each call passes.
                if (scope, name) in followed:
                    return
                followed.add((scope, name))
                index = positional.index(name) if name in positional else None
                function = getattr(scope, "name", None)
                uses = [node for node in ast.walk(parents.get(scope, tree))
                        if isinstance(node, ast.Name) and node.id == function]
                called = [call for call in calls if call.func in uses]
                # Passed along, or never called by name, its calls can't be read.
                if not called or len(called) < len(uses):
                    found.add("line %d: runs %s, which this test can't follow to each call" % (line, name))
                for call in called:
                    passed = next((k.value for k in call.keywords if k.arg == name), None)
                    if passed is None and index is not None and index < len(call.args):
                        passed = call.args[index]
                    if passed is None or isinstance(passed, ast.Starred):
                        found.add("line %d: passes %s a command this test can't follow" % (call.lineno, name))
                    else:
                        check(passed, scope_of(call), call.lineno)
            # What it is given in SCOPE, such as a parameter set anew.
            for value in values_of(name, scope, line):
                check(value, scope, line)

        # Calls are read by their module's own name: under another, or
        # imported bare, they would go unread.
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and (
                    node.module in ("subprocess", "pty", "asyncio")
                    or node.module == "os" and any(alias.name in ("system", "popen") or alias.name == "*"
                                                   or alias.name.startswith(("exec", "spawn", "posix_spawn"))
                                                   for alias in node.names)):
                found.add("line %d: imports from %s, which this test doesn't read" % (node.lineno, node.module))
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name in ("subprocess", "os", "pty", "asyncio") and alias.asname not in (None, alias.name):
                        found.add("line %d: imports %s as %s, which this test doesn't read"
                                  % (node.lineno, alias.name, alias.asname))
        for call in calls:
            func = call.func
            module = func.value.id if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) else None
            if not module:
                continue
            if (module, func.attr) in (("os", "system"), ("os", "popen"), ("subprocess", "getoutput"),
                                       ("subprocess", "getstatusoutput")):
                found.add("line %d: runs a shell, %s" % (call.lineno, ast.unparse(call)))
            elif (module == "os" and func.attr.startswith(("exec", "spawn", "posix_spawn"))
                  or module in ("pty", "asyncio") and func.attr in ("spawn", "create_subprocess_exec",
                                                                       "create_subprocess_shell")):
                found.add("line %d: starts a process in a way this test doesn't read, %s"
                          % (call.lineno, ast.unparse(func)))
            elif module == "subprocess" and func.attr in self.RUNS:
                shell = next((k.value for k in call.keywords if k.arg == "shell"), None)
                if shell is not None and not (isinstance(shell, ast.Constant) and shell.value is False):
                    found.add("line %d: runs a shell, shell=%s" % (call.lineno, ast.unparse(shell)))
                if any(k.arg == "executable" for k in call.keywords):
                    found.add("line %d: runs another program than its command names" % call.lineno)
                if any(k.arg is None for k in call.keywords):
                    found.add("line %d: passes keywords this test can't read, %s" % (call.lineno, ast.unparse(call)))
                command = call.args[0] if call.args else next((k.value for k in call.keywords if k.arg == "args"), None)
                check(command, scope_of(call), call.lineno)
        # Named anywhere, as an argument to a function that runs Git is.
        for node in ast.walk(tree):
            if (isinstance(node, ast.Constant) and node.value in {name for _, name in self.OWN_GIT_COMMANDS}
                    and (getattr(scope_of(node), "name", None), node.value) not in self.OWN_GIT_COMMANDS):
                found.add("line %d: runs git %s, which can run a shell" % (node.lineno, node.value))
        return sorted(found, key=lambda problem: int(problem.split()[1].rstrip(":")))

    def test_only_the_projects_own_commands_run_in_a_shell(self):
        self.assertEqual(self.problems(SOURCE.read_text()), [])

    def test_the_check_finds_each_way_to_run_a_shell(self):
        # As the helper might come to, each caught where it is.
        cases = {
            "subprocess.run(argv, shell=True)": "runs a shell, shell=True",
            "subprocess.run('git status')": "runs a string",
            "subprocess.Popen(['git', '-C', repo, 'log'], shell=flag)": "runs a shell, shell=flag",
            "subprocess.call('git -C %s log' % repo)": "runs a string",
            "subprocess.run(f'git -C {repo} log')": "runs a string",
            "subprocess.run(shlex.join(argv))": "runs a string",
            "subprocess.run(['/bin/sh', '-c', 'git log'])": "runs a shell",
            "subprocess.run(['bash', '-lc', command])": "runs a shell",
            "os.system('git log')": "runs a shell",
            "os.popen('git log')": "runs a shell",
            "subprocess.getoutput('git log')": "runs a shell",
            "os.execvp('git', ['git', 'log'])": "in a way this test doesn't read",
            "def execute(argv):\n    subprocess.run(argv)\nexecute('git log')": "line 3: runs a string",
            "def execute(argv):\n    subprocess.run(argv)\nexecute(argv=' '.join(parts))": "line 3: runs a string",
            "def f():\n    def run(argv):\n        subprocess.run(argv)\n    run('git log')": "line 4: runs a string",
            "def f():\n    argv = 'git ' + name\n    subprocess.run(argv)": "runs a string",
            "def f(command):\n    subprocess.run(['/bin/sh', '-lc', command])\nf(x)": "runs a shell",
            "def runner(setup):\n    subprocess.run(['/bin/sh', '-c', setup])": "runs a shell",
            "subprocess.run(make_command())": "which this test can't follow",
            "from subprocess import run": "imports from subprocess",
            "subprocess.run(['-c', 'git log ' + name], executable='/bin/sh')": "another program",
            "def execute(argv):\n    subprocess.run(argv)\npool.submit(execute, 'git log')": "can't follow",
            "run = lambda argv: subprocess.run(argv)\nrun('git log')": "can't follow",
            # The shell in a variable, in a list spread into the command, or
            # set anew in a function that is given a safe command.
            "def f():\n    program = '/bin/sh'\n    subprocess.run([program, '-c', command])": "runs a shell",
            "def f():\n    argv = ['/bin/sh', '-c', command]\n    subprocess.run([*argv])": "runs a shell",
            "def f():\n    subprocess.run([shutil.which('bash'), '-c', command])": "runs a shell",
            "def f(program):\n    subprocess.run([program, '-c', command])\nf('sh')": "can't follow",
            "def execute(argv):\n    argv = ['/bin/sh', '-c', 'git log']\n    subprocess.run(argv)\n"
            "execute(['git', 'log'])": "runs a shell",
            "subprocess.run(['echo', 'hello'], **{'shell': True})": "keywords this test can't read",
            "subprocess.run(['echo', 'hello'], **options)": "keywords this test can't read",
            # Set in place, or imported under another name or bare.
            "def f():\n    argv = ['git', 'status']\n    argv[:] = ['/bin/sh', '-c', command]\n    subprocess.run(argv)":
                "changes argv",
            "def execute(argv):\n    argv[0] = '/bin/sh'\n    subprocess.run(argv)\nexecute(['git', 'log'])": "changes argv",
            "def f():\n    argv = []\n    argv.extend(['/bin/sh', '-c', command])\n    subprocess.run(argv)": "changes argv",
            "import subprocess as sp\nsp.run(['/bin/sh', '-c', command])": "imports subprocess as sp",
            "from os import system\nsystem(command)": "imports from os",
            # Git's own way to run one, but where it is meant to.
            "def retire(worktree):\n    git(worktree, 'submodule', 'foreach', 'make clean')": "runs git submodule",
            "def f(worktree):\n    execute(['git', '-C', worktree, 'submodule', 'update'])": "runs git submodule",
        }
        for source, problem in cases.items():
            with self.subTest(source=source):
                self.assertTrue(any(problem in found for found in self.problems(source)), self.problems(source))
        # And what it allows.
        for source in ("subprocess.run(['git', 'log'], shell=False)",
                       "def run_teardown(command):\n    subprocess.Popen(['/bin/sh', '-lc', command])",
                       "def execute(argv):\n    subprocess.run(argv)\nexecute(['git', *args])",
                       "for argv in (['git', '--version'], ['tmux', '-V']):\n    subprocess.run(argv)",
                       # A program found on PATH, and Python itself.
                       "def gh(*args):\n    executable = shutil.which('gh')\n    subprocess.run([executable, *args])",
                       "def check_out_submodules(worktree, env):\n"
                       "    subprocess.run(['git', '-C', worktree, 'submodule', 'update'], env=env)",
                       "subprocess.run([sys.executable, '-I', helper])",
                       "from os import path\nimport os\nsubprocess.run(['git', '-C', path.join(a, b)])",
                       # Another function of the same name, elsewhere, is another function.
                       "def f():\n    def run(argv):\n        subprocess.run(argv)\n    run(['git'])\n"
                       "def g():\n    def run(*args):\n        return args\n    run('log')"):
            with self.subTest(source=source):
                self.assertEqual(self.problems(source), [])


if __name__ == "__main__":
    unittest.main()
