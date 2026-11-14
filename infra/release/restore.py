"""Verify and restore a release backup to an empty, disposable recovery target."""

import argparse
import hashlib
import json
import sys
import tarfile
from pathlib import Path, PurePosixPath

from deploy import Compose, ReleaseError, manifest, require


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("backup", type=Path)
    parser.add_argument("--project", required=True)
    parser.add_argument("--env-file", required=True, type=Path)
    args = parser.parse_args()
    args.profile = []
    require(args.project.startswith("atlas-restore-"), "Use a fresh atlas-restore-* project")
    release = manifest(args.backup / "manifest.json")
    target = Compose(args, release)
    target.preflight(release)
    expected = json.loads((args.backup / "backup.json").read_text())
    for name in ("database.dump", "sources.tar"):
        with (args.backup / name).open("rb") as handle:
            require(
                hashlib.file_digest(handle, "sha256").hexdigest() == expected[name],
                f"Backup checksum mismatch for {name}",
            )
    with tarfile.open(args.backup / "sources.tar") as archive:
        for item in archive:
            path = PurePosixPath(item.name)
            require(
                not path.is_absolute()
                and ".." not in path.parts
                and (item.isfile() or item.isdir()),
                "Unsafe source archive member",
            )
    from deploy import run

    require(
        not target.call("Could not check restore target", "ps", "-aq", capture=True).strip()
        and not run(
            [
                "docker",
                "volume",
                "ls",
                "-q",
                "--filter",
                f"label=com.docker.compose.project={args.project}",
            ],
            "Could not check restore volumes",
            capture_output=True,
        ).stdout.strip(),
        "Restore target already exists",
    )
    target.call(
        "Restore database did not start",
        "up",
        "-d",
        "--wait",
        "--wait-timeout",
        "90",
        "--no-build",
        "db",
        "redis",
    )
    with (args.backup / "database.dump").open("rb") as handle:
        target.call(
            "Database restore failed",
            "exec",
            "-T",
            "db",
            "sh",
            "-ec",
            'pg_restore --exit-on-error --single-transaction -U "$POSTGRES_USER" -d "$POSTGRES_DB"',
            stdin=handle,
        )
    with (args.backup / "sources.tar").open("rb") as handle:
        target.call(
            "Source restore failed",
            "run",
            "--rm",
            "--no-deps",
            "-T",
            "api",
            "tar",
            "-C",
            "/data/sources",
            "-xf",
            "-",
            stdin=handle,
        )
    require(target.revision() == release["schema"], "Restored schema differs from backup")
    print("Restored database and source files. Adopt the target with the backup manifest.")


if __name__ == "__main__":
    try:
        main()
    except (ReleaseError, OSError, ValueError, KeyError) as error:
        print(
            str(error) if isinstance(error, ReleaseError) else "Could not validate backup",
            file=sys.stderr,
        )
        sys.exit(1)
