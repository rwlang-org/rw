# `rwc doc`

## Context

The comments above definitions already say what they are for, and editors show them on hover
([spec 121](121-language-server.md)). Without an editor, one has to read the source.
[#50](https://github.com/rwlang-org/rw/issues/50) asks for reference pages made from them.

## Goals

- What a documentation comment is.
- `rwc doc` writes HTML that works without a server, or Markdown.
- The site has the API of the standard library, made from `stdlib/` on every push.

## Non-Goals

- A docstring, as in Python. The standard library and the examples use comments, and a string
  in a body would be a statement that does nothing.
- Links from a type in a signature to its definition, and search.
- Running the examples in comments.

## Documentation comments

```rw
# Geometry on a grid.
#
#   import geo
#   geo.area(geo.Rect(2, 3))

# A rectangle. Both sides are at least 1.
class Rect:
    w: int
    # Counted downwards.
    h: int

    # The same rectangle on its side.
    def turned(self) -> Rect:
        return Rect(self.h, self.w)
```

- The comment lines **right above** a definition, a field, a variant, or a method belong to
  it. An empty line between them ends the connection.
- The comment at the **first line** of a file is about the module. In a directory module
  ([spec 117](117-directory-modules.md)), it is that of the first file.
- The text is Markdown. Lines after an empty one that are indented by two or more spaces are
  rw code, as in the example. A block in ``` fences is code too.
- The HTML has paragraphs, lists, code, links, and bold text. Anything else, HTML included, is
  shown as it is written.

## What is on the pages

`rwc doc [PATH...] [-o DIR] [--format html|markdown]` writes a page for each module and an
index. A directory stands for the modules in it, without test files.

A page has the public definitions: those with `pub` if the module has any, and otherwise all
but `main`. Names that start with `_` are left out, also those of fields and methods. Each has
its source up to the body, its comment, and its parts. Impls are listed at the end.

A module with errors is reported and left out, and the exit status is 1. The program is checked
because the same analysis as for the language server finds the definitions.

## The site

`scripts/mkdocs_hooks.py` adds the Markdown pages for `stdlib/` to the site when it is built,
so they are in its navigation and search, and are never out of date. The handwritten
[reference](../stdlib.md) stays for what belongs to no single definition.
