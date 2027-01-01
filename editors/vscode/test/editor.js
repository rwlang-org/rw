// Starts a real VS Code with the extension, and runs suite.js in it.
"use strict";
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { runTests } = require("@vscode/test-electron");

const rwc = process.env.RWC;
if (!rwc) throw new Error("set RWC to the compiler");
// A space, because paths have them.
const workspace = path.join(fs.mkdtempSync(path.join(os.tmpdir(), "rw-")), "a b");
fs.mkdirSync(path.join(workspace, ".vscode"), { recursive: true });
fs.writeFileSync(path.join(workspace, ".vscode/settings.json"), JSON.stringify({ "rw.path": rwc }));
fs.writeFileSync(
  path.join(workspace, "main.rw"),
  'def answer() -> int:\n    return 42\n\ndef main() -> int:\n    print(answer())\n    return zz\n',
);

runTests({
  extensionDevelopmentPath: path.join(__dirname, ".."),
  extensionTestsPath: path.join(__dirname, "suite.js"),
  launchArgs: [workspace, "--disable-extensions", "--disable-workspace-trust", ...(process.env.CODE_ARGS ?? "").split(" ").filter(Boolean)],
}).catch((error) => {
  console.error(error);
  process.exit(1);
});
