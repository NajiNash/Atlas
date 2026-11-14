"""Release validation and rollout failure contracts."""

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from deploy import IMAGE_GROUPS, PLATFORM, ReleaseError, deploy, manifest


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


if __name__ == "__main__":
    unittest.main()
