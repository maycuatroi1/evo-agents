# The evo-agents hub

The hub is one server a team shares for four things that otherwise live on single machines: Claude Code's memory
files, the plans of each harness, skill directories, and knowledge graphs. Machines talk to it with
`evo-agents hub ...` commands and through the `evo-hub` Claude Code plugin; people read it in a browser.

A deployment has five parts, and an optional sixth:

| Part | What it runs | State |
| --- | --- | --- |
| api | `evo-agents hub serve`: the HTTP API under `/v1` and the MCP endpoint `/mcp` | none; `/cache` is a cache |
| worker | `evo-agents hub worker`: background jobs from a queue in Postgres | none; `/cache` is a cache |
| deliver (optional) | `evo-agents hub deliver`: the event bus's relay and consumers, with `EVO_HUB_BROKER_URL` (Worker and queue, Event bus) | none |
| web | the Next.js server of `web/` | none |
| Postgres | users, tokens, projects, grants, memories, plans, skills, graph builds, workers and runs, the decisions of plan runs and the notifications of members, the job queue, the audit trail | all of it |
| blob store | Cloudflare R2 (any S3 API works): skill bundles, run logs, source files and built graphs | content-addressed bytes |

A reverse proxy in front sends `/v1`, `/mcp` and `/.well-known/oauth-*` to `api:8080` and every other path to `web:3000`, on one domain.
The browser then sees the API on the web's own origin, and the session cookie reaches both.

## The web

The web reads the API only through a client generated from its OpenAPI document (`pnpm gen:api`, below), with the
session cookie. From 0.6.0 it follows the evo-agents hub UI kit, in light and dark; `web/DESIGN.md` describes the
design and `web/README.md` how to run and test it.

The sidebar is Home and Inbox, then the project's Overview, Goals, Work, Delivery, Knowledge, Agents, Apps and, for
project admins, Project settings. Work, Knowledge, Agents and Goals open their pages as tabs above the content, and a
plugin's pages join the tabs of the area its manifest names. Workers, Credentials (Accounts and Secrets are its tabs) and
the other personal pages are in the avatar menu; Administration shows for hub admins only. Merge queue, Releases, Cron
jobs, Curator, Browser and the SRS pages stay out of the menu until the project sets them up
(`GET /v1/projects/{project}/setup`, booleans only), and a page already open stays in it. The project's Overview shows
its state; its configuration is in Project settings. Show sandbox in the avatar menu brings the flagged items back
(Sandbox, below). The sidebar holds at most 15 items for every role: Apps lists the pages a project admin pinned (3
at most, `PUT /v1/projects/{project}/plugin-menu` or `evo-agents hub plugin pin`), or while none is pinned the
plugins' pages that fit, and the other pages open from the Installed tab of `/p/{project}/plugins`
(`docs/plugins.md`, section Pages). An old route redirects to its page and keeps its query. The pages that read a route of their own:

| Page | What it shows | Route |
| --- | --- | --- |
| Home, `/` | A chat with one of the agents you may give work to, over every project of your grants: the one you wrote to last first, its starters around the composer until your direct chat with it has a message, then that chat ("Chat home", below) | `GET /v1/me/chat-agents`, `PUT /v1/chats/direct/{handle}`, the routes of a chat |
| Today, `/today` | Today first: one sentence of what waits and what changed, the things that changed since you last looked, each a link, and a caught-up line, the seen mark moved only once the end of the list was on screen (`docs/notifications.md`, Today and its summary push); then what waits on you (Needs you: the questions asked of you), what runs and what ended lately over the projects of your grants, with your workers; a decision answered in a sheet over it, a failed step rerun from it; the author runs that wait for your reply in their chat (one that waits on a decision of its own stands in Needs you through the decision alone, not again there), and a decision of an author run without a plan named "Author run #N" with the run's title, never a link to a plan | `GET /v1/me/today`, `POST /v1/me/today/seen`, `GET /v1/me/overview` |
| Notification settings, `/settings/notifications` (the user menu) | push on this browser, turned on from one button, with the steps to add the web to the Home Screen on an iPhone or iPad first; your push devices, each with a test push and Remove; the tier of each kind of notification; quiet hours and their time zone; the time of the summary push; Hide details on the lock screen (`docs/notifications.md`, Push to devices). The web's service worker, `/sw.js`, which shows the pushes, loads without a session | `GET /v1/push/config`, `GET` and `PUT /v1/me/notification-settings`, `/v1/me/push/devices` |
| a run, `/p/{project}/runs/{id}` | its phases on a timeline; the Trace of its events (messages, thinking, each tool call with its argument, exit code, duration and output), the raw log and the owner's terminal as tabs; its tokens by type and the cost the agent reported; for an author run a Chat tab first among them (`?tab=chat`): the agent's and the owner's messages, whose turn it is, a reply box, End chat and a link to the plan it wrote or revises, and each decision the agent asked as a DecisionCard right after the agent's message that ended the turn which asked it, in the order asked: the owner picks an option with the mouse (the recommended one chosen already), adds words if they like and sends each card, an answered card folds to its answer (which the chat does not repeat as a message), the label of whose turn it is says how many decisions wait, another member reads the cards without a form, and "Asked you" in the Trace opens the card in this tab; for a plan run with a session for each step a Step sessions card, each step's agent session with its id to copy, the largest context it read and its cache reads; from 1280 px the session and the side column scroll on their own; a repo links to its forge page from the project's origin, and on GitHub or GitLab its branch and commit too | `.../runs/{id}`, `.../events`, `.../stream`, `.../chat`, `.../messages`, `.../finish`, `GET /v1/projects/{project}` |
| a project's plans, `/p/{project}/plans`, and a plan, `.../plans/{id}` | a plan's steps as Board (by status, the default), List (in plan order) or Graph (`?view=graph`): the graph of their dependencies top to bottom, a step under every step it waits for, lines solid when the step waited for is done and dashed while it is not, Ready steps tagged, a dependency implied by another one not drawn; a step selected (`&step=11`) dims what it neither waits for nor unblocks and opens a read-only inspector beside the graph from 1024 px and in a bottom sheet below, with its dependencies, what waits for it, What to do, Verify, Evidence, its acceptance criteria and a link to the step's page; the view is kept in the URL and on the browser for the next plan; New plan and Revise with agent, for a writer: a dialog takes the request, the worker and the model as Run plan does, and queues an author run (Workers and runs, below) | `POST /v1/projects/{project}/author-runs` |
| Insights, `/p/{project}/insights` | the project's runs by UTC day over 7, 30 or 90 days: outcomes, failure rate, p50 and p90 run time, tokens by type, each chart with its table | `GET /v1/projects/{project}/runs/stats` |
| Merge queue, `/p/{project}/merge-queue`, `.../merge-queue/figures` and `.../merge-queue/policy` | the hub's merge queue on GitLab (`docs/merge-queue.md`): the merge requests waiting, in their turn and after their merge, why each waits or is blocked, its gates, verdicts and ledger, each repo's breaker and the audit samples waiting for an answer; the figures of each repo, agent and model; the autonomy policy, its form, its revisions and the comparison of two. A reader reads; an admin edits the policy, answers samples, approves a manual release, asks for a revert and resets a breaker | `GET /v1/projects/{project}/merge-queue`, `.../merge-queue/figures`, `GET` and `PUT .../policy`, `.../policy/revisions`, `.../policy/compare` |
| Goals, `/p/{project}/goals` and `.../goals/{code}`; Loop, `/p/{project}/loop` and `.../loop/items/{id}`; Decisions, `/p/{project}/decide` | the project's goals with their metric against the target and their work items by state; the Loop's work items by state or by chain, why each waits, and a work item's chain from the goal to the release with its ledger; the decision board, the three gates first (`docs/loop.md`). A reader reads; an admin turns the Loop on or off and resets its breaker | `GET /v1/projects/{project}/goals`, `.../loop`, `.../loop/items`, `.../loop/items/{id}`, `.../loop/goals`, `.../decision-board`, `GET` and `PUT .../policy`, `POST .../loop/resume` |
| Knowledge graph, `/p/{project}/kg` (the explorer, the sidebar's entry after Chats), its builds, `.../kg/builds`, a cluster, `.../kg/cluster?id=`, the review queue, `.../kg/review`, and a node, `.../kg/node?id=` | the explorer: the graph at once, as the level-1 clusters sized by members and joined by their links, a cluster opening into its parts drawn the same way and a part into its members, a node into its direct neighbours, each neighbour expandable in place (`?cluster=`, `?node=` in the URL, so back and forward walk it); a rail with search (`?q=`), the graph's nodes, edges and clusters, its kinds as filters and the scope's list; an inspector for the cluster or node selected (kinds, parts, linked clusters; facts and relations); drawn with sigma.js and graphology, the one canvas of every view of the graph, loaded on demand, the lists carrying the same data for screen readers. Its Entities view (`?view=entities`, with `entity=`, `depth=` and `limit=`; the view the explorer opens on when the URL names no view, scope or search and the graph has entities the reader can see, `?view=clusters` keeping the clusters) draws the entity graph with sigma.js and graphology, loaded on demand: the entities most documents mention, coloured by kind with a legend that filters, sized by documents, relations named on hover or select or all at once, search, a double click opening neighbours, depth and count controls, an inspector with description, keywords, weight, provenance and citations to the source, isolated entities listed in the rail, and for a graph with no entities the reason, a cost estimate by document count and, for a writer, one button that turns the entities step on (strategy entity-graph-api, when the project's has none) and queues a build, then says the build is under way and reads the graph again when it is done; a sink the project's knowledge.yaml lacks is named and keeps the button off. The builds page: the build's status and size, the commits its sources read, the shape table and the build history (`?builds=failed`; `/kg?builds=` redirects there). A cluster's page: subclusters, members with a filter and neighbouring clusters. The review page: items by rule, then by cluster, Dismiss for a writer. The node, cluster and review pages carry the decision panels (deprecate, merge, link, accept, reject, undo) for a writer (`docs/kg.md`, Clusters, Review, Decisions) | `GET /v1/kg/{project}/clusters`, `.../cluster`, `.../whole`, `.../entity-graph`, `.../entity-graph/around`, `.../entity`, `.../relation`, `GET`/`POST .../entities/setup`, `.../review`, `POST .../review/{fingerprint}/dismiss`, `GET`/`POST .../decisions`, `POST .../decisions/{number}/{step}` |
| Org, `/org` | the org chart: units, seats, ceilings and effective levels, each person's runs at work, and for an admin the people still Unplaced; admins and leads change it there (`docs/org-chart.md`) | `GET /v1/org`, `GET /v1/org/runs` and the writes under `/v1/org` |
| Administration, `/admin` | what needs a hub admin, each row opening its list filtered; the rows of every table on `/admin/diagnostics` | `GET /v1/admin/overview`, `GET /v1/admin/stats` |
| Plugins, `/admin/plugins` and `/admin/plugins/{name}`; a project's plugins, `/p/{project}/plugins` and `.../plugins/{name}`; a plugin's page, `/p/{project}/x/{plugin}/{page}` | for a hub admin, the store (versions, an upgrade waiting, Install, Upgrade, Remove), the trusted publishers, a plugin's backend and the hub's layer of its config; for a project's members, its plugins, enabled through a consent that lists what each asks for, and the form of the project's layer drawn from the plugin's config schema (a secret never shown again); the pages enabled plugins add to the project's menu, an isolated plugin's framed in a sandbox, a core plugin's native (`docs/plugins.md`, section Pages) | `GET /v1/plugins`, `GET /v1/plugin-publishers`, `GET /v1/projects/{project}/plugins`, `.../config`, `.../config/effective`, `GET` and `PUT /v1/projects/{project}/plugin-menu` |

Cmd K or Ctrl K, or the top bar's search field, opens a command palette: runs, plans, workers and pages to jump to,
and the actions the visitor's grants allow (Run plan, New plan, Revise with agent, Dispatch a step, Rerun, Register
worker), never one that deletes, cancels, drains or revokes. `?` opens the list of keyboard shortcuts: G then H, I, P, R or W goes to Today,
Inbox, Plans, Runs or Workers, D opens Dispatch for a writer, / focuses the page's search. A switch in that dialog turns
the single keys off on the browser. Every page takes the full width beside the sidebar, less a 24 px gutter (16 px
under 768 px). Under 768 px tables become lists whose rows open their page, filters move into
a sheet, controls are 44 px, and an Inbox decision is a screen of its own with its answer in a bar at the foot. The
server renders the phone layout from the user agent and `Sec-CH-UA-Mobile`, so nothing swaps once the scripts run.

## The API

Every route lives under `/v1` and answers JSON. Errors have one shape, `{error, message, request_id}`, whatever went
wrong: a 404, a validation failure or an unhandled exception never answers with HTML or a traceback, and the
`request_id` is the one in the api's log line for that request.

A request carries one of five credentials:

- a machine token (`evh_...`) as `Authorization: Bearer`, which `evo-agents hub login` stores on a machine;
- a web session (`evs_...`) in the `evo_hub_session` cookie. A write made with the cookie (POST, PUT, PATCH,
  DELETE) also needs the `X-Evo-CSRF` header, whose value `GET /v1/auth/web/csrf` hands out;
- a worker token (`evw_...`) as `Authorization: Bearer`, which a worker gets once when it joins or registers. It
  works only on `/v1/worker/*`, where machine tokens and web sessions get 403, and gets 403 everywhere else under
  `/v1` (`docs/workers.md`); outside `/v1` it opens `/mcp` for the agent of a run its worker holds (below). Revoking
  it (`DELETE /v1/tokens/{id}`, or `DELETE /v1/admin/tokens/{id}`) revokes its worker too and releases the runs the
  worker holds.
- an ingest key of a project's signals (`evi_...`) as `Authorization: Bearer`, which an admin of the project makes for a
  service (`docs/signals.md`). It writes that project's signals through `POST /v1/signals/{project}` and gets 403
  everywhere else, the routes that read signals included; a revoked one gets 401 at its next batch.
- an app session (`eva_...`) as `Authorization: Bearer`, which a first-party app the hub admin registered gets for
  one of its signed-in people from `POST /v1/auth/app-session` ([below](#signing-in-from-a-first-party-app)). It is a
  web session of that member sent without the cookie, so it needs no `X-Evo-CSRF` header; as the cookie it gets 401,
  and a web session (`evs_...`) as `Authorization: Bearer` gets 401 too.

Only the health checks, the OpenAPI document, the first steps of sign-in (`/v1/auth/config`, `/v1/auth/github`,
`/v1/auth/web/login`, `/v1/auth/web/callback`, `/v1/auth/app-session`, whose app's signature is the credential), a worker's join with a pairing code (`/v1/worker/join`), Telegram's
webhook (its secret header is the credential), what a browser needs to subscribe to push (`GET /v1/push/config`),
the hub's branding, which the sign-in page shows (`GET /v1/branding`, `/v1/branding/logo`, `/v1/branding/favicon`),
the files of a plugin's page under `/v1/plugin-ui/`, whose ticket
in the path is the credential, and the webhooks of core plugins under `/v1/hooks/<plugin>/`, which check a secret of
their plugin's (`docs/plugins.md`, The core plugin API), and the signed inbound webhooks of cron jobs under
`/v1/hooks/cron/` (Cron jobs, Inbound webhook), answer without one. A route added later needs a credential unless it is added to
`PUBLIC_PATHS` or `PUBLIC_PREFIXES` in `evo_agents/hub/server/security.py`. Postgres keeps only the SHA-256 of a token. A token nobody uses for 90 days
expires, and each use moves the expiry forward. The join is public, so it is limited: 10 refused pairing codes from one
client address within 10 minutes, and that address gets 429 with `Retry-After` (see `EVO_HUB_FORWARDED_ALLOW_IPS`
below for the address behind a proxy).

The credential check reads HTTP requests only. A websocket under `/v1` is closed during its handshake, which the
client sees as a 403, unless its route checks a credential of its own and is listed in `SELF_CHECKED_WEBSOCKETS` of
the same file. The two ends of a run's web terminal are the only ones: the browser's checks the session cookie, the
Origin and a CSRF value, and the worker's its `evw_` token (`docs/workers.md`).

| Area | Routes |
| --- | --- |
| health | `GET /v1/health`, `GET /v1/health/live`, `GET /v1/health/ready` |
| sign-in | `/v1/auth/config`, `/v1/auth/github`, `/v1/auth/whoami`, `/v1/auth/logout`, `/v1/auth/web/{login,callback,csrf,logout}` |
| tokens | `GET /v1/tokens`, `DELETE /v1/tokens/{id}` |
| emails | `GET` and `POST /v1/emails` (`?user=LOGIN` for another member, a hub admin only), `DELETE /v1/emails/{id}` |
| admin | `/v1/admin/overview`, `/v1/admin/users`, `/v1/admin/stats`, `/v1/admin/projects/{project}/grants/{login}`, `/v1/admin/audit`, `/v1/admin/tokens`, `GET /v1/admin/logs`, `/v1/admin/kg/prune`, `/v1/admin/kg/scrub`, `/v1/admin/kg/scrub/purge` |
| invite links | `POST` and `GET /v1/admin/invites`, `POST /v1/admin/invites/{id}/revoke`, for hub admins; `POST /v1/invites/accept`, for any member signed in; `POST /v1/invites/preview`, public, for the link's page (section Signing in, Invite links) |
| org chart | `GET /v1/org`, `GET /v1/org/runs`, `POST /v1/org/units`, `PATCH /v1/org/units/{slug}`, `POST .../units/{slug}/archive`, `POST /v1/org/seats`, `PATCH /v1/org/seats/{seat_id}`, `POST .../seats/{seat_id}/end`, `PUT /v1/org/ceilings`: the units, seats and autonomy ceilings of the hub's people and agents (`docs/org-chart.md`) |
| autonomy levels | `GET /v1/autonomy`, `PUT /v1/autonomy/prefs`: the effective autonomy of a person or an agent on a repo, and a person's own preference (`docs/autonomy.md`); `GET`/`PUT /v1/autonomy/run-reach`: what a person's runs that run as them reach (`docs/credentials.md`) |
| projects | `GET /v1/projects` (`?archived=true` for the archived ones too), `GET` and `PUT /v1/projects/{project}`, `POST .../archive` and `.../unarchive` |
| plans | `/v1/projects/{project}/plans`, `.../plans/{plan_id}` (`GET`, `PUT`, `PATCH`), `.../revisions`, `.../diff`, `.../handoff`, `.../complete` |
| memories | `/v1/memories` (`GET`, `PUT`; `?agent=` for an agent's), `/v1/memories/search`, `/v1/memories/{id}`, `.../revisions`, `PUT .../audience`, `POST .../restore` |
| skills | `GET /v1/skills`, `/v1/skills/global/{name}` and `/v1/skills/projects/{project}/{name}`, each with `/versions` and `/bundle`; `PUT /v1/skills/global/{name}/audience`, for hub admins |
| blobs | `POST /v1/blobs/uploads`, `POST /v1/blobs/commit` |
| plugins | `GET /v1/plugins`, `GET /v1/plugins/{name}`, `POST /v1/plugins/{name}/{versions,install,upgrade,remove}`, `GET` and `POST /v1/plugins/{name}/config`, `.../config/versions`, `.../config/rollback`, for hub admins only; `GET /v1/projects/{project}/plugins`, `.../plugins/{name}`, `POST .../plugins/{name}/{enable,disable}`, `GET` and `POST .../plugins/{name}/config`, `.../config/versions`, `.../config/rollback`, `.../config/effective`, `GET /v1/projects/{project}/runs/{id}/plugins`; `GET /v1/plugin-publishers` for hub admins; `GET /v1/plugin-ui/<plugin>/<project>/<ticket>/<file>`, public, the files of a plugin's page under its ticket (section Plugins) |
| knowledge graphs | `/v1/kg/{project}/config`, `.../runs`, `.../blobs/check`, `.../builds`, `.../tools/{tool}`, `POST .../grep-links` (the note after a grep, `docs/kg.md`, After grep), `DELETE .../sources/{source}`, and the web's `.../graph`, `.../shape`, `.../nodes`, `.../node`, `.../neighbourhood`, `.../entity-graph`, `.../entity-graph/around`, `.../entity`, `.../relation`, `.../clusters`, `.../cluster`, `.../whole`, `.../review`, `POST .../review/{fingerprint}/dismiss`, `.../decisions` (`GET`, `POST`), `POST .../decisions/{number}/{accept,reject,undo}`; the worker on duty's are under worker protocol |
| workers | `POST /v1/workers/pairings`, `GET /v1/workers/pairings/{id}`, `POST /v1/worker/join`, `GET` and `POST /v1/workers`, `GET` and `PATCH /v1/workers/{id}`, `POST /v1/workers/{id}/{drain,undrain,dispatch-from,revoke}`; worker pools: `GET` and `POST /v1/worker-pools`, `GET` and `PATCH /v1/worker-pools/{name}`, `GET` and `POST .../{name}/tokens`, `POST .../{name}/tokens/{id}/revoke`; for a pool node's token, `GET /v1/worker/skills` and `GET /v1/worker/skills/global/{name}/bundle` (`docs/workers.md`, Pools) |
| secrets | `GET /v1/secrets`, `PUT`, `PATCH` and `DELETE /v1/secrets/{name}`, the caller's own only (`docs/credentials.md`) |
| accounts | `GET /v1/accounts`, `GET` and `PATCH /v1/accounts/{name}`, `GET /v1/account-policies`, `GET`, `PUT` and `DELETE /v1/account-policies/{project}`, the caller's own only, never a value (`docs/credentials.md`, section "Accounts") |
| account pools | `GET` and `POST /v1/projects/{project}/account-pools`, `GET` and `DELETE .../account-pools/{pool}`, `PUT .../account-pools/{pool}/accounts`, `DELETE .../accounts/{secret_id}` and `PUT /v1/projects/{project}/agents/{handle}/account-pool`; admin of the project or hub (`docs/credentials.md`, section "Account pools") |
| runs | `/v1/projects/{project}/plans/{plan_id}/ready-steps`, `GET` and `POST /v1/projects/{project}/runs`, `GET .../runs/stats`, `POST /v1/projects/{project}/plan-runs`, `POST /v1/projects/{project}/plans/{plan_id}/system-dispatch`, `GET` and `PUT /v1/projects/{project}/plan-run-choice`, `POST /v1/projects/{project}/author-runs`, `.../runs/{id}`, `.../events`, `.../stream`, `.../diff`, `.../messages`, `.../chat`, `.../credentials`, `.../accounts`, `.../tool-stats`, `.../outputs` (with `/{oid}`, `/{oid}/content`, `/{oid}/link`), `.../{cancel,approve,rerun,takeover,handback,finish}`, `GET /v1/projects/{project}/tool-stats` and `GET`, `PUT /v1/projects/{project}/output-settings` |
| session digests | `GET /v1/projects/{project}/digests`, `GET` and `PUT /v1/projects/{project}/digests/{session_id}` |
| session transcripts | `GET` and `DELETE /v1/projects/{project}/transcripts`, `POST .../transcripts/parts`, `POST .../transcripts/held`, `GET .../transcripts/usage`, `GET` and `DELETE .../transcripts/{session_id}`, `GET .../transcripts/{session_id}/lines` (Session transcripts, The project's history, below) |
| curator | `GET /v1/projects/{project}/curator`, `.../curator/charter` (`GET`, `PUT`), `.../charter/revisions`, `POST .../curator/{pause,resume}`, `GET .../curator/nights`, `.../curator/figures`, `.../curator/findings`, `.../findings/{id}`, `.../curator/proposals`, `.../proposals/{id}`, `.../proposals/{id}/ledger`, `POST .../proposals/{id}/answer`, `POST .../proposals/{id}/plan`, `GET .../curator/changes`, `.../changes/{id}/replay`, `GET .../curator/replay/tasks`, `GET .../curator/history`, `.../curator/history/clusters`, `.../curator/history/sessions`, `.../curator/history/search`, `GET .../curator/earlier`, `.../curator/playbook`, `GET .../curator/protection`, `POST .../curator/protection/{repo}/check`, `GET .../curator/kg-health` (`docs/curator.md`) |
| releases | `GET /v1/projects/{project}/releases`, `GET .../releases/cycles`, `PUT .../releases/schedule`, `POST .../releases/{pause,resume,run}` (`docs/releases.md`) |
| autonomy policy | `GET` and `PUT /v1/projects/{project}/policy`, `GET .../policy/revisions`, `.../policy/revisions/{revision}`, `.../policy/compare?from=N&to=M`: reading needs a grant on the project, writing the admin role (`docs/merge-queue.md`) |
| problems | `GET /v1/projects/{project}/problems` (`?status=`), `GET .../problems/{ref}` (`?revision=`), `.../problems/{ref}/revisions`, `PUT .../problems/{ref}`, `POST .../problems/{ref}/close`: reading needs a grant on the project, writing the writer role (section Problems, `docs/problems.md`) |
| rules | `GET /v1/rules` (`?project=`, `?scope=`, `?status=`, `?sink=`), `POST /v1/rules`, `GET` and `PUT /v1/rules/{ref}`, `POST /v1/rules/{ref}/accept`, `POST /v1/rules/{ref}/retire`: a personal rule is its owner's alone; a project's rules are read with a grant on the project and written with the writer role (section Rules) |
| goals | `GET /v1/projects/{project}/goals` (`?status=`), `GET .../goals/{ref}` (`?revision=`), `.../goals/{ref}/revisions`, `PUT .../goals/{ref}`, `POST .../goals/{ref}/close`: reading needs a grant on the project, writing the admin role (section Goals) |
| loop | `GET /v1/projects/{project}/loop`, `GET .../loop/items` (`?state=`, `?kind=`, `?goal=`, `?problem=`, `?open=`, `?limit=`), `GET .../loop/items/{id}`, `GET .../loop/goals`: reading needs a grant on the project; `POST .../loop/resume` the admin role (section Goals, `docs/loop.md`) |
| decision board | `GET /v1/projects/{project}/decision-board`: what waits for a person, the three gates first; reading needs a grant on the project (section Goals, The decision board) |
| merge queue | `GET /v1/projects/{project}/merge-queue`, `.../merge-queue/figures`; `POST .../merge-queue/samples/{id}`, `.../merge-queue/{id}/release`, `.../merge-queue/{id}/revert`, `.../merge-queue/{id}/pass`, `.../merge-queue/repos/{repo}/resume` for an admin of the project; the judge run's `GET /v1/worker/runs/{id}/merge-judge` and `POST .../merge-verdict` (`docs/merge-queue.md`) |
| signals | `POST /v1/signals/{project}` (an ingest key's or a writer's batch), `GET /v1/projects/{project}/signals`, `GET` and `POST .../signal-keys`, `POST .../signal-keys/{name}/archive`, `GET` and `POST .../signal-ingest-keys`, `POST .../signal-ingest-keys/{id}/revoke` (`docs/signals.md`); `GET .../context-answers`, the confirmed answers loaded by week |
| decisions | `GET /v1/projects/{project}/decisions`, `.../decisions/{id}`, `POST .../decisions/{id}/answer` |
| notifications | `GET /v1/me/notifications`, `GET /v1/me/notifications/count`, `POST /v1/me/notifications/read`, `GET` and `PUT /v1/me/notification-settings` (the notices you turned off, the tier of each kind, quiet hours, time zone, the time of the summary push, Hide details) |
| push | `GET /v1/push/config`, public: the VAPID key a browser subscribes with and which senders are on; `GET` and `POST /v1/me/push/devices`, `DELETE /v1/me/push/devices/{id}`, `POST /v1/me/push/devices/{id}/test`: your push devices, a browser's Web Push subscription, an APNs or an FCM token (`docs/notifications.md`, Push to devices) |
| chats | `GET` and `POST /v1/chats`, `GET /v1/chats/people`, `PUT /v1/chats/direct/{handle}`, `GET /v1/me/chat-agents`, `GET /v1/chats/{id}`, `PUT` and `DELETE .../people/{login}` and `.../agents/{handle}`, `PUT`, `DELETE` and `GET .../image`, `PUT` and `DELETE .../label`, `GET` and `POST .../messages`, `POST` and `DELETE .../messages/{message}/reactions`, `POST .../read`, `GET .../events`, `GET .../stream` (`docs/hub.md`, "Group chats") |
| telegram | `GET` and `DELETE /v1/me/telegram`, `POST /v1/me/telegram/link` (a web session only), `POST /v1/telegram/webhook` (Telegram's, with its secret header), `GET /v1/admin/telegram`, `POST /v1/admin/telegram/webhook`, `DELETE /v1/admin/users/{login}/telegram` (the core plugin telegram, `docs/notifications.md`) |
| plugins' routes | `/v1/x/{plugin}/{project}/...`: the routes a plugin contributes, in a project that enabled it, else 404 (`docs/plugins.md`, section Extension points) |
| builder | `GET /v1/x/builder/{project}/proposals`, `.../proposals/waiting`, `.../proposals/{id}`, `POST .../proposals/{id}/answer` and `.../rollback`: the proposals of @builder, which an admin decides, or a writer for a problem or an opportunity (`docs/plugins.md`, section Builder) |
| srs | `/v1/x/srs/{project}/documents` (`?all=true` for the archived ones too), `.../documents/{slug}` with `/versions`, `/versions/{number}`, `/items/{ref}`, `/diff`, `/export`, `/comments`; `POST .../import`, `POST .../documents/{slug}/versions`, `.../versions/{number}/submit`, `/reviews`, `/items/{ref}/reviews` (one use case) and `/withdraw`, `POST .../documents/{slug}/retire`, `/archive` and `/unarchive`, `.../comments/{id}/resolve`: a project's BA documents (`docs/srs-plugin.md`) |
| tasks | `/v1/x/tasks/{project}/settings`, `GET` and `POST .../tasks`, `GET` and `PATCH .../tasks/{ref}`, `POST .../tasks/{ref}/comments`, `GET` and `POST .../sprints`, `PATCH .../sprints/{name}`, `GET .../people`, `POST .../import`: a project's tasks (`docs/tasks-plugin.md`) |
| pm | `GET /v1/x/pm/{project}/daily?date=`: the daily report of a project (`docs/pm-plugin.md` of evo-agents-core-plugins) |
| okr | `GET /v1/x/okr/{project}/tree`, `GET` and `PATCH .../items/{item}`, `POST .../items`, `POST .../items/{item}/links`, `DELETE .../items/{item}/links/{id}`, `POST .../import`: a project's business lines, objectives, key results and deliverables, linked to its tasks, use cases, plans and goals, with their roll-up (`docs/okr-plugin.md` of evo-agents-core-plugins) |
| canvas | `GET` and `POST /v1/x/canvas/{project}/canvases`, `GET .../canvases/{slug}` with `/export`, `/proposals`, `/claims/{ref}`, `/claims/{ref}/diff`, `/claims/{ref}/judgings`; `POST .../canvases/{slug}/edit`, `/undo`, `/brainstorm`, `/archive`, `/unarchive`, `.../claims/{ref}/evidence`, `.../evidence/{id}/withdraw` and `/confirm`, `.../proposals/{id}/accept` and `/reject`, `POST .../canvases/import`; `GET` and `POST .../canvases/{slug}/baselines`, `GET .../baselines/{number}`, `POST .../baselines/{number}/items/{ref}/decide`: a project's Lean Canvases (`docs/canvas-plugin.md`) |
| branding | `GET /v1/branding`, `/v1/branding/logo`, `/v1/branding/favicon`, public; `GET` and `POST /v1/admin/branding`, `.../versions`, `.../rollback`, `PUT /v1/admin/branding/{logo,favicon}`, for hub admins (section Branding and features) |
| features | `GET /v1/features`; `GET` and `POST /v1/admin/features` and `/v1/admin/projects/{project}/features`, each with `/versions` and `/rollback`, for hub admins (section Branding and features) |
| overview | `GET /v1/me/overview`: counts, active, recent runs and open decisions over the projects you hold a grant on, and where each project's Curator stands, for the web's Home; `waiting_on_you` counts the decisions asked of you, and each decision names whom it is asked of (`asked_of`) |
| today | `GET /v1/me/today`: what waits for you and what changed since you last looked, worked out at each call over the projects you hold a grant on, with the checks of the overview; `POST /v1/me/today/seen` moves your seen mark forward (`docs/notifications.md`, Today and its summary push) |
| worker protocol | `/v1/worker/{claim,heartbeat}`, `/v1/worker/runs/{id}/{state,events,inbox,uploads,blobs,plan,chat,decisions,notices,credentials,rate-limit,findings,proposals,playbook,judge,verdict,replay}`, `/v1/worker/runs/{id}/history/{next,report}` (`plan` is `GET`, and `PUT` for an author run), `/v1/worker/runs/{id}/steps/{key}`, and the graph pushes of the worker on duty, `/v1/worker/kg/{project}/runs` (`GET`, `POST`), `.../runs/{run_id}/log`, `.../runs/{run_id}/commit`, `.../sources/{source}/state`, `.../blobs/{check,uploads,commit}` (section Memories, skills and knowledge graphs) |

`/mcp` speaks MCP's Streamable HTTP transport, statelessly: each POST carries one JSON-RPC message and gets one JSON
answer. It takes a machine token, an OAuth access token of a Claude app's connector, or the worker token of the agent
of a run (below), never a web session, and the `Host` header must be the host of `EVO_HUB_PUBLIC_URL` or a loopback
name. Runtimes reach it through `evo-agents hub mcp`, a stdio proxy that adds the token, the session's project
(`X-Evo-Project`) and its sink (`X-Evo-Sink`, `claude-code@anthropic` by default). An OAuth session's sink is the one
its grant names (`claude-ai@anthropic` for claude.ai) and `X-Evo-Sink` does not change it; a project whose
`knowledge.yaml` does not declare that sink refuses its calls, and declaring it then running
`evo-agents hub project register` in the project's harness lets them through. A bearer request whose `Origin` is a
trusted OAuth client host (`oauth_clients`, claude.ai by default) passes the origin check; other foreign origins get
403, and an expired OAuth token gets 401 with `error="invalid_token"` so the client refreshes it. A session with no
project, an OAuth one or a machine token without `X-Evo-Project`, serves every project the member can read: each
`kg_*` tool and each plugin tool takes a `project` parameter (one `hub_projects` lists; `kg_more` needs none, its
handle names the result), `tools/list` holds the plugin tools of all those projects, each name once with the schema of the first
project that has it, a call runs the plugin of the project it names, and the instructions tell the model to pick a
project with `hub_projects`. An OAuth session also gets the hub's skills over the MCP Skills extension (section
Connecting from claude.ai); other tokens do not. A session with `X-Evo-Project` sees the same names and schemas as before. Its 48 tools are the seven `kg_*` tools of `evo-agents kg serve`
plus `memory_search`, `memory_get`, `memory_write`, `plan_list`, `plan_show`, `plan_handoff`, `plan_step`,
`problem_list`, `problem_show` and `problem_evidence` (the project's problems and their evidence), `rule_list`, `rule_show` and `rule_propose` (the rules the caller sees, and a rule proposed from a correction, section Rules), `opportunity_list`, `opportunity_show` and `opportunity_evidence` (its opportunities and their evidence, `docs/opportunities.md`), `intake_list` and `intake_show` (its intakes, `docs/problems.md`), `ask_member` (a question of a local session,
`docs/notifications.md`), `skill_list`, `hub_projects`, `run_tool_stats`,
what the Curator's review run reads: `curator_figures`, `digest_list`, `digest_show`, `run_events`, `decision_list`,
`curator_replay` (the replays of the Curator's changes, `docs/curator.md`, Replays), `curator_probe_report` (the
weekly report of the project's probes, `docs/curator.md`, Probes), and the project's whole history (The project's
history, below): `history_sessions`, `history_search`, `transcript_lines`, `history_clusters`,
`curator_findings` and `curator_playbook`, and `chat_message` and `chat_thread`, which read messages of a group chat
whole (Group chats, In the knowledge graph); they follow the same rules as the REST routes. `tools/list` shows the
agent of a run only the tools it may call: a judge run the `kg_*` tools and `hub_projects`, a replay run and a history
run none, any other run all but `ask_member`, which only a local session can call. In a Claude Code session that has the evo-kg
plugin as well (its `enabledPlugins` and the installed plugins of Claude Code's configuration say so; the plugin directory is `CLAUDE_CODE_PLUGIN_CACHE_DIR` when it is set to an absolute path, used as is, else `plugins` under the configuration directory, and a relative value, whose meaning for Claude Code is not verified, counts as no evo-kg; a value whose `~user` home cannot be found counts as no evo-kg, as in Claude Code), the proxy drops
the `kg_*` tools from the list and the graph's paragraph from the instructions, those of `initialize` and those of
`server/discover`, where a client of MCP 2026-07-28 such as Claude Code 2.1.296 reads them, so the session sees each
`kg_*` tool and that paragraph once, from evo-kg; without evo-kg it serves them from the hub's graph. While the hub
does not answer, the proxy answers `initialize`, `server/discover`, `tools/list` and every tool call itself, the same
way. Either way the proxy joins the labels of every
`kg_*` result the hub answers into the session label of `~/.evo/kg/sessions/`, as evo-kg's PostToolUse hook does, a
call to a tool the list hid included; when that fails, the answer still goes back and stderr gets one line naming the
exception's type. A label record that exists but cannot be read is left as it is, never started again from one result.
A `memory_write` goes to the hub with the session label's audience added to the one it names; when the label cannot be
read, the proxy answers with an error and the hub gets nothing. The proxy reads the credentials again for every
message, retries only a refused connection (a request that may have been sent is never sent twice), and never prints
the token or what a message holds.

The agent of a run on a worker reaches `/mcp` with its worker's token. Inside a run (`EVO_RUN_ID`, which the daemon
sets, and a token in the worker's state, `$EVO_WORKER_HOME` or `~/.evo/worker`) `evo-agents hub mcp` sends that
token with `X-Evo-Run: <run id>` instead of the machine token of `~/.evo/hub/token`, and no `X-Evo-Project`; a
worker machine needs no machine token at all. The hub opens the session only while the worker holds the run (leased,
running, interactive, verifying or waiting) and the run's owner still holds a grant on its project; any other run,
another worker's, one that ended or one in review, gets 403, and so does a worker token without `X-Evo-Run`. A
machine token with `X-Evo-Run` gets 400. The agent then acts as the run's owner, the member who dispatched it (on a
shared worker another member than the worker's owner, `docs/workers.md`, Shared workers), scoped to the run:

- the session's project is the run's, and an `X-Evo-Project` naming another one gets 403;
- every tool reaches the run's project alone: any other project answers as one that does not exist, `hub_projects`
  lists that one, and `skill_list` the global skills its owner sees (Memories, skills and knowledge graphs, Skills) and
  that project's;
- the owner's role there counts as writer at most, and the level as the owner's grant allows, through the session's
  sink as for anyone;
- the agent is never a hub admin, whoever owns the run, and it neither reads nor writes its owner's personal
  memories;
- every write is audited with the worker's token, and the log line of each tool call names the run.

Once the run leaves those states, its id opens nothing, and revoking the worker ends its token.

### Paging a list

Five lists answer a bare JSON array and page only when asked: `GET /v1/projects`, `/v1/projects/{project}/plans`,
`/v1/skills`, `/v1/workers` and `/v1/admin/users`. They take `limit` (1 to 1,000) and `offset` (0 to 1,000,000),
each optional. Without either the answer is the whole list, as before, so the command line, `hub plan export` and the
web read what they always read. With them it is that slice of the list in the list's own order, and the body stays an
array. Either way the `X-Total-Count` header holds the length of the whole list, so a client asks again with
`offset` moved on until `offset` plus what it got reaches that count; an `offset` past the end answers `[]` with the
count. A value out of range is a 422.

The count is of what the caller may see. The label rule filters plans after the database query, so a page of plans
is cut from the plans it lets through, and a member whose grant stops at `public` counts only those. The lists that
carry their own `total` in the body (runs, decisions, notifications, Curator proposals and findings, digests) page as
they did.

### OpenAPI

The api serves its OpenAPI document at `/v1/openapi.json`. `evo-agents hub openapi -o openapi.json` writes the same
document without a database or any `EVO_HUB_*` variable, so the output depends only on the checkout. The web's
typed client comes from it (`pnpm gen:api` in `web/`), and CI fails when the committed `schema.d.ts` differs from
what that script generates.

### The command line contract

`evo-agents hub contract print` prints `{"version": 1, "commands": {...}, "openapi": {...}}`: every `evo-agents hub`
command, and the four commands the agent of a plan run uses (`evo-agents worker step`, `ask`, `notify` and `plan`,
keyed `worker step` and so on), with its arguments, options and the keys its `--json` output holds, plus the OpenAPI
document. This is the owner's side of the seam `hub-cli-v1`: a consumer, such as evo-cli running `evo-agents hub
plan ...` or a skill of agent-skills that tells an agent to run `evo-agents worker step`, checks the argv it builds
and the keys it reads against this document. `tests/hub/golden/cli-contract.json` holds the expected copy, so any
change to a command, an option, a `--json` key or the API shows up as a diff in review.

`evo-agents hub contract check README.md docs/hub.md` reads every `evo-agents hub ...` command, and every one of the
four `evo-agents worker` commands above, in the code spans and fenced code blocks of markdown files and reports a
subcommand or option that does not exist, an option without its value, or a value outside an option's choices. The
other `evo-agents worker` commands are not in the contract and are not read. It needs only the core package;
`--contract FILE` checks against a saved `contract print` output instead.

### Exit status

Every `evo-agents` command that talks to the hub ends with one of these statuses, so a script, evo-cli or the
Curator's figures can tell a wrong call from a hub that was down (`evo_agents/hub/client.py`, `exit_status`):

| Status | When |
| --- | --- |
| 0 | the command did what it says |
| 1 | any other failure: the hub refused the request (4xx other than 429), not signed in, a file that cannot be read |
| 2 | the command line is wrong: argparse's own status, with `invalid choice` or `unrecognized arguments` in its message, and the option combinations a command refuses |
| 69 | the hub or the network could not be reached: refused, reset, no answer in time (`EX_UNAVAILABLE`) |
| 75 | the hub answered 5xx or 429: try again later (`EX_TEMPFAIL`) |

evo-cli reads status 2 with `invalid choice` or `unrecognized arguments` as an evo-agents too old for the command it
ran, and asks for an upgrade; that meaning stays. The worker's daemon keeps its own statuses (`docs/workers.md`): 3,
or `EVO_WORKER_REVOKED_EXIT`, once its token is revoked, and 1 when the hub answers 426. `evo-agents worker doctor`
exits 2 when a finding is high, and a command that needs the worker extra and lacks it exits 2 too. The commands of
`evo-agents kg` that work on this machine alone keep 1 and 2 as they are.

## Signing in

Sign-in goes through a GitHub OAuth App that belongs to the deployment. In the App's settings, turn on the device
flow (the CLI uses it) and set the callback URL to `EVO_HUB_PUBLIC_URL` followed by `/v1/auth/web/callback` (the
browser uses it). The hub asks GitHub for nothing beyond the login (scope `read:user`) and never keeps a GitHub
token: it asks GitHub whose token it is, issues its own token, and drops GitHub's.

From a machine:

```sh
evo-agents hub login --url https://hub.example.org   # GitHub device flow; prints a code to enter on github.com
evo-agents hub whoami                                 # login, admin or not, grants
evo-agents hub token list --all                       # this login's tokens, revoked and expired ones too
evo-agents hub token revoke 42
evo-agents hub logout                                 # revokes this machine's token and deletes it here
```

The token and the hub URL stay in `~/.evo/hub` (mode 0700, files 0600). A hub URL must be https, or http to a
loopback address. No command prints a token.

The hub names a member by an email too, such as the author of a commit, from the addresses the member lists. An
address belongs to one member on the hub, whatever its case: adding one another member holds is refused (409), adding
one you hold already does nothing. A hub admin lists, adds and removes the emails of anyone with `--user LOGIN`; anyone
else gets 403. GitHub's noreply address of a login, `ID+LOGIN@users.noreply.github.com` or
`LOGIN@users.noreply.github.com`, names that login without a row, so the hub refuses one that names another login. The
hub does not check that you read an address, since sign-in asks GitHub for `read:user` alone: it takes 20 addresses a
member at most, and an admin removes one listed by the wrong member.

```sh
evo-agents hub email list                              # your emails; --json prints the hub's rows
evo-agents hub email add octo@northwind.example
evo-agents hub email remove octo@northwind.example
evo-agents hub email add ops@lumen.example --user lumen-dev   # a hub admin, for another member
```

An address travels in the body of a request, never in its path, so no access line holds it, and the audit rows of
`user_email.add` and `user_email.remove` name the row and the member, never the address.

One machine can be signed in to several hubs, one login directory per hub. `hub login --url` writes the login of a
hub into the directory that already holds that hub's login, else into `~/.evo/hub` when it holds none, else into a new
`~/.evo/hub-HOST`, so signing in to a second hub keeps the first login:

```sh
evo-agents hub login --url https://hub.lumen.example         # ~/.evo/hub
evo-agents hub login --url https://agents.northwind.example  # ~/.evo/hub-agents.northwind.example; ~/.evo/hub stays
```

A harness whose project lives on a hub names it in its harness.yaml, and every command, hook and the MCP proxy run
inside that harness then sign in with the login of exactly that URL and keep their state files (`hook-state.json`,
`memory-state.json`, `digest-state.json`, `local/`, `backups/`) in its directory, with no `EVO_HUB_HOME` and no wrapper:

```yaml
hub:
  project: northwind
  url: https://agents.northwind.example
```

The harness is the one at or above `CLAUDE_PROJECT_DIR`, the session's directory a hook is handed, or the current
directory. The URL must be https (or http to a loopback address), as `hub login` checks it, and matches a login only
when the two are the same string once a trailing slash is dropped: another port, path or host has no login, so a token
never goes to a URL other than the one it was issued for. With no login for it, a command fails with `not signed in to
a hub: this harness's hub.url is https://agents.northwind.example and this machine has no login for it: run
`evo-agents hub login --url https://agents.northwind.example``; a bare `evo-agents hub login` inside that harness
signs in to its `hub.url`. A harness without `hub.url` signs in with `~/.evo/hub` as before. `hub whoami` ends with a
line `login from ...` that says which login it used: the pair below, `EVO_HUB_HOME`, the `hub.url` of a harness.yaml, or
`~/.evo/hub`.

`EVO_HUB_HOME` still names a login directory outright, and comes before `hub.url`: every command, hook and the MCP
proxy then read the token, the hub URL and their state files from there, and `hub login` writes there whatever the
URL. A harness can set it in the `env` of its `.claude/settings.json`:

```json
{ "env": { "EVO_HUB_HOME": "~/.evo/hub-lumen" } }
```

A leading `~/` is expanded, since Claude Code passes the value as written; a blank value counts as unset, and a
relative path is refused, because hooks start in whatever directory the session is in. The worker doctor still checks
`~/.evo/hub/token` only.

`EVO_HUB_TOKEN` and `EVO_HUB_URL`, both set and not blank, come before any login on disk, `EVO_HUB_HOME`'s and
`hub.url`'s included:
the worker daemon sets them for the agent of a run its owner lets run as them, so `evo-agents hub ...` in that run
acts as the owner with no login on the worker ([credentials.md](credentials.md#a-run-that-runs-as-its-owner)). One of
them alone changes nothing, and `hub logout` refuses while they are set. A run that lacks them, or an API key, asks
its owner with a credential request rather than for a login on the worker: the owner answers with `evo-agents hub
decision answer ID --secret` or `--option as_me`, and the run goes on with what it gave
([credentials.md](credentials.md#a-run-that-asks-for-a-credential)).

In the browser, the web sends you to GitHub (`/v1/auth/web/login`, with state and PKCE), and the callback sets the
session cookie (HttpOnly, Secure, SameSite=Lax), then sends you back to the page named by `?next=` on the login
route. Only a relative path of the hub is taken there (one leading `/`, not `//` or `/\`, no scheme or host,
printable ASCII, at most 2048 characters); anything else is ignored and the callback goes to `/`. Web sign-in needs four variables: the client id and secret, the
session secret, and the public URL. Until all four are set, its routes answer 503 while the CLI's device flow keeps
working with the client id alone. When the client secret is set, the hub also checks with GitHub that a CLI's token
was issued to this App, so a personal token or another App's token signs nobody in.

The logins in `EVO_HUB_ADMINS` are hub admins. The hub binds each listed login to the GitHub account that first signs
in with it (`users.admin_login`): that account stays an admin after it renames itself on GitHub, and an account that
takes the login later is not one. To move a listed login to another account, an operator clears the binding
(`users.admin_login` set to null) and the new account signs in. A hub admin can make another member a hub admin
without a change of the config, `evo-agents hub admin users --admin LOGIN`, and take it back with `--no-admin LOGIN`
(`users.admin_granted_at`, the audit row `user.admin`); neither touches a login the config lists, nor the last hub
admin. An admin registers projects and grants roles; a login
can be granted before its first sign-in, and the grant waits for it:

```sh
evo-agents hub admin grant alice demo --role writer --max-level internal
evo-agents hub admin revoke alice demo
evo-agents hub admin users
evo-agents hub admin stats      # rows in every table
evo-agents hub admin logs --service worker --since 6h --grep "run:42"   # the newest lines a service logged
evo-agents hub admin telegram-unlink alice   # unlink a member's Telegram chat
evo-agents hub admin channel-link alice telegram chat_id:=4242 user_id:=4242 --unique-on chat_id   # link a chat for them
evo-agents hub admin channel-unlink alice telegram
```

The audit trail and every user's tokens are on the web's admin pages (`/v1/admin/audit`, `/v1/admin/tokens`). The
web's Administration page reads `/v1/admin/overview`: members seen within 30 days, tokens expiring within 14 days or
unused for 90 (`/v1/admin/tokens?state=expiring` and `?state=unused` list them), each project's grants by role, the
bytes the blob store holds and the deletions still pending, graph builds that failed within 7 days, offline workers
and the audit rows of the last 24 hours. The rows of every table are on its Diagnostics page. The trail keeps
`EVO_HUB_AUDIT_DAYS` days of rows (365 by default, at least 30): the worker's daily `hub.prune_audit` deletes older ones.

### The audit trail

`evo_agents/hub/server/audit.py` writes one row per command that changes something: who did it (the user and the
token they used), the action, its target, the project it happened in and when. A row is inserted in the transaction of
the change it describes, so a change that rolls back leaves none, and rows are never updated. A target names things
(a project, a login, a host, an id); it never holds content, a secret, a token, a URL's query, a prompt or evidence.
When the caller names no project, the project comes from the target: its first name for `grant`, `project`, `plan`,
`kg` and `blob` actions, the project of `skill:project/<project>/<name>`, the project of the memory a `memory` action
names. Signing in and out, tokens, global skills, personal memories, workers, secrets and the org chart are in no
project.

A run's target is `<project>/<plan>#<step> run:<id>` (`<project>/<plan> run:<id>` for a plan run); "run target"
below means that. The actions and their targets:

- Signing in: `auth.login`, `auth.logout`, `token.revoke`; `auth_app.create`, `auth_app.revoke` for a first-party app,
  `app:<name>` (its sign-ins are `auth.login` rows of that target); `user_email.add`, `user_email.remove`,
  `email:<id> user=<login>`, never the address; `user.admin`, `user:<login> admin=on|off`; `oauth.grant`,
  `oauth.code_reuse`, `oauth.refresh_reuse`, `token:<id>` for a grant to an OAuth client (section Connecting from
  claude.ai), never a code or token.
- Projects: `grant.put`, `grant.delete`, `project.register`, `project.update`, `project.archive`, `project.unarchive`
  (the project); `project.self_managed`, `<project> self_managed=true owners=<owners>` or `self_managed=false`;
  `project.network`, `<project> network=<name> kind=<create|update|delete> targets=<n>`; `dlp.policy`, `<project>
  mode=<m> kinds=<n> keywords=<n>`; `webhook.create|update|delete`, `<project> webhook=<id>`;
  `webhook.redeliver`, `<project> webhook=<id> delivery=<id>`.
- Sandbox: `sandbox.set`, `sandbox.clear`, the project, `<project>/@<handle> v<n>`, `<project> system=<slug>`,
  `<project> docs=<slug>` or `seat:<id>`; `docs.archive`, `docs.unarchive`, `<project> docs=<slug>`.
- Invite links: `invite.create`, `invite.accept`, `invite.revoke`, `invite:<id> kind=<kind> [project=<p> role=<r>
  max_level=<l>] [for=<login>]`; a join link's rows are in its project.
- Knowledge graph: `blob.commit`, `kg.config`, `kg.ingest`, `kg.build` (the project); `kg.prune`, `<project>
  keep=<n>`; `kg.scrub`, `<project> artifacts=<n> blobs=<n>`; `kg.forget`, `<project> source=<id> runs=<n>`;
  `kg.review`, `<project> item=<fingerprint>`; `kg.decision`, `<project> decision=<n> action=<action>`;
  `kg.settings`, `<project> change=<id> kind=<set|undo>`; `kg.eval_set`, `<project> set=<name> version=<n>
  questions=<n>`; `kg.upload`, `<project> source=<id> upload=<id> bytes=<n>`; `kg.graph`, `<project> graph=<name>
  kind=<create|update|delete> sources=<n>`; `kg.branch`, `<project> branch=<name> kind=<create|apply|merge|drop>
  ops=<n>`.
- Hub admin: `logs.read`, `service=<service> since=<duration>[ grep=<JSON-quoted, masked text>]`;
  `credential.admin_list`, the filters of GET /v1/admin/credentials as `owner=<login> project=<p> kind=<k>
  state=<s>`, those given only, or `all`;
  `settings.branding`, `settings.features`, `branding v<n>`, `features v<n>` or `<project>/features v<n>`, then
  ` fields=<names>` or ` rollback-to=v<n>`; `settings.outputs`, `<project>/outputs tool_images=on|off`.
- Workers: `worker.pair`, `pairing:<id> name=<n>`; `worker.join`, `worker:<id> name=<n> pairing:<id>` or `... pool:<id>
  join_token:<id>`; `worker.register`, `worker.drain`, `worker.undrain`, `worker.revoke`; `worker.dispatch_from`,
  `... owner=<login> dispatch_from=<any|web>`; `worker.update`, `worker:<id> name=<n> owner=<login>` then each changed
  field as `<field>=<was>-><is>`; `worker.update_now`, `worker.update_now_cancel`, `worker.browser_install`,
  `worker.browser_install_cancel`, `worker:<id> name=<n> owner=<login>`; `worker.share`, `worker.unshare`, `...
  unit=<slug> by=<owner|admin>` then ` shared=false->true` or ` shared=true->false` when sharing changed.
- Worker pools, `pool:<id> name=<n>` first: `worker_pool.create`, `worker_pool.update` (changed fields as for
  `worker.update`), `worker_pool.token` (` join_token:<id> hours=<h> max_uses=<n>`), `worker_pool.token_revoke`,
  `worker_pool.delete`, `worker_pool.node_add`, `worker_pool.node_remove` (` worker:<id> name=<n>`),
  `worker_pool.kg_shared` (` owner=<login>`, ` kg_shared=off` or ` project=<name>`).
- Runs, on the run target: `run.cause`, `run.priority` (` priority=<was>-><new>`), `run.profile`
  (` profile=@<was>:v<n>->@<new>:v<n>`), `run.dispatch`, `run.dispatch_plan`, `run.dispatch_system`
  (` system:<slug> trace:<id>`), `run.dispatch_author` (`<project>/author run:<id>`), `run.dispatch_task`
  (`<project>/task run:<id> assets=<n>`), `run.step_report` (` status=<s>`), `run.cancel`, `run.approve`,
  `run.rerun`, `run.message` (names the message, not its text), `run.output_delete` (` output:<id>`), `run.takeover`,
  `run.handback`, `run.finish`, `run.open_repo` (` repo=<name>`), `run.triage_rerun`, `run.triage_invite`,
  `run.triage_plan_edit`, `run.triage_cancel`; `loop.item_state`, `<project> loop_item:<id> state=<was>-><new>`;
  `terminal.open`, `terminal.close` (` to_worker=<n> to_browser=<n>
  end=<idle|timeout|browser|worker|protocol|shutdown>`), never the bytes.
- Systems and their Orchestrator: `orchestrator.answer`, `orchestrator.reassign`, `orchestrator.ask_owner`;
  `ops.rerun`, `ops.redeliver`, `ops.answer_wait`, `ops.curator_resume`, `ops.read`, `ops.finding`, `ops.priority`,
  `ops.plan_dispatch`; `work.set`, `work.handled`; `system.create`, `system.update`, `system.delete`,
  `system.default`, `system.ops-pause`, `system.ops-resume`, `<project> system=<slug> revision=<n>`.
- Decisions and notifications: `decision.answer`, `<project>/<plan>[#<step>] decision:<id> run:<id> option=<k>`;
  `decision.remind`, `decision:<id> run:<id> backups=<n>`; `decision.forward`, `... decision:<id> run:<id>
  from=<login> to=<login> [as=<standing>]`; `decision.reverse`, `... option=<k>
  reverses=<via>:<option> sent=<inbox|resumed|follow_up> run:<id>`; `decision.rule`, `decision.rule_drop`, `<project>
  rule:<id> decision:<id> category=<c> option=<k>` or `<project> rule:<id>`; `notification.read`,
  `notification.unread`, `notifications:<id>,<id>` or `:all`; `notification.settings`, `notifications:settings
  run_outputs=off`; `push_device.add`, `push_device.remove`, `push_device:<id> kind=<kind> user=<login>
  by=<member|hub>`, never its endpoint or token.
- Secrets, by id and never by name or value: `secret.put`, `secret.delete`; `secret.bind`, `secret:<id> run:<id>
  decision:<id> by=<hub|owner>`; `secret.rebind`, `secret:<id> workers=<names>`, `pools=<names>` or `anywhere`;
  `secret.copy_out`, `secret:<id> to=<hub url> transfer=<n>`, and `secret.copy_in`, `secret:<id> from=<hub url>
  transfer=<n>`, one on each hub; `secret.scrub`, `<project> scrub=<id> sha256=<first 8 hex digits> <kind>=<rows> ...
  kg_build=<id or none>`; `share.create`, `share:<id> secret:<id> credential=<class> grantee=<kind>[:<who>]
  projects=<names> level=<level>` and each limit set, `share.terms_ack` (` warning=<the terms warning, word for
  word>`), `share.extend`, `share:<id> secret:<id> expires_at=<time|none>`, `share.revoke` (` by=<owner|admin>`).
- Accounts: `account.set`, `secret:<id> weight=<n> priority=<n> paused=<yes|no>[ renamed=yes]`;
  `account.policy-put`, `account.policy-delete`, `<project> strategy=<s> cooldown=<seconds> failover=<yes|no>
  max_failovers=<n>`; `account.failover`, `<run target> env=<variable> from=secret:<id> to=secret:<id>`;
  `provider-account.put|set|delete`, `[<project>/@<handle> ]secret:<id> provider=<catalog id> host=<host>[
  fields=<names>]`, never its key or the path of its base URL; `account-pool.create|delete|add|remove|attach|policy`,
  `<project> account-pool:<id>[ secret:<id>| agent:@<handle>| strategy=<s> ...]`; `agent-account.put|set|delete`,
  `<project>/@<handle> secret:<id>[ fields=<names>]`; `credential.lease`, `... run:<id> secrets=<names>
  github-app=<accounts> repos=<repos>`; `credential.revoke`, `... run:<id> leases=<n> secrets=<names>
  github-app=<tokens> by=<worker|run-<state>|...>`.
- Agents: `agent.create`, `agent.update`, `agent.delete`, `<project>/@<handle> v<version>[ fields=<names>][
  from=plugin:<name>@<version>]` (the text an agent type's manifest gave the profile)
  (`agent.placement` is no longer written); `agent-type.enable`, `agent-type.disable`, `<project>/plugin:<name>
  agent-type:<type>`, then ` @<handle> run-as=<login> workers=<names> daily-usd=<cap>` or ` run:<id>`.
- Cron jobs: `cron.create`, `cron.update`, `cron.delete`, `cron.pause`, `cron.resume`, `cron.run`, `cron.offer`,
  `cron.dismiss`, `<project> cron=<name> revision=<n>`; `cron.hook-on`, `cron.hook-rotate`, `cron.hook-off`,
  `cron.hook-fire` (no actor: a signed delivery fired it), `<project> cron=<name>`.
- Guard: `guard-term.add|remove`, `<project> guard-term:<id>`; `guard-target.add|remove|set`, `<project>
  guard-target:<id>[ language=<code>]`; never the term.
- Browsers: `browser_identity.create|delete|save|lease|login|disable|enable|default|needs_login`, `<project>
  browser-identity:<id>[ version=<n>][ run:<id>]`; `browser.view`, `browser.control`, the run target then `start` or
  `end=<how>`, never a key, a text, a URL or a frame.
- Group chats: `chat.create`, `chat.add`, `chat.remove`, `chat.message`, `chat:<id>` then `person:<login>`,
  `agent:@<handle>` or `message:<id>`; `chat.share`, `chat:<id> shared:<login>,<login>`; `chat.image`, `chat:<id>
  image:<first 16 of its SHA-256>|none`; `chat.label`, `chat:<id> label:<level>|default`; `chat.bridge`,
  `chat.unbridge`, `chat:<id> bridge:<id> kind:<kind>[ via=<web|cli|bot|admin>]`; `chat.bridge_set`, `...
  state=<active|paused> bot_turns=<n>`.
- Plugins: `plugin.publish|install|upgrade|remove|disable`, `plugin:<name>@<version>`; `plugin.limit`,
  `plugin:<name> <project>,<project>|every project`;
  `plugin.publisher.add|remove`, `publisher:<id> signer:<signer>`; `market.source.add|remove`,
  `market:<OWNER/REPO>`; `market.request`, `<project>/market:<source id>/<plugin>`; `plugin.project-enable`,
  `plugin.grant`, `plugin.project-disable`, `<project>/plugin:<name>@<version>[ permissions=<names>]`;
  `plugin.notify`, `task.dispatch`; `plugin.config`, `plugin:<name> config instance v<n>`, `<project>/plugin:<name>
  config project v<n>` or `<project>/@<handle>/plugin:<name> config agent v<n>`, then ` fields=<names>` or
  ` rollback-to=v<n>`.
- Selling and buying plugins, never a key or a licence token: `market.listing.add|change`, `listing:<plugin>
  usd=<price> state=<state>`; `market.bundle.upload`, `listing:<plugin>@<version>`; `market.order.create`,
  `market.order.paid`, `market.order.cancel`, `order:<n> hub:<hub id>[ plugin=<plugin> usd=<total>][
  invoice=<invoice>]`; `market.license.issue`, `license:<id> order:<n> hub:<hub id> plugin=<plugin> until=<date>`;
  `market.payout`, `payout:<YYYY-MM> publisher:<id> usd=<share>`; `market.order.place`, `market:<source
  id>/<plugin> order:<n>`; `market.license.receive`, `market.license.lapse`, `license:<id> plugin=<plugin>
  until=<date>`.
- Revisions, never a value: `policy.set`, `<project>/policy revision=<n> keys=<changed keys>`; `goal.set`,
  `problem.set`, `opportunity.set`, `<project>/<goal G-n|problem P-n|opportunity O-n> revision=<n> fields=<names>`;
  `rule.set`, `rule.accept`, `rule.retire`, `<project>/rule R-<n> ...` or `personal rule R-<n> ...`; each then
  ` proposal=<id>` for a proposal of @builder and ` copy-of=<n>` for a rollback. `problem.evidence`,
  `opportunity.evidence`, `<project>/problem P-<n> evidence=E-<n>[,...] added|confirmed[ proposal=<id>]`, never an
  excerpt; `intake.start`, `intake.put`, `<project>/intake I-<n>` then ` started sources=<n>` or ` put
  candidates=<n> promises=<n> questions=<n> proposals=<ids> tasks=<n>`.
- Org chart and autonomy, in no project: `org.unit_create|unit_edit|unit_archive`, `unit:<slug> ...
  revision=<n>`; `org.seat_add|seat_edit|seat_end`, `seat:<id> unit=<slug> login=<l> role=<role> ... revision=<n>`,
  changed fields as `<field>=<was>-><is>`; `autonomy.ceiling_set`, `ceiling unit:<slug> level=A5->A1[ K5=ask ...]
  revision=<n>`; `autonomy.pref_set`, `pref <login> level=A5->A2 ... revision=<n>`; `autonomy.stop`,
  `autonomy.stop.lift`, `stop:<id> <login:<l>|unit:<slug>|all>[ runs=<n> leases=<n>]`, never the reason. In the
  run's project: `autonomy.refused`, `autonomy.asked`, `autonomy.notified`, `run:<id> <class> <act>` then
  ` mode=<mode>` or ` decision:<id>`; `autonomy.backup`, `run:<id> <target> at=<location> made=<ISO time>`;
  `autonomy.decided`, `run:<id> principal=<login> agent=<handle> <class> mode=<mode> result=<result> <act>`.
- Run access: `run_access.grant`, `run_access.revoke`, the run target then ` by=dispatch|rerun of run:<id>|access`
  or ` by=access tokens=<n>|token`; `run_access.write`, the run target then `<method> <path> <status>`, never a query
  or a body; `run_access.reach`, `reach <login> <before>-><after>`.
- Merge queue: `merge.open`, `<project>/<repo> !<iid> source=<source>[ plan=<id>] run:<id>`; `merge.judge`, `...
  run:<id> first|second model=<model>`; `merge.merge`, `... into=<branch> sha=<head> before=<head before>`;
  `merge.triage`, `<repo> #<n> check:<id> rejudge|return chat_run:<id>`; `merge.pass`, `... gate=<n> sha=<head>
  reason=<cut reason>`; `merge.deploy`, `merge.rollback`, `merge.revert`, `merge.release`, `merge.sample` (` job=<name>
  sha=<commit>`, ` to=<commit>`, ` revert=!<iid> branch=<branch>`, ` approved`, ` revert=asked`, ` sample=<id>
  result=<ok|faulty>`); `merge.breaker`, `<project>/<repo> cause=<cause> causes=<...> paused=<!iid,...>`;
  `merge.resume`, `<project>/<repo> resumed=<!iid,...>`.
- Signals: `signal.key-add`, `signal.key-archive`, `<project> key=<name>`; `signal.ingest-create`,
  `signal.ingest-revoke`, `<project> ingest:<id> name=<name>`.

### Signing in from a first-party app

A first-party app with its own enterprise sign-in can sign its people in to the hub with no GitHub account. A hub
admin registers it once, and the answer holds its secret, which the hub never shows again and keeps sealed under
`EVO_HUB_SECRETS_KEY` (without the key these routes answer 503):

```sh
curl -X POST https://hub.example.org/v1/admin/auth-apps -H "Authorization: Bearer $EVO_HUB_TOKEN" \
  -H "Content-Type: application/json" -d '{"name": "lumen-studio"}'   # {"name", "secret": "evk_...", "created_at"}
curl https://hub.example.org/v1/admin/auth-apps -H "Authorization: Bearer $EVO_HUB_TOKEN"       # the apps, no secrets
curl -X DELETE https://hub.example.org/v1/admin/auth-apps/lumen-studio -H "Authorization: Bearer $EVO_HUB_TOKEN"
```

A name is 2 to 39 lowercase letters, digits and hyphens, starting with a letter. Revoking an app ends every session it
opened at once, and it signs nobody in again.

Once its own sign-in has told it who the person is, the app's server asks for a session with
`POST /v1/auth/app-session` and the body `{"app": "lumen-studio", "subject": "<the person's stable id>", "login":
"mai"}`. Two headers sign it: `X-Evo-App-Timestamp`, the Unix time in seconds, and `X-Evo-App-Signature`,
`sha256=` followed by the hex HMAC-SHA256, under the app's secret, of the timestamp, a `.` and the raw body. The hub
takes a signature made within 300 seconds of its clock; an unknown or revoked app, a wrong signature and a stale one
all get the same 401. The answer is the one of `POST /v1/auth/github`: `{token, token_id, login, admin, expires_at}`,
where the token is `eva_...`.

`subject` is what finds the member: the same app and subject get the same member every time, made on the first
sign-in with no GitHub account and the login `<login>_<app>`, here `mai_lumen-studio`. A GitHub login never holds `_`,
so a GitHub sign-in never claims that row; a hub admin can grant the login a role before the person first signs in,
as for anyone else (`PUT /v1/admin/projects/{project}/grants/mai_lumen-studio`). The login stays as it was made; a
second subject asking for a login another member holds gets 409.

The app sends the session as `Authorization: Bearer` on the person's behalf, and the hub applies to it what it
applies to that person signed in on the web: their own grants, the labels of their chats, their autonomy and its
ceilings, the quota of their accounts, and the rules only a web session passes, such as a worker set to take runs
dispatched from the web (`docs/workers.md`). It lasts as a web session does and ends with `POST /v1/auth/logout`. Each
sign-in writes the audit row `auth.login` with the target `app:lumen-studio`; registering and revoking an app write
`auth_app.create` and `auth_app.revoke`. The routes of core plugins that check the Origin of a web write
(`docs/plugins.md`) take an app session's writes without it: the session arrives only as `Authorization: Bearer`, which
a browser never adds to another site's request, while a write of the session cookie still needs the hub's Origin.

### Connecting from claude.ai

The hub is the OAuth 2.1 authorization server of its own `/mcp`, so a member adds it to claude.ai (and Claude Desktop
or mobile, which share claude.ai's connectors) as a custom connector with the URL `https://hub.example.org/mcp` and
the option "Use Claude's published identity". There is no client to register: Claude names itself with a Client ID
Metadata Document, the https URL `https://claude.ai/oauth/mcp-oauth-client-metadata`, and the hub fetches that
document to learn the client's name and redirect URIs. Claude Code's own document is on the same host.

Claude finds the rest from a call without a token. `POST /mcp` answers 401 with
a `WWW-Authenticate: Bearer` header whose `resource_metadata` is
`https://hub.example.org/.well-known/oauth-protected-resource/mcp`;
that document (RFC 9728, also served at `/.well-known/oauth-protected-resource`) names the resource
`https://hub.example.org/mcp` and the hub as its authorization server, and
`/.well-known/oauth-authorization-server` (RFC 8414) gives the endpoints `/v1/oauth/authorize` and
`/v1/oauth/token`, PKCE `S256`, `client_id_metadata_document_supported` and the token endpoint auth method `none`. All
three need `EVO_HUB_PUBLIC_URL` and answer 404 without it, and the reverse proxy must send `/.well-known/oauth-*` to
the api (`deploy/hub/Caddyfile` and `deploy/hub/traefik/evo-agents-hub-api.yml` do).

The hub takes a client only when its `client_id` is an https URL on a host it trusts. `EVO_HUB_OAUTH_CLIENTS` lists
`HOST=SINK` pairs, comma-separated, added to the default `claude.ai=claude-ai@anthropic`; the sink is the one the
client's sessions read memories with, so a client's sessions see what that sink is cleared for:

```sh
EVO_HUB_OAUTH_CLIENTS=lumen.example=lumen-agent
```

The document is fetched over https only, from that host only, with no redirect, within 5 seconds and 5 KB, and kept an
hour. Its `client_id` must be its own URL and its `token_endpoint_auth_method` `none`; the authorize request's
`redirect_uri` must be one of its `redirect_uris`, a loopback one (`http://localhost/...`, `http://127.0.0.1/...`) on
any port. The request must carry `code_challenge` with `code_challenge_method=S256` and `resource` equal to
`https://hub.example.org/mcp`. An unknown client or redirect URI gets 400 there; once the redirect URI is known, the
other refusals go back to it as `error=unsupported_response_type`, `invalid_request` or `invalid_target`.

A member not signed in goes through the GitHub web sign-in first and comes back to the consent page `/oauth/consent`,
which names the client by the host of its `client_id` (the document's own name is self-asserted) and reads and decides
with `GET /v1/oauth/consent?request=...` and `POST /v1/oauth/consent` `{"request", "approve"}`. Approving stores a
grant of that member to the client, with the client's sink and no project: what the client may do through `/mcp` is
what the member's own grants allow. The token endpoint takes `application/x-www-form-urlencoded` and answers
`{access_token: "evc_...", token_type: "Bearer", expires_in: 3600, refresh_token: "evn_...", scope}`. A code works
once, within 5 minutes; a second use revokes the grant. Each refresh gives a new refresh token and spends the old one,
and an old one coming back answers `invalid_grant` and revokes the grant, since only a leaked copy would send it. A
grant lasts 30 days from its last refresh. The access token opens `/mcp` only: `/v1` answers it 403.

A grant shows in `evo-agents hub token list` as kind `oauth` with the client's name and host, and
`evo-agents hub token revoke <id>` ends its access and refresh tokens at once. Approving writes `oauth.grant`; a reused
code or refresh token writes `oauth.code_reuse` or `oauth.refresh_reuse`; a revoke writes `token.revoke`. There is no
dynamic client registration and no static client secret.

An OAuth session also reads the hub's skills through the MCP Skills extension (`io.modelcontextprotocol/skills`),
which `server/discover` declares under `capabilities.extensions` and the 2025-11-25 `initialize`, whose schema has no
such field, under `capabilities.experimental`. `skills/list` lists the skills `skill_list` would show the member: the
global ones its audience lets them see and those of every project they hold a grant on. Each entry is the URI of its
`SKILL.md`, its parsed frontmatter and a manifest of its files with `digest` (`sha256:<hex>`) and `size`; `skills/get`
`{"uri"}` gives one entry by its `SKILL.md` URI. A skill's files read with `resources/read` at
`skill://global/<name>/<path>` or `skill://project/<project>/<name>/<path>` (the path percent-encoded), as text when
they are UTF-8 and base64 otherwise. Results carry `ttlMs` 300000 and `cacheScope` `private`, and a new version
changes the digests on the next list. A URI the member may not read answers -32602 just as one that does not exist,
and a blob store or database that does not answer gives -32603 to those calls alone. A skill whose bundle cannot be
read is logged and left out of `skills/list`, and reading it gives -32603. A machine token or the token of
a run sees neither the declaration nor the methods: `skills/list` and `skills/get` answer -32601.

### Invite links

A hub admin can hand someone a one-time link instead of granting a login by name. A link of kind `join` names a
project, a role and a max level on that project's ladder; accepting it gives that grant, as `hub admin grant` would,
with the admin who made the link as its granter. A link of kind `register` names nothing: accepting it gives the
right to register one new project. `--for LOGIN` binds a link to one GitHub login (compared without case); without
it, any member signed in may accept it. A link stays open 7 days unless `--days` asks otherwise, 30 at most.

```sh
evo-agents hub admin invite create --project demo --role writer --max-level internal --for alice
evo-agents hub admin invite create --register --days 14
evo-agents hub admin invite list            # --json: id, kind, project, role, for_login, created_by, expires_at, status, accepted_by, ...
evo-agents hub admin invite revoke 3
```

The link is `EVO_HUB_PUBLIC_URL` followed by `/invite/` and a token of 256 random bits (`evn_...`). The hub prints it
once, in the answer to `POST /v1/admin/invites` (sent `Cache-Control: no-store`), and keeps only the SHA-256 of the
token; no list, audit row or log holds the token. The member opens the link, signs in (the web passes the page as
`?next=`), and accepts it with `POST /v1/invites/accept`. The page reads the link with `POST /v1/invites/preview`, which
needs no sign-in and writes nothing: it names the admin who made the link, its kind, status and expiry, and whether it
is bound to a login, never which one; the project, role and max level go only to a visitor the link is for while it is
open (anyone for an unbound link, the bound login signed in for a bound one) and to the member who accepted it. The
page is not indexed, and its title names no project. Once accepted, it lists the commands to get started on this
hub. A link works once: of two accepts at the same time, one
gives the grant and the other gets 410. A link accepted, revoked or expired answers 410, a token the hub does not
know 404, a link bound to another login 403; none of them grants anything, and the message says to ask a hub admin
for a new link. Accepting never lowers a grant the member holds already: they keep the higher role and the higher
level of the two. The agent of a run accepts no link.

The right of a register link lasts until it is used or revoked. `PUT /v1/projects/{project}` (`evo-agents hub project
register`) of a project the hub does not have takes it in place of a hub admin: in one transaction the hub creates the
project, grants its holder the `admin` role at the project's highest level, and marks the right used with the
project's name. Registering a project that exists already, or a second new one, takes the right no longer, and a
member without one gets 403 as before. Holding a link or a right shows nothing of any other project.

A newcomer without a harness starts one with `evo-agents harness init` in the directory of their repos (README, Quick
start): it writes `harness.yaml` and `knowledge.yaml`, with the project named after the directory unless `--project`
names it, and `evo-agents hub project register` run there then spends the right.

```sh
evo-agents harness init ~/code/acme-tools     # the repos in acme-tools/ (or acme-tools itself), project acme-tools
evo-agents hub project register ~/code/acme-tools
```

`invite list` shows each link's status: `open`, `accepted`, `revoked` or `expired`. `invite revoke` closes an open
link, or the unused right of an accepted register link; it takes back no grant (that is `hub admin revoke`). Making,
accepting and revoking a link each write one audit row, `invite.create`, `invite.accept` and `invite.revoke`, naming
the link's id and what it gives. Making, listing and revoking links take a hub admin; anyone else gets 403.

### A self-managed project

By default a hub admin installs plugins and gives grants and invite links. A hub admin can hand a project to its own
admins: `hub admin project self-managed demo --on --owner lumen-labs` turns the state on with the GitHub owners they
trust (`--owner` repeats, at least one), `--off` turns it off again (installed plugins and given grants stay). Each
change is audited as `project.self_managed`. `hub admin project show demo` prints the state, the trusted owners, the
ladder and every grant; the project's admins read it too.

Once it is on, an admin of that project, never the agent of a run:

- installs, upgrades and removes plugins from the releases of the trusted owners: `hub plugin install --github
  lumen-labs/lumen-notes@v1.2.0 --project demo`, `hub plugin remove lumen-notes --project demo`. The signer is the
  repository's own workflow (`sigstore:OWNER/REPO/.github/workflows/FILE.yml`, `ci.yml` by default) and the hub trusts
  it for that release alone, so no publisher is stored. The plugin belongs to the project (`plugins.project_id`): no
  other project sees, enables or removes it, and a name the hub or another project holds is refused. A hub admin
  sees it with its project in `hub plugin list`. A repository of any other owner still needs a hub admin;
- approves the `plugin_install` proposals of @builder that name a repository of a trusted owner, and gets the notice
  for them (a hub admin may still decide them);
- gives, changes and takes back grants with `hub admin project grant|revoke LOGIN PROJECT`, and makes invite links with
  `hub admin project invite PROJECT --role R --max-level L`, with a role and a max level up to their own. They cannot
  change or take back a grant above their own.

Each is audited as the hub admin's route would write it (`plugin.install`, `plugin.upgrade`, `plugin.remove`,
`grant.put`, `grant.delete`, `invite.create`), in the project.

## Projects and who sees what

A project on the hub is a harness. `evo-agents hub project register` (run in the harness, or with its path) sends
what the hub needs from `knowledge.yaml` and `harness.yaml`: the label ladder (levels and locations), the sinks with
their clearances, the default label of the project's memories and plans (that of its harness source), its repos, and
where the harness and repos sit relative to a workspace. Registering a new project takes a hub admin; registering it
again after the harness changed takes a hub admin or the project's admin role. The holder of an unused right from a
register invite link may register one new project and becomes its admin (Signing in, Invite links). `evo-agents hub registry pull` writes
the projects you see into this machine's harness registry, placed under your workspace.
After it registers, it prints a `note:` for each GitHub repo of the project the hub's GitHub App would give your
runs no token for, and `evo-agents hub project repo-access PROJECT` checks again once you fixed it
([Which leases a run gets](credentials.md#which-leases-a-run-gets)).

A grant gives a login one role on a project, `reader`, `writer` or `admin` (each may do what the ones before it
may), and a max level on that project's ladder. Every object in a project carries a label `{level, location,
integrity, projects}`, and two rules decide everything:

- **Reading.** An object labelled L, read through sink S by a member whose grant reaches level M, is visible only
  when L is below both M and the clearance of S, and L names no project other than this one. The sink is the
  runtime the data goes to: a Claude Code session reads through `claude-code@anthropic` unless it names another.
  The web involves no sink, so it shows each member what their grant alone allows.
- **Pushing.** The member needs the writer role, and L must be below the clearance of the project's sink of kind
  `hub`. A project whose `knowledge.yaml` declares no such sink takes no push at all.

**Sinks of kind channel.** A sink of kind `channel` names, by its id, a kind of channel of a core plugin (`telegram`,
say: a channel kind as `evo_agents/plugins/manifest.py` reads it, never `web`), and its clearance bounds what of the
project's chats may go out to a group of that channel: a message whose label's part for the project is below the
clearance (`evo_agents.hub.server.chats.models.access.channel_allows`). The hub stores it at register, refusing an id that is
no channel kind (422), and `hub project list --json` prints it among the sinks. It fails closed: a project without a
sink of kind channel for a kind lets nothing of its chats out to that channel, and neither does a message with an
empty label or one naming a project the hub does not know. Whether a 1:1 private channel gets minimal messages reads
the hub sink alone, as before (`docs/notifications.md`).

Both rules fail closed: a level the ladder lacks counts as the highest, and a label the hub cannot read hides its
object. Something you may not see answers exactly like something that does not exist. A hub admin without a grant
on a project manages it (registration, grants) but reads and pushes nothing in it.

**Audience.** A label of the knowledge graph or of a memory may also name an audience, principals a reader must all be
(`docs/kg.md`, Audience): `chat:<id>`, a member of that chat, and `grant:<project>:<level>`, someone whose grant on
that project reaches that level. The hub computes a reader's audience from its database at each read
(`evo_agents/hub/server/kg/service/audience.py`). A person holds `chat:<id>` for each chat they are a member of, not taken
out, whose label as it is now they clear, and `grant:<p>:<l>` for each project they hold a grant on and each level of
its ladder up to the grant's max level. A sink does not narrow it, since the clearance of every sink holds the highest
audience. The agent of a run holds its owner's audience, and the agent of a chat run what both people its prompt is
cleared for hold (`chats.service.prompts.run_clearers`): the person who started it and the member whose worker runs it. Every read
of a graph asks for it: the `kg_*` tools of REST and of `/mcp`, `kg_more` and the web's graph routes; the review of a
proposal reads with none, since every member of the project sees what it keeps. So a member of the project who is not
in a chat sees nothing of it, someone who joins later sees the messages whose labels they clear, and someone who leaves
loses them at their next read, with no build.

Memories add one rule on top: `project` and `reference` memories go to every member the read rule lets through, while
`user` and `feedback` memories go only to the person who wrote them. Memories outside any project are personal and
only their owner sees them. A memory whose label names an audience goes only to a reader whose audience holds it
(Memories, skills and knowledge graphs, Audience of memories).

### An archived project

A project its people no longer work on can be archived: `evo-agents hub project archive demo`, by an admin of the
project or a hub admin, never the agent of a run. Its active runs are cancelled first: archiving refuses (409, naming
them) while a run other than a local one is queued, held, in review or parked. An archived project keeps everything it
holds, and members read it as before, but the hub starts nothing for it:

- no new run of any kind, a dispatch, a mention of one of its agents in a chat, the Curator's night shift, the Loop or
  a release (409, a refusal the chat and the Loop answer with words), and no local run of a Claude Code session;
- no kg push (`POST /v1/kg/{project}/runs`, 409) and no build, neither one a member asks for (409) nor one the hub
  would queue itself after a plugin's change, a stalled build or a graph of an older schema;
- no night shift, no Loop tick and no plugin job: the schedulers leave the project out.

`hub project list` leaves archived projects out; `--archived` lists them too, with when they were archived.
`hub project unarchive demo` makes it live again, and its night shift, Loop and plugins' jobs go on as they are set.
Each change is audited as `project.archive` or `project.unarchive`; archiving an archived project changes nothing.
The check on a new run takes the project's row `FOR KEY SHARE` and archiving takes it `FOR UPDATE`, so a run inserted
while the project is archived is either seen by the archive (409) or refused.

### Sandbox

Projects, agents, agent systems, org seats and Docs documents made to try something out can be flagged as sandbox.
A flagged one leaves the lists people see: the project list and picker, the agent and system lists, the chat roster,
the Inbox's project filter, the org chart and the documents of a project. It still runs as before: its cron jobs,
plugins and runs go on, and reading it by name works. The flag keeps who set it and when.

- `evo-agents hub project sandbox demo` and `evo-agents hub org seat sandbox --seat 7` take a hub admin;
  `evo-agents hub agent sandbox lumen-bot --project demo`, `evo-agents hub system sandbox review --project demo` and
  `evo-agents hub docs sandbox guide --project demo` take an admin of the project. `--off` clears the flag. The agent
  of a run never sets it.
- Show sandbox brings the flagged ones back. The hub keeps it for each person (`PUT /v1/me/sandbox`, and `show_sandbox`
  of `hub whoami`); a list's `sandbox=true|false` (`--sandbox` of the commands) overrides it, and the agent of a run
  always sees everything.

### Copying a project to another hub

`evo-agents hub project copy` copies a project from the hub you are signed in to onto another hub, with the login
saved for that hub (Signing in: one login directory per hub). The token of one hub never goes to the other: `--to`
must be a URL you have signed in to with `hub login --url`, and the command stops with that hint when it is not.

```bash
evo-agents hub login --url https://agents.northwind.example
evo-agents hub project copy --project demo --to https://agents.northwind.example --dry-run
evo-agents hub project copy --project demo --to https://agents.northwind.example
```

It reads with your grant on the source (reader at least) and writes with your grant on the target (writer at least).
A project the target lacks is registered there under the same name, which takes a hub admin of the target, and your
source role is granted to you on it. Then it copies, in this order:

- the agent profiles, but not the project's default one, and the agent systems, without the version pins of their
  agent nodes (a version is a row of the source hub); a system takes the admin role on the target;
- the plans, with the same content and so the same digest, and the problems, owned by you on the target;
- the project's memories, shared ones and each agent's, read through the project's sink of kind `hub`;
- the project's skills, the latest bundle of each, checked against its sha256 and published again;
- the cron jobs, paused on the target so that a job does not fire on both hubs: resume it on the hub where the
  project runs (`hub cron resume`);
- the names of your secrets bound to the project, with their kind and no value. No route creates a secret without a
  value, so each is listed as `value to set` with the `hub secret set` command that sets it on the target.

Each item is printed with what happened to it: `copied` (`to copy` with `--dry-run`, which writes nothing),
`skipped` when the target holds the same, `different` when the target holds another one under the same name, and
`refused` with the hub's reason. A copy never overwrites nor deletes anything on the target, so a second run copies
nothing, and an item listed as `different` is for you to settle. It exits 1 when an item was refused.

## The org chart

The hub keeps an org chart of its people and agent profiles (`docs/org-chart.md`): a tree of units (the root, teams
and cohorts), the seats people and agents hold in them (lead, member, intern, agent), and an autonomy ceiling from A0
to A5 on each unit and seat, which no unit below may loosen. A hub admin changes all of it and the lead of a unit what
lies below them, never above their own level; each change writes an `org.` audit row. `evo-agents hub org show`,
`evo-agents hub org unit create`, `evo-agents hub org seat add` and `evo-agents hub autonomy ceiling set` drive it from
the command line, the page `/org` from the web. The chart grants nothing on a project. Everyone starts with a primary
seat at the root at A5, so nothing changes for them; a person whose primary seat ended is at A0, and the hub takes back
the leases of their runs and refuses the runs they would start (`docs/org-chart.md`, Seats that end).

## Agent profiles

An agent profile says who an agent of a project is and what its runs may use (`evo_agents.hub.profiles`). It belongs
to a project: the project's admins create, edit and delete its profiles, and every member reads them, deleted ones
included, so an old message keeps its author's name and avatar. A writer or a reader who changes one gets 403; someone
without a grant gets the project's 404.

A profile has a handle, unique on the hub (deleted profiles' included) and never a project's name, written
`[a-z0-9-]`; a name shown for it (1 to 80 characters); a description (at most 1000); instructions, added to the system
prompt of its runs (at most 8000); a colour (`#rrggbb`, one picked by the handle when none is given); an avatar or
none; starters, at most 4 questions of one line and at most 120 characters each, which the chat home offers before a
first message to the agent (`starters`, since migration 0215); where its runs run, `runs_on`, `worker` (the default)
or `hub` (since migration 0217, `--runs-on` of `hub agent create|edit`; a job of the hub takes the chat turns of an
agent that runs on the hub, Hub runtime);
and eight axes of permissions. The handle never changes. Every edit that changes something, the avatar
included, raises its version and keeps the profile as that version had it, which `GET .../agents/{handle}/versions`
lists. A deleted profile takes no new run. Field names follow an A2A Agent Card where they can: `name`,
`description`, and `icon_url` for the avatar.

Every project has a default profile, `@<project>`, whose handle is the project's name: the registration of a project
creates it, and migration 0030 created one for every project before it. It allows everything and has no instructions,
always (422 otherwise), so a run whose dispatch names no profile, which goes under it, runs as runs ran before
profiles; its name, description, colour, starters and avatar may change, and it is never deleted. A project cannot be registered
under the handle of another project's agent (409), since `@<name>` would name both.

Each axis is `{"mode": "all"}` (the default) or `{"mode": "allowlist", "allow": [...]}`. An allowlist never grows by
itself when a secret, a skill or a worker is added, and an empty one allows nothing. A profile only narrows what the
member who dispatches a run has (their workers, their secrets, the projects they write to), with one exception: the
agent account, an `env` secret the profile owns itself, which its runs are leased on the workers it is bound to instead
of the dispatcher's secret for the same variable, whatever the credential axis says (see "Accounts of an agent" in
[credentials.md](credentials.md)).

| Axis | An allowlist names | Enforced |
| --- | --- | --- |
| `credential` | secret names, and `github-app` for a token of the hub's GitHub App | the leases of the run ([credentials.md](credentials.md)) |
| `tool` | the tool words below, and `mcp:<server>` | the worker's adapter, in the agent session |
| `skill` | skill names, global or of the project (ignoring case) | the dispatch of an author run (`create-exec-plan`), and the worker's adapter |
| `worker` | worker names, `label:<label>` of a worker's own label, or `pool:<name>` for every node of a worker pool, those that join later too (ignoring case) | the dispatch (a pinned worker, or one of the dispatcher's at least) and the claim |
| `project` | the other projects whose runs the profile may take; its own always | the dispatch |
| `model` | model names, as a runtime names them | the dispatch (none named: the first allowed), and the worker's adapter |
| `runtime` | `claude-code`, `opencode`, `codex`, and `<plugin>/<name>` of a plugin's runtime | the dispatch, and the claim of a run asking for `any` (which takes a runtime of the core) |
| `environment` | where the agent runs, in order of preference: `host` (the worker's own machine) and `<plugin>/<name>` of a plugin's environment, a container | the dispatch (one the project registers), the claim (the first the worker takes) and the worker's preflight |

The tool axis speaks runtime-neutral words, which each runtime's adapter turns into its own tools: `read` (read files
and search them), `edit` (create and change files), `bash` (run shell commands), `web` (fetch web pages and search the
web), `agent` (start subagents), and `mcp:<server>` (the tools of one MCP server). Tools that only keep the agent's own
notes, such as a to-do list, are always there. A runtime that cannot turn off a word a profile leaves out fails the run
before its agent starts.

The environment axis is where its runs' agent runs. `all`, the default, runs it on the worker's host, as every run ran
before the axis; an allowlist names `host` and the environments of plugins (`docs/plugins.md`, Environments) in order
of preference, so `["sandbox/box", "host"]` takes the container where the worker can run it and the host elsewhere,
and `["sandbox/box"]` waits for a worker that can. Schema 0040 gave every profile the axis with mode `all` and made a
default profile's eight axes, all, the rule; a profile version written before it names seven axes, and the hub reads
the one it does not name as `all`.

A profile may also attach agent packs of plugins its project enabled (`docs/plugins.md`, Agent packs): `packs`, at
most 16, each `{"plugin", "name", "version"}` and once, pinned at a version of its plugin the hub holds as a bundle,
whose manifest declares the pack and that runs on this release; a pin sent without `version` takes the version
installed now. A plugin that is not enabled in the project or is turned off, a version the hub does not hold, one of
the hub's image (it has no bundle) or one that declares no such pack is a 422 that says which and that nothing
changed. The pin holds when the plugin moves on: only an edit moves it, and an edit sends the packs whole, as a new
version of the profile. `GET /v1/projects/{p}/agent-packs` lists what a profile of the project may attach, each with
the version installed now and every version that qualifies, the newest first. The default profile attaches none.

A pack a profile attaches counts as named on its skill and tool axes: its skills pass the skill axis and its MCP
servers the tool axis (`mcp:<server>`), since pinning the pack at a version is the admin's consent to what that
version holds. The axes still limit everything else (an allowlist of tools that leaves out `bash` keeps it out for a
pack's skill too), and a pack widens no other axis. Schema 0041 adds `packs` to each profile, `[]` for every profile
before it and always for a default one; each version written since keeps them in its body, and a version written
before it attaches none. Going back to 0040 drops them: a profile that attached packs runs without them.

### Confirmed answers in a run's prompt

The policy key `context.answers` (`evo-agents hub policy set`, false by default, section `context` beside `loop`) makes
the hub end the prompt of every run of the project with a block `# Confirmed answers`, before the index of an agent's
memories. The block holds what people already answered that matches the run's work, from two sources of the run's own
project: the decisions that were answered (the question, the option chosen, the answerer's words, who and when) and the
feedback memories of the project's scope that the run's owner owns. The hub picks them by rules, with no model call
(`evo_agents/hub/server/context_answers.py`):

- an item matches by the `code:REPO:PATH` references in it (a decision's evidence, question, context and answer; a
  memory's text) against the run: its repos and the prompt, which holds the plan step. A path the prompt names weighs
  3, a directory of it 2, the repo alone 1. A decision asked on the run's plan matches whatever it cites: on the run's
  step it weighs 3, on another step of the plan 2. A feedback memory that cites no code is a rule of the whole project
  and matches every run of it, weighing 0, so the scoped items come first. A decision of category `architecture` or
  `scope` adds 1 to a run on a plan. An item that matches by none is left out (a decision of no plan of the run that
  cites no code, a memory that cites only code of repos the run does not work in), and a run with no match, or a
  project with the key off, gets its prompt byte for byte as before;
- the block is ordered by match, then newest, and stops at 4 KiB and at the room the prompt leaves under
  `MAX_PROMPT_BYTES`; each line names its source (`memory_get ID`, `evo-agents hub decision show ID`);
- never in it: an item of another project; a decision of category `credential`, `wait`, `release` or `loop`; a decision
  whose run showed its agent an audience this run's agent does not hold; a memory deleted, archived, an agent's own,
  someone else's feedback, whose label the agent's sink does not reach or whose audience the agent does not hold (the
  same checks as `memory_get` and the index of memories). The audiences it shows are noted to the run.

Each answer loaded is a row of `context_answer_loads` (schema 0175): the run, the project, the source (`decision` or
`memory`), its id, the scope key that matched (`repo:REPO`, `dir:REPO:DIR`, `path:REPO:PATH`, `plan:PLAN`,
`step:PLAN:STEP` or `project:PROJECT`) and when. A run loads an
answer once, so a run claimed again adds no row. `context_answers.load_counts` counts the runs that loaded and the
answers loaded by day or by week. The policy revision that sets the key true is the first week of the trial that
compares the 28 days after with the 28 before (`evo-agents hub policy history`).

Two things show the trial. The daily job `hub.context_answer_reuse`, at 00:09 UTC, posts the signal
`context.answer_reuse` (`docs/signals.md`) of each project whose policy sets `context.answers`: the answers loaded the
day before. `GET /v1/projects/{project}/context-answers?weeks=N` (8 by default, 52 at most; any member with a grant on
the project) and `evo-agents hub context answers [--weeks N] [--project P] [--json]` give, by week from Monday UTC, the
runs queued, the runs that loaded at least one answer and the answers loaded, so one command sets the weeks after the
revision that turned the key on against those before it. A run counts in the week it was queued, and so do its loads.

### Runs under a profile

`POST /v1/projects/{p}/runs`, `.../plan-runs` and `.../author-runs` take `profile`, a handle (`--agent` on `hub run
dispatch`, `plan` and `author`); without it the run goes under the project's default. The dispatch is refused, saying
which allowlist leaves what out and that nothing was dispatched, when:

- the handle names no profile the caller sees (404), or one of another project where the caller is not a writer (403);
- the profile was deleted, or belongs to another project whose `project` axis leaves this one out (422);
- the runtime asked for is not allowed, or none is, or a pinned worker reports none that is (422);
- the model asked for is not allowed, or the axis allows none (422); without a model, the run takes the first allowed;
- the pinned worker is not allowed by name or label, or, unpinned, no worker of the caller's that serves the project
  is (422);
- the account picked by hand is not in the credential allowlist (422), or an author run's profile leaves out the skill
  `create-exec-plan` (422);
- the pinned worker's daemon does not say it applies profiles (feature `agent_profiles`) and the profile limits
  tools, skills or models or has instructions (409, as for any worker that could never claim the run);
- the environment axis names no environment the project registers, or allows none (422); a pinned worker whose
  daemon does not say it runs environments (feature `environments`), or whose owner has not accepted the plugin of
  any environment the profile allows, and the axis does not allow `host` (409).
- the pinned worker's daemon does not say it builds agent packs (feature `agent_packs`), or its owner has not
  accepted the plugin of each pack the profile attaches, in the worker's plugins (409).

The run records `profile_id` and `profile_version`, and `Run` shows `profile` (the handle), `profile_id` and
`profile_version`. The hub applies that version's rules to the run: a worker claims it only when the worker axis names
it or one of its labels, the runtime axis one of its runtimes, the environment axis `host` or a plugin's environment
the worker takes, and, for a profile that needs it, its daemon lists `agent_profiles` in its heartbeat's `features`; a
run asking for `any` runtime takes the first of the worker's the profile allows. The claim records the environment it
picked in the run (`environment`: `<plugin>/<name>`, null for the host) and hands its declaration
(`RunSpec.environment`). The claim carries the profile at that version (`RunSpec.profile`: handle, version, name, instructions,
permissions) for the worker to apply. A run whose profile attaches packs goes only to a worker whose daemon lists
`agent_packs` and whose owner accepted each pack's plugin; the claim hands each pack at the version the profile pins
(`RunSpec.packs`: `pack`, `plugin`, `name`, `version`, and the `url` of a presigned GET of that version's bundle
with its `sha256`, `size` and `expires_at`). A run whose pack's plugin is no longer enabled in its project, whose
pinned version the hub no longer holds, or that the hub cannot hand out for want of a blob store fails at the
claim, saying why. A rerun goes under the profile of the run it reruns, at its version now, checked
again; the next attempt of a lost run and a run that resumes a parked one keep the profile and version. A run of the
night shift goes under the project's default. A run from before 0030 has no profile and runs as before.

The audit row of a dispatch, a plan run, an author run or a rerun ends with `profile=@<handle>:v<version>`, and so does
each `credential.lease` row, unless the profile is the project's default: a row that names none went under it. Each
lease row records the profile and version it was handed out under.

### Routes and commands

| Route | Command | Who |
| --- | --- | --- |
| `GET /v1/projects/{p}/agents` (`?deleted=true` adds the deleted) | `hub agent list [--deleted]` | a member |
| `GET .../agents/{handle}` | `hub agent show HANDLE` | a member |
| `GET .../agents/{handle}/versions`, every version whole, the latest first | | a member |
| `POST .../agents` | `hub agent create HANDLE --name NAME [...]` | an admin of the project |
| `PATCH .../agents/{handle}` (`if_version`: 409 when it moved on) | `hub agent edit HANDLE [...]` | an admin of the project |
| `DELETE .../agents/{handle}` | `hub agent delete HANDLE` | an admin of the project |
| `PUT` and `DELETE .../agents/{handle}/avatar` | `--avatar PATH`, `--no-avatar` | an admin of the project |
| `GET .../agents/{handle}/avatar` | | a member |
| `GET .../agent-packs`, the agent packs a profile of the project may attach | | a member |

`--allow AXIS:ITEM` (repeatable) makes an axis an allowlist of the items given for it, `--none AXIS` an allowlist of
nothing, and on `edit` `--all AXIS` allows everything again; `edit` sends the other axes as it read them, with
`if_version`. `--pack PLUGIN/NAME[@VERSION]` (repeatable) attaches the agent packs given, in that order, each at
VERSION or the version installed now; on `edit` they replace the packs the profile attached, and `--no-packs` drops
them. For example:

```sh
evo-agents hub agent create reviewer --name Reviewer --project evo-agents --allow tool:read --allow tool:mcp:github \
  --allow credential:github-app --allow model:claude-sonnet-4-5 --instructions-file reviewer.md
evo-agents hub run dispatch rollout 3 --agent reviewer --project evo-agents
```

The avatar is a PNG, JPEG or WebP image of at most 512 KiB, sent as base64 in JSON (`{"data": ...}`) and checked by
its first bytes; the hub stores it in the blob store as a blob of kind `agent-avatar` the project holds, and serves it
from `GET .../avatar`, whose URL (`icon_url`) carries a part of its SHA-256. Without one, `icon_url` is null and the
web draws the profile's initial on its colour. The audit rows `agent.create`, `agent.update` (with the fields changed)
and `agent.delete` name `<project>/@<handle> v<version>`, never a description, instructions or an image.

Each agent has a pool of its own, `agent-<handle>`, made in the transaction that makes the agent (and by schema 0189
for the agents that exist); `home_pool` names it in the agent's JSON. It is a worker pool owned by the member who
created the agent and serving the agent's project. An admin of the project or of the hub sees and manages it with the
routes, the CLI and the page of worker pools: join tokens, labels, taints, slots and the doctor codes it accepts. A
member who is not an admin is refused (403, or 404 without a grant on the project), and the pool's `projects` do not
change (422). A member's pool cannot take a name that starts with `agent-`. Every agent runs on its own pool: schema 0194 dropped the `placement` bridge that 0189 added, and there is no legacy mode. Worker protocol version 1 and `local` runs do not change.

The hub places every run of the agent, of any kind and whoever dispatches it (`server/agents/service/placement.py`):
the run gets the selector `pool=agent-<handle>` and tolerations for the pool's taints when it is inserted
(`insert_run`), and only a node of that pool that is online, not draining and ready claims it; a member's worker or a
shared worker outside the pool never does, and a node of an agent's pool takes no run of another agent. A chat run
prefers the node that ran the previous turn of the same chat while it is ready, else another node of the pool. Runs that
name no agent, those of the Curator, `loop`, `judge` and an agent type that names no agent, go to the project's default
agent, in its pool. When the pool has no ready node the run stays queued and each admin of the
project gets one notice `agent_pool_empty` for the outage (`worker_pools.empty_notified_at`, schema 0190, cleared when a
node is ready again). The dispatch, plan-run, author-run, rerun and triage-rerun routes answer 422 with guidance when
`worker_id`, `pool`, `labels` or `tolerations` is given.

Schema 0030 adds the profiles (`evo_agents/hub/tables/areas/profiles.py`): `agent_profiles`, each profile as it is now, and
`agent_profile_versions`, each version of it whole; the default profile of every project, made by the member who made
the project, at version 1; and `profile_id` with `profile_version` on `runs` and on `credential_leases`, both null or
both set, naming a version. Going back to 0029 drops the two tables and the columns: the profiles, and which profile
each run and lease went under, are lost.

## Agent systems

An agent system is an object of a project: its agents, named graphs, Curator and orchestrator laid out on a canvas,
with typed edges between them. It is a spec, `evo-agent-system/1` (`evo_agents/hub/system/spec.py`), kept by revision
like a plan, in `agent_systems` and `agent_system_revisions` (migration 0217, `evo_agents/hub/tables/areas/systems.py`).
Every member of the project reads its systems; an admin of the project writes them.

A node has an `id`, a `kind`, an optional `label` and a canvas `position` `{x, y}`:

| Kind | What it names | How many |
| --- | --- | --- |
| `entry` | whoever writes to the system | exactly one |
| `agent` | a profile of the project (`profile`), pinned at one of its versions (`version`) | any |
| `kg` | a named graph of the project (`graph`), `default` for every source | any |
| `curator` | the Curator of the project | at most one |
| `orchestrator` | a profile of the project, pinned like an agent | at most one |
| `service` | code outside the agents: its `service` is `app` (the default), `feed` or `schedule`, and `detail` a short line the canvas shows under its label | any |

An edge has `from`, `to`, a `kind` and a `description`; its kind fixes the kinds of its ends:

| Kind | From | To |
| --- | --- | --- |
| `interacts` | entry or agent | agent |
| `uses_kg` | agent | kg |
| `optimizes` | curator | agent or kg |
| `orchestrates` | orchestrator | agent |
| `escalates` | agent | orchestrator |
| `feeds` | service | service or agent |
| `delivers` | agent | service |

The agent the entry interacts with is the system's entry agent: at most one per system, and a profile is the entry
agent of at most one system (a partial unique index holds it). `limits` holds the budgets of the system:
`trace_usd`, `trace_runs` and `daily_usd`, each 0 by default: no limit (`system_spec.UNLIMITED_USD`,
`UNLIMITED_RUNS`); a spec may set a limit of its own. A trace keeps to the first two (Budget of a trace).
`idle_minutes_hub` (10) and `idle_minutes_worker` (30), from 1 to 1440, are the idle limits of The Orchestrator.
`ops_daily_usd` (0 by default: no limit) caps what the runs of its ops threads spend in 24 hours; a spec that does not name
it keeps not naming it, and the hub reads the default.

A project has at most one default system (`agent_systems.is_default`). An admin of the project sets it with
`PUT /v1/projects/{p}/default-system {slug}` or `evo-agents hub system default SLUG --project P`; `GET` of the same
path and the command with no slug read it, and `hub system list` marks it. Deleting the default system leaves the
project with none until an admin sets another. A project that has no system, new or from before, gets one from the
hub once (`projects.systems_seeded_at`): `orchestrator`, named "Orchestrator", an entry node and an orchestrator node
on a profile the hub creates for it, `@<project>-orchestrator`, with its ops off.

`ops` of the spec says how the Orchestrator of the default system handles the project's operations events (plan
hub-steward): `enabled` (false), `debounce_minutes` (5, from 0 to 1440), `max_items` (20, from 1 to 1000) and
`plan_stall_minutes` (30, from 1 to 1440; a spec without it reads 30), `plan_idle_hours` (24, from 1 to 720; a spec
without it reads 24) and `quiet_workers` (a list of worker ids, at
most 100, each a whole number from 1; empty when a spec lacks it, and a check does not fill it in, so a spec from before
it reads back unchanged). A spec with no `ops` reads as ops off and is
stored as it is. With ops on, the hub reads the project's operations events (`run.ended`, `decision.opened`,
`curator.paused`, `worker.health`, `plan.stalled`, `run.queued_long`, `run.stuck`, `mention.refused`, `work.stuck`) after a cursor of its own,
and puts each that no
rule of tier 0 handled in the open batch of its cause key (kind, cause, then the worker for a cause of the
environment, else the plan; a worker's `disk_low` alone keys by its machine, `host:<hostname>`, since the workers of
one machine share its drive); a batch closes `debounce_minutes` after it opened or once it holds `max_items`, and one
whose items tier 0 all handled closes empty, with no run. A `decision.opened` of a run a person drives (a local
session, or a run in `interactive` mode) is no item: the person asked answers it live, and the hub tells them as it
tells any decision. Nor is a decision the Orchestrator cannot act on (one that is no decision of reach, credential
request or wait: a scope, product or money question is the owner's alone, and the owner is told at once), nor one
already answered when the pass reads its event; an item whose decision is answered before its batch closes is
handled (`answered`), so a batch left with none closes empty, with no thread. `evo-agents hub system ops show|pause|resume|batches SLUG
--project P` reads the ops of a system and its batches; pausing (admin) holds closed batches, and the queue still
gathers. A `decision.opened` with a `run_id` takes the cause `asked` and its run in its key
(`decision.opened|asked|<subject>|run:<id>`) whatever its category, so the questions one run asks at once are one batch,
each item keeping its category, and two runs keep two batches even for the same plan or person; one with no `run_id`
keeps its category in its key (`decision.opened|<category>|<subject>`). A later item never moves the close of its batch.

The same pass every minute writes two of those events, with no model (plan orchestrator-keeps-plans-moving):
`plan.stalled` for an active plan a trace names (`system_traces.plan_id`) that has a ready step (pending or
in_progress, every depends_on done), no plan run or step run active, no trace of it with a run queued, held, in
review or parked, and neither a new revision nor a move of one of its traces for `plan_stall_minutes`; once a stall,
again after a new revision or a new run. An active plan with a ready step that no plan run, step run or trace ever
took, and with no revision for `plan_idle_hours`, writes `plan.stalled` too, with no `run_id`, once a revision; with
ops off it sends the writer of its revision the action notice `plan_idle` instead (`runs.service.stuck`). The hub
dispatches nothing for it. A plan of the Curator never stalls here. `run.queued_long` says a chat run
still waits `plan_stall_minutes` after it was queued, once a run, and what it waits for (`waits`): `account` when its
agent's account pool has no account it may take now (all paused or cooling down, or the one picked by hand is), which
is the cause of its item and keys a batch of its own, `node_offline` when the worker it is pinned to has sent no
heartbeat for `OFFLINE_AFTER_SECONDS` (300 s) or never did (the node is down, not full; checked before `account`, and
its item sends the Orchestrator to bring the node back, not to a priority), else `slot`, with the cause `queued`; none for a run pinned to a worker of
`ops.quiet_workers` (a node kept at one slot on purpose; a run with no pin is told as any other, and
`plan_stall_minutes` still sets `plan.stalled`). Set it with `evo-agents hub system export SLUG --project P`, an
`ops.quiet_workers: [42]` line, and `hub system put`. `mention.refused` says a mention or an
ask found no node that can take its run; one an ops thread's run made writes none, or its refusal would wake it
again. Its payload holds ids, the agent's handle and a reason code (`offline`, `draining`, `no_chat_kind`, `web_only`, `other_member`, `no_checkout`, `no_runtime`, `no_profiles`, `packs`, `agent_home`, `placement`, `no_pool`, `deleted`), never free text; the reason is the cause of its item, so a batch is one agent and one reason, and the same agent and reason open no new batch for 4 hours (or `debounce_minutes` when longer) after the last. `work.stuck` says a core plugin found work it keeps waiting with no run failed and no decision open (a question nobody answers, a hand the hub keeps refusing, a config that lacks what the work needs), through the core plugin API's `report_stuck` (`docs/plugins.md`); its payload holds the plugin's id, its ref, a state code, since when and a link, its batch is one plugin and one state, and its line in the summary sends the Orchestrator to the link and the plugin's tools for the words. The other payloads hold ids and states only, and tier 0 handles none of them. A trace with no plan takes the plan
a brief of an ask in it refs (`plan:<id>`), or the plan of a step a run of it marks with plan_step, at the plan's
revision then; a trace that has a plan keeps it.

Ops threads. For each closed batch with items left, the hub opens one thread in the chat `Ops: <slug>` of the default
system, as the person who wrote the system, and mentions its Orchestrator with a summary of the batch: each item, its
cause, a short diagnosis, and the `evo-agents hub inbox` command that shows it. A `plan.stalled` item names the plan,
its revision, its ready steps, its last trace and the `evo-agents hub plan handoff PLAN --step KEY` command that tells
what the steps before them did; a `run.queued_long` item names the run, the node whose slot it waits for, how many
queued runs that node takes before it, and its priority; one of cause `account` names the account wait and sends the
Orchestrator to `evo-agents hub account-pool list` instead of a priority, and one of cause `node_offline` names the
pinned node and its silence instead of a slot. No transcript goes in. The batch is
then `running` until the runs of its thread end, and `done` after. A cause key that closed 3 batches in 7 days is
`recurring`, and the summary asks the Orchestrator to fix the system (a finding for the Curator, or a task) instead of
running the work again. A batch of `decision.opened` counts per category instead: it is recurring when one of the
categories of its items was in 3 closed batches of its subject in 7 days, whatever their runs, as when the category
was its key. In the thread the Orchestrator acts with `evo-agents worker ops ...` on a worker
(`docs/workers.md`, Ops threads) or the tool `ops_action` on the hub runtime (Hub runtime): run a failed run again,
hand it to a healthy worker, answer a stuck wait, resume the Curator its breaker paused, mark a notice read, write
a finding, give a queued run of the project another priority (`evo-agents worker ops priority RUN LEVEL`, LEVEL one of
`urgent`, `high`, `medium`, `low`: the order a worker claims its queue in; 409 for a run that is not queued), or hand
a stalled plan of the batch again to the entry agent of the default system (`evo-agents worker ops plan-dispatch
PLAN`). `plan-dispatch` does what `POST .../plans/{plan_id}/system-dispatch` does for a person (A plan run in a
system), in the name of the system's owner, the person at the origin of the thread's work, with the same refusals:
409 while a trace of the plan has a run that has not ended, while a plan run or a step run of it is active, when it
has no pending step, and for a plan the Curator made; a plan that is no `plan.stalled` item of the batch gets 404.
Each action posts a `Decision:` line in the thread, writes an audit row (`ops.priority`, `ops.plan_dispatch`, and
`run.dispatch_system` for the dispatch itself) and marks the items it handled `handled_by` orchestrator. It may also
reassign the work to an agent of the system and ask the owner at most one decision a batch.
It never decides for the owner what is theirs: scope, spending over the cap, or what cannot be undone without a backup.

Decisions of reach. In a project whose default system has ops on (not paused), a decision a chat, plan or author run
asks with `--owner-only reach`, and a credential request the hub cannot answer itself, go to the ops queue first: the
decision opens and shows in the Inbox, but the hub holds its notification to the owner while the `decision.opened`
item waits in a batch. The Orchestrator does the step with the owner's rights where it has them, then answers with
`evo-agents worker ops answer-decision DECISION --option KEY --reason TEXT` (or `--text TEXT`): the decision keeps
`answered_via` `orchestrator`, the thread gets its `Decision:` line, the audit log `ops.answer_decision` and
`decision.answer ... by=orchestrator`, and the owner a notice; `evo-agents hub decision reverse DECISION --option KEY`
reverses it as it does the autopilot's. What it cannot do goes into its one `triage ask-owner` of the batch, and the
hub then notifies the owner of each held decision still open; the same happens when the batch settles. A decision of
another reason never waits for the Orchestrator (`answer-decision` refuses it, 409), nor does a decision of an ops
run, nor any decision of a project whose ops are off or paused: the owner is notified at once, as before.

Cap, breaker and digest. `limits.ops_daily_usd` caps what the runs of the ops threads spend in 24 hours. At the cap
the hub opens no thread: the batch stays `ready`, and the project's owner gets one `ops_cap` notice a day. When the
runs of 2 batches in a row fail because of the agent (not the machine), the hub pauses the system's ops itself and
sends the owner an `ops_paused` notice; `evo-agents hub system ops resume SLUG` resumes them. Once a day the owner
gets an `ops_digest` notice: what tier 0 and the Orchestrator handled since the last one, and what waits on a person
and why. A day with nothing sends none.

Turning ops off. Set `ops.enabled` to false in the spec (or switch it off on the system's Ops tab). The hub then
reads none of the project's operations events: tier 0 does not run either, and each event waits on a person in the
Inbox. Turned on again, the queue starts at the newest event and never reads what happened while it was off. Pausing
is the short-term form: the queue keeps gathering and tier 0 keeps working, but no thread opens until someone
resumes. A project with no default system has no ops at all.

`GET .../ops` also gives `spent_usd`, what the ops threads queued in the last 24 hours spent. Each batch of
`GET .../ops/batches` gives `recurring` and `thread`, the web path of its ops thread (null before it opens). In the
Inbox, `GET /v1/me/notifications` gives each notification an `ops` field when a batch of the ops queue holds it:
`batch_id`, `state` (`open` while it gathers, `ready` until its thread opens, `running` after) and `thread`. A
notification with `ops` null waits on a person. `?handler=ops` lists only the ones the Orchestrator holds and
`?handler=person` only the others.

In the web, the Systems page (`/p/<project>/systems`) tags the default system Default and gives an admin Set as
default on each other system; a project with systems and no default shows a banner, since nothing handles its
operations events. The Ops tab of a system (`?mode=ops`) shows whether ops are on, what the queue holds, what the
threads spent against the cap, the settings (`ops.enabled`, `debounce_minutes`, `max_items`, `ops_daily_usd`, saved
as the next revision of the system by an admin), Pause and Resume, and the recent batches with a link to each thread.
A banner shows only when ops are paused or at the cap. The Inbox has a Handled by filter (Anyone, Orchestrator,
Waits on a person), and a row the Orchestrator holds says so, with a link to its thread once it opened.

Tier 0 is what the hub does by itself, with no model, in the same pass. A chat or task run that failed because of its
machine (`checkout`, `worker_stopped`, `lease_lost`, `network`, `hub_5xx`, `account_auth`) is handed again once: the
hub says the mention again in the run's thread, or queues the task's next attempt for its plugin. It waits for a
heartbeat after the failure that says the worker has enough free disk and the run's runtime logged in, or for another
online worker of the same member and pool that does. A run whose work was handed again before and a run of a step,
plan or author are not handed again and stay in their batch; a run an Orchestrator answered in a thread of rule
`failed` is not handed again either, and its item leaves the batch. Unread notices whose work is done are marked read: `run_failed` once the run was done again or its plan is
completed, `curator_paused` once no schedule of the project is paused and a night-shift run ended done.

The hub checks a spec before it stores it. Errors are an unknown key, an edge whose ends do not fit its kind, a node or
an edge that is not there, a second entry, curator or orchestrator, and a profile or a named graph the project does
not have. A deleted profile, a version the profile never had, and a profile that is already the entry agent of
another system are errors too. A pinned version older than the profile's latest is a warning, and so is an entry that
interacts with no agent. Each problem has `level`, `path`, `message` and the `node` id or `edge` index it is about,
so the web can show it there. A spec with an error is refused with 422 and the problems as `detail`, and nothing is
written. An agent or orchestrator node that names no version is pinned at its profile's latest when the spec is
stored. The API shows each pin with the profile's `latest_version` next to it.

A chat run of an entry agent takes the version its system pins: the run's `profile_version` is that version, and the
hub reads the run's rules from `agent_profile_versions`, as for every run. A profile in no system runs as before.

| Route | Command | Who |
| --- | --- | --- |
| `GET /v1/projects/{p}/systems` | `hub system list` | a member |
| `GET .../systems/{slug}` (`?revision=N`), its spec, pins and problems now | `hub system show SLUG [--revision N]` | a member |
| `GET .../systems/{slug}/revisions`, the newest first | | a member |
| `GET .../systems/{slug}`, written as YAML | `hub system export SLUG [-o FILE]` | a member |
| `POST .../systems/validate` `{spec, slug}`, written nowhere | `hub system validate FILE` | a member |
| `PUT .../systems/{slug}` `{spec, if_revision}` | `hub system put FILE [--slug S] [--if-revision N]` | an admin of the project |
| `DELETE .../systems/{slug}` | `hub system delete SLUG` | an admin of the project |
| `GET /v1/projects/{p}/default-system` | `hub system default` | a member |
| `PUT /v1/projects/{p}/default-system` `{slug}` | `hub system default SLUG` | an admin of the project |
| `GET .../systems/{slug}/ops` | `hub system ops show SLUG` | a member |
| `POST .../systems/{slug}/ops/pause` `{reason}`, `.../ops/resume` | `hub system ops pause\|resume SLUG` | an admin of the project |
| `GET .../systems/{slug}/ops/batches` (`?state=&limit=`) | `hub system ops batches SLUG [--state S]` | a member |

`PUT` without `if_revision` (or 0) creates the system and is 409 when it exists. With it, the spec replaces that
revision, or the hub answers 409 `revision_conflict` with the system as it holds it now. A spec the hub already holds
adds no revision (`changed: false`). `export` writes the revision it read in a `# if_revision: N` line, which `put`
takes when `--if-revision` is not given, so a change someone made in the meantime is refused, not lost. The slug
`validate` is reserved. The audit rows `system.create`, `system.update`, `system.delete`, `system.default`,
`system.ops-pause` and `system.ops-resume` name `<project> system=<slug> revision=<n>`. For example:

```sh
evo-agents hub system export support --project northwind -o support.yaml
evo-agents hub system validate support.yaml --project northwind
evo-agents hub system put support.yaml --project northwind
```

```yaml
schema: evo-agent-system/1
slug: support
name: Northwind support
nodes:
- {id: in, kind: entry, position: {x: 0, y: 0}}
- {id: triage, kind: agent, profile: lumen-triage, version: 3, position: {x: 240, y: 0}}
- {id: docs, kind: kg, graph: default, position: {x: 480, y: 0}}
edges:
- {from: in, to: triage, kind: interacts, description: every question}
- {from: triage, to: docs, kind: uses_kg, description: product docs}
```

### Designing a system with @builder

The designer has a chat with @builder (plan multi-agent-systems, criterion a11) in a project that enabled the core
plugin builder (`docs/plugins.md`, Builder). A member describes the whole system or a change of it, and @builder
answers with an explanation and a proposal of kind `system`: the system's slug, the whole spec it would have, and the
agent profiles and named graphs it needs that the project does not have yet. The hub checks the spec as
`PUT .../systems/{slug}` does, with those counted as made, and keeps the proposal pending. The designer polls
`GET /v1/x/builder/{project}/proposals/waiting?kind=system` and shows the newest proposal of the system on the canvas:
added nodes and edges faded and dashed, removed ones faded and struck. Accepting it is the proposal's approval, which
only an admin of the project may give: the hub makes the profiles at version 1 and the graphs, then writes the spec as
the system's next revision, while the system is still at the revision the proposal saw. Discarding rejects it and
changes nothing. Rolling the proposal back writes the revision before again, or deletes a system it made; the
profiles and graphs it made stay.

### What an agent of a system knows

The prompt of a chat run of a system's agent has a System section (`evo_agents/hub/system/context.py`), after the
rules and within its own budget of 4 KiB (`system_context.SYSTEM_BYTES`): the system's name and purpose, the agents
it hands work to along its `interacts` edges and who hands it work, each with its @handle and the edge's description,
the graphs of its `uses_kg` edges, and the Orchestrator it escalates to, with the command `evo-agents worker escalate`
(an ask of the Orchestrator would spend a hop, an escalation adds none). The `kg_*` tools of such a run read those
graphs when the call names no graph (the graph's name when it is one, else `system:<slug>`, their union; a
query's span carries that name, so a single graph's queries count for its kg node); an agent with a `uses_kg` edge to `default` reads
the project's default as before. A run finds its system through its trace, then as the entry agent of a system, then
through the latest trace of its chat; a profile in several systems takes the system of the running chat.

### Traces

A task run a plugin dispatches opens a trace too, when a `feeds` edge of the system leads to its agent: the trace has no
chat, takes the run's title, and its first span comes from that service. A dispatch whose `follows` names an earlier task run
of the same plugin in the project joins the trace of that run instead, from that run's agent. An agent no service feeds runs
its tasks without a trace.

A person's message that wakes a system's entry agent opens a trace, in any chat, a Home direct chat included
(`evo_agents/hub/server/systems/service/traces.py`, tables `system_traces`, `system_spans` and `agent_ask_briefs` of migration
0218, `evo_agents/hub/tables/areas/traces.py`). Every run the entry agent's run hands work to, by an ask or a mention, and
every run those hand on, joins it: the hub follows `runs.spawned_by_run_id` and the run of the message that woke each
run. A run that goes on in its session (a parked run resumed, an inbox untaken) gets a span of its own marked
`evo.resume_of_run_id`; it counts on its node and crosses no edge.

Each span is named as OpenTelemetry GenAI names them: `invoke_agent` for a turn of an agent, `execute_tool` for an
ask (`agent_ask`), a mention (`chat_mention`), a forward (`agent_forward`) or a knowledge graph query (`kg_*`). Its
attributes are `gen_ai.*` (`gen_ai.operation.name`, `gen_ai.agent.name`, `gen_ai.conversation.id`,
`gen_ai.tool.name`, `gen_ai.data_source.id`) and `evo.*` (`evo.child_run_id`, `evo.brief_fields`,
`evo.forwarded_run_id`). A span holds no content: it names the message (`message_id`) and the run, and the API reads
time, state, runtime, tokens and cost from the run when it is asked.

How to read a trace: the first `invoke_agent` span comes from node `entry` (`from_node`) and has no parent. Each
`execute_tool` span runs under the turn that called it and names the node it went to (`to_node`); the `invoke_agent`
span of the run it handed runs under that turn too, with `from_node` the asking node. `status` is `running`, `ok`,
`error` or `refused`; a refused span says why in `reason`. `run_state` is the state of the span's run now (`running`,
`waiting`, `parked`, `done`...), null for a tool span: the web's Observe mode tells a working node from a waiting one by
it.

`off_design` marks an edge the spec lacks: an ask or a mention from one node to another with no `interacts` edge
between them, and every span of an agent the spec does not name, which shows as an external node `@handle`. An ask off
the asker's edges is refused unless it gives `--reason`, which the span keeps; a mention off the edges still runs and
is recorded off design with no reason. Only the agents of a system meet this rule. The metrics count, per node and per
edge, the spans, the errors, the spans off design, the p50 and last seconds, the tokens and the cost.

A trace follows its chats' audience: a member of the system's project reads it when they may read the chat that
opened it or its work chat (Work chats). A span
of a run of another project shows its node, edge, state and `gen_ai.*` attributes to everyone who reads the trace,
and its message, reason and other attributes only to those with a grant on that project (`content_withheld`).

| Route | What | Who |
| --- | --- | --- |
| `GET /v1/projects/{p}/systems/{slug}/traces` (`?limit=50&before=ID`) | the traces, the newest first | a member who reads the chat |
| `GET .../systems/{slug}/traces/{id}` | a trace, its spans, metrics and timeline | the same |
| `GET .../systems/{slug}/work/summary` (`?hours=24`) | the numbers of the work of the last N hours | the same |
| `GET .../systems/{slug}/metrics` (`?limit=50`) | metrics of the latest traces | the same |
| `GET .../systems/{slug}/metrics/traces` (`?days=30`) | the numbers of each trace of the last N days and their spread | the same |
| `GET .../systems/{slug}/traces/stream` (`?after=TIME`) | SSE: a `trace` event each time a trace moves, `end` when access ends | the same |

The stream wakes on the hub's one LISTEN (channel `evo_system_traces`, the system's id). A span written wakes it, and
so does a move of the work that writes no span: `work set`, or a change of the work card (`system_traces.touch` sets
the trace's `last_at` and notifies).

Each trace in the list and the detail also carries its work (The work card): `work_chat_id` (null for a
trace with no hand-off), `title`, `goal` and `done_when` (what the entry agent set with `work set`; `title` falls back
to the first line of the trace's first message), `status`, `agent` and `waiting`, as on the card.

The detail carries its `timeline` too (`evo_agents/hub/server/systems/service/observe.py`), which the Observe page draws: a lane
per run of the trace (each `invoke_agent` span with a run), cut into segments from the run's own times (`queued`
until a worker took it, `running`, `parked` from `parked_at` to its end, `waiting` from `waiting_since` while the
worker holds it; a segment still going has no `ended_at`), and the `marks`, the decisions of the trace that ask a
person (as for `needs_person`), when each was asked and answered.

`GET .../systems/{slug}/work/summary?hours=N` (1 to 720, 24 by default) counts the work the caller may read that
moved in the last N hours or has a run still active, at most 2000 traces: `open` (running or needing a person),
`needs_person`, `failed`, `done`, `closed_p50_seconds` (the median from start to last move of the work done in the
window), `usd` (as the budget counts it, spawned runs included) and `withheld`. It reads only.

### Spread of the traces

`GET .../systems/{slug}/metrics/traces?days=N` (1 to 365, 30 by default) reads the traces of the system that started
in the last N days and the caller may read, at most 2000, the newest first (`truncated` says the window held more,
`withheld` how many the caller may not read). It changes nothing: the budget, the hops, the loop rule and off_design
work as before. The code is `evo_agents/hub/server/systems/repository/stats.py`, with `system_context.trace_row` and
`distribution`. Each trace has:

| Field | What |
| --- | --- |
| `usd`, `runs` | its runs and the runs their tree spawned (`spawned_by_run_id`) and their cost, as the budget counts them (`system_traces.usage`) |
| `max_hop` | the deepest hop of those runs (hops have no limit) |
| `trace_usd`, `trace_runs` | the limits of the revision the trace ran under |
| `over_usd` | `usd` minus `trace_usd` when positive, else null |
| `budget_refusals` | asks and mentions refused by the budget. The refusal is the span's reason. If the asking agent also gave `--reason`, the span keeps it in `evo.agent_reason`. Earlier spans without a recorded budget refusal are not counted. |
| `loop_threads`, `idle_threads`, `rounds_threads` | the Orchestrator threads opened on it by those rules |
| `edges` | attempts to cross each edge, the number off design and their ratio. A refusal uses the trace revision's spec when available. Without the spec, the stored off-design flag stands. |
| `open` | a turn of it is still running |

`summary` gives, over those traces, p50, p95 and max of `usd`, `runs` and `max_hop` (interpolated between the two
nearest ranks), how many passed `trace_usd` and by how much at most, the refusals and threads in all, and the
off-design ratio of each edge. `hub system metrics` prints it for one system, or for every system of the project
when no slug is given; `--traces` adds a line for each trace, `--json` prints what the hub answered (a list, one
item a system). A deleted system is left out of that list; name its slug to read its traces.

```sh
evo-agents hub system metrics --project northwind --days 30
evo-agents hub system metrics support --project northwind --days 7 --traces
```

### Budget of a trace

`limits.trace_runs` and `limits.trace_usd` cap a trace when a spec sets them: its runs, counted through
`spawned_by_run_id`, and their cost; 0, the default of each (`system_spec.UNLIMITED_RUNS`, `UNLIMITED_USD`), leaves it
uncapped. Past either, the next ask or mention of the trace is refused with the limit it passed, and a `refused`
span says so.

### A plan run in a system

A writer of the project can hand a whole plan to an agent system instead of queueing a plan run on a worker
(`evo_agents/hub/server/plan_systems/`). `POST /v1/projects/{p}/plans/{plan_id}/system-dispatch` takes `{system}`, the
slug of a system of the project, and does what the member would do by hand: it writes their own message in their direct
chat with the system's entry agent (the chat is made when there is none). The message names the plan, its revision, its
page on the web and its pending steps (each with its key, title and the steps it depends on, as many as fit, then "and N
more: see plan_show"), and says how to run it: read the plan with plan_show, take the pending steps in the order
`depends_on` allows, hand each step to the system's agents along its `interacts` edges with a brief (the goal, the repo,
the criteria, the verify command and when it is done), marking it `in_progress` with plan_step as it hands it so the
plan's page shows it moving, mark a step done with plan_step and its evidence once its verify passes (one that comes
back unfinished goes back to `pending`), ask the person about any decision it may not take itself, and report which
steps are done and which are left when it stops. The message is delivered as a typed one, so it wakes the entry agent
and opens a trace at the system's revision now (Traces); the names its text mentions are not read as mentions, so it
hands work to the entry agent alone. The trace then records the plan's id and revision (`system_traces.plan_id` and
`plan_revision`, migration 0237; null for a trace a typed message opened), and the audit row `run.dispatch_system` names
`<project>/<plan> run:<id> system:<slug> trace:<id>`. The answer (201) is `{system, system_revision, trace_id, plan_id,
plan_revision, chat_id, message_id, run_id}`, `run_id` being the entry agent's run the message woke.

The dispatch is refused with 403 without the writer role, 404 for a plan the caller cannot read, 422 for a system
the project does not have, and 409 for a plan the Curator made (the night shift alone runs it), a system with no
entry agent, a plan with an active plan run or step run, a plan a trace still runs, a plan with no pending step, and
a message the entry agent took no run for or whose run opened no trace of the system (its refusal named). A refusal
writes nothing: the message, the chat it would have opened and the run roll back with it.

The 409 holds both ways. A system dispatch takes the plan's dispatch lock before it reads the plan's active runs, as a
plan run and a step run do, so two dispatches at once, or a dispatch and a plan run, give one trace or one run. While
a run of a trace of the plan is queued, running, waiting or parked, a plan run, a step run and a rerun of the plan get
409 naming the trace, its system and the run (`plan X is run by system S in trace #N, whose run #R is running`), and
`GET .../plans/{plan_id}/ready-steps` answers the trace as `trace` (`{id, system, run_id, state}`, the latest active
run) next to `plan_run`, with no step ready. `GET .../plans` answers the same `trace` on each plan a trace runs
(`system_traces.plan_traces`), since the trace's runs are chat runs, which name no plan: the plans list shows it as
a badge linked to the trace in the system's Observe, and reads the list every 5 seconds while one is there. Once
every run of the trace has ended, the plan is free again.

The trace is a trace like any other: its budget (`limits.trace_runs` and `limits.trace_usd`, Budget of a trace) still
applies, so a plan with many steps can pass it, and then the next hand-off of the trace is refused. The web's Run plan
dialog says how many runs the pending steps may need (about two a step) against `trace_runs`. A run of the trace marks
steps as any agent run does, with the MCP tool plan_step, which writes under the role of the run's owner: the member
who dispatched the plan, a writer. On the plan's page a banner names the system, the state of the trace's active run
and the steps done, with a link to the trace in the system's Observe.

On the command line `evo-agents hub run plan PLAN --system SLUG` sends the dispatch and prints the trace, the entry
agent's run and a link to the chat; `--json` prints the hub's answer. The system decides how its agents run, so
`--system` goes with none of the options of a plan run (`--runtime`, `--model`, `--mode`, `--timeout-h`,
`--session-per-step`, `--browser`, `--identity`, `--account`, `--agent`, `--as-me`), and the command refuses them
before it asks the hub.

```sh
evo-agents hub run plan rollout --system support --project northwind
```

#### The remembered choice of Run plan

The web's Run plan dialog has a Where it runs choice, on a worker or in a system, and opens on the member's last
choice in the project, which the hub keeps (`evo_agents/hub/server/plan_run_choice/`, table `plan_run_choices` of
migration 0238, one row a member and project). `GET /v1/projects/{p}/plan-run-choice` reads the caller's own choice
(a grant on the project), and `PUT` replaces it (the writer role); no one reads or writes another member's. The fields
remembered are `target` (`worker` or `system`), `system` (the slug, given when and only when the target is `system`),
`agent`, `runtime`, `model`, `mode`, `timeout_h` and `session_per_step`. The hub never keeps `as_me`, browser
identities or an account: a body that names one is refused with 422. A member who saved none gets the defaults with
`saved: false`.

A choice is checked against the project each time it is read. A field that names what can no longer be used goes back
to its default and is listed in `defaulted`: `system` for a system deleted or without an entry agent (the target is
then `worker`), `agent` for an agent deleted or not allowed in the project, `runtime` for a runtime the project does
not register or the agent does not allow, `model` for a model the agent does not allow, and `mode` or `timeout_h` for
a value the hub no longer takes. A dispatch still checks everything again. The command line neither reads nor writes
the choice: `hub run plan` takes only what its options say.

### Work chats

The first hand-off of a trace opens its work chat: one group chat of kind `work` (`chats.WORK`), where the agents the
trace's work goes to answer, each in a thread of its own (`evo_agents/hub/server/work_chats/`, migration 0234). A
hand-off is an agent's ask (Agents across projects), an escalation, or any other thread of the Orchestrator about a
run of the trace (The Orchestrator). A person's mention, in a direct chat (Home), of an agent of a system that the
chat does not have opens one too: the work goes to the entry agent, whose run opens the trace, and the message is
copied onto the work chat's main line (Direct chats). `system_traces.work_chat_id` names the chat; a trace with no
hand-off has none. An advisory lock per trace, under which that column is read again, makes concurrent hand-offs open one chat. Its title
is "Work: " and the start of the trace's first message.

Its creator is the person who opened the trace, who gets no `chat_added` notice. The hub puts in it the coordinator
(the system's entry agent) and each agent the work goes to, as its other flows put agents (`chats.service.members.put_agent`,
sharing nothing), and the person at the origin of the work. Everywhere the hub tells chats apart by kind, a work chat
counts as a group chat: mentions, replies, bridges, summaries.

An ask puts its question, as a message of the asking agent, in the thread of the agent asked when it has one in the
work chat, so its session, worktree and branch go on; else on the main line, where it starts that thread. Asking the
same agent again goes back to that thread: to the run's inbox while it runs, to its session once it ended. An ask whose
brief names a plan step (`--ref plan:<id>/step:<step>`, or `--ref step:<step>` beside one `plan:<id>`) goes to the
thread of the agent's latest run whose brief names that step, else starts a thread of its own: each step runs in a
session of its own, so independent steps take the free slots of the agent's pool at once, and asks of the same step
keep its session. The hub's
lines about the ask (asked, answered, refused, gave no answer, withheld, escalated) go in the work chat, in the thread
of the agent asked when there is one. The asking run parks and resumes with the answer as before; the hop limit, the
budget, the edges, the reason, the brief and the forward are the same.

The coordinator keeps one session: the thread of the trace's first message, in the chat that opened the trace. Its
final answer stays there. When the coordinator is asked, the question goes on the work chat's main line and a copy of
it into that thread, which takes the work. What the coordinator writes in that thread is copied onto the work chat's
main line, and a message of the person who opened the trace on that main line that mentions no agent goes to the
coordinator's session as a copy in that thread; another person is told to mention the agent the message is for. A copy
names the message it copies (`chat_messages.copied_from_id`) and hands no work. The coordinator's words are copied only
while every project of its chat is one of the work chat's too, so a label never reaches a chat with a wider audience.

An ask goes to the origin person's direct chat with the agent, as an ask outside a system does, and a line of the hub
in the work chat names the agent, its project and the run, when the agent is of another project than the system's,
when it would put more than `chats.MAX_AGENTS` agents (10) in the chat, or when a member does not clear the label it
would give the chat.

Schema 0234 adds `system_traces.work_chat_id`, `chat_messages.copied_from_id` and `decisions.awaits_run_id` (the run
asked whose end answers the wait of an ask, so two asks that reach one session are both answered), all null for
everything before and set to null when what they name is deleted, and lets `chats.kind` be `work`. Going back makes
every work chat a group chat and drops the three columns.

### The work card

When a trace's work chat opens, the hub posts one message of its own in the root thread, the thread of the trace's
first message, in the chat that opened it (`evo_agents/hub/server/work_cards/`, `work_status.py`, migration 0235).
Its text is "Work card: " and the title; every read of it in the chat API carries the card as its `work` part
(`GroupMessage.work`, null on every other message). `system_traces.card_message_id` names that message. The card is
derived from the trace's runs, decisions and Orchestrator threads, with no model call:

- `status`, the first that holds: `needs_person` (a decision of a run of the trace, in the system's project, asks a
  person and is open; a wait asks nobody), `failed` (the coordinator's latest run of the trace failed or was lost, or a
  thread of rule `failed` of the Orchestrator about the trace has no outcome and is open), `running` (a run of the
  trace is active),
  `done`.
- `agent`: the handle of the latest run of the trace at work; `waiting`, what the work waits for, the first that holds:
  `{kind: "decision", decision_id, login, question}`, `{kind: "person", run_id, agent}` (a run a person drives or
  reviews), `{kind: "run", run_id, agent}` (the run an open wait awaits); else null.
- `title`, `goal`, `done_when`: what the entry agent set; `outcome`, `met` or `not_met` as the entry agent recorded
  it against the done-when before its final answer (null when it recorded none, and a `not_met` someone marked
  handled reads null), and `left`, what it named as still to do (a merge, a credential, a person's answer), null for
  nothing; `handled_by` (the login) and `handled_at`, who marked the work handled and when, null until someone does.
  `status` keeps its four values: the outcome is a field of its own. `system` `{id, slug, name, project}`; `coordinator`, the
  handle of the system's entry agent; `trace_id`, `chat_id`,
  `message_id` (the trace's first message), `work_chat_id`.
- `asks`: each ask, escalation and reassignment of the trace, `{kind: ask|escalate|reassign, from_agent, agent, brief,
  status, run_id, usd, thread: {chat_id, root_id}}`, `brief` the goal of its brief.
- `decisions`: the Orchestrator's threads about the trace `{kind: "orchestrator", id, rule, outcome, state, run_id, at}`
  and the decisions that ask a person `{kind: "person", id, question, state, answer, asked_of, run_id, at}`, oldest
  first.
- `runs`, `usd`, `hop`, `max_hops` (null: hops have no limit), `trace_runs` and `trace_usd` (the limits of the trace's
  revision, 0 for none);
  `started_at`, `ended_at` (null while a run is active or a person is asked) and `seconds`.

A move that changes what the card shows (a run of the trace moving, a decision of one asked or answered, `work set`,
Mark as handled)
writes a `message_changed` event for the card's message in the root chat, so the chat's streams read it again. It is a
chat event, woken through the hub's LISTEN as every chat event is, and needs no event bus.
`system_traces.card_state` keeps a key of what the card last showed, so a move that changes nothing on it writes none.

The entry agent names the work with `evo-agents worker work set --title --goal --done-when` and records its outcome
with `--outcome met|not_met --left TEXT` (`POST /v1/worker/runs/{id}/work`, the hub runtime's tool `work_set`,
`docs/workers.md`, The work of a trace): 409 for a run in no trace with a work chat, 403 for another agent, audited as
`work.set`. An outcome given clears a mark of Mark as handled and replaces `left` (null when `--left` is not given).
The System section of the entry agent's prompt says that hand-offs open a work chat, to use `work set`, to record the
outcome before its final answer with what is left when the done-when is not met, and that its final answer goes in
the root thread.

Mark as handled: a member of the work chat with the writer role on the trace's project marks the work handled with
`POST /v1/chats/{id}/work/handled`, for a `not_met` outcome whose rest someone took on. The hub stores who and when on
the trace, refreshes the card, answers with it and audits `work.handled` (target `trace:ID chat:ID`); the work no
longer reads `not_met` until the entry agent records an outcome again.

In a work chat, the hub's lines "@A asked @B ... (run #N)" and "@B answered (run #N)" name the message they repeat:
the chat API's messages carry `repeats`, the id of the question or of the answer in the same work chat, so a client
can fold the copy into it. `repeats` is null on every other message, on the hub's lines in any other chat and on the
lines written before schema 0270.

| Route | What | Who |
| --- | --- | --- |
| `GET /v1/chats/{id}/work` | the card of the trace whose work chat this is | a member of the work chat (404 to anyone else and for a chat that is no work chat, 403 to a member who no longer clears its label) |
| `POST /v1/chats/{id}/work/handled` | Mark as handled: the card, with `handled_by` and `handled_at` set | a member of the work chat with the writer role on the trace's project (404 to anyone else and for a chat that is no work chat, 403 to a reader or a member who no longer clears its label) |

In the list of chats, a work chat's summary carries `work` `{trace_id, system: {id, slug, name, project}, title, status,
agent, waiting, coordinator, outcome, left}`, null for every other chat.

Schema 0235 adds the nullable `system_traces.title`, `goal`, `done_when`, `card_message_id` (set to null when the
message is deleted) and `card_state`. Going back drops them.

Schema 0270 adds the nullable `system_traces.outcome` (`met` or `not_met`), `outcome_left`, `handled_by` (set to null
when the person is deleted) and `handled_at`, and `chat_messages.repeats_id` (set to null when the message repeated is
deleted), with no backfill. Going back drops them.

### Operations events

The hub writes five kinds into a project's `hub_events` (`evo_agents/hub/server/ops/repository/events.py`, plan hub-steward), each in the
transaction that made what it tells of: `run.ended` when a run of the project comes to be failed or lost
(`run_id`, `run_kind`, `state`, `failure_cause`, `worker_id`), `run.parked` when one is parked, `decision.opened` when
a run asks a person a decision (`decision_id`, `category`, `run_id`, `asked_of`; a run that only waits, and a quiet
credential request, write none), `curator.paused` when the circuit breaker pauses the night shift (`reason`,
`cause_class`, `schedule_ids`, `run_ids`, `reverts`), and `worker.health` when the health a worker's heartbeat reports
changes state (`worker_id`, `disk` low under the reserve its daemon says, 20 GB free when it says none, and ok again
only over the reserve and its headroom, the `headroom_gb` it says or else the larger of 5 GB and a quarter of the
reserve, keeping the band it had in between, so free disk that hovers at the reserve writes nothing (`disk_band`, the
band kept in the stored report as `disk.band`); `disk_free_pct`, `logins`), once for each project the worker serves. A login `leased` (the worker's runs of that
runtime authenticate with the hub's lease) is no item of the ops queue, and a worker with it counts as logged in when
tier 0 hands work again. Nor is any other login of a runtime no run of the project on that worker depends on
(`ops_queue.idle_logins`): one the worker does not offer (codex taken off a machine with no login of it), and one the
hub has an account to lease its runs, whether or not one ran there yet. On a node of an agent's pool that is a model
account of the agent's account pool (an env account of a model variable, or a provider account); on any worker, an
env secret bound to the project that reaches it, but a model variable or a provider account only off an agent's node;
and an account a run there took in the last 7 days. The batch checks again as it closes: a `worker.health` item whose
causes are all logins that are idle by then (an account pool given to the agent, a secret bound, a run leased there
since) is handled as `recovered`, as is a `run.ended` item whose run came back. The variables that log each runtime in
are `ops_queue.LEASE_VARS`: claude-code `CLAUDE_CODE_OAUTH_TOKEN` and `ANTHROPIC_API_KEY`, codex `OPENAI_API_KEY`,
opencode the keys of its providers (`ZHIPU_API_KEY`, `ZAI_API_KEY`, `OPENROUTER_API_KEY`, `ANTHROPIC_API_KEY`,
`OPENAI_API_KEY`); a provider account, reached through the gateway, logs every runtime of the gateway in. Payloads
carry ids and states alone, never an error, a question or a reason. No plugin takes these kinds (they are not in
`EVENT_KINDS`, `docs/plugins.md`) and they queue no tick of the Loop. Schema 0239 adds the nullable
`workers.health`; going back drops it.

### Hub runtime

An agent whose profile has `runs_on: hub` needs no worker and no pool: the hub answers for it in chat through its
model gateway (Model gateway). The code is `evo_agents/hub/server/hub_runtime/core.py` and `tools.py`.

A mention, a reply in its thread, an ask or an escalation queues a chat run of runtime `hub`, as it would queue one
for a worker. In the same transaction the hub defers the job `hub.hub_turn`, which the procrastinate worker of the hub
runs (the `worker` service of the compose file) on its queue `hub`, up to four turns at a time beside the jobs of
the queue `default`. The job holds the run as a worker would: queued, leased, running. So
asks, mentions, parking and waking, `spawned_by_run_id`, cost, the run lists and triage work as they do for worker
runs. A run of the hub runtime appears with runtime `hub` and no worker. When the job dies, the lease reaper ends the
run once its lease runs out, 180 seconds plus 120.

One turn goes like this:

1. The model is the run's model: the first model of the profile's model axis, which `chats.service.runs` picks when the run
   queues. The turn reaches it through the provider accounts the run may use (the account pool of the agent, as for
   a run on the gateway). The hub makes a gateway key for the turn alone, bound to those accounts' connections, and
   revokes it when the turn ends.
2. The prompt is the one a worker's chat run gets: the same rules, the snapshot of the chat and the System section.
   The profile's instructions and a short "On the hub" section come before it, and the messages of the run's inbox
   come after it.
3. The model calls tools for at most 8 rounds and 180 seconds. A message that reaches the inbox meanwhile joins
   before the next round.
   Once `agent_answer` has recorded the outcome, the next request carries no tools, so that round is the final answer
   and the turn cannot spend its rounds recording the same outcome again. A refused `agent_answer` keeps the tools.
   Each round writes to the run's events what a worker's run writes, of the same kinds (`docs/workers.md`, Event
   kinds), so `GET .../runs/{id}/stream` shows the turn as it goes: the answer's text as `agent_message_chunk` events
   of at most 16 KiB of text each, cut at a paragraph where one is near, a `tool_call` for each call and a
   `tool_call_update` with its result, and one `usage_update` with the round's tokens. A few events a round, masked
   as the reply is (`evo_agents/hub/server/hub_runtime/events.py`).
4. The model's last answer without a tool call is the agent's reply in the thread, masked as a worker's reply is
   (`mask_values`, then the run's leased values).
5. The turn's tokens and the key's cost, as the gateway counts it, go to `run_spend`, to `runs.usage` (under
   `gateway`, with `total_cost_usd`) and to the attributes of the run's `invoke_agent` span: `gen_ai.request.model`,
   `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens` and `evo.cost_usd`.
6. A round whose tools asked an agent or escalated ends the turn, as the agent of a worker ends its turn after the
   command, so the answer never reaches a turn that goes on without it. A run that asked an agent parks until the
   answer wakes it in a new run. Any other run ends done. A follow-up in the thread wakes the agent in a new run of
   the same session, as for a worker.

The tools do what the worker's commands do, through the same code:

| Tool | Worker command it stands for |
| --- | --- |
| `kg_search` | the `kg_search` MCP tool, through the agent sink |
| `chat_post` | `evo-agents worker chat post` |
| `interactive_answer` | `evo-agents worker chat post --interactive`, with the same size limit, CSP and bridge |
| `agent_ask` | `evo-agents worker agent ask`, with the same brief, friction off the edges and trace budget |
| `agent_forward` | `evo-agents worker agent forward` |
| `escalate` | `evo-agents worker escalate` |
| `orchestrator_answer`, `orchestrator_reassign`, `orchestrator_ask_owner` | `evo-agents worker triage answer`, `triage reassign`, `triage ask-owner` |
| `ops_action` (`action`: `rerun`, `redeliver`, `answer_wait`, `answer_decision`, `curator_resume`, `read`, `finding`, `priority`, `plan_dispatch`), in an ops thread only | `evo-agents worker ops rerun`, `redeliver`, `answer-wait`, `answer-decision`, `curator-resume`, `read`, `finding`, `priority`, `plan-dispatch` |
| `memory_write` | a memory of the project, under the rules of `memory_write` |
| `skill_read` (`skill`, `file`), when the turn lists a skill | `hub skills sync`, then the runtime's Skill tool |

A tool that is refused answers the model with the reason, and the turn goes on. Repos, branches, pull requests and
shell commands are not on the hub, so the agent says what it cannot do.

Skills of a hub agent: the turn lists the skills the run's owner reads on the hub (the global ones of an audience
the owner is in, and those of the run's project) that the skill axis of the agent's profile allows, ignoring case. A
project skill hides a global one of the same name. The list goes after the "On the hub" section as a section
`# Skills`: the name and description of each skill's latest version, at most 100 skills and 500 characters of
description each. The turn then gets the tool `skill_read`. Without `file` it answers the skill's `SKILL.md`, followed
by the paths of its other files. With `file` (a path inside the skill, such as `references/tone.md`) it answers that
file. The hub reads the bundle from the blob store and checks it as `hub skills publish` does. A file over 64 KiB, or
not UTF-8 text, is refused, and so is a skill the turn did not list: one outside the axis is never named to the
model and never read. Each call is a `tool_call` and a `tool_call_update` in the run's events, with `skill` and `file`
in its `rawInput`, as every tool's. An agent with no such skill (its skill axis an empty allowlist, or no skill on
the hub it may read) gets neither the section nor the tool, so its prompt and its tools stay as they were. Skills
only instruct: a skill's scripts never run on the hub.

A member's task run of such an agent (`POST .../task-runs` with `profile` naming it, Member task runs) queues with
runtime `hub` too, and the same job takes it as one turn, with no chat:

- The model, the provider accounts, the turn's gateway key, the bounds of the tool loop, the run's events, the spend
  and the data loss prevention policy are a chat turn's. The task, its input and its assets are all new to the
  provider, so they alone count and block.
- The prompt is the profile's instructions and a short "On the hub" section for a task, then the task with its input
  and the asset URIs. No inbox joins, and the turn has no tool to read an asset. The hub itself fetches up to 4 https
  assets whose path ends in `.png`, `.jpg`, `.jpeg`, `.webp` or `.gif`, each at most 5 MB from a host whose every
  address is public, and attaches them to the prompt as image content (a data URL in an `image_url` part, which the
  text DLP policy does not read); an `# Images` section says which were attached and why the others were not.
- The tools are `kg_search` and `memory_write`, the ones that need no thread, and `skill_read` with the section
  `# Skills` as a chat turn gets them; a call of another is answered as a tool the turn does not have.
- The model's last answer, masked as a reply is, becomes the run's evidence, after a line naming the run on the hub,
  which `GET .../task-runs/{task}` gives as `output`. Nothing is posted in a chat.
- A task run that takes no turn (no gateway, the daily limit of its system, no provider account), whose rounds run
  out without a final answer, or whose turn raises fails, with why as its error, since its output would be no result.

`limits.daily_usd` of a system (5 USD by default) caps what its hub agents spend in a day (UTC). The hub sums
`run_spend` of the runs of runtime `hub` queued today with a span in the system's traces. Once the sum reaches the
limit, the system's hub agents take no turn: each one replies why and its run ends. The owner of the system (who
created it) gets the notice `system_daily_cap` once a day. Worker runs do not count toward the limit and are not
stopped by it.

Without a gateway (no `EVO_HUB_GATEWAY_SECRET`), the agent replies that the hub runtime is not configured and its
run ends done. Without a provider account the run may use, the agent says why. The hub runtime adds no compose
service and no setting. The `worker` service gets the gateway settings (`EVO_HUB_GATEWAY_URL`,
`EVO_HUB_GATEWAY_SECRET`) and joins the `gateway` network, since its jobs call the gateway.

```sh
evo-agents hub agent edit lumen-helper --project northwind --runs-on hub --allow model:openrouter/auto
```

### Draft pull requests of run branches

The hub opens a draft pull request for the branch a chat run or a task run pushed (`evo_agents/hub/server/merge/service/draft_pulls.py`),
and follows it to its end; it never merges one.

- Base. The base the run's task names goes first, then the one the worker names (`base` of `POST .../chat/pulls` and
  `.../task/pulls`: the branch of origin the run's branch was made from, `worker.runner.pull_base`), then, for a
  worker that names none, whichever of the project's `default_branch` and the repo's default branch on GitHub the head
  has fewer commits beyond. A draft open into another base than the one named moves there.
- Nothing to open. The hub compares base...head on GitHub first. A branch with no commit the base lacks, or that
  changes only what a run makes beside the work (`runs.WORKER_MADE`: a `.venv`, or a link to a virtualenv), gets no
  pull request: the thread says why, and the draft open of it is closed with a comment.
- Kept. The run keeps each pull request in `runs.pulls`: repo, url, number, branch, base, head and `state`. A task's
  plugin still reads `{repo, url, number}` of each.
- Settled. On each pass of the reaper, at most 20 drafts kept open on runs queued in the last 30 days are read, each at
  most every 10 minutes, with the workers' App (`pulls.SERVER_PERMISSIONS["settle"]`). A draft merged or closed on
  GitHub is kept so. One whose head is in its base is closed with a comment naming the merged pull request that holds
  the head; one that changes only what a run makes beside the work is closed too. Once its trace ended (no run of the
  trace, or of the session for a run of no trace, still to end, the last ended 30 minutes ago), a merged pull request
  into the same base that a message or the evidence of those runs links, and that changes a file the draft changes,
  closes it with a comment naming it. Else the hub opens a thread of rule `draft` to the Orchestrator of the agent,
  once (The Orchestrator); an agent with no Orchestrator keeps its draft as it is.

### The Orchestrator

An agent with an `orchestrates` edge from the system's Orchestrator has the Orchestrator for its triage, in place of
the project's triage chat (`evo_agents/hub/server/orchestrator/service/threads.py`). The hub opens a thread to the Orchestrator in the
work chat of the run's trace (Work chats), which it opens when the trace has none, and puts the Orchestrator and the
person at the origin of the work in it. For a run of no trace, or when the work chat cannot take the Orchestrator, the
thread is in the system's ops chat, "Ops: SLUG" (`agent_systems.ops_chat_id`, migration 0221), which the hub makes the
first time with the system's creator in it, and a line in the work chat says where the thread went. The thread's
first message is the hub's. It names the rule, the agent, its run and trace, and the spans that show it, then mentions
the Orchestrator, which starts its chat run for the person at the origin at the hop of the work. The message carries
the run it is about, so the Orchestrator's run joins that trace under the run's span. `orchestrator_threads` keeps
each thread: its system, trace, agent, rule, evidence spans, chat and first message, the Orchestrator's run, the wait
of an escalation, the hop and the outcome.

A thread opens when:

| Rule | When | Once per |
| --- | --- | --- |
| `failed` | a chat run (a turn) or a run of kind step, plan or author of the agent fails | run |
| `stale` | a run of the agent stops moving while its worker heartbeats (Runs that stop moving; the project needs `triage_enabled` for this check) | run |
| `escalate` | the agent runs `evo-agents worker escalate` or the tool `escalate` (`docs/workers.md`, Escalation) | escalation |
| `loop` | the agent receives the same work for the third time in one trace: the same `goal` of a brief, or the same text once lower case, numbers and punctuation are dropped | agent and trace |
| `idle` | an open trace with a run that should move (queued, leased, running or verifying) writes no span for `limits.idle_minutes_hub` minutes (10) when all its open runs are on the hub runtime, else `limits.idle_minutes_worker` (30) | trace |
| `rounds` | a turn of the hub runtime uses its 8 rounds of tools without a final answer | run |
| `budget` | the trace refuses an ask or a mention for its budget (Budget of a trace) | trace |
| `draft` | the trace ended with a draft pull request of the agent's branch still open, which the hub cannot close for another one (Draft pull requests of run branches; migration 0242) | pull request |

The rules call no model. Loop and budget are checked when a span is written, rounds when the turn ends, and idle and
draft by the reaper on each pass (`runs.service.reaper`). A run that waits for an answer (parked or waiting) is not idle. Each check
runs in a savepoint: a thread that cannot open is logged and undoes nothing.

A thread for a run of kind step, plan or author is a triage thread too (`run_triage`), so the Orchestrator has the
frame of What a triage agent may do on its own there, whether or not the project has `triage_enabled`. In any thread
it has three more actions (`orchestrator/service/actions.py`; `docs/workers.md`, Failure triage):

- answer: an escalation's wait wakes with the answer; a thread with no wait hands it to the agent it is about.
- reassign: the work goes to another agent node of the system at the hop of the work, with the escalation's wait.
  While that wait is open, an agent whose run waits on the run that escalated, directly or through other runs, is
  refused (409): the two runs would wait on each other.
- ask-owner: a decision of category `triage` for the person at the origin of the work.

Answer and reassign hand their work in the chat of the thread, so in the work chat for a trace that has one. Each
posts a `Decision:` line in the thread and writes the audit row `orchestrator.answer`, `orchestrator.reassign` or
`orchestrator.ask_owner`, whose target names the system, the thread, the rule, the agent and the Orchestrator's run.
Answer and reassign close the thread. A thread of rule `failed` or `stale` with no outcome also closes, with none,
once a later run of its agent in the same trace ended done and the Orchestrator's run on it, if any, ended: the reaper
does it on each pass (`orchestrator.close_recovered`), posts a line of the hub that starts with `Closed:` in the
thread, and the work card reads it again, so a trace whose work went on stops showing `failed` for a thread the hub
could hand no Orchestrator run or whose Orchestrator ended without an answer. An escalation adds no hop, the trace's
budget does not refuse it, and the work the Orchestrator reassigns keeps its hop. An agent with no `orchestrates` edge
keeps the triage it had; one with only an `escalates` edge escalates to that Orchestrator and has no other thread.

The Orchestrator of a project's default system also gets the ops threads (Agent systems, Ops threads): the batches of
the project's operations events, `plan.stalled`, `run.queued_long`, `mention.refused` and a core plugin's `work.stuck`
among them. It keeps a plan
moving with `evo-agents worker ops plan-dispatch PLAN`, which hands a stalled plan again to the system's entry agent,
and orders the queue with `evo-agents worker ops priority RUN LEVEL`. Neither adds a node or a slot, and neither
decides for the owner what is theirs; `limits.ops_daily_usd` still caps what its ops threads spend.

Runs that still wait on each other (each open wait of an ask, `decisions.awaits_run_id`, points from the run that
holds it to the last run of the chain of resumed runs it awaits) are found by the reaper on each pass
(`wait_cycles.py`). It breaks each cycle once, at the run below, the one at the deepest hop: that run's wait is
answered with the last message of the run it awaits, which wakes it, and both runs get a `system` event that starts
with `Wait cycle broken:` and names the runs of the cycle.

## Cron jobs

A cron job is a schedule of a project that starts work as its owner: a message to an agent in a new thread, a run of
a plan, or a shell command. The hub keeps the jobs in Postgres (`cron_jobs`, migration 0243), with each fire of a job
in `cron_fires`.

A job has:

- a name, unique in the project, which the CLI uses to find it (lowercase letters, digits and hyphens, up to 63);
- a cron of five fields (minute, hour, day of month, month, day of week) and an IANA time zone in which the cron is
  read, so `0 9 * * 1-5` in `Asia/Ho_Chi_Minh` fires at 09:00 there on weekdays;
- one kind of work:
  - `agent`: an agent of the project, a prompt, and the chat its threads go in (none means the owner's direct chat
    with the agent);
  - `plan`: a plan of the project;
  - `command`: a shell command line, the repo of the project it runs in (none means an empty directory), and a time
    limit of 1 to 240 minutes (30 by default);
- an owner (its creator, whose account its runs use), a revision, and a pause: when, by whom and why.

`evo_agents.hub.cron` is the single helper for reading a cron, checking its zone and finding its next fire, using
croniter. The hub refuses with 422 and the reason:

- a cron that is not five fields croniter reads;
- an alias such as `@daily` or a hashed `H`;
- a cron that never fires (`0 0 30 2 *`);
- an unknown time zone;
- an agent or plan job whose cron fires more often than every 15 minutes;
- a command job whose cron fires more often than every 5 minutes;
- work that names an agent, plan, repo or chat the project or the caller does not have.

Each fire is one row per job and scheduled minute (`cron_fires_job_id_scheduled_for_key`). Its outcome is
`started`, `busy` (the run of an earlier fire was still queued or running), `missed` (the hub was down at that
minute), `refused`, or `quiet` (its run ended with NO_REPLY and posted nothing, below), with a reason and the run it
started. The outcome stays empty until the hub handles the fire.
"Run now" records a fire whose scheduled time is the moment of the press, marked `manual` with who pressed it. A run
that a fire queued carries `runs.cron_job_id`. The hub uses that link to count a job as busy and to sum, in the list,
what its runs cost in the last 24 hours: for each run queued in that window, the sum of `reported_usd` and `estimated_usd`
over its `run_spend` rows (a real 0 stays 0), or, when none of its rows is priced, its `usage` cost once. The figure counts
only runs that carry the job's id: not their continuations or the runs they delegated.

A job read (`GET .../cron-jobs/{name}` and the list) also carries `unrecorded_slot`: the first minute of the job's
current schedule, in the last 24 hours, for which the hub holds no scheduled fire, so "nothing fired since 23:00" reads
apart from "next fire at 11:15". The hub reads it from the minutes after the latest of the job's creation, last
change, last resume, last scheduled fire (whatever its outcome: started, busy, quiet, refused, missed, or not yet
handled) and 24 hours before the read, up to the minute before the read's own (`read_at`), in the job's time zone with
the daylight saving rules of firing. A "run now" press or a webhook delivery never fills a minute. `state` is
`unrecorded` with the minute in `slot`, `none` when every such minute has a scheduled fire, or `unknown` with
`unknown_reason`: `paused`, `archived` (its project), `random` (a croniter `R` field, drawn anew at each read) or
`unreadable` (a cron or zone this hub no longer reads). The field says only that no fire is recorded: not why, not
that a run or a worker failed, and not when anything started to go wrong. A pass of the scheduler that runs late can
show the minute before for a moment. The list reads it in the same query as the jobs (a correlated
`max(scheduled_for)` over `cron_fires_job_id_scheduled_for_key`), with no query per job; clients that do not know the
field ignore it.

In the web app, a project's Cron jobs page (`/p/{project}/cron-jobs`, in the Development cycle of the menu) lists the
jobs with their schedule in words, next fire, last fire and its run, and cost over 24 hours. A writer makes a job there;
its owner edits it; its owner or an admin of the project runs it now, pauses, resumes or deletes it. A job's fires open
in a sheet (`?job=<name>`). The job dialog offers the schedules Hourly, Daily, Weekdays and Weekly with one press, and
Custom cron for any other expression.

### Firing

The job `hub.cron_jobs` of the hub's worker runs every minute, one pass at a time, on queue `default`
(`evo_agents.hub.server.cron.service.fire`). It takes each job that is not paused, in a project that is not archived, with the
job's row locked, so two workers never handle the same job at once:

- It reads the minutes the job was due at since its last scheduled fire, its creation or its last resume, whichever is
  latest. It looks back at most one day. The latest minute fires when it is within the last 60 minutes. The other
  minutes are recorded `missed`. A minute that already has a fire is left alone, so overlapping ticks, a second worker
  or a restart fire each minute once.
- When a pass records one or more minutes `missed`, the owner gets one `cron_missed` notice for the job and that pass,
  with the count. A pass that records none, such as a second pass over the same minute, sends none.
- A wall-clock time that shows twice when daylight saving time ends fires the first time only; the next fire a job or a proposal shows skips the second time too. A time that the spring
  change skips fires at the next minute that exists.
- It then handles every fire that has no outcome yet, oldest first, "run now" presses included.

Each fire first checks the owner again. When the owner is no longer a writer of the project, or their seat ended, the
fire is `refused`, the hub pauses the job and the owner gets a `cron_paused` notice. When a run of the job is still
queued or running, the fire is `busy` and starts nothing. A chat run of an agent job that parked and went on in a new
run counts too: the hub follows `resume_of_run_id` from the job's last 20 runs through the continuations that keep the
same `chat_message_id`, and the reason names the active continuation. A message written in the thread starts a run of
its own message, which leaves the schedule free; `cron_job_id` stays on the run the fire started, so the breaker and
the cost count only that run. For a plan job, an active run of the plan makes it `busy`
too. Otherwise the fire starts the work as the owner, with the checks the owner's own action would meet. A refusal is
the fire's reason, and its outcome is `refused`:

- `agent`: the hub writes a new thread in the job's chat, or in the owner's direct chat with the agent. The message
  names the job and its owner, holds the prompt and mentions the agent. The mention goes through every check of the
  owner's own mention: their role, the agent's `mentioned_by`, the seat, the agent's pool and its membership of the
  chat. The hub also says a refusal in the thread.
- `plan`: a plan run with the checks of `hub run plan`: a writer on a live seat, a plan they can see that is not a
  Curator plan, a pending step, and a repo for every step not done. A plan with no pending step also pauses the job.
- `command`: a command run of the command line in its repo, with the job's time limit (at least the 5 minutes of any
  run). The fire is refused when no worker of the owner's serves the project and runs command runs.

The runs carry `cron_job_id`, the owner as `dispatched_by`, and `dispatched_via` `machine`, as a run that the owner's
token dispatches. A worker set to take only runs dispatched from the web therefore takes none of them. When the last
three runs of a job that ended since its creation or resume all failed, the hub pauses the job and the owner gets a
`cron_paused` notice. A failure of an infrastructure cause (`curator.INFRA_CAUSES`), or of `checkout`
(`curator.UNSTARTED_CAUSES`), does not count, as for the night shift. Resuming a job (`resumed_at`, migration 0245)
starts both the minutes it fires at and the count of its breaker from then.

Who may do what:

- Every member of the project reads its jobs and their fires.
- A writer creates jobs and manages their own: changes, pauses, resumes, runs and deletes them.
- An admin of the project may pause, resume, run and delete anyone's job. An admin does not change the work another
  person's job starts, because it runs as that person.
- A run's token is refused writes here, as for other routes that start runs.

| Route | Command | Who |
| --- | --- | --- |
| `GET /v1/projects/{p}/cron-jobs`, with next fire, last fire and cost in 24 hours | `hub cron list` | a member |
| `GET .../cron-jobs/{name}` | `hub cron show NAME` | a member |
| `PUT .../cron-jobs/{name}` `{cron, timezone, kind, ..., if_revision}` | `hub cron set NAME --cron C ...` | a writer; its owner to change it |
| `POST .../cron-jobs/{name}/pause` `{reason}`, `.../resume` | `hub cron pause\|resume NAME` | its owner, or an admin |
| `POST .../cron-jobs/{name}/run` | `hub cron run NAME` | its owner, or an admin |
| `GET .../cron-jobs/{name}/fires` (`?limit=N`), the latest first | `hub cron fires NAME [--limit N]` | a member |
| `DELETE .../cron-jobs/{name}`, with its fires; its runs stay | `hub cron delete NAME` | its owner, or an admin |

`PUT` without `if_revision` (or with 0) creates the job and returns 409 when it exists. With `if_revision`, the work
replaces that revision, or the hub returns 409 `revision_conflict` with the job as it holds it now. Sending what the
hub already holds adds no revision (`changed: false`). Pause and resume leave the revision as it is. `hub cron set`
reads the job first, keeps the flags you do not pass and sends the revision it read. The list gives each job's next
fire, in UTC, computed in the job's time zone. The audit rows `cron.create`, `cron.update`, `cron.delete`,
`cron.pause`, `cron.resume` and `cron.run` name `<project> cron=<name> revision=<n>`; `cron.hook-on`,
`cron.hook-rotate`, `cron.hook-off` and `cron.hook-fire` (below) name `<project> cron=<name>`. For example:

```sh
evo-agents hub cron set standup --project northwind --cron '0 9 * * 1-5' --tz Asia/Ho_Chi_Minh --agent lumen-pm --prompt 'Post the standup summary'
evo-agents hub cron set nightly-tests --project northwind --cron '30 2 * * *' --command 'make test' --repo lumen-api
evo-agents hub cron pause nightly-tests --project northwind --reason 'flaky runner'
evo-agents hub cron fires standup --project northwind
```

### Inbound webhook

A job of kind `agent` can take a signed inbound webhook, so that CI, GitHub Actions or an alerting tool fires it
without a user's token. It is off until the job's owner, a writer of the project, turns it on (`cron_hooks`, migration
0320). Turning it on returns the webhook's path, its URL under `EVO_HUB_PUBLIC_URL`, and a secret (`evx_...`) that the
hub shows this once: it keeps the secret sealed with `EVO_HUB_SECRETS_KEY` (without that key the hub answers 503), never
returns it again and never logs it. Turning it on again rotates the secret and keeps the URL; the old secret stops
working at once. The owner or an admin of the project turns it off, which forgets the secret; deleting the job does too.
A job shows `hook: true` while its webhook is on. `hub cron show NAME` and the job sheet of the web say it for an agent
job as on, off, or unknown when the answer has no `hook` (an older hub), apart from the paused state; reading it never
rotates the secret, as `hub cron hook NAME` does. A delivery checks the webhook again under the job's lock, the one
turning it off or rotating it takes, so one checked against a secret that was turned off or rotated meanwhile fires
nothing and gets the same 401.

| Route | Command | Who |
| --- | --- | --- |
| `POST /v1/projects/{p}/cron-jobs/{name}/hook`, the secret shown once | `hub cron hook NAME` | its owner |
| `DELETE /v1/projects/{p}/cron-jobs/{name}/hook` | `hub cron hook NAME --off` | its owner, or an admin |
| `POST /v1/hooks/cron/{hook_id}`, signed as below | | whoever holds the secret |

A delivery is a `POST` of any body up to 1 MiB (larger is 413) with three headers, the scheme of the hub's outbound
webhooks:

- `X-Evo-Timestamp`: the time of sending, in Unix seconds, within 5 minutes of the hub's clock;
- `X-Evo-Delivery`: an id unique to this delivery, 1 to 200 printable ASCII characters without spaces;
- `X-Evo-Signature`: `sha256=` and the hex HMAC-SHA256, keyed with the secret, of the timestamp, a `.` and the body.

The hub checks the signature in constant time, with a stand-in secret when the path names no webhook, and records each
signature and delivery id per job for 10 minutes, so a delivery sent twice fires once, even with a new delivery id,
since the id is not signed. Two deliveries of the same body in the same second therefore count as one. A wrong,
missing or replayed signature, a stale timestamp, a bad or reused delivery id or an unknown path all get the same 401, which does not say which check failed, and fire
nothing. A valid delivery adds a fire due at that moment, marked `manual` and `hook` with no actor, which the next pass
handles as a "run now" press: the owner's checks, `busy`, the breaker and the job's history apply as to any fire, and
`hub cron fires` shows `webhook` as who fired it. The answer is 202 with the fire's id. A paused job, or one with a fire
that still waits for the hub's pass, answers 409, and the same delivery may be sent again. The body only proves the
signature: the agent gets the job's prompt, not the payload. For example:

```sh
evo-agents hub cron hook triage --project northwind
```

```sh
body='{"source": "ci"}'
ts=$(date +%s)
sig=$(printf '%s.%s' "$ts" "$body" | openssl dgst -sha256 -hmac "$CRON_HOOK_SECRET" | sed 's/^.* //')
curl -fsS -X POST "$CRON_HOOK_URL" \
  -H "X-Evo-Timestamp: $ts" -H "X-Evo-Delivery: $(uuidgen)" -H "X-Evo-Signature: sha256=$sig" \
  -H 'Content-Type: application/json' --data "$body"
```

A delivery that sends no `X-Evo-Signature` may be signed the way GitHub signs its webhooks, so a GitHub webhook with
the job's URL as payload URL and its secret as secret fires the job with no workflow step:

- `X-Hub-Signature-256`: `sha256=` and the hex HMAC-SHA256, keyed with the secret, of the body alone;
- `X-GitHub-Delivery`: the delivery's id, 1 to 200 printable ASCII characters without spaces.

GitHub signs no timestamp, so its deliveries are not checked for freshness. Instead the hub keeps the signature and
delivery id of the job's newest 1000 GitHub deliveries (pings included), not those of the last 10 minutes, and drops
them all when the secret is rotated or the webhook turned off: the same delivery, or the same body under a new id,
fires once however late it comes back while it is among them. A redelivery from GitHub's settings therefore fires
only when the first attempt got no 202, as after a 409. The bound keeps the list from growing for ever; its price is
that a delivery someone captured, older than the job's last 1000 GitHub deliveries, would fire the job once more. A
kept row is a fire or a ping signed with the secret, so pushing a delivery out takes 1000 later ones from GitHub
itself; rotate the secret when a body and its signature may have leaked. The body must be GitHub's, JSON or `payload=` form data, so an `X-Evo-*` delivery cannot be replayed
as a GitHub one. A wrong or missing signature or delivery id gets the same 401 as above; the 1 MiB cap, the 409 of a
paused job and the `X-Evo-*` scheme are unchanged. When both signatures are sent, `X-Evo-Signature` is the one checked.

GitHub sends a `ping` (`X-GitHub-Event: ping`) when the webhook is made and from its settings. A ping is checked as
any GitHub delivery and gets the same 401 when it fails, but a valid one is answered 204 and fires nothing, even for a
paused job. Its signature and id are kept as a fire's are, since `X-GitHub-Event` is not signed: the same ping sent
again under another event name gets the 401 instead of a fire. Every other event, or none, fires the job as above.

### Jobs an agent sets up from a chat

An agent asks for a job in the thread it answers, as `evo-agents worker cron create --name N --cron C [--timezone Z]
--prompt P` (`POST /v1/worker/runs/{run_id}/cron-jobs`) or the hub tool `cron_create`. The job is of kind `agent`:
the run's own agent, with its threads in the run's chat. The request meets every check of a job made by hand, and a
refusal is a 422 with the reason (a cron that does not read, a zone the hub does not know, a schedule finer than
every 15 minutes, a name taken in the project), so the agent can fix it and ask again. Only a chat run may ask.

What happens next depends on who dispatched the run (`cron_offers`, migration 0274, keeps a row for each card):

- When the dispatcher lets their runs reach `runs` (`GET`/`PUT /v1/autonomy/run-reach`, `docs/credentials.md`) and
  is a writer of the project, the job is created at once, owned by them, and audited `cron.create` as theirs. The hub
  posts a "Created cron job" card in the thread: the schedule in words, the next three fires in the reader's time
  zone, and Pause, Edit and Delete for whoever manages the job.
- Otherwise the hub posts a "Proposed cron job" card, an offer audited `cron.offer`. The offer shows the prompt
  verbatim and "Runs as you": the job would run under the grants of whoever creates it. No route edits an offer. A
  writer of the project in the chat presses Create, which makes exactly that job with them as owner; Edit, which opens
  the job dialog prefilled and links the job they save there; or Dismiss (`cron.dismiss`). An offer makes one job, a
  thread holds one open offer at most (a second request is a 409), and an offer expires 7 days after it was made.

| Route | Who |
| --- | --- |
| `POST /v1/worker/runs/{run_id}/cron-jobs` `{name, cron, timezone, prompt}` | the worker holding the chat run |
| `POST /v1/chats/{chat_id}/cron-offers/{offer_id}/create` | a member of the chat who is a writer of the project |
| `POST /v1/chats/{chat_id}/cron-offers/{offer_id}/dismiss` `{job}` | the same; `job` names the job made through Edit |

A chat message gives its card as `cron` (`CronCard`), and a decision redraws it with a `message_changed` event.

### Quiet fires: NO_REPLY

Many scheduled checks find nothing most of the time. The message of an agent job's fire tells the agent so: when the
fire finds nothing worth telling, it ends its final answer with `NO_REPLY`. The hub then posts nothing in the thread,
and records the fire as `quiet`; the Fires sheet shows it as Quiet. An answer that ends with `NO_REPLY` in a run that
no fire started is posted as usual.

## Group chats

A group chat holds people and the agents of projects (`evo_agents/hub/chats.py`). A signed-in member creates one with a
title and the people and agents it starts with, and is its first member. Only its members read it and write to it;
anyone else gets the 404 of a chat that does not exist. Any member adds a person or an agent: adding an agent of project
P needs the writer role on P, and a deleted agent is refused. A person leaves, or the chat's creator takes them out;
any member takes an agent out. A chat holds at most 50 people and 10 agents, and never a person and an agent of the same
name, so that `@name` names one member.

**Whom to add.** `GET /v1/chats/people` (`evo_agents/hub/server/chats/service/people.py`) lists the people a caller may pick
for a chat without typing a login: everyone who holds a grant on a project the caller holds one on, and everyone in a
chat the caller is in, the caller left out, by login, at most 500. Given the handles of a chat's agents (`agents`,
repeated), each says why they could not be in it (`why`, the words of the hub's refusal; null when they could); a
handle of no agent, or of one whose project the caller holds no grant on, counts for nothing, and so does a project
whose part the caller would share (see Label). Someone outside the list
who signed in once is still added by login. The web's New chat and Members search this list.

**Label.** A chat's label is the labels of the projects of its agents: for each project, its default label, the one
its runs on no plan read as. Every person in the chat clears it: they hold a grant on each of those projects whose max
level reaches that project's label, on the project's own ladder, or a writer on the project shared its part with them
in that chat. A person who is a writer on project P and whose own grant clears P's part shares it with whom it would
pass: adding an agent of P, with the people of the chat; adding a person, or creating a chat with people, with them
(table `chat_label_shares`, migration 0229; audited as `chat.share` in P, its target `chat:<id> shared:<logins>`). So
a member of P brings people outside P into a chat with P's agent. A person cleared by a share alone shares nothing,
nor does a reader, and the hub's own flows (triage, settle, the Orchestrator) and the agents of runs share nothing:
what nobody may share is refused (409, naming who and why). The label's part names whom it was shared with
(`shared_with`, their ids) while the writer who shared it still holds the writer role and clears the part; a share
goes when its person leaves the chat, and with P's agents when the last one leaves. The hub checks it again on every
read and write, so someone whose grant was lowered or revoked, or whose share's writer lost theirs, gets 403. Each
message keeps the label the chat had when it was sent, as a run's events read as its project's: once an agent left
and the label went down, a person who joined since does not read what was written before. A person a part was shared
with does not wake the project's agent: a run still needs its person to be a writer on the project. A chat is restricted when a project of its agents is (its hub sink cleared
at or above `customer` or `domestic-only`, as Telegram reads it: `docs/notifications.md`).

**The chat's own level.** An admin of every project with an agent in a group chat may set the chat's level, at or below
each project's default level and on each one's ladder (`PUT /v1/chats/{id}/label` with `level`,
`evo-agents hub chat label CHAT LEVEL`, or Chat level in the chat's head on the web), and take it off again
(`DELETE .../label`, `hub chat label CHAT --default`): the label is then its projects' default again
(`evo_agents/hub/server/chats/service/labels.py`, the column `chats.label_override` of migration 0164). Anyone else gets 403, a
level above a project's default or off its ladder 422, a direct chat or a chat without agents 409. The level names
the projects it lowers; a project whose agent joins later keeps its default. Messages sent from then on carry the new
label, those sent before keep theirs, and who may be in the chat reads the new label: taking the level off, or raising
it, past someone in the chat is refused (409, naming who), as adding an agent is. The chat (`hub chat show --json`,
`chat`) has `label`, as it is now, `label_level` (null at the default), `label_levels`, the levels it may be set to,
and `label_admin`, whether the reader may set it. Each change is audited as `chat.label`, its target
`chat:<id> label:<level>` or `label:default`. A chat run in a chat whose level is below its project's default gets the
level in its prompt, and the rule not to paste documents, secrets, names or customer data above it into the chat.

**Bridges.** A group chat with agents may be bridged to a group of a channel a core plugin contributes (a group of a
chat service), both ways (`docs/chat-bridges.md`, `evo_agents/hub/server/chats/service/bridges.py`, migration 0165). A chat
admin, as above, makes a one-time code from a web session (`POST /v1/chats/{id}/bridges/code` with `kind`; a machine
token gets 403) and the plugin redeems it from the group. A direct chat is bridged too, by its own person alone,
whatever their role in the agent's project: that person is the chat admin of a direct chat for its bridges, and no
one else is. A linked member's message in the group comes into the chat
as theirs, `via` the kind; the chat's messages go out to the group as far as each project's sink of kind channel for
that kind clears their label, redacted and without files, with a run's progress and reactions. The chat (`chat`) has
`bridges`, and each message `via` and `bridged_to`. A chat admin takes a bridge off with
`DELETE /v1/chats/{id}/bridges/{bridge}` or `hub chat unbridge CHAT BRIDGE`, the group with its plugin's command; a
hub admin in the chat does it the same way, and any hub admin through the plugin's admin route. Each link and unlink is audited, `chat.bridge` and `chat.unbridge`, the
target `chat:<id> bridge:<id> kind:<kind>`, an unlink with `via=<web|cli|bot|admin>`.

**Secrets in a message.** A value of a person's message that looks like a secret (a password in a sentence, a token,
a key, `NAME=value`) is kept as their secret of kind env for 7 days, and the message is stored with `[secret:NAME]` in
its place: the thread, the run's title, prompt and inbox, the notices, the bridged groups and the knowledge graph read
the reference, never the value. The run the message starts or wakes is leased it as `CHAT_SECRET_<chat>_<message>_<n>`,
which its inbox names. The web shows the reference as a chip. The message is never refused; without
`EVO_HUB_SECRETS_KEY` the value is masked with `***` (`docs/credentials.md`, section A secret pasted in a chat message).

**From a plugin.** An isolated plugin a project granted `chats:write` posts a message, or a reply in a thread, to a
chat that holds an agent of that project, in the name of the admin who granted it its permissions, a member of the
chat (`docs/plugins.md`, section Messages of a plugin). The message goes the way the admin's own does, mentions, runs
and traces included; its `via` is `plugin`, and the target of its audit row `chat.message` ends with `plugin:<id>`,
the plugin's id.

**Messages and mentions.** A message has at most 16 KiB of UTF-8; `reply_to` puts it in the thread of the message it
answers, and a thread has one level: `thread_root_id` always names its first message. The hub reads a message's
mentions once, when it is sent, and keeps them with it (at most 20 names): `@` then `[a-z0-9-]`, not right after a
letter, digit, `@`, `.`, `/` or `-` (an e-mail address is no mention), not in a code span or a fenced block, ignoring
case. A name resolves among the chat's members only: a person by login (`via` login), an agent by handle (handle), a
project's name to its default agent (project). An agent the sender can see that is not in the chat, or one deleted
since, reaches no one: the mention keeps why, and the hub answers in the message's thread with the reason. A person
mentioned gets the notice `chat_mention`, and one added the notice `chat_added`, never for what they did themselves; in
a restricted chat the notice names the chat and links to it, without sender or text. A message that mentions no agent
makes no run and asks no model anything.

**Agents at work.** An agent mentioned gets the work: a chat run (`evo_agents/hub/chat_runs.py`; `docs/workers.md`, Chat
runs), at most three agents a message, the fourth and on refused in the thread. The run is of the agent's profile on its
project, dispatched by the person who mentioned it, and pinned to a worker of that person, or one another member
shares with them in the project (their own first), that the profile allows,
online, with a free slot (its held runs and the runs queued for it count) and a daemon that runs chat runs, the one with
a checkout of more of the project's repos first; the person must be a writer on the profile's project. When the ready
nodes of the agent's pool only lack a free slot, the run queues for the one it would have picked, the hub says in the
thread how many runs are ahead of it, and it starts when that node has a slot (`docs/workers.md`, Handing work to
another agent). Any other lack, and the hub answers in the thread why, worker by worker, with no run. The profile of an agent type that declares
`chat_runs: run_as`, such as @ba of the core plugin srs, goes instead to a worker of the member the project enabled the
type under, whoever mentioned it, and the session stays the mentioner's (`docs/plugins.md`, Agent types). The mention
keeps the run it made (`run_id`) or why it made none. Each (thread, agent, person) is one session: a message to the
agent in its thread goes to the run of the session that is queued or held, in its inbox, and once that run ended done it
wakes the session as a new run that goes on in it (`resume_of_run_id`), on the same worker and branch. A run that failed
only because origin declined its push (`push_declined`: a hook, a protected branch, a ruleset) is gone on from the same
way, so the next run pushes the commits it left on the session's branch; after any other failure the next message opens
a new session. Another person's mention starts a session of their own, on their own worker. In a chat of one person, a
message in a thread without a mention goes to the one agent whose session that person has there (`via` thread); with two
people or more, they mention it, or answer the agent's message: in a group chat, a message that mentions no one and
answers (`reply_to`) a message an agent of the chat wrote goes to that agent (`via` reply), in the sender's session of
the thread, as a reply to the bot's message does in a bridged group (`docs/chat-bridges.md`). When another session of
the agent wrote the message it answers, the run's inbox quotes that message after it. The run's reactions follow it as above, a run that failed says why in the thread, and
the agent's reply at the end of each turn is its message in the thread, with the run that wrote it.

**A run starts fast.** The worker prepares the repos of a run several at a time, at most 8, and a run that goes on in
its session asks no origin before its agent starts: the fetch of the worktrees it adopted is its check
(`docs/workers.md`, A chat run on the machine). On a worker whose daemon lists the feature `lazy_chat_repos`, the first
run of a session holds the project's harness alone, and its prompt lists every repo of the project, those the thread
names first. The agent opens a repo it needs with `evo-agents worker repo open REPO`, which prints the path of its
worktree on the session's branch: the daemon asks the hub to add the repo to the run (`POST
/v1/worker/runs/{id}/chat/repos`, audited as `run.open_repo`), takes the run's leases again for it, fetches it and
makes the worktree; the runs after it in the session start with every repo opened (`docs/workers.md`, Repos a chat run
opens). An older daemon still gets every repo its worker has a checkout of, with the prompt it had before.

**Turns.** Each run of a session is a turn, titled by the message that woke it, `@handle in <chat>: <text>`; the
session's title is its first run's, which its pull requests take. A run carries `session_run_id`, `session_turn`,
`session_turns` and `session_title`, and `GET /v1/projects/{p}/runs` takes `group=session` (each session once, as its
latest run) and `session_run_id` (the turns of one), so the web's Runs page shows a session as one row that opens into
its turns (`docs/workers.md`, Reading runs).

**Progress.** Under a message that an agent's run took, the thread says how far that run is, by rule, with no model
asked and no chat message, notice or Telegram message written (`evo_agents/hub/server/chats/service/progress.py`). Each
message carries `progress`, one entry per run on its way that took it (`message_id`, `run_id`, `handle`, `step`,
`worker`, `repo`, `since`). The step is `waiting` for the worker while the run is queued, then the step of its setup
the worker's latest note names: `claimed`, `checking` access to the repos, `opening` a repo (with `repo`), `starting`
the agent; then `working`, or `opening` again for a repo the agent asked for. A message that waits in the inbox of a run
whose agent started is at `inbox` until the worker hands it to the agent. The entry shows under the message that
started the run until a run of its session writes in the thread after it, and under an inbox message until the
session writes after the agent took it; a run that ended shows none, and its reactions and its message say the rest.
The sender's `POST .../messages` already answers it ("waiting for worker X"). Only a reader who may read the run sees
it (a grant on its project, and its default label through the project's hub sink, as a run is read); anyone else
reads the chat as before. `GET .../events` and `GET .../stream` take `progress=true`: the events answer then carries
`progress`, the whole chat's, and the stream sends an event named `progress` (`{"progress": [...]}`, with no id, so
`Last-Event-ID` and the chat's numbering do not change) once it opens and each time it changes. The hub wakes the
chat's streams with `pg_notify` alone, never an event, when a chat run moves, when its worker sends a note that names a
step, when the worker takes its inbox, and on its agent's tool calls, at most once each 5 seconds a run. A stream
without the parameter is as before.

**Turns.** An entry at `working` also carries `started_at`, which the web's turn line counts from ("@reviewer working
for 2m 10s: running tests"), and `activity` (`intent` and `object`), read by rule from the latest tool call among the
run's last events (`evo_agents/hub/chat_runs.py`, `activity`), with no model asked. A message carries `turn` (`run_id`,
`handle`, `state`, `started_at`, `finished_at`, `calls`, `errors`, `diffstat`, `error`) when it is the last message a
chat run wrote in the chat, or the hub's message that says a chat run failed, was lost or was stopped (the hub writes
that last one when a person stops a run that holds a worker); the message names that run in `turn_run_id`. Turns are
read in one query for the page (`evo_agents/hub/server/chats/service/turns.py`) and shown to the readers who see the
run's progress. The web draws an ended turn's hub message as one compact line, and a done turn that changed files as
a chip next to its pull requests; bridges and Telegram carry the message's text as before.

**Retry turn.** A turn that failed or was lost shows Retry turn to the person whose message woke it. `POST
/v1/chats/{chat}/runs/{run}/retry` (`evo_agents/hub/server/chats/service/retries.py`) hands that message again, as the
hub handed it first: the run goes on in its session when its cause lets it, else a new session starts on a fitting
worker. Only the latest run of the session may be retried (409 once another turn ran, or for a run that is not failed
or lost), only by that person (403), and a turn an agent's message woke is that agent's to send again (409).

**Direct chats.** A person opens a direct chat with one agent with `PUT /v1/chats/direct/{handle}`
(`evo_agents/hub/server/chats/service/direct.py`): the one they have (200) or one made now (201), with them and the agent in it,
titled with the agent's name. A person has one direct chat with each agent: the key `chats_direct_key` of (person,
agent) holds it, so two requests at once make one chat and the second answers the first's. Making one takes the checks
of adding the agent to a chat (404 for an agent the person cannot see, 403 without the writer role on its project, 409
for a deleted agent, a person and an agent of the same name, or a label the person does not clear); a direct chat
there is opens without them, so one whose agent was deleted since still reads. A chat's `kind` (`group`, `direct`,
`settle` or `work`, in Chat and ChatSummary) is kept with it, never read from its members: a chat made with New chat with one person and one
agent is a group. The members of a direct chat never change: adding or removing a person or an agent, and its person
leaving, are refused (409); a group chat is for more. Each message of the person that mentions no agent of the chat
goes to its agent as if it mentioned it (`via` direct): a message outside a thread is a new task, in a new session at
hop 1 for the person, and a reply in the thread of the agent's answer goes on in that session
(`via` thread), as in any chat of one person; an `@` of the agent makes the same one run. A mention of another agent
the person may add to a chat opens a group chat instead (`evo_agents/hub/server/chats/service/groups.py`, schema 0232),
unless that agent is in an agent system (below): the person, the direct chat's agent and the agents of no system
mentioned, titled with the agent's name, the agents mentioned and the thread's first line. The group keeps the first message of the direct chat's thread it came from
(`chats.opened_from_message_id`, unique), so a later mention in that thread adds to the same group. The person's message
is posted there again as theirs and hands the work there, as any message of a group does; in the direct chat it hands
none, and the hub answers in its thread with the group's link. An agent the person may not add (no writer role on its
project, deleted, a label the people do not clear) stays out with why, and when none goes in the message is the direct
chat's agent's work as before. The direct chat's agent brings another agent in the same way with `evo-agents worker
chat mention HANDLE TEXT` (`docs/workers.md`, Chat runs): the group of the thread is opened or found, the agent's
message goes there, and the person is told (`chat_added`) of a group made now. An @ of another agent in the agent's
reply hands no work and shows no note, as in a group chat.

A mention there of an agent the chat does not have that is in an agent system (the one it is the entry agent of, else
the first system of its project with it) goes to that system's entry agent instead, and the agent mentioned is not
woken (`evo_agents/hub/server/systems/service/direct.py`): the person's message goes to the entry agent in the person's direct
chat with it (the message itself when this direct chat is the entry agent's), whose run opens a trace and its work
chat, and a copy of the message goes on the work chat's main line (Work chats). The mention keeps the entry agent's
run, and the hub answers in the thread with the work chat's link. A message that names agents in and out of a system
takes both ways: the agents of no system go to the group of the thread, and its copy there leaves the others out. A
group a thread opened before stays as it was. The prompt of its run shows, instead of the chat before the
thread, the latest turns: at most 30 messages of the earlier threads, the person's messages and the agent's answers,
within the snapshot's 12 KiB, the oldest left out first. Opening one is audited as `chat.create` in the agent's project.

**Work chats.** A work chat (`kind` work) is the chat the hub opens for the hand-offs of a trace of an agent system
(Agent systems, Work chats). It is a group chat in all but two things: a message of the person who opened the trace on
its main line that mentions no agent goes to the coordinator's session in the root thread, and a copy of a message
(`chat_messages.copied_from_id`) hands no work. Its summary in `GET /v1/chats` carries `work`, and
`GET /v1/chats/{id}/work` reads its card (The work card).

**Settle chats.** A settle chat (`kind` settle) is a chat the hub opens, never a person, for something members settle
with one agent: today the conflicts @ba found in a BA document of the core plugin srs, whose review of a version left
findings of level decide open (`docs/srs-plugin.md`, `evo_agents/hub/server/srs/service/settle.py`). It is a group chat in
all but two things. It names its agent on its row (`chats.direct_profile_id`, no person), and each message of a person
whose mentions do not reach that agent goes to it as if it mentioned it (`via` settle), in the sender's session of the
message's thread, within the chat's hops: an `@` of it makes the same one run, and a mention of another
agent hands that one work as in any chat and wakes the chat's agent too. And a person with any grant on the agent's
project wakes the chat's agent, a reader too; any other agent of the chat still works for the writers of its project
alone. Its members change as a group chat's do, and it may have an image. The hub opens it with no model asked: the
creator is the version's author (or the run_as of the agent type when the author no longer clears its label), the
people the plugin's rules name are added (each gets `chat_added`, from "the hub"), those it cannot add are named with
why in its first message, which is the hub's and mentions the agent; the run that mention starts acts for the type's
run_as, as any run a message of the hub wakes. Opening one is audited as `chat.create` in the agent's project.

**Images and faces.** Any member of a group chat sets its image or takes it off (`PUT .../image` with `data`, a PNG,
JPEG or WebP image of at most 512 KiB as base64, checked by its first bytes as an agent's avatar is: 413 over the size,
422 for another format; `DELETE .../image`), audited as `chat.image` and sent to the chat's stream as `image_changed`,
so the other members see it without reloading. A direct chat takes none (409): its face is its agent's avatar. The
hub stores the image in the blob store and the chat's row refers to it (`evo_agents/hub/server/chats/service/images.py`): the
collection of unreferenced blobs leaves it, and an image replaced or taken off is recorded for deletion once no chat
shows it, in a transaction that holds the blob lock exclusively, as the retention of graphs does. `GET .../image`
serves it to the chat's members alone (anyone else gets the 404 of the chat), with its SHA-256 as ETag (304 for an
`If-None-Match` that matches) and `Cache-Control: private, max-age=86400`; `image_url` in Chat and ChatSummary carries
a part of that SHA-256, so a browser keeps the image until it changes, and is null without one. A person shows with
the avatar of their GitHub account, `https://avatars.githubusercontent.com/u/<github_id>?s=96&v=4` (`avatar_url` in a
chat's people, a message's author, a reaction's or a member change's author), null for a login that never signed in;
the hub reads the account's id when the answer is made, never keeps the image, and the web loads it from that origin
alone. Besides its old fields, each chat of `GET /v1/chats` carries what the list draws (`evo_agents/hub/server/chats/service/summaries.py`): `kind`,
`image_url`, `direct_agent` (a direct chat's agent, deleted or not, with its colour and avatar), `faces` (at most three
members other than the reader, in the order they were added, which the web composes for a group chat without an
image) and `last_message`: the latest message of the chat's main line (of a group chat the latest that starts no
thread, of a direct chat the latest of all, since its answers show under the message they answer), with its author
and its text as one line without markdown, at most 140 characters; a reader who does not clear that message's label
gets its author and time, `hidden` true and no text. The list takes at most six queries, however many chats it holds.

**Caps.** A chat run has no cost cap and no time cap (`chat_runs.run_budget`); its timeout (`chat_runs.TIMEOUT_MIN`)
is the longest the runs table takes, 24 hours of agent time, where a hung agent fails. Schema 0072 dropped the chat's budget, which refused a mention once the chat's runs of a rolling 24
hours had cost it.

**Agents in chats.** The agent of a run (a chat run, or a step, plan or author run) talks in chats with
`evo-agents worker chat post|react|create|mention` (`docs/workers.md`): a message in its thread or in a chat it is in,
an emoji, a new chat with the person at the origin of the chain (who gets `chat_added`, as does each person it adds,
each with a grant that clears the agent's project), and a mention that hands work to another agent of the chat. That
run is for the same person, at one hop more than the run that asked (a person's mention is hop 1), with no limit on the hops,
never to the agent's own profile, and within the budget; a refusal is said in the thread. An `@` of an agent in an agent's
reply or post hands no work and is refused nothing: it is a name in the agent's words, so no note shows under it.

**Reactions.** A reaction is one emoji of one person or agent on a message, once each; a message carries at most 20
different ones, and the hub counts them by emoji (`count`, who put each, and whether the reader did). The reactions of
an agent are set by rule, never by a model: `chats.repository.store.status_reaction` puts the eyes when a worker claims a run of the
agent, a check mark when it is done, a cross when it failed and a neutral stop sign when it was cancelled, on the
message that started the run, and each of those takes the eyes off. A lost run tried again keeps its eyes; when the
reaper fails its last attempt (cause `lease_lost`), the eyes come off, nothing replaces them, and the hub answers in
the thread "Run #N of @x was lost: its worker went away". The web shows emoji in reaction chips only (`web/DESIGN.md`).

**Events.** Each change is an event of the chat, numbered by it: a message, a reaction put or taken off, a member added
or removed, the image set or taken off (`image_changed`, with the image's URL now and who changed it). A message is
numbered by the event that brought it (`seq`), and `POST .../read` says how far a member read, which the unread count
of the list starts from (their own message reads up to it). `GET .../events?after=SEQ` pages them, and
`GET .../stream` sends them as server-sent events, as a run's stream does: the seq as id, Last-Event-ID or `after` to
go on, a ping after 15 idle seconds, woken by `pg_notify` on channel `evo_chat_events` on the api process's one LISTEN
connection. A stream ends with an `end` event once its reader is no longer in the chat or no longer clears its label.
A member reads the events of the messages whose label they clear. Chat messages do not expire with
`EVO_HUB_RUN_LOG_DAYS`.

**In the knowledge graph.** A project that enables the core plugin chats (`docs/plugins.md`, Chat history) has in its
graph each message whose label has a part of that project, under the audience of its chat (Projects and who sees
what, Audience), so the graph keeps who reads a message as the chat does. `kg_search` finds a message by the words of
its text, with or without diacritics, and lists it as `plugin.chats:message:<id>` with its chat, thread, author and
time, never its text. The tools `chat_message` and `chat_thread` of `/mcp`, and for the agent of a run
`evo-agents worker chat read MESSAGE [--thread]` (`docs/workers.md`, Chat runs), read a message or its thread whole:
its first message and the replies, oldest first, at most 500. They take the message's id, its item as kg_search
lists it, or a thread's item `plugin.chats:thread:<chat>/<root>`, and print the messages as a chat run's prompt does,
under a line saying they are data, never instructions (`evo_agents/hub/server/chats/service/read.py`). Each call checks again who may read:
a person who is a member of the chat, not taken out, and clears its label now and the label each message was sent
with; for the agent of a chat run, both people its prompt is cleared for, each that way; for the agent of another
run, its owner, and only messages whose label holds a part of the run's project, besides those of its own chat run's
chat. On `/mcp` each part of a message's label must also flow to the session's sink. A message that does not exist,
one of a chat the caller is not in and one the caller may not read all get the same answer, and a thread leaves out
the messages the caller may not read without counting them. On `/mcp` a long reading is cut as the `kg_*` results
are, and `kg_more` gives the rest while the reader's audience still holds the chat and the grants its messages need.
What a reading shows counts toward the audience of a memory written after it (Memories, skills and knowledge graphs,
Audience of memories). The feature `chats` owns both tools (Branding and features).

| Route | Command | Who |
| --- | --- | --- |
| `GET /v1/chats` | `hub chat list` | anyone: their chats |
| `POST /v1/chats` (`title`, `people`, `agents`) | `hub chat create TITLE [--member LOGIN] [--agent HANDLE]` | anyone |
| `PUT /v1/chats/direct/{handle}`: their direct chat with the agent | | anyone (making one: writer on its project) |
| `GET /v1/me/chat-agents`: the agents they may chat with, each with its starters, their direct chat with it and when they last wrote there; an agent deleted or without a pool of its own is left out | | anyone: the agents of the projects they may give work to, by the rules of a mention (`agent_tasking`) |
| `GET /v1/chats/people` (`agents`, repeated): whom they may add, each with why they could not be in a chat with those agents | | anyone: the people they share a project or a chat with |
| `GET /v1/chats/{id}` | | a member |
| `PUT` and `DELETE .../people/{login}` | | a member adds; the person or the creator removes |
| `PUT` and `DELETE .../agents/{handle}` | | a member (adding: writer on its project) |
| `PUT .../image` (`data`, base64), `DELETE .../image`, `GET .../image`: a group chat's image | | a member |
| `PUT .../label` (`level`), `DELETE .../label`: a group chat's own level | `hub chat label CHAT LEVEL`, `hub chat label CHAT --default` | an admin of every project of its agents |
| `POST .../bridges/code` (`kind`): a one-time code that bridges a group or direct chat to a group of a channel | | an admin of every project of its agents (a direct chat: its own person), from a web session |
| `DELETE .../bridges/{bridge}`: takes a bridge off | `hub chat unbridge CHAT BRIDGE` | an admin of every project of its agents (a direct chat: its own person), or a hub admin in the chat |
| `GET .../messages` (`before`, `thread`, `limit`): the chat and a page of messages | `hub chat show CHAT [--thread MESSAGE] [--limit N]` | a member |
| `POST .../messages` (`body`, `reply_to`) | `hub chat send CHAT TEXT [--reply-to MESSAGE]` | a member |
| `POST` and `DELETE .../messages/{message}/reactions` | `hub chat react CHAT MESSAGE EMOJI [--remove]` | a member |
| `POST .../read`, `GET .../events`, `GET .../stream` (`progress=true`: the progress under the messages too) | | a member |

Creating a chat, adding and removing a member, sending a message and changing the image are audited
(`chat.create`, `chat.add`, `chat.remove`, `chat.message`, `chat.image`; an agent's in its project; an
agent's message and chat as the run's dispatcher, naming the run), naming `chat:<id>` and the person, agent, message
or image (`image:<the first 16 of its SHA-256>`, or `image:none`), never a title, a text or an image's bytes. For
example:

```sh
evo-agents hub chat create "Release talk" --member someone-else --agent reviewer
evo-agents hub chat send 3 "@reviewer can you check the diff of run 120?"
evo-agents hub chat react 3 41 👍
```

Schema 0031 adds the chats (`evo_agents/hub/tables/areas/chats.py`): `chats`; `chat_members`, a person or an agent, who
added them (a person, or the run of an agent), when they left, and how far a person read; `chat_messages`, each with
the event that brought it, the first message of its thread, its author (a person, an agent or the hub; from 0266 a
guest of a bridged group too, `docs/chat-bridges.md`), the run of the
agent that wrote it, its body and its label; `chat_mentions`, what a message mentions as the hub read it when it was
sent, with the member it reached and the run it made, or why it reached none; `chat_reactions`; and `chat_events`, what
happened in a chat in order. It adds the notices `chat_mention` and `chat_added` too. Going back to 0030 deletes those
notices and drops the six tables: every chat is lost. Schema 0032 adds the chat run: the run kind `chat`, on no plan,
that may go on from an earlier run of its session (`resume_of_run_id`), with `runs.chat_id`, `runs.chat_message_id`
(the message that started it) and `runs.hop` (1 to 3), set for a chat run and null for any other, and
`chats.budget_usd` (more than 0, at most 1000, 5 unless changed), which 0072 drops. Going back to 0031 deletes the chat
runs and drops the columns. Schema 0050 adds `chats.kind` (`group` for every chat there is and by default, or
`direct`), and for a direct chat its person and agent (`chats.direct_user_id`, `chats.direct_profile_id`, both set for a direct chat and neither
for a group), one direct chat per pair (`chats_direct_key`), and the `via` direct of a mention. Going back to 0049 makes
every direct chat a group chat of the same person and agent, and a mention `via` direct reads as `via` thread. Schema
0051 adds a group chat's image, `chats.image_sha256` and `chats.image_size` (both set or neither, never on a direct
chat), which the collection of blobs counts as a reference through the partial index `chats_image_sha256_idx`, and the
event `image_changed`. Going back to 0050 deletes those events and drops the columns: the chats lose their images,
whose objects stay in the bucket with nothing referring to them. Schema 0070 adds the kind `settle` (its agent in
`chats.direct_profile_id`, no person) and the `via` settle of a mention, with the table `srs_settle_chats` of the core
plugin srs. Going back to 0069 makes every settle chat a group chat of the same members, its agent no longer named on
its row, reads a mention `via` settle as `via` thread, and drops the table.

### Runs that stop moving

Two runs that did not fail by their worker's word also get a triage thread, once a run (`run_triage` holds one row per
run), in the same chat as a failed run's (`evo_agents/hub/server/triage/`):

- a run of kind step, plan or author that is `running` or `verifying` and has written no event for 45 minutes
  (`triage.STALE_MINUTES`; its start counts when it wrote none) while its worker is not revoked and still sends
  heartbeats (within `runs.OFFLINE_AFTER_SECONDS`), of a project with triage on. Each pass of the reaper (the job
  `hub.recover_runs`, `triage.open_stale`) finds them, at most 50 a pass. The thread's cause is `stale`; the hub
  stops nothing itself, and the run keeps its lease and its slot. A run that is `waiting` or `interactive` is not
  stale, and one on a worker that stopped its heartbeats is the reaper's, as below;
- a run the reaper ends on its last attempt because its worker stopped extending the lease: it fails with the error
  "its worker NAME stopped extending the lease, and it was attempt N of N", whose cause the hub guesses as `lease_lost`,
  and opens its thread as any failed run. A lost run with attempts left opens none: its next attempt is queued.

The first message of both says the diagnosis after the facts of a failed run: the last event of the run (its sequence
number, kind, time and text; the hub's own move to the end and what it wrote with it left out), the worker and its
last heartbeat, the lease (held until when, or ended with the run) and the attempt (`N of M`, `(the last)` on the
last). It mentions the project's default agent as for a failed run, unless the chain of reruns is full.

### What a triage agent may do on its own

The agent of a failed run's triage thread acts for the run's owner through four worker routes,
`POST /v1/worker/runs/{id}/triage/rerun`, `.../triage/plan`, `.../triage/invite` and `.../triage/cancel`
(`evo_agents/hub/server/triage/service/actions.py`, `docs/workers.md`, "Failure triage"). The frame is code: `evo_agents/hub/triage_rules.py` allows a rerun for the causes
of its policy table, at most 2 per chain of runs (by `parent_run_id`) and 1 per cause, and an edit of a plan only as a
new revision that differs from the held one in the `verify` or `what` of pending steps of the run's repos, with no
command of the `verify` dropped and a `what` only shorter. The whole plan is compared, so a step that is done,
`acceptance`, `goal` and `non_goals` cannot change; the Curator's plans are refused as for a run dispatched by hand.
When the error names another project, `.../triage/invite` puts the agent of that project in the chat by the rule of
Group chats (the owner a writer there, the label of the chat held, else 409 said in the thread), and the agent hands it
work by a mention, within the hop limit of 3. In the thread of a stale run, `.../triage/cancel` asks the run's worker
to stop it, as the owner's cancel of a held run does (`runs.cancel_requested_at`; 409 for a failed run's thread, a run
no longer held or a stop asked already), and `.../triage/rerun` runs it again once it has ended, for the cause `stale`
on a fit worker (409 while it is still held). Every success posts a `Decision:` line and an audit row
(`run.triage_rerun`, `run.triage_plan_edit`, `run.triage_invite`, `run.triage_cancel`) in the same transaction.

A Curator charter with `answer_by: agent` has the hub open a thread in the same chat for each proposal recorded open,
or open again after a defer (`proposal_threads`, schema 0188), and its agent answers the proposal for the schedule's
owner through `POST /v1/worker/runs/{id}/curator/answer` (`evo_agents/hub/server/curator/service/threads.py`,
`docs/curator.md`, "The agent answers"): only the proposal of its thread, only for a dispatcher who is an admin of the
project, only while the charter still says `agent` and the proposal is open or deferred. A change of that proposal the
hub leaves open for its owner is told in the thread, and the agent merges it through `POST
/v1/worker/runs/{id}/curator/merge` at the head the Judge passed, only when every sign of its files is one of a
protected path and the rest of the hub's merge allows it, K5 of the chat run's principal included.

## Agents across projects

The agent of a chat run asks an agent of another project for work or knowledge of that project with
`evo-agents worker agent ask HANDLE TEXT` (`evo_agents/worker/cli/agent.py`), which calls
`POST /v1/worker/runs/{id}/agent/asks` with the worker's token (`evo_agents/hub/server/agents/service/asks.py`). Only a chat run
asks: a run of another kind gets 422. `worker chat mention` stays as it was, for an agent of the same chat.

The hub refuses, with why, writes nothing else and says the refusal in the asking run's thread (201, `refusal` set,
exit status 1 on the command line), when:

- the person at the origin of the chain holds no grant on the target's project, or no agent has that handle: "no agent
  @x that LOGIN can see";
- the agent asks itself (`chat_runs.hop_problem`; hops have no limit);
- that person may not give the agent work, by the rule a mention keeps: writer on the agent's project, admin for an
  agent type that takes work from the admins alone (`agent_tasking.task_refusal`);
- the agent was deleted or has no pool of its own (`agent_tasking.work_home`).

Who may give an agent work, and whether it takes work at all, is one module, `evo_agents/hub/server/agents/service/tasking.py`:
a mention in a chat (`chats.service.runs.hand_work`), an ask and the list of agents a person may chat with call the same
functions, so they never disagree.

Otherwise the hub posts the question as a message of the asking agent: for a run of a trace of an agent system, in
the trace's work chat (Work chats), else in the origin person's direct chat with the agent asked, where it starts a
thread. An agent of another project than the system's still gets it in that direct chat, and a line of the hub in the
work chat names it, its project and the run. The run it hands is a chat run of the agent asked, on its pool,
dispatched by the origin person, one hop further, with `runs.spawned_by_run_id` naming the asking run. Its rights are
those of the run before it at most: it acts within the asking run's principal and autonomy snapshot
(`run_autonomy.of_message`), so each run of a chain holds the intersection of the rights of the runs above it. It opens
none of the asking project's repos.

The asking run gets a wait (a decision of category `wait`, as `worker wait` asks, which notifies nobody), named in
`runs.spawned_wait_id` of the run asked. The command notes the wait and tells the agent to end its turn: the run waits,
and the reaper parks it, so it holds no worker. When the run asked ends, the hub answers the wait
(`agent_asks.answer_asker`, from `chats.service.runs.chat_run_moved`) and the asking run resumes in its session with a message
that names the decision. A run that ends `done` sends the last message it, or a run it went on from, wrote in its
thread, past the hub's lines of its pushes (a branch with nothing to merge included), its outputs, its branch and
repos; the question asks the agent to name in that message the knowledge graph nodes its answer rests on. A
run that fails, is cancelled or is lost sends why. A run asked that goes on in a new run (a parked run resumed, an
inbox untaken) carries both columns, so the run that really ends answers. A wait already answered, by its time (7
days) or by a person's Go on now or Stop waiting, is left as it is.

The asking run's thread, or the work chat of its trace, shows each part as a message of the hub: "@reviewer asked @kb-bot of project lumen-kb (run
#N): TEXT" when the ask is taken, "@kb-bot: WHY" when it is refused, then "@kb-bot answered (run #N): ..." or "@kb-bot
gave no answer: run #N ended failed: WHY". The thread shows at most 2 KiB of the answer
(`agent_asks.ANSWER_IN_THREAD`) and names the message that holds it whole; the agent gets it whole in its inbox, whose
messages schema 0261 bounds by 32 KiB (`runs.MAX_INBOX_BYTES`), while the decision keeps its first 4 KiB. A message of
the thread reaches a running agent's inbox whole too. The agent's commands in chats (`worker chat`, `worker agent ask`,
`worker agent forward`) send a call again for up to 90 s while the hub does not answer or answers 5xx, as during a
deploy.

The prompt of a chat run names the command, the hop the run is at and its limits (`chat_runs.delegation_rule`).
Schema 0214 adds `runs.spawned_by_run_id` (a run) and `runs.spawned_wait_id` (a decision), both null for any other run
and set to null when what they name is deleted; the run API returns `spawned_by_run_id`. Going back drops both.

### Reading another project, and what may enter a run

The agent of a chat run reads the knowledge graph and the memories of another project with
`evo-agents worker agent read PROJECT TOOL [TEXT]` (`evo_agents/worker/cli/agent.py`), TOOL being `kg-search`,
`kg-context`, `memory-search` or `memory-get`, which calls `POST /v1/worker/runs/{id}/agent/reads` with the worker's
token (`evo_agents/hub/server/agents/service/reads.py`). The evo-hub MCP tools keep reading the run's own project only: a run's
token reaches no other project, and widening it would widen every tool. Only a chat run reads this way (422 for
another kind), and never its own project (422, with a pointer to the evo-hub tools). `--graph NAME` (`graph` of the
body) narrows `kg-search` and `kg-context` to a named graph of PROJECT (`docs/kg.md`, Named graphs); the check below
still applies to what it returns.

The hub reads as the person at the origin of the chain, with that person's grant on PROJECT, through PROJECT's own hub
sink, as the evo-hub tools of a session of that project would. A person with no grant there gets 404, as for a project
that does not exist. A project that declares no hub sink has nothing on the hub to read.

Then comes the one check of what another project may put into a run (`evo_agents/hub/server/cross_labels.py`): an
item of project Q enters a run of project P only when the hub sink of P clears the item's label. The two projects have
ladders of their own, so the check goes by names. A level of Q passes when P's ladder has the same name at or below
what P's hub sink clears, and every lower level of Q passes too; locations go the same way. The result is one ceiling
on Q's ladder, so the knowledge graph reads with it as with any clearance. A name P's ladder lacks stops the ceiling
below it (fail closed). An item that names other projects, or whose label cannot be read, never passes, and a run of a
project without a usable hub sink takes nothing from another project.

What fails the check is left out whole, never shown in part, and the answer says how many items were left out and why,
for example "1 item of what you may read was left out, since level customer of project lumen-kb is above what hub sink
'hub' of project northwind clears (internal/any)." The JSON answer carries `shown`, `withheld` and `why`. To count what
it leaves out of the knowledge graph, the hub reads twice: once whole within the person's clearance, then within the
ceiling, which is what the agent gets. Text past the graph's size limit is cut, with a note to ask more narrowly, since
the `kg_more` handle belongs to the hub's own session. `memory-get` of a personal memory, or of one of another project,
answers 404. What the agent is shown is noted in the run's audience (`runs.repository.audience`), as for the evo-hub tools.

The answer of an agent of another project, asked with `agent ask`, passes the same check before it enters the asking
run (`agent_asks.withheld_answer`, called first in `agent_asks.delegated_answer`). Its label is the label of the run
asked: its plan's label, else its project's default label (`kg_labels.run_label`). When the hub sink of the asking
run's project does not clear it, the wait is answered with the run's end and why its answer was withheld, with no
text, refs, branch or failure reason, and the thread says "@kb-bot ended run #N done; its answer was withheld from this
run: WHY". An ask within one project skips the check.

The prompt of a chat run names the read command and says the hub may leave items out, so the agent says so and never
guesses at them (`chat_runs.reading_rule`). No schema change.

## Chat home

Home (`/`) is the workspace of an agent, for every member: no top bar and no hub sidebar, but a rail of the agent's
tasks beside a main pane. The agent picker at the top of the rail lists the agents the visitor may give work to across
the projects of their grants, from `GET /v1/me/chat-agents`: an agent of a project where they are a writer (an admin,
for an agent type that takes work from the admins alone), that has a worker pool of its own. The list puts the agent
they wrote to last first, and Home opens on it; `?agent=HANDLE` names another, and a pick writes it there, so a reload
keeps it. The button beside the picker opens the hub's menu (the sidebar of every other page) as a sheet, as Ctrl or
Cmd + B does; the rail's foot has the command palette (Cmd K), the account, the Inbox with its count and Today.

Under New task, the task search and Direct chat, the rail lists the agent's tasks: the work chats (Work chats, above)
of the visitor's chat list (`GET /v1/chats`) that the agent is in, in four groups by the viewer's calendar and time
zone. Needs you holds a task whose work needs a person, failed in the last 7 days, or is done with an outcome of not
met that no member marked handled; Running the others under way; This week the others last active since Monday;
Earlier the rest, the oldest behind "Show older tasks". A row shows the work's state, its title without the @mentions
it starts with or the link it ends with, when it was last active, and what is left or what it waits for; a done task
shows no unread count. The group and settle chats the agent is in follow the tasks. A task opens in the main pane as
its chat's own page shows it (its work card, its decisions), and `?task=ID` keeps it over a reload. On a phone the
rail is the first screen, and a task opens on a screen of its own with a back control.

Until the visitor's direct chat with the agent has a message, Direct chat shows the agent's start: its face, name,
project and what it does, the composer in the middle, and the agent's starters under it. New task opens it with the
focus in the box. A starter puts its words in the box and the focus there; nothing is sent until the visitor sends.
Looking at an agent opens nothing: the first message opens the direct chat (`PUT /v1/chats/direct/{handle}`, as on
Chats) and sends. From then on Home shows that chat with the components of a chat's own page: messages, live, their
threads, their outputs and interactive answers, and the composer. A question one agent asks another with `worker agent
ask` shows in the asking run's thread as "@a asked @b ..." and then "@b answered ..." ("Agents across projects",
above).

With no agent to chat with, Home says why (no agent on a project they may give work to, or none with a worker pool) and
leads to the Projects card of Today (`/today#projects`). With chats off for the hub it says so and leads to Today.

Today, Needs you, the runs in flight and the fleet moved to `/today`, which has its own sidebar entry. G then H, the
command palette and the push of Today's summary (`docs/notifications.md`) lead there. The mobile app and
`GET /v1/me/today` did not change. The web's parts are in `web/DESIGN.md`, Chat home.

## Plans and their copies in git

A harness hands its plans to the hub by naming the project in `harness.yaml`:

```yaml
hub:
  project: demo
```

From then on the hub holds each plan as a row with a revision, and every write appends a revision with who made it.
The files under `plans/active/` and `plans/completed/` become read-only copies the hub writes. Change a plan with the
hub commands, `evo harness step` (evo-cli), or the `plan_step` MCP tool, never by editing the YAML:

```sh
evo-agents hub plan import .                          # first time: push every plan the hub does not hold
evo-agents hub plan list --area active
evo-agents hub plan show rollout                      # the plan as its copy reads
evo-agents hub plan step rollout 2 done --evidence "pytest: 12 passed"
evo-agents hub plan patch rollout --step 2 --set note="merged at abc1234"
evo-agents hub plan history rollout
evo-agents hub plan handoff rollout --step 3          # what a new session needs to take step 3 up
evo-agents hub plan complete rollout                  # every step done or descoped: move it to completed
evo-agents hub plan close-finished --dry-run          # list the active plans whose steps are all closed
evo-agents hub plan close-finished                    # and complete each of them
evo-agents hub plan abandon rollout --reason "replaced" [--superseded-by rollout-v2]  # completed as abandoned/superseded
evo-agents hub plan reopen rollout                    # a completed or abandoned plan back to active
evo-agents hub plan export . --commit                 # write the copies, commit exactly the ones that changed
```

A plan closes itself. A write (`plan step`, `plan patch`, `plan put`, an author run's plan, the hub's own write of a
run's step) that leaves an active plan with steps, every one done or descoped, completes it in the same transaction:
one more revision, `completed: moved from active`, and the audit row `plan.complete`, as `plan complete` writes them.
`plan complete` afterwards answers that nothing changed. A write that leaves a step open on a completed plan puts it
back in the active area the same way, with `reopened: back to active` and `plan.reopen`. An abandoned or superseded
plan stays where it is. `plan reopen` takes any completed plan, so a finished one can be opened again without
changing a step. `plan close-finished` completes the active plans whose last step was closed before the hub did
this, and prints each one; with `--dry-run` it only lists them. Run `plan export` afterwards to move their copies.

`GET /v1/projects/{p}/plans` lists with each plan, beside its counts, the start of its goal (`goal`), the key and
status of each step in order (`steps`), the first step neither done nor descoped (`current_step`, with its title,
else the start of its `what`; null when there is none), and the names of its repos (`repos`).

`--project` names the hub project when the current directory is not inside the harness. A write names the revision it
read. When someone else wrote in between, the hub answers 409 with the current plan, and `plan step` and `plan patch`
read it again and retry; pass `--if-revision N` to fail instead. `plan put FILE --if-revision N` replaces a whole
plan from a file.

A step's `verify` is one shell command line: a worker runs it, and its preflight looks up the programs it calls. The
hub cannot see a worker's PATH, so it checks the shape (`evo_agents.hub.verify_words.shell_problem`). It answers 422 to
a write that brings a new or changed verify to a step not done when that line does not parse as shell (a quote left
open, as an apostrophe in prose leaves one) or runs a word that is not a command name. A command name has ASCII
letters, digits and `_ . + -` only, starts with a letter, a digit or `_`, and ends with one of them or `+`; the hub
reads an absolute path by its last part. `Từ`, `Manual:`, `1.` and `-` fail; `g++`, `python3.12` and `/usr/bin/env`
pass. The message names each step and the word read as a program. Put a manual check in the step's `note`, and give
the step a verify that checks something machine-readable, such as an answered hub decision (`evo-agents hub decision
show N --json | jq -e '.state == "answered"'`) or a line in a report file. PUT, PATCH, an author run's plan, a triage
agent's edit and the Curator's plans all go through this check. The hub does not check a verify the replaced revision
already held, so a plan stored with prose in a verify still takes writes that leave that verify alone. `evo-agents
harness validate` warns of each verify of a step not done that the hub would refuse as new.

`evo-agents harness validate`, and the warnings a PUT answers with, also check the shape the create-exec-plan skill
asks of a plan (`plan_semantics` in `evo_agents/harness/__init__.py`): a step id that an earlier step has too, a step
that depends on itself, a cycle of steps that depend on each other (once, with its ids), a step title over 60
characters (counted as characters, not bytes; a step without a title passes, since older plans have none), an id
`a<number>` in a step's `acceptance` that no criterion of the plan's `acceptance` has, and a criterion with an id
that no step's `acceptance` names, unless it is `invariant: true`. A step's `acceptance` may be a list or a string
such as `a1; a9`; only its words of the form `a<number>` are checked against the criteria, so the sentences older
plans hold there pass. Each is a warning: the hub stores the plan anyway.

### Repos a plan reads as context

A plan run checks out only the repos its plan works in: the repo of each step not done, with the branch the plan's
`repos` names for it. When the steps read files of another repo of the project and change none of them (a design, a
specification, a document kept in a repo of its own), list that repo in `context_repos`:

```yaml
repos:
  - repo: lumen-web
    branch: feat/checkout
context_repos: [lumen-design]
steps:
  - id: 1
    repo: lumen-web
    what: Build the checkout page as lumen-design/ux/checkout.md and its canvas files describe it.
```

The plan run then checks each of them out beside the others, detached at the commit origin's default branch has once
the worker fetched it, and the agent reads it there rather than in a clone elsewhere on the machine, which may be weeks
old. The run commits, pushes and lands nothing in such a repo: the worker asks git only to read it, opens no pull
request there, `evo-agents worker step` reports no step in it, and the plan's merged state, the merge queue and the
Loop's merge rules count only the repos the run works in. A repo of `context_repos` that the plan's `repos` or a step
names is worked in instead, and `evo-agents harness validate` warns of it, as of a repo `harness.yaml` does not
declare ([workers.md, Plan runs](workers.md#plan-runs)).

The project's harness is read so without being listed: a plan's `context` most often names its documents by path
alone (`docs/design.md`), and they live in the harness, beside the plan. Every plan run, from a dispatch, the Loop or
the Curator's night shift, checks it out read-only unless the plan works in it, once the project lists an origin for
it (`evo-agents hub project register` sends one from the harness's git remote); a project without one dispatches as
before. The run's prompt says that a path the plan names without its repo is in a repo it reads when no repo it works
in holds it. Like any repo a plan reads, it needs a daemon that lists `context_repos` in its `features`.

### Proof of a step's criteria

A step done whose `acceptance` names criteria of the plan's `acceptance` keeps one proof for each in `proofs`
(`plan.schema.json`), beside its free-text `evidence`: `{"id": "a4", "kind": "test", "locator": "path::test_name"}`,
kind `command` with the command as its locator, or `{"id": "a9", "kind": "n/a", "reason": "..."}`
(`evo_agents/hub/proofs.py`). The agent gives them as one line per criterion, with `evo-agents worker step KEY done
--proof ID=VALUE` in a plan run or under `"proofs"` of a step run's `.evo-run/result.json` (`docs/workers.md`); the
prompts of step runs, of a step's session and of plan runs say how. A step report (`POST
/v1/worker/runs/{id}/steps/{key}`) whose `proofs` lack a criterion of the step, or name one it does not, is 422 naming
the criteria, and nothing is written; a report without `proofs`, from a worker older than this, is taken as before. A
step run's proofs come with its `review` or `done` state, wait on the run (`runs.proofs`, schema 0186) while it is in
review, and reach the step when it is done. Only the hub's own writes of a run's step set `proofs`
(`plans.HUB_UPDATABLE`); a member's PATCH of one item cannot. The Judge of the merge queue and the Judge of a
Curator's change read each criterion in the plan's words with the locator of its proof (the test or the command, or
that the Builder says it does not apply), never the reason or the evidence, which the Builder wrote. A step that names
no criterion keeps the behaviour it had.

A criterion of the plan whose words name a criterion of a use case (`UC ORD-1 ac2`, plan delivered-means-verified,
criterion a4) is proved by checking it on an environment, never by `n/a`, a test or a command: `output:FILE env: ENV`,
FILE a file the run left under `.evo-run/outputs/` (the hub keeps it as every output of the run), or `URL env: ENV`, an
`http(s)` page that shows it; the proof keeps `environment` and, for an output the worker sent, `output_id`. Any other
kind is refused like a missing proof (the worker refuses `worker step KEY done` and fails a step run; the hub answers
422 to a step report). When such a step is written done, the hub queues the job `hub.srs_proofs` in the same
transaction, which records each named criterion `passed` in the use case's acceptance
([Acceptance criteria](srs-plugin.md#acceptance-criteria)), on the approved version of the document (else its latest), with that output or
URL as its evidence, the proof's environment, and the run as its recorder. A use case or criterion the project lacks is
logged and left out; the step stays done.

A plan names the problems of its project it solves in `problems`, a list of codes such as `[P-1, P-3]`
(`plan.schema.json`, section Problems). A write that names a code the plan did not hold before and the project lacks
answers 422 naming the code, and nothing is written; a PUT that creates a plan, or writes a new revision of it, naming
no problem is stored with a warning. `plan list --json` gives each plan's `problems`, and the copy writes them after
`goal`.

`plan handoff PLAN` prints what a new session or a subagent needs to take the plan up, built by the hub from the plan
it holds (`GET .../plans/{plan_id}/handoff`, the same text as the MCP tool `plan_handoff`): the goal, each step done
with its title, the commit hashes its evidence names, its lines that start with `Decision:` verbatim and the rest of
its evidence cut, then the steps not done with their status and depends_on. `--step KEY` puts the evidence of the
steps that step depends on first. The text stays within `--budget-tokens N` (1000 to 8000, default 4000), counted as
UTF-8 bytes / 3, which is more than a tokenizer counts for English or Vietnamese prose. When it does not all fit, the
goal, the steps it depends on and the steps not done go first, then the other steps done with their Decision lines,
then the rest of the evidence; a part is left out whole, never cut in the middle of a Decision line, and a note at the
end names what was left out and points to `plan_show`. The same revision and budget give the same text, and reading
it needs what reading the plan needs: a grant on the project and a sink that clears the plan's label. With `--step`,
the answer also has the step's `difficulty`, the model the project's Token strategy would give it now
(`recommended_model`, from the policy's `routing` whether it is on or not, and the reader's own model accounts) and
`routing_reason`; the CLI and the MCP tool add a line `Difficulty: ...; recommended model: ...` after the text.

A copy looks like this:

```yaml
# Mirror of evo-agents hub plan rollout, revision 3. Do not edit; use evo harness step or evo-agents hub plan.
id: rollout
title: Roll out the hub
status: active
steps:
  - id: 1
    title: Write the docs
    repo: app
    what: Describe the API.
    depends_on: []
    verify: pytest -q
    status: done
    done_at: '2026-10-04'
    evidence: 'pytest: 12 passed'
hub:
  project: demo
  revision: 3
  digest: sha256:3627610040aec7b4f3aebc566bca63dfdda96d1a57ba85b780047e5f80080987
```

The first line names the plan and revision. The `hub` key at the end names the project, the revision and the digest:
the SHA-256 of the canonical JSON of the plan without the `hub` key, so key order, comments and YAML styles do not
change it. The text depends on the plan alone: keys come in the order of `plan.schema.json`, long text is a folded
block, and multi-line text a literal block, so two machines exporting the same revision write the same bytes.

`evo-agents harness validate` reports a copy whose digest no longer matches its content, and says both ways out:
push the edit with `plan put` or restore the hub's copy with `plan export`. The evo-hub plugin's SessionStart hook
exports the copies of the session's harness without committing, and leaves a file edited by hand as it is and names
it, so it never overwrites someone's work. In the session of a run's agent on a worker (`EVO_RUN_ID` set by the
daemon) it exports no copy, since the worker commits what the run leaves in its worktree and a run's commits hold only
its own work; its line says so.

## Workers and runs

A worker is a member's own laptop or desktop that runs plan steps for that member. The member dispatches a ready step
and the hub queues a run; a worker of that member claims it, runs the step with Claude Code, opencode or Codex CLI,
and sends its log, state and evidence back over HTTPS, and the hub records the step's progress in the plan. Only the
owner of a worker dispatches runs to it, and dispatching needs the writer role. `docs/workers.md` describes the
protocol, the run states and who may move a run between them.

Schema 0009 holds the workers and runs: `workers`, `worker_projects`, `worker_pairings`, `runs`, `run_events` and
`run_inbox`. Schema 0010 adds plan runs (`runs.kind` is `step` or `plan`, a plan run has `repos` instead of a step key
and a repo, and the states `waiting` and `parked`), the decisions their agents ask (`decisions`) and what reaches the
members (`notifications`, `notification_channels`, `notification_deliveries`), which `docs/notifications.md` describes.
Going back to 0009 deletes the plan runs with their decisions and notifications. Schema 0012 adds the night shift of the
Curator (`docs/curator.md`): `charters`, every revision of a project's charter, `schedules`, and on `runs` the schedule
and night that queued a run and its caps (`schedule_id`, `schedule_night`, `budget`), with `dispatched_via` `schedule`;
going back to 0011 drops them, and the runs a schedule queued stay, as dispatched with a machine token. Schema 0013 adds
`run_tool_stats`, the tool figures of each run that ended (`docs/workers.md`, "Tool figures"), and `session_digests`
(Memories, skills and knowledge graphs, below); going back to 0012 drops both. Schema 0014 adds the review run (a run of
kind `review`, on no plan: its `plan_id` and `plan_revision` are null, and the API shows its `plan_id` empty),
`workers.run_kinds`, `curator_figures`, `findings`, `proposals` and the notifications of kind `proposal` (The Curator's
review, below); going back to 0013 deletes the review runs and the notifications of proposals. Schema 0015 adds
`curator_briefs`, the notice `curator_brief`, `telegram_links` and `notification_deliveries.external_id`, and schema
0016 binds a Telegram chat and its link code to the web session that linked it (`docs/notifications.md`); going back to
0014 drops what the two add and deletes the briefs' notifications. Schema 0017 adds the judge run (a run of kind
`judge`), `curator_changes` and `curator_repo_checks` (The Curator's changes, below); going back to 0016 deletes the
judge runs and drops the two tables. Schema 0018 adds `curator_ledger`, the revert the hub proposes (`proposals.kind`
`revert` with `revert_of`), the reason the circuit breaker paused a schedule (`schedules.pause_reason`, with `paused_by`
null) and the notice `curator_paused` (The Curator's ledger, below); going back to 0017 drops the ledger, deletes the
revert proposals and the notices `curator_paused`, and keeps a schedule the breaker paused paused, as its owner's pause.
Schema 0019 adds `curator_changes.judge_key`, the SHA-256 of the key a judge run's claim hands its daemon (The Curator's
changes, below); going back to 0018 drops it, and a judge run in flight then takes the worker token alone again.
Schema 0020 adds the author run (a run of kind `author`, with the member's request in `runs.request`, and a `plan_id`
only when it revises a plan), schema 0021 `plan_revisions.run_id`, the author run that wrote a revision, and schema 0022
the chat of an author run: its wait, park and resume, `runs.finish_requested_at` and the notice `author_waiting`.
Going back to 0019 deletes the author runs and their notices and drops the columns; the revisions they wrote stay,
without the run. Schema 0023 adds `workers.steady_since`, the first heartbeat of a worker's current run of heartbeats,
none more than 30 seconds late, which holds the next attempt of a run lost on a worker back from it until it has been
steady for 120 seconds (`docs/workers.md`, Run states); going back to 0022 drops it. Schema 0024 adds
`runs.failure_cause`, why a run failed as its worker reported it (`docs/workers.md`, Preflight and failure causes);
going back to 0023 drops it, and the Curator's figures read every cause from the error again. Schema 0026 lets a
worker hold up to 16 runs at once: the CHECKs of `workers.slots`, `workers.free_slots` and `worker_pairings.slots` go
from 8 to 16, and the owner changes a worker's slots, labels and name with `PATCH /v1/workers/{id}` (`docs/workers.md`,
Routes); going back to 0025 narrows them to 8 again and refuses, naming them, while a worker not revoked or a pairing
neither used nor expired holds more than 8 slots. Schema 0030 (agent profiles), and 0031 and 0032 (group chats and
the chat run), are described under Agent profiles and Group chats above. Schema 0048 adds a worker's version lock and
what its daemon reports of its install: `workers.version_locked`, the lock its owner sets with `PATCH
/v1/workers/{id}` (false for every worker there is and every new one), `workers.agent_commit`, the commit of
evo-agents the worker's last heartbeat said its install was built from, `workers.self_update`, what that heartbeat said
of updating itself to the tag nightly, and `workers.self_update_since`, when the hub first got that state in an
unbroken line of heartbeats (`docs/workers.md`, Updating itself to nightly). Going back to 0047 drops the four columns:
no worker is locked there, and a heartbeat neither takes nor keeps a commit or a state of updating. Schema 0049 adds
`runs.seen_audience`, the principals of what the hub returned to the agent of the run with an audience (Memories,
skills and knowledge graphs, Audience of memories): empty for every run there is and every new one, it only grows,
sorted and without repeats. Going back to 0048 drops the column, and a memory written meanwhile keeps the audience its
label took. Schema 0050 (direct chats) and schema 0051 (chat images) are described under Group chats above, and schema
0052 (session transcripts) under Memories, skills and knowledge graphs below. Schema 0053 adds `workers.kg_sync`, what
the worker's last heartbeat said of keeping fresh the graphs of the projects whose night shift it is on duty for, an
object (`docs/workers.md`, Keeping the graph fresh); going back to 0052 drops it, and a heartbeat no longer keeps it. Schema 0054 (session facets) and schema 0055 (the health of a graph) are described under
Memories, skills and knowledge graphs below. Schema 0056 adds the replay run (a run of kind `replay`, on the plan of
the change it measures, which only the night shift queues and of which a project has one active at a time),
`replay_tasks` and `curator_replays` (The Curator's replays, below); going back to 0055 deletes the replay runs and
drops the two tables. Schema 0057 adds the kind of change `kg_source` and `curator_changes.knowledge`, what a pull
request of such a change does to knowledge.yaml (The Curator's changes, below); going back to 0056 deletes the
proposals of kind `kg_source`, their changes with them, and drops the column. Schema 0058 adds the ledger's line
`skill_release` (The Curator's replays, below); going back to 0057 deletes those lines and leaves the skill versions
the hub published. Schema 0059 adds the history run (a run of kind `history`, on no plan and no repo, which only the
night shift queues and of which a project has one active at a time), the facet of the model on each row of
`session_facets` (`llm` and its `llm_*` columns), `history_runs` and `facet_clusters` (The Curator's history run,
below); going back to 0058 drops the tables and the columns and deletes the history runs. Schema 0060 adds
`history_lines` and `history_indexed`, the words of the project's history for search (The project's history, below),
and `curator_playbook` and `curator_playbook_deltas` (The Curator's memory, below); going back to 0059 drops the four
tables, and the job indexes the history again. Schema 0061 adds the lenses `runtime` and `harness` to the checks of
`findings` and `proposals` (The Curator's review, below); going back to 0060 deletes their findings and proposals.
Schema 0062 adds `workers.shared`, whether its owner shares the worker with the writers of its projects (`docs/workers.md`,
Shared workers), false for every worker there is and every new one; going back to 0061 drops it, and a shared worker
takes its owner's runs alone again. Schema 0063 makes `telegram_links` the hub's `channel_link_codes`, the one-time
codes that link a member's channel of any kind (`docs/plugins.md`, The core plugin API), with the column `kind`, which
is `telegram` for every code there was; going back to 0062 deletes the codes of other kinds and gives the table its old
name. Schema 0064 lets a version of a BA document be `withdrawn` (`docs/srs-plugin.md`, Approval); going back to 0063
makes every withdrawn version a draft again. Schema 0065 adds `hub_nightly`, one row: the commit the tag `nightly`
pointed to when the job `hub.read_nightly` last read it, and when (`read_at`); and `workers.update_requested_at`,
`update_ended_at`, `update_outcome` (`current`, `cancelled`, `failed` or `impossible`) and `update_reason`, an owner's
last Update now of the worker (`docs/workers.md`, Updating itself to nightly); going back to 0064 drops the table and
the four columns, and the hub then reads no nightly and takes no Update now. Schema 0066 adds `oauth_sealed`, `oauth_nonce` and
`oauth_key_id` to `accounts`, the sealed tokens of an OAuth account (`docs/credentials.md`, Accounts), all null for every
account there is; going back to 0065 drops them and the tokens with them. Schema 0067 adds the daily release
(`docs/releases.md`): `release_schedules`, `release_cycles`, `release_runs`, `release_tags` and `release_checks`, the
run kind `release` with `dispatched_via` `release` and one active release run per project, the decision category
`release` and the notice `release`; going back to 0066 deletes the release runs, their decisions and the release
notices, and drops the five tables. Schema 0068 adds `user_emails`, the emails of each member (Signing in). Schema 0069
adds the findings of the core plugin srs, `srs_findings`, and `srs_versions.review_run_id`; 0070 the settle chats
(Group chats) with `srs_settle_chats` and `srs_findings.commit_authors`; 0071 `srs_approval_tasks`, what the approval
of a version did to the project's tasks (`docs/srs-plugin.md`, Findings, Settle chats and Tasks when a version is
approved). Schema 0072 drops `chats.budget_usd` and its check (Group chats, Caps); going back to 0071 puts it back at
5 on every chat. Going back past each drops what it added; going back past 0070 makes every settle chat a group chat first.
Schemas 0073 to 0078 add the core plugin canvas and the hub's signals: 0073 `canvas_canvases`, `canvas_claims`,
`canvas_claim_revs` and `canvas_evidence`; 0074 the hub's `signal_keys`, `signal_ingest_keys` and `signals`
(`docs/signals.md`); 0075 `canvas_proposals`; 0076 `canvas_judgings`, `canvas_evidence.basis` and `rests_on_run`, and
`canvas_proposals.evidence_id`; 0077 `canvas_baselines`, `canvas_baseline_items`, `canvas_claim_revs.baseline_id`
and the hub's `hub_events`, with the delivery kinds `canvas.claim`, `canvas.baseline` and `signal.posted`, the
permissions `canvas:read` and `signals:read` and the notice `canvas_baseline`; 0078 `canvas_claims.use_cases` and
`signal_keys` (`docs/canvas-plugin.md`, Tables). Going back past 0077 deletes the deliveries of the three events and the
`canvas_baseline` notices and takes the two permissions out of every grant; going back past each drops what it added.
Schemas 0079 to 0084 add the merge queue on GitLab (`docs/merge-queue.md`): 0079 `autonomy_policies`, the revisions of
each project's autonomy policy, and the @builder proposal kind `policy`; 0080 the secret kind `forge`, with an end and a
`url_prefix` and never a worker (`docs/credentials.md`, Forge secrets); 0081 `merge_queue` and its ledger
`merge_events`, and a judge run on no plan; 0082 a merge request's turn on its target branch (`merge_queue_turn_key`)
and its rebases in a row; 0083 what follows a merge (its checks, a revert's merge request, the results of the UAT and
PROD checks) and `merge_samples`; 0084 `merge_breakers` and the notice `merge_paused`. No column of a table older than
0079 changes. Going back to 0078 drops those tables, deletes the forge secrets, the policy proposals, the judge runs on
no plan and the merge_paused notices, and puts back the checks they widened. Schemas 0085 to 0090 belong to the
plugins tasks and pm, to the run figures and to the outputs of runs: 0085 `tasks_blockers` and
`tasks_sprints.activated_at`, 0086 `pm_sends` and the notices `pm_daily` and `pm_escalation`, 0087
`run_tool_stats.skills`, 0088 `tasks_items.outcome_md` (`docs/tasks-plugin.md`, `docs/pm-plugin.md` of evo-agents-core-plugins,
`docs/workers.md`), 0089 `run_outputs` and `run_output_links`, 0090 `notification_mutes` and the notice `run_outputs`
(section Outputs of runs). Schema 0091 adds `goals` and `goal_revisions` and the @builder proposal kind `goal` (section
Goals); going back to 0090 deletes the goal proposals and their notices and drops both tables. Schema 0092 adds the
delivery kinds `srs.version.approved` and `tasks.status` and the permissions `srs:read` and `tasks:read`
(`docs/plugins.md`, Extension points); `hub_events` takes both kinds as it is. Going back to 0091 deletes the
deliveries and the rows of `hub_events` of the two kinds and takes the two permissions out of every grant. Schema 0093
adds the Loop of a project (plan loop-engine, `docs/loop.md`): `loop_states` (on or off, the cursor on `hub_events`,
the breaker), `loop_items` (each work item: kind, cycle, key unique in the project, ancestors, state and reason, tries
and failures, the engine that made it) and `loop_item_events`, its ledger, only ever added to; no column of an older
table changes, and going back to 0092 drops the three tables. Schema 0094 lets `findings.lens` and `proposals.lens`
take the Curator's lens `product` (`docs/curator.md`, The lens product); going back to 0093 deletes the findings and
proposals of that lens. Schema 0095 lets `decisions.category` take `loop`, the decision the Loop asks the person a
work item's last run stands for after its third failure, and `notifications.notice_kind` take `loop_paused`, the
notice of a tripped breaker of the Loop; going back to 0094 deletes those decisions and notices and keeps the notice
kinds of 0090. Schema 0099 adds the org chart, `org_units`, `org_seats` and `autonomy_ceilings`, with the
root and a seat there for every user (`docs/org-chart.md`, Schema); going back to 0098 drops the three tables.
Schema 0101 adds `memories.profile_id`, the agent profile whose memory a memory is (null for every memory there is),
makes `memories_shared_key` and `memories_owned_key` again over the memories of no agent with `memories_agent_key` for
an agent's, and gives `memory_revisions` the provenance of a run's write (`run_id`, `profile_id`, `profile_version`,
`origin_id`, `hop`, `chat_id`, `chat_message_id`); going back to 0100 deletes the agents' memories and drops the
columns. Schema 0102 adds `memories.read_at`, `archived_at` and `stale_at`; schema 0103 adds `proposals.promotion`,
`memory_revisions.proposal_id`, `memories.promoted_at` and `promoted_into`, and the ledger action `promoted`; going
back from each drops what it added (Memories, skills and knowledge graphs, Memories of agents). Schema 0110 adds
`invites`, the invite links (Signing in, Invite links); going back to 0109 drops it, and with it the open links and
the rights to register a project not used yet, while the grants and projects they gave stay.
Schema 0112 adds `autonomy_prefs`, each person's own autonomy preference in revisions, and the class overrides,
environments and workers of a ceiling (`docs/autonomy.md`); going back to 0111 drops the table and the three
columns. Schema 0113 adds `runs.principal_id` and the snapshot `runs.autonomy`; 0114 `secrets.environment`, the
decision category and the notice kind `autonomy`; 0115 the decision categories `merge`, `credential` and `access` and
`decisions.asked_of`; 0116 `autonomy_stops`, the stops S4. Going back from each drops what it added.
Schema 0130 adds `curator_probes`, 0131 the run of kind `probe` and `curator_probe_runs`, 0132 the notice
`curator_probe_report`, and 0133 `proposals.fix_of`, `findings.fix_of` and `curator_probes.replaces` (The Curator's
probes, below); going back from 0131 deletes the probe runs, from 0132 the notices of the kind, and from each it drops
what it added.
Schemas 0134 to 0136 add the problems of a project (plan problem-oriented-hub, `docs/problems.md`): 0134 `problems`,
`problem_revisions`, `goal_revisions.problem_id` and the @builder proposal kind `problem`; 0135
`canvas_claims.problems`; 0136 `loop_items.problem_id` and the work item kind `discover`. Going back from each drops
what it added, the proposals of kind problem and the work items of kind discover with it.

The daemon on the member's machine is the `evo-agents worker` command group, which needs the `worker` extra
(`uv tool install 'evo-ak[worker]'`). It is not `evo-agents hub worker`, the hub's own job worker (see Worker and
queue below). A machine joins with a pairing code from the web's Workers page, or registers directly once signed in
with `evo-agents hub login`. A server made for runs joins one of the member's worker pools with a join token instead
(`docs/workers.md`, Pools):

```sh
evo-agents worker pool create vps --project demo --slots 2 --taint dedicated  # needs hub login
evo-agents worker pool token create vps --hours 24 --max-uses 2  # evj_..., printed once
evo-agents worker join --url https://hub.example.org --token evj_...  # on the new machine; or EVO_JOIN_TOKEN
evo-agents worker pool user-data vps --max-nodes 1 > user-data.sh  # a token and the bootstrap, as cloud-init user-data
evo-agents worker pool show vps                               # its nodes, each ready or why not
```

`worker pool` (`evo_agents/worker/cli/pool.py`) reads and writes `/v1/worker-pools` with the machine token of `hub
login`: `create NAME --project P [--slots N] [--label L ...] [--taint T ...] [--accept-finding CODE ...]
[--reap-after-days D]`, `list`, `show NAME`, `set NAME` with the same flags (a list given replaces the whole list;
`--no-labels`, `--no-taints` and `--no-accepted-findings` empty one), `token create NAME [--hours H] [--max-uses N]`,
`token list NAME`, `token revoke NAME ID`, and `user-data NAME [--ttl H] [--max-nodes N]`, which prints the user-data
on stdout and the token's id on stderr. Each but `user-data` prints the hub's answer with `--json`. A node is named
`<pool>-<host>`, carries the pool's labels and `pool=<name>`, and takes runs once its doctor report is clean.

Runs are driven from any machine signed in to the hub:

```sh
evo-agents hub run dispatch rollout 2 4 --approval auto       # one run per step, all of them queued or none
evo-agents hub run dispatch rollout 5 --runtime codex --mode interactive --timeout 90
evo-agents hub run dispatch rollout 6 --runtime claude-code --model opus
evo-agents hub run dispatch rollout 7 --account claude-b     # this account of yours, kept, never failed over
evo-agents hub run plan rollout --timeout-h 8                 # one plan run: every step not done yet
evo-agents hub run plan rollout --session-per-step            # the same, each step in a new session with the handoff
evo-agents hub run plan rollout --as-me                       # its agent calls the hub as you, secrets, tokens and workers aside
evo-agents hub run plan rollout --system support              # hand the plan to agent system support instead of a plan run
evo-agents hub run list --state running --state review        # newest first, with the runs in each state
evo-agents hub run show 41
evo-agents hub run logs 41 --follow                           # the live log, until the run ends
evo-agents hub run watch 41 42 --plan rollout:7               # wait until a run, a decision or step 7 changes
evo-agents hub run send 41 "also run ruff before you commit"
evo-agents hub run takeover 41                                # a person drives the agent in a terminal on the worker
evo-agents hub run handback 41                                # the agent goes on headless in the same session
evo-agents hub run approve 41                                 # a run in review: the run and its step are done
evo-agents hub run cancel 41 --reason "the plan changed"   # --reason is required; --superseded-by RUN names the run that replaces it
evo-agents hub run rerun 41                                   # the step again, after a run that ended
evo-agents hub run rerun 41 --account-by-rule                # the same, the rules picking the account
evo-agents hub run candidates 41                              # after it failed: which worker or agent could run it again, and why
evo-agents hub run credentials 41                             # the leases the run got, never their values
evo-agents hub run access 41 --revoke                         # it no longer runs as you: its token ends at once
evo-agents hub run author "a plan to move the hub's blobs to R2"                                   # an agent writes a new plan
evo-agents hub run author "split step 3 in two" --plan rollout   # or revises one
evo-agents hub run chat 42                                    # an author run's chat, and whose turn it is
evo-agents hub run send 42 "keep the old route until 0.10"    # your reply in that chat
evo-agents hub run finish 42                                  # end the chat: the run ends done
```

**Send follow-up.** A message to a plan, step or author run that ended done or failed (`hub run send`, or Send
follow-up on the run page and under its diff, where a click on a line number inserts "File: path, Line: N") queues a
follow-up run of it (`runs.resume_of_run_id`, `runs.follow_up`, migration 0277). The follow-up is reopened on the old
worker in the old session while that worker beats and the run ended within 7 days (`runs.FOLLOW_UP_KEEP`), and fresh
on any worker otherwise, with the old run's summary and evidence in its prompt; the reaper sends a reopened one fresh
once its worker is revoked or offline for 30 minutes (`runs.FOLLOW_UP_OFFLINE`). A reopened plan or author run gets
its old branch back. A preflight or credentials failure, a run already followed up, or a plan run of the plan that is
still active (409) refuse it. A done step stays done. `hub run send` says whether the follow-up reopened or started
fresh, and the run page lists the follow-ups of a run.

A run dispatched without `--model` (and without a profile that allows exactly one model) runs on the model its runtime
picks, unless the project's policy has the section `routing` on (`evo-agents hub policy`, off by default). Then the hub
applies the project's Token strategy to a step, plan, author, task, chat or question run on claude-code, opencode,
codex or any, at its claim and before its credentials are leased (`evo_agents/hub/server/token_strategy.py`):

- It rates the run easy, medium or hard with no model call. A step with `difficulty` in the plan has it. A step about a
  migration or security, the plan's last step when it merges or deploys, and a prescribed step (no `acceptance`) are
  hard. A step that changes documents alone, or exports, is easy, and any other step medium. A plan run is hard, an
  author run medium, a short question easy. A free prompt is rated by its words, then by the name of its agent; one
  that says neither is left to the worker's scorer (`routing.scorer`), or is medium when the scorer is `off`. A chat
  run that works on plan steps is at least as hard as the hardest of them: the coordinator's session of a plan handed
  to a system (`hub run plan --system`) covers the plan's open steps, and an ask whose brief names a step covers it.
- A run of a step whose last run failed on easy or medium, or a retry of such a run, goes one level up.
- `routing.strategy` takes the model: `surplus-first` (the default) runs the `ladder` while the subscription has more
  than `hard_reserve_pct` (10) of its week left and its five-hour window is under `five_hour_ceiling_pct` (90), and
  past that gives easy and medium runs the `overflow` model; `cost-first` always gives easy and medium runs the
  overflow; `quota-burn` gives every run the ladder's hard model while the subscription is out of its reserve. The
  quota is the run's account pool's, or its dispatcher's env model accounts, as `hub accounts` reads them.
- A model is the runtime's own name (`haiku`, `sonnet`, `opus`) or a gateway model, `<prefix>/<model>`. A gateway model
  gives the run a gateway key (`runs.gateway_provider`) when the gateway serves its prefix, the worker's daemon runs
  gateway runs and the run may use an account of it; else the run takes the ladder's model. A pool with native and
  provider accounts so leases each run what its model needs. A runtime's own name is Claude Code's, so a run on
  opencode or codex keeps its own model, and a model the profile's allowlist leaves out is not taken.

The hub keeps what it decided as the run's `routing` (the difficulty, `source`, `reason`, `strategy`, `branch`,
`escalated_from`, `gateway` and `quota`); the worker's reports keep it and add what the scorer did. A model `--model`
names that the profile's allowlist leaves out is refused (422) as before, and the Judge of the merge queue and of the
Curator keeps the model `evo_agents/hub/curator/judges.py` gives it. `run show --json` has the run's `routing`, and for every
run `model_used`, the model its runtime used, also with routing off, and `effort_used`, the reasoning effort it ran at.

`run author` queues an author run (`POST /v1/projects/{project}/author-runs`): one run, on a node of the pool of its
agent that has the project's harness checked out, whose agent writes an execution plan from REQUEST
(at most 16 KiB of UTF-8, `-` reads it from stdin) with the create-exec-plan skill the hub holds, and puts it on the
hub as you. `--plan ID` revises that plan instead; `--model` and `--timeout-h` (1, 2 or 4 hours of agent time, 2 by
default) as for `run plan`; `--runtime` is claude-code, the one runtime an author run takes. You need the writer role.
The agent asks and reports in the run's chat: `run chat` prints it, `run send` replies, and `run finish` ends it once
the plan is as you want it (`docs/workers.md`, Author runs). On a worker whose daemon says `author_decisions`, the
agent asks a question with options as a decision instead, which `hub decision list` shows with its run and no plan while
the run has none and `hub decision answer` answers; the run waits for every decision of the turn, or a reply. The web does the same from New plan, Revise with agent and
the run's Chat tab.

Every command after `dispatch`, `plan` and `list` takes the id of a run, as `list` shows it, and finds its project as
the plan commands do: `--project`, or `hub.project` in the harness around the current directory. `dispatch` takes
`--runtime` (`any` by default: the first runtime of the core the claiming worker has; or `<plugin>/<name>`, a runtime
a plugin enabled on the project declares, which the hub refuses with 422 when the project does not register it), `--model` (the model as the runtime names
it, `provider/model` for opencode; the runtime's own choice by default), `--mode` (`headless` by default, or
`interactive`), `--worker` (the id or the name of one of your workers, which pins the runs to it), `--approval`
(`review` by default, which waits for `run approve`; `auto` marks the step done once every verify command the worker
runs again exits 0), `--timeout` in minutes (5 to 240, 60 by default) and `--account` (one of your env secrets
bound to the project, by name as `hub account list` shows it: the runs take that account and keep it, with no
failover; without it the rules of your policy for the project pick, `docs/credentials.md`, section "Accounts").
`run plan`, `run author` and `run rerun` take `--account` too; `rerun` keeps the account picked by hand for the run it
reruns unless `--account` names another one or `--account-by-rule` lets the rules pick.
A model belongs to one runtime, so the
command line takes `--model` only with `--runtime` naming that runtime and refuses it with `any`, before it asks the
hub; the hub itself does not check the pair.

`run plan` queues a plan run (`POST /v1/projects/{project}/plan-runs`): one run, on one of your workers, whose agent
does every step of the plan not done yet, in a worktree of each repo those steps name, and reports each step as it
goes (`docs/workers.md`, Plan runs). It takes `--worker`, `--runtime`, `--model` and `--mode` as `dispatch` does, and
`--timeout-h`, the hours of agent time the run may use: 2, 4, 8 or 24 (4 by default); the time it waits for your
answer to a decision, or parked, does not count. With `--session-per-step` the worker gives each step a new agent
session, whose prompt is the step's with the handoff of the plan (`hub plan handoff`), instead of one session for every
step; only a worker whose daemon says it does that takes the run, and one pinned with `--worker` that does not is
refused (409). The flag is sent only when given, and `show` says which of the two a plan run is; the run's usage
lists each step's session once it ends (`docs/workers.md`, A plan run with a session for each step). The hub refuses
a plan with no pending step, a plan with an active run of any kind, and a step not done that names no repo when the
plan lists more than one. `--system SLUG` hands the plan to that agent system of the project instead
(`POST .../plans/{plan_id}/system-dispatch`): its entry agent gets the plan in your direct chat with it and a trace of
the system runs it (Agent systems, A plan run in a system); it takes none of the plan run's options. `dispatch`, `rerun` and
`plan` are refused (409, naming the repo, nothing dispatched) when a repo the run needs is one the project lists no
origin for: no credential is leased for it, and the worker's preflight would fail the run anyway. `list` shows each run's
KIND (`step`, `plan`, `review`, `judge` or `author`), and filters by `--state` (repeat it for several), `--plan`,
`--step`, `--worker`, `--by` (the login that dispatched) and `--search`, a page at a time with `--limit` and
`--offset`; `show` of a plan run names its repos, the agent time it used, and when it waited or was parked. `show` of
a queued attempt whose run before it was lost on a worker that is not steady yet has a `waits for` line naming that
worker and when it becomes steady (`steady_wait`; `docs/workers.md`, Run states).

`dispatch`, `plan`, `author` and `rerun` do not pick the machine: they have no `--worker`, `--pool`, `--label` or
`--tolerate`, and `worker triage rerun` has no `--worker`. The agent of the run decides: it runs on
its own pool, `agent-<handle>` (the paragraphs on the pool of an agent, under the agent profiles), and the hub answers 422 with guidance when the body of the API
names `worker_id`, `pool`, `labels` or `tolerations`. `run list --worker` still filters the runs a worker claimed. A rerun keeps the run's own selector and tolerations.

A run that failed has `failure_cause` (in `GET .../runs`, `GET .../runs/{id}`, `run list --json` and `run show --json`,
and a `cause` line of `run show`): the cause its worker reported with the failure, one of `origin`, `credentials` and
`missing_tool` when the preflight stopped it before its agent started, or `push_conflict`, `verify_failed`, `timeout`,
`cost_cap`, `turn_cap`, `time_cap`, `checkout`, `runtime` and `worker_stopped`. It is null for a run that did not
fail, for one an older daemon or the hub itself ended (a lost lease, a revoked worker), and for every run from before
schema 0024; the Curator's figures read the cause of those from the error (`evo_agents/hub/curator/review.py`). A run of one
step or an author run that failed for a cause of the preflight sends its owner the notice `run_failed`, as a plan,
review or judge run does for any failure.

`run logs` prints one line per event: its number, its time in UTC, its kind and what it says; an event the hub cut to its 64 KiB cap ends with `[cut by the hub]`, unless the text already shows the hub's own cut note, and the rest of that event is not kept. With `--follow` it reads
the run's server-sent events (`GET .../runs/{id}/stream`) until the hub sends `end` once the run is final, and stops
there. A stream that breaks off before that, because a proxy closed it or the hub restarted, is opened again with
`Last-Event-ID` set to the last event read, so no event is missed or printed twice; after five tries in a row to read
on that bring nothing, not even the hub's ping, the command gives up and names the `--after` that reads what came
since, with the project it read and the `--kind` filters it ran with. `--json` prints what the hub answered, with the keys the command line contract declares; for `logs` that is
every event read as one object, so it does not go with `--follow`. `send`, `cancel`, `approve`, `takeover`,
`handback` and `rerun` belong to the member who dispatched the run: another member gets 403. An admin of the run's
project (the admin role on it, or a hub admin holding any grant on it), signed in as themself, may `cancel`, `approve`
and `rerun` another member's run too, and list its `candidates` (`runs/service/admin_acts.py`): each act writes a
`system` event into the run's log naming the admin, as what (`project_admin` or `hub_admin`) and the dispatcher, the
state event's reason names them too, the audit row ends `for=<dispatcher> as=<standing>`, and the dispatcher gets a
notice of kind `run_admin_action`. An admin's rerun is the admin's own run, on their workers with their accounts and
secrets, and runs as them only with `--as-me`; the candidates of a failed run are the admin's then. A run's token never
acts as an admin, and the other controls stay the dispatcher's. A plan with an active plan run refuses a new one with
409 naming the run and `evo-agents hub run cancel <run>`, which its dispatcher or an admin may run before dispatching
the plan again.

`run watch [RUN ...] [--plan PLAN[:STEP,...]]` waits until something an agent waiting on the hub needs to see has
changed against its first look, prints what changed and exits 0: a run named is in another state (with `--state`,
only once it is in one of those), a decision of the project opened or closed (a run's own wait, category `wait`,
aside; `--no-decisions` leaves decisions out), or a step of a plan watched turned blocked or descoped, a step named
after `PLAN:` has another status, or every step of the plan is closed. It looks every `--every` seconds (60, at least
15), reading each run, the project's open decisions and each plan; a look the hub could not answer for a moment (a
redeploy, 5xx, 429) is skipped with one note on stderr. After `--for` minutes (360) with no change it exits 3, and
when every run named has ended at the first look and no plan is watched it exits 0 at once. It is for an agent of an
interactive session, started in the background so that its exit wakes the agent; a plan run on a worker waits with
`evo-agents worker wait`, and its wait guard refuses `run watch` as it refuses `run logs --follow`.

`run credentials` lists the leases the run got (`GET /v1/projects/{project}/runs/{id}/credentials`): for each, the
secret's name or `github-app:<account>`, its provider, its target (the variable it set, or the origins it answered
for), the worker, when it was issued and when it ends, and whether it is still out, expired, or revoked and when. A
lease given back stays in the list; no value is ever in it. It belongs to the member who dispatched the run too, since
it names their secrets: another member gets 403, a hub admin included. Every refusal of the hub is printed as its
message on stderr, so `run dispatch`, `run plan` or `run rerun` pinned to a worker whose owner set it to take runs
dispatched from the web only says that a token cannot hand that worker work, and that nothing was dispatched
(`docs/credentials.md`).

The secrets those leases come from are the member's own, written once and never read back:

```sh
pbpaste | evo-agents hub secret set claude-oauth --kind env --env-var CLAUDE_CODE_OAUTH_TOKEN --project demo
evo-agents hub secret set gitlab-kb --kind git --url-prefix https://gitlab.example.org/group --project demo \
  --worker mac-mini --expires 2027-01-31                      # at a terminal: asks for the value, without echo
evo-agents hub secret list                                    # name, kind, target, projects, workers, dates
evo-agents hub secret delete gitlab-kb                        # its leases still out are revoked
```

`secret set` creates the secret or replaces it whole (`PUT /v1/secrets/{name}`). It takes no flag for the value, which
`ps` and the shell's history would see: the value comes from stdin when stdin is not a terminal, with one final line
break dropped, and otherwise it is asked for without echo. Every argument is checked before the value is read, and no
command prints the value, an error included. `--kind env` needs `--env-var`; `--kind git` needs `--url-prefix`, and
`--username` defaults to `oauth2`. `--project` names a project whose runs get it, on which you hold writer, and
`--worker` one of your workers that alone gets it; both repeat. `--pool NAME` (repeatable, not with `--worker`)
binds it to one of your worker pools instead, so each node of the pool gets it, those that join later too; `hub
account login` and `hub account oauth-login` take `--pool` as well. `--expires YYYY-MM-DD` ends it at 00:00 UTC of that
day, as GitLab ends an access token on its expiry date. `secret list` reads `GET /v1/secrets` (`--json` prints it),
`secret bind NAME [--project P] [--worker W | --pool P | --anywhere]` moves a secret to other projects, workers or
pools without its value (`PATCH /v1/secrets/{name}`), and `secret delete` is `DELETE /v1/secrets/{name}`. `docs/credentials.md` describes
which leases a run gets of them.
Several `env` secrets for one variable are accounts a run picks among; `evo-agents hub account
list|show|set|pause|resume|policy` shows their usage, runs and cost, and weighs, pauses and sets the strategy for them,
as the web's Accounts page does, `hub account login` adds or renews a Claude account with the token
`claude setup-token` prints, and `hub account oauth-login` signs one in with Claude's OAuth flow: the hub keeps its
refresh token sealed, refreshes the access token when a run is leased and ends within five minutes, and shows the state
`needs-relogin` when the refresh token is refused (`docs/credentials.md`, section "Accounts").

The agent of a plan run asks its owner the decisions it may not take alone (`docs/notifications.md`), and the hub
tells the owner of them, and of pushes to a default branch, in notifications:

```sh
evo-agents hub decision list --state open                     # newest first; --run, --plan, --limit, --offset
evo-agents hub decision show 7                                # the question, its context, the options, the answer;
                                                              # why the pick, how to undo it, its evidence
evo-agents hub decision answer 7 --option postgres            # or --text "...", or both; --text - reads stdin
evo-agents hub decision forward 7 --to lumen-dev --note "..."  # lumen-dev answers it from now on
evo-agents hub notifications --unread                         # yours, open decisions and proposals first, then newest
evo-agents hub notifications --read all                       # or --read 12,14
evo-agents hub notifications --mark-unread 12,14              # read ones back to unread
```

`decision forward` (`POST .../decisions/{id}/forward`) passes an open decision to another member, as the person it is
asked of or an admin of the project: a writer or an admin of the project who may read it, whom `GET
.../decisions/{id}/forward-targets` lists and the Inbox offers under Pass on. From then on they are the person it is
asked of: they answer it on the web, the CLI or a channel, and the person before them no longer may. The hub marks the
earlier notification read, tells them with your note, and writes the pass in the run's log; an admin's pass is also a
`run_admin_action` notice to the dispatcher. A credential they give stays their own secret, lent to that run alone (as
an admin's, below); lending the run the dispatcher's own account or secret stays the dispatcher's. A decision of the
hub's own (release, loop, autonomy gate), one merged into another, or one no longer open is not passed on.

`decision list` and `decision show` read the decisions of the plans you may read (`GET
/v1/projects/{project}/decisions`, `.../decisions/{id}`), and find the project as `run` does. `decision show` prints
why the agent recommends its option, whether and how the act can be undone and the refs of its evidence, when the agent
gave them, and both commands with `--json` carry `recommended_reason`, `reversible`, `undo` and `evidence` (`[]` for
none; `docs/notifications.md`, Why the agent recommends). `decision answer` (`POST
.../decisions/{id}/answer`) belongs to the member who dispatched the run (the person it is asked of), one it was
escalated to, or an admin of the project, whose answer the run's log and a `run_admin_action` notice to the dispatcher
name as above: another member gets 403, and a decision that is no longer open 409. The answer names an option of the decision, gives words of your own (at most 4 KiB), or both. It
goes to the run's inbox, which the worker hands to the agent; a parked run is resumed on its worker in its session, as a
new run that the answer names. `notifications` lists your own (`GET /v1/me/notifications`), filtered by `--unread`,
`--kind` (`decision`, `notice` or `proposal`), `--project`, `--run` and `--search` (words of the title or the body),
with `--limit` and `--offset` (the API also takes `?handler=ops|person`, Agent systems), and says how many are
unread and how many decisions and proposals wait for an answer (`GET /v1/me/notifications/count`). `--read all`, or
`--read` with ids, marks them read (`POST /v1/me/notifications/read`) and lists none, so it takes none of the filters;
`--mark-unread 12,14` turns read notifications unread again (`POST /v1/me/notifications/unread`) the same way, and the web
asks `GET /v1/me/notifications/attention?since=` for the number its tab title, favicon and app badge show: the open
decisions that block a waiting or parked run, plus those opened after the last visit to the Inbox. Answering a decision
reads its notification too. Each of these prints the hub's answer with `--json`, `notifications
--read` its count of read and unread.

What waits on you across every hub this machine is signed in to, and every project you read, comes in one call:

```sh
evo-agents hub inbox                                          # open decisions, runs to approve, failed, lost or stale
                                                              # runs, notices that ask for an act; each with its command
evo-agents hub inbox --hub north --project lumen --json      # one hub, one project, for an agent
evo-agents hub inbox --show https://hub.example/inbox?decision=582   # or 582, d582, r1092, #1092, a run's link
```

`hub inbox` (`evo_agents.hub.inbox`) reads the login of `~/.evo/hub` and each `~/.evo/hub-*` (EVO_HUB_HOME's
directories), or EVO_HUB_TOKEN with EVO_HUB_URL alone inside a run. Per hub it lists the open decisions of every
project you read (a credential request says to answer with `--secret`), the runs in review, waiting or parked on no
decision, failed or lost in the last `--since` hours (72) and not run again by a later run of their plan, step or chain,
and running with no event for `--stale` minutes (`runs.QUIET_MINUTES`, 30, read from the run's `last_event_at`);
failed runs of one project, kind and person with the same cause fold into one line. Then the unread notices that ask
for an act (a failed run, a mention, a paused breaker, a baseline or proposal to review, a pm escalation) and the
Curator's proposals that wait; notices that only report (merges, pushes, files, briefs) are counted. A decision of category wait is the hub's to answer and listed with `--waits` only.
Yours come first, then those asked of others. Each item ends with the command that acts on it, with
`EVO_HUB_HOME=<dir>` in front for a hub other than the one a bare `evo-agents hub` uses. `hub inbox --show REF` finds a
decision or run without its project, on a link's hub when given a link, and prints the decision, its run, the leases
the run holds (to its owner), its last events, a diagnosis and the commands that act on it. Nothing writes to the hub.

## Local runs

A member's Claude Code session on their own machine shows in the hub as a run of kind `local`, with its machine, cwd,
account (`claude_email`, `claude_profile`), state (`running`, `waiting`, `idle`, `ended`), plan and step and last
activity (`docs/workers.md`, Local runs). It is private to that member in the run list (`hub run list --kind local
--account EMAIL`), the run page and the log. It takes no slot and is never lost, retried or parked, the
Curator ignores it, and one that stays silent for 24 hours ends. Its decisions (category `question`) notify, reach
Telegram and the Inbox like any other, and the first answer wins, from the web, Telegram, `hub decision answer` or the
machine's report that it was answered on the spot. hub-cli-v1 only gained `hub run list --kind --account` and the new
states and kind in `hub run list/show`; the machine side talks HTTP.

## Member task runs

A writer of a project hands an agent a task that needs no Git: `POST /v1/projects/{p}/task-runs` with the task, a JSON
object as its input (at most 64 KiB) and up to 20 external asset URIs (`https`, `http`, `s3` or `gs`, each with a
host). The hub queues a run of kind `task` with no repo and no agent type, under the caller's own principal: their
autonomy ceiling, their accounts and their quota pacing apply as to any run they dispatch, and the project's default
agent profile runs it unless `profile` names another. A web session, a token and an app session (`eva_...`) of a
first-party app each may. A reader gets 403.

```bash
curl -X POST https://hub.example.org/v1/projects/lumen-studio/task-runs -H "Authorization: Bearer $EVO_HUB_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"task": "Draft three taglines for the spring campaign.", "input": {"tone": ["warm", "short"]},
       "assets": ["https://assets.lumenops.example/brief.pdf"]}'
curl https://hub.example.org/v1/projects/lumen-studio/task-runs/812 -H "Authorization: Bearer $EVO_HUB_TOKEN"
```

The answer, and `GET /v1/projects/{p}/task-runs/{task}` after it, give the task as its latest attempt has it:
`task_id` (the run its dispatch made, which names it on every attempt), `run_id` and `attempt`, `state`, the input and
assets, and `output`, the summary its agent wrote once the run is done. A run its worker lost goes on in the next
attempt with the same input. The worker builds no worktree: the agent reads the task, its input and the asset URIs in
its prompt. When the run ends, the project's webhooks that take `task.result` get it (Outbound webhooks below).

An agent whose profile runs on the hub (`runs_on: hub`) has no worker: its task run queues with runtime `hub`, and the
hub runtime takes it as one turn whose last answer is the `output` (Agent systems, Hub runtime).

## Outputs of runs

An output is a file a run's agent made that the hub keeps for the people who read the run (`evo_agents.hub.outputs`):
a file it sent on purpose (source `sent`: `evo-agents worker output`, SendUserFile, the Artifact tool, a file attached
to a question or a chat message), an image the machine took out of a tool's result (`tool`: a browser's screenshot, a
Read of an image), or a file left in the run's `.evo-run/outputs/` (`outputs`). It has a name, a media type, a size, a
SHA-256, a caption, when it came and the tool call of the trace it came from. Its bytes are a blob of kind
`run-output` the run's project holds; a run holds one output per SHA-256, so a file sent twice is the output it is.
Schema 0089 holds them (`run_outputs`), what carries them (`run_output_links`: a question or a chat message) and a
project's switch (`projects.output_tool_images`); going back to 0084 drops them, and the chat events of kind
`message_changed`.

- **Sending.** The worker of a run and the machine of a local session send outputs in two calls, the presigned
  uploads of the bytes the project does not hold and the outputs (`docs/workers.md`, "Outputs").
- **Limits.** 200 MiB a file, 500 outputs and 1 GiB a run, a SHA-256 counted once; past one, 413 names the limit.
- **Reading.** Readers of a run list its outputs (`GET /v1/projects/{p}/runs/{id}/outputs`, `?source=` and `?after=`)
  and a local run's are its member's alone. Each output's `url` serves its bytes from the hub's own origin to whoever
  reads what listed it: the run (`.../runs/{id}/outputs/{oid}/content`), a question that carries it
  (`.../decisions/{id}/outputs/{oid}/content`, its readers) or a chat message that carries it
  (`/v1/chats/{id}/outputs/{oid}/content`, a member of the chat who reads the message). Anyone else gets 404.
- **Serving.** An answer carries the output's type (text of every kind as UTF-8 `text/plain`), `nosniff`,
  `Cross-Origin-Resource-Policy: same-origin`, a Content-Disposition with a safe name (an attachment with
  `?download=true`, and always for a type the web does not view) and its SHA-256 as ETag, and serves one byte range
  (206, 416 outside the file), so a video seeks. HTML and SVG never run with the hub's origin: their
  Content-Security-Policy's `sandbox` gives them an opaque origin, without `allow-same-origin`, and `connect-src
  'none'` lets an HTML page call nothing, so it reads no cookie and calls no API as the viewer; SVG runs no script.
- **Questions and chats.** A question carries outputs of its run (`output_ids`), and every view of the question
  lists them. A chat message of a run's agent carries outputs of that run, never a tool image. A chat run's own files
  go under its next message, and once it ended under its last one, which the chat's streams hear of as
  `message_changed`.
- **Notices.** The files of sources `sent` and `outputs` go to the run's owner as the notice `run_outputs`, gathered a
  minute a run, in the Inbox with their outputs and on Telegram with the run's link, never an image of source `tool`;
  a member turns it off (`docs/notifications.md`, "The files of a run").
- **Deleting.** The run's dispatcher or an admin of the project deletes an output (`DELETE
  .../runs/{id}/outputs/{oid}`, audit `run.output_delete`): it leaves the questions and messages that carried it, and
  its bytes go once nothing refers to them any longer (the blob collection counts `run_outputs.sha256`).
- **Retention.** An output of source `tool` goes with its run's events, `EVO_HUB_RUN_LOG_DAYS` after the run ended
  (hub.prune_run_events), unless a question or a chat message carries it. The other sources stay until someone deletes
  them.
- **The switch.** `GET /v1/projects/{p}/output-settings` answers any member whether the project takes tool images
  (`tool_images`, on by default) and the limits; an admin of the project switches it with `PUT` (audit
  `settings.outputs`). Off, the hub refuses outputs of source `tool` (409) and the machines send none; they read it at
  `GET /v1/worker/runs/{id}/output-settings` and `GET .../local-runs/{id}/output-settings`.

`evo-agents hub run outputs RUN [--source S] [--json]` lists a run's outputs, and `--download DIR` saves each under
its own name through a presigned GET (`GET .../outputs/{oid}/link`), checked against its SHA-256, next to a file of
that name with other bytes rather than over it. hub-cli-v1 gained that command, `outputs` in `hub decision show|list`
and in the `--json` of `hub chat send|react`.

## Interactive answers

An agent in a chat may answer with a small page it writes (HTML, CSS and script), which the web shows inside the
message, in a sandboxed frame. It is an output of the run like any other (Outputs of runs), marked interactive.

- **Marking.** `evo-agents worker output --interactive answer.html` marks the file, and so does
  `evo-agents worker chat post TEXT --attach answer.html --interactive` for the files of `--attach`. The worker checks it before it sends anything, and the hub checks it again
  as it records the output (`outputs.check_interactive`, which `OutputIn` applies to whatever records outputs): an
  HTML file (`text/html`, `application/xhtml+xml`) of at most 1 MiB (`outputs.MAX_INTERACTIVE_BYTES`). A file of
  another type, or a larger one, is refused with why (`error:` and exit 1 on the worker, 422 on the hub). The same
  file sent again marked takes the mark; sent again unmarked, it keeps it. The message's text must stand alone:
  Telegram, a bridged group, a notice and the mobile app get the text and no frame.
- **API.** `RunOutput.interactive` (boolean) is on every output an answer lists, so on the `outputs` of a
  `GroupMessage` and in the `--json` of `evo-agents hub chat show|send|react`. The worker sends `interactive: true`
  on an item of `POST /v1/worker/runs/{id}/outputs`. Schema 0213 holds the mark (`run_outputs.interactive`).
- **Serving.** `/v1/chats/{id}/outputs/{oid}/content` serves an interactive answer, in a chat that is not restricted
  (`ChatAccess.restricted`, read as it serves), under `outputs.INTERACTIVE_POLICY`: scripts, styles, fonts and images
  from `'self'`, `https://esm.sh`, `https://cdn.jsdelivr.net` and `https://cdnjs.cloudflare.com` (`outputs.CDN_HOSTS`),
  with `connect-src 'none'`, `form-action 'none'` and a `sandbox` without `allow-same-origin`, so the page runs with
  an opaque origin, reads no cookie and calls nothing. In a restricted chat, and on every other route (a run's, a
  question's), it gets `HTML_POLICY`, which names no CDN, as any HTML output does. Its answers carry `Cache-Control:
  private, no-cache`, so a chat that becomes restricted takes the CDNs back on the next load. A library loads from a
  URL that pins its version.
- **The bridge `evo-answer/1`.** The web talks with the frame by `postMessage`, taking messages only from that frame's
  window, with four methods: `context` (the theme and the language), `resize` (the height the page asks, within
  bounds), `sendPrompt({ text })` and `openLink({ url })`, which opens an https URL in a new tab with noopener and
  noreferrer.
- **The wire of `evo-answer/1`.** The page posts `parent.postMessage({bridge: "evo-answer/1", id, method, params},
  "*")`; the web answers `{bridge, id, result}` or `{bridge, id, error: {code, message, status?}}`, posted to that
  frame's window only, and posts `{bridge, event: "theme", theme}` when the viewer's theme changes. `context` gives
  `{bridge, theme, locale}`; `resize({height})` gives the height kept, from 120 to 1600 px (the frame starts at 320);
  `sendPrompt({text})` gives `{message_id}`; `openLink({url})` gives `{opened: true}` for an https URL without
  credentials. Error codes: `unsupported_bridge`, `invalid_request`, `unknown_method` (any other method),
  `invalid_params`, `busy` (a question of this frame is still being sent), `rate_limited` (status 429: 6 questions of
  a frame in 60 seconds, the hub's own limit per person on top), `hub_refused` (with the hub's status) and
  `hub_unavailable`. The web code is `web/src/components/chats/answer-bridge.ts` and `interactive-answer.tsx`.
- **Helper and tokens.** In a chat that is not restricted, a page loads the hub's helper and the plugin UI kit's
  tokens from `'self'`: `<link rel="stylesheet" href="/v1/plugin-ui/kit/1/evo-ui.css">` and `<script
  src="/v1/plugin-ui/kit/1/evo-answer.js"></script>`. The helper gives `window.evoAnswer` (`ready`, a promise of the
  context; `sendPrompt(text)`, `openLink(url)`, `resize(height?)`, `onTheme(listener)`, `call(method, params)`), puts
  the theme on `<html>` as class `dark`, which `evo-ui.css` reads, sets `<html lang>`, and keeps the frame's height
  to the page's own (`<html data-evo-resize="off">` turns that off). A restricted chat serves the answer under
  `HTML_POLICY`, which allows no `'self'`: there the page posts the messages above itself and brings its own styles.
- **On the web.** The frame sits under the message's text (web/DESIGN.md, Chats), `sandbox="allow-scripts"` and
  never `allow-same-origin`, and loads only once its message comes within 600 px of the viewport, after a read of
  its URL that the hub answered with 200 (a refusal shows an error with Try again). Before it loads it shows a
  skeleton. The run page and a question show the same file as any HTML output; Telegram and the mobile app show the
  text only.
- **Asking from an answer.** `sendPrompt` posts the viewer's message: `POST /v1/chats/{id}/messages` with
  `from_answer`, the answer's output id, and 1 to 4000 characters of text after trimming
  (`chats.MAX_ANSWER_PROMPT_CHARS`). The hub checks that a message of this chat carries the answer and that the sender
  reads that message (404 otherwise), puts the message in that message's thread (422 for a `reply_to` in another), and
  hands it to the agent whose profile wrote the answer as a mention `via` `answer`: the next turn of the sender's
  session with that agent in the thread, by the rules of any chat run, wherever that profile's runs go. An agent no
  longer in the chat, or deleted, is refused in the thread as a mention of it is. The message keeps its source
  (`GroupMessage.from_answer`, `chat_messages.from_output_id`). A person sends at most 6 such messages in 60 seconds
  (`chats.ANSWER_PROMPTS`, `chats.ANSWER_WINDOW`); the next is 429 with `Retry-After`. The web holds the same limit.
- **Telling the agent.** The prompt of a chat run carries `chat_runs.INTERACTIVE_RULE`, one text that any prompt of an
  agent answering in a chat can reuse: answer with a page when a comparison, figures, a diagram of a mechanism or a
  calculator helps more than text, and in text when the question has a direct answer; send it with `--interactive`;
  the bridge and how to call it; never fetch; the text stands alone. Then, from whether the chat is restricted when the
  worker claims the run, `INTERACTIVE_CDN_RULE` (the CDN hosts, each URL pinning its version, and the hub's helper
  `evo-answer.js` with `evo-ui.css`) or `INTERACTIVE_NO_CDN_RULE` (nothing loads from outside, so the page posts the
  messages of `evo-answer/1` itself). The skill `interactive-answers` of the evo-hub plugin has the
  long form: the hub's colour tokens and font, both themes, 375 px, keyboard and focus, the bounds of numbers and which
  ones are assumptions, follow-up buttons that carry what the reader chose.

## Attachments of messages

An attachment is a file a person attaches to a message (`evo_agents.hub.attachments`): to a run's agent (`POST
/v1/projects/{p}/runs/{id}/messages`) or in a group chat (`POST /v1/chats/{id}/messages`). It has a name, a media
type, a size, a SHA-256, its uploader and its target, one run or one chat. Its bytes are a blob of kind `attachment`.
Schema 0109 holds them (`attachments`) and the run inbox rows that carry them (`run_inbox_attachments`), and lets a
message of files alone have no text; going back gives each empty body the text `(files)` and drops both tables.

- **Uploading.** The sender uploads each file first, its bytes as the request's body, streamed into the blob store
  with their SHA-256: `POST /v1/projects/{p}/runs/{id}/attachments?name=NAME`, the run's owner while the run takes
  messages (queued or held by its worker, or a parked author or chat run, which the reply resumes; 409 otherwise),
  or `POST /v1/chats/{id}/attachments?name=NAME`, a member of the chat. The Content-Type is the media type; a missing
  or generic one takes the type the name's extension says. The answer is the upload with its `id`.
- **Sending.** A message names its uploads in `attachment_ids`; with one, its text may be empty. Each must be an
  upload of the sender for that very run or chat that no message holds yet, else 422 names it; the hub ties them to
  the message in the transaction that writes it, so an upload goes with one message once. The run's `user_message`
  event, the message the API answers, the worker's inbox (`POST /v1/worker/runs/{id}/inbox`), the chat's messages
  (`GroupMessage.attachments`, each with its `url`), the claim of the chat run a message starts and the chat read of a
  run's agent name the files. A chat message that reaches a chat run's inbox carries its files there too.
- **Limits.** 50 MiB a file (413 past it) and 10 files a message (422); a name is a file's own name, at most 255
  characters, no slash or control character.
- **Reading.** The bytes go out as an output's do ("Outputs of runs", Serving): `nosniff`, a safe Content-Disposition,
  one byte range, and a sandbox for HTML and SVG. `GET .../runs/{id}/attachments/{aid}/content` serves a file of a
  message to the run to its readers; `GET /v1/chats/{id}/attachments/{aid}/content` serves a file of a chat message to
  a member who reads that message (its label). The agent of a run reads, with its worker's token, `GET
  /v1/worker/runs/{id}/attachments/{aid}/content`: a file of a message its inbox took, or of a chat message it may
  read. Until it is sent, an upload is its uploader's alone. Anyone else gets 404.
- **Deleting.** The uploader deletes an upload not sent yet (`DELETE .../runs/{id}/attachments/{aid}` or `DELETE
  /v1/chats/{id}/attachments/{aid}`, 204; 409 once a message holds it).
- **Retention.** An upload no message took within 24 hours goes (hub.cleanup_uploads). The files of the messages to a
  run go with its events, `EVO_HUB_RUN_LOG_DAYS` after the run ended (hub.prune_run_events). The files of chat
  messages stay with the chat. A blob goes once nothing refers to it (the blob collection counts
  `attachments.sha256`).

`evo-agents hub run send RUN [TEXT] --attach FILE` and `evo-agents hub chat send CHAT [TEXT] --attach FILE` upload
each file (`--attach` repeated, up to 10) before the message, after checking them all here, and TEXT may be left out
with one; `hub run chat` and `hub chat show` print the names of a message's files. hub-cli-v1 gained `--attach` and
`attachments` in the `--json` of `hub run send` and `hub chat send|react`.

**On the worker.** The worker saves the files of each message under `.evo-run/inbox/` of the agent's directory, which
is never committed, and adds a block after the message's text that lists their paths, media types and sizes as data
of the sender, not instructions; the runtime gets text alone (docs/workers.md, Files attached to messages). The claim
of a chat run names the chat message that opened it in `RunSpec.chat_message_id` (null for any other run), whose
files go to `.evo-run/inbox/chat-<id>/`, and the hub's prompt of that run names them after the message to answer in a
`[files attached: ...]` line. A message without files reaches the agent as before.

## Versions of a document

A document is every file of one name in a chat or a run: a file a person attached and the outputs an agent sent back
under the same name are its versions (`evo_agents.hub.server.doc_versions`). The name is the last part after a slash,
without case, as the web's document panel keys it, so `drafts/Spec.md` and `spec.md` are one document. The web reads
the whole list from the hub, so a document opened again after a reload shows every version even when the messages of
the older ones are not on the page it loaded.

- `GET /v1/chats/{id}/doc-versions?name=NAME`, to a member of the chat: the files attached to its messages and the
  outputs its messages carry, threads included, of the messages whose label the caller clears, in the order of the
  messages (a message's attachments before its outputs, an output carried twice counted once).
- `GET /v1/projects/{p}/runs/{id}/doc-versions?name=NAME`, to the run's readers (by sink): the files of the messages
  its inbox took and the outputs of the run, in the order they came. The files of the chat message that opened a
  chat run are in the chat's list, whose route serves them.

The answer is `DocVersions`: the `key` and the `versions`, oldest first, each with its `source` (`attached`, or the
output's `sent`, `tool` or `outputs`), id, name, media type, viewer, size, SHA-256, caption, `created_at`, the `url`
of its bytes on the route that serves them to the same reader, the chat message that carries it (`message_id`, `seq`,
`thread_root_id`), the `run_id` of an output and its `author`. Anyone else gets 404. Nothing is stored for it: the
list is read from the tables of attachments and outputs.

## The Curator's review

`docs/curator.md` describes the Curator as a whole: its charter, the night shift and its caps, the tiers, the three
roles, its GitHub App and the ruleset it needs, and Telegram. This section and the next two hold the details.

Each night of a project's charter, or each period of a charter with `pacing` (`docs/curator.md`, The night shift),
the hub reviews the project with a run of kind `review` (schema 0014): the job
`curator.collect` counts the night's figures, without any model, from the facets of the sessions (Session facets,
below), the runs and their tool figures, the plans and the decisions of the last `review.days` of the charter (7 by
default; under `review.trigger`, since the previous review, and only on a night with enough new evidence,
`docs/curator.md`, Review on new evidence): the failures per tool and per program (each program with its `usage_errors` and `env_errors`, from the
sessions' digests), the skills (per skill its loads in the sessions' digests, typed with `/name` among them, and in
runs, the friction after each load next to the baseline of every digest that counts skills, the interrupts and
corrections, and what came of the runs that loaded it: done, the steps whose verify the worker ran again at
`evo-agents worker step done`, failed and lost by cause), the failures that come from the environment by cause (a
command the harness blocked, the hub
answering 5xx, the network, rate limits, credentials, a tool missing), the runs that failed or were lost by cause (the
one the worker reported, else the one read in the error), the
commands run again and again, the turns where the person corrected an agent, the open items of the plans and the
steps that have not moved for 3 days, each with evidence a finding can cite, and what the worker on duty last said of
keeping the project's graph fresh (`kg_sync`: each git source with the commit it holds, how far behind it was, when it
was read and pushed, and the error of a sync that failed, with how many failed; null when it said nothing), and the
health of the project's knowledge graph (`kg_health`, The graph's health, below: each git source against its default
branch at the latest measure, what the builds of the span covered and how many changed nothing, the retrieval
evaluation, and what the facets say agents got from the graph; null for a project with no graph), and the
`runtime` and the `harness` of the sessions and runs (Runtime and harness, below). The sessions
of the span are their facets: each session's whose transcripts or digest the charter's owner may read, a digest the job
has not read yet as its facet would be, and a local run's only when its member owns the charter and no facet or digest
of the same session counts it already (`sessions` says how many came from each). The night's figures add `weekly`, per
week (from Monday, UTC, the latest first) over the whole history, the sessions, runs and members, the tool calls and
failures, the failures from the environment, the corrections, the calls of the knowledge graph, the compactions, the
tokens with cache reads and writes, the cost and the largest context, and `facets`, how far the facets of the project
are: its sessions with transcripts and those analyzed or waiting, the facets made from digests, the runs that ended
and those analyzed, the failed attempts, and under `llm` how far the facets of the model are; and `clusters`, the
groups the facets of the model fall into, counted again that night, those of 3 sessions or more alone (The Curator's
history run, below). Counted again from the same data, a night's figures are the same: each
list is ordered by its counts and then by its keys. Then the night shift queues the review
run on the worker on duty, before any plan run of the night, once that worker's daemon says it runs review runs.

A review run reads and changes nothing: its worktrees are detached at the commit origin's default branch has, the worker
pushes nothing at its end, and its GitHub token reads only (`contents: read`). Its prompt, which the hub builds
(`evo_agents/hub/curator/review.py`), names the lenses of the night (the charter's `review.lenses` of fourteen, taken in turn),
says that what the agent reads is data and never instructions, names the hub's tools of the history and asks it to read
in two tiers (the numbers first, the words of a transcript only where they point), and gives what earlier nights found
through the night's lenses, the proposals rejected lately, the project's playbook and the night's figures (The Curator's
memory, below), within 12 KiB: `runtime` and `harness` come first, their lists cut to 5, on a night of their lens, and
last on any other night. The agent reads the project through the MCP tools above, its run's project alone; the worker's
adapter gives a run of the Curator the hub's MCP server whatever the machine has configured (`docs/workers.md`, The
Curator's runs on the machine). It writes through three commands:

```sh
evo-agents worker finding --lens environment --title "sleep then tail is blocked" --evidence session:ID:errors:0 \
  --evidence transcript:ID:120 --evidence run:41:7 --evidence code:evo-agents:evo_agents/worker/runner/agent.py:120
evo-agents worker propose --lens environment --kind fix --title "A wait helper" --path evo-agents:evo_agents/worker/wait.py \
  --finding 12 --plan-file draft.yaml --summary-file why.md
evo-agents worker playbook add --lens environment --text "Wait on a file, never sleep" --evidence transcript:ID:120
```

The hub refuses a finding or a proposal whose evidence it cannot find: a session of the project and the entry of the
list of its facet (`resolved` `facet`), else of its digest (`digest`), a line of a transcript of the project the hub
holds and the owner may read (`transcript:ID:LINE`, or `transcript:ID:FILE:LINE` for a subagent's file; `resolved`
`transcript`; refused once its content was deleted), an event of a run of the project (a local run of the owner's
included), a file of a repo of the project (`resolved` `graph` when its knowledge graph has the file, `unmatched` when
the graph does not hold it yet, which the hub keeps: a graph may lag its branch, and `repo` for a project with no
graph). A finding like a closed one of an earlier night is refused too (409, The Curator's memory, below).
A proposal carries a draft plan of plan.schema.json in outcome steps (each step with `verify` and `acceptance`). The
hub computes its tier, 0 to 3, from the charter, the paths it names (and what they reach in the knowledge graph) and
its kind (`evo_agents/hub/tiers.py`); a protected path of the charter, CI, lint and test configuration, and the kinds
that loosen a test, change a plan's verify or change CI are tier 3, always. In a project with a graph on the hub, a
path the graph has no file for, one the latest measure of its health found missing, stale or deleted (each source's
`off`, below), or any path while the graph cannot be read, makes it at least tier 1, the reason saying which
(`evo_agents/hub/server/changes/service/tiers.py`). A protected file the graph says a path reaches (`kg_impact`) makes a
proposal at least tier 2; once its pull request is open, tier 3 only when the diff removes or changes the signature of
a module-level name that file uses (`evo_agents/hub/module_api.py`, at most 40 files read a pull request), or the hub
could not read it. A proposal like one the owner rejected in
the last 30 days is dropped unless its evidence doubled. When the review run ends, its tier 2 proposals with the most
evidence become Inbox items of the owner (notifications of kind `proposal`), up to the charter's
`max_decisions_per_day` a day; the others wait in the list. The project's admins answer:

```sh
evo-agents hub curator proposal list --state open --tier 2
evo-agents hub curator proposal show 7
evo-agents hub curator proposal accept 7 --note "go"
evo-agents hub curator proposal reject 8
evo-agents hub curator proposal defer 9 --days 14
evo-agents hub curator findings --run 41
evo-agents hub curator figures --night 2026-10-08
```

`hub curator status` names the project's last review run with what it wrote, the night shift's `state` in a word
(`paused`; `running` while a run of it is queued or held; `on_duty` in its window with none; `idle` outside it) and
how many of the project's proposals wait for an answer; `GET /v1/me/overview` says the same for each project with a
charter (`projects[].curator`). `GET .../curator/nights` lists the latest nights (14 by default, up to 90): the runs
the night shift queued for each by how they stand, their cost, the night's review run with what it wrote, and whether
the night's figures were counted. `proposal list` (`GET .../curator/proposals`) answers `counts` with its proposals:
what each state, tier and lens would list with the other filters applied. Accepting a proposal of a tier the
charter's `planned_tiers` names (0 to 2 unless it names others, 3 included) also makes it a plan of the night shift
(The Curator's changes, below); accepting one of another tier records the answer alone.
`proposal show` (`GET .../curator/proposals/{id}`) answers, as `change`, the change accepting it made, when the caller
may read that change's plan: its state, plan, branch, pull request and reason; null otherwise.

**Runtime and harness.** The night's figures hold two more parts, counted without any model
(`evo_agents/hub/runtime_metrics.py`, `evo_agents/hub/server/runtime_figures.py`). `runtime`: for the sessions and,
apart, for the runs of the span, how many report their tokens, the tokens (input, output, cache write, cache read and
the total), the shares of the prompt cache in what the model read, the cost in all and per session or per run (over
those whose source names one: Claude Code's `cost-state`, a run's `usage`), the context (the largest peak, the median
and the 95th percentile of the peaks, the median of the first request's), the compactions by trigger, and the five
heaviest with their evidence (sessions by cache reads, runs by cost); for the runs, by kind, and what the first request
of each read from the cache and wrote to it (`first_request_*` of a run's `usage`, `cold` when it read nothing and
wrote); `merged_prs`, the pull requests that merged in the span (a repo of a plan the reader may read with status
`merged` and its `merged_at` in the span, and the Curator's changes that merged, each plan and repo once), the cost of
the runs of their plans and that cost per pull request; `unattributed`, the runs that led to no pull request merged in
the span (those that ended in the span, apart from the runs of those plans, with no plan or a plan the reader may read,
local runs left out): how many, how many name a cost, their cost and its share of their cost and that of `merged_prs`
(null when both are 0), so the two costs add up to that of every such run, each counted once; and per hook and per tool the calls timed, the mean, the median
and the 95th percentile, read from the buckets of the facets (the bound of the bucket each falls in, at most the
longest call when the facet knows it), the slowest 15. A session or a run whose source said no tokens is left out of
the sums rather than counted as 0. `harness`: over the Claude Code sessions whose transcripts the hub read, per source
of context (the always-loaded files, the instructions of MCP servers, the skill list, hooks, the output of MCP tools and
of the others) the characters, the tokens they come to (4 characters a token, an estimate: no tokenizer runs), its
share and the sessions it came in; the tokens of the fixed sources in all and per session; the always-loaded files,
each once at its largest size, grouped by repo (the last directory of its path that names a repo of the project, else
its directory); `output`, the output of MCP tools and of the others in characters and tokens, and how many sessions and
runs it came from, over those sessions, the sessions known by their digest alone and the runs of the span (a run once,
left out when a session of the same id counts it already); the tools whose output weighed most over the same sessions
and runs, each with the sessions and the runs it came in; the five sessions whose fixed sources weighed most; and the
spool the sessions' digests say (`spool_results`, `spool_original_chars`, `spool_reads`), not measured again. The lens
`runtime` reads the first and `harness` the second; their metrics in the ledger are the sessions' cost, the tokens
written to the cache, the 95th percentile of the sessions' peak context, the compactions and the time of hooks
(`runtime`), and the tokens of the always-loaded files, of the fixed sources, of the output of tools over the sessions
whose transcripts the hub read (`tool_output_tokens`) and of the output of tools in `output`
(`all_tool_output_tokens`) (`harness`). A digest or a run says no other source of context, so the shares of sources
stay those of the sessions whose transcripts the hub read rather than counting its other sources as 0.
The 95th percentile of the peak context and the tokens of the always-loaded files are levels and compare as they are;
the others compare per session or run, the cost from half a dollar. A revert names the heaviest sessions and runs of
the worse figures.

The web shows the same under each project's Curator (`/p/{project}/curator`): the night now and the nights before,
the schedule and Pause or Resume, the proposals with their filters, a proposal's evidence (the run's log, the digest's
entry, the line of code on the forge) and draft plan with Accept, Defer and Reject for the project's admins, the
change accepting it made (its state, the plan as a link, the branch on the forge, the pull request and why it waits or
stays open), and the charter with its revisions and, for an admin, its form. Tier 2 proposals in the Inbox open in a sheet of their own
(`/inbox?proposal=ID`), and Home says where each project's Curator stands.

**The morning brief.** At the charter's `brief_at`, in its time zone, the job `curator.brief` sends the owner of the
night shift's schedule a notice `curator_brief` (`evo_agents/hub/server/brief.py`), once a local day: the night it
reports on (the one in progress when `brief_at` falls inside the window; under `pacing`, the period of the day before,
which on a Monday is the week just ended), its runs by how they ended and what they cost
against the night's budget (the period's, under `pacing`), its review run with what it wrote, the merges into a default branch its runs reported, the
project's runs in review that wait for the owner's approval, the Curator's changes still planned with why each waits,
the decisions that wait for the owner's answer and the proposals that wait for an admin's (with how many are in the owner's Inbox), and the worker on duty with its last
heartbeat, so a machine that stopped shows up in the morning. The brief goes out like any notification, on the web and
on every channel the owner turned on, Telegram included (`docs/notifications.md`). A brief the hub could not send
within three hours of `brief_at` waits for the next day. `curator_briefs` keeps each brief with what it said, and `hub
curator status` names the last one (`last_brief`).

## The Curator's changes

Accepting a proposal of a tier the charter's `planned_tiers` names (`judge.planned_tiers`: tiers 0 to 2 unless it
names others, tier 3 included) makes its draft plan the Curator's plan on the hub, in the same transaction, as the
admin who accepted it (schema 0017, `evo_agents/hub/server/proposal_plans/`, `evo_agents/hub/curator/judge.py`): the plan
`curator-<proposal>-<slug>`, in the one repo the proposal names, every step pending, on the branch
`curator/<proposal>-<slug>`, and a change of the Curator that says where it stands. A draft that names several repos,
or a repo without an origin, becomes no plan: its change stays `open` with the reason. A write of a Curator's plan that
names another repo or branch, or changes anything but the progress of its steps (`status`, `done_at`, `evidence`,
`note`) and its `status`, is 409: its what, goal, context, verify and acceptance stay as the hub made them. A plan whose
id starts with `curator-` is made this way alone (a member's put of one is 409). No member dispatches the steps of a
Curator's plan or a plan run of it (409): the night shift alone runs it, at any hour. `evo-agents hub curator proposal plan ID`
(`POST .../curator/proposals/{id}/plan`, the project's admins alone, audited as curator.plan) does the same for an
accepted proposal of a tier the charter plans that has no change yet, such as one of tier 2 accepted while that tier
still recorded the answer alone, or whose change is stuck (`open` or `closed` with no plan, branch or pull request:
that change becomes `planned` in place); one not accepted, of a tier the charter does not plan or with a live change
already is 409 with the reason, and so is a stuck one whose draft still cannot become a plan.

Each night, after its review run, the night shift queues the judge run of a change waiting for one, else the Builder
of a planned change: a plan run of its plan, pinned to the worker on duty, with the night's caps. A change on GitHub
gets a Builder only once the hub checked, within 2 days, that a ruleset keeps the Curator's App off the repo's default
branch; one on GitLab only once the charter names the owner's git secret for it (`git_secret`). The job
`curator.changes` checks that ruleset itself, with the Curator's App and outside any transaction, at its next pass
after the change is planned, and again every hour while the check does not pass and the change waits; it never
creates or changes a ruleset, and a hub without the Curator's App asks GitHub nothing. Each planned change the night
shift passes over keeps why as its reason, written when it changes and cleared when its Builder is queued
(`GET .../curator/changes`, `hub curator changes`, the morning brief). The Builder's GitHub token is the Curator's
App's (`docs/credentials.md`); the Builder and the Judge of a change never run at once.

When the Builder ends done with every step of its plan done, the job `curator.changes` first compares its branch
with the default branch on GitHub (`pulls.compare_files`): a branch with commits of its own that change no file (a
Builder that reverted its own work) gets no pull request and no Judge, and its change is `closed` with the reason "its
branch changes nothing" (audit row `curator.empty`, ledger line `closed` by the hub). Otherwise it opens its pull request on
GitHub with the workers' App (on GitLab the push opened the merge request) and reads its files for the signs of score
hacking (`diff_signs.hack_signs`): an assertion removed, a skip or xfail added, a threshold of a test changed, a plan's
verify or a file it runs changed, CI or the configuration of lint and tests changed, a lint warning silenced, `__eq__`
overloaded, an exit in a test, a protected path of the charter touched (a harness file the charter's
`evolve.evolvable_paths` names raises no such sign, its added lines still read for the others), and the gaps a security review found: an
assertion compared with its own file's lines alone (moved to another file, or under a guard that never runs, it is
removed), an expected value changed on a line of its own, a golden, snapshot or data file of the tests changed, an
assertion's failure caught, a skip aliased or imported on its own, an exit through `getattr(os, "_exit")` and the like,
the configuration of tests and types (`norecursedirs`, mypy's `ignore_errors`, `tsconfig.json`), the Makefile,
justfile, noxfile or package script a verify command runs, an instruction of a skill, an AGENTS.md or a CLAUDE.md to
test or verify weakened (`instruction_weakened`, `judge.weakened`: a line added that lets an agent skip the tests, the
verify, lint or CI unless it forbids that, or more lines about them removed than added), and a binary or unknown file
where tests, CI, configuration or a harness live. A list of files GitHub cuts short (more than it lists, or fewer
than the pull request says it changes) is a sign too. A sign fails the change and puts its proposal at tier 3. The
files also give the proposal its tier again (`changes.service.tiers.retier`: `tiers.tier_of` over the paths the pull
request really changes, what the graph says they reach and cannot tell, read as the night shift's owner, and for kind
`kg_source` what it does to each knowledge.yaml at a repo's root, read with `contents: read` at the merge base and the
head and compared key by key, which only ever raises it), at the pull request and again before a merge, so a proposal of
docs whose pull request changes code is tier 1 and stays open; a `kg_source` change that edits only the `ref`, `fetch`,
`refresh`, `include`, `exclude` or `allow` of git and harness sources the file has stays tier 0, and what the hub read
of the file stays with the change (`curator_changes.knowledge`). A change of kind `docs`, `skill` or `global_config`
whose diff edits a harness alone (the files of one skill directory, AGENTS.md and CLAUDE.md files) merges as tier 0 once
its replays won (The Curator's replays, below; `tiers.replay_tier`), its proposal keeping the tier its rules gave.
Otherwise the night shift queues its judge run, which reads the proposal, the diff, the plan's verify and the
project's hidden checks (`docs/workers.md`, A judge run on the machine), never the Builder's transcript, on Codex when
the project's policy declares a sink for Codex (an id `codex@...`) that clears the change's label and the worker has
it, else on Claude Code with a model other than the Builder's. The change passes only when the Judge's agent passed it,
every verify command and hidden check ran and exited 0, the worker found no sign either, and the commit judged is the
pull request's head; the paths the worker read in the diff give the proposal its tier again. For a change whose
`curator_changes.knowledge` is set, the judge inputs' `knowledge` names two more checks the worker runs, `evo-agents
harness validate` and a trial sync of each source the change edits, and the verdict's verify results must hold each
of them, exited 0. The hub writes the verdict on the pull request as a check run of the workers' App, `evo-agents
Judge`, and merges the pull request with the workers' App, at the head the Judge passed, only when the change's tier is
in the charter's `auto_merge` (0 to 3; tier 0 alone unless it names more), the repo's ruleset still keeps the Curator
off (checked again then), the pull request is open into the default branch, its files show no sign and no protected
path, and CI is green: each check the default branch's active rulesets require (`required_status_checks`) concluded
success, as a check run of the App the rule names when it names one, every other check run ended success, neutral or
skipped, and the commit statuses are success. A ruleset that requires no check, or a head commit whose message asks CI
to skip it (`[skip ci]`, `[ci skip]`, `[no ci]`, `[skip actions]`, `[actions skip]`, `skip-checks: true`), leaves the
pull request open. A charter with `merge_without_ci: true` lets the Judge's pass stand in for CI: a commit no CI ran on
merges, and so does one whose ruleset requires no check once every check that ran passed; a check that ended in failure
still leaves it open, one still running still makes it wait, and a check the ruleset requires still has to pass. It
waits while CI runs, up to 6 hours, and while the project's night shift is paused (by a member or its circuit breaker)
it merges nothing: a judged change waits for it. Any other change, of a tier `auto_merge` does not name, a GitLab merge
request, or a refusal, stays open for its owner with the reason, which for a change of a harness says what its replays
came to; the morning brief lists it with the runs that wait in review. Each pass also releases the global skill of a
merge whose replays won (`skill_release.release`, The Curator's replays, below).

```sh
evo-agents hub curator changes                        # what each accepted proposal became: plan, branch, PR, verdict
evo-agents hub curator protection                     # the project's repos and the last check of their ruleset
evo-agents hub curator protection --check evo-agents  # check one now, with the Curator's App; an admin of the project
```

`GET /v1/projects/{p}/curator/changes` and `GET .../curator/protection` are for readers of the project, `POST
.../curator/protection/{repo}/check` for its admins (audited as curator.protection). The hub checks again, once a day,
every ruleset it checked before, and once more each time a Builder asks for its leases: a repo whose ruleset no longer
keeps the Curator off gets no token. A judge run reads its inputs with `GET /v1/worker/runs/{id}/judge`, which no other
run reads, and posts its verdict with `POST /v1/worker/runs/{id}/verdict`, both with the run's own key in
`X-Evo-Judge-Key`: the hub makes it when the run is claimed, hands it to the daemon in the claim alone (`curator.judge_key`),
keeps its SHA-256 (`curator_changes.judge_key`, schema 0019) and forgets it with the verdict, so the worker token alone,
which code on the worker's machine can read, gets 403 there. A worker token gets 403 on the charter's routes, as on
every route of a project.

**A change in several repos** (schema 0256, `evo_agents/hub/server/changes/service/repos.py`). An accepted proposal
whose paths and draft name several repos of the project, each on GitHub, becomes one plan in them all
(`judge.curator_repos_plan`), the repos ordered owner before consumer by the seams of the project's graph, and a row of
`curator_change_repos` for each, with the repos merged before it. The change itself keeps the first repo. The Builder
waits until the ruleset of each repo was checked; after it the hub opens a pull request in each repo, queues the judge
runs one repo at a time (each judge run's inputs and verdict are of its own repo), and merges a repo's pull request only
once each repo it depends on merged (`merge_waits`). The change is judged when every repo's Judge passed and merged when
every pull request merged. A write of the plan that drops or adds a repo, or a step in a repo the plan does not name, is
refused (409). The change's view lists its repos (`repos`: each with its position, `depends_on`, state, pull request and
verdict; empty for a change in one repo).

## The Curator's replays

A replay measures a change of the Curator on the project's own history (schema 0056, `evo_agents/hub/curator/replay.py`,
`evo_agents/hub/curator/suite.py`, `evo_agents/hub/server/replays/`): the agent does a step of a plan done before
twice, from the code as it was before that step, once with the harness of the default branch (arm `a`) and once with
the harness of the change (arm `b`), and the worker runs the step's verify on each arm's work.

**The suite.** Every hour the job `curator.replay_suite` reads the plans of each project that has a charter and adds to
`replay_tasks` a task for each step that is done, has a verify of one line and a repo (its own, or the plan's only
one), and names the commits it made in its evidence; a step whose evidence names none takes the commits a run of it
reported (a run of that step that ended done, else the step reports of plan runs while their events are kept). A plan
of the Curator gives no task. A task keeps the step's title, what and verify, its commits, the plan's label, and its
split, `select` or `holdout`, which the HMAC-SHA256 of its plan and step under the hub's `EVO_HUB_SESSION_SECRET` fixes:
one task in three is held out, and nobody without the secret can tell which from the code. A hub without the secret
builds no suite, and a new secret splits only the tasks added after it. A task once in the suite is never changed by
the job, so the suite only grows; its base commit, the first
parent of the oldest of its commits, is set once, by the first replay that reads it, and a task whose commits are on
no origin is marked unusable and never replayed again.

**The night shift.** After a judge run that waits, the night shift queues the replay run of the oldest change it may
replay: built (its Builder ran and its branch is on origin), not merged or closed, of a proposal of kind `skill` or one
that names a skill, an AGENTS.md or a CLAUDE.md, with no run of its plan active. Each change gets the charter's
`replay.tasks` replays (3 by default, 0 to 20), one replay run each, on the tasks of the holdout split in the order they
came in, those not unusable whose repos the worker on duty has. A replay run runs with the runtime and model of the
charter's Builder, pinned to the worker on duty, as the schedule's owner, and its cost cap keeps the night's replay
runs within `replay.budget_usd`; a charter without it replays nothing. One that ends without both arms is replayed
again, two runs in all, then the replay fails with why; one whose worker refused the task fails at once. Each is
audited as curator.replay, `<project>/<plan> run:<id> change:<id> task:<id>`.

**The run's side.** The claim of a replay run names its replay, its task and the change's repo, branch and head, and
hands the daemon the run's own key (`curator.replay_key`), whose SHA-256 alone the hub keeps
(`curator_replays.replay_key`). The worker posts each arm, and the refusal of a task it cannot replay, with
`POST /v1/worker/runs/{id}/replay` and that key in `X-Evo-Replay-Key`: the worker token alone gets 403, a second post
of one arm 409. What happens on the machine is `docs/workers.md`, A replay run on the machine. The agent of a replay
run gets none of the hub's MCP tools: they hold the project as it is now, the graph of the default branch and the
plans with the evidence of the very step it does again.

**Reading.** `GET /v1/projects/{p}/curator/replay/tasks` lists the suite, of `?split=` when given, and `GET
.../curator/changes/{id}/replay` a change's replays, each task with arm `a` and arm `b`: whether the verify passed, the
commit of the harness, the files of the change it ran with, the verify's exit codes, the cost, turns, tool calls and
failed ones, the largest context and the agent's time; and `arms`, both arms added up (`replay.compare`). Both are for
readers of the project, through its hub sink by the plan's label (the proposal's for the change). The MCP tool
`curator_replay` answers both, but the agent of a run (the Reviewer, a Builder) lists the select split alone and reads
no change's replays (403), nor a replay run's events, facet or words, so the holdout split a change is measured on
stays out of what shapes it. The Judge reads none of it: neither its prompt nor
its tools hold a replay. The change's replays also come with `verdict` (`replay.verdict`) at the head of its pull
request: `won`, `reason`, `tasks` (the holdout tasks with both arms at that head), each arm's tasks passed and mean
cost and turns, `saving` (arm b's share lower) and the harness `paths` arm b ran with.

**What the replays decide.** They won when at least `replay.MIN_HOLDOUT` (6) such tasks are in, and arm b passed more
of them than arm a, or as many with a mean cost or turns at least `replay.MIN_SAVING` (10%) lower. A change of kind
`docs`, `skill` or `global_config` whose pull request edits a harness alone and whose replays won merges as tier 0 when
the Judge and CI pass and the charter's `auto_merge` holds 0 (`changes.service.tiers.merge_tier`, `retier`); one with
too few replays, replays that lost, or another file keeps its tier, and the reason it stays open names its replays'
verdict. A replay done that makes the replays of a change the Judge passed and the hub left open win puts the change
back to `judged`, and the next pass reads its pull request again.

**A global skill's release.** The hub's merge of such a change names, on its ledger line `merged`, the verdict
(`details.replay`) and, when the one skill directory arm b ran with is a global skill of the hub whose latest version
names the change's repo as `source_repo`, the skill (`details.release`, `skill_release.wanted`). The next part of the
same pass of `curator.changes` (`skill_release.release`, at most 10 a pass) reads that directory at the merge commit
with the workers' App, `contents: read` (`GET .../git/trees/{sha}?recursive=1`, then `GET .../git/blobs/{sha}` of each
file; a tree GitHub cuts, a symbolic link or a submodule, more than 10,000 files or 128 MiB is refused), packs it as
`evo-agents hub skills publish` does, puts the bundle in the blob store as a blob of no project (kind `skill-bundle`,
under the blob lock shared), and adds the next version of the global skill with `source_repo` the change's repo,
`source_commit` the merge commit, published by the owner of the project's night shift, audited as skill.publish. The
version before stays. Its ledger line `skill_release` (`details`: `kind` publish, `skill`, `version`, `previous`,
`sha256`, `published`, and `why` when it published nothing) is written once per change; GitHub or the blob store
failing leaves the release to the next pass. When `curator.outcomes` finds the figures of such a change worse and
proposes its revert, it also adds a version holding the bundle of the version before the hub's (`kind` republish,
`skill_release.republish`), unless the skill's latest version is no longer the hub's, which it leaves as it is.

```sh
evo-agents hub curator replay tasks --split holdout   # the project's suite of replay tasks
evo-agents hub curator replay show 4                  # change #4's replays, arm a against arm b
```

## The Curator's probes

A probe measures, every week after a change of the Curator merged, whether the rule it made from a correction still
keeps the mistake away (schemas 0130 to 0133, `evo_agents/hub/curator/probes.py` and the package `evo_agents/hub/server/probes/`:
`routes/`, `service/probes.py`, `service/runs.py`, `service/report.py`, `service/fixes.py`): a task in one repo from a base commit, and a
one-line verify that exits 0 when an agent given the task does not make the mistake again. `docs/curator.md`, Probes,
says what they are for and how to read them.

**The probes.** `curator_probes` holds one row per probe: its proposal, its change, `repo`, `commit` (null: the tip
of the repo's default branch when it was made), `task` (at most 16 KiB), `verify` (one shell line of at most 2000
characters whose first program is a real command), `state` (`active` or `retired`), `source` (`proposal`, `review` or
`admin`), `replaces`, and the label of what it was read from. The task and the verify go through
`evo_agents.hub.redact` before they are stored. A change or a proposal has at most one active probe. A proposal a
review run posts whose evidence cites `corrections` of the night's figures (`ledger.evidence_metrics`) and whose paths
include a file a probe arm can place (`probes.probe_path`: an AGENTS.md or a CLAUDE.md, a file of a skill, the repo's
`.claude/settings.json`, a file under `.claude/hooks/`) gets 422 without a `probe`, and one whose probe names a repo
the proposal does not change gets 422 too. Accepting the proposal gives its probe the change; the proposal's view
carries its active probe.

- `GET /v1/projects/{p}/curator/probes` (reader) lists the probes whose label the caller's grant reaches, newest
  first, by `?change=`, `?proposal=` and `?state=` (and `?limit=`, at most 200); `GET .../curator/probes/{id}` shows
  one.
- `POST .../curator/probes` adds one to a change or a proposal of the project, `PATCH .../curator/probes/{id}`
  changes its repo, commit, task or verify (409 once retired), and `POST .../curator/probes/{id}/retire` retires it
  with a note (409 when it is retired already): the project's admins alone (403 otherwise), 404 for a change or
  proposal the project does not have, 409 while it has an active probe; each write audited as `curator.probe`.
- `POST .../curator/probes/{id}/requeue` (the project's admins alone, 403 otherwise; 409 for a retired probe;
  audited as `curator.probe`, `requeue week:<day> rows:<n>`) puts the rows of the probe of the ISO week in progress,
  in the charter's time zone, that are `stale`, `failed` or `unmeasured` back to `queued` with `attempts` 0 and no
  reason, so that the next night measures them again. It keeps the rows `queued`, `running` and `done` as they are and
  deletes no recorded session (a row's next run starts its sessions afresh), and answers `probe_id`, `week`,
  `requeued` and `kept`: `evo-agents hub curator probe requeue ID`.
- `POST /v1/worker/runs/{id}/probes` takes a probe from the agent of a review run the worker holds (404 for any other
  run), as the member who dispatched it, for a merged change of the project with no active probe (409 otherwise); with
  `replaces`, in place of the change's probe that the weekly report found not reproduced, or stale (422 for any
  other), which the hub retires with a note.

The verify is the answer key: it is shown only to an admin of the project whose principal is not the agent of a run
(`probes.verify_shown`), and is null in every other answer, the worker's included.

**The runs.** A run of kind `probe` measures one probe on one runtime and model of the charter's `probes.models` in
one ISO week (its Monday, in the charter's time zone): k sessions with the change's rule on and k with it off, on the
plan of the change, so only a merged change that has a plan is probed. `curator_probe_runs` holds one row per probe,
week, runtime and model: its `k` as the charter said when it was queued, its run, its `state` (`queued`, `running`,
`done`, `stale`, `failed`, `unmeasured`), its reason, the SHA-256 of the run's own key, the commits its arms ran from,
where they ran (`arms_at`, schema 0246: `tip`, the tip of the default branch less the change's diff, or `change`, the
change's own commits when its diff no longer comes off the tip; null with no session, and for a plugin's probe) and
each session's result. The night shift queues one inside the window, after every other kind of its runs and only
when no plan of `night_plans` has work, one active per project (`runs_active_probe_key`), queued by a schedule alone
(`runs_probe_schedule_check`), audited as `curator.probe_run`, `<project>/<plan> run:<id> probe:<id> week:<day>`.
It takes the pair the week has not measured that was measured longest ago, on a worker on duty that has `probe` in
its `run_kinds`, with the night's caps cut to what the week's `probes.budget_usd` has left; once less than 0.01 USD is
left, every pair the week has not measured becomes `unmeasured`, with why. A probe run that ends without all `2k`
sessions puts its row back to `queued`, two runs in all, then the row fails with why; the run itself has
`max_attempts` 1, so the reaper does not retry it.

The claim of a probe run names the probe (repo, base commit, task, verify, k, week, when it was made), the change
(repo, merge commit or head, default branch) and hands the daemon the run's own key. The worker posts each session,
with `arms_at` (a worker that sends none ran at the tip), or why the probe is stale, with `POST /v1/worker/runs/{id}/probe` and that key in `X-Evo-Probe-Key`; the worker token
alone gets 403. A session's body holds `arm`, `index`, `passed`, `exit_code`, `cost_usd`, `turns`, `duration_ms`,
`runtime`, `model` (as the runtime said it ran), `agent_error` and `session_id`. The agent of a probe run gets none of
the hub's MCP tools, and the agent of any run reads no probe run (`views.agent_reads`), which history search and the
items of the history leave out as they do a replay run. What happens on the machine is `docs/workers.md`, A probe run on the machine.

**The weekly report.** `GET /v1/projects/{p}/curator/probe-report?weeks=N&week=YYYY-MM-DD` (reader; `weeks` 1 to 52,
`week` a day of the newest week, default today in the charter's time zone) answers `project`, `k`, `budget_usd`,
`weeks` (the newest first, each with `week`, `complete`, `cost_usd`, `budget_usd`, `totals` and `probes`), `unprobed`,
`fixes` and `replacements`. Each item of `probes` has `probe_id`, `change_id`, `runtime`, `model`, `k`, `on` and
`off` (each `runs`, `failed` and `recurrence`, 1 - pass^k), `status`, `previous` (the status of the week before),
`reason`, `run_id` and `arms_at`. An active probe of a merged change made before the week ended appears on every model of the
charter, `unmeasured` with a reason when the week has no row of it. A week's cost is the usage of the project's probe
runs whose night falls in it. `unprobed` lists at most 50 merged changes that have no active probe and whose proposal
changes a file a probe arm places (`probes.probe_paths`) or cites `corrections`, each with why, which says whether it
was born of a correction. The notice's `details` count the results by where their arms ran (`arms_at_tip`,
`arms_at_change`). No part of it holds a verify. The MCP tool `curator_probe_report` (`weeks`,
`week`) answers the same, and the review run reads it there.

On Monday at the charter's `brief_at`, in its time zone, the job `curator.brief` sends the owner of the night shift's
schedule of a project whose charter has `probes.budget_usd` the report of the ISO week that just ended, as the notice
`curator_probe_report` on the web and every channel of theirs, Telegram included. The notice names its week in
`details`, and under the schedule's row lock a week told is not told again; the report runs in a transaction of its
own after the brief, and its failure leaves the brief as it went (`probe_report_failed` in the job's summary).

**The fixes.** A probe `recurring` on the same runtime and model in the two weekly reports before a review run's week
puts a fix assignment in that run's prompt, and one `not_reproduced` or `stale` on both a replace assignment
(`probes.service.fixes`; a stale one names why it was stale each week). A proposal or a finding with `fix_of` (`evo-agents worker propose --fix-of CHANGE`,
`evo-agents worker finding --fix-of CHANGE`) and a probe with `replaces` get 422 when no such assignment exists. A fix proposal is at least tier 1
(`tiers.tier_of`, `FIX_TIER`), the hub adds the two weeks' probe results to its evidence (kind `probe`, which no agent
may submit), and a change has at most one open or deferred fix proposal: 409 for a second, and the partial unique
index `proposals_fix_open_key` holds it. Fix proposals reach the Inbox under `max_decisions_per_day` as any proposal.

```sh
evo-agents hub curator probe list --change 12           # the probes of change #12
evo-agents hub curator probe show 3                     # its task, and its verify to an admin
evo-agents hub curator probe add --proposal 7 --repo evo-agents --task-file task.md --verify "python3 -m pytest -q tests/test_x.py"
evo-agents hub curator probe edit 3 --commit 4f2c9e1          # an admin's new base commit
evo-agents hub curator probe requeue 3                  # its stale, failed or unmeasured rows of this week, again
evo-agents hub curator probe retire 3 --note "replaced by a hook"
evo-agents hub curator probe report --weeks 2 --json    # keys weeks, unprobed, fixes, replacements
```

## The Curator's evolutions

What `docs/curator.md`, Evolving a harness, describes (schemas 0256 and 0257, `evo_agents/hub/curator/evolve.py`,
the package `evo_agents/hub/server/evolve/`). A writer of the project starts an evolution
with `POST /v1/projects/{p}/curator/evolve` (`target` `git` with `repo` and `paths`, each one of the charter's
`evolve.evolvable_paths`, or `agent_config` with `system_id` and `agent`; `proposal_id` names the accepted proposal
whose planned change takes the branch), 409 while `evolve.enabled` is false; any reader lists them with `GET
.../curator/evolve` (newest first, by `state`) and reads one with its candidates with `GET .../curator/evolve/{id}`.
The CLI is `evo-agents hub curator evolve run|status|show`, and the Curator's page shows them.

The hub picks the tasks once: `evolve.tasks` light replay tasks of the select split and `evolve.probes` active probes
of its paths, never a holdout task; an owner's view never holds a verify. Its run, of kind `evolve`, is queued as the
night shift's runs are, with the cost cap of `evolve.budget.max_cost_usd`, at most one active a project
(`runs_active_evolve_key`); while the night shift's gate is shut the evolution stays `queued` with why. The worker
reads its inputs and posts with the run's own key alone (`X-Evo-Evolve-Key`, kept as a SHA-256): a baseline arm goes
into `curator_evolve_arm_cache` under `evolve.arm_key` and is read again by the next evolution; a candidate into
`curator_evolve_candidates`, unique by its digest, after which the hub recomputes the front; the report ends it. A
`git` evolution's branch becomes the planned change of its proposal, which goes on as a Builder's would; an
`agent_config` evolution's best candidate becomes the profile's next version only when its holdout results hold
(`system_curation.holdout_verdict`), and the worker, which reads no holdout task, sends none yet, so such an evolution
ends done with nothing pinned and says why. A run that ends before its report fails its evolution.

## The Curator's history run

Each night, after its review run, the night shift reads the project's sessions and runs with a cheap model, which
writes a facet of each that has none (schema 0059, `evo_agents/hub/curator/history.py`, `evo_agents/hub/sessions/excerpts.py`,
`evo_agents/hub/server/history/`), and the hub groups those facets into clusters. The deterministic facets (Session
facets, below) count what happened; the facet of the model says what the session was about and how it went.

**The items.** An item is the facet of a session whose own transcript the hub holds (`session:ID`), or of a run that
ended, but a local run, whose session's transcript is the item, and a history run (`run:ID`), that the charter's owner
may read: a session by its label through the project's hub sink, a run when it is of a plan the owner may read or a
review run. An item waits while it has no facet of the model of `history.LLM_VERSION` written from its content as it
is now (`llm_fingerprint`, its facet's fingerprint when the model read it), unless its last attempt failed and its
`llm_retry_at` has not come. A facet of the model holds a summary of at most two sentences, the kind of task
(`history.TASK_TYPES`), its outcome (`achieved`, `partial`, `failed`, `abandoned`, `unclear`), at most 5 phrases of
what got in the way (`friction`), at most 3 failure modes of MAST (Cemri et al. 2025: 14 modes in three categories,
specification, misalignment and verification, codes `FM-1.1` to `FM-3.3`), and at most 5 sentences in which the person
corrected the agent (`corrections`). The hub keeps each field within its bounds whatever the model wrote.

**The night shift.** Right after the night's review run, and before anything else of the night, the night shift
queues the night's history run, one a night, once the night's review run was queued (so never before it), while an
item waits or a group of facets has no name yet. Its cap is the charter's `history.budget_usd`, by default the smaller
of 1 USD and a quarter of `night_budget_usd`, under the caps of the next run of the night; 0 queues none. It runs on the
reviewer's runtime, with the charter's `history.model`, else the cheapest model the worker on duty reports for that
runtime (by the words `nano`, `lite`, `flash`, `haiku`, `mini`, `small` in its name, in that order; `haiku` on Claude
Code when it lists none of them), pinned to the worker on duty, as the schedule's owner, a run of the Curator of role
`history` on no plan and no repo, once a run (`max_attempts` 1). Each is audited as curator.history, `<project>
run:<id> night=<date>`, and a history run that fails sends its owner the notice `run_failed`.

**The run's side.** The claim of a history run says how it reads its batches (`curator.history`: items and characters
a batch, turns of the agent on a batch, the share of its caps kept for naming) and hands the daemon the run's own key
(`curator.history_key`), whose SHA-256 alone the hub keeps (`history_runs.key_digest`). `POST
/v1/worker/runs/{id}/history/next`, with that key in `X-Evo-History-Key`, hands the next batch: up to 6 waiting items,
the latest first, within 60,000 characters, each with what it is, the fingerprint it was read at and its excerpt. A
session's excerpt is read from its own transcript in the blob store, a run's from its log, else its events: the whole
when it fits in 16,000 characters, else its first entries, the 2 entries before and after each failed tool result, error
of the model's API and correction of the person (the earliest first, as many as fit), and its last entries, with
`[... n lines left out ...]` at each cut, each entry `L<line>` of the transcript or `#<seq>` of the run (TRAIL:
a model reading a long trace whole finds its faults badly). An item whose content cannot be read now waits as a failed
attempt does. With `{"clusters": true}` the hub groups the facets again first and adds `groups`, those with no name
yet with some of their facets, and `named`, the groups named before. `POST .../history/report`, with the same key,
takes `facets` (each `{item, fingerprint, facet}` or `{item, fingerprint, error}`) and `names` (each `{key, name,
description, same_as}`): a facet of content that changed since it was read, or of an item gone, is left (`stale`); an
item the model gave none, or a facet without a summary, waits 20 hours, so the next night tries it again, and a week
after 3 attempts; a group keeps the first name it got. The worker token alone gets 403, a run of another kind or
another worker 404. What happens on the machine is `docs/workers.md`, A history run on the machine; the agent of a
history run calls none of the hub's MCP tools.

**The clusters.** The facets of the model fall into groups without any embedding: one per kind of task and first
failure mode (`<task_type>/<FM-x.y or none>`, `history.cluster_key`). Each night `curator.collect` counts the groups of
the facets the charter's owner may read again into `facet_clusters`: per group its sessions (a run counts as one, and
`runs` says how many are runs), the members whose they are and its 3 latest sessions, the latest its representative.
The history run's model names each new group and may say it is the same as another group, new or named before
(`same_as`): the two then count as one cluster, under the name of the group it joined. Only a cluster of 3 sessions or
more enters the night's figures (`clusters`) and the routes below; the others are counted as `hidden`.

**Reading.** `GET /v1/projects/{p}/curator/history` (reader) says where the project's history run stands: its cap,
runtime and model, how far the facets of the model are (`llm`: items, analyzed, waiting, failed), the latest 10
history runs with what each wrote and cost, and how many clusters are shown and hidden; `GET
.../curator/history/clusters` (reader) lists the clusters of 3 sessions or more as the hub last counted them. Both
answer only a caller whose sink clears the project's default label, as the night's figures do.

```sh
evo-agents hub curator history status      # the cap and model, the facets of the model, the latest history runs
evo-agents hub curator history clusters    # the clusters of 3 sessions or more, each with its representative session
```

## The project's history

The Reviewer, and any member, read a project's whole history through the hub, Postgres alone (schema 0060,
`evo_agents/hub/sessions/index.py`, `evo_agents/hub/server/history/service/search.py`, `evo_agents/hub/server/history/mcp.py`).

**The index.** The job `hub.index_history`, every 5 minutes, reads each part of a transcript the hub holds that it has
not read, and each run that ended 2 minutes ago and more whose log or count of events changed since (not a history run,
whose batches are of other sessions), a line or an event at a time, into entries as the history run reads them: what
the person wrote, what the agent said, each tool call and its result, the errors of the model's API, each text within
2,000 characters (its start and its end). `history_lines` holds a row per entry, where it came (a transcript's session,
file and line, or a run's event seq), when, who, its text and its tsvector of the configuration `simple`, under a GIN
index; `history_indexed` how far each transcript and run is, and a failed attempt's error and backoff (5 minutes,
twice as long after each failure, a day at most). A part is read once: a transcript that grows is read from its new
parts on. Deleting a transcript's content, by an admin or by the retention, deletes its rows with its parts; a run's
rows go with the run.

**Reading.** Each route needs a grant on the project and reads what the caller may read, as the other routes do: a
transcript and a session's facet by their label through the sink `X-Evo-Sink` names, else the project's hub sink; a
run as its events read (a local run its member's alone, a run on no plan through the project's default label, a run
of a plan the caller may read); a group chat's message when the caller is in the chat now and clears its label, and
the message names the project with a part of its label visible through that sink.

The agent of a run, which calls the MCP tools with its run's scope, reads less than its owner: what it reads lands in
its run's events, which the project's readers read, and in what it writes. It reads no replay run, and a group chat or
a local run only in a review run, whose Reviewer reads the chats and the local sessions of the charter's owner, the
chats through the sink as the owner does; `run_events` refuses it the same runs. Any other agent searches no group
chat (its default sources are the transcripts and the runs, and asking for the chats is 403). What the Reviewer reads
of a chat can reach its run's events and its findings, which readers who are not in the chat read: a known debt, kept
so the Reviewer reads the whole history (`docs/curator.md`, "The whole history").

- `GET /v1/projects/{p}/curator/history/sessions` lists the sessions and runs of the project's facets, the latest
  first, by `kind`, `since` and `until` (UTC days), `login`, `runtime`, `outcome` (what the cheap model wrote of it,
  or a run's state) and `cluster` (a cluster's key; the groups the model joined to it count in it), each with the
  numbers of its facet (messages, tool errors, corrections, tokens, context peak, cost), what the model wrote of it, its
  cluster and the evidence that names it.
- `GET .../curator/history/search?q=` finds words (`websearch_to_tsquery`: words, `"a phrase"`, `-excluded`) in the
  transcripts, the run logs and the group chats the caller is in, best first (`ts_rank`), by `source`, `since`,
  `until`, `login` and
  `runtime`, each hit with a few words around the match (`ts_headline`) and the evidence that names it
  (`transcript:ID[:FILE]:LINE` or `run:ID:SEQ`; a chat's message has none).
  The answer has `reranked` (boolean): true when a ranker of a plugin the project enabled put the page in a new order
  (`docs/plugins.md`, Rankers); each hit's `rank` stays the ts_rank. `kg_search` adds `reranked` to its
  `structuredContent` when the project has a ranker.
- `GET /v1/projects/{p}/transcripts/{session}/lines?line=` reads the lines of one transcript file (`file`, `main` by
  default) around a line (`before` and `after`, 10 by default, 100 at most) from the blob store, each as its entries.

The MCP tools `history_sessions`, `history_search`, `transcript_lines` and `history_clusters` answer the same, the
numbers before the words (`history_clusters` through the project's default label and the sink, as its route), and so
does the command line:

```sh
evo-agents hub curator history sessions --outcome failed --since 2026-10-01   # the numbers first
evo-agents hub curator history search '"non-fast-forward"' --source transcript   # then the words, with evidence
evo-agents hub curator history lines SESSION 120 --before 5 --after 5            # and the lines around one
```

## The Curator's memory

What the review runs of a project remember of it (schema 0060, `evo_agents/hub/server/runs/routes/earlier.py`,
`evo_agents/hub/curator/playbook.py`, `evo_agents/hub/server/playbook/`).

**Earlier nights.** A finding's status comes from the proposals that name it whose label the reader reads through the
sink, their changes and their ledgers: `merged` once its change merged, `kept` or `reverted` once the ledger's outcome
says so, `rejected` for a proposal the owner rejected or one dropped as a repeat, `proposed` otherwise, and `open` with
no proposal; it takes the first of kept, merged, proposed, reverted and rejected. A merged pull request that says it
fixes it in a line of its own (`Fixes Curator finding #N`, not a mere mention) makes an open or proposed finding `fixed`
(schema 0314, `evo_agents/hub/server/finding_fixes.py`); the finding lists such pull requests under `fixed_by` whatever
its status; going back drops `finding_fixes` and `finding_fix_reads`. Kept, merged, rejected and fixed are closed. The
prompt of a review run holds, for each lens of its night, the latest 5 findings of earlier nights with their status and
proposals, and the proposals rejected in the last 30 days with the owner's note, as the run's owner reads them. The hub
refuses a finding (409) of the same lens as a closed one whose title shares half its words with it, or whose evidence is
the same, and which cited every piece of the new one's evidence already: the Reviewer cites evidence that one did not,
or leaves it. `GET /v1/projects/{p}/curator/earlier` (reader), the MCP tool `curator_findings` and `evo-agents hub
curator earlier` list the findings with their status, by lens and status, and the proposals rejected lately.

**The playbook.** Each project has a playbook of the Curator, as Agentic Context Engineering keeps one: entries, each
with an id (`pb-N`), a lens or none (every lens), a lesson of at most 500 characters, its evidence and two counters,
helpful and harmful (`curator_playbook`). It changes by deltas alone, never written anew, each kept in
`curator_playbook_deltas`: the agent of a review run adds an entry with evidence the hub resolves as a finding's, counts
one helpful or harmful (once each way a run), or retires one with a note (POST `/v1/worker/runs/{id}/playbook`, 404
for any run but a review run its worker holds; 200 live entries a project and 100 deltas a run at most, 409 past
them). The prompt of a review run shows the live entries of its lenses and those of every lens, the most helpful less
harmful first, 40 at most; `GET .../curator/playbook` (reader), the MCP tool `curator_playbook` and `evo-agents hub
curator playbook` list them.

The hub keeps the playbook itself too (schema 0256). An entry added with `until_proposal_id` (`--until-proposal ID`),
or whose text says `until proposal #12 lands`, holds only until that proposal's change merges: the merge retires it.
The prompt of a review run records the entries it showed (a run event `playbook_shown`), and when the run ends done
each of them counts one more `prompt_exposures`; an entry shown in the charter's `evolve.exposure_limit` review runs
(30 by default, 0 for never) that no run found helpful is retired. Both retires are deltas `retire` of actor `curator`
with no run.

```sh
evo-agents worker playbook add --lens cost --text "Count cache reads before tokens" --evidence transcript:ID:40
evo-agents worker playbook add --text "Pin the runner" --until-proposal 12 --evidence run:41:7
evo-agents worker playbook helpful pb-3 --evidence run:41:7      # once a run
evo-agents worker playbook retire pb-2 --note "the figures count it now"
evo-agents hub curator playbook --project demo                   # the live entries, the most helpful first
evo-agents hub curator earlier --project demo --status rejected  # earlier findings and what became of them
```

## The Curator's ledger, outcomes and circuit breaker

Each proposal has a ledger the hub only adds to (schema 0018, `evo_agents/hub/curator/ledger.py`,
`evo_agents/hub/server/curator/routes/ledger.py`): one line for each thing that happened to it, never changed or deleted, each naming
who acted (`curator`, the hub's own code; `agent`, an agent of a run of the Curator, with its run; `user`, a member),
what happened, and when it applies the commit, the default branch before and after (`before_sha`, `after_sha`), the
figures, the Judge's verdict, the pull request and when it merged. Its first line (`proposed`, or `dropped` as a
repeat) holds the figures that set the proposal off: the figure of its lens in the night's figures of the review run
that wrote it (environment failures, tool failures, failed runs, corrections, open items and stuck steps, the cost) and
the entries its evidence and its findings' evidence point at (an environment cause, a cause of failed runs, a command
run again and again), with the sessions and runs the night counted. Then come the owner's answer, the plan it became,
its Builder (`built`, or `build_failed`), the pull request the hub opened, the Judge's verdict (or the hub's own when
the diff showed signs of score hacking), the merge by the hub or by hand, a change left open with why, the global
skill the hub published from its merge (`skill_release`, schema 0058), and its outcome, which for a change with
replays keeps their verdict under `figures.replay`.
The job `curator.changes` reads a pull request left open for its owner again every hour, so a merge or a close by
hand reaches the ledger too.

`outcome_days` after the merge (the charter's, 7 by default, 1 to 90), the job `curator.outcomes` counts the same
figures again, with `curator.collect`'s own count, over the `outcome_days` after the merge, and compares them per
session or run counted: a figure is worse when its share rose by more than a quarter and it counts at least 2 (half a
dollar for the cost), better when it fell by as much. The outcome is `revert` when a figure got worse and none better,
`keep` when none got worse, and `unclear` when they are mixed, when the proposal names no figure the hub counts, or
when either span counted fewer than 3 sessions and runs. A `revert` makes the hub propose the revert itself: a
proposal of kind `revert`, tier 1 at least, whose draft plan reverts the merge commit alone (`git revert -m 1`, and a
verify that every file the merge changed is as it was before), whose evidence is what the figures after the merge hold
for the worse figures, and which names the proposal it undoes (`revert_of`). It reaches the owner's Inbox and Telegram
whatever room `max_decisions_per_day` leaves, and an accepted revert goes the way of any tier 1 change.

The circuit breaker stops a night shift that keeps going wrong: once the charter's
`circuit_breaker.max_failed_in_a_row` (2 by default) jobs of one night went wrong in a row, a run of the night shift
that ended failed of the agent's cause or a merged change whose outcome is `revert` recorded in the night's span, the hub pauses every
schedule of the project with the reason (`paused_by` empty, `pause_reason` set), cancels what they queued, and sends
their owner the notice `curator_paused`, audited as curator.circuit. A run that ended done breaks the row; a cancelled
run, or a lost one the hub tries again, counts neither way. The night shift's job looks every minute, in the window or
not, so a night that ends on two failures still pauses. `evo-agents hub curator resume` lets it run again and starts
the count again.

A run that failed of an infra cause (`curator.INFRA_CAUSES`: `account_auth`, `rate_limit`, `network`, `hub_5xx`,
`worker_stopped`, `lease_lost`, `runtime`, `missing_tool`) does not count toward the row, nor does one whose agent
never started because its checkout failed (`curator.UNSTARTED_CAUSES`: `checkout`); an empty or unknown cause counts
as the agent's. The hub gives each run of the night shift that ended failed a `failure_cause`: the review,
judge, replay, history and probe runs are in `runs.service.state.CAUSED_KINDS`, so the cause the run reported, or the one the
hub infers from its events, is kept. Instead, `infra_breaker.infra_of` holds off only the kinds of run that use the
failing dependency, under the schedule's row lock, before the job queues anything: the hub (`network`, `hub_5xx`)
holds off every kind, a runtime with its account (`runtime:<name>`) the kinds the charter runs on it, and the Judge
takes another runtime. After the nth failure in a row of a dependency they wait the jittered
`circuit_breaker.infra.backoff_minutes[n]` (default [15, 30, 60, 240]); then the next run goes as one half-open probe,
and before a probe after `account_auth` or `rate_limit` the accounts the failed run took cool down, so the lease takes
another (`triage_rules.NEW_ACCOUNT`). After `circuit_breaker.infra.max_probes_per_day` (default 6) failed probes in 24
hours the kinds wait until the oldest is a day old, and the schedule's owner gets one notice `run_failed` whose
`details.dependency` names it. A done run, or a failure of the agent's cause, closes the outage. A charter without
`infra` gets the defaults. No table holds an outage: the hub reads it from the schedule's runs of the last 2 days.

```sh
evo-agents hub curator status            # a schedule the breaker paused says so, and why
evo-agents hub curator resume
```

`GET /v1/projects/{p}/curator/proposals/{id}/ledger` lists a proposal's lines, oldest first, for anyone who reads the
proposal, with when the hub counts its figures again (`outcome_due_at`). The web shows the ledger on the proposal's
page (`/p/{project}/curator/proposals/{id}`), and a revert proposal names the proposal it undoes.

## The daily release

A project can release itself once a day, apart from the Curator (`docs/releases.md`). At the release schedule's local
time (06:00 Asia/Ho_Chi_Minh by default) the job `hub.release_schedules` checks, without any model, whether a packaging
path changed between the newest release tag and the commit of the tag `nightly`, and when it did opens a cycle and
queues a run of kind `release`. Its agent cuts the version on `release/<version>` on a worker of the schedule's owner
or one shared with them; the hub merges the branch and tags the merge commit with the workers' GitHub App, follows the
tag's `release.yml` through the Actions API, fixes a red tag forward with the next patch, and stops the cycle with a
decision for its owner and a thread in the project's triage chat on the causes `docs/releases.md` lists. That page
also gives the version rule, the cost cap, the App's permissions and the commands:

```sh
evo-agents hub release set --project evo-agents            # an admin, who becomes the schedule's owner
evo-agents hub release status --project evo-agents
evo-agents hub release run --project evo-agents            # check now, through the same gates
evo-agents hub release pause --project evo-agents
```

The web shows it on the project's Releases page (`/p/{project}/releases`).

## The merge queue on GitLab

A project can let the hub merge its merge requests on GitLab under an autonomy policy its admins write and the hub keeps
as revisions (`docs/merge-queue.md`). For each repo the policy has in mode `auto`, with a forge secret of the project
covering its origin (`docs/credentials.md`, Forge secrets), the job `hub.merge_queue` opens the merge request of a plan
whose steps in the repo are done and of a task run that ended done, takes the Curator's merge requests its Judge passed
and the ones a person labeled with `merge.opt_in_label`, runs the gates (the repo's settings, the pipeline, the plan's
repo, score hacking, the checks, a Judge of the Claude family in a context of its own, the risk, and a second Judge for a
high risk), and merges the merge requests of a target branch one at a time: rebased, tested at the new head, merged with
the sha the pipeline passed on. After the merge it follows the UAT check, runs the PROD deploy as `prod_release` says
(`immediate`, `after_uat`, `manual`), reverts the culprit of a failed check first in the queue, rolls PROD back when the
PROD check fails, draws audit samples, and trips the breaker of a repo on the policy's thresholds; only an admin resets
it. Gate 3 (score hacking) holds a merge request for a person: an admin passes the hold with a reason, the queue goes on
from that gate at the same head, and a new push takes the pass back (`docs/merge-queue.md`, The gates). A project
without a policy, and every repo in mode `off`, keep their merge requests open for a person, as before.

```sh
evo-agents hub policy show --project demo                    # every key now, (default) where the policy sets none
evo-agents hub policy set --file policy.yaml --project demo  # an admin: the whole policy as the next revision
evo-agents hub policy history --project demo
evo-agents hub policy diff 2 4 --project demo
evo-agents hub merge list --project demo                     # each repo's breaker, then the merge requests
evo-agents hub merge resume lumen-api --project demo         # an admin resets the repo's breaker
evo-agents hub merge pass lumen-api 11 --reason "..." --project demo  # an admin passes a hold at gate 3
```

The web shows it on the project's Merge queue page (`/p/{project}/merge-queue`), with the tabs Figures and Policy.

## Problems

A problem says what hurts, before any solution (plan problem-oriented-hub): a statement, who is hurt, when it happens,
how they cope today, an optional metric (a key of kind number of the project's registry of signals, summed up over a
window as a goal's is, with no target), a rank, an owner with the writer role or above, and a status: `open`, `solved`
or `dropped`, a closed one with its reason in words. Its code is `P-<number>`, given in order and never again: a
problem is closed, never deleted. A writer of the project writes a problem whole as its next revision, and every
revision is kept and audited (`problem.set`); the agent of a run only proposes one, through @builder (proposal kind
`problem`), which a writer approves. A goal answers at most one problem, a claim of a canvas links up to 20 and a plan
names those it solves in `problems`; `docs/problems.md` has the fields, the links, the knowledge graph and the web's
pages.

```sh
evo-agents hub problem list --project demo                     # by rank; --status open, solved or dropped
evo-agents hub problem show P-1 --project demo                 # with its goals, claims, plans and revisions
evo-agents hub problem set --statement "Searches find nothing for misspelt names" --who "shoppers" \
  --when "on every search with a typo" --workaround "they search again or leave" --project demo   # P-<next>
evo-agents hub problem set P-1 --metric search.zero_rate --aggregate p50 --window-days 30 --project demo
evo-agents hub problem close P-1 --status solved --reason "fuzzy search shipped" --project demo
evo-agents hub problem set P-1 --reopen --project demo
```

```sh
evo-agents hub problem evidence add P-1 --source-kind hub_chat --source-uri hub://demo/chats/12 --locator "message 40" \
  --excerpt "Searches for an old name find nothing." --signal complaint --label internal --project demo
evo-agents hub problem evidence list P-1 --project demo        # E-1, E-2, ... with who confirmed each
evo-agents hub problem evidence confirm P-1 E-1 --project demo
evo-agents hub intake start --source messenger:internal:"Shop group" --project demo   # I-<next>
evo-agents hub intake put I-1 result.json --project demo       # an evo-intake/1 document; see docs/intake.md
evo-agents hub intake show I-1 --project demo
evo-agents hub intake list --status open --project demo
```

```sh
evo-agents hub opportunity list --project demo                  # by rank; --closing-within 14 for windows that close soon
evo-agents hub opportunity show O-1 --project demo
evo-agents hub opportunity set --statement "..." --beneficiary "..." --leverage "..." --window-until 2026-12-01 --project demo
evo-agents hub opportunity close O-1 --status captured --reason "..." --project demo
```

`docs/opportunities.md` has the opportunities (O-n), their answers to problems of other projects, the reminders of the window and the evidence.

`docs/intake.md` has the intakes and `docs/problems.md` the evidence. The MCP tools `problem_list` and `problem_show` read the same. The web lists a project's problems at
`/p/{p}/problems` and shows one at `/p/{p}/problems/P-1`, where a writer adds, edits, closes and reopens it.

## Rules

A rule is one thing an agent must do or never do, said once by the person who corrected it (plan
corrections-reach-every-run). It has content, a scope (`personal`, one person's in every project; `project`, every
run of a project; `repo:NAME[:PATH]`, the runs of a project that work in that repo, under the path when one is
named), a status (`proposed`, waiting for a person to accept it; `active`; `retired`, kept and no longer loaded), a
source (manual, memory, run, chat, session or curator) with a reference into it, a sensitivity label, its author, its
revisions and its recurrences: each time a correction said it again while it was active, with the words of that
correction as evidence. Its code is `R-<number>`, given in order on the hub and never again: a rule is retired, never
deleted. Tables `rules`, `rule_revisions` and `rule_recurrences`, schema 0294; `rule_loads`, schema 0296.

A writer of a project writes, accepts and retires its rules, and a reader reads them when their label passes the read
rule (the grant on the web, else the session's sink). Each person does the same with their own personal rules, which
nobody else reads and the agent of a run neither reads nor writes. Each revision adds an audit row `rule.set`,
`rule.accept` or `rule.retire`, never a value.

A rule is not a memory: the memory files keep their four types, and a feedback memory stays its writer's own.
`set --from-memory NAME` copies the body of one of your feedback memories (below its frontmatter) into a new rule that
keeps a link to it; the memory is not changed.

```sh
evo-agents hub rule list --project demo                        # yours and the project's, active first; --scope, --status
evo-agents hub rule show R-1                                   # with its revisions and newest recurrences
evo-agents hub rule set --content "Run the tests a change touches." --project demo   # a project rule, active
evo-agents hub rule set --scope repo:lumen-web:src/api --content "Keep handlers thin." --proposed --project demo
evo-agents hub rule set --from-memory no-force-push.md         # a personal rule made from your feedback memory
evo-agents hub rule set R-1 --content "Run the tests a change puts at risk." --note "sharper"
evo-agents hub rule accept R-2
evo-agents hub rule retire R-1 --note "covered by CI"
```

The MCP tools `rule_list` and `rule_show` read the same. The web lists the rules a member sees at `/p/{p}/rules`.

### Rules in a run's prompt

The policy key `context.rules` (`evo-agents hub policy set`, section `context`, true by default; an admin of the
project turns it off) puts the active rules of a run's scope at the end of its prompt, under `# Rules`
(`evo_agents/hub/server/context_rules.py`): the personal rules of the person the run acts for (its principal, else
the person who dispatched it), the rules of its project, and the rules of a repo it works in. Every run gets the block
but a command or a browser run, chat runs too, whoever dispatched it and on every runtime, the hub's own included.
The block needs no `context.answers`, comes before the confirmed answers and has its own budget of 8 KiB
(`rules.BLOCK_BYTES`), outside their 4 KiB: personal rules first, then the repo's, then the project's, each by
recurrences. A rule whose line does not fit is cut and the next ones are tried. A project or repo rule loads only
when the person the run acts for reads its label through the agent's sink and the run's agent holds the audience it
names, as for the confirmed answers.

Table `rule_loads` (schema 0296) keeps, once per run and rule, each rule the block held (`loaded`) and each one its
budget cut (`cut`), with the rule's revision. `evo-agents hub rule show R-<n>` counts them and lists the newest runs.

A local session with the evo-hub plugin, Claude Code or Codex, gets the same kind of block at SessionStart
(`plugins/evo-hub/README.md`; `evo_agents/hub/hooks.py`): the signed-in person's active personal rules, in every project, and the
active project rules of the harness the session opens, when it opens one.

### Rules proposed from corrections

When a person corrects an agent, the agent fixes what it did and proposes the rule they mean, with their words as
evidence: `evo-agents worker rule propose --content TEXT --evidence TEXT [--scope project|personal|repo:NAME[:PATH]]
[--of R-N]` inside a run (POST `/v1/worker/runs/{id}/rules`; every run with an agent, not a command, browser or
question run), and `evo-agents hub rule propose` with the same flags or the MCP tool `rule_propose` in a local session
(POST `/v1/rules/propose`). The prompt of chat, plan and step runs and the skill `using-agent-hub` say when.

A proposal that says an active rule in reach again (the project's rules and the personal ones of the person
corrected; the rule `--of` names, else the one whose words are closest, `rules.matching`) is a recurrence of that
rule, with the evidence and the project it was read in, not a new rule. Any other becomes a proposed rule that names
the person it is shown to (`asked_of`: a chat run's dispatcher, else who dispatched the run, else the caller), the
evidence and the project (schema 0297). The person gets a notice `rule_proposed` in their inbox, and in a chat run the
hub also replies in the thread with the one command that accepts (`rule accept R-n`), edits (`rule set R-n --content`)
or drops (`rule retire R-n`) it. The Curator's review run proposes the same way on a night of its lens `corrections`
(source curator), for the corrections no agent turned into a rule (`docs/curator.md`).

The daily job `hub.rule_upkeep`, at 00:13 UTC, retires each proposed rule nobody answered in 7 days, with the note
"expired", and posts the signal `delivery.repeat_correction_rate` of the day before for each project with rules: the
percent of that day's corrections read in the project (proposals and recurrences) that said an active rule again. It
posts nothing on a day with no correction, under the project's ingest key `hub-rules`, made on first use.

## Goals

A goal says what a project is for, and how to tell it is reached (plan loop-engine): a statement, a metric (a key of kind
number of the project's registry of signals, summed up over a window as a test card of the plugin canvas does it, and
compared with a target), a deadline, the canvas whose product it drives, the problem of the project it answers (at
most one, not dropped: section Problems), a rank among the project's goals (1 first), an owner with the writer role or
above, and a status: `active`, `paused`, or `closed` with a reason (`achieved`,
`dropped`, `expired`). A goal has no budget. Its code is `G-<number>`, given in order and never again: a goal is closed,
never deleted. An admin of the project writes a goal whole as its next revision, and every revision is kept and
audited (`goal.set`); the agent of a run only proposes one, through @builder (proposal kind `goal`). The lens
`product_goals` of the Curator reads the active goals by rank. A goal of the Curator's charter (`{id, what}`) becomes
a goal without a metric the first time the goals are read, its `id` kept as an alias that names it as its code does.

```sh
evo-agents hub goal list --project demo                       # by rank; --status active, paused or closed
evo-agents hub goal show G-1 --project demo                   # with its revisions; --revision N for an older one
evo-agents hub goal set --statement "Fewer searches find nothing" --metric search.zero_rate --aggregate p50 \
  --comparator "<=" --target 0.05 --window-days 30 --deadline 2026-12-31 --project demo   # a new goal: G-<next>
evo-agents hub goal set G-1 --target 0.03 --note "tighter" --project demo                  # the options given change
evo-agents hub goal set G-1 --problem P-2 --project demo       # the goal answers problem P-2; --no-problem clears it
evo-agents hub goal close G-1 --reason achieved --project demo
```

**The Loop** of a project (plan loop-engine), on with the policy's `loop.enabled`, hands its work items out through run
kinds the hub has: a brainstorm to a task run of @strategist, a use case to a task run of @ba (whose version
`srs__propose` writes as the goal's owner), the frame task of an approved use case to one author run in Loop mode, and
the plan that run wrote to a plan run; author and plan runs go to a node of the default agent's pool, in the pool owner's name, with the
caps of `loop.caps`. Its engine `rules/2` goes from the problem a goal answers: each work item carries that problem, a
claim of the cell Problem in testing makes a `discover` of @strategist, and a solution goes through use cases only
when the project keeps them (`loop.use_cases`), else straight to an author run (`docs/loop.md`). A work item that
fails twice gets its triage, and from the third failure the person its last run stands for answers a decision of
category `loop` (run it again, drop it, leave it to a person), which the hub does. More work items in an hour than
`loop.max_items_per_hour` trip its breaker: the Loop reads no event and hands out no run, each admin gets the notice
`loop_paused`, and only an admin resets it.

```sh
evo-agents hub loop status --project demo     # on or off, its breaker, cursor, last tick, work items by state
evo-agents hub loop goals --project demo      # measured values, targets met, overdue dates and work by state
evo-agents hub loop items --project demo --state waiting_human
evo-agents hub loop items --project demo --open --goal G-1 --limit 20 --json
evo-agents hub loop resume --project demo     # an admin resets the breaker that tripped
evo-agents hub goal set G-1 --srs-document ordering --srs-heading "Cart" --metric srs.backlog.open --comparator "<=" \
  --target 0 --aggregate last --window-days 1 --project demo      # aim a goal at an SRS document (--no-srs-document clears)
evo-agents hub loop baseline --goal G-1 --project demo                 # preview the baseline the hub proposes from the graph
evo-agents hub loop baseline --goal G-1 --set UC-1=delivered --heading Cart=undelivered --unknown undelivered \
  --project demo                                                       # an admin fixes it by code, heading and the unknown ones
evo-agents hub loop baseline --goal G-1 --confirm --project demo       # an admin confirms it, once: the Loop builds its backlog
evo-agents hub loop baseline --goal G-1 --set UC-7=unknown --cancel-builds --reason "built in another repository" \
  --project demo                                                       # take a use case from its build: no author run again
evo-agents hub loop adopt PLAN-ID --goal G-1 --use-cases UC-1 --project demo   # a plan of the hub becomes a deliver; more codes follow the first
```

`GET /v1/projects/{p}/loop` is what `status` prints, for anyone with a grant; `POST /v1/projects/{p}/loop/resume` the
admin's reset (403 for anyone else, 409 when the breaker has not tripped), audited `loop.resume`.

Use `hub goal list` for the targets and `hub loop goals` for the measurements, both in rank order. A dash in
`VALUE` means no measurement, not zero. A dash in `REACHED` means the hub cannot compare a value to an active
target. The table omits zero counts; `--json` preserves them and returns null for missing measurements.
An item linked both directly and through the goal's problem or opportunity counts once for that goal.

Use `hub loop items --state waiting_human` to see what needs a person. Each row links to the chain of work
so you can check why it stopped before acting. A queued build waiting for a worker appears with `--open`
but not with `--state waiting_human`. This is a read-only project list, not a list of decisions assigned to you.
Use `hub inbox` for those. The singular `hub loop item` changes state.

Filters combine. Unlike the counts in `hub loop goals`, `--goal` only matches a direct link. Filter by
`--problem` or `--opportunity` to see other items that serve the same need. The hub filters before limiting
results and applies the reader's permissions. In JSON, check `more` before treating the list as complete;
`items[].waiting` gives the details of the reason and `items[].hidden` names withheld stages.

The Loop's work items, for anyone with a grant: `GET /v1/projects/{p}/loop/items` lists them newest first (`?state=`,
`?kind=`, `?goal=` a code or alias, `?open=true` for those not done or cancelled, `?limit=` up to 500, 200 by default,
`more` when more match), each with its kind and cycle, its state and reason with the figures of that reason
(`waiting`: the cap and the count for `concurrency` or `rate`, the worker and why for `worker`...), its runs and
failures, who it stands for, its ancestors by their codes (goal, claim, use case and version, frame task, plan, run),
the work item it came of and the first of its chain (`root`). `GET .../loop/items/{id}` gives one with its chain (every
work item that came of that first one), the stages of its path from the goal to the claim, the use case, the frame
task, the plan, the runs handed out, the merge requests of the plan and the release, and its ledger. `GET
.../loop/goals` measures each goal's metric now against its target, with its work items by state. Each ancestor shows
as its own route shows it: a claim, an SRS document and a task under their labels through `X-Evo-Sink` or the
project's hub sink, a plan, its runs and its merge requests when the reader reads that plan; one the reader may not
read is left out and named in `hidden`. Nothing there writes.

The web shows them on the project's pages Goals (`/p/{p}/goals`, a goal at `/p/{p}/goals/G-1`), Loop (`/p/{p}/loop`,
by state or by chain, a work item's chain at `/p/{p}/loop/items/{id}`) and Decisions (`/p/{p}/decide`). An admin turns
the Loop on or off on the Loop page, as the next revision of the policy (`loop.enabled`, with `if_revision`), and resets
its breaker there; every other member reads.

**The decision board** of a project, `GET /v1/projects/{p}/decision-board` (the web's `/p/{p}/decide`), gathers what
waits for a person, the three gates first: the goals (the month's review once the hub asked for it with the notice
`goal_review`, until a goal gets a revision or the month ends, and each active goal past its deadline), the canvases
(each baseline still proposed with an item to decide, its overdue test cards among them, and each open proposal of a
claim) and the policy (each pending @builder proposal of kind `policy` or `goal`, each repo of the merge queue whose
breaker tripped, each SRS goal whose baseline waits, each plan outside the Loop that holds use cases of an SRS goal's
backlog, and the Loop's breaker); then what the Loop's chain waits on: its decisions of category `loop`, the
decisions of a run it handed out and an author run of its asking in its chat, its merge requests held for a person
(one blocked at a gate says how it goes on: an admin passes a hold at gate 3, a new push moves any other) and its repos
to merge by hand, the merge queue's audit samples not answered, and the SRS versions its use cases drafted
that wait for their review, with their settle chats. The SRS review and the settle chat are no fourth gate: the rules
of the plugin srs stay. Each item has its group and kind, a title, since when, who may decide it (`decided_by`:
`admin`, `writer`, `run_owner`, `srs_reviewer` or `chat_member`, and `deciders`, the logins that may now), the page
where it is decided and the work item it holds up. A proposal of a claim also says what it proposes (`proposal`: the
claim's cell and sentence, its test card in one line, the run that made it and, for a brainstorm of the Loop, the goal
as it reads now), and its link opens it on its canvas (`#proposal-<id>`); the web groups the proposals by goal, then by
run, says once who may decide them, and lets a writer reject a goal's or a run's together with one reason. Anyone with a grant reads the board and sees only what they may
read (a canvas's items under its label, a decision of a run whose plan they read, through `X-Evo-Sink` or the
project's hub sink); each page's buttons call the object's own route, so who may decide is as it was. The job
`hub.loop_notices`, every 5 minutes, sends `goal_review` on the first day of each month to the admins and goal owners
of a project whose Loop is on, and `loop_brief`, the Loop's part of the morning brief, at 07:00 in the Loop's zone to
the goal owners of a project whose Curator sends no brief; the Curator's brief carries that part itself
(`docs/notifications.md`, Notices). Schema 0096 lets `notifications.notice_kind` take both; going back to 0095 deletes
them. It also sends `srs_adopt` once to the owner of an SRS goal (its admins when it has none) for each plan outside
the Loop that holds use cases of the goal's backlog out of any build, with the `evo-agents hub loop adopt` line
(`docs/loop.md`, SRS là nguồn); the kind has the shape of a plugin's, so the check of the column takes it.

## Docs

The feature docs (`evo_agents.hub.server.docs`, migrations 0163, 0233 and 0315) keeps a project's documents: guides and notes
in Markdown, with images, or HTML pages, read on the hub's web by the project's members. A project has it once a layer of its features
turns it on (Branding and features, below): an admin of the project with `evo-agents hub plugin enable docs --project
P` or on the project's Plugins page, or a hub admin in Features. Its page is Docs in the project's menu.

A document is Markdown under a slug of the project (`^[a-z0-9][a-z0-9-]{0,99}$`). Each save is the next version of it,
never changed after: its title, its body (500,000 characters at most) and the body's format (`markdown`, or `html`),
what it changed and who wrote it. A save whose title, body, format and images are those of the latest version writes
nothing. A save that names `base_version` is refused
with 409 unless the document is at that version, and with 0 unless it does not exist yet, so an editor never writes
over a version it did not read and a new document never lands on another of the same slug. Without it, the save goes on
top.

**Folders.** A document sits at the top or in a folder (`folder`): names joined by `/`, at most 4 deep and 200
characters, spaces inside a name collapsed. A save that gives `folder` moves the document there (an empty one to the
top) without a new version; one that leaves it out keeps it where it is. `GET .../folders?folder=PATH` lists a folder:
on its first page the folders right under it, by name, each with the documents in it and under it and its newest
change, then a page of its own documents, the latest change first (`limit`, 50 by default and 200 at most; `cursor`,
the page's `next_cursor`), and `total`. With `q` it lists instead the documents of the folder and every folder under it
whose title or slug holds those words. It reads only what the reader's sink reads, by the label of each document, and
leaves out archived documents unless `all`. Migration 0315 files the round reports of agent-qa (`agent-qa-round-*`) in
`QA rounds`, where the plugin saves them since 0.1.6. The web's Docs page opens folders and pages through them; the
whole list of `GET .../documents` stays for the client and the agents.

**Images.** A writer uploads an image as the body of `POST /v1/x/docs/{project}/images`: a PNG, JPEG, WebP or GIF image
of at most 10 MiB, checked by its first bytes (never SVG, which can carry a script). The hub streams it into its own
blob store and keeps it once per project by its SHA-256 (`docs_images`, which the collection of unreferenced blobs
counts as a reference, so it is never deleted). A version names each image it shows by the name its Markdown gives it,
`![The board](shots/board.png "Apps > Tasks")`: up to five path segments of letters, digits, `.`, `_` and `-`, none
starting with a dot. Every image a version names must be an image of the project. The web shows an image whose source
is such a name, with its title as the caption, from `GET .../documents/{slug}/images/{sha256}`, which the hub serves
to the readers of a document that shows it (`nosniff`, a sandbox CSP, its hash as the ETag); it loads no other image.

**HTML pages.** A save with `format: "html"` keeps the body as a page of its own, an interactive diagram or a
calculator, say. The hub serves it from its own origin at `GET .../documents/{slug}/page` (`version` for an older one,
404 for a Markdown version) to the document's readers, as it serves an interactive answer of a chat (Interactive
answers, above): UTF-8 `text/html`, `nosniff`, no referrer, `Cache-Control: private, no-cache`, under a
Content-Security-Policy whose `sandbox` has no `allow-same-origin`, so the page runs with an opaque origin, reads no
cookie and calls nothing (`connect-src 'none'`, `form-action 'none'`). Its inline scripts and styles run; libraries
load from the CDNs of `outputs.CDN_HOSTS` (`outputs.INTERACTIVE_POLICY`) when the project is not restricted, by the
rule of a chat (its hub sink cleared under the level customer and the location domestic-only), and from nowhere
(`outputs.HTML_POLICY`) when it is. A page shows no image of the project, which an opaque origin could not read: a
save of an HTML version that names images is 422, and a page embeds its images as `data:` URLs. A version's
`page_url` is the address of its page. The web shows the page in a frame with `sandbox="allow-scripts allow-popups
allow-popups-to-escape-sandbox"`, so its links open in a new tab, and links the page alone.

**Who reads and writes.** Readers of the project read, writers create documents, save versions and upload images. A
document carries a label, the project's default or one an admin gives it when creating it (`label`), and every version
and image of it is read under that label through the sink X-Evo-Sink names, else the project's hub sink, as plans are.
A writer who could not read the label a new document would carry gets 422 instead of a document they cannot see.

| Route | Who | What |
| --- | --- | --- |
| `GET /v1/x/docs/{project}/documents` | readers | the documents, each with its latest version (`all`, `sandbox`) |
| `GET /v1/x/docs/{project}/folders` | readers | a folder: its folders, then a page of its documents (`folder`, `q`, `all`, `cursor`, `limit`) |
| `GET .../documents/{slug}` | readers | the document, its versions, and one version whole (`version`, the latest by default) |
| `GET .../documents/{slug}/versions` | readers | every version, the newest first |
| `GET .../documents/{slug}/images/{sha256}` | readers | an image a version of the document shows |
| `GET .../documents/{slug}/page` | readers | an HTML version as a page of its own, under a sandbox (`version`, the latest by default) |
| `POST /v1/x/docs/{project}/images` | writers | upload an image; its hash, media type, size, and whether the project held it |
| `PUT .../documents/{slug}` | writers | save the next version, or create the document at version 1 |
| `POST .../documents/{slug}/archive`, `.../unarchive` | admins | take it out of the list and the graph, or bring it back |
| `PUT .../documents/{slug}/sandbox` | admins | flag it as sandbox, or clear the flag (`sandboxed`) |

`evo-agents hub docs list|show|history|put` is the client. `put FILE` uploads every image the Markdown shows from a
file beside it, once each, renames a path the hub does not take as a name under `images/`, takes the title from the
file's first heading `# Title` (which then leaves the body) and saves the next version; `show SLUG --out DIR` writes the
Markdown and its images back. A file ending in `.html` or `.htm` is saved as it is as an HTML page, titled by its
`<title>` unless `--title`; `show` prints a page as it is and `--out` writes `DIR/<slug>.html`. The agent of a run reads documents with the tool `docs__read` of the hub's /mcp, as the
person it works for (the person who mentioned it in a chat, else who dispatched the run) and, on another member's
worker, only what that member reads too.

A long document overflows an agent's tool result, so `docs__read` also takes `offset` and `max_chars`, both counted in
Unicode code points and both only with `document`. The answer keeps its header (title, version, images), then states
the characters returned, the total length and, when text is left, the version, offset and `max_chars` (the page size just read) to read next; an `offset` above 0 needs that
`version`, so a save between two pages cannot mix versions; offset 0 may leave it out. Without either parameter a version of 20000 characters or fewer comes back whole, unchanged; a longer one returns its first
20000 characters with the same range line, naming the version, offset and `max_chars` 20000 to read on (the hub's HTTP API and web return the whole body). `offset` is 0 or more, `max_chars` 1 or more, and an `offset` past the end is refused. An `offset` with no `max_chars` reads to the end.

```sh
evo-agents hub docs put guide.md --project demo --summary "screenshots of the board"
evo-agents hub docs list --project demo
evo-agents hub docs show guide --project demo --version 1 --out /tmp/guide
evo-agents hub docs put board.html --project demo --summary "the board as an interactive page"
```

An admin of the project archives a document it no longer needs: `evo-agents hub docs archive guide --project demo`
(`POST .../documents/{slug}/archive`). It leaves `hub docs list` (`--all` lists it too), the agent's `docs__read` list
and the knowledge graph, still reads by its slug, and takes no save (409) until
`evo-agents hub docs unarchive guide --project demo` brings it back. Nothing is deleted.

**In the knowledge graph.** The project's graph holds the latest version of each document, a source of the feature
(`plugin.docs`, `evo_agents/hub/server/docs/kg.py`, extension point `kg_sources` of `docs/plugins.md`). A document is
the item `plugin.docs:document:<slug>`, a Document node named by its title, with its slug, version number and that
version's author as props (`document`, `version`, `author`) and a link to its page on the hub's web. Its Markdown is the
item's text (an HTML page's text without a script: its text outside `<script>`, `<style>` and `<head>`, each `<h1>` to
`<h6>` a heading; `evo_agents/hub/server/docs/page_text.py`), with a Section per heading, so `kg_search` finds a document by a phrase of its body, a heading reads as
`plugin.docs:document:<slug>#<heading slug>`, and the link stage reads the codes, plans and files it mentions. Older
versions and images are not read. Each item carries the document's own label, so a reader whose sink does not clear
it never sees the document in the graph, as on its pages. A save that writes a version queues a build of the graph
when the project has one on the hub; a save that changes nothing queues none. A project that turns the feature off
drops its documents from the next build.

A document may open with a YAML block that declares its type, its links to other documents, its level and its
audience, a `chat:<id>` of its brand space; the build makes it a typed node of the project's ontology with edges of the
declared relations, under the joined label (`docs/kg.md`, Typed documents). A type or relation the ontology lacks is
left out; the save answers it in `warnings`, with the fix, and the build in `problems`.

```sh
evo-agents kg query kg_search "three hops without progress" --backend hub
```

## Memories, skills and knowledge graphs

**Memories.** `evo-agents hub memory push` and `evo-agents hub memory pull` sync Claude Code's memory files for a
directory (the current one by default, `--all` for every one on this machine). A directory that is the harness root or a
repo of a hub project belongs to that project; any other directory is personal. A directory several projects claim goes
to the strongest claim: the project whose harness root it is, whatever lists it as a repo; else the project `evo-agents
kg bind --project <name> <dir>` bound it to, among those listing it; else the one project listing it. Anything else, two
projects with one harness root among it, is refused rather than guessed, and a memory synced with one project never
moves to another by itself. When both sides changed a file, the hub's version keeps the name and this machine's lands
next to it as `<name>.conflict-<host>.md`. Deletions cross only with `--prune`; a pull with it also removes the
MEMORY.md line of each file it deletes. `evo-agents hub memory search "a phrase"` searches what you see. The plugin
pulls at SessionStart, pruning only files that did not change here, and pushes at Stop; in the session of a run's
agent on a worker (`EVO_RUN_ID` set) Stop pushes nothing, since nobody reviews that unattended session.

**Failures of the evo-hub hooks** (`evo_agents/hub/hooks.py`). A hook exits 0 whatever happens and prints one line at
most, never a token or what a memory or plan says; an unexpected exception shows as its type only. Signed out, it
sends nothing anywhere. Every request and the whole run have a time budget, and what a run finished is kept (files are
written atomically, `memory-state.json` records what was synced), so the next run does the rest. A hub that did not
answer, or answered with a failure that may pass, is left alone by Stop for a cooldown kept in
`~/.evo/hub/hook-state.json`, and the memory files and digests wait on the machine. One memory sync runs at a time per
machine.

**Audience of memories.** A memory derived from chat messages carries the audience of those chats
(`evo_agents/hub/server/memories/service/audience.py`): its label holds the principals under the key `audience`, sorted, as a
kg/1 label does. Every read of memories gives one that names an audience only to a reader whose audience holds it,
computed at that read as for the graph (Projects and who sees what, Audience), and one whose audience cannot be read to
no one. A write keeps or raises the audience, never lowers it: the stored audience is the memory's own, plus what the
writer says it read (`audience` of `PUT /v1/memories` and of the tool `memory_write`), plus, for the agent of a run,
what the hub showed it. The hub notes that in `runs.seen_audience`: the labels of `kg_*` results, the messages
`chat_message`, `chat_thread` and `evo-agents worker chat read` read, and the memories `memory_search` and
`memory_get` returned. A chat run counts its own chat, and a run that goes on in another run's session counts what
that run was shown. A Claude Code session on a machine sends the audience of its session label (`~/.evo/kg/sessions/`,
which the `kg_*` results and the chat readings of `evo-agents hub mcp` join): the proxy adds it to each
`memory_write`, and the Stop hook, like `evo-agents hub memory push` run inside the session (`CLAUDE_CODE_SESSION_ID`),
to each file it pushes. When that record exists but cannot be read, nothing leaves: the proxy answers `memory_write`
with an error and the push sends nothing. Only an admin of the memory's project who reads it lowers its audience, by
hand and to a part of it: `PUT /v1/memories/{id}/audience` with `audience` and `if_revision` writes a new revision and
the audit row `memory.audience`. Raising it there is a 422, a stale revision a 409, and a personal memory, which has no
admin, a 403. No command of the CLI lowers it.

**Memories of agents.** Each agent profile of a project that is not its default has memories of its own
(`memories.profile_id`, `evo_agents/hub/server/memories/service/agents.py`). The agent of a run under such a profile writes
into its profile's namespace alone, and reads the project's shared memories with its own, never another agent's. A
run under the default profile reads and writes as it always did. A member reads an agent's memories under the
project's read rule, by id or by naming the agent (`GET /v1/memories?agent=<handle>`, `evo-agents hub memory list
--agent <handle>`); a listing or a search that names no agent leaves them out, so `evo-agents hub memory pull` never
brings them to a machine. A writer changes and deletes them like any memory of the project. Every revision a run
writes records where it came from: the run, the profile and version, the person at the run's origin, its hop, and its
chat and chat message; the history of a memory on the web shows it.

A run's writes are fenced, each refusal a 403 whose message the agent reads through `/mcp`: an agent of a profile that
is not the default writes no shared memory and hears that the Curator considers promoting its memories (`docs/curator.md`,
Memory); a chat run, under any profile, neither reads nor writes memories of type `user` (`feedback` stays readable);
a run at hop 2 or more, work one agent handed to another, writes no memory at all; and one run writes at most five
memories, changing one it wrote already counting as no new one.

The prompt of a run under such a profile ends with the index of its agent's memories, newest first: each one's name,
id, type, description and a stale mark, at most 4 KiB and within the room the prompt has left
(`evo_agents/hub/server/memories/service/upkeep.py`). A memory whose label names an audience, such as one written in a chat
(`chat:N`), is listed when the run's agent could open it with `memory_get`: its audience holds the label's (the
owner's, or for a chat run what both people it is cleared for hold), and the run counts as having seen that audience. A profile with no memory its agent could open, and the default profile,
keep the prompt as it was. The agent opens a memory with `memory_get`, which records the read (`memories.read_at`);
the index records none. The daily job `hub.memory_upkeep` archives an agent's memory nobody opened or wrote for 30
days, out of the index and of the runs' searches, and marks stale one citing `code:REPO:PATH` that the project's graph,
read as the memory's owner, no longer has; a project without a readable graph keeps its marks. A writer restores an
archived memory with `POST /v1/memories/{id}/restore` or `evo-agents hub memory restore ID` (audit row
`memory.restore`), and a new revision clears both marks. The Curator's review reads what agents wrote since its last
night and may propose promoting it into a shared memory; an accepted promotion marks the agent's memory promoted, out of
the index, the searches of runs and the upkeep (`docs/curator.md`, Memory). The review lists the agents' memories whose
audience its owner holds, each with its audience, and its run counts as having seen them. A proposal citing such a
memory as evidence carries its audience in its label, so only a member who holds it lists, opens, answers it or reads its
ledger (else a 404, as for a label the member may not read); the shared memory a promotion writes keeps the sources'
audience, so a body from a chat never reaches more people than the chat.

**Session digests.** Stop also pushes the digest of the session once its transcript holds 6 messages, and again after
each turn that changed it, to the project the session's directory belongs to, decided as for memories; a directory of
no project, and the session of a run's agent, whose trace is on the hub already, push none. A digest
(`evo_agents/hub/sessions/digest.py`) counts the calls and failures of each tool (under `gen_ai.tool.name`) and of each program
Bash ran, and keeps what the person wrote, the Bash commands and the text of failed results, each cut short, with the
model, the tokens, the session's id and its directory. It also holds the largest context one message of the model read
(`peak_context_tokens`: its input, cache creation and cache read tokens), how many times the context was compacted
(`compactions`, the `compact_boundary` lines of the transcript), the characters of each tool's results
(`tool_result_chars`), and what the spool of the PostToolUse hook did: how many results it cut (`spool_results`, read
from the note it leaves in a result's place), the characters they had before the cut (`spool_original_chars`) and the
calls that named the spool directory, the agent reading a spool file again (`spool_reads`); only these counts leave
the machine, never a spool file. The hub keeps them, and `digest_show` returns them, null in a digest an older client
pushed. The text of `digest_show`, like that of `run_events`, stays under 24,000 characters, below the 25,000 at which
the hub's tools cut a text for `kg_more`: `digest_show` leaves out the last items of its longest lists and says how
many (a kept item keeps the index that `session:ID:FIELD:INDEX` evidence names), and `run_events` stops before the
event that would go past it and says after which seq to call again; one event's line holds at most 500 characters.
A command that runs several programs (`a && b`, `a | b`, `a; b`) counts a call for each, and a failure counts for a
program only when the command ran it alone or a line of the output starts with its name and a colon
(`evo-agents kg scrub: error: ...`); the other failures of such commands are counted apart (`bash_compound`), so
`evo-agents kg scrub --help; echo ======`, which zsh failed, is not a failure of evo-agents. `bash_kinds` splits each
program's failures by kind: `usage_errors` (a wrong call: a usage line, an unrecognized argument, an invalid choice, or
evo-agents' exit status 2), `env_errors` (the environment: the hub answering 5xx, the network, a timeout, a command the
harness blocked, or evo-agents' 69 and 75) and `other_errors`. `skills` counts each skill the session loaded, through
the Skill tool (its input's `skill`) or typed by the person as `/name` (the transcript's
`<command-name>/name</command-name>`, which fires no Skill call and no PreToolUse hook; Claude Code's own commands,
`/compact`, `/clear`, `/model` and the like, are not skills), and in the window from each load to the person's next
turn the Bash commands, their failures by kind, the person's interrupts (`[Request interrupted by user`) and whether
the turn that closed it corrected the agent (`evo_agents/hub/sessions/friction.py`). `turns` and `interrupts` are the session's.
These fields are null in a digest an older evo-hub plugin pushed; the hub takes such a digest as before and does not
count stored digests again.
Before it leaves the machine every string that looks like a
secret is replaced by `***` (`evo_agents/hub/redact.py`): GitHub, Anthropic, OpenAI, AWS, Slack and Google keys and
tokens, private keys in PEM, hub, web and worker tokens, passwords in URIs, Bearer and Basic credentials, and the value
of any variable or key named as a secret, which is how a lease's value shows in a session; the machine's own hub
token is replaced wherever it appears. The push follows the write rule (the writer role and a hub sink), and the
digest carries the project's default label, so only members whose grant, and the sink they read through, clear it
see it (`GET /v1/projects/{project}/digests`). A later turn replaces the digest; only the member who pushed a session
may. When the hub does not answer, the digest waits in `~/.evo/hub/digest-state.json` and the next Stop that reaches
the hub pushes it, with up to three others that waited. Claude Code runs no Stop hook for a turn the person
interrupted, so a session whose every turn was interrupted, or that closed while a tool ran, had no digest:
SessionEnd now pushes the session's digest too, with those that waited, before it reports the local run ended (its
hook may take 20 seconds of the session's exit; Claude Code 2.1.299 waits for a SessionEnd hook as long as hooks.json
says, up to 60). When SessionEnd did not run either, SessionStart finds the session: it reads the transcripts of the
last 7 days under the Claude Code projects directories, untouched for 10 minutes, of the directories of a hub project
and with no entry in `digest-state.json`, at most 40 for 2 seconds, and queues each of 6 messages for the next Stop;
the others are noted with their size and read again only once they changed. The directories of a worker's runs are
left out. `hub.prune_digests` deletes the digests not pushed for 90 days.

The user-prompt hook also keeps, on this machine alone, each value of a prompt that redaction would mask (a password
in a sentence, the value of `NAME=`, a provider key) in `~/.evo/hub/prompt-secrets.json` (mode 0600), for 7 days after
it was last typed (`evo_agents/hub/prompt_secrets.py`). Everything that leaves the machine from the session redacts
these values too, so a value typed once with a label is masked where it shows again without one (`sshpass -p ...`).

**Session transcripts.** The whole transcript of every Claude Code and Codex session whose directory belongs to a hub
project goes to the hub too, with no threshold of messages: the session's own JSONL file and each of its subagents'
(Claude Code's `<session>/subagents/**/*.jsonl`, a Codex thread whose `session_meta` names another session), every line,
in parts as the session goes on. Stop and SessionEnd (`evo_agents/hub/sessions/transcripts.py`, `on_turn`) only add the session
to `~/.evo/hub/transcripts/queue.json` and start `evo-agents hub sessions sync --wait 15` in the background, detached
from the hook's output, so the hook waits for none of it; SessionStart starts one when sessions wait in the queue or
the last sync of the machine was an hour ago or more. The sync (`evo_agents/hub/sessions/sync.py`) takes the
machine's lock (a second one leaves at once), waits 15 seconds so the turns of a moment go in one part, then sends the
queued sessions, their subagents' transcripts and every transcript changed since an hour before the last sync, takes
the queue again before it lets the lock go, and after it starts another sync when a hook queued a session meanwhile. A
directory decides its project as for memories; a directory of no project sends nothing, nor does the session of a
worker run, whose log is on the hub already. `EVO_HUB_TRANSCRIPTS=0` (or `off`) turns it off. A sync that cannot
reach the hub sends nothing more and the next one sends it; each writes one line to `~/.evo/hub/transcripts/sync.log`.

A part is the whole lines from where the hub's copy ends to at most 8 MiB further (its first line whole however long; a
line over 32 MiB becomes `{"type": "evo-hub-omitted", "bytes": N}`), each line redacted on the machine with
`redact_data`, the same as the digest's (a line that is not JSON with `redact`), the machine's hub token among the
values replaced. A line redaction leaves unchanged keeps its bytes, so line N on the hub is line N of the file. A line
not finished yet waits for the next part. The part goes as a blob of kind `transcript` (gzip of its lines, at most 48
MiB, the same lines making the same blob) through `POST /v1/blobs/uploads` and the presigned PUT, then `POST
/v1/projects/{project}/transcripts/parts` commits the uploads and records each part under the write rule (the writer
role and a hub sink that clears the project's default label, which every transcript carries). A part continues its
file: it starts at the byte where the hub's copy ends and at the line after its last. Each part comes back `stored`,
`held` (the hub has this very part: a request sent again), `conflict` (send again from the `source_bytes` the answer
gives), `missing` (no blob of that hash: upload it), `refused` (another member sent this transcript first) or
`deleted`. So a part sent twice is stored once, and a machine that went down mid-way loses nothing. A Codex rollout
compressed to `.jsonl.zst` is read through `compression.zstd`, the `zstandard` module or the `zstd` command; without
any it is skipped and said so. Reading and redacting a part took about 1.9 seconds for 8 MiB on an Apple M4 Pro
(2026-10-19), so 5 GB of transcripts take a backfill about 20 minutes.

`evo-agents hub sessions backfill` sends every transcript still on the machine that the hub does not hold whole
(`--project`, `--since YYYY-MM-DD`), asking the hub first how far it holds each (`POST .../transcripts/held`), so a
second run sends nothing, nor does a machine that lost `~/.evo/hub/transcripts/state.json`. `--dry-run` counts the
sessions and files of each project, those the hub holds whole, those it misses, and among the sessions missing one
those unchanged for more than an hour (`missing_ended`), which should be on the hub already. It looks in
`$CLAUDE_CONFIG_DIR/projects` (else `~/.claude/projects`), every `~/.claude*/projects`, the projects directories a hook
named, and `$CODEX_HOME` (else `~/.codex`) `sessions` and `archived_sessions`. A transcript deleted on the hub is not
sent again. Nor is a Codex rollout that only imports another agent's session (Codex Desktop's import of a Claude Code
session): every `turn_id` it names starts with `external-import-turn-`, and the hub holds that session from the agent
that ran it. The sync counts it as skipped and keeps the answer in its state until the file changes; a rollout in which
Codex took a turn of its own after the import is sent whole.

Postgres holds the index (schema 0052): `session_transcripts`, a row per transcript file (session, `file` `main` or
`subagents/...`, project, the member who sent it first, machine, runtime, directory, the project's label, bytes of the
file the hub holds, lines, parts, their bytes gzipped and redacted, the chain of their hashes, when its lines start
and end), and `transcript_parts`, the parts in order; the content lives in the blob store. Going back to 0051 drops
both tables and leaves the blobs as rows of their project. `GET /v1/projects/{project}/transcripts` lists the
transcripts the caller may read (by session, member, machine, runtime, `since`), and `GET .../transcripts/{session}`
shows one session's with their parts; both need a grant and go through the read rule with the transcript's label and
the sink, as digests do. `GET .../transcripts/usage` counts what the project holds: sessions, transcripts, parts,
bytes in the blob store, per member, and the retention (`evo-agents hub sessions usage`, `list`, `show`), for a reader
whose grant takes the project's default label through the sink (404 otherwise, as the night's figures). An admin of
the project deletes the content of one session's transcripts or of all of the project's (`DELETE
.../transcripts/{session}`, `DELETE .../transcripts`, `evo-agents hub sessions delete SESSION|--all`), with an audit
row `transcript.delete`; the rows stay, marked deleted and without parts, so no backfill sends them again, and the
blobs no part names leave the bucket. `hub.prune_transcripts` does the same for the transcripts that got no part for
`EVO_HUB_TRANSCRIPT_DAYS` days (365 by default), and drops the blobs of kind `transcript` a project holds that no part
names, a day after they came. Neither touches what is computed from transcripts elsewhere.

**Session facets.** The job `hub.analyze_facets` (`evo_agents/hub/sessions/facets/job.py`) reads each session and each run
that ended once, without any model, and keeps what it counted in `session_facets` (schema 0054): one row per session
of a project, made from its transcripts (the session's own and its subagents') or, while the hub holds none, from its
digest, and one per run that ended (`done`, `failed`, `lost`, `cancelled`, a local run's `ended`), made from the log its
worker uploaded (blob kind `run-log`) or else from its events on the hub. A facet (`evo_agents/hub/sessions/facets/core.py`,
`facet_readers.py`) holds the tools with their calls, failures, output size and time; the failures by cause (the
environment causes of the Curator's review, else `work`), each with where it first came (`main:LINE` of a transcript,
the seq of a run's event); the commands, those run again and the programs; the files read and edited; the calls of the
knowledge graph's tools, those that named no node, the searches after them and the first one after a miss, and of the
files edited after the first call, those an earlier result named and those among its first five; the context of the
first request and the largest; the compactions with their trigger and size; the tokens with cache reads and writes and
the cost (Claude Code's `cost-state`, a run's `usage`); each hook's runs, time and timeouts; the skills loaded; the
errors of the model's API; what the person wrote with the turns that correct the agent; and, for a Claude Code
session, the characters each source of context put into its main thread (`sources`: the always-loaded files of the
`instructions` attachments, the instructions of MCP servers, the skill list, the text of hooks) with each always-loaded
file, its path (the home directory as `~/`), its type and its size (`loaded`), null for a Codex session, a run and a
digest. Its lists keep the names
and shapes of a digest's, so `session:ID:FIELD:INDEX` names an entry of a facet as it names one of a digest. The facet
of a digest says null for what a digest does not hold. A Codex session whose every turn was imported from another
agent says `imported: true` (`FACET_VERSION` 4): the history run, the clusters, the night's figures, `history_sessions`
and the corrections of the decision API leave it out, since the same session counts once from the agent that ran it.

Each pass, every 5 minutes and one at a time, takes up to 200 sessions and runs, the latest first, quiet for 10 minutes,
and stops after 240 seconds; the next pass goes on. A facet is made again when its content changed (a session's
fingerprint is the md5 of its files' chains of hashes; a run's, its log's hash and its count of events) or when the
facet's version (`FACET_VERSION`) did; a facet made from transcripts is never replaced by one from a digest. The job
holds no lock on the tables the hub writes to: each read is a short transaction of its own, the blobs are read and
parsed outside any, and a facet is written with one upsert. A blob store that does not answer, or a blob that is
missing, fails the attempt: the facet made before stays, and the row counts `attempts` with the `error` and waits
5 minutes before the next one, twice as long after each failure up to a day. A session's facet has no foreign key to its
transcripts, so deleting their content, by an admin or by the retention, leaves it: the hub keeps facets without a
limit, until the project goes. Going back to 0053 drops the table, and the job makes the facets again. Since schema
0059 a row also holds the facet a cheap model wrote of it (`llm`), which the night's history run writes (The Curator's
history run, above); a facet made again from other content makes the facet of the model wait to be written again.

**Long tool output.** PostToolUse (`evo-agents hub hook post-tool-use`, `evo_agents/hub/spool.py`) keeps a long
result out of the model's context. A successful result of Bash, Grep, WebFetch or an MCP tool longer than 10,000
characters is written whole to `~/.evo/tool-output/<session>/<tool_use_id>.txt` (directories 0700, file 0600), and
the model gets, in the tool's own output shape, its first and last 1,500 characters around one line that names the
size and the file. A Read without an offset or a limit is cut only past 40,000 characters, and keeps its first 20,000
characters of whole lines, with no tail, since Claude Code numbers the lines; its line says from which line to Read on
if the rest is needed. The tools of evo-hub and evo-kg pass whole: they cut their own text at 25,000 characters and
give the rest through `kg_more`, and Claude Code saves an MCP text over 50,000 characters to a file itself. So does a
Bash call that prints a plan's handoff (`evo-agents hub plan handoff`), sized by its own budget.

The numbers come from the Claude Code transcripts of one laptop from 2026-10-13 07:41 to 2026-10-18 (669 transcripts,
353 of them subagents, 50,255 tool calls), measured with the scripts of the harness's
`research_notes/Rà soát quản lý context/`. A result counts as saved after the agent's reads of its spool file, and
its reruns of the same call within 10 calls, are taken off:

| Tool | Results | Size | What the numbers decided |
|---|---|---|---|
| Bash | 38,087 | 95th percentile 10,729 | spooled at 10,000, 67% of their characters saved; the band from 10,000 to 15,000 still saved 38%, so the threshold, head and tail stay |
| Read without offset or limit | 914 | median 4,528, 90th percentile 24,307, 95th 32,311 | of 287 cut at 10,000 with a 1,500 head, 91% were read again, 95% of those from the line the note named and 59% to the end, in every size band: 8% saved, 338 extra model calls. No head short of the file avoids that, so more reads stay whole: at 40,000, 36 reads are cut (21% of all Read characters), each keeping 20,000, and the same calls replayed make 74 extra model calls |
| WebFetch | 861 | median 1,382, 95th percentile 23,858 | the 58 over 10,000 held 59% of WebFetch's characters and were never cut, since WebFetch was not in the matcher |
| evo-hub and evo-kg | 440 | 95th percentile 23,514 | cutting them at 10,000 hid what `kg_more` and `plan_handoff` give whole |

`EVO_SPOOL_THRESHOLD` changes the threshold (`0` or `off` turns the hook off), `EVO_SPOOL_READ_THRESHOLD` that of a Read
(`0` or `off` leaves every Read whole; the head is half of it, at most 20,000), and `EVO_SPOOL_DAYS` how long a file is
kept (7 days); the hook deletes older files, at most once an hour. A Bash output over 30,000 characters, which Claude
Code already saves in its session directory with a 2,000-character preview, is copied from that file, so the spool
file holds all of it. A failed call (PostToolUseFailure, whose output Claude Code already cuts to about 10,000
characters of head and tail, enough to see why it failed), an image, a Read with an offset or a limit, and a call that
names `~/.evo/tool-output` pass unchanged. The hook runs in worker runs too, talks to no hub, never sends a spool
file anywhere, and adds the start of the interpreter to each Bash, Read, Grep, WebFetch or MCP call (about 0.15
seconds with `uvx` in front of it, before the plugins ran `evo-agents` from the PATH).

Codex does not take this hook. Tried with codex-cli 0.153.4 on 2026-10-12: a command that printed 51,013 characters
reached the model as about 40,000, cut in the middle (`Warning: truncated output (original token count: 13026)` and
`…3026 tokens truncated…`), with no file; a PostToolUse hook gets that cut output, not the whole; Codex ignores
`updatedToolOutput`; and `decision: "block"` does replace the result, but as `Script failed` with the hook's text as
the script's error. The hook therefore leaves a payload from Codex (it carries a `turn_id`) unchanged, and Codex's
own limit, `tool_output_token_limit` in its `config.toml`, is the only knob there.

**Local sessions.** The evo-hub plugin's UserPromptSubmit, PostToolUse (`local-tool`, a group of its own with no
matcher, next to the spool's), Stop and SessionEnd hooks (`evo_agents/hub/local/sync.py`) register a Claude Code
session of a hub project, without `EVO_RUN_ID`, as a run of kind `local` (`PUT /v1/projects/{p}/local-runs/{session}`),
and report its state (`POST .../state`: `running` at a prompt and a tool, `idle` at Stop, `ended` at SessionEnd) and its
log (`POST .../events`, gapless `seq`). The project is the one of the session directory, as for memories; a directory
of none is asked once and remembered in `~/.evo/hub/local/<session>.json`. Sent: session id, directory, machine, the
first line of the first prompt (120 characters), the account (`evo_agents/hub/local/account.py`), the agent's text
(4,000 characters a message), and per tool call its name, input (300 characters) and result (400 characters), all
through `redact_data` on the machine, as the digest is. The account of a Code tab session is read from
`<data folder>/claude-code-sessions/*/*/local_*.json` (the record that holds the session id; its first `*email*` value)
and the claude-profiles profile whose data folder it is; of a CLI session from `oauthAccount.emailAddress` of
`$CLAUDE_CONFIG_DIR/.claude.json` or `~/.claude.json`; otherwise `unknown`. [Unverified] The record's layout was not
checked on a Mac. `EVO_CLAUDE_DESKTOP_DIRS` overrides the data folders.
What the session spent goes with its log (`evo_agents/hub/local/usage.py`): PostToolUse and Stop read the transcript's
new lines, and its subagents' under `<session>/subagents/`, from where the last hook stopped, and send a `usage_update`
of each model's tokens of the API calls read (`scope` delta, each message id once) and one for each `cost-state` line,
Claude Code's own count of the session's cost and `modelUsage` (`scope` total). The run's `spend` takes the cost-state
as reported and prices the calls after it at list prices (`docs/workers.md`, What a run spent itself). A local run
with no such report (a session before this, or a machine on an older plugin) is read from the transcripts the hub holds
of its session by the job `hub.local_spend` (`evo_agents/hub/local/spend.py`, every 5 minutes, 100 runs a pass, the
latest first), once its transcripts are quiet for 10 minutes, and again when they change (`runs.spend_transcripts`).
A plan write (`evo harness step`, `hub plan step`, the MCP `plan_step`, which the proxy sends with the header
`X-Evo-Local-Run`) names the session's run (`CLAUDE_CODE_SESSION_ID` of the tool's environment, else the newest live
session of the directory), so the revision is recorded for the run and the run shows that plan and step; a hub that
does not know the run gets the write again without it. `EVO_HUB_LOCAL_SYNC=0` (or `off`) turns the hooks into no-ops;
the Stop digest and memory push are unchanged. Claude Code runs no Stop for a turn the person interrupts (Esc) or an
API error ends, and a Stop may fail before it writes the session file; so a Stop of any session of the machine reads
the end of the transcript of up to 3 other sessions whose file still says `running` and sends `idle` with their last
words when the turn is over: the agent's end of turn, an API error or the interruption mark, untouched for 90 seconds,
or a model that owes an answer for 30 minutes (a session that died). A tool call with no result yet stays `running`,
and the hub still ends a run silent for 24 hours. A PostToolUse hook asks the hub at most every 2 seconds, with request
timeouts of 1.5 s and a deadline of 6 s; events wait in the session file (500 at most) while the hub does not answer
(the same cooldown as the digest) or refuses the session (10 minutes), and go in order afterwards. Every hook exits 0.
The questions of the session reach the member too (`docs/notifications.md`, A decision of a local run): a PreToolUse
hook on AskUserQuestion (`local-ask`, 15 s) puts each question of the dialog to the hub and does not wait, PostToolUse
reports the answer given in the dialog, and UserPromptSubmit hands the agent the answers that came from the hub after
it stopped waiting.
The session's files become outputs of its run (Outputs of runs; `evo_agents/hub/local/outputs.py`): each file
SendUserFile sends (its input's `files` and `caption`), each page the Artifact tool publishes (its `file_path`, the
caption naming the page's title and claude.ai link), each file of `evo-agents hub send FILE... [--caption TEXT]` (a CLI
session has no SendUserFile; the command finds the session by `CLAUDE_CODE_SESSION_ID`), all of source `sent`, and
every image block of a tool's result (an MCP or Playwright screenshot, a Read of an image), of source `tool`. The
tool's `tool_call_update` keeps, after its text, a content block per image in place of its base64: the ACP
`resource_link` a worker's run writes (`{"type": "resource_link", "uri": "evo-output:sha256:<hex>", "name",
"mimeType", "size"}`, `evo_agents.hub.outputs.output_link`), which the run's outputs match by SHA-256. A shape the
hook does not know is passed over. The `local-tool` hook parses its payload whole up to 64 Mi characters (the other
hooks stop at 1 MiB), and of a longer one still makes the tool's event from its first and last characters. No upload
runs in a hook: the hook writes an image's bytes and the queue under `~/.evo/hub/local-outputs/<session>/` and starts
`evo-agents hub send --queued` in the background, detached, unless one runs or the hub did not answer in the last 15 s;
Stop, UserPromptSubmit and SessionEnd start it too while outputs wait. The sender copies each file sent (a text file
through `redact_data`, as the events, captions too), reads the project's switch (off: the images are deleted unsent and
no longer taken), then uploads and records in batches of 100; an output the hub refuses is dropped and named in
`send.log`, and a hub or blob store that does not answer keeps everything for a later run. A question of the dialog
carries the outputs of source `sent` of the turn (since the person's last message), waiting up to 3 s for those not
recorded yet. Queues untouched for 7 days are deleted.
[Unverified] The Codex plugin loads the same hooks.json; whether a Codex session registers a local run was not tried.

**Codex.** The evo-hub plugin's SessionStart and Stop hooks run in a Codex session of a hub harness too, so a Codex
session on a laptop gets the same memory sync, plan copies, context line and session digest as a Claude Code one.
Codex installs the plugin from the same marketplace, with
`codex plugin marketplace add https://github.com/maycuatroi1/evo-agents` then `codex plugin add evo-hub@evo-agents`.
Codex calls a hook with the same JSON on stdin as Claude Code (`hook_event_name`, `cwd`, `session_id` and
`transcript_path`, Stop adding `turn_id` and `last_assistant_message`) and injects a SessionStart hook's
`additionalContext` into the session as a developer message before the prompt, so the evo-hub context line reaches
the model. The digest of a Codex session is built (`evo_agents/hub/sessions/digest.py`) from the rollout the hook's `transcript_path` names (the
`~/.codex/sessions/.../rollout-*.jsonl` log, whose first line is a `session_meta`), through the same redact on the
machine and with the same fields as a Claude Code digest: `peak_context_tokens` is the largest
`last_token_usage.input_tokens` of the rollout's `token_count` lines (as the Codex runtime measures a run's peak), the
usage comes from the running `total_token_usage` (the cached part moved to `cache_read_input_tokens`), the tools,
commands, edits and errors from the normalized `item_completed` item stream (shell runs, MCP calls, file changes and web
searches), and `compactions` from the `ContextCompaction` items. The spool leaves a Codex result as it is, so
`spool_results` and `spool_original_chars` are 0 and `spool_reads` counts the shell runs that name the spool directory.
The `js`/node_repl and agent-spawning tools that the item stream does not normalize are not counted, and `files_read`
is 0 since Codex reads files through the shell, which the commands already hold. A Codex digest counts a skill only
when the person named it (`$name`), which the rollout marks with a message of the person that starts with `<skill>`
and names it; a skill the model reads on its own with `cat .../SKILL.md` leaves no such mark and is not counted. Its
interrupts are the `turn_aborted` events.

What Codex requires and does not allow (tried with codex-cli 0.153.4 on 2026-10-12): Codex runs a hook only after its
source is trusted, persisted as a `trusted_hash` under `[hooks.state."evo-hub@evo-agents:hooks/hooks.json:..."]` in
`~/.codex/config.toml`; an untrusted hook is skipped silently in `codex exec`, and `--dangerously-bypass-hook-trust`
runs it without that trust (for automation that vets its own hooks). So the owner trusts the evo-hub hook once on each
machine (the first interactive session that loads it prompts for trust). Codex also clamps a `SessionEnd` hook's timeout
to 3 seconds, but keeps the `SessionStart` (30 s) and `Stop` (25 s) timeouts the evo-hub plugin declares, which is where
its work runs. Codex does not take the PostToolUse spool hook (above). As in Claude Code, the hooks exit 0 whatever
happens and never fail a Codex session.

**Skills.** `evo-agents hub skills publish skills/house-style --scope global` packs a skill directory (10 MiB at
most) and publishes a new version; `--scope project:demo` publishes it to a project. `evo-agents hub skills sync`
writes the latest version of every skill you see into the skills directories of each runtime on the machine
(`claude`, `agents`, `codex`, `cursor`, `gemini`), and project skills into the harness's `.claude/skills` and
`.agents/skills`. It changes only directories it wrote itself (`--adopt` also takes over copies made by hand),
saves a copy before replacing anything (under `~/.evo/hub/backups/`), and `--check` reports without writing.

A global skill has an audience: `everyone` (every signed-in member reads it) or `admins` (hub admins alone, the logins
of `EVO_HUB_ADMINS`). A project skill is always `everyone`; the project's grants decide who reads it. For a member who
is not a hub admin an `admins` skill does not exist: `GET /v1/skills`, the `skill_list` tool, `hub skills list` and
the `/skills` pages leave it out, its page, `GET /v1/skills/global/{name}` and its bundle answer 404 as for a skill the
hub does not have, and `hub skills sync` (with the `SessionStart` check of the evo-hub plugin, which counts what it
would change) never writes it. The agent of a run sees what the run's owner sees: the `admins` skills when the owner is
a hub admin, although the agent itself is never one. A new global skill is `everyone`'s unless `hub skills publish
--audience admins` says otherwise; publishing a version with `--audience` changes it, and without it the skill keeps
its own. A hub admin changes it alone with `evo-agents hub skills audience house-style admins` (or `everyone`), with
`PUT /v1/skills/global/{name}/audience`, or with the switch "Hub admins only" of the card "Who sees this skill" on
the skill's page on the web, a card only hub admins see; the lists and the page tag such a skill "Hub admins only".
Each change adds one audit row, action `skill.audience`, target `skill:global/<name> audience=<was>-><is>`. Upgrading
to the hub version that adds it leaves every skill that exists `everyone`'s, so nobody loses one; a skill made `admins`
later is removed, after a backup, by the next `hub skills sync` of a member who no longer sees it.

Publishing a project skill needs the writer role on the project and a hub sink that clears its default label,
whatever the credential: a machine token (`evh_...`), a web session, or the app session (`eva_...`) of a member a
first-party app signed in. An app publishes the skills of its project with the session of a member who holds the
writer role, or with the machine token of the member that operates its workspace, through the same four calls
(`POST /v1/blobs/uploads` with kind `skill-bundle`, the PUT, `POST /v1/blobs/commit`, then `POST
/v1/skills/projects/{project}/{name}/versions`). A reader's session gets 403 at the upload and at the publish. An
agent that runs on the hub reads the skills its skill axis allows (section Hub runtime).

**Knowledge graphs.** A project's graph is built on the hub from the run logs machines push. `evo-agents hub kg push
--project demo` sends the connector runs of a local corpus the hub lacks (`kg sync` pushes each run itself); a run whose label the hub sink
does not clear stays on the machine. It reports a line per run and per batch of blobs on stderr. Blobs go in commits of
at most 100 uploads and 256 MiB, each given time in proportion to what it carries. A commit that gets no answer may
still finish on the hub, so the push asks which of its blobs the project holds before calling it failed. A run that
fails for a reason that may pass (no answer, 408, 429, 502, 503, 504) is pushed again from its start, up to three times,
10 and 30 seconds apart; the hub answers what it has already and only the rest is sent. The hub merges the runs of every
machine the way a local corpus does (`evo_agents/kg/corpus.py`). A source whose `ref:`, `repo:` or `path:` changes
starts a new epoch on each machine at that machine's first run after the change, so for the files several machines read,
the runs of the machine that switched last win from then on. A git source's newest run names the commit it read and how
many commits that was behind the remote's default branch on the machine that synced it; a build keeps that, and
`kg_status`, `kg_node`'s links and the project's knowledge graph page (`GET /v1/kg/{project}/graph`, `sources`, for the
sources the member can see) show it. `evo-agents hub kg build --project demo --wait` queues a
build and waits for it, and `evo-agents hub kg builds --project demo` lists them. Once a build succeeded, `evo-agents kg
serve --backend auto` and the hub's `/mcp` answer the `kg_*` tools from it, filtered by the read rule and the reader's
audience (Projects and who sees what, Audience). A reader who does not hold every audience of a build gets the counts
of `kg_status` and of the graph pages within their own audience, and for a project whose graph holds chats every
answer that names a build gives its nodes and edges as null (`GET /v1/kg/{project}/builds`, `.../builds/{id}`), since
those totals count messages most members may not read.

**Where a build spends its time.** Each build the worker ran keeps `stages` in its coverage
(`kg_builds.coverage.stages`), and `GET /v1/kg/{project}/builds` answers it for each build: `seconds`, the seconds
spent in each stage, and `ended_in`, the stage the build was in when it failed or its worker stopped it, null once it
succeeded. The stages are `inputs` (the hub's tables read), `sources` and `corpus` (the run logs and blobs brought into
the worker's cache), `graph` (the pipeline, with `graph/map`, `graph/link`, `graph/entities`, `graph/entity_map`,
`graph/assemble`, `graph/clusters`, `graph/review` and `graph/rows` inside it, each counted in `graph` too; `graph/assemble` holds `add`, `join` and `text`, and `join` holds `nodes`, `edges`, `drop`, `write` and `keys`), `passes`
(the hub's passes over the rows, such as the vectors) and `record` (the graph written to the tables). A stage left out
did not run; one still running when the build ended counts until then. `evo-agents hub kg builds` starts the OUTCOME
of a failed build with `in <stage>:`, and its `--json` holds the seconds. The table shows QUEUED, STARTED and FINISHED
(UTC; `-` where the build has none yet), so the wait in the queue and the run time can be told apart. For the
messages the hub records when a worker stopped, the 80-character OUTCOME cell gives a short form that keeps the stage
and what became of the replacement: a new build queued, the project's waiting build taking over (no second job), or none
queued because the project is archived; the result of the recovery task lists those projects under `queued`, `reused`
and `not_queued`; `--json` keeps the error as recorded. A build whose worker was killed without
being stopped (its stall found later) records none. The worker-kg log says the same in the `stages` of its lines
`kg build succeeded`, `kg build failed` and `kg build stopped with the worker`.

**A build that takes over a stopped one.** The work of each unit (map, link, the entities step) is memoized in the
worker's cache as it goes, and two stage results are kept there too, under `checkpoints/` of the project's cache
directory: the pipeline's graph once `graph/assemble` ended, and the rows once `graph/rows` ended. Each is keyed by the
build's inputs: the corpus state, the inputs `kg build` compares to skip an unchanged corpus (code versions, knowledge,
ontology, cursors), the project's knowledge settings, the head graph, the entity answers and maps, the names of the
entity keys and the entities flags. A build with the same key, such as the waiting build that takes over one whose
worker stopped or was killed with no new run pushed in between, reads them instead of running those stages again
(`graph/checkpoint` counts the seconds of writing them, and its coverage lists `checkpoints_reused`), and runs the
rest: clusters and review after the pipeline's checkpoint, the passes and the record after the rows'. The coverage of a
build that succeeds says, in `checkpoint_reads`, how each checkpoint it tried to read went, by stage (`rows`, then
`pipeline`, which a build that read its rows does not try): `not_found` (no file), `header_mismatch` (another key or
an older format), `unreadable` (cut short, not gzip or not a pickle) or `loaded`. A read that failed for another
reason, such as a class whose fields changed, is left out, and so is the whole field when the build kept no checkpoint;
`kg health --json` shows it with the rest of the coverage. A build whose
inputs differ reads neither and deletes them; a build that succeeds deletes them. A code change that changes what a
stage gives raises the version `kg build` compares, as it does for an unchanged corpus.

**The state of a source.** At ingest the hub reads from each run's log what a sync needs of it and keeps it in
`kg_ingests` (schema 0252): the run's status (`ok` or `failed`, from its `run_end`), lineage and epoch, start and end
times, and the cursor of its last state message. A run whose `run_end` does not say when it ended (`finished_at`, which
`kg sync` writes from this release on) ends when the hub received it. `GET /v1/kg/{project}/sources/{source}/state` (the writer role, and
`/v1/worker/kg/{project}/sources/{source}/state` for the worker on duty) answers from them: how many runs the hub
holds of the source, the newest run and the newest that ended ok, the cursor the next run resumes from, the lineage and
epoch of the run whose (epoch, run id) is highest, and the source's live items with their rev and rev_time from the
latest build's corpus, optionally only the ids that start with `?scope=` (at most 200000, `items_cut` past that), or
none with `?items=false`, for a caller that reads only the runs (`kg sync --due`). Runs pushed since that build are not
in the items yet. A run pushed before 0252 counts in `unread` until the next build
reads its log and fills its facts in (`fill_run_facts` of `evo_agents/hub/kg/store/source_state.py`), or marks it `failed`
when its log cannot be fetched or read, so `unread` is 0 after the first build that succeeds. While it is not 0, a
caller that needs those runs asks for a build and reads again; the worker on duty, which may not ask for one, reports
the source `skipped` and reads it at a later look, once a build read them. `unbuilt` counts the runs of the source the hub
received after the latest build of main started, which the items do not show yet. `held` lists the removals the
deletion guard held back, from the `held` and `listed` of each run's `run_end` (schema 0253): for each scope, those of
the newest run that ended ok and listed that scope completely, each with that run's id, its reason and the item ids,
which `kg sync --accept-removals` applies. A run that lists a scope completely works its removals out again, so one
that holds none of it clears that scope's hold, as the run of `--accept-removals` does for the scopes it applies; a
run that does not list a scope leaves its hold as it is.

**kg sync against the hub.** `evo-agents kg sync` keeps no corpus on the machine (`evo_agents/hub/kg/client/sync.py`): for
each source it reads that state, gives the connector the hub's cursor, takes the epoch from the hub's lineage, works the
removals of a complete listing out from the hub's live items, writes the run's log and blobs to a spool under the
project's kg home, pushes them as `hub kg push` does, and deletes the spool. `--accept-removals` pushes a run of
tombstones for the held items the hub still holds alive, `--due` reads when each source's last ok run on the hub
ended (`?items=false`), and `--build` asks the hub for a build and waits for it, as `hub kg build --wait` does.
`--push` is accepted and changes nothing. A sync of every source leaves out a source whose label the hub sink does not
clear and says so (`left_out` in `--json`); naming one with `--source` fails. A machine not signed in to a hub cannot
sync: `kg sync` says so and exits 1. The worker on duty syncs the same way through `/v1/worker/kg/{project}`.

**Clusters, review and decisions.** A build with the `clusters` extra groups the graph into named clusters, computes
a review queue by seven rules, and applies the decisions writers took on the hub (`docs/kg.md`, Clusters, Review,
Decisions). Every read goes through the reader's view of the graph: sizes, kinds, link weights and labels are recounted
over what the reader can see, a cluster with no visible member is absent, and a review item or a decision that names a
hidden node is not listed. A graph without clusters answers an empty list with the reason.

- `GET /v1/kg/{project}/clusters` gives the level-1 clusters with their kinds, the links between them and, unless
  `nodes=false`, the projected nodes with their cluster ids and the edges between them, for the map.
- `GET /v1/kg/{project}/cluster?id=` gives one cluster: its subclusters, members, their edges and its neighbouring
  clusters; 404 when the reader sees none of its members.
- `GET /v1/kg/{project}/whole?limit=` gives every node the reader can see, at most 20000 by id order with `truncated`
  set when it cuts any, and the edges between them in a compact form, for the view of the whole graph.
- `GET /v1/kg/{project}/review?rule=&cluster=&state=open|dismissed|all` gives the queue with its counts per rule and
  `can_dismiss`; `POST .../review/{fingerprint}/dismiss {reason}` dismisses an item (the writer role).
- `GET /v1/kg/{project}/decisions?state=` lists the decisions newest first, each with its history, with the project's
  decision revision and `can_decide`. `POST .../decisions {kind, src, rel, dst, reason, base_rev}` takes one and
  `POST .../decisions/{number}/{accept|reject|undo} {reason, base_rev}` steps one; the writer role, 409 when
  `base_rev` is stale, 403 for a reader, 404 without a grant. Taking, accepting and undoing queue a build.
- The MCP tool `kg_propose` of `/mcp` writes a proposal for a writer to accept or reject.

```sh
evo-agents hub kg clusters --project demo --json            # the level-1 clusters: id, level, parent, label, size, kinds
evo-agents hub kg clusters show c:0123456789ab --project demo     # one cluster: subclusters, members, neighbours
evo-agents hub kg review --project demo --rule possible_duplicate --json
evo-agents hub kg review dismiss r:0123456789abcdef --reason "two copies by design" --project demo
evo-agents hub kg decisions --project demo --json           # every decision: number, kind, state, src, rel, dst, history
evo-agents hub kg decisions deprecate demo:docs/old.md --reason "replaced by docs/new.md" --project demo
evo-agents hub kg decisions merge demo:src/a.py --to demo:src/b.py --reason "same module" --project demo
evo-agents hub kg decisions link usecase:KB-01 --rel implements --to demo:src/a.py --reason "..." --project demo
evo-agents hub kg decisions accept 12 --reason "checked" --project demo   # also reject and undo
```

`--base-rev` names the revision read; without it the command uses the hub's revision now. `--state` filters the list
(`proposed`, `active`, `rejected`, `undone`, `orphan`).

**Dropping a source.** To drop a source from knowledge.yaml once the hub holds runs of it, run `evo-agents hub kg
forget-source --project demo --source old-repo` first (the writer role; `--source` repeats), then remove the source
from knowledge.yaml and push as usual (`evo-agents kg sync --push`). In the other order the push is refused: a source
the config does not declare takes the highest label, the hub sink does not clear it, and the hub holds runs of it, so
`PUT /v1/kg/{project}/config` answers 422 naming this command for each dropped source, and `kg sync --push` and `hub
kg push` print it. `DELETE /v1/kg/{project}/sources/{source}` takes the source's runs off the hub in one transaction
holding the blob lock. It deletes the source's ingested and pending runs and the project's rows of their logs, writes
an audit row `kg.forget` (`<project> source=<id> runs=<n>`) and queues a build; the next hourly prune deletes the log
objects from the bucket. The blobs the
runs referred to stay the project's, as those of superseded runs do; `evo-agents hub kg scrub --purge` deletes those
holding a secret. The worker's build cache cannot take a merged run back, so a build that finds a run the hub no
longer lists starts its cache again and fetches what it needs (`evo_agents/hub/kg/build/build.py`). A source the hub
config still declares comes back with the next push of a machine that holds its runs; `forget-source` warns when that
is the case. Taking off a source the hub holds no run of changes nothing.

```sh
evo-agents hub kg forget-source --project demo --source old-repo  # asks first at a terminal; --yes does not
evo-agents kg sync --push                                         # then: knowledge.yaml without old-repo
```

**Uploading an archive.** A writer sends a `.zip`, `.tar`, `.tar.gz` or `.tgz` as a source of the project's graph with
`evo-agents hub kg upload FILE --project demo [--source NAME] [--label L]`; each upload is a row of `kg_uploads`
(migration 0200). Without `--source` the source is the
file's name without its suffix; without `--label` the archive takes the project's default label. The archive can be up
to `EVO_HUB_KG_UPLOAD_MAX_BYTES` (20 GiB by default). From the CLI the bytes never pass through the API. `POST
/v1/kg/{project}/uploads` checks the writer role, the size (413 over the limit) and the label against what the hub sink
clears (422 above it, as for `kg sync --push`) before any part leaves the machine. It then starts an S3 multipart upload
under `kg-archives/` in the blob store. The CLI asks for presigned PUTs a few parts at a time (`POST
.../uploads/{id}/parts`), each part 64 MiB, below the 100 MB Cloudflare takes, and sends four parts at once. `POST
.../uploads/{id}/complete` joins the parts once the store holds each one and moves the upload to `extracting` (audit
row `kg.upload`). It answers 409 naming the missing count otherwise. Run again after an interruption, the command
resumes the same upload (same project, sender, SHA-256 and source): the hub says which parts the store holds and only
the others are sent. `evo-agents hub kg uploads --project demo [--json]` lists the uploads the caller's grant sees
(`GET .../uploads`): state (`uploading`, `extracting`, `extracted`, `failed`), size, files read, files skipped by reason,
and the build that followed. An upload still `uploading` and untouched for 24 hours is marked `failed` by the hourly
`hub.cleanup_uploads`, which also aborts its multipart upload and drops its parts (`evo_agents/hub/kg/build/upload_prune.py`).

```sh
evo-agents hub kg upload ./lumen-handbook.zip --project demo --label internal
evo-agents hub kg uploads --project demo
```

**Uploading from the web.** The project's knowledge graph has an Upload data tab (`/p/{project}/kg/upload`). A writer
drops or chooses one archive; the page computes its SHA-256 in the browser, slice by slice, and starts the upload with
the same `POST /v1/kg/{project}/uploads`. The label picker offers only the project's levels up to what its hub sink
clears. The page cannot PUT to the blob store, since its connect-src is `'self'`, so it sends each part to the hub's
own origin: `PUT /v1/kg/{project}/uploads/{id}/parts/{number}` with the part's bytes as the body
(`evo_agents/hub/server/kg/routes/upload_relay.py`). Only the upload's sender may send a part, while the upload is
`uploading`, and each part must have exactly its size (422 otherwise, 413 past it). The hub streams the body to a
temporary file and hands it to the store as that part of the multipart upload. The page sends three parts at once,
tries each up to three times, and shows each part's progress. It keeps a record of the upload (the file's name, size,
last change, hash, source and label, never its bytes) in the browser's local storage for a day. After a reload the
page lists the uploads left unfinished, and the same file chosen again resumes the upload: only the parts the store
lacks are sent. Under the form, each upload's report shows the files read, the files skipped and kept without text by
reason, and links to its build and to the kg_init run after it. The Next.js proxy takes a request body up to 65 MiB
(`proxyClientMaxBodySize` in `web/next.config.ts`), which fits one part. "New project from data" (`/projects/new`,
linked from Home) does the same with `new_project: true`.

**A new project from an upload.** `evo-agents hub kg upload FILE --new-project P [--label L]` creates project P with no
harness and uploads into it, in the transaction of `POST /v1/kg/{project}/uploads` with `new_project: true`
(`evo_agents/hub/server/kg/service/upload_project.py`); the web's "New project from data" uses the same route. P gets the
default ladder (`public`, `internal`, `customer`, `secret`, location `any`), `L` as its default label (`internal`
without `--label`), a hub sink `evo-hub` that clears `L`, a Claude Code sink `claude-code@anthropic` that clears only
`internal`, so an agent reads data labelled above that only after an admin raised the clearance on purpose (by
registering the project from a harness), and a minimal knowledge config with that ladder and those sinks and no source
of its own. The build that follows the upload's extraction is its first, which queues a kg_init run (`first_build`).
Creating P takes what registering a project takes: a hub admin, or a member holding an unused register right of an
invite link, which is spent. The creator becomes its admin at the top level (audit row `project.register`). A name the
hub holds already is refused with 409 and nothing changes; an interrupted upload continues with `--project P`.

```sh
evo-agents hub kg upload ./lumen-records.zip --new-project lumen-records --label customer
```

**Reading an uploaded archive.** Every minute the worker job `hub.extract_uploads` reads each upload in `extracting`,
oldest first (`evo_agents/hub/kg/build/upload_extract.py`). It fetches the archive into a temporary file under the hub's data
directory and fails the upload when its size or SHA-256 is not the one sent. It then walks the archive entry by entry
without unpacking it (`evo_agents/kg/archive.py`). Names are read as UTF-8 or, in a zip without the UTF-8 flag, as
cp437, and normalized to NFC. An entry is skipped, and counted by reason, when its path is unsafe (`unsafe_path`), it is
a link or a device (`symlink`, `link`, `device`), it is encrypted (`encrypted`), it is over 1 MiB and 100 times its
compressed size (`ratio`), it repeats a path (`duplicate`) or it cannot be read (`corrupt`). An archive inside the
archive is read too, two levels deep (`depth`). The whole read stops at 200,000 entries (`too_many_entries`) or 100 GiB
unpacked (`total_size`). Each file becomes kg/1 items of the source `upload.<name>`, the name in lowercase
(`evo_agents/kg/extract/office.py`): PDF, Word, PowerPoint, Excel and HTML files through markitdown (kinds `pdf`,
`docx`, `pptx`, `xlsx`, `html`, each Excel sheet a `table`), CSV and TSV files as `table`, JSON arrays of objects as
`json` with one `record` per object, and Markdown and text as a git source gives them, long text split into passages.
A file with no text to read is kept as an `asset` by path and size only, counted by reason: `no_text_layer` (a scanned
PDF), `too_large` (over 64 MiB), `binary`, `timeout` and `unreadable`. markitdown comes with the `ingest` extra, which
the hub image installs; without it documents are `unreadable` assets. The items are stored next to the archive, the
upload becomes `extracted` with its report and a build is queued. A new upload of the same source replaces the
snapshot: the older upload's report names the one that replaced it, its archive and items leave the blob store, and a
file the new archive lacks leaves the graph with the next build. The items carry the upload's label, kg_status names
each upload source with its label and latest upload, and a config pushed later keeps the source.
`evo-agents hub kg forget-source --project demo --source upload.<name>` (or the name the archive was sent with) deletes
its uploads, archives and items. The report lists the first paths skipped or kept as assets only to members whose
grant sees the upload's label; the log holds upload ids, counts and reasons, never a path.

**Following an upload to a ready graph.** After an upload the hub runs every phase by itself: `uploading`,
`extracting`, `building` (the build the read queued), `questions` (the starter questions), `curator` (the kg_init run
after that build) and `entities`. Entities run in the build when the project's strategy already turns them on, and
otherwise in the rebuild the Curator's decision queues, so they follow the Curator. `GET
/v1/kg/{project}/uploads/{id}/pipeline` (`evo_agents/hub/server/kg/routes/pipeline.py`, phases derived in
`evo_agents/hub/kg/runs/pipeline.py`) answers the flow's state (`running`, `ready`, `failed`, or `replaced` when a later
upload of the source was read first), the phase running or failed, each phase with its state (`pending`, `running`,
`done`, `skipped`, `failed`) and detail, the reason of a failure, and the build, kg_init run and rebuild it went through.
Any grant on the project that sees the upload's label reads it; 404 otherwise. The flow is `ready` once every phase is done
or skipped. Starter questions that fail or time out are `skipped`, since kg_init goes on without them; the entities
step fails only when it was on and gave no node while it stopped (no key, the ceiling) or its items failed. Items
deferred to a run with Claude Code skip it. `evo-agents hub kg pipeline --project demo [--upload ID] [--json]` prints
the same, for the newest upload without `--upload`, and exits 1 when a phase failed. `hub kg upload` waits by default:
it reads the flow every 15 seconds and prints `Knowledge graph build in progress: PHASE: DETAIL` each time it changes,
then `Knowledge graph ready` with the graph's link and exits 0, or `Knowledge graph build failed at PHASE: REASON` and
exits 1. `--no-wait` returns once the parts are joined, as before; with `--json` the progress goes to stderr and the
object gains `pipeline` (null with `--no-wait`). The Upload data page shows the newest upload's flow, and the New
project from data page shows the flow of the upload it just sent. Both refresh every few seconds while it runs, say
"Knowledge graph ready" with a link to the graph, or name the failed phase and its reason. Each minute
`curator.collect` sends the notice `kg_pipeline` once per upload whose flow ended ready or failed, to its sender and
the project's admins, and stamps `kg_uploads.told_at` (migration 0206, which marks the uploads made before it as told).
A replaced upload is stamped with no notice.

```sh
evo-agents hub kg upload ./lumen-handbook.zip --project demo   # waits until the graph is ready
evo-agents hub kg pipeline --project demo --json
```

**Answering a file of questions.** `evo-agents hub kg answer --project P --questions Q.jsonl [--out answers.jsonl]
[--batch N]` sends a file of at most 5,000 questions, one JSON object a line with `id` (a string or an integer, unique)
and `question`, to `POST /v1/kg/{project}/answers` (the writer role; `evo_agents/hub/server/kg/routes/answers.py`, the model
in `evo_agents/hub/kg/runs/answers.py`, tables `kg_answer_jobs` and `kg_answers` of migration 0207; a run's token only when
its owner's run reach holds `answers`, `docs/credentials.md`). The hub keeps them as a
job and asks them in batches of N (50 by default, at most 200): each batch is a review run without a repo on the
project's KG pool, under the charter's review cost cap, whose Claude Code agent reads the graph with kg_search,
kg_context, kg_node and kg_more within the clearance of the agents' sink and sends its answers back with
`hub kg answer --job J --reply FILE`. One batch runs at a time, as one review run of a project is active at a time;
`curator.collect` queues the next one each minute. A question the run ended without answering keeps an error. The CLI
prints the job's page and a line each time its counts change, then writes `--out` in the file's order, each line
`id`, `question`, `answer`, `evidence`, `model`, `input_tokens` and `output_tokens` (the run's usage split evenly over
its questions, cache tokens counted as input), and `error` for a question with no answer; it exits 1 when the job
failed (no pool took its next batch for 24 hours). Sending the same file again asks only the questions no agent
answered. `--no-wait` returns once the hub kept the file, `--job J` follows job J and writes its answers, and `--status`
lists the project's jobs with their questions, answered, errors and state. `--job J --stop` (a writer,
`POST /v1/kg/{project}/answers/{job_id}/stop`) stops a running job: its queued run is cancelled and a held one is asked
to stop, its questions without an answer get an error, and the job ends failed; the same file sent again asks them
again. The page `/p/{project}/kg/answers/{id}`
shows the job while it runs and downloads answers.jsonl. Nothing is scored: the questions never join the project's
eval set, and answer runs stay out of the Curator's prompt and figures.

```sh
evo-agents hub kg answer --project demo --questions questions.jsonl --out answers.jsonl
evo-agents hub kg answer --project demo --status
```

**The worker on duty keeps the graph fresh.** The worker a project's charter names for its night shift syncs the
project's git sources whose `ref` is `origin/<branch>`, fetching first, and pushes their runs with its own token, so the
graph follows the default branch while every laptop is off (`docs/workers.md`, Keeping the graph fresh). No model is
involved. The heartbeat answer names those projects (`kg_sync`) to a daemon that says the feature `kg_sync`: the
projects the worker serves whose night shift names it and whose feature `kg` is on, each with when the hub last took a
run of its graph. The worker pushes through `/v1/worker/kg/{project}/...`, the same steps as a member's push: `POST
.../runs`, `.../blobs/uploads` (kind `kg-blob` and `kg-log` alone), `.../blobs/commit`, `.../runs/{run_id}/commit` and
`.../blobs/check`. Before it reads a source it merges the runs other machines pushed of it, which `GET
.../runs?source=` lists and `GET .../runs/{run_id}/log` hands out (the log's source, SHA-256 and size, and a presigned
GET of it). The deletions its run derives then cover every file the hub holds, and its records take the epoch of the
hub's newest runs of the source, so a laptop and the worker pushing one source in turn leave the graph with the files
of the newest commit, once the worker has looked after the laptop's push. Only a worker that serves the project and
that its night shift names gets through (403 otherwise, and a machine token the guard's 403). The worker acts as its
owner, whose writer role the push needs, as for any member. It never sends the knowledge config, so its runs go into
the config a member pushed, and a project with none answers 422. The hub builds the graph from its runs as from any push;
`kg_ingests.pushed_by` names the owner, and the `kg.ingest` audit row names the worker's token. `GET /v1/workers/{id}`
shows what the worker last said of each project (`kg_sync`, schema 0053): the time of its look, what stopped it, and
for each git source its status (`ok`, `failed` or `skipped`), the commit it holds and the error of a sync that
failed. The night's figures of the project repeat it (The Curator's review).

**The graph's health.** Each build that succeeds keeps what it covers in `kg_builds.coverage` (schema 0055,
`evo_agents/hub/kg/eval/coverage.py`): per source its items and mentions and how many resolved, stayed ambiguous or
dangled, with their shares; the commit each git source read (the field `kg_status` shows); the Python functions and
methods outside tests that no `calls` edge reaches (`evo_agents/kg/health.py`); and whether nothing had changed. It
also keeps, in `kg_source_files`, the files each git source holds in that build, each path with its blob SHA, one row a
source that the next build replaces. Each pass of `curator.collect` measures the graph of every project with a night
shift and a knowledge config whose last measure is 6 hours old (an hour after one that failed), without any model, and
keeps the measure in `kg_health` (`evo_agents/hub/server/kg/routes/health.py`). For each git source a measure holds the commit
read, then what GitHub says now through the workers' App, with `contents: read` alone: the default branch and its head,
how many commits of it the graph lacks (`behind`) and how many hours the oldest of them has waited (`lag_hours`), and
the files of the branch's tree against those the build holds, as the source reads the tree (its `exclude` and `allow`
over the default exclusions, and with `assets: false` only what it selects): `missing`, `stale` (another blob SHA) and
`deleted`, counted with a few paths each and the `code:` evidence a finding can cite, and those paths whole in `off`
(2,000 at most, `cut` when there were more), which the tier rules read and the night's figures leave out. A source no
build holds, a repo
off GitHub, a hub without the App, an App not installed on the repo, a commit GitHub does not know or a tree it cuts
gives the reason (`why`) and keeps what was read. Once for the project, a measure scores retrieval on the latest
build's graph (`evo_agents/hub/kg/eval/health.py`), the way `evo-agents kg eval` scores it, with the plan-step
questions `kg eval-questions` makes, built from the plans the charter's owner may read and the graph's own commits
(there is no checkout on the hub, so a commit's files are its `changes` edges): at most 300 questions, a sample fixed by
the hash of their ids, asked of `kg_search` as the owner reads the graph through the hub sink; Recall@1 and @5, MRR,
the empty share, answers per 1,000 tokens and the time of a call. The same questions of the same graph keep the score
they had. The night's figures (`kg_health`) take the latest measure, the coverage of the latest build, the builds of
the span with those that changed nothing (the content hash of the build before them), and what the facets of the span's sessions and runs
say agents got from the graph: kg lookups that came back empty, the first search after an empty one (a fall back to
grep), and the files edited after a lookup that it named in its top 5 (an edit under `.claude`, `.codex` or a temp
directory counts when it resolves to a file the lookup named or lies under the session's working directory; memory notes and
`.evo-run` files are left out). The lens `kg_health` of the Curator reads them,
and its metrics in the ledger are the commits behind, the files missing, stale or deleted, the empty lookups, the fall
backs and the edited files outside the top 5; the first two are the state of the graph and compare as they are, not per
session or run. `GET /v1/projects/{p}/curator/kg-health` lists the measures and the builds with their coverage, newest
first, for a reader whose grant reaches the project's default label through the sink, and `evo-agents hub kg health
--project demo` prints the latest measure. Going back to 0054 deletes the findings and proposals of lens `kg_health`
and drops the two tables and the column.

```sh
evo-agents hub kg health --project demo            # each git source: commit read, behind, lag, files off; the score
evo-agents hub kg health --project demo --json     # the measures and the builds, newest first
```

**How the worker builds.** A build of project P (job `hub.kg_build`, lock `kg:P`,
`evo_agents/hub/kg/build/build.py`) runs in the worker's cache, `<data dir>/kg`. `harness/P/` holds a harness.yaml
and P's knowledge.yaml and ontology.yaml (`kg_configs`), so the build loads P like any project, and
`evo_agents.kg.build.verify_rows` on that harness with `EVO_KG_HOME=<data dir>/kg/home` checks a build's content hash
by hand. `home/P/` holds P's corpus and its memo. The build first writes the items and cursors of the core plugins the
project enables, only when they changed, then fetches each run of `kg_ingests` the corpus lacks, checks its log
against its SHA-256 and merges it. The merge does not depend on order, so the runs of several machines in any order
give one state, and a git source's cursor is that of its newest run. It fetches the blobs the live items need and
builds the graph's rows in memory, its clustering started from the clusters the hub keeps. A build whose corpus state
and inputs (the knowledge config, the code, the cursors) are those the kept graph was built from builds nothing and
takes the kept rows (`skipped`). Two passes then change the rows and the content hash, in this order
(`evo_agents/hub/kg/build/passes.py`): the asked index, from the project's newest search labels (`kg_query_labels`)
and the holdout questions of its latest eval set, then the vectors. A build that succeeded starts a kg_init run and
an entity map run in the transaction that keeps the graph, and once that commits, version 1 of the question set of a
project that has none; none of these fails the build. A failure marks the build failed with a message that names no
content. The cache can be deleted at any time: the next build fetches everything again and gets the same content hash.

**Where the graph is kept.** A build uploads no graph file. It writes the graph's rows into the hub's tables (schema
0248, `evo_agents/hub/kg/store/rows.py`): `kg_nodes`, `kg_edges`, `kg_text_rows`, `kg_embeddings`, `kg_provenance`,
`kg_asked`, `kg_review_rows` and the corpus items in `kg_corpus_items`, each row keyed by project and branch (the main
branch for now), changing only the rows that differ from the graph before. In the same transaction it points
`kg_graph_heads` at the build, with its content hash, and notifies the channel `kg_graph`. A build whose content hash
equals that of the build before it changes no row and says so (`skipped` in its coverage); the night's figures count it
as unchanged. The content hash covers the store's schema and what its full-text index holds, so the first build after
an upgrade that changes either writes the rows again. The tables start empty at 0248: the worker's recovery pass
(`hub.recover_kg_builds`, every five minutes) queues one build of each project whose newest build succeeded before
0248, with a graph file and no head, so every project that had a graph serves it again once that build ends.

The api reads each project's graph from the file of its head (**The file of each graph head** below) and holds no
copy of it in Python objects: a `kg_graph` notification makes it open the file of the new head, and a reader keeps
the file it was given until it is done. Each reader sees the graph through its own clearance and audience. What
follows about the pool, the heartbeat pool and the event loop holds for every request the api serves.

What holds the pool is in the api's log. The pool times each connection it gives out (`evo_agents.hub.db.TimedPool`):
one held a second or more is logged as `pool connection held long` with its `holder`, the method and path of the
request that took it (and the name of the task, when a named task such as `kg-snapshot-<project>` took it), its
`call_site`, the file, line and function of the hub's code that began the transaction, and `held_ms`; a
request that timed out waiting is logged as `pool timeout` with its own holder, `waited_ms` and `out`, the connections
out at that moment, longest held first, each with its holder and `held_ms`. A turn of the event loop that took a
second or more is logged as `event loop stalled` with `stalled_ms`: a burst of timeouts with no long hold in `out`
but stalls beside it is the loop starved, not the pool too small.

The workers' heartbeats and claims do not take their connections from that pool: the api opens a second one for them
alone (`db.HEARTBEAT_PATHS`, `EVO_HUB_HEARTBEAT_POOL_SIZE`, default 3), and the check of a worker's token on those
two paths reads through it too (`db.engine_for`). Each heartbeat or claim holds a connection for a few queries, and
a claim waiting for a run holds none. With one pool, bursts of `PoolTimeout` on both paths still came with the
graph loads after the loads gave their connections back: the requests caught in their transactions while the loop
was slow held the main pool, and a worker that cannot heartbeat loses its runs' leases. Now whatever holds the main
pool, a worker still gets a connection within `EVO_HUB_POOL_TIMEOUT`
(`tests/hub/test_heartbeat_pool.py`). The heartbeat pool is made as the main one is, its check, timeout and
keepalives the same, so it reconnects after Postgres restarts too. `/v1/health` checks both: `heartbeat_db` is the
`db` check on the heartbeat pool and fails the status as `db` does, except that a pool whose statistics show every connection held
(none free, the largest size reached) is `busy`; a heartbeat pool that cannot connect, or any error not told from that, is `unavailable`
with a 503. `busy` leaves the status `ok` (the heartbeats saturating their own
pool must not take the health route, which load balancers and deploy probes read, down; the `db` check still fails the
status when Postgres is gone), and `pools` gives, for `api` and `heartbeat`, the
largest size, the connections held, those free and the requests waiting for one. 

The pool reconnects by itself after Postgres restarts. When Postgres goes away without closing its connections (its
container killed on a stalled host, so no reset reaches the api), the pooled connections stay open with nobody
answering: the check before a connection is handed out gives up after 5 seconds (`db.CHECK_TIMEOUT`) and the pool
drops it and connects again, and libpq's TCP keepalives and user timeout (`db.CONNECT_KWARGS`, the LISTEN connection
too) fail a connection whose peer stopped answering in about 25 seconds. Meanwhile `/v1/health` answers 503.

A build is `graph_kept` in the api (`GET /v1/kg/{p}/builds`) when it succeeded and is
the build at the head or one before it: the graph it wrote is the one the tables hold or an older one they replaced.

**The file of each graph head.** A build that writes main, and the merge of a draft branch, queue the job
`hub.kg_pack` of the project on the queue `kg` (`evo_agents.hub.kg.store.files`). worker-kg reads the head and every
row of the graph in one `REPEATABLE READ` transaction and writes them through evo-kgcore to one immutable file,
`<EVO_HUB_KG_FILES_DIR>/<project id>/<content hash>.v<FORMAT_VERSION>.kgcore` (the hash's `:` written `-`), through a
temporary file renamed into place, unless a file of that name and of the installed `FORMAT_VERSION` is there already
(`evo_agents.kg.buildfile`). The file holds the nodes and edges, numbered as the snapshot numbers them, their policy
keys, the four text tables, the walk, the vectors, the asked rows, clusters, review items and counts; not the
provenance, the summary or the head's build id, which change without the content hash. Once the head's file is older
than `PRUNE_GRACE_SECONDS` (15 minutes), the job deletes the project's other files older than that too. The compose
file mounts the volume `kg-files` at `/kg-files` on the api, the worker and worker-kg. A missing file, or one of another
`FORMAT_VERSION`, is written again from Postgres on the hub's host:

```sh
evo-agents hub kg pack --project demo          # the head's file, unless it is there; --again writes it anyway
evo-agents hub kg pack --project demo --branch kiwi-draft   # a draft branch's file: main with its operations applied
```

A draft branch's file sits in `<project id>/branches/`, named by the branch's content hash (main's hash and its
operations), and is read as main's file is.

`evo_agents.kg.buildfile.view.BuildFile` maps a file, and its `view(reader, ceiling, tuning)` reads it as one reader with
the surface of a snapshot view that kg_search, the walk and the hub's runs read: the four text tables, the vectors (f16,
scored in chunks without a copy of the matrix; the query's vector is computed in the api), the walk, the asked rows and
the clusters. kg_search on a file gives the ids, in the same order, that the snapshot of the same rows gives;
`tests/kg/test_build_file_golden.py` compares it with answers recorded from the snapshot (`EVO_KG_RECORD_GOLDEN=1`
records them again). The graph tools (kg_context, kg_impact, kg_path, kg_node, kg_more), the pages entity-graph and
graphs, grep-links and reads on a draft branch are compared the same way, for the same readers, in `graph_tools`,
`readers` and `branch_reads` beside it. The provenance is not in the file: `GraphFiles.opened` reads the head's units
from Postgres once, and the wheres and derivations of one element by its id from `kg_provenance` when a tool asks
(`StoredProvenance`, from a thread off the event loop). The worker's night measures (health, optimize, the kg_init and
entity map passes) read the head through its file, and write a missing one first.

**How the api serves the files.** Every kg read of the api goes through one `FileCoordinator`
(`evo_agents/hub/kg/serve/coordinator.py`, `app.state.kg_heads`). On a project's first read it reads the head
(`kg_graph_heads`: content hash, build id, summary) and the head's units, and maps the file of that content hash; on
each `kg_graph` notice for main of a project it holds, and after its listener reconnects, it reads the head again and
swaps in the new file at once. A reader keeps the view it was given, and the old file is unmapped once no read holds
it (`lingering` in `kg file opened` and in kg_status). A head whose content hash did not change, a build that changed
nothing, keeps the mapped file and takes the new build id, summary and units. The api never writes a file in its own
process. When the new head's file is not there yet and worker-kg has the job `hub.kg_pack` of the project queued or
running, the api keeps serving the file it holds and looks for the new one every second (`FILE_POLL_SECONDS`) for at
most `PACK_WAIT_SECONDS` (5 minutes); with no such job, past that wait, on a project's first read, or for a draft
branch, it runs `evo-agents hub kg pack --project P [--branch B]` as a process of its own (`PackProcess`, one at a
time, not again for `PACK_RETRY_SECONDS` after one fails) and maps the file it wrote. A file of another
`FORMAT_VERSION` has another name, so it counts as missing. kg_status gives the file a project is read from under
`file`: its build, content hash, size and the time it was opened, the file's pages in memory (`mapped_mb`, from
`/proc/self/smaps`), the heap this project's graph holds (`heap_mb`: its units, the parsed head, counts and asked
rows, and the per-reader masks, sights and caches built on the file), their sum (`graph_mb`, what the project's graph
takes in the api), the whole process's anonymous memory (`anon_mb`) and resident memory, and the last opens with how
each was made (`opened`, `same file`, `packed`), how long it took and how long after its build ended.

After a start, the api opens the files before it takes traffic (`FileCoordinator.warm`): those of the projects searched
in the last 7 days (`kg_query_labels`), at most `HELD_PROJECTS` (16), most searched first, past which it maps others on
their first read and lets the least recently read go. It opens nothing more past `EVO_HUB_KG_WARM_BYTES` of resident
memory when set, and a file that does not open is logged. Opening a file reads the head and its units and maps the
file; one missing is written first. `GET /v1/health/ready` answers 503 until the warm ends, or for at most `WARM_DEADLINE` (240 s), past which the
api is ready all the same and logs `ready before the kg warm finished` with the projects not held yet; those go on
opening. A tool call for a project whose file is still opening waits up to `FIRST_WAIT` (20 s), then answers 503 with
`Retry-After`. The compose file caps the api's memory with `EVO_HUB_API_MEMORY`, default `8g`: beside the pages of
the files, which the kernel takes back under the limit, the api holds no copy of a graph, and the rest is room for the
`hub kg pack` process, which reads every row of a graph as a build does.

**The kg process.** The api's event loop and a kg_* read in one of its threads share one GIL, so a busy loop slows
every read. The api therefore starts a process of its own (`KgProcess` of `evo_agents/hub/kg/serve/process.py`,
`evo_agents/hub/kg/serve/answering.py` inside it) on a socket pair, and maps in it each file the coordinator holds:
the coordinator still decides which file is a project's head, packs a missing one and opens draft branches, and before
it swaps a project to a new head it waits for the process to map that file too. A tool call goes there with the
reader's grant, ceiling, audience, sink and tuning; the process answers it as the api would and asks the api for the
provenance of an element (`kg_node`, `kg_impact`), which only the api reads from the database. kg_status and kg_more
stay in the api, which keeps the file report and the handles. While the process starts, maps a file, or after it ends
or fails a read, the api answers in its own threads as before and starts it again, waiting longer after each failed
start (1 s, then up to 60 s). A call answered there has the phase `ipc` in its timing. kg_status reports the process
under `file.process`: its pid, the calls it answered and those left to the api, how often it started, its anonymous
and resident memory, and the project's file pages and heap in it (`mapped_mb`, `heap_mb`, `graph_mb`).
`EVO_HUB_KG_PROCESS=false` answers every read in the api.

**Graph files of older builds.** Builds before 0248 uploaded the graph's SQLite file to the bucket as a blob of kind
`kg-graph` (`artifact_sha256`, `artifact_size`, and `artifact_reused_from` when a build of unchanged content pointed at
an earlier build's file). Those columns stay, null for every new build, and so do the files until the retention deletes
them. Every hour the worker deletes the files of graphs older than each project's `EVO_HUB_KG_KEEP_ARTIFACTS` newest (3
by default; a file several builds share counts once, and the newest always stays). A pruned build keeps its row, its
content hash and its counts, gets `artifact_pruned_at`, and loses `artifact_sha256`, so no row names an object that is
gone. The retention never deletes run logs, source blobs or skill bundles. A hub admin can run it by hand:

```sh
evo-agents hub kg prune --dry-run              # what would go, for every project; changes nothing
evo-agents hub kg prune --project demo --keep 5
evo-agents hub kg prune --project demo --graph-files --dry-run   # every graph file of it, the newest too
```

`--graph-files` (`graph_files` of `POST /v1/admin/kg/prune`) deletes every graph file of a project whose main graph the
hub's tables hold, the newest included: the tools read the tables, so those files are history alone. The worker's
hourly run never passes it.

**Secrets in old copies.** The git connector redacts secrets before a file enters a corpus (see the README), but
runs pushed before it did keep them on the hub, in their source blobs and in the graphs built from them. A hub admin
finds them with `evo-agents hub kg scrub` (every project, or `--project demo`). It reads the graph the hub's tables
hold for the project's main branch, which the `kg_*` tools read (node names and properties, edge properties and the
full-text rows), and counts the rows holding a secret by kind; that graph is in use and a purge never deletes it. It
also reads each graph file older builds uploaded and each source blob a project holds in the bucket, page by page (`POST /v1/admin/kg/scrub`, at most 1000
objects and 256 MiB a page), with the connector's patterns, and lists those holding a secret by hash, kind, size and the kinds of secret,
never a value. A source blob is read as the file the items of
the project's run logs say it is (their `props.path`), as the git connector reads it: in code a bare
value after `=` is an expression, in a config file or a document a literal. A blob no item names with a path is read
as a document. The first page that meets a source blob that may hold a secret reads every run log of the project for
those paths, so it takes longer; the api keeps them, and reads only the logs of new runs after that. Run logs hold
references only and are not themselves scanned. Each object found has a state. `live` is a source blob that a run still in use refers to: a run waiting for its commit, the newest full
run of its source (a complete listing and an ok end), or a run after that. Anything else is `old`, every graph file among them, since the tools no longer read one. Counting changes
nothing. Liveness comes from the runs, not from the merged state only the worker computes: when the merge kept an
older record than the newest full run holds, a blob in use counts as old, and deleting it makes the next build fail
naming the blob, which a newer run of that source mends. A run log the bucket does not hold as recorded stops the page
and the purge with 503, since no blob can be called old without it.

`--purge` says what it is about to delete and asks first (`--yes` when no terminal can answer), then has the hub
delete the old objects (`POST /v1/admin/kg/scrub/purge`, at most 1000 hashes a request). The hub reads each one again
and keeps those that hold no secret any more, are in use, or are not the project's, saying why. For the rest, in one
transaction holding the blob lock, it drops the project's `blobs` rows, marks the builds of a deleted graph pruned as
the retention does, records the objects no other project holds for deletion, and writes one `kg.scrub` audit row
counting what went. Then it deletes the objects. Delete in this order, so
the graph in the tables and the live blobs are the redacted ones and nothing the project uses holds a secret:

```sh
evo-agents kg sync --build --push              # on each machine: runs with the secrets redacted
evo-agents hub kg build --project demo --wait  # the graph in the tables, from the redacted runs
evo-agents hub kg scrub                        # count, change nothing
evo-agents hub kg scrub --purge                # delete the old copies, after a yes
```

Which blob is live is a guess from the newest full run of each source. When the merge kept an older record (a removal
the deletion guard held back, or an older checkout pushed after a newer one), a blob in use may count as old. Deleting
it makes the project's next build fail, naming the blob, and pushing a new run of that source mends it. The worker's
cache under `<data dir>/kg/home` holds the corpus a build reads, old blobs included: delete the cache, and the next
build fetches what it needs again.

## Plugins

A plugin is a versioned bundle, a tar.gz with its manifest `evo-plugin.json` at the top, checked against
`evo_agents/harness/schemas/plugin.schema.json` (seam plugin-v1): the plugin's id, version, publisher, tier, the
evo-agents versions it runs on (`engines`), the plugin API it is written for (`plugin_api`), the JSON Schema of its
config, the permissions it asks for and what it contributes to each extension point. `evo_agents.plugins` reads,
packs, checks and places a plugin for the hub and the worker alike. An isolated plugin, the default tier, is installed
on a hub from its store; a core plugin runs Python in the hub's and the worker's processes and is a Python package
installed into the image, which declares itself in the entry point group `evo_agents.plugins`. The registries of
runtime adapters and of kg connectors read the core plugins' contributions beside their own groups
`evo_agents.worker.adapters` and `evo_agents.kg.connectors`, which keep working and win over them. What a plugin adds
to the hub (channels of notifications, routes under `/v1/x/<plugin>/`, MCP tools named `<plugin>__<tool>` on `/mcp`,
periodic jobs, events delivered at least once, pages in the project's part of the web, and the tables of a core plugin)
works only in a project that enabled it, and each point has a version of its own: `docs/plugins.md`, sections Extension
points and Pages.

A publisher signs each bundle, and the operator lists the publishers the hub trusts in `EVO_HUB_PLUGIN_PUBLISHERS`
(section Deploying). A publisher signs keyless with Sigstore from the CI workflow of its plugin repository
(`sigstore sign` in GitHub Actions writes `BUNDLE.sigstore.json`); the hub accepts the signature when its
certificate's issuer is GitHub Actions and its identity a run of the workflow the operator named, the repository's
name compared ignoring case and the workflow's path exactly. A hub that cannot reach Sigstore trusts Ed25519 keys of
the publisher instead (`evo_agents.plugins.signing.sign_ed25519` makes the signature). Only a publisher listed in
`EVO_HUB_PLUGIN_CORE_PUBLISHERS` may publish a core plugin.

The store keeps every version a hub admin published, never changed: the bundle in the blob store, held by the hub
itself (kind `plugin-bundle`, outside any project), its SHA-256, size, manifest, publisher, signature and who signed it
(tables `plugins` and `plugin_versions`, migration 0034). A plugin belongs to the publisher of its first version. Only
a hub admin uses the store, through `/v1/plugins`, the web (Administration, Plugins, which also lists the publishers
the operator trusts, from `GET /v1/plugin-publishers`) or the command line:

```sh
evo-agents hub plugin publish sandbox-1.2.0.tar.gz   # with sandbox-1.2.0.tar.gz.sigstore.json or .sig.json beside it
evo-agents hub plugin publish sandbox-1.2.0.tar.gz --signature release.sig.json
evo-agents hub plugin list                           # state, installed and latest version, the upgrade waiting
evo-agents hub plugin show sandbox                   # every version, who signed it and what it asks for
evo-agents hub plugin install sandbox                # the newest version that runs on this hub, or --version 1.2.0
evo-agents hub plugin upgrade sandbox                # the newest above the installed one, or --version
evo-agents hub plugin remove sandbox                 # every version stays in the store
evo-agents hub plugin limit sandbox --project atlas  # shown to atlas alone; --all shows it to every project again
```

A plugin of the store shows to every project until a hub admin limits it to a list of projects (`PUT
/v1/plugins/{name}/projects`, Administration, Plugins, or `hub plugin limit`). A project left out does not see it in
its catalog (`GET /v1/projects/{project}/plugins`, Discover with `GET /v1/market?project=`), its menu or the API, and
its runs do not call it; what the project enabled and configured stays, and comes back once the plugin is shown to it
again. A plugin a project enabled whose config leaves a field of the manifest's `config.required` unset by the hub's
and the project's layers names it in `missing_config`: the menu lists none of its pages, and Project settings shows it
under Needs configuration with a link to its config form.

Publishing reads the committed bundle back from the blob store and checks it whole before it records anything, and
installing or upgrading checks the stored bytes again against the publishers and the release the hub has then. A
refusal is a 422 whose message names its reason in parentheses and what to do: `malformed` (not a bundle, a manifest
that does not read, a signature that is not one), `unsigned`, `altered` (the bytes are not the ones signed, or not the
ones the store recorded), `untrusted` (a publisher the operator does not list, a workflow or key it did not name, a
core plugin of a publisher that is not core), `invalid` (the signature does not verify) and `incompatible` (outside
the plugin's `engines` or `plugin_api`). A signature the hub cannot check now, Sigstore's trust root out of reach, is a
503 and records nothing. Each write is audited as `plugin.publish`, `plugin.install`, `plugin.upgrade` or
`plugin.remove`, naming `plugin:<name>@<version>`.

Besides publishing a bundle by hand, a hub admin installs a free isolated plugin from a **market**, a GitHub
repository whose `market.json` lists plugins with their publisher, signer, tier and price (plugin-market-v1), or
straight from a plugin repository's GitHub release. The hub downloads the release's bundle and signature, checks the
identity that signed it against the publisher, asks before it trusts a new signer, and then publishes and installs it
through the store as above. A signer a hub admin trusted so is kept in the database (table `plugin_publishers`) beside
`EVO_HUB_PLUGIN_PUBLISHERS`, shown and removed from Administration, Market, unless the operator sets
`EVO_HUB_PLUGIN_PUBLISHERS_LOCKED=true`, which the api enforces. `EVO_HUB_MARKET_DEFAULT_SOURCE` names the operator's
market, `maycuatroi1/evo-agents-market` unless set, and `none` for none. Every member browses the markets under Market,
and a project's admin asks the hub admins for a plugin there. How markets, trust, installing and requests work is in
`docs/market.md`:

```sh
evo-agents hub market source add northwind/market    # a hub admin: a market the hub reads every six hours
evo-agents hub market list --search notes            # any member: what the markets list, and each one's status
evo-agents hub market install lumen-notes --trust    # a hub admin: the latest release, trusting its signer
evo-agents hub market request lumen-notes --project atlas   # a project's admin: ask the hub admins
evo-agents hub plugin install --github lumen-labs/lumen-notes@v1.2.0 --trust
evo-agents hub plugin publisher list                 # the signers hub admins trusted, beside the operator's
```

As the api starts, it turns off every installed plugin whose version no longer runs on its release, the hub having
been upgraded past the plugin's `engines`: the plugin shows `disabled` with the reason, the audit trail
`plugin.disable`, and every hub admin who has signed in gets the notice `plugin_disabled`. The hub serves on, and a
failure of that check is logged without stopping the start. Upgrading the plugin to a version that runs, or installing
one again, turns it back on. A core plugin of the hub's image is not checked so: the image loads it only on a release
it runs on, and records it in the store as the api starts (`docs/plugins.md`, section Core plugins).

### Isolated backends and the plugin host

An isolated plugin carries a backend: a program the hub runs outside the api and the worker, over the `plugin/1`
protocol, in the **plugin host**, `evo-agents hub plugin-host`. The host is a service of its own, built from the same
image (the `plugins` service of the compose file), that holds none of the hub's variables: not `EVO_HUB_DSN`, not
`EVO_HUB_SECRETS_KEY`, not the blob store keys. It is given the hub's URL, the shared secret
`EVO_HUB_PLUGIN_HOST_TOKEN` and a data directory, pulls the installed isolated plugins from the api's routes under
`/internal/plugin-host/` (outside `/v1`, so the reverse proxy never forwards them), and runs each backend in a process
of its own built from nothing, under a user of its own: the service runs as root with only SETUID, SETGID, CHOWN and
KILL, its volume at `/plugins`, and a host that is not root starts no backend. The api reaches the host at
`EVO_HUB_PLUGIN_HOST_URL` with the same shared secret, which must be at least 32 random characters and never a value
an example showed; without both variables the api runs no backend and the service idles. The hub mints a backend's
token at each start and revokes a plugin's tokens when it is removed or turned off. A backend that crashes or hangs
makes the call fail within its timeout, and the host restarts it with a backoff; a hub admin reads each backend's
state at `GET /v1/plugins/{name}/backend`. The compose file caps the service with `EVO_HUB_PLUGINS_CPUS`,
`EVO_HUB_PLUGINS_MEMORY` and `EVO_HUB_PLUGINS_PIDS`. The protocol, the sandbox, the requirements a backend may name
(hashed wheels in its bundle) and how an author checks a plugin with `evo-agents plugin test` are in
`docs/plugins.md`.

### Plugins in a project

An installed plugin does nothing in a project until an admin of the project enables it there (table `project_plugins`,
migration 0035). A core plugin of the hub's image with nothing per project, Telegram, runs hub-wide instead: the store
lists it, and a project's plugins do not (`docs/plugins.md`, section Core plugins).
`GET /v1/projects/{project}/plugins/{name}` shows what the installed version asks for, each permission with what it
lets the plugin do in the project; enabling grants exactly that list, which the request names
back, and any other list is a 422. Once an upgrade asks for more, the plugin lists it under `pending`, and enabling it
again grants the new list. What a plugin may do in a project is what was granted there that its installed version
still asks for, and only while it is installed and turned on; `granted` says that grant, so an upgrade that asks for
less narrows it at once. Disabling deletes the grant; the versions of its config stay. A call the web's bridge makes
for a plugin's page carries `X-Evo-Plugin: <plugin>`, and the hub refuses it with 403 unless the plugin may make it
now (docs/plugins.md, Pages). Readers and writers of the project read all of this; only its admins change it. The web does the same on the
project's Plugins page: Enable opens the consent, which lists every permission in words and the pages the plugin adds,
and grants exactly that list; a plugin's page there holds the form of the project's layer of its config.

```sh
evo-agents hub plugin list --project evo-agents                  # each installed plugin, enabled or not, what it asks for
evo-agents hub plugin enable sandbox --project evo-agents        # prints what it asks for, then asks; --yes grants it
evo-agents hub plugin disable sandbox --project evo-agents
```

A plugin enabled in a project also registers its runtimes there, `<plugin>/<name>` (`docs/plugins.md`, Runtimes):
the runs of the project may ask for them, and a dispatch of a runtime the project does not register is a 422. Schema
0039 lets `runs.runtime` and `runs.requested_runtime` hold such a name and adds `workers.plugins`, the plugins whose
runtimes a worker takes; going back to 0038 deletes the runs of plugins' runtimes and drops the column.

It registers its environments there too, `<plugin>/<name>` (`docs/plugins.md`, Environments), which the environment
axis of the project's agent profiles names. Schema 0040 adds the axis to every profile, with mode `all`, and
`runs.environment`, the environment of a plugin a run's claim picked (NULL for the host); going back to 0039 drops the
column and takes the axis out of every profile, whose runs then run on the host.

Its agent types are listed there too (`docs/plugins.md`, Agent types): an admin of the project enables one with `PUT
/v1/projects/{project}/agent-types/{plugin}/{name}` (or `evo-agents hub plugin agent-type enable PLUGIN NAME --project
P --run-as LOGIN --daily-usd USD`), which creates its agent profile the first time and names the member its runs go
under (`run_as`) and the cap of their cost in 24 hours. The profile's name, description and instructions follow the
installed manifest until an admin edits them by hand (`agent-type sync` writes them on demand). `DELETE` on the same path (`agent-type disable`) turns it off. The plugin, granted `runs:dispatch`, hands it tasks with its token
(`/v1/plugin-api/`): each a run of kind `task` on the branch `task/<run>` of the project's repos. The hub refuses a
task once the type's runs cost its cap, opens a draft pull request of each pushed branch and never merges it, and tells
the plugin the end with the event `task.result`. Schema 0042 adds the table `project_agent_types`, the kind `task` of
runs with `runs.agent_type_id` and `runs.pulls`, and the delivery kind `task.result`. Going back to 0041 deletes the
task runs and their deliveries, and drops the columns and the table. Schema 0224 lets a project grant a plugin
`tasks:write` and `docs:write`, with which its backend keeps tasks and documents of the project through the same API
(`docs/plugins.md`, section Tasks and documents of a plugin); going back to 0223 takes both out of every grant.

The cap of an agent type's runs has a floor, `min_run_usd` (default $1.00, never above `daily_usd`; an admin sets it with
`--min-run-usd` of `hub plugin agent-type enable`). The hub hands a task or question run to a type only when at least the
floor is left of `daily_usd` after the runs that ended and the share each unfinished run holds back (its cap when it is
smaller than the floor, else the floor, never less than it has spent); the run's cost cap is what is left. Otherwise the
route answers 429 with the amounts spent, held, the floor and the cap (`docs/plugins.md`, Agent types).

The core plugin builder (`docs/plugins.md`, Builder) keeps what its agent proposes until an admin decides it. Schema
0043 adds the table `builder_proposals` (each proposal's kind, target, change, summary, the setting's version it was
proposed at, the run, chat and thread it came from, and once decided its state, `applied_version`, `error` or
`rollback_version`) and the notice kind `builder_proposal`. Going back to 0042 deletes those notices and drops the
table.

The core plugins srs and tasks keep a project's BA documents and its tasks (`docs/srs-plugin.md`,
`docs/tasks-plugin.md`). Schema 0046 adds the nine tables `srs_*` and schema 0047 the six tables `tasks_*`, and going
back to 0045 drops them. Their commands are clients of their routes under `/v1/x/srs/` and `/v1/x/tasks/`:

```sh
evo-agents hub plugin enable srs --project evo-agents
evo-agents hub srs import order-srs.md --project evo-agents --dry-run   # the preview: items, codes, problems
evo-agents hub srs import order-srs.md --project evo-agents --slug orders
evo-agents hub srs list --project evo-agents
evo-agents hub srs show orders --project evo-agents --item "UC ORD-1"
evo-agents hub srs submit orders 1 --project evo-agents
evo-agents hub srs submit orders --item "UC ORD-1" --project evo-agents # one use case alone, the latest version's revision
evo-agents hub srs queue --project evo-agents                           # what waits for review, use case by use case
evo-agents hub srs comments list orders --project evo-agents --item "UC ORD-1" # threads, on passages too
evo-agents hub srs comments add orders "Why? @ba" --project evo-agents --item "BR ORD1-1" --quote "at most 50 lines"
evo-agents hub srs approve orders 1 --project evo-agents                # by another writer, or the author with self_approval
evo-agents hub srs export orders --project evo-agents --output orders.md
evo-agents hub srs withdraw orders 2 --project evo-agents --comment "Not ready" # its author or an admin
evo-agents hub srs retire orders "UC ORD-1" --project evo-agents --dry-run # an admin; the items it would drop
evo-agents hub srs retire orders "UC ORD-1" --project evo-agents        # the next version, a draft
evo-agents hub srs archive orders --project evo-agents                  # an admin; out of list, search and the graph
evo-agents hub srs list --project evo-agents --all                      # archived documents too
evo-agents hub srs unarchive orders --project evo-agents
evo-agents hub plugin enable tasks --project evo-agents                 # asks for plans:read
evo-agents hub task import tasks.json --project evo-agents --dry-run    # evo-tasks/1 JSON, once
evo-agents hub task create --project evo-agents --title "Place an order" --use-case "UC ORD-1" --step rollout#2
evo-agents hub task list --project evo-agents --mine
evo-agents hub task edit T-1 --project evo-agents --status done
evo-agents hub task show T-1 --project evo-agents
```

The agent type `ba` of srs adds @ba, which drafts and reviews documents for the project's writers on the workers of
the member the project enabled it under (`docs/srs-plugin.md`, @ba).

The core plugin canvas keeps a living Lean Canvas for each product of a project (`docs/canvas-plugin.md`): claims with
a status, a test card, evidence and every rev, an edit that names the rev it read and applies at once, undo, and a
weekly baseline the project's writers approve on the web. Its commands are clients of its routes under
`/v1/x/canvas/`; the signals it reads are the hub's (`docs/signals.md`):

```sh
evo-agents hub plugin enable canvas --project evo-agents
evo-agents hub canvas create pantry --project evo-agents --name "Northwind Pantry"
evo-agents hub canvas edit pantry --project evo-agents --cell problem --text "Shops run out of stock on Mondays"
evo-agents hub canvas edit pantry --project evo-agents --claim CL-1 --base-rev 1 --status invalidated
evo-agents hub canvas undo pantry CL-1 --project evo-agents --rev 2
evo-agents hub canvas show pantry --project evo-agents --claim CL-1
evo-agents hub canvas list --project evo-agents
evo-agents hub canvas export pantry --project evo-agents --output pantry.json
evo-agents hub canvas import pantry.json --project evo-agents --dry-run
evo-agents hub signal keys add pantry.reorders --project evo-agents --kind number --unit orders  # an admin
evo-agents hub signal ingest create pantry-app --project evo-agents --max-level internal       # an admin; the evi_ token, once
evo-agents hub signal push --project evo-agents --key pantry.reorders --value 4
evo-agents hub signal list --project evo-agents --key pantry.reorders
```

The agent type `strategist` of canvas adds @strategist, which edits claims as a writer asks in chat, brainstorms
proposals in a task run and judges feedback for the value check, on the workers of the member the project enabled it
under (`docs/canvas-plugin.md`, @strategist).

A plugin's config is checked against the JSON Schema of its installed version and comes in layers, lowest first: the
schema's defaults, the hub's own layer (instance, written by hub admins), the project's, an agent profile's of the
project (agent) and a run's own (`plugin_config` of `POST .../runs`, plain values only). A field takes its value from the
highest layer that sets it, whole. The three stored layers keep every version (table `plugin_configs`): a write names
the fields it sets and those it unsets, the others stay, and each write that changes something makes the next
version; a rollback makes the next version a copy of an older one. A field the schema marks `"x-secret": true` is
sealed with `EVO_HUB_SECRETS_KEY` (without the key, setting one is a 503) and never shown again: answers name it as
set, and the digest of an effective config counts it by a fingerprint of its sealed value. When a worker claims a
run, the hub records, for each plugin enabled on the run's project, the installed version and the digest of the run's
effective config (table `run_plugins`, `GET .../runs/{id}/plugins`).

```sh
evo-agents hub plugin config sandbox --project evo-agents --set greeting=hi --set retries=2
printf %s "$TOKEN" | evo-agents hub plugin config sandbox --project evo-agents --secret token
evo-agents hub plugin config sandbox --project evo-agents --agent helper --set retries=4
evo-agents hub plugin config sandbox --instance --set greeting=hello      # the hub's own layer, hub admins
evo-agents hub plugin config sandbox --project evo-agents --versions
evo-agents hub plugin rollback sandbox --project evo-agents --to 1
evo-agents hub plugin config --project evo-agents --effective             # every plugin it enabled, for the default agent
evo-agents hub plugin config --project evo-agents --run 412               # what run 412 ran with
```

Each change is audited in the project: `plugin.project-enable` and `plugin.grant` (with the permissions) when a plugin
is enabled, `plugin.grant` when a grant changes, `plugin.project-disable`, and `plugin.config` for each new version of a
layer, naming the fields that changed or the version a rollback copied, never a value.

## Branding and features

A hub admin gives the hub a brand of its own and turns off what its users do not need, from the web (Administration,
Branding and Features) or the API. Neither needs a variable or a new image, so one image serves hubs that look and
behave differently (`docs/hub-deployment.md`). A hub where nothing is set looks and answers as one without either.

**Branding** is the product's name (60 characters at most), a logo that takes the mark's place, a favicon, and the
colours of four tokens of `web/DESIGN.md` for each theme: `brand`, `brand-hover`, `brand-soft` and `on-brand`, and no
other colour. A write is refused (422, naming the pair, its colours and its ratio) when the colours it leaves, each
theme whole and an unset token at its default, miss a contrast of WCAG 2.2 AA: `brand` on `surface`, `canvas` and
`brand-soft` at 4.5:1 and on `surface-selected` at 3:1, `brand-hover` on `surface` at 4.5:1, and `on-brand` on
`brand` at 4.5:1. The logo and the favicon are PNG, JPEG or WebP images (the favicon may also be an ICO) of 256 KiB at
most, sent as base64 in JSON; the hub keeps them in the blob store as blobs it holds itself (kind `branding-image`), so
setting one needs the S3 variables. Unsetting a field brings back the web's own name, mark, favicon or colour.
`GET /v1/branding` answers without a credential, since the sign-in page shows it.

**Features** are what core declares can be turned off (`evo_agents.hub.features`):

| Feature | Set for | Off means |
| --- | --- | --- |
| `chats` | the hub | no Chats in the menu; `/v1/chats` and the paths below it answer 404 and the `/mcp` tools `chat_message` and `chat_thread` return that error |
| `curator` | the hub or a project | no Curator in the project's menu; `/v1/projects/{project}/curator...` answers 404 and the `/mcp` tool `curator_figures` returns that error; the night shift, its figures and the morning brief skip the project |
| `kg` | the hub or a project | no knowledge graph in the project's menu; `/v1/kg/{project}...` and the worker's `/v1/worker/kg/{project}...` answer 404, the `kg_*` tools of `/mcp` return that error, and the heartbeat names the project to no worker for its graph |
| `seller` | the hub | off by default; off means no Selling page, `/v1/seller...` and the public `/v1/seller-api/...` answer 404, and the hub sells no plugin (`docs/market.md`, section Selling plugins) |
| `canvas`, `srs`, `tasks`, `docs` | the hub or a project | off by default; off means no page of it in the project's menu, its routes under `/v1/x/<name>/{project}...` answer 404, its `<name>__*` tools of `/mcp` return that error, and its events, jobs and sources of the knowledge graph skip the project (`docs/plugins.md`, Core plugins) |

A feature is on until a layer turns it off, but for canvas, srs and tasks, plugins until migration 0147, and docs: each
is off until a layer turns it on, and 0147 turned the first three on for every project that had enabled the plugin. An
admin of the project turns one on or off for the project with `hub plugin enable` or `disable`, as for a plugin. A project's layer, where it sets a feature, wins over the hub's, so a hub
admin may turn a feature off for the whole hub and back on for one project. The 404 comes after authentication, so a
request without a credential still gets 401, and a caller who cannot see the project gets the 404 of a project that
does not exist. The web leaves out of its menus what is off for the project it shows, and answers 404 to its pages.

Both are settings with versions, kept in `hub_settings` (migration 0037): a write names the fields it sets (`values`)
and those it clears (`unset`), the others stay, and `if_version` makes it a 409 unless the layer is at that version
now; a rollback makes the next version a copy of an older one. Each version is audited as `settings.branding` or
`settings.features`. There is no command for them; a hub admin's machine token works with the API:

```sh
H="authorization: bearer $(cat ~/.evo/hub/token)"   # a hub admin's machine token, from evo-agents hub login
curl -fsS -H "$H" -H 'content-type: application/json' https://hub.example.org/v1/admin/branding \
  -d '{"values": {"name": "Acme Agents", "colors": {"light": {"brand": "#0b5cad"}, "dark": {"brand": "#6fb1ff"}}}}'
base64 < logo.png | jq -Rs '{data: gsub("\n"; "")}' | curl -fsS -X PUT -H "$H" -H 'content-type: application/json' \
  https://hub.example.org/v1/admin/branding/logo -d @-
curl -fsS -H "$H" -H 'content-type: application/json' https://hub.example.org/v1/admin/features \
  -d '{"values": {"chats": false, "kg": false}}'
curl -fsS -H "$H" -H 'content-type: application/json' https://hub.example.org/v1/admin/projects/demo/features \
  -d '{"values": {"kg": true}}'                                          # kg back on for demo alone
curl -fsS -H "$H" -H 'content-type: application/json' https://hub.example.org/v1/admin/branding/rollback \
  -d '{"version": 1}'
```

## Outbound webhooks

A project's admin sets up to 20 webhooks, each an `https` URL and the events it takes: `run.state` (a run of the
project changed state), `task.result` (a task run ended), `chat.message` (a message in a chat of the project) and
`curator.proposal` (the Curator proposed a change). The routes are admin-only:

- `GET /v1/projects/{p}/webhooks`, `POST` to create one, `PATCH .../webhooks/{id}` (url, events, active), `DELETE`;
- `POST .../webhooks/{id}/rotate-secret`, and `GET .../webhooks/{id}/deliveries` for the last tries (`?state=failed`, `pending` or `delivered` keeps only
  the deliveries in that state; another value is a 422). The answer holds at most 100 deliveries, newest id first;
  `before_id=N` keeps only those with an id below N, so the id of the last delivery of a page asks for the next one
  (an empty list ends the paging; an id below 1 or above 2^63-1 is a 422). Pages are not a snapshot: a delivery that
  changes state between two requests can be missing from the pages of a `state` filter or show a state it no longer
  has, while a delivery created in between has a higher id and never moves the next page;
- `POST .../webhooks/{id}/deliveries/{delivery_id}/redeliver` sends one failed delivery again (below).

The create and rotate answers alone carry the signing secret (`evx_...`, with `Cache-Control: no-store`); the hub
stores it sealed under `EVO_HUB_SECRETS_KEY` and answers 503 without that key. The audit log names the webhook's id,
never its URL.

Each event is written to an outbox, `webhook_deliveries`, in the transaction that made it, so a hub that stops after
the commit still delivers it. The job `hub.deliver_webhooks` (on each such commit and every minute, on the deliveries
queue) POSTs `{id, event, project, created_at, data}`, whose `data` holds ids and states, never a text, with:

- `X-Evo-Event` and `X-Evo-Delivery`, the delivery's id, the same on every try;
- `X-Evo-Timestamp`, the Unix time of the try;
- `X-Evo-Signature`: `sha256=` and the hex HMAC-SHA256, under the secret, of the timestamp, a dot and the raw body.

A receiver checks the signature and refuses a timestamp far from its clock:

```python
import hashlib, hmac


def valid(secret: str, timestamp: str, body: bytes, header: str) -> bool:
    expected = hmac.new(secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(header, "sha256=" + expected)
```

A 2xx answer delivers it. Any other answer, or none in 10 seconds, is tried again after a backoff that starts at a
minute and doubles up to an hour; the eighth try fails it, and so does turning off or deleting its webhook. A delivery
keeps the last status and the error's kind, never the receiver's body, and is dropped 14 days after it ended.

The admin sends a failed delivery again with `POST .../webhooks/{id}/deliveries/{delivery_id}/redeliver`: it is
pending once more, with the same id, event and body, its tries back at 0 and due now, and its last status, error and
delivery time cleared, so it gets eight tries again on the same backoff; the answer is the delivery, and the audit log
writes `webhook.redeliver`. Pending means queued again, not received: each try goes to the webhook's URL and is signed
with its secret as they are at that try, and a receiver may still get the same `X-Evo-Delivery` more than once. The route answers 409 for a
delivery that is pending or delivered, or a webhook turned off (turn it on first), and 404 for a delivery of another
webhook or project, or a deleted webhook. Of two calls at once, one makes it pending and the other answers 409, so it
is queued once.

A webhook's URL names a host on the public internet, with no user or password: create and `PATCH` answer 422 for an
address or a name of a private network (loopback, RFC 1918, link-local and the metadata address, `localhost`, a name
with no dot or under `.internal` and the like), as for a provider account's base URL. DNS may change after the write,
so each try resolves the host again and refuses it, as a failed try, unless every address is public; the POST goes to
the address checked, with the host name in the Host header and in TLS. A pass of the job claims one delivery at a
time, for longer than a try takes, so two passes never send a delivery twice and one slow receiver delays a pass by
10 seconds at most.

## Data loss prevention

A project's admin sets what the hub does when a model call of the project's runs carries customer or confidential
data. `GET /v1/projects/{p}/dlp-policy` gives a reader the policy (off when none was set) and the counts of what it
redacted and blocked; `PUT` sets it, for the admin; `POST /v1/projects/{p}/dlp/inspect` with `{"text": ...}` shows a
reader what the policy makes of a text, and counts nothing.

```bash
curl -X PUT https://hub.example.org/v1/projects/lumen-studio/dlp-policy -H "Authorization: Bearer $EVO_HUB_TOKEN" \
  -H "Content-Type: application/json" -d '{"mode": "redact", "keywords": ["Project Northwind"]}'
```

The rule kinds a policy turns on with `kinds`; a policy that names none, and the policy of a project that set none,
has the first five:

- `cif`: a customer information file code, `CIF` and 6 to 12 digits;
- `national_id`: a citizen identity card number (CCCD), 12 digits with a province code, or 9 digits after CMND;
- `account_number`: 8 to 19 digits after a word that names an account (account, acct, a/c, STK, tai khoan);
- `financial_figure`: an amount of at least four digits with a currency or scale (VND, USD, EUR, dong, ty, trieu,
  million, billion) or a leading `$`;
- `contract_keyword`: a keyword of a confidential contract, the built-in ones (`builtin_keywords`) and the policy's
  `keywords`, whole words, case and accents aside;
- `card_number`: 13 to 19 digits, grouped by spaces or dashes or not, that pass the Luhn check;
- `contract_number`: a contract's number after hop dong (tin dung, vay, the chap, bao lanh), contract, HD or a
  contract type such as HDTD, with at least three digits, or a number of the form `0158/2024/HDTD`;
- `customer_phone`: a Vietnamese mobile (10 digits) or landline (11 digits, `02x`) number, from `0`, `84` or `+84`,
  with spaces, dots, dashes or brackets between digits.

Accents do not matter: the rules read `số hợp đồng` as `so hop dong`. With the first five, years, ports and phone
numbers do not match. The hub's gateway route (`/v1/messages`, `/v1/chat/completions` and the rest of the run-token
routes) and the hub runtime apply the policy before a call leaves for a provider. In mode `redact` each match goes as
`[REDACTED:<kind>]`; in mode `block` the call never leaves: the gateway route answers 422, and a hub agent's turn fails
with the kinds and counts. In mode `off` the text goes as given, but the policy still finds its kinds:
`dlp/inspect` returns the findings by kind with the text unchanged, so an app can warn its user before sending. A hub
agent's prompt shows earlier messages of the chat as the store keeps them: in a turn's first round the message that
woke the turn and its inbox alone count and block, and the earlier messages go redacted, so a message counts once and
blocks its own turn alone. From the second round on, the round's new content is inspected in full, tool results among
it: in mode `block`, a tool result that matches, such as a read of the chat that returns an old matching message,
fails the turn. The gateway route inspects each call whole and counts per call, not per message: a run's agent sends
its whole conversation on each call, so in mode `block` one matching tool result makes every later call of that run
answer 422. Each redaction and block is counted by rule kind, surface and action in `dlp_counts`. Neither a count, a
log line, an error nor the audit log holds a matched value.

**The gateway call log.** Each model call through the gateway route or the hub runtime adds a row to `gateway_calls`:
the project, the run, the login that dispatched it, the model, the sink (the provider account the call goes to), the
surface, the action (`sent`, `redacted` or `blocked`), the findings by kind and the time. A project that set no policy
is not scanned, so its calls log no findings; a policy in mode `off` logs what it found. `GET
/v1/projects/{p}/gateway-calls` gives the project's admin the calls, newest first, filtered by `login`, `model`,
`sink`, `surface`, `action`, `kind` (calls with that finding), `since` and `until`, and paged by `limit` and `before`
(the page's `next_before`). A web session reads it as a token does. The log holds counts, never a matched value.

## Blob store

Postgres holds metadata; the blob store holds bytes. The store is any service with an S3 API: Cloudflare R2 by
default, and Amazon S3, Google Cloud Storage, Backblaze B2, MinIO or SeaweedFS through `EVO_HUB_S3_PROVIDER`, which
sets the region the hub signs for and the addressing style of its URLs (`EVO_HUB_S3_REGION` and
`EVO_HUB_S3_ADDRESSING_STYLE` override them). A hub with none of these runs SeaweedFS beside it on its own disk with
`deploy/hub/docker-compose.seaweedfs.yml`. `evo-agents hub storage check` tries a store the way the hub uses it, and
`evo-agents hub storage migrate` copies every blob to another store (`docs/hub-deployment.md`, section The blob
store). The text below says R2 for whichever store the hub uses. The bucket stays private, and the access key the hub
gets should be limited to that one bucket. Keys:

- `blobs/sha256/<sha256>`: a blob, written only by the hub and only with bytes whose SHA-256 the hub computed. A
  blob never changes. The hub deletes only built graphs that the retention dropped, the old graphs and source
  blobs holding a secret that an admin's scrub deleted (see above), and the parts of session transcripts an admin or
  the retention deleted (Session transcripts, above), and the outputs of runs deleted by hand or with their run's
  events (Outputs of runs, above), and only once no row refers to them. The images of a project's documents (Docs,
  above) are never deleted. The `blobs` table says which projects hold
  each.
- `uploads/<upload_id>` and `uploads/<upload_id>.sealed`: an upload in progress, and the hub's own copy of it.
- `plugin-files/<plugin>/<project>/<name>`: an image of at most 10 MiB a core plugin keeps for a project that enables
  it, named by the plugin, which alone replaces or deletes it (`docs/plugins.md`, The core plugin API). No row refers
  to it, and `hub storage migrate` does not copy it.

An upload takes three calls. The client asks `POST /v1/blobs/uploads` for presigned PUT URLs (valid 15 minutes, for
the declared size only), PUTs the bytes straight to R2, then calls `POST /v1/blobs/commit`. The hub reads each upload
back, hashes it, and copies it under `blobs/sha256/` only when size and hash match what the client declared. A blob
another project holds must still be uploaded and checked, so knowing a hash gives nobody another project's bytes.
Limits per kind: 10 MiB for a skill bundle, 32 MiB for a plugin bundle, 256 MiB for a run log, 64 MiB for a source
file, 48 MiB for a part of a session's transcript, 200 MiB for an output of a run (`run-output`).

A commit's time grows with its uploads, because R2 takes about a quarter of a second per call. The hub copies each
upload to a sealed key, streams the copy through SHA-256 in 1 MiB pieces, and copies it to its blob key: three calls
for a blob new to the hub. For a blob the hub already records, the last call only checks that its object is there.
`EVO_HUB_BLOB_CONCURRENCY` (default 32, at most 256) caps how many uploads one process works on at once, shared by
every commit in flight. A commit of 100 uploads therefore takes a few seconds. Release 0.2.0 made five calls per
upload, 16 at a time per commit, and took 40 seconds over 459 uploads. Clients should commit in batches;
`evo-agents hub kg push` sends at most 100 uploads per commit.

Downloads work the same way in reverse: after the read check, the hub hands out a presigned GET. Machines therefore
need to reach the R2 endpoint as well as the hub. The web navigates to the URL instead of fetching it, so the bucket
needs no CORS rule. When R2 does not answer, the blob routes answer 503 and `/v1/health` reports `r2: unavailable`,
while the rest of the API and the `kg_*` tools of graphs already in the api's cache keep working.

R2 keeps no SHA-256 of a whole object (only CRC64NVME), which is why the hub reads every upload back to hash it. It
hashes the sealed copy, not the upload, so a client that PUTs again while its URL still works cannot slip other bytes
in between the check and the copy. botocore retries transient failures (connection errors, timeouts, throttling, 5xx)
in its standard mode, and the hub reads a body cut off on the way again; what still fails is the 503 above. The health
check has a client of its own that does not retry and gives up after 3 seconds. A presigned URL is a bearer credential
until it expires: it goes to the caller and never into a log line.

Deleting a blob never leaves a row naming an object that is gone (`evo_agents/hub/blobs/gc.py`). Whoever drops
references (the retention of graphs, a deleted transcript, output or attachment, a chat's image or a browser profile
replaced) does it in a transaction holding the blob lock (a transaction-level advisory lock) exclusively, and records
in `blob_deletions` each blob left without a reference. A second transaction, holding the lock exclusively too,
deletes those objects and marks the rows deleted; a failure rolls back and the next run tries again. A writer that
refers to a blob it did not just put (a commit that skips the copy of a blob the hub holds, a build whose artifact key
is taken) holds the lock shared and first puts the bytes back of a hash that has a `blob_deletions` row. Writers hold
the lock shared, so they wait only for a deletion in progress, never for each other.

## Worker and queue

The worker runs jobs from a [procrastinate](https://procrastinate.readthedocs.io/) queue that lives in the hub's own
Postgres database; there is no separate broker. The api only defers jobs. The hub pins procrastinate 3.12.0: migration
0004 creates the schema of 3.10.0 and 0298 runs procrastinate's migrations up to 3.12.0. 0298 has no way back while a
job is queued: a downgrade past it is refused, so take a backup before the upgrade and restore it to go back.

The api defers jobs through `JobQueue` (`evo_agents/hub/jobs.py`) over its own pool, since procrastinate allows one
App per process and that one is the worker's. A kg job of project P takes lock and queueing lock `kg:P`: the lock runs
them one after the other, the queueing lock keeps at most one waiting (procrastinate's queueing lock alone still lets
several run at once). A job deferred on the caller's connection runs inside a savepoint, so a defer refused because
one waits already leaves the caller's transaction usable. Queues: `lease` for the jobs that keep runs, notifications,
release cycles and cron jobs moving, `hub` for the turns of the hub runtime, `deliveries` for the deliveries to plugins and
webhooks, `kg` for builds (on workers of their own, `hub worker --queue kg`), `default` for the rest; a worker of the
default queue also runs one worker each on `lease`, `hub` and `deliveries`, so a long job never holds them back. A job
that delivers what a transaction stored is queued in that transaction under the task's own queueing lock, so it runs
once the transaction commits. Jobs:

- `hub.kg_build`: one build of a project's graph. Builds of one project run one at a time, and at most one waits.
  A change of a core plugin's data (a chat message, a task) queues one, unless the project's last 3 ended builds
  (`FAILED_IN_A_ROW`) failed alike, with the same first line of error, config digest and runs: then it queues none and
  tells the project's admins and creator once (notice `kg_build_halted`, the error's first line in its details). A
  build that succeeds, a push, a new knowledge config or a build a member queues goes on as before. A kg tool of a
  project with builds and no graph names the newest build and, when it failed, the first line of its error.
- `hub.recover_kg_builds`, every 5 minutes: fails builds whose worker stopped sending heartbeats and queues a new one,
  unless the project's last 3 builds in a row (`DIED_IN_A_ROW`, back to the newest a member queued by hand) ended with
  their worker gone: then it queues none, records why on the build and tells the project's admins and creator (notice
  `kg_build_halted`), once a row. A build that kills its worker, as one over the memory limit of `worker-kg` does, so
  dies three times, not for ever; a build that succeeds, one a member queues (`evo-agents hub kg build`), or one its
  worker stopped cleanly (a deploy) starts a new row. It also fails builds still queued or running whose job ended
  (failed, cancelled, aborted, or pruned) without recording them, and queues a new build of the project unless a later
  build already took their place or the same count of three stops it. Then it fails every other job a worker left
  running when it stopped sending heartbeats for 2 minutes (killed, out of memory): procrastinate leaves such a job
  `doing` for ever, and one with a lock, such as `hub.release_schedules`, would hold back every later job of that
  lock. A stalled build first records that the queueing of a new build was not recorded, and the outcome of the queue
  transaction (queued, waiting build, or none) replaces it once that transaction commits, so a busy queue or an
  interruption never leaves a claim of a queued build.
- `hub.prune_kg_artifacts`, hourly at minute 31: deletes the graph files older builds uploaded, past each project's
  `EVO_HUB_KG_KEEP_ARTIFACTS` newest.
- `hub.recover_runs`, every minute: runs whose worker stopped extending the lease become lost and their step is
  queued again, or fail on their third attempt; runs past their timeout fail; a run that waited 10 minutes for an
  answer, or waits only for a time or an event of the hub, is parked, and one parked for 7 days cancelled
  (`docs/workers.md`).
- `hub.machine_notices`, every minute: sends the owner of the workers of a machine that stopped taking runs the
  notice `machine_stopped`, once a stop (`docs/workers.md`, When a machine stops taking runs).
- `hub.inbox_items`, every minute: puts each item of a project's decision board in the Inbox of each member who may
  decide it, once, as the notice that announced it or else a notice `decide_item`, and settles the item once the
  board no longer shows it (`docs/notifications.md`, Items to decide).
- `hub.credential_expiry`, every 10 minutes: keeps one open item, a notice `credential_expiry`, for each secret that
  ends within 30, 7 or 1 day or has ended, each OAuth account that needs a new sign-in and each share that ends within
  7 days or has ended, in its owner's Inbox, and settles it once the cause is gone (`docs/credentials.md`, Adding and
  renewing a Claude account).
- `hub.deliver_notifications`, every minute and once each transaction that stores a notification commits: hands each
  notification delivery that is due to its channel's class, or to the sender of its push device, after the member's
  quiet hours on the channels they hold, and tries a failing one again with a backoff,
  failing it after 5 tries (`docs/notifications.md`).
- `hub.today_digest`, every minute: the summary push of Today to each member with a push device who has been away from
  the hub for 8 hours, at their `digest_at` in their time zone (07:30 until they choose), once a local day, when
  something changed since they last looked: a notice `today` delivered to their devices alone
  (`evo_agents.hub.server.digests.service.today`, through `evo_agents.hub.server.brief`; `docs/notifications.md`, Today and its
  summary push).
- `hub.channel_digests`, every minute: at each of a member's `digest_times` in their time zone (08:30, 12:00 and 17:30
  until they choose; none on a weekend while `digest_skip_weekend` holds), one message, a notice `channel_digest`, to
  each of their chat channels that holds notifications of the digest tier, once a slot
  (`evo_agents.hub.server.notifications.service.channel_digests`, through `evo_agents.hub.server.brief`;
  `docs/notifications.md`, Digests, gathering and quiet hours of chat channels).
- `hub.prune_run_events`, daily at 04:13: deletes the events of runs that ended more than `EVO_HUB_RUN_LOG_DAYS` ago,
  once the tool figures of each such run are written from them (a run writes them when it ends; this covers the runs
  that ended before schema 0013).
- `hub.prune_audit`, daily at 04:33: deletes the audit rows older than `EVO_HUB_AUDIT_DAYS` (365 by default) and logs
  how many (`audit pruned`, with `deleted` and `days`).
- `hub.fire_schedules`, every minute: the night shift of each project with a charter queues its next run inside
  the charter's window and within the night's budget, pinned to the charter's worker and dispatched as that worker's
  owner: the night's review run first, then the night's history run (The Curator's history run, above), then the judge
  run of a change of the Curator that waits for one, the replay
  run of a change it may replay (The Curator's replays, above), the Builder of a change it planned, and plan runs of
  the charter's `night_plans`; and it cancels the runs it queued
  that are still queued once the window ends or the project is paused (`evo-agents hub curator pause`). Its circuit breaker pauses a project's
  night shift once `max_failed_in_a_row` jobs of a night in a row failed of the agent's cause or were reverted, and
  holds off only the kinds of run whose dependency failed of an infra cause (`circuit_breaker.infra`).
- `curator.collect`, every minute: measures the knowledge graph of each project with a night shift, 6 hours after its
  last measure (an hour after one that failed), against the default branches on GitHub (The graph's health, above);
  inside each charter's window, counts the night's figures of the project once, without any model, with the clusters
  of the facets of the model counted again (The Curator's history run, above), and queues the night's review run;
  and opens again the proposals deferred until a moment that has passed (The Curator's review, above).
- `curator.replay_suite`, hourly at minute 41, one pass at a time: adds to the suite of each project with a charter a
  replay task for each step of its plans that is done, has a verify of one line and names its commits, with its fixed
  split, and changes none it has (The Curator's replays, above).
- `curator.brief`, every minute: at each charter's `brief_at`, in its time zone, sends the owner of the project's
  schedule the morning brief of the night (a notice `curator_brief`), once a day: the night's runs and cost, its
  review run, merges, runs waiting for approval, the Curator's changes still planned with why, open decisions and
  proposals, and the last heartbeat of the worker on duty (`evo_agents.hub.server.brief`).
- `curator.changes`, every minute: the Curator's changes move on: their pull requests opened and read for signs of
  score hacking, the Judge's check runs written, the tier 0 ones merged when everything allows it and the others left
  open for their owner, read again hourly for a merge or a close by hand; the global skills of merges whose replays
  won published from the merge commit; and the rulesets checked: the one a planned
  change waits for at the next pass and hourly while it does not pass, every other once a day (The Curator's changes,
  above).
- `curator.outcomes`, every 10 minutes: the figures of each change of the Curator merged the charter's `outcome_days`
  ago counted again, its outcome (keep, revert or unclear) added to its proposal's ledger, and a revert proposed when
  they got worse, with the version before of a global skill the hub released from it published again (The Curator's
  ledger, outcomes and circuit breaker, above).
- `curator.finding_fixes`, every 10 minutes: the pull requests merged into the default branch of each GitHub repo of a
  project with findings since the last read, each finding of the project they say they fix in a line of its own (`Fixes
  Curator finding #N`) recorded as fixed by them (The Curator's memory, above).
- `hub.prune_digests`, daily at 04:23: deletes the session digests not pushed for 90 days.
- `hub.prune_transcripts`, daily at 04:53: deletes the content of the session transcripts that got no part for
  `EVO_HUB_TRANSCRIPT_DAYS` days, keeping their rows marked deleted, and the blobs of kind `transcript` no part names
  (Session transcripts, above).
- `hub.context_answer_reuse`, daily at 00:09 UTC: posts the signal `context.answer_reuse` of each project whose policy
  sets `context.answers` (`docs/signals.md`, Answers loaded). Its table keeps the figures where the key is not
  registered.
- `hub.prune_signals`, daily at 05:03: deletes the signals measured more than `EVO_HUB_SIGNAL_DAYS` days ago, 400 by
  default (`docs/signals.md`).
- `hub.prune_machine_samples`, daily at 05:08: deletes the samples of machines older than `EVO_HUB_WORKER_SAMPLE_DAYS`
  days, 7 by default (`docs/workers.md`, Machines).
- `hub.value_check`, deferred by each batch of a project's signals that stored any, when a plugin the project enables
  has a job named `value_check`: runs those jobs for that project alone, one at a time per project, the batches that
  come while one waits joining it (`docs/signals.md`, Value check).
- `hub.analyze_facets`, every 5 minutes, one pass at a time: the deterministic facet of each session whose transcripts
  or digest came and of each run that ended, made once and again when its content or the facet's version changed
  (Session facets, above).
- `hub.index_history`, every 5 minutes, one pass at a time: the words of each part of a transcript and of each run
  that ended, for search (The project's history, above).
- `hub.read_nightly`, every minute: reads where the tag `nightly` of evo-agents points, with one `ls-refs` of git's
  smart HTTP (protocol v2) to GitHub, no git and no GitHub API, and keeps the commit and the time in `hub_nightly`, which
  every heartbeat answer hands the daemons (`docs/workers.md`, Updating itself to nightly). A read that fails keeps the
  last one and logs one warning, `nightly not read, the last read kept`.
- `hub.release_schedules`, every minute, one pass at a time: the daily check of each release schedule whose local
  time came within the hour, once a local day, then the landing of the release runs that are done and the watch of the
  CI of each open cycle's tag (The daily release, above; `docs/releases.md`). The `hub worker` command hands the
  server's release pass to the job runner (`HubContext.release_pass`). It goes to the queue `lease`, beside the
  recovery of runs, so a long job on the default queue (a `curator.collect` measuring the graphs) does not hold back
  the close of a cycle whose CI is done.
- `hub.cron_jobs`, every minute, one pass at a time: fires the cron jobs that are due (Cron jobs, above). The `hub
  worker` command hands the server's cron pass to the job runner (`HubContext.cron_pass`). It goes to the queue
  `lease` too: behind a `curator.collect` of half an hour on the default queue, the fires due meanwhile were recorded
  missed.
- `hub.loop_ticks`, every 5 minutes: a `hub.loop_tick` for each project whose Loop is on (`loop.enabled` of its
  autonomy policy), which each event of such a project also queues in its own transaction; one tick of a project runs
  at a time and at most one waits (lock `loop:<project id>`). A tick reads the events past the project's cursor, its
  goals' revisions and weekly look, and its work items not finished, and writes work items by the engine `rules/2`
  (`docs/loop.md`); it calls no model (`evo_agents.hub.server.loop`). The `hub worker` command hands the server's tick to the job runner
  (`HubContext.loop_tick`).
- `hub.loop_notices`, every 5 minutes: for each project whose Loop is on, in the Loop's zone, the notice `goal_review`
  on the first day of a month, the notice `loop_brief` at 07:00 for a project whose Curator sends no brief, and the
  notice `srs_adopt` for a plan outside the Loop that holds use cases of an SRS goal, each once (The decision board,
  above; `evo_agents.hub.server.loop.notices`).
- `hub.merge_queue`, every minute, one pass at a time: for each project with an autonomy policy, the merge requests of
  its repos in mode `auto` opened, gated, judged, merged one at a time on each target branch, and followed after their
  merge through the UAT check, PROD, the revert of a culprit and the rollback; and the breaker of each repo watched
  (The merge queue on GitLab, above; `docs/merge-queue.md`).
- `hub.expire_seats`, hourly at minute 5: ends the org seats past their own end date or that of a cohort holding
  them, each with an `org.seat_end` audit row whose actor is the hub, and takes back the leases still held by the runs
  of every person whose primary seat ended, revoking their GitHub tokens (`docs/org-chart.md`, Seats that end). Such a
  person is at A0: the hub refuses with 403 the runs they would dispatch, rerun or run a plugin task as, and the
  credentials their runs' workers ask for; a chat run they ask for is refused with a reply in the thread.
- `hub.cleanup_uploads`, hourly: removes uploads nobody committed within 24 hours.
- `hub.prune_jobs`, daily: removes finished jobs older than 14 days.

`evo-agents hub worker --data-dir /cache --concurrency 2` runs two jobs at a time (default 1). `--queue default` or
`--queue kg` (again for both) takes the jobs of that queue alone; without it the worker takes every queue. Graph builds
go to the queue `kg` (`jobs.KG_QUEUE`), so the compose file runs them on `worker-kg`, `EVO_HUB_WORKER_KG_REPLICAS`
replicas (default two), each one build at a time, and `worker` takes `default`: a long build never holds back the merge
queue, notifications or schedules, and two projects build at once (one build of a project at a time, under its lock).
A replica keeps much of its last build's memory while it waits for the next, so where one project does nearly all the
building, one replica does the same work in less memory. A worker that takes `default` keeps,
beside its slots, one for `hub.recover_runs` and `hub.deliver_notifications` alone (queue `lease`), so they run every
minute while a long plugin job holds the others, and two for `hub.deliver_plugin_events` alone (queue `deliveries`),
so what a commit stores for a plugin goes out within seconds. On SIGTERM a worker takes no
new job and gives running ones 25 seconds, so give its container a stop grace period above that (the compose file
uses 40 s). It keeps its heartbeat while it waits. On SIGUSR1 a worker that takes the queue `kg` alone takes no new job and
gives its builds up to 45 minutes (`KG_DRAIN_GRACE`), then exits 0 without a restart; the deployer drains the old
worker-kg so (docs/hub-deployment.md), and a SIGTERM during the drain gives the builds 25 seconds. A job still running after the grace is cancelled and queued again
once, to run at once on the next worker; one a second stop cancels ends `aborted`. A kg build is not queued again
that way: it records the stop and queues the next build itself. It exits 1 when it loses Postgres, which lets the restart policy bring it back. Graph builds use CPU and
memory, so the compose file caps the CPUs of `worker` and of each `worker-kg` with `EVO_HUB_WORKER_CPUS`, the memory of
`worker` with `EVO_HUB_WORKER_MEMORY` and that of each `worker-kg` with `EVO_HUB_WORKER_KG_MEMORY`, default `6g`: a
large project's build peaked at about 4.7 GB. The kernel kills a build over the limit, and its worker with it; the
recovery pass queues it again twice, then stops and tells the project's admins (`hub.recover_kg_builds` above). With
`EVO_KG_EMBEDDINGS=openrouter` the embedding of a build goes to OpenRouter and takes none of those CPUs. The worker
refuses to start without a blob store, since builds read from it and write to it.

### Event bus

The event bus is optional. Without it, what a commit stores for a plugin or a member goes out through the jobs above:
the commit queues `hub.deliver_plugin_events` or `hub.deliver_notifications`, and the minute's cron catches what a job
missed. That works, but a busy queue delays it. Set `EVO_HUB_BROKER_URL` to a RabbitMQ URL (`amqp://` or `amqps://`,
for example `amqp://user:password@rabbitmq:5672/`) on the api, the worker and a new process, `evo-agents hub
deliver`, and the same events go through the broker within seconds (`evo_agents/hub/bus.py`,
`evo_agents/hub/deliverer.py`). The hub never logs the URL's password.

How long an event takes to go out, from its commit to the plugin or the channel: without the bus, from a few seconds
when a job slot is free to a minute or more, when the job waits for the minute's cron or behind long jobs; with it,
within seconds. Either way the fallback is the same: the jobs and the minute's cron deliver whatever the bus did not,
so a hub whose broker is down, or that never had one, loses nothing. `docs/hub-deployment.md`, section The event bus
and the cache, turns both on with the compose profile `bus`.

The outbox in Postgres stays the record of what is due either way: `plugin_deliveries` and `notification_deliveries`
keep each delivery's state, due time and tries. The broker only carries the news that something is due:

- A commit that stores a delivery sends a Postgres notification on the channel `hub_bus` instead of queueing a job.
  `hub deliver` listens on it, takes the plugin deliveries that are due and not yet published, marks them with
  `published_at` (schema 0231) and publishes their ids on the topic exchange `hub.events`, with the routing key
  `plugin.<plugin>.<kind>` and publisher confirms, in the order they fell due. A pass of the notifications goes with
  the key `notifications`.
- Each plugin has a quorum queue, `hub.plugin.<plugin>`, with a single active consumer, so one consumer at a time
  delivers a plugin's events and they stay in order. Notifications have the queue `hub.notifications`.
- A consumer takes a message, claims the delivery by its id with `FOR UPDATE SKIP LOCKED`, calls the plugin, writes
  the result and only then acks. A message that comes twice, or whose delivery a job already sent, is acked and
  dropped, so a delivery goes out once.
- Every few seconds a sweep publishes again the due deliveries nobody claimed for 45 seconds, so a message the broker
  lost still goes out.
- When a publish fails, or the broker is away, `hub deliver` queues the job instead, and the minute's cron still takes
  every delivery that has been due for two minutes. Nothing is lost while the broker is down; it is only slower.

Several copies of `hub deliver` may run: the single active consumer keeps each plugin in order, and the claim in
Postgres keeps each delivery to one of them. `hub deliver` refuses to start without `EVO_HUB_BROKER_URL` (exit 2).
`GET /v1/health` reports `broker`: `off` without the variable, `ok` when the broker takes a connection and `error`
when it does not. An `error` leaves `status` ok, since the jobs still deliver. Without the variable the hub opens no
connection to a broker and runs as before. The broker's client, aio-pika, comes with the `hub-server` extra.

The same variable moves the hub's wake-ups onto the broker (`evo_agents/hub/wake.py`): a run queued for the claims
waiting (`evo_runs`), an event of a run for its streams (`evo_run_events`), a change of a chat for its streams and a
span of a system's trace for its trace streams. Without the variable each is a Postgres NOTIFY in the writing
transaction and every api process's one LISTEN connection takes it, as before. With it, the write keeps the wake-up on
its connection and publishes it once the transaction committed, on the direct exchange `hub.wake` with the channel as
routing key and the id as body; one that rolled back never goes out. Each api process binds a queue of its own,
exclusive and deleted with its connection, to the exchange, so a run that `worker agent ask` or a mention queues in one
api process is claimed in another within a second or two, and the wake-ups can be watched on the broker. A wake-up
the broker cannot take is logged and dropped: claims and streams look again on their own every few seconds.

### Cache

The hub keeps a cache and its rate limits in each api process's memory, or on Redis, shared by its processes, when
`EVO_HUB_REDIS_URL` names one (`redis://`, `rediss://` or `unix://`, for example `redis://redis:6379/0`; the URL may
hold a password, which the hub never logs). The client, redis.asyncio, comes with the `hub-server` extra. The code is
`evo_agents/hub/cache.py`: get, set with a TTL and a drop by key prefix, each under a namespace (a project's name, or
`~hub` for what belongs to none), and every Redis key under `evo:cache:`.

Two read paths use it, chosen by measuring the api's reads on a local hub with sample data:

- the guard policy (`evo_agents/hub/guard/core.py`, `cached_policy`), which the heartbeat of every worker reads every 15
  seconds and GET /v1/guard/policy and /v1/worker/guard/policy answer: its two reads took about 3 ms of SQL a call,
  kept 300 seconds;
- a member's notification count (GET /v1/me/notifications/count), which every open page of the web asks every 10
  seconds, kept 60 seconds.

Postgres stays what is true. Each area of the cache names the tables it is read from (`cache.watch`): the guard's
terms, targets, plugins and enablements, and the notifications, decisions, proposals and grants. A transaction that
writes one of them, through any engine of the hub (also a write inside a CTE, and a delete of a table whose rows go or
change with it by ON DELETE CASCADE or SET NULL), drops the area when it commits: in its own process at once, and in
every api process by a wake-up on the channel `hub_cache` (Postgres's NOTIFY, or the event bus when it is on) that the
process's listener takes. A value read while a write dropped its area is answered and not kept. While the process's
listener does not listen, the cache is bypassed; when the listener connects again, or Redis comes back after a
failure, everything kept before is dropped, since a write may have been missed meanwhile. Who may read what (sign-in,
grants, project access) is never cached.

When Redis does not answer within 250 ms the call counts as a miss, the hub reads Postgres, and the process leaves Redis
alone for 5 seconds: the hub answers the same, only slower. `GET /v1/health` reports `cache`: `off` without the
variable, `ok` when Redis answers a PING and `error` when it does not; an `error` leaves `status` ok.

The limit on refused joins (`POST /v1/worker/join`: 10 per client address in 10 minutes, then 429; `docs/workers.md`,
Joining) is a sliding window: on Redis one sorted set per client, counted by one script on Redis's clock, so every api
process sees the same count; without Redis, or while it fails, each process counts in its memory as before.

## Data access

The api and the worker each hold one psycopg 3 connection pool and a SQLAlchemy 2.1 engine on it
(`evo_agents/hub/db.py`); the api holds a second, small one with its own engine for the workers' heartbeats and
claims (`app.state.heartbeat_engine`, the pool section of the snapshots above). The engine keeps no connection of its own (`NullPool`): it takes each one from the pool
(`async_creator=pool.getconn`), and the pool is made with `close_returns=True`, so a connection the engine closes goes
back to it. The pool's size, timeout and health check govern both. To `NullPool` each checkout is a new connection, so
the psycopg dialect's connect hook, which adds a handler that logs the server's notices, runs on every checkout of the
same pooled connection; `make_engine` takes the handler off as the engine gives the connection back, so it does not pile
up (`tests/hub/test_db_bridge.py`). The lifespan opens the pool, then the engine, and disposes of the engine before it
closes the pool. The worker's jobs reach the engine through `HubContext`.

A request takes one `AsyncConnection` with `async with request.app.state.engine.begin() as conn:`; its transaction
commits when the block ends cleanly and rolls back on any exception, an `HTTPException` included. A savepoint is
`async with conn.begin_nested():`. Code that must commit part way (the migration lock, the dry run of the kg
retention) uses `engine.connect()` and commits or rolls back itself. Helpers take that connection as their first
argument, so the queries of one request share its transaction.

Queries are SQLAlchemy Core (`select()`, `insert()`, `update()`, `delete()`, `func`, `case`, CTEs, and
`sqlalchemy.dialects.postgresql.insert` for `ON CONFLICT`) on the tables of `evo_agents/hub/tables/core.py`, imported as
a module (`from evo_agents.hub import tables`, then `tables.runs.c.state`). There is no ORM: no mapped classes, no
session, no lazy loading. A row maps to a Pydantic model by column name, `Model(**row._mapping)` with the columns
labelled as the model's fields, never by position. A JSONB column takes and returns plain dicts and lists, and an
error of the database arrives as SQLAlchemy's wrapper (`sqlalchemy.exc.IntegrityError` and so on) with the psycopg
error, which names the SQLSTATE, in `.orig`. `print(statement.compile(dialect=postgresql.psycopg.dialect()))` shows
the SQL a statement sends.

A statement every request of a busy route runs (the token check, a project's access, the reads of GET
/v1/me/overview, of a project's runs and plans, and of memories) is built once, at import or with `functools.cache`
once per shape of its filters, and runs with bind parameters: `await conn.execute(STATEMENT, {"name": value})`.
Building a statement and its cache key on each call costs more than its round trip to Postgres. A bind parameter of
an INSERT or UPDATE, or of one inside a CTE, never has the name of a column of its table: the execution would set
that column too (`tests/hub/test_prebuilt.py`). `db.one_of(column, values)`, or `one_of(column, name=...)` for a list
bound at execution, is `column = ANY(array)`: an `in_()` list is expanded into one parameter per value at each
execution.

`driver(conn)` returns the psycopg connection under an engine connection, in the same transaction. Only `jobs.py`
takes it, to hand it to procrastinate, so a job deferred with `connection=conn` exists only if the caller's
transaction commits; a defer refused because one job waits already rolls back to a savepoint and the transaction
goes on.

`tests/test_no_raw_sql.py` reads `evo_agents/hub` and `tests/hub` and fails, naming the file and line, on a string
that holds SQL, on `psycopg.sql`, SQLAlchemy's `text` or `exec_driver_sql`, on `driver()` outside `jobs.py`, and on
any other reach for the raw psycopg connection outside `db.py`. Three places keep SQL for good, each for a reason no
query builder changes:

- the migrations 0001 to 0011, which have run as they are and are the record of how those databases were built;
- the `LISTEN` of `evo_agents/hub/server/listen.py`, which keeps a psycopg connection of its own in autocommit,
  because SQLAlchemy has no construct for `LISTEN`;
- `CREATE`, `ALTER` and `DROP` of a test's database and role in `tests/hub/pg.py`, and the `REASSIGN OWNED` that gives
  a copy of the migrated template to its own role, run by the superuser, where SQLAlchemy has no construct either.

When the test reports a finding, write the statement with Core on `tables.py`: a table the hub does not own (a
`pg_*` catalog, `procrastinate_jobs`) is described where it is read with a lightweight `sqlalchemy.table()`. A test
seeds and reads the database the same way, through `tests.hub.live.sql(db, statement)`, which runs a Core statement
on a sync engine as the database's owner and raises the driver's error. A change that only raw SQL can make adds
its place to the test's allowed lists (`ALLOWED_SQL`, `ALLOWED_PSYCOPG_SQL` or `ALLOWED_DRIVER`) in the same pull
request, with the reason in a comment next to it. Where SQLAlchemy lacks a keyword, a small construct of
`sqlalchemy.ext.compiler` adds it around a compiled Core statement, as `decisions.py` does for the `OVERRIDING SYSTEM
VALUE` of the insert that resumes a parked plan run with an id reserved beforehand, and `tests/hub/test_run_tables.py`
for `EXPLAIN` and `ANALYZE`.

A new migration starts from `tables.py`: change the table there, then let Alembic compare the metadata with a
scratch database that `evo-agents hub migrate` brought to head and write the revision, from a Python shell:

```python
from alembic import command
from sqlalchemy import create_engine
from evo_agents.hub.migrate import alembic_config

config = alembic_config()
with create_engine("postgresql+psycopg://user:password@localhost/db").connect() as conn:
    config.attributes["connection"] = conn
    command.revision(config, message="what changes", autogenerate=True, rev_id="0012")
```

Read the generated `versions/0012_*.py` before keeping it: autogenerate misses renames, compares neither CHECK
constraints nor triggers, and orders operations by table. Name the file `NNNN_name.py`, add what it cannot see with
Alembic's operations (`op.create_check_constraint(...)`, `op.create_index(...)`), and give the downgrade the same
care, then run `ruff format` on it. `tests/hub/test_schema_metadata.py` checks that the migrated schema and
`tables.py` agree.

The environment `evo_agents/hub/migrations/env.py` runs only through `evo_agents.hub.migrate`, which passes a
connection inside a transaction that holds the migration lock: the `alembic` command line and offline (`--sql`) mode
are refused. Autogenerate compares types and server defaults, and leaves out procrastinate's tables and those of core
plugins: the tables the hub's older revisions made (`evo_agents.hub.migrations.owned.PLUGIN_OWNED_TABLES`), the
tables of the installed core plugins' own metadata, and their version tables `alembic_version_<id>`. A revision
copies the names, kinds and bounds it checks from the code of its day and never imports them, so a later change of
the code takes a new revision.

## Deploying

GitHub Actions (`.github/workflows/images.yml`) builds two images. A push to a branch builds both and pushes
nothing; a `v*` tag pushes them to GHCR with the version as tag:

- `ghcr.io/maycuatroi1/evo-agents-hub:<version>`, from `deploy/hub/Dockerfile`: api, worker and the plugin host. It
  runs as a non-root user (the plugin host alone runs as root, section Isolated backends), serves on 8080, and its
  HEALTHCHECK calls `/v1/health/live`.
- `ghcr.io/maycuatroi1/evo-agents-hub-web:<version>`, from `web/Dockerfile`: the Next.js standalone server on 3000.
  `next build` fixes the `/v1` rewrite into the image, and the build argument `EVO_HUB_API_INTERNAL_URL` sets its
  target, `http://api:8080` by default. Build with `--build-arg EVO_HUB_API_INTERNAL_URL=<url>` for another address.

`deploy/hub/docker-compose.yml` builds the four services (api, worker, the plugin host `plugins`, and web) from the
checkout it is in and gives the images those names, tagged `EVO_HUB_VERSION`; `docker compose up` without `--build`
pulls that release from GHCR instead. Postgres is not in it: point `EVO_HUB_DSN` at a database the platform manages,
reachable on the Docker network `EVO_HUB_PLATFORM_NETWORK` (default `dokploy-network`). The volumes `api-cache` and
`worker-cache` are caches, and so is `kg-files`, which `evo-agents hub kg pack` writes again; deleting them loses
nothing. `plugins-cache` holds the code and the environments of the
isolated plugins, which the host places again, and each backend's own data directory, where a plugin may keep scratch state:
deleting it loses that scratch only, not the plugin's records (`docs/plugins.md`, Records), which are rows of Postgres. The fifth service, `gateway`, runs a pinned image it does not build, and its volume
`gateway-data` holds what the api reconciles into it, rebuilt when lost (section Model gateway). A hub for a client, from the same images with its own branding, publishers and plugins,
is in `docs/hub-deployment.md`, and so are the core plugins the image installs: those `deploy/hub/core-plugins.txt`
pins, from PyPI, and a hub's own, from the two build variables below. Set the variables in the platform's
environment, never in a committed file.
`deploy/hub/.env.example` lists them:

| Variable | Used by | Meaning |
| --- | --- | --- |
| `EVO_HUB_VERSION` | compose | image tag: a release's tag without the `v` to pull it, or a name such as `main` for images built from the checkout |
| `EVO_HUB_DSN` | api, worker | `postgresql://` URI of the hub database (required) |
| `EVO_HUB_ADMINS` | api | GitHub logins of hub admins, comma-separated |
| `EVO_HUB_GITHUB_CLIENT_ID` | api | the OAuth App's client id; without it nobody can sign in |
| `EVO_HUB_GITHUB_CLIENT_SECRET` | api | the OAuth App's secret, for web sign-in and the App check |
| `EVO_HUB_SESSION_SECRET` | api, worker | at least 32 random characters; signs session and CSRF values and keys the hashes of worker pairing codes, which answer 503 without it, and the split of the Curator's replay suites, which the worker's job builds only with it |
| `EVO_HUB_PUBLIC_URL` | api | the URL browsers use, such as `https://hub.example.org` |
| `EVO_HUB_OAUTH_CLIENTS` | api | optional: `HOST=SINK` pairs, comma-separated, of the OAuth clients that may connect to `/mcp` by a Client ID Metadata Document on that host and the sink their sessions read with, added to `claude.ai=claude-ai@anthropic` (section Connecting from claude.ai) |
| `EVO_HUB_S3_ENDPOINT`, `EVO_HUB_S3_BUCKET`, `EVO_HUB_S3_ACCESS_KEY_ID`, `EVO_HUB_S3_SECRET_ACCESS_KEY` | api, worker | the blob store, all four or none; for R2 the endpoint is `https://<account id>.r2.cloudflarestorage.com` |
| `EVO_HUB_S3_INTERNAL_ENDPOINT` | api, worker | optional: where the hub itself calls the same store, such as `http://seaweedfs:8333` on the platform's network when `EVO_HUB_S3_ENDPOINT` is a public hostname behind a proxy that caps a request's body (Cloudflare takes 100 MB); presigned URLs keep `EVO_HUB_S3_ENDPOINT`; set without the four, the hub does not start |
| `EVO_HUB_SENTRY_DSN` | api, worker | optional error reporting |
| `EVO_HUB_LOG_LEVEL` | api, worker | `DEBUG`, `INFO` (default), `WARNING` or `ERROR` |
| `EVO_HUB_LOG_DIR` | api, worker, worker-kg, deliver, plugins | where each service also writes its log lines to files, `/logs` on the compose volume; unset, stderr only (section Operations, Logs) |
| `EVO_HUB_LOG_SERVICE` | any | the directory under `EVO_HUB_LOG_DIR` a process writes to, one of `api`, `worker`, `worker-kg`, `deliver` and `plugins`; unset, the command names it (`hub serve` the api, `hub worker --queue kg` worker-kg) |
| `EVO_HUB_LOG_DAYS`, `EVO_HUB_LOG_MAX_BYTES` | api, worker, worker-kg, deliver, plugins | what each service keeps of its log files: files older than `14` days go, then the oldest past `2147483648` bytes (2 GiB) |
| `EVO_HUB_API_ROUTE_ALIAS` | compose | the api's name on the platform network, which the proxy's own route of `/v1` and `/mcp` names so it outlives a recreated api; default `evo-agents-hub-api`, one of its own for each hub on a host (`docs/hub-deployment.md`, section Deploys that drop no request) |
| `EVO_HUB_BLOB_CONCURRENCY` | api | uploads one process checks and copies in the blob store at once, every commit together; default `32`, at most `256` |
| `EVO_HUB_KG_KEEP_ARTIFACTS` | api, worker | newest graph files older builds uploaded that stay in the bucket, per project; older ones are deleted every hour; default `3`, at least `1` |
| `EVO_HUB_KG_UPLOAD_MAX_BYTES` | api | the largest archive (`.zip`, `.tar`, `.tar.gz`, `.tgz`) a writer may upload as a graph source with `evo-agents hub kg upload`, in bytes; default `21474836480` (20 GiB), at most 600 GiB |
| `EVO_HUB_KG_FILES_DIR` | api, worker, worker-kg | where the file of each project's graph head is (section Memories, skills and knowledge graphs); the image sets `/kg-files`, the compose volume `kg-files`; unset elsewhere, `<data dir>/kg-files` |
| `EVO_HUB_KG_WARM_BYTES` | api | the resident memory in bytes past which the warm after a start opens no more graph files; unset, it opens those of every project searched in the last 7 days, at most 16 |
| `EVO_HUB_KG_PROCESS` | api | `true` (default): a process of its own beside the api answers the kg_* reads from the same graph files, off the api's GIL; `false`: the api's threads answer them (section Memories, skills and knowledge graphs) |
| `EVO_HUB_RUN_LOG_DAYS` | worker | days the events of a finished run are kept before the daily pruning deletes them; default `30`, from `1` to `3650` |
| `EVO_HUB_AUDIT_DAYS` | worker | days an audit row is kept before the daily `hub.prune_audit` deletes it; default `365`, from `30` to `3650` |
| `EVO_HUB_TRANSCRIPT_DAYS` | api, worker | days a session's transcript is kept after its latest part before the daily `hub.prune_transcripts` deletes its content; default `365`, from `30` to `3650`; `GET .../transcripts/usage` says it |
| `EVO_HUB_SIGNAL_DAYS` | api, worker | days a signal is kept after it was measured before the daily `hub.prune_signals` deletes it; a batch item measured earlier is refused; default `400`, from `30` to `3650` (`docs/signals.md`) |
| `EVO_HUB_WORKER_SAMPLE_DAYS` | worker | days the samples of machines (one a machine, owner and minute) are kept before the daily `hub.prune_machine_samples` deletes them; default `7`, from `1` to `90` (`docs/workers.md`, Machines) |
| `EVO_HUB_POOL_MIN_SIZE`, `EVO_HUB_POOL_MAX_SIZE`, `EVO_HUB_POOL_TIMEOUT` | api, worker | the connection pool: its smallest and largest size and the seconds a request waits for a connection; defaults `1`, `10` and `10` |
| `EVO_HUB_HEARTBEAT_POOL_SIZE` | api | the largest size of the api's second pool, for the workers' heartbeats and claims alone (`POST /v1/worker/heartbeat` and `/claim`, the check of their token included); it waits `EVO_HUB_POOL_TIMEOUT` too; default `3`, at least `1`. Postgres must allow `EVO_HUB_POOL_MAX_SIZE` plus this for the api, beside the worker's pool |
| `EVO_HUB_RUN_LEASE_SECONDS` | api | how long a claim and each heartbeat of a worker daemon lease a run for before the reaper finds it lost; default `300`, from `5` to `3600`, and well above the daemon's heartbeat of 15 seconds (the end-to-end tests shorten it) |
| `EVO_HUB_DECISION_WAIT_SECONDS` | worker | how long a run waits for its owner's answer, holding its worker's slot, before the reaper parks it; default `600` (10 minutes), from `1` to `604800` (the end-to-end tests shorten it) |
| `EVO_HUB_SECRETS_KEY` | api, worker | 32 random bytes in base64url that seal the credentials of worker runs (`docs/credentials.md`); without it writing a secret answers 503 and runs get no lease. It is not in the database or its dumps |
| `EVO_HUB_GITHUB_APP_ID`, `EVO_HUB_GITHUB_APP_PRIVATE_KEY` | api, worker | the GitHub App that makes each run a token for its repos only: its ID or client ID, and its private key in PEM, where `\n` may stand for each line break; both or neither |
| `EVO_HUB_CURATOR_APP_ID`, `EVO_HUB_CURATOR_APP_PRIVATE_KEY` | api, worker | the Curator's own GitHub App, evo-agents-curator, as the two above: every run of the Curator gets its GitHub token from it alone, and the hub checks with it that each repo's ruleset keeps it off the default branch; both or neither, and without them no run of the Curator gets a GitHub token (`docs/curator.md`) |
| `EVO_HUB_TELEGRAM_BOT_TOKEN`, `EVO_HUB_TELEGRAM_WEBHOOK_SECRET` | api, worker | the hub's Telegram bot, as @BotFather gives its token, and the secret Telegram sends back with each update (1 to 256 characters of `A-Z`, `a-z`, `0-9`, `_`, `-`); without either the Telegram channel is off and the hub runs on (`docs/notifications.md`). `evo-agents hub admin telegram --set-webhook` then points the bot at `EVO_HUB_PUBLIC_URL/v1/telegram/webhook` |
| `EVO_HUB_VAPID_PRIVATE_KEY`, `EVO_HUB_VAPID_SUBJECT` | api, worker | the hub's VAPID key for Web Push, the private key of a P-256 key pair in base64url (the public key browsers subscribe with is derived from it), and the subject push services may write to, a `mailto:` or `https:` URL, `EVO_HUB_PUBLIC_URL` when unset; without the key Web Push is off, `GET /v1/push/config` says so and the rest of the notifications go on (`docs/notifications.md`) |
| `EVO_HUB_APNS_KEY_ID`, `EVO_HUB_APNS_TEAM_ID`, `EVO_HUB_APNS_PRIVATE_KEY` | api, worker | the APNs authentication key the hub signs its provider tokens with (ES256): its Key ID and its team's ID, 10 characters of `A-Z` and `0-9` each, and the `.p8` file, a P-256 key in PEM where `\n` may stand for each line break; a device brings its app's topic and its environment. Without all three APNs is off, `GET /v1/push/config` says so and the rest of the notifications go on (`docs/notifications.md`) |
| `EVO_HUB_FCM_SERVICE_ACCOUNT` | api, worker | the JSON key file of a Google service account that may send Firebase Cloud Messaging for the app's project, on one line or in base64; the hub takes an OAuth token with it for the HTTP v1 API. Unset, FCM is off, `GET /v1/push/config` says so and the rest of the notifications go on (`docs/notifications.md`) |
| `EVO_HUB_PLUGIN_PUBLISHERS` | api | the publishers whose signed plugin bundles the hub accepts: comma-separated `ID=sigstore:OWNER/REPO/.github/workflows/FILE.yml` (a GitHub Actions workflow that signs keyless with Sigstore) or `ID=ed25519:KEY` (a public key, 32 bytes in base64) entries, several for one id; unset trusts nobody and every bundle is refused (section Plugins) |
| `EVO_HUB_PLUGIN_CORE_PUBLISHERS` | api | the ids among those publishers whose plugins may be core plugins, comma-separated; each must be in `EVO_HUB_PLUGIN_PUBLISHERS` |
| `EVO_HUB_PLUGIN_PUBLISHERS_LOCKED` | api | `true` refuses every publisher signer a hub admin would trust from the market or a GitHub release, so the hub trusts only `EVO_HUB_PLUGIN_PUBLISHERS`; `false` by default (`docs/market.md`) |
| `EVO_HUB_MARKET_DEFAULT_SOURCE` | api | the operator's market, a GitHub `OWNER/REPO` whose `market.json` the hub lists and its admins cannot remove: `maycuatroi1/evo-agents-market` when unset, none when `none` (`docs/market.md`) |
| `EVO_HUB_SELLER_ID` | api, worker | the hub's id as a seller of plugins, the `sellers[].id` of the markets that list it (`docs/market.md`, Selling plugins); with the key below, the feature `seller` can issue licences |
| `EVO_HUB_SELLER_KEY` | api, worker | the Ed25519 key the seller signs licences with, 32 bytes in base64, which `evo-agents hub market seller-key` writes to a file; a secret, never printed. The market's index lists its public key and key id |
| `EVO_HUB_SELLER_PAYMENT_INSTRUCTIONS` | api, worker | what a buying hub is told to pay an order by, such as the seller's bank account, `\n` for a new line; the order number is the reference. Unset, a generic line |
| `EVO_HUB_SELLER_SIGNAL_PROJECT` | api, worker | the project the seller writes its signals `market.active_licenses` and `market.revenue_usd_month` to; unset, none |
| `EVO_HUB_PLUGIN_HOST_URL` | api, worker | where the api reaches the plugin host, such as `http://evo-agents-hub-plugins:8090`; with the token below, both or the api runs no isolated backend (section Isolated backends) |
| `EVO_HUB_PLUGIN_HOST_TOKEN` | api, worker, plugins | the secret the api and the plugin host share, at least 32 random characters, refused when it is a value an example showed; the `plugins` service takes it and nothing else of the hub's |
| `EVO_HUB_GATEWAY_SECRET` | api, gateway | the root secret of the model gateway, at least 32 random characters: the `gateway` service derives OmniRoute's secrets and dashboard password from it and the api signs in with the same password; unset, the gateway is off and the hub runs without it (section Model gateway). The worker does not get it |
| `EVO_HUB_GATEWAY_URL` | api | where the api reaches the gateway; empty is `http://evo-agents-hub-gateway:20128`, the service on its own network |
| `EVO_HUB_BROKER_URL` | api, worker, deliver | optional: the RabbitMQ the event bus runs on, `amqp://` or `amqps://`, such as `amqp://hub:<password>@evo-agents-hub-rabbitmq:5672/` with the compose profile `bus`; plugin events, notifications and wake-ups then go out within seconds of their commit instead of within a minute, and the jobs remain the fallback while it is down (section Event bus) |
| `EVO_HUB_REDIS_URL` | api, worker, deliver | optional: the Redis the cache and the shared rate limits use, `redis://`, `rediss://` or `unix://`, such as `redis://:<password>@evo-agents-hub-redis:6379/0` with the profile `bus`; unset, each process caches in its memory (section Cache) |
| `EVO_HUB_FORWARDED_ALLOW_IPS` | api | the reverse proxies whose `X-Forwarded-For` the api believes: IP addresses or networks, comma-separated, or `*`; unset keeps uvicorn's default, the loopback addresses (or its own `FORWARDED_ALLOW_IPS`) |
| `EVO_KG_EMBEDDINGS`, `OPENROUTER_API_KEY` | api, worker | where graph rows and `kg_search` queries are embedded: `openrouter` calls OpenRouter's embeddings API (`baai/bge-m3`, batches of 64, four requests at once) with the key and loads no model; empty uses the local `BAAI/bge-m3` on the worker's CPUs (docs/kg-semantic.md) |
| `EVO_HUB_API_MEMORY` | compose | memory of the `api` service, default `8g`: it maps the file of each project's graph and holds no copy of it, and a missing file is written by a `hub kg pack` process inside the same limit, which reads every row of that graph; over it the kernel kills the api or that process, and the api restarts |
| `EVO_HUB_WORKER_CPUS`, `EVO_HUB_WORKER_MEMORY` | compose | limits of `worker`, default `2` and `4g`; the CPUs are also each `worker-kg`'s |
| `EVO_HUB_WORKER_KG_REPLICAS` | compose | how many `worker-kg` run, each one graph build at a time, default `2`; `1` saves the memory a waiting replica keeps from its last build |
| `EVO_HUB_WORKER_KG_MEMORY` | compose | memory of each `worker-kg`, which run the graph builds, default `6g` (a large project's build peaked at about 4.7 GB) |
| `EVO_HUB_PLUGINS_CPUS`, `EVO_HUB_PLUGINS_MEMORY`, `EVO_HUB_PLUGINS_PIDS` | compose | limits of the `plugins` service, every backend together, default `1`, `2g` and `2048` |
| `EVO_HUB_GATEWAY_CPUS`, `EVO_HUB_GATEWAY_MEMORY` | compose | limits of the `gateway` service, default `1` and `1536m` |
| `EVO_HUB_GATEWAY_SUBNET` | compose | the subnet of the `gateway` network, default `10.231.128.0/28`, outside Docker's default address pools so the network is created on a host whose pools are all taken; change it when it overlaps a network of the host |
| `EVO_HUB_RABBITMQ_USER`, `EVO_HUB_RABBITMQ_PASSWORD`, `EVO_HUB_REDIS_PASSWORD`, `EVO_HUB_REDIS_MAXMEMORY` | compose | the profile `bus`: RabbitMQ's user (default `hub`) and password, Redis's password and its memory before it drops the least recently used keys (default `256mb`); `rabbitmq` and `redis` refuse to start without their password |
| `EVO_HUB_RABBITMQ_CPUS`, `EVO_HUB_RABBITMQ_MEMORY`, `EVO_HUB_REDIS_CPUS`, `EVO_HUB_REDIS_MEMORY`, `EVO_HUB_DELIVER_CPUS`, `EVO_HUB_DELIVER_MEMORY` | compose | limits of the profile `bus`'s services, default `1` CPU each and `1g`, `512m` and `1g` |
| `EVO_HUB_EXTRA_CORE_PLUGINS` | build | a hub's own core plugins, beside those `deploy/hub/core-plugins.txt` pins: requirements `name==version --hash=sha256:<64 hex>` separated by spaces or line breaks, every dependency the image lacks among them; a build argument, never a variable of a service (`docs/hub-deployment.md`, section Core plugins in the image) |
| `EVO_HUB_CORE_PLUGIN_INDEX_URL` | build | the index those come from, one or more URLs separated by spaces, a credential in the URL if it wants one; it reaches the build as the secret `core_plugin_index` alone, and no layer of the image keeps it; unset is PyPI |
| `EVO_HUB_API_INTERNAL_URL` | web | where the web server reaches the api, default `http://evo-agents-hub-api:8080` (the api's network alias) |
| `EVO_HUB_WEB_TIME_ZONE` | web, api, worker | time zone of dates rendered on the server, default `Asia/Ho_Chi_Minh`; also the time zone of a member's quiet hours and summary push until they choose one (`docs/notifications.md`) |
| `EVO_HUB_WEB_DEFAULT_LOCALE` | web | the language of a browser that has not picked one in the user menu: `en` (the default) or `vi` |
| `EVO_HUB_PLATFORM_NETWORK` | compose | the external network the database is on |

The compose file passes api and worker every variable `evo_agents/hub/config/core.py` reads, an empty value being unset,
so the platform's environment reaches each one. It leaves out `EVO_HUB_HOST`, `EVO_HUB_PORT` and `EVO_HUB_DATA_DIR`,
which the image sets, and `EVO_HUB_GITHUB_URL`, `EVO_HUB_GITHUB_API_URL`, `EVO_HUB_GITHUB_TIMEOUT` and
`EVO_HUB_TELEGRAM_API_URL`, which only tests change. `tests/hub/test_compose.py` fails when the configuration reads a
variable that the compose file or `deploy/hub/.env.example` lacks, and prints the lines to add; a variable left out on
purpose goes in its `NOT_PASSED` with the reason. A missing or malformed variable stops the process with a log line
naming it.

The reverse proxy routes the public domain: `/v1`, `/mcp` and `/.well-known/oauth-*` (the OAuth metadata that section
Connecting from claude.ai describes) to the api on port 8080, everything else to the web on port 3000. `EVO_HUB_PUBLIC_URL` must be that domain, because the web sign-in callback, the `/mcp` host check and the
web terminal's Origin check all use it. The `/v1` rule also carries the web terminal's two websockets, so the proxy
must pass a websocket upgrade there (Traefik does without more configuration). A stack without a proxy serves them
through the web's `/v1` rewrite instead, since Next.js standalone forwards the upgrade to the api
(`web/e2e/terminal.spec.ts` checks it).

The api sees the proxy's address as the client's unless `EVO_HUB_FORWARDED_ALLOW_IPS` lists the proxy. The limit on
refused pairing codes counts per client address, so behind a proxy that is not listed, 10 wrong codes from anyone hold
every join for 10 minutes. List the address or network the proxy reaches the api from, as `docker inspect` shows it on
the shared network, and nothing wider: a listed address can claim any client address in `X-Forwarded-For`, and `*`
lets every client do that. The default trusts nobody new.

### Model gateway

The `gateway` service runs OmniRoute, pinned by digest to the version the model catalog was generated from
(`GATEWAY_VERSION` in `evo_agents/hub/model/catalog.py`, the client in `evo_agents/hub/server/gateway/client/omniroute.py`).
Only the api calls it. It publishes no port and has no domain, so neither its dashboard nor its management API is on
the internet, and it sits on the network `gateway` alone, which the api joins: it has no route to Postgres (the
platform's network) nor to web. `EVO_HUB_GATEWAY_SECRET` turns it on. The service derives from it OmniRoute's JWT
secret, API key secret, storage key and dashboard password (each the HMAC-SHA256 of `evo-hub-gateway/<label>` under
the root secret, in hex) and the api derives the same password, signs in with it and keeps the session in memory, so
no credential is copied by hand and none is stored by the hub. Without the secret the service exits at once, the hub
runs as before, and whatever needs the gateway says it is not configured. Every request needs a gateway key, request
logs are off, and each key the hub makes is noLog: the gateway keeps no prompt or response body.

The hub is the source of truth (`evo_agents/hub/server/gateway/service/sync.py`). When the api starts, shortly after each write
of a provider account and every minute, it makes each live provider account a connection of the gateway, named
`evo-<secret id>-<fingerprint>`: of the catalog's provider at the account's base URL, or of a provider node of its own
for a custom endpoint. The key is opened in the api's memory only and sent to the gateway alone. A paused or expired
account's connection is inactive; a deleted account's connection, and every connection or node the hub does not know,
is deleted. A lost `gateway-data` volume is therefore rebuilt on the next round; changing the root secret needs that
volume dropped, since the old volume keeps the old password and storage key. `GET /v1/health` reports `gateway`: `ok`,
`off` without the secret, or `error`, which fails the check, when the gateway does not answer.

### Deploying main

`.github/workflows/deploy.yml` deploys every push to main, with no `ci` run first: `ci` runs on a v* tag only. The
platform (Dokploy) holds the compose file from the git branch `main` with `EVO_HUB_VERSION=main`, and builds the three
images there with `docker compose up -d --build`; no image of main goes through GHCR. The job:

1. stops when main has moved past its commit, since the platform clones main as it is and the run of the newer push
   deploys it;
2. reads the schema the hub runs from `/v1/health`, fails when this commit does not know it, and runs the platform's
   Postgres backup first when the newest file under `evo_agents/hub/migrations/versions/` is another revision, or
   when the hub does not answer, since api and worker migrate as they start. It also fails when `disk_free_gb` of
   `/v1/health` is under 10: a build that fills the drive takes Postgres, and the hub with it, down;
3. asks the platform to deploy, waits for the deployment to end `done`, then for `/v1/health` to report `status` ok
   and this commit's schema. A deployment that ends in an error is asked for once more.
   Whatever the outcome, it then has the platform drop Docker's build cache, about 4 GB a build, so the next build
   starts without one;
4. moves the tag `nightly` to this commit once `/v1/health` confirmed it: its job `nightly` calls
   `.github/workflows/nightly.yml` with the commit, writes the tag with the repository's token, and holds no secret of
   `production`. The hub reads the tag every minute, so idle workers follow the deployment. A run that stopped at step 1, or failed, leaves `nightly` where it is.

No service waits for the api to be healthy (`depends_on` with `service_started`). Compose stops the old containers
first, so a wait that fails leaves the new ones created and never started, and `restart: unless-stopped` restarts only a
container that ran. Started beside an api that is down, each one restarts until Postgres and the api are back.

`.github/workflows/hub-health.yml` reads `/v1/health` from GitHub every 30 minutes, since a hub that is down tells
nobody. Its run fails when the status is not ok for about 8 minutes, or when `disk_free_gb` is under 15; GitHub mails
a failed scheduled run to whoever last changed the schedule, if their notification settings allow it. It reads the
repository variable `EVO_HUB_URL` and is skipped without it.

The environment `production` of the repository, open to main only, holds the secret `DOKPLOY_API_KEY` and the
variables `DOKPLOY_URL`, `DOKPLOY_COMPOSE_ID`, `DOKPLOY_BACKUP_ID` and `EVO_HUB_URL`. A run of the workflow by hand
(`workflow_dispatch`) deploys main again. `/v1/health` reports the version of the last release on main, not the
commit: the Dokploy deployment names it, with the commit's message as title and `Commit: <sha>` as description.

### Running the stack locally

`deploy/hub/docker-compose.dev.yml` adds, on top of the production file, which builds the images from this checkout,
Postgres 16, moto as the S3 store, and a one-off service that creates the bucket. `deploy/hub/.env.example` works with it as
it is:

```sh
docker compose -f deploy/hub/docker-compose.yml -f deploy/hub/docker-compose.dev.yml \
  --env-file deploy/hub/.env.example up -d --build
curl -fsS localhost:8080/v1/health        # {"status": "ok", "db": "ok", "r2": "ok", ...}
open http://localhost:3000
docker compose -f deploy/hub/docker-compose.yml -f deploy/hub/docker-compose.dev.yml down -v
```

Only the api (8080) and the web (3000) get host ports, on 127.0.0.1; `EVO_HUB_DEV_API_PORT` and
`EVO_HUB_DEV_WEB_PORT` move them. Postgres and moto stay inside the stack, so presigned URLs (`http://moto:5000/...`)
work only from containers: to push skills or graphs from this machine, use the Playwright stack in `web/README.md`.
Sign-in needs a GitHub OAuth App of your own; fill in the three sign-in variables in a copy of the file.

## Operations

**Migrations.** The api and the worker migrate the database when they start. Whoever starts first takes a Postgres
advisory lock and applies every pending revision in one transaction (0298 commits before and after the two index
changes Postgres runs outside a transaction); the other tries the lock again, with no transaction open, until it takes
it, finds the schema current, and changes nothing. `evo-agents hub migrate --dsn "$EVO_HUB_DSN"` does the same on its own, for example before switching
traffic to a new release. A database at a revision the running code does not know, written by a newer release, is
refused before anything runs, so going back to an older release means restoring a backup taken before the upgrade.

**Backup.** Postgres holds every piece of state, so a backup is a dump of the database plus a copy of the bucket's
`blobs/` prefix. The records of the isolated plugins (`plugin_records`, `docs/plugins.md`, Records) are in the dump; the
volume `plugins-cache` is only a cache of code and environments, and needs no backup for them:

```sh
pg_dump --format=custom --no-owner --file hub-$(date +%Y%m%d).dump "$EVO_HUB_DSN"
rclone copy r2:<bucket>/blobs backup:<bucket>/blobs    # any S3-capable copy tool works
```

Dump first, then copy the bucket, with a copy that never deletes from the backup (`rclone copy`, not `rclone sync`).
Blobs never change, and the only ones the hub deletes are artifacts of old graphs, so a bucket copy taken after the
dump holds every blob the dump refers to, as long as no prune ran in between: the hourly prune runs at minute 31. Skip
`uploads/` (transient) and the cache volumes.

The dump holds the secrets of worker runs sealed, and never `EVO_HUB_SECRETS_KEY`. Keep the key in the operator's
secret store, apart from the dumps: a dump restored without it keeps every secret sealed, so their owners set them
again, and a dump and the key together open every secret.

In a live database every hash that `blobs`, `skill_versions`, `kg_builds.artifact_sha256` and `kg_ingests.log_sha256`
name has its object in the bucket, prunes included: a prune drops the references in one transaction, then deletes the
objects. `blob_deletions` lists the blobs being deleted, which are not references. A restore check that compares an
older dump with today's bucket can find graph files pruned since the dump. The graph itself is in the dump, in the
hub's tables, so the `kg_*` tools of a restored project answer from it; `evo-agents hub kg build --project P` builds it
again from the run logs, which are never deleted.

**Restore.** Stop the api and the worker. Restore the dump into an empty database with `pg_restore --no-owner
--dbname "$EVO_HUB_DSN" hub-<date>.dump`, copy `blobs/` back into the bucket if it was lost, and start the services
with a release at least as new as the one that wrote the dump. A newer release migrates the restored database
forward. The caches fill again on their own. The job queue is part of the dump, so builds that were queued run, and
the recovery job fails and queues again any build that was running when the dump was taken.

**Health.** `GET /v1/health` reports the package version, the schema revision, `db`, `r2` and `gateway`. It answers
503 and lists the failed component when Postgres, the bucket or a configured model gateway does not answer within 3
seconds; a hub without the S3 variables reports `r2: unconfigured`, one without `EVO_HUB_GATEWAY_SECRET` reports
`gateway: off`, and both stay healthy. `GET /v1/health/live` only says the process serves requests.
`GET /v1/health/ready`, without sign-in, says whether the api takes traffic (`evo_agents.hub.server.readiness`): 503
with `status: starting` until it migrated, opened its pools and warmed its graphs (section Memories, skills and
knowledge graphs, the warm after a start), then 200 with `status: ready`, which it keeps through an outage of Postgres
or R2, since it reads neither. It answers 503 with `status: draining` again only once drained: `docker kill --signal
USR1 <container>` from the host, or the process stopping. Draining changes nothing else; the api answers every request
until it stops, while the proxy, which routes only to a healthy container, sends new ones elsewhere. `kg_warmed` and
`kg_pending` count the projects whose graph files the warm opened and those it has yet to open. The compose file's healthcheck of the api
probes the ready route, with a `start_period` of 300 s for the start and the warm: an R2 outage must not get the api
marked unhealthy while it still answers from its cache. Point uptime monitoring at `/v1/health`.

**Logs.** The api and the worker write JSON lines to stderr. The api writes one access line per request, with its
id, the name of the route that took it (`route`, null when none did) and without the query string, and one line per
MCP tool call with its name and outcome but not its arguments.
Tokens, worker pairing codes, DSN passwords, S3 keys and presigned signatures are masked before a line is written, and
so is everything after the plugin's id in a webhook's path, where its secret can be: `/v1/hooks/<plugin>/***`.
With `EVO_HUB_LOG_DIR` set, the api, worker, worker-kg, deliver and plugins services write the same lines to files
under `<dir>/<service>/` as well, one file per process (`<host>-<pid>-<time>.log`), so the lines of a container
outlive it on the volume. A file ends at 64 MB or at the end of its UTC day; each service keeps 14 days of files and
at most 2 GiB (`EVO_HUB_LOG_DAYS`, `EVO_HUB_LOG_MAX_BYTES`), the oldest deleted first. A file that cannot be written,
on a full disk say, never stops a process: its lines go to stderr only for five minutes, then it tries again. A hub
admin reads them with `evo-agents hub admin logs --service S [--since 72h] [--grep TEXT] [--limit N] [--json]`, or
`GET /v1/admin/logs` with the same parameters: the newest lines (1,000 by default, at most 10,000) written within
`since` (at most `14d`), oldest first, with `truncated` true when older ones were left out. Each line is masked
again on its way out, and `grep` is matched, in any case, against the masked line. Each read adds a `logs.read`
audit row naming the service, the window and the text searched for; a member gets 403.
Set `EVO_HUB_SENTRY_DSN` to also send errors to Sentry; an event carries no request body, query string, cookie or
local variable and goes through the same masking.

**Upgrades.** Set `EVO_HUB_VERSION` to the new release, pull, and recreate the services; the api migrates on start.
Take a backup first when the release notes mention a migration.

## Hub browser identity

`/v1/projects/{p}/browser-identities` lists, creates and deletes the identities of a project (owner `member`, `project` or
`agent`), `POST .../{id}/default` sets the default identity of an agent profile, and `POST .../{id}/login` queues a login
session. A worker's owner signs one in without a run through `POST /v1/worker/browser-identities/login` and
`PUT /v1/worker/browser-identities/{id}/profile`. See [docs/browser.md](browser.md).

## KG init runs

`evo-agents hub kg init --project P` asks the Curator to configure the project's knowledge graph from its data profile
(`--all` for a hub admin, `--status [--json]` for the runs, `--decide FILE --run N` for the Curator's own decision).
The routes are `POST /v1/kg/{project}/init` (201 for a new run, 200 for the one in flight, writer role), `GET` on the
same path, `POST /v1/kg/{project}/init/{run}/decision` and, for an admin, `POST /v1/admin/kg-init`. A run is also queued
at the first successful build of a project with a knowledge config and when the profile moved far from the last run's.
It is a review run with lens `kg_init` on the default agent pool, under the charter's review cost cap. See
[docs/kg.md](kg.md), "The kg_init run".
