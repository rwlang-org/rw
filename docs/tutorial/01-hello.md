# 1. Hello, rw

Program: [`01_hello.rw`](../../examples/tutorial/01_hello.rw)

Install rw as described in [INSTALL.md](../../INSTALL.md), then save this as
`hello.rw`:

```rw
# My first rw program.
def main() -> int:
    print("hello, rw")
    return 0
```

Run it:

```sh
rwc run hello.rw
```

```text
hello, rw
```

- Every program starts at `main`. It returns an `int`, the exit status of the
  program: 0 means success.
- The lines of a function are indented, as in Python. Four spaces are usual.
- `#` starts a comment.
- `print` writes one value and a line break.

`rwc run` compiles the program and runs it. `rwc build hello.rw` leaves an
executable file `hello` instead, which runs without `rwc`.

---

Next: [Variables and types](02-variables.md)
