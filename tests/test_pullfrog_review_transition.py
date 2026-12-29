from pathlib import Path
import contextlib
import io
import json
import unittest
from unittest.mock import patch

import yaml

from speculoos.cli import build_parser
from speculoos.request_review import request_review_command
from speculoos.role_models import canonical_role_bindings, validate_mergeguez_review_policy

ROOT = Path(__file__).resolve().parents[1]


class PullfrogReviewTransitionTests(unittest.TestCase):
    def test_committed_policy_has_one_primary_without_legacy_fallback(self):
        manifest = yaml.safe_load((ROOT / ".speculoos/manifest.yaml").read_text())
        policy = manifest["review_policy"]
        self.assertEqual(policy["pullfrog_review"]["policy"], "primary")
        self.assertEqual(policy["mergeguez_review"]["policy"], "disabled")
        self.assertEqual(policy["self_managed"]["policy"], "disabled")
        self.assertEqual(policy["required_pr_review"]["primary"], ["pullfrog_review"])
        self.assertEqual(policy["required_pr_review"]["fallback_any_of"], [])
        self.assertEqual(manifest["actor_policy"]["review_actor"], "pullfrog_review")

    def test_old_request_is_blocked_before_any_broker_or_provider_call(self):
        args = build_parser().parse_args([
            "request-review", "--repo", str(ROOT), "--reviewer", "mergeguez",
            "--pr", "1", "--expected-base", "dev", "--expected-head-branch", "speculoos/example",
            "--expected-head-sha", "a" * 40, "--confirm-request", "--json",
        ])
        output = io.StringIO()
        with patch("speculoos.request_review._run_broker", return_value=(None, "unexpected broker call")) as broker, patch(
            "speculoos.request_review._run_mergeguez_review_request"
        ) as request, contextlib.redirect_stdout(output):
            code = request_review_command(args)
        self.assertEqual(code, 1)
        broker.assert_not_called()
        request.assert_not_called()
        self.assertEqual(json.loads(output.getvalue())["status"], "blocked")
        self.assertTrue(validate_mergeguez_review_policy(ROOT, canonical_role_bindings()["review_model"]))

    def test_current_task_pointers_and_explicit_delivery_boundary_agree(self):
        manifest = yaml.safe_load((ROOT / ".speculoos/manifest.yaml").read_text())
        task = manifest["canonical_task"]
        self.assertEqual(manifest["current_task"], task)
        if task is not None:
            relative = f".speculoos/tasks/{task}.yaml"
            self.assertEqual(manifest["current_task_metadata"], relative)
            metadata = yaml.safe_load((ROOT / relative).read_text())
            self.assertEqual(metadata["branch"], manifest["repository"]["working_branch"])
            if task.startswith("cloud-development-c01-"):
                self.assertEqual(metadata["delivery_policy"]["mode"], "stop_after_review")

    def test_readme_does_not_claim_a_shipped_pullfrog_backend(self):
        text = " ".join((ROOT / "README.md").read_text().split())
        self.assertIn("Pullfrog is the sole intended AI reviewer", text)
        self.assertIn("legacy compatibility", text)
        policy = yaml.safe_load((ROOT / ".speculoos/manifest.yaml").read_text())["review_policy"]
        if policy["pullfrog_review"].get("implementation_status") == "request_adapter_pending_cloud_backend":
            self.assertIn("Pullfrog request adapter is not implemented", text)
        self.assertIn("publication/merge broker is not review authority", text)


if __name__ == "__main__":
    unittest.main()
