"""A Docker Compose install, upgraded with `omni upgrade`."""

import json
import re
import secrets
from pathlib import Path
from typing import Any

import requests

from common import Report, run, wait_for
from installs import prepare_fixture
from machine import COMPOSE_PORT, IMAGE_PREFIX, Machine
from releases import COMPOSE_ARCHIVE, Candidate, Release

OVERRIDE = """\
services:
  fixture:
    image: python:3.12-alpine
    command: ["python", "-u", "/fixture/fixture.py"]
    environment:
      CONNECTOR_MANAGER_URL: http://connector-manager:3004
      CONNECTOR_SECRET: ${TESTDOCS_SECRET}
    volumes: ["%s:/fixture:ro"]
    networks: [omni-network, connector-net]
"""


def set_env(file: Path, values: dict[str, str]) -> None:
    """Changes settings in a .env file, and adds the ones it doesn't have."""
    text = file.read_text()
    for name, value in values.items():
        text, found = re.subn(
            rf"^{name}=.*$", f"{name}={value}", text, flags=re.MULTILINE
        )
        if not found:
            text += f"{name}={value}\n"
    file.write_text(text)


def release_images(release: Release, folder: Path) -> list[str]:
    """The Omni images that a default install of this release uses."""
    release.unpack(COMPOSE_ARCHIVE, folder)
    env_file = folder / ".env.example"
    command = ["docker", "compose", "-f", folder / "docker/docker-compose.yml"]
    output = run([*command, "--env-file", env_file, "config", "--images"])
    return sorted(
        image.rsplit(":", 1)[0]
        for image in output.split()
        if image.startswith(IMAGE_PREFIX)
    )


class ComposeInstall:
    name = "Docker Compose, with omni upgrade"
    base = f"https://localhost:{COMPOSE_PORT}"

    def __init__(self, folder: Path, machine: Machine, cli: Path, log: Path):
        self.folder = folder / "install"
        self.machine = machine
        self.cli = cli
        self.log = log
        self.docs_file = prepare_fixture(folder / "fixture")

    def compose(self, *args: str) -> str:
        files = [
            "-f",
            "docker/docker-compose.yml",
            "-f",
            "docker/docker-compose.override.yml",
        ]
        command = ["docker", "compose", *files, "--env-file", ".env", *args]
        return run(
            command, cwd=self.folder, env=self.machine.docker_env(), log=self.log
        )

    def query(self, sql: str) -> str:
        command = [
            "docker",
            "exec",
            "omni-postgres",
            "psql",
            "-U",
            "omni",
            "-d",
            "omni",
        ]
        return run([*command, "-At", "-c", sql], env=self.machine.docker_env()).strip()

    def install(self, old: Release) -> None:
        old.unpack(COMPOSE_ARCHIVE, self.folder)
        env_file = self.folder / ".env"
        env_file.write_text((self.folder / ".env.example").read_text())
        set_env(
            env_file,
            {
                "OMNI_VERSION": old.version,
                "APP_URL": self.base,
                "DATABASE_PASSWORD": secrets.token_hex(12),
                "ENCRYPTION_KEY": secrets.token_hex(32),
                "ENCRYPTION_SALT": secrets.token_hex(16),
                "AGENTS_ENABLED": "true",
                "TESTDOCS_SECRET": "pending",
            },
        )
        override = self.folder / "docker/docker-compose.override.yml"
        override.write_text(OVERRIDE % self.docs_file.parent)
        self.compose("up", "-d", "--quiet-pull")
        secret = ["exec", "-T", "connector-manager", "omni-connector-manager"]
        set_env(
            env_file,
            {
                "TESTDOCS_SECRET": self.compose(
                    *secret, "connector-secret", "testdocs"
                ).strip()
            },
        )
        self.compose("up", "-d", "fixture")
        wait_for("the sign-in page", self.is_up, 120)

    def is_up(self) -> bool:
        try:
            return requests.get(f"{self.base}/login", verify=False, timeout=5).ok
        except requests.RequestException:
            return False

    def upgrade(self, new: Candidate) -> None:
        run(
            [self.cli, "upgrade", "--yes"],
            cwd=self.folder,
            env=self.machine.docker_env(),
            log=self.log,
        )

    def check_services(self, new: Candidate, report: Report) -> None:
        def settled() -> bool:
            return not any(c["Health"] == "starting" for c in self.containers())

        wait_for("the health checks", settled, 180)
        broken, old_images = [], []
        for container in self.containers():
            finished = container["State"] == "exited" and container["ExitCode"] == 0
            running = container["State"] == "running" and container["Health"] in (
                "",
                "healthy",
            )
            if not (finished or running):
                broken.append(f"{container['Name']} {container['Status']}")
            image: str = container["Image"]
            if image.startswith(IMAGE_PREFIX) and not image.endswith(f":{new.version}"):
                old_images.append(image)
        report.check("every service is healthy", not broken, broken)
        report.check(f"every service runs {new.version}", not old_images, old_images)
        status = self.compose("ps", "-a", "--format", "{{.Name}}").split()
        restarts = run(
            ["docker", "inspect", "--format", "{{.Name}} {{.RestartCount}}", *status],
            env=self.machine.docker_env(),
        )
        restarted = [line for line in restarts.splitlines() if not line.endswith(" 0")]
        report.check("no service crashed on the way", not restarted, restarted)

    def containers(self) -> list[dict[str, Any]]:
        lines = self.compose("ps", "-a", "--format", "json").splitlines()
        return [json.loads(line) for line in lines]
