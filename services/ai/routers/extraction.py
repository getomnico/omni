"""Content extraction endpoint: the text of a file, for the connector
manager, which connectors send their files to."""

import logging
from typing import Annotated

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from pydantic import BaseModel

from extraction.docling import DoclingOverloaded
from extraction.pool import ExtractionFailed
from extraction.service import ExtractionService
from extraction.spreadsheet import DEFAULT_MAX_ROWS

logger = logging.getLogger(__name__)
router = APIRouter(tags=["extraction"])


class ExtractResponse(BaseModel):
    text: str


@router.post("/extract", response_model=ExtractResponse)
async def extract(
    request: Request,
    file: Annotated[UploadFile, File()],
    mime_type: Annotated[str, Form()],
    filename: Annotated[str | None, Form()] = None,
    max_spreadsheet_rows: Annotated[int, Form(gt=0)] = DEFAULT_MAX_ROWS,
) -> ExtractResponse:
    service: ExtractionService | None = request.app.state.extraction_service
    if service is None:
        raise HTTPException(status_code=503, detail="Content extraction is not ready")
    data = await file.read()
    try:
        text = await service.extract_text(
            data, mime_type, filename, max_spreadsheet_rows
        )
    except DoclingOverloaded as error:
        raise HTTPException(
            status_code=429,
            detail="Document conversion service is overloaded. Try again later.",
            headers={"Retry-After": str(error.retry_after_seconds)},
        ) from error
    except ExtractionFailed as error:
        logger.warning("Failed to extract %r (%s): %s", filename, mime_type, error)
        raise HTTPException(status_code=422, detail=str(error)) from error
    return ExtractResponse(text=text)
