"""The worker's PreToolUse hook of networks (``evo_agents.worker.guards.networks``): a run does not bring a VPN, an
interface or a route of the worker's machine up or down, and still reads them."""

from __future__ import annotations

import asyncio

import pytest

from evo_agents.worker.guards import networks

CHANGES = [
    "openvpn --config /etc/openvpn/lumen.ovpn",
    "sudo openvpn --config lumen.ovpn --daemon",
    "sudo wg-quick down wg0",
    "wg-quick up lumen",
    "sudo -u root wg-quick up lumen",
    "wg set wg0 peer abc= endpoint 10.20.0.1:51820",
    'bash -c "nmcli connection up lumen-vpn"',
    "nmcli con down lumen-vpn",
    "nmcli c up lumen-vpn",
    "nmcli device disconnect wlan0",
    "nmcli networking off",
    "nmcli radio wifi off",
    "ip link set eth0 down",
    "sudo ip route add 10.20.0.0/16 via 192.0.2.1",
    "ip route del default",
    "ip -4 addr add 10.20.0.9/24 dev eth0",
    "ip r replace default via 192.0.2.1",
    "ip rule add from 10.20.0.0/16 table 100",
    "sudo ifconfig eth0 down",
    "ifdown eth0",
    "route add -net 10.20.0.0/16 gw 192.0.2.1",
    "sudo systemctl restart openvpn@lumen",
    "systemctl stop wg-quick@wg0",
    "sudo systemctl stop NetworkManager",
    "systemctl restart tailscaled.service",
    "service openvpn restart",
    "sudo pkill openvpn",
    "killall wireguard-go",
    "warp-cli disconnect",
    "warp-cli connect",
    "tailscale down",
    "zerotier-cli leave 8056c2e21c000001",
    "networksetup -setnetworkserviceenabled Wi-Fi off",
    "networksetup -setv4off Ethernet",
    "scutil --nc stop lumen",
    "scutil --nc start lumen",
    "openconnect vpn.lumenops.example",
    "timeout 30 sudo wg-quick down wg0",
    "cd /tmp && sudo wg-quick down wg0",
    "echo ok; sh -c 'ip link set wg0 down'",
    "env DEBUG=1 sudo ip route flush table main",
    "sudo bash -c 'systemctl restart openvpn-client@lumen'",
]
READS = [
    "ip addr",
    "ip a",
    "ip -br addr show",
    "ip route show",
    "ip route get 10.20.0.5",
    "ip link show wg0",
    "ip rule list",
    "ping -c1 git.northwind.test",
    "curl -sS https://lumenops.example/health",
    "nc -z 10.20.0.5 5432",
    "nc -zv lumen-db.lumenops.example 5432",
    "ssh deploy@lumen-db",
    "sudo wg show",
    "wg",
    "nmcli connection show",
    "nmcli c show --active",
    "nmcli device status",
    "systemctl status openvpn@lumen",
    "systemctl is-active wg-quick@wg0",
    "systemctl restart nginx",
    "ifconfig",
    "ifconfig eth0",
    "route -n",
    "warp-cli status",
    "tailscale status",
    "scutil --nc list",
    "networksetup -listallnetworkservices",
    "ipsec status",
    "traceroute 10.20.0.5",
    "dig lumen-db.lumenops.example",
    "grep openvpn /var/log/syslog",
    "echo 'wg-quick down wg0 is what a run must not do'",
    "pkill -f pytest",
    "git commit -m 'route add for the api'",
]


@pytest.mark.parametrize("command", CHANGES)
def test_refuses_network_changes(command):
    recorded = []
    guard = networks.NetworkGuard(record=lambda text, body: recorded.append((text, body)), run_id=7)
    why = guard.check("Bash", {"command": command})
    assert why is not None, command
    assert "worker wait --reason TEXT --network NAME" in why
    assert recorded and recorded[0][1]["verdict"] == "refused" and recorded[0][1]["run"] == 7


@pytest.mark.parametrize("command", READS)
def test_allows_network_reads(command):
    recorded = []
    guard = networks.NetworkGuard(record=lambda text, body: recorded.append((text, body)))
    assert guard.check("Bash", {"command": command}) is None, command
    assert recorded == []


def test_reads_only_bash_and_hooks_the_sdk():
    guard = networks.NetworkGuard()
    assert guard.check("Read", {"file_path": "/etc/openvpn/lumen.ovpn"}) is None
    assert guard.check("Bash", None) is None
    assert networks.claude_network_hook(None) is None
    hook = networks.claude_network_hook(guard)
    denied = asyncio.run(hook({"tool_name": "Bash", "tool_input": {"command": "wg-quick down wg0"}}, None, None))
    assert denied["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert asyncio.run(hook({"tool_name": "Bash", "tool_input": {"command": "ip addr"}}, None, None)) == {}


def test_every_run_gets_the_hook():
    from types import SimpleNamespace

    from evo_agents.worker.runtimes import profiles

    notes = []
    run = SimpleNamespace(id=9, spec={"kind": "task"}, note=lambda text, **body: notes.append(body))
    guard = networks.for_run(run)
    assert guard.check("Bash", {"command": "sudo wg-quick down wg0"}) is not None
    assert notes[0]["network_guard"]["run"] == 9
    hooks = profiles.claude_hooks(None, None, None, None, guard)["PreToolUse"][0].hooks
    assert len(hooks) == 1 and hooks[0].__name__ == "network_guard"
    assert profiles.claude_hooks(None, None) is None


def test_the_run_prompts_say_to_wait_for_the_network():
    from evo_agents.hub.runs import prompts

    rule = prompts.NETWORK_RULE.format(step=" --step KEY")
    assert "evo-agents worker wait --reason TEXT --network NAME --step KEY" in rule
    assert "{" not in prompts.NETWORK_RULE.format(step="")
