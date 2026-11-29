# Anuviti daily pins

Builds the day's 4 Pinterest pins and sends them to Telegram. It **never schedules or posts**; Kaavya queues them in Buffer.

## How it works

1. The Notion daily run (12:15 PM IST) fills the **Pin Queue** tab in *Anuviti Metrics*.
2. This workflow runs at 1:00 PM IST (07:30 UTC) and, for each row dated today (US Eastern):
   - downloads the product screenshot from Drive (`pipeline/products.json`, rotates daily),
   - asks Cloudflare Workers AI (`flux-2-klein-4b`) for a **background only**,
   - saves that background to `assets/backgrounds/` (the library grows every day),
   - places the real screenshot and exact text with Pillow (`pipeline/compose.py`),
   - saves the pin to `docs/pins/<date>/` (public via GitHub Pages),
   - sends the pin + title, description, link, board and image URL to Telegram.
3. If Cloudflare fails, it reuses a saved background; if none exist, a built-in one.

## Settings

Secrets (Settings → Secrets and variables → Actions → Secrets):

| Name | What |
| --- | --- |
| `PIN_QUEUE_CSV_URL` | Pin Queue tab published to the web as CSV |
| `CF_ACCOUNT_ID` | Cloudflare account ID |
| `CF_API_TOKEN` | Cloudflare token (Workers AI permission) |
| `TELEGRAM_BOT_TOKEN` | Token for @Anuviti_Marketing_Bot |
| `TELEGRAM_CHAT_ID` | Your chat ID with the bot |

Optional variable (same page → Variables): `BG_MODE` = `ai` (default), `library` (no AI, reuse saved backgrounds), or `mix`.

## Pin Queue columns

Date (YYYY-MM-DD, US Eastern) · Slot · Product · Headline · Tip title · Tip text · Image prompt · Title · Description · Link · Board · Screenshot ID (optional) · Status

Product must be one of: `Calm Starter`, `Calm Work Bundle`, `Money Quest Fixed`, `Money Quest Flexible`.
Money Quest rows containing "ADHD" are skipped, and the disclaimer is added to the description if missing.

## Run by hand

Actions → Daily Anuviti pins → Run workflow (optionally pick a date or `library` mode).
