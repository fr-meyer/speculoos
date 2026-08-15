from __future__ import annotations

import unittest

from speculoos.composer_attestation import build_worker_envelope, validate_attestation, validate_worker_receipt


HEAD = "a" * 40
REPOSITORY = "fr-meyer/speculoos"
PULL_REQUEST = 318
SCOPE = "b" * 64


def attestation(**overrides: object) -> dict[str, object]:
    value: dict[str, object] = {
        "attested": True,
        "selector": "composer-2.5",
        "profile": "composer-2.5",
        "model": "composer-2.5",
        "runtime_id": "runtime-1",
        "head_sha": HEAD,
        "scope_digest": SCOPE,
        "capabilities": ["read", "edit"],
    }
    value.update(overrides)
    return value


def scope() -> dict[str, object]:
    return {
        "status": "scoped",
        "repository": REPOSITORY,
        "pull_request": PULL_REQUEST,
        "blockers": [],
        "head_sha": HEAD,
        "scope_digest": SCOPE,
        "allowed_paths": ["src/speculoos", "tests"],
        "findings": [
            {"id": "MG-1", "status": "changes_requested", "head_sha": HEAD, "path": "src/speculoos/x.py"}
        ],
    }


class ComposerAttestationTests(unittest.TestCase):
    def test_exact_attestation_passes(self) -> None:
        result = validate_attestation(attestation(), head_sha=HEAD, scope_digest=SCOPE)
        self.assertEqual(result["status"], "attested")
        self.assertEqual(result["capabilities"]["commit"], False)

    def test_missing_or_wrong_model_fails_closed(self) -> None:
        result = validate_attestation(attestation(model="gpt-5.6"), head_sha=HEAD, scope_digest=SCOPE)
        self.assertEqual(result["status"], "blocked")
        self.assertIn("model_mismatch", result["blockers"])

    def test_forbidden_capability_is_rejected(self) -> None:
        result = validate_attestation(attestation(capabilities=["read", "edit", "push"]), head_sha=HEAD, scope_digest=SCOPE)
        self.assertTrue(any(item.startswith("forbidden_capabilities:") for item in result["blockers"]))

    def test_attestation_rejects_malformed_and_unknown_capabilities(self) -> None:
        cases = (
            ({"push": True}, "attestation_capabilities_malformed"),
            ("push", "attestation_capabilities_malformed"),
            (["read", "edit", "shell"], "attestation_capability_unknown"),
        )
        for capabilities, blocker in cases:
            with self.subTest(capabilities=capabilities):
                result = validate_attestation(
                    attestation(capabilities=capabilities), head_sha=HEAD, scope_digest=SCOPE
                )
                self.assertEqual(result["status"], "blocked")
                self.assertIn(blocker, result["blockers"])

    def test_worker_envelope_is_bounded_and_scope_bound(self) -> None:
        envelope = build_worker_envelope(
            scope=scope(), finding_ids=["MG-1"], prompt="Fix only the selected finding.", attestation=attestation()
        )
        self.assertEqual(envelope["status"], "ready")
        self.assertEqual(envelope["selector"], "composer-2.5")
        self.assertEqual(envelope["repository"], REPOSITORY)
        self.assertEqual(envelope["pull_request"], PULL_REQUEST)
        self.assertEqual(envelope["capabilities"]["push"], False)
        self.assertEqual(len(envelope["envelope_digest"]), 64)

    def test_worker_envelope_requires_exact_unique_scope_finding_ids(self) -> None:
        cases = (
            (["MG-UNKNOWN"], "finding_ids_do_not_match_repair_scope"),
            ([], "finding_ids_missing"),
            (["MG-1", "MG-1"], "finding_ids_duplicate"),
        )
        for finding_ids, blocker in cases:
            with self.subTest(finding_ids=finding_ids):
                envelope = build_worker_envelope(
                    scope=scope(), finding_ids=finding_ids, prompt="Fix it.", attestation=attestation()
                )
                self.assertEqual(envelope["status"], "blocked")
                self.assertIn(blocker, envelope["blockers"])

    def test_secret_like_prompt_is_rejected(self) -> None:
        envelope = build_worker_envelope(
            scope=scope(), finding_ids=["MG-1"], prompt="token=abc123", attestation=attestation()
        )
        self.assertEqual(envelope["status"], "blocked")
        self.assertIn("prompt_contains_secret_like_material", envelope["blockers"])

    def test_stale_attestation_blocks_worker(self) -> None:
        envelope = build_worker_envelope(
            scope=scope(), finding_ids=["MG-1"], prompt="Fix it.", attestation=attestation(head_sha="c" * 40)
        )
        self.assertEqual(envelope["status"], "blocked")
        self.assertIn("attestation_head_stale_or_missing", envelope["blockers"])

    def test_receipt_accepts_only_exact_bound_changed_files(self) -> None:
        envelope = build_worker_envelope(
            scope=scope(), finding_ids=["MG-1"], prompt="Fix it.", attestation=attestation()
        )
        receipt = validate_worker_receipt(
            {"status": "succeeded", "head_sha": HEAD, "scope_digest": SCOPE, "envelope_digest": envelope["envelope_digest"], "changed_files": ["src/speculoos/x.py"], "capabilities": ["read", "edit"]},
            envelope=envelope,
        )
        self.assertEqual(receipt["status"], "accepted")
        self.assertEqual(receipt["repository"], REPOSITORY)
        self.assertEqual(receipt["pull_request"], PULL_REQUEST)
        self.assertEqual(receipt["publication_allowed"], False)

    def test_successful_worker_receipt_requires_changed_files(self) -> None:
        envelope = build_worker_envelope(
            scope=scope(), finding_ids=["MG-1"], prompt="Fix it.", attestation=attestation()
        )
        receipt = validate_worker_receipt(
            {
                "status": "succeeded",
                "head_sha": HEAD,
                "scope_digest": SCOPE,
                "envelope_digest": envelope["envelope_digest"],
                "changed_files": [],
                "capabilities": ["read", "edit"],
            },
            envelope=envelope,
        )

        self.assertEqual(receipt["status"], "blocked")
        self.assertIn("worker_receipt_changed_files_missing", receipt["blockers"])

    def test_worker_receipt_rejects_forged_or_conflicting_identity(self) -> None:
        envelope = build_worker_envelope(
            scope=scope(), finding_ids=["MG-1"], prompt="Fix it.", attestation=attestation()
        )
        raw_receipt = {
            "status": "succeeded",
            "head_sha": HEAD,
            "scope_digest": SCOPE,
            "envelope_digest": envelope["envelope_digest"],
            "changed_files": ["src/speculoos/x.py"],
            "capabilities": ["read", "edit"],
        }

        forged_envelope = dict(envelope)
        forged_envelope.pop("repository")
        forged_envelope["pull_request"] = 0
        forged = validate_worker_receipt(raw_receipt, envelope=forged_envelope)
        self.assertEqual(forged["status"], "blocked")
        self.assertIn("worker_envelope_repository_invalid", forged["blockers"])
        self.assertIn("worker_envelope_pull_request_invalid", forged["blockers"])

        conflicting = validate_worker_receipt(
            {
                **raw_receipt,
                "repository": "attacker/repository",
                "pull_request": PULL_REQUEST + 1,
            },
            envelope=envelope,
        )
        self.assertEqual(conflicting["status"], "blocked")
        self.assertIn("worker_receipt_repository_mismatch", conflicting["blockers"])
        self.assertIn("worker_receipt_pull_request_mismatch", conflicting["blockers"])

    def test_failed_worker_receipt_cannot_be_accepted(self) -> None:
        envelope = build_worker_envelope(
            scope=scope(), finding_ids=["MG-1"], prompt="Fix it.", attestation=attestation()
        )
        receipt = validate_worker_receipt(
            {
                "status": "failed",
                "head_sha": HEAD,
                "scope_digest": SCOPE,
                "envelope_digest": envelope["envelope_digest"],
                "changed_files": ["src/speculoos/x.py"],
                "capabilities": ["read", "edit"],
            },
            envelope=envelope,
        )
        self.assertEqual(receipt["status"], "blocked")
        self.assertIn("worker_receipt_reported_failure", receipt["blockers"])

    def test_worker_receipt_rejects_malformed_and_unknown_capabilities(self) -> None:
        envelope = build_worker_envelope(
            scope=scope(), finding_ids=["MG-1"], prompt="Fix it.", attestation=attestation()
        )
        cases = (
            ({"push": True}, "worker_receipt_capabilities_malformed"),
            ("push", "worker_receipt_capabilities_malformed"),
            (["read", "edit", "shell"], "worker_receipt_capability_unknown"),
        )
        for capabilities, blocker in cases:
            with self.subTest(capabilities=capabilities):
                receipt = validate_worker_receipt(
                    {
                        "status": "succeeded",
                        "head_sha": HEAD,
                        "scope_digest": SCOPE,
                        "envelope_digest": envelope["envelope_digest"],
                        "changed_files": ["src/speculoos/x.py"],
                        "capabilities": capabilities,
                    },
                    envelope=envelope,
                )
                self.assertEqual(receipt["status"], "blocked")
                self.assertIn(blocker, receipt["blockers"])

    def test_receipt_rejects_scope_expansion_and_write_capability(self) -> None:
        envelope = build_worker_envelope(
            scope=scope(), finding_ids=["MG-1"], prompt="Fix it.", attestation=attestation()
        )
        receipt = validate_worker_receipt(
            {"status": "succeeded", "head_sha": HEAD, "scope_digest": SCOPE, "envelope_digest": envelope["envelope_digest"], "changed_files": ["README.md"], "capabilities": ["read", "edit", "commit"]},
            envelope=envelope,
        )
        self.assertEqual(receipt["status"], "blocked")
        self.assertIn("worker_receipt_scope_expanded", receipt["blockers"])

    def test_invalid_paths_are_not_silently_discarded(self) -> None:
        envelope = build_worker_envelope(
            scope={**scope(), "allowed_paths": ["src/speculoos", "../outside"]},
            finding_ids=["MG-1"],
            prompt="Fix it.",
            attestation=attestation(),
        )
        self.assertEqual(envelope["status"], "blocked")
        self.assertIn("allowed_scope_contains_invalid_path", envelope["blockers"])

        valid_envelope = build_worker_envelope(
            scope=scope(), finding_ids=["MG-1"], prompt="Fix it.", attestation=attestation()
        )
        receipt = validate_worker_receipt(
            {
                "status": "succeeded",
                "head_sha": HEAD,
                "scope_digest": SCOPE,
                "envelope_digest": valid_envelope["envelope_digest"],
                "changed_files": ["src/speculoos/x.py", "../outside"],
                "capabilities": ["read", "edit"],
            },
            envelope=valid_envelope,
        )
        self.assertEqual(receipt["status"], "blocked")
        self.assertIn("worker_receipt_contains_invalid_path", receipt["blockers"])


if __name__ == "__main__":
    unittest.main()
