"""`rwc lsp`: a language server on standard input and output (spec 121).

It speaks the Language Server Protocol 3.17, https://microsoft.github.io/language-server-protocol/,
without any library. Each request is answered from an Analysis of the program
that the file belongs to, which is made again after a change.
"""

from __future__ import annotations

import json
import os
import queue
import re
import sys
import threading
import traceback
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO
from urllib.parse import quote, unquote, urlsplit

from . import __version__
from . import types as T
from .diagnostics import CompileError, Diagnostic, deep_recursion, too_deep
from .formatter import format_source
from .index import PLACEHOLDER, Index, Symbol
from .lexer import KEYWORDS, LexerError
from .loader import directory_module_of, is_test_file, load_program, module_files, read_source, stdlib_dir
from .manifest import load_package
from .parser import ParserError
from .sema import BUILTIN_TYPES, Sema

Json = Any

# Names from the specification.
_SEVERITY = {"error": 1, "warning": 2}
_COMPLETION_KIND = {"method": 2, "function": 3, "builtin": 3, "field": 5, "variable": 6, "parameter": 6, "class": 7,
                    "trait": 8, "module": 9, "enum": 13, "keyword": 14, "variant": 20, "constant": 21,
                    "type": 22, "type alias": 22, "type parameter": 25}
_SYMBOL_KIND = {"class": 5, "method": 6, "field": 8, "enum": 10, "trait": 11, "function": 12, "constant": 14,
                "variant": 22, "type alias": 26}
_METHOD_NOT_FOUND, _INVALID_PARAMS, _INTERNAL_ERROR, _REQUEST_FAILED = -32601, -32602, -32603, -32803

# Names that only mean something in some places, so they are not in KEYWORDS.
_WORDS = ("Callable", "Channel", "Dict", "Never", "Self", "chan_recv", "chan_send", "impl", "pass", "ptr", "pub",
          "range", "select", "timeout", "trait", "tuple")

_IDENT = re.compile(r"[^\W\d]\w*\Z")


class RequestError(Exception):
    """What the editor shows instead of a result."""

    def __init__(self, message: str, code: int = _REQUEST_FAILED) -> None:
        super().__init__(message)
        self.code = code


# ---------- positions ----------
def path_of(uri: str) -> Path:
    parts = urlsplit(uri)
    if parts.scheme != "file":
        raise RequestError(f"not a file: {uri}", _INVALID_PARAMS)
    return Path(unquote(parts.path)).resolve()


def uri_of(path: Path | str) -> str:
    return "file://" + quote(str(Path(path).resolve()))


def _utf16(text: str) -> int:
    """The length of `text` in the units of the protocol."""
    return len(text) + sum(c > "\uffff" for c in text)


def _from_utf16(text: str, units: int) -> int:
    """The index in `text` after that many units."""
    for i, c in enumerate(text):
        if units <= 0:
            return i
        units -= 2 if c > "\uffff" else 1
    return len(text)


# ---------- analysis ----------
@dataclass
class Analysis:
    """What the compiler knows about a program. `index` is None if the program
    could not be parsed."""

    diagnostics: list[Diagnostic]
    index: Index | None = None


def analyze(path: Path, sources: dict[Path, str], directory: Path | None = None) -> Analysis:
    """Check the file at `path`, or the directory module it is in."""
    if directory is not None:
        # As a file next to the directory would see it, like `rwc check`.
        name, text = str(directory.parent / "rwc_check.rw"), f"import {directory.name}\n"
        sources = {**sources, Path(name).resolve(): text}
    else:
        name, text = str(path), read_source(path, sources)
    try:
        program = load_program(text, name, sources)
    except CompileError as e:
        return Analysis(list(e.diagnostics))
    sema = Sema(program, name, require_main=False)
    try:
        with deep_recursion(lambda: too_deep(name)):
            index = Index(program, sema, sources, skip_root=directory is not None)
            try:
                found = sema.analyze().warnings
            except CompileError as e:
                found = list(e.diagnostics)
            index.resolve()
    except CompileError as e:
        return Analysis(list(e.diagnostics))
    return Analysis([program.relocate(d) for d in found], index)


class Workspace:
    """The open files, and the analyses that are still valid."""

    def __init__(self) -> None:
        self.root: Path | None = None
        self.open: dict[Path, str] = {}
        self._valid: dict[Path, Analysis] = {}
        # The last analysis with an index, for while the program does not parse.
        self._usable: dict[Path, Analysis] = {}
        self._directories: dict[Path, Path] = {}

    def changed(self) -> None:
        self._valid = {}

    def has(self, path: Path) -> bool:
        return path in self.open or path.is_file()

    def text(self, path: Path) -> str:
        try:
            return read_source(path, self.open)
        except (OSError, UnicodeDecodeError) as e:
            raise RequestError(f"cannot read {path}: {e}") from e

    def _directory(self, path: Path) -> Path | None:
        """The directory module `path` is in. It stays one while a file of it
        does not parse."""
        found = directory_module_of(path, self.open) or self._directories.get(path.parent)
        if found is None or path not in module_files(path.parent):
            return None
        self._directories[path.parent] = found
        return found

    def analysis(self, path: Path) -> Analysis:
        target = self._directory(path) or path
        if target not in self._valid:
            self.text(path)
            result = analyze(path, self.open, target if target != path else None)
            self._valid[target] = result
            if result.index is not None:
                self._usable[target] = result
        return self._valid[target]

    def index(self, path: Path) -> Index | None:
        """The index for `path`, perhaps of an earlier text."""
        found = self.analysis(path)
        usable = found if found.index is not None else self._usable.get(self._directory(path) or path)
        return usable.index if usable else None

    def files(self) -> Iterator[Path]:
        """Every `.rw` file of the workspace."""
        if self.root is None:
            return
        for directory, subdirs, names in os.walk(self.root):
            subdirs[:] = sorted(d for d in subdirs if not d.startswith(".") and d not in ("node_modules", "target"))
            for name in sorted(names):
                if name.endswith(".rw"):
                    yield (Path(directory) / name).resolve()

    def references(self, symbol: Symbol, index: Index) -> dict[Path, dict[tuple[int, int], int]]:
        """Where the name of `symbol` is written: file -> (line, column) -> length."""
        name, home = identity(symbol, index)
        found: dict[Path, dict[tuple[int, int], int]] = {}
        indexes = [index]
        if symbol.kind not in _LOCAL:
            word = re.compile(rf"\b{re.escape(symbol.name)}\b")
            for path in self.files():
                try:
                    if word.search(read_source(path, self.open)):
                        other = self.analysis(path).index
                        if other is not None and other not in indexes:
                            indexes.append(other)
                except (OSError, UnicodeDecodeError, RequestError):
                    continue
        for ix in indexes:
            for (module, line, col), sym in ix.uses.items():
                if identity(sym, ix) == (name, home) and ix.written(module, line, col) == name:
                    file, n = ix.place(module, line)
                    found.setdefault(Path(file).resolve(), {})[(n, col)] = len(name)
        return found


_LOCAL = ("variable", "parameter", "type parameter", "alias")


def identity(symbol: Symbol, index: Index) -> tuple[str, Any]:
    """What tells a symbol from others, also in another index."""
    s = symbol.group()
    if s.line == 0:
        return s.name, None if s.kind == "builtin" else id(s)
    file, line = index.place(s.module, s.line)
    return s.name, (Path(file).resolve(), line, s.col)


# ---------- the server ----------
Handler = Callable[["Server", Any], Json]
_REQUESTS: dict[str, Handler] = {}


def _on(method: str) -> Callable[[Handler], Handler]:
    def add(f: Handler) -> Handler:
        _REQUESTS[method] = f
        return f
    return add


class Server:
    def __init__(self, reader: BinaryIO, writer: BinaryIO) -> None:
        self.reader = reader
        self.writer = writer
        self.workspace = Workspace()
        self.pulls_diagnostics = False
        self.watches_files = False
        self.initialized = False
        self.stopping = False
        self._messages: queue.Queue[Json | None] = queue.Queue()
        self._stale = False   # the published diagnostics are out of date

    # ---------- messages ----------
    def _read(self) -> None:
        """Put the messages from the editor in the queue; None at the end."""
        try:
            while True:
                length = None
                while line := self.reader.readline().strip():
                    name, _, value = line.partition(b":")
                    if name.lower() == b"content-length":
                        length = int(value)
                if length is None:
                    break
                message = json.loads(self.reader.read(length))
                self._messages.put(message)
                if message.get("method") == "exit":
                    return   # do not wait for more input while Python exits
        except (OSError, ValueError) as e:
            print(f"rwc lsp: cannot read a message: {e}", file=sys.stderr)
        self._messages.put(None)

    def send(self, message: Json) -> None:
        body = json.dumps({"jsonrpc": "2.0", **message}, ensure_ascii=False).encode()
        self.writer.write(b"Content-Length: %d\r\n\r\n%s" % (len(body), body))
        self.writer.flush()

    def serve(self) -> int:
        """Answer until `exit`; the exit status."""
        threading.Thread(target=self._read, daemon=True).start()
        while True:
            try:
                # Publish when there is nothing else to do, so that typing
                # does not wait for the analysis of every letter.
                message = self._messages.get(timeout=0.15 if self._stale else None)
            except queue.Empty:
                self._stale = False
                self._guarded(self._publish)
                continue
            if message is None or message.get("method") == "exit":
                return 0 if self.stopping else 1
            self.handle(message)

    def _guarded(self, f: Callable[[], Json]) -> Json:
        """The fields of a response: the result of `f`, or why there is none."""
        try:
            return {"result": f()}
        except RequestError as e:
            return {"error": {"code": e.code, "message": str(e)}}
        except Exception as e:   # noqa: BLE001 - one bad request must not end the session
            traceback.print_exc()
            return {"error": {"code": _INTERNAL_ERROR, "message": f"{type(e).__name__}: {e}"}}

    def handle(self, message: Json) -> None:
        method = message.get("method")
        if method is None:
            return   # the answer to a request of the server
        handler = _REQUESTS.get(method)
        is_request = "id" in message
        if handler is None:
            answer = {"error": {"code": _METHOD_NOT_FOUND, "message": f"unknown method: {method}"}}
        elif is_request and not self.initialized and method != "initialize":
            answer = {"error": {"code": -32002, "message": "the server is not initialized"}}
        else:
            answer = self._guarded(lambda: handler(self, message.get("params") or {}))
        if is_request:
            self.send({"id": message["id"], **answer})

    # ---------- helpers ----------
    def position(self, params: Json) -> tuple[Path, int, int]:
        """The file, line, and column, counted like the compiler does."""
        path = path_of(params["textDocument"]["uri"])
        at = params["position"]
        lines = self.workspace.text(path).split("\n")
        text = lines[at["line"]] if at["line"] < len(lines) else ""
        return path, at["line"] + 1, _from_utf16(text, at["character"]) + 1

    def range(self, path: Path, line: int, col: int, length: int) -> Json:
        lines = self.workspace.text(path).split("\n")
        text = lines[line - 1] if 0 < line <= len(lines) else ""
        start = _utf16(text[:col - 1])
        end = start + _utf16(text[col - 1:col - 1 + length])
        n = max(0, line - 1)
        return {"start": {"line": n, "character": start}, "end": {"line": n, "character": end}}

    def location(self, symbol: Symbol, index: Index) -> Json | None:
        if symbol.line == 0:
            return None
        file, line = index.place(symbol.module, symbol.line)
        length = 0 if symbol.kind == "module" else len(symbol.name)
        return {"uri": uri_of(file), "range": self.range(Path(file).resolve(), line, symbol.col, length)}

    def symbol(self, params: Json) -> tuple[Symbol, Index, Json] | None:
        """The symbol at the position in `params`, its index, and its range."""
        path, line, col = self.position(params)
        index = self.workspace.index(path)
        found = index.symbol_at(path, line, col) if index else None
        if index is None or found is None:
            return None
        sym, start = found
        module, base = next(index.positions(path))
        if index.source_line(module, base + line) != self.workspace.text(path).split("\n")[line - 1]:
            return None   # an index of an earlier text
        return sym, index, self.range(path, line, start, len(index.written(module, base + line, start)))

    def diagnostics(self, path: Path) -> list[Json]:
        out = []
        for d in self.workspace.analysis(path).diagnostics:
            file = Path(d.file).resolve()
            text = "\n".join([d.message, *(f"note: {n}" for n in d.notes), *([f"help: {d.help}"] if d.help else [])])
            related = [(la.file, la.line, la.col, la.length, la.text) for la in d.labels]
            at = (d.line, d.col, d.length)
            if file != path:
                if d.severity == "warning":
                    continue   # it is shown in that file
                related.insert(0, (d.file, d.line, d.col, d.length, d.message))
                text = f"error in {os.path.relpath(file, path.parent)}:{d.line}: {text}"
                at = self._import_of(path, file)
            item = {"range": self.range(path, *at), "severity": _SEVERITY[d.severity], "source": "rwc", "message": text}
            if d.code:
                item["code"] = d.code
            if d.code == "unused-variable":
                item["tags"] = [1]   # unnecessary
            if related:
                item["relatedInformation"] = [
                    {"message": m,
                     "location": {"uri": uri_of(f), "range": self.range(Path(f).resolve(), line, col, length)}}
                    for f, line, col, length, m in related if self.workspace.has(Path(f).resolve())]
            out.append(item)
        return out

    def _import_of(self, path: Path, file: Path) -> tuple[int, int, int]:
        """The import in `path` that most likely leads to `file`."""
        first = None
        for n, line in enumerate(self.workspace.text(path).split("\n"), 1):
            m = re.match(r"(?:import|from)\s+(?:\w+\.)?(\w+)", line)
            if m:
                at = (n, m.start(1) + 1, len(m[1]))
                if m[1] in (file.stem, file.parent.name):
                    return at
                first = first or at
        return first or (1, 1, 1)

    def _publish(self) -> None:
        for path in self.workspace.open:
            self.send({"method": "textDocument/publishDiagnostics",
                       "params": {"uri": uri_of(path), "diagnostics": self.diagnostics(path)}})

    def changed(self) -> None:
        self.workspace.changed()
        self._stale = not self.pulls_diagnostics


# ---------- life cycle ----------
@_on("initialize")
def _initialize(server: Server, params: Json) -> Json:
    client = params.get("capabilities") or {}
    server.initialized = True
    server.pulls_diagnostics = "diagnostic" in (client.get("textDocument") or {})
    watching = (client.get("workspace") or {}).get("didChangeWatchedFiles") or {}
    server.watches_files = bool(watching.get("dynamicRegistration"))
    folders = params.get("workspaceFolders") or []
    root = folders[0]["uri"] if folders else params.get("rootUri")
    server.workspace.root = path_of(root) if root else None
    capabilities = {
        "textDocumentSync": {"openClose": True, "change": 1, "save": True},   # 1: the whole text
        "hoverProvider": True,
        "definitionProvider": True,
        "referencesProvider": True,
        "documentSymbolProvider": True,
        "documentFormattingProvider": True,
        "renameProvider": {"prepareProvider": True},
        "completionProvider": {"triggerCharacters": ["."]},
    }
    if server.pulls_diagnostics:
        capabilities["diagnosticProvider"] = {"interFileDependencies": True, "workspaceDiagnostics": False}
    return {"capabilities": capabilities, "serverInfo": {"name": "rwc", "version": __version__}}


@_on("initialized")
def _initialized(server: Server, params: Json) -> None:
    if server.watches_files:
        server.send({"id": "watch", "method": "client/registerCapability", "params": {"registrations": [{
            "id": "watch", "method": "workspace/didChangeWatchedFiles",
            "registerOptions": {"watchers": [{"globPattern": g} for g in ("**/*.rw", "**/rw.toml", "**/rw.lock")]},
        }]}})


@_on("shutdown")
def _shutdown(server: Server, params: Json) -> None:
    server.stopping = True


@_on("$/cancelRequest")
@_on("$/setTrace")
def _ignore(server: Server, params: Json) -> None:
    pass


# ---------- documents ----------
@_on("textDocument/didOpen")
def _did_open(server: Server, params: Json) -> None:
    server.workspace.open[path_of(params["textDocument"]["uri"])] = params["textDocument"]["text"]
    server.changed()


@_on("textDocument/didChange")
def _did_change(server: Server, params: Json) -> None:
    server.workspace.open[path_of(params["textDocument"]["uri"])] = params["contentChanges"][-1]["text"]
    server.changed()


@_on("textDocument/didClose")
def _did_close(server: Server, params: Json) -> None:
    path = path_of(params["textDocument"]["uri"])
    server.workspace.open.pop(path, None)
    server.changed()
    if not server.pulls_diagnostics:
        server.send({"method": "textDocument/publishDiagnostics",
                     "params": {"uri": params["textDocument"]["uri"], "diagnostics": []}})


@_on("textDocument/didSave")
@_on("workspace/didChangeWatchedFiles")
def _files_changed(server: Server, params: Json) -> None:
    server.changed()


@_on("textDocument/diagnostic")
def _diagnostic(server: Server, params: Json) -> Json:
    return {"kind": "full", "items": server.diagnostics(path_of(params["textDocument"]["uri"]))}


# ---------- what is this ----------
@_on("textDocument/hover")
def _hover(server: Server, params: Json) -> Json:
    found = server.symbol(params)
    if found is None:
        return None
    sym, index, at = found
    code, notes = index.describe(sym)
    text = f"```rw\n{code}\n```" + (f"\n\n{notes}" if notes else "")
    return {"contents": {"kind": "markdown", "value": text}, "range": at}


@_on("textDocument/definition")
def _definition(server: Server, params: Json) -> Json:
    found = server.symbol(params)
    return server.location(found[0].final(), found[1]) if found else None


@_on("textDocument/references")
def _references(server: Server, params: Json) -> Json:
    found = server.symbol(params)
    if found is None or found[0].line == 0:
        return None
    sym, index, _ = found
    own = identity(sym, index)[1]
    with_definition = (params.get("context") or {}).get("includeDeclaration", True)
    return [{"uri": uri_of(path), "range": server.range(path, line, col, length)}
            for path, places in server.workspace.references(sym, index).items()
            for (line, col), length in sorted(places.items())
            if with_definition or (path, line, col) != own]


@_on("textDocument/documentSymbol")
def _document_symbol(server: Server, params: Json) -> Json:
    path = path_of(params["textDocument"]["uri"])
    index = server.workspace.index(path)
    if index is None:
        return None
    lines = server.workspace.text(path).split("\n")

    def last_line(line: int) -> int:
        """Where the definition that starts there ends: before the next line
        that is not deeper."""
        indent = len(lines[line - 1]) - len(lines[line - 1].lstrip())
        end = line
        for n in range(line + 1, len(lines) + 1):
            text = lines[n - 1]
            if text.strip():
                if len(text) - len(text.lstrip()) <= indent and not text.lstrip().startswith((")", "]", "}")):
                    break
                end = n
        return end

    def entry(sym: Symbol) -> Json:
        line = index.place(sym.module, sym.line)[1]
        end = last_line(line) if line <= len(lines) else line
        selection = server.range(path, line, sym.col, len(sym.name))
        return {
            "name": sym.name, "kind": _SYMBOL_KIND[sym.kind], "selectionRange": selection,
            "range": {"start": {"line": line - 1, "character": 0},
                      "end": {"line": end - 1, "character": _utf16(lines[end - 1]) if end <= len(lines) else 0}},
            "children": [entry(m) for m in sym.members.values() if m.kind in _SYMBOL_KIND],
        }

    out = []
    for module, _ in index.positions(path):
        for sym in sorted(index.defs[module].values(), key=lambda s: s.line):
            if Path(index.place(module, sym.line)[0]).resolve() == path:
                out.append(entry(sym))
    return out


# ---------- changes ----------
@_on("textDocument/formatting")
def _formatting(server: Server, params: Json) -> Json:
    text = server.workspace.text(path_of(params["textDocument"]["uri"]))
    try:
        result = format_source(text)
    except (LexerError, ParserError):
        return None   # the diagnostics say why
    if result == text:
        return []
    return [{"range": {"start": {"line": 0, "character": 0}, "end": {"line": text.count("\n") + 1, "character": 0}},
             "newText": result}]


def _renamable(server: Server, params: Json) -> tuple[Symbol, Index, Json]:
    path = path_of(params["textDocument"]["uri"])
    if server.workspace.analysis(path).index is None:
        raise RequestError("the program does not parse, so a rename could miss something")
    found = server.symbol(params)
    if found is None:
        raise RequestError("there is no name here that can be changed")
    sym, index, _ = found
    target = sym.group()
    if target.line == 0:
        raise RequestError(f"`{sym.name}` is not defined in this program")
    if target.kind == "module":
        raise RequestError(f"`{sym.name}` is the name of a file; rename that")
    if target.name == "self":
        raise RequestError("`self` cannot have another name")
    file = Path(index.place(target.module, target.line)[0]).resolve()
    root = server.workspace.root
    if file != path and (root is None or not file.is_relative_to(root)):
        raise RequestError(f"`{sym.name}` is defined outside of the workspace, in {file}")
    return found


@_on("textDocument/prepareRename")
def _prepare_rename(server: Server, params: Json) -> Json:
    sym, _, at = _renamable(server, params)
    return {"range": at, "placeholder": sym.name}


@_on("textDocument/rename")
def _rename(server: Server, params: Json) -> Json:
    new = params["newName"]
    if not _IDENT.match(new) or new in KEYWORDS or new == "_":
        raise RequestError(f"`{new}` cannot be a name", _INVALID_PARAMS)
    sym, index, _ = _renamable(server, params)
    if new == sym.name:
        return {"changes": {}}
    places = server.workspace.references(sym, index)
    _check_rename(server.workspace, sym, index, places, new)
    return {"changes": {
        uri_of(path): [{"range": server.range(path, line, col, length), "newText": new}
                       for (line, col), length in sorted(at.items())]
        for path, at in places.items()}}


def _check_rename(workspace: Workspace, sym: Symbol, index: Index,
                  places: dict[Path, dict[tuple[int, int], int]], new: str) -> None:
    """Try the change: afterwards, the same places must have the same symbol,
    and there must be no new errors."""
    moved: dict[Path, dict[tuple[int, int], tuple[int, int]]] = {}
    after = Workspace()
    after.root, after.open = workspace.root, dict(workspace.open)
    for path, at in places.items():
        lines = workspace.text(path).split("\n")
        moved[path] = {}
        for (line, col), length in sorted(at.items(), reverse=True):
            text = lines[line - 1]
            lines[line - 1] = text[:col - 1] + new + text[col - 1 + length:]
            before = sum(1 for (n, c) in at if n == line and c < col)
            moved[path][(line, col)] = (line, col + before * (len(new) - length))
        after.open[path] = "\n".join(lines)

    def errors(a: Analysis) -> int:
        return sum(d.severity == "error" for d in a.diagnostics)

    for path in places:
        result = after.analysis(path)
        if errors(result) > errors(workspace.analysis(path)):
            d = next(d for d in result.diagnostics if d.severity == "error")
            raise RequestError(f"`{new}` does not work as the name: {d.message}")
    path, spots = next(iter(moved.items()))
    line, col = next(iter(spots.values()))
    result_index = after.analysis(path).index
    found = result_index.symbol_at(path, line, col) if result_index else None
    if result_index is None or found is None:
        return   # the program had errors before
    now = after.references(found[0], result_index)
    if {p: set(at) for p, at in now.items()} != {p: set(at.values()) for p, at in moved.items()}:
        raise RequestError(f"`{new}` already means something else where `{sym.name}` is used")


# ---------- completion ----------
@_on("textDocument/completion")
def _completion(server: Server, params: Json) -> Json:
    return complete(server.workspace, *server.position(params))


def complete(workspace: Workspace, path: Path, line: int, col: int) -> list[Json]:
    """What can be written at the end of the name that ends at line:col."""
    lines = workspace.text(path).split("\n")
    if line > len(lines):
        return []
    here = lines[line - 1]
    start = col - 1
    while start > 0 and (here[start - 1].isalnum() or here[start - 1] == "_"):
        start -= 1
    end = col - 1
    while end < len(here) and (here[end].isalnum() or here[end] == "_"):
        end += 1
    before = here[:start]
    if start > 0 and here[start:start + 1].isdigit() or _in_comment_or_string(before):
        return []
    if imported := _complete_import(workspace, path, before):
        return [_item(name, kind) for name, kind in imported]

    after_dot = before.rstrip().endswith(".")
    for candidate in _candidates(before, here[end:], after_dot):
        lines[line - 1] = candidate
        sources = {**workspace.open, path: "\n".join(lines)}
        index = analyze(path, sources, workspace._directory(path)).index
        if index is None:
            continue
        if after_dot:
            members = index.members(index.cursor_container)
            if members or index.cursor_container is not None:
                return [_item(n, s.final().kind, index, s) for n, s in members.items() if n != PLACEHOLDER]
        elif index.cursor_env is not None:
            module, local = index.cursor_env
            return _names(index, module, local)
    if after_dot:
        return []
    usable = workspace.index(path)
    if usable is None:
        return [_item(k, "keyword") for k in KEYWORDS]
    return _names(usable, next(usable.positions(path))[0], {})


def _in_comment_or_string(before: str) -> bool:
    """Whether the end of `before` is in a comment or a string; in the braces
    of an f-string it is not."""
    i = 0
    while i < len(before):
        c = before[i]
        if c == "#":
            return True
        if c == '"':
            formatted = i > 0 and before[i - 1] == "f"
            i += 1
            depth = 0
            while i < len(before) and (before[i] != '"' or depth):
                if before[i] == "\\":
                    i += 1
                elif formatted and before[i] in "{}":
                    depth += 1 if before[i] == "{" else -1
                i += 1
            if i >= len(before):
                return depth <= 0
        i += 1
    return False


def _candidates(before: str, rest: str, after_dot: bool) -> Iterator[str]:
    """The line with the placeholder at the cursor, in ways that may parse:
    the line is usually not complete yet."""
    yield before + PLACEHOLDER + rest
    yield before + PLACEHOLDER
    closing = _closing(before)
    yield before + PLACEHOLDER + closing
    yield before + PLACEHOLDER + closing + ":"
    indent = before[:len(before) - len(before.lstrip())]
    what = _receiver(before.rstrip()[:-1]) + "." if after_dot else ""
    yield f"{indent}{what}{PLACEHOLDER}"
    # With a block below that belongs to the line.
    yield f"{indent}if {what}{PLACEHOLDER}:"


_PAIRS = {"(": ")", "[": "]", "{": "}"}


def _closing(text: str) -> str:
    """What closes the brackets, and the string, that are open in `text`."""
    stack: list[str] = []
    for c in text:
        if c == '"':
            if stack and stack[-1] == '"':
                stack.pop()
            else:
                stack.append('"')
        elif c in _PAIRS:
            stack.append(_PAIRS[c])
        elif stack and c == stack[-1]:
            stack.pop()
    return "".join(reversed(stack))


def _receiver(text: str) -> str:
    """The expression at the end of `text`: names, calls, and indexes with dots."""
    i = len(text)
    while i > 0:
        c = text[i - 1]
        if c.isalnum() or c in "_.":
            i -= 1
        elif c in ")]":
            depth = 0
            while i > 0:
                i -= 1
                depth += {")": 1, "]": 1, "(": -1, "[": -1}.get(text[i], 0)
                if depth == 0:
                    break
        else:
            break
    return text[i:]


def _complete_import(workspace: Workspace, path: Path, before: str) -> list[tuple[str, str]] | None:
    """The modules after `import` and `from`, or the names after `from m import`."""
    names = re.match(r"from\s+((?:\w+\.)?\w+)\s+import\s+(?:.*,\s*)?$", before)
    if names:
        probe = analyze(path, {**workspace.open, path: f"import {names[1]} as {PLACEHOLDER}\n"}).index
        module = probe.qualifiers[None].get(PLACEHOLDER) if probe else None
        if probe is None or module is None:
            return None
        return [(n, s.kind) for n, s in probe.visible(module.final().module).items()]
    start = re.match(r"(?:import|from)\s+(?:(\w+)\.)?$", before)
    if not start:
        return None
    try:
        package = load_package(path.parent)
    except CompileError:
        return None
    if start[1]:
        dep = package.dependencies.get(start[1])
        return [(n, "module") for n in _modules_in(dep.dirs[-1], path)] if dep else None
    found = [n for d in [*package.dirs, stdlib_dir()] for n in _modules_in(d, path)]
    return [(n, "module") for n in dict.fromkeys([*found, *package.dependencies])]


def _modules_in(directory: Path, importer: Path) -> list[str]:
    try:
        entries = sorted(directory.iterdir())
    except OSError:
        return []
    return [p.stem for p in entries if p.stem.isidentifier() and p.resolve() != importer and (
        p.suffix == ".rw" and not is_test_file(p) or p.is_dir() and module_files(p))]


def _names(index: Index, module: str | None, local: dict[str, Symbol]) -> list[Json]:
    """Everything that can be written without a dot; what hides comes first."""
    found: dict[str, Json] = {}
    for symbols in (local, index.names[module], index.qualifiers[module], index.builtins):
        for name, sym in symbols.items():
            if name != PLACEHOLDER and name not in found:
                found[name] = _item(name, sym.final().kind, index, sym)
    for name in [*BUILTIN_TYPES, *T.BUILTIN_TRAITS]:
        if "[" not in name:
            found.setdefault(name, _item(name, "type"))
    for name in [*KEYWORDS, *_WORDS]:
        found.setdefault(name, _item(name, "keyword"))
    return list(found.values())


def _item(name: str, kind: str, index: Index | None = None, sym: Symbol | None = None) -> Json:
    item = {"label": name, "kind": _COMPLETION_KIND[kind]}
    if index is not None and sym is not None:
        code, notes = index.describe(sym)
        if code != name:
            item["detail"] = code
        if notes:
            item["documentation"] = {"kind": "markdown", "value": notes}
    return item


def main() -> int:
    """Serve on standard input and output."""
    writer = sys.stdout.buffer
    sys.stdout = sys.stderr   # nothing else may write to the connection
    return Server(sys.stdin.buffer, writer).serve()
