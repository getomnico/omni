from datetime import UTC, datetime

import asyncpg
import pytest
from ulid import ULID

from db import ChatsRepository, MessagesRepository, UsersRepository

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
async def test_chat_search_scopes_results_and_supports_title_and_message_matches(
    db_pool, history_user
):
    chats = ChatsRepository(pool=db_pool)
    messages = MessagesRepository(pool=db_pool)
    other_user = await UsersRepository(pool=db_pool).create(
        email=f"{ULID()}@test.local",
        password_hash="not-a-real-hash",
        full_name="Other User",
    )

    matching_chat = await chats.create(
        history_user.id,
        title="Launch planning",
    )
    await messages.create(
        matching_chat.id,
        {
            "role": "user",
            "content": "We decided the xylophone launch should happen in March.",
        },
    )

    title_only_chat = await chats.create(
        history_user.id,
        title="Quarterly launch retrospective",
    )
    await messages.create(
        title_only_chat.id,
        {"role": "user", "content": "A short unrelated note."},
    )

    other_chat = await chats.create(other_user.id, title="Launch planning private")
    await messages.create(
        other_chat.id,
        {"role": "user", "content": "Launch details for another user."},
    )

    deleted_chat = await chats.create(history_user.id, title="Deleted launch plan")
    await messages.create(
        deleted_chat.id,
        {"role": "user", "content": "Launch details that should be hidden."},
    )
    async with db_pool.acquire() as conn:
        await conn.execute(
            "UPDATE chats SET is_deleted = TRUE WHERE id = $1", deleted_chat.id
        )

    message_hits = await chats.search(
        history_user.id,
        "xylophone",
        limit=10,
        exclude_chat_id=title_only_chat.id,
    )
    hit_ids = {hit.chat_id for hit in message_hits}

    assert matching_chat.id in hit_ids
    assert other_chat.id not in hit_ids
    assert deleted_chat.id not in hit_ids
    matching_hit = next(hit for hit in message_hits if hit.chat_id == matching_chat.id)
    assert matching_hit.source == "message"
    assert matching_hit.matched_message_id is not None
    assert "xylophone" in (matching_hit.snippet or "")

    title_hits = await chats.search(
        history_user.id,
        "quarterly retrospective",
        limit=10,
    )
    assert [hit.chat_id for hit in title_hits] == [title_only_chat.id]
    assert title_hits[0].source == "title"
    assert title_hits[0].snippet == "A short unrelated note."


@pytest.mark.asyncio
async def test_chat_search_deduplicates_messages_before_limiting(db_pool, history_user):
    chats = ChatsRepository(pool=db_pool)
    messages = MessagesRepository(pool=db_pool)
    crowded_chat = await chats.create(history_user.id, title="Crowded matches")
    for index in range(60):
        await messages.create(
            crowded_chat.id,
            {"role": "user", "content": f"needle result {index}"},
        )

    other_chat = await chats.create(history_user.id, title="Another match")
    await messages.create(
        other_chat.id,
        {"role": "user", "content": "needle result in another chat"},
    )

    hits = await chats.search(history_user.id, "needle", limit=10)

    assert crowded_chat.id in {hit.chat_id for hit in hits}
    assert other_chat.id in {hit.chat_id for hit in hits}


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
    db_pool,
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
    async with db_pool.acquire() as conn, conn.transaction():
        await conn.execute(
            "UPDATE chat_messages SET created_at = $2 WHERE id = $1", message.id, when
        )
        # The trigger would reset updated_at to now.
        await conn.execute("ALTER TABLE chats DISABLE TRIGGER update_chats_updated_at")
        await conn.execute(
            "UPDATE chats SET updated_at = $2 WHERE id = $1", chat.id, when
        )
        await conn.execute("ALTER TABLE chats ENABLE TRIGGER update_chats_updated_at")
    return chat


@pytest.mark.asyncio
async def test_list_recent_filters_by_date_project_and_owner(db_pool, history_user):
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
        db_pool, chats, messages, history_user.id, "Old chat", at(1)
    )
    mid = await _chat_with_message_at(
        db_pool,
        chats,
        messages,
        history_user.id,
        "Mid chat",
        at(10),
        project_id=project_id,
    )
    new = await _chat_with_message_at(
        db_pool, chats, messages, history_user.id, "New chat", at(18)
    )
    foreign = await _chat_with_message_at(
        db_pool, chats, messages, other_user.id, "Foreign chat", at(10)
    )
    empty = await chats.create(history_user.id, title="Empty chat")

    everything = await chats.list_recent(history_user.id, limit=10)
    assert [item.chat_id for item in everything] == [new.id, mid.id, old.id]
    assert empty.id not in {item.chat_id for item in everything}
    assert foreign.id not in {item.chat_id for item in everything}

    ranged = await chats.list_recent(
        history_user.id, limit=10, since=at(5), until=at(15)
    )
    assert [item.chat_id for item in ranged] == [mid.id]
    assert ranged[0].project_name == "Alpha"
    assert ranged[0].project_id == project_id

    in_project = await chats.list_recent(
        history_user.id, limit=10, project_id=project_id
    )
    assert [item.chat_id for item in in_project] == [mid.id]

    limited = await chats.list_recent(history_user.id, limit=1, exclude_chat_id=new.id)
    assert [item.chat_id for item in limited] == [mid.id]


@pytest.mark.asyncio
async def test_search_filters_by_last_activity_and_project(db_pool, history_user):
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
            "INSERT INTO projects (id, user_id, name) VALUES ($1, $2, 'Beta')",
            project_id,
            history_user.id,
        )

    text = "zeppelin budget review"
    early = await _chat_with_message_at(
        db_pool,
        chats,
        messages,
        history_user.id,
        "Early",
        datetime(2026, 12, 2, tzinfo=UTC),
        text=text,
    )
    late = await _chat_with_message_at(
        db_pool,
        chats,
        messages,
        history_user.id,
        "Late",
        datetime(2026, 12, 16, tzinfo=UTC),
        text=text,
        project_id=project_id,
    )
    foreign = await _chat_with_message_at(
        db_pool,
        chats,
        messages,
        other_user.id,
        "Foreign",
        datetime(2026, 12, 16, tzinfo=UTC),
        text=text,
    )

    all_hits = await chats.search(history_user.id, "zeppelin", limit=10)
    assert {hit.chat_id for hit in all_hits} == {early.id, late.id}
    assert foreign.id not in {hit.chat_id for hit in all_hits}

    recent = await chats.search(
        history_user.id, "zeppelin", limit=10, since=datetime(2026, 12, 10, tzinfo=UTC)
    )
    assert [hit.chat_id for hit in recent] == [late.id]

    older = await chats.search(
        history_user.id, "zeppelin", limit=10, until=datetime(2026, 12, 10, tzinfo=UTC)
    )
    assert [hit.chat_id for hit in older] == [early.id]

    scoped = await chats.search(
        history_user.id, "zeppelin", limit=10, project_id=project_id
    )
    assert [hit.chat_id for hit in scoped] == [late.id]

    foreign_scope = await chats.search(
        other_user.id, "zeppelin", limit=10, project_id=project_id
    )
    assert foreign_scope == []


@pytest.mark.asyncio
async def test_recent_messages_count_as_last_activity(db_pool, history_user):
    chats = ChatsRepository(pool=db_pool)
    messages = MessagesRepository(pool=db_pool)
    chat = await _chat_with_message_at(
        db_pool,
        chats,
        messages,
        history_user.id,
        "Revived chat",
        datetime(2026, 1, 1, tzinfo=UTC),
        text="quokka migration plan",
    )
    await messages.create(chat.id, {"role": "user", "content": "quokka follow-up"})

    since = datetime(2026, 6, 1, tzinfo=UTC)
    listed = await chats.list_recent(history_user.id, limit=10, since=since)
    assert [item.chat_id for item in listed] == [chat.id]
    hits = await chats.search(history_user.id, "quokka", limit=10, since=since)
    assert [hit.chat_id for hit in hits] == [chat.id]


@pytest.mark.asyncio
async def test_search_is_not_crowded_out_by_titles_that_share_a_few_letters(
    db_pool, history_user
):
    chats = ChatsRepository(pool=db_pool)
    messages = MessagesRepository(pool=db_pool)
    for title in (
        "Restaurant recommendations",
        "Test results review",
        "Weekly status report",
        "Release checklist",
        "Travel reimbursement",
        "Reset the staging server",
        "Interview questions",
        "Spreadsheet formulas",
        "Electricity bill",
        "Best practices for caching",
        "Quarterly forecast",
        "Desk setup",
    ):
        chat = await chats.create(history_user.id, title=title)
        await messages.create(chat.id, {"role": "user", "content": "Unrelated."})
    mentions = []
    for title, text in (
        ("Vendor call", "Kestrel moves to May."),
        ("Planning", "Who owns the Kestrel rollout?"),
    ):
        chat = await chats.create(history_user.id, title=title)
        await messages.create(chat.id, {"role": "user", "content": text})
        mentions.append(chat.id)
    titled = await chats.create(history_user.id, title="Kestrel's budget")
    await messages.create(titled.id, {"role": "user", "content": "Numbers inside."})
    expected = {*mentions, titled.id}

    # Partial words still match titles, and the search survives a generic plan.
    params = db_pool._connect_kwargs
    async with asyncpg.create_pool(
        *db_pool._connect_args,
        **params,
        min_size=1,
        max_size=1,
        server_settings={"plan_cache_mode": "force_generic_plan"},
    ) as generic_pool:
        repo = ChatsRepository(pool=generic_pool)
        for query in ("Kestrel", "kestrel?", "what about Kestrel"):
            hits = await repo.search(history_user.id, query, limit=10)
            assert expected <= {hit.chat_id for hit in hits}, query
        hits = await repo.search(history_user.id, "Kestrel", limit=10)
        assert {hit.chat_id for hit in hits} == expected
        hits = await repo.search(history_user.id, "Kestr", limit=10)
        assert [hit.chat_id for hit in hits] == [titled.id]
        # An apostrophe splits a word, rather than joining "l's" into its n-grams.
        hits = await repo.search(history_user.id, "Kestrel's", limit=10)
        assert titled.id in {hit.chat_id for hit in hits}
        assert await repo.search(history_user.id, "?", limit=10) == []
        # A stopword still matches messages, but not inside titles such as "Weather".
        weather = await chats.create(history_user.id, title="Weather")
        hits = await repo.search(history_user.id, "the", limit=10)
        assert weather.id not in {hit.chat_id for hit in hits}
        assert {hit.source for hit in hits} == {"message"}
