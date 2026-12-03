// Node tests for the round-4 helpers in kassensturz/web/lib/format.js (PH-08).
// Run: node --test tests/web/  (tests/test_web_shell.py runs them and skips without node).
import assert from "node:assert/strict";
import { test } from "node:test";

const { periodLabel, rangeEnds, sentence } = await import("../../kassensturz/web/lib/format.js");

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

test("rangeEnds() names both years across the year end, like periodLabel (V4-web-05)", () => {
  const [from, to] = rangeEnds("2025-12-24", "2026-01-26").map((t) => t.replace(/\u00a0/g, " "));
  assert.equal(`vom ${from} bis ${to}`, "vom 24. Dez. 2025 bis 26. Jan. 2026");
  const year = new Date().getFullYear();  // the current year carries no year at all (dateShortDE)
  const same = rangeEnds(`${year}-02-27`, `${year}-03-26`).map((t) => t.replace(/\u00a0/g, " "));
  assert.equal(`vom ${same[0]} bis ${same[1]}`, "vom 27. Feb. bis 26. März");
});
