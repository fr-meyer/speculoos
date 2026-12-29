"""Opt-in local execution of an initialized project, isolated from external delivery.

Only trusted, operator-selected commands are supported. No sandbox is implied.
Every batch is reserved in the original private journal before any worker starts.
An interrupted batch is never retried from an expired lease or a terminal label.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from copy import deepcopy
from dataclasses import asdict
from pathlib import Path
from typing import Any

from .artifacts import ID_RE
from .git_safety import reject_context_overrides
from .lane_execution import (
    LaneError, _add_worktree, _command, _git, _in_scope, _location, _run,
    execute_lane, lane_failure, valid_lane_failure,
)
from .parallel_reservation_journal import _project_context
from .parallel_reservations import ReservationEvent, ReservationPolicy, replay_reservation_events
from .policy_envelope import (
    ActionIntent, PolicyUsage, VerifiedActionScope, VerifiedApproval,
    authorize_action, materialize_policy,
)
from .ritournelle import _load_project_envelope, _serialize_json, _transactional_replace_journal
from .ritournelle_scheduler import SchedulerPolicy, select_ready_frontier
from .task_metadata import canonical_payload_sha256 as digest

_NEXT = {
    "ready": "Inspect the next frontier and confirm its execution plan.",
    "running": "Inspect active workers. Preserve all leases if the owner is lost.",
    "paused": "Resume after checking the recorded frontier.",
    "cancelled": "Inspect retained worktrees and resolve ownership before starting a new project.",
    "kill_switch": "Inspect retained evidence and active processes with their owner.",
    "uncertain": "Reconcile the original owner and receipts. Do not redispatch.",
    "validation_failed": "Inspect the isolated integration candidate and validation commands.",
    "budget": "Review the remaining queue and approved limits.",
    "gated": "Resolve the blocking dependency, manual gate or resource limit.",
    "validated": "Inspect uncommitted worktrees. Auto-commit was disabled.",
    "review_required": "Review the integrated candidate at its exact head. Delivery remains separate.",
}


def _load(repo, project):
    blockers = []
    loaded = _load_project_envelope(repo, project, blockers)
    if not loaded or blockers:
        raise ValueError("initialized project required")
    envelope, raw = loaded
    journal = envelope["journal"]
    if "parallel_reservations" in journal:
        raise ValueError("another adapter owns reservations")
    state = journal.get("local_execution")
    if state is not None and (
        not isinstance(state, dict) or state.get("schema") != 1
        or state.get("seal") != digest({k: v for k, v in state.items() if k != "seal"})
        or state.get("phase") not in _NEXT
    ):
        raise ValueError("local execution journal mismatch")
    if state and "lane_failures" in state:
        failures = state["lane_failures"]
        if (not isinstance(failures, dict) or state["phase"] != "uncertain"
                or not isinstance(state.get("active"), dict) or not failures.keys() <= state["active"].keys()
                or any(not ID_RE.fullmatch(key) or not valid_lane_failure(value)
                       for key, value in failures.items())):
            raise ValueError("invalid local lane diagnostics")
    return envelope, raw, state


def _save(repo, project, envelope, raw, state, event):
    state["history"].append({"sequence": len(state["history"]) + 1, "event": event,
                             "phase": state["phase"], "candidate": state["candidate"]})
    state.pop("seal", None)
    state["seal"] = digest(state)
    envelope["journal"]["local_execution"] = state
    content = _serialize_json(envelope)
    written, blockers = _transactional_replace_journal(repo, project, raw, content)
    if not written or blockers:
        raise ValueError("journal changed or unavailable, re-read before proceeding")
    return content


def _report(project, state, *, wrote=False, confirmation=None, selected=(), started=(), failures=None):
    phase = state["phase"] if state else "ready"
    status = "planned" if confirmation else (
        "ok" if phase in {"ready", "review_required", "validated"} else "blocked"
    )
    return {
        "command": "ritournelle run", "project_id": project,
        "status": status, "stop_reason": phase, "next_action": _NEXT[phase],
        "writes": wrote, "started_task_ids": sorted(started),
        "active_task_ids": sorted(state["active"]) if state else [],
        "lane_failures": failures or (state.get("lane_failures", {}) if state else {}),
        "selected_task_ids": list(selected), "confirmation": confirmation,
        "integrated_task_ids": sorted(state["integrated"]) if state else [],
        "candidate_sha": state["candidate"] if state else None,
        "batches": state["batches"] if state else [],
        "history": state["history"] if state else [],
        "priority_task": state["priority"] if state else None,
        "external_calls": 0, "project_advanced": False, "publication_authorized": False,
    }


def _control(args, repo, project, envelope, raw, state):
    control = args.control
    if control in {"status", "watch"}:
        if args.apply or args.confirmation or args.priority_task:
            raise ValueError("status is read-only")
        if control == "watch":
            if not 1 <= args.max_wall_time_seconds <= 86400:
                raise ValueError("watch requires a bounded time window")
            deadline = time.monotonic() + args.max_wall_time_seconds
            while state and state["phase"] == "running" and time.monotonic() < deadline:
                time.sleep(min(1, max(0, deadline - time.monotonic())))
                _, observed, state = _load(repo, project)
                if raw != observed:
                    break
        return _report(project, state)
    if not state or state["phase"] not in {"ready", "running", "paused"}:
        raise ValueError("control requires a resumable run")
    if (control == "prioritize") != bool(args.priority_task):
        raise ValueError("priority requires one pending task")
    if control == "prioritize":
        _, contracts = _project_context(repo, envelope, envelope["journal"]["events"])
        task = args.priority_task
        if (task not in contracts or contracts[task][0]["status"] != "planned"
                or task in state["active"] or task in state["integrated"]):
            raise ValueError("priority task is not pending")
        state["priority"] = task
    elif control == "resume":
        if state["phase"] != "paused" or state["active"]:
            raise ValueError("cannot resume without settled workers")
        state["phase"] = "ready"
    elif control == "pause":
        # Pause at a batch boundary. In-flight validation is allowed to settle.
        if state["active"]:
            state["pause_after_batch"] = True
        else:
            state["phase"] = "paused"
    else:
        state["phase"] = "cancelled" if control == "cancel" else "kill_switch"
    confirmation_digest = digest([project, hashlib.sha256(raw).hexdigest(), control, args.priority_task])
    if not args.apply:
        return _report(project, state, confirmation=confirmation_digest)
    if confirmation_digest != args.confirmation:
        raise ValueError("control requires the exact plan digest")
    _save(repo, project, envelope, raw, state, control)
    return _report(project, state, wrote=True)


def _read_json(path):
    def unique(items):
        result = dict(items)
        if len(result) != len(items):
            raise ValueError("duplicate configuration key")
        return result

    with Path(path).open("rb") as stream:
        raw = stream.read(1024 * 1024 + 1)
    if len(raw) > 1024 * 1024:
        raise ValueError("configuration too large")
    data = json.loads(raw, object_pairs_hook=unique)
    if not isinstance(data, dict):
        raise ValueError("expected a JSON object")
    return data


def _argv(value):
    if not isinstance(value, list):
        raise ValueError("expected argv array")
    cmd = _command(tuple(value))
    if not Path(cmd[0]).is_absolute() or not os.access(cmd[0], os.X_OK):
        raise ValueError("local executables require absolute paths")
    return cmd


class LocalRun:
    def __init__(self, args, repo, project, envelope, raw, previous):
        self.repo, self.project = repo, project
        self.now = int(time.time())
        self.graph, self.contracts = _project_context(repo, envelope, envelope["journal"]["events"])
        self.config = _read_json(args.local_run)
        self.policy = materialize_policy(_read_json(args.policy), now=self.now)
        policy = self.policy
        if policy.executor_profile != "local" or policy.model_profile != "local":
            raise ValueError("trusted local commands cannot attest an external executor or model")
        if (policy.repository != args.repo_slug or args.base != "dev"
                or policy.base_head_sha != envelope["source"]["head_sha"]
                or policy.project_plan_sha256 != envelope["journal"]["events"][0]["plan_sha256"]):
            raise ValueError("policy source mismatch")
        if not {"workspace_root", "workers", "full_validation"} <= self.config.keys() <= {
            "workspace_root", "workers", "full_validation", "auto_commit", "resource_limits"
        }:
            raise ValueError("unexpected local run fields")
        self.commit = self.config.get("auto_commit", False)
        if type(self.commit) is not bool:
            raise ValueError("auto_commit must be boolean")
        actions = {"acquire_lease", "prepare_lane", "execute_worker", "validate"}
        if self.commit:
            actions.add("commit")
        if not actions <= set(policy.allowed_actions):
            raise ValueError("policy lacks local execution actions")
        self.root = Path(self.config["workspace_root"])
        if not self.root.is_absolute() or self.root.resolve(strict=True) != self.root or not self.root.is_dir():
            raise ValueError("workspace_root must be a canonical directory")
        root_stat = self.root.stat()
        self.location = (root_stat.st_dev, root_stat.st_ino)
        self.workers = {k: _argv(v) for k, v in self.config["workers"].items()}
        if not isinstance(self.config["full_validation"], list) or not self.config["full_validation"]:
            raise ValueError("integrated validation is mandatory")
        self.checks = [_argv(v) for v in self.config["full_validation"]]
        pending = {k for k, (c, _) in self.contracts.items() if c["status"] == "planned"}
        if set(self.workers) != pending:
            raise ValueError("worker mapping must cover the exact planned task set")
        for key in pending:
            task = self.contracts[key][0]
            if not all(policy.declares_path(path) for path in task["scope"]["allowed_paths"]):
                raise ValueError("task outside policy paths")
        if min(args.max_parallel, args.max_attempts, args.max_steps, args.max_wall_time_seconds) < 1:
            raise ValueError("positive limits required")
        if args.max_external_calls != 0:
            raise ValueError("local execution cannot perform external actions")
        self.capacity = min(policy.max_parallel, args.max_parallel)
        self.ceiling = min(policy.budget("max_tasks"), policy.budget("max_attempts"), args.max_attempts)
        self.steps = args.max_steps
        self.reservations = ReservationPolicy(
            tuple(sorted(self.config.get("resource_limits", {}).items())), args.lease_ttl_seconds
        )
        self.binding = digest({
            "project": project, "policy": policy.policy_digest, "graph": self.graph.graph_sha256,
            "directory": self.location, "repo": str(repo), "config": self.config,
            "steps": self.steps, "capacity": self.capacity, "attempts": self.ceiling,
            "seconds": args.max_wall_time_seconds, "ttl": args.lease_ttl_seconds,
        })
        self.confirmation_digest = digest([self.binding, hashlib.sha256(raw).hexdigest()])
        self.approval = VerifiedApproval(policy.policy_digest, self.confirmation_digest, self.now, policy.expires_at)
        self.state = previous or {
            "schema": 1, "phase": "ready", "binding": self.binding,
            "started_at": self.now, "active": {}, "integrated": [], "priority": None,
            "candidate": policy.base_head_sha, "history": [], "events": [], "batches": [],
            "deadline": min(policy.expires_at, self.now + args.max_wall_time_seconds,
                            self.now + 60 * policy.budget("max_minutes")),
        }
        if self.state["binding"] != self.binding:
            raise ValueError("run configuration or policy changed")
        self.deadline = time.monotonic() + max(0, self.state["deadline"] - time.time())
        self.envelope, self.raw = envelope, raw
        self.started = set()
        self.failures = {}
        self.ledger(self.state)

    def ledger(self, state):
        return replay_reservation_events(self.graph, self.reservations,
                                         [ReservationEvent(**event) for event in state["events"]])

    def save(self, event):
        self.raw = _save(self.repo, self.project, self.envelope, self.raw, self.state, event)

    def frontier(self):
        contracts = []
        for key, (source, _) in self.contracts.items():
            task = deepcopy(source)
            if key in self.state["integrated"]:
                task["status"] = "completed"
            if key == self.state["priority"]:
                task["priority"] = "urgent"
            contracts.append(task)
        if all(task["status"] == "completed" for task in contracts):
            return (), "review_required"
        remaining = self.ceiling - len(self.state["integrated"])
        if (remaining <= 0 or len(self.state["batches"]) >= self.steps
                or time.monotonic() >= self.deadline or time.time() >= self.state["deadline"]):
            return (), "budget"
        plan = select_ready_frontier(contracts, policy=SchedulerPolicy(max_parallel=len(contracts)))
        limits = dict(self.reservations.resource_limits)
        selected = []
        for key in plan.selected_task_ids:
            claims = self.contracts[key][0]["resource_claims"]
            shared = [item["name"] for item in claims if item["mode"] == "shared"]
            if any(limits[name] < 1 for name in shared):
                continue
            for name in shared:
                limits[name] -= 1
            selected.append(key)
            if len(selected) >= min(self.capacity, remaining):
                break
        return tuple(selected), "ready" if selected else "gated"

    def approved(self, key, action, paths, state):
        policy = self.policy
        task, source = self.contracts[key]
        if (state["binding"] != self.binding or state["phase"] not in {"ready", "running"}
                or time.monotonic() >= self.deadline or time.time() >= state["deadline"]
                or any(not _in_scope(path, tuple(task["scope"]["allowed_paths"])) for path in paths)):
            return False
        st = self.root.stat()
        if self.location != (st.st_dev, st.st_ino):
            return False
        for dep in task["dependencies"]:
            parent = dep["task_id"]
            if parent not in state["integrated"] and self.contracts[parent][0]["status"] != "completed":
                return False
        active = len(state["active"]) - int(key in state["active"])
        usage = PolicyUsage(
            policy.policy_digest, policy.base_head_sha, policy.base_head_sha, True,
            policy.project_plan_sha256, len(state["history"]),
            len(state["integrated"]) + active, len(state["integrated"]) + active, active,
            max(0, int(time.time() - state["started_at"]) // 60),
        )
        intent = ActionIntent(action, policy.repository, "dev", policy.base_head_sha,
                              policy.project_plan_sha256, source, paths,
                              policy.model_profile, policy.executor_profile)
        return authorize_action(
            policy, intent, read_verified_approval=lambda _: self.approval,
            read_project_usage=lambda _: usage,
            read_verified_scope=lambda _: VerifiedActionScope(
                action, paths, source, ("bounded_task_mutation",)
            ),
        ).allowed

    def reserve(self, selected):
        now = int(time.time())
        expires = min(now + self.reservations.max_ttl_seconds, self.state["deadline"])
        claims = {task.task_id: task for task in self.graph.tasks}
        for key in selected:
            task = self.contracts[key][0]
            if not self.approved(key, "acquire_lease", tuple(task["scope"]["allowed_paths"]), self.state):
                raise ValueError("lease denied")
            _location(self.repo, self.root / key)
            event = ReservationEvent("acquire-" + digest(key), "acquire", key,
                                     claims[key].reservation_id, now, expires_at=expires)
            self.state["events"].append(asdict(event))
            ledger = self.ledger(self.state)
            lease = next(item for item in ledger.leases if item.task_id == key)
            self.state["active"][key] = asdict(lease)
        self.state["phase"] = "running"
        self.save("reserved")

    def worker(self, key):
        lease = self.state["active"][key]
        task = self.contracts[key][0]

        def authorize(action, paths):
            _, _, live = _load(self.repo, self.project)
            if (not live or live["active"].get(key) != lease or live["candidate"] != self.state["candidate"]
                    or lease["expires_at"] <= time.time()
                    or _git(self.repo, "rev-parse", "refs/heads/dev").decode().strip() != self.policy.base_head_sha
                    or not any(asdict(item) == lease for item in self.ledger(live).leases)):
                return False
            return self.approved(key, action, paths, live)

        return execute_lane(
            self.repo, task, workspace=self.root / key, lease_id=lease["lease_id"],
            attempt=1, expires_at=lease["expires_at"], worker_argv=self.workers[key],
            authorize=authorize, auto_commit=self.commit, start_head=self.state["candidate"],
            on_started=self.started.add, should_stop=self.should_stop,
            timeout_seconds=self.reservations.max_ttl_seconds,
            executor_profile=self.policy.executor_profile, model_profile=self.policy.model_profile,
            policy_digest=self.policy.policy_digest,
        )

    def should_stop(self):
        _, _, live = _load(self.repo, self.project)
        return (not live or live["phase"] != "running" or live["binding"] != self.binding
                or live["active"] != self.state["active"]
                or time.monotonic() >= self.deadline or time.time() >= live["deadline"]
                or any(time.time() >= item["expires_at"] for item in live["active"].values()))

    def refresh(self):
        envelope, raw, current = _load(self.repo, self.project)
        if (not current or current["binding"] != self.binding
                or current["active"] != self.state["active"]
                or current["events"] != self.state["events"]
                or current["candidate"] != self.state["candidate"]):
            raise ValueError("reservation ownership drift")
        self.envelope, self.raw, self.state = envelope, raw, current

    def integrate(self, results):
        """Combine exact lane commits on a detached HEAD. Never update dev."""
        target = _location(self.repo, self.root / f"integration-{len(self.state['batches']) + 1}")
        head = self.state["candidate"]

        def ensure_current():
            self.refresh()
            leases = {item.task_id: asdict(item) for item in self.ledger(self.state).leases}
            if (self.should_stop() or leases != self.state["active"] or set(leases) != set(results)
                    or _git(self.repo, "rev-parse", "refs/heads/dev").decode().strip() != self.policy.base_head_sha):
                raise LaneError("integration stopped")
            for key, result in results.items():
                task = self.contracts[key][0]
                observed = _git(self.repo, "rev-parse", "refs/heads/" + task["branch"]).decode().strip()
                if (observed != result["head_sha"] or result["base_sha"] != self.state["candidate"]
                        or result["status"] != "committed" or result["task_id"] != key
                        or result["worker_stopped"] is not True
                        or not self.approved(key, "validate", tuple(result["changed_paths"]), self.state)):
                    raise LaneError("unverified feature head")

        def check_candidate():
            ensure_current()
            # A checkout can attach a branch without changing the commit or
            # dirtying a file. Never merge into, or certify, that branch.
            observed = _git(target, "rev-parse", "--show-toplevel", "--absolute-git-dir",
                            "HEAD", "--symbolic-full-name", "HEAD").splitlines()
            if (not os.path.samestat(location, target.lstat())
                    or observed != [os.fsencode(target), git_dir, head.encode(), b"HEAD"]
                    or _git(target, "status", "--porcelain=v1", "-z", "-uall")):
                raise LaneError("candidate changed during verification")

        ensure_current()
        location = _add_worktree(self.repo, target, head)
        git_dir = _git(target, "rev-parse", "--absolute-git-dir").rstrip(b"\n")
        for key in sorted(results):
            check_candidate()
            incoming = results[key]["head_sha"]
            if not self.approved(key, "commit", tuple(results[key]["changed_paths"]), self.state):
                raise LaneError("integration commit denied")
            _git(target, "merge", "--no-ff", "--no-edit", "--no-gpg-sign", "-m",
                 "Validate local feature " + key, incoming)
            if _git(target, "show", "-s", "--format=%P", "HEAD").decode().strip() != f"{head} {incoming}":
                raise LaneError("unexpected integration parents")
            head = _git(target, "rev-parse", "HEAD").decode().strip()
        for command in self.checks:
            check_candidate()
            expiry = min(item["expires_at"] for item in self.state["active"].values())
            seconds = min(self.deadline - time.monotonic(), expiry - time.time())
            if seconds <= 0:
                raise LaneError("integration deadline reached")
            _run(target, command, seconds, "integrated validation", self.project,
                 should_stop=self.should_stop)
            check_candidate()
        return head

    def batch(self, selected):
        self.reserve(selected)
        results = {}
        with ThreadPoolExecutor(max_workers=len(selected)) as pool:
            futures = {pool.submit(self.worker, key): key for key in selected}
            for future in as_completed(futures):
                key = futures[future]
                try:
                    result = future.result()
                except Exception as error:
                    # An unexpected worker exception also has an unknown stop.
                    # Keep every reservation and report only a bounded code.
                    self.failures[key] = lane_failure(error)
                    continue
                if isinstance(result, dict) and result.get("worker_stopped") is True:
                    results[key] = result
                else:
                    self.failures[key] = {"stage": "execute_worker", "reason": "unverified_stop"}
        self.refresh()
        if self.state["phase"] != "running":
            return
        if set(results) != set(selected) or self.should_stop():
            self.state["phase"] = "uncertain"
            self.state["lane_failures"] = dict(sorted(self.failures.items()))
            self.state["observed_receipts"] = {
                k: v["receipt_sha256"] for k, v in sorted(results.items())
            }
            self.save("reconciliation_required")
            return
        candidate = self.state["candidate"]
        if self.commit:
            try:
                candidate = self.integrate(results)
            except (ValueError, OSError, subprocess.SubprocessError):
                self.refresh()
                if self.state["phase"] == "running":
                    self.state["phase"] = "validation_failed"
                    self.save("integration_blocked")
                return
        self.refresh()
        if self.state["phase"] != "running":
            return
        # Only the executing process can produce these observed stop records.
        # Never accept a user-supplied receipt as a substitute on restart.
        if self.should_stop():
            self.state["phase"] = "uncertain"
            self.save("lease_expired")
            return
        now = int(time.time())
        batch = {"base_sha": self.state["candidate"], "candidate_sha": candidate,
                 "full_validation_count": len(self.checks) if self.commit else 0,
                 "lanes": []}
        for key in sorted(selected):
            receipt = results[key]
            lease = self.state["active"].pop(key)
            event = ReservationEvent("release-" + digest(key), "release", key,
                                     lease["reservation_id"], now, lease["lease_id"],
                                     stop_evidence_sha256=digest(receipt))
            self.state["events"].append(asdict(event))
            batch["lanes"].append({field: receipt[field] for field in (
                "task_id", "head_sha", "tree_sha", "receipt_sha256", "validation_count",
                "worker_stopped",
            )})
        if self.ledger(self.state).leases:
            raise LaneError("unresolved local leases")
        self.state["batches"].append(batch)
        self.state["candidate"] = candidate
        if self.commit:
            self.state["integrated"].extend(sorted(selected))
            self.state["phase"] = "paused" if self.state.pop("pause_after_batch", False) else "ready"
        else:
            self.state["phase"] = "validated"
        self.save("integrated_locally" if self.commit else "validated_without_commit")

    def run(self, args):
        if self.state["phase"] != "ready" or self.state["active"] or self.ledger(self.state).leases:
            return _report(self.project, self.state)
        selected, reason = self.frontier()
        if not args.apply:
            report = _report(self.project, self.state, confirmation=self.confirmation_digest, selected=selected)
            report["plan"] = {
                "policy_sha256": self.policy.policy_digest,
                "approval_scope_sha256": self.binding,
                "project_plan_sha256": self.policy.project_plan_sha256,
                "base_sha": self.policy.base_head_sha,
                "repository": self.policy.repository,
                "auto_commit": self.commit,
                "max_parallel": self.capacity,
                "max_attempts": self.ceiling,
                "full_validation_sha256": digest(self.checks),
                "tasks": {key: {"worker_argv_sha256": digest(cmd),
                                "validation_sha256": digest(self.contracts[key][0]["validation"]),
                                "contract_sha256": self.contracts[key][1]}
                          for key, cmd in sorted(self.workers.items())},
                "frontier_status": reason,
            }
            return report
        if args.confirmation != self.confirmation_digest:
            raise ValueError("exact dry-run confirmation required")
        while self.state["phase"] == "ready":
            if not selected:
                self.state["phase"] = reason
                self.save("stop")
                break
            try:
                self.batch(selected)
            except (OSError, ValueError, subprocess.SubprocessError):
                # An overlapping control may have won the journal transaction.
                # Never overwrite that decision or re-issue a potentially spent attempt.
                self.envelope, latest, current = _load(self.repo, self.project)
                if current is None or latest != self.raw:
                    raise
                self.state = current
                self.state["phase"] = "uncertain" if current["active"] else "gated"
                self.save("execution_blocked")
                break
            if self.state["phase"] == "ready":
                selected, reason = self.frontier()
        return _report(self.project, self.state, wrote=True, started=self.started, failures=self.failures)


def collect_local_run(args: Any) -> dict[str, Any]:
    if (not isinstance(args.project_id, str) or not ID_RE.fullmatch(args.project_id)
            or args.lanes or args.task_ids or args.pause or args.cancel or args.kill_switch
            or (args.confirmation and not args.apply)):
        raise ValueError("invalid local project or mixed planning inputs")
    reject_context_overrides()
    repo = Path(args.repo).resolve(strict=True)
    project = args.project_id
    envelope, raw, state = _load(repo, project)
    if args.control:
        if args.local_run or args.policy:
            raise ValueError("control does not take a run configuration")
        return _control(args, repo, project, envelope, raw, state)
    if not args.policy or not args.local_run or args.priority_task:
        raise ValueError("local execution requires policy and run configuration")
    return LocalRun(args, repo, project, envelope, raw, state).run(args)


def local_command(args: Any) -> int:
    try:
        result = collect_local_run(args)
    except (OSError, ValueError, TypeError, AttributeError, KeyError, IndexError, subprocess.SubprocessError):
        result = {
            "command": "ritournelle run", "status": "blocked",
            "stop_reason": "local_precondition_failed",
            "next_action": "Check the project, policy, current journal and dry-run confirmation.",
        }
    if args.json:
        print(json.dumps(result, sort_keys=True, indent=2))
    else:
        print(result["status"], result["stop_reason"], result["next_action"])
        if result.get("confirmation"):
            print("Confirmation", result["confirmation"])
    return int(result["status"] == "blocked")
