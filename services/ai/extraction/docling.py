"""Client of the Docling conversion service (services/docling), which converts
documents to Markdown in queued jobs."""

import asyncio
import logging
import time
from enum import StrEnum

import httpx
from pydantic import BaseModel, ValidationError

logger = logging.getLogger(__name__)

# A conversion can take very long with Docling.
_CONVERSION_TIMEOUT_SECONDS = 2 * 60 * 60
_POLL_INTERVAL_SECONDS = 5.0
_REQUEST_TIMEOUT = httpx.Timeout(120.0, connect=10.0)
_DEFAULT_RETRY_AFTER_SECONDS = 30


class DoclingOverloaded(Exception):
    def __init__(self, retry_after_seconds: int):
        super().__init__(f"Docling is overloaded, retry after {retry_after_seconds}s")
        self.retry_after_seconds = retry_after_seconds


class DoclingFailed(Exception):
    """The conversion failed; the built-in extraction may still read the file."""


class _JobStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


class _SubmitResponse(BaseModel):
    job_id: str


class _JobResponse(BaseModel):
    status: _JobStatus
    markdown: str | None = None
    detail: str | None = None


class DoclingClient:
    def __init__(
        self,
        base_url: str,
        *,
        poll_interval_seconds: float = _POLL_INTERVAL_SECONDS,
        timeout_seconds: float = _CONVERSION_TIMEOUT_SECONDS,
    ):
        self._base_url = base_url.rstrip("/")
        self._poll_interval_seconds = poll_interval_seconds
        self._timeout_seconds = timeout_seconds

    async def convert(self, data: bytes, filename: str, preset: str) -> str:
        """Markdown of a document. `filename` tells Docling the format."""
        async with httpx.AsyncClient(timeout=_REQUEST_TIMEOUT) as client:
            job_id = await self._submit(client, data, filename, preset)
            started = time.monotonic()
            while time.monotonic() - started < self._timeout_seconds:
                job = await self._job(client, job_id)
                if job.status == _JobStatus.COMPLETED:
                    if job.markdown is None:
                        raise DoclingFailed(
                            "Docling completed the job without Markdown"
                        )
                    return job.markdown
                if job.status == _JobStatus.FAILED:
                    raise DoclingFailed(job.detail or "Docling conversion failed")
                await asyncio.sleep(self._poll_interval_seconds)
        raise DoclingFailed(
            f"Docling conversion timed out after {self._timeout_seconds:.0f}s"
        )

    async def _submit(
        self, client: httpx.AsyncClient, data: bytes, filename: str, preset: str
    ) -> str:
        try:
            response = await client.post(
                f"{self._base_url}/convert",
                params={"preset": preset},
                files={"file": (filename, data, "application/octet-stream")},
            )
        except httpx.HTTPError as error:
            raise DoclingFailed(
                f"Failed to submit the document to Docling: {error}"
            ) from error
        if response.status_code == 429:
            raise DoclingOverloaded(_retry_after(response))
        if response.status_code == 503:
            raise DoclingFailed("Docling is starting up")
        if response.is_error:
            raise DoclingFailed(
                f"Docling refused the document: {response.status_code} {response.text}"
            )
        try:
            return _SubmitResponse.model_validate_json(response.content).job_id
        except ValidationError as error:
            raise DoclingFailed(f"Unexpected Docling response: {error}") from error

    async def _job(self, client: httpx.AsyncClient, job_id: str) -> _JobResponse:
        try:
            response = await client.get(f"{self._base_url}/jobs/{job_id}")
        except httpx.HTTPError as error:
            raise DoclingFailed(f"Failed to poll the Docling job: {error}") from error
        if response.is_error:
            raise DoclingFailed(
                f"Failed to get the Docling job status: {response.status_code} {response.text}"
            )
        try:
            return _JobResponse.model_validate_json(response.content)
        except ValidationError as error:
            raise DoclingFailed(f"Unexpected Docling job response: {error}") from error


def _retry_after(response: httpx.Response) -> int:
    value = response.headers.get("retry-after")
    try:
        return int(value) if value is not None else _DEFAULT_RETRY_AFTER_SECONDS
    except ValueError:
        return _DEFAULT_RETRY_AFTER_SECONDS
