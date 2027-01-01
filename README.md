<div align="center">
  <img src="docs/assets/logo.png" alt="rw logo" width="320">

  [Specs](docs/specs/) | [Examples](examples/) | [Issues](https://github.com/rwlang-org/rw/issues) | [Roadmap](docs/roadmap.md) | [Changelog](CHANGELOG.md)
</div>

This is the main source code repository for **rw** — a statically typed,
async-first compiled language with a Python-flavored surface syntax. It
contains the compiler, the C runtime, and the language specs.

## Why rw?

- **Async first:** `spawn` / `await` and `Future[T]` are first-class. The
  runtime schedules 100k+ fibers over a pool of worker threads.
- **Familiar syntax:** Indentation, `def`, `elif`, `and` / `or` / `not`,
  `true` / `false`.
- **Static types:** Parameters and returns are annotated; the types of locals
  are inferred.
- **LLVM backend:** Native binaries on macOS arm64 and Linux x86_64 / arm64.

rw is a 0.x language: a minor release may change the syntax or the standard
library. See the [roadmap](docs/roadmap.md) for what 0.1 covers and what is
next.

## Quick Start

With a [release build](https://github.com/rwlang-org/rw/releases) (needs clang
and the Boehm GC, but not Python):

```sh
curl -fsSL https://raw.githubusercontent.com/rwlang-org/rw/main/install.sh | sh
export PATH="$HOME/.local/bin:$PATH"

cat > hello.rw <<'RW'
def main() -> int:
    print("hello, rw")
    return 0
RW
rwc run hello.rw
rwc repl          # type and run rw line by line
```

From a source checkout:

```sh
uv sync --extra dev
make -C runtime
uv run rwc run examples/hello.rw
uv run rwc check examples/hello.rw   # type-check only, no codegen
uv run rwc test tests/              # run test_* functions in test_*.rw files
uv run rwc watch examples/hello.rw  # rebuild and rerun on every change
```

For installation prerequisites and detailed setup, see [INSTALL.md](INSTALL.md).

## Editors

`rwc lsp` is a language server: errors while typing, hover, go to definition, references,
rename, completion, and formatting.

| Editor | Setup |
|---|---|
| VS Code | [`editors/vscode`](editors/vscode/README.md) |
| Neovim | [`vim/lsp.lua`](vim/lsp.lua) and [`vim/treesitter.lua`](vim/treesitter.lua), see [INSTALL.md](INSTALL.md#neovim) |
| Vim | `set runtimepath+=/path/to/rw/vim` for highlighting |
| Helix, Zed | [`editors/tree-sitter-rw`](editors/tree-sitter-rw/README.md) |

## A web server in rw

`examples/web.rw` is a small web framework written in rw, with routing, path
parameters, and an HTTP/1.1 server that handles each connection in its own
fiber:

```rw
import web
from web import App, Request, Response, text, param

def hello(req: Request) -> Response:
    return text(200, "hello, " + param(req, "name") + "\n")

def main() -> int:
    app: App = web.new_app()
    web.get(app, "/hello/:name", hello)
    return web.serve(app, 8080)
```

```sh
uv run rwc run examples/web_app.rw   # curl -i http://127.0.0.1:8080/hello/rw
```

See [docs/web-framework.md](docs/web-framework.md) for the API. The
[playground](playground/README.md), a page to write and run rw in the browser,
is built on it.

## Documentation

Also as a website: <https://rwlang-org.github.io/rw/>.

- [Tutorial](docs/tutorial/README.md): start here; nine short lessons
- [Cookbook](docs/cookbook/README.md): programs for common tasks
- [Language reference](docs/language.md): syntax, types, statements, concurrency, every builtin
- [Runtime design](docs/runtime.md): value layout, fibers and the scheduler, I/O, GC, rules for extending the runtime
- [Standard library](docs/stdlib.md): `bufio`, `fs`, `json`, `log`, `path`, `process`, `template`, `url`, `utf8`
- [Web framework](docs/web-framework.md)
- Japanese versions: [docs/ja/](docs/ja/)
- Design notes for each feature: [docs/specs/](docs/specs/)

## Getting Help

See [Issues](https://github.com/rwlang-org/rw/issues) and the language specs
under [`docs/specs/`](docs/specs/).

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md), pick any open issue, and send a pull
request.
