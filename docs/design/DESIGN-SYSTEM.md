# Omni design system

Version 2, 2026-12-15. Grounded in the UI review and reconciled with the approved mockups in the approved mockups (kept on the unmerged `design-mockups` branch while the pages are built, then deleted). This is the reference for the implementation pass in `web/`.

Scope: this evolves the current product. The app shell, the sidebar, Inter, the shadcn-svelte base, the warm light background and the GitHub-dimmed dark palette all stay. What changes is that there is one way to do each thing, and every value comes from a token.

Rule words: "must" and "never" are enforced by lint or review. "Default" means do it unless a spec below says otherwise.

Status words: a spec marked **specified, not mocked** has no mockup and is built only from the components and tokens defined here. Section 7 records the decisions taken after the mockup review, including the few places where this document deliberately differs from the mockups' CSS; there, this document wins. Section 8 lists what changed since version 1.

---

## 1. Principles

1. **Few patterns, used everywhere.** A list is a ListRow list or a DataTable. A page starts with a PageHeader inside a PageContainer. A status is a StatusBadge. If a page needs something that is not in section 4, the component is added to the system first, then used. In practice: no page-local `h1` classes, no page-local max-widths, no one-off badges.

2. **Quiet by default, loud by exception.** The healthy state shows nothing. A source that syncs fine has no badge; a user who is active has no badge. Colour appears only for something the user must notice or act on. In practice: at most one primary button per view, status badges only for exceptions, no status dots of any colour.

3. **Flat surfaces, separated by space.** Sections are a heading and whitespace, not a card. Lists are rows with dividers, not a card per row. Cards are for self-contained objects in a grid (a provider tile, a stat tile) and for floating layers. Shadows are only for things that float.

4. **Chat is the product; settings are plumbing.** The chat column gets the most generous type (`text-base leading-7`), the calmest chrome and the most care. Admin pages are dense, plain and predictable (`text-sm`, 48px rows). Neither borrows the other's density.

5. **Tokens only.** Components use semantic tokens (`bg-muted`, `text-muted-foreground`) and the Tailwind scale (`p-4`, `text-sm`, `rounded-md`). Never a palette class (`text-gray-600`), never an arbitrary value (`text-[13px]`, `rounded-[10px]`), never a `dark:` override in a feature component. If the two themes need different values, that is a token.

6. **Say what happened, in plain words.** Sentence case. One noun per concept (section 5.1). Errors state what failed and what to do next; the raw payload goes behind "Details". Buttons are named after what they do and match the dialog they open.

7. **Every state is designed.** Each data view ships with loading (skeleton), empty (EmptyState), error (InlineAlert) and no-permission states. A page with only the happy path is not done.

---

## 2. Foundations

### 2.1 Colour

Token names stay shadcn-compatible so `web/src/lib/components/ui/*` keeps working. New tokens are marked **new**. Values are hex so they can be checked; contrast figures are WCAG ratios computed for these exact pairs.

#### Roles

| Role                | Token                                                                     | Tailwind                             | Use                                                                                                                                         |
| ------------------- | ------------------------------------------------------------------------- | ------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------- |
| Background          | `--background`                                                            | `bg-background`                      | Page canvas, chat column                                                                                                                    |
| Sidebar             | `--sidebar`                                                               | `bg-sidebar`                         | App and settings sidebar. One step darker than the canvas in both themes                                                                    |
| Surface             | `--card`                                                                  | `bg-card`                            | Cards in grids, stat tiles, composer, table container                                                                                       |
| Raised              | `--popover`                                                               | `bg-popover`                         | Menus, popovers, tooltips (inverted, see 4.13), dialogs, sheets, toasts                                                                     |
| Subtle fill         | `--muted`                                                                 | `bg-muted`                           | User message bubble, inline code, citation chips, read-only inputs, tool output, the EmptyState icon tile, row hover at 50% (`bg-muted/50`) |
| Hover fill          | `--accent`                                                                | `bg-accent`                          | Ghost and outline button hover, selected rows, selected Chip and segmented item, Avatar and unit tile fill, skeletons, neutral StatusBadge  |
| Border              | `--border`                                                                | `border-border`                      | Dividers, card and table outlines                                                                                                           |
| Control border      | `--input`                                                                 | `border-input`                       | Inputs, selects, outline buttons, switch track (off)                                                                                        |
| Text primary        | `--foreground`                                                            | `text-foreground`                    | Titles, body, row titles                                                                                                                    |
| Text secondary      | `--muted-foreground`                                                      | `text-muted-foreground`              | Descriptions, meta lines, table headers, inactive tabs, decorative icons                                                                    |
| Text muted          | `--faint-foreground` **new**                                              | `text-faint-foreground`              | Placeholders, timestamps, disabled text, keyboard hints. Never for anything the user must read to proceed                                   |
| Primary             | `--primary` / `--primary-foreground`                                      | `bg-primary`                         | The one primary button per view                                                                                                             |
| Accent              | `--link` **new**                                                          | `text-link`                          | Links, citations, selected-tab underline. The send button uses `--primary`, not this                                                        |
| Focus               | `--ring`                                                                  | `ring-ring`                          | Focus rings only                                                                                                                            |
| Destructive (solid) | `--destructive` / `--destructive-foreground`                              | `bg-destructive`                     | Confirm button inside a destructive ConfirmDialog only                                                                                      |
| Status tones        | `--info`, `--warning`, `--danger` **new**, `--success` plus `-foreground` | `bg-warning text-warning-foreground` | Tinted background plus text. Used only by StatusBadge, InlineAlert and Toast icons                                                          |

#### Light theme (`:root`)

Warm neutrals on one hue. This replaces the current mix of cream surfaces with slate-blue text and borders.

```css
:root {
  --radius: 0.625rem;

  --background: #faf9f7;
  --foreground: #1f1e1c; /* 15.8:1 on background */
  --sidebar: #f4f3f0;
  --card: #ffffff;
  --card-foreground: #1f1e1c;
  --popover: #ffffff;
  --popover-foreground: #1f1e1c;

  --muted: #f1efeb;
  --muted-foreground: #57544e; /* 7.2:1 */
  --faint-foreground: #6e6a62; /* 4.7:1 on --muted, higher on background */
  --accent: #ebe9e4;
  --accent-foreground: #1f1e1c;
  --secondary: #f1efeb;
  --secondary-foreground: #1f1e1c;

  --border: #e5e2dc;
  --input: #d6d2ca;
  --ring: #2f7de0;

  --primary: #1f1e1c; /* ink */
  --primary-foreground: #faf9f7;
  --link: #0b63ce; /* 5.4:1 */

  --destructive: #c93c37; /* white text 5.0:1 */
  --destructive-foreground: #ffffff;

  --info: #e8f1fd;
  --info-foreground: #0b56b3; /* 6.2:1 */
  --warning: #fbf1dc;
  --warning-foreground: #7a5000; /* 6.3:1 */
  --danger: #fdecea;
  --danger-foreground: #b3261e; /* 5.7:1 */
  --success: #e6f4e8;
  --success-foreground: #1f6f37; /* 5.5:1 */

  --chart-1: #2f7de0; /* blue   */
  --chart-2: #1a9c8f; /* teal   */
  --chart-3: #c98a1b; /* amber  */
  --chart-4: #8b62d9; /* purple */
  --chart-5: #d9534a; /* coral  */

  --sidebar-foreground: #1f1e1c;
  --sidebar-accent: #e8e6e0;
  --sidebar-accent-foreground: #1f1e1c;
  --sidebar-border: #e5e2dc;
  --sidebar-primary: #1f1e1c;
  --sidebar-primary-foreground: #faf9f7;
  --sidebar-ring: #2f7de0;

  --chat-queued-message: var(--muted);
  --omni-brand: #1f1e1c;
  --omni-brand-foreground: #faf9f7;
}
```

#### Dark theme (`:root[data-theme='dark']`)

GitHub dimmed. Canvas, sidebar and blue are GitHub's own values; this tightens the current block rather than replacing it.

```css
:root[data-theme="dark"] {
  --background: #22272e;
  --foreground: #cdd9e5; /* 10.5:1 */
  --sidebar: #1c2128;
  --card: #2d333b;
  --card-foreground: #cdd9e5;
  --popover: #2d333b;
  --popover-foreground: #cdd9e5;

  --muted: #2d333b;
  --muted-foreground: #adbac7; /* 7.6:1 */
  --faint-foreground: #909dab; /* 5.4:1 on background, 4.6:1 on card */
  --accent: #373e47;
  --accent-foreground: #cdd9e5;
  --secondary: #373e47;
  --secondary-foreground: #cdd9e5;

  --border: #373e47;
  --input: #444c56;
  --ring: #539bf5;

  --primary: #316dca; /* white text 5.0:1. Replaces oklch(0.688 0.118 242), which was about 2.8:1 */
  --primary-foreground: #ffffff;
  --link: #6cb6ff;

  --destructive: #c93c37;
  --destructive-foreground: #ffffff;

  --info: #253549;
  --info-foreground: #6cb6ff; /* 5.8:1 */
  --warning: #3a3122;
  --warning-foreground: #daaa3f; /* 6.0:1 */
  --danger: #422b2d;
  --danger-foreground: #f47067; /* 4.6:1 */
  --success: #253a2c;
  --success-foreground: #6bc46d; /* 5.7:1 */

  --chart-1: #539bf5; /* same hue order as light */
  --chart-2: #39c5bb;
  --chart-3: #daaa3f;
  --chart-4: #b083f0;
  --chart-5: #f47067;

  --sidebar-foreground: #cdd9e5;
  --sidebar-accent: #2d333b;
  --sidebar-accent-foreground: #cdd9e5;
  --sidebar-border: #373e47;
  --sidebar-primary: #316dca;
  --sidebar-primary-foreground: #ffffff;
  --sidebar-ring: #539bf5;

  --chat-queued-message: var(--muted);
  --omni-brand: #cdd9e5;
  --omni-brand-foreground: #1c2128;
}
```

Notes on these choices:

- **Primary differs by theme on purpose.** Ink in light, GitHub blue in dark. This is what the product does today and it is kept. What makes the two themes read as one brand is the shared blue for links, focus rings and selected-tab underlines in both.
- **`--card` and `--muted` are the same value in dark.** GitHub dimmed has only three useful elevation steps (`#1c2128`, `#22272e`, `#2d333b`). A fourth, `#373e47`, is the hover fill and the divider. Do not invent in-between greys.
- **Borders in dark are `#373e47`, controls `#444c56`.** Today everything uses `#444c58`, which makes dividers as heavy as input outlines.
- **Text primary in dark moves from `#e6edf3` to `#cdd9e5`.** `#e6edf3` belongs to GitHub's default dark theme, not dimmed, and glares on `#22272e`.
- **The legacy navy `.dark` block is deleted.** `app.html` sets both `data-theme` and the `.dark` class; only `:root[data-theme='dark']` carries values. The `.dark` class stays solely for the `dark:` custom variant used inside `ui/` primitives and the logo swap.
- **`bg-muted` or `bg-accent`?** `--muted` is 1.09:1 against the canvas in light and is the same value as `--card` and `--popover` in dark, so a `bg-muted` shape disappears on a card, a Sheet or an org chart node. Use `bg-muted` only for a fill that sits on the canvas and holds text (bubble, inline code, citation chip). Anything that must show its own shape on any surface uses `bg-accent`: Avatar, unit tile, skeleton, neutral StatusBadge. `text-muted-foreground` on `bg-accent` is 6.2:1 in light and 5.5:1 in dark.
- **Never `text-faint-foreground` on `bg-accent`.** That pair is 4.4:1 in light and 3.9:1 in dark. Text on a selected or hovered fill is `text-foreground` or `text-muted-foreground`.
- **Overlay and shadows are not tokens.** The overlay is `bg-black/50` and shadows are Tailwind's `shadow-sm`, `shadow-md` and `shadow-lg`, the same in both themes. (The mockups name these values `--overlay` and `--shadow-color`; the app does not need them.)
- **Success exists as a tone but is never a StatusBadge.** It is used for a success Toast icon and a transient "Connected" confirmation line. See 4.7.
- **No status dots.** No `size-2 rounded-full bg-*` elements anywhere, in any colour. Tone is carried by a tinted background and, where useful, a 12px icon.

### 2.2 Typography

Family: `Inter Variable` (already loaded through `@fontsource-variable/inter`), with the stack `'Inter Variable', ui-sans-serif, system-ui, sans-serif`. Monospace: add `--font-mono: ui-monospace, 'SF Mono', 'JetBrains Mono', Menlo, Consolas, monospace` to `@theme`. No other families.

Weights: 400 (`font-normal`), 500 (`font-medium`), 600 (`font-semibold`). `font-bold` and `font-extrabold` are banned.

| Role                     | Classes                                                                          | Size / line-height | Where                                                                             |
| ------------------------ | -------------------------------------------------------------------------------- | ------------------ | --------------------------------------------------------------------------------- |
| Hero                     | `text-3xl font-semibold tracking-tight`                                          | 30 / 36            | Home greeting only                                                                |
| Page title               | `text-2xl font-semibold tracking-tight`                                          | 24 / 32            | PageHeader `h1`, once per page                                                    |
| Stat value               | `text-2xl font-semibold tracking-tight tabular-nums`                             | 24 / 32            | The number in a stat tile (4.19). Not a heading                                   |
| Dialog title             | `text-lg font-semibold`                                                          | 18 / 28            | Dialog, Sheet, AuthShell title, capped headings in chat prose                     |
| Section title            | `text-base font-semibold`                                                        | 16 / 24            | Section `h2`                                                                      |
| Row title, label, button | `text-sm font-medium`                                                            | 14 / 20            | ListRow title, form labels, buttons, tabs, nav items                              |
| Body                     | `text-sm`                                                                        | 14 / 20            | Everything in settings and admin                                                  |
| Description              | `text-sm text-muted-foreground`                                                  | 14 / 20            | Under titles, help text under fields                                              |
| Meta                     | `text-xs text-muted-foreground`                                                  | 12 / 16            | Row meta lines, table headers (`font-medium`), badges (`font-medium`), timestamps |
| Chat prose               | `text-base leading-7`                                                            | 16 / 28            | Assistant and user message text. `strong` is `font-semibold`                      |
| Composer input           | `text-base leading-6`                                                            | 16 / 24            | The Composer textarea                                                             |
| Result title             | `text-base font-medium`                                                          | 16 / 24            | Search result title (4.18)                                                        |
| Code                     | `font-mono text-sm` (inline in chat: `text-[0.875em]` via the prose config only) | 14 / 20            | Code blocks, IDs, env var names, redirect URIs                                    |

Rules:

- One `h1` per page, rendered only by PageHeader.
- Help text is always `text-sm text-muted-foreground`, directly below the field. `text-xs` is never used for instructions.
- Numbers in tables and stat tiles use `tabular-nums`.
- No uppercase labels and no letter-spacing other than `tracking-tight` on Hero, Page title, Stat value and the "omni" wordmark next to the logo (`text-lg font-semibold tracking-tight`).
- Truncate with `truncate` and a `title` attribute; never let a name wrap a row to two lines.

### 2.3 Spacing and density

Use the Tailwind scale. The allowed steps are 0.5, 1, 1.5, 2, 3, 4, 6, 8, 10, 12, 16. Steps 5, 7, 9, 11 and 14 are not used for spacing.

Two qualifications, and no others:

- **`py-2.5` on the user message bubble** (4.15) is the single use of step 2.5. It makes a one-line bubble 48px tall (10 + 28 + 10), the same height as the Composer's text row. Step 2.5 is used nowhere else.
- **Padding that reserves room for a fixed-size element takes that element's size step.** `pl-9` on an input with a leading icon, `pr-10` on the Details block under its copy button, `pb-14` on the Home column to balance the TopBar above it. These follow the size scale (`size-9`, `size-10`, `h-14`); they are not spacing choices and do not widen the list above.

| Context                                      | Value                                                        |
| -------------------------------------------- | ------------------------------------------------------------ |
| Page padding                                 | `px-6 py-8` (`px-4 py-6` below `md`)                         |
| PageHeader to content                        | `mt-6`                                                       |
| Between sections                             | `space-y-10` on a page, `space-y-8` inside a Sheet           |
| Section title to section body                | `mt-4`                                                       |
| Between form fields                          | `space-y-4`                                                  |
| Label to control                             | `gap-1.5`; control to help text `mt-1.5`                     |
| Icon to label inside a button or row         | `gap-2`; ListRow icon to text `gap-3`                        |
| Trailing controls of a ListRow or SettingRow | `gap-2`                                                      |
| Cards in a grid                              | `gap-4`                                                      |
| Chips in a row                               | `gap-2`; citation chips `gap-1.5`                            |
| Dialog padding                               | `p-6`, header/body/footer `gap-4`; Sheet body `p-6`          |
| Card padding                                 | `p-4` (stat tile), `p-6` (provider card)                     |
| Chat turn gap                                | `space-y-8`; blocks within one assistant message `space-y-4` |

Density (heights):

| Element                                                            | Height                                    |
| ------------------------------------------------------------------ | ----------------------------------------- |
| Sidebar item                                                       | `h-8`                                     |
| Control, default (button, input, select trigger)                   | `h-9`                                     |
| Control, small (inside rows, tables, toolbars)                     | `h-8`                                     |
| Control, large (AuthShell and the search page field only)          | `h-10`                                    |
| Tabs bar                                                           | `h-10`                                    |
| Table header row                                                   | `h-10`                                    |
| Table body row                                                     | `h-12`                                    |
| ListRow                                                            | `min-h-14` with `py-3`                    |
| TopBar (chat pages), sidebar head, Sheet header, split-pane header | `h-14`                                    |
| Segmented control                                                  | `h-9`; `h-8` in the Composer and toolbars |
| Badge                                                              | `h-5`                                     |

Hit targets: any clickable thing is at least `size-8`. Icon-only buttons are `size-8` in rows and `size-9` in headers.

### 2.4 Radius

`--radius` stays `0.625rem`.

| Class          | Value | Use                                                                                                                                  |
| -------------- | ----- | ------------------------------------------------------------------------------------------------------------------------------------ |
| `rounded-sm`   | 6px   | Badge, StatusBadge, citation chips, inline code, checkboxes, segmented items, the sidebar row menu button, chart bar tops            |
| `rounded-md`   | 8px   | Buttons, inputs, selects, Chips, the segmented control, menu items, sidebar items, tooltips, skeletons, unit tiles                   |
| `rounded-lg`   | 10px  | Menus, popovers, toasts, table container, InlineAlert, code blocks, tool output, save bar, queued message, org chart frame and nodes |
| `rounded-xl`   | 14px  | Cards, dialogs, user message bubble, approval card, inline widgets, empty-state icon tile                                            |
| `rounded-2xl`  | 16px  | Composer only                                                                                                                        |
| `rounded-full` |       | Avatars, the Switch and the scroll-to-bottom button only                                                                             |

Badges are not pills. A pill reads as a button; a 6px-radius tag reads as a label.

### 2.5 Borders, shadows and elevation

Flat by default. Three levels:

| Level | What                             | Treatment                                                                                                                            |
| ----- | -------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------ |
| 0     | Page, sections, lists, tables    | No shadow. Separation by `border-border` dividers and space                                                                          |
| 1     | Cards, composer, sticky save bar | `border border-border bg-card`. Composer and save bar add `shadow-sm`                                                                |
| 2     | Menus, popovers, toasts          | `border border-border bg-popover shadow-md`                                                                                          |
| 3     | Dialogs, sheets                  | `border border-border bg-popover shadow-lg` over a `bg-black/50` overlay. A Sheet has the border on its inner edge only (`border-l`) |

- `shadow-xs` is removed from buttons and inputs. Controls are flat.
- In dark, shadows barely read, so every floating layer must also have its border. Never rely on shadow alone.
- Borders are always 1px (`border`, `border-b`, `divide-y`). No 2px borders except the selected-tab underline (`border-b-2`).
- No dashed borders. The only dashed element allowed is a file drop target while a drag is in progress.

### 2.6 Focus

- Buttons, links, rows, tabs, switches: `outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background`.
- Text inputs, textareas, select triggers: `focus-visible:border-ring focus-visible:ring-2 focus-visible:ring-ring/30` (no offset, the border itself changes colour).
- Invalid fields: `aria-invalid:border-destructive aria-invalid:ring-destructive/30`.
- The composer shows `focus-within:border-ring` and no ring; a ring around a 720px box is too loud.
- `ring-[3px]` is replaced by `ring-2` everywhere.
- Focus must be visible on every interactive element, including clickable ListRows and table rows. Never `outline-none` without a ring.

### 2.7 Motion

Three durations, one easing. Add to `@theme`: `--ease-standard: cubic-bezier(0.2, 0, 0, 1)`, giving the `ease-standard` utility.

| Use                                   | Classes                                                                                                                                      |
| ------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------- |
| Hover, colour, opacity                | `transition-colors duration-150 ease-standard`                                                                                               |
| Press (buttons)                       | Colour change only, no scale                                                                                                                 |
| Menus, popovers, tooltips             | fade plus `zoom-in-95`, `duration-100` (tw-animate-css classes already in `ui/`)                                                             |
| Dialogs                               | overlay fade `duration-150`; content fade plus `zoom-in-95` `duration-150`                                                                   |
| Sheets, sidebar collapse              | slide `duration-200`                                                                                                                         |
| Disclosure (tool-call group, Details) | height `duration-200`                                                                                                                        |
| Composer morph (Chat to Search)       | height `duration-200 ease-standard`, toolbar `transition-[opacity,visibility] duration-100`, send button `transition-transform duration-200` |
| Streaming text                        | each new block fades in over `duration-150`; no per-character effects                                                                        |
| Skeleton                              | `animate-pulse`                                                                                                                              |

Rules: nothing animates longer than 200ms. Nothing animates on page load except skeletons. `transition-all` is banned; name the property. Add a global `@media (prefers-reduced-motion: reduce)` rule in `app.css` that sets animation and transition durations to `0.01ms`.

### 2.8 Iconography

- Library: `@lucide/svelte` only. Connector and provider logos are the only non-Lucide graphics.
- Sizes: `size-4` default (buttons, nav, rows, menus); `size-3` inside badges; `size-5` for connector logos in ListRows and Sheet titles and for EmptyState icons; `size-6` for the logo in a detail PageHeader and on a provider card. Logos shrink to `size-4` inside Chips, Select values and result paths, and to `size-3` inside citation chips. Nothing else.
- Stroke: Lucide default (2). Do not change stroke width per icon.
- Colour: icons inherit text colour. Decorative icons use `text-muted-foreground`. No coloured icon tiles (the purple tile on Document conversion goes).
- Icon-only buttons must have `aria-label` and a Tooltip with the same text.
- Leading icons on buttons are allowed only for "create" actions (`Plus`) and for icon-plus-label secondary actions in toolbars. Do not decorate "Save" or "Cancel".
- One icon per concept: `Plus` create, `Trash2` delete, `RefreshCw` sync, `Settings` settings, `MoreHorizontal` row menu, `ChevronRight` navigates into, `ChevronDown` expands, `ExternalLink` leaves Omni, `Copy`/`Check` copy, `TriangleAlert` warning and danger, `Info` info, `Lock` managed or read-only, `Pause` paused.
- Logos must read in both themes; a black logo on `#22272e` is a bug. Single-colour logos (GitHub, OpenAI, Linear, Okta) are inlined and use `currentColor`. Two-tone logos (Notion, Anthropic) ship a second file for dark. No CSS `filter` in the app. See 7.4.

---

## 3. Layout primitives

All new shared components live in `web/src/lib/components/app/`. `ui/` remains the shadcn primitive layer and is not imported for layout decisions by pages when an `app/` component exists.

### 3.1 App shell

Chat pages (Home, a chat, a project chat):

```
+-----------+--------------------------------------------------+
| Sidebar   | TopBar (h-14): title | actions                   |
| w-64      +--------------------------------------------------+
|           | Scroll area: chat column                         |
|           | Composer (sticky)                                |
+-----------+--------------------------------------------------+
```

Every other page:

```
+-----------+--------------------------------------------------+
| Sidebar   | Scroll area                                      |
| w-64      |   PageContainer: PageHeader, then content        |
+-----------+--------------------------------------------------+
```

- Sidebar: 16rem (`SIDEBAR_WIDTH` unchanged), flush to the viewport edge, `bg-sidebar border-r border-sidebar-border`. No floating-card sidebar.
- Main: `bg-background`. The sidebar being one step darker than the canvas is the only separation besides the 1px border.
- **The TopBar exists only on chat pages**, because only they have something to put in it. `h-14 px-6 flex items-center justify-between gap-4`, no border. Left: the chat title, `text-sm font-medium truncate`; in a project chat the project name comes first as a breadcrumb link in `text-muted-foreground`, then " / ", then the chat title. Right: page-level icon actions (star, share) as `icon` ghost buttons with `gap-1`. On Home the TopBar is rendered empty, so the Composer does not jump when the first message is sent.
- **PageContainer pages have no TopBar**: Projects, Skills, Search, and every settings and admin page. The PageHeader carries the title and the actions, and the title sits 32px from the top of the main area on all of them (3.4). An empty 56px bar above a page title is never rendered.
- **Sidebar toggle when the sidebar is collapsed** (specified, not mocked). Open, the toggle is in the sidebar's logo row. Collapsed, chat pages show it at the left end of the TopBar. PageContainer pages show it as an `icon-sm` ghost button fixed at `left-3 top-3` of the main area, level with where the logo row was and outside the container, so the title does not move. Below `lg`, where that button would overlap the container, those pages get a `h-14 px-4` bar that holds only the toggle.
- The theme control is not in the shell. It is in the user menu.
- Below `md` the sidebar is an off-canvas Sheet (existing behaviour).

### 3.2 Sidebar

One component and one treatment for both modes. Structure: head `h-14 px-6`, body `px-3` (scrolls), footer `p-3`.

App mode, top to bottom:

1. Logo row: logo and wordmark left, collapse toggle right (`icon-sm` ghost, `text-muted-foreground`).
2. Primary actions: "New chat" (shortcut hint `⇧⌘O`) and "Search" (`⌘K`, opens the command palette, 4c.1). Hints are `text-xs text-faint-foreground`, right-aligned.
3. Navigation: Projects, Skills, `mt-3` below the block above.
4. "Starred" group (hidden when empty).
5. Chats grouped by date under the labels "Today", "Yesterday", "Previous 7 days", "Older". There is no "Recents" label above them; two stacked group labels read as a mistake.
6. Footer: the user menu trigger, `flex w-full items-center gap-2 rounded-md px-3 py-1.5 hover:bg-sidebar-accent`: Avatar `size-7`, name (`text-sm font-medium truncate`), role as Meta, and a trailing `size-4 text-faint-foreground` chevron. The menu contains Settings, Theme (Light / Dark / System) and Sign out.

Group labels are `px-3 mt-4 mb-1 text-xs font-medium text-faint-foreground`. A label that is the first thing in the body has `mt-0`.

**Settings navigation: rail plus tabs (decided).** Top-level settings sections are items in the sidebar. Everything below a section is SettingsTabs at the top of the page (3.5). The rail never nests and has no expandable items. Rationale: eleven sections do not fit one tab row at 1440px, and a tabs-only layout needs a "More" menu plus a second control for sub-views.

Settings mode: same shell. The logo row is replaced by a back link: `ArrowLeft size-4` plus "Settings" in `text-sm font-semibold`, `gap-2`, `aria-label="Back to Omni"`, linking to the last app page. The body is three groups, each under a group label:

| Group      | Items, in order                                                          | Shown to                                           |
| ---------- | ------------------------------------------------------------------------ | -------------------------------------------------- |
| Personal   | Profile, Connections, Usage                                              | Everyone                                           |
| Admin      | Users, Sources, AI providers, Authentication, Email, Document conversion | Admins                                             |
| Enterprise | Organization, Directory sync                                             | Admins, when the enterprise extension is installed |

- Extension entries always go in the "Enterprise" group. An extension never adds items to "Personal" or "Admin" and never adds a group of its own. The group is hidden when it is empty.
- The existing Memory pages (personal and admin) are not in the mockups. Until that is decided they stay as one item in each of their groups, after Connections and after Document conversion.
- The footer is the same user menu as in app mode.

Item spec: `h-8 px-3 gap-3 rounded-md text-sm transition-colors duration-150`, icon `size-4`. Default `text-sidebar-foreground`; hover `bg-sidebar-accent/60`; active `bg-sidebar-accent font-medium` with `aria-current="page"`. Hover is lighter than active so the two differ by more than font weight (7.3). Chat rows have no icon, truncate with a `title` attribute, and reveal a trailing `MoreHorizontal` button (`size-6 rounded-sm text-muted-foreground`) on hover and focus (Rename, Star, Delete).

A chat with no generated title shows the first user message, truncated. "Untitled" is never rendered.

### 3.3 PageContainer

`mx-auto w-full px-6 py-8`, with exactly two widths:

| `width`  | Class                | Use                                                       |
| -------- | -------------------- | --------------------------------------------------------- |
| `narrow` | `max-w-3xl` (768px)  | Forms, settings sections, profile, source detail, reading |
| `wide`   | `max-w-5xl` (1024px) | Lists, tables, card grids, usage                          |

A `fill` prop adds `h-full flex flex-col` for the one page whose content fills the remaining height (the org chart).

The chat column is its own primitive: `mx-auto w-full max-w-3xl px-6`. No other max-widths exist in routes.

### 3.4 PageHeader

Anatomy:

```
[back link]                         (optional, text-sm text-muted-foreground, ArrowLeft, gap-1.5, mb-3)
[icon] Title              [actions] (row min-h-9; icon to title gap-3; h1 text-2xl font-semibold tracking-tight;
                                     actions right-aligned, gap-2)
Description                         (text-sm text-muted-foreground, mt-1, max-w-prose)
[tabs]                              (optional SettingsTabs, mt-6)
```

Props: `title`, `titleHidden?`, `description?`, `icon?` (connector logo, `size-6`), `backHref?` plus `backLabel?`, `status?` (a StatusBadge next to the title), `actions` snippet, `tabs` snippet. Content starts `mt-6` below the header.

Rules:

- The title is the name of the section as it appears in the sidebar, and it does not change when the tab changes. "Sources" stays "Sources" on its three tabs; "AI providers" stays "AI providers".
- Detail pages use the object's name as the title ("Slack") with a back link ("Sources"). Their description is the object's meta line ("Synced 3 min ago · 7 threads").
- Actions: at most one primary button, at most two buttons total, then a `MoreHorizontal` menu.
- The top of the header is the same on every PageContainer page: 32px from the top of the main area, which is the container's `py-8`. These pages have no TopBar (3.1), so nothing else pushes the title down, and no page offsets its own title.
- `titleHidden` renders the `h1` with `sr-only` and nothing else: no description, no actions, no `mt-6` gap. It exists for the search page, where the search field is the heading (4.18). No other page uses it.

### 3.5 SettingsTabs

Sub-navigation inside a section; the sections themselves are in the sidebar (3.2). Sits directly under the PageHeader title and description, inside the container, never as a strip detached at the top of the viewport.

- Container: `flex gap-6 border-b border-border`.
- Tab: `h-10 text-sm font-medium text-muted-foreground hover:text-foreground border-b-2 border-transparent -mb-px`. Selected: `text-foreground border-link`.
- Counts: a muted number after the label (`Active 3`), `ml-1.5 font-normal text-faint-foreground tabular-nums`. No parentheses, no badge.
- Tabs are links with real URLs (`/admin/settings/integrations?tab=oauth` today). The same component is used for in-page view tabs on Projects and Skills.
- Maximum six tabs. More than six means the section should split.
- Never two tab rows on one page, and never a segmented control standing in for a second row.
- When a tab's content begins with a list or a table, it begins with a Section title ("Connected sources" on the Sources tab), so the list's top rule does not sit directly under the tab rule.
- The duplicate `/admin/settings/mcp` page is deleted; the MCP tab is the only location.

### 3.6 Section

A titled block within a page. Replaces `Card + CardHeader + grey footer bar`.

```
Section title                [action]   (h2 text-base font-semibold; optional small outline button)
Description                             (text-sm text-muted-foreground, mt-1)
<body, mt-4>
```

- Head: `flex items-start justify-between gap-4`. No border or background around the section. Sections stack with `space-y-10` on a page and `space-y-8` inside a Sheet, where the tighter step lets a three-step setup fit without scrolling.
- Body is one of: a ListRow list, a DataTable, a form (`space-y-4`), a list of SettingRows, a DescriptionList, or a card grid (`grid grid-cols-2 gap-4`, `grid-cols-3` for stat tiles).
- **SettingRow**: label (`text-sm font-medium`) and description (`text-sm text-muted-foreground`) on the left, the control on the right, `flex items-center justify-between gap-6 py-4`. The list of rows is `divide-y divide-border border-y border-border`, the same rules as a ListRow list. The right side is `flex items-center gap-2` and holds one control: a Switch, a Select, a segmented control, a value as text, or a value as text followed by one `outline sm` button ("All public channels" then "Choose channels"). A thing that is not set up yet shows an `outline sm` "Set up" button instead of a Switch that cannot work. Saves on change.
- **DescriptionList** (`app/description-list.svelte`): read-only label and value pairs. `grid grid-cols-3 gap-x-4 gap-y-3 text-sm`; the label takes one column in `text-muted-foreground`, the value takes two (`col-span-2`, `flex items-center gap-1.5`). Used for record details in Sheets, "Last sync", permission lists and approval arguments.
- **Danger zone** is a Section titled "Danger zone", last on the page, containing SettingRows whose control is an outline destructive button.

### 3.7 Split panes

**Specified, not mocked.** Used for one thing: a chat with an artifact or document preview open beside it.

- Built on `ui/resizable` (`app/split-pane.svelte`). Left pane is the chat (TopBar, chat column, Composer); right pane is the preview.
- Divider: 1px `bg-border`, hover and drag `bg-ring`. Handle hit area `w-2`.
- Right pane: `bg-background`, defaults to 40% width, min 320px (`min-w-80`), max 60%. Closing it returns the chat to its normal centred column.
- Right pane header: `h-14 px-4 border-b border-border`, title `text-sm font-medium truncate`, then `icon-sm` ghost buttons: Copy or Download where they apply, and Close last. Body scrolls; a document uses chat prose styles in `p-6`, code uses the code block body.
- States: loading is a ProseSkeleton in the body; a preview that fails to load is an InlineAlert `danger` with "Retry" in the body; the pane never shows an empty state, it closes instead.
- Copy: Tooltips "Copy", "Download", "Close preview". Error title "Couldn't load this preview".
- Below `lg` the right pane becomes a Sheet.
- A record detail that does not need to stay open beside its list (a person, a sync run, an OAuth app) is a Sheet, not a split pane.

### 3.8 AuthShell

For sign in, sign up, the sign-in link pages, pending approval and suspended. Sign in is mocked; the rest are specified in 4c.9.

- Full-height page, `flex items-center justify-center p-6`, column `w-full max-w-sm`.
- Logo and wordmark (the real logo, both themes), `mb-8`.
- Title: the page's `h1`, `text-lg font-semibold`. Description `text-sm text-muted-foreground mt-1`.
- Form `mt-6 space-y-4`, controls `h-10`, one full-width button (`lg`). It is primary when it submits a form and `outline` when the only thing the user can do is leave ("Sign out").
- Footer `mt-6 text-sm text-muted-foreground`, link in `text-link`.
- No card, no slab, no coloured panels, no tagline. Change password moves into Profile as a dialog.

---

## 4. Component specs

Each spec lists anatomy, states and do/don't. Classes are the intended implementation.

### 4.1 Button

File: `ui/button/button.svelte` (edit in place).

Base: `inline-flex shrink-0 cursor-pointer items-center justify-center gap-2 rounded-md text-sm font-medium whitespace-nowrap transition-colors duration-150` plus the focus ring from 2.6. Icons `size-4`.

| Variant                       | Classes                                                              | Use                                                                                                                                                                                                 |
| ----------------------------- | -------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `default` (primary)           | `bg-primary text-primary-foreground hover:bg-primary/90`             | The single main action of a view or dialog                                                                                                                                                          |
| `outline` (secondary)         | `border border-input bg-transparent hover:bg-accent`                 | Every other labelled action                                                                                                                                                                         |
| `ghost`                       | `hover:bg-accent`                                                    | Icon buttons, toolbar actions, low-emphasis row actions. Add `text-muted-foreground` where the button is chrome, not an action on content: the sidebar collapse toggle, the Composer's model picker |
| `destructive`                 | `bg-destructive text-destructive-foreground hover:bg-destructive/90` | Confirm button inside a destructive ConfirmDialog. Nowhere else                                                                                                                                     |
| `destructive-outline` **new** | `border border-input text-danger-foreground hover:bg-danger`         | The trigger of a destructive action (Danger zone, row menus use the menu item style instead)                                                                                                        |
| `link`                        | `text-link underline-offset-4 hover:underline h-auto p-0`            | Inline text actions                                                                                                                                                                                 |

`secondary` is removed; use `outline`.

| Size      | Classes     | Use                           |
| --------- | ----------- | ----------------------------- |
| `default` | `h-9 px-4`  | Page and dialog actions       |
| `sm`      | `h-8 px-3`  | Inside rows, tables, toolbars |
| `lg`      | `h-10 px-4` | AuthShell only                |
| `icon`    | `size-9`    | Header icon actions           |
| `icon-sm` | `size-8`    | Row and toolbar icon actions  |

States: hover as above; focus ring; disabled `opacity-50 pointer-events-none`; loading replaces the leading icon with `LoaderCircle animate-spin`, keeps the label, sets `aria-busy` and `disabled`. Width must not change while loading.

Do:

- One primary per view. In a list where every row has an action, row actions are `ghost` or `outline sm`.
- Sentence case, verb first, 1 to 3 words: "Add source", "New project", "Save changes".
- Every `<button>` and button-like element has `cursor-pointer` (it is in the base class; raw `<button>` elements must add it).

Don't:

- No solid destructive button resting on a page.
- No split buttons in rows. A second action goes in the row menu.
- No bare text acting as a button ("Settings" on the sources list).
- No `shadow-xs`, no `transition-all`.

### 4.2 Input, Textarea, Select, Switch, Checkbox

Field anatomy (new `app/field.svelte`): Label (`text-sm font-medium`), control, then help text or error (`text-sm`, `mt-1.5`). Label is always above the control and always visible; placeholders are examples, not labels. Optional fields are marked "(optional)" in `text-muted-foreground` after the label; required fields are not marked.

**Input / Textarea**: `h-9 w-full rounded-md border border-input bg-transparent px-3 text-sm placeholder:text-faint-foreground`. Textarea `min-h-20 py-2`, auto-grows to `max-h-64`. States: hover `border-ring/50`; focus per 2.6; invalid `aria-invalid`; disabled `opacity-50 cursor-not-allowed`; read-only `bg-muted`.

**Search field**: an Input with a leading `Search` icon (`size-4 text-muted-foreground`, `left-3`; the input gets `pl-9`), no label, `aria-label` instead, placeholder "Search projects". Same radius as every other input; no pill shape. `h-9` in toolbars, `h-10` on the search page only.

**Secret input**: existing `masked-credential-input.svelte`. Stored secrets show `••••••••` with a "Replace" link; the stored value is never sent back to the browser.

**CopyField** (new): `flex items-center gap-1`; a read-only Input in `font-mono` (`bg-muted`, `truncate`) followed by an `icon-sm` ghost copy button that swaps to `Check` for 1.5s.

**Select**: always `ui/select`. Trigger looks identical to Input with a trailing `ChevronDown size-4 text-muted-foreground`; it is as wide as its content with `min-w-40`, and `w-full` only inside a Field. The value may carry a `size-4` logo and a secondary word in `text-muted-foreground` ("Claude Haiku 4.5 Anthropic Claude"). Native `<select>` is banned. Use a Select for 4 or more options; for 2 or 3 use a segmented control.

**Segmented control** (`ui/toggle-group`, restyled): 2 or 3 options of one setting (theme, default mode, authentication type). Container `inline-flex h-9 gap-0.5 rounded-md border border-input p-0.5`, `role="radiogroup"`. Item `inline-flex items-center gap-1.5 rounded-sm px-3 text-sm font-medium text-muted-foreground hover:text-foreground cursor-pointer`, optional leading icon `size-4`. Selected `bg-accent text-accent-foreground`. Small size `h-8`. The icon-only form (`px-1.5` items, each with `aria-label` and a Tooltip) is used only for the Composer's mode control. Takes effect immediately, like a Switch. Never used for navigation or as a substitute for tabs.

**Switch**: `ui/switch`, track `h-5 w-9 rounded-full`, off `bg-input`, on `bg-primary`; thumb `size-4 rounded-full`, inset `0.5`, `bg-background` off and `bg-primary-foreground` on; disabled `opacity-50 cursor-not-allowed`. A Switch always has a visible label to its left (SettingRow) and takes effect immediately. A Switch never needs a Save button.

**Checkbox**: for multi-select in lists and tables and for consent. `size-4 rounded-sm border border-input`; checked `bg-primary border-primary text-primary-foreground` with a `Check size-3`. Its label sits to the right with `gap-2`.

Do: keep fields `max-w-md` unless the value is long (URLs, JSON). Group related fields under a Section.
Don't: no help text in `text-xs`. No placeholder-only fields. No disabled Save button permanently on screen.

### 4.3 Dialog and Sheet

**Dialog** sizes (the only three):

| Size | Class          | Use                                 |
| ---- | -------------- | ----------------------------------- |
| `sm` | `sm:max-w-md`  | Confirmations, single-field prompts |
| `md` | `sm:max-w-lg`  | Forms up to 5 fields                |
| `lg` | `sm:max-w-2xl` | Longer forms, pickers               |

Anatomy: `rounded-xl border bg-popover p-6 shadow-lg`; header (title `text-lg font-semibold`, description `text-sm text-muted-foreground mt-1`), body `space-y-4`, footer `flex justify-end gap-2`. Footer order is always Cancel (`outline`) then primary. The primary label repeats the trigger: "New project" opens "New project" with "Create project"; "Add user" opens "Add user" with "Add user".

Behaviour: `Esc` and overlay click close unless the form is dirty, in which case they ask "Discard changes?". Focus goes to the first field. `Enter` submits single-field dialogs. The dialog is capped at `max-h-[80vh]` (set once inside `ui/dialog`, which the lint rules exempt); the body scrolls and the header and footer stay fixed.

**Sheet** (right side): `sm:max-w-xl bg-popover border-l shadow-lg`.

- Header `h-14 px-6 border-b`: title `text-lg font-semibold`, optionally led by a `size-5` logo with `gap-3` ("Add Microsoft 365"); `icon-sm` ghost Close button on the right.
- Body `p-6`, scrolls. Sections inside it stack with `space-y-8`.
- Sticky footer `px-6 py-4 border-t flex justify-end gap-2`: Cancel (`outline`) then the primary. One optional secondary action ("Test connection", `outline`) sits at the left end with `mr-auto`. A read-only Sheet has no footer.

Use a Sheet when the content is a record detail or a multi-step setup with reference material (connector setup, person detail, sync run detail).

Do: more than 5 fields, or any instructions the user must read while filling in, means a Sheet or a page.
Don't: no full-height modal (Create skill becomes `/skills/new` as a page). No nested dialogs, except a ConfirmDialog opened from a Sheet.

### 4.4 ConfirmDialog

File: `app/confirm-dialog.svelte`, built on `ui/alert-dialog`. Replaces every native `confirm()`.

Props: `title`, `description`, `confirmLabel`, `destructive?: boolean`, `typeToConfirm?: string`.

- Size `sm`. Title is a question naming the object: "Delete source "Slack"?".
- Description states the consequence in one or two sentences, including whether it can be undone: "This removes 1,271 indexed documents and stops syncing. This cannot be undone."
- Confirm button: `destructive` variant when `destructive`, labelled with the verb and noun ("Delete source"). Never "OK", "Yes" or "Confirm".
- `typeToConfirm`: an Input labelled `Type "Slack" to confirm`; confirm stays disabled until it matches. Required for deleting a source, deleting a user and anything that deletes indexed data.
- Focus starts on Cancel. Confirm shows loading while the request runs; the dialog closes on success and shows an InlineAlert inside itself on failure.

### 4.5 Table and DataTable

File: `app/data-table.svelte`, wrapping `ui/table`.

Anatomy:

- Optional toolbar above: Search field (`max-w-xs`) left, filters next to it, primary action right. `mb-4`.
- Container: `rounded-lg border border-border overflow-hidden`. No `bg-card`; the table sits on the canvas.
- Header row: `h-10 bg-transparent border-b`, cells `px-4 text-xs font-medium text-muted-foreground`, sentence case, `whitespace-nowrap`. The header of the sorted column is `text-foreground`.
- Body rows: `h-12 border-b last:border-0`, cells `px-4 text-sm whitespace-nowrap`. First column is the identity: Avatar or icon plus name in `font-medium`, `gap-2`. A second line is not allowed; put the email in its own column or after the name in `font-normal text-muted-foreground`. Long values truncate at `max-w-xs` with a `title` attribute.
- Numeric columns: right-aligned, `tabular-nums`.
- Dates: relative up to 7 days ("12 min ago", "Yesterday"), then "May 3, 2026". Full timestamp in a Tooltip. Never wrap.
- Trailing column: `w-10 pl-0 pr-1`, one `MoreHorizontal` `icon-sm` ghost button opening a Menu. No empty trailing columns.
- Footer (when paginated): `h-12 px-4 border-t text-sm text-muted-foreground tabular-nums`, "1 to 25 of 312" left, Previous / Next `outline sm` right with `gap-2`.
- Tree rows (Units): the name cell indents `pl-6` per level and starts with a `size-4 text-muted-foreground` disclosure chevron.

States: row hover `bg-muted/50`; clickable rows get `cursor-pointer` and a focus ring, and the whole row opens the detail (Sheet or page); selected `bg-accent`; sortable headers show `ArrowUp`/`ArrowDown` `size-3` on the active column only. Loading shows TableSkeleton (5 rows). Empty shows an EmptyState inside the container in place of the body, keeping the header. Error shows an InlineAlert above the table.

Do: use a DataTable when rows share 3 or more comparable attributes (users, OAuth apps, usage, people, sync runs).
Don't: no status column full of "Active". Show a status cell only when the value is an exception, otherwise leave it blank. No zebra stripes. No heavy black header.

### 4.6 ListRow (card-free lists)

File: `app/list-row.svelte` and `app/list.svelte`. Used for sources, connections, providers, MCP servers, skills, projects.

List container: `divide-y divide-border border-y border-border`. No per-row border, no radius, no background. Rows are separated by dividers only.

Row anatomy, `flex items-center gap-3 min-h-14 px-2 py-3`:

```
[icon size-5]  Title  [StatusBadge?]                      [trailing actions]  [chevron?]
               Meta line (text-xs text-muted-foreground)
```

- Title: `text-sm font-medium truncate`, with `gap-2` to a StatusBadge on the same line. Meta: one line, truncated, facts joined with " · ": "Synced 12 min ago · 1,271 documents".
- StatusBadge appears only for exceptions (4.7).
- Trailing, `flex items-center gap-2`: at most one labelled `outline sm` button ("Add") or one labelled Switch, plus at most one `icon-sm` ghost button with a Tooltip, plus a `MoreHorizontal` menu. If the row navigates, it ends with `ChevronRight size-4 text-faint-foreground`.
- When `href` is set the whole row is the link: `hover:bg-muted/50 cursor-pointer` with the focus ring on the row. Trailing controls stop propagation.

Sources list, concretely: icon, name, meta "Synced 12 min ago · 17 tasks", trailing ghost `RefreshCw` button with Tooltip "Sync now", then chevron. A failing source adds a danger badge "Sync failed" after the name, with the error summary in a Tooltip and the full error on the detail page. A disabled source shows a neutral "Paused" badge and its title in `text-muted-foreground`. A healthy source shows no badge.

Catalog rows (things that can be added): the same row without `href`, so only the button is clickable. The trailing `outline sm` button is labelled with the glossary verb for the thing (5.1): **"Add"** for a source or an MCP server, **"Connect"** for a user's own Connection and for an AI or web search provider. The button's `aria-label` names the object ("Add Slack"). The Sheet it opens is titled "Add Microsoft 365" and its primary button is "Add source". The currently selected provider shows a neutral "Current" badge. Two-column catalog layout is allowed at `lg` using `grid grid-cols-2 gap-x-8 items-start`, each column being its own divided list.

Headings: a ListRow list always sits under a Section title. On the Sources tab the two Sections are "Connected sources" and "Available sources" (description: "Add an app once to make it available to everyone.").

Do: one line of meta. Whole-row click when there is a detail page.
Don't: no card per row. No primary button in a row. No green "Enabled". No red text plus red badge plus red link in one row; one badge carries it. No unlabelled orphan `+`.

### 4.7 StatusBadge

File: `app/status-badge.svelte`. The only way to show a state.

Props: `tone: 'neutral' | 'info' | 'warning' | 'danger'`, `label`, `icon?`, `tooltip?`.

Anatomy: `inline-flex h-5 shrink-0 items-center gap-1 rounded-sm px-1.5 text-xs font-medium whitespace-nowrap`, optional leading icon `size-3`. No border. No dot.

| Tone    | Classes                              | Default icon                      | Examples                                                                 |
| ------- | ------------------------------------ | --------------------------------- | ------------------------------------------------------------------------ |
| neutral | `bg-accent text-muted-foreground`    | none                              | Paused, Current, Pending, Revoked, Invited, No Omni account, Deactivated |
| info    | `bg-info text-info-foreground`       | `LoaderCircle` (spinning) or none | Syncing, Indexing, Discovering                                           |
| warning | `bg-warning text-warning-foreground` | `TriangleAlert`                   | Needs reconnect, Partially synced, Expires in 3 days                     |
| danger  | `bg-danger text-danger-foreground`   | `TriangleAlert`                   | Sync failed, Can't connect, Suspended                                    |

Rules:

- **There is no success tone.** Healthy, active, enabled, connected and configured render nothing. The absence of a badge is the healthy state.
- **No dots.** Not green, not yellow, not any colour.
- One StatusBadge per row. If two things are wrong, show the more severe.
- Labels are 1 to 3 words, sentence case, describing the state, not the object.
- A badge is never clickable. If there is an action, it is a separate button or the row itself.

### 4.8 Badge and Chip

**Badge** (`ui/badge`, restyled): a non-status property label, such as a role ("Admin"), a type ("OAuth", "Read-only"), a count. One variant: `inline-flex h-5 items-center rounded-sm border border-border px-1.5 text-xs font-medium text-muted-foreground`. The `default`, `secondary` and `destructive` variants are removed. Prefer putting properties in the meta line ("OAuth · Read-only") over rendering several badges; use a Badge only when the property must be scannable down a list (role in a users table is plain text, not a Badge).

**Chip** (new `app/chip.svelte`): an interactive token. Filter chips, suggestion chips on Home, attached-file chips in the Composer. `inline-flex h-8 items-center gap-1.5 rounded-md border border-input px-3 text-sm cursor-pointer hover:bg-accent`. Selected filter: `bg-accent border-transparent font-medium`. A Chip may lead with a `size-4` icon or logo and may end with a count (`tabular-nums font-normal`, `text-faint-foreground`, or `text-muted-foreground` on the selected Chip). Removable chips end with an `X size-3` button in `text-muted-foreground`. A row of Chips is `flex flex-wrap gap-2`; a filter row is a `radiogroup`.

The **citation chip** is a separate, smaller thing and is specified in 4.15.

Do: Badge for facts, StatusBadge for states, Chip for things you click.
Don't: never style a slug or an ID as a badge; use `font-mono text-xs text-muted-foreground`.

### 4.9 EmptyState

File: `app/empty-state.svelte`. Props: `icon`, `title`, `description`, `action` snippet, `size: 'page' | 'inline'`.

- `page`: centred, `px-6 py-16`. Icon tile `size-12 rounded-xl bg-muted` with a `size-5 text-muted-foreground` icon. Title `text-base font-semibold mt-4`. Description `text-sm text-muted-foreground mt-1 max-w-sm`. One button `mt-6` (primary if the page has no other primary, else outline).
- `inline` (inside a Section or table): `px-6 py-10`, no icon tile, title `text-sm font-medium`, description, optional `outline sm` button or link at `mt-4`.
- No dashed border, no illustration.

Three kinds, with different copy:

| Kind                           | Title                                     | Action                                                                       |
| ------------------------------ | ----------------------------------------- | ---------------------------------------------------------------------------- |
| First use                      | What this is for: "Give your work a home" | Create button                                                                |
| No results                     | "No results for "quarterly plan""         | "Clear search" link                                                          |
| No permission / not configured | "No embedding provider connected"         | Admin: "Connect provider". Member: no button, "Ask an admin to set this up." |

### 4.10 Skeleton and loading

Three composites over `ui/skeleton` (`bg-accent animate-pulse rounded-md`), in `app/skeletons/`. The fill is `bg-accent`, not `bg-muted`, which is close to invisible on the canvas and invisible on a card in dark (7.1).

- `ListSkeleton`: 5 rows of `size-5` square, `h-4 w-40` line, `h-3 w-64` line.
- `TableSkeleton`: real header, 5 rows of `h-4` bars at column widths.
- `ProseSkeleton`: lines at `w-full`, `w-11/12`, `w-4/5`, `w-2/3`.

Rules:

- Page data loading: skeleton in the exact layout of the loaded page, including the real PageHeader. Show it only if loading exceeds 150ms, to avoid flashes.
- Action in progress: the button shows its loading state. No full-page spinners and no overlay.
- Background work (syncing, indexing): an info StatusBadge with a spinning icon, plus progress in the meta line ("Syncing · 340 of 1,271").
- Chat streaming: the existing thinking indicator, then text. No skeleton inside a streaming message.
- Never the bare text "Loading..." or "Searching...".

### 4.11 Toast

`ui/sonner`, positioned **bottom-right** at `bottom-6 right-6` (currently top-right, where it covers page actions). Toasts are `w-80` and stack with `gap-2`.

- Anatomy: `flex items-center gap-3 rounded-lg border bg-popover shadow-md p-4 text-sm`, optional leading icon `size-4` (`Check` in `text-success-foreground`, `TriangleAlert` in `text-danger-foreground`), message, optional single action ("Undo", "View").
- Duration: 4s; 8s when it has an action. Errors that need a decision are not toasts.
- Use for: confirmation of a completed action ("Saved", "Source deleted", "Copied"), with Undo where possible.
- Do not use for: validation errors (inline at the field), load failures (InlineAlert), anything the user must read later.
- One sentence, no trailing period for fragments ("Saved"), period for sentences.
- Auto-saved settings fire a single "Saved" toast, coalesced if several changes land within 2s.

### 4.12 InlineAlert and error states

File: `app/inline-alert.svelte`. The only error and notice container on pages.

Props: `tone: 'info' | 'warning' | 'danger'`, `title`, `description?`, `action?` snippet, `details?: string`.

Anatomy: `flex gap-3 rounded-lg p-4 bg-{tone} text-sm`; icon `size-4 text-{tone}-foreground mt-0.5`; title `font-medium text-foreground`; description `text-muted-foreground`; action is one `outline sm` button on the right, top-aligned ("Retry", "Reconnect"). Below the description an optional extras row, `mt-2 flex items-center gap-4`, holds the "Details" toggle (`text-muted-foreground hover:text-foreground`, with `ChevronDown size-4`) and at most one `link` ("Open AI providers"). `details` reveals the raw error at `mt-2` in `font-mono text-xs text-muted-foreground whitespace-pre-wrap break-words` inside `bg-background/60 rounded-md p-3 pr-10`, with an `icon-sm` ghost copy button at `top-1 right-1`.

Error states by scope:

| Scope                               | Pattern                                                                                                                                                     |
| ----------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Field                               | `text-sm text-danger-foreground` below the control, `aria-invalid` on the control                                                                           |
| Form submit                         | InlineAlert `danger` at the top of the form or dialog body; fields keep their values                                                                        |
| Section or page data failed to load | InlineAlert `danger` in place of the content, with "Retry"                                                                                                  |
| Row (a source failing)              | StatusBadge `danger` on the row; full InlineAlert on the detail page                                                                                        |
| Chat turn                           | Error turn (4.15)                                                                                                                                           |
| Whole page (404, 403, 500)          | `app/error-page.svelte`: centred like EmptyState `page`, title "Page not found" / "You don't have access" / "Something went wrong", one button back to Home |

Rules: the title is a plain sentence about what failed ("Couldn't reach GitHub"). The description says what to do. Raw payloads, stack traces and status codes only ever appear under "Details". Never print a Python dict or JSON in the main message.

### 4.13 Tooltip and Menu

**Tooltip** (`ui/tooltip`): inverted for contrast, `bg-foreground text-background rounded-md px-2 py-1 text-xs`, delay 400ms, no arrow. Required on every icon-only button. Holds a label or one short sentence; never interactive content and never the only place important information lives (except a full timestamp or a full truncated name).

**Menu** (`ui/dropdown-menu`): `min-w-40 rounded-lg border bg-popover p-1 shadow-md`. Item `h-8 px-2 gap-2 rounded-md text-sm cursor-pointer`, hover and focus `bg-accent`. Leading icon `size-4 text-muted-foreground` optional but all-or-none within a menu. Destructive item is last, after a separator, in `text-danger-foreground` with `focus:bg-danger`. Shortcut hints right-aligned (`ml-auto pl-6`) in `text-xs text-faint-foreground`. Group label `px-2 py-1.5 text-xs font-medium text-faint-foreground`. Separator `-mx-1 my-1 h-px bg-border`.

Do: put the second and later row actions in a Menu.
Don't: no menu with one item (make it a button). No nested submenus deeper than one level.

### 4.14 Avatar

`ui/avatar`. Sizes: `size-6` (inline in tables and mentions), `size-7` (sidebar user menu), `size-8` (people lists), `size-16` (profile and person detail). `rounded-full`.

- Image when available; otherwise initials (max 2) in `text-xs font-medium` (`text-lg` at `size-16`) on `bg-accent text-muted-foreground` (6.2:1 light, 5.5:1 dark). Not `bg-muted`: see the fill rule in 2.1.
- No per-user generated colours and no blue fill; avatars are neutral.
- No presence or status dot on avatars.
- Groups and org units use a square tile, `size-6 rounded-md bg-accent text-muted-foreground`, with a `Users` or `Building2` icon (`size-4`), so people and units are distinguishable at a glance.

### 4.15 Chat message

Column: `max-w-3xl px-6`, turns `space-y-8`, with `pt-6 pb-8` around the list of turns.

**User message**: right-aligned, `flex flex-col items-end gap-2`. Attachments render as Chips above the bubble. Bubble: `max-w-xl rounded-xl bg-muted px-4 py-2.5 text-base leading-7` (`py-2.5` is the one use of that step, see 2.3). Hover reveals `icon-sm` ghost actions below, right-aligned: Copy, Edit.

**Assistant message**: no bubble, no avatar, full column width, blocks `space-y-4`. Order: tool-call row (4.16), prose, sources row, footer.

- Prose: `prose` with `text-base leading-7`, blocks `space-y-4`, headings capped at `text-lg font-semibold`, `strong` in `font-semibold`, links `text-link underline underline-offset-2`, lists `pl-6 space-y-1` with markers in `text-muted-foreground`.
- Inline code: `rounded-sm bg-muted px-1 py-0.5 font-mono`, with the typography plugin's backtick pseudo-elements disabled.
- Code block: `rounded-lg border bg-card overflow-hidden`, header `h-9 pl-3 pr-1 border-b text-xs text-muted-foreground` with language left and an `icon-sm` ghost copy button right, body `p-4 font-mono text-sm overflow-x-auto`.
- Tables in prose: the DataTable cell styles, horizontally scrollable.
- **Citation chip** (`app/citation-chip.svelte`): `inline-flex h-5 items-center gap-1 rounded-sm bg-muted px-1.5 text-xs text-muted-foreground whitespace-nowrap align-middle cursor-pointer`, hover `bg-accent text-foreground`. Source logo `size-3` plus a short title ("LLP Agreement Notarized 1.pdf · My Drive"). No superscript numbers. Hover opens the existing reflink hover card; click opens the source. It is used inline, directly after the claim it supports, and in the sources row.
- **Sources row**: the list of sources for an answer is a row of citation chips, not a ListRow list, which is too heavy inside a message. `flex flex-wrap items-center gap-1.5`, led by the label "Sources" in `text-xs text-muted-foreground mr-1`. One chip per distinct source, in order of first use. Hidden when the answer cites nothing. More than six sources: show five, then a chip-styled "+3 more" button that expands the row in place.
- Footer, `mt-3 -ml-2 flex items-center gap-1` (the negative margin lines the first icon up with the text edge): `icon-sm` ghost buttons Copy, Good response, Bad response, Retry, then the model name as `text-xs text-faint-foreground ml-2`. Always visible on the last message, on hover for earlier ones. The centred model pill above the first message is removed.

**Streaming**: text appears in place; sources row and footer hidden until done; the Composer's send button becomes Stop.

**Error turn**: an InlineAlert `danger` in the assistant position with a plain title ("The model provider rejected the request"), a description with the cause when known ("The Google Gemini account is out of credits. Add credits or pick another model."), a "Retry" button, and an extras row with "Details" (the raw payload) and an admin-only "Open AI providers" link. No copy, rating or share actions on an error.

**Widgets and artifacts** rendered inline are specified in 4c.3.

Do: keep the assistant side chrome-free.
Don't: no avatar column, no coloured bubbles, no timestamps on every message (show on hover via Tooltip).

### 4.16 Tool-call row

File: existing `tool-calls-group.svelte`, restyled.

Collapsed (default once the turn finishes): a single disclosure line, `inline-flex h-8 items-center gap-1.5 text-sm text-muted-foreground cursor-pointer hover:text-foreground`: "Worked for 39s" then `ChevronDown size-4`. While running: `LoaderCircle animate-spin size-4` plus the current step in present tense ("Searching Confluence...").

Expanded: a vertical list with a `border-l border-border ml-2 pl-4 space-y-1`. Each step is one row, `min-h-8 flex items-center gap-2 text-sm text-muted-foreground`:

```
[tool icon size-4 muted]  Verb + object, sentence case      [duration, text-xs faint, tabular-nums]
```

- Label is human, not the function name: "Searched Slack for "launch plan"", "Read 3 files", "Ran Python". Grouped calls collapse to a count and do not repeat the noun (as shipped in #623).
- A step with output is itself a disclosure; its body is `rounded-lg bg-muted p-3 font-mono text-xs max-h-64 overflow-auto`.
- Failed step: icon `TriangleAlert text-danger-foreground`, label in `text-foreground`, error text in the body. The group label becomes "Worked for 39s · 1 step failed".
- **Approval** (`tool-approval-card.svelte`): the one case that uses a card, because it blocks the turn. `rounded-xl border bg-card p-4`: title "Omni wants to create a Confluence page" in `font-medium`, the arguments as a DescriptionList (`mt-3`), then "Deny" (`outline`) and "Allow" (`default`), right-aligned at `mt-4` with `gap-2`. After the decision it collapses into a normal step row ("Created Confluence page · approved").

Don't: no raw JSON arguments in the collapsed row. No coloured status per step. No dots for running/done.

### 4.17 Composer

One component for Home, chat follow-up and project chat (today `user-input.svelte` and `project-chat-input.svelte` differ).

Anatomy: `rounded-2xl border border-input bg-card shadow-sm focus-within:border-ring`, `p-2`, `min-h-28`. The text sits inset a further `px-1.5 pt-1` so the placeholder and the round Attach button look evenly spaced from the edge.

```
[attachment chips, if any]
[text: text-base leading-6, min-h-12, max-h-60, no border, placeholder text-faint-foreground]
[ + attach ] [ tools/sources ]                         [ model picker ] [ send ]
```

- Attachment chips, when present: `flex flex-wrap gap-2`, above the text.
- Bottom row `h-8 mt-auto flex items-center gap-1 pr-10`. Left: the Attach button, a `size-8 rounded-full bg-muted` circle 8px from the left and bottom edges. Right: model picker as a `ghost sm` button in `text-muted-foreground` with `ChevronDown` ("Auto" or the model name).
- Send is absolutely positioned `absolute right-2 bottom-2`, so it rides the bottom edge while the shell changes height: `size-8 rounded-md bg-primary text-primary-foreground`, `ArrowUp` icon. Disabled (`opacity-40`) when empty. While streaming it becomes Stop (`Square` icon, same size, `bg-foreground text-background`).
- Mode switch: on Home and the Search page only, never in a chat or a project composer. A `radiogroup` ("Input mode") above the composer: two `h-8 rounded-md px-3 text-sm font-medium` buttons, "Chat" (`MessageCircle`) and "Search" (`Search`), `mb-3` and centred on Home, `mb-2` and left-aligned on the Search page. Selected is `bg-accent text-foreground`; arrow keys move between them. The choice persists as `inputMode`. Ctrl/Cmd+K stays with the command palette.
- Search bar state: the same shell morphs to a single line, `h-12`, still `rounded-2xl`. A `size-4 text-muted-foreground` `Search` icon leads, the placeholder is "Search for anything", the text never wraps, and Send shows `ArrowRight` with `aria-label="Search"`. Attach, the model picker, upload chips and the @-mention popover are hidden with `opacity-0 invisible inert` (never unmounted, so nothing pops). Enter submits. Multi-line text is joined into one line, and the line breaks come back if the user returns to chat without editing. Pending uploads stay and reappear in chat. The recent-searches popover opens only after the morph ends. With reduced motion the swap is instant.
- Home keeps the composer in a `min-h-28` slot so the greeting and the switch do not move when the bar shrinks; the suggestion Chips follow with a `-translate-y-16` transform.
- The model picker is present in every chat Composer instance.
- Placeholder: "Ask anything" on Home, "Reply..." in a chat.
- Keys: `Enter` sends, `Shift+Enter` newline, `Esc` stops generation, `/` focuses the Composer from anywhere.
- In a chat the Composer is sticky at the bottom of the column with `pb-4`, and a `h-6 bg-gradient-to-t from-background to-transparent` mask sits above it. The scroll-to-bottom button (`size-8 rounded-full border bg-popover shadow-md`) floats centred `bottom-full mb-3`, above the mask, never over text.
- Home: the chat column is vertically centred in the area below the (empty) TopBar, with `pb-14` so the block is centred on the whole main area. Greeting in the Hero role, centred, `mb-8`, led by the `size-8` Omni mark (decorative, inside the `h1`, `gap-3`), time-aware ("Good morning, Alex"); then the Composer; then up to four suggestion Chips built from connected sources, centred, `mt-4`, each led by the source's `size-4` logo.
- Queued messages render above the Composer as rows, `flex items-center gap-2 rounded-lg bg-chat-queued-message px-3 py-2 mb-2 text-sm`, text truncated, with an `icon-sm` ghost remove button.

Don't: no ring on focus, no second border inside the box, no legend or widget content bleeding into it (give the sticky wrapper `bg-background` and its own stacking context).

### 4.18 Search result

Page: PageContainer `wide`, no TopBar, and no visible title: the PageHeader is rendered with `titleHidden`, so the `h1` "Search" exists for screen readers and the search field is the first thing on the page, 32px from the top like every other page's title. Then:

1. Search field, `h-10`, standard radius, `aria-label="Search everything"`.
2. Filter Chips, `mt-3`: "All", then one per source with its logo. Each ends with its result count ("All 7").
3. Result count as Meta, `mt-4`: "7 results · Showing results you have access to".
4. Results list, `mt-1`.

Result item (`search-result-item.svelte`), `py-4`, separated by `divide-y divide-border`:

```
[source logo size-4]  Source · Breadcrumb path                    (text-xs text-muted-foreground, truncate, gap-1.5)
Title                                                             (mt-1, text-base font-medium text-foreground, hover:underline)
Snippet, max 2 lines                                              (mt-1, text-sm text-muted-foreground, line-clamp-2)
Author · Updated 3 days ago                                       (mt-1.5, text-xs text-faint-foreground)
```

- Matched terms in the snippet: `text-foreground font-medium`. No background highlight.
- The title is the link; visited state is not styled.
- Source-specific metadata (Gmail sender, Jira status, Slack channel) goes in the last meta line as plain text, never as coloured badges.
- AI answer above results: specified in 4c.2.
- States: loading is ListSkeleton (never "Searching..."); no results is EmptyState `page` kind "No results"; before a query the page shows only the field and recent searches as ListRows under a Section titled "Recent searches".

Don't: no `text-blue-700` titles, no pill search bar, no right-hand filter column.

### 4.19 Stat tile, provider card and chart

The three places a card or a chart is the right answer. All are level 1 (2.5): `rounded-xl border border-border bg-card`, no shadow.

**Stat tile** (`app/stat-tile.svelte`): `p-4`. Label `text-sm text-muted-foreground`, value below at `mt-1` in the Stat value role. Tiles sit in `grid grid-cols-3 gap-4`. No icon, no trend arrow, no colour.

**Provider card**: `p-6`. Head `flex items-start gap-3`: logo `size-6`, then name (`text-sm font-medium`, with `gap-2` to a StatusBadge when there is an exception) over a one-line description (`text-sm text-muted-foreground`), then a `MoreHorizontal` `icon-sm` ghost button. Foot `mt-4 flex items-center justify-between`: a `link` on the left ("View 4 models") and one `outline sm` button on the right ("Add model"). Cards sit in `grid grid-cols-2 gap-4`. A failing provider carries one danger badge "Can't connect"; no red text.

**Chart** (`ui/chart`): flat, inside a Section, never inside a card.

- Plot `h-40`, bars `flex-1` with `gap-1`, `rounded-t-sm`, filled with `--chart-1` in both themes. A second series uses `--chart-2`, and so on in order; never a palette class.
- Horizontal gridlines at each quarter in `border-border`, and a baseline in the same colour.
- A y-axis on the left and an x-axis below (`mt-2`), labels `text-xs text-faint-foreground tabular-nums`.
- Totals under the chart as a legend: `flex flex-wrap gap-4 text-sm text-muted-foreground`, each "Label **value**" with the value in `font-medium text-foreground tabular-nums`.
- States: loading is a `h-40` skeleton; no data is EmptyState `inline` ("No usage yet").

---

## 4b. Enterprise admin patterns (Organization, Directory sync)

These pages are not in this repo. They must be built from the components above with no new primitives.

**Shared rule: directory data is read-only in Omni.** The identity provider is the source of truth. Any value that comes from it is displayed as text, not as a disabled input, and the page states once, in the PageHeader description, where it is managed: "People and units are managed in Okta and updated by directory sync." A `Lock size-3` icon with the Tooltip "Managed by Okta" may follow a value where the user would expect to edit it.

### Organization

PageHeader "Organization", SettingsTabs: "People" and "Units" with counts, then "Org chart". PageContainer `wide`. No PageHeader actions: nothing here is editable.

- **People**: DataTable. Columns: Name (Avatar `size-6` plus name), Title, Unit, Manager, Last synced (only if stale). Toolbar: Search field, a Unit filter Select. Status cell only for exceptions: neutral "No Omni account", neutral "Deactivated". Row click opens a read-only Sheet titled "Person": Avatar `size-16`, name, title, then a DescriptionList (3.6) for email, unit, manager (link), reports (count, link), location, directory ID in `font-mono text-xs`.
- **Units**: a tree rendered as a DataTable with one level of indentation per depth (`pl-6` per level on the name cell) and a `ChevronRight`/`ChevronDown` disclosure. Columns: Unit, Head, People (right-aligned). No drag handles.
- **Org chart**: read-only. A pannable, zoomable canvas inside a `rounded-lg border border-border overflow-hidden` frame that fills the remaining height (PageContainer `fill`). The frame has no background of its own: it is a border on the canvas, like the table container, because `bg-card` equals the nodes' `bg-popover` in dark and the nodes would lose their edge. Node: `w-52 flex items-center gap-2 rounded-lg border bg-popover px-3 py-2`, Avatar `size-8`, name `text-sm font-medium`, title `text-xs text-muted-foreground`, report count in `text-xs text-faint-foreground`, each truncated to one line. `w-52` is the narrowest width at which common titles fit. Node positions and connector paths are computed layout coordinates, not spacing, and are exempt from the scale. Connectors are 1px in the `border` colour, orthogonal. Controls bottom-right (`right-4 bottom-4`): zoom in, zoom out, fit, as one vertical group, `rounded-md border border-input bg-background overflow-hidden` with `size-8` buttons divided by `border-input` and `hover:bg-accent`. A Search field top-left (`left-4 top-4`, `w-64`, `bg-background`) centres the canvas on a person. Clicking a node opens the same person Sheet. **No add, edit, delete, drag or reparent affordances, no context menu, no hover edit icons.** Node hover is `bg-accent` only.
- Empty: EmptyState "No directory connected", action "Set up directory sync" linking to that page.

### Directory sync

PageHeader "Directory sync", description naming the provider, actions: "Sync now" (`outline`, loading state while running). PageContainer `narrow`.

- A StatusBadge sits next to the title only when not healthy: info "Syncing", warning "Needs reconnect", danger "Sync failed", neutral "Paused".
- Section "Connection": SettingRows for Provider (logo plus name), Tenant or domain, Connected by, Schedule (Select: every hour / 6 hours / day), and an "Enabled" Switch. Editing credentials opens a Sheet.
- Section "Last sync": a DescriptionList, not stat cards: Finished ("12 min ago"), Duration, People (added / updated / removed as "3 added · 12 updated · 0 removed"), Units. On failure the Section starts with an InlineAlert `danger` with the cause, "Retry", and Details.
- Section "Attribute mapping": a two-column read-only table (Omni field, directory attribute in `font-mono`).
- Section "History": DataTable of runs. Columns: Started, Duration, Result, Changes. Result is plain text "Completed" for success and a StatusBadge for "Failed" or "Partial". Row click opens a Sheet with the run log in `font-mono text-xs`.
- "Danger zone": "Disconnect directory", `destructive-outline`, ConfirmDialog with `typeToConfirm` and a description of what happens to existing people records.

---

## 4c. Pages and elements specified, not mocked

Everything in this section is **specified, not mocked**. Each spec uses only the components and tokens above; none adds a primitive. If building one of these seems to need something new, the system is changed first (principle 1). Split panes are in 3.7 and carry the same status.

### 4c.1 Command palette

Opened by `⌘K`, by "Search" in the sidebar, and closed by `Esc` or `⌘K` again.

- **Layout**: `ui/command` inside a Dialog `lg` with no padding, placed in the upper third of the viewport (set once inside the `ui/command` dialog wrapper). Input row `h-12 px-4 border-b`: `Search size-4 text-muted-foreground`, then a borderless `text-base` input. List `max-h-80 overflow-y-auto p-1`.
- **Components**: groups use the Menu group label; items use the Menu item (`h-8 px-2 gap-2 rounded-md`), with the keyboard-selected item in `bg-accent`. Leading icon `size-4`, or a source logo `size-4`. Trailing meta (project name, relative date, shortcut) is `text-xs text-muted-foreground`, since it can sit on `bg-accent`.
- **Groups, in order**: "Actions" (New chat, New project, Settings; for admins, Add source), "Chats", "Projects", "Skills". With a query, the last item is always "Search everything for "launch plan"", which opens the search page.
- **States**: no query shows Actions and the five most recent chats. Loading shows three `h-8` skeleton rows after 150ms. No matches shows "No matches" (`py-6 text-center text-sm text-muted-foreground`) above the "Search everything" item. A failed lookup shows one row, "Couldn't load results", with a `link` "Retry".
- **Copy**: placeholder "Search chats, projects and skills". Keys: arrows move, `Enter` opens, `Esc` closes.

### 4c.2 AI answer above search results

- **Layout**: a Section titled "Answer" between the result count and the results list, `mt-4` below the count and `space-y-8` above the list. No card, no tinted background.
- **Components**: chat prose (4.15) capped at `max-w-3xl`, inline citation chips, a sources row, then one `link`, "Continue in chat", which opens a chat seeded with the query and the answer.
- **States**: while generating, a ProseSkeleton of four lines under the title, then text streams in as in chat. If the answer fails, the Section is replaced by an InlineAlert `danger` ("Couldn't generate an answer") with "Retry"; results below are unaffected. If no model is configured, or the mode is keyword-only, the Section is not rendered at all.
- **Copy**: title "Answer". No "AI-generated" badge; the model name follows the sources row in `text-xs text-faint-foreground`.

### 4c.3 Inline chat widgets and artifacts

Charts, tables and model-generated widgets rendered inside an assistant message.

- **Layout**: `rounded-xl border bg-card p-4`, full column width, placed in the message's `space-y-4` flow, never overlapping the Composer. Content taller than `max-h-96` scrolls inside the card.
- **Components**: optional header row `mb-3 flex items-center justify-between`: title `text-sm font-medium` left; `icon-sm` ghost buttons right (Expand, which opens the split pane of 3.7; Download where it applies). Charts follow 4.19. Tables use the DataTable cell styles without the outer container. Buttons inside a widget are `outline sm`, with at most one `default sm`.
- **Tokens only**: widget content uses the type scale, the spacing scale and `--chart-1` to `--chart-5`. Generated markup is checked for colour literals before it is rendered.
- **States**: loading is a `h-40` skeleton inside the card. A widget that fails to render is an InlineAlert `danger` inside the card ("Couldn't display this widget") with Details. An artifact card that opens in the split pane is a single row: file icon, name in `text-sm font-medium`, type as Meta, and a `ChevronRight`.

### 4c.4 Sources: OAuth apps tab

- **Layout**: PageHeader "Sources" (unchanged), this tab selected; the PageHeader primary button becomes "Add OAuth app". One Section, "OAuth apps", description "Client credentials that let people connect their own accounts."
- **Components**: DataTable. Columns: App (logo `size-5` plus name), Client ID (`font-mono text-xs text-muted-foreground`, truncated), Connections (count, right-aligned), Added (date), row menu (Edit, Delete). Row click opens a Sheet titled with the app name: redirect URI as a CopyField, Client ID, Client secret as a secret input with "Replace", scopes as a DescriptionList; footer "Cancel", "Save changes". "Add OAuth app" opens the same Sheet with numbered Sections ("1. Register the app", "2. Paste credentials") and the footer "Cancel", "Add OAuth app".
- **States**: loading TableSkeleton; empty is EmptyState `inline` in the table body ("No OAuth apps", "Add one so people can connect their own accounts."); load error is an InlineAlert above the table. Delete opens a ConfirmDialog: "Delete OAuth app "Google"?", "12 people lose their Google connection. This cannot be undone.", confirm "Delete OAuth app".

### 4c.5 Sources: MCP servers tab

- **Layout**: PageHeader "Sources", this tab selected; primary button "Add MCP server". One Section, "Connected servers".
- **Components**: ListRow list. Row: `Server size-5 text-muted-foreground`, name, meta "12 tools · mcp.example.com", StatusBadge only for exceptions ("Can't connect", "Needs reconnect", "Paused"), chevron. The row opens a detail page built like the source detail page: back link "Sources", Section "Connection" (server URL as a CopyField, authentication as text), Section "Tools" (ListRows, each with a labelled Switch), then a Danger zone with "Delete MCP server".
- **Add flow**: a Sheet "Add MCP server" with Fields Name, Server URL (placeholder "https://mcp.example.com/sse") and Authentication (segmented control: "None", "API key", "OAuth"), then the matching secret Field. Footer: "Test connection" on the left, "Cancel", "Add MCP server".
- **States**: loading ListSkeleton; empty is EmptyState `page` ("Give Omni more tools", "Add a remote MCP server to make its tools available in chat.", button "Add MCP server" in `outline`, since the header has the primary); load error is an InlineAlert in place of the list.

### 4c.6 AI providers: Embeddings tab

- **Layout**: PageHeader "AI providers" (unchanged), this tab selected; primary button "Connect provider". Same two Sections as the Models tab.
- **Components**: Section "Embedding model": SettingRows for Model (a Select of the connected providers' embedding models) and Dimensions (text with a `Lock size-3` and the Tooltip "Set by the model"). Section "Providers": provider cards (4.19); the one in use carries a neutral "Current" badge.
- **States**: no provider connected replaces both Sections with EmptyState `page` ("No embedding provider connected", "Search uses keywords only until one is connected."; admins get "Connect provider" in `outline`). Changing the model opens a ConfirmDialog: "Switch embedding model?", "Omni re-embeds all 1,271 documents. Semantic search is limited until this finishes.", confirm "Switch model". While re-embedding, the Model row shows an info StatusBadge "Indexing" and the description reads "340 of 1,271 documents". A failing provider shows an InlineAlert at the top of the tab and one "Can't connect" badge on its card, as on the Models tab.

### 4c.7 AI providers: Web search tab

- **Layout**: PageHeader "AI providers", this tab selected; no primary button (the catalog rows carry the action).
- **Components**: Section "Web search": SettingRows for "Allow web search" (Switch; description "Lets Omni search the web when your sources don't have the answer.") and "Provider" (Select; shown when more than one is connected). Section "Providers": a ListRow catalog. An unconnected row ends with "Connect" (`outline sm`), which opens a Dialog `sm` titled "Connect Tavily" with one secret Field "API key", and the footer "Cancel", "Connect". A connected row has a row menu (Edit, Disconnect) and, if it is the one in use, a neutral "Current" badge.
- **States**: with no provider connected, the "Allow web search" control is replaced by the text "Connect a provider first" (5.6). Loading ListSkeleton. A rejected key shows an InlineAlert `danger` in the Dialog body. Disconnecting the provider in use opens a ConfirmDialog: "Disconnect Tavily?", "Omni can no longer search the web until another provider is connected."

### 4c.8 Connections, Email, Document conversion

**Connections** (`/settings/integrations`, personal). PageContainer `narrow`.

- **Layout**: PageHeader "Connections", description "Your own accounts in other apps. Omni uses them to act as you." No tabs, no header action.
- **Components**: Section "Your connections": ListRows with logo, app name, meta "alex@example.com · Connected May 3, 2026", a row menu (Reconnect, Disconnect). A connection that has expired adds a warning StatusBadge "Needs reconnect" and a trailing `outline sm` "Reconnect". Section "Available": catalog rows ending in "Connect", which starts the app's OAuth flow.
- **States**: loading ListSkeleton. No connections: EmptyState `inline` in the first Section ("No connections yet"). No OAuth apps registered: the "Available" Section shows EmptyState `inline`, "No apps to connect", with "Ask an admin to set this up." for members and a `link` "Add OAuth app" for admins. Returning from OAuth: Toast "Google connected", or an InlineAlert `danger` at the top ("Couldn't connect Google") with Details. Disconnect opens a ConfirmDialog: "Disconnect Google?", "Omni can no longer act as you in Google. Indexed data is not affected.", confirm "Disconnect".

**Email** (admin). PageContainer `narrow`.

- **Layout**: PageHeader "Email", description "How Omni sends invitations and sign-in links."
- **Components**: Section "Provider": a form with a Provider Select, then that provider's Fields (SMTP: Host, placeholder "smtp.example.com"; Port, "587"; Username; Password as a secret input; a "Use TLS" Switch row) and "From address" (placeholder "Omni <noreply@example.com>"). Explicit save through the save bar, with "Send test email" as the `outline` button beside "Save changes"; its result is an InlineAlert (`info` "Test email sent to alex@example.com", or `danger` with Details).
- **States**: not configured: an InlineAlert `info` above the form, "Email isn't set up. Invitations and sign-in links can't be sent." Values set by environment variables are text with a `Lock` (5.6). Loading is a skeleton of the form.

**Document conversion** (admin). PageContainer `narrow`.

- **Layout**: PageHeader "Document conversion", description "How Omni turns PDFs, slides and scans into text it can search." No coloured icon tile.
- **Components**: Section "Extraction": SettingRows for "Extraction quality" (segmented control: "Fast", "Balanced", "Best") and "Use AI extraction" (Switch; description "Reads scans and complex layouts with a model. Slower and uses tokens."). Section "Providers": a ListRow catalog; unconnected rows end in "Connect", the one in use carries a neutral "Current" badge, connected rows have a row menu (Edit, Disconnect).
- **States**: with no provider connected, "Use AI extraction" is replaced by the text "Connect a provider first". Loading ListSkeleton. A failing provider carries a danger badge "Can't connect", with the detail in an InlineAlert at the top of the page.

### 4c.9 AuthShell pages

All use 3.8. Each has one `h1`, one sentence, and at most one form.

| Page                    | Title                         | Description                                                               | Body                                                                                                | Footer                             |
| ----------------------- | ----------------------------- | ------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------- | ---------------------------------- |
| Sign up                 | "Create your account"         | "Use your work email."                                                    | Fields Email, Password (help: "At least 8 characters."), Confirm password; primary "Create account" | "Already have an account? Sign in" |
| First-run sign up       | "Create the admin account"    | "This account sets up Omni for your organization."                        | Same fields; primary "Create account"                                                               | none                               |
| Request a sign-in link  | "Sign in with email"          | "Omni emails you a link that signs you in."                               | Field Email; primary "Email me a link"                                                              | "Use a password instead"           |
| Link sent               | "Check your email"            | "Omni sent a sign-in link to alex@example.com. It expires in 15 minutes." | `outline lg` "Send again" (disabled with a countdown for 60s)                                       | "Use a different email"            |
| Link expired or invalid | "This link has expired"       | "Sign-in links work once and expire after 15 minutes."                    | primary "Email me a new link"                                                                       | "Back to sign in"                  |
| Pending                 | "You're waiting for approval" | "An admin needs to approve your account before you can use Omni."         | `outline lg` "Sign out"                                                                             | none                               |
| Suspended               | "Your account is suspended"   | "Ask an admin to restore your access."                                    | `outline lg` "Sign out"                                                                             | none                               |

- **States**: field errors below the field; a failed submit is an InlineAlert `danger` between the description and the form, with the fields keeping their values; the button shows its loading state. Single sign-on buttons ("Sign in with Google") are `outline lg` full width above the form, separated from it by `space-y-4`, with no "or" divider rule.
- **Copy**: "sign-in link", never "magic link". No tagline under the logo.

### 4c.10 New skill (`/skills/new`)

A page, not a dialog. PageContainer `narrow`.

- **Layout**: PageHeader with back link "Skills" and title "New skill". One form, then the page-level buttons.
- **Components**: Fields Name (placeholder "Weekly status report"), Description (help: "Omni reads this to decide when to use the skill."), Instructions (Textarea in `font-mono`, `min-h-64`, auto-growing), and a SettingRow "Share with everyone" (Switch; admins only; description "Adds the skill to the public library."). Below the form, `mt-6 flex justify-end gap-2`: "Cancel" (`outline`, back to Skills) and "Create skill" (`default`). No save bar: nothing exists to be dirty until the skill is created.
- **States**: validation on blur and on submit (5.5); a failed create is an InlineAlert `danger` at the top of the form; leaving with text entered asks "Discard changes?". On success, go to the skill's page and show the Toast "Skill created". Editing an existing skill uses the same form with the title set to the skill's name and the save bar.

---

## 5. UX language

### 5.1 Glossary

One word per concept. The left column is the only term allowed in UI text.

| Term                             | Meaning                                                                                                                 | Replaces                                                                                     |
| -------------------------------- | ----------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------- |
| **Source**                       | An app an admin has connected so its data is indexed or its actions are available to everyone ("Slack", "Google Drive") | "Integration", "Organization Integrations", "Connector" (as a UI noun), "Data source", "App" |
| **Connection**                   | A user's own account link to an app ("your Google account")                                                             | Personal "Integrations", "Your connections / Apps you can connect" mix                       |
| **Connector**                    | The software that talks to an app. Developer and docs term only; appears in UI only inside error Details and logs       |                                                                                              |
| **OAuth app**                    | Client credentials an admin registers so users can create Connections                                                   | "OAuth client", "OAuth Apps"                                                                 |
| **MCP server**                   | A remote tool server added as a Source                                                                                  | "MCP source", "MCP" alone as a noun                                                          |
| **AI providers**                 | The settings section. Tabs: "Models", "Embeddings", "Web search"                                                        | "LLM Providers", "Embedding Providers", "Web Providers" as page titles                       |
| **Model**                        | A specific model from a provider                                                                                        | "LLM" in UI text                                                                             |
| **User**                         | Someone with an Omni account. Settings section "Users". The two roles are "Admin" and "Member"                          | "Member" as a word for a user (tab label), "User" as a role name, "Account"                  |
| **Person / People**              | A directory record (enterprise). May or may not be a User                                                               |                                                                                              |
| **Unit**                         | An org unit from the directory                                                                                          | "Team", "Department", "Group"                                                                |
| **Chat**                         | A conversation with Omni                                                                                                | "Conversation", "Thread", "Session"                                                          |
| **Project**                      | A workspace grouping chats and files                                                                                    |                                                                                              |
| **Skill**                        | A reusable instruction set. Page title "Skills"                                                                         | "Skill Library"                                                                              |
| **Sync**                         | Pulling data from a Source. Verb and noun                                                                               | "Index" as a user-facing verb, "Refresh", "Crawl"                                            |
| **Document**                     | Any indexed item when the specific type is unknown. Use the source's own noun when known ("17 tasks", "7 threads")      | "Record", "Item"                                                                             |
| **Usage**                        | The personal usage page                                                                                                 | "My Usage"                                                                                   |
| **Settings**                     | The whole settings area. A source's own page is its detail page, reached by clicking the row                            | "Settings" as a row action label, "Configuration"                                            |
| **Sign in / Sign out / Sign up** |                                                                                                                         | "Log in", "Login", "Logout"                                                                  |
| **Sign-in link**                 | The emailed link that signs a user in                                                                                   | "Magic link"                                                                                 |

Verbs:

| Verb                         | Use for                                                                                                                                                                                                                                                         |
| ---------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Add**                      | Bringing an existing thing into Omni for everyone: "Add source", "Add user", "Add MCP server", "Add OAuth app", "Add model". On a source catalog row the button is just "Add". A source is always added, never "connected", as a button label                   |
| **New** / **Create**         | Making a thing that did not exist: trigger "New project", confirm "Create project"                                                                                                                                                                              |
| **Connect** / **Disconnect** | A user's own Connection, an AI or web search or document conversion provider, the directory. "Connect provider", "Disconnect directory". Not used on buttons for sources. "Connected" stays available as an adjective ("Connected sources", "Google connected") |
| **Delete**                   | Permanently destroys the object and its data                                                                                                                                                                                                                    |
| **Remove**                   | Takes something out of a set without destroying it ("Remove from project")                                                                                                                                                                                      |
| **Revoke**                   | Invalidates a credential or push source. State label "Revoked"                                                                                                                                                                                                  |
| **Pause** / **Resume**       | Stops and restarts syncing. State label "Paused". Replaces "Disable/Enable" for sources                                                                                                                                                                         |
| **Save changes**             | The one label for form saves. Not "Save Configuration", "Save interval", "Update"                                                                                                                                                                               |

State labels (StatusBadge): Syncing, Indexing, Paused, Sync failed, Needs reconnect, Can't connect, Pending, Invited, Suspended, Revoked, Current, Partial, Failed, No Omni account, Deactivated. "Enabled", "Active", "Healthy", "Configured", "Unhealthy", "Unavailable", "Inactive" are retired.

### 5.2 Copy tone

- **Sentence case everywhere**: titles, buttons, tabs, menu items, table headers, badges. Capitalise only the first word and proper nouns ("Add MCP server", "Sign in with Google").
- **Plain and specific.** Say what the thing is or does. "Choose which Slack channels Omni can read." not "Configure channel-level ingestion settings."
- **Address the user as "you"; the product is "Omni".** Never "we", never "the system", never "the assistant" (it is Omni).
- **No exclamation marks, no "please", no "successfully", no "oops", no emoji.**
- **Buttons are verbs; titles are nouns.** A dialog title matches its trigger; its confirm button names the action and object.
- **Descriptions are one sentence** and add information. Do not restate the title ("Appearance / Current theme: Light" goes).
- **Numbers**: plurals must be correct ("1 document", "2 documents"); thousands separators ("1,271"); relative time under 7 days, absolute after; durations as "39s", "2 min", "1 h 4 min".
- **Punctuation**: full sentences end with a period; labels, titles, buttons and badges do not. Ellipsis only for in-progress text ("Syncing...") and never on buttons that open dialogs.
- **Placeholders are examples** ("acme.atlassian.net"), not instructions and never query syntax.
- **Product name**: "Omni" with the logo. The tagline "Enterprise Search Platform" is retired.

### 5.3 Destructive actions

1. The trigger is never a resting solid red button. It is a `destructive-outline` button in a "Danger zone" Section, or the last item in a row Menu.
2. Every destructive action opens a ConfirmDialog. Native `confirm()` is banned.
3. The dialog names the object, states the consequence with real numbers where known, and says whether it can be undone.
4. Type-to-confirm when indexed data or a user account is destroyed.
5. If the action is cheaply reversible (remove a chat from a project, unstar), skip the dialog and show a Toast with "Undo" instead.
6. After success: close, navigate to the parent list if the object's page no longer exists, Toast "Source deleted".
7. Prefer the reversible option and offer it in the dialog description: "To stop syncing without deleting data, pause the source instead."

### 5.4 Empty, loading, error

Every data view implements all four states; reviewers check for them.

| State            | Pattern                                     | Copy shape                                                       |
| ---------------- | ------------------------------------------- | ---------------------------------------------------------------- |
| Loading          | Skeleton matching the layout, after 150ms   | none                                                             |
| Empty, first use | EmptyState `page`                           | Title: the benefit. Description: one sentence. One create button |
| Empty, filtered  | EmptyState `inline`                         | "No results for "x"" plus "Clear search"                         |
| Error            | InlineAlert `danger` with Retry and Details | Title: what failed. Description: what to do                      |

Error copy formula: **what happened** + **why, if known** + **what to do**. "Couldn't sync GitHub. The access token has expired. Reconnect to resume syncing." Never blame the user, never show a code as the message, never say only "Something went wrong" when the cause is known.

### 5.5 Forms and validation

- **Two save models, never mixed within a Section.**
  - _Immediate_: Switches, Selects and segmented controls in SettingRows save on change and confirm with a "Saved" Toast. A Section of such rows may say so once in its description ("Changes save as you make them."). On failure the control reverts and an error Toast with "Retry" appears.
  - _Explicit_: text fields and multi-field forms. On a page, a sticky save bar appears only when the form is dirty: `sticky bottom-4 rounded-lg border bg-popover shadow-sm px-4 py-3`, "Unsaved changes" left, "Discard" (`ghost`) and "Save changes" (`default`) right. In a Dialog or Sheet, the footer buttons do this job. No per-section Save buttons and no permanently visible disabled Save.
- **Validation timing**: validate a field on blur and on submit, never on each keystroke. After an error is shown, re-validate on change so it clears as soon as it is fixed.
- **Messages**: below the field, state the rule and the fix: "Enter a URL starting with https://". Not "Invalid input".
- **On submit failure**: focus the first invalid field; server errors go in an InlineAlert at the top of the form; all entered values are kept.
- **Submit button** is enabled by default and validates on click. It is disabled only while submitting.
- **Test before save** for credentials: a "Test connection" `outline` button, at the left end of a Sheet footer or beside "Save changes" in the save bar, result shown as an InlineAlert (`info` on success with the detail found, `danger` on failure).
- **Navigation with unsaved changes** asks "Discard changes?" via ConfirmDialog.
- **Multi-step setup** (connector setup): numbered steps as Sections inside a Sheet or page ("1. Register the app", "2. Paste credentials"), reference values in CopyFields, sticky footer with the primary action.

### 5.6 Permissions

- **Hide what a user can never use.** Members do not see the Admin group in the settings sidebar or admin-only actions.
- **Explain what is visible but unavailable.** If a member can see a thing but not change it, the control is replaced by its value as text, with one line at the top of the Section: "Only admins can change these settings." Do not show rows of disabled inputs.
- **Managed values** (from the directory, from environment variables, from a license): text plus `Lock size-3` and a Tooltip naming who manages it ("Set by the LLM_MODEL environment variable").
- **Admin-only links in shared surfaces** (chat error "Open AI providers") render only for admins; members get "Ask an admin to check the AI provider settings."
- **Roles** are shown as plain text ("Admin", "Member"), not badges, except the user's own role in the sidebar footer meta line.
- **Access states** (pending approval, suspended) use AuthShell with a title, one sentence and "Sign out".
- **Source permissions**: when results are limited by the user's access in the source app, say so once near the result count ("Showing results you have access to"), not per item.
- **403 page**: "You don't have access to this page", a sentence, and a button to Home. Never a blank page or a redirect loop.

---

## 6. Implementation mapping

### 6.1 Tokens: `web/src/app.css`

| Change                                    | Detail                                                                                                                                                                     |
| ----------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Replace `:root` values                    | With the light block in 2.1                                                                                                                                                |
| Delete `.dark { ... }` values             | Lines 52 to 92 (legacy navy). Keep the logo-swap rules that key off `.dark`                                                                                                |
| Replace `:root[data-theme='dark']` values | With the dark block in 2.1                                                                                                                                                 |
| Add tokens                                | `--faint-foreground`, `--link`, `--info`, `--info-foreground`, `--danger`, `--danger-foreground` in both themes                                                            |
| Add to `@theme inline`                    | `--color-faint-foreground`, `--color-link`, `--color-info`, `--color-info-foreground`, `--color-danger`, `--color-danger-foreground`, `--font-mono`, `--ease-standard`     |
| Add to `@layer base`                      | `prefers-reduced-motion` rule; `button, [role='button'] { cursor: pointer }` as a safety net; prose overrides: `.prose code::before, .prose code::after { content: none }` |
| Keep                                      | `--radius: 0.625rem`, radius mapping, Inter import, `@custom-variant dark`                                                                                                 |

`web/components.json` keeps `baseColor: slate`; it only affects newly generated primitives, whose colours come from these tokens anyway.

### 6.2 Primitives to edit: `web/src/lib/components/ui/`

| File                          | Change                                                                                                                                                                                                               |
| ----------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --- | ------------------------------------------------ |
| `button/button.svelte`        | Remove `shadow-xs`; `transition-all` to `transition-colors duration-150`; `ring-[3px]` to the 2.6 ring; drop `dark:` overrides; remove `secondary`; add `destructive-outline`; `lg` to `h-10 px-4`; remove `icon-lg` |
| `badge/index.ts`              | Single variant per 4.8; `rounded-full` to `rounded-sm`; `font-semibold` to `font-medium`                                                                                                                             |
| `input`, `textarea`, `select` | Remove `shadow-xs`; focus per 2.6; `placeholder:text-faint-foreground`; drop `dark:bg-input/30`                                                                                                                      |
| `dialog`, `alert-dialog`      | `rounded-xl`, `bg-popover`, size prop `sm                                                                                                                                                                            | md  | lg`, fixed header and footer with scrolling body |
| `sheet`                       | `sm:max-w-xl`, `border-l`, header/body/footer structure, footer start slot                                                                                                                                           |
| `toggle-group`                | Segmented control style per 4.2                                                                                                                                                                                      |
| `skeleton`                    | `bg-accent`                                                                                                                                                                                                          |
| `switch`, `checkbox`          | Thumb, track and checked colours per 4.2; drop `shadow-xs`                                                                                                                                                           |
| `command`                     | Dialog wrapper, input row and item styles per 4c.1                                                                                                                                                                   |
| `resizable`                   | Handle colours per 3.7                                                                                                                                                                                               |
| `chart`                       | Axis, gridline and series colours per 4.19                                                                                                                                                                           |
| `table`                       | Header and row heights and cell classes per 4.5                                                                                                                                                                      |
| `tabs`                        | Add the underline `line` style used by SettingsTabs                                                                                                                                                                  |
| `tooltip`                     | Inverted style, 400ms delay                                                                                                                                                                                          |
| `dropdown-menu`               | Item height, radius, destructive item style                                                                                                                                                                          |
| `sonner`                      | Position bottom-right, popover styling, 4s default                                                                                                                                                                   |
| `avatar`                      | Neutral fallback on `bg-accent`                                                                                                                                                                                      |
| `card`                        | `rounded-xl`, no shadow                                                                                                                                                                                              |
| `sidebar/*`                   | Flush variant only for both shells; item `h-8`; hover `bg-sidebar-accent/60`, active `bg-sidebar-accent`                                                                                                             |

### 6.3 New components: `web/src/lib/components/app/`

| Group                    | Files                                                                                                                                                                                                                                       |
| ------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Shell and layout         | `top-bar.svelte` (chat pages only), `page-container.svelte`, `page-header.svelte`, `settings-tabs.svelte`, `section.svelte`, `setting-row.svelte`, `description-list.svelte`, `split-pane.svelte`, `auth-shell.svelte`, `error-page.svelte` |
| Lists and tables         | `list.svelte`, `list-row.svelte`, `data-table.svelte`, `stat-tile.svelte`                                                                                                                                                                   |
| Forms                    | `field.svelte`, `copy-field.svelte`, `save-bar.svelte`, `confirm-dialog.svelte`                                                                                                                                                             |
| Status and feedback      | `status-badge.svelte`, `inline-alert.svelte`, `empty-state.svelte`, `skeletons/{list,table,prose}-skeleton.svelte`                                                                                                                          |
| Tokens you click or cite | `chip.svelte`, `citation-chip.svelte`                                                                                                                                                                                                       |
| Identity                 | `unit-tile.svelte`, `source-logo.svelte` (picks the dark file or `currentColor`, 7.4)                                                                                                                                                       |
| Chat                     | `composer.svelte`, `command-palette.svelte`                                                                                                                                                                                                 |

The segmented control is not an `app/` component; it is `ui/toggle-group` restyled (6.2). The provider card stays in `components/providers/` and is built on `ui/card`.

Each exports typed props (no `any`), takes snippets for slots, and ships with an SSR test next to it, following `tool-calls-group.ssr.test.ts`.

The enterprise repo imports these from `$lib/components/app` and adds no layout primitives of its own.

### 6.4 Existing files to migrate

| File                                                                                      | Change                                                                                                                                                                                                                                                                                                      |
| ----------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `components/settings-shell.svelte`                                                        | Flush sidebar treatment, "Settings" back row, groups "Personal", "Admin" and "Enterprise" per 3.2, tabs moved out of the shell into PageHeader via SettingsTabs; labels per glossary ("Connections", "Usage", "OAuth apps", "Document conversion"); an extension point that only adds items to "Enterprise" |
| `routes/(app)/+layout.svelte` and sidebar                                                 | Order and groups per 3.2, no "Recents" label; first-message title fallback; theme toggle into `sidebar-user-menu.svelte`; TopBar rendered on chat routes only, with the collapsed-sidebar toggle per 3.1; "Search" opens the command palette                                                                |
| `components/user-input.svelte`, `project-chat-input.svelte`                               | Merge into `app/composer.svelte`                                                                                                                                                                                                                                                                            |
| `components/tool-calls-group.svelte`, `tool-message.svelte`, `tool-approval-card.svelte`  | Restyle per 4.16                                                                                                                                                                                                                                                                                            |
| `components/markdown-message.svelte`, `ai-response.svelte`, `agent-message.svelte`        | Prose, code, citation chips, sources row, footer, error turn per 4.15; inline widgets per 4c.3                                                                                                                                                                                                              |
| `components/search-results/search-result-item.svelte`, `routes/(app)/search/+page.svelte` | Per 4.18, with the `sr-only` title; AI answer per 4c.2; remove all palette classes                                                                                                                                                                                                                          |
| `components/sources/source-sync-health.svelte`                                            | Becomes a StatusBadge mapping; healthy returns nothing                                                                                                                                                                                                                                                      |
| `components/mcp-tab-content.svelte`, `providers/provider-catalog.svelte`                  | ListRow lists                                                                                                                                                                                                                                                                                               |
| `components/*-connector-setup.svelte`, `*-setup-dialog.svelte`                            | Sheet with numbered Sections, Field, CopyField                                                                                                                                                                                                                                                              |
| `routes/(admin)/admin/settings/*` and `routes/(settings)/settings/*`                      | PageContainer + PageHeader + Section on every page; delete `admin/settings/mcp`                                                                                                                                                                                                                             |
| `admin/settings/llm`, `embeddings`, `web-search`                                          | One PageHeader "AI providers" with SettingsTabs linking the three routes (4c.6, 4c.7)                                                                                                                                                                                                                       |
| `admin/settings/integrations`                                                             | Tabs "Sources", "OAuth apps", "MCP servers" (4.6, 4c.4, 4c.5); catalog buttons read "Add"                                                                                                                                                                                                                   |
| `settings/integrations`, `admin/settings/email`, `admin/settings/document-conversion`     | Per 4c.8                                                                                                                                                                                                                                                                                                    |
| `routes/(app)/skills`                                                                     | "New skill" links to the new `/skills/new` page (4c.10) in place of the dialog                                                                                                                                                                                                                              |
| `lib/utils/icons.ts` and logo assets                                                      | Dark files for two-tone logos, `currentColor` for single-colour ones, served through `app/source-logo.svelte` (7.4)                                                                                                                                                                                         |
| `routes/(public)/*`, `routes/pending`, `routes/suspended`, `(app)/change-password`        | AuthShell with the copy in 4c.9; change password becomes a Profile dialog                                                                                                                                                                                                                                   |
| 27 files calling `confirm()`                                                              | ConfirmDialog                                                                                                                                                                                                                                                                                               |

### 6.5 Enforcement

Add `web/scripts/check-design.sh`, run it from the `lint` script in `web/package.json` (`prettier --check . && eslint . && ./scripts/check-design.sh`) so it runs wherever lint runs in CI. Each rule is a grep over `src/**/*.svelte` (and `.ts` where noted) that must return nothing. Suggested patterns:

| Rule                           | Pattern (ripgrep)                                                                                                                                                                                                                                          | Scope                                                                                                               |
| ------------------------------ | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------- |
| No palette classes             | `\b(text\|bg\|border\|ring\|fill\|stroke\|from\|to\|via\|divide\|outline\|decoration)-(slate\|gray\|zinc\|neutral\|stone\|red\|orange\|amber\|yellow\|lime\|green\|emerald\|teal\|cyan\|sky\|blue\|indigo\|violet\|purple\|fuchsia\|pink\|rose)-\d{2,3}\b` | all `.svelte`, `.ts`                                                                                                |
| No bare black/white fills      | `\b(text\|bg\|border)-(white\|black)\b(?!/)`                                                                                                                                                                                                               | outside `ui/`                                                                                                       |
| No arbitrary px/rem/hex values | `-\[[^\]]*(px\|rem\|#[0-9a-fA-F]{3,8})[^\]]*\]`                                                                                                                                                                                                            | outside `ui/`                                                                                                       |
| No hex or rgb in markup        | `(style=\|class=)[^>]*(#[0-9a-fA-F]{3,8}\b\|rgb\()`                                                                                                                                                                                                        | all `.svelte`                                                                                                       |
| No `dark:` in feature code     | `\bdark:`                                                                                                                                                                                                                                                  | outside `ui/`                                                                                                       |
| No bold                        | `\bfont-(bold\|extrabold\|black)\b`                                                                                                                                                                                                                        | all                                                                                                                 |
| No control shadows             | `\bshadow-xs\b`                                                                                                                                                                                                                                            | all                                                                                                                 |
| No `transition-all`            | `\btransition-all\b`                                                                                                                                                                                                                                       | all                                                                                                                 |
| No native confirm/alert        | `\b(window\.)?(confirm\|alert)\(`                                                                                                                                                                                                                          | `.svelte`, `.ts`                                                                                                    |
| No native select               | `<select\b`                                                                                                                                                                                                                                                | all `.svelte`                                                                                                       |
| No page-local h1               | `<h1\b`                                                                                                                                                                                                                                                    | everything except `app/page-header.svelte`, `app/auth-shell.svelte`, `app/error-page.svelte` and markdown rendering |
| No page-local max-width        | `\bmax-w-(xl\|2xl\|3xl\|4xl\|5xl\|6xl\|7xl\|screen-\w+)\b`                                                                                                                                                                                                 | `src/routes/**`                                                                                                     |
| No dashed borders              | `\bborder-dashed\b`                                                                                                                                                                                                                                        | all                                                                                                                 |
| No status dots                 | `(size\|h\|w)-(1\.5\|2\|2\.5)\b[^"']*rounded-full[^"']*bg-`                                                                                                                                                                                                | all (heuristic; review catches the rest)                                                                            |
| Buttons have cursor-pointer    | `<button\b(?![^>]*cursor-pointer)` multiline                                                                                                                                                                                                               | outside `ui/`                                                                                                       |

Rollout: commit the script with a baseline allowlist file (`web/scripts/design-allowlist.txt`, one `path:rule` per line) generated from current violations, so CI is green on day one and only new violations fail. Each migration PR deletes its lines from the allowlist. The allowlist must be empty at the end of the pass, then the mechanism is removed.

Also:

- `prettier-plugin-tailwindcss` is already installed; keep it for class ordering.
- Add a PR checklist line to `CONTRIBUTING.md`: "UI changes use `app/` components and tokens; loading, empty, error and no-permission states are implemented; checked in light and dark."
- After the pass, copy sections 1 to 5 of this file (including 4b and 4c) to `web/DESIGN.md` so it lives with the code, and reference it from `AGENTS.md` in place of the single "cursor-pointer" line.

### 6.6 What stays as is

- SvelteKit, Tailwind v4, shadcn-svelte, bits-ui, tailwind-variants, Lucide, svelte-sonner, Inter.
- The overall shell: left sidebar at 16rem, main content right, settings as a separate area with its own sidebar contents.
- The dark canvas `#22272e` and sidebar `#1c2128`; the warm light canvas.
- `--radius: 0.625rem` and the radius scale.
- Route structure and URLs, except removing `/admin/settings/mcp` and adding `/skills/new`.
- The chat concepts that already work: right-aligned user bubble, bubble-free assistant text, the "Worked for Ns" disclosure, inline widgets, reflink hover cards, the tool approval step.
- `admin/llm` provider card grid and `settings/usage` stat tiles and table: these are the reference for cards-as-objects and are only re-tokenised and re-aligned.
- Connector and provider logos.
- Agents pages: no investment, they are being removed.

### 6.7 Order of work

1. Tokens (`app.css`) and `ui/` primitive edits (6.1, 6.2). Visible everywhere, no page changes.
2. `check-design.sh` with baseline allowlist.
3. `app/` layout components and state components; adopt on four reference pages: Projects, Users, Sources, AI providers. All four are mocked.
4. Chat: Composer, message, tool-call row, error turn, Home.
5. ListRow and DataTable migrations across settings and admin; ConfirmDialog replaces `confirm()`.
6. Section/SettingRow/save bar on Profile, Authentication, Email, Document conversion, source detail.
7. Sidebar unification, command palette, AuthShell pages, Search and the AI answer.
8. Connector setup Sheets, the remaining pages in 4c, dark logo files, skeletons everywhere, empty the allowlist.
9. Enterprise Organization and Directory sync rebuilt on the same components.

---

## 7. Decisions from the mockup review

The mockups showed four things that the first version got wrong or left open. Each is now decided. The mockups' CSS predates these decisions, so on these points and the two noted under 7.5 the PNGs differ slightly from what is built.

### 7.1 Skeletons use `bg-accent`

`bg-muted` on the canvas is 1.09:1 in light and 1.18:1 in dark, and on a card in dark it is the card's own colour. `bg-accent` is 1.15:1 and 1.39:1 on the canvas and stays visible on cards and Sheets in both themes. Skeletons are `bg-accent animate-pulse rounded-md` (4.10).

### 7.2 Neutral StatusBadge uses `bg-accent`

Same cause. A neutral badge ("Current", "Paused") on a provider card or in a Sheet had no visible shape in dark. Neutral is `bg-accent text-muted-foreground` (6.2:1 light, 5.5:1 dark). The other three tones are unchanged. Avatars and unit tiles already use `bg-accent`; the rule for choosing between the two fills is in 2.1.

### 7.3 Sidebar hover is lighter than active

Hover and active shared `bg-sidebar-accent` and differed only by font weight. Hover is now `bg-sidebar-accent/60`; active stays `bg-sidebar-accent font-medium` and carries `aria-current="page"`. No new token. If 60% is too faint on a real screen in light, the fallback is to raise it, not to add a colour.

### 7.4 Logos ship dark variants

The mockups invert two-tone logos with a CSS filter. The app does not.

- Single-colour logos (GitHub, OpenAI, Linear, Okta) are inlined SVG using `currentColor` and take `text-foreground`.
- Two-tone logos that go dark-on-dark (Notion, Anthropic) ship a second file, `<name>-dark.svg`, next to the first.
- `app/source-logo.svelte` is the only place that chooses between them, keyed off `data-theme`. Feature code never writes a logo `<img>` directly.
- Every new connector or provider logo is checked on `#22272e` before it merges; this is part of the PR checklist line in 6.5.
- The product logo already has a light and a dark file and is swapped the same way.

### 7.5 Smaller calls made while reconciling

- **Count on a selected Chip** is `text-muted-foreground`, not faint, because faint on `bg-accent` is under 4.5:1 (2.1, 4.8).
- **The collapsed-sidebar toggle** on pages without a TopBar is a fixed button, with a toggle-only bar below `lg` (3.1). Not mocked.
- **Memory** is absent from the mocked settings rail and keeps its current two entries until someone decides otherwise (3.2).

---

## 8. Changelog

### Version 2 (2026-12-15), after the mockup review

Decided:

- Settings navigation is the left rail for sections plus top tabs inside a section. The "decision needed" block and the tabs-only alternative are removed (3.2, 3.5).
- The four review findings in section 7: skeleton fill, neutral StatusBadge fill, sidebar hover, dark logo files.

Changed to match the mockups (the 14 deviations in the mockup notes on the `design-mockups` branch):

1. The TopBar exists only on chat pages; every other page has none and its title sits 32px from the top (3.1, 3.4).
2. Avatar and unit tile fill is `bg-accent` (4.14, 2.1).
3. The org chart frame has no `bg-card` (4b).
4. Org chart nodes are `w-52`; node coordinates are exempt from the spacing scale (4b).
5. Sources are added, not connected: catalog rows say "Add"; the glossary and ListRow spec say which things use "Connect" (4.6, 5.1).
6. The Sources tab has a "Connected sources" Section title, and a tab's list always starts under one (3.5, 4.6).
7. No "Recents" label in the sidebar (3.2).
8. The settings sidebar has an "Enterprise" group for extension entries (3.2).
9. Sections inside a Sheet stack with `space-y-8` (2.3, 3.6, 4.3).
10. ListRow and SettingRow trailing controls use `gap-2` (2.3, 4.6).
11. Chat sources are a row of citation chips; the citation chip is its own component (4.15).
12. The segmented control has a spec (4.2).
13. `py-2.5` on the user bubble is the one named exception to the spacing steps (2.3, 4.15).
14. The search page has an `sr-only` title through PageHeader's `titleHidden` (3.4, 4.18).

Also brought in line with the mockups' CSS:

- Role table: what `bg-muted` and `bg-accent` are for; "inactive nav" removed from secondary text, since sidebar items use `text-sidebar-foreground` (2.1).
- Type: Stat value, Composer input and Result title roles; `tracking-tight` allowed on the stat value and the wordmark; the sans stack (2.2).
- Spacing: the rule for padding that reserves room for a fixed-size element (`pl-9`, `pr-10`, `pb-14`), which the first version used without allowing (2.3).
- Radius table: Chips are `rounded-md` (the table said `rounded-sm` while 4.8 said `rounded-md`); the scroll-to-bottom button is listed under `rounded-full` (2.4).
- Sheets have `border-l` only; Sheet header, body and footer are spelled out, including the left-aligned "Test connection" (2.5, 4.3).
- Sidebar: head, body and footer padding, footer user row, back link, group label and row-menu button classes (3.2).
- PageHeader: `min-h-9` title row, `gap-3` icon to title, detail-page description (3.4).
- SettingsTabs count is `font-normal` (3.5).
- SettingRow list has `border-y`; the right side may hold a value plus one button, or "Set up"; DescriptionList is a named component with `gap-x-4` and a 1:2 split (3.6).
- Split panes are for chat previews only; a person detail is a Sheet, which is what 4b already said (3.7).
- AuthShell: `p-6`, `h1` title, outline button on leave-only pages (3.8).
- Controls: search icon colour and sizes, CopyField fill, Select width and value, Switch thumb, Checkbox checked state, muted ghost buttons (4.1, 4.2).
- DataTable: sorted header colour, identity gap, truncation width, trailing cell padding, footer border, tree rows (4.5).
- Chip counts and logos; EmptyState padding; Toast width, position and layout; InlineAlert extras row and Details block; Menu label, separator and shortcut spacing (4.8 to 4.13).
- Chat: turn padding, user message stack, prose details, code block header, footer offset, error turn layout; tool step colour and approval card layout; Composer mode control, paddings, queued rows and Home layout (4.15 to 4.17).
- Search page order and spacing, chips with counts (4.18).
- Directory sync puts "Attribute mapping" before "History"; Organization tabs carry counts (4b).
- State labels: added Indexing, Partial, Failed, No Omni account, Deactivated; "Disabled" dropped from the neutral examples (4.7, 5.1).

Added:

- 4.19: stat tile, provider card and chart.
- 4c: specs for everything listed under "Not mocked": command palette, AI answer above search results, inline chat widgets, OAuth apps and MCP servers tabs, Embeddings and Web search tabs, Connections, Email, Document conversion, the AuthShell pages, `/skills/new`. Split panes (3.7) carry the same "specified, not mocked" status.
- Glossary: "Sign-in link" replaces "Magic link"; roles are "Admin" and "Member".
- Implementation mapping: the final `app/` component list (adds `top-bar`, `description-list`, `split-pane`, `stat-tile`, `citation-chip`, `unit-tile`, `source-logo`, `command-palette`), the `ui/` edits for `toggle-group`, `skeleton`, `switch`, `checkbox`, `command`, `resizable` and `chart`, and the route changes for the 4c pages (6.2 to 6.4).

Unchanged: every colour value in 2.1. The mockups' `tokens.css` matches the two blocks exactly, and the contrast figures were recomputed and stand. The only new figures are for the pairs introduced above (`text-muted-foreground` and `text-faint-foreground` on `bg-accent`).

### Version 1 (2026-12-15)

First version, written from the UI review before the mockups.
