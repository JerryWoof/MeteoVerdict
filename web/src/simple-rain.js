// The simple view's rain: its one sentence, from the hours ahead of one place, and the
// words and symbol of a day.
import { modelSymbol } from "./models.js";

export const WET_MM = 0.1; // an hour with at least this much is wet
const HOUR = 3600000;

/**
 * `hours`: [{end (ms), mm, chance (0–100 or null), temperature}] in order, each covering
 * the hour before `end`. → {kind: "dry"} | {kind: "until"|"from"|"all", at (ms), snow, chance}
 * A spell ends at the first two dry hours in a row.
 */
export function rainOutlook(hours) {
  const wet = (h) => h != null && (h.mm ?? 0) >= WET_MM;
  const first = hours.findIndex(wet);
  if (first < 0) return { kind: "dry" };
  let after = first + 1;
  while (after < hours.length && (wet(hours[after]) || wet(hours[after + 1]))) after += 1;
  const spell = hours.slice(first, after);
  const chances = spell.map((h) => h.chance).filter((c) => c != null);
  const facts = {
    snow: (hours[first].temperature ?? 10) <= 0.5,
    chance: chances.length ? Math.round(Math.max(...chances)) : null,
  };
  if (first > 0) return { kind: "from", at: hours[first].end - HOUR, ...facts };
  if (after >= hours.length) return { kind: "all", ...facts };
  return { kind: "until", at: hours[after - 1].end, ...facts };
}

// --- a day's or a part's rain: the words and the symbol from one decision -------------

export const DRY_MM = 0.3; // a day or a part with less is not rainy
export const MAYBE_CHANCE = 40; // … but with this chance (%) it may rain

/** "none" | "maybe" | "light" | "some" | "heavy", from the amount (mm) and chance (%). */
export function rainLevel(mm, chance) {
  if ((mm ?? 0) < DRY_MM) return chance >= MAYBE_CHANCE ? "maybe" : "none";
  return mm < 2 ? "light" : mm < 10 ? "some" : "heavy";
}

const WET_SYMBOLS = ["showers", "rain", "sleet", "snow"];

/**
 * The symbol that says the same as `level`: a dry one for "none", showers for "maybe",
 * rain, sleet or snow from "light" on. `symbol` is the forecast's own, `cloud` (%) its cloud.
 */
export function rainSymbol(symbol, level, cloud, temperature) {
  if (level === "maybe") return "showers";
  if (level !== "none") {
    if (symbol === "snow" || symbol === "sleet" || symbol === "rain") return symbol;
    return temperature != null && temperature <= 0.5 ? "snow" : "rain";
  }
  if (symbol && !WET_SYMBOLS.includes(symbol)) return symbol;
  if (cloud != null) return modelSymbol(cloud, 0, temperature);
  return symbol === "showers" ? "partly" : "cloudy";
}
