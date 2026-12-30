import pytest

from tools.mcp_capability_handler import McpCapabilityHandler
from tools.meta_handler import MetaToolHandler
from tools.skill_handler import SkillHandler


@pytest.fixture(autouse=True)
def _forget_published_capabilities():
    """The handlers remember what they published by the client's id(), which
    Python can reuse for the next test's fake client."""
    for handler in (MetaToolHandler, SkillHandler, McpCapabilityHandler):
        handler._published_capability_keys.clear()
