"""What the parser says about a wrong command line: the deepest usage, close options and commands, and no
destructive command for a word that is not one character from it."""

import json

import pytest

from evo_agents.cli import build_parser, main
from evo_agents.clikit.suggest import distance, is_destructive


def fails(capsys, *argv: str) -> str:
    with pytest.raises(SystemExit) as stopped:
        build_parser().parse_args(list(argv))
    assert stopped.value.code == 2
    return capsys.readouterr().err


def test_unrecognized_arguments_show_the_usage_of_the_deepest_command_and_the_close_option(capsys):
    err = fails(capsys, "hub", "whoami", "--jsn")
    assert err.startswith("usage: evo-agents hub whoami")
    assert "unrecognized arguments: --jsn" in err and "did you mean --json" in err


def test_an_invalid_choice_names_the_same_word_elsewhere_in_the_tree(capsys):
    err = fails(capsys, "worker", "curator", "show")
    assert "invalid choice" in err and "evo-agents hub curator" in err and err.count("evo-agents hub") <= 3


def test_an_invalid_choice_suggests_a_close_sibling(capsys):
    assert "did you mean: evo-agents worker" in fails(capsys, "wrker")


def test_a_destructive_command_is_suggested_only_within_one_character():
    assert is_destructive(["hub", "secret", "delete"]) and not is_destructive(["hub", "secret", "list"])
    assert distance("delet", "delete") == 1 and distance("rm", "delete") > 1


def test_commands_prints_the_tree_as_json_with_the_destructive_flag(capsys):
    assert main(["commands", "hub", "secret", "--json"]) == 0
    found = {c["path"]: c for c in json.loads(capsys.readouterr().out)["commands"]}
    assert found["hub secret delete"]["destructive"] is True
    assert {"path", "help", "options", "json", "examples"} <= set(found["hub secret delete"])
    assert main(["commands", "no-such"]) == 2
