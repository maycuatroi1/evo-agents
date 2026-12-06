# syntax=docker/dockerfile:1.7
# The hub's Python image: `evo-agents hub serve` (the api, the default command), `evo-agents hub worker` (the worker)
# and `evo-agents hub plugin-host` (the plugins service, as root with four capabilities, its volume at /plugins), same
# image, their own commands in docker-compose.yml. /logs holds a directory per service for their log files
# (EVO_HUB_LOG_DIR, evo_agents.hub.log_files), which a new volume takes over with their owners: hub's own, and
# /logs/plugins root's, which the plugins service writes without CAP_DAC_OVERRIDE, group hub so the api reads it.
# Build it from the repository root:
#
#   docker build -f deploy/hub/Dockerfile -t evo-agents-hub:local .
#
# Only pyproject.toml, uv.lock, README.md, LICENSE, MANIFEST.in, evo_agents/ and deploy/hub/core-plugins.txt reach the
# build (Dockerfile.dockerignore). The base image and uv's are pinned by tag and digest; bump both together.
#
# The dependencies are the versions uv.lock holds, each against its hash: a new release on PyPI changes the image only
# once uv.lock names it (docs/hub-deployment.md, section Dependencies from uv.lock).
#
# Core plugins (docs/hub-deployment.md, section Core plugins in the image) go into the same virtualenv: those pinned
# in deploy/hub/core-plugins.txt, from PyPI, then a hub's own, the requirements of the build argument
# EVO_HUB_EXTRA_CORE_PLUGINS, from the index the optional build secret core_plugin_index names, else PyPI:
#
#   docker build -f deploy/hub/Dockerfile --build-arg EVO_HUB_EXTRA_CORE_PLUGINS="lumen-relay==1.0.0 --hash=sha256:..." \
#     --secret id=core_plugin_index,env=EVO_HUB_CORE_PLUGIN_INDEX_URL -t evo-agents-hub:local .

ARG PYTHON_IMAGE=python:3.12.15-slim-trixie@sha256:29113dcae7aad06daa8e95260fa09f27d62be33b9687ea3774f771d601a02256
ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.12.24@sha256:3af4716e991d6956a41e573eab705d0ee08500cd829ed30293eb8472f372c65a

FROM ${UV_IMAGE} AS uv

FROM ${PYTHON_IMAGE} AS build
ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1
RUN python -m venv /opt/venv
WORKDIR /src
COPY pyproject.toml uv.lock README.md LICENSE MANIFEST.in ./
COPY evo_agents ./evo_agents
# uv exports the dependencies of the extras from uv.lock as it is (--frozen: no resolve), with their hashes, and pip
# installs exactly those (--require-hashes, --no-deps), then evo-ak itself without its dependencies. uv stays in this
# stage. A wheel, not an editable install: the runtime stage gets the virtualenv and nothing of /src. entities: the
# client of an OpenAI-compatible endpoint the entities step of a build calls (strategy multi-hop-api, evo_agents.kg.entities).
RUN --mount=from=uv,source=/uv,target=/usr/local/bin/uv \
    uv export --frozen --no-emit-project --no-dev --format requirements.txt \
      --extra hub-server --extra graphify --extra semantic --extra ingest --extra entities > /tmp/locked.txt \
    && /opt/venv/bin/pip install --no-deps --require-hashes -r /tmp/locked.txt \
    && /opt/venv/bin/pip install --no-deps . \
    && /opt/venv/bin/evo-agents --version
# pip installs exactly the lines evo_agents.plugins.core_install wrote (--no-deps), each wheel against its hash, and
# never builds a source distribution. -I keeps /src off the path: the helper is the installed one. The pin of a new
# release lands minutes after its upload, and PyPI's simple index can lag that long (three hub deploys failed on
# "No matching distribution" on 2026-11-26), so pip tries again every 30 s for up to 10 minutes before the build fails.
COPY deploy/hub/core-plugins.txt /tmp/core-plugins.txt
RUN /opt/venv/bin/python -I -m evo_agents.plugins.core_install pinned /tmp/core-plugins.txt > /tmp/pinned.txt \
    && if [ -s /tmp/pinned.txt ]; then \
         for attempt in $(seq 1 20); do \
           /opt/venv/bin/pip install --no-deps --require-hashes --only-binary=:all: --no-cache-dir \
             --index-url https://pypi.org/simple -r /tmp/pinned.txt && break; \
           [ "$attempt" -lt 20 ] || exit 1; \
           echo "core plugins not on the index yet, attempt $attempt of 20; again in 30 s"; sleep 30; \
         done; \
       fi
# The secret's URLs, which may hold a credential, live in its tmpfs and in the environment of the one pip command,
# never in a file of a layer; the argument's requirements are no secret (`docker history` of this stage shows them).
# pip check finds a dependency the requirements left out; check fails the build when a core plugin does not load.
ARG EVO_HUB_EXTRA_CORE_PLUGINS=""
RUN --mount=type=secret,id=core_plugin_index,required=false \
    set -e; \
    if [ -n "$EVO_HUB_EXTRA_CORE_PLUGINS" ]; then \
      /opt/venv/bin/python -I -m evo_agents.plugins.core_install extra /tmp/core-plugins.txt > /tmp/extra.txt; \
      /opt/venv/bin/python -I -m evo_agents.plugins.core_install index; \
      if [ -s /tmp/extra.txt ]; then \
        set -f; set -- $(cat /run/secrets/core_plugin_index 2>/dev/null || true); set +f; \
        first="${1:-https://pypi.org/simple}"; [ "$#" -eq 0 ] || shift; \
        PIP_INDEX_URL="$first" PIP_EXTRA_INDEX_URL="$*" \
          /opt/venv/bin/pip install --no-deps --require-hashes --only-binary=:all: -r /tmp/extra.txt; \
      fi; \
    fi; \
    /opt/venv/bin/pip check; \
    /opt/venv/bin/python -I -m evo_agents.plugins.core_install check

FROM ${PYTHON_IMAGE}
LABEL org.opencontainers.image.title="evo-agents-hub" \
      org.opencontainers.image.description="evo-agents hub: API server and background worker" \
      org.opencontainers.image.source="https://github.com/maycuatroi1/evo-agents" \
      org.opencontainers.image.licenses="MIT"
ENV PATH=/opt/venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    EVO_HUB_DATA_DIR=/cache \
    EVO_HUB_KG_FILES_DIR=/kg-files \
    EVO_KG_MODEL_DIR=/models
RUN groupadd --system --gid 10001 hub \
    && useradd --system --uid 10001 --gid hub --home-dir /home/hub --create-home --shell /usr/sbin/nologin hub \
    && install -d -o hub -g hub -m 0750 /cache \
    && install -d -o hub -g hub -m 0750 /models \
    && install -d -o hub -g hub -m 0750 /kg-files \
    && install -d -o root -g root -m 0755 /plugins \
    && install -d -o hub -g hub -m 0755 /logs \
    && install -d -o hub -g hub -m 0750 /logs/api /logs/worker /logs/worker-kg /logs/deliver \
    && install -d -o root -g hub -m 2750 /logs/plugins
COPY --from=build /opt/venv /opt/venv
# The commit the image is built from, for /v1/health (commit, behind_nightly; evo_agents.hub.nightly), late so that a
# new commit rebuilds no layer above: a build that knows it passes it (--build-arg EVO_HUB_COMMIT=$(git rev-parse
# HEAD)); one that does not, as Dokploy's build from source, gets it from git's HEAD in the context, which
# head_commit.py writes to /etc/evo-hub-commit (nothing without .git, and the hub then compares its package version
# with nightly's instead).
ARG EVO_HUB_COMMIT=""
ENV EVO_HUB_COMMIT=${EVO_HUB_COMMIT}
RUN --mount=type=bind,target=/src python -I /src/deploy/hub/head_commit.py /src /etc/evo-hub-commit
USER hub:hub
WORKDIR /home/hub
EXPOSE 8080
# Liveness only: /v1/health/live answers while the process serves requests. /v1/health also asks Postgres and R2,
# and an R2 outage must not get the api restarted while it still answers kg_* from its cache.
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/v1/health/live', timeout=4)"]
CMD ["evo-agents", "hub", "serve", "--host", "0.0.0.0", "--port", "8080", "--data-dir", "/cache"]
