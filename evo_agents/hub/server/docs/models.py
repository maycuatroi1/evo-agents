"""The models layer of the feature docs: its error, the rows the repository reads and writes, and the API as Pydantic
models, what its routes take and answer. Every Pydantic model is named ``Docs...`` in the hub's OpenAPI document."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal, cast
from urllib.parse import quote

from pydantic import BaseModel, Field, field_validator

from evo_agents.hub.server.base.models import StrictModel
from evo_agents.hub.server.project_registry.models.projects import LabelIn
from evo_agents.hub.tables.areas.docs import (
    IMAGE_NAME,
    IMAGE_TYPES,
    MAX_BODY_CHARS,
    MAX_FOLDER_CHARS,
    MAX_FOLDER_DEPTH,
    MAX_IMAGE_BYTES,
    MAX_IMAGE_NAME_CHARS,
    MAX_IMAGES,
    MAX_SUMMARY_CHARS,
    MAX_TITLE_CHARS,
)

SHA256 = r"^[0-9a-f]{64}$"
MAX_PAGE = 200
DEFAULT_PAGE = 50
Format = Literal["markdown", "html"]
SINK_HEADER = "X-Evo-Sink"
RACE = "another save of the document took the same version number at the same moment: nothing was written; try again"
IMAGE_BODY = {
    "requestBody": {
        "required": True,
        "description": f"the image's bytes, a PNG, JPEG, WebP or GIF image of at most {MAX_IMAGE_BYTES} bytes",
        "content": {"application/octet-stream": {"schema": {"type": "string", "format": "binary"}}},
    }
}


class DocsError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def folder_path(value: str) -> str:
    parts = [" ".join(part.split()) for part in value.split("/")]
    path = "/".join(parts)
    if not path:
        return ""
    if any(not part for part in parts):
        raise ValueError("a folder is names joined by /, none of them blank")
    if len(parts) > MAX_FOLDER_DEPTH:
        raise ValueError(f"a folder is at most {MAX_FOLDER_DEPTH} levels deep")
    if len(path) > MAX_FOLDER_CHARS:
        raise ValueError(f"a folder is at most {MAX_FOLDER_CHARS} characters")
    if any(not char.isprintable() for char in path):
        raise ValueError("a folder holds no control character")
    return path


@dataclass(frozen=True)
class DocumentRow:
    id: int
    slug: str
    title: str
    label: dict
    latest_version: int
    created_by: str
    created_at: datetime
    updated_by: str
    updated_at: datetime
    format: str = "markdown"
    archived_at: datetime | None = None
    archived_by: str | None = None
    sandboxed_at: datetime | None = None
    sandboxed_by: str | None = None
    folder: str | None = None


@dataclass(frozen=True)
class ImageRef:
    name: str
    sha256: str
    media_type: str
    size: int


@dataclass(frozen=True)
class VersionRow:
    id: int
    number: int
    title: str
    summary: str
    author: str
    created_at: datetime
    format: str = "markdown"
    body: str | None = None
    images: list[ImageRef] = field(default_factory=list)


@dataclass(frozen=True)
class KgDocument:
    slug: str
    title: str
    label: dict
    version: int
    author: str
    body: str
    updated_at: datetime
    format: str = "markdown"


@dataclass(frozen=True)
class Draft:
    content: dict[str, Any]
    images: dict[str, str]
    author_id: int
    label: dict | None = None
    latest: VersionRow | None = None

    @property
    def same_as_latest(self) -> bool:
        if self.latest is None:
            return False
        latest, content = self.latest, self.content
        shown = {image.name: image.sha256 for image in latest.images}
        same = (latest.title, latest.body, latest.format) == (content["title"], content["body"], content["format"])
        return same and shown == self.images


@dataclass(frozen=True)
class Saved:
    document: DocumentRow
    version: int
    created: bool
    changed: bool
    warnings: tuple[str, ...] = ()


class DocsDocumentSummary(BaseModel):
    """A document of a project, with its latest version."""

    slug: str
    title: str = Field(description="the title of its latest version")
    latest_version: int
    label: dict = Field(description="the label the document and every version and image of it carry")
    created_by: str
    created_at: datetime
    updated_by: str = Field(description="the author of its latest version")
    updated_at: datetime
    format: Format = Field("markdown", description="the format of its latest version")
    archived_at: datetime | None = Field(
        None, description="when it was archived: out of the list and the graph, read by its slug, no save; else null"
    )
    archived_by: str | None = Field(None, description="the login of whoever archived it")
    sandboxed_at: datetime | None = Field(
        None, description="when it was flagged as sandbox: out of the lists people see, unchanged otherwise"
    )
    sandboxed_by: str | None = Field(None, description="the login of whoever flagged it as sandbox")
    folder: str | None = Field(None, description="the folder it sits in, names joined by /; null at the top")


class DocsFolder(BaseModel):
    path: str = Field(description="the folder's whole path, names joined by /: pass it as folder to open it")
    name: str = Field(description="its own name, the last part of the path")
    documents: int = Field(description="the documents in it and in the folders under it")
    updated_at: datetime = Field(description="the newest change of a document in it")


class DocsFolderPage(BaseModel):
    folder: str = Field(description="the folder listed; empty for the top")
    folders: list[DocsFolder] = Field(
        description="the folders right under it, by name; only on the first page and without a search"
    )
    documents: list[DocsDocumentSummary] = Field(
        description="a page of its documents, the latest change first; with a search, of every folder under it too"
    )
    total: int = Field(description="every document the folder or the search holds, across all pages")
    next_cursor: str | None = Field(description="pass as cursor for the documents after these; null on the last page")


class DocsVersion(BaseModel):
    number: int
    title: str
    summary: str = Field(description="what the version changed; may be empty")
    author: str
    created_at: datetime
    format: Format = Field("markdown", description="markdown, or html for a page of its own")


class DocsImage(BaseModel):
    name: str = Field(description="the name the Markdown gives the image: ![alt](name)")
    sha256: str
    media_type: str
    size: int
    url: str = Field(description="GET of the image on this hub, for the document's readers")


class DocsVersionDetail(DocsVersion):
    body: str = Field(description="the version's Markdown, or its HTML page when the format is html")
    images: list[DocsImage] = Field(description="the images the version shows, by name; none for an HTML page")
    page_url: str | None = Field(
        None,
        description="for an HTML version, GET of the page on this hub, served under a sandbox for a frame of the web",
    )


class DocsDocument(DocsDocumentSummary):
    versions: list[DocsVersion] = Field(description="every version, the newest first")
    shown: DocsVersionDetail = Field(description="the version asked for, the latest by default")


class DocsImageRef(StrictModel):
    name: str = Field(min_length=1, max_length=MAX_IMAGE_NAME_CHARS, pattern=IMAGE_NAME)
    sha256: str = Field(pattern=SHA256, description="an image of the project, uploaded before")


class DocsSave(StrictModel):
    title: str = Field(min_length=1, max_length=MAX_TITLE_CHARS)
    body: str = Field(max_length=MAX_BODY_CHARS, description="the Markdown, or the HTML page when format is html")
    format: Format = Field("markdown", description="html saves the body as a page the hub serves in a sandbox")
    summary: str = Field("", max_length=MAX_SUMMARY_CHARS, description="what this version changes")
    images: list[DocsImageRef] = Field(default_factory=list, max_length=MAX_IMAGES)
    base_version: int | None = Field(
        None,
        ge=0,
        description="409 unless the document is at this version now, 0 unless it does not exist yet; left out, the "
        "save goes on top",
    )
    label: LabelIn | None = Field(None, description="a new document's label, an admin's choice; the project's if not")
    folder: str | None = Field(
        None,
        max_length=MAX_FOLDER_CHARS,
        description=f"the folder the document sits in, names joined by /, at most {MAX_FOLDER_DEPTH} deep; empty moves "
        "it to the top; left out, a new document starts at the top and one that exists stays where it is",
    )

    @field_validator("title")
    @classmethod
    def _title(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("a title is not blank")
        return value

    @field_validator("folder")
    @classmethod
    def _folder(cls, value: str | None) -> str | None:
        return None if value is None else folder_path(value)

    @field_validator("images")
    @classmethod
    def _names(cls, value: list[DocsImageRef]) -> list[DocsImageRef]:
        names = [image.name for image in value]
        twice = sorted({name for name in names if names.count(name) > 1})
        if twice:
            raise ValueError(f"each image is named once: {', '.join(twice)} is named twice")
        return value


class DocsSaved(BaseModel):
    document: DocsDocumentSummary
    version: int = Field(description="the latest version after the save")
    created: bool = Field(description="the save created the document")
    changed: bool = Field(description="false when the save changed nothing and no version was written")
    warnings: list[str] = Field(
        default_factory=list,
        description="what the knowledge graph leaves out of the document's YAML block, such as a type the project's "
        "ontology does not add, and how to fix it; the save stands",
    )


class DocsUploadedImage(BaseModel):
    sha256: str
    media_type: str = Field(description=f"one of {', '.join(IMAGE_TYPES)}, by the image's first bytes")
    size: int
    held: bool = Field(description="the project held this image already")


def summary_model(row: DocumentRow) -> DocsDocumentSummary:
    return DocsDocumentSummary(
        slug=row.slug,
        title=row.title,
        latest_version=row.latest_version,
        label=row.label,
        created_by=row.created_by,
        created_at=row.created_at,
        updated_by=row.updated_by,
        updated_at=row.updated_at,
        format=cast(Format, row.format),
        archived_at=row.archived_at,
        archived_by=row.archived_by,
        sandboxed_at=row.sandboxed_at,
        sandboxed_by=row.sandboxed_by,
        folder=row.folder,
    )


def version_model(row: VersionRow) -> DocsVersion:
    return DocsVersion(
        number=row.number,
        title=row.title,
        summary=row.summary,
        author=row.author,
        created_at=row.created_at,
        format=cast(Format, row.format),
    )


def image_url(project: str, slug: str, sha256: str) -> str:
    return f"/v1/x/docs/{quote(project, safe='')}/documents/{quote(slug, safe='')}/images/{sha256}"


def page_url(project: str, slug: str, number: int) -> str:
    return f"/v1/x/docs/{quote(project, safe='')}/documents/{quote(slug, safe='')}/page?version={number}"


def _image(project: str, slug: str, image: ImageRef) -> DocsImage:
    return DocsImage(
        name=image.name,
        sha256=image.sha256,
        media_type=image.media_type,
        size=image.size,
        url=image_url(project, slug, image.sha256),
    )


def detail_model(project: str, slug: str, row: VersionRow) -> DocsVersionDetail:
    images = [_image(project, slug, image) for image in row.images]
    page = page_url(project, slug, row.number) if row.format == "html" else None
    return DocsVersionDetail(**version_model(row).model_dump(), body=row.body or "", images=images, page_url=page)
