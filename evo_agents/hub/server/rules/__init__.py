"""The rules of the hub, kept as revisions (plan corrections-reach-every-run, criteria a1, a11 and a12; the model in
``evo_agents.hub.rules``). Tables rules, rule_revisions and rule_recurrences, schema 0285.

- GET /v1/rules: the caller's personal rules, and with ``?project=`` the rules of that project they see (404 without a
  grant); ``?scope=`` and ``?status=`` keep one scope or status, and ``?sink=`` reads through a sink of the project.
  GET /v1/rules/{ref}: one rule by its code (R-<number>), with its revisions and its newest recurrences.
- POST /v1/rules: a new rule at revision 1, active unless ``status`` is proposed. ``from_memory`` makes it from a
  feedback memory of the caller (in the project, or a personal one), whose body below the frontmatter becomes the
  content unless the body gives one; the rule keeps the memory's id. The memory stays as it is.
- PUT /v1/rules/{ref}: the next revision of the content or the label. POST .../accept makes a proposed or retired rule
  active, POST .../retire retires one; each 409 when the rule has that status already. ``if_revision`` other than the
  revision now is 409. A rule is never deleted.

A personal rule is its owner's alone: nobody else reads it, and a scoped token (the agent of a run) neither reads nor
writes one. A rule of a project or a repo is read by a reader of the project, when its label passes the read rule (the
member's grant on the web, else the sink, Claude Code's by default), and written by a writer, never by the agent of a
run; its label obeys the project's write rule. A rule the caller may not read is 404, as one that is not. Writes of one
rule wait for each other (its row is locked). Each revision adds an audit row ``rule.set``, ``rule.accept`` or
``rule.retire`` naming the rule, its revision and the fields whose value changed, never a value.

The package has four layers, which lint-imports keeps in this order (contract hub-rules-layers in pyproject.toml):
``routes`` opens the transaction and passes it to ``service``, which checks and decides, and reads and writes through
``repository``; ``models`` holds the request and response models. Other modules import ``service`` and ``models``.
"""
