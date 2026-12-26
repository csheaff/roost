# Workbench — experimental frontend

**Prototype, not a replacement for Roost.** Explore organizing work by
objective and required human involvement instead of navigating terminal
sessions or nested trees. It is a separate Emacs Lisp package; nothing in
Roost's default UI, task registry, host helper, agent settings or lifecycle
changes. No install or hook is added automatically.

## Try the synthetic demo

In a separate Emacs process, from the repository's root on the experiment branch:

    emacs -Q -L experiments/workbench -l roost-workbench-demo -f roost-workbench-demo

The demo combines a simulated Roost snapshot with two independent sources
of cloud work. **Reports** translates completed evaluations and their named
outputs. **Agent jobs** translates queue entries, including jobs that have no
attempt or output yet. Both can show **Cloud** as the execution location.
No account, network connection or external link is needed.

- `a`: Attention (questions and blockers, proposed work, reviewable results, unavailable sources)
- `p`: Projects / initiatives, grouped by status
- `w`: return directly to the most recently opened task
- `TAB`, `S-TAB`, `RET`: navigate and open rows; mouse buttons also work
- `b`: Back; focus returns to the prior selected row
- `g`: refresh the current provider snapshot without changing the current view

Open **Evaluate the candidate** in Attention. Follow **Repeat across seeds**
to the running job, then press `b` to return to the report. Its parent,
**Validate the data loader**, comes from the simulated Roost snapshot.

A separate, entirely synthetic handoff demo exercises one outcome across four
snapshots. Run:

    emacs -Q -L experiments/workbench -l roost-workbench-demo -f roost-workbench-demo-handoff

Open the task, then press `s` to simulate the next snapshot: a planning question
on the Mac, independent work in the cloud, a retry, and completion awaiting review.
One synthetic provider supplies all four stages. Its source labels simulate
the handoff, and the task keeps its ID. It leaves Attention while running and
re-enters when review is needed; `w` returns to that same selection. The final
HTML/PDF are marked as revision r2 of the successful attempt, separately from
the superseded report. The synthetic provider explicitly orders its evidence;
Workbench does not infer which revision is current. The key is local to this
demo and neither starts nor approves any work.

For an optional **cached** view when Roost is already loaded, add this folder
to your load path, evaluate `(require 'roost-workbench)`, and run
`M-x roost-workbench-roost`. It adapts `roost-tasks` (the existing no-I/O cache);
there is no background polling, host contact or mutation by Workbench. Its
**Open Roost workspace** and **Review worktree** buttons keep Roost's existing
commands. Review worktree can record a look and open the task terminal before
showing Magit status. Without Magit it opens Dired.

For a local task with branch and base information, **Committed diff** opens
a separate read-only Magit view. It compares the task's fork point with its
committed tip, excluding staged and unstaged edits. It checks the checkout on
activation and stops if it cannot verify the range. It never records a look
or starts the task. The header shows abbreviated commits. Hover for both
full IDs. Use `j` to jump between the summary and a file, `n` and `p` to
move between sections, `TAB` to fold, and `RET` to visit a file revision.
`g` redraws the same commits. Press `q` to return, then reopen from a refreshed
snapshot to review a newer tip. This experiment uses private Roost and Magit
helpers and defines no stable API.

## Optional Bezel companion

Open a synthetic demo, load `roost-workbench-bezel`, and run
`M-x roost-workbench-bezel-mode` in the Workbench buffer. For example, from
the experiment branch:

    emacs -Q -L experiments/workbench -l roost-workbench-demo -l roost-workbench-bezel -f roost-workbench-demo -f roost-workbench-bezel-mode

Add the Bezel source directory to the load path if you want its palette and
font family; otherwise the companion uses the current theme's faces. It is
buffer-local and reversible, uses native face remaps and overlays, and
does not change provider calls, the task model, keybindings or the default UI.

## Model / boundary

The demo explores four distinct concepts: initiative (objective), task
(outcome), run (attempt on a host), artifact (output). A task ID includes
provider and source-qualified identity, not its title. The optional parent
reference records provenance; status groups are not hierarchy. Initiative
identity is explicit, and the synthetic providers agree on one shared ID.
The native adapter currently groups by qualified repository and host, not by
inferred cross-host initiative. A later explicit mapping can unite them.

A provider is a trusted Lisp function that returns a list of task plists.
Workbench calls it when opening a snapshot and on explicit refresh. Each
function runs in Emacs with the user's permissions. Use only trusted code
and authorized read-only metadata. Keep credentials, transcripts and company
data out of examples. A failed source displays an error while other sources
remain available.

Give each source a unique namespace. Start each task `:id` with that symbol,
followed by stable nonempty strings. Supply `:initiative`, `:initiative-title`,
`:title` and `:state`. Use `:source` for who supplied the record and `:host`
for where the work runs. Add `:parent`, `:runs`, `:artifacts` or a display-only
`:note` when available. Share an initiative only by explicit ID. A parent
reference must name the full task ID, including its source. Matching names or
job numbers establish no relationship.

### Try a third source

With the demo on the load path, evaluate this synthetic example. The checks
source reuses the report's raw number in a separate initiative.

```elisp
(require 'roost-workbench-demo)
(defun example-workbench-checks ()
  '((:id (checks "run-27") :initiative (checks "release")
     :initiative-title "Release" :title "Review package checks"
     :state review :source "Checks" :host "Cloud")))

(roost-workbench-open
 '((demo-local . roost-workbench-demo--local)
   (demo-cloud . roost-workbench-demo--reports)
   (demo-jobs . roost-workbench-demo--jobs)
   (checks . example-workbench-checks))
 "Synthetic snapshots")
```

Open **Review package checks** in Attention and press `g` to refresh. A
contributor can replace the constant list with a translation of a trusted
cache. Map local states to Workbench groups in that function. Only the
native Roost adapter supplies the Open and Review commands.

The demo keeps the original report ID. The separate job source now owns
`(demo-jobs "run-28")`. If an earlier experiment called the private report
helper directly, register both sources as above to include the running job.

### Optional outputs

Artifacts may have a title, kind and HTTPS URL, plus optional `:id`,
`:run-id` and `:revision` values.
When those three are nonempty strings and the referenced run and rendition
are unique within the task, refreshing restores keyboard focus even if the URL
changes. Without complete unambiguous identity, focus falls back to the
navigation header rather than guessing another rendition. Runs can supply
an `:id` and `:state`. Explicit references missing from the supplied
runs, or ambiguous within them, are shown as unverified; no titles or provider
session IDs are matched implicitly. Opening a link requires confirmation.
Workbench does not download content, store tokens or launch cloud jobs.

Ordinary Emacs buffers, faces, buttons and major-mode keys deliberately
separate presentation from provider metadata. Tested with GNU Emacs 30.1 and the official Neomacs 0.0.22 Linux release
(Emacs compatibility version 31.1); full GUI and other versions remain unverified.
[Neomacs' FAQ](https://github.com/eval-exec/neomacs/blob/main/docs/faq.md)
describes compatibility as its contract while documenting that gaps remain.

## Validation

From the root of the experiment branch:

    emacs -Q --batch -L . -L experiments/workbench -l roost-workbench-test -l roost-workbench-bezel-test -f ert-run-tests-batch-and-exit
    emacs -Q --batch -L . -L experiments/workbench --eval '(setq byte-compile-error-on-warn t)' -f batch-byte-compile experiments/workbench/roost-workbench*.el

The tests exercise buffer navigation, grouping and refresh with sample data.
On an earlier draft, both GNU Emacs 30.1 and Neomacs 0.0.22 passed all 15
batch tests and warning-free byte compilation. In both terminal implementations, keyboard
navigation reached the completed synthetic task and the HTML/PDF descriptors
at 100×30 and 70×25 cells in both Modus themes; the `w` shortcut returned to
the same task. The additional handoff fixture is covered by batch tests. This
does not establish GUI parity. The separate Bezel companion passed 20 combined
ERT tests on native GNU Emacs 32.0.50, plus 12 matched GUI pairs across 540/960
logical-pixel widths and both Modus themes. The fallback without Bezel also
passed its five focused tests in batch. A subsequent report-review pass
passed 22 combined ERT tests and seven focused fallback tests in native GNU
Emacs 32.0.50. It preserved all four report views' height and line count;
explicit succeeded provenance is emphasized, superseded provenance muted.
Mocked link actions remain confirmed and stable across refresh.

The two-source demo passed 24 combined tests on native GNU Emacs 32.0.50
with and without Bezel. The five demo views retained their line counts and
heights at 540 and 960 logical pixels in both Modus themes. All sources
were synthetic. No external links were opened.

Neomacs GUI compatibility, physical mouse input and native actions against
a disposable real Roost fixture must still be checked before choosing a
default or publishing a stable package. No work is
started by the prototype; task persistence, a real provider transport and
full terminal/branch/artifact integration are future decisions.
