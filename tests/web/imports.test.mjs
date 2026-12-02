// Every named import between the web app's modules names something its module exports. A wrong name is a
// SyntaxError when the browser links the module: the whole page would not load („Diese Seite ließ sich
// nicht laden."), and no other test of a single page would notice it in time.
// Run: node --test tests/web/  (tests/test_web_shell.py runs it and skips without node).
import assert from "node:assert/strict";
import { readdirSync, readFileSync, statSync } from "node:fs";
import path from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

const WEB = fileURLToPath(new URL("../../kassensturz/web/", import.meta.url));

function files(dir) {
  return readdirSync(dir).flatMap((name) => {
    const full = path.join(dir, name);
    return statSync(full).isDirectory() ? files(full) : full.endsWith(".js") && name !== "sw.js" ? [full] : [];
  });
}

function exportsOf(file) {
  const source = readFileSync(file, "utf8");
  const names = new Set();
  for (const m of source.matchAll(/export\s+(?:async\s+)?(?:function\*?|const|let|class)\s+([A-Za-z_$][\w$]*)/g)) names.add(m[1]);
  for (const m of source.matchAll(/export\s*\{([^}]*)\}/g)) {
    for (const part of m[1].split(",")) {
      const name = part.trim().split(/\s+as\s+/).pop();
      if (name) names.add(name);
    }
  }
  return names;
}

test("every named import resolves to an export of its module", () => {
  const problems = [];
  for (const file of files(WEB)) {
    const source = readFileSync(file, "utf8");
    for (const m of source.matchAll(/^import\s*\{([^}]*)\}\s*from\s*"([^"]+)";/gm)) {
      const target = path.resolve(path.dirname(file), m[2]);
      const exported = exportsOf(target);
      for (const part of m[1].split(",")) {
        const name = part.trim().split(/\s+as\s+/)[0];
        if (name && !exported.has(name)) problems.push(`${path.relative(WEB, file)}: ${name} from ${m[2]}`);
      }
    }
  }
  assert.deepEqual(problems, []);
});

test("one import statement per line start: no statement is glued to another", () => {
  const glued = [];
  for (const file of files(WEB)) {
    readFileSync(file, "utf8").split("\n").forEach((line, i) => {
      if (/from\s+"[^"]+";\s*import\b/.test(line)) glued.push(`${path.relative(WEB, file)}:${i + 1}`);
    });
  }
  assert.deepEqual(glued, []);
});
