"""Memory is on or off, and the org setting is a ceiling."""

import pytest

from memory import MemoryMode, resolve_memory_mode

pytestmark = pytest.mark.unit

ON, OFF = MemoryMode.ON, MemoryMode.OFF


@pytest.mark.parametrize(
    ("user", "org", "effective"),
    [
        (None, ON, ON),
        (None, OFF, OFF),
        (ON, ON, ON),
        (OFF, ON, OFF),
        (ON, OFF, OFF),
        (OFF, OFF, OFF),
    ],
)
def test_org_setting_is_a_ceiling(user, org, effective):
    assert resolve_memory_mode(user, org) == effective


@pytest.mark.parametrize(
    ("raw", "mode"),
    [
        ("on", ON),
        ("chat", ON),
        ("full", ON),
        ("FULL", ON),
        ("off", OFF),
        (None, None),
        ("", None),
        ("nonsense", None),
    ],
)
def test_old_levels_read_as_on(raw, mode):
    assert MemoryMode.parse(raw) == mode
