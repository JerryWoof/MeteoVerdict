// The simple view's rain map: ČHMÚ's radar on the home page's map, the last hour and the
// nowcast, looped. Frames and colours as the radar page's (radar-page.js), without its
// controls, motion warping and archive.
import { boundsOf, frameFolder, frameUrl, imageCoordinates, sourceUrl, timeline, clock } from "./radar.js";
import { warpBlend } from "./radar-motion.js";
import { buildLut, decodePixels } from "./radar-palette.js";

const LIVE = import.meta.env.VITE_RADAR_LIVE ?? "https://raw.githubusercontent.com/JerryWoof/MeteoVerdict/radar-live/";
const ID = "simple-radar";
const STEP_MS = 600;
const END_MS = 1800;

/** One frame as coloured pixels; null when it cannot be read. */
async function picture(url, lut) {
  const image = new Image();
  image.crossOrigin = "anonymous";
  image.src = url;
  try {
    await image.decode();
  } catch {
    return null;
  }
  const canvas = document.createElement("canvas");
  const [w, h] = [image.naturalWidth, image.naturalHeight];
  canvas.width = w;
  canvas.height = h;
  const ctx = canvas.getContext("2d", { willReadFrequently: true });
  ctx.drawImage(image, 0, 0);
  const codes = decodePixels(ctx.getImageData(0, 0, w, h).data);
  const out = ctx.createImageData(w, h);
  warpBlend(new Uint32Array(out.data.buffer), codes, null, w, h, null, 0, lut, 1);
  return out;
}

/**
 * `show(on, onTime)`: the loop on or off; `onTime({time, forecast})` for every frame shown,
 * `onTime(null)` when there is no radar.
 */
export function simpleRadar(map) {
  // a canvas source: the CSP's connect-src does not let the map fetch a data: URL
  const screen = document.createElement("canvas");
  let timer = null;
  let token = 0;

  function hide() {
    token += 1;
    clearTimeout(timer);
    if (map.getLayer(ID)) map.setLayoutProperty(ID, "visibility", "none");
  }

  async function show(on, onTime) {
    hide();
    if (!on) return;
    const mine = token;
    const base = sourceUrl("live", LIVE);
    let index = null;
    try {
      const response = await fetch(`${base}index.json`, { cache: "no-cache" });
      if (response.ok) index = await response.json();
    } catch {
      // no radar now
    }
    const lut = buildLut({});
    const frames = (await Promise.all(timeline(index ?? {}, { hours: 1 }).map(async (s) => {
      const url = frameUrl(frameFolder(s.radar, "live", base), s.forecast ? "nowcast" : "maxz", s.radar);
      const data = await picture(url, lut);
      return data ? { data, time: s.time, forecast: s.forecast } : null;
    }))).filter(Boolean);
    if (mine !== token) return;
    if (!frames.length) {
      onTime(null);
      return;
    }
    const coordinates = imageCoordinates(boundsOf(index));
    // a reader who asks for no motion sees the newest measured frame only
    const still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    let i = still ? Math.max(0, frames.findLastIndex((f) => !f.forecast)) : 0;
    const draw = () => {
      if (mine !== token) return;
      const frame = frames[i];
      const { width, height } = frame.data;
      if (screen.width !== width || screen.height !== height) Object.assign(screen, { width, height });
      screen.getContext("2d").putImageData(frame.data, 0, 0);
      if (!map.getSource(ID)) {
        map.addSource(ID, { type: "canvas", canvas: screen, coordinates, animate: false });
        map.addLayer({ id: ID, type: "raster", source: ID, paint: { "raster-fade-duration": 0, "raster-opacity": 0.85 } }, "okresy-line");
      } else {
        map.getSource(ID).setCoordinates(coordinates);
        map.setLayoutProperty(ID, "visibility", "visible");
      }
      // a still canvas is read again only between play and pause
      map.getSource(ID).play();
      map.getSource(ID).pause();
      onTime({ time: clock(frame.time), forecast: frame.forecast });
      if (still) return;
      const last = i === frames.length - 1;
      i = (i + 1) % frames.length;
      timer = setTimeout(draw, last ? END_MS : STEP_MS);
    };
    draw();
  }

  return { show };
}
