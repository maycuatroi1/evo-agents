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
        "offset": {
            "type": "integer",
            "minimum": 0,
            "description": "with document: the first character to return, counted in Unicode code points; 0 when left out; above 0 needs version",
        },
        "max_chars": {
            "type": "integer",
            "minimum": 1,
            "description": "with document: at most this many characters (code points) from offset; to the end when left out, but without offset and max_chars a body over 20000 characters returns its first 20000",
        },
    },
}
TOOLS = Tools(
    AGENT,
    Tool(
        "read",
        "Read the project's docs",
        "Read a document of the project: without document, the list of documents; with it, a version (the latest unless "
        "version names one) as Markdown with its title, author and the images it shows, each by its name, or the "
        "source of an HTML page. With offset or max_chars it returns that range of the body, "
        "states the range and the total length, and names the version, the offset and the max_chars to read next; an offset above 0 needs version, "
        "so pages never mix versions. Without either, a body of 20000 characters or fewer comes back whole; a longer one "
        "returns its first 20000 characters, with the version, offset and max_chars (20000) to read on.",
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
    "version": "1.3.0",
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
