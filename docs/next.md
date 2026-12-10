# Where Roost could go next

This branch, `claude-next`, holds features Claude built for Clay to try
before any of them reaches main. Each is a branch of its own, cut from
main, with its tests, and merged here. None goes to main except as its own
pull request, once Clay says yes. [The roadmap](roadmap.md) is where the
ideas come from; this page says which were picked, why, and what might come
after.

## The direction

Roost is where you watch, review and steer coding agents from any lab, and
Emacs stays where you work. Agents now run longer on their own, so the time
that counts is less the time spent watching terminals and more the time
spent judging what each one did. Three aims follow:

1. **Judge a merge on evidence, not on the agent's word.** Agents' accounts
   of their own work are often wrong. Roost already shows a pull request's
   checks and review threads; these add what you can check yourself, and
   what tells you which diffs to read closely.
2. **Notice the agent that needs you, including the one that went quiet.**
   A stuck agent waits for nothing, so nothing says it needs you.
3. **Stay free of any one lab.** Every feature here works the same for
   Claude Code, Codex, Pi and OpenCode, from data Roost already has or a
   command you run.

## Built here

- **`next/risky-paths`: a mark for changes to paths you name.**
  `roost-risky-paths` takes `.gitignore` patterns, such as
  `".github/workflows/"`, `"auth/"` or `"*.lock"`, in your configuration
  or a project's `.dir-locals.el`. A task whose changes touch one gets a
  `⚑` beside its name in the sidebar and dashboard, and its panel names the
  paths. With the `±` of a large change, it says which diffs deserve the
  close read. Roost only marks; it merges nothing on it. From the roadmap's
  "Marks for risky changes".
- **`next/quiet-tasks`: `quiet` for an agent long without an event.** A
  working agent that has sent no event for 15 minutes, and for three times
  the longest gap between its events this session, says `quiet`, dim, in
  place of `running`. Going by the task's own gaps spares one whose tests
  always take a while. It doesn't count as waiting. `roost-quiet-after`
  sets the 15 minutes. From the roadmap's "A quiet word for a stalled
  task".
- **`next/check-command`: a check you run, under what a merge rests on.**
  `M-x roost-check` runs a command such as `make test` in a task's
  worktree, in a compilation buffer, over TRAMP on another host. It offers
  `roost-check-command` as the project's primary checkout sets it, not the
  worktree's, which the agent can change, and you confirm it before it
  runs. The task panel then says `✓ make test passed here at 14:02` under
  `Checks`, with its output a click away, and says when the task changed
  since. It is the first piece of "Evidence from someone other than the
  author" under Toward 2027: a result the agent didn't report.

- **`next/waves`: Clay's first steps toward waves, to try in use.** A
  copy of pull request #345's branch, `orchestrated-waves`, brought up to
  date with main; that branch itself is untouched. `a` on an offer starts
  all of a task's offers with one question; a conversation's agent reads
  how the tasks it offered stand with `read_task`; once they have all
  finished, Roost tells the conversation in one line, as a turn you didn't
  type. It is here because whether waves are right is best judged by using
  them for a while, beside the rest. It reached `claude-next` without
  changes, so dropping it later is one revert.

## What might come next

In order, each building on the ones before:

1. **A check that must pass before `m`**, for projects that turn it on:
   `m` refuses, saying why, when the last check failed or the task changed
   since. The result is already in the panel; this makes it a gate you
   chose.
2. **The check in a clean worktree**, at the task's commit, so it judges
   what would merge rather than the agent's working copy, with files it
   left out of Git.
3. **A reviewer from another lab**, read-only, given what you asked for
   rather than the author's account, its findings listed under what a
   merge rests on, after the facts. Any agent Roost supports can review
   any other's work.
4. **Risky paths from CODEOWNERS**, for repositories that keep one, with a
   list of its own of the owners that count.
5. **Usage limits in the sidebar**, so a long run stopped by a plan's limit
   says when it resets.

## Open questions, not built

- **Where waves go from here.** The first steps are built and merged here
  (see `next/waves` above). Still open: does a goal live in Roost's records
  or in an Org entry you already keep? Who decides the next wave, you or
  the conversation? Does it need a helper that keeps running while Emacs
  is closed?
- **A helper that stays running.** Anything that acts while you're away,
  as starting the next wave or telling an agent its pull request failed,
  needs it. It is the largest change to how Roost works, and every model
  in `test/formal` would be redone.
- **Limits in place of a yes.** Letting docs-only or test-only changes
  merge on passing checks reverses "Not planned: merging on green". Worth
  revisiting only once the check before `m` and a reviewer exist and have
  been used for a while.

## Trying it

From a clone of Roost:

```sh
git fetch origin claude-next
git worktree add ../roost-next claude-next
```

Load Roost from `../roost-next` in place of your usual checkout, as in
`(add-to-list 'load-path "~/src/roost-next")`, and restart Emacs; or try it
in an Emacs of its own, as CLAUDE.md's "Trying it for real" says. Then, in
your configuration or a project's `.dir-locals.el`:

```elisp
(setq roost-risky-paths '(".github/workflows/" "*.lock"))
(setq roost-check-command "make test")
```

`M-x roost-check` in a task's panel or terminal runs the check. `quiet`
needs nothing set.

### Trying each feature

- **Risky paths.** Set `roost-risky-paths` to a path a task will touch,
  such as `'("README.md")`, and ask an agent to edit that file. Once it
  has, the task's row shows `⚑` and its panel names the path. Set it back
  to `nil` and the mark goes.
- **Quiet tasks.** Set `roost-quiet-after` to `60` and give an agent a
  long job, such as asking it to run `sleep 300`. After a minute with no
  event, and three times its longest gap so far, its row says `quiet` in
  place of `running`. The next event brings `running` back.
- **Check command.** Set `roost-check-command` to `"make test"` in the
  project's `.dir-locals.el`, then `M-x roost-check` in a task's panel.
  Confirm the command, let it run, and the panel shows the result under
  `Checks`. Change a file in the task and the panel says it changed since.
- **Waves.** Ask a conversation to offer two or three small tasks, then
  press `a` on one of its offers: all of them start after one question.
  When every one has finished, the conversation gets one line saying so.
  This is PR #345's work; that pull request and its branch stay as they
  are.

## How the branches stay in step

Each feature branch starts from main and merges into `claude-next` with a
merge commit, so it can go to main alone. When main moves, `claude-next`
merges it, and a feature branch is brought up to date before its pull
request.
