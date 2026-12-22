import assert from "node:assert/strict";
import { test } from "node:test";

import { temp100mFormat } from "./ai-temp100m.js";
import { noNegativeZero } from "./num.js";
import { labelFor } from "./tv.js";

const text = (v, digits) => noNegativeZero(v, digits).toLocaleString("en", { minimumFractionDigits: digits, maximumFractionDigits: digits });

test("a value that rounds to zero has no minus sign", () => {
  for (const v of [-0, -0.3, -0.4999, 0.2]) assert.equal(text(v, 0), "0");
  assert.equal(text(-0.04, 1), "0.0");
});

test("values that do not round to zero are kept", () => {
  assert.equal(text(-0.5, 0), "-1");
  assert.equal(text(-0.06, 1), "-0.1");
  assert.equal(text(-3.2, 0), "-3");
});

test("the map label and the heatmap temperature show no -0", () => {
  assert.equal(labelFor({ tmax: -0.3, tmin: -0.3 }, "temperature", "day"), "0°");
  assert.equal(temp100mFormat(-0.04, "en"), "0.0 °C");
});
