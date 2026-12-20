from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import agent  # noqa: E402
from panel import protocol as p  # noqa: E402
from panel.fixtures import require  # noqa: E402


def ask(plan, slug, item, adapter):
    model = plan["models"][slug]["requested"]
    prompt = p.prompt(item)
    tokens = plan["max_tokens"]
    if adapter:
        command = [str(adapter)]
        data = p.dumps({"model": model, "system": agent.SYSTEM, "prompt": prompt, "max_tokens": tokens})
    else:
        command = [
            "evo-agents",
            "hub",
            "omniroute",
            "ask",
            "--project",
            agent.PROJECT,
            "--model",
            model,
            "--json",
            "--system",
            agent.SYSTEM,
            "--max-tokens",
            str(tokens),
            prompt,
        ]
        data = None
    try:
        done = subprocess.run(command, input=data, timeout=plan["timeout"], capture_output=True, text=True)
        if done.returncode:
            category = " (rate limit)" if agent.RATE_LIMITED.search(done.stderr or done.stdout) else ""
            return {"transport_error": f"exit {done.returncode}{category}"}
        reply = json.loads(done.stdout)
        if not isinstance(reply, dict):
            return {"transport_error": "invalid envelope"}
        model = reply.get("model")
        return {
            "transport_error": None,
            "model": model if isinstance(model, str) else None,
            "model_version": reply.get("version") or reply.get("model_version"),
            "finish_reason": reply.get("finish_reason"),
            "usage": reply.get("usage"),
            "gateway_latency_ms": reply.get("latency_ms"),
            "content": reply.get("text" if adapter else "content"),
        }
    except subprocess.TimeoutExpired:
        return {"transport_error": "timeout"}
    except (OSError, UnicodeError, ValueError) as exc:
        return {"transport_error": type(exc).__name__}


def checkpoint(root, plan, slug, item, adapter):
    folder = root / ".checkpoints" / slug
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{item['order']:03}.json"
    if path.exists():
        row = json.loads(path.read_text())
        require(row["session"] == item["session"] and row["config_digest"] == plan["config_digest"], "wrong checkpoint")
        return row
    marker = path.with_suffix(".started")
    start = agent.now()
    if marker.exists():
        response = {"transport_error": "interrupted", "wall_ms": 0, "started_at": marker.read_text()}
    else:
        with marker.open("x") as f:
            f.write(start)
            f.flush()
            os.fsync(f.fileno())
        before = time.monotonic()
        response = ask(plan, slug, item, adapter)
        response.update(started_at=start, wall_ms=round(1000 * (time.monotonic() - before)))
    row = p.record(plan, slug, item, response)
    p.store(path, p.dumps(row))
    print(f"{slug} {item['order']:3} error={row['error']}", flush=True)
    return row


def run(root, slug, adapter):
    import fcntl

    plan = p.locked(root, slug)
    require((p.sha(adapter) if adapter else None) == plan["adapter_sha256"], "adapter differs from lock")
    if adapter:
        require(adapter.is_absolute() and os.access(adapter, os.X_OK), "adapter must be an absolute executable path")
    state = root / ".checkpoints"
    state.mkdir(exist_ok=True)
    with (state / "running").open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        names = [slug] if slug else list(plan["models"])
        pending = []
        for name in names:
            if (root / "results" / name / p.RAW).exists():
                p.sessions(root, plan, name)
                print(f"{name}: already recorded")
            else:
                pending.append(name)
        tasks = [(name, item) for item in agent.sessions(root, "holdout") for name in pending]
        with ThreadPoolExecutor(max_workers=plan["jobs"]) as pool:
            rows = list(pool.map(lambda task: checkpoint(root, plan, *task, adapter), tasks))
        for index, name in enumerate(pending):
            selected = rows[index :: len(pending)]
            p.store(root / "results" / name / p.RAW, p.lines(selected))
            print(f"{name}: {len(selected)} sessions, {sum(r['error'] is not None for r in selected)} errors")


def main():
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(required=True, dest="command")
    lock = commands.add_parser("lock")
    lock.add_argument("--model", action="append", required=True)
    lock.add_argument("--adapter", type=Path)
    lock.add_argument("--jobs", type=int, default=agent.CONCURRENCY)
    lock.add_argument("--timeout", type=int, default=agent.CALL_TIMEOUT_SECONDS)
    lock.add_argument("--max-tokens", type=int, default=agent.MAX_TOKENS)
    run_parser = commands.add_parser("run")
    run_parser.add_argument("slug", nargs="?")
    run_parser.add_argument("--adapter", type=Path)
    commands.add_parser("verify").add_argument("slug", nargs="?")
    args = parser.parse_args()
    if args.command == "lock":
        print("Locked:", p.freeze(p.HERE, args.model, args.adapter, args.jobs, args.timeout, args.max_tokens))
    elif args.command == "run":
        run(p.HERE, args.slug, args.adapter)
    else:
        p.verify(p.HERE, args.slug)


if __name__ == "__main__":
    main()
