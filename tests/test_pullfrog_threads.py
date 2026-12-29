"""Read-only Pullfrog thread queries. All transport responses are synthetic."""

from __future__ import annotations

import json
import subprocess
import unittest
from unittest.mock import patch

from speculoos import pullfrog_threads as threads


SLUG = "fr-meyer/speculoos"
ARGS = (SLUG, 7, "dev", "a" * 40, "feat/work", "b" * 40)


def thread(index=1, *, resolved=False, outdated=False, author="pullfrog"):
    identity = ({"__typename": "Bot", "login": "pullfrog", "databaseId": 226033991}
                if author == "pullfrog" else {"__typename": "User", "login": author})
    return {
        "id": f"thread-{index}", "isResolved": resolved, "isOutdated": outdated,
        "comments": {"nodes": [{"databaseId": index, "author": identity,
                                "pullRequestReview": {"databaseId": 10}}]},
    }


def tip(name, sha):
    return {"prefix": "refs/heads/", "name": name, "target": {"__typename": "Commit", "oid": sha}}


def page(*nodes, cursor=None, count=None, **drift):
    pr = {
        "number": ARGS[1], "state": "OPEN", "isDraft": False,
        "baseRefName": ARGS[2], "baseRefOid": ARGS[3], "headRefName": ARGS[4], "headRefOid": ARGS[5],
        "baseRepository": {"nameWithOwner": SLUG}, "headRepository": {"nameWithOwner": SLUG},
        "reviewThreads": {
            "totalCount": len(nodes) if count is None else count,
            "pageInfo": {"hasNextPage": cursor is not None, "endCursor": cursor},
            "nodes": list(nodes),
        },
        **drift,
    }
    return {"data": {"repository": {
        "nameWithOwner": SLUG, "pullRequest": pr,
        "baseTip": tip(ARGS[2], ARGS[3]), "headTip": tip(ARGS[4], ARGS[5]),
    }}}


class PullfrogThreadsTests(unittest.TestCase):
    def observe(self, *pages):
        with patch.object(threads, "_read_page", side_effect=pages):
            return threads.inspect_review_threads(*ARGS)

    def test_multiple_pages_bind_both_refs_and_do_not_drop_outdated_findings(self):
        result = self.observe(
            page(thread(1, resolved=True), thread(2, author="someone"), count=3, cursor="next"),
            page(thread(3, outdated=True), count=3),
        )
        self.assertEqual(result["thread_count"], 3)
        self.assertEqual(result["unresolved_count"], 2)
        self.assertEqual(result["unresolved_pullfrog_count"], 1)
        self.assertEqual(result["head_sha"], ARGS[5])
        self.assertEqual(result["base_sha"], ARGS[3])
        self.assertNotIn("someone", json.dumps(result))
        self.assertNotIn("thread-3", json.dumps(result))

    def test_page_drift_is_never_accepted(self):
        for drift in (
            {"number": 8}, {"state": "CLOSED"}, {"isDraft": True},
            {"baseRefName": "main"}, {"baseRefOid": "c" * 40},
            {"headRefName": "feat/other"}, {"headRefOid": "c" * 40},
            {"baseRepository": None}, {"headRepository": {"nameWithOwner": "other/repo"}},
        ):
            with self.subTest(drift=drift), self.assertRaises(threads.ThreadReadError):
                self.observe(page(thread(), count=2, cursor="next"), page(thread(2), count=2, **drift))

    def test_independent_branch_tips_must_match_even_when_the_pr_is_unchanged(self):
        for key, name, sha in (("baseTip", ARGS[2], ARGS[3]), ("headTip", ARGS[4], ARGS[5])):
            for changed in (
                None, {}, tip(name, "c" * 40), tip("another", sha),
                {**tip(name, sha), "prefix": "refs/tags/"},
                {**tip(name, sha), "target": {"__typename": "Tag", "oid": sha}},
                {**tip(name, sha), "target": None},
            ):
                with self.subTest(key=key, changed=changed), self.assertRaises(threads.ThreadReadError):
                    bad = page()
                    bad["data"]["repository"][key] = changed
                    self.observe(bad)
            second = page(thread(2), count=2)
            second["data"]["repository"][key] = tip(name, "c" * 40)
            with self.assertRaises(threads.ThreadReadError):
                self.observe(page(thread(), count=2, cursor="next"), second)

    def test_incomplete_pagination_and_duplicates_fail_closed(self):
        for pages in (
            [page(count=1)], [page(count=501)], [page(count=False)],
            [page(thread(), cursor="", count=2)], [page(thread(), thread())],
            [page(thread(), count=3, cursor="next"), page(thread(2), count=3, cursor="next")],
            [page(thread(), count=2, cursor="next"), page(thread(2), count=1)],
            [page(thread(i), count=9, cursor=str(i)) for i in range(1, 6)],
        ):
            with self.assertRaises(threads.ThreadReadError):
                self.observe(*pages)

    def test_unknown_author_and_bad_resolution_state_are_blockers(self):
        for key, value in (("isResolved", 0), ("isOutdated", None), ("comments", {"nodes": []})):
            with self.assertRaises(threads.ThreadReadError):
                self.observe(page({**thread(), key: value}))
        for author in (None, {"login": "pullfrog", "__typename": "User"},
                       {"login": "pullfrog", "__typename": "Bot", "databaseId": True},
                       {"login": "other", "__typename": "Bot", "databaseId": 226033991}):
            item = thread()
            item["comments"]["nodes"][0]["author"] = author
            with self.assertRaises(threads.ThreadReadError):
                self.observe(page(item))

    def test_metadata_only_graphql_query_and_draft_observation(self):
        completed = subprocess.CompletedProcess([], 0, json.dumps(page(isDraft=True)).encode())
        with patch.object(threads.subprocess, "run", return_value=completed) as run:
            result = threads.inspect_review_threads(*ARGS)
        self.assertEqual(result["thread_count"], 0)
        self.assertTrue(result["draft"])
        run.assert_called_once()
        self.assertEqual(run.call_args.args[0][:3], ["gh", "api", "graphql"])
        body = json.loads(run.call_args.kwargs["input"])
        self.assertTrue(body["query"].strip().startswith("query("))
        for key, name in (("base", ARGS[2]), ("head", ARGS[4])):
            self.assertIn(f"{key}Tip: ref(qualifiedName: ${key})", body["query"])
            self.assertEqual(body["variables"][key], "refs/heads/" + name)
        self.assertNotIn("body", body["query"])
        self.assertLessEqual(run.call_args.kwargs["timeout"], 30)

    def test_graphql_failures_duplicate_keys_timeouts_and_large_responses_are_sanitized(self):
        for raw in (
            b'{"data": {}, "errors":[{"message":"private"}]}',
            b'{"a": "private","a": "private"}', b"private", b" " * 262145,
        ):
            with patch.object(threads.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, raw)):
                with self.assertRaises(threads.ThreadReadError) as raised:
                    threads.inspect_review_threads(*ARGS)
                self.assertNotIn("private", str(raised.exception))
        with patch.object(threads.subprocess, "run", side_effect=subprocess.TimeoutExpired([], 5)):
            with self.assertRaises(threads.ThreadReadError):
                threads.inspect_review_threads(*ARGS)
