from __future__ import annotations

import io
import subprocess
import unittest
from pathlib import Path

import yaml

from scripts.ci.public_tests import PublicResult


ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github/workflows/speculoos-tests.yml"


class PublicWorkflowTests(unittest.TestCase):
    def test_public_pr_only_with_no_runner_permissions(self):
        source = WORKFLOW.read_text()
        workflow = yaml.load(source, Loader=yaml.BaseLoader)
        self.assertEqual(set(workflow["on"]), {"pull_request"})
        self.assertEqual(workflow["on"]["pull_request"]["branches"], ["dev"])
        self.assertEqual(workflow["permissions"], {})
        job = workflow["jobs"]["verify"]
        self.assertEqual(job["strategy"]["matrix"]["target"], ["head", "integration"])
        self.assertEqual(job["if"], "github.event.repository.private == false")
        for name, entry in workflow["jobs"].items():
            self.assertEqual(entry["runs-on"], "ubuntu-24.04", name)
            self.assertNotIn("permissions", entry)
            for step in entry["steps"]:
                self.assertNotIn("uses", step)
                subprocess.run(["bash", "-n"], input=step["run"], text=True, check=True)
        self.assertNotIn("secrets.", source)
        self.assertNotIn("--trusted-local", source)
        self.assertEqual(workflow["jobs"]["result"]["if"], "always() && github.event.repository.private == false")
        self.assertEqual(workflow["jobs"]["result"]["needs"], "verify")

    def test_isolation_and_revision_checks(self):
        workflow = yaml.load(WORKFLOW.read_text(), Loader=yaml.BaseLoader)
        check, image, execution = [s["run"] for s in workflow["jobs"]["verify"]["steps"]]
        self.assertIn('= "$BASE $HEAD"', check)
        self.assertIn('= "$MERGE"', check)
        self.assertIn('= "$HEAD"', check)
        self.assertIn('= "$BASE"', check)
        self.assertIn("git diff --check", check)
        self.assertRegex(image, r"FROM python:[^ ]+@sha256:[a-f0-9]{64}\n")
        self.assertIn("--require-hashes", image)
        self.assertIn('bundle create - "$ref"', execution)
        self.assertIn('test "$(git rev-parse HEAD)" = "$REVISION"', execution)
        for item in ("--network=none", "--read-only", "--user=1000:1000", "--cap-drop=ALL",
                     "--security-opt=no-new-privileges", "scripts/ci/public_tests.py"):
            self.assertIn(item, execution)
        for item in ("--privileged", "--mount", "docker.sock", "GITHUB_TOKEN", "--volume"):
            self.assertNotIn(item, execution)

    def test_zero_skips_missing_focused_suites_and_failures_block(self):
        result = PublicResult(io.StringIO(), True, 0)
        self.assertFalse(result.meets_requirements())
        result.testsRun = 1340
        result.passed["all"] = 1340
        self.assertFalse(result.meets_requirements())
        result.passed.update(test_request_review=15, test_pullfrog_review_transition=4)
        self.assertTrue(result.meets_requirements())
        for category in ("skipped", "failures", "errors", "expectedFailures", "unexpectedSuccesses"):
            with self.subTest(category=category):
                entries = getattr(result, category)
                entries.append(object())
                self.assertFalse(result.meets_requirements())
                entries.clear()
