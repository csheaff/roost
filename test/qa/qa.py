#!/usr/bin/env python3
"""Use Roost in a GUI Emacs of its own, as you would, and check each step.

The Emacs has a plain configuration, its own server, state directory and
tmux socket, and test/fake_claude.py for Claude Code: real Git, tmux and
host helper, without model calls.  Journeys press keys and click with the
mouse through Emacs's command loop.  After each step, the screen is
checked for Lisp errors, a backtrace, and lines of Roost's views cut off
at the window's edge; on macOS it is captured too.  report.html shows
every step and what was wrong.  The run exits 1 if anything was.

    python3 test/qa/qa.py -L ~/code/tmux-control --package-dir ~/.emacs.d/elpa

Emacs needs tmux-control and its dependencies, from -L directories or
package directories, which are read and never written.

With --remote, the tasks are on qa-remote, a host reached over SSH: it is
this machine, behind test/qa/fake_ssh.py, which delays what goes each way
by --latency seconds.  Replies then come as late as a remote host's do.
"""

import argparse
import datetime
import html
import importlib.util
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import uuid

HERE = Path(__file__).resolve().parent
CHECKOUT = HERE.parent.parent
FAKE = HERE.parent / "fake_claude.py"
# Codex, Pi and OpenCode, as the helper's tests have them.
FAKE_AGENT = HERE.parent / "fake_agent.py"
FAKE_SSH = HERE / "fake_ssh.py"
FAKE_GH = HERE / "fake_gh.py"
FAKE_TWG = HERE / "fake_twg.py"
FAKE_GLAB = HERE / "fake_glab.py"

FRAME = (172, 40)
PANEL = 44  # roost-task-panel-width
# The most times one input may have Emacs collect garbage, at its default
# threshold: a key sequence, typing or a click, and what its command sets
# off until Emacs is idle, such as Roost's timer that draws a new draft.
# In a whole run, with up to 39 tasks, none needed more than 7, and C-c r c
# with a tab per task 1.  Before Roost stopped sorting every task for each
# row of the sidebar (#139), that C-c r c needed 40 to 50.  A pause in a
# step whose input needed fewer had another cause, most likely the
# machine's load.
COLLECTIONS = 20

LONG_PROMPT = (
    "Let notes have due dates. " + " ".join(
        "Point %d: say what the due command does with notes that are due on day %d." % (n, n)
        for n in range(1, 16))
    + "\n\nThen add tests for every point above, and keep the existing ones passing.")


class Stuck(Exception):
    """A journey can't go on: what it waited for never came."""


class NotApplicable(Exception):
    """A step that can't be taken here, as clicking a terminal none shows."""


class Known(tuple):
    """An expectation that fails for a known reason, reported but not a problem:
    Known((DESCRIPTION, CHECK)).  The report says when it starts to hold."""


def qa_sidebar(screen):
    """Whether SCREEN shows the sidebar."""
    return any(w["mode"] == "roost-sidebar-list-mode" for w in screen["windows"])


def lisp(value):
    """VALUE as an Emacs Lisp string literal."""
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


class Emacs:
    """The Emacs under test, through emacsclient."""

    def __init__(self, server, reply):
        self.server = server
        # Where Emacs writes what an expression returns, as qa.el's
        # qa-reply says why.
        self.reply = reply

    def eval(self, expression, timeout=60):
        self.reply.unlink(missing_ok=True)
        try:
            reply = subprocess.run(["emacsclient", "--socket-name", self.server, "--eval",
                                    "(qa-reply %s %s)" % (lisp(str(self.reply)), expression)],
                                   capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            # Its command loop is busy, or waits for something.
            raise Stuck("Emacs didn't answer in %ds" % timeout) from None
        said = reply.stderr.strip() or reply.stdout.strip()
        if reply.returncode and said == "*ERROR*: Quit":
            # As qa.el quits a question that opened within it.
            raise Stuck("Emacs quit %s" % expression[:80])
        if reply.returncode:
            raise RuntimeError("emacsclient: %s" % said)
        # Nothing when Emacs exited, as asked.
        return self.reply.read_text(encoding="utf-8").strip() if self.reply.exists() else ""

    def json(self, expression, timeout=60):
        """The JSON in the string EXPRESSION returns."""
        printed = self.eval(expression, timeout)
        # Printed as a Lisp string: only " and \ are escaped.
        return json.loads(re.sub(r'\\(.)', r'\1', printed[1:-1], flags=re.S))


class Run:
    def __init__(self, args):
        self.args = args
        self.out = Path(args.out or tempfile.mkdtemp(prefix="roost-qa-")).resolve()
        self.out.mkdir(parents=True, exist_ok=True)
        self.name = "roost-qa-" + uuid.uuid4().hex[:8]
        # The run's project, state and Emacs, new each time, beside the report.
        self.work = self.out / self.name
        self.work.mkdir()
        # Git as it comes, without your configuration's hooks or signing,
        # and a home of the run's own: no ~/.tmux.conf or shell setup of
        # yours, and the fake agent's transcripts not among your Claude's.
        (self.work / "gitconfig").write_text("")
        home = self.work / "home"
        home.mkdir()
        self.env = dict(os.environ, GIT_CONFIG_GLOBAL=str(self.work / "gitconfig"), GIT_CONFIG_NOSYSTEM="1",
                        HOME=str(home), FAKE_CLAUDE_TRANSCRIPTS="1",
                        # Where tmux and others look besides the home.
                        XDG_CONFIG_HOME=str(home / ".config"), XDG_DATA_HOME=str(home / ".local/share"),
                        XDG_STATE_HOME=str(home / ".local/state"), XDG_CACHE_HOME=str(home / ".cache"))
        # Shell startup files named outside the home, and the tmux you may
        # be running this in.
        for name in ("ZDOTDIR", "BASH_ENV", "ENV", "TMUX", "TMUX_PANE"):
            self.env.pop(name, None)
        # GitHub, as journeys set it: test/qa/fake_gh.py, first on PATH as gh.
        self.github = self.work / "github"
        self.github.mkdir()
        # And Jira: test/qa/fake_twg.py, as twg.
        self.jira = self.work / "jira"
        self.jira.mkdir()
        # And GitLab: test/qa/fake_glab.py, as glab.
        self.gitlab = self.work / "gitlab"
        self.gitlab.mkdir()
        tools = self.work / "tools"
        tools.mkdir()
        for name, fake in (("gh", FAKE_GH), ("twg", FAKE_TWG), ("glab", FAKE_GLAB)):
            (tools / name).write_text('#!/bin/sh\nexec %s %s "$@"\n'
                                      % (shlex.quote(sys.executable), shlex.quote(str(fake))))
            (tools / name).chmod(0o755)
        self.env["PATH"] = "%s:%s" % (tools, self.env.get("PATH", ""))
        self.env["QA_GITHUB"] = str(self.github)
        self.env["QA_JIRA"] = str(self.jira)
        self.env["QA_GITLAB"] = str(self.gitlab)
        self.notes = set()
        # Terminals of your own, as HOST/SOCKET/SESSION: no task's.
        self.plain_terminals = set()
        # Commands run in an Emacs since restarted.
        self.ran = set()
        # The host the tasks are on, and the tmux there, whose sockets
        # tmux-control's setup for a remote host keeps in its home.
        self.host = None
        self.tmux_env = dict(self.env)
        if args.tuned:
            self.notes.add("Emacs had pixel scrolling and a 1 GB GC threshold" + (
                ", idle collection and pane directories" if args.backend == "tmux-control" else ""))
        if args.popular:
            self.notes.add("Emacs had vertico in a posframe, recursive minibuffers and a perspective per task")
        if args.remote:
            self.notes.add("The tasks were on qa-remote, %g s away each way" % args.latency)
            bin = self.work / "bin"
            bin.mkdir()
            (bin / "ssh").write_text('#!/bin/sh\nexec %s %s "$@"\n'
                                     % (shlex.quote(sys.executable), shlex.quote(str(FAKE_SSH))))
            (bin / "ssh").chmod(0o755)
            self.env["PATH"] = "%s:%s" % (bin, self.env.get("PATH", ""))
            self.env["QA_SSH_LATENCY"] = str(args.latency)
            # The host's home, apart from Emacs's as on another machine, and
            # short enough for tmux's sockets in it, which tmux finds by
            # their real path.
            self.remote_home = Path("/tmp") / self.name
            self.remote_home.mkdir()
            self.env["QA_REMOTE_HOME"] = str(self.remote_home)
            self.host = "qa-remote"
            self.tmux_env = dict(self.env, TMUX_TMPDIR=str(self.remote_home / ".tmux-sock"))
        self.emacs = Emacs(self.name, self.work / "reply")
        self.process = None
        self.steps = []
        self.journey = None
        # The questions the journey left open, by id, as you would by
        # clicking elsewhere with one open.
        self.left_open = set()
        self.shots = 0
        self.winid = None

    # Setting up

    def git(self, cwd, *args):
        return subprocess.run(["git", "-C", str(cwd)] + list(args), check=True,
                              capture_output=True, text=True, env=self.env).stdout.strip()

    def project(self):
        """A small project to work in, with one commit."""
        repo = self.work / "notes"
        repo.mkdir()
        (repo / "notes.py").write_text('"""Notes."""\n\nNOTES = []\n\n\ndef add(text):\n    NOTES.append(text)\n')
        (repo / "README.md").write_text("# notes\n\nA small notes module.\n")
        self.git(repo, "init", "-q", "-b", "main")
        for key, value in (("user.name", "Roost QA"), ("user.email", "qa@example.invalid"),
                           ("commit.gpgsign", "false")):
            self.git(repo, "config", key, value)
        self.git(repo, "add", "-A")
        self.git(repo, "commit", "-q", "-m", "Start the notes module")
        return repo

    def configure(self, repo):
        init = self.work / "emacs"
        init.mkdir()
        (init / "early-init.el").write_text(""";;; -*- lexical-binding: t -*-
(setq native-comp-jit-compilation nil
      ;; qa.el advises a primitive, used here only by code run from source.
      native-comp-enable-subr-trampolines nil
      package-enable-at-startup nil
      inhibit-startup-screen t
      frame-inhibit-implied-resize t)
(dolist (parameter '((width . 172) (height . 40) (menu-bar-lines . 0) (tool-bar-lines . 0)
                     (vertical-scroll-bars) (ns-appearance . dark) (ns-transparent-titlebar . t)))
  (push parameter default-frame-alist))
""")
        (init / "init.el").write_text(""";;; The Emacs Roost's QA drives.  -*- lexical-binding: t -*-
(setq package-user-dir %(elpa)s)
(require 'package)
(dolist (directory '(%(packages)s)) (add-to-list 'package-directory-list directory))
(package-initialize)
(dolist (directory '(%(load)s %(checkout)s %(test)s %(qa)s)) (add-to-list 'load-path directory))
(setq inhibit-default-init t
      make-backup-files nil auto-save-default nil create-lockfiles nil use-short-answers t
      ring-bell-function #'ignore frame-title-format "Roost QA" server-name %(server)s)
(load-theme 'modus-vivendi t)
(when (find-font (font-spec :family "Menlo")) (set-face-attribute 'default nil :family "Menlo" :height 150))
(server-start)
(require 'roost)
(require 'qa)
(require 'roost-sweep)
;; Org's first load takes about a second by itself, which the step that
;; opens an Org file would otherwise count as Emacs not responding.
(require 'org)
(setq roost-state-directory %(state)s
      roost-terminal-backend '%(backend)s
      roost-socket-name %(server)s
      roost-hosts '(%(hosts)s)
      roost-agent-commands '(("claude" %(python)s %(fake)s))
      roost-workspace nil
      ;; Nobody focuses this Emacs while you work elsewhere.
      roost-watch-unfocused-interval roost-watch-interval
      roost-notify-function #'ignore)
(when %(remote)s
  ;; TRAMP's ssh runs ssh from PATH, as Roost does; scp would not.
  (setq tramp-default-method "ssh"))
(when %(popular)s
  ;; As many configurations have: completion in a popup, which hides a
  ;; question you click away from, questions within questions, and a
  ;; perspective for each task.
  (setq enable-recursive-minibuffers t)
  (require 'vertico)
  (require 'vertico-posframe)
  (vertico-mode 1)
  (vertico-posframe-mode 1)
  (require 'perspective)
  (setq persp-suppress-no-prefix-key-warning t)
  (persp-mode 1)
  (setq roost-workspace 'perspective))
(when %(tuned)s
  ;; Settings many configurations have, which change how Emacs scrolls
  ;; and collects garbage and, with tmux-control, when it collects and
  ;; how it names a terminal's directory.
  (setq gc-cons-threshold (* 1024 1024 1024) gc-cons-percentage 0.6)
  (pixel-scroll-precision-mode 1)
  (when (eq roost-terminal-backend 'tmux-control)
    (require 'tmux-control)
    (tmux-control-idle-gc-mode 1)
    (add-hook 'tmux-control-mode-hook #'tmux-control-pane-directory-mode)))
(roost--remember-project %(project)s)
(roost-watch-mode 1)
(roost-sidebar-mode 1)
;; The task panel is on from the start.
(keymap-global-set "C-c r" #'roost-dispatch)
(with-current-buffer "*scratch*" (setq default-directory %(project)s))
""" % dict(elpa=lisp(str(self.work / "elpa")),
           packages=" ".join(lisp(str(Path(p).expanduser())) for p in self.args.package_dir),
           load=" ".join(lisp(str(Path(p).expanduser())) for p in self.args.load_path),
           checkout=lisp(str(CHECKOUT)), test=lisp(str(CHECKOUT / "test")), qa=lisp(str(HERE)),
           server=lisp(self.name),
           # Each host's own, in its home, as with Roost's default, when
           # there is more than one: here they share a file system.
           state=lisp("~/.local/share/roost" if self.host else str(self.work / "state")),
           python=lisp(sys.executable), fake=lisp(str(FAKE)), repo=lisp(str(repo) + "/"),
           hosts=self.hosts,
           remote="t" if self.host else "nil",
           tuned="t" if self.args.tuned else "nil",
           popular="t" if self.args.popular else "nil", backend=self.args.backend,
           # The project as Emacs reaches it: on the host, over TRAMP.
           project=lisp(("/ssh:%s:" % self.host if self.host else "") + str(repo) + "/")))
        return init

    def start(self):
        repo = self.project()
        self.init = self.configure(repo)
        self.launch()
        return repo

    def restart(self):
        """Quit Emacs, leaving tmux, the agents and Roost's state as they are,
        and start it again, as after quitting yours."""
        # The commands run so far, which the new Emacs doesn't know.
        self.ran |= set(self.emacs.json("(json-encode (vconcat (qa-commands-run)))"))
        self.emacs.eval("(kill-emacs)", timeout=10) if self.process.poll() is None else None
        self.process.wait(20)
        self.launch()

    def launch(self):
        log = open(self.work / "emacs.log", "a")
        # No site-start.el either: nothing of this machine's own setup.
        self.process = subprocess.Popen([self.args.emacs, "--no-site-file", "--init-directory", str(self.init)],
                                        stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                        env=self.env)
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                sys.exit("Emacs exited; see %s" % (self.work / "emacs.log"))
            try:
                if self.emacs.eval("(featurep 'qa)") == "t":
                    break
            except (RuntimeError, Stuck):
                pass
            time.sleep(0.5)
        else:
            sys.exit("Emacs didn't start its server; see %s" % (self.work / "emacs.log"))
        if not self.emacs.eval("(and (ignore-errors (roost--tmux-load)) t)") == "t":
            sys.exit("Emacs can't load %s: give its directory with -L, or --package-dir" % self.args.backend)
        if self.args.popular and self.emacs.eval("(and (bound-and-true-p vertico-posframe-mode) "
                                                 "(bound-and-true-p persp-mode) t)") != "t":
            sys.exit("With --popular, Emacs needs vertico, vertico-posframe and perspective; see %s"
                     % (self.work / "emacs.log"))
        # Set once it runs: a new frame is kept within the screen, and the
        # panel needs room beside a terminal of 80 columns.
        self.emacs.eval("(set-frame-size nil %d %d)" % FRAME)
        for file in self.args.load:
            try:
                self.emacs.eval("(load %s nil t)" % lisp(str(Path(file).resolve())))
            except RuntimeError as error:
                sys.exit("Couldn't load %s: %s" % (file, error))
        self.emacs.eval("(qa-take-errors)")
        if self.emacs.eval("(qa-watch-pauses)") != "t":
            self.notes.add("This tmux-control has no pause log, so pauses go unchecked")

    def stop(self):
        if self.args.keep:
            # The host's tmux keeps its sockets where tmux-control's setup
            # for a remote host puts them.
            tmux = "tmux -L %s" % self.name
            if self.host:
                tmux = "TMUX_TMPDIR=%s %s" % (shlex.quote(self.tmux_env["TMUX_TMPDIR"]), tmux)
            print("Left running: emacsclient --socket-name %s, %s" % (self.name, tmux))
            return
        try:
            self.emacs.eval("(kill-emacs)", timeout=10)
        except Exception:
            pass
        if self.process:
            try:
                self.process.wait(10)
            except subprocess.TimeoutExpired:
                self.process.kill()
        # With --remote, this machine's tmux too, where a conversation ran.
        for env in ([self.tmux_env, self.env] if self.host else [self.tmux_env]):
            subprocess.run(["tmux", "-L", self.name, "kill-server"], capture_output=True, env=env)
            # tmux leaves the socket's file.
            socket = Path(env.get("TMUX_TMPDIR") or "/tmp") / ("tmux-%d" % os.getuid()) / self.name
            socket.unlink(missing_ok=True)
        if self.host:
            shutil.rmtree(self.remote_home, ignore_errors=True)

    # Driving

    def keys(self, keys):
        self.emacs.eval("(qa-keys %s)" % lisp(keys))
        self.settle()

    def type(self, text):
        self.emacs.eval("(qa-type %s)" % lisp(text))
        self.settle()

    def click(self, label, occurrence=0):
        if self.emacs.eval("(qa-click %s %d)" % (lisp(label), occurrence)) != "t":
            raise Stuck("No button %r on screen to click" % label)
        self.settle()

    def click_text(self, text, mode=None, button=1):
        """Click on TEXT, as shown, in a window in MODE if given, with BUTTON."""
        if self.emacs.eval("(qa-click-text %s %s %d)"
                           % (lisp(text), lisp(mode) if mode else "nil", button)) != "t":
            raise Stuck("No %r on screen to click" % text)
        self.settle()

    def click_in(self, how, what):
        """Click as qa.el's qa-click-HOW does on WHAT: a header line's
        button, the margin beside a line, or a review note."""
        if self.emacs.eval("(qa-click-%s %s)" % (how, lisp(what))) != "t":
            raise Stuck("No %r on screen to click, in a %s" % (what, how))
        self.settle()

    def click_header(self, label, mode):
        """Click on LABEL in the header line of a window in MODE."""
        if self.emacs.eval("(qa-click-header %s %s)" % (lisp(label), lisp(mode))) != "t":
            raise Stuck("No %r on screen to click, in a header of %s" % (label, mode))
        self.settle()

    def answer_popups(self, *labels):
        """Choose LABELS, one each, in the popup menus and dialogs to come:
        the system's own, which no keys or clicks of ours reach."""
        self.emacs.eval("(qa-answer-popups %s)" % " ".join(lisp(label) for label in labels))

    def popups(self):
        """The popup menus and dialogs shown since this was last asked."""
        return self.emacs.json("(json-encode (qa-take-popups))")

    def settle(self, quiet=0.4):
        """Wait until Emacs has taken the input, and a moment for what it started."""
        deadline = time.monotonic() + 20
        while self.emacs.eval("(qa-idle-p)", timeout=max(1, deadline - time.monotonic())) != "t":
            if time.monotonic() > deadline:
                raise Stuck("Emacs didn't take the input in 20s")
            time.sleep(0.1)
        time.sleep(quiet)
        # What garbage Emacs collected since the input is the input's.
        self.emacs.eval("(qa-input-done)")

    def screen(self):
        return self.emacs.json("(qa-screen)")

    def processes(self, own=True):
        """This run's processes, or with OWN false, other QA runs', as lines."""
        lines = subprocess.run(["ps", "-axo", "pid,etime,command"], capture_output=True,
                               text=True).stdout.split("\n")[1:]
        return [line.strip()[:200] for line in lines
                if (self.name in line) == own and "roost-qa-" in line and "ps -axo" not in line]

    def blocked_in(self, line):
        """Where the process on LINE, from `processes', waits, as the system
        calls macOS's `sample' finds it in, or ""."""
        if not shutil.which("sample"):
            return ""
        pid = line.split()[0]
        out = subprocess.run(["sample", pid, "1", "-mayDie"], capture_output=True, text=True).stdout
        calls = re.findall(r"\b(flock|read|__select|poll|kevent|__wait4|__semwait_signal|nanosleep|"
                           r"__psynch_cvwait|recvfrom|__open)\b", out)
        return ", ".join(dict.fromkeys(calls))

    def tmux(self, *args, here=False):
        """What tmux on this run's socket says to ARGS, as lines.  With
        HERE, this machine's own tmux: with --remote the tasks are on the
        host, but a conversation in no project is here."""
        return subprocess.run(["tmux", "-L", self.name] + list(args), capture_output=True,
                              text=True, env=self.env if here else self.tmux_env).stdout.split("\n")[:-1]

    @property
    def hosts(self):
        """`roost-hosts', as Lisp: with --remote, qa-remote and this machine,
        as with a configuration that has a host or two besides its own."""
        return "%s nil" % lisp(self.host) if self.host else "nil"

    @property
    def host_label(self):
        """How Roost names the host the tasks are on."""
        return self.host or "local"

    def leave_question(self):
        """Note the questions open now as left so, as you would by clicking
        elsewhere: not a problem by themselves, unlike those asked after."""
        self.left_open = {question["id"] for question in self.screen()["questions"]}

    def wait(self, what, check, timeout=40):
        """Wait until CHECK, given the screen, holds."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            screen = self.screen()
            if check(screen):
                return screen
            time.sleep(0.5)
        self.step("Still waiting: " + what)
        raise Stuck("Waited %ds for %s" % (timeout, what))

    def until(self, check, timeout):
        """The screen once CHECK holds, or as it is after TIMEOUT seconds."""
        deadline = time.monotonic() + timeout
        while True:
            screen = self.screen()
            if check(screen) or time.monotonic() > deadline:
                return screen
            time.sleep(0.5)

    def dismiss(self):
        """Quit the questions and menu left open, and the drafts."""
        for _ in range(3):
            if not self.screen()["questions"] and self.emacs.eval("(and transient--prefix t)") != "t":
                break
            # C-g quits a question only from within it.
            self.emacs.eval("(when-let* ((window (active-minibuffer-window))) (select-window window))")
            self.keys("C-g")
        self.emacs.eval("(qa-forget-drafts)")
        # Answers to popups that never came.
        self.answer_popups()
        self.popups()
        self.left_open = set()

    def task(self, screen, name):
        return next((task for task in screen["tasks"] if task["name"] == name), None)

    def status(self, name, *statuses, timeout=40):
        return self.wait("%s to be %s" % (name, " or ".join(statuses)),
                         lambda screen: (self.task(screen, name) or {}).get("status") in statuses, timeout)

    # Checking

    def window(self, screen, mode):
        return next((window for window in screen["windows"] if window["mode"] == mode), None)

    def screen_locked(self):
        """Whether macOS has the screen locked, when no window can be captured."""
        registry = subprocess.run(["ioreg", "-n", "Root", "-d1", "-a"], capture_output=True, text=True).stdout
        return bool(re.search(r"<key>CGSSessionScreenIsLocked</key>\s*<true/>", registry))

    def shot_x11(self):
        """Capture the display Emacs is on, under X, as with Xvfb: its root
        window, which a display of Emacs's own shows nothing else on."""
        if not (os.environ.get("DISPLAY") and shutil.which("import")):
            return None
        self.shots += 1
        name = "%s/%02d.png" % (self.name, self.shots)
        subprocess.run(["import", "-window", "root", str(self.out / name)], capture_output=True)
        if not (self.out / name).exists():
            self.notes.add("Some screenshots failed: import could not capture the display")
            return None
        return name

    def shot(self):
        """Capture the frame, on macOS or under X; return the file's name, or None."""
        if self.args.no_shots:
            return None
        if sys.platform != "darwin":
            return self.shot_x11()
        if self.screen_locked():
            self.notes.add("No screenshots while the screen was locked")
            return None
        if self.winid is None:
            source = HERE / "winid.swift"
            self.winid = self.work / "winid"
            if subprocess.run(["swiftc", "-O", "-o", str(self.winid), str(source)],
                              capture_output=True).returncode:
                self.args.no_shots = True
                return None
        pid = self.emacs.eval("(emacs-pid)")
        lines = subprocess.run([str(self.winid), pid], capture_output=True, text=True).stdout.split("\n")
        windows = sorted((line.split() for line in lines if line.strip()),
                         key=lambda w: -float(w[1]) * float(w[2]))
        if not windows:
            return None
        self.shots += 1
        name = "%s/%02d.png" % (self.name, self.shots)
        subprocess.run(["screencapture", "-x", "-o", "-l", windows[0][0], str(self.out / name)],
                       capture_output=True)
        if not (self.out / name).exists():
            self.notes.add("Some screenshots failed: macOS may need to let this terminal record the screen")
            return None
        return name

    def step(self, title, expect=(), streaming=False, previewing=False):
        """Check the screen as it is now, against the rules and EXPECT.
        STREAMING says agents are printing, so a terminal can't be caught
        matching tmux's capture of its pane, which is left unchecked.
        PREVIEWING says a question shows what each choice would, such as
        another task's terminal."""
        self.settle()
        screen = self.screen()
        problems = ["Error: " + error for error in self.emacs.json("(json-encode (vconcat (qa-take-errors)))")]
        # By input: a pause in the step was an input's garbage if one had
        # Emacs collect it often, and more likely the machine's load if none did.
        collections = self.emacs.json("(json-encode (vconcat (mapcar #'vconcat (qa-take-collections))))")
        heavy = [entry for entry in collections if entry[1] > COLLECTIONS]
        problems += ["%s had Emacs collect garbage %d times (%.2f s), more than the %d one input may"
                     % (input, count, seconds, COLLECTIONS) for input, count, seconds in heavy]
        problems += ["Emacs stopped responding: %s. The step's input had it collect garbage %d times (%.2f s): %s"
                     % (pause, sum(entry[1] for entry in collections), sum(entry[2] for entry in collections),
                        "the garbage of %s" % ", ".join(entry[0] for entry in heavy) if heavy
                        else "none often enough to explain it, so the machine's load, or a timer's "
                             "or tmux's output, more likely")
                     for pause in self.emacs.json("(json-encode (vconcat (qa-take-pauses)))")]
        for name in screen["buffers"]:
            if name == "*Backtrace*":
                problems.append("A backtrace is showing")
        # A question you aren't in can be out of sight, as a completion
        # popup hides one you click away from: what waits for it waits
        # unseen.
        questions = screen["questions"]
        self.left_open &= {question["id"] for question in questions}
        if not screen["in-question"]:
            if screen["held"]:
                problems.append("Roost holds %d back until questions you aren't in are done: %s"
                                % (screen["held"], ", ".join(repr(q["prompt"]) for q in questions)))
            asked = [q for q in questions if q["id"] not in self.left_open]
            if asked:
                problems.append("A question is open that you aren't in: %s"
                                % ", ".join(repr(q["prompt"]) for q in asked))
        task = screen.get("task")
        frames = screen.get("frames") or {}
        # By key: tasks can share a name.  The sidebar, one for every frame,
        # marks the task opened last, so with one frame, that frame's.
        # Collapsed, it lists no task to mark.
        if (task and len(frames) == 1 and qa_sidebar(screen) and not screen.get("sidebar-collapsed")
                and screen.get("marked") != task["key"]):
            problems.append("The sidebar marks %s, not %s, the frame's task (%s)"
                            % (screen.get("marked"), task["key"], task["name"]))
        docked = {(window.get("frame"), window["buffer"]) for window in screen["windows"] if window.get("side")}
        for window in screen["windows"]:
            if not window.get("side") and (window.get("frame"), window["buffer"]) in docked:
                problems.append("%s shows twice in a frame: docked, and beside it" % window["buffer"])
            if window.get("terminal") and not window.get("child") and window["terminal"] not in self.plain_terminals:
                own = (frames.get(window.get("frame")) or None) if window.get("frame") in frames else task
                if not own:
                    problems.append("%s, a terminal, is on screen with no task for its frame" % window["buffer"])
                elif window["terminal"] != own["terminal"] and not previewing:
                    problems.append("%s, another task's terminal, is beside %s's" % (window["buffer"], own["name"]))
            if window["mode"] == "roost-sidebar-list-mode" and window["total"] != screen["sidebar-width"]:
                problems.append("The sidebar is %d columns wide, not %d" % (window["total"], screen["sidebar-width"]))
            # Not while a question is open: ghostel-tmux leaves a terminal's
            # rows as they are until the minibuffer closes, so one that Magit
            # or a menu resized just before is a row off for as long.
            if window.get("short") and not screen.get("prompt"):
                # A pane on its way to its window's size, as takes a moment
                # over a slow connection: it has to get there.
                short, deadline = window["short"], time.monotonic() + 8
                while short and time.monotonic() < deadline:
                    time.sleep(0.25)
                    short = self.emacs.json("(json-encode (qa-rows-short %s))" % lisp(window["buffer"]))
                if short:
                    problems.append("%s has %d rows fewer than its window, which tmux has not resized it to"
                                    % (window["buffer"], short))
                else:
                    # As it is at its size: what it showed above its screen
                    # on the way there was measured less the rows it lacked.
                    window["history"] = self.emacs.json("(json-encode (qa-history-shown %s))" % lisp(window["buffer"]))
            if window.get("history") and self.args.backend == "ghostel-tmux" and window["history"] <= 3:
                # As in `drift': a pane made narrower keeps above its screen
                # what tmux scrolled away.
                self.notes.add("A pane made narrower showed lines above tmux's screen, as Ghostel wraps it")
            elif window.get("history"):
                # Nothing here scrolls a terminal back: it showed history by itself.
                problems.append("%s shows %d lines of history above its screen" % (window["buffer"], window["history"]))
            if window.get("terminal") and window.get("pane") and not streaming:
                drift = self.drift(window)
                if drift:
                    problems.append(drift)
            if window.get("overflow"):
                over = window["overflow"]
                problems.append("%s: %d lines cut off at the window's edge (%d px), the first %d px: %r" % (
                    window["buffer"], len(over["lines"]), over["width"], over["lines"][0][1],
                    over["lines"][0][0].strip()[:60]))
        known = []
        for expectation in expect:
            description, check = expectation[:2]
            raised = False
            try:
                ok = check(screen)
            except Exception as error:
                ok, raised = False, True
                description += " (%s)" % error
            # A check that broke is a problem, known or not: only its plain
            # failure is the known behavior.
            if isinstance(expectation, Known) and not raised:
                if ok:
                    self.notes.add("A known problem no longer happens, so it can be an expectation: "
                                   + description)
                else:
                    known.append(description)
            elif not ok:
                problems.append("Expected: " + description)
        self.steps.append(dict(journey=self.journey, title=title, problems=problems, known=known,
                               shot=self.shot(), screen=screen, collections=collections))
        mark = "✗" if problems else "✓"
        print("  %s %s" % (mark, title))
        for problem in problems:
            print("      " + problem)
        for description in known:
            print("      known: " + description)
        return screen

    def drift(self, window, timeout=3):
        """How WINDOW's terminal differs from what tmux has in its pane, or None.
        Output on its way may take a moment to show.  A dead pane is left out:
        tmux writes its "Pane is dead" line there without telling its control
        clients, and the view keeps the agent's last output whole.  So is a
        pane whose tmux server ended, as when its host restarts: the view
        keeps it too."""
        deadline = time.monotonic() + timeout
        while True:
            ours = self.emacs.json("(json-encode (qa-terminal-screen %s))" % lisp(window["buffer"])) or []
            # Pane ids start again on each machine's tmux.
            here = bool(self.host) and (window.get("terminal") or "").startswith("local/")
            theirs = [line.rstrip() for line in self.tmux("capture-pane", "-p", "-t", window["pane"], here=here)]
            # Asked after each capture: the pane can die while it is compared.
            dead = self.tmux("display-message", "-p", "-t", window["pane"], "#{pane_dead}", here=here)
            if dead == ["1"] or not (dead or self.tmux("list-sessions", "-F", "#{session_id}", here=here)):
                return None
            while theirs and not theirs[-1]:
                theirs.pop()
            if ours == theirs or time.monotonic() > deadline:
                break
            time.sleep(0.25)
        if ours == theirs:
            return None
        if self.args.backend == "ghostel-tmux":
            # A pane made narrower wraps its lines again.  tmux then scrolls
            # the top of its screen into its history, and Ghostel keeps it
            # on screen while there is room below, so its screen is tmux's
            # with a few lines above until the program draws again.
            for above in range(1, 4):
                if ours[above:] == theirs:
                    self.notes.add("A pane made narrower showed lines above tmux's screen, as Ghostel wraps it")
                    return None
        row = next((i for i, (a, b) in enumerate(zip(ours, theirs)) if a != b), min(len(ours), len(theirs)))
        return "%s shows other than tmux's pane %s, from row %d: %r, where tmux has %r" % (
            window["buffer"], window["pane"], row + 1, (ours[row:row + 1] or [""])[0][:50],
            (theirs[row:row + 1] or [""])[0][:50])

    # Reporting

    def report(self):
        failed = [step for step in self.steps if step["problems"]]
        # What no journey reaches: where the next one should go.
        try:
            self.not_run = [command for command in self.emacs.json("(json-encode (vconcat (qa-commands-not-run)))")
                            if command not in self.ran]
        except (RuntimeError, Stuck, ValueError):
            self.not_run = None
        rows = []
        journey = None
        for step in self.steps:
            if step["journey"] != journey:
                journey = step["journey"]
                rows.append("<h2>%s</h2>" % html.escape(journey))
            problems = "".join("<li>%s</li>" % html.escape(p) for p in step["problems"]) + "".join(
                '<li class="known">Known: %s</li>' % html.escape(k) for k in step.get("known", []))
            windows = "".join(
                "<details><summary>%s (%s, %d×%d)%s</summary><pre>%s</pre></details>" % (
                    html.escape(w["buffer"]), html.escape(w["mode"]), w["columns"], w["lines"],
                    "".join(" · %s %s" % (label, html.escape(w[key]))
                            for key, label in (("terminal", "session"), ("tabs", "tabs")) if w.get(key)),
                    html.escape(w["text"]))
                for w in step["screen"]["windows"])
            shot = ('<img src="%s" alt="The frame after: %s">' % (step["shot"], html.escape(step["title"]))
                    if step["shot"] else "")
            said = "".join("<p><small>%s: %s</small></p>" % (label, html.escape(step["screen"][key]))
                           for key, label in (("echo", "Echo area"), ("prompt", "Minibuffer"))
                           if step["screen"].get(key))
            if step.get("collections"):
                said += "<p><small>Garbage collected after: %s</small></p>" % html.escape(", ".join(
                    "%s %d (%.2f s)" % tuple(entry) for entry in step["collections"]))
            rows.append('<section class="%s"><h3>%s %s</h3><ul>%s</ul>%s%s%s</section>' % (
                "bad" if step["problems"] else "good", "✗" if step["problems"] else "✓",
                html.escape(step["title"]), problems, said, shot, windows))
        (self.out / "report.html").write_text("""<!doctype html>
<meta charset="utf-8"><title>Roost QA</title>
<style>
body { font: 15px/1.45 -apple-system, system-ui, sans-serif; margin: 2rem auto; max-width: 1100px;
       padding: 0 1rem; background: #fff; color: #222; }
@media (prefers-color-scheme: dark) { body { background: #111; color: #ddd; } }
section { border-left: 4px solid #3a3; padding: .2rem 1rem; margin: 1rem 0; }
section.bad { border-color: #c33; }
img { max-width: 100%%; border-radius: 6px; }
pre { overflow-x: auto; font-size: 12px; }
li { color: #c33; }
li.known { color: #888; }
</style>
<h1>Roost QA</h1>
<p>%s · %d steps, %d with problems · Roost at %s</p>
%s
%s
""" % (datetime.datetime.now().strftime("%Y-%m-%d %H:%M"), len(self.steps), len(failed),
       html.escape(self.git(CHECKOUT, "rev-parse", "--short", "HEAD")
                   + (" with changes" if self.git(CHECKOUT, "status", "--porcelain") else "")),
       "".join("<p><em>%s.</em></p>" % html.escape(note) for note in sorted(self.notes)),
       "\n".join(rows) + (
           "<h2>Commands no journey ran</h2><p>%d of Roost's and tmux-control's: %s</p>" % (
               len(self.not_run), html.escape(", ".join(self.not_run)))
           if self.not_run else "")))
        return failed


# Journeys

def journey(title):
    def wrap(function):
        function.title = title
        return function
    return wrap


@journey("The sweep, in a GUI frame")
def sweep(qa, repo):
    """test/roost-sweep.el's rules where text is measured in pixels."""
    started = time.monotonic()
    # About ten minutes in a whole run with other runs beside it, as the
    # sweep has grown: a hang still ends it.
    result = qa.emacs.json("(qa-sweep)", timeout=1200)
    qa.notes.add("The sweep took %ds in the GUI frame" % (time.monotonic() - started))
    qa.step("Every view, state, button and key", expect=[
        ("all of the sweep's tests ran, not %d" % result["ran"], lambda _: result["ran"] >= 4)] + [
        ("%s passes: %s" % (p["test"], p["condition"][:300]), lambda _: False) for p in result["problems"]])


@journey("Start a task and answer it")
def answer(qa, repo):
    # With workspaces, the sidebar waits for a task's.
    workspaces = qa.emacs.eval("(and (roost--workspace-backend) t)") == "t"
    qa.step("Roost with no tasks", expect=[
        ("no sidebar, with no task's workspace", lambda s: not qa_sidebar(s)) if workspaces else
        ("the sidebar says there are none",
         lambda s: "No tasks" in qa.window(s, "roost-sidebar-list-mode")["text"])])
    qa.keys("C-c r")
    qa.step("The menu", expect=[("it offers a new task", lambda s: any("New task" in w["text"] for w in s["windows"]))])
    qa.keys("c")
    qa.step("A new task's draft", expect=[
        ("the draft is selected", lambda s: s["selected"] and qa.window(s, "roost-compose-mode")["selected"])])
    qa.type("ask git status --short")
    qa.keys("C-c C-c")
    qa.status("ask-git-status-short", "permission")
    qa.step("The agent asks", expect=[
        ("the sidebar shows it asking",
         lambda s: "permission" in qa.window(s, "roost-sidebar-list-mode")["text"])])
    qa.keys("C-c r n")
    qa.wait("its terminal", lambda s: any(w["mode"].startswith("tmux-control") and w["selected"]
                                          for w in s["windows"]))
    qa.step("Its terminal, and its panel beside it", expect=[
        ("the panel says to answer in the terminal",
         lambda s: "Answer it in its terminal" in qa.window(s, "roost-task-info-mode")["text"])])
    qa.type("yes\r")
    qa.status("ask-git-status-short", "ready", "idle")
    qa.step("Answered", expect=[
        ("the panel no longer asks",
         lambda s: "Answer it in its terminal" not in qa.window(s, "roost-task-info-mode")["text"])])


@journey("n says where it went and why, and goes back")
def next_waiting(qa, repo):
    """n from a file you are working on: the echo area says which task it
    opened and why, and keeps saying so as its terminal takes focus.  Once
    none waits, n offers the way back to the file, and goes there."""
    qa.keys("C-x C-f")
    qa.type(str(repo / "notes.py") + "\r")
    qa.wait("notes.py", lambda s: s["selected"] == "notes.py")
    asking = new_task(qa, "ask git branch --list")
    qa.status(asking, "permission")
    # Its turn ends while you are back in notes.py, so it waits for you.
    streaming = new_task(qa, "stream next 16 0.4")
    # Roost opens a task it made once its host has replied, which on a slow
    # host can be after the task is listed: go back only once it has, as
    # you would, or it opens over notes.py.
    qa.wait("it to open", lambda s: (s.get("task") or {}).get("name") == streaming)
    perspective = qa.emacs.eval("(roost--workspace-backend)") == "perspective"
    if perspective:
        # In a task's perspective, notes.py would count as that task's.
        qa.keys("M-x")
        qa.type("persp-switch\r")
        qa.wait("which perspective", lambda s: s["prompt"])
        qa.type("main\r")
    qa.keys("C-x b")
    qa.type("notes.py\r")
    qa.wait("notes.py", lambda s: s["selected"] == "notes.py")
    qa.status(streaming, "ready")
    others = [t["name"] for t in qa.screen()["tasks"] if t["waiting"] and t["name"] not in (asking, streaming)]
    if others:
        raise Stuck("Other tasks wait as well: %s" % ", ".join(others))
    qa.step("Two tasks wait, and you are in notes.py", expect=[
        ("no sidebar in main", lambda s: not qa_sidebar(s)) if perspective else
        ("the sidebar says both wait", lambda s: "permission" in qa.window(s, "roost-sidebar-list-mode")["text"]
         and "ready" in qa.window(s, "roost-sidebar-list-mode")["text"])])

    if not perspective:
        # Too narrow for a word beside a dozen columns of the name: each
        # keeps its name, and a mark at the row's end stands for the word.
        widen = ("(let ((window (get-buffer-window roost--sidebar-buffer)))"
                 " (setq roost-sidebar-width %d)"
                 " (window-resize window (- %d (window-total-width window)) t t))")
        default = int(qa.emacs.eval("roost-sidebar-width"))
        qa.emacs.eval(widen % (18, 18))
        # Put back even if the step stops: later journeys read whole words.
        try:
            qa.wait("the narrow sidebar", lambda s: qa.window(s, "roost-sidebar-list-mode")["total"] == 18)
            qa.step("A narrow sidebar", expect=[
                ("the one asking keeps its name, and has a ?",
                 lambda s: cut_name(asking, sidebar_row(qa, s, asking), r" \?")),
                ("the one that finished has a disc",
                 lambda s: cut_name(streaming, sidebar_row(qa, s, streaming), r" ●"))])
        finally:
            qa.emacs.eval(widen % (default, default))
        qa.wait("the sidebar as it was", lambda s: qa.window(s, "roost-sidebar-list-mode")["total"] == default)

    def opened(name):
        return lambda s: (s.get("task") or {}).get("name") == name and selected_terminal(s)

    qa.keys("C-c r n")
    qa.wait(asking + "'s terminal", opened(asking))
    said = "permission · %s: Asks to run git branch --list; 1 more waiting" % asking
    qa.step("n opens the one asking", expect=[
        ("the echo area says which, why and how many more", lambda s: s["echo"] == said)])
    # Its terminal and panel draw, and its host is asked again.
    time.sleep(3)
    qa.step("Still said as its terminal has focus", expect=[
        ("the echo area says it still", lambda s: s["echo"] == said),
        ("its terminal is selected", opened(asking))])
    qa.type("yes\r")
    qa.status(asking, "ready", "idle")
    qa.keys("C-c r n")
    qa.wait(streaming + "'s terminal", opened(streaming))
    qa.step("n opens the one that finished", expect=[
        ("the echo area says its reply, and that none else waits",
         lambda s: s["echo"] == "ready · %s: Streamed next; no more waiting" % streaming)])
    qa.keys("C-c r n")
    qa.step("None waits", expect=[
        ("n says so, and offers the way back",
         lambda s: s["echo"] == "No tasks are waiting for you; n again goes back to notes.py"),
        ("it stays", opened(streaming))])
    qa.keys("C-c r n")
    qa.wait("notes.py", lambda s: s["selected"] == "notes.py")
    qa.step("n again goes back", expect=[
        ("to notes.py", lambda s: s["selected"] == "notes.py"),
        ("and says so", lambda s: s["echo"] == "Back to notes.py"),
        ("no terminal is selected", lambda s: not selected_terminal(s))])


@journey("Fold and unfold a long prompt")
def fold(qa, repo):
    qa.keys("C-c r c")
    qa.type(LONG_PROMPT)
    qa.keys("C-c C-c")
    screen = qa.wait("the long task", lambda s: any(t["name"].startswith("let-notes") for t in s["tasks"]))
    name = next(t["name"] for t in screen["tasks"] if t["name"].startswith("let-notes"))
    qa.status(name, "ready", "idle")
    qa.keys("C-c r l")
    qa.type(name + "\r")
    # Once its changes are in: they may still be refreshing when it first shows.
    qa.wait("its panel", lambda s: "▸ Details" in panel_text(qa, s)
            and "Refreshing" not in panel_text(qa, s))
    # Beside its terminal, the prompt is one quiet line, at the foot.
    line = lambda s: next((line for line in panel_text(qa, s).split("\n")
                           if line.startswith("▸ ") and line != "▸ Details"), None)
    folded = qa.step("Its panel folds the prompt to a line", expect=[
        ("the line starts as the prompt does", lambda s: (line(s) or "").startswith("▸ " + LONG_PROMPT[:20])),
        ("the prompt is nowhere else", lambda s: "Show the whole prompt" not in panel_text(qa, s))])
    label = line(folded)
    qa.click(label)
    qa.step("Unfolded", expect=[
        ("its start, with a way to see the rest",
         lambda s: "▾ Prompts" in panel_text(qa, s) and "Show the whole prompt" in panel_text(qa, s)),
        ("point on the way back", lambda s: s["at"] == "▾ Prompts")])
    qa.click("Show the whole prompt")
    qa.step("Shown whole", expect=[
        ("the whole prompt, with a way to fold it",
         lambda s: "Collapse prompt" in panel_text(qa, s)
         and "keep the existing ones passing" in panel_text(qa, s)),
        ("point on the way back", lambda s: s["at"] == "Collapse prompt")])
    qa.click("Collapse prompt")
    qa.click("▾ Prompts")
    qa.step("Folded again", expect=[
        ("the panel as it was",
         lambda s: unclocked(panel_text(qa, s)) == unclocked(panel_text(qa, folded))),
        ("point on the way back", lambda s: s["at"] == label)])


def panel_fits(qa, screen):
    """Whether the panel is there just when its terminal keeps 80 columns.
    Without it, the terminal would lose the panel's width to it."""
    terminal = next(w for w in screen["windows"] if w["mode"].startswith("tmux-control"))
    panel = qa.window(screen, "roost-task-info-mode")
    if panel:
        return terminal["columns"] >= 80
    return terminal["columns"] - PANEL < 80


def unclocked(text):
    """TEXT without the times that change as it waits, as "ready for 3s"."""
    return re.sub(r"\bfor \d+[smhd]\b", "for …", text)


@journey("Resize the frame")
def resize(qa, repo):
    """The panel docks while the terminal keeps 80 columns, and steps aside otherwise."""
    qa.keys("C-c r c")
    qa.type("Say hello")
    qa.keys("C-c C-c")
    # Its pane, not the buffer that stands in for it while a host's
    # session attaches: Emacs waits on TRAMP inside the attach, and runs
    # no window change hook, so the panel steps aside only once it is done.
    qa.wait("its terminal", lambda s: any(w["mode"] == "tmux-control-mode" and w["selected"]
                                          for w in s["windows"]))
    # Heights a laptop's screen has room for: a frame is kept within it.
    for columns, lines in ((100, 30), (150, 40), (220, 40)):
        qa.emacs.eval("(set-frame-size nil %d %d)" % (columns, lines))
        qa.step("%d×%d" % (columns, lines), expect=[
            ("the frame is %d×%d" % (columns, lines),
             lambda s, size=(columns, lines): (s["frame"]["columns"], s["frame"]["lines"]) == size),
            ("the sidebar is still there", lambda s: qa.window(s, "roost-sidebar-list-mode")),
            ("the panel is there just when the terminal keeps 80 columns beside it",
             lambda s: panel_fits(qa, s))])
    qa.emacs.eval("(set-frame-size nil %d %d)" % FRAME)
    # Seen while its terminal shows: unseen, it would wait on you, and n in
    # the next journey would go to it.
    qa.status("say-hello", "ready", "idle")


@journey("Commit, then merge")
def merge(qa, repo):
    qa.keys("C-c r c")
    qa.type("ask sh -c \"printf 'Buy milk\\n' > TODO.md && git add TODO.md && git commit -qm 'Add a to-do list'\"")
    qa.keys("C-c C-c")
    screen = qa.wait("the merge task", lambda s: any(t["name"].startswith("ask-sh") for t in s["tasks"]))
    name = next(t["name"] for t in screen["tasks"] if t["name"].startswith("ask-sh"))
    qa.status(name, "permission")
    qa.keys("C-c r n")
    qa.wait("its terminal", lambda s: any(w["mode"].startswith("tmux-control") and w["selected"]
                                          for w in s["windows"]))
    qa.step("n goes to the task that asks", expect=[
        ("its panel is beside the terminal", lambda s: panel_text(qa, s).startswith(name))])
    qa.type("yes\r")
    qa.status(name, "ready", "idle")
    # Listed under Committed: before, it can show between the agent's add and commit.
    qa.wait("its commit", lambda s: re.search(r"Committed\n\s*TODO\.md",
                                              (qa.window(s, "roost-task-info-mode") or {}).get("text", "")))
    qa.step("Committed", expect=[
        ("the panel lists the commit's file", lambda s: "Committed" in qa.window(s, "roost-task-info-mode")["text"]),
        ("and says m merges it", lambda s: "m merges it" in qa.window(s, "roost-task-info-mode")["text"])])
    # With Magit open beside its terminal, as after a review.
    magit = qa.emacs.eval("(and (require 'magit nil t) t)") == "t" and not qa.host
    if magit:
        qa.keys("C-c r r")
        qa.wait("Magit", lambda s: qa.window(s, "magit-status-mode"))
    qa.keys("C-c r m")
    qa.wait("the question", lambda s: s["prompt"])
    qa.step("Merging asks first", expect=[("it names the task", lambda s: name in (s["prompt"] or ""))])
    qa.type("y")
    qa.wait("the task to go", lambda s: qa.task(s, name) is None)
    side = ("roost-sidebar-list-mode", "roost-task-info-mode")
    main = lambda s: [w["buffer"] for w in s["windows"] if w["mode"] not in side]
    qa.step("Merged", expect=[
        ("main has the commit", lambda s: "Add a to-do list" in qa.git(repo, "log", "--format=%s", "-3")),
        ("no window is left on its Magit", lambda s: not qa.window(s, "magit-status-mode")),
        # Not the same buffer in the windows its terminal and Magit had.
        ("nor two on one buffer", lambda s: len(main(s)) == len(set(main(s)))),
        ("the echo area says what it did", lambda s: (s["echo"] or "").startswith("Squashed " + name))])


@journey("Review in Magit and send a note")
def review(qa, repo):
    if qa.emacs.eval("(and (require 'magit nil t) t)") != "t":
        qa.notes.add("No review journey: Magit isn't loaded")
        return
    if qa.host:
        # Each of its many Git calls takes round trips: most of a minute.
        qa.notes.add("No review journey: Magit over TRAMP's ssh method is too slow on a host this far "
                     "away, which is why roost-doctor suggests tramp-rpc")
        return
    qa.keys("C-c r c")
    qa.type("ask sh -c \"echo 'TODAY = None' >> notes.py && echo 'Due dates.' >> README.md\"")
    qa.keys("C-c C-c")
    screen = qa.wait("the review task", lambda s: any(t["name"].startswith("ask-sh-c-echo") for t in s["tasks"]))
    name = next(t["name"] for t in screen["tasks"] if t["name"].startswith("ask-sh-c-echo"))
    qa.status(name, "permission")
    qa.wait("its terminal", lambda s: any(w["mode"].startswith("tmux-control") and w["selected"]
                                          for w in s["windows"]))
    qa.type("yes\r")
    qa.status(name, "ready", "idle")
    qa.keys("C-c r r")
    qa.wait("Magit", lambda s: (qa.window(s, "magit-status-mode") or {}).get("selected"))
    qa.step("Magit on its worktree", expect=[
        ("it shows the change to notes.py", lambda s: "notes.py" in qa.window(s, "magit-status-mode")["text"])])
    # To the added line in the file's diff, below the agent's reply that names it.
    qa.keys("C-s")
    qa.type("+TODAY")
    qa.keys("RET ;")
    qa.wait("the note box", lambda s: (qa.window(s, "roost-note-box-mode") or {}).get("selected"))
    qa.step("A box under the line", expect=[
        ("it is a frame of its own", lambda s: qa.window(s, "roost-note-box-mode")["child"]),
        ("the task is still the frame's, for the checks", lambda s: (s.get("task") or {}).get("name") == name)])
    qa.type("Call it DUE_TODAY.")
    qa.keys("C-c C-c")
    qa.wait("the note under its line", lambda s: "Call it DUE_TODAY." in
            (qa.window(s, "magit-status-mode") or {}).get("text", ""))
    qa.step("The note shows under its line")
    qa.keys("@")
    qa.wait("the draft", lambda s: (qa.window(s, "roost-send-mode") or {}).get("selected"))
    qa.step("A prompt with the note", expect=[
        ("the draft quotes the note", lambda s: "DUE_TODAY" in qa.window(s, "roost-send-mode")["text"])])
    qa.keys("C-c C-c")
    qa.status(name, "ready", "idle")
    qa.wait("the agent to get it", lambda s: any(
        w["mode"].startswith("tmux-control") and "DUE_TODAY" in w["text"] for w in s["windows"]), timeout=20)
    qa.step("The agent has the note")
    # Each file's diff from the panel has a buffer of its own.
    open_task(qa, name)
    diffs = lambda s: [w for w in s["windows"] if w["mode"] == "magit-diff-mode"]
    open_diffs = ("(length (seq-filter (lambda (buffer) (eq (buffer-local-value 'major-mode buffer) "
                  "'magit-diff-mode)) (buffer-list)))")
    qa.wait("its changed files", lambda s: "README.md" in panel_text(qa, s))
    qa.click("notes.py")
    qa.wait("the diff of notes.py", lambda s: any("+TODAY = None" in w["text"] for w in diffs(s)))
    qa.click("README.md")
    qa.wait("the diff of README.md", lambda s: any("+Due dates." in w["text"] for w in diffs(s)))
    qa.step("A file's diff from the panel, then another's", expect=[
        ("in the window the first had", lambda s: len(diffs(s)) == 1),
        ("the first still open", lambda s: qa.emacs.eval(open_diffs) == "2"),
        ("beside the terminal", lambda s: terminals(s)),
        ("and the panel", lambda s: "README.md" in panel_text(qa, s))])
    qa.keys("q")
    qa.wait("the first diff", lambda s: any("+TODAY = None" in w["text"] for w in diffs(s)))
    qa.step("q goes back to the first", expect=[
        ("in the same window", lambda s: len(diffs(s)) == 1)])


@journey("Review notes, changed, cancelled, removed and discarded")
def notes(qa, repo):
    """In Magit on a task's changes, a note's box closes without saving on
    C-c C-k, and its Remove button removes the note.  ' goes to a note;
    C-c ; and a click on one offer to edit, send or discard it; and a click
    in the margin beside a line starts one there.  = shows the whole file,
    and roost-discard-notes discards the notes left, after asking."""
    if qa.emacs.eval("(and (require 'magit nil t) t)") != "t":
        qa.notes.add("No review notes journey: Magit isn't loaded")
        return
    if qa.host:
        qa.notes.add("No review notes journey: Magit over TRAMP's ssh method is too slow on a host this far away")
        return
    # Named apart from other journeys' tasks, which new_task and
    # sidebar_row, by its first 12 characters, need.
    name = new_task(qa, "ask echo 'def due(note):' >> notes.py && echo '    return note' >> notes.py")
    answer_yes(qa, name)
    pane = qa.screen()["task"]["pane"]
    qa.keys("C-c r r")
    qa.wait("Magit", lambda s: (qa.window(s, "magit-status-mode") or {}).get("selected"))
    magit = lambda s: (qa.window(s, "magit-status-mode") or {}).get("text", "")
    box = lambda s: qa.window(s, "roost-note-box-mode")

    def to_line(text):
        qa.keys("M-<")
        qa.keys("C-s")
        qa.type(text)
        qa.keys("RET")

    def write(text):
        qa.wait("the note box", lambda s: (box(s) or {}).get("selected"))
        qa.type(text)
        qa.keys("C-c C-c")
        qa.wait("the note under its line", lambda s: text in magit(s))

    to_line("+def due")
    qa.keys(";")
    write("Say what is due.")
    to_line("+def due")
    qa.keys(";")
    qa.wait("the note box", lambda s: (box(s) or {}).get("selected"))
    qa.step("; on a noted line edits its note", expect=[
        ("the box holds the note", lambda s: "Say what is due." in box(s)["text"]),
        ("and offers to remove it", lambda s: " Remove " in box(s)["header"]
         and box(s)["header"].startswith(" Edit the note on notes.py:8"))])
    qa.keys("M->")
    qa.type(" By when?")
    qa.keys("C-c C-k")
    qa.wait("the box to close", lambda s: not box(s))
    qa.step("C-c C-k closes it, the note as it was", expect=[
        ("the note unchanged", lambda s: "Say what is due." in magit(s) and "By when?" not in magit(s)),
        ("back in Magit", lambda s: qa.window(s, "magit-status-mode")["selected"])])
    to_line("+def due")
    qa.keys(";")
    qa.wait("the note box", lambda s: (box(s) or {}).get("selected"))
    qa.click_in("header", " Remove ")
    qa.wait("the box to close", lambda s: not box(s))
    qa.step("Its Remove button removes it", expect=[
        ("the note is gone", lambda s: "Say what is due." not in magit(s)),
        ("the echo area says it has none", lambda s: (s["echo"] or "") == "%s has no review notes" % name),
        ("back in Magit", lambda s: qa.window(s, "magit-status-mode")["selected"])])
    to_line("+def due")
    qa.keys(";")
    write("Name the due date.")
    to_line("+    return note")
    qa.keys(";")
    write("Return a copy.")
    qa.keys("M-<")
    qa.keys("'")
    qa.wait("which note", lambda s: (s["prompt"] or "").startswith("Go to note"))
    qa.type("2.\t\r")
    qa.wait("its line", lambda s: s["line"].startswith("+    return note"))
    qa.step("' goes to a note", expect=[
        ("point on its line", lambda s: s["line"].startswith("+    return note")),
        ("in Magit", lambda s: qa.window(s, "magit-status-mode")["selected"])])
    actions = ["Edit…", "Send to the Agent", "Discard"]
    qa.answer_popups("Edit…")
    qa.keys("C-c ;")
    qa.wait("the note box", lambda s: (box(s) or {}).get("selected"))
    qa.step("C-c ; offers what to do with the note, Edit… its box", expect=[
        ("edit, send or discard it", lambda s: [p["items"] for p in qa.popups()] == [actions]),
        ("the box holds it", lambda s: "Return a copy." in box(s)["text"])])
    qa.keys("C-c C-k")
    qa.wait("the box to close", lambda s: not box(s))
    qa.answer_popups("Discard")
    qa.keys("C-c ;")
    qa.wait("the note to go", lambda s: "Return a copy." not in magit(s))
    qa.step("Discard discards it", expect=[
        ("chosen from the same menu", lambda s: [p["chose"] for p in qa.popups()] == ["Discard"]),
        ("the other note stays", lambda s: "Name the due date." in magit(s))])
    qa.answer_popups("Send to the Agent")
    qa.click_in("note", "Name the due date.")
    qa.wait("word it went", lambda s: (s["echo"] or "").startswith("Sent the note on notes.py:8"))
    qa.step("A click on a note sends it alone", expect=[
        ("the click offered it", lambda s: [p["items"] for p in qa.popups()] == [actions]),
        ("the note is cleared", lambda s: "Name the due date." not in magit(s)),
        ("the agent has it", lambda s: "Name the due date." in "".join(qa.tmux("capture-pane", "-p", "-J", "-t", pane)))])
    qa.click_in("margin", "+    return note")
    qa.wait("the note box", lambda s: (box(s) or {}).get("selected"))
    qa.step("A click beside a line starts a note on it", expect=[
        ("the box says which line", lambda s: box(s)["header"].startswith(" Note on notes.py:9"))])
    write("Keep it short.")
    # On the file, under its section's heading.
    to_line("Unstaged changes")
    qa.keys("C-n =")
    diff = lambda s: (qa.window(s, "magit-diff-mode") or {}).get("text", "")
    qa.wait("the whole file", lambda s: '"""Notes."""' in diff(s))
    qa.step("= shows the whole file, its changes marked", expect=[
        ("its first line, far from the change", lambda s: '"""Notes."""' in diff(s)),
        ("and the change", lambda s: "+def due(note):" in diff(s)),
        ("with the note under its line", lambda s: "Keep it short." in diff(s)),
        ("it is selected", lambda s: qa.window(s, "magit-diff-mode")["selected"])])
    qa.keys("q")
    qa.keys("M-x")
    qa.wait("the question", lambda s: s["prompt"])
    qa.type("roost-discard-notes\r")
    qa.wait("whether to discard them", lambda s: (s["prompt"] or "").startswith("Discard 1 review note for " + name))
    qa.type("y")
    qa.wait("the note to go", lambda s: "Keep it short." not in magit(s))
    qa.step("roost-discard-notes discards the rest, after asking", expect=[
        ("the echo area says so", lambda s: (s["echo"] or "") == "Discarded the review notes for " + name),
        ("the panel counts none", lambda s: "review note" not in panel_text(qa, s))])


@journey("What changed since you looked")
def since_looked(qa, repo):
    """A task you never looked at says so, until v marks it looked at,
    opening nothing; once its agent changes more, its row, panel, Magit
    and m say what changed since, as they do after a look in Magit."""
    if qa.emacs.eval("(and (require 'magit nil t) t)") != "t":
        qa.notes.add("No since-you-looked journey: Magit isn't loaded")
        return
    if qa.host:
        qa.notes.add("No since-you-looked journey: Magit over TRAMP's ssh method is too slow on a host "
                     "this far away")
        return
    # A name of its own, as a journey after looks for its task by name,
    # short enough that what changed fits beside it in the sidebar.
    name = "milk-list"
    qa.keys("C-c r c")
    qa.wait("the draft", lambda s: (qa.window(s, "roost-compose-mode") or {}).get("selected"))
    qa.keys("C-c C-n")
    qa.wait("the question", lambda s: s["prompt"])
    qa.type(name + "\r")
    qa.type("ask echo Milk > LIST.md")
    qa.keys("C-c C-c")
    qa.wait("the task", lambda s: qa.task(s, name))
    row = lambda s: sidebar_row(qa, s, name)
    answer_yes(qa, name)
    qa.wait("the mark", lambda s: row(s).endswith("not looked at"))
    qa.step("Not looked at yet", expect=[
        ("the panel says so, naming v, and r once, in the next step",
         lambda s: "Not looked at yet: v marks it looked at\n" in panel_text(qa, s)
         and "in Magit: r" in panel_text(qa, s) and ": r opens it" not in panel_text(qa, s)),
        ("it doesn't wait on you", lambda s: qa.task(s, name)["status"] == "idle")])
    # As for a task you judged by its panel, from its row.
    to_sidebar(qa)
    if qa.emacs.eval("(qa-goto-row %s)" % lisp(name)) != "t":
        raise Stuck("No row for %s in the sidebar" % name)
    qa.keys("v")
    qa.wait("the mark to go", lambda s: row(s) == name)
    qa.step("v marks it looked at", expect=[
        ("the echo area says so", lambda s: "Marked %s as looked at" % name in (s["echo"] or "")),
        ("the panel no longer says it isn't", lambda s: "Not looked at" not in panel_text(qa, s)
         and "since you looked" not in panel_text(qa, s)),
        ("it opens nothing", lambda s: not qa.window(s, "magit-status-mode")
         and (qa.window(s, "roost-sidebar-list-mode") or {}).get("selected"))])
    # More from its agent, not committed: counted from v's look.
    qa.keys("C-c r e")
    qa.wait("the prompt", lambda s: s["prompt"])
    qa.type("ask echo Butter >> LIST.md\r")
    answer_yes(qa, name)
    qa.wait("the count", lambda s: "since you looked" in panel_text(qa, s))
    qa.step("Changed since v", expect=[
        ("the panel counts from there, naming v, and r once, in the next step",
         lambda s: re.search(r"1 file changed since you looked, \d+[smhd]\w* ago: v marks it looked at\n",
                             panel_text(qa, s))),
        ("the sidebar says so", lambda s: row(s).endswith("1 file changed"))])
    qa.keys("C-c r r")
    qa.wait("Magit", lambda s: (qa.window(s, "magit-status-mode") or {}).get("selected"))
    qa.step("Looked at in Magit", expect=[
        ("it shows LIST.md", lambda s: "LIST.md" in qa.window(s, "magit-status-mode")["text"]),
        ("with what changed since v's look", lambda s: re.search(
            r"Changed since you last looked, \d+[smhd]\w* ago \(1\)\nLIST\.md  \+1 −0",
            qa.window(s, "magit-status-mode")["text"]))])
    open_task(qa, name)
    qa.wait("the panel to take in the look", lambda s: "since you looked" not in panel_text(qa, s))
    qa.step("Nothing changed since", expect=[
        ("the sidebar has no mark", lambda s: row(s) == name),
        # Right after the look, with nothing from its agent since.
        ("nor does the panel say so", lambda s: "since you looked" not in panel_text(qa, s))])
    # More from its agent, committed: what you saw and what's new.
    qa.keys("C-c r e")
    qa.wait("the prompt", lambda s: s["prompt"])
    qa.type("ask echo Eggs >> LIST.md && git add LIST.md && git commit -qm 'Add a list'\r")
    answer_yes(qa, name)
    qa.wait("the count", lambda s: "since you looked" in panel_text(qa, s))
    qa.step("Changed since you looked", expect=[
        ("the panel says how much, that r shows it, and v",
         lambda s: re.search(r"1 file changed since you looked, \d+[smhd]\w* ago: r shows them, v marks it looked at",
                             panel_text(qa, s))),
        ("the sidebar says so", lambda s: row(s).endswith("1 file changed")),
        ("it still doesn't wait on you", lambda s: qa.task(s, name)["status"] == "idle")])
    qa.keys("C-c r m")
    qa.wait("the question", lambda s: s["prompt"])
    qa.step("m says so", expect=[
        ("before it asks", lambda s: (s["prompt"] or "").startswith("1 file changed since you looked.  "))])
    qa.type("n")
    qa.keys("C-c r r")
    qa.wait("the section", lambda s: "Changed since you last looked" in
            (qa.window(s, "magit-status-mode") or {}).get("text", ""))
    qa.step("Magit shows what changed since", expect=[
        # Fold marks in the fringe, and the cursor, show in the text read.
        ("beside the unmerged commits", lambda s: re.search(
            r"Changed since you last looked, \d+[smhd]\w* ago \(1\)\nLIST\.md  \+1 −0\n\n\w*U\w*nmerged into main",
            qa.window(s, "magit-status-mode")["text"]))])
    qa.keys("C-s")
    qa.type("Changed since")
    qa.keys("RET RET")
    qa.wait("the diff", lambda s: (qa.window(s, "magit-diff-mode") or {}).get("selected"))
    qa.step("RET shows the changes", expect=[
        ("only what's new", lambda s: "+Eggs" in qa.window(s, "magit-diff-mode")["text"]
         and "+Milk" not in qa.window(s, "magit-diff-mode")["text"])])
    qa.wait("the mark to go", lambda s: "changed" not in row(s))
    qa.step("Looked at again", expect=[("the sidebar has no mark", lambda s: row(s) == name)])
    # Its whole diff is a look too, with no new file left out of it.
    open_task(qa, name)
    qa.keys("C-c r e")
    qa.wait("the prompt", lambda s: s["prompt"])
    qa.type("ask echo Bread >> LIST.md && git commit -qam 'Add bread'\r")
    answer_yes(qa, name)
    qa.wait("the count", lambda s: "1 file changed since you looked" in panel_text(qa, s))
    qa.keys("C-c r D")
    qa.wait("the diff", lambda s: (qa.window(s, "magit-diff-mode") or {}).get("selected"))
    qa.wait("the mark to go", lambda s: "changed" not in row(s))
    qa.step("D is a look too", expect=[
        ("it shows the task's changes", lambda s: "+Bread" in qa.window(s, "magit-diff-mode")["text"]),
        ("and the sidebar has no mark", lambda s: row(s) == name),
        ("nor the panel a count", lambda s: "since you looked" not in panel_text(qa, s))])


def panel_text(qa, screen):
    """The docked panel's text, or else that of the first task panel on screen."""
    docked = next((w for w in screen["windows"]
                   if w["mode"] == "roost-task-info-mode" and w.get("side") == "right"), None)
    text = (docked or qa.window(screen, "roost-task-info-mode") or {}).get("text", "")
    # Docked, the button that collapses it comes before the task's name.
    return text[2:] if text.startswith("» ") else text


def terminals(screen, terminal=None):
    """The terminal windows on SCREEN, or those of TERMINAL's session."""
    return [w for w in screen["windows"]
            if w.get("terminal") and (terminal is None or w["terminal"] == terminal)]


def selected_terminal(screen):
    return next((w for w in screen["windows"] if w.get("terminal") and w["selected"]), None)


def tabs_shown(screen):
    """The tabs over the selected terminal: in its window, or, split into
    panes, in the top-left one."""
    selected = selected_terminal(screen)
    if not selected:
        return ""
    return next((w["tabs"] for w in terminals(screen, selected["terminal"]) if w.get("tabs")), "")


@journey("Drafts from an error, a file and a URL")
def drafts(qa, repo):
    """Where the work is starts the draft, and cancelling it goes back
    there: a compilation error, and as Embark acts on them, a file and a
    URL, which leave a draft you have written in alone."""
    qa.keys("C-x C-f")
    qa.type(str(repo / "notes.py") + "\r")
    qa.wait("notes.py", lambda s: s["selected"] == "notes.py")
    # Or `compile' asks to save what other journeys left modified, as
    # the Org heading that records its task.
    qa.emacs.eval("(save-some-buffers t)")
    qa.keys("M-x")
    qa.type("compile\r")
    qa.wait("the compile command", lambda s: (s["prompt"] or "").startswith("Compile command"))
    qa.keys("C-a C-k")
    qa.type("printf 'notes.py:7: NameError: name NOTE is not defined\\n'; false\r")
    qa.wait("the compilation", lambda s: qa.emacs.eval(
        '(when-let* ((buffer (get-buffer "*compilation*"))) (with-current-buffer buffer'
        ' (and (not (get-buffer-process buffer)) (string-match-p "exited abnormally" (buffer-string)) t)))') == "t")
    qa.keys("C-x b")
    qa.type("*compilation*\r")
    qa.keys("M-<")
    qa.keys("n")
    qa.keys("C-c r c")
    qa.wait("the draft", lambda s: (qa.window(s, "roost-compose-mode") or {}).get("selected"))
    qa.step("The error as the prompt", expect=[
        ("its line, with its place",
         lambda s: "notes.py:7: NameError: name NOTE is not defined" in qa.window(s, "roost-compose-mode")["text"]),
        ("in the project", lambda s: re.search(r"Project .*/notes\b", qa.window(s, "roost-compose-mode")["text"]))])
    qa.keys("C-c C-k")
    qa.wait("whether to discard it", lambda s: (s["prompt"] or "").startswith("Discard this task draft"))
    qa.type("y")
    qa.step("Cancelled", expect=[
        ("back in the compilation", lambda s: s["selected"] == "*compilation*"),
        ("no draft shown", lambda s: not qa.window(s, "roost-compose-mode"))])
    qa.keys("C-x b")
    qa.type("notes.py\r")
    qa.keys("M-x")
    qa.type("roost-new-task-from-file\r")
    qa.wait("which file", lambda s: (s["prompt"] or "").startswith("New task about"))
    qa.keys("C-a C-k")
    qa.type(str(repo / "notes.py") + "\r")
    qa.wait("the draft", lambda s: (qa.window(s, "roost-compose-mode") or {}).get("selected"))
    qa.type("Explain add")
    qa.step("A draft about the file", expect=[
        ("named from the top of its checkout, under what you wrote",
         lambda s: "Explain add\n\nnotes.py" in qa.window(s, "roost-compose-mode")["text"])])
    qa.keys("M-x")
    qa.type("roost-new-task-from-url\r")
    qa.wait("which URL", lambda s: (s["prompt"] or "").startswith("New task about"))
    qa.type("https://example.com/issues/4\r")
    qa.wait("the draft", lambda s: (qa.window(s, "roost-compose-mode") or {}).get("selected"))
    qa.step("The written draft kept", expect=[
        ("what you wrote", lambda s: "Explain add" in qa.window(s, "roost-compose-mode")["text"]),
        ("and not the URL", lambda s: "example.com" not in qa.window(s, "roost-compose-mode")["text"])])


@journey("A draft's project, agent and issue, changed")
def draft_fields(qa, repo):
    """C-c C-p, C-c C-a and C-c C-t change a new task's draft before it
    starts: another project, Pi rather than Claude Code, and one of your
    Jira work items, whose key leads the task's name, then one of the
    project's GitHub issues, whose title and text become the prompt.  The
    task's panel names the issue, its pull request draft closes it, and
    C-c C-k there leaves the pull request unmade."""
    ledger = qa.work / "ledger"
    if not ledger.exists():
        ledger.mkdir()
        (ledger / "ledger.py").write_text('"""A ledger."""\n\nENTRIES = []\n')
        qa.git(ledger, "init", "-q", "-b", "main")
        for key, value in (("user.name", "Roost QA"), ("user.email", "qa@example.invalid")):
            qa.git(ledger, "config", key, value)
        qa.git(ledger, "add", "-A")
        qa.git(ledger, "commit", "-q", "-m", "Start the ledger")
    issue = dict(number=7, title="Entries lose their order", body="Adding an entry puts it first.",
                 labels=[dict(name="bug")], url="https://github.com/qa/ledger/issues/7")
    github(qa, issues=[issue])
    (qa.jira / "issues.json").write_text(json.dumps([dict(
        key="PROJ-3", url="https://qa.atlassian.net/browse/PROJ-3",
        # Its text in a rich-text field of the site's, which a list leaves out.
        fields=dict(summary="Totals round half a cent down", labels=["money"], status=dict(name="To Do"),
                    description=None,
                    customfield_10042=dict(type="doc", version=1, content=[dict(type="paragraph", content=[
                        dict(type="text", text="Half a cent rounds down, not up.")])])))]))
    qa.emacs.eval("(setq qa-agents (cons roost-default-agent roost-agent-commands)"
                  " roost-agent-commands (cons (list \"pi\" %s %s \"pi\") roost-agent-commands))"
                  % (lisp(sys.executable), lisp(str(FAKE_AGENT))))
    draft = lambda s: (qa.window(s, "roost-compose-mode") or {}).get("text", "")
    try:
        qa.keys("C-c r c")
        qa.wait("the draft", lambda s: (qa.window(s, "roost-compose-mode") or {}).get("selected"))
        qa.keys("C-c C-p")
        qa.wait("which project", lambda s: (s["prompt"] or "").startswith("Project: "))
        qa.type("Other directory…\r")
        if qa.host:
            # This machine and qa-remote, starting on the draft's.
            qa.wait("which host", lambda s: (s["prompt"] or "").startswith("Host: "))
            qa.keys("RET")
        qa.wait("which directory", lambda s: (s["prompt"] or "").startswith("Project checkout"))
        # Beside the notes, the project used last there, as the ledger is.
        qa.step("Another directory, on the draft's host", expect=[
            ("on its host", lambda s: s["prompt"] == "Project checkout on %s: " % qa.host_label),
            ("in the folder above the project used last there",
             lambda s: s["minibuffer"] == ("/ssh:%s:" % qa.host if qa.host else "") + str(qa.work) + "/")])
        qa.type("ledger/\r")
        qa.wait("the project", lambda s: re.search(r"Project .*/ledger\b", draft(s)))
        qa.keys("C-c C-a")
        qa.wait("which agent", lambda s: (s["prompt"] or "").startswith("Agent"))
        qa.type("pi\r")
        qa.wait("the agent", lambda s: re.search(r"Agent +pi\b", draft(s)))
        qa.keys("C-c C-t")
        qa.wait("which issue", lambda s: (s["prompt"] or "").startswith("Issue"))
        qa.type("PROJ-3 Totals round half a cent down\r")
        qa.wait("the work item", lambda s: re.search(r"Issue +PROJ-3 ", draft(s)))
        qa.step("A draft from a Jira work item", expect=[
            ("its key and summary, and what its key is for",
             lambda s: re.search(r"Issue +PROJ-3 Totals round half a cent down\s+C-c C-t · the branch leads with its key",
                                 draft(s))),
            ("a name that starts with its key", lambda s: re.search(r"Name +PROJ-3-totals-round-half", draft(s))),
            ("its summary and the text of its site's rich-text field as the prompt",
             lambda s: "Totals round half a cent down\n\nHalf a cent rounds down, not up.\n\n"
             "This is Jira issue PROJ-3: https://qa.atlassian.net/browse/PROJ-3" in draft(s))])
        # GitHub's issue in its place, the prompt with it.
        qa.keys("C-c C-t")
        qa.wait("which issue", lambda s: (s["prompt"] or "").startswith("Issue"))
        qa.type("#7 Entries lose their order\r")
        qa.wait("the issue", lambda s: re.search(r"Issue +#7 ", draft(s)))
        qa.step("A draft in another project, for Pi, from an issue", expect=[
            ("its project", lambda s: re.search(r"Project .*/ledger\b", draft(s))),
            ("its agent", lambda s: re.search(r"Agent +pi\b", draft(s))),
            ("its issue, which its pull request will close",
             lambda s: re.search(r"Issue +#7 Entries lose their order\s+C-c C-t · the pull request will close it",
                                 draft(s))),
            ("the issue's title and text as its prompt",
             lambda s: "Entries lose their order\n\nAdding an entry puts it first.\n\n"
             "This is GitHub issue #7: https://github.com/qa/ledger/issues/7" in draft(s))])
        before = {t["key"] for t in qa.screen()["tasks"]}
        qa.keys("C-c C-c")
        screen = qa.wait("the task", lambda s: {t["key"] for t in s["tasks"]} - before)
        name = next(t["name"] for t in screen["tasks"] if t["key"] not in before)
        qa.status(name, "ready", "idle")
        qa.wait("its panel", lambda s: panel_text(qa, s).startswith(name))
        # Over SSH the terminal's first screen comes a moment after it opens.
        qa.wait("its agent's first screen",
                lambda s: any("FAKE_AGENT_READY" in w["text"] for w in terminals(s)))
        worktree = task_worktree(qa, name)
        qa.step("A Pi task in the other project", expect=[
            ("its worktree is the ledger's", lambda s: qa.git(worktree, "log", "--format=%s", "-1") == "Start the ledger"),
            ("Pi is its agent", lambda s: any("FAKE_AGENT_READY" in w["text"] for w in terminals(s))),
            ("its panel names the issue",
             lambda s: re.search(r"Issue\n\s*#7  Entries lose their order", panel_text(qa, s)))])
        # Work to propose, as its agent would commit it.
        (Path(worktree) / "ORDER.md").write_text("Newest last.\n")
        qa.git(worktree, "add", "ORDER.md")
        qa.git(worktree, "commit", "-qm", "Keep entries in order")
        # Its agent reported nothing of it, so asked for, as with g.
        qa.keys("C-c r g")
        qa.wait("its commit", lambda s: "Committed" in panel_text(qa, s))
        qa.keys("C-c r P")
        qa.wait("the pull request's draft", lambda s: (qa.window(s, "roost-pr-mode") or {}).get("selected"))
        qa.step("Its pull request closes the issue", expect=[
            ("the draft says so", lambda s: "Closes #7" in qa.window(s, "roost-pr-mode")["text"])])
        made = lambda: [line for line in ((qa.github / "log").read_text() if (qa.github / "log").exists() else "")
                        .splitlines() if line.startswith('["pr", "create"')]
        before = made()
        qa.keys("C-c C-k")
        qa.wait("whether to discard it", lambda s: (s["prompt"] or "").startswith("Discard this pull request"))
        qa.type("y")
        qa.step("C-c C-k leaves it unmade", expect=[
            ("the draft is gone", lambda s: not qa.window(s, "roost-pr-mode")),
            ("its terminal is selected again", shows(qa, name)),
            ("no pull request was made", lambda s: made() == before)])
        # Gone, as new tasks start in the project of the task you were on
        # last, and the journeys after start theirs in notes.
        qa.keys("C-c r x")
        qa.wait("the question", lambda s: "Discard it?" in (s["prompt"] or ""))
        qa.type("y")
        qa.wait("the word to type", lambda s: "Type discard" in (s["prompt"] or ""))
        qa.type("discard\r")
        qa.wait("the task to go", lambda s: qa.task(s, name) is None, timeout=30)
    finally:
        qa.emacs.eval("(setq roost-agent-commands (cdr qa-agents))")
        github(qa, issues=[])
        (qa.jira / "issues.json").unlink(missing_ok=True)


def budget_project(qa):
    """A second project, budget, which the sidebar offers for a new task, as
    if a task had been there: Roost remembers each project it starts one in.
    Return its directory and its label there."""
    budget = qa.work / "budget"
    if not budget.exists():
        budget.mkdir()
        (budget / "budget.py").write_text('"""A budget."""\n\nLIMIT = 100\n')
        qa.git(budget, "init", "-q", "-b", "main")
        for key, value in (("user.name", "Roost QA"), ("user.email", "qa@example.invalid")):
            qa.git(budget, "config", key, value)
        qa.git(budget, "add", "-A")
        qa.git(budget, "commit", "-q", "-m", "Start the budget")
    place = ("/ssh:%s:" % qa.host if qa.host else "") + str(budget) + "/"
    qa.emacs.eval("(progn (roost--remember-project %s) (roost--redraw))" % lisp(place))
    return place, qa.host_label + " · budget"


@journey("A task started with clicks")
def by_clicks(qa, repo):
    """A project you used, its tasks gone, stays in the sidebar under
    "Start a task in": a click there drafts a task in it, and a click on
    the draft's Create starts it.  "Other directory…" asks for a host and
    a folder, Cancel drops its draft, and X on a project stops listing it."""
    place, label = budget_project(qa)
    draft = lambda s: qa.window(s, "roost-compose-mode") or {}
    offered = lambda s: re.search(r"Start a task in\n(?:.*\n)*? %s +\+" % re.escape(label), sidebar_rows(s))
    qa.wait("the project in the sidebar", offered)
    qa.step("A project with no tasks, below the tasks", expect=[
        ("under Start a task in", offered),
        ("with Other directory… last",
         lambda s: re.search(r"Start a task in\n(?:.*\n)* Other directory… +\+\n*\Z", sidebar_rows(s)))])
    qa.emacs.eval("(qa-scroll-to-text %s \"roost-sidebar-list-mode\")" % lisp(label))
    qa.click_text(label, "roost-sidebar-list-mode")
    qa.wait("the draft", lambda s: draft(s).get("selected"))
    qa.step("A click drafts a task there", expect=[
        ("in that project", lambda s: re.search(r"Project .*/budget\b", draft(s)["text"])),
        ("with Create and Cancel buttons", lambda s: draft(s).get("header", "").endswith(" Cancel   Create "))])
    qa.type("Count the entries")
    known = {t["key"] for t in qa.screen()["tasks"]}
    qa.click_in("header", " Create ")
    screen = qa.wait("the task", lambda s: {t["key"] for t in s["tasks"]} - known)
    name = next(t["name"] for t in screen["tasks"] if t["key"] not in known)
    qa.status(name, "ready", "idle")
    worktree = task_worktree(qa, name)
    qa.step("Create starts it", expect=[
        ("in the budget", lambda s: qa.git(worktree, "log", "--format=%s", "-1") == "Start the budget"),
        ("the project, with a task, is no longer offered", lambda s: not offered(s))])
    # A folder typed, not chosen in the system's dialog, which nothing here
    # could answer; on two hosts, the host first from a menu.
    qa.emacs.eval("(setq use-file-dialog nil)")
    try:
        if qa.host:
            qa.emacs.eval("(qa-answer-popups %s)" % lisp(qa.host_label))
        qa.emacs.eval("(qa-scroll-to-text %s \"roost-sidebar-list-mode\")" % lisp("Other directory…"))
        qa.click_text("Other directory…", "roost-sidebar-list-mode")
        qa.wait("which directory", lambda s: (s["prompt"] or "").startswith("Project checkout"))
        qa.type("budget/\r")
        qa.wait("the draft", lambda s: draft(s).get("selected"))
        qa.step("Other directory… drafts a task in the folder chosen", expect=[
            ("in that folder", lambda s: re.search(r"Project .*/budget\b", draft(s)["text"]))])
        qa.click_in("header", " Cancel ")
        qa.wait("the draft to go", lambda s: not draft(s))
        qa.step("Cancel drops the draft", expect=[("no draft", lambda s: not draft(s))])
    finally:
        qa.emacs.eval("(setq use-file-dialog t)")
    # Gone, as new tasks start in the project of the task you were on last;
    # with no work in it, retired.
    open_task(qa, name)
    qa.keys("C-c r x")
    qa.wait("the question", lambda s: (s["prompt"] or "").startswith("Retire " + name))
    qa.type("y")
    qa.wait("the task to go", lambda s: qa.task(s, name) is None, timeout=30)
    qa.wait("the project offered again", offered)
    qa.emacs.eval("(qa-take-popups)")
    qa.emacs.eval("(qa-answer-popups \"Forget\")")
    qa.emacs.eval("(qa-scroll-to-text %s \"roost-sidebar-list-mode\")" % lisp(label))
    qa.click_text(label, "roost-sidebar-list-mode", 3)
    qa.wait("the project to go", lambda s: label not in sidebar_rows(s))
    qa.step("Forget, from its menu, stops listing it", expect=[
        ("the echo area says so", lambda s: s["echo"] == "Roost no longer offers " + qa.emacs.json(
            "(json-encode (roost--project-label %s))" % lisp(place)))])


@journey("A conversation in no project")
def conversation(qa, repo):
    """One click on "New conversation" opens an agent's terminal, with
    nothing to write first, under a heading of its own; it is in no
    project of yours, and x ends it."""
    qa.emacs.eval("(qa-scroll-to-text %s \"roost-sidebar-list-mode\")" % lisp("New conversation"))
    known = {t["key"] for t in qa.screen()["tasks"]}
    qa.click_text("New conversation", "roost-sidebar-list-mode")
    screen = qa.wait("the conversation", lambda s: {t["key"] for t in s["tasks"]} - known)
    name = next(t["name"] for t in screen["tasks"] if t["key"] not in known)
    qa.status(name, "ready", "idle")
    qa.wait("its terminal", shows(qa, name))
    worktree = task_worktree(qa, name)
    home = json.loads(qa.emacs.eval("(roost--field (seq-find (lambda (task) (equal (roost--field task 'name) %s))"
                                    " (roost-tasks)) 'repo)" % lisp(name)))
    qa.step("A click opens a conversation's terminal", expect=[
        ("named for when it started", lambda s: re.fullmatch(r"Conversation \d\d:\d\d", name)),
        ("its terminal is open", shows(qa, name)),
        ("under Conversations", lambda s: re.search(r"· Conversations +\+\n(?:.*\n)*? *%s" % re.escape(name),
                                                    sidebar_rows(s))),
        ("in no project of yours", lambda s: str(repo) not in worktree and home.endswith("/conversations")),
        ("which isn't offered to start a task in",
         lambda s: not re.search(r"Start a task in\n(?:.*\n)*? \S+ · conversations", sidebar_rows(s)))])
    qa.keys("C-c r x")
    qa.wait("the question", lambda s: (s["prompt"] or "").startswith("Retire " + name))
    qa.type("y")
    qa.wait("the conversation to go", lambda s: qa.task(s, name) is None, timeout=30)
    qa.step("x ends it", expect=[("its folder is gone", lambda s: not os.path.exists(worktree))])


@journey("A task's next steps, with clicks")
def clicks(qa, repo):
    """With a hand on the mouse: a prompt drafted from a task's row menu
    goes with its Send button, and a click on "m merges it" in the panel
    merges the task, the question answered in the dialog a click brings."""
    # Not ask sh -c, which merge's task is named after.
    name = new_task(qa, "ask env sh -c \"printf 'Pay rent\\n' > RENT.md && git add RENT.md && git commit -qm 'Add rent'\"")
    qa.status(name, "permission")
    open_task(qa, name)
    qa.type("yes\r")
    qa.status(name, "ready", "idle")
    qa.wait("its commit", lambda s: "m merges it" in panel_text(qa, s))
    qa.emacs.eval("(qa-answer-popups \"Send prompt…\")")
    qa.emacs.eval("(qa-sidebar-show-row %s)" % lisp(name))
    qa.click_text(name, "roost-sidebar-list-mode", 3)
    draft = lambda s: qa.window(s, "roost-send-mode") or {}
    qa.wait("the draft", lambda s: draft(s).get("selected"))
    qa.step("A prompt drafted from its row's menu", expect=[
        ("with Cancel, Attach and Send", lambda s: draft(s).get("header", "").endswith(" Cancel   Attach   Send "))])
    qa.type("How are you?")
    qa.click_in("header", " Send ")
    qa.wait("the agent to get it", lambda s: any("PROMPT How are you?" in w["text"] for w in terminals(s)))
    qa.step("Send sends it", expect=[
        ("the draft is gone", lambda s: not draft(s)),
        ("the echo area says so", lambda s: "Sent to " + name in (s["echo"] or ""))])
    qa.status(name, "ready", "idle")
    qa.wait("the panel's next step", lambda s: "m merges it" in panel_text(qa, s))
    qa.emacs.eval("(qa-take-popups)")
    qa.emacs.eval("(qa-answer-popups \"Yes\")")
    qa.click_text("merges it", "roost-task-info-mode")
    qa.wait("the task to go", lambda s: qa.task(s, name) is None)
    popups = qa.emacs.json("(json-encode (qa-take-popups))")
    qa.step("A click on m merges it merges it", expect=[
        ("main has the commit", lambda s: "Add rent" in qa.git(repo, "log", "--format=%s", "-3")),
        ("the question came as a dialog naming the task",
         lambda s: any(p.get("kind") == "dialog" and name in p.get("title", "") for p in popups))])


def names_changing(text, name, how, path):
    """Whether TEXT has the line naming the tasks that change PATH, HOW
    ("also" or "already"), and NAME among them: one line, whatever their
    number, which for more than one says "change"."""
    return any(re.search(r"\b%s\b" % re.escape(name), line)
               and re.search(r" %s changes? .*\b%s\b" % (how, re.escape(path)), line)
               for line in text.splitlines())


def find_file(qa, path):
    """Visit PATH, on the tasks' host, with C-x C-f.  Typed in place of the
    directory it offers: after one already on that host, TRAMP reads a
    second /ssh: name as a path there, and visits an empty file."""
    qa.keys("C-x C-f")
    # All of it: with `visual-line-mode' in the minibuffer, as a global one
    # puts there, C-k would kill only the last screen line of a long one.
    qa.emacs.eval("(with-selected-window (active-minibuffer-window) (delete-minibuffer-contents))")
    qa.type(("/ssh:%s:" % qa.host if qa.host else "") + str(path) + "\r")


@journey("A draft about a file another task changes")
def overlap(qa, repo):
    """Code quoted in a new task's draft names the tasks that already
    change its file, each a click away, and C-c C-c still starts it."""
    name = new_task(qa, "ask echo '# Totals' >> notes.py")
    answer_yes(qa, name)
    qa.wait("its change", lambda s: "notes.py" in panel_text(qa, s))
    find_file(qa, repo / "notes.py")
    qa.wait("notes.py", lambda s: s["selected"] == "notes.py")
    qa.keys("M-< C-SPC C-n C-n C-n")
    qa.keys("C-c r c")
    draft = lambda s: (qa.window(s, "roost-compose-mode") or {}).get("text", "")
    qa.wait("the draft", lambda s: (qa.window(s, "roost-compose-mode") or {}).get("selected"))
    qa.type("Say what these lines do")
    qa.step("The draft names the task that changes the file", expect=[
        ("the code, quoted with its file", lambda s: "Say what these lines do\n\nnotes.py:1-3" in draft(s)),
        ("and the task", lambda s: names_changing(draft(s), name, "already", "notes.py"))])
    qa.click(name)
    qa.wait(name + "'s terminal", shows(qa, name))
    qa.step("A click on its name opens it")
    qa.keys("C-c r c")
    qa.wait("the draft", lambda s: (qa.window(s, "roost-compose-mode") or {}).get("selected"))
    qa.step("The draft is kept", expect=[
        ("what you wrote", lambda s: "Say what these lines do" in draft(s)),
        ("and the task it names", lambda s: names_changing(draft(s), name, "already", "notes.py"))])
    before = {t["name"] for t in qa.screen()["tasks"]}
    qa.keys("C-c C-c")
    screen = qa.wait("the new task", lambda s: {t["name"] for t in s["tasks"]} - before)
    started = next(t["name"] for t in screen["tasks"] if t["name"] not in before)
    qa.status(started, "ready", "idle")
    qa.step("C-c C-c starts it anyway", expect=[
        ("the task", lambda s: qa.task(s, started)),
        ("and the one that changes the file", lambda s: qa.task(s, name))])


@journey("Quote code from a task's worktree")
def region(qa, repo):
    """In a file of a task's worktree, narrowed to a function, M-x
    roost-send-region drafts a prompt to that task quoting the lines, as
    the file numbers them, and C-c C-k discards it after asking.  M-x
    roost-new-task-from-region drafts a new task quoting them, and M-x
    roost-new-task-from-diagnostic one about the Flymake warning on the
    line."""
    name = start_task(qa, "Read the notes module")
    path = Path(task_worktree(qa, name)) / "notes.py"
    find_file(qa, path)
    qa.wait("notes.py", lambda s: s["selected"] == "notes.py")
    # The function add, alone: the file's lines 6 and 7.  Narrowing asks
    # first in a configuration that hasn't said it may.
    qa.emacs.eval("(put 'narrow-to-region 'disabled nil)")
    qa.keys("M-< C-n C-n C-n C-n C-n C-SPC M-> C-x n n")
    quoted = "notes.py:6-7\n\ndef add(text):\n    NOTES.append(text)"
    qa.keys("M-< C-SPC M->")
    qa.keys("M-x")
    qa.wait("the question", lambda s: s["prompt"])
    qa.type("roost-send-region\r")
    send = lambda s: qa.window(s, "roost-send-mode") or {}
    qa.wait("the draft", lambda s: send(s).get("selected"))
    task = qa.task(qa.screen(), name)
    qa.step("A prompt to the task, quoting the lines", expect=[
        ("for the task whose file it is", lambda s: send(s)["draft"] == task["key"]),
        ("the lines, as the file numbers them", lambda s: quoted in send(s)["text"])])
    qa.type("Why a list?")
    qa.keys("C-c C-k")
    qa.wait("whether to discard it", lambda s: (s["prompt"] or "").startswith("Discard this prompt"))
    qa.type("y")
    qa.step("C-c C-k discards it, after asking", expect=[
        ("the draft is gone", lambda s: not send(s)),
        ("and not kept", lambda s: not any("Why a list?" in draft
                                           for draft in qa.emacs.json("(json-encode (vconcat (qa-drafts)))"))),
        ("back in notes.py", lambda s: s["selected"] == "notes.py")])
    qa.keys("M-< C-SPC M->")
    qa.keys("M-x")
    qa.wait("the question", lambda s: s["prompt"])
    qa.type("roost-new-task-from-region\r")
    compose = lambda s: (qa.window(s, "roost-compose-mode") or {}).get("text", "")
    qa.wait("the draft", lambda s: (qa.window(s, "roost-compose-mode") or {}).get("selected"))
    qa.step("A new task's draft, quoting the lines", expect=[
        ("the lines, as the file numbers them", lambda s: quoted in compose(s)),
        ("in the task's project", lambda s: re.search(r"Project .*/notes\b", compose(s)))])
    qa.keys("C-c C-k")
    qa.wait("whether to discard it", lambda s: (s["prompt"] or "").startswith("Discard this task draft"))
    qa.type("y")
    qa.wait("notes.py", lambda s: s["selected"] == "notes.py")
    if qa.emacs.eval('(qa-flymake "NOTES" "NOTES is never read")') != "t":
        raise Stuck("Flymake found nothing in notes.py")
    # To the last line, in the function.
    qa.keys("M-> C-p")
    qa.keys("M-x")
    qa.wait("the question", lambda s: s["prompt"])
    qa.type("roost-new-task-from-diagnostic\r")
    qa.wait("the draft", lambda s: (qa.window(s, "roost-compose-mode") or {}).get("selected"))
    qa.step("A new task's draft about Flymake's warning", expect=[
        ("the warning, where the file has it, then its line",
         lambda s: "notes.py:7: NOTES is never read\n\n    NOTES.append(text)" in compose(s))])
    qa.keys("C-c C-k")
    qa.wait("whether to discard it", lambda s: (s["prompt"] or "").startswith("Discard this task draft"))
    qa.type("y")
    qa.keys("C-x n w")


def new_task(qa, prompt):
    """Start a task with PROMPT from the menu; return its name once listed."""
    before = {t["name"] for t in qa.screen()["tasks"]}
    qa.keys("C-c r c")
    qa.type(prompt)
    qa.keys("C-c C-c")
    screen = qa.wait("the task for %r" % prompt[:30], lambda s: {t["name"] for t in s["tasks"]} - before)
    return next(t["name"] for t in screen["tasks"] if t["name"] not in before)


def start_task(qa, prompt, prefix=None):
    """Start a task with PROMPT and wait until it is ready; return its name."""
    name = new_task(qa, prompt)
    qa.status(name, "ready", "idle")
    return name


def open_task(qa, name):
    """Open task NAME and wait until its host has replied and its terminal
    shows.  A terminal shown already, as when Roost opened the task it
    created, isn't enough: the reply can still come, and reconnect it."""
    started = qa.screen()["opens"]["started"]
    qa.keys("C-c r l")
    qa.type(name + "\r")
    return qa.wait(name + "'s terminal", lambda s: s["opens"]["started"] > started
                   and s["opens"]["replied"] == s["opens"]["started"]
                   and (s.get("task") or {}).get("name") == name
                   and selected_terminal(s))


@journey("Panes and windows across tasks")
def panes(qa, repo):
    """Each task keeps its own panes and windows, in its own terminal."""
    first = start_task(qa, "Count to three", "count-three")
    second = start_task(qa, "Count to five", "count-five")
    screen = open_task(qa, first)
    own = screen["task"]["terminal"]
    qa.keys("C-c |")
    qa.step("Split in two", expect=[
        ("two panes of its own", lambda s: len(terminals(s, own)) == 2),
        ("its tabs over them", lambda s: tabs_shown(s)),
        ("each naming the task", lambda s: all(first in w["mode-line"] for w in terminals(s, own)))])
    qa.keys("M-x")
    qa.type("tmux-control-new-window\r")
    qa.wait("the name prompt", lambda s: s["prompt"])
    qa.keys("RET")
    session = own.split("/")[-1]
    qa.wait("a second window", lambda s: len(qa.tmux("list-windows", "-t", session)) == 2)
    # As tmux numbers them: your configuration may start at 1.
    window_a, window_b = qa.tmux("list-windows", "-t", session, "-F", "#{window_index}")
    qa.step("A second tmux window", expect=[
        ("its tab is the highlighted one", lambda s: "[%s:" % window_b in tabs_shown(s))])
    qa.keys("C-c C-p")
    qa.step("Back to the first window", expect=[
        ("its tab is the highlighted one", lambda s: "[%s:" % window_a in tabs_shown(s)),
        ("with both its panes", lambda s: len(terminals(s, own)) == 2),
        ("each naming the task", lambda s: all(first in w["mode-line"] for w in terminals(s, own)))])
    qa.keys("C-c C-w")
    qa.wait("the window chooser", lambda s: any("chooser" in w["buffer"] for w in s["windows"]))
    qa.step("Choosing a window", expect=[
        ("it offers the task's two windows and no others",
         lambda s: [l.split(":")[0] for l in next(w for w in s["windows"] if "chooser" in w["buffer"])["text"]
                    .split("\n") if re.match(r"\s*\d+:", l)] == [window_a, window_b])])
    qa.keys("q")
    screen = open_task(qa, second)
    qa.step("The other task", expect=[
        ("only its own terminal", lambda s: terminals(s)
         and all(w["terminal"] == s["task"]["terminal"] for w in terminals(s))),
        ("its panel beside it", lambda s: panel_text(qa, s).startswith(second))])
    qa.keys("C-c C-s")
    qa.wait("the session prompt", lambda s: s["prompt"])
    # Showing the session chosen, as vertico chooses the first at once.
    qa.step("Choosing a session", previewing=True)
    qa.type(session + "\r")
    qa.wait(first + " again", lambda s: (s.get("task") or {}).get("name") == first)
    qa.step("Back to the first task", expect=[
        ("its two panes, as it left them", lambda s: len(terminals(s, own)) == 2),
        ("and nothing of the other task's", lambda s: all(w["terminal"] == own for w in terminals(s)))])
    to_shell(qa)
    qa.type("exit\r")
    qa.wait("the shell to go", lambda s: len(terminals(s, own)) == 1)
    qa.step("One pane again", expect=[
        ("its panel back beside it", lambda s: panel_text(qa, s).startswith(first)),
        ("its tabs back, its window highlighted", lambda s: "[%s:" % window_a in tabs_shown(s))])


def listed_terminals(qa):
    """The names of the terminal buffers the current perspective lists, or,
    without perspectives, of every terminal buffer."""
    return qa.emacs.json('(json-encode (seq-filter (lambda (name) (string-prefix-p "*tmux" name))'
                         ' (if (eq (roost--workspace-backend) (quote perspective)) (persp-get-buffer-names)'
                         ' (mapcar (function buffer-name) (buffer-list)))))')


def window_buffer(qa, window, expression):
    """EXPRESSION, as Lisp in the buffer of the tmux window named WINDOW,
    or "nil" without one."""
    return qa.emacs.eval('(when-let* ((buffer (seq-find (lambda (b) (string-suffix-p %s (buffer-name b)))'
                         ' (buffer-list)))) (with-current-buffer buffer %s))' % (lisp(":" + window + "*"), expression))


@journey("Every window of a task in its buffer list")
def window_buffers(qa, repo):
    """With tmux-control-window-buffers set to all, every tmux window of a
    task's session has a buffer from the start, named as its tab reads, and
    its task's perspective lists it, even one that came while you were in
    another task's."""
    qa.emacs.eval("(setq tmux-control-window-buffers 'all tmux-control-window-buffer-names 'tab)")
    perspective = qa.emacs.eval("(roost--workspace-backend)") == "perspective"
    try:
        # Names no other journey's tasks have: a task named as one already
        # listed would not be told apart from it.
        first = start_task(qa, "Keep notes beside the agent")
        second = start_task(qa, "Keep a log beside the agent")
        session = open_task(qa, first)["task"]["terminal"].split("/")[-1]
        qa.tmux("new-window", "-d", "-t", session + ":", "-n", "notes", "printf 'notes ready\\n'; exec sleep 3600")
        # Its screen follows its buffer a round trip later, which over
        # --remote is after the buffer is listed.
        qa.wait("the notes window's screen", lambda s: any(n.endswith(":notes*") for n in listed_terminals(qa))
                and "notes ready" in window_buffer(qa, "notes", "(buffer-string)"))
        qa.step("A window you haven't visited", expect=[
            ("its task lists it by its name", lambda s: any(n.endswith(":notes*") for n in listed_terminals(qa))),
            ("it shows the window's screen", lambda s: "notes ready" in window_buffer(qa, "notes", "(buffer-string)")),
            ("no window of Emacs shows it",
             lambda s: window_buffer(qa, "notes", "(get-buffer-window (current-buffer) t)") == "nil")])
        open_task(qa, second)
        qa.tmux("new-window", "-d", "-t", session + ":", "-n", "later", "exec sleep 3600")
        qa.wait("the later window's buffer", lambda s: window_buffer(qa, "later", "t") == "t")
        qa.step("A window of the first task's, added while you are in the second", expect=[
            ("the second task lists none of the first's windows", lambda s: not perspective or not any(
                n.endswith((":notes*", ":later*")) for n in listed_terminals(qa)))])
        open_task(qa, first)
        qa.step("Back to the first task", expect=[
            ("it lists both windows", lambda s: {":notes*", ":later*"} <= {
                n[n.rfind(":"):] for n in listed_terminals(qa)})])
        qa.tmux("rename-window", "-t", session + ":notes", "todo")
        qa.wait("the buffer's new name", lambda s: any(n.endswith(":todo*") for n in listed_terminals(qa)))
        qa.step("The window renamed in tmux", expect=[
            ("its buffer has the new name", lambda s: not any(n.endswith(":notes*") for n in listed_terminals(qa)))])
    finally:
        qa.emacs.eval("(setq tmux-control-window-buffers t tmux-control-window-buffer-names 'id)")


def terminal_of(session):
    """Lisp for the buffer holding the connection to tmux session SESSION."""
    return ('(seq-find (lambda (b) (and (get-buffer-process b) (with-current-buffer b'
            ' (equal (tmux-control-buffer-session) %s)))) (buffer-list))' % lisp(session))


@journey("A terminal reconnecting while you are in another task")
def reconnect_away(qa, repo):
    """With tmux-control-auto-reconnect on, a task's terminal whose
    connection dropped comes back by itself, even while you are in another
    task. It stays out of that task's buffer list, and is in its own's when
    you go back."""
    qa.emacs.eval("(setq tmux-control-auto-reconnect t)")
    perspective = qa.emacs.eval("(roost--workspace-backend)") == "perspective"
    try:
        first = start_task(qa, "Drop the line and come back")
        second = start_task(qa, "Stay on the line")
        away = open_task(qa, first)["task"]["terminal"].split("/")[-1]
        here = open_task(qa, second)["task"]["terminal"].split("/")[-1]
        dropped = qa.emacs.eval("(process-id (get-buffer-process %s))" % terminal_of(away))
        # As a closed lid or a dropped link does, not C-c C-k.
        qa.emacs.eval("(signal-process (get-buffer-process %s) 'KILL)" % terminal_of(away))
        qa.wait("the first task's terminal to reconnect", lambda s: qa.emacs.eval(
            "(when-let* ((b %s)) (process-id (get-buffer-process b)))" % terminal_of(away)) not in ("nil", dropped))
        qa.step("The first task's terminal back, while you are in the second", expect=[
            ("the second task lists none of the first's terminals",
             lambda s: not perspective or not any(away in n for n in listed_terminals(qa))),
            ("it lists its own", lambda s: any(here in n for n in listed_terminals(qa))),
            ("the second task's terminal is still on screen",
             lambda s: (selected_terminal(s) or {}).get("terminal", "").endswith("/" + here))])
        open_task(qa, first)
        qa.step("Back to the first task", expect=[
            ("it lists its terminal", lambda s: any(away in n for n in listed_terminals(qa))),
            ("the terminal is live", lambda s: qa.emacs.eval(
                "(and (process-live-p (get-buffer-process %s)) t)" % terminal_of(away)) == "t")])
    finally:
        qa.emacs.eval("(setq tmux-control-auto-reconnect nil)")


def to_shell(qa):
    """Move to the shell pane beside the agent, wherever the view has put you:
    what is typed next must not reach the agent."""
    screen = qa.screen()
    if (selected_terminal(screen) or {}).get("pane") == (screen.get("task") or {}).get("pane"):
        # Each package's own key for the next pane.
        qa.keys("C-t o" if qa.args.backend == "ghostel-tmux" else "C-c C-o")


def answer_yes(qa, name):
    """Answer NAME's agent's permission prompt in its terminal, and wait until it is done."""
    qa.status(name, "permission")
    open_task(qa, name)
    qa.type("yes\r")
    qa.status(name, "ready", "idle")


@journey("The dashboard")
def dashboard(qa, repo):
    name = start_task(qa, "Tidy the notes", "tidy-notes")
    qa.keys("C-c r S")
    qa.wait("the dashboard", lambda s: (qa.window(s, "roost-dashboard-mode") or {}).get("selected"))
    qa.step("The dashboard", expect=[
        ("it lists the task", lambda s: name in qa.window(s, "roost-dashboard-mode")["text"])])
    qa.keys("g")
    qa.step("Refreshed")
    # From the top, to the first task's row, and back and forth between rows.
    row = lambda s: any(t["name"][:12] in s["line"] for t in s["tasks"])
    # The row by its task's name: its age, further along, may have
    # turned a minute between steps.
    name_of = lambda line: (line.split("●")[-1].split() or [None])[0]
    qa.keys("M-< TAB")
    first = name_of(qa.step("TAB goes to a task's row", expect=[("a task's", row)])["line"])
    qa.keys("TAB <backtab>")
    qa.step("S-TAB goes back", expect=[("to the row before", lambda s: name_of(s["line"]) == first)])
    qa.keys("j k")
    qa.step("So do j and k", expect=[("to the row before", lambda s: name_of(s["line"]) == first)])
    # To its row, among the others.
    qa.keys("C-s")
    qa.type(name)
    qa.keys("RET")
    qa.keys("i")
    qa.wait("the task's details", lambda s: panel_text(qa, s).startswith(name))
    qa.step("Its details", expect=[("they name the task", lambda s: panel_text(qa, s).startswith(name))])
    qa.keys("C-c r S")
    qa.wait("the dashboard", lambda s: (qa.window(s, "roost-dashboard-mode") or {}).get("selected"))
    qa.keys("C-s")
    qa.type(name)
    qa.keys("RET RET")
    qa.wait("its terminal", lambda s: (s.get("task") or {}).get("name") == name and selected_terminal(s))
    qa.step("RET opens it", expect=[("its panel beside it", lambda s: panel_text(qa, s).startswith(name))])


@journey("The panel and sidebar, off and on")
def panel_keys(qa, repo):
    """g in a task's panel asks its host again, and q puts the panel away,
    saying how to have it back: I in the sidebar.  M-x roost-sidebar turns
    the sidebar off, saying how to have it back: b in the dashboard."""
    name = start_task(qa, "Show me the panel")
    open_task(qa, name)
    try:
        qa.click_text(name, "roost-task-info-mode")
        qa.keys("g")
        qa.step("g in the panel", expect=[
            ("the panel is selected", lambda s: qa.window(s, "roost-task-info-mode")["selected"]),
            ("it is the task's", lambda s: panel_text(qa, s).startswith(name))])
        qa.keys("q")
        qa.step("q puts the panel away", expect=[
            ("it is gone", lambda s: not qa.window(s, "roost-task-info-mode")),
            ("the echo area says how to have it back",
             lambda s: s["echo"] == "Task panel off; I in the dashboard or sidebar turns it on"),
            ("its terminal stays", lambda s: terminals(s))])
        to_sidebar(qa)
        qa.keys("I")
        qa.wait("the panel", lambda s: panel_text(qa, s).startswith(name))
        qa.step("I in the sidebar has it back", expect=[
            ("beside the terminal", lambda s: panel_text(qa, s).startswith(name)),
            ("the echo area says so", lambda s: s["echo"] == "Task panel on")])
        qa.keys("M-x")
        qa.wait("the question", lambda s: s["prompt"])
        qa.type("roost-sidebar\r")
        qa.step("M-x roost-sidebar turns it off", expect=[
            ("it is gone", lambda s: not qa_sidebar(s)),
            ("the echo area says how to have it back",
             lambda s: s["echo"] == "Sidebar off; b in the dashboard turns it back on")])
        qa.keys("C-c r S")
        qa.wait("the dashboard", lambda s: (qa.window(s, "roost-dashboard-mode") or {}).get("selected"))
        qa.keys("b")
        qa.step("b in the dashboard has it back", expect=[
            ("it is back", lambda s: qa_sidebar(s)),
            ("the echo area says so", lambda s: s["echo"] == "Sidebar on")])
    finally:
        qa.emacs.eval("(progn (roost-task-panel-mode 1) (roost-sidebar-mode 1) t)")


@journey("The sidebar, collapsed and expanded")
def collapse_sidebar(qa, repo):
    """The « at the top of the sidebar collapses it to a strip, which keeps
    the terminal beside it, and a click on the strip's » expands it to the
    width it had."""
    name = start_task(qa, "Show me the whole terminal")
    open_task(qa, name)
    sidebar = lambda s: qa.window(s, "roost-sidebar-list-mode")
    wide = sidebar(qa.screen())["total"]
    try:
        qa.click_header("«", "roost-sidebar-list-mode")
        qa.step("« collapses the sidebar", expect=[
            ("it is a strip", lambda s: s["sidebar-collapsed"] and sidebar(s)["total"] < 8),
            ("with a » to expand it", lambda s: sidebar(s)["header"].strip() == "»"),
            ("and no tasks", lambda s: not sidebar(s)["text"].strip()),
            ("the echo area says how to have it back",
             lambda s: s["echo"] == "Sidebar collapsed; a click on it shows it again"),
            ("you are in the terminal", lambda s: not sidebar(s)["selected"]),
            ("which stays", lambda s: terminals(s))])
        qa.click_header("»", "roost-sidebar-list-mode")
        qa.step("» expands it", expect=[
            ("as wide as it was", lambda s: not s["sidebar-collapsed"] and sidebar(s)["total"] == wide),
            ("with its tasks", lambda s: name in sidebar_rows(s)),
            ("the echo area says so", lambda s: s["echo"] == "Sidebar expanded")])
    finally:
        qa.emacs.eval("(progn (when roost--sidebar-collapsed (roost-sidebar-collapse)) t)")


@journey("The task panel, collapsed and expanded")
def collapse_panel(qa, repo):
    """The » before the task's name in its panel collapses it to a strip, which gives
    the terminal its columns, and a click on the strip's « expands it to the
    width it had."""
    name = start_task(qa, "Give the terminal the room")
    open_task(qa, name)
    panel = lambda s: next((w for w in s["windows"] if w.get("side") == "right"), None)
    qa.wait("the panel beside it", lambda s: panel(s) and panel(s)["mode"] == "roost-task-info-mode")
    before = qa.screen()
    wide = panel(before)["total"]
    columns = terminals(before)[0]["columns"]
    try:
        qa.click_text("»", "roost-task-info-mode")
        qa.step("» collapses the task panel", expect=[
            ("it is a strip", lambda s: s["panel-collapsed"] and panel(s) and panel(s)["total"] < 8),
            ("with a « to expand it", lambda s: panel(s)["header"].strip() == "«"),
            ("and nothing of the task", lambda s: not panel(s)["text"].strip()),
            ("the echo area says how to have it back",
             lambda s: s["echo"] == "Task panel collapsed; a click on it shows it again"),
            ("you are in the terminal", lambda s: not panel(s)["selected"]),
            ("which has the panel's columns", lambda s: terminals(s) and terminals(s)[0]["columns"] > columns)])
        qa.click_header("«", "roost-panel-strip-mode")
        qa.step("« expands it", expect=[
            ("as wide as it was", lambda s: not s["panel-collapsed"] and panel(s) and panel(s)["total"] == wide),
            ("with the task", lambda s: name in panel_text(qa, s)),
            ("the echo area says so", lambda s: s["echo"] == "Task panel expanded")])
    finally:
        qa.emacs.eval("(progn (when roost--panel-collapsed (roost-task-panel-collapse)) t)")


@journey("Stop and resume an agent")
def stop_resume(qa, repo):
    name = start_task(qa, "Wait for me", "wait-me")
    open_task(qa, name)
    qa.keys("C-c r K")
    qa.wait("the question", lambda s: s["prompt"])
    qa.step("Stopping asks first", expect=[("it names the task", lambda s: name in (s["prompt"] or ""))])
    qa.type("y")
    qa.status(name, "stopped")
    qa.step("Stopped", expect=[
        ("the panel says how to resume", lambda s: "resumes its conversation" in panel_text(qa, s))])
    # From its row, with another task's terminal on screen: with no
    # terminal of its own, it takes the frame without one.
    other = start_task(qa, "Keep me company")
    open_task(qa, other)
    go_files(qa, name)
    files = shows_view(qa, name, "dired-mode")
    qa.wait("its files", files)
    qa.step("Its files, from its row", expect=[
        ("in its frame", files),
        ("beside its panel", lambda s: panel_text(qa, s).startswith(name))])
    # In the panel, as it says: elsewhere, such as a dashboard row, s is
    # that row's task's.
    qa.click_text(name, "roost-task-info-mode")
    qa.keys("s")
    qa.wait("its agent again", lambda s: (qa.task(s, name) or {}).get("status") not in (None, "stopped"))
    qa.status(name, "ready", "idle")
    qa.step("Resumed", expect=[
        ("its terminal", lambda s: (s.get("task") or {}).get("name") == name and selected_terminal(s)),
        ("the panel no longer says to resume", lambda s: "resumes its conversation" not in panel_text(qa, s))])


@journey("Retire a task, or keep its work")
def retire(qa, repo):
    clean = start_task(qa, "Look around", "look-around")
    open_task(qa, clean)
    qa.keys("C-c r x")
    qa.wait("the question", lambda s: s["prompt"])
    qa.step("Retiring asks first", expect=[
        ("it says nothing would be lost", lambda s: "nothing in them would be lost" in (s["prompt"] or ""))])
    qa.type("y")
    qa.wait("the task to go", lambda s: qa.task(s, clean) is None, timeout=30)
    qa.step("A task with no work retires", expect=[
        ("the echo area says so", lambda s: "Retired" in (s["echo"] or ""))])
    dirty = new_task(qa, "ask touch scratch.txt")
    answer_yes(qa, dirty)
    # Once Roost knows of the file: before, it asks as for a task with no work,
    # and offers to discard only once the host refuses.
    qa.wait("the file among its changes", lambda s: re.search(r"Uncommitted\n\s*scratch\.txt", panel_text(qa, s)))
    qa.keys("C-c r x")
    qa.wait("the question", lambda s: s["prompt"])
    qa.step("Work not merged: it asks", expect=[
        ("it offers to discard it", lambda s: "Discard" in (s["prompt"] or ""))])
    qa.type("n")
    qa.step("Kept", expect=[("the task is still there", lambda s: qa.task(s, dirty))])
    qa.keys("C-c r x")
    qa.wait("the question", lambda s: s["prompt"])
    qa.type("y")
    qa.wait("the word to type", lambda s: s["prompt"] and dirty in s["prompt"])
    qa.step("Discarding asks for the word discard", expect=[
        ("the prompt names it", lambda s: dirty in (s["prompt"] or "")),
        ("and asks for discard", lambda s: "Type discard" in (s["prompt"] or ""))])
    qa.type("discard\r")
    qa.wait("the task to go", lambda s: qa.task(s, dirty) is None, timeout=30)
    qa.step("Discarded", expect=[
        ("its branch is gone", lambda s: not qa.git(repo, "branch", "--list", "roost/" + dirty + "*"))])
    # Claude counts a teammate, a named agent it can send to, as background
    # work once it idles too, so waiting needn't ever end.
    named = new_task(qa, "teammate")
    qa.status(named, "background")
    qa.keys("C-c r x")
    qa.wait("the question", lambda s: s["prompt"])
    qa.step("Background work: it offers to stop the agent", expect=[
        ("the question says it stops it", lambda s: "stopping its agent" in (s["prompt"] or ""))])
    qa.type("y")
    qa.wait("the task to go", lambda s: qa.task(s, named) is None, timeout=30)
    qa.step("Stopped and retired", expect=[
        ("the echo area says so", lambda s: "Retired" in (s["echo"] or "")),
        ("its branch is gone", lambda s: not qa.git(repo, "branch", "--list", "roost/" + named + "*"))])


@journey("Discard a task, typing discard")
def discard(qa, repo):
    """M-x roost-discard says what discarding a task would lose: its commits
    no other branch has, its files not committed, and its agent, stopped.  A
    task's name typed instead keeps it, and discard, as dictation gives it,
    discards it, worktree, branch
    and all.  From its row's menu, a task with nothing to lose goes once a
    dialog asks."""
    name = new_task(qa, "ask printf 'kept\\n' > KEPT.md && git add KEPT.md && git commit -qm 'Keep a file'"
                        " && touch LOOSE.md")
    answer_yes(qa, name)
    qa.wait("its changes", lambda s: re.search(r"Uncommitted\n\s*LOOSE\.md", panel_text(qa, s))
            and "Committed" in panel_text(qa, s))
    worktree = task_worktree(qa, name)
    branch = qa.git(repo, "branch", "--list", "--format=%(refname:short)", "roost/%s-*" % name)
    asks = "Discarding %s loses 1 commit no other branch has and 1 uncommitted file, and stops its agent.  " % name
    for typed in (name, "Discard."):
        qa.keys("M-x")
        qa.wait("the question", lambda s: s["prompt"])
        qa.type("roost-discard\r")
        qa.wait("what it would lose", lambda s: "Type discard" in (s["prompt"] or ""))
        if typed == name:
            qa.step("Discarding says what it would lose", expect=[
                ("its commit, its file not committed, and its agent",
                 lambda s: s["prompt"] == asks + "Type discard to discard it: ")])
        qa.type(typed + "\r")
        if typed == name:
            qa.step("Its name typed instead keeps it", expect=[
                ("the echo area says so", lambda s: s["echo"] == "%s was not discarded" % name),
                ("the task is still there", lambda s: qa.task(s, name)),
                ("and its worktree", lambda s: Path(worktree).is_dir())])
    qa.wait("the task to go", lambda s: qa.task(s, name) is None, timeout=30)
    qa.step("Discard discards it", expect=[
        ("the echo area says so", lambda s: s["echo"] == "Discarded " + name),
        ("its worktree is gone", lambda s: not Path(worktree).exists()),
        ("its branch too", lambda s: branch and not qa.git(repo, "branch", "--list", branch)),
        ("main is as it was", lambda s: "Keep a file" not in qa.git(repo, "log", "--format=%s", "-5"))])
    # From its row in the sidebar, with the mouse.
    clean = start_task(qa, "Try nothing much")
    qa.emacs.eval("(qa-sidebar-show-row %s)" % lisp(clean))
    qa.answer_popups("Discard…", "Yes")
    # By the start of its name, which its row may cut short.
    qa.click_text(clean[:10], "roost-sidebar-list-mode", button=3)
    qa.wait("the task to go", lambda s: qa.task(s, clean) is None, timeout=30)
    popups = qa.popups()
    qa.step("Discarded from its row's menu", expect=[
        ("the menu offered it", lambda s: popups and popups[0]["kind"] == "menu"
         and "Discard…" in popups[0]["items"]),
        ("a dialog asked first, saying nothing would be lost",
         lambda s: len(popups) == 2 and popups[1]["kind"] == "dialog"
         and ("Discard %s, stopping its agent and deleting its worktree and branch "
              "(nothing in them would be lost)?" % clean) in popups[1]["title"]),
        ("the echo area says so", lambda s: s["echo"] == "Discarded " + clean)])


@journey("Tear down a task's worktree")
def teardown(qa, repo):
    """A project's roost-teardown-command, from its .dir-locals.el, runs in a
    task's worktree as it is retired; one that fails is shown, and the
    worktree goes all the same."""
    torn = qa.work / "torn-down"
    settings = repo / ".dir-locals.el"
    if qa.host:
        qa.emacs.eval("(setq enable-remote-dir-locals t)")
    asked = lambda s: "Please type" in (s["prompt"] or "")

    def retire_with(command, prompt):
        settings.write_text("((nil . ((roost-teardown-command . %s))))\n" % lisp(command))
        # Creating a task reads the project's variables too, and Emacs asks
        # about every one it doesn't trust.
        before = {t["name"] for t in qa.screen()["tasks"]}
        qa.keys("C-c r c")
        qa.type(prompt)
        qa.keys("C-c C-c")
        qa.wait("whether to take the project's variables", asked)
        qa.type("y")
        screen = qa.wait("the task for %r" % prompt, lambda s: {t["name"] for t in s["tasks"]} - before)
        name = next(t["name"] for t in screen["tasks"] if t["name"] not in before)
        qa.status(name, "ready", "idle")
        open_task(qa, name)
        qa.keys("C-c r x")
        qa.wait("the question", lambda s: s["prompt"])
        qa.type("y")
        # Emacs's own question, as for any command a project sets.
        qa.wait("whether to take the command", asked)
        return name

    try:
        name = retire_with("pwd -P > %s" % shlex.quote(str(torn)), "Build the index")
        qa.step("Emacs asks before running what .dir-locals.el sets", expect=[
            ("it shows the command", lambda s: any("pwd -P" in w["text"] for w in s["windows"]))])
        qa.type("y")
        qa.wait("the task to go", lambda s: qa.task(s, name) is None, timeout=60)
        qa.step("Retired, after its teardown", expect=[
            ("the command ran in its worktree", lambda s: torn.exists() and name in torn.read_text()),
            ("which is gone", lambda s: not Path(torn.read_text().strip()).exists()),
            ("no warning", lambda s: "*Warnings*" not in s["buffers"])])
        failing = retire_with("echo no output base; exit 3", "Build it again")
        qa.type("y")
        warning = lambda s: next((w for w in s["windows"] if w["buffer"] == "*Warnings*"), None)
        qa.wait("the warning", warning, timeout=60)
        qa.step("A teardown that fails is shown", expect=[
            ("the warning says how it failed", lambda s: "exited with status 3" in warning(s)["text"]),
            ("and what it printed", lambda s: "no output base" in warning(s)["text"]),
            ("the task went all the same", lambda s: qa.task(s, failing) is None),
            ("its branch too", lambda s: not qa.git(repo, "branch", "--list", "roost/" + failing + "*"))])
    finally:
        settings.unlink(missing_ok=True)
        if qa.host:
            qa.emacs.eval("(setq enable-remote-dir-locals nil)")


@journey("Send a prompt")
def send(qa, repo):
    name = start_task(qa, "Say hi", "say-hi")
    open_task(qa, name)
    qa.keys("C-c r e")
    qa.wait("the prompt", lambda s: s["prompt"])
    qa.step("A prompt to send", expect=[
        ("it names the task", lambda s: name in (s["prompt"] or "")),
        # Its first prompt is the task's own, which the panel shows already.
        ("the panel has no latest prompt yet", lambda s: "Say hi" in panel_text(qa, s)
         and "Your latest prompt" not in panel_text(qa, s))])
    qa.type("How are you?\r")
    qa.wait("the agent to get it", lambda s: any("PROMPT How are you?" in w["text"] for w in terminals(s)))
    qa.status(name, "ready", "idle")
    qa.step("Sent", expect=[("the echo area says so", lambda s: "Sent to " + name in (s["echo"] or ""))])
    # The line that folds the prompts is the latest of them.
    latest = lambda s: re.search(r"^▸ How are you\?$", panel_text(qa, s), re.M)
    qa.wait("the panel to hear it", latest)
    qa.step("The panel shows what you last said", expect=[
        ("in place of the task's prompt", lambda s: latest(s) and "▸ Say hi" not in panel_text(qa, s))])
    # Half a prompt, then another task: the draft waits for its task.
    other = start_task(qa, "Say bye")
    open_task(qa, name)
    qa.keys("M-x")
    qa.wait("the question", lambda s: s["prompt"])
    qa.type("roost-send\r")
    qa.wait("the draft", lambda s: (qa.window(s, "roost-send-mode") or {}).get("selected"))
    qa.type("Half a thought")
    open_task(qa, other)
    kept = ("the draft is kept", lambda s: any(
        "Half a thought" in draft for draft in qa.emacs.json("(json-encode (vconcat (qa-drafts)))")))
    qa.step("Another task: the draft waits", expect=[
        ("it isn't on screen", lambda s: not qa.window(s, "roost-send-mode")), kept])
    open_task(qa, name)
    qa.step("Back: the draft too", expect=[
        ("beside its terminal, which is selected", lambda s: shows(qa, name)(s)
         and "Half a thought" in (qa.window(s, "roost-send-mode") or {}).get("text", ""))])
    # Pi and OpenCode say what you sent too, each through what Roost loads into it.
    for agent, label, article in (("pi", "Pi", "A"), ("opencode", "OpenCode", "An")):
        qa.emacs.eval("(setq qa-agents (cons roost-default-agent roost-agent-commands)"
                      " roost-default-agent %s roost-agent-commands (cons (list %s %s %s %s) roost-agent-commands))"
                      % (lisp(agent), lisp(agent), lisp(sys.executable), lisp(str(FAKE_AGENT)), lisp(agent)))
        try:
            other = start_task(qa, "Greet " + label)
        finally:
            qa.emacs.eval("(setq roost-default-agent (car qa-agents) roost-agent-commands (cdr qa-agents))")
        open_task(qa, other)
        qa.keys("C-c r e")
        qa.wait("the prompt", lambda s: s["prompt"])
        qa.type("And you, %s?\r" % label)
        qa.wait("the agent to get it", lambda s: any("PROMPT And you, %s?" % label in w["text"]
                                                    for w in terminals(s)))
        latest = lambda s: re.search(r"^▸ And you, %s\?$" % label, panel_text(qa, s), re.M)
        qa.wait("the panel to hear it", latest)
        qa.step("%s %s task's panel shows what you last said" % (article, label), expect=[
            ("in place of the task's prompt", lambda s: latest(s) and "▸ Greet " + label not in panel_text(qa, s))])


def attached(text, name):
    """The path in TEXT of the attachment whose name matches NAME, a regexp,
    as copied to the task's host."""
    # Up to a line's start, as the directory may hold spaces.
    match = re.search(r"(/[^\n]*/attachments/[0-9a-f]{16}/%s)" % name, text)
    return match and match.group(1)


@journey("Attach files to a prompt")
def attach(qa, repo):
    folder = qa.out / "attach"
    capture = folder / "20261019-101500.scrawl"
    (capture / "frames").mkdir(parents=True, exist_ok=True)
    shot = folder / "shot.png"
    shot.write_bytes(b"\x89PNG\r\n\x1a\nshot")
    for name in ("scrawl.json", "contact-sheet.png", "frames/frame-01.png", "recording.mov"):
        (capture / name).write_bytes(b"x")
    (capture / "summary.md").write_text("- #1 (0:04) \"This badge collides with the title.\"\n")
    name = start_task(qa, "Look at the picture", "picture")
    open_task(qa, name)
    qa.keys("M-x")
    qa.wait("the question", lambda s: s["prompt"])
    qa.type("roost-attach\r")
    qa.wait("which file", lambda s: (s["prompt"] or "").startswith("Attach file"))
    qa.keys("C-a C-k")
    qa.type(str(shot) + "\r")
    draft = lambda s: (qa.window(s, "roost-send-mode") or {}).get("text") or ""
    qa.wait("the draft", lambda s: attached(draft(s), r"shot\.png"))
    qa.step("A draft with the file attached", expect=[
        ("it is selected", lambda s: (qa.window(s, "roost-send-mode") or {}).get("selected")),
        ("the copy is on the task's host", lambda s: Path(attached(draft(s), r"shot\.png")).read_bytes()
         == shot.read_bytes())])
    # The clipboard is yours: Roost reads this file as its image instead.
    qa.emacs.eval("(advice-add 'roost--clipboard-image :override (lambda () (roost--file-bytes %s))"
                  " '((name . qa-clipboard)))" % lisp(str(shot)))
    try:
        qa.keys("C-c C-v")
        qa.wait("the image", lambda s: attached(draft(s), r"clipboard-[0-9-]+\.png"))
    finally:
        qa.emacs.eval("(advice-remove 'roost--clipboard-image 'qa-clipboard)")
    qa.keys("C-c C-a")
    qa.wait("which file", lambda s: (s["prompt"] or "").startswith("Attach file"))
    qa.keys("C-a C-k")
    qa.type(str(capture) + "\r")
    qa.wait("the capture", lambda s: "A Scrawl recording" in draft(s))
    qa.step("An image and a Scrawl capture attached too", expect=[
        ("the capture's summary follows", lambda s: "This badge collides" in draft(s)),
        ("its keyframes went, not its video", lambda s: (
            lambda path: path and (Path(path) / "frames" / "frame-01.png").exists()
            and not (Path(path) / "recording.mov").exists())(attached(draft(s), re.escape(capture.name))))])
    path = attached(draft(qa.screen()), r"shot\.png")
    qa.keys("C-c C-c")
    # The terminal wraps the path where its lines end.
    qa.wait("the agent to get it", lambda s: any("PROMPT " + path in w["text"].replace("\n", "")
                                                 for w in terminals(s)))
    qa.status(name, "ready", "idle")
    qa.step("Sent with the paths", expect=[
        ("the echo area says so", lambda s: "Sent to " + name in (s["echo"] or ""))])


@journey("Bring a task up to date")
def update(qa, repo):
    behind = start_task(qa, "Stay behind", "stay-behind")
    ahead = new_task(qa, "ask env sh -c \"printf 'x\\n' > AHEAD.md && git add AHEAD.md && git commit -qm 'Go ahead'\"")
    answer_yes(qa, ahead)
    qa.wait("its commit", lambda s: "Committed" in panel_text(qa, s))
    qa.keys("C-c r m")
    qa.wait("the question", lambda s: s["prompt"])
    qa.type("y")
    qa.wait("the task to go", lambda s: qa.task(s, ahead) is None)
    open_task(qa, behind)
    qa.wait("main to have moved on", lambda s: "has moved on" in panel_text(qa, s))
    qa.step("Behind main", expect=[("the panel says u brings it up", lambda s: "u" in panel_text(qa, s))])
    qa.keys("C-c r u")
    qa.wait("it to catch up", lambda s: "has moved on" not in panel_text(qa, s))
    qa.step("Up to date", expect=[
        ("the panel no longer says it is behind", lambda s: "has moved on" not in panel_text(qa, s))])


@journey("Conflicts before merge time")
def conflicts(qa, repo):
    first = new_task(qa, "ask printf 'one\\n' > SHARED.md && git add SHARED.md && git commit -qm 'Share one'")
    answer_yes(qa, first)
    qa.wait("its commit", lambda s: "Committed" in panel_text(qa, s))
    second = new_task(qa, "ask printf 'two\\n' > SHARED.md && git add SHARED.md && git commit -qm 'Share two'")
    answer_yes(qa, second)
    qa.wait("its commit", lambda s: "Committed" in panel_text(qa, s))
    qa.wait("the other task's files", lambda s: names_changing(panel_text(qa, s), first, "also", "SHARED.md"))
    qa.step("Two tasks change one file", expect=[
        ("the panel names the other task", lambda s: names_changing(panel_text(qa, s), first, "also", "SHARED.md"))])
    open_task(qa, first)
    qa.keys("C-c r m")
    qa.wait("the question", lambda s: s["prompt"])
    qa.type("y")
    qa.wait("the task to go", lambda s: qa.task(s, first) is None)
    open_task(qa, second)
    qa.wait("the conflict", lambda s: "Conflicts with main" in panel_text(qa, s))
    qa.step("Its work conflicts with main", expect=[
        ("the panel names the file and u",
         lambda s: "Conflicts with main in SHARED.md: u merges main into it" in panel_text(qa, s)),
        ("the sidebar says so", lambda s: sidebar_row(qa, s, second).endswith("conflicts")),
        ("main is as it was", lambda s: (repo / "SHARED.md").read_text() == "one\n")])
    qa.keys("C-c r u")
    qa.wait("the question", lambda s: s["prompt"])
    qa.step("Updating asks whether its agent resolves them", expect=[
        ("it names the file", lambda s: "SHARED.md" in (s["prompt"] or ""))])
    qa.type("n")
    qa.wait("the merge under way", lambda s: "Finish merging main" in panel_text(qa, s))
    qa.step("Resolving them in the task", expect=[
        ("the panel says to finish the merge", lambda s: "Finish merging main into it in Magit" in panel_text(qa, s)),
        ("and no longer that it would conflict", lambda s: "Conflicts with main" not in panel_text(qa, s))])
    worktree = qa.emacs.json("(json-encode (roost--field (roost--frame-task) 'worktree))")
    qa.git(worktree, "merge", "--abort")
    qa.wait("the conflict again", lambda s: "Conflicts with main" in panel_text(qa, s))
    qa.step("The merge given up", expect=[
        ("the panel says again that it would conflict",
         lambda s: "Conflicts with main in SHARED.md" in panel_text(qa, s))])
    # Settled, so that it no longer waits on you in the journeys after.
    qa.git(worktree, "merge", "-q", "--no-edit", "-X", "theirs", "main")
    qa.wait("the conflict to go", lambda s: "conflict" not in panel_text(qa, s))
    qa.step("Resolved", expect=[
        ("the sidebar no longer says so",
         lambda s: not sidebar_row(qa, s, second).endswith("conflicts"))])


@journey("Restart Emacs")
def restart(qa, repo):
    name = start_task(qa, "Remember me", "remember-me")
    qa.restart()
    qa.wait("the task, after the restart", lambda s: qa.task(s, name))
    workspaces = qa.emacs.eval("(and (roost--workspace-backend) t)") == "t"
    qa.step("After a restart", expect=[
        # With workspaces, Emacs starts in one of your own.
        ("no sidebar there", lambda s: not qa_sidebar(s)) if workspaces else
        ("the sidebar lists it", lambda s: name in sidebar_rows(s))])
    open_task(qa, name)
    # Painted from the host, a round trip away.
    qa.wait("its screen", lambda s: any("PROMPT Remember me" in w["text"] for w in terminals(s)))
    qa.step("Its terminal again", expect=[
        ("the agent's earlier output", lambda s: any("PROMPT Remember me" in w["text"] for w in terminals(s))),
        ("its panel beside it", lambda s: panel_text(qa, s).startswith(name))])


@journey("Search the conversations")
def search(qa, repo):
    # Longer than a result's line: one its line shows whole has no more.
    name = start_task(qa, "Find the needle in the notes, then say what each note is for, which of "
                      "them are due this week, and which could go, one line for each", None)
    qa.keys("C-c r /")
    qa.wait("the search prompt", lambda s: s["prompt"])
    qa.type("needle\r")
    # From every host searched: with --remote, two.
    qa.wait("the results", lambda s: name in (qa.window(s, "roost-search-mode") or {}).get("text", "")
            and "Searching" not in qa.window(s, "roost-search-mode")["text"])
    qa.step("Messages with the word", expect=[
        ("yours", lambda s: "You" in qa.window(s, "roost-search-mode")["text"]),
        ("and the agent's", lambda s: "PROMPT Find the needle" in qa.window(s, "roost-search-mode")["text"])])
    results = qa.window(qa.screen(), "roost-search-mode")["text"]
    qa.keys("TAB")
    qa.step("A message shown whole", expect=[
        ("more than before", lambda s: qa.window(s, "roost-search-mode")["text"] != results)])
    qa.keys("TAB")
    qa.step("Folded again", expect=[
        ("as it was", lambda s: qa.window(s, "roost-search-mode")["text"] == results)])
    message = lambda s: re.match(r"\s+\S.*  (You|Claude) ", s["line"])
    first = qa.screen()["line"]
    qa.keys("n")
    qa.step("n goes to the next message", expect=[
        ("a message", message), ("another", lambda s: s["line"] != first)])
    qa.keys("p")
    qa.step("p goes back", expect=[("to the first", lambda s: s["line"] == first)])
    qa.keys("g")
    qa.wait("the results again", lambda s: "Searching" not in qa.window(s, "roost-search-mode")["text"])
    qa.step("g searches again", expect=[
        ("the same messages", lambda s: unclocked(qa.window(s, "roost-search-mode")["text"]) == unclocked(results)),
        ("point where it was", lambda s: s["line"] == first)])
    qa.keys("RET")
    qa.wait("its terminal", lambda s: (s.get("task") or {}).get("name") == name and selected_terminal(s))
    qa.step("RET opens its task", expect=[("its panel beside it", lambda s: panel_text(qa, s).startswith(name))])


def workload_text(qa, screen):
    return (qa.window(screen, "roost-workload-mode") or {}).get("text", "")


@journey("How long agents worked and waited on you")
def workload(qa, repo):
    start_task(qa, "Say what each note is for")
    qa.keys("M-x")
    qa.wait("the question", lambda s: s["prompt"])
    qa.type("roost-workload\r")
    qa.wait("the workload", lambda s: "Week" in workload_text(qa, s))
    qa.step("Today and each day of the past week", expect=[
        ("an agent worked today", lambda s: re.search(r"^Today +[1-9]", workload_text(qa, s), re.M)),
        ("six days before it", lambda s: len(re.findall(r"^(Yesterday|\w{3} \d+ \w{3}) ", workload_text(qa, s),
                                                         re.M)) == 6),
        ("the week too", lambda s: re.search(r"^Week +[1-9]", workload_text(qa, s), re.M)),
        ("it says what it counts", lambda s: "time away" in workload_text(qa, s)),
        ("it is selected", lambda s: qa.window(s, "roost-workload-mode")["selected"])])
    qa.keys("g")
    qa.wait("the workload again", lambda s: "Week" in workload_text(qa, s))
    qa.step("g asks the hosts again")
    qa.keys("q")
    qa.step("q puts it away", expect=[("it is gone", lambda s: not qa.window(s, "roost-workload-mode"))])


@journey("Open a task with a question left open")
def question_left(qa, repo):
    """A question you leave open in the minibuffer, by clicking in the
    sidebar, doesn't hold back the task you click: a completion popup such
    as vertico-posframe's hides the question then."""
    first = start_task(qa, "List the notes")
    second = start_task(qa, "Count the notes")
    open_task(qa, first)
    qa.keys("M-x")
    qa.wait("the question", lambda s: s["prompt"])
    qa.click_text(second, "roost-sidebar-list-mode")
    qa.wait(second + "'s terminal", lambda s: (s.get("task") or {}).get("name") == second
            and selected_terminal(s))
    qa.step("Clicked another task", expect=[
        ("the question is gone", lambda s: not s["prompt"]),
        ("its panel is beside it", lambda s: panel_text(qa, s).startswith(second))])
    # Into the sidebar on its project's heading, which opens nothing, and
    # `l' there, which asks once the question is gone: without recursive
    # minibuffers, as here, asking first fails.
    qa.keys("M-x")
    qa.wait("the question", lambda s: s["prompt"])
    qa.click_text(qa.host_label + " · ", "roost-sidebar-list-mode")
    qa.keys("l")
    qa.wait("which task to switch to", lambda s: (s["prompt"] or "").startswith("Switch task"))
    qa.type(first + "\r")
    qa.wait(first + "'s terminal", lambda s: (s.get("task") or {}).get("name") == first
            and selected_terminal(s))
    qa.step("Switched with l", expect=[
        ("the question is gone", lambda s: not s["prompt"]),
        ("its panel is beside it", lambda s: panel_text(qa, s).startswith(first))])


# Walking away: something left unfinished, then a task opened another way.

def leave_question(qa, tasks):
    qa.keys("M-x")
    qa.wait("the question", lambda s: s["questions"])
    qa.leave_question()


def leave_question_behind(qa, tasks):
    leave_question(qa, tasks)
    go_terminal(qa, None)


def leave_roost_question(qa, tasks):
    qa.keys("C-c r l")
    qa.wait("which task to switch to", lambda s: (s["prompt"] or "").startswith("Switch task"))
    qa.leave_question()


def leave_menu(qa, tasks):
    qa.keys("C-c r")
    qa.wait("the menu", lambda s: qa.emacs.eval("(and transient--prefix t)") == "t")


def leave_draft(qa, tasks):
    qa.keys("C-c r c")
    qa.wait("the draft", lambda s: (qa.window(s, "roost-compose-mode") or {}).get("selected"))
    qa.type("Half a thought")


def leave_attaching(qa, tasks):
    qa.keys("M-x")
    qa.wait("the question", lambda s: s["prompt"])
    qa.type("roost-send\r")
    qa.wait("the draft", lambda s: (qa.window(s, "roost-send-mode") or {}).get("selected"))
    qa.type("Half a thought")
    qa.keys("C-c C-a")
    qa.wait("which file", lambda s: (s["prompt"] or "").startswith("Attach file"))
    qa.leave_question()


def leave_opening(qa, tasks):
    # Its host replies after what comes next.
    qa.emacs.eval("(qa-slow-opens 1 3)")
    # Scrolled into sight, as a click on a project below the tasks leaves it.
    qa.emacs.eval("(qa-sidebar-show-row %s)" % lisp(tasks["opening"]))
    qa.click_text(tasks["opening"], "roost-sidebar-list-mode")


def leave_note_box(qa, tasks):
    if qa.host or qa.emacs.eval("(and (require 'magit nil t) t)") != "t":
        # Magit over TRAMP's ssh method is too slow on a host this far away.
        raise NotApplicable()
    # Written afresh each time, rather than added to the last pair's.
    qa.emacs.eval("(roost--remove-notes #'always)")
    qa.keys("C-c r r")
    qa.wait("Magit", lambda s: (qa.window(s, "magit-status-mode") or {}).get("selected"))
    qa.keys("C-s")
    qa.type("+Sorted.")
    qa.keys("RET ;")
    qa.wait("the note box", lambda s: (qa.window(s, "roost-note-box-mode") or {}).get("selected"))
    qa.type("Half a note")


def leave_discard_question(qa, tasks):
    # Its file not committed: discarding it asks you to type discard.
    qa.keys("M-x")
    qa.wait("the question", lambda s: s["prompt"])
    qa.type("roost-discard\r")
    qa.wait("the word to type", lambda s: "Type discard" in (s["prompt"] or ""))
    qa.leave_question()


def leave_mouse_press(qa, tasks):
    # In a terminal whose program takes the mouse, a press whose release
    # the terminal never gets, as when tmux wasn't replying.  It was Eat
    # that then held every click after it, so only tmux-control's terminals.
    if qa.args.backend != "tmux-control":
        raise NotApplicable()
    qa.type("mouse\r")
    qa.wait("the terminal to take the mouse", lambda s: qa.emacs.eval("(qa-terminal-takes-mouse)") == "t")
    if qa.emacs.eval("(qa-press-terminal)") != "t":
        raise Stuck("No terminal selected to press in")
    qa.settle()


WALK_STARTERS = [
    ("M-x left open", leave_question),
    ("M-x left behind in the terminal", leave_question_behind),
    ("Roost's Switch task left open", leave_roost_question),
    ("Roost's menu left open", leave_menu),
    ("a draft half written", leave_draft),
    ("a prompt's file to attach not yet chosen", leave_attaching),
    ("another task still opening", leave_opening),
    ("a mouse press in the terminal never let go", leave_mouse_press),
    ("a review note half written", leave_note_box),
    ("Roost's question before discarding a task left open", leave_discard_question),
]


def to_sidebar(qa):
    """Click the sidebar where no task is: on the project's heading, which
    many tasks can scroll out of sight, as when a menu takes the frame's
    bottom, so scrolled into it first, as with the mouse wheel."""
    qa.emacs.eval("(qa-sidebar-to-top)")
    qa.click_text(qa.host_label + " · ", "roost-sidebar-list-mode")


def go_click(qa, target):
    qa.emacs.eval("(qa-sidebar-show-row %s)" % lisp(target))
    qa.click_text(target, "roost-sidebar-list-mode")


def go_switch(qa, target):
    to_sidebar(qa)
    qa.keys("l")
    qa.wait("which task to switch to", lambda s: (s["prompt"] or "").startswith("Switch task"))
    qa.type(target + "\r")


def go_next(qa, target):
    to_sidebar(qa)
    qa.keys("n")


def go_shell(qa, target):
    to_sidebar(qa)
    if qa.emacs.eval("(qa-goto-row %s)" % lisp(target)) != "t":
        raise Stuck("No row for %s in the sidebar" % target)
    qa.keys("t")


def go_view(key, needs_magit=False):
    """Press KEY on TARGET's row in the sidebar, to show something of
    TARGET's: its Magit or its files."""
    def go(qa, target):
        if needs_magit and (qa.host or qa.emacs.eval("(and (require 'magit nil t) t)") != "t"):
            # Magit over TRAMP's ssh method is too slow on a host this far away.
            raise NotApplicable()
        to_sidebar(qa)
        if qa.emacs.eval("(qa-goto-row %s)" % lisp(target)) != "t":
            raise Stuck("No row for %s in the sidebar" % target)
        qa.keys(key)
    return go


go_review = go_view("r", needs_magit=True)
go_files = go_view("f")


def go_changed_file(qa, target):
    """Click the file TARGET changed, in its panel, which `i' on its row
    shows beside the terminal on screen."""
    if qa.host or qa.emacs.eval("(and (require 'magit nil t) t)") != "t":
        # Magit over TRAMP's ssh method is too slow on a host this far away.
        raise NotApplicable()
    to_sidebar(qa)
    if qa.emacs.eval("(qa-goto-row %s)" % lisp(target)) != "t":
        raise Stuck("No row for %s in the sidebar" % target)
    qa.keys("i")
    qa.wait("its changed file", lambda s: qa.emacs.eval('(and (qa--find-button "notes.py" 0) t)') == "t")
    qa.click("notes.py")


def go_review_thread(qa, target):
    """Click the review thread on TARGET's pull request, in its panel, which
    `i' on its row shows beside the terminal on screen."""
    if qa.host:
        # Its pull request is set up on this machine only.
        raise NotApplicable()
    to_sidebar(qa)
    if qa.emacs.eval("(qa-goto-row %s)" % lisp(target)) != "t":
        raise Stuck("No row for %s in the sidebar" % target)
    qa.keys("i")
    # Below its files, which a panel under the terminal can leave out of
    # sight: scrolled to, as with the mouse wheel.
    qa.wait("its review thread", lambda s: qa.emacs.eval('(qa-scroll-to-text "notes.py:1" "roost-task-info-mode")') == "t"
            and qa.emacs.eval('(and (qa--find-button "notes.py:1" 0) t)') == "t")
    qa.click("notes.py:1")


def task_worktree(qa, name):
    """Where task NAME's worktree is, as Roost has it."""
    return json.loads(qa.emacs.eval("(roost--field (seq-find (lambda (task) (equal (roost--field task 'name) %s))"
                                    " (roost-tasks)) 'worktree)" % lisp(name)))


def shows_file(qa, name, path):
    """Whether the screen shows PATH of NAME's worktree, selected, in NAME's frame."""
    def check(screen):
        # On a remote host, as a TRAMP name: the host's own path is the worktree's.
        visited = qa.emacs.eval("(with-current-buffer (window-buffer (selected-window))"
                                " (and buffer-file-name (file-local-name buffer-file-name)))")
        return bool((screen.get("task") or {}).get("name") == name and visited != "nil"
                     and Path(json.loads(visited)).resolve() == (Path(task_worktree(qa, name)) / path).resolve()
                     and qa.emacs.json("(json-encode (qa-selected-task))") == name)
    return check


def shows_view(qa, name, mode):
    """Whether the screen shows a MODE buffer of NAME's worktree, selected,
    in NAME's frame.  Where its terminal went, Magit or Dired chose: the
    frame's rules say whether another task's is on screen."""
    def check(screen):
        window = qa.window(screen, mode) or {}
        return bool((screen.get("task") or {}).get("name") == name and window.get("selected")
                    and qa.emacs.json("(json-encode (qa-selected-task))") == name)
    return check


def go_draft_name(qa, target):
    """Click TARGET's name in a new task's draft about a file it changes,
    shown in the window of the terminal on screen as from a file there.
    A draft you have written in shows no file, nor names a task."""
    if qa.emacs.eval("(qa-draft-about %s)" % lisp(target)) != "t":
        raise NotApplicable()
    qa.click(target)


def go_notification(qa, target):
    host, id = next(t["key"] for t in qa.screen()["tasks"] if t["name"] == target).split("/")
    qa.emacs.eval("(roost--open-from-notification %s %s)"
                  % ("nil" if host == "local" else lisp(host), lisp(id)))
    qa.settle()


def go_panel_key(qa, target):
    """Click the step TARGET's panel names to answer it, "Answer it in its
    terminal: RET", in the panel `i' on its row shows beside the terminal
    on screen."""
    to_sidebar(qa)
    if qa.emacs.eval("(qa-goto-row %s)" % lisp(target)) != "t":
        raise Stuck("No row for %s in the sidebar" % target)
    qa.keys("i")
    step = "Answer it in its terminal"
    qa.wait("its next step", lambda s: qa.emacs.eval("(qa-scroll-to-text %s \"roost-task-info-mode\")"
                                                     % lisp(step)) == "t")
    qa.click_text(step, "roost-task-info-mode")


def go_terminal(qa, target):
    if qa.emacs.eval("(qa-click-terminal)") != "t":
        raise NotApplicable("No terminal on screen to click")
    qa.settle()


def shows(qa, name, shell=False):
    """Whether the screen shows NAME's terminal, selected, in its own frame:
    its agent, or with SHELL, the shell beside it."""
    def check(screen):
        task, selected = screen.get("task") or {}, selected_terminal(screen)
        return (task.get("name") == name and selected is not None
                and selected["terminal"] == task["terminal"]
                and (selected["pane"] != task["pane"]) == shell)
    return check


def drafts_own(screen):
    """Whether each prompt or pull request draft on screen is for its
    frame's task: one for another waits until that task is opened."""
    task = (screen.get("task") or {}).get("key")
    return all(window.get("draft") in (None, task) for window in screen["windows"])


# Each: what you do, whose task it opens (None: none, you stay), and with
# which pane.
def go_project(qa, target):
    _, label = budget_project(qa)
    qa.emacs.eval("(qa-scroll-to-text %s \"roost-sidebar-list-mode\")" % lisp(label))
    qa.click_text(label, "roost-sidebar-list-mode")


def go_other_directory(qa, target):
    # Its folder typed, not chosen in the system's dialog, which nothing here
    # could answer; on two hosts, the host first from a menu.
    qa.emacs.eval("(setq use-file-dialog nil)")
    if qa.host:
        qa.emacs.eval("(qa-answer-popups %s)" % lisp(qa.host_label))
    qa.emacs.eval("(qa-scroll-to-text %s \"roost-sidebar-list-mode\")" % lisp("Other directory…"))
    qa.click_text("Other directory…", "roost-sidebar-list-mode")


def offer_row(qa, screen, title):
    """Whether the sidebar lists an offer of TITLE under its task."""
    return any(re.match(r" +%s.* offer$" % re.escape(title), line) for line in sidebar_rows(screen).split("\n"))


def click_offer(qa, title, button=1):
    """Click the offer of TITLE in the sidebar, which many tasks can scroll
    out of sight."""
    qa.emacs.eval("(qa-scroll-to-text %s \"roost-sidebar-list-mode\")" % lisp(title))
    qa.click_text(title, "roost-sidebar-list-mode", button)


WALK_OFFER = "Tally it later"


def draft_kept(qa):
    """Whether a draft still holds what the walk left half written."""
    return any("Half a thought" in draft for draft in qa.emacs.json("(json-encode (vconcat (qa-drafts)))"))


def go_offer(qa, target):
    # TARGET's agent offers a task as you were away: sent the prompt as `e'
    # sends one, which moves nothing. Then a click on the offer, once it is
    # this one: one a pair before left waiting, which its agent offers
    # again, under the same title.
    task = "(seq-find (lambda (task) (equal (roost--field task 'name) %s)) (roost-tasks))" % lisp(target)
    made = lambda: qa.emacs.json("(json-encode (or (alist-get 'at (seq-find (lambda (offer) (equal (alist-get 'title offer)"
                                 " %s)) (roost--offers %s))) \"\"))" % (lisp(WALK_OFFER), task))
    before = made()
    qa.emacs.eval("(progn (roost--act %s \"send\" '((text . %s))) t)" % (task, lisp("offer " + WALK_OFFER)))
    qa.wait("its offer", lambda s: offer_row(qa, s, WALK_OFFER) and made() not in ("", before))
    click_offer(qa, WALK_OFFER)


WALK_INTERRUPTERS = [
    ("a click on another task", go_click, "other"),
    ("l in the sidebar", go_switch, "other"),
    ("n in the sidebar", go_next, "waiting"),
    ("t on another task's row", go_shell, "other"),
    # Its terminal first, in place of the one on screen: a frame shows one
    # task.
    ("r on another task's row", go_review, "other"),
    ("f on another task's row", go_files, "other"),
    ("a click on a file in another task's panel", go_changed_file, "other"),
    ("a click on another task's name in a draft", go_draft_name, "other"),
    ("a click on a review thread in another task's panel", go_review_thread, "other"),
    ("a click on the step another task's panel names", go_panel_key, "waiting"),
    ("a click on a notification", go_notification, "other"),
    ("a click in the terminal", go_terminal, None),
    ("a click on a project to start a task in", go_project, None),
    ("a click on an agent's offer", go_offer, "other"),
    ("a click on Other directory…", go_other_directory, None),
]


@journey("Walk away from something unfinished")
def walk_away(qa, repo):
    """Leave something unfinished, as you do: a question, Roost's menu, a
    draft, a task still opening, a mouse press in a terminal.  Then go to
    a task another way.  The task you went to opens, what you left is quit
    or kept, and nothing waits unseen."""
    # So that the other task's agent can offer one.
    qa.emacs.eval("(setq roost-agent-offers t)")
    home = start_task(qa, "Sort the notes")
    # A change of its own, not committed: a line to write a note on in
    # Magit, and a file discarding it would lose.
    open_task(qa, home)
    qa.keys("C-c r e")
    qa.wait("the prompt", lambda s: s["prompt"])
    qa.type("ask echo 'Sorted.' >> README.md\r")
    answer_yes(qa, home)
    other = start_task(qa, "Tally the notes")
    # A change of its own, a file its panel lists.
    open_task(qa, other)
    qa.keys("C-c r e")
    qa.wait("the prompt", lambda s: s["prompt"])
    qa.type("ask echo '# Tallied' >> notes.py\r")
    answer_yes(qa, other)
    if not qa.host:
        # Committed and pushed, with a pull request a review thread is open on.
        worktree = task_worktree(qa, other)
        qa.git(worktree, "commit", "-qam", "Tally the notes")
        origin(qa, repo)
        branch = qa.git(worktree, "rev-parse", "--abbrev-ref", "HEAD")
        qa.git(worktree, "push", "-q", "origin", branch)
        thread = dict(isResolved=False, path="notes.py", line=1, diffSide="RIGHT",
                      comments=dict(nodes=[dict(createdAt="2026-01-01T00:00:00Z")]),
                      opening=dict(nodes=[dict(author=dict(login="qa"), bodyText="Say what is tallied.")]))
        github(qa, list=[dict(number=31, url="https://github.com/qa/notes/pull/31", state="OPEN",
                              headRefOid=qa.git(worktree, "rev-parse", "HEAD"), statusCheckRollup=[])],
               reviews={"31": dict(mergeable="MERGEABLE", reviewRequests=dict(nodes=[]),
                                   reviewThreads=dict(totalCount=1, nodes=[thread]))})
        qa.keys("C-c r g")
        qa.wait("its review thread", lambda s: qa.emacs.eval(
            "(and (alist-get 'openThreads (roost--field (seq-find (lambda (task) (equal (roost--field task 'name) %s))"
            " (roost-tasks)) 'prStatus)) t)" % lisp(other)) == "t")
    waiting = new_task(qa, "ask git log")
    qa.status(waiting, "permission")
    timeout = 15 if qa.host else 8
    for title, leave in WALK_STARTERS:
        for going, go, whose in WALK_INTERRUPTERS:
            tasks = dict(home=home, other=other, waiting=waiting)
            target = tasks.get(whose)
            # Still opening: the one you aren't going to.
            tasks["opening"] = waiting if whose == "other" else other
            pair = "%s, then %s" % (title, going)
            # QA_WALK_ONLY, a regexp, takes only the pairs it matches, as to
            # look again at one that failed.
            if not re.search(os.environ.get("QA_WALK_ONLY", ""), pair):
                continue
            qa.dismiss()
            qa.emacs.eval("(qa-fresh-start)")
            open_task(qa, home)
            try:
                leave(qa, tasks)
                go(qa, target)
            except NotApplicable:
                continue
            except Stuck as stuck:
                qa.step(pair, expect=[(str(stuck), lambda s: False)])
                continue
            shell = go is go_shell
            if go is go_review:
                opens = (target + "'s Magit opens", shows_view(qa, target, "magit-status-mode"))
            elif go is go_files:
                opens = (target + "'s files open", shows_view(qa, target, "dired-mode"))
            elif go is go_changed_file:
                opens = (target + "'s diff of the file opens", shows_view(qa, target, "magit-diff-mode"))
            elif go is go_review_thread:
                opens = (target + "'s file opens at the thread", shows_file(qa, target, "notes.py"))
            elif go is go_project:
                # A draft begun stays as it is; an untouched one is the project's.
                opens = ("a new task's draft opens, selected",
                         lambda s: (qa.window(s, "roost-compose-mode") or {}).get("selected"))
            elif go is go_offer:
                # A new task's draft you wrote in stays, and so does the
                # offer; else the offer opens as a draft, and waits on.
                opens = (("your draft stays, and the offer waits",
                          lambda s: draft_kept(qa) and offer_row(qa, s, WALK_OFFER))
                         if leave is leave_draft else
                         ("the offer's draft opens, selected, and the offer waits",
                          lambda s: (qa.window(s, "roost-compose-mode") or {}).get("selected")
                          and "offered by " + target in qa.window(s, "roost-compose-mode")["text"]
                          and offer_row(qa, s, WALK_OFFER)))
            elif go is go_other_directory:
                # Where more than one host is known, it asks which first.
                opens = ("its host or folder is the one question open",
                         lambda s: (s["prompt"] or "").startswith(("Project checkout", "Host"))
                         and qa.emacs.eval("(minibuffer-depth)") == "1")
            else:
                opens = ((target + "'s " + ("shell" if shell else "terminal") + " opens", shows(qa, target, shell))
                         if target else (home + "'s terminal stays", shows(qa, home)))
            screen = qa.until(opens[1], timeout)
            if go is go_notification and screen["in-question"]:
                # You are answering a question: the task waits until you are done.
                qa.step(pair, expect=[("it waits for the question you are in",
                                       lambda s: s["held"] and not opens[1](s))])
                qa.keys("C-g")
                pair += ", and that question quit"
                qa.until(opens[1], timeout)
            expect = [opens, ("no other task's draft beside it", drafts_own)]
            if leave is leave_opening:
                # Once the first task's late reply has come, which must not
                # take the place of what you went to.
                late = ("the first task's late reply came",
                        lambda s: qa.emacs.eval("(qa-held-replies)") == "0")
                qa.until(late[1], timeout)
                qa.settle()
                expect.append(late)
            if leave in (leave_draft, leave_attaching):
                expect.append(("the draft is kept", lambda s: any(
                    "Half a thought" in draft for draft in qa.emacs.json("(json-encode (vconcat (qa-drafts)))"))))
            if leave is leave_note_box:
                box = lambda s: qa.window(s, "roost-note-box-mode")
                expect += [
                    # Its box hides while its line is out of sight.
                    ("the note is kept, saved or in its box",
                     lambda s: qa.emacs.eval('(and (string-search "Half a note" (or (roost--note-box-text) ""))'
                                             ' t)') == "t"
                     or qa.emacs.eval('(and (seq-some (lambda (note) (string-search "Half a note" (alist-get \'text note)))'
                                      ' (roost--notes)) t)') == "t"),
                    ("its box only over its Magit", lambda s: not box(s)
                     or any(w["mode"] == "magit-status-mode" and not w["child"] for w in s["windows"]))]
            if leave is leave_discard_question:
                expect.append(("the task you were asked about is still there", lambda s: qa.task(s, home)))
            qa.step(pair, expect=expect)
            if go is go_other_directory:
                qa.emacs.eval("(setq use-file-dialog t)")
    # GitHub and offers as other journeys find them.
    github(qa, list=[], reviews={})
    qa.emacs.eval("(setq roost-agent-offers nil)")


@journey("A second frame")
def frames(qa, repo):
    """Each frame keeps its own task: what one shows, the other leaves alone."""
    first = start_task(qa, "Mind the first frame", None)
    open_task(qa, first)
    qa.keys("C-x 5 2")
    qa.wait("the new frame", lambda s: len(s.get("frames") or {}) == 2)
    qa.emacs.eval("(set-frame-size nil %d %d)" % FRAME)
    qa.step("A second frame", expect=[
        ("each frame has the sidebar",
         lambda s: len([w for w in s["windows"] if w["mode"] == "roost-sidebar-list-mode"]) == 2)])
    second = start_task(qa, "Mind the second frame", None)
    qa.step("A task in the second frame", expect=[
        ("its terminal there", lambda s: (s.get("task") or {}).get("name") == second and selected_terminal(s)),
        ("and the first frame still the first task's",
         lambda s: any((t or {}).get("name") == first for t in (s.get("frames") or {}).values()))])
    qa.keys("C-x 5 0")
    qa.wait("one frame", lambda s: len(s.get("frames") or {}) == 1)
    qa.step("Back to one frame", expect=[
        ("its task as it was", lambda s: (s.get("task") or {}).get("name") == first)])


def drafts_here(screen):
    """The prompt drafts shown in the frame of the selected window."""
    here = next((w.get("frame") for w in screen["windows"] if w["selected"]), None)
    return [w for w in screen["windows"] if w["mode"] == "roost-send-mode" and w.get("frame") == here]


@journey("A draft in two frames")
def draft_frames(qa, repo):
    """Without workspaces, a prompt draft another task took off two frames
    comes back in each, once its task is opened there again."""
    if qa.emacs.eval("(and (roost--workspace-backend) t)") == "t":
        # Each frame has workspaces of its own, which keep their drafts.
        qa.notes.add("No two-frame draft journey: with workspaces, drafts stay in each frame's own")
        return
    first = start_task(qa, "Write in two frames")
    second = start_task(qa, "Step between frames")
    open_task(qa, first)
    qa.keys("M-x")
    qa.wait("the question", lambda s: s["prompt"])
    qa.type("roost-send\r")
    qa.wait("the draft", lambda s: (qa.window(s, "roost-send-mode") or {}).get("selected"))
    qa.type("Half a thought")
    qa.keys("C-x 5 2")
    qa.wait("the new frame", lambda s: len(s.get("frames") or {}) == 2)
    qa.emacs.eval("(set-frame-size nil %d %d)" % FRAME)
    qa.step("The draft in a second frame", expect=[("it shows there", drafts_here)])
    open_task(qa, second)
    qa.step("Another task in the second frame", expect=[("the draft waits", lambda s: not drafts_here(s))])
    qa.keys("C-x 5 o")
    qa.wait("the first frame", lambda s: (s.get("task") or {}).get("name") == first)
    open_task(qa, second)
    qa.step("Another task in the first frame", expect=[("the draft waits", lambda s: not drafts_here(s))])
    back = ("the draft beside its terminal, which is selected", lambda s: shows(qa, first)(s) and drafts_here(s))
    open_task(qa, first)
    qa.step("Back in the first frame", expect=[back])
    qa.keys("C-x 5 o")
    qa.wait("the second frame", lambda s: (s.get("task") or {}).get("name") == second)
    open_task(qa, first)
    qa.step("Back in the second frame too", expect=[back])
    qa.keys("C-x 5 0")
    qa.wait("one frame", lambda s: len(s.get("frames") or {}) == 1)


@journey("A draft from an Org heading")
def org(qa, repo):
    plans = qa.work / "plans.org"
    plans.write_text("* Add a search command\nSearch notes by word, ignoring case.\n")
    qa.keys("C-x C-f")
    qa.type(str(plans) + "\r")
    qa.wait("plans.org", lambda s: s["selected"] == "plans.org")
    qa.keys("M-<")
    qa.keys("C-c r c")
    qa.wait("the draft", lambda s: (qa.window(s, "roost-compose-mode") or {}).get("selected"))
    qa.step("The heading as the prompt", expect=[
        ("the heading", lambda s: "Add a search command" in qa.window(s, "roost-compose-mode")["text"]),
        ("and its notes", lambda s: "ignoring case" in qa.window(s, "roost-compose-mode")["text"])])
    before = {t["name"] for t in qa.screen()["tasks"]}
    qa.keys("C-c C-c")
    screen = qa.wait("the task", lambda s: {t["name"] for t in s["tasks"]} - before)
    name = next(t["name"] for t in screen["tasks"] if t["name"] not in before)
    qa.step("The heading knows its task", expect=[
        ("it is named for the heading", lambda s: name.startswith("add-search")),
        ("the heading has its ROOST_TASK",
         lambda s: qa.emacs.eval('(with-current-buffer "plans.org" (org-entry-get (point-min) "ROOST_TASK"))')
         not in ("nil", ""))])


def tab_per_task(qa):
    """Keep a tab for each task; return `roost-workspace' as it was, to set
    back after: with --popular, perspectives, for the journeys after."""
    workspace = qa.emacs.eval("roost-workspace")
    qa.emacs.eval("(progn (switch-to-buffer \"*scratch*\") (setq roost-workspace 'tab-bar) (tab-bar-mode 1))")
    return workspace


def end_tab_per_task(qa, workspace):
    """Back to one frame's single tab, and `roost-workspace' as WORKSPACE."""
    qa.emacs.eval("(progn (tab-bar-close-other-tabs) (tab-bar-rename-tab \"\") (tab-bar-mode -1) "
                  "(setq roost-workspace '%s))" % workspace)
    qa.settle()


@journey("A tab per task")
def tabs(qa, repo):
    """With tab-bar-mode, each task has a tab of its own, which a task of the
    same name leaves alone, and which goes with its task."""
    workspace = tab_per_task(qa)
    try:
        first = start_task(qa, "Draw a tab")
        qa.step("A task in its own tab", expect=[
            ("the tab has its name", lambda s: s["workspace"] == qa.host_label + "/" + first),
            ("its terminal there", lambda s: (s.get("task") or {}).get("name") == first and selected_terminal(s)),
            ("its panel beside it", lambda s: panel_text(qa, s).startswith(first))])
        elder = qa.task(qa.screen(), first)["key"]
        qa.keys("C-c r c")
        qa.type("Draw a tab")
        qa.keys("C-c C-c")
        screen = qa.wait("a second task named " + first,
                         lambda s: len([t for t in s["tasks"] if t["name"] == first]) == 2)
        twin = next(t["key"] for t in screen["tasks"] if t["name"] == first and t["key"] != elder)
        qa.wait("its terminal", lambda s: (s.get("task") or {}).get("key") == twin and selected_terminal(s))
        qa.step("A second task of the same name", expect=[
            ("its tab has its ID too",
             lambda s: s["workspace"] == "%s/%s:%s" % (qa.host_label, first, twin.split("/")[1][:6])),
            ("the first's tab keeps its name", lambda s: qa.host_label + "/" + first in s["workspaces"])])
        qa.keys("C-x t RET")
        qa.type("%s/%s\r" % (qa.host_label, first))
        qa.step("Back in the first's tab", expect=[
            ("it is the first task's", lambda s: (s.get("task") or {}).get("key") == elder),
            ("its panel beside it", lambda s: panel_text(qa, s).startswith(first)),
            ("no tab was added", lambda s: len(s["workspaces"]) == 3)])
        # A tab of its own in a second frame too, which has tabs of its own.
        tab = qa.host_label + "/" + first
        anywhere = ("(and (seq-some (lambda (frame) (with-selected-frame frame (member %s (roost--tabs))))"
                    " (seq-remove #'frame-parent (frame-list))) t)" % lisp(tab))
        qa.keys("C-x 5 2")
        qa.wait("the new frame", lambda s: len(s.get("frames") or {}) == 2)
        qa.emacs.eval("(set-frame-size nil %d %d)" % FRAME)
        qa.emacs.eval("(roost-open-task (seq-find (lambda (task) (equal (format \"%%s/%%s\" (or (roost--field task 'host)"
                      " \"local\") (roost--field task 'id)) %s)) (roost-tasks)))" % lisp(elder))
        qa.wait("its tab there", lambda s: tab in s["workspaces"] and (s.get("task") or {}).get("key") == elder)
        qa.keys("C-x 5 o")
        qa.wait("the first frame", lambda s: s["workspace"] == tab)
        qa.keys("C-c r x")
        qa.wait("the question", lambda s: s["prompt"])
        qa.type("y")
        qa.wait("the task to go", lambda s: not any(t["key"] == elder for t in s["tasks"]), timeout=30)
        qa.step("Retired, with its tab", expect=[
            ("its tab is gone", lambda s: tab not in s["workspaces"]),
            ("from the other frame too", lambda s: qa.emacs.eval(anywhere) == "nil"),
            ("the other's is still there", lambda s: len(s["workspaces"]) == 2)])
        qa.emacs.eval("(dolist (frame (seq-remove #'frame-parent (frame-list)))"
                      " (unless (eq frame (selected-frame)) (delete-frame frame)))")
        # A task whose tab you closed: a new tab starts with the terminal
        # you were in, which its own takes the place of.
        untabbed = start_task(qa, "Close my tab")
        qa.emacs.eval("(tab-bar-close-tab-by-name %s)" % lisp(qa.host_label + "/" + untabbed))
        qa.wait("its tab to go", lambda s: qa.host_label + "/" + untabbed not in s["workspaces"])
        go_files(qa, untabbed)
        files = shows_view(qa, untabbed, "dired-mode")
        qa.wait("its files", files)
        qa.step("Its files, from its row, in a tab again", expect=[
            ("in its tab", lambda s: s["workspace"] == qa.host_label + "/" + untabbed),
            ("its files there", files)])
    finally:
        end_tab_per_task(qa, workspace)


@journey("The sidebar where a task is")
def own_workspace(qa, repo):
    """With workspaces, the sidebar is in a task's, and in one of your own
    only while it shows a task's terminal: a plain tmux terminal there
    doesn't pass for a task.  A new frame, in a workspace of its own, goes
    by the same rule.  Tabs, or with --popular, perspectives."""
    perspective = qa.emacs.eval("(roost--workspace-backend)") == "perspective"
    workspace = None if perspective else tab_per_task(qa)
    mine = "(persp-switch \"main\")" if perspective else "(tab-bar-select-tab 1)"
    plain = "%s/%s/plain" % (qa.host or "local", qa.name)
    mine_terminal = None

    def to_mine():
        qa.emacs.eval("(progn %s (qa-fresh-start))" % mine)
        return qa.wait("no sidebar", lambda s: not qa_sidebar(s))

    try:
        to_mine()
        qa.step("A workspace of your own", expect=[
            ("no sidebar", lambda s: not qa_sidebar(s)),
            ("no panel", lambda s: not qa.window(s, "roost-task-info-mode"))])
        qa.keys("M-x")
        qa.wait("the question", lambda s: s["prompt"])
        qa.type("roost-sidebar\r")
        qa.wait("it to be off", lambda s: (s["echo"] or "").startswith("Sidebar off"))
        qa.keys("M-x")
        qa.wait("the question", lambda s: s["prompt"])
        qa.type("roost-sidebar\r")
        qa.step("Turned on there", expect=[
            ("the echo area says where it shows",
             lambda s: s["echo"] == "Sidebar on; it shows where a task is open"),
            ("no sidebar", lambda s: not qa_sidebar(s))])
        name = start_task(qa, "Mind the sidebar")
        # Its pane too: a buffer that stands in for the terminal until its
        # pane is there has another name, and goes.
        screen = qa.wait("the sidebar", lambda s: qa_sidebar(s) and (selected_terminal(s) or {}).get("pane"))
        terminal = selected_terminal(screen)["buffer"]
        qa.step("A task's workspace", expect=[
            ("its terminal", lambda s: (s.get("task") or {}).get("name") == name and selected_terminal(s)),
            ("the sidebar", lambda s: qa_sidebar(s)),
            ("its panel", lambda s: panel_text(qa, s).startswith(name))])
        to_mine()
        qa.step("Yours again", expect=[("no sidebar", lambda s: not qa_sidebar(s))])
        qa.plain_terminals.add(plain)
        qa.tmux("new-session", "-d", "-s", "plain")
        qa.emacs.eval("(%s %%s %%s \"plain\")" % ("roost--tmux-connect-or-switch" if qa.args.backend == "ghostel-tmux"
                                                  else "tmux-control-connect") % (lisp(qa.host) if qa.host else "nil", lisp(qa.name)))
        mine = lambda s: [w for w in s["windows"] if w.get("terminal") == plain and w.get("pane")]
        screen = qa.wait("your terminal", mine)
        mine_terminal = mine(screen)[0]["buffer"]
        # The whole of the frame: a panel steps aside for a split.
        qa.emacs.eval("(progn (select-window (get-buffer-window %s)) (delete-other-windows))" % lisp(mine_terminal))
        qa.step("A plain tmux terminal there", expect=[
            ("no sidebar", lambda s: not qa_sidebar(s)),
            ("no panel", lambda s: not qa.window(s, "roost-task-info-mode"))])
        qa.emacs.eval("(switch-to-buffer %s)" % lisp(terminal))
        qa.wait("the sidebar", qa_sidebar)
        qa.step("The task's terminal there", expect=[
            ("the sidebar", lambda s: qa_sidebar(s)),
            ("its panel", lambda s: panel_text(qa, s).startswith(name))])
        qa.emacs.eval("(switch-to-buffer %s)" % lisp(mine_terminal))
        qa.wait("no sidebar", lambda s: not qa_sidebar(s))
        qa.step("Your terminal again", expect=[("no sidebar", lambda s: not qa_sidebar(s))])
        open_task(qa, name)
        qa.wait("the sidebar", qa_sidebar)
        qa.keys("C-x 5 2")
        qa.wait("the new frame", lambda s: len(s.get("frames") or {}) == 2)
        qa.emacs.eval("(set-frame-size nil %d %d)" % FRAME)
        sidebars = lambda s: len([w for w in s["windows"] if w["mode"] == "roost-sidebar-list-mode"])
        qa.wait("its sidebar", lambda s: sidebars(s) == 2)
        qa.step("A new frame on the terminal", expect=[("each frame has the sidebar", lambda s: sidebars(s) == 2)])
        qa.emacs.eval("(switch-to-buffer \"*scratch*\")")
        qa.wait("only the task's frame to have it", lambda s: sidebars(s) == 1)
        qa.step("Something else in that frame", expect=[
            ("only the task's frame has the sidebar", lambda s: sidebars(s) == 1)])
        qa.keys("C-x 5 0")
        qa.wait("one frame", lambda s: len(s.get("frames") or {}) == 1)
    finally:
        if mine_terminal:
            qa.emacs.eval("(when (get-buffer %s) (kill-buffer %s))" % (lisp(mine_terminal), lisp(mine_terminal)))
        qa.tmux("kill-session", "-t", "plain")
        qa.plain_terminals.discard(plain)
        if perspective:
            qa.settle()
        else:
            end_tab_per_task(qa, workspace)


@journey("A shell beside the agent")
def shell(qa, repo):
    """t opens a shell in the task's worktree beside its agent, and the view
    is the agent's alone again once the shell exits."""
    name = start_task(qa, "Leave room for a shell")
    screen = open_task(qa, name)
    own = screen["task"]["terminal"]
    qa.keys("C-c r t")
    qa.wait("the shell", lambda s: len(terminals(s, own)) == 2)
    # At once, as you would: the shell has to be where your typing goes.
    qa.type("echo SHELL_IN_$(basename $PWD)\r")
    qa.wait("its output", lambda s: any("SHELL_IN_%s-" % name in w["text"] or "PROMPT echo" in w["text"]
                                        for w in terminals(s, own)))
    qa.step("The shell beside the agent", expect=[
        ("in the task's worktree", lambda s: any("SHELL_IN_%s-" % name in w["text"] for w in terminals(s, own))),
        ("nothing typed for it reached the agent",
         lambda s: not any("PROMPT echo" in w["text"] for w in terminals(s, own))),
        ("the agent still in view", lambda s: any("PROMPT Leave room" in w["text"] for w in terminals(s, own)))])
    other = start_task(qa, "Step away from the shell")
    open_task(qa, name)
    qa.wait("both panes again", lambda s: len(terminals(s, own)) == 2)
    qa.step("Back to it, the shell still open", expect=[
        ("the agent's pane as tmux has it, from its first row",
         lambda s: any(w["text"].startswith("FAKE_CLAUDE_READY") for w in terminals(s, own)))])
    to_shell(qa)
    qa.type("exit\r")
    qa.wait("the shell to go", lambda s: len(terminals(s, own)) == 1 and not s["prompt"])
    qa.step("The agent alone again", expect=[
        ("its tabs back", lambda s: tabs_shown(s)),
        ("its panel beside it", lambda s: panel_text(qa, s).startswith(name))])


@journey("Forget a task")
def forget(qa, repo):
    """X drops a task from Roost and stops its agent, leaving its worktree and branch."""
    name = start_task(qa, "Forget about me")
    task = open_task(qa, name)["task"]
    branch = qa.git(repo, "branch", "--list", "--format=%(refname:short)", "roost/%s-*" % name)
    worktree = qa.emacs.json("(json-encode (roost--field (roost--frame-task) 'worktree))")
    qa.keys("C-c r X")
    qa.wait("the question", lambda s: s["prompt"])
    qa.step("Forgetting asks first", expect=[("it names the task", lambda s: name in (s["prompt"] or ""))])
    qa.type("y")
    qa.wait("the task to go", lambda s: qa.task(s, name) is None)
    qa.step("Forgotten", expect=[
        ("the echo area names what it left",
         lambda s: all(part in (s["echo"] or "") for part in ("Forgot " + name, worktree, branch))),
        ("its branch is still there", lambda s: branch and qa.git(repo, "branch", "--list", branch)),
        ("and its worktree", lambda s: worktree in qa.git(repo, "worktree", "list", "--porcelain")),
        ("its agent's session is gone",
         lambda s: task["terminal"].split("/")[-1] not in qa.tmux("list-sessions", "-F", "#S"))])


@journey("Forget a host its tasks are on")
def forget_host(qa, repo):
    """M-x roost-forget-host stops watching a host Roost remembers from a
    task started there: its tasks go from view, and their agents keep
    running.  A new task there watches it again, its other tasks with it."""
    name = start_task(qa, "Stay on the host")
    session = open_task(qa, name)["task"]["terminal"].split("/")[-1]
    on_host = lambda s: [t for t in s["tasks"] if t["key"].split("/")[0] == qa.host_label]
    known = {t["key"] for t in qa.screen()["tasks"]}
    count = len(on_host(qa.screen()))
    # Remembered rather than configured, as a host you started a task on
    # once is: here roost-hosts names it.
    qa.emacs.eval("(setq roost-hosts (remove %s roost-hosts))" % (lisp(qa.host) if qa.host else "nil"))
    try:
        qa.keys("M-x")
        qa.wait("the question", lambda s: s["prompt"])
        qa.type("roost-forget-host\r")
        qa.wait("which host", lambda s: (s["prompt"] or "").startswith("Forget host"))
        qa.type(qa.host_label + "\r")
        qa.wait("whether to", lambda s: "will no longer show" in (s["prompt"] or ""))
        qa.step("Forgetting it says what goes from view", expect=[
            ("how many tasks, and that their agents keep running",
             lambda s: re.match(r"%d tasks? on %s will no longer show; %s running\.  Forget %s\?"
                                % (count, re.escape(qa.host_label),
                                   "its agent keeps" if count == 1 else "their agents keep",
                                   re.escape(qa.host_label)), s["prompt"] or ""))])
        qa.type("y")
        qa.wait("its tasks to go", lambda s: not on_host(s))
        qa.step("Forgotten", expect=[
            ("the echo area says so", lambda s: s["echo"] == "Roost no longer watches " + qa.host_label),
            ("the sidebar lists none of its tasks", lambda s: name not in sidebar_rows(s)),
            ("its agents still run", lambda s: session in qa.tmux("list-sessions", "-F", "#S"))])
        # Not `new_task', which takes the tasks coming back for new ones.
        qa.keys("C-c r c")
        qa.type("Watch the host again")
        qa.keys("C-c C-c")
        screen = qa.wait("the new task", lambda s: {t["key"] for t in s["tasks"]} - known)
        again = next(t["key"] for t in screen["tasks"] if t["key"] not in known)
        qa.wait("its other tasks", lambda s: len(on_host(s)) == count + 1, timeout=30)
        qa.step("A new task there watches it again", expect=[
            ("its other tasks are back", lambda s: qa.task(s, name) and len(on_host(s)) == count + 1),
            ("and the new one, opened", lambda s: (s.get("task") or {}).get("key") == again and selected_terminal(s))])
    finally:
        qa.emacs.eval("(progn (setq roost-hosts '(%s)) (roost-refresh) t)" % qa.hosts)


@journey("Rename a task")
def rename(qa, repo):
    """R renames a task: in Roost, its tab and its agent's tmux window. Its
    branch keeps the name it started with."""
    workspace = tab_per_task(qa)
    try:
        name = start_task(qa, "Name me later")
        open_task(qa, name)
        branch = qa.git(repo, "branch", "--list", "--format=%(refname:short)", "roost/%s-*" % name)
        qa.keys("C-c r R")
        qa.wait("the question", lambda s: s["prompt"])
        qa.step("Renaming asks for the name", expect=[
            ("it names the task", lambda s: name in (s["prompt"] or "")),
            ("its name is there to edit", lambda s: s["minibuffer"] == name)])
        qa.keys("C-a C-k")
        qa.type("Parser fix\r")
        qa.wait("the new name", lambda s: qa.task(s, "Parser fix"))
        qa.step("Renamed", expect=[
            ("the echo area says so", lambda s: "Renamed %s to Parser fix" % name in (s["echo"] or "")),
            ("its panel has the name", lambda s: panel_text(qa, s).startswith("Parser fix")),
            ("so has the sidebar", lambda s: "Parser fix" in sidebar_rows(s)),
            ("and its tab", lambda s: s["workspace"] == qa.host_label + "/Parser fix"
             and qa.host_label + "/" + name not in s["workspaces"]),
            ("and its agent's tmux window", lambda s: "Parser fix" in qa.tmux("list-windows", "-a", "-F", "#W")),
            ("its branch keeps its name", lambda s: branch and qa.git(repo, "branch", "--list", branch))])
        qa.keys("C-c r l")
        qa.type("Parser fix\r")
        qa.wait("its terminal", lambda s: (s.get("task") or {}).get("name") == "Parser fix"
                and selected_terminal(s))
        qa.step("Opened by its new name", expect=[
            ("in the tab it had", lambda s: s["workspace"] == qa.host_label + "/Parser fix"),
            ("no tab was added", lambda s: len(s["workspaces"]) == 2)])
    finally:
        end_tab_per_task(qa, workspace)


@journey("Fork a task's commits")
def fork(qa, repo):
    """C-u c starts a task from another's HEAD, its commits included."""
    name = new_task(qa, "ask sh -c \"printf 'x\\n' > FORKED.md && git add FORKED.md && git commit -qm 'Fork me'\"")
    answer_yes(qa, name)
    qa.wait("its commit", lambda s: "Committed" in panel_text(qa, s))
    qa.keys("C-c r C-u c")
    qa.wait("the draft", lambda s: (qa.window(s, "roost-compose-mode") or {}).get("selected"))
    qa.step("A draft from its HEAD", expect=[
        ("it says the fork includes its commits",
         lambda s: "includes its commits" in qa.window(s, "roost-compose-mode")["text"])])
    before = {t["key"] for t in qa.screen()["tasks"]}
    qa.type("Carry on from there")
    qa.keys("C-c C-c")
    screen = qa.wait("the fork", lambda s: {t["key"] for t in s["tasks"]} - before)
    fork_name = next(t["name"] for t in screen["tasks"] if t["key"] not in before)
    qa.status(fork_name, "ready", "idle")
    qa.step("The fork has the commit", expect=[
        ("its branch has it",
         lambda s: "Fork me" in qa.git(repo, "log", "--format=%s", "-3",
                                       qa.git(repo, "branch", "--list", "--format=%(refname:short)",
                                              "roost/%s-*" % fork_name)))])


@journey("An image an agent shows")
def show(qa, repo):
    """An agent shows an image, which opens beside its terminal while you
    stay in it, in a window the size it needs. A click lets it fill the
    frame, and `q` puts the windows back. One much taller than its window
    is as wide as the window, to scroll. Closed, the panel's line brings
    it back; another task's terminal takes it off the screen, and it comes
    back with its own."""
    qa.emacs.eval("(setq roost-agent-offers t)")
    # Beside its worktree, so the panel names it once: not among its changes.
    task = new_task(qa, "show ../chart.png")
    qa.status(task, "ready", "idle")
    open_task(qa, task)
    image = lambda s: next((w for w in s["windows"] if w["mode"] == "image-mode"), None)
    qa.wait("the image", image, timeout=30)

    def snug(screen):
        """Whether the image's window is the image's size, give or take a few
        characters, in the direction the terminal was split."""
        (width, height), (column, line) = image(screen)["pixels"], screen["frame"]["character"]
        drawn = image(screen)["image"]
        return 0 <= width - drawn[0] <= 4 * column or 0 <= height - drawn[1] <= 3 * line

    qa.step("The agent shows an image, which opens beside its terminal", expect=[
        ("the image has a window of its own", lambda s: image(s)["buffer"] == "*roost image: %s*" % task),
        ("you stay in the terminal", lambda s: selected_terminal(s) is not None),
        ("the agent says it showed it", lambda s: "SHOWED Shown." in selected_terminal(s)["text"]),
        ("the panel names it", lambda s: "Image  chart.png" in qa.window(s, "roost-task-info-mode")["text"]),
        ("it is drawn whole, at its own size", lambda s: image(s)["image"] == [320, 200]),
        ("its window is no larger than it needs", lambda s: snug(s))])

    mains = lambda s: [w for w in s["windows"] if not w["side"] and not w["child"]]
    before = image(qa.screen())["pixels"]
    if qa.emacs.eval("(qa-click-image)") != "t":
        raise Stuck("No image on screen to click")
    qa.settle()
    qa.wait("the image alone", lambda s: len(mains(s)) == 1)
    qa.step("A click lets the image fill the frame", expect=[
        ("it is the only window but those at the sides", lambda s: mains(s) == [image(s)]),
        ("it is drawn larger, as large as the window lets it be", lambda s: image(s)["image"][0] > 320),
        ("it says how to go back", lambda s: "to put the windows back" in (s["echo"] or ""))])
    qa.keys("q")
    qa.wait("the windows back", lambda s: len(mains(s)) > 1)
    qa.step("q puts the windows back", expect=[
        ("the image is beside the terminal, as large as before", lambda s: image(s)["pixels"] == before),
        ("you are in the terminal", lambda s: selected_terminal(s) is not None)])

    qa.keys("C-c r e")
    qa.wait("the prompt", lambda s: s["prompt"])
    qa.type("show ../long.png 400x6000\r")
    qa.wait("the long image", lambda s: image(s) and image(s)["image"] == [400, 6000], timeout=30)
    qa.step("An image much taller than its window is as wide as it, to scroll", expect=[
        ("it is drawn at its own width", lambda s: image(s)["image"] == [400, 6000]),
        ("its window, on the side it was, shows the top of it", lambda s: image(s)["pixels"][1] < 6000),
        ("you stay in the terminal", lambda s: selected_terminal(s) is not None)])

    sheet = lambda s: next((w for w in s["windows"] if w["mode"] == "roost-shown-sheet-mode"), None)
    qa.keys("C-c r e")
    qa.wait("the prompt", lambda s: s["prompt"])
    qa.type("together ../before.png 640x400 ../after.png 640x400\r")
    qa.wait("the two images", lambda s: sheet(s) and len(sheet(s)["images"]) == 2, timeout=30)
    qa.step("Two images shown together are laid out in one window", expect=[
        ("both are drawn, at one size", lambda s: sheet(s)["images"][0] == sheet(s)["images"][1]),
        ("each fits in the window", lambda s: sheet(s)["images"][0][0] <= sheet(s)["pixels"][0]
         and 2 * sheet(s)["images"][0][1] <= sheet(s)["pixels"][1] + 400),
        ("each is over its file's name", lambda s: "before.png" in sheet(s)["text"] and "after.png" in sheet(s)["text"]),
        ("the panel names both",
         lambda s: "Image  before.png and after.png" in qa.window(s, "roost-task-info-mode")["text"]),
        ("you stay in the terminal", lambda s: selected_terminal(s) is not None)])
    if qa.emacs.eval("(qa-click-image)") != "t":
        raise Stuck("No images on screen to click")
    qa.settle()
    qa.wait("one image alone", lambda s: image(s) and len(mains(s)) == 1)
    qa.step("A click on one shows it alone, filling the frame", expect=[
        ("it is the first, of two", lambda s: image(s)["header"].strip().startswith("‹ 1 of 2 ›")),
        ("its name is beside the count", lambda s: "before.png" in image(s)["header"]),
        ("it is drawn larger than it was", lambda s: image(s)["image"][0] > 0)])
    qa.keys("n")
    qa.wait("the next", lambda s: image(s) and "2 of 2" in image(s)["header"])
    qa.step("n shows the next, in the same place", expect=[
        ("it is the second", lambda s: "after.png" in image(s)["header"]),
        ("alone still", lambda s: mains(s) == [image(s)])])
    qa.keys("p")
    qa.wait("the one before", lambda s: image(s) and "1 of 2" in image(s)["header"])
    qa.keys("q")
    qa.wait("both again", lambda s: sheet(s) and len(mains(s)) > 1)
    qa.step("q goes back to both, beside the terminal", expect=[
        ("both are drawn", lambda s: len(sheet(s)["images"]) == 2),
        ("you are in the terminal", lambda s: selected_terminal(s) is not None)])

    qa.keys("C-c r e")
    qa.wait("the prompt", lambda s: s["prompt"])
    qa.type("show ../long.png 400x6000\r")
    qa.wait("the long image again", lambda s: image(s) and image(s)["image"] == [400, 6000], timeout=30)
    qa.emacs.eval("(quit-window nil (get-buffer-window %s))" % lisp("*roost image: %s*" % task))
    qa.wait("the image closed", lambda s: not image(s))
    if qa.emacs.eval("(qa-click-text \"long.png\" \"roost-task-info-mode\")") != "t":
        raise Stuck("No long.png in the panel to click")
    qa.settle()
    qa.wait("the image again", image, timeout=30)
    qa.step("Closed, the panel's line brings it back", expect=[
        ("the image shows again", lambda s: image(s)["buffer"] == "*roost image: %s*" % task),
        ("the terminal is still on screen", lambda s: any(w.get("terminal") for w in s["windows"]))])

    other = start_task(qa, "Sort the charts")
    open_task(qa, other)
    qa.step("Another task's terminal takes the image off the screen", expect=[
        ("no image shows", lambda s: not image(s)),
        ("the other task's terminal does", lambda s: (s.get("task") or {}).get("name") == other)])

    open_task(qa, task)
    qa.wait("the image back", image, timeout=30)
    qa.step("It comes back with its own task", expect=[
        ("the image shows again", lambda s: image(s)["buffer"] == "*roost image: %s*" % task),
        ("its task's terminal does", lambda s: (s.get("task") or {}).get("name") == task)])


@journey("A task an agent offers")
def offer(qa, repo):
    """An agent offers a task of its own, which waits under the task that
    offered it. Opening it shows it, as a draft that starts it under that
    task, where each panel names the other, and you stay where you were:
    it waits while you look, and go elsewhere. Or its agent does it, or
    you dismiss it."""
    qa.emacs.eval("(setq roost-agent-offers t)")
    parent = new_task(qa, "offer Document the notes")
    qa.status(parent, "ready", "idle")

    def under(screen, title, word=None):
        lines = sidebar_rows(screen).split("\n")
        row = next((i for i, line in enumerate(lines) if line.startswith(" " + parent[:12])), None)
        return row is not None and row + 1 < len(lines) and lines[row + 1].startswith("   " + title[:12]) \
            and (word is None or lines[row + 1].endswith(" " + word))

    qa.wait("the offer under its task", lambda s: under(s, "Document the notes", "offer"))
    # By name: n goes first to what other journeys left waiting longer.
    open_task(qa, parent)
    qa.step("The agent offers a task, which waits under its own", expect=[
        ("the sidebar lists it under the task that offered it", lambda s: under(s, "Document the notes", "offer")),
        ("the agent says where it waits",
         lambda s: "It waits in Roost under this task" in selected_terminal(s)["text"])])

    click_offer(qa, "Document the notes")
    draft = lambda s: qa.window(s, "roost-compose-mode") or {}
    qa.wait("its draft", lambda s: draft(s).get("selected"))
    qa.step("Opening it shows it, as a draft filled in", expect=[
        ("it names the task that offered it", lambda s: "New task, offered by " + parent in draft(s)["text"]),
        ("its prompt is the agent's brief", lambda s: "Brief for Document the notes" in draft(s)["text"]),
        ("an ordinary draft's buttons, and one to dismiss it",
         lambda s: draft(s).get("header", "").endswith(" Dismiss offer   Cancel   Create ")),
        ("the offer waits still", lambda s: offer_row(qa, s, "Document the notes"))])
    # You only looked, and go to a task: nothing is decided.
    open_task(qa, parent)
    qa.step("You go to a task without deciding", expect=[
        ("the offer waits under its task", lambda s: under(s, "Document the notes", "offer")),
        ("the task's terminal is yours", lambda s: selected_terminal(s))])
    click_offer(qa, "Document the notes")
    qa.wait("its draft again", lambda s: draft(s).get("selected"))
    before = {t["key"] for t in qa.screen()["tasks"]}
    qa.click_in("header", " Create ")
    qa.wait("the task it offered", lambda s: {t["key"] for t in s["tasks"]} - before)
    qa.wait("the offer taken", lambda s: not offer_row(qa, s, "Document the notes"))
    qa.wait("its row", lambda s: under(s, "Document the notes"))
    qa.step("Started under the task that offered it, and you stay where you were", expect=[
        ("the sidebar shows it indented under that task", lambda s: under(s, "Document the notes")),
        ("the offer no longer waits", lambda s: not offer_row(qa, s, "Document the notes")),
        ("the draft is gone", lambda s: not draft(s)),
        ("the terminal of the task that offered it is still yours",
         lambda s: (s.get("task") or {}).get("name") == parent and selected_terminal(s))])
    # Where its work lives is a line to unfold, beside a terminal.
    open_task(qa, "Document the notes")
    qa.click("▸ Details")
    qa.step("Its panel names where it came from", expect=[
        ("it says which task it was started from",
         lambda s: re.search(r"Started from\s+%s" % re.escape(parent), panel_text(qa, s)))])
    qa.click("▾ Details")
    open_task(qa, parent)
    qa.click("▸ Details")
    qa.step("The other panel names it", expect=[
        ("it says which task it started", lambda s: re.search(r"Started\s+Document the notes", panel_text(qa, s)))])
    qa.click("▾ Details")
    # Back in its terminal, where the next offer is asked for.
    open_task(qa, parent)

    # Done by the agent that offered it, from the offer's menu.
    qa.type("offer Tidy the notes\r")
    qa.wait("the second offer", lambda s: offer_row(qa, s, "Tidy the notes"))
    qa.status(parent, "ready", "idle")
    qa.emacs.eval("(qa-take-popups)")
    qa.answer_popups("Do it here")
    click_offer(qa, "Tidy the notes", 3)
    qa.wait("the offer gone", lambda s: not offer_row(qa, s, "Tidy the notes"))
    open_task(qa, parent)
    line = 'PROMPT Do this task here: “Tidy the notes”'
    qa.wait("the line in its terminal", lambda s: line in (selected_terminal(s) or {}).get("text", ""))
    qa.step("Done where it was offered", expect=[
        ("its agent got a line that names it", lambda s: line in selected_terminal(s)["text"]),
        ("the offer no longer waits, and started nothing",
         lambda s: not offer_row(qa, s, "Tidy the notes") and not qa.task(s, "Tidy the notes"))])

    # Dismissed, from its menu too.
    qa.status(parent, "ready", "idle")
    qa.type("offer Lint the notes\r")
    qa.wait("the third offer", lambda s: offer_row(qa, s, "Lint the notes"))
    qa.emacs.eval("(qa-take-popups)")
    qa.answer_popups("Dismiss")
    click_offer(qa, "Lint the notes", 3)
    qa.wait("the offer gone", lambda s: not offer_row(qa, s, "Lint the notes"))
    qa.step("Dismissed", expect=[
        ("the offer no longer waits, and started nothing",
         lambda s: not offer_row(qa, s, "Lint the notes") and not qa.task(s, "Lint the notes")),
        ("the echo area says so", lambda s: "Dismissed " + parent in (s["echo"] or ""))])
    qa.emacs.eval("(setq roost-agent-offers nil)")


@journey("Start from another branch")
def other_branch(qa, repo):
    """A task started from a branch merges into it, not the primary checkout's."""
    qa.git(repo, "branch", "release")
    qa.keys("C-c r c")
    qa.wait("the draft", lambda s: (qa.window(s, "roost-compose-mode") or {}).get("selected"))
    qa.keys("C-c C-b")
    qa.wait("the question", lambda s: s["prompt"])
    qa.type("release\r")
    qa.wait("the starting ref", lambda s: "merges into release" in qa.window(s, "roost-compose-mode")["text"])
    qa.step("A draft from release", expect=[
        ("it says the task merges into release",
         lambda s: re.search(r"Start +release .*merges into release", qa.window(s, "roost-compose-mode")["text"]))])
    # Named, as another journey's task may have the name its prompt gives.
    name = "for-the-release"
    qa.keys("C-c C-n")
    qa.wait("the question", lambda s: s["prompt"])
    qa.type(name + "\r")
    qa.type("ask sh -c \"printf 'x\\n' > RELEASE.md && git add RELEASE.md && git commit -qm 'For the release'\"")
    qa.keys("C-c C-c")
    qa.wait("the task", lambda s: qa.task(s, name))
    answer_yes(qa, name)
    qa.wait("its commit", lambda s: "Committed" in panel_text(qa, s))
    qa.keys("C-c r m")
    qa.wait("the question", lambda s: s["prompt"])
    qa.step("Merging names release", expect=[("it asks to merge into release",
                                              lambda s: "release" in (s["prompt"] or ""))])
    qa.type("y")
    qa.wait("the task to go", lambda s: qa.task(s, name) is None)
    qa.step("Merged into release", expect=[
        ("release has the commit", lambda s: "For the release" in qa.git(repo, "log", "--format=%s", "-3", "release")),
        ("main doesn't", lambda s: "For the release" not in qa.git(repo, "log", "--format=%s", "-3", "main"))])


@journey("A worktree switched to another branch")
def switched_branch(qa, repo):
    """A task whose agent made branches in its worktree, committed there
    and pushed, says which branch the work is on, and shows the pull
    request from that branch, its checks and its status, though P and m
    act on the task's branch. x offers to discard the task, keeping that
    branch, rather than to merge it with m, which refuses; once its pull
    request merged, x asks first whether to delete that branch too."""
    origin(qa, repo)
    # Its own names: a journey taken again in the same repository.
    feat = "feat-" + uuid.uuid4().hex[:4]
    name = new_task(qa, "ask sh -c \"git switch -q -c integ-%s && git switch -q -c %s"
                        " && printf 'x\\n' > FEAT.md && git add FEAT.md && git commit -qm 'On feat'"
                        " && git push -q origin %s\"" % (feat, feat, feat))
    answer_yes(qa, name)
    qa.wait("the branch", lambda s: "▲ On " + feat in panel_text(qa, s))
    qa.step("On another branch", expect=[
        ("the panel says so first, under the task's name",
         lambda s: re.match(r"[^\n]*\n[^\n]*\n▲ On %s, not the task's branch roost/[^ ]*, so the changes\s+below"
                            r"\s+are\s+%s's\." % (feat, feat), panel_text(qa, s))),
        ("then how to finish it",
         lambda s: ("x discards the task, keeping %s; to merge its work with m or P" % feat) in panel_text(qa, s)
         and "Its worktree is on" not in panel_text(qa, s)),
        ("its changes are that branch's, said once",
         lambda s: re.search(r"Committed\n\s*FEAT\.md", panel_text(qa, s))
         and panel_text(qa, s).count("▲") == 1),
        ("its row doesn't say merged", lambda s: not sidebar_row(qa, s, name).endswith("merged"))])
    # GitHub's word counts once asked half a minute after the agent's last
    # event, its push and the end of its turn, which come before this.
    settled = time.monotonic() + 31
    # Its agent opened a pull request from that branch, whose check failed.
    url = "https://github.com/qa/notes/pull/23"
    tip = qa.git(repo, "rev-parse", feat)
    failed = dict(__typename="CheckRun", name="test", status="COMPLETED", conclusion="FAILURE",
                  completedAt="2026-01-01T00:00:00Z")
    github(qa, list=[dict(number=23, url=url, headRefName=feat, state="OPEN", headRefOid=tip,
                          statusCheckRollup=[failed])],
           reviews={"23": dict(mergeable="MERGEABLE", reviewRequests=dict(nodes=[]),
                               reviewThreads=dict(totalCount=0, nodes=[]))})
    qa.keys("C-c r g")
    qa.wait("its pull request", lambda s: "#23" in panel_text(qa, s))
    qa.step("Its branch's pull request", expect=[
        ("the panel shows it, from that branch",
         lambda s: ("Pull request  from %s\n  #23  %s\n" % (feat, url)) in panel_text(qa, s)),
        ("and its checks", lambda s: "Checks\n  ✗ test failed\n" in panel_text(qa, s))])
    time.sleep(max(0, settled - time.monotonic()))
    qa.keys("C-c r g")
    qa.status(name, "ci failed")
    qa.step("Its check failed", expect=[
        ("the sidebar says ci failed", lambda s: sidebar_row(qa, s, name).endswith("ci failed")),
        ("the panel says e tells its agent, and not P, which acts on the task's branch",
         lambda s: ("A check failed on #23 from %s: e tells its agent\n" % feat) in panel_text(qa, s))])
    github(qa, list=[dict(number=23, url=url, headRefName=feat, state="MERGED", headRefOid=tip)])
    qa.keys("C-c r g")
    qa.wait("its merge", lambda s: "is merged" in panel_text(qa, s))
    qa.step("Its branch's pull request merged", expect=[
        ("the panel says x discards the task, and asks about that branch",
         lambda s: ("#23 from %s is merged: x discards the task, and asks whether to delete %s too\n"
                    % (feat, feat)) in panel_text(qa, s)),
        ("not m or P", lambda s: "to merge its work" not in panel_text(qa, s)),
        ("its row doesn't say merged, as the task's branch isn't",
         lambda s: not sidebar_row(qa, s, name).endswith("merged"))])
    qa.keys("C-c r x")
    qa.wait("the question", lambda s: s["prompt"])
    qa.step("Retiring asks whether to delete the merged branch", expect=[
        ("it names the branch and its pull request",
         lambda s: ("Its pull request #23 merged all of %s.  Delete %s too?" % (feat, feat)) in (s["prompt"] or ""))])
    qa.type("n")
    qa.wait("the next question", lambda s: "Discard the task" in (s["prompt"] or ""))
    qa.step("Retiring offers to discard it", expect=[
        ("it names the branch, and that discarding keeps it",
         lambda s: re.search(r"worktree is on %s, not its branch roost/.*Discard the task, keeping %s\?" % (feat, feat),
                             s["prompt"] or "")),
        ("not m, which refuses there", lambda s: "merges it" not in (s["prompt"] or ""))])
    qa.type("y")
    qa.wait("the next question", lambda s: "nothing in them would be lost" in (s["prompt"] or ""))
    qa.step("Discarding it loses nothing")
    qa.type("y")
    qa.wait("the task to go", lambda s: qa.task(s, name) is None, timeout=30)
    qa.step("Discarded, its branch kept", expect=[
        ("the branch has its commit", lambda s: qa.git(repo, "log", "--format=%s", "-1", feat) == "On feat"),
        ("the task's branch is gone", lambda s: not qa.git(repo, "branch", "--list", "roost/" + name + "-*"))])


@journey("A task merged elsewhere")
def merged(qa, repo):
    """A task whose commits reach its branch some other way says so, and x retires it."""
    name = new_task(qa, "ask sh -c \"touch LANDED.md && git add LANDED.md && git commit -qm 'Land me'\"")
    answer_yes(qa, name)
    qa.wait("its commit", lambda s: "Committed" in panel_text(qa, s))
    branch = qa.git(repo, "branch", "--list", "--format=%(refname:short)", "roost/%s-*" % name)
    # As when GitHub merged its pull request and main was pulled since.
    qa.git(repo, "merge", "-q", "--no-ff", "--no-edit", branch)
    qa.status(name, "merged")
    qa.step("Merged", expect=[
        ("its row in the sidebar says so",
         lambda s: sidebar_row(qa, s, name).endswith(" merged")),
        ("the panel says x retires it", lambda s: "Its work is merged; x retires it" in panel_text(qa, s)),
        ("and not to bring it up to date with main, which merged it",
         lambda s: "has moved on" not in panel_text(qa, s))])
    qa.keys("C-c r x")
    qa.wait("the question", lambda s: s["prompt"])
    qa.step("Retiring asks only whether to", expect=[
        ("it says nothing would be lost", lambda s: "nothing in them would be lost" in (s["prompt"] or ""))])
    qa.type("y")
    qa.wait("the task to go", lambda s: qa.task(s, name) is None, timeout=30)
    qa.step("Retired", expect=[
        ("its branch is gone", lambda s: not qa.git(repo, "branch", "--list", branch))])


@journey("A large change")
def large(qa, repo):
    """A task whose changes reach roost-large-change's sizes has a dim ± on
    its row, and its panel says how large they are and where; it waits for
    nothing more than another task would."""
    name = new_task(qa, "ask sh -c \"mkdir -p docs src test && seq 450 > src/long.txt"
                        " && echo a > docs/a.md && echo b > test/b.py\"")
    answer_yes(qa, name)
    # Its name gives way in the sidebar to the mark and what you haven't looked at.
    row = lambda s: sidebar_row(qa, s, name[:10])
    magit = qa.emacs.eval("(and (require 'magit nil t) t)") == "t"
    qa.wait("its size", lambda s: "In docs/, src/ and test/" in panel_text(qa, s))
    qa.step("Marked", expect=[
        ("the panel counts the lines of its new files", lambda s: "± 3 files +452 −0" in panel_text(qa, s)),
        ("its row in the sidebar has the mark", lambda s: "±" in row(s)),
        ("and no status, once seen, but, with Magit, that you haven't looked at it where its whole name "
         "leaves room",
         lambda s: (qa.task(s, name) or {}).get("status") == "idle"
         and row(s).endswith(("± not looked at", "±") if magit else "±"))])
    qa.keys("C-c r S")
    qa.wait("the dashboard", lambda s: (qa.window(s, "roost-dashboard-mode") or {}).get("selected"))
    # Its row may be below the window's end, after the other journeys' tasks.
    qa.emacs.eval("(qa-goto-row %s)" % lisp(name))
    qa.settle()
    qa.step("The dashboard marks it too", expect=[
        ("its row has the mark", lambda s: any(name[:12] in line and "±" in line for line in
                                               qa.window(s, "roost-dashboard-mode")["text"].splitlines()))])


def github(qa, **canned):
    """Have the fake GitHub say CANNED: list.json and reviews.json, as JSON."""
    for name, value in canned.items():
        (qa.github / (name + ".json")).write_text(json.dumps(value))


def sidebar_rows(screen):
    """The sidebar's rows as drawn, those scrolled out of sight too: a
    whole run starts more tasks than its window has lines for."""
    return screen.get("sidebar-rows") or ""


def sidebar_row(qa, screen, name):
    """NAME's row in the sidebar, as drawn, or "". The name may be cut
    short there, with a …, to leave room for its status: of the rows
    whose name NAME starts with, the one that shows most of it. Without
    the button that ends it, ⋯ or …, which a space sets apart from a
    name cut short."""
    best, shown = "", 0
    for line in sidebar_rows(screen).splitlines():
        row = re.sub(r"\s+(?:⋯+|…)$", "", line.strip())
        if row.startswith(name):
            return row
        cut = re.match(r"(.+?)…", row)
        if cut and name.startswith(cut.group(1)) and len(cut.group(1)) > shown:
            best, shown = row, len(cut.group(1))
    return best


def cut_name(name, row, end):
    """Whether ROW is NAME, cut short or not, then END, a regexp."""
    match = re.fullmatch(r"(.+?)…?" + end, row)
    return bool(match and name.startswith(match.group(1)))


def origin(qa, repo):
    """Give REPO a remote, origin, to push to, as GitHub."""
    path = qa.work / "origin.git"
    if not path.exists():
        qa.git(qa.work, "init", "-q", "--bare", "-b", "main", str(path))
        qa.git(repo, "remote", "add", "origin", str(path))


@journey("A pull request that waits on you")
def pull_request(qa, repo):
    """Once its agent is done, a pull request whose checks and review are
    done waits on you, and its status says why: to merge, ci failed or
    comments. While GitHub is still at work, the panel says on what. The
    panel names the checks and lists the open review threads, a click on
    one visiting its line; without a pull request, beside the terminal,
    it leaves checks out."""
    origin(qa, repo)
    # Named apart from the tasks of other journeys, which `new_task' needs.
    name = new_task(qa, "ask printf 'Due dates\\n' > DUE.md && git add DUE.md && git commit -qm 'Add due dates'")
    answer_yes(qa, name)
    # GitHub's word counts once asked half a minute after the agent's last event.
    settled = time.monotonic() + 31
    qa.wait("its commit", lambda s: "Committed" in panel_text(qa, s))
    qa.step("No pull request yet", expect=[
        ("beside its terminal, the panel leaves checks out, for the reply the terminal shows",
         lambda s: "Committed" in panel_text(qa, s) and "No CI results" not in panel_text(qa, s))])
    qa.keys("C-c r P")
    qa.wait("the pull request's draft", lambda s: (qa.window(s, "roost-pr-mode") or {}).get("selected"))
    # By its button, where C-u C-c C-c makes a draft too.
    qa.click_in("header", " Create draft ")
    qa.wait("its pull request", lambda s: "#21" in panel_text(qa, s))
    qa.step("Create draft makes a draft pull request", expect=[
        ("gh is asked for a draft", lambda s: any(
            line.startswith('["pr", "create"') and '"--draft"' in line
            for line in (qa.github / "log").read_text().splitlines()))])
    branch = qa.git(repo, "branch", "--list", "--format=%(refname:short)", "roost/%s-*" % name)
    tip = qa.git(repo, "rev-parse", branch)
    url = "https://github.com/qa/notes/pull/21"
    copilot = dict(requestedReviewer=dict(login="copilot-pull-request-reviewer"))
    long_ago = "2026-01-01T00:00:00Z"

    def says(checks, requested=(), threads=()):
        github(qa, list=[dict(number=21, url=url, state="OPEN", headRefOid=tip, statusCheckRollup=checks)],
               reviews={"21": dict(mergeable="MERGEABLE", reviewRequests=dict(nodes=list(requested)),
                                   reviewThreads=dict(totalCount=len(threads), nodes=list(threads)))})
        qa.keys("C-c r g")

    time.sleep(max(0, settled - time.monotonic()))
    says([dict(__typename="CheckRun", name="test", status="IN_PROGRESS", conclusion="")], [copilot])
    qa.wait("what it waits for", lambda s: "#21 waits for" in panel_text(qa, s))
    qa.step("GitHub at work", expect=[
        ("the panel says it waits for its check and Copilot's review",
         lambda s: "#21 waits for 1 check and Copilot's review" in panel_text(qa, s)),
        ("and that a review is asked of Copilot", lambda s: "review requested from Copilot" in panel_text(qa, s)),
        ("its checks name the one pending", lambda s: "Checks\n  … 1 pending: test\n" in panel_text(qa, s)),
        ("the sidebar has no status for it",
         lambda s: not sidebar_row(qa, s, name).endswith(("to merge", "ci failed", "comments", "ready")))])
    passed = dict(__typename="CheckRun", name="test", status="COMPLETED", conclusion="SUCCESS",
                  completedAt=long_ago)
    says([passed])
    qa.status(name, "to merge")
    qa.step("Your turn to merge", expect=[
        ("the sidebar says to merge", lambda s: sidebar_row(qa, s, name).endswith("to merge")),
        ("the panel says P opens it", lambda s: "#21 passed its checks and review: P opens it to merge"
         in panel_text(qa, s)),
        ("its checks count the one passed", lambda s: "Checks\n  ✓ 1 passed\n" in panel_text(qa, s))])
    # n finds it, among whatever else waits.
    qa.keys("C-c r S")
    qa.wait("the dashboard", lambda s: (qa.window(s, "roost-dashboard-mode") or {}).get("selected"))

    def opened(screen):
        return (screen.get("task") or {}).get("name") == name and selected_terminal(screen)

    # An agent asking for permission comes first, so n goes back to it
    # between each of the others.
    for _ in range(2 * int(qa.emacs.eval("(seq-count #'roost--waiting-p (roost-tasks))"))):
        qa.keys("C-c r n")
        if opened(qa.until(opened, 5)):
            break
    qa.step("n goes to it", expect=[("its terminal", opened)])
    says([passed, dict(__typename="CheckRun", name="lint", status="COMPLETED", conclusion="FAILURE",
                       completedAt=long_ago)])
    qa.status(name, "ci failed")
    qa.step("A check failed", expect=[
        ("the sidebar says ci failed", lambda s: sidebar_row(qa, s, name).endswith("ci failed")),
        ("the panel says e tells its agent",
         lambda s: "A check failed on #21: e tells its agent, P opens it" in panel_text(qa, s)),
        ("and names the check", lambda s: "Checks\n  ✗ lint failed\n  ✓ 1 passed\n" in panel_text(qa, s))])
    thread = dict(isResolved=False, path="DUE.md", line=1, diffSide="RIGHT",
                  comments=dict(nodes=[dict(createdAt=long_ago)]),
                  opening=dict(nodes=[dict(author=dict(login="copilot-pull-request-reviewer"),
                                           bodyText="Say which dates are due, and by when.")]))
    outdated = dict(thread, line=None, isOutdated=True,
                    opening=dict(nodes=[dict(author=dict(login="qa"), bodyText="Is this file needed?")]))
    says([passed], threads=[thread, dict(thread, isResolved=True), outdated])
    qa.status(name, "comments")
    qa.step("Review threads open", expect=[
        ("the sidebar says comments", lambda s: sidebar_row(qa, s, name).endswith("comments")),
        ("the panel counts the unresolved ones",
         lambda s: "#21 has 2 unresolved review threads: e tells its agent to answer them" in panel_text(qa, s)),
        ("and lists them with file, line and who started them",
         lambda s: ("Open review threads\n  DUE.md  qa · outdated\n    Is this file needed?\n"
                    "  DUE.md:1  Copilot\n    Say which dates are due, and by when.\n") in panel_text(qa, s))])
    worktree = qa.emacs.eval("(roost--field (seq-find (lambda (task) (equal (roost--field task 'name) %s))"
                             " (roost-tasks)) 'worktree)" % lisp(name)).strip('"')
    qa.click("DUE.md:1")
    qa.wait("the file", lambda s: (qa.window(s, "fundamental-mode") or qa.window(s, "text-mode")
                                   or qa.window(s, "markdown-mode") or {}).get("selected"))
    in_file = "(with-current-buffer (window-buffer (selected-window)) %s)"
    qa.step("A click on a thread visits its line", expect=[
        ("the task's own file", lambda s: Path(json.loads(qa.emacs.eval(in_file % "(file-local-name buffer-file-name)")))
         .resolve() == (Path(worktree) / "DUE.md").resolve()),
        ("at the line", lambda s: qa.emacs.eval(in_file % "(line-number-at-pos (window-point))") == "1"),
        ("in a window of its own, the terminal and panel still there",
         lambda s: terminals(s) and panel_text(qa, s))])
    qa.keys("C-x 4 0")
    github(qa, list=[dict(number=21, url=url, state="MERGED", headRefOid=tip)])
    qa.keys("C-c r g")
    qa.status(name, "merged")
    qa.step("Merged on GitHub", expect=[
        ("the sidebar says merged", lambda s: sidebar_row(qa, s, name).endswith("merged"))])


@journey("A pull request left to its agent")
def left_pull_request(qa, repo):
    """L leaves a task's pull request to its agent. When a check then
    fails on it, and you are elsewhere, Roost tells the agent itself, in one
    line of its own, rather than say the task waits on you; the panel says
    whose the pull request is and what the agent was told."""
    origin(qa, repo)
    name = new_task(qa, "ask printf 'Paid\\n' > PAID.md && git add PAID.md && git commit -qm 'Add what is paid'")
    answer_yes(qa, name)
    settled = time.monotonic() + 31
    qa.wait("its commit", lambda s: "Committed" in panel_text(qa, s))
    qa.keys("C-c r P")
    qa.wait("the pull request's draft", lambda s: (qa.window(s, "roost-pr-mode") or {}).get("selected"))
    qa.click_in("header", " Create draft ")
    qa.wait("its pull request", lambda s: "#21" in panel_text(qa, s))
    task = "(seq-find (lambda (task) (equal (roost--field task 'name) %s)) (roost-tasks))" % lisp(name)
    qa.keys("C-c r L")
    qa.wait("it is left", lambda s: qa.emacs.eval("(roost--left-p %s)" % task) == "t")
    qa.step("L leaves its pull request to its agent", expect=[
        ("its record says so", lambda s: qa.emacs.eval("(roost--left-p %s)" % task) == "t"),
        ("and its details, with the key that takes it back",
         lambda s: "left to its agent" in qa.emacs.eval("(roost--left-detail %s)" % task))])
    branch = qa.git(repo, "branch", "--list", "--format=%(refname:short)", "roost/%s-*" % name)
    tip = qa.git(repo, "rev-parse", branch)
    # Elsewhere: Roost types nothing into a terminal you are at.
    qa.keys("C-c r S")
    qa.wait("the dashboard", lambda s: (qa.window(s, "roost-dashboard-mode") or {}).get("selected"))
    time.sleep(max(0, settled - time.monotonic()))
    failed = dict(__typename="CheckRun", name="lint", status="COMPLETED", conclusion="FAILURE",
                  completedAt="2026-01-01T00:00:00Z")
    github(qa, list=[dict(number=21, url="https://github.com/qa/notes/pull/21", state="OPEN", headRefOid=tip,
                          statusCheckRollup=[failed])],
           reviews={"21": dict(mergeable="MERGEABLE", reviewRequests=dict(nodes=[]),
                               reviewThreads=dict(totalCount=0, nodes=[]))})
    qa.keys("g")
    said = "(alist-get 'said (car (last (append (roost--field %s 'prTold) nil))))" % task
    qa.wait("Roost to tell its agent", lambda s: "A check failed" in qa.emacs.eval(said), 60)
    pane = qa.emacs.eval("(roost--field %s 'paneId)" % task).strip('"')
    qa.step("A check fails, and Roost tells its agent", expect=[
        ("in one line of its own", lambda s: json.loads(qa.emacs.eval(said)) == "Roost: A check failed on #21. Fix it."),
        ("which its agent's terminal got",
         lambda s: any("Roost: A check failed on #21. Fix it." in line
                       for line in qa.tmux("capture-pane", "-p", "-J", "-S", "-200", "-t", pane))),
        ("and its record says it was told once",
         lambda s: qa.emacs.eval("(length (roost--field %s 'prTold))" % task) == "1"),
        ("the task doesn't say it waits on you",
         lambda s: not sidebar_row(qa, s, name).endswith(("ci failed", "comments"))),
        ("its details say what it was told",
         lambda s: "told at" in qa.emacs.eval("(roost--left-detail %s)" % task))])
    # By name: from the dashboard, L acts on the row at point.
    qa.emacs.eval("(progn (roost-leave-pull-request %s) nil)" % task)
    qa.wait("it is yours", lambda s: qa.emacs.eval("(roost--left-p %s)" % task) == "nil")
    qa.step("L again takes it back", expect=[
        ("its details say it waits on you",
         lambda s: "waits on you" in qa.emacs.eval("(roost--left-detail %s)" % task))])


@journey("A merge request on GitLab")
def merge_request(qa, repo):
    """With the project's origin on GitLab, P opens a merge request, !4,
    and the task says when it waits on you as for GitHub: a job that
    failed, by name, then merged on GitLab."""
    origin(qa, repo)
    pushed_to = qa.git(repo, "remote", "get-url", "origin")
    qa.git(repo, "remote", "set-url", "origin", "https://gitlab.qa.invalid/qa/notes.git")
    qa.git(repo, "config", "remote.origin.pushurl", pushed_to)
    try:
        name = new_task(qa, "ask printf 'Owners\\n' > OWNERS.md && git add OWNERS.md && git commit -qm 'Add owners'")
        answer_yes(qa, name)
        # GitLab's word counts once asked half a minute after the agent's last event.
        settled = time.monotonic() + 31
        qa.wait("its commit", lambda s: "Committed" in panel_text(qa, s))
        qa.keys("C-c r P")
        qa.wait("the pull request's draft", lambda s: (qa.window(s, "roost-pr-mode") or {}).get("selected"))
        qa.keys("C-c C-c")
        qa.wait("its merge request", lambda s: "!4" in panel_text(qa, s))
        branch = qa.git(repo, "branch", "--list", "--format=%(refname:short)", "roost/%s-*" % name)
        tip = qa.git(repo, "rev-parse", branch)
        long_ago = "2026-01-01T00:00:00Z"

        def says(state, jobs):
            job = lambda name, status: dict(name=name, status=status, allowFailure=False, finishedAt=long_ago,
                                            stage=dict(name="test"))
            (qa.gitlab / "list.json").write_text(json.dumps([dict(
                iid="4", webUrl="https://gitlab.qa.invalid/qa/notes/-/merge_requests/4", state=state,
                diffHeadSha=tip, sourceBranch=branch, targetBranch="main", conflicts=False,
                detailedMergeStatus="MERGEABLE", approvalsLeft=0, approvedBy=dict(nodes=[]), reviewers=dict(nodes=[]),
                resolvableDiscussionsCount=0, resolvedDiscussionsCount=0,
                discussions=dict(pageInfo=dict(hasPreviousPage=False), nodes=[]),
                headPipeline=dict(jobs=dict(nodes=[job(*named) for named in jobs])))]))
            qa.keys("C-c r g")

        time.sleep(max(0, settled - time.monotonic()))
        says("opened", [("unit", "FAILED"), ("lint", "SUCCESS")])
        qa.status(name, "ci failed")
        qa.step("A job failed", expect=[
            ("the sidebar says ci failed", lambda s: sidebar_row(qa, s, name).endswith("ci failed")),
            ("the panel says so of !4",
             lambda s: "A check failed on !4: e tells its agent, P opens it" in panel_text(qa, s)),
            ("and names the job", lambda s: "Checks\n  ✗ unit failed\n  ✓ 1 passed\n" in panel_text(qa, s))])
        says("merged", [("unit", "SUCCESS"), ("lint", "SUCCESS")])
        qa.status(name, "merged")
        qa.step("Merged on GitLab", expect=[
            ("the sidebar says merged", lambda s: sidebar_row(qa, s, name).endswith("merged")),
            ("the panel says where", lambda s: "Merged on GitLab" in panel_text(qa, s))])
    finally:
        qa.git(repo, "remote", "set-url", "origin", pushed_to)
        qa.git(repo, "config", "--unset", "remote.origin.pushurl")


@journey("An agent that exits")
def exits(qa, repo):
    """An agent that exits on its own shows as such, and s resumes its conversation."""
    name = start_task(qa, "Leave when asked")
    open_task(qa, name)
    qa.type("exit\r")
    qa.status(name, "exited")
    qa.wait("its panel to say so", lambda s: "resumes its conversation" in panel_text(qa, s), timeout=10)
    qa.step("Exited", expect=[
        ("the panel says s resumes it", lambda s: "resumes its conversation" in panel_text(qa, s)),
        ("its last output still shows", lambda s: any("PROMPT Leave when asked" in w["text"] for w in terminals(s)))])
    qa.click_text(name, "roost-task-info-mode")
    qa.keys("s")
    qa.status(name, "ready", "idle")
    qa.step("Resumed", expect=[
        ("its terminal", lambda s: (s.get("task") or {}).get("name") == name and selected_terminal(s))])


@journey("Copy what .worktreeinclude lists")
def include(qa, repo):
    """A new task's worktree gets the ignored files the project's
    .worktreeinclude lists, such as .env. One it can't copy stops the task
    before its agent starts and says why, and s copies it then."""
    exclude = repo / ".git" / "info" / "exclude"
    before = exclude.read_text() if exclude.exists() else ""
    key = repo / "key.pem"
    try:
        exclude.write_text(before + ".env\n*.pem\n.worktreeinclude\n")
        (repo / ".worktreeinclude").write_text(".env\n*.pem\n")
        (repo / ".env").write_text("SECRET=qa\n")
        name = start_task(qa, "Read the settings")
        env = Path(task_worktree(qa, name)) / ".env"
        qa.step("The worktree has what .worktreeinclude lists", expect=[
            ("its .env", lambda s: env.is_file() and env.read_text() == "SECRET=qa\n")])
        key.write_text("KEY\n")
        key.chmod(0)
        stopped = new_task(qa, "Sign the build")
        qa.status(stopped, "failed")
        open_task(qa, stopped)
        qa.wait("its panel to say why", lambda s: "key.pem (Permission denied)" in panel_text(qa, s), timeout=10)
        qa.step("A file it can't copy stops the task", expect=[
            ("the panel says which", lambda s: "key.pem (Permission denied)" in panel_text(qa, s)),
            ("so does its terminal", lambda s: any("key.pem (Permission denied)" in w["text"]
                                                   for w in terminals(s)))])
        key.chmod(0o600)
        qa.click_text(stopped, "roost-task-info-mode")
        qa.keys("s")
        qa.status(stopped, "ready", "idle")
        copied = Path(task_worktree(qa, stopped)) / "key.pem"
        qa.step("Resumed, it has the file", expect=[
            ("its key.pem", lambda s: copied.is_file()),
            ("its terminal", lambda s: (s.get("task") or {}).get("name") == stopped and selected_terminal(s))])
    finally:
        exclude.write_text(before)
        for path in (repo / ".worktreeinclude", repo / ".env", key):
            path.unlink(missing_ok=True)


@journey("A task slower to make than Emacs waits")
def slow_create(qa, repo):
    """Making a task takes longer than Emacs waits, as a slow hook of the
    repository's can. (A slow checkout, as of gigabytes of Git LFS files,
    runs in the task's terminal, after the reply.) The draft says no reply
    came and keeps what you wrote. Stopped there, as Emacs stops it here
    and fake_ssh.py's far end, nothing half-made is left, and C-c C-c asks
    again, with one task made. (A host over SSH goes on and makes it,
    which the draft then opens: roost-test.el and test_remote.py check
    that.)"""
    hooks = qa.work / "slow-hooks"
    hooks.mkdir(exist_ok=True)
    # Run as the helper makes the task's branch, however it makes the worktree.
    hook = hooks / "reference-transaction"
    hook.write_text("#!/bin/sh\n[ \"$1\" = committed ] && sleep 8\nexit 0\n")
    hook.chmod(0o755)
    before = {t["name"] for t in qa.screen()["tasks"]}
    branches = lambda: set(qa.git(repo, "for-each-ref", "--format=%(refname)", "refs/heads/").split())
    # Not those made ahead, which a task cut short as it took one gives up.
    worktrees = lambda: sum(1 for line in qa.git(repo, "worktree", "list", "--porcelain").splitlines()
                            if line.startswith("worktree ") and "/ready/" not in line)
    known = branches(), worktrees()
    qa.git(repo, "config", "core.hooksPath", str(hooks))
    qa.emacs.eval("(progn (setq roost-request-timeout 3 roost--create-seconds 0) t)")
    try:
        qa.keys("C-c r c")
        qa.type("Make the slow one")
        qa.keys("C-c C-c")
        draft = lambda s: qa.window(s, "roost-compose-mode") or {}
        qa.wait("word that no reply came", lambda s: draft(s).get("header", "").startswith(" No reply from"))
        qa.step("No reply in time", expect=[
            ("the draft says so, its buttons beside it to ask again or give up",
             lambda s: draft(s)["header"].rstrip().endswith("Create")),
            ("and, in full on hover, that the task opens if it was made",
             lambda s: "the task opens here if it was made · C-c C-c asks again" in qa.emacs.eval(
                 "(with-current-buffer roost--compose-buffer"
                 " (or (get-text-property 1 'help-echo (format-mode-line header-line-format)) roost--draft-note))")),
            ("it keeps what you wrote", lambda s: "Make the slow one" in draft(s).get("text", ""))])
        qa.emacs.eval("(progn (setq roost-request-timeout 60 roost--create-seconds 600) t)")
        qa.wait("the half-made worktree to go", lambda s: (branches(), worktrees()) == known, timeout=30)
        qa.step("Nothing half-made is left", expect=[
            ("no branch or worktree for it", lambda s: (branches(), worktrees()) == known)])
        hook.write_text("#!/bin/sh\n")
        qa.keys("C-c C-c")
        qa.wait("the task", lambda s: {t["name"] for t in s["tasks"]} - before, timeout=30)
        made = lambda s: {t["name"] for t in s["tasks"]} - before
        qa.wait("its terminal", lambda s: (s.get("task") or {}).get("name") in made(s) and selected_terminal(s))
        qa.step("The task opens", expect=[
            ("one task made", lambda s: len(made(s)) == 1),
            ("its terminal", lambda s: (s.get("task") or {}).get("name") in made(s) and selected_terminal(s)),
            ("the draft gone", lambda s: not qa.window(s, "roost-compose-mode"))])
    finally:
        qa.emacs.eval("(progn (setq roost-request-timeout 60 roost--create-seconds 600) t)")
        qa.git(repo, "config", "--unset", "core.hooksPath")


@journey("A host Roost can't reach")
def unreachable(qa, repo):
    """A host that doesn't answer is named, in the sidebar and the dashboard, within their windows."""
    qa.emacs.eval("(progn (setq roost-hosts '(%s \"qa-unreachable.invalid\")) (roost-refresh) t)" % qa.hosts)
    try:
        qa.wait("the host to be named", lambda s: "unreachab" in sidebar_rows(s), timeout=30)
        qa.step("The sidebar names it")
        qa.keys("C-c r S")
        qa.wait("the dashboard", lambda s: (qa.window(s, "roost-dashboard-mode") or {}).get("selected"))
        # To its top, where hosts are named, past the other journeys' tasks.
        qa.keys("M-<")
        qa.step("So does the dashboard", expect=[
            ("with why", lambda s: "is unreachable" in qa.window(s, "roost-dashboard-mode")["text"])])
    finally:
        qa.emacs.eval("(progn (setq roost-hosts '(%s)) (clrhash roost--errors) (roost--redraw) t)" % qa.hosts)


@journey("Check the setup")
def doctor(qa, repo):
    """M-x roost-doctor checks what Roost needs here and on each host, and
    says how to fix what fails; g checks again, C-u g another host, and q
    puts it away."""
    # All of it, as you would scroll through it: the window may show less.
    report = lambda s: qa.window(s, "roost-doctor-mode") and qa.emacs.json(
        '(json-encode (with-current-buffer "*roost doctor*" (buffer-substring-no-properties (point-min) (point-max))))')
    done = lambda s: report(s) and "Checking…" not in report(s)
    qa.keys("M-x")
    qa.wait("the question", lambda s: s["prompt"])
    qa.type("roost-doctor\r")
    qa.wait("the checks", done, timeout=60)
    qa.step("Roost's setup", expect=[
        ("this Emacs's, then the host's", lambda s: re.search(r"Emacs\n(.*\n)+\n%s\n" % re.escape(qa.host_label),
                                                               report(s))),
        ("nothing Roost needs fails", lambda s: "✗" not in report(s)),
        ("it says what g does", lambda s: "g checks again · C-u g checks another host" in report(s)),
        ("it is selected", lambda s: qa.window(s, "roost-doctor-mode")["selected"])])
    first = report(qa.screen())
    qa.keys("g")
    qa.wait("the checks", done, timeout=60)
    qa.step("g checks again", expect=[("the same", lambda s: report(s) == first)])
    qa.keys("C-u g")
    qa.wait("which host", lambda s: (s["prompt"] or "").startswith("SSH host to check"))
    qa.type("qa-unreachable.invalid\r")
    qa.wait("its check", lambda s: done(s) and "qa-unreachable.invalid" in report(s), timeout=60)
    qa.step("C-u g checks a host it can't reach", expect=[
        ("only that host", lambda s: "\n%s\n" % qa.host_label not in report(s)),
        ("it says why", lambda s: re.search(r"✗ SSH and Python +.*Could not resolve hostname", report(s))),
        ("and how to fix it", lambda s: "Check the host name, or add it to ~/.ssh/config" in report(s))])
    qa.keys("q")
    qa.step("q puts it away", expect=[("it is gone", lambda s: not qa.window(s, "roost-doctor-mode"))])


def pager(screen):
    """The window of tmux-control's scrollback pager, or None."""
    return next((w for w in screen["windows"] if w["mode"] == "tmux-control-scrollback-mode"), None)


@journey("Scrollback through a long reply")
def scrollback(qa, repo):
    """Read back through an agent's long reply, colors, links and all, in
    tmux-control's pager, and return: Emacs must answer all the while."""
    # Within the 2000 lines of history tmux keeps by default.
    name = start_task(qa, "long 1500")
    open_task(qa, name)
    qa.keys("C-c C-e")
    qa.wait("the pager", lambda s: "LONG DONE" in (pager(s) or {}).get("text", ""))
    qa.step("Its history, in a pager", expect=[
        ("at the end of the reply", lambda s: "LONG 1500" in pager(s)["text"]),
        ("in place of the terminal", lambda s: pager(s)["selected"] and not terminals(s))])
    # The pager loads more as you near its top, until there is no more.
    for _ in range(20):
        text = (pager(qa.screen()) or {}).get("text", "")
        if "LONG 0001" in text:
            break
        qa.keys("M-<")
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and (pager(qa.screen()) or {}).get("text", "") == text:
            time.sleep(0.3)
        if (pager(qa.screen()) or {}).get("text", "") == text:
            break
    qa.step("The top of its history", expect=[
        ("the reply's first line", lambda s: "LONG 0001" in pager(s)["text"])])
    qa.keys("q")
    qa.wait("the terminal again", lambda s: selected_terminal(s))
    qa.step("Back to the live terminal", expect=[
        ("the pager gone", lambda s: not pager(s)),
        ("the reply's end on screen", lambda s: "LONG DONE" in selected_terminal(s)["text"])])


@journey("A busy fleet")
def fleet(qa, repo):
    """Agents print at once while you move between their terminals: each
    shows its own output, and Emacs keeps answering throughout."""
    labels = ("one", "two", "three", "four")
    # The label first: a task's name comes from the prompt's first words.
    # Long enough that the first still prints when the fourth is listed,
    # late in a whole run, where starting a task takes seconds.
    names = [new_task(qa, "stream %s 900 0.05" % label) for label in labels]
    for name in names:
        qa.status(name, "running")
    for label, name in zip(labels, names):
        open_task(qa, name)
        qa.wait(name + "'s output", lambda s: "STREAM %s" % label in (selected_terminal(s) or {}).get("text", ""))
        qa.step("%s while they all print" % name, streaming=True, expect=[
            ("its own output", lambda s: "STREAM %s" % label in selected_terminal(s)["text"]
             and not any("STREAM %s " % other in selected_terminal(s)["text"]
                         for other in labels if other != label))])
    for name in names:
        qa.status(name, "ready", "idle", timeout=90)
    for label, name in zip(labels, names):
        open_task(qa, name)
        qa.wait(name + "'s last line", lambda s: "STREAM %s DONE" % label in (selected_terminal(s) or {}).get("text", ""))
    qa.step("Each done, its terminal as tmux has it", expect=[
        ("the last one's end", lambda s: "STREAM %s DONE" % labels[-1] in selected_terminal(s)["text"])])


@journey("A terminal whose connection drops")
def dropped(qa, repo):
    """The connection to a task's tmux goes, as when the network does or a
    laptop sleeps: the terminal says so, and C-c C-r brings it back."""
    name = start_task(qa, "Hold the line")
    open_task(qa, name)
    # A terminal in use, not one still connecting.
    qa.wait("the agent's screen", lambda s: "PROMPT Hold the line" in (selected_terminal(s) or {}).get("text", ""))
    os.kill(int(qa.emacs.eval("(qa-terminal-pid)")), signal.SIGKILL)
    qa.wait("word of it", lambda s: "C-c C-r" in (s["echo"] or ""))
    qa.step("The connection gone", expect=[
        ("the echo area says how to reconnect", lambda s: "C-c C-r reconnects" in (s["echo"] or ""))])
    qa.keys("C-c C-r")
    qa.wait("the agent's screen again",
            lambda s: "PROMPT Hold the line" in (selected_terminal(s) or {}).get("text", ""))
    qa.step("Reconnected", expect=[
        ("the agent's screen", lambda s: "FAKE_CLAUDE_READY" in selected_terminal(s)["text"])])
    qa.type("After the drop\r")
    qa.wait("its reply", lambda s: "PROMPT After the drop" in (selected_terminal(s) or {}).get("text", ""))
    qa.step("It takes what you type", expect=[
        ("the agent replied", lambda s: "PROMPT After the drop" in selected_terminal(s)["text"])])


@journey("Resume the agents that crashed together")
def crashed(qa, repo):
    """The host's tmux server ends, as when the host restarts, and every
    agent on it crashes: s on one asks once, and resumes them all.  Last
    in a run: the other journeys' agents crash too, and resume with these."""
    # Names no other journey's tasks have: new_task finds a task by its new name.
    first = start_task(qa, "Weigh the notes")
    second = start_task(qa, "Rank the notes")
    open_task(qa, first)
    qa.tmux("kill-server")
    qa.status(first, "crashed")
    qa.status(second, "crashed")
    offers = "crashed on %s" % qa.host_label
    qa.wait("the panel to offer the others", lambda s: offers in panel_text(qa, s))
    qa.step("Their tmux server gone", expect=[
        ("the panel says s offers the others", lambda s: "resumes its conversation, and offers the" in panel_text(qa, s))])
    qa.click_text(first, "roost-task-info-mode")
    qa.keys("s")
    screen = qa.wait("the question", lambda s: s["prompt"])
    qa.step("s asks once for them all", expect=[
        ("it names the host", lambda s: (offers + " too?") in (s["prompt"] or ""))])
    counted = re.search(r"the (\d+) other agents", screen["prompt"] or "")
    others = int(counted[1]) if counted else 1
    qa.type("y")
    # One after another, the other journeys' too.
    timeout = 40 + 3 * others
    qa.wait("word they all resumed", lambda s: (s["echo"] or "").startswith("Resumed %d" % (others + 1)),
            timeout=timeout)
    qa.status(first, "ready", "idle")
    qa.status(second, "ready", "idle")
    sessions = qa.tmux("list-sessions", "-F", "#{session_name}")
    qa.step("All resumed", expect=[
        ("the echo area says so", lambda s: (s["echo"] or "").startswith(
            "Resumed %d agents on %s" % (others + 1, qa.host_label))),
        ("its terminal", lambda s: (s.get("task") or {}).get("name") == first and selected_terminal(s)),
        # Back at its prompt, as before it crashed: nothing new to see.
        ("one you didn't open doesn't wait on you", lambda s: (qa.task(s, second) or {}).get("waiting") is False),
        ("both agents run again", lambda s: all(
            any(session.endswith("-" + qa.task(s, name)["key"].split("/")[1][:6]) for session in sessions)
            for name in (first, second)))])


@journey("A conversation read as a page")
def read_conversation(qa, repo):
    """A task's conversation, read as a page in place of its terminal: a
    click on Read in its panel sets it, at the newest turn, where Read then
    reads Back, and a click on that takes you back; so does q. In a web
    view where this Emacs has one, else as Emacs's own HTML renderer sets it."""
    task = new_task(qa, "read the ledger report")
    qa.status(task, "ready", "idle")
    open_task(qa, task)
    name = "*%s: conversation*" % task
    reading = lambda s: next((w for w in s["windows"] if w["buffer"] == name), None)
    web = qa.emacs.eval("(and (roost--pages-p) t)") == "t"
    if qa.emacs.eval("(qa-click-text \"V Read\" \"roost-task-info-mode\")") != "t":
        raise Stuck("No V Read in the panel to click")
    qa.wait("the conversation", reading, timeout=30)
    qa.step("A click on Read sets the conversation where its terminal was", expect=[
        ("no terminal of the task shows", lambda s: not terminals(s)),
        ("it is the window you are in", lambda s: reading(s)["selected"]),
        ("the panel still shows beside it", lambda s: qa.window(s, "roost-task-info-mode")),
        ("the panel offers the way back", lambda s: "V Back" in qa.window(s, "roost-task-info-mode")["text"]),
        ("what you sent reads in it" if not web else "a web view draws it",
         lambda s: ("read the ledger report" in reading(s)["text"]) if not web
         else qa.emacs.eval("(with-current-buffer %s (and (roost--page-view) t))" % lisp(name)) == "t")])
    if qa.emacs.eval("(qa-click-text \"V Back\" \"roost-task-info-mode\")") != "t":
        raise Stuck("No V Back in the panel to click")
    qa.wait("the terminal again", lambda s: terminals(s) and not reading(s))
    qa.step("A click on Back brings the agent's terminal back", expect=[
        ("the terminal is where the page was", lambda s: terminals(s)),
        ("the panel offers to read it again", lambda s: "V Read" in qa.window(s, "roost-task-info-mode")["text"])])
    qa.emacs.eval("(qa-click-text \"V Read\" \"roost-task-info-mode\")")
    qa.wait("the conversation again", reading, timeout=30)
    qa.keys("q")
    qa.wait("the terminal once more", lambda s: selected_terminal(s) is not None and not reading(s))
    qa.step("q there goes back too", expect=[
        ("you are in the terminal", lambda s: selected_terminal(s) is not None)])


@journey("A page an agent shows")
def show_page(qa, repo):
    """An agent shows a page it wrote, which opens beside its terminal as
    an image does. What its button asks to send comes to a draft, which
    sends nothing. Asked for again it is left as you have it; an image
    takes its place."""
    if qa.emacs.eval("(and (roost--pages-p) t)") != "t":
        qa.notes.add("This Emacs has no web view (xwidgets), so the page journey was not taken")
        return
    qa.emacs.eval("(setq roost-agent-offers t roost-agent-pages t)")
    task = new_task(qa, "page seat plan")
    qa.status(task, "ready", "idle")
    open_task(qa, task)
    name = "*roost image: %s*" % task
    page = lambda s: next((w for w in s["windows"] if w["mode"] == "roost-shown-page-mode"), None)
    view = "(with-current-buffer %s (roost--page-view))" % lisp(name)
    qa.wait("the page", page, timeout=30)
    qa.step("The agent shows a page, which opens beside its terminal", expect=[
        ("the page has a window of its own", lambda s: page(s)["buffer"] == name),
        ("a web view draws it", lambda s: qa.emacs.eval("(and %s t)" % view) == "t"),
        ("you stay in the terminal", lambda s: selected_terminal(s) is not None),
        ("the agent says it showed it", lambda s: "SHOWED Shown." in selected_terminal(s)["text"]),
        ("the panel names it", lambda s: "Page   seat plan" in qa.window(s, "roost-task-info-mode")["text"]),
        ("no draft is open", lambda s: not qa.window(s, "roost-send-mode"))])

    # Its button, which the page presses itself once its width changes.
    time.sleep(3)
    width = int(qa.emacs.eval("(frame-width)"))
    draft = lambda s: qa.window(s, "roost-send-mode") or {}
    for narrower in (8, 0, 8, 0):
        qa.emacs.eval("(progn (set-frame-width nil %d) t)" % (width - narrower))
        qa.settle(1.2)
        if "Explain the seat plan" in draft(qa.screen()).get("text", ""):
            break
    qa.emacs.eval("(progn (set-frame-width nil %d) t)" % width)
    qa.wait("the draft", lambda s: "Explain the seat plan" in draft(s).get("text", ""), timeout=20)
    qa.step("The page's button asks, and its words come to a draft", expect=[
        ("the draft is to this task", lambda s: draft(s)["buffer"] == "*roost send: %s*" % task),
        ("the page still shows, beside it", lambda s: page(s) and page(s)["buffer"] == name),
        ("nothing was sent", lambda s: not any("PROMPT Explain the seat plan" in w["text"] for w in terminals(s)))])
    qa.keys("C-c C-k")
    qa.wait("whether to discard it", lambda s: (s["prompt"] or "").startswith("Discard this prompt"))
    qa.type("y")
    qa.wait("the draft closed", lambda s: not qa.window(s, "roost-send-mode"))

    # Asked for again while it shows, it is the same view, as you left it.
    qa.emacs.eval("(progn (setq qa-page-view %s) t)" % view)
    if qa.emacs.eval("(qa-click-text \"seat plan\" \"roost-task-info-mode\")") != "t":
        raise Stuck("No seat plan in the panel to click")
    qa.settle(1.5)
    qa.step("Asked for again, the page is left as you have it", expect=[
        ("it is the same view", lambda s: qa.emacs.eval("(and (eq qa-page-view %s) t)" % view) == "t"),
        ("in one window", lambda s: len([w for w in s["windows"] if w["buffer"] == name]) == 1)])

    qa.emacs.eval("(quit-window nil (get-buffer-window %s))" % lisp(name))
    qa.wait("the page closed", lambda s: not page(s))
    if qa.emacs.eval("(qa-click-text \"seat plan\" \"roost-task-info-mode\")") != "t":
        raise Stuck("No seat plan in the panel to click")
    qa.settle()
    qa.wait("the page again", page, timeout=30)
    qa.step("Closed, the panel's line brings it back", expect=[
        ("the page shows again", lambda s: page(s)["buffer"] == name),
        ("the terminal is still on screen", lambda s: any(w.get("terminal") for w in s["windows"]))])

    # An image takes its place, in the same window, and its view goes.
    qa.keys("C-c r e")
    qa.wait("the prompt", lambda s: s["prompt"])
    qa.type("show ../chart.png\r")
    image = lambda s: next((w for w in s["windows"] if w["mode"] == "image-mode"), None)
    qa.wait("the image", image, timeout=30)
    qa.step("An image the agent shows next takes the page's place", expect=[
        ("the image is in the page's buffer", lambda s: image(s)["buffer"] == name),
        ("no page shows", lambda s: not page(s)),
        ("its web view is gone", lambda s: qa.emacs.eval("(and %s t)" % view) != "t"),
        ("the panel names the image", lambda s: "Image  chart.png" in qa.window(s, "roost-task-info-mode")["text"])])


# Journeys that press tmux-control's own commands, which ghostel-tmux has
# under other keys or not at all: a whole run takes them only with
# --backend tmux-control.
TMUX_CONTROL_ONLY = {"panes", "window_buffers", "reconnect_away", "scrollback", "dropped"}

@journey("A page as its agent writes it")
def page_as_written(qa, repo):
    """What a task on this machine has written of a page shows as it
    grows. Only Pi says what there is of a tool call's input before it is
    whole, through Roost's extension in it, so here the files that
    extension and the helper keep are written by hand, as they write them.
    The page opens beside the terminal with the first of it and takes more
    as it comes; the page the agent then shows whole, being that one,
    leaves the view as it is."""
    if qa.host:
        qa.notes.add("A page shows as it is written only for a task on this machine, so that journey was not taken")
        return
    if qa.emacs.eval("(and (roost--pages-p) t)") != "t":
        qa.notes.add("This Emacs has no web view (xwidgets), so the journey of a page being written was not taken")
        return
    qa.emacs.eval("(setq roost-agent-offers t roost-agent-pages t)")
    task = start_task(qa, "Draw the seat plan")
    open_task(qa, task)
    ident = json.loads(qa.emacs.eval(
        "(let (id) (maphash (lambda (_ task) (when (equal (alist-get 'name task) %s)"
        " (setq id (alist-get 'id task)))) roost--tasks) id)" % lisp(task)))
    # Emacs watches the folder from its next poll, once pages are on.
    deadline = time.monotonic() + 20
    while qa.emacs.eval("(and roost--live-watch t)") != "t":
        if time.monotonic() > deadline:
            raise Stuck("Emacs never watched for pages being written")
        time.sleep(0.5)
    spec = importlib.util.spec_from_file_location("roost_remote_for_qa", CHECKOUT / "scripts" / "roost_remote.py")
    helper = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(helper)
    live = qa.work / "state" / "live"
    (live / "page.html").write_text(helper.live_page())

    def written(code, whole=False):
        part = live / (ident + ".json.part")
        part.write_text(json.dumps(dict(id="call_qa", title="seat plan", code=code, whole=whole)))
        part.replace(live / (ident + ".json"))
    # The page test/fake_claude.py shows for "page seat plan", to the letter:
    # the one its host sends whole is then the one already on screen.
    code = ('<button id="go" onclick="sendPrompt(\'Explain the seat plan\')">Explain the seat plan</button>'
            '<input type="range" id="level" min="1" max="9" value="1">'
            '<script>var born = Date.now(), pressed = false;'
            'addEventListener("resize", function () {'
            ' if (!pressed && Date.now() - born > 2500) {'
            ' pressed = true; document.getElementById("go").click(); } });</script>')
    name = "*roost image: %s*" % task
    page = lambda s: next((w for w in s["windows"] if w["mode"] == "roost-shown-page-mode"), None)
    view = "(with-current-buffer %s (roost--page-view))" % lisp(name)
    so_far = lambda: qa.emacs.json(
        "(json-encode (let ((live (buffer-local-value 'roost--shown-live (get-buffer %s))))"
        " (and live (vector (length (nth 1 live)) (if (nth 2 live) t :json-false)))))" % lisp(name))

    written(code[:40])
    qa.wait("the page", page, timeout=30)
    qa.step("The first of a page its agent is writing opens beside its terminal", expect=[
        ("the page has a window of its own", lambda s: page(s)["buffer"] == name),
        ("a web view draws it", lambda s: qa.emacs.eval("(and %s t)" % view) == "t"),
        ("it holds what is written so far", lambda s: so_far() == [40, False]),
        ("you stay in the terminal", lambda s: selected_terminal(s) is not None),
        ("the agent has shown nothing yet", lambda s: "Page   seat plan" not in qa.window(s, "roost-task-info-mode")["text"])])

    qa.emacs.eval("(progn (setq qa-page-view %s) t)" % view)
    middle = code.index("<script>")
    written(code[:middle])
    deadline = time.monotonic() + 15
    while so_far() != [middle, False]:
        if time.monotonic() > deadline:
            raise Stuck("The page never took more of what was written")
        time.sleep(0.2)
    qa.settle(1)
    qa.step("More of it comes to the same page", expect=[
        ("it is the same view", lambda s: qa.emacs.eval("(and (eq qa-page-view %s) t)" % view) == "t"),
        ("in one window", lambda s: len([w for w in s["windows"] if w["buffer"] == name]) == 1)])

    written(code, whole=True)
    deadline = time.monotonic() + 15
    while so_far() != [len(code), True]:
        if time.monotonic() > deadline:
            raise Stuck("The page never took the whole of what was written")
        time.sleep(0.2)
    # The call, whole, reaches the helper: the agent shows that page.
    qa.keys("C-c r e")
    qa.wait("the prompt", lambda s: s["prompt"])
    qa.type("page seat plan\r")
    qa.wait("the panel to name the page", lambda s: "Page   seat plan" in qa.window(s, "roost-task-info-mode")["text"],
            timeout=30)
    deadline = time.monotonic() + 15
    while so_far() is not None:
        if time.monotonic() > deadline:
            raise Stuck("The page its host sent whole never took the place of the one being written")
        time.sleep(0.2)
    qa.step("The page its agent then shows whole is the one on screen already", expect=[
        ("the view is the one that showed it being written", lambda s: qa.emacs.eval("(and (eq qa-page-view %s) t)" % view) == "t"),
        ("the page still shows", lambda s: page(s) and page(s)["buffer"] == name),
        ("the agent says it showed it", lambda s: any("SHOWED Shown." in w["text"] for w in terminals(s)))])


JOURNEYS = [sweep, answer, next_waiting, fold, resize, merge, review, notes, since_looked, panes, window_buffers, reconnect_away, shell,
            dashboard, panel_keys, collapse_sidebar, collapse_panel, stop_resume, retire, discard, teardown, send, attach, update, conflicts, restart,
            search, workload, question_left,
            walk_away,
            frames, draft_frames, org, drafts, draft_fields, by_clicks, conversation, clicks, overlap, region, tabs,
            own_workspace,
            forget, rename, fork, offer, left_pull_request, show, read_conversation, show_page, page_as_written, other_branch, switched_branch, merged, large, pull_request, merge_request, exits,
            include, slow_create,
            unreachable,
            doctor, scrollback,
            fleet, dropped, forget_host,
            # Last: it crashes every agent so far.
            crashed]


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("journeys", nargs="*", help="Journeys to take, by function name: %s"
                        % ", ".join(j.__name__ for j in JOURNEYS))
    parser.add_argument("--emacs", default=os.environ.get("EMACS", "emacs"))
    parser.add_argument("-L", dest="load_path", action="append", default=[], help="Add to load-path")
    parser.add_argument("--backend", default="ghostel-tmux", choices=["ghostel-tmux", "tmux-control"],
                        help="The package that shows terminals (roost-terminal-backend). The journeys "
                        "of tmux-control's own commands (%s) are left out without it"
                        % ", ".join(sorted(TMUX_CONTROL_ONLY)))
    parser.add_argument("--package-dir", action="append", default=[],
                        help="Activate the packages in this directory, without writing to it")
    parser.add_argument("--load", action="append", default=[], metavar="FILE",
                        help="Load this Emacs Lisp after Roost, such as a change to try")
    parser.add_argument("--out", help="Where the report goes; a new directory by default")
    parser.add_argument("--keep", action="store_true", help="Leave Emacs and tmux running")
    parser.add_argument("--no-shots", action="store_true", help="Take no screenshots")
    parser.add_argument("--remote", action="store_true",
                        help="Put the tasks on qa-remote, this machine behind a slow fake ssh")
    parser.add_argument("--latency", type=float, default=0.15, metavar="SECONDS",
                        help="With --remote, the delay each way (default 0.15)")
    parser.add_argument("--tuned", action="store_true",
                        help="With settings many configurations have: pixel scrolling, a large GC "
                        "threshold and, with tmux-control, its idle collection and pane directories")
    parser.add_argument("--popular", action="store_true",
                        help="With packages many configurations have: vertico in a posframe, "
                        "recursive minibuffers and a perspective per task, from -L or --package-dir")
    args = parser.parse_args()
    known = {j.__name__: j for j in JOURNEYS}
    unknown = [name for name in args.journeys if name not in known]
    if unknown:
        parser.error("no journey %s; there are %s" % (", ".join(unknown), ", ".join(known)))
    chosen = [known[name] for name in args.journeys] or [
        journey for journey in JOURNEYS
        if args.backend == "tmux-control" or journey.__name__ not in TMUX_CONTROL_ONLY]
    qa = Run(args)
    print("Roost QA in %s" % qa.out)
    others = qa.processes(own=False)
    if others:
        qa.notes.add("%d processes of other QA runs were running, which can slow this one" % len(others))
    try:
        repo = qa.start()
        for chosen_journey in chosen:
            qa.journey = chosen_journey.title
            print(chosen_journey.title)
            try:
                # A question or menu the last journey left open goes first.
                qa.dismiss()
                qa.emacs.eval("(qa-fresh-start)")
                qa.settle()
                chosen_journey(qa, repo)
            except Stuck as stuck:
                # What was still running, such as a request that never
                # replied, for working out why: before asking Emacs anything
                # more, which can wait until Roost gives up on that request.
                running = ["Running then: %s%s" % (line, (" — waiting in " + qa.blocked_in(line))
                                                       if "runpy" in line else "")
                           for line in qa.processes()]
                try:
                    screen = qa.screen()
                    # Such as a question quit as it opened within a request.
                    errors = ["Error: " + error
                              for error in qa.emacs.json("(json-encode (vconcat (qa-take-errors)))")]
                except Stuck:
                    screen, errors = dict(windows=[]), []
                qa.steps.append(dict(journey=qa.journey, title="Stopped",
                                     problems=[str(stuck)] + errors + running, shot=None, screen=screen))
                print("  ✗ Stopped: %s" % stuck)
    finally:
        try:
            failed = qa.report()
        finally:
            qa.stop()
    for note in sorted(qa.notes):
        print(note)
    if getattr(qa, "not_run", None):
        print("%d of Roost's and tmux-control's commands no journey ran; the report lists them"
              % len(qa.not_run))
    print("%d steps, %d with problems: %s" % (len(qa.steps), len(failed), qa.out / "report.html"))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
