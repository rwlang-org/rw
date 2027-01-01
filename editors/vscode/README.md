# rw for VS Code

Support for the [rw language](https://github.com/rwlang-org/rw): highlighting, errors and
warnings while typing, hover, go to definition, references, rename, completion, an outline,
and formatting. `rw: Run File` and `rw: Build File` compile the file in the editor.

## Requirements

`rwc`, the compiler, version 0.1.2 or newer. See
[how to install it](https://github.com/rwlang-org/rw/blob/main/INSTALL.md). If it is not in
`PATH`, set `rw.path`.

## Settings

| Setting | Default | |
|---|---|---|
| `rw.path` | `rwc` | The compiler: a name to look up in `PATH`, or a path |
| `rw.server.enabled` | `true` | Start the language server, `rwc lsp` |

To format when you save:

```json
"[rw]": { "editor.formatOnSave": true }
```

## Install from source

The extension is not in the Marketplace yet. Build and install it with

```sh
cd editors/vscode
npm ci
npx vsce package
code --install-extension rw-0.1.0.vsix
```

## Development

`npm test` checks the grammar for highlighting on every example. `RWC=$(which rwc) npm run test:editor`
downloads VS Code and tries the extension in it.
