import pytest

from tools.local_command_policy import is_always_allowed, matches_prefix


@pytest.mark.parametrize(
    "command",
    [
        "npm test",
        "npm test -- --watch",
        "  npm   test  src/app.test.ts",
    ],
)
def test_matching_commands(command: str):
    assert matches_prefix(command, "npm test")


@pytest.mark.parametrize(
    "command",
    [
        "npm",
        "npm install",
        "npm testing",
        "npm test | tee out.txt",
        "npm test > out.txt",
        "npm test && rm -rf .",
        "npm test; rm -rf .",
        "npm test & disown",
        "npm test $(whoami)",
        "npm test `whoami`",
        "npm test\nrm -rf .",
        "sudo npm test",
        "npm test %PATH%",
    ],
)
def test_refused_or_different_commands(command: str):
    assert not matches_prefix(command, "npm test")


@pytest.mark.parametrize(
    "prefix", ["bash", "python", "npx", "sudo", "npm test |", "", "./run"]
)
def test_prefixes_the_app_never_offers_match_nothing(prefix: str):
    assert not matches_prefix(f"{prefix} anything", prefix)


def test_any_of_several_prefixes():
    assert is_always_allowed("git status --short", ["npm test", "git status"])
    assert not is_always_allowed("git push", ["npm test", "git status"])
    assert not is_always_allowed("git status", [])
