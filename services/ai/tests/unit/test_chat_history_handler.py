from datetime import UTC, datetime
from typing import Any

import pytest

from db.chats import OneProject, OutsideOtherProjects
from db.models import Chat, ChatListItem, ChatMessage, Project, UserConfiguration
from tools.chat_history_handler import (
    _MAX_MESSAGE_TEXT,
    ChatHistoryToolHandler,
    _render_message_content,
    _truncate,
)
from tools.registry import ToolContext
from tools.searcher_client import (
    ChatSearchHit,
    ChatSearchRequest,
    ChatSearchResponse,
    ChatSnippet,
    OutsideOtherProjectsScope,
    ProjectScope,
)


class FakeSearcher:
    def __init__(self, hits: list[ChatSearchHit] | None = None) -> None:
        self.hits = hits or []
        self.request: ChatSearchRequest | None = None

    async def search_chats(self, request: ChatSearchRequest) -> ChatSearchResponse:
        self.request = request
        return ChatSearchResponse(results=self.hits)


class FakeChatsRepository:
    def __init__(self, chat: Chat | None = None) -> None:
        self.chat = chat
        self.list_args: dict[str, Any] | None = None
        self.listed: list[ChatListItem] = []
        self.marked: list[str] = []

    async def list_recent(self, **kwargs: Any) -> list[ChatListItem]:
        self.list_args = kwargs
        return self.listed

    async def saw_other_project(self, chat_ids: list[str]) -> bool:
        return False

    async def mark_saw_other_project(self, chat_id: str) -> None:
        self.marked.append(chat_id)

    async def get(self, chat_id: str) -> Chat | None:
        return self.chat if self.chat is not None and self.chat.id == chat_id else None


class FakeMessagesRepository:
    def __init__(self, paths: dict[str | None, list[ChatMessage]]) -> None:
        self.paths = paths
        self.path_args: tuple[str, str | None] | None = None

    async def get_active_path(
        self, chat_id: str, message_id: str | None = None
    ) -> list[ChatMessage]:
        self.path_args = (chat_id, message_id)
        return self.paths.get(message_id, [])


class FakeProjectsRepository:
    def __init__(self, projects: list[Project] | None = None) -> None:
        self.projects = projects or []

    async def list_for_user(self, user_id: str) -> list[Project]:
        return [p for p in self.projects if p.user_id == user_id]

    async def get(self, project_id: str) -> Project | None:
        return next((p for p in self.projects if p.id == project_id), None)


def _project(project_id: str, name: str) -> Project:
    now = datetime.now(UTC)
    return Project(
        id=project_id,
        user_id="01USER",
        name=name,
        description=None,
        instructions=None,
        is_archived=False,
        created_at=now,
        updated_at=now,
    )


def _chat() -> Chat:
    now = datetime.now(UTC)
    return Chat(
        id="01CHAT",
        user_id="01USER",
        title="Planning conversation",
        model_id=None,
        created_at=now,
        updated_at=now,
    )


def _message(
    message_id: str,
    sequence: int,
    content: object,
    parent_id: str | None = None,
) -> ChatMessage:
    return ChatMessage(
        id=message_id,
        chat_id="01CHAT",
        message_seq_num=sequence,
        message={"role": "user" if sequence % 2 else "assistant", "content": content},
        created_at=datetime.now(UTC),
        parent_id=parent_id,
    )


def _context(user_id: str | None = "01USER") -> ToolContext:
    return ToolContext(chat_id="01CURRENT", user_id=user_id)


@pytest.mark.asyncio
async def test_search_chats_is_user_scoped_and_returns_branch_anchor() -> None:
    hits = [
        ChatSearchHit(
            chat_id="01CHAT",
            title="Planning conversation",
            last_activity_at=datetime(2026, 1, 1, tzinfo=UTC),
            message_count=4,
            source="message",
            snippet=ChatSnippet(
                message_id="01MATCH", text="We decided to ship the feature in March."
            ),
        )
    ]
    searcher = FakeSearcher(hits)
    handler = ChatHistoryToolHandler(
        searcher=searcher,
        chats_repo=FakeChatsRepository(),
        messages_repo=FakeMessagesRepository({}),
        projects_repo=FakeProjectsRepository(),
    )

    result = await handler.execute(
        "search_chats", {"query": "feature launch"}, _context()
    )

    assert result.is_error is False
    text = result.content[0]["text"]
    assert "01CHAT" in text
    assert "01MATCH" in text
    assert searcher.request == ChatSearchRequest(
        user_id="01USER",
        query="feature launch",
        limit=10,
        exclude_chat_id="01CURRENT",
        scope=OutsideOtherProjectsScope(),
    )


@pytest.mark.asyncio
async def test_read_chat_paginates_active_branch() -> None:
    chat = _chat()
    first = _message("01ROOT", 1, "What did we decide?")
    second = _message("01ASSIST", 2, "We decided to ship in March.", parent_id=first.id)
    third = _message("01LAST", 3, "Thanks.", parent_id=second.id)
    path = [first, second, third]
    messages = FakeMessagesRepository({None: path})
    handler = ChatHistoryToolHandler(
        searcher=FakeSearcher(),
        chats_repo=FakeChatsRepository(chat),
        messages_repo=messages,
        projects_repo=FakeProjectsRepository(),
    )

    result = await handler.execute(
        "read_chat", {"chat_id": chat.id, "limit": 2}, _context()
    )

    assert result.is_error is False
    text = result.content[0]["text"]
    assert "seq 1" in text
    assert "seq 2" in text
    assert "seq 3" not in text
    assert "start_seq=3" in text
    assert "message_id=01LAST" in text
    assert messages.path_args == (chat.id, None)


@pytest.mark.asyncio
async def test_read_chat_uses_requested_branch_and_sequence_range() -> None:
    chat = _chat()
    root = _message("01ROOT", 1, "Root")
    branch_message = _message("01BRANCH", 4, "Edited answer", parent_id=root.id)
    branch = [root, branch_message]
    messages = FakeMessagesRepository({branch_message.id: branch})
    handler = ChatHistoryToolHandler(
        searcher=FakeSearcher(),
        chats_repo=FakeChatsRepository(chat),
        messages_repo=messages,
        projects_repo=FakeProjectsRepository(),
    )

    result = await handler.execute(
        "read_chat",
        {
            "chat_id": chat.id,
            "message_id": branch_message.id,
            "start_seq": 4,
            "end_seq": 4,
        },
        _context(),
    )

    text = result.content[0]["text"]
    assert "Edited answer" in text
    assert "Root" not in text
    assert messages.path_args == (chat.id, branch_message.id)


@pytest.mark.asyncio
async def test_chat_history_is_unavailable_without_user_context() -> None:
    chats = FakeChatsRepository()
    searcher = FakeSearcher()
    handler = ChatHistoryToolHandler(
        searcher=searcher,
        chats_repo=chats,
        messages_repo=FakeMessagesRepository({}),
        projects_repo=FakeProjectsRepository(),
    )

    result = await handler.execute(
        "search_chats", {"query": "anything"}, _context(None)
    )

    assert result.is_error is False
    assert "no user context" in result.content[0]["text"]
    assert searcher.request is None


@pytest.mark.asyncio
async def test_read_chat_summarizes_tool_blocks_and_omits_thinking() -> None:
    chat = _chat()
    message = _message(
        "01MSG",
        1,
        [
            {"type": "thinking", "thinking": "secret reasoning"},
            {"type": "tool_use", "name": "search", "input": {"query": "launch"}},
            {
                "type": "tool_result",
                "content": [{"type": "text", "text": "Found the launch decision."}],
            },
        ],
    )
    handler = ChatHistoryToolHandler(
        searcher=FakeSearcher(),
        chats_repo=FakeChatsRepository(chat),
        messages_repo=FakeMessagesRepository({None: [message]}),
    )

    result = await handler.execute("read_chat", {"chat_id": chat.id}, _context())

    text = result.content[0]["text"]
    assert "Tool call: search" in text
    assert "Found the launch decision." in text
    assert "secret reasoning" not in text


@pytest.mark.asyncio
async def test_read_chat_preserves_end_sequence_in_pagination() -> None:
    chat = _chat()
    path = [
        _message(f"01MSG{index}", index, f"Message {index}") for index in range(1, 5)
    ]
    handler = ChatHistoryToolHandler(
        searcher=FakeSearcher(),
        chats_repo=FakeChatsRepository(chat),
        messages_repo=FakeMessagesRepository({None: path}),
    )

    result = await handler.execute(
        "read_chat",
        {"chat_id": chat.id, "limit": 2, "end_seq": 3},
        _context(),
    )

    text = result.content[0]["text"]
    assert "seq 1" in text
    assert "seq 2" in text
    assert "seq 3" not in text
    assert "seq 4" not in text
    assert "start_seq=3, end_seq=3" in text


def test_render_message_content_truncates_combined_text_blocks_once() -> None:
    content = [
        {"type": "text", "text": "a" * 3_000},
        {"type": "text", "text": "b" * 3_000},
    ]
    rendered = _render_message_content(_message("01LONG", 1, content))

    expected = _truncate("a" * 3_000 + "\n" + "b" * 3_000, _MAX_MESSAGE_TEXT)
    assert rendered == expected
    assert len(rendered) <= _MAX_MESSAGE_TEXT


@pytest.mark.asyncio
async def test_read_chat_recounts_messages_after_output_trimming() -> None:
    chat = _chat()
    path = [_message(f"01MSG{index}", index, "a" * 622) for index in range(1, 51)]
    handler = ChatHistoryToolHandler(
        searcher=FakeSearcher(),
        chats_repo=FakeChatsRepository(chat),
        messages_repo=FakeMessagesRepository({None: path}),
    )

    result = await handler.execute(
        "read_chat", {"chat_id": chat.id, "limit": 50}, _context()
    )

    text = result.content[0]["text"]
    rendered_count = sum(1 for line in text.splitlines() if line.startswith("[seq "))
    assert f"Showing {rendered_count} of 50 messages" in text


@pytest.mark.asyncio
async def test_read_chat_caps_total_output_and_continues() -> None:
    chat = _chat()
    large_content = [
        {"type": "text", "text": "a" * 1_500},
        {"type": "text", "text": "b" * 1_500},
    ]
    path = [_message(f"01MSG{index}", index, large_content) for index in range(1, 21)]
    handler = ChatHistoryToolHandler(
        searcher=FakeSearcher(),
        chats_repo=FakeChatsRepository(chat),
        messages_repo=FakeMessagesRepository({None: path}),
    )

    result = await handler.execute("read_chat", {"chat_id": chat.id}, _context())

    text = result.content[0]["text"]
    assert len(text) <= 32_000
    assert "next_start_seq=" in text


def _handler(
    chats: FakeChatsRepository,
    projects: list[Project] | None = None,
    searcher: FakeSearcher | None = None,
) -> ChatHistoryToolHandler:
    return ChatHistoryToolHandler(
        searcher=searcher or FakeSearcher(),
        chats_repo=chats,
        messages_repo=FakeMessagesRepository({}),
        projects_repo=FakeProjectsRepository(projects),
    )


@pytest.mark.asyncio
async def test_search_chats_passes_date_and_project_filters_in_user_timezone() -> None:
    searcher = FakeSearcher()
    context = ToolContext(
        chat_id="01CURRENT",
        user_id="01USER",
        user_configuration=UserConfiguration(timezone="Asia/Kolkata"),
    )

    await _handler(
        FakeChatsRepository(),
        [_project("01PROJECTAAAAAAAAAAAAAAAAA", "Omni")],
        searcher,
    ).execute(
        "search_chats",
        {
            "query": "launch",
            "since": "2026-12-14",
            "until": "2026-12-20",
            "project": "omni",
        },
        context,
    )

    assert searcher.request is not None
    assert searcher.request.since == datetime(2026, 12, 13, 18, 30, tzinfo=UTC)
    assert searcher.request.until == datetime(2026, 12, 20, 18, 30, tzinfo=UTC)
    assert searcher.request.scope == ProjectScope(
        project_id="01PROJECTAAAAAAAAAAAAAAAAA"
    )
    assert searcher.request.user_id == "01USER"


@pytest.mark.asyncio
async def test_list_chats_formats_items_and_scopes_to_the_caller() -> None:
    chats = FakeChatsRepository()
    chats.listed = [
        ChatListItem(
            chat_id="01CHAT",
            title="Release planning",
            project_id="01PROJECTAAAAAAAAAAAAAAAAA",
            project_name="Omni",
            last_activity_at=datetime(2026, 12, 15, 9, 30, tzinfo=UTC),
            message_count=6,
        ),
        ChatListItem(
            chat_id="01OTHER",
            title=None,
            project_id=None,
            project_name=None,
            last_activity_at=datetime(2026, 12, 14, 9, 30, tzinfo=UTC),
            message_count=2,
        ),
    ]

    result = await _handler(chats).execute(
        "list_chats", {"since": "2026-12-14T00:00:00Z"}, _context()
    )

    assert result.is_error is False
    text = result.content[0]["text"]
    assert 'chat_id=01CHAT; title="Release planning"; project="Omni"' in text
    assert "last_activity=2026-12-15 09:30 UTC" in text
    assert 'chat_id=01OTHER; title="Untitled chat"; last_activity' in text
    assert chats.list_args == {
        "user_id": "01USER",
        "limit": 20,
        "since": datetime(2026, 12, 14, tzinfo=UTC),
        "until": None,
        "scope": OutsideOtherProjects(None),
        "exclude_chat_id": "01CURRENT",
    }


@pytest.mark.asyncio
async def test_list_chats_reports_an_empty_range() -> None:
    result = await _handler(FakeChatsRepository()).execute("list_chats", {}, _context())

    assert result.is_error is False
    assert result.content[0]["text"] == "No past chats in that range."


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "tool_input",
    [
        {"since": "last week"},
        {"since": "2026-W51"},
        {"until": "9999-12-31"},
        {"since": "2026-12-20", "until": "2026-12-14"},
        {"until": "  "},
    ],
)
async def test_list_chats_rejects_bad_date_bounds(tool_input: dict[str, str]) -> None:
    chats = FakeChatsRepository()

    result = await _handler(chats).execute("list_chats", tool_input, _context())

    assert result.is_error is True
    assert chats.list_args is None


@pytest.mark.asyncio
async def test_list_chats_is_unavailable_without_user_context() -> None:
    chats = FakeChatsRepository()

    result = await _handler(chats).execute("list_chats", {}, _context(None))

    assert "no user context" in result.content[0]["text"]
    assert chats.list_args is None


@pytest.mark.asyncio
async def test_a_search_naming_no_project_says_which_were_not_covered() -> None:
    searcher = FakeSearcher()
    projects = [_project("01ATLAS", "Atlas"), _project("01HERE", "Current")]
    context = ToolContext(chat_id="01CURRENT", user_id="01USER", project_id="01HERE")

    result = await _handler(FakeChatsRepository(), projects, searcher).execute(
        "search_chats", {"query": "contact", "project": ""}, context
    )

    assert searcher.request is not None
    assert searcher.request.scope == OutsideOtherProjectsScope(
        current_project_id="01HERE"
    )
    assert 'other projects ("Atlas")' in result.content[0]["text"]


@pytest.mark.asyncio
async def test_looking_in_another_project_warns_against_saving_what_is_found() -> None:
    result = await _handler(
        FakeChatsRepository(), [_project("01ATLAS", "Atlas")]
    ).execute("list_chats", {"project": "atlas"}, _context())

    assert 'from the project "Atlas"' in result.content[0]["text"]
    assert "can't be saved to memory" in result.content[0]["text"]


@pytest.mark.asyncio
async def test_an_unknown_project_is_an_error_that_lists_the_projects() -> None:
    searcher = FakeSearcher()

    result = await _handler(
        FakeChatsRepository(), [_project("01ATLAS", "Atlas")], searcher
    ).execute("search_chats", {"query": "contact", "project": "Borealis"}, _context())

    assert result.is_error is True
    assert searcher.request is None
    assert '"Atlas"' in result.content[0]["text"]
