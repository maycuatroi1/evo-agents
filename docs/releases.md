# The daily release

A project on the hub can have a daily release. Once a day, at a local time its admins set (06:00 in Asia/Ho_Chi_Minh by
default), the hub checks without any model whether the code that makes the package changed between the newest release
tag and the commit of the tag `nightly`. When it did, an agent on a worker the hub picks cuts the next version on a
branch, and the hub merges that branch and tags the merge commit. The hub then follows the tag's `release.yml` until its
job `publish` puts the version on PyPI; its job `github-release` then makes the tag's GitHub Release with notes GitHub
generates from the merged pull requests, and the same wheel and sdist. A red CI is fixed forward with the next patch, as
often as it takes, with no cost cap. The cycle stops and asks its owner what next when the same test fails at two tags
in a row, a run fails, the CI overruns, or a fix shows signs of test hacking.

No GitHub Actions cron and no model credential in GitHub's secrets are involved: the hub's job runner makes the check,
a member's worker runs the agent, and the hub's GitHub App, never the agent, merges and tags.

| Part | Where |
| --- | --- |
| the schedule, the check, the cycle | `evo_agents/hub/releases/core.py`, `evo_agents/hub/server/releases/service/check.py`, `evo_agents/hub/server/releases/service/github.py` |
| the range, the version rule, the prompts, the refusals | `evo_agents/hub/releases/runs.py`, `evo_agents/hub/server/releases/service/claims.py` |
| landing: pull request, merge, tag; the branches a refused landing left | `evo_agents/hub/server/releases/service/land.py`, `evo_agents/hub/server/releases/service/settle.py` |
| following the CI, failures, infrastructure, stop causes | `evo_agents/hub/releases/ci.py`, `evo_agents/hub/server/releases/service/watch.py`, `evo_agents/hub/server/releases/service/actions.py` |
| stopping, the owner's decision and its answer | `evo_agents/hub/server/releases/service/cycles.py`, `evo_agents/hub/server/releases/service/answer.py` |
| the routes and the command line | `evo_agents/hub/server/releases/` (its routes, service, repository and models), `evo_agents/hub/cli/curator/release.py` |
| the run on the machine | `evo_agents/worker/runner/release.py`, `evo_agents/worker/gitops.py` (`check_push`) |
| the web's Releases page | `web/src/components/releases/`, `web/DESIGN.md` |
| the tables (schema 0067) | `evo_agents/hub/tables/areas/release.py`: `release_schedules`, `release_cycles`, `release_runs`, `release_tags`, `release_checks` |

## One cycle

1. **The check.** Each minute the job `hub.release_schedules` of the hub's worker looks for schedules whose local time
   came. The day's check reads the newest tag the schedule's pattern matches and the commit of its target ref, and
   compares the two trees under the packaging paths. A change opens a cycle and queues its first run, of kind
   `release` in mode `cut`.
2. **The cut.** A worker of the schedule's owner, or one shared with them, claims the run. Its agent picks the version by the rule below, writes
   one `Decision:` line, runs `scripts/bump_version.py`, looks in the range for three faults that fail only on macOS
   and Windows, and commits. The daemon pushes the branch `release/<version>`, and nothing else.
3. **The landing.** The hub opens the pull request of that branch into the default branch, checks it, merges it with a
   merge commit at the commit the run pushed, and tags that merge commit `v<version>`, all with its GitHub App.
4. **The CI.** The hub follows the run of `release.yml` for the tag through the Actions API.
5. **Published.** The workflow succeeded, its jobs `publish` and `github-release` included: the cycle is `published`,
   and its owner gets a notice of kind `release`, on the web and on their linked channels such as Telegram, with the
   version, the workflow run and `https://pypi.org/project/evo-ak/<version>/`.
6. **Red.** The hub reads the failed jobs and the end of their logs. A fault of the infrastructure alone gets the
   failed jobs run again once. Anything else queues a run in mode `fix`, which cuts the next patch with the fix on
   `release/<patch>`; the hub lands and tags it as in 3, and follows the new tag. The red tag stays as it is.
7. **Stopped.** On a stop cause (below) the cycle stops, the hub posts a thread in the project's triage chat and asks
   the owner a decision: go on, close the cycle, or pause the schedule.

## The schedule

A project has at most one release schedule. It is apart from the Curator: the night shift's schedules, charter, pause,
resume and circuit breaker never touch it, and pausing the release never touches the night shift.

| Key | Default | What it is |
| --- | --- | --- |
| `repo` | the project's only repo on GitHub | the repo to release, one of the project's |
| `at`, `timezone` | `06:00`, `Asia/Ho_Chi_Minh` | the local time of the daily check; the zone must be one Postgres knows |
| `target_ref` | `nightly` | the ref whose commit a release ships: a tag, then a branch, of that name |
| `tag_pattern` | `v*` | the release tags: a literal prefix, then `*`; the newest is the highest `X.Y.Z` after the prefix, pre-releases ignored |
| `workflow` | `release.yml` | the workflow file that tests and publishes a tag |
| `paths` (`--path`) | `evo_agents/`, `plugins/`, `web/`, `.claude-plugin/`, `pyproject.toml`, `uv.lock` | the packaging paths, 1 to 50; an entry ending in `/` is a directory |
| `check_command` (`--check`) | none | the release check: one line of at most 500 characters that the cut and fix runs run in their worktree before they commit (see [The run on the worker](#the-run-on-the-worker)); `--check ""` drops it |
| `pretag_workflow` (`--pretag-workflow FILE`) | none | the workflow file, such as `ci.yml`, that must pass on `release/<version>` before the hub tags it (see [The CI before the tag](#the-ci-before-the-tag)); it needs the trigger `workflow_dispatch`; `--pretag-workflow ""` drops it |

Only an admin of the project sets it, and the admin who set it last is its **owner**: the runs of its cycles are
dispatched as that member, through `dispatched_via` `release`, and pinned to no worker. Any worker of the owner, or one
shared with them, takes them when it has a checkout of the repo and its daemon says it runs release runs; a worker that
takes only runs dispatched from the web passes them over. A project has at most one release run active at a time. The
check records the outcome `owner`, and the hub lands nothing, once the owner no longer holds the admin role on the
project.

## The daily check

The job runs every minute, one pass at a time. A schedule whose local time came in the last 60 minutes and has no
check of that local day yet gets one, so a hub that was down at 06:00 still checks if it is back before 07:00. The
scheduled check of a day is kept once, under a unique index on the day: a second pass of the job, or a hub that
restarted, finds it and does nothing. A check that failed (outcome `error`) is tried again on the next minutes, 3 times
in all that day.

The check looks at its gates first and reads nothing of GitHub when one closes: the schedule is paused, a cycle of the
schedule is still `open` or `stopped`, or the owner lost the admin role. Otherwise it reads, with the workers' App, the
tags and the target ref (one `ls-refs` of git's HTTP protocol), the CI of the newest tag, and the whole trees of the two
commits. A file whose only change is its executable mode does not count. Then, under the schedule's row lock, it looks
at the gates again and records the check:

| Outcome | When |
| --- | --- |
| `opened` | a packaging path changed, or the newest tag's CI is red: a cycle opened and its first run queued |
| `unchanged` | no packaging path changed since the newest tag, whose CI is not red |
| `busy` | a cycle of the schedule is open or stopped |
| `paused` | the schedule is paused |
| `owner` | the owner no longer holds the admin role on the project |
| `error` | the check could not read what it compares: GitHub did not answer, the App is not installed, no tag matches |

When the newest tag's CI is red (its run of the workflow completed, did not publish, and a job of it failed), whoever
made the tag, the cycle starts with a fix run of that tag even when no packaging path changed. A CI the hub cannot read
counts as not red, and the check's reason says why (`actions_permission: ...`).

When it opens a cycle, the check also reads the range of the release once and keeps it on the cycle (`span`): the
commits from the tag to the target as GitHub compares them (at most 250), the pull requests their merge commits name
("Merge pull request #N from owner/branch", or "(#N)" for a squash), and the migrations the target's tree adds under
`evo_agents/hub/migrations/versions/`. The claim builds the prompt from it without calling GitHub. When the comparison
fails, the cycle still opens, and the prompt tells the agent to read the range with git.

`evo-agents hub release run` makes a check now, through the same gates, recorded as a manual check. A day may hold any
number of them.

## The version rule

The version moves one step from the newest tag's:

- the next minor (`X.Y+1.0`) when the range adds a migration under `evo_agents/hub/migrations/versions/` or merges a
  pull request from a branch `feat/...`;
- the next patch (`X.Y.Z+1`) otherwise, and always for a fix run;
- never a new major.

The prompt names the version the hub's reading suggests and asks the agent to check it against git. The agent writes
one line that starts with `Decision:` and says the version and why; the hub puts that line, with nothing GitHub acts on
(no keyword that closes an issue, no mention), into the pull request's body.

Before it merges, the hub refuses the branch when the version is not `X.Y.Z`, changes the major, is not greater than
the version `evo_agents/__init__.py` names on the default branch, is neither its next patch nor its next minor, has a
tag already, or is not what `evo_agents/__init__.py` names on the branch (the bump did not run). A refusal stops the
cycle with the reason.

## The run on the worker

A release run is a headless Claude Code run that asks nobody anything. Its cap is 120 minutes of agent time, with a
timeout 5 minutes longer and no cost cap, and it is tried once: a run the hub lost fails, and the cycle decides what
comes next.

The daemon starts the worktree at the commit the claim names (a cut: the target's commit; a fix: the red tag's commit)
on a branch of the run, `evo-run/<run>/<folder>`. The prompt of a cut names the range, the version rule, the bump and
three faults to look for in the range's diff:

- a test module that imports SQLAlchemy or psycopg at its top without `pytest.importorskip` before it;
- a file written with `write_text`, or `open` in text mode, without `newline="\n"`, whose bytes a test compares: on
  Windows its lines end in CRLF;
- a `sqlite3` connection that is never closed: Windows keeps its file locked.

A fix's prompt names the red tag, the next patch and what the hub read of the failure, and forbids deleting a test,
skipping one other than with `pytest.importorskip` or a skip on one platform with its reason, and making an assert
always true.

When the schedule has a release check, both prompts add one step before the commit: run it from the worktree's root as
`RELEASE_BASE_TAG=<base tag> <command>`, the variable naming the cycle's base tag (the newest release tag when the
cycle opened, the same for its fix runs; empty for a release with no tag before it), fix what it reports, run it again
until it passes, and commit what it changed or regenerated before writing `.evo-run/result.json`. The command decides
how it uses the variable, for example `python scripts/check.py --base "$RELEASE_BASE_TAG"`. A schedule without a
check keeps the prompts as above. `evo-agents hub release status` prints the check on its `pre-check` line.

The agent commits on the run's branch and writes `version`, `decision` and `summary` in `.evo-run/result.json`. When it
ends, the daemon commits what it left, pushes HEAD to `release/<version>`, never a default branch, never a tag and
never forced (`gitops.check_push` refuses every other ref for kind `release`), and tells the hub
(`POST /v1/worker/runs/{id}/release/branch`). A result with no version, no commit beyond the start, or a push the hub
does not take fails the run.

The run is guarded as a run of the Curator is: its agent gets no credential helper and no lease that pushes; only the
daemon's own git uses the token the hub leased (`docs/credentials.md`, "Which leases a run gets").

## Landing

The job's pass lands each release run that is done, pushed its branch and belongs to an open cycle. When the schedule
has a pre-tag workflow, the branch's CI must pass first ([The CI before the tag](#the-ci-before-the-tag)). One token of the
workers' App for that repo alone, with contents and pull requests write, serves the whole landing and is revoked after
it. The hub:

1. reads the version on the default branch's tip and on the run's commit, and the release tags, and refuses as above;
2. opens the pull request "Release X.Y.Z" of `release/<version>` into the default branch, or finds the one open;
3. reads its files for signs of test hacking (`release_ci.release_signs`). It never merges a change that adds a skip or
   xfail, other than `pytest.importorskip` and a skip on one platform with `reason=`, or an assert made always true
   (`release_ci.stopping`): such a pull request stays open and the cycle stops (cause `hacking`). A test or an
   assertion removed or rewritten lands, flagged: a comment on the pull request, a line in the run's log and a notice
   of kind release (event `flagged`) to the cycle's owner. A fix forward mostly brings a test the default branch left
   behind up to the code it tests: the nine fixes that sign refused from 2026-11-15 to 2026-11-25 were each such a
   change, merged by hand after a person read it;
4. merges it with a merge commit at the run's commit alone, so GitHub refuses once the branch moved;
5. makes the lightweight tag `v<version>` on the merge commit (`POST .../git/refs`), audited as `release.tag`.

Each part is saved as it is done, so a pass that GitHub failed goes on from there. GitHub failing counts one try; 5
passes in a row are a retry of the cycle (see [Retries before a stop](#retries-before-a-stop)): the tries start again.
Once the cycle's 2 retries of kind `github` are used up, 5 more mark the run failed and stop the cycle (cause `github`).
A refusal stops it at once (cause `refused`).

### Branches a refused landing left

A refused landing leaves `release/<version>` on origin, and a fix run of the same red tag picks the same version, so its
push of that branch would be refused as no fast-forward (the run would fail `push_conflict`). Before the checks, each
pass settles the runs the hub refused or failed to land, that made no tag, and whose cycle is open or stopped
(`releases.service.settle.settle_releases`), once a pass per run:

- **A person merged its pull request** into the default branch, whose head is the commit the run pushed: the hub adopts
  it. It tags the merge commit `v<version>` (or finds the tag there already), keeps the run as tagged with that merge
  commit, writes the cycle's `release_tags` row for the run, and audits `release.tag`, as for a landing of its own. The
  guard against test hacking judges the hub's own merge only; a person's merge is theirs to decide. A tag on another
  commit is left alone. A stopped cycle stays stopped: its owner's `continue` makes the hub follow the new tag's CI.
- **Nobody merged it** and the cycle is open again (its owner chose `continue`): the hub closes the branch's open pull
  requests and deletes the branch, when the branch still holds the commit the run pushed, so the new fix run pushes its
  own `release/<version>`. A stopped cycle keeps the branch and its pull request for a person to read, and a branch
  that moved is never touched.

The owner's `continue` queues no run while such a branch holds the cycle (`releases.service.cycles.held_by`): a person may merge
the refused pull request as they answer, and a fix run queued at that moment pushed the same `release/0.73.4` again
and failed `push_conflict` (cycle #41, run #12580). The next pass settles the branch first: a merge by hand is tagged
and its CI followed; a branch cleared, or found gone, lets the hub make the cycle's next move then
(`releases.service.cycles.go_on`); a branch a person moved stops the cycle again (cause `refused`), saying to merge its pull
request or delete it.

The same pass frees a branch that a run's push found taken. The worker's push of `release/<version>` refused as no
fast-forward fails the run `push_conflict` (runs #9130, #9319, #10645: origin held the branch of an earlier run). While
the cycle has a retry of kind `push_conflict` left, it stays open, and the pass reads the branch on GitHub: gone, the
hub queues the run again; holding the commit a release run of the project pushed and left there (no tag made of it,
its landing refused or failed, or that run failed or was cancelled), the hub closes the branch's open pull requests at
that commit, deletes the branch and queues the run again. A branch at any other commit is a person's: the cycle stops
(cause `refused`) and the branch stays as it is. The hub never forces a push. A fix of a release branch before its
tag pushes onto the branch of the run it fixes, so its conflict stops the cycle at once.

A fix run leaves `.github/workflows/` alone: the hub's App may not push a workflow (run #11468 failed `push_declined`),
and its prompt says so. A test whose only fault is a runner slower than its bound on elapsed time goes under the pytest
marker `wall_clock`, which the release gate leaves out and the ci job `wall-clock` reports without failing.

## The CI before the tag

A schedule with a pre-tag workflow (`--pretag-workflow ci.yml`) gets no tag until that workflow passed on the release
branch. Once a cut or fix run pushed `release/<version>` and ended done, the landing pass dispatches the workflow on the
branch with the workers' App (`POST .../actions/workflows/{file}/dispatches`, actions write) and follows its run, event
`workflow_dispatch`, at the commit the run pushed, as it follows the CI of a tag:

- **Passed**: the run concluded `success`. The same pass opens the pull request, merges it and tags the merge, as in
  [Landing](#landing). `release.yml` still runs `ci.yml` at the tag before it publishes to PyPI.
- **Infrastructure**: the failed jobs run again once, as for a tag.
- **Fix**: any other failure queues a fix run of the same branch. It starts at the commit the branch holds, keeps the
  version (no bump, no tag was made), commits its fix on top and pushes the same `release/<version>` as a fast-forward;
  the hub refuses (422) its push of another version. The run it fixes waits to land no more, and the fix run's branch is
  dispatched and followed in its turn. One test id red on the branch before and after a fix stops the cycle
  (`same_test`).
- **Timeout**: no run 30 minutes after the dispatch is a retry of the cycle: the next pass dispatches the workflow
  again. Once the 2 retries of kind `no_run` are used up, or for a run going over 3 hours, the cycle stops
  (`timeout`); a run that ended cancelled or red with no failed job, or GitHub refusing the dispatch (a workflow
  without `workflow_dispatch`), stops it too (`ci`).

An installation that grants no Actions write stops the cycle at the dispatch (cause `ci`) with the problem
`actions_permission`, and the owner gets one notice of kind `release`. `hub release status` shows the CI of the
candidate on its run's line. The owner's `continue` dispatches the workflow again from now, or queues the fix of a red
branch. A schedule without a pre-tag workflow lands as before, the tag's CI alone.

## The audit gate

`release.yml` runs `audit.yml` beside `ci.yml` at a v* tag, and builds the wheel only once both pass; `images.yml`
pushes the hub's images only after the same audit. A red audit publishes nothing. It runs on no pull request and no
push to main.

- **Python**: `uv lock --check`, then `pip-audit` over `uv export --frozen --all-extras` with hashes, every extra a
  user of the wheel may install and the five the hub's image installs. Any known advisory fails.
- **Web**: `pnpm audit --prod --audit-level=critical` in `web/`. A critical advisory fails; the high ones show as
  annotations of the run and fail nothing.
- **Accepted advisories**: `.github/audit-ignore.txt`, one line per advisory, its id (`GHSA-...`, `PYSEC-...` or
  `CVE-...`), the date it expires and the reason. `scripts/audit_gate.py` reads it for both checks. A line past its
  date, or without a date or a reason, fails the audit: fix the dependency or renew the line with why.

```text
GHSA-xxxx-xxxx-xxxx 2027-01-31 lumen-parser: no release fixes it yet; the hub never parses untrusted input with it
```

Run it by hand on any branch with `gh workflow run audit.yml --ref <branch>`, or locally:

```sh
python scripts/audit_gate.py check
uv export --frozen --all-extras --no-emit-project --no-dev -o locked.txt
uvx pip-audit -r locked.txt --require-hashes --disable-pip $(python scripts/audit_gate.py pip-args)
(cd web && pnpm audit --prod --audit-level=critical --json > ../web-audit.json; python ../scripts/audit_gate.py web ../web-audit.json)
```

A red audit at a tag is fixed forward like a red CI: move the dependency in `uv.lock` or `web/pnpm-lock.yaml`
(`docs/hub-deployment.md`, section Dependencies from uv.lock) and cut the next patch release.

## Following the CI

The hub reads the runs of the schedule's workflow for the tag's commit, pushed as that tag, then the jobs of the run's
latest attempt. It reads the Actions API rather than check runs, because other workflows (images, deploy) run on the
same commits with jobs of the same names. Only the newest tag a cycle follows is watched.

- **Passed**: the run concluded `success` and its job `publish` succeeded. The cycle is published.
- **Failed**: the hub reads up to 8 failed jobs and the last 64 KiB of each log. It takes the ids of the tests that
  failed (pytest's `FAILED` and `ERROR` node ids, the failed tests of Playwright's summary), else the job's name and
  the step that failed.
  A gate job such as `ci-ok`, whose log names no test and prints the result of each job it needs, is red whenever
  another job is: its id and log count only when every failed job is a gate, so it neither stops a cycle as the same
  test at two tags nor hides a fault of the infrastructure.
- **Infrastructure**: when every failed job's log matches a rule (the runner lost, the network while installing, PyPI
  answering 5xx) and names no test, the hub runs the failed jobs again, once, and waits for the new attempt.
- **Fix**: any other failure queues a fix run with what the hub read, unless a stop cause holds.
- **Timeout**: no run of the workflow 30 minutes after the hub began to follow the tag is a retry of the cycle: the
  hub follows the tag again from now. Once the 2 retries of kind `no_run` are used up, or for a run going over 3 hours
  from the later of its start and the follow, the cycle stops (cause `timeout`). A run that ended cancelled, or red
  with no failed job, stops it too (cause `ci`).

A tag a person pushes while a cycle is open becomes the tag the cycle follows, when its version is greater than every
tag the cycle follows and its base tag.

## Retries before a stop

A cause the hub can answer itself does not stop the cycle at once. The hub retries it, 2 times per kind in one cycle
(`release_ci.AUTO_RETRIES`, counted in `release_cycles.retries`), and says each retry in the cycle's thread of the
project's triage chat (the thread its last stop or retry opened, else a new one):

| Kind | Cause | What the hub does again |
| --- | --- | --- |
| `lost` | a run of the cycle lost its worker or its lease (`lease_lost`, `worker_stopped`) | queues the run again, in its mode, of the same red tag or branch |
| `push_conflict` | origin refused the push of `release/<version>`: the branch moved on | frees the branch an earlier release run left, then queues the run again ([above](#branches-a-refused-landing-left)) |
| `github` | GitHub failed 5 passes in a row while the hub landed a run | lands it again, 5 more passes |
| `no_run` | no run of the workflow 30 minutes after the tag, or after the dispatch before the tag | follows the tag again from now, or dispatches the pre-tag workflow again |

Once a kind has used its retries, the next such cause stops the cycle with the cause below, and the stop's thread
lists the retries made. A cause that needs a person (`hacking`, `same_test`, a branch a person moved, a refusal, a CI
the hub cannot read such as `actions_permission`) stops it at once. Release run #13581 (cycle #44) is the case that asked for this: its worker stopped extending the lease, and
the cycle waited on its owner's `continue` to queue the same run again.

## When a cycle stops

| Cause | When |
| --- | --- |
| `run_failed` | a run of the cycle failed of a cause the hub does not retry, or after 2 retries of a run that lost its worker or whose push was refused |
| `run_cancelled` | a run of the cycle was cancelled while the schedule was not paused |
| `refused` | the hub refused to land a run, a run ended done without its branch, or a person moved the branch a refused landing left or a run's push found taken |
| `github` | GitHub failed 5 passes in a row while the hub landed a run, after 2 retries of that |
| `hacking` | a run's change adds a skip or an assert made always true (other signs land flagged) |
| `budget` | what was left of the cycle's cap was under 0.01 USD; only cycles from before schema 0176, which dropped the cap |
| `same_test` | one test id failed at two tags in a row of the cycle, or on a release branch before and after its fix |
| `timeout` | no workflow run in 30 minutes after 2 retries of that, or one over 3 hours, for a tag or a release branch |
| `ci` | the workflow ended in a way no fix answers: cancelled, or red with no failed job; or the hub could not dispatch the pre-tag workflow |

A stopped cycle moves no further and no check opens another cycle while it is there, until its owner answers, a
newer tag supersedes it, or its decision is gone (below). The hub posts a thread in the
project's triage chat with the cause, the tags with their workflow runs, the runs and the cost, and asks the owner a
decision of category `release` on the cycle's last run, with three options:

| Option | What the hub does |
| --- | --- |
| `continue` | opens the cycle again and goes on where it stopped: a branch waiting on its CI before the tag gets that CI dispatched again, or its fix run when it was red; the newest tag's CI followed again from now, a red newest tag gets a fix run, a cycle with no tag yet a new cut run; a branch a refused landing left is settled first (see above) |
| `close` | closes the cycle, its reason kept |
| `pause` | pauses the schedule as `evo-agents hub release pause` does, and closes the cycle |

The decision reaches the owner on their channels. The answer needs the admin role on the project, and comes from the
Inbox on the web or from `evo-agents hub decision answer N --option continue --project evo-agents`; the hub says what it
did in the cycle's thread. The run the decision names may still be active, or end later: the decision is the cycle's,
not the run's, so the run's end leaves it open (`runs.OUTLIVING_DECISION_CATEGORIES`), and the hub, not an agent, takes
the answer, so the Inbox offers the options whatever state that run is in, and an answer must pick one of them. A cycle
no longer stopped takes no answer (409).

A release made outside the cycle supersedes it. While a cycle is stopped, the daily check still reads the newest tag;
when that tag is newer than any the cycle knows (the tag it started from and the tags it made) and no run of the cycle
is active, the check closes the cycle with the tag in its reason, cancels the decision and marks its notification read,
says so in the cycle's thread, and goes on from that tag as if no cycle were there: a red tag opens a fix cycle, a
change of a packaging path a cut. A tag no newer than the cycle's own keeps the check `busy` until the owner answers.

A stopped cycle nobody can answer is closed too. When the cycle waits on no open decision (none could be asked, or it
was cancelled or expired) and no run of it is active, the daily check closes it with that in its reason, says so in its
thread, and goes on as if no cycle were there.

## No cost cap

A cycle has no cost cap, and its runs have none (`max_usd` null): the hub counts what they cost, each agent session of
the cycle once, and shows it, but never stops a cycle on it. The number of tags in a cycle has no limit either: the
stop causes are the only limits. Schema 0176 dropped the cap a schedule (`cycle_budget_usd`, 200 USD by default) and a
cycle (`budget_usd`) used to keep.

## The GitHub App

Everything done on GitHub for a release goes through the workers' App, evo-agents-workers (`EVO_HUB_GITHUB_APP_ID`,
`EVO_HUB_GITHUB_APP_PRIVATE_KEY`). The hub's own calls take a token made for each use, scoped to the one repo and
revoked after it; the run's push takes the lease a run gets (`docs/credentials.md`, "Which leases a run gets"):

| Use | Permissions |
| --- | --- |
| the check: refs, trees, the range | contents read |
| the run's lease, for the daemon's push of `release/<version>` | contents write, metadata read; never workflows write |
| the landing: the pull request opened, its files read, merged, the tag made (one token) | contents write, pull requests write |
| reading the workflow's runs, jobs and logs | actions read |
| running the failed jobs again, dispatching the pre-tag workflow | actions write |

The App therefore needs Contents (read and write), Pull requests (read and write), Actions (read and write) and
Metadata (read), and the installation on the repo must grant them: after the App asks for a new permission, a member
of the account accepts it on the installation's page. Until the installation grants Actions, the hub cannot read the
CI: the tag and the status say `actions_permission`, the owner gets one notice of kind `release`, and the deadlines
still count. A ruleset that keeps others off the default branch, or that restricts tags matching the pattern, must
let the workers' App merge and create the tag; otherwise GitHub refuses and the cycle stops (cause `refused`).

A release run's token never asks `workflows: write`, so its push cannot change the workflows that test and publish the
release. Of the owner's `env` secrets, a release run is leased only `CLAUDE_CODE_OAUTH_TOKEN` and `ANTHROPIC_API_KEY`,
the login of its runtime, and no `git` secret.

## Commands and routes

```sh
evo-agents hub release set --project evo-agents --repo evo-agents      # defaults for everything else
evo-agents hub release set --project evo-agents --at 06:30
evo-agents hub release status --project evo-agents --json
evo-agents hub release run --project evo-agents                         # check now
evo-agents hub release pause --project evo-agents
evo-agents hub release resume --project evo-agents
```

`release set` keeps what the schedule holds for each option left out, or its default the first time; `--path`
repeats and replaces the packaging paths whole. `set`, `pause`, `resume` and `run` need the admin role; `status`
needs a grant on the project. `--json` prints the hub's answer with the keys the CLI contract declares
(`tests/hub/golden/cli-contract.json`).

`release status` ends with the figures of the last 14 days (`stats`, `release_ci.STATS_DAYS`), with or without a
schedule: the tags the hub made (`tags`), of those the ones whose CI ended (`settled`: passed, failed or timeout) and
the ones that passed at the first attempt with no job run again (`green_first`, and `green_first_rate` over
`settled`, null when none settled), and the release decisions a stop asked (`decisions`):

```text
  last 14 days: 3 tag(s) made, 67% green at the first try (2 of 3 settled), 1 release decision(s) asked
```

| Route | Role | What it does |
| --- | --- | --- |
| `GET /v1/projects/{p}/releases` | reader | the schedule, whether it is paused, its next check, the latest checks, the cycle open or stopped, with its runs, tags, CI and cost, and the figures of the last 14 days |
| `GET /v1/projects/{p}/releases/cycles` | reader | the cycles that ended, newest first (`limit` 1 to 100, `offset`) |
| `PUT /v1/projects/{p}/releases/schedule` | admin | sets the schedule; the caller becomes its owner; audited as `release.set` |
| `POST /v1/projects/{p}/releases/pause` | admin | pauses it: queued release runs cancelled, an open cycle with no run under way closed; audited as `release.pause` |
| `POST /v1/projects/{p}/releases/resume` | admin | lets it check again; audited as `release.resume` |
| `POST /v1/projects/{p}/releases/run` | admin | a check now, answered; audited as `release.run` |
| `POST /v1/worker/runs/{id}/release/branch` | the worker that holds the run | the branch `release/<version>` the run pushed |

Pausing cancels only the runs still queued: a run already under way is not stopped. A worker token gets 403 on the
project routes. Every run the hub queues is audited as `release.dispatch`, with the owner as actor.

The web's Releases page (`/p/{project}/releases`) shows the schedule, the next check and the last one, the cycle open
now with its tags, their CI and workflow runs, its runs and their cost, and the cycles before it. An
admin pauses, resumes and runs a check there. It shows a status only when something needs attention: the schedule
paused, the cycle stopped, or the App lacking Actions (`web/DESIGN.md`).

## Notices

| Notice or decision | When | Links to |
| --- | --- | --- |
| notice `release`, `details.event` `published` | the cycle's tag passed its CI, its job `publish` included | the Releases page; the version, the workflow run and the version's PyPI page in its body |
| notice `release`, `details.event` `actions_permission` | the hub cannot read the CI, or dispatch the pre-tag workflow, because the installation grants no Actions | the Releases page |
| decision of category `release` | the cycle stopped | the Inbox (`/inbox?decision=ID`), and the cycle's thread in the triage chat |

`docs/notifications.md` describes channels and deliveries. A failed release run opens no generic triage thread and sends
no `run_failed`: its cycle's stop does the asking.
