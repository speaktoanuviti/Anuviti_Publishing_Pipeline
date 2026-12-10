"""Acts on Kaavya's Telegram taps (GitHub Actions).

Normally the Cloudflare Worker (worker/) starts this the moment she taps, with
the tap in TAP_JSON. If the webhook is switched off, the 10-minute schedule
reads taps with getUpdates as before (that is the rollback).

✅ Approve  -> the full-quality pin is placed on the `outbox` branch (so Buffer
              can fetch it from a public link) and queued in Buffer for its slot.
❌ Reject   -> nothing goes to Buffer or GitHub. The message is marked Rejected.
🔁 New bg   -> the same pin is rebuilt with a fresh background and re-sent.

Also tidies the outbox: a pin is removed once its post time is 6+ hours past.
Without the webhook, Telegram drops taps after 24 hours, so approve the same day.
"""
import datetime as dt
import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
import time
import traceback

import requests

sys.path.insert(0, os.path.dirname(__file__))
import run  # noqa: E402
from run import EASTERN, col, env, tg  # noqa: E402

ROOT = run.ROOT
BUFFER = json.load(open(os.path.join(ROOT, "pipeline", "buffer.json")))
REPO = os.environ.get("GITHUB_REPOSITORY", "")
RAW = f"https://raw.githubusercontent.com/{REPO}/outbox/"
KEEP_HOURS = 6


# ---------- outbox branch (only approved pins, history wiped every change)
class Outbox:
    def __init__(self):
        self.dir = tempfile.mkdtemp(prefix="outbox-")
        url = f"https://x-access-token:{env('GITHUB_TOKEN')}@github.com/{REPO}.git"
        self._git("init", "-q")
        self._git("remote", "add", "origin", url)
        ok = subprocess.run(["git", "fetch", "-q", "--depth", "1", "origin", "outbox"],
                            cwd=self.dir, capture_output=True).returncode == 0
        if ok:
            self._git("checkout", "-q", "FETCH_HEAD", "--", ".")
        mf = os.path.join(self.dir, "manifest.json")
        self.manifest = json.load(open(mf)) if os.path.exists(mf) else {}
        self.changed = False

    def _git(self, *a):
        subprocess.run(["git", *a], cwd=self.dir, check=True)

    def add(self, src, due_utc):
        os.makedirs(os.path.join(self.dir, "pins"), exist_ok=True)
        name = f"pins/{secrets.token_urlsafe(18)}.jpg"   # unguessable name
        with open(src, "rb") as a, open(os.path.join(self.dir, name), "wb") as b:
            b.write(a.read())
        self.manifest[name] = due_utc.isoformat()
        self.changed = True
        return name

    def tidy(self, now):
        for name, due in list(self.manifest.items()):
            if now - dt.datetime.fromisoformat(due) > dt.timedelta(hours=KEEP_HOURS):
                p = os.path.join(self.dir, name)
                if os.path.exists(p):
                    os.remove(p)
                del self.manifest[name]
                self.changed = True

    def push(self):
        if not self.changed:
            return
        json.dump(self.manifest, open(os.path.join(self.dir, "manifest.json"), "w"), indent=1)
        with open(os.path.join(self.dir, "README.md"), "w") as f:
            f.write("Temporary images waiting for Buffer. Removed automatically after posting.\n")
        self._git("checkout", "-q", "--orphan", f"o{secrets.token_hex(6)}")
        self._git("add", "-A")
        self._git("-c", "user.name=anuviti-pins-bot", "-c", "user.email=actions@users.noreply.github.com",
                  "commit", "-q", "-m", "outbox")
        self._git("push", "-q", "-f", "origin", "HEAD:outbox")
        self.changed = False


# ---------- Buffer
def buffer_post(image_url, row, due_utc, scheduled):
    board = col(row, "board")
    board_id = BUFFER["boards"].get(board)
    if not board_id:
        raise RuntimeError(f"Board '{board}' isn't in pipeline/buffer.json yet. Create it in Pinterest, then ask Claude to add it.")
    image = {"url": image_url}
    alt = col(row, "alt_text")[:500]  # Pinterest's limit
    if alt:
        image["metadata"] = {"altText": alt}
    inp = {
        "channelId": BUFFER["channel_id"],
        "text": run.description_for(row),
        "schedulingType": "automatic",
        "mode": "customScheduled" if scheduled else "addToQueue",
        "assets": [{"image": image}],
        "metadata": {"pinterest": {"boardServiceId": board_id, "title": col(row, "title")[:100],
                                   "url": col(row, "link")}},
    }
    if scheduled:
        inp["dueAt"] = due_utc.strftime("%Y-%m-%dT%H:%M:%S.000Z")
    q = """mutation($input: CreatePostInput!) { createPost(input: $input) {
             ... on PostActionSuccess { post { id dueAt } }
             ... on MutationError { message } } }"""
    r = requests.post("https://api.buffer.com", json={"query": q, "variables": {"input": inp}},
                      headers={"Authorization": f"Bearer {env('BUFFER_API_KEY')}"}, timeout=60)
    data = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    res = (data.get("data") or {}).get("createPost") or {}
    if r.status_code != 200 or data.get("errors") or res.get("message") or not res.get("post"):
        raise RuntimeError(f"Buffer said: {res.get('message') or data.get('errors') or r.text[:300]}")
    return res["post"], scheduled


def slot_utc(day, slot):
    m = re.search(r"(\d{1,2})(?::(\d{2}))?\s*([AaPp])", slot or "")
    if not m:
        return None
    h = int(m.group(1)) % 12 + (12 if m.group(3).lower() == "p" else 0)
    local = dt.datetime(day.year, day.month, day.day, h, int(m.group(2) or 0), tzinfo=EASTERN)
    return local.astimezone(dt.timezone.utc)


def wait_public(url, tries=12):
    for _ in range(tries):
        try:
            r = requests.head(url, timeout=20)
            if r.status_code == 200:
                return True
        except requests.RequestException:
            pass
        time.sleep(10)
    return False


def tg_file(file_id, dest):
    token = env("TELEGRAM_BOT_TOKEN")
    info = run.http.get(f"https://api.telegram.org/bot{token}/getFile", params={"file_id": file_id}, timeout=30).json()
    path = info["result"]["file_path"]
    r = run.http.get(f"https://api.telegram.org/file/bot{token}/{path}", timeout=60)
    r.raise_for_status()
    open(dest, "wb").write(r.content)


def mark(msg, text):
    """Replace the message's caption and remove its buttons."""
    old = (msg.get("caption") or "").split("\n")[0]
    tg("editMessageCaption", message_id=msg["message_id"], caption=f"{old}\n{text}"[:1024],
       reply_markup={"inline_keyboard": []})


# ---------- which pins still wait for an answer (state/pending/<date>.json)
def update_pending(answered, now):
    pdir = os.path.join(ROOT, "state", "pending")
    if not os.path.isdir(pdir):
        return
    for f in os.listdir(pdir):
        if not f.endswith(".json"):
            continue
        day_s, path = f[:-5], os.path.join(pdir, f)
        try:
            old = (now.date() - dt.date.fromisoformat(day_s)).days > 2
        except ValueError:
            old = True
        left = [] if old else [i for i in json.load(open(path)) if (day_s, i) not in answered]
        if left:
            json.dump(left, open(path, "w"))
        else:
            os.remove(path)
            if not old:
                tg("sendMessage", text=f"✅ All pins for {day_s} answered.")


# ---------- taps already acted on (so one button message is never acted on twice)
ANSWERED = os.path.join(ROOT, "state", "answered.json")


def load_answered():
    try:
        return json.load(open(ANSWERED))
    except (OSError, ValueError):
        return {}


def remember(ledger, message_id, data):
    ledger[str(message_id)] = data
    os.makedirs(os.path.dirname(ANSWERED), exist_ok=True)
    json.dump(dict(list(ledger.items())[-200:]), open(ANSWERED, "w"))


# ---------- where taps come from
def tap_from_worker(raw):
    """The Worker has already checked the secret token and the chat ID."""
    t = json.loads(raw)
    msg = {"message_id": t["message_id"], "caption": t.get("caption") or ""}
    if t.get("file_id"):
        msg["document"] = {"file_id": t["file_id"]}
    return {"data": t["data"], "message": msg}


def webhook_health(token, now):
    """While the webhook is on, say so in Telegram if taps are stuck."""
    info = run.http.get(f"https://api.telegram.org/bot{token}/getWebhookInfo", timeout=30).json().get("result") or {}
    recent = now.timestamp() - info.get("last_error_date", 0) < 3600
    if info.get("pending_update_count", 0) and recent:
        tg("sendMessage", text=f"⚠️ {info['pending_update_count']} tap(s) can't reach the approval Worker: "
                               f"{info.get('last_error_message', 'unknown error')}. To go back to the old checker, "
                               "run the 'Telegram webhook' workflow with 'off'.")


def read_taps(token, chat, now):
    """Old checker: returns (taps, next_offset)."""
    ups = run.http.get(f"https://api.telegram.org/bot{token}/getUpdates",
                       params={"timeout": 0, "allowed_updates": json.dumps(["callback_query"])}, timeout=30).json()
    if not ups.get("ok"):
        if ups.get("error_code") == 409 and "webhook" in str(ups.get("description", "")):
            print("Webhook is on; the Worker handles taps.")
            webhook_health(token, now)
            return [], None
        tg("sendMessage", text=f"⚠️ Approval checker couldn't read Telegram: {ups.get('description')}")
        raise SystemExit(1)
    updates = ups.get("result", [])
    print(f"{len(updates)} tap(s) waiting")
    taps = [u["callback_query"] for u in updates if u.get("callback_query")
            and str(((u["callback_query"].get("message") or {}).get("chat") or {}).get("id")) == chat]
    return taps, (updates[-1]["update_id"] + 1 if updates else None)


# ---------- main loop
def main():
    chat = str(env("TELEGRAM_CHAT_ID"))
    token = env("TELEGRAM_BOT_TOKEN")
    now = dt.datetime.now(dt.timezone.utc)
    raw = os.environ.get("TAP_JSON", "").strip()
    taps, offset = ([tap_from_worker(raw)], None) if raw else read_taps(token, chat, now)

    def ack(cq):  # the Worker has already answered its taps
        if cq.get("id"):
            run.http.post(f"https://api.telegram.org/bot{token}/answerCallbackQuery",
                          data={"callback_query_id": cq["id"]}, timeout=30)

    outbox = Outbox()
    outbox.tidy(now)
    ledger = load_answered()

    queue_cache, seen, answered = {}, set(), set()
    for cq in taps:
        msg = cq.get("message") or {}
        try:
            action, day_s, i_s = cq["data"].split("|")
            day, i = dt.date.fromisoformat(day_s), int(i_s)
            if action not in ("a", "r", "n") or i < 1:
                raise ValueError(action)
        except Exception:
            continue
        key = (day_s, i)
        if key in seen:
            ack(cq)
            continue
        seen.add(key)
        queued = sending = False
        row = {}
        try:
            if str(msg.get("message_id")) in ledger:
                tg("editMessageReplyMarkup", message_id=msg["message_id"], reply_markup={"inline_keyboard": []})
                tg("sendMessage", text=f"Pin {i} ({day_s}) was already answered, so nothing was done again.",
                   reply_to_message_id=msg["message_id"])
                continue
            if day_s not in queue_cache:
                queue_cache[day_s] = run.read_queue(env("PIN_QUEUE_CSV_URL"), day)
            rows = queue_cache[day_s]
            if i > len(rows):
                raise RuntimeError("That row is no longer in the Pin Queue")
            row = rows[i - 1]
            product = col(row, "product")
            if product and product not in (msg.get("caption") or ""):
                raise RuntimeError(f"Pin Queue row {i} for {day_s} changed (now '{product}'). Re-run that day.")

            if action == "r":
                mark(msg, "❌ Rejected. Nothing was sent to Buffer.")
                answered.add(key)
                remember(ledger, msg["message_id"], cq["data"])
            elif action == "n":
                out_dir = tempfile.mkdtemp(prefix="pins-")
                run.notes.clear()
                path, _ = run.build_one(row, i, day, "ai", out_dir, force_ai=True)
                # a Tip picture belongs to its prompt: never swap in another pin's saved one
                if run.is_tip(row) and run.notes:
                    raise RuntimeError(f"Couldn't make a new image, so the old pin is unchanged. {run.notes[0]}")
                sent = run.send_for_approval(path, row, i, day)
                if sent.status_code != 200:
                    raise RuntimeError("The new version was made but couldn't be sent to Telegram")
                remember(ledger, msg["message_id"], cq["data"])
                mark(msg, "🔁 Replaced by a new version (below).")
                if run.notes:
                    tg("sendMessage", text="⚠️ " + "\n".join(run.notes))
            elif action == "a":
                doc = msg.get("document")
                if not doc:
                    raise RuntimeError("No full-quality file attached to that message")
                if col(row, "board") not in BUFFER["boards"]:
                    raise RuntimeError(f"Board '{col(row, 'board')}' isn't in pipeline/buffer.json yet. "
                                       "Create it in Pinterest, then ask Claude to add it. Tap Approve again after.")
                local = os.path.join(tempfile.mkdtemp(), "pin.jpg")
                tg_file(doc["file_id"], local)
                due = slot_utc(day, col(row, "slot", "time")) or now
                scheduled = due - now > dt.timedelta(minutes=15)
                # if the slot has passed, Buffer uses its next open slot (up to ~a day later)
                name = outbox.add(local, due if scheduled else now + dt.timedelta(hours=30))
                outbox.push()
                url = RAW + name
                if not wait_public(url):
                    raise RuntimeError("The image link didn't come online in time. Tap Approve again in 10 minutes.")
                sending = True
                post, _ = buffer_post(url, row, due, scheduled)
                queued = True
                answered.add(key)
                remember(ledger, msg["message_id"], cq["data"])
                when = (due.astimezone(EASTERN).strftime("%a %d %b, %-I:%M %p ET") if scheduled
                        else "the next open slot in your Buffer queue (its time had passed)")
                mark(msg, f"✅ Queued in Buffer for {when}.")
        except Exception as e:
            traceback.print_exc()
            note = ""
            if sending and not queued and isinstance(e, requests.RequestException):
                note = " Buffer may or may not have it: check your Buffer queue before tapping Approve again."
            tg("sendMessage", text=f"⚠️ Pin {i} ({day_s}): {e}{note}", reply_to_message_id=msg.get("message_id"))
            if raw and not queued:  # put the buttons back so she can try again
                tg("editMessageReplyMarkup", message_id=msg["message_id"], reply_markup=run.buttons(day, i, run.is_tip(row)))
        finally:
            ack(cq)

    outbox.push()
    update_pending(answered, now)
    if offset:  # confirm, so these taps aren't processed again
        run.http.get(f"https://api.telegram.org/bot{token}/getUpdates",
                     params={"offset": offset, "timeout": 0}, timeout=30)


if __name__ == "__main__":
    main()
