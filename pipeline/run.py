"""Daily Anuviti pin builder. Runs on GitHub Actions.

1. Reads today's rows from the Pin Queue tab (published as CSV).
2. For each pin: downloads the product screenshot from Drive, asks Cloudflare
   Workers AI for a background only, and composes the pin with Pillow.
3. Sends each pin to Telegram with Approve / Reject / New background buttons.
   pipeline/approve.py acts on each tap: only an approved pin
   is queued in Buffer. Nothing is ever posted without Kaavya's tap.
   Finished pins are NOT stored on main. Only AI backgrounds are kept
   (assets/backgrounds/), so the template library grows.
"""
import csv
import datetime as dt
import io
import json
import os
import re
import sys
import traceback
from zoneinfo import ZoneInfo

import requests
from PIL import Image
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

# Retry brief network blips (connection resets, 429/5xx) on safe-to-repeat calls:
# Telegram, Drive and Cloudflare. Buffer's createPost is NOT retried, so a post
# can never be created twice.
http = requests.Session()
_retry = Retry(total=5, connect=5, read=3, backoff_factor=2, allowed_methods=None,
               status_forcelist=[429, 500, 502, 503, 504], raise_on_status=False)
for _host in ("https://api.telegram.org", "https://drive.usercontent.google.com",
              "https://api.cloudflare.com", "https://docs.google.com"):
    http.mount(_host, HTTPAdapter(max_retries=_retry))

sys.path.insert(0, os.path.dirname(__file__))
from compose import compose, compose_tip  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PRODUCTS = json.load(open(os.path.join(ROOT, "pipeline", "products.json")))
_shots = json.loads(os.environ.get("SCREENSHOTS_JSON") or "{}")  # secret
for _name, _cfg in PRODUCTS.items():
    if not _name.startswith("_"):
        _cfg["screenshots"] = _shots.get(_name, [])
PHONE_CROP = (190, 240, 1560, 1500)  # top part of a full-screen phone shot
BG_DIR = os.path.join(ROOT, "assets", "backgrounds")
BG_LIBRARY_MAX = int(os.environ.get("BG_LIBRARY_MAX", "500"))  # full-screen phone shots (1752 x 2800)

CF_MODEL = os.environ.get("CF_MODEL", "@cf/black-forest-labs/flux-2-klein-4b")
STYLE = ("Soft watercolor illustration background for a Pinterest pin. Warm cream paper, "
         "muted sage green leaves and botanical sprigs only around the edges and corners, "
         "a large plain empty cream area in the middle. Calm, cozy, uncluttered, muted colors. "
         "No text, no letters, no words, no logos, no people, no hands, no screens, no devices.")

ILLUSTRATION_STYLE = ("Warm, gentle watercolor and ink illustration, cozy and calm, muted sage green, "
                      "warm cream and soft brown palette, soft light, plenty of breathing room, friendly "
                      "and relatable, landscape composition. No text, no letters, no words, no logos, "
                      "no brand names, no screens with readable content.")
ILL_DIR = os.path.join(ROOT, "assets", "illustrations")

errors, notes = [], []


def env(name, required=True):
    v = os.environ.get(name, "").strip()
    if required and not v:
        raise SystemExit(f"Missing secret or setting: {name}")
    return v


def col(row, *names):
    """Case- and space-insensitive column lookup."""
    norm = {k.strip().lower().replace(" ", "_"): v for k, v in row.items() if k}
    for n in names:
        n = n.lower().replace(" ", "_")
        v = norm.get(n)
        if v is None:  # tolerate headers like "Date (US Eastern)"
            v = next((val for key, val in norm.items() if key.split("_(")[0] == n), None)
        if v and v.strip():
            return v.strip()
    return ""


LAST_QUEUE_INFO = ""


def read_queue(url, day):
    r = http.get(url, timeout=60)
    r.raise_for_status()
    rows = list(csv.DictReader(io.StringIO(r.content.decode("utf-8-sig"))))
    want = day.isoformat()
    global LAST_QUEUE_INFO
    LAST_QUEUE_INFO = (f"{len(rows)} rows read; columns: {', '.join(list(rows[0].keys())[:6]) if rows else 'none'}; "
                       f"dates seen: {', '.join(sorted({col(r, 'date') for r in rows})[-4:]) or 'none'}")
    out = []
    for row in rows:
        raw = col(row, "date")
        parsed = None
        for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%d/%m/%Y", "%d %b %Y", "%b %d, %Y"):
            try:
                parsed = dt.datetime.strptime(raw, fmt).date()
                break
            except ValueError:
                pass
        if parsed and parsed.isoformat() == want:
            out.append(row)
    return out


def drive_image(file_id):
    url = f"https://drive.usercontent.google.com/download?id={file_id}&export=download"
    r = http.get(url, timeout=120)
    r.raise_for_status()
    if "image" not in r.headers.get("content-type", ""):
        raise RuntimeError(f"Drive file {file_id} did not return an image. Check it's shared 'anyone with the link'.")
    return Image.open(io.BytesIO(r.content))


def cf_background(prompt, style=None, size=(768, 1152)):
    acct, token = env("CF_ACCOUNT_ID"), env("CF_API_TOKEN")
    url = f"https://api.cloudflare.com/client/v4/accounts/{acct}/ai/run/{CF_MODEL}"
    files = {
        "prompt": (None, f"{prompt}. {style or STYLE}" if prompt else (style or STYLE)),
        "width": (None, str(size[0])),
        "height": (None, str(size[1])),
    }
    r = http.post(url, headers={"Authorization": f"Bearer {token}"}, files=files, timeout=180)
    if r.status_code != 200:
        raise RuntimeError(f"Cloudflare {r.status_code}: {r.text[:300]}")
    if r.headers.get("content-type", "").startswith("image/"):
        return Image.open(io.BytesIO(r.content))
    data = r.json()
    img = (data.get("result") or {}).get("image") or data.get("image")
    if not img:
        raise RuntimeError(f"Cloudflare returned no image: {str(data)[:300]}")
    import base64
    return Image.open(io.BytesIO(base64.b64decode(img)))


def save_to_library(img, day, i, product, folder=None):
    """Keep every AI image so the template inventory grows."""
    folder = folder or BG_DIR
    os.makedirs(folder, exist_ok=True)
    slug = product.lower().replace(" ", "-")
    path = os.path.join(folder, f"{day.isoformat()}-{i}-{slug}-{int(dt.datetime.now().timestamp())}.jpg")
    img.convert("RGB").save(path, quality=88)
    files = sorted(f for f in os.listdir(folder) if f.endswith(".jpg"))
    for old in files[:-BG_LIBRARY_MAX]:   # cap the library, drop the oldest
        os.remove(os.path.join(folder, old))
    return path


def from_library(seed, folder=None):
    folder = folder or BG_DIR
    files = sorted(f for f in os.listdir(folder) if f.endswith(".jpg")) if os.path.isdir(folder) else []
    if not files:
        return None, None
    import random
    name = random.Random(seed).choice(files)
    return Image.open(os.path.join(folder, name)), name


def tg(method, **kw):
    token, chat = env("TELEGRAM_BOT_TOKEN"), env("TELEGRAM_CHAT_ID")
    files = kw.pop("files", None)
    if "reply_markup" in kw and not isinstance(kw["reply_markup"], str):
        kw["reply_markup"] = json.dumps(kw["reply_markup"])
    r = http.post(f"https://api.telegram.org/bot{token}/{method}",
                      data={"chat_id": chat, **kw}, files=files, timeout=60)
    if r.status_code != 200:
        print("Telegram error:", r.text[:300])
    return r


EASTERN = ZoneInfo("America/New_York")


def buttons(day, i, tip=False):
    k = f"{day.isoformat()}|{i}"
    return {"inline_keyboard": [[
        {"text": "✅ Approve", "callback_data": f"a|{k}"},
        {"text": "❌ Reject", "callback_data": f"r|{k}"},
        {"text": "🔁 New image" if tip else "🔁 New background", "callback_data": f"n|{k}"},
    ]]}


def parse_crop(text):
    """'phone' or 'left,top,right,bottom' (brackets and spaces allowed) -> 'phone' or a 4-int list."""
    t = (text or "").strip().strip("[]()").strip()
    if not t or t.lower() == "phone":
        return "phone"
    try:
        nums = [int(float(x)) for x in re.split(r"[,\s]+", t) if x]
    except ValueError:
        nums = []
    if len(nums) != 4 or nums[0] >= nums[2] or nums[1] >= nums[3] or min(nums) < 0:
        raise RuntimeError(f"Screenshot Crop '{text}' is not 'phone' or 'left,top,right,bottom' (e.g. 190,240,1560,1500)")
    return nums


def pick_screenshot(row, shots, day, i):
    """Choose the screenshot for a Sell pin: {'id': Drive file ID, 'crop': 'phone' or [l, t, r, b]}.

    The Pin Queue row is the source of truth: Screenshot ID plus Screenshot Crop (blank = phone crop).
    Legacy fallback while the SCREENSHOTS_JSON secret still exists: a row with an ID but no crop takes
    that ID's crop from the secret, and a row with no ID rotates through the secret's list by date.
    """
    sid = col(row, "screenshot_id", "screenshot")
    crop_text = col(row, "screenshot_crop", "crop")
    if sid:
        if crop_text:
            return {"id": sid, "crop": parse_crop(crop_text)}
        known = next((s for s in shots if s["id"] == sid), None)
        if known:
            return known
        notes.append(f"Pin {i}: no Screenshot Crop given for {sid}, used the phone crop")
        return {"id": sid, "crop": "phone"}
    if shots:
        return shots[day.toordinal() % len(shots)]
    raise RuntimeError("Sell pin has no Screenshot ID (fill the Screenshot ID and Screenshot Crop columns in Pin Queue)")


def build_one(row, i, day, bg_mode, out_dir, force_ai=False):
    """Compose one pin. Returns (path, product). Raises on hard errors."""
    product = col(row, "product")
    cfg = PRODUCTS.get(product)
    if not cfg:
        raise RuntimeError(f"Unknown product '{product}'. Use one of: {', '.join(k for k in PRODUCTS if not k.startswith('_'))}")
    headline = col(row, "headline")
    if not headline:
        raise RuntimeError("Headline is empty")
    if product.startswith("Money Quest") and "adhd" in " ".join(v or "" for v in row.values()).lower():
        raise RuntimeError("Money Quest row contains 'ADHD'. Skipped (brand rule).")
    if is_tip(row):
        return build_tip(row, i, day, bg_mode, out_dir, force_ai, cfg), product

    pick = pick_screenshot(row, cfg["screenshots"], day, i)
    shot = drive_image(pick["id"])
    crop = PHONE_CROP if pick["crop"] == "phone" else tuple(pick["crop"])
    if crop[2] > shot.width or crop[3] > shot.height:
        crop = None
    shot_path = os.path.join(out_dir, f"_shot{i}.png")
    shot.convert("RGB").save(shot_path)

    bg = None
    want_ai = force_ai or bg_mode == "ai" or (bg_mode == "mix" and (day.toordinal() + i) % 2 == 0)
    if want_ai:
        try:
            bg = cf_background(col(row, "image_prompt", "prompt"))
            save_to_library(bg, day, i, product)
        except Exception as e:
            notes.append(f"Pin {i}: AI background failed ({str(e)[:150]})")
    if bg is None:
        import random
        bg, name = from_library(f"{day}-{i}-{random.random() if force_ai else ''}")
        if name and want_ai:
            notes[-1] += f", reused saved background {name}"
        elif not name:
            notes.append(f"Pin {i}: used built-in background")

    slug = product.lower().replace(" ", "-")
    out_path = os.path.join(out_dir, f"{day.isoformat()}-{i}-{slug}.jpg")
    compose(shot_path, crop, headline,
            col(row, "tip_title") or "One small step",
            col(row, "tip_text") or "",
            cfg["includes_label"], cfg["includes"], cfg["cta"], out_path,
            disclaimer=cfg.get("disclaimer"), background=bg)
    os.remove(shot_path)
    return out_path, product


def is_tip(row):
    return col(row, "post_type", "type").lower().startswith("tip")


def build_tip(row, i, day, bg_mode, out_dir, force_ai, cfg):
    product = col(row, "product")
    points = [col(row, f"point_{n}") for n in (1, 2, 3)]
    if not any(points):  # fall back to splitting the tip text into sentences
        points = [p.strip() for p in re.split(r"(?<=[.!?])\s+", col(row, "tip_text")) if p.strip()][:3]
    if not any(points):
        raise RuntimeError("Tip pin has no Point 1-3 (or Tip text)")
    ill = None
    want_ai = force_ai or bg_mode != "library"
    if want_ai:
        try:
            ill = cf_background(col(row, "image_prompt", "prompt"), style=ILLUSTRATION_STYLE, size=(1024, 768))
            save_to_library(ill, day, i, product, folder=ILL_DIR)
        except Exception as e:
            notes.append(f"Pin {i}: AI illustration failed ({str(e)[:150]})")
    if ill is None:
        import random
        ill, name = from_library(f"{day}-{i}-{random.random() if force_ai else ''}", folder=ILL_DIR)
        if not name:
            notes.append(f"Pin {i}: no illustration available, made a text-only tip pin")
    slug = product.lower().replace(" ", "-")
    out_path = os.path.join(out_dir, f"{day.isoformat()}-{i}-{slug}-tip.jpg")
    compose_tip(col(row, "headline"), col(row, "subline"), ill,
                col(row, "tip_title") or "Try this simple reset:", points,
                col(row, "soft_mention", "soft_line"), out_path,
                disclaimer=cfg.get("disclaimer"))
    return out_path


def description_for(row):
    product = col(row, "product")
    cfg = PRODUCTS.get(product, {})
    desc = col(row, "description")
    if cfg.get("disclaimer") and cfg["disclaimer"].lower() not in desc.lower():
        desc = (desc + " " + cfg["disclaimer"]).strip()
    return desc


def send_for_approval(path, row, i, day, total=None):
    product = col(row, "product")
    kind = "Tip pin" if is_tip(row) else "Sell pin"
    details = (f"{i}. {product} · {kind} · {col(row, 'slot', 'time')}\n\n"
               f"Title: {col(row, 'title')}\n\n"
               f"Description: {description_for(row)}\n\n"
               f"Link: {col(row, 'link')}\n"
               f"Board: {col(row, 'board')}")
    with open(path, "rb") as fh:
        tg("sendPhoto", caption=details[:1024], files={"photo": fh})
        fh.seek(0)
        short = (f"Pin {i}{f' of {total}' if total else ''} · {product} · {'Tip' if is_tip(row) else 'Sell'} · {day:%a %d %b} {col(row, 'slot', 'time')}\n"
                 f"Full-quality file. Approve to queue it in Buffer.")
        return tg("sendDocument", caption=short, reply_markup=buttons(day, i, is_tip(row)),
           files={"document": (os.path.basename(path), fh, "image/jpeg")})


def main():
    day = dt.date.fromisoformat(os.environ["PIN_DATE"]) if os.environ.get("PIN_DATE") else dt.datetime.now(EASTERN).date()
    # BG_MODE: "ai" = new AI background each pin (saved to the library),
    #          "library" = reuse saved backgrounds only (no AI),
    #          "mix" = AI for half the pins, library for the rest.
    bg_mode = os.environ.get("BG_MODE", "ai").strip().lower() or "ai"

    marker = os.path.join(ROOT, "state", "last_sent.txt")
    scheduled = os.environ.get("GITHUB_EVENT_NAME") == "schedule"
    if scheduled and os.path.exists(marker) and open(marker).read().strip() == day.isoformat():
        print(f"Pins for {day} were already sent; this backup run has nothing to do.")
        return

    rows = read_queue(env("PIN_QUEUE_CSV_URL"), day)
    now_utc = dt.datetime.now(dt.timezone.utc)
    if not rows and scheduled and (now_utc.hour, now_utc.minute) < (10, 30):
        print(f"No Pin Queue rows for {day} yet; a later backup run will try again. ({LAST_QUEUE_INFO})")
        return
    if not rows:
        tg("sendMessage", text=f"⚠️ Anuviti pins: no rows in Pin Queue for {day:%a %d %b} (US Eastern). "
                               f"Did the daily run fill it?\n\n({LAST_QUEUE_INFO})")
        return

    import tempfile
    out_dir = tempfile.mkdtemp(prefix="pins-")  # outside the repo, never committed
    tg("sendMessage", text=f"🌿 Anuviti pins for {day:%a %d %b} (post 5:30–7:30 PM ET). {len(rows)} coming up. "
                           f"Tap ✅ to queue a pin in Buffer, ❌ to drop it, 🔁 for a new picture.")
    made, waiting = 0, []
    for i, row in enumerate(rows, 1):
        try:
            path, _ = build_one(row, i, day, bg_mode, out_dir)
            send_for_approval(path, row, i, day, total=len(rows))
            made += 1
            waiting.append(i)
        except Exception as e:
            traceback.print_exc()
            errors.append(f"Pin {i} ({col(row, 'product') or 'no product'}): {e}")

    if waiting:  # the approval checker runs only while this list isn't empty
        pdir = os.path.join(ROOT, "state", "pending")
        os.makedirs(pdir, exist_ok=True)
        json.dump(waiting, open(os.path.join(pdir, f"{day.isoformat()}.json"), "w"))
    if made:
        os.makedirs(os.path.dirname(marker), exist_ok=True)
        with open(marker, "w") as fh:
            fh.write(day.isoformat() + "\n")
    summary = f"✅ {made} of {len(rows)} pins ready for your approval."
    if notes:
        summary += "\n\nNotes:\n" + "\n".join(notes)
    if errors:
        summary += "\n\n❌ Errors:\n" + "\n".join(errors)
    tg("sendMessage", text=summary)
    if errors and not made:
        sys.exit(1)


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as e:
        traceback.print_exc()
        try:
            tg("sendMessage", text=f"❌ Anuviti pin run crashed: {e}")
        finally:
            sys.exit(1)
