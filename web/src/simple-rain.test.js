import assert from "node:assert/strict";
import { test } from "node:test";

import { rainLevel, rainOutlook, rainSymbol } from "./simple-rain.js";
import { leaveFor, simpleHomeFor } from "./tv.js";

const HOUR = 3600000;
const hours = (...mm) => mm.map((v, i) => ({ end: (i + 1) * HOUR, mm: v, chance: v ? 60 + i : 0, temperature: 5 }));

test("rain sentence: dry, a coming spell, an ending spell, rain all the time", () => {
  assert.deepEqual(rainOutlook(hours(0, 0, 0)), { kind: "dry" });
  assert.deepEqual(rainOutlook(hours(0, 0, 1, 1)), { kind: "from", at: 2 * HOUR, snow: false, chance: 63 });
  // one dry hour does not end a spell, two do
  assert.deepEqual(rainOutlook(hours(1, 0, 1, 0, 0, 1)), { kind: "until", at: 3 * HOUR, snow: false, chance: 62 });
  assert.equal(rainOutlook(hours(1, 1, 1)).kind, "all");
});

test("rain sentence: snow when it is freezing", () => {
  assert.equal(rainOutlook([{ end: HOUR, mm: 1, chance: null, temperature: -2 }]).snow, true);
});

test("the detail page's simple view goes home without bouncing back", () => {
  assert.equal(simpleHomeFor("#CZ0642"), "./?okres=CZ0642");
  assert.equal(simpleHomeFor("#CZ020A/Obec"), "./?okres=CZ020A");
  assert.equal(simpleHomeFor(""), "./");
  // a bare okres hash on the home page leaves for the detail: that was the loop
  assert.equal(leaveFor(new URL(simpleHomeFor("#CZ0642"), "https://example.test/").hash), null);
});

test("the words and the symbol of a day never disagree", () => {
  const wet = ["showers", "rain", "sleet", "snow"];
  for (const mm of [null, 0, 0.2, 0.3, 1.9, 2, 30]) {
    for (const chance of [null, 0, 39, 40, 100]) {
      for (const symbol of [null, "clear", "partly", "cloudy", ...wet]) {
        for (const cloud of [null, 10, 90]) {
          const level = rainLevel(mm, chance);
          const icon = rainSymbol(symbol, level, cloud, 5);
          const what = JSON.stringify({ mm, chance, symbol, cloud, level, icon });
          assert.equal(wet.includes(icon), level !== "none", what);
        }
      }
    }
  }
  assert.equal(rainSymbol("cloudy", "light", 90, -3), "snow");
});
