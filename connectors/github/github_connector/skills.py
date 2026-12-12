"""Skills that guide chat through common GitHub work with the MCP tools.

Tool names match the bundled github-mcp-server and the allowlist in config.py.
"""

from omni_connector import ConnectorSkillDefinition

_READ = """Look into a GitHub issue or pull request.

Every tool needs `owner` and `repo`. Take them from search results or the indexed
documents. Never guess them.

1. Find the item in the Omni index first. Its attributes carry the repo and number.
   Otherwise use `search_issues`, `search_pull_requests`, `list_issues` or
   `list_pull_requests`.
2. Read an issue with `issue_read` (`method`: `get`, `get_comments`, `get_labels`).
   Read a pull request with `pull_request_read` (`method`: `get`, `get_files`,
   `get_diff`, `get_reviews`, `get_review_comments`, `get_status`).
3. For code, use `get_file_contents` or `get_repository_tree`. If CI is involved,
   use `actions_list`, `actions_get` and `get_job_logs`.
4. Answer with the numbers and authors you read, and say what you could not see.
"""

_WRITE = """Change something on GitHub as the connected user.

Every write asks the user for approval, and it runs as their own GitHub account.
Look up the exact repo and number first, then write.

- Comment on an issue or pull request: `add_issue_comment` with `issue_number`.
  It works for both. To reply inside a review thread, use
  `add_reply_to_pull_request_comment` with the numeric comment id.
- Create an issue: search with `search_issues` for a duplicate first. Then call
  `issue_write` with `method: "create"`, a short title, and a body with context and
  steps. Set `labels` only if `list_label` shows them. Set `assignees` only when
  asked.
- Update an issue: read it with `issue_read`, then `issue_write` with
  `method: "update"` and only the fields that change.
- Review a pull request: call `pull_request_review_write` with `method: "create"`
  and an `event` of `COMMENT`, `APPROVE` or `REQUEST_CHANGES`. For comments on
  specific lines, create it without an `event`, add each one with
  `add_comment_to_pending_review`, then submit with `method: "submit_pending"`.
  Read the diff first, and do not approve a pull request the user did not ask you to.
- Open a pull request: `create_branch`, then `create_or_update_file` or
  `push_files` on that branch, then `create_pull_request`. Merging is not available.

If a tool says the repo is outside the source's scope, tell the user. Do not look
for another way in.
"""

_SKILLS = [
    ("github-read", "Read GitHub issues and pull requests", _READ),
    ("github-write", "Comment, file issues and review pull requests", _WRITE),
]


def connector_skills() -> list[ConnectorSkillDefinition]:
    return [
        ConnectorSkillDefinition(
            id=skill_id,
            title=title,
            description=title,
            source_types=["github"],
            content=content,
        )
        for skill_id, title, content in _SKILLS
    ]
