"""`rwc repl`: run rw line by line (spec 124).

Each input, a cell, is compiled to a shared library that holds its statements
as one function, and every definition so far. A child process loads it and
calls the function. The process lives on between the cells, and so do the
variables, the heap, and the running tasks.
"""

from __future__ import annotations

import os
import select
import signal
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from llvmlite import binding as llvm

from . import __version__
from . import assembly
from . import ast_nodes as A
from . import types as T
from .desugar import desugar_module
from .diagnostics import CompileError, Diagnostic, deep_recursion, too_deep
from .driver import _ensure_runtime_built, _find_clang, _find_runtime_dir, gc_link_flags
from .irgen import generate
from .lexer import LexerError, TokenKind, tokenize
from .loader import LoadedProgram, line_base, load_program, merge_modules
from .parser import Parser, ParserError
from .resources import cache_dir
from .sema import Cell, Sema, analyze_program

CELL = "rw__cell"   # runtime/repl.c looks for it

# A definition: what is defined, as ("name", n) or ("impl", trait, type).
Key = tuple[str, ...]

_HELP = """\
Type an expression to see its value, a statement, or a definition.
A block ends with an empty line.

  :type EXPR   the type of an expression, which is not run
  :vars        the variables and their types
  :reset       start again, without definitions and variables
  :quit        leave, like Ctrl-D

A variable belongs to the statements, as in `main`: a function cannot use it.
A name in capitals, such as `LIMIT: int = 10`, is a constant, which it can use."""


@dataclass
class _Input:
    """The text of a cell, and its definitions that later cells replaced."""
    text: str
    removed: set[Key] = field(default_factory=set)


@dataclass
class Variable:
    type: T.Type
    layout: str
    slot: int


class Exited(Exception):
    """The program called `os_exit`."""

    def __init__(self, code: int) -> None:
        self.code = code


# ---------- definitions ----------
def _parse_cell(text: str, name: str, number: int) -> A.Module:
    """The definitions of a cell, and its statements as the function CELL."""
    base = line_base(number)
    try:
        with deep_recursion(lambda: too_deep(name)):
            mod, stmts = Parser(tokenize(text, name, base + 1)).parse_cell()
            mod.functions.append(A.FuncDef(CELL, [], A.TypeName("void", base + 1, 1), stmts, base + 1, 1))
            return desugar_module(mod)
    except (LexerError, ParserError) as e:
        raise CompileError(Diagnostic(name, e.line - base, e.col, e.length, e.message)) from e


def _definitions(mod: A.Module) -> Iterator[tuple[Key, int]]:
    """What a module defines, and where."""
    for imp in mod.imports:
        if imp.names is None:
            yield ("name", imp.alias or imp.name), imp.line
        for name, alias in imp.names or []:
            yield ("name", alias or name), imp.line
    for fn in mod.functions:
        if "." not in fn.name and fn.name != CELL:   # not a method
            yield ("name", fn.name), fn.line
    others: list[Any] = [*mod.classes, *mod.enums, *mod.traits, *mod.type_aliases, *mod.constants]
    for d in others:
        yield ("name", d.name), d.line
    for impl in mod.impls:
        yield _impl_key(impl), impl.line


def _impl_key(impl: A.ImplDef) -> Key:
    return ("impl", str(impl.trait.name), _type_text(impl.type_expr))


def _type_text(node: object) -> str:
    """A type expression without its positions."""
    if isinstance(node, (list, tuple)):
        return "[" + ",".join(map(_type_text, node)) + "]"
    if hasattr(node, "__dataclass_fields__"):
        return type(node).__name__ + _type_text([v for k, v in vars(node).items() if k not in ("line", "col")])
    return str(node)


def _remove(mod: A.Module, keys: set[Key]) -> None:
    def kept(name: str) -> bool:
        return ("name", name) not in keys

    for imp in mod.imports:
        if imp.names is not None:
            imp.names = [(n, a) for n, a in imp.names if kept(a or n)]
    mod.imports = [i for i in mod.imports if (i.names if i.names is not None else kept(i.alias or i.name))]
    gone = {id(m) for c in mod.classes if not kept(c.name) for m in c.method_defs}
    gone |= {id(m) for i in mod.impls if _impl_key(i) in keys for m in i.methods}
    mod.functions = [f for f in mod.functions if id(f) not in gone and ("." in f.name or kept(f.name))]
    others: list[list[Any]] = [mod.classes, mod.enums, mod.traits, mod.type_aliases, mod.constants]   # type: ignore[list-item]
    for items in others:
        items[:] = [d for d in items if kept(d.name)]
    mod.impls = [i for i in mod.impls if _impl_key(i) not in keys]
    mod.public = [n for n in mod.public if kept(n)]


# ---------- the child process ----------
class Host:
    """The process that runs the cells (runtime/repl.c)."""

    def __init__(self, exe: Path) -> None:
        command, self._commands = os.pipe()
        self._replies, reply = os.pipe()
        self._pending = b""
        # It reads the terminal, but not what is piped into the REPL.
        stdin = None if sys.stdin is not None and sys.stdin.isatty() else subprocess.DEVNULL
        self.process = subprocess.Popen([str(exe), str(command), str(reply)], pass_fds=(command, reply), stdin=stdin)
        os.close(command)
        os.close(reply)

    def run(self, library: Path) -> str:
        """ok, panic, or interrupted; or, when the process ended, task for a
        panic in a task and ended otherwise."""
        try:
            os.write(self._commands, f"{library}\n".encode())
        except BrokenPipeError:
            pass   # it may have said why
        return self._reply()

    def ended(self) -> str | None:
        """Whether the process ended since the last cell, as `run` says it."""
        readable = self._pending or select.select([self._replies], [], [], 0)[0]
        return self._reply() if readable else None

    def _reply(self) -> str:
        deadline = None
        while b"\n" not in self._pending:
            try:
                if not select.select([self._replies], [], [], deadline)[0]:
                    self.process.kill()   # it does not get to a safe point
                    deadline = None
                    continue
                got = os.read(self._replies, 64)
            except KeyboardInterrupt:
                # Ctrl-C reaches the process too, which stops at a safe point.
                deadline = 1.0
                continue
            if not got:
                return "ended"
            self._pending += got
        line, _, self._pending = self._pending.partition(b"\n")
        return line.decode()

    def close(self) -> int:
        os.close(self._commands)
        os.close(self._replies)
        try:
            return self.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.process.kill()
            return self.process.wait()


def _build_host(exe: Path) -> None:
    runtime = _find_runtime_dir()
    lib = _ensure_runtime_built(runtime)
    gc = gc_link_flags()
    whole = ([f"-Wl,-force_load,{lib}"] if sys.platform == "darwin" else
             ["-Wl,--whole-archive", str(lib), "-Wl,--no-whole-archive", "-rdynamic", "-ldl"])
    _call([_find_clang(), "-O1", "-std=c11", "-D_GNU_SOURCE", str(runtime / "repl.c"), *whole, *gc,
           "-lpthread", "-lm", "-o", str(exe)])


def _call(command: list[str]) -> None:
    done = subprocess.run(command, capture_output=True, text=True)
    if done.returncode != 0:
        raise CompileError(Diagnostic("<repl>", 1, 1, 1, f"linker error: {done.stderr.strip()}"))


def _machine() -> llvm.TargetMachine:
    llvm.initialize_native_target()
    llvm.initialize_native_asmprinter()
    llvm.initialize_native_asmparser()   # for spec 132
    target = llvm.Target.from_default_triple()
    return target.create_target_machine(opt=0, reloc="pic", codemodel="default")


# ---------- the session ----------
class Repl:
    def __init__(self, show: Callable[[CompileError, dict[str, str]], None],
                 link_libs: list[str] | None = None, link_dirs: list[str] | None = None) -> None:
        self._show = show
        self._link = [f"-L{d}" for d in link_dirs or []] + [f"-l{lib}" for lib in link_libs or []]
        self._dir = tempfile.TemporaryDirectory(prefix="rwc-repl-")
        self._machine = _machine()
        self._host: Host | None = None
        self._count = 0   # libraries made
        self.forget()

    def forget(self) -> None:
        self._stop()
        self.inputs: list[_Input] = []
        self.variables: dict[str, Variable] = {}
        self._slots = 0

    def _stop(self) -> int:
        host, self._host = self._host, None
        return host.close() if host else 0

    def close(self) -> None:
        self._stop()
        self._dir.cleanup()

    def sources(self, text: str = "") -> dict[str, str]:
        return {f"<input {i}>": t for i, t in enumerate([*(x.text for x in self.inputs), text], 1)}

    @staticmethod
    def note(text: str) -> None:
        print(f"note: {text}", file=sys.stderr)

    # ---- compiling ----
    def _load(self, text: str, removed: list[set[Key]]) -> tuple[LoadedProgram, set[Key]]:
        """The program with the cell `text`, and what the cell defines.
        `removed` is what to leave out of each earlier cell."""
        names = list(self.sources(text))
        cell = _parse_cell(text, names[-1], len(self.inputs))
        keys = {key for key, _ in _definitions(cell)}
        parts = []
        for i, old in enumerate(self.inputs):
            mod = _parse_cell(old.text, names[i], i)
            _remove(mod, {*old.removed, *removed[i], *keys, ("name", CELL)})
            parts.append(mod)
        root = merge_modules([*parts, cell], sealed=False)
        path = str(Path("rw__repl.rw"))   # as if in the current directory
        return load_program("", path, root=root, root_files=names), keys

    def _check(self, text: str) -> tuple[LoadedProgram, Any, Cell, set[Key], list[set[Key]], list[str]]:
        """Analyze the program with the cell `text`. Earlier definitions that the
        cell breaks are left out, with a note for each."""
        removed: list[set[Key]] = [set() for _ in self.inputs]
        notes: list[str] = []
        first: CompileError | None = None
        while True:
            program, keys = self._load(text, removed)
            replaced = {key[1] for key in keys if key[0] == "name"}
            cell = Cell(CELL, lambda sema, replaced=replaced: self._enter(sema, replaced))   # type: ignore[misc]
            try:
                sema = analyze_program(program, program.paths[program.root_name], require_main=False, cell=cell)
                notes += [f"removed the variable `{n}`: its type `{v.type}` is not the same any more"
                          for n, v in self.variables.items() if n not in cell.before and n not in replaced]
                return program, sema, cell, keys, removed, notes
            except CompileError as e:
                first = first or e
                broken = self._broken(e, removed)
                if broken is None:
                    # The cell itself is wrong, or what it did to the others is too much.
                    own = [d for d in e.diagnostics if d.file == f"<input {len(self.inputs) + 1}>"]
                    raise (CompileError(*own) if own else first) from None
                i, key, message = broken
                removed[i].add(key)
                notes.append(f"removed `{' '.join(key[1:] if key[0] == 'name' else ('impl', key[1]))}`, "
                             f"which does not compile any more: {message}")

    def _enter(self, sema: Sema, replaced: set[str]) -> dict[str, T.Type]:
        """The types of the variables in this analysis. One whose type changed
        is left out: its value is made of other parts."""
        found = {}
        for name, var in self.variables.items():
            ty = T.moved(var.type, lambda m, n: sema._classes_by_module.get(m, {}).get(n))
            if name not in replaced and ty is not None and T.layout(ty) == var.layout:
                found[name] = ty
        return found

    def _broken(self, e: CompileError, removed: list[set[Key]]) -> tuple[int, Key, str] | None:
        """The earlier definition that the first error is in, if all are in such."""
        where = {f"<input {i + 1}>": i for i in range(len(self.inputs))}
        if not all(d.file in where for d in e.diagnostics):
            return None
        d = e.diagnostics[0]
        i = where[d.file]
        mod = _parse_cell(self.inputs[i].text, d.file, i)
        _remove(mod, {*self.inputs[i].removed, *removed[i]})
        above = [(line, key) for key, line in _definitions(mod) if line <= line_base(i) + d.line]
        return (i, max(above)[1], d.message) if above else None

    def _library(self, program: LoadedProgram, sema: Any, cell: Cell) -> Path:
        module = llvm.parse_assembly(str(generate(program, sema, cell=cell)))
        module.triple = llvm.get_default_triple()
        # Most of it is functions that this cell does not use.
        passes = llvm.create_module_pass_manager()
        passes.add_global_dce_pass()
        passes.run(module)
        self._count += 1
        base = Path(self._dir.name) / f"cell{self._count}"
        obj, lib = base.with_suffix(".o"), base.with_suffix(".so")
        obj.write_bytes(self._machine.emit_object(module))
        undefined = ["-Wl,-undefined,dynamic_lookup"] if sys.platform == "darwin" else []
        _call([_find_clang(), "-shared", *undefined, str(obj), "-o", str(lib), *self._link])
        obj.unlink()
        return lib

    # ---- running ----
    def run(self, text: str) -> bool:
        """Compile and run a cell; whether that worked. What it defines is kept
        when it compiles, its variables only when it runs to the end."""
        if self._host is not None and (how := self._host.ended()) is not None:
            self._lose(how)
        try:
            program, sema, cell, keys, removed, notes = self._check(text)
            assembly.verify(program, sema, _find_clang(), llvm.get_default_triple(), [])
            cell.load = {n: self.variables[n].slot for n in cell.before}
            after = {n: ty for n, ty in cell.after.items() if not n.startswith("__")}
            slots = self._slots
            for name in after:
                if name in cell.before and name not in cell.redeclared:
                    cell.store[name] = cell.load[name]
                else:
                    cell.store[name] = slots
                    slots += 1
            statements = next(f for f in program.root.functions if f.name == CELL).body
            library = self._library(program, sema, cell) if statements else None
        except CompileError as e:
            self._show(e, self.sources(text))
            return False
        for note in notes:
            self.note(note)
        for old, gone in zip(self.inputs, removed, strict=True):
            old.removed |= gone | keys
        self.inputs.append(_Input(text))
        self.variables = {n: v for n, v in self.variables.items() if n in cell.before}
        if library is None:
            return True
        self._slots = slots
        outcome = self._run(library)
        if outcome == "ok":
            self.variables = {n: Variable(ty, T.layout(ty), cell.store[n]) for n, ty in after.items()}
        elif outcome == "interrupted":
            print("interrupted", file=sys.stderr)
        elif outcome != "panic":
            self._lose(outcome)
        return outcome == "ok"

    def _lose(self, how: str) -> None:
        """Go on after the process ended."""
        code = self._stop()
        if how == "ended" and code >= 0:
            raise Exited(code)
        why = "a task panicked" if how == "task" else (
            "interrupted" if code == -signal.SIGKILL else f"the process ended with signal {-code}")
        print(f"{why}; the definitions are still there, the variables are not", file=sys.stderr)
        self.variables = {}

    def _run(self, library: Path) -> str:
        if self._host is None:
            exe = Path(self._dir.name) / "host"
            if not exe.exists():
                _build_host(exe)
            self._host = Host(exe)
        sys.stdout.flush()
        return self._host.run(library)

    def type_of(self, text: str) -> str | None:
        """The type of an expression, or None after showing why it has none."""
        try:
            program, sema, *_ = self._check(text)
        except CompileError as e:
            self._show(e, self.sources(text))
            return None
        body = next(f for f in program.root.functions if f.name == CELL).body
        if len(body) != 1 or not isinstance(body[0], A.ExprStmt):
            print("error: not an expression", file=sys.stderr)
            return None
        return str(sema.expr_types[id(body[0].expr)])

    # ---- completion ----
    def complete(self, text: str) -> list[str]:
        """The names that can come at the end of `text`, the cell so far."""
        from .lsp import Workspace, complete

        try:
            definitions = []
            for i, old in enumerate(self.inputs):
                mod = _parse_cell(old.text, "", i)
                _remove(mod, {*old.removed})
                lines = old.text.split("\n")
                starts = sorted({line - line_base(i) for key, line in _definitions(mod)})
                definitions.append(self._only(lines, starts))
        except CompileError:
            return []
        *before, last = text.split("\n")
        header = "import " if last.lstrip().startswith("import") else "from "
        if last.startswith(header) or before and before[0].startswith(("def", "class", "impl", "trait", "enum")):
            own = [*before, last]
        else:
            params = ", ".join(f"{n}: {v.type}" for n, v in self.variables.items())
            own = [f"def {CELL}({params}) -> void:", *("    " + line for line in [*before, last])]
        imports = [ln for d in definitions for ln in d if ln.startswith(("import ", "from "))]
        rest = [ln for d in definitions for ln in d if not ln.startswith(("import ", "from "))]
        lines = [*imports, *rest, *own]
        path = (Path.cwd() / "rw__repl.rw").resolve()
        workspace = Workspace()
        workspace.open[path] = "\n".join(lines)
        return [item["label"] for item in complete(workspace, path, len(lines), len(lines[-1]) + 1)]

    @staticmethod
    def _only(lines: list[str], starts: list[int]) -> list[str]:
        """The lines of the definitions that start at `starts`."""
        kept: list[str] = []
        for start in starts:
            end = start
            while end < len(lines) and (not lines[end].strip() or lines[end][0] in " \t#)]}"):
                end += 1
            kept += lines[start - 1:end]
        return kept


# ---------- reading ----------
def is_complete(text: str) -> bool:
    """Whether `text` can be a whole cell: no bracket, string, or block is open."""
    try:
        kinds = [t.kind for t in tokenize(text, "<input>")]
    except LexerError as e:
        line = text.split("\n")[e.line - 1]
        triple = line[e.col - 1:].lstrip("fbr").startswith('"""')
        return not (e.message.endswith("was never closed") or "unterminated" in e.message and triple)
    return kinds[-3:-1] != [TokenKind.COLON, TokenKind.NEWLINE]


def _has_block(text: str) -> bool:
    try:
        return any(t.kind is TokenKind.INDENT for t in tokenize(text, "<input>"))
    except LexerError:
        return False


def _cells_of_terminal(read: Callable[[str], str]) -> Iterator[str]:
    """Like Python: a cell with a block ends with an empty line."""
    lines: list[str] = []
    while True:
        try:
            line = read("... " if lines else ">>> ")
        except EOFError:
            print()
            return
        except KeyboardInterrupt:
            print()
            lines = []
            continue
        if not lines and not line.strip():
            continue
        lines.append(line)
        text = "\n".join(lines) + "\n"
        if line.strip() and (not is_complete(text) or _has_block(text)):
            continue
        if not line.strip() and not is_complete(text) and _open_bracket(text):
            continue
        yield text
        lines = []


def _open_bracket(text: str) -> bool:
    """Whether an empty line cannot end the cell: inside of brackets or a string."""
    try:
        tokenize(text, "<input>")
    except LexerError:
        return True
    return False


def _cells_of_file(lines: Iterator[str]) -> Iterator[str]:
    """Without a person who types the empty line, a block ends before the next
    line that is not a part of it."""
    cell: list[str] = []
    for raw in lines:
        line = raw.rstrip("\n")
        text = "\n".join(cell) + "\n"
        first = line.split("#")[0].split()
        goes_on = not line.strip() or line[0] in " \t" or first and first[0].rstrip(":") in ("else", "elif")
        if cell and not goes_on and is_complete(text):
            yield text
            cell = []
        if cell or line.strip():
            cell.append(line)
    if any(ln.strip() for ln in cell):
        yield "\n".join(cell) + "\n"


def _prepare_terminal(repl: Repl, cell: Callable[[], str]) -> None:
    """History and completion, when Python has readline."""
    try:
        import atexit
        import readline
    except ImportError:
        return
    history = cache_dir() / "repl_history"
    try:
        readline.read_history_file(history)
    except OSError:
        pass
    readline.set_history_length(1000)

    def save() -> None:
        try:
            history.parent.mkdir(parents=True, exist_ok=True)
            readline.write_history_file(history)
        except OSError:
            pass
    atexit.register(save)
    found: list[str] = []

    def completer(word: str, state: int) -> str | None:
        if state == 0:
            line = readline.get_line_buffer()[:readline.get_endidx()]
            if not line.strip():
                found[:] = [word + "    "]
            else:
                found[:] = sorted(n for n in repl.complete(cell() + line) if n.startswith(word))
        return found[state] if state < len(found) else None
    readline.set_completer(completer)
    readline.set_completer_delims(" \t\n`~!@#$%^&*()-=+[{]}\\|;:'\",<>/?.")
    libedit = "libedit" in (readline.__doc__ or "")
    readline.parse_and_bind("bind ^I rl_complete" if libedit else "tab: complete")
    if not libedit:
        readline.parse_and_bind("set completion-append-character \"\"")


def _command(repl: Repl, line: str) -> bool:
    """Run a line that starts with `:`; whether it was right."""
    name, _, rest = line[1:].strip().partition(" ")
    if name == "help":
        print(_HELP)
    elif name == "vars":
        for var, v in repl.variables.items():
            print(f"{var}: {v.type}")
    elif name == "reset":
        repl.forget()
    elif name == "type" and rest.strip():
        found = repl.type_of(rest.strip() + "\n")
        if found is None:
            return False
        print(found)
    else:
        print(f"error: unknown command `:{name}`; try `:help`", file=sys.stderr)
        return False
    return True


def main(show: Callable[[CompileError, dict[str, str]], None],
         link_libs: list[str] | None = None, link_dirs: list[str] | None = None) -> int:
    repl = Repl(show, link_libs, link_dirs)
    terminal = sys.stdin.isatty()
    failed = False
    try:
        if terminal:
            typed: list[str] = []

            def read(prompt: str) -> str:
                if prompt == ">>> ":
                    typed.clear()
                line = input(prompt)
                typed.append(line + "\n")
                return line
            _prepare_terminal(repl, lambda: "".join(typed))
            print(f"rwc {__version__}. `:help` tells what you can type; Ctrl-D leaves.")
            cells = _cells_of_terminal(read)
        else:
            cells = _cells_of_file(iter(sys.stdin))
        for text in cells:
            if text.startswith(":"):
                if text.split()[0] in (":quit", ":q"):
                    break
                failed |= not _command(repl, text.strip())
                continue
            try:
                failed |= not repl.run(text)
            except KeyboardInterrupt:   # while compiling
                print("interrupted", file=sys.stderr)
        return int(failed and not terminal)
    except Exited as e:
        return e.code
    finally:
        repl.close()
