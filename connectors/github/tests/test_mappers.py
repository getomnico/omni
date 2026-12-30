"""Unit tests: GitHub API objects to Omni documents."""

from githubkit.versions.latest.models import Issue

from github_connector.mappers import map_issue_to_document

from tests.conftest import _issue_payload, _owner_payload


def _map(payload: dict) -> dict:
    issue = Issue.model_validate(payload)
    document = map_issue_to_document(
        issue, [], "content-1", "octocat/Hello-World", False
    )
    return document.attributes


def test_issue_without_assignee() -> None:
    assert _map(_issue_payload("octocat", "Hello-World", 1))["assignee"] == ""


def test_issue_with_assignees_uses_the_first() -> None:
    payload = _issue_payload("octocat", "Hello-World", 1)
    payload["assignees"] = [_owner_payload("alice", 10), _owner_payload("bob", 11)]
    assert _map(payload)["assignee"] == "alice"
