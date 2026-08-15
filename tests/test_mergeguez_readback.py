from __future__ import annotations

from copy import deepcopy
import unittest

from speculoos.mergeguez_readback import READBACK_SCHEMA, collect_mergeguez_readback

REPO = "fr-meyer/speculoos"
PR = 314
BASE = "dev"
BRANCH = "speculoos/example"
HEAD = "a" * 40
URL = "https://github.com/fr-meyer/speculoos/pull/314"


def payload() -> dict[str, object]:
    return {
        "repo": REPO,
        "number": PR,
        "html_url": URL,
        "state": "open",
        "draft": False,
        "base": {"repo": REPO, "ref": BASE, "sha": "b" * 40},
        "head": {"repo": REPO, "ref": BRANCH, "sha": HEAD},
        "checks": {
            "ready": True,
            "check_runs": [{"name": "tests", "status": "completed", "conclusion": "success"}],
        },
        "reviews": [
            {
                "user_login": "mergeguez[bot]",
                "state": "CHANGES_REQUESTED",
                "commit_id": HEAD,
                "html_url": "https://github.com/fr-meyer/speculoos/pull/314#review",
            }
        ],
        "sanitized_findings": [
            {
                "id": "F-1",
                "category": "exact_head",
                "severity": "blocker",
                "status": "changes_requested",
                "path": "src/speculoos/merge_plan.py",
                "line": 42,
                "head_sha": HEAD,
                "summary": "Head identity must be checked before publication.",
                "body": "This untrusted raw field must not be copied.",
            }
        ],
    }


def readback(data: object):
    return collect_mergeguez_readback(
        data,
        expected_repository=REPO,
        expected_pull_request=PR,
        expected_base=BASE,
        expected_head_branch=BRANCH,
        expected_head_sha=HEAD,
    )


def test_accepts_exact_head_changes_requested_readback_and_sanitizes_fields() -> None:
    report = readback(payload())

    assert report["status"] == "ok"
    assert report["schema"] == READBACK_SCHEMA
    assert report["provider_invoked"] is False
    assert report["write_permitted"] is False
    assert report["findings"] == [
        {
            "id": "F-1",
            "category": "exact_head",
            "severity": "blocker",
            "status": "changes_requested",
            "path": "src/speculoos/merge_plan.py",
            "line": 42,
            "head_sha": HEAD,
            "summary": "Head identity must be checked before publication.",
        }
    ]
    assert "body" not in report["findings"][0]


def test_rejects_wrong_repository_and_cross_repository_ref() -> None:
    data = payload()
    data["repo"] = "someone/other"
    data["head"] = {"repo": "someone/other", "ref": BRANCH, "sha": HEAD}

    report = readback(data)

    assert report["status"] == "blocked"
    assert any("repository mismatch" in blocker for blocker in report["blockers"])
    assert any(check["name"] == "identity:repository" and check["status"] == "blocked" for check in report["checks"])


def test_rejects_stale_head_and_head_drift() -> None:
    data = payload()
    data["head"] = {"repo": REPO, "ref": BRANCH, "sha": "c" * 40}
    data["initial_head_sha"] = HEAD

    report = readback(data)

    assert report["status"] == "blocked"
    assert any("head_sha mismatch" in blocker for blocker in report["blockers"])
    assert any("head drift" in blocker for blocker in report["blockers"])


def test_rejects_count_only_findings() -> None:
    data = payload()
    data.pop("sanitized_findings")
    data["blocking_findings_count"] = 1

    report = readback(data)

    assert report["status"] == "blocked"
    assert any("count-only" in blocker for blocker in report["blockers"])


def test_rejects_not_ready_checks_and_count_only_reviews() -> None:
    data = payload()
    data["checks"] = {"ready": False, "check_count": 1}
    data["reviews"] = {"count": 1}

    report = readback(data)

    assert report["status"] == "blocked"
    assert any("checks are not explicitly ready" in blocker for blocker in report["blockers"])
    assert any("reviews evidence is count-only" in blocker for blocker in report["blockers"])


def test_rejects_missing_findings_and_ambiguous_summary() -> None:
    data = payload()
    data.pop("sanitized_findings")
    missing = readback(data)
    assert any("findings are missing" in blocker for blocker in missing["blockers"])

    data = payload()
    data["sanitized_findings"] = {"count": 1}
    ambiguous = readback(data)
    assert any("ambiguous" in blocker for blocker in ambiguous["blockers"])


def test_rejects_stale_review_and_finding() -> None:
    data = payload()
    data["reviews"] = [{"state": "CHANGES_REQUESTED", "commit_id": "d" * 40}]
    data["sanitized_findings"] = [dict(payload()["sanitized_findings"][0], head_sha="d" * 40)]

    report = readback(data)

    assert report["status"] == "blocked"
    assert any("review[1] is stale" in blocker for blocker in report["blockers"])
    assert any("finding F-1 is stale" in blocker for blocker in report["blockers"])


def test_rejects_unsafe_finding_path_and_duplicate_id() -> None:
    data = payload()
    first = deepcopy(payload()["sanitized_findings"][0])
    second = deepcopy(first)
    second["path"] = "../outside.py"
    data["sanitized_findings"] = [first, second]

    report = readback(data)

    assert report["status"] == "blocked"
    assert any("ambiguous" in blocker for blocker in report["blockers"])

    data["sanitized_findings"] = [dict(first, id="F-2", path="/outside.py")]
    report = readback(data)
    assert any("unsafe or missing" in blocker for blocker in report["blockers"])


def test_rejects_missing_checks_reviews_open_state_and_draft_proof() -> None:
    data = payload()
    data.pop("checks")
    data.pop("reviews")
    data["state"] = "closed"
    data["draft"] = True

    report = readback(data)

    assert report["status"] == "blocked"
    assert any("checks evidence is missing" in blocker for blocker in report["blockers"])
    assert any("reviews evidence is missing" in blocker for blocker in report["blockers"])
    assert any("not open" in blocker for blocker in report["blockers"])
    assert any("draft state" in blocker for blocker in report["blockers"])


def test_rejects_malformed_expected_identity_without_io() -> None:
    report = collect_mergeguez_readback(
        payload(),
        expected_repository="not-a-repository",
        expected_pull_request=0,
        expected_base="",
        expected_head_branch="",
        expected_head_sha="short",
    )

    assert report["status"] == "blocked"
    assert report["provider_invoked"] is False
    assert any("expectations are required" in blocker for blocker in report["blockers"])


def test_rejects_traversal_like_repository_components_everywhere() -> None:
    for invalid_repository in ("../repo", "owner/..", "./repo", "owner/."):
        data = payload()
        data["repo"] = invalid_repository
        data["base"] = {"repo": invalid_repository, "ref": BASE, "sha": "b" * 40}
        data["head"] = {"repo": invalid_repository, "ref": BRANCH, "sha": HEAD}

        report = collect_mergeguez_readback(
            data,
            expected_repository=invalid_repository,
            expected_pull_request=PR,
            expected_base=BASE,
            expected_head_branch=BRANCH,
            expected_head_sha=HEAD,
        )

        assert report["status"] == "blocked"
        assert report["provider_invoked"] is False
        assert any("expectations are required" in blocker for blocker in report["blockers"])


def test_rejects_conflicting_identity_aliases() -> None:
    data = payload()
    data.update(
        {
            "repository": REPO,
            "repo": "attacker/repository",
            "pull_request": PR,
            "number": PR + 1,
            "base_branch": "release",
            "head_branch": "attacker/branch",
            "head_sha": "c" * 40,
        }
    )

    report = readback(data)

    assert report["status"] == "blocked"
    for identity in ("repository", "pull_request", "base", "head_branch", "head_sha"):
        assert f"{identity} identity aliases conflict" in report["blockers"]


def test_rejects_malformed_identity_aliases_even_when_another_alias_is_valid() -> None:
    data = payload()
    data.update(
        {
            "repository": "owner/..",
            "repo": REPO,
            "pull_request": True,
            "number": PR,
            "base_branch": "release/..",
            "head_branch": "bad\nbranch",
            "head_sha": "short",
            "initial_head_sha": "also-short",
        }
    )

    report = readback(data)

    assert report["status"] == "blocked"
    for identity in ("repository", "pull_request", "base", "head_branch", "head_sha"):
        assert f"{identity} identity contains a malformed alias" in report["blockers"]
    assert "initial head SHA is malformed" in report["blockers"]


def load_tests(
    loader: unittest.TestLoader,
    standard_tests: unittest.TestSuite,
    pattern: str | None,
) -> unittest.TestSuite:
    """Expose the module's provider-free function tests to unittest discovery."""

    del loader, standard_tests, pattern
    suite = unittest.TestSuite()
    for name, test in sorted(globals().items()):
        if name.startswith("test_") and callable(test):
            suite.addTest(unittest.FunctionTestCase(test, description=name))
    return suite
