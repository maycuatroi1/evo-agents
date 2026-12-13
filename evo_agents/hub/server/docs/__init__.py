"""The feature docs: a project's Markdown documents and HTML pages on the hub, versioned (``docs/hub.md``, Docs)."""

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

PAGES = {
    "documents": {"title": "Docs", "icon": "book-open", "description": "The project's documents", "area": "knowledge"}
}

MANIFEST = {
    "id": "docs",
    "version": "1.2.1",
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
