# Omni UI/UX review

Reviewed: all 42 captured pages (each in at least one theme, about half in both), plus `web/src/app.css`, the layouts, and the shared components. Screenshot references are `area/page` under `docs/design/`. Nothing was run or edited.

Not reviewed: Organization and Directory sync (enterprise, no source in this repo), memory pages, `/setup`, project detail, agent detail. The cross-cutting recommendations in sections 4 and 5 apply directly to the enterprise pages, since they are admin pages that list people, orgs and sync status: they should be built from the same PageHeader, DataTable, StatusBadge and EmptyState.

## 1. Verdict

Omni looks like a competent shadcn app that has been built page by page. No single page is embarrassing in light mode, and a few are good (`admin/llm`, `settings/usage`, `admin/integrations-oauth`). But put any two pages side by side and they disagree about where the title goes, how wide the content is, what a list looks like and what a status looks like. The Claude app feels polished mostly because it has very few patterns and applies them everywhere. Omni has many patterns, each applied a few times.

The three biggest gaps:

1. **No page-level system.** Title position, title size, content width, and list treatment change on almost every page. The source confirms it: 8 different `h1` class strings and 6 different page max-widths across routes.
2. **The chat surface, the product's centre, is under-designed.** The home screen is a logo and a box. Thirteen of fourteen sidebar chats are called "Untitled". Chat pages are titled "Chat". Errors print raw Python dict text. The reading column is too wide and the vertical rhythm is loose.
3. **Colour is not under control.** Light mode mixes warm cream surfaces with cool blue-slate text and borders. Light has no accent colour at all while dark paints every primary button sky blue. 281 hard-coded palette classes (`text-gray-600`, `bg-blue-50`, ...) across 54 files bypass the tokens, which is why dark mode is actually broken on search and the magic-link pages.

## 2. Cohesion and consistency

### Page headers and titles

| Page | Title top | Title style | Content width | Top bar title |
|---|---|---|---|---|
| `projects/projects` | ~120 | 3xl bold | full (1088) | none |
| `skills/skills` | ~103 | 2xl bold | 848 | "Skills" (H1 says "Skill Library") |
| `agents/agents` | ~103 | 2xl bold | 848 | "Agents" |
| `settings/profile` | ~50 | 3xl bold | 768 | none |
| `settings/integrations`, `admin/user-management` | ~50 | 3xl bold | 1024 | none |
| `admin/llm` | ~92 | 3xl bold | 1120, left edge at 288 instead of 336 | tabs |
| `admin/agents` | ~39 | 2xl bold | 848 | none |
| `admin/mcp` | ~50 | 3xl bold | 768 | none |
| `admin/integration-slack` | none | no H1 at all, only a card title | 1024 | none |

Subtitles vary too: large (about `text-lg`) on Profile and Users, `text-sm` on Document conversion, Skills and Org Agents.

Skills and Agents show the page name twice (top bar and H1). Projects, three items away in the same sidebar, shows it once and in a different place.

### Navigation and naming

The same thing has five names. The nav item is "Sources", its H1 is "Sources", the section under it is "Organization Integrations", the next section is "Connectors", the detail page's back link says "Back to Integrations", the personal page is "Integrations" with "Your connections" and "Apps you can connect". Pick one noun for the thing an admin connects ("Sources") and one for a user's own account link ("Connections").

"AI Providers" in the rail opens tabs "Models / Embeddings / Web search", whose H1s are "LLM Providers", "Embedding Providers" and "Web Providers". The Sources tabs do the opposite: the H1 stays "Sources" on all three tabs, so `admin/integrations-oauth` is titled "Sources" while showing OAuth clients. Rule: the H1 names the rail section and never changes; the tab names the sub-view; the section heading under the tabs carries the detail.

`admin/mcp` and `admin/integrations-mcp-tab` are the same content at two URLs with two layouts (768 wide with a big H1, versus 1024 wide as a section). Delete one.

On the stated preference "sub-navigation is tabs at the top, not a left rail": the current shell has a left rail for top-level settings sections and top tabs inside a section. I have treated that as the intended shape. If the preference means no rail at all, the whole `settings-shell.svelte` contradicts it and should become a single tab bar; say so and the plan changes.

### Cards vs flat vs tables

Lists of things are shown six ways:

- One bordered card per row: `admin/integrations` (sources), `admin/mcp`, the "Your connections" row in `settings/integrations`. This violates the card-free rule for source lists.
- Flat icon rows in two columns with no visible action: `admin/embeddings`, `admin/web-search`, lower half of `settings/integrations`.
- Card grid: `admin/llm` providers, `admin/email`.
- Stacked wide cards with a toggle: `admin/authentication`, `admin/document-conversion`.
- A real table inside a card: `admin/user-management`, `admin/integrations-oauth`, `settings/usage`. These three tables have three different header styles (bold black and tall on Users, muted medium on OAuth, muted with right-aligned numbers on Usage).
- Dashed-border empty boxes: Projects, Skills, Agents.

`settings/integrations` uses three of these on one page.

### Buttons

- Label casing is mixed: "New project", "Create project" versus "New Skill", "New Agent", "Add User", "New Org Agent", "Add MCP server", "Connect provider", "Save Configuration", "Save interval", "Delete Permanently", "Change Password". Use sentence case everywhere.
- The plus icon gap differs: wide on Projects/Skills/Agents, tight on Add User and Connect provider.
- `admin/integrations` has a solid primary "Sync" split button on every row, so the page has ten primary buttons and no primary action. "Settings" beside it is bare text with no button affordance.
- The dialog button names do not match their triggers: "Add User" opens "Create New User" with "Create User"; "New Skill" opens "Create Skill" with "Create".
- An orphan "+" sits mid-row at x=800 on `settings/integrations` (Google Workspace) with no label and nothing to align to.

### Forms

- Save behaviour is inconsistent. Profile has a "Save timezone" button for one field while the three fields below it save on change. Source detail pages have "Save Configuration" and "Save interval" as two separate footers, both permanently visible and disabled.
- `admin/user-management-invite-dialog` uses a native `<select>` (also in `mcp/+page.svelte`); everything else uses the styled Select.
- Help text sits below the field in three sizes (`text-xs` on Confluence filters, `text-sm` on Slack tokens, `text-base`-looking on the Microsoft dialog).
- `misc/change-password` inputs have no placeholders and the page is a lone card floating in the chat shell; login inputs have placeholders.
- Dialog widths: New project 512, Create User 512, Create Skill about 896 and full height. No size scale.

### Empty, loading, error, destructive

- Empty states: dashed box with icon on Projects/Skills/Agents; unboxed icon on `search/search-empty`; nothing at all on Embeddings (no provider connected, and the page does not say so). `admin/agents` empty state has no button while `agents/agents` has one.
- Loading: the `Skeleton` component exists and is used in one file. Search shows the text "Searching...". No page has a skeleton.
- Errors appear five ways: pink filled banner (`admin/integration-github`), red-outlined banner with action (`admin/llm`), inline red text with a code chip (`admin/document-conversion`), red text plus red pill plus red link in one row (`admin/integrations`, Google Ads/GitHub), bordered card with raw text (`chat/chat-5`).
- Destructive: "Delete Permanently" is a solid red button always on screen at the bottom of every source page. 27 Svelte files call the browser's native `confirm()`; 12 use AlertDialog.

### Status and badges

- "Enabled" is a green pill on every healthy source row in light and bare green text in dark. Healthy is the default; showing it nine times is noise. "Active" is a green pill on every user row for the same reason.
- `admin/mcp` shows "salesforce", "Unavailable", "OAuth" and "Read-only" as four identical bold outline pills. One is a slug, one is a health state, two are properties. Then "Inactive" appears below in orange text.
- "Configured" (OAuth), "Admin" (Profile), "Current" (web search), "Can't connect" (LLM) are each styled differently.

### Light vs dark

- Light primary is near-black ink; dark primary is sky blue (`oklch(0.688 0.118 242)`). So the product has no accent in light and a strong one in dark. They read as two different brands.
- White text on that dark-mode blue is about 2.8:1 by my estimate. It fails AA on every primary button in dark (`projects/projects-dark`, `admin/user-management-dark`).
- `admin/llm`: "View 4 models" is plain black text in light and a blue link in dark.
- `app.css` carries three theme blocks: `:root`, a legacy navy `.dark`, and the real `:root[data-theme='dark']`. The legacy block is a trap.

### Admin vs user pages

User pages (Projects, Skills) use the app sidebar, a top bar and narrower content. Admin pages use a different, floating-card sidebar with a "Back" link, no top bar and wider content. The sidebar changing shape and style when you click Settings is jarring. The settings rail should be the same flush sidebar treatment as the app.

### Copy

Mostly plain, which is good. Problems: "Enterprise Search Platform" on `misc/pending` and `misc/suspended` (stale positioning, and these pages show the word "Omni" as text rather than the logo); the Skills search placeholder leaks query syntax ("or library:<id>"); "1 documents"; "Request Magic Link" title case; "Appearance / Current theme: Light" restates the selected segment.

## 3. Per-area critique

### Auth (`auth/*`, `misc/pending`, `misc/suspended`, `misc/change-password`)

Works: login and signup are clean and compact.

Rough: the logo sits 8px above the card with no breathing room. The magic-link pages are a different design entirely: bright blue button, blue links, `bg-gray-50` slab, extra-bold heading, and 300px of empty space above the content. In dark they render a white slab on a dark page. Pending/suspended drop the logo for a text wordmark.

Fix: one `AuthShell` (logo, `max-w-sm` card, title `text-xl font-semibold`, one primary button, footer link). Rebuild all six pages on it. Move change-password into Profile as a dialog.

### Chat (`chat/*`)

Works: the "Worked for 39s" disclosure, right-aligned user bubble, inline widgets (`chat/chat-2`) and the composer shape are the right ideas.

Rough:
- Home is empty: logo, box. No greeting, no suggestions, no recent work. The composer sits at one-third height with dead space below.
- Sidebar: "Untitled" thirteen times. Title generation is either failing or not running for these chats; whatever the cause, the fallback should be the first user message truncated. No date grouping, no hover actions visible, and "New Chat" (the primary action) is the third item under Skills and Projects.
- Header reads "Chat" for untitled chats. The model name floats as a centred pill above the first message, which looks like a date separator.
- The reading column is `max-w-4xl` (896px), roughly 110 characters per line. Turn spacing is about 90px, so two short exchanges fill the screen.
- `chat/chat-5`, `chat/chat-6`: errors show `{'error': {'code': 402, 'message': ...` truncated with an ellipsis, in red on a card, with copy/thumbs up/thumbs down/share under it. Nobody rates an error.
- Inline code renders with literal backticks (`chat/chat-4`).
- The scroll-to-bottom button sits on top of text; content is hard-cut at the composer edge with no fade.
- The follow-up composer loses the model picker and mode switch that the home composer has.

Fix: reading column `max-w-3xl`; turn gap `space-y-8`; prose `text-base leading-7`; header title falls back to first message; move the model name into the message footer ("Answered by deepseek-v4-pro", `text-xs text-muted-foreground`) or the composer; a 24px gradient mask (`h-6 bg-gradient-to-t from-background`) above the composer; error component with a plain sentence ("The provider rejected the request: out of credits"), a "Retry" button, an admin-only "Open AI Providers" link and a "Details" disclosure for the raw text; hide feedback actions on errors; `prose-code:before:content-none prose-code:after:content-none` plus a `bg-muted rounded px-1` code chip. Home: time-aware greeting in `text-3xl font-semibold`, composer at vertical centre, four suggestion chips built from connected sources.

### Search (`search/*`)

Works: source icons, breadcrumb URL, highlighted terms and the source filter are a familiar and effective layout in light.

Rough: it is a Google clone inside a product that otherwise looks nothing like Google: `text-xl text-blue-700` titles, full-pill search bar unlike any other input, hard-coded greys. Dark mode is broken (section 6). Empty state is unboxed, unlike the other three.

Fix: move every colour to tokens; titles `text-base font-medium text-foreground` with hover underline; snippet `text-sm text-muted-foreground`, highlights `text-foreground font-medium`; use the standard Input at `h-11`; filters as a row of toggle chips above results rather than a right column that leaves a 300px gutter.

### Projects (`projects/*`)

Works: the best empty-state copy in the app ("Give your work a home"). The dialog is well proportioned.

Rough: title position and width match no other page. Tabs with a count ("Active 0") use a different style from Skills ("My Skills (0)").

Fix: adopt PageHeader and PageContainer; one Tabs style with the count as a muted number, no parentheses.

### Skills (`skills/*`)

Rough: duplicated title; a labelled "Filter skills" field (no other search field has a label); the create dialog is a near-full-screen modal with a 500px empty textarea; "Public" switch has no explanation of who sees it.

Fix: make skill creation a page (`/skills/new`) or a `max-w-2xl` dialog with a `min-h-48` auto-growing textarea; helper text under the Public switch.

### Agents (`agents/agents`, `admin/agents`)

Slated for removal, so do not invest. If they survive, they get PageHeader and EmptyState for free.

### Personal settings (`settings/*`)

Works: `settings/usage` is the most finished page in the product: clear stat tiles, sensible table, right-aligned numerals.

Rough: Profile is 768 wide, the other two are 1024. Profile mixes a stacked field with its own save button and three row-style settings. Usage's 30-day chart has no y-axis or hover target visible and the bars are ink in light, blue in dark. Integrations mixes a card row, a flat row with an orphan "+", and a flat two-column grid; the toggle on the Google Drive row has no label.

Fix: Profile becomes one SettingsSection of SettingRows that all save on change with a toast. Integrations becomes three flat list sections using the same ListRow, each row ending in a labelled control ("Connect" outline button, or a labelled switch).

### Admin pages (`admin/*`)

`admin/user-management`: rows are 73px tall because dates wrap to two lines ("May 3, / 2026"); the last column is empty; there is no name or avatar; the header row is heavy. Fix: DataTable with `whitespace-nowrap` dates, `h-12` rows, a trailing actions menu, role as plain text, status shown only when not active.

`admin/integrations`: carded rows, ten primary Sync buttons, green Enabled on everything, three red elements on failing rows, a test-data name overflowing ("Notion Test OMNI_NOTION_SYNC_TEST_..."). Fix: a flat `divide-y` list. Row: 20px icon, name (truncate), then meta line "Synced 10:40 AM · 17 tasks". Trailing: ghost icon button for sync with tooltip, and a chevron; the whole row links to the detail page. Status appears only for exceptions: a "Sync failed" danger badge with the error in a tooltip, or a neutral "Paused" badge. Use relative times ("12 min ago").

Source detail (`admin/integration-*`): no page title, and each section is a card with a grey footer bar holding a disabled button. Fix: PageHeader with the source icon, name, StatusBadge and the Enabled switch in the actions slot; flat SettingsSections; one sticky save bar that appears only when the form is dirty; "Delete source" as an outline destructive button inside a "Danger zone" section, opening a ConfirmDialog that requires typing the source name.

`admin/llm`: good. Align its left edge and width with the rest, and make the banner the shared InlineAlert.

`admin/embeddings`, `admin/web-search`: provider rows have no hover state or action, so they do not look clickable. "Embedding" under every embedding provider is redundant. Fix: ListRow with a trailing "Connect" button, and a "Current" neutral badge on the active one.

`admin/mcp`: see badges above. Fix: name, then meta line "OAuth · Read-only · not yet discovered", one StatusBadge for health.

`admin/authentication`, `admin/email`, `admin/document-conversion`: fine individually, three different list treatments. All become SettingsSection with SettingRows. Drop the purple icon tile on document conversion; it is the only purple in the app.

### Dialogs

`admin/integrations-add-source-dialog`: a 512px modal holding a permissions reference, a redirect URI, admin-consent instructions and a five-field form, cut off at the viewport. Text is 12px and dense. This is a page's worth of content. Fix: make connector setup a full page or a right-side Sheet (`sm:max-w-xl`) with numbered steps ("1. Register the app", "2. Paste credentials"), the CopyField component for the redirect URI, and a sticky footer.

Standardise dialog sizes: `sm:max-w-md` for confirms, `sm:max-w-lg` for short forms, `sm:max-w-2xl` for long forms. Footer is always Cancel (outline) then the primary, with the primary named after the trigger.

## 4. Foundations: concrete proposals

### Colour

Light neutrals: commit to warm. Keep `--background: oklch(0.985 0.004 85)` and move everything else onto the same hue instead of slate 255:

- `--foreground: oklch(0.21 0.006 70)`
- `--muted-foreground: oklch(0.50 0.008 75)`
- `--border`, `--input: oklch(0.92 0.006 85)`
- `--muted`, `--accent`, `--secondary: oklch(0.96 0.005 85)`
- `--sidebar: oklch(0.97 0.005 85)` so the sidebar is a shade darker than the content, as in Claude, rather than separated only by a line
- `--card: oklch(1 0 0)` used sparingly

The user message bubble then becomes warm grey (`bg-muted`) instead of pale blue.

Accent: one hue (242, the one dark mode already uses) in both themes, reserved for links, focus rings, selected states and the send button. Add `--link`: `oklch(0.50 0.13 245)` in light, `oklch(0.72 0.11 242)` in dark. Primary buttons: ink in light as now. In dark, either drop primary to `oklch(0.56 0.13 245)` so white text passes 4.5:1, or keep the current blue and set `--primary-foreground: #1c2128`. I would take the first.

Status tokens: keep `success`, `warning`, `destructive` and add `--info`. Use them only through StatusBadge and InlineAlert. Delete the legacy `.dark` block. Add a lint rule (or a CI grep) that fails on `(text|bg|border)-(gray|slate|blue|green|red|yellow|amber)-\d+` in `.svelte` files.

Charts: `--chart-1` is orange in light and blue in dark, so the same chart changes meaning between themes (`chat/chat-2`). Use the same hue order in both.

### Type scale

Inter stays. Use only these, and remove the 90 arbitrary-px classes (`text-[12.5px]`, `text-[13px]`, `text-[10px]`, `py-[9px]`, `rounded-[10px]`, ...), which also break the no-hard-coded-px rule:

| Role | Classes |
|---|---|
| Page title | `text-2xl font-semibold tracking-tight` |
| Page description | `text-sm text-muted-foreground` |
| Section title | `text-base font-semibold` |
| Row title, labels, buttons | `text-sm font-medium` |
| Body | `text-sm` |
| Meta, table headers, badges | `text-xs text-muted-foreground` (headers `font-medium`) |
| Chat prose | `text-base leading-7` |
| Hero (home greeting only) | `text-3xl font-semibold tracking-tight` |

Bold (`font-bold`) goes away; semibold is the heaviest weight. Add `tabular-nums` to tables and stat tiles.

### Spacing and layout

- PageContainer: `mx-auto w-full px-6 py-8`, with two widths only: `max-w-3xl` for forms and reading, `max-w-5xl` for lists and tables.
- Header to content `mt-6`; between sections `space-y-10`; inside a section `space-y-4`; list rows `py-3`; table rows `h-12`.
- Sub-nav tabs sit directly under the PageHeader inside the container, not as a detached strip at the top of the viewport as on `admin/integrations` and `admin/llm`.

### Radius, borders, elevation

- Radius: controls `rounded-md`, cards and dialogs `rounded-xl`, composer `rounded-2xl`, badges `rounded-md` (not full pills, so they stop looking like buttons). Remove `rounded-[10px]` and `rounded-[2px]`.
- Flat by default. Remove `shadow-xs` from buttons and inputs. Shadows only on things that float: popovers and menus `shadow-md`, dialogs `shadow-lg`, composer `shadow-sm`. In dark, floating surfaces use `--popover` plus a border, since shadows do not read.
- Sections are separated by space and a heading, not by a card. Cards are for self-contained objects (a provider in a grid, a stat tile).

### Sidebar

- One sidebar treatment for app and settings: flush, `--sidebar` background, same width. Settings swaps the contents and shows "Settings" with a back arrow at the top.
- Order: New chat (with `Cmd/Ctrl+Shift+O` hint), Search (`Cmd/Ctrl+K`), then Projects, Skills, then Starred, then Recents grouped "Today / Yesterday / Previous 7 days".
- Chat rows: `h-8 text-sm`, truncate with a fade, trailing "..." menu on hover, active row `bg-sidebar-accent font-medium`.
- Move the theme toggle out of the top-right corner of every page and into the user menu.

### Interaction and motion

- Hover: every clickable row gets `hover:bg-muted/60 transition-colors duration-150`. Focus: `focus-visible:ring-2 ring-ring ring-offset-2 ring-offset-background`, replacing `ring-[3px]`.
- Motion: 150ms ease-out for hover and colour; dialogs and popovers fade plus `scale-95` to `scale-100` over 150ms; sidebar collapse 200ms. Streaming text fades in per block. Respect `prefers-reduced-motion`.
- Feedback: every auto-saved setting fires one toast style ("Saved"), and the copy button swaps to a check for 1.5s.
- Keyboard: I found no global shortcut handling in the Svelte sources. Add `Cmd/Ctrl+K` command palette (the `command` primitive is already installed) for chats, projects, skills and settings pages; `Cmd/Ctrl+Shift+O` new chat; `/` focuses the composer; `Esc` stops generation.
- Skeletons: three shapes built from the existing Skeleton: `ListSkeleton` (rows), `TableSkeleton`, `ProseSkeleton` (chat). Use them on every `+page` that awaits data.
- Empty states: no illustration needed. A 40px icon in a `size-12 rounded-xl bg-muted` tile, title `text-base font-semibold`, one line of `text-sm text-muted-foreground`, one button. No dashed border.

### Components to build (`web/src/lib/components/app/`)

| Component | Props | Replaces |
|---|---|---|
| `PageContainer` | `width: 'narrow' \| 'wide'` | six ad hoc max-widths |
| `PageHeader` | `title`, `description`, `icon?`, `backHref?`, `actions` snippet, `tabs` snippet | eight h1 variants, detached tab strips |
| `SettingsSection` | `title`, `description`, `footer?` | Card + CardHeader + grey footer bars |
| `SettingRow` | `label`, `description`, control snippet | Profile rows, auth/doc-conversion toggles |
| `ListRow` | `icon`, `title`, `meta`, `status?`, `href?`, actions snippet | source cards, provider rows, MCP rows |
| `DataTable` | columns, rows, row actions, empty, loading | three table styles |
| `StatusBadge` | `tone: 'neutral' \| 'info' \| 'warning' \| 'danger'`, `icon?`, label | green pills, orange text, bold outline pills. No dots; tone is carried by a tinted background plus a small icon, and the healthy state renders nothing |
| `InlineAlert` | `tone`, `title`, `description`, `action?`, `details?` | five error styles |
| `EmptyState` | `icon`, `title`, `description`, action snippet | dashed boxes, unboxed search state |
| `ConfirmDialog` | `title`, `description`, `confirmLabel`, `destructive`, `typeToConfirm?` | 27 native `confirm()` call sites |
| `CopyField` | `value`, `label?` | two redirect-URI layouts |
| `AuthShell` | `title`, `description` | six auth/misc layouts |

## 5. Prioritised recommendations

### P0: quick wins, largest change in perceived quality

| # | Change | Pages | Effort | Impact |
|---|---|---|---|---|
| 1 | Fix the visible bugs in section 6 (dark search, magic-link pages, backticks, widget overlap, dark button contrast) | search, auth, chat, all dark | S | High: removes the "unfinished" signals |
| 2 | Chat titles: fall back to the first message in sidebar and header; never show "Untitled" or "Chat" | chat, sidebar | S | High: visible on every screen |
| 3 | Chat rhythm: `max-w-3xl` column, tighter turn gap, fade above composer, model name out of the centre pill | chat | S | High |
| 4 | Friendly error component in chat with Retry and a details disclosure; hide feedback on errors | chat | S | High |
| 5 | Token pass: warm neutrals, one accent, delete legacy `.dark`, same chart hues in both themes | all | S | High |
| 6 | Build PageHeader and PageContainer and apply to every page | all non-chat | M | Very high: this alone fixes most of the "every page is different" feeling |
| 7 | Sentence-case all buttons and titles; settle the Sources/Connections vocabulary; fix stale "Enterprise Search Platform" | all | S | Medium |

### P1

| # | Change | Pages | Effort | Impact |
|---|---|---|---|---|
| 8 | ListRow + StatusBadge; rebuild sources list card-free with exception-only status | admin/integrations, mcp, embeddings, web-search, settings/integrations | M | High |
| 9 | DataTable; rebuild Users, OAuth clients, Usage | admin, settings, enterprise people/org lists | M | High |
| 10 | SettingsSection + SettingRow; rebuild Profile, Authentication, Email, Document conversion, source detail (single dirty-state save bar) | settings, admin | L | High |
| 11 | Sidebar: one treatment for app and settings, reorder, date groups, hover menu | all | M | High |
| 12 | Home: greeting, centred composer, suggestion chips | home | S | Medium |
| 13 | AuthShell for login, signup, magic link, pending, suspended; change-password into Profile | auth, misc | S | Medium |
| 14 | ConfirmDialog replaces all native `confirm()`; delete moves to a danger zone | admin | M | Medium |
| 15 | Replace hard-coded palette classes (281 uses, 54 files) and arbitrary px (90 uses); add the CI grep | all | M | Medium now, prevents regressions |

### P2

| # | Change | Pages | Effort | Impact |
|---|---|---|---|---|
| 16 | Command palette and shortcuts | all | M | Medium, strong "polish" signal |
| 17 | Skeletons everywhere data loads; EmptyState everywhere | all | M | Medium |
| 18 | Connector setup as a page or Sheet with steps instead of a cramped modal | admin | L | Medium |
| 19 | Search restyle to tokens and chip filters | search | M | Medium |
| 20 | Motion pass and auto-save toasts | all | S | Low to medium |
| 21 | Split `chat/[chatId]/+page.svelte` (3,410 lines) and `integrations/+page.svelte` (870) into components so the above stays maintainable | chat, admin | L | Indirect |

### Suggested PR sequence

1. `fix(web)`: the section 6 bugs. No design decisions needed.
2. `refactor(web)`: tokens (item 5) plus the type-scale and radius decisions written into a short `web/DESIGN.md`.
3. `feat(web)`: PageContainer, PageHeader, EmptyState, StatusBadge, InlineAlert; adopt on Projects, Skills, Users and LLM as the reference pages.
4. `feat(web)`: chat polish (items 2, 3, 4, 12).
5. `refactor(web)`: ListRow; sources, MCP, embeddings, web search, personal integrations.
6. `refactor(web)`: DataTable; Users, OAuth, Usage. The enterprise Organization and Directory sync pages should be rebuilt on this PR's components straight after.
7. `refactor(web)`: SettingsSection/SettingRow; Profile, auth, email, document conversion, source detail; ConfirmDialog.
8. `feat(web)`: sidebar unification and command palette.
9. `refactor(web)`: AuthShell pages; palette-class and px cleanup with the CI check.
10. `feat(web)`: skeletons, motion, connector setup flow.

A foundations pass is warranted. PRs 2 and 3 are that pass; they are small, and every later PR gets shorter because of them.

## 6. Visible bugs and broken layouts

1. **Dark search results are unreadable** (`search/search-results-dark`). Highlighted terms are dark-on-dark and effectively invisible, snippets and filter labels are very low contrast, titles are saturated `blue-700`, the GitHub icon is black on dark. Cause: hard-coded `text-gray-*` / `text-blue-700` in `search-result-item.svelte` and `search/+page.svelte`.
2. **Dark search bar shows a box inside a pill** (`search/search-results-dark`): the input has its own lighter background inside the rounded container. Same on the Projects search field (`projects/projects-dark`).
3. **Magic-link pages ignore dark mode** (`auth/magic-link-sent-dark`): a white slab on a dark page. Cause: `bg-gray-50`, `bg-green-100`, `bg-blue-50`. Both magic-link pages also have a large empty block above the content and overflow the viewport (980px tall on a 900px screen).
4. **Widget content draws over the composer** (`chat/chat-2-light`, `chat/chat-2-dark`): the chart legend "Opened / Resolved" appears inside the follow-up input. Likely a stacking-order issue between the widget and the sticky composer; I did not confirm the cause.
5. **Scroll-to-bottom button overlaps content** (`chat/chat-4-light`: it covers "create-field schema"; `chat/chat-2`: it sits on a bar).
6. **Inline code shows literal backticks** (`chat/chat-4`). The typography plugin's `code::before/after` content is not disabled.
7. **Raw error payloads in chat** (`chat/chat-5`, `chat/chat-6`), truncated mid-JSON, with feedback buttons underneath.
8. **Dark primary buttons fail contrast**: white on `oklch(0.688 0.118 242)`, roughly 2.8:1.
9. **Users table** (`admin/user-management`): Created and Last active wrap to two lines; "Last active" header wraps; an empty trailing column takes a fifth of the width.
10. **"1 documents"** on `settings/integrations`.
11. **"View N models" link colour** differs by theme on `admin/llm` (plain in light, blue in dark).
12. **"Enabled" badge** is a pill in light and bare text in dark on `admin/integrations`.
13. **Native select** in the Create User dialog (`admin/user-management-invite-dialog`) does not match other fields.
14. **Chat titles**: 13 of 14 recent chats are "Untitled" and their header reads "Chat". Worth checking whether title generation is failing on this instance rather than merely slow.
15. **Admin nav gaps**: Embeddings, Web search, MCP, Document conversion and Org Agents are reachable only through tabs or direct URL, and `/admin/settings/mcp` duplicates the MCP tab with a different layout.
16. **Long source names overflow their slot** (`admin/integrations`, "Notion Test OMNI_NOTION_SYNC_TEST_20260518T092916Z") with no truncation.
