"""Publish wording and packet checks for Speculoos PRs."""

from __future__ import annotations

import re
import subprocess
from argparse import Namespace
from pathlib import Path
from typing import Any

import yaml

from .delivery_policy_repo import collect_repo_delivery_policy
from .documentation_sync import classify_documentation_sync_paths, parse_documentation_impact
from .reporting import emit_report
from .task_metadata import load_task_metadata
from .validation import changed_files

DEFAULT_POLICY: dict[str, Any] = {
    "schema_version": "0.1",
    "changed_files": {
        "required": False,
        "headings": ["Changed Files", "Changed Files For Publish"],
    },
    "release_flow": {
        "canonical_phrases": [
            "feature PRs target `dev`",
            "release/promotion PRs target `main`",
        ],
        "forbidden_phrases": [
            "release PRs promote `dev` to `main`",
            "release PRs into main",
        ],
    },
    "publication_boundary": {
        "required_terms": [
            "Publication Boundary",
            "Vibe/Plancha",
            "release",
            "credential",
            "model-route",
            "autonomous loop",
            "approval",
        ],
    },
    "planning_only": {
        "markers": ["Planning/docs/metadata only", "planning-only"],
        "forbidden_overclaim_patterns": [
            r"\bimplements? new commands?\b",
            r"\benables? automation\b",
            r"\bcuts? a release\b",
            r"\bpublishes? a release\b",
        ],
    },
    "documentation_impact": {
        "headings": ["Documentation Impact", "Docs Impact"],
        "no_impact_markers": [
            "No user-facing documentation changes required",
            "no-doc-impact",
        ],
    },
    "scrub_patterns": [
        {
            "name": "competitor-reference",
            "regex": r"t[r]aycer(-parity)?",
        }
    ],
}

SCOPE_STOPWORDS = {
    "a",
    "an",
    "and",
    "for",
    "future",
    "in",
    "into",
    "of",
    "on",
    "or",
    "pr",
    "prs",
    "pull",
    "repo",
    "request",
    "requests",
    "the",
    "to",
    "with",
}


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def _git_lines(repo: Path, *args: str) -> list[str]:
    result = _git(repo, *args)
    if result.returncode != 0:
        return []
    return [line for line in result.stdout.splitlines() if line]


def _check(name: str, status: str, detail: str = "") -> dict[str, str]:
    return {"name": name, "status": status, "detail": detail}


def _repo_path(repo: str) -> Path:
    return Path(repo).resolve()


def _resolve(repo: Path, path_value: str | None) -> Path | None:
    if not path_value:
        return None
    path = Path(path_value)
    if not path.is_absolute():
        path = repo / path
    return path


def _read_required_text(repo: Path, path_value: str | None, label: str, blockers: list[str]) -> tuple[str, str | None]:
    path = _resolve(repo, path_value)
    if path is None:
        blockers.append(f"missing --{label}")
        return "", None
    try:
        return path.read_text(encoding="utf-8"), str(path)
    except OSError as exc:
        blockers.append(f"cannot read {label}: {exc}")
        return "", str(path)


def _deep_merge(default: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged: dict[str, Any] = dict(default)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def _load_policy(repo: Path, policy_path: str | None, warnings: list[str], blockers: list[str]) -> tuple[dict[str, Any], str | None]:
    path = _resolve(repo, policy_path or ".speculoos/publish-policy.yaml")
    if path is None or not path.exists():
        warnings.append("publish policy missing; using built-in defaults")
        return DEFAULT_POLICY, str(path) if path else None
    try:
        payload = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as exc:
        blockers.append(f"cannot read publish policy: {exc}")
        return DEFAULT_POLICY, str(path)
    if not isinstance(payload, dict):
        blockers.append("publish policy must be a YAML mapping")
        return DEFAULT_POLICY, str(path)
    return _deep_merge(DEFAULT_POLICY, payload), str(path)


def _as_list(value: Any) -> list[Any]:
    if isinstance(value, list):
        return value
    if value is None:
        return []
    return [value]


def _actual_changed_files(repo: Path, base: str) -> list[str]:
    files = set(_git_lines(repo, "diff", "--name-only", f"{base}...HEAD"))
    files.update(changed_files(repo))
    return sorted(files)


def _normalize_heading(line: str) -> str:
    return line.strip().lstrip("#").strip().rstrip(":").casefold()


def _extract_path_bullet(line: str) -> str | None:
    text = line.strip()
    if not text.startswith(("-", "*")):
        return None
    text = re.sub(r"^[-*]\s+(?:\[[ xX]\]\s+)?", "", text).strip()
    text = text.strip("`'\" ")
    if not text or text.lower() in {"none", "n/a"}:
        return None
    if text.startswith(("http://", "https://")):
        return None
    if " " in text and not ("/" in text or "." in text):
        return None
    return text


def _listed_changed_files(markdown: str, headings: list[str]) -> list[str] | None:
    wanted = {_normalize_heading(heading) for heading in headings}
    in_section = False
    found_heading = False
    files: list[str] = []
    for line in markdown.splitlines():
        if line.startswith("#"):
            heading = _normalize_heading(line)
            if in_section and heading not in wanted:
                break
            if heading in wanted:
                in_section = True
                found_heading = True
                continue
        if not in_section:
            continue
        path = _extract_path_bullet(line)
        if path:
            files.append(path)
    if not found_heading:
        return None
    return sorted(dict.fromkeys(files))


def _section_lines(markdown: str, headings: list[str]) -> list[str] | None:
    wanted = {_normalize_heading(heading) for heading in headings}
    in_section = False
    found_heading = False
    lines: list[str] = []
    for line in markdown.splitlines():
        if line.startswith("#"):
            heading = _normalize_heading(line)
            if in_section and heading not in wanted:
                break
            if heading in wanted:
                in_section = True
                found_heading = True
                continue
        if in_section:
            lines.append(line)
    if not found_heading:
        return None
    return lines


def _without_changed_files_section(markdown: str, headings: list[str]) -> str:
    wanted = {_normalize_heading(heading) for heading in headings}
    if not wanted:
        return markdown

    kept: list[str] = []
    skipping = False
    for line in markdown.splitlines():
        if line.startswith("#"):
            heading = _normalize_heading(line)
            if heading in wanted:
                skipping = True
                continue
            skipping = False
        if not skipping:
            kept.append(line)
    return "\n".join(kept)


def _contains_casefold(haystack: str, needle: str) -> bool:
    return needle.casefold() in haystack.casefold()


def _markdown_plain_text(text: str) -> str:
    return re.sub(r"[`*_#>\[\]\(\)]", " ", text)


def _scope_tokens(text: str) -> list[str]:
    return [
        token
        for token in re.findall(r"[a-z0-9][a-z0-9-]*", _markdown_plain_text(text).casefold())
        if token not in SCOPE_STOPWORDS and len(token) > 1
    ]


def _scope_anchors(task_payload: dict[str, Any]) -> list[str]:
    anchors: list[str] = []
    title = task_payload.get("title")
    if isinstance(title, str) and title.strip():
        anchors.append(title.strip())
    for item in _as_list(task_payload.get("scope")):
        if isinstance(item, str) and item.strip():
            anchors.append(item.strip())
    return list(dict.fromkeys(anchors))


def _artifact_matches_scope(text: str, anchor: str) -> bool:
    if _contains_casefold(text, anchor):
        return True
    anchor_tokens = _scope_tokens(anchor)
    if not anchor_tokens:
        return False
    artifact_tokens = set(_scope_tokens(text))
    if any("-" in token and token in artifact_tokens for token in anchor_tokens):
        return True
    required = min(2, len(anchor_tokens))
    return len([token for token in anchor_tokens if token in artifact_tokens]) >= required


def _check_changed_files(
    *,
    repo: Path,
    policy: dict[str, Any],
    pr_body: str,
    base: str,
    checks: list[dict[str, str]],
    warnings: list[str],
    blockers: list[str],
) -> None:
    config = policy.get("changed_files", {})
    headings = [str(item) for item in _as_list(config.get("headings"))]
    listed = _listed_changed_files(pr_body, headings)
    actual = _actual_changed_files(repo, base)
    if listed is None:
        if config.get("required"):
            checks.append(_check("changed_files_section", "failed", "missing changed-files section"))
            blockers.append("PR body must include a changed-files section")
        else:
            checks.append(_check("changed_files_section", "skipped", "no changed-files section"))
            warnings.append("PR body has no changed-files section")
        return
    if listed != actual:
        missing = sorted(set(actual) - set(listed))
        extra = sorted(set(listed) - set(actual))
        detail = f"missing={missing[:5]} extra={extra[:5]}"
        checks.append(_check("changed_files_match", "failed", detail[:300]))
        blockers.append("changed-files section does not match git diff")
        return
    checks.append(_check("changed_files_match", "passed", f"{len(actual)} file(s)"))


def _check_release_flow(policy: dict[str, Any], corpus: str, checks: list[dict[str, str]], blockers: list[str]) -> None:
    config = policy.get("release_flow", {})
    forbidden = [str(item) for item in _as_list(config.get("forbidden_phrases"))]
    hits = [phrase for phrase in forbidden if _contains_casefold(corpus, phrase)]
    if hits:
        checks.append(_check("release_flow_forbidden_wording", "failed", ", ".join(hits)[:300]))
        blockers.append("release-flow wording uses a forbidden non-canonical phrase")
        return

    canonical = [str(item) for item in _as_list(config.get("canonical_phrases"))]
    if all(_contains_casefold(corpus, phrase) for phrase in canonical):
        checks.append(_check("release_flow_canonical", "passed", "canonical phrases present"))
        return

    checks.append(_check("release_flow_canonical", "failed", "missing canonical release-flow phrases"))
    blockers.append("release-flow wording must include the canonical policy phrases")


def _check_publication_boundary(policy: dict[str, Any], pr_body: str, checks: list[dict[str, str]], blockers: list[str]) -> None:
    config = policy.get("publication_boundary", {})
    required = [str(item) for item in _as_list(config.get("required_terms"))]
    missing = [term for term in required if not _contains_casefold(pr_body, term)]
    if missing:
        checks.append(_check("publication_boundary", "failed", ", ".join(missing)[:300]))
        blockers.append("PR body publication boundary is missing required terms")
    else:
        checks.append(_check("publication_boundary", "passed", f"{len(required)} term(s)"))


def _check_documentation_impact(
    *,
    repo: Path,
    policy: dict[str, Any],
    pr_body: str,
    base: str,
    task_payload: dict[str, Any],
    checks: list[dict[str, str]],
    blockers: list[str],
) -> None:
    public_surface_files, user_facing_docs = classify_documentation_sync_paths(_actual_changed_files(repo, base))
    if not public_surface_files:
        checks.append(_check("documentation_impact", "skipped", "no public Speculoos surface changes"))
        return

    config = policy.get("documentation_impact", {})
    section_lines = _section_lines(pr_body, [str(item) for item in _as_list(config.get("headings"))])
    if section_lines is None:
        checks.append(_check("documentation_impact", "failed", "missing documentation impact section"))
        blockers.append("PR body must include a Documentation Impact section when public Speculoos surfaces change")
        return

    section_text = "\n".join(section_lines)
    impact_status, rationale, errors = parse_documentation_impact(task_payload)
    if errors:
        checks.append(_check("documentation_impact", "failed", "; ".join(errors)[:300]))
        blockers.extend(errors)
        return

    if user_facing_docs:
        mentioned = [path for path in user_facing_docs if _contains_casefold(section_text, path)]
        if not mentioned:
            checks.append(_check("documentation_impact", "failed", "docs changed but not named in packet"))
            blockers.append("Documentation Impact section must mention at least one changed user-facing doc path")
            return
        checks.append(_check("documentation_impact", "passed", ", ".join(mentioned[:3])[:300]))
        return

    if impact_status != "none" or not rationale:
        checks.append(_check("documentation_impact", "failed", "missing task no-doc-impact rationale"))
        blockers.append(
            "task metadata must declare documentation_impact.status: none with rationale when public surfaces change without user-facing docs"
        )
        return

    markers = [str(item) for item in _as_list(config.get("no_impact_markers"))]
    marker_hits = [marker for marker in markers if _contains_casefold(section_text, marker)]
    if not marker_hits:
        checks.append(_check("documentation_impact", "failed", "missing explicit no-doc-impact wording"))
        blockers.append("Documentation Impact section must explicitly say why no user-facing docs changed")
        return

    explanation = _markdown_plain_text(section_text)
    for marker in marker_hits:
        explanation = re.sub(re.escape(marker), "", explanation, flags=re.IGNORECASE)
    if len(explanation.strip(" :-\n\t")) < 8:
        checks.append(_check("documentation_impact", "failed", "missing no-doc-impact explanation"))
        blockers.append("Documentation Impact section must include a short no-doc-impact explanation")
        return

    checks.append(_check("documentation_impact", "passed", rationale[:300]))


def _check_planning_overclaim(policy: dict[str, Any], corpus: str, checks: list[dict[str, str]], blockers: list[str]) -> None:
    config = policy.get("planning_only", {})
    markers = [str(item) for item in _as_list(config.get("markers"))]
    planning_only = any(_contains_casefold(corpus, marker) for marker in markers)
    if not planning_only:
        checks.append(_check("planning_only_overclaim", "passed", "not planning-only"))
        return
    patterns = [str(item) for item in _as_list(config.get("forbidden_overclaim_patterns"))]
    hits = [pattern for pattern in patterns if re.search(pattern, corpus, flags=re.IGNORECASE)]
    if hits:
        checks.append(_check("planning_only_overclaim", "failed", ", ".join(hits)[:300]))
        blockers.append("planning-only packet appears to overclaim implementation behavior")
    else:
        checks.append(_check("planning_only_overclaim", "passed", "no forbidden overclaim"))


def _load_task(repo: Path, task: str | None, blockers: list[str]) -> tuple[dict[str, Any], str | None]:
    if not task:
        blockers.append("missing --task")
        return {}, None
    metadata = load_task_metadata(repo, task)
    blockers.extend(metadata.errors)
    if not metadata.exists and not metadata.errors:
        blockers.append(f"task metadata not found: {metadata.relative_path}")
    return metadata.payload, metadata.relative_path


TASK_ID_TOKEN = r"[A-Za-z0-9][A-Za-z0-9._-]*"
SEMANTIC_TASK_ID_TOKEN = r"[A-Za-z0-9]+(?:[._-][A-Za-z0-9]+)+"


def _known_semantic_task_ids(repo: Path) -> set[str]:
    """Collect task identities from task and project-planning metadata."""

    roots = (
        repo / ".speculoos" / "tasks",
        repo / ".speculoos" / "croquis",
        repo / ".speculoos" / "feuilletons",
        repo / ".speculoos" / "fresques",
    )
    identities: set[str] = set()
    for root in roots:
        if not root.is_dir() or root.is_symlink():
            continue
        for path in sorted(root.rglob("*.yaml")):
            if path.is_symlink() or not path.is_file():
                continue
            try:
                payload = yaml.safe_load(path.read_text(encoding="utf-8"))
            except (OSError, yaml.YAMLError):
                continue

            def visit(value: Any, *, root_mapping: bool = False) -> None:
                if isinstance(value, dict):
                    if root_mapping and isinstance(value.get("id"), str):
                        candidate = value["id"]
                        if re.fullmatch(TASK_ID_TOKEN, candidate):
                            identities.add(candidate)
                    for key, child in value.items():
                        if key == "task_id" and isinstance(child, str) and re.fullmatch(TASK_ID_TOKEN, child):
                            identities.add(child)
                        visit(child)
                elif isinstance(value, list):
                    for child in value:
                        visit(child)

            visit(payload, root_mapping=True)
    return identities


def _check_task_identity(
    *,
    repo: Path,
    task_id: str | None,
    task_payload: dict[str, Any],
    pr_body: str,
    commit_message: str,
    corpus: str,
    checks: list[dict[str, str]],
    blockers: list[str],
) -> None:
    recorded = task_payload.get("id")
    if task_id and recorded == task_id:
        checks.append(_check("task_metadata_identity", "passed", task_id))
    else:
        checks.append(_check("task_metadata_identity", "failed", str(recorded or "missing")))
        blockers.append("task metadata id does not match --task")

    if not task_id:
        return
    task_pattern = rf"(?<![a-z0-9_-]){re.escape(task_id)}(?![a-z0-9_-])"
    if not re.search(task_pattern, corpus, flags=re.IGNORECASE):
        checks.append(_check("task_reference_consistency", "failed", "task id not mentioned"))
        blockers.append("PR body or commit message must mention the task id")
        return
    pr_references = re.findall(r"\bpr-\d+[a-z0-9-]*\b", corpus, flags=re.IGNORECASE)
    explicit_references = re.findall(
        rf"(?i)\b(?:task(?:[-_ ]?id)?|semantic[-_ ]+task(?:[-_ ]+id)?)\s*(?::|=|\bis\b)?\s*`?({SEMANTIC_TASK_ID_TOKEN})`?",
        corpus,
    )
    known_references = [
        known_id
        for known_id in _known_semantic_task_ids(repo)
        if re.search(rf"(?<![a-z0-9_-]){re.escape(known_id)}(?![a-z0-9_-])", corpus, flags=re.IGNORECASE)
    ]
    mentioned = sorted(set(pr_references + explicit_references + known_references))
    mismatches = [item for item in mentioned if item.casefold() != task_id.casefold()]
    if mismatches:
        checks.append(_check("task_reference_consistency", "failed", ", ".join(mismatches)[:300]))
        blockers.append("PR body, commit message, or task metadata mentions a different task id")
    else:
        checks.append(_check("task_reference_consistency", "passed", "exact task id mentioned"))

    anchors = _scope_anchors(task_payload)
    if not anchors:
        checks.append(_check("task_scope_consistency", "skipped", "task has no title/scope anchors"))
        return

    missing_artifacts = [
        label
        for label, text in (("PR body", pr_body), ("commit message", commit_message))
        if not any(_artifact_matches_scope(text, anchor) for anchor in anchors)
    ]
    if missing_artifacts:
        checks.append(_check("task_scope_consistency", "failed", ", ".join(missing_artifacts)))
        blockers.append("PR body and commit message must reflect the task title or scope")
    else:
        checks.append(_check("task_scope_consistency", "passed", f"{len(anchors)} scope anchor(s)"))


def _check_scrub_patterns(policy: dict[str, Any], corpus: str, checks: list[dict[str, str]], blockers: list[str]) -> None:
    patterns = _as_list(policy.get("scrub_patterns"))
    hits: list[str] = []
    for item in patterns:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or item.get("regex") or "scrub_pattern")
        regex = str(item.get("regex") or "")
        if regex and re.search(regex, corpus, flags=re.IGNORECASE):
            hits.append(name)
    if hits:
        checks.append(_check("scrub_patterns", "failed", ", ".join(hits)[:300]))
        blockers.append("publish-check scrub pattern matched public artifacts")
    else:
        checks.append(_check("scrub_patterns", "passed", f"{len(patterns)} pattern(s)"))


def collect_publish_check(args: Namespace) -> dict[str, Any]:
    repo = _repo_path(args.repo)
    warnings: list[str] = []
    blockers: list[str] = []
    checks: list[dict[str, str]] = []
    delivery_facts: dict[str, str] = {}

    policy, policy_path = _load_policy(repo, args.policy, warnings, blockers)
    pr_body, pr_body_path = _read_required_text(repo, args.pr_body, "pr-body", blockers)
    commit_message, commit_message_path = _read_required_text(repo, args.commit_message, "commit-message", blockers)
    task_payload, task_path = _load_task(repo, args.task, blockers)

    corpus = "\n".join([pr_body, commit_message])
    changed_file_headings = [str(item) for item in _as_list(policy.get("changed_files", {}).get("headings"))]
    task_identity_corpus = "\n".join([
        _without_changed_files_section(pr_body, changed_file_headings),
        commit_message,
    ])

    if not blockers:
        _check_changed_files(
            repo=repo,
            policy=policy,
            pr_body=pr_body,
            base=args.base,
            checks=checks,
            warnings=warnings,
            blockers=blockers,
        )
        _check_release_flow(policy, corpus, checks, blockers)
        _check_publication_boundary(policy, pr_body, checks, blockers)
        _check_documentation_impact(
            repo=repo,
            policy=policy,
            pr_body=pr_body,
            base=args.base,
            task_payload=task_payload,
            checks=checks,
            blockers=blockers,
        )
        _check_planning_overclaim(policy, corpus, checks, blockers)
        _check_task_identity(
            repo=repo,
            task_id=args.task,
            task_payload=task_payload,
            pr_body=pr_body,
            commit_message=commit_message,
            corpus=task_identity_corpus,
            checks=checks,
            blockers=blockers,
        )
        delivery = collect_repo_delivery_policy(repo, task_payload, extra_text=corpus)
        blockers.extend(delivery["blockers"])
        warnings.extend(delivery["warnings"])
        checks.extend(delivery["checks"])
        delivery_facts.update(delivery["facts"])
        _check_scrub_patterns(policy, corpus, checks, blockers)

    return {
        "command": "publish-check",
        "repo": str(repo),
        "task": args.task,
        "status": "blocked" if blockers else "ok",
        "facts": {
            "base_branch": args.base,
            "policy": policy_path,
            "pr_body": pr_body_path,
            "commit_message": commit_message_path,
            "task_file": task_path,
            **delivery_facts,
        },
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks,
    }


def publish_check_command(args: Namespace) -> int:
    report = collect_publish_check(args)
    emit_report(report, args.json)
    return 1 if report["blockers"] else 0
