"""The worker processes that run extraction jobs."""

import os
import time

import pytest

from extraction.extractor import Extraction, ExtractionJob
from extraction.pool import ExtractionFailed, ExtractionPool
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
        with pytest.raises(ExtractionFailed, match="did not finish"):
            await pool.run(job(b"hang"))
        assert (await pool.run(job(b"pid"))).text != first.text
    finally:
        pool.close()


async def test_crashed_worker_is_replaced():
    pool = ExtractionPool(1, timeout_seconds=60, extract_job=hang_crash_or_tell_pid)
    try:
        with pytest.raises(ExtractionFailed, match="stopped unexpectedly"):
            await pool.run(job(b"crash"))
        assert (await pool.run(job(b"pid"))).text.isdigit()
    finally:
        pool.close()
