---
name: checking-worker-health
description: Check the health of the workers and machines of a hub, find what each problem blocks, fix what the owner may fix and report the rest. Use for "check worker health", "health check the workers", "which workers are down", "why does this run stay queued", "machine stopped taking runs", a `machine_stopped` notice, or an ops batch of `worker.health` items.
---

# Checking worker health

Read the hub's view first, then the machine only where the hub's figures do not explain a state. Act on the workers
the caller owns; for the others, report what their owner should do.

## 1. Read the hub's view

```bash
evo-agents worker machines          # one line a machine, then "Needs you"
evo-agents worker list              # one line a worker: status, version, self-update, slots, disk, logins, heartbeat
```

With several hubs on one machine, `EVO_HUB_HOME` picks the login (a directory holding another hub's `hub login`). Use
`--json` on both to read figures: `worker list --json` rows carry `ready`, `ready_reason`, `held_runs`, `lost_runs`,
`quarantined_until`, `drained_at`, `self_update` and `health` (`cpu`, `memory`, `disk`, `logins`).

A machine in no state is healthy. The states that need a person (section Machines of
[docs/workers.md](https://github.com/maycuatroi1/evo-agents/blob/main/docs/workers.md)):

| State | Meaning | Stops runs |
| --- | --- | --- |
| `no_runs_disk` | a worker's free disk is under its reserve (20 GB by default); it takes runs again only once free disk is over reserve plus headroom (25 GB by default) | yes |
| `disk_low_soon` | free disk under 1.5 times the reserve | not yet |
| `held_memory` | the daemon held claims back for want of memory for 10 minutes | yes |
| `quarantined` | a worker lost runs and claims none until `quarantined_until` | yes |
| `not_ready` | a pool node whose newest doctor report is over 48 hours old or has a high finding | yes, for that node |
| `offline`, `offline_long` | no heartbeat from any worker of the machine, for 15 minutes or 7 days | yes |

Per worker, also read:

- `status offline` with other workers of the machine online: the machine is not offline, so only `worker list` shows
  it. A pool node's `ready_reason` then says its doctor report is too old: the daemon is not running.
- `login <runtime>=unauthorized` or `missing`: the worker claims no run that would use that runtime on the machine's
  own login. Runs that get an account lease from the hub still go. `leased` and `unknown` do not block.
- `self-update waiting`: normal while a worker of the same install holds runs. `self_update_failed` and
  `self_update_unsupported` show under "Needs you".

## 2. Find what each problem blocks

```bash
evo-agents hub run list --project P --state queued --json     # selector (pool=...) and pinned_worker_id
evo-agents hub run candidates RUN --project P                  # why each fitting worker does not take it now
evo-agents hub inbox --stale 30                                # running runs with no event for 30 minutes
evo-agents hub run list --project P --worker WORKER --state running
```

`run candidates` gives the claim's own reasons (no free slot, disk under reserve, login blocked, not ready). Look for:

- a pool whose every node sits on a stopped machine: its runs queue until the machine recovers;
- a run pinned to a worker on a stopped machine, such as the ops chat of the project's Orchestrator, which then
  cannot run to fix the machine it is about;
- a single-slot pool with a queue behind one long run.

## 3. Fix what the owner may fix

Reach a machine over ssh only when its workers are the caller's (the login before the `/` in `worker list`). Before
overwriting a file there, copy it next to itself with a dated suffix. Never print a credential.

**Disk (`no_runs_disk`, `disk_low_soon`).** On the machine:

```bash
df -h /
docker system df            # or podman system df
docker system df -v         # per image: CreatedSince, Containers, UniqueSize
du -sh ~/.evo/worker* ~/.cache 2>/dev/null | sort -h
```

The daemon already removes ended runs' worktrees and stacks, the build cache and dangling images when the drive is
short. It keeps tagged images no container uses, since one may be the only copy of a build, so those are usually
what is left. The heartbeat's `engine_unused_gb` is the sum of every row's `Reclaimable` in `docker system df`,
images under 72 hours included, so it overstates what an age-filtered prune frees.

Free room in this order, and stop once free disk is over reserve plus headroom:

1. Images older than 72 hours that no container uses and that came from a registry (a name with a registry host,
   an official image, or `<none>` with a digest): they can be pulled again. Remove them by id with `docker rmi`
   without `-f`, so an image a container starts meanwhile stays.
2. Images built on the machine (a name with no registry): rebuildable only from their source commit. Ask the owner
   before removing them unless they are clearly superseded builds of the same name.
3. Never `docker volume prune` without a filter, or remove a named volume: volumes hold data.

`docker image prune --all --filter until=72h` does step 1 and step 2 at once; use it only when the owner agreed to
drop local builds.

**Memory (`held_memory`).** Look for a process tree that outlived its run's agent, such as a background type check
or test watcher under a shell of an ended session: `ps -eo pid,ppid,rss,etime,args --sort=-rss | head -30` and
`cat /proc/pressure/memory`. Kill that tree, not the agent: the agent's session can carry on.

**Offline worker.** On Linux the daemon is the systemd user unit `evo-agents-worker.service`, or
`evo-agents-worker-<agent>.service` for an agent's worker: `systemctl --user list-units --all 'evo-agents-worker*'`
and `systemctl --user is-enabled UNIT`. On macOS, `evo-agents worker service status`. A unit disabled on purpose
means a retired worker: ask the owner to revoke it
(`evo-agents worker revoke` on the machine, which needs `hub login` there) rather than restart it.

**Not ready.** `evo-agents worker doctor` on the machine lists the findings; `evo-agents worker pool show POOL` shows
what the pool accepts. Accepting a finding (`evo-agents worker pool set POOL --accept-finding CODE`) is the pool
owner's call.

**Login.** A runtime that a pool's agents use: sign it in again on the machine or give the agent's account pool an
account of it. A runtime no pool uses: remove its binary from the daemon's PATH, which the daemon probes, rather than
sign it in.

## 4. Report

One table, problems first: machine or worker, state, what it blocks (queued runs, pools), cause, what you did, what
waits on whom. Then one line for the healthy machines. Say which figures you read on the machine and which came from
the hub, and the free disk before and after a cleanup.
