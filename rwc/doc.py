"""`rwc doc`: reference pages from the comments in the source (spec 125).

What a definition is for is in the comment lines right above it, and what a
module is for in those at the start of its file. They are Markdown.
"""

from __future__ import annotations

import html
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

from . import __version__
from .diagnostics import CompileError, deep_recursion, too_deep
from .index import Index, Symbol
from .loader import directory_module_of, is_test_file, load_program, read_source
from .sema import Sema


@dataclass
class Entry:
    """A definition, or a part of one."""
    kind: str
    name: str
    code: str
    text: str
    members: list[Entry] = field(default_factory=list)


@dataclass
class ModuleDoc:
    name: str
    text: str
    entries: list[Entry]

    @property
    def summary(self) -> str:
        """The first sentence, for lists of modules."""
        first = self.text.split("\n\n")[0]
        return "" if first.startswith("```") else re.split(r"(?<=\.)\s", " ".join(first.split()))[0]


# ---------- reading the source ----------
def document(path: Path, name: str) -> ModuleDoc:
    """The public definitions of the file or directory module at `path`. Raises
    CompileError if it has errors."""
    if path.is_dir():
        root, source = path.parent / "rwc_doc.rw", f"import {path.name}\n"
    else:
        root, source = path, read_source(path)
    program = load_program(source, str(root))
    sema = Sema(program, str(root), require_main=False)
    with deep_recursion(lambda: too_deep(str(root))), program.locating_errors():
        index = Index(program, sema, {root.resolve(): source}, skip_root=path.is_dir())
        sema.analyze()
    key = program.root.imports[0].module if path.is_dir() else None
    mod = program.root if key is None else program.modules[key]

    def public(sym: Symbol) -> bool:
        return not sym.name.startswith("_") and sym.name != "main" and (not mod.public or sym.name in mod.public)

    found = sorted(filter(public, index.defs[key].values()), key=lambda s: s.line)
    entries = [_entry(index, sym) for sym in found]
    for impl in mod.impls:
        sym = Symbol("impl", impl.trait.name, key, impl.line, impl.col, impl)
        entries.append(Entry("impl", impl.trait.name, index.header(sym), tidy(index.comment(sym))))
    return ModuleDoc(name, tidy(index.comment(index.modules[key])), entries)


def _entry(index: Index, sym: Symbol) -> Entry:
    parts = [m for m in sym.members.values() if not m.name.startswith("_") and m.kind in ("field", "variant", "method")]
    members = [Entry(m.kind, m.name, index.header(m), tidy(index.comment(m))) for m in parts]
    code = index.header(sym)
    inside = [m.code for m in members if m.kind != "method"]
    if inside:
        code = "\n    ".join([code + ":", *inside])
    return Entry(sym.kind, sym.name, code, tidy(index.comment(sym)), members)


def tidy(comment: str) -> str:
    """A comment as Markdown: after an empty line, lines that are indented by
    two spaces or more are code."""
    blocks: list[tuple[bool, list[str]]] = []
    fenced = False
    start = True
    for line in comment.split("\n"):
        if line.lstrip().startswith("```"):
            fenced = not fenced
        code = not fenced and line.startswith("  ")
        if not line.strip() and not fenced:
            start = True
            if blocks:
                blocks[-1][1].append("")
            continue
        if start and not (blocks and blocks[-1][0] and code):
            blocks.append((code, []))
        elif blocks and blocks[-1][0] and not code:
            blocks.append((False, []))
        blocks[-1][1].append(line)
        start = False
    out = []
    for code, lines in blocks:
        while lines and not lines[-1]:
            lines.pop()
        if code:
            indent = min(len(ln) - len(ln.lstrip()) for ln in lines if ln)
            lines = ["```rw", *(ln[indent:] for ln in lines), "```"]
        out.append("\n".join(lines))
    return "\n\n".join(out)


def find_modules(paths: Iterable[str]) -> Iterator[tuple[Path, str]]:
    """Every module in `paths`, with a name that is unique among them. Tests are
    left out, unless they are given by name."""
    done: dict[Path, None] = {}
    names: dict[str, int] = {}
    for given in map(Path, paths):
        if given.is_dir():
            files = [p for p in sorted(given.rglob("*.rw")) if p.is_file() and not is_test_file(p) and not any(
                part.startswith(".") for part in p.relative_to(given).parts)]
        else:
            files = [given]
        for file in files:
            path = directory_module_of(file) or file
            if path.resolve() in done:
                continue
            done[path.resolve()] = None
            inside = path.relative_to(given) if given.is_dir() and path != given else Path(path.resolve().name)
            name = ".".join(inside.with_suffix("").parts)
            names[name] = names.get(name, 0) + 1
            yield path, name if names[name] == 1 else f"{name}-{names[name]}"


_GROUPS = [
    ("Types", ("class", "enum", "trait", "type alias")),
    ("Functions", ("function",)),
    ("Constants", ("constant",)),
    ("Implementations", ("impl",)),
]


def _groups(doc: ModuleDoc) -> Iterator[tuple[str, list[Entry]]]:
    for title, kinds in _GROUPS:
        found = [e for e in doc.entries if e.kind in kinds]
        if found:
            yield title, found


def _details(entry: Entry) -> list[Entry]:
    """The fields and variants that have a comment."""
    return [m for m in entry.members if m.kind != "method" and m.text]


# ---------- Markdown ----------
def to_markdown(doc: ModuleDoc) -> str:
    out = [f"# {doc.name}", doc.text]

    def show(entry: Entry, level: str, name: str) -> None:
        if entry.kind != "impl":
            out.append(f"{level} {name}")
        out.extend([f"```rw\n{entry.code}\n```", entry.text])
        out.extend("- `{}`: {}".format(m.name, m.text.replace("\n", "\n  ")) for m in _details(entry))
        for m in entry.members:
            if m.kind == "method":
                show(m, level + "#", f"{entry.name}.{m.name}")

    for title, entries in _groups(doc):
        out.append(f"## {title}")
        for entry in entries:
            show(entry, "###", entry.name)
    return "\n\n".join(filter(None, out)) + "\n"


def index_markdown(docs: list[ModuleDoc]) -> str:
    rows = [f"| [{d.name}]({d.name}.md) | {d.summary.replace('|', chr(92) + '|')} |" for d in docs]
    return "\n".join(["# Modules", "", "| Module | |", "|---|---|", *rows, ""])


# ---------- HTML ----------
_INLINE = re.compile(r"`([^`]+)`|\[([^\]]+)\]\(([^)\s]+)\)|\*\*([^*]+)\*\*")
_SAFE_LINK = re.compile(r"(https?:|mailto:|[^:]*$)")


def _inline(text: str) -> str:
    out = []
    at = 0
    for m in _INLINE.finditer(text):
        out.append(html.escape(text[at:m.start()]))
        at = m.end()
        if m[1] is not None:
            out.append(f"<code>{html.escape(m[1])}</code>")
        elif m[2] is not None and _SAFE_LINK.match(m[3]):
            out.append(f'<a href="{html.escape(m[3])}">{html.escape(m[2])}</a>')
        elif m[4] is not None:
            out.append(f"<strong>{html.escape(m[4])}</strong>")
        else:
            out.append(html.escape(m[0]))
    return "".join([*out, html.escape(text[at:])])


def to_html(markdown: str) -> str:
    """The parts of Markdown that comments use: paragraphs, lists, and code."""
    out: list[str] = []
    lines = markdown.split("\n")
    i = 0
    while i < len(lines):
        line = lines[i]
        i += 1
        if not line.strip():
            continue
        if line.startswith("```"):
            end = next((n for n in range(i, len(lines)) if lines[n].startswith("```")), len(lines))
            out.append(f"<pre><code>{html.escape(chr(10).join(lines[i:end]))}</code></pre>")
            i = end + 1
            continue
        block = [line]
        while i < len(lines) and lines[i].strip() and not lines[i].startswith("```"):
            block.append(lines[i])
            i += 1
        text: list[str] = []
        items: list[str] = []
        ordered = False
        for ln in block:
            m = re.match(r"(?:[-*]|(\d+)\.) +(.*)", ln)
            if m:
                if not items:
                    ordered = m[1] is not None
                items.append(m[2])
            elif items:
                items[-1] += "\n" + ln.strip()
            else:
                text.append(ln)
        if text:
            out.append(f"<p>{_inline(chr(10).join(text))}</p>")
        if items:
            tag = "ol" if ordered else "ul"
            out.append(f"<{tag}>{''.join(f'<li>{_inline(x)}</li>' for x in items)}</{tag}>")
    return "\n".join(out)


_STYLE = """\
:root { color-scheme: light dark; --line: light-dark(#d8dee4, #373e47); --soft: light-dark(#f6f8fa, #1c2128); }
* { box-sizing: border-box; }
body { margin: 0; font: 16px/1.6 system-ui, sans-serif; display: flex; }
nav { width: 16rem; flex: none; height: 100vh; position: sticky; top: 0; overflow: auto; padding: 1.5rem;
  border-right: 1px solid var(--line); font-size: .9rem; }
nav ul { list-style: none; margin: 0 0 1rem; padding: 0; }
nav ul ul { margin: 0; padding-left: 1rem; }
main { min-width: 0; max-width: 52rem; padding: 1.5rem 2rem 4rem; }
a { color: light-dark(#0969da, #6cb6ff); text-decoration: none; }
a:hover { text-decoration: underline; }
code, pre { font: .875em/1.5 ui-monospace, monospace; background: var(--soft); border-radius: 4px; }
code { padding: .1em .3em; overflow-wrap: anywhere; }
pre { padding: .75rem 1rem; overflow: auto; }
pre code { padding: 0; overflow-wrap: normal; }
h2 { border-bottom: 1px solid var(--line); margin-top: 2.5rem; }
h3, h4 { margin-bottom: .5rem; scroll-margin-top: 1rem; }
.method { margin-left: 1.5rem; }
table { border-collapse: collapse; }
td { border-bottom: 1px solid var(--line); padding: .4rem 1rem .4rem 0; vertical-align: top; }
@media (max-width: 48rem) { body { display: block; }
  nav { width: auto; height: auto; position: static; border: 0; border-bottom: 1px solid var(--line); } }
"""


def _page(title: str, nav: str, body: str) -> str:
    return f"""\
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="generator" content="rwc {__version__}">
<title>{html.escape(title)}</title>
<style>
{_STYLE}</style>
</head>
<body>
<nav>
{nav}
</nav>
<main>
{body}
</main>
</body>
</html>
"""


def _nav(docs: list[ModuleDoc], current: ModuleDoc | None) -> str:
    out = ["<ul>", '<li><a href="index.html">Modules</a></li>']
    for d in docs:
        out.append(f'<li><a href="{html.escape(d.name)}.html">{html.escape(d.name)}</a>')
        if d is current:
            names = [e.name for _, entries in _groups(d) for e in entries if e.kind != "impl"]
            out.append("<ul>" + "".join(f'<li><a href="#{n}">{n}</a></li>' for n in names) + "</ul>")
        out.append("</li>")
    return "\n".join([*out, "</ul>"])


def module_html(doc: ModuleDoc, docs: list[ModuleDoc]) -> str:
    out = [f"<h1>{html.escape(doc.name)}</h1>", to_html(doc.text)]

    def show(entry: Entry, tag: str, name: str) -> None:
        if entry.kind != "impl":
            out.append(f'<{tag} id="{name}"><a href="#{name}">{name}</a></{tag}>')
        out.extend([f"<pre><code>{html.escape(entry.code)}</code></pre>", to_html(entry.text)])
        details = _details(entry)
        if details:
            out.append("<ul>" + "".join(
                f"<li><code>{m.name}</code>{to_html(m.text)}</li>" for m in details) + "</ul>")
        for m in entry.members:
            if m.kind == "method":
                out.append('<div class="method">')
                show(m, "h4", f"{entry.name}.{m.name}")
                out.append("</div>")

    for title, entries in _groups(doc):
        out.append(f"<h2>{title}</h2>")
        for entry in entries:
            show(entry, "h3", entry.name)
    return _page(doc.name, _nav(docs, doc), "\n".join(filter(None, out)))


def index_html(docs: list[ModuleDoc]) -> str:
    rows = "".join(f'<tr><td><a href="{html.escape(d.name)}.html">{html.escape(d.name)}</a></td>'
                   f"<td>{_inline(d.summary)}</td></tr>\n" for d in docs)
    return _page("Modules", _nav(docs, None), f"<h1>Modules</h1>\n<table>\n{rows}</table>")


def write(docs: list[ModuleDoc], out: Path, markdown: bool) -> list[Path]:
    """Write a page for each module, and one that lists them."""
    docs = sorted(docs, key=lambda d: d.name)
    pages = {f"{d.name}.md": to_markdown(d) for d in docs} if markdown else {
        f"{d.name}.html": module_html(d, docs) for d in docs}
    pages["index.md" if markdown else "index.html"] = index_markdown(docs) if markdown else index_html(docs)
    out.mkdir(parents=True, exist_ok=True)
    for name, text in pages.items():
        (out / name).write_text(text, encoding="utf-8")
    return [out / name for name in pages]


def build(paths: list[str]) -> Iterator[ModuleDoc | CompileError]:
    """The documentation of each module in `paths` that has something public."""
    for path, name in find_modules(paths):
        try:
            doc = document(path, name)
        except CompileError as e:
            yield e
            continue
        if doc.entries:
            yield doc
