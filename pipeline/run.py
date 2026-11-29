"""Daily Anuviti pin builder. Runs on GitHub Actions.

1. Reads today's rows from the Pin Queue tab (published as CSV).
2. For each pin: downloads the product screenshot from Drive, asks Cloudflare
   Workers AI for a background only, and composes the pin with Pillow.
3. Sends each pin + title/description/link/board to Telegram, then a summary.
   Finished pins are NOT stored in the repo. Only AI backgrounds are kept
   (assets/backgrounds/), so the template library grows.

It never schedules or posts anything. Kaavya queues pins in Buffer herself.
"""
import csv
import datetime as dt
import io
import json
import os
import sys
import traceback
from zoneinfo import ZoneInfo

import requests
from PIL import Image

sys.path.insert(0, os.path.dirname(__file__))
from compose import compose  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PRODUCTS = json.load(open(os.path.join(ROOT, "pipeline", "products.json")))
_shots = json.loads(os.environ.get("SCREENSHOTS_JSON") or "{}")  # secret
for _name, _cfg in PRODUCTS.items():
    if not _name.startswith("_"):
        _cfg["screenshots"] = _shots.get(_name, [])
PHONE_CROP = (190, 240, 1560, 2690)
BG_DIR = os.path.join(ROOT, "assets", "backgrounds")
BG_LIBRARY_MAX = int(os.environ.get("BG_LIBRARY_MAX", "500"))  # full-screen phone shots (1752 x 2800)

CF_MODEL = os.environ.get("CF_MODEL", "@cf/black-forest-labs/flux-2-klein-4b")
STYLE = ("Soft watercolor illustration background for a Pinterest pin. Warm cream paper, "
         "muted sage green leaves and botanical sprigs only around the edges and corners, "
         "a large plain empty cream area in the middle. Calm, cozy, uncluttered, muted colors. "
         "No text, no letters, no words, no logos, no people, no hands, no screens, no devices.")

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
        v = norm.get(n.lower().replace(" ", "_"))
        if v and v.strip():
            return v.strip()
    return ""


def read_queue(url, day):
    r = requests.get(url, timeout=60)
    r.raise_for_status()
    rows = list(csv.DictReader(io.StringIO(r.content.decode("utf-8-sig"))))
    want = day.isoformat()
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
    r = requests.get(url, timeout=120)
    r.raise_for_status()
    if "image" not in r.headers.get("content-type", ""):
        raise RuntimeError(f"Drive file {file_id} did not return an image. Check it's shared 'anyone with the link'.")
    return Image.open(io.BytesIO(r.content))


def cf_background(prompt):
    acct, token = env("CF_ACCOUNT_ID"), env("CF_API_TOKEN")
    url = f"https://api.cloudflare.com/client/v4/accounts/{acct}/ai/run/{CF_MODEL}"
    files = {
        "prompt": (None, f"{prompt}. {STYLE}" if prompt else STYLE),
        "width": (None, "768"),
        "height": (None, "1152"),
    }
    r = requests.post(url, headers={"Authorization": f"Bearer {token}"}, files=files, timeout=180)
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


def save_to_library(img, day, i, product):
    """Keep every AI background so the template inventory grows."""
    os.makedirs(BG_DIR, exist_ok=True)
    slug = product.lower().replace(" ", "-")
    path = os.path.join(BG_DIR, f"{day.isoformat()}-{i}-{slug}.jpg")
    img.convert("RGB").save(path, quality=88)
    files = sorted(f for f in os.listdir(BG_DIR) if f.endswith(".jpg"))
    for old in files[:-BG_LIBRARY_MAX]:   # cap the library, drop the oldest
        os.remove(os.path.join(BG_DIR, old))
    return path


def from_library(seed):
    files = sorted(f for f in os.listdir(BG_DIR) if f.endswith(".jpg")) if os.path.isdir(BG_DIR) else []
    if not files:
        return None, None
    import random
    name = random.Random(seed).choice(files)
    return Image.open(os.path.join(BG_DIR, name)), name


def tg(method, **kw):
    token, chat = env("TELEGRAM_BOT_TOKEN"), env("TELEGRAM_CHAT_ID")
    files = kw.pop("files", None)
    r = requests.post(f"https://api.telegram.org/bot{token}/{method}",
                      data={"chat_id": chat, **kw}, files=files, timeout=60)
    if r.status_code != 200:
        print("Telegram error:", r.text[:300])
    return r


def main():
    eastern = ZoneInfo("America/New_York")
    day = dt.date.fromisoformat(os.environ["PIN_DATE"]) if os.environ.get("PIN_DATE") else dt.datetime.now(eastern).date()
    # BG_MODE: "ai" = new AI background each pin (saved to the library),
    #          "library" = reuse saved backgrounds only (no AI),
    #          "mix" = AI for half the pins, library for the rest.
    bg_mode = os.environ.get("BG_MODE", "ai").strip().lower() or "ai"

    rows = read_queue(env("PIN_QUEUE_CSV_URL"), day)
    if not rows:
        tg("sendMessage", text=f"⚠️ Anuviti pins: no rows in Pin Queue for {day:%a %d %b} (US Eastern). Did the daily run fill it?")
        return

    import tempfile
    out_dir = tempfile.mkdtemp(prefix="pins-")  # outside the repo, never committed
    tg("sendMessage", text=f"🌿 Anuviti pins for {day:%a %d %b} (post 6:00–7:30 PM ET). {len(rows)} coming up.")

    made = 0
    for i, row in enumerate(rows, 1):
        product = col(row, "product")
        try:
            cfg = PRODUCTS.get(product)
            if not cfg:
                raise RuntimeError(f"Unknown product '{product}'. Use one of: {', '.join(k for k in PRODUCTS if not k.startswith('_'))}")
            headline = col(row, "headline")
            if not headline:
                raise RuntimeError("Headline is empty")
            if product.startswith("Money Quest") and "adhd" in " ".join(row.values()).lower():
                raise RuntimeError("Money Quest row contains 'ADHD'. Skipped (brand rule).")

            # screenshot: explicit id in the row, else rotate by day
            sid = col(row, "screenshot_id", "screenshot")
            shots = cfg["screenshots"]
            if not shots and not sid:
                raise RuntimeError(f"No screenshots for '{product}' in the SCREENSHOTS_JSON secret")
            pick = next((s for s in shots if s["id"] == sid), None) if sid else None
            pick = pick or ({"id": sid, "crop": "phone"} if sid else shots[day.toordinal() % len(shots)])
            shot = drive_image(pick["id"])
            crop = PHONE_CROP if pick["crop"] == "phone" else tuple(pick["crop"])
            if crop[2] > shot.width or crop[3] > shot.height:
                crop = None
            shot_path = os.path.join(out_dir, f"_shot{i}.png")
            shot.convert("RGB").save(shot_path)

            bg = None
            want_ai = bg_mode == "ai" or (bg_mode == "mix" and (day.toordinal() + i) % 2 == 0)
            if want_ai:
                try:
                    bg = cf_background(col(row, "image_prompt", "prompt"))
                    save_to_library(bg, day, i, product)
                except Exception as e:  # fall back, keep going
                    notes.append(f"Pin {i}: AI background failed ({str(e)[:150]})")
            if bg is None:
                bg, name = from_library(f"{day}-{i}")
                if name and want_ai:
                    notes[-1] += f", reused saved background {name}"
                elif not name:
                    notes.append(f"Pin {i}: used built-in background")

            slug = product.lower().replace(" ", "-")
            fname = f"{i}-{slug}.jpg"
            out_path = os.path.join(out_dir, fname)
            compose(shot_path, crop, headline,
                    col(row, "tip_title") or "One small step",
                    col(row, "tip_text") or "",
                    cfg["includes_label"], cfg["includes"], cfg["cta"], out_path,
                    disclaimer=cfg.get("disclaimer"), background=bg)
            os.remove(shot_path)

            desc = col(row, "description")
            if cfg.get("disclaimer") and cfg["disclaimer"].lower() not in desc.lower():
                desc = (desc + " " + cfg["disclaimer"]).strip()
            caption = (f"{i}. {product} · {col(row, 'slot', 'time') or ''}\n\n"
                       f"Title: {col(row, 'title')}\n\n"
                       f"Description: {desc}\n\n"
                       f"Link: {col(row, 'link')}\n"
                       f"Board: {col(row, 'board')}")
            with open(out_path, "rb") as fh:
                # send as a document too, so Telegram doesn't compress it
                if len(caption) <= 1024:
                    tg("sendPhoto", caption=caption, files={"photo": fh})
                else:
                    tg("sendPhoto", files={"photo": fh})
                    tg("sendMessage", text=caption)
                fh.seek(0)
                tg("sendDocument", files={"document": (fname, fh, "image/jpeg")})
            made += 1
        except Exception as e:
            traceback.print_exc()
            errors.append(f"Pin {i} ({product or 'no product'}): {e}")

    summary = f"✅ {made} of {len(rows)} pins ready. Queue them in Buffer."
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
