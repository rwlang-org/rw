# rw Language Reference

rw is a statically typed, compiled language with a Python-flavored surface
syntax. The compiler `rwc` (written in Python) translates rw source to LLVM IR,
and clang links it with the C runtime `librw.a` and the Boehm GC into a native
executable.

This document is the reference for the whole language. It is based on the
compiler's implementation (`rwc/lexer.py`, `rwc/parser.py`, `rwc/desugar.py`,
`rwc/sema.py`, `rwc/loader.py`, `rwc/cli.py`). The design history lives in the
specs under `docs/specs/`, cited at the end of each section as "Details:
spec NN". Where a spec and the implementation disagree, this document follows
the implementation.

A Japanese version is available at [ja/language.md](ja/language.md).

## Contents

1. [Overview](#1-overview)
2. [Lexical structure](#2-lexical-structure)
3. [Types](#3-types)
4. [Declarations and statements](#4-declarations-and-statements)
5. [Expressions and operators](#5-expressions-and-operators)
6. [Concurrency](#6-concurrency)
7. [Modules and imports](#7-modules-and-imports)
8. [Builtin function reference](#8-builtin-function-reference)
9. [Errors and run-time checks](#9-errors-and-run-time-checks)
10. [Spec index](#10-spec-index)

---

## 1. Overview

### 1.1 Program structure

An rw program consists of one or more modules (`.rw` files). The file passed
to the compiler is the entry module, and it must define `def main() -> int`.
`main` takes no arguments, and its return value becomes the process exit
status (the OS truncates it to the low 8 bits, so `return 300` exits with
44).

```rw
def main() -> int:
    print("hello, rw")
    return 0
```

Only nine kinds of items may appear at the top level of a module. `import`s
come before everything else.

| Item | Example |
|---|---|
| import | `import json`, `from path import join` |
| constant | `MAX: int = 10` |
| type alias | `type Score = Dict[string, int]` |
| record | `class Point:` |
| enum | `enum Color:` |
| trait | `trait Shape:` ([4.18](#418-traits)) |
| implementation of a trait | `impl Shape for Circle:` |
| function | `def add(a: int, b: int) -> int:` |
| C function | `extern "c" def abs(n: i32) -> i32` |

Statements (assignments, expressions) cannot appear at the top level. There
are no mutable global variables.

### 1.2 Compiling and running

`rwc` has the following subcommands (in the repository, run them as
`uv run rwc ...`).

| Command | Description |
|---|---|
| `rwc build FILE [-o OUT] [-O N] [-g] [--incremental] [--unchecked] [-W no-RULE] [--warn-as-error] [-l LIB] [-L DIR]` | Build an executable. Without `-o`, the output is `FILE` with its extension removed. `-l` / `-L` link C libraries ([4.16](#416-calling-c-extern-c)). `-g` adds debug information for lldb and gdb, and makes `-O0` the default ([spec 120](specs/120-debug-information.md)) |
| `rwc build --freestanding FILE [--target TRIPLE] [-o OUT]` | Build an object file that needs no operating system, for a kernel ([4.16](#416-calling-c-extern-c)). Without `-o`, the output is `FILE` with `.o` |
| `rwc run FILE [-O N] [--incremental] [--unchecked] [-W no-RULE] [--warn-as-error] [-l LIB] [-L DIR]` | Build in a temporary directory, run it, and return its exit status. No arguments can be passed to the program |
| `rwc check [-q] [-W no-RULE] [--warn-as-error] PATH...` | Type-check only; no IR generation or linking. A directory stands for every `.rw` file under it. A file without `main` is checked as a library, and the files of a directory module ([7.3](#73-modules-of-several-files)) together. Prints `FILE: ok` for each file that passes (`-q` suppresses it). Exit status 1 if any file fails |
| `rwc lint [-W no-RULE] PATH...` | Type-check, and report likely mistakes: the warnings below, unused imports and functions, code that can never run, and names that hide others. `--rules` lists the rules. Exit status 1 if anything is found ([spec 119](specs/119-rwc-lint.md)) |
| `rwc fmt [--check] PATH...` | Format files, and the `.rw` files in directories, in place. `--check` writes nothing, prints a diff, and exits with status 1 if a file is not formatted. `-` formats standard input to standard output ([spec 104](specs/104-rwc-fmt.md)) |
| `rwc repl [-l LIB] [-L DIR]` | Run rw line by line: type an expression to see its value, a statement, or a definition. Variables and definitions stay until Ctrl-D, also after an error. `:help` lists the commands ([spec 124](specs/124-repl.md)) |
| `rwc doc [PATH...] [-o DIR] [--format html\|markdown]` | Write reference pages for the modules in `PATH` (default: `.`) to `DIR` (default: `doc`), from their definitions and the comments above them ([2.1](#21-comments-and-lines), [spec 125](specs/125-rwc-doc.md)) |
| `rwc lsp` | Run the language server, which gives editors diagnostics, hover, go to definition, references, rename, completion, and formatting. An editor starts it and talks to it on standard input and output ([spec 121](specs/121-language-server.md)) |
| `rwc add URL [--tag TAG \| --rev COMMIT] [--name NAME]` | Add a dependency from a git repository to `rw.toml` and fetch it. Default: the newest `X.Y.Z` tag, else the current commit ([spec 107](specs/107-git-dependencies.md)) |
| `rwc remove NAME` | Remove a dependency from `rw.toml` |
| `rwc fetch [--locked]` | Download the dependencies and update `rw.lock`. `--locked` fails if `rw.lock` would change. No other command uses the network |
| `rwc test [PATH...] [-k SUBSTR] [--timeout SEC] [-v] [-l LIB] [-L DIR]` | Run the `test_*` functions in `test_*.rw` / `*_test.rw` files ([9.4](#94-tests-rwc-test-and-assert_eq)) |
| `rwc watch [--interval SEC] [-O N] [--unchecked] [-l LIB] [-L DIR] [-W no-RULE] [--warn-as-error] FILE [-- ARGS...]` | Build and run `FILE`, then stop, rebuild, and rerun it whenever a file it can import ([7.2](#72-search-path)) changes. Build errors are printed and it waits for the next change. Ctrl-C exits ([spec 72](specs/72-rwc-watch.md)) |
| `rwc emit-ir FILE [--unchecked]` | Write the generated LLVM IR to stdout |
| `rwc emit-ast FILE` | Print the AST of the entry module |
| `rwc --version` | Print the version |

Options:

- `-O N` (`-O0` to `-O3`): the LLVM optimization level passed to clang.
  Without it, the level comes from the environment variable `RW_OPT_LEVEL`,
  and otherwise defaults to 2. Out-of-range values are an error. Only `build`
  and `run` accept it.
- `--incremental`: compile only the modules that a change affects, and take the
  others from the cache in `~/.cache/rw/build`. Functions are then not inlined
  across modules ([spec 126](specs/126-incremental-builds.md)). `build` and `run`
  accept it; `watch` always does this.
- `--unchecked`: omit the run-time checks for integer division
  ([9.2](#92-run-time-checks)). `build`, `run`, and `emit-ir` accept it.
- `-W no-RULE` / `-W RULE`: turn a warning rule off or back on. The rules
  are `unused-variable` (a local that is never read; a name starting with
  `_` is exempt) and `non-exhaustive-match` (a value `match` that some
  value matches no arm of, [4.10](#410-match)). `build`, `run`, `check`,
  and `watch` accept it.
- `--warn-as-error`: report warnings as errors and fail. `build`, `run`,
  `check`, and `watch` accept it.

Warnings (`warning[RULE]: ...`) do not stop the build.
Each error is a diagnostic with the file name, line, column, and a caret. Other places
that matter, such as the first of two definitions, are shown with `---` and a text
([spec 118](specs/118-diagnostic-labels.md)). On a terminal there are colors. The
type checker reports every error it finds, up to 20; a syntax error stops the
compiler at once. A misspelled name gets a
`help: did you mean ...?` line, and a type mismatch gets the conversion that
fixes it, such as `float(...)`.

If the C runtime `runtime/librw.a` is missing, the first build creates it with
`make -C runtime`. Linking needs `clang` (or `cc`) and the Boehm GC.

Details: [spec 48](specs/48-rwc-check.md), [spec 49](specs/49-did-you-mean.md),
[spec 68](specs/68-rwc-test.md), [spec 70](specs/70-optimization-levels.md),
[spec 73](specs/73-warnings.md), [spec 84](specs/84-multiple-errors.md)

### 1.3 Environment variables

| Variable | Read by | Meaning |
|---|---|---|
| `NO_COLOR` | compiler | If set to anything, errors and warnings have no colors |
| `RW_OPT_LEVEL` | compiler | Optimization level when `-O` is omitted (0–3, default 2) |
| `RW_INCREMENTAL` | compiler | `1` makes every build incremental, as with `--incremental` |
| `RW_STDLIB` | compiler | Standard library directory (default: the repository's `stdlib/`) |
| `RW_GC_PREFIX` | compiler (`scripts/gc-prefix.sh`) | Install prefix of the Boehm GC; overrides the pkg-config / brew search |
| `RW_WORKERS` | run time | Number of worker threads that run fibers (1–64, default: CPU count) |
| `RW_PREEMPT_MS` | run time | Preemption time slice in milliseconds (0–60000, default 10; 0 disables it) |
| `RW_AIO_THREADS` | run time | Size of the thread pool that takes over blocking I/O (1–64, default 4) |
| `RW_OPENSSL_DIR` | run time | Directory of the OpenSSL 3 library that `tls://` uses (default: search for it) |

The three run-time variables with numbers ignore out-of-range or non-numeric values and use
the default. `RW_OPT_LEVEL` ignores a value that is not a number, but a number
of 4 or more is an error.

---

## 2. Lexical structure

The complete grammar, in EBNF, is in
[spec 02](specs/02-syntax-and-types.md); this chapter explains the tokens.

### 2.1 Comments and lines

- Source is UTF-8 text.
- A comment runs from `#` to the end of the line. There are no block
  comments. The comment lines right above a definition, and those at the start of a
  file, are its documentation: Markdown for `rwc doc` and for editors.
- One statement per line. Inside `()`, `[]`, and `{}`, newlines, comments, and
  indentation are ignored, so a long expression, list, or parameter list can
  span lines. There is no `\` line continuation; use parentheses.
- A trailing comma is allowed in any bracketed list: `[1, 2,]`, `f(a, b,)`.
- Blank lines and comment-only lines are ignored for indentation.

### 2.2 Indentation

Blocks are delimited by indentation, as in Python. The line after one ending
in `:` is indented one level deeper, and returning to the outer depth closes
the block.

- Any indentation width works, but lines in one block must line up. A
  dedent that matches no enclosing depth is an error.
- Mixing tabs and spaces in one line's indentation is an error.
- A block cannot be empty; write `pass` ([4.9](#49-break--continue--pass)).

### 2.3 Identifiers

A letter or `_`, followed by letters, digits, and `_`. Identifiers are
case-sensitive. Keywords cannot be used as identifiers.

### 2.4 Keywords

The lexer reserves these 44 keywords:

```
def return if elif else while for in break continue match case
assert with defer lambda and or not true false
spawn await class enum type import from as extern
void int float bool string Bytes List Option Result Future
Some None Ok Err
```

`extern` introduces a C function declaration ([4.16](#416-calling-c-extern-c)).

### 2.5 Names that are special in context

These names are not keywords, but have a special meaning in certain positions.

| Name | Where it is special |
|---|---|
| `Dict`, `Callable`, `Channel`, `ptr`, `tuple` / `Tuple` | in type position, followed by `[` |
| `Mutex` | as a type name |
| `Never` | as the return type of a function ([4.1](#41-functions)) |
| `range` | only in a `for x in range(...)` header |
| `select` | as a statement, on a line that is exactly `select:` ([6.3](#63-channels)) |
| `pass` | as a statement, on a line that is exactly `pass` ([4.9](#49-break--continue--pass)) |
| `self` | the first parameter of a method |
| `trait`, `impl` | At the start of a top-level item ([4.18](#418-traits)) |
| `Self` | As a type in a trait or an impl |
| `_` | discards a value in tuple unpacking; a wildcard in a value `match` |
| `str` and the other builtin names | as function calls ([chapter 8](#8-builtin-function-reference)) |

`int(...)` and `float(...)` are keywords, but followed by `(` they act as
conversion functions.

### 2.6 Literals

**Integers** (`int`, 64-bit signed)

| Form | Examples |
|---|---|
| decimal | `0`, `42`, `1_000_000` |
| hexadecimal | `0xff`, `0XFF` |
| octal | `0o17` |
| binary | `0b1010` |

- A single `_` may separate two digits. One right after the prefix, at the
  start or end, or doubled, is an error.
- There are no negative literals; `-5` is unary minus.
- A decimal with leading zeros (`007`) is an error. Write octal as `0o7`.
  A run of zeros (`000`) is allowed.

**Floats** (`float`, IEEE 754 double)

Written as `3.14`, `1e10`, `2.5E-3`, `1_000.5`. A decimal point needs digits on
both sides (`.5` and `5.` are not allowed). With an exponent, the literal is a
`float` even without a decimal point.

**Strings** (`string`)

Enclosed in double quotes; there are no single-quoted strings. A string must
end on the line where it starts, unless it uses triple quotes (below). Only
these escapes exist; any other is an error.

| Escape | Meaning |
|---|---|
| `\n` | newline |
| `\t` | tab |
| `\r` | carriage return |
| `\\` | backslash |
| `\"` | double quote |
| `\0` | NUL byte |
| `\x1b` | the ASCII character with this code: two hexadecimal digits, up to `7f` |
| `\u{1F600}` | the Unicode character with this code, as UTF-8: 1 to 6 hexadecimal digits |

`r"..."` is a raw string: a backslash is an ordinary character, so `r"\d"` has two
characters. It cannot contain `"`.

`"""..."""` may span lines and contain `"`. When the text starts on the line
after the opening quotes, that line break and the indentation of the source are
removed:

```rw
def usage() -> string:
    return """
        Usage: rw FILE
          -h  help
        """                 # "Usage: rw FILE\n  -h  help\n"
```

The indentation removed is what all the lines have in common, including the line
of the closing quotes and leaving out blank lines. Put the closing quotes right after the text
to have no line break at the end. The prefixes work here too: `r"""..."""`,
`f"""..."""`.

**f-strings**

In `f"..."`, each `{expr}` is replaced by `str()` of the expression. `{{` and
`}}` are a literal `{` and `}`. The text parts take the usual escapes. The
expression may contain string literals and brackets (`f"{d["k"]}"`). There is
no `!r` or `=`. `f"a{x}b"` expands to
`"a" + str(x) + "b"`, so the expression may have any type that `str()`
accepts ([3.13](#313-equality-ordering-print)).

A `:` after the expression starts a format spec,
`[[fill]align][+][0][width][.precision][type]`, as in Python:

| Part | Meaning |
|---|---|
| `<` `>` `^` | align left, right, or center, padding with the character before it (a space by default). Numbers go right and other values left by default |
| `+` | show the sign of a positive number |
| `0` | pad a number with zeros after its sign |
| width | the minimum number of characters (code points), up to 1000 |
| `.precision` | digits after the point, for `f` and `e` (6 by default), up to 100 |
| `d` `x` `X` `o` `b` | an integer in decimal, hexadecimal, octal, or binary, without a prefix |
| `f` `e` | a `float` with a fixed point, or with an exponent |

`f"{3.14159:.2f}"` is `3.14`, `f"{255:08x}"` is `000000ff`, and
`f"{name:<10}|"` pads `name` to 10 characters. A part that does not fit the
type of the expression is a compile error. The spec is fixed text; it cannot
contain `{expr}`.

**Bytes** (`Bytes`)

`b"..."` holds bytes. It takes ASCII characters and the escapes of a string
except `\u{...}`, and `\xNN` goes up to `ff`: `b"\x89PNG\r\n"`. `b"""..."""` works
like `"""..."""`. A `Bytes` literal cannot be used as a pattern.

**Booleans and None**

`true` and `false` (lowercase). `None` is the empty side of `Option[T]`
([3.7](#37-optiont-and-resultt-e)).

Details: [spec 34](specs/34-fstrings.md), [spec 92](specs/92-format-specs.md),
[spec 93](specs/93-string-literals.md), [spec 94](specs/94-bytes-operations.md)

### 2.7 Operators and punctuation

```
+  -  *  /  %  &  |  ^  ~  <<  >>
== !=  <  <=  >  >=
=  +=  -=  *=  /=  %=  &=  |=  ^=  <<=  >>=
(  )  [  ]  {  }  ,  :  .  ->  ?
```

There is no `**`, `//`, `++`, `--`, or `!`.

---

## 3. Types

### 3.1 Type overview

| Type | Example | Semantics |
|---|---|---|
| `int` | `42` | 64-bit signed integer; value |
| `i8` … `i32`, `u8` … `u64` | `x: u8 = 255` | sized integers ([3.2](#32-int-float-bool)); value |
| `float` | `3.14` | double-precision float; value |
| `bool` | `true` | value |
| `string` | `"hi"` | immutable byte string; value |
| `Bytes` | `b"hi"` | immutable byte string; value |
| `List[T]` | `[1, 2, 3]` | immutable list; value |
| `Dict[K, V]` | `{"a": 1}` | insertion-ordered hash table; reference |
| `tuple[T1, ..., Tn]` | `("ann", 31)` | tuple of two or more elements; value |
| `Option[T]` | `Some(1)`, `None` | a value that may be absent; value |
| `Result[T, E]` | `Ok(1)`, `Err("bad")` | success or failure; value |
| `Callable[[P...], R]` | `add`, `lambda x: x + 1` | function value (including closures) |
| `Future[T]` | `spawn f()` | result of a running fiber |
| `Channel[T]` | `chan_new(8)` | channel between fibers; reference |
| `Mutex` | `mutex_new()` | lock; reference |
| `RWLock` | `rwlock_new()` | reader-writer lock; reference |
| `CondVar` | `cond_new()` | condition variable; reference |
| `ptr[T]` | `cstr("hi")` | opaque C pointer ([4.16](#416-calling-c-extern-c)); value |
| record | `Point(1, 2)` | a type declared with `class`; reference |
| enum | `Color.Red` | a type declared with `enum`; value |
| `void` | — | no value. Only as a return type, a `Callable` return type, and in `Future[void]` |

`void` cannot be the type of a variable, parameter, field, list element, or
the payload of `Option` and the like.

There are no implicit conversions. Arithmetic cannot mix `int` and `float`,
or two different integer types, either; convert explicitly, as in `float(n)`
or `int(b)`.

### 3.2 int, float, bool

- `int` `+`, `-`, and `*` wrap around in two's complement on overflow. To
  detect or clamp an overflow, see [5.11](#511-overflow-aware-arithmetic).
- `int` `/` truncates toward zero, and `%` takes the sign of the dividend
  (`-7 / 2 == -3`, `-7 % 2 == -1`; unlike Python). Division by zero is a
  run-time error ([9.2](#92-run-time-checks)).
- `float` `%` is C's `fmod`: the result has the sign of the dividend.
  `1.0 / 0.0` is `inf`.
- `bool` is only `true` / `false` and does not convert to or from integers
  implicitly (`int(true)` is 1).

**Sized integers.** `i8`, `i16`, `i32`, `u8`, `u16`, `u32`, and `u64` are
integers of a fixed width; `i64` and `isize` are other names for `int`, and
`usize` for `u64`. They work wherever `int` does as a value (fields, lists,
options, channels, `spawn`, value `match`, ...), but indices, `len`, `range`,
and builtins that take an `int` stay `int`.

- An integer literal takes the integer type the context expects
  ([3.14](#314-typing-from-the-expected-type)), including the other operand
  of an operator: in `x + 1` with `x: u8`, `1` is a `u8`. A literal that does
  not fit is a compile-time error.
- Arithmetic wraps at the type's width. Unsigned types divide, shift (`>>`
  is logical), and compare as unsigned. Unary `-` is an error on an unsigned
  type.
- Convert with the type's name: `u8(x)`, `int(x)`, `u64(x)`. Between integer
  types this truncates or extends and keeps the bits (`u8(-1) == 255`,
  `i8(200) == -56`).

```rw
def checksum(data: List[u8]) -> u8:
    s: u8 = 0
    for x in data:
        s += x          # wraps modulo 256
    return s
```

Details: [spec 80](specs/80-sized-integers.md)

### 3.3 string and Bytes

Both `string` and `Bytes` are immutable byte strings; lengths and indices
count bytes. UTF-8 validity is never checked, and case conversion and
whitespace handling only treat ASCII specially. Text is UTF-8 by convention:
the standard library module [`utf8`](stdlib.md#utf8-characters-in-text) counts,
splits, and checks its characters. There is no character type: a code point is
an `int`.

- `string`: concatenation with `+`, `==` / `!=`, byte-wise lexicographic
  `<` and friends, `s[i]` (a one-byte `string`), `s[a:b]`, `for c in s` (one
  byte at a time).
- `Bytes`: byte strings for I/O and binary data. An element is a `u8`: `b[i]`,
  `for x in b`, and `x in b` work with numbers. `+`, `==` / `!=`, `len`, and
  `b[a:b]` work as for strings; there is no `<`. The text of a `Bytes` is its
  literal, such as `b"ab\x00"`. Convert with `bytes_from_str` /
  `str_from_bytes` and `bytes_from_list` / `list_from_bytes`.

Details: [spec 07](specs/07-string-builtins.md), [spec 08](specs/08-bytes-type.md),
[spec 18](specs/18-string-search.md), [spec 28](specs/28-string-builtins.md),
[spec 94](specs/94-bytes-operations.md), [spec 111](specs/111-text-and-utf8.md)

### 3.4 List[T]

`List[T]` is a list of any non-void type `T`, and lists nest
(`List[List[string]]`). Lists are immutable.

- Creation: a literal `[e1, ..., en]`, or `list_new()`.
- Appending: `list_push(xs, v)` returns a **new** list with `v` at the end;
  `xs` is unchanged. Write `xs = list_push(xs, v)`.
- `xs[i]` (a negative `i` counts from the end; out of range is a run-time
  error), `xs[a:b]` (a new list), `for x in xs`, `len(xs)`.
- `xs[i] = v` is a compile error.

An empty literal `[]` and `list_new()` take their element type from the
expected type ([3.14](#314-typing-from-the-expected-type)). Without one, they
are `List[int]`.

```rw
def main() -> int:
    names: List[string] = []
    names = list_push(names, "ann")
    names = list_push(names, "bob")
    for n in names:
        print(n)
    print(names[-1])
    print(len(names[1:]))
    return 0
```

**Comprehensions**

`[e for x in xs]` is a new list with `e` for each `x`, and
`[e for x in xs if cond]` only for those where `cond` holds.

```rw
def main() -> int:
    ages = {"ann": 31, "bob": 17}
    print([n * n for n in range(1, 4)])                        # [1, 4, 9]
    print([name for name, age in dict_items(ages) if age > 18]) # ["ann"]
    return 0
```

- After `in` comes anything `for` accepts ([4.8](#48-for)), including `range(...)`.
- The variables exist only inside the brackets and hide variables with the same
  name outside.
- There is one `for` and at most one `if`. A nested list has a comprehension as its
  element: `[[x * y for x in xs] for y in ys]`.
- The list is built in place, so a comprehension is much faster than `list_push`
  in a loop.
- There are no dict comprehensions.

Details: [spec 09](specs/09-list-type.md), [spec 22](specs/22-generic-list.md),
[spec 29](specs/29-list-syntax.md), [spec 102](specs/102-list-comprehensions.md)

### 3.5 Dict[K, V]

The key `K` is an integer type, `bool`, `string`, an enum, or a tuple; the
values a tuple or an enum variant holds must be of these types too. The value
`V` is any non-void type. A dict is a heap object; assignment and argument passing share the reference.

- Creation: a literal `{k: v, ...}`, or `dict_new()`. `{}` and `dict_new()`
  need an expected type and are an error without one. A key repeated in a
  literal keeps the last value.
- `d[k]` (a missing key is a run-time error), `d[k] = v`, and compound
  assignment such as `d[k] += 1`.
- `dict_get` / `dict_has` / `dict_remove` / `dict_keys` / `dict_values`,
  `len(d)`.
- `for k in d` visits the keys in insertion order. It iterates over a
  snapshot of the keys taken at the start, so changing the dict inside the
  loop is safe. A re-assigned key keeps its position; a removed and re-added
  key moves to the end.
- Concurrent updates from several fibers are not synchronized; guard them
  with a `Mutex`.

```rw
def main() -> int:
    counts: Dict[string, int] = {}
    for w in str_split("a b a c a", " "):
        if dict_has(counts, w):
            counts[w] += 1
        else:
            counts[w] = 1
    for w in counts:
        print(w + " " + str(counts[w]))
    return 0
```

Details: [spec 31](specs/31-dict.md), [spec 36](specs/36-dict-literals.md),
[spec 90](specs/90-dict-keys.md)

### 3.6 Tuples

`tuple[T1, ..., Tn]` (also spelled `Tuple[...]`) is an immutable tuple of two
or more elements.

- Literal `(e1, ..., en)`. `return a, b` also returns a tuple. `(e)` is just
  parentheses. There are no one-element or empty tuples.
- Elements are read only with a constant index, `t[0]` or `t[-1]`. An
  out-of-range constant is a compile error.
- Unpacking `a, b = t` ([4.5](#45-assignment)).
- Tuples are compared and printed element by element
  ([3.13](#313-equality-ordering-print)).

```rw
def divmod_(a: int, b: int) -> tuple[int, int]:
    return a / b, a % b

def main() -> int:
    q, r = divmod_(17, 5)
    pair = ("ann", 31)
    print(f"{pair[0]} is {pair[1]}, q={q} r={r}")
    return 0
```

Details: [spec 37](specs/37-tuples.md)

### 3.7 Option[T] and Result[T, E]

`Option[T]` is `Some(x)` or `None`; `Result[T, E]` is `Ok(x)` or `Err(e)`. `T`
and `E` are any non-void types and may nest. The payload is taken out with
`match` ([4.10](#410-match)) or `if case` ([4.6](#46-if--elif--else)),
forwarded with `?` (below), or read with a function:

| Function | `Some(v)`, `Ok(v)` | `None`, `Err(e)` |
|---|---|---|
| `unwrap_or(x, default)` | `v` | `default`, which is evaluated in both cases |
| `unwrap(x)` | `v` | `panic("unwrap of None")` or `panic("unwrap of Err: <e>")` |
| `expect(x, msg)` | `v` | `panic(msg)` or `panic("<msg>: <e>")` |
| `map_err(r, f)` | `Ok(v)` | `Err(f(e))`; `r` is a `Result` |

`None`, `Some(...)`, `Ok(...)`, and `Err(...)` take the expected type when
there is one. Without one, `Some(x)` is `Option[type of x]`, `None` is
`Option[int]`, `Ok(x)` is `Result[type of x, int]`, and `Err(e)` is
`Result[int, type of e]`. However, the unannotated declarations `x = None`,
`x = Ok(1)`, and `x = Err(...)` cannot be inferred and are an error.

```rw
def parse(s: string) -> Result[int, string]:
    match str_to_int(s):
        case Some(n):
            return Ok(n)
        case None:
            return Err("not a number: " + s)

def main() -> int:
    match parse("x1"):
        case Ok(n):
            print(n)
        case Err(msg):
            print(msg)
    return 0
```

**Propagating with `?`.** `x?` takes the payload of `Some` / `Ok`. When `x`
is `None` or `Err(e)`, the enclosing function (the innermost `def` or
`lambda`) returns `None` / `Err(e)` instead, running pending `defer`s and
`with` cleanups as `return` does. On an `Option`, the function must return
an `Option`; on a `Result[T, E]`, it must return a `Result[_, E]` with the
same `E`. `?` binds like a call or a field access (`f(x)?.name`); write
`(await fut)?` to unwrap an awaited value. It cannot appear in a `defer`.
When the error types differ, convert first:
`map_err(parse(s), lambda msg: AppError.Parse(msg))?`.

```rw
def add(a: string, b: string) -> Result[int, string]:
    x = parse(a)?        # returns Err(...) if a is not a number
    y = parse(b)?
    return Ok(x + y)
```

Details: [spec 10](specs/10-option-type.md), [spec 11](specs/11-result-type.md),
[spec 30](specs/30-generic-option-result.md), [spec 79](specs/79-error-handling.md),
[spec 96](specs/96-if-case-unwrap.md)

### 3.8 Callable (function values)

`Callable[[P1, ..., Pn], R]` is the type of a function value. With no
parameters it is `Callable[[], R]`; with no return value, `R` is `void`. Types
compare structurally (same parameter and return types mean the same type).

These are function values:

- the name of a top-level function (written without a call), a function
  brought in with `from`, and `mod.f`
- a nested `def` and a `lambda` ([4.15](#415-closures-nested-def-and-lambda))
- a method with its record, `obj.m`, and a static method, `Class.f`
  ([4.14](#414-records-and-methods))

Function values can be stored in variables, parameters, return values, record
fields, and list elements, and called as `h(x)`, `r.handler(x)`, or
`pick()(x)`. Builtins cannot be used as values. Calls through a
function value do not take keyword arguments. Function values have no `==`.

Details: [spec 21](specs/21-function-values.md), [spec 71](specs/71-closures.md)

### 3.9 Future, Channel, Mutex

- `Future[T]`: the result of `spawn f(...)`. Take its value with `await`. A
  `Future` can be awaited only once.
- `Channel[T]`: a channel that sends values between fibers. A reference.
- `Mutex`: a lock. A reference.

See [chapter 6](#6-concurrency) for how to use them.

### 3.10 Records (class)

`class` declares a named record type with fields. A record is a heap object;
assignment and argument passing copy the reference. A write through one name
is visible through every other name for the same record.

```rw
class Point:
    x: int
    y: int

    def norm1(self) -> int:
        return self.x + self.y

    def shift(self, dx: int = 1) -> void:
        self.x += dx

def main() -> int:
    p = Point(1, 2)
    q = p
    q.x = 10
    print(p.x)            # 10: p and q are the same record
    p.shift(dx=5)
    print(p.norm1())      # 17
    r = Point(y=4, x=3)   # fields can be passed as keywords
    print(r.x)
    return 0
```

- Fields are written `name: Type`, one per line. Classes declared later in
  the same module can be used as types (recursion such as
  `next: Option[Node]` works).
- The constructor `Name(e1, ..., en)` takes one argument per field, in
  declaration order. Fields may also be passed by keyword.
- `name: Type = expr` gives a field a default, which the constructor uses when
  the argument is left out. It is a constant expression ([4.3](#43-constants)),
  so not a dict or a record. Fields with defaults come last.
- Read with `e.field`; write with `e.field = v` / `e.field += v`.
- For methods, see [4.14](#414-records-and-methods).
- There is no "null record". Use `Option[Point]` when one is needed.
- `==` compares the fields, not whether both are the same record
  ([3.13](#313-equality-ordering-print)).

Details: [spec 20](specs/20-records.md), [spec 33](specs/33-methods.md),
[spec 98](specs/98-record-extras.md)

### 3.11 Type aliases

`type Name = Type` gives a type another name at the top level of a module.

```rw
type Handler = Callable[[string], string]
type Score = Dict[string, int]
```

Forward references are not allowed; a later alias may refer to an earlier one.
Another module uses an alias as `m.Handler` or with `from m import Handler`
([7.1](#71-import-forms)). It does not need to import the types the alias is made
of. An alias is only a type: `Handler(...)` does not construct anything.

Details: [spec 100](specs/100-alias-imports.md)

### 3.12 Value and reference semantics

| Types that behave as values | Types that behave as references |
|---|---|
| integers, `float`, `bool`, `string`, `Bytes`, `List[T]`, `tuple[...]`, `Option[T]`, `Result[T, E]`, enums | records, `Dict[K, V]`, `Channel[T]`, `Mutex` |

Value types are immutable, so assignment and argument passing behave as
copies, and nothing the receiver does affects the original variable. Records
and dicts placed inside a value type are still references, though (changing a
`Point` element of a `List[Point]` is visible wherever that record is
reachable). Reference types share one object, and every change is visible to
all holders. The same distinction applies to closure captures
([4.15](#415-closures-nested-def-and-lambda)).

`spawn` treats its arguments, and a closure what it captures, in the same way:
values are copied, references are shared. When several fibers use one record or
dict and any of them writes to it, guard it with a `Mutex` or an `RWLock`, or
hand it over through a channel. The compiler does not check this. Unguarded
writes can get lost, and can damage a `Dict` so that operations on it never end.

Memory is reclaimed by the Boehm GC. There is no explicit freeing. Files,
sockets, and other descriptors are not closed by the GC: use `with` or `defer`
([4.12](#412-with--defer)).

Details: [spec 67](specs/67-garbage-collection.md),
[spec 113](specs/113-values-and-sharing.md)

### 3.13 Equality, ordering, print

| Operation | Types |
|---|---|
| `==`, `!=` | integers, `float`, `bool`, `string`, `Bytes`, `ptr[T]`, and compound types made of them (both sides the same type) |
| `<`, `<=`, `>`, `>=` | integers, `float`, `string` (both sides the same type; strings compare byte-wise lexicographically) |
| `print(x)`, `str(x)`, `f"{x}"`, `assert_eq(a, b)` | integers, `float`, `bool`, `string`, `Bytes`, and compound types made of them |

The compound types are `List`, `Dict`, tuples, `Option`, `Result`, enums, and
records. They are compared by structure: two lists are equal when they have the
same length and equal elements, two dicts when they have the same keys with
equal values in any order, and two records when all their fields are equal. A
type that contains a function value, a `Mutex`, a `Channel`, or a `Future` has
neither `==` nor text. The error names that part.

```rw
class Point:
    x: int
    y: int

print([Point(1, 2)] == [Point(1, 2)])       # true
print({"a": Some(1)})                       # {"a": Some(1)}
print(f"{Point(1, 2)} {("x", 0.5)}")        # Point(x=1, y=2) ("x", 0.5)
print(find(xs) == None)                     # None takes the type of find(xs)
```

A string inside a compound value is shown as a quoted literal. A record or dict
that contains itself is shown as `Node(...)` or `{...}` where it repeats, and
`==` on such values terminates. Values nested hundreds of levels deep, such as
a long linked list, can overflow the 64 KiB stack of a spawned fiber, like any
deep recursion.

`print` writes the value and a newline to stdout. A `float` is printed with
C's `%g` (6 significant digits), so `print(1.0 / 3.0)` shows `0.333333`.
`str(float)` returns the shortest text that reads back as the same value
(trying `%.15g`, `%.16g`, then `%.17g`), so use `print(str(x))` or an f-string
when every digit matters. Both show `2.0` as `2` and `1e100` as `1e+100`. A
`bool` prints as `true` / `false`.

### 3.14 Typing from the expected type

These expressions cannot determine their type by themselves, so they use the
type the context expects.

| Expression | With no expected type |
|---|---|
| `[]`, `list_new()` | `List[int]` |
| `{}`, `dict_new()` | error |
| `chan_new(n)` | error |
| `None`, `Some(x)`, `Ok(x)`, `Err(e)` | the defaults in [3.7](#37-optiont-and-resultt-e) |
| `lambda ...` | error |
| an integer literal | `int` |

The contexts that supply an expected type are: an annotated declaration, an
assignment to an existing variable, `return`, arguments of functions, methods,
and constructors, elements of list, tuple, and dict literals, the first
argument of `list_push`, and both branches of a conditional expression.
For an integer literal, the other operand of an arithmetic, bitwise, or
comparison operator and the target of a value `match` are also contexts.

### 3.15 Enums

`enum` declares a type with a fixed set of named values. A value is written
`Name.Variant`.

```rw
enum Light:
    Red
    Yellow
    Green

def next(l: Light) -> Light:
    match l:
        case Light.Red:
            return Light.Green
        case Light.Green:
            return Light.Yellow
        case Light.Yellow:
            return Light.Red
```

- Variants are written one per line. An enum needs at least one variant,
  and a variant name may appear only once.
- An enum is used as a type like a record: in annotations, fields,
  `List[Light]`, `Option[Light]`, tuples, and so on. It is imported the same
  way (`from m import Light`, `m.Light`, `m.Light.Red`).
- Enum values are compared with `==` / `!=` and matched with
  `case Light.Red:` ([4.10](#410-match)). A match that names every variant
  needs no `case _:`.
- `print` and `str()` show `Light.Red`. Enums have no ordering or arithmetic,
  and cannot be converted to or from `int`. They can be `Dict` keys.

**Variants with values.** A variant may carry values, given by their types.
An enum may contain itself.

```rw
enum Expr:
    Num(int)
    Add(Expr, Expr)
    Unknown

def eval(e: Expr) -> Option[int]:
    match e:
        case Expr.Num(n):
            return Some(n)
        case Expr.Add(a, b):
            return Some(eval(a)? + eval(b)?)
        case Expr.Unknown:
            return None
```

- `Expr.Num(1)` builds a value, with one positional argument per type. A
  variant without values is written without parentheses.
- The values are taken out with `match` ([4.10](#410-match)).
- `==` compares the variant and its values.

Details: [spec 77](specs/77-enums.md), [spec 87](specs/87-enum-payloads.md)

---

## 4. Declarations and statements

### 4.1 Functions

```rw
def greet(name: string, greeting: string = "hello", times: int = 1) -> string:
    out = ""
    for i in range(times):
        out += greeting + ", " + name + "\n"
    return out
```

- Parameter and return type annotations are required. With no return value,
  write `-> void`.
- A default is a constant expression ([4.3](#43-constants)) of the parameter's
  type. It uses the names of the module that defines the function. Parameters
  with defaults come last.
- A call may pass `name=value` keyword arguments after the positional ones.
  An unknown keyword, a value given twice, or a missing required argument is
  an error. Keyword arguments work for user functions, methods, constructors,
  and `spawn`, but not for builtins or function values.
- `*name: T` as the last parameter takes any number of further arguments. In the
  function it is a `List[T]`. A call gives the values, or one whole list with
  `*xs`: `total(1, 2)`, `total(*xs)`. Top-level functions and methods can have it.
  As a function value, the parameter is an ordinary `List[T]`.
- A function returning anything but `void` must `return` on every path. The
  compiler looks at both branches of `if`/`else` and every arm of a `match`.
  Two things count as a `return`, since nothing runs after them: a
  `while true:` without a `break` that leaves it, and a statement that calls
  `panic`, `os_exit`, or a function declared `-> Never`. After any other loop,
  a `return` is needed.
- `-> Never` declares a function that does not come back. It has no `return`,
  and its end must not be reachable. Only top-level functions, methods, and
  `extern` functions can have it. As a function value it returns `void`.
- Functions of the same module can be called regardless of definition order.
  There is no overloading.
- An unqualified call to a function that has the same name as a builtin calls
  the builtin. Avoid builtin names.

```rw
def fail(msg: string) -> Never:
    print("error: " + msg)
    os_exit(2)

def port(s: string) -> int:
    match str_to_int(s):
        case Some(n):
            return n
        case None:
            fail("not a number: " + s)
```

Details: [spec 41](specs/41-default-keyword-args.md), [spec 95](specs/95-panic-never.md),
[spec 116](specs/116-variadic-parameters.md)

### 4.2 Variables

```rw
def main() -> int:
    count: int = 0            # annotated declaration
    names = ["a", "b"]        # type inferred from the right side (List[string])
    count = count + len(names)
    print(count)
    return 0
```

- `x: T = e` declares a variable of type `T`.
- `x = e` with a name not yet declared declares a variable with the type of
  `e`. When the right side does not determine a type (`[]`, `{}`, `None`,
  `list_new()`, `dict_new()`, a bare `Ok(...)` / `Err(...)`, a `void`
  expression), it is an error; add an annotation.
- Later assignments must have the same type. No assignment widens the type.
- Declaring the same name twice in one scope is an error.
- Scope: the function body is one scope, and `if`/`elif`/`else`, `while`,
  `for x in ...`, `match` arms, and `with` bodies each create an inner scope.
  A variable declared inside is not visible after the block, and the same
  name can be declared again outside with another type.
- As an exception, the loop variable of `for i in range(...)` is declared in
  the enclosing scope and is still visible after the loop (holding its value
  at loop exit). The loop variable of `for x in xs` exists only inside the
  loop.
- A local variable may shadow a function or constant with the same name.

Details: [spec 32](specs/32-local-inference.md)

### 4.3 Constants

```rw
MAX_BODY: int = 1048576
GREETING: string = "hello"
RATIO: float = -0.5
LIMIT: int = 4 * MAX_BODY
PORTS: List[int] = [80, 8000 + 80]
```

- Written `NAME: T = expr` at the top level of a module, where `expr` is a
  constant expression.
- A constant expression is made of literals, other constants, enum variants
  (also with values), the operators of [chapter 5](#5-expressions-and-operators),
  lists, tuples, and `Some` / `None` / `Ok` / `Err`. It cannot contain calls,
  f-strings, dicts, records, or functions.
- The compiler computes it. Constants may be in any order, but one that depends
  on itself is an error, and so are integer overflow, division of an integer by
  zero, and a shift count that is out of range.
- Using a constant allocates nothing, also for a list. Assigning to it is an
  error, but an annotated declaration may create a local with the same name
  that shadows it.
- Other modules use it as `mod.NAME` or via `from mod import NAME`.
- The name must not clash with a function, class, alias, other constant, or
  builtin.

Details: [spec 35](specs/35-constants.md), [spec 97](specs/97-constant-expressions.md)

### 4.4 Type aliases and records

See [3.11](#311-type-aliases) and [3.10](#310-records-class).

### 4.5 Assignment

| Form | Meaning |
|---|---|
| `x = e` | assign to a variable (declares it if new) |
| `r.f = e` | assign to a record field; chains such as `a.b.c = e` work |
| `d[k] = e` | assign to a dict entry; index assignment to lists and strings is an error |
| `x OP= e` | `x = x OP e`, with `OP` one of `+ - * / % & \| ^ << >>` |
| `r.f OP= e`, `d[k] OP= e` | compound assignment to fields and dict entries |
| `a, b = e` | tuple unpacking |

- Compound assignment follows the same typing rules, so `s += "!"` works.
  `x += 1` on an undeclared variable is an error.
- The target of a field compound assignment must be a path of names and field
  accesses; for a dict entry, the key must also be a literal or a plain path
  (the target is evaluated twice).
- Unpacking takes as many names as the tuple has elements. A new name is
  declared with the element type; an existing name must have a matching type.
  `_` discards the value.
- Assignment is not an expression, and there is no chained assignment
  (`a = b = 0`).

Details: [spec 27](specs/27-compound-assignment.md), [spec 37](specs/37-tuples.md)

### 4.6 if / elif / else

```rw
def sign(n: int) -> string:
    if n > 0:
        return "positive"
    elif n == 0:
        return "zero"
    else:
        return "negative"

def main() -> int:
    print(sign(-3))
    return 0
```

The condition must be a `bool`. Integers and strings are never treated as
truth values implicitly.

`if case pattern = expr:` runs its block when the value of `expr` matches the
pattern. The patterns are those of `match` ([4.10](#410-match)), and the names
they bind exist only in that block. `elif case` works the same way.

```rw
def greeting(names: Dict[int, string], id: int) -> string:
    if case Some(name) = dict_get(names, id):
        return "hello, " + name
    return "hello"
```

A pattern that always matches, such as a plain name, is an error. A further
condition goes into a nested `if`.

Details: [spec 96](specs/96-if-case-unwrap.md)

### 4.7 while

```rw
def main() -> int:
    i = 0
    while i < 3:
        print(i)
        i += 1
    return 0
```

There is no `while ... else`.

`while case pattern = expr:` evaluates `expr` before each iteration and runs the
body while the pattern matches ([4.6](#46-if--elif--else)):

```rw
def print_all(ch: Channel[int]) -> void:
    while case Some(x) = chan_recv(ch):
        print(x)
```

### 4.8 for

**Range loops**

```rw
def main() -> int:
    for i in range(3):            # 0, 1, 2
        print(i)
    for j in range(10, 0, -3):    # 10, 7, 4, 1
        print(j)
    return 0
```

- `range(stop)`, `range(start, stop)`, `range(start, stop, step)`. The
  arguments are arbitrary `int` expressions, evaluated once when the loop
  starts.
- Iterates over the half-open interval `[start, stop)` in steps of `step`. A
  negative `step` counts down; `step == 0` runs zero times.
- The loop variable is an `int`. An existing `int` variable with the same name
  is reused (another type is an error). It stays visible after the loop
  ([4.2](#42-variables)).
- `range` is only valid inside a `for` header.

**Element loops**

```rw
def main() -> int:
    for name in ["ann", "bob"]:
        print(name)
    for ch in "hi":
        print(ch)
    return 0
```

| Iterable | Loop variable |
|---|---|
| `List[T]` | `T` |
| `string` | one-byte `string` |
| `Bytes` | `u8` |
| `Dict[K, V]` | `K` (insertion order) |
| `Channel[T]` | `T` (receives until the channel is closed and empty) |
| a record with a method `next(self) -> Option[T]` | `T` (calls `next` until it returns `None`) |

The iterable expression is evaluated once.

**Records**

A record with a method `next(self) -> Option[T]` can be looped over, without
building a list first. A record keeps its state, so after a `break` another loop
goes on where the first one stopped.

```rw
class Countdown:
    n: int

    def next(self) -> Option[int]:
        if self.n == 0:
            return None
        self.n -= 1
        return Some(self.n + 1)

def main() -> int:
    for x in Countdown(3):    # 3, 2, 1
        print(x)
    return 0
```

`for line in bufio.reader(fd):` reads lines this way.

**Unpacking**

When the elements are tuples, a loop can name their parts. `_` drops one.

```rw
def main() -> int:
    for i, name in enumerate(["ann", "bob"]):     # 0 ann, 1 bob
        print(f"{i} {name}")
    for a, b in zip([1, 2, 3], ["x", "y"]):       # 1 x, 2 y
        print(f"{a} {b}")
    for k, v in dict_items({"a": 1}):             # a 1
        print(f"{k} {v}")
    return 0
```

`enumerate`, `zip`, and `dict_items` are functions that return a new list of
tuples ([8.5](#85-lists)). The names are flat: `for i, (a, b) in ...` is a syntax
error.

Details: [spec 13](specs/13-for-range-loop.md), [spec 29](specs/29-list-syntax.md),
[spec 91](specs/91-for-unpacking.md), [spec 99](specs/99-iterators.md)

### 4.9 break / continue / pass

Leave the innermost loop, or go on to its next iteration. Using them outside a
loop is an error. In a range loop, `continue` still updates the loop variable.
They never reach a loop outside a closure body.

There are no labels. To leave several loops at once, put them in a function and
`return` from it.

`pass` does nothing. It fills a block that would be empty: a function, a branch, a
loop, a `case`, or a `class` without fields.

```rw
def report(r: Result[int, string]) -> void:
    match r:
        case Ok(_):
            pass
        case Err(e):
            print(e)

def main() -> int:
    report(Ok(1))
    report(Err("bad"))    # bad
    return 0
```

Details: [spec 101](specs/101-small-syntax.md)

### 4.10 match

`match` has two forms, chosen by the first `case`.

**Destructuring Option / Result**

```rw
def main() -> int:
    d: Dict[string, int] = {"a": 1}
    match dict_get(d, "a"):
        case Some(v):
            print(v)
        case None:
            print("missing")
    return 0
```

- Write both `case Some(name):` and `case None:`, or both `case Ok(name):` and
  `case Err(name):` (in either order). A missing arm, a duplicate, or mixing
  Option and Result arms is an error.
- The bound name is visible only inside its arm and has the payload's type.
- If any arm is another pattern, such as `case Some(0):` or `case _:`, the
  whole match follows the rules below instead.

**Value match**

```rw
def describe(code: int) -> string:
    match code:
        case 200 | 204:
            return "ok"
        case 404:
            return "not found"
        case other:
            return "status " + str(other)

def main() -> int:
    print(describe(500))
    return 0
```

- The target is an integer, `string`, `bool`, an enum, a tuple, an `Option`, or
  a `Result`.
- A pattern is a literal (negative integers included), an enum variant
  (`Light.Red`), several of these joined by `|`, `_` (matches anything), or
  a name (matches anything and binds the value).
- Arms are tried top to bottom, and only the first matching arm runs. If none
  matches, nothing runs, and the compiler warns (`non-exhaustive-match`,
  [spec 75](specs/75-match-exhaustiveness.md)) when that can happen.
- A pattern of the wrong type, a duplicate literal, or an arm after a
  catch-all arm is an error.
- The whole `match` counts as returning only if its arms cover every value
  (a catch-all arm, `true` and `false` for a `bool`, every variant of an
  enum, or every combination for a tuple) and every arm returns.

**Tuple patterns**

```rw
def quadrant(pt: tuple[int, int]) -> string:
    match pt:
        case (0, 0):
            return "origin"
        case (0, _) | (_, 0):
            return "axis"
        case (x, y):
            return "first" if x > 0 and y > 0 else "other"
```

- The target may also be a tuple. Each element of a tuple pattern is a
  literal, an enum variant, `_`, a name (binds the element), or a nested tuple pattern, and
  the pattern must have as many elements as the tuple.
- Tuple patterns may be joined by `|`, but then they cannot bind names.
- A tuple pattern made only of `_` and names is a catch-all.

**Nested patterns**

```rw
def describe(r: Result[int, Option[string]]) -> string:
    match r:
        case Ok(0):
            return "zero"
        case Ok(n):
            return str(n)
        case Err(Some(msg)):
            return msg
        case Err(None):
            return "unknown error"
```

- `Some(p)`, `Ok(p)`, `Err(p)`, and `Enum.Variant(p1, ..., pn)` take patterns:
  literals, `_`, names, tuple patterns, or further nested ones.
- They may be joined by `|`, but then they cannot bind names.

Details: [spec 10](specs/10-option-type.md), [spec 11](specs/11-result-type.md),
[spec 38](specs/38-value-match.md), [spec 74](specs/74-tuple-patterns.md),
[spec 75](specs/75-match-exhaustiveness.md), [spec 77](specs/77-enums.md),
[spec 87](specs/87-enum-payloads.md)

**`match` as a value**

```rw
def parse(s: string) -> Result[int, string]:
    n = match str_to_int(s):
        case Some(v): v
        case None: return Err("not a number: " + s)
    return match n:
        case 0: Err("zero")
        case _:
            half = n / 2
            Ok(half)
```

- After `=` or `return`, and nowhere else, a `match` gives a value.
- The value of a `case` is on the same line, or is the last line of its block. All
  cases must have the same type.
- A `case` may also leave with `return`, `break`, `continue`, or a call that does
  not come back, such as `panic(...)`.
- The cases must cover every value. Here a missing one is an error, not a warning.

Details: [spec 110](specs/110-match-values.md)

### 4.11 assert

```rw
def main() -> int:
    n = 3
    assert n > 0
    assert n < 10, "n is too large"
    return 0
```

The condition is a `bool`; the optional message is a `string`. On failure it
writes `rw: assertion failed: <message>` to stderr and exits with status 1
(the message defaults to `assertion failed`).

### 4.12 with / defer

```rw
class Res:
    name: string

    def close(self) -> void:
        print("close " + self.name)

def work() -> int:
    defer print("deferred 1")
    defer print("deferred 2")
    with Res("r1") as r:
        print("using " + r.name)
        return 7

def main() -> int:
    print(work())   # using r1 / close r1 / deferred 2 / deferred 1 / 7
    return 0
```

- `defer call` runs the call when the function exits (by any `return`, or by
  falling off the end). The last one registered runs first, and only `defer`s
  that execution has reached run.
- `defer` may only appear at the top level of a function body (not inside an
  `if` or a loop), and must be followed by a call expression.
- The arguments of a deferred call are evaluated when the function exits, not
  when the `defer` is reached (unlike Go).
- In `with expr [as name]:`, the expression is a `Mutex` (locked on entry,
  unlocked on exit) or a record with a `close(self)` method taking no other
  arguments (`close` is called on exit). The `as` name must be new.
- Leaving the body through `return`, `break`, or `continue` runs the pending
  cleanups first. A `return` value is evaluated before the cleanups.

Details: [spec 47](specs/47-with-defer.md)

### 4.13 return

`return expr` returns a value, and a bare `return` returns from a `void`
function. `return a, b` returns a tuple. Returning a value from a `void`
function, or a bare `return` in a non-void function, is an error.

### 4.14 Records and methods

A `class` body may contain methods between or after its fields.

- A method is written `def name(self, params...) -> R:`. Its first parameter is
  `self` without a type annotation, which has the class's type.
- Without `self` it is a static method, called through the class:
  `Point.origin()`, `geo.Point.origin()`. It suits constructors with a name.
- Call it as `obj.m(args)`, where `obj` is any expression of the class type: a
  local, a field chain, an element, a call result. Methods of imported classes
  can be called too.
- A method may call other methods with `self.other()` and read and write
  `self.f`. Defaults and keyword arguments work.
- `obj.m` without a call is a function value that calls `m` on that record. `obj`
  is evaluated once, and later changes to the record are visible. `Point.origin`
  is a function value too.
- A class cannot have a field and a method with the same name. There is no
  inheritance and no `__init__`.
- A field holding a function value can also be called as `r.handler(x)`.

```rw
class Point:
    x: int
    y: int = 0

    def origin() -> Point:
        return Point(0)

    def shift(self, dx: int) -> void:
        self.x += dx

def main() -> int:
    p = Point.origin()
    move: Callable[[int], void] = p.shift
    move(3)
    print(p.x)            # 3
    return 0
```

Details: [spec 33](specs/33-methods.md), [spec 98](specs/98-record-extras.md)

### 4.15 Closures (nested def and lambda)

```rw
def make_adder(n: int) -> Callable[[int], int]:
    def add(x: int) -> int:
        return x + n          # captures n
    return add

def apply(f: Callable[[int], int], v: int) -> int:
    return f(v)

def main() -> int:
    inc = make_adder(1)
    print(inc(41))                         # 42
    print(apply(lambda x: x * 2, 21))      # 42
    double: Callable[[int], int] = lambda x: x * 2
    print(double(4))
    return 0
```

- A `def` statement inside a function body defines a closure and binds it to
  a local of type `Callable[[P...], R]`. Parameter and return annotations are
  required, and defaults are not allowed. It can call itself by its own name.
- `lambda a, b: expr` is a function whose body is one expression. Its
  parameter and return types come from the `Callable` type the context expects
  (an argument, a variable annotated with a `Callable` type, a return value, a
  record field); without such a context it is an error (`f = lambda x: x`
  does not compile). For a `Callable` returning `void`, the body's value is
  discarded.
- **Captures are by value.** A closure copies each local of the enclosing
  function (parameters included) that is declared before the closure and read
  in its body, at the moment the closure is created (when the `def` statement
  runs, or when the `lambda` expression is evaluated). Changing the outer
  variable later does not change the closure's copy.
- Assigning to a captured variable inside the closure is a compile error.
  Keep state that must be shared and changed in a reference type: a record, a
  dict, or a channel.
- A closure inside a closure can capture from both levels.
- A closure can be started with `spawn` ([6.1](#61-spawn-and-await)).

Details: [spec 71](specs/71-closures.md)

### 4.16 Calling C (extern "c")

```rw
extern "c" def strlen(s: ptr[u8]) -> usize
extern "c" def getenv(name: ptr[u8]) -> ptr[u8]
extern "c" def c_write(fd: i32, buf: ptr[u8], n: usize) -> isize as "write"

def main() -> int:
    print(strlen(cstr("hello")))                     # 5
    home = getenv(cstr("HOME"))
    if not ptr_is_null(home):
        print(str_from_cstr(home))
    msg = bytes_from_str("to stderr\n")
    c_write(2, bytes_ptr(msg), usize(len(msg)))
    return 0
```

- `extern "c" def name(params) -> R` at module level declares a C function.
  With a `:` and a body, it defines an rw function that C can call by this
  name, while rw is calling C. `as "symbol"` gives the C symbol when the rw name differs
  (needed when the C name is an rw builtin such as `write`).
- Parameters and the result may be integers ([3.2](#32-int-float-bool)),
  `float` (`double`), `bool`, and `ptr[T]`. Strings and bytes go through
  `cstr(s)` (a NUL-terminated copy) and `bytes_ptr(b)`.
- For `ptr[T]` there are `ptr_null()`, `ptr_is_null(p)`, `==`,
  `str_from_cstr(p)` (copy a C string; `""` for NULL),
  `bytes_from_ptr(p, n)` (copy n bytes), and the functions below.
- libc is always linked. Name other libraries with `-l` / `-L`:
  `rwc run app.rw -l z`.
- A C call blocks its worker thread and runs on the fiber's 64 KiB stack.
  Variadic functions (`printf`) cannot be declared.

C memory is read and written through pointers to integers, `float`, `bool`, and
`ptr[T]`:

| Function | Description |
|---|---|
| `ptr_new(v: T) -> ptr[T]` | new memory that holds `v`, freed by the GC |
| `ptr_load(p: ptr[T]) -> T` | the value at `p` |
| `ptr_store(p: ptr[T], v: T) -> void` | write `v` to `p` |
| `ptr_load_volatile(p)`, `ptr_store_volatile(p, v)` | the same, but never left out, repeated, or moved past each other by the optimizer: for registers of devices |
| `ptr_add(p: ptr[T], n: int) -> ptr[T]` | `n` elements (not bytes) after `p`, or before it if `n` is negative |
| `ptr_cast(p: ptr[T]) -> ptr[U]` | the same address as another type, which the context has to give |
| `ptr_addr(p: ptr[T]) -> usize` | the address as a number |
| `ptr_from_addr(a: usize) -> ptr[T]` | the pointer with this address; `ptr[void]` if the context gives no type |

```rw
extern "c" def frexp(x: float, exponent: ptr[i32]) -> float

def main() -> int:
    exponent: ptr[i32] = ptr_new(0)
    mantissa = frexp(48.0, exponent)
    print(f"{mantissa} * 2^{ptr_load(exponent)}")    # 0.75 * 2^6
    return 0
```

Nothing is checked: a pointer that is NULL, freed, past the end, or not aligned
for its type crashes the program or damages its memory, as in C.

Instructions of the processor are functions with `extern "asm"`. Their body is
one or more strings with instructions, in which `{name}` is the register of a
parameter and `{result}` that of the result:

```rw
extern "asm" def read_counter() -> u64:
    "mrs {result}, cntvct_el0"            # aarch64

def main() -> int:
    start = read_counter()
    print(read_counter() >= start)
    return 0
```

| In the string | Meaning |
|---|---|
| `{name}`, `{result}` | a register that the compiler chooses |
| `{name:x0}` | this register |
| `{:x9}` | the register `x9`, which the instructions change |
| `{{`, `}}` | a brace |

Name every register that changes. The instructions may change memory and the
flags, but not the stack pointer. Parameters and the result are integers,
`bool`, or `ptr[T]`. For x86_64 the syntax is that of AT&T, as in files for
clang. A program with such functions compiles for that processor only.

With `rwc build --freestanding`, a program runs without an operating system, as
a kernel does. Its entry points are the functions that `extern "c"` defines.
Integers, string literals, control flow, generics, and pointers work. Records,
enums with data, and closures need a function `rw_alloc` in the program. Lists,
dicts, f-strings, I/O, and fibers are errors. The
[examples](https://github.com/rwlang-org/rw/tree/main/examples/kernel) start in
QEMU: one has threads that the timer switches.

Details: [spec 81](specs/81-extern-c.md), [spec 129](specs/129-pointer-memory.md),
[spec 130](specs/130-export-c.md), [spec 131](specs/131-freestanding.md),
[spec 132](specs/132-assembly.md)

### 4.17 Generic functions

```rw
def map[T, U](xs: List[T], f: Callable[[T], U]) -> List[U]:
    return [f(x) for x in xs]

def first[T](xs: List[T]) -> Option[T]:
    for x in xs:
        return Some(x)
    return None

def main() -> int:
    print(map([1, 2], lambda x: x * 10))     # [10, 20]
    print(map([1, 2], lambda x: str(x)))     # ["1", "2"]
    print(first(["a", "b"]))                 # Some("a")
    return 0
```

- `[T, U]` after the name of a top-level function declares type parameters.
  They can be used as types in the parameters, the return type, and the body.
- A call does not name the types. They come from the arguments, and then from
  the type expected for the result: `x: Option[int] = first([])`. If neither
  says what a type parameter is, it is an error.
- A type parameter stands for any type, so the function can only store a value
  of type `T`, pass it on, and return it. For anything else, such as `==` or
  `print`, name a trait ([4.18](#418-traits)) or take a function as a parameter.
- As a value, a generic function needs a Callable type from its context:
  `f: Callable[[int], List[int]] = one`.
- Methods and nested functions cannot have type parameters of their own.
- The function is compiled once for each set of types it is used with, so a call
  costs the same as a call to an ordinary function.

Details: [spec 108](specs/108-generic-functions.md)

### 4.18 Traits

```rw
trait Shape:
    def area(self) -> float

    def describe(self) -> string:            # a default
        return f"area {self.area()}"

class Square:
    side: float

impl Shape for Square:
    def area(self) -> float:
        return self.side * self.side

def total[T: Shape](shapes: List[T]) -> float:
    sum = 0.0
    for s in shapes:
        sum += s.area()
    return sum

def main() -> int:
    print(Square(2.0).describe())            # area 4
    print(total([Square(1.0), Square(2.0)])) # 5
    return 0
```

- A `trait` is a list of methods. Each takes `self`. A method without a body must
  be given by every `impl`; one with a body is a default. `Self` is the type that
  implements the trait.
- `impl Trait for Type:` gives a type the methods, with the same signatures. The
  type may be a record, an enum, or any other type, such as `int` or `List[int]`.
  It must be in the module of the trait or of the type.
- `[T: Shape]` accepts only types that implement `Shape`; `[T: Shape + Show]` needs
  both. In the function, `x.area()` calls the method of the type that `T` is.
- These traits are built in. A type has them if everything it is made of has them;
  they cannot be implemented:

| Trait | Allows | Types |
|---|---|---|
| `Eq` | `==`, `!=`, `in`, `assert_eq` | those that can be compared ([3.13](#313-equality-ordering-print)) |
| `Ord` | `<`, `<=`, `>`, `>=`, and `Eq` | numbers, `string` |
| `Show` | `print`, `str`, f-strings | those that can be printed |
| `Hashable` | keys of a Dict, and `Eq` | integers, `bool`, `string`, enums and tuples of these |

- A trait is not a type: `List[Shape]` with circles and squares in it is not
  possible. Use an enum for that.

Details: [spec 109](specs/109-traits.md)

### 4.19 Generic records and enums

```rw
class Stack[T]:
    items: List[T]

    def push(self, x: T) -> void:
        self.items = list_push(self.items, x)

enum Tree[T]:
    Leaf
    Node(Tree[T], T, Tree[T])

def size[T](t: Tree[T]) -> int:
    return match t:
        case Tree.Leaf: 0
        case Tree.Node(left, _, right): size(left) + 1 + size(right)

def main() -> int:
    s: Stack[int] = Stack([])
    s.push(3)
    print(s)                                            # Stack(items=[3])
    print(size(Tree.Node(Tree.Leaf, "a", Tree.Leaf)))   # 1
    return 0
```

- `[T]` after the name of a class or an enum declares type parameters, with the
  same rules and traits as for functions: `class Index[K: Hashable, V]:`. The
  methods can use them.
- As a type, the name needs its type arguments: `Stack[int]`, `Tree[string]`.
  `Stack[int]` and `Stack[string]` are different types.
- Where a value is made, and before a static method, the arguments are not
  written. They are found as for a call to a generic function. `Stack([])` and
  `Tree.Leaf` do not say what `T` is, so they need a place that does: an
  argument, a declared variable, a field, or the other side of `==`.
- Patterns do not name the arguments: `case Tree.Node(left, x, right):`.
- `impl` takes one type at a time: `impl Shape for Stack[int]:`.

Details: [spec 115](specs/115-generic-types.md)

---

## 5. Expressions and operators

### 5.1 Precedence

Lower rows bind tighter.

| Level | Operators | Associativity |
|---|---|---|
| 1 | `lambda ...: ...` | — |
| 2 | `a if cond else b` | right |
| 3 | `or` | left |
| 4 | `and` | left |
| 5 | `not` | prefix |
| 6 | `==` `!=` `<` `<=` `>` `>=` `in` `not in` | none (one per expression) |
| 7 | `\|` | left |
| 8 | `^` | left |
| 9 | `&` | left |
| 10 | `<<` `>>` | left |
| 11 | `+` `-` | left |
| 12 | `*` `/` `%` | left |
| 13 | unary `-` `~`, `await`, `spawn` | prefix |
| 14 | call `f(...)`, index `x[i]`, slice `x[a:b]`, field `x.f`, `x?` | left |

Bitwise operators bind tighter than comparisons (as in Python, unlike C):
`x & 1 == 1` is `(x & 1) == 1`. Chained comparisons such as `a < b < c` are a
syntax error; write `a < b and b < c`. There is no `**`: write `x * x`, or
`pow(x, y)` for floats.

### 5.2 Arithmetic operators

| Operator | Operands | Result |
|---|---|---|
| `+` `-` `*` `/` `%` | two integers of the same type, or two `float`s | the operand type |
| `+` | two `string`s, or two `Bytes` | the concatenated value |
| unary `-` | a signed integer or `float` | the same type |

For the details of integer arithmetic, see [3.2](#32-int-float-bool).

Details: [spec 42](specs/42-checked-division.md)

### 5.3 Comparison operators

The result is a `bool`. The allowed types are in the table in
[3.13](#313-equality-ordering-print); both sides must have the same type.

`x in c` tests membership, and `x not in c` is its negation:

| `c` | True when |
|---|---|
| `List[T]` | an element is equal to `x`. `T` must have `==`. The list is searched from the front |
| `Dict[K, V]` | `x` is a key |
| `string` | `x` is a substring; `""` is in every string |
| `Bytes` | the byte `x`, a `u8`, occurs in it |

```rw
if ext not in ["png", "jpg"] and "/" in path:
    return None
```

Details: [spec 89](specs/89-in-operator.md)

### 5.4 Bitwise operators

`&`, `|`, `^`, `<<`, `>>`, and unary `~` work on integers; both sides have
the same type. `>>` is an arithmetic shift (it keeps the sign) on signed types
and a logical shift on unsigned ones. The result of a shift by a count outside
0 to bits−1 (0–63 for `int`) is unspecified.

### 5.5 Logical operators

`and`, `or`, and `not` take only `bool`s and return a `bool`. `and` and `or`
short-circuit.

### 5.6 Conditional expression

`then if cond else els` evaluates `then` if `cond` (a `bool`) is true and
`els` otherwise. Only the chosen branch is evaluated. Both branches must have
the same type, which is the type of the whole expression. It is
right-associative: `a if p else b if q else c` is `a if p else (b if q else c)`.
For more than two cases, `match` can give a value ([4.10](#410-match)).

Details: [spec 14](specs/14-ternary-expr.md)

### 5.7 Indexing and slicing

| Expression | Operand | Result |
|---|---|---|
| `xs[i]` | `List[T]` | `T`. A negative `i` counts from the end. Out of range is a run-time error |
| `s[i]` | `string` | a one-byte `string`. A negative `i` counts from the end. Out of range is a run-time error |
| `b[i]` | `Bytes` | a `u8`. A negative `i` counts from the end. Out of range is a run-time error |
| `d[k]` | `Dict[K, V]` | `V`. A missing key is a run-time error |
| `t[n]` | tuple | element n. `n` is an integer literal (negative allowed) |
| `xs[a:b]` | `List[T]` | a new `List[T]` |
| `s[a:b]` | `string` | a `string` (no copy) |
| `b[a:b]` | `Bytes` | a `Bytes` (no copy) |

Either slice bound may be omitted; negative bounds count from the end, and
out-of-range bounds are clamped to `[0, len]` (as in Python). There is no step
(`[::2]`).

### 5.8 Calls

| Form | Meaning |
|---|---|
| `f(args)` | a function of the same module, a function brought in with `from`, a builtin, a record constructor, or a local holding a function value |
| `mod.f(args)` | a function of an imported module, or `mod.Class(...)` |
| `x.m(args)` | a method call, or a call of a function-valued field |
| `expr(args)` | a call of an expression that returns a function value (`pick()(x)`) |

A local holding a function value takes precedence over a function or builtin
with the same name. A local variable takes precedence over a module qualifier
with the same name.

### 5.9 f-strings

See [2.6](#26-literals).

### 5.10 Conversions

| Call | Accepts | Result |
|---|---|---|
| `int(x)`, `u8(x)`, … `u64(x)` | integers, `float`, `bool` | another integer is truncated or extended, keeping the bits; a `float` truncates toward zero; a `bool` gives 0 / 1. The result for NaN or an out-of-range `float` is unspecified |
| `float(x)` | integers, `float` | `float` |
| `str(x)` | integers, `float`, `bool`, `string`, compound types | decimal, the shortest round-trip text, `"true"` / `"false"`, the string itself, the text in [3.13](#313-equality-ordering-print) |

Converting from a string can fail, so use the functions that return an
`Option`: `str_to_int(s)` and `str_to_float(s)`.

Details: [spec 26](specs/26-conversions.md), [spec 80](specs/80-sized-integers.md)

### 5.11 Overflow-aware arithmetic

`+`, `-`, and `*` always wrap, in every build. Two families of builtins treat
overflow differently. Both arguments have the same integer type `T`, and
literals are typed as for an operator.

| Call | Result |
|---|---|
| `checked_add(a, b)`, `checked_sub(a, b)`, `checked_mul(a, b)` | `Option[T]`: `Some` of the exact result, or `None` if it does not fit in `T` |
| `saturating_add(a, b)`, `saturating_sub(a, b)`, `saturating_mul(a, b)` | `T`: the exact result, or the minimum or maximum of `T`, whichever is nearer |

```rw
def total(prices: List[int]) -> Option[int]:
    sum = 0
    for p in prices:
        sum = checked_add(sum, p)?
    return Some(sum)

level: u8 = saturating_add(250, 10)     # 255
```

Details: [spec 83](specs/83-overflow-arithmetic.md)

---

## 6. Concurrency

The unit of concurrency in rw is the fiber (a lightweight thread with its own
stack). Fibers are scheduled M:N onto `RW_WORKERS` worker threads and run in
parallel. `main` is not a fiber; it runs on the main thread. For the
scheduler, the netpoller, and how I/O is handled, see the
[runtime documentation](runtime.md), [spec 05](specs/05-fibers.md), and
[spec 06](specs/06-scheduler-mn.md).

### 6.1 spawn and await

```rw
def work(n: int) -> int:
    return n * n

def say(msg: string) -> void:
    print(msg)

def main() -> int:
    f: Future[int] = spawn work(7)
    print(await f)          # 49
    g = spawn say("hi")
    await g                 # Future[void]
    spawn say("detached")   # as a statement, the fiber is detached
    sleep(10)
    return 0
```

- `spawn f(args)` evaluates the arguments immediately, runs `f` in a new fiber,
  and returns a `Future[R]`. `f` is a user-defined function (`mod.f` is
  fine), a method (`spawn obj.m(args)`), or a function value, including a
  closure. Builtins and constructors cannot be spawned.
- Parameter and return types are unrestricted: `spawn parse(s)` with
  `parse(s: string) -> Result[int, string]` is a
  `Future[Result[int, string]]`.
- Keyword arguments and defaults work for functions and methods.
- Functions are not marked as asynchronous. Any function may wait, and `await`
  may be used anywhere, also in `main` ([spec 112](specs/112-colorless-functions.md)).
- `await e` waits for a `Future[T]` to complete and returns the `T`. In a fiber
  only that fiber waits (the worker runs other fibers); on the main thread it
  blocks. A `Future` can be awaited only once.
- **Detaching**: a fiber whose `spawn` is written as an expression statement,
  discarding the `Future`, is detached and reclaimed as soon as it finishes.
  A fiber whose `Future` is kept in a variable but never awaited is never
  freed.
- When `main` returns, the process exits without waiting for running fibers.

Details: [spec 19](specs/19-fiber-lifecycle.md), [spec 86](specs/86-spawn-any-call.md)

### 6.2 await_all and await_any

```rw
def slow(ms: int) -> int:
    sleep(ms)
    return ms

def main() -> int:
    futs: List[Future[int]] = [spawn slow(30), spawn slow(1)]
    i, v = await_any(futs)
    print(f"{i} finished first with {v}")
    print(await futs[0])
    more: List[Future[int]] = [spawn slow(2), spawn slow(3)]
    print(len(await_all(more)))
    return 0
```

- `await_all(fs: List[Future[T]]) -> List[T]`: waits for all of them and
  returns the results in list order.
- `await_any(fs: List[Future[T]]) -> tuple[int, T]`: returns the index and
  value of the first `Future` to finish. The others keep running and can be
  awaited later. An empty list is a run-time error.
- Neither works with `Future[void]`.

Details: [spec 45](specs/45-await-all-any.md)

### 6.3 Channels

```rw
def producer(ch: Channel[int]) -> void:
    for i in range(3):
        chan_send(ch, i)
    chan_close(ch)

def main() -> int:
    ch: Channel[int] = chan_new(1)
    spawn producer(ch)
    for v in ch:
        print(v)
    return 0
```

- `chan_new(capacity)` takes its element type from the expected type.
  Capacity 0 is a rendezvous (a send waits until a receiver takes the value);
  N buffers up to N values.
- `chan_send(ch, v)` blocks while the channel is full. Sending on a closed
  channel is a run-time error.
- `chan_recv(ch) -> Option[T]` blocks until a value arrives. After the
  channel is closed, buffered values are still delivered, then it returns
  `None`.
- `for v in ch:` receives until the channel is closed and empty. `len(ch)` is
  the number of buffered values.
- A blocked fiber parks, and its worker runs others. The main thread can send
  and receive too. For a limit on the wait, use `select` with `timeout`.

`select` waits for several channel operations at once, does the first one that can
go ahead, and runs its arm:

```rw
def worker(jobs: Channel[int], quit: Channel[int]) -> int:
    done = 0
    while true:
        select:
            case chan_recv(jobs) as job:
                match job:
                    case Some(n):
                        done += n
                    case None:
                        return done
            case chan_recv(quit):
                return done
    return done
```

- `case chan_recv(ch) as name:` receives. `name` is an `Option[T]` exactly as
  `chan_recv(ch)` would return (`None` once the channel is closed and drained).
  `as name` may be left out.
- `case chan_send(ch, v):` sends `v`. If another arm runs, nothing was sent. Like
  `chan_send`, it is a run-time error on a closed channel.
- `case timeout(ms):` runs when no other arm could for `ms` milliseconds. With
  `ms <= 0` the select does not wait. There is at most one.
- An optional last `case _:` runs when no channel is ready; with it the
  select never waits. It excludes `timeout`.
- When several cases are ready, one is chosen at random, whether it sends or
  receives. The channels may have different element types.
- The channels, values, and the timeout of all arms are evaluated first, in order.
- A closed channel is always ready, so a loop that keeps selecting on it
  sees `None` again each time.
- `select` is not a keyword; only a line that is exactly `select:` starts the
  statement.

```rw
def send_within(ch: Channel[int], v: int, ms: int) -> bool:
    select:
        case chan_send(ch, v):
            return true
        case timeout(ms):
            return false

def main() -> int:
    ch: Channel[int] = chan_new(1)
    print(send_within(ch, 1, 10))    # true
    print(send_within(ch, 2, 10))    # false: the buffer is full
    return 0
```

Details: [spec 44](specs/44-channels.md), [spec 78](specs/78-select.md),
[spec 103](specs/103-select-send-timeout.md)

### 6.4 Mutex, RWLock, and CondVar

```rw
class Counter:
    n: int

def bump(c: Counter, m: Mutex) -> void:
    for i in range(1000):
        with m:
            c.n += 1

def main() -> int:
    c = Counter(0)
    m = mutex_new()
    fs: List[Future[void]] = [spawn bump(c, m), spawn bump(c, m)]
    for f in fs:
        await f
    print(c.n)    # 2000
    return 0
```

- `mutex_new()`, `mutex_lock(m)`, `mutex_unlock(m)`,
  `mutex_try_lock(m) -> bool`. `with m:` pairs the lock and unlock.
- A waiting fiber parks, and the lock is handed over in FIFO order. Unlocking
  a `Mutex` that is not locked is a run-time error. Locks are not recursive.

```rw
class State:
    ready: bool
    mu: Mutex
    changed: CondVar

def wait_until_ready(st: State) -> void:
    mutex_lock(st.mu)
    while not st.ready:
        cond_wait(st.changed, st.mu)    # releases st.mu while waiting
    mutex_unlock(st.mu)
```

- `RWLock`: `rwlock_new()`, `rwlock_lock_read(l)` / `rwlock_unlock_read(l)`,
  `rwlock_lock_write(l)` / `rwlock_unlock_write(l)`. Any number of readers,
  or one writer, hold it at a time. Waiters are served in FIFO order, so a
  waiting writer blocks later readers and is not starved.
- `CondVar`: `cond_new()`, `cond_wait(c, m)`, `cond_signal(c)`,
  `cond_broadcast(c)`. `cond_wait` unlocks the `Mutex` `m`, waits for a
  signal, and locks `m` again before returning. Check the condition in a
  `while` loop. `cond_signal` wakes the longest-waiting fiber, and
  `cond_broadcast` wakes all of them; with no waiter they do nothing.
- Unlocking an `RWLock` in a mode it is not held in, and `cond_wait` with an
  unlocked `m`, are run-time errors. `with` does not take an `RWLock`.

Details: [spec 46](specs/46-mutex.md), [spec 76](specs/76-rwlock-condvar.md)

### 6.5 sleep and clocks

- `sleep(ms)` waits for at least `ms` milliseconds. A fiber parks; the main
  thread calls `nanosleep`.
- `time_ms()` is the Unix time in milliseconds; `mono_ns()` is a monotonic
  clock in nanoseconds for measuring elapsed time.

Details: [spec 39](specs/39-sleep-and-clocks.md)

### 6.6 Preemption

The compiler inserts a safe point at the start of every function and at the
head of every loop iteration. A fiber that has run longer than the time slice
(`RW_PREEMPT_MS`, default 10 ms) gives up its worker at the next safe point.
Long work inside the C runtime, and long straight-line code with no loop or
call, are not interrupted. The main thread is never preempted.

Details: [spec 23](specs/23-preemption.md)

### 6.7 I/O and fibers

I/O such as `read`, `write`, `accept`, and `dial` makes only the calling fiber
wait; the worker does not stop. Sockets and nonblocking pipes use the
netpoller (kqueue / epoll); regular files and other blocking fds use a thread
pool (`RW_AIO_THREADS`). The value of `last_error()` is kept per fiber.

Details: [spec 12](specs/12-netpoller-tcp.md), [spec 16](specs/16-async-file-io.md),
[spec 25](specs/25-blocking-fd-offload.md), [spec 51](specs/51-io-errors.md),
[spec 53](specs/53-io-timeouts.md)

### 6.8 Cancellation and timeouts

```rw
def worker() -> int:
    n = 0
    while not cancelled():
        sleep(10)
        n += 1
    return n                    # what the worker returns when asked to stop

def main() -> int:
    f = spawn worker()
    match await_timeout(f, 100):
        case Some(n):
            print(n)
        case None:
            cancel(f)           # ask it to stop ...
            print(await f)      # ... and collect its result
    return 0
```

- `cancel(f)` asks the fiber to stop and returns at once. Cancellation is
  cooperative: the fiber checks `cancelled()` and returns normally, so its
  `defer`s run and `await f` gives whatever it returned. A fiber blocked in
  `sleep` or I/O notices only when it next checks.
- `await_timeout(f, ms) -> Option[T]` is `Some(await f)` if `f` finishes
  within `ms` milliseconds, else `None`, leaving `f` to be awaited, waited
  for again, or cancelled. Not for `Future[void]`.
- `is_done(f) -> bool` tells whether `f` has finished, without waiting.
- `cancelled()` is `false` on the main thread.

Details: [spec 82](specs/82-cancel-timeout.md)

---

## 7. Modules and imports

### 7.1 Import forms

```rw
import geo                          # geo.f(...), geo.Vec(...), geo.PI
import geo as g                     # g.f(...)
import shapes.geo as sg             # module geo of the dependency shapes (7.2)
from geo import Vec, area as circle_area, PI
```

- `import m` loads module `m` and makes `m.f(...)`, `m.Class(...)`, the types
  `m.Class` and `m.Alias`, the constant `m.NAME`, and the function value `m.f` available.
- `import m as a` uses `a` as the qualifier. Using the same qualifier twice is
  an error.
- `from m import x [as y], ...` brings functions, classes, enums, type aliases,
  and constants in under unqualified names. An imported name that clashes with a
  function or type of the module, a builtin, or another imported name is an error.
- `import`s go at the top of the module, before any `def`, `type`, `class`,
  `enum`, or constant.
- Each module has its own namespace, so functions with the same name in
  different modules do not clash.
- An error inside an imported module is reported with that module's file name
  and line.
- `pub` before a definition makes it visible to other modules. In a module without any
  `pub`, everything is visible; in one with a `pub`, and in every directory module
  ([7.3](#73-modules-of-several-files)), only the names with `pub` are. `pub` goes before a
  function, type, `extern`, or constant, but not before an `impl` or an `import`. Fields and
  methods of a visible type are visible.

### 7.2 Search path

`import foo` looks for `foo.rw` in this order:

1. the directory of the entry file
2. the project root, when there is an `rw.toml`
3. the standard library directory (the repository's `stdlib/`, overridable
   with the environment variable `RW_STDLIB`)

The first one found is used, so a local module shadows a standard library module
of the same name. In each place, `foo` can also be a directory
([7.3](#73-modules-of-several-files)). If there is none, the error names every path.

**The project manifest.** The nearest `rw.toml` in the entry file's directory or
above it marks the project root:

```toml
[package]
name = "myapp"
rw = ">=0.1.1"                       # optional: the compilers it works with

[dependencies]
shapes = { path = "../shapes" }      # relative to this file
other = { git = "https://github.com/someone/other", tag = "v1.0.0" }   # see rwc add
```

With it, `examples/demo.rw` and `tests/test_geo.rw` can import `geo.rw` from the
root. Subdirectories are not searched.

**Packages.** A project, each dependency, and the standard library are separate
packages. `import shapes.geo` or `from shapes.geo import area` takes `geo.rw` from the
dependency `shapes`, and the module is then called `geo`. An import inside a
dependency looks only in that dependency and the standard library, so packages can
have modules with the same name. A package imports only from the dependencies in
its own `rw.toml`.

`rwc fetch` downloads `git` dependencies and writes the exact commits to `rw.lock`.
Commit both files. A program uses one version of each repository, and the
project's own `rw.toml` decides when its dependencies disagree.

Details: [spec 105](specs/105-project-manifest.md), [spec 106](specs/106-package-namespaces.md),
[spec 107](specs/107-git-dependencies.md)

### 7.3 Modules of several files

`import geometry` also finds a directory `geometry/`. All `.rw` files directly in it are
one module:

```rw
# geometry/point.rw
pub class Point:
    x: float
    y: float

# geometry/shape.rw
pub def width(a: Point, b: Point) -> float:
    return distance(a.x, b.x)

def distance(a: float, b: float) -> float:      # only for the files of geometry/
    return b - a if b > a else a - b
```

- The files use each other's names without an import, with or without `pub`. An import in
  one of them is there for all of them. Two files cannot define the same name.
- Other modules see only the names with `pub`.
- Test files (`test_*.rw`, `*_test.rw`) and subdirectories are not part of the module. A
  directory with an `rw.toml` is a project of its own, not a module.
- `geometry.rw` next to `geometry/` is an error.
- The entry file is always a module of one file.

Details: [spec 117](specs/117-directory-modules.md)

### 7.4 Rules

- An imported module must not define `main`.
- Import cycles (including importing the entry file or the module itself) are
  an error. The message shows the cycle.
- A module imported several times is loaded only once.

### 7.5 Standard library

`stdlib/` contains these modules, written in rw. For their APIs, see the
[standard library documentation](stdlib.md).

| Module | Contents | Spec |
|---|---|---|
| `bufio` | buffered reader (`read_line`, `read_until`, `read_exact`) | [spec 54](specs/54-stdlib-bufio.md) |
| `json` | JSON parsing and output | [spec 58](specs/58-json.md) |
| `path` | POSIX path strings | [spec 59](specs/59-fs-path.md) |
| `fs` | files and directories | [spec 59](specs/59-fs-path.md) |
| `log` | leveled logging | [spec 60](specs/60-log.md) |
| `process` | child processes | [spec 61](specs/61-process.md) |
| `url` | percent-encoding and query strings | [spec 62](specs/62-url-web-requests.md) |
| `template` | Mustache-style templates | [spec 66](specs/66-template.md) |

Details: [spec 17](specs/17-namespaced-imports.md), [spec 54](specs/54-stdlib-bufio.md)

---

## 8. Builtin function reference

There are 109 builtins. All are called unqualified, take no keyword
arguments, and cannot be used as values. In the tables, `T`, `K`, and `V`
stand for any type except `void`.

The "handles" returned by the I/O functions are `int`s. Today they are OS
fds, but treat them as opaque. On failure most functions return -1 (`read`
returns empty `Bytes`) and leave the cause in `last_error()`
([9.3](#93-io-errors-last_error)).

### 8.1 Output and general

| Function | Description |
|---|---|
| `print(x: T) -> void` | write the value and a newline to stdout; a `float` uses `%g`. For the types `T` can be, see [3.13](#313-equality-ordering-print) |
| `len(x: string \| Bytes \| List[T] \| Dict[K, V] \| Channel[T]) -> int` | number of bytes, elements, entries, or values buffered in a channel |
| `assert_eq(a: T, b: T) -> void` | `T` is a type with both `==` and `str()` ([3.13](#313-equality-ordering-print)). If they differ, write the location and both values to stderr and exit with status 1 |
| `panic(msg: string) -> Never` | write `rw: panic in <function> (line N): <msg>` to stderr and exit with status 1. For errors the program cannot handle. `defer`s do not run |

### 8.2 Conversions

| Function | Description |
|---|---|
| `int(x: int \| float \| bool) -> int` | a `float` truncates toward zero; a `bool` gives 0 / 1 |
| `float(x: int \| float) -> float` | |
| `str(x: T) -> string` | a `float` gives the shortest round-trip text. Takes the same types as `print` |

### 8.3 Strings

All indices and lengths count bytes. "Whitespace" is ASCII whitespace
(space, `\t`, `\n`, `\r`, `\v`, `\f`).

| Function | Description |
|---|---|
| `str_find(s: string, sub: string) -> int` | index of the first occurrence, or -1; an empty `sub` gives 0 |
| `str_rfind(s: string, sub: string) -> int` | index of the last occurrence, or -1; an empty `sub` gives `len(s)` |
| `str_slice(s: string, start: int, end: int) -> string` | bytes `[start, end)`. Both bounds are clamped to `[0, len(s)]`; `start >= end` gives `""`. Negative values do not count from the end |
| `str_starts_with(s: string, prefix: string) -> bool` | |
| `str_ends_with(s: string, suffix: string) -> bool` | |
| `str_contains(s: string, sub: string) -> bool` | same as `sub in s` |
| `str_split(s: string, sep: string) -> List[string]` | the pieces between occurrences of `sep`; `"a,,b"` gives `["a", "", "b"]`; an empty `sep` gives `[s]` |
| `str_join(parts: List[string], sep: string) -> string` | the parts joined with `sep` between them |
| `str_strip(s: string) -> string` | without leading and trailing whitespace |
| `str_lstrip(s: string) -> string` | without leading whitespace |
| `str_rstrip(s: string) -> string` | without trailing whitespace |
| `str_replace(s: string, old: string, new: string) -> string` | every non-overlapping `old` replaced, left to right; an empty `old` returns `s` |
| `str_lower(s: string) -> string` | ASCII letters to lowercase |
| `str_upper(s: string) -> string` | ASCII letters to uppercase |
| `str_from_int(n: int) -> string` | decimal text (same as `str(n)`) |
| `str_to_int(s: string) -> Option[int]` | the value if `s` is an optional `-` followed by one or more digits and nothing else; empty, whitespace, `+`, trailing characters, or overflow give `None` |
| `str_to_float(s: string) -> Option[float]` | parsed with `strtod` syntax; `None` if anything is left over or `s` starts with whitespace |
| `byte_at(s: string, i: int) -> int` | the byte at index `i` (0–255), or -1 when out of range |
| `chr(cp: int) -> string` | the UTF-8 encoding of code point `cp`; invalid values (negative, surrogates, above U+10FFFF) give U+FFFD |
| `str_from_byte(b: int) -> string` | a one-byte string holding the low 8 bits of `b` |

Details: [spec 18](specs/18-string-search.md), [spec 28](specs/28-string-builtins.md),
[spec 55](specs/55-string-extras.md), [spec 58](specs/58-json.md),
[spec 62](specs/62-url-web-requests.md)

### 8.4 Bytes

| Function | Description |
|---|---|
| `bytes_from_str(s: string) -> Bytes` | `Bytes` with the same bytes |
| `str_from_bytes(b: Bytes) -> string` | a `string` with the same bytes (no UTF-8 check) |
| `bytes_from_list(xs: List[u8]) -> Bytes` | the elements as `Bytes` |
| `list_from_bytes(b: Bytes) -> List[u8]` | the bytes as a list |

### 8.5 Lists

| Function | Description |
|---|---|
| `list_new() -> List[T]` | an empty list; `T` comes from the expected type (`int` without one) |
| `list_push(xs: List[T], v: T) -> List[T]` | a new list with `v` at the end; `xs` is unchanged |
| `list_at(xs: List[T], i: int) -> T` | element `i`; `i < 0` or out of range is a run-time error (no negative indices) |
| `list_at_opt(xs: List[int], i: int) -> Option[int]` | `None` when out of range; `List[int]` only |
| `enumerate(xs: List[T] \| string \| Bytes) -> List[tuple[int, T]]` | each element with its index from 0; the elements of a `string` are one-byte strings, those of `Bytes` are `u8` |
| `zip(xs, ys, ...) -> List[tuple[...]]` | the elements at the same index of two or more lists, strings, or `Bytes`, up to the shortest |

### 8.6 Dicts

| Function | Description |
|---|---|
| `dict_new() -> Dict[K, V]` | an empty dict; the type comes from the expected type (an error without one) |
| `dict_get(d: Dict[K, V], k: K) -> Option[V]` | the value, or `None` |
| `dict_has(d: Dict[K, V], k: K) -> bool` | same as `k in d` |
| `dict_remove(d: Dict[K, V], k: K) -> bool` | remove the key; `true` if it was present |
| `dict_keys(d: Dict[K, V]) -> List[K]` | the keys in insertion order |
| `dict_values(d: Dict[K, V]) -> List[V]` | the values in insertion order |
| `dict_items(d: Dict[K, V]) -> List[tuple[K, V]]` | the keys and values in insertion order |

### 8.7 Math

| Function | Description |
|---|---|
| `sqrt(x: float) -> float` | square root |
| `floor(x: float) -> float` | round down |
| `ceil(x: float) -> float` | round up |
| `exp(x: float) -> float` | e to the power x |
| `log(x: float) -> float` | natural logarithm |
| `sin(x: float) -> float` | sine (radians) |
| `cos(x: float) -> float` | cosine (radians) |
| `fabs(x: float) -> float` | absolute value |
| `pow(x: float, y: float) -> float` | x to the power y |

Convert an `int` argument with `float(n)`.

For any integer type `T` ([5.11](#511-overflow-aware-arithmetic)):

| Function | Description |
|---|---|
| `checked_add` / `checked_sub` / `checked_mul` `(a: T, b: T) -> Option[T]` | the exact result, or `None` if it does not fit |
| `saturating_add` / `saturating_sub` / `saturating_mul` `(a: T, b: T) -> T` | the exact result clamped to the range of `T` |

### 8.8 Time

| Function | Description |
|---|---|
| `sleep(ms: int) -> void` | wait for at least `ms` milliseconds |
| `time_ms() -> int` | Unix time in milliseconds |
| `mono_ns() -> int` | monotonic clock in nanoseconds |

### 8.9 Random numbers

| Function | Description |
|---|---|
| `rand_int(lo: int, hi: int) -> int` | uniform in `[lo, hi]` (inclusive). `lo > hi` is a run-time error |
| `rand_float() -> float` | uniform in `[0, 1)` |
| `rand_seed(s: int) -> void` | make the following `rand_int` / `rand_float` sequence reproducible |
| `rand_bytes(n: int) -> Bytes` | `n` bytes from the OS CSPRNG; use it for secrets |

Details: [spec 43](specs/43-random.md)

### 8.10 Concurrency

| Function | Description |
|---|---|
| `await_all(fs: List[Future[T]]) -> List[T]` | wait for all; results in list order |
| `await_any(fs: List[Future[T]]) -> tuple[int, T]` | index and value of the first to finish; an empty list is a run-time error |
| `chan_new(capacity: int) -> Channel[T]` | type from the expected type. Capacity 0 is a rendezvous; a negative capacity is a run-time error |
| `chan_send(ch: Channel[T], v: T) -> void` | blocks while full; a closed channel is a run-time error |
| `chan_recv(ch: Channel[T]) -> Option[T]` | blocks until a value arrives; `None` when closed and empty |
| `chan_close(ch: Channel[T]) -> void` | close the channel |
| `mutex_new() -> Mutex` | |
| `mutex_lock(m: Mutex) -> void` | wait until acquired (FIFO) |
| `mutex_unlock(m: Mutex) -> void` | a run-time error if not locked |
| `mutex_try_lock(m: Mutex) -> bool` | try to acquire without waiting |
| `rwlock_new() -> RWLock` | |
| `rwlock_lock_read(l: RWLock) -> void` | wait until no writer holds or waits ahead (FIFO) |
| `rwlock_unlock_read(l: RWLock) -> void` | a run-time error if not read-locked |
| `rwlock_lock_write(l: RWLock) -> void` | wait until no one holds it (FIFO) |
| `rwlock_unlock_write(l: RWLock) -> void` | a run-time error if not write-locked |
| `cond_new() -> CondVar` | |
| `cond_wait(c: CondVar, m: Mutex) -> void` | unlock `m`, wait for a signal, lock `m` again |
| `cond_signal(c: CondVar) -> void` | wake the longest-waiting fiber, if any |
| `cond_broadcast(c: CondVar) -> void` | wake every waiting fiber |

### 8.11 OS

| Function | Description |
|---|---|
| `os_args() -> List[string]` | command-line arguments, program name first |
| `os_getenv(name: string) -> Option[string]` | `None` when unset |
| `os_setenv(name: string, value: string) -> bool` | set, overwriting; `false` on failure |
| `os_exit(code: int) -> Never` | flush stdout and stderr and exit. `defer`s do not run, and fibers are not waited for |
| `os_getcwd() -> string` | current directory |
| `os_chdir(path: string) -> bool` | `false` on failure |
| `signal_wait(names: List[string]) -> string` | wait until one of the named signals arrives and return its name |

`signal_wait` accepts the names `"SIGINT"`, `"SIGTERM"`, `"SIGHUP"`,
`"SIGQUIT"`, `"SIGUSR1"`, and `"SIGUSR2"`; if none is recognized it returns
`""` at once. Once named, a signal loses its default action (terminating the
process) and is delivered only through `signal_wait`. Signals that arrive
while nobody waits are counted and returned by later calls, one per call.

Details: [spec 40](specs/40-os-api.md), [spec 57](specs/57-signals-graceful-shutdown.md)

### 8.12 Processes

| Function | Description |
|---|---|
| `proc_start(argv: List[string]) -> List[int]` | start `argv[0]`, looked up in `PATH`, and return `[pid, stdin, stdout, stderr]` (the parent's pipe handles); `[]` on failure |
| `proc_wait(pid: int) -> int` | wait for exit: the exit status, `128 + N` if killed by signal N, or -1 on error |
| `proc_kill(pid: int, sig: string) -> int` | send a signal by name (`"SIGTERM"`, `"SIGKILL"`, ...); 0, or -1 on error |

No shell is involved. Usually you want the standard library's `process`
module.

Details: [spec 61](specs/61-process.md)

### 8.13 File system

| Function | Description |
|---|---|
| `fs_kind(p: string) -> string` | `"file"`, `"dir"`, or `"other"`; `""` on error. Follows symlinks |
| `fs_size(p: string) -> int` | size in bytes; -1 on error |
| `fs_mtime_ms(p: string) -> int` | modification time (Unix milliseconds); -1 on error |
| `fs_read_dir(p: string) -> List[string]` | entry names in byte order, without `.` and `..` |
| `fs_rename(src: string, dst: string) -> int` | 0, or -1 on error |
| `fs_remove(p: string) -> int` | remove a file or an empty directory; 0, or -1 on error |
| `fs_mkdir(p: string) -> int` | create with mode 0755; 0, or -1 on error |

Details: [spec 59](specs/59-fs-path.md)

### 8.14 I/O

| Function | Description |
|---|---|
| `read(h: int, max: int) -> Bytes` | read up to `max` bytes; empty at EOF, on error, or on timeout. At EOF, `last_error()` is 0 |
| `write(h: int, b: Bytes) -> int` | bytes written (possibly fewer than `len(b)`); -1 on error |
| `write_all(h: int, b: Bytes) -> int` | write everything; `len(b)`, or -1 on error (some prefix may have been sent) |
| `close(h: int) -> int` | close; 0, or -1 on error. Fibers waiting on the handle are woken with `EBADF` |
| `open(addr: string, mode: string) -> int` | open `file:///abs/path` or a path without `:`. `mode` is `"r"`, `"w"` (create, truncate), or `"a"` (create, append) |
| `file_open(path: string, mode: string) -> int` | legacy API; same modes as `open` |

Handles `0`, `1`, and `2` are stdin, stdout, and stderr.

Details: [spec 15](specs/15-file-io.md), [spec 50](specs/50-dial-listen-open.md),
[spec 52](specs/52-write-all.md)

### 8.15 Networking

Addresses take the forms `tcp://host:port`, `tls://host:port`,
`udp://host:port`, and `unix:///abs/path`. IPv6 hosts go in brackets, as in `tcp://[::1]:80`. For
`listen`, `tcp://:port` with no host binds every IPv4 interface, and port 0
picks a free port.

`tls://` is TLS over TCP, and its handles work like those of `tcp://`. `dial`
checks the certificate and the name of the server; `listen` needs a
certificate and its key. Both take PEM files as options:

```rw
def main() -> int:
    c = dial("tls://www.example.com:443")             # trusts the system's certificates
    d = dial("tls://localhost:8443?ca=ca.pem")        # trusts those in the file
    ln = listen("tls://:8443?cert=cert.pem&key=key.pem")
    print(f"{c} {d} {ln}")
    return 0
```

`accept` does not wait for the handshake; the first `read` or `write` does it
and reports its errors. `tls://` needs OpenSSL 3 on the computer that runs the
program.

| Function | Description |
|---|---|
| `dial(addr: string) -> int` | connect (`tcp`, `tls`, `unix`, `udp`); `udp` gives a connected socket |
| `dial_timeout(addr: string, ms: int) -> int` | `dial` that gives up connecting after `ms` milliseconds (name resolution not included) |
| `listen(addr: string) -> int` | bind and listen (`tcp`, `tls`, and `unix` with backlog 128; `udp` only binds) |
| `accept(ln: int) -> int` | handle of the next connection (`tcp`, `tls`, `unix`); -1 on error |
| `local_addr(h: int) -> string` | own address (in a form `dial` accepts); `""` on error |
| `peer_addr(h: int) -> string` | remote address; `""` on error |
| `recv_from(h: int, max: int) -> tuple[Bytes, string]` | one UDP datagram and its sender `"udp://ip:port"`; both empty on error or timeout |
| `send_to(h: int, data: Bytes, addr: string) -> int` | send one datagram to `addr` (`udp://`); bytes sent, or -1 on error |
| `shutdown(h: int, how: string) -> int` | half-close; `how` is `"read"`, `"write"`, or `"both"`. 0 / -1 |
| `set_nodelay(h: int, on: bool) -> int` | `TCP_NODELAY`. 0 / -1 |
| `set_keepalive(h: int, on: bool) -> int` | `SO_KEEPALIVE`. 0 / -1 |
| `set_backlog(ln: int, n: int) -> int` | pending-connection queue length (`n < 1` is `EINVAL`; capped at 65535). 0 / -1 |
| `set_read_timeout(h: int, ms: int) -> void` | limit for each `read`, `accept`, and `recv_from`; `ms <= 0` disables it |
| `set_write_timeout(h: int, ms: int) -> void` | limit for each `write`, `write_all`, and `send_to`; `ms <= 0` disables it |
| `tcp_listen(port: int) -> int` | legacy API; listen on every IPv4 interface |
| `tcp_accept(ln: int) -> int` | legacy API; same as `accept` |

Timeouts apply to sockets only, and set `last_error()` to `ETIMEDOUT`. Closing
the handle, or creating a new handle with the same fd number, clears them.

Details: [spec 50](specs/50-dial-listen-open.md), [spec 53](specs/53-io-timeouts.md),
[spec 56](specs/56-socket-options.md), [spec 69](specs/69-udp.md),
[spec 127](specs/127-tls.md)

### 8.16 Errors

| Function | Description |
|---|---|
| `last_error() -> int` | outcome of this fiber's most recent I/O builtin: 0 for success, otherwise an errno value |
| `error_name(e: int) -> string` | a name such as `"ECONNREFUSED"`; `""` for 0; `"E<n>"` for an unknown value |
| `error_message(e: int) -> string` | the `strerror` text; `""` for 0 |
| `set_last_error(e: int) -> void` | set `last_error()`; used to restore a cause that a cleanup call such as `close` overwrote |

### 8.17 GC

| Function | Description |
|---|---|
| `gc_collect() -> void` | run a full garbage collection now |
| `gc_heap_size() -> int` | size of the GC heap in bytes |

Details: [spec 67](specs/67-garbage-collection.md)

---

## 9. Errors and run-time checks

rw has no exceptions. Operations that can fail return their outcome as an
`Option` / `Result` or a sentinel such as -1, and unrecoverable mistakes end
the process (a panic). A panic cannot be caught. `x?` forwards a `None` /
`Err` to the caller ([3.7](#37-optiont-and-resultt-e)). The reasoning, and
which mechanism an API should use, are in
[spec 79](specs/79-error-handling.md).

### 9.1 Compile-time errors

Type mismatches, undefined names, wrong argument counts, missing `return`s,
and similar mistakes are detected at compile time. Type errors are reported
together, up to 20 at a time ([spec 84](specs/84-multiple-errors.md)).

### 9.2 Run-time checks

| Situation | Message (on stderr) | Ends with |
|---|---|---|
| `assert` fails | `rw: assertion failed: <message>` | exit status 1 |
| `panic(msg)` | `rw: panic in <function> (line N): <msg>` | exit status 1 |
| `assert_eq` fails | `rw: assert_eq failed in <function> (line N)` and both values | exit status 1 |
| integer division by zero (`/`, `%`) | `rw: assertion failed: division by zero in <function> (line N)` | exit status 1 |
| `INT64_MIN / -1` (the minimum of any signed type divided by -1) | `rw: assertion failed: integer overflow in division in <function> (line N)` | exit status 1 |
| list index out of range (`xs[i]`, `list_at`) | `rw: list_at: index out of bounds` | abort (SIGABRT) |
| string index out of range | `rw: string index out of range` | abort |
| `Bytes` index out of range | `rw: Bytes index out of range` | abort |
| missing dict key (`d[k]`) | `rw: dict key not found: <key>` | abort |
| send on a closed channel | `rw: send on a closed channel` | abort |
| unlocking a `Mutex` that is not locked | `rw: unlock of a mutex that is not locked` | abort |
| `rwlock_unlock_read` without a read lock | `rw: read unlock of an RWLock that is not read-locked` | abort |
| `rwlock_unlock_write` without the write lock | `rw: write unlock of an RWLock that is not write-locked` | abort |
| `rand_int(lo, hi)` with `lo > hi` | `rw: rand_int: lo is greater than hi` | abort |
| `await_any` of an empty list | `rw: await_any of an empty list` | abort |
| negative `chan_new` capacity | `rw: chan_new: negative capacity` | abort |

- `--unchecked` omits the integer division checks. Division by zero is then
  undefined behaviour. `INT64_MIN % -1` is 0 with or without the checks.
- Overflow in `+`, `-`, and `*` is not checked; it wraps
  ([5.11](#511-overflow-aware-arithmetic) has the checked alternatives).
- Float division follows IEEE 754 (`inf`, `nan`).
- `rwc run` returns the child's exit status. An abort ends the child with a
  signal.

Details: [spec 42](specs/42-checked-division.md)

### 9.3 I/O errors (last_error)

I/O builtins report failure as -1 or empty `Bytes` and store the cause,
errno-style, per fiber. `last_error()` returns the outcome of the most recent
I/O builtin (0 on success). errno numbers differ between operating systems, so
compare the names from `error_name`.

```rw
def main() -> int:
    c = dial("tcp://127.0.0.1:1")
    if c < 0:
        print(error_name(last_error()))    # e.g. ECONNREFUSED
    fd = open("/no/such/file", "r")
    if fd < 0:
        print(error_message(last_error()))
    return 0
```

- When `read` returns empty bytes, `last_error()` is 0 at EOF and nonzero on
  an error.
- A malformed address or an unsupported `open` mode is `EINVAL`; a
  name-resolution failure is rw's own `ENOHOST` (10001).
- For `tls://` there are also `ECERT` (the certificate of the server was not
  accepted), `ETLS` (another error of TLS), and `ENOTLS` (OpenSSL 3 was not
  found). `error_message` gives the reason.
- The I/O, networking, file system, and process builtins update
  `last_error()`. Other functions leave it unchanged.
- `SIGPIPE` is ignored, so writing to a peer that closed does not kill the
  process; it fails with `EPIPE` or a similar error.

Details: [spec 51](specs/51-io-errors.md)

### 9.4 Tests (rwc test and assert_eq)

```rw
# test_math.rw
def add(a: int, b: int) -> int:
    return a + b

def test_add() -> void:
    assert_eq(add(2, 3), 5)
```

- A test file is an ordinary module named `test_*.rw` or `*_test.rw`. It does
  not define `main`, and its tests need no `pub`.
- A test is a top-level function `test_*` that takes no arguments. Its return
  value is ignored.
- Each test runs in its own process, in parallel. It passes when it returns
  normally, and fails on an `assert` or `assert_eq` failure, a run-time check,
  `os_exit(n)` with n ≠ 0, a crash, or the timeout.
- `assert_eq` shows strings as quoted literals with escapes and, for
  multi-line values, the first line that differs. Floats compare with `==` and
  print with 17 significant digits. Compound values are shown as `str()` shows
  them, and long ones are followed by the text around the first difference.

Details: [spec 68](specs/68-rwc-test.md), [spec 88](specs/88-structural-equality.md)

---

## 10. Spec index

The design history of each feature is in these specs. Specs 01–06 describe
the early MVP and differ from the current implementation in places (no type
inference, no `for`, and so on).

| Area | Specs |
|---|---|
| Overview and MVP | [01](specs/01-overview.md), [02](specs/02-syntax-and-types.md), [03](specs/03-runtime-and-irgen.md), [04](specs/04-diagnostics-and-testing.md) |
| Fibers and scheduler | [05](specs/05-fibers.md), [06](specs/06-scheduler-mn.md), [19](specs/19-fiber-lifecycle.md), [23](specs/23-preemption.md), [24](specs/24-park-after-save.md) |
| Strings and Bytes | [07](specs/07-string-builtins.md), [08](specs/08-bytes-type.md), [18](specs/18-string-search.md), [28](specs/28-string-builtins.md), [55](specs/55-string-extras.md), [94](specs/94-bytes-operations.md) |
| Collections | [09](specs/09-list-type.md), [22](specs/22-generic-list.md), [29](specs/29-list-syntax.md), [31](specs/31-dict.md), [36](specs/36-dict-literals.md), [37](specs/37-tuples.md), [90](specs/90-dict-keys.md), [102](specs/102-list-comprehensions.md) |
| Option / Result / match | [10](specs/10-option-type.md), [11](specs/11-result-type.md), [30](specs/30-generic-option-result.md), [38](specs/38-value-match.md), [74](specs/74-tuple-patterns.md), [75](specs/75-match-exhaustiveness.md), [77](specs/77-enums.md), [79](specs/79-error-handling.md), [87](specs/87-enum-payloads.md), [96](specs/96-if-case-unwrap.md), [110](specs/110-match-values.md) |
| Syntax | [13](specs/13-for-range-loop.md), [14](specs/14-ternary-expr.md), [27](specs/27-compound-assignment.md), [32](specs/32-local-inference.md), [34](specs/34-fstrings.md), [35](specs/35-constants.md), [41](specs/41-default-keyword-args.md), [47](specs/47-with-defer.md), [85](specs/85-multi-line-brackets.md), [89](specs/89-in-operator.md), [91](specs/91-for-unpacking.md), [92](specs/92-format-specs.md), [93](specs/93-string-literals.md), [95](specs/95-panic-never.md), [97](specs/97-constant-expressions.md), [99](specs/99-iterators.md), [101](specs/101-small-syntax.md), [116](specs/116-variadic-parameters.md) |
| Records, function values, closures, generics | [20](specs/20-records.md), [21](specs/21-function-values.md), [33](specs/33-methods.md), [71](specs/71-closures.md), [98](specs/98-record-extras.md), [108](specs/108-generic-functions.md), [109](specs/109-traits.md), [115](specs/115-generic-types.md) |
| Conversions and arithmetic | [26](specs/26-conversions.md), [42](specs/42-checked-division.md), [80](specs/80-sized-integers.md), [83](specs/83-overflow-arithmetic.md), [88](specs/88-structural-equality.md) |
| C interop | [81](specs/81-extern-c.md), [129](specs/129-pointer-memory.md), [130](specs/130-export-c.md), [131](specs/131-freestanding.md), [132](specs/132-assembly.md), [133](specs/133-kernel-threads.md) |
| Modules | [17](specs/17-namespaced-imports.md), [54](specs/54-stdlib-bufio.md), [100](specs/100-alias-imports.md), [105](specs/105-project-manifest.md), [106](specs/106-package-namespaces.md), [107](specs/107-git-dependencies.md), [117](specs/117-directory-modules.md) |
| Concurrency | [39](specs/39-sleep-and-clocks.md), [44](specs/44-channels.md), [45](specs/45-await-all-any.md), [46](specs/46-mutex.md), [76](specs/76-rwlock-condvar.md), [78](specs/78-select.md), [82](specs/82-cancel-timeout.md), [86](specs/86-spawn-any-call.md), [103](specs/103-select-send-timeout.md), [112](specs/112-colorless-functions.md) |
| I/O and networking | [12](specs/12-netpoller-tcp.md), [15](specs/15-file-io.md), [16](specs/16-async-file-io.md), [25](specs/25-blocking-fd-offload.md), [50](specs/50-dial-listen-open.md), [51](specs/51-io-errors.md), [52](specs/52-write-all.md), [53](specs/53-io-timeouts.md), [56](specs/56-socket-options.md), [69](specs/69-udp.md), [127](specs/127-tls.md) |
| OS, processes, file system | [40](specs/40-os-api.md), [43](specs/43-random.md), [57](specs/57-signals-graceful-shutdown.md), [59](specs/59-fs-path.md), [61](specs/61-process.md) |
| Standard library and web | [58](specs/58-json.md), [60](specs/60-log.md), [62](specs/62-url-web-requests.md), [63](specs/63-web-static-middleware.md), [64](specs/64-web-keepalive.md), [65](specs/65-web-chunked-requests.md), [66](specs/66-template.md), [111](specs/111-text-and-utf8.md), [128](specs/128-playground.md) |
| Tools and runtime | [48](specs/48-rwc-check.md), [49](specs/49-did-you-mean.md), [67](specs/67-garbage-collection.md), [113](specs/113-values-and-sharing.md), [114](specs/114-wasm-plan.md), [68](specs/68-rwc-test.md), [70](specs/70-optimization-levels.md), [84](specs/84-multiple-errors.md), [104](specs/104-rwc-fmt.md), [118](specs/118-diagnostic-labels.md), [119](specs/119-rwc-lint.md), [120](specs/120-debug-information.md), [121](specs/121-language-server.md), [122](specs/122-tree-sitter.md), [123](specs/123-vscode.md), [124](specs/124-repl.md), [125](specs/125-rwc-doc.md), [126](specs/126-incremental-builds.md) |
