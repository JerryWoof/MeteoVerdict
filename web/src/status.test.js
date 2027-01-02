import assert from "node:assert/strict";
import { test } from "node:test";

import { translator } from "./i18n.js";
import { forecastStale, heatStatus, statusText } from "./status.js";

const t = translator("en");

test("no scores yet", () => {
  assert.match(statusText(null, t), /No scores yet/);
  assert.match(statusText({ generated: "2026-10-12T05:30:00+00:00" }, t), /No scores yet/);
});

test("scores and update date", () => {
  const meta = { generated: "2026-10-12T05:30:00+00:00", as_of: "2026-10-11" };
  assert.equal(statusText(meta, t), "Scores up to 11 Oct 2026 · updated 12 Oct 2026");
  assert.equal(statusText(meta, translator("cs")), "Skóre do 11. 10. 2026 · aktualizováno 12. 10. 2026");
});

test("heatmap status: generation time in Prague, days of the map, stale after 30 h", () => {
  const generated = Date.parse("2026-10-22T07:02:07Z"); // 09:02 in Prague (CEST)
  const hours = [{ time: Date.parse("2026-10-21T21:00Z") }, { time: Date.parse("2026-10-26T20:00Z") }];
  const index = { generated, hours };
  const now = generated + 12 * 3600e3;
  assert.deepEqual(heatStatus(index, translator("cs"), "cs", now), {
    text: "Vygenerováno: 22. 10. 2026 09:02 · mapa na 21.–\u206026. 10.",
    stale: false,
  });
  assert.deepEqual(heatStatus(index, translator("en"), "en", now), {
    text: "Generated: 22 Oct 2026, 09:02 · map for 21–26 Oct",
    stale: false,
  });
  const old = heatStatus(index, translator("cs"), "cs", generated + 31 * 3600e3);
  assert.equal(old.stale, true);
  assert.equal(old.text, "Vygenerováno: 22. 10. 2026 09:02 · mapa na 21.–\u206026. 10. · starší data");
  assert.deepEqual(heatStatus(null, t, "en"), { text: "", stale: false });
  const across = { generated, hours: [{ time: Date.parse("2026-10-30T22:00Z") }, { time: Date.parse("2026-11-02T22:00Z") }] };
  assert.equal(heatStatus(across, translator("cs"), "cs", now).text, "Vygenerováno: 22. 10. 2026 09:02 · mapa na 30. 10.–\u20602. 11.");
});

test("forecast issue time: old after 8 h", () => {
  const now = Date.parse("2026-12-29T20:15:00+00:00");
  assert.equal(forecastStale("2026-12-29T12:15+00:00", now), false); // exactly 8 h
  assert.equal(forecastStale("2026-12-29T12:14+00:00", now), true);
  assert.equal(forecastStale("2026-12-29T18:15+00:00", now), false);
  assert.equal(forecastStale(null, now), false);
  assert.equal(forecastStale("?", now), false);
});
