"""Plugins the tests build: a manifest, a plugin directory and its bundle, Ed25519 keys of a publisher, and a stand-in
for Sigstore that says what a certificate would."""

from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path

from evo_agents.plugins.bundle import Bundle, pack
from evo_agents.plugins.signing import GITHUB_ISSUER, SignatureError, SigstoreClaims, sign_ed25519

PUBLISHER = "acme"
REPOSITORY = "acme/evo-plugin-sandbox"
WORKFLOW = f"{REPOSITORY}/.github/workflows/release.yml"
SIGNER = f"https://github.com/{WORKFLOW}@refs/heads/main"
SEED = bytes(range(32))
OTHER_SEED = bytes(range(1, 33))


def manifest(**changes) -> dict:
    data = {
        "id": "sandbox",
        "version": "1.0.0",
        "publisher": PUBLISHER,
        "name": "Sandbox",
        "description": "A plugin the tests publish",
        "engines": {"evo-agents": ">=0.16"},
        "plugin_api": 1,
        "permissions": ["runs:read", "chats:write"],
        "config": {
            "type": "object",
            "properties": {"greeting": {"type": "string", "title": "Greeting"}, "token": {"x-secret": True}},
            "required": ["greeting"],
        },
        "contributes": {"routes": [{"name": "hello", "title": "Hello"}], "jobs": [{"name": "tick"}]},
    }
    data.update(changes)
    return {key: value for key, value in data.items() if value is not None}


def write_plugin(directory: Path, data: dict | None = None, files: dict[str, str] | None = None) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    text = json.dumps(manifest() if data is None else data, indent=2)
    (directory / "evo-plugin.json").write_text(text, encoding="utf-8")
    for path, content in (files or {"web/index.html": "<p>hello</p>\n"}).items():
        (directory / path).parent.mkdir(parents=True, exist_ok=True)
        (directory / path).write_text(content, encoding="utf-8")
    return directory


def bundle_of(base: Path, **changes) -> Bundle:
    data = manifest(**changes)
    return pack(write_plugin(base / f"{data['id']}-{data['version']}", data))


def pack_files(name: str = "reviewer", *, top: str | None = None) -> dict[str, str]:
    base = f"packs/{name}/" if top is None else top
    mcp = {
        "mcpServers": {
            "lint": {"command": "${CLAUDE_PLUGIN_ROOT}/bin/lint", "args": ["--fast"], "env": {"MODE": "strict"}},
            "docs": {"type": "http", "url": "https://docs.example.test/mcp", "headers": {"X-Team": "acme"}},
        }
    }
    files = {
        "skills/review/SKILL.md": "---\nname: review\ndescription: >\n  Review a diff\n  for bugs\n---\nRead it.\n",
        "skills/review/checklist.md": "- tests\n",
        "agents/critic.md": "---\nname: critic\ndescription: A second look\n---\nBe terse.\n",
        "hooks/hooks.json": json.dumps({"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "true"}]}]}}),
        ".mcp.json": json.dumps(mcp),
        "INSTRUCTIONS.md": "Cite the line you review.\n",
        "bin/lint": "#!/bin/sh\nexit 0\n",
    }
    return {base + path: text for path, text in files.items()}


def public_key(seed: bytes = SEED) -> str:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

    raw = Ed25519PrivateKey.from_private_bytes(seed).public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    return base64.b64encode(raw).decode()


def ed25519_publishers(seed: bytes = SEED, publisher: str = PUBLISHER) -> str:
    return f"{publisher}=ed25519:{public_key(seed)}"


def ed25519_signature(data: bytes, seed: bytes = SEED) -> dict:
    return sign_ed25519(data, seed)


def sigstore_signature(data: bytes, *, identity: str = SIGNER, issuer: str = GITHUB_ISSUER, valid: bool = True) -> dict:
    fake = {"fake": True, "issuer": issuer, "identity": identity, "valid": valid}
    return {"kind": "sigstore", "sha256": hashlib.sha256(data).hexdigest(), "bundle": fake}


class FakeSigstore:
    def __init__(self):
        self.calls = 0

    def __call__(self, data: bytes, bundle: dict) -> SigstoreClaims:
        self.calls += 1
        if not bundle.get("valid"):
            raise SignatureError("invalid", "the Sigstore signature does not verify: Signature is invalid for input")
        return SigstoreClaims(bundle.get("issuer"), (bundle["identity"],))
