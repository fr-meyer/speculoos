"""Three-lane recovery against real private receipts and the canonical journal.

Workboard responses and lost replies are simulated. No worker, provider, live
Gateway, or physical cleanup owner is started or attested by these tests.
"""

from __future__ import annotations

from copy import deepcopy
import json
import multiprocessing
import os
from pathlib import Path
import tempfile
import unittest

from speculoos import ritournelle
from speculoos.conflict_reservations import build_conflict_graph
from speculoos.parallel_reservation_journal import collect_parallel_reservation_step
from speculoos.parallel_reservations import ReservationEvent, ReservationPolicy
from speculoos.ritournelle import collect_project_init
from speculoos.ritournelle_scheduler import SchedulerPolicy, select_ready_frontier
from speculoos.worker_pool import WorkerPoolPolicy, plan_worker_admission
from speculoos.workboard_dispatch import (
    WorkboardDispatchPartialFailure,
    WorkboardDispatchPolicy,
    apply_workboard_dispatch,
    plan_workboard_dispatch,
    reconcile_workboard_dispatch,
)
from speculoos.workboard_receipt import (
    DispatchReceiptContext,
    WorkboardDispatchReplay,
    read_dispatch_intent,
    workboard_launch_key,
)
from tests import test_ritournelle as project_fixtures
from tests import test_workboard_dispatch as dispatch_fixtures


TASKS = ("pr-101-first", "pr-102-second", "pr-103-third")


class SimulatedRunsReader:
    def __init__(self, runs):
        self.runs = runs
        self.cards = []

    def read_card_runs(self, card_id):
        self.cards.append(card_id)
        return deepcopy(self.runs)


class LostThirdReplyWriter(dispatch_fixtures.FakeWriter):
    def dispatch_card(self, payload, *, workspace):
        super().dispatch_card(payload, workspace=workspace)
        if payload["task_id"] == TASKS[2]:
            # The external side observed the request; the caller lost the reply.
            raise TimeoutError("simulated accepted launch reply lost")
        return "observed-" + payload["task_id"]


def recover_in_fresh_process(repo, receipt_dir, lane, confirmation, barrier, output):
    """Reopen the receipt directory rather than inheriting a parent's descriptor."""
    fd = os.open(receipt_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        barrier.wait(timeout=30)
        try:
            result = reconcile_workboard_dispatch(
                Path(repo),
                project_id="project",
                reservation_policy=ReservationPolicy(max_ttl_seconds=300),
                reservation_lease_id=lane["reservation_lease_id"],
                receipt_directory_fd=fd,
                run_id=lane["run_id"],
                reader=SimulatedRunsReader(lane["runs"]),
                apply=True,
                confirmation=confirmation,
            )
            output.put((lane["task_id"], "applied", result))
        except ValueError as exc:
            output.put((lane["task_id"], "blocked", str(exc)))
    finally:
        os.close(fd)


class WorkboardParallelRecoveryTests(unittest.TestCase):
    def setUp(self):
        project = project_fixtures.RitournelleProjectInitTests(
            "test_dry_run_is_byte_stable_and_binds_every_identity",
        )
        self.addCleanup(project.doCleanups)
        self.repo = project.make_repo()
        feuilleton = project.feuilleton_payload()
        third = deepcopy(feuilleton["episodes"][0])
        third.update({
            "id": "third", "task_id": TASKS[2],
            "allowed_paths": ["src/third.py", "tests/test_third.py"],
            "run_location": {
                "strategy": "new-worktree", "branch": "speculoos/" + TASKS[2],
            },
        })
        feuilleton["episodes"].append(third)
        for episode in feuilleton["episodes"]:
            episode.update({
                "dependencies": [], "read_paths": [],
                "exclusive_write_paths": list(episode["allowed_paths"]),
                "generated_namespaces": [], "resource_claims": [],
                "integration_class": "parallel_frontier",
            })
        fresque = project.fresque_payload()
        for task in fresque["tasks"]:
            task["depends_on"] = []
        third_task = deepcopy(fresque["tasks"][0])
        third_task.update({
            "id": TASKS[2], "allowed_paths": third["allowed_paths"],
        })
        fresque["tasks"].append(third_task)
        project.commit_payload(self.repo, project.fresque_file, fresque)
        project.commit_payload(self.repo, project.feuilleton_file, feuilleton)
        dry = collect_project_init(project.args(self.repo))
        self.assertEqual(dry["status"], "ok", dry["blockers"])
        initialized = collect_project_init(project.args(
            self.repo, apply=True, confirmation=dry["facts"]["project_plan_sha256"],
        ))
        self.assertEqual(initialized["status"], "ok", initialized["blockers"])
        self.contracts = [item["payload"] for item in dry["task_contracts"]]
        self.graph = build_conflict_graph(self.contracts)
        self.assertEqual(len(self.graph.tasks), 3)
        self.policy = ReservationPolicy(max_ttl_seconds=300)
        self.journal_path = Path(ritournelle._git_private_path(
            self.repo, ritournelle.JOURNAL_PRIVATE_ROOT / "project" / "journal.json",
        ))
        self.leases = {}
        for task in TASKS:
            acquired = self.reserve(task, "acquire", "reserve-" + task, 100, expires_at=300)
            new_leases = set(acquired["lease_ids"]) - set(self.leases.values())
            self.assertEqual(len(new_leases), 1)
            self.leases[task] = new_leases.pop()
        self.frontier = select_ready_frontier(
            self.contracts, policy=SchedulerPolicy(max_parallel=3),
        )
        self.pool = plan_worker_admission(
            self.frontier, contracts=self.contracts,
            policy=WorkerPoolPolicy(max_workers=3), now=100,
        )
        self.assertEqual(set(self.pool.admitted_task_ids), set(TASKS))
        self.mapping = []
        self.contexts = {}
        self.roots = []
        self.dispatch_fixture = []
        for contract in self.contracts:
            task_id = contract["id"]
            fixture = dispatch_fixtures.WorkboardDispatchTests()
            self.addCleanup(fixture.doCleanups)
            fixture.setUp()
            self.dispatch_fixture.append(fixture)
            launch_path = Path(fixture.launch_paths["task-a"])
            launch = json.loads(launch_path.read_text())
            launch["lane"]["task"] = task_id
            launch["request"]["allowed_paths"] = contract["scope"]["allowed_paths"]
            launch_path.write_text(json.dumps(launch))
            task = next(item for item in self.graph.tasks if item.task_id == task_id)
            self.contexts[task_id] = DispatchReceiptContext(
                "project", task.reservation_id, fixture.launch_fds["task-a"],
            )
            self.roots.append(fixture.workspace_root_fd)
            self.mapping.append({
                "task_id": task_id, "card_id": "card-" + task_id,
                "idempotency_key": "sync-" + task_id,
                "contract_sha256": self.pool.contract_sha256_for(task_id),
                "workspace": fixture.workspace, "workspace_owner": "speculoos",
            })
        receipt_dir = tempfile.TemporaryDirectory(prefix="speculoos-three-lane-receipts-")
        self.addCleanup(receipt_dir.cleanup)
        self.receipt_dir = Path(receipt_dir.name)
        self.receipt_fd = os.open(receipt_dir.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        self.addCleanup(os.close, self.receipt_fd)
        self.dispatch_plan = plan_workboard_dispatch(
            self.pool, card_mappings=self.mapping,
            policy=WorkboardDispatchPolicy(max_dispatch=3, allow_dispatch=True), now=100,
        )
        self.assertEqual(len(self.dispatch_plan.dispatches), 3)
        self.writer = LostThirdReplyWriter()
        self.dispatch_kwargs = {
            "writer": self.writer,
            "policy_authority": self.dispatch_fixture[0].authority_for(self.dispatch_plan),
            "workspace_root_fds": self.roots, "receipt_directory_fd": self.receipt_fd,
            "receipt_contexts": self.contexts, "confirm": True,
        }
        with self.assertRaises(WorkboardDispatchPartialFailure):
            apply_workboard_dispatch(self.dispatch_plan, **self.dispatch_kwargs)
        self.assertEqual(len(self.writer.dispatched), 3)
        self.receipts = {
            item["task_id"]: read_dispatch_intent(
                directory_fd=self.receipt_fd, run_id=item["run_id"],
            )
            for item in self.writer.dispatched
        }
        self.assertEqual(len({item.run_id for item in self.receipts.values()}), 3)
        self.intent_bytes = {
            task: (self.receipt_dir / (receipt.run_id + ".json")).read_bytes()
            for task, receipt in self.receipts.items()
        }

    def reserve(self, task_id, kind, event_id, at, **extra):
        task = next(item for item in self.graph.tasks if item.task_id == task_id)
        event = ReservationEvent(event_id, kind, task_id, task.reservation_id, at, **extra)
        dry = collect_parallel_reservation_step(self.repo, "project", self.policy, event)
        return collect_parallel_reservation_step(
            self.repo, "project", self.policy, event,
            apply=True, confirmation=dry["confirmation"],
        )

    def saved(self):
        return json.loads(self.journal_path.read_text())["journal"]["parallel_reservations"]

    def runs(self, task, *, phase="accepted"):
        key = workboard_launch_key(self.receipts[task])
        requested = "agent:worker:requested-" + task
        launch = {
            "phase": phase, "provisionalRunId": key, "requestedSessionKey": requested,
            "preparedAt": 101, "claimOwnerId": "launch-owner-" + task,
            "claimGeneration": 100,
        }
        run_id, session, attempts = key, requested, []
        if phase == "accepted":
            run_id, session = "host-run-" + task, "agent:worker:accepted-" + task
            launch.update({
                "acceptedAt": 102, "acceptedRunId": run_id, "acceptedSessionKey": session,
            })
            attempts = [{"id": "observed-" + task, "runId": run_id, "sessionKey": session}]
        card = {
            "id": "card-" + task, "status": "running", "runId": run_id,
            "sessionKey": session, "execution": {"runId": run_id, "sessionKey": session},
            "metadata": {"automation": {"launch": launch}, "attempts": attempts},
        }
        return {"card": card, "attempts": attempts}

    def reconcile(self, task, reader=None, **kwargs):
        result = reconcile_workboard_dispatch(
            self.repo, project_id="project", reservation_policy=self.policy,
            reservation_lease_id=self.leases[task],
            receipt_directory_fd=kwargs.pop("receipt_directory_fd", self.receipt_fd),
            run_id=self.receipts[task].run_id,
            reader=reader if reader is not None else SimulatedRunsReader(self.runs(task)),
            **kwargs,
        )
        self.assertTrue(result["correlation_only"])
        for flag in ("authenticated_transport_implemented", "release_authorized",
                     "worker_output_admitted", "redispatch_performed"):
            self.assertFalse(result[flag], flag)
        return result

    def bind(self, task, runs=None):
        reader = SimulatedRunsReader(self.runs(task) if runs is None else runs)
        planned = self.reconcile(task, reader)
        if planned["status"] == "replayed":
            return planned
        return self.reconcile(task, reader, apply=True, confirmation=planned["confirmation"])

    def assert_intents_unchanged(self):
        for task, receipt in self.receipts.items():
            self.assertEqual(
                (self.receipt_dir / (receipt.run_id + ".json")).read_bytes(),
                self.intent_bytes[task],
            )
        self.assertEqual(len(self.writer.dispatched), 3)
        self.assertEqual(self.writer.reconciled, [])

    def test_out_of_order_acceptance_recovers_lost_reply_and_replays_after_restart(self):
        self.bind(TASKS[2], self.runs(TASKS[2], phase="prepared"))
        self.bind(TASKS[1])
        self.bind(TASKS[0])
        self.bind(TASKS[2])
        bindings = self.saved()["launch_bindings"]
        self.assertEqual([item["task_id"] for item in bindings], list(TASKS))
        for binding in bindings:
            task = binding["task_id"]
            self.assertEqual(binding["reservation_lease_id"], self.leases[task])
            self.assertEqual(binding["admission_lease_id"], self.pool.decision_for(task).lease_id)
            self.assertEqual(binding["receipt_sha256"], self.receipts[task].sha256)
            self.assertEqual(binding["accepted_run_id"], "host-run-" + task)
            self.assertEqual(binding["launch_claim_owner_id"], "launch-owner-" + task)
        before = self.journal_path.read_bytes()
        reopened = os.open(self.receipt_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            for task in reversed(TASKS):
                runs = self.runs(task)
                runs["card"]["metadata"]["claim"] = {
                    "ownerId": "replacement-" + task, "claimedAt": 200, "lastHeartbeatAt": 201,
                }
                reader = SimulatedRunsReader(runs)
                replay = self.reconcile(task, reader, receipt_directory_fd=reopened, apply=True)
                self.assertEqual(replay["status"], "replayed")
                self.assertEqual(reader.cards, ["card-" + task])
                self.assertEqual(self.journal_path.read_bytes(), before)
        finally:
            os.close(reopened)
        with self.assertRaises(WorkboardDispatchReplay):
            apply_workboard_dispatch(self.dispatch_plan, **self.dispatch_kwargs)
        self.assert_intents_unchanged()

    def test_three_fresh_processes_contend_then_replan_without_lost_binding(self):
        confirmations = {task: self.reconcile(task)["confirmation"] for task in TASKS}
        context = multiprocessing.get_context("spawn")
        barrier = context.Barrier(3)
        output = context.Queue()
        processes = []
        try:
            for task in TASKS:
                lane = {
                    "task_id": task, "reservation_lease_id": self.leases[task],
                    "run_id": self.receipts[task].run_id, "runs": self.runs(task),
                }
                process = context.Process(target=recover_in_fresh_process, args=(
                    str(self.repo), str(self.receipt_dir), lane,
                    confirmations[task], barrier, output,
                ))
                processes.append(process)
                process.start()
            results = [output.get(timeout=90) for _ in TASKS]
            for process in processes:
                process.join(timeout=10)
                self.assertEqual(process.exitcode, 0)
            self.assertEqual({item[0] for item in results}, set(TASKS))
            applied = [item for item in results if item[1] == "applied"]
            self.assertEqual(len(applied), 1, results)
            self.assertEqual(applied[0][2]["status"], "applied")
            for _, status, detail in results:
                if status == "blocked":
                    self.assertRegex(
                        detail,
                        r"^(parallel launch journal changed during readback|"
                        r"parallel launch apply requires the exact dry-run confirmation|"
                        r"Ritournelle journal update failed: ("
                        r"another Ritournelle project-init transaction is active|"
                        r"Ritournelle private journal changed before apply commit))$",
                    )
            self.assertEqual(len(self.saved()["launch_bindings"]), 1)
            for task in TASKS:
                self.bind(task)
            self.assertEqual(
                {item["task_id"] for item in self.saved()["launch_bindings"]}, set(TASKS),
            )
            before = self.journal_path.read_bytes()
            for task in TASKS:
                self.assertEqual(self.reconcile(task, apply=True)["status"], "replayed")
            self.assertEqual(self.journal_path.read_bytes(), before)
            self.assert_intents_unchanged()
        finally:
            for process in processes:
                if process.is_alive():
                    process.terminate()
                process.join(timeout=10)
            output.close()
            output.join_thread()

    def test_missing_or_wrong_card_preserves_other_lanes_and_all_reservation_holds(self):
        for task in TASKS[:2]:
            self.bind(task)
        before = self.journal_path.read_bytes()
        missing = self.reconcile(TASKS[2], SimulatedRunsReader(None))
        self.assertEqual(missing["status"], "blocked")
        wrong = self.runs(TASKS[0])
        with self.assertRaises(ValueError):
            self.reconcile(TASKS[2], SimulatedRunsReader(wrong))
        self.assertEqual(self.journal_path.read_bytes(), before)
        self.assertEqual(len(self.saved()["launch_bindings"]), 2)
        self.assertEqual(len(self.leases), 3)
        self.bind(TASKS[2])
        self.assertEqual(len(self.saved()["launch_bindings"]), 3)
        self.assert_intents_unchanged()

    def test_three_retry_proposals_stay_blocked_without_verified_stop(self):
        for task in TASKS:
            self.bind(task)
        before = self.journal_path.read_bytes()
        history, observed = [], []
        for task in TASKS:
            decision = self.pool.decision_for(task)
            history.append({
                "task_id": task, "worker_id": "worker-" + task,
                "lease_id": decision.lease_id, "attempt": 1,
                "acquired_at": 100, "lease_expires_at": 300,
                "last_heartbeat_at": 200, "status": "failed", "resources": [],
                "contract_sha256": self.pool.contract_sha256_for(task),
            })
            observed.append({
                "task_id": task, "card_id": "card-" + task,
                "attempt_id": "observed-" + task, "attempt": 1,
                "worker_id": "worker-" + task, "lease_id": decision.lease_id,
                "status": "failed", "session_id": "agent:worker:accepted-" + task,
                "started_at": 100, "last_heartbeat_at": 200,
                "proof_status": "passed", "closeout_status": "closed",
            })
        retry_pool = plan_worker_admission(
            self.frontier, contracts=self.contracts,
            policy=WorkerPoolPolicy(
                max_workers=3, retry_budget=1, backoff_base_seconds=0,
            ),
            now=301, active_attempts=history,
        )
        self.assertEqual(set(retry_pool.admitted_task_ids), set(TASKS))
        for task in TASKS:
            self.assertEqual(retry_pool.decision_for(task).attempt, 2)
        retry = plan_workboard_dispatch(
            retry_pool, card_mappings=self.mapping, observed_attempts=observed,
            policy=WorkboardDispatchPolicy(max_dispatch=3, allow_dispatch=True), now=301,
        )
        self.assertEqual(retry.dispatches, ())
        for task in TASKS:
            operation = retry.operation_for(task)
            self.assertEqual(operation.action, "blocked")
            self.assertEqual(operation.reason, "retry_requires_verified_stop")
            self.assertIn("verified_worker_stop_required", operation.blockers)
        self.assertEqual(self.journal_path.read_bytes(), before)
        self.assert_intents_unchanged()

    def test_expiry_and_post_run_card_states_cannot_release_or_authorize_retry(self):
        for task in TASKS:
            self.bind(task)
        for task in TASKS:
            self.reserve(task, "expire", "expire-" + task, 300, lease_id=self.leases[task])
        before = self.journal_path.read_bytes()
        for task, status in zip(TASKS, ("blocked", "review", "done")):
            runs = self.runs(task)
            runs["card"]["status"] = status
            runs["card"].update({"runId": None, "sessionKey": None, "execution": None})
            self.assertEqual(
                self.reconcile(task, SimulatedRunsReader(runs), apply=True)["status"], "replayed",
            )
            with self.assertRaisesRegex(ValueError, "verified-stop adapter"):
                self.reserve(
                    task, "release", "release-" + task, 301,
                    lease_id=self.leases[task], stop_evidence_sha256="a" * 64,
                )
            with self.assertRaisesRegex(ValueError, "unleased task"):
                self.reserve(task, "acquire", "reacquire-" + task, 301, expires_at=400)
            self.assertEqual(self.journal_path.read_bytes(), before)
        self.assertEqual(len(self.saved()["launch_bindings"]), 3)
        with self.assertRaises(WorkboardDispatchReplay):
            apply_workboard_dispatch(self.dispatch_plan, **self.dispatch_kwargs)
        self.assert_intents_unchanged()


if __name__ == "__main__":
    unittest.main()
