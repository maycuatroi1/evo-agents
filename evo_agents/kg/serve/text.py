"""How the answers of ``kg serve`` name a node: its line in the text, the label a result prints once, and its JSON in
the structured result."""

from __future__ import annotations

import re
from collections import Counter

from evo_agents.kg.refs import named_by, readable
from evo_agents.kg.serve.view import ANSWERS_NOTHING, SessionView
from evo_agents.kg.text import slugify
from evo_agents.schema.policy import Label

KIND_PROPS = {"ChatMessage": ("chat", "thread")}  # the props a line of that kind names too; never a text
SPAN = re.compile(r"lines? (\d+)(?:-(\d+))?")
BRIEF_LINES = re.compile(r"^lines? (?=\d)")  # a brief line writes ``lines 4-9`` as ``L4-9``


class NodeText:
    def __init__(self, session: SessionView):
        self.session = session

    def line(
        self,
        n: dict,
        shared: str | None = None,
        passage: str | None = None,
        status: str | None = None,
        asked: str | None = None,
    ) -> str:
        ref, props = readable(n["id"]), n["props"]
        brief = status is not None
        named = named_by(ref, n["name"]) or (
            brief
            and bool(n["name"])
            and (
                (n["kind"] == "Section" and slugify(n["name"]) == props.get("anchor"))
                or (asked is not None and same_words(n["name"], asked))
            )
        )
        spelled = brief and (n["kind"], True) in (
            ("Symbol", "::" in ref),
            ("Section", "#" in ref),
            ("PlanStep", "/step:" in ref),
            ("File", ref != n["id"] and "::" not in ref and "#" not in ref),
            ("Document", ref != n["id"] and "::" not in ref and "#" not in ref),
            ("ChatMessage", ":message:" in ref),
            ("ChatThread", ":thread:" in ref),
        )
        name = n["name"]
        if brief and n["kind"] in KIND_PROPS and isinstance(name, str):  # '#41 alice ...' of message 41: its id says 41
            name = name.removeprefix(f"#{ref.rpartition(':')[2]} ")
        head = f"[{ref}]" + ("" if spelled else f" {n['kind']}") + ("" if named else f" {name!r}")
        label = self.session.describe(n["label"])
        extra = [
            str(props[key]) if brief and key == "status" else f"{key}={props[key]}"
            for key in ("path", "status", "number", *KIND_PROPS.get(n["kind"], ()))
            if props.get(key) not in (None, "")
            and not (key == "path" and str(props[key]) in ref)
            and not (brief and key == "number" and ref.endswith(f"step:{props[key]}"))
            and not (brief and key in KIND_PROPS.get(n["kind"], ()) and said(key, props[key], ref, label))
        ]
        where = lines(props)
        if passage:
            where = f"{passage} of {where.split(' ', 1)[1]}" if where.startswith("lines ") else passage
        if where:
            extra.append(BRIEF_LINES.sub("L", where, count=1) if brief else where)
        if brief:
            told = [part for part, same in ((n["status"], n["status"] == status), (label, label == shared)) if not same]
            state = f" ({', '.join(told)})" if told else ""
        else:
            state = f" ({n['status']})" if label == shared else f" ({n['status']}, {label})"
        return f"{head}{state}" + (f" {' '.join(extra)}" if extra else "")

    def labels(self, nodes) -> tuple[str | None, list[str]]:
        shared, mixed = self.common_label(nodes)
        if shared is None:
            return None, []
        unless = " unless its line names another" if mixed else ""
        return shared, [f"label of every node{unless}: {shared}"]

    def common_label(self, nodes) -> tuple[str | None, bool]:
        counts = Counter(self.session.describe(n["label"]) for n in nodes)
        if not counts:
            return None, False
        return counts.most_common(1)[0][0], len(counts) > 1

    def node_json(self, n: dict) -> dict:
        self.session.saw(n["label"])  # every node in a structured result is revealed
        assert self.session.policy is not None, ANSWERS_NOTHING
        label = self.session.policy.describe(
            Label.of(n["label"])
        )  # level, location, integrity; audience when it has one
        return {
            "id": n["id"],
            "kind": n["kind"],
            "name": n["name"],
            "status": n["status"],
            "conf": n["conf"],
            "label": label,
            "props": n["props"],
            "aliases": n["aliases"],
        }

    @staticmethod
    def edge_line(e: dict) -> str:
        return f"  [{readable(e['src'])}] -{e['rel']}-> [{readable(e['dst'])}] ({e['status']})"

    @staticmethod
    def step(parent: str, e: dict) -> str:
        arrow = f"-{e['rel']}->" if e["src"] == parent else f"<-{e['rel']}-"
        return f"{arrow} ({e['status']})"


def said(key: str, value, ref: str, label: str) -> bool:
    if key == "chat":
        return re.search(rf"\bchat:{re.escape(str(value))}\b", label) is not None
    return key == "thread" and ref.rpartition(":")[2] == str(value)


def same_words(a: str, b: str) -> bool:
    return " ".join(str(a).split()).casefold() == " ".join(str(b).split()).casefold()


def lines(props: dict) -> str:
    span = props.get("span")
    if isinstance(span, str) and SPAN.fullmatch(span):
        return span
    first, last = props.get("line"), props.get("end_line")
    if not isinstance(first, int) or isinstance(first, bool) or first < 1:
        return ""
    if isinstance(last, int) and not isinstance(last, bool) and last > first:
        return f"lines {first}-{last}"
    return f"line {first}"
