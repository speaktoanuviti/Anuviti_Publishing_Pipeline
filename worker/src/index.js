// Anuviti approvals: Telegram sends each button tap here.
// This Worker only checks the tap and starts the GitHub approval workflow.
// It never talks to Buffer; pipeline/approve.py does that, and only for an Approve tap.

const TAP = /^[arn]\|\d{4}-\d{2}-\d{2}\|\d{1,2}$/;
const LABEL = { a: "Approve", r: "Reject", n: "New background" };

async function telegram(env, method, body) {
  try {
    const r = await fetch(`https://api.telegram.org/bot${env.TELEGRAM_BOT_TOKEN}/${method}`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(body),
    });
    if (!r.ok) console.log(`Telegram ${method} failed: ${r.status}`);
  } catch (e) {
    console.log(`Telegram ${method} failed: ${e.message}`);
  }
}

async function startWorkflow(env, tap, wait) {
  const url = `https://api.github.com/repos/${env.GITHUB_REPO}/actions/workflows/approve.yml/dispatches`;
  let problem = "";
  for (let attempt = 0; attempt < 3; attempt++) {
    if (attempt) await wait(attempt * 1500);
    try {
      const r = await fetch(url, {
        method: "POST",
        headers: {
          authorization: `Bearer ${env.GITHUB_DISPATCH_TOKEN}`,
          accept: "application/vnd.github+json",
          "user-agent": "anuviti-approvals",
          "x-github-api-version": "2022-11-28",
        },
        body: JSON.stringify({ ref: env.GITHUB_REF || "main", inputs: { tap: JSON.stringify(tap) } }),
      });
      if (r.ok) return null;
      problem = `GitHub answered ${r.status}`;
      if (r.status < 500 && r.status !== 429) break; // a retry won't fix a bad token or path
    } catch (e) {
      problem = `couldn't reach GitHub (${e.message})`;
    }
  }
  return problem;
}

export async function handle(request, env, wait = (ms) => new Promise((f) => setTimeout(f, ms))) {
  if (request.method !== "POST") return new Response("ok");
  const secret = env.TELEGRAM_WEBHOOK_SECRET;
  if (!secret || request.headers.get("x-telegram-bot-api-secret-token") !== secret) {
    return new Response("forbidden", { status: 401 });
  }

  let cq;
  try {
    cq = (await request.json()).callback_query;
  } catch {
    return new Response("ok");
  }
  if (!cq) return new Response("ok");

  const msg = cq.message || {};
  const mine = String(env.TELEGRAM_CHAT_ID);
  if (String(msg.chat?.id) !== mine || String(cq.from?.id) !== mine) return new Response("ok");

  if (!TAP.test(cq.data || "")) {
    await telegram(env, "answerCallbackQuery", { callback_query_id: cq.id, text: "Already working on it." });
    return new Response("ok");
  }

  const [action] = cq.data.split("|");
  await telegram(env, "answerCallbackQuery", { callback_query_id: cq.id, text: `${LABEL[action]}: got it.` });

  const target = { chat_id: msg.chat.id, message_id: msg.message_id };
  const original = msg.reply_markup || { inline_keyboard: [] };
  // swap the buttons out so a second tap can't queue the same pin twice
  await telegram(env, "editMessageReplyMarkup", {
    ...target,
    reply_markup: { inline_keyboard: [[{ text: `⏳ ${LABEL[action]}…`, callback_data: "busy" }]] },
  });

  // workflow inputs show up in public run logs, so no chat ID in here
  const tap = {
    data: cq.data,
    message_id: msg.message_id,
    file_id: msg.document?.file_id || "",
    caption: (msg.caption || "").split("\n")[0],
  };
  const problem = await startWorkflow(env, tap, wait);
  if (problem) {
    await telegram(env, "editMessageReplyMarkup", { ...target, reply_markup: original });
    await telegram(env, "sendMessage", {
      chat_id: msg.chat.id,
      reply_to_message_id: msg.message_id,
      text: `⚠️ Your ${LABEL[action]} tap didn't go through: ${problem}. Nothing was sent to Buffer. Please tap again in a minute.`,
    });
  }
  return new Response("ok");
}

export default { fetch: (request, env) => handle(request, env) };
