"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vscode = require("vscode");

async function until(what, get) {
  for (let i = 0; i < 300; i++) {
    const found = await get();
    if (found) return found;
    await new Promise((resolve) => setTimeout(resolve, 100));
  }
  throw new Error(`timeout: ${what}`);
}

exports.run = async () => {
  const uri = vscode.Uri.joinPath(vscode.workspace.workspaceFolders[0].uri, "main.rw");
  const document = await vscode.workspace.openTextDocument(uri);
  await vscode.window.showTextDocument(document);
  assert.equal(document.languageId, "rw");

  const errors = () => vscode.languages.getDiagnostics(uri);
  const [error] = await until("an error", () => errors().length && errors());
  assert.match(error.message, /undefined variable: zz/);
  assert.equal(error.range.start.line, 5);

  const at = new vscode.Position(4, 12);
  const hovers = await vscode.commands.executeCommand("vscode.executeHoverProvider", uri, at);
  assert.match(hovers[0].contents[0].value, /def answer\(\) -> int/);

  const edit = new vscode.WorkspaceEdit();
  edit.replace(uri, error.range, "0");
  await vscode.workspace.applyEdit(edit);
  await until("no error", () => errors().length === 0);

  const ended = (name) =>
    new Promise((resolve) => {
      const listener = vscode.tasks.onDidEndTaskProcess((e) => {
        if (e.execution.task.name.startsWith(name)) {
          listener.dispose();
          resolve(e.exitCode);
        }
      });
    });
  for (const verb of ["build", "run"]) {
    const code = ended(verb);
    await vscode.commands.executeCommand(`rw.${verb}`);
    assert.equal(await code, 0, verb);
  }
  assert.ok(fs.existsSync(vscode.Uri.joinPath(uri, "../main").fsPath));
  console.log("the extension works");
};
