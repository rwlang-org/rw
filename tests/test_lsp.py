"""The language server, `rwc lsp` (spec 121)."""

from __future__ import annotations

import io
import json
import subprocess
import sys
from pathlib import Path

import pytest

from rwc.index import Symbol
from rwc.lsp import Server, analyze, path_of, uri_of

ROOT = Path(__file__).resolve().parent.parent


class Client:
    """Talks to a server in this process."""

    def __init__(self, root: Path, pull: bool = True) -> None:
        self.root = root
        self.out = io.BytesIO()
        self.server = Server(io.BytesIO(), self.out)
        self.request("initialize", {"rootUri": uri_of(root), "capabilities": {
            "textDocument": {"diagnostic": {}} if pull else {}}})

    def sent(self) -> list[dict]:
        """What the server has sent since the last call."""
        data = io.BytesIO(self.out.getvalue())
        self.out.seek(0)
        self.out.truncate()
        found = []
        while line := data.readline():
            length = int(line.split(b":")[1])
            data.readline()
            found.append(json.loads(data.read(length)))
        return found

    def request(self, method: str, params: dict) -> dict:
        self.server.handle({"id": 1, "method": method, "params": params})
        [answer] = self.sent()
        return answer

    def ask(self, method: str, name: str, at: tuple[int, int] | None = None, **more: object) -> object:
        params: dict = {"textDocument": {"uri": uri_of(self.root / name)}, **more}
        if at is not None:
            params["position"] = {"line": at[0], "character": at[1]}
        answer = self.request(f"textDocument/{method}", params)
        if "error" in answer:
            raise LookupError(answer["error"]["message"])
        return answer["result"]

    def open(self, name: str, text: str) -> None:
        self.server.handle({"method": "textDocument/didOpen", "params": {
            "textDocument": {"uri": uri_of(self.root / name), "languageId": "rw", "version": 1, "text": text}}})

    def put(self, name: str, text: str) -> tuple[int, int]:
        """Open `text` without its `|`; where that was."""
        before, _, after = text.partition("|")
        self.open(name, before + after)
        return before.count("\n"), len(before) - before.rfind("\n") - 1

    def hover(self, name: str, text: str) -> str:
        result = self.ask("hover", name, self.put(name, text))
        return result["contents"]["value"] if result else ""

    def complete(self, name: str, text: str) -> dict:
        return {i["label"]: i for i in self.ask("completion", name, self.put(name, text))}

    def rename(self, name: str, text: str, new: str) -> dict[str, str]:
        """The texts of the files after a rename at the `|`."""
        changes = self.ask("rename", name, self.put(name, text), newName=new)["changes"]
        out = {}
        for uri, edits in changes.items():
            path = path_of(uri)
            lines = self.server.workspace.text(path).split("\n")
            for e in reversed(edits):
                start, end = e["range"]["start"], e["range"]["end"]
                line = lines[start["line"]]
                lines[start["line"]] = line[:start["character"]] + e["newText"] + line[end["character"]:]
            out[path.name] = "\n".join(lines)
        return out


@pytest.fixture
def client(tmp_path: Path) -> Client:
    return Client(tmp_path)


SHAPES = """\
# A point on a plane.
class Point:
    x: int
    y: int = 0

    # How far it is, in steps.
    def steps(self, by: int) -> int:
        return (self.x + self.y) * by

    def origin() -> Point:
        return Point(0)

enum Shape:
    Dot(Point)
    Nothing
"""
MAIN = "def main() -> int:\n"


# ---------- diagnostics ----------
def test_diagnostics(client: Client) -> None:
    client.open("a.rw", MAIN + '    unused = 1\n    x: int = "a"\n    return y\n')
    first, second = client.ask("diagnostic", "a.rw")["items"]
    assert first["message"].startswith("type mismatch: declared `int`")
    assert first["range"] == {"start": {"line": 2, "character": 4}, "end": {"line": 2, "character": 5}}
    assert (first["severity"], first["source"]) == (1, "rwc")
    assert second["message"].startswith("undefined variable: y")


def test_warnings_have_a_code(client: Client) -> None:
    client.open("a.rw", MAIN + "    unused = 1\n    return 0\n")
    [d] = client.ask("diagnostic", "a.rw")["items"]
    assert (d["severity"], d["code"], d["tags"]) == (2, "unused-variable", [1])


def test_syntax_error(client: Client) -> None:
    client.open("a.rw", "def main( -> int:\n    return 0\n")
    [d] = client.ask("diagnostic", "a.rw")["items"]
    assert d["range"]["start"]["line"] == 0


def test_columns_are_utf16(client: Client) -> None:
    client.open("a.rw", MAIN + '    print("😀あ" + y)\n    return 0\n')
    [d] = client.ask("diagnostic", "a.rw")["items"]
    assert d["range"]["start"]["character"] == 18   # the emoji counts as two
    at = client.put("b.rw", MAIN + '    n = 1\n    print("😀" + str(n|))\n    return 0\n')
    assert client.ask("hover", "b.rw", (at[0], at[1] + 1))["range"]["start"]["character"] == 21


def test_labels_are_related_information(client: Client) -> None:
    client.open("a.rw", "def f() -> int:\n    return 0\n\ndef f() -> int:\n    return 0\n")
    [d] = client.ask("diagnostic", "a.rw")["items"]
    assert d["relatedInformation"][0]["location"]["range"]["start"]["line"] == 0


def test_error_in_an_import_is_shown_at_the_import(client: Client) -> None:
    (client.root / "lib.rw").write_text("def f() -> int:\n    return zz\n")
    client.open("a.rw", "import path\nimport lib\n\n" + MAIN + "    return lib.f()\n")
    [d] = client.ask("diagnostic", "a.rw")["items"]
    assert d["message"].startswith("error in lib.rw:2: undefined variable: zz")
    assert d["range"] == {"start": {"line": 1, "character": 7}, "end": {"line": 1, "character": 10}}
    assert d["relatedInformation"][0]["location"]["uri"] == uri_of(client.root / "lib.rw")


def test_unsaved_text_of_an_import_counts(client: Client) -> None:
    (client.root / "lib.rw").write_text("def f() -> int:\n    return 0\n")
    client.open("a.rw", "import lib\n\n" + MAIN + "    return lib.g()\n")
    assert len(client.ask("diagnostic", "a.rw")["items"]) == 1
    client.open("lib.rw", "def g() -> int:\n    return 0\n")
    assert client.ask("diagnostic", "a.rw")["items"] == []


def test_publishes_for_clients_that_do_not_ask(tmp_path: Path) -> None:
    client = Client(tmp_path, pull=False)
    client.open("a.rw", MAIN + "    return y\n")
    client.server._publish()
    [note] = client.sent()
    assert note["method"] == "textDocument/publishDiagnostics"
    assert len(note["params"]["diagnostics"]) == 1
    document = {"uri": note["params"]["uri"]}
    client.server.handle({"method": "textDocument/didClose", "params": {"textDocument": document}})
    assert client.sent()[0]["params"]["diagnostics"] == []


def test_directory_module(client: Client) -> None:
    lib = client.root / "geo"
    lib.mkdir()
    (lib / "a.rw").write_text("pub def area() -> int:\n    return side() * 2\n")
    (lib / "b.rw").write_text("def side() -> int:\n    return 3\n")
    text = (lib / "a.rw").read_text()
    client.open("geo/a.rw", text)
    assert client.ask("diagnostic", "geo/a.rw")["items"] == []
    [target] = [client.ask("definition", "geo/a.rw", (1, 12))]
    assert target["uri"] == uri_of(lib / "b.rw")
    assert target["range"]["start"] == {"line": 0, "character": 4}
    # While the other file does not parse, this one is still a part of the module.
    client.open("geo/b.rw", "def side( -> int:\n")
    [d] = client.ask("diagnostic", "geo/a.rw")["items"]
    assert "b.rw:1" in d["message"]


# ---------- hover and definition ----------
@pytest.mark.parametrize("body, shown", [
    ("    p = Poi|nt(1)\n    return p.x\n", "class Point\n```\n\nA point on a plane."),
    ("    p = Point(1)\n    return p|.x\n", "p: Point"),
    ("    p = Point(1)\n    return p.x|\n", "x: int\n```\n\nfield of `Point`"),
    ("    p = Point(1, y|=2)\n    return p.x\n", "y: int = 0"),
    ("    p = Point(1)\n    return p.ste|ps(2)\n",
     "def steps(self, by: int) -> int\n```\n\nmethod of `Point`\n\nHow far it is, in steps."),
    ("    p = Point(1)\n    return p.steps(b|y=2)\n", "by: int"),
    ("    return Point.ori|gin().x\n", "def origin() -> Point"),
    ("    return Point(1).ste|ps(2)\n", "def steps(self"),
    ("    s = Shape.Do|t(Point(1))\n    print(s == s)\n    return 0\n", "Dot(Point)\n```\n\nvariant of `Shape`"),
    ("    match Shape.Dot(Point(1)):\n        case Shape.Dot(q):\n            return q|.x\n"
     "        case Shape.Nothing:\n            return 0\n", "q: Point"),
    ("    for i|, c in enumerate([true]):\n        print(c)\n    return 0\n", "i: int"),
    ("    match str_to_int(\"1\"):\n        case None:\n            return 0\n"
     "        case Some(n|):\n            return 1\n", "n: int"),
    ("    f: Callable[[int], int] = lambda a|: a\n    return f(1)\n", "a: int"),
    ("    xs = [v| for v in [1.5]]\n    return len(xs)\n", "v: float"),
    ("    n = 1\n    print(f\"{n + 1} {n|:3}\")\n    return 0\n", "n: int"),
    ("    return str_fi|nd(\"a\", \"b\")\n", "def str_find(string, string) -> int"),
])
def test_hover(client: Client, body: str, shown: str) -> None:
    assert shown in client.hover("a.rw", SHAPES + "\n" + MAIN + body)


def test_hover_with_an_error_elsewhere(client: Client) -> None:
    assert "n: int" in client.hover("a.rw", MAIN + "    n = 1\n    print(zz)\n    return n|\n")


def test_hover_while_the_text_does_not_parse(client: Client) -> None:
    text = SHAPES + "\n" + MAIN + "    p = Point(1)\n    return p.x\n"
    client.open("a.rw", text)
    client.ask("diagnostic", "a.rw")
    at = client.put("a.rw", text.replace("Point(1)", "Poi|nt(1)") + "    return (\n")
    assert "class Point" in client.ask("hover", "a.rw", at)["contents"]["value"]


def test_rename_needs_a_text_that_parses(client: Client) -> None:
    client.open("a.rw", MAIN + "    n = 1\n    return n\n")
    client.ask("diagnostic", "a.rw")
    with pytest.raises(LookupError, match="does not parse"):
        client.rename("a.rw", MAIN + "    n| = 1\n    return n +\n", "m")


def test_hover_nothing(client: Client) -> None:
    assert client.hover("a.rw", MAIN + "    return | 0\n") == ""


def test_generic_and_trait(client: Client) -> None:
    text = """\
trait Show2:
    def show(self) -> string

class Box[T]:
    value: T

    def get(self) -> T:
        return self.value

impl Show2 for int:
    def show(self) -> string:
        return "int"

def text[T: Show2](x: T) -> string:
    return x.show()

def main() -> int:
    b = Box(1)
    print(text(b.get()))
    return 0
"""
    assert "b: Box[int]" in client.hover("a.rw", text.replace("b.get", "b|.get"))
    assert "def get(self) -> T" in client.hover("a.rw", text.replace("b.get", "b.ge|t"))
    assert "T: Show2" in client.hover("a.rw", text.replace("x: T)", "x: T|)"))
    done = client.rename("a.rw", text.replace("x.show", "x.sh|ow"), "render")["a.rw"]
    assert done == text.replace("show(", "render(")


def test_definition_in_the_standard_library(client: Client) -> None:
    at = client.put("a.rw", "from path import jo|in as j\n\n" + MAIN + '    print(j("a", "b"))\n    return 0\n')
    for where in (at, (3, 10)):
        target = client.ask("definition", "a.rw", where)
        assert target["uri"] == uri_of(ROOT / "stdlib" / "path.rw")


# ---------- references and rename ----------
def test_references_in_other_files(client: Client) -> None:
    (client.root / "use.rw").write_text("import lib\n\n" + MAIN + "    return lib.f() + lib.f()\n")
    (client.root / "other.rw").write_text("def f() -> int:\n    return f()\n")
    (client.root / "lib.rw").touch()
    at = client.put("lib.rw", "def f|() -> int:\n    return 0\n")
    found = client.ask("references", "lib.rw", at, context={"includeDeclaration": False})
    places = [(path_of(r["uri"]).name, r["range"]["start"]["character"]) for r in found]
    assert places == [("use.rw", 15), ("use.rw", 25)]
    assert len(client.ask("references", "lib.rw", at, context={"includeDeclaration": True})) == 3


def test_rename_across_files(client: Client) -> None:
    (client.root / "use.rw").write_text("from lib import f, f as g\n\n" + MAIN + "    return f() + g()\n")
    (client.root / "lib.rw").touch()
    changed = client.rename("lib.rw", "def f|() -> int:\n    return 0\n", "first")
    assert changed == {
        "lib.rw": "def first() -> int:\n    return 0\n",
        "use.rw": "from lib import first, first as g\n\n" + MAIN + "    return first() + g()\n"}


def test_rename_a_local_only_in_its_scope(client: Client) -> None:
    text = (MAIN + "    if true:\n        a = 1\n        a += 2\n        print(f\"{a} a\")\n    else:\n"
            "        a = \"x\"\n        print(a)\n    return 0\n")
    changed = client.rename("a.rw", text.replace("a += 2", "a| += 2"), "total")["a.rw"]
    assert changed == text.replace("a = 1", "total = 1").replace("a += 2", "total += 2").replace("{a} a", "{total} a")


def test_rename_a_field(client: Client) -> None:
    text = SHAPES + "\n" + MAIN + "    p = Point(x=1)\n    p.x = 2\n    p.x += 1\n    return p.x\n"
    changed = client.rename("a.rw", text.replace("    x: int", "    x|: int", 1), "left")["a.rw"]
    assert "left: int" in changed and "self.left +" in changed and "Point(left=1)" in changed
    assert "p.left = 2" in changed and "p.left += 1" in changed and "return p.left" in changed


@pytest.mark.parametrize("text, new, why", [
    ("def f() -> int:\n    a = 1\n    b = 2\n    return a| + b\n", "b", "already"),
    ("def g() -> int:\n    return 1\n\ndef f() -> int:\n    a| = 1\n    return g() + a\n", "1a", "cannot be a name"),
    ("def f() -> int:\n    a| = 1\n    return a\n", "while", "cannot be a name"),
    ("def f() -> int:\n    return le|n(\"a\")\n", "size", "not defined in this program"),
    ("import pa|th\n\ndef f() -> string:\n    return path.basename(\"a\")\n", "p", "name of a file"),
    ("N: int = 1\n\ndef f() -> int:\n    a| = 2\n    return a + N\n", "N", "cannot assign to constant"),
    ("class A:\n    x: int\n\n    def f(self) -> int:\n        return sel|f.x\n", "me", "cannot have another name"),
])
def test_rename_refused(client: Client, text: str, new: str, why: str) -> None:
    with pytest.raises(LookupError, match=why):
        client.rename("a.rw", text, new)


def test_rename_does_not_capture(client: Client) -> None:
    """Without an error of the compiler: `b` in the closure would mean the local."""
    text = "def b() -> int:\n    return 1\n\ndef f() -> int:\n    a| = lambda_()\n    return b() + a()\n\n" \
           "def lambda_() -> Callable[[], int]:\n    return b\n"
    with pytest.raises(LookupError, match="already means something else"):
        client.rename("a.rw", text, "b")


def test_prepare_rename(client: Client) -> None:
    at = client.put("a.rw", "def f() -> int:\n    abc = 1\n    return ab|c\n")
    assert client.ask("prepareRename", "a.rw", at) == {
        "placeholder": "abc", "range": {"start": {"line": 2, "character": 11}, "end": {"line": 2, "character": 14}}}


KEEP = {"main", "self", "close", "next"}


@pytest.mark.parametrize("path", sorted((ROOT / "examples").glob("*.rw"))[::8] + [ROOT / "stdlib" / "json.rw"],
                         ids=lambda p: p.stem)
def test_every_name_has_the_right_symbol(path: Path) -> None:
    """Rename everything that a file defines at once: a use that the index
    misses, or takes for another symbol, would not compile."""
    path = path.resolve()
    before = analyze(path, {})
    assert before.index is not None and not [d for d in before.diagnostics if d.severity == "error"]
    lines = path.read_text().split("\n")
    edits = []
    for (module, line, col), sym in before.index.uses.items():
        target: Symbol = sym.group()
        own = module is None and target.line and target.module is None
        if own and sym.kind != "module" and target.name not in KEEP:
            edits.append((line, col, before.index.written(module, line, col)))
    assert edits or path.stem == "hello"
    for line, col, word in sorted(edits, reverse=True):
        text = lines[line - 1]
        assert text[col - 1:col - 1 + len(word)] == word
        lines[line - 1] = f"{text[:col - 1]}{word}_zz{text[col - 1 + len(word):]}"
    after = analyze(path, {path: "\n".join(lines)})
    assert [d.message for d in after.diagnostics if d.severity == "error"] == []
    assert after.index is not None and len(after.index.uses) == len(before.index.uses)


# ---------- completion ----------
@pytest.mark.parametrize("body, names", [
    ("    p = Point(1)\n    p.|\n    return 0\n", {"x", "y", "steps"}),
    ("    p = Point(1)\n    return p.st|\n", {"x", "y", "steps"}),
    ("    p = Point(1)\n    if p.|\n        return 1\n    return 0\n", {"x", "y", "steps"}),
    ("    p = Point(1)\n    print(str(p.|\n    return 0\n", {"x", "y", "steps"}),
    ("    return Point(1).|\n", {"x", "y", "steps"}),
    ("    return Point.|\n", {"origin"}),
    ("    s = Shape.|\n    return 0\n", {"Dot", "Nothing"}),
    ("    print(f\"{Point(1).|}\")\n    return 0\n", {"x", "y", "steps"}),
])
def test_members(client: Client, body: str, names: set) -> None:
    assert set(client.complete("a.rw", SHAPES + "\n" + MAIN + body)) == names


def test_members_of_a_module(client: Client) -> None:
    (client.root / "lib.rw").write_text("pub def f() -> int:\n    return g()\n\ndef g() -> int:\n    return 0\n")
    found = client.complete("a.rw", "import lib as m\n\n" + MAIN + "    return m.|\n")
    assert set(found) == {"f"}
    assert found["f"]["detail"] == "def f() -> int"


def test_names(client: Client) -> None:
    found = client.complete("a.rw", "import path\n\nN: int = 1\n\ndef f(arg: int) -> int:\n"
                            "    local = 1\n    if arg > 0:\n        inner = 1\n    x = lo|\n"
                            "    later = 2\n    return 0\n")
    assert {"arg", "local", "f", "N", "path", "print", "return", "int", "List", "range"} <= set(found)
    assert not {"inner", "later"} & set(found)
    assert found["local"]["detail"] == "local: int"


def test_names_when_nothing_parses(client: Client) -> None:
    text = "def helper() -> int:\n    return 0\n"
    client.open("a.rw", text)
    client.ask("diagnostic", "a.rw")
    assert "helper" in client.complete("a.rw", text + "\ndef g( -> :\n    he|\n")


@pytest.mark.parametrize("text", ["# se|", "x: string = \"a|\"\n", "x: string = f\"{1} a.|\"\n", "x: float = 1|\n"])
def test_nothing_to_complete(client: Client, text: str) -> None:
    assert client.complete("a.rw", text) == {}


def test_complete_imports(client: Client) -> None:
    (client.root / "lib.rw").write_text("pub def f() -> int:\n    return 0\n\ndef hidden() -> int:\n    return 0\n")
    assert {"lib", "json", "path"} <= set(client.complete("a.rw", "import |\n"))
    assert "a" not in client.complete("a.rw", "from |\n")
    assert set(client.complete("a.rw", "from lib import |\n")) == {"f"}


# ---------- the rest ----------
def test_document_symbols(client: Client) -> None:
    client.open("a.rw", SHAPES + "\nN: int = 1\n")
    point, shape, n = client.ask("documentSymbol", "a.rw")
    assert [c["name"] for c in point["children"]] == ["x", "y", "steps", "origin"]
    assert point["range"] == {"start": {"line": 1, "character": 0}, "end": {"line": 10, "character": 23}}
    assert point["selectionRange"]["start"] == {"line": 1, "character": 6}
    assert [c["name"] for c in shape["children"]] == ["Dot", "Nothing"]
    assert n["name"] == "N"


def test_formatting(client: Client) -> None:
    client.open("a.rw", "def main()->int:\n    return  0\n")
    [edit] = client.ask("formatting", "a.rw", options={})
    assert edit["newText"] == "def main() -> int:\n    return 0\n"
    client.open("a.rw", edit["newText"])
    assert client.ask("formatting", "a.rw", options={}) == []
    client.open("a.rw", "def (\n")
    assert client.ask("formatting", "a.rw", options={}) is None


def test_bad_requests(client: Client) -> None:
    assert client.request("textDocument/unknown", {})["error"]["code"] == -32601
    assert client.request("textDocument/hover", {})["error"]["code"] == -32603
    missing = {"textDocument": {"uri": uri_of(client.root / "missing.rw")}, "position": {"line": 0, "character": 0}}
    assert "cannot read" in client.request("textDocument/hover", missing)["error"]["message"]
    web = {"textDocument": {"uri": "https://example.com/a.rw"}}
    assert client.request("textDocument/diagnostic", web)["error"]["code"] == -32602


def test_session(tmp_path: Path) -> None:
    """The real program, with a client that gets its diagnostics published."""
    proc = subprocess.Popen([sys.executable, "-m", "rwc.cli", "lsp", "--stdio"], cwd=ROOT,
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    assert proc.stdin and proc.stdout

    def send(**message: object) -> None:
        body = json.dumps({"jsonrpc": "2.0", **message}).encode()
        proc.stdin.write(b"Content-Length: %d\r\n\r\n" % len(body) + body)
        proc.stdin.flush()

    def receive() -> dict:
        length = int(proc.stdout.readline().split(b":")[1])
        proc.stdout.readline()
        return json.loads(proc.stdout.read(length))

    uri = uri_of(tmp_path / "a b.rw")
    try:
        send(id=0, method="textDocument/hover", params={})
        assert receive()["error"]["code"] == -32002
        send(id=1, method="initialize", params={"rootUri": None, "capabilities": {}})
        assert receive()["result"]["serverInfo"]["name"] == "rwc"
        send(method="initialized", params={})
        send(method="textDocument/didOpen", params={"textDocument": {
            "uri": uri, "languageId": "rw", "version": 1, "text": MAIN + "    return y\n"}})
        note = receive()
        assert note["params"]["uri"] == uri and len(note["params"]["diagnostics"]) == 1
        send(method="textDocument/didChange", params={
            "textDocument": {"uri": uri, "version": 2}, "contentChanges": [{"text": MAIN + "    return 0\n"}]})
        assert receive()["params"]["diagnostics"] == []
        send(id="two", method="shutdown")
        assert receive() == {"jsonrpc": "2.0", "id": "two", "result": None}
        send(method="exit")
        assert proc.wait(timeout=10) == 0
    finally:
        proc.kill()
        proc.wait()
        proc.stdin.close()
        proc.stdout.close()
