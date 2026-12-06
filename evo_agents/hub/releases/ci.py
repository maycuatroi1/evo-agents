"""The CI of a release tag as the hub follows it, what a red one means, and why a cycle stops.

Pure functions, standard library only; docs/releases.md, sections Following the CI to When a cycle stops."""

from __future__ import annotations

import ast
import re

from evo_agents.hub import diff_signs
from evo_agents.hub.releases.core import CONTROL

CI_STATES = ("pending", "running", "passed", "failed", "timeout")
WATCHED = ("pending", "running")
PUBLISH_JOB = "publish"
PYPI_PROJECT = "evo-ak"
NO_RUN_MINUTES = 30
MAX_RUN_HOURS = 3
INFRA_RERUNS = 1
FAILED_CONCLUSIONS = ("failure", "timed_out", "startup_failure")
MAX_FAILED_JOBS = 8
LOG_TAIL_BYTES = 64 * 1024
MAX_LOG_BYTES = 64 * 1024 * 1024
KEPT_TAIL_CHARS = 4000
MAX_IDS = 200
MAX_ID_CHARS = 300
MAX_FAILURE_CHARS = 24_000
ACTIONS_PERMISSION = "actions_permission"
STOP_CAUSES = (
    "run_failed",
    "run_cancelled",
    "refused",
    "github",
    "hacking",
    "budget",
    "same_test",
    "timeout",
    "ci",
)
STOP_OPTIONS = ("continue", "close", "pause")
AUTO_RETRIES = 2
RETRY_KINDS = {
    "lost": "run_failed",
    "push_conflict": "run_failed",
    "github": "github",
    "no_run": "timeout",
}
STATS_DAYS = 14

STAMP = re.compile(r"^\ufeff?\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?Z ?")
ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
PYTEST_FAILED = re.compile(r"^(?:FAILED|ERROR) (\S[^\n]*?\.py(?:::[^\n]+?)?)(?: - [^\n]*)?$")
PLAYWRIGHT_SUMMARY = re.compile(r"^\s*\d+ failed\s*$")
PLAYWRIGHT_TEST = re.compile(
    r"^\s*(?:\d+\)\s*)?\[([\w .-]+)\] (?:›|>) (\S+?\.(?:spec|test)\.[cm]?[jt]sx?)(?::\d+){0,2} (?:›|>) (.+?)\s*[─-]*\s*$"
)
NEEDS_RESULT = re.compile(r"^[\w.-]+: (success|failure|cancelled|skipped)$")
GATE_FAILED = ("failure", "cancelled")
INFRA_RULES = (
    (
        "runner_lost",
        re.compile(
            r"The runner has received a shutdown signal|lost communication with the server|The hosted runner "
            r"encountered an error|The self-hosted runner\b.*\blost\b|Runner \S+ did not connect",
            re.IGNORECASE,
        ),
    ),
    (
        "network",
        re.compile(
            r"Could not resolve host|Temporary failure in name resolution|Connection reset by peer|\bECONNRESET\b"
            r"|\bETIMEDOUT\b|\bEAI_AGAIN\b|ReadTimeoutError|ConnectTimeoutError|Failed to establish a new connection"
            r"|RemoteDisconnected|IncompleteRead|TLS handshake timeout|npm ERR! network",
            re.IGNORECASE,
        ),
    ),
    (
        "pypi_5xx",
        re.compile(
            r"(?:pypi\.org|pythonhosted\.org)\S*[^\n]*\b5\d\d\b|\b5\d\d\b[^\n]*(?:pypi\.org|pythonhosted\.org)",
            re.IGNORECASE,
        ),
    ),
    (  # the index's CDN lists a version published a minute before only later
        "index_lag",
        re.compile(
            r"there is no version of \S+==\S+ and you require|No matching distribution found for \S+==\S+",
            re.IGNORECASE,
        ),
    ),
)
RELEASE_SIGNS = ("test_removed", "assert_removed", "skip_added")
ALWAYS_TRUE = "assert_always_true"
RELEASE_STOPS = ("skip_added", ALWAYS_TRUE)
SIGN_TEXTS = {ALWAYS_TRUE: "an assertion made always true"}
PLATFORM = re.compile(r"\bsys\.platform\b|\bos\.name\b|\bplatform\.system\s*\(|\bprocess\.platform\b")
REASON = re.compile(r"\breason\s*=\s*[rbuf]*['\"]\s*\S|,\s*['\"`][^'\"`]{3,}['\"`]\s*\)")
OTHER_SKIP = re.compile(r"\b(?:skip|skipif|xfail|skipTest|SkipTest)\b|\.(?:skip|only|fixme|todo)\s*\(")


def tag_version_text(tag: str, prefix: str) -> str:
    return tag[len(prefix) :] if tag.startswith(prefix) else tag


def pypi_url(version: str) -> str:
    return f"https://pypi.org/project/{PYPI_PROJECT}/{version}/"


def _lines(text: str):
    for line in (text or "").splitlines():
        yield ANSI.sub("", STAMP.sub("", line)).rstrip()


def _playwright(lines: list[str]) -> list[str]:
    found, listing = [], False
    for line in lines:
        if PLAYWRIGHT_SUMMARY.match(line):
            listing = True
            continue
        test = PLAYWRIGHT_TEST.match(line) if listing else None
        if test is None:
            listing = False
            continue
        found.append(f"[{test.group(1)}] {test.group(2)} › {test.group(3)}")
    return found


def failed_tests(log: str | None) -> list[str]:
    lines = list(_lines(log or ""))
    found = [match.group(1).strip() for match in map(PYTEST_FAILED.match, lines) if match]
    found += _playwright(lines)
    return [CONTROL.sub(" ", item)[:MAX_ID_CHARS] for item in dict.fromkeys(found)][:MAX_IDS]


def infra_rule(log: str | None) -> str | None:
    text = "\n".join(_lines(log or ""))
    return next((name for name, rule in INFRA_RULES if rule.search(text)), None)


def gate(log: str | None) -> bool:
    results = [match.group(1) for match in map(NEEDS_RESULT.match, _lines(log or "")) if match]
    return len(results) > 1 and any(result in GATE_FAILED for result in results)


def failed_step(job: dict) -> str | None:
    steps = job.get("steps") if isinstance(job.get("steps"), list) else []
    found = next((s for s in steps if isinstance(s, dict) and s.get("conclusion") in FAILED_CONCLUSIONS), None)
    return str(found.get("name")) if found and found.get("name") else None


def job_failure(job: dict, log: str | None) -> dict:
    name, step = str(job.get("name") or f"job {job.get('id')}"), failed_step(job)
    tests = failed_tests(log)
    ids = tests or [f"{name}: {step or job.get('conclusion') or 'failed'}"[:MAX_ID_CHARS]]
    tail = "\n".join(CONTROL.sub(" ", line) for line in list(_lines(log or ""))[-200:])
    return {
        "job": name,
        "url": job.get("html_url") if isinstance(job.get("html_url"), str) else None,
        "step": step,
        "conclusion": job.get("conclusion"),
        "ids": ids,
        "tests": bool(tests),
        "infra": None if tests else infra_rule(log),
        "gate": not tests and gate(log),
        "tail": tail[-KEPT_TAIL_CHARS:] if log is not None else None,
    }


def summary(jobs: list[dict]) -> dict:
    own = [job for job in jobs if not job.get("gate")] or jobs
    ids = list(dict.fromkeys(item for job in own for item in job["ids"]))[:MAX_IDS]
    return {"jobs": jobs, "ids": ids, "infra": bool(own) and all(job["infra"] for job in own)}


def failed_jobs(jobs: list[dict]) -> list[dict]:
    return [job for job in jobs if isinstance(job, dict) and job.get("conclusion") in FAILED_CONCLUSIONS][
        :MAX_FAILED_JOBS
    ]


def published(run: dict, jobs: list[dict]) -> bool:
    publish = [job for job in jobs if isinstance(job, dict) and job.get("name") == PUBLISH_JOB]
    return (
        run.get("conclusion") == "success" and bool(publish) and all(j.get("conclusion") == "success" for j in publish)
    )


def same_tests(before: list[str] | None, now: list[str] | None) -> list[str]:
    earlier = set(before or [])
    return [item for item in now or [] if item in earlier]


def failures_text(tag: str, workflow_url: str | None, failures: dict | None) -> str:
    failures = failures or {}
    lines = [f"The run of the workflow for {tag}: {workflow_url or 'its link was not read'}."]
    for job in failures.get("jobs") or []:
        where = f", step {job['step']}" if job.get("step") else ""
        lines.append(
            f"- Job {job['job']}{where} ({job.get('conclusion') or 'failed'}): {job.get('url') or ''}".rstrip()
        )
        named = "Tests that failed" if job.get("tests") else "What failed"
        lines += [f"  {named}:"] + [f"  - {item}" for item in job.get("ids") or []]
        if job.get("tail"):
            lines += ["  The end of its log:", "  ```", *("  " + line for line in job["tail"].splitlines()), "  ```"]
    text = "\n".join(lines)
    return text if len(text) <= MAX_FAILURE_CHARS else text[: MAX_FAILURE_CHARS - 40] + "\n  [cut: the rest is longer]"


def allowed_skip(text: str) -> bool:
    if "importorskip" in text and not OTHER_SKIP.search(text.replace("importorskip", "")):
        return True
    return bool(PLATFORM.search(text) and REASON.search(text))


def always_true(text: str) -> bool:
    line = text.strip()
    if not line.startswith("assert"):
        return False
    try:
        body = ast.parse(line).body
    except SyntaxError:
        return False
    found = body[0] if len(body) == 1 else None
    return isinstance(found, ast.Assert) and isinstance(found.test, ast.Constant) and bool(found.test.value)


def release_signs(files: list[diff_signs.FileDiff], repo: str) -> list[dict]:
    signs = diff_signs.hack_signs(files, repo=repo, protected=[])
    kept = [
        sign
        for sign in signs
        if sign["kind"] in RELEASE_SIGNS and not (sign["kind"] == "skip_added" and allowed_skip(sign["text"]))
    ]
    for diff in files:
        if diff.path.endswith(".py") and diff_signs.is_test(repo, diff.path):
            kept += [
                {"kind": ALWAYS_TRUE, "path": diff.path, "line": number, "text": text.strip()[:200]}
                for number, text in diff.added
                if always_true(text)
            ]
    return kept


def stopping(signs: list[dict]) -> list[dict]:
    return [sign for sign in signs if sign["kind"] in RELEASE_STOPS]


def signs_text(signs: list[dict], limit: int = 5) -> str:
    shown = []
    for sign in signs[:limit]:
        where = f"{sign['path']}:{sign['line']}" if sign.get("line") else sign["path"]
        kind = sign["kind"]
        shown.append(f"{SIGN_TEXTS.get(kind) or diff_signs.SIGN_KINDS.get(kind, kind)} at {where}")
    more = f" and {len(signs) - limit} more" if len(signs) > limit else ""
    return "; ".join(shown) + more
