"""Switch instant approvals on or off (run by the 'Telegram webhook' workflow).

deploy  upload the Worker's secrets (the workflow deploys the code first)
on      Telegram sends taps to the Worker
off     rollback: the old 10-minute checker takes over again by itself
status  report which one is active
"""
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request

WORKER = "anuviti-approvals"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def need(name):
    v = os.environ.get(name, "").strip()
    if not v:
        raise SystemExit(f"Missing GitHub secret: {name}")
    return v


def webhook_secret():
    v = need("TELEGRAM_WEBHOOK_SECRET")
    if not re.fullmatch(r"[A-Za-z0-9_-]{24,256}", v):
        raise SystemExit("TELEGRAM_WEBHOOK_SECRET must be 24 to 256 characters: letters, numbers, - or _ only")
    return v


def call(url, body=None, headers=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data, {"content-type": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        raise SystemExit(f"{url.split('/')[2]} answered {e.code}: {e.read()[:300].decode(errors='replace')}")


def tg(method, body=None):
    return call(f"https://api.telegram.org/bot{need('TELEGRAM_BOT_TOKEN')}/{method}", body or {})["result"]


def say(text):
    print(text)
    tg("sendMessage", {"chat_id": need("TELEGRAM_CHAT_ID"), "text": text})


def worker_url():
    sub = call(f"https://api.cloudflare.com/client/v4/accounts/{need('CF_ACCOUNT_ID')}/workers/subdomain",
               headers={"authorization": f"Bearer {need('CF_WORKERS_TOKEN')}"})["result"]["subdomain"]
    return f"https://{WORKER}.{sub}.workers.dev"


def main(action):
    if action == "deploy":
        secrets = {"TELEGRAM_BOT_TOKEN": need("TELEGRAM_BOT_TOKEN"), "TELEGRAM_CHAT_ID": need("TELEGRAM_CHAT_ID"),
                   "TELEGRAM_WEBHOOK_SECRET": webhook_secret(), "GITHUB_DISPATCH_TOKEN": need("GH_DISPATCH_TOKEN")}
        subprocess.run(["npx", "--yes", "wrangler@4", "secret", "bulk"], input=json.dumps(secrets), text=True,
                       cwd=os.path.join(ROOT, "worker"), check=True,
                       env={**os.environ, "CLOUDFLARE_API_TOKEN": need("CF_WORKERS_TOKEN"),
                            "CLOUDFLARE_ACCOUNT_ID": need("CF_ACCOUNT_ID")})
        say("🔧 Approval Worker deployed. Taps still go to the old checker until you run 'on'.")
    elif action == "on":
        tg("setWebhook", {"url": worker_url(), "secret_token": webhook_secret(),
                          "allowed_updates": ["callback_query"], "drop_pending_updates": False})
        say("⚡ Instant approvals are ON. Tap a pin to test it.")
    elif action == "off":
        tg("deleteWebhook", {"drop_pending_updates": False})
        say("↩️ Instant approvals are OFF. The old 10-minute checker is back.")
    elif action == "status":
        info = tg("getWebhookInfo")
        state = "ON" if info.get("url") else "OFF (old checker)"
        say(f"Instant approvals: {state}\nTaps waiting: {info.get('pending_update_count', 0)}\n"
            f"Last error: {info.get('last_error_message', 'none')}")
    else:
        raise SystemExit(f"Unknown action: {action}")


if __name__ == "__main__":
    main(sys.argv[1])
