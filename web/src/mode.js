// Simple or detailed view: one remembered choice for the whole site, the
// "Podrobně" button next to the language switch. Simple is a subset of the detailed page:
// the same forecast and numbers, fewer controls, columns and charts. The mode is on <html>
// (data-mode="simple" | "full") before the first paint, so style.css hides what the simple
// view leaves out without a flash.
//
// A link with ?view=simple or ?view=full shows that view in this tab only (sessionStorage)
// and never overwrites the reader's own choice. A first visit starts simple; a browser that
// already holds one of the site's settings (an earlier reader) starts detailed.

export const MODE_KEY = "meteoverdict.mode";
export const MODE_LINK_KEY = "meteoverdict.mode.link";
export const MODE_PARAM = "view";
// settings only an earlier visit can have written (i18n.js, theme.js, radar-page.js, heatmap-page.js)
export const EARLIER_KEYS = ["meteoverdict.language", "meteoverdict.theme", "heat-options", "radar.filter", "radar.speed2", "radar.satOpacity"];

/** The inline <head> script (scripts/prerender-i18n.mjs). */
export const MODE_HEAD_SCRIPT = `<script>(function(){var m,q,v=function(x){return x==="simple"||x==="full"?x:null};`
  + `try{m=v(localStorage.getItem("${MODE_KEY}"));`
  + `if(!m){m=${JSON.stringify(EARLIER_KEYS)}.some(function(k){return localStorage.getItem(k)!==null})?"full":"simple";localStorage.setItem("${MODE_KEY}",m)}}catch(e){}`
  + `try{q=v(new URLSearchParams(location.search).get("${MODE_PARAM}"));if(q)sessionStorage.setItem("${MODE_LINK_KEY}",q);`
  + `m=v(sessionStorage.getItem("${MODE_LINK_KEY}"))||m}catch(e){m=q||m}`
  + `document.documentElement.dataset.mode=m||"simple"})()</script>`;

/** The button, prerendered between the language switch and the colour theme button. */
export const MODE_BUTTON = `<button id="mode" class="modebtn" type="button" aria-pressed="false" data-i18n="mode.button" data-i18n-aria="mode.label">Podrobně</button>`;

const listeners = [];

export function isSimple() {
  return globalThis.document?.documentElement.dataset.mode === "simple";
}

/** cb(simple) after every switch, for what CSS alone cannot change. */
export function onModeChange(cb) {
  listeners.push(cb);
}

/** The reader's own choice: stored, and it ends a link's view. */
export function setMode(mode) {
  try {
    localStorage.setItem(MODE_KEY, mode);
    sessionStorage.removeItem(MODE_LINK_KEY);
  } catch {
    // private mode: the choice lasts for this page only
  }
  // or a reload would bring the link's view back
  const url = new URL(window.location.href);
  if (url.searchParams.has(MODE_PARAM)) {
    url.searchParams.delete(MODE_PARAM);
    window.history.replaceState(window.history.state, "", url);
  }
  document.documentElement.dataset.mode = mode;
  show();
  for (const cb of listeners) cb(mode === "simple");
}

function show() {
  document.getElementById("mode")?.setAttribute("aria-pressed", String(!isSimple()));
}

export function setUpMode() {
  show();
  document.getElementById("mode")?.addEventListener("click", () => setMode(isSimple() ? "full" : "simple"));
}
