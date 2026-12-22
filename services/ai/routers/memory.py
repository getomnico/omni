"""Memory endpoints for the settings page.

The web app passes the signed-in user in the `x-user-id` header, and callers
can only read or delete that user's own entries.
"""

from datetime import datetime

from fastapi import APIRouter, HTTPException, Path, Query, Request
from pydantic import BaseModel

from memory import MemoryProvider
from memory.interface import DEFAULT_LIST_LIMIT
from memory.types import Memory, MemoryView
from services.chat_memories import rebuild_memory_blocks
from state import AppState

router = APIRouter(prefix="/memories", tags=["memory"])


class MemoryResponse(BaseModel):
    id: str
    memory: str
    created_at: datetime

    @classmethod
    def of(cls, entry: Memory) -> "MemoryResponse":
        return cls(
            id=entry.id,
            memory=f"{entry.subject}: {entry.content}",
            created_at=entry.created_at,
        )


class MemoryListResponse(BaseModel):
    memories: list[MemoryResponse]


class DeletedResponse(BaseModel):
    status: str = "deleted"


def _require_user_id(request: Request) -> str:
    user_id = request.headers.get("x-user-id")
    if not user_id:
        raise HTTPException(status_code=401, detail="User ID required")
    return user_id


def _provider(request: Request) -> MemoryProvider:
    app_state: AppState = request.app.state
    return app_state.memory_provider


@router.get("")
async def list_memories(
    request: Request,
    limit: int = Query(DEFAULT_LIST_LIMIT, ge=1, le=500),
    offset: int = Query(0, ge=0),
) -> MemoryListResponse:
    user_id = _require_user_id(request)
    entries = await _provider(request).list_entries(user_id, limit=limit, offset=offset)
    return MemoryListResponse(memories=[MemoryResponse.of(e) for e in entries])


@router.delete("")
async def delete_all_memories(request: Request) -> DeletedResponse:
    user_id = _require_user_id(request)
    await _provider(request).delete_all(user_id, None)
    await rebuild_memory_blocks(user_id)
    return DeletedResponse()


@router.delete("/{memory_id}")
async def delete_memory(
    request: Request,
    memory_id: str = Path(..., description="Memory id to delete"),
) -> DeletedResponse:
    user_id = _require_user_id(request)
    deleted = await _provider(request).delete(
        user_id, memory_id, MemoryView.everything()
    )
    if not deleted:
        raise HTTPException(status_code=404, detail="Memory not found")
    await rebuild_memory_blocks(user_id)
    return DeletedResponse()
