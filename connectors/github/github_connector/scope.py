"""Keep MCP tool calls inside the repositories a source is configured for.

Sync indexes only the source's ``repos``, ``orgs`` and ``users``. The MCP tools
run on the caller's own token, which can reach far more, so each call is
checked against the same lists before it is dispatched.
"""

import re

from .config import MCP_SEARCH_TOOLS
from .models import GitHubSourceConfig

_QUALIFIER = re.compile(r'(?:^|\s)(repo|org|user):"?([^\s"]+)"?', re.IGNORECASE)


class SourceScope:
    def __init__(self, config: GitHubSourceConfig) -> None:
        self._repos = {repo.lower() for repo in config.repos}
        self._owners = {owner.lower() for owner in (*config.orgs, *config.users)}
        self._repo_owners = {repo.split("/", 1)[0] for repo in self._repos}
        self._restricted = bool(self._repos or self._owners)

    def _describe(self) -> str:
        entries = sorted(self._repos | self._owners)
        return ", ".join(entries)

    def _check_repo(self, owner: str, repo: str) -> None:
        if owner.lower() in self._owners:
            return
        if f"{owner}/{repo}".lower() in self._repos:
            return
        raise ValueError(
            f"{owner}/{repo} is outside this source's scope. "
            f"Only {self._describe()} can be used."
        )

    def _check_owner(self, owner: str) -> None:
        if owner.lower() in self._owners:
            return
        if owner.lower() in self._repo_owners:
            raise ValueError(
                f"Name a repository under {owner}. This source covers only "
                f"{self._describe()}."
            )
        raise ValueError(
            f"{owner} is outside this source's scope. "
            f"Only {self._describe()} can be used."
        )

    def _check_search(self, action: str, params: dict[str, object]) -> None:
        owner = params.get("owner")
        repo = params.get("repo")
        if isinstance(owner, str) and owner:
            if isinstance(repo, str) and repo:
                self._check_repo(owner, repo)
            else:
                self._check_owner(owner)
            return
        query = params.get("query")
        qualifiers = _QUALIFIER.findall(query) if isinstance(query, str) else []
        if not qualifiers:
            raise ValueError(
                f"{action} searches all of GitHub. Add repo:owner/name, org:name "
                f"or user:name to the query. Only {self._describe()} can be used."
            )
        for kind, value in qualifiers:
            if kind.lower() == "repo" and "/" in value:
                self._check_repo(*value.split("/", 1))
            else:
                self._check_owner(value)

    def check(self, action: str, params: dict[str, object]) -> None:
        if not self._restricted:
            return
        if action in MCP_SEARCH_TOOLS:
            self._check_search(action, params)
            return
        owner = params.get("owner")
        if not isinstance(owner, str) or not owner:
            return
        repo = params.get("repo")
        if isinstance(repo, str) and repo:
            self._check_repo(owner, repo)
        else:
            self._check_owner(owner)
