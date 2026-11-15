"""Release validation and rollout failure contracts."""

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from deploy import IMAGE_GROUPS, PLATFORM, ReleaseError, deploy, manifest, project_lock, save


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.state = Path(self.temp.name)
        self.current = self.release("a")
        self.candidate = self.release("b")
        self.args = SimpleNamespace(
            manifest=self.state / "candidate.json",
            project="atlas-test",
            preflight=False,
            rollback=False,
            timeout=5,
        )
        self.args.manifest.write_text(json.dumps(self.candidate))
        (self.state / "current.json").write_text(json.dumps(self.current))

    @staticmethod
    def release(letter):
        return {
            "version": 1,
            "platform": PLATFORM,
            "commit": letter * 40,
            "public_api_url": "/api/atlas",
            "schema": "0012_research_leases",
            "images": {
                role: f"localhost:5000/atlas-{role}@sha256:{letter * 64}" for role in IMAGE_GROUPS
            },
        }

    def test_requires_complete_digest_set_and_public_url(self):
        for key, value in (("public_api_url", ""), ("images", {"web": "atlas:latest"})):
            self.args.manifest.write_text(json.dumps({**self.candidate, key: value}))
            with self.assertRaises(ReleaseError):
                manifest(self.args.manifest)

    def test_missing_image_stops_before_enumerating_or_stopping_target(self):
        with patch("deploy.Compose") as compose:
            target = compose.return_value
            target.preflight.side_effect = ReleaseError("Image pull failed before rollout")
            with self.assertRaisesRegex(ReleaseError, "Image pull"):
                deploy(self.args, self.state)
            target.call.assert_not_called()

    def test_failed_migration_and_failed_candidate_readiness_restart_old_release(self):
        for stage in ("Candidate migration failed", "Candidate services failed readiness"):
            with (
                self.subTest(stage=stage),
                patch("deploy.Compose") as compose,
                patch("deploy.run") as run,
            ):
                candidate, previous = Mock(), Mock()
                compose.side_effect = [candidate, previous]
                run.return_value = subprocess.CompletedProcess([], 0, stdout=b"atlas-db")
                candidate.call.return_value = b"atlas-api"
                candidate.revision.return_value = previous.revision.return_value = self.current[
                    "schema"
                ]
                if "migration" in stage:

                    def fail(label, *_args, expected=stage, **_kwargs):
                        if label == expected:
                            raise ReleaseError(label)
                        return b"atlas-api"

                    candidate.call.side_effect = fail
                else:
                    candidate.start.side_effect = ReleaseError(stage)
                with self.assertRaisesRegex(ReleaseError, stage):
                    deploy(self.args, self.state)
                previous.start.assert_called_once_with(self.args)
                self.assertEqual(manifest(self.state / "current.json"), self.current)

    def test_backup_manifest_write_failure_restarts_previous_release(self):
        with (
            patch("deploy.Compose") as compose,
            patch("deploy.run") as run,
            patch("deploy.save", side_effect=OSError("disk full")),
        ):
            candidate, previous = Mock(), Mock()
            compose.side_effect = [candidate, previous]
            run.return_value = subprocess.CompletedProcess([], 0, stdout=b"container-id")
            candidate.call.return_value = b"atlas-api"
            previous.revision.return_value = self.current["schema"]
            with self.assertRaisesRegex(OSError, "disk full"):
                deploy(self.args, self.state)
            previous.start.assert_called_once_with(self.args)
            candidate.start.assert_not_called()
            self.assertEqual(manifest(self.state / "current.json"), self.current)

    def test_current_manifest_publication_participates_in_rollout(self):
        for write_fails, schema_changes in ((True, False), (True, True), (False, False)):
            with (
                self.subTest(write_fails=write_fails, schema_changes=schema_changes),
                patch("deploy.Compose") as compose,
                patch("deploy.run") as run,
            ):
                current_path = self.state / "current.json"
                save(current_path, self.current)
                release = dict(self.candidate)
                if schema_changes:
                    release["schema"] = "0013_next"
                save(self.args.manifest, release)
                candidate, previous = Mock(), Mock()
                compose.side_effect = [candidate, previous]
                run.return_value = subprocess.CompletedProcess([], 0, stdout=b"atlas-db")
                candidate.call.return_value = b"atlas-api"
                candidate.revision.return_value = release["schema"]
                previous.revision.return_value = self.current["schema"]

                def publish(
                    path,
                    value,
                    current_path=current_path,
                    candidate=candidate,
                    write_fails=write_fails,
                ):
                    if path == current_path:
                        candidate.verify_running.assert_called_once()
                        if write_fails:
                            raise OSError("disk full")
                    save(path, value)

                with patch("deploy.save", side_effect=publish), patch("sys.stderr") as stderr:
                    if write_fails:
                        with self.assertRaisesRegex(ReleaseError, "Could not save"):
                            deploy(self.args, self.state)
                        candidate.call.assert_called_with(
                            "Could not stop failed candidate",
                            "stop",
                            "web",
                            "api",
                            "worker",
                            "indexer",
                            "recovery",
                            "research-worker",
                        )
                        self.assertEqual(manifest(current_path), self.current)
                        if schema_changes:
                            previous.start.assert_not_called()
                            stderr.write.assert_any_call(
                                "Automatic recovery stopped: Database restore required"
                            )
                        else:
                            previous.start.assert_called_once_with(self.args)
                    else:
                        deploy(self.args, self.state)
                        self.assertEqual(manifest(current_path), release)
                        previous.start.assert_not_called()
                        commands = [call.args[1] for call in candidate.call.call_args_list]
                        self.assertNotIn("stop", commands)

    def test_project_lock_conflict_does_not_release_owner_lock(self):
        env = {}
        image = self.candidate["images"]["api"]
        with patch("deploy.run") as run:
            run.side_effect = [
                subprocess.CompletedProcess([], 0, stdout=b"owner-id"),
                ReleaseError("Project already locked"),
                subprocess.CompletedProcess([], 0),
            ]
            with project_lock(self.args.project, image, env):
                with self.assertRaisesRegex(ReleaseError, "already locked"):
                    with project_lock(self.args.project, image, env):
                        self.fail("Concurrent project lock acquired")
                self.assertEqual(run.call_count, 2)
            self.assertEqual(run.call_args_list[0].args[0], run.call_args_list[1].args[0])
            self.assertEqual(run.call_args.args[0], ["docker", "rm", "owner-id"])


if __name__ == "__main__":
    unittest.main()
