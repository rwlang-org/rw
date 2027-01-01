# A VS Code extension

## Context

`rwc lsp` ([spec 121](121-language-server.md)) has what an editor needs, but VS Code starts a
language server only from an extension, and highlights only with a TextMate grammar.
[#53](https://github.com/rwlang-org/rw/issues/53) asks for both.

## Goals

`editors/vscode/`, with

- highlighting, and the settings for comments, brackets, and indentation
- the language server, from `rwc` in `PATH` or the setting `rw.path`
- commands to build and run the file in the editor, which show errors in the Problems panel

## Non-Goals

- The Marketplace. Publishing needs an account of the project. Until then, the
  [README](https://github.com/rwlang-org/rw/blob/main/editors/vscode/README.md) has the steps to build it.
- `rwc` in the extension. It uses the one that is installed.
- A debugger. An extension for lldb can use the
  [debug information](120-debug-information.md) of `rwc build -g`.

## Design

It is plain JavaScript with one dependency, `vscode-languageclient`, so nothing is compiled.

**Trust.** A project can set `rw.path` in its own settings, and so choose a program that
starts when a file is opened. In a workspace that the user has not trusted, VS Code ignores
that value, and the extension does not build or run.

**Commands are tasks.** `rw: Run File` saves the file and runs `rwc run` as a process, not
in a shell, so a path needs no quotes. The matcher `$rwc` reads the errors of `rwc`, and
works in the tasks of a user too.

**Tests.** One checks the scopes of the grammar and highlights every example without a
part marked as invalid. Another starts a real VS Code and checks an error, hover, an edit,
build, and run. CI runs both.
