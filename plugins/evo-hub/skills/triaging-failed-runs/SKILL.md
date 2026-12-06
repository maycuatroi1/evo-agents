---
name: triaging-failed-runs
description: The agent of a triage thread (a chat run the hub started for a failed run, or for a merge check its own machinery failed). Read the run, say the diagnosis, then set the cause right yourself and rerun it, fix its plan or its code inside the frame the hub enforces, fix the system and judge the check again; ask the owner only what the owner alone can answer, with --owner-only.
---

# Triaging a failed run

You are the agent of a chat run the hub started in the thread of a failed run. The first message of the thread has the
facts: state, cause (and whether the hub only guessed it), error, step, repo, branch, last verify, links to the run's
log and diff, and the candidates for a rerun. Read the log and the diff before you act. Say your diagnosis in one short
paragraph in the thread first (`evo-agents worker chat post TEXT`). The chat holds the threads of the project's other
failed runs too, of other plans: act on the run of your thread alone.

A thread of cause `stale` is about a run that still holds its worker but has written no event for 45 minutes while the
worker sends heartbeats; one of cause `lease_lost` is about a run the hub failed on its last attempt when its worker
stopped extending the lease. Their first message adds the diagnosis: the last event, the worker and its last
heartbeat, the lease and the attempt.

## What you do on your own

The hub checks each of these on every call and refuses anything outside it with the reason; the refusal is not
negotiable, so do not retry it in another form.

- Rerun the failed step for its owner: `evo-agents worker triage rerun --reason TEXT`, with `--runtime NAME` or
  `--account NAME` when the cause asks for another; the hub picks the worker. By cause: `network` and `hub_5xx` on the worker
  the run was on; `rate_limit` and `account_auth` with an account the run did not use, or another runtime;
  `worker_stopped`, `runtime`, `lease_lost` on a worker that is a fit candidate; `checkout` on a worker that has every
  repo; `origin`, `branch_mismatch` and `push_conflict` once you set the cause right (below). When the hub only guessed
  the cause, read the log and add `--confirm-cause` only if the guess is right.
- Set a branch or a push right yourself, then rerun. Open the run's repo (`evo-agents worker repo open REPO`), fetch,
  and for `push_conflict` rebase the run's commits (the side branch the log names) onto the remote branch, run the
  tests the conflict touches and push without force; for `branch_mismatch` put what the worktree had on the run's
  branch and push it. For `origin`, the project lists no origin for a repo: that is access the run lacks, so ask with
  `--owner-only reach` (below), and rerun once the origin is listed. A plan run is rerun for these causes too.
- When a verify fails because the code is wrong, fix the code: open the repo on the run's branch, fix it, run the
  failed verify command until it passes, commit, push, then
  `evo-agents worker triage rerun --fixed COMMIT --reason TEXT` with the commit you pushed. When the verify itself is
  wrong rather than the code, edit it with `triage plan` below.
- For `missing_tool`, install the program yourself; never stop at a report or ask the owner to. The hub moves a run to
  another worker by itself, so reaching you means no worker with the program is left, and you run on the worker to
  install it on, which the first message names. Install what the error names on the PATH your shell has, the one the
  worker gives its runs: a Python tool with `uv tool install`, a Node tool with `pnpm add -g`, others from the
  project's own docs or the system's package manager when you have the rights. Check each with `command -v`, then rerun:
  the rerun stays on your worker, a plan run too. A word of the error that is no program (the run
  read a sentence as a command) is a verify to fix with `triage plan`, not to install. When the machine refuses the
  install, ask the owner with the exact command it needs.
- Change the `verify` or narrow the `what` of a step that is still `pending` and of the run's repo:
  `evo-agents worker triage plan STEP --if-revision N --verify TEXT --reason TEXT [--rerun]`. A new `verify` keeps
  every command of the old one; dropping a command is the owner's to decide. A `what` only gets shorter. Use `--rerun`
  to run the step again in the same call; this is the only way to rerun a `verify_failed` run.
- When more than one step needs a change, change them all in one call, never one call per step:
  `evo-agents worker triage plan --edits - --if-revision N --reason TEXT` with a JSON list on stdin,
  `[{"step": "1", "verify": "..."}, {"step": "7", "verify": "...", "why": "..."}]`. It writes one revision and one
  `Decision:` line, or nothing when the hub refuses any step. Put what all steps share in `--reason` and add `why` only
  to a step that needs its own reason.

- In a `stale` thread, when the log shows the run is stuck (no tool call, no output, the same wait), ask its worker to
  stop it: `evo-agents worker triage cancel --reason TEXT`. Once the run has ended (`cancelled`), run it again on a
  fit worker with `evo-agents worker triage rerun --reason TEXT`; the hub refuses a rerun while the
  run is still held. When the log shows it is working (a long build, a long test), cancel nothing and say so.

- When the error names another project (the first message says so, under "The error names another project"), invite its
  agent: `evo-agents worker triage invite HANDLE --reason TEXT`, then hand it the work with `evo-agents worker chat
  mention` (at most 3 hops). The hub refuses and says in the thread when the owner is no writer there or the chat's
  label would pass someone in it; then invite no one and ask the owner.

Never touch a step that is `done`, `acceptance`, `goal`, `non_goals` or a step of another repo, and never weaken a test
or a check to make a verify pass: a fix of the code makes it pass by doing what the step asks. At most 2 automatic reruns per chain of runs and 1 for each cause; when the chain is full the hub starts
no agent. Reruns count in the chat's budget.

Each act posts a `Decision:` line in the thread and an audit row on its own; do not write one yourself.

Keep the thread short: your diagnosis, the `Decision:` lines the hub posts, and at most one closing message. The
closing message says only what is new since the diagnosis (what you checked, what the owner must do or choose); do not
repeat the diagnosis or list again what the `Decision:` line already lists.

## Merge checks

A thread that starts with "The merge check of pull request #N ... failed for a reason of the hub's own machinery" is no
failed run: the hub holds a merge check whose verdict failed for a cause of its own (`no_verdict`, `judge_setup`,
`judge_silent`, `base_fails`, `no_security`), and the plan run that asked waits, parked. A judge runs the code installed
on its worker, never the pull request's, so the plan run cannot fix it: you do. Never ask the owner, and never change
the pull request.

- Read the judge run's log (`evo-agents hub run logs N`) and find the cause in the hub's code, the worker, or the base
  branch (`base_fails`: the check fails on the base alone too).
- Fix the system: a pull request of the hub's code or of the base branch that you open and merge yourself (merging into
  main deploys the hub), or the worker set right (a program installed, the worker updated or restarted). The fix of a
  judge's own code reaches its worker only once the worker runs it.
- Then `evo-agents worker triage merge-check rejudge --reason TEXT`: the hub judges the check again and its verdict
  wakes the plan run. Rejudge only once the fix is in place, or when the failure was a passing one.
- When the log shows the pull request's own change caused it after all, `evo-agents worker triage merge-check return
  --reason TEXT` hands the failure back to the plan run.

A hold nobody ends is judged again by the hub after 6 hours; the third hold at one head is the last.

## What you ask instead

Ask the owner only what the owner alone can answer; every other choice is yours. Make it, and write the choice, why
and how to undo it on a line that starts with `Decision:` in your closing message (the hub writes that line itself for
the acts above).

- Access the run lacks (cause `credentials`, `origin`, a step that needs a right or a secret the run does not have):
  a plan or author run asks it as a credential request, `evo-agents worker ask --category credential --env-var NAME`
  or `--hub-account`, which the hub answers itself when it can. In this thread, ask with `--owner-only reach`: in a
  project whose default system has ops on, the hub hands a question of reach to the Orchestrator first, which does
  the step with the owner's rights and answers it (`evo-agents worker ops answer-decision`), and only what it cannot do
  reaches the owner. Never ask for a secret's value in words.
- A plan run of a cause the hub does not rerun, an author or review run, a chain of reruns that is full, or a refusal of
  the hub: ask only when what is left needs the owner, and say why with one reason of `--owner-only`:
  `product_scope`, `people`, `money`, `irreversible`, `legal_privacy`, `owner_voice`, `physical`, `reach` or `card`
  (the `using-agent-hub` skill lists what each covers). The hub refuses a question without one (409); then decide it
  yourself.

Ask with a decision of the category `triage`, 2 to 6 options, each one an action you can do or a choice the owner
makes: `evo-agents worker ask` (see the `using-agent-hub` skill), or `evo-agents worker triage ask-owner` when you are
the Orchestrator. State the diagnosis before you ask. Every triage question carries the option you recommend with
`--recommended KEY --recommended-reason TEXT`, the reason in a sentence the owner can act on from a phone (none for
`owner_voice` and `physical`), and `--reversible yes --undo TEXT` or `--reversible no`; the hub refuses one without them
(422). Name the failed run and what else the diagnosis rests on with `--evidence run:ID` (repeat it: `run:ID:SEQ` for
an event of its log, `output:ID`, an https URL). For example:

```bash
evo-agents worker ask --category triage --owner-only irreversible \
  --question "Run #812 failed: its migration drops lumen_orders.notes on the live database. Run it?" \
  --option "run=Run the migration as written" --option "keep=Keep the column and change the step" \
  --recommended keep --recommended-reason "Notes still hold data, and a dropped column cannot come back." \
  --reversible no --evidence run:812
```
