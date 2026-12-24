"""The test driver's CI progress must not change which workers finish."""
import contextlib
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import run


class WorkerProgress(unittest.TestCase):
    def test_reports_only_unfinished_workers_on_ci(self):
        with tempfile.TemporaryDirectory() as root:
            log = Path(root) / "worker.log"
            log.write_text("test_finished ... ok\ntest_waiting ... ")
            active = Mock()
            active.poll.side_effect = [None, 1]
            finished = Mock()
            finished.poll.return_value = 0
            out = io.StringIO()
            with patch.dict(os.environ, {"CI": "true"}), \
                    patch.object(run.time, "monotonic", side_effect=[0, 61]), \
                    patch.object(run.time, "sleep"), contextlib.redirect_stdout(out):
                run.wait_for_workers([dict(label="python-0", process=active, log=log),
                                      dict(label="python-1", process=finished)])
            self.assertIn("1 of 2 workers still running", out.getvalue())
            self.assertIn("python-0: test_waiting ...", out.getvalue())
            self.assertNotIn("python-1:", out.getvalue())
            self.assertEqual(active.poll.call_count, 2)
            self.assertEqual(finished.poll.call_count, 2)

    def test_waits_quietly_outside_ci(self):
        first, second = Mock(), Mock()
        out = io.StringIO()
        with patch.dict(os.environ, {"CI": ""}), contextlib.redirect_stdout(out):
            run.wait_for_workers([dict(process=first), dict(process=second)])
        first.wait.assert_called_once_with()
        second.wait.assert_called_once_with()
        self.assertEqual(out.getvalue(), "")
