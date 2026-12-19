import assert from "node:assert/strict";
import test from "node:test";
import { landingScannerCopy } from "../src/lib/landing-scanner-copy.ts";

test("states the configured delay clearly in Arabic and English", () => {
  for (const isAr of [true, false]) {
    const result = landingScannerCopy(isAr, 15);
    assert.match(result.accessNote, /15/);
    assert.doesNotMatch(result.label, /today|اليوم|النهاردة/i);
    assert.match(landingScannerCopy(isAr, 21).accessNote, /21/);
  }
});

test("does not imply a particular delay or today's picks when config is unavailable", () => {
  for (const value of [undefined, null, {}, 0, -2, 3.5, "15"]) {
    assert.doesNotMatch(landingScannerCopy(false, value).accessNote, /\d/);
    assert.match(landingScannerCopy(false, value).accessNote, /aren’t live/);
  }
});

test("gives distinct loading and unavailable statuses, not placeholder statistics", () => {
  const result = landingScannerCopy(false, null);
  assert.match(result.similarityLoading, /Loading/);
  assert.match(result.similarityUnavailable, /aren’t available/);
  assert.notEqual(result.similarityLoading, result.similarityUnavailable);
  assert.doesNotMatch(result.similarityUnavailable, /\d|%/);
});
