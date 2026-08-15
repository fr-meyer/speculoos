from __future__ import annotations

import copy
import unittest

from speculoos.pr_automation_integration import (
    LANE_ENVELOPE_SCHEMA,
    REQUIRED_LANES,
    compose_integration_receipt,
)
from speculoos.repair_scope import collect_repair_validation


HEAD = "a" * 40
REPOSITORY = "fr-meyer/speculoos"
PULL_REQUEST = 314


def receipts() -> dict[str, dict[str, object]]:
    result = {
        lane: {
            "schema": LANE_ENVELOPE_SCHEMA,
            "lane": lane,
            "status": "passed",
            "repository": REPOSITORY,
            "pull_request": PULL_REQUEST,
            "head_sha": HEAD,
            "blockers": [],
            "provider_invoked": False,
            "write_permitted": False,
        }
        for lane in REQUIRED_LANES
    }
    result["cycle_ledger"].update({"max_cycles": 2, "status": "completed"})
    result["dogfood"] = {
        "schema": LANE_ENVELOPE_SCHEMA,
        "lane": "dogfood",
        "repository": REPOSITORY,
        "pull_request": PULL_REQUEST,
        "head_sha": HEAD,
        "status": "completed",
        "summary": {"all_passed": True},
        "blockers": [],
        "external_actions": {"provider": 0, "broker": 0, "github": 0, "notifications": 0},
    }
    return result


class IntegrationReceiptTests(unittest.TestCase):
    def test_composes_all_lanes_into_no_write_receipt(self) -> None:
        source = receipts()
        before = copy.deepcopy(source)
        receipt = compose_integration_receipt(source, repository="fr-meyer/speculoos", pull_request=314, head_sha=HEAD)

        self.assertEqual(receipt["status"], "passed")
        self.assertEqual(set(receipt["lanes"]), set(REQUIRED_LANES))
        self.assertFalse(receipt["provider_invoked"])
        self.assertFalse(receipt["write_permitted"])
        self.assertFalse(receipt["publication_allowed"])
        self.assertEqual(receipt["external_actions"], {"provider": 0, "broker": 0, "github": 0, "notifications": 0})
        self.assertEqual(source, before)

    def test_lane_specific_success_statuses_compose(self) -> None:
        source = receipts()
        source["event_idempotency"]["status"] = "admitted"
        source["mergeguez_readback"]["status"] = "ok"
        source["composer_attestation"]["status"] = "accepted"
        source["repair_scope_validation"]["status"] = "manual_gate_required"
        source["publish_rereview"]["status"] = "completed"
        source["cycle_ledger"]["status"] = "completed"
        source["dogfood"]["status"] = "awaiting_manual_publication"

        receipt = compose_integration_receipt(
            source,
            repository="fr-meyer/speculoos",
            pull_request=314,
            head_sha=HEAD,
        )

        self.assertEqual(receipt["status"], "passed")
        self.assertEqual(
            {lane: summary["status"] for lane, summary in receipt["lanes"].items()},
            {lane: source[lane]["status"] for lane in REQUIRED_LANES},
        )

    def test_missing_lane_and_stale_head_fail_closed(self) -> None:
        source = receipts()
        del source["mergeguez_readback"]
        source["composer_attestation"]["head_sha"] = "b" * 40
        receipt = compose_integration_receipt(source, repository="fr-meyer/speculoos", pull_request=314, head_sha=HEAD)

        self.assertEqual(receipt["status"], "blocked")
        self.assertIn("integration:missing_lane:mergeguez_readback", receipt["blockers"])
        self.assertIn("composer_attestation:stale_or_mismatched_head_sha", receipt["blockers"])

    def test_every_lane_rejects_cross_repository_and_cross_pr_evidence(self) -> None:
        for lane in REQUIRED_LANES:
            for label, field, value, expected_blocker in (
                (
                    "cross_repository",
                    "repository",
                    "other/repository",
                    f"{lane}:repository_identity_mismatch",
                ),
                (
                    "cross_pull_request",
                    "pull_request",
                    PULL_REQUEST + 1,
                    f"{lane}:pull_request_identity_mismatch",
                ),
            ):
                with self.subTest(lane=lane, case=label):
                    source = receipts()
                    source[lane][field] = value

                    receipt = compose_integration_receipt(
                        source,
                        repository=REPOSITORY,
                        pull_request=PULL_REQUEST,
                        head_sha=HEAD,
                    )

                    self.assertEqual(receipt["status"], "blocked")
                    self.assertIn(expected_blocker, receipt["blockers"])

    def test_boolean_pull_request_identity_fails_closed(self) -> None:
        receipt = compose_integration_receipt(
            receipts(), repository="fr-meyer/speculoos", pull_request=True, head_sha=HEAD
        )

        self.assertEqual(receipt["status"], "blocked")
        self.assertIn("integration:invalid_pull_request", receipt["blockers"])

    def test_noncanonical_repository_and_boolean_cycles_fail_closed(self) -> None:
        for repository in ("owner/repo/extra", "/repo", "owner/../repo", "owner/.."):
            with self.subTest(repository=repository):
                receipt = compose_integration_receipt(
                    receipts(), repository=repository, pull_request=314, head_sha=HEAD
                )
                self.assertEqual(receipt["status"], "blocked")
                self.assertIn("integration:invalid_repository", receipt["blockers"])

        max_cycle_source = receipts()
        max_cycle_source["cycle_ledger"]["max_cycles"] = True
        max_cycle_receipt = compose_integration_receipt(
            max_cycle_source, repository="fr-meyer/speculoos", pull_request=314, head_sha=HEAD
        )
        self.assertIn(
            "cycle_ledger:cycle_budget_must_be_between_one_and_two",
            max_cycle_receipt["blockers"],
        )

        requested_cycle_source = receipts()
        requested_cycle_source["cycle_ledger"]["requested_cycle"] = True
        requested_cycle_receipt = compose_integration_receipt(
            requested_cycle_source,
            repository="fr-meyer/speculoos",
            pull_request=314,
            head_sha=HEAD,
        )
        self.assertIn(
            "cycle_ledger:requested_cycle_must_be_between_one_and_two",
            requested_cycle_receipt["blockers"],
        )

    def test_external_permission_and_cycle_four_are_never_composed(self) -> None:
        source = receipts()
        source["publish_rereview"]["publication_allowed"] = True
        source["cycle_ledger"]["requested_cycle"] = 4
        source["dogfood"]["external_actions"] = {"github": 1}
        receipt = compose_integration_receipt(source, repository="fr-meyer/speculoos", pull_request=314, head_sha=HEAD)

        self.assertEqual(receipt["status"], "blocked")
        self.assertIn("publish_rereview:publication_or_write_permission_leaked", receipt["blockers"])
        self.assertIn("cycle_ledger:out_of_scope_cycle_requested", receipt["blockers"])
        self.assertIn("dogfood:external_action_counter_nonzero", receipt["blockers"])
        self.assertFalse(receipt["parent_unblock_allowed"])

    def test_permissions_nested_in_lists_and_tuples_fail_closed(self) -> None:
        source = receipts()
        source["publish_rereview"]["steps"] = [[{"publication_allowed": True}]]
        source["composer_attestation"]["evidence"] = ({"provider_invoked": True},)

        receipt = compose_integration_receipt(
            source, repository="fr-meyer/speculoos", pull_request=314, head_sha=HEAD
        )

        self.assertEqual(receipt["status"], "blocked")
        self.assertIn(
            "publish_rereview:publication_or_write_permission_leaked", receipt["blockers"]
        )
        self.assertIn(
            "composer_attestation:live_side_effect_permission_leaked", receipt["blockers"]
        )

    def test_blocked_dogfood_lane_cannot_self_certify(self) -> None:
        source = receipts()
        source["dogfood"].update({
            "status": "blocked",
            "summary": {"all_passed": True},
        })
        receipt = compose_integration_receipt(source, repository="fr-meyer/speculoos", pull_request=314, head_sha=HEAD)

        self.assertEqual(receipt["status"], "blocked")
        self.assertIn("dogfood:unexpected_fail_closed_status", receipt["blockers"])

    def test_terminal_or_nonexecuted_statuses_never_satisfy_a_required_lane(self) -> None:
        for status in ("exhausted", "noop", "recovered"):
            with self.subTest(status=status):
                source = receipts()
                source["cycle_ledger"].update({
                    "status": status,
                    "max_cycles": 2,
                    "reason": f"cycle-{status}",
                })

                receipt = compose_integration_receipt(
                    source,
                    repository="fr-meyer/speculoos",
                    pull_request=314,
                    head_sha=HEAD,
                )

                self.assertEqual(receipt["status"], "blocked")
                self.assertIn(
                    "cycle_ledger:lane_receipt_not_passed",
                    receipt["blockers"],
                )

    def test_all_passed_does_not_admit_an_unknown_lane_status(self) -> None:
        source = receipts()
        source["dogfood"].update(
            {"status": "future-success-state", "summary": {"all_passed": True}}
        )

        receipt = compose_integration_receipt(
            source, repository="fr-meyer/speculoos", pull_request=314, head_sha=HEAD
        )

        self.assertEqual(receipt["status"], "blocked")
        self.assertIn("dogfood:lane_receipt_not_passed", receipt["blockers"])

    def test_non_dogfood_blocked_lane_cannot_self_certify(self) -> None:
        source = receipts()
        source["mergeguez_readback"].update({"status": "blocked", "all_passed": True})

        receipt = compose_integration_receipt(
            source, repository="fr-meyer/speculoos", pull_request=314, head_sha=HEAD
        )

        self.assertEqual(receipt["status"], "blocked")
        self.assertIn(
            "mergeguez_readback:unexpected_fail_closed_status", receipt["blockers"]
        )

    def test_real_ready_repair_receipt_cannot_leak_nested_publication_permission(self) -> None:
        scope = {
            "status": "scoped",
            "repository": "fr-meyer/speculoos",
            "pull_request": 314,
            "head_sha": HEAD,
            "scope_digest": "scope-digest",
            "metadata": {"task_id": "repair-task"},
            "blockers": [],
        }
        gates = {
            name: {"status": "passed", "head_sha": HEAD, "exit_code": 0}
            for name in ("diff", "compile", "tests")
        }
        gates["metadata"] = {
            "status": "passed",
            "head_sha": HEAD,
            "exit_code": 0,
            "task_id": "repair-task",
        }
        gates["scope"] = {
            "status": "passed",
            "head_sha": HEAD,
            "scope_digest": "scope-digest",
        }
        approval = {
            "approved": True,
            "repository": "fr-meyer/speculoos",
            "head_sha": HEAD,
            "scope_digest": "scope-digest",
        }
        repair_receipt = collect_repair_validation(scope, gates, approval)
        self.assertEqual(repair_receipt["status"], "ready_for_publication")
        source = receipts()
        source["repair_scope_validation"] = {**repair_receipt, "lane": "repair_scope_validation"}

        receipt = compose_integration_receipt(
            source, repository="fr-meyer/speculoos", pull_request=314, head_sha=HEAD
        )

        self.assertEqual(receipt["status"], "blocked")
        self.assertIn(
            "repair_scope_validation:publication_or_write_permission_leaked",
            receipt["blockers"],
        )

    def test_raw_lane_material_is_not_copied_into_receipt(self) -> None:
        source = receipts()
        source["event_idempotency"].update({"stdout": "secret-prompt", "token": "secret-token", "path": "/private/host"})
        receipt = compose_integration_receipt(source, repository="fr-meyer/speculoos", pull_request=314, head_sha=HEAD)
        serialized = str(receipt)

        self.assertNotIn("secret-prompt", serialized)
        self.assertNotIn("secret-token", serialized)
        self.assertNotIn("/private/host", serialized)

    def test_status_only_or_mislabeled_lane_receipts_fail_closed(self) -> None:
        source = receipts()
        source["composer_attestation"].pop("head_sha")
        source["repair_scope_validation"]["lane"] = "publish_rereview"
        receipt = compose_integration_receipt(source, repository="fr-meyer/speculoos", pull_request=314, head_sha=HEAD)

        self.assertEqual(receipt["status"], "blocked")
        self.assertIn("composer_attestation:missing_exact_head_binding", receipt["blockers"])
        self.assertIn("repair_scope_validation:lane_identity_mismatch", receipt["blockers"])

    def test_common_envelope_blockers_must_be_an_empty_list(self) -> None:
        source = receipts()
        source["composer_attestation"]["blockers"] = ["validation_failed"]
        source["repair_scope_validation"]["blockers"] = "not-a-list"

        receipt = compose_integration_receipt(
            source,
            repository=REPOSITORY,
            pull_request=PULL_REQUEST,
            head_sha=HEAD,
        )

        self.assertEqual(receipt["status"], "blocked")
        self.assertIn(
            "composer_attestation:adapter_common_envelope_has_blockers", receipt["blockers"]
        )
        self.assertIn(
            "repair_scope_validation:adapter_common_envelope_blockers_malformed",
            receipt["blockers"],
        )


if __name__ == "__main__":
    unittest.main()
