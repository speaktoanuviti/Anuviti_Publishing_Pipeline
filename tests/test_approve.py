"""Offline tests: Telegram, Buffer, the Pin Queue and the outbox are all fakes."""
import json
import os
import sys

import pytest
import requests

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "pipeline"))
import approve  # noqa: E402
import run  # noqa: E402

REAL_BUFFER_POST = approve.buffer_post

ROW = {"Product": "Money Quest Flexible", "Board": "Simple Budget Templates", "Slot": "7:30 PM",
       "Title": "t", "Description": "d", "Link": "https://example.com"}


class Resp:
    status_code = 200

    def __init__(self, data=None):
        self.data = data or {}

    def json(self):
        return self.data


class Outbox:
    def tidy(self, now): pass
    def add(self, src, due): return "pins/x.jpg"
    def push(self): pass


@pytest.fixture
def world(monkeypatch, tmp_path):
    w = {"tg": [], "buffer": [], "http": [], "updates": {"ok": True, "result": []}}
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "42")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "t")
    monkeypatch.setenv("PIN_QUEUE_CSV_URL", "u")
    monkeypatch.delenv("TAP_JSON", raising=False)
    monkeypatch.setattr(approve, "ANSWERED", str(tmp_path / "answered.json"))
    monkeypatch.setattr(approve, "ROOT", str(tmp_path))
    monkeypatch.setattr(approve, "Outbox", Outbox)
    monkeypatch.setattr(approve, "wait_public", lambda url: True)
    monkeypatch.setattr(approve, "tg_file", lambda f, d: None)
    rec = lambda m, **kw: w["tg"].append((m, kw)) or Resp()
    monkeypatch.setattr(approve, "tg", rec)
    monkeypatch.setattr(run, "read_queue", lambda u, d: [ROW] * 4)
    monkeypatch.setattr(approve, "buffer_post", lambda *a: w["buffer"].append(a) or ({"id": "p"}, True))

    def get(url, **kw):
        w["http"].append((url, kw))
        return Resp(w["updates"] if "getUpdates" in url else {"result": {}})
    monkeypatch.setattr(run.http, "get", get)
    monkeypatch.setattr(run.http, "post", lambda url, **kw: w["http"].append((url, kw)) or Resp())
    return w


def tap(monkeypatch, action, message_id=7):
    monkeypatch.setenv("TAP_JSON", json.dumps({"data": f"{action}|2026-12-09|4", "message_id": message_id,
                                               "file_id": "F", "caption": "Pin 4 · Money Quest Flexible"}))
    approve.main()


def test_approve_queues_once_and_never_reads_updates(world, monkeypatch):
    tap(monkeypatch, "a")
    tap(monkeypatch, "a")  # the same message again
    assert len(world["buffer"]) == 1
    assert not any("getUpdates" in u or "answerCallbackQuery" in u for u, _ in world["http"])


@pytest.mark.parametrize("action", ["r", "n"])
def test_reject_and_new_background_never_touch_buffer(world, monkeypatch, action):
    monkeypatch.setattr(run, "build_one", lambda *a, **k: ("p.jpg", "x"))
    monkeypatch.setattr(run, "send_for_approval", lambda *a: Resp())
    tap(monkeypatch, action)
    assert world["buffer"] == []


def test_buffer_failure_is_reported_and_buttons_return(world, monkeypatch):
    def boom(*a): raise requests.Timeout("slow")
    monkeypatch.setattr(approve, "buffer_post", boom)
    tap(monkeypatch, "a")
    texts = [kw.get("text", "") for m, kw in world["tg"] if m == "sendMessage"]
    assert any("check your Buffer queue" in t for t in texts)
    assert world["tg"][-1][0] == "editMessageReplyMarkup"
    assert approve.load_answered() == {}


def test_old_checker_still_works_after_rollback(world, monkeypatch):
    cq = {"id": "c", "data": "a|2026-12-09|4", "message": {"message_id": 9, "chat": {"id": 42},
          "caption": "Money Quest Flexible", "document": {"file_id": "F"}}}
    other = {**cq, "message": {**cq["message"], "chat": {"id": 1}}}
    world["updates"] = {"ok": True, "result": [{"update_id": 5, "callback_query": other},
                                               {"update_id": 6, "callback_query": cq}]}
    approve.main()
    assert len(world["buffer"]) == 1
    assert world["http"][-1][1]["params"]["offset"] == 7


def test_scheduled_run_is_quiet_while_webhook_is_on(world):
    world["updates"] = {"ok": False, "error_code": 409,
                        "description": "Conflict: can't use getUpdates method while webhook is active"}
    approve.main()
    assert world["tg"] == [] and world["buffer"] == []


TIP = {**ROW, "Post type": "Tip", "Headline": "h", "Image prompt": "a man tying a sneaker",
       "Point 1": "one", "Soft mention": "s"}


def test_tip_new_image_reuses_the_same_prompt(world, monkeypatch, tmp_path):
    from PIL import Image
    prompts, sent = [], []
    monkeypatch.setattr(run, "read_queue", lambda u, d: [TIP] * 4)
    monkeypatch.setattr(run, "cf_background", lambda p, **k: prompts.append(p) or Image.new("RGB", (1024, 768)))
    monkeypatch.setattr(run, "save_to_library", lambda *a, **k: None)
    monkeypatch.setattr(run, "send_for_approval", lambda path, *a: sent.append(os.path.exists(path)) or Resp())
    tap(monkeypatch, "n")
    assert prompts == ["a man tying a sneaker"] and sent == [True] and world["buffer"] == []


def test_tip_new_image_failure_keeps_the_old_pin(world, monkeypatch):
    def flagged(*a, **k): raise RuntimeError("flagged")
    sent = []
    monkeypatch.setattr(run, "read_queue", lambda u, d: [TIP] * 4)
    monkeypatch.setattr(run, "cf_background", flagged)
    monkeypatch.setattr(run, "send_for_approval", lambda *a: sent.append(1) or Resp())
    tap(monkeypatch, "n")
    assert sent == [] and approve.load_answered() == {}
    last = world["tg"][-1]
    assert last[1]["reply_markup"]["inline_keyboard"][0][2]["text"] == "🔁 New image"


@pytest.mark.parametrize("cell,sent", [("A desk with a planner", "A desk with a planner"),
                                       ("x" * 600, "x" * 500), ("  ", None)])
def test_alt_text_goes_to_buffer_only_when_filled(monkeypatch, cell, sent):
    posted = {}

    class Reply:
        status_code = 200
        headers = {"content-type": "application/json"}

        def json(self):
            return {"data": {"createPost": {"post": {"id": "p"}}}}

    monkeypatch.setenv("BUFFER_API_KEY", "k")
    monkeypatch.setitem(approve.BUFFER["boards"], ROW["Board"], "b1")
    monkeypatch.setattr(approve.requests, "post", lambda url, **kw: posted.update(kw["json"]) or Reply())
    REAL_BUFFER_POST("https://example.com/p.jpg", {**ROW, "Alt text": cell}, None, False)
    image = posted["variables"]["input"]["assets"][0]["image"]
    assert image.get("metadata") == ({"altText": sent} if sent else None)
