"""Upgrades a seeded Omni install from one release to the next and checks that nothing is lost.

See README.md.
"""

import argparse
import os
import sys
import time
from collections.abc import Callable
from pathlib import Path

from common import Report
from compose import ComposeInstall, release_images
from helm import HelmInstall, remove_cluster
from installs import check_fresh_install, check_upgrade
from machine import TOOLS, Machine, check_machine
from releases import (
    Candidate,
    Release,
    build_cli,
    check_images_built,
    download,
    package,
    published,
    serve_releases,
)
from terraform import Terraform

KINDS = ("compose", "helm", "restricted", "terraform")

# Releases that don't install with restricted pod security, so there is nothing to upgrade.
BROKEN_RESTRICTED = {
    "0.2.6": "its migrator can't look up the name of the user it runs as",
}


def parse_arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Tests an upgrade from one release to another."
    )
    parser.add_argument("old", help="a published version, such as 0.2.5")
    parser.add_argument(
        "new", help="the version to upgrade to, published or about to be"
    )
    parser.add_argument(
        "--ref",
        help="commit to package as the new version (its tag if published, or origin/master)",
    )
    parser.add_argument(
        "--images",
        help="tag of the new images on ghcr.io (the version if published, or master)",
    )
    parser.add_argument(
        "--only", choices=KINDS, action="append", help="run one kind of install"
    )
    parser.add_argument(
        "--keep", action="store_true", help="leave the installs running at the end"
    )
    return parser.parse_args()


def main() -> None:
    args = parse_arguments()
    kinds = args.only or KINDS
    cache_home = os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")
    cache = Path(cache_home) / "omni-upgrade-tests"
    folder = cache / "runs" / time.strftime("%Y%m%d-%H%M%S")
    folder.mkdir(parents=True)
    check_machine(TOOLS, cache)
    print(f"Logs and files: {folder}", flush=True)

    report = Report()
    started = time.monotonic()
    report.section("Preparing")
    is_published = published(args.new)
    ref = args.ref or (f"v{args.new}" if is_published else "origin/master")
    images = args.images or (args.new if is_published else "master")
    if not is_published and args.images is None:
        check_images_built(ref)
    report.step(f"downloading {args.old}")
    old = download(args.old, folder / "old")
    report.step(f"packaging {args.new} from {ref}, with the images tagged {images}")
    new = package(args.new, ref, images, folder / "new")

    machine = Machine(folder)
    try:
        if set(kinds) != {"terraform"}:
            test_installs(kinds, old, new, machine, cache, folder, report)
        if "terraform" in kinds:
            terraform = Terraform(folder / "terraform", cache, folder / "terraform.log")
            guarded(report, lambda: terraform.check_aws(old, new, report))
            guarded(report, lambda: terraform.check_gcp(old, new, report))
    finally:
        if args.keep:
            print("\nLeft running. The next run removes them.")
        else:
            remove_cluster()
            machine.remove()

    minutes = (time.monotonic() - started) / 60
    print(
        f"\n{report.passed} checks passed and {len(report.failed)} failed in {minutes:.0f} minutes"
    )
    for name in report.failed:
        print(f"  {name}")
    sys.exit(bool(report.failed))


def test_installs(
    kinds: tuple[str, ...],
    old: Release,
    new: Candidate,
    machine: Machine,
    cache: Path,
    folder: Path,
    report: Report,
) -> None:
    remove_cluster()
    machine.start()
    report.step("copying both versions' images to a local registry")
    for release in (old, new):
        machine.publish(
            release, release_images(release, folder / "images" / release.version)
        )
    if "compose" in kinds:
        report.step("building the omni command")
        cli = build_cli(new, cache, serve_releases([old, new], folder / "releases"))
        machine.start_daemon()
        compose = ComposeInstall(
            folder / "compose", machine, cli, folder / "compose.log"
        )
        guarded(report, lambda: check_upgrade(compose, old, new, report))
        # Both at once would need twice the memory. The last install stays up for --keep.
        if {"helm", "restricted"} & set(kinds):
            machine.stop_daemon()
    if "helm" in kinds:
        helm = HelmInstall(folder / "helm", folder / "helm.log", restricted=False)
        guarded(report, lambda: check_upgrade(helm, old, new, report))
    if "restricted" in kinds:
        restricted = HelmInstall(
            folder / "restricted", folder / "restricted.log", restricted=True
        )
        reason = BROKEN_RESTRICTED.get(old.version)
        if reason is None:
            guarded(report, lambda: check_upgrade(restricted, old, new, report))
        else:
            report.step(
                f"{old.version} doesn't install with restricted pod security: {reason}"
            )
            guarded(report, lambda: check_fresh_install(restricted, new, report))


def guarded(report: Report, test: Callable[[], None]) -> None:
    """Goes on with the next kind of install if this one breaks off."""
    try:
        test()
    except Exception as error:
        report.check("the test ran to the end", False, error)


if __name__ == "__main__":
    main()
