"""Gets the files of the old release, and packages the new version the way CI does."""

import json
import os
import re
import tarfile
import threading
from dataclasses import dataclass
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import yaml

from common import REPO, run

GITHUB = "getomnico/omni"
CHART = "oci://ghcr.io/getomnico/omni/charts/omni"
COMPOSE_ARCHIVE = "omni-docker-compose.tar.gz"
AWS_ARCHIVE = "omni-terraform-aws.tar.gz"
GCP_ARCHIVE = "omni-terraform-gcp.tar.gz"
GITHUB_API = "https://api.github.com"


@dataclass
class Release:
    version: str
    image_tag: str
    """Tag that the release's images have on ghcr.io. A candidate isn't published as its version yet."""
    files: Path

    @property
    def chart(self) -> Path:
        return self.files / f"omni-{self.version}.tgz"

    def unpack(self, archive: str, target: Path) -> Path:
        target.mkdir(parents=True)
        with tarfile.open(self.files / archive) as tar:
            tar.extractall(target, filter="data")
        return target


@dataclass
class Candidate(Release):
    source: Path
    migrations: int


def published(version: str) -> bool:
    return bool(
        run(["git", "ls-remote", "--tags", "origin", f"v{version}"], cwd=REPO).strip()
    )


def download(version: str, folder: Path) -> Release:
    folder.mkdir(parents=True)
    run(
        ["gh", "release", "download", f"v{version}", "-R", GITHUB, "-D", folder]
        + [
            flag
            for name in (COMPOSE_ARCHIVE, AWS_ARCHIVE, GCP_ARCHIVE)
            for flag in ("-p", name)
        ]
        + ["-p", f"{COMPOSE_ARCHIVE}.sha256"]
    )
    run(["helm", "pull", CHART, "--version", version, "-d", folder])
    return Release(version, version, folder)


def package(version: str, ref: str, image_tag: str, folder: Path) -> Candidate:
    """Packages a commit by running the steps of CI's own packaging workflow on a copy of it."""
    source, files = folder / "source", folder / "files"
    source.mkdir(parents=True)
    files.mkdir()
    archive = folder / "source.tar"
    run(["git", "archive", "-o", archive, ref], cwd=REPO)
    with tarfile.open(archive) as tar:
        tar.extractall(source, filter="data")
    workflow = yaml.safe_load(
        (source / ".github/workflows/package-deployment.yml").read_text()
    )
    env = {
        **os.environ,
        "GITHUB_REF": f"refs/tags/v{version}",
        "GITHUB_REF_NAME": f"v{version}",
    }
    for step in workflow["jobs"]["package"]["steps"]:
        if "run" in step:
            run(["bash", "-e", "-c", step["run"]], cwd=source, env=env)
    for archive_file in source.glob("omni-*.tar.gz*"):
        archive_file.rename(files / archive_file.name)
    run(
        ["helm", "package", source / "infra/helm/omni"]
        + ["--version", version, "--app-version", version, "--destination", files]
    )
    migrations = len(list((source / "services/migrations").glob("*.sql")))
    return Candidate(version, image_tag, files, source, migrations)


def check_images_built(ref: str) -> None:
    """The master images are only as new as the last CI run that finished."""
    commit = run(["git", "rev-parse", f"{ref}^{{commit}}"], cwd=REPO).strip()
    answer = run(
        [
            "gh",
            "run",
            "list",
            "-R",
            GITHUB,
            "--workflow",
            "ci.yml",
            "--branch",
            "master",
        ]
        + ["--commit", commit, "--json", "conclusion"]
    )
    if not any(ci_run["conclusion"] == "success" for ci_run in json.loads(answer)):
        raise RuntimeError(
            f"CI hasn't finished building the master images for {commit[:8]}."
            " Wait for it, or pass --images to use another tag."
        )


def build_cli(candidate: Candidate, cache: Path, releases_url: str) -> Path:
    """Builds the new version's `omni` command, which asks the stand-in server for releases."""
    manifest = candidate.source / "Cargo.toml"
    members = re.compile(r"members = \[.*?\]", re.DOTALL)
    manifest.write_text(members.sub('members = ["cli"]', manifest.read_text(), count=1))
    code = candidate.source / "cli/src/releases.rs"
    if GITHUB_API not in code.read_text():
        raise RuntimeError(f"{code} no longer uses {GITHUB_API}, so update build_cli")
    code.write_text(code.read_text().replace(GITHUB_API, releases_url))
    target = cache / "cli-target"
    env = {
        **os.environ,
        "CARGO_TARGET_DIR": str(target),
        "CARGO_PROFILE_DEV_DEBUG": "0",
    }
    run(["cargo", "build", "-j", "4"], cwd=candidate.source, env=env)
    return target / "debug/omni"


class QuietFiles(SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        pass


def serve_releases(releases: list[Release], folder: Path) -> str:
    """Stands in for the GitHub releases API, and returns its address."""
    server = ThreadingHTTPServer(
        ("127.0.0.1", 0), partial(QuietFiles, directory=folder)
    )
    url = f"http://127.0.0.1:{server.server_port}"
    described = []
    for release in releases:
        tag = f"v{release.version}"
        files = folder / "files" / tag
        files.mkdir(parents=True)
        assets = []
        for name in (COMPOSE_ARCHIVE, f"{COMPOSE_ARCHIVE}.sha256"):
            data = (release.files / name).read_bytes()
            (files / name).write_bytes(data)
            link = f"{url}/files/{tag}/{name}"
            assets.append(
                {"name": name, "browser_download_url": link, "size": len(data)}
            )
        described.append({"tag_name": tag, "assets": assets})
    api = folder / "repos" / GITHUB / "releases"
    (api / "tags").mkdir(parents=True)
    for item in described:
        (api / "tags" / item["tag_name"]).write_text(json.dumps(item))
    (api / "index.html").write_text(json.dumps(described[::-1]))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return url
