// Open data (roadmap 6.11): static JSON files per okres, built with the site
// from the data the pages already use, so anyone can fetch "their" okres:
//   api/v1/index.json             all okresy and where their files are
//   api/v1/okresy/<code>.json     forecast (hourly and by part of day) and model ranking
//   api/v1/ai/okresy/<code>.json  the same file with the MeteoVerdict AI's values (experimental)
//   api/v1/obce/<okres>/<id>.json hourly forecast and parts of day of one obec
//   api/v1/obce/index.json        every obec: okres, id, name, position
// GitHub Pages serves them with "Access-Control-Allow-Origin: *", so browsers can fetch
// them from any site.

import { records } from "./data.js";

export const VERSION = "v1";
export const SITE = "https://meteoverdict.cz";
export const DOCS = `${SITE}/data.html`;
export const LICENCE = "CC BY-SA 4.0 (https://creativecommons.org/licenses/by-sa/4.0/)";
// the scores published per okres, and which weights of the combination belong to them
// the threshold flags are ours: only ČHMÚ issues weather warnings (Act 262/2024 Sb.)
export const FLAGS = ["gust_over_threshold", "frost", "ground_frost", "heavy_rain"];
export const NOTICE =
  "Threshold flags (gust_over_threshold, frost, ground_frost, heavy_rain) are MeteoVerdict thresholds, not official ČHMÚ warnings; official warnings: https://www.chmi.cz/";

export const SCORE_VARIABLES = ["temperature_2m", "wind_speed_10m", "precipitation_daily", "precipitation_24h"];
export const HOURLY = ["temperature_2m", "precipitation", "wind_speed_10m", "cloud_cover", "sunshine_duration", "temperature_2m_lo", "temperature_2m_hi"];
// further hourly variables (all 18 of a full model forecast, and the AI's own): [name, unit, digits].
// The combination has the first five of its own (humidity, dew point, pressure, direction, gusts: hours
// by the stations' scores); the rest is the median of the best models (`reference`)
export const EXTRA_HOURLY = [
  ["relative_humidity_2m", "%", 0], ["dew_point_2m", "°C", 1], ["pressure_msl", "hPa, reduced to mean sea level", 1],
  ["wind_direction_10m", "° the wind comes from (0 north, 90 east); null in calm", 0],
  ["wind_gusts_10m", "m/s, highest gust in the hour ending at the time", 1],
  ["shortwave_radiation", "W/m², mean of the hour ending at the time", 0], ["cloud_cover_low", "%", 0],
  ["visibility", "km (up to 20)", 1], ["snowfall", "cm in the hour ending at the time", 1],
  ["snow_depth", "cm", 0], ["snow_depth_water_equivalent", "mm", 0],
  ["temperature_5cm", "°C, air 5 cm above the ground", 1], ["fog_probability", "0-1, visibility below 1 km", 2],
  ["cape", "J/kg", 0],
];
export const EXTRA_UNITS = Object.fromEntries(EXTRA_HOURLY.map(([name, unit]) => [name, unit]));
const EXTRA_DIGITS = Object.fromEntries(EXTRA_HOURLY.map(([name, , digits]) => [name, digits]));
// forecast/models/<okres>.json: the combination's own series and the models' median, in the file's units
const COMBINED_OWN = ["relative_humidity_2m", "dew_point_2m", "pressure_msl", "wind_direction_10m", "wind_gusts_10m"];
const FROM_MODELS = { shortwave_radiation: 1, cloud_cover_low: 1, visibility: 0.001, snowfall: 1, snow_depth: 100, snow_depth_water_equivalent: 1 };
const PART_FIELDS = [
  "day", "part", "tmin", "tmax", "precipitation", "rain_probability", "wind", "cloud", "sunshine", "symbol",
  "sunrise", "sunset",
  // optional (null without the rain calibration): P(>= 5 mm) in the period and its flag
  "heavy_rain_probability", "heavy_rain",
  // frost (on the night and day rows of the date a night ends; null elsewhere and in
  // older outlook files): corrected night minimum, coldest site, probability, warnings
  "night_min", "coldest_site", "coldest_min", "frost_probability", "frost", "ground_min", "ground_frost",
  // gusts (from the newest single run, corrected; null beyond its end and in older
  // outlook files): the strongest gust of the period in m/s and whether it is over the
  // threshold (gust_warning: the deprecated alias of gust_over_threshold, same value)
  "gust", "gust_over_threshold", "gust_warning",
];

const round = (v, digits) => (v == null ? null : Number(v.toFixed(digits)));

/** The parts of day of one okres from an outlook file. */
function blendParts(outlook, code) {
  return records(outlook)
    .filter((r) => r.okres === code)
    .map((r) => {
      const part = Object.fromEntries(PART_FIELDS.map((k) => [k, r[k] ?? null]));
      // outlook files from before the rename only have the old name: same value in both
      part.gust_over_threshold = r.gust_over_threshold ?? r.gust_warning ?? null;
      part.gust_warning = part.gust_over_threshold;
      return part;
    });
}

/**
 * The further hourly variables of the combination on the axis `times`: its own series
 * (`combined`) and the models' median (`reference`) of forecast/models/<okres>.json, as
 * {series: {variable: [..]}, sources: {variable: "blend" | "reference"}}.
 */
export function extraFromModels(models, times) {
  const series = {};
  const sources = {};
  if (!models?.time) return { series, sources };
  const at = new Map(models.time.map((t, i) => [Date.parse(t), i]));
  const take = (values, scale, name) => {
    if (!Array.isArray(values) || !values.some((v) => v != null)) return null;
    return times.map((t) => {
      const j = at.get(Date.parse(t));
      const v = j === undefined ? null : values[j];
      return v == null ? null : round(v * scale, EXTRA_DIGITS[name] ?? 1);
    });
  };
  for (const name of COMBINED_OWN) {
    const v = take(models.combined?.[name], 1, name);
    if (v) { series[name] = v; sources[name] = "blend"; }
  }
  for (const [name, scale] of Object.entries(FROM_MODELS)) {
    const v = take(models.reference?.[name], scale, name);
    if (v) { series[name] = v; sources[name] = "reference"; }
  }
  return { series, sources };
}

/** The JSON file of one okres. */
export function okresDoc({ okres, outlook, hourly, meta, models }) {
  const series = hourly?.okresy?.[okres.code];
  const extra = series ? extraFromModels(models, hourly.time) : { series: {}, sources: {} };
  // the same layout as the AI okres file: no deprecated alias, the origin of every field in `sources`
  const parts = blendParts(outlook, okres.code).map((part) => {
    delete part.gust_warning;
    return part;
  });
  const fields = PART_FIELDS.filter((k) => !["day", "part", "gust_warning"].includes(k));
  const sources = {
    ...Object.fromEntries(HOURLY.filter((v) => series?.[v]).map((v) => [v, "blend"])),
    ...Object.fromEntries(fields.map((k) => [k, ASTRONOMY.includes(k) ? "astronomy" : "blend"])),
    ...extra.sources,
  };
  return {
    api: `MeteoVerdict open data ${VERSION}`,
    docs: DOCS,
    licence: LICENCE,
    attribution: meta?.attribution ?? null,
    notice: NOTICE,
    okres: { code: okres.code, name: okres.name, lat: okres.lat, lon: okres.lon },
    forecast: {
      model: "blend",
      generated: hourly?.generated ?? outlook?.generated ?? null,
      method: "MeteoVerdict: all models combined into one forecast for the okres (docs/methodology.md)",
      sources,
      time_zone_of_parts: outlook?.time_zone ?? "Europe/Prague",
      units: hourly?.variables ? { ...hourly.variables, ...Object.fromEntries(Object.keys(extra.series).map((k) => [k, EXTRA_UNITS[k]])) } : null,
      hourly: series ? { time: hourly.time, ...series, ...extra.series } : null,
      parts,
    },
  };
}

/** index.json: every okres with the addresses of its files. */
export function indexDoc(okresy, meta, generated) {
  return {
    api: `MeteoVerdict open data ${VERSION}`,
    docs: DOCS,
    licence: LICENCE,
    attribution: meta?.attribution ?? null,
    notice: NOTICE,
    generated,
    files: {
      okres_json: `${SITE}/api/${VERSION}/okresy/{code}.json`,
      ai_okres_json: `${SITE}/api/${VERSION}/ai/okresy/{code}.json`,
      obec_json: `${SITE}/api/${VERSION}/obce/{okres}/{id}.json`,
      ai_obec_json: `${SITE}/api/${VERSION}/ai/obce/{okres}/{id}.json`,
      obce_index: `${SITE}/api/${VERSION}/obce/index.json`,
    },
    okresy: okresy.map((o) => ({
      code: o.code,
      name: o.name,
      lat: o.lat,
      lon: o.lon,
      json: `${SITE}/api/${VERSION}/okresy/${o.code}.json`,
    })),
  };
}

// ---------------------------------------------------------------------------------------
// AI okres files: the same file as the combined forecast's, with the MeteoVerdict AI's values

export const AI_METHOD =
  "MeteoVerdict AI (experimental, unverified): hourly temperature and wind, and by part of day temperature, wind, gusts, cloud, sunshine, symbol, precipitation, rain probability and heavy rain. The hourly precipitation, cloud and sunshine are the combined forecast's hour-to-hour shape fitted to the AI's value of each part of day; the 80 % range of the temperature is the combined forecast's width around the AI's temperature; a part the AI has no row for is the combined forecast's";
/** The method when the AI file has its own hourly rain, cloud, sunshine and range. */
export const AI_METHOD_HOURLY =
  "MeteoVerdict AI (experimental, unverified): hourly temperature, wind, precipitation, cloud and sunshine, and by part of day temperature, wind, gusts, cloud, sunshine, symbol, precipitation, rain probability and heavy rain. The hourly precipitation, cloud and sunshine are the AI's own hourly values, consistent with its value of each part of day (sums of precipitation and sunshine, mean cloud); the 80 % range of the temperature comes from the AI's own past errors (the combined forecast's method). Hours the AI has no value for keep the combined forecast's shape fitted to the AI's parts; a part the AI has no row for is the combined forecast's";
const AI_HOURLY = ["temperature_2m", "wind_speed_10m"];
// the AI's own hourly series in newer files, already consistent with its parts
const AI_OWN_HOURLY = ["precipitation", "cloud_cover", "sunshine_duration"];
const AI_RANGE = ["temperature_2m_lo", "temperature_2m_hi"];
const PART_OF_HOURLY = { precipitation: "precipitation", cloud_cover: "cloud", sunshine_duration: "sunshine" };
const ASTRONOMY = ["sunrise", "sunset"];

const AI_PARTS = ["night", "morning", "afternoon", "evening"];

/**
 * The AI forecasts precipitation, cloud and sunshine by part of day only. The hourly series are
 * the combined forecast's hour-to-hour shape fitted to the AI's value of each part: precipitation
 * scaled so the hours add up to the part's mm (spread evenly where the shape is dry), cloud
 * shifted to the part's mean, sunshine scaled to the part's hours (at most 3600 s an hour).
 * A part the AI has no value for keeps the combined forecast's hours. A variable whose hours of
 * the part all came from the AI's own hourly series (`own[variable][i]` true) is left as it is:
 * the engine already made them agree with the part. Changes `h` in place.
 */
function fitHourlyToParts(h, parts, own = {}) {
  const ms = h.time.map((t) => Date.parse(t));
  const start = ms.map((m) => local(m)); // hour starting at the time (cloud)
  const ending = ms.map((m) => local(m - 60e3)); // hour ending at the time (precipitation, sunshine)
  for (const part of parts) {
    if (!AI_PARTS.includes(part.part)) continue;
    const [a, b] = PART_HOURS[part.part];
    const idx = (hs) => ms.flatMap((_, i) => (hs[i].day === part.day && hs[i].hour >= a && hs[i].hour < b ? [i] : []));
    const ofEnding = idx(ending), ofStart = idx(start);
    // all the clock hours of the part: the night of a clock change has 5 (March) or 7 (October)
    const hours = partHourCount(part.day, a, b);
    const full = (ix) => ix.length === hours;
    const mine = (v, ix) => ix.length > 0 && own[v] && ix.every((i) => own[v][i]);
    if (mine("precipitation", ofEnding) && mine("cloud_cover", ofStart) && mine("sunshine_duration", ofEnding)) continue;
    if (!mine("precipitation", ofEnding) && part.precipitation != null && h.precipitation && full(ofEnding) && ofEnding.every((i) => h.precipitation[i] != null)) {
      const sum = ofEnding.reduce((x, i) => x + h.precipitation[i], 0);
      for (const i of ofEnding) h.precipitation[i] = round(sum > 0 ? (h.precipitation[i] * part.precipitation) / sum : part.precipitation / ofEnding.length, 2);
    }
    if (!mine("cloud_cover", ofStart) && part.cloud != null && h.cloud_cover && full(ofStart) && ofStart.every((i) => h.cloud_cover[i] != null)) {
      // shifted until the mean holds (hours clipped at 0 or 100 leave the rest to move)
      let v = ofStart.map((i) => h.cloud_cover[i]);
      for (let k = 0; k < 30; k++) {
        const shift = part.cloud - v.reduce((x, y) => x + y, 0) / v.length;
        if (Math.abs(shift) < 0.01) break;
        v = v.map((x) => Math.min(100, Math.max(0, x + shift)));
      }
      ofStart.forEach((i, k) => { h.cloud_cover[i] = round(v[k], 1); });
    }
    if (!mine("sunshine_duration", ofEnding) && part.sunshine != null && h.sunshine_duration && full(ofEnding) && ofEnding.every((i) => h.sunshine_duration[i] != null)) {
      const sum = ofEnding.reduce((x, i) => x + h.sunshine_duration[i], 0);
      for (const i of ofEnding) h.sunshine_duration[i] = sum > 0 ? Math.min(3600, Math.round((h.sunshine_duration[i] * part.sunshine * 3600) / sum)) : 0;
    }
  }
}

/**
 * The AI file of one okres, or null where the AI has no hourly series for it. Hourly:
 * the combined series with temperature and wind replaced by the AI's where it has a value
 * for the same hour (the 80 % range of the temperature is null on those hours: it belongs
 * to the combined forecast). Parts: the AI outlook's row (every field it has a value for,
 * including precipitation, cloud, sunshine, symbol, gusts and rain) for each day and part; a
 * field the AI has no value for, or a part it has no row for, keeps the combined forecast's.
 */
export function aiOkresDoc({ okres, outlook, hourly, aiForecast, aiOutlook, meta }) {
  const extraSources = aiForecast?.extra?.sources ?? {};
  const series = hourly?.okresy?.[okres.code];
  const ai = aiForecast?.okresy?.[okres.code];
  if (!series || !ai?.time) return null;
  const at = new Map(ai.time.map((t, i) => [t, i]));
  const h = { time: hourly.time, ...Object.fromEntries(Object.entries(series).map(([k, v]) => [k, [...v]])) };
  // which hours of each series came from the AI (hourly.time indices)
  const used = {};
  for (const v of [...AI_HOURLY, ...AI_OWN_HOURLY, ...AI_RANGE]) {
    const values = ai[v]?.ai;
    used[v] = new Array(hourly.time.length).fill(false);
    if (!values || !h[v]) continue;
    hourly.time.forEach((t, i) => {
      const j = at.get(t);
      const x = j === undefined ? null : values[j];
      if (x == null) return;
      if (AI_RANGE.includes(v) && !used.temperature_2m[i]) return;
      h[v][i] = x;
      used[v][i] = true;
    });
  }
  // the AI's further variables on the same axis: its own (`ai`) where its file says so, else the reference
  const extraUsed = {};
  for (const [name] of EXTRA_HOURLY) {
    const pair = ai[name];
    if (!pair || typeof pair !== "object") continue;
    const kind = extraSources[name] === "ai" ? "ai" : "reference";
    const values = pair[kind];
    if (!Array.isArray(values) || !values.some((v) => v != null)) continue;
    h[name] = hourly.time.map((t) => {
      const j = at.get(t);
      const v = j === undefined ? null : values[j];
      return v == null ? null : round(v, EXTRA_DIGITS[name] ?? 1);
    });
    extraUsed[name] = kind === "ai" ? "ai" : "reference";
  }
  const usedTemperature = used.temperature_2m;
  const ownHourly = AI_OWN_HOURLY.some((v) => used[v].some(Boolean));
  const ownRange = used.temperature_2m_lo.some(Boolean) && used.temperature_2m_hi.some(Boolean);
  // the 80 % range elsewhere: the combined forecast's width around the AI's temperature
  const blendT = series.temperature_2m;
  if (h.temperature_2m_lo && h.temperature_2m_hi) {
    const [lo, hi] = [series.temperature_2m_lo, series.temperature_2m_hi];
    hourly.time.forEach((_, i) => {
      if (used.temperature_2m_lo[i] && used.temperature_2m_hi[i]) return;
      if (!usedTemperature[i] || blendT[i] == null || lo[i] == null || hi[i] == null) return;
      h.temperature_2m_lo[i] = round(h.temperature_2m[i] - (blendT[i] - lo[i]), 1);
      h.temperature_2m_hi[i] = round(h.temperature_2m[i] + (hi[i] - blendT[i]), 1);
    });
  }
  const aiRows = new Map(records(aiOutlook).filter((r) => r.okres === okres.code).map((r) => [`${r.day}|${r.part}`, r]));
  const fields = PART_FIELDS.filter((k) => !["day", "part", "gust_warning"].includes(k));
  const fromAi = new Set(Object.entries(aiOutlook?.sources ?? {}).filter(([, v]) => v === "ai").map(([k]) => k));
  for (const row of aiRows.values()) for (const k of row.ai ?? []) fromAi.add(k);
  const parts = blendParts(outlook, okres.code).map((part) => {
    const row = aiRows.get(`${part.day}|${part.part}`);
    if (row) for (const k of fields) if (row[k] != null && !ASTRONOMY.includes(k)) part[k] = row[k];
    delete part.gust_warning;
    return part;
  });
  fitHourlyToParts(h, parts, used);
  // an hourly series is the AI's with its own hours or with the AI's value of a part fitted into it
  const aiHourly = (v) => AI_HOURLY.includes(v) || (ownRange && AI_RANGE.includes(v))
    || (AI_OWN_HOURLY.includes(v) && (used[v].some(Boolean) || fromAi.has(PART_OF_HOURLY[v])));
  const sources = {
    ...Object.fromEntries(HOURLY.map((v) => [v, aiHourly(v) ? "ai" : "blend"])),
    ...Object.fromEntries(fields.map((k) => [k, ASTRONOMY.includes(k) ? "astronomy" : fromAi.has(k) ? "ai" : "blend"])),
  };
  return {
    api: `MeteoVerdict open data ${VERSION}`,
    docs: DOCS,
    licence: LICENCE,
    attribution: meta?.attribution ?? null,
    notice: NOTICE,
    okres: { code: okres.code, name: okres.name, lat: okres.lat, lon: okres.lon },
    forecast: {
      model: "ai",
      generated: hourly?.generated ?? outlook?.generated ?? null,
      ai_issued: aiForecast.issued ?? null,
      method: ownHourly ? AI_METHOD_HOURLY : AI_METHOD,
      sources: { ...sources, ...extraUsed },
      time_zone_of_parts: outlook?.time_zone ?? "Europe/Prague",
      units: hourly?.variables ? { ...hourly.variables, ...Object.fromEntries(Object.keys(extraUsed).map((k) => [k, EXTRA_UNITS[k]])) } : null,
      hourly: h,
      parts,
    },
  };
}

// ---------------------------------------------------------------------------------------
// Obec files: the combined forecast of one obec on the hourly axis of its okres

const HOUR = 3600e3;
const ZONE = "Europe/Prague";
// part of day → [first, last+1] local hour; the whole day is 0–24
const PART_HOURS = { night: [0, 6], morning: [6, 12], afternoon: [12, 18], evening: [18, 24], day: [0, 24] };
// hours a part needs (a part 4, a whole day 18), as in outlook.json
const MIN_HOURS = { night: 4, morning: 4, afternoon: 4, evening: 4, day: 18 };
const parts_fmt = new Intl.DateTimeFormat("en-CA", { timeZone: ZONE, hourCycle: "h23", year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit" });
const OBEC_ATTRIBUTION_EXTRA = " Obec elevation: Copernicus DEM GLO-90 (© DLR e.V. 2010-2014 and © Airbus Defence and Space GmbH 2014-2018, provided under COPERNICUS by the European Union and ESA).";

/** Local (Prague) date and hour of an instant in ms. */
function local(ms) {
  const p = Object.fromEntries(parts_fmt.formatToParts(ms).map((x) => [x.type, x.value]));
  return { day: `${p.year}-${p.month}-${p.day}`, hour: Number(p.hour) };
}

/** How many hours of the local `day` start at a clock hour from `a` to before `b`. */
export function partHourCount(day, a, b) {
  const midnight = Date.parse(`${day}T00:00Z`);
  let n = 0;
  // Prague is 1 or 2 h ahead of UTC: the day starts at 22 or 23 UTC the evening before
  for (let ms = midnight - 3 * HOUR; ms < midnight + 24 * HOUR; ms += HOUR) {
    const at = local(ms);
    if (at.day === day && at.hour >= a && at.hour < b) n++;
  }
  return n;
}

/** URL part of an obec: lowercase ASCII, other runs "-". */
export function slug(name) {
  const s = String(name ?? "")
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "");
  return s || "obec";
}

/** Ids of the places of one okres: the slug, "-2", "-3" … on duplicates (largest first). */
export function obecIds(places) {
  const order = places.map((p, i) => i).sort((a, b) => (places[b].population ?? 0) - (places[a].population ?? 0) || a - b);
  const used = new Set();
  const ids = new Array(places.length);
  for (const i of order) {
    const base = slug(places[i].name);
    let id = base;
    for (let n = 2; used.has(id); n++) id = `${base}-${n}`;
    used.add(id);
    ids[i] = id;
  }
  return ids;
}

/**
 * One variable of an obec on the okres axis. An hour the obec has: its value. Between
 * two of its hours at most 3 h apart (`interpolate`): the straight line. Otherwise the
 * okres value plus the mean difference obec minus okres. Where the okres has no value:
 * null. Returns [values, offset].
 */
function onAxis(times, okres, sample, { interpolate, offset: useOffset, floor, digits }) {
  const own = times.map((ms, i) => (okres[i] == null ? undefined : sample.get(ms)));
  let sum = 0, n = 0;
  times.forEach((ms, i) => {
    const v = sample.get(ms);
    if (v != null && okres[i] != null) { sum += v - okres[i]; n++; }
  });
  const offset = useOffset && n ? sum / n : 0;
  const known = [...sample.entries()].filter(([, v]) => v != null).sort((a, b) => a[0] - b[0]);
  const values = times.map((ms, i) => {
    if (okres[i] == null) return null;
    let v = own[i];
    if (v == null && interpolate) {
      // last known at or before, first known after (binary search)
      let lo = 0, hi = known.length;
      while (lo < hi) { const mid = (lo + hi) >> 1; if (known[mid][0] < ms) lo = mid + 1; else hi = mid; }
      const prev = known[lo - 1], next = known[lo];
      if (prev && next && next[0] - prev[0] <= 3 * HOUR) v = prev[1] + ((next[1] - prev[1]) * (ms - prev[0])) / (next[0] - prev[0]);
    }
    if (v == null) v = okres[i] + offset;
    if (floor != null) v = Math.max(floor, v);
    return round(v, digits);
  });
  return [values, offset];
}

// what the obec has no value of its own for: the okres's value, as it is in the okres file
const OKRES_HOURLY = ["cloud_cover", "sunshine_duration"];
// the obec's own further series (the obce files since the combination's humidity, dew point, pressure,
// direction and gusts); the okres's value where the obec has none, as for temperature
const OBEC_EXTRA = [
  ["relative_humidity_2m", { interpolate: true, offset: true, digits: 0 }],
  ["dew_point_2m", { interpolate: true, offset: true, digits: 1 }],
  ["pressure_msl", { interpolate: true, offset: true, digits: 1 }],
  ["wind_direction_10m", { interpolate: false, offset: false, digits: 0 }],
  ["wind_gusts_10m", { interpolate: true, offset: true, floor: 0, digits: 1 }],
];
const OKRES_PART_FIELDS = ["rain_probability", "cloud", "sunshine", "symbol", "sunrise", "sunset", "heavy_rain_probability", "heavy_rain", "coldest_site", "coldest_min", "frost_probability", "gust", "gust_over_threshold"];

/** Hourly series and parts of day of one place on the axis of an okres file. */
export function obecForecast(place, times, okresHourly, okresParts) {
  const stamp = (t) => Date.parse(t); // "2026-10-20T12:00Z" and "2026-10-20T12:00+00:00"
  const sampleOf = (v) => new Map(place.times.map((t, i) => [stamp(t), place[v]?.[i] ?? null]));
  const ms = times.map(stamp);
  const [temperature_2m, tOffset] = onAxis(ms, okresHourly.temperature_2m, sampleOf("temperature_2m"), { interpolate: true, offset: true, digits: 1 });
  const [wind_speed_10m] = onAxis(ms, okresHourly.wind_speed_10m, sampleOf("wind_speed_10m"), { interpolate: true, offset: true, floor: 0, digits: 1 });
  // precipitation is the amount in the hour ending at the time, hourly in the obec file:
  // the obec's own value, the okres's where it has none
  const [precipitation] = onAxis(ms, okresHourly.precipitation, sampleOf("precipitation"), { interpolate: false, offset: false, digits: 2 });
  const hours = ms.map((m) => local(m)); // hour starting at the time (temperature, wind)
  const ending = ms.map((m) => local(m - 60e3)); // hour ending at the time (precipitation)
  const diff = temperature_2m.map((v, i) => (v == null || okresHourly.temperature_2m[i] == null ? null : v - okresHourly.temperature_2m[i]));
  // the night a date ends (18–06 UTC), as for the frost fields of the okres file
  const nightDiff = (day) => {
    const end = Date.parse(`${day}T06:00Z`);
    const d = ms.map((m, i) => (m >= end - 12 * HOUR && m < end ? diff[i] : null)).filter((x) => x != null);
    return d.length ? d.reduce((a, b) => a + b, 0) / d.length : null;
  };
  const parts = okresParts.map((row) => {
    const [a, b] = PART_HOURS[row.part] ?? [0, 24];
    const inside = (h) => h.day === row.day && h.hour >= a && h.hour < b;
    const T = [], W = [], P = [];
    ms.forEach((_, i) => {
      if (inside(hours[i]) && temperature_2m[i] != null) { T.push(temperature_2m[i]); W.push(wind_speed_10m[i]); }
      if (inside(ending[i]) && precipitation[i] != null) P.push(precipitation[i]);
    });
    const enough = T.length >= (MIN_HOURS[row.part] ?? 4);
    const out = {
      day: row.day,
      part: row.part,
      tmin: enough && row.tmin != null ? Math.min(...T) : null,
      tmax: enough && row.tmax != null ? Math.max(...T) : null,
      precipitation: enough && row.precipitation != null ? round(P.reduce((x, y) => x + y, 0), 1) : null,
      wind: enough && row.wind != null ? Math.max(...W) : null,
    };
    for (const k of OKRES_PART_FIELDS) if (row[k] != null) out[k] = row[k]; // like the frost fields: missing where the okres row has none
    const dn = row.night_min != null || row.ground_min != null ? nightDiff(row.day) : null;
    if (row.night_min != null && dn != null) { out.night_min = round(row.night_min + dn, 1); out.frost = out.night_min <= 1; }
    if (row.ground_min != null && dn != null) { out.ground_min = round(row.ground_min + dn, 1); out.ground_frost = out.ground_min <= 0; }
    return out; // night_min, frost, ground_min, ground_frost only on the rows that have them
  });
  const hourly = { start: times[0], step_hours: 1, hours: times.length, temperature_2m, precipitation, wind_speed_10m };
  for (const [name, options] of OBEC_EXTRA) {
    if (!place[name] || !okresHourly[name]) continue;
    const [values] = onAxis(ms, okresHourly[name], sampleOf(name), options);
    if (name === "relative_humidity_2m") values.forEach((v, i) => { if (v != null) values[i] = Math.min(100, Math.max(0, v)); });
    hourly[name] = values;
  }
  for (const k of OKRES_HOURLY) if (okresHourly[k]) hourly[k] = [...okresHourly[k]];
  // the chance of a wet hour (>= 0.1 mm) at the obec itself, percent, for the hour ending at the time: only where the obec file has it
  if (place.precipitation_probability) {
    const wet = sampleOf("precipitation_probability");
    hourly.precipitation_probability = ms.map((m) => wet.get(m) ?? null);
  }
  return { hourly, parts, temperature_offset: tOffset };
}

/** The files of the obce of one okres: [{id, doc}] (docs/open-data.md). */
export function obceDocs({ okresDoc: doc, obceFile, meta }) {
  const h = doc?.forecast?.hourly;
  if (!h || !obceFile?.places?.length) return [];
  const ids = obecIds(obceFile.places);
  return obceFile.places.map((place, i) => {
    const f = obecForecast({ ...place, times: obceFile.times }, h.time, h, doc.forecast.parts);
    return {
      id: ids[i],
      doc: {
        api: `MeteoVerdict open data ${VERSION}`,
        docs: DOCS,
        licence: LICENCE,
        attribution: `${meta?.attribution ?? ""}${OBEC_ATTRIBUTION_EXTRA}`.trim(),
        notice: NOTICE,
        obec: { id: ids[i], name: place.name, okres: doc.okres.code, lat: place.lat, lon: place.lon, elevation: place.elevation ?? null },
        generated: obceFile.generated ?? null,
        sources: { okres: [...OKRES_HOURLY, ...OKRES_PART_FIELDS], obec: "all other fields" },
        // the model of each further hourly series: the AI's file has them from the AI (see its `sources`), the combination's from the combination
        ...(doc.forecast.sources ? { hourly_sources: Object.fromEntries(OBEC_EXTRA.filter(([n]) => f.hourly[n]).map(([n]) => [n, doc.forecast.sources[n] ?? "blend"])) } : {}),
        hourly: f.hourly,
        parts: f.parts,
      },
    };
  });
}

/**
 * The first `n` hours of an okres file (`forecast.hourly`) or an obec file (`hourly`, its axis
 * `start` + i hours) as JSON text, one series per line: the Data page's preview.
 */
export function hourlyPreview(doc, n = 6) {
  const h = doc?.forecast?.hourly ?? doc?.hourly;
  if (!h) return "";
  let time = h.time;
  if (!Array.isArray(time) && h.start) {
    const start = Date.parse(h.start);
    time = Array.from({ length: Math.min(n, h.hours ?? 0) }, (_, i) => new Date(start + i * 3600e3).toISOString().slice(0, 16) + "Z");
  }
  if (!Array.isArray(time) || !time.length) return "";
  const rows = [["time", time], ...HOURLY.filter((v) => Array.isArray(h[v])).map((v) => [v, h[v]])];
  return `"hourly": {\n${rows.map(([k, a]) => `  ${JSON.stringify(k)}: ${JSON.stringify(a.slice(0, n))}`).join(",\n")},\n  …\n}`;
}

/**
 * The whole file as JSON text with every property, for the Data page's example: the long
 * arrays (hours, parts of day, ranked models) show their first `n` items (the fullest one of the first for
 * lists of objects) and then `…`, so the file's structure is complete but short.
 */
export function docPreview(doc, n = 3) {
  if (doc == null) return "";
  const text = (v, depth) => {
    const pad = "  ".repeat(depth + 1);
    const end = "  ".repeat(depth);
    if (Array.isArray(v)) {
      if (!v.length) return "[]";
      if (v.every((x) => x === null || typeof x !== "object")) {
        return `[${v.slice(0, n).map((x) => JSON.stringify(x)).join(",")}${v.length > n ? ",…" : ""}]`;
      }
      // the item with the most values filled in among the first ones (the sample shows what the fields hold)
      const filled = (x) => (x && typeof x === "object" ? Object.values(x).filter((y) => y !== null).length : 0);
      const best = v.slice(0, 12).reduce((a, x) => (filled(x) > filled(a) ? x : a), v[0]);
      const shown = [pad + text(best, depth + 1)];
      return `[\n${shown.join(",\n")}${v.length > 1 ? `,\n${pad}…` : ""}\n${end}]`;
    }
    if (v !== null && typeof v === "object") {
      const keys = Object.keys(v);
      if (!keys.length) return "{}";
      return `{\n${keys.map((k) => `${pad}${JSON.stringify(k)}: ${text(v[k], depth + 1)}`).join(",\n")}\n${end}}`;
    }
    return JSON.stringify(v);
  };
  return text(doc, 0);
}

/** api/v1/obce/index.json: every obec as [okres, id, name, lat, lon]. */
export function obceIndexDoc(rows, generated) {
  return {
    api: `MeteoVerdict open data ${VERSION}`,
    licence: LICENCE,
    generated,
    url: `${SITE}/api/${VERSION}/obce/{okres}/{id}.json`,
    obce: rows,
  };
}

/** The code of the Data page's curl, Python and JavaScript tabs for one file's address. */
export function snippet(kind, url) {
  if (kind === "curl") return `curl -s ${url}`;
  if (kind === "python") {
    return `import json, urllib.request

url = "${url}"
okres = json.load(urllib.request.urlopen(url))
hourly = okres["forecast"]["hourly"]
for time, temp in zip(hourly["time"][:6], hourly["temperature_2m"][:6]):
    print(time, temp, "°C")`;
  }
  return `const url = "${url}";
const okres = await (await fetch(url)).json();
const day = okres.forecast.parts.find((p) => p.part === "day");
console.log(\`\${day.day}: \${day.tmin} to \${day.tmax} °C\`);`;
}
