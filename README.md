# evo-creative-workspace

Independent creative workspace for the evo-agents hub: a private web app for creative and marketing teams who sign in
without a GitHub account. The hub issues the app's session through the `app-session` exchange, and the app calls the
hub only through the endpoints listed in `contracts/hub-seam.json`.

## What is here

Next.js App Router (TypeScript, Tailwind) with a Light Studio shell: two-level sidebar toggled by Cmd+B (Ctrl+B),
floating segmented control, laid out for 1440 px and 840 px.

- `src/app/api/auth/*`: enterprise sign-in (OpenID Connect, or `WORKSPACE_SSO=dev` with `NODE_ENV` development or test), then the Same-Origin
  BFF trades the person for a hub session at `POST /v1/auth/app-session`. The hub token stays in a sealed httpOnly cookie.
- `src/app/api/hub/[...path]`: allow-listed proxy to the hub as the signed-in person; writes need the app's own Origin.
- `src/app/api/stream/{chat,run}/[id]`: pipes the hub's SSE streams to the browser.
- `src/app/api/webhooks/hub`: receives the hub's Outbound Webhooks, checks the HMAC-SHA256 signature and timestamp.
- `src/db`: Drizzle PostgreSQL schema; every table under a brand space carries `space_id`, access goes through `space_members`.
  `pnpm db:generate` writes the SQL to `drizzle/`.
- `src/lib/dam`, `src/app/api/dam`: S3/R2 presigned multipart uploads and presigned downloads; media goes between the
  browser and the bucket, never through the app or the hub, and a download honours HTTP `Range`.
- `src/lib/presets`, `presets/`: the preset loader. `src/` holds no customer data; brands, banned terms, teams and P.O.P
  prompts live in a preset directory. `presets/popplife-msb/` is the bundled sample. `pnpm seed popplife-msb` loads it.

Copy `.env.example` to `.env` and fill it. Check: `pnpm lint && pnpm typecheck && pnpm test -- --run`.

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
  person) or to an AI connector. A space with no hub project sends nothing.
- **AI connectors** (`src/lib/ai`): ChatGPT, Claude, Perplexity (text), Midjourney, Firefly (image), Kling, Runway
  (video), ElevenLabs (voice). A connector is live when `AI_GATEWAY_URL` and its key `AI_KEY_<ID>` are set, and posts
  `{provider, capability, prompt}` to `<AI_GATEWAY_URL>/v1/generate`, which answers `{text, url}`. Without them it runs
  in sandbox mode: a deterministic stand-in that calls nothing.
- **Artboard.** Translate and Execute show the SOP's formats (KV 16:9, Social 4:5, Storyboard 9:16, PR copy), a 15%
  legal safe grid, review pins at (x, y) in basis points of the artboard or at a time of the storyboard video, and
  versions. Undo marks the head version of a format reverted; nothing is deleted.

Not built yet: the brand brain and P.O.P library screens, the seven gates and three-tier approvals, the Curator loop,
the dashboard and the VPC packaging (step 9 of the plan).


## Contract with the hub

`contracts/hub-seam.json` lists the hub endpoints the app consumes, as the hub's OpenAPI names them. The seam
`creative-hub-v1` in the evo-agents-harness repository checks that each of them still exists in the hub's OpenAPI.
