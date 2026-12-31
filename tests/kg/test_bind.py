import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from evo_agents.cli import main
from evo_agents.hub.kg.client.remote import RemoteSession, open_session
from evo_agents.infra import files
from evo_agents.kg import project as project_module
from evo_agents.kg.project import (
    ProjectError,
    bind,
    load_project_at,
    read_bindings,
    read_index,
    remember,
    resolve_project,
    unbind,
)
from evo_agents.kg.serve import core as serve
from tests.kg.hub_graph import sign_in
from tests.kg.projects import write


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    monkeypatch.delenv("EVO_KG_PROJECT", raising=False)
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    monkeypatch.setattr("evo_agents.harness.REGISTRY_PATHS", ())


def harness(base: Path, home: Path, name: str, repos: tuple[str, ...] = ()):
    root = base / f"{name}-harness"
    listed = "".join(f"  - name: {r}\n    path: {r}\n" for r in repos) or "  []\n"
    write(root / "harness.yaml", f"name: {name}\nknowledge_file: knowledge.yaml\nrepos:\n{listed}")
    write(root / "knowledge.yaml", f"version: 1\nproject: {name}\n")
    for r in repos:
        (base / r).mkdir(parents=True, exist_ok=True)
    project = load_project_at(root, home)
    remember(project)
    return project


def shared_pair(tmp_path, home):
    alpha = harness(tmp_path, home, "alpha", ("shared", "only-alpha"))
    beta = harness(tmp_path, home, "beta", ("shared",))
    return alpha, beta, (tmp_path / "shared").resolve()


def test_bind_settles_a_directory_shared_by_several_projects(tmp_path, kg_env):
    alpha, beta, shared = shared_pair(tmp_path, kg_env)
    deep = shared / "pkg" / "mod"
    deep.mkdir(parents=True)
    with pytest.raises(ProjectError) as err:
        resolve_project(directory=deep)
    assert "several projects (alpha, beta)" in str(err.value)
    assert "evo-agents kg bind" in str(err.value)

    index_before = (kg_env / "projects.json").read_text()
    assert bind(shared, "beta").name == "beta"
    assert resolve_project(directory=deep).name == "beta"
    assert resolve_project(directory=shared).name == "beta"
    assert (kg_env / "projects.json").read_text() == index_before
    assert set(read_index(kg_env)) == {"alpha", "beta"}
    assert read_bindings(kg_env) == {str(shared): {"project": "beta", "harness_root": str(beta.harness.root)}}
    assert not list(kg_env.glob("*.tmp"))


def test_bind_order_flag_env_binding_harness_index(tmp_path, kg_env, monkeypatch):
    alpha = harness(tmp_path, kg_env, "alpha", ("only-alpha",))
    harness(tmp_path, kg_env, "beta")
    inside_alpha = alpha.harness.root / "docs"
    inside_alpha.mkdir()
    repo = (tmp_path / "only-alpha").resolve()
    assert resolve_project(directory=inside_alpha).name == "alpha"
    assert resolve_project(directory=repo).name == "alpha"

    bind(alpha.harness.root, "beta")
    bind(repo, "beta")
    assert resolve_project(directory=inside_alpha).name == "beta"
    assert resolve_project(directory=repo).name == "beta"
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(inside_alpha))
    assert resolve_project().name == "beta"
    monkeypatch.setenv("EVO_KG_PROJECT", "alpha")
    assert resolve_project().name == "alpha"
    assert resolve_project("beta").name == "beta"


def test_bind_nearest_bound_ancestor_wins(tmp_path, kg_env):
    harness(tmp_path, kg_env, "alpha")
    beta = harness(tmp_path, kg_env, "beta")
    outer = tmp_path / "work"
    inner = outer / "client" / "repo"
    (inner / "src").mkdir(parents=True)
    (outer / "other").mkdir()
    bind(outer, "alpha")
    bind(inner, str(beta.harness.root))
    assert resolve_project(directory=inner / "src").name == "beta"
    assert resolve_project(directory=inner).name == "beta"
    assert resolve_project(directory=outer / "client").name == "alpha"
    assert resolve_project(directory=outer / "other").name == "alpha"

    assert unbind(inner) == str(inner.resolve())
    assert resolve_project(directory=inner / "src").name == "alpha"
    assert unbind(inner) is None


def test_bind_refuses_a_project_that_does_not_resolve(tmp_path, kg_env):
    harness(tmp_path, kg_env, "alpha")
    loose = tmp_path / "loose"
    loose.mkdir()
    with pytest.raises(ProjectError, match="unknown project 'nope'"):
        bind(loose, "nope")
    assert not (kg_env / "bound.json").exists()
    with pytest.raises(ProjectError, match="no project contains"):
        bind(loose)
    assert not (kg_env / "bound.json").exists()


def test_bind_errors_point_to_kg_bind(tmp_path, kg_env):
    harness(tmp_path, kg_env, "alpha")
    loose = tmp_path / "loose"
    loose.mkdir()
    with pytest.raises(ProjectError) as err:
        resolve_project(directory=loose)
    assert "no project contains" in str(err.value)
    assert f"evo-agents kg bind --project NAME {loose.resolve()}" in str(err.value)


def test_bind_that_no_longer_loads_is_an_error_not_a_fallback(tmp_path, kg_env):
    alpha = harness(tmp_path, kg_env, "alpha")
    beta = harness(tmp_path, kg_env, "beta")
    inside_alpha = alpha.harness.root / "docs"
    inside_alpha.mkdir()
    bind(inside_alpha, "beta")
    shutil.rmtree(beta.harness.root)
    with pytest.raises(ProjectError) as err:
        resolve_project(directory=inside_alpha)
    message = str(err.value)
    assert "is bound to project 'beta'" in message
    assert f"evo-agents kg bind --remove {inside_alpha.resolve()}" in message


def test_bind_cli_binds_lists_and_removes(tmp_path, kg_env, monkeypatch, capsys):
    alpha, beta, shared = shared_pair(tmp_path, kg_env)
    monkeypatch.chdir(shared)

    assert main(["kg", "bind"]) == 2
    assert "evo-agents kg bind" in capsys.readouterr().err
    assert main(["kg", "bind", "--project", "nope"]) == 2
    assert "unknown project 'nope'" in capsys.readouterr().err
    assert not (kg_env / "bound.json").exists()

    assert main(["kg", "bind", "--project", "alpha"]) == 0
    assert f"bound {shared}  ->  alpha" in capsys.readouterr().out
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    assert main(["kg", "bind", "--project", "beta", "--json", str(elsewhere)]) == 0
    assert json.loads(capsys.readouterr().out)["project"] == "beta"
    hub = sign_in(monkeypatch, alpha, beta)
    main(["kg", "status", "--json"])
    assert hub.asked == [("POST", "/v1/kg/alpha/tools/kg_status")]
    capsys.readouterr()

    assert main(["kg", "bind", "--list", "--json"]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert {d: e["project"] for d, e in listed.items()} == {str(shared): "alpha", str(elsewhere.resolve()): "beta"}
    assert main(["kg", "bind", "--list"]) == 0
    assert f"{shared}  ->  alpha" in capsys.readouterr().out

    assert main(["kg", "bind", "--remove", str(shared)]) == 0
    assert f"unbound {shared}" in capsys.readouterr().out
    assert main(["kg", "bind", "--remove", str(shared)]) == 1
    assert "has no binding" in capsys.readouterr().err
    assert main(["kg", "bind", "--list", "--remove", str(shared)]) == 2
    assert main(["kg", "bind", "--list", "--project", "alpha"]) == 2
    capsys.readouterr()
    assert set(read_bindings(kg_env)) == {str(elsewhere.resolve())}


def test_bind_reaches_the_mcp_server_and_no_tool_takes_a_project(tmp_path, kg_env, monkeypatch):
    alpha, beta, shared = shared_pair(tmp_path, kg_env)
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(shared))
    unbound = open_session("hub", None, "agent")
    text = unbound.call("kg_status", {})["content"][0]["text"]
    assert "evo-agents kg bind" in text

    bind(shared, "alpha")
    sign_in(monkeypatch, alpha, beta)
    session = open_session("hub", None, "agent")
    assert isinstance(session, RemoteSession) and session.project == "alpha"
    for tool in serve.TOOLS:
        assert "project" not in tool["inputSchema"].get("properties", {}), tool["name"]


REMEMBER = """
import sys
from pathlib import Path

from evo_agents.kg.project import load_project_at, remember

project = load_project_at(Path(sys.argv[1]), Path(sys.argv[2]))
for _ in range(int(sys.argv[3])):
    remember(project)
"""


def test_remember_from_processes_at_once_loses_no_project(tmp_path, kg_env):
    names = [f"p{i}" for i in range(4)]
    roots = [harness(tmp_path, tmp_path / "scratch-home", name).harness.root for name in names]
    procs = [
        subprocess.Popen([sys.executable, "-c", REMEMBER, str(root), str(kg_env), "15"], stderr=subprocess.PIPE)
        for root in roots
    ]
    errors = [proc.communicate(timeout=120)[1].decode() for proc in procs]
    assert [proc.returncode for proc in procs] == [0] * len(procs), errors
    assert set(read_index(kg_env)) == set(names)
    assert not list(kg_env.glob("*.tmp"))


def test_replace_tries_again_while_windows_refuses_it_and_raises_at_once_elsewhere(tmp_path, monkeypatch):
    real = os.replace
    refused = []

    def busy(src, dst):
        if len(refused) < 2:
            refused.append(dst)
            raise PermissionError(13, "Access is denied", str(dst))
        real(src, dst)

    monkeypatch.setattr(files.os, "replace", busy)
    monkeypatch.setattr(files.sys, "platform", "win32")
    project_module._write_json(tmp_path / "projects.json", {"a": 1})
    assert len(refused) == 2 and json.loads((tmp_path / "projects.json").read_text()) == {"a": 1}

    refused.clear()
    monkeypatch.setattr(files.sys, "platform", "linux")
    with pytest.raises(PermissionError):
        project_module._write_json(tmp_path / "projects.json", {"a": 2})
    assert len(refused) == 1


def rename_in_manifest(project, new_name):
    path = project.harness.root / "knowledge.yaml"
    path.write_text(path.read_text().replace(f"project: {project.name}", f"project: {new_name}"))


def stale_beta(tmp_path, home):
    alpha = harness(tmp_path, home, "alpha")
    beta = harness(tmp_path, home, "beta")
    bound = tmp_path / "bound"
    bound.mkdir()
    bind(bound, "beta", home)
    rename_in_manifest(beta, "alpha")
    return alpha, beta, bound


def test_stale_index_name_never_returns_another_project_by_name(tmp_path, kg_env, monkeypatch):
    stale_beta(tmp_path, kg_env)
    index_before = (kg_env / "projects.json").read_text()
    with pytest.raises(ProjectError) as err:
        resolve_project("beta", home=kg_env)
    assert "unknown project 'beta'" in str(err.value)
    monkeypatch.setenv("EVO_KG_PROJECT", "beta")
    with pytest.raises(ProjectError):
        resolve_project(home=kg_env)
    assert (kg_env / "projects.json").read_text() == index_before


def test_stale_index_name_never_returns_another_project_for_a_binding(tmp_path, kg_env):
    _, _, bound = stale_beta(tmp_path, kg_env)
    with pytest.raises(ProjectError) as err:
        resolve_project(directory=bound, home=kg_env)
    assert "is bound to project 'beta'" in str(err.value)


def test_stale_index_name_falls_through_to_the_registry(tmp_path, kg_env, monkeypatch):
    alpha, beta, _ = stale_beta(tmp_path, kg_env)
    gamma = harness(tmp_path, kg_env, "gamma")
    rename_in_manifest(gamma, "beta")
    monkeypatch.setattr("evo_agents.harness.REGISTRY_PATHS", ())
    monkeypatch.setattr(project_module, "registered_harnesses", lambda: [{"root": str(gamma.harness.root)}])
    assert resolve_project("beta", home=kg_env).harness.root == gamma.harness.root
    assert resolve_project("alpha", home=kg_env).harness.root == alpha.harness.root


def test_matching_index_entry_still_resolves_by_name(tmp_path, kg_env):
    beta = harness(tmp_path, kg_env, "beta")
    assert resolve_project("beta", home=kg_env).harness.root == beta.harness.root
