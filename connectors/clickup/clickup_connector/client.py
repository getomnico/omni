"""Async HTTP client for the ClickUp API."""

import asyncio
import logging
import time
from collections.abc import AsyncIterator, Iterator
from typing import Any

import httpx

from .config import (
    DOCS_PER_PAGE,
    INITIAL_BACKOFF_SECONDS,
    MAX_COMMENT_COUNT,
    MAX_RETRIES,
    TASKS_PER_PAGE,
)
from .models import (
    ClickUpApiComment,
    ClickUpApiDoc,
    ClickUpApiDocPage,
    ClickUpApiFolder,
    ClickUpApiList,
    ClickUpApiSpace,
    ClickUpApiTask,
    ClickUpApiWorkspace,
)

logger = logging.getLogger(__name__)

BASE_URL = "https://api.clickup.com"


def _walk_pages(pages: list[ClickUpApiDocPage]) -> Iterator[ClickUpApiDocPage]:
    for page in pages:
        yield page
        yield from _walk_pages(page.get("pages", []))


TOKEN_OWNER_PATH = "/api/v2/user"
WORKSPACES_PATH = "/api/v2/team"


class ClickUpError(Exception):
    """Base exception for ClickUp API errors."""


class AuthenticationError(ClickUpError):
    """Invalid or expired token (401)."""


class NotFoundError(ClickUpError):
    """The object doesn't exist, or the token's owner can't open it (404)."""


class NotAuthorizedError(ClickUpError):
    """The token works, but not for this object (401)."""


class RateLimitError(ClickUpError):
    """Rate limit exceeded (429)."""


class ClickUpClient:
    """Thin async wrapper around the ClickUp REST API."""

    def __init__(self, token: str, base_url: str | None = None):
        self._client = httpx.AsyncClient(
            base_url=base_url or BASE_URL,
            headers={"Authorization": token},
            timeout=30.0,
        )

    async def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        """Make an HTTP request with rate-limit retry and error handling."""
        backoff = INITIAL_BACKOFF_SECONDS
        for attempt in range(MAX_RETRIES + 1):
            try:
                resp = await self._client.request(method, path, **kwargs)
            except httpx.HTTPError as e:
                raise ClickUpError(f"Request to {path} failed: {e!r}") from e

            if resp.status_code == 429:
                reset = resp.headers.get("X-RateLimit-Reset")
                if reset:
                    wait = max(float(reset) - time.time(), 1.0)
                else:
                    wait = backoff
                logger.warning(
                    "Rate limited, waiting %.1fs (attempt %d)", wait, attempt + 1
                )
                await asyncio.sleep(wait)
                backoff *= 2
                continue

            if resp.status_code == 401:
                if path not in (TOKEN_OWNER_PATH, WORKSPACES_PATH):
                    # Raises AuthenticationError if the token itself is the problem.
                    await self._request("GET", TOKEN_OWNER_PATH)
                    raise NotAuthorizedError(f"The ClickUp token can't open {path}")
                raise AuthenticationError("Invalid or expired ClickUp token")

            if resp.status_code >= 500:
                if attempt < MAX_RETRIES:
                    logger.warning(
                        "Server error %d, retrying in %.1fs", resp.status_code, backoff
                    )
                    await asyncio.sleep(backoff)
                    backoff *= 2
                    continue
                raise ClickUpError(f"Server error {resp.status_code}: {resp.text}")

            if resp.status_code == 404:
                raise NotFoundError(f"Not found: {path}")

            if resp.status_code >= 400:
                raise ClickUpError(f"Error {resp.status_code}: {resp.text}")

            return resp.json()

        raise ClickUpError("Max retries exceeded")

    # ── Workspaces / Teams ──────────────────────────────────────────

    async def get_workspaces(self) -> list[ClickUpApiWorkspace]:
        """List authorized workspaces. Also validates the token."""
        data = await self._request("GET", WORKSPACES_PATH)
        return data.get("teams", [])

    async def get_token_owner_email(self) -> str:
        data = await self._request("GET", TOKEN_OWNER_PATH)
        return data["user"]["email"]

    # ── Access (v3 API) ─────────────────────────────────────────────

    async def has_own_access(self, team_id: str, task: ClickUpApiTask) -> bool:
        """Whether the task may have other readers than its list."""
        data = await self._request(
            "GET", f"/api/v3/workspaces/{team_id}/task/{task['id']}/acls"
        )
        # The fields are optional. A task without them may be private.
        if data["data"].get("private") is not False:
            return True
        # For a subtask, the private parent may be a task.
        return bool(
            task.get("parent") and data["data"].get("parent_private") is not False
        )

    async def get_access(
        self, team_id: str, kind: str, object_id: str
    ) -> tuple[bool, set[str]]:
        """Return whether the object is private, and the ids of the users it's
        shared with. All members of the workspace can open it if it isn't private."""
        path = f"/api/v3/workspaces/{team_id}/{kind}/{object_id}/acls/effective"
        data = await self._request("GET", path)
        private = data["data"]["effective_private"] is not False
        user_ids: set[str] = set()
        params: dict[str, Any] = {"limit": 100}
        while True:
            page = await self._request("GET", f"{path}/entries", params=params)
            user_ids.update(str(entry["id"]) for entry in page["data"])
            if not page["next_cursor"]:
                return private, user_ids
            params["cursor"] = page["next_cursor"]

    # ── Hierarchy (for name lookups) ────────────────────────────────

    async def list_spaces(self, team_id: str) -> list[ClickUpApiSpace]:
        data = await self._request("GET", f"/api/v2/team/{team_id}/space")
        return data.get("spaces", [])

    async def list_folders(self, space_id: str) -> list[ClickUpApiFolder]:
        data = await self._request("GET", f"/api/v2/space/{space_id}/folder")
        return data.get("folders", [])

    async def list_lists_in_folder(self, folder_id: str) -> list[ClickUpApiList]:
        data = await self._request("GET", f"/api/v2/folder/{folder_id}/list")
        return data.get("lists", [])

    async def list_folderless_lists(self, space_id: str) -> list[ClickUpApiList]:
        data = await self._request("GET", f"/api/v2/space/{space_id}/list")
        return data.get("lists", [])

    # ── Tasks ───────────────────────────────────────────────────────

    async def list_tasks_page(
        self,
        team_id: str,
        page: int,
        *,
        include_closed: bool = True,
        subtasks: bool = True,
        date_updated_gt: int | None = None,
    ) -> list[ClickUpApiTask]:
        """Fetch one page of tasks from the workspace endpoint."""
        params: dict[str, Any] = {
            "page": page,
            "subtasks": str(subtasks).lower(),
            "include_closed": str(include_closed).lower(),
        }
        if date_updated_gt is not None:
            params["date_updated_gt"] = str(date_updated_gt)

        data = await self._request("GET", f"/api/v2/team/{team_id}/task", params=params)
        return data.get("tasks", [])

    async def list_tasks(
        self,
        team_id: str,
        *,
        include_closed: bool = True,
        subtasks: bool = True,
        date_updated_gt: int | None = None,
    ) -> AsyncIterator[ClickUpApiTask]:
        """Paginate through tasks in a workspace via the filtered team endpoint."""
        page = 0
        while True:
            tasks = await self.list_tasks_page(
                team_id,
                page,
                include_closed=include_closed,
                subtasks=subtasks,
                date_updated_gt=date_updated_gt,
            )
            for task in tasks:
                yield task

            if len(tasks) < TASKS_PER_PAGE:
                break
            page += 1

    async def get_task(self, task_id: str) -> ClickUpApiTask:
        return await self._request("GET", f"/api/v2/task/{task_id}")

    # ── Comments ────────────────────────────────────────────────────

    async def get_task_comments(self, task_id: str) -> list[ClickUpApiComment]:
        """Fetch comments for a task, capped at MAX_COMMENT_COUNT."""
        comments: list[ClickUpApiComment] = []
        start: int | None = None
        start_id: str | None = None

        while len(comments) < MAX_COMMENT_COUNT:
            params: dict[str, Any] = {}
            if start is not None and start_id is not None:
                params["start"] = str(start)
                params["start_id"] = start_id

            data = await self._request(
                "GET", f"/api/v2/task/{task_id}/comment", params=params
            )
            batch = data.get("comments", [])
            if not batch:
                break

            comments.extend(batch)

            # ClickUp comment pagination: use last comment's date + id
            last = batch[-1]
            start = int(last.get("date", 0))
            start_id = last.get("id")

            if len(batch) < 25:
                break

        return comments[:MAX_COMMENT_COUNT]

    # ── Docs (v3 API) ──────────────────────────────────────────────

    async def list_docs_page(
        self, workspace_id: str, cursor: str | None = None
    ) -> tuple[list[ClickUpApiDoc], str | None]:
        """Fetch one cursor page of docs from the v3 API."""
        params: dict[str, Any] = {"limit": DOCS_PER_PAGE}
        if cursor is not None:
            params["cursor"] = cursor
        data = await self._request(
            "GET", f"/api/v3/workspaces/{workspace_id}/docs", params=params
        )
        next_cursor = data.get("next_cursor")
        return data["docs"], (next_cursor if isinstance(next_cursor, str) else None)

    async def list_docs(self, workspace_id: str) -> AsyncIterator[ClickUpApiDoc]:
        """List docs in a workspace via the v3 cursor-paginated API."""
        cursor: str | None = None
        while True:
            docs, next_cursor = await self.list_docs_page(workspace_id, cursor)
            for doc in docs:
                yield doc
            if not next_cursor:
                break
            cursor = next_cursor

    async def get_doc_pages(
        self, workspace_id: str, doc_id: str
    ) -> list[ClickUpApiDocPage]:
        """Return all pages of a doc, each followed by its subpages."""
        path = f"/api/v3/workspaces/{workspace_id}/docs/{doc_id}/pages"
        data = await self._request("GET", path)
        if not isinstance(data, list):
            raise ClickUpError(f"{path} didn't return a list of pages")
        return list(_walk_pages(data))

    # ── Lifecycle ───────────────────────────────────────────────────

    async def close(self) -> None:
        await self._client.aclose()
