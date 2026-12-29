from __future__ import annotations

from copy import deepcopy
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


from speculoos import ritournelle
from speculoos.conflict_reservations import build_conflict_graph
from speculoos.parallel_reservation_journal import collect_parallel_reservation_step
from speculoos.parallel_reservations import ReservationEvent, ReservationPolicy
from speculoos.ritournelle import collect_project_init
from speculoos.ritournelle_scheduler import SchedulerPolicy, select_ready_frontier
from speculoos.task_metadata import canonical_payload_sha256
from speculoos.worker_pool import AdmissionCandidate, WorkerPoolPolicy, plan_worker_admission
from speculoos.workboard_gateway_reader import VerifiedGatewayRunsReader
from speculoos.workboard_dispatch import (
    WorkboardDispatchPolicy, apply_workboard_dispatch, plan_workboard_dispatch,
    reconcile_workboard_dispatch,
)
from speculoos.workboard_receipt import (
    DispatchReceiptContext, WorkboardDispatchReplay, read_dispatch_intent, workboard_launch_key,
)
from tests import test_ritournelle as project_fixtures
from tests import test_workboard_dispatch as dispatch_fixtures


class RunsReader:
    def __init__(self, runs, before_read=None):
        self.runs = runs
        self.before_read = before_read
        self.cards = []

    def read_card_runs(self, card_id):
        self.cards.append(card_id)
        if self.before_read is not None:
            self.before_read()
        return deepcopy(self.runs)


class WorkboardDurableCorrelationTests(unittest.TestCase):
    def setUp(self):
        project = project_fixtures.RitournelleProjectInitTests(
            "test_dry_run_is_byte_stable_and_binds_every_identity",
        )
        self.addCleanup(project.doCleanups)
        self.repo = project.make_repo()
        feuilleton = project.feuilleton_payload()
        for episode in feuilleton["episodes"]:
            episode.update({
                "read_paths": [], "exclusive_write_paths": list(episode["allowed_paths"]),
                "generated_namespaces": [], "resource_claims": [],
                "integration_class": "parallel_frontier",
            })
        project.commit_payload(self.repo, project.feuilleton_file, feuilleton)
        dry = collect_project_init(project.args(self.repo))
        self.assertEqual(dry["status"], "ok", dry["blockers"])
        applied = collect_project_init(project.args(
            self.repo, apply=True, confirmation=dry["facts"]["project_plan_sha256"],
        ))
        self.assertEqual(applied["status"], "ok", applied["blockers"])
        self.contracts = [item["payload"] for item in dry["task_contracts"]]
        self.graph = build_conflict_graph(self.contracts)
        self.task_id = "pr-101-first"
        self.policy = ReservationPolicy(max_ttl_seconds=300)
        self.journal_path = Path(
            ritournelle._git_private_path(
                self.repo, ritournelle.JOURNAL_PRIVATE_ROOT / "project" / "journal.json",
            )
        )
        task = next(item for item in self.graph.tasks if item.task_id == self.task_id)
        self.reservation_id = task.reservation_id
        acquired = self.reserve("acquire", "reserve-one", 100, expires_at=300)
        self.reservation_lease_id = acquired["lease_ids"][0]
        self.dispatch_fixture = dispatch_fixtures.WorkboardDispatchTests()
        self.addCleanup(self.dispatch_fixture.doCleanups)
        self.dispatch_fixture.setUp()
        launch_path = Path(self.dispatch_fixture.launch_paths["task-a"])
        launch = json.loads(launch_path.read_text())
        launch["lane"]["task"] = self.task_id
        launch["request"]["allowed_paths"] = self.contracts[0]["scope"]["allowed_paths"]
        launch_path.write_text(json.dumps(launch))
        receipt_dir = tempfile.TemporaryDirectory(prefix="speculoos-correlation-receipt-")
        self.addCleanup(receipt_dir.cleanup)
        self.receipt_directory = Path(receipt_dir.name)
        self.receipt_fd = os.open(receipt_dir.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        self.addCleanup(os.close, self.receipt_fd)
        frontier = select_ready_frontier(self.contracts, policy=SchedulerPolicy(max_parallel=1))
        self.pool = plan_worker_admission(
            frontier, contracts=self.contracts, policy=WorkerPoolPolicy(max_workers=1), now=100,
        )
        self.writer = dispatch_fixtures.FakeWriter()
        self.submit(self.pool)

    def submit(self, pool):
        plan = plan_workboard_dispatch(
            pool,
            card_mappings=[{
                "task_id": self.task_id, "card_id": "card-a", "idempotency_key": "sync-one",
                "contract_sha256": pool.contract_sha256_for(self.task_id),
                "workspace": self.dispatch_fixture.workspace, "workspace_owner": "speculoos",
            }],
            policy=WorkboardDispatchPolicy(max_dispatch=1, allow_dispatch=True), now=100,
        )
        self.assertEqual(len(plan.dispatches), 1)
        self.dispatch_plan = plan
        self.dispatch_kwargs = {
            "writer": self.writer, "policy_authority": self.dispatch_fixture.authority_for(plan),
            "workspace_root_fds": [self.dispatch_fixture.workspace_root_fd],
            "receipt_directory_fd": self.receipt_fd,
            "receipt_contexts": {
                self.task_id: DispatchReceiptContext(
                    "project", self.reservation_id, self.dispatch_fixture.launch_fds["task-a"],
                ),
            },
            "confirm": True,
        }
        result = apply_workboard_dispatch(plan, **self.dispatch_kwargs)
        self.assertTrue(result.dispatch_performed)
        self.run_id = self.writer.dispatched[-1]["run_id"]
        self.receipt = read_dispatch_intent(directory_fd=self.receipt_fd, run_id=self.run_id)
        self.launch_key = workboard_launch_key(self.receipt)
        self.admission_lease_id = pool.decision_for(self.task_id).lease_id

    def reserve(self, kind, event_id, at, **extra):
        task_id = extra.pop("task_id", self.task_id)
        task = next(item for item in self.graph.tasks if item.task_id == task_id)
        event = ReservationEvent(event_id, kind, task_id, task.reservation_id, at, **extra)
        dry = collect_parallel_reservation_step(self.repo, "project", self.policy, event)
        return collect_parallel_reservation_step(
            self.repo, "project", self.policy, event,
            apply=True, confirmation=dry["confirmation"],
        )

    def runs(self, phase="accepted", *, actual_run="host-run-one", current_claim=False):
        launch = {
            "phase": phase, "provisionalRunId": self.launch_key,
            "requestedSessionKey": "agent:worker:requested", "preparedAt": 101,
            "claimOwnerId": "launch-owner", "claimGeneration": 100,
        }
        run = self.launch_key
        session = "agent:worker:requested"
        attempts = []
        if phase == "accepted":
            launch.update({"acceptedAt": 102, "acceptedSessionKey": "agent:worker:accepted"})
            if actual_run is not None:
                launch["acceptedRunId"] = actual_run
                run = actual_run
            session = "agent:worker:accepted"
            attempts = [{"id": "attempt-new", "runId": run, "sessionKey": session}]
        if phase == "failed":
            launch["failedAt"] = 102
        metadata = {"automation": {"launch": launch}, "attempts": attempts}
        if current_claim:
            metadata["claim"] = {
                "ownerId": "replacement-owner", "claimedAt": 200, "lastHeartbeatAt": 201,
            }
        card = {
            "id": "card-a", "status": "running", "runId": run, "sessionKey": session,
            "execution": {"runId": run, "sessionKey": session}, "metadata": metadata,
        }
        return {"card": card, "attempts": attempts}

    def reconcile(self, reader, **overrides):
        kwargs = {
            "project_id": "project", "reservation_policy": self.policy,
            "reservation_lease_id": self.reservation_lease_id,
            "receipt_directory_fd": self.receipt_fd, "run_id": self.run_id,
            "reader": reader,
        }
        kwargs.update(overrides)
        result = reconcile_workboard_dispatch(self.repo, **kwargs)
        self.assertTrue(result["correlation_only"])
        self.assertFalse(result["release_authorized"])
        self.assertFalse(result["worker_output_admitted"])
        self.assertFalse(result["redispatch_performed"])
        self.assertFalse(result["authenticated_transport_implemented"])
        return result

    def bind(self, reader):
        dry = self.reconcile(reader)
        self.assertEqual(dry["status"], "planned")
        return self.reconcile(reader, apply=True, confirmation=dry["confirmation"])

    def saved(self):
        return json.loads(self.journal_path.read_text())["journal"]["parallel_reservations"]

    def test_installed_gateway_reader_proves_transport_without_release(self):
        image = "sha256:" + "a" * 64
        namespace = {"bootId": "boot-1", "namespace": "gateway-" + "b" * 32}

        def proof(method, result):
            return {
                "kind": "gateway-verified-read", "method": method,
                "connection": {
                    "server": {"bootId": "boot-1", "connId": "connection-1"},
                    "auth": {"method": "token", "role": "operator",
                             "scopes": ["operator.read"]},
                    "endpointMatch": True, "bootMatch": True,
                },
                "result": result,
            }

        reader = VerifiedGatewayRunsReader(
            container="openclaw-openclaw-gateway-1", image_id=image,
        )
        reader.last_evidence = object()  # A prior caller cannot replace this read's proof.
        with patch.object(reader, "_container_state", side_effect=[
            (image, "2026-09-28T18:47:34Z"),
            (image, "2026-09-28T18:47:34Z"),
        ]), patch.object(reader, "_call", side_effect=[
            namespace,
            proof("gateway.workerNamespace.get", namespace),
            proof("workboard.cards.runs", self.runs()),
        ]):
            result = reconcile_workboard_dispatch(
                self.repo, project_id="project", reservation_policy=self.policy,
                reservation_lease_id=self.reservation_lease_id,
                receipt_directory_fd=self.receipt_fd, run_id=self.run_id,
                reader=reader,
            )
        self.assertEqual(result["status"], "planned")
        self.assertTrue(result["authenticated_transport_implemented"])
        self.assertEqual(result["gateway_readback"]["boot_id"], "boot-1")
        self.assertEqual(
            result["gateway_readback"]["worker_namespace"], namespace["namespace"],
        )
        self.assertFalse(result["release_authorized"])
        self.assertFalse(result["worker_output_admitted"])
        self.assertFalse(result["redispatch_performed"])

    def test_real_dispatch_migrates_v1_preserves_distinct_identities_and_restarts(self):
        before = self.journal_path.read_bytes()
        legacy = self.saved()
        self.assertEqual(legacy["schema_version"], "1")
        reader = RunsReader(self.runs("prepared"))
        planned = self.reconcile(reader)
        self.assertTrue(planned["pending"])
        self.assertEqual(self.journal_path.read_bytes(), before)
        with self.assertRaisesRegex(ValueError, "exact dry-run confirmation"):
            self.reconcile(reader, apply=True, confirmation="0" * 64)
        self.assertEqual(self.journal_path.read_bytes(), before)
        prepared = self.reconcile(reader, apply=True, confirmation=planned["confirmation"])
        self.assertTrue(prepared["pending"])
        migrated = self.saved()
        self.assertEqual(migrated["schema_version"], "2")
        self.assertEqual(migrated["events"], legacy["events"])
        self.assertEqual(migrated["state_sha256"], legacy["state_sha256"])
        accepted = self.bind(RunsReader(self.runs()))
        self.assertFalse(accepted["pending"])
        binding = self.saved()["launch_bindings"][0]
        self.assertNotEqual(binding["reservation_lease_id"], binding["admission_lease_id"])
        self.assertEqual(binding["reservation_lease_id"], self.reservation_lease_id)
        self.assertEqual(binding["admission_lease_id"], self.admission_lease_id)
        self.assertEqual(binding["attempt"], self.pool.decision_for(self.task_id).attempt)
        self.assertNotEqual(binding["task_contract_sha256"], binding["normalized_contract_sha256"])
        self.assertEqual(binding["normalized_contract_sha256"], self.pool.contract_sha256_for(self.task_id))
        self.assertEqual(binding["requested_session_key"], "agent:worker:requested")
        self.assertEqual(binding["prepared_at"], 101)
        self.assertEqual(binding["accepted_at"], 102)
        self.assertEqual(binding["launch_claim_owner_id"], "launch-owner")
        self.assertEqual(binding["launch_claim_generation"], 100)
        self.assertEqual(binding["accepted_run_id"], "host-run-one")
        self.assertEqual(binding["effective_run_id"], "host-run-one")
        bytes_after = self.journal_path.read_bytes()
        fresh_fd = os.open(self.receipt_directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        self.addCleanup(os.close, fresh_fd)
        for current_claim in (False, True):
            reader = RunsReader(self.runs(current_claim=current_claim))
            replay = self.reconcile(reader, receipt_directory_fd=fresh_fd, apply=True)
            self.assertEqual(replay["status"], "replayed")
            self.assertEqual(reader.cards, ["card-a"])
            self.assertEqual(self.journal_path.read_bytes(), bytes_after)
        with self.assertRaises(WorkboardDispatchReplay):
            apply_workboard_dispatch(self.dispatch_plan, **self.dispatch_kwargs)
        self.assertEqual(len(self.writer.dispatched), 1)

    def test_optional_accepted_run_is_preserved_with_explicit_effective_run(self):
        self.bind(RunsReader(self.runs(actual_run=None)))
        binding = self.saved()["launch_bindings"][0]
        self.assertIsNone(binding["accepted_run_id"])
        self.assertEqual(binding["effective_run_id"], self.launch_key)
        before = self.journal_path.read_bytes()
        with self.assertRaisesRegex(ValueError, "immutable binding changed"):
            self.reconcile(RunsReader(self.runs(actual_run=self.launch_key)))
        self.assertEqual(self.journal_path.read_bytes(), before)

    def test_normal_reservation_writes_preserve_bindings_and_expired_hold(self):
        self.bind(RunsReader(self.runs()))
        binding = self.saved()["launch_bindings"]
        self.reserve("renew", "renew-one", 150, lease_id=self.reservation_lease_id, expires_at=350)
        self.reserve("acquire", "reserve-second", 151, task_id="pr-102-second", expires_at=300)
        self.reserve("expire", "expire-one", 350, lease_id=self.reservation_lease_id)
        saved = self.saved()
        self.assertEqual(saved["schema_version"], "2")
        self.assertEqual(saved["launch_bindings"], binding)
        self.assertEqual(saved["launch_bindings_sha256"], canonical_payload_sha256({
            "interface": "parallel-launch-bindings-v1", "bindings": binding,
        }))
        self.assertEqual(self.reconcile(RunsReader(self.runs()))["status"], "replayed")
        with self.assertRaisesRegex(ValueError, "unleased task"):
            self.reserve("acquire", "reacquire-one", 351, expires_at=400)
        with self.assertRaisesRegex(ValueError, "verified-stop adapter"):
            self.reserve("release", "release-one", 351, lease_id=self.reservation_lease_id,
                         stop_evidence_sha256="a" * 64)

    def test_missing_failed_or_legacy_launch_cannot_bind_or_release(self):
        before = self.journal_path.read_bytes()
        legacy = self.runs()
        del legacy["card"]["metadata"]["automation"]["launch"]["claimOwnerId"]
        del legacy["card"]["metadata"]["automation"]["launch"]["claimGeneration"]
        for runs in (None, self.runs("failed"), legacy):
            with self.subTest(runs=runs):
                result = self.reconcile(RunsReader(runs), apply=True, confirmation="0" * 64)
                self.assertEqual(result["status"], "blocked")
                self.assertFalse(result["written"])
                self.assertEqual(self.journal_path.read_bytes(), before)
        malformed = self.runs()
        del malformed["card"]["metadata"]["automation"]["launch"]["claimGeneration"]
        with self.assertRaisesRegex(ValueError, "both fields"):
            self.reconcile(RunsReader(malformed))
        self.assertEqual(self.journal_path.read_bytes(), before)

    def test_existing_binding_rejects_prepared_and_accepted_tuple_drift(self):
        self.bind(RunsReader(self.runs("prepared")))
        before = self.journal_path.read_bytes()
        for field, replacement in (
            ("requestedSessionKey", "agent:worker:other"), ("preparedAt", 100),
            ("claimOwnerId", "other-owner"), ("claimGeneration", 99),
        ):
            runs = self.runs()
            runs["card"]["metadata"]["automation"]["launch"][field] = replacement
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "immutable binding changed"):
                self.reconcile(RunsReader(runs))
            self.assertEqual(self.journal_path.read_bytes(), before)
        self.bind(RunsReader(self.runs()))
        before = self.journal_path.read_bytes()
        changed = self.runs()
        changed["card"]["metadata"]["automation"]["launch"]["acceptedAt"] = 103
        for runs in (self.runs("prepared"), changed, self.runs(actual_run="replacement-run")):
            with self.subTest(runs=runs), self.assertRaisesRegex(ValueError, "immutable binding changed"):
                self.reconcile(RunsReader(runs))
            self.assertEqual(self.journal_path.read_bytes(), before)

    def test_reader_is_required_and_reader_failure_keeps_original_hold(self):
        before = self.journal_path.read_bytes()
        with self.assertRaisesRegex(TypeError, "operational runs reader"):
            self.reconcile(self.runs())
        def unavailable():
            raise OSError("Gateway unavailable")
        with self.assertRaisesRegex(OSError, "Gateway unavailable"):
            self.reconcile(RunsReader(self.runs(), unavailable))
        self.assertEqual(self.journal_path.read_bytes(), before)
        self.assertEqual(len(self.writer.dispatched), 1)

    def test_journal_operations_reject_ambient_checkout_before_readback(self):
        before = self.journal_path.read_bytes()
        reader = RunsReader(self.runs())
        for name in ("GIT_DIR", "GIT_COMMON_DIR", "GIT_WORK_TREE"):
            with self.subTest(name=name), patch.dict(os.environ, {name: str(self.repo / ".git")}):
                with self.assertRaisesRegex(ValueError, "Git context overrides"):
                    self.reconcile(reader)
                with self.assertRaisesRegex(ValueError, "Git context overrides"):
                    self.reserve("renew", "renew-one", 150,
                                 lease_id=self.reservation_lease_id, expires_at=350)
        self.assertEqual(reader.cards, [])
        self.assertEqual(self.journal_path.read_bytes(), before)

    def test_reader_cannot_redirect_the_journal_during_recovery(self):
        before = self.journal_path.read_bytes()
        plan = self.reconcile(RunsReader(self.runs()))

        def change_context():
            os.environ["GIT_DIR"] = str(self.repo / ".git")

        reader = RunsReader(self.runs(), change_context)
        with patch.dict(os.environ), self.assertRaisesRegex(ValueError, "Git context overrides"):
            self.reconcile(reader, apply=True, confirmation=plan["confirmation"])
        self.assertEqual(reader.cards, ["card-a"])
        self.assertEqual(self.journal_path.read_bytes(), before)

    def test_distinct_lease_and_scheduler_contract_identity_are_required(self):
        before = self.journal_path.read_bytes()
        reader = RunsReader(self.runs())
        with self.assertRaisesRegex(ValueError, "retained reservation lease"):
            self.reconcile(reader, reservation_lease_id=self.admission_lease_id)
        self.assertEqual(reader.cards, [])
        candidate = AdmissionCandidate.from_contract(self.contracts[0])
        fallback = plan_worker_admission(
            [candidate.admission_claims_payload()], policy=WorkerPoolPolicy(max_workers=1), now=100,
        )
        self.submit(fallback)  # Actual older iterable-admission dispatch, not a forged JSON receipt.
        self.assertNotEqual(self.receipt.payload["contract_sha256"], candidate.normalized_contract_sha256)
        with self.assertRaisesRegex(ValueError, "source contract identity changed"):
            self.reconcile(RunsReader(self.runs()))
        self.assertEqual(self.journal_path.read_bytes(), before)

    def test_persisted_binding_shape_digest_and_source_identity_are_revalidated(self):
        self.bind(RunsReader(self.runs()))
        good = self.journal_path.read_bytes()
        for field, value, digest_valid in (
            ("receipt_sha256", "b" * 64, False),
            ("reservation_lease_id", "lease-reacquired", True),
            ("normalized_contract_sha256", self.saved()["launch_bindings"][0]["task_contract_sha256"], True),
            ("task_contract_sha256", "c" * 64, True),
            ("intent_run_id", "wb-" + "d" * 40, True),
            ("attempt", True, True),
        ):
            envelope = json.loads(good)
            saved = envelope["journal"]["parallel_reservations"]
            saved["launch_bindings"][0][field] = value
            if digest_valid:
                saved["launch_bindings_sha256"] = canonical_payload_sha256({
                    "interface": "parallel-launch-bindings-v1", "bindings": saved["launch_bindings"],
                })
            self.journal_path.write_text(json.dumps(envelope))
            damaged = self.journal_path.read_bytes()
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.reserve("renew", "renew-after-tamper", 150,
                             lease_id=self.reservation_lease_id, expires_at=350)
            self.assertEqual(self.journal_path.read_bytes(), damaged)
            self.journal_path.write_bytes(good)
        legacy = json.loads(good)
        saved = legacy["journal"]["parallel_reservations"]
        del saved["launch_bindings"]
        del saved["launch_bindings_sha256"]
        saved["schema_version"] = "1"
        saved["state_sha256"] = "0" * 64
        self.journal_path.write_text(json.dumps(legacy))
        damaged = self.journal_path.read_bytes()
        reader = RunsReader(self.runs())
        with self.assertRaisesRegex(ValueError, "state digest mismatch"):
            self.reconcile(reader)
        self.assertEqual(reader.cards, [])
        self.assertEqual(self.journal_path.read_bytes(), damaged)

    def test_source_and_private_intent_drift_during_reader_are_rejected(self):
        envelope = json.loads(self.journal_path.read_text())
        contract_path = self.repo / envelope["task_contracts"][0]["path"]
        receipt_path = self.receipt_directory / (self.run_id + ".json")
        before = self.journal_path.read_bytes()
        for path in (contract_path, receipt_path):
            original = path.read_bytes()
            def drift():
                path.write_bytes(original + b"\n")
            with self.subTest(path=path), self.assertRaises((ValueError, PermissionError)):
                self.reconcile(RunsReader(self.runs(), drift))
            self.assertEqual(self.journal_path.read_bytes(), before)
            path.write_bytes(original)

    def test_competing_canonical_owner_wins_genuine_journal_cas_race(self):
        reader = RunsReader(self.runs())
        planned = self.reconcile(reader)
        original = ritournelle._transactional_replace_journal
        winner = []
        def concurrent_reservation(*args, **kwargs):
            if kwargs.get("before_commit") is not None:
                self.reserve("renew", "race-winner", 150,
                             lease_id=self.reservation_lease_id, expires_at=350)
                winner.append(self.journal_path.read_bytes())
            return original(*args, **kwargs)
        with patch(
            "speculoos.parallel_reservation_journal._transactional_replace_journal",
            side_effect=concurrent_reservation,
        ), self.assertRaisesRegex(ValueError, "changed before apply commit"):
            self.reconcile(reader, apply=True, confirmation=planned["confirmation"])
        self.assertEqual(len(winner), 1)
        self.assertEqual(self.journal_path.read_bytes(), winner[0])
        self.assertNotIn("launch_bindings", self.saved())
        self.assertEqual(self.saved()["events"][-1]["event_id"], "race-winner")

    def test_precommit_owner_rejects_source_and_intent_drift_after_staging(self):
        envelope = json.loads(self.journal_path.read_text())
        contract_path = self.repo / envelope["task_contracts"][0]["path"]
        receipt_path = self.receipt_directory / (self.run_id + ".json")
        before = self.journal_path.read_bytes()
        for path in (contract_path, receipt_path):
            planned = self.reconcile(RunsReader(self.runs()))
            original_bytes = path.read_bytes()
            original_stage = ritournelle._stage_output
            staged = []
            def stage_then_drift(*args, **kwargs):
                result = original_stage(*args, **kwargs)
                staged.append(result)
                if len(staged) == 2:
                    path.write_bytes(original_bytes + b"\n")
                return result
            with self.subTest(path=path), patch(
                "speculoos.ritournelle._stage_output", side_effect=stage_then_drift,
            ), self.assertRaises(ValueError):
                self.reconcile(
                    RunsReader(self.runs()), apply=True, confirmation=planned["confirmation"],
                )
            self.assertEqual(len(staged), 2)
            self.assertEqual(self.journal_path.read_bytes(), before)
            path.write_bytes(original_bytes)
        self.assertEqual(len(self.writer.dispatched), 1)


if __name__ == "__main__":
    unittest.main()
