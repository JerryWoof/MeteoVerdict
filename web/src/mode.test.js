import assert from "node:assert/strict";
import test from "node:test";
import vm from "node:vm";

import { MODE_HEAD_SCRIPT, MODE_KEY, MODE_LINK_KEY } from "./mode.js";

const code = MODE_HEAD_SCRIPT.replace(/^<script>|<\/script>$/g, "");

function storage(entries = {}) {
  const map = new Map(Object.entries(entries));
  return {
    getItem: (k) => map.get(k) ?? null,
    setItem: (k, v) => map.set(k, String(v)),
    map,
  };
}

function load({ local = {}, session = {}, search = "" } = {}) {
  const context = {
    localStorage: storage(local),
    sessionStorage: storage(session),
    location: { search },
    URLSearchParams,
    document: { documentElement: { dataset: {} } },
  };
  vm.runInNewContext(code, context);
  return { mode: context.document.documentElement.dataset.mode, ...context };
}

test("a first visit starts simple and keeps it", () => {
  const first = load();
  assert.equal(first.mode, "simple");
  assert.equal(first.localStorage.map.get(MODE_KEY), "simple");
});

test("an earlier reader (any stored setting) starts detailed", () => {
  for (const local of [{ "meteoverdict.language": "en" }, { "meteoverdict.theme": "dark" }, { "heat-options": "{}" }, { "radar.speed2": "4" }]) {
    assert.equal(load({ local }).mode, "full", JSON.stringify(local));
  }
});

test("the stored choice wins over the earlier settings", () => {
  assert.equal(load({ local: { [MODE_KEY]: "simple", "meteoverdict.theme": "dark" } }).mode, "simple");
});

test("?view= shows that view in the tab only, the stored choice stays", () => {
  const linked = load({ local: { [MODE_KEY]: "simple" }, search: "?view=full" });
  assert.equal(linked.mode, "full");
  assert.equal(linked.localStorage.map.get(MODE_KEY), "simple");
  assert.equal(linked.sessionStorage.map.get(MODE_LINK_KEY), "full");
  // the next page of the same tab
  assert.equal(load({ local: { [MODE_KEY]: "simple" }, session: { [MODE_LINK_KEY]: "full" } }).mode, "full");
});

test("nonsense in the link or the storage is ignored", () => {
  assert.equal(load({ search: "?view=pro" }).mode, "simple");
  assert.equal(load({ local: { [MODE_KEY]: "pro" } }).mode, "simple");
});
