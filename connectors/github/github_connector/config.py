"""Configuration constants for GitHub connector."""

MAX_COMMENT_COUNT = 100
MAX_CONTENT_LENGTH = 100_000
ITEMS_PER_PAGE = 100
CHECKPOINT_INTERVAL = 50

GITHUB_MCP_COMMAND = "github-mcp-server"

# Toolsets the bundled github-mcp-server starts with, instead of "all".
# Gists, notifications, projects, orgs, security and Copilot toolsets have no
# matching Omni use case and only widen the risk surface.
MCP_TOOLSETS = [
    "context",
    "repos",
    "git",
    "issues",
    "labels",
    "pull_requests",
    "discussions",
    "actions",
    "users",
]

# Tools chat can call. Anything else the server offers is left out of the
# manifest and cannot be dispatched. Tools the server marks read-only run
# without approval; everything else here is a write and asks first.
# Deliberately left out: delete_file, label_write, discussion_comment_write,
# actions_run_trigger (the server marks them destructive), merge_pull_request,
# update_pull_request_branch, repository creation and forking.
MCP_READ_TOOLS = frozenset(
    {
        "get_me",
        "get_file_contents",
        "get_repository_tree",
        "get_commit",
        "list_commits",
        "list_branches",
        "list_tags",
        "get_tag",
        "list_releases",
        "get_latest_release",
        "get_release_by_tag",
        "list_repository_collaborators",
        "issue_read",
        "list_issues",
        "list_issue_types",
        "list_label",
        "get_label",
        "pull_request_read",
        "list_pull_requests",
        "list_discussions",
        "list_discussion_categories",
        "get_discussion",
        "get_discussion_comments",
        "actions_list",
        "actions_get",
        "get_job_logs",
        "search_code",
        "search_commits",
        "search_issues",
        "search_pull_requests",
        "search_repositories",
        "search_users",
    }
)
MCP_WRITE_TOOLS = frozenset(
    {
        "add_issue_comment",
        "update_issue_comment",
        "issue_write",
        "sub_issue_write",
        "create_pull_request",
        "update_pull_request",
        "pull_request_review_write",
        "add_comment_to_pending_review",
        "add_reply_to_pull_request_comment",
        "create_branch",
        "create_or_update_file",
        "push_files",
    }
)
MCP_ALLOWED_TOOLS = MCP_READ_TOOLS | MCP_WRITE_TOOLS

# Search tools take a free-text query instead of owner and repo.
MCP_SEARCH_TOOLS = frozenset(
    {
        "search_code",
        "search_commits",
        "search_issues",
        "search_pull_requests",
        "search_repositories",
    }
)
# The only REST API version every supported GHES release accepts.
GHES_API_VERSION = "2022-11-28"

DISCUSSIONS_QUERY = """
query($owner: String!, $name: String!, $cursor: String) {
  repository(owner: $owner, name: $name) {
    discussions(first: 100, after: $cursor, orderBy: {field: UPDATED_AT, direction: DESC}) {
      pageInfo {
        hasNextPage
        endCursor
      }
      nodes {
        number
        title
        body
        url
        createdAt
        updatedAt
        author { login }
        category { name }
        answerChosenAt
        labels(first: 10) { nodes { name } }
        comments(first: 100) {
          nodes {
            body
            createdAt
            author { login }
          }
        }
      }
    }
  }
}
"""
