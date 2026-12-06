"""``evo-agents hub contract``: the command line as data (seam hub-cli-v1) and the check of hub commands in markdown.

The golden copy is tests/hub/golden/cli-contract.json. After a deliberate change of a command, an option, a --json
key or the API, regenerate it with ``python -m evo_agents hub contract print > tests/hub/golden/cli-contract.json``
and tell the consumers of hub-cli-v1 (evo-cli, agent-skills).
"""

import argparse
import importlib.util
import json
from pathlib import Path

import pytest

from evo_agents import __version__
from evo_agents.hub import contract, skill_sync
from evo_agents.hub.cli import inbox as inbox_command
from evo_agents.hub.cli import kg as kg_cli
from evo_agents.hub.cli import market as cli_market
from evo_agents.hub.cli import plan as plan_cli
from evo_agents.hub.cli import project_copy
from evo_agents.hub.cli.contract import CONTRACT_PRINT
from evo_agents.hub.cli.kg import entities as kg_entities_cli
from evo_agents.hub.cli.kg import graphs as kg_graphs_cli
from evo_agents.hub.cli.kg import profile as kg_profile_cli
from evo_agents.hub.cli.kg import semantic as kg_semantic_cli
from evo_agents.hub.cli.kg import settings as kg_settings_cli
from evo_agents.hub.contract import check_command, commands, contract_parsers, find_commands, hub_parsers
from evo_agents.hub.kg.client import remote as kg_remote
from evo_agents.hub.local import send as local_send
from evo_agents.hub.memory import core as memory
from evo_agents.hub.mirror import ExportResult
from evo_agents.hub.plans.writes import ImportResult
from evo_agents.hub.registry import PullResult
from evo_agents.hub.sessions import sync as transcript_sync
from evo_agents.worker.cli.agent import read_json
from tests.hub import pg
from tests.hub.contract_keys import assert_json_keys

ROOT = Path(__file__).parents[2]
GOLDEN = Path(__file__).parent / "golden" / "cli-contract.json"
REGENERATE = "python -m evo_agents hub contract print > tests/hub/golden/cli-contract.json"
HUB_URL = "https://hub.example.org"

# What the commands whose --json output is built on this side print, from the code that builds it.
BUILT_HERE = {
    "hub registry pull": lambda: PullResult(Path("registry.json")).as_json(),
    "hub plan import": lambda: ImportResult(Path("harness"), "demo").as_json(),
    "hub plan export": lambda: ExportResult(Path("harness"), "demo").as_json(),
    "hub memory push": lambda: memory.Report("push", HUB_URL).as_json(),
    "hub memory pull": lambda: memory.Report("pull", HUB_URL).as_json(),
    "hub skills sync": lambda: skill_sync.Report(HUB_URL, False).as_json(),
    "hub kg push": lambda: kg_remote.push_json([]),
    "hub kg profile": lambda: kg_profile_cli.profile_json("demo", 1, {}),
    "hub kg semantic": lambda: kg_semantic_cli.semantic_json("demo", 1, {}),
    "hub kg measure": lambda: kg_settings_cli.measure_json("demo", {}),
    "hub kg settings": lambda: kg_settings_cli.settings_json(
        "demo", {"values": {}, "overrides": {}, "needs_rebuild": [], "changes": []}
    ),
    "hub kg scrub": lambda: kg_cli.scrub_json(False, []),
    "hub kg forget-source": lambda: kg_cli.forget_json("demo", []),
    "hub kg entities": lambda: kg_entities_cli.done_json("demo"),
    "hub kg graph create": lambda: kg_graphs_cli.graph_json("demo", {}),
    "hub kg graph update": lambda: kg_graphs_cli.graph_json("demo", {}),
    "hub sessions backfill": lambda: transcript_sync.Report(HUB_URL).as_json(),
    "hub sessions sync": lambda: transcript_sync.Report(HUB_URL).as_json(),
    "hub send": lambda: local_send.send_json("demo", 7, "session", [], []),
    "hub market seller-key": lambda: cli_market.seller_key_json("seller.key", "ed25519:0", "AA=="),
    "hub inbox": lambda: inbox_command.inbox_json([]),
    "hub plan close-finished": lambda: plan_cli.closed_row({"plan_id": "demo", "steps_total": 1, "revision": 1}),
    "worker agent read": lambda: read_json({}),
    "hub project copy": lambda: project_copy.copy_json("demo", HUB_URL, HUB_URL, False, []),
}


def golden() -> dict:
    return json.loads(GOLDEN.read_text(encoding="utf-8"))


# The plugins of evo-agents-core-plugins (deploy/hub/core-plugins.txt), whose cli.json puts commands under
# `hub <plugin>`. The golden copy is printed with it installed, as the Linux jobs have it; the macOS and Windows jobs
# install '.[test,graphify]' alone, where the CLI has none of those commands.
CORE_PLUGINS_PACKAGE = "evo_core_plugins"
ITS_PLUGINS = {"chats", "crm", "editorial", "jev", "marketing", "okr", "pm", "telegram"}


def needs_core_plugins() -> None:
    """Skip where evo-agents-core-plugins is not installed: the API holds its routes and schemas then alone."""
    if importlib.util.find_spec(CORE_PLUGINS_PACKAGE) is None:
        pytest.skip("the API document of the golden copy holds the routes of evo-agents-core-plugins, not installed")


def golden_commands() -> dict:
    """The golden copy's commands, the plugins of evo-agents-core-plugins' left out where that is not installed."""
    held = golden()["commands"]
    if importlib.util.find_spec(CORE_PLUGINS_PACKAGE) is not None:
        return held
    absent = {f"hub {name}" for name in ITS_PLUGINS}
    return {path: command for path, command in held.items() if " ".join(path.split()[:2]) not in absent}


PHRASES = {"Unprocessable Content": "Unprocessable Entity", "Content Too Large": "Request Entity Too Large"}


def without_version(document: dict) -> dict:
    """The OpenAPI document with the package version left out, so a release does not change the golden copy.

    Python 3.13 renamed two HTTP status phrases that FastAPI copies into the document; they go back to the old
    names so the golden copy holds on every supported Python."""
    text = json.dumps({**document, "info": {**document["info"], "version": "<version>"}})
    for new, old in PHRASES.items():
        text = text.replace(new, old)
    return json.loads(text)


def run(*args: str):
    return pg.cli(["hub", "contract", *args], pg.clean_env())


# The contract


def test_commands_match_the_golden_copy():
    assert commands() == golden_commands(), f"the hub command line changed; if on purpose: {REGENERATE}"


def test_the_contract_leaves_out_the_plugin_commands_a_machine_kept_from_its_hub(monkeypatch, tmp_path):
    from evo_agents.hub.cli import extensions as cpc

    monkeypatch.setenv("EVO_HUB_HOME", str(tmp_path))
    held = [
        {"id": "lumen", "version": "0.1.1", "commands": [{"name": "ask", "http": {"method": "GET", "path": "ask"}}]}
    ]
    (tmp_path / cpc.CACHE_FILE).write_text(json.dumps({"plugins": held}), encoding="utf-8")
    assert "lumen" in {plugin["id"] for plugin in cpc.known_plugins()}
    assert not [path for path in commands() if path.startswith("hub lumen")]
    assert commands() == golden_commands(), f"the hub command line changed; if on purpose: {REGENERATE}"


def test_print_writes_version_commands_and_the_openapi_document():
    pytest.importorskip("fastapi")
    needs_core_plugins()
    from evo_agents.hub.openapi import document

    result = run("print")
    assert result.returncode == 0, result.stderr
    printed = json.loads(result.stdout)
    assert list(printed) == ["version", "commands", "openapi"]
    assert printed["version"] == contract.CONTRACT_VERSION == 1
    assert printed["commands"] == commands()
    assert printed["openapi"] == document()
    assert printed["openapi"]["info"]["version"] == __version__
    assert without_version(printed["openapi"]) == without_version(golden()["openapi"]), (
        f"the API changed; if on purpose: {REGENERATE}"
    )


def test_print_without_the_server_extra_names_the_pip_command(monkeypatch, capsys):
    def missing():
        raise ModuleNotFoundError("No module named 'fastapi'", name="fastapi")

    monkeypatch.setattr(contract, "build", missing)
    assert CONTRACT_PRINT(argparse.Namespace(hub_command="contract")) == 2
    assert capsys.readouterr().out == ""


def test_every_hub_command_is_in_the_contract_with_its_options():
    printed = commands()
    assert set(printed) == set(contract_parsers())
    assert set(hub_parsers()) == {path for path in printed if path.startswith("hub ")}
    for path, parser in contract_parsers().items():
        flags = {flag for action in parser._actions for flag in action.option_strings} - {"-h", "--help"}
        assert {flag for option in printed[path]["options"] for flag in option["flags"]} == flags
    assert printed["hub plan step"]["positionals"][2] == {
        "name": "status",
        "metavar": "STATUS",
        "value": "string",
        "required": True,
        "repeatable": False,
        "choices": ["done", "in_progress", "pending", "blocked", "descoped"],
    }
    limit = next(o for o in printed["hub memory search"]["options"] if o["flags"] == ["--limit"])
    assert (limit["minimum"], limit["maximum"], limit["default"]) == (1, 50, 10)
    patch_set = next(o for o in printed["hub plan patch"]["options"] if o["flags"] == ["--set"])
    assert patch_set["repeatable"] and patch_set["required"]


def test_a_command_prints_json_exactly_when_it_declares_the_keys():
    for path, parser in contract_parsers().items():
        has_flag = any("--json" in action.option_strings for action in parser._actions)
        declared = parser.get_default("json_output")
        assert has_flag == (declared is not None), path
        if declared is not None and declared.kind != "map":
            assert declared.keys and len(set(declared.keys)) == len(declared.keys), path


def test_keys_passed_on_from_the_hub_are_the_properties_of_its_answer():
    pytest.importorskip("fastapi")
    needs_core_plugins()
    from evo_agents.hub.openapi import document

    schemas = document()["components"]["schemas"]
    checked = 0
    for path, parser in contract_parsers().items():
        output = parser.get_default("json_output")
        for declared in [output] + [variant for _, variant in output.variants] if output else []:
            if declared.schema is None:
                continue
            properties = set(schemas[declared.schema]["properties"])
            assert set(declared.added) <= set(declared.keys), path
            assert not set(declared.added) & properties, path
            assert set(declared.keys) == properties | set(declared.added), path
            checked += 1
    assert checked >= 21


def test_hub_kg_measure_help_says_how_long_it_waits():
    help_text = " ".join(hub_parsers()["hub kg measure"].format_help().split())
    assert f"waits up to {kg_cli.MEASURE_TIMEOUT:.0f} s" in help_text


def test_the_commands_of_plan_runs_decisions_and_notifications():
    printed = commands()
    assert {
        "hub run plan",
        "hub decision list",
        "hub decision show",
        "hub decision answer",
        "hub notifications",
    } <= set(printed)
    flags = {o["flags"][0]: o for o in printed["hub run plan"]["options"]}
    assert flags["--timeout-h"]["choices"] == [2, 4, 8, 24]
    # any, a runtime of the core, or a plugin's <plugin>/<name>: an open set, so no choices (hub-agent-plugins a6)
    assert flags["--runtime"]["value"] == "string" and "choices" not in flags["--runtime"]
    assert {"--model", "--mode", "--project", "--json"} <= set(flags)
    assert not {"--worker", "--pool", "--label", "--tolerate"} & set(flags)
    assert printed["hub run plan"]["json"]["schema"] == printed["hub run dispatch"]["json"]["schema"] == "Run"
    assert "--model" in {o["flags"][0] for o in printed["hub run dispatch"]["options"]}
    answer = {o["flags"][0] for o in printed["hub decision answer"]["options"]}
    assert answer == {"--option", "--text", "--secret", "--as-rule", "--project", "--json"}
    secret = next(o for o in printed["hub decision answer"]["options"] if o["flags"] == ["--secret"])
    assert secret["value"] is None, "the value is never on the command line: stdin, or asked for without echo"
    notifications = printed["hub notifications"]
    assert notifications["positionals"] == []
    assert {o["flags"][0] for o in notifications["options"]} == {
        "--unread",
        "--kind",
        "--run",
        "--search",
        "--project",
        "--limit",
        "--offset",
        "--read",
        "--mark-unread",
        "--json",
    }
    assert notifications["json"] == {
        "kind": "object",
        "keys": ["notifications", "total", "limit", "offset"],
        "schema": "NotificationList",
        "with": {
            "--read": {"kind": "object", "keys": ["read", "unread"], "schema": "ReadResult"},
            "--mark-unread": {"kind": "object", "keys": ["marked", "unread"], "schema": "UnreadResult"},
        },
    }


def test_as_me_on_dispatch_and_plan_and_run_access_are_in_the_contract():
    """Criterion a4 of owner-run-access: ``hub run dispatch|plan --as-me``, ``hub run access RUN --as-me|--revoke``
    printing the Run, and ``as_owner`` among the keys of every command that prints one."""
    printed = commands()
    for name in ("hub run dispatch", "hub run plan"):
        flags = {o["flags"][0]: o for o in printed[name]["options"]}
        assert flags["--as-me"]["value"] is None and not flags["--as-me"]["required"], name
    access = printed["hub run access"]
    assert [(p["name"], p["value"], p["required"]) for p in access["positionals"]] == [("run", "integer", True)]
    assert {o["flags"][0] for o in access["options"]} == {"--as-me", "--revoke", "--project", "--json"}
    assert access["json"]["schema"] == "Run" and "as_owner" in access["json"]["keys"]
    for name in ("hub run show", "hub run plan", "hub run rerun", "hub run dispatch"):
        assert "as_owner" in printed[name]["json"]["keys"], name
    assert "--as-me" not in {o["flags"][0] for o in printed["hub run rerun"]["options"]}, "a rerun keeps the choice"


def test_the_chat_label_command_sets_or_unsets_a_chats_level_and_chat_show_prints_the_label():
    """Criterion a2 of chat-bridges: ``hub chat label CHAT LEVEL``, ``--default`` to unset; ``hub chat show --json``
    has chat.label, as the Chat it prints."""
    pytest.importorskip("fastapi")
    from evo_agents.hub.cli import chat as chat_cli
    from evo_agents.hub.openapi import document

    printed = commands()
    label = printed["hub chat label"]
    assert [(p["name"], p["required"]) for p in label["positionals"]] == [("chat", True), ("level", False)]
    assert {o["flags"][0] for o in label["options"]} == {"--default", "--json"}
    assert label["json"]["schema"] == "Chat" and {"label", "label_level", "label_levels"} <= set(label["json"]["keys"])
    assert printed["hub chat show"]["json"]["schema"] == "ChatPage"
    schemas = document()["components"]["schemas"]
    assert schemas["ChatPage"]["properties"]["chat"]["$ref"].endswith("/Chat")
    assert {"label", "label_level"} <= set(schemas["Chat"]["properties"])
    assert "label" in chat_cli.CHAT_KEYS


def test_the_commands_of_a_plan_runs_agent_are_in_the_contract():
    printed = commands()
    assert sorted(key for key in printed if not key.startswith("hub ")) == [
        "worker agent answer",
        "worker agent ask",
        "worker agent forward",
        "worker agent read",
        "worker ask",
        "worker backup",
        "worker chat create",
        "worker chat mention",
        "worker chat post",
        "worker chat react",
        "worker chat read",
        "worker curator answer",
        "worker curator drop",
        "worker curator merge",
        "worker escalate",
        "worker finding",
        "worker notify",
        "worker ops answer-decision",
        "worker ops answer-wait",
        "worker ops curator-resume",
        "worker ops finding",
        "worker ops plan-dispatch",
        "worker ops priority",
        "worker ops read",
        "worker ops redeliver",
        "worker ops rerun",
        "worker output",
        "worker plan",
        "worker playbook add",
        "worker playbook harmful",
        "worker playbook helpful",
        "worker playbook retire",
        "worker probe add",
        "worker propose",
        "worker put",
        "worker repo open",
        "worker step",
        "worker triage answer",
        "worker triage ask-owner",
        "worker triage cancel",
        "worker triage invite",
        "worker triage merge-check",
        "worker triage plan",
        "worker triage reassign",
        "worker triage rerun",
        "worker wait",
    ]
    added = printed["worker playbook add"]
    assert [o["flags"] for o in added["options"]] == [
        ["--text"],
        ["--evidence"],
        ["--lens"],
        ["--until-proposal"],
    ]
    assert [(p["name"], p.get("choices")) for p in printed["worker playbook retire"]["positionals"]] == [
        ("entry", None)
    ]
    opened = printed["worker repo open"]
    assert [(p["name"], p["required"]) for p in opened["positionals"]] == [("repo", True)]
    assert opened["options"] == [] and opened["json"] is None, "it prints the worktree's path alone"
    put = printed["worker put"]
    assert [p["name"] for p in put["positionals"]] == ["file"]
    assert [o["flags"] for o in put["options"] if o["flags"] != ["--json"]] == [["--if-revision"]]
    step = printed["worker step"]
    assert [(p["name"], p.get("choices")) for p in step["positionals"]] == [
        ("key", None),
        ("status", ["in_progress", "done", "pending", "verify"]),
    ]
    verify = next(o for o in step["options"] if o["flags"] == ["--verify"])
    assert verify["repeatable"] and not verify["required"]
    wait = next(o for o in step["options"] if o["flags"] == ["--wait"])
    assert wait["value"] == "number" and not wait["repeatable"] and not wait["required"]
    ask = {o["flags"][0]: o for o in printed["worker ask"]["options"]}
    # a credential request takes the hub's options, so --option is not required of every ask (owner-run-access a5)
    assert ask["--category"]["required"] and not ask["--option"]["required"] and ask["--option"]["repeatable"]
    assert (
        ask["--env-var"]["value"] == ask["--secret-name"]["value"] == "string" and ask["--hub-account"]["value"] is None
    )
    assert ask["--attach"]["repeatable"] and not ask["--attach"]["required"]
    output = printed["worker output"]
    assert [(p["name"], p["repeatable"]) for p in output["positionals"]] == [("files", True)]
    assert [o["flags"] for o in output["options"]] == [["--caption"], ["--interactive"]] and output["json"] is None
    assert ask["--category"]["choices"] == [
        "deploy",
        "delete_data",
        "live_migration",
        "external_send",
        "spend_money",
        "architecture",
        "scope",
        "merge",
        "credential",
        "access",
        "triage",
    ]
    notify = {o["flags"][0]: o for o in printed["worker notify"]["options"]}
    assert notify["--kind"]["choices"] == ["push_default_branch", "merge_default_branch"]
    assert printed["worker plan"]["json"]["schema"] == "Plan"
    assert all(printed[f"worker {name}"]["json"] is None for name in ("step", "ask", "notify"))
    read = printed["worker chat read"]
    assert [p["name"] for p in read["positionals"]] == ["message"] and read["json"] is None
    assert [o["flags"] for o in read["options"]] == [["--thread"], ["--fetch"]]


def test_the_commands_the_prompt_of_a_plan_run_names_are_in_the_contract():
    from evo_agents.hub.runs.prompts import build_plan_prompt

    plan = {"id": "fleet", "repos": [{"repo": "evo-agents"}], "steps": [{"id": 1, "what": "x", "repo": "evo-agents"}]}
    prompt = build_plan_prompt(plan, [{"repo": "evo-agents", "branch": None}])
    found = [f.text for f in find_commands(prompt, "prompt")]
    named = {text.split()[2] for text in found if text.split()[1] == "worker"}
    assert named == {"plan", "step", "ask", "wait", "notify", "output"}
    assert {text: check_command(commands(), text) for text in found} == {text: [] for text in found}


def test_admin_stats_is_a_map_of_counts():
    pytest.importorskip("fastapi")
    from evo_agents.hub.openapi import document

    answer = document()["paths"]["/v1/admin/stats"]["get"]["responses"]["200"]["content"]["application/json"]
    assert answer["schema"]["additionalProperties"] == {"type": "integer"}
    assert commands()["hub admin stats"]["json"] == {"kind": "map", "keys": []}


def test_keys_built_here_are_what_the_code_builds():
    for path, parser in contract_parsers().items():
        output = parser.get_default("json_output")
        if output is None or output.schema is not None or output.kind == "map":
            continue
        assert path in BUILT_HERE, f"{path} builds its --json output here: add it to BUILT_HERE"
        assert list(BUILT_HERE[path]()) == list(output.keys), path


def test_assert_json_keys_follows_kind_and_variants():
    assert_json_keys("hub admin stats", {"users": 2})
    assert_json_keys("hub plan list", [])
    with pytest.raises(AssertionError):
        assert_json_keys("hub kg push", {"ok": True})
    body = {
        "revision": 1,
        "area": "active",
        "digest": "d",
        "summary": "s",
        "actor": "a",
        "created_at": "t",
    }
    assert_json_keys("hub plan show", {**body, "label": "l", "body": {}}, "--revision")
    assert_json_keys("hub plan history", [{**body, "run_id": 1}])


# Commands in markdown

MARKDOWN = """# Title

Run `evo-agents hub login --url https://hub.example.org` once, then ``evo-agents hub plan step
my-plan 3 done --evidence "a b"``. The group `evo-agents hub plan` lists them.

```sh
# evo-agents hub this-is-a-comment
evo-agents hub plan patch my-plan --step 3 \\
  --set status=done --json | jq .revision
uvx --from evo-ak==0.2.0 evo-agents hub hook stop || true
```

~~~
evo-agents hub kg build --project <name> --wait 2>/dev/null
~~~

    evo-agents hub indented --is-not-read
"""


def test_find_commands_reads_code_spans_and_fenced_blocks_with_their_lines():
    found = [(f.line, f.text) for f in find_commands(MARKDOWN, "doc.md")]
    assert found == [
        (3, "evo-agents hub login --url https://hub.example.org"),
        (3, 'evo-agents hub plan step my-plan 3 done --evidence "a b"'),
        (4, "evo-agents hub plan"),
        (8, "evo-agents hub plan patch my-plan --step 3    --set status=done --json | jq .revision"),
        (10, "evo-agents hub hook stop || true"),
        (14, "evo-agents hub kg build --project <name> --wait 2>/dev/null"),
    ]
    assert all(not check_command(commands(), text) for _, text in found)


def test_only_the_worker_commands_of_the_contract_are_read():
    text = (
        "`evo-agents worker join --url x`, `evo-agents worker step 2 done --verify 'ruff check .'`, `evo-agents worker`"
    )
    assert [f.text for f in find_commands(text)] == ["evo-agents worker step 2 done --verify 'ruff check .'"]


@pytest.mark.parametrize(
    "text",
    [
        "evo-agents hub",
        "evo-agents hub --help",
        "evo-agents hub plan",
        "evo-agents hub plan step <slug> <id> done",
        "evo-agents hub plan step PLAN STEP STATUS --evidence '...'",
        "evo-agents hub plan patch ... --json",
        "evo-agents hub plan put plans/active/<slug>.yaml --if-revision 4",
        "evo-agents hub plan list [--area completed] [--json]",
        "evo-agents hub memory search 'a phrase' --limit=50",
        'evo-agents hub contract print > "$TMPDIR/hub-contract.json" && cd elsewhere',
        "evo-agents hub kg build --project p --timeout 90.5",
        "evo-agents hub serve --help",
        "evo-agents hub token revoke $ID",
        "evo-agents hub contract check a.md b.md c.md",
        "evo-agents hub run plan fleet --runtime codex --model o3 --timeout-h 8",
        "evo-agents hub decision answer 7 --option postgres --text '...'",
        "evo-agents hub notifications --read all",
        "evo-agents worker step KEY done --repo REPO --evidence TEXT --verify COMMAND",
        "evo-agents worker ask --category scope --question '?' --option a=A --option b=B --recommended a",
        r"evo-agents worker notify --kind push_default_branch\|merge_default_branch --title T",
    ],
)
def test_commands_the_command_line_takes_pass(text):
    assert check_command(commands(), text) == []


@pytest.mark.parametrize(
    "text, problem",
    [
        ("evo-agents hub plans list", "`evo-agents hub` has no subcommand 'plans'"),
        ("evo-agents hub plan stpe x 1 done", "`evo-agents hub plan` has no subcommand 'stpe'"),
        ("evo-agents hub plan --json", "takes a subcommand"),
        ("evo-agents hub plan list --all", "`evo-agents hub plan list` has no option --all"),
        ("evo-agents hub plan list --area archived", "--area 'archived' is not one of active, completed"),
        ("evo-agents hub plan step x 1 finished", "STATUS 'finished' is not one of done"),
        ("evo-agents hub plan put", None),
        ("evo-agents hub plan show x --revision", "--revision needs a value"),
        ("evo-agents hub plan show x --revision latest", "--revision 'latest' is not a whole number"),
        ("evo-agents hub whoami --json=yes", "--json takes no value"),
        ("evo-agents hub token list all", "takes at most 0 argument(s); 'all' is too many"),
        ("evo-agents hub memory search q --limit 99", "--limit '99' is not a whole number from 1 to 50"),
        ("evo-agents hub plan step x 1 done --evidence 'unclosed", "cannot be read as a shell command"),
        ("evo-agents hub run plan fleet --timeout-h 3", "--timeout-h '3' is not one of 2, 4, 8, 24"),
        ("evo-agents hub decision answer 7 --choice", "`evo-agents hub decision answer` has no option --choice"),
        ("evo-agents worker step 3 finished", "STATUS 'finished' is not one of in_progress, done, pending"),
        ("evo-agents worker notify --kind plan_finished --title t", "--kind 'plan_finished' is not one of"),
        ("evo-agents hub plan list --area 'active|archived'", "--area 'archived' is not one of active, completed"),
    ],
)
def test_commands_the_command_line_does_not_take_are_reported(text, problem):
    problems = check_command(commands(), text)
    if problem is None:  # a missing positional is not checked: prose names commands without their arguments
        assert problems == []
    else:
        assert len(problems) == 1 and problem in problems[0], problems


def test_check_prints_each_problem_with_file_and_line(tmp_path):
    good = tmp_path / "good.md"
    good.write_text(MARKDOWN, encoding="utf-8")
    bad = tmp_path / "bad.md"
    bad.write_text("text\n\n```sh\nevo-agents hub plan list --all\n```\n\nand `evo-agents hub nope`\n", "utf-8")

    passed = run("check", str(good))
    assert passed.returncode == 0, passed.stdout + passed.stderr
    assert passed.stdout == "6 hub command(s) in 1 file(s), all in the contract\n"

    failed = run("check", str(good), str(bad))
    assert failed.returncode == 1
    assert failed.stdout.splitlines() == [
        f"{bad}:4: evo-agents hub plan list --all: `evo-agents hub plan list` has no option --all",
        f"{bad}:7: evo-agents hub nope: `evo-agents hub` has no subcommand 'nope'; it has "
        + ", ".join(sorted({key.split()[1] for key in commands() if key.startswith("hub ")})),
        "2 problem(s) in the 8 hub command(s) of 2 file(s)",
    ]


def test_check_against_a_saved_contract(tmp_path):
    doc = tmp_path / "doc.md"
    doc.write_text("`evo-agents hub plan step x 1 done --evidence e`\n", encoding="utf-8")
    saved = {"version": 1, "commands": {k: v for k, v in commands().items() if k != "hub plan step"}}
    older = tmp_path / "contract.json"
    older.write_text(json.dumps(saved), encoding="utf-8")
    result = run("check", "--contract", str(older), str(doc))
    assert result.returncode == 1
    assert "`evo-agents hub plan` has no subcommand 'step'" in result.stdout

    older.write_text(json.dumps({"version": 2, "commands": {}}), encoding="utf-8")
    refused = run("check", "--contract", str(older), str(doc))
    assert refused.returncode == 2 and "is not a version 1 hub contract" in refused.stderr


def test_check_of_a_missing_file_is_a_usage_error(tmp_path):
    result = run("check", str(tmp_path / "missing.md"))
    assert result.returncode == 2
    assert result.stdout == "" and result.stderr.startswith("error: ")


def test_the_docs_of_this_repository_pass():
    docs = ROOT / "docs"
    files = [
        ROOT / "README.md",
        ROOT / "README.vi.md",
        ROOT / "CONTRIBUTING.md",
        docs / "getting-started.md",
        docs / "agents.md",
        docs / "kg-setup.md",
        docs / "operations.md",
        docs / "hub.md",
        ROOT / "web" / "README.md",
        docs / "workers.md",
        docs / "notifications.md",
        docs / "credentials.md",
        docs / "autonomy.md",
        docs / "releases.md",
        docs / "merge-queue.md",
        docs / "problems.md",
        docs / "opportunities.md",
    ]
    count, problems = contract.check_files(commands(), [str(path) for path in files])
    assert problems == []
    assert count >= 90
