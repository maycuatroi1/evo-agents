"""The PreToolUse hook that keeps a run's agent from changing the networks of the worker's machine."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import PurePosixPath

from evo_agents.worker.guards.command_classes import SHELLS, shell_script, simple_commands, without_heredocs

MAX_WHAT = 160
VPN_UNITS = re.compile(
    r"^(openvpn|openvpn3|wg-quick|wireguard|networkmanager|network-manager|strongswan|strongswan-starter|ipsec|"
    r"warp-svc|tailscaled|zerotier-one|openconnect|xl2tpd|systemd-networkd|systemd-resolved|networking|vpnc|"
    r"forticlient|globalprotect|pritunl|nordvpnd|expressvpn|mullvad-daemon|.*vpn.*)([@.].*)?$",
    re.I,
)
VPN_PROCESSES = re.compile(
    r"^(openvpn|openvpn3|openconnect|vpnc|wg-quick|wireguard-go|warp-svc|tailscaled|zerotier-one|charon|pppd|"
    r"networkmanager|.*vpn.*)$",
    re.I,
)
UNIT_ACTIONS = frozenset({"stop", "start", "restart", "reload", "try-restart", "reload-or-restart", "kill", "disable"})
UNIT_ACTIONS |= {"mask", "isolate", "enable", "condrestart", "force-reload"}
IP_OBJECTS = ("link", "address", "addr", "route", "rule", "neighbour", "neighbor", "tunnel", "tuntap", "xfrm")
IP_WRITES = frozenset({"add", "del", "delete", "set", "change", "chg", "replace", "flush", "append", "prepend"})
IP_WRITES |= {"up", "down", "save", "restore"}
NMCLI_CONNECTION_WRITES = frozenset({"up", "down", "add", "modify", "mod", "delete", "del", "reload", "import"})
NMCLI_CONNECTION_WRITES |= {"edit", "clone", "load"}
NMCLI_DEVICE_WRITES = frozenset({"connect", "disconnect", "set", "modify", "mod", "delete", "del", "reapply", "up"})
NMCLI_DEVICE_WRITES |= {"down"}
SUBCOMMAND_WRITES = {
    "wg-quick": frozenset({"up", "down", "save"}),
    "wg": frozenset({"set", "setconf", "addconf", "syncconf"}),
    "warp-cli": frozenset({"connect", "disconnect", "mode", "delete", "set-mode", "tunnel"}),
    "tailscale": frozenset({"up", "down", "set", "switch", "logout", "login"}),
    "zerotier-cli": frozenset({"join", "leave"}),
    "openvpn3": frozenset({"session-start", "session-manage", "session-acl"}),
    "route": frozenset({"add", "del", "delete", "change", "flush"}),
}
ALWAYS = frozenset({"openvpn", "openconnect", "vpnc", "vpnc-connect", "vpnc-disconnect", "pon", "poff"})
ALWAYS |= {"ifup", "ifdown", "nordvpn", "expressvpn", "mullvad", "protonvpn", "pritunl-client"}
IPSEC_READS = frozenset({"status", "statusall", "version", "--help", "--version", "listall", "list"})
SCUTIL_WRITES = frozenset({"start", "stop", "select", "enablepreference", "disablepreference"})
NETWORKSETUP_WRITES = frozenset(
    {
        "-connectpppoeservice",
        "-disconnectpppoeservice",
        "-createnetworkservice",
        "-removenetworkservice",
        "-duplicatenetworkservice",
        "-renamenetworkservice",
        "-ordernetworkservices",
        "-createlocation",
        "-deletelocation",
        "-switchtolocation",
        "-detectnewhardware",
    }
)
SUDO_OPTIONS = re.compile(r"\b(sudo|doas)((\s+-[ugpCDhrRtT]\s+[^\s;&|]+)|(\s+--?[A-Za-z][\w=-]*))+")
WRAPPERS = frozenset({"timeout", "setsid", "stdbuf", "ionice", "chrt", "taskset", "flock", "unbuffer", "sudo", "doas"})
WRAPPERS |= {"env", "nohup", "nice", "exec", "command", "time"}
READ_OPTIONS = frozenset({"--version", "-V", "--help", "-h", "help"})
REFUSAL = (
    "This run would change the networks of the worker's machine ({what}). The worker is shared: other runs and the "
    "hub's placement rely on the networks it reaches, and no run brings a VPN, an interface or a route up or down. "
    "When a host of a network of the project is unreachable from here, wait with `evo-agents worker wait --reason "
    "TEXT --network NAME` (NAME as `evo-agents hub project network list` names it, and --step KEY when the run has a "
    "plan), then end your turn: the run parks, holds no worker, and goes on on this worker once it reaches NAME "
    "again, or on another node that reaches it after an hour. Reads such as `ip addr`, `ip route show`, `ping`, "
    "`nc -z` and `ssh` still run."
)


def _what(words: list[str]) -> str:
    text = " ".join(words)
    return text if len(text) <= MAX_WHAT else text[: MAX_WHAT - 3] + "..."


def _args(words: list[str]) -> list[str]:
    return [word for word in words[1:] if not word.startswith("-")]


def _prefix(word: str, names, shortest: int = 1) -> bool:
    return len(word) >= shortest and any(name.startswith(word) for name in names)


def _ip(words: list[str]) -> bool:
    rest = _args(words)
    if len(rest) < 2 or not _prefix(rest[0], IP_OBJECTS):
        return False
    return rest[1] in IP_WRITES


def _nmcli(words: list[str]) -> bool:
    rest = _args(words)
    if len(rest) < 2:
        return False
    head, action = rest[0], rest[1]
    if _prefix(head, ("connection",)):
        return action in NMCLI_CONNECTION_WRITES
    if _prefix(head, ("device",)):
        return action in NMCLI_DEVICE_WRITES
    if _prefix(head, ("networking",), 2):
        return action in ("on", "off")
    if _prefix(head, ("radio",)):
        return rest[-1] in ("on", "off")
    return False


def _ifconfig(words: list[str]) -> bool:
    rest = words[1:]
    if len(rest) < 2 or rest[0].startswith("-"):
        return False
    return any(word in ("up", "down", "add", "del", "delete", "netmask", "inet", "inet6", "mtu") for word in rest[1:])


def _units(words: list[str], action_first: bool) -> bool:
    rest = _args(words)
    if action_first:
        if not rest or rest[0] not in UNIT_ACTIONS:
            return False
        return any(VPN_UNITS.match(unit) for unit in rest[1:])
    return len(rest) >= 2 and rest[1] in UNIT_ACTIONS and VPN_UNITS.match(rest[0]) is not None


def _kill(name: str, words: list[str]) -> bool:
    if name == "kill":
        return False
    return any(VPN_PROCESSES.match(PurePosixPath(word).name) for word in _args(words))


def _unwrapped(words: list[str]) -> list[str]:
    while words and PurePosixPath(words[0]).name in WRAPPERS:
        rest = words[1:]
        while rest and (rest[0].startswith("-") or rest[0][:1].isdigit() or "=" in rest[0]):
            rest = rest[1:]
        words = rest
    return words


def _changes(words: list[str]) -> bool:
    name = PurePosixPath(words[0]).name
    if any(word in READ_OPTIONS for word in words[1:2]):
        return False
    if name in ALWAYS:
        return True
    if name in SUBCOMMAND_WRITES:
        rest = _args(words)
        return bool(rest) and rest[0] in SUBCOMMAND_WRITES[name]
    if name == "ip":
        return _ip(words)
    if name == "nmcli":
        return _nmcli(words)
    if name == "ifconfig":
        return _ifconfig(words)
    if name == "systemctl":
        return _units(words, action_first=True)
    if name == "service":
        return _units(words, action_first=False)
    if name in ("kill", "pkill", "killall"):
        return _kill(name, words)
    if name in ("ipsec", "strongswan"):
        rest = words[1:]
        return bool(rest) and rest[0] not in IPSEC_READS
    if name == "networksetup":
        return any(word.startswith("-set") or word in NETWORKSETUP_WRITES for word in words[1:])
    if name == "scutil":
        return "--nc" in words and any(word in SCUTIL_WRITES for word in words[words.index("--nc") + 1 :])
    return False


def changes(command: str, depth: int = 0) -> str | None:
    for found in simple_commands(SUDO_OPTIONS.sub(r"\1", command)):
        words = _unwrapped(found)
        if not words:
            continue
        name = PurePosixPath(words[0]).name
        if name in SHELLS and depth < 3:
            script = shell_script(words)
            found = changes(script, depth + 1) if script else None
            if found:
                return found
            continue
        if _changes(words):
            return _what(words)
    return None


@dataclass
class NetworkGuard:
    record: Callable[[str, dict], None] = field(default=lambda text, body: None)
    run_id: int | None = None

    def refused(self, tool_name: str, tool_input) -> str | None:
        given = tool_input if isinstance(tool_input, Mapping) else {}
        if tool_name != "Bash" or not isinstance(given.get("command"), str):
            return None
        return changes(without_heredocs(given["command"]))

    def check(self, tool_name: str, tool_input) -> str | None:
        try:
            what = self.refused(tool_name, tool_input)
        except Exception:
            return None
        if what is None:
            return None
        self.record(
            f"Refused {tool_name}: the run would change the worker's networks ({what})",
            {"tool": tool_name, "what": what, "verdict": "refused", "run": self.run_id},
        )
        return REFUSAL.format(what=what)


def claude_network_hook(guard: NetworkGuard | None):
    if guard is None:
        return None

    async def network_guard(data, tool_use_id, context) -> dict:
        why = guard.check(str(data.get("tool_name") or ""), data.get("tool_input"))
        if why is None:
            return {}
        decision = {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": why}
        return {"hookSpecificOutput": decision}

    return network_guard


def for_run(run) -> NetworkGuard:
    return NetworkGuard(record=lambda text, body: run.note(text, network_guard=body), run_id=run.id)
