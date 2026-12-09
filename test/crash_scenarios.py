"""The helper's actions, each on a task in the state it acts on, for `crash_harness`."""
import html
import json
from pathlib import Path
import signal
import subprocess
import time
import sys

from crash_harness import FAKE, HELPER, LINES, Scenario


class Merge(Scenario):
    action = "merge"

    def request(self, box):
        # Where Emacs last measured the branch, as it asks each time.
        return dict(super().request(box), expect=self.commit)

    def holds(self, box, problems):
        super().holds(box, problems)
        final = self.final
        # Once whichever way it went: the file comes in with one commit of
        # the task's, or of a squash, and a second merge adds another.
        commits = box.git("log", "--format=%H", "--no-merges", "main", "--", "work").split()
        if len(commits) > 1:
            problems.append("the work came in twice: %s" % commits)
        if final and final.get("ok") and not commits:
            problems.append("said merged, and the work isn't on main")
        if final and final.get("ok") and box.git("status", "--porcelain"):
            problems.append("merged, with the primary checkout left dirty: %s" % box.git("status", "--porcelain"))
        if final and final.get("ok") and (box.repo / ".git/MERGE_HEAD").exists():
            problems.append("merged, with a merge left under way")


class MergeSquash(Merge):
    args = dict(style="squash")


class MergeAway(Merge):
    """Into a branch the primary checkout doesn't have checked out."""

    def prepare(self, box):
        box.git("switch", "-q", "-c", "elsewhere")


class SquashAway(MergeAway):
    args = dict(style="squash")


class MergeTeardown(Merge):
    """With the project's teardown command."""
    args = dict(teardown='touch "$ROOST_REPO/.git/torn-down"')


class MergeSubmodule(Merge):
    """In a repository with a submodule, which the task's worktree has too."""

    def arrange(self, box):
        library = box.root / "library"
        box.git("init", "-q", "-b", "main", str(library))
        (library / "lib").write_text("lib\n")
        box.git("add", ".", cwd=library)
        box.git("commit", "-qm", "Library", cwd=library)
        box.git("-c", "protocol.file.allow=always", "submodule", "add", "-q", str(library), "library")
        box.git("commit", "-qm", "Add the library")
        box.git("config", "--global", "protocol.file.allow", "always")
        super().arrange(box)


class MergeAgentWorktree(Merge):
    """With a worktree its agent made, holding nothing beyond the task's branch."""

    def prepare(self, box):
        path = box.repo / ".claude" / "worktrees" / "agent"
        box.git("worktree", "add", "-q", "-b", "worktree-agent", str(path), self.task["branch"])
        record = box.record(self.task["id"])
        record["agentWorktrees"] = record["agentMade"] = [str(path)]
        record["agentMadeAt"] = {str(path): (box.repo / ".git/worktrees/agent/commondir").stat().st_mtime_ns}
        (box.state / "tasks" / (self.task["id"] + ".json")).write_text(json.dumps(record))

    def holds(self, box, problems):
        Scenario.holds(self, box, problems)
        if self.final and self.final.get("ok") and "main" not in box.branches():
            problems.append("the primary checkout's branch went with its agent's worktree")


class Retire(Scenario):
    """A task that made no commits."""
    action = "retire"

    def arrange(self, box):
        self.task = box.create()


class RetireMerged(Scenario):
    """A task you merged yourself."""
    action = "retire"

    def prepare(self, box):
        box.git("merge", "-q", "--no-ff", "--no-edit", self.task["branch"])


class RetireDead(RetireMerged):
    """Its tmux server gone, as after a reboot."""

    def prepare(self, box):
        super().prepare(box)
        box.tmux("kill-server")


class RetireResetAway(Scenario):
    """A task whose agent reset away from its commit, with an ignored file
    of its own: retiring keeps both, the commit by a ref."""
    action = "retire"

    def arrange(self, box):
        (box.repo / ".gitignore").write_text(".env*\n")
        box.git("add", ".gitignore")
        box.git("commit", "-qm", "Ignore local files")
        super().arrange(box)
        worktree = Path(self.task["worktree"])
        box.git("reset", "-q", "--hard", "HEAD~1", cwd=worktree)
        (worktree / ".env.local").write_text("TOKEN=secret\n")

    def holds(self, box, problems):
        super().holds(box, problems)
        there = Path(self.task["worktree"]) / ".env.local"
        kept = box.state / "kept" / self.task["id"] / "worktree" / ".env.local"
        if not there.exists() and not kept.exists():
            problems.append("the ignored file is neither in the worktree nor kept")


class RetireSquashedOnGitHub(Scenario):
    """A pull request GitHub squashed, with its branch still on the remote."""
    action = "retire"

    def arrange(self, box):
        box.origin()
        super().arrange(box)

    def prepare(self, box):
        reply = box.helper("pr", id=self.task["id"], title="Add work")
        assert reply["ok"], reply
        (box.gh_dir / "merged").write_text(self.commit + "\n")
        (box.repo / "work").write_text("work\n")
        box.git("add", ".")
        box.git("commit", "-qm", "Add work (#7)")


class Update(Scenario):
    action = "update"

    def prepare(self, box):
        (box.repo / "main-file").write_text("main\n")
        box.git("add", ".")
        box.git("commit", "-qm", "Move main on")
        box.helper("stop", id=self.task["id"])

    def holds(self, box, problems):
        super().holds(box, problems)
        if self.final and self.final.get("ok") and not (Path(self.task["worktree"]) / "main-file").exists():
            problems.append("updated, without the integration branch's file")


class UpdateConflict(Update):
    def prepare(self, box):
        (box.repo / "work").write_text("other\n")
        box.git("add", ".")
        box.git("commit", "-qm", "Clash with the task")
        box.helper("stop", id=self.task["id"])

    def holds(self, box, problems):
        Scenario.holds(self, box, problems)


class Discard(Scenario):
    action = "discard"
    loses_work = True

    def prepare(self, box):
        self.told = box.helper("discard", id=self.task["id"], dryRun=True)["result"]["discard"]

    def request(self, box):
        return dict(id=self.task["id"], expect=self.told["commit"], told=self.told)

    def again(self, box):
        # Emacs asks what would be lost each time.
        dry = box.helper("discard", id=self.task["id"], dryRun=True)
        if not dry or not dry.get("ok"):
            return dry
        told = dry["result"]["discard"]
        return box.helper("discard", id=self.task["id"], expect=told["commit"], told=told)


class DiscardTeardown(Discard):
    def request(self, box):
        return dict(super().request(box), teardown='touch "$ROOST_REPO/.git/torn-down"')


class DiscardDirty(Discard):
    def prepare(self, box):
        (Path(self.task["worktree"]) / "uncommitted").write_text("kept\n")
        super().prepare(box)


class DiscardMergedBranch(Discard):
    """A task whose agent switched its worktree to a branch of its own, feat,
    whose pull request GitHub squashed, deleting the branch there: discarded
    with feat too, as you say yes to at `x`."""

    def arrange(self, box):
        box.origin()
        super().arrange(box)

    def prepare(self, box):
        worktree = Path(self.task["worktree"])
        box.git("switch", "-q", "-c", "feat", cwd=worktree)
        self.feat = box.commit(self.task, "feat-work")
        box.git("push", "-q", "-u", "origin", "feat", cwd=worktree)
        (box.gh_dir / "prs").write_text("feat\n")
        (box.gh_dir / "merged").write_text(self.feat + "\n")
        box.git("--git-dir", str(box.root / "origin.git"), "branch", "-q", "-D", "feat")
        super().prepare(box)

    def request(self, box):
        return dict(super().request(box), deleteBranch="feat", deleteBranchAt=self.feat)

    def again(self, box):
        dry = box.helper("discard", id=self.task["id"], dryRun=True)
        if not dry or not dry.get("ok"):
            return dry
        told = dry["result"]["discard"]
        # As Emacs asks again: about feat only while the worktree is on it.
        worktree = Path(self.task["worktree"])
        on = (box.git("symbolic-ref", "-q", "HEAD", cwd=worktree, check=False)
              if (worktree / ".git").exists() else "")
        asked = dict(deleteBranch="feat", deleteBranchAt=self.feat) if on == "refs/heads/feat" else {}
        return box.helper("discard", id=self.task["id"], expect=told["commit"], told=told, **asked)

    def holds(self, box, problems):
        super().holds(box, problems)
        tip = box.git("rev-parse", "--verify", "--quiet", "refs/heads/feat", check=False)
        if tip and tip != self.feat:
            problems.append("feat moved to %s" % tip)
        # Unless it says so, as when Git, killed, didn't delete it.
        if (self.final and self.final.get("ok") and tip
                and not any(left.startswith("branch feat,") for left in self.final["result"].get("leftBehind") or [])):
            problems.append("said discarded, with feat, and feat stays: %s" % self.final["result"].get("leftBehind"))
        if self.final and self.final.get("ok") and tip and any(
                "moved" in left for left in self.final["result"].get("leftBehind") or []):
            problems.append("feat said to have moved, and it hasn't")
        if not tip and box.git("config", "--get-regexp", r"^branch\.feat\.", check=False):
            problems.append("feat went, and what Git kept of it stays")
        if box.git("rev-parse", "--verify", "--quiet", "refs/remotes/origin/feat", check=False) and not tip \
                and self.final and self.final.get("ok"):
            problems.append("feat went, and its remote-tracking branch of a branch the remote has no more stays")


class DiscardWritingPage(Discard):
    """A Pi task discarded as its model wrote a page: what it kept of the
    page for an Emacs on its machine goes with the task (`way_out`)."""

    def prepare(self, box):
        folder = box.state / "live"
        folder.mkdir(exist_ok=True)
        for kept in (".json", ".json.part"):
            (folder / (self.task["id"] + kept)).write_text('{"id": "1", "code": "<p>so far</p>"}')
        super().prepare(box)

    def holds(self, box, problems):
        super().holds(box, problems)
        kept = sorted(path.name for path in (box.state / "live").glob(self.task["id"] + "*"))
        if self.final and self.final.get("ok") and kept:
            problems.append("said discarded, and the page it was writing stays: %s" % kept)


class Forget(Scenario):
    action = "forget"
    leaves = True

    def prepare(self, box):
        box.helper("stop", id=self.task["id"])


class KeepsTask(Scenario):
    """An action that leaves the task there, with its work."""

    def prepare(self, box):
        (Path(self.task["worktree"]) / "uncommitted").write_text("kept\n")

    def holds(self, box, problems):
        super().holds(box, problems)
        path = Path(self.task["worktree"]) / "uncommitted"
        if not path.exists() or path.read_text() != "kept\n":
            problems.append("uncommitted work lost")
        if box.record(self.task["id"]) is None:
            problems.append("the task's record is gone")


class Rename(KeepsTask):
    action = "rename"
    args = dict(name="new name")

    def holds(self, box, problems):
        super().holds(box, problems)
        record = box.record(self.task["id"]) or {}
        if self.final and self.final.get("ok") and record.get("name") != "new name":
            problems.append("said renamed, and its name is %r" % record.get("name"))


class Retarget(KeepsTask):
    """The branch a task merges into, changed: whenever the helper stops,
    the record names one branch, whole, the old or the new."""

    action = "retarget"
    args = dict(base="other")

    def prepare(self, box):
        super().prepare(box)
        box.git("branch", "other")

    def holds(self, box, problems):
        super().holds(box, problems)
        record = box.record(self.task["id"]) or {}
        branch = record.get("integrationBranch")
        if branch not in ("main", "other"):
            problems.append("it merges into %r" % branch)
        elif record.get("integrationRef") != "refs/heads/" + branch:
            problems.append("it merges into %s by the name %r" % (branch, record.get("integrationRef")))
        elif self.final and self.final.get("ok") and branch != "other":
            problems.append("said to merge into other, and it merges into %s" % branch)


class Stop(KeepsTask):
    action = "stop"


class Resume(KeepsTask):
    action = "resume"

    def prepare(self, box):
        super().prepare(box)
        box.helper("stop", id=self.task["id"])


class Seen(KeepsTask):
    action = "seen"
    args = dict(updatedAt="2026-11-05T00:00:00+00:00")


class Turn(KeepsTask):
    action = "turn"
    args = dict(turn="to merge")


class Send(KeepsTask):
    action = "send"
    args = dict(text="hello", sendId="ab" * 8)


class Leave(KeepsTask):
    """A pull request left to its agent: whenever the helper stops, the
    record says whole whose it is."""

    action = "leave"
    args = dict(on=True)

    def holds(self, box, problems):
        super().holds(box, problems)
        record = box.record(self.task["id"]) or {}
        if self.final and self.final.get("ok") and record.get("prLeft") is not True:
            problems.append("said left to its agent, and its record says %r" % record.get("prLeft"))
        if record.get("prLeft") not in (None, True):
            problems.append("its record leaves its pull request to %r" % record.get("prLeft"))


class Tell(KeepsTask):
    """An agent told of its pull request: asked again after the helper
    stopped, it is told once, and its record says so."""

    action = "tell"
    args = dict(verdict="ci failed", key="a" * 40, number=12, count=1)

    def prepare(self, box):
        super().prepare(box)
        box.helper("leave", id=self.task["id"], on=True)
        # What Emacs judged by: nothing the agent does comes between.
        self.args = dict(self.args, asOf=box.record(self.task["id"])["updatedAt"])

    def holds(self, box, problems):
        super().holds(box, problems)
        record = box.record(self.task["id"]) or {}
        told = record.get("prTold") or []
        if len(told) > 1:
            problems.append("its record says it was told %d times" % len(told))
        if self.final and self.final.get("ok") and len(told) != 1:
            problems.append("said told, and its record says %r" % told)


class Wake(Scenario):
    """A conversation told that the task started from its offers finished:
    asked again after the helper stopped, it is told once, and its record
    says so."""

    action = "wake"

    def arrange(self, box):
        self.task = box.create(name="Conversation", conversation=True, mayOffer=True)
        child = box.create(name="child", parent=self.task["id"])
        self.child = child["id"]
        reply = box.helper("retire", id=child["id"])
        if not reply or not reply["ok"]:
            raise AssertionError(reply)
        self.args = dict(ids=[self.child], asOf=box.record(self.task["id"])["updatedAt"])

    def holds(self, box, problems):
        super().holds(box, problems)
        record = box.record(self.task["id"]) or {}
        woken = record.get("wokenFor") or []
        if woken not in ([], [self.child]):
            problems.append("its record says it was woken for %r" % woken)
        if self.final and self.final.get("ok") and not self.final["result"].get("stale") and not woken:
            problems.append("said woken, and its record says nothing of it")


class Finished(Scenario):
    """A task started from a conversation's offers, merged: whenever the
    helper stops, asked again, the conversation's record says once how it
    finished, and says merged."""

    action = "merge"

    def arrange(self, box):
        self.talk = box.create(name="Conversation", conversation=True, mayOffer=True)
        self.task = box.create(parent=self.talk["id"])
        self.commit = box.commit(self.task)

    def holds(self, box, problems):
        super().holds(box, problems)
        entries = [entry for entry in (box.record(self.talk["id"]) or {}).get("finished") or []
                   if entry.get("id") == self.task["id"]]
        if len(entries) > 1:
            problems.append("its conversation notes it %d times" % len(entries))
        gone = box.record(self.task["id"]) is None
        if gone and [entry.get("outcome") for entry in entries] != ["merged"]:
            problems.append("gone, and its conversation notes %r" % entries)


class Shell(KeepsTask):
    action = "shell"


class Attach(KeepsTask):
    action = "attach"
    args = dict(files=[dict(name="notes.txt", data="aGVsbG8K")])


class Inspect(KeepsTask):
    action = "inspect"


class Look(KeepsTask):
    action = "look"


class PullRequest(KeepsTask):
    action = "pr"
    args = dict(title="Add work", body="Why")

    def arrange(self, box):
        box.origin()
        super().arrange(box)

    def holds(self, box, problems):
        super().holds(box, problems)
        opened = box.opened()
        if len(opened) > 1:
            problems.append("opened twice: %s" % opened)
        if self.final and self.final.get("ok") and not opened:
            problems.append("said opened, and nothing was")


class PullRequestPush(PullRequest):
    """A pull request that's open already, with a new commit to push."""

    def prepare(self, box):
        super().prepare(box)
        reply = box.helper("pr", id=self.task["id"], title="Add work")
        assert reply["ok"], reply
        box.commit(self.task, "more", "more\n")


def offer(box, task, mode=None, at=None, tool="propose_task", arguments=None):
    """Have TASK's agent offer a task through its MCP server, as Claude Code
    runs it, and return the reply as a request's, or None if it died. With
    MODE `line', the server dies at the ATth line of the helper it reaches.
    Or have it call another TOOL of the server's, with ARGUMENTS."""
    call = dict(jsonrpc="2.0", id=1, method="tools/call",
                params=dict(name=tool, arguments=arguments or dict(title="Fix add", brief="add() subtracts.")))
    argv = [sys.executable, "-I", str(HELPER), "mcp", str(box.state), task["id"]]
    if mode == "line":
        argv = [sys.executable, "-c", LINES, str(HELPER), str(at), str(box.inject / "lines"),
                "mcp", str(box.state), task["id"]]
    ran = subprocess.run(argv, input=json.dumps(call) + "\n", capture_output=True, text=True, env=box.env,
                         cwd="/", timeout=60)
    if ran.returncode == -signal.SIGKILL:
        return None
    replies = [json.loads(line) for line in ran.stdout.splitlines() if line.strip()]
    if ran.returncode or not replies:
        return dict(ok=False, error="The server exited %s, with nothing to say: %s"
                    % (ran.returncode, ran.stderr.strip()[-400:]), traceback=True)
    # A JSON-RPC error is the server's own failure, as a bug it caught, never
    # a refusal of the agent's offer, which comes as a result.
    if "error" in replies[0]:
        return dict(ok=False, error="The server answered with an error: %s" % replies[0]["error"], traceback=True)
    result = replies[0].get("result") or {}
    said = "".join(part.get("text", "") for part in result.get("content") or [])
    return dict(ok=False, error=said) if result.get("isError") else dict(ok=True, result=said)


class Propose(KeepsTask):
    """An agent offers a task, which only its task's record keeps."""
    action = "propose_task"

    def ask(self, box):
        return offer(box, self.task, box.mode, box.at)

    def again(self, box):
        return offer(box, self.task)

    def holds(self, box, problems):
        super().holds(box, problems)
        offers = (box.record(self.task["id"]) or {}).get("offers") or []
        # Offered again, it replaces itself, under its ID.
        if self.final and self.final.get("ok") and [o.get("title") for o in offers] != ["Fix add"]:
            problems.append("offered, and its task's record has %s" % offers)


class Show(KeepsTask):
    """An agent shows an image: whenever the helper stops, the task's
    record names none, or one whose copy is there whole."""
    action = "show_image"
    png = b"\x89PNG\r\n\x1a\n" + b"pixels"

    def prepare(self, box):
        super().prepare(box)
        (Path(self.task["worktree"]) / "shot.png").write_bytes(self.png)

    def show(self, box, mode=None, at=None):
        return offer(box, self.task, mode, at, tool="show_image", arguments=dict(path="shot.png"))

    def ask(self, box):
        return self.show(box, box.mode, box.at)

    def again(self, box):
        return self.show(box)

    def holds(self, box, problems):
        super().holds(box, problems)
        shown = (box.record(self.task["id"]) or {}).get("shown")
        if self.final and self.final.get("ok") and not shown:
            problems.append("said shown, and its task's record names no image")
        if shown:
            copy = box.state / "shown" / self.task["id"] / ("%s.%s" % (shown["id"], shown["kind"]))
            if not copy.exists() or copy.read_bytes() != self.png:
                problems.append("its record names an image whose copy is not there whole")


class ShowSeveral(Show):
    """An agent shows two images together: whenever the helper stops, the
    task's record names none, or two whose copies are each there whole."""

    def prepare(self, box):
        super().prepare(box)
        (Path(self.task["worktree"]) / "after.png").write_bytes(self.png + b"after")

    def show(self, box, mode=None, at=None):
        return offer(box, self.task, mode, at, tool="show_image", arguments=dict(paths=["shot.png", "after.png"]))

    def holds(self, box, problems):
        KeepsTask.holds(self, box, problems)
        shown = (box.record(self.task["id"]) or {}).get("shown")
        if self.final and self.final.get("ok") and not shown:
            problems.append("said shown, and its task's record names no images")
        if shown:
            parts = shown.get("images") or []
            if len(parts) != 2 or shown["id"] != parts[0]["id"]:
                problems.append("its record does not name the two images shown, the first as one alone")
            for part, data in zip(parts, (self.png, self.png + b"after")):
                copy = box.state / "shown" / self.task["id"] / ("%s.%s" % (part["id"], part["kind"]))
                if not copy.exists() or copy.read_bytes() != data:
                    problems.append("its record names an image whose copy is not there whole")


class ShowPage(Show):
    """An agent shows a page it wrote, which is kept as an image is."""
    action = "show_widget"
    code = "<button onclick=\"sendPrompt('Go on')\">Go on</button>"

    def prepare(self, box):
        super().prepare(box)
        # As a task made with `roost-agent-pages' on.
        path = box.state / "tasks" / (self.task["id"] + ".json")
        path.write_text(json.dumps(dict(json.loads(path.read_text()), mayShowPages=True)))

    def show(self, box, mode=None, at=None):
        return offer(box, self.task, mode, at, tool="show_widget",
                     arguments=dict(title="next step", widget_code=self.code))

    def holds(self, box, problems):
        KeepsTask.holds(self, box, problems)
        shown = (box.record(self.task["id"]) or {}).get("shown")
        if self.final and self.final.get("ok") and not shown:
            problems.append("said shown, and its task's record names no page")
        if shown:
            copy = box.state / "shown" / self.task["id"] / ("%s.%s" % (shown["id"], shown["kind"]))
            page = copy.read_text() if copy.exists() else ""
            if html.escape(self.code, quote=True) not in page or not page.endswith("</script>\n"):
                problems.append("its record names a page whose copy is not there whole")


class TakeOffer(KeepsTask):
    """Opening an offer, having its agent do it, or dismissing it."""
    action = "take-offer"

    def prepare(self, box):
        super().prepare(box)
        reply = offer(box, self.task)
        assert reply and reply["ok"], reply
        self.offer = box.record(self.task["id"])["offers"][0]["id"]

    def request(self, box):
        return dict(id=self.task["id"], offer=self.offer)

    def holds(self, box, problems):
        super().holds(box, problems)
        record = box.record(self.task["id"]) or {}
        if self.final and self.final.get("ok") and record.get("offers"):
            problems.append("said taken, and the offer still waits: %s" % record["offers"])


class Create(Scenario):
    """As Emacs asks, with an ID that makes a second request find the first's."""
    action = "create"
    # A helper killed alone just before Git starts, with you asking again in
    # that moment: Emacs's kill takes Git too, and ssh's end leaves the helper.
    # The note isn't handed to Git, or what a hook left would hold it, so a
    # second task can come of it. Nothing but this harness kills so.
    left_out = ("racing",)

    def arrange(self, box):
        self.commit = None
        self.asked = dict(directory=str(box.repo), name="made", socket=box.socket,
                          command=[sys.executable, str(FAKE)], createId="ab" * 8)

    def request(self, box):
        return self.asked

    def holds(self, box, problems):
        final = self.final
        if final and final.get("ok"):
            self.task = final["result"]
            listed = box.helper("list", socket=box.socket)
            ids = [task["id"] for task in listed["result"]] if listed and listed.get("ok") else []
            if ids != [self.task["id"]]:
                problems.append("asked again, and the list has %s rather than %s" % (ids, self.task["id"]))


class CreateFromReady(Create):
    """From a worktree made ahead, which it moves into place and branches:
    cut short anywhere, nothing of it is left but the task, or a worktree
    still made ahead and ready."""

    def arrange(self, box):
        super().arrange(box)
        box.tend_ready()
        self.asked = dict(self.asked, ready=True)

    def holds(self, box, problems):
        super().holds(box, problems)
        box.wait_for_ready()
        listed = box.helper("list", socket=box.socket)
        tasks = [task["worktree"] for task in listed["result"]] if listed and listed.get("ok") else []
        ready = []
        for mark in sorted((box.state / "ready").glob("*.json")):
            if json.loads(mark.read_text()).get("ready") is True:
                ready.append(mark.with_suffix(""))
        known = {str(Path(path).resolve()) for path in [box.repo, *tasks, *ready]}
        for line in box.git("worktree", "list", "--porcelain").splitlines():
            if line.startswith("worktree ") and str(Path(line[len("worktree "):]).resolve()) not in known:
                problems.append("left a worktree no task has, nor ready to take: %s" % line[len("worktree "):])
        for path in ready:
            if box.git("status", "--porcelain", cwd=path):
                problems.append("a worktree ready to take holds changes: %s" % path)


class CreateInTerminal(Create):
    """With the worktree left to the task's runner, which makes it in the
    task's terminal: cut short anywhere, nothing is left but the task,
    whose worktree its runner makes, on its branch, as for any other."""

    def arrange(self, box):
        super().arrange(box)
        self.asked = dict(self.asked, worktreeInTerminal=True)

    def holds(self, box, problems):
        super().holds(box, problems)
        branches = [line for line in box.git("branch", "--format=%(refname:short)").splitlines()
                    if line.startswith("roost/")]
        if not (self.final and self.final.get("ok")):
            if branches:
                problems.append("a task that was never made left its branch: %s" % branches)
            return
        record = box.record(self.task["id"])
        if record and record.get("worktreeComplete") is False and record.get("status") in ("crashed", "failed"):
            # Its window went with the helper: resumed, as you would.
            resumed = box.helper("resume", id=record["id"])
            if not (resumed and resumed.get("ok")):
                problems.append("resuming it was refused: %s" % resumed)
                return
        deadline = time.monotonic() + 30
        while record and record.get("worktreeComplete") is False and time.monotonic() < deadline:
            time.sleep(0.1)
            record = box.record(self.task["id"])
        if not record or record.get("worktreeComplete") is False:
            problems.append("its runner never made its worktree: %s" % record)
            return
        worktree = Path(record["worktree"])
        if box.git("symbolic-ref", "--short", "HEAD", cwd=worktree) != record["branch"]:
            problems.append("its worktree isn't on its branch")
        elif box.git("status", "--porcelain", cwd=worktree):
            problems.append("its worktree holds changes as made")
        if branches != [record["branch"]]:
            problems.append("branches left besides the task's: %s" % branches)


class CreateFromRemote(Create):
    """From a remote-tracking branch, which makes a local one to merge into."""

    def arrange(self, box):
        box.git("init", "-q", "--bare", "-b", "main", str(box.root / "origin.git"))
        box.git("remote", "add", "origin", str(box.root / "origin.git"))
        box.git("push", "-q", "origin", "main:feature")
        box.git("fetch", "-q", "origin")
        super().arrange(box)
        self.asked = dict(self.asked, base="origin/feature")


class CreateFromOffer(Create):
    """From an agent's offer whose take, as it was opened, failed: once its
    task is made, the offer waits no more, however its creation was cut
    short and asked for again."""

    def arrange(self, box):
        super().arrange(box)
        self.parent = box.create(name="parent")
        reply = offer(box, self.parent)
        assert reply and reply["ok"], reply
        self.offer = box.record(self.parent["id"])["offers"][0]["id"]
        self.asked = dict(self.asked, parent=self.parent["id"], offer=self.offer)

    def holds(self, box, problems):
        final = self.final
        if final and final.get("ok"):
            self.task = final["result"]
        records = [box.record(name[:-len(".json")]) for name in box.records() if name.endswith(".json")]
        made = [record for record in records
                if record and record.get("parent") == self.parent["id"] and record.get("offer") == self.offer]
        if len(made) > 1:
            problems.append("its offer made %d tasks" % len(made))
        waiting = [other.get("id") for other in (box.record(self.parent["id"]) or {}).get("offers") or []]
        if made and self.offer in waiting:
            problems.append("its task was made, and its offer still waits")


class CreateFromOfferFailing(CreateFromOffer):
    """From an offer, in a repository whose post-checkout hook writes a file
    and fails: the task doesn't start, and what is left is a failed record
    to look at, made from no offer, so the offer waits, however the
    creation was cut short. Asked again once the hook is put right, the
    same draft makes its task, which takes the offer."""

    def arrange(self, box):
        super().arrange(box)
        # Where Git looks unless told otherwise, as a kill inside a hook
        # tells it: the creation then goes as `CreateFromOffer`'s.
        self.hook = box.repo / ".git" / "hooks" / "post-checkout"
        self.hook.parent.mkdir(exist_ok=True)
        self.hook.write_text("#!/bin/sh\necho made > made-by-hook\nexit 1\n")
        self.hook.chmod(0o755)
        self.went = None

    def again(self, box):
        # After the listings that follow the request cut short.
        records = [box.record(name[:-len(".json")]) for name in box.records() if name.endswith(".json")]
        started = [record for record in records if record and record.get("parent") == self.parent["id"]
                   and record.get("status") != "failed"]
        waiting = [other.get("id") for other in (box.record(self.parent["id"]) or {}).get("offers") or []]
        if not started and self.offer not in waiting:
            self.went = "no task started from its offer, which waits no more"
        # Asked more than once, as after a stale lock is cleared.
        if self.hook.exists():
            self.hook.unlink()
        return super().again(box)

    def holds(self, box, problems):
        super().holds(box, problems)
        if self.went:
            problems.append(self.went)


class CreateFork(Create):
    """A fork of a task, which starts where that task's work stands, read
    with its worktree held: however the fork's creation was cut short, its
    source is as it was, and nothing holds it."""

    def arrange(self, box):
        super().arrange(box)
        self.source = box.create(name="source")
        (Path(self.source["worktree"]) / "left").write_text("not committed\n")
        self.asked = dict(self.asked, directory=self.source["worktree"], base="HEAD", forkFrom=self.source["id"])

    def holds(self, box, problems):
        final = self.final
        if final and final.get("ok"):
            self.task = final["result"]
            if not (Path(self.task["worktree"]) / "left").is_file():
                problems.append("the fork was made without its source's uncommitted file")
        if not (Path(self.source["worktree"]) / "left").is_file():
            problems.append("its source lost its uncommitted file")
        # Finishing the source is refused while anything holds its worktree.
        told = box.helper("discard", id=self.source["id"], dryRun=True)
        if not (told and told.get("ok")):
            problems.append("its source can't be finished: %s" % (told and told.get("error")))


class CreateConversation(Create):
    """A conversation, the first, which makes the repository it is in."""

    def arrange(self, box):
        super().arrange(box)
        self.asked = dict(self.asked, directory="/nowhere", conversation=True)

    def holds(self, box, problems):
        super().holds(box, problems)
        if self.final and self.final.get("ok") and not self.final["result"].get("conversation"):
            problems.append("asked again, and what was made is no conversation")


ALL = [Merge, MergeSquash, MergeAway, SquashAway, MergeTeardown, MergeSubmodule, MergeAgentWorktree, Retire, RetireMerged, RetireResetAway,
       RetireDead, RetireSquashedOnGitHub, Update, UpdateConflict, Discard, DiscardDirty, DiscardTeardown, DiscardMergedBranch,
       DiscardWritingPage,
       Forget, Rename,
       Retarget,
       Stop, Resume, Seen, Turn, Send, Leave, Tell, Wake, Finished, Shell, Attach, Inspect, Look, PullRequest, PullRequestPush, Create, CreateFromRemote,
       Propose, Show, ShowSeveral, ShowPage, TakeOffer, CreateFromOffer, CreateFromOfferFailing, CreateFork, CreateConversation,
       CreateFromReady, CreateInTerminal]
