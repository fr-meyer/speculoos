from __future__ import annotations

import argparse
import copy
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

from speculoos.changes_requested import reduce_changes_requested_event
from speculoos.composer_attestation import build_worker_envelope, validate_worker_receipt
from speculoos.cycle_ledger import CycleLedger
from speculoos.mergeguez_readback import collect_mergeguez_readback
from speculoos.pr_automation_integration import REQUIRED_LANES, compose_integration_receipt
from speculoos.publish_rereview_plan import collect_publish_rereview_plan
from speculoos.repair_scope import collect_repair_scope, collect_repair_validation


ROOT = Path(__file__).resolve().parents[1]
HARNESS_PATH = ROOT / "fixtures" / "pr-automation-lane-07-dogfood" / "acceptance_harness.py"
SCENARIO_PATH = ROOT / "fixtures" / "pr-automation-lane-07-dogfood" / "scenario.json"
REPOSITORY = "fr-meyer/speculoos"
PULL_REQUEST = 308
BASE = "dev"
BRANCH = "speculoos/dogfood/non-merge"
HEAD = "1" * 40
NEW_HEAD = "2" * 40


def load_harness():
    spec = importlib.util.spec_from_file_location("pr_automation_actual_integration_harness", HARNESS_PATH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ActualLaneIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.harness = load_harness()
        cls.scenario = json.loads(SCENARIO_PATH.read_text(encoding="utf-8"))

    @staticmethod
    def _write_json(root: Path, name: str, value: object) -> str:
        path = root / name
        path.write_text(json.dumps(value), encoding="utf-8")
        return str(path)

    def _event_receipt(self) -> dict[str, object]:
        event = {
            "kind": "pull_request_review",
            "event_id": "review-actual-integration",
            "repository": REPOSITORY,
            "pull_request": {
                "number": PULL_REQUEST,
                "base": {"ref": BASE},
                "head": {"ref": BRANCH, "sha": HEAD},
            },
            "review": {"state": "changes_requested"},
            "cycle": 1,
        }
        return reduce_changes_requested_event({}, event)

    def _readback_receipt(self) -> dict[str, object]:
        payload = {
            "repo": REPOSITORY,
            "number": PULL_REQUEST,
            "state": "open",
            "draft": False,
            "base": {"repo": REPOSITORY, "ref": BASE, "sha": "f" * 40},
            "head": {"repo": REPOSITORY, "ref": BRANCH, "sha": HEAD},
            "checks": {
                "ready": True,
                "check_runs": [
                    {"name": "tests", "status": "completed", "conclusion": "success"}
                ],
            },
            "reviews": [
                {
                    "user_login": "mergeguez[bot]",
                    "state": "CHANGES_REQUESTED",
                    "commit_id": HEAD,
                    "html_url": "https://github.com/fr-meyer/speculoos/pull/308#review",
                }
            ],
            "sanitized_findings": [
                {
                    "id": "MG-1",
                    "category": "exact_head",
                    "severity": "blocker",
                    "status": "changes_requested",
                    "path": "src/speculoos/pr_automation_integration.py",
                    "line": 1,
                    "head_sha": HEAD,
                    "summary": "Bind every lane to the exact integration identity.",
                }
            ],
        }
        return collect_mergeguez_readback(
            payload,
            expected_repository=REPOSITORY,
            expected_pull_request=PULL_REQUEST,
            expected_base=BASE,
            expected_head_branch=BRANCH,
            expected_head_sha=HEAD,
        )

    def _scope_and_validation(self) -> tuple[dict[str, object], dict[str, object]]:
        scope = collect_repair_scope(
            {
                "repository": REPOSITORY,
                "pull_request": PULL_REQUEST,
                "base_branch": BASE,
                "head_sha": HEAD,
                "allowed_paths": [
                    "src/speculoos/pr_automation_integration.py",
                    "tests/test_pr_automation_actual_integration.py",
                ],
                "changed_files": ["src/speculoos/pr_automation_integration.py"],
                "findings": [
                    {
                        "id": "MG-1",
                        "status": "changes_requested",
                        "path": "src/speculoos/pr_automation_integration.py",
                        "head_sha": HEAD,
                    }
                ],
                "acceptance": [
                    {
                        "finding_id": "MG-1",
                        "files": ["tests/test_pr_automation_actual_integration.py"],
                    }
                ],
                "metadata": {
                    "task_id": "pr-308-actual-integration",
                    "status": "repair",
                    "head_sha": HEAD,
                },
            }
        )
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
        return scope, collect_repair_validation(scope, gates)

    def _composer_receipt(self, scope: dict[str, object]) -> dict[str, object]:
        attestation = {
            "attested": True,
            "selector": "composer-2.5",
            "profile": "composer-2.5",
            "model": "composer-2.5",
            "runtime_id": "runtime-actual-integration",
            "head_sha": HEAD,
            "scope_digest": scope["scope_digest"],
            "capabilities": ["read", "edit"],
        }
        envelope = build_worker_envelope(
            scope=scope,
            finding_ids=["MG-1"],
            prompt="Fix only the exact reviewed integration finding.",
            attestation=attestation,
        )
        return validate_worker_receipt(
            {
                "status": "succeeded",
                "head_sha": HEAD,
                "scope_digest": scope["scope_digest"],
                "envelope_digest": envelope["envelope_digest"],
                "changed_files": ["src/speculoos/pr_automation_integration.py"],
                "capabilities": ["read", "edit"],
            },
            envelope=envelope,
        )

    def _publish_receipt(self, root: Path) -> dict[str, object]:
        def pr_state(head_sha: str) -> dict[str, object]:
            return {
                "repo": REPOSITORY,
                "number": PULL_REQUEST,
                "state": "open",
                "draft": False,
                "base": {"repo": REPOSITORY, "ref": BASE},
                "head": {"repo": REPOSITORY, "ref": BRANCH, "sha": head_sha},
            }

        post = pr_state(NEW_HEAD)
        post["mergeguez_review"] = {"status": "pending", "reviewed_head_sha": NEW_HEAD}
        args = argparse.Namespace(
            repo=str(root),
            repo_slug=REPOSITORY,
            base=BASE,
            branch=BRANCH,
            pr=str(PULL_REQUEST),
            pre_state=self._write_json(root, "pre.json", pr_state(HEAD)),
            publication_receipt=self._write_json(
                root,
                "publication.json",
                {
                    "status": "published",
                    "repo": REPOSITORY,
                    "number": PULL_REQUEST,
                    "base": BASE,
                    "branch": BRANCH,
                    "expected_head_sha": HEAD,
                    "new_head_sha": NEW_HEAD,
                },
            ),
            review_request_receipt=self._write_json(
                root,
                "review-request.json",
                {
                    "status": "completed",
                    "repo": REPOSITORY,
                    "number": PULL_REQUEST,
                    "base": BASE,
                    "branch": BRANCH,
                    "expected_head_sha": NEW_HEAD,
                    "reviewer": "mergeguez",
                    "requested": True,
                },
            ),
            post_state=self._write_json(root, "post.json", post),
            expected_old_head_sha=None,
        )
        return collect_publish_rereview_plan(args)

    def _cycle_receipt(self) -> dict[str, object]:
        ledger = CycleLedger(
            "fr-meyer/speculoos/pr-308/actual-integration",
            repository=REPOSITORY,
            pull_request=PULL_REQUEST,
            head_sha=HEAD,
        )
        ledger.start_cycle(1, now=100)
        ledger.claim("actual-integration-lease", now=101)
        return ledger.complete("actual-integration-lease", now=102)

    def _actual_receipts(self, root: Path) -> dict[str, dict[str, object]]:
        scope, validation = self._scope_and_validation()
        return {
            "event_idempotency": self._event_receipt(),
            "mergeguez_readback": self._readback_receipt(),
            "composer_attestation": self._composer_receipt(scope),
            "repair_scope_validation": validation,
            "publish_rereview": self._publish_receipt(root),
            "cycle_ledger": self._cycle_receipt(),
            "dogfood": self.harness.run_document(copy.deepcopy(self.scenario)),
        }

    def test_composes_actual_outputs_from_all_seven_lane_producers(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            receipt = compose_integration_receipt(
                self._actual_receipts(Path(directory)),
                repository=REPOSITORY,
                pull_request=PULL_REQUEST,
                head_sha=HEAD,
            )

        self.assertEqual(receipt["status"], "passed", receipt["blockers"])
        self.assertEqual(set(receipt["lanes"]), set(REQUIRED_LANES))
        for lane in REQUIRED_LANES:
            with self.subTest(lane=lane):
                self.assertEqual(receipt["lanes"][lane]["repository"], REPOSITORY)
                self.assertEqual(receipt["lanes"][lane]["pull_request"], PULL_REQUEST)
                self.assertEqual(receipt["lanes"][lane]["head_sha"], HEAD)

    def test_actual_outputs_fail_closed_when_identity_is_stale_or_unbound(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            stale = self._actual_receipts(Path(directory))
            stale["mergeguez_readback"]["facts"]["head_sha"] = "f" * 40
            stale_receipt = compose_integration_receipt(
                stale,
                repository=REPOSITORY,
                pull_request=PULL_REQUEST,
                head_sha=HEAD,
            )

            unbound = self._actual_receipts(Path(directory))
            ledger = CycleLedger("unbound-actual-integration")
            ledger.start_cycle(1, now=100)
            ledger.claim("unbound-lease", now=101)
            unbound["cycle_ledger"] = ledger.complete("unbound-lease", now=102)
            unbound_receipt = compose_integration_receipt(
                unbound,
                repository=REPOSITORY,
                pull_request=PULL_REQUEST,
                head_sha=HEAD,
            )

        self.assertEqual(stale_receipt["status"], "blocked")
        self.assertIn("mergeguez_readback:stale_or_mismatched_head_sha", stale_receipt["blockers"])
        self.assertEqual(unbound_receipt["status"], "blocked")
        self.assertIn("cycle_ledger:repository_identity_mismatch", unbound_receipt["blockers"])

    def test_actual_outputs_fail_closed_when_producer_contract_is_forged(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            event_outputs = self._actual_receipts(Path(directory))
            event_outputs["event_idempotency"]["event"]["status"] = "rejected"
            event_receipt = compose_integration_receipt(
                event_outputs,
                repository=REPOSITORY,
                pull_request=PULL_REQUEST,
                head_sha=HEAD,
            )

            dogfood_outputs = self._actual_receipts(Path(directory))
            dogfood_outputs["dogfood"]["mode"] = "provider_live"
            dogfood_receipt = compose_integration_receipt(
                dogfood_outputs,
                repository=REPOSITORY,
                pull_request=PULL_REQUEST,
                head_sha=HEAD,
            )

        self.assertEqual(event_receipt["status"], "blocked")
        self.assertIn(
            "event_idempotency:adapter_producer_contract_not_passed",
            event_receipt["blockers"],
        )
        self.assertEqual(dogfood_receipt["status"], "blocked")
        self.assertIn(
            "dogfood:adapter_producer_contract_not_passed",
            dogfood_receipt["blockers"],
        )

    def test_actual_producer_blocker_contracts_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            outputs = self._actual_receipts(Path(directory))
            outputs["mergeguez_readback"].pop("blockers")
            outputs["composer_attestation"]["blockers"] = "not-a-list"
            outputs["repair_scope_validation"]["blockers"] = ["validation_failed"]

            receipt = compose_integration_receipt(
                outputs,
                repository=REPOSITORY,
                pull_request=PULL_REQUEST,
                head_sha=HEAD,
            )

        self.assertEqual(receipt["status"], "blocked")
        self.assertIn(
            "mergeguez_readback:adapter_producer_blockers_missing", receipt["blockers"]
        )
        self.assertIn(
            "composer_attestation:adapter_producer_blockers_malformed", receipt["blockers"]
        )
        self.assertIn(
            "repair_scope_validation:adapter_producer_has_blockers", receipt["blockers"]
        )
