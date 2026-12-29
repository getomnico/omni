"""Integration tests for omni-ai's read-only view of projects.

Projects and their attachments are written by omni-web; the CRUD coverage
lives in web/src/lib/server/db/projects.test.ts. Here we create rows via SQL
and assert the read paths used by the chat stream: live-project lookup,
deleted-project filtering, and project-scoped chat search.
"""

import asyncpg
import pytest
from ulid import ULID

import db.connection
import routers.chat as chat_module

from db import (
    ChatsRepository,
    ProjectAttachmentsRepository,
    ProjectsRepository,
    UsersRepository,
)

from tests.helpers import create_test_document, create_test_source

pytestmark = pytest.mark.integration


@pytest.fixture
async def project_user(db_pool):
    return await UsersRepository(pool=db_pool).create(
        email=f"{ULID()}@test.local",
        password_hash="not-a-real-hash",
        full_name="Project User",
    )


async def _insert_project(db_pool, user_id: str, name: str) -> str:
    project_id = str(ULID())
    async with db_pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO projects (id, user_id, name, description, instructions)
            VALUES ($1, $2, $3, $4, $5)
            """,
            project_id,
            user_id,
            name,
            "Project description",
            "Always answer in German.",
        )
    return project_id


async def _insert_document_attachment(
    db_pool, project_id: str, document_id: str | None = None
) -> str:
    attachment_id = str(ULID())
    async with db_pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO project_attachments
                (id, project_id, attachment_type, upload_id, document_id)
            VALUES ($1, $2, 'document', NULL, $3)
            """,
            attachment_id,
            project_id,
            document_id or str(ULID()),
        )
    return attachment_id


@pytest.mark.asyncio
async def test_get_returns_live_project_and_hides_deleted(db_pool, project_user):
    projects = ProjectsRepository(pool=db_pool)

    project_id = await _insert_project(db_pool, project_user.id, "Visible")
    fetched = await projects.get(project_id)
    assert fetched is not None
    assert fetched.name == "Visible"
    assert fetched.instructions == "Always answer in German."
    assert fetched.is_archived is False

    async with db_pool.acquire() as conn:
        await conn.execute(
            "UPDATE projects SET is_deleted = TRUE WHERE id = $1", project_id
        )
    assert await projects.get(project_id) is None


@pytest.mark.asyncio
async def test_list_attachments_joins_live_projects_only(db_pool, project_user):
    attachments = ProjectAttachmentsRepository(pool=db_pool)

    project_id = await _insert_project(db_pool, project_user.id, "With docs")
    first = await _insert_document_attachment(db_pool, project_id)
    second = await _insert_document_attachment(db_pool, project_id)

    listed = await attachments.list_for_project(project_id)
    assert {a.id for a in listed} == {first, second}
    assert all(a.attachment_type.value == "document" for a in listed)

    # Deleted projects yield no attachments.
    async with db_pool.acquire() as conn:
        await conn.execute(
            "UPDATE projects SET is_deleted = TRUE WHERE id = $1", project_id
        )
    assert await attachments.list_for_project(project_id) == []

    # The DB shape check still rejects mixed payloads (defense in depth).
    with pytest.raises(asyncpg.CheckViolationError):
        async with db_pool.acquire() as conn:
            await conn.execute(
                """
                INSERT INTO project_attachments
                    (id, project_id, attachment_type, upload_id, document_id)
                VALUES ($1, $2, 'document', $3, NULL)
                """,
                str(ULID()),
                project_id,
                first,
            )


@pytest.mark.asyncio
async def test_project_context_lists_only_readable_documents(
    db_pool, project_user, monkeypatch
):
    monkeypatch.setattr(db.connection, "_db_pool", db_pool)
    source_id = await create_test_source(db_pool, project_user.id, "google_drive")
    group_id = str(ULID())
    async with db_pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO groups (id, source_id, email) VALUES ($1, $2, $3)",
            group_id,
            source_id,
            "team@groups.test",
        )
        await conn.execute(
            "INSERT INTO group_memberships (id, group_id, member_email) VALUES ($1, $2, $3)",
            str(ULID()),
            group_id,
            project_user.email,
        )

    project_id = await _insert_project(db_pool, project_user.id, "Context")
    documents: dict[str, str] = {}
    for title, permissions in {
        "Public": {"public": True, "users": [], "groups": []},
        "Shared": {
            "public": False,
            "users": [project_user.email.lower()],
            "groups": [],
        },
        "Group": {"public": False, "users": [], "groups": ["team@groups.test"]},
        "Other": {"public": False, "users": ["other@test.example"], "groups": []},
    }.items():
        documents[title] = await create_test_document(
            db_pool, source_id, title, "content", permissions=permissions
        )
        await _insert_document_attachment(db_pool, project_id, documents[title])

    chat = await ChatsRepository(pool=db_pool).create(
        project_user.id, project_id=project_id
    )
    instructions, lines = await chat_module._load_project_context(
        chat, project_user.email
    )

    assert instructions == "Always answer in German."
    assert sorted(lines or []) == [
        f"{title} [_ref:{documents[title]}]" for title in ("Group", "Public", "Shared")
    ]
    assert await chat_module._load_project_context(chat, None) == (instructions, None)
