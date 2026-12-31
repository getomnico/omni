"""The worker processes that run extraction jobs."""

import asyncio
import os
import subprocess
import time
from pathlib import Path

import pytest

from extraction.extractor import Extraction, ExtractionJob
from extraction.pool import (
    ExtractionBusy,
    ExtractionFailed,
    ExtractionInterrupted,
    ExtractionPool,
)
from tests.extraction_documents import OCR_OFF


def job(data: bytes, mime_type: str = "text/plain") -> ExtractionJob:
    return ExtractionJob(
        data=data,
        mime_type=mime_type,
        filename=None,
        max_spreadsheet_rows=1000,
        ocr=OCR_OFF,
    )


def hang_crash_or_tell_pid(job: ExtractionJob) -> Extraction:
    if job.data == b"hang":
        time.sleep(120)
    elif job.data == b"crash":
        os._exit(1)
    elif job.data.startswith(b"child:"):
        # Hangs in a program, as a slow tesseract would, after noting its pid.
        child = subprocess.Popen(["sleep", "120"])
        Path(job.data[len(b"child:") :].decode()).write_text(str(child.pid))
        child.wait()
    return Extraction(text=str(os.getpid()), used_ocr=False)


async def test_jobs_run_in_a_worker_process():
    pool = ExtractionPool(1, timeout_seconds=60)
    try:
        assert await pool.run(job(b"Hello from a worker")) == Extraction(
            text="Hello from a worker", used_ocr=False
        )
    finally:
        pool.close()


async def test_unreadable_file_fails_only_its_job():
    pool = ExtractionPool(1, timeout_seconds=60)
    try:
        with pytest.raises(ExtractionFailed, match="PDF"):
            await pool.run(job(b"%PDF-1.4 broken", "application/pdf"))
        assert (await pool.run(job(b"still working"))).text == "still working"
    finally:
        pool.close()


async def test_worker_over_time_is_killed_and_replaced():
    pool = ExtractionPool(1, timeout_seconds=2, extract_job=hang_crash_or_tell_pid)
    try:
        first = await pool.run(job(b"pid"))
        assert (await pool.run(job(b"pid"))).text == first.text
        with pytest.raises(ExtractionInterrupted, match="did not finish"):
            await pool.run(job(b"hang"))
        assert (await pool.run(job(b"pid"))).text != first.text
    finally:
        pool.close()


async def test_crashed_worker_is_replaced():
    pool = ExtractionPool(1, timeout_seconds=60, extract_job=hang_crash_or_tell_pid)
    try:
        with pytest.raises(ExtractionInterrupted, match="stopped unexpectedly"):
            await pool.run(job(b"crash"))
        assert (await pool.run(job(b"pid"))).text.isdigit()
    finally:
        pool.close()


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    # A zombie still answers until its parent reaps it.
    status = Path(f"/proc/{pid}/stat")
    return status.exists() and status.read_text().split(") ")[1][0] != "Z"


async def test_killing_a_worker_also_kills_the_program_it_runs(tmp_path: Path):
    pool = ExtractionPool(1, timeout_seconds=3, extract_job=hang_crash_or_tell_pid)
    pid_file = tmp_path / "child.pid"
    try:
        with pytest.raises(ExtractionInterrupted):
            await pool.run(job(f"child:{pid_file}".encode()))
        child = int(pid_file.read_text())
        for _ in range(50):
            if not _alive(child):
                break
            await asyncio.sleep(0.1)
        assert not _alive(child)
    finally:
        pool.close()


async def test_full_queue_turns_jobs_away():
    pool = ExtractionPool(
        1, timeout_seconds=60, max_waiting=1, extract_job=hang_crash_or_tell_pid
    )
    try:
        running = asyncio.ensure_future(pool.run(job(b"hang")))
        waiting = asyncio.ensure_future(pool.run(job(b"pid")))
        await asyncio.sleep(0)
        with pytest.raises(ExtractionBusy):
            await pool.run(job(b"pid"))
        running.cancel()
        assert (await waiting).text.isdigit()
        assert (await pool.run(job(b"pid"))).text.isdigit()
    finally:
        pool.close()


async def test_job_that_waits_too_long_is_turned_away(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr("extraction.pool._MAX_WAIT_SECONDS", 0.5)
    pool = ExtractionPool(1, timeout_seconds=60, extract_job=hang_crash_or_tell_pid)
    try:
        running = asyncio.ensure_future(pool.run(job(b"hang")))
        await asyncio.sleep(0)
        with pytest.raises(ExtractionBusy, match="became free"):
            await pool.run(job(b"pid"))
        running.cancel()
        assert (await pool.run(job(b"pid"))).text.isdigit()
    finally:
        pool.close()
