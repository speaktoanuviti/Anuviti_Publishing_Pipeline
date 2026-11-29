# Anuviti daily pins

Builds the day's 4 Pinterest pins and sends them to Telegram for approval. **Nothing reaches Buffer without Kaavya tapping ✅ Approve.**

## How it works

1. The Notion daily run (12:15 PM IST) fills the **Pin Queue** tab in *Anuviti Metrics*.
2. This workflow runs at 1:00 PM IST (07:30 UTC) and, for each row dated today (US Eastern):
   - downloads the product screenshot from Drive (`pipeline/products.json`, rotates daily),
   - asks Cloudflare Workers AI (`flux-2-klein-4b`) for a **background only**,
   - saves that background to `assets/backgrounds/` (the library grows every day),
   - places the real screenshot and exact text with Pillow (`pipeline/compose.py`),
   - saves the pin to `docs/pins/<date>/` (public via GitHub Pages),
   - sends the pin + title, description, link and board to Telegram, with buttons.
3. If Cloudflare fails, it reuses a saved background; if none exist, a built-in one.
4. `approve.py` runs every 10 minutes and acts on the taps:
   - ✅ **Approve**: copies the pin to the `outbox` branch (random file name, history wiped on every change) and queues it in Buffer for its slot. If the slot has passed, it goes to the next open slot in the Buffer queue. The image is removed from `outbox` 6 hours after posting.
   - ❌ **Reject**: nothing is sent anywhere; the slot stays empty that day.
   - 🔁 **New background**: same pin, fresh AI background, sent again with buttons.
   Telegram only keeps taps for 24 hours, so approve the same day.

Only AI backgrounds are stored on `main`. Finished pins, screenshots and screenshot IDs are never committed there.

## Settings

Secrets (Settings → Secrets and variables → Actions → Secrets):

| Name | What |
| --- | --- |
| `PIN_QUEUE_CSV_URL` | Pin Queue tab published to the web as CSV |
| `CF_ACCOUNT_ID` | Cloudflare account ID |
| `CF_API_TOKEN` | Cloudflare token (Workers AI permission) |
| `TELEGRAM_BOT_TOKEN` | Token for @Anuviti_Marketing_Bot |
| `TELEGRAM_CHAT_ID` | Your chat ID with the bot |
| `SCREENSHOTS_JSON` | Drive screenshot IDs + crops per product |
| `BUFFER_API_KEY` | Buffer personal API key |

Optional variable (same page → Variables): `BG_MODE` = `ai` (default), `library` (no AI, reuse saved backgrounds), or `mix`.

## Two pin types

- **Sell** (default): real product screenshot, tip box, "includes" row, button.
- **Tip**: organic, helpful tip for neurodivergent folks. Headline, subline, an AI illustration, a box with 3 ticked points, one soft product line. No screenshot. AI illustrations are kept in `assets/illustrations/`.

## Pin Queue columns

Date (YYYY-MM-DD, US Eastern) · Slot · Product · Headline · Tip title · Tip text · Image prompt · Title · Description · Link · Board · Screenshot ID (optional) · Status · Post type (Tip/Sell) · Subline · Point 1 · Point 2 · Point 3 · Soft mention

Sell pins use Tip title + Tip text. Tip pins use Subline, Tip title (box heading), Point 1-3 and Soft mention; the Image prompt describes the illustration.

Product must be one of: `Calm Starter`, `Calm Work Bundle`, `Money Quest Fixed`, `Money Quest Flexible`.
Money Quest rows containing "ADHD" are skipped, and the disclaimer is added to the description if missing.

## Run by hand

Actions → Daily Anuviti pins → Run workflow (optionally pick a date or `library` mode).

## Pinterest boards

`pipeline/buffer.json` maps each board name (as written in the Pin Queue) to its Pinterest board ID. A pin whose board isn't listed is not queued; Telegram says so.
