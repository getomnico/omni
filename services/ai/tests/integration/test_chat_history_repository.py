from datetime import UTC, datetime

import pytest
from ulid import ULID

from db import ChatsRepository, MessagesRepository, UsersRepository
from db.chats import OneProject, OutsideOtherProjects

pytestmark = pytest.mark.integration


@pytest.fixture
async def history_user(db_pool):
    users = UsersRepository(pool=db_pool)
    return await users.create(
        email=f"{ULID()}@test.local",
        password_hash="not-a-real-hash",
        full_name="History User",
    )


@pytest.mark.asyncio
async def test_get_active_path_can_read_an_older_branch_by_anchor(
    db_pool, history_user
):
    chats = ChatsRepository(pool=db_pool)
    messages = MessagesRepository(pool=db_pool)
    chat = await chats.create(history_user.id, title="Branching chat")

    root = await messages.create(
        chat.id,
        {"role": "user", "content": "Original question"},
    )
    original_reply = await messages.create(
        chat.id,
        {"role": "assistant", "content": "Original answer"},
        parent_id=root.id,
    )
    edited_reply = await messages.create(
        chat.id,
        {"role": "assistant", "content": "Edited answer"},
        parent_id=root.id,
    )
    edited_followup = await messages.create(
        chat.id,
        {"role": "user", "content": "Follow-up on edited answer"},
        parent_id=edited_reply.id,
    )

    active_path = await messages.get_active_path(chat.id)
    anchored_path = await messages.get_active_path(chat.id, original_reply.id)
    anchored_root_path = await messages.get_active_path(chat.id, root.id)

    assert [message.id for message in active_path] == [
        root.id,
        edited_reply.id,
        edited_followup.id,
    ]
    assert [message.id for message in anchored_path] == [root.id, original_reply.id]
    assert [message.id for message in anchored_root_path] == [
        root.id,
        edited_reply.id,
        edited_followup.id,
    ]


async def _chat_with_message_at(
    admin_conn,
    chats,
    messages,
    user_id,
    title,
    when,
    *,
    text="Weekly sync notes",
    project_id=None,
):
    chat = await chats.create(user_id, title=title, project_id=project_id)
    message = await messages.create(chat.id, {"role": "user", "content": text})
    async with admin_conn.transaction():
        await admin_conn.execute(
            "UPDATE chat_messages SET created_at = $2 WHERE id = $1", message.id, when
        )
        # The trigger would reset updated_at to now.
        await admin_conn.execute(
            "ALTER TABLE chats DISABLE TRIGGER update_chats_updated_at"
        )
        await admin_conn.execute(
            "UPDATE chats SET updated_at = $2 WHERE id = $1", chat.id, when
        )
        await admin_conn.execute(
            "ALTER TABLE chats ENABLE TRIGGER update_chats_updated_at"
        )
    return chat


@pytest.mark.asyncio
async def test_list_recent_filters_by_date_project_and_owner(
    db_pool, admin_conn, history_user
):
    chats = ChatsRepository(pool=db_pool)
    messages = MessagesRepository(pool=db_pool)
    other_user = await UsersRepository(pool=db_pool).create(
        email=f"{ULID()}@test.local",
        password_hash="not-a-real-hash",
        full_name="Other User",
    )
    project_id = str(ULID())
    async with db_pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO projects (id, user_id, name) VALUES ($1, $2, 'Alpha')",
            project_id,
            history_user.id,
        )

    def at(day: int) -> datetime:
        return datetime(2026, 12, day, 12, tzinfo=UTC)

    old = await _chat_with_message_at(
        admin_conn, chats, messages, history_user.id, "Old chat", at(1)
    )
    mid = await _chat_with_message_at(
        admin_conn,
        chats,
        messages,
        history_user.id,
        "Mid chat",
        at(10),
        project_id=project_id,
    )
    new = await _chat_with_message_at(
        admin_conn, chats, messages, history_user.id, "New chat", at(18)
    )
    foreign = await _chat_with_message_at(
        admin_conn, chats, messages, other_user.id, "Foreign chat", at(10)
    )
    empty = await chats.create(history_user.id, title="Empty chat")

    outside = await chats.list_recent(
        history_user.id, limit=10, scope=OutsideOtherProjects()
    )
    assert [item.chat_id for item in outside] == [new.id, old.id]

    everything = await chats.list_recent(
        history_user.id, limit=10, scope=OutsideOtherProjects(project_id)
    )
    assert [item.chat_id for item in everything] == [new.id, mid.id, old.id]
    assert empty.id not in {item.chat_id for item in everything}
    assert foreign.id not in {item.chat_id for item in everything}

    ranged = await chats.list_recent(
        history_user.id,
        limit=10,
        scope=OutsideOtherProjects(project_id),
        since=at(5),
        until=at(15),
    )
    assert [item.chat_id for item in ranged] == [mid.id]
    assert ranged[0].project_name == "Alpha"
    assert ranged[0].project_id == project_id

    in_project = await chats.list_recent(
        history_user.id, limit=10, scope=OneProject(project_id)
    )
    assert [item.chat_id for item in in_project] == [mid.id]

    limited = await chats.list_recent(
        history_user.id,
        limit=1,
        scope=OutsideOtherProjects(project_id),
        exclude_chat_id=new.id,
    )
    assert [item.chat_id for item in limited] == [mid.id]


@pytest.mark.asyncio
async def test_recent_messages_count_as_last_activity(
    db_pool, admin_conn, history_user
):
    chats = ChatsRepository(pool=db_pool)
    messages = MessagesRepository(pool=db_pool)
    chat = await _chat_with_message_at(
        admin_conn,
        chats,
        messages,
        history_user.id,
        "Revived chat",
        datetime(2026, 1, 1, tzinfo=UTC),
        text="quokka migration plan",
    )
    await messages.create(chat.id, {"role": "user", "content": "quokka follow-up"})

    since = datetime(2026, 6, 1, tzinfo=UTC)
    listed = await chats.list_recent(
        history_user.id, scope=OutsideOtherProjects(), limit=10, since=since
    )
    assert [item.chat_id for item in listed] == [chat.id]
