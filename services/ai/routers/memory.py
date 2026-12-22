"""Memory management endpoints for the web app.

The user identity is taken from the `x-user-id` header the web app attaches,
never from the request body, so callers can only reach their own entries.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel

from memory.interface import MemoryProvider
from memory.types import (
    CoreMemoryFullError,
    Memory,
    MemoryAuthor,
    MemoryKind,
    MemoryLocation,
    MemoryNotFoundError,
    MemoryRevision,
    MemoryScope,
    MemorySource,
    MemoryStoreError,
    MemorySubjectConflictError,
    MemoryView,
    NotesFullError,
    SaveMemoryRequest,
)
from state import AppState

router = APIRouter(prefix="/memories", tags=["memory"])

MAX_PAGE_SIZE = 1000
ALL_ENTRIES = MemoryView.everything()


class MemoryResponse(BaseModel):
    id: str
    scope: MemoryScope
    project_id: str | None
    kind: MemoryKind
    subject: str
    content: str
    source: MemorySource
    source_chat_id: str | None
    expires_at: datetime | None
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_memory(cls, memory: Memory) -> "MemoryResponse":
        return cls(
            id=memory.id,
            scope=memory.location.scope,
            project_id=memory.location.project_id,
            kind=memory.kind,
            subject=memory.subject,
            content=memory.content,
            source=memory.source,
            source_chat_id=memory.source_chat_id,
            expires_at=memory.expires_at,
            created_at=memory.created_at,
            updated_at=memory.updated_at,
        )


class MemoryListResponse(BaseModel):
    memories: list[MemoryResponse]
    has_more: bool


class RevisionResponse(BaseModel):
    id: str
    subject: str
    content: str
    source: MemorySource
    source_chat_id: str | None
    written_at: datetime
    replaced_at: datetime

    @classmethod
    def from_revision(cls, revision: MemoryRevision) -> "RevisionResponse":
        return cls(
            id=revision.id,
            subject=revision.subject,
            content=revision.content,
            source=revision.source,
            source_chat_id=revision.source_chat_id,
            written_at=revision.written_at,
            replaced_at=revision.replaced_at,
        )


class RevisionListResponse(BaseModel):
    revisions: list[RevisionResponse]


class CreateMemoryBody(BaseModel):
    kind: MemoryKind
    subject: str
    content: str
    project_id: str | None = None


class UpdateMemoryBody(BaseModel):
    kind: MemoryKind
    subject: str
    content: str


class DeletedResponse(BaseModel):
    deleted: int


def _require_user_id(request: Request) -> str:
    user_id = request.headers.get("x-user-id")
    if not user_id:
        raise HTTPException(status_code=401, detail="User ID required")
    return user_id


def _provider(request: Request) -> MemoryProvider:
    app_state: AppState = request.app.state
    return app_state.memory_provider


def _location(
    scope: MemoryScope | None, project_id: str | None
) -> MemoryLocation | None:
    if project_id is not None:
        if scope == MemoryScope.USER:
            raise HTTPException(
                status_code=422, detail="project_id does not apply to user scope"
            )
        return MemoryLocation.project(project_id)
    if scope == MemoryScope.PROJECT:
        raise HTTPException(
            status_code=422, detail="project_id is required for project scope"
        )
    return MemoryLocation.user() if scope == MemoryScope.USER else None


def _user_author(user_id: str) -> MemoryAuthor:
    return MemoryAuthor(user_id=user_id, source=MemorySource.USER)


@contextmanager
def _store_errors() -> Iterator[None]:
    """Turn a refused write into a response the settings page can show as it is."""
    try:
        yield
    except MemoryNotFoundError as e:
        raise HTTPException(status_code=404, detail="Memory not found") from e
    except MemorySubjectConflictError as e:
        raise HTTPException(
            status_code=409,
            detail=f"You already have an entry called {e.existing.subject!r}.",
        ) from e
    except CoreMemoryFullError as e:
        raise HTTPException(
            status_code=409,
            detail="Always remembered is full. Shorten or delete an entry, or save this as a note.",
        ) from e
    except NotesFullError as e:
        raise HTTPException(
            status_code=409,
            detail=f"Notes are full ({e.limit} entries). Delete one first.",
        ) from e
    except MemoryStoreError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e


@router.get("", response_model=MemoryListResponse)
async def list_memories(
    request: Request,
    kind: MemoryKind | None = None,
    scope: MemoryScope | None = None,
    project_id: str | None = None,
    q: str | None = None,
    limit: int = Query(100, ge=1, le=MAX_PAGE_SIZE),
    offset: int = Query(0, ge=0),
) -> MemoryListResponse:
    user_id = _require_user_id(request)
    entries = await _provider(request).list_entries(
        user_id,
        location=_location(scope, project_id),
        kind=kind,
        # One extra row tells whether there is another page.
        limit=limit + 1,
        offset=offset,
        text=q.strip() or None if q else None,
    )
    return MemoryListResponse(
        memories=[MemoryResponse.from_memory(m) for m in entries[:limit]],
        has_more=len(entries) > limit,
    )


@router.post("", response_model=MemoryResponse, status_code=201)
async def create_memory(request: Request, body: CreateMemoryBody) -> MemoryResponse:
    user_id = _require_user_id(request)
    location = (
        MemoryLocation.project(body.project_id)
        if body.project_id is not None
        else MemoryLocation.user()
    )
    with _store_errors():
        result = await _provider(request).save(
            SaveMemoryRequest(
                user_id=user_id,
                view=ALL_ENTRIES,
                location=location,
                kind=body.kind,
                subject=body.subject,
                content=body.content,
                author=_user_author(user_id),
                create_only=True,
            )
        )
    return MemoryResponse.from_memory(result.memory)


@router.delete("", response_model=DeletedResponse)
async def delete_all_memories(
    request: Request,
    scope: MemoryScope | None = None,
    project_id: str | None = None,
) -> DeletedResponse:
    """Delete every entry, or every entry of one scope or project."""
    user_id = _require_user_id(request)
    deleted = await _provider(request).delete_all(user_id, _location(scope, project_id))
    return DeletedResponse(deleted=deleted)


@router.get("/{memory_id}", response_model=MemoryResponse)
async def get_memory(request: Request, memory_id: str) -> MemoryResponse:
    user_id = _require_user_id(request)
    memory = await _provider(request).get(user_id, memory_id, ALL_ENTRIES)
    if memory is None:
        raise HTTPException(status_code=404, detail="Memory not found")
    return MemoryResponse.from_memory(memory)


@router.put("/{memory_id}", response_model=MemoryResponse)
async def update_memory(
    request: Request, memory_id: str, body: UpdateMemoryBody
) -> MemoryResponse:
    user_id = _require_user_id(request)
    provider = _provider(request)
    current = await provider.get(user_id, memory_id, ALL_ENTRIES)
    if current is None:
        raise HTTPException(status_code=404, detail="Memory not found")
    with _store_errors():
        result = await provider.save(
            SaveMemoryRequest(
                user_id=user_id,
                view=ALL_ENTRIES,
                location=current.location,
                kind=body.kind,
                subject=body.subject,
                content=body.content,
                author=_user_author(user_id),
                memory_id=memory_id,
            )
        )
    return MemoryResponse.from_memory(result.memory)


@router.delete("/{memory_id}", response_model=DeletedResponse)
async def delete_memory(request: Request, memory_id: str) -> DeletedResponse:
    user_id = _require_user_id(request)
    if not await _provider(request).delete(user_id, memory_id, ALL_ENTRIES):
        raise HTTPException(status_code=404, detail="Memory not found")
    return DeletedResponse(deleted=1)


@router.get("/{memory_id}/revisions", response_model=RevisionListResponse)
async def list_revisions(request: Request, memory_id: str) -> RevisionListResponse:
    user_id = _require_user_id(request)
    revisions = await _provider(request).list_revisions(user_id, memory_id, ALL_ENTRIES)
    return RevisionListResponse(
        revisions=[RevisionResponse.from_revision(r) for r in revisions]
    )


@router.post(
    "/{memory_id}/revisions/{revision_id}/restore", response_model=MemoryResponse
)
async def restore_revision(
    request: Request, memory_id: str, revision_id: str
) -> MemoryResponse:
    user_id = _require_user_id(request)
    with _store_errors():
        result = await _provider(request).restore_revision(
            user_id, memory_id, revision_id, ALL_ENTRIES, _user_author(user_id)
        )
    return MemoryResponse.from_memory(result.memory)
