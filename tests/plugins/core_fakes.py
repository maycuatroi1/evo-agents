"""Core plugins from outside evo-agents, as distributions: the tests of ``evo_agents.plugins.core_install`` install them
in a directory on the path (``write_dist``), and the test of the hub's image installs one from a wheel
(``plugin_wheel``)."""

from __future__ import annotations

from pathlib import Path

from evo_agents.plugins.core import ENTRY_POINT_GROUP
from tests.plugins.backends import make_wheel

GOOD = '''"""A core plugin of tests.plugins.core_fakes: {marker}"""

MANIFEST = {{
    "id": "{plugin}",
    "version": "{version}",
    "publisher": "lumen",
    "tier": "core",
    "engines": {{"evo-agents": ">=0.16"}},
    "plugin_api": 1,
    "contributes": {{"kg_connectors": [{{"name": "{plugin}", "python": "{module}:records"}}]}},
}}


def records(context):
    return []
'''

WRONG_API = '''"""A core plugin of tests.plugins.core_fakes that needs another core plugin API."""


def manifest():
    from evo_agents.hub.server.core_plugin_api import API_VERSION, require

    require(API_VERSION[0] + 1, 0)
    manifest = {{"id": "{plugin}", "version": "{version}", "publisher": "lumen", "tier": "core", "plugin_api": 1}}
    return {{**manifest, "engines": {{"evo-agents": ">=0.16"}}}}
'''

ISOLATED = """MANIFEST = {{"id": "{plugin}", "version": "{version}", "publisher": "lumen", "tier": "isolated",
            "engines": {{"evo-agents": ">=0.16"}}, "plugin_api": 1}}
"""
TOO_NEW = """MANIFEST = {{"id": "{plugin}", "version": "{version}", "publisher": "lumen", "tier": "core",
            "engines": {{"evo-agents": ">=99"}}, "plugin_api": 1}}
"""
NOT_A_MANIFEST = """MANIFEST = ["{plugin}"]
"""
BROKEN_IMPORT = """import lumen_dependency_nobody_installed  # noqa: F401

MANIFEST = {{}}
"""


def source(template: str, plugin: str, module: str, version: str = "1.0.0", marker: str = "") -> str:
    return template.format(plugin=plugin, module=module, version=version, marker=marker)


def _attribute(template: str) -> str:
    return "manifest" if template is WRONG_API else "MANIFEST"


def entry_points_txt(entry_point: str, module: str, attribute: str) -> str:
    return f"[{ENTRY_POINT_GROUP}]\n{entry_point} = {module}:{attribute}\n"


def write_dist(
    directory: Path,
    name: str,
    template: str,
    *,
    module: str,
    entry_point: str | None = None,
    plugin: str | None = None,
    version: str = "1.0.0",
) -> None:
    (directory / f"{module}.py").write_text(source(template, plugin or name, module, version))
    info = directory / f"{name.replace('-', '_')}-{version}.dist-info"
    info.mkdir()
    (info / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n")
    (info / "entry_points.txt").write_text(entry_points_txt(entry_point or name, module, _attribute(template)))


def plugin_wheel(
    directory: Path, name: str, version: str, module: str, marker: str = "", template: str = GOOD
) -> tuple[Path, str]:
    dist = f"{name.replace('-', '_')}-{version}"
    files = {
        f"{module}.py": source(template, name, module, version, marker),
        f"{dist}.dist-info/entry_points.txt": entry_points_txt(name, module, _attribute(template)),
    }
    return make_wheel(directory, name, version, files)
