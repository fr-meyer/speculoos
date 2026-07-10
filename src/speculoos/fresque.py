"""No-write Fresque planning commands."""

from __future__ import annotations

from copy import deepcopy
from argparse import Namespace
from pathlib import Path, PurePosixPath
from typing import Any

import yaml

from .artifacts import validate_artifact
from .reporting import emit_report
from .status import collect_status


def _check(name: str, status: str, detail: str = "") -> dict[str, str]:
    return {"name": name, "status": status, "detail": detail}


def _text(value: object) -> str:
    return str(value).strip() if value is not None else ""


def _list(values: object) -> list[str]:
    if not isinstance(values, list):
        return []
    return [str(value).strip() for value in values if str(value).strip()]


def _listish(value: object) -> list[str]:
    if isinstance(value, list):
        return _list(value)
    text = _text(value)
    return [text] if text else []


def _items(value: object) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, dict)]


def _safe_slug(value: str) -> str:
    slug = "".join(char.lower() if char.isalnum() else "-" for char in value.strip())
    while "--" in slug:
        slug = slug.replace("--", "-")
    return slug.strip("-")


def _default_artifact_id(task: str, objective: str) -> str:
    if task:
        return task
    objective_slug = _safe_slug(objective)[:64].strip("-")
    return objective_slug or "fresque-draft"


def _default_artifact_path(artifact_id: str) -> str:
    return f".speculoos/fresques/{artifact_id}.yaml"


def _validate_relative_path(value: str, label: str, blockers: list[str]) -> None:
    if not value:
        blockers.append(f"{label} is required")
        return
    path = PurePosixPath(value)
    if path.is_absolute() or value == ".." or value.startswith("../") or "/../" in value:
        blockers.append(f"{label} must stay inside the repository")


def _artifact_file(repo: Path, file_value: str, task: str) -> Path | None:
    if file_value:
        path = Path(file_value)
        return path if path.is_absolute() else repo / path
    if task:
        return repo / _default_artifact_path(task)
    return None


def _read_fresque_artifact(args: Namespace) -> dict[str, Any]:
    status = collect_status(args.repo, args.base, args.repo_slug)
    repo = Path(status["repo"])
    facts = dict(status["facts"])
    warnings = list(status["warnings"])
    blockers = list(status["blockers"])
    checks: list[dict[str, str]] = list(status["checks"])
    task = _text(getattr(args, "task", None))
    path = _artifact_file(repo, _text(getattr(args, "artifact_file", None)), task)
    facts["artifact_file"] = str(path.relative_to(repo)) if path and path.is_relative_to(repo) else (str(path) if path else "missing")

    artifact: dict[str, Any] | None = None
    if path is None:
        blockers.append("fresque command needs --file or --task")
        checks.append(_check("fresque_artifact_file", "blocked", "missing"))
    elif not path.exists():
        blockers.append(f"missing Fresque artifact file: {path}")
        checks.append(_check("fresque_artifact_file", "blocked", str(path)))
    else:
        try:
            payload = yaml.safe_load(path.read_text(encoding="utf-8"))
        except OSError as exc:
            blockers.append(f"cannot read Fresque artifact file {path}: {exc}")
            checks.append(_check("fresque_artifact_file", "blocked", str(exc)))
        except yaml.YAMLError as exc:
            blockers.append(f"invalid Fresque artifact YAML: {exc}")
            checks.append(_check("fresque_artifact_yaml", "blocked", str(exc)))
        else:
            if not isinstance(payload, dict):
                blockers.append("Fresque artifact YAML must contain a mapping")
                checks.append(_check("fresque_artifact_mapping", "blocked", "not mapping"))
            else:
                artifact = payload
                checks.append(_check("fresque_artifact_file", "passed", str(path)))

    if artifact is not None:
        validation = validate_artifact(artifact, "fresque")
        warnings.extend(validation["warnings"])
        blockers.extend(validation["blockers"])
        checks.extend(validation["checks"])
        facts.update(validation["facts"])
        ready_state = artifact.get("ready_state")
        if isinstance(ready_state, dict):
            facts["fresque_ready_state"] = _text(ready_state.get("status")) or "missing"
            missing = ready_state.get("missing")
            facts["fresque_missing"] = str(len(missing)) if isinstance(missing, list) else "0"
        facts["fresque_questions"] = str(len(artifact.get("questions", []))) if isinstance(artifact.get("questions"), list) else "missing"

    return {
        "repo": repo,
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks,
        "task": task,
        "artifact": artifact,
    }


def _has_content(value: object) -> bool:
    if isinstance(value, list):
        return any(_text(item) for item in value)
    if isinstance(value, dict):
        return bool(value)
    return bool(_text(value))


READY_FIELDS = ("objective", "context", "acceptance_criteria", "allowed_paths", "validation")


def _readiness(artifact: dict[str, Any]) -> dict[str, Any]:
    missing = [field for field in READY_FIELDS if not _has_content(artifact.get(field))]
    answers = artifact.get("answers")
    answers = answers if isinstance(answers, dict) else {}
    for question in _items(artifact.get("questions")):
        if question.get("required_for_ready") is not True:
            continue
        question_id = _text(question.get("id"))
        if not question_id:
            continue
        answer = answers.get(question_id)
        if _text(question.get("status")) != "answered" or not isinstance(answer, dict):
            missing.append(f"question:{question_id}")
    if missing:
        return {"status": "blocked", "missing": missing}
    return {"status": "ready"}


def _question_for(field: str, reason: str, *, required_for_ready: bool = True) -> dict[str, Any]:
    return {
        "id": _safe_slug(field.replace("_", "-")),
        "field": field,
        "reason": reason,
        "required_for_ready": required_for_ready,
        "status": "open",
    }


def _critique(artifact: dict[str, Any]) -> dict[str, Any]:
    weak_points: list[dict[str, Any]] = []
    proposed_questions: list[dict[str, Any]] = []
    question_fields = {_text(item.get("field")) for item in _items(artifact.get("questions"))}
    readiness = _readiness(artifact)
    field_reasons = {
        "objective": "The broad objective is required before a Fresque can guide later work.",
        "context": "Context anchors keep future split tasks from drifting.",
        "acceptance_criteria": "Acceptance criteria define when future split tasks are complete.",
        "allowed_paths": "Allowed paths bound future implementation changes.",
        "validation": "Validation commands define the future verification contract.",
    }
    for field in readiness.get("missing", []):
        if not str(field).startswith("question:"):
            reason = field_reasons.get(str(field), f"{field} is required for readiness.")
            weak_points.append(
                {
                    "id": _safe_slug(f"missing-{field}"),
                    "field": field,
                    "severity": "blocker",
                    "reason": reason,
                    "required_for_ready": True,
                }
            )
            if field not in question_fields:
                proposed_questions.append(_question_for(str(field), reason, required_for_ready=True))

    answers = artifact.get("answers")
    answers = answers if isinstance(answers, dict) else {}
    for question in _items(artifact.get("questions")):
        if question.get("required_for_ready") is not True:
            continue
        question_id = _text(question.get("id"))
        if question_id and (_text(question.get("status")) != "answered" or not isinstance(answers.get(question_id), dict)):
            weak_points.append(
                {
                    "id": _safe_slug(f"unanswered-{question_id}"),
                    "field": _text(question.get("field")) or question_id,
                    "severity": "blocker",
                    "reason": _text(question.get("reason")) or "Required readiness question is unanswered.",
                    "question_id": question_id,
                    "required_for_ready": True,
                }
            )

    if not _has_content(artifact.get("risks")):
        weak_points.append(
            {
                "id": "missing-risks",
                "field": "risks",
                "severity": "warning",
                "reason": "No risk notes are recorded; future split tasks may miss known failure modes.",
                "required_for_ready": False,
            }
        )
        if "risks" not in question_fields:
            proposed_questions.append(
                _question_for(
                    "risks",
                    "Which risks or failure modes should future tasks preserve?",
                    required_for_ready=False,
                )
            )

    return {
        "status": "clear" if not weak_points else "needs_revision",
        "weak_points": weak_points,
        "proposed_questions": proposed_questions,
        "ready_state": readiness,
    }


def _extend_unique(target: list[Any], values: list[str]) -> None:
    existing = {_text(item) for item in target}
    for value in values:
        if value not in existing:
            target.append(value)
            existing.add(value)


def _parse_answer_arg(raw: str, blockers: list[str]) -> tuple[str, dict[str, Any]] | None:
    if "=" not in raw:
        blockers.append("fresque revise --answer must use question-id=summary")
        return None
    question_id, summary = raw.split("=", 1)
    question_id = _text(question_id)
    summary = _text(summary)
    if not _safe_slug(question_id):
        blockers.append("fresque revise --answer needs a non-empty question id")
        return None
    if not summary:
        blockers.append(f"fresque revise --answer for {question_id} needs a non-empty summary")
        return None
    return question_id, {"summary": summary}


def _load_answers(args: Namespace, repo: Path, blockers: list[str]) -> dict[str, dict[str, Any]]:
    answers: dict[str, dict[str, Any]] = {}
    for raw in _list(getattr(args, "answers", [])):
        parsed = _parse_answer_arg(raw, blockers)
        if parsed is not None:
            answers[parsed[0]] = parsed[1]

    for file_value in _list(getattr(args, "answer_files", [])):
        path = Path(file_value)
        path = path if path.is_absolute() else repo / path
        try:
            payload = yaml.safe_load(path.read_text(encoding="utf-8"))
        except OSError as exc:
            blockers.append(f"cannot read Fresque answer file {path}: {exc}")
            continue
        except yaml.YAMLError as exc:
            blockers.append(f"invalid Fresque answer YAML {path}: {exc}")
            continue
        if not isinstance(payload, dict):
            blockers.append("fresque revise --answer-file must contain a mapping")
            continue
        for question_id, value in payload.items():
            qid = _text(question_id)
            if not qid:
                blockers.append("fresque revise answer file contains an empty question id")
                continue
            if isinstance(value, dict):
                answers[qid] = dict(value)
            elif _text(value):
                answers[qid] = {"summary": _text(value)}
            else:
                blockers.append(f"fresque revise answer file value for {qid} must be non-empty")
    return answers


def _revise_artifact(artifact: dict[str, Any], args: Namespace, repo: Path, blockers: list[str]) -> dict[str, Any]:
    revised = deepcopy(artifact)
    if not isinstance(revised.get("answers"), dict):
        revised["answers"] = {}
    if not isinstance(revised.get("questions"), list):
        revised["questions"] = []

    question_ids = {_text(question.get("id")) for question in _items(revised.get("questions"))}
    for question_id, answer in _load_answers(args, repo, blockers).items():
        if question_id not in question_ids:
            blockers.append(f"fresque revise answer {question_id} does not match a declared question id")
            continue
        revised["answers"][question_id] = answer
        for question in _items(revised.get("questions")):
            if _text(question.get("id")) == question_id:
                question["status"] = "answered"

    for key, argument_name in (
        ("assumptions", "assumptions"),
        ("risks", "risks"),
        ("acceptance_criteria", "acceptance"),
        ("allowed_paths", "allowed_paths"),
        ("blocked_paths", "blocked_paths"),
        ("validation", "validations"),
        ("decisions", "decisions"),
    ):
        current = revised.get(key)
        if not isinstance(current, list):
            current = []
            revised[key] = current
        _extend_unique(current, _list(getattr(args, argument_name, [])))

    tasks = revised.get("tasks")
    if not isinstance(tasks, list):
        tasks = []
        revised["tasks"] = tasks
    for summary in _list(getattr(args, "candidate_tasks", [])):
        task_id = _safe_slug(summary)[:48].strip("-") or f"candidate-{len(tasks) + 1}"
        existing_ids = {_text(item.get("id")) for item in _items(tasks)}
        if task_id in existing_ids:
            task_id = f"{task_id}-{len(existing_ids) + 1}"
        tasks.append({"id": task_id, "summary": summary})

    revised["ready_state"] = _readiness(revised)
    revised["status"] = "ready" if revised["ready_state"]["status"] == "ready" else "draft"
    return revised


def _field_list(task: dict[str, Any], field: str, fallback: object) -> list[str]:
    if field in task:
        return _listish(task.get(field))
    return _listish(fallback)


def _combined_field_list(task: dict[str, Any], field: str, fallback: object) -> list[str]:
    values: list[str] = []
    _extend_unique(values, _listish(fallback))
    if field in task:
        _extend_unique(values, _listish(task.get(field)))
    return values


def _dependency_list(task: dict[str, Any]) -> list[str]:
    for field in ("depends_on", "dependencies", "after"):
        values = _listish(task.get(field))
        if values:
            return values
    return []


def _branch_prefix(value: object) -> str:
    text = _text(value) or "speculoos"
    parts = [_safe_slug(part) for part in text.strip("/").split("/")]
    parts = [part for part in parts if part]
    return "/".join(parts) or "speculoos"


def _unique_task_id(raw: str, fallback: str, used: set[str]) -> str:
    base = (_safe_slug(raw) or _safe_slug(fallback) or "candidate-task")[:64].strip("-") or "candidate-task"
    task_id = base
    suffix = 2
    while task_id in used:
        suffix_text = f"-{suffix}"
        task_id = f"{base[: 64 - len(suffix_text)]}{suffix_text}".strip("-")
        suffix += 1
    used.add(task_id)
    return task_id


def _task_payload(raw: object) -> dict[str, Any]:
    if isinstance(raw, dict):
        return dict(raw)
    text = _text(raw)
    return {"summary": text} if text else {}


def _build_split(artifact: dict[str, Any], args: Namespace, blockers: list[str]) -> dict[str, Any] | None:
    raw_tasks = artifact.get("tasks")
    tasks = raw_tasks if isinstance(raw_tasks, list) else []
    max_tasks = int(getattr(args, "max_tasks", 12) or 0)
    if max_tasks < 1:
        blockers.append("fresque split --max-tasks must be at least 1")
        return None
    if not tasks:
        blockers.append("fresque split needs at least one artifact.tasks candidate")
        return None
    if len(tasks) > max_tasks:
        blockers.append(f"fresque split has {len(tasks)} task(s), above --max-tasks {max_tasks}")
        return None

    artifact_id = _text(artifact.get("id")) or _text(artifact.get("task_id")) or "fresque"
    branch_prefix = _branch_prefix(getattr(args, "branch_prefix", None))
    base_branch = _text(getattr(args, "base", None)) or "dev"
    used: set[str] = set()
    candidates: list[dict[str, Any]] = []
    candidate_prs: list[dict[str, Any]] = []

    for index, raw_task in enumerate(tasks, start=1):
        task = _task_payload(raw_task)
        summary = _text(task.get("summary")) or _text(task.get("title"))
        if not summary:
            blockers.append(f"fresque split task {index} needs a summary or title")
            continue
        task_id = _unique_task_id(_text(task.get("id")), summary, used)
        title = _text(task.get("title")) or summary
        branch_tail = _safe_slug(f"{artifact_id}-{task_id}")[:96].strip("-") or task_id
        branch = f"{branch_prefix}/{branch_tail}"
        allowed_paths = _field_list(task, "allowed_paths", artifact.get("allowed_paths"))
        blocked_paths = _combined_field_list(task, "blocked_paths", artifact.get("blocked_paths"))
        validation = _field_list(task, "validation", artifact.get("validation"))
        acceptance = _field_list(task, "acceptance_criteria", artifact.get("acceptance_criteria"))
        candidate = {
            "order": index,
            "id": task_id,
            "title": title,
            "summary": summary,
            "status": "candidate",
            "base_branch": base_branch,
            "branch": branch,
            "depends_on": _dependency_list(task),
            "acceptance_criteria": acceptance,
            "allowed_paths": allowed_paths,
            "blocked_paths": blocked_paths,
            "validation": validation,
            "constraints": {
                "assumptions": _listish(artifact.get("assumptions")),
                "decisions": _listish(artifact.get("decisions")),
                "risks": _listish(artifact.get("risks")),
            },
            "source": {
                "fresque_id": artifact_id,
                "task_index": index,
            },
        }
        candidates.append(candidate)
        candidate_prs.append(
            {
                "task_id": task_id,
                "title": title,
                "base": base_branch,
                "head": branch,
                "depends_on": candidate["depends_on"],
            }
        )

    if blockers:
        return None
    return {
        "status": "ready",
        "source_fresque": artifact_id,
        "candidate_tasks": candidates,
        "candidate_prs": candidate_prs,
        "constraints": {
            "allowed_paths": _listish(artifact.get("allowed_paths")),
            "blocked_paths": _listish(artifact.get("blocked_paths")),
            "validation": _listish(artifact.get("validation")),
            "acceptance_criteria": _listish(artifact.get("acceptance_criteria")),
        },
    }


def build_fresque_draft(args: Namespace, repo: Path, blockers: list[str]) -> dict[str, Any]:
    objective = _text(getattr(args, "objective", None))
    task = _text(getattr(args, "task", None))
    artifact_id = _text(getattr(args, "artifact_id", None)) or _default_artifact_id(task, objective)
    artifact_path = _text(getattr(args, "artifact_path", None)) or _default_artifact_path(artifact_id)
    context = _list(getattr(args, "context", []))
    assumptions = _list(getattr(args, "assumptions", []))
    acceptance = _list(getattr(args, "acceptance", []))
    allowed_paths = _list(getattr(args, "allowed_paths", []))
    blocked_paths = _list(getattr(args, "blocked_paths", []))
    validations = _list(getattr(args, "validations", []))
    tasks = _list(getattr(args, "candidate_tasks", []))

    if not objective:
        blockers.append("fresque draft needs --objective")
    if not task:
        blockers.append("fresque draft needs --task")
    _validate_relative_path(artifact_path, "artifact_path", blockers)

    missing: list[str] = []
    if not context:
        missing.append("context")
    if not acceptance:
        missing.append("acceptance_criteria")
    if not allowed_paths:
        missing.append("allowed_paths")
    if not validations:
        missing.append("validation")

    question_fields = {
        "context": "What context files or prior decisions should constrain this objective?",
        "acceptance_criteria": "What concrete result proves this Fresque is ready to split?",
        "allowed_paths": "Which repo paths may future implementation tasks touch?",
        "validation": "Which validation commands must future tasks run?",
    }
    questions = [
        {
            "id": field.replace("_", "-"),
            "field": field,
            "reason": question_fields[field],
            "required_for_ready": True,
            "status": "open",
        }
        for field in missing
    ]

    artifact = {
        "schema_version": "0.1",
        "kind": "fresque",
        "id": artifact_id,
        "task_id": task or artifact_id,
        "status": "draft",
        "orchestration": {
            "workflow_owner": "speculoos",
            "conversation_owner": _text(getattr(args, "conversation_owner", None)) or "openclaw",
            "agent_adapter": _text(getattr(args, "agent_adapter", None)) or "codex",
            "model_profile": _text(getattr(args, "model_profile", None)) or "boussole/planning",
        },
        "objective": objective,
        "context": context,
        "assumptions": assumptions,
        "questions": questions,
        "answers": {},
        "decisions": [],
        "risks": _list(getattr(args, "risks", [])),
        "acceptance_criteria": acceptance,
        "allowed_paths": allowed_paths,
        "blocked_paths": blocked_paths,
        "validation": validations,
        "artifacts_to_create": [artifact_path],
        "tasks": [{"id": _safe_slug(task), "summary": item} for item in tasks] if tasks else [],
        "ready_state": {
            "status": "blocked" if missing else "not_evaluated",
            "missing": missing,
        },
    }
    return artifact


def collect_fresque_draft(args: Namespace) -> dict[str, Any]:
    status = collect_status(args.repo, args.base, args.repo_slug)
    repo = Path(status["repo"])
    facts = dict(status["facts"])
    warnings = list(status["warnings"])
    blockers = list(status["blockers"])
    checks: list[dict[str, str]] = list(status["checks"])

    artifact = build_fresque_draft(args, repo, blockers)
    validation = validate_artifact(artifact, "fresque")
    warnings.extend(validation["warnings"])
    blockers.extend(validation["blockers"])
    checks.extend(validation["checks"])
    facts.update(validation["facts"])
    facts["artifact_path"] = artifact["artifacts_to_create"][0]
    facts["fresque_ready_state"] = str(artifact.get("ready_state", {}).get("status", "missing"))
    facts["fresque_questions"] = str(len(artifact.get("questions", [])))

    report = {
        "command": "fresque draft",
        "repo": str(repo),
        "repo_slug": getattr(args, "repo_slug", None),
        "task": _text(getattr(args, "task", None)) or None,
        "status": "blocked" if blockers else "ok",
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks + [_check("no_write_boundary", "passed", "draft command emitted artifact only")],
        "planned_actions": [
            f"review proposed Fresque artifact for {artifact['id']}",
            f"commit {artifact['artifacts_to_create'][0]} only in a later explicit artifact-writing slice",
        ],
        "artifact": artifact,
        "artifact_yaml": yaml.safe_dump(artifact, sort_keys=False),
    }
    return report


def collect_fresque_status(args: Namespace) -> dict[str, Any]:
    loaded = _read_fresque_artifact(args)
    repo = loaded["repo"]
    facts = loaded["facts"]
    warnings = loaded["warnings"]
    blockers = loaded["blockers"]
    checks = loaded["checks"]
    task = loaded["task"]
    artifact = loaded["artifact"]

    return {
        "command": "fresque status",
        "repo": str(repo),
        "repo_slug": getattr(args, "repo_slug", None),
        "task": task or None,
        "status": "blocked" if blockers else "ok",
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks + [_check("read_only_boundary", "passed", "status command performed no writes")],
        "artifact": artifact,
    }


def collect_fresque_critique(args: Namespace) -> dict[str, Any]:
    loaded = _read_fresque_artifact(args)
    repo = loaded["repo"]
    facts = loaded["facts"]
    warnings = loaded["warnings"]
    blockers = loaded["blockers"]
    checks = loaded["checks"]
    artifact = loaded["artifact"]
    critique: dict[str, Any] | None = None
    if artifact is not None:
        critique = _critique(artifact)
        facts["fresque_weak_points"] = str(len(critique["weak_points"]))
        facts["fresque_proposed_questions"] = str(len(critique["proposed_questions"]))
        facts["pret_a_coder"] = critique["ready_state"]["status"]

    return {
        "command": "fresque critique",
        "repo": str(repo),
        "repo_slug": getattr(args, "repo_slug", None),
        "task": loaded["task"] or None,
        "status": "blocked" if blockers else "ok",
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks + [_check("read_only_boundary", "passed", "critique command performed no writes")],
        "planned_actions": [
            "answer required weak-point questions with fresque revise",
            "run fresque ready before using fresque split",
        ],
        "artifact": artifact,
        "critique": critique,
    }


def collect_fresque_revise(args: Namespace) -> dict[str, Any]:
    loaded = _read_fresque_artifact(args)
    repo = loaded["repo"]
    facts = loaded["facts"]
    warnings = loaded["warnings"]
    blockers = loaded["blockers"]
    checks = loaded["checks"]
    artifact = loaded["artifact"]
    revised: dict[str, Any] | None = None
    artifact_yaml: str | None = None
    if artifact is not None and not blockers:
        revised = _revise_artifact(artifact, args, repo, blockers)
        validation = validate_artifact(revised, "fresque")
        warnings.extend(validation["warnings"])
        blockers.extend(validation["blockers"])
        checks.extend(validation["checks"])
        facts.update({f"revised_{key}": value for key, value in validation["facts"].items()})
        facts["fresque_revised_ready_state"] = revised["ready_state"]["status"]
        facts["fresque_revised_missing"] = str(len(revised["ready_state"].get("missing", [])))
        artifact_yaml = yaml.safe_dump(revised, sort_keys=False)

    return {
        "command": "fresque revise",
        "repo": str(repo),
        "repo_slug": getattr(args, "repo_slug", None),
        "task": loaded["task"] or None,
        "status": "blocked" if blockers else "ok",
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks + [_check("no_write_boundary", "passed", "revise command emitted artifact only")],
        "planned_actions": [
            "review revised artifact_yaml",
            "commit the revised Fresque artifact only in a later explicit artifact-writing slice",
        ],
        "artifact": revised,
        "artifact_yaml": artifact_yaml,
    }


def collect_fresque_ready(args: Namespace) -> dict[str, Any]:
    loaded = _read_fresque_artifact(args)
    repo = loaded["repo"]
    facts = loaded["facts"]
    warnings = loaded["warnings"]
    blockers = loaded["blockers"]
    checks = loaded["checks"]
    artifact = loaded["artifact"]
    pret_a_coder: dict[str, Any] | None = None
    if artifact is not None:
        readiness = _readiness(artifact)
        missing = readiness.get("missing", [])
        pret_a_coder = {
            "status": readiness["status"],
            "ready": readiness["status"] == "ready",
            "blockers": missing,
            "ready_state": readiness,
        }
        facts["pret_a_coder"] = readiness["status"]
        facts["pret_a_coder_blockers"] = str(len(missing))
        for item in missing:
            blockers.append(f"fresque ready missing {item}")
        checks.append(_check("pret_a_coder", "passed" if not missing else "blocked", readiness["status"]))

    return {
        "command": "fresque ready",
        "repo": str(repo),
        "repo_slug": getattr(args, "repo_slug", None),
        "task": loaded["task"] or None,
        "status": "ready" if not blockers and pret_a_coder and pret_a_coder["ready"] else "blocked",
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks + [_check("read_only_boundary", "passed", "ready command performed no writes")],
        "planned_actions": [
            "use fresque split only after pret_a_coder is ready",
        ],
        "artifact": artifact,
        "pret_a_coder": pret_a_coder,
    }


def collect_fresque_split(args: Namespace) -> dict[str, Any]:
    loaded = _read_fresque_artifact(args)
    repo = loaded["repo"]
    facts = loaded["facts"]
    warnings = loaded["warnings"]
    blockers = loaded["blockers"]
    checks = loaded["checks"]
    artifact = loaded["artifact"]
    split: dict[str, Any] | None = None
    if artifact is not None:
        stored_ready_state = artifact.get("ready_state")
        stored_ready_status = _text(stored_ready_state.get("status")) if isinstance(stored_ready_state, dict) else ""
        readiness = _readiness(artifact)
        facts["pret_a_coder"] = readiness["status"]
        facts["fresque_explicit_ready_state"] = stored_ready_status or "missing"
        if stored_ready_status != "ready":
            blockers.append("fresque split needs explicit ready_state.status=ready")
            checks.append(_check("fresque_explicit_ready_state", "blocked", stored_ready_status or "missing"))
        else:
            checks.append(_check("fresque_explicit_ready_state", "passed", "ready"))
        for item in readiness.get("missing", []):
            blockers.append(f"fresque split missing {item}")
        checks.append(_check("pret_a_coder", "passed" if readiness["status"] == "ready" else "blocked", readiness["status"]))
        if not blockers:
            split = _build_split(artifact, args, blockers)
        raw_tasks = artifact.get("tasks")
        task_count = len(raw_tasks) if isinstance(raw_tasks, list) else 0
        facts["fresque_split_tasks"] = str(len(split["candidate_tasks"]) if split else task_count)
        checks.append(_check("fresque_split_task_count", "passed" if split else "blocked", str(task_count)))

    return {
        "command": "fresque split",
        "repo": str(repo),
        "repo_slug": getattr(args, "repo_slug", None),
        "task": loaded["task"] or None,
        "status": "ready" if split and not blockers else "blocked",
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks + [_check("read_only_boundary", "passed", "split command performed no writes")],
        "planned_actions": [
            "review candidate_tasks and candidate_prs",
            "start each accepted candidate as a normal PR to dev",
            "preserve carried constraints in future task metadata",
        ],
        "artifact": artifact,
        "split": split,
    }


def fresque_command(args: Namespace) -> int:
    action = getattr(args, "fresque_command", None)
    if action == "draft":
        report = collect_fresque_draft(args)
    elif action == "critique":
        report = collect_fresque_critique(args)
    elif action == "revise":
        report = collect_fresque_revise(args)
    elif action == "ready":
        report = collect_fresque_ready(args)
    elif action == "split":
        report = collect_fresque_split(args)
    elif action == "status":
        report = collect_fresque_status(args)
    else:
        report = {
            "command": "fresque",
            "repo": str(Path(getattr(args, "repo", ".")).resolve()),
            "status": "blocked",
            "facts": {},
            "warnings": [],
            "blockers": ["fresque command needs a subcommand such as draft, critique, revise, ready, split, or status"],
            "checks": [_check("fresque_subcommand", "blocked", "missing")],
        }
    emit_report(report, bool(getattr(args, "json", False)))
    return 1 if report["blockers"] else 0
