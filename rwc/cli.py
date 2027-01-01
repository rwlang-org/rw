"""Command-line entry point for the rw compiler (`rwc`)."""

from __future__ import annotations

import argparse
import difflib
import sys
from pathlib import Path
from typing import Callable, Optional, Sequence

from . import __version__
from .diagnostics import WARNING_RULES, CompileError, Diagnostic, DiagnosticRenderer, WarningPolicy, use_color
from .driver import check_directory, check_source, compile_freestanding, compile_source, emit_ast, emit_ir, run_executable
from .formatter import format_source
from .lexer import LexerError
from .loader import directory_module_of, module_files
from .parser import ParserError


def _read_source(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        print(f"error: no such file: {path}", file=sys.stderr)
        sys.exit(1)


def _rw_files(paths: list[str]) -> list[Path]:
    """The files in `paths`, and every `.rw` file under the directories in it."""
    files: list[Path] = []
    for name in paths:
        path = Path(name)
        files.extend(sorted(p for p in path.rglob("*.rw") if p.is_file()) if path.is_dir() else [path])
    return list(dict.fromkeys(files))


def _show(diags: Sequence[Diagnostic], sources: Optional[dict[str, str]] = None) -> None:
    """Print diagnostics. The files in `sources` are not read again."""
    renderer = DiagnosticRenderer(sources, use_color(sys.stderr))
    for diag in diags:
        print(renderer.render(diag), file=sys.stderr)


def _report(err: CompileError, source: str, src_path: Path) -> None:
    _show(err.diagnostics, {str(src_path): source})
    if err.truncated:
        print(f"too many errors; stopped after {len(err.diagnostics)}", file=sys.stderr)
    elif len(err.diagnostics) > 1:
        print(f"{len(err.diagnostics)} errors", file=sys.stderr)


def _render_warning(diag: Diagnostic) -> None:
    _show([diag])


def _disabled_rules(args: argparse.Namespace, known: Sequence[str]) -> frozenset[str]:
    """The rules that -W turns off (spec 73)."""
    disabled = set()
    for opt in args.W or []:
        name = opt[3:] if opt.startswith("no-") else opt
        if name not in known:
            print(f"error: unknown warning `{name}` (known: {', '.join(known)})", file=sys.stderr)
            sys.exit(2)
        if opt.startswith("no-"):
            disabled.add(name)
        else:
            disabled.discard(name)
    return frozenset(disabled)


def _warning_policy(args: argparse.Namespace) -> WarningPolicy:
    """The -W / --warn-as-error options as a policy (spec 73)."""
    return WarningPolicy(_render_warning, _disabled_rules(args, WARNING_RULES), args.warn_as_error)


def _add_warning_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("-W", action="append", metavar="[no-]RULE",
                   help=f"turn a warning off (no-RULE) or back on; rules: {', '.join(WARNING_RULES)}")
    p.add_argument("--warn-as-error", action="store_true", help="fail the build when there is any warning")


def cmd_build(args: argparse.Namespace) -> int:
    src_path = Path(args.input)
    source = _read_source(src_path)
    out_path = Path(args.output) if args.output else src_path.with_suffix(".o" if args.freestanding else "")
    if args.freestanding and (args.incremental or args.libs or args.lib_dirs):
        print("rwc: --freestanding makes an object file, without --incremental, -l, and -L", file=sys.stderr)
        return 2
    if args.target and not args.freestanding:
        print("rwc: --target needs --freestanding", file=sys.stderr)
        return 2
    try:
        if args.freestanding:
            compile_freestanding(source, str(src_path), out_path, target=args.target, checked=not args.unchecked,
                                 debug=args.debug, opt_level=args.opt, warnings=_warning_policy(args))
            return 0
        compile_source(source, filename=str(src_path), output=out_path, debug=args.debug,
                       checked=not args.unchecked, opt_level=args.opt, warnings=_warning_policy(args),
                       link_libs=args.libs, link_dirs=args.lib_dirs, incremental=args.incremental or None)
    except CompileError as e:
        _report(e, source, src_path)
        return 1
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    src_path = Path(args.input)
    source = _read_source(src_path)
    # Build into a temp file and run.
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / src_path.stem
        try:
            compile_source(source, filename=str(src_path), output=out,
                           checked=not args.unchecked, opt_level=args.opt, warnings=_warning_policy(args),
                           link_libs=args.libs, link_dirs=args.lib_dirs, incremental=args.incremental or None)
        except CompileError as e:
            _report(e, source, src_path)
            return 1
        return run_executable(out)


def cmd_emit_ir(args: argparse.Namespace) -> int:
    src_path = Path(args.input)
    source = _read_source(src_path)
    try:
        text = emit_ir(source, filename=str(src_path), checked=not args.unchecked)
    except (LexerError, ParserError) as e:
        # Wrap into CompileError for uniform reporting.
        from .diagnostics import Diagnostic
        diag = Diagnostic(str(src_path), e.line, e.col, getattr(e, "length", 1), e.message)
        _show([diag], {diag.file: source})
        return 1
    except CompileError as e:
        _report(e, source, src_path)
        return 1
    sys.stdout.write(text)
    if not text.endswith("\n"):
        sys.stdout.write("\n")
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    """Type-check each file without generating code (spec 48)."""
    status = 0
    checked: dict[Path, bool] = {}   # directory modules, and whether they passed
    for src_path in _rw_files(args.inputs):
        source = _read_source(src_path)
        directory = directory_module_of(src_path)
        try:
            if directory is None:
                check_source(source, filename=str(src_path), warnings=_warning_policy(args))
            elif directory not in checked:
                checked[directory] = False
                check_directory(directory, _warning_policy(args))
                checked[directory] = True
            elif not checked[directory]:
                continue   # reported with the first file
        except CompileError as e:
            _report(e, source, src_path)
            status = 1
            continue
        if not args.quiet:
            print(f"{src_path}: ok")
    return status


def cmd_lint(args: argparse.Namespace) -> int:
    """Report the warnings of the compiler and what the lint rules find (spec 119)."""
    from .lint import RULES, lint

    if args.rules:
        for name in WARNING_RULES:
            print(f"{name:<22}also a warning of `rwc build` and `rwc check`")
        for name, check in RULES.items():
            print(f"{name:<22}{check.__doc__}")
        return 0
    if not args.inputs:
        print("error: no files given", file=sys.stderr)
        return 2
    disabled = _disabled_rules(args, [*WARNING_RULES, *RULES])
    count = 0
    failed = False
    done: set[Path] = set()
    for src_path in _rw_files(args.inputs):
        source = _read_source(src_path)
        path = directory_module_of(src_path) or src_path
        if path in done:
            continue
        done.add(path)
        found: list[Diagnostic] = []
        policy = WarningPolicy(found.append, disabled)
        try:
            if path == src_path:
                check_source(source, filename=str(src_path), warnings=policy)
            else:
                check_directory(path, policy)
            # An import can bring in warnings; they belong to the other module.
            own = {str(src_path)} if path == src_path else {str(f) for f in module_files(path)}
            found = [d for d in found if d.file in own] + [d for d in lint(path) if d.code not in disabled]
        except CompileError as e:
            _report(e, source, src_path)
            failed = True
            continue
        _show(found)
        count += len(found)
    if count:
        print(f"{count} warning{'s' if count > 1 else ''}", file=sys.stderr)
    return 1 if failed or count else 0


def cmd_repl(args: argparse.Namespace) -> int:
    """Run what is typed, line by line (spec 124)."""
    from .repl import main as run

    return run(lambda e, sources: _show(e.diagnostics, sources), args.libs, args.lib_dirs)


def cmd_doc(args: argparse.Namespace) -> int:
    """Write reference pages from the comments in the source (spec 125)."""
    from . import doc

    for name in args.paths:
        if not Path(name).exists():
            print(f"error: no such file: {name}", file=sys.stderr)
            return 1
    docs = []
    status = 0
    for found in doc.build(args.paths):
        if isinstance(found, CompileError):
            _show(found.diagnostics)
            status = 1
        else:
            docs.append(found)
    if not docs:
        print("error: nothing to document", file=sys.stderr)
        return 1
    pages = doc.write(docs, Path(args.output), args.format == "markdown")
    print(f"wrote {len(pages)} pages; start at {pages[-1]}")
    return status


def cmd_lsp(args: argparse.Namespace) -> int:
    """Run the language server for editors (spec 121)."""
    from .lsp import main as serve

    return serve()


def cmd_fmt(args: argparse.Namespace) -> int:
    """Format files in place, or show what would change (spec 104)."""
    if args.paths == ["-"]:
        files = [Path("<stdin>")]
    else:
        files = _rw_files(args.paths)
    status = 0
    for path in files:
        stdin = args.paths == ["-"]
        source = sys.stdin.read() if stdin else _read_source(path)
        try:
            result = format_source(source)
        except (LexerError, ParserError) as e:
            diag = Diagnostic(str(path), e.line, e.col, e.length, e.message)
            _show([diag], {diag.file: source})
            status = 1
            continue
        if args.check:
            if result != source:
                status = 1
                sys.stdout.writelines(
                    ln if ln.endswith("\n") else ln + "\n\\ No newline at end of file\n"
                    for ln in difflib.unified_diff(
                        source.splitlines(keepends=True), result.splitlines(keepends=True),
                        str(path), f"{path} (formatted)"))
        elif stdin:
            sys.stdout.write(result)
        elif result != source:
            path.write_text(result, encoding="utf-8")
            print(f"formatted {path}")
    return status


def cmd_test(args: argparse.Namespace) -> int:
    """Find and run rw tests (spec 68)."""
    from .testrunner import run

    return run(args.paths, pattern=args.k, timeout=args.timeout, verbose=args.verbose, report_error=_report,
               link_libs=args.libs, link_dirs=args.lib_dirs)


def _packages(action: Callable[[], None]) -> int:
    from .manifest import FetchError
    from .packages import PackageError

    try:
        action()
    except CompileError as e:
        _report(e, "", Path())
        return 1
    except FetchError as e:
        print(f"error: the package {e}", file=sys.stderr)
        return 1
    except (PackageError, OSError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


def cmd_add(args: argparse.Namespace) -> int:
    """Add a git dependency (spec 107)."""
    from . import packages

    def action() -> None:
        name, source = packages.add(Path("."), args.url, args.tag, args.rev, args.name)
        print(f"added {name}: {source}")
    return _packages(action)


def cmd_remove(args: argparse.Namespace) -> int:
    from . import packages

    return _packages(lambda: packages.remove(Path("."), args.name))


def cmd_fetch(args: argparse.Namespace) -> int:
    from . import packages

    return _packages(lambda: packages.fetch(Path("."), args.locked))


def cmd_watch(args: argparse.Namespace) -> int:
    """Rebuild and rerun on every source change (spec 72)."""
    from .watch import watch

    src_path = Path(args.input)
    if not src_path.is_file():
        print(f"error: no such file: {src_path}", file=sys.stderr)
        return 1
    return watch(src_path, interval=args.interval, checked=not args.unchecked, opt_level=args.opt,
                 report_error=_report, args=[a for i, a in enumerate(args.args) if i or a != "--"],
                 warnings=_warning_policy(args), link_libs=args.libs, link_dirs=args.lib_dirs)


def cmd_emit_ast(args: argparse.Namespace) -> int:
    src_path = Path(args.input)
    source = _read_source(src_path)
    try:
        ast = emit_ast(source, filename=str(src_path))
    except (LexerError, ParserError) as e:
        from .diagnostics import Diagnostic
        diag = Diagnostic(str(src_path), e.line, e.col, getattr(e, "length", 1), e.message)
        _show([diag], {diag.file: source})
        return 1
    print(_format_ast(ast))
    return 0


def _format_ast(node, indent: int = 0) -> str:
    """Pretty-printer for AST nodes."""
    from dataclasses import is_dataclass, fields
    pad = "  " * indent
    if is_dataclass(node):
        cls = type(node).__name__
        lines = [f"{pad}{cls}"]
        for f in fields(node):
            v = getattr(node, f.name)
            if isinstance(v, list):
                lines.append(f"{pad}  {f.name}: [")
                for item in v:
                    lines.append(_format_ast(item, indent + 2))
                lines.append(f"{pad}  ]")
            elif is_dataclass(v):
                lines.append(f"{pad}  {f.name}:")
                lines.append(_format_ast(v, indent + 2))
            else:
                lines.append(f"{pad}  {f.name}: {v!r}")
        return "\n".join(lines)
    return f"{pad}{node!r}"


def _add_link_args(p: argparse.ArgumentParser) -> None:
    """-l / -L for C libraries used through extern "c" (spec 81)."""
    p.add_argument("-l", dest="libs", action="append", default=[], metavar="LIB",
                   help="link the C library LIB (repeatable)")
    p.add_argument("-L", dest="lib_dirs", action="append", default=[], metavar="DIR",
                   help="add DIR to the library search path (repeatable)")


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="rwc", description="rw language compiler")
    ap.add_argument("--version", action="version", version=f"rwc {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)

    opt_help = "LLVM optimization level 0-3 (default: $RW_OPT_LEVEL or 2; spec 70)"
    p_build = sub.add_parser("build", help="compile .rw to a native executable")
    p_build.add_argument("input")
    p_build.add_argument("-o", "--output", default=None)
    unchecked_help = "omit run-time checks for integer division (spec 42)"
    p_build.add_argument("--unchecked", action="store_true", help=unchecked_help)
    p_build.add_argument("-O", dest="opt", type=int, choices=range(4), default=None, metavar="LEVEL",
                         help=opt_help)
    p_build.add_argument("-g", dest="debug", action="store_true",
                         help="add debug information for lldb and gdb; the default level is then -O0 (spec 120)")
    incremental_help = "compile only the modules that changed, and keep the rest for the next time (spec 126)"
    p_build.add_argument("--incremental", action="store_true", help=incremental_help)
    p_build.add_argument("--freestanding", action="store_true",
                         help="make an object file that needs no operating system (spec 131)")
    p_build.add_argument("--target", metavar="TRIPLE",
                         help="with --freestanding: what to compile for, such as x86_64-unknown-none "
                              "(default: this machine's processor)")
    _add_warning_args(p_build)
    _add_link_args(p_build)
    p_build.set_defaults(func=cmd_build)

    p_run = sub.add_parser("run", help="compile and run a .rw file")
    p_run.add_argument("input")
    p_run.add_argument("--unchecked", action="store_true", help=unchecked_help)
    p_run.add_argument("-O", dest="opt", type=int, choices=range(4), default=None, metavar="LEVEL",
                       help=opt_help)
    p_run.add_argument("--incremental", action="store_true", help=incremental_help)
    _add_warning_args(p_run)
    _add_link_args(p_run)
    p_run.set_defaults(func=cmd_run)

    p_ir = sub.add_parser("emit-ir", help="print generated LLVM IR")
    p_ir.add_argument("input")
    p_ir.add_argument("--unchecked", action="store_true", help=unchecked_help)
    p_ir.set_defaults(func=cmd_emit_ir)

    p_check = sub.add_parser("check", help="type-check without generating code")
    p_check.add_argument("inputs", nargs="+", metavar="PATH", help="files, or directories to search for .rw files")
    p_check.add_argument("-q", "--quiet", action="store_true", help="print nothing for files that pass")
    _add_warning_args(p_check)
    p_check.set_defaults(func=cmd_check)

    p_lint = sub.add_parser("lint", help="type-check, and look for likely mistakes")
    p_lint.add_argument("inputs", nargs="*", metavar="PATH", help="files, or directories to search for .rw files")
    p_lint.add_argument("-W", action="append", metavar="[no-]RULE", help="turn a rule off (no-RULE) or back on")
    p_lint.add_argument("--rules", action="store_true", help="list the rules")
    p_lint.set_defaults(func=cmd_lint)

    p_repl = sub.add_parser("repl", help="run rw line by line")
    _add_link_args(p_repl)
    p_repl.set_defaults(func=cmd_repl)

    p_doc = sub.add_parser("doc", help="write reference pages from the comments in the source")
    p_doc.add_argument("paths", nargs="*", default=["."], metavar="PATH", help="files or directories (default: .)")
    p_doc.add_argument("-o", "--output", default="doc", metavar="DIR", help="where to write the pages (default: doc)")
    p_doc.add_argument("--format", choices=("html", "markdown"), default="html")
    p_doc.set_defaults(func=cmd_doc)

    p_lsp = sub.add_parser("lsp", help="run the language server, for editors")
    p_lsp.add_argument("--stdio", action="store_true", help="accepted because some editors pass it; it is the only way")
    p_lsp.set_defaults(func=cmd_lsp)

    p_fmt = sub.add_parser("fmt", help="format .rw files in place")
    p_fmt.add_argument("paths", nargs="+", metavar="PATH",
                       help="files or directories; - formats standard input to standard output")
    p_fmt.add_argument("--check", action="store_true",
                       help="write nothing; print a diff and exit with 1 if a file is not formatted")
    p_fmt.set_defaults(func=cmd_fmt)

    p_test = sub.add_parser("test", help="run test_* functions in test_*.rw / *_test.rw files")
    p_test.add_argument("paths", nargs="*", help="files or directories (default: .)")
    p_test.add_argument("-k", metavar="SUBSTRING", help="only tests whose name contains SUBSTRING")
    p_test.add_argument("--timeout", type=float, default=60.0, help="seconds per test (default 60)")
    p_test.add_argument("-v", "--verbose", action="store_true", help="show output of passing tests too")
    _add_link_args(p_test)
    p_test.set_defaults(func=cmd_test)

    p_watch = sub.add_parser("watch", help="rebuild and rerun a .rw file whenever its sources change")
    p_watch.add_argument("input")
    p_watch.add_argument("args", nargs=argparse.REMAINDER, help="arguments passed to the program")
    p_watch.add_argument("--interval", type=float, default=0.5, metavar="SECONDS",
                         help="how often to look for changes (default 0.5)")
    p_watch.add_argument("--unchecked", action="store_true", help=unchecked_help)
    p_watch.add_argument("-O", dest="opt", type=int, choices=range(4), default=None, metavar="LEVEL",
                         help=opt_help)
    _add_warning_args(p_watch)
    _add_link_args(p_watch)
    p_watch.set_defaults(func=cmd_watch)

    p_add = sub.add_parser("add", help="add a dependency from a git repository to rw.toml")
    p_add.add_argument("url", help="https://, ssh://, or file:// URL")
    version = p_add.add_mutually_exclusive_group()
    version.add_argument("--tag", default="", help="default: the newest X.Y.Z tag, else the current commit")
    version.add_argument("--rev", default="", help="a full commit id")
    p_add.add_argument("--name", default="", help="the name to import it by (default: its package name)")
    p_add.set_defaults(func=cmd_add)

    p_remove = sub.add_parser("remove", help="remove a dependency from rw.toml")
    p_remove.add_argument("name")
    p_remove.set_defaults(func=cmd_remove)

    p_fetch = sub.add_parser("fetch", help="download the dependencies and update rw.lock")
    p_fetch.add_argument("--locked", action="store_true", help="fail if rw.lock does not match rw.toml")
    p_fetch.set_defaults(func=cmd_fetch)

    p_ast = sub.add_parser("emit-ast", help="print parsed AST")
    p_ast.add_argument("input")
    p_ast.set_defaults(func=cmd_emit_ast)

    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
