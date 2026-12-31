# The rw language

rw is a statically typed, compiled language with a Python-flavored syntax, made
for programs that do many things at the same time.

```rw
def fetch(name: string) -> string:
    sleep(100)                # stands for a network request
    return f"data of {name}"

def main() -> int:
    tasks = [spawn fetch(n) for n in ["a", "b", "c"]]
    for data in await_all(tasks):
        print(data)
    return 0
```

- **Async first:** `spawn` and `await` are part of the language, and any function
  can be spawned. The runtime runs 100,000 fibers on a few threads.
- **Static types:** the parameters and results of functions have types; those of
  local variables are inferred. There is no null, and errors are values.
- **Native programs:** the compiler uses LLVM and makes one executable file for
  macOS or Linux.

Install a [release build](https://github.com/rwlang-org/rw/releases) (it needs
clang and the Boehm GC; see [INSTALL.md](../INSTALL.md)):

```sh
curl -fsSL https://raw.githubusercontent.com/rwlang-org/rw/main/install.sh | sh
```

## Where to go

| Page | What it has |
|---|---|
| [Tutorial](tutorial/README.md) | Start here: nine short lessons |
| [Cookbook](cookbook/README.md) | Programs for common tasks |
| [Language reference](language.md) | Syntax, types, concurrency, and every builtin function |
| [Standard library](stdlib.md) | `bufio`, `fs`, `json`, `log`, `path`, `process`, `template`, `url` |
| [Grammar](specs/02-syntax-and-types.md) | The complete syntax in EBNF |
| [Specs](specs/01-overview.md) | The design of each feature |
| [日本語](ja/tutorial/README.md) | チュートリアル、レシピ集、リファレンス |

rw is a 0.x language: a minor release may change the syntax or the standard
library. See the [roadmap](roadmap.md).
