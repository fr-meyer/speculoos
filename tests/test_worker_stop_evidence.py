from __future__ import annotations

from dataclasses import replace
import unittest

from speculoos.task_metadata import canonical_payload_sha256
from speculoos.workboard_readback import WorkboardLaunchReadback
from speculoos.workboard_receipt import DispatchIntentReceipt, workboard_launch_key
from speculoos.worker_stop_evidence import inspect_worker_stop_candidate


class WorkerStopCandidateTests(unittest.TestCase):
    def subject(self):
        payload = {
            "project_id": "project", "task_id": "task", "card_id": "card",
            "reservation_id": "a" * 64, "lease_id": "lease-one",
            "attempt": 2, "run_id": "wb-" + "b" * 40,
        }
        digest = canonical_payload_sha256(payload)
        receipt = DispatchIntentReceipt(payload["run_id"], digest, {
            **payload, "receipt_sha256": digest,
        })
        launch = WorkboardLaunchReadback(
            "accepted", workboard_launch_key(receipt), None, "session-one",
            "attempt-one", "owner-one", 100,
        )
        claim = {
            "schema_version": "0.1",
            "project_id": payload["project_id"],
            "task_id": payload["task_id"],
            "card_id": payload["card_id"],
            "reservation_id": payload["reservation_id"],
            "lease_id": payload["lease_id"],
            "attempt": payload["attempt"],
            "receipt_sha256": digest,
            "launch_key": launch.provisional_run_id,
            "run_id": launch.provisional_run_id,
            "session_key": "session-one",
            "owner_id": "owner-one",
            "owner_instance_id": "instance-one",
            "claim_generation": 4,
            "fence_generation": 5,
            "stopped_at": 110,
            "observed_at": 111,
            "session_state": "stopped",
            "claim_state": "released",
            "active_run_id": None,
            "active_session_key": None,
        }
        return receipt, launch, claim

    def test_missing_or_unaccepted_launch_cannot_form_candidate(self):
        receipt, launch, claim = self.subject()
        missing = inspect_worker_stop_candidate(receipt, launch, None)
        self.assertEqual(missing.blockers, ("trusted_owner_stop_readback_missing",))
        self.assertIsNone(missing.candidate_sha256)
        self.assertFalse(missing.release_authorized)
        unaccepted = inspect_worker_stop_candidate(
            receipt, replace(launch, phase="prepared"), claim,
        )
        self.assertEqual(unaccepted.blockers, ("accepted_launch_required",))
        self.assertIsNone(unaccepted.candidate_sha256)

    def test_exact_claim_is_only_a_candidate_and_is_stable(self):
        receipt, launch, claim = self.subject()
        first = inspect_worker_stop_candidate(receipt, launch, claim)
        second = inspect_worker_stop_candidate(receipt, launch, dict(reversed(list(claim.items()))))
        self.assertEqual(first.phase, "candidate")
        self.assertEqual(first.candidate_sha256, second.candidate_sha256)
        self.assertFalse(first.release_authorized)
        self.assertIn("immutable_launch_claim_generation_required", first.blockers)
        self.assertIn("trusted_owner_authentication_required", first.blockers)

    def test_identity_drift_and_inconsistent_fence_are_rejected(self):
        receipt, launch, claim = self.subject()
        for field, value in (
            ("lease_id", "lease-other"), ("run_id", "wb-" + "c" * 40),
            ("session_key", "session-other"), ("attempt", 3),
            ("receipt_sha256", "0" * 64),
        ):
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, field):
                inspect_worker_stop_candidate(receipt, launch, {**claim, field: value})
        with self.assertRaisesRegex(ValueError, "fence predates"):
            inspect_worker_stop_candidate(
                receipt, launch, {**claim, "fence_generation": 3},
            )
        with self.assertRaisesRegex(ValueError, "owner does not match"):
            inspect_worker_stop_candidate(
                receipt, launch, {**claim, "owner_id": "owner-other"},
            )
        with self.assertRaisesRegex(ValueError, "launch key"):
            inspect_worker_stop_candidate(
                receipt, replace(launch, provisional_run_id="other"), claim,
            )

    def test_terminal_card_or_stale_heartbeat_is_not_stop_evidence(self):
        receipt, launch, claim = self.subject()
        for change in (
            {"active_run_id": "wb-" + "b" * 40},
            {"active_session_key": "session-one"},
            {"session_state": "running"},
            {"claim_state": "held"},
        ):
            with self.subTest(change=change):
                result = inspect_worker_stop_candidate(receipt, launch, {**claim, **change})
                self.assertIsNone(result.candidate_sha256)
                self.assertFalse(result.release_authorized)
        with self.assertRaisesRegex(ValueError, "observation predates stop"):
            inspect_worker_stop_candidate(
                receipt, launch, {**claim, "observed_at": 109},
            )

    def test_forged_receipt_digest_and_extra_fields_are_rejected(self):
        receipt, launch, claim = self.subject()
        with self.assertRaisesRegex(ValueError, "receipt digest"):
            inspect_worker_stop_candidate(
                replace(receipt, sha256="0" * 64), launch, claim,
            )
        with self.assertRaisesRegex(ValueError, "fields are invalid"):
            inspect_worker_stop_candidate(
                receipt, launch, {**claim, "untrusted_override": True},
            )


if __name__ == "__main__":
    unittest.main()
