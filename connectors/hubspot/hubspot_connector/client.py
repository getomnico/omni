"""HubSpot API client wrapper with async support and retry logic."""

import asyncio
import logging
from dataclasses import dataclass
from functools import wraps
from typing import Any

import httpx
from hubspot import HubSpot

from .access import HubSpotAccess
from .config import BATCH_SIZE, HUBSPOT_OBJECT_CONFIGS, last_modified_property

logger = logging.getLogger(__name__)


class HubSpotError(Exception):
    """Base exception for HubSpot API errors."""

    pass


class AuthenticationError(HubSpotError):
    """Invalid or expired token (401)."""

    pass


class ForbiddenError(HubSpotError):
    """Missing scope / insufficient permissions (403)."""

    pass


class NotFoundError(HubSpotError):
    """Resource not found (404)."""

    pass


@dataclass(frozen=True)
class HubSpotAccount:
    portal_id: str
    # The host of the account's web app, which differs by data center.
    ui_domain: str


def with_retry(max_retries: int = 3, base_delay: float = 1.0):
    """
    Decorator for retrying HubSpot API calls with exponential backoff.

    Handles:
    - 429 Rate Limit: Wait for Retry-After header (unlimited retries)
    - 500/502/503/504: Exponential backoff (limited retries)
    - 401: Re-raise as AuthenticationError (non-retryable)
    - 403: Re-raise as ForbiddenError (non-retryable, missing scope)
    - 404: Re-raise as NotFoundError (non-retryable)

    Uses duck-typed exception catching because each HubSpot SDK module
    (contacts, tickets, deals, etc.) has its own independent exception
    hierarchy — a tickets ForbiddenException is NOT a subclass of
    contacts ApiException.
    """

    def decorator(func):
        @wraps(func)
        async def wrapper(*args, **kwargs):
            last_exception = None
            error_retries = 0

            while True:
                try:
                    return await func(*args, **kwargs)
                except Exception as e:
                    if not hasattr(e, "status"):
                        raise

                    last_exception = e

                    if e.status == 401:
                        raise AuthenticationError(
                            "Invalid or expired access token"
                        ) from e

                    if e.status == 403:
                        raise ForbiddenError(
                            f"Insufficient permissions (missing scope): {e.body}"
                        ) from e

                    if e.status == 404:
                        raise NotFoundError(f"Resource not found: {e.body}") from e

                    if e.status == 429:
                        retry_after = 10
                        if e.headers:
                            retry_after = int(e.headers.get("Retry-After", 10))
                        logger.warning(
                            "Rate limited. Waiting %ds",
                            retry_after,
                        )
                        await asyncio.sleep(retry_after)
                        continue

                    if e.status >= 500:
                        error_retries += 1
                        if error_retries > max_retries:
                            break
                        delay = base_delay * (2 ** (error_retries - 1))
                        logger.warning(
                            "Server error %d. Retrying in %.1fs (attempt %d/%d)",
                            e.status,
                            delay,
                            error_retries,
                            max_retries,
                        )
                        await asyncio.sleep(delay)
                        continue

                    raise HubSpotError(f"API error {e.status}: {e.body}") from e

            raise HubSpotError(
                f"Max retries exceeded: {last_exception}"
            ) from last_exception

        return wrapper

    return decorator


class HubSpotClient:
    """Wrapper around HubSpot API client with async support."""

    def __init__(self, access_token: str, base_url: str | None = None):
        """
        Initialize with a service key or access token. The README lists the
        scopes it needs.
        """
        self._client = HubSpot(access_token=access_token)
        self._access_token = access_token
        self._base_url = base_url

    @with_retry(max_retries=3)
    async def get_objects(
        self,
        object_type: str,
        after: str | None = None,
    ) -> Any:
        """
        Get a page of objects of the specified type.

        Args:
            object_type: Type of object (contacts, companies, deals, etc.)
            after: Cursor for pagination

        Returns:
            Response with results and paging info
        """
        config = HUBSPOT_OBJECT_CONFIGS.get(object_type, {})
        properties = config.get("properties", [])

        # Use asyncio.to_thread for sync HubSpot SDK calls
        api = self._get_api_for_type(object_type)

        return await asyncio.to_thread(
            api.get_page,
            limit=BATCH_SIZE,
            properties=properties,
            after=after,
        )

    @with_retry(max_retries=3)
    async def search_modified(
        self,
        object_type: str,
        since_ms: int,
        after: str | None = None,
    ) -> Any:
        """Get a page of objects modified since `since_ms`, oldest first."""
        modified = last_modified_property(object_type)
        request = {
            "filterGroups": [
                {
                    "filters": [
                        {
                            "propertyName": modified,
                            "operator": "GTE",
                            "value": str(since_ms),
                        }
                    ]
                }
            ],
            "sorts": [{"propertyName": modified, "direction": "ASCENDING"}],
            "properties": HUBSPOT_OBJECT_CONFIGS[object_type]["properties"],
            "limit": BATCH_SIZE,
        }
        if after:
            request["after"] = after
        api = self._get_api_for_type(object_type, "search_api")
        return await asyncio.to_thread(
            api.do_search, public_object_search_request=request
        )

    @with_retry(max_retries=3)
    async def get_archived(self, object_type: str, after: str | None = None) -> Any:
        """Get a page of deleted objects that HubSpot can still restore."""
        api = self._get_api_for_type(object_type)
        return await asyncio.to_thread(
            api.get_page, limit=BATCH_SIZE, after=after, archived=True
        )

    @with_retry(max_retries=3)
    async def _get_directory_page(self, api: Any, after: str | None) -> Any:
        if self._base_url:
            api.api_client.configuration.host = self._base_url
        return await asyncio.to_thread(api.get_page, limit=BATCH_SIZE, after=after)

    async def _list_directory(self, api: Any) -> list[Any]:
        items: list[Any] = []
        after: str | None = None
        while True:
            page = await self._get_directory_page(api, after)
            items.extend(page.results)
            if not (page.paging and page.paging.next and page.paging.next.after):
                return items
            after = page.paging.next.after

    async def get_access(self, super_admins_group: str) -> HubSpotAccess:
        """Read who owns records and who is a super admin.

        The list of owners also has queues, which have no address, and people
        from a connected Salesforce who can't sign in to HubSpot. The list of
        users doesn't say who is deactivated, but those aren't active owners.
        """
        owners = await self._list_directory(self._client.crm.owners.owners_api)
        users = await self._list_directory(self._client.settings.users.users_api)
        user_ids = {user.id for user in users}
        active = [
            owner
            for owner in owners
            if owner.email and not owner.archived and str(owner.user_id) in user_ids
        ]
        active_ids = {str(owner.user_id) for owner in active}
        return HubSpotAccess(
            super_admins_group=super_admins_group,
            super_admin_emails=sorted(
                {
                    user.email.lower()
                    for user in users
                    if user.super_admin and user.id in active_ids
                }
            ),
            owner_emails={owner.id: owner.email.lower() for owner in active},
        )

    def _get_api_for_type(self, object_type: str, kind: str = "basic_api") -> Any:
        """Get the appropriate API client for the object type."""
        api_map = {
            "contacts": self._client.crm.contacts,
            "companies": self._client.crm.companies,
            "deals": self._client.crm.deals,
            "tickets": self._client.crm.tickets,
            "calls": self._client.crm.objects.calls,
            "emails": self._client.crm.objects.emails,
            "meetings": self._client.crm.objects.meetings,
            "notes": self._client.crm.objects.notes,
            "tasks": self._client.crm.objects.tasks,
        }

        resource = api_map.get(object_type)
        if not resource:
            raise HubSpotError(f"Unsupported object type: {object_type}")
        api = getattr(resource, kind)

        if self._base_url:
            api.api_client.configuration.host = self._base_url

        return api

    async def get_account(self) -> HubSpotAccount:
        """Read where the account's records can be opened."""
        async with httpx.AsyncClient(
            base_url=self._base_url or "https://api.hubapi.com",
            headers={"Authorization": f"Bearer {self._access_token}"},
        ) as client:
            response = await client.get("/account-info/v3/details")
        if response.status_code != 200:
            raise HubSpotError(
                f"Can't read the account details: {response.status_code} {response.text}"
            )
        details = response.json()
        return HubSpotAccount(
            portal_id=str(details["portalId"]), ui_domain=details["uiDomain"]
        )

    async def test_connection(self) -> bool:
        """Test the connection by fetching a single contact."""
        # Reuse get_objects which has retry logic
        await self.get_objects("contacts", after=None)
        return True
