"""Runs only when an approval run fails. Standard library only, so it still works
if installing the requirements was what failed."""
import json
import os
import urllib.request


def tg(method, body):
    url = f"https://api.telegram.org/bot{os.environ['TELEGRAM_BOT_TOKEN']}/{method}"
    req = urllib.request.Request(url, json.dumps(body).encode(), {"content-type": "application/json"})
    urllib.request.urlopen(req, timeout=30)


def main():
    tap = json.loads(os.environ["TAP_JSON"])
    chat = os.environ["TELEGRAM_CHAT_ID"]
    action, day, i = tap["data"].split("|")
    # if the processing step finished, the pin was handled: don't offer the buttons again
    done = os.environ.get("PROCESSED") == "success"
    advice = ("Your tap was handled, but saving the record failed." if done else
              "Check your Buffer queue; if the pin isn't there, tap again.")
    tg("sendMessage", {"chat_id": chat, "reply_to_message_id": tap["message_id"],
                       "text": f"⚠️ Pin {i} ({day}): the approval run failed. {advice}\n{os.environ.get('RUN_URL', '')}"})
    if not done:
        k = f"{day}|{i}"
        tg("editMessageReplyMarkup", {"chat_id": chat, "message_id": tap["message_id"], "reply_markup": {
            "inline_keyboard": [[{"text": "✅ Approve", "callback_data": f"a|{k}"},
                                 {"text": "❌ Reject", "callback_data": f"r|{k}"},
                                 {"text": "🔁 New background", "callback_data": f"n|{k}"}]]}})


if __name__ == "__main__":
    main()
