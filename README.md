# evo-creative-workspace

Independent creative workspace for the evo-agents hub: a private web app for creative and marketing teams who sign in
without a GitHub account. The hub issues the app's session through the `app-session` exchange, and the app calls the
hub only through the endpoints listed in `contracts/hub-seam.json`.

## What is here

Next.js App Router (TypeScript, Tailwind) with the agentic design system: a vertical rail (Home, Threads, Crew, Video,
Curator, Graph, Library), dark theme by default and a light one, Vietnamese by default and English, both remembered per
person; laid out for 1440, 840 and 390 px. Colour tokens live in `src/lib/design/tokens.ts`, the catalogs in
`src/lib/i18n/`, the shared blocks in `src/components/ui/`.

- `src/lib/tenant`, `src/middleware.ts`: organizations. A control plane (`CONTROL_DATABASE_URL`, `drizzle-control/`)
  holds their directory; each has its own database, bucket, hub app and data key, and a request's organization comes
  from its host. Two modes: SaaS, where people sign up on the root domain and a platform admin approves them in the
  console, each organization at `<slug>.<root domain>`; and a private installation of one organization
  (`WORKSPACE_SINGLE_ORG`), served on the root domain with no sign-up and no console. `pnpm org:import` brings a
  deployment of one organization in, its data, hub logins and grants kept.
- `src/app/api/auth/*`: each organization's own sign-in on Better Auth: email and password with TOTP, invitations, and
  the OIDC or SAML connection its admin sets (or `WORKSPACE_SSO=dev` with `NODE_ENV` development or test). The
  Same-Origin BFF trades the person for a hub session at `POST /v1/auth/app-session` with the organization's hub app;
  the hub token stays server-side, sealed.
- `src/app/api/hub/[...path]`: allow-listed proxy to the hub as the signed-in person; writes need the app's own Origin.
- `src/app/api/stream/{chat,run}/[id]`: pipes the hub's SSE streams to the browser.
- `src/app/api/webhooks/hub`: receives the hub's Outbound Webhooks, checks the HMAC-SHA256 signature and timestamp.
- `src/db`: Drizzle PostgreSQL schema; every table under a brand space carries `space_id`, access goes through `space_members`.
  `pnpm db:generate` writes the SQL to `drizzle/`.
- `src/lib/dam`, `src/app/api/dam`: S3/R2 presigned multipart uploads and presigned downloads; media goes between the
  browser and the bucket, never through the app or the hub, and a download honours HTTP `Range`.
- `src/lib/presets`, `presets/`: the preset loader. `src/` holds no customer data; brands, banned terms, teams and P.O.P
  prompts live in a preset directory. `presets/popplife-msb/` (three bank brands) and `presets/real-estate-sample/` (one fictional real-estate brand) are the bundled presets. `pnpm seed popplife-msb` or `pnpm seed real-estate-sample` loads one.

Copy `.env.example` to `.env` and fill it. Check: `pnpm lint && pnpm typecheck && pnpm test -- --run`. Two parts
of the run need more and are skipped without it: `TEST_DATABASE_URL` (a PostgreSQL server the test may create a
scratch database on) runs `tests/review-races.test.ts`, and `HUB_CONTRACT` (the file `evo-agents hub contract print`
writes) checks `contracts/hub-seam.json` against the hub's OpenAPI in `tests/hub-seam.test.ts`.

## The creative desk

`/create` lists a brand space's campaigns; `/create/[id]` is the desk of one campaign: one of the seven SOP flows
(`src/lib/create/flow.ts`) run through the six C.R.E.A.T.E steps, Context, Research, Empathy, Angle, Translate and
Execute.

- **The 28/35 gate.** At Angle the team scores seven criteria from 1 to 5. Until a complete scorecard totals at least
  28 of 35, Translate and Execute are locked: the desk shows the reason, and the server refuses a save, a dispatch or
  a new version of those steps with 423.
- **Prompt composer and DLP.** Nothing leaves without the hub's DLP policy for the space's hub project
  (`POST /v1/projects/{p}/dlp/inspect`). "Check DLP" shows the rule kinds it masks or blocks and the masked text;
  "Send" (`POST /api/campaigns/[id]/dispatch`) inspects again on the server, answers 422 with the findings on a
  block, and otherwise sends the masked text to a hub task run (`POST /v1/projects/{p}/task-runs`, as the signed-in
  person) or to a media connector, as a governed call. A space with no hub project sends nothing.
- **Connectors** (`src/lib/connectors`, the admin's Connectors screen at `/connectors`). One registry by capability.
  Language models (OpenAI, Claude, Gemini, DeepSeek, Qwen, Kimi, GLM) run through the hub's model gateway: the app
  reads the hub's model catalog and the models a project may run (`GET /v1/model-catalog`,
  `GET /v1/projects/{p}/runnable-models`), the provider accounts and their keys stay on the hub
  (`evo-agents hub provider-account`), and the Routing table writes each crew agent's model allowlist. Image, video,
  voice and the aggregators are adapters in the app, one per provider API: Adobe Firefly, OpenAI gpt-image, Google
  Imagen and Gemini image, FLUX, Google Veo, Runway, Kling, Luma, ElevenLabs, FPT.AI TTS, Viettel AI TTS, fal.ai and
  Replicate. Their keys are sealed with AES-256-GCM under the organization's own key, itself wrapped by
  `PLATFORM_MASTER_KEY`, never sent to a page and never logged. Each connector carries its processing region, prompt retention and training terms, IP indemnity, and IT,
  Legal (and, for DeepSeek, Qwen, Kimi and GLM, region) approvals with a review-by date: with a key and no approval
  every call is refused. A connector is on per brand space, with a monthly cap per connector and per agent task; a
  cap or a provider error moves the call to the route's fallback, and the reason goes into the campaign thread's
  events. For language models the caps are soft: a model past its cap is tried after the others, and still runs
  when no other model of the route is left. Every call is inspected by the project's DLP policy first. Long jobs (video, long voice) are polled by the
  worker or called back by the provider, the result is uploaded to the bucket as an asset, and progress goes into
  the thread's AG-UI stream. Without a key a connector runs in sandbox mode: a deterministic stand-in that calls
  nothing.
- **Artboard.** Translate and Execute show the SOP's formats (KV 16:9, Social 4:5, Storyboard 9:16, PR copy), a 15%
  legal safe grid, review pins at (x, y) in basis points of the artboard or at a time of the storyboard video, and
  versions. Undo marks the head version of a format reverted; nothing is deleted.

## Brand brain, P.O.P library, review, Curator and dashboard

- **Brand brain** (`/brand-brain`, `src/lib/brain`): the five layers of a brand space, its layer-2 banned terms and
  layer-5 leadership standards (`requires`, `forbids`, `max_words`, `min_words`), edited by the Creative Director and
  the CMO. Any text can be checked against it (`POST /api/spaces/[slug]/brain/check`). The brain syncs both ways with
  the hub's knowledge graph through the hub document `brand-brain-<space>` of the space's hub project
  (`/v1/x/docs/{project}/documents/{slug}`); a push carries the base version, so an edit made on the hub is never
  overwritten, and a change on both sides asks which one wins. When the hub refuses the session on that route, the
  sync answers "unavailable" with the route named and the brain stays here.
- **P.O.P library** (`/prompts`, `src/lib/pop`): Purpose, Organization context, Prompt detail. A template is a slug
  with versions; an edit writes the next version. Search folds case and accents, filters by SOP and team and pages
  25 at a time; "Use" counts a reuse and copies the composed prompt.
- **Review** (`/review`, `src/lib/review`): the seven gates (brief, Angle score, banned terms, leadership standards,
  DLP, every format delivered, every pin resolved) on the live versions, then the sign-off by Team lead, Creative
  Director and CMO, in that order and each by a different person. A request for changes returns the campaign; a new
  version opens the next round and puts an approved or returned campaign back in review. The DLP gate reads the
  hub's last inspection of the live versions' text: a signature, or "Run the DLP check", asks the hub again, and a
  view of the page asks nothing.
- **Brand locks and rules** (`/rules`, `src/lib/rules`): locks (logo, palette, type), rules (safe area, banned
  content) and banned claims of a space, each written in plain words, Vietnamese or English, with the assets it keeps.
  Brand Guardian turns the words into checks as a hub task run (`/v1/projects/{p}/task-runs`), or in a sandbox when
  the space has no hub project, and dry-runs them on the 20 latest versions. A rule binds only once a Creative
  Director approves it. An active rule's violation fails the banned-terms gate and names the rule, so a violating
  version cannot pass sign-off; image checks are governed connector calls. A governed call whose prompt, image or
  input assets carry a locked asset is refused before the DLP step (`locked_asset`). The library filters by kind,
  scope, block or warn, status and blocks in the last 30 days.
- **Curator** (`/curator`, `src/lib/curator`): a crew agent (profile `<space>-curator`, made by `pnpm crew:sync`)
  that reads the space's history each cycle: review pins, return reasons, and the crew threads' events (people's
  messages to agents, brain checks that flagged an output, DLP blocks, outputs the approval sent back). It groups what
  repeats into findings with a count, the agents involved and up to three quotes. Each quote goes through the hub
  project's DLP inspection and links back to its thread, and the hub's history search
  (`/v1/projects/{p}/curator/history/search`) adds hits from the project's runs and chats. The proposal is a diff of
  the brand brain (banned terms, layer 5), the next P.O.P template versions and the agents' instructions on the hub.
  It replays on the returned deliverables, as a hub task run under the Curator's profile after the DLP inspection, or
  in a local sandbox when the space has no hub project, and shows the numbers before and after. A Creative Director
  approves, rejects, or asks for another fix (agents' instructions next, then templates alone). The approval writes
  the brain, the templates and the agents' instructions in one transaction: a hub refusal puts back what it changed
  and nothing is written. The undo takes back what the approval wrote and keeps any edit made since. "Kept as is" per
  agent over 14 days comes from the threads: outputs the approval kept against outputs a redo sent back.
- **Executive dashboard** (`/dashboard`, `src/lib/dashboard`): time to first concept, first-round approval, template
  reuse and the outsourcing saving estimated from the preset's `costs.json`, each this week against the space's first
  week; the same per team; SLA readiness from `/api/health`; the hub's DLP block counts.
- **Video** (`/video`, `src/lib/video`, `src/components/video`): the cut of a campaign with the crew. Chat ("tell the
  crew what to change, at which second"), a preview in 9:16, 1:1 or 16:9, and a timeline of shots, captions,
  voice-over and a music bed ducked under the voice, with a playhead, seek by shot and notes pinned by second. The
  shot panel shows the agent and connector that made a shot, its prompt as the DLP policy masked it, and its
  versions. The Visual agent generates, extends and replaces shots through a video connector and the Producer reads
  the captions through the voice connector, each prompt after the hub's DLP inspection. Export MP4 hands the cut to
  the `render` service (`render/server.ts`, ffmpeg), which reads and writes the bucket on presigned URLs; the MP4
  becomes a new asset of the space.
- **Skills for the crew** (`/skills`, `src/lib/skills`, `src/components/skills`): Agent Skills the crew may use.
  A source is a Git repository pinned to a tag or a commit (an https host on `SKILL_GIT_HOSTS`, comma separated;
  GitHub, GitLab and Codeberg when unset) or an uploaded `.tar.gz` or `.zip` for a network without outbound access.
  Compliance reviews each skill: it refuses scripts, binaries, outbound tools and credential requests, strips what
  breaks the workspace rules, and adds `.agents/product-marketing.md`, `.agents/brand.md` and
  `references/workspace-rules.md` from the brand brain and the rules. The evals run on the hub, graded by
  `SKILL_GRADER_MODEL` (the hub's default when unset); a skill goes on only when its score reaches
  `SKILL_EVAL_THRESHOLD` (0.8 when unset). A skill that is on is published to the space's hub project and named in
  the skill axis of each crew agent it is assigned to. A newer upstream tag stays pinned until its diff is reviewed
  and its evals pass. The authoring tab drafts a skill (by the Curator, from the review history, or blank), tries it
  on a brief, sends it to Compliance and the evals, and a Creative Director approves it. The thread names the skill
  an agent read.
- **Events**: `GET /api/spaces/[slug]/events` streams the hub's webhook events of the space's own hub project, with
  their ids only.

## Deploying

`Dockerfile` builds the app (Next.js standalone), a `tools` image that runs the migrations (`pnpm org:import` in a
private installation, `pnpm migrate --control` and `--all-orgs` in SaaS) and the preset seed, and a `render` image
(Node and a digest-pinned static ffmpeg) for the MP4 export. `deploy/docker-compose.vpc.yml` runs them as a private
installation with PostgreSQL and MinIO; `docs/ops-handover.md` is the operator's guide to both modes: platform secrets,
wildcard DNS and DNS-01 certificates, Mailgun, the SaaS worker, and the upgrade of a deployment of one organization.

## Contract with the hub

`contracts/hub-seam.json` lists the hub endpoints the app consumes, as the hub's OpenAPI names them. The seam
`creative-hub-v1` in the evo-agents-harness repository checks that each of them still exists in the hub's OpenAPI.
