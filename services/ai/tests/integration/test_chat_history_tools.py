from datetime import UTC, datetime
from pathlib import Path

import pytest
from ulid import ULID

from db import ChatsRepository, MessagesRepository, UsersRepository
from db.projects import ProjectsRepository
from tools.chat_history_handler import ChatHistoryToolHandler
from tools.registry import ToolContext
from tools.searcher_client import (
    ChatSearchHit,
    ChatSearchRequest,
    ChatSearchResponse,
    ChatSnippet,
    OutsideOtherProjectsScope,
    ProjectScope,
)

pytestmark = pytest.mark.integration

BACKFILL = (
    Path(__file__).resolve().parents[3]
    / "migrations"
    / "139_backfill_seen_project_ids.sql"
)


class StubSearcher:
    """Matching is omni-searcher's job and is tested there."""

    def __init__(self) -> None:
        self.results: list[ChatSearchHit] = []
        self.request: ChatSearchRequest | None = None

    async def search_chats(self, request: ChatSearchRequest) -> ChatSearchResponse:
        self.request = request
        return ChatSearchResponse(results=self.results)


@pytest.mark.asyncio
async def test_chat_history_tools_search_and_read_user_chat(db_pool):
    user = await UsersRepository(pool=db_pool).create(
        email=f"{ULID()}@test.local",
        password_hash="not-a-real-hash",
        full_name="Tool User",
    )
    chats = ChatsRepository(pool=db_pool)
    messages = MessagesRepository(pool=db_pool)
    previous_chat = await chats.create(user.id, title="Product decision")
    matching_message = await messages.create(
        previous_chat.id,
        {"role": "user", "content": "The product decision is to keep the legacy API."},
    )
    await messages.create(
        previous_chat.id,
        {"role": "assistant", "content": "Understood; I will keep that context."},
        parent_id=matching_message.id,
    )
    current_chat = await chats.create(user.id, title="Current conversation")

    searcher = StubSearcher()
    searcher.results = [
        ChatSearchHit(
            chat_id=previous_chat.id,
            title=previous_chat.title,
            last_activity_at=matching_message.created_at,
            message_count=2,
            source="message",
            snippet=ChatSnippet(
                message_id=matching_message.id, text="The product decision"
            ),
        )
    ]
    handler = ChatHistoryToolHandler(
        searcher=searcher,
        chats_repo=chats,
        messages_repo=messages,
        projects_repo=ProjectsRepository(pool=db_pool),
    )
    context = ToolContext(chat_id=current_chat.id, user_id=user.id)

    search_result = await handler.execute(
        "search_chats", {"query": "legacy API"}, context
    )
    search_text = search_result.content[0]["text"]
    assert previous_chat.id in search_text
    assert matching_message.id in search_text

    read_result = await handler.execute(
        "read_chat",
        {"chat_id": previous_chat.id, "message_id": matching_message.id},
        context,
    )
    read_text = read_result.content[0]["text"]
    assert "The product decision is to keep the legacy API." in read_text
    assert "Understood; I will keep that context." in read_text


@pytest.mark.asyncio
async def test_chat_history_tools_do_not_expose_other_users_chats(db_pool):
    owner = await UsersRepository(pool=db_pool).create(
        email=f"{ULID()}@test.local",
        password_hash="not-a-real-hash",
        full_name="Owner",
    )
    other_user = await UsersRepository(pool=db_pool).create(
        email=f"{ULID()}@test.local",
        password_hash="not-a-real-hash",
        full_name="Other",
    )
    chats = ChatsRepository(pool=db_pool)
    messages = MessagesRepository(pool=db_pool)
    private_chat = await chats.create(other_user.id, title="Private context")
    await messages.create(
        private_chat.id,
        {"role": "user", "content": "A private secret."},
    )

    handler = ChatHistoryToolHandler(
        searcher=StubSearcher(),
        chats_repo=chats,
        messages_repo=messages,
        projects_repo=ProjectsRepository(pool=db_pool),
    )
    result = await handler.execute(
        "read_chat",
        {"chat_id": private_chat.id},
        ToolContext(chat_id="01CURRENT", user_id=owner.id),
    )

    assert result.is_error is True
    assert result.content[0]["text"] == "Chat not found."


@pytest.mark.asyncio
async def test_project_chats_are_found_only_inside_the_project_or_by_naming_it(db_pool):
    user = await UsersRepository(pool=db_pool).create(
        email=f"{ULID()}@test.local",
        password_hash="not-a-real-hash",
        full_name="Project User",
    )
    project_id = str(ULID())
    await db_pool.execute(
        "INSERT INTO projects (id, user_id, name) VALUES ($1, $2, 'Atlas')",
        project_id,
        user.id,
    )
    chats = ChatsRepository(pool=db_pool)
    messages = MessagesRepository(pool=db_pool)
    project_chat = await chats.create(user.id, title="Kickoff", project_id=project_id)
    await messages.create(
        project_chat.id,
        {"role": "user", "content": "The vendor contact is Priya."},
    )
    searcher = StubSearcher()
    handler = ChatHistoryToolHandler(
        searcher=searcher,
        chats_repo=chats,
        messages_repo=messages,
        projects_repo=ProjectsRepository(pool=db_pool),
    )
    outside = ToolContext(chat_id="01CURRENT", user_id=user.id)
    inside = ToolContext(chat_id="01CURRENT", user_id=user.id, project_id=project_id)

    hidden = await handler.execute("list_chats", {}, outside)
    assert project_chat.id not in hidden.content[0]["text"]
    assert '"Atlas"' in hidden.content[0]["text"]
    for context, extra in ((inside, {}), (outside, {"project": "atlas"})):
        found = await handler.execute("list_chats", extra, context)
        assert project_chat.id in found.content[0]["text"]

    for context, extra, scope in (
        (outside, {}, OutsideOtherProjectsScope()),
        (inside, {}, OutsideOtherProjectsScope(current_project_id=project_id)),
        (outside, {"project": "atlas"}, ProjectScope(project_id=project_id)),
    ):
        await handler.execute("search_chats", {"query": "vendor", **extra}, context)
        assert searcher.request is not None and searcher.request.scope == scope

    target = {"chat_id": project_chat.id}
    refused = await handler.execute("read_chat", target, outside)
    assert refused.is_error and "Priya" not in refused.content[0]["text"]
    named = await handler.execute("read_chat", {**target, "project": "Atlas"}, outside)
    assert "Priya" in named.content[0]["text"]
    assert 'from the project "Atlas"' in named.content[0]["text"]
    own = await handler.execute("read_chat", target, inside)
    assert "Priya" in own.content[0]["text"]


@pytest.mark.asyncio
async def test_a_chat_is_marked_once_it_holds_another_projects_content(db_pool):
    user = await UsersRepository(pool=db_pool).create(
        email=f"{ULID()}@test.local",
        password_hash="not-a-real-hash",
        full_name="Marked User",
    )
    project_id = str(ULID())
    await db_pool.execute(
        "INSERT INTO projects (id, user_id, name) VALUES ($1, $2, 'Atlas')",
        project_id,
        user.id,
    )
    chats = ChatsRepository(pool=db_pool)
    messages = MessagesRepository(pool=db_pool)
    searcher = StubSearcher()
    handler = ChatHistoryToolHandler(
        searcher=searcher,
        chats_repo=chats,
        messages_repo=messages,
        projects_repo=ProjectsRepository(pool=db_pool),
    )

    async def chat_with(text: str, project: str | None = None) -> ToolContext:
        chat = await chats.create(user.id, project_id=project)
        await messages.create(chat.id, {"role": "user", "content": text})
        return ToolContext(chat_id=chat.id, user_id=user.id, project_id=project)

    async def read(reader: ToolContext, target: ToolContext, **extra) -> bool:
        await handler.execute("read_chat", {"chat_id": target.chat_id, **extra}, reader)
        return await chats.get_seen_project_ids([reader.chat_id]) == {project_id}

    source = await chat_with("The caterer is Mira.", project_id)
    inside = await chat_with("Hello", project_id)
    outside = await chat_with("Hello")
    unrelated = await chat_with("Hello")
    assert not await read(inside, source)
    assert not await read(outside, source)
    assert not await read(outside, unrelated)
    assert await read(outside, source, project="Atlas")
    # Its replies may repeat the project's facts, so reading it counts too.
    second_hand = await chat_with("Hello")
    assert await read(second_hand, outside)

    lister = await chat_with("Hello")
    await handler.execute("list_chats", {"project": "Atlas"}, lister)
    assert await chats.get_seen_project_ids([lister.chat_id]) == {project_id}

    # The project's own content coming back to it is not another project's.
    assert not await read(inside, outside)

    searcher.results = [
        ChatSearchHit(
            chat_id=source.chat_id,
            title="Catering",
            last_activity_at=datetime.now(UTC),
            message_count=1,
            source="title",
            snippet=None,
        )
    ]
    finder = await chat_with("Hello")
    search = {"query": "caterer", "project": "Atlas"}
    await handler.execute("search_chats", search, finder)
    assert await chats.get_seen_project_ids([finder.chat_id]) == {project_id}


@pytest.mark.asyncio
async def test_the_backfill_marks_chats_that_may_have_read_a_project(db_pool):
    user = await UsersRepository(pool=db_pool).create(
        email=f"{ULID()}@test.local",
        password_hash="not-a-real-hash",
        full_name="Backfill User",
    )
    project_id = str(ULID())
    await db_pool.execute(
        "INSERT INTO projects (id, user_id, name) VALUES ($1, $2, 'Atlas')",
        project_id,
        user.id,
    )
    chats = ChatsRepository(pool=db_pool)
    messages = MessagesRepository(pool=db_pool)

    async def marked_after(tool: str, tool_input: dict[str, str]) -> bool:
        chat = await chats.create(user.id)
        call = {"type": "tool_use", "id": "t1", "name": tool, "input": tool_input}
        await messages.create(chat.id, {"role": "user", "content": "Hello"})
        await messages.create(chat.id, {"role": "assistant", "content": [call]})
        await db_pool.execute(BACKFILL.read_text())
        after = await chats.get(chat.id)
        assert after is not None and after.updated_at == chat.updated_at
        return await chats.get_seen_project_ids([chat.id]) == {project_id}

    assert await marked_after("list_chats", {"project": "Atlas"})
    assert await marked_after("search_memory", {"query": "x", "project": "Atlas"})
    assert not await marked_after("search_memory", {"query": "x"})
    assert not await marked_after("search", {"query": "x"})
