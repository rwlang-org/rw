"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");
const onig = require("vscode-oniguruma");
const { INITIAL, Registry, parseRawGrammar } = require("vscode-textmate");

const file = path.join(__dirname, "../syntaxes/rw.tmLanguage.json");
const wasm = fs.readFileSync(require.resolve("vscode-oniguruma/release/onig.wasm"));
const registry = new Registry({
  onigLib: onig.loadWASM(wasm).then(() => ({
    createOnigScanner: (patterns) => new onig.OnigScanner(patterns),
    createOnigString: (s) => new onig.OnigString(s),
  })),
  loadGrammar: async () => parseRawGrammar(fs.readFileSync(file, "utf8"), file),
});

/** The innermost scope of each piece of `source` that is not blank. */
async function scopes(source) {
  const grammar = await registry.loadGrammar("source.rw");
  const found = [];
  let state = INITIAL;
  for (const line of source.split("\n")) {
    const result = grammar.tokenizeLine(line, state);
    state = result.ruleStack;
    for (const t of result.tokens) {
      const text = line.slice(t.startIndex, t.endIndex).trim();
      if (text) found.push([text, t.scopes.at(-1).replace(/\.rw$/, "")]);
    }
  }
  return found;
}

const has = (found, text, scope) =>
  assert.ok(found.some(([t, s]) => t === text && s === scope), `${text} is not ${scope}: ${JSON.stringify(found)}`);

test("definitions", async () => {
  const found = await scopes("pub def area(s: Shape, n: int) -> Option[int]:\n    return None");
  has(found, "pub", "storage.modifier");
  has(found, "area", "entity.name.function");
  has(found, "Shape", "entity.name.type");
  has(found, "int", "support.type");
  has(found, "Option", "support.type");
  has(found, "return", "keyword.control");
  has(found, "None", "constant.language");
});

test("strings end where they should", async () => {
  const found = await scopes('a = "x # \\n" + r"\\d" + b"\\xff" # c\nb = """one\ntwo"""\nreturn 1');
  has(found, "\\n", "constant.character.escape");
  has(found, "\\xff", "constant.character.escape");
  has(found, "# c", "comment.line.number-sign");
  has(found, "return", "keyword.control");
  assert.ok(!found.some(([t, s]) => t === "\\d" && s.includes("escape")));
});

test("placeholders", async () => {
  const found = await scopes('f"{{a}} {n:>5} {f({"k": 1}["k"])} end"\nreturn n');
  has(found, "{{", "constant.character.escape");
  has(found, "n", "variable.other");
  has(found, ":>5", "constant.other.format-spec");
  has(found, "1", "constant.numeric.integer");
  has(found, "end", "string.interpolated");
  has(found, "return", "keyword.control");
});

test("words that are names elsewhere", async () => {
  const found = await scopes("    select:\n    x.match = pass_ + range(1)\n    pass");
  has(found, "select", "keyword.control");
  has(found, "match", "variable.other");
  has(found, "range", "support.function.builtin");
  has(found, "pass", "keyword.control");
});

test("every example ends outside of strings", async () => {
  const dir = path.join(__dirname, "../../../examples");
  const files = fs.readdirSync(dir).filter((f) => f.endsWith(".rw"));
  assert.ok(files.length > 50);
  for (const f of files) {
    const found = await scopes(fs.readFileSync(path.join(dir, f), "utf8") + "\nzz_end");
    assert.deepEqual(found.at(-1), ["zz_end", "variable.other"], f);
    assert.ok(!found.some(([, s]) => s.startsWith("invalid")), f);
  }
});
