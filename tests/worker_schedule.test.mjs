import test from "node:test";
import assert from "node:assert/strict";
import worker, { startDailyPins } from "../worker/src/index.js";

const env = { GITHUB_REPO: "o/r", GITHUB_REF: "main", GITHUB_DISPATCH_TOKEN: "t", TELEGRAM_BOT_TOKEN: "b", TELEGRAM_CHAT_ID: "7" };
const now = new Date("2026-12-17T07:30:00Z");
const noWait = async () => {};

function mock({ sent = "2026-12-16", runs = [], dispatch = [204] }) {
  const calls = { dispatch: [], telegram: [] };
  let n = 0;
  globalThis.fetch = async (url, o = {}) => {
    if (url.includes("api.telegram.org")) { calls.telegram.push(JSON.parse(o.body)); return new Response("{}"); }
    if (url.includes("last_sent.txt")) return sent === null ? new Response("no", { status: 500 }) : new Response(sent + "\n");
    if (url.includes("/runs?")) return Response.json({ workflow_runs: runs.map((status) => ({ status })) });
    calls.dispatch.push(url);
    const s = dispatch[Math.min(n++, dispatch.length - 1)];
    if (s === "down") throw new Error("down");
    return new Response(s === 204 ? null : "x", { status: s });
  };
  return calls;
}

test("starts pins.yml once, quietly", async () => {
  const c = mock({ runs: ["completed"] });
  assert.equal(await startDailyPins(env, now, noWait), "started");
  assert.equal(c.dispatch.length, 1);
  assert.match(c.dispatch[0], /workflows\/pins\.yml\/dispatches$/);
  assert.equal(c.telegram.length, 0);
});
test("does nothing if today's pins were sent", async () => {
  const c = mock({ sent: "2026-12-17" });
  assert.equal(await startDailyPins(env, now, noWait), "already sent");
  assert.equal(c.dispatch.length, 0);
});
test("does nothing while a run is going", async () => {
  const c = mock({ runs: ["in_progress"] });
  assert.equal(await startDailyPins(env, now, noWait), "already running");
  assert.equal(c.dispatch.length, 0);
});
test("retries, then succeeds without a warning", async () => {
  const c = mock({ dispatch: [502, "down", 204] });
  assert.equal(await startDailyPins(env, now, noWait), "started");
  assert.equal(c.dispatch.length, 3);
  assert.equal(c.telegram.length, 0);
});
test("warns Kaavya after three failures", async () => {
  const c = mock({ dispatch: [503] });
  assert.equal(await startDailyPins(env, now, noWait), "failed");
  assert.equal(c.dispatch.length, 3);
  assert.equal(c.telegram.length, 1);
});
test("bad token: one try, then warns", async () => {
  const c = mock({ dispatch: [403] });
  assert.equal(await startDailyPins(env, now, noWait), "failed");
  assert.equal(c.dispatch.length, 1);
  assert.match(c.telegram[0].text, /403/);
});
test("still starts if the check can't be read", async () => {
  const c = mock({ sent: null });
  assert.equal(await startDailyPins(env, now, noWait), "started");
});
test("cron goes to pins, a web call without the secret is refused", async () => {
  const c = mock({ sent: "2000-01-01" });
  let p; worker.scheduled({}, env, { waitUntil: (x) => (p = x) });
  assert.equal(await p, "started");
  const r = await worker.fetch(new Request("https://w/", { method: "POST", body: "{}" }), env);
  assert.equal(r.status, 401);
  assert.equal(c.dispatch.length, 1);
});
