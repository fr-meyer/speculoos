from __future__ import annotations

import json
import shlex
import stat
import sys
import tempfile
import time
import unittest
from pathlib import Path

from speculoos.lane_execution import LaneError, execute_lane
from speculoos.ritournelle import collect_project_init
from speculoos.task_metadata import canonical_payload_sha256
from tests import test_ritournelle as fixtures


def python(*lines):
    return (sys.executable, "-c", "\n".join(lines))


WRITE = """
from pathlib import Path
Path('src').mkdir(exist_ok=True)
Path('src/first.py').write_text('working')
"""


class LaneExecutionTests(unittest.TestCase):
    def project(self, validation: str | None = None):
        fixture = fixtures.RitournelleProjectInitTests(
            "test_dry_run_is_byte_stable_and_binds_every_identity",
        )
        self.addCleanup(fixture.doCleanups)
        self.repo = fixture.make_repo()
        fresque = fixture.fresque_payload()
        feuilleton = fixture.feuilleton_payload()
        command = validation or shlex.join((
            "python3", "-c", "from pathlib import Path; assert Path('src/first.py').read_text() == 'working'",
        ))
        fresque["tasks"][0]["validation"] = [command]
        feuilleton["episodes"][0]["validation"] = [command]
        for episode in feuilleton["episodes"]:
            episode.update({
                "read_paths": [],
                "exclusive_write_paths": list(episode["allowed_paths"]),
                "generated_namespaces": [], "resource_claims": [],
                "integration_class": "parallel_frontier",
            })
        fixture.commit_payload(self.repo, fixture.fresque_file, fresque)
        fixture.commit_payload(self.repo, fixture.feuilleton_file, feuilleton)
        dry = collect_project_init(fixture.args(self.repo))
        result = collect_project_init(fixture.args(
            self.repo, apply=True, confirmation=dry["facts"]["project_plan_sha256"],
        ))
        self.assertEqual(result["status"], "ok", result["blockers"])
        self.task = result["task_contracts"][0]["payload"]
        self.base = self.task["source"]["head_sha"]
        self.private = self.repo / ".git/speculoos/ritournelle/project"
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.lane = Path(temp.name).resolve() / "lane"
        self.actions = []

    def execute(self, **options):
        kwargs = {
            "workspace": self.lane, "lease_id": "lease-1", "attempt": 1,
            "expires_at": int(time.time()) + 120, "worker_argv": python(WRITE),
            "authorize": lambda action, paths: self.actions.append((action, paths)) is None,
        }
        return execute_lane(self.repo, self.task, **(kwargs | options))

    def test_commit_preserves_dev_and_returns_only_evidence(self):
        self.project()
        result = self.execute(auto_commit=True, worker_argv=python(
            WRITE, "import os", "assert 'HOME' not in os.environ", "print('private stdout')",
        ))
        self.assertTrue(result["worker_stopped"])
        self.assertEqual(result["status"], "committed")
        self.assertEqual(result["changed_paths"], ["src/first.py"])
        self.assertEqual(self.actions[0][0], "prepare_lane")
        self.assertEqual(self.actions[-1], ("commit", ("src/first.py",)))
        self.assertEqual(fixtures.git(self.lane, "rev-parse", "HEAD").stdout.strip(), result["head_sha"])
        self.assertEqual(fixtures.git(self.lane, "rev-parse", "HEAD^").stdout.strip(), self.base)
        self.assertEqual(fixtures.git(self.lane, "status", "--porcelain").stdout, "")
        self.assertEqual(fixtures.git(self.repo, "rev-parse", "HEAD").stdout.strip(), self.base)
        self.assertFalse((self.repo / "src/first.py").exists())
        receipt, = self.private.glob("lane-*.json")
        self.assertEqual(stat.S_IMODE(receipt.stat().st_mode), 0o600)
        saved = json.loads(receipt.read_text())
        self.assertEqual(canonical_payload_sha256(saved), result["receipt_sha256"])
        self.assertNotIn("private stdout", json.dumps([result, saved]))
        self.assertNotIn(str(self.lane), json.dumps([result, saved]))

    def assert_no_commit(self):
        self.assertEqual(fixtures.git(self.lane, "rev-parse", "HEAD").stdout.strip(), self.base)

    def test_validation_only_does_not_stage_or_commit(self):
        self.project()
        result = self.execute()
        self.assertEqual(result["status"], "validated")
        self.assertEqual(result["head_sha"], self.base)
        self.assertNotIn("commit", dict(self.actions))
        self.assert_no_commit()
        self.assertEqual(fixtures.git(self.lane, "diff", "--cached", "--name-only").stdout, "")

    def test_second_wave_uses_only_descendant_of_immutable_source(self):
        self.project()
        previous = fixtures.git(self.repo, "rev-parse", "HEAD^").stdout.strip()
        with self.assertRaises(LaneError):
            self.execute(start_head=previous, auto_commit=True)
        self.assertFalse(self.lane.exists())
        head = fixtures.git(
            self.repo, "commit-tree", "HEAD^{tree}", "-p", self.base, "-m", "Integrated predecessor",
        ).stdout.strip()
        result = self.execute(start_head=head, auto_commit=True)
        self.assertEqual(result["base_sha"], head)
        self.assertEqual(fixtures.git(self.lane, "rev-parse", "HEAD^").stdout.strip(), head)
        self.assertEqual(fixtures.git(self.repo, "rev-parse", "HEAD").stdout.strip(), self.base)

    def test_approval_expiry_shell_and_invalid_contract_all_fail_before_preparation(self):
        self.project()
        for options in (
            {"expires_at": 1},
            {"worker_argv": ("/bin/sh", "-c", "touch sentinel")},
            {"worker_argv": ("python3", "-c", "print(1)")},
            {"auto_commit": "yes"},
            {"timeout_seconds": False},
            {"attempt": True},
            {"lease_id": "../../unknown"},
            {"authorize": lambda *_: False},
            {"workspace": self.repo / "nested"},
            {"workspace": self.lane.parent},
        ):
            with self.subTest(options=options), self.assertRaises(LaneError):
                self.execute(**options)
        self.task["validation"].append("true")
        with self.assertRaises(LaneError):
            self.execute()
        self.assertFalse(self.lane.exists())
        self.assertFalse(list(self.private.glob("lane-*.json")))

    def test_source_drift_and_contract_byte_drift_prevent_launch(self):
        self.project()
        extra = self.repo / "untracked.txt"
        extra.write_text("dirty")
        with self.assertRaisesRegex(LaneError, "source checkout is dirty"):
            self.execute()
        extra.unlink()
        path = self.repo / ".speculoos/task-contracts/project/pr-101-first.yaml"
        path.write_bytes(path.read_bytes() + b"\n")
        with self.assertRaises(LaneError):
            self.execute()
        self.assertFalse(self.lane.exists())

    def test_failed_worker_spends_attempt_even_with_changed_lease_and_workspace(self):
        self.project()
        with self.assertRaisesRegex(LaneError, "worker failed"):
            self.execute(worker_argv=python(WRITE, "raise SystemExit(1)"), auto_commit=True)
        self.assert_no_commit()
        # Simulate separately authorized cleanup in this throwaway Git fixture.
        fixtures.git(self.repo, "worktree", "remove", "--force", str(self.lane))
        fixtures.git(self.repo, "branch", "-D", self.task["branch"])
        with self.assertRaisesRegex(LaneError, "already consumed"):
            self.execute(workspace=self.lane.parent / "retry", lease_id="new-lease")
        self.assertEqual([action for action, _ in self.actions].count("execute_worker"), 1)
        self.assertEqual(len(list(self.private.glob("lane-*.json"))), 1)

    def test_out_of_scope_file_prevents_validation_and_commit(self):
        self.project()
        with self.assertRaisesRegex(LaneError, "outside reserved scope"):
            self.execute(worker_argv=python(WRITE, "Path('src/first.py.bak').touch()"), auto_commit=True)
        self.assert_no_commit()
        self.assertNotIn("validate", dict(self.actions))

    def test_validation_cannot_rewrite_even_an_allowed_file(self):
        self.project(shlex.join(("python3", "-c", "open('src/first.py', 'w').write('new')")))
        with self.assertRaisesRegex(LaneError, "validation changed"):
            self.execute(auto_commit=True)
        self.assert_no_commit()

    def test_failed_validation_prevents_commit(self):
        self.project("python3 -c 'raise SystemExit(2)'")
        with self.assertRaisesRegex(LaneError, "validation failed"):
            self.execute(auto_commit=True)
        self.assert_no_commit()

    def test_receipt_drift_fails_closed(self):
        self.project()

        def authorize(action, _paths):
            if action == "execute_worker":
                receipt, = self.private.glob("lane-*.json")
                receipt.write_text("{}")
            return True

        with self.assertRaisesRegex(LaneError, "receipt drifted"):
            self.execute(auto_commit=True, authorize=authorize)
        self.assertFalse((self.lane / "src/first.py").exists())
        self.assert_no_commit()

    def test_commit_requires_live_approval(self):
        self.project()
        with self.assertRaisesRegex(LaneError, "authorization denied for commit"):
            self.execute(auto_commit=True, authorize=lambda action, _: action != "commit")
        self.assert_no_commit()

    def test_worker_branch_drift_blocks_commit(self):
        self.project()
        with self.assertRaisesRegex(LaneError, "branch or HEAD drifted"):
            self.execute(auto_commit=True, worker_argv=python(
                WRITE, "import subprocess",
                "subprocess.run(['git','switch','--detach'], check=True)",
            ))
        self.assert_no_commit()

    def test_worker_timeout_raises_without_admitting_output(self):
        from speculoos.lane_execution import _run

        with tempfile.TemporaryDirectory() as work, self.assertRaisesRegex(LaneError, "timed out"):
            _run(Path(work), python("import time; time.sleep(15)"), 0.1, "worker", "test")

    def test_untrusted_diagnostic_fields_never_enter_reports(self):
        from speculoos.lane_execution import lane_failure

        error = LaneError("private message", stage="private path", reason="private output")
        self.assertEqual(lane_failure(error), {"stage": "dispatch", "reason": "verification_failed"})

    def test_detached_integration_never_adopts_an_existing_empty_directory(self):
        from speculoos.lane_execution import _add_worktree

        self.project()
        self.lane.mkdir()
        with self.assertRaisesRegex(LaneError, "already claimed"):
            _add_worktree(self.repo, self.lane, self.base)
        self.assertEqual(list(self.lane.iterdir()), [])

    def test_worker_start_callback_is_exact_and_failures_stop_the_worker(self):
        from speculoos.lane_execution import _run

        started = []

        def refuse(task):
            started.append(task)
            raise RuntimeError("private callback failure")

        with tempfile.TemporaryDirectory() as work:
            _run(Path(work), python("pass"), 10, "worker", "first", started.append)
            with self.assertRaisesRegex(LaneError, "start observation failed"):
                _run(Path(work), python("import time; time.sleep(15)"), 10, "worker", "second", refuse)
            self.assertEqual(started, ["first", "second"])
