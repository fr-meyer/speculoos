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


class RecoveryTransportTests(unittest.TestCase):
    def arguments(self, *extra):
        from speculoos.cli import build_parser
        return build_parser().parse_args([
            "ritournelle", "recover", "--container", CONTAINER, "--image-id", IMAGE, "--json", *extra,
        ])

    def test_verified_only_dialect_fails_closed_without_plain_fallback(self):
        from speculoos.workboard_recovery import collect_recovery
        args = self.arguments("--probe-card", "card-1", "--expected-boot", "boot-1")
        namespace = {"bootId": "boot-1", "namespace": "gateway-probe"}
        outputs = [
            (0, f"{IMAGE} healthy {STARTED}"),
            (0, json.dumps(proof("gateway.workerNamespace.get", namespace))),
            (1, json.dumps({"ok": False, "error": {
                "type": "cli_error", "message": "--verified-read is only available for gateway.workerNamespace.get.",
            }})),
        ]
        calls = []

        def invoke(command, **kwargs):
            calls.append(command)
            status, data = outputs.pop(0)
            return subprocess.CompletedProcess(command, status, data, "private error")

        with patch("speculoos.workboard_gateway_reader.subprocess.run", side_effect=invoke):
            report = collect_recovery(args)
        self.assertEqual(report["blockers"], ["verified_workboard_runs_unavailable"])
        self.assertFalse(report["release_authorized"])
        self.assertFalse(report["written"])
        self.assertNotIn("private", json.dumps(report))
        self.assertEqual(len(calls), 3)
        for command in calls[1:]:
            self.assertIn("--verified-read", command)
            self.assertIn("--expect-url", command)

    def test_successful_probe_is_redacted_and_cannot_apply(self):
        from speculoos.workboard_recovery import collect_recovery
        case = VerifiedGatewayRunsReaderTests()
        case.setUp()
        _, calls, fake = case.responses()
        args = self.arguments("--probe-card", "card-1")
        with patch("speculoos.workboard_gateway_reader.subprocess.run", side_effect=fake):
            result = collect_recovery(args)
            args.apply = True
            self.assertEqual(collect_recovery(args)["status"], "blocked")
        self.assertEqual(len(calls), 5)
        self.assertEqual(result["status"], "ok")
        self.assertFalse(result["correlation_performed"])
        self.assertNotIn("card-1", json.dumps(result))
        self.assertNotIn("boot-1", json.dumps(result))

    def test_nonregular_receipts_never_block_or_read_content(self):
        import os
        import tempfile
        from speculoos.workboard_receipt import read_dispatch_intent
        from speculoos.worker_owner_export import PinnedOwnerExport

        original_open = os.open

        def checked_open(path, flags, **kwargs):
            # A regression must fail the test, not hang waiting for a FIFO writer.
            self.assertTrue(flags & os.O_NONBLOCK)
            self.assertTrue(flags & os.O_NOFOLLOW)
            return original_open(path, flags, **kwargs)

        with tempfile.TemporaryDirectory() as directory:
            fd = os.open(directory, os.O_DIRECTORY | os.O_RDONLY)
            try:
                fifo, folder = ("wb-" + value * 40 for value in ("a", "b"))
                for suffix in (".json", ".owner.json"):
                    os.mkfifo(os.path.join(directory, fifo + suffix), mode=0o600)
                    os.mkdir(folder + suffix, mode=0o700, dir_fd=fd)
                with patch.object(os, "open", side_effect=checked_open), patch.object(os, "pread") as read:
                    for run_id in (fifo, folder):
                        with self.subTest(run=run_id):
                            with self.assertRaisesRegex(PermissionError, "unsafe"):
                                read_dispatch_intent(directory_fd=fd, run_id=run_id)
                            with self.assertRaisesRegex(PermissionError, "unsafe"):
                                PinnedOwnerExport(fd, run_id, "a" * 64).verify()
                    read.assert_not_called()
            finally:
                os.close(fd)

    def test_missing_intent_never_contacts_gateway(self):
        from speculoos.workboard_recovery import collect_recovery
        args = self.arguments("--run-id", "wb-" + "1" * 40)
        with patch.object(VerifiedGatewayRunsReader, "read_card_runs_with_evidence") as read:
            self.assertEqual(collect_recovery(args)["status"], "blocked")
            read.assert_not_called()


if __name__ == "__main__":
    unittest.main()
