from __future__ import annotations

import unittest
from dataclasses import replace

from speculoos.conflict_reservations import build_conflict_graph
from speculoos.parallel_reservations import (
    ReservationEvent,
    ReservationPolicy,
    new_reservation_ledger,
    reduce_reservation_event,
    replay_reservation_events,
)


def contract(
    task_id: str,
    *,
    writes: list[str] | None = None,
    resources: list[dict[str, str]] | None = None,
) -> dict[str, object]:
    return {
        "task_id": task_id,
        "episode_id": task_id,
        "dependencies": [],
        "read_paths": [],
        "exclusive_write_paths": writes or [],
        "generated_namespaces": [],
        "resource_claims": resources or [],
        "integration_class": "parallel_frontier",
    }


class ParallelReservationTests(unittest.TestCase):
    def event(
        self,
        graph,
        task_id: str,
        event_id: str,
        kind: str,
        at: int,
        *,
        lease_id: str | None = None,
        expires_at: int | None = None,
        stop_evidence_sha256: str | None = None,
    ) -> ReservationEvent:
        task = next(item for item in graph.tasks if item.task_id == task_id)
        return ReservationEvent(
            event_id=event_id,
            kind=kind,
            task_id=task_id,
            reservation_id=task.reservation_id,
            at=at,
            lease_id=lease_id,
            expires_at=expires_at,
            stop_evidence_sha256=stop_evidence_sha256,
        )

    def test_expiry_retains_conflicting_scope_until_verified_stop_release(self) -> None:
        graph = build_conflict_graph([
            contract("one", writes=["src/shared.py"]),
            contract("two", writes=["src/shared.py"]),
        ])
        policy = ReservationPolicy(max_ttl_seconds=20)
        acquire_one = self.event(graph, "one", "start-one", "acquire", 100, expires_at=110)
        ledger = reduce_reservation_event(
            graph, policy, new_reservation_ledger(graph, policy), acquire_one,
        )
        acquire_two = self.event(graph, "two", "start-two", "acquire", 110, expires_at=120)
        with self.assertRaisesRegex(ValueError, "conflicts with held task"):
            reduce_reservation_event(graph, policy, ledger, acquire_two)

        token = ledger.leases[0].lease_id
        expire = self.event(graph, "one", "expire-one", "expire", 110, lease_id=token)
        ledger = reduce_reservation_event(graph, policy, ledger, expire)
        self.assertEqual(ledger.leases[0].status, "expired")
        with self.assertRaisesRegex(ValueError, "conflicts with held task"):
            reduce_reservation_event(graph, policy, ledger, acquire_two)
        with self.assertRaisesRegex(ValueError, "verified-stop evidence"):
            reduce_reservation_event(
                graph, policy, ledger,
                self.event(graph, "one", "unsafe-release", "release", 111, lease_id=token),
            )

        release = self.event(
            graph, "one", "stop-one", "release", 112,
            lease_id=token, stop_evidence_sha256="a" * 64,
        )
        ledger = reduce_reservation_event(graph, policy, ledger, release)
        ledger = reduce_reservation_event(
            graph, policy, ledger,
            replace(acquire_two, at=112, expires_at=122),
        )
        self.assertEqual(tuple(lease.task_id for lease in ledger.leases), ("two",))

    def test_shared_resource_capacity_and_policy_binding(self) -> None:
        resource = [{"name": "provider", "mode": "shared"}]
        graph = build_conflict_graph([
            contract("one", resources=resource),
            contract("two", resources=resource),
            contract("three", resources=resource),
        ])
        with self.assertRaisesRegex(ValueError, "lacks resource limits"):
            new_reservation_ledger(graph, ReservationPolicy())
        policy = ReservationPolicy(resource_limits=(("provider", 2),), max_ttl_seconds=20)
        events = [
            self.event(graph, "one", "start-one", "acquire", 1, expires_at=11),
            self.event(graph, "two", "start-two", "acquire", 2, expires_at=12),
        ]
        ledger = replay_reservation_events(graph, policy, events)
        self.assertEqual(len(ledger.leases), 2)
        with self.assertRaisesRegex(ValueError, "capacity exhausted"):
            reduce_reservation_event(
                graph, policy, ledger,
                self.event(graph, "three", "start-three", "acquire", 3, expires_at=13),
            )
        with self.assertRaisesRegex(ValueError, "graph or policy changed"):
            reduce_reservation_event(
                graph, ReservationPolicy(resource_limits=(("provider", 3),)), ledger,
                self.event(graph, "three", "start-three", "acquire", 3, expires_at=13),
            )

    def test_exclusive_resource_needs_no_shared_slot_policy(self) -> None:
        exclusive = [{"name": "provider", "mode": "exclusive"}]
        graph = build_conflict_graph([
            contract("one", resources=exclusive),
            contract("two", resources=exclusive),
        ])
        policy = ReservationPolicy()
        ledger = new_reservation_ledger(graph, policy)
        ledger = reduce_reservation_event(
            graph, policy, ledger,
            self.event(graph, "one", "start-one", "acquire", 1, expires_at=11),
        )
        with self.assertRaisesRegex(ValueError, "conflicts with held task"):
            reduce_reservation_event(
                graph, policy, ledger,
                self.event(graph, "two", "start-two", "acquire", 2, expires_at=12),
            )

    def test_mixed_shared_and_exclusive_resource_claims(self) -> None:
        shared = [{"name": "provider", "mode": "shared"}]
        exclusive = [{"name": "provider", "mode": "exclusive"}]
        graph = build_conflict_graph([
            contract("one", resources=shared),
            contract("two", resources=shared),
            contract("exclusive", resources=exclusive),
        ])
        policy = ReservationPolicy(resource_limits=(("provider", 2),))
        ledger = replay_reservation_events(graph, policy, [
            self.event(graph, "one", "start-one", "acquire", 1, expires_at=11),
            self.event(graph, "two", "start-two", "acquire", 2, expires_at=12),
        ])
        with self.assertRaisesRegex(ValueError, "conflicts with held task"):
            reduce_reservation_event(
                graph, policy, ledger,
                self.event(graph, "exclusive", "start-exclusive", "acquire", 3, expires_at=13),
            )
        release_events = [
            self.event(
                graph, lease.task_id, f"stop-{lease.task_id}", "release", 4,
                lease_id=lease.lease_id, stop_evidence_sha256="a" * 64,
            )
            for lease in ledger.leases
        ]
        for event in release_events:
            ledger = reduce_reservation_event(graph, policy, ledger, event)
        ledger = reduce_reservation_event(
            graph, policy, ledger,
            self.event(graph, "exclusive", "start-exclusive", "acquire", 5, expires_at=15),
        )
        self.assertEqual(ledger.leases[0].task_id, "exclusive")

    def test_renewal_is_fenced_and_replay_is_idempotent(self) -> None:
        graph = build_conflict_graph([contract("one", writes=["src/one.py"])])
        policy = ReservationPolicy(max_ttl_seconds=20)
        acquire = self.event(graph, "one", "start-one", "acquire", 100, expires_at=110)
        ledger = replay_reservation_events(graph, policy, [acquire])
        token = ledger.leases[0].lease_id
        renew = self.event(
            graph, "one", "renew-one", "renew", 105,
            lease_id=token, expires_at=120,
        )
        renewed = reduce_reservation_event(graph, policy, ledger, renew)
        self.assertEqual(renewed.leases[0].expires_at, 120)
        self.assertEqual(reduce_reservation_event(graph, policy, renewed, renew), renewed)
        self.assertEqual(
            replay_reservation_events(graph, policy, [acquire, renew]).state_sha256,
            renewed.state_sha256,
        )
        with self.assertRaisesRegex(ValueError, "reused with different content"):
            reduce_reservation_event(
                graph, policy, renewed, replace(renew, expires_at=121),
            )
        with self.assertRaisesRegex(ValueError, "live lease identity"):
            reduce_reservation_event(
                graph, policy, renewed,
                replace(renew, event_id="wrong-token", lease_id="lease-wrong", at=106),
            )
        with self.assertRaisesRegex(ValueError, "cannot renew after expiry"):
            reduce_reservation_event(
                graph, policy, renewed,
                replace(renew, event_id="late-renew", at=120, expires_at=130),
            )

    def test_stale_graph_event_and_time_are_rejected(self) -> None:
        graph = build_conflict_graph([contract("one", writes=["src/one.py"])])
        policy = ReservationPolicy(max_ttl_seconds=20)
        ledger = new_reservation_ledger(graph, policy)
        event = self.event(graph, "one", "start-one", "acquire", 5, expires_at=15)
        ledger = reduce_reservation_event(graph, policy, ledger, event)
        with self.assertRaisesRegex(ValueError, "current task claims"):
            reduce_reservation_event(
                graph, policy, ledger,
                replace(event, event_id="wrong-claim", reservation_id="0" * 64, at=6),
            )
        with self.assertRaisesRegex(ValueError, "time moved backward"):
            reduce_reservation_event(
                graph, policy, ledger,
                self.event(graph, "one", "stale-time", "expire", 4, lease_id=ledger.leases[0].lease_id),
            )
        changed_graph = build_conflict_graph([contract("one", writes=["src/changed.py"])])
        with self.assertRaisesRegex(ValueError, "graph or policy changed"):
            reduce_reservation_event(
                changed_graph, policy, ledger,
                self.event(changed_graph, "one", "changed", "acquire", 6, expires_at=16),
            )


if __name__ == "__main__":
    unittest.main()
