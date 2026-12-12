from anthropic.types import ToolParam

from extensions import AIExtension, extension_tool_handlers
from extensions.registry import set_active_extensions
from state import AppState
from tools.registry import ToolContext, ToolResult


class EchoHandler:
    def get_tools(self) -> list[ToolParam]:
        return [
            {
                "name": "echo",
                "description": "Echo.",
                "input_schema": {"type": "object", "properties": {}},
            }
        ]

    def can_handle(self, tool_name: str) -> bool:
        return tool_name == "echo"

    def requires_approval(self, tool_name: str) -> bool:
        return False

    async def execute(
        self, tool_name: str, tool_input: dict, context: ToolContext
    ) -> ToolResult:
        return ToolResult(content=[{"type": "text", "text": "echo"}])


class WithTool(AIExtension):
    id = "with-tool"

    def __init__(self) -> None:
        self.handler = EchoHandler()

    async def tool_handlers(self, app_state: AppState) -> list[EchoHandler]:
        return [self.handler]


class WithoutTool(AIExtension):
    id = "without-tool"


async def test_collects_handlers_from_every_extension():
    with_tool = WithTool()
    set_active_extensions([WithoutTool(), with_tool])
    try:
        handlers = await extension_tool_handlers(AppState())
    finally:
        set_active_extensions([])
    assert handlers == [with_tool.handler]


async def test_no_extensions_means_no_handlers():
    set_active_extensions([])
    assert await extension_tool_handlers(AppState()) == []
