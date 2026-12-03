"""Acts on Kaavya's Telegram taps (runs every 10 minutes on GitHub Actions).

✅ Approve  -> the full-quality pin is placed on the `outbox` branch (so Buffer
              can fetch it from a public link) and queued in Buffer for its slot.
❌ Reject   -> nothing goes to Buffer or GitHub. The message is marked Rejected.
🔁 New bg   -> the same pin is rebuilt with a fresh background and re-sent.

Also tidies the outbox: a pin is removed once its post time is 6+ hours past.
Taps older than 24 hours are dropped by Telegram, so approve the same day.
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
    inp = {
        "channelId": BUFFER["channel_id"],
        "text": run.description_for(row),
        "schedulingType": "automatic",
        "mode": "customScheduled" if scheduled else "addToQueue",
        "assets": [{"image": {"url": image_url}}],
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
    info = requests.get(f"https://api.telegram.org/bot{token}/getFile", params={"file_id": file_id}, timeout=30).json()
    path = info["result"]["file_path"]
    r = requests.get(f"https://api.telegram.org/file/bot{token}/{path}", timeout=60)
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
                tg("sendMessage", text=f"✅ All pins for {day_s} answered. The approval checker will rest until the next batch.")


# ---------- main loop
def main():
    chat = str(env("TELEGRAM_CHAT_ID"))
    token = env("TELEGRAM_BOT_TOKEN")
    ups = requests.get(f"https://api.telegram.org/bot{token}/getUpdates",
                       params={"timeout": 0, "allowed_updates": json.dumps(["callback_query"])}, timeout=30).json()
    if not ups.get("ok"):
        tg("sendMessage", text=f"⚠️ Approval checker couldn't read Telegram: {ups.get('description')}")
        raise SystemExit(1)
    updates = ups.get("result", [])
    print(f"{len(updates)} tap(s) waiting")
    outbox = Outbox()
    now = dt.datetime.now(dt.timezone.utc)
    outbox.tidy(now)

    queue_cache, seen, rebuilt, answered = {}, set(), False, set()
    for u in updates:
        cq = u.get("callback_query")
        if not cq:
            continue
        msg = cq.get("message") or {}
        if str((msg.get("chat") or {}).get("id")) != chat:
            continue
        try:
            action, day_s, i_s = cq["data"].split("|")
            day, i = dt.date.fromisoformat(day_s), int(i_s)
        except Exception:
            continue
        key = (day_s, i)
        if key in seen:
            requests.post(f"https://api.telegram.org/bot{token}/answerCallbackQuery",
                          data={"callback_query_id": cq["id"]}, timeout=30)
            continue
        seen.add(key)
        try:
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
            elif action == "n":
                out_dir = tempfile.mkdtemp(prefix="pins-")
                path, _ = run.build_one(row, i, day, "ai", out_dir, force_ai=True)
                mark(msg, "🔁 Replaced by a new version (below).")
                run.send_for_approval(path, row, i, day)
                rebuilt = True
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
                post, _ = buffer_post(url, row, due, scheduled)
                when = (due.astimezone(EASTERN).strftime("%a %d %b, %-I:%M %p ET") if scheduled
                        else "the next open slot in your Buffer queue (its time had passed)")
                mark(msg, f"✅ Queued in Buffer for {when}.")
                answered.add(key)
        except Exception as e:
            traceback.print_exc()
            tg("sendMessage", text=f"⚠️ Pin {i} ({day_s}): {e}", reply_to_message_id=msg.get("message_id"))
        finally:
            requests.post(f"https://api.telegram.org/bot{token}/answerCallbackQuery",
                          data={"callback_query_id": cq["id"]}, timeout=30)

    outbox.push()
    update_pending(answered, now)
    if updates:  # confirm, so these taps aren't processed again
        requests.get(f"https://api.telegram.org/bot{token}/getUpdates",
                     params={"offset": updates[-1]["update_id"] + 1, "timeout": 0}, timeout=30)
    if rebuilt:
        print("REBUILT=1")


if __name__ == "__main__":
    main()
