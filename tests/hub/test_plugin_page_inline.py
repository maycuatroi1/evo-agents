from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("fastapi", reason="needs the hub-server extra, evo-ak[hub-server]")

from evo_agents.hub.server.plugins.service.inline import inline_page
from evo_agents.hub.server.plugins.service.ui import kit_bytes

LEDGER = Path(__file__).resolve().parent.parent / "fixtures" / "core_plugins" / "northwind_ledger" / "ui" / "pages"


def reader(files: dict[str, str]):
    return lambda path: files[path].encode() if path in files else None


def page(html: str, files: dict[str, str], path: str = "board.html") -> str:
    return inline_page(html.encode(), path, reader(files), kit_bytes).decode()


def test_the_ledger_page_holds_the_kit_its_words_and_its_script_in_order_and_loads_no_file():
    files = {str(p.relative_to(LEDGER)): p.read_text(encoding="utf-8") for p in LEDGER.rglob("*") if p.is_file()}
    html = page(files["ledger.html"], files, "ledger.html")
    kit_js = kit_bytes("1", "evo-ui.js").decode()
    assert "<link" not in html.split("<style>", 1)[0] and 'src="ledger.js"' not in html
    assert ".evo-btn" in html and "window.evo = evo" in html and "Sổ cái" in html and "evo.route" in html
    assert kit_js.replace("</script", "<\\/script") in html
    head, body = html.split("</head>")
    assert head.index("window.evo = evo") < head.index('title: "Ledger"') < head.index("Sổ cái")
    assert head.index("Sổ cái") < head.index('evo.inlineLocales = ["en", "vi"];')
    assert "evo.route" not in head and body.index("evo.route") > body.index("</main>") > 0
    assert body.rstrip().endswith("</body>\n</html>")


def test_a_page_keeps_what_it_cannot_inline_as_it_wrote_it():
    files = {
        "app.js": "var a = 1;",
        "old.js": "if (x <!--y) {}",
        "theme.css": "body { color: red }",
        "sub/far.css": "body { background: url(dot.png) }",
        "sub/near.css": "p { margin: 0 }",
    }
    html = (
        '<html><head><link rel="stylesheet" href="theme.css" media="print">'
        '<link rel="stylesheet" href="sub/far.css"><link rel="stylesheet" href="sub/near.css">'
        '<link rel="icon" href="icon.png"><link rel="stylesheet" href="https://cdn.example/x.css">'
        '<link rel="alternate stylesheet" href="theme.css"><link rel="stylesheet" href="theme.css" disabled>'
        '<link rel="stylesheet" href="../up.css"><link rel="stylesheet" href="missing.css">'
        '<script type="module" src="app.js"></script><script src="old.js"></script>'
        '<script src="app.js?v=2"></script><script>inline()</script></head>'
        '<body><script src="app.js" async></script></body></html>'
    )
    out = page(html, files)
    assert '<style media="print">\nbody { color: red }\n</style>' in out
    assert '<link rel="stylesheet" href="sub/far.css">' in out and "p { margin: 0 }" in out
    for kept in (
        '<link rel="icon" href="icon.png">',
        '<link rel="alternate stylesheet" href="theme.css">',
        '<link rel="stylesheet" href="theme.css" disabled>',
        '<link rel="stylesheet" href="https://cdn.example/x.css">',
        '<link rel="stylesheet" href="../up.css">',
        '<link rel="stylesheet" href="missing.css">',
        '<script type="module" src="app.js"></script>',
        '<script src="old.js"></script>',
        '<script src="app.js?v=2"></script>',
        "<script>inline()</script>",
    ):
        assert kept in out, kept
    assert out.endswith("<body><script>\nvar a = 1;\n</script>\n</body></html>")


def test_text_that_would_close_its_tag_is_escaped():
    files = {"a.js": 'var s = "</script><b>";', "a.css": "/* </STYLE> */ p {}"}
    out = page('<link rel="stylesheet" href="a.css"><script src="a.js"></script>', files)
    assert out == '<style>\n/* <\\/STYLE> */ p {}\n</style><script>\nvar s = "<\\/script><b>";\n</script>'


def test_a_page_that_is_not_utf8_is_served_as_it_is():
    raw = b"<html>\xff<script src='a.js'></script></html>"
    assert inline_page(raw, "p.html", reader({"a.js": "x"}), kit_bytes) == raw


def test_a_page_in_a_directory_reads_its_files_beside_it_and_never_above_pages():
    files = {"tools/a.js": "one()", "a.js": "root()", "tools/i18n/en.js": "en()", "i18n/en.js": "wrong()"}
    html = '<script src="/v1/plugin-ui/kit/1/evo-ui.js"></script><script src="a.js"></script>'
    out = page(html + '<script src="../a.js"></script><script src="../../a.js"></script>', files, "tools/p.html")
    assert "one()" in out and "en()" in out and "root()" in out and "wrong()" not in out
    assert '<script src="../../a.js"></script>' in out
