"""Worker processes that run extraction jobs.

Parsing untrusted files takes a lot of CPU, and a broken file can crash or
hang a parser. Jobs therefore run in separate processes, one job at a time
each and at a lower CPU priority than the chat service: a crashed worker costs
only its own job, and one that runs over its time budget is killed.
"""

import asyncio
import logging
import multiprocessing
import os
import signal
from collections.abc import Callable
from dataclasses import dataclass
from multiprocessing.connection import Connection
from multiprocessing.context import SpawnContext, SpawnProcess

from logger import setup_logging

from .errors import ExtractionError
from .extractor import Extraction, ExtractionJob, extract

logger = logging.getLogger(__name__)

_WORKER_NICENESS = 10
# Parsers leave memory fragmented; a fresh process now and then returns it.
_JOBS_PER_WORKER = 100
_JOIN_TIMEOUT_SECONDS = 5.0


ExtractJob = Callable[[ExtractionJob], Extraction]


class ExtractionFailed(Exception):
    """The file could not be read, or its worker crashed or ran out of time."""


@dataclass(frozen=True)
class _Failure:
    message: str


def _serve(connection: Connection, extract_job: ExtractJob) -> None:
    """A worker's main loop: one job in, one result out, until the pool
    closes the connection."""
    os.nice(_WORKER_NICENESS)
    # Ctrl+C in a dev terminal reaches the whole process group; the service
    # stops its workers itself.
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    setup_logging()
    while True:
        try:
            job = connection.recv()
        except EOFError:
            return
        outcome: Extraction | _Failure
        try:
            outcome = extract_job(job)
        except ExtractionError as error:
            outcome = _Failure(str(error))
        # A parser tripping over an odd file must not take the worker down.
        except Exception as error:
            logger.exception("Extraction failed unexpectedly")
            outcome = _Failure(f"{type(error).__name__}: {error}")
        connection.send(outcome)


class _Worker:
    def __init__(self, context: SpawnContext, extract_job: ExtractJob):
        connection, child_connection = context.Pipe()
        self.process: SpawnProcess = context.Process(
            target=_serve,
            args=(child_connection, extract_job),
            name="omni-extraction",
            daemon=True,
        )
        self.process.start()
        child_connection.close()
        self.connection = connection
        self.jobs = 0

    def call(self, job: ExtractionJob) -> Extraction | _Failure:
        self.connection.send(job)
        result: Extraction | _Failure = self.connection.recv()
        return result

    def stop(self) -> None:
        """Ends the worker; blocks until it has exited."""
        self.connection.close()
        self.process.join(_JOIN_TIMEOUT_SECONDS)
        if self.process.is_alive():
            self.process.kill()
            self.process.join(_JOIN_TIMEOUT_SECONDS)
        if not self.process.is_alive():
            self.process.close()


class ExtractionPool:
    """Runs at most `size` jobs at once; workers start on demand."""

    def __init__(
        self, size: int, timeout_seconds: float, extract_job: ExtractJob = extract
    ):
        """`extract_job` runs in the workers and must be a module-level function."""
        self._timeout_seconds = timeout_seconds
        self._extract_job = extract_job
        self._slots = asyncio.Semaphore(size)
        self._idle: list[_Worker] = []
        self._context = multiprocessing.get_context("spawn")

    async def run(self, job: ExtractionJob) -> Extraction:
        async with self._slots:
            outcome = await self._run_in_worker(job)
        if isinstance(outcome, _Failure):
            raise ExtractionFailed(outcome.message)
        return outcome

    async def _run_in_worker(self, job: ExtractionJob) -> Extraction | _Failure:
        worker = self._take_worker()
        loop = asyncio.get_running_loop()
        call = loop.run_in_executor(None, worker.call, job)
        try:
            done, _ = await asyncio.wait({call}, timeout=self._timeout_seconds)
        except asyncio.CancelledError:
            self._discard(worker, call)
            raise
        if not done:
            self._discard(worker, call)
            raise ExtractionFailed(
                f"Extraction did not finish within {self._timeout_seconds:.0f}s"
            )
        try:
            outcome = call.result()
        except (EOFError, OSError) as error:
            self._discard(worker, call)
            raise ExtractionFailed(
                "The extraction worker stopped unexpectedly"
            ) from error
        worker.jobs += 1
        if worker.jobs >= _JOBS_PER_WORKER:
            self._retire(worker)
        else:
            self._idle.append(worker)
        return outcome

    def _take_worker(self) -> _Worker:
        while self._idle:
            worker = self._idle.pop()
            if worker.process.is_alive():
                return worker
            self._retire(worker)
        return _Worker(self._context, self._extract_job)

    def _retire(self, worker: _Worker) -> None:
        asyncio.get_running_loop().run_in_executor(None, worker.stop)

    def _discard(
        self, worker: _Worker, call: asyncio.Future[Extraction | _Failure]
    ) -> None:
        """Kills a worker that is busy with a job nobody waits for anymore.
        Its connection is closed only after the thread reading from it has
        returned, as that thread could otherwise read from a reused file
        descriptor."""
        worker.process.kill()

        def reap(_: asyncio.Future[Extraction | _Failure]) -> None:
            if not call.cancelled():
                call.exception()
            self._retire(worker)

        call.add_done_callback(reap)

    def close(self) -> None:
        """Stops the idle workers; call when the service shuts down."""
        while self._idle:
            worker = self._idle.pop()
            worker.process.kill()
            worker.stop()
