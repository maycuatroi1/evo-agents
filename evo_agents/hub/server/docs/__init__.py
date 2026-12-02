"""The feature docs: a project's documents on the hub, Markdown with images or HTML pages, each save a version
(``docs/hub.md``, section Docs).

A document is Markdown under a slug of the project, or an HTML page (a version of format ``html``): the hub serves a
page from its own origin under a Content-Security-Policy whose sandbox gives it an opaque origin, as it serves an
interactive answer of a chat, and the web shows it in a sandboxed frame; a page shows no image of the project but
embeds its own. Each save is the next version of it, never changed after, with its
title, its body, what it changed and who wrote it; a save that changes nothing writes nothing. An image a document
shows is uploaded to the hub's own blob store first (``images``): a PNG, JPEG, WebP or GIF image of at most
MAX_IMAGE_BYTES, checked by its first bytes and kept once per project by its SHA-256. A version names the images it
shows by the names its Markdown gives them (``![Board](shots/board.png "Caption")``), and the hub serves each image to
the readers of the document from its own origin; the web never loads an image from anywhere else.

The routes are under /v1/x/docs/<project>/ (``routes``) for members with a grant on a project the feature is on in:
readers read, writers create documents, save versions and upload images. A document carries a label, the project's by
default or one an admin gives it when creating it, and every version and image of it is read under that label through
the sink X-Evo-Sink names, else the project's hub sink, as plans are read. The hub's web shows them on the feature's
native pages (``PAGES``): the documents, a document read at any version with its images, its history, and the editor.
``evo-agents hub docs list|show|put|history`` is their client: ``put`` uploads the images a Markdown file names beside
it and saves the file as the next version, or saves an ``.html`` file as a page. The tool ``docs__read`` of the hub's /mcp reads them for the agent of a run.
The project's knowledge graph holds the latest version of each document, under its label (``kg``, source
``plugin.docs``; a page's text as ``page_text`` reads it), so ``kg_search`` finds a document by what it says.

The hub imports this package for the manifest only. Its modules are in layers (contract ``hub-docs-layers``): the
routes (``routes``), the tool (``agent``) and the graph's source (``kg``) call the ``service``, which checks and
decides, and ``images``, which keeps and serves the images; both read and write through the ``repository``, which
holds every SQL statement and saves a document as a ``VersionedStore``; ``models`` (the error, the rows and the API's
models) and ``page_text`` import none of them.
"""

from evo_agents.hub.server.base.tools import Tool, Tools
from evo_agents.hub.tables.areas.docs import MAX_IMAGE_BYTES, SLUG

SERVER = "evo_agents.hub.server.docs.routes"
AGENT = "evo_agents.hub.server.docs.agent"
KG = "evo_agents.hub.server.docs.kg"

READ_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "document": {
            "type": "string",
            "pattern": SLUG,
            "description": "the document's slug; left out: the documents of the project",
        },
        "version": {"type": "integer", "minimum": 1, "description": "a version's number; the latest when left out"},
    },
}
TOOLS = Tools(
    AGENT,
    Tool(
        "read",
        "Read the project's docs",
        "Read a document of the project: without document, the list of documents; with it, a version (the latest unless "
        "version names one) as Markdown with its title, author and the images it shows, each by its name, or the "
        "source of an HTML page.",
        READ_SCHEMA,
    ),
)

TABLES = (
    ("docs_documents", "A project's documents, the latest version of each and the label each carries"),
    ("docs_versions", "Each save of a document, Markdown or an HTML page, never changed after"),
    ("docs_images", "The images uploaded for a project's documents, once each by SHA-256"),
    ("docs_version_images", "The images a version shows, by the name its Markdown gives each"),
)

# The native pages of the hub's web (web/src/app/(app)/p/[project]/x/docs, web/src/components/docs): the documents, with
# a document's pages under it, in the project's menu.
PAGES = {"documents": {"title": "Docs", "icon": "book-open", "description": "The project's documents"}}

MANIFEST = {
    "id": "docs",
    "version": "1.2.0",
    "publisher": "evo-agents",
    "tier": "core",
    "name": "Docs",
    "description": "A project's documents: Markdown with images or HTML pages, each save a version, read and written "
    "by its members.",
    "engines": {"evo-agents": ">=0.20"},
    "plugin_api": 1,
    "contributes": {
        "mcp_tools": TOOLS.contributions(),
        "routes": [{"name": "documents", "title": "The documents of a project", "python": f"{SERVER}:router"}],
        "kg_sources": [
            {"name": "documents", "title": "The latest version of each document", "python": f"{KG}:kg_source"}
        ],
        "tables": [{"name": name, "title": title} for name, title in TABLES],
        "pages": [{"name": name, **page} for name, page in PAGES.items()],
    },
}

__all__ = ["MANIFEST", "MAX_IMAGE_BYTES"]
