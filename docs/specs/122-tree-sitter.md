# A tree-sitter grammar

## Context

Neovim, Helix, and Zed highlight, fold, and select code by a
[tree-sitter](https://tree-sitter.github.io) tree, which they update on every key. rw had only
a Vim syntax file with regular expressions.
[#52](https://github.com/rwlang-org/rw/issues/52) asks for a grammar.

## Goals

- `editors/tree-sitter-rw/`: the grammar, the generated parser, and the query for highlighting.
- It parses every program that `rwc` accepts.
- Steps for Neovim, Helix, and Zed, in its [README](https://github.com/rwlang-org/rw/blob/main/editors/tree-sitter-rw/README.md).

## Non-Goals

- Use in the compiler. `rwc` keeps its parser, which has better error messages.
- Rejecting what `rwc` rejects. The language server ([spec 121](121-language-server.md)) shows errors.
- A repository of its own, and packages for npm, crates.io, or PyPI. The editors can take a
  grammar from a directory of a repository, and here a change of the syntax and of the
  grammar can be in one pull request.

## Design

The rules follow [the grammar of spec 02](02-syntax-and-types.md). Where it has one rule for
each level of operators, this one has precedences, so that the tree has no empty levels.
Words like `select` and `pass`, which only mean something in one place, stay names elsewhere.

Line breaks and indentation need state, so `src/scanner.c` makes the tokens for them. It is
asked only where one of them can come, which is never inside brackets. A comment as deep as
a block belongs to it, also after its last statement.

`src/parser.c` is generated but in the repository, because editors build from it. CI
generates it again and fails if it differs, runs the corpus tests, and parses every `.rw`
file of the repository.
