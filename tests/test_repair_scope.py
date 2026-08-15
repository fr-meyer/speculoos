from __future__ import annotations

import unittest

from speculoos.repair_scope import collect_repair_scope, collect_repair_validation


HEAD = "a" * 40


def payload(**overrides: object) -> dict[str, object]:
    value: dict[str, object] = {
        "repository": "fr-meyer/speculoos",
        "pull_request": 318,
        "base_branch": "dev",
        "head_sha": HEAD,
        "allowed_paths": ["src/speculoos/repair_scope.py", "tests/test_repair_scope.py"],
        "changed_files": ["src/speculoos/repair_scope.py", "tests/test_repair_scope.py"],
        "findings": [
            {
                "id": "MG-1",
                "status": "changes_requested",
                "path": "src/speculoos/repair_scope.py",
                "head_sha": HEAD,
            }
        ],
        "acceptance": [{"finding_id": "MG-1", "files": ["tests/test_repair_scope.py"]}],
        "metadata": {"task_id": "pr-318-repair", "status": "repair", "head_sha": HEAD},
    }
    value.update(overrides)
    return value


class RepairScopeTests(unittest.TestCase):
    def test_maps_sanitized_finding_to_explicit_in_scope_acceptance_file(self) -> None:
        report = collect_repair_scope(payload())
        self.assertEqual(report["status"], "scoped")
        self.assertEqual(report["acceptance"], {"MG-1": ["tests/test_repair_scope.py"]})
        self.assertEqual(len(report["scope_digest"]), 64)
        self.assertEqual(report["blockers"], [])

    def test_rejects_noncanonical_repository_slugs(self) -> None:
        for repository in ("owner/repo/extra", "/repo", "owner/../repo", "owner/.."):
            with self.subTest(repository=repository):
                report = collect_repair_scope(payload(repository=repository))
                self.assertEqual(report["status"], "blocked")
                self.assertIn(
                    "repository must be a canonical owner/repository slug", report["blockers"]
                )

    def test_rejects_boolean_pull_request_identity(self) -> None:
        report = collect_repair_scope(payload(pull_request=True))
        self.assertEqual(report["status"], "blocked")
        self.assertIn("pull_request must be a positive integer", report["blockers"])

    def test_rejects_absent_findings(self) -> None:
        report = collect_repair_scope(payload(findings=[]))
        self.assertEqual(report["status"], "blocked")
        self.assertIn("sanitized findings are absent; refusing repair scope", report["blockers"])

    def test_rejects_stale_finding_and_head_drift(self) -> None:
        report = collect_repair_scope(
            payload(findings=[{"id": "MG-1", "status": "open", "path": "src/speculoos/repair_scope.py", "head_sha": "b" * 40}])
        )
        self.assertEqual(report["status"], "blocked")
        self.assertTrue(any("finding MG-1 is stale" in blocker for blocker in report["blockers"]))

    def test_rejects_ambiguous_mapping_and_out_of_scope_file(self) -> None:
        report = collect_repair_scope(
            payload(
                acceptance=[
                    {"finding_id": "MG-1", "path": "tests/test_repair_scope.py"},
                    {"finding_id": "MG-1", "path": "README.md"},
                ],
                changed_files=["README.md", "src/speculoos/repair_scope.py"],
            )
        )
        self.assertEqual(report["status"], "blocked")
        self.assertTrue(any("acceptance mapping is ambiguous" in blocker for blocker in report["blockers"]))
        self.assertIn("changed file is outside allowed scope: README.md", report["blockers"])

    def test_requires_all_gates_and_manual_approval(self) -> None:
        scope = collect_repair_scope(payload())
        receipt = collect_repair_validation(scope, {})
        self.assertEqual(receipt["status"], "blocked")
        self.assertIn("manual publication approval is required before any publish/re-review action", receipt["blockers"])
        self.assertEqual(receipt["publication"]["allowed"], False)

    def test_passed_local_gates_still_stop_at_manual_gate(self) -> None:
        scope = collect_repair_scope(payload())
        gates = {
            name: {"status": "passed", "head_sha": HEAD, "exit_code": 0}
            for name in ("diff", "metadata", "compile", "tests")
        }
        gates["metadata"]["task_id"] = scope["metadata"]["task_id"]
        gates["scope"] = {"status": "passed", "head_sha": HEAD, "scope_digest": scope["scope_digest"]}
        receipt = collect_repair_validation(scope, gates)
        self.assertEqual(receipt["status"], "manual_gate_required")
        self.assertEqual(receipt["manual_gate"]["status"], "required")
        self.assertEqual(receipt["publication"]["allowed"], False)

    def test_blocked_scope_remains_blocked_when_all_gate_receipts_pass(self) -> None:
        scope = collect_repair_scope(payload(findings=[]))
        gates = {
            name: {"status": "passed", "head_sha": HEAD, "exit_code": 0}
            for name in ("diff", "metadata", "compile", "tests")
        }
        gates["metadata"]["task_id"] = scope["metadata"]["task_id"]
        gates["scope"] = {
            "status": "passed",
            "head_sha": HEAD,
            "scope_digest": scope["scope_digest"],
        }

        receipt = collect_repair_validation(scope, gates)

        self.assertEqual(receipt["status"], "blocked")
        self.assertIn("repair scope is not valid", receipt["blockers"])

    def test_exact_manual_approval_makes_publication_eligible_but_not_merge(self) -> None:
        scope = collect_repair_scope(payload())
        gates = {
            name: {"status": "passed", "head_sha": HEAD, "exit_code": 0}
            for name in ("diff", "metadata", "compile", "tests")
        }
        gates["metadata"]["task_id"] = scope["metadata"]["task_id"]
        gates["scope"] = {"status": "passed", "head_sha": HEAD, "scope_digest": scope["scope_digest"]}
        approval = {
            "approved": True,
            "repository": scope["repository"],
            "head_sha": HEAD,
            "scope_digest": scope["scope_digest"],
        }
        receipt = collect_repair_validation(scope, gates, approval)
        self.assertEqual(receipt["status"], "ready_for_publication")
        self.assertEqual(receipt["publication"], {"allowed": True, "merge": False, "review_request": False})

    def test_stale_gate_receipt_is_blocked(self) -> None:
        scope = collect_repair_scope(payload())
        gates = {
            name: {"status": "passed", "head_sha": "b" * 40, "exit_code": 0}
            for name in ("diff", "scope", "metadata", "compile", "tests")
        }
        receipt = collect_repair_validation(scope, gates)
        self.assertEqual(receipt["status"], "blocked")
        self.assertTrue(any("gate evidence is stale" in blocker for blocker in receipt["blockers"]))


if __name__ == "__main__":
    unittest.main()
