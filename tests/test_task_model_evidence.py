"""Task gates with real committed metadata and synthetic protected-broker input."""

from __future__ import annotations

import contextlib
import copy
import hashlib
import io
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml

from speculoos import pullfrog_review as pf
from speculoos.boussole import collect_boussole_resolve
from speculoos.cli import build_parser
from speculoos.cockpit_evidence import validate_cockpit_run_evidence
from speculoos.executors import cockpit_run_command
from speculoos.planners import cockpit_plan_command
from speculoos.request_review import collect_request_review
from speculoos.task_metadata import canonical_payload_sha256

SLUG = "fr-meyer/speculoos"
BASE = "a" * 40
TASK = "model-check"
BRANCH = "feat/model-check"


class TaskEvidenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.repo = Path(temp.name).resolve()
        cls.parser = build_parser()

        def git(*args):
            return subprocess.check_output(
                ["git", "-C", str(cls.repo), *args], text=True,
            ).strip()

        git("init", "-b", BRANCH)
        git("config", "user.name", "Speculoos")
        git("config", "user.email", "tests@example.invalid")
        root = Path(__file__).resolve().parents[1]
        (cls.repo / ".speculoos/tasks").mkdir(parents=True)
        for file in ("manifest", "boussole", "compagnonnage"):
            relative = f".speculoos/{file}.yaml"
            shutil.copy(root / relative, cls.repo / relative)
        (cls.repo / ".gitignore").write_text("tmp/\n", encoding="utf-8")
        (cls.repo / "tmp").mkdir()
        (cls.repo / "README.md").write_text("test\n", encoding="utf-8")
        gate = {
            "task": TASK, "step": "implementation_handoff", "mode": "implementation_handoff",
            "required": True, "compagnon": "local-command", "boussole_profile": "balanced",
            "boussole_evidence": "tmp/model.json",
        }
        metadata = {
            "id": TASK, "branch": BRANCH, "base_branch": "dev", "base_sha": BASE, "github": {"pull_request": 7},
            "runtime_gate": gate, "review_runtime_gate": {
                **gate, "step": "review", "mode": "review",
                "compagnon": "pullfrog-review", "boussole_evidence": "tmp/review.json",
            },
        }
        cls.task_file = cls.repo / f".speculoos/tasks/{TASK}.yaml"
        cls.task_file.write_text(yaml.safe_dump(metadata), encoding="utf-8")
        git("add", ".")
        git("commit", "-m", "bind review and implementation")
        cls.head = git("rev-parse", "HEAD")
        cls.review_file = cls.repo / "tmp/review.json"
        cls.review_file.write_text(json.dumps({
            "schema_version": "0.1", "kind": "boussole_runtime_evidence",
            "source": "boussole-runtime-evidence.v1", "task": TASK, "step": "review",
            "profile": "balanced", "route_class": "current_default", "executor": "pullfrog",
        }), encoding="utf-8")

    def cli(self, cmd, *options):
        return self.parser.parse_args([
            cmd, "--repo", str(self.repo), "--repo-slug", SLUG, "--task", TASK,
            *options, "--json",
        ])

    def review_args(self, *options):
        return self.cli(
            "request-review", "--reviewer", "pullfrog", "--pr", "7", "--expected-base", "dev",
            "--expected-base-sha", BASE, "--expected-head-branch", BRANCH,
            "--expected-head-sha", self.head, *options,
        )

    def live(self):
        return {
            "repo": SLUG, "number": 7, "state": "open", "read_only": True,
            "draft": False, "mergeable": True, "head": {"ref": BRANCH, "sha": self.head, "repo": SLUG},
            "base": {"ref": "dev", "sha": BASE, "repo": SLUG},
            "author": {"login": "fr-meyer", "id": 26621962, "type": "User"},
            "reviews": {"errors": [], "pull_request_reviews": []},
            "checks": {"errors": [], "check_runs": []},
        }

    def identity(self, live):
        return pf._live_identity(live, SLUG, 7, "dev", BASE, BRANCH, self.head)

    def receipt(self, live):
        binding = canonical_payload_sha256({
            **self.identity(live), "trusted_author_policy_schema": "pullfrog-trusted-author-policy.v1",
            "trusted_author_policy_digest": "1" * 64,
        })
        external = f"pullfrog-review-gate:v4:{binding}:exact-workflow:" + "2" * 64
        common = {"head_sha": self.head, "status": "completed", "conclusion": "success", "app_id": 15368}
        live["checks"]["check_runs"] = [
            {**common, "name": "pullfrog-review-gate", "app": "github-actions",
             "id": 222, "external_id": external},
            {**common, "name": "pullfrog-exact-review", "app": "github-actions",
             "id": 221, "external_id": "pullfrog-exact-review:v1:" + "3" * 64},
        ]
        live["reviews"]["pull_request_reviews"] = [{
            "user_login": "pullfrog[bot]", "user_type": "Bot", "state": "COMMENTED",
            "commit_id": self.head, "html_url": f"https://github.com/{SLUG}/pull/7#pullrequestreview-111",
        }]
        return {
            "schema": "pullfrog-review-authority-gate.v1", "repository": SLUG, "pr_number": 7,
            "base_sha": BASE, "head_sha": self.head, "raw_text_included": False,
            "authority": {"same_repository": True, "trusted_author": True,
                          "mutation_authorized": True, "policy_digest": "1" * 64},
            "contract": {"schema": "pullfrog-review-contract.v3", "evidence_profile": "exact-workflow",
                         "status": "clean", "blockers": [], "finding_count": 0, "unresolved_pullfrog_count": 0,
                         "exact_review_check_id": 221, "exact_review_check_app_id": 15368,
                         "review_id": 111, "evidence_digest": "4" * 64, "review_freshness_digest": "2" * 64},
            "decision": {"success": True, "conclusion": "success", "blockers": [],
                         "contract_status": "clean", "exact_review_check_id": 221},
            "gate": {**common, "app_slug": "github-actions", "check_run_id": 222, "external_id": external},
        }

    def test_real_local_command_captures_advisory_choice_and_rejects_replay_drift(self):
        advisory = collect_boussole_resolve(self.parser.parse_args([
            "boussole", "resolve", "--repo", str(self.repo), "--task", TASK,
            "--profile", "balanced", "--advisory", "--step", "implementation_handoff",
        ]))["advisory_request"]
        path = self.repo / "tmp/bundle.json"
        data = {
            "schema_version": "0.1", "kind": "boussole_advisory_bundle",
            "source": "model-a-la-carte-advisory.v1", "task": TASK, "step": "implementation_handoff",
            **{key: advisory[key] for key in ("context_digest", "request_digest", "repo_head_sha", "policy_digest")},
            "ranked_recommendations": [{
                "id": "choice", "profile": "balanced", "route_class": "current_default",
                "capability": "handoff", "executor": "local-command", "model_id": "example-model",
            }],
            "rationale": "Sentinel explanation.", "caveats": [],
        }
        path.write_text(json.dumps(data), encoding="utf-8")
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        flags = [
            "--executor", "local-command", "--allowed-path", "README.md",
            "--evidence-dir", "tmp/runs", "--timeout-seconds", "5",
            "--boussole-evidence", "tmp/bundle.json", "--boussole-evidence-sha256", digest,
            "--boussole-advisory-selection", "choice",
            "--boussole-advisory-context-digest", advisory["context_digest"],
            "--boussole-advisory-request-digest", advisory["request_digest"],
        ]
        plan = self.cli("cockpit-plan", *flags, "--validation", "git status", "--title", "test",
                        "--merge-approval", "strict-user-api")
        run = self.cli("cockpit-run", *flags, "--command", "git status --porcelain", "--run-id", "first")
        for command, args in ((cockpit_plan_command, plan), (cockpit_run_command, run)):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                result = command(args)
            self.assertEqual(result, 0, json.loads(out.getvalue())["blockers"])
            self.assertNotIn("Sentinel explanation.", out.getvalue())
        record = json.loads((self.repo / "tmp/runs/runs/first/run.json").read_text())
        model = record["model_evidence"]
        self.assertEqual(model["model_id"], "example-model")
        self.assertEqual(model["evidence_sha256"], digest)
        self.assertFalse(model["provider_invocation_verified"])
        self.assertTrue(validate_cockpit_run_evidence(record, TASK, [])["valid"])
        record["run_id"] = "other"
        self.assertFalse(validate_cockpit_run_evidence(record, TASK, [])["valid"])

    def test_incomplete_pins_never_fall_back_to_direct_or_ungated_execution(self):
        for pins in (["--boussole-evidence", "tmp/direct.json"], ["--boussole-advisory-selection", ""]):
            args = self.cli("cockpit-run", "--executor", "local-command", "--allowed-path", "README.md",
                            "--evidence-dir", "tmp/refused", "--timeout-seconds", "5",
                            "--command", "git status", *pins)
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(cockpit_run_command(args), 1)
            self.assertIn("four non-empty", out.getvalue())
            self.assertFalse((self.repo / "tmp/refused").exists())

    def test_thread_check_never_requests_or_claims_a_review(self):
        args = self.review_args("--check-review-threads")
        with patch.object(pf, "inspect_review_threads", return_value={
            "draft": True, "unresolved_pullfrog_count": 0,
        }) as inspect, patch.object(pf, "_run_broker") as read, patch.object(pf, "_request") as send:
            result = collect_request_review(args)
            self.assertEqual(result["status"], "ok", result["blockers"])
            self.assertNotIn("review_evidence", result)
            self.assertFalse(result["merge_authorized"])
            args.confirm_request = True
            self.assertEqual(collect_request_review(args)["status"], "blocked")
            inspect.assert_called_once()
            read.assert_not_called()
            send.assert_not_called()

    def test_receipt_does_not_override_unresolved_threads_or_a_draft(self):
        live = self.live()
        path = self.repo / "tmp/old-receipt.json"
        path.write_text(json.dumps(self.receipt(live)), encoding="utf-8")
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        args = self.review_args("--pullfrog-receipt", str(path), "--pullfrog-receipt-sha256", digest)
        for draft, count, reason in ((False, 1, "unresolved Pullfrog"), (True, 0, "draft PR")):
            with patch.object(pf, "inspect_review_threads", return_value={
                "draft": draft, "unresolved_pullfrog_count": count,
            }), patch.object(pf, "_run_broker") as read, patch.object(pf, "_request") as send:
                result = collect_request_review(args)
                self.assertEqual(result["status"], "blocked")
                self.assertIn(reason, " ".join(result["blockers"]))
                self.assertNotIn("review_evidence", result)
                read.assert_not_called()
                send.assert_not_called()

    def test_pullfrog_pinned_gate_matches_current_head_and_never_dispatches(self):
        live = self.live()
        receipt = self.receipt(live)
        path = self.repo / "tmp/receipt.json"
        path.write_text(json.dumps(receipt), encoding="utf-8")
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        args = self.review_args("--pullfrog-receipt", str(path), "--pullfrog-receipt-sha256", digest)
        with patch.object(pf, "inspect_review_threads", return_value={
            "draft": False, "unresolved_pullfrog_count": 0,
        }), patch.object(pf, "_run_broker", return_value=(live, None)), patch.object(pf, "_request") as send:
            report = collect_request_review(args)
            send.assert_not_called()
        self.assertEqual(report["status"], "ok", report["blockers"])
        self.assertEqual(report["model_evidence"]["step"], "review")
        self.assertEqual(report["review_evidence"]["reviewed_head_sha"], self.head)
        self.assertEqual(report["review_evidence"]["receipt_sha256"], digest)
        self.assertFalse(report["merge_authorized"])

    def test_live_evidence_requires_both_app_bound_checks_and_latest_bot_review(self):
        live = self.live()
        receipt = self.receipt(live)
        identity = self.identity(live)
        self.assertTrue(pf._readback(live, identity, receipt))
        for group, key, idx, drift in (
            ("checks", "check_runs", 0, {"app_id": 1}),
            ("checks", "check_runs", 1, {"head_sha": "e" * 40}),
            ("checks", "check_runs", 0, {"external_id": "wrong"}),
            ("reviews", "pull_request_reviews", 0, {"user_login": "not-pullfrog[bot]"}),
            ("reviews", "pull_request_reviews", 0, {"state": "DISMISSED"}),
        ):
            mutated = copy.deepcopy(live)
            mutated[group][key][idx].update(drift)
            self.assertFalse(pf._readback(mutated, identity, receipt))
        runs = live["checks"]["check_runs"]
        runs.append({**runs[0], "id": 223, "status": "in_progress"})
        self.assertFalse(pf._readback(live, identity, receipt))

    def test_untrusted_or_incomplete_gate_receipts_fail_closed(self):
        live = self.live()
        receipt = self.receipt(live)
        identity = self.identity(live)
        for group, drift in (
            ("contract", {"finding_count": False}), ("contract", {"unresolved_pullfrog_count": 1}),
            ("contract", {"evidence_profile": "review-only"}), ("contract", {"review_freshness_digest": "9"*64}),
            ("decision", {"success": False}), ("authority", {"policy_digest": "8"*64}),
            ("gate", {"head_sha": "0"*40}), ("gate", {"check_run_id": 42}),
        ):
            mutated = copy.deepcopy(receipt)
            mutated[group].update(drift)
            self.assertFalse(pf._readback(live, identity, mutated))
        self.assertFalse(pf._strict_json(b'{"a":1,"a":2}'))
        self.assertFalse(pf._strict_json(b'{"a":NaN}'))

    def test_ambiguous_task_or_different_pinned_base_blocks_before_broker(self):
        for option, value in (("--task", f" {TASK} "), ("--expected-base-sha", "e" * 40)):
            with (
                self.subTest(option=option),
                patch.object(pf, "_run_broker", return_value=(self.live(), None)) as read,
                patch.object(pf, "_request", return_value={"dispatched": True}) as send,
            ):
                result = collect_request_review(self.review_args("--confirm-request", option, value))
                self.assertEqual(result["status"], "blocked")
                read.assert_not_called()
                send.assert_not_called()

    def test_task_and_repository_drift_prevent_broker_writes(self):
        args = self.review_args("--confirm-request")
        args.task = "does-not-exist"
        with patch.object(pf, "_run_broker") as read, patch.object(pf, "_request") as send:
            result = collect_request_review(args)
            read.assert_not_called()
            send.assert_not_called()
        self.assertEqual(result["status"], "blocked")
        for field, drift in (
            ("head", {"sha": "d" * 40}), ("base", {"ref": "main"}),
            ("author", {"id": True}), ("checks", {"errors": ["failed"]}),
            ("reviews", {"pull_request_reviews": ["malformed"]}),
        ):
            live = self.live()
            live[field].update(drift)
            self.assertFalse(self.identity(live))

    def test_repeated_requests_use_same_protected_key_and_report_no_verdict(self):
        live = self.live()
        with patch.object(pf, "_run_broker", return_value=(live, None)), patch.object(
            pf, "_request", return_value={"dispatched": True}
        ) as send:
            preview = collect_request_review(self.review_args("--dry-run"))
            send.assert_not_called()
            result = collect_request_review(self.review_args("--confirm-request"))
            send.assert_called_once()
        self.assertEqual(result["status"], "requested", result["blockers"])
        self.assertEqual(result["facts"]["request_id"], preview["facts"]["request_id"])
        self.assertNotIn("review_evidence", result)
        self.assertFalse(result["merge_authorized"])

    def test_exact_broker_arguments_ambiguous_and_wrong_responses(self):
        args = self.review_args("--confirm-request")
        identity = self.identity(self.live())
        response = {
            "repo": SLUG, "number": 7, "request_id": "attempt", "head_ref": BRANCH, "head_sha": self.head,
            "base_ref": "dev", "base_sha": BASE, "author_login": "fr-meyer", "author_id": 26621962,
            "primary_app_id": 1768019, "gate_app_id": 15368, "reviewer_login": "pullfrog[bot]",
            "workflow": "pullfrog-exact-review.yml", "workflow_ref": "main", "draft": False, "mergeable": True,
            "dispatched": True, "already_requested": False, "request_state": "accepted", "body": "private",
        }
        for drift in ({}, {"request_state": "ambiguous"}, {"head_sha": BASE}, {"number": True}):
            completed = subprocess.CompletedProcess([], 0, json.dumps({**response, **drift}).encode())
            with patch.object(pf.subprocess, "run", return_value=completed) as run:
                result = pf._request(args, identity, "attempt", "main")
                self.assertEqual(run.call_count, 1)
                command = run.call_args.args[0]
                self.assertEqual(command[1], "user-pullfrog-rereview")
                self.assertEqual(command[command.index("--expected-base-sha") + 1], BASE)
                self.assertEqual(command[command.index("--expected-head-sha") + 1], self.head)
                self.assertEqual(bool(result), not drift)
                self.assertNotIn("body", result)


if __name__ == "__main__":
    unittest.main()
