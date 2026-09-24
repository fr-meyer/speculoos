from __future__ import annotations

import unittest
from dataclasses import replace

from speculoos.surface_registry import (
    SurfaceBinding,
    build_surface_registry,
    stable_surface_key,
    validate_surface_payload,
)


class SurfaceRegistryTests(unittest.TestCase):
    def binding(self, task_id: str = "task-a") -> SurfaceBinding:
        digest = "a" * 64
        return SurfaceBinding(
            surface_name="workboard",
            project_id="project",
            task_id=task_id,
            contract_sha256=digest,
            stable_key=stable_surface_key(
                surface_name="workboard",
                project_id="project",
                task_id=task_id,
                contract_sha256=digest,
            ),
            replaceable_id="card-1",
            source_status="planned",
        )

    def test_stable_key_is_independent_of_replaceable_card_id(self) -> None:
        first = self.binding()
        second = replace(first, replaceable_id="replacement-card")
        self.assertEqual(first.stable_key, second.stable_key)
        self.assertNotEqual(
            build_surface_registry(surface_name="workboard", project_id="project", bindings=[first]).registry_sha256,
            build_surface_registry(surface_name="workboard", project_id="project", bindings=[second]).registry_sha256,
        )

    def test_registry_order_and_digest_are_deterministic(self) -> None:
        first = build_surface_registry(
            surface_name="workboard", project_id="project", bindings=[self.binding("b"), self.binding("a")]
        )
        second = build_surface_registry(
            surface_name="workboard", project_id="project", bindings=[self.binding("a"), self.binding("b")]
        )
        self.assertEqual(tuple(item.task_id for item in first.bindings), ("a", "b"))
        self.assertEqual(first.registry_sha256, second.registry_sha256)

    def test_duplicate_or_scope_mismatch_is_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "unique task ids"):
            build_surface_registry(
                surface_name="workboard", project_id="project", bindings=[self.binding(), self.binding()]
            )
        with self.assertRaisesRegex(ValueError, "does not match"):
            build_surface_registry(
                surface_name="workboard", project_id="project", bindings=[
                    SurfaceBinding(**{**self.binding().__dict__, "project_id": "other"})
                ]
            )

    def test_forged_registry_binding_is_rejected(self) -> None:
        binding = self.binding()
        for forged in (
            replace(binding, stable_key="workboard-forged"),
            replace(binding, authority="workboard"),
            replace(binding, source_status="bad status"),
        ):
            with self.subTest(forged=forged):
                with self.assertRaises(ValueError):
                    build_surface_registry(
                        surface_name="workboard", project_id="project", bindings=[forged]
                    )

    def test_sensitive_payload_fields_and_values_are_rejected(self) -> None:
        self.assertTrue(validate_surface_payload({"gateway_token": "secret"}))
        self.assertTrue(validate_surface_payload({"replaceable_id": "ghp_123"}))
        self.assertTrue(validate_surface_payload({"path": "/home/private/file"}))


if __name__ == "__main__":
    unittest.main()
