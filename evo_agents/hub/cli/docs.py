"""``evo-agents hub docs list|show|history|put``: a project's documents, through the docs feature's HTTP routes."""

from __future__ import annotations

import argparse
import html
import re
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import unquote

from evo_agents.clikit import (
    Arg,
    Group,
    Result,
    Stderr,
    Table,
    Text,
    UsageError,
    Verbatim,
    View,
    Views,
    returns_array,
    returns_object,
)
from evo_agents.hub.api import FeatureResource
from evo_agents.hub.cli import sandbox as sandboxed
from evo_agents.hub.cli.base import HubCommand, HubContext, when

SUMMARY_KEYS = (
    "slug",
    "title",
    "latest_version",
    "label",
    "created_by",
    "created_at",
    "updated_by",
    "updated_at",
    "format",
    "archived_at",
    "archived_by",
    "sandboxed_at",
    "sandboxed_by",
    "folder",
)
DOCUMENT_KEYS = (*SUMMARY_KEYS, "versions", "shown")
VERSION_KEYS = ("number", "title", "summary", "author", "created_at", "format")
SAVED_KEYS = ("document", "version", "created", "changed", "warnings")
SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{0,99}$")
IMAGE_NAME = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._-]{0,99}(/[A-Za-z0-9_][A-Za-z0-9._-]{0,99}){0,4}$")
IMAGE = re.compile(
    r"!\[(?P<alt>[^\]]*)\]\((?P<src><[^>\n]*>|[^\s)]+)"
    r"""(?P<title>\s+(?:"[^"\n]*"|'[^'\n]*'|\([^)\n]*\)))?\s*\)"""
)
FENCE = re.compile(r"^\s{0,3}(```|~~~)")
SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")
TITLE = re.compile(r"^#\s+(?P<title>.+?)\s*#*\s*$")
PAGE_TITLE = re.compile(r"<title[^>]*>(?P<title>.*?)</title\s*>", re.IGNORECASE | re.DOTALL)
PAGE_SUFFIXES = (".html", ".htm")
MEDIA_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
}

PROJECT = Arg("--project", required=True, metavar="PROJECT", help="the project on the hub")
SLUG_ARG = Arg("slug", metavar="SLUG")


class Documents(FeatureResource):
    feature = "docs"

    def list(self, archived: bool = False, sandbox: bool = False) -> list[dict]:
        return self.call("GET", "documents", all="true" if archived else None, sandbox=sandboxed.shown(sandbox))

    def archive(self, slug: str, action: str) -> dict:
        return self.call("POST", "documents", slug, action)

    def sandbox(self, slug: str, off: bool) -> dict:
        return self.call("PUT", "documents", slug, "sandbox", body=sandboxed.body(off))

    def get(self, slug: str, version: int | None) -> dict:
        return self.call("GET", "documents", slug, version=version)

    def versions(self, slug: str) -> list[dict]:
        return self.call("GET", "documents", slug, "versions")

    def put(self, slug: str, body: dict) -> dict:
        return self.call("PUT", "documents", slug, body=body)

    def upload(self, path: Path, media_type: str) -> Any:
        return self.hub.upload(self.path("images"), path, media_type)

    def image(self, url: str) -> bytes:
        return self.hub.get_bytes(url)


def is_page(shown: dict) -> bool:
    return shown.get("format") == "html"


def write_out(documents: Documents, directory: Path, doc: dict) -> Path:
    shown = doc["shown"]
    directory.mkdir(parents=True, exist_ok=True)
    if is_page(shown):
        out = directory / f"{doc['slug']}.html"
        out.write_text(shown["body"], encoding="utf-8")
        return out
    for image in shown["images"]:
        target = directory / image["name"]
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(documents.image(image["url"]))
    out = directory / f"{doc['slug']}.md"
    out.write_text(f"# {shown['title']}\n\n{shown['body']}", encoding="utf-8")
    return out


class DocsList(HubCommand):
    name = "list"
    help = "the documents, with their latest version"
    arguments = (PROJECT, Arg("--all", action="store_true", help="the archived documents too"), sandboxed.SHOWN)
    output = returns_array(*SUMMARY_KEYS, schema="DocsDocumentSummary")

    def run(self, ctx: HubContext) -> Result:
        found = Documents.of(ctx).list(ctx.args.all, ctx.args.sandbox)
        rows = [(d["slug"], d["latest_version"], d["updated_by"], when(d["updated_at"]), d["title"]) for d in found]
        empty = f"Project {ctx.project} has no document: `evo-agents hub docs put FILE --project {ctx.project}`."
        return Result(found, Table(("SLUG", "VERSION", "BY", "UPDATED", "TITLE"), rows, empty))


class DocsShow(HubCommand):
    name = "show"
    help = "a version as Markdown or an HTML page, or written to a directory"
    arguments = (
        SLUG_ARG,
        PROJECT,
        Arg("--version", type=int, metavar="N", help="this version instead of the latest"),
        Arg("--out", metavar="DIR", help="write SLUG.md and the images it shows, or SLUG.html, into DIR"),
    )
    output = returns_object(*DOCUMENT_KEYS, schema="DocsDocument")

    def run(self, ctx: HubContext) -> Result:
        args, documents = ctx.args, Documents.of(ctx)
        doc = documents.get(args.slug, args.version)
        if args.json:
            return Result(doc)
        shown = doc["shown"]
        if args.out:
            out = write_out(documents, Path(args.out), doc)
            count = len(shown["images"])
            return Result(
                doc, Text(f"Wrote version {shown['number']} of {doc['slug']} to {out}, with {count} image(s).")
            )
        text = shown["body"] if is_page(shown) else f"# {shown['title']}\n\n{shown['body']}"
        return Result(doc, Verbatim(text if text.endswith("\n") else text + "\n"))


class DocsHistory(HubCommand):
    name = "history"
    help = "every version of a document, the newest first"
    arguments = (SLUG_ARG, PROJECT)
    output = returns_array(*VERSION_KEYS, schema="DocsVersion")

    def run(self, ctx: HubContext) -> Result:
        found = Documents.of(ctx).versions(ctx.args.slug)
        rows = [(f"v{v['number']}", v["author"], when(v["created_at"]), v["summary"] or "-") for v in found]
        return Result(found, Table(("VERSION", "AUTHOR", "SAVED", "SUMMARY"), rows, bare=True))


@dataclass
class Prepared:
    title: str | None
    body: str
    files: dict[str, Path] = field(default_factory=dict)
    missing: list[str] = field(default_factory=list)


def local_path(src: str) -> str | None:
    src = src[1:-1] if src.startswith("<") and src.endswith(">") else src
    if not src or SCHEME.match(src) or src.startswith(("/", "#", "\\")):
        return None
    return unquote(src)


def cleaned(segment: str) -> str:
    found = re.sub(r"[^A-Za-z0-9._-]+", "-", segment).lstrip(".-")[:100]
    return found or "image"


def image_name(relative: str, taken: set[str]) -> str:
    path = PurePosixPath(relative.replace("\\", "/"))
    parts = [part for part in path.parts if part != "."]
    name = "/".join(parts)
    if IMAGE_NAME.fullmatch(name) and len(name) <= 200:
        return name
    stem = cleaned(path.name)
    name, number = f"images/{stem}", 2
    while name in taken:
        base, dot, ext = stem.rpartition(".")
        name = f"images/{base}-{number}.{ext}" if dot else f"images/{stem}-{number}"
        number += 1
    return name


def heading_title(lines: list[str]) -> tuple[str | None, list[str]]:
    first = next((at for at, line in enumerate(lines) if line.strip()), None)
    found = TITLE.match(lines[first]) if first is not None else None
    if first is None or found is None:
        return None, lines
    rest = lines[first + 1 :]
    while rest and not rest[0].strip():
        rest = rest[1:]
    return found["title"], rest


def prepare(file: Path, text: str) -> Prepared:
    title, lines = heading_title(text.splitlines(keepends=True))
    prepared = Prepared(title, "")
    by_file: dict[Path, str] = {}
    fenced = False

    def named(found: re.Match) -> str:
        relative = local_path(found["src"])
        if relative is None:
            return found[0]
        source = (file.parent / relative).resolve()
        if not source.is_file():
            prepared.missing.append(relative)
            return found[0]
        if source not in by_file:
            by_file[source] = image_name(relative, set(prepared.files))
            prepared.files[by_file[source]] = source
        return f"![{found['alt']}]({by_file[source]}{found['title'] or ''})"

    out = []
    for line in lines:
        if FENCE.match(line):
            fenced = not fenced
        out.append(line if fenced else IMAGE.sub(named, line))
    prepared.body = "".join(out)
    return prepared


def page_title(text: str) -> str | None:
    found = PAGE_TITLE.search(text)
    if found is None:
        return None
    title = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]*>", "", found["title"]))).strip()
    return title or None


def slug_of(args: argparse.Namespace) -> str:
    slug = args.slug or re.sub(r"[^a-z0-9]+", "-", Path(args.file).stem.lower()).strip("-")[:100]
    if not SLUG.fullmatch(slug):
        raise ValueError(f"{slug!r} is no slug: lower-case letters, digits and dashes; pass --slug")
    return slug


def said(saved: dict) -> str:
    return "created" if saved["created"] else "saved" if saved["changed"] else "unchanged, nothing saved"


def saved_view(saved: dict, line: str) -> View:
    warnings = saved.get("warnings") or []
    if not warnings:
        return Text(line)
    return Views(Text(line), Stderr(Text(*(f"warning: {warning}" for warning in warnings))))


class DocsPut(HubCommand):
    name = "put"
    help = "save a Markdown file and the images beside it, or an .html page, as the next version"
    arguments = (
        Arg("file", metavar="FILE", help="the Markdown file, or an HTML page (.html, .htm)"),
        PROJECT,
        Arg("--slug", metavar="SLUG", help="the document's slug (default: from the file's name)"),
        Arg("--title", metavar="TITLE", help="its title (default: the first heading # Title, or <title>)"),
        Arg("--summary", metavar="TEXT", help="what this version changes"),
        Arg("--base", type=int, metavar="N", help="refuse the save unless the document is at version N"),
        Arg("--label", metavar="LEVEL", help="a new document's label level, an admin's choice"),
        Arg("--folder", metavar="PATH", help="its folder, names joined by /; an empty one moves it to the top"),
    )
    output = returns_object(*SAVED_KEYS, schema="DocsSaved")

    def run(self, ctx: HubContext) -> Result:
        args, file = ctx.args, Path(ctx.args.file)
        try:
            slug = slug_of(args)
            text = file.read_text(encoding="utf-8")
            if file.suffix.lower() in PAGE_SUFFIXES:
                return self.put_page(ctx, slug, text)
            prepared = prepare(file, text)
        except (OSError, UnicodeDecodeError, ValueError) as exc:
            raise UsageError(str(exc)) from None
        if prepared.missing:
            raise UsageError(f"{file} shows images that are not there: {', '.join(prepared.missing)}")
        documents = Documents.of(ctx)
        shown = {
            name: documents.upload(path, MEDIA_TYPES.get(path.suffix.lower(), "application/octet-stream"))["sha256"]
            for name, path in prepared.files.items()
        }
        body = {
            "title": args.title or prepared.title or slug,
            "body": prepared.body,
            "summary": args.summary or "",
            "images": [{"name": name, "sha256": sha256} for name, sha256 in shown.items()],
        }
        saved = self.save(documents, args, slug, body)
        return Result(
            saved, saved_view(saved, f"{slug} version {saved['version']}: {said(saved)}, with {len(shown)} image(s).")
        )

    def put_page(self, ctx: HubContext, slug: str, text: str) -> Result:
        args = ctx.args
        title = args.title or page_title(text) or slug
        body = {"title": title, "body": text, "format": "html", "summary": args.summary or ""}
        saved = self.save(Documents.of(ctx), args, slug, body)
        return Result(saved, Text(f"{slug} version {saved['version']}: {said(saved)}, an HTML page."))

    @staticmethod
    def save(documents: Documents, args: argparse.Namespace, slug: str, body: dict) -> dict:
        if args.base is not None:
            body["base_version"] = args.base
        if args.label:
            body["label"] = {"level": args.label}
        if args.folder is not None:
            body["folder"] = args.folder
        return documents.put(slug, body)


ONE_SUMMARY = returns_object(*SUMMARY_KEYS, schema="DocsDocumentSummary")


def archive_view(slug: str, project: str, found: dict) -> Text:
    if found["archived_at"]:
        return Text(
            f"Archived {slug}: it is out of `docs list`, the agents' list and the knowledge graph, still read by its "
            f"slug, and takes no save; `evo-agents hub docs unarchive {slug} --project {project}` opens it again."
        )
    return Text(f"Unarchived {slug}: it is in `docs list` again and takes saves.")


class DocsArchive(HubCommand):
    name = "archive"
    help = "archive a document: out of the list and the graph, closed to saves (an admin of the project)"
    arguments = (SLUG_ARG, PROJECT)
    output = ONE_SUMMARY

    def run(self, ctx: HubContext) -> Result:
        found = Documents.of(ctx).archive(ctx.args.slug, "archive")
        return Result(found, archive_view(ctx.args.slug, ctx.project, found))


class DocsUnarchive(HubCommand):
    name = "unarchive"
    help = "open an archived document again (an admin of the project)"
    arguments = (SLUG_ARG, PROJECT)
    output = ONE_SUMMARY

    def run(self, ctx: HubContext) -> Result:
        found = Documents.of(ctx).archive(ctx.args.slug, "unarchive")
        return Result(found, archive_view(ctx.args.slug, ctx.project, found))


class DocsSandbox(HubCommand):
    name = "sandbox"
    help = "flag a document as sandbox, out of the lists people see, or clear it with --off (an admin of the project)"
    arguments = (SLUG_ARG, PROJECT, sandboxed.OFF)
    output = ONE_SUMMARY

    def run(self, ctx: HubContext) -> Result:
        found = Documents.of(ctx).sandbox(ctx.args.slug, ctx.args.off)
        return Result(found, sandboxed.view(f"Document {ctx.args.slug}", found))


DOCS = Group(
    "docs",
    "a project's documents: Markdown with images or HTML pages, each save a version (feature docs)",
    [DocsList(), DocsShow(), DocsHistory(), DocsPut(), DocsArchive(), DocsUnarchive(), DocsSandbox()],
)
