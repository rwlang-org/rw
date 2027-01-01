# `rwc lsp`

## Context

Editors have syntax highlighting for rw and nothing else.
[#51](https://github.com/rwlang-org/rw/issues/51) asks for a language server: one program that
gives every editor diagnostics, completion, and navigation through the
[Language Server Protocol](https://microsoft.github.io/language-server-protocol/) (LSP).

## Goals

- `rwc lsp` serves one editor on standard input and output. It comes with the compiler, so
  an editor needs nothing but `rwc`, and both always agree on the language.
- Diagnostics while typing, also for text that is not saved: the errors and warnings of
  `rwc check`.
- Hover, definition, references, rename, completion, document symbols, and formatting.

## Non-Goals

- The rules of `rwc lint` ([spec 119](119-rwc-lint.md)). They read the files on disk.
- Signature help, semantic tokens, inlay hints, code actions, and workspace symbols.
- Incremental analysis. A change analyzes the program of the file again, which takes 0.1 to
  0.2 seconds for the largest examples.
- Packages for editors: [#53](https://github.com/rwlang-org/rw/issues/53) (VS Code) and
  [#85](https://github.com/rwlang-org/rw/issues/85) (Neovim).

## Why Python

The issue leaves open whether to write it in Python or in Rust. A server in Rust would need
a second parser and type checker, or would have to run `rwc` and read its output, which has
errors but no types. In Python it uses the compiler's own tables. What the protocol needs
beyond that, JSON messages with a length in front, is too little for a dependency.

## What it answers

| Request | Answer |
|---|---|
| `textDocument/diagnostic` | The errors or warnings of the file. An error in an imported file is shown at the `import`. Labels ([spec 118](118-diagnostic-labels.md)) become related information |
| `textDocument/publishDiagnostics` | The same for all open files, for editors that do not ask for diagnostics |
| `textDocument/hover` | The declaration, with the type of a local, and the comment above the definition |
| `textDocument/definition` | The definition, also in the standard library and in dependencies |
| `textDocument/references` | The uses in every `.rw` file of the workspace. A method of a trait and those of its impls count as one |
| `textDocument/rename` | The same places. An alias from `as` is a name of its own |
| `textDocument/completion` | After a dot: fields, methods, variants, static methods, or the visible definitions of a module. After `import` and `from`: modules, and names of a module. Otherwise: the names in scope, builtins, types, and keywords |
| `textDocument/documentSymbol` | The definitions, with fields, methods, and variants inside |
| `textDocument/formatting` | The result of `rwc fmt` ([spec 104](104-rwc-fmt.md)) |

A rename is tried before it is answered. It is refused if the result has more errors than
before, or if one of the places, or another one, would then mean something else. So
`a` cannot become `b` where `b` is used for something different, even if that compiles. It is
also refused for builtins, modules, `self`, what is defined outside of the workspace, and in
a program that does not parse. Other files of the workspace that do not parse are left out.

## Implementation

`rwc/lsp.py` has the protocol and the requests, `rwc/index.py` finds what a name means.

`Index` walks the tree of each module with the scopes of sema and records a symbol for the
position of each name. It walks before sema, which rewrites the tree. What depends on a type,
like `f` in `x.f`, is looked up afterwards in the tables of sema. They are filled as far as
sema got, so a file with errors still has hover and completion.

The text at the cursor of a completion is usually not complete. The server puts a name that
nobody uses there, `rw__cursor`, and analyzes that text. If it does not parse, it tries to
end the line after the name, to close the open brackets, and to keep only the expression
before the dot. What the walker sees at the placeholder is what can be completed. If nothing
parses, the names of the last text that did are offered.

`load_program` takes the texts that are not saved (`sources`) in place of the files on disk.
All other state is the set of open files: an analysis is kept until the next change of any
file. Positions in the protocol count UTF-16 units, those of the compiler characters.

A test renames every name that a program defines at once and checks the result, for a part of
the examples and the standard library. A use that the index misses or takes for something
else would not compile.
