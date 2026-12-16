# The Loop of a project

The Loop (plan loop-engine) is deterministic code of the hub that keeps a project's product moving between its people's
decisions. A person sets goals with a metric and a target; the Loop turns each change of state that matters (a goal's
new revision, a claim a baseline moved to testing, an approved SRS version, a frame task that is ready, an author run
that wrote a plan, a plan run's merge requests) into work items with ancestors and a key, checks its caps before it
hands out a run, hands each one to a run kind the hub already has, cancels what went stale, opens triage and then asks
a person when a work item does not get on. People decide at three gates on the project's decision board.

No tick of the Loop calls a model: a model runs only inside the runs the Loop hands out, under their own caps. The Loop
is off by default. A project whose Loop is off works as before the plan: no work item is made, runs behave as they
did, the Curator runs as it did, and every older command and route is there.

| Part | Where |
| --- | --- |
| the words of contract loop/1 and the engine's interface | `evo_agents/hub/server/loop/model.py` |
| the engine of this release, `rules/2`, which goes from the problem a goal answers | `evo_agents/hub/server/loop/rules2.py` |
| the engine before it, `rules/1`, on which `rules/2` builds | `evo_agents/hub/server/loop/rules.py` |
| what a tick reads of a project | `evo_agents/hub/server/loop/view.py` |
| the tick, which writes what the engine returns | `evo_agents/hub/server/loop/tick.py`, `evo_agents/hub/loop_jobs.py` |
| admission and the caps of the runs | `evo_agents/hub/server/loop/admit.py`, `evo_agents/hub/server/loop/caps.py` |
| the hand-out through run kinds | `evo_agents/hub/server/loop/dispatch.py`, `texts.py`, `author_mode.py`, `runs_of.py` |
| triage, the person, the breaker | `evo_agents/hub/server/loop/stall.py`, `evo_agents/hub/server/loop/breaker.py` |
| on and off with the policy | `evo_agents/hub/server/loop/state.py` |
| the decision board, the month's review, the brief | `evo_agents/hub/server/loop/board*.py`, `notices.py` |
| the routes | `evo_agents/hub/server/loop/routes.py` and its `service.py`, `items.py`, `chain.py`; goals in `evo_agents/hub/server/goals/` |
| the tables | `evo_agents/hub/tables/areas/goals.py`, `evo_agents/hub/tables/areas/loop.py` (schemas 0091, 0093, 0123 and 0136) |
| the commands | `evo_agents/hub/cli/goal.py`, `evo_agents/hub/cli/loop.py` |

## Goal

A goal says what a project is for and how to tell it is reached: a statement, an optional metric (a signal key of kind
number, an aggregate over a window, a comparator and a target), a deadline, the canvas it drives, the problem of the
project it answers (`P-<number>`, optional, `docs/problems.md`) or the opportunity it answers (`O-<number>`, optional,
`docs/opportunities.md`; never both), a rank, an owner and a status (`active`, `paused`,
`closed` with a reason). Its code is `G-<number>`. An admin writes a goal as its next
revision and every revision is kept; the agent of a run only proposes one through @builder (kind `goal`). A goal of
the Curator's charter becomes a goal without a metric the first time the goals are read. A goal has no budget.
`docs/hub.md`, section Goals, has the commands, the routes and the fields.

The Loop works only for an active goal with a metric. A claim serves the first such goal by rank that names its
canvas; when none names it, it serves the project's goal only if the project has exactly one such goal and that goal
names no canvas.

## Work items

A work item (table `loop_items`) is one piece of work the Loop keeps track of. It has:

- a kind and its cycle: `brainstorm`, `use_case`, `discover` and `act` of the business cycle, `build` and `deliver` of
  the development cycle;
- its ancestors: the goal, the claim, the SRS document, use case and version, the frame task, the plan and the run;
  and the work item it came of (`parent_id`), so a chain reads from the problem and the goal to the release;
- the problem it goes from (`problem_id`): the one its goal answered when `rules/2` made it, or the one of the work
  item it came of; none for a goal that answers no problem, or a work item `rules/1` made;
- the opportunity it goes from (`opportunity_id`), stamped the same way from the goal that answers an opportunity;
  `GET /loop/items?opportunity=O-1` lists them;
- a key, unique in the project (below);
- a state and, for some states, a reason;
- how often a run was handed out for it (`attempts`) and how often one failed (`failures`);
- who it stands for (`owner`: `@strategist`, `@ba`, or the owner of the default agent's pool), the engine that made it
  (`rules/1` or `rules/2`) and a `detail` of what it waits on.

Every change of a work item adds a row to its ledger, `loop_item_events`, in the same transaction; the ledger is only
ever added to. Its kinds are `created`, `ready`, `admitted`, `dispatched`, `waiting`, `failed`, `triaged`, `asked`,
`done`, `cancelled` and `noted`.

| State | Reasons |
| --- | --- |
| `queued` | `breaker`, `concurrency`, `rate`, `worker`, `type_refused` (admission held it), or none (ready to hand out) |
| `running` | none: a run was handed out for it |
| `watching` | `stable` (a baseline settles), `auto_tasks` (the plugin srs makes the frame task), `split` (@ba splits it), `merge_queue`, `triage` |
| `waiting_human` | `srs_review`, `srs_finding`, `srs_changes`, `author_question`, `acceptance_gap`, `run_decision`, `loop_decision`, `merge_blocked`, `merge_manual`, `plan_held` |
| `done` | none |
| `cancelled` | `claim_invalidated`, `claim_retired`, `goal_paused`, `goal_closed`, `loop_off`, `task_closed`, `no_frame_task`, `person`, `dropped`, `manual`; for a core plugin's work item also `plugin_off` (below) |

## The rule table

The engine of this release is `rules/2`: the table of `rules/1` below with the changes of the next section. The engine
`rules/1` reads three sources of change: the rows of `hub_events` past the Loop's cursor, the clock, and
what each unfinished work item waits on, read again on each tick. Runs, plan steps and merge requests are not events to
the Loop: it reads them from their tables when it reconciles a work item, so it needs no event kind beyond
`srs.version.approved` and `tasks.status` (`docs/plugins.md`). `plan.step` is in `hub_events` for the waits of plan
runs (`docs/notifications.md`, A wait); it only brings the next tick sooner.

`hub_events` (`evo_agents/hub/hub_events.py`) is only ever added to. `record` writes a row in the transaction that made
the event, so an event exists exactly when what it tells of was committed. A cursor is the id of the last row read, and
two transactions may take ids in one order and commit in the other, so `record` first takes a transaction-level
advisory lock of the project: the events of one project are written one transaction after the other and their ids grow
in the order they become visible. A payload carries ids and states, never a text a project's labels may keep from a
reader.

| # | Change | When | What the Loop does | Key |
| --- | --- | --- | --- | --- |
| 1 | a goal's new revision (the clock) | the goal is active, has a metric, and its target is not met (no signal in the window counts as not met), and it has no brainstorm unfinished | a `brainstorm` | `brainstorm:<goal>:r<revision>` |
| 2 | the weekly look at each goal, at `loop.brainstorm.weekday` and `loop.brainstorm.time` | as row 1, and no brainstorm of the goal since, and no proposal of a claim a brainstorm of the goal made still open | a `brainstorm` | `brainstorm:<goal>:<ISO week>` |
| 3 | `canvas.baseline` moves a claim to testing | the claim serves an active goal with a metric | a `use_case`, in `watching` (`stable`) until the baseline has been approved `loop.stable_hours` | `use_case:<canvas>:<claim>:b<baseline>` |
| 4 | `canvas.baseline` moves a claim to invalidated or retired | | nothing new; the result noted in the claim's chain, a comment on each open frame task of the chain, its unfinished work items cancelled | |
| 5 | `canvas.baseline` moves a claim to validated | | nothing new; the result noted in the claim's chain | |
| 6 | `srs.version.approved` of a version a `use_case` drafted, or adding or changing a use case a claim with a chain links | | that `use_case` done; for each use case the version added, a `build` in `watching` (`auto_tasks`) for the frame task the plugin srs makes of it, when the project enables tasks. The Loop makes no task | `build:<external key of the frame task>` |
| 7 | the frame task is ready (the clock) | group todo, the split run ended, in an active sprint when `loop.require_sprint` | the `build` queued | |
| 8 | a frame task of the chain closed | before a run was handed out for it | its `build` cancelled (`task_closed`) | |
| 9 | the `build`'s author run wrote a plan and ended (the clock) | | the `build` done; a `deliver` of that plan | `deliver:<plan id>` |
| 10 | the plan's merge requests in the merge queue (the clock) | each one through (`done`, `merged` where the repo names no check job, or `closed` because a person merged it on GitLab, as the queue's ledger says), each repo the queue does not merge marked merged in the plan | the `deliver` done; the release noted in the chain | |
| 11 | a merge request of the chain reverted | | a failure of the `deliver` | |
| 12 | `tasks.status`, `plan.step`, `canvas.claim`, `signal.posted`, any other version approved | | nothing; the canvas's value check runs on signals by itself | |
| 13 | a test card past its deadline | | nothing; the canvas's baseline asks to extend or retire it | |
| 14 | a goal paused or closed; the Loop turned off | | its unfinished work items cancelled; runs in flight finish and make nothing more | |

The Loop makes work only from state that took effect: a claim through an approved baseline, a use case through an
approved version. An edit of a canvas or a draft of an SRS document makes nothing. A claim moved to validated makes no
build: the result is written into its chain.

### rules/2: from the problem

`rules/2` (plan problem-oriented-hub) goes from the problem a goal answers, and only a solution goes through use cases
of SRS documents, when the project keeps them. It changes row 3 and adds what every work item carries; every other row
is `rules/1`'s.

| # | Change | When | What the Loop does | Key |
| --- | --- | --- | --- | --- |
| 1, 2 | a goal's new revision, the weekly look | as `rules/1` | a `brainstorm`, whose task names the problem the goal answers, who it hurts, when, how they cope today, its metric, and the claims that link it | as `rules/1` |
| 3a | `canvas.baseline` moves a claim of the cell Solution or Unique value proposition to testing | the claim serves an active goal with a metric, and the project is in use cases (`loop.use_cases`) | a `use_case`, as `rules/1`'s row 3, and its chain as rows 6 to 11 | `use_case:<canvas>:<claim>:b<baseline>` |
| 3b | the same | the project is not in use cases | a `build` straight from the claim, its author run's request the problem, the goal, the claim and its test card; then rows 9 to 11 | `build:claim:<canvas>:<claim>:b<baseline>` |
| 3c | `canvas.baseline` moves a claim of the Problem cell to testing | the claim serves an active goal with a metric | a `discover` of `@strategist`: a task run that runs the claim's test card, adds what it finds as evidence and proposes what the evidence argues for; done once the run is done | `discover:<canvas>:<claim>:b<baseline>` |
| 3e | `canvas.baseline` moves a claim of the cell Solution or Unique value proposition to testing | the claim's `delivery` is `action`, and the claim serves an active goal with a metric | an `act` (below), in place of rows 3a and 3b | `act:<canvas>:<claim>:b<baseline>` |
| 3d | `canvas.baseline` moves a claim of any other cell to testing | | no core work item; a core plugin's rule decides (`docs/marketing-plugin.md` of evo-agents-core-plugins for the cells Channels and Customer segments) | |

Each work item of 3a to 3c waits in `watching` (`stable`) until the baseline has been approved `loop.stable_hours`. A
`discover` whose run fails, is lost or stops on its caps counts a failure as any kind does (below), and one whose claim
is invalidated or retired is cancelled. A project is in use cases when `loop.use_cases` is `always`, or `auto` (the
default) and the plugin srs is on in the project and it has an SRS document not archived; `never` puts none in.

A claim has a field `delivery`, `code` (the default) or `action`. A claim whose delivery is `code` goes the way of rows 3a
and 3b as before. For a solution that needs no code (a call, a training, a change of a process), row 3e makes an `act`
work item: the Loop hands out no run but a task of the plugin tasks that carries the problem, the goal, the claim and
its test card, assigned to the claim's owner, else the goal's owner, else a writer of the project. The work item is
`done` when the task is done; a task cancelled or past its due day is a failure like any other, so it goes to triage.
An `act` is held by the breaker only, not by the caps of concurrency and rate, because it starts no run. Set the
field with `evo-agents hub canvas edit --claim CL-3 --delivery action` or in the claim's page. Contract loop/1 grew by
additions only: the kind `act`, the field `delivery` and the key form `act:`; a work item made earlier reads as it did.

Every work item `rules/2` makes carries the problem its goal answers (`loop_items.problem_id`), and one that comes of
another work item carries that one's when it has one: the `build` of a use case, the `deliver` of a build. A work item
a core plugin's rule makes carries the problem of its goal too. The key forms of `rules/1` stay, so `rules/2` goes on
from the cursor `rules/1` left and makes no work item again, and the work items `rules/1` made move as `rules/1` moves
them; a work item made of one of them carries the problem of its goal.

### A goal that aims at an SRS document

A goal that aims at an SRS document (plan srs-backlog-loop) goes from its backlog, not from claims: it makes no
`brainstorm`. When an admin confirmed its baseline, each tick (the clock step) reads the backlog in groups
(`srs_backlog.groups`, by the claim field of a use case, else its parent heading) and makes a `build` for each group:
key `build:srs:<document id>:<group>:<round>`, `srs_document_id` the document, `detail.backlog` the group and its use
cases (code, title, version). The round is one more than the builds of that group made before, so a use case approved
into a group while its build runs goes into the next round. Until the baseline is confirmed the Loop makes no build for
the goal, so a Loop turned on late reads what was approved before, once it is. The author run takes every use case of
the group with the goal, its problem and the document (`texts.srs_request`) and writes one plan that names each code;
the `deliver` of that plan is rows 9 to 11. The ledger of delivery (`srs_delivery`) follows the work item: its use
cases are `delivering` from the moment the build is made (they leave the backlog), `delivered` once its deliver is
done and the gate below passes (source `deliver`, evidence `plan`, `merges`, `after_sha`, `build`, `deliver`), and
`undelivered` again when the build or deliver is cancelled (`srs_ledger.sync`). The key form `build:srs:` and
`detail.backlog` were added to loop/1; the build of a frame task has `build:srs:<slug>:<version>:<code>` and no
`backlog`.

### When a use case is delivered

A deliver done is not enough (plan delivered-means-verified, `hub/server/loop/verification.py`). A use case whose
deliver is done stays `delivering` until all of these hold, and its evidence names what it waits on (`waiting_on`):

- **`release_branch`.** The merge is in the release branch of every repo the plan run changed. A repo's
  `repos.<repo>.release_branch` in the policy names it; null, or the same as its `target_branch`, means the target
  branch (else the default branch), which a deliver done has reached. For any other branch each tick reads the forge
  (`release_reads`, at most 10 repos a tick, before the reconcile): the merge comes from the merge queue, else from the
  pull requests of the run's branch on GitHub (the workers' App) or the merge requests on GitLab (the forge secret);
  GitHub compares the release branch with the merge commit, GitLab reads their merge base. What it read goes in the
  deliver's `detail.release` (branch, PR, merge commit, `in`); a repo read in its branch is not read again, a forge
  that fails is asked at the next tick. The wait names the repo, the branch and the PR.
- **`acceptance`.** Each acceptance criterion of the use case in the document's approved version (else its latest,
  `docs/srs-plugin.md`) has a newest result passed with evidence, or waived. With `loop.delivery.qa` set to `person`, a
  result a run's agent recorded passed counts only once a member records a verdict too; the wait lists those criteria
  under `person`. The wait names the criteria not passed yet.
- **`failed`.** A criterion whose newest result failed holds it too, by id; the delivery is then no first pass.

A use case with no criteria is delivered as before, its evidence flagged `no_acceptance`. Delivered, its evidence
has `first_pass`: true when it went through with no failed criterion on the way and no return. A criterion that fails
after the Loop delivered it sends it back: `undelivered`, with `returned` (the criteria) and `returns` one more, so a
later build takes it again. Each tick that delivers or returns a use case writes the signal
`delivery.first_pass_rate` of the project (percent, as its first admin): the use cases the Loop delivered in the last
90 days with `first_pass` true, over those it delivered and those it returned. `GET .../loop` lists the use cases
`delivering` with what each waits on (`delivering`), as do `evo-agents hub loop status` and the goal's baseline.
Use cases delivered before this gate (2026-12) keep their state.

### Keys

A key is built from stable ids of the objects and of the moment that made the work (a goal's revision, an ISO week, a
baseline, a frame task's external key, a plan), never from the id of a row of `hub_events`, so two events that tell the
same thing give the same key. A work item is written with `INSERT ... ON CONFLICT (project_id, key) DO NOTHING` in the
transaction that moves the cursor: reading the same events again, or one event told twice, makes nothing more. A key
longer than 500 characters is cut with the start of its SHA-256 (`tick.fit_key`). The key of a cancelled work item
stays taken, so the same change coming again does not make it again; a person who wants it done again answers the
work item's decision with retry.

## SRS là nguồn

A project that develops by an SRS lets the document, not the claims, drive the Loop (plan srs-backlog-loop). The goal
names the document; the Loop reads what is approved and not yet delivered and hands it out group by group.

- **The goal.** `evo-agents hub goal set --srs-document SLUG [--srs-heading HEADING]` aims a goal at an SRS document of
  the project, or at the use cases under one heading of it (`--no-srs-document`, `--no-srs-heading` clear them). The
  metric `srs.backlog.open` is the hub's own: it counts the approved use cases of the scope not delivered yet, takes no
  signal and is `<= 0` for a goal that is done; it needs `srs_document`.
- **The backlog.** A use case is in the backlog when it is approved (in the approved version, or told by the event
  `srs.use_case.approved`, `docs/srs-plugin.md`) and its state in the ledger of delivery is `undelivered`. Each tick
  groups the backlog by the `claim` field of the use case, else its parent heading, and makes one `build` for each
  group (`build:srs:<document id>:<group>:<round>`, section A goal that aims at an SRS document). The author run
  writes one plan for the group and a plan run delivers it; when the deliver is done its use cases are `delivered`.
- **The baseline.** What was delivered before the Loop began is not in the backlog. The hub proposes it from the
  knowledge graph (`GET /v1/projects/{p}/goals/{ref}/baseline`; commits, pull requests, completed plans and code
  comments that name a use case code, `docs/kg.md`): each approved use case is `delivered`, `undelivered` or
  `unknown`, with its evidence. An admin fixes it by code or by heading and confirms it once:
  `evo-agents hub loop baseline --goal G-1` previews, `--set UC-1=delivered`, `--heading Cart=undelivered` and
  `--unknown undelivered` fix, `--confirm` confirms. Until then the Loop makes no build for the goal, a use case left
  `unknown` never enters the backlog, and the decision board lists the goal at gate 3 (`srs_baseline`); the web shows
  it on the Decisions page with a preview and the confirmation, and the Goals page and the Loop page show the backlog.
- **A use case built elsewhere.** A use case of a confirmed baseline can be built outside the project (another team,
  another repository), while a build of the Loop holds it: each author run of that build ends with no plan, each such
  end is a failure that queues the build again, and a build a person drops or cancels puts its use cases back in the
  backlog for the next round. A fix leaves a use case a live work item holds as it is, unless it asks to cancel builds:
  `evo-agents hub loop baseline --goal G-1 --set UC-7=unknown --cancel-builds --reason "built in another repository"`
  (`POST .../baseline/fix` with `cancel_builds` and `reason`, an admin only). The use case is then `unknown` (or
  `delivered`, as set) from source `admin` with the reason, the build that held it is cancelled with reason
  `baseline` in the same transaction, its other use cases go back to the backlog for the next round of their group,
  and the answer lists the builds cancelled (`cancelled`). The run in flight finishes on its own and makes nothing more,
  as when the Loop is turned off. A use case a deliver holds (its plan is written) is left; `--set UC-7=undelivered`
  later lets the Loop take it again.
- **Adopt.** A plan written by hand joins the Loop with
  `evo-agents hub loop adopt PLAN --goal G-1 --use-cases UC-1 UC-2` (`POST /v1/projects/{p}/loop/adopt`; an admin, or
  the writer who owns the goal): a `deliver` with key `deliver:<plan>`, no build above it, whose use cases are
  `delivering` at once so no build takes them. It goes through admission, the caps and the merge queue as any deliver; a
  plan already completed makes the deliver `done` and the use cases `delivered` with the plan and its merge requests as
  evidence. It needs no confirmed baseline.
- **A plan outside the Loop.** A use case can be approved after the baseline while a plan written outside the Loop
  already delivers it (often the plan that wrote it). The tick makes no build for a group of the backlog when an active
  or completed plan of the project names one of its use cases as a whole word (UC ORD-1 is not named by UC ORD-10; a
  plan's `non_goals` do not count), unless the plan is a work item's of the Loop or an admin set that use case
  `undelivered`. The decision board lists each such plan at gate 3 (`srs_adopt`, with the use cases of its groups and
  the goal), and `hub.loop_notices` tells the goal's owner (its admins when it has none) once, with the
  `evo-agents hub loop adopt` line for the plan. Adopting it, or an admin's `--set CODE=undelivered`, lets the Loop go
  on.
- **A plan written after the build.** A build holds its use cases from the tick that made it, so a plan written later
  for the same use cases (a member's author run, a person) holds no group: the build is made already. Such a plan
  covers the build when it names every use case the build holds (as a whole word, its `non_goals` left out), it is
  active or completed and neither abandoned nor superseded, and no work item of the Loop has it but builds and a deliver
  not cancelled; when several cover a build, the one a deliver of the Loop has wins, and when that leaves more than one,
  none does. A queued build that a plan covers goes `done` with a deliver of that plan and gets no author run; a build
  whose author run reused the plan and wrote none ends the same way instead of failing; the hub ends that author run
  once its turn leaves no decision open, as it ends one that put a plan (`hub/server/loop/covering.py`). Two builds that
  one plan covers share its one deliver: the ledger reads the second through the deliver of its plan. Before this
  (2026-11-19) such a build waited for a person with `author_question` and held its use cases with no deliver.
- **Where they run.** Author and plan runs of the Loop go to a ready node of the pool of the project's default agent (a
  selector `pool=<name>`, no pinned worker); a plan's `worker_labels` narrow its plan run further. A deliver no node
  fits stays queued with the reason `worker`.

## The tick

A tick is the job `hub.loop_tick` of one project, with lock and queueing lock `loop:<project id>`: one runs at a time
and at most one waits. `hub.loop_ticks` queues one for each project whose Loop is on every 5 minutes, and
`hub_events.record` queues one in the transaction of each event of such a project. A project whose Loop is off gets
no tick. Each step below runs in a transaction of its own that first takes the project's row of `loop_states`:

1. the events past the cursor, at most `hub_events.MAX_READ` at a time: the engine's `rules` for each, what they
   return written, the cursor moved past them in the same transaction; not while the breaker is tripped, so the cursor
   stands and no event is lost;
2. the engine's `scheduled` (rows 1 and 2), then its `reconcile` of each unfinished work item (a core plugin's work
   item is reconciled by its plugin's rules, below);
3. the breaker and the stalls (below);
4. admission of each queued work item, oldest first, and the hand-out of the runs that pass.

A tick with nothing new writes no work item. Turning the Loop on (`loop.enabled` true in a new revision of the
policy) puts its cursor at the project's newest event, with no backfill, and queues a tick; a chain from before enters
through the next baseline a writer opens. Turning it off cancels every unfinished work item with reason `loop_off`.

## Rules of a core plugin

A core plugin adds rules to the Loop through the extension point `loop_rules` (version 1, `docs/plugins.md`). The core
table above is unchanged: a plugin's rule runs beside it, so a baseline that moves a claim to testing still makes its
core work item (row 3 of `rules/2`) whatever a plugin makes of the same event. A plugin declares the events its rule
reads (events of the hub, or its own `plugin.<id>.<name>`), the kinds of work items it makes and how each gets its run:
a task run of the plugin's own agent type, or the plugin's own job. The kinds are `growth_idea`, `growth_draft`,
`growth_publish`, `growth_invite` and `growth_review`, all of cycle `business`; the routes and pages of the Loop list
the five core kinds and not these.

A plugin's work items go through the same path as the core ones:

- **Ancestors and key.** A `work` effect names the ancestors it comes of (`goal_id`, `claim_id`, `parent_id`, `use_case`,
  `task_id`), each of which must exist in the project. Its key is `<plugin>:<key>`, made by `INSERT ... ON CONFLICT DO
  NOTHING` like any other, so a delta read twice (an event replayed, a weekly rule on the same week) makes one work
  item. The engine of the work item is `plugin/<id>`.
- **Admission.** The breaker, the cap `loop.business.max_running` and the rate `loop.dispatches_per_hour` hold a
  plugin's work item as they hold a core one, with the same reasons. A task run goes to the plugin's agent type through
  `task_dispatch.hand_own_task`, so the type's `daily_usd` caps its cost and a type that is off or whose cap is spent
  leaves the work item queued with `type_refused`. A job runs with no run of the hub until the plugin moves it.
- **Failure and triage.** A run that ends other than done, or a `move` with `failed`, counts a failure: the second opens
  the triage thread, the third asks a person (`loop_decision`), and the breaker counts the work items a plugin makes in
  an hour with the others.
- **Turned off.** In a project where the plugin is not enabled, or off, its rules are not called and make no work
  item, and its work items not finished are cancelled with reason `plugin_off` on the next tick. A project that does not
  enable the plugin, or has no Loop, is as before.

A handler that raises or takes more than 20 seconds makes nothing for that call and the tick goes on.

## Admission and caps

Before a run is handed out for a queued work item, admission checks, in order, and the first that fails becomes the
work item's reason; it stays queued and no run is handed out:

1. `breaker`: the Loop's breaker tripped (that the Loop is on is the tick's own check);
2. `concurrency`: the work items of its cycle running reach `loop.business.max_running` or
   `loop.development.max_running` (0 stops that cycle); for a `deliver`, the delivers holding a repo its plan names
   reach `loop.repo_max_running` (a deliver holds a repo while its plan run works there or a merge request of its plan
   on that repo is not merged);
3. `rate`: the runs the Loop handed out in the last 60 minutes reach `loop.dispatches_per_hour`;
4. `worker`: for a `build` or a `deliver`, no node of the default agent's pool serves the project live, is online and not
   draining, or has a free slot.

A hand-out the agent type refuses (off, its run_as no writer, its daily cap spent) leaves the work item queued with
`type_refused`. A reason is written, with its ledger row, only when it changes. Its figures (the cycle, the count and
the cap for `concurrency`, the repos held for a deliver, the hand-outs of the hour and the cap for `rate`, the worker
and why for `worker` and `type_refused`) go into the work item's detail in the place of those of its reason before, so
`GET .../loop/items` and the Loop page show them as `waiting`; figures that change under the same reason are written
again with no ledger row.

Each run carries its own caps. An author run and a plan run of the Loop take `max_turns` and `max_seconds` from
`loop.caps.author` or `loop.caps.plan`, `max_usd` empty, and a timeout of that time plus 300 seconds. A task run of
@strategist or @ba is handed to its agent type through `task_dispatch.hand_own_task` like any task run of a core
plugin, so the type's `daily_usd` caps it.

**No budget per goal yet.** The Loop reserves nothing when it admits a work item, holds nothing back for lack of
money, settles no cost into a goal and has no table `loop_charges`; a goal has no monthly budget. The member left this
for later at the checkpoint of step 1 (2026-10-21). A later plan adds it under contract loop/1 as additions only: a
field of Goal, keys of the policy, a reason of `queued` and a table of charges, with no column of a loop/1 table
changed.

## The hand-out

Every run goes through a run kind the hub already has:

| Kind | Run | Stands for |
| --- | --- | --- |
| `brainstorm` | a task run of agent type strategist of the plugin canvas: the goal, its metric and target, the canvas | `@strategist` |
| `use_case` | a task run of agent type ba of the plugin srs: the claim, its test card, the goal and the use cases it links, and a reviewer's words once changes were asked; `srs__propose` takes its version with the goal's owner as author | `@ba` |
| `build` | an author run in Loop mode on a node of the default agent's pool: the frame task as its request, its child tasks as the plan's steps, the use case at its version, the claim; for a build `rules/2` made straight from a claim, the problem, the goal, the claim and its test card, and the plan's problems | the worker's owner |
| `discover` | a task run of agent type strategist of the plugin canvas: the claim of the Problem cell, its test card to run, the goal and its problem; it adds evidence (`canvas__evidence`) and proposes (`canvas__propose`), and changes no claim | `@strategist` |
| `deliver` | a plan run of the plan the build's author run wrote, on a node of that pool, over the repos of its steps not done | the worker's owner |

The owner of the default agent's pool must hold writer on the project. The author and plan runs are dispatched with a machine
credential and the project's default agent profile, linked to the frame task, and audited as `loop.dispatch`. A worker
that cannot take the run, a harness for which no project of the worker's owner lists an origin (the worker's preflight
would fail the author run), or a plan that cannot run (a repo of its steps the project lists no origin for, among
others) leaves the work item queued with `worker` and the hub's why. An author run in Loop mode is ended by the hub once
its plan is on the hub and its turn left no decision open, or a plan on the hub covers its build (section SRS là nguồn,
"A plan written after the build"); one that asks a question waits for its owner as any author run does
(`author_question`). The merge requests of a plan run go through the merge queue (`docs/merge-queue.md`) as any
plan run's do: the Loop merges nothing itself. When a repo of the project is in merge mode `auto`, the author run's request
says so: the queue opens the merge request, runs its pipeline and merges it, so each step ends at its branch pushed with
its local tests passing and no step waits for a pipeline, and no step edits CI configuration (`.gitlab-ci.yml`,
`.github/workflows`) unless the goal is about CI, since gate 3 holds such a change for a person.

### A build keeps every acceptance criterion

The request of a build's author run lists each acceptance criterion of each of its use cases by id, `UC ORD-1 ac2`
for criterion ac2 of use case `UC ORD-1` at its version (`docs/srs-plugin.md`, `hub srs ac`), but those waived
already, and asks the plan to name every id in its `acceptance`. When the author run ends done, the hub reads the plan
the build would deliver (the run's own, or one that covers the build): a criterion its `acceptance` does not name, one
its `non_goals` name, or an entry of `open_questions` with `blocking: true` keeps the build from its deliver
(`loop/acceptance_gate.py`). The build waits for a person with `acceptance_gap`; the route of its work items shows the
plan, the ids it leaves out (`criteria`) and the number of blocking `questions`. The tick asks the owner of the use
cases a decision of category loop: the plugin srs config's `owners` for the group of their codes, else the owner of the
goal. The answer takes the owner's words with one of two options:

- `rewrite`: the build is queued again, and a new author run revises the plan with the owner's words and the ids it
  left out; a plan that covers the build is not taken in its place.
- `waive`: each id left out is waived for this version with the owner's words as the reason (a waived result, as
  `hub srs ac waive` writes), the blocking questions of that revision of the plan stand answered, and the build goes on
  to its deliver at the next tick.

A build whose use cases hold no criterion, and whose plan asks nothing blocking, goes on as before; so does a build
with no use case.

A queued deliver whose plan has no pending step is not handed out and waits for no worker. When every step of the plan
is `done` or `descoped`, the deliver goes on as when its plan run ends: to the merge queue, or to `merge_manual`. When
a step is still `blocked` or `in_progress`, the deliver waits for a person with `plan_held`, its `detail.steps` naming
each such step and its status, and the decision board shows the item `plan_held` to the goal's owner when a writer,
else to the item's owner when a writer, else to every writer.
Setting a step back to `pending` queues the deliver again; setting the last ones to `done` or `descoped` moves it on.

## Waiting for a person, triage and the breaker

A work item waits for a person (`waiting_human`) and counts no failure while its run's agent waits for its owner
(`author_question`, `run_decision`), while the plan of a build leaves out an acceptance criterion (`acceptance_gap`), while the version a `use_case` drafted waits for its review (`srs_review`) or for
the settling of an open finding of level decide (`srs_finding`, in the document's settle chat when it has one,
on the document's page else), and while a merge request of its plan is blocked
or paused (`merge_blocked`) or its repo is one the queue does not merge (`merge_manual`), until the plan marks that
repo `merged` or `not-needed` in its `repos`. A repo on GitHub, or on GitLab in a merge mode other than `auto`, is one
the queue does not merge, and a plan run's agent may merge the pull request of its branch itself, or one pull request
for each step from a branch of its own. Each tick looks up each such repo of a deliver whose plan run is done
(`loop/github_merges.py`): on GitHub with the workers' GitHub App, the pull requests of the branch the plan run worked
in, then the repo's pull requests updated since the deliver's run was queued (at most 300); on GitLab with the
project's forge secret for the repo's origin, its merge requests updated since then (at most 300). The repo is merged
when the pull request of the run's branch merged since the deliver's run was queued, or else when the step pull
requests did: those of the repo itself whose head is `<branch>-<n>` or `<branch>-s<n>`, opened or merged since then,
at least one merged since then and none still open. A branch that only starts with the run's (`<branch>x-1`,
`<branch>-docs`) is not a step's. The newest one merged marks the repo merged in the plan (`merged_at`, and a `note`
naming it and every step one), written as the member who dispatched the run. The deliver then goes to done in the same
tick with no person. A repo with nothing merged, a step pull request still open, a GitLab origin no forge secret of
the project covers, or a forge listing more than the hub reads waits for a person as before, and a pull request a
person merges by hand later is read the same way. Changes a reviewer asked of
its version queue the `use_case` again with no failure, the request kept in its detail (`srs_changes`) for the next
task run; a version a person withdrew cancels it (`person`).

A failure is a run that failed or was lost for good, stopped on its caps, or ended without what it was for (an author
run with no plan, a plan run with steps not done, a task run with no version in review), or a revert of a merge
request of its plan. A person cancelling the run cancels the work item (`person`).

- The first failure queues the work item again.
- The second puts it in `watching` with reason `triage`: the hub tells the triage thread its last run opened about the
  work item, its failed runs and its chain, or opens a thread in the project's triage chat and asks the project's
  default agent. The third hand-out waits for that thread's chat run to end, at most 60 minutes.
- From the third on, it waits for a person with reason `loop_decision`: a decision of category `loop` on its last run,
  asked of the person that run stands for, with the options retry (queued again, failures counted from 0), drop
  (cancelled, `dropped`) and manual (cancelled, `manual`, its chain left to a person). The hub does the one chosen.
  Telegram shows the decision's buttons as for any decision.

The breaker stops a Loop that runs away: when the work items it made in the last hour (counted from its last reset
when that is later) are more than `loop.max_items_per_hour`, it trips. The tick then reads no event and hands out no
run; runs in flight go on. Each admin of the project gets the notice `loop_paused` in the Inbox and on Telegram, and
only an admin resets it (`evo-agents hub loop resume`, or the button on the Loop page).

## The three gates

People decide the direction of the project at three gates, gathered on its decision board
(`GET /v1/projects/{p}/decision-board`, the web's `/p/{p}/decide`; `docs/hub.md`, The decision board):

1. **Goals**: the month's review of the goals (the notice `goal_review` on the first day of each month in the Loop's
   zone, to the admins and goal owners), and each active goal past its deadline. An admin writes a goal.
2. **Canvas**: each baseline still proposed with an item to decide (a change of status, a status the value check
   proposed, a test card past its deadline), and each open proposal of a claim (a brainstorm's, the value check's, the
   Curator's lens `product`). A writer who did not propose an item of a baseline decides it, any writer once the
   plugin's `self_approval` is on (`docs/canvas-plugin.md`, Baselines). The web shows each proposal's cell, sentence and
   test card, by the goal its brainstorm was for and then by run, and a writer rejects a goal's or a run's proposals
   together with one reason. A goal whose statement or metric changes makes the open proposals of its brainstorms
   stale, so they wait on nobody and hold back no weekly look (row 2 above).
3. **Policy**: each pending @builder proposal of kind `policy` or `goal`, each repo of the merge queue whose breaker
   tripped, each SRS goal whose baseline waits (`srs_baseline`), each plan outside the Loop that holds use cases of an
   SRS goal's backlog (`srs_adopt`, section SRS là nguồn), and the Loop's own breaker.

After the gates the board lists what the Loop's chain waits on: its decisions of category `loop`, the decisions and
questions of the runs it handed out, merge requests held for a person (one held at gate 3 names the command an admin
passes it with, `docs/merge-queue.md`, The gates), the merge queue's audit samples, and the SRS
versions its use cases drafted that wait for their review, with their settle chats. The review of an SRS version and
the settle chat are no fourth gate: the rules of the plugin srs stay as they are. The Curator's morning brief has a
part of the Loop (the runs it handed out and the work items it finished in the last 24 hours, and those waiting for a
person by reason); a project whose Curator sends no brief gets that part alone at 07:00 in the Loop's zone as the
notice `loop_brief`.

## The policy's keys

The Loop reads the section `loop` of the project's autonomy policy (`evo_agents/hub/autonomy/core.py`), which an admin
writes as a revision (`evo-agents hub policy`, `docs/merge-queue.md`). A key a revision leaves out reads its default.

| Key | Default | What it sets |
| --- | --- | --- |
| `loop.enabled` | false | the Loop makes work items and hands out their runs |
| `loop.timezone` | null | the zone of the Loop's schedule; null: the charter's, else UTC |
| `loop.business.max_running` | 2 | work items of the business cycle running at once |
| `loop.development.max_running` | 1 | work items of the development cycle running at once |
| `loop.repo_max_running` | 1 | plan runs running plus merge requests not merged, per repo |
| `loop.dispatches_per_hour` | 6 | runs the Loop hands out in 60 minutes |
| `loop.max_items_per_hour` | 30 | work items made in 60 minutes; more trips the breaker |
| `loop.stable_hours` | 0 | hours a baseline stays approved before a work item comes of it |
| `loop.brainstorm.weekday`, `loop.brainstorm.time` | monday, 09:00 | the weekly look at each goal |
| `loop.require_sprint` | false | a frame task is ready only in an active sprint |
| `loop.caps.author.minutes`, `loop.caps.author.turns` | 60, 200 | the caps of an author run the Loop hands out |
| `loop.caps.plan.minutes`, `loop.caps.plan.turns` | 240, 600 | the caps of a plan run the Loop hands out |
| `loop.delivery.qa` | agent | who signs off a passed acceptance criterion before a use case is delivered: `agent` (any result passed with evidence), or `person` (a member's verdict) |
| `repos.<repo>.release_branch` | null | the branch a repo releases from, which a use case's merge must reach to be delivered; null: its target branch |
| `loop.use_cases` | auto | whether a solution goes through use cases of SRS documents (`rules/2`): `always`, `never`, or `auto`, which does when the plugin srs is on and the project has an SRS document not archived |

The section `context` is not the Loop's, and sits in the same policy: `context.answers` (false by default) adds to the
prompt of every run of the project the confirmed answers that match its work, whether or not the Loop is on. It is
described in `docs/hub.md`, Confirmed answers in a run's prompt. Its key and the policy revision that turns it on are
the first week of the trial that compares the repeated corrections of the 28 days after with the 28 before.
`context.rules` (true by default) adds the active rules of the run's scope, apart from the answers and without
needing them (`docs/hub.md`, Rules in a run's prompt).

The section `routing` is not the Loop's either, and applies to every run of the project, the Loop's author and plan
runs too: with `routing.enabled` (false by default) a run that names no model is rated easy, medium or hard by one
short turn of `routing.scorer` (haiku) on the worker, and runs on the model `routing.ladder.easy`,
`routing.ladder.medium` or `routing.ladder.hard` names (haiku, sonnet, opus); a run the scorer did not rate takes the
medium one. The Loop's caps of minutes and turns stay the same whatever model a run gets. `docs/workers.md`, Model
routing, describes it.

## Commands, routes and pages

```sh
evo-agents hub problem list --project demo    # problems by rank (docs/problems.md)
evo-agents hub goal list --project demo       # goals by rank
evo-agents hub goal set --statement "..." --metric search.zero_rate --aggregate p50 --comparator "<=" --target 0.05 \
  --window-days 30 --problem P-1 --project demo   # a new goal, G-<next>, that answers problem P-1
evo-agents hub loop status --project demo     # on or off, its breaker, cursor, last tick, work items by state
evo-agents hub loop resume --project demo     # an admin resets the breaker that tripped
```

`GET /v1/projects/{p}/loop` is the Loop's state; `GET .../loop/items` its work items (`?state=`, `?kind=`, `?goal=`,
`?problem=`, `?open=true`, `?limit=`), each with the problem it goes from (`problem`); `GET .../loop/items/{id}` one
work item with its chain, the stages from the problem and the goal to the release, and its ledger; `GET .../loop/goals`
each goal's metric now against its target with its work items by state; `POST .../loop/resume` the admin's reset, `POST .../loop/adopt` the adoption of a plan and
`GET .../goals/{ref}/baseline` with `POST .../baseline/fix` and `.../baseline/confirm` the baseline of a goal (section SRS là nguồn).
`POST .../loop/items/{id}/state` (`evo-agents hub loop item ITEM --state STATE`) lets a writer unstick a work item:
`queued` hands it out again at the next tick (its ended run let go), `done` closes it as delivered, `cancelled` closes
it with reason `person`. A finished work item, or one whose run is in flight, answers 409 (cancel the run and the
engine moves the work item); the move goes into its ledger with who made it and is audited as `loop.item_state`.
Reading needs a grant on the project; each ancestor shows as its own route shows it, and one the reader may not read is
named in `hidden`. The web has the pages Problems (`/p/{p}/problems`, a problem's page with the chains that go from
it), Goals (`/p/{p}/goals`), Loop (`/p/{p}/loop`, by state or by chain, each chain's rail starting from its problem)
and Decisions (`/p/{p}/decide`); an admin turns the Loop on or off and resets its breaker on the Loop page, and every
other member reads.

## Swapping the reconciler

The engine sits behind `model.Engine`, three functions that read and never write:

```python
class Engine(Protocol):
    name: str

    def rules(self, event: Event, view: View) -> list[Effect]: ...  # what one event makes
    def scheduled(self, view: View) -> list[Effect]: ...  # what the clock makes
    def reconcile(self, item: ItemView, view: View) -> Transition | None: ...  # where a work item moves now
```

An `Effect` is a `WorkSpec` (a work item that should exist, made once by its key), a `Transition` (a work item moves,
counts a failure or spawns the next) or a `Note` (a result written once into a claim's chain). The tick builds the
`View`, calls the engine and writes what it returns; the engine never sees a connection.

| Stable, contract loop/1, additions only | Replaceable |
| --- | --- |
| the tables `goals`, `goal_revisions`, `loop_states`, `loop_items`, `loop_item_events`; the kinds, cycles, states, reasons and ledger kinds of `model` | the rule table: what an event and the clock make |
| the form of each kind's key | the reconcile of each kind of work item |
| the kinds and payloads (`v: 1`) of `hub_events`, the plugins' read permissions | the order of admission and the hand-out's texts |
| the keys `loop.*` of the policy, the fields of Goal | the request of an author run and the text of a task run |
| the routes and commands `hub goal` and `hub loop`, the decision board | |

To swap it, write a class with a `name` and the three functions and pass it to the tick (`tick(engine, project_id,
rules=NewEngine())`), or make it the default in `tick.py` once it is the one, as `rules/2` is now. Each work item
records the engine that made it (`loop_items.engine`), so old rows stay readable; a new engine goes on from the cursor
of `loop_states` with the same key forms, so it makes no work item again. A new engine passes the tests the old one
passes: `tests/hub/test_loop_rules.py` hands the engine events and views and reads what it returns (its replay test
reads a chain twice, and with the events renumbered, and gets the same keys; each test of `rules/1` runs on `rules/2`
too), and `tests/hub/test_loop_tick.py` runs ticks on the hub with Postgres and checks that the same events read again
make nothing more.
