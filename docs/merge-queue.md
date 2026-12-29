# The merge queue on GitLab

A project on the hub can let the hub merge its merge requests on GitLab, GitLab Free included, under an autonomy
policy its admins write. Each merge request in scope passes a row of gates before merge, waits for its turn on its
target branch, is rebased, tested again and merged with the exact sha its pipeline passed on, one at a time. After the
merge the hub follows the branch's UAT check, releases PROD as the policy says, reverts the merge request that broke a
check or rolls PROD back, and stops a repo with its breaker when too much goes wrong. People write the policy, reset a
breaker and answer audit samples; they do not review each merge request.

A project with no policy, or a repo the policy leaves `off`, works as before: merge requests on GitLab stay open for a
person, and the Curator merges on GitHub by its tiers alone (`docs/curator.md`). No merge train or merged results
pipeline of GitLab Premium is used. On GitHub, a repo whose policy turns `merge_check` on has the hub's Judges check a
pull request a run opened before the run merges it ([The merge check on GitHub](#the-merge-check-on-github)).

| Part | Where |
| --- | --- |
| the policy's keys, defaults and checks | `evo_agents/hub/autonomy/core.py` |
| the policy's revisions and routes | `evo_agents/hub/server/autonomy/routes/policies.py`, `evo_agents/hub/cli/policy.py` |
| the forge secret and the GitLab client | `evo_agents/hub/server/forge/service/secrets.py`, `evo_agents/hub/server/forge/client/gitlab.py` |
| scope, gates, the Judges' questions, the risk | `evo_agents/hub/merge/gate.py`, `evo_agents/hub/server/merge/service/gate.py` (a pass over one repo: `gate_pass.py`), `evo_agents/hub/server/merge/service/judge.py`, `evo_agents/hub/server/merge/service/judging.py` |
| the turn: rebase, pipeline, merge | `evo_agents/hub/server/merge/service/turn.py` |
| after the merge: checks, PROD, revert, rollback, samples, figures | `evo_agents/hub/post_merge.py`, `evo_agents/hub/server/merge/service/post_merge.py` |
| the breaker | `evo_agents/hub/merge/breaker.py`, `evo_agents/hub/server/merge/service/breaker.py` |
| an admin's pass of a hold for a person | `evo_agents/hub/server/merge/service/passes.py` |
| the merge check of a pull request on GitHub | `evo_agents/hub/server/merge/service/check.py`, `evo_agents/worker/cli/merge_check.py` |
| the routes of the queue and the command line | `evo_agents/hub/server/merge/routes/view.py` (what they read: `merge/service/view.py`), `evo_agents/hub/cli/merge.py` |
| the queue's SQL, shapes and constants | `evo_agents/hub/server/merge/repository/`, `evo_agents/hub/server/merge/models/` (a module per service module of the same name) |
| the web's Merge queue pages | `web/src/components/merge-queue/`, `web/src/lib/merge-queue.ts`, `web/DESIGN.md` |
| the tables (schema 0079 to 0084) | `autonomy_policies` (`tables/areas/settings.py`); `merge_queue`, `merge_events`, `merge_samples`, `merge_breakers` (`tables/areas/merge.py`); `merge_checks` (schema 0187, `tables/areas/merge.py`) |

Everything runs in the job `hub.merge_queue` of the hub's worker, every minute, one pass at a time on all the hub's job
workers (`docs/hub.md`, Worker and queue).

## Setting a repo up

1. **A forge secret.** An admin of the project writes a GitLab project or group access token (scope `api`, role
   Maintainer) as a secret of kind `forge` whose `url_prefix` covers the repo's origin (Forge secrets, below).
2. **The GitLab project's settings** (gate 0): merge method fast-forward, "Pipelines must succeed" on, "Skipped
   pipelines are considered successful" off, and the target branch protected with push allowed to no one and merge to
   Maintainers. A missing setting keeps every merge request of the repo waiting, and the hub comments once on each with
   what is missing.
3. **The CI jobs** the policy names, all optional: the UAT check, the PROD deploy, the PROD check and the rollback. The
   policy names them; writing them is the repo's own work. A job the policy names that is missing from a pipeline counts
   as a failed check. The UAT deploy and check of one commit must not interleave with the next commit's; a repo that
   cannot promise it sets `merge.hold_until: uat_check`.
4. **A worker that judges.** The Judge runs on a node of the pool of the project's default agent. Its
   daemon must say it judges merge requests (the feature `merge_judge` of its heartbeat).
5. **The policy**, with the repo in mode `auto`: `evo-agents hub policy set --file policy.yaml`.

```yaml
# policy.yaml
repos:
  lumen-api:
    mode: auto
    prod_release: after_uat
    after_uat_hours: 4
    jobs:
      uat_check: smoke-uat
      prod_deploy: deploy-prod
      prod_check: smoke-prod
      rollback: rollback-prod
merge:
  hold_until: merged
audit:
  sample_rate: 0.1
```

## The autonomy policy

A policy is an object of sections. A revision holds only the keys its writer set; a key it leaves out reads as its
default, so a key a later release adds reads its default in every older revision. A project that never wrote one is at
revision 0: every repo `off`.

| Key | Default | What it says |
| --- | --- | --- |
| `repos.<repo>.mode` | `off` | `auto`: the hub merges the repo's merge requests in scope; `off`: a person does. `auto` is refused for a repo on github.com |
| `repos.<repo>.target_branch` | null | the branch the queue merges into; null: the repo's default branch on the hub |
| `repos.<repo>.release_branch` | null | the branch the repo releases from; a use case is delivered once its merge is in it (`docs/loop.md`); null: the target branch |
| `repos.<repo>.prod_release` | `immediate` | when the hub runs the PROD deploy: `immediate`, `after_uat`, or `manual` |
| `repos.<repo>.after_uat_hours` | 4 | hours of a green UAT check before the PROD deploy, with `after_uat` |
| `repos.<repo>.jobs.uat_check`, `.prod_deploy`, `.prod_check`, `.rollback` | null | the CI job of each; null: the repo has none |
| `repos.<repo>.merge_check` | `off` | `on`: a run's pull request is judged at its head before the run merges it; `off`: it is not. `on` is refused for a repo not on github.com |
| `merge.opt_in_label` | `evo-merge` | the label a person puts on a merge request to ask for the queue |
| `merge.risk_paths` | `[]` | globs added to the risk paths the code knows |
| `merge.hold_until` | `merged` | how far the merge request before must get before the next one of the same branch starts: `merged`, `uat_check`, `prod_check` |
| `merge.pipeline_minutes` | 60 | the longest the hub waits for a pipeline, a rebase or a job |
| `judge.model` | null | the first Judge's model when it is not the Builder's; null: a Claude model other than the Builder's. A person's merge request, which no Builder made, gets it or the runtime's default. The queue's Judges always run on Claude Code, never Codex: a Judge of the Builder's family is made up for by the deterministic gates, the hidden checks, the second Judge and the audit samples |
| `breaker.target_red_minutes` | 30 | the target branch red this long trips the breaker |
| `breaker.reverts_in_a_row` | 2 | this many automatic reverts in a row trip it |
| `breaker.revert_rate_factor` | 2 | a 14-day revert rate this many times the repo's baseline trips it |
| `breaker.revert_rate_max` | 0.10 | the revert rate that trips it while the repo has no baseline |
| `breaker.baseline_min_merges` | 10 | merges of the first 14 days a baseline needs |
| `breaker.judge_misses_7d` | 2 | passes of the Judge found wrong in 7 days that it allows |
| `audit.sample_rate` | 0.10 | the share of merged merge requests an admin is asked to check |

The policy has no key that caps the size of a diff or the merges of a day: no merge request waits for its number of
lines or files, and the breaker never counts merges per day.

Every member with a grant on the project reads the policy; only an admin of the project writes it. A write is the whole
policy, never a patch, and becomes the next revision with the writer's note; a write equal to the newest revision
writes nothing. `--if-revision` (`if_revision` of `PUT`) refuses a write when someone wrote another revision meanwhile
(409). Writing is strict: an unknown key, a bad value, a repo the project does not list, `auto` on github.com, or `merge_check: on` off github.com is 422.
Reading is lenient: a value a newer release refused reads as its default. Every revision is kept and adds an audit row
`policy.set` naming the revision and the keys it changed, never a value.

An agent never writes the policy. @builder proposes a change as a proposal of kind `policy` that names each key by its
dotted path; an admin of the project approves it in the Inbox and the hub writes it as the next revision, with the note
`proposal N of @builder: ...`. Rolling the proposal back writes a copy of the revision before it
(`docs/plugins.md`, Builder).

```sh
evo-agents hub policy show --project demo                  # every key now, (default) where the policy sets none
evo-agents hub policy show --revision 3 --project demo
evo-agents hub policy set --file policy.yaml --note "lumen-api on auto" --if-revision 3 --project demo
evo-agents hub policy history --project demo               # the revisions, newest first, with the keys each changed
evo-agents hub policy diff 2 4 --project demo              # the keys whose value differs (0 is no policy)
```

In `policy.yaml` only `true` and `false` are booleans, so `mode: off` stays the word `off`.

## Which merge requests

A merge request is in scope when its repo is in mode `auto`, a forge secret of the project covers the repo's origin,
it targets the repo's target branch, and it comes from a branch of the same GitLab project (never a fork). It comes
from one of:

- `plan`: the hub opens it with the forge secret once every step a plan names for the repo is done, plan runs and step
  runs alike, from the branch the plan names for the repo; or it takes the merge request already open on that branch;
- `task`: the hub opens it from a task run's branch once the run ended done;
- `builder`: the Curator's, which a Builder's push opened and whose Judge passed it (`docs/curator.md`);
- `label`: a person's, carrying `merge.opt_in_label`, put there by a member of the GitLab project with the role
  Developer or above;
- `revert`: the revert the hub opens of a merge that broke a check (After the merge, below).

A draft waits. Anything else stays open for a person, untouched. A merge request leaves the queue when its repo goes
back to `off`, when it goes out of scope, or when a person merges or closes it on GitLab; the ledger's line `closed`
then keeps what GitLab said of it (`gitlab`: `merged` or `closed`, and for a merge `merge_commit_sha`), and the Loop
counts one a person merged as through (`docs/loop.md`, row 10).

## The gates

Each merge request passes these in order, the cheap ones first. Each gate is a line of the queue's ledger with its
reason, and the first that does not pass stops the others. A gate that waits for something on GitLab (a pipeline, a
setting, the end of a draft) keeps the merge request `gating` with why; any other failure makes it `blocked`, which only
a new push moves. The hub comments on the merge request once for each reason that blocks it.

| Gate | Passes when |
| --- | --- |
| 0, the repo | the GitLab project's settings of Setting a repo up, step 2, hold |
| 1, the pipeline | the head pipeline ran on the merge request's head and succeeded; a skipped pipeline, or a head commit that asks CI to skip it, is not green; a running one waits up to `merge.pipeline_minutes` |
| 2, the plan's repo | the merge request is of the repo's GitLab project and from the branch the plan, task run or Curator's change names; a person's passes |
| 3, score hacking | the diff shows no sign of score hacking (`diff_signs.hack_signs`); one sign holds the merge request for a person |
| 4, the checks | the judge run runs the verify of the plan's steps for the repo and the project's hidden checks before its agent reads the diff; each exits 0 |
| 5, the Judge | Claude, in a context of its own that never holds the Builder's transcript, passes each of `work`, `description` (the title and description match the diff), `tests`, `scope` and `safety`, and no finding of an earlier round is left open on them (Findings across rounds, below); and a security pass of its own passes `security` (The security pass, below) |
| 6, the risk | computed, not judged: high when a changed path matches the risk paths (migrations, SQL, auth, security, permissions, deploy files, Docker, Kubernetes, Helm, Terraform, `.env`, secrets, dependency manifests and lockfiles) or `merge.risk_paths`, when the path rules of the Curator's tiers give it level 2 or more, or when the knowledge graph says the diff reaches such a path; a graph that cannot tell is named in the reasons, and the risk then comes from the paths alone |
| 7, the second Judge | for a high risk alone: Opus, on `migration`, `auth`, `deploy`, `dependencies` and `rollback`, and the same security pass on its model |

**A hold for a person.** Gate 3 is the one gate that holds a merge request for a person: the signs of score hacking
may be the work the plan asked for, such as a plan run that adds its tests to `.gitlab-ci.yml`. An admin of the project
reads the diff and passes the hold with a reason (`evo-agents hub merge pass REPO IID --reason ...`, or `POST
.../merge-queue/{id}/pass`). The merge request is gated again at the same head and the queue goes on from that gate:
the risk, the checks, the Judges (unless their verdict holds for the patch), its turn, the pipeline at its rebased head
and the merge all still apply, and at the rebased head gate 3 lets the signs through while the patch is the one the
gates passed. The judge run's claim says that an admin passed gate 3 at the head it judges (`signs_passed`), so the
worker's Judge starts and weighs each sign against the plan, as a merge check's Judge does: a sign the plan asks for is
no finding, and one it does not ask for fails its dimension. Its verdict says it weighed them (`signs_weighed`), and the
hub takes it on to gates 4 to 7 instead of holding the merge request at gate 3 again on the worker's reading of the
same patch. Without a pass at that head, the signs the worker finds still hold the merge request at gate 3, even those
the hub's own reading missed (a diff longer than GitLab shows), and a verdict held there does not count as the
Judges' for the patch: once an admin passes that hold, the Judge judges the patch. A worker that predates
`signs_passed` still fails the signs unjudged after a pass; the hub then holds the merge request at gate 3 again and
says its Judge did not weigh them. A new push, or a rebase that changes the patch, takes the pass back, and the hold it
comes to again needs a new pass. The ledger has the pass as a line of gate 3 passed that names the admin and the reason, and the gate's
line at the next pass names the pass; the audit says `merge.pass`. Any other block moves only with a new push, and a
revert's gate 3 (its diff undoing the merge) is passed by no person. The hub's comment on a merge request held at gate
3 says that an admin may pass it, and the decision board's item of a held merge request says how it goes on. When a
merge request is first held at gate 3 at a head, whatever its source, each admin of the project gets the notice
`merge_held`: the repo, the merge request, the kinds of the signs and the `evo-agents hub merge pass` command. The same
hold at the same head is told once; the board's item adopts the notice, and an admin's pass marks it read.

A judge run of the queue is a run of kind `judge` on no plan and no schedule, dispatched as the admin who wrote the
policy's newest revision. A project has one judge run active at a time, the Curator's included. A judge run that ends
without a verdict is queued again, three times in all, then the merge request is blocked. A verdict holds for a patch,
not a commit: the lines each file adds and removes, without line numbers or context. A rebase that keeps the patch keeps
the verdict, and the Judge does not run again.

**Findings across rounds.** A Judge names each thing it finds wrong as a finding: an id that stays the same for the
merge request (`F1`, `F2`, and on), the dimension it fails, the file and line, and what is wrong. A dimension the Judge
fails without a finding gets one with the dimension's reason. The findings live in the merge request's verdict
(`merge_queue.verdict`, key `findings`), and the `judged` line of the ledger has those the round raised and its marks.
A new patch drops the Judges' verdicts and keeps the findings. The prompt of the next Judge lists those still open on
its own dimensions, and asks it to mark each one `fixed`, `not_fixed` or `no_longer_applies` with the file:line that
shows it before it reviews the change again. The hub checks the marks itself (`evo_agents/hub/findings.py`): an open
finding the Judge marked `not_fixed`, left unmarked, or closed without a file:line fails its dimension, and so does a
new finding on a dimension the Judge passed. The hub's comment on a merge request a Judge blocks gives each open
finding in full the first time, and after that names it by its id alone. A verdict kept before findings existed reads
as one with none. The Judge still never reads the Builder's transcript.

**The security pass.** Both Judges also run a security review that is a separate turn of an agent, in the same judge run
and after the Judge's own turn, so `security` is judged by an agent that has not read the Judge's reasoning, the
description of the merge request or anything the Builder wrote (`evo_agents/hub/security_pass.py`). The text is the
`security-review` command of anthropics/claude-code-security-review (MIT), copied at a pinned commit into
`evo_agents/hub/security_review/` with its license beside it; the one change is that its diff starts at the merge base
of the merge request, not at `origin/HEAD`. A first turn finds the vulnerabilities the change adds, at most 10. Then one
turn for each finding, in a session of its own, filters false positives and scores it from 1 to 10; a finding under 8
goes. A finding left fails `security` and enters the merge request's findings (Findings across rounds) with its path and
line; none left passes it. A pass that gives no readable findings, a score that cannot be read (the finding stays) or a
verdict posted without the pass also fails `security`, so a pass that did not run never passes. The pass reads the
whole change again at every head, so it marks nothing: the hub closes the `security` findings still open as
`no_longer_applies` and raises again what the pass still sees. The verdict and the `judged` line of the ledger keep
`security`: the turns it took, the candidates before the filter and its cost in USD where the runtime reports it. The
pass adds one turn that finds and one for each finding, on top of the Judge's own turn; a change with no finding costs
one more turn. Changing the model of the Judge's route changes the cost of the pass with it.

### The principal's K5 and K6

Above the policy, the hub reads the autonomy of the person the run that made the merge request acts for, its principal
(`docs/autonomy.md`, `evo_agents/hub/server/autonomy/service/gates.py`), as the stricter of the run's snapshot and the value
now. A merge request no run made, a run without a snapshot, and a principal at A5 pass as before.

- **K5 at the last gate** (`merge.service.gate.ready`). Auto lets the merge request into the queue; notify lets it in and,
  once merged, sends the principal the notice `autonomy`; ask keeps it `judging` with the reason "waits" while a
  decision of category `autonomy` is open to the principal (to the person they report to when they are an intern), and
  lets it in once they approve; deny, or a refused decision, blocks it with the class, the mode and the source in its
  reason. A K5 at `notify:ask_on_risk_paths` (A2) asks when the merge request touches a risk path.
- **K6 at the PROD deploy** (`post_merge`). Before the job `prod_deploy` runs, K6 of the principal of every run whose
  merge the deploy carries is read: ask waits on the decision, deny or a refusal leaves PROD where it is with the
  reason on the target's row, notify deploys and tells the principal.

A repo in mode `off` caps K5 at ask and `prod_release: manual` caps K6 at ask (source `policy:<project>/<repo>`); that
ask is the policy's own, which the queue and the approval of a manual release already hold, so the gate adds no
decision for it. A merge request a run opened names its principal and agent in its description (`Evo-Principal`,
`Evo-Agent`). Every verdict writes `autonomy.decided` to the audit (the floor S1).

## The queue

A merge request whose gates passed is `ready`. Each target branch of a repo has one queue, and one merge request of it
has the turn at a time: the one ready first. A revert goes first. A merge request merged before it holds the next turn
back until it reaches `merge.hold_until`: `merged` (the default) holds nothing, `uat_check` and `prod_check` wait for
that check of the merge.

1. **Rebasing.** The hub reads the head of the target branch, asks GitLab to rebase the merge request onto it, and
   waits for GitLab. A rebase GitLab fails, or one still running after `merge.pipeline_minutes`, blocks it. A merge
   request whose head already holds the head of the target branch, a revert opened on it among them, is not rebased:
   GitLab would start another pipeline on the same head and refuse the merge while it runs, though the head pipeline
   it shows for a moment is still the green one before it.
2. **Testing.** The target branch moving sends it back to `ready` at the head of the queue, to be rebased again; after
   three rebases in a row it is blocked. A push of someone else sends it back to its gates. The pipeline of the new head
   that fails runs again once, and failing again blocks the merge request. Green, gates 0, 1 and 3 are read again at
   that head: the same patch goes on to its merge; a new patch goes through its gates and Judges again, keeping its
   place.
3. **Merging.** GitLab merges it only while its head is still the sha its pipeline passed on, by fast-forward. A push
   in between sends it back to its gates; the target branch moving sends it back to `ready`; a pipeline of its head
   still running (`ci_still_running`) sends it back to testing, to wait for that pipeline; any other refusal blocks it
   with GitLab's words.

Each move is written to Postgres before the GitLab call it leads to and read back from GitLab at the next move, so a
hub that restarts mid-turn goes on where it was. Each move is a line of the ledger (`rebased`, `pipeline`, `retried`,
`gate`, `head`, `queued`, `merged`) and each merge an audit row `merge.merge`.

## After the merge

**The checks.** Each merge has its commit on the target branch and the pipeline that commit runs there. The UAT check
is the job `jobs.uat_check` of that pipeline; a repo that names none has the pipeline itself as its check and no check
after deploy. The PROD check is `jobs.prod_check` after `jobs.prod_deploy`. The hub plays a manual job. A job that fails
or is cancelled runs again once to rule a flake out. A check ends `passed`, `failed` (failing again after its retry),
or `none`: cancelled or skipped after its retry, a named job missing from the pipeline, or still running after
`merge.pipeline_minutes`.

**The culprit.** The last good commit of a branch is the newest merge whose check passed; every merge before it is
cleared with it. When a later check fails or has no result, the merges from the oldest after the last good one up to it
are the suspects, and the oldest decides: its own check failed, and it is the culprit; its check still runs, and the
hub waits; its check has no result, and the hub reverts nothing and asks each admin of the project in the Inbox,
listing the suspects. An admin then asks for the revert of one.

**The revert.** The hub opens `evo-revert/<iid>` from the target branch with a revert of each commit of the culprit,
newest first, and its merge request goes first in the queue. It passes the pipeline and a check that its diff undoes the
merged diff exactly, never a Judge or a sample. Once it merges, the culprit is `reverted`.

**PROD.** Deploys of a branch go in merge order, one at a time; the next starts once the PROD check of the one before
ended.

| `prod_release` | The hub runs the PROD deploy |
| --- | --- |
| `immediate` | of the oldest merge whose UAT check passed, at once |
| `after_uat` | of the newest merge whose UAT check passed `after_uat_hours` ago |
| `manual` | of the merge an admin approved: each admin gets the question in the Inbox, and Approve release on the Merge queue page answers it |

A merge that comes after a culprit whose revert is not merged yet is never deployed alone: the revert's deploy carries
it. A PROD check that fails after its retry, or has no result, has the hub run `jobs.rollback` first, with the variable
`EVO_ROLLBACK_TO_SHA` set to the last commit whose PROD check passed. The deploy's merge is then the culprit, reverted
as above, only when the deploy carried no other merge; otherwise the hub rolls back and reverts nothing. A rollback
always trips the breaker.

The Inbox notices of what follows a merge are of the kind `merge_default_branch`, name the repo, the branch and the
commits, carry what the hub asks (`sample`, `release`, `revert`) and link to the project's Merge queue page. Each step
is a line of the ledger (`uat_check`, `prod_deploy`, `prod_check`, `retried`, `rollback`, `revert_opened`, `reverted`,
`sampled`, `sample_answered`) and what acts on GitLab an audit row (`merge.deploy`, `merge.rollback`, `merge.revert`).

## The breaker

Each repo has a breaker, armed until one of these trips it, the thresholds being the policy's `breaker.*` keys:

| Cause | Trips when |
| --- | --- |
| `uat_check`, `prod_check` | a UAT check, PROD deploy or PROD check failed again after its retry, or has no result |
| `rollback` | the hub rolled PROD back |
| `revert` | GitLab would not revert a culprit (a conflict), or the revert's merge request was blocked |
| `target_red` | the newest pipeline of the target branch failed, whoever pushed it, and none passed since, for more than `breaker.target_red_minutes` |
| `reverts_in_a_row` | `breaker.reverts_in_a_row` merges in a row were found the culprit of a failed check |
| `revert_rate` | the share of the merges of the last 14 days found the culprit is over `breaker.revert_rate_factor` times the repo's baseline (its first 14 days in mode `auto`); before a baseline of `breaker.baseline_min_merges` merges, over `breaker.revert_rate_max` |
| `judge_misses` | more than `breaker.judge_misses_7d` merges the Judge passed were found wrong in 7 days: reverted, rolled back or sampled faulty |

Only what happened since the last reset counts, so a reset is never undone by what came before it. The merges of a day
never trip it.

Tripped, the hub rebases, merges and deploys nothing of that repo: its merge requests `ready` or in their turn go
`paused`, those at their gates wait there, and no PROD deploy starts. What undoes the failure still runs to its end:
the rollback, the PROD check of a deploy already under way, and the reverts, which go through their gates and their
turn. The hub keeps following the checks of the merges already merged, to find the culprit. Each admin of the project
gets a notice `merge_paused` in the Inbox, and on Telegram or any channel they linked. Other repos of the project go on.

Only an admin of the project resets it, from the Merge queue page or with `evo-agents hub merge resume REPO`: the
breaker is armed again, its paused merge requests are ready again at their place, its notices are read, and the audit
says `merge.resume`.

## Audit samples and figures

A merge request the queue merged, a revert aside, is drawn for an audit sample at merge time with the policy's
`audit.sample_rate`. Each admin of the project gets it in the Inbox and answers `ok` or `faulty` with a note, there or
on the Merge queue page. A `faulty` answer counts as a pass of the Judge found wrong, toward `judge_misses`.

The figures count, for each repo, agent profile (`person` for a person's merge request) and model: merges, culprits
reverted, PROD rollbacks, passes of the Judge found wrong, and the time spent in the queue and to the checks
(`GET .../merge-queue/figures?days=N`, and the Figures tab).

## Forge secrets

A secret of kind `forge` is the hub's own: only the hub's job worker opens it, right before it calls GitLab, and no run
is ever leased it or shown it. Writing one needs the admin role on each of its projects, an end date, a `url_prefix`
not on github.com, no username and no worker. When a repo's origin has several, the hub uses the one whose
`url_prefix` covers it the longest, then the one written last, and only while its owner still holds the admin role on
the project. `docs/credentials.md`, Forge secrets, has the details.

```sh
pbpaste | evo-agents hub secret set gitlab-merge --kind forge --url-prefix https://gitlab.example.org/northwind \
  --project demo --expires 2027-09-15
```

## The merge check on GitHub

A plan run that opened a pull request on github.com, in a repo whose policy has `merge_check: on`, asks the hub to judge
it before it merges it:

```sh
evo-agents worker merge-check evo-agents            # the open pull request of the run's branch
evo-agents worker merge-check evo-agents --pr 7     # or one by its number
```

The hub reads the pull request with the workers' GitHub App (pull_requests read). It must be open, of the run's branch
and not from a fork. The hub then opens a wait of the run, as `evo-agents worker wait` does: the agent ends its turn,
the run parks and holds no worker slot, and the verdict comes back as the message that answers the wait. A wait whose
verdict never came wakes after 24 hours; asking again reads where the check stands. A repo that leaves `merge_check`
off keeps its behaviour, and the command answers 409 there.

A plan step whose text names `worker merge-check` must run as a plan run: dispatching it alone (`POST /v1/projects/{p}/runs`)
or rerunning its step run answers 409 and queues nothing, since a run of one step cannot use the command.
A plan run that splits into step runs, because no ready node reaches every network its steps need, queues no run of such a step: the step waits for a plan run of the plan, the event of each step run it queued names it, and when every ready step is one, the plan run answers 409 and queues nothing.

The job `hub.merge_queue` queues the judge run, the same run the queue's gates 4 to 7 use: on a node of the default agent's pool, on Claude Code with a model other than the Builder's, one judge run active a project, and
tried again up to three times when a run ends without a verdict. Its worker:

1. merges origin's current base branch into the head in a scratch commit, with no branch, work tree or hook touched. A
   conflict fails the check with `needs a rebase` and the paths that conflict, and nothing else runs;
2. runs the verify of the plan's done steps in the repo and the project's hidden checks on that merge result. A step
   not done yet is not the pull request's to prove: the step that merges and deploys reads, in its verify, what the
   merge does, and `evo-agents worker step` runs it once the agent reports it done. When the repo asks for a Python
   environment of its worktree (`[tool.evo-agents.worker]`), each check first makes it with `uv sync --frozen`, as
   code of the change, and runs with its `.venv/bin` first on PATH, the change's own pinned tools rather than the
   machine's; the restore between checks removes it with the rest of what a check left;
3. runs the Judge, then the security pass, on the pull request's own diff at its head. The findings of each round stay
   with the pull request (`hub/findings.py`), so a later round marks the ones still open.

A first Judge that passes has the hub weigh the risk of the paths it read, as gate 6 does; a high risk has the second
Judge judge it too. The Judge never reads the Builder's transcript.

The verdict holds for the head it judged alone. Asking at a new head starts the check again, keeping the open findings,
and a judge run of the old head no longer counts (its verdict answers 409). A check that passed wakes the run with
`gh pr merge N --match-head-commit SHA`, so GitHub refuses the merge if the branch moved since. A check that failed
says why: fix it, push, and ask again. Turning `merge_check` off while a check judges fails it and wakes the run.

### Failures of the hub's own machinery

A judge run runs the code installed on its worker, never the pull request's, so a plan run cannot fix a failure of
the merge check's own machinery, and waking it with one only has it retry, park again or ask its owner. The hub reads
these failures as its own (`hub/merge/infra.py`): three judge runs ended without a verdict (`no_verdict`), the last one
failing before its agent ran (`judge_setup`), the Judge's agent ended without a verdict (`judge_silent`), every check
that failed also fails on the base branch alone (`base_fails`; the worker runs each failed check again on origin's base
branch and the Judge reads that the base fails it), and the security pass gave no result (`no_security`). They count
only when nothing of the pull request fails the check too: a conflict, a check that fails on the merge result alone, a
dimension the Judge failed, an open finding or another head read send the failure back to the run as before.

Such a check is held for the project's triage instead (`hub/server/merge/service/holds.py`): it stays `judging`, the run's
wait stays open and the run stays parked, and nobody asks its owner. The hub writes the facts in the project's triage
chat, in one thread a check, and mentions the project's agent, which starts a chat run for the run's owner. The agent
fixes the system (a pull request of the hub's code it merges, a worker set right, the base branch made green), then:

```sh
evo-agents worker triage merge-check rejudge --reason "the judge's git lacked merge-tree; fixed by the pull request named"
evo-agents worker triage merge-check return --reason "the test fails on this branch alone after all"
```

`rejudge` judges the check again from its first Judge, and that verdict wakes the run; `return` hands the failure back
to the run. A hold nobody ended within 6 hours is judged again by the hub, which says so in the thread. A check is held
3 times at one head at most; a later failure of the hub, or one while the project's triage or the hub's chats are off,
goes back to the run with a message saying the hub caused it, and asking again judges it again.

Once a check settles, the next pass of `hub.merge_queue` comments on the pull request, once a head
(`hub/server/merge/service/comments.py`): the state and why, each Judge's run on the hub, model, verdict and reasons, the
hidden checks by number with exit code and time (never what they run), the verify commands with exit code and time,
the signs the Judge weighed, the open findings, and the merge command when it passed. The reasons of the safety, auth
and security dimensions and the findings of the security pass stay on the hub. The comment needs the workers' App to
hold pull_requests write on the repo; GitHub refusing it is recorded in the check (`verdict.commented`) and not asked
again for that head. The web lists the Judges' runs at `/p/<project>/runs?kind=judge&state=all`.

The checks live in the table `merge_checks` (schema 0187), one row a pull request, with the head, the state
(`judging`, `passed` or `failed`), the verdict and the wait it answers. The verdict's `triage` key holds a check's hold
and its thread. The GitLab merge queue is not changed by it.

## Commands, routes and pages

```sh
evo-agents hub merge list --project demo                 # each repo's breaker, then the merge requests, newest first
evo-agents hub merge list --repo lumen-api --limit 20 --project demo
evo-agents hub merge resume lumen-api --project demo     # an admin resets the repo's breaker
evo-agents hub merge pass lumen-api 11 --reason "its goal is this CI job" --project demo  # an admin passes a hold
```

| Route | Who |
| --- | --- |
| `GET /v1/projects/{project}/policy`, `GET .../policy/revisions`, `GET .../policy/revisions/{revision}`, `GET .../policy/compare?from=N&to=M` | a member with a grant |
| `PUT /v1/projects/{project}/policy` | an admin of the project |
| `GET /v1/projects/{project}/merge-queue` (`?repo=`, `?limit=`), `GET .../merge-queue/figures` (`?repo=`, `?days=`) | a member with a grant |
| `POST .../merge-queue/samples/{id}`, `POST .../merge-queue/{id}/release`, `POST .../merge-queue/{id}/revert`, `POST .../merge-queue/{id}/pass` (`{"reason": ...}`), `POST .../merge-queue/repos/{repo}/resume` | an admin of the project |
| `GET /v1/worker/runs/{id}/merge-judge`, `POST /v1/worker/runs/{id}/merge-verdict` | the worker holding the judge run, with the run's key |
| `POST /v1/worker/runs/{id}/merge-check` (`{"repo", "number"?, "branch"?}`) | the worker holding the plan run, for its agent's `evo-agents worker merge-check` |
| `POST /v1/worker/runs/{id}/triage/merge-check` (`{"action": "rejudge"\|"return", "reason"}`) | the worker holding the chat run of a held check's thread, for the plan run's owner (403 for another member, 404 outside such a thread, 409 for a check no longer held) |

The web's Merge queue entry of a project, after Runs, has three tabs: Queue (`/p/{project}/merge-queue`: the merge
requests waiting, in their turn and after their merge, why each waits or is blocked, the events after a merge, each
repo's breaker, and the samples waiting for an answer), Figures (`.../merge-queue/figures`) and Policy
(`.../merge-queue/policy`: the policy now, its form, its revisions and the comparison of two). A reader sees them all;
an admin also edits the policy, answers samples, approves a manual release, asks for a revert and resets a breaker,
the last two behind a confirmation. The page shows a hold at gate 3 and why; passing it is the command's and the
route's for now.
