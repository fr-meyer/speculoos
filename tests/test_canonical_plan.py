from __future__ import annotations

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

import yaml

from speculoos.canonical_plan import validate_canonical_plan


class CanonicalPlanValidationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = Path(__file__).resolve().parents[1]
        self.head = subprocess.run(
            ["git", "-C", str(self.repo), "rev-parse", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

    def _bundle(self) -> tuple[tempfile.TemporaryDirectory[str], dict[str, Path]]:
        temp = tempfile.TemporaryDirectory(dir=self.repo)
        root = Path(temp.name)
        shutil.copytree(self.repo / ".speculoos", root / ".speculoos")
        manifest_path = root / ".speculoos/manifest.yaml"
        manifest = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
        manifest["canonical_task"] = "autonomy-parallel-plan-v2"
        manifest["current_task"] = "autonomy-parallel-plan-v2"
        manifest["current_task_metadata"] = ".speculoos/tasks/autonomy-parallel-plan-v2.yaml"
        manifest_path.write_text(
            yaml.safe_dump(manifest, sort_keys=False), encoding="utf-8"
        )
        subprocess.run(["git", "-C", str(root), "init", "-q"], check=True)
        subprocess.run(["git", "-C", str(root), "config", "user.name", "Canonical Tests"], check=True)
        subprocess.run(["git", "-C", str(root), "config", "user.email", "canonical-tests@example.invalid"], check=True)
        subprocess.run(["git", "-C", str(root), "add", ".speculoos"], check=True)
        subprocess.run(["git", "-C", str(root), "commit", "-qm", "test canonical bundle"], check=True)
        self.test_repo = root
        self.test_head = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        paths: dict[str, Path] = {}
        for label, source in {
            "fresque": ".speculoos/fresques/speculoos-autonomous-project-loop.yaml",
            "feuilleton": ".speculoos/feuilletons/speculoos-autonomous-project-loop.yaml",
            "croquis": ".speculoos/croquis/autonomy-parallel-plan-v2.yaml",
            "task": ".speculoos/tasks/autonomy-parallel-plan-v2.yaml",
            "manifest": ".speculoos/manifest.yaml",
            "surface": ".speculoos/surfaces/github.yaml",
        }.items():
            paths[label] = Path(source)
        return temp, paths

    def _run(self, paths: dict[str, Path], **overrides: Any) -> dict[str, Any]:
        kwargs = {f"{key}_file": str(path) for key, path in paths.items()}
        kwargs.update(overrides)
        return validate_canonical_plan(self.test_repo, expected_head=self.test_head, **kwargs)

    def _commit_test_changes(self) -> None:
        subprocess.run(["git", "-C", str(self.test_repo), "add", ".speculoos"], check=True)
        subprocess.run(["git", "-C", str(self.test_repo), "commit", "-qm", "test canonical mutation"], check=True)
        self.test_head = subprocess.run(
            ["git", "-C", str(self.test_repo), "rev-parse", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

    def _load(self, path: Path) -> dict[str, Any]:
        return yaml.safe_load((self.test_repo / path).read_text(encoding="utf-8"))

    def _dump(self, path: Path, payload: dict[str, Any]) -> None:
        (self.test_repo / path).write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")

    def test_external_expected_head_authorizes_missing_publication_metadata(self) -> None:
        temp, paths = self._bundle()
        self.addCleanup(temp.cleanup)
        report = self._run(paths)
        self.assertEqual(report["status"], "ok", report["blockers"])
        self.assertTrue(any(check["name"] == "publication_metadata_consistency" and "external --expected-head authority" in check["detail"] for check in report["checks"]))

    def test_idle_manifest_rejects_stale_explicit_task_bundle(self) -> None:
        temp, paths = self._bundle()
        self.addCleanup(temp.cleanup)
        manifest = self._load(paths["manifest"])
        manifest["canonical_task"] = None
        manifest["current_task"] = None
        manifest["current_task_metadata"] = None
        self._dump(paths["manifest"], manifest)
        self._commit_test_changes()
        report = self._run(paths)
        self.assertEqual(report["status"], "blocked")
        self.assertIn("Croquis task_id and manifest canonical_task diverge", report["blockers"])
        self.assertIn("canonical task metadata id does not match manifest canonical_task", report["blockers"])

    def test_custom_artifact_paths_match_task_metadata(self) -> None:
        temp, paths = self._bundle()
        self.addCleanup(temp.cleanup)
        custom_fresque = Path(".speculoos/custom/fresque.yaml")
        custom_feuilleton = Path(".speculoos/custom/feuilleton.yaml")
        (self.test_repo / custom_fresque).parent.mkdir(parents=True)
        shutil.move(self.test_repo / paths["fresque"], self.test_repo / custom_fresque)
        shutil.move(self.test_repo / paths["feuilleton"], self.test_repo / custom_feuilleton)
        task = self._load(paths["task"])
        task["write_paths"] = [
            custom_fresque.as_posix(),
            custom_feuilleton.as_posix(),
        ]
        self._dump(paths["task"], task)
        paths["fresque"] = custom_fresque
        paths["feuilleton"] = custom_feuilleton
        self._commit_test_changes()
        report = self._run(paths)
        self.assertEqual(report["status"], "ok", report["blockers"])

    def test_stale_expected_head_fails_closed(self) -> None:
        temp, paths = self._bundle()
        self.addCleanup(temp.cleanup)
        report = validate_canonical_plan(
            self.repo,
            expected_head="0" * 40,
            **{f"{key}_file": str(path) for key, path in paths.items()},
        )
        self.assertEqual(report["status"], "blocked")
        self.assertTrue(any("--expected-head" in blocker or "HEAD does not match" in blocker for blocker in report["blockers"]))

    def test_dependency_parity_divergence_is_blocked(self) -> None:
        temp, paths = self._bundle()
        self.addCleanup(temp.cleanup)
        payload = self._load(paths["feuilleton"])
        payload["episodes"][1]["dependencies"] = ["missing-episode"]
        self._dump(paths["feuilleton"], payload)
        self._commit_test_changes()
        report = self._run(paths)
        self.assertIn("Fresque and Feuilleton dependency edges diverge", report["blockers"])

    def test_feuilleton_episode_ids_must_be_unique(self) -> None:
        temp, paths = self._bundle()
        self.addCleanup(temp.cleanup)
        payload = self._load(paths["feuilleton"])
        payload["episodes"][1]["id"] = payload["episodes"][0]["id"]
        self._dump(paths["feuilleton"], payload)
        self._commit_test_changes()
        report = self._run(paths)
        self.assertIn("canonical Feuilleton episode ids must be unique and non-empty", report["blockers"])

    def test_feuilleton_episode_ids_must_be_non_empty(self) -> None:
        temp, paths = self._bundle()
        self.addCleanup(temp.cleanup)
        payload = self._load(paths["feuilleton"])
        payload["episodes"][0]["id"] = ""
        self._dump(paths["feuilleton"], payload)
        self._commit_test_changes()
        report = self._run(paths)
        self.assertIn("canonical Feuilleton episode ids must be unique and non-empty", report["blockers"])

    def test_lifecycle_prerequisite_cannot_be_removed(self) -> None:
        temp, paths = self._bundle()
        self.addCleanup(temp.cleanup)
        payload = self._load(paths["fresque"])
        integration = next(item for item in payload["tasks"] if item["id"] == "integration-closeout-advance-v1")
        integration["depends_on"] = [item for item in integration["depends_on"] if item != "reprise-execute-v1"]
        self._dump(paths["fresque"], payload)
        self._commit_test_changes()
        report = self._run(paths)
        self.assertTrue(any("lifecycle ordering" in blocker for blocker in report["blockers"]))

    def test_public_data_scan_rejects_host_paths(self) -> None:
        temp, paths = self._bundle()
        self.addCleanup(temp.cleanup)
        payload = self._load(paths["croquis"])
        payload["read_paths"] = ["/home/private/transcript.txt"]
        self._dump(paths["croquis"], payload)
        self._commit_test_changes()
        report = self._run(paths)
        self.assertTrue(any("canonical artifacts contain private-path" in blocker for blocker in report["blockers"]))

    def test_public_data_scan_rejects_secret_keys(self) -> None:
        temp, paths = self._bundle()
        self.addCleanup(temp.cleanup)
        payload = self._load(paths["croquis"])
        payload["publish"] = {"password": "hunter2", "API_KEY": "value", "access_token": "value"}
        self._dump(paths["croquis"], payload)
        self._commit_test_changes()
        report = self._run(paths)
        self.assertTrue(any("croquis:root.publish.password" in blocker for blocker in report["blockers"]))

    def test_public_data_scan_rejects_windows_host_paths(self) -> None:
        temp, paths = self._bundle()
        self.addCleanup(temp.cleanup)
        payload = self._load(paths["croquis"])
        payload["read_paths"] = [r"C:\Users\Franck\transcript.txt"]
        self._dump(paths["croquis"], payload)
        self._commit_test_changes()
        report = self._run(paths)
        self.assertTrue(any("croquis:root.read_paths[0]" in blocker for blocker in report["blockers"]))

    def test_git_execution_error_fails_closed_without_traceback(self) -> None:
        temp, paths = self._bundle()
        self.addCleanup(temp.cleanup)
        with mock.patch("speculoos.canonical_plan.subprocess.run", side_effect=FileNotFoundError("git")):
            report = self._run(paths)
        self.assertEqual(report["status"], "blocked")
        self.assertTrue(any("checked-out HEAD does not match --expected-head: unknown" in blocker for blocker in report["blockers"]))
        self.assertTrue(any(check["name"] == "git_head_provenance" and check["detail"] == "unknown" for check in report["checks"]))

    def test_artifact_provenance_rejects_modified_tracked_file(self) -> None:
        temp, paths = self._bundle()
        self.addCleanup(temp.cleanup)
        payload = self._load(paths["croquis"])
        payload["description"] = "modified after checkout"
        self._dump(paths["croquis"], payload)
        report = self._run(paths)
        self.assertTrue(any("croquis path content does not match expected HEAD" in blocker for blocker in report["blockers"]))

    def test_artifact_provenance_rejects_untracked_file(self) -> None:
        temp, paths = self._bundle()
        self.addCleanup(temp.cleanup)
        untracked = self.test_repo / "untracked.yaml"
        shutil.copy2(self.test_repo / paths["croquis"], untracked)
        paths["croquis"] = untracked.relative_to(self.test_repo)
        report = self._run(paths)
        self.assertTrue(any("croquis path is not a tracked blob" in blocker for blocker in report["blockers"]))

    def test_artifact_provenance_rejects_symlink(self) -> None:
        temp, paths = self._bundle()
        self.addCleanup(temp.cleanup)
        symlink = self.test_repo / "symlink.yaml"
        symlink.symlink_to(self.test_repo / paths["croquis"])
        paths["croquis"] = symlink.relative_to(self.test_repo)
        with mock.patch("speculoos.canonical_plan._sha256", wraps=__import__("speculoos.canonical_plan", fromlist=["_sha256"])._sha256) as hashed:
            report = self._run(paths)
        self.assertNotIn(symlink, [call.args[0] for call in hashed.call_args_list])
        self.assertTrue(any("croquis path must not be a symlink" in blocker for blocker in report["blockers"]))

    def test_artifact_provenance_rejects_out_of_repository_file(self) -> None:
        temp, paths = self._bundle()
        self.addCleanup(temp.cleanup)
        with tempfile.TemporaryDirectory() as outside_dir:
            outside = Path(outside_dir) / "outside.yaml"
            shutil.copy2(self.test_repo / paths["croquis"], outside)
            paths["croquis"] = outside
            with mock.patch("speculoos.canonical_plan._sha256", wraps=__import__("speculoos.canonical_plan", fromlist=["_sha256"])._sha256) as hashed:
                report = self._run(paths)
            self.assertNotIn(outside, [call.args[0] for call in hashed.call_args_list])
        self.assertTrue(any("croquis path must stay inside the repository" in blocker for blocker in report["blockers"]))

    def test_malformed_task_collection_fails_closed(self) -> None:
        temp, paths = self._bundle()
        self.addCleanup(temp.cleanup)
        payload = self._load(paths["fresque"])
        payload["tasks"] = 1
        self._dump(paths["fresque"], payload)
        self._commit_test_changes()
        report = self._run(paths)
        self.assertEqual(report["status"], "blocked")
        self.assertIn("canonical Fresque tasks must be a list", report["blockers"])

    def test_malformed_publication_metadata_fails_closed(self) -> None:
        temp, paths = self._bundle()
        self.addCleanup(temp.cleanup)
        payload = self._load(paths["manifest"])
        payload["surfaces"]["github_pull_request"] = []
        self._dump(paths["manifest"], payload)
        self._commit_test_changes()
        report = self._run(paths)
        self.assertEqual(report["status"], "blocked")
        self.assertIn("manifest.surfaces.github_pull_request must be a mapping", report["blockers"])

    def test_invalid_utf8_fails_closed(self) -> None:
        temp, paths = self._bundle()
        self.addCleanup(temp.cleanup)
        target = self.test_repo / paths["croquis"]
        target.write_bytes(b"description: \xff\n")
        self._commit_test_changes()
        report = self._run(paths)
        self.assertEqual(report["status"], "blocked")
        self.assertTrue(any("cannot read croquis" in blocker for blocker in report["blockers"]))

    def test_verified_artifacts_use_one_snapshot_for_parse_and_hash(self) -> None:
        temp, paths = self._bundle()
        self.addCleanup(temp.cleanup)
        read_bytes_impl = Path.read_bytes
        with mock.patch("pathlib.Path.read_bytes", autospec=True, side_effect=read_bytes_impl) as read_bytes:
            report = self._run(paths)
        self.assertEqual(report["status"], "ok", report["blockers"])
        self.assertEqual(read_bytes.call_count, len(paths))

    def test_fact_hash_read_error_fails_closed(self) -> None:
        temp, paths = self._bundle()
        self.addCleanup(temp.cleanup)
        with mock.patch("speculoos.canonical_plan._sha256", side_effect=OSError("file disappeared")):
            report = self._run(paths)
        self.assertEqual(report["status"], "blocked")
        self.assertTrue(any("cannot hash fresque" in blocker for blocker in report["blockers"]))

    def test_publication_metadata_head_mismatch_is_blocked(self) -> None:
        temp, paths = self._bundle()
        self.addCleanup(temp.cleanup)
        payload = self._load(paths["manifest"])
        payload["surfaces"]["github_pull_request"]["head_sha"] = "1" * 40
        self._dump(paths["manifest"], payload)
        self._commit_test_changes()
        report = self._run(paths)
        self.assertTrue(any("publication metadata head_sha is stale" in blocker for blocker in report["blockers"]))

    def test_public_data_scan_rejects_secret_like_comment(self) -> None:
        temp, paths = self._bundle()
        self.addCleanup(temp.cleanup)
        manifest = self.test_repo / paths["manifest"]
        manifest.write_text(manifest.read_text(encoding="utf-8") + "\n# password: hunter2\n", encoding="utf-8")
        self._commit_test_changes()
        report = self._run(paths)
        self.assertTrue(any("canonical artifacts contain private-path or secret-like values" in blocker for blocker in report["blockers"]))

    def test_public_data_scan_rejects_secret_like_duplicate_mapping_entry(self) -> None:
        temp, paths = self._bundle()
        self.addCleanup(temp.cleanup)
        manifest = self.test_repo / paths["manifest"]
        manifest.write_text(manifest.read_text(encoding="utf-8") + "\nsecret: hunter2\nsecret: public\n", encoding="utf-8")
        self._commit_test_changes()
        report = self._run(paths)
        self.assertTrue(any("canonical artifacts contain private-path or secret-like values" in blocker for blocker in report["blockers"]))


if __name__ == "__main__":
    unittest.main()
