"""Thin async wrapper over Microsoft Graph REST API with retry logic."""

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from functools import wraps
from typing import Any

import httpx

from .auth import MSGraphAuth

logger = logging.getLogger(__name__)

GRAPH_BASE_URL = "https://graph.microsoft.com/v1.0"

DIRECTORY_USER_FIELDS = (
    "id,accountEnabled,mail,userPrincipalName,displayName,givenName,surname,"
    "jobTitle,department,companyName,officeLocation,employeeId,employeeType,"
    "employeeOrgData"
)


class GraphAPIError(Exception):
    """Base exception for Graph API errors.

    Preserves Graph's structured error body (`error.code`, `innerError.code`,
    `request-id`) when available so callers can log root-cause information
    instead of just the HTTP status. See
    https://learn.microsoft.com/en-us/graph/errors for the response shape.
    """

    def __init__(
        self,
        message: str,
        status_code: int | None = None,
        error_code: str | None = None,
        inner_error_code: str | None = None,
        request_id: str | None = None,
        body: str | None = None,
    ):
        super().__init__(message)
        self.status_code = status_code
        self.error_code = error_code
        self.inner_error_code = inner_error_code
        self.request_id = request_id
        self.body = body

    def diagnostic(self) -> str:
        parts = [f"status={self.status_code}"]
        if self.error_code:
            parts.append(f"code={self.error_code}")
        if self.inner_error_code:
            parts.append(f"inner_code={self.inner_error_code}")
        if self.request_id:
            parts.append(f"request_id={self.request_id}")
        parts.append(f"message={super().__str__()}")
        return " ".join(parts)


def _parse_graph_error(response: httpx.Response) -> dict[str, str | None]:
    """Extract structured fields from a Graph error response body."""
    try:
        body = response.json()
    except (json.JSONDecodeError, ValueError):
        return {
            "message": response.text,
            "error_code": None,
            "inner_error_code": None,
            "request_id": None,
            "body": response.text,
        }
    err = body.get("error", {}) if isinstance(body, dict) else {}
    inner = err.get("innerError") or err.get("innererror") or {}
    return {
        "message": err.get("message") or response.text,
        "error_code": err.get("code"),
        "inner_error_code": inner.get("code") if isinstance(inner, dict) else None,
        "request_id": (inner.get("request-id") if isinstance(inner, dict) else None),
        "body": response.text,
    }


def _raise_graph_error(response: httpx.Response, source: httpx.HTTPStatusError) -> None:
    parsed = _parse_graph_error(response)
    cls = AuthenticationError if response.status_code == 401 else GraphAPIError
    raise cls(
        parsed["message"] or f"HTTP {response.status_code}",
        status_code=response.status_code,
        error_code=parsed["error_code"],
        inner_error_code=parsed["inner_error_code"],
        request_id=parsed["request_id"],
        body=parsed["body"],
    ) from source


class AuthenticationError(GraphAPIError):
    """Invalid or expired credentials (401)."""

    pass


def with_retry(max_retries: int = 3, base_delay: float = 1.0):
    """Decorator for retrying Graph API calls with exponential backoff.

    Handles:
    - 429 Rate Limit: Wait for Retry-After header (unlimited retries)
    - 5xx Server Error: Exponential backoff (limited retries)
    - 401 Unauthorized: Re-authenticate once, then fail
    """

    def decorator(func):
        @wraps(func)
        async def wrapper(self, *args, **kwargs):
            last_exception = None
            error_retries = 0
            auth_retried = False

            while True:
                try:
                    return await func(self, *args, **kwargs)
                except httpx.HTTPStatusError as e:
                    last_exception = e
                    status = e.response.status_code

                    if status == 401:
                        if auth_retried:
                            _raise_graph_error(e.response, e)
                        auth_retried = True
                        logger.warning("Got 401, refreshing token and retrying")
                        self._refresh_token()
                        continue

                    if status == 429:
                        retry_after = int(e.response.headers.get("Retry-After", "10"))
                        logger.warning("Rate limited. Waiting %ds", retry_after)
                        await asyncio.sleep(retry_after)
                        continue

                    if status >= 500:
                        error_retries += 1
                        if error_retries > max_retries:
                            break
                        delay = base_delay * (2 ** (error_retries - 1))
                        logger.warning(
                            "Server error %d. Retrying in %.1fs (%d/%d)",
                            status,
                            delay,
                            error_retries,
                            max_retries,
                        )
                        await asyncio.sleep(delay)
                        continue

                    _raise_graph_error(e.response, e)

            raise GraphAPIError(
                f"Max retries exceeded: {last_exception}"
            ) from last_exception

        return wrapper

    return decorator


class GraphClient:
    """Async client for Microsoft Graph API v1.0."""

    def __init__(
        self,
        auth: MSGraphAuth,
        http_client: httpx.AsyncClient | None = None,
        base_url: str = GRAPH_BASE_URL,
    ):
        self._auth = auth
        self._client = http_client or httpx.AsyncClient(
            base_url=base_url,
            timeout=httpx.Timeout(30.0, connect=10.0),
        )
        self._refresh_token()

    def _refresh_token(self) -> None:
        token = self._auth.get_token()
        self._client.headers["Authorization"] = f"Bearer {token}"

    async def close(self) -> None:
        await self._client.aclose()

    @with_retry(max_retries=3)
    async def get(
        self, url: str, params: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Execute a GET request against the Graph API."""
        response = await self._client.get(url, params=params)
        response.raise_for_status()
        return response.json()

    @with_retry(max_retries=3)
    async def get_binary(self, url: str) -> bytes:
        """Execute a GET request that returns binary content (file downloads)."""
        response = await self._client.get(url, follow_redirects=True)
        response.raise_for_status()
        return response.content

    @with_retry(max_retries=3)
    async def _post(self, url: str, json: dict[str, Any]) -> dict[str, Any]:
        """Execute a POST request with a JSON body against the Graph API."""
        response = await self._client.post(url, json=json)
        response.raise_for_status()
        return response.json()

    async def get_paginated(
        self,
        url: str,
        params: dict[str, Any] | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        """Follow @odata.nextLink pagination, yielding individual items."""
        next_url: str | None = url
        next_params = params

        while next_url:
            data = await self.get(next_url, params=next_params)
            for item in data.get("value", []):
                yield item

            next_link = data.get("@odata.nextLink")
            if next_link:
                # nextLink is an absolute URL with params baked in
                next_url = next_link
                next_params = None
            else:
                next_url = None

    async def get_delta_pages(
        self,
        url: str,
        delta_token: str | None = None,
        params: dict[str, Any] | None = None,
    ) -> AsyncIterator[tuple[list[dict[str, Any]], str | None, str | None]]:
        """Execute a delta query, yielding one page at a time.

        Yields (items, next_link, delta_link) tuples. For intermediate pages,
        next_link is set and delta_link is None. For the final page, next_link
        is None and delta_link is the @odata.deltaLink to resume from next run.

        Either next_link or delta_link can be stored as the resume token —
        both are absolute URLs accepted by `delta_token` on subsequent calls.
        """
        if delta_token:
            next_url: str | None = delta_token
            next_params = None
        else:
            next_url = url
            next_params = params

        while next_url:
            data = await self.get(next_url, params=next_params)
            items: list[dict[str, Any]] = data.get("value", [])
            next_link = data.get("@odata.nextLink")
            delta_link = data.get("@odata.deltaLink") if not next_link else None
            yield items, next_link, delta_link
            next_url = next_link
            next_params = None

    async def get_delta(
        self,
        url: str,
        delta_token: str | None = None,
        params: dict[str, Any] | None = None,
    ) -> tuple[list[dict[str, Any]], str | None]:
        """Execute a delta query, following all pages.

        Returns (items, new_delta_token). On first call, pass delta_token=None
        for a full snapshot. On subsequent calls, pass the previously returned
        delta_token for incremental changes.
        """
        all_items: list[dict[str, Any]] = []
        new_delta_token: str | None = None
        async for items, _next_link, delta_link in self.get_delta_pages(
            url, delta_token=delta_token, params=params
        ):
            all_items.extend(items)
            if delta_link:
                new_delta_token = delta_link
        return all_items, new_delta_token

    async def list_users(self) -> list[dict[str, Any]]:
        """Enumerate all users in the tenant."""
        users: list[dict[str, Any]] = []
        async for user in self.get_paginated(
            "/users",
            params={"$select": "id,displayName,mail,userPrincipalName"},
        ):
            users.append(user)
        return users

    async def list_directory_users(self) -> list[dict[str, Any]]:
        """Enumerate all users with their profile fields and manager ID."""
        users: list[dict[str, Any]] = []
        async for user in self.get_paginated(
            "/users",
            params={
                "$select": DIRECTORY_USER_FIELDS,
                "$expand": "manager($select=id)",
            },
        ):
            users.append(user)
        return users

    async def search_users(self, query: str, limit: int = 20) -> list[dict[str, Any]]:
        """Search users by displayName or mail using $filter with startsWith."""
        filter_expr = f"startswith(displayName,'{query}') or startswith(mail,'{query}')"
        data = await self.get(
            "/users",
            params={
                "$filter": filter_expr,
                "$select": "id,displayName,mail,userPrincipalName",
                "$top": str(limit),
            },
        )
        return data.get("value", [])

    async def list_groups(self) -> list[dict[str, Any]]:
        """Enumerate all groups in the tenant."""
        groups: list[dict[str, Any]] = []
        async for group in self.get_paginated(
            "/groups",
            params={
                "$select": "id,displayName,mail,mailEnabled,securityEnabled",
            },
        ):
            groups.append(group)
        return groups

    async def list_group_members(self, group_id: str) -> list[dict[str, Any]]:
        """Enumerate all members of a group."""
        members: list[dict[str, Any]] = []
        async for member in self.get_paginated(
            f"/groups/{group_id}/members",
            params={"$select": "id,displayName,mail,userPrincipalName"},
        ):
            members.append(member)
        return members

    async def list_group_owners(self, group_id: str) -> list[dict[str, Any]]:
        """Enumerate owners of a group. Used as a fallback when member
        enumeration returns empty (e.g., permission-scoped views)."""
        owners: list[dict[str, Any]] = []
        async for owner in self.get_paginated(
            f"/groups/{group_id}/owners",
            params={"$select": "id,displayName,mail,userPrincipalName"},
        ):
            owners.append(owner)
        return owners

    async def get_drive_item_metadata(
        self, drive_id: str, item_id: str
    ) -> dict[str, Any]:
        """Fetch name and file info for a drive item."""
        return await self.get(
            f"/drives/{drive_id}/items/{item_id}",
            params={"$select": "id,name,file"},
        )

    async def list_item_permissions(
        self, drive_id: str, item_id: str
    ) -> list[dict[str, Any]]:
        """List sharing permissions on a driveItem."""
        permissions: list[dict[str, Any]] = []
        async for perm in self.get_paginated(
            f"/drives/{drive_id}/items/{item_id}/permissions",
        ):
            permissions.append(perm)
        return permissions

    async def list_drive_root_permissions(self, drive_id: str) -> list[dict[str, Any]]:
        """List permissions on the drive root. Used as a baseline for items
        that inherit from the drive (the default for SharePoint libraries)."""
        permissions: list[dict[str, Any]] = []
        async for perm in self.get_paginated(
            f"/drives/{drive_id}/root/permissions",
        ):
            permissions.append(perm)
        return permissions

    async def list_site_drives(self, site_id: str) -> list[dict[str, Any]]:
        """Enumerate all document libraries (drives) on a SharePoint site."""
        drives: list[dict[str, Any]] = []
        async for drive in self.get_paginated(
            f"/sites/{site_id}/drives",
            params={"$select": "id,name,driveType,webUrl,owner"},
        ):
            drives.append(drive)
        return drives

    async def get_site_diagnostic(self, site_id: str) -> dict[str, Any]:
        """Fetch site fields useful for classifying access-denied root causes.

        `isPersonalSite` and `siteCollection.archivalDetails` are the only
        properties Microsoft documents as stable signals — see
        https://learn.microsoft.com/en-us/graph/api/resources/site and
        https://learn.microsoft.com/en-us/graph/api/resources/sitearchivaldetails.
        """
        return await self.get(
            f"/sites/{site_id}",
            params={"$select": "id,webUrl,isPersonalSite,siteCollection"},
        )

    async def list_teams(self) -> list[dict[str, Any]]:
        """List all teams in the tenant (M365 groups with Teams provisioned)."""
        teams: list[dict[str, Any]] = []
        async for team in self.get_paginated(
            "/groups",
            params={
                "$filter": "resourceProvisioningOptions/Any(x:x eq 'Team')",
                "$select": "id,displayName,mail,description",
            },
        ):
            teams.append(team)
        return teams

    async def list_team_channels(self, team_id: str) -> list[dict[str, Any]]:
        """List all channels in a team."""
        channels: list[dict[str, Any]] = []
        async for channel in self.get_paginated(
            f"/teams/{team_id}/channels",
            params={"$select": "id,displayName,membershipType,description"},
        ):
            channels.append(channel)
        return channels

    async def list_channel_members(
        self, team_id: str, channel_id: str
    ) -> list[dict[str, Any]]:
        """List members of a channel (for private/shared channels)."""
        members: list[dict[str, Any]] = []
        async for member in self.get_paginated(
            f"/teams/{team_id}/channels/{channel_id}/members",
        ):
            members.append(member)
        return members

    async def list_message_attachments(
        self, user_id: str, message_id: str
    ) -> list[dict[str, Any]]:
        """Fetch file attachments for an Outlook message.

        Returns only file attachments (not item or reference attachments),
        excluding inline attachments (embedded images).
        """
        attachments: list[dict[str, Any]] = []
        base = f"/users/{user_id}/messages/{message_id}/attachments"
        async for att in self.get_paginated(
            base,
            params={"$select": "id,name,contentType,size,isInline"},
        ):
            if att.get("@odata.type") != "#microsoft.graph.fileAttachment":
                continue
            if att.get("isInline", False):
                continue
            # Fetch individually to get contentBytes (excluded from list responses)
            full = await self.get(f"{base}/{att['id']}")
            attachments.append(full)
        return attachments

    async def list_calendar_events(
        self,
        start: str,
        end: str,
        top: int = 25,
    ) -> list[dict[str, Any]]:
        """List the caller's calendar events overlapping [start, end].

        `start`/`end` are ISO 8601 datetimes (Graph calendarView bounds).
        Requires a delegated token — app-only tokens cannot address /me.
        """
        data = await self.get(
            "/me/calendarView",
            params={
                "startDateTime": start,
                "endDateTime": end,
                "$select": "id,subject,start,end,location,organizer,attendees,"
                "webLink,isAllDay,isCancelled,bodyPreview",
                "$top": str(top),
            },
        )
        return data.get("value", [])

    async def create_event(self, event: dict[str, Any]) -> dict[str, Any]:
        """Create an event on the caller's default calendar."""
        return await self._post("/me/events", json=event)

    async def get_channel_messages_delta(
        self,
        team_id: str,
        channel_id: str,
        delta_token: str | None = None,
        filter_from: str | None = None,
    ) -> tuple[list[dict[str, Any]], str | None]:
        """Fetch channel messages using delta query for incremental sync.

        If filter_from is set (ISO datetime) and delta_token is None,
        adds $filter=lastModifiedDateTime gt <date> to scope the query.
        """
        params: dict[str, str] = {}
        if filter_from and delta_token is None:
            params["$filter"] = f"lastModifiedDateTime gt {filter_from}"
        return await self.get_delta(
            f"/teams/{team_id}/channels/{channel_id}/messages/delta",
            delta_token=delta_token,
            params=params,
        )

    async def list_channel_messages(
        self,
        team_id: str,
        channel_id: str,
        filter_from: str | None = None,
    ) -> list[dict[str, Any]]:
        """List channel messages without delta query (fallback for channels
        that don't support delta, e.g. certain private channels)."""
        params: dict[str, str] = {"$top": "50"}
        if filter_from:
            params["$filter"] = f"lastModifiedDateTime gt {filter_from}"
        messages: list[dict[str, Any]] = []
        async for msg in self.get_paginated(
            f"/teams/{team_id}/channels/{channel_id}/messages",
            params=params,
        ):
            messages.append(msg)
        return messages

    async def list_message_replies(
        self, team_id: str, channel_id: str, message_id: str
    ) -> list[dict[str, Any]]:
        """List all replies to a channel message."""
        replies: list[dict[str, Any]] = []
        async for reply in self.get_paginated(
            f"/teams/{team_id}/channels/{channel_id}/messages/{message_id}/replies",
        ):
            replies.append(reply)
        return replies

    async def list_user_chats(self, user_id: str) -> list[dict[str, Any]]:
        """List all chats for a user, with members expanded."""
        chats: list[dict[str, Any]] = []
        async for chat in self.get_paginated(
            f"/users/{user_id}/chats",
            params={
                "$select": "id,topic,chatType,createdDateTime,lastUpdatedDateTime",
                "$expand": "members",
            },
        ):
            chats.append(chat)
        return chats

    async def list_chat_messages(
        self,
        chat_id: str,
        filter_from: str | None = None,
    ) -> list[dict[str, Any]]:
        """List messages in a chat with optional time filter for incremental sync."""
        params: dict[str, str] = {
            "$orderby": "lastModifiedDateTime desc",
            "$top": "50",
        }
        if filter_from:
            params["$filter"] = f"lastModifiedDateTime gt {filter_from}"
            # $filter requires matching $orderby
            params["$orderby"] = "lastModifiedDateTime desc"
        messages: list[dict[str, Any]] = []
        async for msg in self.get_paginated(
            f"/chats/{chat_id}/messages",
            params=params,
        ):
            messages.append(msg)
        return messages

    async def resolve_share(self, share_url: str) -> dict[str, Any]:
        """Resolve a SharePoint sharing URL to its underlying driveItem.

        Encodes the URL as a share token and calls the Shares API.
        Used to resolve Teams file attachments to their SharePoint driveItem
        for content extraction and dedup.
        """
        import base64

        encoded = base64.urlsafe_b64encode(share_url.encode()).decode().rstrip("=")
        share_token = f"u!{encoded}"
        return await self.get(f"/shares/{share_token}/driveItem")

    async def test_connection(self) -> None:
        """Validate credentials by calling /organization."""
        await self.get("/organization", params={"$select": "id,displayName"})
