# A playground

## Context

To try rw, one had to install clang, the GC, and the compiler first
([#74](https://github.com/rwlang-org/rw/issues/74)). The issue asks which way a playground should
run programs, in the browser or on a server, and for URLs that hold a program.

## In the browser or on a server

| | WebAssembly in the browser | On a server |
|---|---|---|
| The compiler | Python and LLVM would have to run in the browser: tens of megabytes before the first program | The image that exists ([#83](https://github.com/rwlang-org/rw/issues/83)) |
| The programs | Needs the WebAssembly target that [spec 114](114-wasm-plan.md) puts after 1.0 | The same as everywhere |
| Fibers, sockets, processes | Partly, and late | All but the network |
| Running costs | None: static files | A machine, and care for it |
| Danger | None for us | Code of strangers, so it must be isolated |

**On a server.** It works today and shows the real language. If the WebAssembly target comes, the
page can stay as it is, and only the call to `/api/run` changes.

## Goals

- A page with an editor, examples, output, and errors of the compiler.
- Each program is isolated and limited in time, memory, processes, and output.
- A URL for a program, `/p/ID`.
- Written in rw, as a test of the language with something real.

## Non-Goals

- Hosting. Where it runs and who pays is not decided by this repository;
  [its README](https://github.com/rwlang-org/rw/blob/main/playground/README.md) says what to
  consider.
- Accounts, editing or deleting shared programs, and limits per visitor.
- Input for programs, and output while they run.
- Highlighting and completion in the editor.

## Running a program

The server starts one container for each program, gives it the code on stdin, and waits.

| Limit | How |
|---|---|
| Network | `--network=none` |
| Files | `--read-only`, and a `/tmp` of 64 MiB in memory that goes away with the container |
| Privileges | user 65534, `--cap-drop=ALL`, `no-new-privileges` |
| Memory, CPU, processes | 512 MiB without swap, 1 CPU, 128 |
| Time | 20 s for the compiler, 10 s for the program, 40 s for the container |
| Output | 64 KiB of stdout and of stderr. The rest is dropped |
| Programs at once | `PLAYGROUND_JOBS`. Others wait for up to 10 s and then get a 503 |

`playground/run.sh` runs in the container. Its first line of output says whether the program
compiled, so that no exit status of a program can be mistaken for an error of the compiler. The
limit for the container matters if a program leaves processes behind that keep its output open:
when `timeout` ends, so does the container with all in it.

## Sharing

A program is saved in a file named by 12 random characters from `/dev/urandom`, about 70 bits, so
that programs cannot be found by guessing. It never changes. The name in a URL is checked against
the same characters before it becomes part of a path. The code is not in the URL itself, since long
URLs are cut by chats and mail.

## The page

Plain HTML, CSS, and JavaScript without a build step. The Content-Security-Policy allows only files
of the server itself, and what a program prints is put in as text. Requests must be
`application/json`, which a page of another site cannot send without permission.

## Tests

`tests/test_playground.py` tests the server with a script in place of `docker`, and that the
examples of the page compile and run. With `PLAYGROUND_TEST_IMAGE`, it also runs programs in real
containers and checks the limits; `docker.yml` does so in CI.
