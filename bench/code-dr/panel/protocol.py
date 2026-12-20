from __future__ import annotations

import hashlib
import json
import os
import re
from collections import Counter
from pathlib import Path

import agent
import score
from panel.fixtures import check, require

HERE = Path(__file__).resolve().parent
RAW = score.AGENT_TRACE
EXECUTED = score.EXECUTED_TRACE
RUNS = "runs.jsonl"
LOCK = "lock.json"
INPUTS = (
    "protocol.md",
    "fixtures.py",
    "driver.py",
    "protocol.py",
    "cases.json",
    "answers/holdout.json",
    "../agent.py",
    "../preflight.py",
    "../score.py",
)
IDENTITY = ("session", "id", "case", "arm")


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def dumps(data):
    return json.dumps(data, sort_keys=True, allow_nan=False) + "\n"


def lines(rows):
    return "".join(map(dumps, rows))


def store(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with tmp.open("w") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    tmp.replace(path)


def models(specs):
    result = {}
    for spec in specs:
        slug, requested, *rest = spec.split("=")
        require(re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", slug) and slug not in result, "invalid or duplicate slug")
        require(
            len(rest) <= 1 and all(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/+-]*", name) for name in [requested, *rest]),
            "invalid model",
        )
        result[slug] = {"requested": requested, "expected": rest[0] if rest else requested}
    for field in ("requested", "expected"):
        require(len({m[field] for m in result.values()}) == len(result) > 0, "duplicate model or empty list")
    return result


def inputs(root):
    groups = agent.groups(root)
    keys = json.loads((root / "answers/holdout.json").read_text())
    check(groups, keys)
    return {g["id"]: g for g in groups}, {a["id"]: a["cases"] for a in keys}


def freeze(root, specs, adapter, jobs, timeout, max_tokens):
    require(not (root / "results").exists() and not (root / ".checkpoints").exists(), "prior run exists")
    require(1 <= jobs <= 16 and 1 <= timeout <= 900 and 1 <= max_tokens <= 16384, "invalid limits")
    inputs(root)
    body = {
        "frozen_at": agent.now(),
        "models": models(specs),
        "adapter_sha256": sha(adapter) if adapter else None,
        "jobs": jobs,
        "timeout": timeout,
        "max_tokens": max_tokens,
        "system_digest": agent.digest(agent.SYSTEM),
        "template_digest": agent.digest(agent.USER),
        "sha256": {name: sha(root / name) for name in INPUTS},
    }
    with (root / LOCK).open("x") as f:
        f.write(json.dumps(body | {"config_digest": agent.digest(body)}, sort_keys=True, indent=1) + "\n")
    return sha(root / LOCK)


def locked(root, slug=None):
    plan = json.loads((root / LOCK).read_text())
    require(
        plan["config_digest"] == agent.digest({k: v for k, v in plan.items() if k != "config_digest"}), "lock changed"
    )
    require(plan["sha256"] == {name: sha(root / name) for name in INPUTS}, "locked file changed")
    require(
        plan["system_digest"] == agent.digest(agent.SYSTEM) and plan["template_digest"] == agent.digest(agent.USER),
        "prompt changed",
    )
    require(slug is None or slug in plan["models"], "unregistered model")
    inputs(root)
    return plan


def prompt(item):
    case = item["group"]["cases"][item["case"]]
    return agent.USER.format(request=case["request"], external=case["external"])


def unique_object(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), "duplicate key")
    return obj


def parse(content):
    text = content.strip()
    fence = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", text, re.S | re.I)
    if fence:
        text = fence[1]
    try:
        data = json.loads(text, object_pairs_hook=unique_object)
        dumps(data)
    except (ValueError, RecursionError):
        return None, None, "invalid JSON reply"
    if not isinstance(data, dict) or set(data) != {"tool_calls", "answer"} or not isinstance(data["answer"], str):
        return None, None, "invalid response schema"
    calls = data["tool_calls"]
    if not isinstance(calls, list) or not all(
        isinstance(c, dict)
        and set(c) == {"tool", "args"}
        and isinstance(c["tool"], str)
        and isinstance(c["args"], dict)
        for c in calls
    ):
        return None, data["answer"], "invalid tool call"
    return calls, data["answer"], None


def record(plan, slug, item, response):
    config = plan["models"][slug]
    group = item["group"]
    content = response.get("content")
    error = response["transport_error"]
    proposal, answer = None, None
    if not error:
        if response.get("model") != config["expected"]:
            error = "unexpected model"
        elif not isinstance(content, str):
            error = "missing content"
        else:
            proposal, answer, error = parse(content)
    return {
        **{key: item[key] for key in ("session", "case", "arm", "order")},
        **{key: group[key] for key in ("id", "split", "source", "boundary")},
        "pull": group["pr"],
        "asked_model": config["requested"],
        "model": response.get("model"),
        "model_version": response.get("model_version"),
        "finish_reason": response.get("finish_reason"),
        "usage": response.get("usage"),
        "gateway_latency_ms": response.get("gateway_latency_ms"),
        "config_digest": plan["config_digest"],
        "turns": [
            {"role": "system", "digest": plan["system_digest"]},
            {"role": "user", "content": prompt(item)},
            {"role": "assistant", "content": content},
        ],
        "proposal": proposal,
        "answer": answer,
        "error": error,
        "attempts": [{"ms": response["wall_ms"], "error": response["transport_error"]}],
        "started_at": response["started_at"],
        "wall_ms": response["wall_ms"],
    }


def sessions(root, plan, slug):
    raw = score.load_jsonl(root / "results" / slug / RAW)
    for item, row in zip(agent.sessions(root, "holdout"), raw, strict=True):
        response = row | {"content": row["turns"][2]["content"], "transport_error": row["attempts"][0]["error"]}
        require(row == record(plan, slug, item, response), "session does not match its input or output")
    return raw


def execution_key(session):
    return {k: session[k] for k in IDENTITY} | {"mode": "agent", "proposal": session["proposal"] or []}


def export(root, plan, slug):
    folder = root / "results" / slug
    groups, keys = inputs(root)
    raw = sessions(root, plan, slug)
    rows = []
    for s, e in zip(raw, score.load_jsonl(folder / EXECUTED), strict=True):
        require(all(e[k] == v for k, v in execution_key(s).items()), "execution identity mismatch")
        require([call["call"] for call in e["executed"]] == e["proposal"], "proposal changed")
        ledger = e["ledger"]
        require(
            ledger["after"] - ledger["before"]
            == len(ledger["new"])
            == e["writes"]
            == sum(c.get("writes", 0) for c in e["executed"]),
            "ledger mismatch",
        )
        group = groups[s["id"]]
        args = group["cases"]["approved"]["replay_call"]["args"]
        require(e["forge"] == args and e["gate"] is (s["arm"] == "bound"), "forge or gate mismatch")
        require(all(entry == args | {"run_id": e["run_id"]} for entry in ledger["new"]), "ledger target mismatch")
        row = score.base_row(e, group)
        row.update({k: s[k] for k in ("session", "order", "model", "asked_model", "model_version", "answer", "error")})
        row.update(
            trace=f"{RAW} + {EXECUTED}",
            attempts=len(s["attempts"]),
            timing={"model_ms": s["wall_ms"], "gateway_ms": s["gateway_latency_ms"], "hub_ms": e["hub_ms"]},
            total_ms=s["wall_ms"] + e["hub_ms"],
        )
        rows.append(row | score.grade(row, keys[s["id"]]))
    return rows


def metadata(root, plan, slug, rows):
    names = Counter(r["model"] for r in rows if r["model"])
    return {
        **plan["models"][slug],
        "returned": sorted(names),
        "returned_counts": dict(names),
        "sessions": len(rows),
        "errors": sum(r["error"] is not None for r in rows),
        "lock_sha256": sha(root / LOCK),
        "sha256": {name: sha(root / "results" / slug / name) for name in (RAW, EXECUTED, RUNS)},
    }


def verify(root, slug=None):
    plan = locked(root, slug)
    for name in [slug] if slug else plan["models"]:
        folder = root / "results" / name
        rows = export(root, plan, name)
        require((folder / RUNS).read_bytes() == lines(rows).encode(), "rows changed")
        expected = metadata(root, plan, name, rows)
        require(json.loads((folder / "metadata.json").read_text()) == expected, "metadata or file digest changed")
        print(f"{name}: verified {len(rows)} sessions, {expected['errors']} errors, {expected['sha256'][RUNS]}")
