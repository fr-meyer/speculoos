from __future__ import annotations

import json
import subprocess
import unittest
from unittest.mock import patch

from speculoos.workboard_gateway_reader import VerifiedGatewayRunsReader


IMAGE = "sha256:" + "a" * 64
CONTAINER = "openclaw-openclaw-gateway-1"
STARTED = "2026-09-28T18:47:34.624534226Z"


def proof(method, result, *, boot="boot-1", auth="token"):
    return {
        "kind": "gateway-verified-read",
        "method": method,
        "connection": {
            "server": {"bootId": boot, "connId": "connection-1"},
            "auth": {"method": auth, "role": "operator", "scopes": ["operator.read"]},
            "endpointMatch": True,
            "bootMatch": True,
        },
        "result": result,
    }


class VerifiedGatewayRunsReaderTests(unittest.TestCase):
    def setUp(self):
        self.reader = VerifiedGatewayRunsReader(container=CONTAINER, image_id=IMAGE)
        self.namespace = {"bootId": "boot-1", "namespace": "gateway-" + "b" * 32}
        self.runs = {"card": {"id": "card-1"}, "attempts": []}

    def responses(self, *, second_boot="boot-1", after_image=IMAGE, runs=None):
        values = [
            f"{IMAGE} healthy {STARTED}",
            json.dumps(self.namespace),
            json.dumps(proof("gateway.workerNamespace.get", self.namespace)),
            json.dumps(proof("workboard.cards.runs", self.runs if runs is None else runs,
                             boot=second_boot)),
            f"{after_image} healthy {STARTED}",
        ]
        calls = []

        def fake_run(args, **kwargs):
            calls.append(args)
            return subprocess.CompletedProcess(args, 0, values.pop(0), "")

        return values, calls, fake_run

    def test_binds_runs_to_installed_image_namespace_and_authenticated_boot(self):
        values, calls, fake_run = self.responses()
        with patch("speculoos.workboard_gateway_reader.subprocess.run", side_effect=fake_run):
            result = self.reader.read_card_runs("card-1")
        self.assertEqual(result, self.runs)
        self.assertFalse(values)
        self.assertEqual(self.reader.last_evidence.boot_id, "boot-1")
        self.assertEqual(self.reader.last_evidence.worker_namespace, self.namespace["namespace"])
        self.assertEqual(self.reader.last_evidence.image_id, IMAGE)
        self.assertEqual(len(calls), 5)
        self.assertEqual(calls[1][7], "gateway.workerNamespace.get")
        self.assertIn("--expect-url", calls[1])
        self.assertNotIn("--url", calls[1])
        self.assertNotIn("--token", calls[1])
        self.assertIn("--verified-read", calls[2])
        self.assertEqual(calls[3][7], "workboard.cards.runs")
        self.assertEqual(json.loads(calls[3][9]), {"id": "card-1"})

    def test_rejects_boot_drift_without_retaining_evidence(self):
        _, _, fake_run = self.responses(second_boot="boot-2")
        with patch("speculoos.workboard_gateway_reader.subprocess.run", side_effect=fake_run):
            with self.assertRaisesRegex(RuntimeError, "boot or destination"):
                self.reader.read_card_runs("card-1")
        self.assertIsNone(self.reader.last_evidence)

    def test_rejects_container_replacement(self):
        _, _, fake_run = self.responses(after_image="sha256:" + "c" * 64)
        with patch("speculoos.workboard_gateway_reader.subprocess.run", side_effect=fake_run):
            with self.assertRaisesRegex(RuntimeError, "identity or health"):
                self.reader.read_card_runs("card-1")
        self.assertIsNone(self.reader.last_evidence)

    def test_rejects_wrong_card(self):
        _, _, fake_run = self.responses(runs={"card": {"id": "card-2"}, "attempts": []})
        with patch("speculoos.workboard_gateway_reader.subprocess.run", side_effect=fake_run):
            with self.assertRaisesRegex(RuntimeError, "different Workboard card"):
                self.reader.read_card_runs("card-1")

    def test_never_exposes_cli_stderr(self):
        with patch("speculoos.workboard_gateway_reader.subprocess.run", return_value=(
            subprocess.CompletedProcess([], 1, "", "secret from CLI")
        )):
            with self.assertRaisesRegex(RuntimeError, "transport failed") as raised:
                self.reader.read_card_runs("card-1")
        self.assertNotIn("secret", str(raised.exception))


if __name__ == "__main__":
    unittest.main()
