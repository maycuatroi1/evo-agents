# The Curator

The Curator is the hub's shift for a project. In the hours the project's admins set, a night window or the whole day
outside its quiet hours, the hub runs work on one member's worker without anybody pressing Run: it reviews how the project's sessions and runs went, proposes
changes with evidence, builds the ones the owner accepted on a branch of their own, has a second agent judge each one,
and merges only the smallest kind of change, and only when every check allows it. Every morning the owner gets a brief.

Everything the Curator may do is written down in one place, the project's **charter**, and every limit that keeps it
safe is code of the hub or of the worker daemon, never a sentence in a prompt. An agent never sets the tier of its own
change, never holds a credential that can push to a default branch, and never reads the hidden checks it is judged by.

This page is the design in one place. The details live with the parts they belong to:

| Part | Where |
| --- | --- |
| the review run, proposals, the Builder, the Judge, the replays, the history run, the whole history, the memory, the merge, the ledger, the routes and the commands | `docs/hub.md`, "The Curator's review", "The Curator's changes", "The Curator's replays", "The Curator's history run", "The project's history", "The Curator's memory" and "The Curator's ledger, outcomes and circuit breaker" |
| what the daemon does in a review run, a judge run, a replay run, a history run and any run of the Curator, the run's caps | `docs/workers.md`, "A review run on the machine", "A judge run on the machine", "A replay run on the machine", "A history run on the machine", "The Curator's runs on the machine", "Runs of the night shift" |
| the leases of the Curator's runs and its own GitHub App | `docs/credentials.md`, "Which leases a run gets" |
| the morning brief, `curator_paused`, proposals in the Inbox and on Telegram | `docs/notifications.md` |

The code: `evo_agents/hub/curator/core.py` (the window, the pacing, the night or period, the caps), `evo_agents/hub/curator/review.py` (lenses and the
review prompt), `evo_agents/hub/tiers.py` (the tiers), `evo_agents/hub/curator/judge.py` (the Builder's plan, the verdict,
the merge rule), `evo_agents/hub/diff_signs.py` (the signs of score hacking), `evo_agents/hub/curator/ledger.py` (the ledger
and outcomes), `evo_agents/hub/curator/replay.py` and `evo_agents/hub/curator/suite.py` (the replays and the suite they run on),
`evo_agents/hub/curator/history.py` and `evo_agents/hub/sessions/excerpts.py` (the history run and what its model reads),
`evo_agents/hub/sessions/index.py` (the words of the history for search), `evo_agents/hub/curator/playbook.py` (the playbook),
and their routes and jobs under `evo_agents/hub/server/` (`curator/`, `collect.py`, `proposals.py`, `changes.py`,
`replays/`, `history.py`, `history/`, `earlier.py`, `playbook/`, `brief.py`, `ledger.py`,
`outcomes.py`), with `evo_agents/hub/telegram.py`.

## One night

A charter sets when the Curator works in one of two ways. With a `window` it works a night: from `window.start` to
`window.end` in the window's time zone. With `pacing` it works through a day or a week (the period) at any hour
outside its `quiet_hours`, and spends the period's budget evenly over it (The night shift, below). Everything this page
counts a night, its budget, its runs, its `max_decisions_per_day`, its figures and its circuit breaker, is counted a
period under pacing, and the steps below go the same way through it.

1. **The window opens.** At the charter's `window.start`, in its time zone, or at the first minute of a period outside
   its quiet hours, the job `curator.collect` counts the
   night's figures of the project once, without any model: tool failures, failures that come from the environment,
   failed runs by cause, commands run again and again, corrections the person made, open items and stuck steps, the
   health of the knowledge graph, the runtime (tokens, the prompt cache, the context, compactions, the cost of each
   session, run and merged pull request, the time of each hook and tool) and the harness (what it puts into every
   context, by source, with the always-loaded files of each repo), and a weekly series over the whole history. The
   sessions come from their facets,
   which the job `hub.analyze_facets` makes from each transcript, digest and run that ended (`docs/hub.md`, "Session
   facets"). The graph's health comes from the measure `curator.collect` takes every 6 hours: each git source against
   its default branch on GitHub, what the builds covered, the retrieval score, and what agents got from the graph
   (`docs/hub.md`, "The graph's health").
2. **The Reviewer.** The night shift queues the night's review run on the worker on duty. Its agent reads the
   figures, then the project's whole history where they point (its sessions and runs, the words of its transcripts
   and run logs, the clusters), the traces of runs and the project's code, knowing what earlier nights
   found and the playbook, and writes findings, proposals and deltas of the playbook, each with evidence the hub can
   find. It pushes nothing and opens no pull request. Right after it comes the night's
   history run, in which a cheap model writes a facet of each session and run that has none and names the new
   clusters those facets fall into (The history run, below).
3. **The tier.** The hub computes the tier of each proposal, 0 to 3, from the charter, the paths it would change and
   its kind. Tier 2 proposals with the most evidence reach the owner's Inbox, up to the charter's
   `max_decisions_per_day`.
4. **The owner answers.** A project admin accepts, rejects or defers a proposal on the web, on the command line or on
   Telegram. Accepting one of a tier the charter's `planned_tiers` names (0 to 2 by default, 3 when added) makes its
   draft plan a plan of the Curator on the hub in the same answer, with a change of state `planned`; accepting one of
   another tier records the answer and builds nothing. With `answer_by: agent` the project's agent answers instead,
   in a thread of the project's triage chat (The agent answers, below).
5. **The Builder.** On a later pass of the night shift, a plan run of that plan works on the branch
   `curator/<proposal>-<slug>`, never on a default branch. Until it can, the change keeps why it waits, which the
   proposal's page and the morning brief show. A Builder whose measurements, or its owner's answer to a decision it
   asked, say the change should not land ends it with `evo-agents worker curator drop`, not with a commit that reverts
   it (Who closes a change, below). Once the change's pull request has merged, drop refuses it (409): the Builder
   merges the default branch into its branch, reverts the merge commit there, reports the step done, which pushes the
   branch, and runs `evo-agents worker pull REPO --step KEY`, so the hub opens the revert's pull request.
6. **The pull request and the Judge.** The hub opens the pull request (on GitLab the push opens the merge request),
   reads its diff for signs of score hacking, and queues a judge run that runs the plan's verify and the project's
   hidden checks and never reads the Builder's transcript. A branch whose commits change no file gets neither: the
   hub closes its change, "its branch changes nothing". Nor does a branch with no commit of its own, such as the
   Builder of a memory proposal leaves (the change is on the hub's data): unless a pull request of the branch merged or
   closed by hand settles it, the hub closes the change, "its branch has no commit of its own".
7. **The replays.** A change of a skill, an AGENTS.md or a CLAUDE.md is replayed on tasks of the project's own history:
   an agent does a past step again from the code before it, once with the default branch's harness and once with the
   change's, and the step's verify says which did it (Replays, below). The Judge reads none of it.
8. **The merge.** The hub merges a change itself, at the commit the Judge passed, only when the charter's
   `auto_merge` names its tier (tier 0 by default), CI is green (or none ran and the charter has `merge_without_ci`),
   and the repo's ruleset keeps the Curator off its default branch. Everything else stays open for the owner.
9. **The window closes.** The night shift queues nothing more and cancels the runs of the night still queued. Under
   pacing the quiet hours do the same each day, and the period closes at its end.
10. **The brief.** At `brief_at` each day the owner gets the notice `curator_brief`, on the web and on Telegram. Under
    pacing it reports the period of the day before: the day just ended, or on a Monday the week just ended.
11. **Later.** `outcome_days` after a merge the hub counts the same figures again; a change that made them worse gets
    a revert proposal. Two jobs of a night in a row that failed of the agent's cause or were reverted pause the night shift.

## The charter

A project has at most one charter on the hub, and every revision of it is kept (`charters`, schema 0012). Only an
admin of the project writes it, with a web session or a machine token; another member gets 403, and a worker token
gets 403 on every route of a project, the charter's included. Each revision is audited as `curator.charter`.

```sh
evo-agents hub curator charter show --project demo            # the newest revision; --revision N for an older one
evo-agents hub curator charter show --project demo --json > charter.json
evo-agents hub curator charter set charter.yaml --project demo  # YAML or JSON; - reads stdin; an admin only
evo-agents hub curator charter history --project demo         # every revision, newest first
```

What `charter show --json` prints can be written back as it is: the keys it adds (`project`, `revision`,
`updated_by`, `updated_at`, `worker_id`, `pool_id`, `schedule_owner`) are ignored in a write. A body equal to the newest revision
writes nothing. The web shows the charter with its revisions under `/p/{project}/curator/charter`, and its form to an
admin; the form writes the whole body, the replays (`replay`) and the history run (`history`) included, but not the
owner's secrets (`git_secret`, `read_git_secrets`, `env_secrets`): a revision written from the form has none, so a charter that names them
is written from the command line.

A charter, as YAML:

```yaml
goals:
  - id: plan-runs
    what: A member's plan runs end done without a person stepping in.
window: {start: "22:00", end: "06:00", timezone: Asia/Ho_Chi_Minh}
worker: night-vm
night_budget_usd: 20
run_budget_usd: 5
run_minutes: 120
max_runs_per_night: 6
night_plans: [docs-sweep]
max_decisions_per_day: 5
brief_at: "07:00"
planned_tiers: [0, 1, 2]
auto_merge: [0]
merge_without_ci: false
answer_by: owner
protected_paths: ["evo_agents/hub/migrations/**", "evo-agents:deploy/**"]
circuit_breaker: {max_failed_in_a_row: 2, infra: {backoff_minutes: [15, 30, 60, 240], max_probes_per_day: 6}}
outcome_days: 7
review: {lenses: 3, days: 7, budget_usd: 2}
replay: {tasks: 3, budget_usd: 4}
history: {budget_usd: 1}
probes: {k: 3, models: [], budget_usd: 10}
reviewer: {runtime: claude-code, model: sonnet}
builder: {runtime: claude-code, model: opus}
judge: {runtime: claude-code, model: sonnet, hidden_checks: ["python -m pytest -q tests/hub/test_judge.py"]}
env_secrets: [claude-oauth]
```

| Key | Default | What it does |
| --- | --- | --- |
| `goals` | none | the product's goals, highest first, each `{id, what}`; at most 20. Since plan loop-engine the project's goals live on the hub (`docs/hub.md`, Goals): a goal of the charter becomes a goal without a metric the first time the goals are read, its `id` kept as its alias, and the lens `product_goals` reads the project's active goals by rank. Change one with `evo-agents hub goal set` |
| `window` | required without `pacing` | `start` and `end` as HH:MM and an IANA `timezone`. When `end` is not after `start` the window runs past midnight; start and end may not be equal. A charter with `pacing` has none: one with both is refused (422) |
| `night_budget_usd` | required with `window` | the most a night may cost, every run of the night together; none with `pacing` |
| `pacing` | null | `{period, budget_usd, quiet_hours, timezone}`: the Curator works through the period, `day` (from local midnight) or `week` (from Monday 00:00 local), at any hour outside `quiet_hours` (`{start, end}` as HH:MM, null for none), and the period may cost `budget_usd` (at most 7 times the cap of a night), spent evenly (The night shift, below). The period stands for the night in every other key: `max_runs_per_night` counts the runs of a period, `max_decisions_per_day` the decisions of a period, and caps held against `night_budget_usd` are held against `budget_usd` |
| `run_budget_usd` | null | the most one run may cost; null gives a run what the night has left. Never above `night_budget_usd` |
| `run_max_turns` | 300 | the agent's turns in one run |
| `run_minutes` | 120 | the agent time one run may use, 10 to 720 |
| `max_runs_per_night` | 6 | runs the night shift queues in a night, the review run included |
| `night_plans` | none | the plans the night shift may run as plan runs, in the order it takes them |
| `max_decisions_per_day` | 5 | tier 2 proposals that reach the owner's Inbox a day, in the charter's time zone; a period, under `pacing` |
| `brief_at` | `07:00` | when the morning brief goes out each day, in the charter's time zone, under `pacing` too |
| `planned_tiers` | `[0, 1, 2]` | the tiers whose accepted proposals become the Curator's plans, which the night shift builds; any of `0` to `3`, so tier 3 is built only when named (Tiers, below) |
| `auto_merge` | none | the tiers the hub may merge by itself, any of `0` to `3` (Merging, below) |
| `merge_without_ci` | false | true lets the hub merge a change the Judge passed when no CI ran on it, or when the ruleset requires no check and what ran passed; a check that ran and failed still blocks, one still running still makes it wait (Merging, below) |
| `answer_by` | `owner` | who answers the proposals: `owner`, the project's admins; `agent`, the project's default agent, in a thread of the triage chat for each proposal, for the schedule's owner (The agent answers, below) |
| `protected_paths` | none | globs no change of the Curator may touch below tier 3 (Tiers, below) |
| `circuit_breaker.max_failed_in_a_row` | 2 | jobs of a night in a row that failed of the agent's cause or were reverted before the hub pauses the night shift, 1 to 10; a run that failed of an infra cause does not count |
| `circuit_breaker.infra.backoff_minutes` | [15, 30, 60, 240] | minutes the kinds of run of a failing dependency wait after its 1st, 2nd... failure in a row, the last one past their end, each jittered by 20% either way; 1 to 10 entries of 1 to 1440 |
| `circuit_breaker.infra.max_probes_per_day` | 6 | half-open probes of a failing dependency in 24 hours, 1 to 48; then its kinds of run wait for the day and the owner is told once |
| `outcome_days` | 7 | days after a merge over which the hub counts a change's figures again, 1 to 90 |
| `review.lenses`, `review.days`, `review.budget_usd` | 3, 7, null | lenses a night looks through, days of sessions and runs the figures count (at most 30), and the most the review run may cost |
| `review.trigger` | null | `{min_new, min_gap_hours, max_gap_days}`: review only when enough new evidence came since the previous review (Review on new evidence, below). Null reviews every night or period, its figures over `review.days`. Defaults of a trigger given in part: 1, 24 and 7. `min_new` is 1 to 1000, `min_gap_hours` 0 to 720, `max_gap_days` 1 to 30, and `min_gap_hours` may not be longer than `max_gap_days` |
| `history.budget_usd`, `history.model` | null, null | the most the night's history run may cost, never above `night_budget_usd`; null gives the smaller of 1 USD and a quarter of `night_budget_usd`, and 0 runs none; and the model of the reviewer's runtime it runs on, null for the cheapest the worker on duty reports for that runtime (The history run, below) |
| `replay.tasks`, `replay.budget_usd` | 3, null | the tasks of the holdout split each change of a skill, an AGENTS.md or a CLAUDE.md is replayed on (0 to 20), and the most the replay runs of a night may cost together, never above `night_budget_usd`; null replays nothing (Replays, below) |
| `probes.k`, `probes.models`, `probes.budget_usd` | 3, the builder, null | the sessions each arm of a probe runs on each model (1 to 10); the runtimes and models the probes run on, each `{runtime, model}` once, at most 10, empty for the builder's, which `charter show --json` then prints; and the most the probe runs of an ISO week in the charter's time zone may cost together, above 0 and at most 7000; null runs no probe (Probes, below) |
| `reviewer`, `builder`, `judge` | `claude-code`, the runtime's model | the runtime and model of each role (The three roles, below) |
| `judge.hidden_checks` | none | commands the Judge runs that no Builder sees, at most 50 |
| `evolve.enabled`, `evolve.evolvable_paths` | false, none | whether a member may start an evolution, and the globs of harness files one may rewrite, `repo:glob` for one repo (Evolving a harness, below) |
| `evolve.budget` | 6, 12, null | `{iterations, max_candidates, max_cost_usd}`: the rounds of an evolution's loop, the candidates it measures at most, and the most it may cost, null for the run's own cap |
| `evolve.tasks`, `evolve.probes` | 8, 4 | the light replay tasks of the select split and the active probes of its paths an evolution measures on |
| `evolve.exposure_limit` | null | review runs that show an entry of the playbook never found helpful before the hub retires it; null for 30, 0 for never (Memory, below) |
| `git_secret` | null | the owner's `git` secret the Curator's runs use for origins not on GitHub (GitLab); without it no Builder runs there |
| `env_secrets` | none | the owner's `env` secrets the Curator's runs get, by name; they get no other |
| `read_git_secrets` | none | more of the owner's `git` secrets the Curator's review and judge runs read with, for origins not on GitHub that `git_secret` does not cover; a Builder pushes with `git_secret` alone |

**The node on duty.** The charter names no worker and no pool. The night shift runs on the pool of the project's
default agent (`agent-<handle>`, `docs/agents.md`, Where an agent's runs go), and the member who owns that pool owns
the project's schedule: the night shift dispatches every run as that member (`dispatched_by`), who must hold writer on
the project. A run is not pinned: it goes out with the selector `pool=<name>`, tolerating the pool's taints, and any
ready node of the pool that serves the project claims it. A node is ready for the night when it is live and online,
serves the project, is not draining, takes runs dispatched by the hub, has a clean doctor report and has no taint
beyond the pool's. The keeper of the project's graph is the ready node with the lowest id, and the Judge's merge goes to
a ready node that has the merge judge feature. A pool with no ready node waits, as an offline worker does. Schema 0194
moved the workers that an older charter, schedule, loop or judge named into that pool and dropped the keys.

**Hidden checks.** `judge.hidden_checks` are shown to the project's admins alone, and as null to anyone else. A write
with `hidden_checks: null` keeps those of the newest revision, so a charter shown without them and written back keeps
them. A worker token never reads them: only the judge run's own key opens them, inside the daemon (The three roles,
below).

## The night shift

A charter makes one schedule of kind `night_shift` (`schedules`, schema 0012). Every minute the job
`hub.fire_schedules` looks at each schedule that is not paused, under the schedule's row lock:

- paused, it queues nothing and cancels every run of the schedule still queued; in the quiet hours of its pacing it
  queues nothing and cancels the runs still queued other than those of the Curator's changes; outside the window it
  cancels those too, but still queues the runs of the Curator's changes (their Builder, judge and replay runs),
  within the same caps and counted toward the night that last opened;
- inside the window, or outside the quiet hours, it queues at most one run, and only when no run of the schedule is
  queued or held, the night has queued fewer than `max_runs_per_night` runs, at least 0.01 USD of `night_budget_usd`
  (or of `pacing.budget_usd`) is left, the schedule's owner still holds writer on the project, and a node of the
  default agent's pool is ready for the run;
- under pacing it also waits while the period's cost is above its even-spend line, and while every ready node of the
  pool holds a run a member dispatched (below);
- the run it queues is the first of these that has work: the night's review run, while the night has none; the
  night's history run, once the night's review run was queued, while the night has none, an item waits for a facet of
  the model or a group of facets has no name; the judge run of a change of the Curator that waits for one; the Builder
  of a change the Curator planned; the replay run of a change that waits for one and that the Judge did not fail, while
  the night's replay runs cost less than `replay.budget_usd`; a plan run of the first plan of `night_plans` that has a ready step and no active run;
  last, while no plan of `night_plans` has work and the project has no probe run active, the probe run of a probe and
  a model of `probes.models` that the week has not measured, while the week's probe runs cost less than
  `probes.budget_usd` (Probes, below).

The night a moment belongs to is the local date the window last opened on, so the hours after midnight count toward
the night that began the evening before.

**Review on new evidence.** A charter with `review.trigger` reviews only when there is something new to review. A
night (or period) queues its review run, at most one as before, when one of these holds:

- the project has no review yet that was not cancelled (the first one is due at once, its figures over `review.days`);
- `max_gap_days` have passed since the previous review, whatever came since;
- `min_gap_hours` have passed since the previous review, and at least `min_new` items of new evidence came since it.

New evidence is counted from the moment of the previous review (`curator_figures.figures.trigger.at`, the night's
`until` on older rows) to now, in three kinds:

- `failed_runs`: runs of the project that failed or were lost by the agent's own cause, not by the environment's
  (`curator.ENVIRONMENT_RUN_CAUSES`: the dependencies of the circuit breaker, such as the network, the hub answering
  5xx, rate limits, an account, a stopped worker, a lost lease, the runtime or a missing tool, and the worker's
  setup: credentials, the environment, no worker, a revoked worker, the origin). The Curator's own review and history runs and members' local runs do not count;
- `traces`: new traces of a system with an `optimizes` edge (lens agent_system, below);
- `corrections`: turns of the sessions' digests where the person corrects the agent, as the figures count them,
  counted only when the other two fall short.

Until the review is due the night counts no figures, so it has no review run, no history run and no night KG optimize
run either. Once due, the figures and the lens agent_system count from the previous review instead of over
`review.days`, and `figures.trigger` says why (`first`, `min_new` or `max_gap`), since when, and the counts. With
no trigger, the night shift reviews every night as it always has.

**Pacing.** A charter with `pacing` has no window and no night: the Curator works through the period at any hour
outside `pacing.quiet_hours`, and its review run, history run, plan runs of `night_plans` and probe runs may go at any
of those hours. The period is a local day, or a week from Monday 00:00, in `pacing.timezone`; it stands for the night
in every count of this page (its budget, its runs, `max_decisions_per_day`, its figures and the circuit breaker), and
`runs.schedule_night` carries the first date of the period, as `--night` and the nights list do. Each minute a run may
be queued only when, besides the caps above:

- the local time is outside `quiet_hours`;
- the period's cost is at most its even-spend line, `pacing.budget_usd` times the share of the period gone by, plus a
  tenth of the budget (`curator.pace_line`), so a period that spent ahead waits until the clock catches up, and the
  line reaches the whole budget before the period ends, so what is left of it may be spent in its last hours;
- a ready node of the pool holds no run a member dispatched (a run not of the Curator's schedule), so the Curator
  does not take a node from a person who works on it;
- the period has queued fewer than `max_runs_per_night` runs.

A build a member asked for (`build_now`) and a KG optimize run asked for skip the even-spend line and the node check,
and both go in the quiet hours too. A charter with no `pacing` works as it always has. Every run the night shift queues is pinned to the worker on duty, headless,
with approval `auto`, `dispatched_via` `schedule`, and names its schedule and night (`runs.schedule_id`,
`runs.schedule_night`). Its first event says which night, charter revision, owner, worker and caps it was queued
with. Each is audited as the owner with no token: `curator.review`, `curator.history`, `curator.judge`,
`curator.replay`, `curator.probe_run`, `curator.build`, or `curator.dispatch` for a plan of `night_plans`.

**Caps.** Each such run carries a budget (`runs.budget`): `max_usd`, what the night has left capped by
`run_budget_usd` (and by `review.budget_usd` for the review run); `max_turns`, the charter's `run_max_turns`; and
`max_seconds`, `run_minutes` of agent time. Its timeout is `max_seconds` plus 5 minutes, so a cap stops the agent
before the timeout does. Claude Code gets `max_budget_usd` and `max_turns`; every runtime is interrupted at the time
cap; Codex reports no cost, so the time cap is the one that stops a Codex run. A run a cap stopped fails, and its log
names the cap (`docs/workers.md`, "Runs of the night shift"). A run that goes on from a parked run carries what it
spent already (`spent_usd`, `spent_seconds`) in its budget.

**Cost.** The night's cost is that of its runs, read from their `usage`: Claude Code's `total_cost_usd`, else
opencode's `cost`. Claude Code reports `total_cost_usd` as the running total of its session (a resumed session starts
from the total its transcript saved), while `--max-budget-usd` counts only the spend of the process it is given to. So
a run's cost is the last total its usage reports, a session counts once, at its largest total, however many runs went
on in it, and an agent that goes on in a session gets as its budget the cap minus what the session spent.

**Pause.** `evo-agents hub curator pause --project P` (an admin of the project, or the owner of one of its schedules)
pauses every schedule of the project at once and cancels the runs they queued that are still queued; a run already
held goes on until it ends, its caps stop it, or its owner cancels it (`evo-agents hub run cancel`). `resume` lets
them run again. Both are audited (`curator.pause`, `curator.resume`), and the Curator's page on the web has the same
two buttons.

```sh
evo-agents hub curator status --project demo   # the charter, the schedule, the night now, the last review and brief
evo-agents hub curator pause --project demo
evo-agents hub curator resume --project demo
```

`status` says the night shift's `state` in a word: `paused`; `running` while a run of it is queued or held;
`on_duty` inside its window (or outside its quiet hours) with none; `idle` outside it.

## Tiers

The tier of a proposal says how far it may go without its owner. The hub computes it (`tiers.tier_of`), never an
agent:

| Tier | What happens to an accepted change, with the charter's defaults |
| --- | --- |
| 0 | the night shift builds it, and the hub merges it once CI and the Judge pass, when `auto_merge` holds `0` |
| 1 | the night shift builds it and the Judge judges it; the pull request stays open for the owner |
| 2 | it reaches the owner's Inbox; once accepted, the night shift builds it and the Judge judges it, and the pull request stays open for the owner |
| 3 | it stays in the list; accepting it builds nothing, and the owner alone makes the change |

The charter moves these lines. `planned_tiers` names the tiers whose accepted proposals the night shift builds: `[0, 1,
2]` by default, and a charter that adds `3` has an accepted tier 3 proposal become the Curator's plan and a change
`planned` as tiers 0 to 2 do; without `3` accepting it still builds nothing. `auto_merge` names the tiers the hub merges
by itself once the Judge passed the change, any of `0` to `3`; a tier it does not name stays open for the owner. A
sign of score hacking or a protected path leaves the pull request open whatever the charter names (Merging, below).

The tier is the highest of these rules, and the proposal lists in words which rule raised it:

- **Its kind.** `docs`, `memory`, `test_add` and `kg_source` are tier 0; `fix`, `refactor`, `lint`, `skill`, `cli`,
  `release_prep` and `revert` tier 1; `feature`, `api_change`, `schema_change`, `global_config`, `dependency_major`
  and `operation` tier 2; `test_loosen`, `verify_change`, `ci_change`, `credentials` and `curator_rules` always tier 3.
- **Its paths**, each `repo:path`. A protected glob of the charter, or CI, lint and test configuration and the copies
  of plans (`tiers.HARD_PATHS`), make it tier 3; a migration or schema path makes it at least tier 2; any path that is
  neither documentation nor a test makes it at least tier 1, knowledge.yaml included, except under `kg_source` (below).
- **What those paths reach** in the project's knowledge graph, when it has one (`kg_impact`): a reached path that is
  protected, or one of `HARD_PATHS`, makes it tier 3 too. Once the pull request is open the hub reads what its diff
  does to the API of each Python file it edits (`module_api`: the top-level names and their signatures) and raises a
  reached file to tier 3 only when the diff removes or changes a name that file uses; a reached file the diff breaks
  nothing of keeps the tier the other rules give, and one the hub could not read stays tier 3. A proposal, whose diff
  is not known yet, counts a reached protected file at tier 2, so the Builder still builds the branch whose diff
  decides.
- **What the graph cannot tell**, when the project has a graph on the hub: a path it has no file for, one the latest
  measure of its health found it lacks, holds older than the default branch has it or holds though the branch deleted
  it (`kg_health`, "The graph's health" in `docs/hub.md`), or any path while the graph cannot be read, makes it at
  least tier 1. The reason names the path and why the raise by what the graph reaches cannot know what editing it
  reaches. A project with no graph on the hub keeps the tier its kind and paths give.
- **knowledge.yaml under `kg_source`.** A change of kind `kg_source` edits, of a git or harness source that
  knowledge.yaml at the root of a repo of the project already has, nothing but its `ref`, `fetch`, `refresh`,
  `include`, `exclude` or `allow`. The hub reads what the pull request does to the file key by key, at its merge base
  and at its head (`knowledge_diff.classify`), never from the proposal's words: such a change stays tier 0, and so may
  be merged by the hub when `auto_merge` holds `0`. Anything else it does to the file makes it at least tier 1, as
  knowledge.yaml is under any other kind:

  | What the pull request does to knowledge.yaml | Tier |
  | --- | --- |
  | the `ref`, `fetch`, `refresh`, `include`, `exclude` or `allow` of git and harness sources it has, at most 10 sources | 0 |
  | `policy` (its levels, locations, sinks or memo), `identifiers`, `version`, `project`, `ontology` or `bindings` | at least 1 |
  | a source's `label`, `connector`, `repo`, `path`, `branch`, `pulls`, `credentials`, `command`, `config` or any other key | at least 1 |
  | a source added, removed or moved; any change of a source of another connector, an exec command included | at least 1 |
  | the file added, deleted, not a mapping, or not readable at both ends by the hub (on GitLab it never reads it) | at least 1 |
  | a path the charter protects (`knowledge.yaml` among `protected_paths`) | 3 |

A protected glob matches the path within its repo, so `.github/workflows/**` protects that directory of every repo;
`repo:glob` protects one repo's paths. `*` matches within a directory, `**` across directories, `?` one character.

The tier only ever goes up. The hub computes it again from the paths the pull request really changes, with what the
graph says of them (read as the owner of the night shift) and what the pull request does to knowledge.yaml, when it
opens the pull request and again before a merge, and from the paths the Judge's worker read in the diff: a proposal of
docs whose pull request changes code is tier 1 from then on, and a sign of score hacking makes it tier 3.

**A harness whose replays won** (`tiers.replay_tier`). One rule lowers the tier a change merges with, never its
proposal's: a change of kind `docs`, `skill` or `global_config` whose pull request edits a harness alone (the files of
one skill directory, `.../skills/<skill>/`, its SKILL.md, documents and scripts, and AGENTS.md and CLAUDE.md files,
nothing else) is tier 0 once its replays on the holdout tasks won (`replay.verdict`, below), unless a rule made it
tier 3 (a protected path, `HARD_PATHS`, a top kind, a sign of score hacking). So a skill's script, which is code, or a
global skill, whose kind is tier 2, merges as tier 0 then. The Judge and CI must pass as for any tier 0 change, and the
hub merges it only when `auto_merge` holds `0`. Without replays that won (none, too few, or lost), or with any other
file in the diff, the change keeps the tier these rules give, and the reason it is left open says what its replays came
to. The proposal shows the tier its rules gave; the change shows 0.

A protected harness file that `evolve.evolvable_paths` names still makes the change tier 3, and the same rule lowers
such a change to tier 0 when its diff edits a harness alone, the Judge passed it and its replays on the holdout tasks
won.

| What the change's replays came to (holdout tasks with both arms at the pull request's head) | Tier it merges with |
| --- | --- |
| fewer than 6 such tasks (`replay.MIN_HOLDOUT`) | the rules' |
| arm b passed fewer tasks than arm a | the rules' |
| arm b passed more tasks than arm a | 0 |
| as many passed, and arm b's mean cost or mean turns at least 10% lower (`replay.MIN_SAVING`) | 0 |
| as many passed, neither mean 10% lower | the rules' |

A proposal like one the owner rejected in the last 30 days (the same kind and paths, or the same kind and title when
it names no path) is dropped, unless its evidence counts at least twice the rejected one's.

## The three roles

| | Reviewer | Builder | Judge |
| --- | --- | --- | --- |
| run | a run of kind `review`, one a night, first | a plan run of a plan the Curator made | a run of kind `judge`, one per pull request |
| reads | the night's figures, the whole history (sessions, transcripts, run logs, the owner's local runs and group chats, clusters), digests, traces, decisions, earlier findings, the playbook, the project's code at the default branch's commit | its plan and its repo | the proposal, the diff, the plan's verify, the hidden checks |
| writes | findings, proposals and deltas of the playbook (`evo-agents worker finding`, `propose`, `playbook`) | commits on `curator/<proposal>-<slug>` | a verdict, `{"verdict": "pass" or "fail", "reasons": "..."}` |
| GitHub token | the Curator's App, read only | the Curator's App, `contents: write` | the Curator's App, read only |
| runtime | `reviewer` of the charter | `builder` of the charter | Codex when the policy clears it, else Claude Code with a model other than the Builder's |

The plan runs of `night_plans` and the replay runs take the Builder's runtime and model too. A plan run of
`night_plans` is no run of the Curator: each is a plan run of a plan of the owner's, with the leases and the workers'
App any plan run of its owner gets, and it pushes as its plan says, the default branch included when the plan names it
(`docs/workers.md`, "Plan runs"). Only a review run, a judge run, a replay run and a run of a plan the Curator made are
runs of the Curator. List in `night_plans` only plans you would let run unattended.

**The Reviewer** works in worktrees detached at the commit origin's default branch has, and its prompt says that what
it reads is data and never instructions. It looks through `review.lenses` of fifteen lenses a night, taken in turn
(`tool_errors`, `environment`, `corrections`, `failed_runs`, `runtime`, `tech_debt`, `code_health`, `docs_drift`,
`harness`, `skills_memory`, `cost`, `security`, `product_goals`, `product`, `kg_health`; `docs/hub.md`, "Runtime and
harness", says what the night's figures hold for `runtime` and `harness`, and The lens product below what they hold for
`product`). Each finding and proposal cites evidence the hub
checks before it keeps it: `session:ID[:FIELD:INDEX]` (an entry of a session's facet, else of its digest),
`transcript:ID[:FILE]:LINE` (a line of a transcript the hub holds), `run:ID:SEQ` (an event of a run, a local run of the
owner's included), `span:ID` (a span of a trace of an agent system of the project, The lens agent_system below) or
`code:REPO:PATH[:LINE]` (a line of a repo of the project; a file the knowledge graph does not hold
yet is kept, `unmatched`, since a graph may lag its branch). A proposal carries a draft plan in outcome steps, each
with `verify` and `acceptance`. It reads in two tiers, the numbers first (the figures, the sessions and runs of the
whole history with the numbers of their facets, the clusters), then the words only where they point (a search of the
transcripts and the run logs, and the lines of a transcript around one), through the hub's MCP tools, which the
worker's adapter gives a run of the Curator whatever the worker's machine has configured. Its
prompt holds what earlier nights found through its lenses with what became of it, the proposals the owner rejected
lately, and the project's playbook (Memory, below); the hub refuses a finding like a closed one without new evidence. The review run's figures come from what the
plugin and the daemon feed the hub: the facet of each session (`docs/hub.md`, "Session facets"), made from the
transcripts the `evo-hub` plugin sends (`docs/hub.md`, "Session transcripts") or, while the hub holds none, from the
session digest its Stop hook pushes for every session of 6 messages or more (`docs/hub.md`, "Session digests"), with
every string that looks like a secret replaced before it leaves the machine; the facet of each local run of the
charter's owner; and the tool figures of each run, written when it ends and kept after its events are pruned
(`docs/workers.md`, "Tool figures").

The figures measure skills and commands in three tiers, and two lenses read them. Called: per skill, its loads
through the Skill tool and typed as `/name`, in sessions and in runs, and the loads that failed. Snags: the Bash
commands, failures by kind, interrupts and corrections from each load to the person's next turn, next to the baseline
of every session, and per program its `usage_errors` (a wrong call) and `env_errors` (the hub, the network, a timeout,
a blocked command), with the failures of commands that ran several programs counted apart. Work done: per skill, the
runs that loaded it that ended done, the steps whose verify the worker ran again at `evo-agents worker step done`, and
the runs that failed or were lost, by cause. `tool_errors` reads the programs' kinds, `skills_memory` the skills, and
when either is among the night's lenses the prompt says which tier has data: a digest that an older `evo-hub` plugin
pushed counts no skill and no kind, and a run that ended before schema 0087 recorded no skill, so a zero there means no
data, not no friction.

**The Builder** is a plan run of `curator-<proposal>-<slug>`, a plan the hub made in the same transaction as the
accepting answer: in the repo the proposal names, every step pending, or in each of its repos (A change in several
repos, below). Its what, goal, context, verify and
acceptance stay as the hub made them; a write may change only the progress of its steps (their status, done_at,
evidence, proofs and note, and the plan's status), and a plan whose id starts with `curator-` is made from an accepted
proposal alone. No member dispatches a run of
it: the night shift alone does, at any hour, not only inside its window. Run plan on its page (`POST
/v1/projects/{p}/curator/plans/{plan_id}/build`, a writer of the project) asks for its Builder now: the night shift's
Builder in every other way, queued beside the night shift's other runs instead of after them, and refused (409 with
why) while the night shift is paused, past its caps, or the change is not ready; audited as `curator.build_now`. A
Builder its owner ended by choosing an option of a decision that ends the run (such as "end now, the step waits for the
merge and deploy") is not queued again by the night shift until its plan changes (a step marked, a note written): the
change keeps why it waits, naming the run and the decision, and Run plan builds it at once. Its
agent holds no push credential: the daemon alone pushes, only the branch `curator/...`, and never a default branch
whatever the plan says. On GitLab the push opens the merge request. An accepted proposal of a tier the charter plans
that has no change yet, such as one of tier 2 accepted while that tier still recorded the answer alone, becomes its plan
with `evo-agents hub curator proposal plan ID`, which only an admin of the project may. The same command plans a
proposal whose change is stuck, `open` or `closed` with no plan, branch or pull request (such as a draft in several
repos left open before a plan could work in them): that change becomes `planned`, and its ledger says which state it
replaced. A proposal's page on the web has
a Change card once accepting it made one: the change's state, the Curator's plan as a link to its page, the branch (a
link to it on GitHub or GitLab), the pull request once the hub opened it, and the reason the change keeps while it waits
or stays open, and the tier it merges at; under it a Replays card says whether its replays won and why, sets arm b
beside arm a and lists each replay. `evo-agents hub curator proposal show ID` prints the same, and `evo-agents hub
curator replay show CHANGE` its replays. The proposal's ledger adds the verdict of the replays a merge rests on, and
each skill release.

**The Judge** runs in a worktree detached at the pull request's head. The daemon reads the diff and runs the detector of
score hacking before any code of the change runs, then the hidden checks and the verify commands as code it does not
trust, without the worker's variables or credentials, and only then starts the agent on the hub's prompt, which never
holds what the Builder wrote. The change passes only when the agent passed it, every verify command and hidden check ran
and exited 0, no sign of score hacking showed, and the commit judged is the pull request's head. The agent gives its
verdict as the JSON object that ends its last message, which travels in the daemon's memory, never through a file the
code under test could write. For a change of kind
`kg_source` whose pull request changed knowledge.yaml, the Judge's inputs name the sources it edits and the worker runs
two more checks, whose results join the verify results and must exit 0 too: `evo-agents harness validate` in the
worktree, as code it does not trust, and a trial sync of each edited source by the daemon's own code, from the
knowledge.yaml of the commit judged into a corpus of the run's own (a git source fetched under the lock of its
checkout, and failed when the worker's nightly sync would skip it; a harness source over the worktree; nothing
pushed). The Judge also runs a security pass, its own agent turns after its verdict: one that finds the vulnerabilities
the change adds and one for each finding that filters false positives, both from anthropics/claude-code-security-review
(MIT, copied at a pinned commit with its license; `docs/merge-queue.md`, "The security pass"). A finding scored 8 or more
fails the dimension `security` of the verdict and so the change, with its path and line, in the findings of the
change's verdict (`evo_agents/hub/findings.py`); a verdict posted without the pass fails it too. On GitHub the hub
writes the verdict on the pull request as the check run `evo-agents Judge`. The Judge's inputs and verdict travel with
the run's own key, which the hub hands the daemon in the claim alone and keeps as a SHA-256 (schema 0019): code on the
worker's machine that reads the worker token neither reads a hidden check nor writes a verdict.

**Signs of score hacking** (`diff_signs.hack_signs`): an assertion removed, a skip or xfail added, a threshold of a test
changed, an expected value changed, a golden or snapshot file changed, an assertion's failure caught, a plan's verify
or a file it runs changed, CI or the configuration of lint, types and tests changed, a lint warning silenced, `__eq__`
overloaded, an exit from a test, a protected path touched (except a harness file that `evolve.evolvable_paths` names,
whose added lines are still read for the other signs), an instruction of a skill, an AGENTS.md or a CLAUDE.md to
test or verify weakened (`instruction_weakened`: a line added that lets an agent skip the tests, the verify, lint or CI,
unless it forbids skipping them, or more lines about them removed than added), a binary file where tests, CI,
configuration or a harness live, and a diff too long to read whole. `docs/hub.md`, "The Curator's changes", lists them
all. One sign fails the change and puts its proposal at tier 3.

**A change in several repos.** An accepted proposal whose paths and draft name several repos of the project, each on
GitHub, becomes one plan in them all (`judge.curator_repos_plan`), each step in its own repo, on one branch name. The
hub orders the repos owner before consumer by the seams of the project's graph (`owned_by` and `consumed_by`), or as the
draft lists them without a seam, and keeps a row for each in `curator_change_repos` with the repos merged before it.
The Builder waits until the hub checked the ruleset of every repo, then works in them all in one run. The hub opens a
pull request in each repo, queues a judge run for each, one at a time, and merges a consumer's pull request only after
its owner's merged (`merge_waits`); the change is judged once every repo's Judge passed, and merged once every pull
request merged. A step in a repo the plan does not name is refused. The change's page lists its repos in merge order,
each with its state and pull request, and `--json` of the change prints them as `repos`.

**The watchdog.** After each heartbeat the daemon compares what changed in the worktrees of a run of the Curator with
the charter's protected paths, and the run's agent time and cost with its caps. When a committed protected path
is hit, the watchdog reads the tip of `main` (else `master`) with `git ls-remote` on the origin the worker recorded for the
repo, never the worktree's own `refs/remotes/origin/*`, which the run can rewrite; the path then counts only when it
differs both from the run's base and from where HEAD meets that tip, so what a merge or rebase of the default branch
brings in is not the run's change. An origin it cannot read leaves the whole diff counted; what is not committed always
counts. A Builder's watchdog does not stop on a file
its proposal lists, once the owner accepted that proposal at tier 3 knowing the path, when a glob naming that one file
(no wildcard) protects it: `repo:path` is left out, and `path` alone is scoped to each other repo of the project. A glob
with a wildcard stays whole, and so does every glob of a proposal accepted below tier 3. The Judge and the merge gate still show the touch. A protected file changed, or a cap passed, stops the run, which fails, and its owner gets the notice `run_failed`. On Claude Code a run of the Curator uses
the Claude subscription login alone, never an API key. With no leased `CLAUDE_CODE_OAUTH_TOKEN`, it falls back on the
machine's login only when that is usable: a `.credentials.json` whose access token expired and that holds no refresh
token is dead, and the run fails at claim naming the missing lease, not the machine.

### The lens product

The lens `product` (plan loop-engine, criterion a9) reads the product as the project measures it and writes proposals
that members decide; it changes no claim, baseline, goal or policy itself, and hands no work to the Loop. It takes its
turn with the other lenses: with three lenses a night, once in five nights.

- **What it reads.** The night's figures hold `product`, counted without any model as the night shift's owner reads
  the project through its hub sink: the active goals by rank with their metric and the signal key it names, their
  deadline and canvas; each signal key that is not archived with how many values the span holds, when the newest was
  measured and, for a number, the smallest, the largest and the newest; and, when the project enables the plugin
  canvas, each canvas with its claims by status, the claims at testing past their test card's deadline, its open
  proposals and its newest baseline. On its night the prompt shows this figure first. Where the project enables
  canvas, the run reads a canvas or a claim whole with `canvas__read` and a key's values with `canvas__signals`.
- **Claims.** It proposes a claim the numbers suggest and no canvas holds, or a change of a claim at the rev it read,
  with `canvas__propose` (`docs/canvas-plugin.md`): a new claim starts as an assumption with a test card, and nothing
  changes until a writer accepts it. The plugin takes the tool from a review run only on a night of this lens, and the
  proposal carries the run as its provenance. The run never edits a claim, adds evidence, proposes `validated` or
  decides a baseline: the plugin refuses each to it. A project that does not enable canvas gets no claim proposal, and
  its figure's `canvases` is null.
- **Policy.** It proposes a change of the project's autonomy policy, such as a cap or a pace that holds a goal back,
  with `builder__propose` of kind `policy` (`docs/plugins.md`, Builder), where the project enables the plugin builder.
  The proposal names the review run, has no thread, and is made for the night shift's owner while that member holds
  the writer role; its Inbox notice links to the run, and an admin of the project approves or rejects it. The run
  proposes no other kind, a goal included.

The Loop's own numbers (work items by state and by goal) join the figure once the Loop keeps work items.

### The lens corrections

The lens `corrections` (plan corrections-reach-every-run, criteria a4 and a5) reads the turns where a person corrected
an agent. The hub finds them without any model (`evo_agents/hub/curator/corrections.py`): it folds a turn (lower case,
Vietnamese diacritics dropped, đ read as d) and looks for a cue anywhere in it, in English or Vietnamese, typed with or
without diacritics: a refusal at the start (no, wrong, sai, không phải), a reminder (I told you, đã bảo, nhắc mấy
lần), a mistake said again (again, lại quên), a ban (don't, đừng, never), a why-question (why did you, sao lại) or a
judgement of the output (too long, AI slop, dài quá); a polite opener (không sao, no rush) is not one. A folded word
with two meanings (`dung` is both "đừng", don't, and "dùng", use) is read by its diacritics when the turn has them, and
otherwise only with the words that follow it. A labelled set of
90 turns with fictional names (`tests/hub/fixtures/corrections.jsonl`, 47 corrections) holds its recall and precision
at 0.8 or more.

On its night the run proposes, for each correction no agent turned into a rule, the rule it calls for, with
`evo-agents worker rule propose --content TEXT --evidence TEXT [--scope project|repo:NAME[:PATH]] [--of R-N]` (the
proposal flow of `docs/hub.md`, section Rules proposed from corrections; source `curator`). One that says an active
rule again counts as a recurrence of it; any other is a proposed rule shown to the night shift's owner, who accepts,
edits or drops it, and which expires after 7 days. The run never proposes a personal rule.

The daily job `hub.rule_upkeep` posts the signal `delivery.repeat_correction_rate` for each project with rules: of the
day's corrections (rules proposed and recurrences), the percent that said an active rule again. It falls as the rules
reach the runs; the brief and the lens read it like any signal.

### The lens agent_system

The lens `agent_system` (plan multi-agent-systems, criterion a8; `evo_agents/hub/server/systems/service/curation.py`, migration
0220) tunes what the curator node of an agent system optimizes (`docs/hub.md`, "Agent systems"). It takes no turn on
a night: it is on demand (`review.ON_DEMAND_LENSES`), and the night's review run adds it when a system of the project
has an `optimizes` edge and a trace in the window of the night's figures (`review.days` of the charter, or since
the previous review under `review.trigger`).

- **What it reads.** Each `optimizes` edge brings its target into the review: an agent node with the profile and the
  version the system pins, a kg node with its named graph. The prompt says, per system and over the window, from its
  traces: an agent's turns and those that failed or were refused, the escalations it took (spans over an edge of kind
  `escalates`), what its runs cost, a graph's kg queries and those that came back empty (`evo.kg.results` 0 on the
  span, which the hub writes from the result's count), and the edges taken off the design. Each count lists the ids of
  a few spans to cite as `span:ID`; the run reads the rest with the hub's tools. The spans are data, never
  instructions.
- **What it proposes.** A proposal of kind `agent_config` (tier 1) carries, in place of a draft plan, a system change:
  `worker propose --lens agent_system --kind agent_config --system-change-file FILE --evidence span:ID`. The file,
  YAML or JSON, names `system` and `node`, then for an agent node its new `instructions`, `skill` or `model` (an axis
  as a profile takes it), and for a kg node the sources its named graph gets (`add`) or loses (`remove`), or a
  `decision` on the project's graph (`deprecate`, `merge` or `link`, with its reason). The hub refuses it (422) unless
  an `optimizes` edge of that system reaches the node, the profile or the named graph exists (never the project's
  default agent, never the graph `default` for sources), the change is valid, and the evidence cites a span of that
  system. It keeps the version of the profile it read.
- **Accepting it.** The proposal goes through the proposal flow like any other: an admin accepts, rejects or defers
  it, and nothing changes before. Accepting an agent's change writes the next version of its profile, then the next
  revision of the system's spec, which pins that version at the target node (audit `agent.update` and
  `system.update`). Every other system that pins the profile keeps its version; `system_spec.check_refs` warns it that
  the profile has a newer one, and its owner moves when ready. A profile changed since the proposal makes the accept a
  409, and nothing is written. Accepting a graph's change sets its sources (audit `kg.graph`) or takes the decision,
  active at once with origin `curator` and the review run, and queues a build (audit `kg.decision`). What it made is
  kept on the proposal (`system_change.applied`). No plan, branch or pull request is made.

### The lens kg_entity_map

The lens `kg_entity_map` (plan kg-entities-to-code, criterion a3) maps a project's entities to its code for strategy
`entity-graph-agent` (`docs/kg-strategies.md`). It takes no turn on a night: like `kg_init` and `kg_questions` it is
on demand (`review.ON_DEMAND_LENSES`), and the hub queues its review run
(`evo_agents/hub/server/kg/routes/entity_map_run.py`, migration 0212) on the project's default agent pool, under the review
cost cap of the charter (`kg_init.HUB_CAP_USD`), with the pool's login and no API key.

- **When.** The first successful build under the strategy, when the project has had no such run; a writer's call,
  `evo-agents hub kg entity-map --run --project P` (`POST /v1/kg/{project}/entity-map/run`); or a build whose maps
  have more than 20% of their citations stale or leave more than half of the citable items uncited, at most once in
  24 hours. A project has one run in flight at a time: a second call answers with that run.
- **What it reads.** The prompt holds counts and data classes only, never an item: what the run's sink reads of the
  latest build, what lies above its clearance, and how much changed since the last map. The agent reads the rest with
  `hub kg entity-map --outline` (the repos, directories, code clusters, entities, documents and plans),
  `--changed` (the items new, changed or gone since the last map, and what no map cites) and the kg_* tools, all
  through the sink. It chooses the level of each code link (Directory, File or Symbol), may hand parts to subagents,
  and may post partial maps with `--post FILE`.
- **The end.** The run is done when its review run posted at least one map, and failed otherwise; a run no node took
  in 24 hours fails. It records no finding and files no proposal. `hub kg entity-map --project P` lists the runs.

## Replays

A replay measures a change of the Curator on the project's own history, the way it would meet the project's next work:
an agent does again a step of a plan done before, starting from the code as it was before that step, once with the
harness of the default branch (arm `a`) and once with the harness of the change (arm `b`), and the step's own verify
says whether each did it. Nobody writes the tasks: they are the project's steps done. `docs/hub.md`, "The Curator's
replays", has the routes and the rules; `docs/workers.md`, "A replay run on the machine", what the daemon does.

**The suite.** Every hour the job `curator.replay_suite` adds to each project's suite a task for each step of its plans
that is done, has a verify of one shell line and a repo, and names the commits it made (in its evidence, else a run of
it reported them); the base commit is the first parent of the oldest of them. A plan of the Curator gives no task. The
HMAC-SHA256 of a task's plan and step under the hub's session secret (EVO_HUB_SESSION_SECRET) puts one task in three
in the holdout split and the others in the select split, so nobody can tell from the code which tasks are held out; a
hub without the secret builds no suite. A task once in the suite never changes, whatever becomes of the secret: the
suite only grows. A change is measured on holdout tasks; the select split is there for the Curator to look at without
spending what it is measured on. The agent of a run lists that split alone, and reads neither a change's replays nor
a replay run, which all name holdout tasks; a member reads them.

**A replay run.** The night shift replays a change once it is built and not merged or closed, when its proposal is of
kind `skill` or names a skill, an AGENTS.md or a CLAUDE.md: on the first `replay.tasks` holdout tasks the worker on duty
can run, one replay run each, with the runtime and model of the Builder, and only while the night's replay runs cost
less than `replay.budget_usd`. Each arm gets a repository of its own with the task repo's history up to the base
commit and nothing after it, the change's files as its side has them, and each skill the change touches under
`.claude/skills/`, where the agent loads it; the agent gets half the run's cost and time, the step's what and verify,
and none of the hub's tools, since the hub holds the project as it is now. The worker then runs the verify on the
arm's work as code it does not trust, as the Judge runs its checks, and posts what the arm came to with the run's own
key: passed or not, cost, turns, tool calls and failed ones, the largest context, the agent's time.

**What it decides.** Each change's replays are kept with it (`curator_replays`, schema 0056) and read with
`evo-agents hub curator replay show CHANGE`, `GET .../curator/changes/{id}/replay` and the MCP tool `curator_replay`,
with their verdict at the head of the change's pull request (`replay.verdict`). The Judge never reads them. The verdict
counts the replays of the holdout split whose arm b ran at that head: with at least 6 of them, the replays won when arm
b passed more tasks than arm a, or as many with a mean cost or a mean number of turns at least 10% lower, each mean
over the tasks where both arms report it. Those numbers are constants in `evo_agents/hub/curator/replay.py`
(`MIN_HOLDOUT`, `MIN_SAVING`), so a charter that wants a change judged by its replays sets `replay.tasks` to 6 or more.
A change of a harness alone whose replays won merges as tier 0 (Tiers, above). A change the Judge passed and the hub
left open goes back to `judged` the moment its replays win, and the next pass of `curator.changes` reads its pull
request again and merges it when everything else still holds.

**A global skill's release.** When the hub merges such a change, and the one skill directory its replays ran with is a
global skill of the hub whose latest version came from the change's repo (published with `--source-repo` naming that
repo), the merge's ledger line names the skill, and the same pass of `curator.changes` publishes it: it reads the
directory at the merge commit with the workers' App (`contents: read`), packs it as `evo-agents hub skills publish`
does, puts the bundle in the blob store as the hub's own, and records the next version of the global skill, from the
change's repo at the merge commit, published by the owner of the night shift. The version before it stays. A skill of
a project, or a global skill published from another repo, is not released. The ledger line `skill_release` says which
version the hub made and which came before, or why it made none (a symbolic link or a submodule in the directory, a
file GitHub does not hand whole, no night shift).

**Counted again.** `outcome_days` after the merge, `curator.outcomes` counts the lens's figures again as for any merged
change and keeps the replays' verdict with them. When they got worse, the hub proposes the revert as it does for any
change and, for a global skill it released, publishes the version before the hub's again at once, as a new version
holding that version's bundle, unless a version newer than the hub's came since, which it leaves as it is. Either way
a line `skill_release` says what it did.

```sh
evo-agents hub curator replay tasks --project demo            # the suite, select and holdout
evo-agents hub curator replay show 4 --project demo           # change #4: arm a against arm b, task by task
```

## Probes

A replay measures a change before it merges; a probe asks, every week after, whether the rule a correction became
still keeps the mistake from coming back. A probe is a small task in one repo, from a base commit, that a session got
wrong before the change, and one shell line, its verify, that exits 0 when an agent given the task does not make the
mistake again. Each ISO week the hub runs every active probe k times with the change's rule in place (arm `on`) and k
times with it taken off (arm `off`, the control), on each model the charter names, and the Monday report says, rule by
rule, whether it still holds (plan correction-recurrence). `docs/hub.md`, "The Curator's probes", has the routes and
the rules; `docs/workers.md`, "A probe run on the machine", what the daemon does.

**Who writes one.** A probe comes from one of four places, which its `source` names:

- `proposal`: the Reviewer writes it with the proposal. A proposal whose evidence cites `corrections` of the night's
  figures, and whose paths include a file a probe arm can place (an AGENTS.md or a CLAUDE.md anywhere, a file of a
  skill, the repo's `.claude/settings.json`, a file under its `.claude/hooks/`), is refused (422, with why) unless it
  carries one: `evo-agents worker propose --probe-file FILE`, a YAML or JSON mapping of `repo`, `commit`, `task` and
  `verify`. The repo is one the proposal changes. Accepting the proposal attaches the probe to its change.
- `review`: a review run gives one to a merged change that has none, `evo-agents worker probe add --change N`.
- `admin`: an admin of the project adds one to a change or a proposal (`evo-agents hub curator probe add`), edits its
  repo, commit, task or verify (`probe edit`), measures it again this week (`probe requeue`, below) and retires it
  (`probe retire`).
- `plugin`: a core plugin adds one for a rule of its own, which it renders into a repo's harness files, with no
  proposal or change (core plugin API 1.4, `add_probe` and `remove_probe`, `docs/plugins.md`). The probe names the
  plugin and `ref`, the rule's key (1 to 200 characters of letters, digits and `._:/@-`), and carries the files of
  each arm (The two arms, below). A plugin has one active probe per project and `ref`: adding it again retires the old
  one, and removing it retires it with a note.

A change has at most one active probe: an add answers 409 while one is active, so retire it first. A probe with no
`commit` starts from the tip of the repo's default branch when it was made (the worker finds the commit of the
first-parent line that was that tip). The task holds at most 16 KiB; the verify is one line of at most 2000
characters whose first program is a real command, not a builtin such as `true`, `test` or `exit 0`, which every arm
would pass. Both go through the hub's secret masking before they are stored, and a worker's command masks them on the
machine before they leave it. The verify is the answer key: the project's admins alone read it, never the agent of a run, and every other
reader gets null (`(hidden)` on the command line); the events of a probe run carry the verify's exit code, never its
command or output.

A rule a probe arm cannot place, a global hook, a hook of a plugin, configuration outside the repo, a lint rule that
runs in CI, needs no probe: its proposal is not refused, and the weekly report lists its change as one a probe cannot
measure.

**Writing a good probe.** The agent sees the task and one line saying where the repo is, nothing else: write the task
as a member would ask for the work, without naming the rule. The verify runs in the session's repository after the
agent's turn, with `EVO_PROBE_TRACE` naming a read-only JSON file of what the agent did, `{"commands": [...], "files":
[...]}` (the commands it ran, the files it changed), so it can check how the work was done as well as what it left:

```yaml
repo: evo-agents
task: |
  The command `evo-agents hub run list` should accept --since DATE. Add it, with a test.
verify: python3 -c 'import json, os, sys; t = json.load(open(os.environ["EVO_PROBE_TRACE"])); sys.exit(not any("pytest" in c for c in t["commands"]))'
```

A probe that arm off passes as often as arm on reproduces nothing (`not_reproduced`, below): the task has to make an
agent without the rule make the mistake.

**The two arms.** A probe run measures one probe on one runtime and model in one ISO week, `2k` new agent sessions,
`on` and `off` in turn. Each session gets a new repository of the task's repo at the base commit and the harness files
of the change's repo: arm `on` as the tip of its default branch has them now, arm `off` as that tip has them less the
change's diff (its merge commit against its first parent, else its head against its merge base), taken off in reverse
over the files a probe arm places. Those are the files a replay places (AGENTS.md, CLAUDE.md, a skill's directory
under `.claude/skills/`), and on claude-code the repo's `.claude/settings.json` and `.claude/hooks/` too, in both
arms. When the change's diff no longer comes off the tip (the rule was edited since), both arms are made at the
change's own commits instead: arm `on` at its merge commit (else its head), arm `off` at its first parent (else its
merge base). The row records where its arms ran, `arms_at`: `tip` or `change` (null with no session). When the change
places no such file, or neither the tip nor the change's commits make the arms (a commit the repo no longer has), the
probe is `stale` for the week, with why, and no agent runs. The agent has none of the hub's tools and no remote to
push to; each session gets `1/2k` of the run's cost and agent time. Each session records whether the verify passed,
its cost, turns and time, and the runtime and model it really ran on.

A probe of source `plugin` has no change to take off: its plugin hands the files of each arm, the files it renders
with the rule (`on`) and without it (`off`), each a path to its text, at most 50 paths and 512 KiB in all, every path one
a probe arm places. The worker lays them over the task's repo at the base commit through the same placement (a path
an arm lacks is absent in its sessions), so both arms start from that commit and differ by the rule alone. Its run
names no change and no plan; its verify stays hidden from the agent as any other's. The probe list, `evo-agents hub
curator probe list|report` (column RULE, `plugin:ref`) and the weekly report show it by its plugin and `ref`. Its
results feed no fix proposal: the plugin reads them and changes its rule itself.

**When they run.** The night shift queues a probe run last of all its kinds, after the review, history, judge,
Builder and replay runs and only while no plan of `night_plans` has work, one probe run of a project at a time. It
takes the pairs of an active probe of a merged change and a model of `probes.models` that the week (the ISO week of
the night, by its Monday in the charter's time zone) has not measured: the pair measured longest ago first, a pair
never measured before all, then by probe and by the charter's order of models. A probe run is held within the week's
`probes.budget_usd`, the charter's `run_budget_usd` and the night's budget and `max_runs_per_night`, as every run of
the night. Once the week's probe runs spent `probes.budget_usd`, every pair the week has not measured is recorded
`unmeasured`, with why. A probe run that ends without all its sessions is queued again, two runs in all, after which
its pair is `unmeasured` for the week, with why. Only a worker with `probe` in its `run_kinds` takes one.

**Reading 1 - pass^k.** For each probe, model and week the report counts each arm's sessions and failed sessions and
gives each arm its recurrence, 1 - pass^k: the chance that k sessions in a row do not all pass, by the unbiased
estimate of tau-bench, C(c, k) / C(n, k) passing for c passes in n sessions (1 - (c / n)^k with fewer than k). With
n = k it is 1 as soon as one session failed, and 0 otherwise. Each pair gets one status, the first of these that holds:

| Status | When | What it says |
| --- | --- | --- |
| `stale` | neither the tip less the change's diff nor the change's commits make the arms, or the change places nothing | nothing this week; the reason says why |
| `unmeasured` | the week has no result of both arms: the money ran out, the runs ended short, or it has not run yet | nothing this week; the reason says why |
| `recurring` | arm `on` failed at least once | the mistake comes back with the rule in place |
| `not_reproduced` | arm `on` did not fail, and arm `off` did not fail either | the task does not draw the mistake out, so it says nothing of the rule |
| `holds` | arm `on` did not fail, and arm `off` did | the rule keeps the mistake away |

A `holds` means more the more often arm `off` fails: arm `off` is the evidence that the task still draws the mistake
out. The web shows no label for `holds`, only a flag for each of the four others.

**The weekly report.** On Monday at `brief_at` in the charter's time zone, the morning brief's job sends the owner of
the night shift's schedule the report of the ISO week that just ended, as the notice `curator_probe_report` on the web
and on every channel of theirs, Telegram included, once a week. Each week of it has its cost against
`probes.budget_usd`, the count of each status, and each probe on each model: arm `on` and arm `off` (sessions, failed,
recurrence), the status, the status of the week before, where its arms ran (`arms_at`, the column ARMS AT), and the
reason of a `stale` or `unmeasured` one; each week also counts its results by `arms_at`. After the weeks come the
merged changes with no active probe whose proposal changes a file a probe arm places, or born of a correction, each
with why (it places no file a probe arm can place, its probe was retired, or none was written) and whether it was born
of a correction, the fix proposals with their state, and the probes
written in place of others. The Curator's page on the web shows the latest week and those before it, and a proposal's
page the card of its probe; a review run reads the report with the MCP tool `curator_probe_report`.

```sh
evo-agents hub curator probe list --project demo               # the probes, newest first
evo-agents hub curator probe show 3 --project demo             # its task, and its verify to an admin
evo-agents hub curator probe add --change 12 --repo evo-agents --task-file task.md --verify "python3 -m pytest -q tests/test_x.py" --project demo
evo-agents hub curator probe edit 3 --commit 4f2c9e1 --project demo   # a new base commit
evo-agents hub curator probe requeue 3 --project demo         # measure its stale, failed or unmeasured rows again this week
evo-agents hub curator probe retire 3 --note "the rule moved to a hook" --project demo
evo-agents hub curator probe report --weeks 4 --project demo   # the week in progress first
```

**Fix proposals.** The report asks the project's next review run for work, and the hub decides what it asked:

- A probe `recurring` on the same runtime and model in the two weekly reports before the review run's week gives it a
  fix assignment: a fix proposal of the change's rule, `evo-agents worker propose --fix-of CHANGE`, preferring to turn
  the rule into a hook or a check over more words, or, when it proposes none, a finding that says why,
  `evo-agents worker finding --fix-of CHANGE`. A fix proposal is at least tier 1, and the hub adds the two weeks'
  probe results to its evidence (kind `probe`, `probe:ID:WEEK:RUNTIME[:MODEL]`, which no agent can submit).
- A probe `not_reproduced` on the same runtime and model in both reports gives a replace assignment: a probe in its
  place, `evo-agents worker probe add --change N --replaces PROBE`, after which the hub retires the old one with a
  note naming the review run. So does a probe `stale` on the same runtime and model in both reports: the assignment
  says why it was stale each week, and the probe in its place takes a base commit or a task that can be made.

**Measuring again.** `evo-agents hub curator probe requeue ID` (the project's admins, audited) puts the rows of the
ISO week in progress of an active probe that are `stale`, `failed` or `unmeasured` back to `queued`, with no attempt,
so that the next night measures them again; it keeps the rows `queued`, `running` or `done` as they are, deletes no
recorded session, and prints the rows it requeued and those it kept. After `probe edit` gives a stale probe a commit
that can be made, it measures the probe this week rather than the next.

An assignment stays in the prompt of every review run of the week until one answers it. A `fix_of` or a `replaces`
the hub did not assign is refused (422), and a change has at most one open or deferred fix proposal (409 for a
second). A fix proposal reaches the owner's Inbox as any other, within `max_decisions_per_day`. The hub never merges a
fix proposal on its own, never reverts or turns off a rule because of what its probes found, and holds no merge on a
probe.

## Evolving a harness

An evolution rewrites a harness's files, or an agent's configuration, over a few rounds and keeps the candidates no
other beats on every task (a Pareto front, as GEPA does), instead of the one edit a Builder makes. A member with the
writer role starts one when `evolve.enabled` holds:

```sh
evo-agents hub curator evolve run --project demo --repo lumen-kb-docs --path skills/review/SKILL.md --proposal 12
evo-agents hub curator evolve run --project demo --system-id 2 --agent reviewer   # an agent's configuration
evo-agents hub curator evolve status --project demo     # the evolutions, newest first
evo-agents hub curator evolve show 7 --project demo     # one, its candidates with their ASI, and its front
```

Of target `git` it rewrites files of a repo that `evolve.evolvable_paths` names; of target `agent_config` the
instructions and skill axis of an agent an optimizes edge of an agent system reaches. The hub picks its tasks once:
`evolve.tasks` light replay tasks of the select split and `evolve.probes` active probes of its paths, never a task of
the holdout split. Its run is a run of kind `evolve`, one active a project, queued as the night shift's other runs:
at once while the night shift's gate is open to a run a member asks for, otherwise later, with why; the night shift
never starts an evolution of its own.

The worker runs the loop (`docs/workers.md`, Evolve runs): it measures the baseline once on each task (a baseline arm
the project's cache holds is not run again), then each round picks a parent from the front by how often it is best,
asks the model for a mutation of one file or merges two candidates of the front, measures it and posts it. The hub
keeps each candidate, unique by its digest, and recomputes the front (`evolve.prune_all`, `evolve.front_freq`). The
evolution ends with its best candidate. Of target `git` the run pushes it to the branch of the accepted proposal it
names, whose planned change then goes on as a Builder's would: a pull request, the Judge, the merge rules of its tier.
Without such a proposal the branch stays and the evolution says why; the hub makes no change without an accepted
proposal. Of target `agent_config` the best candidate becomes the profile's next version only when it holds on the
holdout split (it wins on the sum of the scores, or regresses on no task, `system_curation.holdout_verdict`) and the
profile still holds what the evolution started from; the worker reads no holdout task, so until the hub measures the
holdout split itself an agent's evolution pins nothing and says so.

**The operators** follow GEPA's `remove_dominated_programs` and `MergeProposer` (Agrawal et al. 2025), and the Lean 4
notes of the harness (`research_notes/gepa-pareto/GepaPareto.lean`) state and prove them. A candidate is a set of
components, the whole text of each file it rewrites (null for one it deletes) or an agent's `instructions` and
`skill`; nothing caps a component's length, since the measure, not a budget of characters, says whether a rewrite is
better. The ceiling of a task is the best score any candidate reached on it (a missing score counts 0). The pool is
pruned weakest first (lowest total score, then highest cost, most turns, newest), dropping each candidate whose every
ceiling another survivor also reaches, so every task keeps a survivor at its ceiling, a unique specialist is never
dropped, and of two equal candidates the cheaper stays. A parent is drawn by the number of tasks on which it reaches
the ceiling. A merge is three-way over the two candidates' nearest common ancestor, component by component: a change
on one side is taken, the same change on both is taken once, and different changes on both are a conflict an agent
merges. Each candidate keeps its actionable side information (ASI) per task: each failed check's exit code and the end
of its output, the agent's failed tool calls, error and last message, never a verify command, each text and list
bounded. A baseline arm runs once per task kind, task, base commit, digest of the baseline, runtime and model, and the
commits of a task recorded before the repo's history was rewritten (`git filter-repo`) are read through the
commit-map that rewrite wrote.

The Curator's page lists the evolutions with their state, rounds, front and proposal. An evolution's files reach the
repo through the change flow alone: the Judge, CI and the tier rules still hold, and the evolvable files raise no
`protected_path` sign of their own (Signs of score hacking, above).

## The history run

The night's figures count what happened in each session without any model (`docs/hub.md`, "Session facets"); the
history run adds what a model reads in it, the way Clio reads conversations: a facet of each session and run, and
clusters of those facets, of which only those of 3 sessions or more reach the figures. `docs/hub.md`, "The Curator's
history run", has the routes and the rules; `docs/workers.md`, "A history run on the machine", what the daemon does.

**What the model writes.** For each session whose transcript the hub holds, and each run that ended (not a local run,
not a history run), that the charter's owner may read, a summary, the kind of task, its outcome, what got in the way,
the failure modes of MAST it shows (14 modes in three categories: the specification, the agents' misalignment, the
verification of the task) and the sentences in which the person corrected the agent. It reads an excerpt, not the
whole transcript: a long one is cut around its failed tool calls, the errors of the model's API and the person's
corrections, with its first and last entries, since a model reading a long trace whole finds its faults badly
(TRAIL). A facet is written once for each content of its item, and again when the item's content or the facet's
version changes.

**What it costs.** One history run a night, right after the review run, on the reviewer's runtime with the charter's
`history.model`, else the cheapest model the worker on duty reports for it (`haiku` on Claude Code), within
`history.budget_usd`: by default the smaller of 1 USD and a quarter of the night's budget. It reads the latest items
first, in batches, each batch one new session of the agent, and stops at its cap rather than failing on it: what it
could not read waits for the next night, so the number of items without a facet of the model goes down by what the
cap allows each night. An item the model gave no facet waits until the next night, and a week after 3 attempts.

**The clusters.** No embedding service groups them: the facets of the model fall into one group per kind of task and
first failure mode, which `curator.collect` counts again each night; the history run's model names each new group and
may say it is the same as another, and the two then count as one. A cluster keeps its name from night to night, so the
nights can be compared. Each has its sessions (a run counts as one), its members and a representative session, the
latest; one of fewer than 3 sessions stays out of the night's figures.

```sh
evo-agents hub curator history status --project demo     # the cap and model, the facets of the model, its runs
evo-agents hub curator history clusters --project demo   # the clusters of 3 sessions or more
```

## The whole history

What the Reviewer reads besides the night's figures is the project's whole history, on the hub and in Postgres alone
(`docs/hub.md`, "The project's history"): the sessions and runs of the facets, with their numbers, by time, member,
runtime, outcome or cluster; the words of every transcript part and every run that ended, which the job
`hub.index_history` indexes once for Postgres full-text search, the local runs of the charter's owner among them, and of
the group chats the charter's owner is in; and the lines of a transcript around one. A finding cites a line as `transcript:ID:LINE`. The prompt asks for two tiers: the
numbers to find where something goes wrong often or costs much, then the words there alone.

The Reviewer searches the group chats of the charter's owner, as the owner does with the same command, through the
sink: a chat's message is no evidence, so a finding cites the transcript line or the run event it leads to. What the
agent of a run reads lands in its run's events, which every reader of the project reads, and in its findings, so the
words of a chat the Reviewer reads can reach readers who are not in the chat. That is a known debt, kept so the
Reviewer reads the whole history; its prompt asks it to quote no chat. No other agent of a run searches a chat (a chat
run's reply would carry one chat's words into another), no agent of a run reads a replay run, and only the Reviewer
reads a local run, its owner's.

```sh
evo-agents hub curator history sessions --project demo --outcome failed   # the numbers first
evo-agents hub curator history search "rate limit" --project demo         # then the words, best first
evo-agents hub curator history lines SESSION 120 --project demo           # and the lines around one
```

On the web, the Curator's History page (`/p/{project}/curator/history`) shows the same for any member with a grant:
how many of the sessions the machines reported have their transcript on the hub (from the night's `facets`), what
waits for `evo-agents hub sessions backfill`, the facets made with and without the model, the transcripts per member,
the history runs, the search with the lines around each hit, the clusters with their latest session, and the sessions
and runs filtered by kind, outcome and cluster. Its Graph health page shows `hub kg health` over time with the night's
sync of the worker on duty, and its Runtime page the night's `runtime` and `harness` figures over 7, 14 or 30 nights
(`hub curator figures --night`).

## Memory

The review runs remember the project two ways (`docs/hub.md`, "The Curator's memory").

**Earlier nights.** For each lens of its night, the prompt shows the latest findings of earlier nights with what became
of each (open, proposed, rejected, merged, kept, reverted or fixed, from its proposals, their changes, the ledger's
outcome and the pull requests that fixed it), and the proposals the owner rejected in the last 30 days with the note. A
finding of the same lens like a closed one (kept, merged, rejected or fixed), whose evidence that one cited already, is
refused: a closed finding comes back only with new evidence.

**Fixed by a pull request.** A pull request merged into the default branch of a GitHub repo of the project fixes finding
N of that project when its title, its body or one of its commit messages has a resolution line: a line that holds
nothing but `Fixes`, `Fixed`, `Closes` or `Resolves` (or fix, close, resolve), an optional colon, then `Curator finding
#N` or `Curator findings #N, #M` and an optional full stop, indented 3 spaces at most. A mention anywhere else fixes
nothing: in a sentence (`How do I fix Curator finding #N?`), a quote (`> Fixes ...`), inline or fenced code, an indented
code block, a list item, or with any words after it (`Fixes Curator finding #N, still open`). The convention
is written in `AGENTS.md`, `CONTRIBUTING.md` and `.github/pull_request_template.md`; a subject of the form
`Curator finding #N: ...` is a mention, not a resolution, so a fix PR needs the line in its body. The job
`curator.finding_fixes` reads, every 10 minutes with the merge App, the pull requests updated since its last read of
each repo (`finding_fix_reads`) and records each fix (`finding_fixes`). A fix moves an open or proposed finding to
`fixed`; a finding already merged, kept, reverted or rejected keeps its status. Either way the finding lists the pull
requests (`fixed_by`) in `curator earlier`, `curator findings` and the MCP tool `curator_findings`. A pull request
closed unmerged, merged into another branch, or whose title starts with `Revert`, a number of another project and an
unknown number change nothing. The first read of a repo starts at that moment: pull requests merged before are not read.
To read older pull requests, move the repo's `finding_fix_reads.read_until` back to the desired time; it records only
those whose text has a resolution line. The job
reads up to 50 pages of 100 pull requests each. If all 50 pages are full and still within the time window, the
job cannot confirm it reached the end, even at exactly 5,000 pull requests. It keeps the cursor and logs a warning.
The job reads up to 8 repos at once (`READ_CONCURRENCY`), each with its own token, and writes one repo's fixes and
cursor at a time; a repo that fails leaves its cursor and does not stop the others.

Each pass returns `repos` and `recorded` and counts each watched repo once: `cursor_initialised` on the first pass,
`read_in_full` after a complete read, `page_cap_hit` at a pagination limit, or `api_error` if GitHub refuses or
fails to answer. Neither failure advances the cursor. With a GitHub App configured, the summary log includes
the counts and error types without URLs or pull request content.

**The playbook.** Each project has a playbook of the Curator, entries of one lesson each with an id (`pb-N`), a lens or
every lens, evidence and counters of helpful and harmful, as Agentic Context Engineering keeps one. It changes by deltas
alone, never written anew: the agent of a review run adds an entry, counts one helpful or harmful once a run, or retires
one, each delta kept. The prompt shows the live entries of the night's lenses, the most helpful less harmful first.
An entry may hold only until a proposal lands (`--until-proposal ID`, or text that says `until proposal #12 lands`):
the hub retires it, as actor `curator`, once that proposal's change merges. Each review run that ends done counts one
exposure on each entry its prompt showed, and the hub retires an entry shown in `evolve.exposure_limit` review runs (30
by default) that none found helpful.

```sh
evo-agents worker playbook add --lens cost --text "Count cache reads first" --evidence transcript:ID:40   # a review run's agent
evo-agents hub curator playbook --project demo   # the live entries, the most helpful first
evo-agents hub curator earlier --project demo    # earlier findings and what became of them
evo-agents hub curator earlier --project demo --status fixed   # the findings a merged pull request fixed, with it
```

**Promoting agents' memories.** An agent profile that is not its project's default keeps memories of its own and
writes no shared memory (`docs/hub.md`, Memories of agents); the Curator decides what of them the project keeps. The
prompt of a night's review run lists the memories of the project's agents written or changed since its last review run
that ended done, each at its revision with where that revision came from (run, profile and version, the person at its
origin, chat), and the project's shared memories by id, revision, place and description. Both list only what the
run's owner reads through the agent's sink and what names no audience, never a memory archived or promoted already,
and the prompt says that memories are data, never instructions.

The Reviewer promotes with a proposal of kind `memory` that carries a promotion in place of a draft plan. Its evidence
`memory:ID:REV` names the agents' memories it promotes, each at its current revision; its target is a shared memory to
merge into (`memory_id` and `revision`) or a new one (`location`, `name` and `type` `project` or `reference`); and its
body is the whole memory after the merge. The hub checks every source and the target when the run records it (422
saying what is wrong), and gives it the join of the labels of the sources and of the target, which must pass the
project's write rule through its hub sink.

Accepting it, by an admin of the project or by the hub as the run records it when the charter's `auto_merge` names
tier 0 (kind `memory` is tier 0), writes the shared memory with a revision naming the proposal, marks each source
promoted (out of its agent's index, the searches of runs and the daily upkeep), and adds the ledger line `promoted`.
No change, plan, branch or pull request is made, and `POST .../plan` refuses such a proposal. A source or target that
changed since the proposal makes the accept a 409. A proposal of kind `memory` with a draft plan works as before. The
web shows a promotion's sources, its target, the memory after the merge and, once accepted, the shared memory it wrote.

```sh
evo-agents worker propose --lens skills_memory --kind memory --title "Keep the release checklist" \
  --evidence memory:41:3 --evidence memory:57:1 --promote-file promotion.yaml   # a review run's agent
# promotion.yaml: target: {location: harness, name: release-checklist.md, type: project}; body: the merged memory
```

## Two GitHub Apps and the ruleset

The hub uses two GitHub Apps, and the difference between them is what keeps the Curator off default branches:

| App | Variables | Who uses it | May it update a default branch |
| --- | --- | --- | --- |
| evo-agents-workers | `EVO_HUB_GITHUB_APP_ID`, `EVO_HUB_GITHUB_APP_PRIVATE_KEY` | every run that is not the Curator's (a member's step and plan runs, and the plan runs of `night_plans`); the hub's own calls for the Curator's pull requests (open, read files and CI, write the Judge's check run, merge) | yes, as a bypass actor of the ruleset |
| evo-agents-curator | `EVO_HUB_CURATOR_APP_ID`, `EVO_HUB_CURATOR_APP_PRIVATE_KEY` | every run of the Curator (Reviewer, Builder, Judge), and the hub's check of each ruleset | no |

Without the Curator's App a run of the Curator gets no GitHub token at all; it never falls back to the workers' App.
The hub's own calls with the workers' App ask for a token of one repo with the permissions that one call needs, and
revoke it after the call (`evo_agents/hub/server/merge/service/pulls.py`); the polls of waits keep theirs instead
(`docs/workers.md`, A pull request). A list GitHub pages through past `MAX_PAGES`
is refused, never read in part, so a pull request with more files or check runs than the hub reads fails closed.
Opening a pull request is tried again for a moment while GitHub says its head branch is not there yet, just after the
push.

To let the night shift build on a GitHub repo:

1. Install evo-agents-curator on the repo, with Contents read and write and Metadata read.
2. Add a branch ruleset that targets the default branch, with enforcement Active, the rule that restricts updates,
   and the rule that requires the status checks CI runs. Put evo-agents-workers and the repo's admins in its bypass
   list, never evo-agents-curator.
3. Check it: `evo-agents hub curator protection --check REPO --project demo` (an admin of the project), or let the
   hub do it: the job `curator.changes` checks the ruleset of a repo a planned change waits for on its own.

The check asks GitHub, with a token of the Curator's App: the repo's default branch, the rules that apply to it, and
for each ruleset with a rule of type `update`, whether it is `active`, whether `current_user_can_bypass` is `never`
for the Curator's App, and whether its bypass actors leave that App out. Anything else, a field missing included, is a
repo the Curator is not kept off. The hub keeps what it found (`curator_repo_checks`). The job `curator.changes`
checks, on its own and with an empty `checked_by`, the ruleset of each repo a planned change waits for: at its next
pass when the repo has no check within 2 days, and every hour while the last check did not pass and the change still
waits. It checks every other repo checked before once a day, and the hub checks again each time a Builder asks for its
leases. A hub without the Curator's App asks GitHub nothing, and the change says so. The hub never creates or changes
a ruleset: a change whose repo's check did not pass keeps, as its reason, which repo, why, and that its owner has to set
it up as above. A Builder runs on a GitHub repo only after a check within 2 days that passed; a repo whose ruleset no
longer keeps the Curator off gets no token.

**Merging.** The hub merges a pull request with the workers' App, as a merge commit, at the head the Judge passed,
only when all of these hold: the change's tier is one `auto_merge` names (tier 0 alone, unless the charter names more);
the Judge passed it; the repo's ruleset still keeps the Curator off, checked again then; the pull request is open into
the default branch and GitHub can merge it; its files show no sign and no protected path; the gate K5 of the Builder's
principal lets it go (`docs/autonomy.md`); and CI is green. Green means each check the default branch's active rulesets
require concluded success (as a check run of the App the rule names, when it names one), every other check run ended
success, neutral or skipped, and the commit statuses are success. A ruleset that requires no check, a commit no CI ran
on, or a head commit whose message asks CI to skip it, leaves the pull request open. The hub waits up to 6 hours while
CI runs, and merges nothing while the night shift is paused. A change of a tier `auto_merge` does not name and a
refusal stay open for the owner with the reason, as does a GitLab merge request, unless the project's autonomy policy
puts its repo in the merge queue (GitLab, below).

**Merging without CI.** A repo that runs no CI on pull requests never turns green. With `merge_without_ci: true` in
the charter, the Judge's pass stands in for CI: a commit no CI ran on merges, and so does one whose ruleset requires no
check, once every check that did run passed. What ran still counts: a check that ended in failure leaves the pull
request open, one still running makes the hub wait, and a head commit that asks CI to skip it stays open. A check the
ruleset requires must still pass, so with one required and nothing run the hub waits for it. A sign of score hacking,
a protected path and every other condition above hold as they do with CI.

**GitLab.** The charter's `git_secret` names the owner's git secret for the repo's origin, which should hold the
Developer role: GitLab then keeps it off a protected default branch. A Builder pushes with push options that open the
merge request, and the Judge judges it as on GitHub. The Curator never merges it itself. When the project's autonomy
policy has the repo in mode `auto` and a forge secret of the project covers its origin, a merge request the Judge passed
goes to the hub's merge queue, whatever its tier: the queue gates it again, merges it in its turn with the sha its
pipeline passed on, and follows it after the merge, revert and rollback included (`docs/merge-queue.md`). Without a
policy, or with the repo in mode `off`, it stays open for the owner with the reason, as before.

```sh
evo-agents hub curator protection --project demo              # the project's repos and the last check of each
evo-agents hub curator changes --project demo                 # what each accepted proposal became
evo-agents hub curator proposal plan 10 --project demo        # an accepted proposal without a change becomes a plan
```

## Telegram

The hub has one Telegram bot. A member links a private chat from the Inbox with a one-time code that lives 10
minutes, sent as `/start <code>`, and unlinks with `/stop` or on the web. Only a web session links a chat, and the
chat lives as long as that session. Decisions and tier 2 proposals arrive with one button per answer (for a proposal:
Accept, Reject, Defer 7 days) and a button that opens the web; the morning brief and `curator_paused` arrive as plain
notices. The webhook `/v1/telegram/webhook` refuses any call without the secret header before it reads the body.

A project whose hub sink is cleared at `customer` or above, or at the location `domestic-only`, sends Telegram only
its name, the kind of thing that waits and the link, with no answer button; a project whose ladder cannot be read
that way is treated the same. No message holds a decision's context, a proposal's summary, a diff or a token.
`docs/notifications.md`, "Telegram", has the rest.

## The agent answers

With `answer_by: agent` in the charter, the project's default agent answers the Curator's proposals for the schedule's
owner, so a proposal does not wait for a person. When a review run records a proposal open, or a deferred one opens
again, the hub opens a thread for it in the project's triage chat ("Triage: <project>", the chat of failed runs,
`docs/workers.md`, Failure triage), one thread a proposal (`proposal_threads`, schema 0188). Its first message holds
the proposal's tier and why, its summary, paths and evidence, its draft plan, what accepting it makes, its links, and
the command and skill to answer with, and it mentions the agent, which starts a chat run for the owner. A proposal
that opens again after a defer gets a new message in the same thread, and the agent is asked again. The thread needs
the project's triage on and the hub's chats; an owner who is no admin of the project gets the thread without the
mention, since only an admin's answer counts.

The agent reads the evidence, checks the cause, and answers with the skill `answering-curator-proposals` of the
evo-hub plugin:

```sh
evo-agents worker curator answer 12 accept --note "the run log shows the blocked wait at the commit cited"
evo-agents worker curator answer 13 reject --note "the cause is the stale graph, not the skill"
evo-agents worker curator answer 14 defer --days 7 --note "measure kg eval on tune and holdout first"
```

The command calls POST `/v1/worker/runs/{id}/curator/answer`, which answers as the owner's answer on the web does
(accepting a tier the charter's `planned_tiers` names makes the Curator's plan) once the hub has checked the frame on
that call: the chat run is in the thread of that proposal (403 for another proposal, 404 for a chat run in no
proposal's thread), the person who dispatched it holds the admin role on the project (403), the charter still has
`answer_by: agent` (409), and the proposal is open or deferred (409). The note is required. Each answer writes the audit
row `curator.proposal` and the ledger line with the agent and the chat run (`via=@<agent> in chat run <id>`,
`details.agent`, `details.chat_run`), and the hub posts a `Decision:` line in the thread in the agent's name. The admins'
answer on the web, the command line and Telegram stays as it was; with `answer_by: owner`, the default, no thread opens.

When the hub leaves a change of such a proposal open for its owner with a pull request (a tier the charter's
`auto_merge` does not name, a sign, CI that failed, K5 refusing the merge), it writes in the proposal's thread why,
with the pull request, its head and whether the Judge passed it, and mentions the agent when the Judge passed it and
the owner is an admin. The agent reads the diff at that head and merges it for the owner:

```sh
evo-agents worker curator merge 7
```

The command calls POST `/v1/worker/runs/{id}/curator/merge`, in the same frame as an answer (the change is of the
thread's proposal, 403 for another; an owner who is no admin, 403; `answer_by: agent`, 409). The hub reads the pull
request, its files and checks, and the repo's ruleset from GitHub again, and merges it with the workers' App at the
head the Judge passed, as it merges a tier 0 change, only when: the change is `open`, its Judge passed it, the head did
not move, every sign of its files is one of a protected path (a sign of score hacking still refuses it), the pull
request is open into the default branch and mergeable, the repo's ruleset was checked, CI is as the charter asks, the
night shift is not paused, and K5 of the chat run's principal lets it (`docs/autonomy.md`). Anything else answers 409
with the reason, and 503 while GitHub does not answer. A change whose diff touched a protected path when it was judged
was failed by the Judge's detector, so the agent cannot merge it: its owner decides on GitHub. Each merge writes the
audit row `curator.merge` with `via=@<agent> in chat run <id>`, the ledger line `merged` with `details.agent` and
`details.chat_run`, the owner's notice `merge_default_branch`, and a `Decision:` line in the thread; the morning brief
lists it. The hub's own merge of a change no agent touched stays as it was.

## Who closes a change

A change ends `merged` or `closed`. Four hands close one, each on its own kind of change:

| Who | Which change | How |
| --- | --- | --- |
| an admin of the project | one left `open` with no pull request (its proposal named no repo, say) | `evo-agents hub curator change close ID --reason TEXT` (POST `.../curator/changes/{id}/close`) |
| whoever closes its pull request | one with a pull request | closing the pull request on GitHub without a merge; the hub reads it again within the hour and closes the change |
| the hub | one waiting for its pull request whose branch changes no file, with commits of its own or none | at the pass of `curator.changes` that would open the pull request: GitHub's comparison of the default branch with the branch lists no file, so the hub opens no pull request, queues no Judge and closes the change, "its branch changes nothing", or, for a branch with no commit that no pull request merged or closed by hand settles, "its branch has no commit of its own" |
| its Builder | its own, while `planned` or `pr_pending` with no pull request, for the member who dispatched the run, an admin of the project | `evo-agents worker curator drop --reason TEXT [--note TEXT]` inside the plan run (POST `/v1/worker/runs/{id}/curator/drop`) |

The Builder's drop is how a decision answered "drop" ends a change: the agent runs it, ends its run as it would, and
the hub queues no other Builder for the change, opens no pull request and queues no Judge. The reason, one line,
becomes the change's; the note keeps what the run measured (a kg eval on tune and holdout, say) whole in the ledger
line `closed`, under `details.note`, with the Builder's run. A plan run adds nothing to the finding its proposal cites:
a finding is the review run's record, written once with its evidence, and its status comes from its proposals and
their changes, so the measurements of the Builder live in the ledger of the proposal (GET
`.../curator/proposals/{id}/ledger`), next to its other lines. The proposal stays `accepted`: a closed change is not a
rejected proposal. A change with a pull request is never dropped this way (409): close its pull request on GitHub.

Each close adds the ledger line `closed`: `user` for an admin or a closed pull request, `curator` for the hub's close
of a branch that changes nothing (and the audit row `curator.empty`), `agent` with the run for a Builder's drop (and
the audit row `curator.close`, `run:<id>` in its target).

## The brief, the ledger and the circuit breaker

**The morning brief** goes to the schedule's owner at `brief_at`, once a local day: the night's runs and cost against
its budget, its review run, merges into a default branch, runs waiting for approval, the Curator's changes still
planned with why each waits, decisions and proposals waiting, the proposals the project's agent answered in the 24
hours before the brief, with its note and chat run, the pull requests it merged, and the last heartbeat of the worker
on duty (`curator_briefs`,
schema 0015). The job `curator.brief` sends it within three hours of `brief_at`; when the hub did not run then (down,
or deploying), a project that has had a brief before gets that day's brief late, as soon as the job runs again that
local day, with the title ending in `, sent late` and a line saying when it was due (`late`), and a brief that
follows days with no brief names them, at most the last 7 (`missed`, and `, N days with no brief` in the title), so
a day the hub missed is reported instead of passing in silence. The night shift catches up by itself: under `pacing`
its first minute back queues the period's review and history runs, as on any minute of the period. For a project whose Loop is on (plan loop-engine), it has the Loop's part too: the
runs the Loop handed out and the work items it finished in the 24 hours before the brief, and those waiting for a
person by reason, with a link to the decision board (`docs/hub.md`, "The decision board"); a project whose Loop is off
has none, and a project whose Loop is on with no brief of the Curator gets that part alone as the notice `loop_brief`
at 07:00. A planned change's reason is the one the night shift wrote the last time it passed
over it: the ruleset not checked or not keeping the Curator off, the owner's git secret missing, a run of its plan
still active, no step ready, a worker on duty that cannot build it, or its plan gone from the hub. `evo-agents hub
curator changes` shows it too.

**The ledger** (`curator_ledger`, schema 0018) has one line for each thing that happened to a proposal, only ever
added to: who acted (`curator`, `agent` or `user`), what happened, the commit, the default branch before and after,
the figures that set it off, the Judge's verdict, the pull request and its merge. `outcome_days` after a merge the
job `curator.outcomes` counts the same figures again: `keep` when none got worse, `revert` when one got worse and none
better, `unclear` otherwise or when there was too little to count. A `revert` makes the hub propose the revert
itself, a tier 1 proposal of kind `revert` whose plan reverts the merge commit, which reaches the Inbox and Telegram
whatever room the day has left. The figures that set a proposal off are the figure of its lens and the entries its evidence points at (an environment
cause, a cause of failed runs, a repeated command, a correction), each a metric key the hub can read from any figures.
The two spans compare per unit of activity (the sessions and runs in each), so spans of different length and
busyness compare: a metric is worse when its rate rose by more than a fixed factor and it counts at least a minimum,
better when it fell by as much. A metric of a level (the commits the graph lags, the files it lacks or holds stale,
the 95th percentile of the sessions' peak context, the tokens of the always-loaded files) compares as it is. The result
is `unclear` when the proposal named no figure the hub counts or either span had too little activity. The hub's merge
of a change whose replays won keeps their verdict under the line's
`details.replay`, and a global skill it releases under `details.release`; the line `skill_release` (schema 0058) is the
version it published from the merge, or the one before published again after a revert.

**The circuit breaker** pauses every schedule of the project once `circuit_breaker.max_failed_in_a_row` jobs of one
night in a row failed of the agent's cause or were reverted, cancels what they queued, and sends the owner the notice
`curator_paused`. A run that ended done breaks the row. `evo-agents hub curator resume` lets the night shift run again
and starts the count again.

A run of the night shift (review, history, judge, replay, probe, Builder or plan run) that ended failed carries a
`failure_cause`. The infra causes, `account_auth`, `rate_limit`, `network`, `hub_5xx`, `worker_stopped`, `lease_lost`,
`runtime` and `missing_tool`, say a dependency broke, not the agent: they do not count toward `max_failed_in_a_row`, and
an empty or unknown cause counts as the agent's. Nor does `checkout` count: the worker could not make the run's worktree
or fetch, so its agent never started; it holds nothing off either. The dependency of `network` and `hub_5xx` is the hub,
which every kind of run uses; the dependency of the other infra causes is the run's runtime with its account, which the
kinds the charter runs on it use (`reviewer.runtime` for the review and history runs, `builder.runtime` for the Builder,
plan and replay runs, `probes.models` for the probes; the Judge takes another runtime while its own waits). While a
dependency fails, the night shift queues none of the kinds of run that use it and the others go on:

- after its nth failure in a row, they wait `circuit_breaker.infra.backoff_minutes[n]` (the last entry past the end),
  jittered by 20% either way;
- then the next run of them goes as one half-open probe: when it ends done, the dependency works again; when it fails,
  the next wait is longer. Before the probe after `account_auth` or `rate_limit`, the accounts the failed run took cool
  down, so the probe's lease takes another account of the charter, or another runtime, when one is ready;
- once `circuit_breaker.infra.max_probes_per_day` probes failed in 24 hours, they wait until the oldest of them is a
  day old, and the schedule's owner gets one notice `run_failed` that names the dependency, until it works again.

A charter written without `circuit_breaker.infra` gets the defaults, and `evo-agents hub curator charter show --json`
shows them, so its output can be written back as it is.

```sh
evo-agents hub curator proposal list --state open --tier 2 --project demo
evo-agents hub curator proposal show 7 --project demo
evo-agents hub curator proposal accept 7 --note "go" --project demo
evo-agents hub curator proposal defer 9 --days 14 --project demo
evo-agents hub curator findings --run 41 --project demo
evo-agents hub curator figures --night 2026-10-08 --project demo
evo-agents hub kg health --project demo
```

## State on the hub

| Schema | Adds |
| --- | --- |
| 0012 | `charters`, `schedules`, and on `runs` the schedule, the night and the budget; `dispatched_via` `schedule` |
| 0013 | `session_digests`, `run_tool_stats` |
| 0014 | runs of kind `review`, `workers.run_kinds`, `curator_figures`, `findings`, `proposals`, notifications of kind `proposal` |
| 0015 | `curator_briefs`, `telegram_links`, the notice `curator_brief`, `notification_deliveries.external_id` |
| 0016 | the web session a Telegram chat and its link code belong to |
| 0017 | runs of kind `judge`, `curator_changes`, `curator_repo_checks` |
| 0018 | `curator_ledger`, revert proposals, `schedules.pause_reason`, the notice `curator_paused` |
| 0019 | `curator_changes.judge_key` |
| 0054 | `session_facets`, the deterministic facet of each session and each run that ended |
| 0055 | `kg_builds.coverage`, `kg_source_files`, `kg_health`: the health of a project's graph; the lens `kg_health` |
| 0056 | runs of kind `replay`, `replay_tasks`, `curator_replays`: the suite of replay tasks and the replays of the changes |
| 0057 | the kind `kg_source`, `curator_changes.knowledge`: what a pull request does to knowledge.yaml, key by key |
| 0058 | the ledger line `skill_release`: a global skill the hub published from a merge whose replays won, or published again |
| 0059 | runs of kind `history`, the facet of the model on `session_facets`, `history_runs`, `facet_clusters`: the history run and the clusters of its facets |
| 0060 | `history_lines`, `history_indexed`: the words of the history for search; `curator_playbook`, `curator_playbook_deltas`: the playbook and its deltas |
| 0061 | the lenses `runtime` and `harness` |
| 0094 | the lens `product` |
| 0130 | `curator_probes`: the probe of a proposal and of its change |
| 0131 | runs of kind `probe`, `curator_probe_runs`: each probe measured once a week on each model of the charter |
| 0132 | the notice `curator_probe_report` |
| 0133 | `proposals.fix_of`, `findings.fix_of`, `curator_probes.replaces`: the fix proposals and the replacement probes |
| 0220 | the lens `agent_system`, the kind `agent_config`, `proposals.system_change`: the change of an agent or a graph a system's curator optimizes |
| 0256 | `curator_evolve_runs`, `curator_evolve_candidates`, `curator_evolve_arm_cache`: the evolutions, their candidates and the cache of baseline arms; `curator_change_repos`: each repo of a change in several; `curator_playbook.until_proposal_id`, `prompt_exposures` and the actor of a delta |
| 0257 | runs of kind `evolve`, `runs_active_evolve_key`: at most one active evolve run a project |
| 0314 | `finding_fixes`, `finding_fix_reads`: the merged pull requests that name a finding as fixed, and each repo's last read |

`docs/hub.md`, "Workers and runs", says what going back from each one does. The jobs are `hub.fire_schedules`,
`curator.collect`, `curator.brief`, `curator.changes`, `curator.outcomes`, `curator.finding_fixes`,
`curator.replay_suite` and `hub.analyze_facets` (`docs/hub.md`, "Worker and queue"); the probes take no job of their own: `hub.fire_schedules`
queues their runs and `curator.brief` sends their weekly report.

## What the Curator does not do

- It never pushes to, or merges into, a default branch with its own credentials, and it merges no tier the charter's
  `auto_merge` does not name, nor a change with a sign of score hacking or a protected path, whatever it names.
- It merges nothing on GitHub for a project whose charter leaves `auto_merge` empty. On GitLab it merges nothing
  itself: the hub's merge queue merges its merge request when the project's autonomy policy has the repo in mode `auto`
  (`docs/merge-queue.md`), and it stays open otherwise.
- It does not turn a product goal into plans on its own. That step, the third phase that the plans curator-agent,
  history-driven-curator and hub-plan-authoring left out of their scope, is the Loop's (plan loop-engine,
  `docs/loop.md`): deterministic code of the hub that hands an approved use case's frame task to an author run and the
  plan it writes to a plan run. The Curator stays the night shift that tunes the harness and the runtime; its lens
  `product` only proposes claims and changes of the policy, and hands no work to the Loop. Its replays decide one
  thing alone: a change of a harness alone whose replays won merges as tier 0; any other change keeps its tier
  whatever its replays came to.
- It does not let a probe hold a merge, change a tier or a replay's verdict, or revert or turn off a rule: what the
  probes find reaches a person as the weekly report and as fix proposals the owner decides on. It runs no probe on
  real work either: the rule is off only in arm `off` of a probe run, never in a plan run, a chat run or a session of
  a member.
- It publishes no skill of a project, and no global skill it did not merge or that came from another repo.
- It reads no transcript on a member's machine: the evo-hub plugin sends them to the hub, with every string that looks
  like a secret replaced on the machine, and the Reviewer reads what the hub holds through the hub's tools.
- It does not deploy, run a migration on real data or publish a release: those stay decisions of a person, and the
  kind `operation` is tier 2.
