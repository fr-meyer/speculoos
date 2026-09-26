from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
import unittest

from speculoos.task_metadata import canonical_payload_sha256
from speculoos.workboard_readback import inspect_workboard_launch
from speculoos.workboard_receipt import DispatchIntentReceipt, workboard_launch_key
from speculoos.worker_stop_evidence import inspect_worker_stop_candidate


class WorkboardClaimReadbackTests(unittest.TestCase):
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
        key = workboard_launch_key(receipt)
        runs = {
            "card": {
                "id": "card", "status": "review",
                "metadata": {"automation": {"launch": {
                    "phase": "accepted", "provisionalRunId": key,
                    "requestedSessionKey": "session-one", "preparedAt": 100,
                    "acceptedAt": 101, "acceptedRunId": "worker-run",
                    "acceptedSessionKey": "session-one",
                    "claimOwnerId": "owner-one", "claimGeneration": 100,
                }}},
            },
            "attempts": [],
        }
        claim = {
            "schema_version": "0.1",
            **{field: payload[field] for field in (
                "project_id", "task_id", "card_id", "reservation_id", "lease_id", "attempt",
            )},
            "receipt_sha256": digest, "launch_key": key, "run_id": "worker-run",
            "session_key": "session-one", "owner_id": "owner-one",
            "owner_instance_id": "instance-one",
            "claim_generation": 100, "fence_generation": 101,
            "stopped_at": 110, "observed_at": 111,
            "session_state": "stopped", "claim_state": "released",
            "active_run_id": None, "active_session_key": None,
        }
        return receipt, runs, claim

    def test_original_identity_survives_claim_release_in_each_launch_phase(self):
        receipt, runs, _ = self.subject()
        for phase in ("prepared", "accepted", "failed"):
            with self.subTest(phase=phase):
                response = deepcopy(runs)
                card = response["card"]
                launch = card["metadata"]["automation"]["launch"]
                launch["phase"] = phase
                if phase == "prepared":
                    card.update({
                        "status": "running",
                        "runId": launch["provisionalRunId"], "sessionKey": "session-one",
                        "execution": {
                            "runId": launch["provisionalRunId"], "sessionKey": "session-one",
                        },
                    })
                elif phase == "failed":
                    launch["failedAt"] = 102
                observed = inspect_workboard_launch(receipt, response)
                self.assertEqual(observed.launch_claim_owner_id, "owner-one")
                self.assertEqual(observed.launch_claim_generation, 100)
                self.assertIsNone(observed.claim_owner_id)
                self.assertIsNone(observed.claim_claimed_at)

    def test_snapshot_and_current_claim_remain_distinct(self):
        receipt, runs, _ = self.subject()
        runs["card"]["metadata"]["claim"] = {
            "ownerId": "replacement", "claimedAt": 102, "lastHeartbeatAt": 103,
        }
        observed = inspect_workboard_launch(receipt, runs)
        self.assertEqual(observed.launch_claim_owner_id, "owner-one")
        self.assertEqual(observed.launch_claim_generation, 100)
        self.assertEqual(observed.claim_owner_id, "replacement")
        self.assertEqual(observed.claim_claimed_at, 102)

    def test_partial_or_invalid_snapshot_is_rejected(self):
        receipt, runs, _ = self.subject()
        for identity in (
            {"claimOwnerId": "owner-one"},
            {"claimGeneration": 100},
            {"claimOwnerId": None, "claimGeneration": None},
            {"claimOwnerId": "owner-one", "claimGeneration": None},
            {"claimOwnerId": "owner-one", "claimGeneration": True},
            {"claimOwnerId": "owner-one", "claimGeneration": 0},
            {"claimOwnerId": "owner-one", "claimGeneration": -1},
            {"claimOwnerId": "owner-one", "claimGeneration": 1.5},
            {"claimOwnerId": "owner-one", "claimGeneration": 2 ** 53},
            {"claimOwnerId": "x" * 121, "claimGeneration": 100},
            {"claimOwnerId": "owner\nother", "claimGeneration": 100},
        ):
            with self.subTest(identity=identity):
                response = deepcopy(runs)
                launch = response["card"]["metadata"]["automation"]["launch"]
                del launch["claimOwnerId"]
                del launch["claimGeneration"]
                launch.update(identity)
                with self.assertRaisesRegex(ValueError, "launch claim"):
                    inspect_workboard_launch(receipt, response)

    def test_snapshot_owner_uses_gateway_utf16_bound(self):
        receipt, runs, _ = self.subject()
        launch = runs["card"]["metadata"]["automation"]["launch"]
        launch["claimOwnerId"] = "🙂" * 60
        self.assertEqual(
            inspect_workboard_launch(receipt, runs).launch_claim_owner_id,
            launch["claimOwnerId"],
        )
        launch["claimOwnerId"] = "🙂" * 61
        with self.assertRaisesRegex(ValueError, "launch claim owner"):
            inspect_workboard_launch(receipt, runs)

    def test_legacy_launch_does_not_invent_snapshot_from_current_claim(self):
        receipt, runs, claim = self.subject()
        launch = runs["card"]["metadata"]["automation"]["launch"]
        del launch["claimOwnerId"]
        del launch["claimGeneration"]
        runs["card"]["metadata"]["claim"] = {
            "ownerId": "owner-one", "claimedAt": 100, "lastHeartbeatAt": 101,
        }
        observed = inspect_workboard_launch(receipt, runs)
        self.assertIsNone(observed.launch_claim_owner_id)
        self.assertIsNone(observed.launch_claim_generation)
        result = inspect_worker_stop_candidate(receipt, observed, claim)
        self.assertIn("immutable_launch_claim_generation_required", result.blockers)
        self.assertFalse(result.release_authorized)

    def test_bound_snapshot_is_only_a_candidate_after_claim_release(self):
        receipt, runs, claim = self.subject()
        observed = inspect_workboard_launch(receipt, runs)
        result = inspect_worker_stop_candidate(receipt, observed, claim)
        self.assertEqual(result.phase, "candidate")
        self.assertNotIn("immutable_launch_claim_generation_required", result.blockers)
        self.assertIn("trusted_owner_authentication_required", result.blockers)
        self.assertIn("owner_fence_readback_required", result.blockers)
        self.assertFalse(result.release_authorized)

    def test_candidate_must_match_released_launch_owner_generation_and_time(self):
        receipt, runs, claim = self.subject()
        observed = inspect_workboard_launch(receipt, runs)
        for field, value, error in (
            ("owner_id", "replacement", "owner does not match launch"),
            ("claim_generation", 99, "generation does not match launch"),
            ("stopped_at", 99, "predates launch claim"),
        ):
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, error):
                inspect_worker_stop_candidate(receipt, observed, {**claim, field: value})

    def test_replacement_current_claim_cannot_form_original_stop_candidate(self):
        receipt, runs, claim = self.subject()
        for owner, generation in (("replacement", 100), ("owner-one", 102)):
            with self.subTest(owner=owner, generation=generation):
                response = deepcopy(runs)
                response["card"]["metadata"]["claim"] = {
                    "ownerId": owner, "claimedAt": generation, "lastHeartbeatAt": 103,
                }
                observed = inspect_workboard_launch(receipt, response)
                with self.assertRaisesRegex(ValueError, "Workboard claim"):
                    inspect_worker_stop_candidate(receipt, observed, claim)

    def test_direct_readback_construction_rejects_partial_snapshot(self):
        receipt, runs, _ = self.subject()
        observed = inspect_workboard_launch(receipt, runs)
        with self.assertRaisesRegex(ValueError, "launch claim"):
            replace(observed, launch_claim_generation=None)


if __name__ == "__main__":
    unittest.main()
