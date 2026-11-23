# evo-creative-workspace

Independent creative workspace for the evo-agents hub: a private web app for creative and marketing teams who sign in
without a GitHub account. The hub issues the app's session through the `app-session` exchange, and the app calls the
hub only through the endpoints listed in `contracts/hub-seam.json`.

## What is here

Next.js App Router (TypeScript, Tailwind) with a Light Studio shell: two-level sidebar toggled by Cmd+B (Ctrl+B),
floating segmented control, laid out for 1440 px and 840 px.

- `src/app/api/auth/*`: enterprise sign-in (OpenID Connect, or `WORKSPACE_SSO=dev` outside production), then the Same-Origin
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

Not built yet: the C.R.E.A.T.E flow and its gates, the DLP inspector, AI connectors, the approvals, the Curator loop and the
dashboard (later steps of the plan). The shell's pages link to routes those steps add.


## Contract with the hub

`contracts/hub-seam.json` lists the hub endpoints the app consumes, as the hub's OpenAPI names them. The seam
`creative-hub-v1` in the evo-agents-harness repository checks that each of them still exists in the hub's OpenAPI.
