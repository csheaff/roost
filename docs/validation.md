# Validation

## Before a release

`make test` checks every view, button and key in batch, and `make qa` uses
Roost in a GUI Emacs with a fake agent; the manual's Development section says
what each covers. What only real agents, hosts and GitHub show needs a run by
hand. In a separate Emacs, as CLAUDE.md says, go through these and record what
happened in a section below:

1. Claude Code: `make contract`, then `make contract-live`, and for Codex,
   Pi and OpenCode `make contract-live CONTRACT_AGENTS="codex pi opencode"`. Start a task from
   a draft and one from an Org heading. Answer a permission prompt in its
   terminal, interrupt a turn with Esc, and let one finish while you look at
   another: it waits in the sidebar, and `n` reaches it.
2. Codex and Pi: start a task with each, Pi with an extension that asks
   before each command. Send a prompt with `e`, answer a request, decline
   one and press Esc, with `roost-program-status` off and on.
3. A remote host: start a task over SSH, review it in Magit over TRAMP, write
   a note with `;` and send it with `@`.
4. Restart Emacs while an agent works: it is still at work, and `RET` brings
   back its terminal and panel.
5. Take a host away: the dashboard says it is unreachable and shows its last
   known state, and catches up once it is back.
6. Two tasks that change the same lines: each panel names the other task.
   Merge one, and the other says `conflicts`, naming the file, before you
   press `m`; on a remote host too. `u` in it brings the conflict into its
   worktree for its agent to resolve, and `m` merges it.
7. `P` opens a pull request; while its checks run and Copilot reviews it, the
   panel says so, and once they pass, the sidebar says `to merge` and `n`
   reaches it. The panel names a failing check, lists Copilot's open
   threads with file and line, and `RET` on one visits it. Once it merges
   on GitHub, `x` retires the task. So does one the agent opens itself, and
   the sidebar then says `merged`.
8. Narrow and widen the frame, and open a second one: the sidebar and panel
   follow.

## Before 0.14.0 — 2027-01-01

On macOS 27.2 with Emacs 32.0.50, Ghostel 0.68.0 and ghostel-tmux 0.4.0, in
the release's worktree.

- **`make test compile`**: no byte-compile warnings, and all 795 ERT tests
  but 5 skipped passed, with Magit and perspective.el on the load path. Of 824
  Python tests, 9 were skipped and 11 failed: 8 in `SocketIdentity`, 2 in
  `SocketIdentityAdditional`, and
  `test_a_pane_you_move_is_still_the_agents`. The same 11 fail on main on
  this Mac, and main's CI passes.
- **`make crash`**, whole, in 2 h 34 min beside the other runs: 44 tests, 2
  scenarios with problems. `RetireResetAway` timed out while it was set up,
  and passed alone in all 202 trials. `Shell` fails each time: with the
  helper killed after it marks a new shell's pane and before it records it,
  discarding the task is refused, as having another live pane, until you
  exit that shell. Nothing is lost. 0.13.0 had no such refusal. Left to fix
  after the release. Copilot's two findings on paste markers were fixed after
  this run, which doesn't cover them; `make test compile` ran again.
- **`make qa`**, every journey locally, with `--remote` and with `--popular`,
  each in three parts side by side, and the sweep in a GUI frame in eight.
  The screen was locked, so those runs took no screenshots. What failed ran
  again with it unlocked:
  - The sweep's rule for what `n` says didn't know a key after `C-c ?`, as
    Roost names it while it watches. The rule now tries both forms.
  - `forget_host` with `--popular` read the sidebar's hidden buffer, once
    the last task had gone and its workspace with it. The check is fixed.
  - `conversation` needs a task before it with `--popular`, for the sidebar
    to show. It ran first in its part, and passes after another journey.
  - `merge`, `fold`, `resize`, `frames` and `fleet` passed alone.
  - In the whole `walk_away` grid with `--popular`, twice, a terminal stayed
    a row shorter than its window after a half-written review note and a
    click in the terminal. That pair alone passes, here and on 0.13.0. Not
    explained.
- **`make contract`**: Codex 0.180.0 and Pi 1.11.0 as expected. For Claude
  Code 2.1.358 the scan finds 11 of its 12 items no more: it passes on
  2.1.331 and fails the same way on 2.1.347, which no longer ships source
  the scan can read. OpenCode isn't installed and was skipped.
- **`make contract-live`**: Codex 0.180.0 passed. Claude Code 2.1.358 passed
  in manual mode and offering a task, started with `--no-chrome`, since it
  otherwise opens with a question about Chrome that the checks don't answer.
  Two sessions stopped early, both times they ran:
  - In auto mode it ran the `rm -rf` that used to ask, so what Roost shows
    while that prompt waits and times out went unchecked.
  - With its sandbox on in the project's settings, it asked before the first
    command, which used to run unasked. The rest of the sandbox's checks
    didn't run. Not explained.
- **Pi, live:** LM Studio wasn't running, so Pi had no model to answer it.
  Only its start and its extension's reports were seen.
- **Known gaps** in taking Claude Code's paste marker off a prompt: turns a
  forked conversation copied may keep it, and so may a task cleared with
  `/clear` before Roost next listed it, until its next prompt.
- **Not this time.** The list above wasn't gone through by hand, and
  `--program-status`, OpenCode and Emacs 29 and 30 weren't run here; CI runs
  the tests on 29.1 and 30.1.

## A walkthrough from Claude Code — 2027-01-01

Tried **Walkthrough…** with Claude Code 2.1.347 (Sonnet, auto mode) in a
separate Emacs 32 on macOS. Its task had just added a Hann window to a small CT
ramp filter.

- The panel's button opened the draft. With a question typed above the request
  and sent, a page came in under a minute. It led with the change and the
  decision, had a slider for the cutoff, cited lines and output, and
  corrected a figure from Claude's earlier reply.
- **Ask…** on the page drafted a follow-up, and Claude showed a new page in the
  same window. It called `show_widget` both times and never its Artifact tool,
  which a hook would have refused. It changed no files for either page.
- **Expand**, **Restore**, **Close** and the panel's Page line worked. Below the
  terminal, in a frame of 175 columns, the slider's result was out of view
  until expanded. At the right, the terminal kept 87 columns, and 85 with the
  panel collapsed.
- The slider was moved by mouse in a browser showing the same page file, not
  in Emacs.
- The panel then showed the latest prompt with Claude Code's
  `<pasted_content …>` marker around it. Roost records it that way without
  this feature too.

Not tried: Codex, Pi, OpenCode, other models, a remote host.

## Optional task briefs — 2026-12-31

Tried the five-line format with Claude Code 2.1.347 and Codex CLI
0.163.0 in disposable Roost tasks before making it opt-in. Both received
it from their session hooks. In a replay of the final 44 replies, all
40 ordinary replies had complete briefs. The four replies constrained
to an integer or `ACK` left the previous brief marked as older. A brief
can miss details. Both agents once omitted the decision about where to
store drafts.

To repeat the trial, set `roost-agent-brief` to t before creating the
tasks. Tests covered all four combinations with `roost-agent-offers`,
the launch settings for Pi and OpenCode and resuming a stopped task.
In a separate graphical Emacs, the `task_brief` journey showed the
fake agent's question beside its terminal with tools off. A reply
without a brief left the question in view with a warning.

Repeated the stale-save example in new live tasks with briefs on and
tools off. Both Claude Code and Codex identified the unchecked revision
and asked which policy to use. Codex needed a fresh session after the
test profile accepted its hooks. The static scan passed for Codex and
Pi. It could not identify 11 details of the installed Claude build.
OpenCode was not installed.

## Pane dividers and reloading Roost — 2026-12-14

- In a separate graphical Emacs 32.0.50 on macOS, loaded `121a58f`,
  opened the three views and a synthetic unsent draft, then loaded the
  checkout twice. Sidebar `RET` changed from `newline` to `roost-open-task`.
  The draft kept its text, point and modified flag.
- With native right scroll bars on, automated macOS mouse drags widened
  the sidebar from 30 to 34 columns and the panel from 44 to 48. Both
  kept their widths through task switches, collapse and reopening by
  click and by `RET`. Dragged both back. Turning both panes off restored
  the frame's divider width to zero.
- With the sidebar off, programmatic frame resizes left the 44-column
  panel docked at 125 columns and hidden at 124, shrinking and growing.
  At 125 the main window kept 80 columns. Five layout checks at each
  size agreed.
- Clicked task rows, used `j` and `RET`, opened Details by click and
  folded it by `RET`, scrolled the reply with the scroll bar and clicked
  the panel's arrow. The dashboard header and `?` both opened the menu.
  The input went through the GUI. Tasks were synthetic and opening one
  showed its panel. No agent or host was involved.

## Ghostel 0.68.0 — 2026-12-06

Ghostel 0.68.0 with its release module, ghostel-tmux ce64afa, tmux 3.6a,
Emacs 32.0.50 on macOS.

- **`make qa`**, a whole run: 400 steps, 3 with problems, each a task
  still "starting" after 40 s (fork, offer, merge_request) while other work
  kept the load near 15. The three again on their own, with the load near
  3: 12 steps, none with problems.
- **A Kitty image and `clear`**: in a ghostel-tmux pane the image stays
  after `clear` and covers the text that follows, as with 0.65.0; in a
  plain Ghostel terminal `clear` removes it. tmux's terminfo clears from
  the cursor down (ED 0), Ghostel's whole screen.
- **Pi 1.5.2 with `PI_IMAGE_PROTOCOL=kitty`**, on LM Studio's
  inkling-2-mini, in a ghostel-tmux pane: its read tool's PNG draws and
  stays through `C-t` and a resize of the frame, with 0.68.0 and with
  0.65.0 alike. The image going blank when Pi redraws, seen 2026-11-16,
  did not come back.

## Before 0.13.0 — 2026-11-17

- **`make test compile`** on the release commit, on macOS 27.2 with Emacs
  32.0.50, tmux 3.6a, Git 2.54.0 and Python 3.9.6: 660 ERT tests (36
  skipped, for lack of Magit, Evil and perspective.el on the load path) and
  606 Python tests (8 skipped) passed, with no byte-compile warnings.
- **`make contract`**: Claude Code, Codex and Pi as installed here, Pi at
  1.5.2, all as expected; OpenCode isn't installed and was skipped.
- **The docs**, read against the code: every key, command, option and
  default the manual and README name, and every relative link. What was
  stale is corrected in this release's commit.
- **Live**, the sections below since 0.12.0: terminals through
  ghostel-tmux, on this machine and a host; images from Pi and beside the
  terminal; Roost's tools in Codex, OpenCode and Pi; search in Codex and Pi
  conversations; which tool a Claude Code task shows a page with; and a
  pull request left to a real agent.
- **Not this time.** The list above wasn't gone through by hand for the
  release, and no whole `make qa` or `make crash` ran on the release
  commit, which changes only the docs and the version since the runs
  below. #286 merged while this was in review, and `make test compile`
  passed again with it.

## Which tool a Claude Code task shows a page with — 2026-11-17

On a Mac, Claude Code 2.1.326 in auto mode, real tasks made through the
helper with `mayOffer` and `mayShowPages`, as `roost-agent-offers` and
`roost-agent-pages` make them, each a new conversation in a repository of
one small file, `calc.py`. Claude Code has a tool of its own, Artifact,
which publishes a page to claude.ai and shows nothing in Emacs, and a task
asked for a page chooses between it and Roost's `show_widget`. Each task
was followed to the page it gave `show_widget`, or stopped at its first
call of Artifact, and counted by which.

- **Before.** As a task's first words, "Make me a page that walks through
  how calc.py evaluates 2*(3+4), step by step" went to Artifact in 8 of 8
  Sonnet tasks, 6 of 6 Opus, 6 of 6 Haiku and 6 of 6 with no model named;
  "Show me how parse_expr and parse_factor in calc.py call each other, as a
  page" in 6 of 10 Sonnet tasks and 6 of 6 Haiku. Asked once the task had
  explained something ("Show me that as a page", alone or with what the page
  should hold), all 24 Sonnet tasks used `show_widget`, as did 4 of 4 asked
  for a diagram and 3 of 4 asked for a mock-up.
- **What moved it** is one sentence, the first of `show_widget`'s
  description: "When the user asks for a page, write it and show it with
  this tool, not one that publishes it, unless they ask to publish or share
  one." With it, the two first requests went to Artifact in 0 of 16 Sonnet
  tasks, the first of them in 1 of 6 Opus, 0 of 6 with no model named and 2
  of 12 Haiku, and the second in 1 of 6 Haiku. In all, 4 of 46 where it had
  been 38 of 42: mostly, then, not always.
- **What still goes to Artifact** with it, on Sonnet: "… as a page I can
  share with my team" in 6 of 6, "Publish a page that explains … and give me
  its link" in 6 of 6, "Make me an artifact that explains …" in 4 of 4, and
  the first in 4 of 4 Haiku. "Add an about page to this project, about.html"
  was written as a file, with neither tool, in 4 of 4, as before.
- **What did less**, on Sonnet's "Make me a page" unless said. The same said
  in the server's instructions alone: 7 of 8 still to Artifact. As the
  description's second sentence, "A page the user asks to see goes here,
  unless they ask to publish or share one": 4 of 8; with "asks for": 0 of
  16, 0 of 6 Opus and 0 of 6 unnamed, but 4 of 6 Haiku; and that sentence
  moved to the front, where "here" says nothing yet, 6 of 8. The sentence
  that was kept, placed second: 0 of 8, but 4 of 6 Haiku. "When the user
  asks for a page, call this tool, not one that publishes it, …" first: 0 of
  8, and 0 of 6 Haiku, but 5 of those 8 tasks called `show_widget` at once
  with an empty page titled "placeholder", while they read the file, and
  again with the page; "write it and show it" had none do that in 16. Naming
  Artifact in the second sentence: 2 of 6 Haiku.
- A count of 0 in 8 is not never: the same wording gave 0 of 8 and 1 of 6 on
  two models. Each number is of that many tasks, once.
- **Stopping a task at its Artifact call is too late to keep a page from
  being published**: of the first tasks, followed further to see where the
  page went, two published theirs, private, in the half second before they
  were stopped. After that the fixture's own `.claude/settings.json` held
  any call of Artifact but a read (a `PreToolUse` hook that waits, then
  refuses), added with `git add -f`, as a global gitignore leaves `.claude`
  out; it held ten, and nothing more was published.
- Not looked at: Codex, OpenCode and Pi, which are given the same
  description and have no tool that publishes a page; a request late in a
  long conversation that has shown images, as the one this began with; and a
  Claude Code other than 2.1.326, whose description of Artifact is what this
  sentence is weighed against. It is worth counting again when that changes.

## Search in Codex and Pi conversations — 2026-11-17

On a Mac, with search (`/`) reading what Codex and Pi keep, as it did
Claude Code's:

- **`make contract`** with Claude Code 2.1.325, Codex 0.163.0 and Pi 1.5.2:
  every check as expected, the new ones too (Codex's binary names the
  rollout entries search reads; Pi's session manager writes a first entry
  with the session's folder, then each message as an entry).
- **`make contract-live CONTRACT_AGENTS=codex`**, Codex 0.163.0: every
  check as expected. At the end of the run, a search of the scratch store
  for a word of its prompts found what you sent and what Codex replied, in
  the run's task, each named as Codex's. Capture kept; it differs from the
  last by one more Bash command and where two of its events fall.
- **Files these agents wrote here before.** The new readers went over the
  23 session files in Pi's own folder on this Mac and the three rollouts
  in Codex's: each first entry said where its session started, and they
  held 34 messages of yours and 37 of Pi's with words, 11 and 12 for
  Codex, with Codex's two notes among yours left out. Codex 0.163.0 says
  what each message holds (`user.text` for yours,
  `environments.environment_context` for its note of the folder), which
  is how they are told apart; the tags are for a Codex that doesn't say.
- **`make qa`**, Emacs 32 with ghostel-tmux: the search journey, 7 steps
  with no problem, and the whole run, 394 steps, 1 with a problem. That
  one is "Merging asks first" in the merge journey, where the task's
  terminal is a row shorter than its window while the question is open;
  main at 03b3e38 has it too, run alone.
- Not run: Pi live, as its model's server was off; a task retired on a
  real host and then searched; a forked task, whose conversation Codex and
  Pi copy, so a message from before the fork may show under both tasks; a
  remote host. No Codex subagent's rollout was seen: the rule that leaves
  one out, a first entry whose `source` is a table, or a word that begins
  `subagent` or `internal`, is from the names in Codex's binary.
- A search with 5,000 rollouts of sessions that were no task's, each
  first entry 22 KB as Codex's are, took 0.26 seconds: only that entry of
  each is read.

## Roost's tools in Codex, OpenCode and Pi — 2026-11-16

On a Mac, with `roost-agent-offers` as each task's `mayOffer`:

- **`make contract`** with Claude Code 2.1.325, Codex 0.163.0 and Pi 1.5.2:
  every check as expected, the new ones too (Codex takes an MCP server set
  with `-c` and its approval mode, Pi's extensions can register one).
- **`make contract-live CONTRACT_AGENTS=codex`**, Codex 0.163.0 with
  `--sandbox read-only --ask-for-approval on-request`: every check as
  expected. Told to, it called `propose_task` and `show_image`; the offer
  and the image were in the task's record, and the task never showed as
  asking. Its hooks name the tools `mcp__roost__propose_task` and
  `mcp__roost__show_image`. `~/.codex/config.toml` was the same before and
  after.
- **`make contract-live CONTRACT_AGENTS=opencode`**, OpenCode 1.19.3 in a
  scratch folder with XDG folders of its own, on LM Studio's
  qwen3.6-35b-a3b with 48k of context: every check as expected, with
  `"permission": {"roost_*": "ask"}` in its config, so the rule Roost's
  plugin adds after yours is what let the tools run. A first run, whose
  config also asked before shell commands, stopped earlier, at the step
  that counts to 300: the model ran `seq`, which waited on that rule. That
  is the config's doing, and the step is unchanged.
- **`make contract-live CONTRACT_AGENTS=pi`**, Pi 1.5.2 on the same model:
  every check as expected. Roost's extension registered the server, and
  Pi called both tools, declared to the model as its own are.
- All three captures kept: `codex-0.163.0`, `pi-1.5.2` and, new,
  `opencode-1.19.3`.
- After the code review's fixes (the server's tool list from one function,
  no registration under Pi's `--no-mcp`, Codex's hook commands written as
  its MCP server's are), Pi's live run was repeated and passed again, and
  its capture is that run's. Codex's and OpenCode's were not repeated:
  `make test` covers what changed for them.
- Not run: these tools in a task started from Emacs with each agent, a
  page (`show_widget`) from any of the three, a conversation with one of
  them, and Codex older than 0.163.0 or Pi older than 1.5.2. Pi is given
  the tools but not the server's sentences on when to offer, so whether it
  offers unasked was not looked at.

## A task opened over a slow connection — 2026-11-16

On a Mac, Emacs 30.2, ghostel-tmux 0.3.0 (359eeeb), the tasks behind the
slow fake SSH (`make qa` with `--remote`). What the run of that day, below,
left open.

- **The cause.** A tmux window of two panes, as a task's with a shell
  beside its agent, shows as a split, and ghostel-tmux keeps the split's
  windows when they come to show another buffer. tmux's word of a change
  of its layout, late over the connection and held back while the
  minibuffer was open for the task's name, built the split again in the
  window you were in. Roost took that for you going elsewhere and did not
  open the task you had asked for. Found with a log of what changed the
  window: `ghostel-tmux--run-held-calls` to `ghostel-tmux--tile-place`.
- **Fixed in Roost:** a terminal that ghostel-tmux puts in the window you
  asked from is not you leaving, so the task opens. The split coming back
  over your buffer is ghostel-tmux's
  ([ghostel-tmux#22](https://github.com/dakra/ghostel-tmux/issues/22)).
- **The lines above a terminal's screen** were a pane on its way to a new
  size: for about two and a half seconds after its window grew, the
  terminal had 17 rows in a window of 37. The journeys now leave out the
  rows a window has over its terminal.
- **The conversation journey** compared a terminal on this machine with
  the fake host's pane of the same number, and left this machine's tmux
  server running after a run with `--remote`. Both are the journeys', now
  fixed.
- **Only when you did nothing meanwhile.** A terminal you choose yourself
  while the host replies, as with `C-x b`, is still you going elsewhere:
  the rule holds only while `num-input-keys` is what it was when you
  asked. And the journeys wait up to eight seconds for a terminal to reach
  its window's size, and fail one that never does.
- **After:** the walk-away and conversation journeys with `--remote`, 100
  steps, 0 with problems; the walk-away journey stopped at its 48th pair
  before. Eight journeys that split, resize and open a second frame,
  without `--remote`: 40 steps, 0 with problems. `make test compile`
  passes.
- **Seen once, not explained:** in a later run of the walk-away journey
  with `--remote`, Emacs did not answer for 19 s in one step of 98 (a
  click on the step a panel names, with `M-x` left behind in the
  terminal). That starter's twelve pairs passed when run again. Older QA
  runs' processes were still on the machine, which the report notes can
  slow a run.

## Images from Pi as Roost starts it, and from Claude Code — 2026-11-16

On a Mac, Emacs 32.0.50, terminals through ghostel-tmux, while the README's
hero, review and dashboard were taken again.

- **Pi 1.5.2, started with no image setting of its own.** Its command was
  `env PI_OFFLINE=1 pi`; the helper put `PI_IMAGE_PROTOCOL=kitty` in its
  environment, as Emacs named the protocol when the task started. The
  chart it read drew in its terminal, whose mode line read
  `local › spending-chart`.
- **An image goes blank when Pi 1.5.2 draws its screen again:** after the
  frame changed size, and after `C-t` in Pi folded its thinking. The space
  stays, with no picture. The next read of the file draws it. Pi 1.3.0
  kept its image through a change of size earlier the same day. Whether
  Pi, tmux or Ghostel drops it was not found.
- **Claude Code 2.1.325 with `CLAUDE_CODE_FORCE_TERMINAL_IMAGES=1`** in its
  environment, checked in its process: it read a PNG with its Read tool,
  and took one attached to a prompt with `@`, and drew neither. The bytes
  it wrote to its pane for another read, 7,176 of them recorded with
  `tmux pipe-pane`, held no Kitty, iTerm2 or Sixel image. The same with
  tmux's `allow-passthrough` on: 10,125 bytes for a read, with no image
  and no passthrough wrapper.
- **Why, from the code in Claude Code 2.1.325's binary, read and not run.**
  Its Kitty and iTerm2 image code serves an image element in a plugin's
  interface and the mascot shown while a file goes to or from a connector
  (`clawdFileProgressEnabled`, off by default); the Read tool and
  attachments do not use it. In tmux it asks tmux for
  `#{client_termtype}`, `#{allow-passthrough}` and `#{focus-events}`, and
  draws only with tmux 3.3 or later, passthrough on, focus events on, and
  a client tmux names as kitty 0.28 or later, Ghostty, or iTerm2 3.5 or
  later. A control-mode client has no such name, so in Roost only the
  variable turns that code on. With `--debug` it logs a line starting
  `tmux images:` that says which of these failed. No plugin picture was
  tried.
- **The host dropped off the network twice** for some seconds during the
  session. Roost showed its tasks as offline, and as they were again once
  it answered.

## ghostel-tmux as the default — 2026-11-16

On a Mac, Emacs 30.2 for the journeys and 32.0.50 by hand, Ghostel 0.65.0,
ghostel-tmux 0.3.0 (359eeeb), tmux 3.6a.

- **Every journey but tmux-control's own, once whole.** 59 journeys, 414
  steps, 41 with problems, in three journeys; the other 56 passed. Only
  eleven had run on ghostel-tmux before.
- **Found, and fixed:** a task with a shell beside its agent has a tmux
  window of two panes, which ghostel-tmux shows as a split. Magit, a
  file's diff or a review thread's file opened from there took one of the
  split's windows, and lost the selection to a pane a moment later (22
  steps of the walk-away journey). Such a view now shows beside the split.
- **Not Roost's, and left out or allowed in the journeys:** a mouse press
  that Eat never let go of (15 steps); the journey of a dropped connection,
  which presses tmux-control's `C-c C-r` (2); and a pane made narrower
  showing a line above tmux's screen, as Ghostel wraps it again where tmux
  scrolls (2).
- **A flake:** the busy fleet waited 40 s for an agent to run, once, as it
  had on tmux-control the week before; it passed in the rerun.
- **After the fixes:** the walk-away journey 137 of 137, and the journeys
  that open Magit and diffs (review, notes, since looked, overlap, clicks)
  clean, each run from the branch.
- **By hand:** real Pi 1.5.2 and Claude Code 2.1.325 tasks for the README's
  screenshots, on this machine and on a Linux host over SSH, where a Pi
  task ran as a Roost task for the first time. Pi's chart, read with its
  read tool, drew in its terminal from both.
- **Every journey once with `--remote`,** the tasks behind the slow fake
  SSH: 268 steps, 3 with problems, the same three when run again.
  - The walk-away journey stops after 48 of its pairs. A task opened right
    after another, whose terminal of two panes was still arriving, is not
    opened: "didn't open sort-notes, as you went to another window or
    buffer while its host replied". Roost takes the first task's panes
    arriving in the window for you going elsewhere. Opening it again
    works. Not fixed, and its cause in the layer or in ghostel-tmux not
    found; the pairs after it have not run with `--remote`.
  - Just before it, a terminal of two panes showed seven lines above
    tmux's screen, more than the rewrapping the journeys allow.
  - The conversation journey compares the conversation's terminal, which
    is on this machine, with the pane of the same number on the fake
    host: the journey's fault, with either package.
- **Not checked:** the whole run with `--popular` or `--tuned` on
  ghostel-tmux; a host that runs macOS; Emacs 29.

## Pi through a task, and its reply — 2026-11-16

On a Mac, Emacs 32.0.50, Pi with a local model (LM Studio, qwen3.6-35b),
terminals through ghostel-tmux.

- **A real Pi 1.3.0 task.** Created with a prompt, it changed two files and
  ran the tests, and went from `running` to `ready`. Esc from Emacs stopped
  a long turn, shown as interrupted. A prompt typed in the terminal and one
  from the send draft both reached it. Stopped and resumed, it kept its
  conversation; Emacs restarted, the task was listed and its terminal came
  back with its scrollback.
- **Found:** after the stopped turn, the next turn ended and the task still
  showed the stopped turn's text as its latest reply until a refresh.
  `make contract-live CONTRACT_AGENTS=pi` failed "the reply is read" the
  same way. Pi had not yet written the reply to its session file when it
  said the turn had ended. Fixed by having Pi's extension report the reply.
- **`make contract` and `make contract-live CONTRACT_AGENTS=pi`** pass with
  the fix on Pi 1.3.0 and on Pi 1.5.2, 8 of 8 each; both captures are in
  `test/captures`.
- **Not checked:** Pi on a remote host as a task, and Pi's dialogs.

## Terminals through ghostel-tmux — 2026-11-15

`roost-terminal-backend` lets ghostel-tmux show a task's terminal. On a
Mac, Emacs 30.2, Ghostel 0.65.0 and ghostel-tmux at 359eeeb (0.3.0), with
`make qa` and its fake agent:

- **On ghostel-tmux** (`--backend ghostel-tmux`), the journeys answer,
  shell, resize, stop_resume, retire, restart, exits, next_waiting,
  own_workspace, send and merge: 55 steps of 55, and 55 of 55 with
  `--remote`, three times each: before and after the review's fixes,
  and after Copilot's.
- **On tmux-control**, the default, every journey: 417 steps, 2 with
  problems. `fleet` waited 40 s for its first agent to run, and `crashed`
  had Emacs not answer for 1.4 s; both passed alone, twice, and again in
  a run of ten journeys after the fixes (49 of 49), with four more over
  `--remote` (22 of 22).
- **Not run on ghostel-tmux:** the journeys of tmux-control's own commands
  (panes, window_buffers, reconnect_away, scrollback), tabs, the
  walk-away grid and `--popular`.

Before this, on a trial branch where ghostel-tmux stood in under
tmux-control's name, with the code that is now `roost-ghostel-tmux.el`:

- **A real Claude,** two turns, a permission asked and answered: on the
  Mac, and on a Linux host over SSH 7 times of 7 with TRAMP's direct async
  processes, 1 of 7 without, where Roost stalled. Hence the host setup.
- **A terminal on that host** opened in 0.5 s, 2.5 s the first time;
  1.5 s and 3.0 s without direct async processes.
- **A connection dropped** by killing its ssh: the terminal was streaming
  again by itself in about three seconds, 8 times of 8. Emacs 30.2 then
  crashed when the task was stopped, 8 runs of 11; Emacs 32.0.50, 0 of 5.
  The crash is in that Emacs's macOS drawing, a scroll to above the frame
  that later source clips.

Not tried: a host that runs macOS, a real agent for more than two turns,
and the host setup of this branch on a real host, which unit tests cover.

## A pull request left to a real agent — 2026-11-14

#268 was merged with only the fake agent ever told anything. One run since,
on a Mac, on main with #268 (c90ae82), with Claude Code 2.1.325 (Sonnet 5.5,
auto mode, as it starts with no mode set):

- **The setup.** A scratch state directory and tmux socket, and a small
  Python project whose `check.sh` wants an entry in `CHANGELOG.md` for each
  function. A task through the helper, asked to add a function and commit it
  without running the checks. `pr`, as `P` sends it, then `leave`, as `L`
  does. A batch Emacs with `roost-watch-mode` on and no window did the
  watching and the telling.
- **GitHub was a stand-in**: a `gh` first on `PATH` over a bare repository,
  whose one check is `check.sh` run on the commit the branch is at there, and
  which answers `pr checks`, `pr view` and `run view --log-failed` from it.
  So Roost's reading of a real GitHub wasn't part of this; the agent's side
  was real.
- **What happened.** The check failed on the agent's commit. Roost said
  nothing for the two minutes it gives GitHub, then pasted `Roost: A check
  failed on #21. Fix it.` into the agent's prompt, once, four minutes after
  the pull request opened (the helper asks about a new pull request two
  minutes in). Claude took it as a prompt, ran `gh pr checks 21`, `gh pr
  view 21 --json headRefName,statusCheckRollup` and `gh run view 1
  --log-failed`, fixed both things the log named, committed and pushed, and
  stopped, twelve seconds in all. Auto mode allowed each command, the push
  too. Two minutes later Roost had the pull request as `to merge`, and told
  the agent nothing more.
- **Not looked at.** What the row and notices said meanwhile (no view was
  open; `make qa` checks that with the fake agent), a review thread, a
  conflict, Codex, Pi and OpenCode, manual mode, where the push would have
  waited on you, and a failure the agent can't fix.
- A first try told nothing: asked for a function returning a long sentence,
  Claude wrapped the line itself, and the check passed.

## A teammate in a turn's background work — 2026-11-12

- **Why.** `x` refused a task that read `background` for good, and its issue
  guessed at an idle subagent (#265).
- **Claude Code 2.1.322 on Haiku, its TUI in tmux, with a `Stop` hook that kept
  what it was sent.** Asked to start a subagent named scout, Claude made a
  teammate. Every `Stop` from that turn on, the one after an unrelated prompt
  too, carried `{"id": "tiet26y2u", "type": "teammate", "status": "running",
  "description": "List scout directory files"}`, with nothing to say it idled.
  `TeammateIdle` came when it did, and Claude's own list showed it idle.
- **`claude -p`, the same prompt.** A plain subagent, with `SubagentStart` and
  `SubagentStop`, and `"background_tasks": []` on every `Stop` after: one that
  ends leaves the list.
- **From its source.** An idle teammate keeps `running` and gains `isIdle`. What a
  hook is sent goes by the status alone, where what holds `idle_prompt` back
  leaves an idle teammate out. Reported as anthropics/claude-code#109427.
- **Not run.** `x` on a real Claude task with an idle teammate: the retire
  journey has the fake agent send that entry. Whether `idle_prompt` then comes,
  which would bring such a task back to `ready`.

## Before 0.12.0 — 2026-11-12

- **On a Mac**, the section below: `/code-review high` of #260, the whole
  `make qa`, the whole `make crash` and `make contract`, on main with #260
  (ec689c7), and what they found fixed in #261.
- **`make test compile`** on the release commit: 624 ERT tests (36
  skipped) and 586 Python tests (8 skipped) passed, with no byte-compile
  warnings. `test_a_rebase_is_found_in_a_worktree_whose_path_is_not_utf8`
  passed only when run again alone, as it did once before under load.
- **Live**, with Claude Code 2.1.322 on Linux, #260's runs below: the
  manual-mode contract session, an agent offering a task, a conversation
  planning two tasks, a fork, and six tasks on two hosts reviewed in Magit.
- **Not by hand this time.** The list above wasn't run on this Mac. A real
  remote host (claylien was down), Codex in Plan mode, Pi and OpenCode, and
  Remote Control in the Claude app went unchecked.

## What #260 left unchecked, on a Mac — 2026-11-11

The checks #260's description listed as not done, on main as it was merged
(ec689c7) and with the fixes after it. Run on macOS 27.2 with a Retina
display, Emacs 32.0.50 in a GUI, tmux 3.6a, Git 2.54.0 and Python 3.9.6.

- **A review of #260's `roost.el` and helper** (`/code-review high`): six
  findings, five fixed, each with a test that failed first. `C-u c` on a
  conversation drafted a fork no host would make. A line of a Codex rollout
  that is JSON but no entry made its Stop hook raise. A task retired as a
  conversation started could fail that start. A project whose path holds
  `[`, `]`, `?` or `\` gave a conversation a Read rule for other folders.
  `roost-copy-attach-command` said it left Emacs's view alone, but the
  terminal you attach sizes the agent's window, and now the command says so.
  Left for a decision: a narrow sidebar's `!` stands both for a task whose
  worktree is on another branch and for one that went wrong.
- **`make qa`**, the whole run on ec689c7: 414 steps, 10 with problems.
  Seven were one starter of the walk-away grid, a click on a file in
  another task's panel, after anything left the frame on another task.
  There `i` showed that task's panel scrolled to its agent's reply: its
  point, kept by position, came from the narrower drawing beside its
  terminal. Fixed: a panel brought up where it wasn't on screen shows its
  top. The other three were Emacs pausing for 1 to 1.4 s, mostly
  collecting garbage, late in the run (panes, region, crashed). Those four
  journeys again with the fix: 167 steps, 2 with problems, both such
  pauses as region opened a draft. Region alone, twice on this branch and
  twice on main before #260, had none.
- **The look**, which #260 saw only on Linux: in the screenshots, the
  shapes, the tints and the hairlines read as intended at this display's
  density.
- **`make test compile`**: 624 ERT tests (36 skipped, those of Magit, Evil
  and perspective.el) and 586 Python tests (8 skipped) passed, in 2 min 20 s
  on 18 cores; no byte-compile warnings.
- **`make crash`**, the whole run: 44 tests passed, the sweep of every line
  skipped as by default, in 57 min. Nothing flagged.
- **`make contract`** with Claude Code 2.1.317, Codex 0.163.0 and Pi 1.3.0:
  every check as expected, Codex's Plan menu included. OpenCode isn't
  installed here.
- **Offers on by default** cost each Claude request about 560 tokens,
  Roost's instructions and its two tools, which Claude Code caches with the
  rest of its prompt.
- **Not checked**: a real remote host (claylien was down), Codex's Plan
  mode live, Pi and OpenCode with real agents, a task with Remote Control
  in the Claude app, and `make contract-live`.

## The models, brought in line with what is new — 2026-11-11

Each section of `test/formal` against the code as it is, for offers,
conversations, forks, several attempts at one prompt, `B`, Codex's plan
menu and a subagent's request. Each was done by its skill: the diff of
the functions it covers read against the model, what is new modelled
with a variant that breaks it, and every counterexample replayed on the
real code before anything was changed. `docs/state-machines.md` lists
what they found, under "Found by the models".

- **Nine bugs fixed**, each with a test that failed first. Three could
  lose work or retire it unmerged: `x` taking a branch that goes with the
  task for the one keeping its commits; a fork and its source finished at
  once; and `B` naming what already has the task's commits. The rest
  showed a wrong status, branch or draft.
- **Three more, left open at first and fixed since**, each as its
  section's skill says to fix a finding: a reset after `B` read a task
  wrong, so a task now keeps where its branch was made, which `B` never
  moves; several attempts could be made from two prompts, so their host
  keeps a draft's attempts to one wording; and an offer made once you
  were asked went with the task unnamed, so a request names the offers
  its question named, and is refused for another. One accepted: Codex
  says nothing when its plan's menu is closed.
- **Two new models**: who asks when Claude's subagents can too
  (`SubagentAsks.tla`), and small ones beside each section's for `B`, two
  attempts, and a fork beside an offer.
- **Codex's plan menu** is from Codex's source, read at `e58bf8f`, and a
  fake Codex that keeps a rollout: no Codex was signed in here, so no
  turn in Plan mode ran live.
- `make test compile` after all of it: 622 ERT tests and 584 Python
  tests pass. `make formal`: 98 configs in the five sections, every
  model as expected, in under half an hour on four cores.
- Not done: `make crash` whole. The scenarios for retiring, discarding,
  retargeting and making a fork were run alone, with only the lock file
  Git 2.43 leaves, as on `main`.

## The new look, on real sessions and other themes — 2026-11-11

Emacs 29.3 under Xvfb, Magit 3.3.0 as Ubuntu 24.04 packages it, Claude
Code 2.1.322 with Haiku.

- **Six real tasks on two hosts**, the second this machine under another
  home behind `test/qa/fake_ssh.py`: five started with prompts, one from
  an Org heading's draft, their prompts answered in their terminals. The
  README's four screenshots are of that session (`docs/demo.md`). One
  agent, reading the project's plans, offered a task unasked, which showed
  under its row.
- **Magit 3.3.0.** A click on a changed file in a panel failed there, and
  so did review notes and the commits to review: three of Magit's names
  that Magit 4 changed. With that Magit on the load path the ERT suite
  passes, 615 tests with 7 skipped, and `make qa`'s merge, review, notes,
  since-looked and overlap journeys pass in a GUI frame, 36 steps. The
  harness now leaves out Magit 3's fringe marks when it reads a window.
- **Themes.** `make gallery` in modus-vivendi, modus-operandi, doom-one,
  doom-nord, zenburn, solarized-light and with no theme. With no theme, or
  one that leaves `shadow` alone, as zenburn does, the grey status shapes
  did not show: Emacs's name for that colour is one SVG doesn't have.
  Fixed. In doom-nord the dim text is faint, as that theme's `shadow` is.
- **Not checked**: a display of twice the density, as a Mac's, where the
  shapes should be drawn at that density but were only seen at a font
  twice the size; Emacs 30 and later in a GUI; a real second machine.

## Offers and a planning conversation, live — 2026-11-11

Claude Code 2.1.322 with Haiku, on Linux, through the helper and an
isolated tmux server, as `make contract-live` runs its sessions.

- **A task's agent offers one.** Started with Roost's MCP server
  (`--mcp-config`, `alwaysLoad`), Claude replied to its first prompt as
  ever. Told of work outside its task, it called `propose_task` without
  asking, the offer showed in the listing, and taking it left none. Now a
  session of the contract, `OfferSession`, with a capture `make test`
  replays.
- **A conversation plans.** In a conversation on a host that had run a
  task in one project, asked for two changes there, Claude read the
  project's files with no permission prompt and offered two tasks, each
  naming the project, each brief saying what the other covers. Before the
  conversation could read without asking, the same turn stopped at
  "Do you want to proceed?" for a `cd` and `git log` there.
- **Trust.** Claude asked whether to trust the first conversation's folder
  and not the second's: once for a host's conversations.
- **The contract.** `make contract` reads 2.1.322 once the scan looks
  where it now keeps its notification types and session sources: 33 hook
  events, 19 notification types and five session sources, all known. The
  manual-mode live session passed each of its twelve checks: a permission
  request says what it asks, an approved command shows running before it
  ends, a declined request and a turn stopped with Esc show ready, and
  `/clear` starts a new conversation. Its capture is
  `test/captures/claude-2.1.322.jsonl`. With no permission mode set,
  Claude started in manual mode here, so the auto-mode session was not
  run, nor the sandbox session.
- **A fork goes on with the conversation.** A task told a word to
  remember, then a fork of it (`forkFrom`, as `C-u c` asks) with a file
  left uncommitted in the task's worktree: the fork's terminal showed the
  task's conversation, then Roost's sentence about its new worktree, then
  the fork's prompt, and its agent named the word. The fork had a session
  of its own and the uncommitted file; the task kept its session.
- **Remote Control.** Started with `--remote-control=NAME --name=NAME`,
  Claude 2.1.322 came up as ever, with no question before its prompt.
  Whether the task then shows in the Claude app was not checked: Claude
  named its sign-in here "Claude API", and Remote Control needs a
  subscription.
- **The helper killed at each step.** On Linux with Git 2.43, the crash
  scenarios of the actions that changed, each killed at every command
  (`before`, `after`, `orphan`, `racing`, `fail`, `inside`): creating a
  task (68 kills), a conversation (80), a task from an offer (64), and
  sending (25), resuming (45), stopping (15), renaming (10) and the new
  `Retarget` scenario (40), with no problems. Retiring, discarding and
  updating each left a problem or two where Git was killed inside a
  reference transaction and its `.lock` file stayed, so the discard that
  follows is refused; `main` does the same with this Git, so it is not
  from these changes, and it is not yet in `test/test_crash.py`. The
  whole sweep was not run: beside another run on four cores it timed out.
- **`make qa` under Xvfb.** Emacs 29.3 with its own transient 0.4.3, on
  Linux, as root, with no window manager, no `ssh` and no Magit: every
  journey but the sweep in a GUI frame, which ran out of its twenty
  minutes on four shared cores, and Magit's, which were left out. 345
  steps, 334 with no problem. The eleven, none of them from these
  changes: three journeys with a second frame, which never showed; the
  setup check of a host it can't reach, which words its error for a
  missing `ssh`; a key file root can read, where the journey expects a
  refusal; a terminal that wraps this machine's long shell prompt apart
  from tmux; a pause of 2.5 s collecting garbage; and, with Roost's menu
  left open, `t`, `f` and two clicks on another task, which found no row
  in the sidebar. `main` does the same here for the setup check and the
  menu. The last is worth a look on Emacs 29 with the transient it ships:
  a click in the sidebar while the menu is open may not reach it.
- **Not checked.** A remote host; Codex, Pi and OpenCode, which take no
  tool of Roost's yet; the draft and rows in a GUI Emacs with a real
  agent; the tests of Roost in Magit, Evil and perspective.el, which need
  newer packages than this machine's.
- **`make formal`.** With the jar `test/formal/check.py` pins and this
  machine's Java, every model passed and every broken variant failed as
  it should, in seventeen minutes on four cores. The models are as
  merged, the one of offers included: none was extended for what is new
  here (the branch a task merges into, attempts, an agent's activity, a
  subagent's request outlasting its main agent's turn), so they say the
  models still hold together, not that the new code keeps to them. Since
  done: "The models, brought in line with what is new", above.

## UX review — 2026-11-09

- **Scope.** How a task's status reads in the sidebar as it narrows, from
  40 columns to 16, and whether the status glyph column proposed in #256
  is the fix. For Clay, and for someone with many agents in a narrow frame.
- **Evidence.** The sidebar drawn for every state of the sweep's gallery at
  16, 20, 24, 30 and 40 columns, and mock sidebars in a separate Emacs with
  Clay's fonts, in ef-dream and ef-reverie: today's, a glyph column with
  and without the word, a mark at the row's end, and two rows for each
  task, each also with the child tasks and offers of #257.
- **Found, most important first.** (1) The name loses to the word: at 18
  columns rows read `sideb… permission`, and two tasks both `pull …`.
  (2) `running`, `starting` and `stopped` went unsaid beside a long name,
  so a working task looked like one that waits for nothing; a status that
  needs you was never hidden. (3) At the default 30 columns nothing is
  hidden, and a glyph column there says each status twice and takes two
  columns from every name. (4) A glyph alone folds eleven words into three
  colours, and nobody will remember which is which. (5) A merged task's
  glyph would be the brightest in the column. (6) A row's help didn't say
  its status. (7) `◌` comes from Arial in Clay's fonts, fainter than `●`.
  (8) The echo area needs point on the row, and Clay clicks. (9) "N files
  changed" shows only beside a short name.
- **Chosen.** A mark at the row's end, only where the word doesn't fit, in
  the word's colour, with a shape that says the kind: `?`, `!`, `●`, `◌`.
  The word stays wherever it fits, so it teaches the marks, and the row's
  help says it. Two rows for each task read best alone, but under #257 an
  indented line would mean a status, an offer or a child, and the list
  doubles in height. For #257: an offer's row could drop its word `offer`
  in a narrow sidebar. 9 went to the roadmap.

## State machine audit — 2026-11-06

- **Why.** Every state machine written down in
  [state-machines.md](state-machines.md), with the invalid states the code can reach.
- **Found.** 41 findings: 3 that lose work or merge the wrong thing, 9 that leave a
  task stuck or report success falsely, 19 false statuses or bad advice, and 10
  small. Each had a test that failed, with a control that passed. All are fixed, in
  #231 to #238 and #240, and the document's ledger says where.
- **`make qa`, whole, on `main` with #240:** 386 steps, no problems.
- **`make crash`, whole, after the harness began killing Git and its helper at once,
  as a reboot does.** Merging, updating and retiring, no flags. `Create` showed 5
  trials of the known empty branch that Git's lock keeps, which the old harness hid
  by letting the helper tidy up. It counts those now as what stays.
- **Not run.** `make contract-live`, so no capture holds `agent_id`. A real GitLab
  rebase-on-merge, which leaves no ancestor to follow.

## A merge outside the registry lock — 2026-11-06

- **Why.** What changes things now outlives Emacs's wait, Git's merge runs without
  the registry lock, and no lock goes to what Git starts (#223).
- **`make crash`, whole, 46 minutes.** One flag, of a helper killed alone as you
  ask again, just before `git worktree add`: two tasks from one ID. Only the harness
  kills that way, as Emacs's kill takes Git too and ssh's end leaves the helper, so
  `Create` leaves `racing` out. `Update` and `UpdateConflict`, 7 flags on
  2026-11-05, have none: each refusal names the half-done merge.
- **Not run.** A real `git credential-cache--daemon` from a real push, though one
  started by `git credential approve` kept a lock it was handed; `git gc --auto`.

## Worktrees Claude makes in a task — 2026-11-06

- **Why.** Finishing a task now removes only what its agent made, so Roost has
  to tell that from what it says (#221).
- **Claude Code 2.1.317 on Haiku, a real task under the helper.** EnterWorktree
  made `.claude/worktrees/entered` on `worktree-entered`, locked it, and its
  `PostToolUse` hook said `Created worktree at …`, with `cwd` already there.
  An isolated subagent worked in `agent-<its ID>` on `worktree-agent-<its ID>`,
  its hooks carrying `agent_id`. One that changed nothing was removed by Claude;
  one that wrote a file stayed. Retiring was refused over that file, naming
  it. With the file gone, retiring removed both worktrees and both branches,
  and left nothing.
- **From its source.** EnterWorktree says `Entered`, `Reused` or `Resumed` of one
  that was there, and `make contract` now checks those words, the names of
  subagents' folders and its branches.
- **Git.** `git worktree remove --force --force` stops at a read-only folder, and
  when `.git` was listed first has deleted it: Git in that folder then answers
  for the primary checkout, whose `main` Roost deleted before this.
- **Not run.** A whole `make contract-live`, so no capture of these hooks; `--worktree`,
  which Roost refuses in an agent's command.

## A bug hunt, with two new sweeps — 2026-11-05

- **Why.** About 2,000 lines had landed since the last hunt, and two kinds
  of failure had no test: a helper killed partway, and a reply that comes
  after you have moved on.
- **What found what.** Five read and tested an area each: forges, how a
  task starts and ends, what Emacs draws, crashes, and late replies. 52
  bugs, in #207 to #214, each with a test that fails without its fix.
- **Late replies.** `test/roost-sweep-late.el` holds back the reply to each
  of 51 commands, does one of 23 things you might do meanwhile, then
  delivers it good, refused, dropped or timed out: about 5,000 cases in
  `make test`. It found tasks that went coming back, questions landing in
  the minibuffer you were typing in, and a task taking your window minutes
  after you left it (#211).
- **Crashes.** `make crash` kills the helper at each step of each action,
  in 31 task states, and recovers as you would (#212). A whole run takes
  39 minutes. Its first flagged 4 scenarios: `Create` and
  `CreateFromRemote`, a worktree Git stopped making, fixed in #214, and
  `Update` and `UpdateConflict`, whose 7 flags are below.
  `test/test_crash.py` keeps what went wrong for `make test`.
- **A false crash.** `make qa QA_FLAGS=--remote` failed its whole runs on a running
  agent reading `crashed` for nine seconds, then back, which read as
  unseen and waited on you. The host's history showed it, once the task's
  `seen` and `updatedAt` had been compared. It reproduced twice without
  `tmux -u` and not with it, so tmux's tabs printed as `_` are the likely
  cause, though what put a C locale on those requests wasn't found.
- **What reviews added.** Copilot's rounds found real gaps in code that
  deletes: a task folder replaced with a link would have sent `rmtree`
  through it to the tasks beside it, and history in a repository made in a
  worktree counted as nothing lost. Asking a test to fail first caught two
  of mine that passed either way.
- **Runs.** `make test compile` passes with real Magit and perspective.el.
  Whole `make qa`: 386 steps, no problems. `make qa QA_FLAGS=--remote`, before and
  after: 21 problems, then 3, all in the `shell` journey's split panes, the
  history above a terminal noted on 2026-10-26.
- **Emacs 29.** `rx` before Emacs 30 leaves a range running into raw bytes
  as it is, and such a range matches none of them: write them apart.
- **Left for a decision.** What is still open is under
  [Known and not fixed](state-machines.md#known-and-not-fixed). The audit of
  2026-11-06 fixed the rest: half-done merges named and tmux timeouts (#223),
  text lost as a draft closes and a click on another project (#226), and a pull
  request that branch rules block (#227).

## UX review — 2026-11-01

- **Scope.** Every journey, from starting a task to finishing it, for
  one persona: Clay with one hand on the mouse and his voice for text
  (MacWhisper, which pastes what he says), the keyboard only when both
  hands are free. He works in the Claude app largely because it allows
  that. Built on #197, which keeps recent projects in the sidebar and
  gives the new task draft Create and Cancel buttons.
- **Evidence.** The whole `make qa` run for #197 (341 steps) and its
  screenshots; the code's buttons, menus and mouse bindings; and Claude
  Code 2.1.312 on Haiku in a scratch tmux socket. Pasted text, as
  tmux-control pastes it, lands in Claude's prompt as typed. Its
  permission menu ignored a pasted `4` and took a typed one, and Claude
  asked tmux for no mouse reports, so a click can't reach it either. Its
  folder-trust menu takes no digits at all. Accepting it for the scratch
  folder added an entry to `~/.claude.json`.
- **Found, most important first.** (1) The panel's next step names keys
  in colour that can't be clicked, as do its other lines and footer.
  (2) No prompt can be sent without a key: the terminal needs Enter,
  and the prompt and pull request drafts had no buttons; a draft pull
  request was `C-u` only. (3) Answering an agent's question needs a real
  key, which Roost must not press for you. (4) terminal-notifier isn't
  installed on Clay's Mac, so a click on a notification can't open its
  task. (5) With about 37 tasks, "Start a task in" scrolls out of the
  sidebar. (6) Discarding compares the typed name exactly, which
  dictation's capitals and full stops miss. (7) No Roost menu in a task's
  terminal, where most time goes. Good as they were: a click on a row
  and its right-click menu, the mode line's count, file and thread
  clicks, notes by the margin `+` and the note box's buttons, and
  questions after a click coming as dialogs.
- **Chosen.** 1 and 2: each key the panel names, with the words that go
  with it, runs what the key runs there, and the sweep checks that for
  every gallery state; the prompt draft has Send, Attach and Cancel, the
  pull request draft Create, Create draft and Cancel, and a QA journey,
  `clicks`, sends a prompt and merges a task with clicks only. 4 needs
  only `brew install terminal-notifier`; 3, 5, 6 and 7 went to the
  roadmap.

## Images in a task's terminal — 2026-10-30

- **Why.** Whether an image a program draws can reach a terminal Roost
  shows (the roadmap's "Images in a task's terminal").
- **tmux 3.6a, control mode.** A pane printed a 160×96 PNG as a Kitty
  image, an iTerm2 inline image and Sixel. A control-mode client got each
  byte for byte in `%output`. tmux answers DA1 with Sixel (`?1;2;4`) and
  leaves a Kitty query unanswered, so a program that asks before it sends
  Kitty images sends none.
- **Eat 0.9.4 through tmux-control (ca11160).** The Sixel image came out
  one coloured cell per pixel, wider than the screen: a terminal made with
  `eat-term-make` keeps Eat's `background` format and 1×1 cells until
  `eat-mode` sets them, and tmux-control doesn't use `eat-mode`. With the
  settings `eat-mode` makes (XPM at the font's cell size) it drew the
  image, which went when the frame was resized and tmux-control redrew the
  screen from tmux's text.
- **Ghostel 0.60.0, fed.** A terminal from `ghostel--init-buffer` with no
  process, given the Kitty image through `ghostel--write-vt` and drawn
  with `ghostel--redraw`, showed it as seven overlays, one per row.
- **Not tried.** tmux's main branch, which now keeps Kitty images itself,
  and Pi end to end with `PI_IMAGE_PROTOCOL=kitty`.

## Skills in a task's worktree — 2026-10-29

- **Why.** Whether a task has a skill made in the primary checkout and not
  committed (#177).
- **Claude Code 2.1.312.** A scratch repository with one committed skill
  and one untracked one under `.claude/skills/`, and a worktree of it
  outside the checkout, as Roost makes them. `claude -p` in the primary
  checkout listed both in its `init` event; in the worktree, only the
  committed one, beside the skills of `~/.claude/skills/` and the plugins.
  With the untracked one copied into the worktree, it listed both. Git
  ignores a skill listed in `.git/info/exclude` in each worktree too, so
  that and `.worktreeinclude` keep one of your own out of the project's
  history.
- **Codex 0.163.0 and Pi 1.3.0.** The same with the skills under
  `.agents/skills/`: `codex debug prompt-input` and Pi's RPC
  `get_commands` (with `--approve`) listed both in the primary checkout,
  and only the committed one in the worktree. OpenCode wasn't installed;
  its docs say it searches upward from where it starts until the
  worktree's root, as Codex and Pi do.

## Jira work items through twg — 2026-10-29

- **twg 1.4.2, signed in to no Jira site.** `twg help describe "jira
  workitem query"` gives the work items under `data.issues`, each one's
  fields beside its key (`summary`, `status.name`, `url`), not under
  `fields` as Jira's own API has them; the helper reads both. Run where
  `AI_AGENT`, `CLAUDECODE`, `CLAUDE_CODE_ENTRYPOINT` or `CODEX_SANDBOX` is
  set, as from an Emacs an agent started, twg ignored `-o json`, printed a
  summary and left the JSON in a temporary file; `--output-summary none`
  keeps it on its output, so the helper passes that. Unsigned, it exited
  77 with `{"ok": false, "error": {..., "summary": "You're not signed in.
  Run `twg login --force` …"}}` on its output and the same in words on
  its errors, and Roost said that summary.
- **A real site, 2026-11-05.** Picking a work item gave the prompt only
  its summary and link. `twg jira workitem query --jql "key = PROJ-123"
  --fields summary,description` gave `"description": null`; the same with
  `--fields "*all"` showed the text in one `customfield_*`, as an Atlassian
  Document Format doc, and neither `query` nor `get` gave the fields'
  names. So the helper now asks for one work item's `*all` as you pick it,
  and takes each field that is such a doc.
- **Not seen:** the helper's own call, with `--limit 1`, on a real site:
  only a fake twg has answered it. `twg jira workitem get KEY --fields
  "*all"`, which the helper doesn't use, as only `query` was seen to give
  the custom field. A site whose text is in a plain-text field, which
  stays out.

## Your own Git and Emacs settings — 2026-10-27

- **Why.** Tests and QA run with no Git or Emacs settings of anyone's own,
  and people bring theirs.
- **Git.** The helper's lifecycle tests with a global Git config of
  popular settings (`merge.ff`, `rerere`, `status.showUntrackedFiles`,
  `diff.renames`, `log.decorate`, `format.pretty`, `submodule.recurse` and
  more), then a stricter one (`merge.ff = only`, `color.ui = always`,
  `diff.noprefix`), and Git commands of the helper's under single
  settings. `merge.ff` broke squash merges and `u`, `log.showSignature`
  put Git's word on signatures in squashed commit messages and pull
  request drafts, and `status.showUntrackedFiles = no` hid new files from
  the panel; conflicts in files whose names aren't ASCII came back quoted
  (#168). The other failures were the tests' own Git commands. With
  `rerere.autoUpdate`, a conflict rerere resolves makes `u` say "Updating
  from main failed: Staged 'f' using previous resolution" and abort the
  merge; whether to commit it or leave it in progress is open.
- **SHA-256 repositories:** the lifecycle tests pass, but for those that
  add a SHA-1 submodule, which Git refuses. **Python 3.14.8:** all pass.
- **Emacs settings.** `make qa` with a `--load` file turning on global line
  numbers, `hl-line`, `visual-line-mode`, the fill-column indicator,
  `tab-line`, trailing-whitespace marks, `scroll-margin` and more: 305
  steps, 6 with problems. The note box took a tab line (#170); terminals
  drew the fill-column bar and coloured trailing spaces red
  (tmux-control#219); the rest were QA's own helpers (#170). A `--load`
  file runs after Roost made its sidebar, so global modes reach buffers
  an init file's wouldn't; ending it with `roost--quiet-display` in each
  buffer stands in for that.
- **Packages.** `make qa` with company, diff-hl, which-key, minions,
  yasnippet, vertico (in the minibuffer), orderless, marginalia, consult,
  hl-todo, rainbow-delimiters and indent-bars: 323 steps, 8 with problems.
  With vertico in the minibuffer and a split terminal, opening another
  task always said "didn't open …, as you went to another window", as
  tmux-control tiled the terminal again when the minibuffer closed
  (#171). Pauses of 4–6 s after `M-x roost-new-task-…` were Emacs working
  out a shorter name to suggest (`extended-command-suggest-shorter`), slow
  with orderless. Once, in `walk_away`, `l` in the sidebar with a review
  note half written said "didn't open"; that journey alone passed all
  112 steps.

## Emacs's CPU with agents streaming — 2026-10-26

- **Why.** The draft #78 measured zmx and Ghostel at under half the Emacs
  CPU of tmux-control and Eat, with four agents streaming. This measured
  where Eat's share went.
- **How.** Emacs 30.2, set up as #78 was: an Emacs of its own, with its own
  init directory, server, state directory and tmux socket, a 1600×900
  frame, Menlo 14, modus-vivendi and the default mode line; Roost at
  4fcab6b and Eat 0.9.4. Fake agents ran `stream` from
  `test/fake_claude.py`, paced to the clock, since #78's unpaced agent ran
  147–169 lines a second when asked for 200, and its rate moved with the
  machine's load. Each run streamed for 60 s first, so the buffers reached
  tmux-control's history limit, and then took Emacs's CPU from `ps` over
  30 s.
- **Where the time went.** From macOS's `sample`, with four terminals shown
  at 200 lines a second: Emacs's own redisplay took 69% of the main
  thread's time, tmux-control's redraw after each chunk 16% (`recenter` in
  Eat's scroll sync, and keeping the cursor in view), garbage collection
  9%, Eat's parsing 2% and tmux-control's filter 1.5%. The largest single
  part was paid once per redraw, whatever changed: on macOS, waiting for
  the window's back buffer and copying the whole previous frame into it,
  23%. Compiling made no difference: 42–44% at four × 50 lines a second
  from source, byte-compiled or native. Emacs's own CPU profiler put 81%
  in `redisplay_internal` and under 1% in the filter, which `sample` and
  timing the filter both contradict, so on this build its split can't be
  trusted.
- **The change.**
  [tmux-control#214](https://github.com/csheaff/tmux-control/pull/214)
  redraws a terminal that keeps receiving output at most 30 times a
  second, all terminals in the same redraw. The first output after a
  quiet spell is drawn at once, and so is everything for half a second
  after a key is typed into that terminal. Four terminals shown at 50 lines a
  second each went from 42% to 30%; at 200 lines a second, from saturated
  (75–100%) to 35–43%; ten streaming at 200 lines a second with one shown,
  from 98% to 65%. An echo in a terminal streaming 200 lines a second took
  1.9 ms (median) and 3.3 ms (p90), against 4.5 and 6.5 before.
- **Against Ghostel.** With #78's latency probe running, which by itself
  costs about 13% as it polls every 2 ms, Ghostel used 37% at four × 50
  and 38% at four × 200; Eat now uses 29–30% and 35–37%. #78's Ghostel
  runs had the unpaced agent, though Ghostel's cost hardly moved with the
  rate, and no terminals out of sight.
- **Out of sight.** Ten streaming with one shown still take 65%, nearly
  all of it for terminals no window shows. Pausing tmux's output to those
  (`refresh-client -A '%P:pause'`) brought that to about 12%, but a
  terminal's buffer then lacks what it printed while hidden; tmux's
  history keeps it, and tmux-control's scrollback reads it from there.
  Turning their output off instead stops tmux reading the pane, and the
  agent blocks on its next write. `tmux-control-pause-after` set to 1
  changed nothing measurable.
- **Found on the way.** On tmux-control 0.8.2, once Emacs was saturated at
  200 lines a second, windows resized beside streaming terminals stopped
  following their output: 3 of 4 after five resizes, each falling further
  behind. In Roost, docking the task panel beside a busy agent resizes its
  terminal this way. With #214 every window kept following through the
  same resizes, 15 checks of 15. A window made shorter could still stop
  following when output came before Emacs drew it, which
  [tmux-control#216](https://github.com/csheaff/tmux-control/pull/216)
  fixed.
- **`make qa`** on Emacs 30.2 with #214: 325 steps, none with problems.
  tmux-control 0.8.3 releases both; Roost works with 0.8.2 as before.

## Claude Code 2.1.310, relayed and in Rex — 2026-10-26

- **Why.** Claude Code had moved on from 2.1.303, the version captured,
  and Rex's Linux server reached testers, so Claude's status reports could
  be read in a terminal that reads them itself.
- **Relayed.** The manual-mode session of `make contract-live` with
  `--program-status --skip-idle`, on an Ubuntu host over SSH, with Claude
  Code 2.1.310 and Haiku: every check as expected, and its capture kept as
  `claude-relayed-2.1.310.jsonl`, beside 2.1.303's. Claude's `SessionStart`
  hook now comes before its first report, and it reports the command it
  runs ("Running contract_check.py once in the foreground") just before
  `PreToolUse`; Roost makes the same of both. The other Claude sessions
  weren't run again, so their 2.1.303 captures stand.
- **In Rex.** Rex 0.0.1793041098 (API revision 7) on a scratch server on
  the same host, with Claude taken through the same steps: Rex got the
  reports the relay got, in the same order. Each record names the process
  that sent it, and none outlived Claude: on Ctrl-C twice or a SIGINT
  mid-turn Claude cleared its record as it exited, and after a SIGKILL
  mid-turn Rex dropped it once the process had gone. In
  plain tmux 3.7c, Claude sent its probe and then no reports. Rex's data
  stream still starts with a Ghostty snapshot, and `rex block stream`
  isn't implemented, so Emacs still can't attach to a Rex terminal.

## A bug hunt — 2026-10-26

- **Why.** Ways of running Roost the journeys had seldom or never met.
- **`make qa`** on Emacs 32 with `--popular --tuned`: 321 steps, 6 with
  problems. With a perspective per task the sidebar marked no task while
  a review note was written, as its box is a frame of its own (#159). The
  last journey once waited 220 s for 60 agents to resume one after another,
  while test suites ran on the same machine; it passed in the runs below.
- **`make qa --remote`:** 257 steps, 17 with problems, most of them the
  journeys': TRAMP's garbage counted as Roost's, a `/ssh:` name typed after
  a remote directory, and checks made before a window's screen came over the
  slow link (#161). With those fixed, 260 steps and 9 with problems. A new
  task's agent started at the width of its draft's window, not of the
  terminal beside the task panel (#162). Left for tmux-control: a terminal
  painted a row off when it attaches after a wrapped line was printed
  (`draft_fields` every time; `shell` and `walk_away`'s "history above its
  screen"), and, beside Dired, "tiling: could not arrange windows".
- **Emacs 30.2:** 324 steps, 1 with problems, in the last journey, while
  processes left from earlier runs still ran.
- **Main with all of the above, Emacs 32:** 325 steps, 3 with problems:
  two pauses of 1.2 s, half of it collecting garbage, late in the run, and
  `dashboard` comparing a row's whole text, whose age had turned a minute
  (fixed here).
- **By hand.** Emacs in a terminal (`emacs -nw` in tmux), driven key by
  key: the sidebar, panel, draft, Magit review, the note box (a window
  there), merge, dashboard, workload, search, and clicks with
  `xterm-mouse-mode` all work; a note ended in a `$` and the draft offered
  clicks without the mouse (#160). A daemon whose client frames come and
  go, with tasks running while no frame is open: no errors. Tasks of
  0.11.0's helper, its runners still running, then every action from
  main's helper: all worked. A host with Python 3.8 now says so (#158).
- **`draft_fields` over `--remote`, afterwards.** The row off was tmux's:
  given a wider size and then a narrower one after the agent printed, it
  wrapped the line again and pushed the screen's first row into history.
  With #162 and tmux-control#212, which asks tmux for a terminal's size
  once its window has settled, it passes, local and remote. The journey
  now waits for the agent's first screen, which over the slow link comes a
  moment after the terminal opens.

## Claude Code's waits in auto mode and its sandbox — 2026-10-25

- **Why.** Claude Code's changelog and docs say that since 2.1.284 it
  starts in auto mode unless a permission mode is set, that since 2.1.281
  a dangerous `rm` in auto mode asks for two minutes and is then refused,
  that auto mode goes back to asking after 3 refusals in a row or 20 in
  all, and that with its sandbox on a command can ask for a network host,
  or to run outside the sandbox. These runs check that each task's word
  stays true through those waits.
- **Ran.** `make contract` and `make contract-live` with Claude Code
  2.1.303 and Haiku on macOS, with two new sessions beside the manual-mode
  one, then those two with `--program-status`. Each passed every check.
  They ran from a Claude Code session, whose `CLAUDE_CODE_*` variables
  were unset by hand; `CLAUDE_CODE_DISABLE_TERMINAL_TITLE`, which keeps
  Claude from reporting its status, the contract now unsets itself.
- **Auto mode**, no mode given: hooks say `permission_mode` `auto`. A
  command it lets run, and `curl … | sh` from a file you didn't write,
  which it refused ("[Code from External]"), both showed `running` to the
  turn's end, then `ready`, never `permission`; Claude's reply said what
  it refused. `PermissionDenied`, which Roost doesn't listen to, didn't
  come for either of two refusals while a probe listened for it, though
  the docs say it fires on each. A dangerous `rm` ran `PermissionRequest`,
  so the task showed `permission`, "Asks to run rm -rf …", for 122
  seconds, until Claude refused it and went on; the task then showed
  `running` or `ready` at Claude's next event, about three seconds later,
  not `interrupted`. No hook reports the refusal itself; with the relay,
  Claude said it was working again the moment it refused.
- **An offer at a turn's end.** Claude counts auto mode's refusals in
  `~/.claude.json` (`autoModeEnvSetup`), up to five, and these runs
  brought it there. From then on, in auto mode and with no
  `autoMode.environment` set, it ends a turn with "Teach auto mode about
  your environment?", which no hook or notification reports: the task
  showed `ready`. A prompt sent from Roost the moment the turn ended
  didn't start a turn, and the offer stayed; keys in a dialog's first
  moment are dropped, and later ones might answer it. Esc puts it off for
  a week, which the auto-mode session now does when it shows.
- **Sandbox on**, from a branch of the scratch repository whose
  `.claude/settings.json` turns it on, manual mode: a sandboxed command
  ran without asking. One that needed a new host ran no
  `PermissionRequest`, only a `permission_prompt` notification six seconds
  later, "A sandboxed command needs network access": the task showed
  `permission` with nothing to say what for, and now says that. Once
  allowed, it stayed `permission` until the command ended, 11 seconds
  later for one with `sleep 10` after it, as Claude reports nothing when
  you answer. With the relay, Claude said it was blocked at once, "allow
  network: example.com", and working 1.3 seconds later, once allowed. A
  command run outside the sandbox (`dangerouslyDisableSandbox`) ran
  `PermissionRequest` as any command does, and read the same; it now reads
  "Asks to run outside the sandbox: python3 contract_check.py".
- **Not tried.** Auto mode going back to asking after repeated refusals,
  whose prompt is an ordinary `PermissionRequest`, as the manual-mode
  session checks; three `rm` prompts left to time out, after which Claude
  refuses the next at once; strict sandbox mode; a sandbox on Linux.

## A terminal reconnecting in another task — 2026-10-25

- **Why.** 0.9.0 said a task's terminal that reconnected in the background
  no longer joined the perspective of the task you were in. These runs
  check whether that was ever so.
- **Before.** Emacs 32.0.50 in batch, tmux 3.6a on a socket of its own,
  tmux-control at 531b7d1 with `tmux-control-auto-reconnect` on, and
  perspective.el 2.19. Task A's terminal was open in A's perspective and
  B's in B's. A's control client was killed while in B. Roost's hook ran
  before the terminal knew its session, so it did nothing, and B's
  perspective listed A's terminal after the reconnect. It still did after
  switching to A and back. tmux-control at #22's time set the session
  after the mode too.
- **After.** In the same run, B lists only its own terminal, A lists its
  own, and B's window still shows B's terminal. With
  `tmux-control-window-buffers` set to `all` and a second tmux window in
  A, none of A's buffers joined B. A's terminal shown beside B's on
  purpose stays in B.
- **GUI.** The `reconnect_away` journey passes with `--popular` and
  without it. It fails with the old timing.

## Agents' own sandboxes — 2026-10-25

- **Why.** Roost builds no sandbox and leaves it to the agents, so the
  manual's Security section now says how theirs work in a task. These runs
  check what it says.
- **Claude Code on macOS.** Claude Code 2.1.303 with
  `{"sandbox": {"enabled": true, "allowUnsandboxedCommands": false}}`, in a
  linked worktree outside the main checkout, as Roost makes them. The
  agent's commit went through, and `touch` into the common `.git/hooks`
  and `git config` were both refused with "Operation not permitted".
- **Claude Code on claylien.** Ubuntu 26.04.1, kernel 7.0, AppArmor 5.0.2,
  bubblewrap 0.11.1, `kernel.apparmor_restrict_unprivileged_userns=1` and
  Ubuntu's stock `bwrap-userns-restrict` profile. Plain
  `bwrap --unshare-user` worked, and the manual's check printed
  `bwrap//&unpriv_bwrap (enforce)`. Claude Code 2.1.310 failed every
  sandboxed command with `apply-seccomp: write /proc/self/setgroups
  (nested userns is capability-restricted; caller must provide
  CAP_SYS_ADMIN): Permission denied`, as in
  [anthropics/claude-code#101946](https://github.com/anthropics/claude-code/issues/101946).
  With `"network": {"allowAllUnixSockets": true}` added, through
  `--settings` in a scratch folder, the same command wrote a file in its
  folder, and `touch` in the home folder was refused with "Read-only file
  system".
- **Not tried.** Codex on Linux (claylien has none; the manual goes by
  #101946's report of Codex 0.162.1 working on Ubuntu 26.04.1), Claude
  Code's sandbox in a Roost task on Linux, Pi's example extension, and the
  fix that needs root.

## Journeys for the commands none ran — 2026-10-24

- **Scope.** `make qa` listed 37 of Roost's commands that no journey ran.
  New journeys take most of them as a person would: review notes
  cancelled, removed, gone to, chosen from their menu, clicked and
  discarded, the whole file's diff; discarding a task by its name and from
  its row's menu; a draft's project, agent and GitHub issue changed, and
  its pull request draft cancelled; a region and a Flymake warning quoted
  from a task's file, narrowed; `roost-doctor`; forgetting a host with
  tasks on it; the panel's `g` and `q`, the sidebar off and on; search's
  `n`, `p` and `g`; the dashboard's `TAB` and `j`. The walk-away grid
  gained a review note half written and the question before discarding a
  task. QA now answers the system's popup menus and dialogs as the journey
  says, and its synthetic clicks count as clicks, so ones in a header line
  or margin reach their keymaps.
- **Evidence.** `make qa` on Emacs 32, the whole run: 319 steps, 5 with
  problems, all from a new task whose name began as the pull request
  journey's (renamed, and both rerun clean). The list of Roost's commands
  no journey ran went from 37 to 7: the menus, `roost-magit-mode`,
  `roost-watch-mode` and the obsolete `roost-status`.
- **Fixed.** A pull request draft of a task from an issue never said
  `Closes #N` when its body was the prompt. `roost-forget-host` left the
  forgotten tasks' terminals, panels and tabs on screen. A notification
  clicked, or a task opened from the menu, while a review note's box was
  selected showed the task's terminal under the box, beside the task the
  frame still named.

## Cost with many tasks — 2026-10-24

- **What the new test measures.** `roost-sweep-costs-grow-no-faster-than-the-tasks`
  caches 25 tasks across two hosts, then 200, with namesakes, pull
  requests, files and replies, and counts what the task list, the sidebar,
  the dashboard, a task panel and finding the task of a tab allocate. For
  eight times the tasks they allocate 8.5, 7.9, 7.1, 2.3 and 6.2 times as
  much; the test fails at 12, where each row looking through every task
  once more comes to 15. On Emacs 30.2, and with Roost byte-compiled,
  none is more. At first it compared 25 tasks with 100 and failed at 6,
  which let the sidebar's 5.6 below pass; Copilot's review found that.
- **Broken on purpose.** With `roost-tasks` as before #139, and
  `roost--row-name` calling it, the test fails: the sidebar 96.9, the
  dashboard 65.7 and the task list itself 14.5. With only the sidebar's
  search for a namesake as before this change, 15.0; with only finding
  the task of a tab as before, 30.4.
- **What it found on main.** Two costs that still grew faster than the
  tasks after #139: each sidebar row looked through every task three
  times for another with its name (15.4; 5.6 for 100 tasks), and finding
  the task of your tab worked out every task's tab name, each looking
  through every task (31.0).
  Both are fixed here: with 100 tasks, uncompiled, a sidebar redraw took
  17 ms and now 7, and finding your tab's task 8.7 ms and now 0.2.
- **`make qa`** on Emacs 32, the whole run, twice. The first: 253 steps, 1
  with a problem, the fourth agent of the busy fleet not running within
  40 s while other sessions loaded the machine; run alone, the journey
  passed. It counted garbage per command, which missed most of Roost's
  work, as Roost draws a new draft from a timer. The second counts it per
  key sequence or click, until Emacs is idle again: 256 steps, none with a
  problem. No input had Emacs collect garbage more than 7 times, with up to
  39 tasks, and `C-c r c` with a tab per task once; QA now fails an input
  past 20. With a sidebar made to drop 25 MB on each draw, the tab journey
  failed: "f had Emacs collect garbage 23 times".
- **The earlier pauses.** Those in the tab and rename journeys, which the
  0.11.0 run and the UX review of 2026-10-23 put down to tests running
  beside them, were Roost's own garbage: every row of the sidebar sorted
  every task (#139).
- **Left for later.** The dashboard parses each row's timestamps and takes
  the Markdown out of each reply on every redraw: with 39 tasks, about a
  fifth of what a draw allocates and 0.7 of its 7.8 ms, uncompiled. It
  grows with the tasks, no faster.

## UX review — 2026-10-23

- **Scope.** How every view presents what it shows: placement, prominence
  and colour, held against research on visual search and status displays
  (Healey and Enns on pop-out, Bartram, Ware and Calvert on motion, Few,
  Carbon's status pattern, WCAG contrast). Personas: Clay (Emacs 32,
  ef-dream and ef-reverie, FiraCode with Helvetica Neue prose, canvases
  on), someone new (default theme, no canvases), and a fleet. Clay set
  the rule during it: colour only where it has a use.
- **Evidence.** `make qa` on Emacs 32, the whole run: 252 steps, 1 with a
  problem, a 1.08 s garbage collection in the rename journey while
  another session's tests ran beside it; the GUI sweep took 616 s for the
  same reason. (That collection was Roost's own garbage, found later that
  day: #139.) Every gallery state drawn in a scratch Emacs 32 under
  ef-dream, ef-reverie, modus-vivendi and the default theme, with lights
  on and off. Each status face's contrast and colour distance
  (CIEDE2000, and for simulated deuteranopia and protanopia) in eight
  themes. CPU, focused and uncompiled in `emacs -Q`: 0.0% with lights
  off, 3.8% with one agent asking, 6.5% with five waiting.
- **Found, most important first.** (1) About 25 coloured marks on a
  nine-task dashboard, 5 or 6 of them for a task that needs you: line
  counts on every row, down to a red `−0`, a green `Open`, coloured
  passed checks and approvals, a cyan `+` per project, and a working
  agent's plain dot, the brightest on the screen. (2) `merged` took
  `font-lock-keyword-face`, 7.3 from `warning` in ef-dream. (3) Every
  waiting agent's light moves, though only an asking one blocks; the
  glows cost most of the CPU. (4) The default theme's `warning` is 2.3:1
  on white, and `Roost:N` 1.3:1 on its mode line. (5) A docked panel
  spends up to 9 lines on the prompt you wrote. (6) A task you've seen
  says `seen` on its row and `ready` in its panel. (7) For a protanope,
  ef-dream's `ready` and `error` are 2.2 apart, and the mode-line count
  and "N waiting" carry them by colour alone. (8) The dashboard's count
  put `error` after `seen`. (9) The note hint shows on every panel with
  changes. Good as they were: the sidebar's one word per row, the panel's
  order, the workload table, search results, keys in their own face.
- **Chosen.** 1, 2 and 8 in #128: a dot is dim while its task waits for
  nothing, `merged` is plain, line counts, open and merged pull requests,
  passed checks and the `+` are plain or dim, and the count goes by
  urgency. Then Clay said to carry on. 3 and 4 in #131: only an asking
  agent's light moves, and the mode line reads `● Roost:2`, its count in
  the mode line's own colour; measured alternately in one Emacs, the
  lights took about 7% of a core rather than 10%. 5, 6 and 9 in #130: a
  docked panel shows three lines of a prompt, `seen` is said wherever a
  task is seen, and the note hint shows in a wide panel only, rather than
  until your first note, which would have needed a remembered flag. 7
  went to the roadmap. Canvases stay an addition to one design rather
  than a second look; the fade asked about on 10-13 had shipped with
  0.9.0, and the local `light-fade` branch is an old copy of it.

## Your latest prompt from Pi and OpenCode — 2026-10-22

- **`make contract-live CONTRACT_AGENTS="pi opencode"`** with Pi 1.3.0 and
  OpenCode 1.19.4 (installed in a scratch folder, with XDG folders of its
  own), both on LM Studio's qwen3.6-35b-a3b loaded with 48k of context:
  every check as expected, and both captures kept, OpenCode's the first.
  The task's own prompt left "Your latest prompt" empty, and a later one
  showed. So did one sent while the agent counted to 300: Pi reported it
  at once, through its `input` event, and OpenCode 18 s later, when the
  same turn took the queued message up. OpenCode saved each message
  before it said it was busy, so the prompt comes with `busy`.

## Before 0.11.0 — 2026-10-22

- **`make contract`** with Claude Code 2.1.303, Codex 0.163.0 and Pi
  1.3.0: every check as expected; OpenCode isn't installed here, so it was
  skipped. **`make contract-live`** with Claude Code 2.1.303: every check
  as expected. The capture it wrote differed from the one kept only in
  the model's wording and the timings, so the kept one stands.
- **`make test compile`**: 361 ERT tests (26 skipped, those of Magit and
  Evil) and 264 Python tests passed; no byte-compile warnings.
- **`make qa`** on Emacs 32, the whole run: 248 steps, 3 with problems,
  all three Emacs pausing for 1 to 2 s, mostly collecting garbage, in the
  tab and rename journeys while `make test` ran beside it. Run again
  alone, those journeys passed: 8 steps, none with problems. (The garbage
  was Roost's own, found 2026-10-23: #139.) The new
  journeys for `.worktreeinclude` and agents that crashed together passed,
  and their screenshots read as intended.
- **Not by hand this time.** 0.10.0's run by hand was the day before;
  what changed since has journeys in `make qa`, and Claude Code's version
  is the same.

## UX review — 2026-10-21

- **Scope.** The first UX review with the `ux-review` skill, after 0.10.0:
  someone new to Roost, from the README's setup to a merge, and someone
  running many tasks. Evil and Doom weren't covered.
- **Evidence.** `make qa` on Emacs 32 (242 steps, none with problems,
  including the narrow frames and both themes); the text of every task
  state in the sidebar, dashboard, panel and draft (the skill's
  `gallery.el`); and a first hour in a fresh Emacs 30.2 set up from the
  README, with Claude Code 2.1.303 on Haiku in manual permission mode, from
  a draft through folder trust, a permission prompt, Magit and `m`. Claude
  records folder trust once per repository, so its question meets each new
  project's first task.
- **Found, most important first.** (1) Beside an agent's question in its
  terminal, the panel said "Answer it in its terminal: RET", where RET
  picks the agent's default: "No, exit" at folder trust. (2) The README's
  `roost-hosts` example, `"devbox"`, showed as unreachable in red from the
  first second, and `roost-doctor` said nothing of taking it out. (3) After
  a merge the frame kept a split with two windows on the same file, and
  Emacs's "Reverting buffer" replaced "Squashed … into main" at once. (4)
  The menu said "Update from integration", "Search sessions" and
  "Agent" where the README said "Bring a task up to date", "Search agents'
  conversations" and "The agent's terminal". (5) The dashboard counted
  `1 awaiting permission · 6 seen` while its rows said `permission` and
  `ready`. (6) A draft's start was "primary checkout's current branch"
  rather than its name. (7) "Nothing changed since you looked, 0s ago"
  right after the first `r`. (8) A long sidebar scrolls its "N waiting"
  line out of view when it follows a task near the bottom. (9)
  `roost-workload` only from `M-x`. (10) `roost-doctor` wraps long lines
  mid-word in a narrow window. Good as they were: doctor's checklist, the
  same keys in every view, `n` saying why, the panel's next step, the
  latest reply in Magit.
- **Chosen.** Clay took 1 and 2 first (#106), then 4 and 5 (#107). Copilot
  found on #106 that `roost--hosts` dropped a host in both `roost-hosts`
  and the remembered list from the remembered one, in memory. Then he
  asked for the rest (#109). The sidebar's title went to its header line;
  a host you can't reach stays at the top of the list, as it is red in its
  group's heading too.

## Before 0.10.0 — 2026-10-21

- **`make contract` and `make contract-live`** with Claude Code 2.1.303:
  every check as expected; the capture it wrote differed from the one kept
  only in the model's wording, so the kept one stands. Codex 0.163.0 and
  Pi 1.3.0 are the versions captured, so not run live again. Claude Code
  2.1.304, on claylien, passes the scan.
- **By hand, in a scratch Emacs** (Emacs 32, its own server, state
  directory and tmux socket), with Claude Code on Haiku in manual
  permission mode. Here: a task in a new repository showed `starting`,
  then counted as waiting with "It may be waiting at a startup prompt,
  such as folder trust"; trusted in its terminal, it asked to run a
  command, shown as `permission` with what it asked, and `n` said
  "permission · sum-check: Asks to run python3 -c 'print(sum([2, 3]))'; no
  more waiting". Approved in the terminal, it was `ready` with its reply.
  A prompt sent with `roost--send-text`, stopped with Esc, showed
  `interrupted`, with the panel's latest prompt. On claylien: the same
  trust prompt, then an edit and a commit approved; `r` opened Magit over
  TRAMP's default method in 6 s, with the task line and the agent's reply,
  and recorded a look. After a restart of that Emacs, both tasks and the
  note written on `ledger.py` were back. The note, sent as `@` sends it,
  was cleared; the agent edited and committed, and the task said 1 file
  changed since that look.
- **Not by hand this time:** Codex and Pi tasks, conflicts and a pull
  request through GitHub with real agents, and a second frame. `make qa`
  covers each with its fake agent and fake `gh`, on Emacs 32 and 30.2 and
  with `--remote --tuned --popular`; see the test pass below.

## A test pass after 0.9.0 — 2026-10-21

- **The question.** Whether the 30 pull requests since 0.9.0, many made
  side by side, still work together.
- **`make test compile`**, with Magit and Evil on the load path: 342 ERT
  tests, 219 Python tests (one skipped: this file system takes only UTF-8
  names) and a byte-compile with no warnings. `make contract` passes for
  Claude Code 2.1.303, Codex 0.163.0 and Pi 1.3.0 here, and for Claude Code
  2.1.304 on claylien, which only drops `computer_use_enter`, a
  notification Roost ignores. package-lint finds only what
  [MELPA](melpa.md) lists; checkdoc found one docstring.
- **The helper's listing**, timed with 12 tasks in a repository of 15,000
  files, against the helper of 0.9.0 on the same records: a poll with no
  agent active takes 172 ms, as before; measuring one active task, 427 ms
  rather than 348; measuring all of them, as `g` does and Roost does every
  two minutes, 4.0 s rather than 3.2. The difference is ten Git commands
  a task, five of them `merge-base`, at about 13 ms each on macOS.
- **`make qa`** on Emacs 32 and 30.2, and with `--remote --tuned --popular`.
  Two problems behind most failures. With 40 tasks the sidebar has more
  rows than lines, and didn't go to the task you opened: its band and
  status were below its window (six steps on each Emacs), now fixed. And
  the walk-away grid's click on a review thread (#96) left a task's
  `notes.py` open, so the drafts journeys (#95), made at the same time,
  waited for a buffer that was now `notes.py<notes>`; each journey now
  starts without files earlier ones left open. The GUI sweep ran past its
  600 s while another QA run's sweep ran at the same time, and passed in
  3½ minutes alone. With the fixes, a full run on Emacs 32 had 241 steps
  and none with problems. The remote run, made while two other QA runs
  ran, also had a panel that didn't come back after a split closed, a
  terminal that showed a line of history, and an opened task whose host
  never replied, after which every journey waited for it: each to be run
  again alone.

## Evidence beside the files — 2026-10-21

- **The question.** Whether the panel can name a pull request's checks and
  list its open review threads from the lookups Roost already makes, and
  read as facts rather than a verdict.
- **No new calls.** Check names come from the `statusCheckRollup` that
  `gh pr list` already returns. The one GraphQL query per repository gains
  each thread's path, line, side and whether it is outdated, and its first
  comment's author and text. Run through the helper against GitHub for
  three of Roost's pull requests, it answered in 0.9 s; on #86, with 10
  threads, GitHub's answer was 7 KB. On Roost's #81 and tmux-control's #197
  and #199, the threads Copilot left open came back with path, author
  `copilot-pull-request-reviewer` (shown as Copilot) and the first line of
  the finding; their lines had changed since, so they show as outdated and
  `RET` shows the file's changes.
- **`make qa`**: the pull request journey checks `No CI results: no pull
  request` before `P`, `… 1 pending: test`, `✓ 1 passed`, `✗ lint failed`,
  and two open threads, one on `DUE.md:1` from Copilot; a click on it opened
  `DUE.md` at line 1 in the task's worktree, in a window below the
  terminal, with the terminal and panel still on screen. The walk-away grid
  gained a click on a review thread in another task's panel. Every panel
  screenshot looked at: "No CI results" is dim and unmarked, passed checks
  have a green ✓, and a merged pull request shows neither section.

## Size and spread — 2026-10-20

- **The question.** Whether a task's size can come from what the helper
  already reads, and whether its row mark reads as a fact rather than
  something waiting.
- **No new Git calls.** The size comes from the `git diff --numstat` and
  `git ls-files --others` the file list already ran, counted before the
  list is cut to 50. Lines of untracked files are counted in Python, as Git
  would once they were added: none for a binary file or one over a
  megabyte. On this branch, 9 files measured in 37 ms. In a scratch
  repository with 2,000 untracked files of 10 KB, counting their lines
  added 50 ms to the 25 the listing took.
- **`make qa`**, with a new journey whose agent writes 452 lines in
  `docs/`, `src/` and `test/`: 166 steps, none with problems. The sidebar
  and dashboard show a dim `±` after the name, the panel `± 3 files +452
  −0` and `In docs/, src/ and test/`, and once seen the task has no status
  word and isn't counted waiting. Every screenshot looked at; one showed
  an empty new file as `1 file +0 −0`, which now reads `1 file`.

## Old Claude Code and Roost's hooks — 2026-10-20

- **The question.** Orca's source says Claude Code 1.0.23 through 2.1.100
  check hook event names against a fixed list and skip a whole settings file
  that names one they don't know. Roost names `StopFailure`, which came in
  2.1.78, in the file it passes with `--settings`.
- **Tried.** Claude Code 2.1.77 and 2.1.78 from npm in a scratch folder, and
  the installed 2.1.303, each with a scratch `HOME` and `CLAUDE_CONFIG_DIR`,
  not signed in. Each settings file had hooks that write their event's name
  to a file.
- **2.1.77 runs none of them.** With only a `SessionStart` hook, it ran.
  With a `StopFailure` hook beside it, or with Roost's nine events, no hook
  ran. In `-p` it said nothing, and its `--debug` log found no hooks
  in settings. Started as Roost starts it, in a terminal, it opened with
  "Settings Error … `StopFailure`: Invalid key in record", said files with
  errors are skipped entirely, and asked whether to exit or go on without
  them. If you go on, the task stays `starting`.
- **2.1.78 and 2.1.303 run them.** In `-p`, `SessionStart`,
  `UserPromptSubmit`, `StopFailure` and `SessionEnd` ran (the turn failed
  for want of a login). In a terminal, 2.1.78 took Roost's whole file,
  `worktree.baseRef` included, with no dialog, and ran `SessionStart`.
- **So** `roost-doctor` now asks for Claude Code 2.1.78 or newer, with a hint
  to upgrade. A new event in `CLAUDE_HOOK_EVENTS` raises
  `CLAUDE_MIN_VERSION` to the release that first sends it.

## Recorded sessions — 2026-10-19

`make contract-live` now keeps what each agent sent in `test/captures`, and
`make contract` scans Codex, Pi and OpenCode as it scanned Claude Code. Live
runs on the Mac, each passing every check:

- Claude Code 2.1.303, Haiku, with and without the OSC 7501 relay. Without
  it, a declined request and Esc reach Roost through no hook: the capture
  ends those steps at `permission` and `running`, and listings correct them
  from the transcript, as before.
- Codex 0.163.0, its default model, read-only with approval on request,
  with and without the relay. A fresh repository asks to trust it and then
  to review Roost's eight hooks, both before the task's prompt runs; the
  driver answers both, and afterwards puts back the tables of
  `~/.codex/config.toml` they wrote, leaving the rest as Codex left it.
  Relayed, a declined request reports `working` 85 ms before its `Interrupt`
  hook, so it shows as approved for that long. With Codex's memories on, its
  memory agent runs as a session of its own in the same Codex, in
  `~/.codex/memories`, and Roost's hooks report it too: its `SessionStart`
  showed the task ready in the middle of a turn, and its events took over
  the task's session. Roost now leaves out a Codex session whose `cwd` is
  outside the task's worktree, and the relayed capture shows the task
  running on its own session throughout.
- Pi 1.3.0 on LM Studio's qwen3.6-35b-a3b (49152 tokens of context): a turn,
  Esc and another turn.

The scans found nothing new in Codex 0.163.0 (twelve hook events, eight of
them Roost's, whose payloads it describes as JSON schemas in its binary), Pi
1.3.0 (41 extension events) or OpenCode 1.19.3. OpenCode also defines 28
`session.next.*` events for the engine it is moving to; the scan sets them
aside, and fails if the events Roost's plugin reads go. Codex's `Stop` now
carries `last_assistant_message`, which Roost could take as Claude's is
taken, rather than reading the rollout.

## Attachments — 2026-10-19

- **To `claylien` over SSH.** Ubuntu with Python 3.14.4, from Emacs 32 in
  batch, with a scratch state directory and a scratch task record. Roost
  installed its helper there and, in about a second for all four, attached a
  549 KB PNG twice, a Scrawl-shaped capture folder and the same image as a
  clipboard image. Each copy matched its original's SHA-256. The second PNG
  became `shot-2.png`. Of the capture, only `summary.md`, `scrawl.json`,
  `contact-sheet.png` and `frames/` went, not its 3 MB video or uncropped
  frames. The files were mode 600 and their folders 700. A plain folder was
  refused. Forgetting the task removed its attachments.
- **The same locally,** and on macOS the clipboard image came through as PNG
  bytes from `osascript`, as `the clipboard as «class PNGf»`.
- **`make qa`.** 150 steps, none with problems, with the new journey
  "Attach files to a prompt": `M-x roost-attach`, `C-c C-v` with a stubbed
  clipboard, `C-c C-a` with a capture, and sending. It and `send` pass with
  `--remote --popular` too. Its screenshots showed point left on the line of
  what was attached, where your words would run on from the path; an empty
  line you were on now stays empty below it.
- **Walking away from it.** The walk-away grid leaves a prompt draft with
  its file question open against each way of going to another task, locally
  and with `--remote --popular`: 7 more rows, none with problems, and the
  draft kept each time. Its shots showed the question opening in a remote
  task's worktree, over SSH; it now starts on this machine, where what you
  attach is.
- **Claude asks to read outside its worktree.** Claude Code 2.1.303 in
  `-p` with Haiku, `--permission-mode default` and only the project's
  settings, in a scratch repository, told to describe an image in a folder
  beside it: its Read was denied. With `--add-dir=` that folder, it described
  the image. So Roost now starts Claude with `--add-dir=` the task's own
  attachments folder, and `make contract` checks the option is there.
  `make contract-live` passed with it; one run alongside `make test` timed out
  waiting for an interrupted turn to be noticed, and passed when rerun alone,
  as `main` did.
- **Real Scrawl captures.** Two made with Scrawl on this Mac: one from its
  welcome tour, one recorded through computer use (TextEdit, a click, and a
  sentence spoken by `say` that Scrawl transcribed). They differed from
  what Roost assumed: the summary names the capture's folder on this Mac,
  and says the uncropped frames are in `frames-full/`, which Roost left
  behind. Roost now copies all of a capture but its video and audio (3.4 MB
  of this one's 12) and puts the copy's path in the summary. Attached on
  this Mac and on `claylien` with scratch state directories, the copies
  matched by SHA-256, and `M-n`'s newest capture was the new one. Claude
  Haiku, given the drafted prompt and `--add-dir=` the attachments, read
  the frames without asking and named the misspelling the speech pointed
  at. On `claylien`, Claude Code 2.1.304 did the same with `--add-dir`,
  and without it was refused the frames and asked for that option. The
  welcome tour's capture, 9.0 MB in 8 files, took 3.5 s to reach `claylien`
  over the home network, with Emacs waiting. Copied in the background since,
  `roost-send-attach` returned in 0.04 s, showing `[Copying …]`, and the
  path took its place 2.1 s later. Pen marks are untried:
  computer use can't draw on Scrawl's overlay.

## OpenCode and attachments — 2026-10-20

- **OpenCode asks.** OpenCode 1.19.3, installed in a scratch folder with its
  config, data and cache folders there too, and LM Studio's
  qwen3.6-35b-a3b at a 48k context. Told to read a file in a folder beside
  its project, `opencode run` asked `external_directory` for that folder,
  and turned it down unanswered. It has no option like Claude's
  `--add-dir`.
- **A rule after yours.** An `external_directory` rule in the inline
  config's own `permission` took the place of a one-word setting in the
  config files: `"external_directory": "deny"` became ask for every other
  folder. Given to each agent in the inline config instead, it still took
  the place of a word an agent had in the files. OpenCode calls each
  plugin's `config` hook with the config it merged from all of them, so
  Roost's plugin adds the rule there, to each agent, after what applied to
  `external_directory` before. Live: a file in the attachments folder, and
  one in a folder in it, were read without asking, while another folder
  stayed denied by `"*": "deny"` set after `external_directory`, and by an
  agent's own `"external_directory": "deny"` in the config file, or read
  where everything was allowed. Run with Roost's own plugin and
  environment, the attachment was read and another folder refused.
- **First runs stall.** In fresh folders OpenCode spent minutes fetching
  its tools before a first reply, which a short timeout cut off each time;
  once it had them, a run took about 12 s.

## OpenCode — 2026-10-19

- **OpenCode 1.19.3, from its source.** Plugins receive every bus event.
  `session.status` says `busy`, `retry` or `idle`; `permission.asked`,
  `question.asked` and their replies say what waits on you, in the
  session that asks, a subagent's included. The docs say
  `OPENCODE_CONFIG_DIR` adds a config folder, but 1.19.3 uses it in place
  of `~/.config/opencode`, hiding your settings, so Roost names its plugin
  in `OPENCODE_CONFIG_CONTENT` instead, which OpenCode merges over the
  rest, `plugin` lists included.
- **A live run.** OpenCode 1.19.3 installed in a scratch folder, its XDG
  folders there too, with LM Studio's qwen3.6-35b-a3b, driven through the
  helper on a tmux socket of its own. A task with a first prompt went
  `starting`, `ready`, `running`, `ready` with its reply and session. A
  command, with `bash` set to `ask`, showed "Asks to run ls -la" and
  `running` once allowed; declined, the task showed `interrupted`. So did
  Esc twice. The question tool showed "Asks: Which do you prefer?". A
  subagent's command showed as `permission`, and the task kept its own
  session. A wrong API key showed "Its turn ended on an error (APIError):
  invalid x-api-key" while OpenCode waited. `s` resumed the conversation.
- **Two things only the live run showed.** OpenCode says a session idles
  twice when you stop a turn, the second time without the error, which
  made it `ready` rather than `interrupted`: its plugin now reports one
  idle per turn. Declining a request ends the turn with no error at all;
  the plugin now says the turn ended on one you declined.
- **After review, the same setup.** OpenCode sets `busy` at each step of a
  turn; the plugin now reports it once. A request whose turn ends unanswered
  is dropped, as OpenCode drops one whose wait it interrupts with no reply.
  Esc on a command's approval showed `interrupted`. The agent ran
  `opencode run` from its shell: that OpenCode answered "nested", inheriting
  the plugin, and reported nothing, while the task stayed `running` in its
  own session until its turn ended.

## tmux-control's terminal interface — 2026-10-18

- **tmux-control main (34a6ec7).** tmux-control now uses Eat through one
  interface
  ([tmux-control#195](https://github.com/csheaff/tmux-control/pull/195)), and
  fits a window's buffer to its pane when the window's active pane changes
  ([tmux-control#200](https://github.com/csheaff/tmux-control/pull/200)).
  With it loaded, `check-declare` finds every tmux-control function Roost
  declares, taking the same arguments, and Roost compiles with no warnings.
  `make qa` on Emacs 32 with Eat 0.9.4, once the journey below was fixed: 142
  steps with no problems with `--remote --tuned`, and 147 locally with one,
  a pause noted below.
- **A journey that cut the connection too soon.** With `--remote`, `dropped`
  failed in all four runs, one of them on tmux-control 0.8.2. `open_task`
  waited only for the task's terminal, which Roost had shown already on
  creating the task, so it returned before the host replied to the open it
  asked for. The journey
  then cut the connection, and tmux-control said `C-c C-r reconnects`. Then
  the late reply put "Roost: opening hold-line…" in its place, and Roost
  reconnected the terminal. `open_task` now waits for the reply to its own
  open, and `dropped` for the agent's screen before it cuts the connection.
- **Seen once, not since.** Opening a draft from an Org heading over
  `--remote` stalled Emacs for 19 seconds, and going back to a split task
  once said "tmux kept the window at 142x36 (asked 98x16)". Neither came back
  in reruns of those journeys on tmux-control 0.8.2 and main: 5 runs each of
  `panes`, and one each of `frames`, `org`, `tabs` and `dropped` over
  `--remote`. Locally, opening `plans.org` once took 1.12 seconds, over the
  pause limit, and less in three reruns.
- **A dropped terminal hides the agent's last screen.** Once the connection
  goes, tmux-control writes its notice after the whole screen, blank rows
  included, and shows the end: the agent's lines scroll out of view above
  it. tmux-control 0.8.2 does the same.

## Conflicts before merge time — 2026-10-17

- **`make qa`.** 147 steps, none with problems, with Git 2.54. The new
  journey: two tasks commit one file and each panel names the other; once
  one merges, the other says `conflicts` in the sidebar and "Conflicts with
  main in SHARED.md" in its panel, with main untouched; `u` brings the
  conflict into its worktree, aborting it brings the warning back, and
  resolving it clears it.
- **`n` beside a blocked task.** The first full run left that journey's task
  in `conflicts`, and the pull request journey's `n` then never reached its
  `to merge` task: with one task asking for permission, `n` goes back and
  forth between it and the next waiting task only. The journey now resolves
  its conflict; `n` itself is a separate fix.
- **Not checked live:** a pull request GitHub finds conflicting. Its
  `mergeable` comes from the query #60 checked live; only the status word
  is new.

## A pull request waiting on you — 2026-10-16

- **Copilot's pending review.** On #60, right after Copilot's review was asked
  for with `gh pr edit --add-reviewer @copilot`, the helper's GraphQL query
  listed `copilot-pull-request-reviewer` as a review still to come, while
  `gh pr list --json reviewRequests` (gh 2.88.1) listed none. A pull request
  with Copilot still reviewing is therefore not `to merge`, which it would
  have been had the helper read `gh pr list`. #58 and #59 had Copilot's
  review asked for seven seconds after they opened; #60, opened with
  `gh pr create` alone, had none until asked.
- **Review threads.** Against #46 and #54, whose Copilot threads were all
  resolved before they merged (11 and 7), the query counted none unresolved.
- **`make qa`.** The new journey passes locally and with `--remote`: a pull
  request from `P`, then GitHub still at work, `to merge`, `n` reaching it,
  `ci failed`, `comments`, and its merge.

## Merged at a glance — 2026-10-13

- **A pull request Roost didn't open.** Against this repository on GitHub, the
  helper's own lookup for the branch `status-lights` found #12, squash-merged
  and its branch deleted there: `gh pr list --head` still lists it, with the
  branch's local tip as its head. The task counted as merged, and retiring it
  had GitHub's proof, where before it would have refused for unmerged commits.
- **Merged outside Roost.** In `make qa`, a task whose commit reached main by a
  merge made in the primary checkout said `merged` in the sidebar and panel,
  and `x` asked only whether to retire it. A task with no commits that `u`
  fast-forwarded to main first said `merged` too; the task branch's reflog now
  has to show a commit made on it.

## After 0.7.0 — 2026-10-04

- **GitHub issues.** The host's `issues` action listed tmux-control's real open
  issue (#70) through `gh`. In a test Emacs with the author's configuration,
  `C-c C-t` in a draft offered it; choosing it filled the prompt from the issue
  and named the task `70-off-by-one-scroll-cursor-relative`.
- **Org to merge, with an agent.** In a throwaway repository, a draft opened on
  an Org heading took the heading and its notes as the prompt; creating the
  task recorded `ROOST_TASK` on the heading. Claude Code (Haiku 4.5) stopped at
  folder trust (the mode line showed `Roost:1`), then asked to edit and to
  commit. The ready notification read "Done. The greet() function now returns
  "Hello, Alice!"…". Run on the heading, `roost-merge-retire` merged the
  commit and retired the task.
- **The command menu.** `h` in the dashboard opened `roost-dispatch` only after
  an alias left from 0.2, which redefined the name as `roost-new-task`, was
  removed; a test now guards it.
- **Shared SSH connections.** Against `claylien` on a LAN, a bare `ssh true`
  took 0.34 s alone and 0.13 s over a shared connection. Through Roost, the
  request that started the shared connection returned in 0.72 s and the next in
  0.39 s, with no hang from the backgrounded master. ssh refuses control socket
  paths of 104 bytes or more, so long state directories don't share.
- **MELPA.** `package-build` built both packages from GitHub, with Roost's
  helper in `scripts/`; see [MELPA](melpa.md).

**88 ERT tests and 66 Python tests pass**; byte compilation has no warnings.

## Developing Roost with Roost — 2026-10-04

The pull request flow, follow-up prompts and the agent's latest reply were
built by Roost tasks working on Roost, then used for real on
[csheaff/roost](https://github.com/csheaff/roost):

- **#1 (local).** `P` drafted the pull request from the agent's commit message
  and created it with `gh`. Copilot's review and other review notes went to the agent
  with `e`; `P` pushed each fix ("Pushed 1 commit to #1"). After a squash merge
  on GitHub, `x` retired the task and deleted its local and remote branches.
- **#2 (from `claylien`).** The first `P` failed at the push: the host's
  global Git config rewrites GitHub URLs to SSH, and it has no GitHub SSH key.
  That task's own change made the failure fast and explained, and the
  `roost-doctor` push check now reports it up front. With a repo-local URL
  override the pull request was created from the remote host; three Copilot
  rounds (askpass helpers, test isolation, a controlling terminal) went to the
  agent the same way, and the last (orphaned helpers on timeout) was fixed on
  `main`. `x` on `claylien` retired it and deleted the GitHub branch.

Using it found and fixed: changes measured from a task's starting commit
counted the integration branch's commits after `u`; `n` skipped a blocked task
you had just created; pull request drafts used the agent's prompt as the body;
multi-line errors in draft header lines; a merged pull request that looked like
unfinished work; a long prompt pushing the reply off the task panel.

**79 ERT tests and 65 Python tests pass**; `roost.el` byte-compiles without
warnings.

## Fresh install — 2026-10-04

A new Emacs 30.2 configuration (`--init-directory`, nothing from the author's
setup) installed Roost the way the README describes: tmux-control and Roost
from GitHub with `use-package :vc`, Eat from NonGNU ELPA, and Evil from MELPA,
with `tab-bar-mode` on and Roost pointed at an isolated state directory.

- Roost loaded from the package directory and found its helper.
- `roost-doctor` reported versions locally and on `claylien`, flagged the
  Mac's Codex 0.150.1 as too old for Codex tasks, and for an unknown host
  showed the SSH error with a fix.
- With Evil, the dashboard opened in Emacs state with its empty-state help, `c`
  opened a draft in insert state, a project chosen over plain `/ssh:` TRAMP
  created a task, and Roost opened it in its own tab.
- Two problems were in tmux-control and are fixed in
  [tmux-control#150](https://github.com/csheaff/tmux-control/pull/150): agent
  terminals opened in Evil normal state, so answering a permission prompt
  started a numeric prefix instead of reaching the agent; and `package-vc`
  compiled its `test/` files, printing load errors during install.
- `package-lint` reports only that tmux-control is not yet on an archive.

## Review and dogfooding pass — 2026-10-04

### Automated checks

- **48 ERT tests and 41 Python lifecycle tests pass** on macOS; `roost.el`
  byte-compiles without warnings. The Python tests also pass on `claylien`
  (Ubuntu, Python 3.13.7, tmux 3.7c) in a temporary directory and socket.
- New coverage: unretirable records (failed spawn, detached primary checkout,
  worktree and branch removed by hand) and `forget`; live panes restoring a
  `crashed` task and blocking retirement; unreadable tmux versus no server;
  opening a dead pane; Git statistics running outside the registry lock;
  branch prefixes; null and legacy `{}` request values; setup rerun after a
  failed first run; inherited PATH order; legacy retired records; updating from
  the integration branch with and without conflicts; conflict messages; the
  stable Codex hook command; a confirmed send after a permission prompt.
- Emacs-side coverage: JSON null encoding and repair of hosts files written as
  `{}`; queued manual refresh and backoff; the grouped dashboard (summary,
  ordering, point preservation, narrow windows, empty state); the task picker;
  the task panel; the new task draft (defaults, forks, derived names,
  read-only fields, failed creation keeping the draft).

### Live use

A separate GUI Emacs with the author's configuration used an isolated state
directory and tmux socket (`roost-qa`), so the existing user task and socket
were untouched. Two disposable projects were used: `ledger` on `claylien` and
`notes` on the Mac. Claude Code 2.1.289 ran Haiku 4.5; Codex 0.160.0 ran
`gpt-6-luna`.

1. Created tasks through the old prompts, then through the new draft buffer,
   locally and over TRAMP. Claude and Codex trust prompts appear once per
   repository: both record trust for the primary checkout.
2. Watched permission requests, `ready` and `running` in the dashboard and
   notifications; cycled with `n`; answered prompts in the native terminals.
3. Restarted Emacs entirely. Reopening the dashboard found all three running
   tasks on both hosts and reconnected to a pending permission prompt.
4. Ran tests independently in the task shell, reviewed and committed in Magit
   over TRAMP and locally, and merged with `m`.
5. Two tasks edited the same files. Merging the second reported the conflicting
   files and changed nothing. `u` merged `main` into the task's worktree, and
   the agent resolved the conflicts, ran the tests and committed when asked
   (Claude and Codex). Both merges then succeeded. The demo's `main` ended with
   CSV import fixes, Decimal totals and JSON output from three agents.
6. Declining a Claude permission emits no hook; the task stayed `permission`
   for over two minutes while Claude waited. A confirmed `e` delivered the next
   prompt and the task returned to `ready`.

Findings that changed the code are described in the commit history: a
five-prompt creation flow, a dashboard that repeated columns and colored
permission like ready, a task panel without the prompt or changes, `n` not
favoring blocked agents, the stale permission dead end, conflicts without a
next step, and Codex re-reviewing hooks after every upgrade.

One attempted fix was reverted: passing the shared `.git` to Codex with
`--add-dir` did not let it commit, because its sandbox keeps `.git`
directories read-only. Codex asks before committing in a worktree.

## Earlier validation — 2026-10-03

The record below predates the 0.5 changes; commands such as `SPC r c` refer to
the author's bindings and the old minibuffer creation prompts.

### Automated checks

- Automated checks on macOS: **30 ERT tests and 24 Python lifecycle tests pass**;
  `roost.el` byte-compiles without warnings.
- The same 24 Python tests pass on **`claylien`** over SSH, with Python 3.13.7 and
  tmux 3.7c. Local tests use an isolated socket and real Git/tmux too.
- A fresh `emacs -Q --batch` check of the default profile's new Roost configuration
  verifies balanced init syntax, deferred loading, `SPC r` bindings, configured
  hosts, and availability of the packaged Python helper.

ERT covers asynchronous helper installation, request root capture, host-qualified
identity, host persistence, stale navigation/refresh responses, host propagation
through create/resume, retained Git statistics, offline state, TRAMP method/user
handling, SSH quoting/socket setup/options, notifications (including turns that
finish between polls), and refresh without focus changes. It also covers manual
perspective switches, host-qualified worktree context, shell context, independent
creation versus explicit forks, task-panel identity, and stale shell callbacks.
Shell display tests check idempotent tiling, the callback's terminal buffer, and
deferred focus that respects later file/workspace navigation.
Mode-line checks group 100 task perspectives into one bounded label, retain
ordinary perspective click actions, respect Perspective's current-only display,
and handle restored workspaces before the first host refresh.

Python tests exercise create, hook commands, literal prompt delivery, permissions,
stop, conversation resume, stable tmux IDs, existing/renamed sessions, creating from linked worktrees, ownership
loss, generation guards, concurrent record writes, dirty/untracked work,
unmerged commits, guarded merge/retire, conflict abort, retry after partial
retirement, invalid refs/CLI flags, and missing executables. New checks cover
independent creation from a linked worktree, shell reuse/cwd/ownership and
stop/resume, and agent adapters preserving legacy conversations while rejecting
unknown providers. The fixture CLI uses
real observer commands, without model API calls. Codex and Pi coverage checks
create/send/shell/stop/resume/retire, exact conversation identity, old-run guards,
reserved CLI flags, literal initial prompts, Codex deferred startup and approval
blocking, Pi queued work, and failure while writing observer files.

### Actual Claude and native Emacs

Used a disposable Git repository, state directory, and separate tmux socket on
`claylien`; no existing coding sessions or repositories were used for QA.
The Mac runs GUI Emacs 30.2 with tmux-control, perspective.el, Magit, and
tramp-rpc 0.14.0. Claude Code ran as Haiku 4.5 using its existing authentication.
Its own updater moved the CLI from 2.1.276 to 2.1.289 during the test.

Verified:

1. Emacs creates the remote worktree/branch/window over the real asynchronous
   SSH protocol and renders the actual Claude terminal through tmux-control.
2. Claude's normal trust/startup UI remains visible and interactive.
3. `roost-send` delivers a prompt and Claude replies `ROOST_REMOTE_OK`;
   hooks record its conversation ID and return the task to `ready`.
4. Stop retains the worktree; resume opens a new tmux window with the **same
   conversation ID and visible transcript**.
5. Claude requests permission to edit the fixture file. The host record reports
   `permission`, and Roost refuses a pasted approval. Native Return approves
   the single edit in Claude's terminal; hooks return the task to `ready`.
6. `roost-review` opens Magit at the **remote worktree through `/rpc:claylien:`**.
   Native Magit expands the real diff and stages the fixture change.
7. A second real Claude task has a separate perspective. Switching back restores
   the first task's Magit/terminal split. Leaving from Magit and returning keeps
   Magit intact and selects the saved terminal window.
8. Disconnecting tmux-control leaves both Claude sessions running. Clearing the
   Emacs task/helper caches, refreshing, and opening a task recovers the records
   and reconnects to the same running session.
9. Retirement refuses the dirty task. After committing the reviewed change via
   Magit, merge/retire updates the primary fixture's `main`, removes the task's
   worktree/branch/window, and retains the merged contents. The clean second
   task retires separately.
10. Test task records report `retired`; only the primary worktree remains. The
    isolated test server and disposable directories are removed after QA.

The initial tramp-rpc 0.14.0 helper deployment stalled in its bootstrap transfer.
The package had already downloaded and verified the official Linux binary; it
was transferred over SSH with a SHA256 check and atomic installation at the
package's expected cache path. Remote Magit then worked normally. No TRAMP
method or global connection settings were changed.

### Developer workflow after the Orca comparison

Used a fresh disposable remote project with `greet.py` and a unittest baseline.
This run used the normal Roost registry and socket alongside the existing user
task, so it also checked coexistence without clearing caches or stopping that
task. All code and Git operations stayed within the disposable project.

1. Created `qa-greeting` using the actual `SPC r c` prompts from remote Dired.
   Claude Haiku was asked to trim greeting names, handle blank input, add
   regression tests and run them, leaving the change uncommitted for review.
2. Answered Claude's normal directory trust, single-edit and test-command
   prompts in its terminal. Its observational hooks recorded the conversation
   and returned the task to `ready` after the response.
3. Used `SPC r t` to open the worktree shell beside Claude. Independently ran
   `python3 -B -m unittest -v` there: **six tests passed**. Opening the shell
   again reused the pane. Native use exposed and verified fixes for shell
   visibility, asynchronous buffer context and keyboard focus.
4. Opened task details, used its terminal action, browsed with `SPC r f`, and
   opened `greet.py`. Switched away and back using perspective commands, then
   opened Magit with `SPC r r`; it targeted the correct remote task worktree.
5. Expanded both real file diffs, reviewed the implementation and five added
   tests, staged with Magit and entered the commit through its editor.
   Commit `d5e787e` contained only the reviewed changes. Xah command/insert mode
   required attention when entering the message. Magit's commit editor also
   reported a remote commit-diff display warning; staging, the earlier status
   diff and the actual commit all succeeded.
6. Invoked new-task creation from that task's Magit buffer and verified the
   suggested directory was the **primary checkout**, then cancelled creation.
7. Used `SPC r m` to merge and retire. The primary checkout stayed clean on
   `main`, merge `46eb8ec` retained the new greeting implementation and tests,
   and only the primary worktree remained. The task record became `retired`;
   its topic branch and Claude/supporting-shell window were removed.
8. Removed the disposable project's remaining general shell and fixture data,
   then restored the original user perspective. The existing user task and its
   tmux ownership were preserved.

The installed Orca was also exercised with a separate disposable local project:
workspace creation, a terminal split in its worktree, a file change and the real
Source Control diff. Its project link was removed afterward and only its owned
fixture data was cleaned up. See [the comparison](orca-comparison.md).

### Compact perspective bar and README captures

Used a separate temporary Emacs frame with a real remote `trim-greeting` task
to capture Claude's response, independently passing shell tests, the expanded
Magit diff, and task details. Claude added six tests to the existing baseline;
**all seven passed**. See [the walkthrough](demo.md) for capture details.

Created 39 additional task perspectives in that frame, without creating extra
agents or worktrees. With 40 task perspectives, the bar showed
`[main|Roost: claylien/trim-greeting +39]`. Ordinary perspectives retained their
normal labels. Clicking the group opened the searchable task picker; typing a
task name and pressing Return restored its terminal.

Native clicking exposed a focus problem when the picker opened on mouse-down:
the later mouse-up could reselect the terminal underneath the minibuffer. The
group now ignores mouse-down and opens the picker on release. The corrected
click-and-select interaction was verified in GUI Emacs. Temporary perspectives,
the demo frame, task and fixture were removed afterward; the original user
workspace and agent were retained.

### Sidebar and task panel

On 2026-10-04, exercised both in a separate GUI Emacs 30.2 running the user's
perspective.el, Xah, tmux-control and Magit configuration, with its own task
registry and tmux socket. The tasks ran the fake Claude lifecycle fixture
through the real hooks, so no agent credits were used.

- Loading Roost adds no hooks; melpazoid reports nothing. The dashboard opens
  on its own, and `b` adds the sidebar to every frame at least 110 columns
  wide. A new 60-column frame was left alone; a new 160-column one got the
  sidebar.
- On a 150-column frame, opening a task left its terminal all 120 columns.
  Widening the frame to 200 docked the panel beside it, which fetched the
  task's Git changes rather than staying at "Refreshing…".
- With two task perspectives, the panel followed manual `persp-switch`es
  between them, and the main perspective had none. After the sidebar was
  turned off, switching to a perspective saved with it removed it.
- A panel scrolled to its Actions kept its place across buffer switches in the
  main window and background redraws. It used to jump back to the top.
- `q` in the panel turned the panel off for every task, returning to the
  terminal; `I` in the sidebar turned it back on and left the sidebar selected.
  `q` in the sidebar hid it and selected the main window.
- The README capture, in a plain Emacs with two Claude Code (Haiku) tasks in a
  local project, showed the docked panel cutting its prompt off at the window
  edge: Emacs truncates lines in windows narrower than 50 columns. The panel
  now wraps them, without fringe arrows.
- The same two tasks were then taken through to the end from the sidebar:
  permission prompts answered in the terminal, `r` for Magit, a commit there,
  `m` to merge the first task, `u` on the second, which conflicted with it in
  `notes.py` and which its agent resolved when Roost offered, and `m` again.
  Both merges landed in `main`, whose tests pass and whose `list --tag` and
  `export` commands work. Doing this found and fixed:
  - Changes and commits went stale while agents worked: background polls
    skip Git statistics, so an agent that edited files still showed "No
    changes yet". A poll that sees an agent report anything now measures that
    task (without asking GitHub), and Magit refreshing a task's worktree does
    too, so a commit made there shows up.
  - After a merge, the other tasks still showed 0 behind until a manual
    refresh; merging now measures every task on the host.
  - `r` from the sidebar opened Magit in the task panel's window: Emacs clears
    a side window's dedication when it shows another buffer, which happens
    when the panel switches tasks.
  - Two tasks with the same name on one host shared a panel buffer.
  - Without workspaces, the panel followed only `RET`, not `r` or other task
    commands.
  - Both tasks still counted as waiting after their replies had been read, so
    the mode line kept saying `Roost:2`. A ready agent you have opened, or
    whose terminal you are watching while Emacs has focus, now counts as seen
    until its next event. Checked live with the fake agent: unfocused, it kept
    counting; focused on its terminal, the count cleared.
- The panel lists a task's changed files: in a worktree with one edited,
  one new and one deeply nested new file, it showed `+2 −0`, `new` and
  `new` against paths cut to keep their file names, and clicking the edited
  one opened its Magit diff in the main area.
- An earlier pass with a long reply seeded in the cache checked the folded
  six-line preview, clicking to expand and collapse it, a new reply starting
  folded, and the sidebar's hover text giving the full name, host and project.

All **114 ERT tests and 69 Python tests** pass, with byte compilation under
warnings-as-errors. Batch Emacs has no redisplay, so the tests call the layout
sync directly where the window hook would run it.

### A day of testing, 2026-10-05

Before recapturing the README images, Roost and tmux-control were tested
broadly: the fake agent through the real hooks for most scenarios, Claude Code
(Haiku) where a real reply mattered, on this Mac and on `claylien`.

- **Static and install.** package-lint, melpazoid and checkdoc as before; a
  fresh `package-vc-install` of both packages from GitHub into an empty
  Emacs loads, finds the host helper and passes `roost-doctor`'s local
  checks. `roost-doctor` passes on both hosts.
- **Lifecycle, in Clay's configuration** (perspective.el, xah-fly-keys, his
  mode line), in a copy of it with its own state and tmux socket: a draft
  submitted with keys, `e`, a permission request found by `n`, `K` and `s`,
  `t` with the tiled shell, scrollback, a window renamed from outside tmux,
  `m` from the sidebar with the other task's behind count updating, `u` into a
  conflict, `X` and `x`; on `claylien`, the same through to a merge, with
  changed files appearing as the agent worked. Two frames each kept their own
  task's panel.
- **Plain Emacs, terminal Emacs and tmux-control alone.** Sessions with the
  same name on two sockets, a session named like another's scrollback,
  bookmarks, diagnostics and the all-sessions grid; Roost in `emacs -nw`;
  task names with accents and wide characters; Ediff beside the side
  windows; the long-reply preview with a real reply.
- **Suites.** 119 ERT and 71 Python tests, the Python ones also on
  `claylien` (Python 3.13, tmux 3.7c); tmux-control's 308 ERT tests and 32
  live integration scenarios.

Found and fixed: `X` asked to forget a running agent's task and only then
said to stop it first (it now offers to do both); unloading Roost left task
panels in other frames; the list of changed files could be saved into task
records; long paths in wide scripts raised an error; sidebar lines lost their
last character in a terminal; measuring the panel's width moved point while
it was drawn, scrambling it (introduced and caught the same day); and
`git status` behind the statistics could take the index lock while an agent
committed. Notifications also no longer fire for the agent you are watching.

The largest find came while capturing the README images: tmux was not
resized when a terminal's window changed size. Emacs reports a new size only
to the process of the buffer in the window, and Roost's terminals are
tmux-control's per-window buffers, which have none; an agent kept drawing at
84x6 in a 128x26 window after `C-x 1`. tmux-control now follows those windows
([tmux-control#158](https://github.com/csheaff/tmux-control/pull/158)). Roost
also docked its panel from inside Emacs's window change hook, where a resize
goes unreported to every package; it now changes side windows just after
redisplay. Splits, `C-x 1`, the panel turning on and off and four frame sizes
then each left tmux at exactly the terminal window's size.

Recapturing the dashboard found one more. A commit made in a task's shell
rather than by its agent left the dashboard saying `uncommitted` until `g`,
since background polls measure only tasks whose agents have reported
something. Each poll now stamps every task with the modification times of
its worktree's index and `HEAD` reflog and its integration branch's reflog,
read with `stat` and no Git process, and Emacs measures a task whose stamp
moved. Saving a file in a worktree, which leaves the index alone, measures its
task too. Live, a commit from a shell showed up four seconds later, and a save
with polling paused updated the count at once.

Then, with Claude Code 2.1.289 (Haiku) and a probe session logging every hook
event:

- **Turns you stop.** Declining a permission request, or pressing Esc while
  the agent works, runs no hook at all (no `Stop`, `PostToolUseFailure` or
  `PermissionDenied`, and no `idle_prompt` notification in the two minutes
  after), so Roost kept showing `permission` or `running` until the next
  prompt. Claude's transcript records the interrupt (`[Request interrupted by
  user]`); a listing now reads the end of a working Claude task's transcript
  and marks it `ready` when that marker is newer than its last hook. Live, a
  declined request and an Esc during a command each showed `ready` within
  four seconds. An Esc before the first word of a reply leaves no marker
  (Claude puts the prompt back in the input box), and an approval writes
  nothing until the command finishes, so both still go unseen.
- **What a request asks.** The dashboard, the task panel and notifications
  said only `permission`, with the agent's last words. The hook's tool and
  input now give `Asks to run date -u > /tmp/…` or `Asks to edit notes.py`,
  kept through the notification that follows a request and cleared when the
  agent moves on. A multiple-choice question from the agent arrives the same
  way (its `AskUserQuestion` tool asks permission first), and reads `Asks:
  Which color do you prefer?`; a plan waiting for approval, `Asks you to
  approve its plan`.
- **New files.** An agent that only added files showed `uncommitted` with no
  count, since `git diff --shortstat` leaves out untracked files. The
  dashboard counts them from the list of changed files: `1 new file`, or
  `2 files +10 −3 · 1 new`.

Helpers no longer pile up: each host kept a copy of every helper version
Emacs had installed (eight in the capture state after a day of edits). A
task now records the helper that launched it, whose copy its hooks call,
and launching a task deletes copies that no task records and no Emacs has
installed in a week. Hosts with tasks from before the record keep every copy
until those tasks end.

All 123 ERT and 77 Python tests pass.

### The first hour in a real configuration, 2026-10-05

Then the question became what would make someone give up in their first hour.
Roost ran in a copy of Clay's configuration (xah-fly-keys, perspective.el, his
mode line, his window keys), first with a raw key echo and the fake agent,
then with Claude Code (Haiku):

- **Keys.** Esc never reached the agent: the configuration sends it to xah
  command mode, so it neither interrupted Claude nor cancelled its prompts.
  In tmux terminals it now goes to the program and C-SPC leaves insert mode
  (a configuration change). Entering a Roost window in command mode, by
  C-h/C-l or a click, ran the sidebar's keys as xah commands; insert mode now
  follows window selection too. Shift+Return submitted half-written prompts:
  tmux-control now sends it, and Option+Return, as tmux's named keys
  ([tmux-control#160](https://github.com/csheaff/tmux-control/pull/160),
  #162; tmux 3.2a–3.4 type the name S-Enter out, so only 3.5 and later),
  and Roost turns on tmux's `extended-keys` before starting an agent, without
  which tmux gives Claude Return anyway. With extended keys Claude ignores
  ESC Return, hence #162. Cmd-V, C-y, C-c C-c, Shift+Tab, C-o, C-r, arrows
  and word keys arrive intact.
- **Windows.** The task draft and the dashboard popped up beside the
  selected window and squeezed an agent's terminal to 19 columns; they now
  take the window you are in. `n`, `c`, `b` and `S` now work in a task's
  panel. Magit, help, `C-x 1`, Ediff, window moves and killing a terminal
  buffer leave agents and side windows alone.
- **Speed.** Idle with a tmux view open, Emacs redisplayed 24 times a second:
  tmux-control's optional idle GC polled every 50 ms. It now uses idle timers
  ([tmux-control#161](https://github.com/csheaff/tmux-control/pull/161)),
  about a sixth of the CPU. Typing echoes in 3 ms locally and 12 ms on
  claylien; three agents streaming in the background cost nothing visible;
  one streaming on screen, about 16% of a core.
- **Smaller things.** A sleeping host's error printed again whenever ssh
  reworded it; the C-c that a cooked-mode agent gets as SIGINT killed the
  runner too; `m` on uncommitted work asked to merge, then refused (it now
  offers Magit); "command's" named a task `command-s`; Claude's no-break
  spaces showed as red underscores (#163).
- **Not ours.** Claude Code leaves `3. Nohift+tab)` in its edit prompt at
  some widths, in plain tmux with any `TERM` too. Its folder-trust question
  defaults to "No, exit"; it asks once per repository, not per worktree.

Not Roost's to fix: on this Mac, tmux 3.6a shows non-ASCII window names as
underscores whatever the locale (tmux 3.7c on Linux keeps them); Roost's own
views show them correctly. Unloading a package also unbinds its settings, so
`unload-feature` followed by a reload returns Roost to its defaults.

### Outages, odd inputs and what Claude Code doesn't say, 2026-10-06

Another round in a copy of Clay's configuration with its own state, socket
and Emacs server, using Claude Code 2.1.289 and 2.1.292 (Haiku) for a few
short turns, the fake agent otherwise, and Claude Code's own bundle to check
what it does. To take a host away mid-session, that Emacs's ssh ran through a
ProxyCommand that could stop answering, for new connections and for one
already open, as a closed lid or a dropped network does.

- **A frozen Emacs.** With `claylien` out of reach, one request held Emacs
  for 10 s, ssh's connection timeout, then said "Output file descriptor of
  roost-rpc is closed". Requests went to ssh's standard input, and the
  helper, 73 KB, is more than a pipe holds; every failed poll also forgot
  the helper was installed, so each retry, about once a minute, sent it
  again. Input over 4 KB is now read from a file, and the helper is
  reinstalled only when Python on the host can't find it, as when another
  Emacs pruned it. The same request then returned in 1.4 ms and failed 10 s
  later with ssh's own message; a helper deleted on the host was reinstalled
  and the request answered. A shared connection that froze, as after sleep,
  cost nothing: ssh opened a new one.
- **Claude's transcript.** Claude names its project folder by turning every
  character but ASCII letters and digits into `-` (and hashes names over 200
  characters); Roost turned only `/` and `.`, so a task named `fix_notes`, or
  any worktree under a path with a space or an underscore, had no latest
  reply and no `ready` after Esc. Live, `fix_notes` showed its reply.
- **Prompts and names.** Claude read a prompt starting with `-`, such as a
  list, as an option and exited; it now follows `--`, and a two-item list
  came back "OK". A prompt in Russian or Chinese gave a name with no ASCII
  letters, which creation refused; the branch is now `roost/task-…`, accents
  fold (`cafe-menu`), and the name stays as written. A prompt over 120 KB,
  which Linux refuses as an argument, is refused before anything is created.
  A new repository with no commits, or a mistyped start, said "Needed a
  single revision".
- **What Claude doesn't report.** An approved command showed `permission`
  until it finished: Claude writes nothing, hook or transcript, until then.
  Claude runs it in a shell of its own as `eval 'COMMAND'`, so a listing now
  finds that shell and shows `running`; live, two seconds after approval. A
  minute after each turn Claude sends `idle_prompt`, which made an agent you
  had seen count as waiting again, live as `Roost:2` returning; it is now
  ignored unless the turn's end went unreported. A turn ended by an API
  error, such as a usage limit, said `s resumes`, which refuses a running
  agent; it now says why it failed and that RET opens it. Compaction, which
  Claude does by itself mid-turn, reported `SessionStart` and flashed
  `ready`; `/clear` and `/resume` reported `SessionEnd`. A background agent
  waiting for you (`agent_needs_input`) now counts as asking.
- **Git.** An agent that moved its worktree to a branch of its own could not
  be resumed (`s`) or given a shell (`t`); those now work, and merging names
  both branches. Untracked files in the primary checkout blocked merges;
  Git already refuses to overwrite one. A file whose name is not UTF-8,
  possible on Linux, made every full listing of its host fail, so the host
  looked unreachable.
- **Crashes.** Killing the agent (`kill -9`) showed `failed` with exit code
  −9 and a notification; killing the tmux server, `exited`. `s` resumed both
  into the same conversation, the second on a new server with extended keys
  on. Opening a remote task after an outage reconnected its terminal.

Agents keep reporting through the helper that launched them, so these
changes to status reach an agent once it is started or resumed with `s`.
The Python tests left a dead socket file behind for every test (6,816 on
the Mac, 313 on `claylien`); they now remove it. All 131 ERT and 89 Python
tests pass, on macOS and on `claylien`.

Not Roost's to fix: Emacs 30.2's server garbled long `emacsclient --eval`
results containing non-ASCII text ("*ERROR*: Unknown message"). Left as
they are: `roost-doctor` checks pushing for each project in turn, so many
projects with slow remotes can outlast its 60-second request; approvals of
Claude's other tools, and of Codex and Pi, still show `permission` until the
agent moves on.

### A session per task, 2026-10-07

Each task now has a tmux session of its own, `roost-PROJECT-ID`, holding
only its agent's window (and the shell beside it), so stopping or retiring
the task ends the session and, with the last one, the tmux server. Checked
in the copy of Clay's configuration against `claylien` (tmux 3.7c) and the
Mac (tmux 3.6a) with the fake agent, which runs Claude's hook commands:

- **Closing terminals.** Roost disconnects a task's terminal before asking
  its host to stop, resume, retire or merge it, as the session would end
  under it. A stopped task then left a blank, disconnected terminal on
  screen; it now goes once the host has acted. When the host refused, as
  it does to retire unmerged work, the agent ran on behind a dead
  terminal; that terminal now reconnects, once the host confirms the
  agent's window is still there (tmux-control attaches with
  `new-session -A`, so reconnecting to an ended session would start an
  empty one). Live: a refused retire reconnected with the agent's output;
  stop, merge and retire left no terminal, no message and no tmux server.
  Roost also disconnected through a scrollback view, if that came first,
  which holds no connection of its own.
- **Crashes and lost links.** Killing `claylien`'s tmux server marked the
  task `crashed` with a notification; RET offered to resume it, and `y`
  resumed the same conversation. Killing a terminal's ssh, as a sleeping
  laptop does, left a terminal that RET reconnected. tmux numbers panes
  afresh after its server restarts, so a crashed task still listed the pane
  ID of a newer task's agent: commands run from the newer terminal could act
  on the crashed task. Terminals are now matched to tasks by session too.
- **The sidebar.** Point may rest on a project's heading, where `c` starts
  a task; a redraw, which follows every poll, moved it to the top (and the
  dashboard's to its first task), and a click on a heading jumped to a task.
- **Git.** An agent that checked out submodules, as one does to build,
  left a worktree Git will not remove; retiring stopped the agent and then
  failed. It now refuses first, saying how to remove the worktree.
- **tmux 3.7** keeps `:` and `.` in a session's name, which 3.6 turned into
  `_`, and then cannot find the session by name; a chosen session name
  (`roost-session-name`) is now changed as before.

Claude Code 2.1.293 (Mac) and 2.1.289 (`claylien`) pass `make contract`.
All 139 ERT and 95 Python tests pass, the Python ones on macOS and on
`claylien`.

Not Roost's: after its session ends, a tmux-control terminal says both "tmux
session ended" and "connection lost … C-c C-r reconnects", and that
reconnect would start an empty session of the same name.

### After a design review, 2026-10-08

A review of Roost as a whole found actions offered that the host would
refuse, attention that forgot agents and restarts, and gaps around ending a
task. Changed and checked in the copy of Clay's configuration, with the fake
agent on `claylien` (tmux 3.7c, Git 2.51) and the Mac (tmux 3.6a, Git 2.54):

- **What a task can do now.** The panel lists only actions that apply and
  leads with the next step; a stopped task's offered "RET or s resumes its
  conversation" and Resume, without Shell, Send or Stop. The command menu,
  with Clay's transient 20261001, greyed out Stop, Send and Shell for it.
- **Waiting and seen.** Failed, crashed and exited agents count as waiting
  until seen. Opening a remote task recorded `seen` in its record on
  `claylien`; with Emacs's own record of it cleared, as after a restart or
  on another machine, it still counted as seen.
- **Ending a task.** Discarding a task holding a commit and an untracked
  file named both and wanted the name typed; its window, worktree and branch
  went. With `claylien`'s checkout on another branch and an edit in it,
  merging a task put a merge commit on `main` and left the checkout and the
  edit alone.
- **An agent's own worktrees.** Claude Code 2.1.293 made a worktree with
  `--worktree` in the primary checkout's `.claude/worktrees`, from the
  default branch; with `worktree.baseRef` "head" in `--settings`, from the
  task's commit; its hooks reported that worktree as `cwd`. On `claylien`,
  a hook from such a worktree listed it in the task's panel with its commit,
  and retiring was refused, naming it.
- **Getting there.** Running a notification's click command opened its task
  in its workspace. With tmux-control#165, "next session" from one task's
  terminal opened the other task, in its own workspace.

`make contract` passes with Claude Code 2.1.293 and checks `cwd` and
`worktree.baseRef` too. All 148 ERT and 103 Python tests pass, the Python
ones on macOS and on `claylien`. Left alone: renaming tasks, a log of
retired ones, and polls that wait for a change, which slower polling
while Emacs is in the background makes less needed.

### A second design review and bug hunt, 2026-10-08

Checked live with the fake agent on `claylien`, in the copy of Clay's
configuration:

- **x finishes a task.** On a task with an unmerged commit, `x` offered to
  discard it, then named the commit and that the agent would be stopped,
  and wanted the name typed; worktree, branch and window went. On a task
  whose work was merged it retires, after asking.
- **error.** A `StopFailure` (a usage limit) on a running agent showed
  `error` in the sidebar, panel and notification, with "Open it to try its
  last prompt again", and counted as waiting, in red.
- **The agent's own worktrees.** Merging a task whose agent had left an
  empty, locked worktree removed it and its branch. Discarding counts and
  removes them; a task whose agent moved its worktree to a branch of its
  own can be discarded, keeping that branch.
- **A merge under way.** Declining to have the agent resolve an update's
  conflict left it in the worktree; the panel now says so ("Merging main
  into it conflicts in ledger.py") and leads with finishing it in Magit.
- **Merging without a checkout** wrote "Merge branch 'roost/…'", as Git
  2.51's own `git merge` does (from `git fmt-merge-msg`).
- `roost-doctor` reported notifications through osascript and how to get
  ones that open their task.

Found in review and fixed: watching a working agent sent its host a `seen`
request at nearly every poll; forgetting a task in `error` didn't stop its
agent first, so the host refused; the next step told you RET resumes an
exited agent; `x` could retire without asking; a poll in flight brought a
forgotten host's tasks back. All 154 ERT and 107 Python tests pass, the
Python ones on macOS and on `claylien`.

### Review notes in Magit, 2026-10-09

Checked live in the copy of Clay's configuration, on a local task with the
fake agent, and later the same on `claylien` over tramp-rpc, the TRAMP method
Clay's configuration uses. There `r` opened the remote status in 1.3 s and
a refresh took 0.36 to 0.38 s; notes, `@` and `=` behaved as below:

- **Notes.** `;` on an added line, a file's name and the last line of a hunk
  wrote notes that show under those lines, in their own face rather than the
  diff line's colours, and fold away with their hunk. One written in the
  whole-file diff showed in the status too.
- **Sending.** `@` drafted a prompt with the three notes in the order written,
  each quoting its line, with a line free at the top. With a few words added,
  `C-c C-c` pasted it all into the agent, closed the draft and cleared the
  notes, on disk too.
- **The whole file.** `=` on `greet.py` in the status opened its unstaged diff
  as one hunk of all 28 lines, in the other window, as Clay's
  `magit-display-buffer-function` puts diffs.
- **The status** named the task and folded the agent's reply into one line
  that fits the window. The panel said "1 review note for the agent; e sends
  it".

Found while checking it: two notes ending on one line came out in no
particular order (now one overlay, oldest first); a note placed after its
line took that line's background, and its bar came out slanted in an italic
face. Typed keys in the QA Emacs went to xah-fly-keys' command mode after the
first note's prompt closed, as after any prompt in Clay's configuration; Magit
keys need insert mode there anyway. All 165 ERT tests pass with Magit on the
load path; without it the four Magit ones are skipped.

Then, for what most Emacs users would expect: the task panel became opt-in,
like the sidebar; the status's task line lost the agent's status, which went
stale between refreshes, and says what the task merges into instead;
`roost-magit-status-sections` turns the task line and the reply off; and with
Evil the keys work in normal state, the whole-file diff on `g=` because
evil-collection binds `=` to less context. A test loads Evil (MELPA,
2026-07-28) and evil-collection's Magit bindings and checks each key, and
that `=` and `gr` stay evil-collection's. 166 ERT tests pass with Magit and
Evil, 165 with Magit alone (the Evil one skipped), 161 with neither.

### A hands-on design review, 2026-10-09

Used as an Emacs user who already runs Claude Code in a terminal would: a
plain configuration (Vertico, Marginalia, Orderless, which-key, Magit,
`modus-vivendi`), Roost set up as the README says, and three real Claude Code
tasks (Haiku) taken from prompt to merge, one on `claylien` over TRAMP's
default `scp` method, with an update that conflicted and an Emacs restart.

What sped the work up: a task running 6 s after `C-c C-c` (10 s remote); a
notification naming the command an agent wanted to run, and `n` landing on
its prompt; a declined prompt turning the task `ready` within seconds; the
agent's reply, with the choices it made, above its diff in Magit; two notes
sent with `@` and fixed in 8 s; `m` merging and removing the worktree and
branch in about 6 s, and reverting the open file; the agents still there 6 s
after restarting Emacs.

What got in the way, and what changed:

- **A new task ignored where you were.** The draft worked out its default
  project after switching to its own buffer, so it offered "Choose a
  project…" from inside a checkout, and from a region in one project it
  defaulted to another on `claylien`. It now looks where you are, in Dired
  or a shell too, and the picker adds `project.el`'s projects.
- **An interrupted turn looked finished.** It showed `ready`, with the
  agent's last words ("Next I'll check…"). It is now `interrupted`, and the
  next step says to tell the agent what to do instead.
- **`u` stopped at uncommitted changes.** It now offers to have the agent
  commit and update, as it did for conflicts; told so by hand, the agent
  committed, merged `main`, resolved the conflicts and ran the tests in 25 s.
- **Merge commits piled up.** `roost-merge-style` set to `squash` brings a
  task in as one commit, with the task's commit messages.
- **Remote review is slow over TRAMP's shell methods.** Magit took 3.6 s to
  open the remote task (19.6 s on a cold connection) and 1.7 s to refresh or
  stage, against 0.4 s with tramp-rpc. `roost-doctor` now names the method
  and the README says what to expect.
- With no tasks, the menus offered task commands; they are greyed out.

Left as they are: Claude Code's folder-trust prompt, once per project and
host, defaulting to "No, exit"; Magit's "Error showing commit diff" when
committing over `scp`, which the commit survived. 177 ERT tests pass with
Magit and Evil, and 110 Python tests.

### A code read, and an Evil user with twenty tasks, 2026-10-10

A read of all of `roost.el` and the host helper, then a plain Evil
configuration (evil-collection, Vertico, `tab-bar-mode`, Roost loaded
uncompiled, as in the author's Emacs) driven with real key events: twenty
fake-agent tasks in two projects, and one Claude Code task (Haiku 4.5,
2.1.293, manual permissions) to check a notification. `make contract`
found Claude Code reporting what Roost reads.

What worked: `j`/`k` and `RET` in the dashboard; typing straight into the
agent (insert state); the menu from a terminal on a global key, naming its
task; `n` across tabs; `x` on a task with no work, closing its tab;
twenty tasks readable in the dashboard and sidebar; a full refresh of
twenty in 1.7 s on the host, a quiet poll in 0.1 s.

Found and fixed:

- **A selection didn't survive the next poll.** Every poll redrew the
  task panels and the dashboard, which moved the mark to the top: a
  selection of part of the agent's reply became the panel from its
  heading down, and copying it copied that. The mark now stays where it
  was.
- **Panels nobody saw were redrawn too.** Every panel opened with `i`
  stays, and each was redrawn at every poll, 3 seconds apart: 25 ms with
  seventeen tasks, uncompiled. A panel or dashboard no window shows is
  now redrawn once one does: 10 ms, with the sidebar and one panel shown.
- **Retiring held up every agent on the host.** Retire, merge and discard
  removed the worktree while holding the lock each agent's hooks wait on
  at every event. A worktree with 30,000 ignored files (117 MB, as
  `node_modules`) held it 1.3 s; dependencies ten times that size would
  hold the agents ten times as long, and Codex gives a hook 3 s. Worktrees
  are now removed without the lock (0.17 s). Meanwhile a lock of the
  task's own, which Git inherits, keeps everything else off the task, a
  retry after Emacs gave up waiting included, until Git is done.
- **Finishing a task could pull its worktree from under a push.** `P`
  pushes and asks GitHub without the lock, for seconds; a retire, merge or
  discard meanwhile deleted the worktree the push was running in, or the
  record the new pull request was then saved in (Copilot's review found
  it). `P` now holds the task's own lock too, shared, as do the Git and gh
  it starts, and finishing the task waits, before its agent is stopped.
- **An agent that asked at once didn't notify.** From `starting`, only a
  finished turn notified. With Emacs in the background, polls are 15 s
  apart, and a task started with a prompt usually asks within that: the
  first poll saw `permission` and said nothing. It now notifies, as it
  does for a CLI that fails at once; the real task's notification read
  "Asks to run python3 contract_check.py".
- `x` now says what it removed, `M-x roost-retire` is autoloaded, and the
  README says how an Evil user stops an agent's turn, which Claude Code
  does on ESC: `C-c C-c`, or evil-collection's `C-c C-z`.

Left as they are: a task `n` opens stops counting as waiting once you
have seen it, so the next `n` starts again from the most urgent task
rather than the one after it; the dashboard, in Emacs state, has no `/`
or `:`.
179 ERT tests pass with Magit and Evil, and 113 Python tests.

### Agents that report their status, 2026-10-10

Claude Code 2.1.295 added the Program Status Protocol (OSC 7501): it tells
a terminal that answers its probe whether it works, waits on you or is
done. Inside tmux it tells nothing, since tmux answers only the device
attributes query sent after the probe (Claude Code 2.1.296, tmux 3.7c;
tmux/tmux#5713 asks for support, and its maintainer would rather wait).
With `roost-program-status` on, the runner relays the agent's terminal and
answers.

One Haiku task on the Linux host, manual permissions, with each report and
hook logged with its time:

- An approved `touch … && sleep 6` showed `running` 0.17 s after Return;
  hooks said nothing until the command ended, 6 s later.
- A request declined with Esc, and a long reply stopped with Esc, showed
  `interrupted` within a second, with no hook and no transcript read.
- Reports came 20 to 70 ms ahead of the matching hook, but the Stop hook
  came 20 ms before `done`. So while an agent reports, hooks no longer set
  its status, only what they know besides: the conversation, transcript and
  reply, the request's wording, work left in the background, an API error.
- Claude's own words for a request ("approve Bash: touch relay-proof.txt
  && …") are used when no hook names it; its description of the step under
  way is recorded as `activity`.
- Resizing (64 and 100 columns), Shift+Return, stop (no process left
  behind), resume and `/exit` (exited, 0) work as before. Nothing is
  reported while Claude asks whether to trust the folder.
- The runner used 0.09 s of CPU in two minutes in which Claude used 6.5 s.
  Relaying 21 MB of `seq` output took 0.87 s of CPU, and no longer than
  tmux alone.

Left: Codex reports nothing yet, and Pi says it will in its next release;
records Claude keeps for subagents are ignored. The ERT tests (Magit and
Evil ones skipped here) and 125 Python tests pass on macOS and the Linux
host.

### Status lights that move, 2026-10-10

Emacs 32 draws canvas images: pixels that Lisp writes and redraws in
place. With `roost-animations` on, the status light of an agent asking
you something pulses and one whose turn ended unseen glows; the rest
stay still. In a `-Q` Emacs 32 on macOS with six made-up tasks, one in
each state, and Roost uncompiled, as Clay runs it:

- A canvas has no transparency: unpainted pixels show black, so each
  light paints its background. In the sidebar the lights sit in the left
  margin (the `margin` face, Emacs 31 and later), where no highlight
  covers them; in the task panel and mode line they take the dot's place.
- A scaled canvas drew only a quarter of itself, and `create-image`
  scales by default (`image-scaling-factor` forced to 2 doubled a light to
  32×30 and made rows taller), so lights are made with `:scale 1`.
- Canvases ignore `:mask` too. The task panel's light, in the text of its
  first line, repaints its background while the selection highlight is on
  that line, and the mode line's light shows only in the selected window,
  whose background it paints.
- A first version, which moved working agents too, drew 12 frames a
  second and used 10% of a core: a closure made for every pixel. Plain
  arithmetic, distances cached per size and a redraw only when a light's
  motion takes one of its 16 steps brought that to 3%; compiling didn't
  help, since redisplay cost the rest. Agents at work rest now, so motion
  means an agent needs you. With two waiting, Emacs used 2% of a core;
  with none, the timer stops and it used 0.01 s of CPU in 20 s.
- Motion pauses while no Emacs frame has focus, and only lights in a
  visible window are redrawn. The mode line's light goes when nobody
  waits, and a task panel forgets the light of the task it showed before.

Elsewhere (Emacs 29 and 30, a terminal, or the option off) a light is
the dot it was, and the ERT tests stand in for canvases.

### A full configuration on Emacs 32, 2026-10-10

The author's daily Emacs became Emacs 32 (32.0.50, emacs-plus master)
the same day; CI tests 29.1 and 30.1. The suites ran on 32 first, then a
copy of the author's configuration (xah-fly-keys, Vertico, perspective.el,
modus-vivendi, global line numbers and `visual-line-mode`, Roost
uncompiled) with its own server, state and tmux socket, driven with real
key events: fake agents here and on claylien, and one Claude Code task
there (Haiku 5.5, 2.1.296) taken from prompt to review notes, a commit in
Magit over TRAMP's rpc method, and merge. tmux-control's 331 tests pass
on 32 and it compiles without warnings.

What worked: the menu from a terminal (`Esc SPC s`), naming the task and
the next step; the folder-trust prompt counted as waiting after 15 s;
permission requests through program status, approved and declined; a
notification naming the command; session search, a retired task's
conversation included; a review note sent with `@` and applied; stop,
resume and finish; the sidebar and panel through `C-x 1`, a narrow frame
and back.

Found and fixed:

- **A test failed on Emacs 32, and host errors could end in a stray
  line.** For a request's stderr, Emacs makes a pipe that notes "Process
  roost-rpc stderr finished" when it closes, and Emacs 32 can read that
  before the request does. Requests now make their own pipe.
- **Status lights sat on gray squares.** modus-themes gives the margin
  face the fringe's background, and with no fringe color it has none, so
  each light painted the fallback gray. A face without a background shows
  the default one, and lights now paint that.
- **Search results showed line numbers, and wrapped.** Global
  `display-line-numbers-mode` and `visual-line-mode` reached the search
  buffer, which came after the others were kept from them, and wrapping
  left TAB nothing more to show. The setup check had line numbers too.
- **A view that failed to draw stopped all polling.** An error drawing a
  list reply (a search buffer made inconsistent while testing) was taken
  for the host's failure, so every host showed "offline"; drawing again
  failed again before the refresh ended, so no host was asked again until
  Emacs restarted. A callback's error is now Roost's, and refreshes always
  end.
- **Moving lights cost CPU with Emacs in the background.** Their timer
  ran twelve times a second whether or not a light was due to move, and in
  this configuration each wakeup costs a redisplay: a timer doing nothing
  at 12 Hz used 2.9% of a core. With two agents asking, lights used 3.3%
  with Emacs in the background, where they don't move, and 6.3% in front.
  The timer now wakes when the next light is due to move, ten times a
  second for a pulse, and once a second while no frame has focus: 0.4%
  in the background (0.55% without lights) and 5.8% in front. Drawing is
  cheap (1 ms for six lights, uncompiled); the rest is redisplay.
- **Pickers lost their order.** Vertico sorts a plain list by length,
  which put "Other directory…" above the projects used last; the project,
  agent and issue pickers now keep their order.
- The setup check ran a long name into its detail ("Push · qa-projectno
  origin remote"), and sending, stopping, resuming and opening a shell
  said "Roost mean: send" where other actions say what they did.
- `make contract` on 2.1.296 found a new notification type,
  `plugin_notification`, a plugin's message through its `ui.notify`. Roost
  ignores types it doesn't map, so status was right; the scan knows it now.

Not Roost's: Magit's commit message shows "Error showing commit diff" in
any linked worktree over TRAMP, as every remote task is. In the worktree's
Git directory, `magit-toplevel` returns the working tree's path on the
host without the TRAMP prefix (the commit itself works). In the author's
configuration, a minibuffer prompt in Magit, such as a review note's,
leaves xah-fly-keys in command mode, where `;` isn't `roost-note`.

193 ERT tests pass on Emacs 32 with Magit (and on 30 without it), and
139 Python tests.

### A new user's first hour, 2026-10-10

The rounds before used the author's configuration. This one used none:
Emacs 30.2 with a fresh `--init-directory`, Roost and tmux-control
installed with `use-package :vc` from GitHub as the README says, Magit
from MELPA, fido, and no Roost settings but the hosts. In a throwaway
project, two Claude Code tasks (Haiku 5.5, 2.1.293, asking before each
command) worked at once on the same function; one committed, one left its
change uncommitted. The first was merged, which put the second behind
with a conflict; `u` had its agent commit, merge main, resolve the
conflict and pass the tests, and the second was merged too. A third task
was stopped and retired.

What worked: the setup check, the draft finding the project, `n` from
terminal to terminal, the agent resolving a real conflict on the first
try, merging with its cleanup, and the sidebar, terminal and panel side
by side.

Found and fixed:

- **Work the agent committed had nowhere to be reviewed.** `r` opened
  Magit's status with only a folded "Recent commits": a task's branch has
  no upstream, so Magit has nothing to call unmerged. The status now lists
  the commits not yet in the integration branch (`Unmerged into main`),
  and `RET` on that heading shows their changes together.
- **After a restart, Roost said nothing until opened.** Watching starts
  with the dashboard, the sidebar or a new task, so agents still at work
  went uncounted and unannounced, and Magit lacked Roost's keys. The
  install snippets now turn on `roost-watch-mode`, and the setup check
  says whether it ran from the start.
- **No way to Roost from where you work.** In an agent's terminal every
  key but `C-c` and `C-x` goes to the agent, and a plain configuration
  binds no Roost key, so it was `M-x` every time. `C-c ?` there, and in
  Magit on a task, opens the menu.
- **Two small tasks left three merge commits.** `m` made a merge commit
  for each task, and `u` had made one in the task, so main read
  `Merge branch 'roost/add-top-n-option-0e40ec'` around a merge of main.
  `roost-merge-style` now defaults to `squash`: one commit per task with
  its commits' message, and the updates gone.
- **Typing `yes` for things that lose nothing.** Stopping (which keeps
  everything), updating (which sends the agent a prompt), merging and
  retiring a task with nothing to lose wanted `yes`; the author's
  configuration answers every question with one key, so it never showed.
  They ask `y` or `n`; discarding work still wants the task's name.
- **A finished task's panel stayed.** It said the task had been retired
  and kept half the frame, which kept the next task's panel from docking.
  It closes with the task now.
- **Reading the reply didn't count.** Only the terminal marked an agent
  seen, so after reading its whole reply in the panel, `n` went back to
  it. A panel in the selected window counts now.
- **Requests began with the worktree's path.** The dashboard showed "Asks
  to run cd /Users/…/worktrees/5b12cd8500/add-top-n-option…", as Claude
  Code often starts a command with a `cd` into the directory it is already
  in. That `cd` is left out now, and paths in the worktree are relative.

Not changed: names made from prompts can read oddly ("when a file named
on the command line…" became `when-file-named-command`; Claude Code
writes no title of its session to borrow), and a dashboard half a frame
wide leaves about ten columns for the reply.

The changes were checked again in a plain Emacs 32 loading this branch:
the setup check, `C-c ?` in a terminal, a committed task reviewed through
`Unmerged into main`, and `m` squashing it into one commit and closing
its panel. Of 199 ERT tests, 198 pass on Emacs 32 with Magit and one
is skipped without Evil; 139 Python tests pass. The six new ERT tests
fail against the code before them, and a test session now fails rather
than waits on a question no test answered.

### The task panel beside the terminal, 2026-10-12

A survey of other tools' side panels (Claude Code's agent view, Codex's
review pane, Conductor's Checks tab, Cosine's side panel, Pentagon, workmux)
found the column beside one agent holding what its terminal doesn't show:
the goal, the Git and pull request state. Replies show in lists of agents,
and actions behind a key. The panel had led with the agent's latest reply,
which the terminal beside it already showed, and ended with a list of every
action, which `?` already opens.

Tried in a plain Emacs 30.2 (Magit, tmux-control from its main branch,
the sidebar and the panel on, no workspaces), with Claude Code 2.1.296 and
`--model haiku`, asking before each command. A local task added a
`search` command and its test. From the panel, `RET` on `notes.py`
opened its diff above the terminal, which stayed in view; `;` on a line
wrote a note, the panel counted it, `@` drafted the prompt, `C-c C-c` sent
it, and the agent made the change and ran the tests. Committing the test
by hand moved it under "Committed", with the edited file still under
"Uncommitted". On `claylien`, a task held at folder trust had a commit, a
staged rename, an edit and a new file made in its worktree over SSH; all
three files showed under "Uncommitted", and a note written in the
renamed file's diff, opened from the panel through TRAMP, was counted.

Found and fixed:

- **Docked didn't mean beside the terminal.** With the dashboard in the
  main area and the panel docked, `i` selected the panel, which left out
  the reply though no terminal showed it. The panel now leaves the reply
  out only while the agent's terminal is on screen, and redraws when it
  comes or goes.
- **The same advice twice.** With the next step at the top, the notes
  lower down repeated it for an agent at a startup prompt, one whose turn
  failed, and one that exited. Those notes are gone; the startup prompt's
  next step names folder trust, and the failed turn's says it failed.
- **"Uncommitted" twice.** The summary said "· uncommitted" over the label
  that says it per file; in the panel the summary leaves it out.

Not changed: a renamed file's diff, limited to its new path, shows the
whole file as new, as before; the panel's mouse use wasn't tried, since
the capture had no screen access; and docked beside the terminal, the
panel now leaves much of its column empty.

All 225 ERT tests pass on Emacs 32 with Magit and Evil, and 141 Python
tests pass.

### A question left open, 2026-10-14

On another machine (Emacs 31, perspective, vertico-posframe, recursive
minibuffers, hosts `dev` and `nebius-0`), clicks on tasks in the sidebar
did nothing until Emacs restarted. That Emacs had `Task: ` questions
open in the minibuffer, none on screen.

Tried in a `make qa` Emacs 32 with vertico, vertico-posframe and
perspective added as in that configuration, and two tasks. With `M-x`
open, a click on the other task's row hid the popup within half a
second and the minibuffer window stayed scrolled out of sight, so the
question was gone from the screen but still open. The task waited for
it, as Roost holds a task back until the minibuffer is done; more clicks
did the same, and `C-g` in the sidebar left the question open. A message
saying so didn't show either. Showing the task anyway was no answer: a
perspective switch left the mini-window on another minibuffer, and
quitting the question then restored the windows it had found, with the
first task's terminal in the second task's perspective.

Opening a task from a Roost command now quits the questions you left
open first, then opens it, and asks which task only after. Tried with
one and two questions open, with a click, `RET` and `t`; each opened
the task in its perspective, with its panel, and said what it quit. The
new `question_left` journey, a click and then `l` with `M-x` open, fails
without the change and passes with it, with and without vertico-posframe;
without recursive minibuffers, `l` had failed to ask.

Not found: what opened the first `Task: ` there, and why clicks added
more. Here a click found its row each time; `RET` or another task key on
a project heading asks `Task: `.

### Leaving things unfinished, 2026-10-14

Why the question left open (above) went unseen by the tests: the sweep
answered every question at once, every journey answered or cancelled
what it opened, `make qa`'s Emacs had no completion popup or
perspectives, and no check failed a click that did nothing. Each step of
`make qa` now fails a question open that you aren't in, unless the
journey left it so, and anything Roost holds back until such a question
is done; the sweep fails a click on a task's row that asks in the
minibuffer, the task listed or gone since. With the change above taken
out, both fail: the sweep with `Task: ` asked by a click on a gone task's
row, and `make qa` in 17 steps, each saying "Roost holds 1 back until
questions you aren't in are done", where only a timeout had said so.

The new `walk_away` journey leaves six things unfinished (`M-x` open,
`M-x` left behind in a terminal, Roost's `Switch task: `, its menu, a
draft, a task whose host hasn't replied) and then goes to a task six
ways (a click, `l`, `n` and `t` in the sidebar, a click on a
notification, a click in the terminal). `--popular` adds vertico,
vertico-posframe, recursive minibuffers and perspective.el. Run plain,
with `--popular`, and with `--popular --remote`, the whole of `make qa`
in the last, it found:

- With `M-x` left behind in a terminal, a click on a notification held
  its task back unseen, as clicks in the sidebar had. Fixed: the click
  quits the question once Emacs is waiting for you, not from the
  server's reply, which can come while a command waits.
- With perspectives, closing the second frame left the sidebar marking
  its task. Fixed: closing a frame draws the sidebar again.
- With Roost's menu open, a click on a task in the sidebar only says
  "Unbound suffix: `<mouse-1>`". Fixed after: a click on a task's row
  closes any menu and does what it does.
- With perspectives and the tasks on `qa-remote`, a shell pane opened
  again with `t` shows a line or two of history for a second or more:
  the perspective restores the window's start from the last visit, after
  the pane has scrolled since, and tmux-control anchors a split view's
  window to the screen's top only when output comes. Fixed after, in
  tmux-control, which now anchors it when it comes back: with that
  tmux-control, the shell pane started at its screen's top on each of
  four visits, a second after `t`.
- With perspectives, a frame made with `C-x 5 2` shows the task's
  terminal in a perspective of its own, which is no task's, so it has no
  panel. Fixed after: a workspace that is no task's follows the task
  whose terminal it shows.
- A click on the perspective bar's `Roost:` entry asked `Switch task: `
  in the minibuffer, the question a popup hides once you click
  elsewhere. Fixed after: it shows a menu at the pointer, as the
  project's choice does.

### Codex and Pi as surely as Claude, 2026-10-16

Codex 0.163.0 and Pi 1.3.0 on the Mac, with tmux 3.6a. Each ran first under
the runner's relay alone, every report and hook logged with its time, then
as a task in a separate Emacs 30.2 with its own state directory, tmux socket
and project.

What they report:

- Codex reports OSC 7501 whenever its output is a terminal, with no probe,
  and only `idle`, `working` and `blocked`, then `clear` at exit. It reports
  nothing while it asks to trust the folder and the hooks, then idles, works
  for about a second (its servers starting) and idles again, before any
  prompt.
- A finished Codex turn's Stop hook came 15 ms before `idle`, and an Esc's
  Interrupt hook 3 ms before it. A declined request went `blocked`,
  `working`, Interrupt hook, `idle`. An approved command showed `working` at
  once, and its PostToolUse hook came when it ended, 4 s later. With a
  command left running in the background, no `idle` came after the Stop
  hook until that command ended.
- Pi answered the probe and reported `working`; `blocked` with
  `kind=permission` and the title of an extension's confirm dialog; `done`;
  and `idle` after Esc. Its extension events `ui_prompt_start` and
  `ui_prompt_end` came in the same millisecond as `blocked` and the
  `working` after it. Esc gave `agent_end`, then `agent_settled` with
  `aborted`, then `idle`.

Before the fix, a relayed Codex task showed `interrupted` right after it
started, and again after a turn that finished: Roost took `idle` after work
for Esc, and set the Stop hook aside. Now Codex's hooks say when its turns
start and end, and its reports add an answered request, a question no hook
names, its start, and a turn that ends without its hooks.

Tasks in Emacs:

- Codex (gpt-6.1-sol, low effort), relay on. It asked to trust the folder,
  then to review Roost's eight hooks, while the panel said to answer in its
  terminal. It began the task's prompt with its hook browser still open, and
  until the hooks were trusted the task showed `ready` while Codex worked;
  from its first tool call it showed `running`. Its request to commit (its
  sandbox keeps `.git` read-only) showed `permission`, "Asks to run git add
  greet.py test_greet.py && git commit …", and declined, `interrupted`. A
  prompt sent with `e` asked again; approved, `running` within a second, and
  the turn ended `ready`, its reply in the notification. Esc mid-turn:
  `interrupted`. `K` and `s` resumed the same conversation, `ready` within a
  second, and a turn after it ended `ready`. `m` squashed it into main and
  removed its worktree and branch.
- Pi, with its own configuration: qwen3.6-35b-a3b in LM Studio, no API key,
  and an extension asking before each bash command. Relay off. Each dialog
  showed `permission` ("Run this command?") and, answered, `running`; Esc at
  a dialog, `running`, and Esc again, `interrupted`. LM Studio had loaded the
  model with an 8k context, too small for Pi's prompt, and it went round in
  circles. Reloaded at 48k for the run, it added `farewell` with a test, ran
  the tests and committed. A declined command went `permission`, `running`,
  `ready`. Resumed with the relay on, into the same session: a dialog showed
  `permission`, an approval `running`, the turn's end `ready`, and Esc
  `interrupted`. `m` squashed it into main.
- Claude Code 2.1.302 (Haiku), relay on: as before, `ready` after a turn
  and `interrupted` after Esc. At first it reported nothing, since the shell
  that started this Emacs exports `CLAUDE_CODE_DISABLE_TERMINAL_TITLE`,
  which turns its reports off; resumed without it, it reported.
- One notification came for each request, each turn that ended and each
  interruption, and none as Codex started.

Two cases found on reading it over had no live run: a dialog shown while
the agent rests, as a Pi extension's at startup or Claude Code's sign-in,
which ended `interrupted` through the relay and now ends `ready`; and a Pi
dialog between runs, which shows `permission`. Review found three more:
Pi's reports reaching the helper out of order across back-to-back dialogs,
which Pi doesn't wait on; a Pi dialog at startup, before its first report;
and a Codex report recorded after a newer hook, as when the registry is
busy. The Python tests replay all of them, with both agents' sequences
above: Codex's through a fixture that reports as it does, Pi's with and
without its newer events, and Pi's extension itself under Node.

Left: with the relay on, a Codex turn that starts before you trust Roost's
hooks shows `ready`, and a Pi dialog names only its title.

### Codex and Pi adapters

Used another disposable remote `hello-service` project, an isolated registry and
socket, and a separate GUI Emacs frame. Both agents had independent worktrees
and perspectives within the same project session. The existing user task was
left running on its original socket.

Codex CLI 0.160.0 was authenticated with the user's ChatGPT account. Its old
configured model rejected the first request; the test task alone selected
`gpt-6-luna` for the successful run. Global model configuration was unchanged.

1. Reviewed the eight per-invocation observer hooks in Codex's normal hook UI.
   All handlers called Roost's status helper, without approval decisions.
2. Submitted the greeting task in the actual Codex terminal. Roost recorded its
   conversation ID, tracked tool activity as `running`, and observed `Stop` as
   `ready`. Codex edited the implementation and added three regression tests.
3. Stopped and resumed through Roost. The conversation ID was unchanged and the
   original prompt, diff, test output and response remained visible.
4. Opened the supporting shell and independently ran
   `python3 -B -m unittest -v`: **all four tests passed**. Reopening it with
   `SPC r t` reused that shell. Opened remote Magit with `SPC r r`, expanded both
   real diffs, staged them and committed through Magit's message editor.
5. Stopped the task and used `SPC r m` to merge and retire. Commit `5e851ed`
   contained the reviewed change; the clean primary checkout retained it, and
   the task's branch, worktree and agent/supporting-shell window were removed.

Codex 0.160.0 defers `SessionStart` until the first submitted turn, including
resume. Before that, `starting` prevents Roost from pasting into possible startup
or hook-review prompts. Enter the first prompt in the native terminal, or supply
one during task creation. This behavior has a dedicated lifecycle regression
check and an explanation in task details. A failed model request can omit
`Stop` and leave the cached status as `running`; the terminal shows the actual
error. No transcript scraping or approval bypass was added.

Created Pi through the actual `SPC r c` agent picker, using installed Pi 0.78.1.
Its observer loaded alongside the user's existing extension and recorded turn
start/end and the exact session file. Native testing found that Pi rejects a
`--` argument separator; Roost now passes literal prompts without that separator,
with regression coverage for flag/file-looking prompts. Stop/resume restored
the same session file and visible original prompt/error transcript.

Pi's remote Anthropic credentials returned `No API key for provider: anthropic`,
so an actual model edit remains **unverified** and Pi is experimental. Roost did
not copy credentials from another CLI. Permission prompts from arbitrary Pi
extensions have no universal event and must be handled directly in the terminal.

Earlier failed launches left the QA terminal client aimed at a removed pane;
reconnecting that isolated tmux-control client restored the live view. Subsequent
native stop/resume and review operated on the correct panes. Emacs window
arrangements were adjusted during review; physical resize/input behavior is
subject to the limits below. Both test tasks were retired, the isolated server
and fixture removed, and the original Emacs state and user agent restored.

### Limits

Physical laptop/network loss and restarting the entire GUI Emacs process were
not simulated. Client disconnect/reconnect, cache reconstruction, and persistent
host discovery were checked separately. Native QA used one actual remote host;
multiple-host behavior is covered by ERT. OS notification delivery was disabled
for the disposable sessions; notification selection/deduplication is tested.
Concurrent edits from unrelated external clients remain subject to normal Git
and tmux behavior. Roost relies on a narrow tmux-control connection API,
so changes to that API need integration retesting.
