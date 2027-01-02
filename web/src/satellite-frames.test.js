import assert from "node:assert/strict";
import { test } from "node:test";

import { frameLoader, satelliteOrder } from "./satellite-frames.js";

const parse = (s) => (s === "bad" ? null : Number(s));

test("near: the frame, its neighbours; the rest nearest first, later before earlier", () => {
  const stamps = ["0", "10", "20", "30", "40", "50", "60", "70", "bad"];
  const { near, rest } = satelliteOrder(stamps, 31, parse);
  assert.deepEqual(near, ["30", "40", "20", "50"]);
  assert.deepEqual(rest, ["10", "60", "0", "70"]);
});

test("at the ends and without frames", () => {
  assert.deepEqual(satelliteOrder(["0", "10", "20", "30", "40"], 999, parse).near, ["40", "30", "20", "10"]);
  assert.deepEqual(satelliteOrder(["0", "10", "20"], -5, parse).near, ["0", "10", "20"]);
  assert.deepEqual(satelliteOrder([], 0, parse), { near: [], rest: [] });
});

function fake(parallel) {
  const started = [];
  const finish = new Map();
  const done = [];
  const loader = frameLoader({
    parallel,
    load: (url) => new Promise((resolve) => {
      started.push(url);
      finish.set(url, resolve);
    }),
    onDone: (url, ok) => done.push([url, ok]),
  });
  const end = async (url, ok = true) => {
    finish.get(url)(ok);
    await new Promise((r) => setImmediate(r));
  };
  return { loader, started, done, end };
}

test("the background loads a few at a time; a wanted image starts at once; each once", async () => {
  const { loader, started, done, end } = fake(2);
  loader.queue(["a", "b", "c", "d"]);
  assert.deepEqual(started, ["a", "b"]);
  loader.want("d");
  loader.want("a");
  assert.deepEqual(started, ["a", "b", "d"]);
  await end("a");
  assert.equal(started.length, 3); // two still loading
  await end("b");
  assert.deepEqual(started, ["a", "b", "d", "c"]);
  assert.equal(loader.ready("a"), true);
  assert.equal(loader.ready("c"), false);
  assert.deepEqual(done, [["a", true], ["b", true]]);
});

test("a new queue replaces the old one", async () => {
  const { loader, started, end } = fake(1);
  loader.queue(["a", "b", "c"]);
  loader.queue(["a", "z"]);
  await end("a");
  await end("z");
  assert.deepEqual(started, ["a", "z"]);
});

test("a failed image is remembered until retry", async () => {
  const { loader, started, end } = fake(1);
  loader.want("a");
  await end("a", false);
  assert.equal(loader.failed("a"), true);
  loader.want("a");
  assert.equal(started.length, 1);
  loader.retry();
  loader.want("a");
  assert.equal(started.length, 2);
});
