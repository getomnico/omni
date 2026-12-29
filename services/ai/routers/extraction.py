"""Content extraction endpoint: the text of a file, for the connector
manager, which connectors send their files to."""

import asyncio
import logging
from collections.abc import Awaitable
from typing import Annotated, TypeVar

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from pydantic import BaseModel

from extraction.docling import DoclingOverloaded
from extraction.pool import ExtractionBusy, ExtractionFailed, ExtractionInterrupted
from extraction.service import ExtractionService
from extraction.spreadsheet import DEFAULT_MAX_ROWS

logger = logging.getLogger(__name__)
router = APIRouter(tags=["extraction"])
# Busy and interrupted answers carry no Retry-After, so connector-manager's
# EXTRACTION_RETRY_AFTER_SECONDS applies.

_DISCONNECT_POLL_SECONDS = 1.0
# nginx's code for a request the client closed before the answer.
_CLIENT_CLOSED_REQUEST = 499

T = TypeVar("T")


class ExtractResponse(BaseModel):
    text: str


class ClientDisconnected(Exception):
    pass


async def run_until_disconnected(request: Request, work: Awaitable[T]) -> T:
    """Awaits `work`, cancelling it when the client goes away: nobody would
    read its result, and it would hold an extraction worker meanwhile."""
    task = asyncio.ensure_future(work)
    try:
        while True:
            done, _ = await asyncio.wait({task}, timeout=_DISCONNECT_POLL_SECONDS)
            if done:
                return task.result()
            if await request.is_disconnected():
                raise ClientDisconnected
    finally:
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


@router.post("/extract", response_model=ExtractResponse)
async def extract(
    request: Request,
    file: Annotated[UploadFile, File()],
    mime_type: Annotated[str, Form()],
    filename: Annotated[str | None, Form()] = None,
    max_spreadsheet_rows: Annotated[int, Form(gt=0)] = DEFAULT_MAX_ROWS,
    max_text_bytes: Annotated[int | None, Form(gt=0)] = None,
) -> ExtractResponse:
    service: ExtractionService | None = request.app.state.extraction_service
    if service is None:
        raise HTTPException(status_code=503, detail="Content extraction is not ready")
    data = await file.read()
    try:
        text = await run_until_disconnected(
            request,
            service.extract_text(
                data, mime_type, filename, max_spreadsheet_rows, max_text_bytes
            ),
        )
    except ClientDisconnected as error:
        logger.info("Client went away; stopped extracting %r", filename)
        raise HTTPException(
            status_code=_CLIENT_CLOSED_REQUEST, detail="Client closed the request"
        ) from error
    except DoclingOverloaded as error:
        raise HTTPException(
            status_code=429,
            detail="Document conversion service is overloaded. Try again later.",
            headers={"Retry-After": str(error.retry_after_seconds)},
        ) from error
    except ExtractionBusy as error:
        raise HTTPException(
            status_code=429,
            detail="Content extraction is busy. Try again later.",
        ) from error
    except ExtractionInterrupted as error:
        logger.warning(
            "Extraction of %r (%s) interrupted: %s", filename, mime_type, error
        )
        raise HTTPException(
            status_code=503,
            detail=f"{error}. Try again later.",
        ) from error
    except ExtractionFailed as error:
        logger.warning("Failed to extract %r (%s): %s", filename, mime_type, error)
        raise HTTPException(status_code=422, detail=str(error)) from error
    return ExtractResponse(text=text)
