# Guard: private names out of public repos

The core plugin **guard** (`evo_agents/core_plugins/guard`) keeps the private names of a hub's projects out of the
repos they publish. A project lists its private names (its own name, hosts, domains, groups, repos) and the repos it
publishes; the hub hands every worker and member the union of both, and their guards refuse a commit message, a push,
or the text of a pull request, issue, comment or release bound for a published repo that holds one of the names.

A rule in an agent's instructions is read by the agents that load those instructions. The guard runs in every run of a
worker and in every Claude Code session with the evo-hub plugin, whatever instructions it loaded.

## The lists

A project enables the plugin like any other (`evo-agents hub plugin enable guard --project P`, or the project's Plugins
page). Its admins, and the hub's, keep both lists; its members read them:

```sh
evo-agents hub guard add-term "Northwind" --project northwind --note "the client's name"
evo-agents hub guard add-term "northwind-ops.example" --project northwind
evo-agents hub guard add-target maycuatroi1/evo-agents --project evo-agents
evo-agents hub guard add-target "github.com/acme/open-*" --project evo-agents --language en
evo-agents hub guard set-target 7 --language none --project evo-agents
evo-agents hub guard terms --project northwind
evo-agents hub guard check notes.md --repo maycuatroi1/evo-agents --project evo-agents
```

| Route (under `/v1/x/guard/<project>/`) | Who | What |
| --- | --- | --- |
| `GET terms`, `GET targets` | a member of the project | the lists |
| `POST terms` `{term, note}`, `DELETE terms/{id}` | an admin of the project or of the hub | 409 for a term of the same words, 422 for one without a letter or digit |
| `POST targets` `{pattern, note, language}`, `DELETE targets/{id}` | an admin of the project or of the hub | a URL, `OWNER/REPO` (GitHub) or `host/owner/repo`, `*` and `?` as wildcards; `language` is `en` or none |
| `PATCH targets/{id}` `{language}` | an admin of the project or of the hub | sets the language the repo declares, `en` or `none` |
| `POST check` `{text, repo}` | a member of the project | the names the text holds, and whether the repo is guarded; nothing is kept |

Each change is one audit row (`guard-term.add`, `guard-term.remove`, `guard-target.add`, `guard-target.set`,
`guard-target.remove`) whose target names the row's id, never the term. The tables are `guard_terms` and
`guard_targets` (migration 0192; `guard_targets.language`, 0295).

## The language a repo declares

A target may declare the language of the text written to it: `language: en`. For such a repo the guard also refuses,
at every point where it refuses a private name, a pull request's title and body (and any other text `gh` writes) and
a commit message that hold a word with Vietnamese diacritics (`private_names.language_hits`): the marks only
Vietnamese writes on a Latin letter (horn, breve, hook above, dot below, a tone on a circumflex vowel) and `đ`. Plain
accents of French or German words (`café`, `naïve`, `über`) pass. A push reads the messages of its commits for it,
never the lines they add, so a translated file still goes. The refusal lists each word and the text around it.

evo-agents declares `en`: migration 0295 sets it on the target `github.com/maycuatroi1/evo-agents`.

## How a name matches

`evo_agents.private_names` splits a text into words (runs of letters and digits, lowercased after NFKC), so `-`, `_`,
`.` and spaces separate words. A term matches the same words in a row in any case: `northwind-ops` matches
`Northwind Ops`, `northwind_ops` and `NORTHWIND.OPS`. A term of one word of at least five characters also matches
inside a longer word (`NorthwindCLI`, `northwindharness`), and a term of several words also matches them written
together (`northwindops`). Two words of a term may stand apart by at most three spaces, tabs or `-_./:@`
(`GAP`), never across a line break.

## Agent handles

GitHub reads a bare `@ea-dev` in a pull request, issue or comment as a mention of the GitHub user `ea-dev`, who is
someone outside the project (PR #951 sent that user a notification for "Made by @ea-dev"). The policy therefore also
carries the handle of every agent of the hub, hashed (`private_names.handle_hash`), whenever it has a target. The `gh`
shim and the member's hook refuse what `gh` writes to a guarded repo when it names one of them as a bare `@handle`; in
a code span (`` `@ea-dev` ``) or without the `@` it goes. `private_names.mentions` reads a mention as GitHub does: never
inside code, an e-mail address, a path or a URL. A commit message is not checked for it.

The hub itself puts every `@name` in a code span in the title and body of a pull request it opens or changes and in
the comments it writes (`private_names.quoted`, in `merge.service.pulls`), on any repo: a session's title such as
`@ea-dev in Work: ...` becomes the title of its draft.

## The policy

`GET /v1/guard/policy` (a member, or the agent of a run) and `GET /v1/worker/guard/policy` (a worker) answer the hub's
policy: the terms of every project that enables the plugin, each as `{h, n, part}` (a salted BLAKE2b of its words, how
many words, and the length of a term matched inside words), the targets, and `languages`, the targets that declare a
language (left out when none does), and `handles`, the hub's agent handles hashed (left out with no target or no
agent). No term is in clear, so the file a machine keeps, a log line or an agent that
reads it never spells one. `digest` is empty when there is no target, or neither a term, a language nor a handle:
nothing is guarded then. The answer carries an `ETag` and takes `If-None-Match`.

## The guards

**Worker** (`evo_agents/worker/guards/policy.py`). The heartbeat answer's `settings.guard` is the policy's digest. When it
differs from the policy the worker holds, the daemon fetches the policy into `<worker home>/guard/policy.json`, or
removes the file for an empty digest. Its environment names the file in `EVO_GUARD_POLICY` from its start, so:

- the daemon's own pushes (`gitops._send`, beside the lease check of floor S3) are refused when the remote is guarded
  and a commit they send holds a name, in its message, a path or an added line (`PushRefused`, which fails the run with
  the reason). A commit counts as sent unless the remote the push goes to has it (one only another remote has is
  read too), and a push whose commits git could not read, because it failed or ran out of time, is refused as well;
- the run's git hooks (`authorship.hook_script`, the `core.hooksPath` the run's git configuration names) run
  `python -I -m evo_agents.guard_check hook` for `commit-msg` and `pre-push`, then the checkout's own hook with what git
  gave it;
- a `gh` shim (`<worker home>/guard/bin/gh`) comes first on the agent's PATH: `gh pr|issue|release` commands that write
  text, `gh api repos/OWNER/REPO/...` calls with fields or `--input` (`repos/{owner}/{repo}/...` reads as the
  checkout's repo, as gh fills it) and `gh api graphql` mutations (the query and its variables; the repo of their
  `owner` and `name` fields, else the checkout's), to a guarded repo, are refused when the text (flags, `--body-file`,
  standard input) holds a name; anything else runs the real `gh` unchanged. The worker puts the shim there too for a
  run that holds a git lease, guard policy or not. In a run (`EVO_RUN_ID`) whose environment has no `GH_TOKEN` or
  `GITHUB_TOKEN`, the shim asks the run's socket, as git's credential helper does, for the lease of the repo on
  github.com that `gh` works on (`-R`, the repo of `gh api repos/OWNER/REPO/...`, `GH_REPO`, else the checkout's
  `origin`; a lease alone on the host without one) and sets it as `GH_TOKEN` in the real `gh`'s environment alone,
  never in its arguments or the shell's. `gh auth` gets it only for `status` without `--show-token`, so no `gh`
  command prints it. A run of the Curator gets none without its ticket, as with git.

A run in a container of an environment gets neither the hooks nor the shim: its git and PATH are the image's.

**Member** (`evo_agents/hub/guard/hook.py`). SessionStart keeps the policy in `~/.evo/hub/guard-policy.json` (a hub
without the plugin answers 404 and the file goes). The PreToolUse hook of Bash (`evo-agents hub hook pre-tool-use`)
denies a command that commits, pushes or writes with `gh` to a guarded repo when its text, a file it names for a
message or body, or the commits a push sends hold a name. It reads every `git push` of the command, and the commits
of each refspec's source. A delete (`--delete`, `-d` or a `:dst` refspec) sends no commit and no new name, so the hook
reads nothing for it and leaves the name of the branch it deletes out of the text it checks: deleting is how a name
already on the remote goes away. The `pre-push` hook does the same for a zero local sha. The reason shows each name as
the session wrote it.

**Hub** (`evo_agents/hub/guard/core.py`). A pull request the hub opens on a guarded repo (a chat or task run's draft, a
Curator change, a release) has each name in its title and body replaced with `[private]`; the log counts them. On a
repo that declares `en`, a title or body with Vietnamese diacritics is replaced as a whole with
`[written in another language than en]`, since the hub cannot write it again.

## What it does not cover

An edit made in GitHub's web page, a commit pushed with `--no-verify` by a process outside a run, and text written to
a public repo outside GitHub's pull requests, issues and releases. The guard does not rewrite history: a name already
pushed stays in the commits and in the edit history of a pull request until someone removes it.
