;;; roost-sweep.el --- Rules every Roost view keeps, in every task state  -*- lexical-binding: t -*-

;;; Commentary:

;; The tests in roost-test.el each check what someone thought to check.
;; These draw Roost's views for each of a gallery of task states, press
;; every button and key there, and check rules that hold for all of them:
;;
;; - A view draws without an error, and drawing it again changes nothing.
;; - What a view draws doesn't depend on the windows showing it: none,
;;   the one you are in, one beside it (as a panel beside the terminal
;;   you type in), or two.
;; - A button or key does its job, says why it can't (`user-error'), or
;;   asks; it never ends in a Lisp error.
;; - A click on a task, there or gone since, opens it, shows a menu, or
;;   says why it can't; it never asks in the minibuffer, where a
;;   completion popup hides a question once you click elsewhere, and
;;   never does nothing.
;; - A button or key that changes only the view keeps that change through
;;   a redraw, and another button or key changes it back.  For what an
;;   agent showed beside its terminal, an image, several or a page, the
;;   frame's windows are part of the view: one that fills the frame has a
;;   way back to them.
;; - When its task goes, or you kill its buffer, what an agent showed
;;   takes none of your windows with it, whatever you pressed there first.
;; - A key the view tells you to press is bound there, and its command
;;   applies to the task.  A click on it, there or gone since, never ends
;;   in a Lisp error.
;; - The keys and clicks of the sidebar's rows for a new task never end
;;   in a Lisp error.
;; - The sidebar, whose hidden buffer Emacs doesn't fontify, has its faces
;;   in `face'.
;; - What `n' says on opening a task that waits fits one line of the echo
;;   area, narrow or wide: its status and name first, then why it waits
;;   where there is room, and the keys it names apply.
;; - A view costs no more for each task when there are more of them:
;;   drawn for eight times the tasks, it allocates under twelve times as much.
;;
;; A new button or key is covered without a test of its own; a new kind
;; of task gets a state in `roost-sweep--gallery'.  The world outside the
;; view is stubbed: requests to hosts, processes, the browser, Magit,
;; the terminal and the menu are recorded and stop the command there, and
;; a question is answered with C-g.

;;; Code:

(require 'ert)
(require 'cl-lib)
(require 'roost)
(require 'roost-test)
;; Its mode, which the views of what an agent showed draw without.
(require 'image-mode)
;; Loaded before its functions are stood in for, which loading it then
;; would define over the stand-ins.
(require 'xwidget nil t)

(defconst roost-sweep--long-prompt
  (concat "Make the report show how much is left of each budget, and flag the "
          "categories that are over. "
          (mapconcat (lambda (n) (format "Detail %d of what the report should do." n))
                     (number-sequence 1 30) " ")
          "\n\nAdd a test, then run the tests with python3 -m unittest.")
  "A prompt the task panel folds.")

(defconst roost-sweep--long-reply
  (concat "I made the change; see [the report](https://example.com/report) and "
          "https://example.com/ci for the run.\n\n"
          (mapconcat (lambda (n) (format "Progress item %d: handled the edge case." n))
                     (number-sequence 1 30) "\n\n"))
  "A reply the task panel folds when narrow, with links in it.")

(defun roost-sweep--files (&rest specs)
  "Changed files from SPECS, each (PATH . KIND).
KIND is `committed', `uncommitted', `untracked' or `binary'."
  (mapcar (lambda (spec)
            (pcase (cdr spec)
              ('committed `((path . ,(car spec)) (added . 12) (deleted . 3)))
              ('uncommitted `((path . ,(car spec)) (added . 4) (deleted . 1) (uncommitted . t)))
              ('untracked `((path . ,(car spec)) (untracked . t)))
              ('binary `((path . ,(car spec)) (uncommitted . t)))))
          specs))

(defconst roost-sweep--recent "2999-01-01T00:00:00+00:00"
  "An update time no task has outgrown.")

(defconst roost-sweep--now (date-to-time "2026-12-01T12:00:00+00:00")
  "The time it is in the sweep's world, which stands still there.
A view shows how long ago things happened, by the minute and the day, so
drawn twice across a minute or a day it would read otherwise, and the
sweep would take a view that only aged for one a key changed.")

(defvar roost-sweep--gallery
  `(("starting" (status . "starting") (updatedAt . ,roost-sweep--recent) (live . t))
    ("stuck starting" (status . "starting") (live . t))
    ;; Its runner makes its worktree, in its terminal, before the agent starts.
    ("making its worktree" (status . "starting") (updatedAt . ,roost-sweep--recent) (live . t)
     (worktreeComplete))
    ("stopped making its worktree" (status . "failed") (live) (worktreeComplete)
     (error . "Git couldn't make the task's worktree; resuming the task tries again"))
    ;; Git was killed making it, as when its host restarts: only a discard takes it.
    ("cut short making its worktree" (status . "crashed") (live) (worktreeComplete) (worktreeCutShort . t))
    ("codex starting" (status . "starting") (agent . "codex") (live . t))
    ("codex relayed starting" (status . "starting") (agent . "codex") (programStatus . t) (live . t))
    ("opencode failed turn" (status . "failed") (agent . "opencode") (live . t) (lastEvent . "StopFailure")
     (error . "Its turn ended on an error (APIError): invalid x-api-key"))
    ("running" (status . "running") (live . t) (task . ,roost-sweep--long-prompt)
     (activity . "Running python3 -m unittest discover -s test -p 'test_*.py'")
     (diff . "") (ahead . 0))
    ;; Its agent last heard from long before any other's: see `roost-sweep--populate'.
    ("quiet" (status . "running") (live . t) (updatedAt . "2019-06-01T09:00:00+00:00")
     (activity . "Running ./gradlew test") (diff . "") (ahead . 0))
    ("in the background, under a name longer than a narrow sidebar" (status . "background") (live . t)
     (diff . "") (ahead . 0))
    ("permission" (status . "permission") (live . t) (request . "Asks to run python3 -m unittest")
     (task . ,roost-sweep--long-prompt) (lastMessage . ,roost-sweep--long-reply)
     (diff . "2 files +16 −4 · uncommitted") (dirty . t) (ahead . 0)
     (files . ,(roost-sweep--files '("ledger.py" . uncommitted) '("test_ledger.py" . uncommitted))))
    ("ready, reviewing" (status . "ready") (live . t) (lastMessage . ,roost-sweep--long-reply)
     (task . ,roost-sweep--long-prompt) (diff . "3 files +28 −7 · uncommitted") (dirty . t) (ahead . 1)
     (files . ,(roost-sweep--files '("ledger.py" . uncommitted) '("notes.md" . untracked)
                                   '("report.py" . committed))))
    ("after a later prompt" (status . "running") (live . t) (task . "Make the report show each budget's total.")
     (lastPrompt . "Now flag the categories that are over.\n\nThen run the tests again.")
     (lastMessage . "Added the totals; the tests pass.") (diff . "1 file +12 −3") (ahead . 1)
     (files . ,(roost-sweep--files '("report.py" . committed))))
    ;; Its agent noted why its work went as it did, more than the panel shows.
    ("with decisions" (status . "ready") (live . t) (mayOffer . t) (lastMessage . "Done. Tests pass.")
     (diff . "2 files +40 −6") (ahead . 1)
     (files . ,(roost-sweep--files '("ledger.py" . committed) '("test_ledger.py" . committed)))
     (decisionPlan (text . "Flag each category over its budget in the monthly report, with a test for each rule")
                   (at . "2026-10-03T20:00:00+00:00"))
     (decisions ((id . "d1") (at . "2026-10-03T20:00:00+00:00") (decision . "Compare totals in cents")
                 (why . "The ledger keeps floats, and a total of 99.999999 would read as under 100")
                 (instead . "Rounding at display, which still flags the wrong rows"))
                ((id . "d2") (at . "2026-10-03T20:05:00+00:00") (decision . "Flag at the budget, not past it")
                 (why . "The issue says spending all of it should show"))
                ((id . "d3") (at . "2026-10-03T20:10:00+00:00")
                 (decision . "Keep the flag out of the CSV export, under a name longer than a narrow panel can show")
                 (why . "Other tools read the CSV, and a new column would break them")
                 (instead . "A new column, or a marker on the category's name"))
                ((id . "d4") (at . "2026-10-03T20:12:00+00:00") (decision . "Test each rule on its own")
                 (why . "A failure then names the rule"))))
    ;; The latest reply asks for a choice, one still open as the agent works.
    ("saying where it stands" (status . "background") (live . t) (activity . "Running tests")
     (diff . "2 files +40 −6") (ahead . 1)
     (files . ,(roost-sweep--files '("ledger.py" . committed) '("test_ledger.py" . committed)))
     (standing (at . "2026-10-03T20:00:00+00:00")
               (lines ("Goal" "Flag categories over budget in the monthly report.")
                      ("Done" "The report compares totals in cents.")
                      ("Just now" "Kept the CSV unchanged for other tools.")
                      ("Next" "Test the exact budget limit.")
                      ("Needs you" "Flag a category at its budget, or only past it?"))))
    ("ready, committed" (status . "ready") (live . t) (lastMessage . "Done. Tests pass.")
     (diff . "1 file +12 −3") (ahead . 2) (files . ,(roost-sweep--files '("report.py" . committed))))
    ;; Started with the primary checkout on a detached HEAD: no branch to merge into.
    ("with no branch to merge into" (status . "ready") (live . t) (lastMessage . "Done.")
     (integrationBranch . "") (diff . "1 file +12 −3") (ahead . 1)
     (files . ,(roost-sweep--files '("report.py" . committed))))
    ("seen" (status . "ready") (live . t) (lastMessage . "Done.") (seen . "2026-10-03T20:00:00+00:00")
     (diff . "") (ahead . 0))
    ;; Finishing it asks whether to close the window you opened beside it.
    ("with a window of yours in its session" (status . "ready") (live . t) (diff . "") (ahead . 0)
     (sessionOthers ((pane . "%9") (window . 1) (command . "bash"))))
    ;; In no project of yours: in the helper's own repository.
    ("conversation" (status . "ready") (live . t) (conversation . t)
     (repo . "/home/user/.local/share/roost/conversations") (integrationBranch . "main")
     (lastMessage . "Short answer: yes, but only if the hosts share a clock.") (diff . "") (ahead . 0))
    ("interrupted" (status . "ready") (lastEvent . "Interrupt") (live . t) (diff . "") (ahead . 0))
    ("failed turn" (status . "failed") (live . t) (error . "You've hit your usage limit")
     (diff . "") (ahead . 0))
    ("stopped" (status . "stopped") (live) (diff . "") (ahead . 1)
     (files . ,(roost-sweep--files '("report.py" . committed))))
    ("crashed" (status . "crashed") (live) (error . "The agent exited with status 1"))
    ;; With the one above, as after its host restarted: each offers the other.
    ("crashed too" (status . "crashed") (live) (ahead . 1) (diff . "1 file +12 −3")
     (files . ,(roost-sweep--files '("report.py" . committed))))
    ;; With the files of its last full refresh, as Emacs keeps them.
    ("worktree gone" (status . "ready") (live) (worktreeMissing . t) (diff . "1 file +12 −3")
     (files . ,(roost-sweep--files '("report.py" . committed))))
    ("merge conflicts" (status . "ready") (live . t) (integrationBranch . "main")
     (merging (conflicts "ledger.py" "report.py")) (diff . "1 file +1 −1 · uncommitted")
     (files . ,(roost-sweep--files '("ledger.py" . uncommitted))))
    ("conflicts with main" (status . "ready") (live . t) (seen . "2026-10-03T20:00:00+00:00")
     (integrationBranch . "main") (behind . 2) (ahead . 1) (dirty) (conflicts "ledger.py" "report.py")
     (diff . "2 files +24 −6") (files . ,(roost-sweep--files '("ledger.py" . committed) '("report.py" . committed))))
    ("behind" (status . "ready") (live . t) (integrationBranch . "main") (behind . 3) (ahead . 1)
     (diff . "1 file +12 −3") (files . ,(roost-sweep--files '("report.py" . committed))))
    ("no pull request" (status . "ready") (live . t) (seen . "2026-10-03T20:00:00+00:00") (ahead . 1)
     (lastMessage . "Done: the report shows each total, and the tests pass.") (diff . "1 file +12 −3")
     (files . ,(roost-sweep--files '("report.py" . committed))))
    ("pull request open" (status . "ready") (live . t) (ahead . 2) (diff . "1 file +12 −3")
     (pr (number . 12) (url . "https://github.com/o/r/pull/12"))
     (prStatus (state . "OPEN") (review . "REVIEW_REQUIRED")
               (checks (passing . 3) (failing . 1) (pending . 1))))
    ("pull request to merge" (status . "ready") (live . t) (seen . "2026-10-03T20:00:00+00:00") (ahead . 2)
     (dirty) (unpushed . 0) (diff . "1 file +12 −3") (pr (number . 16) (url . "https://github.com/o/r/pull/16"))
     (prStatus (state . "OPEN") (checks (passing . 3) (failing . 0) (pending . 0)) (mergeable . "MERGEABLE")
               (requested) (threads . 0) (checkedAt . "2026-10-03T20:05:00+00:00")))
    ("pull request, ci failed" (status . "stopped") (live) (seen . "2026-10-03T20:00:00+00:00") (ahead . 1)
     (dirty) (unpushed . 0) (pr (number . 17) (url . "https://github.com/o/r/pull/17"))
     (prStatus (state . "OPEN") (checks (passing . 2) (failing . 1) (pending . 0)) (failingChecks "test (29.1)")
               (mergeable . "MERGEABLE") (requested) (threads . 0) (failedAt . "2026-10-03T20:03:00Z")
               (checkedAt . "2026-10-03T20:05:00+00:00")))
    ;; Left to its agent, which Roost told of the failure and which stopped
    ;; with it as it was: yours again.
    ("pull request left to its agent, told" (status . "ready") (live . t) (seen . "2026-10-03T20:00:00+00:00")
     (ahead . 1) (dirty) (unpushed . 0) (prLeft . t) (prLeftAt . "2026-10-03T20:06:00+00:00")
     (prTold ((number . 21) (verdict . "ci failed") (key . "a1") (at . "2026-10-03T20:06:00+00:00")
              (said . "Roost: A check failed on #21. Fix it.")))
     (pr (number . 21) (url . "https://github.com/o/r/pull/21") (head . "a1"))
     (prStatus (state . "OPEN") (head . "a1") (checks (passing . 2) (failing . 1) (pending . 0))
               (failingChecks "test (29.1)") (mergeable . "MERGEABLE") (requested) (threads . 0)
               (failedAt . "2026-10-03T20:03:00Z") (checkedAt . "2026-10-03T20:05:00+00:00")))
    ("pull request with comments" (status . "ready") (live . t) (seen . "2026-10-03T20:00:00+00:00") (ahead . 1)
     (dirty) (unpushed . 0) (pr (number . 18) (url . "https://github.com/o/r/pull/18"))
     (prStatus (state . "OPEN") (draft . t) (checks (passing . 3) (failing . 0) (pending . 0))
               (mergeable . "CONFLICTING") (requested) (threads . 2) (threadAt . "2026-10-03T20:04:00Z")
               (openThreads ((path . "ledger.py") (line . 3) (author . "copilot-pull-request-reviewer")
                             (text . "The total leaves out the last row of each budget, so it is short."))
                            ((path . "src/a/rather/long/path/report.py") (author . "octo") (outdated . t)
                             (text . "Is this still needed?")))
               (checkedAt . "2026-10-03T20:05:00+00:00")))
    ("pull request in review" (status . "ready") (live . t) (seen . "2026-10-03T20:00:00+00:00") (ahead . 1)
     (dirty) (unpushed . 0) (pr (number . 19) (url . "https://github.com/o/r/pull/19"))
     (prStatus (state . "OPEN") (checks (passing . 1) (failing . 0) (pending . 2)) (mergeable . "UNKNOWN")
               (requested "copilot-pull-request-reviewer") (threads . 0)
               (checkedAt . "2026-10-03T20:05:00+00:00")))
    ("GitLab merge request, ci failed" (status . "ready") (live . t) (seen . "2026-10-03T20:00:00+00:00") (ahead . 1)
     (dirty) (unpushed . 0)
     (pr (number . 21) (url . "https://gitlab.com/g/r/-/merge_requests/21") (forge . "gitlab"))
     (prStatus (state . "OPEN") (checks (passing . 4) (failing . 1) (pending . 0)) (failingChecks "unit")
               (failedAt . "2026-10-03T20:01:00Z") (mergeable . "MERGEABLE") (requested "tanuki") (threads . 0)
               (checkedAt . "2026-10-03T20:05:00+00:00")))
    ("pull request merged" (status . "ready") (live . t) (ahead . 2) (landed . t) (dirty)
     (pr (number . 12) (url . "https://github.com/o/r/pull/12")) (prStatus (state . "MERGED")))
    ("merged, seen" (status . "ready") (live . t) (seen . "2026-10-03T20:00:00+00:00") (ahead . 2) (landed . t) (dirty)
     (diff . "1 file +12 −3") (files . ,(roost-sweep--files '("report.py" . committed)))
     (pr (number . 14) (url . "https://github.com/o/r/pull/14") (state . "MERGED")))
    ;; Merged from another conversation after its agent's last reply, unopened here.
    ("merged after its reply" (status . "ready") (live . t) (ahead . 2) (landed . t) (dirty)
     (updatedAt . "2026-10-03T20:00:00+00:00")
     (pr (number . 17) (url . "https://github.com/o/r/pull/17") (state . "MERGED")
         (mergedAt . "2026-10-03T20:05:00Z")))
    ("commits since a merge" (status . "ready") (live . t) (seen . "2026-10-03T20:00:00+00:00") (ahead . 3)
     (landed) (dirty) (pr (number . 15) (url . "https://github.com/o/r/pull/15")) (prStatus (state . "MERGED")))
    ("merged, stopped" (status . "stopped") (live) (seen . "2026-10-03T20:00:00+00:00") (ahead . 0) (landed . t)
     (dirty) (diff . ""))
    ;; `x' offers to stop what it reports in the background, rather than
    ;; refuse a task its agent will go on reporting work for.
    ("merged, in the background" (status . "background") (live . t) (ahead . 2) (landed . t) (dirty)
     (seen . "2026-10-03T20:00:00+00:00") (diff . "1 file +12 −3")
     (files . ,(roost-sweep--files '("report.py" . committed)))
     (pr (number . 16) (url . "https://github.com/o/r/pull/16") (state . "MERGED")))
    ("from an issue" (status . "running") (live . t)
     (issue (number . 70) (url . "https://github.com/o/r/issues/70") (title . "Off-by-one scroll")))
    ("from a Jira work item" (status . "ready") (live . t) (seen . "2026-10-03T20:00:00+00:00") (ahead . 1)
     (issue (key . "PROJ-70") (url . "https://acme.atlassian.net/browse/PROJ-70") (title . "Off-by-one scroll")))
    ;; Its worktree on a branch made there, whose work its host won't merge.
    ("on another branch" (status . "ready") (live . t) (seen . "2026-10-03T20:00:00+00:00")
     (integrationBranch . "main") (worktreeBranch . "feat") (ahead . 1) (behind . 2) (conflicts)
     (diff . "1 file +12 −3") (files . ,(roost-sweep--files '("report.py" . committed))))
    ;; Its agent pushed that branch and opened a pull request from it.
    ("another branch's pull request, ci failed" (status . "ready") (live . t)
     (seen . "2026-10-03T20:00:00+00:00") (integrationBranch . "main") (worktreeBranch . "PROJ-1-fix")
     (worktreeHead . "b2") (ahead . 1) (dirty) (diff . "1 file +12 −3")
     (files . ,(roost-sweep--files '("report.py" . committed)))
     (pr (number . 20) (url . "https://github.com/o/r/pull/20") (state . "OPEN"))
     (worktreePr (branch . "PROJ-1-fix") (number . 21) (url . "https://github.com/o/r/pull/21") (state . "OPEN")
                 (head . "b2") (tip . "b2") (unpushed . 0) (checks (passing . 2) (failing . 1) (pending . 0))
                 (failingChecks "test (29.1)") (mergeable . "MERGEABLE") (requested) (threads . 1)
                 (openThreads ((path . "report.py") (line . 3) (author . "octo") (text . "Why here?")))
                 (failedAt . "2026-10-03T20:03:00Z") (checkedAt . "2026-10-03T20:05:00+00:00")))
    ("another branch's pull request merged" (status . "ready") (live . t) (seen . "2026-10-03T20:00:00+00:00")
     (integrationBranch . "main") (worktreeBranch . "PROJ-2-fix") (worktreeHead . "c3") (ahead . 1) (dirty)
     (diff . "1 file +12 −3") (files . ,(roost-sweep--files '("report.py" . committed)))
     (worktreePr (branch . "PROJ-2-fix") (number . 22) (url . "https://github.com/o/r/pull/22") (state . "MERGED")
                 (head . "c3") (tip . "c3")))
    ;; A task started from that branch merges into it, so `x' keeps it.
    ("another branch's pull request merged, which a task merges into" (status . "ready") (live . t)
     (seen . "2026-10-03T20:00:00+00:00") (integrationBranch . "PROJ-3-fix") (worktreeBranch . "PROJ-3-fix")
     (worktreeHead . "d4") (ahead . 1) (dirty) (diff . "1 file +12 −3")
     (files . ,(roost-sweep--files '("report.py" . committed)))
     (worktreePr (branch . "PROJ-3-fix") (number . 23) (url . "https://github.com/o/r/pull/23") (state . "MERGED")
                 (head . "d4") (tip . "d4")))
    ("running on another branch" (status . "running") (live . t) (integrationBranch . "main")
     (worktreeBranch . "feat") (ahead . 1) (diff . "1 file +12 −3")
     (files . ,(roost-sweep--files '("report.py" . committed))))
    ("detached, stopped" (status . "stopped") (live) (integrationBranch . "main") (worktreeBranch . "HEAD")
     (ahead . 1) (dirty . t) (diff . "2 files +16 −4 · uncommitted")
     (files . ,(roost-sweep--files '("report.py" . committed) '("ledger.py" . uncommitted))))
    ("agent's own worktrees" (status . "ready") (live . t) (ahead . 0)
     (agentWork ((path . "/repo/.claude/worktrees/probe") (branch . "probe") (ahead . 1))
                ((path . "/repo/.claude/worktrees/spare") (ahead . 0))))
    ("many files" (status . "ready") (live . t) (dirty . t) (ahead . 1) (diff . "16 files +80 −20")
     (files . ,(apply #'roost-sweep--files
                      (append '(("logo.png" . binary) ("new.py" . untracked))
                              (mapcar (lambda (n) (cons (format "src/a/rather/long/path/module%d.py" n)
                                                        (if (cl-oddp n) 'uncommitted 'committed)))
                                      (number-sequence 1 14))))))
    ("changed since you looked" (status . "ready") (live . t) (seen . "2026-10-03T20:00:00+00:00")
     (lastMessage . "Done.") (ahead . 2) (diff . "2 files +16 −4")
     (files . ,(roost-sweep--files '("ledger.py" . committed) '("report.py" . committed)))
     (looked (commit . "c2") (head . "c2") (base . "b") (at . "2026-10-03T19:00:00+00:00")
             (since (start . "c1") (at . "2026-10-03T18:00:00+00:00") (count . 1) (added . 12) (deleted . 3)
                    (files ((path . "ledger.py") (added . 12) (deleted . 3)))))
     (sinceLooked (count . 2) (added . 16) (deleted . 4) (at . "2026-10-03T19:00:00+00:00")))
    ("large change" (status . "ready") (live . t) (seen . "2026-10-03T20:00:00+00:00") (dirty . t) (ahead . 4)
     (diff . "13 files changed, 520 insertions(+), 88 deletions(-)")
     (size (added . 540) (deleted . 88) (files . 14) (directories "docs" "scripts" "src" "test" "tools")
           (topLevel . t))
     (files . ,(apply #'roost-sweep--files
                      '("CHANGELOG.md" . committed) '("notes.md" . untracked)
                      (mapcar (lambda (directory) (cons (format "%s/part.py" directory) 'committed))
                              '("docs" "scripts" "src" "test" "tools")))))
    ;; Its changes touch a path its project names to read closely, one
    ;; of them by moving a file out of it: see `roost-sweep--populate'.
    ("changes a risky path" (status . "ready") (live . t) (seen . "2026-10-03T20:00:00+00:00") (ahead . 2)
     (diff . "3 files +25 −7")
     (files . ,(append (roost-sweep--files '(".github/workflows/ci.yml" . committed) '("ledger.py" . committed))
                       '(((path . "docs/token.md") (from . "auth/token.md") (added . 1) (deleted . 1))))))
    ("with notes" (status . "ready") (live . t) (dirty . t) (diff . "1 file +4 −1 · uncommitted")
     (files . ,(roost-sweep--files '("ledger.py" . uncommitted))))
    ;; Its agent offered a task, which waits under it for you.
    ("offers a task" (status . "ready") (live . t)
     (offers ((id . "0a1b2c3d") (title . "Show each budget's total in the report")
              (brief . "The report lists each entry but no budget's total.\n\nAdd one per budget.")
              (at . "2026-10-03T19:58:00+00:00"))))
    ;; Its agent showed you an image, which its panel names.
    ("shows an image" (status . "ready") (live . t)
     (shown (id . "0a1b2c3d") (name . "shot.png") (kind . "png") (at . "2026-10-03T19:58:00+00:00")))
    ;; Or several together, named in one line.
    ("shows several images" (status . "ready") (live . t)
     (shown (id . "2c3d4e5f") (name . "before.png and after.png") (kind . "png")
            (at . "2026-10-03T19:58:00+00:00")
            (images ((id . "2c3d4e5f") (name . "before.png") (kind . "png"))
                    ((id . "3d4e5f6a") (name . "after.png") (kind . "png")))))
    ;; Or a page it wrote, named the same way.
    ("shows a page" (status . "ready") (live . t) (mayOffer . t) (mayShowPages . t)
     (shown (id . "1b2c3d4e") (name . "what changed") (kind . "html") (at . "2026-10-03T19:58:00+00:00")))
    ;; Offered by the agent of the state named, and started by you.
    ("started from another task" (status . "running") (live . t) (parentState . "offers a task"))
    ("started from a task since retired" (status . "ready") (live . t) (parent . "ffffffffffffffff")
     (parentName . "Write the parser"))
    ;; Offered for another repository, which lists it at the top of its own.
    ("started for another project" (status . "running") (live . t) (parentState . "offers a task")
     (repo . "/home/user/parser"))
    ;; Two of the three tasks a draft made from one prompt: both change
    ;; ledger.py, and each a file the other leaves alone.  The third is finished.
    ("first attempt" (status . "ready") (live . t) (seen . "2026-10-03T20:00:00+00:00") (ahead . 1)
     (attempt (group . "a77e3b7a77e3b7a7") (n . 1) (of . 3)) (diff . "2 files +24 −6")
     (files . ,(roost-sweep--files '("ledger.py" . committed) '("report.py" . committed))))
    ("second attempt" (status . "ready") (live . t) (dirty . t) (ahead . 0)
     (attempt (group . "a77e3b7a77e3b7a7") (n . 2) (of . 3)) (diff . "2 files +4 −1 · uncommitted")
     (files . ,(roost-sweep--files '("ledger.py" . uncommitted) '("notes.md" . untracked))))
    ("unreachable host" (host . "gone") (status . "running") (live . t))
    ;; With a check you ran in its worktree, which failed: see `roost-sweep--populate'.
    ("checked here" (status . "ready") (live . t) (ahead . 1) (diff . "1 file +12 −3")
     (files . ,(roost-sweep--files '("report.py" . committed)))))
  "Task states the views are drawn for: (NAME . FIELDS).
FIELDS go over those of `roost-test--task', on host \"dev\" unless they
name another; parentState names the state whose task's agent offered
this one.  Each state is a task of its own, with an ID from its place
here, so the dashboard and sidebar show them all at once.")

(defun roost-sweep--key (name)
  "The key of the task for gallery state NAME."
  (let ((host (or (alist-get 'host (cdr (assoc name roost-sweep--gallery))) "dev"))
        (index (cl-position name roost-sweep--gallery :key #'car :test #'equal)))
    (list host (format "%016d" index))))

(defun roost-sweep--size (files)
  "The size of the changes in FILES, as a host measures it, or nil for none."
  (when files
    (let ((paths (mapcar (lambda (file) (alist-get 'path file)) files)))
      `((added . ,(apply #'+ (mapcar (lambda (file) (or (alist-get 'added file) 0)) files)))
        (deleted . ,(apply #'+ (mapcar (lambda (file) (or (alist-get 'deleted file) 0)) files)))
        (files . ,(length files))
        (directories ,@(delete-dups (seq-keep (lambda (path) (car (split-string path "/" nil)))
                                              (seq-filter (lambda (path) (string-search "/" path)) paths))))
        (topLevel . ,(and (seq-some (lambda (path) (not (string-search "/" path))) paths) t))))))

(defun roost-sweep--populate ()
  "Cache a task for each state of the gallery, and what goes with them.
Each has what a host lists for every task, as where it started and the
size of its changes, unless its state says otherwise."
  (cl-loop for (name . fields) in roost-sweep--gallery
           for key = (roost-sweep--key name)
           for parent = (alist-get 'parentState fields)
           do (roost--cache-task (car key)
                                 (append (assq-delete-all 'host (assq-delete-all 'parentState (copy-tree fields)))
                                         (when parent `((parent . ,(cadr (roost-sweep--key parent)))))
                                         `((id . ,(cadr key)) (name . ,name) (repo . "/home/user/ledger")
                                           (branch . ,(format "roost/%s" (replace-regexp-in-string " " "-" name)))
                                           (baseRef . "main")
                                           (size . ,(roost-sweep--size (alist-get 'files fields))))
                                         (roost-test--task (cadr key)))))
  ;; The paths the project names to read closely, as starting a task
  ;; there reads them.
  (puthash (roost--risky-paths-key "dev" "/home/user/ledger") '((".github/workflows/" "auth/"))
           roost--risky-paths-read)
  (puthash "gone" "ssh: connect to host gone: Connection refused" roost--errors)
  ;; Its task has moved on since, and its output is still there.
  (puthash (roost-sweep--key "checked here")
           (list :command "make test" :status 'failed :message "exited abnormally with code 2"
                 :buffer (get-buffer-create "*roost check: checked here on dev (0000000000000000)*")
                 :started roost-sweep--now :finished roost-sweep--now :state nil :updated nil)
           roost--checks)
  ;; Working agents quiet since before 2020, which only the quiet state's is:
  ;; the others' events are fixed in time, since then.
  (setq roost-quiet-after (floor (float-time (time-subtract roost-sweep--now (date-to-time "2020-01-01T00:00:00+00:00")))))
  ;; A project with no tasks, which the sidebar offers for a new one.
  (setq roost--remembered-projects (list (expand-file-name "~/code/budget/")))
  (setq roost--notes
        (list (roost-test--note "n1" (cadr (roost-sweep--key "with notes"))
                                '(file . "ledger.py") '(line . 3) '(end . 3) '(text . "Keep the sign.")))))

;;;; The world outside the view

(define-error 'roost-sweep-outside "Reached outside the view")

(defvar roost-sweep--effects nil
  "What the action under way did outside the view, newest first.")

(eval-and-compile
  (defconst roost-sweep--outside
    '(;; Hosts and processes
      roost--request roost--request-wait process-file make-process start-process
      start-file-process call-process roost--notify
      ;; A task's terminal, the menu, other packages and the browser
      roost--display-task transient-setup magit-status magit-diff-working-tree magit-diff-dwim
      find-file find-file-other-window dired browse-url popup-menu x-popup-menu ediff-files)
    "Functions that reach outside the view.
Called, they are recorded and stop the command.")

  (defconst roost-sweep--questions
    '(y-or-n-p yes-or-no-p read-string read-from-minibuffer completing-read read-char-choice
      read-key read-char read-char-exclusive read-event read-number read-file-name
      read-directory-name read-multiple-choice read-answer read-shell-command map-y-or-n-p)
    "Functions that ask: called, they are recorded and answered with C-g."))

(defvar native-comp-enable-subr-trampolines)

(defun roost-sweep--keeping-perspectives (body)
  "Call BODY, then put the selected frame's perspectives back as they were.
Under perspective.el, a view of a task, such as its changed files, opens
the task's perspective first.  Kept, it would make each buffer killed
after cost more, as perspective.el switches to every perspective to ask
whether the buffer is its last; and the next action would start in that
task's perspective rather than where the others start."
  (if (not (and (bound-and-true-p persp-mode) (fboundp 'persp-names)))
      (funcall body)
    (let ((frame (selected-frame))
          (names (persp-names))
          (current (persp-current-name))
          (windows (current-window-configuration))
          (buffers (buffer-list)))
      (unwind-protect (funcall body)
        (when (frame-live-p frame)
          (with-selected-frame frame
            (unless (and (equal (persp-current-name) current) (seq-set-equal-p (persp-names) names))
              (when (member current (persp-names))
                (persp-switch current 'norecord))
              ;; Killing a perspective kills the buffers no other one has:
              ;; those made since, but not those that were here before.
              (let ((keep (lambda () (not (memq (current-buffer) buffers)))))
                (add-hook 'kill-buffer-query-functions keep)
                (unwind-protect
                    (dolist (name (persp-names))
                      (unless (member name names) (persp-kill name)))
                  (remove-hook 'kill-buffer-query-functions keep)))
              (set-window-configuration windows))))))))

(defvar roost-sweep--showing nil
  "Non-nil once the view under way is what a task's agent showed.
Then images and pages draw as `roost-sweep--drawing-shown' says.")

(defvar-local roost-sweep--web-views nil
  "The web views made for this buffer, stand-ins for those of a page.")
(put 'roost-sweep--web-views 'permanent-local t)

(defun roost-sweep--drawing-shown (body)
  "Call BODY where what an agent showed draws, though batch Emacs draws none.
Once `roost-sweep--showing' is set, and not before, so that the other
views draw as they do: this Emacs draws images, each of 30 by 4 pixels,
`image-mode' is a mode that draws nothing, and Emacs has web views.  A
web view is a stand-in that loads nothing: Roost makes it, fits it and
closes it as it does a real one."
  (let* ((roost-sweep--showing nil)
         (once (lambda (function fake)
                 (let ((real (symbol-function function)))
                   (lambda (&rest args)
                     (apply (if roost-sweep--showing fake real) args))))))
    (cl-letf (((symbol-function 'display-images-p) (funcall once 'display-images-p #'always))
              ((symbol-function 'image-type-available-p) (funcall once 'image-type-available-p #'always))
              ((symbol-function 'create-image)
               (funcall once 'create-image (lambda (data &rest _) (list 'image :type 'png :data data))))
              ((symbol-function 'roost--measure-image)
               (funcall once 'roost--measure-image (lambda (_data) (cons 30 4))))
              ((symbol-function 'image-mode)
               (funcall once 'image-mode
                        (lambda () (kill-all-local-variables) (setq major-mode 'image-mode mode-name "Image"))))
              ((symbol-function 'roost--pages-p) (funcall once 'roost--pages-p #'always))
              ((symbol-function 'make-xwidget)
               (lambda (&rest args)
                 (let ((view (list 'web-view)))
                   (with-current-buffer (car (last args))
                     (push view roost-sweep--web-views))
                   view)))
              ((symbol-function 'get-buffer-xwidgets)
               (lambda (buffer) (buffer-local-value 'roost-sweep--web-views buffer)))
              ((symbol-function 'kill-xwidget)
               (lambda (view) (setq roost-sweep--web-views (delq view roost-sweep--web-views))))
              ((symbol-function 'xwidget-live-p) #'always)
              ((symbol-function 'set-xwidget-query-on-exit-flag) #'ignore)
              ((symbol-function 'xwidget-put) #'ignore)
              ((symbol-function 'xwidget-webkit-goto-uri) #'ignore)
              ((symbol-function 'xwidget-resize) #'ignore)
              ((symbol-function 'xwidget-webkit-execute-script) #'ignore))
      (funcall body))))

(defmacro roost-sweep--world (&rest body)
  "Run BODY with the outside world stubbed and fresh Roost state.
Under perspective.el, in the perspectives it started with."
  (declare (indent 0))
  `(roost-test--isolated
    (roost-sweep--populate)
    (roost-sweep--keeping-perspectives
     (lambda ()
       (let ((roost-sweep--effects nil)
             (inhibit-message t)
             (message-log-max nil)
             ;; Natively compiled, a stubbed primitive needs a trampoline,
             ;; and compiling one runs a process; Roost runs from source here.
             (native-comp-enable-subr-trampolines nil))
         (cl-letf* (,@(mapcar (lambda (f)
                                `((symbol-function ',f)
                                  (lambda (&rest args)
                                    (push (cons ',f args) roost-sweep--effects)
                                    ;; Stubbed, a process is checked here.
                                    (roost-test--note-start ',f args)
                                    (signal 'roost-sweep-outside (list ',f)))))
                              roost-sweep--outside)
                    ,@(mapcar (lambda (f)
                                `((symbol-function ',f)
                                  (lambda (&rest args)
                                    (push (cons ',f args) roost-sweep--effects)
                                    (signal 'quit nil))))
                              roost-sweep--questions)
                    ;; The clock stands still, at `roost-sweep--now'.
                    ((symbol-function 'current-time) (lambda () roost-sweep--now))
                    ((symbol-function 'float-time)
                     (let ((float-time (symbol-function 'float-time)))
                       (lambda (&optional time) (funcall float-time (or time roost-sweep--now)))))
                    ;; Global modes have tests of their own; here they are only noted.
                    ((symbol-function 'roost-watch-mode)
                     (lambda (&rest args) (push (cons 'roost-watch-mode args) roost-sweep--effects))))
           (roost-sweep--drawing-shown (lambda () ,@body))))))))

;;;; Views

(defmacro roost-sweep--at-width (width &rest body)
  "Run BODY with task panels WIDTH columns wide.
With WIDTH nil, as wide as their windows."
  (declare (indent 1))
  `(cl-letf (((symbol-function 'roost--task-info-width)
              (let ((measure (symbol-function 'roost--task-info-width)))
                (lambda () (or ,width (funcall measure))))))
     ,@body))

(defun roost-sweep--panel-setup (state)
  "Make the current buffer the task panel of STATE's task."
  (setq roost--buffer-task-key (roost-sweep--key state)))

(defun roost-sweep--decisions-setup (state)
  "Make the current buffer list the decisions of STATE's task."
  (setq roost--decisions-key (roost-sweep--key state)))

(defun roost-sweep--row (state)
  "Where STATE's task is in the current list of tasks, or nil."
  (roost--task-row (roost-sweep--key state)))

(defun roost-sweep--search-replies ()
  "Search results for the gallery's tasks on \"dev\" and a past task.
The past task ran Codex, and \"dev\" has a task of an agent it can't
search.  Host \"gone\" failed to search."
  `(("dev"
     (tasks
      ,@(cl-loop for (name . fields) in roost-sweep--gallery
                 unless (alist-get 'host fields)
                 collect `((id . ,(cadr (roost-sweep--key name))) (name . ,name) (repo . "/home/user/ledger")
                           (hits ((at . "2026-10-01T10:01:00Z") (role . "user") (session . "s1") (line . 3)
                                  (snippet . "Make the report show what is left")
                                  (text . ,roost-sweep--long-prompt))
                                 ((at . "2026-10-01T10:02:00Z") (role . "assistant") (agent . "claude")
                                  (session . "s1") (line . 4)
                                  (snippet . "I made the report change")
                                  (text . ,roost-sweep--long-reply)))
                           (more . 2)))
      ((past . t) (key . "0a1b2c3d4e/old-report-9f8e7d") (name . "old report") (repo)
       (hits ((at . "2026-09-01T10:00:00Z") (role . "user") (agent . "codex") (session . "s2") (line . 7)
              (snippet . "An older report") (text . "An older report\nin two lines"))
             ((at . "2026-09-01T10:01:00Z") (role . "assistant") (agent . "codex") (session . "s2") (line . 8)
              (snippet . "The older report is done") (text . "The older report is done")))
       (more . 0)))
     (moreTasks . 1)
     ;; A task there runs an agent whose conversations Roost doesn't read.
     (unsearched "opencode"))
    ("gone" :error "ssh: connect to host gone: Connection refused")))

(defun roost-sweep--search-setup (_state)
  "Make the current buffer show search results for the gallery."
  (setq roost--search-query "report"
        roost--search-hosts '("dev" "gone")
        roost--search-replies (roost-sweep--search-replies)))

(defun roost-sweep--hit (state)
  "Where the first message of STATE's task is in the search results, or nil."
  (let ((key (roost-sweep--key state)) (pos (point-min)) found)
    (while (and (not found) (setq pos (next-single-property-change pos 'roost-search-line)))
      (when (and (get-text-property pos 'roost-search-line)
                 (equal (get-text-property pos 'roost-task) key))
        (setq found pos)))
    found))

(defun roost-sweep--workload-setup (state)
  "Make the current buffer Roost's workload, for a day STATE's task worked in.
It ran for most of an hour, until ten minutes ago, and is as it is since."
  (let* ((task (gethash (roost-sweep--key state) roost--tasks))
         (now (+ (roost--day-start (float-time)) 43200))
         (id (roost--field task 'id))
         (running '((status . "running") (seen) (turn)))
         (since `((status . ,(roost--field task 'status)) (seen . ,(roost--seen-p task))
                  (turn . ,(roost--turn task)))))
    (setq roost--workload
          (list :since (roost--day-start now (- 1 roost--workload-days)) :now now
                :replies `((,(roost--field task 'host)
                            (now . ,now) (begun . ,(- now 7200))
                            (changes ((at . ,(- now 3600)) (id . ,id) ,@running (was))
                                     ((at . ,(- now 600)) (id . ,id) ,@since (was . ,running)))
                            (tasks ((id . ,id) ,@since))))))
    (roost--workload-compute)))

(defun roost-sweep--draft-setup (state)
  "Make the current buffer a new task's draft that quotes STATE's task's files.
The draft names the tasks of the project that change them, STATE's
among them."
  (let ((files (mapcar (lambda (file) (alist-get 'path file))
                       (roost--field (gethash (roost-sweep--key state) roost--tasks) 'files)))
        (inhibit-modification-hooks t))
    (setq roost--compose-body (copy-marker (point-min))
          roost--compose-fields (list :directory "/ssh:dev:/home/user/ledger/" :agent "claude"))
    (insert "Make the totals add up.")
    (dolist (file (seq-take files 2))
      (insert "\n\n" (roost--quoting file) ":3-4\n\ntotal = 0"))))

(defun roost-sweep--offer-draft-setup (state)
  "Make the current buffer the draft that STATE's task's agent's offer opened."
  (let ((inhibit-modification-hooks t))
    (setq roost--compose-body (copy-marker (point-min))
          roost--compose-fields (list :directory "/ssh:dev:/home/user/ledger/" :agent "claude"
                                      :base "refs/heads/main" :integration "main"
                                      :name "Show each budget's total" :parent (roost-sweep--key state)
                                      ;; Which waits still, in the state whose agent offered it.
                                      :offer "0a1b2c3d"))
    (insert "Add one per budget.")
    (setq roost--compose-offered (roost--compose-what))))

(defun roost-sweep--attempts-setup (state)
  "Make the current buffer compare the attempts STATE's task is one of.
For a task that is none, attempts that have all gone since."
  (let ((task (gethash (roost-sweep--key state) roost--tasks)))
    (setq roost--attempts-shown
          (list (roost--field task 'host) (or (alist-get 'group (roost--attempt task)) "gone")))))

;; What an agent showed beside its terminal: an image, several together,
;; one of those alone, or a page.  Each is made as its host's reply makes
;; it, and shown as it is when you open its task.

(defun roost-sweep--shown-make (state)
  "The buffer of what STATE's task's agent showed, as its host's reply makes it.
It waits, as for a task whose terminal is off screen."
  (setq roost-sweep--showing t)
  (let* ((key (roost-sweep--key state))
         (shown (roost--field (gethash key roost--tasks) 'shown))
         (bytes (lambda (part) (base64-encode-string (format "bytes of %s" (alist-get 'name part))))))
    (roost--take-shown
     key
     `((name . ,(alist-get 'name shown)) (kind . ,(alist-get 'kind shown)) (at . ,(alist-get 'at shown))
       ,@(if-let* ((parts (alist-get 'images shown)))
             `((images ,@(mapcar (lambda (part)
                                   `((name . ,(alist-get 'name part)) (kind . ,(alist-get 'kind part))
                                     (data . ,(funcall bytes part))))
                                 parts)))
           `((data . ,(funcall bytes shown))))))
    (or (gethash key roost--shown-waiting) (error "%s shows nothing" state))))

(defconst roost-sweep--reading-page
  (concat "<!doctype html><body><section class=turn id=last><div class=you><p>Make the report add up</p></div>"
          "<div class=reply><p>It adds up now.</p></div></section></body>")
  "The page of a conversation to read, as a host sets it.")

(defun roost-sweep--reading-make (state)
  "The buffer of STATE's task's conversation set to read."
  (let ((buffer (get-buffer-create "*sweep: conversation*")))
    (roost--fill-reading buffer (roost-sweep--key state) `((page . ,roost-sweep--reading-page)))
    buffer))

(defun roost-sweep--reading-render ()
  "Set the current buffer's conversation again."
  (roost--fill-reading (current-buffer) roost--reading `((page . ,roost-sweep--reading-page))))

(defun roost-sweep--shown-render ()
  "Draw again what the current buffer shows of its task's agent's."
  (roost--draw-shown (current-buffer) (get-buffer-window)))

(defun roost-sweep--shown-reads ()
  "How what an agent showed reads besides its text.
Its mode, the line over it, and the buffers of the frame's windows in
their order: an image that fills the frame changes only those."
  (format "\n%s %S %S" major-mode
          (and (consp header-line-format)
               (mapcar (lambda (part) (if (stringp part) (substring-no-properties part) part))
                       header-line-format))
          (mapcar (lambda (window) (buffer-name (window-buffer window)))
                  (window-list nil 'no-minibuffer (frame-first-window)))))

(defun roost-sweep--shown-places ()
  "Where to click in what an agent showed: on each image there."
  (let ((pos (point-min)) found)
    (while (< pos (point-max))
      (when (get-text-property pos 'roost-shown-index)
        (push pos found))
      (setq pos (next-single-property-change pos 'roost-shown-index nil (point-max))))
    (or (nreverse found) (list (point-min)))))

(defun roost-sweep--one-setup (_state)
  "Let the first of the images the current buffer shows fill the frame alone."
  (roost-enlarge-image))

(defun roost-sweep--task-goes (state _buffer)
  "STATE's task goes, as when it is retired, discarded or dropped from a list."
  (roost--forget-shown (roost-sweep--key state)))

(defun roost-sweep--buffer-killed (_state buffer)
  "You kill BUFFER."
  (kill-buffer buffer))

(defvar roost-sweep--views
  '((panel :mode roost-task-info-mode :render roost--render-task-info :widths (40 100)
           :layouts (selected none other both) :setup roost-sweep--panel-setup)
    (dashboard :mode roost-dashboard-mode :render roost--render-dashboard :buffer "*roost*"
               :layouts (selected none other both) :point roost-sweep--row :sized t)
    (sidebar :mode roost-sidebar-list-mode :render roost--render-sidebar
             :layouts (selected none other both) :point roost-sweep--row :sized t)
    (search :mode roost-search-mode :render roost--render-search :buffer "*roost search*"
            :layouts (selected none other both) :setup roost-sweep--search-setup :point roost-sweep--hit
            :sized t)
    (workload :mode roost-workload-mode :render roost--render-workload :buffer "*roost workload*"
              :layouts (selected none other both) :setup roost-sweep--workload-setup
              :keys (roost-workload))
    (draft :mode roost-compose-mode :render roost--compose-render :buffer "*roost new task*"
           :layouts (selected none other both) :setup roost-sweep--draft-setup
           :keys (roost-compose-submit roost-compose-cancel roost-compose-set-project))
    (offer-draft :mode roost-compose-mode :render roost--compose-render :buffer "*roost new task*"
                 :layouts (selected none other both) :setup roost-sweep--offer-draft-setup
                 :keys (roost-compose-submit roost-compose-cancel roost-compose-set-project))
    (attempts :mode roost-attempts-mode :render roost--render-attempts
              :layouts (selected none other both) :setup roost-sweep--attempts-setup :point roost-sweep--row
              :keys (roost-attempts-visit roost-attempts-merge roost-attempts-refresh))
    (image :make roost-sweep--shown-make :render roost-sweep--shown-render :reads roost-sweep--shown-reads
           :layouts (beside none) :sized t :states ("shows an image")
           :clicks roost-sweep--shown-places
           :goes (roost-sweep--task-goes roost-sweep--buffer-killed)
           :keys (roost-enlarge-image roost-next-image roost-previous-image roost-quit-image))
    (sheet :make roost-sweep--shown-make :render roost-sweep--shown-render :reads roost-sweep--shown-reads
           :layouts (beside none) :sized t :states ("shows several images")
           :clicks roost-sweep--shown-places
           :goes (roost-sweep--task-goes roost-sweep--buffer-killed)
           :keys (roost-enlarge-image roost-quit-image))
    (one-of-several :make roost-sweep--shown-make :setup roost-sweep--one-setup
                    :render roost-sweep--shown-render :reads roost-sweep--shown-reads
                    :layouts (beside) :sized t :states ("shows several images")
                    :clicks roost-sweep--shown-places
                    :goes (roost-sweep--task-goes roost-sweep--buffer-killed)
                    :keys (roost-enlarge-image roost-next-image roost-previous-image roost-quit-image))
    (page :make roost-sweep--shown-make :render roost-sweep--shown-render :reads roost-sweep--shown-reads
          :layouts (beside none) :sized t :states ("shows a page")
          :goes (roost-sweep--task-goes roost-sweep--buffer-killed)
          :keys (roost-enlarge-image roost-show-me roost-quit-image))
    ;; Why a task's work went as it did, and what you asked about it.
    (decisions :mode roost-decisions-mode :render roost-decisions-refresh
               :layouts (selected none other both) :setup roost-sweep--decisions-setup
               :keys (roost-ask roost-decisions-refresh))
    ;; A conversation set to read, as Emacs's HTML renderer sets it.
    (conversation :make roost-sweep--reading-make :render roost-sweep--reading-render
                  :layouts (selected none) :sized t
                  :keys (roost-read-conversation roost-read-again)))
  "Roost's views, each (NAME . PLIST).
:mode makes the buffer, :setup gives it what it shows for a state,
:render draws it, :point finds the state's task in it, and :buffer names
it.  :widths are the task panel's widths to try, and :layouts the
windows to show it in, the first as actions are tried: see
`roost-sweep--draw'.  :sized means it fits the window it is in, so with
none it draws for a width of its own, and isn't compared with the rest.
:keys are the commands of a view with few keys, which the sweep must
reach; for one without, it must reach more than six.
A view of what an agent showed has :make in place of :mode, which
returns its buffer for a state, and :setup, if any, once it is on
screen.  Its layout `beside' shows it as opening its task does.  :states
are the only states it is drawn for, :reads what it reads as besides
its text, and :clicks the places in it to click.  :goes are the ways it
goes with its task, each called with the state and the buffer, and
:also the actions tried before those besides its buttons and keys.")

(defun roost-sweep--states (view)
  "The gallery states VIEW is drawn for."
  (or (roost-sweep--view view :states) (mapcar #'car roost-sweep--gallery)))

(defun roost-sweep--view (view property)
  "PROPERTY of VIEW in `roost-sweep--views'."
  (plist-get (cdr (assq view roost-sweep--views)) property))

(defun roost-sweep--draw (view state width &optional layout)
  "Make and draw VIEW for gallery STATE at WIDTH, in windows as LAYOUT says.
LAYOUT is the first of the view's unless given: `selected', the window
you are in; `none', no window; `other', a window beside the one you are
in, as a panel is beside the terminal you type in; `both'; or `beside',
for what an agent showed, as opening its task shows it: beside the
window you are in, which stands for the terminal, with a window of your
own at its other side, and you in its window as when you type there.
Return the buffer, current, with point on STATE's task in a list."
  (let* ((make (roost-sweep--view view :make))
         (buffer (if make
                     (funcall make state)
                   (generate-new-buffer (or (roost-sweep--view view :buffer) (format "*sweep %s*" view))))))
    (delete-other-windows)
    (set-window-buffer (selected-window) (get-buffer-create "*sweep elsewhere*"))
    (pcase (or layout (car (roost-sweep--view view :layouts)) 'selected)
      ('selected (set-window-buffer (selected-window) buffer))
      ('other (set-window-buffer (split-window) buffer))
      ('both (set-window-buffer (selected-window) buffer)
             (set-window-buffer (split-window) buffer))
      ('beside (set-window-buffer (split-window nil nil 'left) (get-buffer-create "*sweep code*"))
               (roost--show-waiting (gethash (roost-sweep--key state) roost--tasks))
               (select-window (get-buffer-window buffer))))
    (set-buffer buffer)
    (unless make (funcall (roost-sweep--view view :mode)))
    (when-let* ((setup (roost-sweep--view view :setup))) (funcall setup state))
    (roost-sweep--at-width width
      (funcall (roost-sweep--view view :render)))
    (when-let* ((find (roost-sweep--view view :point))
                (place (funcall find state)))
      (goto-char place)
      (dolist (window (get-buffer-window-list buffer))
        (set-window-point window place)))
    buffer))

(defun roost-sweep--layout (layout)
  "LAYOUT, from `roost-sweep--draw', as text."
  (pcase layout
    ('none "in no window")
    ('selected "in the window you are in")
    ('beside "beside its terminal")
    ('other "beside the window you are in")
    ('both "in two windows")))

(defun roost-sweep--text (&optional view)
  "The current buffer's text, without properties.
With what else VIEW reads as, if it says."
  (concat (buffer-substring-no-properties (point-min) (point-max))
          (when-let* ((reads (and view (roost-sweep--view view :reads))))
            (funcall reads))))

(defun roost-sweep--button-starts ()
  "The buttons in the current buffer, each (LABEL OCCURRENCE . START).
OCCURRENCE counts the buttons before it with the same label."
  (let (found (pos (point-min)))
    (while (< (setq pos (next-single-char-property-change pos 'button)) (point-max))
      (when (get-char-property pos 'button)
        (let* ((end (next-single-char-property-change pos 'button))
               (label (buffer-substring-no-properties pos end)))
          (push (cons label (cons (cl-count label found :key #'car :test #'equal) pos)) found)
          (setq pos end))))
    (nreverse found)))

(defun roost-sweep--buttons ()
  "The buttons in the current buffer, each (LABEL . OCCURRENCE)."
  (mapcar (lambda (button) (cons (car button) (cadr button))) (roost-sweep--button-starts)))

(defun roost-sweep--keys ()
  "The keys the current buffer's mode binds, each (KEY . COMMAND).
Those of Roost's modes: its own, then those it derives from while they
are Roost's, and Roost's minor modes that are on in this buffer alone,
as over an image.  The keys of the others, such as `special-mode' or
`text-mode', are left out: what they do depends on Emacs and its
setup, such as the word list `text-mode''s C-M-i completes from.
Mouse events are left out too, and keys whose commands switch global
modes, which roost-test.el covers.  A prefix key, such as the draft's
C-c, counts for the keys after it."
  (let (found)
    (cl-labels ((walk (map prefix)
                  (map-keymap-internal
                   (lambda (event binding)
                     (when (and (not (consp event))
                                (not (and (symbolp event)
                                          (string-match-p "mouse\\|menu-bar\\|remap"
                                                          (symbol-name event)))))
                       (let ((key (vconcat prefix (vector event))))
                         (cond ((keymapp binding) (walk binding key))
                               ((and (symbolp binding) (commandp binding)
                                     (not (memq binding '(roost-task-panel-mode roost-sidebar-mode)))
                                     (not (assoc key found)))
                                (push (cons key binding) found))))))
                   map)))
      (pcase-dolist (`(,mode . ,map) minor-mode-map-alist)
        (when (and (string-prefix-p "roost-" (symbol-name mode)) (local-variable-p mode)
                   (symbol-value mode))
          (walk map nil)))
      (let ((mode major-mode))
        (while (and mode (string-prefix-p "roost-" (symbol-name mode)))
          (walk (symbol-value (derived-mode-map-name mode)) nil)
          (setq mode (get mode 'derived-mode-parent)))))
    (nreverse found)))

(defun roost-sweep--view-clicks (view)
  "The clicks VIEW says to try in the current buffer, each (POS . COMMAND).
What mouse-1 runs at each of its :clicks."
  (when-let* ((places (roost-sweep--view view :clicks)))
    (seq-keep (lambda (pos)
                (when-let* ((command (key-binding [mouse-1] t nil pos))
                            ((commandp command)))
                  (cons pos command)))
              (funcall places))))

(defun roost-sweep--do (action)
  "Do ACTION in the current buffer: (button LABEL . N) or (key KEY . COMMAND).
Or (click POS . COMMAND), a click there from another window, if the
frame has one: a click selects nothing.  A key is typed in the buffer's
window.  Return nil, or the error it ended in when that is a Lisp error."
  (condition-case err
      (progn
        (pcase action
          (`(button ,label . ,n)
           ;; Found by its property: the same words can be plain text too.
           (goto-char (or (cddr (seq-find (lambda (button) (equal (cons (car button) (cadr button))
                                                                   (cons label n)))
                                          (roost-sweep--button-starts)))
                          (error "No button %S here" label)))
           (push-button (point)))
          (`(key ,key . ,command)
           (when-let* ((window (get-buffer-window)))
             (select-window window))
           (let ((last-command-event (aref key (1- (length key))))
                 (last-nonmenu-event (aref key (1- (length key))))
                 (this-command command)
                 (current-prefix-arg nil))
             (call-interactively command nil key)))
          (`(click ,pos . ,command)
           (let* ((window (or (get-buffer-window) (error "No window to click in")))
                  (click (list 'mouse-1 (list window pos '(0 . 0) 0)))
                  (last-input-event click)
                  (last-nonmenu-event click))
             (when-let* ((other (seq-find (lambda (other) (not (eq other window))) (window-list))))
               (select-window other))
             (with-current-buffer (window-buffer (selected-window))
               (call-interactively command nil (vector click))))))
        nil)
    ((user-error quit roost-sweep-outside beginning-of-buffer end-of-buffer) nil)
    (error err)))

(defun roost-sweep--try (view state width actions)
  "Draw VIEW for STATE at WIDTH and do ACTIONS.
Return a plist: :text, the view's text after them; :error, from the
first action that ended in a Lisp error; :outside, when an action
reached outside the view, opened a buffer or showed another; :redrawn,
the text after drawing the view again; and :actions, the buttons and
keys there are then."
  (roost-sweep--world
    (save-window-excursion
      (let* ((existing (buffer-list))
             (buffer (roost-sweep--draw view state width))
             ;; Buffers the drawing made are the view's.
             (before (buffer-list))
             (window (selected-window))
             error)
        (unwind-protect
            (roost-sweep--at-width width
              (dolist (action actions)
                (when (buffer-live-p buffer)
                  (set-buffer buffer)
                  (unless error (setq error (roost-sweep--do action)))))
              (let ((outside (or roost-sweep--effects
                                 (not (buffer-live-p buffer))
                                 (not (eq (window-buffer window) buffer))
                                 ;; Those named with a space are Roost's scratch.
                                 (seq-remove (lambda (new) (string-prefix-p " " (buffer-name new)))
                                             (cl-set-difference (buffer-list) before)))))
                (if (not (buffer-live-p buffer))
                    (list :error error :outside outside)
                  (set-buffer buffer)
                  (let ((text (roost-sweep--text view)))
                    (funcall (roost-sweep--view view :render))
                    (list :text text :error error :outside outside
                          :redrawn (roost-sweep--text view)
                          :actions (append (mapcar (lambda (b) (cons 'button b)) (roost-sweep--buttons))
                                           (mapcar (lambda (k) (cons 'key k)) (roost-sweep--keys))
                                           (mapcar (lambda (c) (cons 'click c))
                                                   (roost-sweep--view-clicks view))))))))
          (dolist (new (buffer-list))
            (unless (memq new existing) (kill-buffer new))))))))

(defun roost-sweep--clicks (state)
  "The clicks on STATE's task in the current buffer, each (EVENT POS . COMMAND).
A task's row binds the mouse with a keymap of its own.  Buttons are left
out: the other rules press them."
  (let ((key (roost-sweep--key state)) (pos (point-min)) found)
    (while (< pos (point-max))
      (let ((map (or (get-char-property pos 'keymap) (get-char-property pos 'local-map))))
        (when (and (keymapp map) (not (get-char-property pos 'button))
                   (equal (get-text-property pos 'roost-task) key))
          (dolist (event '(mouse-1 mouse-2 mouse-3))
            (let ((command (lookup-key map (vector event))))
              (when (and (commandp command) (not (assq event found)))
                (push (cons event (cons pos command)) found))))))
      ;; Rows side by side share their keymap: each has its task.
      (setq pos (min (next-single-char-property-change pos 'keymap)
                     (next-single-char-property-change pos 'local-map)
                     (next-single-char-property-change pos 'roost-task))))
    (nreverse found)))

(defun roost-sweep--click (view state width layout click gone)
  "Draw VIEW for STATE at WIDTH in LAYOUT, and CLICK, from `roost-sweep--clicks'.
With GONE, STATE's task is no longer listed by then, as when a host
dropped it since the view was drawn.  Return a plist: :asked, the
questions asked, and :reached, what else it reached outside the view,
each (FUNCTION ARGS...); :refused, the `user-error' saying why it
couldn't; and :error, a Lisp error."
  (roost-sweep--world
    (save-window-excursion
      (let ((buffer (roost-sweep--draw view state width layout)))
        (unwind-protect
            (pcase-let* ((`(,event ,pos . ,command) click)
                         (window (get-buffer-window buffer))
                         (click (list event (list window pos '(0 . 0) 0)))
                         (refused nil)
                         (error nil))
              (when gone (remhash (roost-sweep--key state) roost--tasks))
              ;; As the command loop runs it: in the buffer of the window
              ;; you are in, which needn't be the one clicked; and in a
              ;; frame that shows menus, as a click's choices are.
              (with-current-buffer (window-buffer (selected-window))
                (cl-letf (((symbol-function 'display-popup-menus-p) (lambda (&rest _) t)))
                  (let ((last-input-event click) (last-nonmenu-event click))
                    (condition-case err
                        (roost-sweep--at-width width
                          (call-interactively command nil (vector click)))
                      (user-error (setq refused (error-message-string err)))
                      ((quit roost-sweep-outside) nil)
                      (error (setq error err))))))
              (list :asked (seq-filter (lambda (effect) (memq (car effect) roost-sweep--questions))
                                       roost-sweep--effects)
                    :reached (seq-remove (lambda (effect) (memq (car effect) roost-sweep--questions))
                                         roost-sweep--effects)
                    :refused refused
                    :error error))
          (kill-buffer buffer))))))

(defun roost-sweep--describe (action)
  "ACTION, from `roost-sweep--do', as text."
  (pcase action
    (`(button ,label . ,_) (format "button %S" label))
    (`(key ,key . ,command) (format "%s (%s)" (key-description key) command))
    (`(click ,pos . ,command) (format "a click at %d (%s)" pos command))))

;;;; Rules

(defun roost-sweep--check-drawing (view state width)
  "Problems drawing VIEW for STATE at WIDTH: errors, redraws, windows."
  (let (problems texts)
    (dolist (layout (roost-sweep--view view :layouts))
      (condition-case err
          (roost-sweep--world
            (save-window-excursion
              (let ((buffer (roost-sweep--draw view state width layout)))
                (unwind-protect
                    (let ((text (roost-sweep--text view)) (point (point)))
                      (roost-sweep--at-width width
                        (funcall (roost-sweep--view view :render)))
                      (unless (equal text (roost-sweep--text view))
                        (push (format "drawing it again changes it, shown %s" (roost-sweep--layout layout))
                              problems))
                      (unless (= point (point))
                        (push (format "drawing it again moves point from %d to %d" point (point)) problems))
                      (push (cons layout text) texts))
                  (kill-buffer buffer)))))
        (error (push (format "drawing it fails, shown %s: %S" (roost-sweep--layout layout) err) problems))))
    ;; Drawn in no window, a view that fits its window has another width.
    (when (roost-sweep--view view :sized)
      (setq texts (assq-delete-all 'none texts)))
    (let ((first (cdar (last texts))))
      (dolist (entry texts)
        (unless (equal (cdr entry) first)
          (push (format "it draws differently shown %s than %s"
                        (roost-sweep--layout (car entry)) (roost-sweep--layout (caar (last texts))))
                problems))))
    problems))

(defun roost-sweep--check-actions (view state width)
  "Problems with the buttons and keys of VIEW for STATE at WIDTH."
  (let* ((start (roost-sweep--try view state width nil))
         (original (plist-get start :text))
         problems)
    (dolist (action (plist-get start :actions))
      (let* ((result (roost-sweep--try view state width (list action)))
             (name (roost-sweep--describe action)))
        (cond
         ((plist-get result :error)
          (push (format "%s fails: %S" name (plist-get result :error)) problems))
         ((or (plist-get result :outside) (equal (plist-get result :text) original)))
         ((not (equal (plist-get result :text) (plist-get result :redrawn)))
          (push (format "%s changes the view, and a redraw undoes it" name) problems))
         ((not (seq-some (lambda (back)
                           (let ((undone (roost-sweep--try view state width (list action back))))
                             (and (not (plist-get undone :outside))
                                  (not (plist-get undone :error))
                                  (equal (plist-get undone :text) original))))
                         (plist-get result :actions)))
          (push (format "%s changes the view, and nothing changes it back" name) problems)))))
    problems))

(defun roost-sweep--check-clicks (view state width)
  "Problems clicking on STATE's task in VIEW at WIDTH, there or gone since.
From the window it is in, or the one beside it, as from a terminal."
  (let ((clicks (roost-sweep--world
                  (save-window-excursion
                    (let ((buffer (roost-sweep--draw view state width)))
                      (prog1 (roost-sweep--clicks state) (kill-buffer buffer))))))
        problems)
    (pcase-dolist (`(,event ,_ . ,command) clicks)
      (dolist (layout '(selected other))
        (dolist (gone '(nil t))
          (let* ((result (roost-sweep--click view state width layout (assq event clicks) gone))
                 (name (format "%s (%s) on %s, %s," event command
                               (if gone "the row of a task gone since" "its row")
                               (roost-sweep--layout layout))))
            (cond ((plist-get result :error)
                   (push (format "%s fails: %S" name (plist-get result :error)) problems))
                  ((not (or (plist-get result :asked) (plist-get result :reached)
                            (plist-get result :refused)))
                   (push (format "%s does nothing, and says nothing" name) problems)))
            (dolist (asked (plist-get result :asked))
              (push (format "%s asks %S" name (if (stringp (cadr asked)) (cadr asked) (car asked)))
                    problems))))))
    (nreverse problems)))

(defun roost-sweep--check-hover (view state width)
  "Problems hovering over STATE's row in VIEW at WIDTH, a sidebar.
Each row without a button of its own, which is every row but the
current task's and that one where it can't end with its button, shows
its button while the mouse is over it: over its status, in the window under the mouse alone, keeping
the row's width; its click shows that task's actions; a redraw keeps
it; and it goes once the mouse leaves the window."
  (let (problems)
    (dolist (layout '(selected both))
      (roost-sweep--world
        (save-window-excursion
          (let* ((buffer (roost-sweep--draw view state width layout))
                 (row (roost-sweep--row state))
                 (help (and row (get-text-property row 'help-echo)))
                 (windows (get-buffer-window-list buffer))
                 (window (car windows))
                 (place (roost-sweep--layout layout))
                 (shown (lambda ()
                          (let* ((row (roost-sweep--row state))
                                 (end (save-excursion (goto-char row) (line-end-position)))
                                 (overlay (seq-find (lambda (o) (overlay-get o 'display)) (overlays-in row end))))
                            (and overlay
                                 (cons overlay (concat (buffer-substring-no-properties row (overlay-start overlay))
                                                       (overlay-get overlay 'display)
                                                       (overlay-get overlay 'after-string))))))))
            (unwind-protect
                (if (not (and row (get-text-property row 'roost-row-hover) (functionp help)))
                    ;; Nothing to hover is right only on the current task's
                    ;; row, and only when the row ends with its button.
                    (when (and row (not (and (roost--current-task-p
                                              (gethash (roost-sweep--key state) roost--tasks))
                                             (text-property-any row (save-excursion (goto-char row)
                                                                                    (line-end-position))
                                                                'keymap roost--row-menu-map))))
                      (push (format "its row, shown %s, has no button for the mouse" place) problems))
                  (let ((width (save-excursion (goto-char row)
                                               (string-width (buffer-substring row (line-end-position))))))
                    (condition-case err
                        (progn
                          (funcall help window buffer row)
                          (pcase-let ((`(,overlay . ,text) (funcall shown)))
                            (cond
                             ((not overlay) (push (format "hovering, shown %s, shows no button" place) problems))
                             (t
                              (unless (eq (overlay-get overlay 'window) window)
                                (push (format "hovering, shown %s, shows its button in another window" place)
                                      problems))
                              (unless (= (string-width text) width)
                                (push (format "hovering, shown %s, makes the row %d columns, not %d"
                                              place (string-width text) width)
                                      problems))
                              (let* ((display (overlay-get overlay 'after-string))
                                     (at (1- (length display))))
                                (unless (and (eq (get-text-property at 'keymap display) roost--row-menu-map)
                                             (equal (get-text-property at 'roost-task display)
                                                    (roost-sweep--key state)))
                                  (push (format "hovering, shown %s, shows a button not for this task" place)
                                        problems))
                                ;; Clicked, as Emacs gives a click on a string.
                                (let ((click (list 'mouse-1 (list window row '(0 . 0) 0 (cons display at)))))
                                  (condition-case err
                                      (roost-dashboard-mouse-menu click)
                                    (roost-sweep-outside
                                     (unless (eq (cadr err) 'popup-menu)
                                       (push (format "its button, shown %s, reaches %s" place (cadr err))
                                             problems)))
                                    (error (push (format "its button, shown %s, fails: %S" place err) problems)))))
                              (roost-sweep--at-width width (funcall (roost-sweep--view view :render)))
                              (unless (funcall shown)
                                (push (format "a redraw, shown %s, hides the button under the mouse" place)
                                      problems))
                              (cl-letf (((symbol-function 'mouse-pixel-position)
                                         (lambda () (cons (selected-frame) (cons -50 10)))))
                                (roost--row-hover-check (list nil 0) 0.25))
                              (when (or (funcall shown) roost--row-hover-timer)
                                (push (format "leaving, shown %s, keeps the button" place) problems))))))
                      (error (push (format "hovering, shown %s, fails: %S" place err) problems)))))
              (roost--row-hover-hide)
              (kill-buffer buffer))))))
    (delete-dups (nreverse problems))))

(defun roost-sweep--check-named-keys (view state width)
  "Problems with the keys VIEW for STATE at WIDTH tells you to press.
Each key in what to do next must be bound there to a command that
applies to the task."
  (roost-sweep--world
    (save-window-excursion
      (let ((buffer (roost-sweep--draw view state width)) problems)
        (unwind-protect
            (let ((task (gethash (roost-sweep--key state) roost--tasks))
                  (pos (point-min)))
              (while (setq pos (roost-sweep--face-span pos 'roost-key))
                (let* ((key (buffer-substring-no-properties (car pos) (cdr pos)))
                       (command (ignore-errors (keymap-lookup (current-local-map) key))))
                  (cond ((not (commandp command))
                         (push (format "it names %s, which is not bound there" key) problems))
                        ((and task (not (get-char-property (car pos) 'button))
                              (not (roost--action-applies-p task command)))
                         (push (format "it names %s, but %s doesn't apply to the task" key command)
                               problems)))
                  (setq pos (cdr pos))))
              ;; A click on a key it names, or the words with it, runs what
              ;; the key runs there.
              (setq pos (point-min))
              (while (setq pos (text-property-not-all pos (point-max) 'roost-key-command nil))
                (let* ((end (next-single-property-change pos 'roost-key-command nil (point-max)))
                       (words (buffer-substring-no-properties pos end))
                       (key (seq-find #'roost--key-at-p (number-sequence pos (1- end))))
                       (command (get-text-property pos 'roost-key-command)))
                  (cond ((not key)
                         (push (format "a click on %S runs %s, but it names no key" words command) problems))
                        ((not (eq command (keymap-lookup (current-local-map)
                                                         (buffer-substring-no-properties
                                                          key (or (seq-find (lambda (at) (not (roost--key-at-p at)))
                                                                            (number-sequence key (1- end)))
                                                                  end)))))
                         (push (format "a click on %S runs %s, not what its key runs" words command) problems)))
                  (setq pos end))))
          (kill-buffer buffer))
        problems))))

(defun roost-sweep--check-key-clicks (view state width)
  "Problems clicking the keys VIEW names for STATE at WIDTH, there or gone since.
As from the window beside it, where a terminal is."
  (let ((spans (roost-sweep--world
                 (save-window-excursion
                   (let ((buffer (roost-sweep--draw view state width)) (pos (point-min)) found)
                     (while (setq pos (text-property-not-all pos (point-max) 'roost-key-command nil))
                       (let ((end (next-single-property-change pos 'roost-key-command nil (point-max))))
                         (push (cons pos (buffer-substring-no-properties pos end)) found)
                         (setq pos end)))
                     (kill-buffer buffer)
                     (nreverse found)))))
        problems)
    (pcase-dolist (`(,pos . ,words) spans)
      (dolist (gone '(nil t))
        (when-let* ((failure (plist-get (roost-sweep--click view state width 'other
                                                            (cons 'mouse-1 (cons pos #'roost-click-key)) gone)
                                        :error)))
          (push (format "a click on %S%s fails: %S" words (if gone ", of a task gone since," "") failure)
                problems))))
    (nreverse problems)))

(defun roost-sweep--check-plain-faces (view state width)
  "Problems with the faces of VIEW for STATE at WIDTH, which Emacs doesn't fontify.
A buffer named with a leading space goes without Font Lock, so
`font-lock-face' alone shows nothing there."
  (roost-sweep--world
    (save-window-excursion
      (let ((buffer (roost-sweep--draw view state width)) (pos (point-min)) problems)
        (while (setq pos (text-property-not-all pos (point-max) 'font-lock-face nil))
          (let ((end (next-single-property-change pos 'font-lock-face nil (point-max))))
            (unless (get-text-property pos 'face)
              (push (format "%S has `font-lock-face' alone" (buffer-substring-no-properties pos end)) problems))
            (setq pos end)))
        (kill-buffer buffer)
        problems))))

(defun roost-sweep--check-decoration (view state width)
  "Problems with what `roost-decorate' draws on VIEW for STATE at WIDTH.
It may add colours and say where things show, and no more: the text is
the same with it and without, so a terminal with few colours, and
whoever turns it off, reads the same words."
  (let ((drawn (lambda (decorated)
                 (let (text tinted)
                   (roost-sweep--world
                     (save-window-excursion
                       (cl-letf (((symbol-function 'roost--decorated-p) (lambda () decorated))
                                 ;; Batch Emacs has no colours to mix.
                                 ((symbol-function 'roost--mix)
                                  (lambda (&rest _) (and decorated "#123456"))))
                         (let ((roost-decorate decorated)
                               (buffer (roost-sweep--draw view state width)))
                           (setq text (roost-sweep--text)
                                 tinted (text-property-any (point-min) (point-max) 'roost-tint t))
                           (kill-buffer buffer)))))
                   (cons text tinted)))))
    (pcase-let ((`(,plain . ,_) (funcall drawn nil))
                (`(,decorated . ,marked) (funcall drawn t)))
      (delq nil
            (list (unless (equal plain decorated)
                    (format "decorated, its text differs: %S, not %S"
                            (roost-sweep--difference decorated plain) (roost-sweep--difference plain decorated)))
                  ;; The mark that says what to tint is taken off once it has.
                  (when marked "it keeps a mark of what to tint"))))))

(defun roost-sweep--difference (text other)
  "The line of TEXT where it first differs from OTHER."
  (let ((mine (split-string text "\n")) (theirs (split-string other "\n")))
    (while (and mine theirs (equal (car mine) (car theirs)))
      (setq mine (cdr mine) theirs (cdr theirs)))
    (car mine)))

(defun roost-sweep--project-row-failure (label key)
  "The Lisp error from KEY on the sidebar's row LABEL for a new task, or nil.
KEY is a key sequence, or the name of a mouse event."
  (roost-sweep--world
    (save-window-excursion
      (let ((buffer (roost-sweep--draw 'sidebar "running" nil)))
        (unwind-protect
            (progn
              (goto-char (point-min))
              (search-forward label)
              (forward-line 0)
              (set-window-point (selected-window) (point))
              (let* ((click (and (symbolp key) (list key (list (selected-window) (point) '(0 . 0) 0))))
                     (command (key-binding (if click (vector key) key) t nil (point)))
                     (last-nonmenu-event (or click last-nonmenu-event)))
                (roost-sweep--do (cons 'key (cons (if click (vector click) key) command)))))
          (when (buffer-live-p buffer) (kill-buffer buffer))
          (when-let* ((draft (get-buffer roost--compose-buffer))) (kill-buffer draft)))))))

(defun roost-sweep--check-next-message (_view state _width)
  "Problems with what `roost-next-waiting' says on opening STATE's task.
Only for a task that waits, which it goes to, in echo areas narrow and
wide, and while Roost watches, when a key comes after \\`C-c ?', or doesn't."
  (roost-sweep--world
    (let ((task (gethash (roost-sweep--key state) roost--tasks))
          problems)
      (when (roost--waiting-p task)
        (pcase-dolist (`(,width . ,roost-watch-mode)
                       '((30) (50) (120) (30 . t) (50 . t) (120 . t)))
          (let* ((said (cl-letf (((symbol-function 'window-max-chars-per-line) (lambda (&rest _) width)))
                         (roost--next-message task)))
                 (head (concat (roost--display-status task) " · " (roost--field task 'name)))
                 (why (roost--waiting-reason task))
                 (pos 0))
            (when (string-search "\n" said)
              (push "it says more than one line" problems))
            (when (> (string-width said) width)
              (push (format "it is %d columns wide, in an echo area of %d" (string-width said) width) problems))
            (unless (or (string-prefix-p head said)
                        (and (string-suffix-p "…" said) (string-prefix-p (string-remove-suffix "…" said) head)))
              (push (format "it starts %S, not with its status and name, at %d" said width) problems))
            (when (and why (= width 120) (not (string-search (truncate-string-to-width why 8) said)))
              (push (format "it doesn't say why, %S, with room to" why) problems))
            (while (setq pos (text-property-any pos (length said) 'face 'roost-key said))
              (let* ((end (or (next-single-property-change pos 'face said) (length said)))
                     (named (substring-no-properties said pos end))
                     (key (string-remove-prefix "C-c ? " named)))
                (unless (or (equal (not roost-watch-mode) (equal key named))
                            ;; Cut short, in an echo area with no room for it.
                            (string-suffix-p "…" said))
                  (push (format "it names %s, %swatching" named (if roost-watch-mode "" "not ")) problems))
                (dolist (map (unless (and (string-prefix-p "C-c" key) (string-suffix-p "…" said))
                               (list roost-task-info-mode-map roost-dashboard-mode-map roost-sidebar-list-mode-map)))
                  (let ((command (keymap-lookup map key)))
                    (cond ((not (commandp command))
                           (push (format "it names %s, which a view doesn't bind" key) problems))
                          ((not (roost--action-applies-p task command))
                           (push (format "it names %s, but %s doesn't apply to the task" key command) problems)))))
                (setq pos end))))))
      (delete-dups (nreverse problems)))))

(defun roost-sweep--gone (view state width actions way)
  "Draw VIEW for STATE at WIDTH, do ACTIONS, and have it go by WAY.
WAY is one of the view's :goes.  Return what is wrong then, or nil: a
Lisp error, its buffer still there, a window you had beside it gone,
or its frame, as if you had another one open."
  (roost-sweep--world
    (save-window-excursion
      (let* ((existing (buffer-list))
             (buffer (roost-sweep--draw view state width))
             ;; What you had beside it as it came: one that fills the
             ;; frame from the start has taken their windows already.
             (yours (delq nil (mapcar #'get-buffer '("*sweep elsewhere*" "*sweep code*"))))
             (deletable (symbol-function 'window-deletable-p))
             (deleting (symbol-function 'delete-frame))
             (alone (null (cdr (frame-list))))
             (frame (selected-frame))
             frame-deleted
             error)
        (unwind-protect
            (cl-letf* (;; Batch Emacs has one frame: as with another, a
                       ;; frame's only window can go, and its frame with it.
                       ((symbol-function 'window-deletable-p)
                        (lambda (&optional window &rest more)
                          (if (and alone (frame-root-window-p (window-normalize-window window)))
                              'frame
                            (apply deletable window more))))
                       ((symbol-function 'delete-frame)
                        (lambda (&rest args)
                          (if alone (setq frame-deleted t) (apply deleting args)))))
              (dolist (action actions)
                (when (and (buffer-live-p buffer) (not error))
                  (set-buffer buffer)
                  (setq error (roost-sweep--do action))))
              (unless error
                (setq error (condition-case err
                                (progn (funcall way state buffer) nil)
                              (error err))))
              (cond (error (format "fails: %S" error))
                    ((or frame-deleted (not (frame-live-p frame))) "deletes its frame")
                    ((buffer-live-p buffer) "leaves its buffer")
                    ((seq-find (lambda (mine) (not (get-buffer-window mine))) yours)
                     (format "takes the window of %s with it"
                             (buffer-name (seq-find (lambda (mine) (not (get-buffer-window mine))) yours))))))
          (dolist (new (buffer-list))
            (unless (memq new existing) (kill-buffer new))))))))

(defun roost-sweep--check-going (view state width)
  "Problems when VIEW for STATE at WIDTH goes, as its :goes say.
As it comes, and after each of its buttons, keys and clicks, and what
else it says to try: your windows beside it stay."
  (let ((actions (append (plist-get (roost-sweep--try view state width nil) :actions)
                         (roost-sweep--view view :also)))
        problems)
    (dolist (way (roost-sweep--view view :goes))
      (dolist (first (cons nil (mapcar #'list actions)))
        (when-let* ((problem (roost-sweep--gone view state width first way)))
          (push (format "%s%s %s"
                        (replace-regexp-in-string "\\`roost-sweep--\\|-" " " (symbol-name way))
                        (if first (format ", after %s," (roost-sweep--describe (car first))) "")
                        problem)
                problems))))
    (nreverse problems)))

(defun roost-sweep--face-span (pos face)
  "The next span from POS with FACE among its faces, as (START . END), or nil."
  (let ((start (roost-sweep--face-start pos face)))
    (when start
      (cons start (or (next-single-property-change start 'face) (point-max))))))

(defun roost-sweep--face-start (pos face)
  "The first position from POS whose faces include FACE, or nil."
  (catch 'found
    (while (< pos (point-max))
      (let ((faces (ensure-list (get-text-property pos 'face))))
        (when (memq face faces) (throw 'found pos)))
      (setq pos (next-single-property-change pos 'face nil (point-max))))
    nil))

(defun roost-sweep--run (rule views)
  "Problems RULE finds in each of VIEWS, for each state and width.
Return them as (PROBLEM . PLACES), PLACES naming the view, state and width."
  (let (problems)
    (dolist (view views)
      (dolist (state (roost-sweep--states view))
        (dolist (width (or (roost-sweep--view view :widths) '(nil)))
          (dolist (problem (and (roost-test--mine-p) (funcall rule view state width)))
            (let ((place (format "%s, %s%s" view state (if width (format " at %d" width) "")))
                  (entry (assoc problem problems)))
              (if entry
                  (unless (member place (cdr entry)) (setcdr entry (append (cdr entry) (list place))))
                (push (list problem place) problems)))))))
    (nreverse problems)))

(defun roost-sweep--report (problems)
  "Fail with PROBLEMS, from `roost-sweep--run', if there are any."
  (when problems
    (ert-fail
     (mapconcat (lambda (entry)
                  (let ((places (cdr entry)))
                    (format "%s\n  in %s%s" (car entry)
                            (string-join (seq-take places 4) "; ")
                            (if (length> places 4) (format "; and %d more" (- (length places) 4)) ""))))
                problems "\n"))))

;; The attempts you compare name the menu, which finishes the ones you
;; didn't merge.
(ert-deftest roost-sweep-attempts-name-the-menu ()
  (roost-sweep--world
    (save-window-excursion
      (let ((buffer (roost-sweep--draw 'attempts "first attempt" 100)))
        (unwind-protect
            (with-current-buffer buffer
              (should (string-search "? on an attempt shows the rest you can do with it" (buffer-string))))
          (kill-buffer buffer))))))

(ert-deftest roost-sweep-reaches-what-it-checks ()
  ;; A sweep that stopped finding buttons, or took every press for one
  ;; that reached outside, would pass without checking anything.
  (roost-test--isolated
   (let (buttons keys)
     (dolist (view (mapcar #'car roost-sweep--views))
       (dolist (state (roost-sweep--states view))
         (let ((start (roost-sweep--try view state (car (roost-sweep--view view :widths)) nil)))
           (dolist (action (plist-get start :actions))
             (pcase action
               (`(button ,label . ,_) (cl-pushnew label buttons :test #'equal))
               (`(key ,_ . ,command) (cl-pushnew (cons view command) keys :test #'equal)))))))
     ;; A narrow panel folds its prompts under a line of the latest one,
     ;; and its details under another.
     (dolist (label '("▸ Make the report show how much is lef…" "▸ Now flag the categories that are ove…"
                      "▸ Details" "Show the whole reply" "ledger.py" "notes.md" "#12" "#70"
                      "probe" "the report" "https://example.com/ci" "+" "conflicts with main"
                      "ledger.py:3"))
       (should (member label buttons)))
     (dolist (view (mapcar #'car roost-sweep--views))
       (let ((found (seq-filter (lambda (key) (eq (car key) view)) keys)))
         (if-let* ((commands (roost-sweep--view view :keys)))
             (dolist (command commands) (should (member (cons view command) found)))
           (should (length> found 6))))))
   (pcase-dolist (`(,view ,state ,width ,action)
                  '((panel "running" 40 (button "▸ Make the report show how much is lef…" . 0))
                    (panel "after a later prompt" 40 (button "▸ Now flag the categories that are ove…" . 0))
                    (panel "running" 40 (button "▸ Details" . 0))
                    (panel "running" 100 (button "Show the whole prompt" . 0))
                    (panel "after a later prompt" 100 (button "Show the whole prompt" . 0))
                    (panel "permission" 40 (button "Show the whole reply" . 0))
                    (search "running" nil (key [?\t] . roost-search-toggle))
                    ;; What an agent showed fills the frame, by a key or a
                    ;; click, and one of several steps to the next.
                    (image "shows an image" nil (key [?z] . roost-enlarge-image))
                    (image "shows an image" nil (click 1 . roost-enlarge-image))
                    (sheet "shows several images" nil (key [?\r] . roost-enlarge-image))
                    (sheet "shows several images" nil (click 3 . roost-enlarge-image))
                    (one-of-several "shows several images" nil (key [?n] . roost-next-image))
                    (one-of-several "shows several images" nil (key [?q] . roost-quit-image))))
     (let ((start (roost-sweep--try view state width nil))
           (changed (roost-sweep--try view state width (list action))))
       (should-not (plist-get changed :outside))
       (should-not (plist-get changed :error))
       (should-not (equal (plist-get changed :text) (plist-get start :text)))))
   ;; Each of those is in its own mode, a page's web view is made, and
   ;; each has the clicks the sweep tries, on each image and its name,
   ;; but a page, which takes its own.
   (pcase-dolist (`(,view ,state ,mode ,clicks)
                  '((image "shows an image" image-mode 1) (sheet "shows several images" roost-shown-sheet-mode 4)
                    (one-of-several "shows several images" image-mode 1)
                    (page "shows a page" roost-shown-page-mode 0)))
     (roost-sweep--world
       (save-window-excursion
         (let ((buffer (roost-sweep--draw view state nil)))
           (unwind-protect
               (progn
                 (should (eq major-mode mode))
                 (should (eq (window-buffer (selected-window)) buffer))
                 (should (= (length (window-list)) (if (eq view 'one-of-several) 1 3)))
                 (should (eq (and (roost--page-view) t) (eq view 'page)))
                 (should (= (length (roost-sweep--view-clicks view)) clicks)))
             (kill-buffer buffer))))))
   ;; A view that goes is found out: one that stayed, and one that took
   ;; a window with it.
   (should (equal (roost-sweep--gone 'image "shows an image" nil nil #'ignore) "leaves its buffer"))
   (should (equal (roost-sweep--gone 'image "shows an image" nil nil
                                     (lambda (_state buffer)
                                       (delete-window (get-buffer-window "*sweep code*"))
                                       (kill-buffer buffer)))
                  "takes the window of *sweep code* with it"))
   ;; Each list's rows open their task with a click, and show a menu.
   (dolist (view '(dashboard sidebar))
     (let ((clicks (roost-sweep--world
                     (save-window-excursion
                       (roost-sweep--draw view "running" nil)
                       (roost-sweep--clicks "running")))))
       (should (eq (cddr (assq 'mouse-1 clicks)) 'roost-dashboard-mouse-open))
       (should (assq 'mouse-3 clicks))
       ;; From beside the list too, the click reaches the task's host.
       (should (assq 'roost--request
                     (plist-get (roost-sweep--click view "running" nil 'other (assq 'mouse-1 clicks) nil)
                                :reached)))
       ;; Its task gone, it says so; the other button shows a menu.
       (should (plist-get (roost-sweep--click view "running" nil 'selected (assq 'mouse-1 clicks) t)
                          :refused))
       (should (assq 'popup-menu
                     (plist-get (roost-sweep--click view "running" nil 'selected (assq 'mouse-3 clicks) nil)
                                :reached)))))
   ;; A button is pressed, not the same words in plain text before it:
   ;; the prompt says "the report" too.
   (let ((link (roost-sweep--try 'panel "permission" 40 '((button "the report" . 0)))))
     (should (equal (cdr (assq 'browse-url (plist-get link :outside))) '("https://example.com/report"))))))

(ert-deftest roost-sweep-history-waits-on-you-as-the-views-say ()
  ;; The workload counts what waited on you from what hosts note of each
  ;; task, and Emacs's `turn': it must agree with what Roost shows.  A
  ;; task starting waits after a grace the history counts from its start.
  (roost-sweep--world
    (dolist (state (mapcar #'car roost-sweep--gallery))
      (let ((task (gethash (roost-sweep--key state) roost--tasks)))
        (unless (equal (roost--field task 'status) "starting")
          (should (equal (list state (and (roost--waiting-p task) t))
                         (list state (and (roost--history-waiting-p (roost--field task 'status) (roost--seen-p task)
                                                                    (roost--turn task))
                                          t)))))))))

(ert-deftest roost-sweep-views-draw-the-same-each-time ()
  :tags '(sliced)
  (roost-test--isolated
   (roost-sweep--report (roost-sweep--run #'roost-sweep--check-drawing (mapcar #'car roost-sweep--views)))))

(ert-deftest roost-sweep-buttons-and-keys-work-and-their-changes-go-back ()
  :tags '(sliced)
  (roost-test--isolated
   (roost-sweep--report (roost-sweep--run #'roost-sweep--check-actions (mapcar #'car roost-sweep--views)))))

(ert-deftest roost-sweep-what-an-agent-showed-goes-and-your-windows-stay ()
  :tags '(sliced)
  (roost-test--isolated
   (roost-sweep--report (roost-sweep--run #'roost-sweep--check-going
                                          (seq-filter (lambda (view) (roost-sweep--view view :goes))
                                                      (mapcar #'car roost-sweep--views))))))

(ert-deftest roost-sweep-decoration-changes-no-text ()
  :tags '(sliced)
  (roost-test--isolated
   (roost-sweep--report (roost-sweep--run #'roost-sweep--check-decoration (mapcar #'car roost-sweep--views)))))

(ert-deftest roost-sweep-clicks-never-ask ()
  :tags '(sliced)
  ;; A click that asked which task left the question open, hidden by a
  ;; completion popup once you clicked again, and every later open
  ;; waited behind it.
  (roost-test--isolated
   (roost-sweep--report (roost-sweep--run #'roost-sweep--check-clicks
                                          (seq-filter (lambda (view) (roost-sweep--view view :point))
                                                      (mapcar #'car roost-sweep--views))))))

(ert-deftest roost-sweep-named-keys-apply ()
  :tags '(sliced)
  ;; Only the task panel says what to do next.
  (roost-test--isolated
   (roost-sweep--report (roost-sweep--run #'roost-sweep--check-named-keys '(panel)))))

(ert-deftest roost-sweep-named-keys-can-be-clicked ()
  :tags '(sliced)
  (roost-test--isolated
   (roost-sweep--report (roost-sweep--run #'roost-sweep--check-key-clicks '(panel)))))

(ert-deftest roost-sweep-a-sidebar-row-shows-its-button-on-hover ()
  :tags '(sliced)
  (roost-test--isolated
   (roost-sweep--report (roost-sweep--run #'roost-sweep--check-hover '(sidebar)))))

(ert-deftest roost-sweep-a-narrow-sidebar-hides-no-status ()
  "At any width, each task's row fits, and ends in its status or its mark."
  (roost-test--isolated
   (roost-sweep--populate)
   (let ((roost--name-counts (roost--count-names)))
     (dolist (width '(12 16 20 24 30 44))
       (dolist (state (mapcar #'car roost-sweep--gallery))
         (let* ((task (gethash (roost-sweep--key state) roost--tasks))
                (attention (roost--attention-status task))
                (mark (roost--status-mark attention (roost--waiting-p task)))
                (row (substring-no-properties (roost--sidebar-row task width))))
           (ert-info ((format "%s at %d: %S" state width row))
             (should (<= (string-width row) width))
             (if mark
                 (should (or (string-suffix-p (concat " " (roost--quieted task (roost--display-status task))) row)
                             (string-suffix-p (concat " " mark) row)))
               ;; Only what neither needs you nor works goes without.
               (should (member attention '("idle" "stopped" "merged" "offline" "exited")))
               (should-not (roost--waiting-p task))))))))))

(ert-deftest roost-sweep-the-sidebar-needs-no-font-lock ()
  :tags '(sliced)
  (roost-test--isolated
   (roost-sweep--report (roost-sweep--run #'roost-sweep--check-plain-faces '(sidebar)))))

;; Not `sliced': one sidebar, drawn twice.
(ert-deftest roost-the-sidebar-rules-its-headings ()
  ;; A hairline under each project's heading and under "Start a task in",
  ;; as the dashboard has under its headings, and under no task's row; none
  ;; where `roost-decorate' is off.
  (roost-test--isolated
   (let ((ruled (lambda (decorated)
                  (let (headings rows)
                    (roost-sweep--world
                      (save-window-excursion
                        (cl-letf (((symbol-function 'roost--decorated-p) (lambda () decorated))
                                  ((symbol-function 'roost--mix)
                                   (lambda (&rest _) (and decorated "#123456"))))
                          (let ((roost-decorate decorated)
                                (buffer (roost-sweep--draw 'sidebar "running" 30)))
                            (goto-char (point-min))
                            (while (not (eobp))
                              (let ((rule (and (string-search ":underline"
                                                              (format "%S" (get-text-property (point) 'face)))
                                               t)))
                                (cond ((looking-at "[^ \n].* · \\|Start a task in") (push rule headings))
                                      ((get-text-property (point) 'roost-task) (push rule rows))))
                              (forward-line 1))
                            (kill-buffer buffer)))))
                    (list headings rows)))))
     (pcase-let ((`(,headings ,rows) (funcall ruled t)))
       (should (> (length headings) 2))
       (should (seq-every-p #'identity headings))
       (should rows)
       (should-not (seq-some #'identity rows)))
     (should-not (seq-some #'identity (car (funcall ruled nil)))))))

(ert-deftest roost-sweep-rows-for-a-new-task-keep-to-their-keys ()
  ;; They have keys of their own, over the task keys of the sidebar's.
  (roost-test--isolated
   (let ((keys (roost-sweep--world
                 (save-window-excursion
                   (let ((buffer (roost-sweep--draw 'sidebar "running" nil)))
                     (prog1 (mapcar #'car (roost-sweep--keys)) (kill-buffer buffer))))))
         problems)
     (should (length> keys 6))
     (dolist (label '("local · budget" "Other directory"))
       (dolist (key (append keys '(mouse-1 mouse-3)))
         (when-let* ((failure (roost-sweep--project-row-failure label key)))
           (push (format "%s on %S fails: %S" (if (symbolp key) key (key-description key)) label failure)
                 problems))))
     (should-not problems))))

(ert-deftest roost-sweep-n-says-where-it-went-and-why ()
  :tags '(sliced)
  (roost-test--isolated
   (roost-sweep--report (roost-sweep--run #'roost-sweep--check-next-message '(echo)))
   ;; It looked at tasks of each kind that wait.
   (roost-sweep--world
     (dolist (state '("permission" "stuck starting" "ready, reviewing" "crashed" "failed turn"
                      "conflicts with main" "pull request to merge" "pull request with comments"))
       (should (roost--waiting-p (gethash (roost-sweep--key state) roost--tasks)))))))

;;;; Cost

(defconst roost-sweep--fleet-states
  '("permission" "pull request open" "ready, committed" "large change" "running")
  "The gallery states a fleet's tasks take in turn.
A reply, changed files, a pull request, a large change and a prompt.")

(defun roost-sweep--fleet-id (index)
  "The ID of the fleet's task INDEX."
  (format "%016x" (+ #x1000 index)))

(defun roost-sweep--fleet (count)
  "Cache COUNT tasks, as many in each of `roost-sweep--fleet-states'.
Of each ten, four are on host \"lab\" and the rest on \"dev\"; one has
the name of the task before it, in its project on its host, and another
that of one on the other host, so tasks are told apart by their IDs and
hosts.  They are cached out of order, for the task list's sort to do,
so COUNT must not be a multiple of 37."
  (let ((states roost-sweep--fleet-states))
    (dotimes (n count)
      (let* ((index (mod (* n 37) count))
             (named (if (memq (mod index 10) '(7 9)) (1- index) index))
             (fields (cdr (assoc (nth (mod index (length states)) states) roost-sweep--gallery)))
             (id (roost-sweep--fleet-id index)))
        (roost--cache-task (if (memq (mod index 10) '(1 3 5 9)) "lab" "dev")
                           (append (copy-tree fields)
                                   `((id . ,id) (name . ,(format "%s %d" (nth (mod named (length states)) states)
                                                                 named))
                                     (repo . "/home/user/ledger")
                                     (startedAt . ,(format "2026-10-01T%02d:%02d:00Z" (/ index 60) (mod index 60)))
                                     (size . ,(roost-sweep--size (alist-get 'files fields))))
                                   (roost-test--task id)))))))

(defun roost-sweep--allocated (function)
  "How much calling FUNCTION allocates: conses, vector cells and string characters.
As it does a second time, past what it sets up or loads the first."
  (funcall function)
  (let ((before (memory-use-counts)))
    (funcall function)
    (let ((after (memory-use-counts)))
      (apply #'+ (mapcar (lambda (n) (- (nth n after) (nth n before))) '(0 2 4))))))

(defun roost-sweep--costs (count)
  "What the task list and each view allocate with a fleet of COUNT tasks.
As (WHAT . AMOUNT)."
  (roost-sweep--world
    (clrhash roost--tasks)
    (clrhash roost--errors)
    (setq roost--notes nil)
    (roost-sweep--fleet count)
    (let ((tasks (roost-tasks))
          (costs (list (cons "The task list" (roost-sweep--allocated #'roost-tasks)))))
      (with-temp-buffer
        (roost-sidebar-list-mode)
        (push (cons "The sidebar" (roost-sweep--allocated #'roost--render-sidebar)) costs))
      (with-temp-buffer
        (roost-dashboard-mode)
        (push (cons "The dashboard" (roost-sweep--allocated #'roost--render-dashboard)) costs))
      (with-temp-buffer
        (roost-task-info-mode)
        ;; One with a reply and changed files.
        (setq roost--buffer-task-key (list "dev" (roost-sweep--fleet-id 0)))
        (push (cons "A task panel" (roost-sweep--allocated #'roost--render-task-info)) costs))
      ;; A tab for each task, in the last task's, which is the one found last.
      (let ((roost-workspace 'tab-bar)
            (original-tab-bar-mode tab-bar-mode))
        (unwind-protect
            (progn
              (tab-bar-mode 1)
              (dolist (task tasks)
                (tab-bar-new-tab)
                (tab-bar-rename-tab (roost--tab-name task)))
              (with-temp-buffer
                (setq default-directory "/")
                (should (equal (roost--task-at-point) (car (last tasks))))
                (push (cons "Finding the task of a tab" (roost-sweep--allocated #'roost--task-at-point))
                      costs)))
          (while (cdr (roost--tabs)) (tab-bar-close-tab))
          (unless original-tab-bar-mode (tab-bar-mode -1))))
      (nreverse costs))))

(ert-deftest roost-sweep-costs-grow-no-faster-than-the-tasks ()
  ;; Each row of the sidebar and dashboard, and each task when finding
  ;; the one whose tab you are in, sorted every task: with 39, a sidebar
  ;; redraw took 81 ms, 67 of them collecting garbage.  Measured by what
  ;; is allocated, the same on any machine: eight times the tasks allocate
  ;; about eight times as much when the cost is linear, and 64 times when
  ;; quadratic.  Each row looking through every task once more, as for
  ;; another with its name, comes to about 15.
  (roost-test--isolated
   (let ((few (roost-sweep--costs 25)) (many (roost-sweep--costs 200)) problems)
     (pcase-dolist (`(,what . ,cost) few)
       (let ((ratio (/ (float (alist-get what many nil nil #'equal)) cost)))
         (when (>= ratio 12)
           (push (format "%s allocates %.1f times as much for 200 tasks as for 25" what ratio) problems))))
     (should-not problems))))

;;;; Your own buffers

;; The commands that quote what you are looking at read buffers Roost
;; doesn't make, which can be in states of their own.  For each command
;; in each state of `roost-sweep--buffers':
;;
;; - It quotes, or says why it can't (`user-error'); it never ends in a
;;   Lisp error, nor connects to a host TRAMP isn't connected to.
;; - It names the file the text is from, and the lines where the text
;;   is in the whole of that file, as an agent reading it counts them.
;; - The text it quotes is the region's.
;; - Your buffer is as it was: its text, point, mark and narrowing.

(defconst roost-sweep--code
  "import os\n\n\ndef f():\n    x = 1\n    return x\n\n\ndef g():\n    return 2\n"
  "The code the states of `roost-sweep--buffers' quote.")

(defun roost-sweep--write (file text &optional coding)
  "Write TEXT to FILE, making its directory, with CODING if given."
  (make-directory (file-name-directory file) t)
  (let ((coding-system-for-write (or coding 'utf-8-unix)))
    (write-region text nil file nil 'silent)))

(defun roost-sweep--places ()
  "Make the files the states of `roost-sweep--buffers' visit; return where.
A plist: :project, a checkout with code, prose and Org notes in it;
:worktree, a task's worktree; :loose, a directory outside any checkout."
  (let* ((top (file-name-as-directory (file-truename (make-temp-file "roost-buffers" t))))
         (project (expand-file-name "ledger/" top))
         (worktree (expand-file-name "worktrees/fix-auth/" top))
         (loose (expand-file-name "loose/" top)))
    (make-directory (expand-file-name ".git" project) t)
    (roost-sweep--write (expand-file-name "src/a.py" project) roost-sweep--code)
    (roost-sweep--write (expand-file-name "src/end.py" project) (string-trim-right roost-sweep--code))
    (roost-sweep--write (expand-file-name "src/crlf.py" project) roost-sweep--code 'utf-8-dos)
    (roost-sweep--write (expand-file-name "notes.txt" project)
                        "Ideas.\n\nThe report should show each budget,\nand flag those that are over.\n")
    (roost-sweep--write (expand-file-name "notes.org" project)
                        (concat "* Speed up the importer\nIt reads the file twice.\n\n"
                                "#+begin_src python\ndef f():\n    x = 1\n    return x\n#+end_src\n"))
    (roost-sweep--write (expand-file-name ".git" worktree) "gitdir: /elsewhere\n")
    (roost-sweep--write (expand-file-name "src/a.py" worktree) roost-sweep--code)
    (roost-sweep--write (expand-file-name "a.py" loose) roost-sweep--code)
    (list :top top :project project :worktree worktree :loose loose)))

(defun roost-sweep--visit (file &optional mode)
  "A buffer visiting FILE in MODE, by default Python's, as without hooks."
  (with-current-buffer (generate-new-buffer (file-name-nondirectory file))
    (insert-file-contents file t)
    (setq default-directory (file-name-directory file))
    (funcall (or mode #'python-mode))
    (current-buffer)))

(defun roost-sweep--select (from to)
  "Make the region FROM to TO, with point at TO."
  (goto-char from)
  (push-mark from t t)
  (goto-char to))

(defun roost-sweep--line (n)
  "The position at the start of line N of the accessible text."
  (save-excursion (goto-char (point-min)) (forward-line (1- n)) (point)))

(defun roost-sweep--in (buffer &rest fields)
  "STATE fields for BUFFER, the current buffer, with FIELDS.
Its file and whole text default to the buffer's, widened."
  (append fields
          (list :buffer buffer
                :file (buffer-file-name buffer)
                :whole (save-restriction (widen) (buffer-substring-no-properties (point-min) (point-max))))))

(defun roost-sweep--defun-f ()
  "Select f, from its line to the line after it."
  (roost-sweep--select (roost-sweep--line 4) (roost-sweep--line 7)))

(defun roost-sweep--local (places file &rest fields)
  "A state of FILE in the checkout of PLACES, as FIELDS add to it.
Code, named from the checkout's top by a new task and in full by a
region sent to another task, which you are asked to choose."
  (let ((file (expand-file-name file (plist-get places :project))))
    (apply #'roost-sweep--in (current-buffer)
           (append fields
                   (list :quote (file-relative-name file (plist-get places :project))
                         :sent file :code t)))))

(defvar roost-sweep--remote-task
  '((id . "2222222222222222") (name . "remote fix") (worktree . "/home/user/work/fix-auth"))
  "The task on host dev whose worktree the remote states are in.")

(defvar roost-sweep--buffers
  `(("a file in a checkout"
     ,(lambda (places)
        (set-buffer (roost-sweep--visit (expand-file-name "src/a.py" (plist-get places :project))))
        (roost-sweep--defun-f)
        (roost-sweep--local places "src/a.py")))
    ("narrowed"
     ,(lambda (places)
        (set-buffer (roost-sweep--visit (expand-file-name "src/a.py" (plist-get places :project))))
        (narrow-to-region (roost-sweep--line 4) (roost-sweep--line 10))
        (roost-sweep--select (point-min) (point-max))
        (roost-sweep--local places "src/a.py")))
    ("narrowed to a defun"
     ,(lambda (places)
        (set-buffer (roost-sweep--visit (expand-file-name "src/a.py" (plist-get places :project))))
        (goto-char (roost-sweep--line 10))
        (narrow-to-defun)
        (roost-sweep--select (point-min) (point-max))
        (roost-sweep--local places "src/a.py")))
    ("read-only"
     ,(lambda (places)
        (set-buffer (roost-sweep--visit (expand-file-name "src/a.py" (plist-get places :project))))
        (read-only-mode 1)
        (roost-sweep--defun-f)
        (roost-sweep--local places "src/a.py")))
    ("an indirect buffer, narrowed"
     ,(lambda (places)
        (let ((base (roost-sweep--visit (expand-file-name "src/a.py" (plist-get places :project)))))
          (set-buffer (with-current-buffer base (clone-indirect-buffer nil nil)))
          (goto-char (roost-sweep--line 5))
          (narrow-to-defun)
          (roost-sweep--select (point-min) (point-max))
          (append (roost-sweep--local places "src/a.py") (list :also (list base))))))
    ("an Org source block being edited"
     ,(lambda (places)
        (let ((org (roost-sweep--visit (expand-file-name "notes.org" (plist-get places :project))
                                       #'org-mode)))
          (with-current-buffer org
            (goto-char (point-min))
            (search-forward "x = 1")
            (save-window-excursion (org-edit-special)))
          (set-buffer (seq-find (lambda (buffer) (buffer-local-value 'org-src-mode buffer)) (buffer-list)))
          (roost-sweep--select (point-min) (point-max))
          (append (list :file (buffer-file-name org) :also (list org)
                        :whole (with-current-buffer org (buffer-string)))
                  (roost-sweep--local places "notes.org")))))
    ("visiting no file"
     ,(lambda (_places)
        (set-buffer (generate-new-buffer "draft.py"))
        (insert roost-sweep--code)
        (python-mode)
        (roost-sweep--defun-f)
        (roost-sweep--in (current-buffer) :quote (buffer-name) :sent (buffer-name) :code t :unmarked t)))
    ("remote, in a task's worktree"
     ,(lambda (_places)
        (set-buffer (generate-new-buffer "a.py"))
        (insert roost-sweep--code)
        (python-mode)
        (setq buffer-file-name "/ssh:dev:/home/user/work/fix-auth/src/a.py"
              default-directory "/ssh:dev:/home/user/work/fix-auth/src/")
        (set-buffer-modified-p nil)
        (roost-sweep--defun-f)
        (roost-sweep--in (current-buffer) :quote "src/a.py" :sent "src/a.py" :code t
                         :task (list "dev" (alist-get 'id roost-sweep--remote-task)))))
    ("remote, on a host not connected to"
     ,(lambda (_places)
        (set-buffer (generate-new-buffer "a.py"))
        (insert roost-sweep--code)
        (python-mode)
        (setq buffer-file-name "/ssh:far:/srv/app/src/a.py"
              default-directory "/ssh:far:/srv/app/src/")
        (set-buffer-modified-p nil)
        (roost-sweep--defun-f)
        (roost-sweep--in (current-buffer) :quote buffer-file-name :sent "/srv/app/src/a.py"
                         :code t :unmarked t)))
    ;; What a rectangle should quote, the rectangle or its lines, is
    ;; undecided: for now, all from one corner to the other.
    ("a rectangle"
     ,(lambda (places)
        (set-buffer (roost-sweep--visit (expand-file-name "src/a.py" (plist-get places :project))))
        (roost-sweep--select (+ (roost-sweep--line 5) 4) (+ (roost-sweep--line 6) 10))
        (rectangle-mark-mode 1)
        (roost-sweep--local places "src/a.py")))
    ("to the end, with a final newline"
     ,(lambda (places)
        (set-buffer (roost-sweep--visit (expand-file-name "src/a.py" (plist-get places :project))))
        (roost-sweep--select (roost-sweep--line 9) (point-max))
        (roost-sweep--local places "src/a.py")))
    ("to the end, without one"
     ,(lambda (places)
        (set-buffer (roost-sweep--visit (expand-file-name "src/end.py" (plist-get places :project))))
        (roost-sweep--select (roost-sweep--line 9) (point-max))
        (roost-sweep--local places "src/end.py")))
    ("CRLF line endings"
     ,(lambda (places)
        (set-buffer (roost-sweep--visit (expand-file-name "src/crlf.py" (plist-get places :project))))
        (roost-sweep--defun-f)
        (roost-sweep--local places "src/crlf.py")))
    ("in a task's worktree"
     ,(lambda (places)
        (let ((file (expand-file-name "src/a.py" (plist-get places :worktree))))
          (set-buffer (roost-sweep--visit file))
          (roost-sweep--defun-f)
          (roost-sweep--in (current-buffer) :quote "src/a.py" :sent "src/a.py" :code t
                           :task (list nil "1111111111111111")))))
    ("outside any checkout"
     ,(lambda (places)
        (let ((file (expand-file-name "a.py" (plist-get places :loose))))
          (set-buffer (roost-sweep--visit file))
          (roost-sweep--defun-f)
          (roost-sweep--in (current-buffer) :quote (abbreviate-file-name file) :sent file
                           :code t :unmarked t))))
    ("prose"
     ,(lambda (places)
        (set-buffer (roost-sweep--visit (expand-file-name "notes.txt" (plist-get places :project))
                                        #'text-mode))
        (roost-sweep--select (roost-sweep--line 3) (point-max))
        (roost-sweep--local places "notes.txt" :code nil))))
  "States of a buffer you quote from, each (NAME SETUP).
SETUP, called with the places `roost-sweep--places' makes, makes the
buffer current, with its region active, and returns a plist: :buffer,
:file, the file its text is from, and :whole, that file's text; :quote,
the file as a new task's draft names it, and :sent, as a region sent to
a task does, which is :task, a task's key, or one you are asked to
choose; :code, whether a new task's draft quotes it as code; :unmarked,
whether the draft doesn't mark the file as quoted, as for one outside a
checkout; and :also, other buffers that must not change.")

(defun roost-sweep--quotes (text)
  "TEXT's quote, as (NAME FIRST LAST BODY), or nil.
As a region quotes code, NAME:FIRST-LAST and a blank line, or as a
diagnostic does, NAME:LINE: and its message."
  (cond ((string-match "\\`\n\n\\(.+\\):\\([0-9]+\\)-\\([0-9]+\\)\n\n\\(\\(?:.\\|\n\\)*\\)\\'" text)
         (list (match-string 1 text) (string-to-number (match-string 2 text))
               (string-to-number (match-string 3 text)) (match-string 4 text)))
        ((string-match "\\`\n\n\\(.+\\):\\([0-9]+\\): undefined name\n\n\\(\\(?:.\\|\n\\)*\\)\\'" text)
         (let ((line (string-to-number (match-string 2 text))))
           (list (match-string 1 text) line nil (match-string 3 text))))))

(defun roost-sweep--lines-of (whole text)
  "Where WHOLE holds TEXT, as (FIRST . LAST), its lines, for each place."
  (with-temp-buffer
    (insert whole)
    (goto-char (point-min))
    (let ((text (string-trim-right text)) found)
      (while (and (not (string-empty-p text)) (search-forward text nil t))
        (push (cons (line-number-at-pos (match-beginning 0)) (line-number-at-pos (match-end 0))) found)
        (goto-char (1+ (match-beginning 0))))
      found)))

(defun roost-sweep--snapshot (buffers)
  "What must not change in each of BUFFERS."
  (mapcar (lambda (buffer)
            (with-current-buffer buffer
              (list (buffer-name) (save-restriction (widen) (buffer-string))
                    (point) (mark t) mark-active (point-min) (point-max) (buffer-modified-p)
                    buffer-read-only)))
          buffers))

(defun roost-sweep--drafts ()
  "The follow-up and new task drafts there are."
  (seq-filter (lambda (buffer)
                (or (buffer-local-value 'roost--send-task buffer)
                    (equal (buffer-name buffer) roost--compose-buffer)))
              (buffer-list)))

(defun roost-sweep--quote-in (command state asked)
  "Run COMMAND in STATE's buffer, as `roost-sweep--check-quoting' does.
ASKED is the task chosen when asked.  Return a plist: :draft, the text
COMMAND added, :marked, the files a new task's draft marks as quoted,
:to, the task a follow-up goes to, :asked, :error, :connected."
  (let (result connected chosen)
    (mapc #'kill-buffer (roost-sweep--drafts))
    (cl-letf* (((symbol-function 'tramp-maybe-open-connection)
                (lambda (vec &rest _)
                  (push (tramp-file-name-host vec) connected)
                  (signal 'roost-sweep-outside (list 'tramp-maybe-open-connection))))
               ((symbol-function 'roost--read-task) (lambda (_) (setq chosen t) asked))
               ((symbol-function 'flymake-diagnostics)
                (lambda (&rest _)
                  (list (flymake-make-diagnostic (current-buffer) (region-beginning) (1+ (region-beginning))
                                                 :error "undefined name")))))
      (condition-case err
          (save-window-excursion
            (save-current-buffer
              (let ((flymake-mode t))
                (pcase command
                  ('roost-new-task (roost--compose))
                  ('roost-new-task-from-file (roost-new-task-from-file (plist-get state :file)))
                  ('roost-new-task-from-diagnostic (roost-new-task-from-diagnostic))
                  (_ (funcall command (region-beginning) (region-end))))))
            (let ((draft (car (roost-sweep--drafts))))
              (with-current-buffer draft
                (setq result
                      (if (derived-mode-p 'roost-compose-mode)
                          (list :draft (buffer-substring-no-properties roost--compose-body (point-max))
                                :marked (roost--compose-quoted-files))
                        (list :draft (buffer-string) :to (roost--key roost--send-task)))))))
        (error (setq result (list :error err)))))
    (mapc #'kill-buffer (roost-sweep--drafts))
    (append (list :asked chosen :connected connected) result)))

(defun roost-sweep--quoting-tasks (places)
  "Cache the tasks of the states of `roost-sweep--buffers'.
Return the one you choose when asked."
  (roost--cache-task nil (append `((worktree . ,(directory-file-name (plist-get places :worktree)))
                                   (repo . ,(directory-file-name (plist-get places :project))))
                                 (roost-test--task "1111111111111111")))
  (roost--cache-task "dev" (append roost-sweep--remote-task '((repo . "/home/user/ledger"))
                                   (roost-test--task)))
  (roost--cache-task "dev" (append '((name . "other") (worktree . "/srv/other") (repo . "/srv/other"))
                                   (roost-test--task "3333333333333333"))))

(defun roost-sweep--check-quoting (command state)
  "Problems COMMAND has in STATE, a state of `roost-sweep--buffers'."
  (let ((places (roost-sweep--places))
        (buffers (buffer-list))
        problems)
    (cl-flet ((problem (format-string &rest args)
                (push (apply #'format format-string args) problems)))
      (unwind-protect
          (let* ((asked (roost-sweep--quoting-tasks places))
                 (fields (save-current-buffer
                           (funcall (cadr (assoc state roost-sweep--buffers)) places)))
                 (buffer (plist-get fields :buffer))
                 (watched (cons buffer (plist-get fields :also)))
                 (before (roost-sweep--snapshot watched))
                 (region (with-current-buffer buffer
                           (buffer-substring-no-properties (region-beginning) (region-end))))
                 (result (unless (and (eq command 'roost-new-task-from-file) (not (plist-get fields :file)))
                           (with-current-buffer buffer (roost-sweep--quote-in command fields asked))))
                 (draft (plist-get result :draft))
                 (sent (eq command 'roost-send-region))
                 (name (plist-get fields (if sent :sent :quote))))
            (when-let* ((connected (plist-get result :connected)))
              (problem "connects to %s" (string-join (delete-dups connected) ", ")))
            (when-let* ((err (plist-get result :error)))
              (problem (if (eq (car err) 'user-error) "says %S" "signals %S") err))
            (pcase command
              ((guard (not draft)))
              ('roost-new-task-from-file
               (unless (equal draft (concat "\n\n" name))
                 (problem "names the file as %S" draft)))
              ;; Prose is quoted without its file.
              ((guard (and (memq command '(roost-new-task roost-new-task-from-region))
                           (not (plist-get fields :code))))
               (unless (equal draft (string-trim region))
                 (problem "quotes %S, not the region's text" draft)))
              (_
               (pcase-let* ((diagnostic (eq command 'roost-new-task-from-diagnostic))
                            (`(,quoted ,first ,last ,body) (or (roost-sweep--quotes draft)
                                                                (list nil nil nil nil)))
                            (at (and body (roost-sweep--lines-of (plist-get fields :whole) body))))
                 (cond ((not quoted) (problem "quotes no file and lines: %S" draft))
                       ((not (equal quoted name)) (problem "names %S, not %S" quoted name)))
                 (when (and quoted
                            (not (if diagnostic
                                     (assoc first at)
                                   (member (cons first last) at))))
                   (problem "quotes lines %s, but the text is at %S in the file"
                            (if last (format "%d-%d" first last) first) (reverse at)))
                 (unless (or (not quoted) diagnostic (equal body (if sent region (string-trim-right region))))
                   (problem "quotes %S, not the region's %S" body region))
                 (unless (or sent (equal (plist-get result :marked)
                                         (unless (plist-get fields :unmarked) (list name))))
                   (problem "marks %S as quoted" (plist-get result :marked))))))
            (when (and sent draft)
              (unless (equal (plist-get result :to) (or (plist-get fields :task) (roost--key asked)))
                (problem "sends to %S" (plist-get result :to)))
              (unless (eq (plist-get result :asked) (not (plist-get fields :task)))
                (problem (if (plist-get result :asked) "asks which task" "doesn't ask which task"))))
            (unless (equal (roost-sweep--snapshot (seq-filter #'buffer-live-p watched)) before)
              (problem "changes your buffer")))
        (dolist (buffer (buffer-list))
          ;; An indirect buffer goes with its base.
          (unless (or (memq buffer buffers) (not (buffer-live-p buffer)))
            (with-current-buffer buffer (set-buffer-modified-p nil))
            (kill-buffer buffer)))
        (delete-directory (plist-get places :top) t)))
    (nreverse problems)))

(defconst roost-sweep--quoting-commands
  '(roost-send-region roost-new-task-from-region roost-new-task roost-new-task-from-diagnostic
    roost-new-task-from-file)
  "The commands that quote the buffer you are in.")

(defun roost-sweep--add-problems (found place problems)
  "PROBLEMS, as `roost-sweep--run' gathers them, with those FOUND at PLACE."
  (dolist (problem found problems)
    (if-let* ((entry (assoc problem problems)))
        (setcdr entry (append (cdr entry) (list place)))
      (setq problems (append problems (list (list problem place)))))))

(ert-deftest roost-sweep-quotes-name-the-file-and-lines-the-text-is-from ()
  (require 'org)
  (require 'flymake)
  (require 'rect)
  (require 'tramp-sh)
  (roost-test--isolated
   (let ((inhibit-message t) (message-log-max nil) (create-lockfiles nil) (vc-handled-backends nil)
         (transient-mark-mode t) problems)
     (dolist (state (mapcar #'car roost-sweep--buffers))
       (dolist (command roost-sweep--quoting-commands)
         (setq problems (roost-sweep--add-problems (roost-sweep--check-quoting command state)
                                                   (format "%s, %s" command state) problems))))
     (roost-sweep--report problems))))

;; Org entries and grep matches start a draft too, with what is at point,
;; and a task started from an Org entry is recorded on it once created.

(defconst roost-sweep--entries-text
  "* TODO Speed up the importer\nIt reads the file twice.\n* Other\nText.\n"
  "The Org file the states of `roost-sweep--sources' start from.")

(defun roost-sweep--entry-buffer (places)
  "A buffer visiting the Org file of PLACES, with point in its first entry."
  (let ((file (expand-file-name "tasks.org" (plist-get places :project))))
    (roost-sweep--write file roost-sweep--entries-text)
    (with-current-buffer (roost-sweep--visit file #'org-mode)
      (goto-char (roost-sweep--line 2))
      (current-buffer))))

(defvar roost-sweep--sources
  `(("an Org entry"
     ,(lambda (places)
        (set-buffer (roost-sweep--entry-buffer places))
        (list :buffer (current-buffer) :org (current-buffer))))
    ("an Org entry, narrowed to it"
     ,(lambda (places)
        (set-buffer (roost-sweep--entry-buffer places))
        (org-narrow-to-subtree)
        (list :buffer (current-buffer) :org (current-buffer))))
    ("an Org entry, read-only"
     ,(lambda (places)
        (set-buffer (roost-sweep--entry-buffer places))
        (read-only-mode 1)
        ;; Org writes the link though.
        (list :buffer (current-buffer) :org (current-buffer))))
    ("an Org entry, narrowed elsewhere meanwhile"
     ,(lambda (places)
        (set-buffer (roost-sweep--entry-buffer places))
        (list :buffer (current-buffer) :org (current-buffer)
              :meanwhile (lambda (buffer)
                           (with-current-buffer buffer
                             (widen)
                             (goto-char (roost-sweep--line 3))
                             (org-narrow-to-subtree))))))
    ("an Org entry in an indirect buffer, closed meanwhile"
     ,(lambda (places)
        (let ((org (roost-sweep--entry-buffer places)))
          (with-current-buffer org (save-window-excursion (org-tree-to-indirect-buffer)))
          (set-buffer (seq-find (lambda (buffer) (eq (buffer-base-buffer buffer) org)) (buffer-list)))
          (goto-char (roost-sweep--line 2))
          (list :buffer (current-buffer) :org org :also (list org)
                :meanwhile #'kill-buffer))))
    ("an agenda line"
     ,(lambda (places)
        (let ((org (roost-sweep--entry-buffer places)))
          (with-current-buffer org
            (goto-char (roost-sweep--line 3))
            (org-narrow-to-subtree))
          (set-buffer (generate-new-buffer "*Org Agenda*"))
          (org-agenda-mode)
          (let ((inhibit-read-only t))
            (insert (propertize "  TODO Speed up the importer\n"
                                'org-hd-marker (with-current-buffer org (copy-marker 1)))))
          (goto-char (point-min))
          (list :buffer (current-buffer) :org org :also (list org)))))
    ("a grep match, narrowed to it"
     ,(lambda (places)
        (set-buffer (generate-new-buffer "*grep*"))
        (setq default-directory (plist-get places :project))
        (grep-mode)
        (let ((inhibit-read-only t))
          (insert "grep -n x src/a.py\nsrc/a.py:5:    x = 1\n"))
        (compilation--ensure-parse (point-max))
        (goto-char (roost-sweep--line 2))
        (narrow-to-region (point) (line-end-position))
        (list :buffer (current-buffer) :prompt "src/a.py:5:    x = 1" :marked '("src/a.py")))))
  "Other states a draft starts from, each (NAME SETUP), as `roost-sweep--buffers'.
SETUP returns a plist: :buffer; :prompt, what the draft starts with, by
default the Org entry's text, and :marked, the files the draft marks as
quoted; :org, the buffer visiting the Org file, whose entry links to the
task; :meanwhile, a function called with :buffer while the task is
being created; and :also, other buffers that must not change but for
the link.")

(defun roost-sweep--without-link (text)
  "TEXT of an Org file without the property drawer of a link."
  (replace-regexp-in-string ":PROPERTIES:\n:ROOST_TASK: +[0-9a-f]+\n:END:\n" "" text))

(defun roost-sweep--check-source (state)
  "Problems starting a task from STATE, a state of `roost-sweep--sources'."
  (let ((places (roost-sweep--places))
        (buffers (buffer-list))
        problems)
    (cl-flet ((problem (format-string &rest args)
                (push (apply #'format format-string args) problems))
              ;; Point and narrowing, by the text around them, which only
              ;; the link may change.
              (snapshot (watched)
                (seq-keep (lambda (buffer)
                            (when (buffer-live-p buffer)
                              (with-current-buffer buffer
                                (list buffer
                                      (roost-sweep--without-link
                                       (buffer-substring-no-properties (point-min) (point)))
                                      (roost-sweep--without-link
                                       (buffer-substring-no-properties (point) (point-max)))
                                      mark-active buffer-read-only))))
                          watched)))
      (unwind-protect
          (let* ((fields (save-current-buffer (funcall (cadr (assoc state roost-sweep--sources)) places)))
                 (buffer (plist-get fields :buffer))
                 (org (plist-get fields :org))
                 (watched (cons buffer (plist-get fields :also)))
                 (before (snapshot watched))
                 (task (append '((repo . "/repo")) (roost-test--task "abcdefabcdef0001" "starting"))))
            (condition-case err
                (save-window-excursion
                  (cl-letf (((symbol-function 'roost--create-task)
                             (lambda (_directory _name _base _prompt _agent success _failure &optional _extra)
                               (when-let* ((meanwhile (plist-get fields :meanwhile)))
                                 (funcall meanwhile buffer)
                                 ;; As you left it.
                                 (setq before (snapshot watched)))
                               (funcall success (roost--cache-task "dev" task)))))
                    (with-current-buffer buffer (save-current-buffer (roost--compose)))
                    (with-current-buffer roost--compose-buffer
                      (let ((prompt (roost--compose-prompt))
                            (expected (or (plist-get fields :prompt)
                                          "Speed up the importer\n\nIt reads the file twice.")))
                        (unless (equal prompt expected)
                          (problem "starts the draft with %S, not %S" prompt expected)))
                      (unless (equal (roost--compose-quoted-files) (plist-get fields :marked))
                        (problem "marks %S as quoted" (roost--compose-quoted-files)))
                      (setq roost--compose-fields (plist-put roost--compose-fields :directory "/ssh:dev:/repo/"))
                      (roost-compose-submit))))
              (error (problem (if (eq (car err) 'user-error) "says %S" "signals %S") err)))
            (when org
              (with-current-buffer org
                (save-restriction
                  (widen)
                  (let ((linked (org-map-entries (lambda () (org-get-heading t t t t)) "ROOST_TASK<>\"\"")))
                    (unless (equal linked '("Speed up the importer"))
                      (problem "links %S to the task" linked)))
                  (unless (equal (roost-sweep--without-link (buffer-string)) roost-sweep--entries-text)
                    (problem "changes the Org file but for the link: %S" (buffer-string))))))
            (unless (equal (snapshot watched) before)
              (problem "changes your buffer")))
        (when (get-buffer roost--compose-buffer) (kill-buffer roost--compose-buffer))
        (dolist (buffer (buffer-list))
          (unless (or (memq buffer buffers) (not (buffer-live-p buffer)))
            (with-current-buffer buffer (set-buffer-modified-p nil))
            (kill-buffer buffer)))
        (delete-directory (plist-get places :top) t)))
    (nreverse problems)))

(ert-deftest roost-sweep-org-entries-start-and-link-their-tasks ()
  (require 'org)
  (require 'org-agenda)
  (require 'grep)
  (roost-test--isolated
   (let ((inhibit-message t) (message-log-max nil) (create-lockfiles nil) (vc-handled-backends nil)
         (default-directory "/tmp/") problems)
     (dolist (state (mapcar #'car roost-sweep--sources))
       (setq problems (roost-sweep--add-problems (roost-sweep--check-source state) state problems)))
     (roost-sweep--report problems))))

;; A note on a diff line in Magit is about that line, wherever the diff
;; is narrowed.

(defvar roost-sweep--diff-narrowings
  `(("the whole diff" ,#'ignore)
    ("narrowed within a hunk"
     ,(lambda ()
        (narrow-to-region (progn (roost-test--goto-line-text "line 4") (point))
                          (progn (roost-test--goto-line-text "line 5") (point)))))
    ("narrowed to a hunk's start"
     ,(lambda ()
        (narrow-to-region (progn (goto-char (point-min)) (re-search-forward "^@@") (line-beginning-position))
                          (progn (roost-test--goto-line-text "line 5") (point)))))
    ("narrowed from within a line"
     ,(lambda ()
        (narrow-to-region (progn (roost-sweep--goto-diff-text "ne 4") (point))
                          (progn (roost-test--goto-line-text "line 5") (point))))))
  "Narrowings of a Magit diff, each (NAME NARROW), NARROW narrowing it.")

(defun roost-sweep--goto-diff-text (text)
  "Move to TEXT in the diff, which may be all of a line that shows."
  (goto-char (point-min))
  (search-forward text)
  (goto-char (match-beginning 0)))

(defvar roost-sweep--note-commands
  `(("roost-note on a line"
     ,(lambda () (roost-sweep--goto-diff-text "ew line") (roost-note)))
    ("roost-note on a line cut by the narrowing"
     ,(lambda () (roost-sweep--goto-diff-text "ne 4") (roost-note)))
    ("roost-note on a region"
     ,(lambda ()
        (roost-sweep--goto-diff-text "ne 4")
        (set-mark (point))
        (roost-sweep--goto-diff-text "ew line")
        (activate-mark)
        (roost-note)))
    ("roost-note-mouse, a click"
     ,(lambda ()
        (roost-note-mouse (roost-test--margin-event
                           'mouse-1 (progn (roost-sweep--goto-diff-text "ew line") (point))))))
    ("roost-note-mouse, a click on a line cut by the narrowing"
     ,(lambda ()
        (roost-note-mouse (roost-test--margin-event
                           'mouse-1 (progn (roost-sweep--goto-diff-text "ne 4") (point))))))
    ("roost-note-mouse, a drag"
     ,(lambda ()
        (roost-note-mouse (roost-test--margin-event
                           'drag-mouse-1 (progn (roost-sweep--goto-diff-text "ne 4") (point))
                           (progn (roost-sweep--goto-diff-text "ew line") (point)))))))
  "Ways to write a note in Magit, each (NAME OPEN), OPEN opening the note box.")

(ert-deftest roost-sweep-notes-are-on-their-lines-in-a-narrowed-diff ()
  (roost-test--with-magit-task
    (roost-test--write-lines "a.txt" (number-sequence 1 10) "new line\n")
    (magit-diff-unstaged)
    (let ((buffer (magit-get-mode-buffer 'magit-diff-mode)) wanted problems)
      (set-window-buffer (selected-window) buffer)
      (with-current-buffer buffer
        (pcase-dolist (`(,narrowing ,narrow) roost-sweep--diff-narrowings)
          (pcase-dolist (`(,command ,open) roost-sweep--note-commands)
            (let (found)
              (widen)
              (deactivate-mark)
              (funcall narrow)
              (condition-case err
                  (let ((place (progn (save-current-buffer (funcall open))
                                      (plist-get roost--note-box :place))))
                    (with-current-buffer (plist-get roost--note-box :buffer)
                      (insert "Why?")
                      (roost-note-box-save))
                    (save-restriction
                      (widen)
                      (let ((seen (list place (roost-test--shown-notes))))
                        ;; As in the whole diff.
                        (if-let* ((whole (assoc command wanted)))
                            (unless (equal (cdr whole) seen)
                              (push (format "writes %S, not %S" seen (cdr whole)) found))
                          (push (cons command seen) wanted)))))
                (error (push (format "signals %S" err) found)))
              (when roost--note-box (roost-note-box-cancel))
              (setq roost--notes nil)
              (roost--show-notes-everywhere)
              (setq problems (roost-sweep--add-problems found (format "%s, %s" command narrowing)
                                                        problems))))))
      (roost-sweep--report problems))))

(provide 'roost-sweep)

;;; roost-sweep.el ends here
