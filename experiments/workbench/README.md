# Workbench — experimental frontend

**Prototype, not a replacement for Roost.** Explore organizing work by
objective and required human involvement instead of navigating terminal
sessions or nested trees. It is a separate Emacs Lisp package; nothing in
Roost's default UI, task registry, host helper, agent settings or lifecycle
changes. No install or hook is added automatically.

## Try the synthetic demo

In a separate Emacs process, from the repository's root on the experiment branch:

    emacs -Q -L experiments/workbench -l roost-workbench-demo -f roost-workbench-demo

The synthetic snapshot has two initiatives, three execution locations, offers,
a grandchild, a blocked task, and a completed cloud run with HTML/PDF/MLflow
artifact descriptors. It does not connect to any account. The artifact examples
deliberately have no actual external URL.

- `a`: Attention (questions and blockers, proposed work, reviewable results, unavailable sources)
- `p`: Projects / initiatives, grouped by status
- `w`: return directly to the most recently opened task
- `TAB`, `S-TAB`, `RET`: navigate and open rows; mouse buttons also work
- `b`: Back; focus returns to the prior selected row
- `g`: refresh the current provider snapshot without changing the current view

Open the completed evaluation task, its parent on the GPU host, and its
proposed grandchild. It should be possible to move directly among the relevant
tasks, without traversing a tree.

A separate, entirely synthetic handoff demo exercises one outcome across four
snapshots. Run:

    emacs -Q -L experiments/workbench -l roost-workbench-demo -f roost-workbench-demo-handoff

Open the task, then press `s` to simulate the next snapshot: a planning question
on the Mac, independent work on AWS, a retry, and completion awaiting review.
The task identity does not change. It leaves Attention while running and
re-enters when review is needed; `w` returns to that same selection. The final
HTML/PDF are marked as revision r2 of the successful attempt, separately from
the superseded report. The synthetic provider explicitly orders its evidence;
Workbench does not infer which revision is current. The key is local to this
demo and neither starts nor approves any work.

For an optional **cached** view when Roost is already loaded, add this folder
to your load path, evaluate `(require 'roost-workbench)`, and run
`M-x roost-workbench-roost`. It adapts `roost-tasks` (the existing no-I/O cache);
there is no background polling, host contact or mutation by Workbench. Its
explicit native actions delegate to Roost's existing Open Task and Review
commands. Those commands have their existing effects; the prototype does not
reimplement or auto-confirm them. It uses Roost's current private attention
and offer helpers, isolated in one adapter, not a newly promised stable API.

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

A provider is an explicitly configured, trusted Lisp function returning a list
of metadata plists; Workbench validates qualified IDs/status, keeps providers
independent, and displays provider errors instead of treating them as success.
A provider should give stable `:id`, `:initiative`, `:initiative-title`,
`:title`, `:state`, `:source`, `:host`, and optionally `:parent`,
`:runs`, `:artifacts` and a display-only `:note`. Artifacts may have a title,
kind and HTTPS URL, plus optional `:id`, `:run-id` and `:revision` values.
When those three are nonempty strings and the referenced run and rendition
are unique within the task, refreshing restores keyboard focus even if the URL
changes. Without complete unambiguous identity, focus falls back to the
navigation header rather than guessing another rendition. Runs can supply
an `:id` and `:state`. Explicit references missing from the supplied
runs, or ambiguous within them, are shown as unverified; no titles or provider
session IDs are matched implicitly. URL opening is explicit with confirmation. No downloads,
token storage, content fetching, automatic cross-provider linkage or execution
is implemented. Provider authorization is outside this frontend. A real Factory
adapter needs a scoped, read-only endpoint and permission to use it; it must
not collect session transcripts or assume universal access. Do not test with
company data.

Ordinary Emacs buffers, faces, buttons and major-mode keys deliberately
separate presentation from provider metadata. Tested with GNU Emacs 30.1 and the official Neomacs 0.0.22 Linux release
(Emacs compatibility version 31.1); full GUI and other versions remain unverified.
[Neomacs' FAQ](https://github.com/eval-exec/neomacs/blob/main/docs/faq.md)
describes compatibility as its contract while documenting that gaps remain.

## Validation

From the root of the experiment branch:

    emacs -Q --batch -L . -L experiments/workbench -l roost-workbench-test -f ert-run-tests-batch-and-exit
    emacs -Q --batch -L experiments/workbench --eval '(setq byte-compile-error-on-warn t)' -f batch-byte-compile experiments/workbench/roost-workbench.el

The tests cover real buffer navigation, grouping and refresh, not actual cloud
jobs. Both GNU Emacs 30.1 and Neomacs 0.0.22 passed all 15 batch tests and
warning-free byte compilation. In both terminal implementations, keyboard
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
Mocked link actions remain confirmed and stable across refresh. No real
providers or URLs were used.
Neomacs GUI compatibility, physical mouse input and native actions against
a disposable real Roost fixture must still be checked before choosing a
default or publishing a stable package. No work is
started by the prototype; task persistence, a real provider transport and
full terminal/branch/artifact integration are future decisions.
