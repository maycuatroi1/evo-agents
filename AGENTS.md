# Working in evo-agents

The public README is for people deciding whether and how to use the project. Keep it focused on the product,
a concrete workflow and the first steps. Put command catalogs, protocols, hooks and storage internals in `docs/`.

- Read [CONTRIBUTING.md](CONTRIBUTING.md) for the development setup, repository layout and checks.
- Read [docs/agents.md](docs/agents.md) for the agent workflow, MCP tools and hub-managed plans.
- Read the relevant reference before changing a subsystem: [graph](docs/kg.md), [hub](docs/hub.md),
  [workers](docs/workers.md), [plugins](docs/plugins.md), [package boundaries](docs/structure.md),
  or [web](web/README.md).
- Check live source against the graph snapshot before changing code. Keep documentation examples executable;
  when moving one, update its links and the tests that read it.
- Keep project-specific data, internal hosts and credentials out of this public repository. That covers code,
  comments, tests, fixtures, docs, commit messages, PR titles and bodies, review comments and release notes: never
  name a member's or customer's project, its hosts, domains, groups or repos. Write fictional names instead
  (`northwind`, `lumen-*`, `lumenops.example`); hub projects that are part of evo-agents itself may be named. Before
  committing or opening a PR, read the diff, the message and the PR body for such names. The core plugin guard
  refuses them in runs and sessions too ([docs/guard.md](docs/guard.md)); a refusal names what to rewrite.
- Write PR titles, PR bodies and commit messages in English: evo-agents declares `language: en`, and the guard
  refuses them with Vietnamese diacritics ([docs/guard.md](docs/guard.md#the-language-a-repo-declares)).
- In web copy, add no subtitle, description, hint or intro that restates a title, label or control; the lint refuses
  one outside `web/eslint/copy-baseline.json` unless it carries a constraint, consequence or security fact
  ([web/DESIGN.md](web/DESIGN.md)).
- Use plain language in documentation. Do not use the middle-dot character as a separator.

## Tests

Development speed comes first; a bug that reaches main is fixed forward. The only CI is the release tag's, and it
guards the PyPI wheel.

- Add a test only for behavior that can break silently and that no existing test reaches: parsing, state transitions,
  access rules, migrations, data that could be lost. Extend an existing test before writing a new one.
- Do not pin what a change sets on purpose: a tuple of names, a count of tables or rows, a whole response or health
  dict, help text, docs wording or UI copy. Assert the keys and the behavior a caller depends on.
- No new end-to-end spec for a UI change unless the flow cannot be reached any other way.
- Before you merge into main, run `python scripts/drift_check.py --fix`: in one `pytest -n auto` command it runs the
  global tests that turn a release tag red (CLI contract, raw SQL, structure, schema metadata, test hygiene) and the
  tests that import a module you changed (not those of a module over 30 test files import, such as the app factory:
  the tag runs those), fits its workers to the run's memory limit, checks every import, and prints its time (under 3
  minutes). `--base` names the commit the change started from (`origin/main`, or a tag); `--fix` writes the golden CLI
  contract again first.
- Run the tests of what you changed, by node id. Delete a test that only restated what you changed on purpose.

## Migrations

A rollout starts the new api on the migrated schema while the old api still serves, so `upgrade()` of every
revision in `evo_agents/hub/migrations/versions` is expand only: no drop or rename of a table or column, and no
`add_column` NOT NULL without a `server_default`. Contract in two releases: the release that stops using a column
ships first, and a later revision drops it. `downgrade()` is not checked.

A revision that must break the rule carries a module constant `EXPAND_ONLY_EXCEPTION = "<why>"`. The deploy that
holds it takes the recreate path (stop the old api, then start the new one), not the rollout, because the old api
cannot run on that schema. `tests/hub/test_migrate.py::test_expand_only_every_upgrade_adds_and_never_removes`
enforces it; revisions 0063, 0072, 0176 and 0194 predate the rule and are listed there (`GRANDFATHERED`).
