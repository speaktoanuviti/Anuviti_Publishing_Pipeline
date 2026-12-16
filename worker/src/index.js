// Anuviti Worker. Cloudflare wakes it in two ways, and each has its own handler at the bottom:
//   fetch      a Telegram button tap  -> checks the tap, starts approve.yml
//   scheduled  the daily cron trigger -> starts pins.yml (builds the day's pins)
// It never talks to Buffer; pipeline/approve.py does that, and only for an Approve tap.

const TAP = /^[arn]\|\d{4}-\d{2}-\d{2}\|\d{1,2}$/;
const LABEL = { a: "Approve", r: "Reject", n: "New picture" };

const sleep = (ms) => new Promise((f) => setTimeout(f, ms));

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

function github(env, path, options = {}) {
  return fetch(`https://api.github.com/repos/${env.GITHUB_REPO}/${path}`, {
    ...options,
    headers: {
      authorization: `Bearer ${env.GITHUB_DISPATCH_TOKEN}`,
      accept: "application/vnd.github+json",
      "user-agent": "anuviti-approvals",
      "x-github-api-version": "2022-11-28",
      ...options.headers,
    },
  });
}

// One try at starting a workflow. Returns null if GitHub accepted it.
async function dispatch(env, workflow, inputs) {
  try {
    const r = await github(env, `actions/workflows/${workflow}/dispatches`, {
      method: "POST",
      body: JSON.stringify({ ref: env.GITHUB_REF || "main", inputs }),
    });
    if (r.ok) return null;
    // a retry won't fix a bad token or path
    return { text: `GitHub answered ${r.status}`, final: r.status < 500 && r.status !== 429 };
  } catch (e) {
    return { text: `couldn't reach GitHub (${e.message})`, final: false };
  }
}

async function startWorkflow(env, tap, wait) {
  let problem = null;
  for (let attempt = 0; attempt < 3; attempt++) {
    if (attempt) await wait(attempt * 1500);
    problem = await dispatch(env, "approve.yml", { tap: JSON.stringify(tap) });
    if (!problem || problem.final) break;
  }
  return problem && problem.text;
}

// Why today's pins don't need starting, or null if they do.
// If GitHub can't answer, carry on and start them: a missed day is worse than a repeat.
async function alreadyHandled(env, day) {
  try {
    const r = await github(env, `contents/state/last_sent.txt?ref=${env.GITHUB_REF || "main"}`, {
      headers: { accept: "application/vnd.github.raw+json" },
    });
    if (r.ok && (await r.text()).trim() === day) return "already sent";
  } catch (e) {
    console.log(`Couldn't read last_sent.txt: ${e.message}`);
  }
  try {
    const r = await github(env, "actions/workflows/pins.yml/runs?per_page=5");
    if (r.ok && (await r.json()).workflow_runs.some((run) => run.status !== "completed")) return "already running";
  } catch (e) {
    console.log(`Couldn't list pin runs: ${e.message}`);
  }
  return null;
}

export async function startDailyPins(env, now = new Date(), wait = sleep) {
  // same day the pipeline uses: today's date in US Eastern, as YYYY-MM-DD
  const day = new Intl.DateTimeFormat("en-CA", { timeZone: "America/New_York" }).format(now);
  let problem = null;
  for (let attempt = 0; attempt < 3; attempt++) {
    if (attempt) await wait(60_000);
    const why = await alreadyHandled(env, day); // checked every time, so a retry can't build twice
    if (why) {
      console.log(`Pins for ${day}: ${why}, nothing to start.`);
      return why;
    }
    problem = await dispatch(env, "pins.yml", {});
    if (!problem) {
      console.log(`Pins for ${day}: started.`);
      return "started";
    }
    console.log(`Pins for ${day}: ${problem.text}`);
    if (problem.final) break;
  }
  await telegram(env, "sendMessage", {
    chat_id: env.TELEGRAM_CHAT_ID,
    text: `⚠️ I couldn't start today's pins: ${problem.text}. Please start them by hand: GitHub → Actions → Daily Anuviti pins → Run workflow.`,
  });
  return "failed";
}

export async function handle(request, env, wait = sleep) {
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

export default {
  fetch: (request, env) => handle(request, env),
  scheduled: (event, env, ctx) => ctx.waitUntil(startDailyPins(env)),
};
