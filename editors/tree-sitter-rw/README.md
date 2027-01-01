# tree-sitter-rw

A [tree-sitter](https://tree-sitter.github.io) grammar for rw: fast and exact highlighting,
folding, and selection in editors that use tree-sitter.

`grammar.js` follows [the syntax of rw](../../docs/specs/02-syntax-and-types.md). It accepts a
little more than `rwc`, whose errors come from the language server, `rwc lsp`.

## Neovim (0.10 or newer)

Build the parser, and put it and the queries where Neovim looks. You need a C compiler.

```sh
git clone --depth 1 https://github.com/rwlang-org/rw
cd rw/editors/tree-sitter-rw
mkdir -p ~/.config/nvim/parser ~/.config/nvim/queries/rw
cc -shared -fPIC -O2 -I src src/parser.c src/scanner.c -o ~/.config/nvim/parser/rw.so
cp queries/*.scm ~/.config/nvim/queries/rw/
```

Then in `~/.config/nvim/init.lua`:

```lua
vim.filetype.add({ extension = { rw = "rw" } })
vim.api.nvim_create_autocmd("FileType", {
  pattern = "rw",
  callback = function() vim.treesitter.start() end,
})
```

## Helix

In `~/.config/helix/languages.toml`, with a commit of this repository as `rev`:

```toml
[language-server.rwc]
command = "rwc"
args = ["lsp"]

[[language]]
name = "rw"
scope = "source.rw"
file-types = ["rw"]
comment-token = "#"
indent = { tab-width = 4, unit = "    " }
language-servers = ["rwc"]

[[grammar]]
name = "rw"
source = { git = "https://github.com/rwlang-org/rw", rev = "COMMIT", subpath = "editors/tree-sitter-rw" }
```

Then get the grammar and the query, and look at the result:

```sh
hx --grammar fetch
hx --grammar build
mkdir -p ~/.config/helix/runtime/queries/rw
cp queries/highlights.scm ~/.config/helix/runtime/queries/rw/
hx --health rw
```

## Zed

Zed gets languages from extensions. Make a directory with these files and install it with the
command `zed: install dev extension`:

```toml
# extension.toml
id = "rw"
name = "rw"
version = "0.1.0"
schema_version = 1
authors = ["you"]
repository = "https://github.com/rwlang-org/rw"

[grammars.rw]
repository = "https://github.com/rwlang-org/rw"
rev = "COMMIT"
path = "editors/tree-sitter-rw"
```

```toml
# languages/rw/config.toml
name = "rw"
grammar = "rw"
path_suffixes = ["rw"]
line_comments = ["# "]
tab_size = 4
```

`queries/highlights.scm` goes to `languages/rw/highlights.scm`.

## Changing the grammar

```sh
npm install
npx tree-sitter generate   # src/ is in the repository, because editors build from it
npx tree-sitter test       # test/corpus/
```

CI also parses every `.rw` file of the repository, and fails if `src/` is out of date.
