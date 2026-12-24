import assert from "node:assert/strict";
import test from "node:test";
import { feelsLike, gustAhead } from "./simple-facts.js";

test("wind makes it feel colder, damp heat warmer", () => {
  assert.equal(Math.round(feelsLike(8, 87, 4.5)), 4);
  assert.ok(feelsLike(8, 87, 9) < feelsLike(8, 87, 1));
  assert.ok(feelsLike(30, 70, 1) > 30);
});

test("no feels-like without all three values", () => {
  assert.equal(feelsLike(8, null, 3), null);
  assert.equal(feelsLike(8, 80, undefined), null);
});

test("the gust warning speaks of the hours still to come today", () => {
  // the file's hours start at the current one: this morning's 14 m/s is already gone
  const hours = [
    { day: "d1", hour: 11, gust: 13 },
    { day: "d1", hour: 15, gust: 13.4 },
    { day: "d2", hour: 2, gust: 20 },
  ];
  assert.equal(gustAhead(hours, "d1", (h) => h.day), hours[1]);
  assert.equal(gustAhead(hours.slice(0, 1), "d1", (h) => h.day), hours[0]);
  assert.equal(gustAhead([], "d1", (h) => h.day), null);
  assert.equal(gustAhead([{ day: "d1", gust: null }], "d1", (h) => h.day), null);
});
