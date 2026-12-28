from __future__ import annotations

import json
from pathlib import Path

import pytest

from evo_agents.hub.claude.plugins import PLUGIN_CACHE_DIR, plugin_on, plugins_dir, session_has

KEY = "evo-kg@evo-agents"
VERSION = Path("cache") / "evo-agents" / "evo-kg" / "1.0.0"


def layout(root: Path, installed: bool, enabled: bool, *, cache: Path | None = None):
    config = root / "claude"
    config.mkdir(parents=True)
    plugins = cache or config / "plugins"
    (plugins / VERSION).mkdir(parents=True)
    records = {KEY: [{"scope": "user"}]} if installed else {}
    (plugins / "installed_plugins.json").write_text(json.dumps({"version": 2, "plugins": records}))
    (config / "settings.json").write_text(json.dumps({"enabledPlugins": {KEY: enabled}}))
    project = root / "work"
    (project / ".claude").mkdir(parents=True)
    session = {
        "CLAUDE_CONFIG_DIR": str(config),
        "CLAUDE_PLUGIN_ROOT": str(plugins / VERSION),
        "CLAUDE_PROJECT_DIR": str(project),
    }
    return session, plugins


@pytest.mark.parametrize("custom", [False, True])
@pytest.mark.parametrize("installed", [False, True])
@pytest.mark.parametrize("enabled", [False, True])
def test_the_session_has_a_plugin_only_when_it_is_installed_and_on_in_the_directory_claude_code_uses(
    tmp_path, custom, installed, enabled
):
    session, plugins = layout(tmp_path, installed, enabled, cache=tmp_path / "elsewhere" if custom else None)
    if custom:
        session[PLUGIN_CACHE_DIR] = str(plugins)
    assert plugins_dir(session) == plugins
    assert session_has("evo-kg", session) is (installed and enabled)
    assert plugin_on("evo-kg", session) is (installed and enabled)


def test_a_cache_directory_is_used_as_it_is_and_the_default_records_are_not_merged_in(tmp_path):
    session, plugins = layout(tmp_path, installed=True, enabled=True)
    other = tmp_path / "other"
    other.mkdir()
    (other / "installed_plugins.json").write_text(json.dumps({"plugins": {}}))
    session[PLUGIN_CACHE_DIR] = str(other)
    assert not plugin_on("evo-kg", session)
    assert not session_has("evo-kg", session)
    (other / "plugins").mkdir()
    (other / "plugins" / "installed_plugins.json").write_text((plugins / "installed_plugins.json").read_text())
    assert not plugin_on("evo-kg", session)


def test_a_session_root_under_the_default_directory_does_not_count_when_the_cache_directory_is_elsewhere(tmp_path):
    session, _ = layout(tmp_path / "a", installed=True, enabled=True)
    _, cache = layout(tmp_path / "b", installed=True, enabled=True)
    session[PLUGIN_CACHE_DIR] = str(cache)
    assert plugin_on("evo-kg", session)
    assert not session_has("evo-kg", session)
    session["CLAUDE_PLUGIN_ROOT"] = str(cache / VERSION)
    assert session_has("evo-kg", session)
    session["CLAUDE_PLUGIN_ROOT"] = str(tmp_path)
    assert not session_has("evo-kg", session)
    del session["CLAUDE_PLUGIN_ROOT"]
    assert not session_has("evo-kg", session)


@pytest.mark.parametrize("value", ["", "   "])
def test_an_empty_cache_directory_keeps_the_default(tmp_path, value):
    session, _ = layout(tmp_path, installed=True, enabled=True)
    session[PLUGIN_CACHE_DIR] = value
    assert plugins_dir(session) == Path(session["CLAUDE_CONFIG_DIR"]) / "plugins"
    assert session_has("evo-kg", session)


def test_a_relative_cache_directory_is_not_guessed(tmp_path, monkeypatch):
    session, plugins = layout(tmp_path, installed=True, enabled=True)
    monkeypatch.chdir(plugins.parent)
    session[PLUGIN_CACHE_DIR] = "plugins"
    assert plugins_dir(session) is None
    assert not plugin_on("evo-kg", session)
    assert not session_has("evo-kg", session)


def test_a_cache_directory_with_a_tilde_is_the_one_of_the_home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    session, _ = layout(tmp_path, installed=True, enabled=True, cache=tmp_path / "home" / "pc")
    session[PLUGIN_CACHE_DIR] = "~/pc"
    assert plugins_dir(session) == tmp_path / "home" / "pc"
    assert session_has("evo-kg", session)


def test_a_symlinked_cache_directory_matches_the_resolved_session_root(tmp_path):
    session, plugins = layout(tmp_path, installed=True, enabled=True, cache=tmp_path / "real")
    link = tmp_path / "link"
    link.symlink_to(plugins)
    session[PLUGIN_CACHE_DIR] = str(link)
    assert session_has("evo-kg", session)
    session["CLAUDE_PLUGIN_ROOT"] = str(link / VERSION)
    assert session_has("evo-kg", session)


def test_a_cache_directory_that_cannot_be_read_counts_as_not_installed(tmp_path):
    session, plugins = layout(tmp_path, installed=True, enabled=True, cache=tmp_path / "real")
    session[PLUGIN_CACHE_DIR] = str(plugins)
    (plugins / "installed_plugins.json").write_text("{not json")
    assert not plugin_on("evo-kg", session)
    (plugins / "installed_plugins.json").unlink()
    (plugins / "installed_plugins.json").mkdir()
    assert not plugin_on("evo-kg", session)
    session[PLUGIN_CACHE_DIR] = str(tmp_path / "missing")
    assert not session_has("evo-kg", session)


def test_the_process_environment_is_read_when_none_is_given(tmp_path, monkeypatch):
    session, plugins = layout(tmp_path, installed=True, enabled=True, cache=tmp_path / "real")
    for name, value in {**session, PLUGIN_CACHE_DIR: str(plugins)}.items():
        monkeypatch.setenv(name, value)
    assert session_has("evo-kg")


def test_an_unresolvable_cache_directory_disables_plugins_even_with_default_records(tmp_path, monkeypatch):
    session, _ = layout(tmp_path, installed=True, enabled=True)

    real_expanduser = Path.expanduser

    def expanduser(self):
        if str(self).startswith("~"):
            raise RuntimeError("Could not determine home directory.")
        return real_expanduser(self)

    monkeypatch.setattr(Path, "expanduser", expanduser)
    session[PLUGIN_CACHE_DIR] = "~evo-no-such-user/plugins"
    assert plugins_dir(session) is None
    assert not session_has("evo-kg", session)
    assert not plugin_on("evo-kg", session)


def test_without_a_home_no_plugin_is_found_and_nothing_raises(tmp_path, monkeypatch):
    session, _ = layout(tmp_path, installed=True, enabled=True)
    del session["CLAUDE_CONFIG_DIR"]
    monkeypatch.delenv("HOME", raising=False)

    def no_home():
        raise RuntimeError("Could not determine home directory.")

    monkeypatch.setattr(Path, "home", staticmethod(no_home))
    session[PLUGIN_CACHE_DIR] = "~evo-no-such-user/plugins"
    assert plugins_dir(session) is None
    assert not plugin_on("evo-kg", session)
    assert not session_has("evo-kg", session)
    del session[PLUGIN_CACHE_DIR]
    assert plugins_dir(session) is None
    assert not plugin_on("evo-kg", session)
    assert not session_has("evo-kg", session)
