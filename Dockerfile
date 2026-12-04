# syntax=docker/dockerfile:1
# Three images from one build: "app" runs the Next.js standalone server; "tools" runs the migrations and the preset seed;
# "render" runs the MP4 export service (ffmpeg behind a small job queue, see render/server.ts).

FROM node:22-alpine AS base
RUN corepack enable && corepack prepare pnpm@11.22.0 --activate
WORKDIR /src

FROM base AS deps
COPY package.json pnpm-lock.yaml pnpm-workspace.yaml ./
RUN pnpm install --frozen-lockfile

FROM deps AS build
COPY . .
ENV NEXT_TELEMETRY_DISABLED=1
RUN pnpm build

# Migrations and seed: the full dependencies, the SQL under drizzle/ and drizzle-control/, and the preset directories.
# A private installation (WORKSPACE_SINGLE_ORG) runs pnpm org:import, which migrates the control plane and its one
# organization; SaaS migrates the control plane and every organization.
FROM deps AS tools
COPY . .
ENV NODE_ENV=production
CMD ["sh", "-c", "if [ -n \"$WORKSPACE_SINGLE_ORG\" ]; then pnpm org:import; else pnpm migrate --control && pnpm migrate --all-orgs; fi && if [ -n \"$PRESET\" ]; then pnpm seed \"$PRESET\"; fi"]

FROM node:22-alpine AS app
WORKDIR /app
ENV NODE_ENV=production NEXT_TELEMETRY_DISABLED=1 HOSTNAME=0.0.0.0 PORT=3000
# git: a Git source of skills is cloned at its pinned tag or commit (src/lib/skills/git.ts).
RUN apk add --no-cache git && addgroup -S app && adduser -S app -G app
COPY --from=build --chown=app:app /src/.next/standalone ./
COPY --from=build --chown=app:app /src/.next/static ./.next/static
# Approving a sign-up provisions the organization from this container: migrateDatabase (src/lib/tenant/provision-env.ts)
# reads drizzle/ under the working directory, and drizzle-control/ ships with it for the same reason. Approval reads
# presets/saas/ (src/lib/platform/approve.ts) and a crew reads its preset (src/lib/crew/campaign.ts) there too: paths
# the standalone build's file tracing is not relied on to find.
COPY --from=build --chown=app:app /src/drizzle ./drizzle
COPY --from=build --chown=app:app /src/drizzle-control ./drizzle-control
COPY --from=build --chown=app:app /src/presets ./presets
USER app
EXPOSE 3000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD node -e "fetch('http://127.0.0.1:3000/api/health?live').then(r=>process.exit(r.ok?0:1)).catch(()=>process.exit(1))"
CMD ["node", "server.js"]

# A static ffmpeg build, pinned by digest: the render service runs exactly this binary.
FROM mwader/static-ffmpeg:8.0.1@sha256:252705ff88532fa338e7065c21792756552f8fe7c212f84bc503d3c340689594 AS ffmpeg

# The render service: Node runs its TypeScript directly (type stripping), with no dependency to install. It reads the
# clips and writes the MP4 on presigned bucket addresses; nothing of the app's code or secrets beyond its token is in it.
FROM node:22-alpine@sha256:1314fb30ec37592d5845e5a160d522c0e680972aa534549940b8d73bde88481a AS render
WORKDIR /srv
ENV NODE_ENV=production PORT=8080 FFMPEG=/usr/local/bin/ffmpeg RENDER_FONT=/usr/share/fonts/dejavu/DejaVuSans.ttf RENDER_WORKDIR=/work
RUN apk add --no-cache font-dejavu && addgroup -S render && adduser -S render -G render && mkdir -p /work && chown render:render /work
COPY --from=ffmpeg /ffmpeg /ffprobe /usr/local/bin/
COPY render/server.ts ./render/server.ts
COPY src/lib/render/engine.ts ./src/lib/render/engine.ts
COPY src/lib/hmac.ts ./src/lib/hmac.ts
RUN printf '{"type":"module","private":true}\n' > package.json && chmod -R a+rX,go-w /srv
USER render
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD node -e "fetch('http://127.0.0.1:8080/health').then(r=>process.exit(r.ok?0:1)).catch(()=>process.exit(1))"
CMD ["node", "render/server.ts"]
