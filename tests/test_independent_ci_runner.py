import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
RUNNER = ROOT / "scripts/ci/independent_ci_unittest.py"


class IndependentCiRunnerTests(unittest.TestCase):
    def run_fixture(self, content, minimum=1, explicit_local=True):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        (root / "tests").mkdir()
        (root / "tests/__init__.py").write_text("")
        (root / "tests/helper.py").write_text("VALUE = 42" + chr(10))
        (root / "tests/test_sample.py").write_text(content)
        output = root / "results"
        command = [sys.executable, "-I", str(RUNNER), "--candidate", str(root), "--minimum-tests", str(minimum), "--output", str(output)]
        if explicit_local:
            command.append("--trusted-local")
        process = subprocess.run(command, capture_output=True, text=True, timeout=10)
        summary = json.loads((output / "summary.json").read_text()) if (output / "summary.json").exists() else None
        return process, summary, output

    def test_existing_style_unittest_tests_really_execute_and_emit_junit(self):
        process, summary, output = self.run_fixture("import unittest\nclass T(unittest.TestCase):\n def test_one(self): self.assertEqual(2+2,4)\n def test_two(self): self.assertTrue(True)\n", minimum=2)
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertEqual(summary["tests_executed"], 2)
        self.assertFalse(summary["independent_hosted_ci"])
        self.assertEqual(ET.parse(output / "junit.xml").getroot().attrib["tests"], "2")

    def test_isolated_discovery_retains_project_root_sibling_imports(self):
        content = "import unittest" + chr(10) + "from tests.helper import VALUE" + chr(10) + "class T(unittest.TestCase):" + chr(10) + " def test_value(self): self.assertEqual(VALUE,42)" + chr(10)
        process, summary, _ = self.run_fixture(content)
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertEqual(summary["tests_executed"], 1)

    def test_zero_tests_is_blocked_not_a_silent_empty_discovery(self):
        process, summary, _ = self.run_fixture("# no tests\n")
        self.assertEqual(process.returncode, 1)
        self.assertEqual(summary["tests_executed"], 0)
        self.assertEqual(summary["status"], "blocked")

    def test_failed_and_all_skipped_suites_do_not_turn_green(self):
        for content in ("import unittest\nclass T(unittest.TestCase):\n def test_bad(self): self.fail('fixture failure')\n", "import unittest\nclass T(unittest.TestCase):\n @unittest.skip('fixture only')\n def test_skip(self): pass\n"):
            with self.subTest(content=content):
                process, summary, _ = self.run_fixture(content)
                self.assertEqual(process.returncode, 1)
                self.assertEqual(summary["status"], "blocked")

    def test_missing_qualified_ci_binding_cannot_execute_a_candidate_by_default(self):
        process, summary, output = self.run_fixture("raise AssertionError('must never execute')\n", explicit_local=False)
        self.assertNotEqual(process.returncode, 0)
        self.assertIsNone(summary)
        self.assertFalse(output.exists())
        self.assertIn("CI runtime binding is not qualified", process.stderr)


if __name__ == "__main__":
    unittest.main()
