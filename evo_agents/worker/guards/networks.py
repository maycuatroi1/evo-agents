"""The worker's PreToolUse hook of networks: the agent of a run does not change the networks of the worker's machine.

A worker is shared: the runs it holds and the hub's placement rely on the networks its daemon reaches (plan
workers-know-their-networks, the label net=<name>).
A run whose worker does not reach a host of a network of the project waits with ``evo-agents worker wait --network
NAME`` (``evo_agents.hub.server.runs.routes.run_waits``): the run parks and goes on when the worker reaches it again,
or on another node that reaches it after an hour.

``NetworkGuard`` refuses, in every run, a Bash command that brings a VPN, an interface or a route up or down
(``changes``):

- a VPN client that connects or disconnects: ``openvpn``, ``openvpn3 session-start|session-manage``, ``openconnect``,
  ``vpnc``, ``vpnc-disconnect``, ``pon``, ``poff``, ``wg-quick up|down``, ``wg set|setconf|addconf|syncconf``,
  ``warp-cli connect|disconnect|mode|delete``, ``tailscale up|down|set|switch|logout``, ``zerotier-cli join|leave``,
  ``ipsec`` and ``strongswan`` other than ``status``;
- ``nmcli connection up|down|add|modify|delete|reload|import``, ``nmcli device connect|disconnect|set|modify|delete|
  reapply``, ``nmcli networking on|off``, ``nmcli radio ... on|off``;
- ``ip link|address|route|rule`` with ``add``, ``del``, ``set``, ``change``, ``replace``, ``flush`` and the like;
  ``ifconfig IFACE up|down`` or with an address, ``ifup``, ``ifdown``, ``route add|del``;
- ``systemctl`` (or ``service``) ``stop``, ``start``, ``restart`` and the like of a unit of VPN_UNITS, and ``kill``,
  ``pkill`` or ``killall`` of a process of VPN_PROCESSES;
- ``networksetup -set...`` and its other writes, ``scutil --nc start|stop|select`` (macOS).

The words before the program (``sudo`` and its options, ``env``, ``timeout``, assignments) are skipped, and the script of ``bash -c`` is read in
turn, as ``guards.command_classes`` reads them. Reads still run: ``ip addr``, ``ip route show``, ``wg show``,
``nmcli connection show``, ``systemctl status``, ``ping``, ``curl``, ``nc -z``, ``ssh``. The refusal points to
``worker wait --network``. Like ``guards.waits``, this is a second layer, never the boundary: a script written to a
file first or a call under another name gets past it, so the run's prompt says the same
(``evo_agents.hub.runs.prompts.NETWORK_RULE``).

Standard library only.
"""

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
SUBCOMMAND_WRITES = {  # a VPN client, and the subcommands of it that connect, disconnect or reconfigure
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
    """The words after the program that are not options."""
    return [word for word in words[1:] if not word.startswith("-")]


def _prefix(word: str, names, shortest: int = 1) -> bool:
    """Whether ``word`` names one of ``names`` as ip and nmcli read an abbreviation of it."""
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
    """``systemctl ACTION UNIT...`` (``action_first``) or ``service UNIT ACTION``: an action of UNIT_ACTIONS on a unit
    of VPN_UNITS."""
    rest = _args(words)
    if action_first:
        if not rest or rest[0] not in UNIT_ACTIONS:
            return False
        return any(VPN_UNITS.match(unit) for unit in rest[1:])
    return len(rest) >= 2 and rest[1] in UNIT_ACTIONS and VPN_UNITS.match(rest[0]) is not None


def _kill(name: str, words: list[str]) -> bool:
    if name == "kill":
        return False  # by process id: nothing to read
    return any(VPN_PROCESSES.match(PurePosixPath(word).name) for word in _args(words))


def _unwrapped(words: list[str]) -> list[str]:
    """``words`` without a wrapper of WRAPPERS and its options and arguments before the program, such as ``timeout
    30``."""
    while words and PurePosixPath(words[0]).name in WRAPPERS:
        rest = words[1:]
        while rest and (rest[0].startswith("-") or rest[0][:1].isdigit() or "=" in rest[0]):
            rest = rest[1:]
        words = rest
    return words


def _changes(words: list[str]) -> bool:
    """Whether the simple command ``words`` changes the networks of the machine (the module's rules)."""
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
    """What in the Bash ``command`` changes the networks of the machine, as words of it; None when nothing does."""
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
    """The hook of networks of one run (module docstring), and how it records a refusal (``record``, a text and a
    body)."""

    record: Callable[[str, dict], None] = field(default=lambda text, body: None)
    run_id: int | None = None

    def refused(self, tool_name: str, tool_input) -> str | None:
        """What in the call of ``tool_name`` changes the machine's networks; None when nothing does."""
        given = tool_input if isinstance(tool_input, Mapping) else {}
        if tool_name != "Bash" or not isinstance(given.get("command"), str):
            return None
        return changes(without_heredocs(given["command"]))

    def check(self, tool_name: str, tool_input) -> str | None:
        """Why the call is refused, recorded as an event of the run; None when it goes through. A command the guard
        cannot read goes through: the guard is a second layer, not the boundary."""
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
    """The PreToolUse callback of the Claude Agent SDK for ``guard``, or None without one."""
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
    """The hook of networks of a run of the daemon (``runner.context.Run``), whatever its kind."""
    return NetworkGuard(record=lambda text, body: run.note(text, network_guard=body), run_id=run.id)
