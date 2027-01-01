"""`rwc doc` (spec 125)."""

from __future__ import annotations

from html.parser import HTMLParser
from pathlib import Path

import pytest

from rwc import doc
from rwc.cli import main

STDLIB = Path(__file__).resolve().parent.parent / "stdlib"

GEO = '''\
# Geometry on a grid. Nothing is checked.
#
#   import geo
#
#   geo.area(geo.Rect(2, 3))

# Not about the next definition.

LIMIT: int = 100

# A rectangle with `w < h`.
#
# - one
#   more
# - two
class Rect:
    w: int
    # Counted downwards.
    h: int
    _cache: int

    # On its side.
    def turned(self) -> Rect:
        return Rect(self.h, self.w, 0)

    def _hidden(self) -> int:
        return 1

enum Shape:
    # No area.
    Dot
    Box(Rect)

trait Area:
    # In cells.
    def area(self) -> int

# Needs no work.
impl Area for Rect:
    def area(self) -> int:
        return self.w * self.h

# <b>Bold</b> & [site](https://example.com/?a=1&b="2"), [bad](javascript:alert).
def area(r: Rect, scale: int = 1,
         *more: int) -> int:
    return r.area() * scale

def _private() -> int:
    return 1

def main() -> int:
    return 0
'''


@pytest.fixture
def geo(tmp_path: Path) -> doc.ModuleDoc:
    (tmp_path / "geo.rw").write_text(GEO)
    return doc.document(tmp_path / "geo.rw", "geo")


def test_entries(geo):
    assert geo.text == "Geometry on a grid. Nothing is checked.\n\n```rw\nimport geo\n\ngeo.area(geo.Rect(2, 3))\n```"
    assert geo.summary == "Geometry on a grid."
    assert [(e.kind, e.name) for e in geo.entries] == [
        ("constant", "LIMIT"), ("class", "Rect"), ("enum", "Shape"), ("trait", "Area"), ("function", "area"),
        ("impl", "Area")]
    limit, rect, shape, trait, area, impl = geo.entries
    assert limit.code == "LIMIT: int = 100" and limit.text == ""
    assert rect.code == "class Rect:\n    w: int\n    h: int"
    assert [(m.name, m.text) for m in rect.members] == [
        ("w", ""), ("h", "Counted downwards."), ("turned", "On its side.")]
    assert shape.code == "enum Shape:\n    Dot\n    Box(Rect)"
    assert trait.members[0].code == "def area(self) -> int"
    assert area.code == "def area(r: Rect, scale: int = 1, *more: int) -> int"
    assert (impl.code, impl.text) == ("impl Area for Rect", "Needs no work.")


def test_markdown(geo):
    text = doc.to_markdown(geo)
    assert text.startswith("# geo\n\nGeometry on a grid.")
    assert "### Rect\n\n```rw\nclass Rect:\n    w: int\n    h: int\n```\n\nA rectangle with `w < h`." in text
    assert "- `h`: Counted downwards." in text
    assert "#### Rect.turned\n\n```rw\ndef turned(self) -> Rect\n```\n\nOn its side." in text
    assert "_hidden" not in text and "_private" not in text and "_cache" not in text


class Balanced(HTMLParser):
    """Checks that the tags of a page match, and collects ids and links."""

    def __init__(self) -> None:
        super().__init__()
        self.open: list[str] = []
        self.ids: list[str] = []
        self.links: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag not in ("meta",):
            self.open.append(tag)
        self.ids += [v for k, v in attrs if k == "id"]
        self.links += [v for k, v in attrs if k == "href"]

    def handle_endtag(self, tag):
        assert self.open.pop() == tag


def parse(page: str) -> Balanced:
    parser = Balanced()
    parser.feed(page)
    parser.close()
    assert parser.open == []
    return parser


def test_html(geo):
    page = doc.module_html(geo, [geo])
    found = parse(page)
    assert {"Rect", "Rect.turned", "Shape", "Area.area", "area", "LIMIT"} <= set(found.ids)
    assert len(found.ids) == len(set(found.ids))
    assert "&lt;b&gt;Bold&lt;/b&gt; &amp; " in page
    assert 'https://example.com/?a=1&b="2"' in found.links
    assert not any(link.startswith("javascript") for link in found.links)
    assert "<ul><li>one\nmore</li><li>two</li></ul>" in page
    assert "<code>w &lt; h</code>" in page


def test_standard_library(tmp_path):
    docs = list(doc.build([str(STDLIB)]))
    assert {d.name for d in docs} == {p.stem for p in STDLIB.glob("*.rw")}
    assert all(d.summary for d in docs)
    written = doc.write(docs, tmp_path / "site", markdown=False)
    pages = {p.name: parse(p.read_text()) for p in written}
    for name, page in pages.items():
        for link in page.links:
            if "://" not in link:
                file, _, anchor = link.partition("#")
                assert not anchor or anchor in pages[file or name].ids, link
                assert not file or file in pages, link


def test_directories_and_pub(tmp_path):
    (tmp_path / "shapes").mkdir()
    (tmp_path / "shapes" / "a.rw").write_text("# Shapes.\n\npub def one() -> int:\n    return two()\n")
    (tmp_path / "shapes" / "b.rw").write_text(
        "# Two.\npub def two() -> int:\n    return 2\n\ndef three() -> int:\n    return 3\n")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "geo.rw").write_text("def f() -> int:\n    return 1\n")
    (tmp_path / "test_x.rw").write_text("def test_a() -> void:\n    assert true\n")
    (tmp_path / "only_main.rw").write_text("def main() -> int:\n    return 0\n")
    docs = {d.name: d for d in doc.build([str(tmp_path)])}
    assert list(docs) == ["shapes", "sub.geo"]
    assert docs["shapes"].text == "Shapes."
    assert [(e.name, e.text) for e in docs["shapes"].entries] == [("one", ""), ("two", "Two.")]


@pytest.mark.parametrize("comment, markdown", [
    ("", ""),
    ("one\ntwo", "one\ntwo"),
    ("one\n  two", "one\n  two"),
    ("one\n\n    a\n\n      b\n\ntwo", "one\n\n```rw\na\n\n  b\n```\n\ntwo"),
    ("one\n\n  a\ntwo", "one\n\n```rw\na\n```\n\ntwo"),
    ("```\n  a\n\n  b\n```\nend", "```\n  a\n\n  b\n```\nend"),
])
def test_tidy(comment, markdown):
    assert doc.tidy(comment) == markdown


def test_command(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "geo.rw").write_text(GEO)
    assert main(["doc"]) == 0
    assert sorted(p.name for p in (tmp_path / "doc").iterdir()) == ["geo.html", "index.html"]
    assert main(["doc", "--format", "markdown", "-o", "out", "geo.rw"]) == 0
    assert "[geo](geo.md) | Geometry on a grid." in (tmp_path / "out" / "index.md").read_text()
    (tmp_path / "bad.rw").write_text("def f() -> int:\n    return x\n")
    capsys.readouterr()
    assert main(["doc"]) == 1
    assert "undefined variable: x" in capsys.readouterr().err
    assert main(["doc", "nothing.rw"]) == 1
    assert "no such file" in capsys.readouterr().err
