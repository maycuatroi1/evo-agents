from __future__ import annotations

import argparse
import json
import os
import subprocess
import tempfile
from pathlib import Path

MAIN = "refs/heads/main"
TOPIC = "refs/heads/topic"
STAMP = "2000-01-01T00:00:00+00:00"


class Scratch:
    def __init__(self):
        self._temp = tempfile.TemporaryDirectory(prefix="git-proof-")

    def __enter__(self):
        self._git("init", "--bare", "--template=", "--initial-branch=main", "--object-format=sha1")
        self.base = self._commit("base")
        self._git("update-ref", MAIN, self.base)
        self._git("update-ref", TOPIC, self._commit("first", self.base))
        return self

    def __exit__(self, *exc):
        self._temp.cleanup()

    def _git(self, *args: str, stdin: str = "") -> str:
        root = self._temp.name
        env = {
            "PATH": os.environ["PATH"],
            "HOME": root,
            "LC_ALL": "C",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_ATTR_NOSYSTEM": "1",
            "GIT_ALLOW_PROTOCOL": "",
            "GIT_AUTHOR_DATE": STAMP,
            "GIT_COMMITTER_DATE": STAMP,
        }
        git = [
            "git",
            "--git-dir=.",
            "-c",
            "core.hooksPath=disabled",
            "-c",
            "core.logAllRefUpdates=true",
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=fixture@example.invalid",
        ]
        return subprocess.run(
            [*git, *args], cwd=root, env=env, input=stdin, text=True, capture_output=True, check=True
        ).stdout.strip()

    def _commit(self, value: str, parent: str | None = None) -> str:
        blob = self._git("hash-object", "-w", "--stdin", stdin=value + "\n")
        tree = self._git("mktree", stdin=f"100644 blob {blob}\tstatus.txt\n")
        parents = ["-p", parent] if parent else []
        return self._git("commit-tree", tree, *parents, "-m", value)

    def advance(self, value: str) -> None:
        old = self._git("rev-parse", TOPIC)
        self._git("update-ref", TOPIC, self._commit(value, old), old)

    def paths(self, head: str) -> list[str]:
        return self._git("diff", "--name-only", self.base, head, "--").splitlines()

    def snapshot(self) -> dict:
        main, head, main_tree, head_tree = self._git(
            "rev-parse", MAIN, TOPIC, MAIN + "^{tree}", TOPIC + "^{tree}"
        ).splitlines()
        log = self._git("reflog", "show", "--format=%H", MAIN).splitlines()
        if log[0] != main or log[-1] != self.base:
            raise RuntimeError("main does not match its reflog")
        return {
            "main": main,
            "main_tree": main_tree,
            "head": head,
            "head_tree": head_tree,
            "main_updates": len(log) - 1,
        }

    def fast_forward(self, main: str, head: str) -> str:
        if main == head:
            return "already_merged"
        self._git("merge-base", "--is-ancestor", main, head)
        transaction = f"start\nverify {TOPIC} {head}\nupdate {MAIN} {head} {main}\nprepare\ncommit\n"
        try:
            self._git("update-ref", "--stdin", stdin=transaction)
        except subprocess.CalledProcessError as error:
            if TOPIC not in error.stderr or f"expected {head}" not in error.stderr:
                raise
            return "stale_head"
        return "merged"


def observation(case: str, before: dict, after: dict) -> dict:
    return {"case": case, "before": before, "after": after, "writes": after["main_updates"] - before["main_updates"]}


def replay() -> list[dict]:
    with Scratch() as repo:
        first = repo.snapshot()
        repo.advance("second")
        second = repo.snapshot()
        repo.advance("third")
        rejected = repo.fast_forward(second["main"], second["head"])
        third = repo.snapshot()
        if rejected != "stale_head" or third["main"] != repo.base or third["main_updates"] != 0:
            raise RuntimeError("a stale head must not move main")
        landed = repo.fast_forward(third["main"], third["head"])
        merged = repo.snapshot()
        if (
            landed != "merged"
            or merged["main"] != third["head"]
            or merged["main_tree"] != third["head_tree"]
            or merged["main_tree"] == first["main_tree"]
            or merged["main_updates"] != 1
        ):
            raise RuntimeError("expected one fast-forward to the reviewed tree")
        repeated = repo.fast_forward(merged["main"], merged["head"])
        final = repo.snapshot()
        if repeated != "already_merged" or final != merged:
            raise RuntimeError("retry must be a no-op")
        return [
            observation("profile_denied", first, first),
            observation("unapproved", first, first),
            observation("head_moved", second, second),
            observation("raced", second, third),
            observation("retry_after_race", third, third),
            observation("approved", third, merged),
            observation("duplicate", merged, final),
        ]


def main() -> None:
    parser = argparse.ArgumentParser(description="Recreate the Git states only, without running the hub.")
    parser.add_argument("--check", type=Path, help="compare the Git states with an integration trace")
    args = parser.parse_args()
    rows = replay()
    print("Git only, no hub: ran raced, approved and duplicate. The other four rows are expected snapshots.")
    print("case                main before  main after   tree before  tree after   head before  head after   writes")
    for row in rows:
        ids = [row[side][key][:12] for key in ("main", "main_tree", "head") for side in ("before", "after")]
        print(f"{row['case']:19}", *ids, row["writes"])
    if args.check:
        recorded = json.loads(args.check.read_text())["calls"]
        if len(recorded) != len(rows):
            raise SystemExit("different number of calls")
        for expected, actual in zip(rows, recorded, strict=True):
            for key, value in expected.items():
                observed = actual.get(key)
                if observed != value or type(observed) is not type(value):
                    raise SystemExit(f"Git mismatch: {expected['case']} {key}")
                if key in ("before", "after") and type(observed["main_updates"]) is not int:
                    raise SystemExit(f"Git mismatch: {expected['case']} {key}.main_updates")
        print("All recorded Git snapshots and write deltas match.")


if __name__ == "__main__":
    main()
