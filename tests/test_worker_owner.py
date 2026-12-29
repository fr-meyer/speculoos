"""Real dispatch intents, journal and reservation CAS, simulated external producers."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
import hashlib
import json
import os
import unittest
from unittest.mock import patch

from speculoos.task_metadata import canonical_payload_sha256
from speculoos.workboard_dispatch import reconcile_workboard_dispatch
from speculoos.workboard_gateway_reader import AuthenticatedGatewayRead, VerifiedGatewayRunsReader
from speculoos.worker_owner import WorkerAdmission
from tests import test_workboard_durable_correlation as fixtures


class OwnerReader:
    def __init__(self, project, transport):
        self.calls = []
        self.launch_key = project.launch_key
        original = "original-node-launch"
        rearm = hashlib.sha256(f"{original}:admission-rearm:1".encode()).hexdigest()
        admitted = {
            "launchId": rearm, "planHash": "1" * 64, "runId": "node-run",
            "environmentId": "environment", "sessionId": "node-session",
            "ownerEpoch": 3, "placementGeneration": 8,
            "state": "completed", "resultJson": "sensitive-result",
        }
        self.admission = WorkerAdmission(
            receipt_sha256=project.receipt.sha256, launch_key=self.launch_key,
            claim_owner="launch-owner", claim_generation=100, accepted_run_id="host-run-one",
            accepted_session_key="agent:worker:accepted", linked_attempt_id="attempt-new",
            gateway_boot_id=transport.boot_id, worker_namespace=transport.worker_namespace,
            original_launch_id=original, owner_launch_id="warm-physical-launch",
            admitted=admitted,
            predecessors=({
                **admitted, "launchId": original, "planHash": "3" * 64,
                "resultJson": json.dumps({
                    "status": "not-started", "reason": "admission-deadline",
                    "errorText": "private-diagnostic",
                }),
            },),
        )
        self.snapshot = {
            "turn": {
                "turnId": rearm, "ownerLaunchId": "warm-physical-launch",
                "runId": "node-run", "planHash": "1" * 64, "state": "completed",
                "resultJson": "sensitive-result",
            },
            "owner": {
                **admitted, "launchId": "warm-physical-launch", "planHash": "2" * 64,
                "runId": "initial-owner-run", "gatewayNamespace": transport.worker_namespace,
                "state": "running", "bootId": "node-boot",
                "supervisor": {"pid": 11, "startTime": 500},
                "worker": {"pid": 12, "startTime": 501},
                "container": {"engine": "docker", "engineTarget": "f" * 64, "containerId": "e" * 64},
                "workerCleanupMode": "owned-anchor", "workerLineageSettled": False,
            },
        }

    def read_admission(self, launch_key):
        if launch_key != self.launch_key:
            raise AssertionError("looked up the wrong launch")
        return self.admission

    def read_snapshot(self, *, turn_id, owner_launch_id):
        self.calls.append((turn_id, owner_launch_id))
        return deepcopy(self.snapshot)


class OwnerJournalTests(unittest.TestCase):
    def setUp(self):
        self.project = fixtures.WorkboardDurableCorrelationTests()
        self.addCleanup(self.project.doCleanups)
        self.project.setUp()
        self.gateway = AuthenticatedGatewayRead(
            "gateway-boot", "gateway-worker", "token", "sha256:" + "c" * 64, "startup",
        )
        self.reader = VerifiedGatewayRunsReader(container="gateway", image_id=self.gateway.image_id)
        self.runs = self.project.runs()
        self.owner = OwnerReader(self.project, self.gateway)

    def recover(self, *, include_owner=True, **kwargs):
        p = self.project
        with patch.object(
            self.reader, "read_card_runs_with_evidence",
            side_effect=lambda _: (deepcopy(self.runs), self.gateway),
        ):
            return reconcile_workboard_dispatch(
                p.repo, project_id="project", reservation_policy=p.policy,
                reservation_lease_id=p.reservation_lease_id, run_id=p.run_id,
                receipt_directory_fd=p.receipt_fd, reader=self.reader,
                owner_reader=self.owner if include_owner else None, **kwargs,
            )

    def commit(self, **kwargs):
        plan = self.recover(**kwargs)
        self.assertEqual(plan["status"], "planned")
        applied = self.recover(apply=True, confirmation=plan["confirmation"], **kwargs)
        self.assertTrue(applied["written"])
        self.assertFalse(applied["release_authorized"])
        self.assertFalse(applied["worker_output_admitted"])
        self.assertFalse(applied["redispatch_performed"])
        return applied

    def test_authenticated_migration_rearm_warm_worker_and_reopen(self):
        p = self.project
        p.bind(fixtures.RunsReader(p.runs()))
        self.assertFalse(self.commit(include_owner=False)["worker_owner_correlated"])
        self.assertTrue(self.commit()["worker_owner_correlated"])
        saved = p.saved()
        self.assertEqual(saved["schema_version"], "3")
        observation = saved["launch_bindings"][0]["observation"]
        self.assertEqual(observation["gateway"]["boot_id"], "gateway-boot")
        worker = observation["worker"]
        self.assertEqual(worker["rearm_index"], 1)
        self.assertEqual(worker["original_launch_id"], "original-node-launch")
        self.assertEqual(worker["turn_id"], self.owner.admission.admitted["launchId"])
        self.assertEqual(worker["owner_launch_id"], "warm-physical-launch")
        self.assertEqual(self.owner.calls, [(worker["turn_id"], worker["owner_launch_id"])] * 3)
        for private_text in ("private-diagnostic", "sensitive-result", "node-boot", "e" * 64):
            self.assertNotIn(private_text, p.journal_path.read_text())
        p.reserve("expire", "expire-one", 350, lease_id=p.reservation_lease_id)
        self.assertEqual(p.saved()["launch_bindings"], saved["launch_bindings"])
        self.owner.snapshot["owner"].update({"state": "completed", "workerLineageSettled": True})
        p.receipt_fd = os.open(p.receipt_directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        self.addCleanup(os.close, p.receipt_fd)
        replay = self.recover(apply=True)
        self.assertEqual(replay["status"], "replayed")
        self.assertFalse(replay["release_authorized"])
        with self.assertRaisesRegex(ValueError, "verified-stop"):
            p.reserve("release", "release-one", 351, lease_id=p.reservation_lease_id,
                      stop_evidence_sha256="1" * 64)
        self.assertEqual(len(p.writer.dispatched), 1)

    def test_saved_intent_cli_reads_retained_reservation_and_redacts_gateway(self):
        from speculoos.cli import build_parser
        from speculoos.workboard_recovery import collect_recovery
        p = self.project
        args = build_parser().parse_args([
            "ritournelle", "recover", "--repo", str(p.repo), "--project", "project",
            "--container", "gateway", "--image-id", self.gateway.image_id,
            "--run-id", p.run_id, "--receipt-directory", str(p.receipt_directory.resolve()),
            "--reservation-lease", p.reservation_lease_id, "--json",
        ])
        original = p.journal_path.read_bytes()
        with patch.object(VerifiedGatewayRunsReader, "read_card_runs_with_evidence",
                          return_value=(self.runs, self.gateway)):
            with patch.dict(os.environ, {"GIT_DIR": str(p.repo / ".git")}):
                self.assertEqual(collect_recovery(args)["status"], "blocked")
            dry = collect_recovery(args)
            self.assertEqual(dry["status"], "planned", dry)
            args.apply, args.confirmation = True, "0" * 64
            self.assertEqual(collect_recovery(args)["status"], "blocked")
            self.assertEqual(original, p.journal_path.read_bytes())
            args.confirmation = dry["confirmation"]
            applied = collect_recovery(args)
            self.assertTrue(applied["written"])
            self.assertEqual(collect_recovery(args)["status"], "replayed")
            self.assertEqual(len(p.writer.dispatched), 1)
            self.assertNotIn(self.gateway.boot_id, json.dumps(applied))
            self.assertFalse(applied["release_authorized"])

    def test_first_turn_without_rearm_or_container(self):
        admitted = self.owner.admission.admitted
        self.owner.admission = replace(
            self.owner.admission, predecessors=(), original_launch_id=admitted["launchId"],
            owner_launch_id=admitted["launchId"],
        )
        self.owner.snapshot["turn"]["ownerLaunchId"] = admitted["launchId"]
        self.owner.snapshot["owner"].update(admitted)
        del self.owner.snapshot["owner"]["container"]
        self.commit()
        self.owner.snapshot["owner"]["runId"] = "wrong"
        with self.assertRaisesRegex(ValueError, "do not match admission"):
            self.recover()

    def test_unknown_or_cross_bound_observations_never_update_the_journal(self):
        initial = self.project.journal_path.read_bytes()
        original = deepcopy(self.owner.snapshot)
        for side, changes in [
            ("turn", {"turnId": "other"}), ("turn", {"ownerLaunchId": "other"}),
            ("turn", {"runId": "wrong"}), ("turn", {"state": "cancelled"}),
            ("turn", {"planHash": "3" * 64}), ("owner", {"gatewayNamespace": "other"}),
            ("owner", {"ownerEpoch": True}), ("owner", {"placementGeneration": 4}),
            ("owner", {"sessionId": "other"}), ("owner", {"environmentId": "other"}),
            ("owner", {"worker": None}), ("owner", {"worker": {"pid": 12}}),
            ("owner", {"workerCleanupMode": "inferred"}), ("owner", {"workerLineageSettled": 1}),
            ("owner", {"container": {"engine": "docker", "containerId": "e" * 64}}),
            ("owner", {"supervisor": {"pid": True, "startTime": 123}}),
        ]:
            self.owner.snapshot = deepcopy(original)
            self.owner.snapshot[side].update(changes)
            with self.subTest(side=side, changes=changes), self.assertRaises(ValueError):
                self.recover()
        for absent in (None, {"owner": original["owner"]}, {"turn": original["turn"]}):
            self.owner.snapshot = absent
            with self.assertRaises(ValueError):
                self.recover()
        self.assertEqual(self.project.journal_path.read_bytes(), initial)

    def test_genuine_predecessors_and_stable_workboard_admission_are_required(self):
        initial = self.project.journal_path.read_bytes()
        admission = self.owner.admission
        for changes in [
            {"predecessors": ()}, {"predecessors": admission.predecessors * 5},
            {"predecessors": ({**admission.predecessors[0], "resultJson": "{}"},)},
            {"predecessors": ({**admission.predecessors[0], "runId": "replacement"},)},
            {"original_launch_id": "other"}, {"linked_attempt_id": "other"},
            {"accepted_run_id": "other"}, {"accepted_session_key": "other"},
            {"claim_generation": 200}, {"receipt_sha256": "2" * 64},
            {"claim_owner": "other"}, {"worker_namespace": "other"},
            {"gateway_boot_id": "other"}, {"launch_key": "other"},
        ]:
            self.owner.admission = replace(admission, **changes)
            with self.subTest(fields=list(changes)), self.assertRaises(ValueError):
                self.recover()
        self.owner.admission = admission
        self.runs = self.project.runs(current_claim=True)
        with self.assertRaisesRegex(ValueError, "unchanged launch claim"):
            self.recover()
        with self.assertRaisesRegex(ValueError, "verified Gateway"):
            self.project.reconcile(fixtures.RunsReader(self.runs), owner_reader=self.owner)
        self.assertEqual(self.project.journal_path.read_bytes(), initial)

    def test_persisted_pid_birth_container_and_boot_may_not_be_replaced_or_dropped(self):
        self.commit()
        initial = self.project.journal_path.read_bytes()
        original = deepcopy(self.owner.snapshot)
        for path, value in [
            (("worker", "startTime"), 502), (("supervisor", "startTime"), 501),
            (("container", "engineTarget"), "a" * 64), (("container", "engine"), "podman"),
            (("container", "containerId"), "b" * 64),
        ]:
            self.owner.snapshot = deepcopy(original)
            self.owner.snapshot["owner"][path[0]][path[1]] = value
            with self.subTest(path=path), self.assertRaisesRegex(ValueError, "immutable owner"):
                self.recover()
        self.owner.snapshot = original
        with self.assertRaisesRegex(ValueError, "immutable owner"):
            self.recover(include_owner=False)
        with self.assertRaisesRegex(ValueError, "immutable owner"):
            self.project.reconcile(fixtures.RunsReader(self.runs))
        self.gateway = replace(self.gateway, boot_id="other")
        self.owner.admission = replace(self.owner.admission, gateway_boot_id="other")
        with self.assertRaisesRegex(ValueError, "immutable owner"):
            self.recover()
        self.assertEqual(self.project.journal_path.read_bytes(), initial)

    def test_fresh_owner_change_during_apply_aborts_without_a_partial_commit(self):
        initial = self.project.journal_path.read_bytes()
        plan = self.recover()
        replacement = deepcopy(self.owner.snapshot)
        replacement["owner"]["worker"]["startTime"] += 1
        with patch.object(self.owner, "read_snapshot", side_effect=[self.owner.snapshot, replacement]):
            with self.assertRaisesRegex(ValueError, "observation changed before commit"):
                self.recover(apply=True, confirmation=plan["confirmation"])
        self.assertEqual(self.project.journal_path.read_bytes(), initial)

    def test_malformed_rehashed_observation_cannot_enter_the_reservation_reducer(self):
        self.commit()
        project = self.project
        data = json.loads(project.journal_path.read_text())
        saved = data["journal"]["parallel_reservations"]
        bindings = saved["launch_bindings"]
        bindings[0]["observation"]["worker"]["rearm_index"] = 0
        saved["launch_bindings_sha256"] = canonical_payload_sha256({
            "interface": "parallel-launch-bindings-v1", "bindings": bindings,
        })
        project.journal_path.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, "rearm identity changed"):
            project.reserve("expire", "expire-one", 350, lease_id=project.reservation_lease_id)

    def test_local_execution_prevents_parallel_reconciliation(self):
        p = self.project
        data = json.loads(p.journal_path.read_text())
        data["journal"]["local_execution"] = {}
        p.journal_path.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, "local execution owns"):
            self.recover()
        self.assertEqual(self.owner.calls, [])
