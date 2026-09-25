from __future__ import annotations

import json
import subprocess
import unittest
from pathlib import Path

from speculoos.conflict_reservations import build_conflict_graph
from speculoos.parallel_reservation_journal import collect_parallel_reservation_step
from speculoos.parallel_reservations import ReservationEvent, ReservationPolicy
from speculoos.ritournelle import collect_project_init, collect_reducer_step
from tests import test_ritournelle as fixtures


class ParallelReservationJournalTests(unittest.TestCase):
    def project(self) -> tuple[Path, object, object]:
        fixture = fixtures.RitournelleProjectInitTests(
            "test_dry_run_is_byte_stable_and_binds_every_identity",
        )
        self.addCleanup(fixture.doCleanups)
        repo = fixture.make_repo()
        fresque = fixture.fresque_payload()
        for task in fresque["tasks"]:
            task["allowed_paths"].append("src/shared.py")
        fixture.commit_payload(repo, fixture.fresque_file, fresque)
        feuilleton = fixture.feuilleton_payload()
        for episode in feuilleton["episodes"]:
            episode["allowed_paths"].append("src/shared.py")
            episode.update({
                "read_paths": [],
                "exclusive_write_paths": list(episode["allowed_paths"]),
                "generated_namespaces": [],
                "resource_claims": [],
                "integration_class": "parallel_frontier",
            })
        fixture.commit_payload(repo, fixture.feuilleton_file, feuilleton)
        dry = collect_project_init(fixture.args(repo))
        self.assertEqual(dry["status"], "ok", dry["blockers"])
        applied = collect_project_init(fixture.args(
            repo, apply=True, confirmation=dry["facts"]["project_plan_sha256"],
        ))
        self.assertEqual(applied["status"], "ok", applied["blockers"])
        graph = build_conflict_graph(item["payload"] for item in dry["task_contracts"])
        return repo, graph, fixture

    def event(self, graph, task_id: str, event_id: str, kind: str, at: int,
              *, lease_id: str | None = None, expires_at: int | None = None,
              stop_evidence_sha256: str | None = None) -> ReservationEvent:
        task = next(item for item in graph.tasks if item.task_id == task_id)
        return ReservationEvent(
            event_id=event_id, kind=kind, task_id=task_id,
            reservation_id=task.reservation_id, at=at, lease_id=lease_id,
            expires_at=expires_at, stop_evidence_sha256=stop_evidence_sha256,
        )

    def private_path(self, repo: Path) -> Path:
        result = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "--path-format=absolute",
             "--git-path", "speculoos/ritournelle/project/journal.json"],
            capture_output=True, text=True, check=True,
        )
        return Path(result.stdout.strip())

    def test_confirmed_append_replays_and_blocks_serial_step(self) -> None:
        repo, graph, fixture = self.project()
        policy = ReservationPolicy(max_ttl_seconds=20)
        event = self.event(graph, "pr-101-first", "start-one", "acquire",
                           100, expires_at=110)
        path = self.private_path(repo)
        initial = path.read_bytes()
        planned = collect_parallel_reservation_step(repo, "project", policy, event)
        self.assertEqual(planned["status"], "planned")
        self.assertEqual(path.read_bytes(), initial)
        with self.assertRaisesRegex(ValueError, "exact dry-run confirmation"):
            collect_parallel_reservation_step(
                repo, "project", policy, event, apply=True, confirmation="0" * 64,
            )
        self.assertEqual(path.read_bytes(), initial)

        applied = collect_parallel_reservation_step(
            repo, "project", policy, event,
            apply=True, confirmation=planned["confirmation"],
        )
        self.assertTrue(applied["written"])
        self.assertEqual(applied["state_sha256"], planned["state_sha256"])
        saved = path.read_bytes()
        self.assertEqual(
            collect_parallel_reservation_step(repo, "project", policy, event)["status"],
            "replayed",
        )
        self.assertEqual(path.read_bytes(), saved)
        serial = collect_reducer_step(fixture.args(repo, project_id="project"))
        self.assertIn(
            "parallel reservation journal owns project execution",
            " ".join(serial["blockers"]),
        )

        other = self.event(graph, "pr-102-second", "start-two", "acquire",
                           110, expires_at=120)
        with self.assertRaisesRegex(ValueError, "conflicts with held task"):
            collect_parallel_reservation_step(repo, "project", policy, other)
        lease = applied["lease_ids"][0]
        expire = self.event(graph, "pr-101-first", "expire-one", "expire",
                            110, lease_id=lease)
        expiration = collect_parallel_reservation_step(repo, "project", policy, expire)
        collect_parallel_reservation_step(
            repo, "project", policy, expire,
            apply=True, confirmation=expiration["confirmation"],
        )
        with self.assertRaisesRegex(ValueError, "conflicts with held task"):
            collect_parallel_reservation_step(repo, "project", policy, other)
        release = self.event(
            graph, "pr-101-first", "stop-one", "release", 111,
            lease_id=lease, stop_evidence_sha256="a" * 64,
        )
        with self.assertRaisesRegex(ValueError, "verified-stop adapter"):
            collect_parallel_reservation_step(repo, "project", policy, release)

    def test_tampering_and_invalid_project_id_fail_closed(self) -> None:
        repo, graph, _ = self.project()
        policy = ReservationPolicy()
        event = self.event(graph, "pr-101-first", "start-one", "acquire",
                           1, expires_at=10)
        with self.assertRaisesRegex(ValueError, "slug-safe"):
            collect_parallel_reservation_step(repo, "../project", policy, event)
        plan = collect_parallel_reservation_step(repo, "project", policy, event)
        collect_parallel_reservation_step(
            repo, "project", policy, event,
            apply=True, confirmation=plan["confirmation"],
        )
        with self.assertRaisesRegex(ValueError, "graph or policy changed"):
            collect_parallel_reservation_step(
                repo, "project", ReservationPolicy(max_ttl_seconds=20), event,
            )
        path = self.private_path(repo)
        saved = json.loads(path.read_text())
        saved["journal"]["parallel_reservations"]["state_sha256"] = "0" * 64
        path.write_text(json.dumps(saved))
        with self.assertRaisesRegex(ValueError, "state digest mismatch"):
            collect_parallel_reservation_step(
                repo, "project", policy,
                self.event(graph, "pr-101-first", "expire-one", "expire",
                           10, lease_id=plan["lease_ids"][0]),
            )


if __name__ == "__main__":
    unittest.main()
