"""The separate Docker daemon and image registry that the test installs run on.

Nothing here touches the machine's own containers, images or volumes.
"""

import os
import shutil
from pathlib import Path

from common import run, wait_for
from releases import Release

NAME = "omni-upgrade"
NETWORK, REGISTRY, DAEMON = NAME, f"{NAME}-registry", f"{NAME}-docker"
REGISTRY_PORT = 15580
COMPOSE_PORT = 18443
SKOPEO = "quay.io/skopeo/stable:latest"
IMAGE_PREFIX = "ghcr.io/getomnico/omni/"
TOOLS = ("cargo", "docker", "gh", "git", "helm", "kind", "kubectl", "terraform")
NEEDED_DISK_GB = 40
NEEDED_MEMORY_GB = 8


def check_machine(tools: tuple[str, ...], cache: Path) -> None:
    missing = [tool for tool in tools if shutil.which(tool) is None]
    if missing:
        raise RuntimeError(f"install these first: {', '.join(missing)}")
    free_disk = shutil.disk_usage(cache).free / 1e9
    memory = Path("/proc/meminfo").read_text().split("MemAvailable:")[1].split()[0]
    free_memory = int(memory) / 1e6
    if free_disk < NEEDED_DISK_GB or free_memory < NEEDED_MEMORY_GB:
        raise RuntimeError(
            f"{free_disk:.0f} GB of disk and {free_memory:.0f} GB of memory are free, but the"
            f" suite needs {NEEDED_DISK_GB} and {NEEDED_MEMORY_GB}"
        )


class Machine:
    def __init__(self, folder: Path):
        self.folder = folder
        self.socket = folder / "docker.sock"

    def start(self) -> None:
        self.remove()
        run(["docker", "network", "create", NETWORK])
        # Containers on this network that pull from ghcr.io get the local registry instead.
        run(
            ["docker", "run", "-d", "--name", REGISTRY, "--network", NETWORK]
            + ["--network-alias", "ghcr.io", "-e", "REGISTRY_HTTP_ADDR=0.0.0.0:80"]
            + ["-p", f"127.0.0.1:{REGISTRY_PORT}:80", "registry:2"]
        )

    def start_daemon(self) -> None:
        """Starts a Docker daemon in a container. Omni's Compose files use fixed container and
        volume names, which would clash with an install on this machine."""
        run(
            [
                "docker",
                "run",
                "-d",
                "--privileged",
                "--name",
                DAEMON,
                "--network",
                NETWORK,
            ]
            + ["-v", f"{DAEMON}:/var/lib/docker", "-v", f"{self.folder}:{self.folder}"]
            + ["-p", f"127.0.0.1:{COMPOSE_PORT}:443", "-e", "DOCKER_TLS_CERTDIR="]
            + ["docker:28-dind", "dockerd", "--host", f"unix://{self.socket}"]
            + ["--host", "unix:///var/run/docker.sock", "--group", str(os.getgid())]
            + ["--insecure-registry", "ghcr.io"]
        )

        def ready() -> bool:
            if not self.socket.exists():
                return False
            try:
                run(["docker", "version"], env=self.docker_env())
            except RuntimeError:
                return False
            return True

        wait_for("the Docker daemon", ready, 60)

    def stop_daemon(self) -> None:
        run(["docker", "rm", "-fv", DAEMON])
        run(["docker", "volume", "rm", "-f", DAEMON])

    def docker_env(self) -> dict[str, str]:
        return {**os.environ, "DOCKER_HOST": f"unix://{self.socket}"}

    def publish(self, release: Release, images: list[str]) -> None:
        """Copies a release's images to the local registry, under the release's version."""
        for image in images:
            name = image.removeprefix(IMAGE_PREFIX)
            source = f"{IMAGE_PREFIX}{name}:{release.image_tag}"
            target = (
                f"localhost:{REGISTRY_PORT}/getomnico/omni/{name}:{release.version}"
            )
            command = ["docker", "run", "--rm", "--network", "host", SKOPEO]
            command += [
                "--command-timeout",
                "3m",
                "copy",
                "--quiet",
                "--dest-tls-verify=false",
            ]
            command += [f"docker://{source}", f"docker://{target}"]
            # A download sometimes stalls. The next try keeps the layers that are already copied.
            for attempts_left in reversed(range(4)):
                try:
                    run(command)
                    break
                except RuntimeError:
                    if not attempts_left:
                        raise

    def remove(self) -> None:
        """Removes everything that this run or an earlier one started."""
        run(["docker", "rm", "-fv", DAEMON, REGISTRY])
        run(["docker", "volume", "rm", "-f", DAEMON])
        networks = run(["docker", "network", "ls", "--format", "{{.Name}}"]).split()
        if NETWORK in networks:
            run(["docker", "network", "rm", NETWORK])
