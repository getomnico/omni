"""Checks through every AI tool that people can open their own documents and nobody else's.

Each test runs twice: with Postgres checking access itself, and as on installs where the reader
role couldn't be created, with the check in the queries.
"""

import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any
from unittest.mock import AsyncMock

import asyncpg
import pytest
from ulid import ULID

from attachments import expand_mentions
from db.document_read import document_read
from db.documents import DocumentsRepository
from tests.helpers import (
    add_group_member,
    create_test_document,
    create_test_source,
    create_test_user,
)
from tools.connector_handler import ConnectorAction, ConnectorToolHandler
from tools.document_handler import DocumentToolHandler
from tools.registry import ToolContext

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

ANN = "ann@orchard.test"
BOB = "bob@orchard.test"
# Shares parts of Ann's address, and is in no group.
JOANN = "joann@field.test"
# Would match every private document if it weren't quoted properly.
TRICKSTER = 'x" or public:false or "@evil.test'
PEOPLE = (ANN, BOB, JOANN, TRICKSTER)

DOCUMENTS: list[tuple[str, dict[str, Any], set[str]]] = [
    ("annonly", {"public": False, "users": [ANN], "groups": []}, {ANN}),
    ("bobonly", {"public": False, "users": [BOB], "groups": []}, {BOB}),
    ("joannonly", {"public": False, "users": [JOANN], "groups": []}, {JOANN}),
    (
        "anngroup",
        {"public": False, "users": [], "groups": ['team "a" OR b@orchard.test']},
        {ANN},
    ),
    (
        "domainwide",
        {"public": False, "users": [], "groups": ["orchard.test"]},
        {ANN, BOB},
    ),
    ("everyone", {"public": True, "users": [], "groups": []}, set(PEOPLE)),
    ("nobody", {"public": False, "users": [], "groups": []}, set()),
    ("nopermissions", {}, set()),
]


@dataclass(frozen=True)
class Orchard:
    pool: asyncpg.Pool
    source_id: str
    # (document id, external id, name, people who can read it)
    documents: list[tuple[str, str, str, set[str]]]

    def expected(self, person: str) -> set[str]:
        return {name for _, _, name, readers in self.documents if person in readers}


@pytest.fixture(params=["postgres checks", "the queries check"])
async def orchard(request, db_pool, admin_conn) -> AsyncIterator[Orchard]:
    checked_by_postgres = request.param == "postgres checks"
    if not checked_by_postgres:
        await admin_conn.execute("ALTER TABLE documents DISABLE ROW LEVEL SECURITY")
    try:
        async with document_read(db_pool, ANN) as read:
            assert (read.filter == "TRUE") == checked_by_postgres
        user_id, _ = await create_test_user(db_pool)
        source_id = await create_test_source(db_pool, user_id, "google_drive")
        await add_group_member(db_pool, source_id, 'team "a" OR b@orchard.test', ANN)
        documents = []
        for name, permissions, readers in DOCUMENTS:
            document_id = await create_test_document(
                db_pool,
                source_id,
                name,
                f"contents of {name}",
                permissions=permissions,
                content_id=str(ULID()),
                external_id=f"ext-{source_id}-{name}",
            )
            documents.append((document_id, f"ext-{source_id}-{name}", name, readers))
        yield Orchard(db_pool, source_id, documents)
    finally:
        await admin_conn.execute("ALTER TABLE documents ENABLE ROW LEVEL SECURITY")


def _context(person: str | None) -> ToolContext:
    return ToolContext(
        chat_id="chat",
        user_id="user",
        user_email=person,
    )


def _document_tool(pool: asyncpg.Pool) -> DocumentToolHandler:
    storage = AsyncMock()
    storage.get_text.return_value = "text"
    return DocumentToolHandler(
        content_storage=storage, documents_repo=DocumentsRepository(pool)
    )


def _connector_tool(orchard: Orchard) -> ConnectorToolHandler:
    handler = ConnectorToolHandler(
        connector_manager_url="http://127.0.0.1:1",
        user_id="user",
        documents_repo=DocumentsRepository(orchard.pool),
    )
    handler._actions["google_drive__fetch_file"] = ConnectorAction(
        source_id=orchard.source_id,
        source_type="google_drive",
        source_name="Test",
        action_name="fetch_file",
        description="Fetch file",
        input_schema={"type": "object", "properties": {}},
        mode="read",
    )
    handler._initialized = True
    return handler


async def test_repository(orchard: Orchard):
    repo = DocumentsRepository(orchard.pool)
    ids = [document_id for document_id, _, _, _ in orchard.documents]
    for person in PEOPLE:
        # Emails are compared in lower case, whatever the caller passes.
        for email in (person, person.upper()):
            readable = await repo.get_readable_by_ids(ids, email)
            assert {doc.title for doc in readable.values()} == orchard.expected(person)
        for document_id, external_id, name, readers in orchard.documents:
            by_id = await repo.get_by_id(document_id, user_email=person)
            by_external_id = await repo.get_by_external_id(
                external_id, user_email=person
            )
            for doc in (by_id, by_external_id):
                assert (doc is not None) == (person in readers), (person, name)


async def test_group_changes_apply_to_the_next_read(orchard: Orchard):
    tool = _document_tool(orchard.pool)
    document_id = next(id for id, _, name, _ in orchard.documents if name == "anngroup")

    async def bob_can_open() -> bool:
        result = await tool.execute(
            "read_document", {"id": document_id, "name": "anngroup"}, _context(BOB)
        )
        return not result.is_error

    assert not await bob_can_open()
    # Connectors pass on addresses as the app spells them.
    await orchard.pool.execute(
        """INSERT INTO group_memberships (id, group_id, member_email)
           SELECT $1, id, 'Bob@Orchard.TEST' FROM groups WHERE source_id = $2""",
        str(ULID()),
        orchard.source_id,
    )
    assert await bob_can_open()
    await orchard.pool.execute(
        "DELETE FROM group_memberships WHERE member_email = 'Bob@Orchard.TEST'"
    )
    assert not await bob_can_open()


async def test_an_empty_email_is_refused(orchard: Orchard):
    repo = DocumentsRepository(orchard.pool)
    document_id, external_id, _, _ = orchard.documents[0]
    with pytest.raises(asyncpg.RaiseError):
        await repo.get_by_id(document_id, user_email="")
    with pytest.raises(asyncpg.RaiseError):
        await repo.get_by_external_id(external_id, user_email="")
    with pytest.raises(asyncpg.RaiseError):
        await repo.get_readable_by_ids([document_id], "")


async def test_read_document_tool(orchard: Orchard):
    tool = _document_tool(orchard.pool)
    for document_id, external_id, name, readers in orchard.documents:
        for reference in (document_id, external_id):
            arguments = {"id": reference, "name": name}
            for person in PEOPLE:
                result = await tool.execute(
                    "read_document", arguments, _context(person)
                )
                assert result.is_error == (person not in readers), (person, name)
            assert (
                await tool.execute("read_document", arguments, _context(None))
            ).is_error
            assert (
                await tool.execute("read_document", arguments, _context(""))
            ).is_error


async def test_connector_action_on_a_document(orchard: Orchard):
    tool = _connector_tool(orchard)
    for document_id, _, name, readers in orchard.documents:
        for person in PEOPLE:
            result = await tool.execute(
                "google_drive__fetch_file",
                {"document_id": document_id},
                _context(person),
            )
            # Nothing listens at the connector manager's address, so allowed calls fail later.
            refused = "Document not found" in result.content[0]["text"]
            assert refused == (person not in readers), (person, name)


async def test_mentions(orchard: Orchard):
    tool = _document_tool(orchard.pool)
    for person in PEOPLE:
        messages = [
            {
                "role": "user",
                "content": [
                    {
                        "type": "document",
                        "source": {
                            "type": "omni_mention",
                            "document_id": document_id,
                            "title": name,
                        },
                    }
                ],
            }
            for document_id, _, name, _ in orchard.documents
        ]
        expanded = await expand_mentions(
            messages,
            chat_id="chat",
            doc_handler=tool,
            user_id="user",
            user_email=person,
        )
        for message, (_, _, name, readers) in zip(
            expanded, orchard.documents, strict=True
        ):
            text = str(message["content"])
            assert ("could not be loaded" in text) == (person not in readers), (
                person,
                text,
            )


async def test_people_share_connections_without_sharing_access(orchard: Orchard):
    """Nothing of one person's access may stay on a connection for the next request."""
    repo = DocumentsRepository(orchard.pool)
    ids = [document_id for document_id, _, _, _ in orchard.documents]

    async def read_as(person: str | None) -> tuple[str | None, set[str]]:
        found = await (
            repo.get_by_ids(ids)
            if person is None
            else repo.get_readable_by_ids(ids, person)
        )
        return person, {doc.title for doc in found.values()}

    async def fail_as(person: str) -> tuple[str | None, set[str]]:
        with pytest.raises(asyncpg.PostgresError):
            async with document_read(orchard.pool, person) as read:
                await read.connection.fetch("SELECT 1 / 0")
        return person, orchard.expected(person)

    everything = {name for _, _, name, _ in orchard.documents}
    for _ in range(20):
        reads = [read_as(person) for person in (*PEOPLE, None) for _ in range(4)]
        failures = [fail_as(person) for person in PEOPLE]
        for person, titles in await asyncio.gather(*reads, *failures):
            assert titles == (
                everything if person is None else orchard.expected(person)
            )
