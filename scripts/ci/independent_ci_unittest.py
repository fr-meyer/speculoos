#!/usr/bin/env python3
"""Execute real unittest discovery and emit JUnit plus scoped local evidence.

This is a test executor, NOT a sandbox, attestation signer or hosted CI publisher.
CLI execution is restricted to explicit trusted-local development. C04 must bind
untrusted CI execution to a qualified permissionless runtime before activation.
"""
from __future__ import annotations
import argparse
import importlib
import io
import json
from pathlib import Path
import sys
import time
import unittest
import xml.etree.ElementTree as ET


class RecordingResult(unittest.TextTestResult):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.cases = []

    def addSuccess(self, test):
        super().addSuccess(test)
        self.cases.append((test.id(), "success", ""))

    def addFailure(self, test, error):
        super().addFailure(test, error)
        self.cases.append((test.id(), "failure", self._exc_info_to_string(error, test)))

    def addError(self, test, error):
        super().addError(test, error)
        self.cases.append((test.id(), "error", self._exc_info_to_string(error, test)))

    def addSkip(self, test, reason):
        super().addSkip(test, reason)
        self.cases.append((test.id(), "skipped", str(reason)))

    def addUnexpectedSuccess(self, test):
        super().addUnexpectedSuccess(test)
        self.cases.append((test.id(), "failure", "unexpected success"))

    def addExpectedFailure(self, test, error):
        super().addExpectedFailure(test, error)
        self.cases.append((test.id(), "skipped", "expected failure"))


def run_suite(candidate: Path, start: str, pattern: str, output: Path, minimum_tests: int) -> dict:
    candidate = candidate.resolve()
    directory = (candidate / start).resolve()
    if not directory.is_relative_to(candidate) or not directory.is_dir():
        raise ValueError("test directory must exist beneath candidate")
    if type(minimum_tests) is not int or minimum_tests < 1:
        raise ValueError("a positive test floor is required")
    if not pattern.endswith(".py") or "/" in pattern or chr(92) in pattern:
        raise ValueError("test pattern must be a Python file glob, not a path")
    # Match normal project-root unittest discovery even under python -I.
    # The caller must already trust/isolate this candidate; this is not a sandbox.
    sys.path.insert(0, str(candidate))
    sys.path.insert(0, str(candidate / "src"))
    importlib.invalidate_caches()
    suite = unittest.defaultTestLoader.discover(str(directory), pattern=pattern)
    stream = io.StringIO()
    began = time.monotonic()
    result = unittest.TextTestRunner(stream=stream, verbosity=2, resultclass=RecordingResult).run(suite)
    duration = time.monotonic() - began
    # unittest may count skipped tests as run; skipped tests never meet our floor.
    executed = result.testsRun - len(result.skipped) - len(result.expectedFailures)
    passed = result.wasSuccessful() and executed >= minimum_tests
    report = {"schema_version": "local-test-execution/v1", "status": "passed" if passed else "blocked", "evidence_kind": "local_test_execution", "independent_hosted_ci": False, "tests_discovered": result.testsRun, "tests_executed": executed, "tests_skipped": len(result.skipped), "failures": len(result.failures), "errors": len(result.errors), "minimum_tests": minimum_tests, "duration_seconds": duration}
    output.mkdir(parents=True, exist_ok=True)
    root = ET.Element("testsuite", name="unittest", tests=str(result.testsRun), failures=str(len(result.failures) + len(result.unexpectedSuccesses)), errors=str(len(result.errors)), skipped=str(len(result.skipped) + len(result.expectedFailures)), time=f"{duration:.6f}")
    for name, status, detail in result.cases:
        case = ET.SubElement(root, "testcase", name=name)
        if status != "success":
            ET.SubElement(case, status).text = detail
    ET.ElementTree(root).write(output / "junit.xml", encoding="utf-8", xml_declaration=True)
    (output / "summary.json").write_text(json.dumps(report, indent=2) + chr(10))
    (output / "unittest.log").write_text(stream.getvalue())
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trusted-local", action="store_true", help="local developer tests only; never use as CI runtime qualification")
    parser.add_argument("--candidate", required=True, type=Path)
    parser.add_argument("--start", default="tests")
    parser.add_argument("--pattern", default="test_*.py")
    parser.add_argument("--minimum-tests", required=True, type=int)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    if not args.trusted_local:
        parser.error("CI runtime binding is not qualified: C04 authority is required; no candidate execution")
    result = run_suite(args.candidate, args.start, args.pattern, args.output, args.minimum_tests)
    print(json.dumps(result))
    return 0 if result["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
