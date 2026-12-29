#!/usr/bin/env python3
"""Read-only native CI admission. This preflight cannot certify test execution.

Run from an independently selected immutable controller, never candidate source.
No candidate checkout, subprocess, artifact download, write API or provider call.
"""
from __future__ import annotations

import argparse
import base64
import binascii
import importlib.util
import json
import os
from pathlib import Path
import re
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

_spec = importlib.util.spec_from_file_location("_trusted_independent_ci", Path(__file__).with_name("independent_ci.py"))
ci = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ci)
PolicyError = ci.PolicyError
require = ci._require
SCHEMA = "independent-ci-native-preflight/v1"
MAX_RESPONSE = 4 * 1024 * 1024
REPOSITORY = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")


def _positive(value, label):
    require(type(value) is int and value > 0, "invalid " + label)
    return value


def _sha(value, label):
    require(isinstance(value, str) and bool(ci.SHA.fullmatch(value)), "invalid " + label)
    return value


def _branch(value):
    # Admit a bounded subset of ref names that are safe as REST path components.
    require(isinstance(value, str) and bool(re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_./-]{0,199}", value))
            and ".." not in value and not value.endswith(".")
            and all(part and not part.startswith(".") and not part.endswith(".lock")
                    for part in value.split("/")), "invalid branch name")
    return value


def _object(value, label):
    require(isinstance(value, dict), "missing " + label)
    return value


def _json(data):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            require(key not in result, "duplicate JSON field")
            result[key] = value
        return result
    try:
        return json.loads(data, object_pairs_hook=unique,
                          parse_constant=lambda _: (_ for _ in ()).throw(PolicyError("non-finite JSON")))
    except (ValueError, UnicodeError) as error:
        raise PolicyError("invalid JSON metadata") from error


def _snapshot(pr, repository, pull_number, policy_branch):
    pr = _object(pr, "PR metadata")
    require(type(pr.get("number")) is int and pr["number"] == pull_number, "wrong PR number")
    require(pr.get("state") == "open" and pr.get("merged") is False, "PR is not open/unmerged")
    base, head = _object(pr.get("base"), "base metadata"), _object(pr.get("head"), "head metadata")
    for part in (base, head):
        require(_object(part.get("repo"), "repository metadata").get("full_name") == repository,
                "fork or wrong repository is not admitted")
    require(base.get("ref") == policy_branch, "base is not the configured trusted policy branch")
    count = _positive(pr.get("changed_files"), "changed file count")
    require(count <= 3000, "changed-file inventory exceeds GitHub API qualification limit")
    result = {"base_ref": policy_branch, "head_ref": _branch(head.get("ref")),
              "base_sha": _sha(base.get("sha"), "base SHA"),
              "head_sha": _sha(head.get("sha"), "head SHA"),
              "integration_sha": _sha(pr.get("merge_commit_sha"), "integration SHA"),
              "changed_files": count}
    require(result["integration_sha"] not in (result["head_sha"], result["base_sha"]),
            "integration must be a distinct merge candidate")
    return result


def _verify_refs(fetch, prefix, pull_number, observed):
    # The PR snapshot and its temporary merge can both lag behind a changed
    # branch. Use exact Git refs independently of the PR API on every pass.
    for suffix, expected in (
        ("heads/" + observed["base_ref"], observed["base_sha"]),
        ("heads/" + observed["head_ref"], observed["head_sha"]),
        (f"pull/{pull_number}/merge", observed["integration_sha"]),
    ):
        ref = _object(fetch(prefix + "/git/ref/" + suffix), "Git ref")
        require(ref.get("ref") == "refs/" + suffix, "wrong Git ref")
        obj = _object(ref.get("object"), "Git ref target")
        require(obj.get("type") == "commit" and obj.get("sha") == expected,
                "base, head or integration ref moved or is not a commit")


def validate_event(environment, event, pull_number):
    """Event JSON is supplied by Actions, not a candidate file or CLI evidence flag."""
    event = _object(event, "GitHub event")
    repository = environment.get("GITHUB_REPOSITORY", "")
    require(bool(REPOSITORY.fullmatch(repository)), "invalid event repository")
    require(_object(event.get("repository"), "event repository").get("full_name") == repository,
            "event repository mismatch")
    kind = environment.get("GITHUB_EVENT_NAME")
    require(kind in ("pull_request", "workflow_dispatch"), "unsupported native admission event")
    if kind == "pull_request":
        require(type(event.get("number")) is int and event["number"] == pull_number,
                "event PR number mismatch")
        return _object(event.get("pull_request"), "event PR")
    number = _object(event.get("inputs"), "dispatch inputs").get("pull_number")
    require(isinstance(number, str) and number.isascii() and number.isdigit() and int(number) == pull_number,
            "dispatch PR number mismatch")
    return None


def collect_preflight(fetch, *, repository, pull_number, policy_branch, run_id, run_attempt,
                      controller_sha, event_pull_request=None):
    require(isinstance(repository, str) and bool(REPOSITORY.fullmatch(repository)), "invalid repository")
    _positive(pull_number, "PR number")
    _positive(run_id, "run id")
    _positive(run_attempt, "run attempt")
    _sha(controller_sha, "immutable controller SHA")
    _branch(policy_branch)
    prefix = "/repos/" + repository
    pr_path = prefix + "/pulls/" + str(pull_number)
    observed = _snapshot(fetch(pr_path), repository, pull_number, policy_branch)
    if event_pull_request is not None:
        require(_snapshot(event_pull_request, repository, pull_number, policy_branch) == observed,
                "stale event PR identity")
    merge = observed["integration_sha"]
    _verify_refs(fetch, prefix, pull_number, observed)
    commit = _object(fetch(prefix + "/git/commits/" + merge), "integration commit")
    require(commit.get("sha") == merge and commit.get("parents") is not None, "wrong integration commit")
    parents = commit["parents"]
    require(isinstance(parents, list) and len(parents) == 2 and all(isinstance(p, dict) for p in parents)
            and [p.get("sha") for p in parents] == [observed["base_sha"], observed["head_sha"]],
            "integration parents do not match exact base/head")
    paths, names = [], set()
    count = observed["changed_files"]
    for offset in range(0, count, 100):
        rows = fetch(pr_path + "/files?per_page=100&page=" + str(offset // 100 + 1))
        require(isinstance(rows, list) and len(rows) == min(100, count - offset),
                "incomplete changed-file pagination")
        _verify_refs(fetch, prefix, pull_number, observed)
        for row in rows:
            row = _object(row, "changed file")
            path = ci._safe_path(row.get("filename"))
            require(path not in names, "duplicate changed filename")
            names.add(path)
            paths.append(path)
            require(row.get("status") in ("added", "removed", "modified", "renamed", "copied", "changed", "unchanged"),
                    "unknown changed-file status")
            if row["status"] in ("renamed", "copied"):
                paths.append(ci._safe_path(row.get("previous_filename")))
    policy = _object(fetch(prefix + "/contents/.ci/suites.v1.json?ref=" + observed["base_sha"]), "trusted registry")
    require(policy.get("type") == "file" and policy.get("path") == ".ci/suites.v1.json"
            and policy.get("encoding") == "base64", "registry must be the trusted base JSON file")
    size = _positive(policy.get("size"), "registry size")
    require(size <= 1024 * 1024 and isinstance(policy.get("content"), str), "registry size/encoding not admitted")
    try:
        data = base64.b64decode("".join(policy["content"].splitlines()), validate=True)
    except (ValueError, binascii.Error) as error:
        raise PolicyError("invalid registry base64") from error
    require(len(data) == size, "truncated registry content")
    registry = _json(data)
    require(_snapshot(fetch(pr_path), repository, pull_number, policy_branch) == observed,
            "PR changed during trusted metadata collection")
    _verify_refs(fetch, prefix, pull_number, observed)
    context = {"repository": repository, "run_id": run_id, "run_attempt": run_attempt,
               "base_sha": observed["base_sha"], "head_sha": observed["head_sha"],
               "integration_sha": merge, "policy_sha": observed["base_sha"]}
    plan = ci.build_plan(registry, context, paths)
    # Empty jobs are deliberate. No native supervisor exists to attest measurements.
    jobs = {"source": "github-needs-supervisor/v1", "context": context,
            "plan_digest": plan["plan_digest"], "jobs": {}}
    aggregate = ci.aggregate(registry, context, paths, plan, jobs)
    require(aggregate["status"] == "blocked", "preflight must never certify execution")
    return {"schema_version": SCHEMA, "status": "blocked", "admission_status": plan["status"],
            "pull_number": pull_number, "controller_sha": controller_sha, "plan": plan,
            "aggregate": aggregate, "authenticated_hosted_evidence": False,
            "candidate_execution": False, "provider_calls": 0}


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise PolicyError("GitHub redirect refused; revalidate repository identity")


class GitHubReader:
    def __init__(self, credential):
        require(isinstance(credential, str) and bool(credential), "missing read-only GitHub token")
        # Keep only the request header, not a duplicate raw credential attribute.
        self.authorization = "Bearer " + credential
        self.opener = build_opener(_NoRedirect())

    def __call__(self, path):
        require(isinstance(path, str) and path.startswith("/repos/") and ":" not in path
                and ".." not in path and chr(92) not in path, "unsafe GitHub API path")
        request = Request("https://api.github.com" + path, method="GET", headers={
            "Authorization": self.authorization, "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "independent-ci-native-admission"})
        try:
            with self.opener.open(request, timeout=20) as response:
                data = response.read(MAX_RESPONSE + 1)
                require(len(data) <= MAX_RESPONSE, "GitHub response exceeds qualified size")
                return _json(data)
        except HTTPError as error:
            raise PolicyError("GitHub metadata read refused (HTTP %d); no retry or write attempted" % error.code) from None
        except (URLError, TimeoutError, OSError):
            raise PolicyError("GitHub metadata read unavailable; no retry or write attempted") from None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pull-number", type=int, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        event = _json(Path(os.environ["GITHUB_EVENT_PATH"]).read_bytes())
        event_pr = validate_event(os.environ, event, args.pull_number)
        result = collect_preflight(GitHubReader(os.environ.get("GH_TOKEN")),
                    repository=os.environ["GITHUB_REPOSITORY"], pull_number=args.pull_number,
                    policy_branch=os.environ.get("INDEPENDENT_CI_POLICY_BRANCH", ""),
                    controller_sha=os.environ.get("INDEPENDENT_CI_CONTROLLER_SHA", ""),
                    run_id=int(os.environ["GITHUB_RUN_ID"]), run_attempt=int(os.environ["GITHUB_RUN_ATTEMPT"]),
                    event_pull_request=event_pr)
    except (PolicyError, KeyError, ValueError, OSError, TypeError):
        result = {"schema_version": SCHEMA, "status": "blocked", "authenticated_hosted_evidence": False,
                  "candidate_execution": False, "blockers": ["native admission failed; metadata/configuration not qualified"]}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + chr(10), encoding="utf-8")
    print("Independent CI: blocked. Metadata preflight is not qualified execution evidence.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
