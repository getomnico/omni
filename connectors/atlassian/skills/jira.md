# Jira Skill

Jira writes run through Atlassian's Rovo MCP server as the user who asked. Omni's index is synced with an API token, so use Omni search to find issues and context, and use the Rovo tools to change things.

## Before Any Write
Every Rovo tool takes a `cloudId`: the hostname of the user's Atlassian site, ending in `.atlassian.net`. You don't know it in advance, so never guess it or use a placeholder. Run an Omni search on this source first and copy the hostname from a result's URL. If results come from more than one site and it isn't clear which one the user means, ask.

Never guess project keys, issue types, statuses, transition IDs or account IDs. Look them up:
- `listJiraProjects` for the project key.
- `listJiraProjectIssueTypesMetadata` and `getJiraIssueTypeMetaWithFields` for issue types and required fields.
- `lookupJiraAccountId` or `listJiraIssueAssignableUsers` for people.

Show the user what you're about to create or change and get a yes before the write, unless they already gave the exact details.

## Filing A Bug
1. Search Omni and `searchJiraIssuesUsingJql` for an existing issue first. If one matches, offer to comment on it instead of filing a duplicate.
2. Find the project and check that it has a Bug issue type. Load the required fields for that type.
3. Write a short summary line. In the description, give the steps to reproduce, what was expected, what happened, and any links or error text from the conversation.
4. Call `createJiraIssue`, then give the user the new issue key and link.

## Updating An Issue's Status
Statuses change through transitions, not by editing the status field. Call `transitionJiraIssue` with `targetStatus` set to the status the user asked for. If that fails, call `listJiraIssueTransitions` and tell the user which statuses are reachable from where the issue is now. Some transitions need fields such as a resolution; the transition list says which.

Use `editJiraIssue` for other fields, such as assignee, priority, labels or summary.

## Summarizing And Commenting
Read the issue with `getJiraIssue`, its comments with `listJiraIssueComments` and, if the history matters, its changes with `listJiraIssueChangelogs` before you summarize. When the user wants the summary posted, call `addOrEditJiraIssueComment`. Keep the comment to what the user asked for, and say it was written with Omni if the user wants that noted.

## Formatting
If you're unsure how Jira expects rich text, call `getContentFormatGuide`. Prefer plain Markdown-style text when it's accepted.
