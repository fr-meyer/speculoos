"""Run the public regression suites inside an isolated Linux test container.

Results are for the normal GitHub check only. This script cannot issue trusted
CI receipts, dispatch a reviewer, or authorize a merge.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
# Focused modules count toward the full suite and have separate minimums.
FLOORS = {
    "all": 1340,
    "test_request_review": 15,
    "test_pullfrog_review_transition": 4,
}


class PublicResult(unittest.TextTestResult):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.passed = {key: 0 for key in FLOORS}

    def addSuccess(self, test):
        super().addSuccess(test)
        self.passed["all"] += 1
        module = type(test).__module__.rsplit(".", 1)[-1]
        if module in FLOORS and module != "all":
            self.passed[module] += 1

    def meets_requirements(self):
        return (
            self.wasSuccessful()
            and self.testsRun == self.passed["all"]
            and not self.skipped
            and not self.expectedFailures
            and all(self.passed[key] >= floor for key, floor in FLOORS.items())
        )


def main():
    sys.path[:0] = [str(ROOT / "src"), str(ROOT)]
    suite = unittest.TestLoader().discover(str(ROOT / "tests"))
    result = unittest.TextTestRunner(verbosity=0, resultclass=PublicResult).run(suite)
    for group, required in FLOORS.items():
        print(f"{group} passed {result.passed[group]} tests (minimum {required})")
    return 0 if result.meets_requirements() else 1


if __name__ == "__main__":
    raise SystemExit(main())
