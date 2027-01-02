"""Pagination utilities for HubSpot API."""

import logging
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Any

from .client import HubSpotClient, HubSpotError
from .config import SEARCH_RESULT_LIMIT, last_modified_property

logger = logging.getLogger(__name__)


async def paginate_all(
    client: HubSpotClient,
    object_type: str,
) -> AsyncIterator[dict[str, Any]]:
    """
    Async generator that yields all objects of a type with pagination.

    HubSpot API uses cursor-based pagination:
    - Request includes `limit` (max 100) and optional `after` cursor
    - Response includes `paging.next.after` if more pages exist

    Args:
        client: HubSpot API client
        object_type: Type of object to fetch (contacts, companies, etc.)

    Yields:
        Individual HubSpot objects as dictionaries
    """
    after: str | None = None
    page_count = 0

    while True:
        page_count += 1
        logger.debug("Fetching %s page %d (after=%s)", object_type, page_count, after)

        response = await client.get_objects(
            object_type=object_type,
            after=after,
        )

        # Yield each object in the page
        for obj in response.results:
            # Convert SDK object to dict if needed
            if hasattr(obj, "to_dict"):
                yield obj.to_dict()
            else:
                yield obj

        # Check for next page
        if response.paging and response.paging.next and response.paging.next.after:
            after = response.paging.next.after
        else:
            logger.debug(
                "Finished paginating %s: %d pages total",
                object_type,
                page_count,
            )
            break


async def paginate_modified(
    client: HubSpotClient,
    object_type: str,
    since_ms: int,
) -> AsyncIterator[dict[str, Any]]:
    """Yield the objects modified since `since_ms`, oldest first."""
    after: str | None = None
    while True:
        response = await client.search_modified(object_type, since_ms, after)
        objects = [obj.to_dict() for obj in response.results]
        for obj in objects:
            yield obj

        if not (response.paging and response.paging.next):
            return
        after = response.paging.next.after

        if int(after) >= SEARCH_RESULT_LIMIT:
            # Start a new search from the last object's modification time.
            last = objects[-1]["properties"][last_modified_property(object_type)]
            last_ms = int(datetime.fromisoformat(last).timestamp() * 1000)
            if last_ms <= since_ms:
                raise HubSpotError(
                    f"More than {SEARCH_RESULT_LIMIT} {object_type} were modified "
                    "at the same time"
                )
            since_ms, after = last_ms, None


async def paginate_archived(
    client: HubSpotClient,
    object_type: str,
) -> AsyncIterator[dict[str, Any]]:
    """Yield the deleted objects of a type."""
    after: str | None = None
    while True:
        response = await client.get_archived(object_type, after)
        for obj in response.results:
            yield obj.to_dict()
        if not (response.paging and response.paging.next):
            return
        after = response.paging.next.after
