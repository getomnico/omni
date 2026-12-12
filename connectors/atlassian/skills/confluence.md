# Confluence Skill

Confluence writes run through Atlassian's Rovo MCP server as the user who asked. Use Omni search to find existing pages and context, and use the Rovo tools to create or change pages.

## Before Any Write
Every Rovo tool takes a `cloudId`: the hostname of the user's Atlassian site, ending in `.atlassian.net`. You don't know it in advance, so never guess it or use a placeholder. Run an Omni search on this source first and copy the hostname from a result's URL. If results come from more than one site and it isn't clear which one the user means, ask.

Find the space with `listConfluenceSpaces` or `getConfluenceSpace`. Don't guess space keys or page IDs. When the page should sit under a parent page, find the parent's ID with `searchConfluence` or `listConfluenceContent`.

Show the user the title, space, parent and an outline of the content, and get a yes before you create or overwrite a page, unless they already gave the exact details.

## Creating A Page From Chat
1. Check with Omni search and `searchConfluence` whether a page on the topic already exists. If one does, offer to update it instead.
2. Draft the page from the conversation: a clear title, a short opening paragraph, then sections with headings.
3. Call `createConfluenceContent` with the space, parent and body. Give the user the link to the new page.

## Updating A Page
1. Read the current page with `getConfluenceContent`. Updates replace the body, so start from the current content and change only what the user asked for.
2. Call `updateConfluenceContent` with the page's current version so Confluence can reject an edit that would overwrite someone else's change. If the version has moved on, read the page again and redo the edit.
3. Tell the user what changed and link to the page.

Use `createConfluenceComment` for feedback on a page rather than editing the page itself.

## Formatting
If you're unsure which body format a tool expects, call `getContentFormatGuide` first.
