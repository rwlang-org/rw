// The VS Code extension for rw: starts `rwc lsp`, and builds and runs files.
"use strict";

const vscode = require("vscode");
const { LanguageClient } = require("vscode-languageclient/node");

/** @type {LanguageClient | undefined} */
let client;
// Starting and stopping are done one after the other.
let pending = Promise.resolve();

function settings() {
  return vscode.workspace.getConfiguration("rw");
}

function compiler() {
  return settings().get("path") || "rwc";
}

async function startServer() {
  if (!settings().get("server.enabled")) return;
  const command = compiler();
  client = new LanguageClient(
    "rw",
    "rw language server",
    { command, args: ["lsp"] },
    { documentSelector: [{ scheme: "file", language: "rw" }] },
  );
  try {
    await client.start();
  } catch {
    client = undefined;
    const choice = await vscode.window.showErrorMessage(
      `Cannot start \`${command} lsp\`. Install rw, or set \`rw.path\` to the compiler.`,
      "Open Settings",
      "How to Install",
    );
    if (choice === "Open Settings") {
      await vscode.commands.executeCommand("workbench.action.openSettings", "rw.path");
    } else if (choice === "How to Install") {
      await vscode.env.openExternal(vscode.Uri.parse("https://github.com/rwlang-org/rw/blob/main/INSTALL.md"));
    }
  }
}

async function stopServer() {
  const old = client;
  client = undefined;
  if (old) await old.stop().catch(() => undefined);
}

function restartServer() {
  pending = pending.then(stopServer).then(() => {
    // Do not wait for an answer to the error message.
    void startServer();
  });
  return pending;
}

/** Run `rwc build` or `rwc run` for the file in the editor, as a task. */
async function compile(/** @type {"build" | "run"} */ verb) {
  const document = vscode.window.activeTextEditor?.document;
  if (!document || document.languageId !== "rw" || document.uri.scheme !== "file") {
    void vscode.window.showErrorMessage("Open an rw file first.");
    return undefined;
  }
  if (!vscode.workspace.isTrusted) {
    void vscode.window.showErrorMessage("rw builds and runs programs only in a trusted workspace.");
    return undefined;
  }
  if (!(await document.save())) return undefined;
  const folder = vscode.workspace.getWorkspaceFolder(document.uri);
  const cwd = folder?.uri.fsPath ?? vscode.Uri.joinPath(document.uri, "..").fsPath;
  const task = new vscode.Task(
    { type: "rw", verb },
    folder ?? vscode.TaskScope.Workspace,
    `${verb} ${vscode.workspace.asRelativePath(document.uri)}`,
    "rw",
    // Not a shell, so nothing in the path needs quotes.
    new vscode.ProcessExecution(compiler(), [verb, document.uri.fsPath], { cwd }),
    "$rwc",
  );
  task.presentationOptions = { clear: true, panel: vscode.TaskPanelKind.Dedicated };
  return vscode.tasks.executeTask(task);
}

function activate(/** @type {vscode.ExtensionContext} */ context) {
  context.subscriptions.push(
    vscode.commands.registerCommand("rw.run", () => compile("run")),
    vscode.commands.registerCommand("rw.build", () => compile("build")),
    vscode.commands.registerCommand("rw.restartServer", restartServer),
    vscode.workspace.onDidChangeConfiguration((change) => {
      if (change.affectsConfiguration("rw")) void restartServer();
    }),
    vscode.workspace.onDidGrantWorkspaceTrust(() => void restartServer()),
  );
  void restartServer();
}

function deactivate() {
  return pending.then(stopServer);
}

module.exports = { activate, deactivate };
