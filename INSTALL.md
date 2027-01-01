# Installing rw

`rw` consists of a Python-based compiler (`rwc`) and a small C runtime
(`librw.a`). Both need to be built before you can run programs, unless you
use a release build.

## Release builds

Each [GitHub Release](https://github.com/rwlang-org/rw/releases) has:

| Asset | What it is | Needs |
|---|---|---|
| `rw-<version>-macos-arm64.tar.gz`, `-linux-x86_64`, `-linux-arm64` | standalone `rwc` with the prebuilt runtime and the standard library | clang, Boehm GC 8.2+ (`bdw-gc` / `libgc-dev`); on Linux, glibc 2.39+ (built on Ubuntu 24.04) |
| `rw-<version>-py3-none-any.whl` | the Python package; the runtime is built on first use | Python 3.11+, clang, make, Boehm GC |
| `*.sha256`, `SHA256SUMS` | SHA-256 checksums | |

`install.sh` picks the build for your machine, checks its SHA-256 checksum, and
links `rwc` into `~/.local/bin`:

```sh
curl -fsSL https://raw.githubusercontent.com/rwlang-org/rw/main/install.sh | sh
```

`RW_VERSION`, `RW_INSTALL_DIR`, and `RW_BIN_DIR` change the version and the
directories. Or do it by hand:

```sh
# standalone
tar xzf rw-<version>-linux-x86_64.tar.gz
./rw-<version>-linux-x86_64/rwc run hello.rw

# wheel
pip install https://github.com/rwlang-org/rw/releases/download/v<version>/rw-<version>-py3-none-any.whl
rwc run hello.rw
```

### Docker

From the first release after 0.1.1, there is an image for x86_64 and arm64 with
clang, the Boehm GC, and git:

```sh
docker run --rm -v "$PWD:/work" ghcr.io/rwlang-org/rw run hello.rw
```

`rwc build` writes a Linux binary that needs `libgc.so.1` where it runs. Add
`--user "$(id -u):$(id -g)"` on Linux so that the files belong to you.

### Wheel

An installed wheel builds `librw.a` next to its copy of the runtime, or under
`~/.cache/rw/<version>/` if that directory is read-only. `RW_HOME` points rwc
at another directory holding `runtime/`, `stdlib/`, and `scripts/`.

## 1. Prerequisites

| Tool | Purpose | macOS | Linux (Ubuntu/Debian) |
|---|---|---|---|
| **uv** | Manage Python deps and runner | `brew install uv` or the official installer | `curl -LsSf https://astral.sh/uv/install.sh \| sh` |
| **clang** | Link LLVM IR to native binaries | Xcode Command Line Tools (`xcode-select --install`) | `sudo apt install clang` |
| **make** + **cc** | Build the C runtime `librw.a` | Xcode Command Line Tools | `sudo apt install build-essential` |
| **Boehm GC** | Garbage collector linked into every program | `brew install bdw-gc` | `sudo apt install libgc-dev` |
| OpenSSL 3 (optional) | Loaded by programs that use `tls://` addresses | `brew install openssl@3` | `sudo apt install libssl3` (usually there) |
| Python 3.12 | The compiler itself | Fetched automatically by uv | Fetched automatically by uv |

The GC is found through `pkg-config bdw-gc`, `brew --prefix bdw-gc`, or the
usual prefixes (`scripts/gc-prefix.sh`); set `RW_GC_PREFIX` to point at a
custom install.

On Alpine Linux (musl), llvmlite has no prebuilt wheel and must be built
against Alpine's LLVM 15; `scripts/test-alpine.sh` lists the packages and
commands, and CI runs it. The standalone release builds need glibc and do not
run on Alpine.

Python is pinned to 3.12 via `.python-version`. `uv sync` downloads it
automatically, so you do not need a system Python.

## 2. Clone the repository

```sh
git clone https://github.com/rwlang-org/rw.git
cd rw
```

## 3. Set up (two steps)

```sh
# (a) Create the Python virtualenv and install deps
uv sync --extra dev

# (b) Build the C runtime librw.a
make -C runtime
```

After this, `.venv/`, `runtime/librw.a`, and `uv.lock` exist and `rwc` is
usable.

## 4. Smoke tests

```sh
# Hello world
uv run rwc run examples/hello.rw
# => hello

# Async sample (spawn + await)
uv run rwc run examples/spawn_basic.rw
# => 7

# Full test suite (~3s)
uv run pytest
```

## 5. (Optional) Put `rwc` on your PATH

```sh
# A. This shell only
source .venv/bin/activate
rwc run examples/hello.rw

# B. Permanent symlink
ln -s "$PWD/.venv/bin/rwc" /usr/local/bin/rwc
```

## 6. (Optional) Editors

The language server, `rwc lsp`, comes with the compiler. It gives an editor errors while
typing, hover, go to definition, references, rename, completion, and formatting.

### VS Code

The extension is in [`editors/vscode`](editors/vscode/README.md). It is not in the
Marketplace yet, so build it (this needs Node.js) and install the file:

```bash
cd editors/vscode
npm ci
npx vsce package
code --install-extension rw-0.1.0.vsix
```

### Neovim

For the language server (Neovim 0.11 or newer), copy [`vim/lsp.lua`](vim/lsp.lua) into your
`init.lua`, or load it from there:

```lua
dofile("/path/to/rw/vim/lsp.lua")
```

For highlighting there are three ways:

- The syntax file, as for Vim below.
- tree-sitter with [nvim-treesitter](https://github.com/nvim-treesitter/nvim-treesitter):
  load [`vim/treesitter.lua`](vim/treesitter.lua) the same way, then run `:TSInstall rw`.
- tree-sitter without a plugin: see
  [`editors/tree-sitter-rw`](editors/tree-sitter-rw/README.md).

### Vim

`vim/` has highlighting, file type detection, and settings for indentation. In your `.vimrc`:

```vim
set runtimepath+=/path/to/rw/vim
```

In `init.lua` of Neovim, it is `vim.opt.runtimepath:append("/path/to/rw/vim")`.

### Helix and Zed

See [`editors/tree-sitter-rw`](editors/tree-sitter-rw/README.md).

## CLI cheat sheet

```
rwc build  foo.rw [-o foo]   # Build a native binary
rwc run    foo.rw            # Build and execute immediately
rwc repl                     # Type and run rw line by line
rwc doc                      # Write reference pages for the modules here to doc/
rwc emit-ir  foo.rw          # Dump the generated LLVM IR
rwc emit-ast foo.rw          # Dump the parsed AST
```

## Examples

See [`examples/`](examples/) for runnable snippets:

| File | What it shows |
|---|---|
| `hello.rw` | String literals and `print` |
| `arith.rw` | Int / float / bool, comparison, if/elif/else |
| `fib.rw` | Recursive `fib(20)` |
| `while_count.rw` | `while` loop from 1..5 |
| `spawn_basic.rw` | `spawn add(3, 4)` → `await` returns 7 |
| `spawn_many.rw` | 4 parallel fibers, summed |
| `spawn_string.rw` | `Future[string]` |

Run any of them with `uv run rwc run examples/<name>.rw`.

## Development workflow

```sh
uv sync --extra dev              # Install deps
make -C runtime                  # Build librw.a
uv run pytest -v                 # Run all tests
uv run pytest tests/test_e2e.py  # E2E only
```

To experiment with new syntax, edit
`rwc/lexer.py` → `rwc/parser.py` → `rwc/sema.py` → `rwc/irgen.py` in order.
Every file is kept under 500 lines.
