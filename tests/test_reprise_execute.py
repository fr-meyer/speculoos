from __future__ import annotations

import time
import unittest
from copy import deepcopy

from speculoos.lane_execution import LaneError
from speculoos.reprise_execute import _scope, execute_reprise
from tests import test_lane_execution as lanes
from tests import test_reprise, test_ritournelle


class RepriseExecutionTests(unittest.TestCase):
    def setUp(self):
        fixture = lanes.LaneExecutionTests()
        self.addCleanup(fixture.doCleanups)
        fixture.project()
        self.repo, self.task = fixture.repo, fixture.task
        test_ritournelle.git(self.repo, "branch", self.task["branch"], fixture.base)
        epingles = test_reprise.ReprisePlanTests().epingles_payload()
        epingles["task_id"] = self.task["id"]
        first, second = epingles["findings"]
        first["affected_paths"] = ["src/first.py", "src/not-reserved.py"]
        second.update(status="selected", selected_for_reprise=True)
        self.review = {
            "head_sha": fixture.base, "reviewer": "reviewer", "epingles": epingles,
            "prior_fixes": 0, "max_fixes": 1,
        }
        self.decisions = {"missing-guard": "fix", "stale-doc": "out_of_scope"}
        self.options = {
            "read_verified_review": lambda: self.review,
            "decisions": self.decisions, "fixer": "local-fixer",
            "workspace": fixture.lane, "lease_id": "repair-lease",
            "expires_at": int(time.time()) + 240, "worker_argv": lanes.python(lanes.WRITE),
            "authorize": lambda _, paths: paths == ("src/first.py",),
            "policy_digest": "a" * 64, "executor_profile": "local",
            "model_profile": "local", "auto_commit": True,
        }

    def test_one_fix_revalidates_and_requires_fresh_review(self):
        result = execute_reprise(self.repo, self.task, **self.options)
        self.assertEqual(result["status"], "committed")
        self.assertNotEqual(result["head_sha"], self.review["head_sha"])
        self.assertEqual(result["findings"], {
            "missing-guard": "fixed-pending-verify", "stale-doc": "out_of_scope",
        })
        self.assertTrue(result["fresh_review_required"])
        self.assertFalse(result["review_approved"] or result["publication_authorized"] or result["merge_authorized"])
        with self.assertRaisesRegex(LaneError, "already consumed"):
            execute_reprise(self.repo, self.task, **self.options)

    def test_ambiguous_scope_stale_review_and_exhaustion_fail_closed(self):
        for decisions in ({}, {"missing-guard": "fix"}, dict(self.decisions, **{"stale-doc": "fix"})):
            with self.assertRaises(LaneError):
                _scope(self.task, self.review["epingles"], decisions)
        for patch in ({"reviewer": "LOCAL-FIXER"}, {"prior_fixes": 1}, {"head_sha": "f" * 40}):
            snapshot = deepcopy(self.review) | patch
            options = self.options | {"read_verified_review": lambda value=snapshot: value}
            with self.assertRaises(LaneError):
                execute_reprise(self.repo, self.task, **options)
        self.assertFalse(self.options["workspace"].exists())

    def test_fix_cannot_touch_an_unrelated_file_even_if_the_original_task_allows_it(self):
        self.options["worker_argv"] = lanes.python(
            lanes.WRITE, "Path('tests').mkdir(exist_ok=True)", "Path('tests/test_first.py').touch()",
        )
        self.options["authorize"] = lambda *_: True
        with self.assertRaisesRegex(LaneError, "outside reserved scope"):
            execute_reprise(self.repo, self.task, **self.options)
        workspace = self.options["workspace"]
        self.assertEqual(test_ritournelle.git(workspace, "rev-parse", "HEAD").stdout.strip(),
                         self.review["head_sha"])

    def test_changed_review_during_preparation_blocks_worker_start(self):
        started = []

        def approve(action, _):
            if action == "prepare_lane":
                self.review["head_sha"] = "a" * 40
            return True

        self.options.update(authorize=approve, on_started=started.append)
        with self.assertRaisesRegex(LaneError, "authorization denied"):
            execute_reprise(self.repo, self.task, **self.options)
        self.assertFalse(started)
