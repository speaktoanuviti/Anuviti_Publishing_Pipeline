import test from "node:test";
import assert from "node:assert/strict";
import { handle } from "../worker/src/index.js";

const env = { TELEGRAM_BOT_TOKEN: "t", TELEGRAM_CHAT_ID: "42", TELEGRAM_WEBHOOK_SECRET: "s".repeat(32),
  GITHUB_DISPATCH_TOKEN: "g", GITHUB_REPO: "o/r", GITHUB_REF: "main" };

function fake(githubStatus = 204) {
  const calls = [];
  globalThis.fetch = async (url, init) => {
    calls.push({ url: String(url), body: JSON.parse(init.body) });
    return new Response(null, { status: String(url).includes("github") ? githubStatus : 204 });
  };
  return calls;
}

const tapRequest = ({ secret = env.TELEGRAM_WEBHOOK_SECRET, chat = 42, from = 42, data = "a|2026-12-09|4" } = {}) =>
  new Request("https://w/", { method: "POST", headers: { "x-telegram-bot-api-secret-token": secret },
    body: JSON.stringify({ callback_query: { id: "c", data, from: { id: from },
      message: { message_id: 7, chat: { id: chat }, caption: "Pin 4 · X\nmore", document: { file_id: "F" },
        reply_markup: { inline_keyboard: [[{ text: "orig", callback_data: data }]] } } } }) });

const run = (req) => handle(req, env, async () => {});

test("wrong secret is refused and nothing is called", async () => {
  const calls = fake();
  assert.equal((await run(tapRequest({ secret: "nope" }))).status, 401);
  assert.equal(calls.length, 0);
});

test("other chats and other users are ignored", async () => {
  const calls = fake();
  await run(tapRequest({ chat: 1 }));
  await run(tapRequest({ from: 1 }));
  assert.equal(calls.length, 0);
});

for (const a of ["a", "r", "n"]) {
  test(`tap ${a} is answered and starts the workflow without the chat ID`, async () => {
    const calls = fake();
    await run(tapRequest({ data: `${a}|2026-12-09|4` }));
    assert.match(calls[0].url, /answerCallbackQuery/);
    const gh = calls.filter((c) => c.url.includes("github"));
    assert.equal(gh.length, 1);
    assert.deepEqual(JSON.parse(gh[0].body.inputs.tap),
      { data: `${a}|2026-12-09|4`, message_id: 7, file_id: "F", caption: "Pin 4 · X" });
  });
}

test("busy button does not start anything", async () => {
  const calls = fake();
  await run(tapRequest({ data: "busy" }));
  assert.ok(!calls.some((c) => c.url.includes("github")));
});

for (const [status, tries] of [[401, 1], [502, 3]]) {
  test(`GitHub ${status}: ${tries} tries, buttons restored, Telegram told`, async () => {
    const calls = fake(status);
    assert.equal((await run(tapRequest())).status, 200);
    assert.equal(calls.filter((c) => c.url.includes("github")).length, tries);
    assert.equal(calls.at(-2).body.reply_markup.inline_keyboard[0][0].text, "orig");
    assert.match(calls.at(-1).body.text, /didn't go through/);
  });
}
