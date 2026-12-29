"""End-to-end local execution. The barrier requires three live child processes."""
import json
import sys
import tempfile
import time
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from speculoos.cli import build_parser
from speculoos.local_supervisor import LocalRun, collect_local_run
from speculoos.policy_envelope import REQUIRED_MANUAL_STOP_GATES
from speculoos.ritournelle import collect_project_init, collect_reducer_step
from speculoos.task_metadata import canonical_payload_sha256
from tests import test_ritournelle as fixture

WORKER = """
import os, sys, time
from pathlib import Path
name, barrier = sys.argv[1], Path(sys.argv[2])
required = int(sys.argv[3]) if len(sys.argv) > 3 else 3
directory = Path('src')
directory.mkdir(exist_ok=True)
if name == 'fourth':
    assert all((directory / (x+'.py')).read_text() == x for x in ('first','second','third'))
else:
    with (barrier / (name+'.started')).open('x') as marker:
        marker.write(str(os.getpid()))
    deadline = time.monotonic() + 45
    while len(list(barrier.glob('*.started'))) < required:
        if time.monotonic() >= deadline:
            raise SystemExit(1)
        time.sleep(0.02)
(directory / (name+'.py')).write_text(name)
"""
CHECK = """
from pathlib import Path
for name in ('first', 'second', 'third'):
    assert Path('src', name+'.py').read_text() == name
"""


class LocalSupervisorTests(unittest.TestCase):
    def project(self, *, dependent=False):
        f = fixture.RitournelleProjectInitTests('test_dry_run_is_byte_stable_and_binds_every_identity')
        self.addCleanup(f.doCleanups)
        self.fixture = f
        self.repo = f.make_repo().resolve()
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        fresque = f.fresque_payload()
        feuilleton = f.feuilleton_payload()
        task = fresque["tasks"][0]
        episode = feuilleton["episodes"][0]
        fresque["tasks"], feuilleton["episodes"] = [], []
        workers = {}
        names = ["first", "second", "third"] + (["fourth"] if dependent else [])
        keys = []
        for index, name in enumerate(names):
            key = f"pr-{101 + index}-{name}"
            workers[key] = [sys.executable, "-c", WORKER, name, str(self.root)]
            paths = [f"src/{name}.py"]
            validation = [f"python3 -c \"from pathlib import Path; assert Path('src/{name}.py').read_text() == '{name}'\""]
            task_copy = dict(deepcopy(task), id=key, allowed_paths=paths, validation=validation)
            episode_copy = dict(
                deepcopy(episode), id=name, task_id=key, allowed_paths=paths, validation=validation,
                exclusive_write_paths=paths, read_paths=[], resource_claims=[], generated_namespaces=[],
                integration_class="parallel_frontier",
                run_location={"strategy": "new-worktree", "branch": "speculoos/" + key},
            )
            if name == "fourth":
                task_copy["depends_on"] = list(keys)
                episode_copy["dependencies"] = names[:3]
            keys.append(key)
            fresque["tasks"].append(task_copy)
            feuilleton["episodes"].append(episode_copy)
        f.commit_payload(self.repo, f.fresque_file, fresque)
        f.commit_payload(self.repo, f.feuilleton_file, feuilleton)
        dry = collect_project_init(f.args(self.repo))
        self.assertEqual(dry["status"], "ok", dry["blockers"])
        plan = dry["facts"]["project_plan_sha256"]
        result = collect_project_init(f.args(self.repo, apply=True, confirmation=plan))
        self.assertEqual(result["status"], "ok", result["blockers"])
        self.base = dry["facts"]["source_head_sha"]
        self.policy = {
            "schema_version": "0.1", "repository": "test/project", "base_branch": "dev",
            "base_head_sha": self.base, "project_plan_sha256": plan,
            "allowed_actions": ["acquire_lease", "prepare_lane", "execute_worker", "validate", "commit"],
            "allowed_paths": ["src"], "max_parallel": 3,
            "budgets": {"max_tasks": 4, "max_attempts": 4, "max_minutes": 15},
            "expires_at": int(time.time()) + 1800, "manual_stop_gates": sorted(REQUIRED_MANUAL_STOP_GATES),
            "model_profile": "local", "executor_profile": "local",
        }
        self.config = {
            "workers": workers, "workspace_root": str(self.root), "auto_commit": True,
            "full_validation": [[sys.executable, "-c", CHECK]],
        }
        self.policy_path, self.config_path = self.root / "policy.json", self.root / "local.json"
        self.policy_path.write_text(json.dumps(self.policy))
        self.config_path.write_text(json.dumps(self.config))
        self.journal = self.repo / ".git/speculoos/ritournelle/project/journal.json"
        self.parser = build_parser()
        self.common = ["ritournelle", "run", "--repo", str(self.repo), "--project", "project", "--json"]
        self.options = ["--repo-slug", "test/project", "--max-attempts", "4",
                        "--policy", str(self.policy_path), "--local-run", str(self.config_path)]

    def collect(self, *extra, control=None):
        options = ["--control", control] if control else self.options
        return collect_local_run(self.parser.parse_args([*self.common, *options, *extra]))

    def apply(self, *extra, control=None):
        confirmation_digest = self.collect(*extra, control=control)["confirmation"]
        return self.collect(*extra, "--apply", "--confirm", confirmation_digest, control=control)

    def test_parallel_barrier_dependent_wave_and_exact_restart(self):
        self.project(dependent=True)
        initial = self.journal.read_bytes()
        plan = self.collect()
        self.assertEqual(self.journal.read_bytes(), initial)
        self.assertEqual(len(plan["selected_task_ids"]), 3)
        result = self.apply()
        self.assertEqual(result["stop_reason"], "review_required", result)
        self.assertEqual(len(result["integrated_task_ids"]), 4)
        self.assertEqual(len({p.read_text() for p in self.root.glob("*.started")}), 3)
        self.assertEqual([len(b["lanes"]) for b in result["batches"]], [3, 1])
        self.assertEqual([b["full_validation_count"] for b in result["batches"]], [1, 1])
        self.assertEqual(result["batches"][0]["candidate_sha"], result["batches"][1]["base_sha"])
        self.assertEqual(fixture.git(self.repo, "rev-parse", "dev").stdout.strip(), self.base)
        self.assertEqual(fixture.git(self.repo, "show", result["candidate_sha"] + ":src/fourth.py").stdout, "fourth")
        final = self.journal.read_bytes()
        restart = self.collect("--apply", "--confirm", plan["confirmation"])
        self.assertFalse(restart["writes"])
        self.assertEqual(restart["started_task_ids"], [])
        self.assertEqual(self.journal.read_bytes(), final)
        self.assertFalse(result["project_advanced"])
        self.assertNotIn(str(self.root), json.dumps(self.collect(control="status")))
        serial = collect_reducer_step(self.fixture.args(self.repo, project_id="project"))
        self.assertIn("parallel reservation journal owns", " ".join(serial["blockers"]))

    def test_crash_does_not_dispatch_twice_and_cancellation_retains_holds(self):
        self.project()
        with patch("speculoos.local_supervisor.ThreadPoolExecutor", side_effect=RuntimeError("lost")), self.assertRaises(RuntimeError):
            self.apply()
        live = self.collect()
        self.assertEqual(live["stop_reason"], "running")
        self.assertEqual(len(live["active_task_ids"]), 3)
        self.assertIsNone(live["confirmation"])
        self.assertEqual(self.apply(control="pause")["active_task_ids"], live["active_task_ids"])
        with self.assertRaises(ValueError):
            self.collect(control="resume")
        stopped = self.apply(control="cancel")
        self.assertEqual(stopped["stop_reason"], "cancelled")
        self.assertEqual(self.collect(control="status")["active_task_ids"], live["active_task_ids"])
        self.assertFalse(list(self.root.glob("*.started")))

    def test_policy_drift_argv_drift_and_stale_confirmation(self):
        self.project()
        initial = self.journal.read_bytes()
        dry = self.collect()
        self.config["workers"]["pr-101-first"] = [sys.executable, "-c", "pass"]
        self.config_path.write_text(json.dumps(self.config))
        with self.assertRaisesRegex(ValueError, "confirmation"):
            self.collect("--apply", "--confirm", dry["confirmation"])
        self.policy["allowed_paths"] = ["docs"]
        self.policy_path.write_text(json.dumps(self.policy))
        with self.assertRaisesRegex(ValueError, "outside policy"):
            self.collect()
        self.assertEqual(initial, self.journal.read_bytes())

    def test_failed_final_validation_never_advances(self):
        self.project()
        self.config["full_validation"] = [[sys.executable, "-c", "raise SystemExit(7)"]]
        self.config_path.write_text(json.dumps(self.config))
        result = self.apply()
        self.assertEqual(result["stop_reason"], "validation_failed", result)
        self.assertFalse(result["integrated_task_ids"])
        self.assertEqual(result["candidate_sha"], self.base)
        self.assertEqual(len(result["active_task_ids"]), 3)
        self.assertIsNone(self.collect()["confirmation"])

    def test_attached_checkout_at_same_sha_preserves_only_the_previous_batch(self):
        self.project(dependent=True)
        self.config["full_validation"].append([sys.executable, "-c", """
from pathlib import Path
import subprocess
if Path('src/fourth.py').exists():
    subprocess.run(['git', 'switch', '-c', 'unexpected-attachment'], check=True)
"""])
        self.config_path.write_text(json.dumps(self.config))
        result = self.apply()
        self.assertEqual(result["stop_reason"], "validation_failed", result)
        self.assertEqual(len(result["integrated_task_ids"]), 3)
        self.assertEqual(len(result["batches"]), 1)
        self.assertEqual(result["candidate_sha"], result["batches"][0]["candidate_sha"])
        self.assertEqual(result["active_task_ids"], ["pr-104-fourth"])
        saved = self.journal.read_bytes()
        replay = self.collect("--apply", "--confirm", "0" * 64)
        self.assertFalse(replay["writes"])
        self.assertFalse(replay["started_task_ids"])
        self.assertEqual(replay["active_task_ids"], result["active_task_ids"])
        self.assertEqual(self.journal.read_bytes(), saved)
        self.assertEqual(fixture.git(self.repo, "rev-parse", "dev").stdout.strip(), self.base)

    def test_live_cancel_stops_an_owned_process_group_and_prevents_replay(self):
        from speculoos.lane_execution import LaneError, _run
        with tempfile.TemporaryDirectory() as work:
            observed = []
            with self.assertRaisesRegex(LaneError, "cancelled"):
                _run(Path(work), (sys.executable, "-c", "import time; time.sleep(15)"),
                     30, "worker", "first", observed.append, lambda: bool(observed))
            self.assertEqual(observed, ["first"])

    def test_pending_stop_or_spent_deadline_never_starts_a_process(self):
        from speculoos.lane_execution import LaneError, _run

        with tempfile.TemporaryDirectory() as work, patch("speculoos.lane_execution.subprocess.Popen") as launch:
            for seconds, stopped in ((30, True), (0, False), (30, None)):
                with self.subTest(seconds=seconds, stopped=stopped), self.assertRaises(LaneError):
                    _run(Path(work), (sys.executable, "-c", "pass"), seconds, "worker", "first",
                         should_stop=lambda stop=stopped: stop)
            launch.assert_not_called()

    def test_no_start_after_process_creation_failure(self):
        self.project()
        with patch("speculoos.local_supervisor.execute_lane", side_effect=OSError("private detail")):
            report = self.apply()
        self.assertEqual(report["started_task_ids"], [])
        self.assertEqual(report["stop_reason"], "uncertain")
        self.assertEqual(len(report["active_task_ids"]), 3)
        self.assertEqual(report["lane_failures"], {
            key: {"stage": "dispatch", "reason": "io_failed"} for key in report["active_task_ids"]
        })
        self.assertEqual(self.collect(control="watch"), self.collect(control="status"))
        self.assertNotIn("private detail", json.dumps(report))
        self.assertNotIn(b"private detail", self.journal.read_bytes())
        journal = json.loads(self.journal.read_bytes())
        state = journal["journal"]["local_execution"]
        state["lane_failures"]["pr-101-first"]["reason"] = "private message"
        del state["seal"]
        state["seal"] = canonical_payload_sha256(state)
        self.journal.write_text(json.dumps(journal))
        with self.assertRaisesRegex(ValueError, "invalid local lane diagnostics"):
            self.collect(control="status")

    def test_contended_third_directory_is_not_adopted_and_all_holds_survive_restart(self):
        self.project()
        for argv in self.config["workers"].values():
            argv.append("2")
        self.config["auto_commit"] = False
        self.config_path.write_text(json.dumps(self.config))
        original = LocalRun.approved
        third = "pr-103-third"
        target = self.root / third

        def race(run, key, action, paths, state):
            allowed = original(run, key, action, paths, state)
            if allowed and key == third and action == "prepare_lane":
                # A different owner claims this path after the last preflight.
                # Git itself would accept the existing empty directory.
                target.mkdir()
            return allowed

        with patch.object(LocalRun, "approved", race):
            result = self.apply()
        self.assertEqual(result["started_task_ids"], ["pr-101-first", "pr-102-second"])
        self.assertEqual(result["stop_reason"], "uncertain")
        self.assertEqual(result["lane_failures"], {
            third: {"stage": "prepare_lane", "reason": "workspace_conflict"},
        })
        self.assertEqual(list(target.iterdir()), [])
        self.assertFalse(fixture.git(self.repo, "branch", "--list", "speculoos/" + third).stdout)
        self.assertEqual(len(list(self.journal.parent.glob("lane-*.json"))), 2)
        self.assertEqual(len(result["active_task_ids"]), 3)
        self.assertFalse(result["integrated_task_ids"])
        saved = self.journal.read_bytes()
        replay = self.collect()
        self.assertEqual(replay["lane_failures"], result["lane_failures"])
        self.assertEqual(replay["active_task_ids"], result["active_task_ids"])
        self.assertEqual(replay["started_task_ids"], [])
        self.assertIsNone(replay["confirmation"])
        self.assertEqual(saved, self.journal.read_bytes())
        self.assertNotIn(str(self.root), json.dumps(result))

    def test_local_command_cannot_attest_provider_profile(self):
        self.project()
        self.policy["model_profile"] = "external"
        self.policy_path.write_text(json.dumps(self.policy))
        with self.assertRaisesRegex(ValueError, "external executor or model"):
            self.collect()
