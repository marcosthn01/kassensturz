// Node tests for the round-4 helpers in kassensturz/web/lib/format.js (PH-08).
// Run: node --test tests/web/  (tests/test_web_shell.py runs them and skips without node).
import assert from "node:assert/strict";
import { test } from "node:test";

const { periodLabel, sentence } = await import("../../kassensturz/web/lib/format.js");

test("sentence() ends a sentence once, also after an abbreviated date", () => {
  assert.equal(sentence("bis 23. Dez."), "bis 23. Dez.");
  assert.equal(sentence("am 4. Sept."), "am 4. Sept.");
  assert.equal(sentence("bis heute"), "bis heute.");
  assert.equal(sentence("  Stand 1.234 €  "), "Stand 1.234 €.");
  assert.equal(sentence(""), "");
  assert.equal(sentence(null), "");
});

test("a range ending in an abbreviated month never reads „Dez..“", () => {
  const range = periodLabel("2026-11-27", "2026-12-23");
  assert.ok(range.endsWith("Dez."), range);
  assert.ok(!sentence(range).endsWith(".."), sentence(range));
  assert.ok(!`${sentence(`Rein und raus pro Gehaltsmonat, ${range}`)} Zusammen`.includes(".."));
});
