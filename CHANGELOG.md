# Changes

What each release changes, and what to do when upgrading. Newest first.

## Unreleased

## 0.14.0

To upgrade from 0.13:

- Update [Ghostel](https://github.com/dakra/ghostel) to 0.68.0, with its
  native module, and [ghostel-tmux](https://github.com/dakra/ghostel-tmux)
  to 0.4.0. `M-x roost-doctor` says which is older.
- Restart Emacs after updating, for the new keys.
- Remove any setting of `roost-terminal-backend`: terminals show through
  ghostel-tmux alone. The entry on it below says what to do with
  tmux-control's own settings. If you changed
  `tmux-control-remote-tmux-socket-setup`, retire or forget the remote tasks
  started with it before you upgrade.
- The task panel is on from the start. To go without it, add
  `(roost-task-panel-mode -1)` to your configuration.
- Each project keeps one more worktree, made ahead for its next task. Set
  `roost-ready-worktrees` to nil to go without.
- Discarding a task with work to lose asks you to type `discard`, not the
  task's name.
- Stopping a task ends what its agent or its shell left running. Start a
  server you want to keep outside the task.
- In Codex, a rule or hook of yours that names `mcp__roost__` tools needs
  `mcp__roost_task__`.
- If Emacs started a second agent for a task from another `TMUX_TMPDIR`,
  exit the extra one by hand: Roost refuses to resume or remove the task
  while both run.
- Tasks started before the upgrade get Roost's new tools when their agent
  next starts, as with `K`, then `s`.
- Walkthroughs and task briefs are off until you set `roost-agent-pages`
  and `roost-agent-brief` to t, and only new tasks follow them.
- Nothing else: each host gets the new helper with Roost's next request to
  it, and agents at work carry on.

Changes since 0.13.0:

- Ask the task's own agent for an interactive example. **Walkthrough…**
  in the panel or `C-c ? W` in the terminal opens an editable draft.
  **Expand** takes the terminal's space and **Restore** puts it back.
  Restart Emacs to pick up the keys. With an xwidgets build, set
  `roost-agent-pages` to `t` before starting a task. No extra package is
  needed. Pages remain off by default.
- Page buttons can open a draft even when the page arrived during a
  TRAMP operation. Restart Emacs to pick up the fix.

- A prompt of several lines sent to Claude Code shows in the task panel, the
  read view and search as you sent it, without the `<pasted_content>` lines
  Claude Code puts around it. Prompts already recorded are put right when
  Roost next lists the task. Nothing to do when upgrading.

- With Bezel enabled, the compact task panel can keep its shortcuts at
  the bottom while you scroll. Upgrade both packages to use the toolbar.
  If space is tight or Bezel is off, the shortcuts stay in the panel.

- **Where it stands** keeps the agent's latest five-line brief in the
  task panel. It's off by default, independent of `roost-agent-offers`.
  To use it, add `(setopt roost-agent-brief t)` to your init file after
  loading Roost, restart Emacs and start a new task.
- An agent coordinating work it offered can read its own task tree with
  `list_descendants`: children, grandchildren, their recorded statuses,
  pending offers and known pull requests. It cannot act on another task.
  Agents get the tool when they next start or resume with Roost's tools on.

- Tasks remember the full path of their tmux server, so starting Emacs
  from the Dock or a shell with a different `TMUX_TMPDIR` does not start
  another agent. Roost locates older tasks by their owned panes, and
  refuses to resume or remove a task while an extra run remains live.
  Exit any duplicate runs by hand before resuming or discarding.

- Drag the divider beside a scroll bar to resize a pane. Roost supplies
  one on frames without dividers while a pane is present. Reloading
  `roost.el` updates the sidebar's `RET` binding, dashboard header and
  view faces in open buffers. No settings need changing.
- `RET` opens a sidebar task again. Both panes have wider collapse buttons
  that stay in view and Collapse and Expand actions in the Roost menu.
  Click `? all commands` in the dashboard header to open the command menu.
  No setup is needed.
- The dashboard, sidebar and task panel use your theme's colours to pick
  out headings and keys and soften secondary text. No setup is needed.
  Use `(setopt roost-accent-faces nil)` to keep the previous faces.
- With Emacs's pgtk build, as on Wayland, the box for a review note opens in
  a window below the line, as it does in a terminal. It was a child frame,
  and closing one there can leave the frame under it without the keyboard,
  so Magit seemed to hang after a note. Nothing to do when upgrading.
- A task's agent notes the choices it makes as it makes them, with why
  and what it ruled out, through a new tool of Roost's, `note_decision`,
  for every agent that has Roost's tools (`roost-agent-offers`). The
  task's panel shows its plan and latest decisions, below its prompts.
  `a`, on the dashboard, the sidebar and a task's panel, lists them all,
  and asks a question about them of the model you set in
  `roost-ask-model`: one on your own machine, such as oMLX's or
  Ollama's, or any that speaks OpenAI's chat completions. The task's
  agent is left alone, and with no model set `a` lists the decisions
  alone. Every note is also kept, one line of JSON each, in
  `decisions/` under the helper's state folder. Tasks started before
  upgrading get the tool when they next start. Nothing to do when
  upgrading.
- A Pi task's agent is now told when to use Roost's tools: to offer a
  task, show an image or note a decision. Pi gave its model the tools
  but not what Roost's server says of them, so a Pi agent offered tasks
  only when asked, and noted no decisions. Roost's extension now puts
  those words in Pi's system prompt. Tasks started before upgrading get
  them when they next start.
- The list of a task's changed files folds to one line in every panel,
  from its first label, or with `roost-panel-files-folded`.
- `roost-terminal-backend` is gone: Roost shows terminals with
  ghostel-tmux alone, as it has by default since 0.13.0, and no longer
  has a way to show them through tmux-control and Eat. If you still set
  the option to `tmux-control`, Roost warns once and uses ghostel-tmux.
  tmux-control's own settings no longer apply to Roost either:
  `tmux-control-ssh-options`, `tmux-control-default-socket-name` and
  `tmux-control-remote-tmux-socket-setup`. To upgrade, remove any
  setting of `roost-terminal-backend` from your configuration, put SSH
  options you set for tmux-control in `~/.ssh/config`, and set
  `roost-socket-name` if you had tmux-control use a socket other than
  `main`; tasks you already have keep their socket. If you changed
  `tmux-control-remote-tmux-socket-setup`, Roost may not find remote
  tasks started with it, so retire or forget them before upgrading;
  Roost's warning says so too. You can uninstall
  tmux-control and Eat if nothing else uses them.
- A task started while its project's primary checkout was on a detached
  HEAD has no branch to merge into. Its next step says so and that `B`
  picks one; `m`, `u` and `P` say the same rather than ask and then be
  refused by its host; and `x` asks to discard work "not merged into any
  branch", naming `B`. Its questions, messages and the line in Magit's
  status had a blank where the branch goes. Nothing to do when upgrading.
- The Roost menu in the menu bar offers every command of the `?` menu's
  Roost group, over the dashboard, the sidebar and a task's panel: New
  conversation, Search conversations, Workload and Setup check are new
  there, the sidebar's has Dashboard, and a panel's has them all. Nothing
  to do when upgrading.
- `!`, Setup check, works in the dashboard, the sidebar and a task's
  panel, as every other key of the menu's Roost group does; it worked
  only in the menu. The dashboard with no tasks names it in place of
  `M-x roost-doctor`. Nothing to do when upgrading.
- An agent withdraws an offer of its own that no longer stands, as when it
  did the work itself or found it wrong, with Roost's new tool
  `withdraw_offer`, and says so in its reply: the offer's row goes. It can
  withdraw only its own task's offers, and only while they wait; a task you
  are starting from one goes on. A draft you opened from one it
  withdrew stays yours: its header says "The offer no longer waits", Create
  still makes its task under the one that offered it, and Cancel asks
  first. Tasks started before get the tool once their agent starts again;
  Claude Code tasks run it without asking, as they do `propose_task`.
  Nothing to do when upgrading.
- A task's conversation set to read (`V`) shows Roost's menu for its task
  on `?` or `C-c ?`, as its panel and its terminal do; with Evil, `?`
  keeps its meaning there and `C-c ?` shows the menu. It had only `q`,
  `V` and `g`, and `C-c ?` did nothing there. In the menu, `V` reads
  *Back from conversation* while the page shows. Nothing to do when
  upgrading.
- Questions and messages read more plainly. Deleting the branch a pull
  request merged asks "Its pull request #12 merged all of feat. Delete
  feat too?", the question last. Forgetting a task says "Forgot NAME"
  even with nothing left behind, as retiring and discarding say what
  they did. A host that doesn't answer in time is named, not the request
  it was asked, which for `x` was "discard", and each of them when
  several don't, with Jira named as Jira. An offer's title is quoted
  where a question or "Already creating" names it; forgetting a host with one task says "its
  agent", and the panel's collapse, with the panel off, names its key.
  Nothing to do when upgrading.
- A message that names one of Roost's keys names it as you press it where
  you are: in a task's terminal, where every other key goes to its agent,
  and in Magit on a task's worktree, after `C-c ?`, as "stop it (C-c ? K)
  first". That holds for resuming a
  stopped agent you opened, what `n` says of a task it opens, finishing
  a merge in Magit after `u`, and `x` on an agent at work. `x` on an agent
  that asks you something says to answer it in its terminal, where it
  used to say to wait. Nothing to do when upgrading.
- Search results (`/`) name their keys in a header line, as the
  dashboard does: `RET`, `TAB`, `n`, `p`, `g` and `?`, two of which move
  differently there than in the dashboard. The attempts you compare (`=`)
  say that `?` on an attempt shows the rest you can do with it, such as
  finishing the others. Nothing to do when upgrading.
- `'`, Go to note, works in the dashboard, the sidebar and a task's
  panel, as every other task key of the menu does; it worked only in
  Magit. From one of those, the menu's Go to note goes to the notes of
  the task its heading names, not of the task whose worktree the buffer
  was opened from. The right-click menu offers Read conversation and Go
  to note. Nothing to do when upgrading.
- `roost-risky-paths` names paths whose changes call for a close read,
  as `.gitignore` patterns (`!`, sets and escapes included, case
  counting), in your configuration or a project's `.dir-locals.el`; a
  project on another host is read when you start a task there. A task
  that changes one gets a `⚑` after its name in the sidebar and
  dashboard, and its panel names the paths, a moved file by where it
  was too. Off until you set it. Nothing to do when upgrading.
- `x` no longer offers to delete the branch a task's worktree went to when
  a task works on that branch or merges into it. Its host won't
  delete such a branch, so a yes used to get the whole discard refused.
  It discards the task keeping that branch, and the next step and the
  task panel say so. Should its host know of such a task before Emacs
  does, `x` asks again whether to discard the task, keeping the branch. Nothing to do when upgrading.
- A task's diff, a file's diff from its panel, the commits Magit's status
  lists as unmerged and the commits a pull request's text lists measure the task's own work from the upstream of
  the branch it merges into when that branch lags it, as the panel's
  counts already did. They used to show commits upstream you hadn't
  pulled as the task's. Nothing to do when upgrading.
- A task you start from an offer for another project, as every offer of
  a conversation is, starts at the upstream of that project's branch when
  the branch is behind it with no commits of its own, as one offered in
  the same project already did. It used to start at the local branch, so
  its agent worked without changes you hadn't pulled. Nothing to do when
  upgrading.
- `c`, or a project's `+` in the sidebar, starts a new task's draft
  after you opened an offer only to read it. It used to show that offer's
  draft again, so you could not start a task of your own without
  cancelling it first. The offer waits under its task, as when you cancel
  its draft. An offer's draft you wrote in is kept, as any draft of yours
  is. Nothing to do when upgrading.
- An agent's offer has a title of at most 32 characters, a few words
  that the sidebar cuts little if at all. Roost refuses a longer one, and the agent
  reads why and offers it again with a few words, the rest in its brief.
  Offers waiting from before you upgrade keep their titles. Nothing to do
  when upgrading.
- A task an agent offered for another project, and you started, is no
  longer indented in that project's list in the sidebar and dashboard, as
  if it sat under a task there. It starts its own line. Nothing to do when
  upgrading.

- A task's row in the sidebar shows a small `⋯` button while the mouse
  is over it, in place of its status, and the current task's row ends
  with one, or shows it on hover too where the sidebar is too narrow for
  it or its status is a mark such as `!`. A click on it shows the task's actions, as `mouse-3` on
  the row does, so you can finish a task, or do anything else to it, with
  the mouse alone. Task menus put "Retire or discard…" second, under
  "Open agent terminal". The current task's name and status have three
  columns fewer. Nothing to do when upgrading.

- Roost asks for Ghostel 0.68.0. Ghostel 0.67.0 stopped Emacs crashing
  when a terminal grew wider without its lines wrapped again, and sizes a
  terminal's cells by the window it shows in, as on a frame with another
  font. When upgrading, update Ghostel and its native module if
  `M-x roost-doctor` says it is older.

- A task whose pull request merged after its agent's last reply says
  `merged`, though you never opened it, as when you merged it from another
  conversation: merging it acted on that reply. It said `ready` until you
  opened it. A reply after the merge still says `ready`. A pull request
  that merged before you upgrade counts once its host's next poll records
  when it merged. Nothing to do when upgrading.

- Discarding a task with work to lose asks you to type `discard`, not the
  task's name, which was long to type for a long name with spaces, and
  hard to dictate. `Discard.`, with a capital and a full stop, does too.
  Anything else, its name among them, keeps the task. Nothing to do when
  upgrading.

- When a task's worktree is on a branch of its agent's, `feat`, and a pull
  request merged all of it, `x` asks "Delete feat too? Its pull request #12
  merged all of it". On `y`, its host deletes `feat`, which Git calls
  unmerged after a squash merge, once it checks that the pull request still
  has all of it, and its remote-tracking branch once the remote has no
  `feat`. `x` left it behind every time, for `git branch -D` by hand. On
  `n`, the task goes and `feat` stays, as before. Nothing to do when
  upgrading.

- Retiring, merging, discarding or forgetting a task whose tmux session
  holds a window you opened there names what is in it, as "bash in window
  1", and asks whether to close it too. Before, it stayed, with its shell
  in the removed worktree, and the session with it, where no view of
  Roost showed it. It still stays unless you say yes. Nothing to do when
  upgrading; a session left by an earlier retire is still there, under
  `tmux -L <socket> list-sessions`.

- A task created from an agent's offer keeps the name of the task that
  offered it, and its panel goes on saying "Started from NAME, a task Roost
  no longer has" once that task is retired, discarded or forgotten. It
  said only "a task Roost no longer has". Nothing to do when upgrading;
  tasks created before it still say that.

- In a checkout with a remote named `upstream` beside `origin`, Roost
  finds and opens pull requests, and lists issues, on origin's repository,
  where it pushes. gh preferred upstream's, so a task's pull request went
  unseen, open or merged, and `P` could look for it on the other project.
  A default you set with `gh repo set-default` still wins. Nothing to do
  when upgrading.

- Finishing the task you are in, by retiring, merging, discarding or
  forgetting it, lands you in another task's workspace: the one you came
  from, else the one waiting for you that `n` would open, else the task
  you used last. With perspective.el you often landed in `main`, and with
  tabs in the tab used last, while other tasks' were open. Nothing to do
  when upgrading.

- A task's size and the commits it is ahead are counted from the upstream
  of the branch it merges into, such as `origin/main`, when the local
  branch is behind it with no commits of its own: commits upstream you
  hadn't pulled counted as the task's, as for a worktree on a branch made
  from `origin/main`. A task created from an agent's offer starts at that
  upstream too, rather than at the old commit, and still merges into the
  local branch. Roost doesn't fetch for either. Nothing to do when
  upgrading.

- A page, the conversation you read with `V` or one an agent shows, keeps
  to its window with line numbers on, as a global mode can turn them on:
  it drew over the task panel beside it. Nothing to do when upgrading.

- `V` reads a task's conversation as a page in place of its terminal:
  what you sent and the agent's last words for each turn, set in a serif
  for reading, with what it wrote on the way folded under them. *Read* in
  the task panel does the same, and reads *Back* while the page shows:
  a click on it, `q` or `V` go back. It reads what Claude
  Code, Codex and Pi keep, on remote hosts too; for OpenCode, the latest
  prompt and reply. Without xwidgets, Emacs's own HTML renderer sets it.
  Nothing to do when upgrading.

- Roost stays quick with many task terminals open. With about fifty,
  each command that asked which task a terminal shows looked through
  every buffer once for each task, and starting a task took four to ten
  seconds; it takes two to five now, the rest being Emacs drawing and
  collecting garbage. Nothing to do when upgrading.

- The task panel is on from the start: opening a task docks its panel
  beside the terminal, where the frame has room, without
  `(roost-task-panel-mode 1)` in your configuration. When upgrading, that
  line can go, though it does no harm. To go without the panel, press `q`
  in it or `I`, or add `(roost-task-panel-mode -1)` to your configuration;
  the `»` before the task's name collapses it to a strip instead.

- A `»` before the task's name in the panel docked beside a terminal collapses it
  to a strip at the frame's right edge, and a click on the strip expands it
  to the width it had, as the sidebar's `«` does for the sidebar. `M-x
  roost-task-panel-collapse` does either. Nothing to do when upgrading.

- A task's terminal is in its worktree again, as it was before ghostel-tmux
  became the default: `find-file` and other commands that read a file
  name from it start there, rather than in your home directory. Nothing to
  do when upgrading.

- A `«` at the top of the sidebar collapses it to a strip at the frame's
  edge, and a click on the strip expands it to the width it had: the one
  you dragged it to, else `roost-sidebar-width`. `M-x
  roost-sidebar-collapse` does either. Nothing to do when upgrading.

- The sidebar rules a hairline under each project's heading and under
  "Start a task in", as the dashboard does under its headings, and a task
  whose worktree is on another branch names as much of that branch as its
  row has room for, rather than 14 columns of it. Nothing to do when
  upgrading; `roost-decorate` set to nil draws no hairlines.

- A new task's worktree, when none was made ahead for it, is now made in
  the task's terminal, where you see Git check out its files, rather than
  before Emacs hears back. In a 37,000-file project Emacs hears back in
  0.2 s rather than 2 s, and in one using Git LFS the 15 to 19 s
  checkout runs in the terminal instead. Until the worktree is made,
  Magit, the files and the diff say it is still being made, and retiring
  or discarding is refused until it's done. Stopped partway, resuming the task (`s`) makes it again; cut short
  by a host restarting, it is kept for you to discard, which the panel says
  and `x` offers, rather than calling Git's files your changes. Nothing to do when upgrading.
- Starting a task in a project whose `.dir-locals.el` sets a risky
  variable, such as `roost-teardown-command`, asks about it once again,
  rather than twice since the worktrees made ahead.
- Starting a task in a project no longer checks out every file. Each
  project keeps a worktree made ahead in the background, which the next
  task takes, checking out only the files that changed: in a 37,000-file
  project Emacs hears back in under half a second rather than 2.8 s. It costs one
  more checkout per project, shown by `git worktree list`; set
  `roost-ready-worktrees` to `nil`, globally or per project, to turn it
  off. It is made once the task before has started, so as not to slow the
  checkout or setup in that task's terminal, and one not taken in a week
  goes at the next refresh. Nothing to do when upgrading.
- Retiring or discarding a task no longer waits for its worktree to be
  deleted. Once the checks pass, the worktree is moved into the state
  folder's `trash/` in one rename and its files are deleted in the
  background: on a 37,000-file worktree, retiring went from 2.2 s to
  0.6 s. A worktree on another file system than the state folder is
  removed by Git, as before. Folders that can't be listed, as a test of
  permissions leaves them, are deleted in the same run. Nothing to do when upgrading.
- The helper times each step of starting and finishing a task, from
  `git worktree add` and the setup command to the agent coming up, and
  from the checks before deleting to removing the worktree, in the state
  directory's `timings/`. `make timings` shows the slowest steps over the
  last 20 tasks; the manual's Development section says how on an SSH host.
  Nothing to do when upgrading: tasks started by an older helper are
  timed from their next request.
- The sidebar and the task panel keep one width across tasks. Dragged in one
  task, either is that wide in every task, rather than each workspace putting
  back the width it saved. `roost-sidebar-width` and `roost-task-panel-width`
  are where they start. Nothing to do when upgrading.
- Retiring a task keeps, for 30 days, what removing its worktree and branch
  would delete without counting: a commit only a reflog held, as after the
  agent reset back past it, by a ref under `refs/roost/kept/`, and ignored
  files, such as `.env.local`, copied into the state folder's `kept/`. The
  message after `x` or `m` says what was kept and where. A folder Git
  ignores whole, as `node_modules/`, and files past 16 MB are left out.
  Nothing to do when upgrading.
- A retire that Git cut short, as when something wrote into the worktree
  as Git deleted it, can be finished. Git forgot the worktree with half its
  files gone, and Roost said "Git can't read the task's worktree ... bring
  back what is missing" for good. Now Roost makes it a worktree again with
  its files back, names what was written there meanwhile, and retiring
  again once you have dealt with that finishes.
- A teardown command that leaves a file in the worktree no longer just
  blocks retiring: the refusal names the file and says to have the command
  clean up after itself or to ignore what it leaves, as it runs again on
  each retire.
- A project or state folder named under a user this host doesn't have
  (`~someone/project`) is refused with a plain message, rather than an
  internal error.
- Codex tasks start with a server of your own named `roost` in
  `~/.codex/config.toml`. Codex merged Roost's tools into yours: a task
  failed to start beside an HTTP server, and took your server's environment
  and switches. Roost's server is now `roost_task` for Codex, and its hooks
  name the tools `mcp__roost_task__…`. When upgrading, tasks started before
  keep the old name until they start again; a rule or hook of yours that
  names `mcp__roost__` tools in Codex needs the new name.
- A Codex task whose state directory's name holds a DEL character starts:
  Codex refused the hook and server settings Roost gave it.
- A Codex task that ends a Plan-mode turn with a note of its own after the
  plan, as a subagent's that ended, shows as asking about its plan, not
  ready.
- A Pi task's page drawn as the model writes it is shown whole only when
  Roost can keep it: a page of non-Latin text, or mostly tags and quotes,
  showed whole and was then refused as more than 512 KB. One that grows
  past that, or that you stop with Esc while it is written, closes rather
  than staying half drawn, and Roost says it stopped.
- A page that fills its frame no longer deletes the frame when its task
  goes while you have another frame open. Your windows come back, as for
  an image.
- With Evil, `q` goes back from several images or a page an agent shows,
  and from a terminal still connecting, rather than recording a macro;
  over one image, `q`, `z`, `n` and `p` are Roost's in normal state too.
  These views start in `roost-evil-state`, as the panels do, or in motion
  state where it is nil.
- Magit's status of a task opens beside an image its agent shows, or in
  place of another window, rather than in the image's window.
- The sidebar shows the task you work on when your windows come back:
  after `q` from an image that filled the frame, or going back to a
  task's tab or perspective. It came back at its top, the task's row out
  of view.
- Retiring or discarding a task no longer deletes a file that something its
  agent left running wrote as the worktree went, as a dev server started
  with `nohup` does. Stopping a task now ends what its agent and its shell
  left running, and retiring a worktree with submodules checks it once more
  just before Git removes it; what won't end keeps the task from being
  retired or discarded, and Roost names it; discarding counts again once the agent
  is stopped, and refuses if there is more than it told you. When
  upgrading: a server you started from a task's agent or shell stops with
  the task, but for a daemon, such as a build tool's server; start it
  outside the task to keep it running.
- Tasks on a remote host attach when the host writes to stderr, such as a
  login script's warning, while Roost asks it where its tmux socket is.
  The warning became part of the path, and every task on that host said
  "Could not attach" until Emacs restarted. A line a login script prints
  before the answer is left out too.
- A terminal on a host whose connection drops while you answer a question
  in the minibuffer is tried again. It said "Could not attach" of a session
  that had attached, and stayed so until you opened its task again.
- A terminal waiting for its session no longer says "Could not attach"
  while it connects: when a try of a dropped host's connection, an open in
  another frame, or ghostel-tmux switching another client to the session
  attaches it, every window waiting for it says
  "Connecting to" it. Its mode line says the same as its text: "Could not
  attach" or "Detached", not "Connecting".
- With tab-bar or perspective.el workspaces, a task opened in two frames
  while it connects shows its terminal in both, though one was in another
  workspace when it connected. And the buffer that stood in for a terminal
  you put another buffer over, before it connected or while a question was
  open, goes once it does, rather than staying hidden; so does one kept for
  a tab or perspective you close.
- A terminal that cannot attach its task's tmux session says so. When the
  session went as you opened the task, or the connection dropped as it
  attached, the window said "Connecting to" the session for good. It now
  says "Could not attach to" it, and that `q` goes back and opening the
  task again tries once more.
- A task's terminal shows in its workspace when you go back to it by its
  tab or perspective. If you left the workspace before the terminal had
  connected, it showed some other buffer in the terminal's place.
- Roost asks for ghostel-tmux 0.4.0, which it has needed since 0.13.0: with
  0.3.0, opening a task failed with "Wrong number of arguments". When
  upgrading, update ghostel-tmux if `M-x roost-doctor` says it is older.
- An agent's offer waits on when the task you create from it fails to start,
  as when the repository's post-checkout hook fails: its row no longer goes
  with nothing made. Create the draft again, do it here, or dismiss it.
- Do it here (`e`) on an offer is refused while its draft is creating its
  task, and an offer the agent made again is sent to it again rather than
  answered with "Already sent".
- An agent that offers a task in the project of a user this host doesn't
  have (`~someone/project`) is told so, rather than getting an internal
  error.
- An image that fills the frame gives your windows back when it goes.
  Retiring or discarding its task, a task dropping from the list, or
  killing the image's buffer left the frame with one window, and the windows
  you had before were gone. They come back now, as with `q`.
- Another task's image goes when you open a view of a task without a
  terminal. The files, review or Magit of a stopped task took the frame
  and put the other task's terminal away, but left its image there. The
  image goes too now, and comes back when you open its own task.
- A page shown after a small image gets a window of a page's size. It
  kept the few lines of the image before it; it now gets four tenths of
  what the window and its terminal have, unless you resized the window.
- A `%` in an image's file name reads as itself in the line over one of
  several images, where a name such as `cpu-50%-idle.png` was not shown as
  written.
- A page a Pi task was writing goes with its task. What the task kept
  of the page for Emacs to show as it was written, in `live` under Roost's
  state directory, stayed after the task was retired, discarded or
  forgotten. Files left by tasks that went before this stay: remove
  `live/*.json` and `live/*.json.part` there by hand if you mind them.
- One odd file among an agent's conversations no longer stops the task
  list or a search for every task on its host. A line nested deeper than
  Python reads, as a tool's input can be, failed the list, the task panel
  and every search there with "RecursionError", and ended a task's Roost
  tools for the rest of its session; such a line is now passed over. A
  session file that was a FIFO held the list of a host with a Pi task, and
  any search, for good: Roost now reads only regular files, keeps only a
  session Pi names in the folder Roost gave it for the task, and a search
  keeps to its time within one long line too. When upgrading: a search
  passes over a conversation file that is a symbolic link, so keep the
  files themselves where the agent writes them.
- A task keeps the image or page it shows when a reply read before its
  agent showed it, as one to opening the task, comes after the list that
  read it since. The panel dropped its Image or Page line, or named the one
  before, and `roost-show-image` said the task had shown no image, until
  the next list. Nothing to do when upgrading.
- An offer's draft that has asked for its task stays yours until the task is
  made. Before, one that got no reply, asked again and quit at the question
  about the project's setup command read as an offer you had only looked at:
  `RET` on the offer opened it anew, and Create then made a second task
  beside the first; `C-c C-k` and Dismiss offer closed it without asking.
  Nothing to do when upgrading.
- With `roost-program-status` on, a Claude Code task started on a prompt
  could read `ready` through its whole first turn, so a prompt sent to it
  went through unasked. It reads `running` now. Nothing to do when
  upgrading.
- A working agent that has sent no event for 15 minutes, and for three
  times the longest gap between its events this session, says `quiet`,
  dim, in place of `running` in the sidebar, dashboard and task panel: it
  may hang or loop. It doesn't count as waiting. Each tool the agent
  uses counts as an event, with `roost-program-status` on too, and time is
  measured by its host's clock; time Roost couldn't see, as while this
  machine slept, counts in no gap. Claude Code and Codex only, as Pi and
  OpenCode say only when a turn starts and ends. `roost-quiet-after`
  sets the 15 minutes, or nil or 0 to turn it off. Nothing to do when
  upgrading.
- `M-x roost-check` runs a command that checks a task's work, such as
  `make test`, in its worktree, and the task panel says under `Checks`
  how it went, run again with `g` in its buffer or stopped, and whether
  the task's worktree or agent changed since, comparing changes not yet
  committed by content, so an edit that keeps their size counts too.
  `roost-check-command`, in
  your configuration or a project's primary checkout's `.dir-locals.el`
  (never a task's worktree's), is the command it offers. Nothing to do
  when upgrading.

## 0.13.0

To upgrade from 0.12:

- Install [Ghostel](https://github.com/dakra/ghostel) (from MELPA) and
  [ghostel-tmux](https://github.com/dakra/ghostel-tmux), which draw the
  terminals now, as [Install](docs/manual.md#install) shows. Ghostel offers
  to download its native module the first time a terminal opens. Roost no
  longer uses tmux-control, which you can remove; if you set
  `roost-terminal-backend`, remove that setting first.
- A straight.el or Doom recipe for Roost with `:files ("roost.el" "scripts")`
  needs `("roost*.el" "scripts")`, for `roost-ghostel-tmux.el`.
- A terminal's keys are ghostel-tmux's: tmux's own after `C-t`, such as
  `C-t o` for the next pane.
- Restart Emacs after updating, for the new `L` key.
- Tasks of every agent start with Roost's tools, which add a few sentences
  to each request the agent makes. Set `roost-agent-offers` to nil to start
  agents without them.
- Stop and resume (`K`, then `s`) a running Claude Code task that started
  with `roost-agent-offers` on to give it `show_image`. A Codex, OpenCode
  or Pi task started before the upgrade, and any task started with the
  option off, stays without Roost's tools: start a new one to have them.
- Nothing else: each host gets the new helper with Roost's next request to
  it, and agents at work carry on.

Changes since 0.12.0:

- **A page you ask a Claude Code task for shows beside its terminal.** With
  `roost-agent-pages` on, a task whose first prompt asked plainly for a
  page, as in "make me a page that walks through it", mostly made it with
  Claude Code's own Artifact tool, which publishes the page to claude.ai
  and shows nothing in Emacs: 38 of 42 real tasks did, on Sonnet, Opus and
  Haiku. Roost's tool now says, before anything else, that a page you ask
  for is shown with it unless you ask to publish or share one, and 4 of 46
  did, none of them Sonnet's. A page you ask to share or publish still
  goes to Artifact; if a task starts one you wanted here, tell it to show
  the page here instead. The sentence is in the tool every agent is given
  and adds about thirty tokens to each request; `docs/validation.md` has
  the counts. Nothing to do when upgrading: tasks started from now on
  have it.
- **A page a Pi task writes shows as it is written.** With
  `roost-agent-pages` on, a Pi task on this machine opens its page beside
  its terminal as the model starts on it, and the page fills in as the
  model writes it, where it used to show once whole. Pi tells Roost's
  extension what there is of a tool call's input as it comes, and Roost
  does this for Pi alone so far: other agents' pages, and a Pi task's on
  another host, show once whole, as before. It needs a model whose server
  sends a tool call's input as it is written; LM Studio sends it whole, and
  the page then fills in at once. Nothing to do when upgrading: Pi tasks
  started from now on do this.
- `/` searches the conversations of Codex and Pi tasks too, retired tasks'
  included; until now it found only what was said in Claude Code tasks.
  Each host reads the rollouts Codex keeps in `~/.codex/sessions`, those
  of sessions started in a task's worktree, and the session files Pi
  writes in the folder Roost gives each task. Each message names its
  agent, and a Codex subagent's session is left out, as Claude Code's
  are. OpenCode keeps its conversations in a store of its own, which
  Roost doesn't read: a host with an OpenCode task says they are not
  searched. Nothing to do when upgrading.
- **Codex, OpenCode and Pi tasks have Roost's tools too.** With
  `roost-agent-offers` on, a task of any agent can offer tasks
  (`propose_task`) and show you an image beside its terminal
  (`show_image`), and with `roost-agent-pages` a page it writes; until now
  only Claude Code tasks could. Each agent is given the helper's MCP server
  for the one task, with nothing written to its own settings, and runs
  those tools without asking: Codex by config overrides on its command
  line, OpenCode in its inline config, and Pi through Roost's extension
  (Pi 0.99.0 or newer; an older one goes without). When upgrading: tasks you start from now on have the
  tools, which add a few sentences to each request the agent makes; set
  `roost-agent-offers` to nil to give agents none. A Codex, OpenCode or Pi
  task started before the upgrade stays without them.
- An agent can show several images together, as a before and an after: up
  to six, of 16 MB in all. Roost lays them out in the rows that draw them
  largest in the window, all at one scale and each over its file's name.
  Click one and it fills the frame alone; `n` and `p`, or the arrows above
  it, show the others in its place, and a click or `q` goes back to them
  all. Its tool, `show_image`, takes `paths` for this; tasks started or
  resumed after upgrading have it. Nothing else to do when upgrading.
- Opening an agent's offer no longer takes it. Clicked to see what it was
  and left for another task, an offer had gone from the sidebar, with its
  draft in a buffer nothing showed. Now it waits under its task until you
  create its task, have the agent do it, or dismiss it; opening it again
  shows the draft as you left it, another offer opens in place of one you
  only looked at, and the draft has a **Dismiss offer** button. Nothing to
  do when upgrading.
- **Terminals are drawn by Ghostel, through ghostel-tmux.** Roost needs
  [Ghostel](https://github.com/dakra/ghostel) 0.65.0 and
  [ghostel-tmux](https://github.com/dakra/ghostel-tmux) 0.3.0 or newer, in
  place of tmux-control. A terminal draws the images an agent sends in the
  Kitty graphics protocol, as [Pi does](docs/manual.md#images-in-a-terminal):
  Roost starts Pi so that it sends them. A task's terminal is named in its
  mode line by its host and task. Tasks, their tmux sessions and the helper
  are unchanged, and agents at work stay at work. When upgrading, install
  the two packages, as the notes above say; without them, opening a task
  says which is missing. ghostel-tmux is new to Roost:
  [A task's terminal](docs/manual.md#a-tasks-terminal) lists what is
  untried, and that Emacs 30.2 on macOS can crash after a host's connection
  drops.
- A task you open over a slow connection opens. With ghostel-tmux, the
  split of a task with a shell beside its agent could come back in your
  window while the host replied, and Roost then said you had gone to
  another window and opened nothing. Nothing to do when upgrading.
- An image an agent shows gets a window the size it needs, up to half the
  terminal's space: to the terminal's right, or below it for a wide image
  or a terminal with no columns to spare. It was four tenths of the
  terminal whatever the image. Click the image, or type `z` there, and it
  fills the frame; a click or `q` puts the windows back. An image much
  taller than its window is as wide as it, for you to scroll. One that
  another task's terminal took off the screen comes back when you open its
  own task again. The next image's window is resized for it unless you
  have resized it yourself. Nothing to do when upgrading.
- `roost-task-opened-functions` are your own functions to run once Roost
  has shown a task's terminal, such as a modal setup's that enters its
  insert state there. Nothing to do when upgrading.
- A Pi task's latest reply is the one its turn just ended with. Roost read
  it from Pi's session file, which Pi had not always written yet, so the
  panel and the dashboard could show the reply before until the next
  refresh. Pi now hands Roost the reply as the turn ends. Nothing to do
  when upgrading: tasks pick it up when they next start or resume.
- `x` finishes with a task whose agent reports work left in the
  background: it asks, saying it stops the agent, and stops it before
  retiring. Its turn has ended, and that work lives in the worktree `x`
  removes, so there was nothing to wait for. Claude counts a teammate, a
  named agent it can send to, as background work even once it idles, for
  as long as its session lives, which made `x` refuse such a task for
  good; it said "or wait", which never ended. The task panel now names
  `x` there too, once its work is merged. `K` still stops an agent in the
  middle of a turn, which `x` keeps refusing. Nothing to do when
  upgrading.
- A task can leave its pull request to its agent: `L` on a task, or
  `roost-leave-pull-requests` for new ones. When a check fails on it, a
  review thread waits or it conflicts with the branch it merges into, Roost
  then tells the agent itself, in one line such as "Roost: A check failed
  on #12. Fix it.", rather than say it waits on you: once for each, while
  the agent rests at its prompt and you aren't at its terminal, and five
  times at most for each kind. If the agent stops with the pull request as
  it was, the task waits on you as before. It works with every agent, while
  Emacs runs, and Roost still never merges. Off unless you turn it on.
  Restart Emacs after updating for the `L` key; nothing else to do when
  upgrading.
- An agent that has done something Roost had yet to hear of, as on a
  prompt from another terminal or the Claude app, is no longer told of a
  failed check or a review thread as it stood before that: Roost looks
  again first, and tells it only of what is still there. Nothing to do
  when upgrading.
- An agent can show you a page it writes, once you turn it on with
  `roost-agent-pages`: ask a Claude task for a diagram of what it changed,
  a mock-up or something to try, and it opens beside the task's terminal as
  an image does, in place of what the task showed before. What moves in it
  works there. A button that asks the agent something opens a draft to the
  task with its words, which you send. The agent's code runs in a frame
  that can run scripts and load libraries from four hosts, and can reach
  nothing else. It needs a graphical Emacs built with xwidgets; in another,
  Roost says the task has a page it can't draw. It is off by default, as
  its tool, `show_widget`, adds to each Claude request, and needs
  `roost-agent-offers`. New tasks follow the option.
- An agent can show you an image: ask a Claude task to show you a
  screenshot or a chart, and it opens in a window beside the task's
  terminal, which draws no images itself. You stay where you are; the next
  image takes the first one's place, and `q` there closes it. Shown while
  the task is off screen, it waits until you open the task. The task's
  panel names the image it last showed: click the name, or
  `M-x roost-show-image`, to bring it back. It comes with
  `roost-agent-offers`, as a third tool, `show_image`, which adds about
  220 tokens to each Claude request, and works on a remote host too. Tasks started before the update don't have it: stop and
  resume one to give it the tool.
- Roost works with the next tmux, which is not yet released. Built from
  tmux's source today, it names no process for a pane whose program has
  ended, so Roost said "Task's tmux ownership changed" when you finished,
  resumed or opened the shell of a task whose agent had exited; and it
  pasted a form feed in a prompt as the two characters `^L`. Nothing to do
  on tmux 3.6 or older, where nothing changes.

## 0.12.0

To upgrade from 0.11:

- Restart Emacs after updating. Keys new in this release, such as `B`, `=`,
  `C` and `v`, live in keymaps Emacs made when it first loaded Roost.
- Agents can offer tasks, and do unless you turn it off: each Claude task
  starts with Roost's two tools, about 560 tokens on each of its requests,
  which Claude Code caches with the rest of its prompt. Set
  `roost-agent-offers` to nil to start agents without them.
- Roost's views are drawn with tints, shapes and hairlines made from your
  theme's colours. Set `roost-decorate` to nil for the words alone.
- Colour now means a task needs you, so line counts are no longer green
  and red. To colour them again, make `roost-diff-added` and
  `roost-diff-removed` inherit `success` and `error`.
- Call or bind `roost-dashboard` rather than `roost-status`, an obsolete
  alias until 1.1. The names 0.9 made obsolete are gone, and
  `M-x roost-doctor` names any your configuration still sets. If you set
  `roost-startup-grace`, `roost-request-timeout`,
  `roost-watch-unfocused-interval` or `roost-note-box-lines` with
  Customize, set it with `setq`: they are plain variables now.
- For GitLab, install `glab` and run `glab auth login` on each host with
  projects there.
- Stop and resume (`K`, then `s`) running Claude tasks, for the sandbox's
  requests to say what they ask, and Pi and OpenCode tasks, for their
  panels to show your latest prompt.
- If a hook refused a squash merge before, `git status` in the primary
  checkout may still show that task's work staged. If
  `git config --get-regexp 'submodule\..*\.url'` there names Roost's state
  directory, run `git config --remove-section submodule.NAME` for it.
- With perspective.el, update tmux-control to 0.8.3 and set
  `tmux-control-window-buffers` to `all` for a task's perspective to list
  every tmux window of its session.
- Nothing else: each host gets the new helper with Roost's next request to
  it, and agents at work carry on.

Changes since 0.11.0:

- `i` on a task whose panel isn't on screen shows the panel from its top.
  It could come up scrolled to its agent's reply, with what is wrong, the
  next step and the changed files out of sight, after its panel had been
  drawn narrower beside its terminal. Nothing to do when upgrading.
- `C-u c` on a conversation drafts a task, as `c` does. Before, it drafted
  a fork of the conversation in another project, which its host refused,
  or which started from that project's work while it said it was a fork.
  A Codex task whose rollout holds a line that is JSON but no entry ends
  its turns as before, where its Stop hook failed and the task read
  running. A conversation reads without asking only in projects whose
  folder names no `[`, `]`, `?` or `\`, which a permission rule takes as
  a pattern for other folders; those ask at each read. A task retired just
  as a conversation starts no longer fails its start. `roost-copy-attach-command`
  says that the terminal you attach sizes the agent's window, in Emacs too,
  while it is attached. Nothing to do when upgrading.
- Roost's views are drawn with more than their text. A status that wants
  you sits on a quiet tint of its colour: in a task panel's title, where it
  is now at the right edge, in the dashboard's counts and rows, and in the
  sidebar's count. What is wrong with a task, the panel's `▲` lines and a
  search's errors, is on a band of its colour across the window. A hairline
  rules off each view's heading and each table's, a panel's changed files
  have their line counts in a column, the keys at a panel's foot look as
  keys do elsewhere and can be clicked, and the rows of the lists have a
  little air between them. A new task's draft shows its fields plainly,
  without a link's underline, with their keys quietly in a column. Every
  colour is made from your theme's, afresh when it changes, and no text
  differs, so a terminal with few colours shows the same words without
  them. `(setq roost-decorate nil)` turns it all off. If you set
  `roost-field` to inherit `link`, the draft's fields are underlined again.
- Review works with Magit 3.3.0, as Debian and Ubuntu package it. A click
  on a changed file in a task's panel failed there, and so did writing a
  note on a diff's line and the commits to review in Magit's status: Roost
  called three of Magit's functions by the names Magit 4 gave them.
- A status light has a shape as well as a colour, in the dashboard, a task
  panel's title and the mode line, where Emacs can draw one: a disc in a
  ring for an agent that can't go on until you answer, a disc for one that
  finished, a triangle for one that failed, most of a ring for one at
  work, a ring of dots for one starting, two bars for one stopped, a tick
  for a task that is merged, a dash for a host out of reach, and a small
  dot for the rest. So grey says which of several things no longer, and
  the colours aren't all that tells a task that needs you from one that
  doesn't. In the sidebar the word of an agent that asks or failed is on a
  tint, as in the dashboard, and the setup check rules off each host and
  puts what to do about a failed check on a band. With `roost-decorate`
  off, or in a terminal, the lights are the dots they were. `make gallery`
  takes `GALLERY_THEME_PATH` for a theme that isn't one of Emacs's own.

- Several attempts at one prompt. `C-c C-x` in the new task draft sets how
  many tasks it makes from the prompt: a number up to 5, each by the
  draft's agent, or agents' names, as `claude codex`, one by each. `C-c C-c`
  creates them at once, the first named as the draft is and the others
  with 2, 3 and so on after that name; the first opens, as one task does.
  `=` on any of them (`roost-compare-attempts`), in the dashboard, the
  sidebar or its panel, lists every file any attempt changed, with a column
  for each attempt: what it did to the file, or `·` where it left it alone.
  `RET` on a file there compares it between two attempts in Ediff, and `m`
  merges an attempt and retires it. The others stay until you finish them,
  as with `x` on each: Roost deletes work only when you discard a task. The
  dashboard and sidebar keep the attempts together, in order, and a task's
  panel says which attempt it is under Details. The attempts of one draft
  are all at one prompt: if you change the draft after a failure or no
  reply and ask again, its host makes nothing from the new words beside an
  attempt it made from the old, and the draft stays, saying which task
  was made from what you sent before; `C-c C-c` then makes every attempt
  from what it says now. Nothing to do when upgrading: a draft makes one
  task unless you ask for more, as its new Attempts line says.
- The sidebar says what a waiting agent asks, dim, under its row, as
  `Asks to run make test`: whether to go there now turns on that, and it
  was only under the mouse. A click on the line opens the task, as one on
  its row does. Nothing to do when upgrading.

- `M-x roost-copy-attach-command`, also on a task's right-click menu,
  copies the shell command that attaches another terminal to a task's
  agent, as `ssh -t dev 'tmux -L main attach -t =roost-…'`: for a phone's
  SSH app or another machine, for any agent.
- The mode line's count has a mark while an agent asks, as `● Roost:2!`,
  and its help says how many ask. An agent that asks, which holds it up,
  was told from one that finished by the dot's colour alone, which some
  can't tell apart. If you match on the count's text, allow for the `!`.
- Roost's scan of Claude Code reads 2.1.322, which keeps its lists of
  notification types and session sources elsewhere, and a live session
  with it passes; its capture replaces none, and `make test` replays it.

- Your phone, through Claude Code's Remote Control. With
  `roost-remote-control` on, each Claude task starts with
  `--remote-control` and `--name`, named for the task, so it shows in the
  Claude app and at claude.ai/code, which notify you when its agent needs
  a decision, and by its name in Claude's own list of sessions. Off by
  default: Remote Control needs a Claude subscription. Options of the
  same names in your own `roost-agent-commands` stand. Tasks you start
  after turning it on have it.

- A working agent says what it is doing. Beside `running`, the dashboard
  shows the tool the agent last started, as `Running make test` or
  `Editing ledger.py`, where a waiting agent's reply goes, and the task
  panel says it under the task's name. It comes from the agent's hooks, so
  an agent that reports no tools says nothing: Claude Code and Codex do,
  Pi and OpenCode don't yet. Tasks started before this update say it once
  their agent starts its next tool.
  Nothing to do when upgrading.
- The task panel is quiet until something is wrong. Beside a terminal it
  keeps bold for the task's name and colour for what wants you, which now
  comes first, under the name, after a `▲`: the worktree on another
  branch, a merge under way or one that would conflict, the worktree gone,
  the last error. The next step follows, then what the task changed, with
  no heading: how much, dim, and the files plainly. The prompts fold to one
  dim line, your latest, and so do the details; `RET` or a click on either
  unfolds it. A row of keys opens the task's other views, `r Magit`,
  `f Files`, `t Shell`, `? More`, where the panel said `? opens the menu`.
  The remaining headings are dim. A panel in a window of its own, 72
  columns or wider, keeps its prompts and details unfolded. Checks with
  nothing to list, as with no pull request, are one dim line under no
  heading, and a worktree on another branch is named once, in the `▲`
  line, with the next step saying only how to put it right. To have bold
  headings back, give `roost-label` the weight you like. The sidebar says
  `on feat`, or `detached`, in the warning's colour beside a task whose
  worktree is on another branch, while its agent isn't at work and no
  louder word is there, so the warning reaches you with the panel closed.
  From [#241](https://github.com/csheaff/roost/issues/241).
- `make gallery` draws the task panel and the dashboard in every task
  state of the sweep's gallery and captures them as pictures, with no
  agent or host, and `make qa` takes screenshots under X, as with Xvfb, as
  it did on macOS only.

- `B` changes the branch a task starts from and merges into
  (`roost-retarget`, "Branch to merge into" in the `h` menu). A task
  started from the wrong branch kept merging into it, even once you had
  rebased its own branch onto the right one. Now `B`, in the dashboard,
  sidebar or task panel, asks for a branch of its project, and from then
  on `m` merges the task there, `u` brings that branch into it, and its
  commits, changes and conflicts count from it. A remote-tracking branch,
  such as `origin/main`, gives the local branch of its name, as for a new
  task, and Roost says so when the two are at different commits. No commit
  moves: rebase the task's branch yourself. A pull request already open
  keeps its base, and Roost names the `gh pr edit --base` that changes it.
  Named a branch that already has its commits, as after you merged it
  there by hand, the task says `merged`. A branch named from another
  Emacs is measured against here too, at the next poll.
  Whichever branch you name, Roost goes by where the task's branch was
  made to tell a task that never committed: one reset to an earlier commit
  of its own still says what is left to merge, and `x` won't retire it
  with that unmerged.
  The panel's Branch line names the key. Nothing to do when upgrading.
- A conversation plans work in your projects. Ask the agent in one to plan
  a piece of work, and each task it would split it into waits, dim, under
  the conversation, naming its project; `RET` or a click opens it as a new
  task draft there, to start as it is or change first. It reads the
  projects this host has run tasks in without asking at each file, and
  changes nothing there without asking. A conversation keeps up to eight
  offers, a task three. With a real Claude Code 2.1.322, a conversation
  asked to plan two changes offered both, each brief saying what the other
  covers, with no permission prompt. Claude asks once whether to trust
  Roost's conversations folder, with the first conversation on a host.
- An agent's offers are on unless you turn them off: `roost-agent-offers`
  is t. Each Claude task starts with Roost's two tools, `propose_task` and
  `list_projects`, and a few sentences on when to use them, which cost
  tokens on each of its requests. To go without, set it to nil; tasks you
  start from then on have none.
- `make test` runs on every core, in about four minutes on four where it
  took eighteen, and `make quick` gives an answer while you work: one case
  in twelve of each sweep, without the suite whose files haven't changed
  since it passed. `make test-serial` runs it as before. Nothing to do
  when upgrading.

- A fork of a task, `C-u c`, goes on with the task's conversation: its
  agent starts from a copy of it, in a worktree with the task's
  uncommitted changes as well as its commits, and the task's own
  conversation goes on as before. Your prompt is the fork's first
  message, after a sentence Roost puts before it, telling the agent it
  works in a new worktree. The draft's Context line says so, and `C-c C-f` there starts a
  new conversation instead, as a fork did before. Claude, Codex, Pi and
  OpenCode can each fork their own conversations; choosing another agent
  in the draft starts a new one. Nothing to do when upgrading.
- A fork's draft closes only for a fork made as its Context line says. With
  `C-c C-f` pressed while the fork was being created, or after no reply
  came and before `C-c C-c` again, the draft closed for a task made the
  other way: one that went on with the task's conversation, and had its
  uncommitted changes, though the draft said a new conversation, or the
  reverse. It now stays, saying what was made, as a draft whose prompt you
  changed does. Nothing to do when upgrading.
- A conversation with an agent needs no project. "New conversation" in the
  sidebar, or `C` in the menu, opens an agent's terminal at once, with
  nothing to write first: you say what you want there. It has no branch to
  merge, and `x` ends it. Its host keeps it, under "Conversations" in the
  sidebar, in a repository of Roost's own in its state directory. `C-u C`
  asks which host. Nothing to do when upgrading.
- An agent can offer a task of its own, for work it comes across outside
  its task. The offer waits, dim, under its
  task in the dashboard and sidebar. A click or `RET` opens it as a new
  task draft, filled in, and the task you create from it shows under the
  one that offered it, while you stay where you were. Right-click it, or
  press `e` or `x` on it, to have that agent do it there or to dismiss it.
  An offer goes with its task, and the question before you merge, retire,
  discard or forget the task names it. One its agent makes while you read
  that question keeps the task, and Roost says so: ask again, and the
  question names it.
  Only Claude Code takes the tool so far, from an MCP server of the
  helper's.
- A Claude task goes on showing `permission` while a subagent in the
  background asks, after the main agent's turn has ended beside it. The
  turn's end made the task read `background`, with the subagent's prompt
  still on screen and no notification, and let a prompt from Roost through
  to its menu. Now it stands until that subagent goes on or ends, or you
  send a prompt; a turn that leaves nothing in the background ends it too.
  And a tool that fails once you approve it shows `running` at once, where
  it showed `permission` until the agent's next step. With
  `roost-program-status` on, such a turn's end still reads `background`.
- Nor does the turn's end hide a subagent's request when the main agent
  asked something too. With both on screen, and the main agent's answered,
  its turn's end made the task read `background` or `ready` as before.
  Several requests at once now stand past the main agent's turn if one of
  them is a subagent's, a teammate's or a background agent's, until a turn
  ends with nothing left in the background or you send a prompt. Found by
  a new model of who asks, `SubagentAsks.tla`.
- A Codex task shows `permission` at "Implement this plan?", the menu Codex
  opens when a turn in Plan mode ends with a plan. It read `ready`, so a
  prompt sent from Roost, as with a quoted region, was dropped by the menu,
  and the Enter after it implemented the plan. Now its request reads "Asks
  whether to implement its plan", its latest reply is the plan, and `e`
  asks before sending. Codex says nothing when you close the menu with Esc
  or "No, stay in Plan mode", so the task shows `permission` until your
  next prompt, which `e` sends once you say so; retiring and merging go
  ahead meanwhile. From Codex's source, and not yet from a live run in
  Plan mode.
  Nothing to do when upgrading.
- A narrow sidebar keeps each task's name and still says its status. Where
  the status word would leave the name under a dozen columns, a mark in
  the word's colour stands for it at the row's end: `?` asks you, `!` went
  wrong, `●` is your turn, `◌` is working. Before, a word that needed you
  cut the name down to a few letters, and `running`, `starting` and
  `stopped` went unsaid. A row's help, under the mouse, now says its status
  in full. At the default width nothing changes. Nothing to do when
  upgrading.
- In the task panel, a pull request's URL is drawn as a link and opens it,
  as its number already did. Nothing to do when upgrading.
- A Claude task whose turn ends on an API error, or with work left in the
  background, says so even when its status reports lag behind its hooks. With
  `roost-program-status` on, a report that the agent was working, still
  waiting to be recorded as the turn ended, made the task read `ready`: the
  error was dropped, and an agent with background work notified you as if it
  were done. Nothing to do when upgrading.
- A task that reads "merged" no longer keeps saying so over commits the
  merge lacks. When measuring its new commits failed twice in a row, as with
  a list slower than Emacs waits, Roost stopped asking until something else
  changed or you pressed `g`. Now it asks again now and then, from every two
  minutes to every sixteen, until a measurement comes back, and polls go on
  between. Nothing to do when upgrading.
- One C-c C-c in a new task draft makes one task. With a question left open
  in the minibuffer, a poll that found a task from an earlier request could
  land after the C-c C-c that quit it, and the draft then forgot its own
  request was out: it said C-c C-c makes another task, and that made a
  second. And a draft changed back to what it first said, after a request
  with the same ID asked for something else, no longer closes for the task
  made from that something else; it stays, saying what was made. Its note
  now says "from what you sent before". Nothing to do when upgrading.
- A task you finished no longer comes back for a moment. C-g as `g` started
  left its list running, and its reply, read before you retired a task, could
  bring the task back until the next poll; now C-g stops it. And the reply to
  creating a task, coming after a poll had shown the task and you had
  finished it, brought it back and opened it. Nothing to do when upgrading.
- Retiring or discarding a task no longer deletes what was done in its agent's
  own worktree after its agent stopped. A commit or a file made there by the
  teardown command, another session or a process the agent left running was
  gone, its branch deleted, and the reply said nothing was left behind. Now that
  worktree and its branch stay, and the reply names them, as it does one Git
  couldn't remove; so does a worktree made at that path as Roost removed it.
  Nothing to do when upgrading.
- Retiring a task no longer deletes commits that only the branch of a worktree
  its agent made still had. `x` took that branch for one that keeps them, then
  removed it with the task: for a fork that never committed, once the task it
  was made from had gone, and for a task you had told with `B` to merge into
  that branch. Roost said nothing would be lost, and the commits were on no
  branch. Now it says the task has unmerged commits, as it does without that
  worktree, and offers to discard it. And a task can't be finished in the
  moment a fork of it reads where its work stands, which would have left the
  fork with half of it: Roost says it is busy. Nothing to do when upgrading.
- A fork and the task it was made from no longer both go with the commits
  only they have. Each loses nothing while the other's branch stays, so `x`
  on each said nothing would be lost; finished at the same moment, as the
  second while the first's teardown command ran, both branches went and the
  commits with them. Now the second is told of the commits, or refused, until
  the first is gone. Nothing to do when upgrading.
- A merge, update or discard that outlasts Emacs's wait on this machine goes on
  to its end, as it does over SSH. Emacs killed it, with Git and its hooks: with
  a `pre-commit` hook over a minute, a squash merge left the task's work staged
  in your checkout every time, while Roost said it might still finish, and `m`
  then refused. What only looks, such as a poll, still goes when its time is up.
  Nothing to do when upgrading.
- While Git merges or updates a task, its hooks hold up nothing else. Every
  agent on the host waited at its next event, and every poll, until they
  ended, and a Pi, Codex or OpenCode agent's event lost after three seconds
  left its task reading `running` until your next prompt. Commands on that
  task say a merge is under way, and a second merge in that repository says
  which one is, at once. Nothing to do when upgrading.
- Nothing a push or a checkout leaves running keeps a task from finishing. A
  hook's daemon, or Git's credential cache from your first push, held the
  task's lock: merging, retiring, discarding and forgetting all said Roost was
  busy, for as long as it ran, and asking again for a task cut short never
  returned. Nothing to do when upgrading.
- A merge or `u` stopped partway, as by a reboot, says so and how to undo it,
  when you merge, update, open a pull request, or for `u` resume its agent or
  send it a prompt. It said files were uncommitted,
  and `u` said to commit them, which would have committed half a merge as your
  work. Nothing to do when upgrading.
- A tmux server that doesn't answer, as one stopped, no longer stops its host:
  after two seconds its tasks keep the status they last had, and commands say
  tmux didn't answer, but for forgetting a task, which goes on.
  The host's polls and hooks waited for it, for as long as it was stopped.
- A dialog as a task resumes says what it asks. It showed what the agent
  had asked before you stopped it. Nothing to do when upgrading.
- `/clear` no longer reads as `interrupted` with `roost-program-status` on.
  Nothing to do when upgrading.
- A Pi or OpenCode agent you quit as it reports something reads `exited`.
  The report could land after its end, and the task then read `crashed`.
  Nothing to do when upgrading.
- A question from an MCP server, as a form or a link to open, shows as
  `permission`. A Claude task read `running`, with nothing to tell you it
  waited. Nothing to do when upgrading.
- A task whose tmux server or host went reads `crashed`, as
  the manual says, whether or not `roost-program-status` is on, and `s`
  offers to resume the others that crashed with it. Claude's own last word as
  it was killed made it read `exited`. Nothing to do when upgrading.
- A Claude or Codex agent that asks goes on showing `permission` while
  a subagent's tools, or tools it called together with the one it asks about,
  run beside it. They made it read `running`, with no notification, and let a
  prompt through to its menu. Nothing to do when upgrading.
- A pane you move with tmux, as with `break-pane`, stays the task's. The task
  read as `crashed`, `s` started a second agent beside the first, and `K`
  said it had stopped while it ran on. Nothing to do when upgrading.
- `K`, `s` and forgetting a task leave a pane of your own beside its agent.
  It went with the agent's window. Nothing to do when upgrading.
- A prompt for a task whose pane you started something else in, as with
  `respawn-pane`, is refused, and the task reads as `crashed` if its agent
  was at work. The prompt ran as a command in that shell. A task started
  before upgrading is covered once you resume it.
- A Claude task stopped before anything was said in it starts again on `s`.
  Claude had no conversation to go back to, so `s` failed, each time.
- Merging, retiring or discarding a task deletes nothing that isn't the
  task's. With a folder in the primary checkout's `.claude/worktrees` that
  had lost its link to Git, as when removing it stopped partway, it deleted
  the primary checkout's branch and said all was well: `git log` then said
  there were no commits yet. It also deleted a branch of yours the agent had
  switched to in its own worktree, and removed a worktree the agent had only
  gone to. Now only a worktree the task's agent made goes, with the branch
  Claude made for it, and Roost says what it left in place. Those of a task
  started before this update still show and still keep it from retiring
  while they hold work, but stay once it finishes, as Roost can't tell its
  agent made them: remove them with `git worktree remove` if you don't want
  them.
- Discarding a task whose repository is gone says it went. It deleted the
  task's worktree, then said the repository wasn't one, and the task stayed
  until you asked again. Nothing to do when upgrading.
- A pull request that branch rules block, or that needs updating, no longer
  says `to merge` on GitHub, and the task panel says that is what it waits
  for. Roost asked only whether it conflicts. Nothing to do when upgrading.
- After `P` pushes, the task panel no longer says it has commits to push. It
  did until Roost next asked GitHub or GitLab, up to two minutes. Nothing to do
  when upgrading.
- `P` drafts another pull request after one closed, or for commits made after
  one merged. It opened the old one in your browser, though the next step said
  it opens a pull request. Nothing to do when upgrading.
- A pull request draft whose task has one by the time you create yours, as its
  agent opened, stays open with your text, and says it pushed to that one. It
  closed, saying it had opened one, and your text was lost. So does one you go
  on writing in as it sends, which says it opened the pull request before you
  changed it. Nothing to do when upgrading.
- A pull request its agent opened after `git pull --rebase`, or of work that
  came to the task's branch as a fast-forward, as from a worktree of its own,
  shows in Roost, with its checks, and `merged` once it is. Roost took those
  commits for ones an update brought in, until a later commit. Nothing to do
  when upgrading.
- A pull request merged with a commit made on GitHub or GitLab, as by the
  Update branch button or an applied suggestion, says `merged`, and `x`
  retires it. It read as merged but for commits since, and `m` merged the
  older commits into your local `main`, apart from `origin/main`. An open one
  with such a commit says `to merge`, `ci failed` and `comments` again, which
  it left unsaid until you pressed `P`. Roost fetches that commit, with Git
  2.29 or newer on the host, once for each head, using the Git credentials
  there. A merge request GitLab rebases as it merges has no such commit and
  reads as before. Nothing to do when upgrading.
- A review note you take out of a prompt draft, or change there, stays once
  the draft is sent, as the agent didn't read it as it is. It was cleared. So
  does one you edit in the note box as the draft goes, which lost your edit.
  Nothing to do when upgrading.
- A task you resume leaves what you open from a question meanwhile, as a file
  with `C-x C-f`. Its terminal took the window. Nothing to do when upgrading.
- A task that stops while its open waits for a question doesn't open. Roost
  connected all the same, which left an empty tmux session named for it, with
  a shell in it, that no Roost command closes. Now it asks the task's host
  again once you answer, and says so if the agent has gone. Nothing to do when
  upgrading; a session like that left earlier goes when you end tmux on that
  host.
- Two Emacs agree on what of a stopped task waits on you. Each undid the
  other's turn at every poll, writing its record and a line of history, and
  `roost-workload` flickered. Nothing to do when upgrading.
- A task whose worktree went no longer waits on the conflicts last measured.
  Nothing to do when upgrading.
- GitHub's review query failing for a moment no longer takes a pull
  request's word away. It went until Roost next asked, and came back as
  news. Nothing to do when upgrading.
- A task held at a startup prompt, such as folder trust, notifies you, once,
  as it first reads so. It was the only waiting word that didn't, and it
  holds its agent up. Nothing to do when upgrading.
- Conflicts or a pull request that waited on you before Emacs started no
  longer notify as it starts, when you watch from your configuration, nor a
  pull request after an outage. A first list says nothing of them, which
  read as nothing waiting. Nothing to do when upgrading.
- A change a poll saw is measured, however the list measuring it ended. If
  that list failed, or a reply from another action made it stale, or the
  change came with a list measuring another task, the row kept its diff,
  uncommitted files, conflicts and latest reply from before, until `g` or
  its panel. An agent that has finished sends nothing more to end that.
  Nothing to do when upgrading.
- A draft whose reply was lost does what it says when you ask again. Asked
  again with its prompt changed, a new task's draft said it created the task,
  closed, and opened the one made from what you sent first. Now it stays, as
  you left it, and says what was made from what. So does a draft you go on
  writing in as it sends, or after no reply, once a poll finds its task; a
  prompt draft keeps what you wrote since it sent. Nothing to do when
  upgrading.
- A prompt or note asked for again goes once. The first may have reached the
  agent with its reply lost, or still be waiting on its host, and it did the
  work twice. Nothing to do when upgrading.
- A prompt draft asks, and names its task, as the task is now. It went by
  how the task was when you opened it, so it didn't ask once the agent had
  asked for permission, and asking again was refused each time. Nothing to do
  when upgrading.
- Undo in the new task draft undoes what you last did. Once the fields above
  the prompt had changed length, as the name does while you write, it changed
  other text, and a prompt you cut didn't come back. Nothing to do when
  upgrading.
- A task made or a prompt sent closes its draft though its Org entry can't
  take the link, or your notes can't be saved. The draft stayed busy, and the
  task didn't open. Nothing to do when upgrading.
- A click on another project in the sidebar takes a written draft there, or,
  if it quotes files of the project it is in, forks a task there or starts
  from an issue there, stays and says so. It stayed, and said nothing. Nothing
  to do when upgrading.
- Two Emacs on one machine keep each other's review notes, hosts and
  projects. What you wrote or used in one went when the other next saved,
  and a note you had sent, or a host you had forgotten, came back. Each now
  takes up what the file holds as it writes. Nothing to do when upgrading.
- A connection that drops while Roost installs its helper on a host changes
  nothing there. What had arrived replaced the helper, which agents' hooks
  call, so their statuses stopped moving, and the host could read offline
  until you restarted Emacs. Each Emacs now leaves a helper of the right
  size as it is, and installs again one that isn't whole. Nothing to do when
  upgrading.
- A host goes on being asked after a refresh that couldn't start, as with
  `C-g` just then, or a poll as Git replaced Roost's helper file. Its rows
  stopped changing, with no error, until you restarted Emacs. Nothing to do
  when upgrading.
- Discarding or merging a task checks again what its question told you, as
  an agent goes on working while you read. A file written before you
  answered went with the task, though Roost had said nothing would be lost
  and asked for no name, and a merge took commits made since it asked. Now
  a task that holds more than you were told isn't discarded, a branch that
  moved isn't merged, and its agent runs on. Roost says so, and to look at
  the task again. A discard then says what is there, with the name to type
  if that is work to lose, and each file in a new folder counts, not the
  folder. Nothing to do when upgrading.
- A draft started from a Jira work item has its text when your site keeps
  that in a rich-text custom field. The prompt had only its summary and
  link, as Roost read the description alone. Now, as you pick one with
  `C-c C-t`, Roost makes one more call to twg and takes the description
  and each rich-text field. If that call fails, a message says so and the
  prompt has what the list gave. Nothing to do when upgrading.
- Discarding removes a task's worktree that Git stopped partway through
  making, as in a reboot, with its link to the repository empty or leading
  nowhere. Git refused, each time. Nothing to do when upgrading.
- A listing that misses a live agent's pane, then finds it again, leaves
  a task you had seen as seen. It read as finished since you looked, and
  waited on you. Nothing to do when upgrading.
- A task's creation stopped by a reboot just as Git began its worktree
  leaves nothing behind. It stayed as a failed task that couldn't be
  retired or discarded, and forgetting it left a folder Git still listed.
  To clear one left earlier, forget the task and run `git worktree prune`
  in the project once you delete the folder Roost names.
- A damaged `.repository` file beside a project's worktrees no longer stops
  starting tasks in that project or searching on that host. It is written
  anew with the next task. Nothing to do when upgrading.
- Merging or retiring a task whose repository is gone, or whose worktree
  Git can no longer read, says so and offers to bring it back or forget
  the task. Roost said the worktree was on a detached HEAD, and to check out
  the task's branch there, which can't be done. Nothing to do when upgrading.
- With `core.fsmonitor` set to `true`, Git's monitor no longer starts while
  Roost holds a lock it hands on to Git. It went on holding that lock for as
  long as it ran, which is until you stop it: merging, retiring or
  discarding a task said Roost was busy, or a task whose creation was cut
  short never left, and asking for it again never returned. Nothing to do
  when upgrading; a task stuck this way today is freed by
  `git fsmonitor--daemon stop` in its worktree.
- A task's tmux window closes if the request that made it stopped before
  saying so. It stayed, with nothing running in it, in a session no Roost
  command would then close. Nothing to do when upgrading; a window like
  that left earlier goes when you end tmux on that host.
- A host whose locale isn't UTF-8 or C, such as `en_US.US-ASCII` or
  `ja_JP.eucJP`, takes task names and prompts in any script. The helper
  stopped on them with a Python traceback, and hooks lost what the agent
  reported. And a message from Git naming a file that isn't UTF-8 reaches
  you, rather than ending the reply. Nothing to do when upgrading.
- With the disk of a host full, its tasks stay listed, and each opens.
  Roost refused to list any of them once one had news to save. Nothing to
  do when upgrading.
- A task's record that is damaged, as valid JSON that isn't a record or a
  field of the wrong type, no longer stops the host listing every other
  task. It is left out, as an unreadable record always was, and acting on
  it from a list shown before says the record is damaged and where it is.
  Nothing to do when upgrading.
- A merge, retirement or discard stopped while Git deleted the task's
  worktree finishes when you ask again. Roost said files were uncommitted,
  and to commit them, which would have committed the deletion of the task's
  work; or, once Git had deleted the worktree's link to the repository,
  that the worktree was on a detached HEAD, and even discarding failed.
  Roost now puts back what Git deleted and carries on. Nothing to do when
  upgrading.
- A merge or update whose connection dropped while Git ran it goes on to
  its end. Git stopped as it reported to the helper that had gone: a merge
  stayed marked as under way in the primary checkout, though committed,
  and an update that conflicted left the file with its markers and no
  merge under way, so that `u` said to commit it. If a merge in the primary
  checkout is left under way, as by a reboot, `m` now says to finish it with
  `git commit` or undo it with `git merge --abort`. Nothing to do when
  upgrading.
- A merge whose connection dropped just after it deleted the task's branch
  finishes when you press `m` again. Roost said there was nothing to merge,
  and the task stayed until you retired it. Nothing to do when upgrading.
- On a host with `LC_ALL` set to `C` or `POSIX`, tasks work as anywhere else.
  tmux wrote its answers differently there, so Roost could not start a
  task, showed every running agent as `crashed`, and let you resume one
  beside itself or forget it while it ran. Nothing to do when upgrading; a
  running agent shown as `crashed` shows as it is at the next refresh.
- A draft or task panel that closes as a host replies leaves you where you
  are. On Emacs 30 it took you to the window it was in, from wherever you
  had gone, out of the minibuffer too, where your next keys went elsewhere;
  and a question asked from a buffer that closed ended in `Selecting
  deleted buffer`. They now close once the minibuffer is done. Nothing to
  do when upgrading.
- Unloading Roost drops the requests under way: a reply that came after
  it ended in `error in process sentinel` and left its buffers behind.
  Nothing to do when upgrading.
- `g` in the setup check shows what its latest run found: a slower reply
  to the run before, such as the timeout of a host you have since brought
  back, no longer takes its place. Nothing to do when upgrading.
- A poll that fails after you forgot its host says nothing of it, and
  leaves no error for the host's next use. Nothing to do when upgrading.
- A draft whose task can't be made says why once, in the echo area and its
  header line, not twice in `*Messages*`. Nothing to do when upgrading.
- Answering a question of a task's draft once its task has been made says
  the draft has closed, rather than `Wrong type argument`: the name, agent,
  project, starting ref or issue you were choosing while it was made.
  Nothing to do when upgrading.
- A task you create opens only if you are still where you asked for it.
  Making one can take minutes, and its terminal then took the window you
  had gone to, with the keys you were typing. The echo area says it was
  made, it shows in the sidebar and dashboard, and `RET` there opens it.
  Nothing to do when upgrading.
- A task you resume, or a shell you open, shows once its host replies only
  if you are still where you asked for it. An agent can take seconds to
  start, and its terminal then took the window you had gone to, with the
  keys you were typing. It starts all the same, and `RET` opens it.
  Nothing to do when upgrading.
- What Roost asks once a host replies waits until you are out of the
  minibuffer, and goes no further if the task went meanwhile: whether to
  have the agent resolve what `u` left, or to discard what `x` refused to
  retire. It landed in the question you were typing in, where the next
  `y` or `n` answered it. Nothing to do when upgrading.
- A task that went stays gone when a reply about it comes late. A reply
  read before the task was retired, or before you forgot its host, used
  to list it again, for good in the case of a forgotten host, and could
  open its terminal or Magit. Roost now says it didn't open it, as it is
  no longer listed. Nothing to do when upgrading.
- A review note on a line of a file that isn't UTF-8 is saved, and keeps
  the line as Magit shows it, with `\351` for a byte. Saving it failed
  with `Wrong type argument: json-value-p`, and so did saving every note
  after it, for any task, which a restart then lost. A prompt or pull
  request holding such a byte is refused in words, like a control
  character: Roost says which and on what line, and sends nothing.
  Nothing to do when upgrading.
- A task or pull request draft stopped before anything reached its host,
  as when you quit the question about a project's setup command, can be
  created again. It said "Already creating" until you killed it. Nothing
  to do when upgrading.
- What a repository's post-merge or post-commit hook leaves running in the
  background no longer holds up `m` or `u`, which waited for as long as
  that ran, or until Emacs stopped waiting. Nothing to do when upgrading.
- What a repository's post-checkout hook leaves running in the background
  no longer holds up a new task. Roost waited for as long as that ran, up
  to the eleven minutes a draft waits, and then a second try waited on it
  too. Nothing to do when upgrading.
- Roost refuses to create a task whose prompt holds a NUL character, and
  says on which line. It made the task, whose agent could never start: it
  failed with no reason given, and a Python traceback in its terminal.
  Nothing to do when upgrading.
- A task's terminal on screen reconnects when Roost refuses to resume the
  task, as while the agent runs where you started it by hand. It stayed
  disconnected, though Roost had just said to exit that agent there.
  Nothing to do when upgrading.
- Discarding removes a task's worktree that has lost its `.git` file, as
  after a teardown command or an agent emptied it, and counts its files
  among what it asks you about. Git refused, each time, and only
  forgetting the task was left, which keeps the folder and the branch.
  Where Git keeps work beside it, as its submodules' repositories, Roost
  says so and how to restore the link. A task folder replaced with a link
  is refused, for every action that would act through it. Nothing to do
  when upgrading.
- A teardown command may remove the task's worktree itself. Merging or
  retiring then said the worktree had files left in it, of a worktree that
  was gone, and discarding failed if Git no longer knew it; each worked
  the second time. Nothing to do when upgrading.
- A project in a folder whose name ends in a space or, with Git 2.36 or
  newer, holds a newline starts its tasks there. One ending in a space
  couldn't start a task, and one with a newline in its name started it
  in the folder named by what came before the newline, if that was a
  repository, and merged it there. Nothing to do when upgrading.
- A new task reads a relative URL in `.gitmodules`, such as `../lib.git`,
  as the primary checkout would: from the remote its branch tracks, or,
  with none, from the primary checkout's folder. With no `origin`, a task
  read it from its worktree, so the submodule couldn't be fetched, and
  what it made of it went in the config the primary checkout shares. To
  upgrade, if `git config --get-regexp 'submodule\..*\.url'` names Roost's
  state directory, run `git config --remove-section submodule.NAME` for
  that one in the primary checkout; `s` then tries again. A task that
  failed after another left that URL leaves the submodule out on `s`:
  start it afresh.
- A task started while another fetches its first submodule checks out all
  of them, where the repository has initialized none. It left out the
  rest without a word, having taken the other's first for your choice.
  Nothing to do when upgrading: `git submodule update --init` in a task
  it happened to fetches what's missing.
- A task stopped because a submodule couldn't be fetched retires. Git
  refused, saying "working trees containing submodules cannot be moved
  or removed", of the empty folder the failed clone left. Nothing to do
  when upgrading.
- A click on the empty part of the sidebar, below its rows, does nothing.
  It said "No project here", or that a task was no longer listed.
  Nothing to do when upgrading.
- "Forget" is dimmed in the menu of the sidebar's "Other directory…",
  which is no project to forget; it said "No project here". Nothing to do
  when upgrading.
- Roost reads a damaged file of projects, hosts or notes that holds a
  number or `true` as an empty one, as it does others. The first command
  to read it failed with "Wrong type argument". Nothing to do when
  upgrading.
- `roost-sidebar-recent-projects` set to `nil` lists no projects, as 0
  does. The sidebar stopped drawing, and with it each redraw of Roost's
  views. Nothing to do when upgrading.
- The diff of a file a task moved shows the move and what changed. It
  showed every line as new, beside the `+0 −0` the task panel gave a
  plain move. Nothing to do when upgrading.
- A changed file under a folder named `~` in a task's worktree opens from
  there. A click on it in the task panel, a pull request's thread, or
  Magit's whole-file diff took the `~` for your home, and opened your own
  file of that name. Nothing to do when upgrading.
- The task panel lists no changed files for a task whose worktree is
  gone, as no diff can show them. A click on one, or on a pull request's
  thread on a whole file there, failed with "Setting current directory";
  the thread now says the worktree is gone. Nothing to do when upgrading.
- A percent sign in a draft's header line, or a review note's, shows as
  it is. In a task's name, an error or a file name, Emacs took it for a
  format: `50%-off` filled the line with dashes over the buttons, and
  `100% full` lost the sign. Nothing to do when upgrading.
- A task panel that had taken the place of its own task's terminal, as
  `i` does from the window beside it, gives the terminal back when it
  docks. The terminal went from the frame instead. Nothing to do when
  upgrading.
- Retiring a task whose pull request merged leaves its branch on the
  remote while another pull request from it is open, into another branch.
  Deleting the branch closed that one. Nothing to do when upgrading.
- `P` opens a pull request of the task's own when the only open one from
  a branch of that name is on someone else's fork. It used to take that
  one for the task's, and show its checks and review from then on. For a
  task that did, open yours on the forge, and Roost goes over to it.
- A GitLab merge request caught while GitLab merges it stays open until
  Roost next asks, rather than reading closed. Nothing to do when
  upgrading.
- A GitLab merge request that GitLab holds for a reason Roost doesn't
  show, such as one it must rebase, or one blocked by another, no longer
  reads `to merge`. Nothing to do when upgrading.
- A GitLab pipeline that lists no jobs, as one GitLab refused for its
  configuration or another CI reports to, counts as one check with the
  pipeline's status. Its merge request read `to merge` however the
  pipeline went. Nothing to do when upgrading.
- An answer from `glab` or `gh` that Roost can't read leaves that task
  without news of its pull request. It used to fail the whole listing, so
  every task on the host read `offline`. Nothing to do when upgrading.
- Retiring a task whose pull request merged deletes its branch on the
  remote only while that branch is still at the commit that merged. One
  with commits pushed since, from another clone or on the forge, stays,
  where before they went with it. Nothing to do when upgrading.
- Roost refuses to send a prompt holding a control character, other than
  a line or page break or a tab, as the agent's terminal would take it as
  a key. It says which and on what line, and sends nothing. A draft stays
  as you wrote it, so you can delete the character, as the `^[` of colours
  in a quoted log, and send again. A review note quoting such a line goes
  the same way: `e` puts it in a draft. Nothing to do when upgrading.
- With perspectives or tabs, the sidebar shows only in a task's
  workspace, or in one of your own while it shows a task's terminal.
  perspective.el's `main`, with a shell of your own in it, no longer
  looks like a task. Without workspaces, every frame keeps it. Its
  buffer is now hidden, ` *roost sidebar*`: a rule of yours naming it
  needs the new name.
- A task panel that `i` showed beside a terminal closes when its task
  opens there and the panel docks at the right, rather than showing
  twice. The window goes back to what it showed before, or closes if `i`
  made it. Nothing to do when upgrading.
- Each key the task panel names can be clicked, with the words that go
  with it: a click on "m merges it" does what `m` does. The prompt draft
  has Send, Attach and Cancel buttons in its header line, and the pull
  request draft Create, Create draft and Cancel, beside their keys.
  Nothing to do when upgrading.
- The sidebar keeps the projects you used last on each host, three by
  default, below the tasks under "Start a task in", once their tasks are
  gone, and a click on one drafts a task there. "Other directory…", last,
  asks for a host and then a folder, in the system's folder dialog for a
  local one. `X` on a project stops listing it. The draft's header line has
  Create and Cancel buttons beside `C-c C-c` and `C-c C-k`. To list none,
  set `roost-sidebar-recent-projects` to 0.
- Roost shows a GitLab merge request as it shows a GitHub pull request:
  numbered `!12`, with its pipeline's jobs as its checks and its
  unresolved threads, and a task whose merge request waits on you says
  `to merge`, `ci failed`, `comments` or `conflicts`. `P` opens one,
  retiring a task whose merge request GitLab squashed works, and `C-c C-t`
  lists the project's open GitLab issues. Roost asks GitLab, with `glab`,
  when the host of the project's `origin` says so by name, as gitlab.com
  does; for a server whose name doesn't, run `git config roost.forge
  gitlab` in the project. `P` asks before it pushes, so on a forge that
  is neither, it says so and pushes nothing, rather than pushing and then
  failing. To upgrade, install `glab` and run `glab auth login` on each
  host with projects on GitLab; nothing to do for GitHub.
- A task whose worktree is on another branch that is pushed, as when its
  agent made one to follow a team's naming and opened a pull request from
  it, shows that pull request while the worktree stays there: in the task
  panel, headed with the branch's name, with its checks and review
  threads, in the dashboard, and in the task's status, `to merge`, `ci
  failed`, `comments` or `conflicts`, which notifies as the task's own
  pull request would. Roost showed none, as it looked only for pull
  requests from the task's own branch. `m`, `P`, `u` and retiring still
  act on the task's branch: once that pull request merged, the panel says
  so and that `x` discards the task, keeping the branch. Nothing to do
  when upgrading.
- Creating a task waits up to eleven minutes for its worktree, rather than
  a minute, as a repository with gigabytes of Git LFS files takes that
  long to check out. With no reply by then, the draft says so and opens
  the task once its host lists it, and `C-c C-c` asks again for the same
  task rather than starting a second one with the same name. A creation
  cut short no longer leaves a worktree and branch that no task records:
  the next poll removes them. Nothing to do when upgrading.
- A new task checks out its submodules, nested ones too, at the commits
  its branch records, in its terminal before the setup command, with Git
  2.24.1 or newer:
  `git worktree add` left their folders empty. It checks out the ones the
  primary checkout has initialized, or all of them where it has
  initialized none, and never one whose `submodule.NAME.active` is false.
  If one can't be fetched, the task stops before its agent starts and says
  which; `s` tries again. Nothing to do when upgrading: a setup command
  that ran `git submodule update --init --recursive` for this can go, and
  finds nothing left to do if it stays.
- In a new task's draft, "Other directory…" on `C-c C-p` is second, under
  the project used last, rather than last, where a long list put it off
  screen. It asks for a host, of those Roost knows or another from
  `~/.ssh/config`, unless only one is known, and then for a folder there,
  starting above the project used last on that host, or at its home: no
  TRAMP prefix to type. Paths in your home show with `~` when your home
  isn't named after your login. A path on a host named without its user,
  as `dev` rather than `me@dev`, shows in full, as its home isn't known;
  Roost took it to be named after your local login. Nothing to do when
  upgrading.
- A file's diff, opened from the task panel, has a buffer of its own, as
  Magit's diff of the file you visit has: another file's diff shows in its
  window and leaves it open behind, and opening it again goes back to it.
  One diff buffer took each file in turn. Nothing to do when upgrading;
  with `magit-diff-buffer-file-locked` set to nil, one buffer still takes
  each.
- `C-c C-t` in a new task draft lists your open Jira work items beside
  the project's GitHub issues, when twg, Atlassian's Teamwork Graph CLI,
  is installed and signed in on this machine. One's summary and
  description become the prompt, and the task's branch starts with its
  key, by which Jira's GitHub or Bitbucket integration links the branch
  and its pull request. `roost-jira-query` picks which work items to list.
  Nothing to do when upgrading; without twg, nothing changes.
- When an agent exits, its pane says below its last output to resume the
  task to go back to its conversation, for as long as the pane is shown.
  The echo area said so once, and the pane showed only tmux's "Pane is
  dead". `s` refuses while the agent runs in the task's shell or another
  window of its tmux session, as when you started it again from a shell
  there: Roost can't follow that one, and resuming started a second agent
  on the same conversation. Exit it there, then press `s`. Nothing to do
  when upgrading.
- With Git's `rerere.autoUpdate`, `u` leaves a merge whose conflicts Git
  resolved as you resolved them before under way in the task's worktree,
  and offers to have its agent check them and commit it. It said
  "Updating from main failed: Staged 'f' using previous resolution" and
  aborted the merge. `m` says such a task conflicts, as it does without
  rerere; it said a commit hook had refused the merge, or, squashing,
  "Merge failed". Nothing to do when upgrading.
- Opening a task from a split terminal, as with a shell beside its agent,
  opens it with vertico or another completion that shows in the
  minibuffer. As the minibuffer closed, tmux-control tiled the terminal
  again, a window then showed the other pane, and Roost said "didn't
  open …, as you went to another window or buffer while its host
  replied". Another pane of the same terminal counts as where you were.
  Nothing to do when upgrading.
- With `global-tab-line-mode`, the box you write a review note in has no
  tab line. It had one, taking a line of the box, with a tab for the
  Magit buffer below that a click would put in the box's place. Nothing
  to do when upgrading.
- With `merge.ff` set in your Git config, `m` squashes a task's work into
  one commit, as it does by default, and `u` brings a task up to date.
  With `false`, squashing into the branch the primary checkout has out
  failed, saying "options '--squash' and '--no-ff.' cannot be used
  together"; with `only`, squashing and `u` both failed once the task and
  that branch had each moved on. Your setting still holds for your own
  merges. Nothing to do when upgrading.
- With `log.showSignature` on in your Git config, a squash merge's commit
  message and the pull request `P` drafts hold only the task's commit
  messages. Before each signed commit's, they held what Git said of its
  signature, such as `Good "git" signature for you@example.com`, which
  became the squashed commit's subject. Nothing to do when upgrading.
- A file in conflict whose name isn't ASCII, such as `été.txt`, is named
  as it is in the task panel, in what a merge that conflicts says, and in
  the prompt `u` offers to send its agent, not as Git quotes it,
  `"\303\251t\303\251.txt"`. Nothing to do when upgrading.
- With `status.showUntrackedFiles` set to `no` in your Git config, the
  task panel counts files not yet tracked in a task's worktree as
  uncommitted, as retiring the task does; it said there was nothing to
  commit, and `m` then asked to merge. A task whose start fails keeps
  its worktree when the project's hooks left files there, as it does
  without that setting. Nothing to do when upgrading.
- With the task panel on, an agent starts at the width its terminal
  will have beside the panel. Started from a draft, which has no panel
  beside it, it started that much wider, drew its first screen for that
  width, and tmux wrapped those lines again once the panel docked.
  Nothing to do when upgrading.
- In Emacs in a terminal, a review note no longer ends in a `$`, Emacs's
  sign that a line runs past the window, and a new task's draft says a
  click changes a field only with the mouse on (`xterm-mouse-mode`).
  Nothing to do when upgrading.
- With a tab or perspective per task, the sidebar keeps marking your
  task while you write a review note. The box you write it in is a frame
  of its own, with no task's tab or perspective, so the sidebar marked
  none, and kept marking none after you went back to the terminal until
  something redrew it. Nothing to do when upgrading.
- On a host whose `python3` is older than 3.9, as on Ubuntu 20.04, Roost
  says "Roost needs Python 3.9 or newer as python3 on this host, which
  has 3.8.10" and starts nothing. It ran until it met what that Python
  lacks, and said only that, as "AttributeError: 'PosixPath' object has
  no attribute 'is_relative_to'". Nothing to do when upgrading.
- With Claude Code's sandbox on, a task whose sandboxed command needs a
  new network host says so in its panel and notification, "A sandboxed
  command needs network access", and one that asks to run a command
  outside the sandbox says that too: "Asks to run outside the sandbox:
  make test". The first showed `permission` with nothing to say what
  for, and the second read as any other command. Upgrading: stop and
  resume running Claude tasks (`K`, then `s`) for them to say so.
- With perspective.el, a task's perspective lists every tmux window of its
  session from when you open the task, such as a shell you opened there,
  when `tmux-control-window-buffers` is `all`. A window you hadn't visited
  was in no perspective's buffer list. This needs tmux-control 0.8.3: when
  upgrading, update it and set the option to get this.
- With perspective.el, retiring, merging, discarding or forgetting a task
  no longer kills the buffers you opened only in its perspective, such as
  the files you visited there, nor asks whether to kill one with unsaved
  changes. They stay, outside any perspective: visiting one of those
  files again finds its buffer, unsaved changes and all. Its scratch
  buffer still goes, unless you wrote in it. Roost set an option of
  persp-mode.el, a different package, which perspective.el doesn't read.
  Nothing to do when upgrading.
- With perspective.el, retiring, merging, discarding or forgetting a task
  closes its perspective in every frame, not only in the one you are in,
  and you stay in your frame. Each frame has perspectives of its own: one
  you had opened the task in kept its perspective, under the name the
  task had when you last opened it there. Nothing to do when upgrading.
- With perspective.el, a task's terminal that reconnects in the
  background, as `tmux-control-auto-reconnect` does, no longer joins the
  perspective of the task you are in, whose buffer list then offered it.
  0.9.0 said this was fixed, but Roost looked before the terminal knew
  its session and never took one out, nor did switching tasks. One you
  show in another task's perspective yourself stays there. Nothing to do
  when upgrading; restarting Emacs clears those added before.
- Measuring a task, keeping where you last looked at it, counting what
  discarding it would lose, or checking it is clean before merging or
  retiring it no longer runs a program that Git's config names for its
  file system monitor, diffs or signatures
  (`core.fsmonitor`, `diff.external`, a textconv driver, or `gpg.program`
  with `log.showSignature`). An agent whose sandbox keeps it out of the
  repository's config may still write a submodule's, or a worktree's,
  and the helper, outside the sandbox, ran what it named at the next
  measurement. Git's own monitor (`core.fsmonitor=true`) stays on. If
  you set `core.fsmonitor` to a hook, as for Watchman, Roost's
  measurements of a large repository no longer use it; on macOS and
  Windows, where Git has a monitor of its own, `git config
  core.fsmonitor true` speeds them up again.
- A review note shows once in a Magit diff or status you open again, as
  when you click a file in a task's panel a second time. Magit sets the
  buffer up anew, and Roost lost the note it showed there, which then
  showed a second time at the top of the buffer.
- Retiring, merging, discarding or forgetting a task closes its tab in
  every frame with a tab per task, not only in the one you are in, and
  you stay in your frame. A task whose panel showed in another frame
  took you to that frame.
- A task opened while you write a review note, as from a notification
  or Roost's menu, opens in the frame the note's box floats over. Its
  terminal showed in the Magit window under the box instead, beside the
  terminal of the task you were on, which the frame and its panel still
  named.
- `M-x roost-forget-host` takes its tasks' terminals, panels and tabs or
  perspectives away with them, as it says ("will no longer show"). The
  terminal you were in stayed on screen, naming a task Roost no longer
  listed. Their agents still run on, and opening a task there again
  connects to its terminal anew.
- The pull request draft of a task started from a GitHub issue ends with
  `Closes #N` when its body is the task's prompt too, as when its commits
  have no message body. The prompt names the issue ("This is GitHub issue
  #N"), which Roost took for a line that closes it, so the issue stayed
  open when the pull request merged. A body that already says `Fixes #N`
  or the like still gets no second line.
- Writing a review note in a narrowed Magit diff, or saving one while
  another Magit buffer on the task is narrowed, no longer hangs Emacs.
  Roost read a hunk's lines up to the hunk's end, which the narrowing
  hid, so it never got there. Now the note is on its line, and notes
  show under their lines, as in the whole diff.
- Code quoted from an indirect buffer, as `C-x 4 c` makes, or from an
  Org source block you are editing with `C-c '`, names the file it is
  from and its lines there. It named the buffer, as
  `*Org Src notes.org[ python ]*:1-2`, and now `notes.org:12-13`; and
  `roost-send-region` from an indirect buffer in a task's worktree goes
  to that task, without asking which.
- A new task's draft names the file of the code it quotes from the top
  of its checkout, as `roost-new-task-from-file` does, and in full
  outside one. It was named from the top VC found, or from its own
  folder when VC found none, as with VC turned off: `a.py` for
  `src/a.py`. For a file on another host, finding the top took a round
  trip for each folder, while you waited; a task's worktree or a project
  Roost knows now comes first.
- A task started from an Org heading shown with `C-c C-x b` is recorded
  on the heading, though Org closes that buffer when you show the next
  before the task is created.
- Code quoted from a narrowed buffer, as after `C-x n d`, names its lines
  in the file: `roost-send-region`, a new task from the region and one
  from a Flymake diagnostic counted them from the start of what the
  buffer showed, so the agent was told `a.py:1-2` for the first two
  lines of a function narrowed to at line 40.
- With many tasks, the sidebar redraws faster still, and finding the task
  of the tab you're in no longer works out every task's tab. Each row of
  the sidebar, three times, and of the dashboard looked through every
  task for another with its name; and finding your tab's task worked out
  each task's tab name, looking through every task for namesakes. With
  100 tasks, a sidebar redraw took 17 ms and now 7, and finding your
  tab's task 8.7 ms and now 0.2.
- With many tasks, the sidebar and dashboard redraw several times faster,
  and Roost no longer pauses to collect garbage when you open the menu
  with a tab per task. Each row asked for every task sorted by name, to
  see whether another had its name, and the sort made two strings for
  each comparison: with 39 tasks, a sidebar redraw, made on each poll,
  took 81 ms, 67 of them collecting garbage, and now 14; finding the task
  you're in, with a tab per task, took 68 ms, and now 13.
- A click on a notification can no longer run code a host chose. What
  the click runs named the task by its ID as the host sent it, so a
  host, or anything running as you there, could send an ID that Emacs
  ran as Lisp in place of opening the task. It needed terminal-notifier
  and an Emacs server. Now the ID stays data.
- A reply from a host that Roost can't read, as when a dropped
  connection cuts it short, says so with the start of what came: "Roost
  can't read the host helper's reply: …". It gave the JSON reader's
  words, or a Lisp error such as "Wrong type argument: listp". A list of
  tasks in a form Roost doesn't know no longer stops in a Lisp error
  each time the host is polled. Of what a failing host command printed,
  Roost keeps the last 4000 characters, where a traceback says what
  failed.
- With a `#` in `roost-state-directory`, a task's agent window and shell
  start in its worktree. tmux read the path as a format, so they could
  start in your home directory instead; the agent itself always ran in
  its worktree.
- A task whose worktree is on another branch says so once at the top of
  its panel. The line beside its changes, which said it again, now says
  only whose they are, still naming the task's branch and in the same
  colour: "These are feat's changes, not roost/fix-parser's". When the
  top is about something else, as for a stopped agent, the line says it
  all, as before.
- With `roost-animations` on, only the light of an agent asking you
  something moves. One that finished, failed or exited, or whose pull
  request waits on you, keeps its colour and rests, which costs nothing
  once drawn: with five agents waiting, one of them asking, the lights
  took about 10% of a core in an uncompiled Emacs 32, and now about 7%.
- The mode line's count of agents waiting is `● Roost:2`: the dot has the
  colour of the most pressing, and the count is in the mode line's own
  colour. In Emacs's default theme the orange count was hard to read on
  the grey mode line. A mode line of your own that places
  `roost-mode-line-waiting` gets the same.
- A task panel docked beside a terminal shows three lines of the task's
  prompt and of your latest one, with "Show the whole prompt" for the
  rest, so its changes, checks and the agent's reply come higher. It
  showed up to 400 characters, about nine lines at 44 columns. The line
  on how to write a note in Magit shows in a wide panel only.
- An agent you've seen that waits for nothing says `seen` in its panel,
  the menu, `l` and search, as on its dashboard row. The panel said
  `ready for 19d`.
- Colour in Roost's views now means a task needs you. The dot of a task
  whose agent works, which was the brightest on the screen, is dim like
  the dots of tasks that wait for nothing, and so is a merged task's,
  whose word is plain rather than in a colour some themes, such as
  ef-dream, share with `permission`. Line counts, an open pull request,
  passed checks and the sidebar's `+` for a new task are plain or dim;
  a failed check, an error and a word that waits on you keep their
  colour. The dashboard's count at the top starts with what can't go on
  without you, then what failed. Upgrading: to colour line counts again,
  make `roost-diff-added` and `roost-diff-removed` inherit `success` and
  `error`.
- A merge (`m`) that a commit hook refuses in the primary checkout is now
  undone there, and Roost says so with what the hook printed. What the
  hook changed in other files stays, unstaged, and the message names
  those Git tracks; a file of yours it staged stays untracked. A squash
  used to leave the task's work staged in the primary checkout, so `m`
  refused to merge again and your next commit there took the task's work
  with it. Upgrading: if a hook refused a squash before, `git status` in
  the primary checkout may still show the task's work staged. The task
  still has it, so `git restore --source=HEAD --staged --worktree --`
  with the task's files puts them back as they were; a file of yours a
  hook staged needs only `git restore --staged`, which keeps it.
- A task whose worktree you or its agent switched to another branch says
  so: its panel names the branch beside the changes, which are that
  branch's, says how to finish the task, and the dashboard's changes start
  with `on feat`. `x` asks whether to discard the task, keeping that
  branch, rather than offering `m`, which refuses there. The task no
  longer says `merged` or `conflicts` from its own branch meanwhile.
- Merging a task into the primary checkout no longer writes over a file
  Git ignores there, such as your `.env`, when the task's branch tracks
  one, or deletes one in a folder the task makes a file: Git does both
  without asking, so Roost now refuses and names it, for you to move
  aside. Bringing a task up to date (`u`) does
  the same for its worktree's ignored files.
- Roost refuses to merge or retire a task whose worktree is locked
  (`git worktree lock`), or to act on one whose worktree was moved
  (`git worktree move`), before anything changes, and names the command
  that unlocks it or moves it back. Before, the merge went through and
  stopped the agent, then failed, leaving the task half retired. The same
  goes for a locked worktree whose folder is missing, as on a drive not
  mounted; one not locked whose folder you deleted now merges, retires or
  is discarded through to the end, unless what Git keeps of it may hold
  work, as its submodules' repositories, commits on a detached HEAD,
  staged changes, or a rebase, cherry-pick or bisect under way, and Roost
  says so.
- Roost no longer merges into a branch while a rebase of it is under way
  in any of the repository's worktrees. Before, the merge moved the
  branch, and Git then couldn't finish the rebase.
- For a task in the middle of a rebase, cherry-pick, revert or bisect in
  its worktree, merging, retiring, `u` and opening a pull request say how
  to finish or undo it, rather than to check out the task's branch. A
  series of cherry-picks stopped between commits, with nothing to resolve,
  used to be dropped on merge.
- A task whose branch was renamed (`git branch -m`) says to rename it
  back, rather than to check out a branch that no longer exists.
- When the project's post-checkout hook fails as a task starts, or a
  checkout filter does, Roost no longer leaves the new worktree or branch
  behind; a worktree the hook left files in stays, as a failed task.
- When a hook refuses the merge `u` makes in a task's worktree, the
  message no longer tells you to commit it, which Roost has already undone.
- In a shallow clone without the history a merge needs, Roost says to
  fetch it with `git fetch --unshallow`; starting a task from a worktree
  of a bare repository says that Roost needs a clone that isn't bare.
- An agent that has just started or been resumed, and waits at its
  prompt, no longer counts as waiting on you. After you resume the agents
  that crashed together, those you didn't open no longer each say `ready`
  and count as waiting, in the sidebar and for `n`, nor notify, and
  `roost-workload` doesn't count that time as waiting. A pull request or
  conflict that waits on you still says so. Its next turn waits on you
  as before, and so does one you stop.
- `v` records that you've looked at a task, as `r` does, without opening
  Magit or a diff: for a task you judged by its panel, by its checks,
  threads and its agent's reply, or whose diff you read in its agent's
  terminal. What changed since you looked then starts from there. The
  task panel names `v` where it says what you haven't looked at, and the
  menu (`h`) has it beside `D`. Upgrading: restart Emacs, as `v` lives
  in keymaps Emacs made when it first loaded Roost.
- The task panel shows your latest prompt for Pi and OpenCode tasks too,
  as it does for Claude Code and Codex. A message you send while Pi works
  shows at once, and one OpenCode queues shows once it takes it up. One a
  Pi extension sends by itself isn't yours, so it doesn't show.
  Upgrading: stop and resume running Pi and OpenCode tasks (`K`, then `s`)
  for them to load the new extension or plugin; until then their panels
  show no latest prompt.
- `M-x roost-dashboard` opens the dashboard, as `roost-status` did, and
  `S` in the menu and sidebar runs it. `roost-status` still works, as an
  obsolete alias, until 1.1. Upgrading: in your configuration, bind or
  call `roost-dashboard` instead.
- The names 0.9 made obsolete are gone: `roost-claude-command`,
  `roost-use-perspectives`, `roost-session-name`, the
  `roost-sidebar-selection` face, and the commands `roost-list` and
  `roost-kill`. Upgrading: a configuration that still sets one of them
  now changes nothing, and `M-x roost-doctor` names it. Put Claude's
  command in the `"claude"` entry of `roost-agent-commands`, set
  `roost-workspace` to `tab-bar` or nil rather than
  `roost-use-perspectives` to nil, use the `roost-selection` face, and
  `roost-switch-task` and `roost-stop` for the commands.
- `roost-startup-grace`, `roost-request-timeout`,
  `roost-watch-unfocused-interval` and `roost-note-box-lines` are plain
  variables rather than options, outside what 1.0 will keep stable.
  Upgrading: if you set one with Customize, set it with `setq` instead,
  as Customize no longer applies it; `M-x roost-doctor` names it.

## 0.11.0

To upgrade from 0.10:

- Restart Emacs after updating. Keys new in this release, such as `w`,
  live in keymaps Emacs made when it first loaded Roost.
- If you set `roost-notify-function`, check what it does with a title:
  titles now start with the task and its status (`ledger — permission`)
  rather than `Roost:`, and a notification that gathers several counts
  the others on its body's second line.
- If your `roost-setup-command` copies files Git ignores, such as `.env`,
  a `.worktreeinclude` in the project can copy them instead.
- Nothing else: each host gets the new helper with Roost's next request
  to it, and agents at work carry on.

Changes since 0.10.0:

- When every agent on a host crashed, as after the host restarted or its
  tmux server ended, `s` on one of them asks once whether to resume the
  others that crashed there too, and `RET` asks in a single question
  whether to resume them all. The others resume one after another,
  without opening their terminals, and one message says how many did,
  naming any that didn't. Agents you stopped, or that exited or failed,
  aren't included, nor are those on other hosts.
- A new task's worktree gets the files Git ignores that the project's
  `.worktreeinclude` lists, such as `.env`, copied from the primary
  checkout before `roost-setup-command` runs, as Claude Code and Conductor
  do. A project with a `.worktreeinclude` already gets them in Roost's
  tasks too; a setup command that copies them, as `cp "$ROOST_REPO/.env" .`,
  can stop. Git reads its patterns as a `.gitignore`'s, so `.env` also
  copies a `.env` inside an ignored `node_modules/`, which Claude Code
  skips; `/.env` copies only the top one. If a file can't be copied, the
  task stops before its agent starts and says which, and `s` tries again.
- Retiring a task whose worktree has submodules checked out, as an
  agent does to build, removes it when nothing in them would be lost,
  rather than ask you to run `git worktree remove --force`. When a
  submodule holds commits its remote lacks, a stash, or uncommitted
  changes, even ones `.gitmodules` hides, retiring names it and leaves
  the task as it is. Discarding now counts those commits, and asks for
  the task's name to lose them; it used to say nothing would be lost.
- Notifications go by urgency. A permission request still notifies at
  once and alone. Finished turns, failures, and pull requests or conflicts
  that wait on you gather across tasks for up to a minute into one
  notification, which names the most urgent, as `n` orders them, and
  counts the others (`+2 more: 1 ready, 1 failed`). One you see in that
  minute, or whose task moves on, drops out. A task whose work comes to
  conflict with the branch it merges into notifies too. Titles start with
  the task and its status (`ledger — permission`) rather than `Roost:`.
  With terminal-notifier, a newer gathered notification replaces the one
  before. Upgrading: a `roost-notify-function` of yours still gets a title
  and a body; a gathered one's body counts the others on a second line,
  and a function that looked for `Roost:` in titles needs changing.
- When a background command of Claude's finishes, the task panel's "Your
  latest prompt" keeps the prompt you sent, rather than showing Claude's
  `<task-notification>` notice. This holds for agents started before you
  upgraded too: their hooks still record the notice, and Roost finds your
  prompt in the conversation's transcript instead.
- While an agent asks you something in its terminal on screen, its panel
  says to answer it there without naming `RET`, which in the terminal
  picks the agent's default answer, such as "No, exit" at folder trust.
- The README's setup no longer lists an example SSH host, which showed as
  unreachable from the start. `M-x roost-doctor` says how to stop
  watching a host it can't reach: take it out of `roost-hosts`, and `M-x
  roost-forget-host` once Roost remembers it from a task there.
- The dashboard counts tasks by the words on their rows: `1 permission`,
  `2 starting`, `1 comments`, rather than `1 awaiting permission`. A task
  you've seen that waits for nothing says `seen` on its row, as the count
  had it, rather than `ready`.
- The menu says what the README does: `u` is "Bring up to date", `/`
  "Search conversations", `RET` "Agent's terminal", and `K` and `s` are
  under "Agent".
- After `m`, the window Magit or Dired opened in for the task closes, as
  its panel's does, rather than show the same file as the terminal's
  window beside it. Files the merge changed in the project, that you
  have open with no unsaved edits, are reverted at once, so revert mode's
  "Reverting buffer" no longer replaces what the merge said.
- A new task's draft names the branch it starts from (`Start main ·
  merges into main`) rather than "primary checkout's current branch",
  for a project on this machine.
- The task panel says "Nothing changed since you looked" only once its
  agent has done something since you looked, not right after you look.
- The sidebar's title, with how many tasks wait, stays at its top in the
  header line however far its list scrolls.
- `w` in the dashboard, sidebar and task panel, and on the menu, shows
  `roost-workload`.
- `M-x roost-doctor` wraps a long line under where it starts, in a
  narrow window, rather than under the names of the checks.

## 0.10.0

To upgrade from 0.9:

- Update tmux-control to 0.8.2 first, which Roost now needs, so that clicks
  work again after a mouse press a terminal never saw released: with
  straight.el or a Git checkout, pull it before Roost; with `package-vc`,
  run `package-vc-upgrade` on tmux-control, then on Roost. Then restart
  Emacs. `M-x roost-doctor` flags an older tmux-control.
- Run `M-x roost-doctor`. It asks for Claude Code 2.1.78 or newer on each
  host, since an older one runs none of Roost's hooks; run `claude update`
  where it says so.
- Stop and resume each agent that was running when you upgraded (`K`,
  then `s`) when convenient. Then its panel shows your latest prompt,
  `roost-workload` counts it, Claude and OpenCode read the files you
  attach without asking, and Pi reports its new events.
- For Codex and Pi to report their status through the terminal too, with
  `roost-program-status`, upgrade Codex to 0.163.0 and Pi to 1.1.0 or
  later.
- If you set `roost-agent-commands` yourself, add `("opencode" "opencode")`
  to use OpenCode.

Changes since 0.9.0:

- A new task's draft about a file on another host, as `M-x
  roost-new-task-from-file` or Embark makes it, opens without waiting on
  that host. Finding the file's checkout took a round trip for each
  directory over TRAMP, seconds over SSH, in which nothing else in Emacs
  ran; Roost now goes by the task worktrees and projects it knows, by
  path, and asks the host only for a file outside them. Nothing to do when
  upgrading.
- `D`, a task's whole diff, counts as looking at it, as `r` does, when it
  leaves no new file out: what changed since you looked then starts from
  there. Git's diff of a worktree leaves out files not yet added, so with
  one of those, `D` only shows the diff. Nothing to do when upgrading.
- The task panel says each thing once. Beside the agent's terminal, a task
  without a pull request leaves out `No CI results`, which is there to
  stand beside the agent's reply, as it does in `i`. A conflict the next
  step names isn't said again under the changes, nor `r` after what
  changed since you looked. In the sidebar, what changed since you looked
  shows only beside the task's whole name, rather than cutting the name
  to a few letters. The tasks that change the same files take one line
  in the panel and in a new task's draft, however many there are: three
  by name, then how many more. In a project where every change touches
  a changelog, a line for each named every task. Nothing to do when
  upgrading.
- The sidebar shows the task you work on, however many it lists. With
  more tasks than it had lines, the one you opened could be below them,
  with its status. It goes to each task you open, and stays where you
  scroll it until you open another. Nothing to do when upgrading.
- A new task's draft that quotes a file names the project's tasks that
  already change it: `ledger-totals already changes report.py`, below the
  draft's fields. Drafts started from a region of code, a file, a Flymake
  diagnostic, or a compilation error or grep match quote one. Roost goes by
  the changed files the task panel lists, and the line follows them as
  tasks change more, or as you delete the quote. Click a name to open that
  task; `C-c C-c` starts the new one anyway. Nothing to do when upgrading.
- The task panel shows what a merge would rest on, under the files:
  `Checks` names each failing or pending check of the task's pull request
  and counts those that passed, `Open review threads` lists its unresolved
  threads, Copilot's too, with file and line (`RET` visits the line), and
  the agent's latest reply follows, marked as its own account. Without a
  pull request, or with one that has no checks, it says `No CI results`,
  unlike checks that passed. The reply now comes after the changes rather
  than before them, and the pull request's own line no longer counts its
  checks and threads. Roost asks GitHub nothing new: the names come from
  the lookups it already makes. Nothing to do when upgrading.
- `roost-teardown-command` runs a shell command in a task's worktree just
  before Roost removes it, when you merge, retire or discard the task, as
  for stopping a Bazel server and deleting its output base, which outlive
  the worktree. Set it per project in `.dir-locals.el`, as
  `roost-setup-command` is. It is stopped after two minutes, and if it
  fails Roost warns and removes the worktree anyway. Emacs asks before
  using a command from `.dir-locals.el`; the manual says how to trust
  one. Nothing to do when upgrading.
- `n` says in the echo area which task it opened, why that one waits and
  how many more do: `permission · ledger: Asks to run make test; 2 more
  waiting`, with the first line of a reply, why a pull request waits on
  you, or how an agent ended. It stays on one line, cutting why it waits
  first. Once none waits, `n` says so and offers the way back to where
  you pressed the first `n`; pressed again, it goes there: with
  workspaces, the perspective or tab you were in, and without, the
  frame's windows as they were. Nothing to do when upgrading.
- Without workspaces, a prompt or pull request draft for one task no longer
  stays on screen when you open another. It waits, as you left it, and
  comes back beside its task's terminal when you open that task again, as
  it would in the task's perspective or tab. Nothing to do when upgrading.
- A task says what changed since you last looked at it. Opening it in
  Magit with `r`, or sending its agent your notes with `@`, records where
  its work stands, uncommitted work too. Once you've seen its agent's
  reply, the sidebar and dashboard say, dim, `3 files changed since you
  looked`, without counting it as waiting, and with Magit a task you never
  looked at says `not looked at`. The panel says when you looked, Magit's
  status lists the files that changed between your last two looks beside
  `Unmerged into main` (`RET` shows their changes), and `m` and `P` say
  so too. Roost compares content, so commits made of what you saw, amends
  and rebases don't count, nor does what an update brought in. Where you
  looked is kept as a commit no ref points at, which Git prunes after two
  weeks; your index and branches are left alone. Nothing to do when
  upgrading; tasks you already have say `not looked at` until you open
  them with `r`.
- Without workspaces, `r`, `f` and `D` on another task's row open that task
  first, as `RET` does, then its Magit, files or diff, as from its own
  terminal. They opened beside the terminal on screen, another task's, and
  the sidebar went on marking that task. A stopped task, with no terminal,
  takes the frame without one. So do a changed file clicked in another
  task's panel and `'` on another task's row. Nothing to do when upgrading.
- `M-x roost-workload` shows, for today and each day of the past week, the
  most agents that worked at once, how long they worked, and how long they
  waited on you, to see how many you can keep up with. Past that, a day with
  more agents shows more waiting for each hour of work. Each host keeps 30
  days of task status changes for it, under `history` in its state
  directory. An agent already running when you upgrade is counted once you
  stop and resume it (`K`, then `s`).
- The task panel shows your latest prompt under the task's own, so after a
  few turns it still says where you left off. Claude and Codex tasks have
  it, since their hooks say what you send; Pi and OpenCode tasks show only
  the prompt they started with. A task already running when you upgrade
  shows it once you stop and resume it (`K`, then `s`).
- `roost-doctor` asks for Claude Code 2.1.78 or newer on each host. Older
  releases don't know the `StopFailure` hook, so they open a task with a
  Settings Error and then skip all of Roost's hooks, leaving the task
  `starting`. If doctor flags a host, run `claude update` there.
- A Codex task with Codex's memories on no longer shows ready in the middle
  of a turn, or resumes the wrong conversation with `s`. Codex runs its
  memory agent as a session of its own beside the task's, and Roost took its
  events for the task's; it now counts only sessions in the task's worktree.
  Nothing to do when upgrading.
- A Codex task's reply shows in its notification and the task panel as soon
  as the turn ends. Codex 0.163.0 and later report it when a turn stops;
  Roost used to find it in Codex's session files, and still does for older
  Codex. Nothing to do when upgrading.
- See how much a task gives you to read before you open Magit. The task
  panel counts new files in its lines and files, and names the top-level
  directories its changes are in. A task whose changes reach 400 lines, 10
  files or 3 top-level directories gets a dim `±` after its name in the
  sidebar and dashboard; it doesn't count as waiting. Set
  `roost-large-change` to mark at other sizes, or nil for no mark.
- Start a task from more places. `roost-new-task` on an error in a
  compilation buffer, or a match in a grep buffer, quotes that line. With
  Embark, `roost-new-task-from-region`, `-from-file`, `-from-url` and
  `-from-diagnostic` act on a region, a file, a URL or a Flymake
  diagnostic; the manual shows how to bind them. `roost-draft-task` opens
  the draft with a prompt of your own. Nothing to do when upgrading.
- Your own functions can follow tasks: `roost-task-status-functions` runs
  when a task's status changes, and `roost-task-merged-functions` once its
  work is merged, by `m` or on GitHub, for notifications or logs of your
  own. Nothing to do when upgrading.
- Attach files to a prompt: in its draft, `C-c C-a` attaches a file and
  `C-c C-v` the image on the clipboard. Roost copies each to the task's
  host in the background, so an agent on another machine can read it too,
  and puts its path in the prompt once there. A [Scrawl](https://scrawl.kitlangton.com) capture's
  folder brings all of it but its video and audio, and its summary. `M-x roost-attach`
  starts a draft with a file, or Dired's marked files. Claude and
  OpenCode read a task's attachments without asking; a task already
  running when you upgrade asks until you stop and resume it (`K`, then
  `s`).
- [OpenCode](https://opencode.ai) is a fourth agent, `"opencode"` in
  `roost-agent-commands` and `roost-default-agent`. Its tasks show the
  same statuses as the others, from a plugin Roost names in OpenCode's
  inline config, beside your own config. Roost also looks for agents in
  `~/.opencode/bin`, where OpenCode's installer puts it. If you set
  `roost-agent-commands` yourself, add `("opencode" "opencode")` to use it.
- A task started from a branch merges into that branch: `m`, `u`, `P` and
  the `↑`/`↓` counts use it, and the new task draft says "merges into
  release" next to the starting ref, as does `m`'s question. A
  remote-tracking branch such as `origin/release` gives the local
  `release`, made to track it if there is none. Before, every task merged
  into the branch the primary checkout had checked out, whatever it
  started from. Tasks you already have keep the branch they recorded;
  nothing to do when upgrading.
- `n` reaches every waiting task while one asks for permission or is
  stuck at a startup prompt, going back to that one between each of the
  others. Before, it went back and forth between that task and one
  other, and never reached a third. Nothing to do when upgrading.
- A task whose commits would conflict with the branch it merges into says
  so before you merge it: the task panel and menu name the files and
  that `u` merges that branch into the task, and once you've seen what
  its agent last said, the task says `conflicts` and counts as waiting,
  for `n` too. The task's host checks whenever either branch moves,
  with `git merge-tree` (Git 2.38 or newer); for an open pull request,
  GitHub says. The panel also names other tasks changing the same
  files. Nothing to do when upgrading.
- With tmux-control 0.8.2, clicks in the sidebar and elsewhere work again
  after a mouse press in a terminal whose release never reached it, as
  when tmux wasn't replying. Until a click in a terminal, every click
  went to the terminal of that press, while `RET` still opened tasks. To
  upgrade, update tmux-control too.
- A task whose host takes more than half a second to reply, as over SSH,
  says "opening" while you wait, and one you moved away from before the
  reply says it wasn't opened. Before, either looked like a click that
  did nothing. Nothing to do when upgrading.
- Codex and Pi tasks show their status as surely as Claude's. A Pi task
  shows `permission` while an extension's dialog, such as one asking
  whether a command may run, waits on you, and `interrupted` after Esc.
  With `roost-program-status` on, Codex 0.163.0 and Pi 1.1.0 report
  through the terminal too: an approval shows `running` at once, and a
  Codex task is `ready` once its startup questions are answered. A
  finished Codex turn showed `interrupted` there, and one that left a
  command running showed `running`; both show `ready`. So does an agent
  back from a dialog it showed while at rest, as Claude Code's sign-in
  or a Pi extension's at startup, which showed `interrupted`. Pi is no
  longer experimental. To use it all, upgrade Codex to 0.163.0 and Pi to
  1.1.0 or later; older ones work as before. Resume Pi tasks with `s`
  for its new events.

## 0.9.0

To upgrade from 0.8:

- Update tmux-control to 0.8.1 first, which Roost now needs: with
  straight.el or a Git checkout, pull it before Roost; with `package-vc`,
  run `package-vc-upgrade` on tmux-control, then on Roost. Then restart
  Emacs. `M-x roost-doctor` flags an older tmux-control.
- In your configuration, replace `roost-claude-command` with the `"claude"`
  entry of `roost-agent-commands`, and `roost-use-perspectives` with
  `roost-workspace`; both still work for now. Remove `roost-session-name`,
  which is ignored now that each task has a tmux session of its own.
  `roost-list` and `roost-kill` are obsolete: use `roost-switch-task` and
  `roost-stop`.
- `m` squashes a task into one commit. Set `roost-merge-style` to `merge` to
  keep merge commits.
- `?` opens the menu, as `h` does; a task's details stay on `i`. `c` starts a
  task, and `d` no longer does.
- An agent running when you upgrade keeps the hooks and the tmux session it
  started with. Stop it with `K` and resume it with `s` when convenient, and
  it reports the worktrees it makes and moves to a session of its own.
- To be told from the start of each session when an agent needs you, add
  `(roost-watch-mode 1)` to your configuration, as the install snippets now
  do; `(roost-sidebar-mode 1)` and `(roost-task-panel-mode 1)` keep the new
  sidebar and task panel on.
- To keep the old look, make `roost-prose` inherit `default`, `roost-field`
  inherit `link`, and `roost-status-running` inherit
  `font-lock-keyword-face`.
- Hosts need tmux 3.1 or later; the README said 3.0, which never worked.
  With tmux 3.4, a click opens a link Claude Code shows, and with Git 2.38,
  `m` merges while your checkout is on another branch.

Changes since 0.8.1:

- A task whose pull request waits on you counts as waiting, so `n`, the
  status lights, the mode line and notifications find it once its agent is
  done. Its status says why: `to merge` when every check passed and no
  review is asked for or unresolved, `ci failed` when a check failed, and
  `comments` when a review thread, Copilot's too, is unresolved. A failure
  or thread waits two minutes first, for an agent that watches its own
  pull request. The task panel says what a pull request waits for. Roost
  asks GitHub about review threads with `gh api graphql`, once per
  repository every two minutes. Nothing to do when upgrading.
- `P` fetches a task's branch first and pushes only what the pull
  request lacks. With nothing new, it just opens the pull request, so a
  commit made on GitHub since, such as an applied review suggestion, no
  longer makes it fail. Nothing to do when upgrading.
- The box for a review note opens under a diff line wider than its
  window. It stayed hidden there, so what you typed next went to Magit,
  and the menu of a note under such a line opened beside the window. When
  you scroll the box's line out of sight, it says that the box is hidden.
  Nothing to do when upgrading.
- `R` renames a task, in the dashboard, sidebar and task panel, and in
  the `h` menu (`roost-rename`). The new name shows in Roost, the task's
  tab or perspective, and its agent's tmux window; its branch and
  worktree keep the name the task started with. Nothing to do when
  upgrading.
- With a menu open, Roost's or another's, a click on a task in the
  sidebar or dashboard closes the menu and opens the task, rather than
  saying "Unbound suffix". Nothing to do when upgrading.
- With perspectives or tabs, a frame or workspace that is no task's,
  such as a frame made with `C-x 5 2`, gets the panel and sidebar marker
  of the task whose terminal it shows. Nothing to do when upgrading.
- A click on the perspective bar's `Roost:` entry shows the tasks in a
  menu at the pointer, rather than asking in the minibuffer. Nothing to
  do when upgrading.
- A click on a task's notification quits a question you left open in the
  minibuffer, as a click in the sidebar does, once Emacs is waiting for
  you. The task waited for that question, hidden by a completion popup
  such as vertico-posframe's. Nothing to do when upgrading.
- With perspectives, closing a frame marks the task of the frame you are
  left in, in the sidebar, rather than the one closed. Nothing to do when
  upgrading.
- Opening a task, with a click in the sidebar or dashboard or with `RET`,
  `l`, `n` or `t`, quits a question you left open in the minibuffer, and
  says so. The task waited until that question was done, and a
  completion popup such as vertico-posframe's hides a question once you
  click away from it, where `C-g` doesn't reach it: clicks did nothing
  until Emacs restarted. A click on a task no longer listed says so
  rather than asking which task. Nothing to do when upgrading.
- On Emacs 32, with `roost-animations` on, the light of an agent waiting
  for you fades out and back in: deeply and every two seconds when it asks
  you something, by half and every three when it finished, failed or
  exited since you saw it, or its pull request waits on you. The other
  lights stay still. Nothing to do when upgrading.
- The sidebar shows each task's name and its status, with no dot, so
  names are cut less. The status is in its colour when there is something
  to look at, dim when the agent is only working or stopped, and left out
  for an agent you have seen that waits for nothing. With
  `roost-animations` on, the lights move in the dashboard, the task panel
  and the mode line. Nothing to do when upgrading.
- With `roost-animations` on, the sidebar keeps its width when you resize
  the frame, where it grew and shrank with it, and the sidebar and
  dashboard fit their window when first drawn there, rather than at the
  next redraw. The lights' margin had narrowed the window after Roost
  measured it. Nothing to do when upgrading.
- The sidebar marks the task you are working on with a band across its
  row, face `roost-current`, where it had a small arrow, so you find it at
  a glance. A running agent's light is no longer coloured, so a coloured
  light always means an agent needs you; to colour it again, make
  `roost-status-running` inherit `font-lock-keyword-face`. Nothing to do
  when upgrading.
- Opening a task whose agent has stopped asks to resume it only if you
  haven't opened another task or started a question since, and asks from a
  timer, not inside the host's reply. A question that came up unseen could
  otherwise sit under the next task switch, which then waited behind it.
  Nothing to do when upgrading.
- Opening a task on this machine, and Roost's other requests here, no
  longer take seconds, or a minute, when the temporary directory is
  crowded. Python searched that directory for the modules the helper
  imports; the helper now runs isolated, so a module left there can't
  run either. Nothing to do when upgrading.
- tmux-control 0.8.1 keeps a terminal's top row in sight after `C-c C-r`
  reconnects it, which a dropped connection, such as a laptop's sleep,
  calls for. To upgrade, update tmux-control too.
- Starting a task in a buffer on a remote host, such as Dired or a shell
  there, no longer holds Emacs while TRAMP connects. The draft looked for
  the checkout on the host, which took seconds before TRAMP had connected
  to it, where it now takes a project Roost knows the buffer is in.
  Nothing to do when upgrading.
- A task's panel shows what its host says when you open the task, such as
  that you have answered its agent, rather than keeping what it showed
  before until the next refresh. Nothing to do when upgrading.
- A task whose work is merged, through its pull request on GitHub or into
  the branch it merges into, says `merged` in the dashboard and sidebar, so
  you can see which tasks to retire without opening them. Roost now finds a
  pull request the agent opened itself from the task's branch, and asks
  GitHub about pull requests every two minutes, not only when you refresh
  the dashboard. Retiring a task whose pull request GitHub squashed no
  longer refuses for unmerged commits when the agent opened it. Nothing to
  do when upgrading.
- Search results fit their window, each message's line cut with an
  ellipsis, rather than running past its edge; `TAB` shows the rest.
  `RET` on a message from a task that is gone, or `TAB` on one its line
  already shows whole, says so, rather than repeating the message under
  it. Nothing to do when upgrading.
- The manual recommends tramp-rpc for remote hosts, with a setup to copy,
  and `roost-doctor` names it for a host whose Magit goes over a shell
  method. Magit opened a remote task in 0.4 s with it, against 3.6 s over
  `scp`. Nothing to do when upgrading, unless you want it.
- With tmux-control 0.8.0 or later, a task's terminal split into panes,
  as with `t`'s shell, keeps its window tabs above the panes, and each
  pane's mode line names the task and keeps the rest of your mode line,
  such as Roost's count of waiting agents. To upgrade, update tmux-control
  too.
- Opening a task leaves the window alone when you show something else in
  it before the task's host replies, such as tmux-control's scrollback
  with `C-c C-e`: the reply put the task's terminal back in its place.
  Nothing to do when upgrading.
- Two tasks of one name in a project no longer look the same in the
  sidebar and the dashboard: each shows the start of its ID after its
  name, as the task picker and tab names already did. Nothing to do when
  upgrading.
- A task no longer goes back to what its agent did before, such as
  running or asking for permission, for a few seconds after its turn
  ends. A refresh that took a while could arrive after a newer one and
  put back its older state; while it lasted, the menu offered nothing for
  a task at rest, such as `x`. Nothing to do when upgrading.
- The dashboard's line for a host Roost can't reach fits the window, with
  the whole error on hover, rather than running off its edge. Nothing to
  do when upgrading.
- A new task's draft, the dashboard and search, opened from a task's
  terminal split into panes (as with `t`'s shell), open beside the panes
  rather than in the pane you are in. There, tmux-control took the window
  back when it next arranged the panes, and what you typed went to the
  terminal. Nothing to do when upgrading.
- With a tab per task, a task keeps its tab when you start another of the
  same name, whose tab has its ID after the name. Before, Roost then looked
  for the first task's tab under a name with its ID too, so that tab lost
  its panel and opening the task made a second one. Nothing to do when
  upgrading.
- `n` takes the tasks that ask for permission in turn. With three or more
  asking, it went back and forth between the first two. Nothing to do when
  upgrading.
- A task you open while answering a question, as a slow host replies,
  shows once you have answered, rather than taking the window you were
  typing in: your answer went to its agent's terminal. Closing a frame
  moves the sidebar's marker to the task of the frame you are left in. A
  task's panel leaves the latest reply to its terminal from the moment the
  terminal connects, rather than showing it until the next redraw. Nothing
  to do when upgrading.
- Stopping, retiring, merging or discarding a task gives its window back to
  what it showed before, but never to another task's terminal: stopping one
  task used to bring up another's, where `s` then resumed nothing. A
  dashboard heading cuts a long project path at its start, keeping the end
  that names the project, rather than running off the window. Discarding
  work not yet committed points to `r` to commit it, not `m`, which merges
  only commits. Nothing to do when upgrading.
- When `m` merges the task whose terminal is on screen, the panel and the
  sidebar's marker follow the task whose terminal Emacs shows in its place;
  before, no panel came back until you opened a task. Opening a task marks
  it in the sidebar at once, rather than when its host replies. Nothing to do
  when upgrading.
- Opening a task shows its terminal in place of another task's, rather than
  in a code or Magit window selected beside it, which left the other task's
  terminal on screen. With tmux-control 0.8.0 or later, switching away from
  a task whose terminal is split into panes no longer leaves those panes
  beside the next task's, and they come back when you return. To upgrade,
  update tmux-control too.
- In the task panel, a task's status goes below its name when they don't
  fit on one line, rather than breaking after "for". Showing or folding the
  prompt or the latest reply leaves point on the button that takes it back,
  rather than in the text that moved, which the line highlight then covered.
  Nothing to do when upgrading.
- Without Magit, `D` says the diff needs it and that `r` opens the worktree
  in Dired, rather than failing to load Magit. Nothing to do when upgrading.
- A long prompt shown whole in the task panel folds up again: "Collapse
  prompt" sits above it, as "Collapse reply" does above a long reply.
  Nothing to do when upgrading.
- The task panel puts what to do next at its top, then the task's prompt,
  then the files it changed, those not yet committed first, under labels
  that say which. It reminds you that `;` in a file's diff writes a note for
  the agent. While the agent's terminal is on screen, the panel leaves the
  agent's latest reply and permission requests to it; elsewhere, as with
  `i` from the dashboard, it still shows them. Its list of every action is
  gone: `?` in the panel opens the same menu. Nothing to do when upgrading.
- Links in an agent's latest reply, in the task panel and in Magit, open with
  a click or `RET`, and a Markdown link shows only its text. In the agent's
  terminal, with tmux-control 0.8.0 or later, `C-c C-u` opens a link it
  shows, and so does a click on a link the agent marks as one. Claude Code
  marks its links with tmux 3.4 or later, as in the pull request it names
  `#22`; before, those showed only their text, with no URL anywhere. To
  upgrade, update tmux-control too, and tmux to 3.4 for the marked links.
- With perspectives, a task's buffer list no longer offers the terminals of
  other tasks: one that reconnected in the background was added to
  whichever task you were in. Nothing to do when upgrading; switching
  tasks again or restarting Emacs clears those already added.
- A task's agent starts at the size of the window it opens in, not tmux's
  80 by 24, so its first output is no longer wrapped narrow and torn by the
  redraw when Emacs attaches. Tasks started earlier keep their history;
  nothing to do when upgrading.
- A pane you split off in a task's window closes when its program exits;
  only the agent's pane stays to show how it ended. Tasks started earlier
  change when resumed.
- Roost needs tmux 3.1 or later, as it always has: it sets options on
  panes, which tmux 3.0 can't. `roost-doctor` now says so.
  `C-c C-o` moves between the agent and its shell with tmux-control 0.8.0
  or later.
- Prompts, replies and permission requests are set in `variable-pitch`
  (face `roost-prose`), which fits more of them in the panel and the
  dashboard; tables and code in replies keep the fixed-pitch font. A status
  word is coloured only when its agent can't go on without you or failed,
  plain while it otherwise waits for you, and dim the rest of the time; the
  dot keeps the colour. Actions and changed files are no longer underlined,
  and groups and sections are half a line apart. To keep the old look,
  make `roost-prose` inherit `default` and `roost-field` inherit `link`.
- `m` now squashes a task's work into one commit. Set `roost-merge-style`
  to `merge` for a merge commit, as before.
- Roost watches, counts waiting agents and notifies you only once you open
  it, unless your configuration turns on `roost-watch-mode`, as the install
  snippets now do; `roost-doctor` says which. While it watches, `C-c ?` in
  an agent's terminal, or in Magit on a task, opens the menu.
- Magit's status of a task lists the commits not yet merged (`Unmerged into
  main`), so work the agent committed has a place to be reviewed.
- Stopping, updating, merging and retiring a task with nothing to lose ask
  `y` or `n`; discarding work still has you type the task's name. A finished
  task's panel closes with it, and reading a task's panel counts as seeing
  its agent's reply. A permission request leaves out a leading `cd` into
  the task's worktree, and shows paths in it relative to it.
- The sidebar (`b`) and the task panel beside each terminal (`I`). The panel
  lists only what a task can do now and says what comes next; the command
  menu says so too, and greys out the rest. Like the sidebar, the panel is
  off until you turn it on: add `(roost-task-panel-mode 1)` to your
  configuration to keep it. Neither has a mode line: while you are in one,
  it shows the cursor (with its modal-editing shape) and highlights the line
  you are on in face `roost-selection`, which replaces
  `roost-sidebar-selection`.
- `/` searches the conversations of your tasks on every host, including
  tasks retired since: every word must be in one message, yours or the
  agent's, and tool output is left out. Each host searches its newest
  conversations first, for at most 20 seconds. Claude Code tasks only, for now.
  Hosts record each repository beside its worktrees, so a task retired
  after this release is shown under its project.
- Each task has a tmux session of its own, which ends with the task. Older
  tasks move to their own when resumed. `roost-session-name` is gone.
- `x` finishes a task: it retires one whose work is merged, or discards one
  whose work isn't (`roost-discard`), with the worktrees its agent made. `X`
  only forgets. `m` merges while your checkout is on another branch (Git 2.38+).
- A turn that failed while its agent waits shows as `error`. Errors, failed,
  crashed and exited agents count as waiting until you've seen them,
  and what you've seen is kept on the task's host, for your other machines and
  the next session.
- Keys follow Magit's: `h` and `?` open the menu, `i` a task's details (`?`
  before); `l` switches task. Roost polls every 15 s while Emacs isn't in
  front (`roost-watch-unfocused-interval`).
- `M-x roost-forget-host`; setup commands get the primary checkout in
  `$ROOST_REPO`; a notification click opens its task (terminal-notifier).
- Claude Code worktrees an agent makes for itself show in its task's panel.
- Review notes: in Magit on a task, `;` writes a note for the agent on a
  line, in a box that opens under it, and `@` sends your notes. With the
  mouse, click the `+` that shows beside the diff line under it (drag for
  more lines), and click a note (or `C-c ;` on its line) to edit it, send it
  alone or discard it. `'` goes to a note chosen in the minibuffer. `=` shows
  a whole file's diff. The status
  names the task and folds in the agent's latest reply. A draft prompt
  (`e`, or `roost-send-region`) now keeps what you have written and adds to it.
- A new task's project is the one you are in again, also in Dired or a
  shell; the picker adds `project.el`'s projects. A turn you interrupted, or
  whose permission you declined, shows as `interrupted` rather than `ready`.
  `u` on a task with uncommitted changes offers to have its agent commit and
  update, and `roost-merge-style` can squash a task into one commit. With no
  tasks yet, the menus grey out the task commands.
- With tmux-control 0.8.0 or later, switching sessions from a terminal
  (`C-c C-s`, next and previous session) opens that task in its workspace.
- `roost-claude-command` moved into `roost-agent-commands`, and
  `roost-use-perspectives` into `roost-workspace`; both still work.
- An agent keeps the hooks it was started with, so one started before this
  notices its own worktrees only after `K` and `s`.

## 0.8

0.8 adds GitHub issues as a starting point (`C-c C-t` in the draft), the
command menu (`h`, or `roost-dispatch` from anywhere), the mode-line count of
waiting agents, links between Org entries and their tasks, and one shared SSH
connection per host. It needs transient, which Emacs 29 includes.
`roost-dispatch` used to be an alias for `roost-new-task`; it now opens the
menu, where `c` starts a task.

## 0.7

0.7 needs tmux-control 0.7.0, which adds the public API Roost now uses. Update
tmux-control first: with straight.el or a Git checkout, pull it before Roost;
with `package-vc`, run `package-vc-upgrade` on tmux-control, then Roost. Then
restart Emacs. `M-x roost-doctor` flags an older tmux-control. 0.7 also adds
pull requests (`P`), the agent's latest reply in the dashboard, task panel
and notifications, prompts from Org entries and the region, and a push check
in `roost-doctor`. `D` now diffs a task's own changes since it last met its
integration branch, so updates from `u` no longer appear as the task's work.

## 0.6

0.6 declares tmux-control as a package dependency and adds `roost-doctor`,
tab-bar workspaces and Evil support. Stopping a task moved from `k` to `K`; `j`
and `k` now move between tasks in the dashboard.

## 0.5

0.5 defaults new branches to `roost/…` (formerly `codex/roost/…`; existing tasks
keep theirs). It replaces the minibuffer prompts of `roost-new-task` with the
draft buffer; called from Lisp with arguments, it still creates the task
directly. Retired task records are now deleted. Codex tasks started after
upgrading ask for one final hook review.

## 0.4 and 0.3

0.4 added Codex and Pi. 0.3 replaced the 0.2 Pi orchestrator registry.
