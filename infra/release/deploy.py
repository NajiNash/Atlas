"""Deploy an Atlas digest manifest to a single Docker Compose host."""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tarfile
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
PLATFORM = "linux/amd64"
IMAGE_GROUPS = {
    "api": ("api", "migrate", "worker", "recovery", "indexer", "research-worker"),
    "web": ("web",),
    "db": ("db",),
    "inference": ("embedding", "reranker"),
}


class ReleaseError(Exception):
    pass


def require(condition, message):
    if not condition:
        raise ReleaseError(message)


def manifest(path):
    result = json.loads(path.read_text())
    require(
        result.get("version") == 1
        and result.get("platform") == PLATFORM
        and result.get("public_api_url") == "/api/atlas"
        and re.fullmatch(r"[a-f0-9]{40}", result.get("commit", ""))
        and re.fullmatch(r"[a-z0-9_]{1,32}", result.get("schema", "")),
        "Invalid release metadata",
    )
    images = result.get("images", {})
    require(images.keys() == IMAGE_GROUPS.keys(), "Incomplete release image set")
    for role, image in images.items():
        require(
            re.fullmatch(r"[a-z0-9./:-]+@" r"sha256:[a-f0-9]{64}", image),
            f"Missing immutable image for {role}",
        )
    return result


def run(command, stage, **kwargs):
    try:
        return subprocess.run(command, check=True, timeout=900, **kwargs)
    except subprocess.CalledProcessError as error:
        raise ReleaseError(f"{stage} (exit {error.returncode})") from None
    except (subprocess.TimeoutExpired, OSError):
        raise ReleaseError(stage) from None


class Compose:
    def __init__(self, args, release):
        self.command = [
            "docker",
            "compose",
            "--project-directory",
            str(ROOT),
            "--project-name",
            args.project,
            "--env-file",
            str(args.env_file),
        ]
        for file in [
            "docker-compose.yml",
            "infra/compose.production.yml",
            "infra/compose.release.yml",
        ]:
            self.command += ["-f", file]
        self.env = {
            key: value
            for key, value in os.environ.items()
            if not key.startswith(("ATLAS_", "POSTGRES_", "NEXT_PUBLIC_", "COMPOSE_"))
        }
        self.env["NEXT_PUBLIC_API_URL"] = release["public_api_url"]
        self.env.update(
            {f"ATLAS_{role.upper()}_IMAGE": image for role, image in release["images"].items()}
        )
        for profile in args.profile:
            self.command += ["--profile", profile]
        if "observability" in args.profile:
            self.command += ["-f", "infra/compose.observability.yml"]

    def call(self, stage, *arguments, capture=False, **kwargs):
        return run(
            self.command + list(arguments), stage, env=self.env, capture_output=capture, **kwargs
        ).stdout

    def preflight(self, release):
        config = json.loads(
            self.call("Compose configuration failed", "config", "--format", "json", capture=True)
        )
        services = config["services"]
        require(
            all("build" not in service for service in services.values()),
            "Resolved Compose includes a build directive",
        )
        for role, group in IMAGE_GROUPS.items():
            for name in group:
                require(
                    services[name]["image"] == release["images"][role], f"Image mismatch for {name}"
                )
        api_env = services["api"]["environment"]
        origins = json.loads(api_env["ATLAS_CORS_ORIGINS"])
        require(
            origins and all(origin.startswith("https://") for origin in origins),
            "Set explicit HTTPS origins",
        )
        require(
            re.fullmatch(r"[A-Za-z0-9_-]{20,}", services["db"]["environment"]["POSTGRES_PASSWORD"])
            and services["db"]["environment"]["POSTGRES_PASSWORD"] != "atlas_local",
            "Set a URL-safe PostgreSQL password of at least 20 characters",
        )
        self.call("Image pull failed before rollout", "pull")
        for image in release["images"].values():
            label = run(
                [
                    "docker",
                    "image",
                    "inspect",
                    "--format",
                    '{{index .Config.Labels "org.opencontainers.image.revision"}}'
                    "/{{.Os}}/{{.Architecture}}",
                    image,
                ],
                "Image inspection failed",
                capture_output=True,
                env=self.env,
            )
            require(
                label.stdout.decode().strip() == f"{release['commit']}/{PLATFORM}",
                "Image revision or platform mismatch",
            )

    def revision(self):
        return (
            self.call(
                "Could not read database revision",
                "exec",
                "-T",
                "db",
                "sh",
                "-ec",
                'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Atc '
                "'select version_num from alembic_version'",
                capture=True,
            )
            .decode()
            .strip()
        )

    def backup(self, location):
        with (location / "database.dump").open("wb") as output:
            self.call(
                "PostgreSQL backup failed",
                "exec",
                "-T",
                "db",
                "sh",
                "-ec",
                'pg_dump -Fc -U "$POSTGRES_USER" "$POSTGRES_DB"',
                stdout=output,
            )
        with (location / "database.dump").open("rb") as data:
            self.call(
                "Invalid PostgreSQL backup",
                "exec",
                "-T",
                "db",
                "pg_restore",
                "--list",
                stdin=data,
                stdout=subprocess.DEVNULL,
            )
        with (location / "sources.tar").open("wb") as output:
            self.call(
                "Source backup failed",
                "run",
                "--rm",
                "--no-deps",
                "-T",
                "api",
                "tar",
                "-C",
                "/data/sources",
                "-cf",
                "-",
                ".",
                stdout=output,
            )
        with tarfile.open(location / "sources.tar") as archive:
            archive.getmembers()
        checksums = {}
        for name in ("database.dump", "sources.tar"):
            with (location / name).open("rb") as data:
                checksums[name] = hashlib.file_digest(data, "sha256").hexdigest()
        (location / "backup.json").write_text(json.dumps(checksums, indent=2))

    def start(self, args):
        self.call(
            "Candidate services failed readiness",
            "up",
            "-d",
            "--no-build",
            "--no-deps",
            "--wait",
            "--wait-timeout",
            str(args.timeout),
            "api",
            "web",
            "worker",
            "recovery",
            "indexer",
            "research-worker",
            "embedding",
            "reranker",
        )
        if args.profile:
            extras = []
            if "llm" in args.profile:
                extras += ["ollama"]
            if "observability" in args.profile:
                extras += ["collector", "prometheus", "tempo", "grafana"]
            self.call(
                "Optional services failed readiness",
                "up",
                "-d",
                "--no-build",
                "--wait",
                "--wait-timeout",
                str(args.timeout),
                *extras,
            )
        self.call(
            "Web proxy readiness failed",
            "exec",
            "-T",
            "web",
            "node",
            "-e",
            'fetch("http://127.0.0.1:3000/api/atlas/ready",'
            "{signal:AbortSignal.timeout(10000)}).then(async r=>{"
            'if(!r.ok || (await r.json()).status!=="ready") process.exit(1)'
            "}).catch(()=>process.exit(1))",
        )

    def verify_running(self, release, *services):
        roles = {service: role for role, group in IMAGE_GROUPS.items() for service in group}
        for service in services:
            container = (
                self.call(f"Could not identify {service}", "ps", "-q", service, capture=True)
                .decode()
                .strip()
            )
            require(re.fullmatch(r"[a-f0-9]{64}", container), f"{service} is not running")
            image = (
                run(
                    ["docker", "inspect", "--format", "{{.Config.Image}}", container],
                    f"Could not inspect {service}",
                    capture_output=True,
                    env=self.env,
                )
                .stdout.decode()
                .strip()
            )
            require(
                image == release["images"][roles[service]], f"Wrong running image for {service}"
            )


def save(path, value):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(value, indent=2) + "\n")
    temp.replace(path)


@contextmanager
def project_lock(project, image, env):
    # Docker reserves a container name atomically on the target daemon.
    name = f"{project}-release-lock"
    result = run(
        ["docker", "create", "--pull", "never", "--name", name,
         "--label", "atlas.release.lock=true", image, "true"],
        f"Could not acquire project lock {name}; check for an active deployment",
        capture_output=True,
        env=env,
    )
    container = result.stdout.decode().strip()
    try:
        yield
    finally:
        run(["docker", "rm", container], f"Could not release project lock {name}",
            capture_output=True, env=env)


def deploy(args, state):
    release = manifest(args.manifest)
    target = Compose(args, release)
    print(
        f"Project {args.project}, commit {release['commit']}, schema {release['schema']}",
        flush=True,
    )
    target.preflight(release)
    if args.preflight:
        return
    with project_lock(args.project, release["images"]["api"], target.env):
        rollout(args, state, release, target)


def rollout(args, state, release, target):
    current_path = state / "current.json"
    current = manifest(current_path) if current_path.exists() else None
    names = target.call("Could not enumerate the target", "ps", "-aq", capture=True).strip()
    volumes = run(
        [
            "docker",
            "volume",
            "ls",
            "-q",
            "--filter",
            f"label=com.docker.compose.project={args.project}",
        ],
        "Could not enumerate volumes",
        capture_output=True,
        env=target.env,
    ).stdout.strip()
    reusable = {f"{args.project}_atlas_model_cache", f"{args.project}_atlas_ollama"}
    durable = set(volumes.decode().splitlines()) - reusable
    require(
        current or not (durable or names), "Existing target needs its current manifest in state"
    )
    old = Compose(args, current) if current else None
    if old:
        old.preflight(current)
        actual = old.revision()
        require(
            actual == current["schema"], "Current database revision differs from current manifest"
        )
        require(
            not args.rollback or actual == release["schema"],
            "Rollback needs a compatible schema; follow database restore procedure",
        )
        location = state / f"backup-{uuid4().hex}"
        location.mkdir(mode=0o700)
        try:
            old.call(
                "Could not quiesce application writes",
                "stop",
                "web",
                "api",
                "worker",
                "indexer",
                "recovery",
                "research-worker",
            )
            old.backup(location)
            save(location / "manifest.json", current)
            save(state / "previous.json", current)
        except (ReleaseError, OSError, tarfile.TarError):
            try:
                old.start(args)
            except ReleaseError as error:
                print(f"Could not restart previous release: {error}", file=sys.stderr)
            raise
        print(f"Verified backup {location.name}", flush=True)
    try:
        target.call(
            "Database or Redis failed readiness",
            "up",
            "-d",
            "--no-build",
            "--wait",
            "--wait-timeout",
            str(args.timeout),
            "db",
            "redis",
        )
        target.call("Candidate migration failed", "run", "--rm", "--no-deps", "-T", "migrate")
        require(target.revision() == release["schema"], "Candidate database revision mismatch")
        target.call(
            "Inference failed readiness",
            "up",
            "-d",
            "--no-build",
            "--wait",
            "--wait-timeout",
            str(args.timeout),
            "embedding",
            "reranker",
        )
        target.start(args)
        target.verify_running(
            release,
            "api",
            "worker",
            "recovery",
            "indexer",
            "research-worker",
            "db",
            "embedding",
            "reranker",
            "web",
        )
        try:
            save(current_path, release)
        except OSError as error:
            raise ReleaseError("Could not save the current release manifest") from error
    except ReleaseError:
        target.call(
            "Could not stop failed candidate",
            "stop",
            "web",
            "api",
            "worker",
            "indexer",
            "recovery",
            "research-worker",
        )
        if old:
            try:
                require(target.revision() == current["schema"], "Database restore required")
                old.call(
                    "Prior backing services failed readiness",
                    "up",
                    "-d",
                    "--no-build",
                    "--wait",
                    "--wait-timeout",
                    str(args.timeout),
                    "db",
                    "redis",
                    "embedding",
                    "reranker",
                )
                old.start(args)
                print("Previous release restored", flush=True)
            except ReleaseError as error:
                print(f"Automatic recovery stopped: {error}", file=sys.stderr)
        raise
    print("Release passed migration, database revision and web proxy readiness", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--project", required=True)
    parser.add_argument("--env-file", type=Path, required=True)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--profile", action="append", choices=("llm", "observability"), default=[])
    parser.add_argument("--timeout", type=int, default=300, choices=range(5, 601), metavar="5..600")
    parser.add_argument("--preflight", action="store_true")
    parser.add_argument("--rollback", action="store_true")
    args = parser.parse_args()
    locked = False
    lock = args.state / "deploy.lock"
    try:
        require(
            re.fullmatch(r"atlas-[a-z0-9][a-z0-9-]*", args.project), "Use a named atlas-* project"
        )
        require(args.env_file.is_file(), "Deployment env file is missing")
        if os.name == "posix":
            require(
                not args.env_file.stat().st_mode & 0o077, "Restrict env file permissions to 0600"
            )
        args.state.mkdir(mode=0o700, parents=True, exist_ok=True)
        if os.name == "posix":
            require(not args.state.stat().st_mode & 0o077, "Restrict state directory to 0700")
        identity = args.state / "project"
        if identity.exists():
            require(identity.read_text() == args.project, "State belongs to another project")
        try:
            lock.mkdir()
        except FileExistsError:
            raise ReleaseError("Deployment lock exists; verify no deploy is active") from None
        locked = True
        identity.write_text(args.project)
        deploy(args, args.state)
        return 0
    except ReleaseError as error:
        print(f"Atlas release failed: {error}", file=sys.stderr)
        return 1
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        print(
            "Atlas release failed: invalid manifest, configuration or state storage",
            file=sys.stderr,
        )
        return 1
    finally:
        if locked:
            lock.rmdir()


if __name__ == "__main__":
    sys.exit(main())
