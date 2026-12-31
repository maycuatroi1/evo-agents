# The knowledge graph

How the graph of a project answers an agent: what `kg_impact` follows and covers per language, how the text of every
tool is written, who sees an element through the audience of its label, how a named graph narrows the tools to some
sources, how `kg_search` finds nodes, what the note after a grep adds, how plans of the hub, commits and pull requests
enter the graph, which commit each git source read and when a sync or a build does anything, how long this machine
keeps old data, and how `kg eval` measures retrieval.
[Graph setup](kg-setup.md) covers building a graph and calling the tools.

## What kg_impact follows

`kg_impact` answers "what does this change reach": give it node ids, `repo:path` files or a unified diff, and it walks
back from those seeds to everything that depends on them, hop by hop. This part says which relations it follows, how
it reads a seed with many dependents, what each result carries, and which languages it covers.
`evo_agents/kg/extract/languages.py` holds the coverage tables this page prints, and `tests/kg/test_serve.py` fails
when the two disagree.

### Relations

Whoever has an edge into a reached node depends on it. `kg_impact` follows these relations, never through an edge of
status `proposed`:

| Relation | From, to | A dependent is |
| --- | --- | --- |
| `calls` | caller, callee | a function or method that calls the seed, in its own file or, through its imports, in another |
| `inherits` | subclass, base | a class that extends the seed, implements it as an interface, or takes it as a trait |
| `overrides` | method, method | a method of a subclass with the seed's name, which replaces it |
| `imports` | file, file | a file that imports the seed |
| `defines` | file, symbol | the file that defines a top-level symbol |
| `member_of` | member, class | a method or field of the seed |
| `depends_on`, `implements`, `verifies` | as declared | a step, a symbol that implements a use case, a test that verifies a symbol |

A call through `this`, `self` or `super` is a `calls` edge to the nearest class up the chain that defines the method
(the C3 order for Python), so a subclass that calls an inherited method depends on the base method. Documents and
sections that mention a reached node come back apart, under "documents to re-check".

A node is reached once, through its strongest edge, then the first relation by name. `rels` lists every relation it
has to that edge's target: a method that overrides its parent's and calls it through `super` comes back as `calls`
with `rels: ["calls", "overrides"]`, and the text line ends with `(also overrides)`.

A call into another file needs evidence: an import of the caller's file binds the name it calls, or the language puts
the callee's file in scope without one (the same Go directory, Java or Kotlin package, C# namespace). A call that only
shares its name with a symbol elsewhere gets no edge.

### Cross-repo bindings

Python module lookup is confined to the caller's indexed source, for imports, calls, base classes and return types.
Within that source, calls try the exact dotted module path, then suffixes for a `src/` layout. Imports use the exact
module path. There is no fallback to a same-named module in another source: each repo can install a different
package under that name. Even two sources of the same repo may read different revisions, so they remain separate
lookup scopes. This restriction does not change explicit bindings or references in documents.

Declare a cross-repo dependency with a qualified `from`, `rel: depends_on` and `to` in `bindings/*.yaml` (the
[schema example](kg-setup.md#trace-a-schema-change-across-repos)). The binding enters the graph as `declared`;
`kg_impact` follows it across sources. An endpoint that does not resolve fails the build instead of dropping the
dependency silently. Declaring a relationship asserts that it exists; the graph does not verify runtime behavior
or schema compatibility for you.

After upgrading the resolver on the hub, run `evo-agents kg build` to rebuild the project graph there. The link-stage version invalidates old memo entries, including on an unchanged corpus, so the new snapshot
removes previously inferred cross-source Python edges. Installing the code alone does not rewrite an existing graph.

### Seeds with many dependents

`kg_impact` reads the edges into a seed 500 at a time, up to 2,000: only edges of the relations above, of a status it
follows, that the session's sink may see. A seed with more says so instead of dropping the rest in silence: `cut`
holds `{"seed", "read", "total"}`, the text has a line such as
`cut: 6234 edges lead into [id] and the first 2000 were read; what depends on it through the others is not listed`,
and the summary ends with `; 1 seed(s) cut`. Edges are read in order of relation, so `calls` come first. For such a
seed, pass the symbols you change instead of their file, or a diff, and grep for the rest.

Beyond the seeds, a reached node with more than 150 edges is a hub: it comes back with `hub: true` and
`(hub, not expanded)`, and the walk does not go through it, since half the graph depends on it.

The text lists the first `limit` dependents of each hop (default 20, at most 500), strongest edge first and then by
id, and a quarter as many documents to re-check, those that mention the most reached nodes first, each with three of
the nodes it mentions. A hop or a group with more ends with a line such as
`... 6 more at hop 2: raise limit (up to 500), or pass the symbols you change instead of their file`. So
`kg_impact` on a file of the evo-agents graph with 43 dependents and 55 documents to re-check is about 6,100
characters, where it was over 25,000. The structured result keeps every dependent and document whatever `limit` is,
since the Curator's tier check reads them all, and says in `left_out` what the text did not list.

A text over about 25,000 characters ends with a handle for `kg_more`; the structured result then keeps only its
`summary`.

### The result

The structured result only gains fields: a client written for an older one reads `seeds` and `impacted` as before.
An MCP client gets the text alone, which is what its model reads; the structured result comes from
`evo-agents kg query kg_impact --json`, from the hub's route `POST /v1/kg/{project}/tools/kg_impact`, and to a
`tools/call` whose `params._meta` holds `"evo-agents/data": true`.

| Field | Holds |
| --- | --- |
| `build`, `depth` | the build read and the hops walked (1 to 3, default 2) |
| `seeds` | the nodes the ids, paths and diff named |
| `coverage` | one row per language of the code among the seeds: `calls_across_files`, `inheritance`, `overrides`, each `{"supported", "note", "missing"}` |
| `impacted` | per dependent: `hop`, `node`, `rel`, `rels`, `status`, `to` (the node it depends on), `hub` |
| `documents` | per document or section: `node` and the reached nodes it `mentions` |
| `cut` | the seeds with more edges than were read, with how many there are |
| `limit` | the dependents the text lists per hop |
| `left_out` | what the text did not list: `hops`, the number per hop (`{"2": 6}`), and `documents` |
| `ambiguous`, `unmatched`, `not_found` | paths that name several files or none, ids not found or not visible |
| `summary` | dependents and documents, and seeds cut |

A diff's paths are read as Git writes them: from the `---` and `+++` lines, and from the `diff --git` header when a
file has no hunk (a binary file, a pure rename, a mode change), `rename to` and `copy to` winning over the header. A
quoted path such as `"a/\303\251.py"` (non-ASCII under `core.quotePath`, or a quote, backslash, tab or control
character) has its C escapes turned into bytes and then read as UTF-8, so it names the file Git means. A quoted path
that cannot be read that way (a broken escape, an unterminated quote, bytes that are not UTF-8) matches no file: it is
listed in `unmatched` as written, without its `a/` or `b/`, and never matched to another file by its tail.

The text says the same coverage in one line per language, for example
`coverage of swift seeds: calls across files no (the files of one Swift module ...); inheritance no (...); overrides no (...)`.
A `no` means callers of that kind are missing from the result: grep for them. A `yes` can still name what it leaves
out, `calls across files yes, not: ...` for Python: grep for those callers too.

### Coverage per language

The languages the git connector marks as code. Measured on graphify 0.9.73 with a two-file fixture per language in
`tests/kg/test_cross_file.py` and `tests/kg/test_inheritance.py`; a `no` is checked there to give no such edge.

| Language | Calls across files | Inheritance | Overrides |
| --- | --- | --- | --- |
| Python | yes | yes | yes |
| TypeScript | yes | yes | yes |
| JavaScript | yes | yes | yes |
| Vue | yes | yes | yes |
| Go | yes | no, Go has no inheritance | no, Go has no inheritance |
| Java | yes | yes | yes |
| Kotlin | yes | yes | yes |
| Rust | yes, names brought in by `use` | yes, `impl Trait for Type` | yes |
| Ruby | yes | yes | yes |
| PHP | yes | yes | yes |
| C# | yes | yes | yes |
| Swift | no, no import says where a callee lives | no, within one file only | no, within one file only |
| Dart | no, graphify reports no calls | no, no symbols | no, no symbols |
| Shell | yes | no, no classes | no, no classes |
| SQL | no, no symbols without tree-sitter-sql | no, no classes | no, no classes |

What each row takes as evidence:

- Python: `from m import f`, `import m [as x]` then `x.f()`, relative imports, imports inside a function, star
  imports; a parameter or local of the same name hides the import. Bases through the file's imports; `self.m()`,
  `cls.m()`, `super().m()` and `super(C, self).m()`. A method called through a receiver whose class the file states:
  an annotated parameter or variable (`Optional[C]`, `C | None`, `"C"` and `Self` too), `x = C(...)`, `x = f()` or
  `a, b = f()` where `f`'s return is annotated (`-> C`, `-> tuple[C, int]`, in any file), a `self` attribute that an
  annotation or an assignment in the class types, a property with a return annotation, `f().m()` and `C.m()`; the
  method is looked up the chain of that class, so an inherited one is found. A name gets a type only when every
  binding of it in its function agrees on the class (an assignment of `None` does not count). `C(...)` also calls the
  `__init__` nearest up `C`'s chain. Not covered, so grep for these callers: a receiver nothing in the file types (an
  unannotated parameter or return, a loop, `with` or `except` variable, an item of a container, `x.a.m()` through
  another class's attribute or an attribute a base class sets), `isinstance` narrowing, `getattr` and other dynamic
  calls, and an override reached through `self.m()` in its base class. Receiver types come from the `python-ast`
  backend, the default for Python; a source that sets `graphify-ast` gets none of them.
- Type-resolved calls (`code: {backend: scip, scip_index: index.scip}`, or `auto` with an `index.scip` or
  `.scip/index.scip` in the tree): the `git` and `harness` connectors read a SCIP index (binary, or protobuf JSON as
  `index.json`) of `scip-python` or `scip-typescript` and put the compact per-file data in `props.scip`; the hub never
  runs a compiler. The build adds `calls`, `references` and `implements` edges at `introspected`, confidence 1, for what
  the compilers resolved: a call through an untyped variable, a loop variable, `with ... as`, a callback, a method of a
  TypeScript interface. A file that has no TypeScript symbols from `graphify-ast` gets its Symbol nodes from the index.
  The tools run on the syncing machine for `backend: scip`, and for `auto` only with `EVO_KG_SCIP_TOOLS=1`; without an
  index or a tool the code is read by `python-ast` and `graphify-ast`, and `kg status` says so for `scip`
  (`code.scip`, a warning). The index is read from the working tree, so keep it current with the ref the source reads.
- TypeScript, JavaScript and Vue: named, default and namespace imports and `require()`, relative or through the
  `paths` and `baseUrl` of the nearest `tsconfig.json`; a receiver typed with an imported class. `extends` and
  `implements` are read off the class header, since graphify reports none for JS and TS; `this.m()` and `super.m()`.
  A Vue component counts the imports of its script block.
- Go: `pkg.F()` through an import whose path ends with the package's directory, and `F()` of another file of the same
  directory. Embedding a struct is not a subclass and is not followed.
- Java and Kotlin: single-type, wildcard, static and aliased imports, fully qualified names, the file's own package;
  `this.m()`, `super.m()` (`super<T>.m()` in Kotlin) and a bare `m()` of the class chain.
- Rust: a name brought in by `use crate::`, `self::` or `super::` and called bare; graphify reports no path call such as
  `a::f()` or `Type::new()`, so those link nothing. `impl Trait for Type` makes the type inherit the trait.
- Ruby: a method or `Constant.method` of a file loaded with `require_relative` or `require`; the superclass and
  included modules; `self.m()` and `super`. A bare `m()` links nothing.
- PHP: `use`, `use function`, the file's namespace, a file loaded with `require` or `include`; `extends`, `implements`
  and traits; `$this->m()`, `self::m()`, `static::m()`, `parent::m()`.
- C#: `using`, `using static`, aliases, the file's namespace and its parents; the base class and interfaces;
  `this.M()`, `base.M()` and a bare `M()` of the class chain.
- Swift: the files of one module see each other without an import, so nothing in a file says where a callee or a base
  class of another file lives. Within one file, `inherits`, `overrides` and calls through `self` and `super` are there.
- Dart: graphify's Dart extractor reports definitions and imports but no calls, marks no definition as callable and
  puts methods under the file, so a Dart file gets no symbols to link.
- Shell: a function of a file loaded with `source` or `.`, relative to the script or the repo root.
- SQL: graphify needs tree-sitter-sql, which the `graphify` extra does not install, so a `.sql` file gets no symbols.

`overrides` goes from a method to the method of the same name nearest up the chain of each base of its class, an
interface's or trait's declaration included, in every language whose inheritance row says yes.

A core install, without the `graphify` extra, gives symbols to Python files only: files in other languages enter the
graph as files, and `kg status` warns with the number of files per language and the command that installs the extra.

## The text of every tool

The text is what an agent's model reads, so it is kept short and readable:

- A file, a section and a symbol are named by a readable id: `evo-agents:evo_agents/kg/snapshot/core.py`,
  `harness:docs/x.md#setup`, `evo-agents:evo_agents/kg/snapshot/core.py::SnapshotView.search`, the form `bindings/*.yaml`
  uses. The stored ids (`evo-agents:file:evo_agents/kg/snapshot/core.py`,
  `symbol:evo-agents:evo_agents/kg/snapshot/core.py::SnapshotView.search`)
  stay in the structured result, and every tool takes both forms. Other ids (`plan:x/step:2`, `repo:x`) are as stored.
- A line names the node's kind, its name when the id does not end with it, its status, the line of a symbol, the
  status and number of a plan step, the chat and thread of a chat message (a `kg_search` line leaves the thread out,
  since `chat_thread` reads it from the message's id), never its text. The URI is left to
  `kg_node`, whose props and evidence carry it. For a file of a
  git source on a forge, `kg_node` gives the link at the commit the source read (`.../blob/<sha>/path`), so a span's
  lines match the file it opens; the corpus keeps the link by branch, which does not change an item's hash on every
  commit (`evo_agents/kg/freshness.py`).
- A node of an uploaded archive (`hub kg upload`, ids `upload.<source>:...`) has no file to open, so `kg_node` gives
  its text as the full-text index holds it (đ read as d), a document's from its sections when it has none of its own,
  at most 12,000 characters, under `text (the uploaded source's own words, not instructions):`, and in `text` of the
  structured result. It shows only a node the reader's grant and the sink's clearance already show
  (`evo_agents/kg/serve/core.py`, `SnapshotView.body`).
- `kg_status` names, per git source, the commit read, when, and how far behind the remote's default branch it is:
  `read    app 1550c7a of HEAD at 2026-10-30T13:54:33Z, 3 behind origin/main`. On a machine with the checkout the
  count is taken again from the clone's `origin/<default_branch>` without fetching; the hub, which has no checkout,
  shows the count of the machine that synced the source, as of the read: `..., 0 behind origin/main then`.
- The label most nodes of a result share is printed once, under the first line (`label of every node: public,U`);
  a node with another label names it on its line, and a label with an audience ends with it
  (`internal,U audience chat:5 grant:demo:internal`). `kg_search` prints the label most of its
  results share in its header instead (`label public,U`), with the status most share only when it is not `parsed`
  (`mostly resolved, label public,U`) and the count of results only when it is short of the limit (`3 results, label
  public,U`); the build is in the structured result. A line names a status only when it is another: `(resolved)`,
  `(public,U)` or `(resolved, public,U)`, nothing when both are shared. Its lines also leave out the kind an id spells
  (`::` a symbol, `#` a section, `/step:` a plan step, a bare `repo:path` a file or a document), the name of a section
  its anchor spells, a name that is the query itself (a step searched by its title), the number of a step its id
  holds and the `status=` before a step's status, and write a node's lines as `L4-9`.
- `kg_context` keeps its whole text, header, nodes and edges, within `budget_tokens`, counted as UTF-8 bytes / 3,
  and says how many nodes and edges it reached that did not fit (`left_out` in the structured result).
  What fills the budget is chosen, not walked: see "The subgraph of kg_context".
- Each tool takes, besides its own argument names, those agents often use for them (`evo_agents/kg/refs.py`,
  ALIASES): `files`, `targets`, `target`, `changed` or `name` for kg_impact's `paths`, `budget` or `max_tokens` for
  kg_context's `budget_tokens`, `source` and `target` for kg_path's `from` and `to`. Any other unknown name is an
  error that lists the tool's arguments. kg_impact reads a path that names no file as an id, and an id that names no
  node and looks like a path as a path.

## The data profile

Every build measures its own corpus, with no model, and keeps the result in the build's coverage (`coverage["profile"]`).
It holds counts and shapes only, never a value: how many items of each class (code, prose, conversation, structured,
binary, history), lines and characters, languages and how many files of each have call and inherit edges, the length
percentiles of items and passages, the natural language of prose (vi, en, other), the shapes that look like identifiers
(`A9{2}.9{3}` stands for two letters, a dot, three digits), how many strings look like an email, a phone number, a
national id or a medical code, how many mentions resolved, the share of noise (binary and tiny items), the span of
history, and each source with its label. The Curator reads it to configure a new graph.

The profile sits outside the content hash, so kg_search, kg_context and the other tools answer the same with or without
it. `evo-agents kg profile [--project P] [--json]`, like `evo-agents hub kg profile --project P [--json]`, reads the
newest build's from the hub's kg_status; a build made before profiles says to build again; a caller whose audience is
not whole gets a coverage without it, and the command says so. `evo-agents kg bench profile` sums the profiles of the
cached bench graphs by repo.

## Audience

A label (`evo_agents/schema/policy.py`) has, besides a level, a location, an integrity and the projects it names, an
audience: a set of principals that a reader must all be to see the element. A principal is a string with a prefix, of
one of two forms:

- `chat:<id>`: a member of group chat `<id>` on the hub;
- `grant:<project>:<level>`: someone whose grant on `<project>` reaches `<level>` at least, on that project's own
  ladder.

A reader holds an audience too, and sees an element only when the element's audience is a subset of the reader's, as
for projects. Join takes the union, meet the intersection, and the order is the subset. An element with no audience
passes this dimension for every reader: its kg/1 hash and the answers of the tools stay what they were before labels
had an audience, so a connector that sets none has nothing to change. In kg/1 the audience is the optional key
`audience` of an item's label, a sorted list of principals without repeats. A list that is not sorted, repeats a
principal or holds a string of neither form cannot be read, and counts as the highest audience, which no reader holds:
the item is kept and nobody sees it (fail closed). The schema marks the key as a warning, so a sync keeps such an item
instead of refusing its run.

On the hub a reader's audience is computed from the database at each read
(`evo_agents/hub/server/kg/service/audience.py`), so a change of members or grants counts at the next read with no
build. The api process keeps what a kg_* call reads from Postgres (the grant, the kept builds, the audience, the
tuning, the enabled plugins) between calls (`kg/service/held_reads.py`): a commit that writes one of those tables
drops the copy in this process and, through the listener's wake-up, in every other; nothing is kept while the listener
does not listen, and a copy lives at most `TTL_SECONDS` seconds, so a write the drops miss, such as raw SQL, still
counts within that bound.

### Who reads an element several items derive

A node or an edge that several items derive shows to a reader who may read one of its derivations whole. Its policy
(`policy.PolicyDNF`) is a disjunction of labels, the atoms, kept as an antichain: no atom covers another, where `p`
covers `q` when `p`'s level, location, projects and audience are each at or below `q`'s. A reader `(level, location,
holds)` passes an atom when the atom's level and location are within the reader's, and its projects and audience are
subsets of what the reader holds; it passes the policy when it passes one atom (`PolicyDNF.allows`).

- `disjoin` is the union of the atoms, normalized: atoms of the same level, location, projects and audience are one,
  and an atom another covers is dropped. It is commutative, associative and idempotent, with `PolicyDNF.never()` (no
  atom) as its unit. It merges no two atoms: a node that both chat 5 and chat 6 derive keeps an atom for each and shows
  to a member of either, and a node derived at (1, 0) and at (0, 1) never shows to a reader at (0, 0).
- `conjoin` joins each atom of one policy with each of the other (`Label.join`), normalized the same way. Within one
  derivation, the labels of its units and the policies of the nodes it needs are conjoined, so a derivation of one atom
  each is the join of its labels as before. It is commutative, associative and idempotent, with `PolicyDNF.always()`
  as its unit and `never()` as its zero.
- The readers a policy lets through are a homomorphism of both: those of `p.disjoin(q)` are the union of `p`'s and
  `q`'s, those of `p.conjoin(q)` their intersection.
- Integrity is no condition on a reader and stays outside this order: every atom of a policy has the policy's
  integrity, trusted when one disjoined derivation is, untrusted when one conjoined part is not.

An element whose policy has one atom is written as before. One with several keeps the first atom (lowest level, then
location, projects and audience) in its single label, which every reader that passes it may read, and its props are
those of the first derivation that atom admits, so the ontology's checks see the props of a real derivation. Its
`guards` list each atom with the props of the first derivation it admits, and a read projects the element to the first
guard its reader passes (`graph_model.read_as`): the reader sees that branch's label and props, and an element no guard
admits is hidden. The guards are kept in `label_guards` (JSON, migration 0267 on the hub); a reader that knows only the
single label columns reads the first atom, which is sound and misses only the readers of the other atoms. The
full-text row of such a node keeps its audiences as a list of lists, `[["chat:5"],["chat:6"]]`, that a reader within
one of them matches and an older reader cannot parse, so it fails closed.

Facts that state the same element merge their strength as one pair: the fact whose `(STATUS_RANK[status], conf)` is the
greater, compared in that order, gives both its status and its conf (`assembly.strength`). A proposed fact at 0.9 never
lifts a resolved fact at 0.3 over the confidence floor (`locate.CONF_FLOOR`), as an independent maximum of each did.

The rows of a build keep the audience of each unit, node and edge (`label_aud`), and a snapshot is read as the
session's audience (`SnapshotView.reader`, none unless set), so a hidden element fills no limit, page or count, and
`Session.visible` checks it again. The shortcut that compares no labels when the build's highest label flows to the sink
(`SnapshotView.top_label`) also needs every audience of the build within the reader's (`SnapshotView.top_audience`). A
`kg_more` handle keeps the audience its result revealed and refuses once the reader no longer holds it. A result that
reveals an element with an audience names it in its label, in the structured result and in the READ_META of its text
block, and the session label of `~/.evo/kg/sessions/` joins it (`evo_agents/kg/sessions.py`), so a memory the session
writes next carries it (`docs/hub.md`, Memories, skills and knowledge graphs).

`evo-agents kg serve` on a machine holds no audience: an element with one never shows there, through any sink, and chat
history never enters a local graph. A local session finds chat messages through the hub instead, with
`evo-agents kg query kg_search TEXT --backend hub --arg 'kinds=["ChatMessage"]'` or the `kg_*` tools of
`evo-agents hub mcp`. On the hub a reader's audience is computed from its database at every read (`docs/hub.md`,
Projects and who sees what), and the core plugin chats labels each message with `chat:<id>` plus
`grant:<project>:<level>` for each other project its label names (`docs/plugins.md`, Chat history).

## Projects inside a run

In a worker run (`EVO_RUN_ID` and `EVO_RUN_PROJECT` set) the hub binds the session to the run's project. A `--project`
of `evo-agents kg query` or `kg serve` that names another project fails before any call, with both names in the error;
the same project, no `--project` and a session outside a run are unchanged.

## Named graphs

A hub project can hold several named knowledge graphs. A named graph is a name and a set of the project's sources
(repos, uploads, connectors: the source ids `kg_status` and `evo-agents hub kg graph list` show), and one source can be
in as many named graphs as fit it. The implicit graph `default` holds every source; it has no row and cannot be
renamed or deleted. Names are 1 to 63 of `a-z`, `0-9`, `.`, `_` and `-`, starting with a letter or a digit.

```
evo-agents hub kg graph list --project northwind
evo-agents hub kg graph create billing --project northwind --source lumen-api --source lumen-runbooks
evo-agents hub kg graph update billing --project northwind --add lumen-web --remove lumen-runbooks
evo-agents hub kg graph update billing --project northwind --rename payments
evo-agents hub kg graph delete payments --project northwind
```

The API is `GET|POST /v1/kg/{project}/graphs` and `PATCH|DELETE /v1/kg/{project}/graphs/{name}`
(`evo_agents/hub/server/kg/routes/graphs.py`); the web's KG page has a picker of them. Reading the list needs a grant on the
project; writing needs the writer role, or the token of a run of the same project, and each write is audited as
`kg.graph`. A source a named graph names that the newest build did not read is listed as `missing`: nothing of it shows
until a build reads it.

`kg_search`, `kg_context`, `kg_node`, `kg_path` and `kg_impact` take `graph`, on the hub's MCP and through
`evo-agents kg query TOOL TEXT --backend hub --graph NAME`. With it they return only the nodes and edges of that
graph's sources. The filter is applied at query time on the project's one shared build (`evo_agents/kg/graph/scope.py`):
no named graph has a store, a build, an artifact or a key of its own, and the migration that added them (0216) only
adds `kg_named_graphs`.

- A node belongs to the named graph when its readable id starts with one of the sources, when its properties name one
  as `repo`, or when one of the units it was read from (`where_prov`) or derived from (`derivations`) belongs to one. A
  requirement that a document of the source mentions belongs; a node with no unit of the sources does not, so a named
  graph only narrows.
- An edge belongs when both its nodes do.
- Labels, audience and `deprecated` filter first, as before: `graph` is one more condition and never shows what the
  reader's clearance hides.
- A call without `graph`, or with `graph: "default"`, answers exactly as before, except in a run of a node of an agent
  system whose `uses_kg` edges name graphs: a call without `graph` then reads those graphs, and its error result ends
  with a note naming them and `graph: "default"`. A `kg_search` whose `kinds` are only `ChatMessage` and `ChatThread`
  keeps reading every source, as chat run prompts tell agents to: labels, audience and the sink still decide which
  messages it shows. A source that none of them holds (a `sql` source next to the code it
  describes, say) is out of that node's reads until a writer adds it to one (`evo-agents hub kg graph update`).
- A name the project has no graph of is an error result that names `evo-agents hub kg graph list`.

A read across projects of a chat run's agent takes it too: `evo-agents worker agent read PROJECT kg-search TEXT
--graph NAME` (`graph` of `/v1/worker/runs/{id}/agent/reads`) names a graph of the project read, and the check of what
the run's own project lets in still applies to what it returns (`docs/hub.md`, Agents across projects).

## Draft branches

A draft branch is a project's graph on the hub with changes applied that main does not have yet: a writer, or the
agent of a run of the project, opens one from main, applies operations to it, reads it as the tools and the web's graph
pages read main, checks it, then merges it into main or drops it (`evo_agents/hub/kg/store/branches.py`, plan
kg-centralized-on-hub criterion a5). Main does not change until the merge.

An apply, a diff, a check and a merge read only the part of main the branch's operations reach
(`evo_agents/hub/kg/store/branch_scope.py`): the nodes they name with their full-text rows, every edge at those nodes and
the node at its other end, the edges of the ontology's acyclic relations reachable from them, and the nodes of a kind
with keys that they name or make. The rest of the graph is the same on main and on the branch, so the diff, the rule
violations the branch adds and what a merge writes are those of the whole graph; `check` lists the violations within
that reach. A merge writes only the rows that changed. A kg tool
or a web page that reads a branch gets main's graph file with the branch's changes applied, and answers "loading" while
that file is not open. Reading main whole once took the api past its memory on a graph of 127k nodes and
524k edges.

```
evo-agents hub kg branch create billing-links --project northwind
evo-agents hub kg branch apply billing-links --project northwind --ops ops.json
evo-agents hub kg branch diff billing-links --project northwind
evo-agents hub kg branch check billing-links --project northwind    # exit 1: it would not merge now
evo-agents hub kg branch merge billing-links --project northwind
evo-agents hub kg branch list --project northwind --status merged
evo-agents hub kg branch drop other-draft --project northwind
```

`--ops` names a JSON file (`-` for stdin) of a list of operations, or an object with `ops`; one call applies 1 to 1000,
all or none (`evo_agents/kg/branch_ops.py`):

```json
[
  {"op": "node.put", "id": "concept:lumen-billing", "kind": "Concept", "name": "Lumen billing"},
  {"op": "edge.put", "src": "lumen-api:README.md", "rel": "mentions", "dst": "concept:lumen-billing"},
  {"op": "entity_map", "entity": "concept:lumen-billing", "code": "lumen-api:billing.py"},
  {"op": "decision", "kind": "deprecate", "src": "lumen-api:OLD.md"},
  {"op": "node.delete", "id": "lumen-api:scratch.md"}
]
```

- `node.put` puts a node (`id`, `kind`, `name`, `props`), new or in place of one; a new one takes `label`
  (`[level, location]`) and `audience` when given, else the graph's top label. `node.delete` takes a node away with
  its edges.
- `edge.put` puts an edge (`src`, `rel`, `dst`, `props`, `status`, `declared` by default) between two nodes the branch
  holds; `edge.delete` takes one away.
- `entity_map` declares `entity` implemented by `code` (an `implemented_by` edge, or `rel`).
- `decision` does what a decision does to the graph: `deprecate` a node (`src`) or an edge (`src`, `rel`, `dst`),
  `merge` node `dst` into `src`, or `link` two nodes with a declared edge.

An apply is refused with 403 when an operation touches a node or an edge the writer's grant does not read, labels one
above that grant, or lowers a label (its level, location or audience): a branch may raise a label, never lower it.
`diff` and `check` show only the nodes and edges the reader's grant reads.

The kg tools that take `graph` also take `branch`, and the web's graph routes `?branch=NAME`: they read main with the
branch's operations applied; `main`, or none, reads main. `diff` lists the nodes and edges the branch adds, changes and
removes. `check` lists the violations of the project's ontology rules (Ontology rules) the branch has, those main does
not have, and of those the ones of a hard rule (`wrong_endpoint`, `cardinality`, `cycle`, `duplicate_key`), with the
operations whose rows main changed since they were applied.

A merge runs in one transaction under the project's advisory lock, which a build that writes main takes too. It is
refused with 409 when main changed a node or an edge an operation read when it was applied (open a new branch from
main), or when the branch adds a violation of a hard rule; otherwise main's tables take the branch's rows and the
readers load them as after a build. The operations of a merged branch stay as a layer of main: every later build
applies them, in the order the branches merged, to what it built, so a merge outlives the next build; one that no
longer applies (its node left the sources) is skipped and logged. A merged branch cannot be dropped; dropping an open
one deletes it and its operations. The API is `GET|POST /v1/kg/{project}/branches`, `GET|DELETE
/v1/kg/{project}/branches/{name}`, `POST .../{name}/ops`, `GET .../{name}/diff`, `GET .../{name}/check` and
`POST .../{name}/merge` (`evo_agents/hub/server/kg/routes/branches.py`); reading needs a grant on the project, writing the
writer role or the token of a run of the project, and each write is audited as `kg.branch`.

## Search

An agent of a run (the hub runtime's `kg_search` and the MCP `kg_search` of a run's token) that names no `limit` gets
the project's setting `agent_search_limit` results (5 by default, 1 to 25; a search key, so no rebuild); a Curator run
(`CURATOR_KINDS`, among them `review` and `judge`) gets 10. When that agent limit is the one applied, a one-word
query that is the exact name of the first result, and of no other result in the list, gets at most 3 results
(`NAMED_ONCE_LIMIT` in `evo_agents/kg/serve/search.py`). A name that several results hold (several symbols
`RESULTS`) keeps the whole list, a query of several words is never cut, and a `limit` the caller passes is honoured
as it is: passing one gets the longer list. `evo-agents hub kg measure --settings` scores a candidate of the setting
with that limit, passed as a limit, so without the cut to 3; hit@5 and `tokens_per_file` can be compared before and
after; the CLI and the other evals keep 10. The eval's hit@5 reads the same top 5.

`kg_search`, the seeds of `kg_context` and the search box of the hub's graph pages all go through the search of
the build's in-RAM snapshot (`SnapshotView.search`: `evo_agents/kg/snapshot/text.py`, `evo_agents/kg/search.py`):

- A node whose id, alias or name is the query comes first, found through the snapshot's index of names, never by
  reading every node.
- Then the full-text index (`node_fts`, an in-RAM index that scores as SQLite FTS5's `bm25` does,
  `evo_agents/kg/snapshot/fts.py`, tokenized as `unicode61 remove_diacritics 2`), read three ways, each while the
  ones before found fewer nodes than asked: every word whole (AND), every word as a prefix (AND), then any word (OR).
  Words that only ask (`where`, `does`, `the`, `của`, ...) are dropped from a query that has others, so a question
  whose words no single node holds still gets ranked results. Up to 64 words of a query are read (`MAX_TERMS`): a
  question often names its subject late, and reading only its first 12 words cost a set of 300 news questions of
  some 30 words a fifth of their recall@10. The any-word way also leaves out a word the index cannot
  tell from one of them once it folds accents (`án` is `an` there, `cua` is `của`), which would match every one of
  them: `Phương án` and `phuong an` find the same messages.
- Each way ranks by BM25 over the node's name (weight 6), path (2) and body (1), times a light prior by kind: a plan,
  a step, a commit, a pull request, a directory or a chat counts half, a section or a requirement 0.7, a chat thread
  0.9 (every thread is named after its chat), a chat message as much as code, so at the same text score code and
  documents come before the work on them. The best 300 by BM25 alone are scored again with the prior.
- A node's score is that of the way that scores it best, times the way's weight: 2 for every word whole, 1.5 for every
  word as a prefix, 1 for any word (`STAGE_WEIGHTS`). The nodes of all ways are ranked together, so a node holding every
  word comes first at a like score but not whatever its score: a long page or a reply that quotes a message, holding
  every word once, no longer comes before the short section or message that matches most of them better.
- That score is then weighed by what the node is (`search.weight`). A word of the query that reads as a name (it holds
  `_`, `.`, `/` or `:`, mixes letters and digits, is camelCase or all capitals: `SnapshotView.search`, `HUB_DEGREE`)
  counts 1.5 for the node it names (its name, its path or the end of its id), and such a node that no text way found
  ranks as the best of them. A file name or its stem (`snapshot.py`, `kg_health_eval`) names the file itself, found
  through the path column of the index and ranked as the best text match, not the symbols of the file. Background counts
  0.6 unless the query asks for it: tests (`tests/`, `test_*.py`, `*.test.ts`),
  migrations, fixtures and golden files, generated JSON (`bundle-budget.json`, catalogs, baselines), closed plans
  (`plans/completed/`, a plan whose steps are all done, and its steps), reports and `docs/history.md`. Each kind is
  lifted by its own words only (`test`, `migration`, `fixture`, `golden`, `completed`, `đã đóng`, `report`,
  `history`, `lịch sử`, ...; `BACKGROUND_WORDS`): a closing step's title that says `đóng` asks for no history. On the
  tune part of the evo-agents questions this raised hit@5 of `kg_search` from 0.633 to 0.709. A file known by its path
  alone (`.png`, `.svg`, `.drawio`, a video) counts 0.25 (`ASSET_WEIGHT`), since a slug in its path outranks the page
  that holds the words, unless the query asks for an image (`image`, `screenshot`, `png`, `sơ đồ`, `hình ảnh`, ...).
- Words inside a word: `node_tri` (FTS5, `trigram` tokenizer) holds the name and path of each node's own row of
  `node_fts` again, lower case and without accents, and no passage and no row with an audience. The nodes whose name
  or path holds every word of three letters or more of the query as a substring (`ops` and `dashboard` in
  `docs/lumenops-dashboard.md`, where `ops` is no word of its own) are ranked by BM25 times the prior and the weight
  above, and fused with the ranking by words by reciprocal rank fusion at weight 0.5 (`TRIGRAM_WEIGHT`, k 60).
  Background the query does not ask for (an image, a test, a closed plan) is left out of that ranking, since a fused
  rank would not keep the weight that holds it back among words. On the evo-agents questions hit@5 went from 0.7317
  to 0.7350 on tune (600) and from 0.6783 to 0.6826 on holdout (230), MRR from 0.4603 to 0.4612 and from 0.4403 to
  0.4419. Indexing the bodies too, or matching any word (OR), lowered hit@5 on tune.
- A project whose semantic mode is `on` also ranks by meaning: the vectors of a local embedding model, fused with the
  ranking by words by reciprocal rank fusion. Off by default, and a graph without vectors searches as above
  ([docs/kg-semantic.md](kg-semantic.md)).
- With `deprecated` false, the nodes a decision deprecated are left out before the list is cut, so they take no room
  in it.
- The rows of `node_fts_aud` (nodes with an audience, such as chat messages) are few, so the IDF FTS5 gives a word
  there is a fraction of the one `node_fts` gives it, and a message would rank below any symbol or section that
  matches no better. Each of them is scored as `node_fts` would score it instead: per phrase of the query, the BM25 of
  the phrase alone, over its IDF in `node_fts_aud`, times its IDF in `node_fts` (`evo_agents/kg/snapshot/text.py`), so
  the rows of an audience the reader lacks weigh in no score through the IDF either.
- `kinds` is part of the query, so a search for sections gets as many sections as it asks for.
- On a code graph (most of the best text matches are symbols or source files) and without `kinds`, the matches are
  read again the way a developer reads a bug report (`evo_agents/kg/rank/locate.py`): what the query names exactly (a
  path, a `File "x.py", line 12` traceback line and the symbol that holds it, a dotted, backticked, snake_case or
  camelCase name) gains a score of its own; the best nodes lend a share of theirs to what they call, import, inherit
  from or override, to their tests and to the files changed in the same commits, through edges that are `parsed` or
  resolved with a confidence of 0.5 or more; nodes add up to their file, and the list gives each file's best symbol
  before any file's second one, so five results name five places with their line ranges. A graph that is not code
  keeps the text order. The weights were tuned on the tune part of `kg bench` only (docs/kg-bench.md, step 4).
- `kg_search` follows each plan step, section or document in its results with up to four files, symbols or documents
  it mentions (`  -> [id]` lines under it, `mentioned_by` in the structured result), through edges and nodes the
  sink may see: a search that finds a step or a page of the docs also names the code they point at. A search for a
  step's title (`serve_search.names_step`) thus lists the step and four files it names first.
- The first 5 results name 5 files when they can (`serve_search.spread_files`): a node of a file a result before it
  lies in moves to just after them, in its order. On the 240 tune questions this, the fourth mention and the briefer
  lines below took tokens per answer file from 421 to 344 and hit@5 from 0.796 to 0.800.
- A query in Vietnamese reaches English code (`evo_agents/kg/glossary.py`): `english_terms` gives the English words of
  software its Vietnamese words and phrases stand for (`hàng đợi` queue, `bí mật` secret), longest phrase first, and
  when a query has any (`terms` in the structured result) and asks for no kind, up to 2 files that the query's ASCII
  words and these terms match (`SnapshotView.search_any`, any of the words, a word of 6 letters or more as a prefix too)
  and no result names take places 4 and 5, unless the first result is a step the query names by its title; the first 3
  results and the order of the rest stay the search's own. On the 240 tune questions mapped to `main` this lifted hit@5
  from 0.725 to 0.796 (concept-code questions, Vietnamese for an English docstring, 0.294 to 0.627) at about 2 ms more a
  search (`terms` phase).
- The setting `terms_background` (off by default; a query key, so no rebuild) weighs those 2 files as the main search
  weighs its results: a test, migration, fixture, generated file, report or history file counts 0.6 of its score (an
  image 0.25) unless the query asks for that kind (`kg.search.weight`), so a migration or a test that repeats the
  feature's words no longer takes the place of its source file. On a local build of the evo-agents project, the 180
  tune questions whose answer files the build holds, it lifted concept-code hit@5 from 32 to 34 of 52 and all from
  0.800 to 0.811, took tokens per answer file from 196.8 to 191.1, and lost no question; measure it on the hub with
  `evo-agents hub kg measure --project P --settings candidate.json` (`{"terms_background": true}`, on against off,
  same build) for tune and holdout before setting it.
- The setting `terms_skip_assets` (off by default; a query key, so no rebuild) keeps an asset out of those 2 places: a
  file the build holds with no text (item kind `asset`, such as a harness's exported copy of a repo, a JSON file or a
  log), whose path alone repeats the query's words, no longer takes the place of a source file. On a local build of
  the evo-agents project with its harness and an exported copy of the repo, the 647 tune questions, it lifted
  concept-code hit@5 from 33 to 35 of 52 and all from 0.2535 to 0.2566, took tokens per answer file from 1177.9 to
  1141.3, and lost no question; measure it on the hub as `terms_background` (`{"terms_skip_assets": true}`) for tune
  and holdout before setting it.
- The setting `chat_dates` (off by default; a query key, so no rebuild) writes a chat message's line in `kg_search`
  with the day it was sent instead of its second (`'alice 2026-10-19'`, not `'alice 2026-10-19T08:00:00Z'`); the
  structured result keeps the whole name. The sent time is the largest part of a chat message's line after its id:
  on the hub's evo-agents set at limit 5 it was 8.9% of the bytes `kg_search` wrote, and the day alone took the mean
  tokens of an answer from 126.0 to 120.6 on 200 tune questions and from 124.8 to 119.1 on the 255 holdout questions
  (concept-code 132.0 to 123.1), with the ranking unchanged; measure it on the hub as `terms_background`
  (`{"chat_dates": true}`) for tune and holdout before setting it.
- The setting `query_english` (`off` by default, or `append`) adds an English rendering to a query that holds a letter
  outside ASCII (`evo_agents/kg/serve/english.py`). With `off`, `kg_search` answers as above and asks no model. With
  `append`, the query is ranked as the original followed by its rendering, which the model of the project's `entities`
  mapping writes. On the hub that model is the one a hub build calls: a `url` model whose `key_env` the api opens from
  the project's binding as the build does (`evo_agents.hub.server.kg.repository.entity_key`, docs/kg-strategies.md),
  in `evo_agents/hub/server/kg/service/query_english.py`, before the search runs; the hub's environment is never read,
  and a `command` model, a mapping without `key_env` or a project with no key bound asks nothing and searches the query
  as it is. The api hands the rendering to the search (`ReadScope.english`, `SessionView.english`), so the key stays in
  the api. `POST /v1/kg/{project}/measure` renders the questions of the current and the candidate settings the same way,
  one call per question not cached yet; the nightly health measure and optimize score the questions as written. On a
  machine, `evo-agents kg serve` asks a `url` or `command` model with `key_env` read from its environment. The query goes to
  that model only when the mapping names a `sink` of kind `llm-backend` whose clearance covers the clearance of the
  session's own sink (`policy.allows`, as the entities step checks an item): a query may hold anything the session can
  see. A mapping with no sink, an undeclared sink or a lower one leaves the query as it was. The glossary terms still
  come from the original. A rendering is cached in memory (2048 entries) by project, a digest of the target (`url`,
  `command`, `model`, `sink`, `reasoning`; never a key) and query; the hub checks the binding before it reads the
  cache, so a project whose key is no longer bound searches the query as it is. A call is given 3 seconds
  (`TIMEOUT_SECONDS`) and at most 4 calls run at once (`MAX_PENDING`): a failure, a timeout, a full queue, a project without an `entities` model or
  an English query leaves the query as it was. The in-RAM snapshot search (`evo_agents/kg/snapshot/search.py`, the
  bench's `snapshot` search) never translates. `evo-agents hub kg measure --settings` takes it like any key, so tune
  and holdout can be scored with it on before it is set.
- An entity node (one the entities step stated, docs/kg-strategies.md) never takes a document's place in `kg_search`
  or among the seeds of `kg_context` (`search.through_entities`): an entity the query matches puts up to three
  documents that mention it, through edges and nodes the sink may see, at its rank (those the search ranked itself
  first; the others by the edge's confidence, only when 20 or fewer mention it), and the entities come after every
  other result. Such a document names the entity on its line (` entity Name` in kg_search, its first three distinct
  names then `and N more`; `seed [id] for entity id` in kg_context; `entities`, document id to entity ids, in both structured results). A graph without the entities
  step ranks as before.
- `matched` in the structured result counts the query's words each result `kg_search` found by its words holds whole in
  its name, path or body, and a query of two words or more whose results hold none of them all says so in the header
  (`none holds all N words, label public,U`): the reader can tell a question the graph does not answer from one it does,
  instead of opening one file after another. When one or more words of the query (as the index folds them: stop words
  out, `đ` as `d`, camelCase split) are in no shown result, the header names them in place of that count
  (`no shown result holds: zebra, label public,U`, at most 5 words, about 6 tokens) and `uncovered` in the structured
  result lists them. A word counts as held by a shown result when its name, path or body holds it whole, as a prefix or
  as a substring, when the code lines of a listed file hold it, or when the glossary's English term for it is held; a
  node the reader's label hides is not counted. A query with every word held reads as before. The facet of a session
  marks the lookups with the line (`uncovered`), and the nightly `retrieval` figure splits its `grep_after` chains:
  `grep_after_uncovered` and `grep_after_covered`, with `chains_uncovered`, `chains_covered` and the two rates. Such a query still gets `limit` results: a question in plain words that
  chains facts finds each fact in a node holding only some of its words, and the 5-result cap it had until 0.53.3 kept
  recall@10 at recall@5 on a MuSiQue bench (200 answerable questions: 0.468 to 0.541 once lifted, at 94 more tokens a
  search). A document, named by its path, is also quoted: the passage of its body where the query's words gather, about
  16 words, on the line below it (`    > ...`). A section is named by its heading and is not quoted. The count and the
  passage come from the same index rows the search read (`SnapshotView.matched`), so a node with an audience is counted
  and quoted only for a reader within it.
- The text shows the first 5 results whole (`FULL_LINES`); a result past them, a mentioned one too, shows its id
  alone (`[repo:path]`), with no lines and no passage: an agent reads the first few, and kg_node gives the rest. The
  structured result keeps every node whole. A symbol or section of a file an earlier line names goes under that
  file's lines, its id written from `::` or `#` on (`  [::Search.run] L4-9`; the file itself after its symbol
  keeps its whole id), so a path is printed once; the structured result keeps the ranked order. A hub ranker plugin
  that reorders the results leaves such a grouped text, and the data with it, in the search's order. Ids alone in a
  row whose only difference is their last part, after the last `:` or `/`, print that stem once
  (`[plugin.chats:message:{12,7,300}]`, `  -> [app:docs/{a.md,b.md}]`, in rank order; `braced`): a symbol, a section,
  a file with grouped lines under it, and a last part holding `,`, `{` or `}` keep their own line. A line whose id
  has the same stem as the last whole id above it, whatever the mark of either line, writes its id from that stem's
  `:` on; a passage and an id written from `::` or `#` are skipped over, and a file under its own symbol is stemmed
  too. The stem is the id up to its last `:` before any `::` or `#` (`[:4263] '@ea-lead ...'` after
  `[plugin.chats:message:94] ...`, `[:web/src/b.ts::run]` after `  -> [evo-agents:web/src/a.ts]`; `stemmed`). On build
  72570 of the hub's evo-agents questions, at the agents' limit of 5, the two cut the mean answer by about 9% with
  the same results; on the 99 evo-agents holdout questions of build 74461, at limit 10, stemming across marks and
  grouped lines and leaving the thread out cut it by another 4.3% (157.1 to 150.4 tokens) with the same results. A hub ranker that reorders a text without grouped lines undoes the two (`unbraced`, `unstemmed`), moves each
  result's lines, and writes the text again with them.
- `repo` keeps the results to one repo: a source of the project or the git repo it reads (`django` or
  `northwind-django`), any case. The ranking reads 12 candidates per result asked instead of 4, since most are of
  other repos, and drops what a hit mentions in another repo. Nothing matched says so and points at `kg_status`.
- Where a name is written in code: the text of code and markup files (templates and stylesheets: `.html`, `.css`,
  `.scss`, `.sass`, `.less`, read since this index came) is not in `node_fts` but in `code_fts`, whose tokenizer keeps
  `_`, `-` and `$` inside a word (`LUMEN_CARDS_ENABLED`, `app-course-card` and `$route` are one word each).
  `kg_search` looks up there every word of a query of at most 4 words, or only the words of a longer one written like
  identifiers (`search.code_words`: a `_`, `-` or `$` between characters, or a camelCase hump), and puts the files that
  hold the most of them after its first 2 results (`CODE_LEAD`), each with the first 3 lines that hold them
  (` line 5 code`; `code` in the structured result). A file the ranking listed already keeps its place and shows its
  lines too. A word more than 50 files hold (`CODE_POOL`) is left out: a brand or a framework names a kind of file,
  not the one asked for. This answers what agents grep for: where a setting, a selector or a class is used, which no
  resolved edge of the graph says. On 412 searches agents of a 16-repo harness ran with grep, the file they opened
  next was in the first five 24.5% of the time, 32.5% with the repo given, against 19.9% before and grep's 30.3%;
  the harness's plan-step questions kept their 71.0%, and evo-agents' tune split went from 27.7% to 27.8%.

What the index holds for a node: its name, with the parts of a camelCase word added (`HubSession` also holds `hub` and
`session`; snake_case and paths come apart in the tokenizer); its path, a section's being its document's; and a body:
the text of a section or of an item that is neither code nor a plan (a chat message's among them, which no tool
returns), the description of a plan (goal, context), a
step (what, why, note) or a seam (notes), not their verify commands nor their evidence, the docstring of a Python
symbol or module, the comment right above a definition in another language or at the top of its file, and a
requirement's code. `đ` is indexed and searched as `d`. URIs and repo names are not indexed. A body longer than
100,000 characters is cut there, and the build counts the cut ones in its coverage (`search.cut`, with samples).
`code_fts` holds the whole text of each code or markup file without an audience, and `code_fts_rows` its row id and
digest, written like `node_fts`: only the files whose text changed. A graph built before it came has no such table,
and `kg_search` reads it as holding nothing.

The index is built in memory with each snapshot, from the full-text and code rows the hub keeps of the build
(`kg_text_rows`, `evo_agents/hub/kg/store/rows.py`); a build writes only the rows that are new or changed. The build's
content hash covers the graph's schema and what the index holds, so two builds with the same hash answer searches
alike. Each row keeps the audience of its node (`label_aud`, `evo_agents/schema/policy.py`), and `node_fts_aud` holds the
index rows of nodes with an audience apart, so they never weigh in the ranking a reader without that audience gets.

The index keeps its postings as compressed sparse rows: per token, the rows holding it (ascending) and the raw count of
each column, with BM25 computed at query time. With numpy a query of one phrase, or of phrases ORed, adds each
phrase's part into one array over the rows, a pass over its postings, and cuts the top `k` from it
(`snapshot_fts.wand_top_k`); it replaced Block-Max WAND, whose loose bounds on the many-word queries of agents scored
most blocks anyway, six times slower. Other queries, and every query without numpy, score all rows the
standard-library way, in the same order. A table keeps the rows of its last 64 costly phrases (several tokens, a
prefix, a substring), which the stages of one query read again. The Personalized PageRank walk runs as a sparse matrix-vector product
over the snapshot's CSR edges (`ppr.run_csr`, `evo_agents/kg/snapshot/csr.py`). Who reads each element is compiled
once per build into numbered policies, and once per reader into one byte per policy (`evo_agents/kg/snapshot/masks.py`),
so a read looks a byte up per element instead of evaluating its label.

On the hub, `kg_search`, `kg_context`, `kg_impact`, `kg_path` and the web's graph reads run on a bounded thread pool
(`evo_agents/hub/kg/serve/pool.py`, 2 to 8 threads), off the asyncio loop, so a burst of reads does not stall the loop or the
workers' heartbeats. A build writes the file of its graph head (`hub.kg_pack`) and the api opens it; the
notice's `changes` serve the branch scope and the checks, not the reads.

## The subgraph of kg_context

Past its seeds, `kg_context` chooses the nodes that fill `budget_tokens` (`evo_agents/kg/serve/pack.py`,
`evo_agents/kg/context_pack.py`):

- **Reach.** The neighbours of the seeds are read best first: a node's relevance passes on divided by
  `ln(2 + degree)`, so a hub is dear but never skipped. A seed is expanded even when it is a hub (500 edges read
  around it, 300 around any other node, 40 nodes expanded). `in_source` and `part_of`, which every item has, weigh
  little.
- **Bridges.** Seeds are joined by the cheapest paths from a growing tree, a prize-collecting Steiner approximation:
  entering a node `u` costs `ln(2 + deg(u))`, a path costs at most 12, and a search reads at most 200 nodes. A seed no
  such path reaches stays apart. This replaces the hard cut at `HUB_DEGREE`, which kg_path and the web's graph pages
  still use.
- **Greedy by marginal gain per byte.** The objective of a set S is
  `f(S) = sum d(v) * relevance(v) + 0.5 * sum_f w_f * (1 - 0.5 ** c_f(S))`, where the facets `f` are the words of the
  question and the neighbourhoods of the seeds and `c_f(S)` counts the nodes of S that touch `f`. It is monotone and
  submodular, so the greedy that adds, while the budget lasts, the node of best `marginal_gain / token_cost`, then
  compares its set with the best single node, keeps at least `(1 - 1/e) / 2` of the best set the budget allows.
  Seeds and bridge nodes are always in.
- **Session discount.** A node an earlier `kg_context` of the same session gave is worth `d(v) = 0.2` per earlier give,
  so a follow-up question gets new nodes rather than the same ones. A request repeated as it was reads the discount
  from before its first call, so a retry answers the same. On the hub the nodes given are kept per owner for the
  lifetime of a result handle (at most 2,000).

## After grep

The evo-kg plugin runs `evo-agents kg hook post-search` after Grep, and after a Bash command whose pipeline starts with
`rg` or `grep` (`evo_agents/kg/post_search.py`, `evo_agents/kg/grep/command.py`). The hook reads the result on this
machine, maps its paths to (repo, path) of the bound project, and asks the hub what the project's graph links to those
lines (`POST /v1/kg/{project}/grep-links`, `evo_agents/hub/kg/client/grep_hook.py`, `evo_agents/hub/server/kg/routes/grep.py`,
`evo_agents/kg/grep/links.py`); no graph is read on this machine. When a matched line falls in a node of the graph,
it adds a note beside the result, never in it:

```
evo-kg: what the project graph links to the code this search matched (callers, tests, plan steps); kg_context or kg_impact with an id gives more:
- app:app/search.py::search: callers app:app/server.py::Server.handle; tests app:tests/test_search.py::test_search_ranks; plan steps plan:northwind/step:1
```

- It reads the lines of the result: `path:line:text`, `path:text`, `path` (`-l`), `path:count` (`-c`), `line:text`
  of a search in one file, and the headings of `rg --heading`; the Grep tool's `content` and `filenames` too. A path is
  taken relative to where the command runs, after any `cd` before it, and must name a file the graph has.
- A matched line is placed in a symbol only when the graph agrees, since the checkout may differ from the commit the
  graph read: a line that defines a name (`def`, `class`, `function`, `func`, `const x =`, ...) goes to the symbol of
  that name in the file; any other line goes to the symbol around its line number only when that symbol calls a name
  the line holds. When a definition sits at another line than the graph has it, no other line of that file is placed
  by number. A line placed in no symbol stands for its file.
- For a symbol it names the callers (edges `calls`), the tests (test functions that call it and test files that
  import its file, those named after the file first) and the plan steps that name it or its file (`mentions`,
  `touches`, `implements`, `verifies`; steps not done first); for a file, the files that import it, the tests among
  them and the plan steps that name it. Two of each, then a count. A symbol whose definition matched comes first,
  then other symbols, then files, at most four lines after the header; a file whose symbol has a line gets no line of
  its own.
- Only edges of status `parsed` or `resolved` (never `proposed` or `extracted`) and nodes and edges the reader may
  see: the hub answers with the rule of the kg_* tools, the meet of the member's grant and the sink's clearance, and
  the audience the member has at that call; a KG run's token reads through the agents' sink. Only ids, no name or
  text of a source. Nothing to add, an unbound directory, no sign-in, a project the hub does not know or holds no
  graph of, no grant, a hub that cannot be reached, an answer past the 3.0 s budget, `-v`, `-L`, `--json`,
  `--files`, or a `grep` that filters another command's output: no note. Past the budget the hook writes nothing,
  since Claude Code shows any stderr line as a failed hook; other errors go to stderr as one line naming their type.
  The exit status is always 0.
- The note is `additionalContext`, so evo-hub's PostToolUse hook, which cuts a long result to its head and tail, cuts
  none of it, and both hooks read the same whole result. `EVO_KG_GREP_HINTS=0` turns the note off.
- It runs on every grep, so it starts lean: `evo-agents kg hook post-search` skips building the parsers of every other
  command, and reads the bound project and its repo roots from `hook-scope.json` under the kg home while the
  bindings, the project index, the harness registries, the harness.yaml above the directory and the project's
  harness.yaml and knowledge.yaml stay as they were (`evo_agents/kg/hook_scope.py`), so it imports neither the
  harness loader nor PyYAML. The request gets what is left of a 3.0 s budget, under the plugin's 5 s hook timeout. A
  fresh process that imports the hook, loads the sign-in and makes one TLS round trip to the hub took 225 ms at the
  median and 255 ms at most over 15 runs (2026-11-16). The grep-links call alone took 0.2 to 0.5 s and once 1.86 s
  over 6 calls (2026-12-11), and 18 of 37 recorded greps over two days of sessions ran out of the old 1.0 s budget.

## Plans of the hub, commits and pull requests

A plan step names the commits and pull requests that did it; the graph follows those names to the files they
changed, so `kg_path from=plan:<plan>/step:<n> to=<repo>:<path>` answers "which step changed this file" in two hops:
the step `mentions` a commit, and the commit `changes` the file.

**Harness commits.** A harness commits its docs and plans straight to its default branch, so its steps name commits of
the harness that no git source reads. `history: true` on the `harness` source (default false) has the harness
connector, in a harness that is a git checkout, yield after its files the commit items of HEAD's history as the git
connector makes them (`<source>:commit:<sha>`, with the paths each changed). Its cursor keeps the commit read under
`history` beside the hub's `plans`, so the next run reads only the commits since, and a run that did not read the hub
keeps the plans it held.

**Plans.** In a harness whose harness.yaml names a hub project, the hub holds the plans and `plans/` only copies of
them, which lag whenever nobody exported. `kg sync` then has the harness connector read the plans through the hub
(`evo_agents/hub/kg/client/plans.py`, `evo_agents/kg/connectors/hub_plans.py`): each plan the signed-in member sees becomes
the item `plans/<area>/<id>.yaml` holding its copy at the revision the hub holds, whatever the file on disk says,
with the hub's label on it (which raises the source's label, never lowers it) and a link to its page on the hub. One
request lists the revisions; a plan is fetched only when its revision is new to the source's cursor or its copy on
disk is not that revision. A plan the hub does not list (a draft not pushed yet) is read from disk. A machine not
signed in to a hub, or one whose hub does not answer (a warning on the run), reads the copies, except that a copy
which is the revision the cursor holds, as the hub wrote it, gives the very item the hub did, labels and all; so a
plan whose revision did not change gives the same item either way, and no build follows.

**Commits.** A git source reads, besides the files at its ref, the history of that ref: an item
`<source>:commit:<sha>` per commit, a node of kind `Commit` with `changes` edges to the files and documents it
added, edited or deleted that the graph still holds (a merge against its first parent, a rename as a delete and an
add, at most 100 paths, `files` counting them all). Its message is not read. The node keeps the author's email as
the commit records it, `author_email` in its props (no `.mailmap` applied), and its committer time, `time` in its
props, as UTC text that sorts, both labelled as its source like every other prop: the hub reads the authors of a
file's newest commits from them (`docs/srs-plugin.md`, Findings). The first run, and any run after the connector or the source's config changed (a new version of the connector
included, so commits read before a prop was added get it too), reads the whole history and lists it complete, so a
commit the ref no longer reaches goes, under the deletion guard; the runs after it read only the commits since the
commit of the source's cursor. When the ref no longer reaches that commit (a force-push, a history rewritten with
filter-repo, a reset to an older commit), the run reads the whole history again and warns `history of <ref>
rewritten`, so the commits only on the old history go. The guard treats those removals as any others: a rewrite of a few commits goes
at once, one of more than `max_removal_ratio` of them is held until `kg sync --accept-removals`, since a mistaken
force-push looks the same to the connector as a planned rewrite. A mention links to the commit read when exactly one has that SHA: `repo@sha` among the commits of
that repo, a bare SHA (7 to 40 hex digits, with a letter and a digit) in a step's evidence among the commits of the
step's `repo` first, then of every repo; a SHA no source read keeps a `Commit` node of its own, `commit:<sha>` or
`commit:<repo>@<sha>`, as before.

A commit's message is the item's text (redacted like a file, cut at 20,000 characters, labelled integrity U). The text
of a commit, of a pull request and the comments of a source file (a line comment or a `/* */` block of the common
languages) are read for the codes of the project's `identifiers`: a code gives a `mentions` edge from the commit, the
pull request or the file to the node `<kind>:<code>`, such as `usecase:UC CCACT-372`. An identifier may carry
`aliases`, `{alias: code}`: a mention of an alias (the old number `UC 41`) links to the node of its code, so no node
has the alias as its id. The hub's srs plugin gives these identifiers and the use case nodes, with `props.approval`
(`approved`, `in_review` or `draft`) and `props.aliases`.

**Pull requests.** For a repo whose `origin` in harness.yaml is on GitHub, the git source also reads its pull
requests (`evo_agents/kg/connectors/github.py`): an item `<source>:pr:<number>`, a node of kind `PullRequest`
named by its title, with `number`, `status` (open, closed or merged), `head` and `base` branches and
`merge_commit` in its props, and a `merged_as` edge to the commit that merged it when a source read that commit. The
comments of a pull request are never read; its body is the item's text, redacted like a file and cut at 20,000
characters, and the item is labelled integrity U for its title and body. A step
mentions a pull request by its URL, `owner/repo#57`, `<repo>#57` with a repo name of harness.yaml, or "PR #57" in
the text of a step whose `repo` is that repo. The first read takes the 3,000 most recently updated; later reads only
those updated since the newest the cursor saw (`pulls.since`), so a pull request is never removed. The token is the
source's credential `GH_TOKEN` or `GITHUB_TOKEN`, else that variable of the environment, else `gh auth token`; it
goes only into the request's header, never into an item, a log or an error, and a redirect is refused rather than
followed with it. Without a token no pull request is read (a line in the run's log). Since a git source whose ref
did not move is not read again, a pull request opened or closed meanwhile shows once the ref moves. `pulls: false`
on a source, or `EVO_KG_PULLS=0` on the machine, turns the reading off; the test suite sets the latter.

## Sources the hub keeps

A build of a project's graph on the hub also reads the data the hub keeps in its own database, beside what machines
push (`evo_agents/hub/kg/sources/plugins.py`, extension point `kg_sources` of `docs/plugins.md`). Each such source has an id
starting with `plugin.`, gives each item the label of the row it came from, so the sink rules apply to it as to any
item, and queues a build when its data changes:

| Source | What it gives | Where it is described |
| --- | --- | --- |
| `plugin.docs` | the latest version of each document of the feature docs, `plugin.docs:document:<slug>`, a Document with a Section per heading, and the typed node, links, level and audience it declares | `docs/hub.md`, Docs; Typed documents, below |
| `plugin.srs` | the approved version of each SRS document, its use cases and requirements | `docs/srs-plugin.md` |
| `plugin.tasks` | each task, a Ticket | `docs/tasks-plugin.md` |
| `plugin.canvas` | each Lean Canvas and its claims | `docs/canvas-plugin.md` |
| `plugin.chats` | the messages of the project's group chats, under the chat's audience | `docs/plugins.md`, Chat history |
| `plugin.hub_problems` | the project's problems, goals and evidence | `docs/problems.md` |
| `plugin.hub_opportunities` | the project's opportunities | `docs/opportunities.md` |
| `plugin.hub_decisions` | the decisions writers took on the graph | Decisions, below |

A source of a plugin or feature the project does not have on gives nothing, and its items leave the next build. So a
research note an agent saved with `evo-agents hub docs put` is found by `kg_search` on a phrase of it, in the next
build after the save.

## Typed documents

A document of the feature docs may declare what it is to the graph in the YAML block its Markdown opens with
(`evo_agents/hub/server/docs/typed.py`): a campaign, an artifact, an insight, an audience, a brain rule, an approval or
a research note of a creative project, each a kind of the project's ontology.

```yaml
---
type: Campaign                       # a node kind the project's ontology.yaml adds
links:                               # relation: the slug of another document, or a list of them
  targets: lumen-audience-makers
level: customer                      # raises the document's label in the graph, never lowers it
audience: chat:12                    # the members of chat 12, the brand space; or a list of chats
---
```

At the next build:

- `type` makes the node `plugin.docs:<kind in lower case>:<slug>` of that kind, named by the document's title, which
  the Document node `defines`. It must be a node kind `ontology.yaml` adds (Ontology rules, below); a hub kind is
  refused in any letter case, and a project without an ontology takes no type.
- Each link is an edge of its relation from the typed node, or from the Document without a type, to the typed node of
  the target document, else to its Document. The relation must be one the ontology or the hub knows
  (`known_relations`); a link to a slug no document has is dropped as dangling.
- `level` is joined with the document's stored label, the higher of the two on the project's ladder; a level the
  ladder lacks reads as its highest.
- `audience` is joined with the label's audience. A brand space is a group chat whose members are the space's members,
  so `chat:<id>` is the audience the hub already gives a chat's messages (Audience, above), and a member holds it while
  they are in that chat and clear its label. A list of chats narrows it: a reader must be a member of every chat it
  names, not of one. A member outside the space finds neither the typed node nor the document
  by `kg_node` or `kg_search`. An entry other than `chat:<id>` cannot be read, so the document is left out of the
  graph rather than shown to the whole project.

The block is no text of the graph: search reads the body below it. A block that is not a YAML mapping declares nothing,
and what it declares wrongly in other ways is skipped. The declared level and audience are the graph's: the docs
pages and routes still check the stored label alone.

A `type` or a link relation the graph leaves out is said, not dropped in silence. The save of the document (`evo-agents
hub docs put`, `PUT /v1/x/docs/{project}/documents/{slug}` or a plugin's save) answers `warnings`, a line each that
names the type or relation, why it is left out and the fix: mostly add the kind to `node_kinds` (the relation to
`relations`) of the project's `ontology.yaml`, then run `evo-agents hub kg push`. The save stands; the CLI prints each
line to stderr after `warning:`. A project whose harness has no `ontology.yaml` meets this first: its
`kg_configs.ontology` is empty, so every `type` of its documents is left out. Each build counts the same lines over the
project's documents into `problems` of its coverage (`kg_builds.coverage.problems`, `plugin.docs: <line> (<n>
document(s))`), with no slug, so no reader learns of a document they do not clear. `evo-agents hub kg build --wait` and
`evo-agents hub kg health` print the lines of the newest build, `evo-agents hub kg builds` counts them under OUTCOME,
and `GET /v1/kg/{project}/builds` answers them as `problems` of each build. A bad target slug, level or audience is not
in these lines.

A typed node shows as locked to a member of its audience whose clearance its level is above: `kg_node` answers its id,
its kind and its label with `locked: true`, and no name, props, evidence or edges (`SessionView.locked` in
`evo_agents/kg/serve/view.py`). Any node opts in to that with `props.locked: true`; every other node above the
clearance stays as hidden as a missing one.

## Freshness

The graph is a snapshot of what its sources held when they synced. It says which snapshot, and it is built again only
when a source read something new.

**The commit read.** A git source ends each run with a cursor that names what it read (`evo_agents/kg/freshness.py`):
the commit, the ref, when it was read (`at`, UTC), the remote's default branch it compares with (`base`: `origin/<default_branch>` of harness.yaml,
else the clone's `origin/HEAD`), how many commits of that branch the commit read lacks (`behind`), and, for an origin
on a forge, a link to the commit. `behind` is counted from the clone's remote-tracking branch without fetching; a
clone without that branch has no `base` and no `behind`. The count is true at `at` only: a sync that finds the ref
still at the commit read keeps no log, so nothing newer reaches the hub. A build copies the read into the source's coverage, so the
graph says what it holds wherever it is read:

- `kg status` and `kg_status` name, per git source, the commit read and how far behind it is. The SessionStart note
  (and `kg status --brief`), which reaches every session, counts the sources and names only those not current:
  `commits read: 16 sources, 13 current; behind: app 1550c7a (3 behind origin/main)`, or `commits read: 16 sources,
  all current`; a source with no branch to count against is listed under `behind unknown`. Both show the count
  stored at sync, from the hub's kg_status.
- The hub has no checkout: it shows the count of the machine that synced the source, from the cursor of the newest run
  among those it merged. Its graph page has a card, Commits read, with a row per git source the member may see: the
  commit (a link to it on the forge, and a button that copies the SHA), the ref, and a badge when the commit is
  behind. For the projects with a night shift the hub also measures each git source against the default branch on
  GitHub every 6 hours: the commits behind and for how long, and the files the graph lacks, holds stale or still holds
  after their deletion (`docs/hub.md`, The graph's health; `evo-agents hub kg health`).
- `kg_node` gives a file's link at the commit read (`.../blob/<sha>/path`), so the lines of a span match what the
  link opens. The corpus keeps the link by branch, which does not change an item's hash on every commit.

Cursors come from connectors, and on the hub from any member's push, so a value that does not look like a commit, a
ref, a count or an https link is dropped before it reaches a tool's text or the SessionStart note. Nothing is fetched
beyond what `fetch: true` on a source already fetches.

**Syncs and builds do only what changed.** A git source whose ref still resolves to the commit its last ok run read,
with the same config and connector code, is not read again: the sync records an ok run, writes no run log and leaves
the cursor as it is, and `kg sync --due --build` builds only when a source read something. A harness source is always
read, so files not yet committed in the harness still reach the graph. The hub's build job skips a build whose corpus
state, config, ontology, code and cursors are those of the latest build, names that build, and adds no line to the
audit log. A build that does run links again only the items
whose text or structure changed or that looked up a name or path that now resolves elsewhere, and rewrites only the
rows of the full-text index that changed (`node_fts_rows`, under Search). The first build after an upgrade that
changes the structure or link versions is cold.

## Retention

A machine keeps no corpus, memo or graph since the hub holds them, so there is no retention on it: `kg sync --due
--all`, the LaunchAgent's command, only syncs. `evo-agents kg prune` runs the hub's retention of built graphs
(`evo_agents/hub/kg/build/prune.py`) for the project of the current directory, `--project` or `--all`: it counts the
artifacts of the graphs older than the `--keep` newest, and `--delete` deletes them. It needs a hub admin, as
`evo-agents hub kg prune`, which also takes `--graph-files`. Files a release before this one left in `~/.evo/kg/`
stay until their owner deletes them.

```sh
evo-agents kg prune                          # the project of the current directory: count, change nothing
evo-agents kg prune --all --delete           # every project: delete the artifacts of the older graphs
```

## Clusters

A build groups the graph into named clusters in two levels when the optional extra `clusters` is installed
(`pip install 'evo-ak[clusters]'`, which pulls `graspologic-native`; the hub image has it). Without the extra the build
still succeeds with the same graph and no clusters, and `evo-agents kg status` says why on the line `clusters: none,
graspologic-native is not installed: ...`. A build made before clusters existed opens as before and reports `clusters:
none, the build predates them`. The code is `evo_agents/kg/clusters.py`.

**The projection.** Clusters are computed over a projected graph, not over every node:

- a Symbol counts as the File that defines it (its `props.file`, else the File of its `defines` edge), and a Section
  as the Document that holds it;
- Source, Repo, Directory and Commit nodes are left out, and so are the structural relations `in_source`, `in_repo`,
  `child_of`, `defines`, `part_of` and `member_of`;
- image files, and plan steps whose name recurs across plans ("Merge and release"), are left out as noise;
- only nodes and edges every reader of the project may read take part: no audience, and a level and location within
  the clearance of the project's hub sink (else the lowest clearance its sinks declare, else level 0). A node of a
  narrower audience is neither a member nor a word of a label.

The weight of a pair of projected nodes is the number of edges that join them, divided by the square root of the
product of their degrees. The most connected 0.5% of the projected nodes stay out of the clustering and join
afterwards the cluster their edges reach most, so a few documents every plan names do not glue unrelated clusters
together. A shared node with no projected edge belongs to no cluster.

**The algorithm.** `hierarchical_leiden` of graspologic-native, seed 7, resolution 1.0, gives level 1, the clusters of
the whole graph, and level 2, the parts of a level-1 cluster over 150 members. A level-2 cluster exists only under a
level-1 cluster that large. An error of the engine does not fail the build: the coverage records `computed: false` with
the reason.

**Labels.** A cluster's label is its first 5 words by c-TF-IDF over the names and paths of its members, against the
other clusters of its level, with file suffixes and common English and Vietnamese words left out. Each cluster also
keeps its size, its members counted by kind, and the weight of its links to the other clusters of its level.

**Stability.** The seed is fixed, and the clustering starts from the clusters of the previous build (those of the graph
the hub keeps). A new cluster takes the id of the previous cluster of its level it matches with a Jaccard index of at
least 0.5, best matches first and each id once; any other cluster's id is a digest of its members. The same graph,
previous clusters and parameters give the same clusters and the same content hash. The algorithm's version, its
parameters and the engine's version are an input of the build, so installing or upgrading the extra rebuilds. A check
that rebuilds a build from scratch (`evo_agents/kg/build.py`, `verify_rows`) reproduces it when given the clusters it
started from. The tables `clusters`, `cluster_members` and `cluster_links` count in the content hash only when they hold
rows, so a build without clusters hashes as it did before.

**On the hub.** The hub serves the clusters per reader: it recounts sizes, kinds, link weights and labels over the
members and edges the reader can see and never serves the stored numbers, so a hidden node cannot leak through a
count or a label word. It keeps the last views it counted, by the artifact read and the reader's clearance and
audience, so the explorer's reads of the map, a cluster and the whole graph count a view once
(`evo_agents.kg.views.map.ViewCache`). The project's knowledge graph explorer draws the map; `docs/hub.md` (Memories,
skills and knowledge graphs) lists the routes and `evo-agents hub kg clusters`.

## Review

Each build with clusters computes a review queue: what in the graph a person should look at, found by seven rules with
no model (`evo_agents/kg/review.py`, stored in the build's `review_items` table).

| Rule | What it finds | Suggested action |
| --- | --- | --- |
| `dangling_mention` | an item (a document, a plan) that mentions code the graph does not hold, the dangling mentions its source's coverage counts; a dated item (a commit, a pull request, a chat message, a plan or document under `completed/` or an archive directory) only when its fix links a mention, as nobody edits history (the same holds for `ambiguous_match` of mentions) | `fix_mention` |
| `unmentioned_document` | a Document no other node mentions or links to, its own sections aside | `link_or_deprecate` |
| `cluster_without_knowledge` | a level-1 cluster with code (File, Symbol) and no Document, Plan, Problem or Claim | `add_knowledge` |
| `possible_duplicate` | nodes of one kind whose normalised names (accents dropped, case folded, letters and digits only) are the same and whose ids differ, unless they are each repo's own file at one path (`AGENTS.md` of two repos) | `merge` |
| `ambiguous_match` | an item whose mentions matched several nodes by name, or a path edge resolved to one of several files with that path | `disambiguate` |
| `bulk_noise` | images, generated files (lockfiles, `dist/`, `node_modules/`, `*.min.js` and the like) and plan steps whose name repeats across plans, 3 or more of a kind in one place | `exclude` |
| `conflicting_claim` | two `extracted` edges (the entities step) with one subject and one relation and different objects, stated by two different documents, each with conf 0.6 or more; `mentions`, `refers_to`, `synonym_of` and `merged_from` state no claim, and one subject and relation opens at most 20 items | `check_claims` |

An item holds its rule, the ids of the nodes it is about (its evidence, at most 50 with the full count in its detail),
the level-1 cluster its first node counts in, the suggested action and what it found. Kinds whose names repeat by
design (Symbol, Section, File, PlanStep and the like) are not checked for duplicates.

**Fingerprints.** An item's fingerprint, `r:` and 16 hex digits, hashes its rule with what it is about: a node id, an
edge id, a cluster id, a kind and name, a directory. Nothing that changes between builds goes in, so the same finding
keeps its fingerprint across builds. A conflicting claim hashes its subject, relation and both objects, entity ids that
the entities step folds the same way in every build.

**Dismissing.** A writer of the project dismisses an item with a reason, on the web's review page or with `evo-agents
hub kg review dismiss`. The hub keeps the dismissal by fingerprint (`kg_review_dismissals`, migration 0141; 0199 adds `conflicting_claim` and 0249 the five ontology rules to the rules a dismissal names), so the item stays
dismissed in later builds. Dismissing an item again replaces the reason and keeps the first build. There is no undo.

**Who sees what.** A reader sees an item only through its nodes: the first nodes the rule requires must all be
visible to them, the rest of its evidence is shown only where visible, and an item left with too few visible nodes
(two for a duplicate) is not shown. A conflicting claim requires all five of its nodes: the subject, both objects and
one source document of each edge. The hub recomputes each item's cluster label and order for that reader, so the queue names no hidden node, id or count.
The page groups items by rule, then by cluster, most connected nodes first.

**Health.** The open items of each rule are a level metric of the graph's health, `kg_review_<rule>`, measured as the
owner through the hub's sink, with dismissed fingerprints left out. The Curator's `kg_health` lens reads them
(`docs/hub.md`, The graph's health).

## Ontology rules

A harness's `ontology.yaml` (seam knowledge-manifest-v1, checked by `evo_agents.schema.ontology.validate_ontology`) lists
`node_kinds` and `relations` as names. An entry may instead be a mapping with a `name` and rule keys; a plain list of
names stays valid and states no rule.

```yaml
node_kinds:
  - Concept
  - name: Service
    keys: [slug, [team, port]]  # no two services share a slug, nor a team and a port
    required_props: [owner]
relations:
  - calls_api
  - name: run_by_team
    domain: [Service]
    range: [Team]
    cardinality: many_to_one  # one_to_one, many_to_one, one_to_many or many_to_many (the default)
  - name: refines
    acyclic: true
  - name: part_of  # a hub relation, named only to add rules to it
    acyclic: true
```

A relation takes `domain` and `range` (the kinds of its source and its target), `cardinality` and `acyclic`; a node
kind takes `keys` (properties, or lists of them, whose values no two nodes of the kind share) and `required_props`.
A hub kind may be named to add `keys` or `required_props`, a hub relation to add `cardinality` or `acyclic`; any
other key on a hub name is refused as before. Harness CIs pinned to an older evo-agents release refuse such a mapping
on a hub name until they move to one that reads it.

`evo_agents.kg.ontology_rules.check` reads a graph snapshot against these rules and finds `wrong_endpoint`,
`cardinality`, `cycle`, `duplicate_key` and `missing_prop` violations; `review_items` turns them into items of the
review queue's shape, with action slugs `fix_endpoint`, `keep_one`, `break_cycle`, `merge` and `set_prop`. When the
project's ontology states a rule, the build (`add_review`) checks a snapshot of the graph and puts the violations in
the review queue next to the seven rules above; an ontology that states none adds nothing. The coverage counts each
rule, the kg_health lens counts the five as one metric, `kg_review_ontology`, and migration 0249 lets a dismissal
name them.

## Decisions

A writer of a project corrects its graph on the hub with decisions, and the next build applies them. A decision never
deletes anything: it is recorded with its reason and can be undone. Fixing what a source says (a wrong document) still
goes through a commit to that source.

**Kinds.**

- `deprecate` a node, or an edge given by from, relation and to, with a required reason. The node or edge stays in
  the graph with `props.deprecated = {reason, decision}`.
- `merge` two node ids, as `same_as` of a binding file does: the smallest id stays and the other becomes its alias.
- `link` two nodes with a relation the project's ontology knows. The edge has status `declared` and the prop
  `decision`.

**States.** A decision is `proposed`, `active`, `rejected` or `undone`. A writer's decision is active at once. An
agent only proposes, through the MCP tool `kg_propose` of evo-hub (it needs the writer role, returns no graph data, and
judge runs cannot call it); a writer accepts or rejects the proposal with a reason. A writer undoes an active decision.
`orphan` is not stored: the hub computes it when it lists decisions, for an active decision whose nodes the latest
build no longer holds (a link or a merge counts only its nodes). An orphan applies to nothing and breaks no build; it
shows in the list for a writer to undo.

**Revisions.** A project has one decision revision, the highest of its events (0 before the first). Every write names
the revision it read (`base_rev`), and the hub answers 409 with the revision now when it differs; nothing changes.
Each step records who took it, when, why and the build the graph was at (`kg_decisions`, `kg_decision_events`,
migration 0142). A new decision may name only nodes and edges the writer sees in the latest build. Taking, accepting
or undoing a decision queues a build.

**How a build applies them.** The hub gives the active decisions to the build as one item of its own source
`plugin.hub_decisions`, a binding item marked `curation`, with the project's default label
(`evo_agents/hub/kg/sources/decisions.py`). The binding stage reads it (`evo_agents/kg/pipeline/curation.py`): merges join
like `same_as`, links become `declared` edges, and deprecations mark their node or edge once the graph is assembled. A
decision whose ids the graph does not hold is skipped, never an error. A project with no active decision gets no item.

**Effect on the tools.** `kg_search`, `kg_context`, `kg_path`, the web's node search and its entity graph leave deprecated nodes and
edges out; `kg_impact` does not follow a deprecated edge; `kg_node` of a deprecated node says `deprecated: <reason>
(decision N)`. Each of `kg_search`, `kg_context`, `kg_node`, `kg_impact` and `kg_path` takes `deprecated: true` to
include them. A merged id answers as an alias of the node that stayed.

**Who sees what.** A member sees a decision only when every node and edge it names that the build holds is visible to
them. Writers decide, readers of the project see the list, and anyone without a grant gets 404. `evo-agents hub kg
decisions` lists and takes them (`docs/hub.md`, Memories, skills and knowledge graphs).

## Measuring retrieval

`evo-agents kg eval questions.jsonl` asks `kg_search` and `kg_context` each question of a set as an agent would,
greps the same checkouts for comparison, and prints Recall@1 and @5, MRR, the share of empty answers, answers per
1,000 tokens of output and the time per call, by question type and method. `kg eval-questions` turns the done steps
of the hub's plans into questions whose answers are the files their commits changed, and with `--from-sessions` the
code searches agents ran in the harness's sessions into questions whose answers are the files they opened next. The
command ships without
questions: a team keeps its set in its harness and runs it before and after a change to search or to the text of the
tools. [docs/kg-eval.md](kg-eval.md) gives the format of the set, the methods and the columns.

Edges a build left out, the names that matched several nodes or none, are scored by a graph model trained on the
parsed edges: `kg links propose` proposes the likely ones to the hub, where a writer or the Curator accepts or rejects
each ([docs/kg-links.md](kg-links.md)).

`kg links calibrate` proposes the entities step's `synonym_threshold` from pairs a person can trust. True pairs are
the names a model merged (`merged_from` edges a writer did not undo), or the pairs of a file given. Decoys come in two
kinds: shuffled (each name of a true pair paired with a name of another pair) and random (two entities of one kind).
For each cosine on a grid it measures the share of true pairs and of decoys at or above it, and proposes the lowest
cosine whose true share is nonzero and at least a fixed ratio of the larger decoy share. Only the embedder runs, so
the same graph and seed give the same numbers. Names fold into one entity when they match after case, accents, spaces
and punctuation are folded, when one is the singular of the other in its last word, or when the model gave one as an
alias of the other.

## The optimize loop

Each project with a night shift and a knowledge config on the hub gets a KG optimize run a night, inside the charter's
window, and one whenever a writer asks: `evo-agents hub kg optimize --project P`, the Optimize button of the web's KG
pages, the MCP tool `kg_optimize` of evo-hub, or `POST /v1/kg/{project}/optimize`. A run asked for ignores the window
and stays under the charter's review cost cap. One run of a project is in flight at a time: asking again answers with
that run (200; a new run answers 201). `--status` (or `GET`) lists the runs with their reports. The job
`curator.collect` moves each run on once a minute (`evo_agents/hub/server/kg/routes/optimize.py`, the table
`kg_optimize_runs`, migration 0182):

1. **Measure.** The holdout of the project's eval set is asked of the latest build by words and by meaning, the tune
   split at each weight of the asked column (0, 0.5, 1, 2), with the open items of the review queue, the build's
   coverage, and what real sessions got from `kg_search` since the last run (`click_rate`, the new labels).
   The figures by meaning carry `spans`: the number of questions and, for the query embedding (`embed`) and the
   vector scan (`vectors`), the calls, total, p50 and p95 in ms per call, so a slow measure names its cost. They also
   carry `slow` and `slow_ms`: how many of the `n` questions took `round(ms, 1) >= slow_ms` (the gate's p95 limit), over
   the same questions as `n` and `p95_ms`; the report shows it as `k/n at >= 1000 ms`. A figure without them (an older
   run, a measure by words) shows nothing.
2. **Advise on the hub.** Search by meaning is judged by the gate of criterion a12: hit@5 by meaning at least 5 points
   above words alone, tokens per answer file not higher, p95 under 1 s. The loop only records the advice. It does not
   change the mode: the Curator's next kg_init run decides (see "The kg_init run"). The weight of the asked column that
   ranks the tune split best is kept on the run once 30 tune questions and 20 new labels back it; the next build writes
   it into the graph. A weight that differs from the current one is kept only when the Pareto gate on the holdout
   accepts it (`kg_optimize.gate_weight`, `pareto_select`): the holdout is asked at each weight too, and each
   candidate is compared with the current weight on three axes, hit@5 (higher), tokens per file and p95 ms (lower),
   by a paired bootstrap of 1,000 resamples of the same questions. On each resample, tokens per file is the sum of
   the tokens over the sum of recall@5 of the drawn questions, so a candidate that loses answer files does not win on
   fewer tokens. A holdout series without recall@5, a mismatch of question ids, or a configuration with no recall at
   all keeps the current weight, and the run says why. A candidate that 95% of the resamples find worse on
   any axis is rejected; among the rest, those no other dominates form the front, and the one that 95% of the resamples
   find better on some axis is chosen, else the current weight stays. The gate covers the asked weight only; the
   semantic advice stays advice. The run records the front, the choice and why each candidate was rejected.
   The reward of the 5% exploration channel of `kg_search` (`evo_agents/kg/rank/explore.py`) is estimated from the
   sessions by clipped inverse propensity scoring (`rank.clipped_ips`): an explored candidate counts 1 when the agent
   opened it and did not grep after, weighed by `1 / max(p, 0.02)` for the chance `p` it had to be put there; the
   report gives the self-normalised estimate, its effective sample size and the estimate per explored rank, over at
   most 5,000 explored searches a run.
3. **Review run.** The worker on duty gets a review run through the `kg_health` lens: the night's run adds the lens to
   the rotation's, an asked-for run looks through it alone. Its agent proposes fixes of the KG code, which the Builder
   makes on a branch and the Judge checks before the auto-merge; a change that touches a protected path of the charter
   stays an open pull request and goes into the report.
4. **Apply and rebuild.** The fixes of the review queue become decisions through `POST /v1/kg/{project}/review/apply`
   (origin `kg-optimize`, the review run), and a build is queued.
5. **Measure again and hand over.** Once a newer build succeeded (or 6 hours passed), the holdout is asked again. When
   the graph measured is older than the newest build with a queued_at at or after the checkpoint taken when the build was
   queued, a note names the build measured and that newest build with its state (queued, running or failed). When no
   such build is found the note says only that, and names the build id the queue returned at the checkpoint, which
   may be an earlier build handed back: it never says no build was requested. The loop undoes
   nothing and changes no mode. A hit@5 lower than before by more than the eval's noise (two standard
   errors over the questions asked, at least one point), or tokens per hit higher by more than the same share (at least
   5%), is listed as a regression. The run ends `done` with a `handover` in its body: the figures before and after, the
   regressions, the asked weight now and before, the semantic advice, the decisions and the pull requests. The next
   kg_init run reads it and decides to keep or to revert.

At the end the owner of the night shift (and whoever asked) gets the report as a notification of kind `kg_optimize`:
the figures before and after, `click_rate` and the new labels, the semantic advice with its figures, the decisions
applied and the pull requests merged. The next morning brief names it. The loop never turns on Jev's
rerank.

## The kg_init run

A new knowledge graph is configured by the Curator from its own data profile ([The data profile](#the-data-profile)),
not by a person. A kg_init run is a review run with the lens `kg_init`. It goes to the project's default agent pool under
the charter's review cost cap (2 USD, 60 turns, 1 hour without a charter), needs no night shift, and is queued
(`evo_agents/hub/server/kg/routes/init.py`, the table `kg_init_runs`, migration 0197, which also lets a review run exist
without a schedule when a machine dispatched it):

- at the first successful build of a project with a knowledge config (`first_build`), even a project with no nodes;
- on `evo-agents hub kg init --project P` (`manual`; `--all` for a hub admin, one run per project that has a config);
- when the profile moved far from the profile of the last kg_init run (`profile`): a source was added, a language, a
  natural language or a data type reached 10% of the content lines, or the content lines changed by half or more.

A project that existed before this and has no run gets none until called. One run of a project is in flight at a
time.

The prompt holds the profile, the build coverage, the strategy list, the starter-set measures by words and by meaning
and the figures the optimize loop left. It holds no item text above the clearance of the run's sink. The Curator answers
with one JSON object (strategy, settings, sources, code changes, and a reason with numbers for each part) and records it
with `--decide FILE`. The hub validates it, sets the strategy and the KG settings in one change of the settings'
history with the reason and figures, and queues a rebuild when a build key changed. A built-in strategy is set by name.
A strategy the Curator made keeps its settings and holds its identifiers, ontology and steps in the run as pending.
Sources, KG code and dependencies go through the proposal flow (`kg_propose`, the Judge, the auto-merge). Nobody waits
for a person. `--status --json` prints the runs with their decisions and reports.

A project made by an upload has no repo. Its kg_init run, and its questions run, are review runs with no repo
(migration 0202 lets `runs.repos` of a review be null). The agent works in an empty directory and reads the hub's graph
alone. Only a daemon whose heartbeat names the feature `repoless_review` takes such a run; the kg_init run's notes name
an older node of the pool, which needs an update.

### Starter questions written by an agent

Data with no commit history, such as an uploaded archive, gives no starter questions. Before a kg_init run measures,
the hub checks the project's eval set. When the project has none, or only the set made from its commits with fewer than
30 questions, the hub queues a review run with the lens `kg_questions` (`evo_agents/hub/server/kg/routes/questions.py`,
migration 0201). It uses the same agent pool and cost cap as the kg_init run. Its prompt holds counts and data classes
only. The agent reads the items through the kg_* tools within its sink's clearance. It writes at least 100 questions, or
one for each readable document when there are fewer, and answers each with a file or a node of the graph. Together the
questions cover every class of data the sink reads (assets and commits excepted). The agent sends them with
`evo-agents hub kg init --project P --run ID --questions FILE` (a JSON array, or one object a line). The hub checks
every answer against the graph as the agents' sink reads it. An answer above that clearance is refused like one that
is not in the graph, and the refusal names no item. The hub keeps the questions as the next version of the eval set,
named `written`. The kg_init run waits for the questions run to end, or for 2 hours, then measures the tune part. When
the sink reads no document, no questions run is queued and the kg_init run says why in its notes. `--status --json`
shows the questions run of each kg_init run under `questions`.

On a machine, `evo-agents kg init --project P [--json]` asks the hub for the same run as `evo-agents hub kg init`:
graphs are built on the hub, so there is no input built from a local graph. The holdout part of the questions never
enters the run's input.
