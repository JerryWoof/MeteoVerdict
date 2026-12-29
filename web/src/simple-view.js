// The simple view's own screen: one place, now, the next parts of the day and
// the next days, in words a visitor reads at a glance. It replaces the whole content of the
// forecast pages (the map, the tables and the charts are the detailed view's). The data are
// our combination's (it has every day; MeteoVerdict AI ends sooner), the obec's own values.
import placesUrl from "./data/obce.json?url";
import { nearestPlace, okresOf, OUTSIDE_KM } from "./home-place.js";
import { iconCanvas } from "./icons.js";
import { ICON as LOCATE_ICON } from "./locate-control.js";
import { isSimple, onModeChange, setMode } from "./mode.js";
import { modelSymbol } from "./models.js";
import { nearestObec, obcePartRows } from "./obce-map.js";
import { obceFor } from "./obce-test.js";
import { placeSearch } from "./place-search.js";
import { placesLoader } from "./places.js";
import { compass } from "./radar-extras.js";
import { seatName, seatOkres } from "./seats.js";
import { feelsLike, gustAhead } from "./simple-facts.js";
import { WET_MM, rainLevel, rainOutlook, rainSymbol } from "./simple-rain.js";
import { forecastStale } from "./status.js";
import { GUST_THRESHOLD, chmiNotice, dayLabel, iconName, parseOutlook, rowFor, simpleHomeFor, sunFor, today } from "./tv.js";

const PLACE_KEY = "meteoverdict.place";
const HOUR = 3600000;
const HOURS_AHEAD = 24;
const DAY_PARTS = ["night", "morning", "afternoon", "evening"];
const PRAGUE = { name: "Praha", okres: "Hlavní město Praha", lat: 50.0875, lon: 14.4213 };

function element(tag, text, className) {
  const e = document.createElement(tag);
  if (text != null) e.textContent = text;
  if (className) e.className = className;
  return e;
}

async function getJson(url) {
  try {
    const response = await fetch(url);
    return response.ok ? await response.json() : null;
  } catch {
    return null;
  }
}

/** The place kept from the last search (only in this browser). */
function storedPlace() {
  try {
    const place = JSON.parse(localStorage.getItem(PLACE_KEY));
    return place?.name && Number.isFinite(place.lat) ? place : null;
  } catch {
    return null;
  }
}

function storePlace({ name, okres, lat, lon }) {
  try {
    localStorage.setItem(PLACE_KEY, JSON.stringify({ name, okres, lat, lon }));
  } catch {
    // fine without
  }
}

/**
 * `map` (the home page only): {day(day, part), place(place)} of the page's map, which the
 * simple view keeps; returns {okres(code, obec), at(point)} for a tap on it. A page without a
 * map sends the simple view to the home page.
 */
export function setUpSimpleView(t, map = null) {
  const root = document.getElementById("simple");
  if (!root) return null;
  const after = document.getElementById("simple-after");
  const language = document.documentElement.lang;
  const loadPlaces = placesLoader(placesUrl);
  let data = null; // the combination's outlook (tv.js parseOutlook)
  let place = null;
  let token = 0;
  let searching = false;
  let note = "";

  root.dataset.loading = t("simple.loading");

  async function load() {
    return parseOutlook(await getJson("data/scores/outlook.json"));
  }

  /** The okres's town (or the named obec of it) as a place; null when there is none. */
  async function placeOfOkres(code, obec) {
    const okres = data.okresy.find((o) => o.code === seatOkres(code));
    if (!okres) return null;
    const wanted = obec ?? seatName(okres.code, okres.name);
    return (await loadPlaces()).find((p) => p.name === wanted && okresOf(p, [okres])) ?? null;
  }

  /** The place of a link ("?okres=CZ0423", "#…/CZ0423/Obec"), else the stored one. */
  async function startPlace() {
    const url = new URL(window.location.href);
    const asked = url.searchParams.get("okres");
    if (asked) {
      // once: a reload keeps the place picked since
      url.searchParams.delete("okres");
      window.history.replaceState(window.history.state, "", url);
      const found = await placeOfOkres(asked);
      if (found) {
        storePlace(found);
        return found;
      }
    }
    const segments = decodeURIComponent(window.location.hash.slice(1)).split("/");
    const at = segments.findIndex((s) => /^CZ\w{4}$/.test(s));
    const linked = at >= 0 ? await placeOfOkres(segments[at], segments[at + 1]) : null;
    return linked ?? storedPlace() ?? PRAGUE;
  }

  /** "day|part" → the values of the place's obec, with its okres's sky. */
  async function rowsOfPlace() {
    const okres = okresOf(place, data.okresy);
    if (!okres) return null;
    const doc = await obceFor(okres.code, getJson);
    const obec = nearestObec(doc, place.lat, place.lon);
    const own = obec ? obcePartRows(doc).get(obec.name) : null;
    // the symbol says what the words say (simple-rain.js)
    const agreed = (row, cloud) => ({
      ...row,
      symbol: rainSymbol(row.symbol, rainLevel(row.precipitation, row.chance), cloud, (row.tmin + row.tmax) / 2),
    });
    const rowOf = (day, part) => {
      const sky = rowFor(data, okres.code, day, part);
      const row = own?.get(`${day}|${part}`);
      if (!row) return sky ? agreed({ ...sky, chance: chanceOf(sky) }, sky.cloud) : undefined;
      const symbol = sky?.cloud != null
        ? modelSymbol(sky.cloud, row.precipitation, (row.tmin + row.tmax) / 2) ?? sky.symbol
        : sky?.symbol;
      return agreed({ ...row, symbol, chance: row.wet_hour_max ?? chanceOf(sky), ...sunFor(data, okres.code, day) }, sky?.cloud);
    };
    const seat = seatName(okres.code, data.okresy.find((o) => o.code === okres.code)?.name ?? okres.name);
    return { code: okres.code, isSeat: place.name === seat, rowOf, skyOf: (day, part) => rowFor(data, okres.code, day, part), hours: hoursOf(doc, obec, okres.code) };
  }

  const chanceOf = (sky) => (sky?.rain_probability != null ? sky.rain_probability * 100 : null);
  const prague = (ms, options) => new Intl.DateTimeFormat("en-GB", { timeZone: "Europe/Prague", ...options }).format(ms);

  /** The obec's hours from the current one on, with a symbol each. */
  function hoursOf(doc, obec, code) {
    if (!obec) return [];
    const now = Date.now();
    const hours = [];
    doc.times.forEach((time, i) => {
      const end = Date.parse(time);
      const temperature = obec.temperature_2m[i];
      if (end <= now || hours.length >= HOURS_AHEAD || temperature == null) return;
      const day = today(end - HOUR);
      const hour = Number(prague(end - HOUR, { hour: "2-digit", hourCycle: "h23" }));
      const sky = rowFor(data, code, day, DAY_PARTS[Math.floor(hour / 6)]);
      const mm = obec.precipitation[i] ?? 0;
      const symbol = mm >= WET_MM
        ? (temperature <= 0.5 ? "snow" : "rain")
        : (sky?.cloud != null ? modelSymbol(sky.cloud, 0, temperature) : null) ?? "cloudy";
      const sun = sunFor(data, code, day);
      const clockNow = `${String(hour).padStart(2, "0")}:30`;
      const dark = sun ? clockNow < sun.sunrise || clockNow > sun.sunset : false;
      hours.push({
        end, hour, temperature, mm, symbol, dark,
        chance: obec.precipitation_probability?.[i] ?? chanceOf(sky),
        wind: obec.wind_speed_10m?.[i] ?? null,
        gust: obec.wind_gusts_10m?.[i] ?? null,
        direction: obec.wind_direction_10m?.[i] ?? null,
        humidity: obec.relative_humidity_2m?.[i] ?? null,
      });
    });
    return hours;
  }

  const degrees = (v) => `${Math.round(v)}°`;
  const sky = (row) => (row.symbol ? t(`symbol.${row.symbol}`) : "");
  const icon = (row, part, size) => iconCanvas(row.symbol ? iconName(row.symbol, part, row) : "", size, sky(row));

  /** "Bez srážek", "Možné srážky", "Slabé srážky", …; the chance beside all but dry. */
  function rain(row) {
    const chance = row.chance ?? null;
    const key = rainLevel(row.precipitation, chance);
    if (key === "none") return t("simple.rain.none");
    const water = row.precipitation >= WET_MM ? ` ${millimetres(row.precipitation)}` : "";
    const with_ = chance != null ? ` (${Math.round(chance)} %)` : "";
    return `${t(`simple.rain.${key}`)}${water}${with_}`;
  }
  const wind = (row) => (row.gust != null && row.gust >= GUST_THRESHOLD ? t("simple.gust", { value: Math.round(row.gust) }) : "");

  const millimetres = (v) => `${v.toLocaleString(language === "cs" ? "cs-CZ" : "en-GB", { maximumFractionDigits: 1 })} mm`;
  const speed = (v) => `${Math.round(v)} m/s`;
  const fromWhere = (deg) => (deg == null ? "" : t("simple.from", { dir: t(`simple.dir.${compass(deg)}`) }));

  /** The other numbers of now and today: label and value, two to a line. */
  function facts(current, whole, skyOf, rowOf, day) {
    const list = element("dl", null, "simple-facts");
    const add = (label, value) => {
      const item = element("div");
      item.append(element("dt", t(label)), element("dd", value || "–"));
      list.append(item);
    };
    const feels = feelsLike(current.temperature, current.humidity, current.wind);
    add("simple.feels", feels != null && degrees(feels));
    add("simple.humidity", current.humidity != null && `${Math.round(current.humidity)} %`);
    add("simple.windNow", current.wind != null && [speed(current.wind), fromWhere(current.direction)].filter(Boolean).join(" "));
    add("simple.gusts", current.gust != null && speed(current.gust));
    add("simple.total", whole?.precipitation != null && millimetres(whole.precipitation));
    // the coming night is the next day's
    const next = data.days.find((d) => d > day);
    const night = next && rowOf(next, "night");
    add("simple.tonight", night && degrees(night.tmin));
    const sun = skyOf(day, "day");
    // "7:47", as the hours are written
    add("simple.sunrise", sun?.sunrise?.replace(/^0/, ""));
    add("simple.sunset", sun?.sunset);
    return list;
  }

  /** One line of the table of days: name, symbol, temperatures, rain, wind. */
  function line(tag, label, sub, row, part, temps) {
    const e = element(tag, null, "simple-line");
    const name = element("span", null, "simple-name");
    name.append(element("span", label));
    if (sub) name.append(element("small", sub));
    const degreesCell = element("span", null, "simple-temps");
    degreesCell.append(...temps);
    const water = element("span", null, "simple-water");
    const wet = rainLevel(row.precipitation, row.chance) !== "none";
    const amount = wet && row.precipitation != null;
    water.append(element("span", amount ? millimetres(row.precipitation) : "–", amount ? "" : "simple-dry"));
    if (wet && row.chance != null) water.append(element("small", `${Math.round(row.chance)} %`));
    // red as the warning lines: a gust over our threshold that day
    const air = element("span", row.wind != null ? speed(row.wind) : "–", wind(row) ? "simple-air simple-strong" : "simple-air");
    e.append(name, icon(row, part, 28), degreesCell, water, air);
    e.setAttribute("aria-label", [label, sky(row), ...temps.map((x) => x.textContent), rain(row), wind(row) || (row.wind != null ? `${t("simple.windNoun")} ${speed(row.wind)}` : "")].filter(Boolean).join(", "));
    return e;
  }

  /** A day of the table; a tap opens its four parts, in the same columns. */
  function dayItem(d, r, rowOf) {
    const li = element("li");
    const details = element("details");
    const date = new Intl.DateTimeFormat(language === "cs" ? "cs-CZ" : "en-GB", { day: "numeric", month: language === "cs" ? "numeric" : "short", timeZone: "UTC" }).format(Date.parse(d));
    const summary = line("summary", dayName(d), date, r, "day", [element("strong", degrees(r.tmax)), element("small", degrees(r.tmin))]);
    const list = element("ol", null, "simple-dayparts");
    for (const part of DAY_PARTS) {
      const row = rowOf(d, part);
      if (row) list.append(line("li", t(`part.${part}`), "", row, part, [element("strong", degrees(part === "night" ? row.tmin : row.tmax))]));
    }
    details.append(summary, list);
    li.append(details);
    return li;
  }

  function daysHead() {
    const head = element("div", null, "simple-line simple-head");
    head.setAttribute("aria-hidden", "true");
    head.append(element("span"), element("span"), element("span", t("simple.colTemp")), element("span", t("simple.colRain")), element("span", t("simple.windNoun")));
    return head;
  }

  const partName = (part) => (part === "night" ? t("simple.night") : t(`part.${part}`).toLowerCase());

  function dayName(day) {
    const label = dayLabel(day, today(Date.now()), language);
    return label.key ? t(label.key) : label.name;
  }

  /** "Déšť asi do 15 h (šance 80 %)": the next 24 hours in one sentence. */
  function rainSentence(hours) {
    const out = rainOutlook(hours);
    if (out.kind === "dry") return t("simple.next.dry");
    const what = t(out.snow ? "simple.next.snow" : "simple.next.rain");
    const at = out.at == null ? "" : `${today(out.at) === today(Date.now()) ? "" : `${t("day.tomorrow").toLowerCase()} `}${Number(prague(out.at, { hour: "2-digit", hourCycle: "h23" }))}`;
    const chance = out.chance != null ? ` (${t("simple.chance", { value: out.chance })})` : "";
    return `${t(`simple.next.${out.kind}`, { what, at })}${chance}`;
  }

  function choose(next, { keep = true } = {}) {
    place = next;
    searching = false;
    note = "";
    if (keep) storePlace(next);
    render();
  }

  // a position is not stored for good: only the obec picked by name is
  function locate() {
    note = t("radar.point.locating");
    render();
    navigator.geolocation?.getCurrentPosition(
      async ({ coords }) => {
        const found = nearestPlace(await loadPlaces(), coords.latitude, coords.longitude, OUTSIDE_KM);
        if (found) choose(found, { keep: false });
        else {
          note = t("locate.outside");
          render();
        }
      },
      (error) => {
        note = t(error.code === 1 ? "locate.denied" : "locate.unavailable");
        render();
      },
      { timeout: 15000, maximumAge: 600000 },
    );
  }

  function placeHead() {
    const head = element("div", null, "simple-place");
    const title = element("h1");
    const change = element("button", `${place.name} ▾`);
    change.type = "button";
    change.title = t("simple.change");
    change.setAttribute("aria-expanded", String(searching));
    change.addEventListener("click", () => {
      searching = !searching;
      render();
      root.querySelector("#simple-search")?.focus();
    });
    title.append(change);
    const here = element("button", null, "simple-here");
    here.innerHTML = LOCATE_ICON;
    here.type = "button";
    here.title = t("simple.here");
    here.setAttribute("aria-label", t("simple.here"));
    here.addEventListener("click", locate);
    head.append(title, here);
    return head;
  }

  function search() {
    const box = placeSearch({ t, load: loadPlaces, choose });
    // the detailed view's search (hidden) has the same ids
    const input = box.querySelector("input");
    input.id = "simple-search";
    box.querySelector("label").htmlFor = input.id;
    return box;
  }

  async function render() {
    if (!isSimple()) return;
    // a page without a map (the detail): the simple view is the home page's
    if (!map) {
      window.location.replace(simpleHomeFor(window.location.hash));
      return;
    }
    const mine = ++token;
    const of = await rowsOfPlace();
    if (mine !== token) return;
    const parts = [placeHead(), ...(searching ? [search()] : [])];
    if (note) parts.push(element("p", note, "simple-note"));
    const current = of?.hours[0];
    if (!current) {
      root.replaceChildren(...parts, element("p", t("tv.none")));
      return;
    }
    const { rowOf, skyOf, hours } = of;
    const day = today(Date.now());
    const whole = rowOf(day, "day");

    const now = element("section", null, "simple-now");
    const words = element("p", null, "simple-words");
    words.append(element("span", sky(current)));
    if (whole) words.append(element("small", t("simple.range", { low: degrees(whole.tmin), high: degrees(whole.tmax) })));
    now.append(icon(current, "day", 56), element("span", degrees(current.temperature), "simple-temp"), words);

    const sentence = element("p", rainSentence(hours), "simple-rain");
    const gusty = [day, ...data.days.filter((d) => d > day)].map((d) => rowOf(d, "day")).filter(Boolean);

    const strip = element("ol", null, "simple-hours");
    strip.setAttribute("aria-label", t("simple.hours"));
    strip.tabIndex = 0;
    hours.forEach((h, i) => {
      const li = element("li");
      li.append(element("span", i === 0 ? t("simple.now") : language === "cs" ? `${h.hour} h` : `${h.hour}:00`), icon(h, "day", 30), element("strong", degrees(h.temperature)));
      // an empty line when dry: the hours stay level
      li.append(element("small", h.mm >= WET_MM ? millimetres(h.mm) : "\u00a0", "simple-mm"));
      if (h.wind != null) li.append(element("small", speed(h.wind)));
      strip.append(li);
    });

    // the same hours as the strip and the wind tile (now), with the hour of the peak
    const peak = gustAhead(hours, day, (h) => today(h.end - HOUR));
    const gustLine = peak && peak.gust >= GUST_THRESHOLD
      ? t(peak === current ? "simple.gustNow" : "simple.gustAt", { value: Math.round(peak.gust), hour: language === "cs" ? `${peak.hour} h` : `${peak.hour}:00` })
      : "";
    const nextDay = data.days.find((d) => d > day);
    const cold = nextDay ? skyOf(nextDay, "day") : null;
    const frost = cold?.frost ? t("simple.frost") : cold?.ground_frost ? t("simple.groundFrost") : "";
    const warnings_ = [gustLine, skyOf(day, "day")?.heavy_rain ? t("simple.heavy") : "", frost].filter(Boolean);
    root.replaceChildren(...parts, now, sentence, ...warnings_.map((w) => element("p", w, "simple-warn")), strip, facts(current, whole, skyOf, rowOf, day));
    // the town's own marker then says what the page says
    map.place(place, of.isSeat ? { code: of.code, rowOf } : null);

    const list = element("ul", null, "simple-days");
    for (const d of data.days.filter((x) => x > day).slice(0, 6)) {
      const r = rowOf(d, "day");
      if (r) list.append(dayItem(d, r, rowOf));
    }
    const source = element("p", t("simple.source"), "simple-source");
    const generated = data.generated ? new Date(data.generated) : null;
    if (generated && !Number.isNaN(generated.getTime())) {
      source.append(` ${t("tv.updated", { time: new Intl.DateTimeFormat(language === "cs" ? "cs-CZ" : "en-GB", { dateStyle: "medium", timeStyle: "short", timeZone: "Europe/Prague" }).format(generated) })}`);
      if (forecastStale(data.generated)) source.append(" · ", element("span", t("status.stale"), "stale"));
    }
    after.replaceChildren(daysHead(), list, source, warnings(warnings_.length > 0 || gusty.some((r) => wind(r))));
  }

  // --- above the map: today's and tomorrow's weather, or the radar ---------------------
  let layer = "weather";
  let shownDay = 0; // 0 today, 1 tomorrow

  function showMap() {
    const days = data.days.filter((d) => d >= today(Date.now()));
    const day = days[Math.min(shownDay, days.length - 1)];
    // the whole day: its high at each town, as the lines below say
    map.day(day, "day");
  }

  function mapControls() {
    const bar = element("div", null, "simple-mapbar");
    const stamp = element("p", null, "simple-radartime");
    stamp.setAttribute("aria-live", "off");
    const legend = element("p", null, "simple-legend");
    legend.append(element("span", t("simple.weak")), element("i"), element("span", t("simple.strong")));
    const toggle = (label, pressed, choose) => {
      const button = element("button", label, "simple-button");
      button.type = "button";
      button.setAttribute("aria-pressed", String(pressed()));
      button.pressed = pressed;
      button.addEventListener("click", () => {
        choose();
        update();
      });
      return button;
    };
    const layers = element("span", null, "simple-group");
    layers.append(
      toggle(t("simple.weather"), () => layer === "weather", () => (layer = "weather")),
      toggle(t("simple.radar"), () => layer === "radar", () => (layer = "radar")),
    );
    const days = element("span", null, "simple-group");
    days.append(
      toggle(t("day.today"), () => shownDay === 0, () => (shownDay = 0)),
      toggle(t("day.tomorrow"), () => shownDay === 1, () => (shownDay = 1)),
    );
    const update = () => {
      for (const b of bar.querySelectorAll("button")) b.setAttribute("aria-pressed", String(b.pressed()));
      days.hidden = layer === "radar";
      legend.hidden = stamp.hidden = layer !== "radar";
      stamp.textContent = layer === "radar" ? "…" : "";
      if (layer === "weather") showMap();
      map.radar(layer === "radar", (frame) => {
        stamp.textContent = frame ? t(frame.forecast ? "simple.nowcast" : "simple.measured", { time: frame.time }) : t("simple.noRadar");
      });
    };
    bar.append(layers, days, stamp, legend);
    update();
    return bar;
  }

  /** CHMI's warnings; "ours is not one of them" only beside a red line of our own. */
  function warnings(ours) {
    const notice = chmiNotice(t);
    if (!ours) notice.firstChild.remove();
    return notice;
  }

  let started = false;
  async function start() {
    if (started || !isSimple()) return;
    started = true;
    data = await load();
    place = await startPlace();
    if (map) document.getElementById("simple-mapbar").replaceChildren(mapControls());
    render();
  }
  onModeChange((simple) => {
    if (!simple) {
      map?.radar(false);
      return;
    }
    if (!started) {
      start();
      return;
    }
    if (map) document.getElementById("simple-mapbar").replaceChildren(mapControls());
    render();
  });
  start();
  function tapped(found) {
    if (!found) return;
    choose(found);
    window.scrollTo({ top: 0, behavior: "smooth" });
  }
  return {
    /** A town's marker or an obec's label. */
    async okres(code, obec) {
      if (data) tapped(await placeOfOkres(code, obec));
    },
    /** Anywhere else on the map: the obec nearest to the point. */
    async at({ lat, lng }) {
      if (data) tapped(nearestPlace(await loadPlaces(), lat, lng));
    },
  };
}
