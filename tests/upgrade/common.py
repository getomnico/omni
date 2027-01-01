"""Small helpers shared by every part of the suite."""

import shlex
import subprocess
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

HERE = Path(__file__).parent
REPO = HERE.parent.parent


class Database(Protocol):
    def query(self, sql: str) -> str:
        """Runs one statement as the admin login and returns the rows, with columns split by |."""
        ...


@dataclass
class Report:
    """Collects the results of every check, so that one failure doesn't hide the others."""

    passed: int = 0
    failed: list[str] = field(default_factory=list)
    _scope: str = ""

    def section(self, name: str) -> None:
        self._scope = name
        print(f"\n== {name}", flush=True)

    def step(self, text: str) -> None:
        print(f"{time.strftime('%H:%M:%S')}  {text}", flush=True)

    def check(self, name: str, ok: bool, detail: object = "") -> None:
        if ok:
            self.passed += 1
            print(f"  ok    {name}", flush=True)
        else:
            self.failed.append(f"{self._scope}: {name}")
            print(f"  FAIL  {name}\n        {str(detail)[:1500]}", flush=True)

    def group(self, run: Callable[[], None]) -> None:
        """Runs a function full of checks. An error in it counts as one failed check."""
        try:
            run()
        except Exception as error:
            self.check(run.__name__.replace("_", " "), False, repr(error))


def run(
    command: Sequence[str | Path],
    *,
    cwd: Path | None = None,
    env: Mapping[str, str] | None = None,
    log: Path | None = None,
    stdin: str | None = None,
) -> str:
    """Runs a command and returns what it printed. Stops the suite if it fails."""
    args = [str(part) for part in command]
    result = subprocess.run(
        args,
        cwd=cwd,
        env=env,
        input=stdin,
        stdin=subprocess.DEVNULL if stdin is None else None,
        capture_output=True,
        text=True,
    )
    if log is not None:
        with log.open("a") as file:
            file.write(f"$ {shlex.join(args)}\n{result.stdout}{result.stderr}\n")
    if result.returncode != 0:
        output = (result.stdout + result.stderr).strip()[-3000:]
        raise RuntimeError(
            f"{shlex.join(args)[:300]} exited {result.returncode}\n{output}"
        )
    return result.stdout


def wait_for[T](
    what: str, ready: Callable[[], T | None], seconds: float, every: float = 2
) -> T:
    """Calls `ready` until it returns something true."""
    end = time.monotonic() + seconds
    while True:
        result = ready()
        if result:
            return result
        if time.monotonic() > end:
            raise TimeoutError(
                f"gave up after {seconds:.0f} seconds waiting for {what}"
            )
        time.sleep(every)
