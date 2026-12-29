from __future__ import annotations

from dataclasses import replace
import json
import os
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from speculoos.worker_pool import WorkerPoolPolicy, plan_worker_admission
from speculoos.workboard_dispatch import (
    WORKBOARD_DISPATCH_ACTION,
    WORKBOARD_RECONCILE_ACTION,
    WorkboardCardMapping,
    WorkboardDispatchPlan,
    WorkboardDispatchPolicy,
    WorkboardDispatchPartialFailure,
    VerifiedWorkspace,
    apply_workboard_dispatch,
    plan_workboard_dispatch,
    workboard_operation_authorization_digest,
)
from speculoos.workboard_receipt import (
    DispatchReceiptContext,
    WorkboardDispatchReplay,
    build_dispatch_intent,
    read_dispatch_intent,
    workboard_launch_key,
)
from speculoos.workboard_readback import inspect_workboard_launch


class FakeWriter:
    def __init__(self) -> None:
        self.dispatched: list[dict[str, object]] = []
        self.reconciled: list[tuple[str, dict[str, object]]] = []
        self.workspaces: list[VerifiedWorkspace | None] = []

    def dispatch_card(
        self,
        payload: dict[str, object],
        *,
        workspace: VerifiedWorkspace | None,
    ) -> str:
        self.dispatched.append(dict(payload))
        self.workspaces.append(workspace)
        return "attempt-new"

    def reconcile_attempt(self, attempt_id: str, payload: dict[str, object]) -> None:
        self.reconciled.append((attempt_id, payload))


class WorkboardDispatchTests(unittest.TestCase):
    def setUp(self) -> None:
        self.pool = plan_worker_admission(
            [
                {
                    "task_id": "task-a",
                    "priority": 3,
                    "queue_position": 1,
                }
            ],
            policy=WorkerPoolPolicy(max_workers=1),
            now=100,
        )
        self.workspace_root_context = tempfile.TemporaryDirectory(
            prefix="speculoos-workspaces-"
        )
        self.addCleanup(self.workspace_root_context.cleanup)
        self.workspace_root = os.path.realpath(self.workspace_root_context.name)
        self.workspace = os.path.join(self.workspace_root, "task-a")
        os.mkdir(self.workspace)
        subprocess.run(["git", "init", "-q", self.workspace], check=True, capture_output=True)
        subprocess.run(
            [
                "git", "-C", self.workspace,
                "-c", "user.name=Speculoos Test",
                "-c", "user.email=speculoos@example.invalid",
                "commit", "--allow-empty", "-qm", "initial",
            ],
            check=True,
            capture_output=True,
        )
        self.workspace_head = subprocess.run(
            ["git", "-C", self.workspace, "rev-parse", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        self.workspace_root_fd = os.open(
            self.workspace_root,
            os.O_RDONLY
            | os.O_DIRECTORY
            | os.O_NOFOLLOW
            | getattr(os, "O_CLOEXEC", 0),
        )
        self.addCleanup(os.close, self.workspace_root_fd)
        self.launch_fds: dict[str, int] = {}
        self.launch_paths: dict[str, str] = {}
        for task_id in ("task-a", "task-b"):
            launch_path = os.path.join(self.workspace_root, f"launch-{task_id}.json")
            launch = {
                "schema_version": "0.1",
                "kind": "manege_compagnon_launch_evidence",
                "status": "launch_ready",
                "launch_id": f"launch-{task_id}",
                "lane": {"task": task_id},
                "head_sha": self.workspace_head,
                "current_head_sha": self.workspace_head,
                "launch_policy": {
                    "launch_authorized": True,
                    "runtime_backend": "cursor-composer",
                    "operator_action_required": True,
                    "external_worker_output_expected": "private_ref_only",
                },
                "executor_profile": {"adapter_key": "cursor-composer"},
                "request": {"allowed_paths": ["src/speculoos"]},
                "private_boundary": {
                    "committed_command_material": False,
                    "transcript": "private_ref_only",
                },
                "safety_boundary": {
                    "launch_evidence_written": True,
                    "branch_pushed": False,
                    "provider_call_performed": False,
                    "pull_request_opened": False,
                    "merge_performed": False,
                    "executor_spawned": False,
                    "host_session_spawned": False,
                    "shell_command_executed": False,
                },
            }
            with open(launch_path, "w", encoding="utf-8") as handle:
                json.dump(launch, handle)
            fd = os.open(launch_path, os.O_RDONLY | os.O_NOFOLLOW)
            self.launch_fds[task_id] = fd
            self.launch_paths[task_id] = launch_path
            self.addCleanup(os.close, fd)
        self.mapping = {
            "task_id": "task-a",
            "card_id": "card-a",
            "idempotency_key": "workboard-sync-key-a",
            "contract_sha256": self.pool.contract_sha256_for("task-a"),
            "workspace": self.workspace,
            "workspace_owner": "speculoos",
        }

    def receipt_args(self, plan: WorkboardDispatchPlan) -> dict[str, object]:
        directory = tempfile.TemporaryDirectory(prefix="speculoos-dispatch-receipts-")
        self.addCleanup(directory.cleanup)
        fd = os.open(directory.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        self.addCleanup(os.close, fd)
        return {
            "receipt_directory_fd": fd,
            "receipt_contexts": {
                operation.task_id: DispatchReceiptContext(
                    project_id="test-project",
                    reservation_id=f"reservation-{operation.task_id}",
                    launch_evidence_fd=self.launch_fds[operation.task_id],
                )
                for operation in plan.dispatches
            },
        }

    def authority_for(
        self,
        plan: WorkboardDispatchPlan,
        *,
        task_ids: set[str] | None = None,
    ) -> dict[str, object]:
        policy_digest = "b" * 64
        operations = [
            operation
            for operation in plan.operations
            if operation.action in {"dispatch", "reconcile"}
            and (task_ids is None or operation.task_id in task_ids)
        ]
        action_by_operation = {
            "dispatch": WORKBOARD_DISPATCH_ACTION,
            "reconcile": WORKBOARD_RECONCILE_ACTION,
        }
        return {
            "policy_digest": policy_digest,
            "allowed_actions": sorted({action_by_operation[item.action] for item in operations}),
            "allowed_operation_digests": [
                workboard_operation_authorization_digest(policy_digest, plan.plan_sha256, item)
                for item in operations
            ],
        }

    def attempt(
        self,
        *,
        status: str = "running",
        proof_status: str = "missing",
        closeout_status: str | None = None,
        last_heartbeat_at: int = 100,
        started_at: int = 100,
        attempt_id: str = "attempt-a",
        attempt: int = 1,
    ) -> dict[str, object]:
        return {
            "task_id": "task-a",
            "card_id": "card-a",
            "attempt_id": attempt_id,
            "attempt": attempt,
            "worker_id": "worker-a",
            "lease_id": "lease-a",
            "status": status,
            "session_id": "session-a",
            "started_at": started_at,
            "last_heartbeat_at": last_heartbeat_at,
            "proof_status": proof_status,
            "closeout_status": closeout_status,
        }

    def test_dispatch_is_policy_gated_and_replay_stable(self) -> None:
        gated = plan_workboard_dispatch(
            self.pool,
            card_mappings=[self.mapping],
            policy=WorkboardDispatchPolicy(max_dispatch=1),
            now=100,
        )
        self.assertEqual(gated.operation_for("task-a").action, "blocked")
        self.assertIn("policy_dispatch_denied", gated.operation_for("task-a").blockers)
        self.assertFalse(gated.dispatch_performed)

        allowed_policy = WorkboardDispatchPolicy(max_dispatch=1, allow_dispatch=True)
        first = plan_workboard_dispatch(self.pool, card_mappings=[self.mapping], policy=allowed_policy, now=100)
        second = plan_workboard_dispatch(self.pool, card_mappings=[self.mapping], policy=allowed_policy, now=100)
        self.assertEqual(first.plan_sha256, second.plan_sha256)
        self.assertEqual(first.dispatches[0].idempotency_key, "workboard-sync-key-a")
        self.assertEqual(first.dispatches[0].payload["workspace"], self.workspace)
        self.assertEqual(first.dispatches[0].payload["attempt"], 1)
        self.assertEqual(
            first.dispatches[0].payload["lease_id"],
            self.pool.decision_for("task-a").lease_id,
        )

    def test_missing_card_and_workspace_are_explicit(self) -> None:
        missing_card = plan_workboard_dispatch(
            self.pool,
            card_mappings=[],
            policy=WorkboardDispatchPolicy(max_dispatch=1, allow_dispatch=True),
            now=100,
        )
        self.assertEqual(missing_card.operation_for("task-a").reason, "missing_card_mapping")

        no_workspace = {**self.mapping, "workspace": ""}
        plan = plan_workboard_dispatch(
            self.pool,
            card_mappings=[no_workspace],
            policy=WorkboardDispatchPolicy(max_dispatch=1, allow_dispatch=True),
            now=100,
        )
        self.assertEqual(plan.operation_for("task-a").reason, "dispatch_gate")
        self.assertIn("existing_workspace_required", plan.operation_for("task-a").blockers)

    def test_running_and_stale_attempts_reconcile_without_dispatch(self) -> None:
        admitted_lease = self.pool.decision_for("task-a").lease_id
        running = plan_workboard_dispatch(
            self.pool,
            card_mappings=[self.mapping],
            observed_attempts=[
                {**self.attempt(), "lease_id": admitted_lease}
            ],
            policy=WorkboardDispatchPolicy(max_dispatch=1, allow_dispatch=True, heartbeat_timeout_seconds=20),
            now=110,
        )
        self.assertEqual(running.operation_for("task-a").reason, "attempt_running")
        self.assertEqual(len(running.dispatches), 0)

        stale = plan_workboard_dispatch(
            self.pool,
            card_mappings=[self.mapping],
            observed_attempts=[
                {
                    **self.attempt(started_at=0, last_heartbeat_at=50),
                    "lease_id": admitted_lease,
                }
            ],
            policy=WorkboardDispatchPolicy(max_dispatch=1, allow_dispatch=True, heartbeat_timeout_seconds=20),
            now=110,
        )
        self.assertEqual(stale.operation_for("task-a").action, "blocked")
        self.assertEqual(stale.operation_for("task-a").reason, "stale_attempt_requires_verified_stop")
        self.assertEqual(stale.reconciliations, ())

    def test_admitted_running_attempt_requires_exact_identity(self) -> None:
        admitted_lease = self.pool.decision_for("task-a").lease_id
        for observations in (
            [{**self.attempt(), "lease_id": "lease-foreign"}],
            [
                self.attempt(
                    status="failed",
                    attempt=1,
                    attempt_id="attempt-1",
                    started_at=80,
                    last_heartbeat_at=90,
                ),
                {
                    **self.attempt(
                        attempt=2,
                        attempt_id="attempt-2",
                        started_at=90,
                    ),
                    "lease_id": admitted_lease,
                },
            ],
        ):
            with self.subTest(observations=observations):
                plan = plan_workboard_dispatch(
                    self.pool,
                    card_mappings=[self.mapping],
                    observed_attempts=observations,
                    policy=WorkboardDispatchPolicy(
                        max_dispatch=1,
                        allow_dispatch=True,
                        heartbeat_timeout_seconds=20,
                    ),
                    now=110,
                )
                operation = plan.operation_for("task-a")
                self.assertEqual(operation.action, "blocked")
                self.assertEqual(
                    operation.reason,
                    "admitted_attempt_identity_mismatch",
                )
                self.assertEqual(plan.reconciliations, ())

    def test_non_admitted_attempt_requires_exact_reconciliation_authority(self) -> None:
        empty_pool = plan_worker_admission(
            [],
            policy=WorkerPoolPolicy(max_workers=1),
            now=110,
        )
        for observation in (
            self.attempt(started_at=0, last_heartbeat_at=50),
            self.attempt(
                status="completed",
                proof_status="passed",
                closeout_status="ready",
            ),
        ):
            with self.subTest(status=observation["status"]):
                unauthorized = plan_workboard_dispatch(
                    empty_pool,
                    card_mappings=[self.mapping],
                    observed_attempts=[observation],
                    policy=WorkboardDispatchPolicy(
                        max_dispatch=1,
                        allow_dispatch=True,
                        heartbeat_timeout_seconds=20,
                    ),
                    now=110,
                )
                operation = unauthorized.operation_for("task-a")
                self.assertEqual(operation.action, "noop")
                self.assertEqual(
                    operation.reason,
                    "attempt_observed_without_reconcile_authority",
                )
                self.assertEqual(unauthorized.reconciliations, ())

        recovery_pool = plan_worker_admission(
            [{"task_id": "task-a", "priority": 3, "queue_position": 1}],
            policy=WorkerPoolPolicy(
                max_workers=1,
                heartbeat_timeout_seconds=20,
            ),
            now=110,
            active_attempts=[
                {
                    "task_id": "task-a",
                    "worker_id": "worker-a",
                    "lease_id": "lease-a",
                    "attempt": 1,
                    "acquired_at": 0,
                    "lease_expires_at": 400,
                    "last_heartbeat_at": 50,
                    "status": "running",
                    "resources": [],
                }
            ],
        )
        wrong_lease = plan_workboard_dispatch(
            recovery_pool,
            card_mappings=[self.mapping],
            observed_attempts=[
                {
                    **self.attempt(started_at=0, last_heartbeat_at=50),
                    "lease_id": "lease-other",
                }
            ],
            policy=WorkboardDispatchPolicy(
                max_dispatch=1,
                allow_dispatch=True,
                heartbeat_timeout_seconds=20,
            ),
            now=110,
        )
        self.assertEqual(wrong_lease.operation_for("task-a").action, "noop")
        self.assertEqual(
            wrong_lease.operation_for("task-a").reason,
            "attempt_observed_without_reconcile_authority",
        )

        unrelated_proposal_pool = replace(
            recovery_pool,
            recovery_proposals=(
                replace(recovery_pool.recovery_proposals[0], task_id="task-other"),
            ),
        )
        unrelated_proposal = plan_workboard_dispatch(
            unrelated_proposal_pool,
            card_mappings=[self.mapping],
            observed_attempts=[
                self.attempt(started_at=0, last_heartbeat_at=50)
            ],
            policy=WorkboardDispatchPolicy(
                max_dispatch=1,
                allow_dispatch=True,
                heartbeat_timeout_seconds=20,
            ),
            now=110,
        )
        self.assertEqual(unrelated_proposal.operation_for("task-a").action, "noop")
        self.assertEqual(
            unrelated_proposal.operation_for("task-a").reason,
            "attempt_observed_without_reconcile_authority",
        )

        authorized = plan_workboard_dispatch(
            recovery_pool,
            card_mappings=[self.mapping],
            observed_attempts=[
                self.attempt(started_at=0, last_heartbeat_at=50)
            ],
            policy=WorkboardDispatchPolicy(
                max_dispatch=1,
                allow_dispatch=True,
                heartbeat_timeout_seconds=20,
            ),
            now=110,
        )
        self.assertEqual(authorized.operation_for("task-a").action, "blocked")
        self.assertEqual(authorized.operation_for("task-a").reason, "stale_attempt_requires_verified_stop")

    def test_terminal_attempt_requires_verified_stop_before_retry(self) -> None:
        previous_decision = self.pool.decision_for("task-a")
        observed_failed = {
            **self.attempt(
                status="failed",
                started_at=80,
                last_heartbeat_at=90,
            ),
            "lease_id": previous_decision.lease_id,
        }
        unretried = plan_workboard_dispatch(
            self.pool,
            card_mappings=[self.mapping],
            observed_attempts=[observed_failed],
            policy=WorkboardDispatchPolicy(max_dispatch=1, allow_dispatch=True),
            now=110,
        )
        self.assertEqual(unretried.operation_for("task-a").action, "noop")
        self.assertEqual(unretried.operation_for("task-a").reason, "terminal_attempt")

        retry_pool = plan_worker_admission(
            [
                {
                    "task_id": "task-a",
                    "priority": 3,
                    "queue_position": 1,
                }
            ],
            policy=WorkerPoolPolicy(max_workers=1, retry_budget=1, backoff_base_seconds=0),
            now=110,
            active_attempts=[
                {
                    "task_id": "task-a",
                    "worker_id": "worker-a",
                    "lease_id": previous_decision.lease_id,
                    "attempt": 1,
                    "acquired_at": 80,
                    "lease_expires_at": 100,
                    "last_heartbeat_at": 90,
                    "status": "failed",
                    "resources": [],
                    "contract_sha256": self.pool.contract_sha256_for("task-a"),
                }
            ],
        )
        retry_mapping = {
            **self.mapping,
            "contract_sha256": retry_pool.contract_sha256_for("task-a"),
        }
        retry = plan_workboard_dispatch(
            retry_pool,
            card_mappings=[retry_mapping],
            observed_attempts=[observed_failed],
            policy=WorkboardDispatchPolicy(max_dispatch=1, allow_dispatch=True),
            now=110,
        )
        operation = retry.operation_for("task-a")
        self.assertEqual(operation.action, "blocked")
        self.assertEqual(operation.reason, "retry_requires_verified_stop")
        self.assertEqual(retry.dispatches, ())
        self.assertIn("verified_worker_stop_required", operation.blockers)

    def test_proof_and_closeout_gates_are_explicit(self) -> None:
        missing = plan_workboard_dispatch(
            self.pool,
            card_mappings=[self.mapping],
            observed_attempts=[self.attempt(status="completed", proof_status="missing")],
            policy=WorkboardDispatchPolicy(max_dispatch=1, allow_dispatch=True),
            now=110,
        )
        self.assertEqual(missing.operation_for("task-a").reason, "proof_missing")

        failed = plan_workboard_dispatch(
            self.pool,
            card_mappings=[self.mapping],
            observed_attempts=[self.attempt(status="completed", proof_status="failed")],
            policy=WorkboardDispatchPolicy(max_dispatch=1, allow_dispatch=True),
            now=110,
        )
        self.assertEqual(failed.operation_for("task-a").reason, "proof_failed")

        closeout = plan_workboard_dispatch(
            self.pool,
            card_mappings=[self.mapping],
            observed_attempts=[self.attempt(status="completed", proof_status="passed", closeout_status="ready")],
            policy=WorkboardDispatchPolicy(max_dispatch=1, allow_dispatch=True),
            now=110,
        )
        self.assertEqual(closeout.operation_for("task-a").reason, "admission_required_before_closeout")
        self.assertEqual(closeout.reconciliations, ())
        claimed_closed = plan_workboard_dispatch(
            self.pool,
            card_mappings=[self.mapping],
            observed_attempts=[self.attempt(status="completed", proof_status="passed", closeout_status="closed")],
            policy=WorkboardDispatchPolicy(max_dispatch=1, allow_dispatch=True),
            now=110,
        )
        self.assertEqual(claimed_closed.operation_for("task-a").action, "blocked")
        self.assertEqual(claimed_closed.operation_for("task-a").reason, "admission_required_before_closeout")

    def test_duplicate_attempts_and_card_identity_drift_fail_closed(self) -> None:
        duplicate = plan_workboard_dispatch(
            self.pool,
            card_mappings=[self.mapping],
            observed_attempts=[
                self.attempt(attempt_id="attempt-a"),
                {
                    **self.attempt(attempt_id="attempt-b"),
                    "lease_id": "lease-b",
                },
            ],
            policy=WorkboardDispatchPolicy(max_dispatch=1, allow_dispatch=True),
            now=110,
        )
        self.assertEqual(duplicate.operation_for("task-a").reason, "duplicate_attempt")
        self.assertIn("attempt:attempt-b", duplicate.operation_for("task-a").blockers)

        drift = plan_workboard_dispatch(
            self.pool,
            card_mappings=[self.mapping],
            observed_attempts=[{**self.attempt(), "card_id": "card-other"}],
            policy=WorkboardDispatchPolicy(max_dispatch=1, allow_dispatch=True),
            now=110,
        )
        self.assertEqual(drift.operation_for("task-a").reason, "card_identity_mismatch")

        with self.assertRaisesRegex(ValueError, "timestamps are inconsistent"):
            plan_workboard_dispatch(
                self.pool,
                card_mappings=[self.mapping],
                observed_attempts=[{**self.attempt(), "started_at": 101, "last_heartbeat_at": 100}],
                policy=WorkboardDispatchPolicy(max_dispatch=1, allow_dispatch=True),
                now=110,
            )

        with self.assertRaisesRegex(ValueError, "cannot be in the future"):
            plan_workboard_dispatch(
                self.pool,
                card_mappings=[self.mapping],
                observed_attempts=[{**self.attempt(), "last_heartbeat_at": 111}],
                policy=WorkboardDispatchPolicy(max_dispatch=1, allow_dispatch=True),
                now=110,
            )

    def test_global_and_non_adjacent_lease_reuse_fail_closed(self) -> None:
        pool = plan_worker_admission(
            [
                {
                    "task_id": "task-a",
                    "priority": 3,
                    "queue_position": 1,
                },
                {
                    "task_id": "task-b",
                    "priority": 2,
                    "queue_position": 2,
                },
            ],
            policy=WorkerPoolPolicy(max_workers=2),
            now=100,
        )
        mappings = [
            {
                **self.mapping,
                "contract_sha256": pool.contract_sha256_for("task-a"),
            },
            {
                **self.mapping,
                "task_id": "task-b",
                "card_id": "card-b",
                "idempotency_key": "workboard-sync-key-b",
                "contract_sha256": pool.contract_sha256_for("task-b"),
            },
        ]
        cross_task = plan_workboard_dispatch(
            pool,
            card_mappings=mappings,
            observed_attempts=[
                {
                    **self.attempt(attempt_id="attempt-a"),
                    "lease_id": "lease-shared",
                },
                {
                    **self.attempt(attempt_id="attempt-b"),
                    "task_id": "task-b",
                    "card_id": "card-b",
                    "worker_id": "worker-b",
                    "lease_id": "lease-shared",
                },
            ],
            policy=WorkboardDispatchPolicy(max_dispatch=2, allow_dispatch=True),
            now=110,
        )
        for task_id in ("task-a", "task-b"):
            operation = cross_task.operation_for(task_id)
            self.assertEqual(operation.reason, "duplicate_lease")
            self.assertIn("duplicate_lease:lease-shared", operation.blockers)

        non_adjacent = plan_workboard_dispatch(
            self.pool,
            card_mappings=[self.mapping],
            observed_attempts=[
                {
                    **self.attempt(
                        status="failed", attempt=1, attempt_id="attempt-a", started_at=10, last_heartbeat_at=20
                    ),
                    "lease_id": "lease-reused",
                },
                {
                    **self.attempt(
                        status="cancelled", attempt=2, attempt_id="attempt-b", started_at=30, last_heartbeat_at=40
                    ),
                    "lease_id": "lease-middle",
                },
                {
                    **self.attempt(
                        attempt=3, attempt_id="attempt-c", started_at=50, last_heartbeat_at=60
                    ),
                    "lease_id": "lease-reused",
                },
            ],
            policy=WorkboardDispatchPolicy(max_dispatch=1, allow_dispatch=True),
            now=110,
        )
        operation = non_adjacent.operation_for("task-a")
        self.assertEqual(operation.reason, "duplicate_lease")
        self.assertIn("duplicate_lease:lease-reused", operation.blockers)

    def test_sequential_terminal_history_uses_latest_attempt(self) -> None:
        prior = {
            **self.attempt(
                status="failed",
                started_at=80,
                last_heartbeat_at=90,
                attempt_id="attempt-a",
                attempt=1,
            ),
            "lease_id": "lease-a",
        }
        latest = {
            **self.attempt(
                status="completed",
                proof_status="passed",
                closeout_status="ready",
                started_at=100,
                last_heartbeat_at=105,
                attempt_id="attempt-b",
                attempt=2,
            ),
            "lease_id": "lease-b",
        }
        plan = plan_workboard_dispatch(
            self.pool,
            card_mappings=[self.mapping],
            observed_attempts=[latest, prior],
            policy=WorkboardDispatchPolicy(max_dispatch=1, allow_dispatch=True),
            now=110,
        )
        operation = plan.operation_for("task-a")
        self.assertEqual(operation.reason, "admission_required_before_closeout")
        self.assertEqual(operation.attempt_id, "attempt-b")

        conflict = plan_workboard_dispatch(
            self.pool,
            card_mappings=[self.mapping],
            observed_attempts=[{**prior, "status": "running"}, latest],
            policy=WorkboardDispatchPolicy(max_dispatch=1, allow_dispatch=True),
            now=110,
        )
        self.assertEqual(conflict.operation_for("task-a").reason, "duplicate_attempt")
        self.assertIn(
            "prior_attempt_not_retryable:attempt-a:running",
            conflict.operation_for("task-a").blockers,
        )

    def test_mapping_contract_must_match_admitted_contract(self) -> None:
        plan = plan_workboard_dispatch(
            self.pool,
            card_mappings=[{**self.mapping, "contract_sha256": "c" * 64}],
            policy=WorkboardDispatchPolicy(max_dispatch=1, allow_dispatch=True),
            now=100,
        )
        operation = plan.operation_for("task-a")
        self.assertEqual(operation.reason, "contract_identity_mismatch")
        self.assertIn(
            "expected_contract:" + self.pool.contract_sha256_for("task-a"), operation.blockers
        )
        self.assertEqual(plan.dispatches, ())

    def test_apply_requires_confirmation_and_policy_authority(self) -> None:
        plan = plan_workboard_dispatch(
            self.pool,
            card_mappings=[self.mapping],
            policy=WorkboardDispatchPolicy(max_dispatch=1, allow_dispatch=True),
            now=100,
        )
        writer = FakeWriter()
        reconcile_only = {
            "policy_digest": "b" * 64,
            "allowed_actions": [WORKBOARD_RECONCILE_ACTION],
            "allowed_operation_digests": [],
        }
        with self.assertRaises(PermissionError):
            apply_workboard_dispatch(plan, writer=writer, policy_authority=reconcile_only, confirm=False)
        with self.assertRaisesRegex(PermissionError, "workboard_dispatch"):
            apply_workboard_dispatch(plan, writer=writer, policy_authority=reconcile_only, confirm=True)
        self.assertEqual(writer.dispatched, [])

        dispatch_authority = self.authority_for(plan)
        result = apply_workboard_dispatch(
            plan,
            writer=writer,
            policy_authority=dispatch_authority,
            workspace_root_fds=[self.workspace_root_fd],
            **self.receipt_args(plan),
            confirm=True,
        )
        self.assertEqual(result.dispatched_attempt_ids, ("attempt-new",))
        self.assertTrue(result.dispatch_performed)
        self.assertEqual(writer.dispatched[0]["card_id"], "card-a")
        self.assertEqual(writer.workspaces[0].requested_path, self.workspace)
        self.assertEqual(writer.dispatched[0]["workspace"], writer.workspaces[0].descriptor_path)
        self.assertEqual(
            writer.dispatched[0]["workspace_identity"], writer.workspaces[0].canonical_payload
        )

        tampered = plan.__class__(
            operations=tuple(
                operation if operation.task_id != "task-a" else operation.__class__(
                    task_id=operation.task_id,
                    action=operation.action,
                    reason=operation.reason,
                    blockers=operation.blockers,
                    card_id=operation.card_id,
                    attempt_id=operation.attempt_id,
                    idempotency_key=operation.idempotency_key,
                    payload={**(operation.payload or {}), "workspace": "/tampered"},
                )
                for operation in plan.operations
            ),
            policy=plan.policy,
            frontier_sha256=plan.frontier_sha256,
            plan_sha256=plan.plan_sha256,
            dispatch_allowed=plan.dispatch_allowed,
        )
        with self.assertRaisesRegex(RuntimeError, "integrity mismatch"):
            apply_workboard_dispatch(tampered, writer=FakeWriter(), policy_authority=dispatch_authority, confirm=True)

        denied = {
            "policy_digest": "b" * 64,
            "allowed_actions": [],
            "allowed_operation_digests": [],
        }
        with self.assertRaises(PermissionError):
            apply_workboard_dispatch(plan, writer=FakeWriter(), policy_authority=denied, confirm=True)

        other_plan = plan_workboard_dispatch(
            self.pool,
            card_mappings=[
                {
                    **self.mapping,
                    "card_id": "card-other",
                    "idempotency_key": "workboard-sync-key-other",
                }
            ],
            policy=WorkboardDispatchPolicy(max_dispatch=1, allow_dispatch=True),
            now=100,
        )
        with self.assertRaisesRegex(PermissionError, "exact Workboard operation"):
            apply_workboard_dispatch(
                other_plan,
                writer=FakeWriter(),
                policy_authority=dispatch_authority,
                confirm=True,
            )

    def test_apply_verifies_workspace_against_real_authorized_roots(self) -> None:
        def plan_for(workspace: str) -> WorkboardDispatchPlan:
            return plan_workboard_dispatch(
                self.pool,
                card_mappings=[{**self.mapping, "workspace": workspace}],
                policy=WorkboardDispatchPolicy(max_dispatch=1, allow_dispatch=True),
                now=100,
            )

        missing_plan = plan_for(os.path.join(self.workspace_root, "missing"))
        with self.assertRaisesRegex(PermissionError, "without symlinks"):
            apply_workboard_dispatch(
                missing_plan,
                writer=FakeWriter(),
                policy_authority=self.authority_for(missing_plan),
                workspace_root_fds=[self.workspace_root_fd],
                **self.receipt_args(missing_plan),
                confirm=True,
            )

        outside_context = tempfile.TemporaryDirectory(prefix="other-workspaces-")
        self.addCleanup(outside_context.cleanup)
        outside_root = os.path.realpath(outside_context.name)
        outside_workspace = os.path.join(outside_root, "task-a")
        os.mkdir(outside_workspace)
        symlink_workspace = os.path.join(self.workspace_root, "linked-task")
        os.symlink(outside_workspace, symlink_workspace)
        symlink_plan = plan_for(symlink_workspace)
        with self.assertRaisesRegex(PermissionError, "without symlinks"):
            apply_workboard_dispatch(
                symlink_plan,
                writer=FakeWriter(),
                policy_authority=self.authority_for(symlink_plan),
                workspace_root_fds=[self.workspace_root_fd],
                **self.receipt_args(symlink_plan),
                confirm=True,
            )

        unauthorized_plan = plan_for(outside_workspace)
        with self.assertRaisesRegex(PermissionError, "authorized root"):
            apply_workboard_dispatch(
                unauthorized_plan,
                writer=FakeWriter(),
                policy_authority=self.authority_for(unauthorized_plan),
                workspace_root_fds=[self.workspace_root_fd],
                **self.receipt_args(unauthorized_plan),
                confirm=True,
            )

        for noncanonical in (
            self.workspace + "/.",
            self.workspace_root + "//task-a",
            self.workspace + "/",
        ):
            with self.subTest(noncanonical=noncanonical):
                with self.assertRaisesRegex(ValueError, "canonical path syntax"):
                    WorkboardCardMapping.from_mapping(
                        {**self.mapping, "workspace": noncanonical}
                    )

    def test_dispatch_uses_stable_descriptor_across_path_replacement(self) -> None:
        class ReplacingWriter(FakeWriter):
            def __init__(self, requested_path: str) -> None:
                super().__init__()
                self.requested_path = requested_path
                self.bound_inode: int | None = None
                self.replacement_inode: int | None = None

            def dispatch_card(
                self,
                payload: dict[str, object],
                *,
                workspace: VerifiedWorkspace | None,
            ) -> str:
                if workspace is None:
                    raise AssertionError("verified workspace is required")
                moved_path = self.requested_path + "-moved"
                os.rename(self.requested_path, moved_path)
                os.mkdir(self.requested_path)
                self.bound_inode = os.stat(workspace.descriptor_path).st_ino
                self.replacement_inode = os.stat(self.requested_path).st_ino
                return super().dispatch_card(payload, workspace=workspace)

        plan = plan_workboard_dispatch(
            self.pool,
            card_mappings=[self.mapping],
            policy=WorkboardDispatchPolicy(max_dispatch=1, allow_dispatch=True),
            now=100,
        )
        writer = ReplacingWriter(self.workspace)
        result = apply_workboard_dispatch(
            plan,
            writer=writer,
            policy_authority=self.authority_for(plan),
            workspace_root_fds=[self.workspace_root_fd],
            **self.receipt_args(plan),
            confirm=True,
        )
        self.assertTrue(result.dispatch_performed)
        self.assertEqual(writer.bound_inode, writer.workspaces[0].inode)
        self.assertNotEqual(writer.bound_inode, writer.replacement_inode)
        self.assertEqual(writer.dispatched[0]["workspace"], writer.workspaces[0].descriptor_path)

    def test_empty_and_blocked_apply_report_no_mutation(self) -> None:
        authority = {
            "policy_digest": "b" * 64,
            "allowed_actions": [],
            "allowed_operation_digests": [],
        }

        empty_pool = plan_worker_admission([], policy=WorkerPoolPolicy(max_workers=1), now=100)
        empty_plan = plan_workboard_dispatch(
            empty_pool,
            card_mappings=[],
            policy=WorkboardDispatchPolicy(max_dispatch=1),
            now=100,
        )
        empty_writer = FakeWriter()
        empty_result = apply_workboard_dispatch(
            empty_plan, writer=empty_writer, policy_authority=authority, confirm=True
        )
        self.assertEqual(empty_plan.operations, ())
        self.assertFalse(empty_result.mutation_performed)
        self.assertFalse(empty_result.dispatch_performed)
        self.assertEqual(empty_writer.dispatched, [])
        self.assertEqual(empty_writer.reconciled, [])

        blocked_plan = plan_workboard_dispatch(
            self.pool,
            card_mappings=[self.mapping],
            policy=WorkboardDispatchPolicy(max_dispatch=1),
            now=100,
        )
        blocked_writer = FakeWriter()
        blocked_result = apply_workboard_dispatch(
            blocked_plan, writer=blocked_writer, policy_authority=authority, confirm=True
        )
        self.assertEqual(blocked_plan.operation_for("task-a").action, "blocked")
        self.assertFalse(blocked_result.mutation_performed)
        self.assertFalse(blocked_result.dispatch_performed)
        self.assertEqual(blocked_writer.dispatched, [])
        self.assertEqual(blocked_writer.reconciled, [])

    def test_invalid_mapping_and_policy_fail_closed(self) -> None:
        with self.assertRaisesRegex(ValueError, "contract_sha256"):
            WorkboardCardMapping.from_mapping({**self.mapping, "contract_sha256": "bad"})
        with self.assertRaisesRegex(ValueError, "max_dispatch"):
            WorkboardDispatchPolicy(max_dispatch=0)
        for field_name in (
            "allow_dispatch",
            "require_existing_workspace",
            "require_proof_for_closeout",
        ):
            for malformed in (1, "false"):
                with self.subTest(field_name=field_name, malformed=malformed):
                    with self.assertRaisesRegex(ValueError, "must be boolean"):
                        WorkboardDispatchPolicy(
                            max_dispatch=1,
                            **{field_name: malformed},
                        )
        with self.assertRaisesRegex(ValueError, "workspace"):
            WorkboardCardMapping.from_mapping({**self.mapping, "workspace": "/tmp/../unsafe"})

        plan = plan_workboard_dispatch(
            self.pool,
            card_mappings=[self.mapping],
            policy=WorkboardDispatchPolicy(max_dispatch=1, allow_dispatch=True),
            now=100,
        )
        with self.assertRaisesRegex(PermissionError, "explicit confirmation"):
            apply_workboard_dispatch(
                plan,
                writer=FakeWriter(),
                policy_authority=self.authority_for(plan),
                confirm=1,
            )

        duplicate_key = {**self.mapping, "task_id": "task-b", "card_id": "card-b"}
        with self.assertRaisesRegex(ValueError, "duplicate idempotency"):
            plan_workboard_dispatch(
                self.pool,
                card_mappings=[self.mapping, duplicate_key],
                policy=WorkboardDispatchPolicy(max_dispatch=1, allow_dispatch=True),
                now=100,
            )

    def test_later_writer_failure_preserves_earlier_dispatch_evidence(self) -> None:
        workspace_b = os.path.join(self.workspace_root, "task-b")
        subprocess.run(
            ["git", "clone", "-q", self.workspace, workspace_b],
            check=True,
            capture_output=True,
        )
        pool = plan_worker_admission(
            [
                {"task_id": "task-a", "priority": 3, "queue_position": 1},
                {"task_id": "task-b", "priority": 2, "queue_position": 2},
            ],
            policy=WorkerPoolPolicy(max_workers=2),
            now=100,
        )
        mapping_b = {
            "task_id": "task-b",
            "card_id": "card-b",
            "idempotency_key": "workboard-sync-key-b",
            "contract_sha256": pool.contract_sha256_for("task-b"),
            "workspace": workspace_b,
            "workspace_owner": "speculoos",
        }
        mapping_a = {
            **self.mapping,
            "contract_sha256": pool.contract_sha256_for("task-a"),
        }
        plan = plan_workboard_dispatch(
            pool,
            card_mappings=[mapping_a, mapping_b],
            policy=WorkboardDispatchPolicy(max_dispatch=2, allow_dispatch=True),
            now=100,
        )
        self.assertEqual(
            [operation.task_id for operation in plan.dispatches],
            ["task-a", "task-b"],
        )

        class PartialWriter(FakeWriter):
            def dispatch_card(
                self,
                payload: dict[str, object],
                *,
                workspace: VerifiedWorkspace | None,
            ) -> str:
                if payload.get("card_id") == "card-b":
                    raise RuntimeError("second dispatch failed")
                return super().dispatch_card(payload, workspace=workspace)

        writer = PartialWriter()
        with self.assertRaises(WorkboardDispatchPartialFailure) as raised:
            apply_workboard_dispatch(
                plan,
                writer=writer,
                policy_authority=self.authority_for(plan),
                workspace_root_fds=[self.workspace_root_fd],
                **self.receipt_args(plan),
                confirm=True,
            )
        self.assertEqual(raised.exception.result.dispatched_attempt_ids, ("attempt-new",))
        self.assertEqual(raised.exception.result.reconciled_attempt_ids, ())
        self.assertTrue(raised.exception.result.mutation_performed)
        self.assertTrue(raised.exception.result.dispatch_performed)
        self.assertEqual(writer.dispatched[0]["card_id"], "card-a")
        self.assertIsInstance(raised.exception.__cause__, RuntimeError)

        class FirstFailWriter(FakeWriter):
            def dispatch_card(
                self,
                payload: dict[str, object],
                *,
                workspace: VerifiedWorkspace | None,
            ) -> str:
                raise RuntimeError("first dispatch failed")

        first_fail_writer = FirstFailWriter()
        with self.assertRaises(WorkboardDispatchPartialFailure) as first_failure:
            apply_workboard_dispatch(
                plan,
                writer=first_fail_writer,
                policy_authority=self.authority_for(plan),
                workspace_root_fds=[self.workspace_root_fd],
                **self.receipt_args(plan),
                confirm=True,
            )
        self.assertEqual(first_fail_writer.dispatched, [])
        self.assertEqual(first_failure.exception.result.dispatched_attempt_ids, ())
        self.assertTrue(first_failure.exception.result.mutation_performed)
        self.assertTrue(first_failure.exception.result.dispatch_performed)
        self.assertIsInstance(first_failure.exception.__cause__, RuntimeError)

        class InvalidAttemptIdWriter(FakeWriter):
            def dispatch_card(
                self,
                payload: dict[str, object],
                *,
                workspace: VerifiedWorkspace | None,
            ) -> str:
                super().dispatch_card(payload, workspace=workspace)
                return "invalid attempt id"

        invalid_id_writer = InvalidAttemptIdWriter()
        with self.assertRaises(WorkboardDispatchPartialFailure) as invalid_id:
            apply_workboard_dispatch(
                plan,
                writer=invalid_id_writer,
                policy_authority=self.authority_for(plan),
                workspace_root_fds=[self.workspace_root_fd],
                **self.receipt_args(plan),
                confirm=True,
            )
        self.assertEqual(invalid_id.exception.result.dispatched_attempt_ids, ())
        self.assertEqual(invalid_id.exception.result.reconciled_attempt_ids, ())
        self.assertTrue(invalid_id.exception.result.mutation_performed)
        self.assertTrue(invalid_id.exception.result.dispatch_performed)
        self.assertEqual(len(invalid_id_writer.dispatched), 1)
        self.assertIsInstance(invalid_id.exception.__cause__, ValueError)

    def test_dispatch_requires_durable_receipt_and_replay_stops_writer(self) -> None:
        plan = plan_workboard_dispatch(
            self.pool,
            card_mappings=[self.mapping],
            policy=WorkboardDispatchPolicy(max_dispatch=1, allow_dispatch=True),
            now=100,
        )
        writer = FakeWriter()
        authority = self.authority_for(plan)
        with self.assertRaisesRegex(PermissionError, "durable receipt"):
            apply_workboard_dispatch(
                plan,
                writer=writer,
                policy_authority=authority,
                workspace_root_fds=[self.workspace_root_fd],
                confirm=True,
            )
        self.assertEqual(writer.dispatched, [])

        receipt_args = self.receipt_args(plan)
        apply_workboard_dispatch(
            plan,
            writer=writer,
            policy_authority=authority,
            workspace_root_fds=[self.workspace_root_fd],
            **receipt_args,
            confirm=True,
        )
        run_id = writer.dispatched[0]["run_id"]
        self.assertEqual(len(run_id), 43)
        self.assertEqual(writer.dispatched[0]["intentRunId"], run_id)
        self.assertEqual(len(writer.dispatched[0]["dispatch_receipt_sha256"]), 64)
        directory_fd = receipt_args["receipt_directory_fd"]
        self.assertEqual(os.listdir(directory_fd), [f"{run_id}.json"])
        fd = os.open(f"{run_id}.json", os.O_RDONLY | os.O_NOFOLLOW, dir_fd=directory_fd)
        with os.fdopen(fd, encoding="utf-8") as handle:
            recorded = json.load(handle)
        self.assertEqual(recorded["run_id"], run_id)
        self.assertNotIn(self.workspace, json.dumps(recorded))
        loaded = read_dispatch_intent(
            directory_fd=receipt_args["receipt_directory_fd"], run_id=run_id
        )
        self.assertEqual(loaded.payload, recorded)
        self.assertEqual(loaded.sha256, recorded["receipt_sha256"])
        with self.assertRaises(WorkboardDispatchReplay):
            apply_workboard_dispatch(
                plan,
                writer=writer,
                policy_authority=authority,
                workspace_root_fds=[self.workspace_root_fd],
                **receipt_args,
                confirm=True,
            )
        self.assertEqual(len(writer.dispatched), 1)

    def test_receipt_correlates_exact_workboard_launch_without_start_authority(self) -> None:
        plan = plan_workboard_dispatch(
            self.pool,
            card_mappings=[self.mapping],
            policy=WorkboardDispatchPolicy(max_dispatch=1, allow_dispatch=True),
            now=100,
        )
        writer = FakeWriter()
        receipt_args = self.receipt_args(plan)
        apply_workboard_dispatch(
            plan,
            writer=writer,
            policy_authority=self.authority_for(plan),
            workspace_root_fds=[self.workspace_root_fd],
            **receipt_args,
            confirm=True,
        )
        run_id = writer.dispatched[0]["run_id"]
        receipt = read_dispatch_intent(
            directory_fd=receipt_args["receipt_directory_fd"], run_id=run_id
        )
        key = workboard_launch_key(receipt)
        self.assertEqual(len(key), len("workboard:intent:") + 64)
        self.assertEqual(inspect_workboard_launch(receipt, None).phase, "unobserved")
        prepared = {
            "card": {
                "id": self.mapping["card_id"],
                "status": "running",
                "runId": key,
                "sessionKey": "session-requested",
                "execution": {"runId": key, "sessionKey": "session-requested"},
                "metadata": {
                    "automation": {"launch": {
                        "phase": "prepared", "provisionalRunId": key,
                        "requestedSessionKey": "session-requested", "preparedAt": 100,
                    }},
                    "claim": {"ownerId": "worker", "claimedAt": 90, "lastHeartbeatAt": 100},
                    "attempts": [],
                },
            },
            "attempts": [],
        }
        observed = inspect_workboard_launch(receipt, prepared)
        self.assertEqual(observed.phase, "prepared")
        self.assertEqual(observed.claim_claimed_at, 90)
        self.assertIsNone(observed.accepted_run_id)

        accepted = json.loads(json.dumps(prepared))
        accepted["card"]["runId"] = "worker-run-1"
        accepted["card"]["sessionKey"] = "session-accepted"
        accepted["card"]["execution"] = {
            "runId": "worker-run-1", "sessionKey": "session-accepted"
        }
        accepted["card"]["metadata"]["automation"]["launch"].update({
            "phase": "accepted", "acceptedAt": 101,
            "acceptedRunId": "worker-run-1", "acceptedSessionKey": "session-accepted",
        })
        attempt = {
            "id": "worker-run-1", "runId": "worker-run-1",
            "sessionKey": "session-accepted", "status": "running",
        }
        accepted["attempts"] = [attempt]
        accepted["card"]["metadata"]["attempts"] = [attempt]
        linked = inspect_workboard_launch(receipt, accepted)
        self.assertEqual(linked.phase, "accepted")
        self.assertEqual(linked.accepted_run_id, "worker-run-1")
        self.assertEqual(linked.linked_attempt_id, "worker-run-1")

        terminal = json.loads(json.dumps(accepted))
        terminal["card"]["status"] = "review"
        terminal["card"].pop("execution")
        terminal["card"].pop("runId")
        terminal["card"].pop("sessionKey")
        self.assertEqual(inspect_workboard_launch(receipt, terminal).phase, "accepted")
        terminal["card"]["runId"] = "unrelated-run"
        with self.assertRaisesRegex(ValueError, "terminal launch association"):
            inspect_workboard_launch(receipt, terminal)
        terminal["card"].pop("runId")
        terminal["card"]["execution"] = {"runId": "unrelated-run"}
        with self.assertRaisesRegex(ValueError, "terminal execution association"):
            inspect_workboard_launch(receipt, terminal)

        accepted["card"]["metadata"]["claim"]["claimedAt"] = 102
        accepted["card"]["metadata"]["claim"]["lastHeartbeatAt"] = 102
        self.assertEqual(inspect_workboard_launch(receipt, accepted).claim_claimed_at, 102)
        accepted["card"]["metadata"]["automation"]["launch"]["provisionalRunId"] = "foreign"
        with self.assertRaisesRegex(ValueError, "different dispatch intent"):
            inspect_workboard_launch(receipt, accepted)

    def test_receipt_readback_rejects_inconsistent_workboard_ledger(self) -> None:
        plan = plan_workboard_dispatch(
            self.pool,
            card_mappings=[self.mapping],
            policy=WorkboardDispatchPolicy(max_dispatch=1, allow_dispatch=True),
            now=100,
        )
        writer = FakeWriter()
        receipt_args = self.receipt_args(plan)
        apply_workboard_dispatch(
            plan,
            writer=writer,
            policy_authority=self.authority_for(plan),
            workspace_root_fds=[self.workspace_root_fd],
            **receipt_args,
            confirm=True,
        )
        receipt = read_dispatch_intent(
            directory_fd=receipt_args["receipt_directory_fd"],
            run_id=writer.dispatched[0]["run_id"],
        )
        key = workboard_launch_key(receipt)
        with self.assertRaisesRegex(ValueError, "card does not match"):
            inspect_workboard_launch(receipt, {"card": {"id": "wrong"}, "attempts": []})
        with self.assertRaisesRegex(ValueError, "bounded list"):
            inspect_workboard_launch(
                receipt, {"card": {"id": self.mapping["card_id"]}, "attempts": "wrong"}
            )
        with self.assertRaisesRegex(ValueError, "inconsistent"):
            inspect_workboard_launch(receipt, {
                "card": {
                    "id": self.mapping["card_id"], "status": "running",
                    "runId": "wrong", "sessionKey": "s",
                    "execution": {"runId": key, "sessionKey": "s"},
                    "metadata": {"automation": {"launch": {
                        "phase": "prepared", "provisionalRunId": key,
                        "requestedSessionKey": "s", "preparedAt": 100,
                    }}},
                },
                "attempts": [],
            })

    def test_receipt_readback_rejects_tamper_and_unsafe_file(self) -> None:
        plan = plan_workboard_dispatch(
            self.pool,
            card_mappings=[self.mapping],
            policy=WorkboardDispatchPolicy(max_dispatch=1, allow_dispatch=True),
            now=100,
        )
        writer = FakeWriter()
        receipt_args = self.receipt_args(plan)
        apply_workboard_dispatch(
            plan,
            writer=writer,
            policy_authority=self.authority_for(plan),
            workspace_root_fds=[self.workspace_root_fd],
            **receipt_args,
            confirm=True,
        )
        directory_fd = receipt_args["receipt_directory_fd"]
        run_id = writer.dispatched[0]["run_id"]
        name = f"{run_id}.json"
        with self.assertRaisesRegex(ValueError, "run_id is invalid"):
            read_dispatch_intent(directory_fd=directory_fd, run_id="../escape")
        public_dir = tempfile.TemporaryDirectory(prefix="speculoos-public-receipts-")
        self.addCleanup(public_dir.cleanup)
        os.chmod(public_dir.name, 0o755)
        with self.assertRaisesRegex(PermissionError, "directory must be private"):
            public_fd = os.open(public_dir.name, os.O_RDONLY | os.O_DIRECTORY)
            try:
                read_dispatch_intent(directory_fd=public_fd, run_id=run_id)
            finally:
                os.close(public_fd)

        os.chmod(name, 0o644, dir_fd=directory_fd)
        with self.assertRaisesRegex(PermissionError, "file is unsafe"):
            read_dispatch_intent(directory_fd=directory_fd, run_id=run_id)
        os.chmod(name, 0o600, dir_fd=directory_fd)
        original = read_dispatch_intent(directory_fd=directory_fd, run_id=run_id).payload
        tampered = {**original, "policy_digest": "c" * 64}
        fd = os.open(name, os.O_WRONLY | os.O_TRUNC | os.O_NOFOLLOW, dir_fd=directory_fd)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(tampered, handle, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
            handle.write("\n")
        with self.assertRaisesRegex(ValueError, "digest mismatch"):
            read_dispatch_intent(directory_fd=directory_fd, run_id=run_id)
        os.unlink(name, dir_fd=directory_fd)
        os.symlink("missing-target", name, dir_fd=directory_fd)
        with self.assertRaises(OSError):
            read_dispatch_intent(directory_fd=directory_fd, run_id=run_id)
        os.unlink(name, dir_fd=directory_fd)
        partial_fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=directory_fd)
        try:
            os.write(partial_fd, b"{broken")
        finally:
            os.close(partial_fd)
        with self.assertRaisesRegex(ValueError, "invalid JSON"):
            read_dispatch_intent(directory_fd=directory_fd, run_id=run_id)
        self.assertEqual(len(writer.dispatched), 1)

    def test_changed_launch_conflicts_with_recorded_attempt(self) -> None:
        plan = plan_workboard_dispatch(
            self.pool,
            card_mappings=[self.mapping],
            policy=WorkboardDispatchPolicy(max_dispatch=1, allow_dispatch=True),
            now=100,
        )
        writer = FakeWriter()
        receipt_args = self.receipt_args(plan)
        kwargs = {
            "writer": writer,
            "policy_authority": self.authority_for(plan),
            "workspace_root_fds": [self.workspace_root_fd],
            **receipt_args,
            "confirm": True,
        }
        apply_workboard_dispatch(plan, **kwargs)
        with open(self.launch_paths["task-a"], encoding="utf-8") as handle:
            launch = json.load(handle)
        launch["executor_profile"]["boussole_profile"] = "changed-profile"
        with open(self.launch_paths["task-a"], "w", encoding="utf-8") as handle:
            json.dump(launch, handle)
        with self.assertRaisesRegex(PermissionError, "conflicts with recorded intent"):
            apply_workboard_dispatch(plan, **kwargs)
        self.assertEqual(len(writer.dispatched), 1)

    def test_wrong_launch_task_and_public_receipt_directory_block_dispatch(self) -> None:
        plan = plan_workboard_dispatch(
            self.pool,
            card_mappings=[self.mapping],
            policy=WorkboardDispatchPolicy(max_dispatch=1, allow_dispatch=True),
            now=100,
        )
        writer = FakeWriter()
        receipt_args = self.receipt_args(plan)
        kwargs = {
            "writer": writer,
            "policy_authority": self.authority_for(plan),
            "workspace_root_fds": [self.workspace_root_fd],
            **receipt_args,
            "confirm": True,
        }
        os.fchmod(receipt_args["receipt_directory_fd"], 0o755)
        with self.assertRaisesRegex(PermissionError, "private and owned"):
            apply_workboard_dispatch(plan, **kwargs)
        os.fchmod(receipt_args["receipt_directory_fd"], 0o700)
        with open(self.launch_paths["task-a"], encoding="utf-8") as handle:
            launch = json.load(handle)
        launch["lane"]["task"] = "other-task"
        with open(self.launch_paths["task-a"], "w", encoding="utf-8") as handle:
            json.dump(launch, handle)
        with self.assertRaisesRegex(ValueError, "launch task does not match"):
            apply_workboard_dispatch(plan, **kwargs)
        self.assertEqual(writer.dispatched, [])

    def test_writable_or_hardlinked_launch_evidence_blocks_dispatch(self) -> None:
        plan = plan_workboard_dispatch(
            self.pool,
            card_mappings=[self.mapping],
            policy=WorkboardDispatchPolicy(max_dispatch=1, allow_dispatch=True),
            now=100,
        )
        writer = FakeWriter()
        receipt_args = self.receipt_args(plan)
        kwargs = {
            "writer": writer,
            "policy_authority": self.authority_for(plan),
            "workspace_root_fds": [self.workspace_root_fd],
            **receipt_args,
            "confirm": True,
        }
        launch_path = self.launch_paths["task-a"]
        original_mode = os.stat(launch_path).st_mode & 0o777
        os.chmod(launch_path, 0o666)
        try:
            with self.assertRaisesRegex(PermissionError, "owned bounded regular file"):
                apply_workboard_dispatch(plan, **kwargs)
        finally:
            os.chmod(launch_path, original_mode)
        hardlink = os.path.join(self.workspace_root, "other-launch-link.json")
        os.link(launch_path, hardlink)
        try:
            with self.assertRaisesRegex(PermissionError, "owned bounded regular file"):
                apply_workboard_dispatch(plan, **kwargs)
        finally:
            os.unlink(hardlink)
        self.assertEqual(writer.dispatched, [])

    def test_writer_timeout_leaves_intent_and_blocks_replay(self) -> None:
        plan = plan_workboard_dispatch(
            self.pool,
            card_mappings=[self.mapping],
            policy=WorkboardDispatchPolicy(max_dispatch=1, allow_dispatch=True),
            now=100,
        )

        class LostResponseWriter(FakeWriter):
            def dispatch_card(self, payload, *, workspace):
                super().dispatch_card(payload, workspace=workspace)
                raise TimeoutError("response lost after submit")

        writer = LostResponseWriter()
        receipt_args = self.receipt_args(plan)
        kwargs = {
            "writer": writer,
            "policy_authority": self.authority_for(plan),
            "workspace_root_fds": [self.workspace_root_fd],
            **receipt_args,
            "confirm": True,
        }
        with self.assertRaises(WorkboardDispatchPartialFailure):
            apply_workboard_dispatch(plan, **kwargs)
        with self.assertRaises(WorkboardDispatchReplay):
            apply_workboard_dispatch(plan, **kwargs)
        self.assertEqual(len(writer.dispatched), 1)

    def test_run_identity_is_bounded_and_partial_receipt_blocks_dispatch(self) -> None:
        plan = plan_workboard_dispatch(
            self.pool,
            card_mappings=[self.mapping],
            policy=WorkboardDispatchPolicy(max_dispatch=1, allow_dispatch=True),
            now=100,
        )
        operation = plan.dispatches[0].canonical_payload
        workspace_stat = os.stat(self.workspace)
        root_stat = os.fstat(self.workspace_root_fd)
        workspace = {
            "requested_path": self.workspace,
            "device": workspace_stat.st_dev,
            "inode": workspace_stat.st_ino,
            "root_device": root_stat.st_dev,
            "root_inode": root_stat.st_ino,
        }
        receipt_args = self.receipt_args(plan)
        context = receipt_args["receipt_contexts"]["task-a"]
        first = build_dispatch_intent(
            plan_sha256=plan.plan_sha256,
            policy_digest="b" * 64,
            operation=operation,
            workspace=workspace,
            context=context,
        )
        self.assertEqual(len(first.run_id), 43)
        changed_payload = {
            **operation["payload"],
            "attempt": 2,
            "lease_id": "second-lease",
        }
        later = build_dispatch_intent(
            plan_sha256=plan.plan_sha256,
            policy_digest="b" * 64,
            operation={**operation, "payload": changed_payload},
            workspace=workspace,
            context=context,
        )
        self.assertNotEqual(first.run_id, later.run_id)
        with self.assertRaisesRegex(ValueError, "out of bounds"):
            build_dispatch_intent(
                plan_sha256=plan.plan_sha256,
                policy_digest="b" * 64,
                operation={**operation, "payload": {**operation["payload"], "attempt": 10_001}},
                workspace=workspace,
                context=context,
            )
        with self.assertRaisesRegex(ValueError, "schema is not closed"):
            build_dispatch_intent(
                plan_sha256=plan.plan_sha256,
                policy_digest="b" * 64,
                operation={**operation, "payload": {**operation["payload"], "token": "secret"}},
                workspace=workspace,
                context=context,
            )

        fd = receipt_args["receipt_directory_fd"]
        partial_name = f"{first.run_id}.json"
        partial_fd = os.open(partial_name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=fd)
        os.write(partial_fd, b"{broken")
        os.close(partial_fd)
        writer = FakeWriter()
        with self.assertRaisesRegex(PermissionError, "conflicts with recorded intent"):
            apply_workboard_dispatch(
                plan,
                writer=writer,
                policy_authority=self.authority_for(plan),
                workspace_root_fds=[self.workspace_root_fd],
                **receipt_args,
                confirm=True,
            )
        self.assertEqual(writer.dispatched, [])

    def test_dispatch_rejects_drifted_head_and_nested_git_directory(self) -> None:
        plan = plan_workboard_dispatch(
            self.pool,
            card_mappings=[self.mapping],
            policy=WorkboardDispatchPolicy(max_dispatch=1, allow_dispatch=True),
            now=100,
        )
        writer = FakeWriter()
        with self.assertRaisesRegex(PermissionError, "launch head differs"):
            subprocess.run(
                [
                    "git", "-C", self.workspace,
                    "-c", "user.name=Speculoos Test",
                    "-c", "user.email=speculoos@example.invalid",
                    "commit", "--allow-empty", "-qm", "drifted",
                ],
                check=True,
                capture_output=True,
            )
            apply_workboard_dispatch(
                plan,
                writer=writer,
                policy_authority=self.authority_for(plan),
                workspace_root_fds=[self.workspace_root_fd],
                **self.receipt_args(plan),
                confirm=True,
            )
        self.assertEqual(writer.dispatched, [])

        nested = os.path.join(self.workspace, "nested")
        os.mkdir(nested)
        nested_plan = plan_workboard_dispatch(
            self.pool,
            card_mappings=[{**self.mapping, "workspace": nested}],
            policy=WorkboardDispatchPolicy(max_dispatch=1, allow_dispatch=True),
            now=100,
        )
        with self.assertRaisesRegex(PermissionError, "exact Git worktree root"):
            apply_workboard_dispatch(
                nested_plan,
                writer=writer,
                policy_authority=self.authority_for(nested_plan),
                workspace_root_fds=[self.workspace_root_fd],
                **self.receipt_args(nested_plan),
                confirm=True,
            )
        self.assertEqual(writer.dispatched, [])

    def test_path_injected_git_cannot_forge_live_head(self) -> None:
        plan = plan_workboard_dispatch(
            self.pool,
            card_mappings=[self.mapping],
            policy=WorkboardDispatchPolicy(max_dispatch=1, allow_dispatch=True),
            now=100,
        )
        subprocess.run(
            [
                "git", "-C", self.workspace,
                "-c", "user.name=Speculoos Test",
                "-c", "user.email=speculoos@example.invalid",
                "commit", "--allow-empty", "-qm", "drifted",
            ],
            check=True,
            capture_output=True,
        )
        with tempfile.TemporaryDirectory(prefix="speculoos-fake-git-") as fake_bin:
            fake_git = os.path.join(fake_bin, "git")
            with open(fake_git, "w", encoding="utf-8") as handle:
                handle.write(
                    "#!/bin/sh\n"
                    "case \"$2\" in\n"
                    "  --verify) printf '%s\\n' \"$FAKE_GIT_HEAD\" ;;\n"
                    "  --show-toplevel) printf '%s\\n' \"$FAKE_GIT_ROOT\" ;;\n"
                    "  *) exit 1 ;;\n"
                    "esac\n"
                )
            os.chmod(fake_git, 0o755)
            writer = FakeWriter()
            with patch.dict(
                os.environ,
                {
                    "PATH": f"{fake_bin}:/usr/bin:/bin",
                    "FAKE_GIT_HEAD": self.workspace_head,
                    "FAKE_GIT_ROOT": self.workspace,
                },
            ):
                with self.assertRaisesRegex(PermissionError, "launch head differs"):
                    apply_workboard_dispatch(
                        plan,
                        writer=writer,
                        policy_authority=self.authority_for(plan),
                        workspace_root_fds=[self.workspace_root_fd],
                        **self.receipt_args(plan),
                        confirm=True,
                    )
            self.assertEqual(writer.dispatched, [])

    def test_reconcile_writer_exception_reports_indeterminate_mutation(self) -> None:
        plan = plan_workboard_dispatch(
            self.pool,
            card_mappings=[self.mapping],
            observed_attempts=[
                {
                    **self.attempt(),
                    "lease_id": self.pool.decision_for("task-a").lease_id,
                }
            ],
            policy=WorkboardDispatchPolicy(
                max_dispatch=1,
                allow_dispatch=True,
                heartbeat_timeout_seconds=20,
            ),
            now=110,
        )
        self.assertEqual(plan.operation_for("task-a").action, "reconcile")

        class FailingReconcileWriter(FakeWriter):
            def reconcile_attempt(
                self, attempt_id: str, payload: dict[str, object]
            ) -> None:
                raise RuntimeError("reconcile response lost")

        writer = FailingReconcileWriter()
        with self.assertRaises(WorkboardDispatchPartialFailure) as raised:
            apply_workboard_dispatch(
                plan,
                writer=writer,
                policy_authority=self.authority_for(plan),
                confirm=True,
            )
        self.assertEqual(raised.exception.result.dispatched_attempt_ids, ())
        self.assertEqual(raised.exception.result.reconciled_attempt_ids, ())
        self.assertTrue(raised.exception.result.mutation_performed)
        self.assertFalse(raised.exception.result.dispatch_performed)
        self.assertIsInstance(raised.exception.__cause__, RuntimeError)


if __name__ == "__main__":
    unittest.main()
