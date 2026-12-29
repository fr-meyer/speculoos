import copy
import importlib.util
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("independent_ci", ROOT / "scripts/ci/independent_ci.py")
ci = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(ci)


def registry():
    return {"schema_version": ci.SCHEMA, "policy_id": "test-policy", "semantics": ["head", "integration"], "runtime_profiles": {"linux": {"qualification_sha256": "1" * 64, "image": "ghcr.io/example/test@sha256:" + "2" * 64}}, "suites": [
        {"id": "unit", "kind": "unit", "platform": "linux", "required": "always", "paths": ["**"], "command": ["python3", "-m", "unittest"], "minimum_tests": 1},
        {"id": "native", "kind": "platform", "platform": "qualified-native", "required": "when_paths_match", "paths": ["src/*platform*"], "command": None, "minimum_tests": 1},
    ]}


def context():
    return {"repository": "owner/product", "run_id": 3, "run_attempt": 1, "base_sha": "a" * 40, "head_sha": "b" * 40, "integration_sha": "c" * 40, "policy_sha": "d" * 40}


def jobs(plan):
    return {"source": "github-needs-supervisor/v1", "context": plan["context"], "plan_digest": plan["plan_digest"], "jobs": {
        x["key"]: {"conclusion": "success", "candidate_sha": x["candidate_sha"], "tests_executed": x["suite"]["minimum_tests"], "runtime_profile": {"qualified": True, "secrets": False, "candidate_can_write_policy": False, "platform": x["suite"]["platform"], "qualification_sha256": plan["runtime_qualifications"].get(x["suite"]["platform"])}}
        for x in plan["selected"]
    }}


class IndependentCiTests(unittest.TestCase):
    def setUp(self):
        self.registry = registry()
        self.context = context()
        self.paths = ["README.md"]
        self.plan = ci.build_plan(self.registry, self.context, self.paths)
        self.jobs = jobs(self.plan)

    def result(self, plan=None, evidence=None):
        return ci.aggregate(self.registry, self.context, self.paths, self.plan if plan is None else plan, self.jobs if evidence is None else evidence)

    def test_success_requires_both_distinct_execution_semantics(self):
        result = self.result()
        self.assertEqual(result["status"], "passed")
        self.assertEqual(result["required_suites"], ["head:unit", "integration:unit"])
        self.assertFalse(result["review_verdict_is_ci"])
        self.assertFalse(result["authenticated_hosted_evidence"])
        self.assertEqual(result["evidence_kind"], "ci_policy_evaluation")

    def test_not_applicable_is_trusted_selection_with_rationale(self):
        result = self.result()
        self.assertEqual(result["not_applicable"][0]["suite_id"], "native")
        self.assertTrue(result["not_applicable"][0]["rationale"])

    def test_failed_skipped_cancelled_missing_and_na_are_not_success(self):
        for conclusion in ("failure", "skipped", "cancelled", "timed_out", "not_applicable", "neutral", ""):
            with self.subTest(conclusion=conclusion):
                evidence = copy.deepcopy(self.jobs)
                evidence["jobs"]["head:unit"]["conclusion"] = conclusion
                self.assertEqual(self.result(evidence=evidence)["status"], "blocked")

    def test_missing_result_cannot_disappear_from_aggregate(self):
        evidence = copy.deepcopy(self.jobs)
        del evidence["jobs"]["integration:unit"]
        self.assertEqual(self.result(evidence=evidence)["status"], "blocked")

    def test_zero_tests_bool_and_missing_counts_are_rejected(self):
        for count in (0, -1, True, None, "1"):
            with self.subTest(count=count):
                evidence = copy.deepcopy(self.jobs)
                evidence["jobs"]["head:unit"]["tests_executed"] = count
                self.assertEqual(self.result(evidence=evidence)["status"], "blocked")

    def test_stale_attempt_head_and_policy_context_are_rejected(self):
        for key, value in (("run_attempt", 2), ("head_sha", "e" * 40), ("policy_sha", "f" * 40)):
            evidence = copy.deepcopy(self.jobs)
            evidence["context"][key] = value
            self.assertEqual(self.result(evidence=evidence)["status"], "blocked")

    def test_candidate_cannot_remove_required_suite_or_choose_na(self):
        altered = copy.deepcopy(self.plan)
        altered["selected"] = []
        altered["not_applicable"] = [{"suite_id": "unit", "rationale": "model said no tests needed"}]
        self.assertEqual(self.result(plan=altered)["status"], "blocked")

    def test_candidate_registry_cannot_replace_trusted_plan(self):
        alternate = registry()
        alternate["suites"][0]["minimum_tests"] = 2
        forged = ci.build_plan(alternate, self.context, self.paths)
        self.assertEqual(self.result(plan=forged, evidence=jobs(forged))["status"], "blocked")

    def test_review_or_candidate_artifact_is_not_ci_authority(self):
        evidence = copy.deepcopy(self.jobs)
        evidence["source"] = "pullfrog-review"
        self.assertEqual(self.result(evidence=evidence)["status"], "blocked")

    def test_wrong_semantic_sha_is_rejected(self):
        evidence = copy.deepcopy(self.jobs)
        evidence["jobs"]["integration:unit"]["candidate_sha"] = self.context["head_sha"]
        self.assertEqual(self.result(evidence=evidence)["status"], "blocked")

    def test_unsafe_secret_bearing_or_policy_writable_runtime_is_rejected(self):
        for key in ("qualified", "secrets", "candidate_can_write_policy"):
            evidence = copy.deepcopy(self.jobs)
            profile = evidence["jobs"]["head:unit"]["runtime_profile"]
            profile[key] = not profile[key]
            self.assertEqual(self.result(evidence=evidence)["status"], "blocked")

    def test_selected_platform_without_qualified_driver_never_skips_green(self):
        paths = ["src/platform_windows.py"]
        plan = ci.build_plan(self.registry, self.context, paths)
        self.assertTrue(any(x["suite"]["command"] is None for x in plan["selected"]))
        self.assertEqual(ci.aggregate(self.registry, self.context, paths, plan, jobs(plan))["status"], "blocked")

    def test_path_traversal_backslash_nul_and_empty_inventory_fail_closed(self):
        for paths in ([], ["../policy"], ["/absolute"], ["src//file"], ["src/./file"], ["src" + chr(92) + "file"], ["src/" + chr(0)]):
            with self.subTest(paths=paths), self.assertRaises(ci.PolicyError):
                ci.build_plan(self.registry, self.context, paths)

    def test_registry_versions_duplicates_and_shell_text_are_rejected(self):
        bad = []
        item = registry()
        item["schema_version"] = "future"
        bad.append(item)
        item = registry()
        item["suites"].append(item["suites"][0])
        bad.append(item)
        item = registry()
        item["suites"][0]["command"] = "python3 -m unittest"
        bad.append(item)
        item = registry()
        item["suites"][0]["minimum_tests"] = 0
        bad.append(item)
        for item in bad:
            with self.assertRaises(ci.PolicyError):
                ci.build_plan(item, self.context, self.paths)

    def test_bool_coercion_cannot_forge_context_plan_or_runtime(self):
        evidence = copy.deepcopy(self.jobs)
        evidence["context"]["run_attempt"] = True
        self.assertEqual(self.result(evidence=evidence)["status"], "blocked")
        evidence = copy.deepcopy(self.jobs)
        evidence["jobs"]["head:unit"]["runtime_profile"]["qualified"] = 1
        self.assertEqual(self.result(evidence=evidence)["status"], "blocked")
        plan = copy.deepcopy(self.plan)
        plan["context"]["run_attempt"] = True
        self.assertEqual(self.result(plan=plan)["status"], "blocked")

    def test_empty_qualification_registry_cannot_self_attest_safe_runtime(self):
        missing = registry()
        missing["runtime_profiles"] = {}
        plan = ci.build_plan(missing, self.context, self.paths)
        self.assertEqual(plan["status"], "blocked")
        self.assertEqual(ci.aggregate(missing, self.context, self.paths, plan, jobs(plan))["status"], "blocked")

    def test_missing_integration_and_extra_context_fields_are_rejected(self):
        for key, value in (
            ("integration_sha", self.context["head_sha"]),
            ("integration_sha", self.context["base_sha"]),
            ("run_attempt", True),
            ("candidate_override", "allowed"),
        ):
            altered = context()
            altered[key] = value
            with self.assertRaises(ci.PolicyError):
                ci.build_plan(self.registry, altered, self.paths)


if __name__ == "__main__":
    unittest.main()
