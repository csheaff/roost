# Roost

[![CI](https://github.com/csheaff/roost/actions/workflows/ci.yml/badge.svg)](https://github.com/csheaff/roost/actions/workflows/ci.yml)
[![OpenSSF Scorecard](https://api.scorecard.dev/projects/github.com/csheaff/roost/badge)](https://scorecard.dev/viewer/?uri=github.com/csheaff/roost)

**Run coding agents side by side in Emacs.** Give each task its own Git branch,
worktree and tmux terminal, locally or over SSH. The sidebar shows who needs
you. Answer in the agent’s own terminal and review the changes in Magit.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/workspace-bezel-dark.png">
  <img src="docs/images/workspace-bezel-light.png" alt="Roost with Bezel. The spending-chart task is selected beside a Ghostel chart and a brief asking whether to subtract refunds or show them separately.">
</picture>

*Illustrative GNU Emacs workspace with optional [Bezel](https://github.com/csheaff/emacs-bezel) styling.
`notes` is on the sample SSH host `dev`. `ledger` and `trails` are local.
[See the same task without Bezel](#roost-without-bezel).*

## One task, start to finish

1. **Start.** Press `C-c r c` in a Git project. Write a prompt or start from a
   region, Org heading or issue. `C-c C-c` sends the [draft](docs/images/roost-new-task.png).
2. **Switch.** `C-c r n` takes you to the next agent waiting for you.
   Agents keep working when you close Emacs.
3. **Catch up.** Check the [optional brief](#the-task-panel) in the right panel.
   Press `a` there for decisions or `C-c r V` for the [conversation](docs/images/roost-read.png).
4. **Review.** Click a changed file for its [diff](docs/images/roost-review.png).
   Mark a line with `;` and send your review with `@`.
5. **Finish.** `C-c r P` opens a pull request. `C-c r m` merges locally
   and retires the task.

See the [dashboard](docs/demo.md#roost-with-and-without-bezel) or watch an agent
[build an interactive page](docs/images/roost-show-page.gif).

## The task panel

The agent can add a [five-line brief](docs/manual.md#where-it-stands) to each
reply. The panel keeps the latest one in view. It’s off by default. To try it,
set `(setopt roost-agent-brief t)` after loading Roost and start a new task.

To understand a change, choose **Walkthrough…** there and add a question. The
agent can show an example you can change beside its terminal. Set up
[agent pages](docs/manual.md#walkthroughs) first.

## Get started

Use Emacs 29.1+, [Ghostel](https://github.com/dakra/ghostel) 0.68.0+ and
[ghostel-tmux](https://github.com/dakra/ghostel-tmux) 0.4.0+. Each host needs
Git, tmux 3.1+, Python 3.9+ and a signed-in agent CLI. Roost supports
[Claude Code](https://claude.com/claude-code), [Codex](https://github.com/openai/codex),
[Pi](https://github.com/earendil-works/pi) and [OpenCode](https://opencode.ai).

In Emacs 30 with MELPA configured, add this to your init file.

```elisp
(use-package ghostel :ensure t)

(use-package ghostel-tmux
  :vc (:url "https://github.com/dakra/ghostel-tmux" :rev :newest))

(use-package roost
  :vc (:url "https://github.com/csheaff/roost" :rev :newest)
  :demand t
  :bind ("C-c r" . roost-dispatch)
  :config
  (roost-watch-mode 1)
  (roost-sidebar-mode 1))
```

Run `M-x roost-doctor` to check your setup. Press `C-c r` for the menu.
The [install guide](docs/manual.md#install) covers Emacs 29, straight.el,
Doom and Evil. See [configuration](docs/manual.md#configuration) for SSH hosts.

You decide what to stage and commit. Roost leaves global agent settings
alone. See [how it works](docs/manual.md#how-it-works) and [what runs where](docs/manual.md#security).

## Roost without Bezel

The same task with standard Emacs styling. [Compare the workspace,
dashboard and task panel side by side](docs/demo.md#roost-with-and-without-bezel).

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/workspace-plain-dark.png">
  <img src="docs/images/workspace-plain-light.png" alt="Roost without Bezel. The same local and remote projects, spending chart, refund question and pull request checks.">
</picture>

[Manual](docs/manual.md) · [Screenshots and demos](docs/demo.md) ·
[Changes](CHANGELOG.md) · [Roadmap](docs/roadmap.md) ·
[Orca comparison](docs/orca-comparison.md) · GPL-3.0-or-later
