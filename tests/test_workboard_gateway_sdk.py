"""Exercise the actual SDK bridge against a local, isolated test module."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from speculoos.cli import build_parser
from speculoos.workboard_gateway_reader import VerifiedGatewayRunsReader
from speculoos.workboard_gateway_sdk import SDK_READ
from speculoos.workboard_recovery import collect_recovery
from tests import test_workboard_durable_correlation as correlation
from tests.test_workboard_gateway_reader import CONTAINER, IMAGE, STARTED, proof


def args(*extra: str):
    return build_parser().parse_args([
        "ritournelle", "recover", "--transport", "sdk", "--container", CONTAINER,
        "--image-id", IMAGE, "--json", *extra,
    ])


class SDKReaderTests(unittest.TestCase):
    def test_mixed_proofs_and_malformed_attempts_never_qualify(self):
        namespace = {"bootId": "boot-1", "namespace": "namespace-one"}
        for case in ("connection", "boot", "grant", "protocol", "missing", "nested", "count", "method"):
            with self.subTest(case=case):
                result = {"card": {"id": "card-1"}, "attempts": []}
                first = proof("gateway.workerNamespace.get", namespace)
                second = proof("workboard.cards.runs", result)
                for item in (first, second):
                    item["connection"]["protocol"] = True if case == "protocol" else 4
                    if case == "grant":
                        item["connection"]["auth"]["scopes"].append("operator.admin")
                if case == "connection":
                    second["connection"]["server"]["connId"] = "connection-2"
                if case == "method":
                    second["method"] = first["method"]
                if case == "missing":
                    del result["attempts"]
                if case == "nested":
                    result["attempts"] = [[]]
                if case == "count":
                    result["attempts"] = [{}] * 201
                reply = json.dumps({"namespace": first, "runs": second})
                command = args("--probe-card", "card-1", "--expected-boot", "other" if case == "boot" else "boot-1")
                with patch.object(VerifiedGatewayRunsReader, "_run",
                                  side_effect=[f"{IMAGE} healthy {STARTED}", reply]) as run:
                    report = collect_recovery(command)
                self.assertEqual(report["status"], "blocked")
                self.assertEqual(run.call_count, 2)
                self.assertFalse(report["written"])

    def test_unrecognized_sdk_diagnostics_are_not_public(self):
        with patch.object(VerifiedGatewayRunsReader, "_run", side_effect=[
            f"{IMAGE} healthy {STARTED}", '{"blocked":"private diagnostic"}',
        ]):
            report = collect_recovery(args("--probe-card", "card-1"))
        self.assertEqual(report["status"], "blocked")
        self.assertNotIn("private diagnostic", json.dumps(report))


# The real bridge imports only the public SDK. Its replacement here exports no
# transport and can only return data from the fixture directory.
_FIXTURE = r"""
import {appendFileSync, readFileSync} from "node:fs";
const {mode, runs} = JSON.parse(readFileSync("fixture.json","utf8"));
const record = row => appendFileSync("calls.jsonl", JSON.stringify(row) + "\n");
const ns = "gateway.workerNamespace.get", card = "workboard.cards.runs";
export class GatewayClient {
    constructor(options) {
        this.options = options;
        this.connected = true;
        record(options);
    }
    start() {
        const hello = {
            protocol: 4, server: {bootId: "boot-1", connId: "conn-1"},
            auth: {role: "operator", method: "device-token", scopes: ["operator.read"],
                   deviceToken: "fixture-private-value"},
            features: {methods: [ns, card]}
        };
        if (mode === "wrong-role") hello.auth.role = "node";
        if (mode === "none") hello.auth.method = "none";
        if (mode === "excess") hello.auth.scopes.push("operator.admin");
        if (mode === "duplicate") hello.auth.scopes.push("operator.read");
        if (mode === "missing-method") hello.features.methods.pop();
        if (mode === "bad-connection") hello.server.connId = "bad\nconnection";
        this.hello = hello;
        this.options.onHelloOk(hello);
    }
    async request(method, params) {
        record([method, params]);
        if (method === ns) {
            if (mode === "new-hello") this.options.onHelloOk(this.hello);
            if (mode === "close") this.options.onClose();
            return {bootId: mode === "drift" ? "boot-2" : "boot-1", namespace: "namespace-one"};
        }
        if (method !== card) throw new Error("unexpected method");
        if (mode === "locked") throw new Error("database is locked: fixture-private-value");
        if (mode === "other") throw new Error("fixture-private-value");
        if (mode === "replace") this.options.onHelloOk(this.hello);
        if (mode === "wrong-card") runs.card.id = "card-2";
        if (mode === "bad-attempt") runs.attempts = [null];
        return runs;
    }
    async stopAndWait() {
        record("stopped");
        if (mode === "stop-failed") throw new Error("fixture-private-value");
    }
}
"""


@unittest.skipUnless(shutil.which("node"), "Node is needed to qualify the container SDK program")
class SDKProgramTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        sdk = self.root / "node_modules" / "openclaw"
        sdk.mkdir(parents=True)
        (sdk / "package.json").write_text(json.dumps({
            "type": "module", "exports": {"./plugin-sdk/gateway-runtime": "./fixture.mjs"},
        }))
        (sdk / "fixture.mjs").write_text(_FIXTURE)
        self.node = shutil.which("node")
        self.calls = self.root / "calls.jsonl"
        self.output = []
        self.inspections = 0
        self.mode = "ok"
        self.runs = {"card": {"id": "card-1"}, "attempts": []}
        self.command = args("--probe-card", "card-1")

    def docker(self, command, *, program=None):
        if command[:2] == ["docker", "inspect"]:
            self.inspections += 1
            self.assertEqual(command[2], CONTAINER)
            return f"{IMAGE} healthy {STARTED}"
        self.assertEqual(command[:-2], [
            "docker", "exec", "-i", "-w", "/app", "-e", "NODE_DISABLE_COMPILE_CACHE=1",
            CONTAINER, "node", "--input-type=module", "-",
        ])
        self.assertEqual(program, SDK_READ)
        (self.root / "fixture.json").write_text(json.dumps({"mode": self.mode, "runs": self.runs}))
        completed = subprocess.run(
            [self.node, "--input-type=module", "-", *command[-2:]], input=program,
            text=True, capture_output=True, cwd=self.root, timeout=12,
            env={"PATH": os.defpath, "NODE_DISABLE_COMPILE_CACHE": "1"}, check=True,
        )
        self.output.append(completed.stdout)
        self.assertNotIn("fixture-private-value", completed.stdout + completed.stderr)
        return completed.stdout

    def test_authenticated_pair_uses_native_identity_and_no_mutating_methods(self):
        with patch.object(VerifiedGatewayRunsReader, "_run", side_effect=self.docker):
            report = collect_recovery(self.command)
        self.assertEqual(report["status"], "ok", report)
        self.assertTrue(report["transport_verified"])
        self.assertFalse(report["correlation_performed"])
        self.assertFalse(report["release_authorized"])
        self.assertEqual(self.inspections, 2)
        self.assertNotIn("boot-1", json.dumps(report))
        self.assertNotIn("card-1", json.dumps(report))
        self.assertEqual([json.loads(row) for row in self.calls.read_text().splitlines()], [
            {"url": "ws://127.0.0.1:18789", "clientName": "cli", "mode": "cli", "role": "operator",
             "scopes": ["operator.read"], "sharedStateMode": "read-only"},
            ["gateway.workerNamespace.get", {}], ["workboard.cards.runs", {"id": "card-1"}], "stopped",
        ])

    def test_proof_failures_close_without_fallback_or_further_requests(self):
        for expected, modes in [
            (0, ("wrong-role", "none", "excess", "duplicate", "missing-method", "bad-connection", "boot")),
            (1, ("drift", "close", "new-hello")),
            (2, ("replace", "wrong-card", "bad-attempt", "locked", "other", "stop-failed")),
        ]:
            for mode in modes:
                with self.subTest(mode=mode):
                    self.calls.unlink(missing_ok=True)
                    self.mode = mode
                    self.command.expected_boot = "boot-2" if mode == "boot" else "boot-1"
                    with patch.object(VerifiedGatewayRunsReader, "_run", side_effect=self.docker) as run:
                        report = collect_recovery(self.command)
                    self.assertEqual(report["status"], "blocked")
                    self.assertFalse(report["written"])
                    self.assertEqual(run.call_count, 2)
                    if mode == "locked":
                        self.assertEqual(report["blockers"], ["workboard_database_locked"])
                    rows = self.calls.read_text().splitlines()
                    self.assertEqual(len(rows), expected + 2)
                    self.assertEqual(json.loads(rows[-1]), "stopped")

    def test_retained_intent_and_real_journal_survive_sdk_lock_confirm_and_replay(self):
        project = correlation.WorkboardDurableCorrelationTests(
            "test_installed_gateway_reader_proves_transport_without_release",
        )
        self.addCleanup(project.doCleanups)
        project.setUp()
        self.runs = project.runs()
        command = args("--repo", str(project.repo), "--project", "project", "--expected-boot", "boot-1",
                       "--receipt-directory", str(project.receipt_directory.resolve()),
                       "--run-id", project.run_id, "--reservation-lease", project.reservation_lease_id)
        before = project.journal_path.read_bytes()
        with patch.object(VerifiedGatewayRunsReader, "_run", side_effect=self.docker):
            plan = collect_recovery(command)
            self.assertEqual(plan["status"], "planned", plan)
            command.apply = True
            command.confirmation = plan["confirmation"]
            self.mode = "locked"
            self.assertEqual(collect_recovery(command)["blockers"], ["workboard_database_locked"])
            self.assertEqual(project.journal_path.read_bytes(), before)
            self.mode = "ok"
            applied = collect_recovery(command)
            self.assertTrue(applied["written"], applied)
            committed = project.journal_path.read_bytes()
            self.assertEqual(collect_recovery(command)["status"], "replayed")
            self.assertEqual(project.journal_path.read_bytes(), committed)
        self.assertEqual(len(project.writer.dispatched), 1)
        self.assertFalse(applied["worker_output_admitted"])
        self.assertFalse(applied["release_authorized"])
        self.assertFalse(applied["redispatch_performed"])
        self.assertNotIn("boot-1", json.dumps(applied))
