"""A framed page's HTML with the styles and scripts it loads written into it: its frame has an opaque origin, whose
requests (origin ``null``) some browsers' request filters refuse, and each file is a round trip before the bridge."""

from __future__ import annotations

import json
import posixpath
import re
from collections.abc import Callable

from evo_agents.hub.server.plugins.models.ui import KIT_LOCALES, KIT_PREFIX

Read = Callable[[str], bytes | None]
ReadKit = Callable[[str, str], bytes | None]

TAG = re.compile(r"<link\b[^>]*>|<script\b([^>]*)>\s*</script\s*>", re.IGNORECASE)
ATTRIBUTE = re.compile(r"""([A-Za-z_:][-A-Za-z0-9_:.]*)(?:\s*=\s*("[^"]*"|'[^']*'|[^\s"'=<>`]+))?""")
BODY_END = re.compile(r"</body\s*>", re.IGNORECASE)
SCRIPT_END = re.compile(r"</(script)", re.IGNORECASE)
STYLE_END = re.compile(r"</(style)", re.IGNORECASE)
HTML_COMMENT = "<!--"  # opens an HTML-like comment in a classic script, which then runs past its </script>
STYLE_REFERENCES = re.compile(r"url\(|@import", re.IGNORECASE)
CLASSIC_TYPES = ("", "text/javascript", "application/javascript")
KIT_SCRIPT = "evo-ui.js"


def _escaped(match: re.Match[str]) -> str:
    return "<\\/" + match.group(1)


def _script(text: str) -> str:
    return f"<script>\n{SCRIPT_END.sub(_escaped, text)}\n</script>"


def _attributes(inner: str) -> dict[str, str]:
    found: dict[str, str] = {}
    for name, value in ATTRIBUTE.findall(inner):
        found.setdefault(name.lower(), value[1:-1] if value[:1] in "\"'" else value)
    return found


def _local(page_dir: str, href: str) -> str | None:
    if not href or "?" in href or "#" in href or ":" in href or href.startswith("/"):
        return None
    path = posixpath.normpath(posixpath.join(page_dir, href))
    return None if path == ".." or path.startswith(("../", "/")) else path


def _text(data: bytes | None) -> str | None:
    if data is None:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def inline_page(html: bytes, page: str, read: Read, read_kit: ReadKit) -> bytes:
    document = _text(html)
    if document is None:
        return html
    page_dir = posixpath.dirname(page)
    deferred: list[str] = []

    def file_of(href: str) -> tuple[str, str] | None:
        if href.startswith(KIT_PREFIX):
            version, _, name = href[len(KIT_PREFIX) :].partition("/")
            text = _text(read_kit(version, name)) if version and name and "/" not in name else None
            return (f"kit:{name}", text) if text is not None else None
        path = _local(page_dir, href)
        text = _text(read(path)) if path is not None else None
        return (path, text) if text is not None else None

    def style(tag: str) -> str:
        found = _attributes(tag[len("<link") : -1])
        rel = found.get("rel", "").lower().split()
        if "stylesheet" not in rel or "alternate" in rel or "disabled" in found or "href" not in found:
            return tag
        loaded = file_of(found["href"])
        if loaded is None:
            return tag
        path, text = loaded
        if not path.startswith("kit:") and posixpath.dirname(path) != page_dir and STYLE_REFERENCES.search(text):
            return tag
        media = found.get("media")
        opening = f'<style media="{media}">' if media and '"' not in media else "<style>"
        return f"{opening}\n{STYLE_END.sub(_escaped, text)}\n</style>"

    def script(tag: str, inner: str) -> str:
        found = _attributes(inner)
        if "src" not in found or found.get("type", "").strip().lower() not in CLASSIC_TYPES:
            return tag
        loaded = file_of(found["src"])
        if loaded is None or HTML_COMMENT in loaded[1]:
            return tag
        path, text = loaded
        written = [_script(text)]
        if path == f"kit:{KIT_SCRIPT}":
            inlined = []
            for locale in KIT_LOCALES:
                words = _text(read(posixpath.join(page_dir, "i18n", f"{locale}.js")))
                if words is not None and HTML_COMMENT not in words:
                    written.append(_script(words))
                    inlined.append(locale)
            written.append(_script(f"evo.inlineLocales = {json.dumps(inlined)};"))
        if "defer" in found or "async" in found:
            deferred.extend(written)
            return ""
        return "\n".join(written)

    def replace(match: re.Match[str]) -> str:
        tag = match.group(0)
        return script(tag, match.group(1)) if match.group(1) is not None else style(tag)

    document = TAG.sub(replace, document)
    if deferred:
        ends = list(BODY_END.finditer(document))
        at = ends[-1].start() if ends else len(document)
        document = document[:at] + "\n".join(deferred) + "\n" + document[at:]
    return document.encode("utf-8")
