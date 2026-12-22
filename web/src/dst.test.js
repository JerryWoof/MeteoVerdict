// The days the Prague clock changes: 28 March 2027 has 23 hours (02:00 does not exist),
// 25 October 2026 and 31 October 2027 have 25 (02:00 happens twice).
import assert from "node:assert/strict";
import { test } from "node:test";

import { aiOkresDoc, partHourCount } from "./api.js";
import { dailySummary, localTime, nightBands } from "./forecast.js";
import { localPeriod, modelPeriods, parseModels } from "./models.js";
import { obcePartRows } from "./obce-map.js";
import { pragueDayWindow } from "./radar.js";

const HOUR = 3600e3;
// day → [hours of the day, hours of its night 00:00-06:00]
const DAYS = { "2027-03-28": [23, 5], "2026-10-25": [25, 7], "2027-10-31": [25, 7], "2026-10-24": [24, 6] };

// every UTC hour (ms) of a local day; `ending`: the ends of the hours instead of their starts
const hoursOf = (day, ending = false) => {
  const { from, to } = pragueDayWindow(day);
  return Array.from({ length: (to - from) / HOUR }, (_, i) => from + (i + (ending ? 1 : 0)) * HOUR);
};
const iso = (ms) => `${new Date(ms).toISOString().slice(0, 16)}Z`;

test("the days and their parts have their clock hours", () => {
  for (const [day, [total, night]] of Object.entries(DAYS)) {
    assert.equal(hoursOf(day).length, total, day);
    assert.equal(partHourCount(day, 0, 6), night, day);
    assert.deepEqual([6, 12, 18].map((a) => partHourCount(day, a, a + 6)), [6, 6, 6], day);
    assert.equal(partHourCount(day, 0, 24), total, day);
    assert.equal(hoursOf(day).filter((ms) => localPeriod(ms).part === "night").length, night, day);
  }
});

test("a daily summary takes all hours of a 23 or 25 hour day", () => {
  for (const [day, [total]] of Object.entries(DAYS)) {
    const times = hoursOf(day);
    const series = { temperature_2m: times.map((_, i) => i), precipitation: times.map(() => 1) };
    const [got] = dailySummary(times, series);
    assert.deepEqual([got.day, got.tmin, got.tmax, got.precipitation], [day, 0, total - 1, total]);
  }
});

test("sunrise and sunset are placed at the right moment, the night shading covers the change", () => {
  assert.equal(iso(localTime("2027-03-28", "05:49")), "2027-03-28T03:49Z");
  assert.equal(iso(localTime("2026-10-25", "06:42")), "2026-10-25T05:42Z");
  const sun = () => ({ sunrise: "06:00", sunset: "18:00" });
  const nights = nightBands(sun, Date.parse("2027-03-27T12:00Z"), Date.parse("2027-03-28T12:00Z"));
  assert.equal((nights[0].end - nights[0].start) / HOUR, 11); // 18:00 CET to 06:00 CEST
});

test("a model's night and day sum every hour", () => {
  for (const [day, [total, night]] of Object.entries(DAYS)) {
    const times = [...hoursOf(day), hoursOf(day).at(-1) + HOUR];
    const flat = times.map(() => 1);
    const parsed = parseModels({ time: times.map(iso), models: { m: { temperature_2m: flat, precipitation: flat } } });
    const periods = modelPeriods(parsed, "m");
    assert.equal(periods.get(`${day}|night`).precipitation, night, day);
    assert.equal(periods.get(`${day}|day`).precipitation, total, day);
  }
});

test("the villages' night and day sum every hour", () => {
  for (const [day, [total, night]] of Object.entries(DAYS)) {
    const times = [...hoursOf(day), hoursOf(day).at(-1) + HOUR];
    const flat = times.map(() => 1);
    const doc = { times: times.map(iso), places: [{ name: "A", temperature_2m: flat, wind_speed_10m: flat, precipitation: flat }] };
    const rows = obcePartRows(doc).get("A");
    assert.equal(rows.get(`${day}|night`).precipitation, night, day);
    assert.equal(rows.get(`${day}|day`).precipitation, total, day);
  }
});

test("the AI's hourly rain, cloud and sunshine are fitted on the 5 and 7 hour nights", () => {
  for (const [day, [, night]] of Object.entries(DAYS)) {
    // every hour of the day, and the one after it for the sum of the last
    const ms = [...hoursOf(day), hoursOf(day).at(-1) + HOUR];
    const time = ms.map(iso);
    const okres = { code: "CZ0201", name: "Benešov", slug: "benesov", lat: 49.8, lon: 14.7 };
    const flat = (v) => time.map(() => v);
    const hourly = { time, generated: "x", variables: {}, okresy: { CZ0201: {
      temperature_2m: flat(10), wind_speed_10m: flat(2), precipitation: flat(1), cloud_cover: flat(50),
      sunshine_duration: flat(0), temperature_2m_lo: flat(8), temperature_2m_hi: flat(12),
    } } };
    const columns = ["okres", "day", "part", "precipitation", "cloud", "sunshine"];
    const aiOutlook = { columns, rows: [["CZ0201", day, "night", 3 * night, 80, 0]] };
    const outlook = { generated: "x", time_zone: "Europe/Prague", columns, rows: [["CZ0201", day, "night", night, 50, 0]] };
    const aiForecast = { issued: "x", okresy: { CZ0201: { time, temperature_2m: { ai: flat(10) }, wind_speed_10m: { ai: flat(2) } } } };
    const { forecast: f } = aiOkresDoc({ okres, outlook, hourly, aiForecast, aiOutlook, meta: {} });
    const fitted = f.hourly.precipitation.filter((v) => v === 3);
    assert.equal(fitted.length, night, day);
    assert.equal(f.hourly.cloud_cover.filter((v) => v === 80).length, night, day);
  }
});
