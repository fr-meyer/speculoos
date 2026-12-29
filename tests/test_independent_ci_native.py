import base64
import copy
import importlib.util
import json
from pathlib import Path
import unittest
from unittest.mock import Mock
from urllib.error import HTTPError

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("independent_ci_native", ROOT / "scripts/ci/independent_ci_native.py")
native = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(native)


def registry():
    return {"schema_version": "independent-ci-registry/v1", "policy_id": "fixture-policy",
            "semantics": ["head", "integration"], "runtime_profiles": {}, "suites": [
                {"id": "unit", "kind": "unit", "platform": "linux", "required": "always",
                 "paths": ["**"], "command": ["python3", "-m", "unittest"], "minimum_tests": 1}]}


class NativeAdmissionTests(unittest.TestCase):
    def setUp(self):
        self.repository = "owner/product"
        self.base, self.head, self.merge, self.controller = [c * 40 for c in "abcd"]
        self.pr = {"number": 7, "state": "open", "merged": False, "changed_files": 1,
                   "base": {"sha": self.base, "ref": "dev", "repo": {"full_name": self.repository}},
                   "head": {"sha": self.head, "ref": "feat/example", "repo": {"full_name": self.repository}},
                   "merge_commit_sha": self.merge}
        self.policy = registry()
        self.files = [{"filename": "src/new.py", "status": "renamed", "previous_filename": "tests/old.py"}]
        self.calls, self.reads, self.mutate_second = [], 0, None

    def fetch(self, path):
        self.calls.append(path)
        prefix = "/repos/owner/product"
        if path == prefix + "/pulls/7":
            self.reads += 1
            result = copy.deepcopy(self.pr)
            if self.reads == 2 and self.mutate_second:
                self.mutate_second(result)
            return result
        for suffix, sha in (("heads/dev", self.base), ("heads/feat/example", self.head), ("pull/7/merge", self.merge)):
            if path == prefix + "/git/ref/" + suffix:
                return {"ref": "refs/" + suffix, "object": {"type": "commit", "sha": sha}}
        if path == prefix + "/git/commits/" + self.merge:
            return {"sha": self.merge, "parents": [{"sha": self.base}, {"sha": self.head}]}
        if path.startswith(prefix + "/pulls/7/files?"):
            page = int(path.rsplit("page=", 1)[1])
            return copy.deepcopy(self.files[(page - 1) * 100:page * 100])
        if path == prefix + "/contents/.ci/suites.v1.json?ref=" + self.base:
            data = json.dumps(self.policy).encode()
            return {"type": "file", "path": ".ci/suites.v1.json", "encoding": "base64",
                    "size": len(data), "content": base64.b64encode(data).decode()}
        self.fail("unexpected API read: " + path)

    def collect(self, **changes):
        arguments = dict(repository=self.repository, pull_number=7, policy_branch="dev",
                         run_id=11, run_attempt=1, controller_sha=self.controller)
        arguments.update(changes)
        return native.collect_preflight(self.fetch, **arguments)

    def test_exact_head_base_and_integration_are_bound(self):
        result = self.collect()
        self.assertEqual(result["plan"]["context"], {"repository": self.repository, "run_id": 11,
                         "run_attempt": 1, "base_sha": self.base, "head_sha": self.head,
                         "integration_sha": self.merge, "policy_sha": self.base})
        self.assertEqual(result["controller_sha"], self.controller)
        self.assertEqual(self.reads, 2)

    def test_rename_includes_old_and_new_paths(self):
        self.assertEqual(self.collect()["plan"]["changed_paths"], ["src/new.py", "tests/old.py"])

    def test_empty_runtime_registry_never_produces_green(self):
        result = self.collect()
        self.assertEqual((result["status"], result["admission_status"]), ("blocked", "blocked"))
        self.assertFalse(result["authenticated_hosted_evidence"])

    def test_even_ready_synthetic_policy_cannot_invent_execution(self):
        self.policy["runtime_profiles"]["linux"] = {"qualification_sha256": "1" * 64,
             "image": "ghcr.io/example/fixture@sha256:" + "2" * 64}
        result = self.collect()
        self.assertEqual((result["admission_status"], result["status"]), ("ready", "blocked"))
        self.assertTrue(any("missing" in x for x in result["aggregate"]["blockers"]))

    def test_forks_wrong_base_and_closed_pr_are_rejected(self):
        mutations = [lambda p: p["head"].update(repo={"full_name": "attacker/fork"}),
                     lambda p: p["base"].update(ref="unapproved"),
                     lambda p: p["base"].update(repo={"full_name": "other/repo"}),
                     lambda p: p.update(state="closed"), lambda p: p.update(merged=True),
                     lambda p: p.update(number=8)]
        for mutate in mutations:
            original = copy.deepcopy(self.pr)
            mutate(self.pr)
            with self.subTest(mutation=mutate), self.assertRaises(native.PolicyError):
                self.collect()
            self.pr = original

    def test_missing_or_head_alias_integration_is_rejected(self):
        for merge in (None, self.head, "latest"):
            self.pr["merge_commit_sha"] = merge
            with self.subTest(merge=merge), self.assertRaises(native.PolicyError):
                self.collect()

    def test_wrong_merge_ref_or_parents_fail_closed(self):
        original = self.fetch
        for replacement in ({"ref": "refs/pull/7/merge", "object": {"type": "commit", "sha": "e" * 40}},
                            {"sha": self.merge, "parents": [{"sha": self.head}, {"sha": self.base}]},
                            {"sha": self.merge, "parents": [{"sha": self.head}]}):
            def fetch(path):
                if ("object" in replacement and "/git/ref/pull/" in path) or ("parents" in replacement and "/git/commits/" in path):
                    return replacement
                return original(path)
            with self.subTest(replacement=replacement), self.assertRaises(native.PolicyError):
                native.collect_preflight(fetch, repository=self.repository, pull_number=7, policy_branch="dev",
                                         run_id=11, run_attempt=1, controller_sha=self.controller)

    def test_head_base_merge_and_count_races_fail_closed(self):
        for mutate in (lambda p: p["head"].update(sha="e" * 40),
                       lambda p: p["head"].update(ref="feat/renamed"),
                       lambda p: p["base"].update(sha="e" * 40),
                       lambda p: p.update(merge_commit_sha="e" * 40),
                       lambda p: p.update(changed_files=2), lambda p: p.update(state="closed")):
            self.reads, self.mutate_second = 0, mutate
            with self.subTest(mutation=mutate), self.assertRaises(native.PolicyError):
                self.collect()

    def test_ref_tips_must_match_the_pr_even_with_a_matching_merge_commit(self):
        original = self.fetch
        for suffix, sha in (("heads/dev", self.base), ("heads/feat/example", self.head)):
            for replacement in (
                None, {}, {"ref": "refs/" + suffix, "object": None},
                {"ref": "refs/tags/dev", "object": {"type": "commit", "sha": sha}},
                {"ref": "refs/" + suffix, "object": {"type": "tag", "sha": sha}},
                {"ref": "refs/" + suffix, "object": {"type": "commit", "sha": "e" * 40}},
            ):
                def fetch(path):
                    return replacement if path.endswith("/git/ref/" + suffix) else original(path)
                with self.subTest(suffix=suffix, replacement=replacement), self.assertRaises(native.PolicyError):
                    native.collect_preflight(fetch, repository=self.repository, pull_number=7, policy_branch="dev",
                                             run_id=11, run_attempt=1, controller_sha=self.controller)

    def test_each_changed_file_page_and_final_pr_read_recheck_all_three_refs(self):
        self.pr["changed_files"] = 101
        self.files = [{"filename": f"src/{i}.py", "status": "added"} for i in range(101)]
        for suffix in ("heads/dev", "heads/feat/example", "pull/7/merge"):
            for boundary in ("page=1", "page=2", "final"):
                self.calls, self.reads = [], 0

                def fetch(path):
                    result = self.fetch(path)
                    if path.endswith("/git/ref/" + suffix):
                        if boundary == "final":
                            changed = self.reads == 2
                        else:
                            pages = [p for p in self.calls if "/files?" in p]
                            changed = self.reads == 1 and pages and pages[-1].endswith(boundary)
                        if changed:
                            result["object"]["sha"] = "e" * 40
                    return result

                with self.subTest(suffix=suffix, boundary=boundary), self.assertRaises(native.PolicyError):
                    native.collect_preflight(fetch, repository=self.repository, pull_number=7, policy_branch="dev",
                                             run_id=11, run_attempt=1, controller_sha=self.controller)

    def test_branch_names_cannot_change_the_metadata_endpoint(self):
        for branch in (None, "", "dev//x", "../dev", "a%2Fb", "a?b", "a#b", "feat/.hidden", "a.lock", "x/"):
            self.pr["head"]["ref"] = branch
            self.calls = []
            with self.subTest(branch=branch), self.assertRaises(native.PolicyError):
                self.collect()
            self.assertEqual(self.calls, ["/repos/owner/product/pulls/7"])

    def test_incomplete_oversized_bool_or_duplicate_inventory_is_rejected(self):
        for count in (0, True, 2, 3001):
            self.pr["changed_files"] = count
            with self.subTest(count=count), self.assertRaises(native.PolicyError):
                self.collect()
        self.pr["changed_files"] = 2
        self.files *= 2
        with self.assertRaises(native.PolicyError):
            self.collect()

    def test_pagination_is_bounded_and_complete(self):
        self.pr["changed_files"] = 101
        self.files = [{"filename": "tests/test_%d.py" % n, "status": "modified"} for n in range(101)]
        result = self.collect()
        self.assertEqual(len(result["plan"]["changed_paths"]), 101)
        self.assertEqual(len([p for p in self.calls if "/files?" in p]), 2)

    def test_missing_rename_source_and_unsafe_paths_are_rejected(self):
        for row in ({"filename": "new.py", "status": "renamed"},
                    {"filename": "../escape", "status": "modified"},
                    {"filename": "ok.py", "status": "renamed", "previous_filename": "../policy"}):
            self.files = [row]
            with self.subTest(row=row), self.assertRaises(native.PolicyError):
                self.collect()

    def test_registry_read_is_pinned_to_trusted_base_not_head(self):
        self.collect()
        self.assertEqual([p for p in self.calls if "/contents/" in p],
                         ["/repos/owner/product/contents/.ci/suites.v1.json?ref=" + self.base])

    def test_unpinned_controller_bool_run_and_injected_identity_fail_before_api(self):
        for change in ({"controller_sha": "dev"}, {"repository": "owner/repo/../../secrets"},
                       {"run_id": True}, {"run_attempt": 0}, {"pull_number": True}, {"policy_branch": ""}):
            self.calls = []
            with self.subTest(change=change), self.assertRaises(native.PolicyError):
                self.collect(**change)
            self.assertEqual(self.calls, [])

    def test_duplicate_registry_json_keys_are_rejected(self):
        original = self.fetch
        payload = b'{"schema_version": "one", "schema_version": "two"}'
        def fetch(path):
            if "/contents/" in path:
                return {"type": "file", "path": ".ci/suites.v1.json", "encoding": "base64",
                        "size": len(payload), "content": base64.b64encode(payload).decode()}
            return original(path)
        with self.assertRaises(native.PolicyError):
            native.collect_preflight(fetch, repository=self.repository, pull_number=7, policy_branch="dev",
                                     run_id=11, run_attempt=1, controller_sha=self.controller)

    def test_event_context_rejects_wrong_number_repository_and_target_event(self):
        env = {"GITHUB_EVENT_NAME": "pull_request", "GITHUB_REPOSITORY": self.repository}
        event = {"number": 7, "repository": {"full_name": self.repository}, "pull_request": self.pr}
        native.validate_event(env, event, 7)
        for mutation in (lambda e: e.update(number=8), lambda e: e["repository"].update(full_name="attacker/fork")):
            changed = copy.deepcopy(event)
            mutation(changed)
            with self.assertRaises(native.PolicyError):
                native.validate_event(env, changed, 7)
        with self.assertRaises(native.PolicyError):
            native.validate_event({**env, "GITHUB_EVENT_NAME": "pull_request_target"}, event, 7)

    def test_stale_event_cannot_be_rebound_to_fresh_api_head(self):
        stale = copy.deepcopy(self.pr)
        stale["head"]["sha"] = "e" * 40
        with self.assertRaises(native.PolicyError):
            self.collect(event_pull_request=stale)
        stale["head"].update(sha=self.head, ref="feat/same-commit")
        with self.assertRaises(native.PolicyError):
            self.collect(event_pull_request=stale)

    def test_manual_dispatch_binds_existing_pr_number(self):
        env = {"GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_REPOSITORY": self.repository}
        event = {"repository": {"full_name": self.repository}, "inputs": {"pull_number": "7"}}
        self.assertIsNone(native.validate_event(env, event, 7))
        for value in (True, "7.0", "8", "seven"):
            event["inputs"]["pull_number"] = value
            with self.subTest(value=value), self.assertRaises(native.PolicyError):
                native.validate_event(env, event, 7)

    def test_rest_client_only_uses_fixed_origin_get_and_bounded_reads(self):
        reader = native.GitHubReader("synthetic-token-not-a-credential")
        response = Mock()
        response.read.return_value = b'{"ok": true}'
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        reader.opener = Mock()
        reader.opener.open.return_value = response
        self.assertEqual(reader("/repos/owner/product/pulls/7"), {"ok": True})
        self.assertFalse(hasattr(reader, "token"))
        request = reader.opener.open.call_args.args[0]
        self.assertEqual(request.full_url, "https://api.github.com/repos/owner/product/pulls/7")
        self.assertEqual(request.get_method(), "GET")
        self.assertIsNone(request.data)
        response.read.assert_called_once_with(native.MAX_RESPONSE + 1)
        for path in ("https://attacker.invalid", "/repos/owner/../secrets", "/user"):
            with self.subTest(path=path), self.assertRaises(native.PolicyError):
                reader(path)
        self.assertEqual(reader.opener.open.call_count, 1)

    def test_rate_limit_does_not_retry_or_echo_response_body(self):
        reader = native.GitHubReader("synthetic-token-not-a-credential")
        reader.opener = Mock()
        reader.opener.open.side_effect = HTTPError("https://api.github.com", 429,
                       "synthetic-sensitive-response", {}, None)
        with self.assertRaises(native.PolicyError) as caught:
            reader("/repos/owner/product/pulls/7")
        self.assertNotIn("synthetic-sensitive-response", str(caught.exception))
        self.assertEqual(reader.opener.open.call_count, 1)

    def test_redirects_cannot_forward_authorization(self):
        with self.assertRaises(native.PolicyError):
            native._NoRedirect().redirect_request(None, None, 302, "moved", {}, "https://attacker.invalid")

    def test_truncated_registry_is_not_a_valid_policy(self):
        original = self.fetch
        def fetch(path):
            value = original(path)
            if "/contents/" in path:
                value["size"] += 1
            return value
        with self.assertRaises(native.PolicyError):
            native.collect_preflight(fetch, repository=self.repository, pull_number=7, policy_branch="dev",
                                     run_id=11, run_attempt=1, controller_sha=self.controller)


if __name__ == "__main__":
    unittest.main()
