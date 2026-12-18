# Design system of the hub web

The hub web is the operator console for coding agents that run on the team's own machines. A person opens it to
answer three questions: what needs me, what is running, and what finished. It is read in English first, with
Vietnamese one pick away in the user menu, on laptops first, and it has to work on a 375 px phone.

The design follows the evo-agents hub UI kit ([kit](https://claude.ai/artifact/H8SfKSwspNPCrGtdmX8gdV): README,
`tokens.json`, a README and preview per component), which answers the
[review of the 0.3.0 interface](https://claude.ai/artifact/YHprjCQ9SjqmxSnDM9qXni) (findings F1 to F13). This file is
the source of truth inside the repo; the kit is the design reference behind it. Every UI change loads the
`ui-ux-pro-max` skill. The tokens live in `src/app/globals.css`; components use the Tailwind names (`bg-background`,
`text-muted-foreground`, `bg-running-soft`, `text-term-agent`) and never raw colours.

## Style

Paper and ink, as [omelet.tech](https://omelet.tech): white paper for every page, zinc greys with no blue in them,
rules of `#e4e4e7`, one cobalt for live agent work, amber only when a person is needed, and IBM Plex for an engineered
voice that reads the same in English and Vietnamese.

1. **Say the unusual, not the usual.** Running work carries a pulsing dot in its pill, but a page does not say that it
   is current or that a run goes as it should: the live indicator shows only when updates stopped (reconnecting,
   offline, paused), and a run's status line only when its state needs a word (waiting, failed, lost, cancelled).
2. **Colour is spent on state.** The primary button is ink (`action`, the `primary` of shadcn), never a colour.
   Cobalt (`brand`) means an agent is working right now; it also marks links, the focus ring, the selected tab and
   the selected nav icon. Amber (`attention`) means a person is needed. Green, red and violet mean done, failed and
   waiting for review. Everything else is neutral.
3. **Product words, not system words.** "Visibility: Internal", not "Max label level".
4. **Dense, not cramped.** 14 px text, 44 px table rows and 32 px controls on desktop; 44 px touch targets under
   768 px. Tables over cards for lists; one container for a row of numbers.
5. **Every wait says what it waits for.** A queued run names the worker it waits for, a locked button the run that
   holds it.

No gradients, no glass, no coloured left borders on cards, no emoji: state lives in the pill and the dot. Icons are
Lucide only; the GitHub mark is the Simple Icons path.

One exception: the reactions of a group chat are emoji, since a person picks them and the hub only stores and counts
them (`evo_agents/hub/chats.py`). An emoji appears only inside a reaction chip under a chat message, as the chip's
content with its count, and in the picker that adds one; the status reactions an agent's run puts by rule (eyes when
a worker claims it, a check mark when it is done, a cross when it failed or was cancelled) are reactions like any
other. A reaction chip's accessible name says the emoji's name, the count and who put it, never the emoji alone. No
other part of the hub, a chat's own chrome included, shows emoji: a run's state there is still the pill and the dot.

## Colour

Light and dark are both first-class; the hub follows the system until a person picks one in the user menu
(`next-themes`, class strategy). Ratios are WCAG contrast; the e2e axe run checks the rendered pages in both themes.

**Surfaces and lines**

| Kit token | Tailwind | Light | Dark | Use |
| --- | --- | --- | --- | --- |
| `canvas` | `background` | `#ffffff` | `#09090b` | the page: paper, the same as `surface`, so content needs no card to stand out |
| `surface` | `card`, `sidebar` | `#ffffff` | `#09090b` | cards, tables, the sidebar, the top bar, inputs |
| `surface-sunken` | `muted`, `surface-sunken` | `#f4f4f5` | `#18181b` | wells: table header, identifier chips, skeletons, disabled fields |
| `surface-raised` | `popover`, `surface-raised` | `#ffffff` | `#18181b` | menus, dialogs, sheets, toasts; lighter than `surface` in dark |
| `surface-hover` | `accent` | `#f4f4f5` | `#18181b` | hover of rows, nav items, ghost and outline buttons |
| `surface-selected` | `sidebar-accent`, `surface-selected` | `#eef0fd` | `#1c2147` | the selected nav item, row, pressed chip, checked card |
| `border` | `border`, `chart-grid` | `#e4e4e7` | `#27272a` | hairlines; never the only cue that something is a control |
| `border-strong` | `border-strong` | `#d4d4d8` | `#3f3f46` | outline (secondary) buttons, segmented controls |
| `border-control` | `input` | `#8b8b94` (3.4:1 on surface and canvas, 3.1:1 on surface-sunken) | `#71717a` (4.1:1, 3.7:1 on surface-raised) | edges of inputs, selects, radios and checkboxes |

Paper lies flat: `elevation-raised` is none, so a card is its 1 px rule; menus, dialogs and toasts keep their shadows
(`elevation-popover`, `elevation-dialog`, tinted with ink `#09090b`).

**Text**

| Kit token | Tailwind | Light | Dark | Use |
| --- | --- | --- | --- | --- |
| `fg` | `foreground` | `#09090b` (19.9:1 on surface, 17.5:1 at the least, on surface-selected) | `#fafafa` (19.1:1, 14.8:1 at the least) | primary text and icons |
| `fg-muted` | `muted-foreground` | `#52525b` (7.7:1, 6.8:1 at the least) | `#a1a1aa` (7.8:1, 6.0:1 at the least) | secondary text, labels, inactive nav |
| `fg-subtle` | `fg-subtle` | `#6b6b73` (5.3:1, 4.7:1 at the least) | `#8b8b94` (5.9:1, 4.6:1 at the least) | timestamps, placeholders, helper text; nothing lighter is text |

**Action and brand**

| Kit token | Tailwind | Light | Dark | Use |
| --- | --- | --- | --- | --- |
| `action` / `on-action` | `primary` / `primary-foreground` | `#09090b` / `#ffffff` (19.9:1) | `#fafafa` / `#09090b` (19.1:1) | the primary button, one per view |
| `action-hover` | `action-hover` | `#27272a` (14.9:1 with on-action) | `#d4d4d8` (13.5:1) | primary button hover |
| `brand` | `brand` | `#2f4bd8` (6.7:1 on surface, 5.8:1 on brand-soft and surface-selected) | `#8c9dff` (7.9:1, 6.2:1) | links, the selected tab underline, the selected nav icon, running |
| `brand-hover` | `brand-hover` | `#263fba` (8.4:1) | `#a3b0ff` (9.7:1) | link hover |
| `brand-soft` | `brand-soft` | `#ebeefd` | `#19204a` | ground of the running pill and brand tags |
| `on-brand` | `on-brand` | `#ffffff` (6.7:1 on brand) | `#09090b` (7.9:1) | glyphs on a brand fill |
| `focus-ring` | `ring` | = `brand` (6.7:1 on canvas) | = `brand` (7.9:1) | the 2 px keyboard focus outline |

Cobalt is never a large fill.

**Branding.** A hub admin may set `brand`, `brand-hover`, `brand-soft` and `on-brand` for each theme
(Administration, Branding; `evo_agents.hub.branding`), and no other token. The hub refuses a colour that leaves a pair
under its ratio, with the tokens left unset at the values above: `brand` 4.5:1 on `surface`, `canvas` and
`brand-soft` and 3:1 on `surface-selected`, `brand-hover` 4.5:1 on `surface`, `on-brand` 4.5:1 on `brand`. The root
layout writes the colours over the tokens (`brandingCss` in `lib/hub-settings.ts`), and the aliases of `brand`
(`running`, `focus-ring`, `chart-1`) follow it. The Branding page checks the same pairs as the colours are typed.

**States.** Each tone has a text token, a soft ground and a solid mark. Text and icons on the soft ground use the text
token; dots, bars and progress segments use the solid one. Ratios are text on the soft ground; marks are at least
3:1 on surface.

| Tone | Text / ground / mark (Tailwind) | Light | Dark | Means |
| --- | --- | --- | --- | --- |
| Running | `running` / `running-soft` / `running` | `#2f4bd8` / `#ebeefd` (5.8:1) | `#8c9dff` / `#19204a` (6.2:1) | an agent is working now: leased, running, busy, plan run active |
| Attention | `attention` / `attention-soft` / `attention-solid` | `#8a4b00` / `#fdf0da` (6.0:1) / `#bc7800` | `#f2b54a` / `#2d2210` (8.5:1) / `#e9a23b` | a person is needed: waiting for you, parked, draining, blocked (a run on a wait, which asks nobody, is neutral) |
| Review | `review` / `review-soft` / `review-solid` | `#6136c2` / `#f1ecfd` (6.5:1) / `#7c4de8` | `#b9a0ff` / `#241b3e` (7.3:1) / `#9d7df6` | done, waiting to be checked: verifying, review |
| Success | `success` / `success-soft` / `success-solid` | `#11713d` / `#e4f4ea` (5.3:1) / `#1e9e58` | `#5fd394` / `#0f2a1c` (8.2:1) / `#34b86e` | finished well, healthy: done, idle, received heartbeat |
| Danger | `danger` / `danger-soft` / `danger-solid` (`destructive`) | `#b3261e` / `#fcebea` (5.7:1) / `#d93a2f` | `#ff8178` / `#33161a` (6.8:1) / `#ef5a4e` | failed or unreachable: failed, offline, errors, destructive buttons |
| Neutral | `muted-foreground` / `muted` / `neutral-solid` | `#52525b` / `#f4f4f5` (7.0:1) / `#85858d` | `#a1a1aa` / `#18181b` (6.9:1) / `#71717a` | no tone: queued, lost, cancelled, pending |

`on-danger` (`#ffffff` light, 4.6:1; `#09090b` dark, 5.9:1) is the label on a `danger-solid` fill, which darkens on
hover (`hover:brightness-94`) and never lightens, so the label keeps its ratio. `danger-solid` is
a mark and a fill, not text: error text is `text-danger`. Amber means a person is
needed; it is not a warning colour for anything else.

**Terminal.** The log, tool output and the web terminal sit on `term-bg` in both themes. Every colour below is
measured on `term-bg` and holds at least 5.9:1 on the hovered row (`term-row`, `#141820`).

| Token | Value | Ratio | Use |
| --- | --- | --- | --- |
| `term-bg` / `term-border` | `#0b0d11` / `#1e222a` | | ground and dividers |
| `term-fg` | `#d8dde5` | 14.3:1 | log text |
| `term-muted` | `#8c95a4` | 6.4:1 | timestamps, thoughts, output |
| `term-agent`, `term-tool`, `term-system`, `term-user` | `#9fb0ff`, `#f2c46d`, `#bba6ff`, `#f29bc4` | 9.4:1, 11.9:1, 9.3:1, 9.5:1 | log kinds |
| `term-ok`, `term-error` | `#7adfa4`, `#ff8f86` | 12.0:1, 8.8:1 | log tones |
| `term-mark` | `#f2c46d`, with `term-bg` text | 11.9:1 | search matches |

**Charts.** Series use `chart-1` to `chart-5` in order: `brand`, `attention-solid`, teal (`#0f8c80` light, `#2dc2b0`
dark), `review-solid`, `neutral-solid`; `chart-grid` (`border`) draws the rules. The first series is always the main
measure. The knowledge graph's node kinds use the same five.

**shadcn's variables** map onto the kit, so the generated primitives follow it: `--background` canvas, `--card` and
`--sidebar` surface, `--popover` surface-raised, `--foreground` fg, `--muted` surface-sunken, `--muted-foreground`
fg-muted, `--primary` action, `--primary-foreground` on-action, `--secondary` surface-sunken, `--accent`
surface-hover, `--border` border, `--input` border-control, `--ring` focus-ring, `--destructive` danger-solid,
`--sidebar-accent` surface-selected. A role or state is never told by colour alone: badges carry an icon and a word
(`Admin`, `Writer`, `Reader`; `Quản trị`, `Ghi`, `Đọc` in Vietnamese).

## Type

IBM Plex Sans for the interface and IBM Plex Mono for data, logs and the terminal, both with the latin, latin-ext
and vietnamese subsets, so the Vietnamese people write in plans, evidence and memories renders in the same faces as
the English around it. The files are Google Fonts' own, kept in `src/app/fonts` by `node scripts/fonts.mjs` with the
`plex.css` that declares them, so they come from the app's own origin (`font-src 'self'`) and a build never fetches
them; each family has a fallback face with next/font's metrics, so the swap moves no line. Sans loads 400, 500 and
600; Mono loads 400 and 500, so mono text is never set heavier than `font-medium`. The faces reach Tailwind as
`--font-plex-sans` and `--font-plex-mono` behind `font-sans`, `font-heading` and `font-mono`.

| Role | Size / line | Weight | Tailwind | Use |
| --- | --- | --- | --- | --- |
| `display` | 28 / 34 px, -0.015em | 600 | `text-[28px] leading-[34px] font-semibold tracking-tight` | Home's greeting, large empty states; once a page |
| `page-title` | 20 / 28 px, -0.01em | 600 | `text-xl font-semibold tracking-tight` | every h1, beside its status pill |
| `section-title` | 15 / 22 px | 600 | `text-[15px] leading-[22px] font-semibold` | h2, card titles |
| `body` | 14 / 20 px | 400 | `text-sm` | interface text, menus, dialogs, the trace |
| `body-strong` | 14 / 20 px | 500 | `text-sm font-medium` | buttons, the primary cell of a row |
| `small` | 13 / 18 px | 400 | `text-[13px] leading-[18px]` | secondary lines, descriptions, chip labels |
| `caption` | 12 / 16 px | 400 | `text-xs` | timestamps, column headers, helper text |
| `overline` | 11 / 16 px, 0.06em, uppercase | 600 | `text-[11px] leading-4 font-semibold tracking-[0.06em] uppercase` | sidebar and palette group labels only |
| `prose` | 15 / 24 px | 400 | `max-w-[80ch] text-[15px] leading-6` | what a person wrote or reads as text: an agent's words and thinking, a prompt, a sub-agent's report, a step report; about 80 characters a line |
| `metric` | 24 / 30 px, -0.01em | 600 | `text-2xl leading-[30px] font-semibold tabular-nums` | the metric strip, progress headers |
| `code` | 13 / 20 px | 400 | `font-mono text-[13px] leading-5` | log lines, commands, inline code, the terminal |
| `code-small` | 12 / 16 px | 400 | `font-mono text-xs` | identifiers in chips and cells |

- Nothing is set under 12 px on the run page: the `overline` and `kbd` 11 px stay in the sidebar and palette. Mono on the run page is for commands, paths, ids and figures (`code` 13 px, times and durations `caption` 12 px); a tool's output keeps its dark block in `code`.
- Mono is for values, never for titles: a plan's title is `page-title`; its id sits in the breadcrumb and details.
- A number that lines up in a column, a count or a duration uses `tabular-nums`.
- Inputs, text areas and selects use 16 px below 768 px (`text-base md:text-sm`, `max-md:text-base` on
  `NativeSelect`), so phones do not zoom. The kit also steps body text up to 15 px under 640 px; the app does not do
  that yet.
- Every h1 is `page-title` in Plex Sans, set by `PageHeader`; a plan's, a project's, a worker's or a member's name is
  the title in the interface face, and the id it goes by sits in a chip beside it.

## Shape

| Radius | Value | Tailwind | For |
| --- | --- | --- | --- |
| `radius-xs` | 4 px | `rounded-xs`, `rounded` | names: identifier chips, tags, kbd keys |
| `radius-sm` | 6 px | `rounded-sm` | controls: buttons, inputs, selects, menu items, nav items |
| `radius-md` | 8 px | `rounded-md` | containers: cards, tables, menus, notices, toasts |
| `radius-lg` | 12 px | `rounded-lg` | overlays: dialogs, sheets, the command palette |
| `radius-full` | 999 px | `rounded-full` | states and counts only: status pills, live dots, avatars |

A fully round shape always means a state or a count; a square-ish one means a name.

Borders before shadows. Cards take `border` and `shadow-raised`; menus, popovers and toasts `shadow-popover`; dialogs,
sheets and the palette `shadow-dialog`. In dark, elevation comes mostly from the lighter `surface-raised`.

| Shadow | Light | Dark |
| --- | --- | --- |
| `shadow-raised` | `0 1px 2px rgba(14,17,22,0.05)` | `0 1px 2px rgba(0,0,0,0.4)` |
| `shadow-popover` | `0 1px 3px rgba(14,17,22,0.08), 0 8px 24px rgba(14,17,22,0.10)` | `0 0 0 1px rgba(255,255,255,0.04), 0 8px 24px rgba(0,0,0,0.55)` |
| `shadow-dialog` | `0 2px 6px rgba(14,17,22,0.08), 0 24px 48px rgba(14,17,22,0.18)` | `0 0 0 1px rgba(255,255,255,0.05), 0 24px 64px rgba(0,0,0,0.7)` |

One container for a row of numbers, never four separate cards.

## Motion

| Token | Value | Tailwind | For |
| --- | --- | --- | --- |
| `duration-fast` | 120 ms | `duration-fast`, and the default of every `transition-*` | hover and press |
| `duration-base` | 180 ms | `duration-base` | menus, popovers, toasts entering |
| `duration-slow` | 240 ms | `duration-slow` | sheets, dialogs, expanding a trace step |
| `ease-standard` | `cubic-bezier(0.2, 0, 0, 1)` | `ease-standard`, and the default easing | every transition |
| `pulse-period` | 1600 ms | `animate-live-ping` | one cycle of the live dot |

- Hover changes colour, never layout. Menus and sheets fade and slide in through `tw-animate-css`.
- The live dot pulses only for live work: a running run, a busy worker, the live connection. At most one pulsing dot
  per row. A ring grows and fades over a solid dot:

  ```tsx
  <span className="relative inline-flex size-2 rounded-full bg-running">
    <span className="absolute inset-0 animate-live-ping rounded-full bg-running" aria-hidden="true" />
  </span>
  ```

- Streamed agent text appends as it arrives; finished text never animates in.
- Under `prefers-reduced-motion: reduce` every animation and transition ends at once and `animate-live-ping` is off,
  so the dot stays solid. Playwright runs with reduced motion, so menus and sheets are settled before axe looks. Only
  what declares a transition (a `transition-*` utility) gets one: an element without gets `transition-property: none`,
  so a style change such as a virtual list's height or a row's place reaches layout at once, where the code that
  measures it reads it, instead of at the next frame.

## Iconography

Lucide (`lucide-react`), outline, stroke 1.75 (`svg.lucide` in `globals.css`). 16 px in the interface, 14 px inside pills, chips and small buttons, 20 px in empty
states and the phone top bar. Icons sit before their label and inherit its colour; icon-only buttons carry an
`aria-label` that names the object. One icon per concept:

| Concept | Icon |
| --- | --- |
| Dispatch | `Send` |
| Run plan | `Play` |
| New plan; Revise with agent, an author run | `FilePlus`; `FilePen` |
| The chat of an author run | `MessageCircle` |
| Rerun | `RotateCcw` |
| Take over, terminal | `Terminal` |
| Diff | `FileDiff` |
| Decision, waiting for you | `MessageSquare` |
| Runs | `Activity` |
| A worker's heartbeats: a next attempt waiting for its worker to be steady | `HeartPulse` |
| A worker's update that failed; a daemon that cannot update itself; a long wait to update | `CircleX`; `RefreshCwOff`; `ClockAlert` |
| Insights | `ChartColumn` |
| Curator, its night shift | `MoonStar` |
| Releases, a project's daily release; a decision of a stopped cycle, a notice of the release | `Tags` |
| Cron jobs, a project's cron jobs (its menu item); a job of kind agent, plan, command | `AlarmClock`; `Bot`, `ListChecks`, `Terminal` |
| A cron job's actions: History, Edit, Run now, Pause, Resume, Delete; New cron job | `History`, `PencilLine`, `Play`, `CirclePause`, `CirclePlay`, `Trash2`; `Plus` |
| A cron fire's outcome: started, busy, missed, refused, quiet, pending; a paused job | `CircleCheck`, `Hourglass`, `TimerOff`, `CircleX`, `MessageSquareOff`, `Clock`; `CirclePause` |
| A release cycle: published, closed, stopped; a check that found nothing, waits for a cycle, the owner without the admin role | `PackageCheck`, `CircleMinus`, `OctagonPause`; `CircleMinus`, `Hourglass`, `UserX` |
| The Curator's History, its search; Graph health; Runtime and harness | `TextSearch`; `Network`; `Layers` |
| A change's replays; replays that won | `FlaskConical`; `Trophy` |
| A skill release: published, published again, nothing published | `PackageCheck`, `Undo2`, `PackageX` |
| Waiting for a backfill | `HardDriveUpload` |
| Proposal of the Curator | `Lightbulb` |
| Morning brief of the Curator | `Sunrise` |
| Telegram, the member's chat | `Smartphone` |
| Plans | `ListChecks` |
| A plan's steps as Board, List, Graph | `Columns3`, `LayoutList`, `Waypoints` |
| Workers | `Server` |
| Secrets | `LockKeyhole` |
| Run as me on the hub, a run that runs as its owner, its Hub account lease; Revoke that access; a run token | `UserRoundKey`; `ShieldOff`; `Activity` |
| Org chart; New unit, Add seat, Edit, Set ceiling, End seat, Archive unit; a unit's row that opens | `Building2`; `FolderPlus`, `UserPlus`, `Pencil`, `SlidersHorizontal`, `UserMinus`, `Archive`; `ChevronRight` |
| A seat's primary mark, an agent's seat, a seat that ends within 7 days, a person's runs at work | `Star`, `Bot`, `Hourglass`, `Activity` |
| Accounts, the agent's accounts and their rotation | `UserRoundCog` |
| Add Claude account; Renew token; a token that ends within 30 days | `UserRoundPlus`; `RefreshCw`; `CalendarClock` |
| The usage limits of an account | `Gauge` |
| A line of service credentials that opens into its variables; ssh and other accounts without a logo of their own | `ChevronRight`; `KeyRound` |
| Knowledge graph | `Network` |
| Agents, a project's agent profiles; New agent | `Bot`; `Plus` |
| Systems, a project's agent systems; the designer's Test | `Workflow`; `FlaskConical` |
| The default system (its Default tag, Set as default); a system's Ops tab; the Orchestrator holds a notification | `Star`; `RadioTower`; `Bot` |
| A system's nodes: entry, agent, knowledge graph, Curator, orchestrator | `MessageCircle`, `Bot`, the knowledge-graph glyph (a hub and three nodes, `designer-nodes.tsx`), `MoonStar`, `Network` |
| Chats, a group chat; New chat; Chat with an agent (its direct chat) | `MessagesSquare`; `Plus`; `MessagesSquare` |
| A chat's thread, Reply in thread; Add a reaction; a chat's members | `MessageSquareReply`; `SmilePlus`; `Users` |
| Reply in a direct chat, the composer's Replying to; what an answer answers (its quote) | `Reply`; `CornerDownRight` |
| A group chat's image: change it (on its face), upload, remove; a direct chat's Details; its note that it keeps its two members | `Camera`; `ImageUp`, `Trash2`; `Info`; `Lock` |
| A chat run's run; the draft pull request an agent's message links; leave a chat | `Activity`; `GitPullRequestDraft`; `LogOut` |
| An agent's axes: credentials, tools, skills, workers, projects, models, runtimes, environments | `KeyRound`, `Wrench`, `Sparkles`, `Server`, `FolderKanban`, `BrainCircuit`, `SquareTerminal`, `Container` |
| An agent pack of a plugin, which an agent attaches | `Package` |
| Memories | `BookOpen` |
| Skills | `Sparkles` |
| Inbox; the bell in the top bar | `Inbox`; `Bell` |
| Home (the chat home); Today; a project's overview | `MessageCircle`; `LayoutDashboard`; `FolderKanban` |
| My memories; administration | `Brain`; `Shield` |
| The hub's branding; its features, on or off | `Palette`; `ToggleRight` |
| Plugins, the store and a project's; a plugin enabled in a project; disabled there; a task run, a task a plugin handed an agent type | `Puzzle`; `Plug`; `Unplug`; `Puzzle` |
| A plugin's tier: isolated, core; a core plugin of the hub's image; a page's sandbox | `Box`, `Cpu`; `PackageCheck`; `ShieldCheck` |
| SRS, a project's BA documents; Import Markdown; a version's review; a document's comments; an item's page; the review queue; the notices srs_review and srs_reviewed | `FileText`; `Upload`; `ClipboardCheck`; `MessageSquareText`; `ArrowUpRight`; `ListChecks`; `ClipboardCheck`, `FileCheck` |
| The review queue's card status: waiting for the reader, points to settle first, @ba checking, approved, changes asked, waiting for someone else; @ba's line, stopped | `Eye`, `MessageCircleQuestion`, `Bot`, `CircleCheck`, `Undo2`, `Users`; `Bot`, `TriangleAlert` |
| A use case's review: back to the queue; Read and review on a version's row; a field or a rule changed (a mark, no icon); Agree, Ask for changes, Agree locked; the next use case; its folds | `ArrowLeft`; `BookOpenCheck`; none; `CircleCheck`, `Undo2`, `Lock`; `ArrowRight`; `ChevronRight` |
| An SRS item's kind: section, use case, business rule, screen, NFR, common rule, glossary, approval page, revision history | `Heading`, `Route`, `Scale`, `AppWindow`, `Gauge`, `BookCheck`, `BookA`, `Signature`, `History` |
| An SRS version: draft, in review, approved, superseded; an item added, changed, removed, moved | `CircleDashed`, `Eye`, `CircleCheck`, `CircleMinus`; `Plus`, `PencilLine`, `Minus`, `MoveRight` |
| A permission a plugin asks for; an upgrade waiting; the trusted publishers | `KeyRound`; `ArrowUpCircle`; `BadgeCheck` |
| Merge queue, a merge request merging or merged; its Policy; its Figures | `GitMerge`; `SlidersHorizontal`; `ChartNoAxesColumn` |
| A repo's breaker armed, tripped, Reset; an audit sample, Faulty; approve a PROD release; revert a merge; rolling back | `Power`, `PowerOff`, `Power`; `SearchCheck`, `Bug`; `Rocket`; `Undo2`; `Rewind` |
| Problems, a project's problems (its menu item) and a problem; New problem, Edit, Close problem, Reopen | `Bandage`; `Plus`, `PencilLine`, `CircleCheck`, `RotateCcw` |
| A problem's status: open, solved, dropped; its metric's figure over the window, its latest signal, its signals | `CircleDot`, `CircleCheck`, `CircleMinus`; `ChartLine`, `Hash`, `RadioTower` |
| Goals, a goal; the Loop of a project, its work items; Decisions, a project's decision board | `Goal`; `IterationCw`; `Signpost` |
| A work item: brainstorm, discover, use case, build, deliver; queued, watching, waiting for a person (running is the live dot, done and cancelled as a run's) | `Telescope`, `ScanSearch`, `Route`, `FilePen`, `Truck`; `Clock`, `Binoculars`, `MessageSquare` |
| A chain's stages: problem, goal, claim, use case, task, plan, merge requests, release; a stage reached, not yet, not visible to the reader | `Bandage`, `Goal`, `Table`, `Route`, `Kanban`, `ListChecks`, `GitMerge`, `PackageCheck`; `CircleCheck`, `CircleDashed`, `Lock` |
| On the Decisions page: the month's goal review, a goal past its deadline, a breaker tripped, an author's question, a merge held, an SRS settle chat | `CalendarCheck`, `CalendarX`, `PowerOff`, `MessageCircle`, `Lock`, `MessagesSquare` |
| Lean Canvas, a project's canvases (its menu item); a claim's status: assumption, testing, validated, invalidated, retired | `Table`; `CircleDashed`, `FlaskConical`, `CircleCheck`, `CircleX`, `Archive` |
| A baseline: waiting for review (and Ask for review now), approved, expired; its frozen snapshot; a proposal waiting | `ClipboardCheck`, `CircleCheck`, `TimerOff`; `Lock`; `Lightbulb` |
| Evidence: signal, feedback, interview, experiment, market, document, simulation; real; synthetic; supports, contradicts, neutral | `RadioTower`, `MessageSquareQuote`, `Mic`, `FlaskConical`, `Store`, `FileText`, `Bot`; `ShieldCheck`; `Sparkles`; `ThumbsUp`, `ThumbsDown`, `Minus` |
| A claim's edit, undo of a rev, compared revs, a conflict at an old rev; @strategist's judgings | `PencilLine`, `Undo2`, `GitCompareArrows`, `GitMerge`; `Scale` |
| Signals, a project's measures and feedback; a key of kind number, of kind feedback; a series over time | `RadioTower`; `Hash`, `MessageSquareQuote`; `ChartLine` |
| A run's outputs: the Outputs tab, its preview on a phone, the notice run_outputs | `Images` |
| An output's source: sent by the agent, a tool's result, the run's output folder | `Paperclip`, `Wrench`, `FolderOpen` |
| An output's kind: image, video, audio, PDF and text, code and JSON, CSV, HTML page, other; an image that did not load | `ImageIcon`, `Film`, `AudioLines`, `FileText`, `FileCode`, `FileSpreadsheet`, `AppWindow`, `File`; `ImageOff` |
| The viewer: previous, next; zoom out, in, fit; download; show in trace; delete; an HTML page's sandbox | `ChevronLeft`, `ChevronRight`; `ZoomOut`, `ZoomIn`, `Maximize2`; `Download`; `ListTree`; `Trash2`; `ShieldCheck` |
| Notices, the kinds of notice a member turns off | `BellRing` |
| Notifications in the user menu; push on this browser: on, off, blocked or off on the hub, not on this browser, an iPhone outside its Home Screen | `BellRing`; `BellRing`, `Bell`, `BellOff`, `MonitorX`, `SquarePlus` |
| A push device: a browser, a phone's app; a test push | `Globe`, `Smartphone`; `Send` |
| Today's items: release, plan step done, run failed, run parked, metric moved, cost, proposal; the notice of Today | `Tags`, `CircleCheck`, `CircleX`, `CirclePause`, `ChartLine`, `Coins`, `Lightbulb`; `CalendarDays` |
| A decision's grounds: why the agent picks its option, how to undo the act, an act that cannot be undone, a ref of evidence | `Lightbulb`, `Undo2`, `OctagonAlert`, `Paperclip` |
| Sidebar toggle | `PanelLeft` |
| The sidebar's folds: Business cycle, Development cycle, Improvement, Knowledge, Apps, Settings; a fold's chevron | `Compass`, `Hammer`, `TrendingUp`, `BookMarked`, `LayoutGrid`, `Settings`; `ChevronRight` |
| Done, failed, lost, cancelled | `CircleCheck`, `CircleX`, `Unplug`, `Ban` |

### Provider logos

The Accounts page (`components/accounts/provider-logo.tsx`) names who an account signs in to with the provider's logo at
20 px, in the brand's colour, and the provider's name as text beside it: the logo is never the only name. Marks are
Simple Icons paths (CC0) drawn inline, `fill="currentColor"`, and OpenAI's is the Lobe Icons one (MIT); the reading of an account's provider from its variable is
the hub's (`docs/credentials.md`, section "Accounts"). A logo is an identity, not a status: what is wrong with an
account stays with its pill and its dot, and a logo never changes colour for a state. The mark is decorative
(`aria-hidden`) because the name is text next to it.

| Provider | Logo | Colour |
| --- | --- | --- |
| Claude | Simple Icons `claude` | `#D97757` |
| GitLab | Simple Icons `gitlab` | `#FC6D26` |
| Anthropic, Notion | Simple Icons `anthropic`, `notion` | text colour of the theme (near black in their brand) |
| OpenAI | Lobe Icons `openai` | text colour of the theme |
| GitHub | Simple Icons `github`, the `GitHubMark` of `brand.tsx`, drawn once | text colour of the theme |
| Lark | lettered tile "L", white on `#3370FF` | `#3370FF` |
| SSH, other | Lucide `KeyRound` | `fg-subtle` |

An account that is ready has no pill; the pill appears only for Paused, Cooling, Expired and Needs sign-in, and the word
"Ready" stays in the page for a screen reader.

### Provider cards and the catalog

The Credentials page is in five tabs held in `?tab=` (Overview, the default, then Model access, Secrets, Pools,
Sharing), so a link or a reload opens the same one; the arrow keys move between them, and an old `?tab=` value
(`providers`, `services`, `rotation`) opens the tab that took its place (`components/accounts/tabs.ts`). One header
above every tab holds Add credential and Access check. Overview reads as tables, not cards: Needs you only when a
credential item is open, the figures, 7-day spend by credential and by member, weekly quota left by pool, and a
cleanup list whose rows each carry one action; a quiet section is one muted line with a green dot. Model access opens
on a grid of cards (`components/accounts/provider-card.tsx`), one per provider the visitor's model accounts call. Claude is a card
like any other, read from the same catalog. A card's header carries the provider's mark, its name as the title, the
host of its base URL (or "Signed in on claude.ai" for Claude, whose count is of accounts), its format and a count of
keys; the body is the table of
its keys, each with its own state pill and actions, then its models as monospaced chips (12 at first with a Show more
/ Show less toggle once more than 13 are listed). An agent's account carries
the agent mark, and a share the shared mark, both as text badges next to the account's name.

The mark (`provider-mark.tsx`) is the provider's logo on a white tile with a border, the same in both themes because
a brand's logo is drawn for a light ground: a file of `public/provider-logos/`, named by
`components/data/provider-logos.json`, drawn as a lazy `<img>` at 24 px (18 px in the small mark). The files come
from `scripts/generate_provider_logos.py`: Lobe Icons (MIT, the colour variant when there is one), then OmniRoute's
provider SVGs (MIT), then the icon the provider publishes on its own site (its favicon or app icon as a 64 px PNG, a
GitHub organisation's avatar); `public/provider-logos/NOTICE.md` names the source of each file. A provider with no
icon of its own (the two custom endpoints, and a site that is down or has none), or a logo that fails to load, keeps
the catalog's abbreviation (`text_icon`, two letters) on the catalog colour, with white or black ink, whichever
contrasts more with it (never under 4.5:1). It is decorative (`aria-hidden`): the name is text beside it, and a mark
never says how the keys are doing.

Add provider opens the catalog in a dialog (`provider-catalog.tsx`): a search over name and id, a row of group filters
with a count each (`aria-pressed`), a live count of what matches, then the entries as buttons in two columns from
`sm`, 24 at a time behind Show more. Loading draws skeleton tiles, a failed load says so with Retry, and no match says
so in a dashed box. Picking Claude closes the catalog and opens the sign-in: a suggested name, the projects, the workers and pools
folded under one line, then a segmented choice between Sign in (a step to open claude.ai as a link in a new tab, a step
to paste the code it shows) and Paste a token (the setup-token steps, the masked field, the end day and the CLI
command), all of it in one dialog that fits a laptop screen; any other entry opens the provider form in
the same dialog, with Back to the catalog. The form takes the name and base URL prefilled from the entry, the format,
the key in a password field emptied as the form is sent (or an env secret of the visitor's instead), projects,
workers, expiry, Test connection and Fetch models, and the models as a searchable list of checkboxes with a field to
add an id. Edit opens the same form without the key; Change key is a dialog of its own. With the hub's model gateway off
the Model access tab says runs cannot take provider accounts until an admin turns it on, and, when the gateway does not
answer, that runs asking for a provider model wait.

The mark (`components/brand.tsx`) is a brush-weight lowercase e drawn as an ensō, heavy at the lower left with a
tapered tail, a sibling of omelet.tech's mark. In the shell it has no tile and takes `foreground`: ink `#09090b` in
light, white in dark; branding colours never change it. The favicon (`public/icon.svg`) puts it on a rounded tile
that follows the system theme, an ink tile with a white e in light and the reverse in dark; the home screen icon
(`public/apple-icon.png`, 180 px) is the ink tile, square, for the phone to round. The mark shows at 16 px or larger
beside the name in Plex Sans 600, and is never recoloured. A hub's branding (Administration,
Branding) may put its own logo in the mark's place (`HubMark`), its own favicon in the browser's tab and its own
product name beside them; without one the shell shows the mark, the favicon and "Evo Agent Hub".

## Spacing and layout

- A 4 px grid (Tailwind spacing). Page padding 16 px on phones and 24 px from 768 px, 24 px between sections, 16 px
  inside cards, 12 by 10 px in table cells.
- Full width. On every page but Home the content takes the whole width between the sidebar and the window's right
  edge, less the 24 px gutter (16 px on phones); the shell (`components/shell/app-shell.tsx`) sets no cap, and
  `e2e/layout-width.spec.ts` measures the content frame at 1920 by 1080, open and folded sidebar, on Today, the Inbox,
  a project's Runs, a run, a plan, My memories, Workers and the administration, within 1 px. A page that would stretch
  thin on a wide window lays itself out for the width instead of narrowing the shell: a side column of fixed width
  beside a fluid one (a run, Home, a memory), more fields to a row from 2xl in a form (four in the Curator's charter),
  two facts to a row from 2xl in a list of facts that has the card to itself (a plan's step), a row of figures in one
  container that shares out the width. Long text (a plan's markdown, a memory) keeps the width of its card; a line
  length for it is still open. A chat is the exception that reads as ChatGPT and Claude.ai do: its card takes the
  whole width, and inside it the messages and the composer sit in a reading column of at most 56 rem
  (`READING_COLUMN` in `chats/message-item.tsx`), centred, so a wide window gives its width to the text up to a
  readable line instead of a band left empty beside a column pinned to the left.
- The shell is the kit's AppShell: the sidebar is 240 px wide (`15rem`), folds to 56 px of icons on desktop (Ctrl or
  Cmd + B, or the top bar's toggle) and becomes a sheet below 768 px; the top bar is 52 px on `surface` and sticks to
  the top.
- Home (`/`) is the one page without the shell's frame (Chat home): no top bar, no sidebar beside it (the sidebar is a
  sheet behind the rail's menu at every width) and no gutter. Its rail is 288 px from the window's left edge and its
  main pane takes the rest, 16 px of padding inside it (12 px on phones); the page is as tall as the window, so the
  composer stays in sight. Under 768 px the rail is a screen of its own and a task opens on the whole screen.
  `e2e/layout-width.spec.ts` measures it at 1920, 1440 and 1024 px, and the next page's frame after it.
- z-index: header 10, sidebar rail 20, menus, sheets and tooltips 50, toasts 60 (above an open dialog).
- The kit's sizes: controls 32 px (28 in dense toolbars, 40 in dialog footers), every control at least 44 px under
  768 px, table rows 44 px (36 compact), a 52 px top bar, a 240 px sidebar folding to 56 px, content the full width
  beside the sidebar with a 24 px gutter (16 on phones).
- Checked widths: 375, 768, 1024 and 1440 px. Under 768 px a list's table becomes a list of rows (`DataList`) and its
  filters fold into a "Filters (n)" sheet; a table that stays a table (the knowledge graph's, a skill's versions)
  hides its secondary columns. Wide tables scroll inside their own focusable region, and the page itself never
  scrolls sideways (`e2e/shell.spec.ts`; `e2e/no-sideways-scroll.spec.ts` checks a page of each area at 375, 768,
  1024 and 1440 px; `e2e/mobile.spec.ts` the phone layout at 375 by 812 with a phone's user agent and touch). The shell's
  inset is `min-w-0`: as a flex item beside the sidebar it would otherwise grow to the natural width of the widest
  table.
- The server renders the phone layout on a guess: `lib/mobile-hint.ts` reads `Sec-CH-UA-Mobile` and the user agent
  (a phone, not a tablet), the root layout passes it to `Providers`, and `useIsMobile` (`hooks/use-mobile.ts`) returns
  it on the server and while the page hydrates, then the browser's own answer. A phone gets the list in the HTML
  itself, so nothing swaps once the scripts run; a wrong guess (a narrow desktop window) is corrected right after
  hydration.

## Components

shadcn/ui in the `radix-nova` style on Radix primitives, generated into `src/components/ui` and then
changed where the defaults fell short:

- `sidebar.tsx`: the sheet title and trigger label take translated text; `SidebarInset` is a `div`, so each
  page has exactly one `<main>`; 240 px wide, 56 px folded. Group labels are the `overline` in `fg-subtle` (the 70 %
  opacity default fails AA in dark). A menu button is the kit's nav item: 32 px (44 px in the sheet), 13 px `fg-muted`
  text, `accent` (surface-hover) under the pointer, `sidebar-accent` (surface-selected) with a `brand` icon when it is
  the page shown, and the global focus outline instead of the default inset ring.
- `table.tsx`: `scrollLabel` makes a table's scroll container a named, focusable region, its focus outline drawn
  inside its edge; a row is `accent` (surface-hover) under the pointer and `surface-selected` when selected.
- `kbd.tsx`: a key of the kit (`data-slot="kbd"`), mono 11 px on `card` inside a `border-strong` edge whose bottom
  is doubled, with the key-chip radius; it stands beside the action a shortcut triggers.
- `badge.tsx`: `info`, `success` and `warning` variants on the kit's tones (`brand-soft` with `brand`, `success-soft`
  with `success`, `attention-soft` with `attention`); `destructive` is `danger-soft` with `danger`; the shape is
  `rounded-full`, a state or a count. A state of a run, worker, plan, step, repo or decision is a `StatusBadge`, not a
  `Badge`.
- `button.tsx`: `default` is the ink primary (`primary`, `action-hover` on hover), one per view; `secondary` (and
  `outline`, the same button under shadcn's name) is `card` inside a `border-strong` edge; `ghost` is
  `muted-foreground` until it hovers `accent`, for toolbars, rows and icon-only buttons; `quiet-danger` is `danger`
  text on no fill, for a reversible stop (Cancel run); `destructive` is `danger-solid` with `on-danger`, darker on
  hover (`brightness-94`), only inside the confirm step of something permanent; `link` is `brand`. Sizes: `sm` 28 px
  (dense toolbars, table rows), `default` 32 px (page and card actions, the composer's Send), `lg` 40 px (dialog
  footers), `icon`, `icon-sm` and `icon-lg` square at 32, 28 and 40 px; every size has the control radius. Under 768 px
  every button but `link` is at least 44 px tall, and icon buttons 44 px wide too. `busy` sets `aria-busy` and
  `aria-disabled`, hides the button's own icon behind a turning `LoaderCircle` (still under reduced motion) and
  ignores clicks, so a busy submit button does not submit; the caller passes the -ing label ("Dispatching"). The
  focus outline is the global 2 px `ring`.
- `input.tsx`, `textarea.tsx`, `native-select.tsx`: a `card` fill inside an `input` (`border-control`) edge,
  `fg-subtle` placeholders, `muted` when disabled; an input or select is 44 px with 16 px text under 768 px (a
  call site that sets a height on desktop keeps it from md: `md:[&_select]:h-9`).
- `card.tsx`, `dialog.tsx`, `alert-dialog.tsx`, `sheet.tsx`, `dropdown-menu.tsx`: the kit's radius and elevation by
  role (Shape), with `duration-slow` for dialogs and sheets and `duration-base` for menus.
- `hooks/use-mobile.ts`: `useSyncExternalStore` instead of state set inside an effect, with the server's guess
  (`MobileHintProvider`) as its server snapshot; false where the browser cannot match media (unit tests).
- `tabs.tsx` (Radix tabs): a line style, the selected tab underlined in `brand` and set in a heavier weight; a tab is
  44 px under 768 px.
- `switch.tsx` (Radix switch): for a setting that applies once flipped. The track is ink (`primary`) when on and
  `border-control` (`input`, 3:1 on a card) when off, the thumb on `on-action` or `surface`, and the thumb moves, so
  the state is not told by colour alone; the focus outline is the global `ring` and the hit area 44 by 44 px. A
  `<label htmlFor>` names it.
- Menus (`DropdownMenu`) are not modal, so the page behind stays readable by assistive technology. Their items are
  44 px under 768 px.
- `command.tsx`: shadcn's Command (cmdk 1.1.1), written by hand from upstream since the registry could not be reached:
  a 52 px input row over a hairline, `overline` group headings in `fg-subtle`, 36 px items (44 px under 768 px) with
  the control radius, the icon in `fg-muted` turning `brand` and the row `surface-selected` when selected. The
  palette puts it in a Dialog itself, so upstream's CommandDialog is left out.

Shared pieces built on them:

- `components/states`: every data view goes through `useHubQuery` and `QueryView`. Loading shows a skeleton in the
  shape of the content inside `role="status"`, faded in 300 ms after loading starts (`animate-appear-late`) so a quick
  answer never flashes it: `TableSkeleton` is the header on `surface-sunken` and 44 px rows of a short reference, a
  title over its secondary line, a pill and a figure (`toolbar` adds the toolbar's search and chips),
  `ListSkeleton` puts the metric strip's 78 px cells above it. A 401 sends the visitor to `/login`; 403 shows the no-access
  state, 404 the not-found state, 5xx or no answer the error state with the request id and a retry button. Every
  state is the kit's EmptyState: the icon in a 40 px `surface-sunken` square (`danger-soft` or `attention-soft` for
  errors and no access), a one-line title in 15 px 600, at most one sentence in `fg-muted` and the actions, the
  primary one first, centred with 48 px above and below; alone it is a card, inside a `DataCard` it draws no frame.
  First use (`EmptyState`) names what is missing and offers the one thing to do next; its sentence, when it has one,
  carries only what the button cannot: the CLI command that fills the page, or who may act when the visitor cannot. It
  never explains what the feature is or how it works: the page, its controls and the first object made show that. The
  same holds everywhere: no subtitle, section description, dialog description or field hint that restates the
  title, the label or what the control plainly does. A hint stays when it carries a constraint (format, range, limit),
  a consequence (shown once, cannot be undone, audited) or a security fact. `pnpm lint` holds this for `messages/en.json`
  (`eslint/copy.mjs`): a key that names a description, subtitle, hint or intro must be in `eslint/copy-baseline.json`,
  whose `frozen` list only shrinks, or under its `carries` with the kind of fact it keeps and why. No results (`NoResults`) lists the filters in use as tags ("State: Done", "Search: deploy") and
  offers Clear filters.
- `components/data/data-card.tsx` and `data-table.tsx`: a list is one card (`DataCard`, `border`, `shadow-raised`):
  the toolbar on top, then the table, or the no-results, empty or loading state in its place, then the pager as its
  footer. `DataToolbar` is the list's search landmark, named after the list: the search field (256 px, the full
  width on phones), the filter chips with their counts, then the number of results on the right in 12 px
  `fg-subtle` tabular figures, said again in a polite live region. The table (TanStack Table v9, sorting with
  `aria-sort`, a caption) has its header on `surface-sunken` in 12 px `fg-muted`, 36 px, and rows of 44 px, 36 px
  with `density="compact"` (the audit trail), cells in `fg-muted`. A column's `meta` says what it holds: `primary`
  is the row's title (`CellMain`: the name in `body-strong` and at most one line under it in `caption`, `fg-subtle`,
  or `danger` for a failure; both end in an ellipsis and the column takes the width the others leave, so a row never
  grows past two lines), `numeric` sets a number, size, duration or time on the right in tabular figures, header
  too, and `actions` holds the row's buttons, which show while the row is hovered or holds focus (`.row-actions` in
  `globals.css`; always shown where nothing can hover and under 768 px). Sortable headers show their direction with
  a chevron, and the up-down chevron only under the pointer or focus (a 44 px target under 768 px). Columns listed in
  `columnClassNames` hide on narrow screens. The admin lists paged by the API keep their filters as a form
  (`FilterBar`, submitted with Filter so a screen reader moving through a select does not reload the list), drawn as
  the toolbar: labels in `caption` over 32 px fields. A table given `detail` (what a row shows under its cells, such
  as an account's usage limits) renders each row as a group of its own, a `tbody` (`data-row-group`) holding the row
  and, when `detail` gives something for it, a second row (`data-row-detail`) whose one cell spans every column: the
  two hover together (`accent`), the row's actions show while either is hovered, and a hairline parts the group from
  the next. The table's scroll region is then a size container (`globals.css`), so the detail's content is as wide
  as the region (`100cqw`) and sticks to its left edge: a table wider than a phone scrolls sideways under it and the
  detail stays in view.
- `components/data/data-list.tsx`, the kit's DataTable under 768 px: a table given `mobile` (a row as a phone lists
  it, `DataListRow`) renders, below 768 px, a named list of its rows in the table's order instead, under the same test
  id with `data-layout="list"` (`"table"` otherwise). A row is at least 60 px (52 px `compact`): the title in
  `body-strong` on one line with its tags, the state at the end of the line, and one meta line in `caption`
  `fg-subtle` (`danger` for a failure), both cut with an ellipsis and whole in their tooltips. The title links to the
  object's page and its link covers the row (an `::after` over the row; the focus ring is drawn on that cover), so a
  tap anywhere opens it, and the link is described by the state and the meta line; any other link or button in the
  row sits above the cover. The other columns are on that page: runs (the step's or plan's title, the state, "#12,
  plan, step 2" or the failure), plans (the plan run's badge, "id, 3/12 steps done"), the plan's steps, workers
  (slots in use and the machine), memories (the type, what it is about), skills (the version chip, the description),
  members (the admin and not signed in tags, the first grant and how many more). Rows without a page of their own keep
  their actions at the end as 44 px icon buttons named for what they act on: tokens (state, user and machine, Revoke,
  the user's page as the row's link), secrets (kind, what it sets, Expired, Replace and Delete) and the audit trail
  (the time at the end of the line, who did it to what). Sorting stays the table's; a phone keeps the order the table
  had.
- `components/data/filter-sheet.tsx`, the kit's filters under 768 px: `ToolbarFilters` keeps a toolbar's filters
  inline from 768 px and, below, puts them behind one 44 px "Filters (n)" button beside the search (pressed, on
  `surface-selected` inside a `brand` edge, while a filter is in force); the toolbar's result count moves to a line of
  its own under them, so the toolbar keeps to one row and a list's first row is on the first screen. The button opens
  `FilterSheet`, a dialog named "Filters" that slides up from the bottom (12 px top corners, at most 85 % of the
  height, its foot above the safe area): a 52 px head with the title and a close button, every group with its label
  above its 44 px chips (`useInFilterSheet`; a select's label through `ToolbarField`), then the result count (polite),
  Clear filters and Show results. Chips apply as they are pressed; Show results, Esc or a tap outside close the sheet
  and give focus back to the button. The admin lists' form (`FilterBar`) moves into the sheet whole, rows per page and
  the time zone note included, and applies with Filter, which closes the sheet unless a field is wrong (its error
  shows in the sheet).
- `components/status/status-badge.tsx`: one `StatusBadge` (`kind` and `status`) and one map per kind, run, worker,
  plan, step, repo, decision, proposal (open in `attention`, deferred, accepted, rejected, dropped) and curator (the
  night shift: running, on duty, idle, paused in `attention`, off without a charter; no pulsing dot, which the run
  itself carries); each state has a tone, a Lucide icon and its words under `status.<kind>` in
  `messages/en.json` and `vi.json`. Nearly every page loads that file, so a kind only one page shows keeps its map
  beside it and draws the same `StatusPill`: `change-badge.tsx`, the `ChangeBadge` of what an accepted proposal
  became (planned, opening pull request, waiting for the Judge, judging, judged, merged, left open in `attention`,
  closed), loaded with a proposal only, its words under `status.change`. The maps are `satisfies Record<...>` on the
  API's own types in `src/lib/api/schema.d.ts` (`Run["state"]`; `Worker["status"]` with online split into idle and busy;
  `PlanSummary["area"]` with pending and blocked; `StepReport["status"]` with blocked; `Decision["state"]`), and
  `useStatusText` reads the words through typed keys, so a state the API adds fails typecheck until it has a look
  and words. The pill is 22 px (26 px with `size="lg"`, beside an h1), the icon 14 px and `aria-hidden`; leased
  shows a still dot, and only a running run, a busy worker and an active plan run show the pulsing one. A plan's
  state comes from `planState` in `lib/plans.ts`: completed by its area, active while a plan run holds it, blocked
  when every step not done is blocked, pending otherwise. A status the hub does not know (a plan written by hand) is
  `OtherStatusBadge`, kept as written. `StatusIcon` is the icon alone with its word for screen readers, and the
  test ids stay those the e2e specs read (`run-state`, `worker-status`, `decision-state`).
- `components/data/identifier.tsx`: names. `Identifier` is a mono chip on `surface-sunken` with 4 px corners for a
  worker, branch, revision, session or hash, a link in text colour turning `brand` on hover when it has a page (on the
  hub, or with `externalHref` on a forge, in a new tab), with
  an optional copy button (24 px, a 44 px hit area under 768 px) that says what it copied in a toast and
  selects the text where the clipboard is refused (`useClipboard`, which every copy button of the web goes through). `RunRef` writes a run as `#N` in mono with tabular figures.
  `Tag` is a kind or a role (Admin, Plan run, Deploy, Blocking): an icon and a word on `surface-sunken` with 4 px
  corners, never round. `NAME_LINK` is the name in a table's first column or a list's primary cell: text colour,
  `brand` on hover.
- `components/shell`: the kit's AppShell. The sidebar (`app-sidebar.tsx`, links in `nav.ts`) carries the mark and
  "Evo Agent Hub" (Plex Sans 600, the mark at 24 px), the project switcher, then Home, Today, Inbox, Chats and the
  current project's Systems and Knowledge graph (project areas marked `top`, the core of a project one click from
  anywhere), the current project (Overview, Decisions, then the folds Business cycle: Signals, Problems, Opportunities,
  Goals and the plugin pages that name it, such as the Lean Canvas and the SRS; Development cycle: the plugin pages that
  name it, such as Tasks, then Plans, Runs, Loop, Merge queue, Releases, Cron jobs; Improvement: Insights, Curator;
  Knowledge: Agents, Memories, Skills, Browser; Apps: the pages of plugins that name no area and Plugins, section
  Plugins below), the hub (Workers, Org chart, My memories, Shared skills, then the fold Settings: Secrets, Accounts,
  Administration for a hub admin), and at the foot the fleet line and the account. All of it sits in one `aside` named
  by the hub's name, the links in its `nav`, so no link of the shell is outside a landmark. The Business cycle holds what to
  deliver, to whom and why; the Development cycle how it gets built and shipped.
  A fold (`NAV_GROUPS`) keeps areas under one row, so the sidebar fits a laptop screen: the
  fold's icon, its label and a `ChevronRight` in `fg-subtle` that turns down while open (no turn under reduced motion),
  its items below indented on a `sidebar-border` guide line. It opens on a click (a button with `aria-expanded`), by
  itself while the page shown is one of its items, and stays as the visitor left it: the two cycles are open until the
  visitor closes them (`NAV_GROUPS_OPEN`), the others closed until they open them, and the cookie `hub_nav_groups` keeps
  how they differ (a closed cycle after a minus), read by the server so the sidebar renders as it was; one opened by the
  page shown closes again once they leave it. Closed while it holds the page shown, its row is `surface-selected` with
  a `brand` icon. A closed fold's links stay in the page, `hidden`. On the folded desktop sidebar a fold is its icon,
  and a click opens its items in a menu to the right (the fold's name as an `overline` on top, the page shown
  `surface-selected`). A fold left with one item shows it on its own row. A closed fold shows its items' counts on its
  row, one pill a kind, said in words after its label, and a dot on its icon when the sidebar is folded, so a fold never
  hides a number. Inbox counts the decisions
  and the Curator's proposals waiting for the visitor's answer in `attention`, Runs the project's active runs in
  `running` (`nav-counts.ts`, through the same queries as the bell and the runs pages); a count is a round pill drawn for the eye, said in words to screen
  readers after the label, hidden at zero, and a dot on the icon when the sidebar is folded. The unread chat count
  (Home, Chats) is a button of its own beside the link (`unread-chats.tsx`): it opens Unread by chat, the six chats
  with the most unread messages (each a link to the chat, its count in a pill), then the settle chats as one row and
  the rest as "N more chats", both linking to `/chats`. The fleet line
  (`fleet-line.tsx`) reads `GET /v1/machines` like the Machines view and links there: "2 machines, 1 run" with no
  dot while nothing is wrong (a `running` dot while a run is held), "1 machine needs you, 2 of 3 online" with an
  `attention` dot once a machine is in a state a person acts on, "No machine online, 3 registered" with a `danger`
  dot, and "No machine yet" before the first (Machines view below). The
  project switcher and the account menu (login, hub role, role and visibility in the current project, theme,
  language, sign out) are the kit's switch: a bordered `card` control, the name over an `fg-subtle` line. The top bar
  (`site-header.tsx`) holds the sidebar toggle, the breadcrumb (13 px, slashes, the trail starts at the project; under
  768 px only its first crumb and the page itself, the page keeping up to three quarters of the trail while the crumbs
  before it truncate), the command palette's field, the page's LiveIndicator and the inbox bell. Page header below.
- `components/shell/project-switcher.tsx`: the switcher opens a popover (`ui/popover.tsx`, a dialog named "Choose a
  project", to the right of the sidebar, below the trigger in the phone's sheet) with a search field on top, focused
  as it opens, that keeps the projects whose name holds every word typed, the count said in a polite live region. The
  projects are a navigation of links, exactly those `GET /v1/projects` returns (the grants; every project for a hub
  admin): the tile, the name, then the role, "Visibility: Internal", the repos and the active plans in `caption`
  `fg-subtle`, and the open decisions as an `attention` count said in words. The counts come from
  `GET /v1/me/overview`, read when the switcher opens; a hub admin's project without a grant shows "No role" and its
  repos. The current project is `surface-selected` and `aria-current`. Outside `/p/<project>` the trigger and the
  sidebar's project group never sit empty while the visitor can open a project: `useSelectedProject` stands in with
  the project last opened in this browser (localStorage `hub.shell.project`) while it is still listed, else the first
  with a grant, else the first listed. Down from the field enters the list, the arrows,
  Home and End move in it, up from the first goes back to the field; the first Escape empties the field, the next
  closes. Home sits at its foot.
- `components/palette`, the kit's CommandPalette. The top bar's field (`palette-trigger.tsx`) reads "Search or jump
  to" with its key (⌘K on Apple devices, Ctrl K elsewhere, once the page has hydrated) on `background` inside a
  `border-strong` edge, 280 px from xl and 224 px at lg; below lg it folds to its magnifier, a 32 px square (44 px under
  768 px), the words kept as its name. It, Cmd K and Ctrl K open the palette from anywhere but the web terminal (and
  Ctrl K in a text field on an Apple keyboard, which cuts the line there), unless another dialog is open; the shortcut
  closes it again. `palette-context.tsx` holds only that state in the shell; the palette, cmdk and the dialogs it opens
  are a chunk of their own, fetched when the pointer or focus reaches the field or at the first shortcut. The palette
  (`command-palette.tsx`, `model.ts`) is a dialog on `surface-raised` with `shadow-dialog` and the overlay radius,
  640 px wide at 12 % of the height (the full width less 16 px gutters, 16 px from the top, on a phone): the combobox
  in 15 px (16 px on phones) with the busy loader and Esc (an X under 768 px), then the listbox in groups. Actions come
  first, only those whoami's grants allow: Run plan on each active plan with steps left where the visitor writes ("4
  steps left"; three while nothing is typed), Dispatch a step in each such project, Rerun on the visitor's latest failed
  or lost run of one step that no later run of the step replaced (Home's rule, "failed 5 minutes ago"), and Register
  worker with the writer role anywhere. Runs follow: those of the overview, in flight first, while nothing is typed or
  when looking in every project; the hub's search of the project (the runs list's `q`, which takes `#N`) once
  something is typed, asked 150 ms after typing stops, the request of the last query cancelled. Then Plans (active
  only until something is typed), Workers (the visitor's, those serving the project) and Go to (the project's pages,
  the hub's pages, and the projects while looking in every project or typing). An item is an icon, its name and a
  meta in `caption` `fg-subtle` at its end (a state, steps left, progress; the project first when looking in every
  project), with ↵ on the selected one. A query keeps what holds every word typed, case and Vietnamese diacritics
  folded; five items a group while nothing is typed, eight after. The palette starts in the page's project when the
  visitor holds a grant on it, else in every project; Tab and Shift Tab, or the scope at the foot, move through the
  projects of the grants and every project. The first item stays selected while groups load above it, until the arrows,
  Home, End or the pointer move the selection. Choosing an item opens its page, or the dialog its page opens (Dispatch,
  Run plan, Register worker) once the palette has closed; Rerun reruns as Home's does and says so in a toast. Nothing
  in it deletes, cancels, drains or revokes. Esc closes it and gives focus back to what held it, and a dialog it
  opened gives focus back there too. The foot says the keys (↑ ↓ move, ↵ open, Tab switch project; hidden under 768
  px) and the scope; a polite live region says how many results the scope holds; no match names the query and the
  scope, and a read that failed says some results could not be read. An item that a key also does from the page
  shows that key after its meta (G I on Inbox, G P and G R on the page's project's Plans and Runs, D on Dispatch a
  step there), and once something typed names it, a Help group offers Keyboard shortcuts.
- `components/shell/shortcuts.tsx`: the registry of every key the web answers to (`SHORTCUTS`) and the shell's own
  keys. G then H, I, P, R or W within a second goes to Today (`/today`), Inbox, the Plans and Runs of the project the sidebar
  shows (`useSelectedProject`; with none to open, a note says so), and Workers; after 400 ms
  without a second key a hint at the foot of the screen names them (for the eye, `aria-hidden`; under 768 px none).
  D opens Dispatch on a project's pages for a writer: the page's own where it registers one (`useDispatchShortcut`:
  the runs page's button, a ready step's Run this step), else the shell's, fetched at the first D. `?` opens the
  shortcuts dialog, also in the account menu and the palette: a dialog on `surface-raised`, 512 px wide, the keys by
  group (General, Go to, Actions) in a description list, each row the action, where it works when not everywhere, and
  its keys as `kbd`, "then" between the strokes of a sequence and the whole said in words for screen readers ("G then
  R", "Control K"); at its foot the switch Single-key shortcuts. Cmd K or Ctrl K, `/` and Cmd or Ctrl with Enter keep
  their handlers where they act; the registry gives their `kbd` its text (`shortcutText`). `ShortcutKeys` is a
  shortcut's keys beside its action, `aria-hidden` (the action carries `aria-keyshortcuts` where ARIA can say the
  key, and the dialog says every key), hidden under 768 px: on the sidebar's items while the pointer is over one or
  it has keyboard focus, in the runs page's Dispatch and a step's Run this step, in the account menu's Keyboard
  shortcuts, and on the palette's items.
- `components/shell/page-header.tsx`: the page head of the kit, one row. `title` is the one h1 (`page-title`, Plex
  Sans, wrapping anywhere for a long unbroken name), `status` the state of what it names (a `StatusBadge` at `lg`),
  `tags` its kind, role, counts and identifier chips, `actions` the page's buttons on the right (`ml-auto`), and `sub`
  one optional line under the row (`small`, `fg-muted`) that links the parent objects: a run's plan and step, a step's
  plan, or where the object stands (who changed a plan last, a worker's machine, a member's first and last visit).
  There is no eyebrow, no description paragraph and no rule under the head; the page shows what it is for, and parent pages are reached from the breadcrumb. The row wraps instead of squeezing: actions that do
  not fit beside the title move to their own line, still on the right, so a run's five controls never push the page
  sideways at 375 px. A plan's pages add their tabs under the head (`PlanHeader`). `leading` stands before the h1 and
  outside it, so the heading's text stays the name: an agent's avatar.
- `components/live`: the kit's LiveIndicator, in the top bar beside the bell. A page registers what keeps it current:
  its main query through `useHubQuery(..., { live: true })` (or `usePagedQuery`, `useLiveQuery`), a stream through
  `useLiveSignal` (the run page's event stream, with the log's Pause); a page that registered nothing shows none, and a
  query that does not poll counts for nothing. `live-model.ts` is the state machine: Live while updates arrive, which
  is how a page should be, so the indicator is then for screen readers only (`sr-only`, its status region still says
  each change); Reconnecting from the first failed read (TanStack's
  `fetchFailureCount`, or an error newer than the data) or while the log reads events instead of its stream (an
  `attention-solid` dot, "retry in 4s, polling every 5s"; "stream retry in 25s, polling every 1.5s meanwhile");
  Offline after 15 seconds of failures, or at once when the browser has no network (`danger-solid`, "last update
  2 min ago", Retry now), and it stays Offline until data arrives again; Paused while the person holds the log
  (`neutral-solid`, "by you", Resume). The clock is `useNow`, one ticker for every caller. The state's name is a
  `role="status"` region ("Updates: Offline") and the ticking words sit outside it, so a screen reader hears each
  change of state and not each second. Under 768 px the words fold away and the buttons keep their names for screen
  readers only. A live query keeps what it last read on screen through a failed refetch (no answer or a 5xx,
  `keepsStaleData`): the indicator, not an error state, says the page is not current; a 403 or 404 shows as before.
- `components/data/metric-strip.tsx`: the kit's MetricStrip, the counts above the runs and workers lists. One `border`
  container whose cells are divided by 1 px rules (a 1 px grid gap over `border`), four in a row from the lg
  breakpoint and two below; each cell a `caption` label with its icon, the `metric` figure and one `fg-subtle` line
  naming what is behind it. A zero is `fg-subtle`, a cell that needs a person (Review) is `attention` and the agents
  at work (Running, Busy) `running` with the live dot in place of the icon while above zero. A cell can carry a
  sparkline (`sparkline.tsx`, Recharts through shadcn's `ui/chart.tsx`: `chart-1` over a `brand-soft` area, a
  `chart-grid` baseline, a dot on the latest value); the cell is a `role="img"` named with every value, the chart
  itself is hidden from assistive technology, and it is loaded with `next/dynamic` behind a skeleton of the same 22 px,
  so Recharts is not in any page's first load. With `quiet`, a strip whose in-flight cells are all zero gives way to
  one line on `surface-sunken` ("All quiet. No run is in progress, queued or waiting for review." and Dispatch for a
  writer): the runs page passes it while no plan run is parked; the workers page does not, since its counts are the
  fleet's state and an offline machine must stay in view. A cell given `href` opens that page from anywhere in it: its
  label is the link, described by the figure and its line, with a cover over the cell, a chevron after the label and
  the cell on `accent` under the pointer; `display` sets the figure as it reads ("1.2 GB", "1,234") where the bare value
  would not.
- Chat home (`/`, `components/chats/chat-home.tsx`; docs/hub.md, Chat home): Home for every member is the workspace
  of an agent, with no top bar and no hub sidebar: a rail of the agent's tasks beside a main pane. It reads
  `GET /v1/me/chat-agents` (prefetched on the server when chats are on) and opens on the agent the visitor wrote to
  last, or the one `?agent=HANDLE` names; `?task=ID` names the chat open in the main pane, and a pick or a task opened
  rewrites both without a history entry (a pick clears the task), so a reload or a shared link keeps them. The shell's
  providers stay (the palette, the shortcuts, the sidebar's state): `AppShell` draws no `SiteHeader` on `/`, and the
  sidebar is the sheet it is on a phone at every width (`SidebarProvider`'s `sheet`), opened by the rail's menu button
  or Ctrl or Cmd + B, so the folded or open sidebar of the other pages is left as it was. With no agent, an EmptyState
  (`Bot`) says an agent shows once it is on a project the visitor may give work to and has a worker pool, with Open
  your projects (to the Projects card, `/today#projects`) and Go to Today; with chats off for the hub, another
  (`MessageSquareOff`) leads to Today. Each such state has the hub menu's button over it and the rail's foot under it,
  and carries the page's h1 "Home" for screen readers. Its parts:
  - `chats/home-rail.tsx`, `HomeRail`: the rail, 288 px on `sidebar` with a right border from 768 px. In order: the
    agent picker and the hub menu's button (`Menu`, "Open the hub menu", `aria-keyshortcuts` Control+B Meta+B); New
    task (outline, `Plus`), which opens the direct chat and puts the focus in its box; "Search tasks", which filters
    the rows by their title as typed; Direct chat (the agent's face, "Your chat with NAME"); then the agent's tasks in
    four groups under 11 px uppercase h2s: Needs you, Running, This week and Earlier; "Show older tasks" when Earlier
    has more than 8; then Group chats, the group and settle chats the agent is in (6 at most); and the foot. The tasks
    are the work chats of `GET /v1/chats` whose `agents` include the agent's handle, read every 10 s
    (`lib/home-rail.ts`, `homeRail`), each in the list's order, the latest active first. Needs you holds a task whose
    work is `needs_person`, failed in the last 7 days, or done with an outcome of `not_met` no member marked handled;
    Running the rest that run; This week the others last active since Monday by the viewer's calendar and time zone;
    Earlier the older ones. A task's row (`home-task`, at least 44 px): its state's dot, its title as the rail shows it
    (`railTitle`: without the @mentions it starts with, the link it ends with, or the "X + @y:" of a chat named after
    its first message), when it was last active, and a line with its state and what is left (Needs you) or what it
    waits for. A done task shows no unread count; another shows it in an `attention` pill, said in the row's name.
    The row is a link to `/?agent=HANDLE&task=ID`, which opens the task in the main pane and marks the row
    `aria-current`.
  - `app/(app)/home-rail-foot.tsx`, `HomeRailFoot`: the rail's foot, what the top bar holds elsewhere, composed in
    the app since the chat feature may not reach into the palette's or the inbox's: Search with the palette's key
    (⌘K or Ctrl K), LiveIndicator (shown only when the page is not current), the Inbox bell with its count, Today
    (`CalendarCheck`) and the account menu.
  - The main pane (`home-main`): a task as the task view below draws it (`app/(app)/home-task.tsx`, `HomeTask`), a
    group chat as its own page draws it (`ChatWithDecisions`), or, with no task, the direct chat in `chats/agent-chat.tsx`, `AgentChat`, without a picker of its
    own (the rail has it): the agent's start until the chat has a message, then `ChatView` itself, with its threads,
    outputs and interactive answers. Looking at an agent opens no chat: the first message opens the direct chat
    (`PUT /v1/chats/direct/{handle}`), sends, reads the chat's page again and shows the chat.
  - The task (`chats/task-view.tsx`, `TaskLine`, drawn through `ChatView`'s `line` slot in place of its head bar,
    its pinned card and its list; `chats/task-model.ts` holds the folding as pure functions). One scroll region holds
    the head (`chats/task-head.tsx`, `TaskHead`, testid `chat-header`) and the conversation. The head, in order: a
    source line in 13 px `muted-foreground` (the system's name, "Started" and when, a link to the message that asked,
    `/chats/{chat_id}?message={message_id}` in the direct chat, and Details, outline with `Info`, which opens the
    chat's members; under 768 px the back control stands first); the title as the page's h1 (18 px semibold, id
    `chat-title`); the state's pill with "Left:" and what the coordinator named as left (`work set --left`), "Handled
    by LOGIN" once a member marked it, and Mark as handled (default button, `CheckCheck`) while the outcome is
    `not_met`: it posts `POST /v1/chats/{id}/work/handled`, puts the card it answers in the work card's query and reads
    the chat list again, so the task leaves Needs you; a failure stays under the button. Then the work card's figures
    (time, runs, hop and cost against the revision's limits), Goal and Done when with "Not met yet" (an
    `attention-soft` tag) beside Done when for a `not_met` outcome, the open decisions (those asking the visitor
    answered in place), and Team: the coordinator (with "Coordinator", the work's pill, the runs and cost its asks do
    not account for, and the answer's first line), then each agent asked, once, in the order it was first asked (its
    last ask's state, the runs and cost of its asks, its last answer's first line, or "No result yet").
  - The task's conversation (an `ol` in the reading column): the work chat's main line, oldest first. Each hand-off
    sits where its question was, as a card (`task-delegation`): "@from asked @to" and the last ask's state, the brief
    (what the asking agent wrote, its question on the main line; the ask's goal until the feed holds it) clamped to 3
    lines with Read all (a link button, `aria-expanded`) when it may run longer, then the thread of the
    agent asked (its updates), the hand-offs that agent opened nested inside, and its result labelled Result. Every
    thread of a hand-off is read whole (`loadThread`) once the card names it. The hub's lines that repeat a message
    (`repeats`: the asked and answered lines) fold, each run of them, into one row "N hub notices" (a ghost button with
    `ChevronDown`, `aria-expanded`) that opens to them. A pasted log, a fenced block longer than 6 lines, shows 6: its
    lines that say "error" first, then its last ones, in their order, with "Show whole log, N more lines" under the
    message until opened. The coordinator's last message on the main line once the work is done (not one it forwarded)
    carries the label Answer (`success-soft`). The composer stays under it, as in the work chat.
  - The direct chat on Home: a thread of it that opened work (a message carrying `work`) keeps only the person's
    messages, one task card (`chats/task-card.tsx`, `TaskCard`) a task where the hub's work card sat, and the
    coordinator's last message after it once the work is done or failed; what the coordinator said meanwhile, the
    answers it forwarded (`forwarded_by`) and the hub's lines that repeat a message (`repeats`) are the task's, shown
    in the task. The card shows the state's pill, the title, what is left, the agents, the time and the cost, and Open
    task, which opens the task in the main pane (`HomeTaskContext` from `ChatHome`). A thread that opened no work
    shows whole, and the direct chat's own page (`/chats/{id}`) shows every message.
  - Under 768 px the rail and the main pane take turns: the rail is the first screen, with the page's h1 for screen
    readers; a task (or Direct chat, or New task) opens on the whole screen, and the chat's head, or the bar over the
    agent's start, has a back control ("Back to tasks", `ArrowLeft`, 44 px) in place of the link to Chats
    (`ChatBackContext` in `chats/chat-header.tsx`). `?task=` in the address opens the task's screen directly. Every
    control of the rail is at least 44 px there and the search field's text 16 px.
  - `chats/agent-picker.tsx`, `AgentPicker`: a ghost button, 44 px tall, with the agent's face, name and "@handle,
    project" in mono and `ChevronsUpDown` (with `title`, that title and the icon, drawn as the text it stands in), opening a DropdownMenu of radio items (face, name, handle and project), in
    the hub's order; its label names the agent and its project.
  - `chats/chat-start.tsx`, `ChatStart`: the agent's face at `xl`, the h1 "Chat with NAME" in 24 px, "@handle,
    project" and what it does, centred in the frame, then the composer (a `card` box with a 3-row textarea, the hint
    and Send with `ArrowUp`; Enter sends as in a chat, blank and over-long messages refused under the box), then the
    starters under a "Try asking" h2 (`Sparkles`): 44 px chips on `card`, two columns from 640 px. A starter fills the
    box and moves the focus there; it sends nothing.
  `e2e/home-chat.spec.ts` checks the pick, the start, the first send, an interactive answer on Home, the rail's groups
  and search, a task opened and kept over a reload, the state with no agent, and axe at 1440 and 375 px in light and
  dark on the rail, a task, the start and the chat; `e2e/mobile.spec.ts` the phone's turns between the rail and a task.
  Its "task view" test checks the task's head, team, hand-off card and notices, the answer, and Mark as handled;
  `task-model.test.ts` the folding of hub lines that repeat, of logs, and of the direct chat to one card a task.
- `components/home/today-card.tsx`, Today, the first card of the Today page (docs/notifications.md, Today): one read of
  `GET /v1/me/today` a visit, prefetched on the server with the overview and kept while the page is open (no polling,
  no refetch on focus), so what it lists stays under the visitor's eyes. A 48 px head (the h2, the window in
  `fg-subtle`: "Since you last looked", "Last 24 hours" or "Last 7 days", and Notifications on the right, to
  `/settings/notifications`), the summary in 15/22 px (the hub's English sentence; in another language the same
  counts in the page's own words, `home/today-model.ts`), at most eight rows (the kind's icon in its tone, the title as
  a link with the kind said to screen readers, the body clamped to two lines, the project in mono and the time), then
  one line: "You're caught up." with a `success` check, or that more changed than it lists. Once that line has been on
  screen with the page visible (an IntersectionObserver), the card posts `seen_until` to `POST /v1/me/today/seen`, once
  a reading, so the mark never passes an item the page did not show; a failed write is tried when the line shows
  again. A failed read stays in the card with Try again.
- `components/home`, Today (`/today`; Home until the chat home took `/`), the kit's MissionControl: Today first, then one read of `GET /v1/me/overview` (prefetched on the
  server with the machines list, then asked every 5 seconds while a run is in flight or a decision is open and every 30
  otherwise; the page's LiveIndicator query) and `GET /v1/machines` for the Fleet card. The page head is "Today"; under
  it the MetricStrip of five cells: Waiting on you (`attention`, the oldest of the visitor's open decisions named, waits left out),
  Running (`running` with the live dot, the run and its worker), Queued (the run that waited longest), Done in 7 days
  with the sparkline of `done_by_day` (UTC days, every value in its label) and Failed in 7 days with "and N lost" and
  the last failure's reason. With no run in flight and no decision open it gives way to the quiet line, which still says
  the week's figures. Then two columns from the lg breakpoint (300 px on the right, 340 px from xl), one below, in the
  order Needs you, In flight, Recent, Fleet, Projects; between md and lg Fleet and Projects sit side by side. Each card
  has a 48 px head (the h2, a count pill said in words, a link on the right) over rows of a 20 px mark centred on the
  text, the title over one `caption` line in `fg-subtle`, and what ends the row; in a card narrower than 576 px (a
  container query) the end moves under the line. Needs you lists only the open decisions asked of the visitor (`yours`: the person the agent asked,
  whoever owns the run) and disappears when there is none: the question links to `/inbox?decision=ID`, a plain click and the primary Answer (named "Answer decision
  #7") open the DecisionSheet over Home, loaded on demand (`next/dynamic`, asked for when the pointer or focus reaches
  Answer), so Answer then Send answer answers with the agent's pick. In flight lists the active runs (the agent at work
  first with the live dot, waiting and parked, queued): a plan run carries its tag and its steps done of the total as a
  bar; a waiting run says whose answer it waits for (the person asked, `asked_of`). Recent lists the runs that ended last, a failure's reason in
  `danger`, and Rerun (ghost, `RotateCcw`) on the visitor's own failed or lost run of one step where they write. Fleet
  ("Your machines") lists the machines the visitor's own workers run on, one per row: the hostname, the pills only
  when something is unusual, and three small meters (CPU, memory, free disk), or the last heartbeat when the hub cannot
  reach it (Machines view below); Projects each project of the grants with the role, active plans,
  repos and open decisions. A member without a grant sees the EmptyState that says a hub administrator grants roles,
  with their login to copy; a hub admin without one is sent to Administration. The pure parts are `home/model.ts`.
- `components/admin`, Administration (`/admin`), the review's F6: what an admin acts on, not the database's tables. One
  read of `GET /v1/admin/overview`, prefetched on the server. Under the area's tabs and the head "Hub administration",
  the MetricStrip of five cells, each opening its page: Members (those seen within 30 days), Live tokens (how many
  expire within 14 days), Workers (how many are offline), Blob storage (the bytes of the bucket's distinct objects, to
  Diagnostics) and Audit rows of the last 24 hours. Then two columns from the lg breakpoint (3 to 2), one below, of
  Home's cards with a 48 px head. Needs attention lists, the most pressing first, rows of a 20 px mark in its tone,
  the title over one line of facts (each wraps to a second line before it is cut) and a chevron; the title's link
  covers the row and opens the list already filtered: a project whose newest graph build failed (`danger`, its build
  history on Failed, `/p/{project}/kg?builds=failed#build-history`), offline workers (`danger`,
  `/workers?status=offline`), tokens expiring within 14 days (`attention`, `/admin/tokens?state=expiring`), a project
  that failed lately but built since, tokens unused for 90 days (`?state=unused`), people granted access who have not
  signed in yet, and blobs waiting to leave the bucket (no page lists them, so no link). Its count pill counts the
  `danger` and `attention` rows; with nothing to list it says "All clear." with a `success` check. Access by project
  lists every project with its grants by role, each opening `/admin/members?project=`. No table name shows here; the
  foot links Diagnostics (`/admin/diagnostics`, the Overview tab still selected): the rows of every table
  (`GET /v1/admin/stats`) in one DataCard, the name in mono, the area of the hub it belongs to (by prefix, so a table a
  later revision adds lands in one), the rows in tabular figures and the totals at its foot, a list under 768 px. The
  pure parts are `admin/overview-model.ts`. The knowledge graph's Builds tab (`/p/{project}/kg/builds`) reads top
  down by what a person comes for: a banner only when the builds need a word (the build running or waiting for a
  worker, how long and who queued it, how many wait after it; or the newest build when it failed, in `danger`, with
  its error and the build the pages still read), then the MetricStrip (nodes and edges of the graph in use, the
  latest builds that succeeded, in `attention` when most failed, and the median run of a successful build with its
  sparkline), then the Graph in use card (content hash, artifact, time, pushed runs, config) beside Commits read, then
  the build history with All and Failed (the kit's segmented control, `?builds=failed` through the History API;
  `/kg?builds=` of old links redirects there; a failed build's error is the second line of its Build cell), and last
  the graph's shape, its 10 largest combinations with a bar against the largest and Show all for the rest. Failed
  reads the project's latest failed builds on their own, so a failure older than the latest builds still shows.
- `components/kg/kg-explorer.tsx` and the `explorer-*` files beside it: the knowledge graph explorer,
  `/p/{project}/kg`, where the sidebar's Knowledge graph lands, so a person sees the graph at once. Under the page
  head (the h1, Read-only, then the tabs Explore, Builds and Review queue of `kg-header.tsx`) one bordered frame fills
  the height left (`100dvh` less the top bar and the gutters) and only its columns scroll: the rail (280 px) with the
  search on top (`SearchField`, `?q=` through `history.replaceState`, up to 25 nodes, best match first) and below it
  the graph's figures in one container (nodes, edges, clusters, the build it comes from; a pill only when the latest
  build failed or one runs), its kinds as `aria-pressed` filters with their counts, and the scope's list; the canvas
  in the middle with a 44 px toolbar (the trail Overview, the cluster, the node, each step a way back; the layouts the
  scope allows as the segmented control; full screen) over a dotted ground; the inspector (336 px) on the right while
  something is selected, closed with its X or Escape. Under 1024 px the parts stack: search, canvas (62 % of the
  height), inspector, rail. Three scopes, one canvas, the scope in the URL (`?cluster=`, `?node=`) through
  `history.pushState`, so back and forward walk the exploration and a view can be shared: the overview draws the
  level-1 clusters as circles in their cluster colour sized by members (square root), joined by their links (width on
  a log scale), each cluster keeping its three heaviest links and the others shown faint while it is hovered or
  selected; a cluster with parts draws its parts the same way, joined by the edges between their members, and a part
  (or a cluster without parts) its members as discs in their kinds' tones, the 600 most linked when it holds more; a
  node draws itself and its direct neighbours (the six most linked of each group of edge type, direction and kind, a
  hollow "+N kind" node for the rest) and each node the reader expands adds its own beside it while the others keep
  their places (`lib/kg/explorer.ts` merges the neighbourhoods, up to 400 nodes). sigma.js 3 (WebGL) over graphology
  draws it, the one canvas of every view of the graph (`sigma-canvas.tsx`, loaded with next/dynamic once the canvas
  mounts; `lib/kg/explorer-graph.ts` turns the scope's elements into its graph and `lib/kg/canvas-graph.ts` lays it out
  by force with ForceAtlas2, in rings or as a tree, colours read from the tokens of the theme in use). Every node is a
  disc in its kind's tone, the kind said in text beside it; a ring marks the node the view grew from (`brand`), a node
  expanded (`fg`) and a hub (`fg-muted`), and a "+N" node is hollow. Labels keep their size on screen whatever the zoom
  and never cover each other (`canvas-labels.ts`): the node selected or under the pointer shows its label first, then
  its neighbours, then the largest; a label without room waits for a zoom or a pointer, and one near the right edge
  sits left of its disc. A file is named by its file name, with its folder when that name is generic
  (`kg/page.tsx`); the node a URL names by an alias reads as its own id once read. A click selects, a double click
  opens a cluster or expands a node, hovering lights a node's neighbourhood, dims the rest and names it with its kind;
  on the focused canvas the arrows step through the nodes, Enter opens or expands, Backspace goes up a scope, Delete
  hides a node, Escape clears, + and - zoom and 0 fits. The canvas is a labelled `role="application"` described by the
  keys; the rail's lists and the inspector (a cluster's kinds, parts and linked clusters; a node's facts and
  relations, each relation selecting its node or opening its group on the canvas) carry the same data, and selections
  are said in a polite live region. The legend sits bottom left as a `details`: the figures of the view, then what the
  marks mean.
- `components/feedback/toast.tsx` and `ui/sonner.tsx`: the kit's Toast through Sonner, mounted once in `providers.tsx`.
  Bottom right, 24 px from the edges (16 on phones), 380 px wide, z-index 60, on `surface-raised` inside a `border` edge
  with `shadow-popover` and 8 px corners: the tone's Lucide icon, a past-tense title in `body-strong` ("Run #13
  dispatched", "Access granted to octo"), one sentence in `fg-muted`, and a `brand` link back to what changed ("Open
  run", "Open member"), left out while that page is the one shown; a Dismiss button on every toast. A success closes
  after 5 seconds (Sonner pauses the timer under the pointer and while the tab is hidden); a failure stays until it is
  dismissed, titled with what could not be done ("Couldn't rerun #4"), then the words `useWriteFailure` chose, the
  hub's message and the request id in `code-small`. Toasts sit in Sonner's polite region ("Notifications"), which a
  modal dialog leaves readable; a failure is also `role="alert"`. Every write reports this way: dispatch, Run plan,
  rerun, cancel, take over, hand back, approve, drain, resume and revoke a worker, register a worker, grant and revoke
  a grant, revoke a token, answer a decision, mark as read, and copy. A failure inside a dialog that stays open is said
  in the dialog instead (`InlineError`), next to the button that failed; no page keeps an inline notice that only says
  something worked. `InlineError` and `useWriteFailure` live in `components/feedback/notice.tsx`, the confirmation of
  a destructive action (`ConfirmAction`) in `components/feedback/confirm-action.tsx` and a time in a table cell (`When`)
  in `components/data/when.tsx`, where every feature may import them; their old paths under `components/admin` re-export
  them until the files that import them from there are next changed.
- `components/data/visibility.tsx`: Visibility is the web's word for a label level, the reach of a grant (`max_level`)
  or of a memory's label. `VisibilityLevel` shows the default ladder's levels as Public, Internal, Customer and Secret
  (the same words in both languages, as the CLI's terms are English) with the code in the tooltip and in `data-level`;
  a level a project named itself shows as written. `VisibilityTag` is "Visibility: Internal" beside a project's title.
  API fields, URL parameters, form values (the grant dialog's options) and test ids keep the codes.
- Plans, the list (`plans/plans-list.tsx`, `plan-row.tsx`, `plans-toolbar.tsx`, the pure rules in `lib/plan-list.ts`):
  one list of the project's plans, no table and no split by status. The head says "Edited from the CLI" under the title
  in place of the read-only banner; the rows hold no button, only a 24 px tick box before the name. The toolbar: Open or Completed (the kit's segmented
  control, each with its count; Open is the default), the search over name, goal and id (`/` focuses it), then Owner
  (the last editor), Problem and Repo, Group (none, problem, owner or repo) and Sort (last changed, the default; progress;
  name), in the "Filters (n)" sheet under 768 px. Every choice is written to the address (`?view=completed&repo=api`)
  with `history.replaceState`; a value the page does not know reads as the default. Grouped, each value is a section
  under a `surface-sunken` heading with its count, problem codes in number order, the plans without one last; a plan
  with two problems shows under both. A row, at least 56 px high, its name's link covering it:
  - the name (the title, else the goal's first sentence, cut to 120 characters) in `body-strong`, the slug in mono
    `fg-subtle` under it when they differ, and an icon-only mark of the plan's active run or system trace beside the
    name (`Play` in `running`, `Pause` in `attention` while it waits), linked to the run and named in full;
  - the current step, "Step 7 of 8: title" in `muted-foreground`, or in `danger` with a `Ban` icon and "Blocked:" for a
    screen reader when that step is blocked; "All 8 steps done" when none is left;
  - the step strip (`StepStrip` of `plans/progress.tsx`): one 8 px high mark per step in plan order, filling the column,
    done `success-solid`, in progress `running`, blocked `danger-solid` (the red of the step text), to do a
    `border-strong` outline on `card`, descoped hatched in `neutral-solid`; it is one `img` named by its counts ("Steps:
    10 done, 1 in progress, 1 blocked, 8 to do"), with "10/20" after it;
  - the problems, the last editor in mono and the last change: the time today, Yesterday, the weekday within the week,
    then the date (its year when not this one), the full time in the tooltip; the server writes the date, so the first
    render matches.
  A plan whose steps are all done is drawn in `muted-foreground`. From 768 px the row is three columns (name and step,
  strip, meta); on a phone they stack and the problem chips move to the end of the meta line.
- Plans, the peek panel (`app/(app)/p/[project]/plans/plan-peek.tsx` and `peek-sections.tsx`, handed to the list by
  `plans-route.tsx` because it joins plans and runs): from 768 px a click or Enter on a row opens a 480 px sheet on the
  right instead of the plan page (a click with a modifier still opens the page; on a phone a tap opens the page and
  there is no panel). `?plan=<id>` keeps it open across a reload; Esc, the overlay or `X` close it and focus goes back
  to the row's link, and the row stays `surface-selected` while it is open. The head holds the name, the slug, a
  `Maximize2` link to the plan page and a menu: Run plan (the plan run dialog, disabled with the lock's reason), Abandon
  (a writer's, not on an abandoned plan) and Copy id. The body: the last editor and time, problems and repos; the goal
  cut at 280 characters with Read all; the steps in plan order with a status icon each (the step strip's colours) and
  the active plan run's state at the first step not done; the 6 latest plan runs with state, time, cost and the
  failure reason in `danger`.
- Plans, selecting (`plan-selection.tsx`, `plan-write-dialog.tsx`, `plan-actions.ts`): a ticked row is
  `surface-selected`; with one or more ticked, a bar sticks to the foot of the list with the count, Close (only when
  every ticked plan is open and all its steps are done or descoped), Abandon (writers) and Clear. Each opens one
  dialog for the whole group (Abandon asks one reason, kept on each plan), then posts `abandon` or `complete` plan by
  plan with the revision the list showed. The dialog stays open on the plans the hub refused, each with its reason,
  and offers Try again; those stay ticked, the others are let go.
- `plans/plan-header.tsx`, `ReadOnlyNotice`: every plan page carries the kit's info banner on `surface-sunken`, a lock,
  the one sentence "Read-only. Plans change from the CLI with `evo harness step`; each change adds a revision." and a
  ghost Copy button that copies the command (`useClipboard` of `identifier.tsx`: it selects the command where the
  clipboard is refused, and says which in a toast). It is a `note` named "Read-only".
- `plans/step-board.tsx`, a plan's Steps: Board (by status, the default), List (in plan order) and Graph (the
  dependencies) in the kit's segmented control (`Columns3`, `LayoutList`, `Waypoints`), with the search and the Repo
  filter before it. The view is the URL's `view` (`view=graph`), written with `history.replaceState`, so Back leaves
  the page rather than undoing a view, and kept in localStorage (`hub.plans.stepView`) for the next plan opened
  without one; a `view` the page does not know, or storage that holds junk or refuses to be read, is Board without an
  error (`step-view.ts`). A filter's count of matching steps is said in a polite `aria-live` region in every view.
- A plan's Graph (`plans/step-graph*.tsx`, `step-inspector.tsx`, the pure model in `lib/plan-graph`), read only:
  - Loading. React Flow (`@xyflow/react`) and dagre (`@dagrejs/dagre`), pinned to exact versions, load with
    `next/dynamic` on the client only when Graph is chosen, so Board, List and the page's first load never fetch
    them (`step-graph-lazy.tsx`). The frame is 512 px high, 640 px from 768 px (`GRAPH_FRAME`); a `Skeleton` of the
    same height holds it while the chunk loads, and a chunk that fails shows a `danger` `StatePanel`, "The graph did
    not load", with Use Board.
  - Layout (`lib/plan-graph/layout.ts`, no React, no DOM, tested in vitest). Top to bottom: every step with no
    dependency it can draw sits in the first row, and a step sits below every step it depends on. Within a row the
    steps go in plan order from left to right where that adds no crossing (dagre orders them; a drawing whose rows
    mostly stand against the plan is mirrored). A dependency already implied through another one (1 to 6 when 6 also
    waits for 5, which waits for 1), one naming a key the plan lacks and one closing a cycle in a hand-written plan
    are not drawn but are still returned and listed in the inspector; a cycle never hangs or throws. Lines are
    routed by the layout, not by React Flow: square, running down through a row only in the lane dagre kept free,
    turning only at the middle of the gap between two rows, so no line crosses another step's box. Boxes are 264 by
    52 px, 30 px between rows and 24 px between columns. The same model gives each step Ready (pending, every
    dependency of the plan done), the dependencies not done, its ancestors and its descendants.
  - A step's box (`StepNode`): `card` with a `border-strong` edge and 6 px corners; the status icon in the tone Board
    gives it, the key in mono `fg-muted` with tabular figures, the title in 12 px over at most two lines (the full
    title in the tooltip and in the box's accessible name with its status), and a `success` Ready tag once it is
    Ready. A pending step still waiting has a dashed `neutral-solid` border; the selected one a `brand` border and
    ring on `surface-selected`. No coloured left edge, no gradient, no emoji.
  - Lines (`StepEdge`): 1.5 px `neutral-solid` with an arrowhead into the step that waits; solid when the step waited
    for is done, dashed (5 4) when it is not; 2 px `brand` when it joins the selected step.
  - The legend above the canvas (`Legend`): the count of steps in each of the four statuses with their icons, the
    Ready count, a solid sample "Dependency done", a dashed one "Not done yet", and "N dependencies not drawn" with
    why in its tooltip; at its end, zoom in, zoom out and fit as ghost icon buttons (44 px under 768 px), in the bar
    rather than over the canvas, so no step ever sits under them.
  - The canvas: `canvas` behind a dot grid in `border-strong` (16 px); a drag pans, the wheel scrolls the page and
    never zooms. It opens on the whole plan, centred and never past zoom 1, while that reads at zoom 0.6 or more;
    a larger plan (agent-hub's 29 steps) opens at 0.6 with its first row at the top and its first step in view,
    and the rest is a pan, a zoom out or Fit away; Fit always shows the whole plan (`lib/plan-graph/viewport.ts`).
    A link with `step=` then pans to that step. React Flow's attribution stays in its bottom right corner, 10 px
    `fg-muted` on `card` at 80 % (`.plan-graph` in `globals.css`: Tailwind's arbitrary variants read the
    underscores of React Flow's class names as spaces, so its classes are styled in plain CSS).
  - Selecting. A click, Enter or Space on a step selects it: the steps outside its ancestors and descendants dim to
    40 % (their lines to 35 %), and the search and Repo filter dim the steps they do not keep rather than hide them.
    The selected step is the URL's `step` (its key, `step=11`), replaced as `view` is; a link with `step=` and no
    `view` opens Graph with that step selected and brought into view. Leaving Graph drops `step`. A click on the
    empty canvas clears the selection.
  - The inspector (`step-inspector.tsx`): the key, the status pill, previous and next step in plan order, close; a
    `success` callout "Ready: every step it depends on is done." or Waits on the steps not done; Repo, Done at,
    Blocks progress; Depends on, every dependency the step declares, drawn or not (an implied or cyclic one says so),
    each a button that selects that step and pans it into view; Waiting for this; What to do, Verify, Evidence (its
    first three lines, then Show all), Note; the plan's acceptance criteria the step names, each quoted; and Open
    step page, a `brand` link to the step's page. It has no Run this step and changes nothing. From 1024 px it is a
    320 px column (384 px from 1280 px) on the right of the canvas in the same card, with an empty state
    (`MousePointerClick`, "No step selected") until a step is selected. Below 1024 px it is a bottom sheet (at most
    85 % of the screen high, its own scroll) that opens with the selection, puts the focus on the step's title, and
    gives the focus back to the step when it closes by its close button, Esc or a tap outside.
  - Keys. Tab reaches the steps (a 2 px `ring` outline); Up and Down go to the step of the row above or below whose
    centre is nearest, Left and Right along the row (`lib/plan-graph/navigate.ts`); Enter or Space selects; Esc
    closes the inspector and leaves the focus on the step. A step the focus reaches is panned into view.
  - Motion. Zoom and fit take `duration-base`, a pan to a step `duration-slow`; under `prefers-reduced-motion` both
    are instant, as the boxes' 120 ms fade is.
- `components/data/search-field.tsx` and `facet-group.tsx`: the kit's search input, a magnifier, the field and the
  `/` key while it is empty, a clear button once it holds text, committed after a pause or on Enter; and a facet as
  the kit's filter chips, a labelled group of `aria-pressed` toggles, 28 px with 6 px corners, the count after the
  label in `fg-subtle` tabular figures and in words for screen readers, the pressed one on `surface-selected` inside
  a `brand` edge in a heavier weight. Under 768 px the field, the chips and the admin filters are 44 px, with 16 px
  text in fields so phones do not zoom, and the field takes the toolbar's row beside "Filters (n)". `/` focuses the page's search field (`search-shortcut.ts`, the first
  registered one in document order; the knowledge graph explorer's search too) unless focus is in a field that takes
  text or a dialog is open. Filters live in the URL and change it through `window.history.replaceState`, which
  Next.js syncs with `useSearchParams` without rendering the page on the server again.
- `components/data/meter.tsx`, the kit's Meter: how much of a whole is used, 0 to 100, as a `rounded-full` bar 8 px
  high, a `border-control` edge on `surface-sunken` (the edge marks the whole in both themes), filled in `chart-1`,
  `attention-solid` (`warning`) or `danger-solid` (`danger`); each fill keeps 3:1 on its ground in light and dark.
  It is a `progressbar` (`aria-valuenow`, 0 to 100), named by `label` or by the element `labelledBy` names, with an
  optional `aria-valuetext`. The caller writes the figure beside it, in `METER_TEXT[tone]` (`foreground`,
  `attention`, `danger`), so the tone is never the only cue. It draws a measure, not a state: no pulse, no
  transition. The Accounts page (`components/accounts/usage-limits.tsx`) uses it for each usage limit of an account,
  in its row's detail: a line with `Gauge` and "Usage limits, reported 5 minutes ago" (with "Near its limit" or
  "Limit reached" as a badge when no bar says so), then one window per limit the hub kept, side by side as wide as
  the region allows (columns of at least 224 px) and stacked on a phone: the name ("Session (5 hours)", "Weekly, all
  models", "Weekly, Opus") and the share used on one line, the meter, and when it resets in `caption` `fg-subtle`
  ("Resets in 2 hr 51 min" within a day, "Resets Tue 7:00 AM" within a week, the date past that, "Reset ..." once
  passed, when it reads 0%). From 80% the meter is `warning`, at 100% or at the limit the CLI rejected `danger`, and
  that window's figure reads "Limit reached". A Claude account nothing reported for yet says "No usage reported yet"
  in one quiet line instead of empty bars.
- `components/data/segmented.tsx`: the kit's segmented control, for two or three ways to show the same thing (a
  plan's board or list, a diff unified or split, a memory rendered or raw). A labelled group of `aria-pressed`
  buttons on `surface-sunken` with 6 px corners, 24 px with 12 px text (44 px under 768 px); the pressed one sits on
  `surface` inside a `border-strong` ring. A select beside it is `ui/native-select.tsx` in Plex Sans, 32 px.
- `components/workers`: the workers pages poll the hub every 10 seconds (`refetchInterval`), the Register dialog
  every 2 seconds while its pairing code waits. Draining or revoking a worker asks for its name, typed out
  (`confirm-by-name.tsx`). The heartbeat strip (`heartbeat-strip.tsx`, the logic in `heartbeats.ts`) draws the
  minutes the hub recorded for the machine (`machine_samples`), never what a tab happened to read: the last 24 hours
  in 96 bars of 15 minutes, a bar whose minutes all had a heartbeat a full `success-solid` bar, one with a missed
  minute a short `danger-solid` bar, one from before the hub recorded anything a 3 px `neutral-solid` stub. One image
  named with the counts and the gaps, the counts and the latest gap written out under it. A worker's page draws the
  strip of its machine, the minutes that worker sent, with a link to the machine's page. On a worker's page its owner flips "Only runs
  dispatched from the web" (`dispatch_from`) with a switch in the Scope card; the switch moves once the hub answered
  and the worker was read again, the result is a toast, and nobody else sees the switch, only the value in "Who
  dispatches". A worker's page reads top down: the header with Drain, Resume and Revoke (their confirm dialogs say what
  each does, so no note above the cards repeats it), notes only for what is unusual, then the facts in two columns from
  `lg` (Scope on the left beside Runtimes over Version, so the three end level), Recent runs, the heartbeat strip and
  Checkouts at the full width, and for its owner Sharing and Settings last. Checkouts (`checkout-list.tsx`) groups the
  repositories by project (`project/repo` in the heartbeat), in two columns from `sm` and three from `2xl`; the
  directory they all sit in is said once under the heading and a row keeps only what differs, and a list longer than
  16 shows its first 12 and "Show all". The Version card (`version-card.tsx`) gives
  the release, the commit its daemon's install was built from as an `Identifier` chip linking to the commit on GitHub
  with a copy button, and one line on its updates: locked, or what the daemon last said of the tag nightly (the commit
  it waits to install, since when). Its owner locks the version with "Lock version", a switch at the foot of the
  Settings card that saves as soon as it is flipped (`version-lock.tsx`): it moves once the hub answered, a success is
  a toast, and what the hub refuses stays under the switch as an alert until the next flip (a 404 or 409 is a toast,
  since the page reloads to the worker as the hub holds it). A hub admin who is not the owner sees the card without the
  switch. Updates say only what went wrong (`self-update.ts`): an update that failed (`danger`, `CircleX`, with the
  daemon's error as it sent it), a daemon that cannot update itself (`attention`, `RefreshCwOff`, with its reason),
  and a wait of 12 hours or more for an idle moment (`attention`, `ClockAlert`). Each is a note above the cards and a
  pill beside the status in the list (`update-badge.tsx`; on a phone the icon alone after the name); a worker whose
  updates go as they should, an older daemon that says nothing of them, and a locked worker show neither.
- `components/secrets`, the Secrets page (`/secrets`, first in the sidebar's Settings fold): the head is the
  title, the count as a tag and Add secret; its sub line says the secrets are the visitor's alone and no value comes
  back. The visitor's own secrets sit in a `DataCard` table sorted by name: the name in mono with the variable it sets
  or the https prefix and the user git sends as its second line, the kind as a tag (`Variable` or `GitBranch` and a
  word), the projects, the workers or "Any of yours", the end with an Expired pill once past, and when the value was
  last written; Replace (ghost) and Delete (`quiet-danger`) are the row's actions. With none, the empty state says what
  to add and offers Add secret and `evo-agents hub secret set`. Add and Replace open one form
  (`secret-dialog.tsx`): the name (adding only), the kind as two radio cards, the variable or the URL prefix and
  username, the projects the visitor writes to, their own workers that are not revoked, an optional end day (00:00
  UTC, as the CLI's `--expires`) and the value. The value is write-only: a password field without a `name`, never
  filled from the hub (a replace asks for it again, since the hub keeps no copy it could show), read when the form is
  sent and emptied at that moment whatever the hub answers. The PUT goes through plain state rather than a TanStack
  mutation, whose cache would keep the body (`hooks.ts`). The form repeats the hub's checks (`model.ts`), so nothing
  goes out while a field is wrong, and adding a name the visitor uses already is refused rather than replacing it; a
  refusal of the hub stays in the dialog, the saved secret is a toast. Delete asks first (`ConfirmAction`) and says
  that the leases still out are revoked and that the token should be revoked where it was made too; the result is a
  toast. A third kind, GitLab token for the hub (`forge`, `GitMerge`), is the token the merge queue drives merge
  requests with: its form asks for the URL prefix alone (never github.com), lists only the projects the visitor
  administers, names no worker (the row says "The hub alone"), needs an end day and takes one line.
- `components/merge-queue`, a project's merge queue on GitLab (`/p/{project}/merge-queue`, in the sidebar's Development
  cycle after Loop, `GitMerge`; plan gitlab-merge-queue). Its head carries three tabs (`TabNav`): Queue, Figures and
  Policy, the Queue tab counting what waits for an admin. Its queries live in `lib/merge-queue.ts` and its writes in
  `lib/use-merge-actions.ts`, since the Inbox answers the queue's notices too. The Queue (read every 15 seconds, the
  page's LiveIndicator query) puts an `attention` banner first for each repo whose breaker tripped (what tripped it,
  why, when, and Reset for an admin behind a `ConfirmAction`), then a reader's note, the MetricStrip (In queue, Merging
  now in `running`, Blocked in `attention`, After merge), then two columns from xl: the merge requests in a `DataCard`
  (filter chips by where they stand: waiting, merging, blocked, after merge, finished, and a repo select; the title with
  its `!iid` over why it waits, in `danger` when it is blocked or undone; the repo and target branch; where it comes
  from as a tag with the agent profile; its state as a pill; when it moved) and a 22 rem column with the breaker of each
  repo and the audit samples, those waiting first (OK at once, Faulty through a dialog with a note). A title opens the
  merge request over the list in a sheet (`?mr=ID`): its state, source and `!iid`, its GitLab link, an admin's Approve
  release (only while it waits in releasing with its UAT passed and the policy releases its repo by hand) and Revert
  (only after its merge, never a revert's, behind a `ConfirmAction`), why it stands where it does, its facts (branches,
  run, plan and steps, agent and model, head, the commit it was rebased onto and its rebases in a row, the commit it
  merged as, its UAT and PROD checks), the Judges' verdicts dimension by dimension with the risk, and its ledger newest
  first. The merge states are a map of their own (`badges.tsx`, `StatusPill`): running while the hub or a Judge works on
  it, `review` once merged and followed to its checks, `success` done, `danger` rolling back or reverting, `attention`
  blocked or paused, neutral waiting, outline reverted or closed. Figures (`?days=` 7, 30 or 90 by a `Segmented`) sums
  the merges, reverts, rollbacks and Judge misses in a strip over a table by repo, agent and model with the wait in the
  queue and the time to UAT and to PROD. Policy shows the policy at its newest revision or `?revision=N` (each repo in
  auto or off with its target branch, PROD release and jobs, then the merge, Judge, breaker and audit keys, a key at its
  default tagged so), who wrote the revision and why in the head's sub line, the revisions with the keys each changed,
  and a comparison of two (`?from=N&to=M`, revision 0 being no policy). An admin writes the next revision through the
  form (`?edit=1`, `policy-form.tsx`): a field per key with its hint and default, the hub's checks repeated
  (`policy-model.ts`), auto not offered for a repo on github.com, a note, and `if_revision` so a revision saved
  meanwhile is never overwritten; the body keeps what the policy set and the admin left, and what differs from its
  default. A reader reads every page and gets no control that writes. In the Inbox, a notice of the queue
  (`merge_default_branch` with `details.ask` sample, release or revert, and `merge_paused`, `PowerOff`) carries its
  answer (`inbox/merge-notice.tsx`): OK or Faulty with a note, Approve release, Revert one of the suspects, Reset
  breaker, and the queue's link; once the queue says the question is answered, the notice says so instead.
- `components/agents`, a project's Agents (`/p/{project}/agents`, first in the sidebar's Knowledge fold;
  docs/hub.md, Agent profiles). An agent is drawn by `components/data/agent-avatar.tsx` (`AgentAvatar`): its uploaded
  image, or until there is one (and while it loads) the first letter of its name on its colour, in white or ink,
  whichever has the higher contrast on that colour (`inkOn` in `lib/agent-rules.ts`); round, as avatars are, and
  decorative beside the name. The list is one `DataCard` table: the avatar, the name with Default (a `Star` tag) for the
  project's own `@<project>`, and `@handle, description` under it; Limits, the axes it narrows as tags with each axis's
  icon (three, then `+N` whose tooltip names the rest; "Every permission" when none); the version; when it last
  changed. Deleted agents are one facet away (`?show=deleted`), since runs keep the agent they went under. An admin of
  the project gets New agent in the head; everyone else a note that only an admin changes agents. A member who writes
  to the project gets Chat (`chat-button.tsx`, `outline`, `MessagesSquare`) in each active agent's row actions, an icon
  button named "Chat with <name>" (at the row's end on phones), and in an agent's head beside Edit: it opens their
  direct chat with the agent as the Chats list's row of agents does (`hooks/use-direct-chat.ts`, which both share),
  with the composer focused; a reader of the project, and a deleted agent, get none. An agent's page puts
  the avatar before the h1 and `@handle` (copyable), Default, Deleted and `vN` beside it; About (the description and
  the instructions in mono on `surface-sunken`) and Permissions (each axis with its icon, what it governs, then "Every
  ..." or the allowlist as chips; an empty allowlist says Nothing allowed in `attention`) and Agent packs (each pack
  the agent attaches as `<plugin>/<pack>` in mono with its pinned version as a tag, or None; not on the default) on
  the left; the Avatar
  card (Upload image or Change image and Remove for an admin, each a new version, a toast), Details and Versions (who,
  when, and what each version changed against the one before) in a 22 rem column from `xl`; then Recent runs, the
  project's latest 200 runs kept to the agent's, which the route composes from `components/runs/agent-runs.tsx`. Edit
  (`outline`) and Delete (`quiet-danger`, never on the default) are an admin's; Delete asks first (`ConfirmAction`)
  and says the handle stays taken. New agent and Edit are one dialog (`agent-dialog.tsx`): the handle (creating only,
  after an `@`), the name, the description, the colour as round swatches of the hub's palette with a check on the one
  chosen, Auto (the hub picks by the handle; creating only) and a custom colour, the avatar (creating only; uploaded
  right after the agent is created), the instructions, the eight axes (`axis-field.tsx`) and Agent packs
  (`packs-field.tsx`). Each axis is All or Only
  these (`Segmented`); Only these lists what the hub has for it, read when the form opens (`options.ts`: the admin's
  secrets and `github-app`, the global and project skills, the workers they see, the pools they own or see a node of
  as `pool:<name>` and those workers' own labels as `label:<label>`, the models the workers list, the other projects of their grants, the API's tool words and
  runtimes), with a filter past eight, and takes a name typed by hand for what the admin cannot see, refused where it
  is typed when its shape is wrong. Agent packs lists the packs of the plugins the project enabled (`agent-packs`),
  each a checkbox with `<plugin>/<pack>` in mono and its title; a pack checked is pinned at the version installed,
  and a small select beside it pins another version the hub holds. A pack the agent attaches that the project no
  longer offers stays listed with No longer offered in `attention`, so the admin can remove it; at most 16, counted
  under the list. The form repeats the hub's checks and shows them once Save was tried; an edit sends
  only what changed with `if_version`, and Save stays off until something did. The project's default agent shows only
  its name, description, colour and avatar, with a note that it keeps every permission and no instructions.
- `components/systems`, a project's agent systems (`/p/{project}/systems` and `/p/{project}/systems/{slug}`, in the
  sidebar's first group after Chats; docs/hub.md, Agent systems). The list is one `DataCard` table: the name with its
  slug, the entry agent, the nodes and edges, the revision, when it last changed; an admin gets New system, which
  creates one at once with no form first ("System 3" at `system-3`, the lowest number free) and opens its designer.
  The project's default system carries Default, an outline `Star` tag beside its name: information, not a state, so
  no pill (`default-system.tsx`). An admin gets Set as default on each other row (an outline button named for its
  system, 44 px tall on a phone); it takes effect at once with a toast, with no dialog, since setting another undoes
  it. A project with systems and none of them the default gets one `attention` banner over the table, since nothing
  then handles its operations events.
  The system's name is the page's title: who may change the system clicks it to rename it in place (Enter or leaving
  the field saves it as the next revision, Escape keeps the old name), and a draft of the designer with other changes
  follows the rename instead of meeting a conflict (`system-name.tsx`, `use-designer.ts`). A system's page is its designer, drawn with `@xyflow/react` and loaded on demand
  (`designer-lazy.tsx`): a toolbar (Add, the palette of entry, agent, knowledge graph, curator and orchestrator, one
  each of those a system holds once; Undo, Redo, Auto layout with dagre; the save state; Test; Save), the canvas, and a
  24 rem side panel from `lg` (under the canvas below it) for the node or edge selected. Each kind has its own shape
  (`designer-nodes.tsx`): an agent is a 60 px circle holding its profile's `AgentAvatar` (the image, or the initial on
  the agent's colour; `Bot` on `muted` when the profile is unknown) with its name and pin (`@handle vN`) under it on a
  `background` chip, the orchestrator a 68 px circle with a `Network` badge and its words over it, a knowledge graph a
  208 x 56 tile with the knowledge-graph glyph on a `chart-3` ground, the entry a pill with `MessageCircle`, the Curator
  a dashed 52 px square with `MoonStar` and its words to its right; a node the Curator optimizes carries a `MoonStar`
  badge. A spec keeps each node's position as the top-left of a 220 x 76 slot, and the shape is drawn in its middle.
  Lines (`designer-edge.tsx`) run centre to centre and end on the shape with an arrowhead in their colour: Talks to
  `muted-foreground` solid, Orchestrates `chart-4` solid, Escalates to `chart-4` dotted, Reads `chart-3` dashed,
  Optimizes `neutral-solid` dotted; two lines between the same nodes bow apart. The Curator's lines are left out until
  the legend's Optimizes toggle (`aria-pressed`) draws them, or one of their ends has the focus. A line shows its
  words (kind and description) only while it or an end is hovered or selected, it has a problem, or a proposal touches
  it; otherwise a dot at its middle is its button (its words in `aria-label`). The pointer on a node or a line fades
  what it does not touch to 30 %. The legend sits at the canvas's bottom left with the kinds the system has. Auto
  layout puts the flow (entry and agents along Talks to) left to right in the middle with dagre, the orchestrator
  above the agents it directs and the Curator above the start, each graph under the agents that read it. A pin behind
  its profile shows Upgrade, a problem the hub finds shows on the node or edge it names in `danger` or `attention`,
  and the system's own problems sit over the canvas.
  Dragging from a handle marks the nodes an edge of some kind fits with that kind and draws only those; the panel's
  Connect to does the same without a mouse. The panel edits a node's label, its graphs, its edges and, for an agent,
  its config (name, description, instructions, runs on, model, skill, tool, starters), which saves a new version of
  the profile and pins it; an edge's panel edits its description. The hub checks the draft a moment after each change
  (POST validate); Save writes the next revision against the one the designer opened on, and a revision saved
  meanwhile shows a banner with Load latest and Keep mine. Test opens the entry agent's chat in a sheet, the chat
  home's frame with its interactive answers, and View trace shows the trace the message opened. Feature folders do not
  import one another, so the route hands the designer the config form, New agent and the chat
  (`app/(app)/p/[project]/systems/[slug]/designer-slots.tsx`). Tabs over the page switch between Design, Observe
  (`?mode=observe`; the designer stays mounted once opened, so an unsaved draft survives) and Ops (`?mode=ops`,
  `ops-panel.tsx`, loaded on demand). Ops shows a banner only when something is wrong: ops paused (the reason and since
  when, Resume for an admin) or at their daily cap (spent against the cap), or, on a system that is not the default,
  a neutral note with Set as default. Under it one card: the state, what the threads spent in 24 hours against the
  cap, the batches waiting and running, Pause ops for an admin (a dialog with an optional reason), and the settings
  form (`ops-settings.tsx`: a switch, then gather minutes, items that close a batch and the daily cap, each with its
  bounds under it and its error there, saved as the system's next revision; a reader sees them read-only). Recent
  batches follow (`ops-batches.tsx`): the cause, a Recurring tag, the state as a pill, items, when it opened and Open
  thread. Observe draws the saved
  revision read-only (`observer.tsx`, `observe-canvas.tsx`, the logic in `lib/systems-observe.ts`): each node shows
  its state (idle, working, waiting, failed, from the runs of the five newest traces) and its numbers (runs, p50, cost
  over the last 50 traces; queries for a graph, traces for the entry); an edge shows how often work crossed it and is
  drawn in `running` with a moving dash while a crossing is recent, a working agent's circle has a turning dashed
  `running` ring, which stands still under reduced motion; a crossing the design lacks is a dashed
  `attention` edge, to a dashed node outside the design when it reached one. Selecting a node shows its numbers in
  full in a side panel under its display name. Above the map Observe lists the system's work (see Observe: work and
  timeline below). The trace stream (`use-trace-stream.ts`) keeps it all current while the tab is in view and closes
  while it is hidden; nothing says it is live, only a line when it fails or ends. A
  trace's page (`/p/{project}/systems/{slug}/traces/{id}`, `trace-page.tsx`) gives its totals, a table by agent (runs,
  messages, tool calls, kg queries, cost) and the waterfall of its spans in the order of their tree, each with its
  run's link or its message's in the chat; a refused or off-design span is marked in `danger` or `attention`.
- `components/chats`, group chats (`/chats` and `/chats/{id}`, in the sidebar's first group after Inbox; docs/hub.md, Group
  chats): people and the agents of projects in one conversation. One frame for the list and a chat
  (`app/(app)/chats/layout.tsx`, `chats-shell.tsx`), so the list keeps its place from chat to chat: from 1024 px one
  window tall, the list in a column of 19 rem (21 from 2xl) and the chat beside it, each scrolling on its own; below,
  the list is the page at `/chats` and a chat the page at `/chats/{id}`, as tall as the window, with a back link before
  its face, on the row of the face and the title however the head wraps. The list (`chat-list.tsx`) is a card:
  Chats (the h1 while no chat is open, an h2 beside one) with the
  unread total as an `attention` badge and New chat (primary while no chat is open, `outline` beside one). Under it the
  row of agents (`agent-strip.tsx`): the agents the visitor may chat with one to one (not deleted, of the projects they
  write to, the project the shell shows first, each project's default agent first), each a 72 px button with its 40 px
  avatar and its name under it (two lines at most), and a tooltip with its name, `@handle` and project. Pressing one,
  or Enter on it, opens the visitor's direct chat with that agent (the one there is, or one the hub makes:
  `PUT /v1/chats/direct/{handle}`) at `/chats/{id}?compose=1`, which focuses the composer and drops the parameter; the
  agent of the direct chat shown has a `brand` ring and `aria-current`, the one opening a spinner over its face. The
  row is a `toolbar` and one Tab stop (the arrows, Home and End move along it) that scrolls sideways on its own, so the
  page never does at 375 px; while the agents load it shows five rounds, with none it says where they come from, and a
  project whose agents could not be read is named in `danger` with Try again. There is no online status on it (status
  shows only when something is wrong). A filter past six chats; then a row per chat (`chat-row.tsx`), the latest
  active first: its face (`chat-avatar.tsx`, 40 px: a direct chat's agent; a group's uploaded image, its members drawn
  while it loads and when it fails; else two of its other members as Messenger draws a group, one up on the right and
  one down on the left cut out by the card's colour; else the one other member; else the people icon on a neutral
  round), its name (a direct chat's agent's name as it reads now, a group's title), when its last message came (the
  time today, the weekday within the week, the date this year, else with the year, by the days of the page's time zone;
  the date until the page hydrates, the full time as its tooltip), and that message as "Author: text" (You for the
  visitor, one line without markdown; in italics "a message your grants don't clear", or No messages yet). Unread, the
  name and the line are semibold and the messages of others not read yet an `attention` count. The link's name is the
  chat's name with that count in words, its description the last message; the chat shown is `surface-selected` with
  `aria-current="page"`. The list is read every 10 seconds while shown; the sidebar's Chats item counts the same unread
  total, every 30. No chat is the EmptyState with New chat; from 1024 px the pane beside the list says to open one.
  A person's face anywhere in Chats (`PersonAvatar` in `author.tsx`) is their GitHub avatar from
  `https://avatars.githubusercontent.com` (the one image origin the CSP allows besides the web's own; the hub names it
  by GitHub id and proxies nothing), or while it loads, and when there is none or it fails, their initials on a
  neutral round. New chat (`new-chat-dialog.tsx`, loaded when first pressed) takes a title (one line, 120 characters),
  the agents of the projects the visitor writes to as checkboxes by project with each one's face (at most 10, a filter
  past eight) and people, searched and picked (`people-picker.tsx`): a search field over the people the visitor shares
  a project or a chat with (`GET /v1/chats/people`), each a checkbox with their face and login, at most 100 drawn (a
  search narrows the rest); one who could not be in a chat with the agents picked says why in the hub's words and is
  not picked (one picked already says it in `danger`), and a login typed that matches nobody listed is offered as it
  is. Enter in the field takes the login typed when listed, else the one row left, else the login typed. The people
  picked show under it as chips with their faces; the hub's refusal stays in the dialog with its words, and the chat
  opens once made. Members adds a person with the same picker, each row a button that adds them at once, who is in
  the chat left out. A chat (`chat-view.tsx`)
  is a card: its head, its messages, and the composer, the messages and the composer in the reading column (Spacing
  and layout), the head over the card's whole width with 8 px above and below it. A group chat's head (`chat-header.tsx`) puts its face first, 40
  px, as a button with a `Camera` badge (`chat-image-control.tsx`) whose menu says what an image takes (PNG, JPEG or
  WebP, at most 512 KiB) and offers Upload image, or Change image and Remove image once there is one; Remove asks
  first (`ConfirmAction`, loaded when first chosen). A file of another type or over the size is refused before it is
  sent, and that, or the hub's refusal, shows under the head as an inline error until the next try; a change is a
  toast, and the chat's image_changed event shows it to the other members at once. Then the title as the h1, the
  visibility its agents' projects give it, its agents' faces, who else is in it (Only you so far, alone), and Members.
  A direct chat's head is its agent's, laid out as a messenger's: its avatar (32 px), its name as the h1 (`lg`) on one
  line (cut with an ellipsis, the whole name in its tooltip) with a Direct tag (`Bot`) and Deleted when it is, under
  the name, and from 1024 px after it on the same row so the head is one slim row of 36 px, its `@handle` linking to
  the agent's page, its project and the visibility, and Details at the end of the name's row,
  which opens the members sheet as its Details: its agent and its person with nobody to add, take out or leave (a
  `Lock` note says to start a group chat for that), and the budget. Below 768 px Details is its `Info` icon (a 44 px
  target, its word kept as its name) and Direct its `Bot`, so the way back, the face, the name and Details share one
  row on a phone. Its composer says that every message goes to the agent, no @ needed. An agent's face or name opens
  its menu (`agent-menu.tsx`): a direct chat's face and name in the head, a group chat's agents' faces there, each
  agent's face and name in the members sheet, and an agent's face before its message. The menu names it (its face,
  name, `@handle` and project), then Agent page (`Bot`) and, while it is not deleted, Workers and pools (`Server`)
  and Accounts (`UserRoundCog`), which open the agent sheet (`agent-sheet.tsx`, on the right, 36 rem from 640 px, the
  whole width below; the members sheet closes for it) on that tab: its face, name, `@handle` and project with Agent
  page and Close, then the two tabs, each drawn by the route (`app/(app)/chats/[id]/chat-with-decisions.tsx`), so no
  feature imports another. Workers and pools (`components/agents/agent-workers-panel.tsx`, loaded when first shown)
  says where a run handed to the agent goes (a worker of the person who hands it the work, or one shared with them,
  that the list lets through), then for an admin of the project the worker axis as the agent form draws it
  (`axis-field.tsx`: All or Only these, the workers, the pools as `pool:<name>` with the nodes the visitor sees, the
  labels), Undo changes and Save, which is off until something changed and saves a new version against the one shown;
  an edit made meanwhile is refused (409), the panel shows the agent as it is now and says to choose again. Everyone
  else, and an admin for the default agent (every permission) or a deleted one, reads the axis as chips under a note
  that says why. Accounts is the agent page's Accounts card (`components/accounts/agent-accounts-card.tsx`), with the
  same rights; the project's default agent owns none, and its tab says so in a note. Messages
  (`message-list.tsx`, the line worked out by `line-model.ts`) sit in a `role="log"` region (polite) that scrolls on
  its own and Tab reaches, under a line for each day; it opens at the newest message, follows new ones while the
  visitor reads at the end and offers Jump to the latest when they scrolled up; Show earlier messages reads the page
  before. They read as a chat app's (`message-item.tsx`): the visitor's own on the right in a `brand-soft` bubble (the
  ground of their pressed reaction too) with no face and no name, the time above; anyone else's on the left in a
  `muted` bubble after their face (an agent's avatar or initial on its colour, a person's GitHub avatar or initials,
  the hub's mark) under their name (an agent's with its handle after it, no `@`, when the two differ; the hub's with an
  Automatic tag for what it says by rule) and the time. On those grounds `fg` reads at 17.2:1 and 18.1:1 in light, 14.9:1 and 17.0:1 in dark, a link
  (`brand`) at 5.8:1 and 6.1:1, 6.2:1 and 7.1:1, and `fg-muted` (list marks, quotes) at 6.1:1 at the least. Messages
  of one author on the same day within five minutes run on: the face, the name and the time show once, over the first,
  whose bubble turns a small corner toward them; each other one keeps a head for a screen reader alone (the message's
  name: who, then when) and gives its full time as the bubble's tooltip. A bubble is `radius-lg`, as wide as its text up to its
  column: anyone else's column is the reading column less the face, its cards and decisions as wide as it allows (46
  rem at most); the visitor's own is 85 % of the line, less from 768 px the room its actions take beside it; its text through SafeMarkdown
  (`components/data/markdown.tsx`: Markdown, never HTML) with inline code and code blocks on `card`, a code block or a
  table scrolling inside it. A member of the chat the text names is marked (`lib/mention-marks.ts`): an agent's
  `@handle` shows as its name, a person's `@login` or bare login as the login, never with the `@`, `medium` in `brand`
  on a tint of it, `radius-xs`; text in code, a link or a path keeps the name as written. A value the hub kept as the sender's
  secret (`[secret:NAME]`, docs/credentials.md) shows as a square chip of its name, mono `xs` on `muted` with `LockKeyhole`,
  no words added. A one-line preview of a
  message (the list of chats, a reply's quote, the composer's Replying to) drops the `@` of the members it mentions too. Right under the bubble, an interactive answer (an HTML output its
  agent marked; docs/hub.md, Interactive answers) shows as the page itself (`interactive-answer.tsx`): a frame
  `sandbox="allow-scripts"`, never `allow-same-origin`, the column's full width (the message then takes all of it), in a `card` box with a border and `radius-lg`, 320 px tall at first and then as tall as the page asks
  through the bridge `evo-answer/1` (`answer-bridge.ts`), from 120 to 1600 px; under it a caption in `xs`
  `muted-foreground` with `Sparkles`, "Interactive answer: name". It loads only once its message comes within 600 px
  of the viewport, a skeleton in its place until the page loaded, and a read the hub refused shows an alert line with
  `TriangleAlert` and Try again. A page that asks the agent (`sendPrompt`) sends the viewer's message into the
  answer's thread, where it shows as any of theirs; a failure is the hub's error toast. The same HTML not marked stays
  a chip that opens the viewer. It looks right in light and dark (the bridge gives the theme; the plugin kit's
  `evo-ui.css` gives the tokens) and at 375 px. Then, on its side: square chips for where it leads (`message-links.tsx`: a
  mention the hub refused in `attention` with the
  hub's reason (under an agent's message only one that needs a worker bound, since the hub says the rest in the thread
  and an agent's @ that hands no work is a name in its words), each GitHub pull request the message links, in a new tab), how far each run it handed work to is while
  that run is on its way (`message-progress.tsx`, by the hub's rule, for a visitor who may read the run: one polite
  status line per run, "handle got it, waiting for worker X" (the handle marked as in the text) or "in the inbox of the running turn" with a still
  neutral dot, then each step of its setup and working with the running dot, each in place of the one before; gone
  once the agent answers or the run ends, so a message nobody works on shows nothing), what the page puts under it (a
  decision), its reactions, and in a group chat, for a message that starts a thread, the faces of who replied, "3
  replies" in `brand` and when the last came, which opens the thread. React, the message's runs and Reply, from 768 px, are a `popover` box shown while
  the pointer is over the message, a key is in it or its picker is open: beside the visitor's own bubble at its top, on
  its open side (the line leaves it room), and over the top right corner of anyone else's row, as Slack draws them,
  since that message may fill the column; on phones they are a row of their own under it, 44 px each. The runs (`MessageRuns`: an agent's message's own run, the run each mention handed work to)
  are `Activity` icon links named "Run #N of @handle" or "@handle: run #N", so a run shows only when asked for. A group chat's line holds the messages that are no reply: Reply in thread
  (`MessageSquareReply`) opens the thread, where the replies live. A direct chat's line holds every message: the agent's
  answers, which the hub posts in the thread of the message they answer, sit right under it, and no thread needs
  opening; when another message came between (two tasks at once, an answer after the next question), the answer quotes
  what it answers above its bubble (`message-parts.tsx`: `CornerDownRight`, You or the author, one line of the words,
  the latest message of its thread before it by someone else), and the quote shows that message marked, or opens its
  thread when the page has not read it. Reply (`Reply`) on a direct chat's message answers it from the chat's own
  composer: a bar over the text says "Replying to <name>" with one line of it and Cancel the reply (Escape too), the
  hint under the box says the reply goes on in the same session, and the message goes in that message's thread, so the
  agent's session goes on; a message sent without Reply is a new task. Reactions (`reactions.tsx`) are the chat's one
  place for emoji (Style): a round chip per emoji with its count, the visitor's own pressed (`brand-soft`,
  `aria-pressed`), named by the emoji's name, the count and who put it ("Eyes: 1, by @reviewer"); pressing one puts the
  visitor's or takes it off, and Add a reaction opens a grid of 16 named emoji, the three an agent's run puts by rule
  first. A thread (`thread-panel.tsx`) is the message that starts it, a line with the count, its replies as bubbles that
  run on as in the chat, and a composer that answers in it; a column beside the chat from xl, 45 % of the chat's
  width by default (at least 22 rem), a sheet from the right below (up to 42 rem); it reads the whole thread once opened.
  The bar between the chat and the column (`thread-width.tsx`, a window splitter: drag, or the arrows with Home and
  End, double click for the default) sets its share between 30 and 70 %, kept in the browser for the next thread.
  Expand (`Maximize2`) in the thread's head gives it the whole chat view (the whole width as a sheet), its messages and
  composer kept to the reading column, and Collapse puts it back; closing the thread leaves the mode. `?thread=ID`
  opens one, and `?message=ID`, where a notice links, shows that message marked (a `brand` ring on its bubble) and
  focused: in its thread when it is a reply of a group chat or older than the page read, otherwise where it sits in the
  line. A chat run (the triage agent of a failed run) that asks ends its turn with a decision open: the kit's
  DecisionCard (`where="run"`) shows right under the agent's last message of that run, in the chat or in its thread, so
  one click answers it. The page composes it (`app/(app)/chats/[id]/chat-with-decisions.tsx`; the chats folder does not
  import the inbox): the decisions of the latest 12 agent runs are read, the newest 3 every 3 seconds while the chat has
  not ended. In the Inbox and on Home a
  decision of category `triage` reads "Triage run #N" and "project, triage of a failed run" where an author run's reads
  "Author run #N", and a `run_failed` notice that links to the thread opens it (Open triage thread). The composer
  (`composer.tsx`) is the kit's Composer on one row, as ChatGPT's and Claude's: Attach, the text area (one line at
  first, growing with the text up to 12 rem, then scrolling) and Send with its `kbd` (↵), Send only its icon below 768
  px (a 44 px target, its word kept as its name); the line under the box shows only while it has something to say. In every chat and thread Enter sends and Shift
  with Enter adds a line, as in messenger apps; Cmd or Ctrl with Enter sends too, and the Enter that ends an input
  method's word (Telex, `isComposing` or Safari's key code 229) sends nothing (`isChatSend` in `lib/keyboard.ts`). On
  a touch screen (`TOUCH_QUERY`: no hover, a coarse pointer) Enter adds a line and Send sends, the `kbd` hidden; with a
  keyboard the text area names Enter in `aria-keyshortcuts` and its description says it. Typing `@` opens the
  suggestions above the box (`mention-menu.tsx`: a listbox the text area drives through `aria-activedescendant`,
  grouped Agents, Projects, People, each with its face; the arrows move, Enter or Tab puts the name in with a space,
  Escape closes it, a polite region says how many there are); the line under the text says what the message will do ("Hands work to
  @reviewer.", with the agents past the hub's three named in `attention`) and the byte count past 12 KiB; a blank
  message or one over 16 KiB is refused in place, a refusal of the hub shows there with its words. A text file of a
  message (Markdown, plain text, JSON, CSV, YAML or code, attached by a person or sent by a run; not an image, a PDF
  or an archive, which open in the outputs' viewer only) has "Open NAME beside the chat" (`BookOpen`) under it: the
  document panel (`components/data/doc-panel.tsx`, `chats/doc-panel.tsx`) reads it in a column beside the chat from
  lg, the composer in reach, and in a sheet as a thread's below lg (split, a phone's height left no room for the
  messages); it takes the focus when it opens and Close gives it back, and while it is a column a thread opens in its
  sheet. Files of the chat with the same last part of their name (any case) are versions of one document, listed by
  the hub (`GET /v1/chats/{id}/doc-versions`) so a reload that leaves the first version out of the page's messages
  still finds it, and the stream adds a new one at once. A Markdown document has three views, Read, Marked ("Đánh
  dấu") and By line ("Theo dòng"); any other text has Read, in mono, and By line. A document with an earlier version
  opens on its changes (Marked for Markdown, By line otherwise), the latest against the one before, and when a new
  one comes (an agent sends the file it fixed back under its name) the panel moves to it by itself, says so in a
  polite status and shows it against the version that was shown. Marked renders the document as Read does with the
  words the shown version added in `success` on `success-soft` and those it removed in `danger` on `danger-soft`,
  struck through, each also named for screen readers ("Đã thêm:", "Đã xoá:"); a changed code block or table row is
  marked whole, with a bar on its start edge (`tracked-markdown.tsx`, `lib/marked-markdown.ts`), and the document's
  HTML stays text as in Read. By line is a unified line diff (`components/data/doc-diff.tsx`, `lib/line-diff.ts`)
  against the same version, rows on `success-soft` with + for lines added and on `danger-soft` with −, the text in
  `danger` and struck through, for lines removed or replaced, the words that differ in a replaced line on a stronger
  tint (`lib/word-diff.ts`), plain rows for the lines kept around them (runs of more than 8 folded behind a button).
  A legend over both says "Đã thêm" (green), "Đã xoá" (red, struck through), "Giữ nguyên"; +N −M sits in the bar.
  Selects pick the version shown and the one it is compared with, any earlier one down to the original. The Chat tab
  of an author run has the same panel, in a sheet on the right at any width, for its messages' files and the run's
  outputs, asked again every 3 seconds while the chat goes on (`runs/run-docs.tsx`). A version over 2 MiB is not read there: the message's files open it. Members
  (`members-sheet.tsx`) is a sheet: the agents (any member adds one of a project they write to from a select by
  project, or takes one out), the people (any member adds one with New chat's people picker, or by login; the creator
  takes others out; each may Leave, confirmed in `ConfirmAction`), the budget of its agents' runs over 24 hours (its
  creator changes it; anyone else reads it), and for a chat with a restricted project, that its notices name it and
  link only; a refusal shows at the top of the sheet, a change made is a toast. Live (`use-chat-feed.ts`, `feed-model.ts`): the page follows the chat's
  stream with an EventSource from the chat's last event when the page was read (Last-Event-ID on reconnect, an event
  seen twice applied once), reads `events?after=` every 2 seconds while the stream fails and tries it again every 30,
  and feeds the top bar's LiveIndicator; a message and a reaction arrive in place, a member change reads the chat
  again, and the stream's `end` replaces the composer with why the visitor can no longer read it. While the page is in
  view, what it shows is read (POST .../read), so its unread count and the sidebar's drop. A chat run's page carries
  the Chat run tag (`MessagesSquare`) and links back to the message it answers; the runs list shows it with that tag
  and "A turn of @handle in a group chat". A task run (one turn of a plugin's agent type on a task the plugin handed
  it; docs/plugins.md, Agent types) carries the Task run tag (`Puzzle`), says under its title that it works on the
  branch the hub recorded for it (`task/<id of the run the dispatch made>`, a later attempt's too), which the hub opens
  as a draft pull request, and the runs list shows it with that tag and "A task a plugin handed to @handle, on branch
  task/N", linked to the run's page.
- Work card, the work chats of agent systems (`components/chats/work-*.tsx`, `lib/work.ts`; docs/hub.md, Work chats
  and The work card). A work chat (kind `work`) is the chat the first hand-off of a trace opens. In the chat list
  (`work-list.tsx`) the work chats stand first, grouped under their system's name (`Network` icon, `xs` `fg-muted`), the
  open ones (running, needs a person, failed) by latest activity, the done ones folded under "N done works" (a native
  `details`, unfolded while the chat shown is one of them); the other chats follow under a rule. A work row's second
  line is its state as an 8 px dot and in words, then what it waits for ("Running: Waiting for @helper"); the dot is
  `aria-hidden`, the words carry the state. The state's look (`work-look.tsx`, `WORK_LOOK`): running `running`
  (cobalt, `CirclePlay`), needs a person `attention` (amber, `MessageSquare`), failed `danger` (`CircleX`), done
  `success` (`CircleCheck`); colour is only ever a state's and always with its word or icon, and nothing pulses: the
  page shows a live indicator only when its stream drops, as every chat does.
  The work chat's head adds, beside its title, the state pill and Work #N (the trace's id, a mono `Tag`), and over who
  is in it the system (linking to Observe, `/p/{project}/systems/{slug}?mode=observe`) and the coordinator (the
  system's entry agent, `@handle` in mono). The breadcrumb names the chat by the work's title too (`use-chat-title.ts`),
  the chat's own title until the card is read. Under the head the card is pinned (`work-card.tsx`) on `surface-sunken`:
  Work card, what the work waits for, and Show details / Hide details (`aria-expanded`); the figures in four cells
  (runs and cost of the trace's limits, hop of max hops, time); unfolded, the goal and Done when (or "No goal set yet"
  in `fg-subtle` italics), the sub-task table (agent, state as the run's pill, brief from 640 px, cost; the agent's
  name is the button that opens its thread beside the chat, a link to the chat that holds it otherwise), and the
  decisions: an open decision that asks the visitor is the Inbox's `DecisionCard` with its answer form, answered in
  the card (`app/(app)/chats/[id]/work-decision.tsx`); any other shows its state, question, who it asks and its
  answer, an Orchestrator's with the word Orchestrator. From 768 px the card opens unfolded, below it folded to its
  figures; its body scrolls inside 40 % of the window. Loading is two skeleton lines; a failed read is an
  `InlineError` with Try again, a 404 or 403 says the chat has no card the visitor can see without a retry.
  On the main line (`work-ask.tsx`, through `use-work-under.tsx`), the question that opens an agent's thread carries
  the ask card: "@lead asked @helper" (escalated, reassigned, refused by the hub), the sub-task's state, its brief,
  what the asked agent last answered in its thread ("No answer yet" in italics), and Open thread, which opens the
  thread panel on the right. An exception the Orchestrator took up sits under the first message of its run: its rule
  with `ShieldAlert` in `attention`, Deciding (`attention`) or Decided (`success`), and the Orchestrator's decision
  (answered, reassigned, asked the owner) with its words. Each event of the chat reads the card again 800 ms after the
  last; the card is read every 15 seconds while its work is not done. The composer says "Goes to @lead, the
  coordinator, unless you @ an agent".
  In the root thread, where the person asked, the hub's "Work card: {title}" message carries the card
  (`work-root-card.tsx`), refreshed by `message_changed`: the title, the state pill, what the work waits for, the
  totals (runs, cost, time) in `fg-subtle`, and Open work chat (`outline`, `ArrowRight`); once done the line reads
  "Done: 3 runs, $0.42, 12 min". No emoji anywhere in these cards; all their words are in English and Vietnamese.
- Dispatch and Run plan end with "Run as me on the hub" (`runs/as-me-field.tsx`, `UserRoundKey`), a checkbox card off
  by default whose line says what the agent gets (the owner's access on every project, hub admin when they have it)
  and never gets (their secrets, tokens and workers), and that it ends with the run; checked, a warning on
  `attention-soft` says the risk (what the agent reads may steer it with that access) and where to revoke it. The body
  sends `as_me` either way. A run that runs as its owner shows, in the side column after Usage, a Hub access card
  (`runs/run-access.tsx`) to everyone who reads the run: "Runs as octo" as an `info` pill ("Ran as octo", neutral,
  once it ended), what the agent may do, who let it (the owner, the one member who may), since when
  (`as_owner_since`) and when it ends; the owner alone gets Revoke (`quiet-danger`, `ShieldOff`) while the run is
  active, through `ConfirmAction` that says the token ends at once and the command that lets it again, then a toast.
  The run's head carries the same pill while the run is active, and the Credentials card names the run's own token
  Hub account (`UserRoundKey`) with the variable it sets.
- The dispatch forms (Dispatch, Run plan, New plan and Revise with agent) have an Agent field (`runs/agent-field.tsx`,
  the picker in `agent-picker.tsx`, loaded with the form): the project's agents that take runs, the default first and
  picked, the avatar of the one picked, its description and what it limits. The workers the form matches and pins are
  those the agent allows (and, for an agent that limits tools, skills or models or has instructions, only those whose
  daemon says it applies agent profiles, as the hub's claim does), the model suggestions its models when it limits them,
  and what it refuses (a runtime or model it leaves out, none of the visitor's workers left, for an author run the skill
  create-exec-plan, a deleted agent) is said under the field in `danger` while the footer says the agent refuses the
  dispatch and the submit button stays off. A body names `profile` only for an agent other than the default, so a
  dispatch that picks none reads as before.
- `components/runs`: a run is in one of the API's states, waiting (a plan run's agent asked its owner a decision) and
  parked (nobody answered for 24 hours) included; both show in the running phase of a run's timeline, under their own
  name, on an `attention` node. The runs pages ask the hub every 5 seconds while the project (or the step, or the worker) has an
  active run and every 30 seconds otherwise; the list's facets (active, review, done, failed or cancelled) and search
  are the API's own filters, so a page of 50 runs comes back with the count of each state. A run's state is a
  `StatusBadge` with an icon and a word. The Dispatch dialog lists every pending step of a plan in plan order and folds the done,
  in progress and blocked ones away; a step that is not ready keeps a disabled checkbox and says why. Its footer says
  which of the visitor's own workers could take the runs now, from what their heartbeats report, the way the hub
  matches them at claim time. The Dispatch and Run this step buttons show only for a writer of the project (whoami's
  grants); the API decides again on every dispatch.
- `components/runs`, plan runs (`plan-run.tsx`, `plan-run-dialog.tsx`, shared fields in `dispatch-fields.tsx`): Run plan
  sits in the plan page's header (`PlanHeader`'s `actions`), only for a writer. It is shown but locked, with the reason
  in words beside it, while the plan has an active run of any kind or no pending step (`planRunLock`). Its dialog
  first says what the run will do (`planRunScope`): the steps not done, by status; each repo with the branch the plan
  names, a repo on its default branch (main, master or the one registered for the repo) badged, a repo without a
  branch blocking; the checkpoint steps; and, in a warning box when a default branch is named, that the agent will push
  and merge into it there. Then runtime, model, mode, worker and timeout (2, 4, 8 or 24 hours of agent time). The model
  is free text with the models the visitor's workers list for the picked runtime as a datalist; a model typed with Any
  runtime is refused in the field, since a model name means something only to its runtime. The footer is the Dispatch
  dialog's outlook, for one plan run and a worker with a checkout of every repo. The plan page shows the active plan
  run in a banner between the read-only notice and the goal: run #N on its worker, its state as Queued, Running,
  Waiting for your decision or Parked (a badge with an icon and a word, and the banner's tone), the steps done of the
  total with a bar, the steps in progress, and links to the run and to the open decision (`/inbox?decision=ID`). The
  plan's active runs are read as the runs pages read theirs (every 5 seconds while one is active), and the plan itself
  as often while its plan run is. The plans list marks a plan whose plan run is active with an icon linked to the run. While a
  plan run holds a plan, Run this step on its steps is locked and names the run. A plan run's page names the plan and its step in
  progress in its head and, behind Details, lists the plan's steps grouped by status as Buildkite groups its jobs (the steps in
  progress or blocked first, one row each with a 16 px status icon, the one in progress `aria-current="step"`, then "6
  done" and "14 to do" as rows that open on their steps), its
  repos and branches, its model and the agent time used, and the open decisions it waits on (below); it offers no Rerun.
- `components/runs`, author runs (`author-run.tsx`, `author-run-dialog.tsx`, `run-chat.tsx`; docs/workers.md, Author
  runs): New plan sits in the head of a project's Plans page (the primary button there, and in the empty state, where
  the head's turns `outline`), Revise with agent (`outline`) beside Run plan in a plan's head, both only for a writer,
  and the command palette offers New plan for each project the visitor writes in and Revise with agent for an active
  plan once something is typed. Both open one dialog, Run plan's in shape: the request as a 16 px textarea on phones
  (several lines, at most 16 KiB of UTF-8, its byte count shown from 75 % of that), the runtime said rather than offered
  (Claude Code, the one an author run takes), the model field, the worker as a select of the visitor's own (an author
  run is always pinned; the one with a checkout of the project's harness and a free slot is picked first, one that
  cannot take it now says so), and 1, 2 or 4 hours; the footer is the Outlook for the worker picked, a project
  registered without its harness says why in an `attention` box, and the hub's refusal stays in the dialog. The toast
  links to the run's chat. An author run's page carries the Author run tag (`FilePen`), says under its title whether it
  writes a new plan or which plan it revises, and opens on a Chat tab, first in the session card (`?tab=chat` is where
  the notice author_waiting links): a head with whose turn it is as a pill (Agent is working with the live dot in
  `running`, Waiting for you in `attention`, Chat ended neutral), the plan and revision it wrote as a `brand` link, End
  chat (`outline`, confirmed in `ConfirmAction`) for the owner, and the run the chat goes on in once a parked run was
  resumed; then a `role="log"` region (polite) with the request, the agent's messages (a 28 px round `running` mark,
  SafeMarkdown on `card`) and the owner's (a neutral mark, plain text on `surface-selected` inside a `brand/20` edge,
  aligned to the end), each with its author and time, the agent's last one tagged Waiting for a reply while it waits;
  each decision the agent asked (an author run asks them before it has a plan, or after), as the kit's DecisionCard
  (`where="run"`) right after the agent's message that ended the turn which asked it, in the order asked, indented to
  the messages' text from `sm` and as wide as a message (46 rem at most): the answer form for the owner with the
  agent's pick checked, read-only for anyone else, and once answered the compact block with the answer; an answer is
  never a message of the chat as well. The pill then counts what waits ("2 decisions wait for you"), the reply box and
  End chat stay, and "Asked you" in the run's Trace shows the Chat with the card in view and focused;
  the typing dots while the agent works; then the owner's reply, the kit's Composer, which posts to the run that takes
  the chat's next message. From xl the Chat fills the session card as its peers do (`fill` on `RunChatPanel`): the
  messages take what the head and the reply box leave and scroll on their own, beside the side column; below xl they
  keep their own height. Anyone else reads, told who replies. The chat is read every 3 seconds until it ended and on
  each event of the run's stream; loading is a skeleton in `role="status"`, an empty chat says what it waits for, a
  failed first read is an alert with Try again, and a read that fails later keeps the chat on screen under a
  `danger-soft` line saying when it was read. The general composer is left out (the replies live in the chat) and an
  author run offers no Rerun. Home's Waiting for your reply (`home/author-waiting.tsx`, after Needs you) lists the
  visitor's author runs whose chat waits for them (`author_waiting` of the overview), the agent's last message as the
  row's link and Reply (`outline`) to the chat.
- `components/inbox`, notifications and decisions (docs/notifications.md): a bell in the top bar (`inbox-bell.tsx`) links
  to the Inbox with the number of unread notifications (99+ past 99) in an `attention` pill raised beside the glyph, never
  over it, read from `GET /v1/me/notifications/count` every 10 seconds; its accessible name says that number and the decisions waiting for the visitor's answer, and a polite live
  region says how many arrived when the number grows. The Inbox (`/inbox`, also at the top of the sidebar) lists the
  member's notifications 50 a page, refreshed every 10 seconds: the decisions and proposals still open first under
  "Waiting for your answer", as cards with their answer, then the notices and the decisions answered, expired or
  cancelled, newest first, as rows (`notification-row.tsx`). The header's counts (`inbox-counts.tsx`): unread, then
  each kind that waits (run questions, proposals, items to decide) as an `attention` pill that links to the Inbox
  filtered to that kind (`/inbox?kind=item`), so a number always leads to the rows behind it. The toolbar is one line
  with no card around it (`inbox-toolbar.tsx`): a search of titles and bodies (`q`, with `/`), the facets for unread,
  kind (Run questions, Notices, Proposals, Items to decide) and who handles it
  (`handler`: Anyone, Orchestrator, Waits on a person), and the project
  as a select, since a member of many projects would get a wall of chips; all of it lives in the URL like the runs
  page's, and a filter by run (`run`, set from a run's row) shows as a chip that clears it. The rows group by day of the
  page's time zone ("Today", "Yesterday", then the date) under a 13 px heading that stays under the top bar, each day in
  one frame with hairlines between its rows, and the notifications one run sent that day fold into one row ("Run #707",
  "5 updates", "2 unread", the newest title under it) that opens to each of them, with Open run and Only this run. A row
  is the kind's icon, the title on one line (two on a phone) and, while unread, the first line of the body; a row the
  Orchestrator of the default system holds adds an outline `Bot` tag under it (queued, or on it) and Open thread once
  its batch's thread opened (`ops-tag.tsx`); the project
  (from 1024 px) and the time sit at its end. A notice opens in place (the row is one button, `aria-expanded`) to its
  kind's tag, its facts, its body and its links; one that asks something of its reader (an answer of the merge queue, a
  baseline or an SRS version to review, a page that wants a sign-in) opens by itself while unread, and so does the run's row that holds
  one; the Curator's morning brief of each project stays folded to its first line. A decision or a proposal no longer open is a link to its sheet, with its state
  as a pill. Mark as read sits at the end of each unread row (and of a run's row, for its unread ones), shown from
  768 px while the pointer or focus is on that row; Mark all as read is in the header (Mark these as read, by id, while
  a filter is on). J and K move focus from row to row. An unread notification has a `brand` dot, the word Unread for
  screen readers and a heavier title. A notice of a push or merge into a default branch names its repo, branch and
  commits (seven digits, the full name for screen readers, five shown and the rest a click away); its body folds to
  three lines; its kind is a tag (an icon and a word, square corners), not a pill.
- `components/notifications`, Notifications (`/settings/notifications`, in the user menu above Autonomy; the top bar
  says Settings / Notifications): the member's settings, the hub's push configuration and their devices, read on the
  server. Cards, two columns from lg (fluid, then 360 px, 400 px from xl), one below in the order a member sets push up
  in (this browser, devices, quiet hours and summary, lock screen, the tiers, notices; each column is `contents` under
  lg so `order` places its cards). Push on this browser (`this-browser.tsx`, `push-browser.ts`) says one state: the hub
  sends no Web Push (no VAPID key), the browser cannot push, an iPhone or iPad outside a Home Screen app (the three
  steps to add it: Share, Add to Home Screen, open it from there), notifications blocked for the site, off with Turn on
  push for this browser, or on with Send a test and Turn off. Turn on is the only place the page asks for permission,
  first thing in the click as Safari requires; it registers `/sw.js` (`public/sw.js`: shows a push with its tag, a tap
  focuses the hub's tab on the page or opens it, a replaced subscription goes back to the hub), subscribes with the
  hub's key and adds the device named "Chrome on macOS"; this browser's device id is kept in localStorage, and a
  subscription the browser replaced is sent again when the page reads it. Your devices: newest first, This browser on
  its row, when added and last reached, Send test (a toast: sent, gone so removed, or the push service's words) and
  Remove in `quiet-danger`, confirmed in `ConfirmAction`. What pushes (`tiers-card.tsx`): each kind as a `NativeSelect`
  of Default (the hub's, named), Push now, Today and Inbox, Inbox only, applied at once with a toast; the kinds the hub
  pushes by default and Proposals and Today first with a hint each, the rest folded under "N more kinds", open when one
  of them was chosen. Quiet hours and summary (`schedule-card.tsx`): a switch with From and Until (`type=time`), the
  time zone as an input with the browser's zones as suggestions (a zone never chosen starts as this browser's, and an
  alias of the hub's, Asia/Saigon for Asia/Ho_Chi_Minh, counts as the hub's), the time of the summary push, saved
  together with Discard and Save; a wrong field is refused beside it and takes focus, the hub's refusal shows above the
  buttons. Lock screen: Hide details, a switch applied at once. Notices: the switches of the Inbox's dialog.
  For a member with a chat channel linked, the channels run across the page below the two columns, and push's own
  tiers card gives way to the table's push column (the lock screen and the notices move to the left column):
  a card for each linked channel and for push (`channels-card.tsx`, `ChannelCards`) with Linked or its devices and
  what the last 10 days would have done there under the tiers shown (sent now, in a digest, Inbox only); the table
  What reaches each channel (`KindTableView`): a row for each kind in three groups by the tier the hub suggests (Needs
  you, Progress, For reference only) with its count of the last 10 days, and a column for each linked chat channel and
  for push, each cell Now, Digest and Off as the kit's segmented control, pressed filled when chosen and outlined when
  suggested, applied at once; a kind a channel never gets says so in its cell; kinds neither needing the member, named
  first, got lately nor chosen fold under Show more; Back to suggested in the head drops every choice in one write.
  Scope of chat channels (`projects-card.tsx`): whether work the member only watches reaches the channels, the
  coalescing switch, then a switch per project with a link to `/p/{project}/notifications` (`defaults-page.tsx`: the
  project's defaults as the same table without push, shut for anyone but an admin of the project). Digest and quiet
  hours of channels (`digest-card.tsx`): the digest times as `type=time` inputs (add up to six, remove all but one,
  saved together), the weekend switch, and a switch per channel the quiet hours hold.
- `components/inbox/telegram-dialog.tsx`: Telegram in the Inbox's header, a `secondary` button that opens a dialog
  (docs/notifications.md, Telegram). It says where the member's link stands and offers what fits: on a hub without a
  bot an info box and nothing else; with no chat linked, Make a link; then the one-time link in `code-small` with Copy,
  Open in Telegram (a new tab) and a polite status that waits for Start until the link's time, while the dialog asks the
  hub every 3 seconds; once linked, the Telegram username and since when, with Unlink (`quiet-danger`), confirmed in
  place with Keep it linked and a `destructive` Unlink; and, once Telegram refused the chat, an `attention` box with the
  hub's reason and Make a new link. A refusal stays in the dialog (`InlineError`); a chat linked and an unlink are
  toasts. Focus goes back to the button when the dialog closes. A morning brief of the Curator is a notice of kind
  `curator_brief` (`Sunrise`), and the Curator's schedule names the last brief, with a link to the Inbox for the member
  it went to.
- `components/inbox/decision-sheet.tsx`: a decision is answered in a sheet, without leaving the page: from the Inbox's
  list at `/inbox?decision=ID`, the link every decision notification carries (the History API pushes it, so Back closes
  it), and from Home's Needs you, which passes the decision's project and when its run parks. It slides in from the
  right over the page, the whole width of a phone and 576 px from the sm breakpoint, on `surface-raised` with
  `shadow-dialog`: a 52 px top bar names the decision ("Decision #7", the dialog's name) beside a close button, then
  the card edge to edge. The question's heading takes focus once the decision is read; closing (the button, Esc, a
  click outside or Back) gives focus back to what opened the sheet, or, for a sheet opened by its URL, to the
  decision's link in the list. A link that names only the decision asks each project of the visitor's grants for it at
  once. Opening it from the Inbox marks its notification read.
- `components/inbox/mobile-decision.tsx`, the kit's MobileDecision: under 768 px the Inbox's sheet is a screen of its
  own instead (Home's stays a sheet), the phone's whole width and `100dvh` tall on `canvas`. A 52 px top bar on
  `surface`: Back to Inbox (a 44 px ghost icon button that closes it, like Esc and Back), "Run #12" in 16 px 600 as a
  link to the run, then the LiveIndicator (the decision is read every 10 seconds while it waits) and the bell. Then,
  the only part that scrolls: the state pill (`lg`) and the category, the project, plan and step on one 14 px line, when
  it was asked and when the run parks, the question as the screen's h1 in 20/28 px 600 (the dialog's name, focused
  once read), the context at 15 px, the options as radio cards with 14 px of padding (15 px titles, 14 px
  descriptions), the note in 16 px text so the phone does not zoom into it, and "What the agent did so far" folded:
  opened, it reads the run and its last 200 events and lists the last five things the Trace shows (`agent-digest.ts`
  over `buildTrace`; no moves between states, no runtime events shown raw, not the decision on screen), oldest first,
  one line each with its icon and time, then a link to the run's trace. A bar at the foot on `surface`, above the
  safe area (`env(safe-area-inset-bottom)`), holds Take over (when offered) and Send answer side by side, 44 px and
  15 px, with no `kbd`; the button submits the form above it (`form=`). Once answered the bar goes and focus comes back
  to the question. The card's `kbd` hides under 768 px everywhere else too (the run's page, Home's sheet).
- `components/inbox/decision-view.tsx`: the kit's DecisionCard, the same in the sheet, in the side column of a plan
  run's page and in an author run's Chat (after the agent's message that ended the turn which asked it). The head on
  `attention-soft` while the decision is open: the `StatusBadge` "Waiting for you" (for the run's owner; "Waiting for
  octo" for anyone else), the category as a tag, the run, project, plan and step as links with a quiet underline (on
  the run's own page only the step; an author run's decision without a plan says "Author run #N" and the run's title
  in place of the plan, and links to no plan, in the Inbox, Home's sheet and the phone's screen alike), then "asked 6 minutes ago, parks in 23 h 59 min", or
  "parked 3 hours ago" once the run has parked. When a run parks is the hub's to say (its decision wait is a setting),
  so the card reads it from `GET /v1/me/overview` while the run waits, or takes it from Home. The question in 15/22 px
  500; the agent's context as Markdown through the memories' `SafeMarkdown` (no raw HTML, no images loaded), clamped
  to four lines with Show more, and unfolded when focus moves into it. Under it, while the decision is open, its
  grounds (`inbox/decision-grounds.tsx`) on `surface-sunken` when the agent gave any: why it picks its option ("Why
  “Deploy now”:" and its reason), "Can be undone:" and how, or "Cannot be undone." (`OctagonAlert` in `danger`), and
  its evidence, each ref a link (`inbox/evidence-links.ts`): a run and an event of it, the files of the decision's run
  (`?view=outputs`), a problem's evidence, a memory, a repo's file through the knowledge graph's search, an https page
  in a new tab (`noopener noreferrer`, said to screen readers); a session or a transcript line is named, not linked.
  On the phone's screen the grounds read at 15 px and each ref is 44 px tall. For the run's owner the answer form: the options
  as the kit's radio cards (`border-strong`, `surface-selected` inside a `brand` edge when checked, 44 px under 768 px),
  the label and what the option does next, the agent's pick tagged "Agent's pick" (`brand` on `brand-soft`) and
  checked, so one click on Send answer answers with it; Clear the choice leaves the owner's words alone as the answer.
  Then a note for the agent (the answer itself once the choice is cleared; 4 KiB of UTF-8, counted past 75%), and the
  footer: "The agent continues as soon as you answer." (or that the parked run resumes), Take over, and Send answer
  with its `kbd` from 768 px (⌘↵ on Apple devices, Ctrl ↵ elsewhere, shown once the page has hydrated; Cmd or Ctrl with Enter sends
  from anywhere in the form, `aria-keyshortcuts` on the button). Take over shows while the owner may open the run's
  terminal (their run on a worker of theirs registered with `--allow-web-terminal`, in a state the hub opens a
  terminal in): it leads to the run's page on its Terminal tab (`?view=terminal`), or on that page shows the tab.
  Nothing chosen or written, or too many bytes, is refused beside the field; the hub's answer is a toast: "Answer sent
  to run #N" with a link to the run, or the refusal (403, 404 and 409 in the decision's own words through
  `useWriteFailure`, the hub's message as a detail), which stays until dismissed. After a 409 the card reads the
  decision again and shows it as the hub holds it. Once answered the card is one compact block: the head on
  `surface-sunken` with the Answered pill and "by octo, 2 minutes ago", the question in `fg-muted`, the option chosen,
  the owner's words, whether the worker has handed it to the agent yet (read every 10 seconds until it has) and the
  run that resumed a parked one; an expired or cancelled one says what happened. Anyone but the owner reads the
  context, the options (the agent's pick tagged) and why they cannot answer. A plan run's page shows its open decisions
  above the session, or at the top of the side column once Details is open (`runs/run-decisions.tsx`, "Waiting for
  your decision" and a link to the Inbox), read every 5 seconds while the run is active; a decision answered there, or
  found answered after a 409, stays with its answer until the visitor leaves.
- `components/inbox/wait-card.tsx`, The wait panel: a decision of category `wait` (a plan run's `evo-agents worker
  wait`) asks nobody anything, so DecisionCard hands it to this panel wherever a decision shows (the run's side
  column, the Inbox's sheet and phone screen, Home's sheet, the chat). Nothing of it says a person is needed: no
  "Waiting for you", no `attention`, no answer form. The head on `surface-sunken` with a neutral `WaitPill`
  (`status/wait-pill.tsx`, `Hourglass`) naming what it waits for: "Waiting on deploy 6/10", "Waiting on
  northwind-launch step 8", "Waiting on @ea-researcher", "Waiting on the merge check of PR #580", "Waiting until 09:00",
  "Waiting on canvas.claim"; then the category tag, the step and when it was asked (or who woke it: "hub woke it" once
  the hub answered). The headline per kind ("Waiting for GitHub Actions"), the agent's reason in 15/22 px, and "Nobody
  needs to answer: when it comes, the hub wakes the agent on the same worker." A timeline of four nodes: Asked, Parked
  (when the run parked, else that it parks at the end of the turn), the source (live while it waits, a `running` dot
  that keeps still under reduced motion), and The agent goes on. Then the source's card (`inbox/wait-sources.tsx`, one
  per `waiting_on.kind`), never raw JSON as its main content:
  - GitHub Actions (`inbox/wait-workflow.tsx`): the workflow as a link to its run on GitHub, the repo, branch, short
    commit and event, its status, the time it ran and about how long it has left (from `typical_seconds`, its tooltip
    says so), counted in the browser between two reads of the hub; the step running now, and the step a run failed
    at; a progress bar by step (`role="progressbar"`, steps over of all the hub read); the jobs as folds, a running or
    failed one open at first, each step a link to GitHub at `#step:N:1` with its state icon and time.
  - A plan step: the plan and step as a link to the step's page, the status wanted and the status now, and the run on
    it. An agent's answer: the agent's handle, its run, its question and a link to the chat. A merge check: the pull
    request as a link, the commit, the check's state and the judges that spoke of all. A time: when, in the
    visitor's zone and UTC, and how long until then. An event: the kind and the pairs its payload must contain.
  Two boxes side by side from 640 px: "Wakes the agent when" (what comes) and "At the latest" (`wake_at`), and once
  over who woke it (the hub, the owner, or another person). The raw wait folds closed under "The wait as the hub keeps
  it". For the run's owner, while it is open, Go on now and Stop waiting as secondary buttons (44 px under 768 px),
  each opening a confirmation in place (`inbox/wait-actions.tsx`): a heading that takes focus, what happens, an
  optional note for the agent, Cancel and the send button; they send option `now` or `stop` with the note as text.
  Anyone else reads "Only octo can wake it sooner". On the run's page the side column titles the card "What the run
  waits for" and says, while the run waits, that it parks at the end of the agent's turn and so holds no worker, or,
  once parked, that it holds no worker and goes on by itself; the header shows the `WaitPill` in place of an
  `attention` status, and a plan's banner too. The Inbox lists the visitor's waits in a group of their own under the
  decisions, "Runs waiting on something else, no answer needed" (`inbox/inbox-waits.tsx`, read from the overview's
  open decisions since a wait notifies nobody), each row the run, its `WaitPill` and the reason. Home's Needs you and
  its Waiting on you count leave waits out; In flight shows a waiting run's `WaitPill` with the agent's reason.
- `components/inbox/credential-decisions.tsx`, a credential request (a decision of category credential that asks the
  run's owner for a variable's value, their hub account or both; docs/credentials.md, "A run that asks for a
  credential"): its grounds open with what it asks for (`KeyRound`, the variable and the secret that will keep it in
  mono, the owner's hub account), to anyone who reads it. The owner's form opens on the value when the request names a
  variable, never on the account (picked on purpose), and under the options shows what the option chosen needs: the
  variable's value in a password field (`LockKeyhole` inside it, mono, no `name`, never filled by the page, 16 px and
  44 px on the phone's screen) with where the value goes, and for the account a warning on `attention-soft`
  (`ShieldAlert`) that the agent will act as the owner until the run ends or they revoke it. The field is read when the
  answer is sent and emptied at that moment whatever the hub answers, as the Secrets page's; after a refusal it says to
  paste the value again. The answer that carries a value goes through plain state (`useAnswerWithSecret`, beside
  the form), never a TanStack mutation whose cache would keep the body. A missing value, one over 16 KiB, a NUL
  or the value inside the note is refused beside the field before anything leaves. The send button names what the
  answer gives (Give the value, Let it use my account, Give the value and my account, Refuse) and the footer where the
  value goes.
- `components/runs`, a run's page (`/p/{project}/runs/{id}`): the trace is what the page is for, and everything else
  waits to be asked for (the design and its sources: the harness report "Thiết kế trang run cao cấp"). The head
  (`run-header.tsx`) is one line of 13 px over the trace, flat on the paper: the plan and its step in progress as links
  (`fg-muted` plan, `fg` step, truncated on one line from 768 px, two lines under it), for another kind of run where it
  comes from (the chat, the Curator, an author run's plan, a step's plan and step), the plan's progress as a 64 px bar
  of 4 px and "6/21 steps", and the status line only when the state is not the usual one ("Waiting for an answer for
  6m" in `attention`, "Failed after 1h 12m" in `danger`, "Queued for 2m, waiting for binhna-macbook-m4"; a running or
  verifying run says it to screen readers only). "Run #12" is the page's `h1` for screen readers; the top bar's
  breadcrumb shows it. At the line's end: the Details toggle (`PanelRight`, its word from 768 px), then the owner's
  controls as `RunActions` gives them, at most one solid button (Approve, Hand back) and one outline button (Take
  over, the diff with its `+12 −3`, Rerun), and a menu behind `Ellipsis` with the rest in the kit's order, Cancel run
  last in `danger` behind a separator; under 768 px Take over is in the menu, as a phone does not take over a
  terminal. The phases (`RunTimeline`, bare) show under the head only while the run waits for a worker (queued,
  leased) or when it ended before running. Then notes (`RunNotes`, `run-notes.tsx`), for a step, plan or author run
  that failed the triage section (`RunTriage`, `run-triage.tsx`): the failure cause as a mono `Tag` with a line of its
  own (`runs.detail.triage.cause`), a `Guess` tag in `attention` with a note when `cause_inferred` is true, Open triage
  thread (outline, to the hub's `/chats/ID?message=ID`) or a line saying no thread was opened, and, for the run's owner
  only (the hub answers nobody else), the step 3 candidates in a closed `details`: Workers, Agents and Other projects,
  each row with a `Fit` or `No fit` tag (a word and an icon, never colour alone) and the hub's reasons; the decision a plan run waits on
  (`RunDecisions`, always shown: it needs the owner), and the session (tabs, trace, composer), flat on the page with
  no frame: the tab bar's rule is its only line, and only the composer, an input, has an edge. From xl (1280 px) the
  page is one window tall and the session fills it down to its bottom gutter (`fill` on `RunLogCard`, `AgentTrace`,
  `RunChatPanel` and `RunTerminalPanel`). Details opens the side column (`run-side.tsx`, `run-aside`), 23 rem beside
  the session from xl, with the decision at its top, then the plan's steps (`RunPlanSteps`), the essential details
  (worker, agent and model, repos and branches) with "Show all details" for the rest and, for the owner, Accounts and
  Credentials, then Usage, a plan run's step sessions and the Result once they have anything; it is a region named
  "About run #12" that Tab reaches from xl (`useMediaQuery`) and scrolls inside itself. From md to xl it moves under
  the head, its cards two by two, before the session. Under 768 px (`useIsMobile`, the server's guess first) the page
  is the head, the decision, the trace's preview (`TracePreview`, `trace-preview.tsx`: "Trace" with the count of tool
  calls, the latest four rows newest first, a group as what it did with its files or last command and its time, the
  agent's words two lines at most, and "Open the full trace", "Open the chat" for an author run), then, once Details
  is on, the side cards as flat sections. The full trace is a screen of its own (`useTraceScreen`,
  `run-page-state.ts`): a history entry, so Back closes it, with a back button and "Run #12" over the session as tall
  as the window; the trace is its one scroll region. A tab other than the first (the Raw log, the Terminal) and an
  address that asks for the session (`?view=`, an author run's `?tab=chat`) open that screen too; leaving it goes back
  to the first tab. Each part keeps its place in the tree in every mode, so the session, and a connected terminal,
  stays mounted when the width crosses 768 px. The head's controls wrap under its line when the width leaves them no
  room, and the menu is not modal (as the user menu), so the page stays in reach of assistive tech while it is open. Take over shows the Terminal tab and focuses it (on a phone, on the trace screen); `?view=` picks the tab at
  every width. Anyone but the run's owner reads only. A local run (a member's own Claude Code session the hub watches)
  has no controls, notes or phases: its head says its machine, account, plan and step, and Details holds its own
  details (`local-run-details.tsx`) instead of a worker run's. Notes say what the run waits for: the owner's open asks, how to
  reach a session the owner holds, whose run it is for anyone else, and, for anyone, a queued attempt whose run before
  it was lost on a worker that is not steady yet (`steady_wait`): which worker, from when it takes the attempt if its
  heartbeats keep coming, and whether another worker may take it meanwhile. That one is neutral with `HeartPulse`,
  since the hub waits for a machine, not for a person.
- `run-credentials.tsx`, the owner's Credentials card in the side column, drawn as the other side cards (`surface`,
  `shadow-raised`, a `section-title` head with a link to the Secrets page on its right, 13 px `brand` with a chevron):
  each lease the run got, its name in mono, its provider as a tag (Your secret with `KeyRound`, or GitHub App with the
  GitHub mark), the variable or the origins it answered for (each a link to the repo's page), when and to which worker
  it was issued, when it ends and when it was revoked, and its state as a pill (Out in `brand`, Expired neutral,
  Revoked outlined with `Ban`); read every 5 seconds while the run is active and again when it moves, and never a
  value. Nobody else gets the card, as the API answers them 403. A side card with nothing to show is not drawn: Usage
  before the runtime reports any, the Result before the run has one.
- `forge.ts` and `links.tsx`, the run page's links out of the hub. A repo leads to its page on its forge, read from the
  origin the project registered (`GET /v1/projects/{project}`): https without the user, `.git` and trailing slash, SSH
  (`git@host:owner/repo.git`, `ssh://git@host[:port]/owner/repo.git`) as https on the same host. On GitHub
  (`github.com`) and GitLab (a host whose name says gitlab, as the Curator's code links) its branches lead to
  `/tree/` and `/-/tree/`, its commits to `/commit/` and `/-/commit/`; on another forge only the repo links. A repo
  without an origin, or with one that is not http, https or SSH or holds characters no forge path does, stays text.
  Every http and https address in the trace, the Result and a git lease's targets is a link too, and nothing else
  ever is (no `javascript:`, `data:` or `file:`). Each opens a new tab with `rel="noopener noreferrer"`; its name is
  its text then "(opens in a new tab)" (`aria-label`, so the text in the page stays the text); on cards it is `brand`
  with a quiet underline, on the trace's `term-bg` `term-agent` underlined. A tool row's folded argument stays text, as
  a link in a `summary` would also toggle the row; open, its Input shows the address as a link.
- `run-timeline.tsx`, the kit's RunTimeline (`timelineModel` in `run-model.ts`), under a run's head while it waits for
  a worker: the phases left to right at every width (under 768 px the names in 12 px under the nodes, two lines at
  most, the time each took under its name and no clock times; `bare`, flat on the page), the time from each phase to
  the next on the line between them,
  mono 11 px in `fg-muted` on `card`. Done phases are `fg-muted` nodes on a solid `fg-subtle` line; the current one is a `running` node with the
  live ping and a dashed line ahead, its gap counting up with `useNow`; a queued run's node is neutral and a run in
  review is `review-solid`, since neither is agent work. A waiting or parked run shows its state on the running phase
  in `attention`, "since 10:22:41", the gap "waiting 6m". A failed run stops on a `danger-solid` node at the time it
  ended (lost and cancelled on a `neutral-solid` one), the gap before it on the line, the later phases "skipped"; only a
  run that is done ends on `success-solid`. Times are local in `code-small`; each is focusable and its tooltip says
  the full date and time zone. An ordered list labelled "Phases of run #N", the current phase `aria-current="step"`,
  each phase's status in words for screen readers.
- The session (`run-log.tsx`) holds the tabs, all kept mounted (Radix `forceMount`) and kept in the URL
  (`?view=log`, `?view=outputs`, `?view=terminal`; the Trace has none), changed with `history.replaceState` so the page does not
  navigate. It is flat on the page: the tab bar's rule is its one line, the Raw log a `term-bg` block with 6 px
  corners. The stream's state (`log-stream-state.tsx`) shows at the right end of the tab bar only when the stream
  dropped (reconnecting, read by polling, failed: a dot in its tone and the word in `caption` `fg-subtle`); connecting,
  live and ended are said to screen readers only. The Raw log's line count sits in its tab and, on that tab, at the
  bar's end. The composer shows under the Trace and the Raw log, not under the Terminal.
- The Trace (`agent-trace.tsx`, `trace-model.ts`), the kit's AgentTrace and the first tab, reads the same events as
  the Raw log (`useRunLog` keeps them beside its lines): consecutive `agent_message_chunk` events are one message
  (SafeMarkdown), a turn ending at anything else shown or at a `usage_update`; a message that holds a step's report (the
  plan-step contract: `step:` then `result: pass | fail`, read by `step-report.ts`) is a card instead
  (`trace-report.tsx`): the result as a run pill (Pass `done`, Fail `failed`), "Step 1", the branch and commits as
  `Identifier` chips linked to the forge, the files outside the step's scope and a stash when there are any, the
  decisions as a numbered list and the notes, both Markdown, then Files and Verify as folded rows like a tool call's
  (Verify open when the step failed; the commands one per line at each `&&`, `||` and `;`, wrapped with a hanging
  indent, the output as it is); words around the report stay Markdown; `agent_thought_chunk` events fold into
  "Thought for 3.2s" (from the event before them) over the words that follow; a `tool_call` and its
  `tool_call_update` events, matched by `toolCallId` in seq order whatever order they arrived in, are one row: the
  tool's name (or its kind's for a title that is a command or a path, as Codex and opencode give), what the agent said
  it is for, the main argument in mono (a Codex command without its `/bin/zsh -lc` wrapper, a shell command without
  the `cd`, `export`, `source` and assignments it starts with, `shell-command.ts`, the whole command in the Input once
  opened), an edit's `+3 −1`, the
  exit code (Codex `exitCode`, opencode `exit`, Claude Code's "Exit code 1"), the duration from the events' times, and
  a spinner with the time so far while it runs. Rows are `details`, folded, a failed one open; the output (the
  update's `content`, else its `rawOutput`) sits on `term-bg`, cut at 20 lines with "Show the full output (45 lines)",
  an edit's change as `- old` and `+ new` lines in `term-error` and `term-ok`. A `plan` is a checklist, a
  `user_message` "You" (or "You answered decision #7"), a `state` a caption line, a `system` line in `caption` with
  its tone and its output folded, and the hub's "decision #7 asked" an `attention` row "Asked you" with the question
  and Answer, a link to the decision's card on the page (`#run-decision-7`) while it is open, to the Inbox otherwise.
  `output` events and kinds the page does not know fold together, one caption line per run of them, with their JSON.
  A running run ends with the typing dots (`animate-typing`, solid under reduced motion). The trace is a `role="log"`
  region (polite) that follows the newest item unless the person scrolled up, when "Jump to the latest" shows; past
  500 items only the ones in view render (`@tanstack/react-virtual`, measured rows). Tool calls in a row that do the
  same kind of work are one row (`trace-groups.ts`, `groupByIntent`, as Codex and Claude Code fold theirs), named by
  what they did rather than by tool: Explored (reads, searches, `cat`, `sed -n`, `grep`, `ls`, `git status` and
  `diff`; "Explored 7 files" when the calls name their files), Edited ("Edited 2 files" with the lines added and
  removed), Ran tests (`pytest`, `vitest`, `playwright`, `pnpm test`), Ran checks (`ruff`, `mypy`, `eslint`, `tsc`,
  `lint-imports`, `pnpm typecheck`), git, gh, the hub's CLI named by what it does (Read from the hub for `hub plan
  handoff`, `hub plan show`, `hub run show`, `worker plan` and the other reads; Reported to the hub for `worker step`,
  `worker output`, `worker chat post`, a decision and the other writes; `hubAccess`, `trace-groups.ts`), other commands,
  other tools. A row (`GroupRow`,
  `trace-tools.tsx`) is the work's 16 px Lucide icon, its words in 14 px (15 px under 768 px), how many failed in
  `danger`, its files, programs or last command in mono 12 px `fg-subtle` under them, and its time from the first
  call's start to the last call's end on the right (a clock in `running` while its last call runs, the trace's one
  moving element, so no typing dots follow it); no tool name or clock time on the row. It opens on a hairline list of
  its calls, each folded to its command or path and opening on its output; a failed call shows under the row, open,
  either way, and a search that found nothing (exit 1 of `grep` or `rg`) is no failure. The runtime's bookkeeping
  (`output` events and kinds the page does not read) neither shows nor cuts a group: one caption line says how many
  are in the Raw log. The agent's words, a decision, a person's message, a checklist, a move and a system line cut a
  group. Rows have no frame and no rail: a 16 px icon column and the text 10 px after it; a move or system line is a
  caption with no time. Under 768 px a folded line takes two lines and times drop their seconds.
- Live, Progress and Diff (`run-view-tabs.tsx`, `progress-view.tsx`, `progress-step-card.tsx`, `progress-model.ts`): a
  plan run, or a run of a plan step, has three tabs under its head, a `muted/60` pill row of 36 px tabs (44 px and
  equal widths on a phone, `aria-current="page"` on the one shown). Live is the page as described below (Step N so far,
  the Agents section, the session); Progress is `?view=progress`; Diff is a link to the run's diff route, shown once the
  worker uploaded one. Live stays mounted, hidden, while Progress shows, so the terminal and the trace keep their
  state; opening an agent or a call in the trace from Progress goes to Live first. Progress shows the whole run step by
  step with no model call and no request of its own, from the plan the page holds and the run's events, in one column
  from the top: "Run so far", a `card` with a paragraph built from figures (steps done of the total, the step the run
  works on, sub-agents and how many still run, commits), 15/24 px in the reading measure, and a 12 px line naming the
  sources; the Agents section in Whole run mode (no range switch, a "Whole run" label), where each step's end is a
  vertical tick with its key on the main agent's lane (the main agent has a lane even when no sub-agent started);
  then one card per step, newest first, the running step on top. Step boundaries are read from the main agent's
  `evo-agents worker step <id> done` calls and the plan's `doneAt`: a step began where the one before ended. A card
  has the step's state icon, number and title (a link to its page), its status and how long it took, the agents that
  took part (the main agent and each sub-agent that started in its span, each opening its profile), the commits and the
  verify its evidence names (a commit links to the forge), what it reached (its `done_when` with a check, and "2 of 3
  criteria met"), and three actions: Trace (the call that ended the step, in Live), Diff and Open step. The running
  step's card holds Step N so far (Done, Now and Next, without its own frame) and "Open in Live". Steps not started
  fold into one dashed box of at most three lines and "and N more". On a phone every part is one column with no
  sideways scroll, every action and sub-agent chip is 44 px, and the message box is pinned to the bottom of the window
  (`sticky bottom-2`, over the safe area), saying "A message goes to the main agent."
- Step N so far (`step-so-far-card.tsx`, `step-so-far.ts`): a card under the head of a plan run, over the session and
  under the decision, for the step the run works on ("Step 2 so far"). Three columns, Done, Now and Next (stacked on a
  phone, hairlines between), built with no model call from three sources in order of preference: the main
  agent's latest checklist (its `plan` event, TodoWrite; a subagent's own list is left out), the subagents' state and
  reports (running ones in Now, ended ones in Done with their report, a failed one marked), and the step's `done_when`
  from the plan (in Next when the checklist has nothing left to do). Each item is 15/24 px prose with a 12 px source
  label under it (Checklist, Sub-agent, Done when); an item of Now wears the face of whoever does it (the run's agent
  for the main agent, a letter on slate for a subagent, which opens that subagent's profile). The line at the head's
  end names the sources and the time they last changed ("From the agent's checklist, updated 10:42"). With no source
  the card says so in one sentence instead of making something up.
- The Plan card of the side column (`run-plan-steps.tsx`, `step-focus.tsx`): after the decision a run waits on, before
  Details, Usage and Hub access. The step in progress is open under its row on its `done_when` and the criteria its
  `acceptance` names (looked up in the plan's `acceptance`), "1 of 3 criteria met", each with a check or an empty circle
  and an sr-only "Met" or "Not yet".
- Agents (`agent-lanes.tsx`, `agent-lanes-model.ts`; `run-tasks.ts` reads the tasks): over the Trace, and on a phone
  between the decision and the trace's preview, a box on `card` with one lane per agent on one shared time axis, built
  from the events and task events the page already has (no API of its own): the main agent, each sub-agent (newest
  first) and one lane for the background commands. The head is the 14 px "Agents" title that folds the box and a
  two-button range switch, "This step" and "Whole run" (`aria-pressed`, `foreground` fill when on, 44 px on a phone):
  "This step" starts after the last `worker step <id> done` the main agent ran, "Whole run" at the run's first event;
  the axis ends at now while the run works, and its two times sit under the lanes. A lane has the avatar on the left
  (a 32 px `muted` circle with a 16 px `Brain`, `Bot` or `SquareTerminal`), the name (14 px, `foreground`, a
  sub-agent's type in mono and "in the background" after it), its status (12 px `muted-foreground`, with the figures
  of a sub-agent: tool calls and tokens; `CircleCheck`, `CircleX` and `CircleSlash` mark the ones that ended, never
  color alone) and what it does now (12 px `fg-subtle`; mono for a running sub-agent's last call and a command, which
  is named by rule G1). On the right the track is a 24 px bar on `muted`: a stretch of work is a solid segment
  (`running` while it goes on, `fg-subtle` or `muted-foreground` once it ended, `danger` when it failed), and the main
  agent's time waiting on a sub-agent it did not send to the background is a dashed, empty segment (so it differs by
  shape, not color); a filled `brand` diamond marks where the main agent handed work over and a hollow one where the
  sub-agent's report came back (a title each, and the track's `aria-label` sums the work and the wait). A key between the two times of the
  axis names the four. Picking a lane opens its agent: the main agent's, its trace; a sub-agent's, its profile on the
  Trace tab (below); the commands', the call of the newest one in the trace (Show in trace). The box shows whenever the
  run has a sub-agent or a background command, running or not; a run with many sub-agents does not grow the page: past
  three that ended they fold under one line ("6 finished sub-agents", `aria-expanded`), and the list scrolls past 30 %
  of the window. The one moving thing on the page stays the StatusBadge dot: the lanes have no pulse, a running stretch
  is drawn in `running` and its end moves with the clock. Under 768 px a lane is a 64 px row, the track under its text
  at 20 px. Codex and opencode send no task events and start no sub-agent, so their runs never show it.
- The main agent's trace holds only the main agent's work: an event whose body carries `_meta.parentToolCallId` is a
  subagent's and shows in that subagent's profile; an event without it stays as before. Where the main agent hands
  work to subagents (`Agent`, `Task` before, calls one after the other), the trace shows one delegation card
  (`agent-delegation.tsx`, `Users` icon, "Handed work to 2 sub-agents"): a hairline list on `card`, a line per
  subagent with its status icon, name, type in mono, time, the first lines of its brief, then what it reported, what
  it does now (`running`) or "No report", and an Open button (44 px on a phone) to its profile. A phone's trace
  preview shows the card as one row with the subagents' names.
- A subagent's profile (`agent-profile.tsx`, `use-run-agents.ts`) takes the place of the main agent's trace in the
  Trace tab at `?agent=<task id>&tab=brief|activity|result` (the address keeps it, Back to the main agent drops it, the
  main trace stays mounted under it): Back to the main agent, the subagent's name (`Bot`), its status, type in mono and
  figures, then three tabs. Brief is what the main agent asked of it, as Markdown in the reading measure, with the raw
  `Agent` call (its input as JSON in a TermBlock) behind "Show the raw tool call". Activity is its own events, read by the
  trace's rules (groups, words, failures), with its own typing dots while it works. Result is its whole final report
  (a step report as the trace renders one), or, until it has one, "No report yet" and what its brief asks it to
  report. With no tab named it opens on Result once there is one, else Activity, else Brief. Under 768 px the profile
  fills the session's screen and the screen's back button closes it first.
- `usage-meter.tsx`, the kit's UsageMeter, and `usage-model.ts`: the tokens the runtime reported as one total, a bar of
  cache read, input, output and reasoning in `chart-5`, `chart-1`, `chart-3` and `chart-4` (each part at least 3 px),
  a row per part with its share ("under 0.1%" for a part that rounds to nothing), cache writes said under it, and the
  cost "as reported" or "Cost not reported"; nothing is priced by the page. Once the worker reported the run's end it
  reads `run.usage`; while it runs it adds up the `usage_update` events, as each runtime reports them: Claude Code per
  turn with the session's cost so far, opencode per step with the step's cost, Codex the thread's running total (its
  cached input inside its input, reasoning inside output). The note under the rows names the cache writes alone, the
  cost being said on its line. The Result card no longer lists raw usage keys.
- The Raw log (`use-run-log.ts`, `run-log.tsx`) follows the run's server-sent events with an EventSource; the browser
  reconnects by itself with `Last-Event-ID`, every event is kept once by its seq, and the stream's `end` closes it for
  good. When the stream fails (closed by the browser, three errors without opening, or 10 seconds behind the run's
  `last_seq`), the page reads `events?after=` every 1.5 seconds and tries the stream again every 30. The lines sit in a
  `role="log"` region (polite), with filters by group (chips; under 768 px one 44 px menu button with the group's icon
  and name, "Show: Tools" to a screen reader, its items the groups with their line counts, under the search field
  and beside Follow and Pause), a search that highlights, Follow (scrolling up turns it off) and
  Pause (held by the page, so the top bar says Paused and resumes it); past 2,000 lines shown only the rows in view render (`@tanstack/react-virtual`). Where the web forwards `/v1`
  itself, `proxy.ts` asks for the stream unencoded: Next.js would gzip it and hold the events back.
- The composer (`run-composer.tsx`), the kit's Composer: one bordered box with the focus ring on the box, the textarea
  without an edge of its own, and a bar that says what the run is ("Headless run on laptop.") beside Send and its key
  (Cmd or Ctrl with Enter, as the DecisionCard's). While a subagent's profile is open, its label, placeholder and bar
  say that a message goes to the main agent, not to the subagent being viewed.
- The Terminal tab (`run-terminal.tsx`, `use-run-terminal.ts`, `terminal-model.ts`) shows after the Raw log tab in the
  session card only for the run's owner on a worker of theirs registered with `--allow-web-terminal` (`terminalAccess`), while
  the run is leased, running or interactive, and stays for the rest of the visit once shown. Every tab stays mounted
  (Radix tabs with `forceMount`), so switching keeps the terminal's session and the log's place. Connect loads the
  terminal (wterm's DOM renderer over libghostty's VT core, WebAssembly from the web's own origin, `terminal-view.tsx`
  through `next/dynamic`, so the page carries none of it until then), then opens a websocket on the page's own origin:
  a text hello with the session's CSRF value and the terminal's size, then binary frames (input, output, resize as in
  ttyd). Keys go out only once the worker's end has printed something, since the hub drops earlier input. The status
  badge reads Not connected, Loading terminal, Connecting, Waiting for the worker, Connected or Closed; every close of
  the hub (4401, 4403, 4408, 4409, 4426, 1011, a lost connection) says what happened and what to do, with the hub's own
  reason under it, and a sign-in older than 12 hours (whoami's `token.created_at`) asks to sign in again before
  anything is tried. From xl the screen fills the session card, and the bars around it keep their height from the hello to the
  live terminal, so the worker gets no resize as the session starts: the sentence of where the TUI runs has a line of
  its own, the size has its place in the foot before it is known, and the waiting message lies over the top of the
  still blank screen. On a headless run the intro and the waiting message say that connecting takes the run over. The
  surface is the log's (`term-*` tokens, `hub-terminal` in `globals.css`): IBM Plex Mono 13 px, 16 ANSI colours drawn
  from the `term-*` tokens, a 2 px
  `ring` outline inside its edge while focused; Esc then Tab leaves it, as the footer says. The CSP allows
  `'wasm-unsafe-eval'` (WebAssembly only, no JavaScript eval) and keeps connect-src `'self'`, which covers a websocket
  to the page's own host in Chromium and Firefox (`e2e/terminal.spec.ts` runs in both).
- The diff page (`/p/{project}/runs/{id}/diff`) reads the run's diff on the web's server through the presigned GET
  the API signs (`diff-blob.ts`), so the blob store needs no CORS rule and connect-src stays `'self'`; the download is
  a navigation to the presigned URL, as for skill bundles. It renders up to 20,000 lines, file by file.
- The files of runs (`components/data/output-*.tsx`, `lib/outputs.ts`; docs/hub.md, Run outputs): what a run's agent made
  and the hub keeps, a file it sent (`evo-agents worker output`, SendUserFile, the Artifact tool, `evo-agents hub send`),
  an image of a tool's result (a browser's screenshot, a Read of an image) and a file of the run's `.evo-run/outputs/`.
  The hub serves their bytes from its own origin to who may read what lists them (the run, a question, a chat message),
  so the CSP adds nothing but `media-src 'self'`, said rather than left to `default-src` (`lib/security.ts`, its test).
  A chip (`OutputChip`) is an image's 56 by 80 px thumbnail on `surface-sunken` with 6 px corners, loaded lazily, or a
  file's kind icon, name and size on one 36 px line (44 px under 768 px), inside a `border` edge on `card`, `accent`
  under the pointer; a strip (`OutputStrip`) lists eight and one "2 more files" button. A tile (`OutputTile`) is a card
  of the grid: the picture at 4:3 over a hairline (an icon and the extension for any other kind), the name in 13 px 500
  and "34.5 kB, 10:22" in `caption` `fg-subtle`. Each is a button named "Open home.png, Image, 34.5 kB" that opens the
  viewer, focus coming back to it when the viewer closes. The viewer (`output-viewer.tsx`, loaded with `next/dynamic`
  on the first open) is a dialog, the phone's whole screen under 640 px and at most 84 rem by 92 % of the height above:
  a head with the name as its title, "Image, 34.5 kB", the source with its icon and when it came in `caption`
  `fg-subtle`, then the place in the list ("3 of 12") between Previous and Next, an image's zoom (Zoom out, the zoom in
  per cent, Zoom in, Fit), Download (an attachment under the file's own name), what the page adds, and Close; then the
  file on `surface-sunken`; then the caption as SafeMarkdown in 13 px `fg-muted`, at most 8 rem tall. Under 768 px the
  head is the name and Close over the place and the zoom, and Download with what the page adds is a bar at the foot,
  above the safe area, its buttons sharing the width. The arrow keys
  move, Esc closes, `+`, `-` and `0` zoom, a double click zooms to 200 % and back, the mouse drags a zoomed image and a
  horizontal swipe of 48 px on a touch screen moves on (unless zoomed). An image is fitted by container units, never
  past its own width; a video and an audio file play in the browser's player, seekable as the hub answers byte ranges;
  a PDF sits in a frame with "Open in a new tab" under it; HTML in a frame with `sandbox="allow-scripts"`, no referrer
  and a `ShieldCheck` note that it cannot reach the hub (the hub's answer carries the same sandbox and `connect-src
  'none'`); text is read from the hub (its first MiB through a byte range, said under it) and drawn as Markdown
  (SafeMarkdown, at most 72 characters a line), JSON indented, a CSV or TSV as a table of 500 rows with its head
  sticky, code and plain text in 13 px mono on `card`; any other kind is its icon, "There is no preview of this kind of
  file" and Download.
- A run's page and its files (`runs/use-run-outputs.tsx`, `output-index.ts`, `run-outputs.tsx`,
  `run-outputs-preview.tsx`, `output-delete.tsx`): the Outputs tab shows after the Trace once the run holds a file,
  its count a round pill as the Raw log's, `?view=outputs` in the URL. It is the source chips (All, Sent, Tools, Output
  folder, each with its count, only those with files), "11 files, 4.2 MB" at the bar's end (polite, so arrivals are
  said), a note when the project keeps no images of tools' results, then the tiles newest first in a grid of columns at
  least 9.5 rem wide (11 rem from 640 px), scrolling inside the session from xl as the other tabs. The files are read
  again each time the log brings the hub's line of outputs recorded or deleted, and every 15 seconds while the run is
  active, so a file shows without a reload. In the Trace each file shows under the call it came from, by the
  output's tool call, by the SHA-256 of the `resource_link` the call's update holds (never by name) or by the files a
  `worker output` or `hub send` command names: a strip under the group's row, folded or not, and a call that only sends
  files (SendUserFile, Artifact, those commands) reads as the names of its files and opens on their strip, never on
  their paths. The hub's line of files the calls show is left out; its line of files no call shows (the output folder)
  carries their strip. The viewer of the page adds Show in trace (the Trace tab, the call's row opened, centred and
  focused, following stopped) and, for the run's dispatcher and an admin of the project, Delete in `quiet-danger`,
  confirmed in `ConfirmAction` ("Delete home.png?", Delete file, Keep it): a toast says it, the file leaves the list at
  once and the viewer goes on to the one beside it. Under 768 px the page shows "Outputs 11" after the trace's preview,
  the newest six as chips and Open all outputs, which opens the session's screen on the tab. A question carries its
  files on the DecisionCard (`inbox/decision-notes.tsx`, under the context, the bytes served to the decision's
  readers), so on a run's page, in the Inbox's sheet and on the phone's screen; the Inbox's row of a question and of
  the notice run_outputs (`Images`, "Files from a run") show their chips under the body. An agent's chat message shows
  the files of its run under its bubble, on its side, and a `message_changed` event of the chat replaces the message
  held, so files that came after it show. The Inbox's header has Notices (`notice-settings.tsx`, the dialog loaded when
  first opened): a switch per kind of notice a member may turn off (today Files from your runs), applied when flipped
  with a toast, and All notification settings at its foot, to `/settings/notifications`. The project's overview has a Run outputs card (`pages/output-settings.tsx`): the switch of the images of
  tools' results, which an admin of the project flips and anyone else reads disabled, and the hub's limits.
- `components/insights`, a project's Insights (`/p/{project}/insights`, first in the sidebar's Improvement fold): the
  runs that ended on each UTC day of the last 7, 30 or 90 days, from `GET /v1/projects/{p}/runs/stats` (prefetched on the
  server for the range the URL names). The range is the kit's segmented control in one row under the page head, with
  the days it spans ("Oct 1 to Oct 7, UTC days"), kept in the URL (`?days=7`, `?days=90`, none for 30) through
  `history.replaceState`; while the next range loads the cards keep the last one at 60 % opacity. Four cards, two
  columns from lg: Runs by outcome (columns stacked done, failed, and lost or cancelled in `success-solid`,
  `danger-solid` and `neutral-solid`, the two neutral states sharing one segment), Failure rate (failed or lost of the
  runs that ended done, failed or lost, a `danger-solid` line, cancelled runs left out), Run duration (the median and
  90th percentile from start to end, `chart-1` and `chart-2` lines on round duration ticks), and Tokens by type
  (stacked cache read, input, output and reasoning in the UsageMeter's `chart-5`, `chart-1`, `chart-3`, `chart-4`).
  Each card has its title, one line of what the range adds up to, Chart or Table (a segmented control), a legend for
  two series or more (a swatch for bars, a line key for lines), and a 224 px plot. Marks follow the dataviz rules:
  columns at most 24 px wide with a 4 px rounded end on the top segment of the day and square at the baseline, 2 px of
  the card between stacked segments, 2 px lines with a gap where a day has no value (a lone day gets an 8 px dot ringed
  in `card`), hairline `chart-grid` rules, no axis line, ticks in `fg-muted`. The tooltip, on `popover` with
  `shadow-popover`, names the day and every series of it (each keyed by a short mark in its colour, the value in
  tabular figures, the total last); it is a polite status region. The plot is Recharts' keyboard surface: Tab reaches
  it (the 2 px `ring` outline, put back on the surface shadcn's container clears), the left and right arrow keys move
  the tooltip from day to day. Every chart keeps its table in the document for screen readers (`sr-only`), and Table
  shows it instead: a row per day, the newest first, the whole range in its foot, a day without a value saying None,
  inside its own focusable region of at most 352 px whose head stays in view. The charts are one chunk loaded with
  `next/dynamic` behind skeletons of the plot's height, so Recharts is in no page's first load. With no run ended in the
  range the cards give way to the EmptyState, with the runs page and, under 90 days, Show 90 days.
- `components/curator`, a project's Curator (`/p/{project}/curator`, in the sidebar's Improvement fold after Insights;
  G then C): one head on its three pages, "Curator" with the night shift's `StatusBadge` (`curator`), Pause (confirmed
  in `ConfirmAction`, since it cancels the runs queued) or Resume (the primary button while paused) for an admin or the
  schedule's owner, and one line naming the worker on duty, the member it runs as and the window, or who paused it;
  then the area's tabs (Overview, Proposals with the open count in `attention`, History, Graph health, Runtime,
  Charter), drawn as the admin area's, Graph health with a `danger` dot while the worker on duty failed to sync the
  graph (said to screen readers); under 768 px the row scrolls sideways and brings the page shown into view.
  Overview: the MetricStrip of the night now or the last one (its runs against the night's cap, the cost against the
  budget, what waits for an answer, the last review's proposals), the Schedule and Last review run cards of Home's
  shape, and the nights in a DataCard (a night's date over its outcome, a failure in `danger`; runs, cost, the review
  run as `#N` with its state, its proposals as a link to the list filtered by that run; a list under 768 px). A project
  without a charter shows the EmptyState that says what the Curator does, with Write the charter for an admin and the
  CLI command for anyone else. Proposals: the DataCard with State and Tier as facets and Lens as a select, each value
  with the count the API gives with the other filters applied, a review run's filter as a removable pressed chip, all in
  the URL; rows of `#N`, the title over its kind and lens, the tier as a `Tag` (its meaning as the tooltip and to screen
  readers), the evidence count, the state and the day. A proposal's page: its title as the h1, its state, tier, kind and
  lens, Accept (primary), Defer and Reject for an admin; the summary as SafeMarkdown, the evidence (a run's event
  opens the run's log, a session's entry unfolds in place from the digest, read when asked, a line of code opens on
  GitHub or GitLab at the commit the review read, in a new tab, said to screen readers), the findings it rests on, the
  draft plan as steps or as its JSON (a segmented control); beside them from xl, the answer (what accepting does, by
  the proposal's tier), the Change card once accepting made one (`change-card.tsx`: its state in the head, the
  Curator's plan as a link, the repo, the branch as an `Identifier` that copies and opens on GitHub or GitLab, the pull
  request once open, the tier it merges at, when it last moved, and the hub's reason in a note, `attention` while it is
  left open), the Replays card under it (`replay-card.tsx`: whether arm B, the change's harness, beat arm A, the default
  branch's, on the holdout tasks at the head of its pull request, as a `Trophy` tag when they won and a `FlaskConical`
  one otherwise, the hub's reason, a `success-soft` note when the win lowers the merge to tier 0, the arms' means and sums
  side by side in a table of their own, each replay with both arms' results as an icon and a word; one line when the
  change is not of a kind the night replays), and Why tier N with its reasons and paths. The ledger's lines add the
  replays a merge of the hub rests on or an outcome kept, and a skill release (`PackageCheck` published, `Undo2`
  published again, `PackageX` nothing, in `success-soft` once something was published), from `ledger-extras.tsx`. Each answer is confirmed in a dialog (`answer-dialog.tsx`): what it does, the defer days (1 to 90),
  an optional one-line note, Cmd or Ctrl with Enter to send, a refusal shown in place. Charter: the charter in cards
  (goals, window and worker, budget and caps, what it may do, review, replays and history, roles, the Judge's hidden
  checks to admins only)
  with its revisions beside it, any revision readable (`?revision=N`); an admin edits it in a form of the same groups
  (`?edit=1`, `charter-form.tsx`, its parts in `charter-fields.tsx`) whose fields repeat the hub's limits (`vocab.ts`,
  `charter-model.ts`), so the first wrong field takes focus and nothing goes out, and which writes back the replays and
  the history run it shows; a hub's refusal shows above Save.
  History (`/p/{project}/curator/history`, `history-page.tsx`): the MetricStrip of how far the hub holds what the
  machines reported (sessions with a transcript of those with a digest or a transcript, as the night's figures count
  them), what waits for a backfill in `attention`, the facets counted without a model and those the cheap model read;
  under it an `attention` banner with the backfill command while a session has a digest alone, and a `danger` one while
  facets failed their last attempt, neither otherwise; the transcripts by member with the retention and the sizes, the
  history runs with their cap and model; the search over every transcript, run log and group chat (`history-search.tsx`:
  the kit's search field and a source facet in the URL, `?q=`, `?source=`, `?hits=`; each hit with its source, who and
  when, the matched words on `brand-soft`, the evidence as an `Identifier` that copies, and where it leads: the lines of
  the transcript around it unfolding in place (`transcript-excerpt.tsx`, the line found on `surface-selected`, Earlier
  lines and Later lines moving the stretch, a failed tool result in `danger`), the run's log, the chat); the clusters
  (`history-clusters.tsx`: the model's name and description, task and failure mode as tags, the counts, the latest
  session to read, and Show its sessions as a pressed toggle that filters the list below); and the sessions and runs
  (`history-sessions.tsx`: kind as a facet, outcome as a select, the cluster as a removable pressed chip, all in the
  URL, Previous and Next under it; each with what the model wrote, its outcome and failure modes as tags, the facet's
  numbers, and its transcript or log a click away). Graph health (`/curator/graph`, `graph-health-page.tsx`): a
  `danger` banner while the worker on duty failed to sync a source or the latest measure failed; the MetricStrip of
  commits behind, files off, mentions resolved and recall at 5, each with its sparkline over the measures or builds;
  each git source against its default branch (the commit read and the head as short `Identifier`s, the commits behind
  and the wait, missing, stale and deleted, then a row of its own with why and a disclosure of some files); three trend
  cards (behind and files off by measure, resolved, ambiguous and dangling by build, recall at 5 and MRR by measure);
  what agents got from the graph in their traces, with the worst sessions to read; and the worker's sync. Runtime
  (`/curator/runtime`, `runtime-page.tsx`): 7, 14 or 30 nights as the kit's segmented control in the URL
  (`?nights=7`, none for 14), the MetricStrip of the latest night (fixed context a session, the cache's share, cost a
  session, the slowest hook's p95), five trend cards over the counted nights (context by source per session as
  stacked columns in `chart-1` to `chart-5`, the cache's share, cost per session, run and merged pull request, the
  slowest hook's p95 and median, the sessions' largest context), then the latest night in detail
  (`runtime-tables.tsx`: hooks with their failures in `danger`, the slowest tools, the always-loaded files by repo, the
  largest tool output, the heaviest sessions with their transcripts, the runs by kind; two to a row from xl). The trend
  cards are the Insights cards' (`trend-card.tsx`, `trend-charts.tsx`): Chart or Table, a legend for two series or
  more, the table kept for screen readers, Recharts loaded with `next/dynamic` behind a skeleton of the plot's height,
  and one line instead of empty axes when no night holds a value. The pages' cards are `panel.tsx` (the kit's card with
  a head, a small table in its own focusable region). The Inbox lists a tier 2 proposal with the open
  decisions and opens it in a sheet of its own (`/inbox?proposal=ID`, `inbox/proposal-sheet.tsx`); Home's Projects
  card says each project's Curator state and what waits. A review run's page carries the Review run tag and links to
  the Curator and to the run's proposals.
- `components/cron`, a project's cron jobs (`/p/{project}/cron-jobs`, in the sidebar's Development cycle after Releases;
  docs/hub.md, Cron jobs), for any member. The head is "Cron jobs" with New cron job for a writer. One table, by name:
  the name (it opens the job's history) with its kind as a `Tag` and what it starts under it (`@agent`, the plan, the
  command line), the schedule in words over the expression in mono and its time zone, the next fire as a relative time,
  or, paused, the only pill of a healthy list (`attention`) with its reason, the last fire as its run link and when, a
  pill only when it started none (busy, missed, refused or pending) and a refusal's reason in `danger`, the cost of its
  runs over 24 hours, and a menu that offers only what the visitor may do (`can_change`, `can_manage`). The dialog
  makes or edits a job: kind as three radio cards, each kind's own fields, the expression read back in words as its
  help, the zone starting as the browser's; a 409 reads the job again and the form starts over from the newest
  revision. Over the expression, Hourly, Daily, Weekdays, Weekly and Custom cron set it with one press (`aria-pressed`
  on the one it holds). Pause asks for an optional reason in `ConfirmAction`; Run now and Resume answer with a toast.
  A job's fires open in a sheet from the right (`?job=`), its facts over a table of due time, outcome, run and reason.
  In a chat thread, the hub's message for a job an agent set up shows a card in place of its text
  (`cron/message-card.tsx`, handed to chats through `components/message-cards.tsx`, since one feature folder does
  not import another), styled as the work card: "Created cron job" with the schedule in words, its next three fires
  in the visitor's zone and Pause or Resume, Edit and Delete (`quiet-danger`) for who manages it; or "Proposed cron
  job" with the prompt verbatim in a `muted` block, "Runs as you", when the offer expires, and Create (primary), Edit
  (the dialog, prefilled) and Dismiss for a writer. A closed offer keeps its card with a Dismissed or Expired pill.
- `components/releases`, a project's daily release (`/p/{project}/releases`, in the sidebar's Development cycle after
  the Merge queue; docs/releases.md). The head is "Releases" with a pill only while the schedule is paused
  (`attention`), Run now (`Play`, busy while the hub reads GitHub; hidden while paused) and Pause (confirmed in
  `ConfirmAction`, since it cancels the release runs still queued and closes a cycle left idle) or Resume (the primary
  button while paused) for an admin of the project, and one line: the repo as an `Identifier` that opens on GitHub, the
  daily time and zone, the member its runs run as and the next check as a relative time, or who paused it. Under it,
  only when something is wrong, a `danger` banner (an alert) while the App's installation grants no Actions
  (`actions_permission`) and an `attention` banner while the cycle is stopped: its cause and reason, that it waits for
  its owner, and Answer the decision (the Inbox's sheet) and Open the triage thread. The cycle open now is a card
  (`cycle-card.tsx`): its title with a pill only when stopped, where it started (a cut of the target ref, or the fix of
  a red tag), the range from the newest tag to the target's commit as `Identifier`s on GitHub, the changed paths as
  chips, its cost against its cap as the kit's meter (`attention-solid` from 75 %, `danger-solid` from 90 %) with the
  figure beside it, then the tags it follows (`cycle-tables.tsx`: the tag, its CI as a pill, the workflow run as a link
  out, who tagged it, when the hub last read it; under the row the failed test ids in `danger` mono, five at most, a
  fault of the infrastructure and the problem that kept the hub from reading the CI) and its runs (`#N` to the run's
  page, Cut or Fix of the tag as a `Tag`, the run's pill, how the hub landed it with the pull request, a refusal in
  `danger`, the cost); without a cycle, one quiet line with the next check. Then the Schedule and Last check cards side
  by side from lg (`schedule-card.tsx`: the outcome as its icon and words, `attention` for paused or an owner without
  the admin role, `danger` for an error, with the reason), the recent checks once there are two, and the cycles that
  ended in a `DataCard` with Newer and Older (`past-cycles.tsx`: `#N` and the day over how it ended, the cycle's pill,
  its tags each with its CI icon, runs, cost, ended). The CI, cycle and check looks live in `badges.tsx` on the shared
  `StatusPill`. Under 768 px every table is a list of rows. The page reads the release every 10 seconds while the cycle
  has a run queued or under way or a tag whose CI the hub still reads, every minute otherwise.
- `components/plugins`, plugins (docs/plugins.md; docs/hub.md, Plugins). Administration gains a Plugins tab
  (`/admin/plugins`, hub admins): the store in one `DataCard` table, a plugin's name over its id and description, its
  publisher in mono (a `ShieldAlert` in `attention` once the operator no longer trusts it; a core plugin of the hub's image
  is trusted with the image), its tier as a `Tag` (Isolated `Box`, Core `Cpu`, what it means as the tooltip and in words),
  the version installed in tabular mono with "1.1.0 available" as an `attention` tag (`ArrowUpCircle`), its state as a
  pill (Available, Installed, Turned off in `danger`; looks in `parts.tsx`, as `change-badge.tsx` keeps its own), Install
  and Upgrade as the row's actions; beside it from xl a 22 rem card of the trusted publishers, each id with what signs for
  it (`sigstore:<workflow>`, `ed25519:<key id>`) and Core (`Cpu`) for those who may publish core plugins; the empty state
  gives the CLI command that publishes one. A plugin's page (`/admin/plugins/{name}`) heads with its title, state, tier
  and id, Install, Upgrade (a dialog: projects keep what they granted, a permission the new version adds waits for each
  project's admin) and Remove (`quiet-danger`, confirmed in `ConfirmAction`: projects lose its pages, routes and tools and
  keep their grants and config); About (its description, what it asks for, what it adds as a tag per extension point:
  "1 page", "2 routes"), Versions (a `DataTable`: the version, Runs here or Does not run here with the hub's reason in
  `danger`, Publisher's key or CI workflow (Sigstore) and what signed, who published it and when; Install on a compatible
  row while none is installed), the form of the hub's layer of its config and its History; Details and, for an isolated
  plugin, Backend (its state as the plugin host last reported it, restarts, the last failure in `danger`) in the side
  column. A core plugin of the image offers no Install, Upgrade or Remove: a Comes with the hub tag (`PackageCheck`)
  stands in their place.
  - A project's Plugins (`/p/{project}/plugins`, last in the project's group, `Puzzle`): every installed plugin in a
    `DataCard` table, its pages as `brand` links once it is on, its state (Enabled `Plug` in `success`, Not enabled,
    Turned off by the hub in `danger`) and "Asks for N more" in `attention` after an upgrade; an admin of the project gets
    Enable and Review N new permissions on the row, everyone else a note that only an admin changes them. Enable opens
    the consent (`project-actions.tsx`): a dialog that names the plugin, its version and publisher, lists every permission
    it asks for in the viewer's language over its code (`KeyRound`; the new ones tagged New), the pages it adds to the menu,
    and that disabling keeps its config and data; Grant and enable names back exactly that list, as the hub requires. A
    plugin's page in the project (`/p/{project}/plugins/{name}`) has the same head with Disable (`quiet-danger`,
    confirmed), About with what was granted and its pages, then, once enabled, Config of the project, What the plugin
    gets (each field with the layer that set it as a tag: Default, Hub, Project v3, Agent, Run; what does not fit the
    schema in an `attention` box; the digest) and History.
  - The config form (`config-form.tsx`, the pure model in `config-model.ts`) is drawn from the plugin's JSON Schema: a
    field per property, required ones first and secrets last, by title (the hub keeps the manifest as JSONB, which keeps
    no author's order), its title over its description, Required as a tag, the schema's default as the placeholder
    ("Default: hello"). By kind: an input (text, a number with `inputMode`), a select with Not set here for an enum and
    for a boolean (On, Off), a textarea of one value a line for a list of strings, JSON in mono for anything else. Empty
    means not set in this layer, so the layers below apply. A secret shows only whether the layer sets it (Secret set,
    `LockKeyhole`), with Replace and Clear; Replace reveals a password field never filled from the hub, sent once and
    emptied whatever the hub answers. The form repeats the hub's checks of one layer (type, bounds, length, pattern,
    choices) and takes focus to the first wrong field; Save sends only what changed with `if_version`, a refusal shows
    above it, the version saved is a toast. Someone who may not write the layer reads what it sets instead.
  - A plugin's page (`/p/{project}/x/{plugin}/{page}`), each a menu item with the icon and title its manifest gives, in
    the fold its manifest names as its `area` (the Business cycle, the Development cycle, Improvement, Knowledge; Apps
    when it names none), after the fold's own areas (in the Development cycle before Plans, in Apps before Plugins)
    (`shell/plugin-nav.tsx`, `shell/nav-links.ts`; the icons, a fixed Lucide set, are a chunk of their own loaded
    only when a plugin adds a page, the puzzle standing in meanwhile). A **core plugin's page is native**: a feature
    folder of its own under `components/` and a route under `app/(app)/p/[project]/x/<plugin>/` whose layout calls
    `requirePlugin` (`lib/plugins-server.ts`), so it answers 404 where the project has not enabled the plugin, then the
    page as any other of this web, with this file's rules. `components/plugin-notes` is the tests' (`page.fixture.tsx`
    routes, carried only by a build with `EVO_WEB_FIXTURES=1`). An **isolated plugin's page is framed**
    (`plugin-page-view.tsx`, `plugin-frame.tsx`): the page's title as the h1, the plugin as a tag that opens its settings,
    Sandboxed (`ShieldCheck`, what it means as the tooltip and in words), a line saying what it may read, then the frame
    as wide as the content on `card` inside a `border` edge with the container radius, 560 px high until the page asks
    for its own height (240 to 4000 px). The iframe is `sandbox="allow-scripts allow-forms"`, never `allow-same-origin`,
    with no referrer and a title that names the page and the plugin; its URL, which the hub signed, is set only once the
    bridge listens, so the plugin's first requests are never lost to a page still hydrating. The web's own CSP allows
    `frame-src 'self'` for it; the hub serves the page's files with a CSP of their own whose `sandbox` keeps the origin
    opaque. The bridge (`bridge.ts`, `bridge-hub.ts`; docs/plugins.md, Pages) answers only messages from that frame's
    window with an opaque origin, opens the methods of the permissions the project grants now (it reads the plugin
    again before such a call when its last read is over `GRANT_FRESH_MS`, 5 s, old), calls the hub with the viewer's
    session and `X-Evo-Plugin: <plugin>`, which the hub checks against the plugin's grant too, and refuses the rest with
    `not_granted` before the hub is asked; a read that finds the plugin off takes its page away. It posts the viewer's
    theme, so a page can follow light and dark. The sandbox has no `allow-popups`, so a link of the page with
    `target="_blank"` opens nothing; the page opens a link out with `openLink`, which the web opens in a new tab of the
    hub's page (https only, `noopener,noreferrer`). A plugin's page draws itself: this file binds the frame around it,
    not what it holds.
  - A **slot panel** (`slot-panels.tsx`) is a plugin's page whose manifest names a `slot` instead of a place in the
    menu. The Decisions page puts each enabled plugin's page of slot `decide` in its `extra`, in that plugin's frame
    in panel mode: no edge, no card, no floor of 240 px, and no room at all (hidden from the tab order and from a
    screen reader) while the page's height is 0 or not reported yet. A project whose plugins have no such page gets
    nothing there.
- `components/srs`, the native pages of the core plugin srs (plan srs-tasks-plugins; docs/plugins.md, Core plugins), under
  `app/(app)/p/[project]/x/srs/` with a layout that calls `requirePlugin("srs", project, "documents")`, so a project
  that has not enabled it has neither the SRS menu item (its manifest's page `documents`) nor the pages, as the API
  answers 404. Its words are the `srs` namespace of both message files. The documents (`/documents`) are one `DataCard`
  table: title over slug, kind, the approved and the latest version as a `v8` chip beside its state, who created it;
  the tabs Documents and Import (writers) sit under the head, with Waiting for review (the review queue), Settings (the
  plugin's page in the project) and Import Markdown in the actions. The two review screens are written for a reviewer
  who has never used the hub, in plain words: the Vietnamese copy says "bản sửa" (a version), "lần gửi" (a round) and
  "điểm @ba lưu ý" (a finding), never version, round, finding or policy, and speaks to the reader as "bạn". The review
  queue (`/reviews`, the manifest's page `reviews` in the menu, `review-queue-page.tsx`, `queue-card.tsx`) heads with
  Reviews waiting for you, one line saying what the reader is asked to do and how long it takes, and, in `attention`,
  how many cards wait for them. A card per use case to review (a version that changes none is one card, opening the
  version's review) sits in Waiting for you or, after it, Waiting for @ba or someone else, each group in the queue's
  order (the version submitted first, first), two columns from xl. A card is its status as a pill (Waiting for your
  review and Settle n points first in `attention`, @ba is checking in `running`, Approved in `success`, You asked for
  changes and Someone asked for changes neutral, Waiting for someone else an outline; `review-queue-model.ts` decides
  it), who sent it and how long ago, the use case's title over its code and document (New use case or Removed this
  time as a tag), This time: and the version's summary cut to 160 characters, Goal: and the use case's intent cut to
  200, a line about @ba's check (checking, done with the points to choose about it or elsewhere in `attention`, done
  with nothing in the way, or stopped), and one button: Read and review (ink in Waiting for you, secondary after it),
  or View for someone who may not review the version. With nothing waiting for the reader, the first group says so
  kindly and that a notice comes when one arrives. While @ba checks a version of the queue, the page reads it again
  every 15 s. A use case's review (`/documents/{slug}/versions/{n}/cases/{key}`, `case-review-page.tsx`, its four
  cards in `case-*-card.tsx`, its pure model in `case-review-model.ts`) links back to the queue, heads with the use
  case's title and one line (its code, who asks the reader to review the change of which day, and the day the text in
  use was approved), then the four steps as links to their cards (two columns from lg: what it says and what changed,
  then @ba and the decision). 1, what the use case says: its fields as labelled rows in plain words (who uses it, what
  they want, the context, when it starts, what is needed first, when it is done), each change since the version
  approved last marked New, Changed or Removed and drawn word by word (`field-diff.tsx` on `lib/word-diff.ts`: added
  words on a `success` tint, removed ones struck through in `danger`, each named for a screen reader), then the
  Activity Flow and the business rules folded under one line that counts them and says when they changed, each rule
  with its mark. 2, what changed this time: the author's note, the fields, steps and rules the version added, changed
  or removed in this use case, and Full comparison. 3, what @ba noted: the open findings about the use case or a rule
  under it, those to decide first, each its summary as a question and one button per choice (A., B., up to D.);
  picking one asks for an optional note and settles the finding (`POST .../findings/{id}/settle`), and one with no
  choice takes a note and Settled; its sources fold under See sources. The points to decide elsewhere in the
  document, which hold approval too, and the other findings (advice only) fold under a counted line each. While @ba
  checks the version a neutral banner says it takes about 5 minutes and the reader can read ahead, and the page reads
  the version and the findings every 15 s. 4, the decision: Agree (ink) and Ask for changes (a required note, What
  needs changing?), one review of the use case; while @ba checks or points are open, Agree is disabled with a lock and
  one line in `attention` says what opens it, named in its `aria-describedby`. An author, a reader, a version no
  longer in review and a use case this version does not touch each get one plain line instead. After a decision the
  card says what it did, takes the focus, and offers Next use case (the next one waiting for the reader) or Back to
  the list. The version's review lists the same use cases with Read and review (View for a reader) on each row. The
  notices srs_review (to the reviewers, once nothing holds the version: the use case's review when it has one to
  review, else the queue) and srs_reviewed (to its author) open them. A document's pages share `DocumentHead`: the title, the slug as a chip, the kind, one
  line with template, visibility and the approved, in-review and latest versions, Compare and Export (a `.md` the
  browser saves), then the tabs Read, Versions, Review vN and Comments with the open threads counted. Read
  (`/documents/{slug}?v=&s=&edit=`) shows the approved version unless a version is picked (a menu of links, not a
  select), its headings as a tree in a 240 px column from lg (a dot in `review-solid` marks what changed since the
  approved version; a disclosure on narrower screens), the open item in a card drawn by its kind (a use case as facts,
  its Activity flow as a table whose codes link, its business rules and screens; a table row as its cells), and the
  version, its checks and the open threads in an 18 rem column from xl. A writer edits an item of the latest version in
  place, which saves the next version as a draft; a 409 keeps the editor open with the other writer's text above it,
  to merge by hand and save on the newer version. A draft carries a banner with Submit for review, which says the
  problems that refuse it. An item's page (`/items/{code}`) heads with the code as a chip before the h1, the kind and
  the version's state, a `review` banner when a newer version changes it, its threads, and the Traceability card read
  from the knowledge graph (tasks, plan steps, commits and pull requests, tests; the build it read, or why there is
  none). The review (`/versions/{n}`) shows the approval slots of the policy in the effective config, the Findings
  card, the reviewer's form (Approve or Request changes, which needs a note) or why the visitor cannot review (a
  reader, an author of a version since the approved one, admins too), what approving approves, the checks and the
  review history. The Findings card (`findings-card.tsx`, plan srs-conflicts-and-tasks), which readers see too, lists
  the conflicts @ba found in the document in three groups under a heading with a round count: to decide (open, level
  decide; the count in `attention`), other open, settled (the one settled last first). A finding is its level as a tag
  (decide in `attention`, as a task's urgent priority), its kind as a tag, its state as a pill (open neutral, resolved
  green, waived an outline), `#id` and the version it was found on, its summary, the item it is about and its sources
  as chips (a code links to its item's page, in another document when the reader sees it; a graph node to its page);
  an open one links its settle chat, a settled one says on `surface-sunken` who settled it (a member, the knowledge
  graph, @ba's waiver), when, how and the message that did. While @ba's review of the round is queued or running a
  neutral banner names the run (`#id` and its pill) and the page reads the document and the findings every 5 s until
  it ends; a review that failed, was lost or cancelled gets its own banner, since the list may miss conflicts. The
  card has a skeleton while it loads, a line when there is none, and an alert with Try again when the read fails.
  While a finding to decide is open, or the review runs, the form's Approve is disabled with a lock and Request
  changes is taken; a banner under the choices says why (`attention` with the settle chat for findings, neutral with
  the run for the review) and the Approve radio names it in `aria-describedby`. A 409 of the hub still shows as the
  form's refusal and reads the findings again. No control of the version's review settles or waives a finding; a use
  case's review settles one by its choices. Compare
  (`/compare?from=&to=`) counts the items that changed in one `MetricStrip` and draws each item's lines as a plan's
  diff does, unified or side by side from md. Import (`/x/srs/import`, a page without a menu item) previews the hub's
  dry run (counts, problems with their lines, what a next version adds, changes and drops, the outline) before Import,
  which a problem in a code refuses. Readers see a note that they only read, and no control that writes.
  An item's page offers Create task (a writer, while the project shows the plugin tasks), which opens the form of a new
  task with the item's code as its link, and the Traceability card opens each task's page (the graph's Ticket node
  while tasks is off). The tabs (`data/tab-nav.tsx`) and the banners (`feedback/banner.tsx`) are shared parts, since
  the Tasks pages draw the same.
- `components/tasks`, the native pages of the core plugin tasks (plan srs-tasks-plugins; docs/plugins.md, Core plugins),
  under `app/(app)/p/[project]/x/tasks/` with a layout that calls `requirePlugin("tasks", project, "board")`: Tasks in
  the menu (`Kanban`) is the manifest's page `board`; `backlog`, `mine` and `import` have no menu item and are the tabs
  Board, Backlog, My work and Import (writers) under each head. Its words are the `tasks` namespace of both message
  files; what the SRS and Tasks pages link across lives in `lib/core-plugin-links.ts`, since neither feature folder
  imports the other. A status is drawn by its group whatever the project names it (`badges.tsx`): to do neutral
  (`CircleDashed`), doing cobalt (`CircleDot`, as a plan step at work, without the pulse), in review violet (`Eye`), done
  green, cancelled outline, a status the config no longer lists a question mark; priority is a tag (urgent in
  `attention`, the one that asks for a person now; high, medium and low neutral with an arrow); a sprint's state is a
  pill (active green `Play`, planned neutral, closed outline). The board (`/board`, `?sprint=` or `?backlog=1`; the
  active sprint, else the next planned one, else the tasks of no sprint) heads with the sprint's name, its state, its
  days and goal; the Sprint picker (active first, planned by start, closed newest first, No sprint) navigates, and Role,
  SRS item (the codes the tasks link) and Only mine filter in place (`ToolbarFilters`, the phone's sheet), with the
  count said in a polite live region. The columns are the config's statuses but the cancelled ones (counted under the
  board, with a link to the backlog), in a focusable region that scrolls sideways on its own, columns of at least
  13.5 rem, 85 % wide and snapping on a phone; a column shows 12 cards (6 on a phone) before Show all. A card is the
  ref in mono, the type's icon, the priority tag and the assignees' initials, its title linking to its page (three lines
  at most), the codes it implements (three, then `+2`), its plan steps done (`1/2`, green once all are), its BA, QA and
  Dev and its due date (red with Overdue once passed on an open task); a writer's card has its Status and Assignee
  menus, which are the way by keyboard and touch, and drags to another column (the column takes `surface-selected` in a
  `brand` edge while it would take the drop). Either moves the card at once in every list, asks the hub, says what
  moved in a toast, and puts it back with the hub's reason when refused (`useTaskEdit`). The backlog (`/backlog`) is a
  section per sprint (active, planned by start), No sprint, then the closed sprints folded in a disclosure, each a
  `DataTable` (ref and title, status, priority, assignees, links, due, and a writer's Sprint menu; a list of rows under
  768 px) with its state, days, count and Open its board; New sprint (a dialog: name, goal, days, Start it now while none
  is active), Start sprint on a planned one while none is active and Close sprint on the active one (a dialog that
  moves its unfinished tasks to a planned sprint or out of every sprint). My work (`/mine`) is the visitor's tasks,
  open, then done or cancelled, with a My part column. A task's page (`/board/{ref}`) heads with its ref chip before
  the h1, its status, type and priority, a line with who made it and when, its sprint and parent as links and the
  source an import took it from, and a writer's Status menu; then Description (Markdown, edited with the title in
  place), Links (use cases and requirements opening their SRS page, Retired once dropped; plan steps with their status
  in the plan and latest runs; runs with their state; pull requests by `owner/repo#88`, opening the forge; a link to
  what the visitor may not read says only that it is there; a writer removes each and adds several in one line:
  codes, `plan#step`, `#431`, URLs), Activity (who changed what, the hub for a plan step turning done with its cause)
  and Comments, and from lg a 20 rem Details card (type, priority, sprint, due date, parent, the assignees and the BA,
  QA and Dev as chips with remove buttons and an Add someone menu of the project's members, visibility), each saved as
  it changes. A new task (`/board/new`, `?link=` from an SRS item, `?sprint=` from the board) is one form: title, type,
  status, priority, sprint, due date, assignee, description and links. Import (`/import`) reads evo-tasks/1 JSON
  (pasted or from a file), says when it is not JSON, previews the hub's dry run (counts, the tasks imported before and
  skipped, problems with their task's key) and imports once no error stands, then opens the backlog. Readers see a note
  that they only read, and no control that writes; a card does not drag for them.
- `components/canvas`, the native pages of the core plugin canvas (plan living-lean-canvas; docs/canvas-plugin.md), under
  `app/(app)/p/[project]/x/canvas/` with a layout that calls `requirePlugin("canvas", project, "canvases")`: Lean Canvas
  in the menu (`Table`) is the manifest's page `canvases`; a canvas, a claim and a baseline are pages below it. Its
  words are the `canvas` namespace of both message files. A claim's status is a pill of its own
  (`components/status/claim-status.tsx`, which a problem's page shows too), not in `STATUS_LOOKS`: assumption neutral,
  testing violet (being checked), validated green, invalidated red, retired outline;
  amber stays for what needs a person (a baseline waiting for review, a test card past its deadline). The canvases
  (`/canvases`) are one `DataCard` table: name over slug, claims, their statuses as one bar of segments (an image named
  by its counts), who made it, when it changed; New canvas (a dialog: product name, a slug made from it, description)
  is a writer's, Signals and Settings sit beside it. A canvas (`/canvases/{slug}`, `?archived=1` with archived claims)
  heads with the product's name and slug, Export JSON (`evo-canvas/1`, which the browser saves) and a writer's Add
  claim; then the banner of a baseline that waits for review, the claims by status in one `MetricStrip`, the proposals
  that wait (new claims and changes from @strategist, changes of status from the value check; those one writer made
  for one reason, a brainstorm's, sit under that reason said once with who made them and the run as `RunRef`; a new
  claim reads as the claim it would make, its cell and confidence as tags, its text, its test card as the claim's page
  shows one in a `surface-sunken` well, then its signal keys; a change shows its fields before and after; Accept or
  Reject with a reason), the grid, and the baselines before. The grid is the printed Lean
  Canvas from xl (ten tracks: Problem, Solution over Key metrics, the value proposition, Unfair advantage over Channels,
  Customer segments, then Cost structure beside Revenue streams), two columns from md, one on a phone; the cells come in
  the order Lean Canvas numbers them, which the keyboard and a screen reader follow, and each shows its number. A cell
  is a well of `surface-sunken` with its name, what goes in it, and a writer's Add (a dialog of the claim's fields); a
  claim's card is its code, its status, its text linking to its page (four lines at most), its confidence, its real
  supporting evidence over all its evidence (`1/3`, green once one is real) and its test card's deadline (amber once
  past without real evidence). A claim (`/claims/CL-3`) heads with its code before the h1, its status, cell and
  confidence, and a writer's Edit and Ask for review now (a baseline of that claim at once, for another writer); the
  editor starts from the rev the page read, and a 409 keeps the writer's fields, says who wrote which rev and what they
  changed, and carries the writer's own changes over to the newest rev or starts again from it. Beside the evidence
  pane (each piece's kind, direction, synthetic tag, whether it is real and why not, its summary, link and who added it,
  and for what the hub wrote the check it rests on, value against threshold, met in green and not met in red; a writer
  adds, confirms what an agent added, and withdraws with why), @strategist's judgings with each verdict and why, and the
  history (each rev, newest first, with its kind, who wrote it, why and its fields before and after; Compare revs reads
  the hub's diff of any two; Undo on the current rev), a 22 rem column holds the test card (as Strategyzer's: we believe,
  we will test, we measure, we are right if) and the links (use cases as chips, signal keys opening their series). A
  baseline (`/baselines/{n}`, the link of the notice canvas_baseline, which the Inbox shows as Review the baseline) heads
  with its number, state and week, a banner with what waits and when it was proposed for, in the baseline's own time
  zone; each item is a card: the claim, what it asks (from one status to another, or the deadline an overdue test card
  passed), its evidence, who may not decide it, then the decision made or the reviewer's form (a reason, and Accept,
  Reject or Defer; for an overdue card a new deadline after today with Extend, or Retire); once approved, the snapshot
  lists each claim at its rev and status in effect with its hash. Readers see a note that they only read, and no
  control that writes.
- `components/signals`, a project's Signals (`/p/{project}/signals?key=&tenant=&days=`, first in the sidebar's Business
  cycle, `RadioTower`; docs/signals.md), the page the value check links from the evidence it writes. Its
  words are the `signals` namespace; the reads both it and the canvas pages make are `lib/signal-queries.ts`. The keys
  of the registry are one `DataCard` table: the key in mono opening its series, kind, source, what it measures and the
  latest value with its unit and time (one read of each key, its newest signal). A key's series heads with the key and
  its kind, a tenant field that applies on Enter (with a button that clears it) and the span (7, 30 or 90 days or a
  year, a `Segmented`, 90 by default, the value check's window); numbers draw as one 2 px `chart-1` line through a dot
  at each signal (Recharts, loaded on demand), and every series, numbers and feedback alike, is a table of its values,
  the newest first, with when, the tenant and who sent it. It shows values and their series over time and analyses
  nothing.
- `components/loop`, a project's Problems (`/p/{project}/problems` and `/problems/{code}`, in the sidebar's Business
  cycle after Signals, `Bandage`; plan problem-oriented-hub): what hurts, before any solution, which goals, claims and
  plans point back to and the Loop goes from. Its words are the `problems` namespace; the reads are
  `lib/problem-queries.ts`, since the plans, goal and claim pages name problems too. The list is one `DataCard` table:
  the rank, the code chip and the statement opening the problem over who it hurts, its metric in mono, its status, its
  owner and when it changed; the open problems come first and each status by rank, and a facet of the statuses with
  their counts filters it (`?status=`). A problem (`/problems/P-3`) heads with its code before the h1, its status (open
  neutral, solved green, dropped an outline: a problem is watched, never a state that needs someone), and a writer's
  Close problem (or Reopen) and Edit; a closed one says how and why under the head, in a success banner when solved.
  The main column holds what hurts (who, when, how they cope today), the metric (its key, aggregate, window and tenant,
  then a `MetricStrip` of the figure over the window as the hub sums a goal's metric up, with a sparkline of the values,
  the latest signal and the signals counted, all from the key's signals the member reads), the goals that answer it,
  the claims that link it grouped by canvas with each one's cell and status, the plans that name it with their state
  and steps done (a `Meter`), and the Loop's chains that go from it (`ChainList`); a 22 rem column holds its details
  (owner, rank, revision, why it closed, the revision's note) and its history, newest first, with what each revision
  changed. A writer adds a problem (New problem: a dialog of what hurts, who, when, how they cope today, an optional
  metric of a key of kind number, rank, owner and a note), which takes the project's next code read again just before
  the write and creates only (`if_revision` 0); edits one whole at the revision the page read, keeping its status; closes
  one as solved or dropped with a reason; and reopens one. A 409 says another writer wrote it since, and the form then
  holds their revision. Readers see a note that they only read, and no control that writes. Elsewhere a problem is a
  chip of its code (`components/data/problem-chips.tsx`) that opens it, named by its statement for a screen reader and in
  its tooltip: in the meta line of a plans list row, beside a plan's revision, beside a
  goal's code and in its details, and in a claim's links. A chain's rail starts from the problem its goal answers.
- The core plugins crm, pm and marketing have no page of this web: each ships its pages as files of the UI kit under
  `evo_agents/core_plugins/<plugin>/ui/pages/` (plain ES2017 on `plugin-kit/1`, the kit's classes only, a shared
  `common.js` and `common.css`, the words in `i18n/en.js` and `vi.js` through `evo.messages`), framed by
  `/p/{project}/x/{plugin}/{page}` as an isolated plugin's are, and `/x/<plugin>` leads to its first page. A page reads
  the viewer's role from its context and shows only the controls that role has; its headings start at h2 under the
  frame's h1; a confirmation is a `<dialog role="alertdialog">` inside the frame; tabs are links that navigate the hub's
  page through `evo.navigate`, so the URL is the hub's. Dates show in the browser's time zone, short date and time with
  the long form as the title; money is US dollars with two decimals.
  - crm `contacts`: the pipeline is a row of five toggle buttons (All, then lead, invited, activated, retained, each
    with its count, `aria-pressed` on the one shown) that filters the list in the page; the list is a table: the login
    in mono opening the contact, the stage as a badge (lead outline, invited info, activated and retained success),
    where the person came from, first seen and in this stage since. A contact is the page's sub path
    (`/contacts/{login}`), with a back link, the login, its stage and a link to the GitHub profile; then its
    touchpoints, newest first (kind, ref, link, a note's text and who wrote it) beside the stages it reached. A writer
    adds a note (1,000 characters at most); an admin's Delete contact asks first, saying everything goes for good, as
    the person asked. Readers see a note that they only read, and no control that writes.
  - pm `daily`: one day's report, today unless `?date=` picks another (Today goes back), in eight sections (done,
    sprint, blocked, escalate, late, review, stale, load), each task linking to its page on the tasks board and each
    blocker naming who it waits on and its age; a project without tasks, or before the first report, says so.
  - marketing `overview`, `posts` and `weekly`, one row of tabs. The overview heads with Stop all posting (a writer's,
    asked first; an admin's Resume posting once stopped, with the danger banner of the reason), then the month: the
    channel accounts, the breakers open (red once one is) and the cost against the cap as a meter (`warning` from 80 %,
    `danger` once spent, the split between spent and held by posts in flight below it), and the channel accounts as a
    table: channel and account (and whose, for a personal one), mode, the breaker (Closed, or Open with its reason and
    an admin's Close breaker), the login session of a browser channel (Expired in amber) and its health. Posts are
    grouped by what the gate did: drafts to share by hand (a member's personal account, a Facebook group; each with
    Copy text, which tries the clipboard and the browser's copy, and otherwise selects the text and says so), waiting
    for the gate, passed, went out (with its link and cost) and stopped (with the reason); their text is a writer's, so
    a reader is told so. The Growth weekly, the link of the Monday notice, is the bulletin's Growth section: each
    Goal's signal against its target (Met, Not yet), the posts that went out, the breakers open, the week's cost and
    the month's meter, and the drafts kept for the blog project the config `proposals_project` names. Its page
    `decide` (slot `decide`, out of the menu) is its panel on the Decisions page: a Growth card of what waits for a
    person, each open breaker, each browser channel whose login session expired and the month's spent budget, each
    with who acts and Open to the overview; while nothing waits it sizes itself to 0.
- `components/docs`, the native pages of the hub's feature docs (docs/hub.md, Docs), under
  `app/(app)/p/[project]/x/docs/` with a layout that calls `requirePlugin("docs", project, "documents")`: Docs in the
  menu (`BookOpen`) is the manifest's page `documents`, a 404 where the project has the feature off. Its words are the
  `docs` namespace of both message files. The documents (`/documents`) are one `DataCard` table: title over slug, the
  latest version as a `v3` chip, who saved it and when; New document for writers. A document's pages share
  `DocumentHead`: the title, the slug as a chip, one line with the version shown, its author and time and the
  visibility, Edit for a writer, then the tabs Read and History (the count of versions). Read
  (`/documents/{slug}?v=N`) draws the version as `SafeMarkdown` with `variant="page"` (# and ## are h2 under the page's
  h1) in a column of at most 48 rem, and with `images`: an image whose source is a name the version holds is drawn
  from the hub's own origin, as wide as the text at most, in a `border` edge with the container radius, its title as a
  caption in `muted-foreground`; any other stays the placeholder. A version picker (a select that navigates) sits in
  the head once there are two, and an older version carries an `attention` banner with Read the latest. An HTML version
  (`format` `html`) is drawn by `PageFrame` instead, in a column as wide as `max-w-screen-2xl`: its `page_url` in an
  iframe with `sandbox="allow-scripts allow-popups allow-popups-to-escape-sandbox"`, never `allow-same-origin`, as tall
  as the window below the head (at least 32 rem), in a `border` edge with the container radius on white, and under it
  a line with `ShieldCheck` saying the page runs in a sandbox and the link Open the page alone. History
  (`/history`) is a `DataTable` of the versions, the newest first: the number as a chip that opens it, what it changed
  over its title, the author, when. The editor (`/documents/{slug}/edit`, and `/new` for a new document) is one form:
  title, the slug made from the title until edited (fixed once the document exists), for a new document its Kind (a
  select: Markdown with images, or HTML page; a document keeps its kind in the editor), the Markdown in mono with Write
  and Preview tabs (an HTML page is its source in mono alone, without Add images or Preview, since it runs only in the
  hub's sandbox), Add images (PNG, JPEG, WebP or GIF of at most 10 MB, refused in a toast before any upload), which uploads
  each file and puts `![name](images/name.png)` at the cursor, the preview drawing an image uploaded here from its file,
  and What this version changes. Save sends only the images the Markdown shows, on the latest version it read (0 for a
  new document); the hub's 409 shows above Save. Readers see a note that they only read, and no control that writes.
- `components/data/markdown.tsx` (`SafeMarkdown`, re-exported from `components/memories/markdown.tsx`): Markdown written
  by people and agents (memory bodies, decisions, chat messages) through react-markdown without
  raw HTML: tags show as text, only listed elements render, links keep http(s), mailto and anchors, images are
  never loaded unless the page passes `images` (the Docs pages, which hold their images on the hub), headings move under
  the page's h1 and the card's h2, or under the h1 alone with `variant="page"`.

Themes come from `next-themes` with the `class` strategy and follow the system until the person picks light
or dark in the user menu. The language is the `NEXT_LOCALE` cookie set from the same menu: English without it
(or with a value that is not a locale), Vietnamese when it says `vi`. The browser's Accept-Language is not read,
so the server renders a page the same way for everyone who has not picked a language.

### Machines view

The Workers page (`/workers`, `components/workers/workers-page.tsx`) opens on the machines: one host runs several
workers, and what a person acts on (a full disk, memory held back, a machine gone quiet) belongs to the host, not to
each of its workers. A Machines | Workers segmented control at the start of the toolbar switches the view and keeps it
in the URL as `?view=` (none for Machines, `?view=workers` for the worker table); each view keeps the search `q`, and
its own filter (`state` for machines, `status` for workers). The page reads `GET /v1/machines` (prefetched on the
server with the workers, asked every 10 seconds) and `GET /v1/workers` for the rows inside a machine. The pure parts
are `lib/machines.ts`, the pills `components/status/machine-status.tsx`, the meters
`components/data/machine-meter.tsx`.

The page reads top down:

- **Needs you** (`machine-needs.tsx`), only while something needs a person: each machine once, with its first state a
  person acts on, its figure (free disk of the total and what Docker keeps unused, memory in use and stall), one line
  of what to do, and one action:
  Copy cleanup command for a disk state (`docker image prune --all --filter until=72h`, run on the machine itself: the
  unused images created more than 3 days ago), Revoke for a machine offline 7 days (each of its workers the visitor
  owns, or all of them for a hub admin, once its hostname is typed out; Open machine when the visitor owns none of
  them), Open machine otherwise. Then each worker that cannot update itself, with Open worker. The count beside the
  title is an `attention-soft` pill.
- **The metric strip**, four cells: Machines online ("3 / 4", and the offline one's last heartbeat), Slots in use
  (`running` with the live dot, on which machines), Lowest free disk (the machine and its reserve; `attention` when it
  is in a disk state) and Most memory in use (the machine and its stall; `attention` when held back).
- **The machine table**: Machine (hostname in mono over "os arch, owners", a chevron that opens the row), Status,
  Slots, CPU, Memory, Disk, Workers (the count over the daemon version, or "N versions"), Heartbeat (`danger` while the
  hub cannot reach it). A machine the hub cannot reach, or whose daemons send no figures, gives the three meter columns
  one quiet line instead ("No report since Nov 1, 2026.", "Daemon 0.70.1 sends no health."). An opened row lists its
  first five workers (name, state, slots, daemon, runtimes, heartbeat), then "Show all N workers" (the Workers view
  searched for the machine key, which its search matches beside the hostname, so "gpu1" leaves out "gpu10") and "Open
  lumen-01". Under 768 px the table is a list: the hostname and its pills, one line of counts, three small meters, and
  no sideways scroll at 375 px.

**Say the unusual.** Status shows a pill only for a state; a healthy, idle machine shows nothing and says "Healthy,
idle" to screen readers. At most two pills, then "+N". The worker table drops the green Idle pill the same way: an
idle worker is a dash, "Idle" for screen readers.

**The meter.** The figure comes first and carries the meaning, over a caption: CPU "19%" over "3.1 load, 16
cores" (the pressure once saturated), memory "67%" over "21.4 of 32 GB" (the stall once held back), disk
"138.1 GB free" over "of 231". The 4 px bar under it is a hint, `aria-hidden`, on a `border` track: `neutral-solid` while
fine, `attention-solid` (and the figure in `attention`) once the hub puts the machine in the state that meter
explains, `running` for the slots that hold runs. The amber follows the hub's state, never a threshold of the web's
own. The disk bar shows the used share and carries the reserve as a 2 px `foreground` tick 10 px high, at the point
where free space falls under the reserve ("No runs past this line: 20 GB reserve" as its title); the figure still says
what is free. Small meters (Home's card, the phone list) drop the caption and put the name before the figure ("CPU 19%",
"Mem 67%", "Disk 138 GB").

**Machine states**, in the hub's order; a row shows the first two, Needs you the first of the six a person acts on:

| State | Pill | Tone, icon | Needs you | What to do |
|---|---|---|---|---|
| `offline_long` | Offline N days | `danger`, `WifiOff` | yes | Revoke it, or start its daemon again |
| `offline` | Offline | `danger`, `WifiOff` | yes | Check the machine and its worker service |
| `no_runs_disk` | No runs: disk | `attention`, `HardDrive` | yes | Copy cleanup command, free space |
| `held_memory` | Held back: memory | `attention`, `MemoryStick` | yes | Lower its slots, or look at the run that takes the memory |
| `not_ready` | Not ready | `attention`, `TriangleAlert` | yes | Run doctor and fix what it found |
| `disk_low_soon` | Disk low soon | `attention`, `HardDrive` | yes | Copy cleanup command before runs stop |
| `cpu_saturated` | CPU saturated | `attention`, `Cpu` | no | Nothing; the CPU meter turns amber |
| `draining` | Draining | `attention`, `Hourglass` | no | Nothing; it takes no new run |
| `busy` | N runs | `running`, `Activity`, live dot | no | Nothing |
| `never_connected` | Never connected | `neutral`, `CircleDashed` | no | Start its daemon |
| none | sr-only "Healthy, idle" | | no | Nothing |

**Elsewhere.** The sidebar's fleet line counts machines ("N machines need you" with an `attention` dot only then) and
Home's Fleet card lists the visitor's machines with three small meters; both read `GET /v1/machines`. A machine's
own page (`/workers/machines/{key}`) is where its name links.

### Machine page

`/workers/machines/{key}` (`components/workers/machine-page.tsx`, the logic in `lib/machine-page.ts`) is one machine,
from `GET /v1/machines/{key}?range=` asked every 10 seconds; 404 (a machine none of the visitor's workers runs on, for
a member) is the kit's not-found state. It reads top down:

- **The header**: the hostname in mono, its state pills (the Machines view's, at most two), "Machine, os arch. N
  workers of owners, first registered date", and two actions. Update all now asks Update now of each worker the
  visitor owns there whose daemon runs another commit than nightly (shown to an owner, disabled while none is
  ready). Drain all drains each worker the visitor may change (theirs, or all for a hub admin), once the hostname is
  typed out (`ConfirmByName`, warning tone).
- **The disk note**, only in `no_runs_disk` or `disk_low_soon`: an amber `role="note"` that says what is free of the
  total, where runs stop and start again, when free space reaches the reserve at the last day's rate, and what Docker
  keeps unused, then the cleanup command in mono with Copy cleanup command. The page never runs it: the person runs
  it on the machine. A daemon that says Docker keeps under 0.1 GB unused gets no command.
- **Health**: CPU, memory and disk over 1 hour, 24 hours or 7 days (a segmented control kept in the URL as `?range=`,
  none for 24 hours), from the samples the hub buckets by 1, 5 or 30 minutes. Each panel gives the figure now and its
  caption (the meters' words), a 110 px chart (Recharts through `ui/chart.tsx`, loaded with `next/dynamic`): the
  measure in `chart-1` over `brand-soft`, `chart-grid` rules at the ends of the scale, a bucket with no sample a break
  in the line. Its thresholds are lines across, named in the legend under it: CPU 90% (`neutral-solid`, dashed);
  disk low soon (`attention-solid`, dashed) and no runs at the reserve (`danger-solid`). Then the peak of the range in
  words ("Peak 71%, 21 h ago"); disk says its change over the last day and its lowest. The chart is one image named
  with the range and its lowest and highest values, so nothing rests on the drawing.
- **Heartbeat, last 24 hours**: the strip above, from the minutes the hub recorded for the machine.
- **Runtimes and logins** (per runtime, how many workers are signed in, on the hub's lease, signed out) and
  **Daemons** (each version and its workers), side by side from `lg`.
- **Workers on this machine**: the first ten, those holding runs first, then "Show all N workers"; under 768 px the table drops Daemon and Projects, under 640 px Heartbeat.

At 375 px the header actions wrap under the title, the panels stack, the range control fills the width, two of the
five axis ticks hide, and nothing scrolls sideways.

### Observe: work and timeline

Observe (`?mode=observe` of an agent system, `components/systems/observer.tsx`, the logic in `lib/systems-work.ts`)
reads as one page from top to bottom: the numbers of the last 24 hours, the work list, the work selected, then the map.

- Numbers (`work-summary.tsx`): one `MetricStrip` under the small heading "Work of the last 24 hours" with Open, Needs a
  person (the one cell in `attention`), Failed, Median time to close ("-" while no work closed) and Cost, from
  `GET .../work/summary?hours=24`. Work the reader may not read is left out and said under Open. A load error is a
  `danger` line in place of the strip.
- Work list (`work-list.tsx`): a `DataCard` with the filters All, Needs you, Running, Failed and Done as a
  `FacetGroup`, each with its count, and "{shown} of {total}". Needs you is work waiting on a decision put to the
  viewer. The table: Work (the title, else "Work {id}", with `#id` and who opened it), Status, At (the agent the work
  is at, by display name), Waits for (an agent's answer, a person at a run, or a person's decision with its question
  in `attention`), Time (to now while open), Runs, Cost against the budget of one work (`limits.trace_usd`) as a
  `Meter` that turns `warning` at 80 % and `danger` past it, and Open with Work chat and Trace. Below 768 px At,
  below 1024 Waits for and below 1280 Runs drop out; on a phone each work is a `DataList` row that selects it. The
  filter lives in `?filter=` (replaced, not pushed). Empty, no match (with Show all), loading and error states are
  the kit's.
- Status (`work-status.tsx`): a `StatusPill` per work: Running `running` with the live dot, Needs a person
  `attention`, Failed `danger`, Done `success`, Unknown in outline for a trace an older hub wrote. Colour says only
  state.
- The work selected (`work-detail.tsx`, `?work={id}`, pushed so Back returns to the list): a card with the title,
  "Work {id}", its status, runs, cost and time, its goal and done-when, Work chat, Trace and a close button. Under
  it, side by side from 1024 px and stacked below:
  - Timeline by agent (`work-timeline.tsx`): a lane per agent, its display name on the left and a track of bars from
    `timeline.runs`: Queued (a dashed neutral outline), Running (`running`, pulsing while open unless motion is
    reduced), Done (`success`), Failed (`danger`), Parked (a soft `attention` fill inside a solid edge), Waiting for an
    answer (neutral). A decision put to a person is an `attention` diamond with a line at the moment it was asked. The
    axis gives the time since the work started; the key under it names each look, so no state rests on colour alone.
    Each bar says its kind and times to a screen reader.
  - Hand-offs (`work-handoffs.tsx`): the turns from one node to the next in order, with the time; one the hub refused
    shows Refused in `danger` with its reason, one off the design is tagged in `attention`, and the heading counts the
    hand-offs and those off the design.
- The map: with no work selected it draws all work (the five newest for states, the last 50 for numbers); with one
  selected it draws that work's own numbers and fades to 30 % every node and line off its path, its lines drawn as
  emphasised. A line no work crossed shows its dot, never a 0. The view fits every node with room for the words under
  them (32 px above, 72 below, 96 at the sides), again when the path changes.
- Live: the trace stream updates the list, the numbers (their query sits under the metrics key) and the work
  selected; there is no live badge, only the line when the stream fails or ends.

## Accessibility

- Text contrast at least 4.5:1 in both themes (tables above); a 2 px focus outline in `ring` (`focus-ring`, the
  brand cobalt) with a 2 px offset on every focusable element.
- A skip link to `#main`, one `<main>`, a labelled `<nav>` and breadcrumb, an `h1` on every page.
- Keys (`components/shell/shortcuts.tsx` lists them all, and `?` shows them): Cmd K or Ctrl K opens the command
  palette, `/` focuses the page's search, G then H, I, P, R, C or W goes to Today, Inbox, Plans, Runs, the Curator or
  Workers, D
  opens Dispatch on a writer's project page, `?` lists the keys, Cmd or Ctrl with Enter sends an answer or a message,
  Enter sends a chat's message and Shift with Enter adds a line to it, J and K move between the Inbox's rows, Ctrl or
  Cmd with B folds the sidebar, Esc closes and gives focus back; each is shown in a `kbd` beside what it does
  or in the palette's foot. A single key never takes a key pressed with Cmd, Ctrl or Alt (the browser's and the
  screen reader's own), nor one typed in a text field, the web terminal, a menu, a list or a dialog
  (`characterKeyBlocked` in `lib/keyboard.ts`); a screen reader in browse mode keeps its letters, since the page never
  receives them. The shortcuts dialog turns single keys off on this browser (WCAG 2.1.4, for speech input and switch
  devices); the keys with Cmd or Ctrl stay.
- `e2e/a11y.spec.ts` runs axe (WCAG 2.2 A and AA rules) on every page and open menu in light and dark and
  fails on any serious or critical violation.

## Adding a page (steps 25 to 28)

1. Add the query to `src/lib/queries.ts`, or to `queries.ts` in the section's own components folder (memories,
   skills); it takes `() => ApiClient`, so the server and the browser share it.
2. Make the route a server component that calls `prefetch` and wraps a client component in
   `HydrationBoundary` from `src/lib/api/hydration-boundary.tsx` (ESLint refuses TanStack's own: the shell reads
   some of the page's queries before the page renders, and TanStack's would hold those back, so the server would
   send a skeleton; `e2e/server-render.spec.ts` checks Today, Workers and Runs); the client component reads with
   `useHubQuery` and renders through `QueryView`.
3. Add the sidebar entry to `PROJECT_NAV` or `HUB_NAV` in `components/shell/nav.ts` (with the `group` of the fold it
   belongs in, next to that fold's other items, unless visitors open it every day), and its label under
   `nav` in both `messages/vi.json` and `messages/en.json` (a unit test keeps the two files in step). An area a hub
   admin may turn off (a feature `evo_agents.hub.features` declares, `FEATURE_IDS` in `lib/hub-settings.ts`) names its
   `feature` on the entry, which hides it from the sidebar and the palette, and its route segment gets a layout that
   calls `requireFeature`, so its pages answer 404 as its API does.
4. A core plugin's page (section Plugins, `components/plugins`): its components in a feature folder of their own, its
   route under `app/(app)/p/[project]/x/<plugin>/` with a layout that calls `requirePlugin(<plugin>, project, <page>)`,
   no `PROJECT_NAV` entry (the menu lists it from the plugin's manifest once a project enables it, in the fold its
   page's `area` names), and its words under
   a namespace of its own in both message files.
5. Add the page to `PAGES` in `e2e/a11y.spec.ts`. Seed data with the `admin`, `member` and `signInAs`
   fixtures from `e2e/support/fixtures.ts`. Specs see the English default; a spec that matches Vietnamese
   copy says so with `test.use({ uiLocale: "vi" })`, which sets the locale cookie on its browser context
   (`e2e/locale.spec.ts` checks both).
