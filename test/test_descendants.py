"""Read-only MCP task-tree queries against a real, isolated registry."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from test_remote import SOURCE, roost


class DescendantTools(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = roost.Store(self.temp.name)
        self.root, self.child, self.grandchild, self.sibling, self.other = (
            str(i) * 16 for i in range(1, 6))

    def record(self, task_id, **fields):
        record = dict(id=task_id, name="Task " + task_id[0], status="running",
                      repo="/sample/repo", worktree="/private/worktree", branch="task",
                      baseCommit="a" * 40, socket="main", mayOffer=True,
                      updatedAt="2026-01-01T12:00:00+00:00", startedAt="2026-01-01T11:00:00+00:00")
        record.update(fields)
        self.store.save(record)
        return record

    def offer(self, offer_id, title, **fields):
        return dict(id=offer_id, title=title, brief="PRIVATE BRIEF", **fields)

    def call(self, caller, arguments=None):
        return roost.McpServer(self.store, caller).answer("tools/call", dict(
            name="list_descendants", arguments={} if arguments is None else arguments))

    def result(self, caller):
        response = self.call(caller)
        self.assertNotIn("isError", response)
        return json.loads(response["content"][0]["text"])

    def test_snapshot_only_contains_own_lineage_metadata_and_pending_offers(self):
        # Parent itself has an offer that already became a task, and one
        # still waiting. A separate task's offers and records are private.
        self.record(self.root, name="Parent", integrationBranch="heads/legacy", offers=[
            self.offer("taken", "Start child"), self.offer("waiting", "New work")])
        self.record(self.child, parent=self.root, offer="taken", name="Child",
                    offers=[self.offer("pending", "Grandchild follow-up", project="/sample/other")],
                    request="PRIVATE QUESTION", transcript="PRIVATE TRANSCRIPT",
                    pr=dict(number=12, url="https://github.com/sample/repo/pull/12", state="OPEN",
                            head="PRIVATE HEAD"), turn="to merge")
        self.record(self.grandchild, parent=self.child, name="Grandchild", status="permission",
                    prompt="PRIVATE PROMPT", lastReply="PRIVATE REPLY", repo="/sample/other")
        self.record(self.sibling, parent=self.root, name="Another child", status="ready",
                    seen="2026-01-01T12:00:00+00:00")
        self.record(self.other, name="PRIVATE UNRELATED", offers=[self.offer("other", "PRIVATE OFFER")],
                    integrationBranch="heads/legacy")
        before = {p: p.read_bytes() for p in self.store.tasks_dir.glob("*.json")}
        # A snapshot must not even normalize a legacy integration name
        # by invoking Git, nor touch tmux, transcripts or the forge.
        with patch.object(roost, "execute", side_effect=AssertionError("ran a program")), \
                patch.object(roost, "git", side_effect=AssertionError("ran git")), \
                patch.object(roost, "pane_inventory", side_effect=AssertionError("queried tmux")):
            roost.McpServer(self.store, self.root).answer("initialize", {})
            result = self.result(self.root)
            child_view = self.result(self.child)
        self.assertEqual(result["taskId"], self.root)
        self.assertEqual(result["offers"], [{"id": "waiting", "title": "New work", "project": "/sample/repo"}])
        self.assertFalse(result["truncated"])
        by_id = {row["id"]: row for row in result["descendants"]}
        self.assertEqual(set(by_id), {self.child, self.grandchild, self.sibling})
        self.assertEqual(by_id[self.child]["parent"], self.root)
        self.assertEqual(by_id[self.grandchild]["parent"], self.child)
        self.assertEqual(by_id[self.grandchild]["project"], "/sample/other")
        self.assertEqual(by_id[self.child]["offers"], [
            {"id": "pending", "title": "Grandchild follow-up", "project": "/sample/other"}])
        self.assertEqual(by_id[self.child]["pr"], {
            "number": 12, "url": "https://github.com/sample/repo/pull/12", "state": "OPEN"})
        self.assertTrue(by_id[self.child]["needsAttention"])
        self.assertTrue(by_id[self.grandchild]["needsAttention"])
        self.assertFalse(by_id[self.sibling]["needsAttention"])
        self.assertEqual([row["id"] for row in child_view["descendants"]], [self.grandchild])
        self.assertEqual(child_view["offers"], by_id[self.child]["offers"])
        self.assertNotIn("PRIVATE", json.dumps(result))
        self.assertNotIn("PRIVATE", json.dumps(child_view))
        self.assertEqual(before, {p: p.read_bytes() for p in self.store.tasks_dir.glob("*.json")})

    def test_unknown_or_retired_caller_and_arbitrary_root_are_refused(self):
        self.record(self.root)
        self.record(self.other, name="Unrelated")
        self.assertTrue(self.call(self.root, {"taskId": self.other})["isError"])
        self.assertTrue(self.call(self.root, {"root": self.other})["isError"])
        self.assertTrue(self.call(self.root, [self.other])["isError"])
        self.assertTrue(self.call(self.child)["isError"])
        self.record(self.child, status="retired")
        self.assertTrue(self.call(self.child)["isError"])

    def test_cycles_bad_records_and_missing_intermediate_are_not_traversed(self):
        # A cycle back to the caller must not duplicate the caller. A
        # missing or damaged intermediate does not prove a relationship.
        self.record(self.root, parent=self.child)
        self.record(self.child, parent=self.root)
        self.record(self.grandchild, parent=self.child)
        self.record(self.sibling, parent=self.other)
        self.record(self.other, parent=self.root, name=None)
        self.record("6" * 16, parent={"not": "an id"})
        self.record("7" * 16, parent="8" * 16)
        self.record("9" * 16, parent=self.root, status="retired")
        result = self.result(self.root)
        self.assertEqual([row["id"] for row in result["descendants"]], [self.child, self.grandchild])

    def test_large_tree_is_bounded_and_says_so(self):
        self.record(self.root)
        for i in range(200, 305):
            self.record(f"{i:016x}", parent=self.root)
        result = self.result(self.root)
        self.assertEqual(len(result["descendants"]), 100)
        self.assertTrue(result["truncated"])

    def test_actual_agent_mcp_process_lists_and_calls_tool_without_tmux(self):
        self.record(self.root)
        self.record(self.child, parent=self.root)
        messages = [
            dict(id=1, method="initialize", params=dict(protocolVersion="2025-11-25")),
            dict(id=2, method="tools/list"),
            dict(id=3, method="tools/call", params=dict(name="list_descendants", arguments={})),
            dict(id=4, method="tools/call", params=dict(name="list_descendants", arguments={"taskId": self.child})),
        ]
        ran = subprocess.run([sys.executable, str(SOURCE), "mcp", str(self.store.root), self.root],
                             input="".join(json.dumps(dict(message, jsonrpc="2.0")) + "\n" for message in messages),
                             text=True, capture_output=True, timeout=10)
        self.assertEqual((ran.returncode, ran.stderr), (0, ""))
        replies = {message["id"]: message for message in map(json.loads, ran.stdout.splitlines())}
        self.assertIn("list_descendants", replies[1]["result"]["instructions"])
        tools = {tool["name"]: tool for tool in replies[2]["result"]["tools"]}
        self.assertTrue(tools["list_descendants"]["annotations"]["readOnlyHint"])
        self.assertFalse(tools["list_descendants"]["inputSchema"]["additionalProperties"])
        result = json.loads(replies[3]["result"]["content"][0]["text"])
        self.assertEqual([row["id"] for row in result["descendants"]], [self.child])
        self.assertTrue(replies[4]["result"]["isError"])

    def test_pr_credentials_and_raw_metadata_are_never_returned(self):
        self.record(self.root)
        for url in ("https://user:PRIVATE@github.com/sample/repo/pull/12",
                    "https://github.com/sample/repo/pull/12?token=PRIVATE",
                    "file:///private/PRIVATE", "https://[invalid"):
            with self.subTest(url=url):
                self.record(self.child, parent=self.root, status="ready", lastEvent="Stop",
                            pr=dict(number=12, url=url, state="OPEN", head="PRIVATE"))
                [child] = self.result(self.root)["descendants"]
                self.assertEqual(child["pr"], {"number": 12, "state": "OPEN"})
                self.assertTrue(child["needsAttention"])
                self.assertNotIn("PRIVATE", json.dumps(child))

    def test_all_adapters_can_expose_read_only_tree_when_tools_are_enabled(self):
        task = self.record(self.root, command=["claude"], runId="r", prompt="Look")
        settings = json.loads(Path(roost.claude_hook_settings(self.store, task)).read_text())
        self.assertIn("mcp__roost__list_descendants", settings["permissions"]["allow"])
        settings = json.loads(Path(roost.claude_hook_settings(self.store, dict(task, mayOffer=False))).read_text())
        self.assertNotIn("permissions", settings)
        env = roost.OpenCodeAgent().environment(self.store, task, {})
        self.assertIn("roost_list_descendants", env["ROOST_OPENCODE_TOOLS"].split(","))
        self.assertNotIn("roost_list_descendants",
                         roost.OpenCodeAgent().environment(self.store, dict(task, mayOffer=False), {})["ROOST_OPENCODE_TOOLS"])
        # Codex and Pi use this same server; the instructions and schema
        # are sent by it (and mirrored into Pi's extension).
        for agent in ("codex", "pi", "opencode", "claude"):
            with self.subTest(agent=agent):
                self.assertIn("list_descendants", roost.mcp_instructions(dict(task, agent=agent)))
                self.assertIn("list_descendants", roost.mcp_tool_names(task))
        self.assertIn("list_descendants", roost.mcp_instructions(dict(task, conversation=True)))
