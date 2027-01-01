"""The steps every kind of install goes through: seed, check, upgrade, compare and check again."""

import shutil
import threading
import time
from pathlib import Path
from typing import Protocol

import requests

from checks import Checks
from common import HERE, Database, Report
from releases import Candidate, Release
from seed import seed
from snapshot import check_data_kept, check_migrations, take_snapshot


class Install(Database, Protocol):
    name: str
    base: str
    docs_file: Path

    def install(self, old: Release) -> None: ...

    def upgrade(self, new: Candidate) -> None: ...

    def check_services(self, new: Candidate, report: Report) -> None: ...


def prepare_fixture(folder: Path) -> Path:
    """Gives an install its own copy of the test content, which a check changes."""
    folder.mkdir(parents=True)
    shutil.copy(HERE / "fixture.py", folder)
    return Path(shutil.copy(HERE / "docs.json", folder))


class Uptime:
    """Asks for the sign-in page twice a second, to measure how long it is down."""

    def __init__(self, base: str):
        self.url = f"{base}/login"
        self.down = 0.0
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._watch, daemon=True)

    def __enter__(self) -> "Uptime":
        self._thread.start()
        return self

    def __exit__(self, *args: object) -> None:
        self._stop.set()
        self._thread.join()

    def _watch(self) -> None:
        while not self._stop.is_set():
            started = time.monotonic()
            up = self._is_up()
            self._stop.wait(0.5)
            if not up:
                self.down += time.monotonic() - started

    def _is_up(self) -> bool:
        try:
            return requests.get(self.url, verify=False, timeout=3).ok
        except requests.RequestException:
            return False


def check_fresh_install(install: Install, new: Candidate, report: Report) -> None:
    report.section(install.name)
    report.step(f"installing {new.version}, without an older release first")
    install.install(new)
    install.check_services(new, report)
    check_migrations(new.migrations, install, report)
    report.step("adding people, documents, chats and settings")
    seeded = seed(install.base, install)
    report.step(f"checking {new.version}")
    Checks(seeded, install, install.docs_file, report).after_upgrade()


def check_upgrade(
    install: Install, old: Release, new: Candidate, report: Report
) -> None:
    report.section(install.name)
    report.step(f"installing {old.version}")
    install.install(old)
    report.step("adding people, documents, chats and settings")
    seeded = seed(install.base, install)
    checks = Checks(seeded, install, install.docs_file, report)
    report.step(f"checking {old.version}")
    checks.before_upgrade()
    before = take_snapshot(install)
    report.step(f"upgrading to {new.version}")
    started = time.monotonic()
    with Uptime(install.base) as uptime:
        install.upgrade(new)
    took = time.monotonic() - started
    report.step(
        f"the upgrade took {took:.0f} seconds, with the site down for {uptime.down:.0f}"
    )
    install.check_services(new, report)
    check_migrations(new.migrations, install, report)
    check_data_kept(before, install, report)
    report.step(f"checking {new.version}")
    checks.after_upgrade()
