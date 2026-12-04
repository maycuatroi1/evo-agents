"""The daemon's probes of the networks of its projects (``worker.daemon.networks``, plan workers-know-their-networks),
what its heartbeat reports of them, and how `worker list` and the hub's worker show a red one."""

from __future__ import annotations

import asyncio
import socket
from datetime import UTC, datetime, timedelta

import pytest

pytest.importorskip("sqlalchemy", reason="needs the hub-server extra, evo-ak[hub-server]")

from evo_agents.hub.server.workers.service.views import red_networks
from evo_agents.worker.daemon import networks
from evo_agents.worker.daemon.networks import NetworkProbes
from evo_agents.worker.worker_lines import describe


def _closed_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


async def _listener(received: list[bytes]):
    """A server on 127.0.0.1 that keeps what each connection sent until it closed."""

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        received.append(await reader.read())
        writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    return server, server.sockets[0].getsockname()[1]


def test_probe_reports_each_network(monkeypatch):
    real = socket.getaddrinfo

    def resolve(host, *args, **kwargs):
        if host == "git.northwind.invalid":
            raise socket.gaierror(socket.EAI_NONAME, "Name or service not known")
        return real(host, *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", resolve)

    async def main():
        server, port = await _listener([])
        closed = _closed_port()
        asked = [
            {"project": "northwind", "name": "office", "targets": [f"127.0.0.1:{port}"]},
            {"project": "northwind", "name": "vpn", "targets": [f"127.0.0.1:{port}", f"127.0.0.1:{closed}"]},
            {"project": "lumen", "name": "git", "targets": ["git.northwind.invalid:22"]},
            {"project": "lumen", "name": "", "targets": "not a list"},  # left out
        ]
        probes = NetworkProbes(every=60.0, timeout=2.0)
        probes.take(asked)
        await probes.task
        async with server:
            server.close()
        return probes.report()

    reports = {(r["project"], r["name"]): r for r in asyncio.run(main())}
    assert set(reports) == {("northwind", "office"), ("northwind", "vpn"), ("lumen", "git")}
    office, vpn, git = reports["northwind", "office"], reports["northwind", "vpn"], reports["lumen", "git"]
    assert office["status"] == "green" and "error" not in office
    assert vpn["status"] == "red" and vpn["error"] == "refused"
    assert [t["status"] for t in vpn["targets"]] == ["green", "red"]
    assert git["status"] == "red" and git["error"] == "dns"
    for report in reports.values():
        assert datetime.now(UTC) - datetime.fromisoformat(report["probed_at"]) < timedelta(seconds=30)


def test_probe_sends_no_credentials(monkeypatch):
    monkeypatch.setenv("EVO_HUB_TOKEN", "evo_not_a_real_token")
    received: list[bytes] = []

    async def main():
        server, port = await _listener(received)
        async with server:
            error = await networks.connect(f"127.0.0.1:{port}", timeout=2.0)
            for _ in range(100):  # the handler ends once the probe closed its side
                if received:
                    break
                await asyncio.sleep(0.02)
            server.close()
        return error

    assert asyncio.run(main()) is None
    assert received == [b""]


def test_errors_are_named_as_the_hub_names_them():
    assert networks.error_of(socket.gaierror()) == "dns"
    assert networks.error_of(TimeoutError()) == "timeout"
    assert networks.error_of(ConnectionRefusedError()) == "refused"
    assert networks.error_of(OSError(networks.errno.EHOSTUNREACH, "No route to host")) == "no_route"
    assert networks.split_target("[::1]:22") == ("::1", 22)


def test_a_probe_waits_its_turn_and_an_empty_answer_stops_it():
    async def main():
        probes = NetworkProbes(every=60.0, timeout=0.5)
        asked = [{"project": "northwind", "name": "office", "targets": [f"127.0.0.1:{_closed_port()}"]}]
        probes.take(asked)
        first = probes.task
        await first
        probes.take(asked)  # the same networks within a minute: no new probe
        assert probes.task is first and len(probes.report()) == 1
        probes.take(None)  # a hub that names none
        return probes.report()

    assert asyncio.run(main()) == []


def test_only_red_networks_show():
    at = (datetime.now(UTC) - timedelta(minutes=2)).isoformat()
    kept = [
        {"project": "northwind", "name": "office", "green": True, "error": None, "probed_at": at},
        {"project": "lumen", "name": "vpn", "green": False, "error": "timeout", "probed_at": at},
    ]
    red = red_networks(kept)
    assert red == [{"project": "lumen", "name": "vpn", "error": "timeout", "probed_at": at}]
    worker = {"id": 7, "owner": "lumen-ops", "name": "w1", "status": "online", "last_heartbeat_at": at}
    now = datetime.now(UTC)
    assert ", network red: lumen/vpn timeout 2m ago" in describe({**worker, "red_networks": red}, now)
    assert "network" not in describe({**worker, "red_networks": red_networks(kept[:1])}, now)
