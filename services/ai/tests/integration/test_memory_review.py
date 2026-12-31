"""The background review that saves what a user mentioned in passing in a chat."""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from datetime import timedelta

import pytest
from ulid import ULID

import db.connection
from db import ChatsRepository, MessagesRepository, UsersRepository
from db.memories import MemoriesRepository
from db.memory_reviews import MAX_ATTEMPTS, MemoryReviewsRepository
from memory.builtin import REVIEW_MAX_MESSAGES, PostgresMemoryProvider
from memory.types import (
    MemoryAuthor,
    MemoryKind,
    MemoryLocation,
    MemorySource,
    MemoryView,
    SaveMemoryRequest,
)
from provider_cache import ResolvedModel
from providers import TokenUsage
from services.chat_memories import notify_turn_started
from services.memory_review import MemoryReviewer

pytestmark = pytest.mark.integration

LEASE = timedelta(minutes=5)
QUIET = timedelta(minutes=10)


class _ReviewModel:
    """Replies with the given entries and keeps the prompts it got."""

    provider_type = "openai_compatible"

    def __init__(self) -> None:
        self.entries: list[dict] = []
        self.prompts: list[str] = []
        self.error: Exception | None = None
        self.while_working = None

    async def generate_response(self, prompt, max_tokens=None, *, model, reasoning):
        self.prompts.append(prompt)
        if self.while_working is not None:
            await self.while_working()
        if self.error is not None:
            raise self.error
        reply = f"```json\n{json.dumps({'memories': self.entries})}\n```"
        return reply, TokenUsage(input_tokens=1200, output_tokens=80)


@dataclass
class _ModelCache:
    model: _ReviewModel
    record_id: str

    async def resolve_secondary_or_default(self) -> ResolvedModel:
        return ResolvedModel(self.model, self.record_id, "review-model")


@dataclass
class _World:
    pool: object
    user_id: str
    chat_id: str
    provider: PostgresMemoryProvider
    model: _ReviewModel
    reviewer: MemoryReviewer
    project_id: str | None = None
    messages: MessagesRepository = field(default_factory=MessagesRepository)

    async def say(self, text: str, reply: str = "Noted.", chat_id: str | None = None):
        """One whole turn, as the chat endpoint runs it."""
        chat_id = chat_id or self.chat_id
        path = await self.messages.get_active_path(chat_id)
        question = await self.messages.create(
            chat_id,
            {"role": "user", "content": text},
            parent_id=path[-1].id if path else None,
        )
        await self.provider.on_turn_started(
            self.user_id, chat_id, self.project_id, question.message_seq_num
        )
        await self.messages.create(
            chat_id,
            {"role": "assistant", "content": [{"type": "text", "text": reply}]},
            parent_id=question.id,
        )
        await self.provider.on_chat_finished(self.user_id, chat_id, self.project_id)

    async def go_quiet(self) -> None:
        await self.pool.execute(
            "UPDATE chat_memory_reviews SET due_at = NOW() - INTERVAL '1 second'"
        )

    async def review(self) -> bool:
        await self.go_quiet()
        return await self.reviewer.run_next()

    async def waiting(self):
        return await self.pool.fetchrow(
            "SELECT *, due_at <= NOW() AS due FROM chat_memory_reviews WHERE chat_id = $1",
            self.chat_id,
        )

    async def entries(self):
        return await self.provider.list_entries(self.user_id)

    async def remember(self, subject: str, content: str, **changes):
        source = changes.pop("source", MemorySource.ASSISTANT)
        result = await self.provider.save(
            SaveMemoryRequest(
                user_id=self.user_id,
                view=MemoryView.everything(),
                location=changes.pop("location", MemoryLocation.user()),
                kind=changes.pop("kind", MemoryKind.NOTE),
                subject=subject,
                content=content,
                author=MemoryAuthor(user_id=self.user_id, source=source),
                **changes,
            )
        )
        return result.memory


def _entry(subject: str, content: str, **changes) -> dict:
    return {
        "id": None,
        "subject": subject,
        "content": content,
        "kind": "note",
        "expires_at": None,
        **changes,
    }


@pytest.fixture
async def world(db_pool, monkeypatch):
    monkeypatch.setattr(db.connection, "_db_pool", db_pool, raising=False)
    await db_pool.execute("DELETE FROM chat_memory_reviews")
    user = await UsersRepository(db_pool).create(
        email=f"{ULID()}@test.local",
        password_hash="not-a-real-hash",
        full_name="Review User",
    )
    provider_id, model_id = str(ULID()), str(ULID())
    await db_pool.execute(
        "INSERT INTO model_providers (id, name, provider_type, config) "
        "VALUES ($1, 'Review provider', 'openai_compatible', '{}')",
        provider_id,
    )
    await db_pool.execute(
        "INSERT INTO models (id, model_provider_id, model_id, display_name) "
        "VALUES ($1, $2, 'review-model', 'Review model')",
        model_id,
        provider_id,
    )
    chat = await ChatsRepository(db_pool).create(user_id=user.id)
    model = _ReviewModel()
    provider = PostgresMemoryProvider(MemoriesRepository(db_pool))
    yield _World(
        pool=db_pool,
        user_id=user.id,
        chat_id=chat.id,
        provider=provider,
        model=model,
        reviewer=MemoryReviewer(provider, _ModelCache(model, model_id)),
    )
    await db_pool.execute("DELETE FROM users WHERE id = $1", user.id)
    await db_pool.execute("DELETE FROM model_providers WHERE id = $1", provider_id)


async def test_a_quiet_chat_is_reviewed_once_and_its_facts_saved(world):
    await world.say("We moved payroll to Rippling. Draft the note?")
    assert await world.reviewer.run_next() is False

    world.model.entries = [_entry("Payroll provider", "Payroll runs on Rippling.")]
    assert await world.review() is True
    assert await world.waiting() is None
    assert await world.review() is False

    [saved] = await world.entries()
    assert (saved.subject, saved.kind) == ("Payroll provider", MemoryKind.NOTE)
    assert (saved.source, saved.source_chat_id) == (
        MemorySource.ASSISTANT,
        world.chat_id,
    )


async def test_the_next_review_reads_only_newer_messages(world):
    await world.say("First fact", "First reply")
    await world.review()
    await world.say("Second fact", "Second reply")
    await world.review()
    _, second = world.model.prompts
    assert "Second fact" in second and "First fact" not in second


async def test_a_long_chat_is_reviewed_without_waiting_for_quiet(world):
    for number in range(REVIEW_MAX_MESSAGES - 1):
        await world.say(f"Message {number}")
    assert not (await world.waiting())["due"]
    await world.say("One more")
    assert (await world.waiting())["due"]
    assert await world.reviewer.run_next() is True
    assert await world.waiting() is None


async def test_a_long_stretch_is_read_in_parts(world, monkeypatch):
    monkeypatch.setattr("services.memory_review._TRANSCRIPT_MAX_CHARS", 100)
    await world.say("Alpha " + "a" * 80)
    await world.say("Beta " + "b" * 80)
    await world.review()
    assert (await world.waiting())["due"]
    while await world.review():
        pass
    assert ["Alpha" in p for p in world.model.prompts][0]
    assert sum("Alpha" in p for p in world.model.prompts) == 1
    assert sum("Beta" in p for p in world.model.prompts) == 1


async def test_messages_sent_during_a_review_are_read_by_the_next_one(world):
    await world.say("First fact")

    async def user_writes_again():
        world.model.while_working = None
        await world.say("Second fact")

    world.model.while_working = user_writes_again
    await world.review()
    waiting = await world.waiting()
    assert waiting is not None and not waiting["due"]
    await world.review()
    assert "First fact" not in world.model.prompts[1]
    assert "Second fact" in world.model.prompts[1]


async def test_two_workers_never_claim_the_same_review(world):
    await world.say("A fact")
    await world.go_quiet()
    repo = MemoryReviewsRepository(world.pool)
    claims = await asyncio.gather(*(repo.claim(LEASE) for _ in range(5)))
    assert sum(claim is not None for claim in claims) == 1


async def test_one_user_has_one_review_running_at_a_time(world):
    other = await ChatsRepository(world.pool).create(user_id=world.user_id)
    await world.say("A fact")
    await world.say("The same fact", chat_id=other.id)
    await world.go_quiet()
    repo = MemoryReviewsRepository(world.pool)
    first = await repo.claim(LEASE)
    assert first is not None
    assert await repo.claim(LEASE) is None
    await repo.finish(first, 99, False, QUIET)
    second = await repo.claim(LEASE)
    assert second is not None and second.chat_id != first.chat_id


async def test_a_review_interrupted_by_a_restart_runs_again(world):
    await world.say("A fact")
    await world.go_quiet()
    repo = MemoryReviewsRepository(world.pool)
    lost = await repo.claim(LEASE)
    await world.pool.execute(
        "UPDATE chat_memory_reviews SET lease_expires_at = NOW() - INTERVAL '1 second'"
    )
    taken_over = await repo.claim(LEASE)
    assert taken_over is not None
    assert not await repo.is_current(lost)
    await repo.finish(lost, 99, False, QUIET)
    assert await repo.is_current(taken_over)


async def test_a_failing_review_is_retried_and_then_given_up(world):
    await world.say("A fact")
    world.model.error = RuntimeError("the provider is down")
    for _ in range(MAX_ATTEMPTS):
        assert await world.review() is True
        assert not (await world.waiting())["due"]
    assert await world.review() is False
    assert await world.waiting() is None


async def test_an_entry_deleted_before_the_review_is_named_as_deleted(world):
    await world.say("Remember that I prefer tea")
    entry = await world.remember("Favourite drink", "Prefers tea.")
    await world.provider.delete(world.user_id, entry.id, MemoryView.everything())
    await world.review()
    [prompt] = world.model.prompts
    assert "Deleted from memory" in prompt
    assert "Favourite drink: Prefers tea." in prompt


async def test_an_entry_deleted_during_a_review_stops_it_from_saving(world):
    await world.say("I prefer tea")
    entry = await world.remember("Favourite drink", "Prefers tea.")
    world.model.entries = [_entry("Drinks", "Likes tea.")]

    async def user_deletes():
        world.model.while_working = None
        await world.provider.delete(world.user_id, entry.id, MemoryView.everything())

    world.model.while_working = user_deletes
    await world.review()
    assert await world.entries() == []
    world.model.entries = []
    await world.review()
    assert "Deleted from memory" in world.model.prompts[1]


async def test_deleting_all_memory_drops_waiting_reviews(world):
    await world.say("I prefer tea")
    await world.provider.delete_all(world.user_id, None)
    assert await world.waiting() is None


async def test_nothing_is_read_once_memory_is_off(world):
    await world.say("I prefer tea")
    await world.pool.execute(
        "INSERT INTO configuration (scope, user_id, key, value) "
        "VALUES ('user', $1, 'memory_mode', '{\"value\": \"off\"}')",
        world.user_id,
    )
    await world.review()
    assert world.model.prompts == []
    assert await world.waiting() is None


async def test_a_turn_without_memory_is_never_read(world):
    await world.say("Before")
    await world.provider.on_turn_without_memory(world.user_id, world.chat_id)
    path = await world.messages.get_active_path(world.chat_id)
    await world.messages.create(
        world.chat_id,
        {"role": "user", "content": "Off the record"},
        parent_id=path[-1].id,
    )
    await world.say("After")
    await world.review()
    [prompt] = world.model.prompts
    assert "After" in prompt
    assert "Off the record" not in prompt and "Before" not in prompt


async def test_a_deleted_chat_is_not_read(world):
    await world.say("I prefer tea")
    await world.pool.execute(
        "UPDATE chats SET is_deleted = TRUE WHERE id = $1", world.chat_id
    )
    await world.review()
    assert world.model.prompts == []
    assert await world.waiting() is None


async def test_an_entry_is_updated_by_id_unless_it_is_newer_than_the_chat(world):
    old = await world.remember("Report format", "PDF", kind=MemoryKind.CORE)
    await world.say("From now on send reports as slides")
    world.model.entries = [
        _entry("Report format", "Slides", id=old.id, kind="core"),
    ]
    await world.review()
    [updated] = await world.entries()
    assert (updated.id, updated.content) == (old.id, "Slides")

    await world.say("Slides as usual")
    await world.remember(
        "Report format",
        "Word",
        kind=MemoryKind.CORE,
        memory_id=old.id,
        source=MemorySource.USER,
    )
    await world.review()
    [kept] = await world.entries()
    assert kept.content == "Word"


async def test_a_new_entry_does_not_overwrite_one_the_model_was_not_shown(world):
    # Unrelated to the chat, so the prompt lists only its subject.
    await world.remember("Offsite", "Lisbon in May, budget 20,000 euros.")
    await world.say("Payroll moved to Rippling")
    world.model.entries = [_entry("Offsite", "Something else")]
    await world.review()
    assert "Lisbon in May" not in world.model.prompts[0]
    [kept] = await world.entries()
    assert kept.content.startswith("Lisbon")


async def _move_into_project(world) -> str:
    project_id = str(ULID())
    await world.pool.execute(
        "INSERT INTO projects (id, user_id, name) VALUES ($1, $2, 'Gamma')",
        project_id,
        world.user_id,
    )
    await _move(world, project_id)
    return project_id


async def _move(world, project_id: str | None) -> None:
    await world.pool.execute(
        "UPDATE chats SET project_id = $2 WHERE id = $1", world.chat_id, project_id
    )
    world.project_id = project_id


async def test_a_project_fact_stays_in_its_project(world):
    general = await world.remember("Budget", "No budget yet", kind=MemoryKind.CORE)
    project_id = await _move_into_project(world)
    await world.say("Tomasz owns the budget. It is 40,000 euros.")
    world.model.entries = [
        # A model may still answer with a scope, or guess the id of a general entry.
        _entry("Budget owner", "Tomasz owns the budget.", scope="user"),
        _entry("Budget", "It is 40,000 euros.", id=general.id, kind="core"),
    ]
    await world.review()
    entries = {entry.id: entry for entry in await world.entries()}
    assert entries.pop(general.id).content == "No budget yet"
    assert len(entries) == 2
    assert {e.location for e in entries.values()} == {
        MemoryLocation.project(project_id)
    }
    assert general.id not in world.model.prompts[0]


async def test_replies_are_never_shown_to_the_review(world):
    await world.say("Who is the caterer for Gamma?", "Mira caters for Gamma.")
    await world.say("Thanks. By the way, I prefer tea.", "Noted, tea.")
    await world.review()
    [prompt] = world.model.prompts
    assert "I prefer tea" in prompt
    assert "Mira" not in prompt


async def test_what_was_said_in_a_project_is_not_reviewed_after_the_chat_leaves_it(
    world,
):
    left = await _move_into_project(world)
    await world.say("Mira caters", "Mira it is.")
    entry = await world.remember(
        "Caterer", "Mira caters.", location=MemoryLocation.project(world.project_id)
    )
    await world.provider.delete(world.user_id, entry.id, MemoryView.everything())
    await _move(world, None)
    assert await world.waiting() is None
    path = await world.messages.get_active_path(world.chat_id)
    chat = await ChatsRepository(world.pool).get(world.chat_id)
    # A turn paused inside the project and resumed outside.
    await notify_turn_started(world.provider, chat, path, memory_on=True)
    assert await world.waiting() is None
    # A turn that loaded the chat just before it left the project.
    chat.project_id = left
    await notify_turn_started(world.provider, chat, path[:1], memory_on=True)
    assert await world.waiting() is None
    # The same, with the move not committed yet.
    await _move(world, left)
    async with world.pool.acquire() as connection:
        async with connection.transaction():
            await connection.execute(
                "UPDATE chats SET project_id = NULL WHERE id = $1", world.chat_id
            )
            started = asyncio.create_task(
                notify_turn_started(world.provider, chat, path[:1], memory_on=True)
            )
            await asyncio.sleep(0.3)
    await started
    world.project_id = None
    assert await world.waiting() is None
    await world.say("I prefer tea", "Tea noted, and Mira caters.")
    await world.review()
    [prompt] = world.model.prompts
    assert "I prefer tea" in prompt
    assert "Mira" not in prompt


async def test_moving_a_chat_into_a_project_keeps_its_review(world):
    await world.say("Mira caters")
    await _move_into_project(world)
    assert await world.waiting() is not None
    await world.review()
    assert "Mira caters" in world.model.prompts[0]


async def test_a_deleted_project_entry_is_not_named_to_other_chats(world):
    project_id = await _move_into_project(world)
    entry = await world.remember(
        "Caterer", "Mira caters.", location=MemoryLocation.project(project_id)
    )
    outside = await ChatsRepository(world.pool).create(user_id=world.user_id)
    await world.say("Hello from the project")
    world.project_id = None
    await world.say("Hello from outside", chat_id=outside.id)
    await world.provider.delete(world.user_id, entry.id, MemoryView.everything())
    await world.review()
    await world.review()
    named = {"from the project" in p: "Mira caters." in p for p in world.model.prompts}
    assert named == {True: True, False: False}


async def test_a_fact_is_not_saved_twice_under_another_subject(world):
    await world.say("The launch budget is 40,000 euros")
    world.model.entries = [
        _entry("Launch budget", "The launch budget is 40,000 euros."),
        _entry("Budget", "Launch budget: 40000 euros"),
        _entry("Old budget", "The launch budget is not 40,000 euros."),
        _entry("Backend", "Prefers C++."),
        _entry("Tools", "Prefers C#."),
    ]
    await world.review()
    subjects = {e.subject for e in await world.entries()}
    assert subjects == {"Launch budget", "Old budget", "Backend", "Tools"}


async def test_tool_results_are_not_shown_to_the_review(world):
    await world.say("What does the contract say?")
    path = await world.messages.get_active_path(world.chat_id)
    await world.messages.create(
        world.chat_id,
        {
            "role": "user",
            "content": [
                {
                    "type": "tool_result",
                    "tool_use_id": "t1",
                    "content": [{"type": "text", "text": "Found in Drive"}],
                }
            ],
        },
        parent_id=path[-1].id,
    )
    await world.review()
    assert "Found in Drive" not in world.model.prompts[0]


async def test_the_tokens_are_recorded(world):
    await world.say("A fact")
    await world.review()
    for _ in range(50):
        row = await world.pool.fetchrow(
            "SELECT * FROM token_usage_events WHERE chat_id = $1", world.chat_id
        )
        if row is not None:
            break
        await asyncio.sleep(0.05)
    assert (row["purpose"], row["user_id"]) == ("memory_review", world.user_id)
    assert (row["input_tokens"], row["output_tokens"]) == (1200, 80)
