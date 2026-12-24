"""Socket discovery safety under missing runner information."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from test_remote import roost


class SocketIdentityAdditional(unittest.TestCase):
    def setUp(self):
        self.task_id = "a" * 16
        self.run_id = "b" * 32
        self.first = "/tmp/one/tmux-1000/main"
        self.second = "/tmp/two/tmux-1000/main"
        self.pane = dict(task=self.task_id, pid=123, dead=False, index=0,
                         session="$0", session_name="roost-task", window="@0")
        self.task = dict(id=self.task_id, runId=self.run_id, socket="main",
                         status="ready", paneId="%0", panePid=123,
                         session="roost-task", name="task")

    def test_live_task_shell_on_nonstandard_socket_blocks_cleanup(self):
        for pinned in (False, True):
            with self.subTest(pinned=pinned), tempfile.TemporaryDirectory() as root:
                store = roost.Store(root)
                task = dict(self.task, repo=root, worktree=root + "/work",
                            branch="task", baseCommit="c" * 40)
                if pinned:
                    task.update(socketPath=self.first, socketRunId=self.run_id)
                store.save(task)
                table = {123: (1, "python"), 456: (1, "-zsh"), 789: (456, "make")}
                env = {456: [("ROOST_TASK_SHELL=" + self.task_id).encode(),
                             b"TMUX=" + os.fsencode(self.second) + b",9,0"]}
                inventories = {self.first: {"%0": self.pane},
                               self.second: {"%1": dict(self.pane, pid=456)}}
                with patch.object(roost, "tmux_path", return_value=self.first), \
                        patch.object(roost, "processes", return_value=table), \
                        patch.object(roost, "task_environment", side_effect=env.get), \
                        patch.object(roost.os, "getsid", side_effect=lambda pid: 456 if pid == 789 else pid), \
                        patch.object(roost, "pane_inventory", side_effect=lambda path: inventories.get(path, {})):
                    record = store.read_to_act_on(self.task_id)
                    with self.assertRaises(roost.RoostError):
                        if pinned:
                            roost.refuse_extra_panes(record, inventories[self.first], store=store)
                        else:
                            roost.locate_legacy_socket(store, record)
                    self.assertIn(self.second, store.read_to_act_on(self.task_id)["alternateSocketPaths"])
                    # The marker is gone, yet the alternate cannot be assumed safe.
                    env.clear()
                    inventories[self.second] = None
                    record = store.read_to_act_on(self.task_id)
                    with self.assertRaises(roost.RoostError):
                        if pinned:
                            roost.refuse_extra_panes(record, inventories[self.first], store=store)
                        else:
                            roost.locate_legacy_socket(store, record)
                    inventories[self.second] = {}
                    record = store.read_to_act_on(self.task_id)
                    if pinned:
                        roost.refuse_extra_panes(record, inventories[self.first], store=store)
                    else:
                        self.assertTrue(roost.locate_legacy_socket(store, record))
                    self.assertNotIn("alternateSocketPaths", store.read_to_act_on(self.task_id))

    def test_unlocated_extra_runner_evidence_survives_retry(self):
        for pinned in (False, True):
            with self.subTest(pinned=pinned), tempfile.TemporaryDirectory() as root:
                store = roost.Store(root)
                task = dict(self.task, repo=root, worktree=root + "/work",
                            branch="task", baseCommit="c" * 40)
                if pinned:
                    task.update(socketPath=self.first, socketRunId=self.run_id)
                store.save(task)
                table = {123: (1, "python"), 456: (1, "extra runner")}
                runners = {self.task_id: {123: self.first, 456: None}}
                inventories = {self.first: {"%0": self.pane}}
                with patch.object(roost, "tmux_path", return_value=self.first), \
                        patch.object(roost, "processes", return_value=table), \
                        patch.object(roost, "task_environment", return_value=None), \
                        patch.object(roost.os, "getsid", side_effect=lambda pid: pid), \
                        patch.object(roost, "task_runners", return_value=runners), \
                        patch.object(roost, "pane_inventory", side_effect=lambda path: inventories.get(path, {})):
                    def guard():
                        record = store.read_to_act_on(self.task_id)
                        if pinned:
                            roost.refuse_extra_panes(record, inventories[self.first], store=store)
                        else:
                            roost.locate_legacy_socket(store, record)
                    with self.assertRaises(roost.RoostError):
                        guard()
                    self.assertTrue(store.read_to_act_on(self.task_id).get("unlocatedAlternateRun"))
                    # It exited, but the old pane may still hold a process.
                    runners[self.task_id].pop(456)
                    table.pop(456)
                    with self.assertRaisesRegex(roost.RoostError, "could not locate"):
                        guard()
                    self.assertTrue(store.read_to_act_on(self.task_id).get("unlocatedAlternateRun"))
                    self.assertNotIn("unlocatedAlternateRun", roost.outgoing(dict(store.read_to_act_on(self.task_id))))

    def test_owned_runner_and_shell_do_not_create_unknown_duplicate(self):
        for pinned in (False, True):
            with self.subTest(pinned=pinned), tempfile.TemporaryDirectory() as root:
                store = roost.Store(root)
                task = dict(self.task, repo=root, worktree=root + "/work",
                            branch="task", baseCommit="c" * 40, shellPaneId="%1")
                if pinned:
                    task.update(socketPath=self.first, socketRunId=self.run_id)
                store.save(task)
                table = {123: (1, "-zsh"), 456: (123, "runner"), 789: (1, "-zsh")}
                env = {789: [("ROOST_TASK_SHELL=" + self.task_id).encode(),
                             b"TMUX=" + os.fsencode(self.first) + b",9,0"]}
                inventory = {"%0": self.pane, "%1": dict(self.pane, pid=789)}
                with patch.object(roost, "tmux_path", return_value=self.first), \
                        patch.object(roost, "processes", return_value=table), \
                        patch.object(roost, "task_environment", side_effect=env.get), \
                        patch.object(roost.os, "getsid", side_effect=lambda pid: 123 if pid == 456 else pid), \
                        patch.object(roost, "task_runners", return_value={self.task_id: {456: None}}), \
                        patch.object(roost, "pane_inventory", return_value=inventory):
                    record = store.read_to_act_on(self.task_id)
                    self.assertTrue(roost.locate_legacy_socket(store, record))
                    roost.refuse_extra_panes(record, inventory, store=store)
                    self.assertNotIn("unlocatedAlternateRun", store.read_to_act_on(self.task_id))

    def test_forget_is_non_destructive_recovery_for_historical_unlocated_run(self):
        for pinned in (False, True):
            with self.subTest(pinned=pinned), tempfile.TemporaryDirectory() as root:
                store = roost.Store(root)
                worktree = Path(root) / "work"
                worktree.mkdir()
                sentinel = worktree / "keep-me"
                sentinel.write_text("work in progress")
                task = dict(self.task, repo="/nonexistent-roost-repo", worktree=str(worktree),
                            branch="task", baseCommit="c" * 40, unlocatedAlternateRun=True)
                if pinned:
                    task.update(socketPath=self.first, socketRunId=self.run_id)
                store.save(task)
                with patch.object(roost, "tmux_path", return_value=self.first), \
                        patch.object(roost, "processes", return_value={1: (0, "init")}), \
                        patch.object(roost, "task_environment", return_value=None), \
                        patch.object(roost, "pane_inventory", return_value={}), \
                        patch.object(roost, "untrash", return_value=[]), \
                        patch.object(roost, "close_panes") as close, \
                        patch.object(roost, "close_others") as others:
                    record = store.read_to_act_on(self.task_id)
                    self.assertEqual(roost.forget(store, record)["status"], "forgotten")
                    self.assertIsNone(store.recorded(self.task_id))
                    self.assertEqual(sentinel.read_text(), "work in progress")
                    close.assert_not_called()
                    if not pinned:
                        others.assert_not_called()
