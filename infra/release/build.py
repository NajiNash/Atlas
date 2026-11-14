"""Build each Atlas image once and record the registry digests."""

import argparse
import json
import re
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from deploy import IMAGE_GROUPS, PLATFORM, ROOT


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("registry", help="Image prefix, e.g. ghcr.io/najinash/atlas")
    parser.add_argument("output", type=Path)
    parser.add_argument("--oci-label", default="https://github.com/NajiNash/Atlas")
    args = parser.parse_args()
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    if subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT, text=True).strip():
        parser.error("Build from a clean checkout")
    images = {}
    with TemporaryDirectory() as tmp:
        metadata = Path(tmp) / "build.json"
        for role in IMAGE_GROUPS:
            file = "embedding" if role == "inference" else role
            file = "postgres" if role == "db" else file
            repo = f"{args.registry}-{role}"
            command = [
                "docker",
                "buildx",
                "build",
                "--platform",
                PLATFORM,
                "--push",
                "--file",
                f"infra/{file}.Dockerfile",
                "--tag",
                f"{repo}:{commit}",
                "--label",
                f"org.opencontainers.image.revision={commit}",
                "--label",
                f"org.opencontainers.image.source={args.oci_label}",
                "--metadata-file",
                str(metadata),
            ]
            if role == "web":
                command += [
                    "--target",
                    "production",
                    "--build-arg",
                    "NEXT_PUBLIC_API_URL=/api/atlas",
                ]
            subprocess.run([*command, "."], cwd=ROOT, check=True)
            digest = json.loads(metadata.read_text())["containerimage.digest"]
            if not re.fullmatch(r"sha256:[a-f0-9]{64}", digest):
                raise ValueError(f"Registry did not report a digest for {role}")
            images[role] = f"{repo}@{digest}"
    args.output.write_text(
        json.dumps(
            {
                "version": 1,
                "commit": commit,
                "platform": PLATFORM,
                "public_api_url": "/api/atlas",
                "schema": "0012_research_leases",
                "images": images,
            },
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    main()
