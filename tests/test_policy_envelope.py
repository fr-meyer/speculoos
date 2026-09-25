from __future__ import annotations

import unittest

from speculoos.policy_envelope import (
    REQUIRED_MANUAL_STOP_GATES,
    ActionIntent,
    PolicyUsage,
    VerifiedApproval,
    VerifiedActionScope,
    authorize_action,
    PolicyValidationError,
    materialize_policy,
    validate_policy_payload,
)


class PolicyEnvelopeTests(unittest.TestCase):
    def payload(self) -> dict[str, object]:
        return {
            "schema_version": "0.1",
            "repository": "fr-meyer/speculoos",
            "base_branch": "dev",
            "base_head_sha": "a" * 40,
            "project_plan_sha256": "b" * 64,
            "allowed_actions": ["commit", "validate", "dispatch_worker"],
            "allowed_paths": ["src/speculoos", "tests"],
            "max_parallel": 4,
            "budgets": {"max_tasks": 20, "max_attempts": 30, "max_minutes": 120},
            "expires_at": 2000,
            "manual_stop_gates": sorted(REQUIRED_MANUAL_STOP_GATES),
            "model_profile": "implementation",
            "executor_profile": "codex-only",
        }

    def test_materializes_fail_closed_policy_with_stable_digest(self) -> None:
        policy = materialize_policy(self.payload(), now=1000)
        self.assertEqual(policy.base_branch, "dev")
        self.assertEqual(policy.max_parallel, 4)
        self.assertEqual(policy.policy_digest, materialize_policy(self.payload(), now=1000).policy_digest)
        self.assertTrue(policy.declares_action("commit"))
        self.assertTrue(policy.declares_path("src/speculoos/new.py"))
        self.assertFalse(policy.declares_path("docs/private.md"))

    def test_digest_is_order_independent(self) -> None:
        first = self.payload()
        second = self.payload()
        second["allowed_actions"] = list(reversed(first["allowed_actions"]))
        second["allowed_paths"] = list(reversed(first["allowed_paths"]))
        second["manual_stop_gates"] = list(reversed(first["manual_stop_gates"]))
        self.assertEqual(materialize_policy(first).policy_digest, materialize_policy(second).policy_digest)

    def test_initial_head_and_project_plan_change_policy_digest(self) -> None:
        baseline = materialize_policy(self.payload()).policy_digest
        for field, value in (
            ("base_head_sha", "c" * 40),
            ("project_plan_sha256", "d" * 64),
        ):
            changed = self.payload()
            changed[field] = value
            self.assertNotEqual(baseline, materialize_policy(changed).policy_digest)

    def test_expired_policy_is_rejected_and_runtime_checks_expiry(self) -> None:
        with self.assertRaisesRegex(PolicyValidationError, "expired"):
            materialize_policy(self.payload(), now=2000)
        policy = materialize_policy(self.payload(), now=1000)
        self.assertTrue(policy.is_expired(2000))

    def test_repository_and_base_branch_are_strictly_bound(self) -> None:
        for field, value in (("repository", "../speculoos"), ("base_branch", "main")):
            payload = self.payload()
            payload[field] = value
            errors = validate_policy_payload(payload)
            self.assertTrue(errors)

    def test_manual_only_actions_and_missing_gates_fail_closed(self) -> None:
        payload = self.payload()
        payload["allowed_actions"] = ["commit", "release"]
        payload["manual_stop_gates"] = ["release"]
        errors = validate_policy_payload(payload)
        self.assertTrue(any("manual-only" in error for error in errors))
        self.assertTrue(any("missing" in error for error in errors))

    def test_paths_actions_limits_and_budgets_are_validated(self) -> None:
        payload = self.payload()
        payload["allowed_paths"] = ["/etc", "src/../unsafe"]
        payload["allowed_actions"] = ["unknown_action"]
        payload["max_parallel"] = 65
        payload["budgets"] = {"max_tasks": 0, "max_attempts": -1, "max_minutes": "120"}
        errors = validate_policy_payload(payload)
        self.assertTrue(any("unsafe path" in error for error in errors))
        self.assertTrue(any("unsupported" in error for error in errors))
        self.assertTrue(any("max_parallel" in error for error in errors))
        self.assertTrue(any("positive integer" in error for error in errors))

    def test_supplied_digest_must_match_canonical_payload(self) -> None:
        payload = self.payload()
        payload["policy_digest"] = "0" * 64
        errors = validate_policy_payload(payload)
        self.assertIn("policy_digest does not match", " ".join(errors))
        policy = materialize_policy(self.payload())
        payload["policy_digest"] = policy.policy_digest
        self.assertEqual(validate_policy_payload(payload), ())

    def test_non_string_mapping_keys_fail_closed(self) -> None:
        malformed_top = self.payload()
        malformed_top[7] = "unexpected"
        self.assertEqual(validate_policy_payload(malformed_top), ("policy keys must be strings",))
        with self.assertRaises(PolicyValidationError):
            materialize_policy(malformed_top)

        malformed_budget = self.payload()
        malformed_budget["budgets"] = {
            "max_tasks": 20, "max_attempts": 30, "max_minutes": 120, 7: 1,
        }
        self.assertIn("policy budget keys must be strings", validate_policy_payload(malformed_budget))
        with self.assertRaises(PolicyValidationError):
            materialize_policy(malformed_budget)

    def test_unknown_fields_and_missing_required_fields_are_rejected(self) -> None:
        payload = self.payload()
        payload["unexpected"] = True
        errors = validate_policy_payload(payload)
        self.assertIn("unsupported field unexpected", " ".join(errors))
        incomplete = dict(payload)
        incomplete.pop("executor_profile")
        self.assertIn("missing required field executor_profile", " ".join(validate_policy_payload(incomplete)))


    def intent(self, **overrides: object) -> ActionIntent:
        values = {
            "action": "commit",
            "repository": "fr-meyer/speculoos",
            "base_branch": "dev",
            "base_head_sha": "a" * 40,
            "project_plan_sha256": "b" * 64,
            "expected_source_sha256": "c" * 64,
            "paths": ("src/speculoos/new.py",),
            "model_profile": "implementation",
            "executor_profile": "codex-only",
        }
        values.update(overrides)
        return ActionIntent(**values)

    def usage(self, policy_digest: str, **overrides: object) -> PolicyUsage:
        values = {
            "policy_digest": policy_digest,
            "initial_base_head_sha": "a" * 40,
            "base_head_sha": "a" * 40,
            "base_lineage_verified": True,
            "project_plan_sha256": "b" * 64,
            "sequence": 7,
            "tasks_started": 1,
            "attempts_started": 1,
            "active_workers": 0,
            "elapsed_minutes": 10,
            "active_stop_gates": (),
        }
        values.update(overrides)
        return PolicyUsage(**values)

    def decide(self, *, policy=None, intent=None, usage=None, approval=None, scope=None, now=1000):
        policy = policy or materialize_policy(self.payload(), now=now)
        intent = intent or self.intent()
        usage = usage if usage is not None else self.usage(policy.policy_digest)
        approval = approval if approval is not None else VerifiedApproval(
            policy.policy_digest, "user-approval-1", 900, 1900,
        )
        scope = scope if scope is not None else VerifiedActionScope(
            intent.action, intent.paths, "c" * 64, ("bounded_task_mutation",),
        )
        return authorize_action(
            policy, intent,
            read_verified_approval=lambda digest: approval,
            read_project_usage=lambda digest: usage,
            read_verified_scope=lambda _: scope,
            clock=lambda: now,
        )

    def test_exact_verified_approval_and_journal_state_allow_declared_action(self) -> None:
        decision = self.decide()
        self.assertTrue(decision.allowed, decision.blockers)
        self.assertEqual(decision.observed_sequence, 7)
        self.assertEqual(decision.verified_scope_sha256, "c" * 64)
        self.assertEqual(decision.blockers, ())

    def test_malformed_action_values_fail_closed(self) -> None:
        for action in ([], {}, 123, None):
            with self.subTest(action=action):
                decision = self.decide(intent=self.intent(action=action))
                self.assertFalse(decision.allowed)
                self.assertEqual(decision.blockers, ("action_intent_invalid",))

    def test_source_scope_profile_and_manual_action_drift_block(self) -> None:
        for intent in (
            self.intent(repository="other/repo"),
            self.intent(base_head_sha="c" * 40),
            self.intent(project_plan_sha256="c" * 64),
            self.intent(paths=("docs/outside.md",)),
            self.intent(paths=("src/speculoos/../unsafe",)),
            self.intent(paths=()),
            self.intent(model_profile="unapproved"),
            self.intent(executor_profile="unapproved"),
            self.intent(action="release"),
            self.intent(action="push"),
        ):
            with self.subTest(intent=intent):
                self.assertFalse(self.decide(intent=intent).allowed)

    def test_verified_base_lineage_allows_bounded_continuation_after_dev_merge(self) -> None:
        policy = materialize_policy(self.payload(), now=1000)
        advanced = self.usage(policy.policy_digest, base_head_sha="c" * 40)
        self.assertTrue(
            self.decide(
                policy=policy, intent=self.intent(base_head_sha="c" * 40),
                usage=advanced,
            ).allowed
        )
        unverified = self.usage(
            policy.policy_digest, base_head_sha="c" * 40,
            base_lineage_verified=False,
        )
        self.assertIn(
            "project_usage_binding_invalid",
            self.decide(
                policy=policy, intent=self.intent(base_head_sha="c" * 40),
                usage=unverified,
            ).blockers,
        )

    def test_push_and_merge_require_trusted_changed_path_evidence(self) -> None:
        payload = self.payload()
        payload["allowed_actions"] = ["push", "merge_dev"]
        policy = materialize_policy(payload, now=1000)
        for action in ("push", "merge_dev"):
            with self.subTest(action=action):
                intent = self.intent(action=action)
                self.assertTrue(self.decide(policy=policy, intent=intent).allowed)
                self.assertIn(
                    "write_scope_missing",
                    self.decide(
                        policy=policy, intent=self.intent(action=action, paths=()),
                    ).blockers,
                )
                self.assertIn(
                    "verified_scope_mismatch",
                    self.decide(
                        policy=policy, intent=intent,
                        scope=VerifiedActionScope(
                            action, ("docs/outside.md",), "c" * 64,
                            ("bounded_task_mutation",),
                        ),
                    ).blockers,
                )
                missing = authorize_action(
                    policy, intent,
                    read_verified_approval=lambda _: VerifiedApproval(
                        policy.policy_digest, "approval-1", 900, 1900,
                    ),
                    read_project_usage=lambda _: self.usage(policy.policy_digest),
                    read_verified_scope=lambda _: None,
                    clock=lambda: 1000,
                )
                self.assertIn("verified_scope_unavailable", missing.blockers)

    def test_same_path_source_drift_is_denied(self) -> None:
        intent = self.intent(expected_source_sha256="d" * 64)
        decision = self.decide(intent=intent)
        self.assertFalse(decision.allowed)
        self.assertIn("verified_scope_mismatch", decision.blockers)
        self.assertIsNone(decision.verified_scope_sha256)

    def test_untrusted_intents_do_not_invoke_scope_reader(self) -> None:
        policy = materialize_policy(self.payload(), now=1000)
        invalid_intents = (
            self.intent(repository="other/repo"),
            self.intent(base_branch="main"),
            self.intent(project_plan_sha256="d" * 64),
            self.intent(expected_source_sha256="bad"),
            self.intent(action="release"),
            self.intent(action="push"),
            self.intent(paths=("docs/outside.md",)),
            self.intent(paths=("src/speculoos/../unsafe",)),
            self.intent(paths=()),
        )
        for intent in invalid_intents:
            with self.subTest(intent=intent):
                calls = []
                decision = authorize_action(
                    policy, intent,
                    read_verified_approval=lambda _: VerifiedApproval(
                        policy.policy_digest, "approval-1", 900, 1900,
                    ),
                    read_project_usage=lambda _: self.usage(policy.policy_digest),
                    read_verified_scope=lambda value: calls.append(value),
                    clock=lambda: 1000,
                )
                self.assertFalse(decision.allowed)
                self.assertEqual(calls, [])

    def test_manual_only_effects_block_routine_action_names(self) -> None:
        for action in ("commit", "push", "merge_dev"):
            payload = self.payload()
            payload["allowed_actions"] = [action]
            policy = materialize_policy(payload, now=1000)
            for effect in ("broad_deletion", "destructive_cleanup", "deployment", "release"):
                with self.subTest(action=action, effect=effect):
                    decision = self.decide(
                        policy=policy, intent=self.intent(action=action),
                        scope=VerifiedActionScope(
                            action, ("src/speculoos/new.py",), "c" * 64,
                            ("bounded_task_mutation", effect),
                        ),
                    )
                    self.assertFalse(decision.allowed)
                    self.assertIn("manual_only_effect", decision.blockers)
        invalid = self.decide(scope=VerifiedActionScope(
            "commit", ("src/speculoos/new.py",), "c" * 64, (),
        ))
        self.assertIn("verified_scope_unavailable", invalid.blockers)

    def test_malformed_verified_scope_fails_closed(self) -> None:
        intent = self.intent(action="push")
        payload = self.payload()
        payload["allowed_actions"] = ["push"]
        policy = materialize_policy(payload, now=1000)
        for scope in (
            VerifiedActionScope("push", ([],), "c" * 64, ("bounded_task_mutation",)),
            VerifiedActionScope("push", ("src/speculoos/new.py",), "bad-digest", ("bounded_task_mutation",)),
            VerifiedActionScope("push", (), "c" * 64, ("bounded_task_mutation",)),
        ):
            with self.subTest(scope=scope):
                decision = self.decide(policy=policy, intent=intent, scope=scope)
                self.assertFalse(decision.allowed)
                self.assertIsNone(decision.verified_scope_sha256)

    def test_approval_and_usage_readbacks_are_required(self) -> None:
        policy = materialize_policy(self.payload(), now=1000)
        missing_approval = authorize_action(
            policy, self.intent(),
            read_verified_approval=lambda _: None,
            read_project_usage=lambda _: self.usage(policy.policy_digest),
            read_verified_scope=lambda _: VerifiedActionScope("commit", ("src/speculoos/new.py",), "c" * 64, ("bounded_task_mutation",)),
            clock=lambda: 1000,
        )
        self.assertIn("verified_approval_missing_or_stale", missing_approval.blockers)
        missing_usage = authorize_action(
            policy, self.intent(),
            read_verified_approval=lambda _: VerifiedApproval(policy.policy_digest, "a", 900, 1900),
            read_project_usage=lambda _: None,
            read_verified_scope=lambda _: VerifiedActionScope("commit", ("src/speculoos/new.py",), "c" * 64, ("bounded_task_mutation",)),
            clock=lambda: 1000,
        )
        self.assertIn("project_usage_unavailable", missing_usage.blockers)
        self.assertFalse(self.decide(approval=VerifiedApproval("c" * 64, "a", 900, 1900)).allowed)
        self.assertFalse(self.decide(usage=self.usage("c" * 64)).allowed)

    def test_expiry_budgets_parallel_limit_and_stop_gate_block(self) -> None:
        policy = materialize_policy(self.payload(), now=1000)
        dispatch = self.intent(action="dispatch_worker")
        for usage, blocker in (
            (self.usage(policy.policy_digest, tasks_started=20), "task_budget_exhausted"),
            (self.usage(policy.policy_digest, attempts_started=30), "attempt_budget_exhausted"),
            (self.usage(policy.policy_digest, active_workers=4), "parallel_limit_reached"),
            (self.usage(policy.policy_digest, elapsed_minutes=120), "time_budget_exhausted"),
            (self.usage(policy.policy_digest, active_stop_gates=("deployment",)), "manual_stop_gate_active"),
        ):
            with self.subTest(blocker=blocker):
                self.assertIn(blocker, self.decide(policy=policy, intent=dispatch, usage=usage).blockers)
        self.assertIn(
            "policy_invalid_or_expired",
            self.decide(policy=policy, now=2000).blockers,
        )


if __name__ == "__main__":
    unittest.main()
