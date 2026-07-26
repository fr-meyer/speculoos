"""Fail-closed validation for the canonical Fresque/Feuilleton plan bundle."""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
from pathlib import Path
from typing import Any

import yaml

from .artifacts import validate_artifact
from .reporting import emit_report

_SHA_RE = re.compile(r"^[0-9a-fA-F]{40,64}$")
_PRIVATE_RE = re.compile(
    r"(?:/home/|/Users/|[A-Za-z]:\\|(?i:BEGIN .*PRIVATE KEY)|(?i:\b(?:api[_-]?key|access[_-]?token|password|secret)\s*[:=])|\bgh[pousr]_)",
)
_PRIVATE_KEY_RE = re.compile(
    r"^(?:api[_-]?key|access[_-]?token|password|secret)$",
    re.IGNORECASE,
)

DEFAULT_FRESQUE = ".speculoos/fresques/speculoos-autonomous-project-loop.yaml"
DEFAULT_FEUILLETON = ".speculoos/feuilletons/speculoos-autonomous-project-loop.yaml"
DEFAULT_CROQUIS = ".speculoos/croquis/autonomy-parallel-plan-v2.yaml"
DEFAULT_TASK = ".speculoos/tasks/autonomy-parallel-plan-v2.yaml"
DEFAULT_MANIFEST = ".speculoos/manifest.yaml"
DEFAULT_SURFACE = ".speculoos/surfaces/github.yaml"

_PHASE_TASKS = {
    "publish": "feature-publication-bridge-v1",
    "review": "exact-head-review-reconcile-v1",
    "reprise": "reprise-execute-v1",
    "integration": "integration-closeout-advance-v1",
}


def _check(name: str, status: str, detail: str = "") -> dict[str, str]:
    return {"name": name, "status": status, "detail": detail}


def _text(value: object) -> str:
    return str(value).strip() if value is not None else ""


def _list(value: object) -> list[str]:
    return [str(item).strip() for item in value if str(item).strip()] if isinstance(value, list) else []


def _norm(value: object) -> object:
    if isinstance(value, list):
        return [_norm(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _norm(item) for key, item in value.items()}
    return _text(value) if isinstance(value, str) else value


def _load(content: bytes, label: str, blockers: list[str], checks: list[dict[str, str]]) -> dict[str, Any] | None:
    try:
        payload = yaml.safe_load(content.decode("utf-8"))
    except (UnicodeError, yaml.YAMLError) as exc:
        blockers.append(f"cannot read {label}: {exc}")
        checks.append(_check(label, "blocked", str(exc)))
        return None
    if not isinstance(payload, dict):
        blockers.append(f"{label} must be a YAML mapping")
        checks.append(_check(label, "blocked", "not a mapping"))
        return None
    checks.append(_check(label, "passed", "verified artifact snapshot"))
    return payload


def _git(repo: Path, *args: str) -> str | None:
    try:
        result = subprocess.run(
            ["git", "-C", str(repo), *args],
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
    except OSError:
        return None
    return result.stdout.strip() if result.returncode == 0 else None


def _git_hash_bytes(repo: Path, content: bytes) -> str | None:
    try:
        result = subprocess.run(
            ["git", "-C", str(repo), "hash-object", "--stdin"],
            check=False,
            input=content,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
    except OSError:
        return None
    if result.returncode != 0:
        return None
    return result.stdout.decode("ascii", "replace").strip()


def _read_verified_artifact(
    repo: Path,
    expected_head: str,
    path: Path,
    label: str,
) -> tuple[bytes | None, str | None]:
    """Read one immutable snapshot and bind that same snapshot to expected HEAD."""
    try:
        resolved_repo = repo.resolve()
        resolved_path = path.resolve(strict=False)
        lexical_path = path.absolute()
        relative_path = resolved_path.relative_to(resolved_repo)
    except (OSError, ValueError):
        return None, f"{label} path must stay inside the repository"
    if lexical_path != resolved_path or path.is_symlink():
        return None, f"{label} path must not be a symlink or path traversal"
    if not path.is_file():
        return None, f"{label} path is not a regular file"
    relative = relative_path.as_posix()
    expected_blob = _git(repo, "rev-parse", f"{expected_head}:{relative}")
    expected_type = _git(repo, "cat-file", "-t", expected_blob or "")
    if not expected_blob or expected_type != "blob":
        return None, f"{label} path is not a tracked blob in expected HEAD"
    try:
        content = path.read_bytes()
    except OSError as exc:
        return None, f"cannot read {label}: {exc}"
    actual_blob = _git_hash_bytes(repo, content)
    if not actual_blob or actual_blob != expected_blob:
        return None, f"{label} path content does not match expected HEAD"
    return content, None


def _sha256(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _fact_sha256(content: bytes, label: str, blockers: list[str], checks: list[dict[str, str]]) -> str:
    try:
        return _sha256(content)
    except (OSError, TypeError, ValueError) as exc:
        detail = f"cannot hash {label}: {exc}"
        blockers.append(detail)
        checks.append(_check(f"{label}_sha256", "blocked", str(exc)))
        return "unavailable"


def _scan_private(value: object, path: str = "root") -> list[str]:
    hits: list[str] = []
    if isinstance(value, dict):
        for key, item in value.items():
            key_text = str(key)
            key_path = f"{path}.{key_text}"
            if _PRIVATE_KEY_RE.fullmatch(key_text) or _PRIVATE_RE.search(key_text):
                hits.append(key_path)
            hits.extend(_scan_private(item, f"{path}.{key}"))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            hits.extend(_scan_private(item, f"{path}[{index}]"))
    elif isinstance(value, str) and _PRIVATE_RE.search(value):
        hits.append(path)
    return hits


def _task_maps(
    fresque: dict[str, Any],
    feuilleton: dict[str, Any],
    blockers: list[str],
    checks: list[dict[str, str]],
) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]], dict[str, str]]:
    raw_fresque_items = fresque.get("tasks", [])
    raw_episode_items = feuilleton.get("episodes", [])
    if not isinstance(raw_fresque_items, list):
        blockers.append("canonical Fresque tasks must be a list")
        checks.append(_check("fresque_tasks_shape", "blocked", type(raw_fresque_items).__name__))
        raw_fresque_items = []
    if not isinstance(raw_episode_items, list):
        blockers.append("canonical Feuilleton episodes must be a list")
        checks.append(_check("feuilleton_episodes_shape", "blocked", type(raw_episode_items).__name__))
        raw_episode_items = []
    fresque_items = [item for item in raw_fresque_items if isinstance(item, dict)]
    episode_items = [item for item in raw_episode_items if isinstance(item, dict)]
    fresque = {_text(item.get("id")): item for item in fresque_items if _text(item.get("id"))}
    episodes = {_text(item.get("task_id")): item for item in episode_items if _text(item.get("task_id"))}
    if len(fresque) != len(fresque_items):
        blockers.append("canonical Fresque task ids must be unique and non-empty")
    if len(episodes) != len(episode_items):
        blockers.append("canonical Feuilleton task_id values must be unique and non-empty")
    episode_ids = [_text(item.get("id")) for item in episode_items]
    episode_ids_valid = bool(episode_ids) and all(episode_ids) and len(set(episode_ids)) == len(episode_ids)
    if not episode_ids_valid:
        blockers.append("canonical Feuilleton episode ids must be unique and non-empty")
        checks.append(_check("feuilleton_episode_ids", "blocked", "unique non-empty ids required"))
    else:
        checks.append(_check("feuilleton_episode_ids", "passed", str(len(episode_ids))))
    if set(fresque) != set(episodes):
        blockers.append("Fresque and Feuilleton task identity sets diverge")
        checks.append(_check("contract_identity_parity", "blocked", f"fresque={len(fresque)} feuilleton={len(episodes)}"))
    else:
        checks.append(_check("contract_identity_parity", "passed", str(len(fresque))))
    episode_id_to_task = {
        _text(item.get("id")): task_id
        for task_id, item in episodes.items()
    } if episode_ids_valid and len(episodes) == len(episode_items) else {}
    return fresque, episodes, episode_id_to_task


def _dependency_map(items: dict[str, dict[str, Any]], *, episode_ids: dict[str, str] | None = None) -> dict[str, set[str]]:
    result: dict[str, set[str]] = {}
    for task_id, item in items.items():
        raw = item.get("depends_on") if episode_ids is None else item.get("dependencies")
        values = _list(raw)
        if episode_ids is not None:
            values = [episode_ids.get(value, f"<unknown:{value}>") for value in values]
        result[task_id] = set(values)
    return result


def _check_contract_fields(fresque: dict[str, dict[str, Any]], feuilleton: dict[str, dict[str, Any]], blockers: list[str], checks: list[dict[str, str]]) -> None:
    for task_id in sorted(set(fresque) & set(feuilleton)):
        left, right = fresque[task_id], feuilleton[task_id]
        for field in ("acceptance_criteria", "allowed_paths", "validation"):
            if _norm(left.get(field)) != _norm(right.get(field)):
                blockers.append(f"contract field diverges for {task_id}: {field}")
    if any("contract field diverges" in item for item in blockers):
        checks.append(_check("contract_field_parity", "blocked", "acceptance/paths/validation"))
    else:
        checks.append(_check("contract_field_parity", "passed", "acceptance/paths/validation"))


def _contract_digest(item: dict[str, Any], dependencies: set[str]) -> str:
    payload = {
        "acceptance_criteria": item.get("acceptance_criteria"),
        "allowed_paths": item.get("allowed_paths"),
        "dependencies": sorted(dependencies),
        "validation": item.get("validation"),
    }
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _check_contract_digests(
    fresque: dict[str, dict[str, Any]],
    feuilleton: dict[str, dict[str, Any]],
    fresque_deps: dict[str, set[str]],
    feuilleton_deps: dict[str, set[str]],
    blockers: list[str],
    checks: list[dict[str, str]],
) -> None:
    mismatches = [
        task_id
        for task_id in sorted(set(fresque) & set(feuilleton))
        if _contract_digest(fresque[task_id], fresque_deps.get(task_id, set()))
        != _contract_digest(feuilleton[task_id], feuilleton_deps.get(task_id, set()))
    ]
    if mismatches:
        blockers.append("canonical contract digests diverge: " + ", ".join(mismatches))
        checks.append(_check("contract_digest_parity", "blocked", str(len(mismatches))))
    else:
        checks.append(_check("contract_digest_parity", "passed", str(len(fresque))))


def _check_order(items: dict[str, dict[str, Any]], deps: dict[str, set[str]], label: str, blockers: list[str], checks: list[dict[str, str]]) -> None:
    ordered = list(items)
    positions = {task_id: index for index, task_id in enumerate(ordered)}
    for task_id, dependencies in deps.items():
        unknown = sorted(dependency for dependency in dependencies if dependency not in items)
        if unknown:
            blockers.append(f"{label} dependency references unknown task {task_id}: {', '.join(unknown)}")
        for dependency in dependencies:
            if dependency in positions and positions[dependency] >= positions[task_id]:
                blockers.append(f"{label} dependency is not topologically earlier: {dependency} -> {task_id}")
    if not any(f"{label} dependency" in item for item in blockers):
        checks.append(_check(f"{label}_topological_order", "passed", str(len(items))))
    else:
        checks.append(_check(f"{label}_topological_order", "blocked", "dependency order"))


def _check_phase_order(deps: dict[str, set[str]], blockers: list[str], checks: list[dict[str, str]]) -> None:
    publish = _PHASE_TASKS["publish"]
    review = _PHASE_TASKS["review"]
    reprise = _PHASE_TASKS["reprise"]
    integration = _PHASE_TASKS["integration"]
    requirements = {
        review: {publish},
        reprise: {publish, review},
        integration: {publish, review, reprise},
    }
    for task_id, required in requirements.items():
        missing = sorted(required - deps.get(task_id, set()))
        if missing:
            blockers.append(f"lifecycle ordering missing prerequisite for {task_id}: {', '.join(missing)}")
    if any("lifecycle ordering" in item for item in blockers):
        checks.append(_check("lifecycle_order", "blocked", "publish -> review -> reprise -> integration"))
    else:
        checks.append(_check("lifecycle_order", "passed", "publish -> review -> reprise -> integration"))


def _metadata_heads(payloads: list[tuple[str, dict[str, Any]]]) -> list[tuple[str, str]]:
    values: list[tuple[str, str]] = []
    for label, payload in payloads:
        github = payload.get("github")
        surfaces = payload.get("surfaces")
        github_pull_request = surfaces.get("github_pull_request") if isinstance(surfaces, dict) else None
        candidates = [
            (f"{label}.head_sha", payload.get("head_sha")),
            (f"{label}.github.head_sha", github.get("head_sha") if isinstance(github, dict) else None),
            (f"{label}.surfaces.github_pull_request.head_sha", github_pull_request.get("head_sha") if isinstance(github_pull_request, dict) else None),
        ]
        for path, value in candidates:
            text = _text(value)
            if text:
                values.append((path, text.lower()))
    return values


def _repo_relative_path(repo: Path, path: Path) -> str:
    try:
        return path.resolve(strict=False).relative_to(repo).as_posix()
    except (OSError, ValueError):
        return path.as_posix()


def validate_canonical_plan(
    repo: Path,
    *,
    fresque_file: str = DEFAULT_FRESQUE,
    feuilleton_file: str = DEFAULT_FEUILLETON,
    croquis_file: str = DEFAULT_CROQUIS,
    task_file: str = DEFAULT_TASK,
    manifest_file: str = DEFAULT_MANIFEST,
    surface_file: str = DEFAULT_SURFACE,
    expected_head: str | None = None,
) -> dict[str, Any]:
    repo = Path(repo).resolve()
    blockers: list[str] = []
    warnings: list[str] = []
    checks: list[dict[str, str]] = []
    paths = {"fresque": repo / fresque_file, "feuilleton": repo / feuilleton_file, "croquis": repo / croquis_file, "task": repo / task_file, "manifest": repo / manifest_file, "surface": repo / surface_file}
    actual_head = _git(repo, "rev-parse", "HEAD")
    if not expected_head or not _SHA_RE.fullmatch(expected_head):
        blockers.append("canonical validation needs a full --expected-head SHA")
    elif actual_head != expected_head.lower():
        blockers.append(f"checked-out HEAD does not match --expected-head: {actual_head or 'unknown'}")
    checks.append(_check("git_head_provenance", "passed" if actual_head and actual_head == (expected_head or '').lower() else "blocked", actual_head or "unknown"))

    safe_snapshots: dict[str, bytes] = {}
    if expected_head and _SHA_RE.fullmatch(expected_head):
        for label, path in paths.items():
            content, blocker = _read_verified_artifact(repo, expected_head.lower(), path, label)
            if blocker:
                blockers.append(blocker)
                checks.append(_check(f"{label}_provenance", "blocked", blocker))
            else:
                assert content is not None
                safe_snapshots[label] = content
                checks.append(_check(f"{label}_provenance", "passed", "verified artifact snapshot"))
    loaded = {
        label: _load(safe_snapshots[label], label, blockers, checks) if label in safe_snapshots else None
        for label in paths
    }
    fresque, feuilleton = loaded["fresque"], loaded["feuilleton"]

    if fresque and feuilleton:
        if _text(fresque.get("id")) != _text(feuilleton.get("id")):
            blockers.append("Fresque and Feuilleton project ids diverge")
        fresque_tasks, feuilleton_tasks, episode_id_to_task = _task_maps(fresque, feuilleton, blockers, checks)
        fresque_deps = _dependency_map(fresque_tasks)
        feuilleton_deps = _dependency_map(feuilleton_tasks, episode_ids=episode_id_to_task)
        if fresque_deps != feuilleton_deps:
            blockers.append("Fresque and Feuilleton dependency edges diverge")
            checks.append(_check("dependency_parity", "blocked", "task-id normalized"))
        else:
            checks.append(_check("dependency_parity", "passed", str(len(fresque_deps))))
        _check_contract_fields(fresque_tasks, feuilleton_tasks, blockers, checks)
        _check_contract_digests(
            fresque_tasks,
            feuilleton_tasks,
            fresque_deps,
            feuilleton_deps,
            blockers,
            checks,
        )
        _check_order(fresque_tasks, fresque_deps, "fresque", blockers, checks)
        _check_order(feuilleton_tasks, feuilleton_deps, "feuilleton", blockers, checks)
        _check_phase_order(fresque_deps, blockers, checks)
        for path, payload, kind in ((paths["fresque"], fresque, "fresque"), (paths["feuilleton"], feuilleton, "feuilleton")):
            validation = validate_artifact(payload, kind)
            blockers.extend(validation["blockers"])
            warnings.extend(validation["warnings"])
            checks.extend(validation["checks"])

    if loaded["croquis"] and fresque and _text(loaded["croquis"].get("task_id")) != _text((loaded["manifest"] or {}).get("canonical_task")):
        blockers.append("Croquis task_id and manifest canonical_task diverge")
    if loaded["task"] and loaded["manifest"]:
        canonical_task = _text(loaded["manifest"].get("canonical_task"))
        if _text(loaded["task"].get("id")) != canonical_task:
            blockers.append("canonical task metadata id does not match manifest canonical_task")
        write_paths = set(_list(loaded["task"].get("write_paths")))
        expected_write_paths = {
            _repo_relative_path(repo, paths["fresque"]),
            _repo_relative_path(repo, paths["feuilleton"]),
        }
        missing_write_paths = expected_write_paths - write_paths
        if missing_write_paths:
            blockers.append(
                "canonical task metadata must declare both source artifact paths: "
                + ", ".join(sorted(missing_write_paths))
            )

    head_values = _metadata_heads([("manifest", loaded["manifest"] or {}), ("task", loaded["task"] or {}), ("surface", loaded["surface"] or {})])
    metadata_blockers: list[str] = []
    exact_external_head = bool(expected_head and _SHA_RE.fullmatch(expected_head) and actual_head == expected_head.lower())
    metadata_detail = str(len(head_values))
    if not head_values and exact_external_head:
        metadata_detail = "external --expected-head authority; no embedded head_sha"
    elif not head_values:
        metadata_blockers.append("publication metadata must provide a head SHA or a valid exact --expected-head")
    invalid_head_values = [(path, value) for path, value in head_values if not _SHA_RE.fullmatch(value)]
    if invalid_head_values:
        metadata_blockers.append("publication metadata contains invalid head_sha values: " + ", ".join(path for path, _ in invalid_head_values))
    manifest_surfaces = (loaded["manifest"] or {}).get("surfaces") if loaded["manifest"] else None
    if "surfaces" in (loaded["manifest"] or {}) and not isinstance(manifest_surfaces, dict):
        metadata_blockers.append("manifest.surfaces must be a mapping")
    elif isinstance(manifest_surfaces, dict) and "github_pull_request" in manifest_surfaces and not isinstance(manifest_surfaces["github_pull_request"], dict):
        metadata_blockers.append("manifest.surfaces.github_pull_request must be a mapping")
    if len({value for _, value in head_values}) > 1:
        metadata_blockers.append("publication metadata contains conflicting head_sha values")
    if actual_head and any(value != actual_head.lower() for _, value in head_values):
        metadata_blockers.append("publication metadata head_sha is stale relative to checked-out HEAD")
    blockers.extend(metadata_blockers)
    checks.append(_check("publication_metadata_consistency", "blocked" if metadata_blockers else "passed", metadata_detail))

    private_hits: list[str] = []
    for label, payload in loaded.items():
        if payload:
            private_hits.extend(f"{label}:{hit}" for hit in _scan_private(payload))
        if label in safe_snapshots:
            private_hits.extend(f"{label}:raw" for _ in _PRIVATE_RE.finditer(safe_snapshots[label].decode("utf-8", "replace")))
    if private_hits:
        blockers.append("canonical artifacts contain private-path or secret-like values: " + ", ".join(private_hits[:8]))
        checks.append(_check("public_data_scan", "blocked", str(len(private_hits))))
    else:
        checks.append(_check("public_data_scan", "passed", "no private-path or secret-like values"))

    facts = {
        "expected_head": expected_head or "missing",
        "actual_head": actual_head or "unknown",
        "publication_heads": head_values,
        "fresque_sha256": "unavailable",
        "feuilleton_sha256": "unavailable",
    }
    for label in ("fresque", "feuilleton"):
        if label in safe_snapshots:
            facts[f"{label}_sha256"] = _fact_sha256(safe_snapshots[label], label, blockers, checks)

    return {
        "command": "canonical validate",
        "repo": str(repo),
        "status": "blocked" if blockers else "ok",
        "facts": facts,
        "warnings": warnings,
        "blockers": sorted(dict.fromkeys(blockers)),
        "checks": checks,
    }


def canonical_command(args: Any) -> int:
    report = validate_canonical_plan(
        Path(getattr(args, "repo", ".")),
        fresque_file=getattr(args, "fresque_file", None) or DEFAULT_FRESQUE,
        feuilleton_file=getattr(args, "feuilleton_file", None) or DEFAULT_FEUILLETON,
        croquis_file=getattr(args, "croquis_file", None) or DEFAULT_CROQUIS,
        task_file=getattr(args, "task_file", None) or DEFAULT_TASK,
        manifest_file=getattr(args, "manifest_file", None) or DEFAULT_MANIFEST,
        surface_file=getattr(args, "surface_file", None) or DEFAULT_SURFACE,
        expected_head=getattr(args, "expected_head", None),
    )
    emit_report(report, bool(getattr(args, "json", False)))
    return 1 if report["blockers"] else 0
