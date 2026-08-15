import copy
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
FIXTURE_DIR = ROOT / "fixtures" / "pr-automation-lane-07-dogfood"
HARNESS_PATH = FIXTURE_DIR / "acceptance_harness.py"
SCENARIO_PATH = FIXTURE_DIR / "scenario.json"


def load_harness():
    spec = importlib.util.spec_from_file_location("pr_automation_dogfood_harness", HARNESS_PATH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ProviderFreeDogfoodTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.harness = load_harness()
        cls.document = json.loads(SCENARIO_PATH.read_text(encoding="utf-8"))

    def run_cli_document(self, document):
        with tempfile.TemporaryDirectory() as directory:
            scenario = Path(directory) / "scenario.json"
            scenario.write_text(json.dumps(document), encoding="utf-8")
            command = [sys.executable, str(HARNESS_PATH), "--scenario", str(scenario), "--json"]
            return subprocess.run(command, check=False, capture_output=True, text=True)

    def test_fixture_is_complete_and_all_cases_pass(self):
        receipt = self.harness.run_document(self.document)
        self.assertTrue(receipt["summary"]["all_passed"])
        self.assertEqual(receipt["summary"]["cases"], 7)
        self.assertEqual(receipt["summary"]["failed"], 0)

    def test_policy_rejects_more_than_two_cycles(self):
        document = copy.deepcopy(self.document)
        document["policy"]["max_cycles"] = 3

        with self.assertRaisesRegex(self.harness.ContractError, "between 1 and 2"):
            self.harness.run_document(document)

    def test_workflow_dispatch_requires_explicit_supported_reason(self):
        root = self.document
        pr = root["seed"]["pull_request"]
        canonical_event = copy.deepcopy(root["cases"][4]["cycles"][0]["events"][0])
        self.assertEqual(canonical_event["kind"], "workflow_dispatch")

        for label, reason in (("missing", None), ("unsupported", "retry")):
            with self.subTest(label=label):
                event = copy.deepcopy(canonical_event)
                if reason is None:
                    event.pop("reason")
                else:
                    event["reason"] = reason

                document = copy.deepcopy(root)
                document["cases"][4]["cycles"][0]["events"] = [event]
                completed = self.run_cli_document(document)
                self.assertEqual(completed.returncode, 2)
                self.assertEqual(completed.stderr, "")
                receipt = json.loads(completed.stdout)
                self.assertEqual(receipt["status"], "invalid_contract")
                self.assertIn(
                    "reason must be changes_requested or manual",
                    receipt["error"],
                )

                decision = self.harness._event_decision(
                    event,
                    root=root,
                    pr=pr,
                    head_sha=pr["head_sha"],
                    cycle=1,
                    seen_ids=set(),
                    seen_keys=set(),
                )
                self.assertEqual(decision["decision"], "unsupported_noop")

    def test_cli_rejects_malformed_nested_contracts_without_tracebacks(self):
        malformed_cycle = copy.deepcopy(self.document)
        malformed_cycle["cases"][0]["cycles"] = [None]

        malformed_event = copy.deepcopy(self.document)
        malformed_event["cases"][0]["cycles"][0]["events"] = [None]

        malformed_finding = copy.deepcopy(self.document)
        malformed_finding["cases"][0]["cycles"][0]["findings"] = [None]

        malformed_path = copy.deepcopy(self.document)
        malformed_path["cases"][0]["cycles"][0]["scope_check"]["allowed_paths"] = [{}]

        cases = (
            ("cycle", malformed_cycle, "cycles[0] must be an object"),
            ("event", malformed_event, "events[0] must be an object"),
            ("finding", malformed_finding, "findings[0] must be an object"),
            ("path", malformed_path, "allowed_paths[0] must be a non-empty string"),
        )
        for label, document, expected_error in cases:
            with self.subTest(label=label):
                completed = self.run_cli_document(document)
                self.assertEqual(completed.returncode, 2)
                self.assertEqual(completed.stderr, "")
                receipt = json.loads(completed.stdout)
                self.assertEqual(receipt["status"], "invalid_contract")
                self.assertIn(expected_error, receipt["error"])

    def test_cli_rejects_noncanonical_repository_identities(self):
        malformed_root = copy.deepcopy(self.document)
        malformed_root["repository"] = "owner/repo/extra"

        malformed_event = copy.deepcopy(self.document)
        malformed_event["cases"][0]["cycles"][0]["events"][0]["repository"] = "owner/.."

        for label, document, field in (
            ("root", malformed_root, "repository"),
            ("event", malformed_event, ".repository"),
        ):
            with self.subTest(label=label):
                completed = self.run_cli_document(document)
                self.assertEqual(completed.returncode, 2)
                self.assertEqual(completed.stderr, "")
                receipt = json.loads(completed.stdout)
                self.assertEqual(receipt["status"], "invalid_contract")
                self.assertIn(field, receipt["error"])
                self.assertIn("canonical owner/repository slug", receipt["error"])

    def test_duplicate_and_stale_events_are_noops(self):
        receipt = self.harness.run_document(self.document)
        run = next(item for item in receipt["runs"] if item["case_id"] == "duplicate-and-stale-events")
        self.assertEqual(run["counts"]["duplicate_noops"], 1)
        self.assertEqual(run["counts"]["stale_noops"], 1)
        self.assertEqual(run["counts"]["accepted_events"], 1)
        self.assertIn("cycle_1_awaiting_manual_publication", run["transitions"])

    def test_rejected_event_cannot_poison_a_later_canonical_identity(self):
        root = self.document
        pr = root["seed"]["pull_request"]
        valid = copy.deepcopy(root["cases"][0]["cycles"][0]["events"][0])
        valid.update(
            {
                "event_id": "evt-valid-after-stale",
                "idempotency_key": "caller-controlled-shared-key",
            }
        )
        stale = copy.deepcopy(valid)
        stale.update(
            {
                "event_id": "evt-stale-first",
                "head_sha": "0" * 40,
            }
        )
        seen_ids: set[str] = set()
        seen_keys: set[str] = set()

        stale_result = self.harness._event_decision(
            stale,
            root=root,
            pr=pr,
            head_sha=pr["head_sha"],
            cycle=1,
            seen_ids=seen_ids,
            seen_keys=seen_keys,
        )
        valid_result = self.harness._event_decision(
            valid,
            root=root,
            pr=pr,
            head_sha=pr["head_sha"],
            cycle=1,
            seen_ids=seen_ids,
            seen_keys=seen_keys,
        )

        self.assertEqual(stale_result["decision"], "stale_noop")
        self.assertEqual(valid_result["decision"], "accepted")
        self.assertNotEqual(valid_result["key"], valid["idempotency_key"])

    def test_fail_closed_composer_scope_and_validation_cases(self):
        receipt = self.harness.run_document(self.document)
        by_id = {run["case_id"]: run for run in receipt["runs"]}
        self.assertEqual(by_id["composer-attestation-missing"]["reason"], "composer_attestation_missing")
        self.assertEqual(by_id["composer-model-mismatch"]["reason"], "composer_model_mismatch")
        self.assertEqual(by_id["scope-failure"]["reason"], "scope_validation_failed")
        self.assertEqual(by_id["validation-failure"]["reason"], "validation_failed")
        for case_id in ("composer-attestation-missing", "composer-model-mismatch", "scope-failure", "validation-failure"):
            self.assertNotIn("cycle_1_awaiting_manual_publication", by_id[case_id]["transitions"])

    def test_successful_cycle_requires_fresh_exact_head_and_manual_gate(self):
        receipt = self.harness.run_document(self.document)
        run = next(item for item in receipt["runs"] if item["case_id"] == "successful-bounded-cycle")
        evidence = run["cycle_results"][0]["evidence"]
        self.assertEqual(run["status"], "awaiting_manual_publication")
        self.assertEqual(evidence["fresh_exact_head"], "2" * 40)
        self.assertTrue(receipt["summary"]["manual_gate_required"])
        self.assertFalse(receipt["summary"]["merge_attempted"])

    def test_exhaustion_is_explicit_and_bounded(self):
        receipt = self.harness.run_document(self.document)
        run = next(item for item in receipt["runs"] if item["case_id"] == "cycle-exhaustion")
        self.assertEqual(run["status"], "exhausted")
        self.assertEqual(run["reason"], "max_cycles_exhausted")
        self.assertEqual(len(run["cycle_results"]), 2)
        self.assertEqual(run["cycle_results"][0]["reason"], "validation_failed")
        self.assertEqual(run["cycle_results"][0]["next_head_sha"], "2" * 40)
        self.assertEqual(run["counts"]["evaluated_failed_cycles"], 2)
        self.assertIn("cycle_1_head_transition_validated", run["transitions"])
        self.assertIn("cycle_budget_exhausted", run["transitions"])

    def test_unadmitted_final_cycle_cannot_exhaust_budget(self):
        document = copy.deepcopy(self.document)
        case = next(item for item in document["cases"] if item["id"] == "cycle-exhaustion")
        case["cycles"][1]["events"][0]["head_sha"] = "3" * 40
        case["expected"] = {"status": "blocked", "reason": "no_admitted_event"}

        receipt = self.harness.run_document(document)
        run = next(item for item in receipt["runs"] if item["case_id"] == "cycle-exhaustion")

        self.assertEqual(run["status"], "blocked")
        self.assertEqual(run["reason"], "no_admitted_event")
        self.assertEqual(len(run["cycle_results"]), 2)
        self.assertEqual(run["cycle_results"][1]["reason"], "no_admitted_event")
        self.assertEqual(run["counts"]["evaluated_failed_cycles"], 1)
        self.assertNotIn("cycle_budget_exhausted", run["transitions"])
        self.assertIn("blocked_fail_closed", run["transitions"])

    def test_head_chain_drift_cannot_exhaust_budget(self):
        document = copy.deepcopy(self.document)
        case = next(item for item in document["cases"] if item["id"] == "cycle-exhaustion")
        case["cycles"][1]["head_sha"] = "3" * 40
        case["expected"] = {"status": "blocked", "reason": "head_chain_drift"}

        receipt = self.harness.run_document(document)
        run = next(item for item in receipt["runs"] if item["case_id"] == "cycle-exhaustion")

        self.assertEqual(run["status"], "blocked")
        self.assertEqual(run["reason"], "head_chain_drift")
        self.assertEqual(len(run["cycle_results"]), 2)
        self.assertEqual(run["cycle_results"][1]["reason"], "head_chain_drift")
        self.assertEqual(run["counts"]["evaluated_failed_cycles"], 1)
        self.assertNotIn("cycle_budget_exhausted", run["transitions"])
        self.assertIn("blocked_fail_closed", run["transitions"])

    def test_failed_cycle_cannot_advance_without_fresh_head_evidence(self):
        document = copy.deepcopy(self.document)
        case = next(item for item in document["cases"] if item["id"] == "cycle-exhaustion")
        case["cycles"][0].pop("fresh_evidence")
        case["expected"] = {"status": "blocked", "reason": "validation_failed"}

        receipt = self.harness.run_document(document)
        run = next(item for item in receipt["runs"] if item["case_id"] == "cycle-exhaustion")

        self.assertEqual(run["status"], "blocked")
        self.assertEqual(run["reason"], "validation_failed")
        self.assertEqual(len(run["cycle_results"]), 1)
        self.assertIn("cycle_1_head_transition_unproven", run["transitions"])
        self.assertNotIn("cycle_2_admitted", run["transitions"])

    def test_stale_fresh_review_cannot_advance_head(self):
        document = copy.deepcopy(self.document)
        case = next(item for item in document["cases"] if item["id"] == "cycle-exhaustion")
        case["cycles"][0]["fresh_evidence"]["review"]["head_sha"] = "3" * 40
        case["expected"] = {"status": "blocked", "reason": "validation_failed"}

        receipt = self.harness.run_document(document)
        run = next(item for item in receipt["runs"] if item["case_id"] == "cycle-exhaustion")

        self.assertEqual(run["status"], "blocked")
        self.assertEqual(run["reason"], "validation_failed")
        self.assertEqual(len(run["cycle_results"]), 1)
        self.assertIn("cycle_1_head_transition_unproven", run["transitions"])
        self.assertNotIn("cycle_2_admitted", run["transitions"])

    def test_forbidden_live_review_cannot_advance_or_self_certify(self):
        document = copy.deepcopy(self.document)
        case = next(item for item in document["cases"] if item["id"] == "cycle-exhaustion")
        case["cycles"][0]["fresh_evidence"]["review"]["state"] = "requested_live"

        receipt = self.harness.run_document(document)
        run = next(item for item in receipt["runs"] if item["case_id"] == "cycle-exhaustion")

        self.assertEqual(run["status"], "blocked")
        self.assertEqual(run["reason"], "validation_failed")
        self.assertEqual(len(run["cycle_results"]), 1)
        self.assertIn("cycle_1_head_transition_unproven", run["transitions"])
        self.assertNotIn("cycle_2_admitted", run["transitions"])
        self.assertFalse(run["passed"])
        self.assertFalse(receipt["summary"]["all_passed"])

    def test_external_action_counters_are_zero(self):
        receipt = self.harness.run_document(self.document)
        self.assertTrue(all(value == 0 for value in receipt["external_actions"].values()))
        self.assertFalse(receipt["policy"]["merge_allowed"])
        self.assertFalse(receipt["policy"]["live_writes_allowed"])

    def test_cli_emits_deterministic_json_and_success_exit(self):
        command = [sys.executable, str(HARNESS_PATH), "--scenario", str(SCENARIO_PATH), "--json"]
        first = subprocess.run(command, check=False, capture_output=True, text=True)
        second = subprocess.run(command, check=False, capture_output=True, text=True)
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(first.stdout, second.stdout)
        parsed = json.loads(first.stdout)
        self.assertTrue(parsed["summary"]["all_passed"])
        self.assertEqual(first.stderr, "")


if __name__ == "__main__":
    unittest.main()
