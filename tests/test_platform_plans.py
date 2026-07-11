from __future__ import annotations

import argparse
import contextlib
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any

from speculoos.platform_plans import le_commis_command, ruleset_command, tourniquet_command
from speculoos.webhooks import compute_github_signature, verify_github_signature


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, stdout=subprocess.PIPE)


class PlatformPlanTests(unittest.TestCase):
    def make_repo(self) -> Path:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        repo = Path(temp.name)
        subprocess.run(["git", "init", "-b", "dev", str(repo)], check=True, stdout=subprocess.PIPE)
        git(repo, "config", "user.name", "Franck MEYER")
        git(repo, "config", "user.email", "26621962+fr-meyer@users.noreply.github.com")
        (repo / ".speculoos").mkdir()
        (repo / "README.md").write_text("# Test\n", encoding="utf-8")
        git(repo, "add", ".")
        git(repo, "commit", "-m", "initial")
        return repo

    def args(self, repo: Path, **overrides: Any) -> argparse.Namespace:
        values: dict[str, Any] = {
            "repo": str(repo),
            "base": "dev",
            "repo_slug": "fr-meyer/speculoos",
            "task": "pr-224-platform-product-planners",
            "json": True,
        }
        values.update(overrides)
        return argparse.Namespace(**values)

    def run_command(self, command: Any, args: argparse.Namespace) -> tuple[int, dict[str, Any]]:
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            exit_code = command(args)
        return exit_code, json.loads(stdout.getvalue())

    def tourniquet_args(self, repo: Path, **overrides: Any) -> argparse.Namespace:
        values: dict[str, Any] = {
            "tourniquet_command": "plan",
            "repo_alias": "speculoos",
            "event": "issue_comment",
            "trigger_mode": "maintainer-comment",
            "actor_role": "maintainer",
            "installation_id": "inst-42",
            "repository_id": "repo-99",
            "trigger_id": "comment-123",
            "pr": "224",
            "head_sha": "a" * 40,
            "budget_profile": "private-low",
            "max_files": "80",
            "max_patch_bytes": "200000",
            "max_prompt_tokens": "120000",
            "max_completion_tokens": "12000",
            "public_repo": False,
            "fork": False,
            "allow_forks": False,
            "maintainer_opt_in": False,
            "global_kill_switch": False,
        }
        values.update(overrides)
        return self.args(repo, **values)

    def test_tourniquet_plan_emits_idempotent_queue_and_budget_schema(self) -> None:
        repo = self.make_repo()

        exit_code, report = self.run_command(tourniquet_command, self.tourniquet_args(repo))

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "ok")
        self.assertFalse(report["write_boundary"]["writes"])
        self.assertEqual(
            report["job_schema"]["idempotency_key"],
            f"inst-42/repo-99/224/{'a' * 40}/comment-123",
        )
        self.assertTrue(report["job_schema"]["duplicate_run_policy"]["one_active_job_per_pr_head"])
        self.assertEqual(report["job_schema"]["budget"]["ledger_counters"], ["installation", "repository", "actor", "job"])
        self.assertEqual(report["job_schema"]["policy"]["decision"], "queue_review")

    def test_tourniquet_plan_blocks_public_outside_contributor_without_opt_in(self) -> None:
        repo = self.make_repo()

        exit_code, report = self.run_command(
            tourniquet_command,
            self.tourniquet_args(repo, public_repo=True, actor_role="outside-contributor"),
        )

        self.assertEqual(exit_code, 1)
        self.assertEqual(report["status"], "blocked")
        self.assertIn("public outside-contributor", " ".join(report["blockers"]))
        self.assertEqual(report["job_schema"]["policy"]["decision"], "blocked")

    def test_le_commis_plan_is_approval_gated_and_no_write(self) -> None:
        repo = self.make_repo()

        exit_code, report = self.run_command(
            le_commis_command,
            self.args(
                repo,
                le_commis_command="plan",
                app_name="Le Commis",
                owner="fr-meyer",
                github_repo="fr-meyer/speculoos",
                dogfood_repo="fr-meyer/speculoos",
                install_scope="selected-repos",
                permission=[],
            ),
        )

        self.assertEqual(exit_code, 1)
        self.assertEqual(report["status"], "blocked")
        self.assertFalse(report["write_boundary"]["secrets"])
        self.assertIn("GitHub App private key", " ".join(report["blockers"]))
        self.assertIn("le-commis pr-create", report["proposal"]["forced_bridge_commands"])
        self.assertIn("Mergeguez native review", " ".join(report["proposal"]["dogfood"]["required_evidence"]))

    def test_le_commis_bootstrap_emits_manifest_schema_secretrefs_and_templates(self) -> None:
        repo = self.make_repo()

        exit_code, report = self.run_command(
            le_commis_command,
            self.args(
                repo,
                le_commis_command="bootstrap",
                app_name="Le Commis",
                owner="fr-meyer",
                github_repo="fr-meyer/speculoos",
                dogfood_repo="fr-meyer/speculoos",
                install_scope="selected-repos",
                permission=[],
                event=[],
                webhook_url="https://le-commis.example.com/hooks/github",
                callback_url="https://le-commis.example.com/github-app/callback",
                homepage_url="https://github.com/fr-meyer/speculoos",
                webhook_active=False,
                queue_root="state:speculoos-tourniquet/queue",
                budget_profile="private-low",
                service_user="openclaw",
                config_path="/etc/speculoos/le-commis-tourniquet.yaml",
                app_id_secret_ref="secretref:openclaw/speculoos/le-commis/app-id",
                installation_id_secret_ref="secretref:openclaw/speculoos/le-commis/installation-id",
                private_key_secret_ref="secretref:openclaw/speculoos/le-commis/private-key-pem",
                webhook_secret_ref="secretref:openclaw/speculoos/le-commis/webhook-secret",
            ),
        )

        self.assertEqual(exit_code, 1)
        self.assertEqual(report["status"], "blocked")
        self.assertFalse(report["write_boundary"]["live_service"])
        self.assertIn("github_app", report["config_schema"]["required"])
        self.assertEqual(report["github_app_manifest"]["default_permissions"]["contents"], "write")
        self.assertIn("issue_comment", report["github_app_manifest"]["default_events"])
        self.assertEqual(
            report["config_template"]["secret_refs"]["private_key_pem"],
            "secretref:openclaw/speculoos/le-commis/private-key-pem",
        )
        self.assertIn("tourniquet enqueue-review", report["forced_bridge_contracts"])
        self.assertIn("le-commis-tourniquet-worker.service", report["systemd_templates"])
        self.assertIn(
            "speculoos tourniquet receiver",
            report["systemd_templates"]["le-commis-tourniquet-webhook.service"],
        )
        self.assertIn(
            "speculoos tourniquet worker",
            report["systemd_templates"]["le-commis-tourniquet-worker.service"],
        )
        self.assertNotIn("{speculoos_tourniquet", "\n".join(report["systemd_templates"].values()))
        self.assertIn(
            "SPECULOOS_TOURNIQUET_WEBHOOK_SECRET_FILE",
            report["systemd_templates"]["le-commis-tourniquet.env.example"],
        )
        self.assertEqual(report["dry_run_worker_plan"]["mode"], "dry-run")
        self.assertIn("register or create the Le Commis GitHub App", " ".join(report["manual_actions_required"]))

    def test_le_commis_bootstrap_rejects_plain_secret_ref_values(self) -> None:
        repo = self.make_repo()

        exit_code, report = self.run_command(
            le_commis_command,
            self.args(
                repo,
                le_commis_command="bootstrap",
                app_name="Le Commis",
                owner="fr-meyer",
                github_repo="fr-meyer/speculoos",
                dogfood_repo="fr-meyer/speculoos",
                install_scope="selected-repos",
                permission=[],
                event=[],
                webhook_url="https://le-commis.example.com/hooks/github",
                callback_url="https://le-commis.example.com/github-app/callback",
                homepage_url="https://github.com/fr-meyer/speculoos",
                webhook_active=False,
                queue_root="state:speculoos-tourniquet/queue",
                budget_profile="private-low",
                service_user="openclaw",
                config_path="/etc/speculoos/le-commis-tourniquet.yaml",
                app_id_secret_ref="secretref:openclaw/speculoos/le-commis/app-id",
                installation_id_secret_ref="secretref:openclaw/speculoos/le-commis/installation-id",
                private_key_secret_ref="not-a-secret-ref",
                webhook_secret_ref="secretref:openclaw/speculoos/le-commis/webhook-secret",
            ),
        )

        self.assertEqual(exit_code, 1)
        self.assertIn("private-key-secret-ref must be a safe secretref", " ".join(report["blockers"]))

    def test_tourniquet_bootstrap_emits_webhook_verification_and_dry_run_worker_plan(self) -> None:
        repo = self.make_repo()

        exit_code, report = self.run_command(
            tourniquet_command,
            self.tourniquet_args(
                repo,
                tourniquet_command="bootstrap",
                webhook_url="https://le-commis.example.com/hooks/github",
                queue_root="state:speculoos-tourniquet/queue",
                budget_profile="private-low",
                service_user="openclaw",
                config_path="/etc/speculoos/le-commis-tourniquet.yaml",
                webhook_secret_ref="secretref:openclaw/speculoos/le-commis/webhook-secret",
            ),
        )

        self.assertEqual(exit_code, 1)
        self.assertEqual(report["status"], "blocked")
        self.assertEqual(report["webhook_verification"]["header"], "X-Hub-Signature-256")
        self.assertTrue(report["webhook_verification"]["verify_before_enqueue"])
        self.assertEqual(report["dry_run_worker_plan"]["budget"]["dry_run_spend"], 0)
        self.assertIn("le-commis-tourniquet-webhook.service", report["systemd_templates"])
        self.assertIn(
            "speculoos tourniquet receiver",
            report["systemd_templates"]["le-commis-tourniquet-webhook.service"],
        )
        self.assertIn(
            "speculoos tourniquet worker",
            report["systemd_templates"]["le-commis-tourniquet-worker.service"],
        )

    def test_ruleset_plan_is_dry_run_proposal_only(self) -> None:
        repo = self.make_repo()

        exit_code, report = self.run_command(
            ruleset_command,
            self.args(
                repo,
                ruleset_command="plan",
                branch="dev",
                required_check=["Mergeguez review"],
                require_conversation_resolution=True,
                require_pr_review=True,
                enforcement="active",
            ),
        )

        self.assertEqual(exit_code, 0)
        self.assertEqual(report["status"], "ok")
        self.assertFalse(report["write_boundary"]["admin"])
        self.assertTrue(report["proposal"]["approval_required_before_apply"])
        self.assertEqual(report["proposal"]["required_status_checks"], ["Mergeguez review"])
        self.assertIn("proposal only", " ".join(report["warnings"]))

    def test_github_webhook_signature_verification_uses_sha256_header(self) -> None:
        payload = b'{"action":"created"}'
        signature = compute_github_signature(payload, "test-secret")

        self.assertTrue(verify_github_signature(payload, signature, "test-secret"))
        self.assertFalse(verify_github_signature(payload, signature, "wrong-secret"))
        self.assertFalse(verify_github_signature(payload, "sha1=abc", "test-secret"))


if __name__ == "__main__":
    unittest.main()
