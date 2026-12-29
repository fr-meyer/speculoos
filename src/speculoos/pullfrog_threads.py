"""Read a bounded, exact-ref GitHub review thread snapshot without comment bodies."""

from __future__ import annotations

import json
import re
import subprocess
import time
from typing import Any, NamedTuple

from .boussole import _reject_duplicate_keys
from .task_metadata import canonical_payload_sha256

_PAGE_LIMIT = 5
_PAGE_SIZE = 100
_PAGE_BYTES = 256 * 1024
_BOT_ID = 226033991
_QUERY = """
query($owner: String!, $repo: String!, $number: Int!, $cursor: String, $base: String!, $head: String!) {
  repository(owner: $owner, name: $repo) {
    nameWithOwner
    baseTip: ref(qualifiedName: $base) { prefix name target { __typename oid } }
    headTip: ref(qualifiedName: $head) { prefix name target { __typename oid } }
    pullRequest(number: $number) {
      number state isDraft baseRefName baseRefOid headRefName headRefOid
      baseRepository { nameWithOwner }
      headRepository { nameWithOwner }
      reviewThreads(first: 100, after: $cursor) {
        totalCount
        pageInfo { hasNextPage endCursor }
        nodes {
          id isResolved isOutdated
          comments(first: 1) {
            nodes {
              databaseId
              author { __typename login ... on Bot { databaseId } }
              pullRequestReview { databaseId }
            }
          }
        }
      }
    }
  }
}
"""


class ThreadReadError(ValueError):
    """Safe diagnostic from an incomplete or stale read."""


class _Thread(NamedTuple):
    node_id: str
    root_id: int
    review_id: int
    resolved: bool
    outdated: bool
    pullfrog: bool


def _read_page(variables: dict[str, Any], timeout: float) -> dict[str, Any]:
    request = json.dumps({"query": _QUERY, "variables": variables}).encode()
    try:
        result = subprocess.run(
            ["gh", "api", "graphql", "--hostname", "github.com", "--input", "-"],
            input=request, check=False, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=timeout,
        )
        if result.returncode or len(result.stdout) > _PAGE_BYTES:
            raise ValueError
        page = json.loads(result.stdout.decode("utf-8"), object_pairs_hook=_reject_duplicate_keys)
    except (OSError, subprocess.TimeoutExpired, ValueError, RecursionError):
        raise ThreadReadError("GitHub review thread query failed or exceeded its bounds") from None
    if not isinstance(page, dict) or page.get("errors", []) != []:
        raise ThreadReadError("GitHub returned incomplete review thread data")
    return page


def _object(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ThreadReadError("malformed GitHub review thread data")
    return value


def _number(value: Any) -> int:
    if type(value) is not int or value <= 0:
        raise ThreadReadError("invalid GitHub review thread identity")
    return value


def _check_tip(value: Any, branch: str, sha: str) -> None:
    # A PR can still report its previous base SHA after the branch has moved.
    ref = _object(value)
    target = _object(ref.get("target"))
    if (ref.get("prefix") != "refs/heads/" or ref.get("name") != branch
            or target.get("__typename") != "Commit" or target.get("oid") != sha):
        raise ThreadReadError("review thread branch tip differs from the pinned commit")


def _thread(node: dict[str, Any]) -> _Thread:
    node_id = node.get("id")
    resolved, outdated = node.get("isResolved"), node.get("isOutdated")
    comments = _object(node.get("comments")).get("nodes")
    if (not isinstance(node_id, str) or not re.fullmatch(r"[A-Za-z0-9_+=/-]{1,256}", node_id)
            or type(resolved) is not bool or type(outdated) is not bool
            or not isinstance(comments, list) or len(comments) != 1):
        raise ThreadReadError("incomplete review thread or root comment")
    root = _object(comments[0])
    author = _object(root.get("author"))
    login, kind = author.get("login"), author.get("__typename")
    if (not isinstance(login, str) or not login or login != login.strip()
            or kind not in ("User", "Bot", "Mannequin", "Organization")):
        raise ThreadReadError("unidentified review thread author")
    if kind == "Bot":
        _number(author.get("databaseId"))
    pullfrog = login.casefold().removesuffix("[bot]") == "pullfrog"
    if pullfrog or author.get("databaseId") == _BOT_ID:
        if not pullfrog or kind != "Bot" or author.get("databaseId") != _BOT_ID:
            raise ThreadReadError("Pullfrog thread author identity drift")
    return _Thread(
        node_id, _number(root.get("databaseId")),
        _number(_object(root.get("pullRequestReview")).get("databaseId")),
        resolved, outdated, pullfrog,
    )


def inspect_review_threads(
    slug: str, number: int, base: str, base_sha: str, branch: str, head: str,
) -> dict[str, Any]:
    """Bind each page to both repositories, both refs, PR and immutable commit ids."""
    owner, name = slug.split("/")
    variables = {"owner": owner, "repo": name, "number": number,
                 "base": "refs/heads/" + base, "head": "refs/heads/" + branch}
    deadline = time.monotonic() + 30
    cursor = None
    cursors: set[str] = set()
    threads: dict[str, _Thread] = {}
    roots: set[int] = set()
    expected = None
    for _ in range(_PAGE_LIMIT):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ThreadReadError("review thread time limit reached")
        page = _read_page({**variables, "cursor": cursor}, remaining)
        repo = _object(_object(page.get("data")).get("repository"))
        pr = _object(repo.get("pullRequest"))
        draft = pr.get("isDraft")
        if (repo.get("nameWithOwner") != slug or _number(pr.get("number")) != number
                or pr.get("state") != "OPEN" or type(draft) is not bool
                or _object(pr.get("baseRepository")).get("nameWithOwner") != slug
                or _object(pr.get("headRepository")).get("nameWithOwner") != slug
                or (pr.get("baseRefName"), pr.get("baseRefOid")) != (base, base_sha)
                or (pr.get("headRefName"), pr.get("headRefOid")) != (branch, head)):
            raise ThreadReadError("review thread repository, PR, base or head changed")
        _check_tip(repo.get("baseTip"), base, base_sha)
        _check_tip(repo.get("headTip"), branch, head)
        connection = _object(pr.get("reviewThreads"))
        info = _object(connection.get("pageInfo"))
        count, nodes = connection.get("totalCount"), connection.get("nodes")
        more = info.get("hasNextPage")
        if (type(count) is not int or not 0 <= count <= _PAGE_LIMIT * _PAGE_SIZE
                or not isinstance(nodes, list) or len(nodes) > _PAGE_SIZE
                or type(more) is not bool or (expected is not None and expected != (draft, count))):
            raise ThreadReadError("incomplete or changing review thread pagination")
        expected = (draft, count)
        for raw in nodes:
            item = _thread(_object(raw))
            if item.node_id in threads or item.root_id in roots:
                raise ThreadReadError("duplicate review thread or root comment")
            threads[item.node_id] = item
            roots.add(item.root_id)
        if not more:
            if len(threads) != count:
                raise ThreadReadError("incomplete review thread collection")
            unresolved = [item for item in threads.values() if not item.resolved]
            identity = {
                "repository": slug, "pr_number": number, "draft": draft,
                "base_ref": base, "base_sha": base_sha, "head_ref": branch, "head_sha": head,
            }
            return {
                **identity,
                "thread_count": count, "unresolved_count": len(unresolved),
                "unresolved_pullfrog_count": sum(item.pullfrog for item in unresolved),
                "snapshot_sha256": canonical_payload_sha256({**identity, "threads": sorted(threads.values())}),
            }
        cursor = info.get("endCursor")
        if (not nodes or not isinstance(cursor, str) or not 0 < len(cursor) <= 1024
                or cursor in cursors or len(threads) >= count):
            raise ThreadReadError("incomplete or repeated review thread cursor")
        cursors.add(cursor)
    raise ThreadReadError("review thread page limit reached")
